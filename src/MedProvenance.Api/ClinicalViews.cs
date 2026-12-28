using MedProvenance.Application;
using MedProvenance.Domain;
using MedProvenance.Protocol;

namespace MedProvenance.Api;

internal sealed record ClinicalFilters(string[]? CaseIds = null, string[]? Roles = null, string[]? Formats = null,
    string[]? Modalities = null, string? SplitTag = null, bool ExcludeQuarantined = true, Guid[]? ObjectIds = null);
internal sealed record ClinicalInput(string ExpectedManifestDigest, ClinicalFilters? Filters = null, bool IncludeDownloadUrls = false);

internal sealed class ClinicalViews(PlatformSession db, History history, ContentStore store, Downloads links)
{
    private async Task<CommitInfo> FixedAsync(Guid dataset, Guid id, string digest)
    {
        var detail = await history.ReadAsync(dataset, id);
        ProtocolValidation.Hash(digest);
        if (detail.ManifestDigest != digest) throw Errors.Conflict(ErrorCodes.ManifestMismatch);
        return detail;
    }

    private async Task<Manifest> LoadAsync(CommitInfo detail)
    {
        if (detail.ManifestSchemaVersion != "4.0") throw Errors.Conflict(ErrorCodes.InvalidStateTransition);
        var manifest = await store.LoadJsonAsync<Manifest>(await store.InternalFileAsync(detail.ManifestObjectId));
        if (manifest.CommitId != detail.Id || manifest.DatasetId != detail.DatasetId || CanonicalJson.Digest(manifest) != detail.ManifestDigest ||
            manifest.TotalEntryCount != detail.EntryCount || manifest.CaseShards.Length != detail.CaseShardCount ||
            manifest.ManifestSchemaVersion != "4.0" || manifest.MerkleSchemaVersion != "2.0" ||
            MerkleTree.Root(manifest.CaseShards, true) != detail.MerkleRoot)
            throw Errors.Conflict(ErrorCodes.ManifestMismatch);
        return manifest;
    }

    public async Task<object> ShardsAsync(Guid dataset, Guid commit, string digest, string? caseId, bool urls, HttpContext http)
    {
        var m = await LoadAsync(await FixedAsync(dataset, commit, digest));
        var page = new SnapshotPage(http, db, CanonicalJson.Digest(new { digest, caseId, urls }));
        var filtered = m.CaseShards.Where(x => caseId == null || x.CaseId == caseId);
        var position = page.Cursor;
        var slice = filtered.SkipWhile(x => position.HasValue && ShardIdentity(x) != position)
            .Skip(position.HasValue ? 1 : 0).Take(page.Limit + 1).ToList();
        var next = page.Trim(slice, ShardIdentity);
        var expiry = DateTimeOffset.UtcNow.AddMinutes(10);
        return new
        {
            dataset_id = dataset,
            commit_id = commit,
            manifest_digest = digest,
            m.ManifestSchemaVersion,
            m.MerkleSchemaVersion,
            m.TotalEntryCount,
            items = slice.Select(x => new
            {
                x.CaseId,
                x.EntryCount,
                x.CaseManifestDigest,
                x.CaseMerkleRoot,
                download_url = urls ? links.Issue(dataset, commit, x.CaseManifestDigest, "PROTOCOL", expiry) : null,
                expires_at = urls ? expiry : (DateTimeOffset?)null
            }),
            next_cursor = next,
            has_more = next != null
        };
    }

    private static Guid ShardIdentity(ShardRef reference) => new(Convert.FromHexString(reference.CaseManifestDigest[..32]));

    public async Task<object> ProofsAsync(Guid dataset, Guid id, string digest, Guid? objectId, string? caseId, HttpContext http)
    {
        var detail = await FixedAsync(dataset, id, digest);
        if (objectId != null)
        {
            var actual = await db.OneAsync<string>("SELECT case_id FROM commit_items WHERE commit_id=@id AND object_id=@objectId",
                new { id, objectId }) ?? throw Errors.Hidden();
            if (caseId != null && caseId != actual) throw Errors.Hidden();
            caseId = actual;
        }
        if (string.IsNullOrEmpty(caseId)) throw Errors.Invalid("需要指定对象或病例。");
        if (detail.MerkleSchemaVersion == "1.0")
            return await FlatProofsAsync(detail, objectId, caseId, http);
        var manifest = await LoadAsync(detail);
        var upper = manifest.CaseShards;
        var ix = Array.FindIndex(upper, x => x.CaseId == caseId);
        if (ix < 0) throw Errors.Hidden();
        var reference = upper[ix];
        var shard = await store.LoadJsonAsync<CaseShard>(await store.ByDigestAsync(reference.CaseManifestDigest));
        if (CanonicalJson.Digest(shard) != reference.CaseManifestDigest || shard.CaseId != caseId ||
           shard.EntryCount != reference.EntryCount || shard.Entries.Length != reference.EntryCount ||
           shard.Entries.Any(x => x.CaseId != caseId)) throw Errors.Conflict(ErrorCodes.ManifestMismatch);
        var leaves = shard.Entries.Select(x => MerkleTree.Leaf(x)).ToArray();
        var lowerPaths = new MerkleTree.Paths(leaves);
        var upperLeaves = upper.Select(x => MerkleTree.Leaf(x, ProtocolConstants.MerkleV2CaseLeafDomain)).ToArray();
        var upperPaths = new MerkleTree.Paths(upperLeaves);
        if (lowerPaths.Root != reference.CaseMerkleRoot || upperPaths.Root != detail.MerkleRoot) throw Errors.Conflict(ErrorCodes.ManifestMismatch);
        var page = new SnapshotPage(http, db, CanonicalJson.Digest(new { digest, caseId, objectId }));
        var rows = shard.Entries.Select((entry, index) => (entry, index))
            .Where(x => (objectId == null || x.entry.ObjectId == objectId) && x.entry.ObjectId.CompareTo(page.Cursor ?? Guid.Empty) > 0)
            .Take(page.Limit + 1).ToList();
        var next = page.Trim(rows, x => x.entry.ObjectId);
        if (objectId != null && rows.Count == 0) throw Errors.Hidden();
        var proofs = rows.Select(x => new
        {
            x.entry.ObjectId,
            x.entry.CaseId,
            leaf_index = x.index,
            case_leaf_count = leaves.Length,
            leaf_hash = Convert.ToHexStringLower(leaves[x.index]),
            x.entry,
            case_siblings = lowerPaths.For(x.index),
            case_shard_ref = reference,
            shard_index = ix,
            case_shard_count = upper.Length,
            shard_leaf_hash = Convert.ToHexStringLower(upperLeaves[ix]),
            dataset_siblings = upperPaths.For(ix)
        });
        return new
        {
            dataset_id = dataset,
            commit_id = id,
            manifest_digest = digest,
            detail.MerkleRoot,
            manifest.MerkleSchemaVersion,
            leaf_count = detail.EntryCount,
            case_shard_count = upper.Length,
            tree_height = lowerPaths.Height + upperPaths.Height - 1,
            proofs,
            next_cursor = next,
            has_more = next != null
        };
    }

    private async Task<object> FlatProofsAsync(CommitInfo detail, Guid? objectId, string caseId, HttpContext http)
    {
        var flat = await store.LoadJsonAsync<FlatManifest>(await store.InternalFileAsync(detail.ManifestObjectId));
        if (flat.CommitId != detail.Id || flat.DatasetId != detail.DatasetId || flat.Files.Length != detail.EntryCount
            || flat.ManifestSchemaVersion != "3.0" || flat.MerkleSchemaVersion != "1.0"
            || CanonicalJson.Digest(flat) != detail.ManifestDigest) throw Errors.Conflict(ErrorCodes.ManifestMismatch);
        var page = new SnapshotPage(http, db, CanonicalJson.Digest(new { detail.ManifestDigest, caseId, objectId }));
        var rows = flat.Files.Select((entry, index) => (entry, index))
            .Where(x => x.entry.CaseId == caseId && (objectId == null || x.entry.ObjectId == objectId)
                && x.entry.ObjectId.CompareTo(page.Cursor ?? Guid.Empty) > 0).Take(page.Limit + 1).ToList();
        if (rows.Count == 0) throw Errors.Hidden();
        var next = page.Trim(rows, x => x.entry.ObjectId);
        var leaves = flat.Files.Select(x => MerkleTree.Leaf(x)).ToArray();
        var paths = new MerkleTree.Paths(leaves);
        if (paths.Root != detail.MerkleRoot) throw Errors.Conflict(ErrorCodes.ManifestMismatch);
        return new
        {
            detail.DatasetId,
            commit_id = detail.Id,
            detail.ManifestDigest,
            detail.MerkleRoot,
            detail.MerkleSchemaVersion,
            leaf_count = leaves.Length,
            tree_height = paths.Height,
            proofs = rows.Select(x => new
            {
                x.entry.ObjectId,
                x.entry.CaseId,
                leaf_index = x.index,
                leaf_hash = Convert.ToHexStringLower(leaves[x.index]),
                x.entry,
                siblings = paths.For(x.index)
            }),
            next_cursor = next,
            has_more = next != null
        };
    }

    private sealed record ViewRow(Guid ObjectId, string CaseId, string Role, string Format, string RelativePath,
        long SizeBytes, string Sha256, string MetadataDigest, string? SemanticMetadataDigest, string LeafHash, string ContentStatus)
    {
        public ManifestEntry Entry() => new(ObjectId, CaseId, Role, Format, RelativePath, SizeBytes, Sha256, MetadataDigest, SemanticMetadataDigest);
    }

    public async Task<object> ResolveAsync(Guid dataset, Guid commit, ClinicalInput input, HttpContext ctx)
    {
        var detail = await FixedAsync(dataset, commit, input.ExpectedManifestDigest);
        var filter = input.Filters ?? new ClinicalFilters();
        if (filter.ObjectIds is { } ids && (ids.Contains(Guid.Empty) || ids.Distinct().Count() != ids.Length)) throw Errors.Invalid();
        if (filter.Roles?.Any(x => x is not ("image" or "annotation" or "metadata" or "other")) == true
            || filter.Formats?.Any(x => x is not ("DICOM" or "NIfTI" or "PNG" or "JSON" or "CSV" or "OTHER")) == true)
            throw Errors.Invalid();
        var pageId = CanonicalJson.Digest(new
        {
            input,
            cursor = ctx.Request.Query["cursor"].ToString(),
            limit = ctx.Request.Query["limit"].ToString()
        });
        var matched = await db.ManyAsync<ViewRow>("""
            SELECT m.object_id,m.case_id,m.role,m.format,m.relative_path,m.size_bytes,m.sha256,
                m.metadata_digest,m.semantic_metadata_digest,m.leaf_hash,f.content_status
            FROM manifest_entries m JOIN manifests h ON h.id=m.manifest_id
              JOIN commit_items i ON i.commit_id=h.commit_id AND i.object_id=m.object_id
              JOIN file_objects f ON f.id=m.file_object_id
            WHERE h.commit_id=@commit AND (CAST(@caseIds AS text[]) IS NULL OR m.case_id=ANY(@caseIds))
              AND (CAST(@objectIds AS uuid[]) IS NULL OR m.object_id=ANY(@objectIds))
              AND (CAST(@roles AS text[]) IS NULL OR m.role=ANY(@roles))
              AND (CAST(@formats AS text[]) IS NULL OR m.format=ANY(@formats))
              AND (CAST(@modalities AS text[]) IS NULL OR i.metadata_snapshot->'semantic'->>'Modality'=ANY(@modalities))
              AND (CAST(@splitTag AS text) IS NULL OR i.metadata_snapshot->>'split_tag'=@splitTag)
            ORDER BY m.object_id
            """, new { commit, filter.CaseIds, filter.Roles, filter.Formats, filter.Modalities, filter.SplitTag, filter.ObjectIds });
        var rows = matched.Where(r => r.ContentStatus == "READY" || !filter.ExcludeQuarantined && r.ContentStatus == "QUARANTINED").ToArray();
        var subset = new SubsetManifest("1.0", dataset, commit, detail.ManifestDigest, "RFC8785-JCS", rows.Select(x => x.Entry()).ToArray());
        var hash = CanonicalJson.Digest(subset);
        var page = new SnapshotPage(ctx, db, hash + CanonicalJson.Digest(input));
        var items = rows.Where(x => x.ObjectId.CompareTo(page.Cursor ?? Guid.Empty) > 0).Take(page.Limit + 1).ToList();
        var next = page.Trim(items, x => x.ObjectId);
        // 幂等记录冻结选择结果，下载链接在确认访问权之后按需另发。
        var prior = await db.WriteAsync(ctx.Request.Key(), new { pageId }, 200, () => Task.FromResult(hash),
            () => db.RequireDatasetAsync(dataset));
        if (prior != hash) throw Errors.Conflict(ErrorCodes.ManifestMismatch);
        var expiry = DateTimeOffset.UtcNow.AddMinutes(10);
        return new
        {
            dataset_id = dataset,
            commit_id = commit,
            detail.ManifestDigest,
            detail.MerkleRoot,
            subset_manifest_digest = hash,
            matched_object_count = rows.Length,
            excluded_quarantined_count = matched.Count - rows.Length,
            total_unique_bytes = rows.DistinctBy(x => x.Sha256).Sum(x => x.SizeBytes),
            entries = items.Select(e => new
            {
                e.ObjectId,
                e.CaseId,
                e.Role,
                e.Format,
                e.RelativePath,
                e.Sha256,
                e.SizeBytes,
                e.LeafHash,
                e.MetadataDigest,
                e.SemanticMetadataDigest,
                e.ContentStatus,
                download_url = input.IncludeDownloadUrls && e.ContentStatus == "READY" ?
                    links.Issue(dataset, commit, e.Sha256, "CONTENT", expiry, e.ObjectId) : null,
                expires_at = input.IncludeDownloadUrls && e.ContentStatus == "READY" ? expiry : (DateTimeOffset?)null
            }),
            next_cursor = next,
            has_more = next != null
        };
    }

    public Task<SplitReport> ValidateSplitAsync(Guid dataset, SplitInput input, WriteKey key) =>
        db.WriteAsync(key, input, 200, async () =>
        {
            _ = await FixedAsync(dataset, input.CommitId, input.ExpectedManifestDigest);
            if (input.Splits is not { Length: >= 2 and <= 16 } || input.Splits.Any(p => p == null ||
                string.IsNullOrWhiteSpace(p.Name) || p.Name.Length > 64 || p.ObjectIds is not { Length: > 0 }
                || p.ObjectIds.Distinct().Count() != p.ObjectIds.Length)
                || input.Splits.Select(s => s.Name).Distinct().Count() != input.Splits.Length) throw Errors.Invalid();
            var ids = input.Splits.SelectMany(s => s.ObjectIds).Distinct().ToArray();
            var members = await SnapshotRows.LoadAsync(db, input.CommitId, ids);
            if (members.Count != ids.Length) throw Errors.Hidden();
            var conflicts = SplitGuard.Find(input.Splits.SelectMany(p => p.ObjectIds.Select(id => (p.Name, members[id]))),
                input.EnforcePixelDisjoint);
            SplitGuard.Enforce(conflicts);
            var partitions = input.Splits.Select(p =>
            {
                var entries = p.ObjectIds.Order().Select(id => members[id].Entry()).ToArray();
                var subset = new SubsetManifest("1.0", dataset, input.CommitId, input.ExpectedManifestDigest, "RFC8785-JCS", entries);
                return new PartitionDigest(p.Name, entries.Length, entries.Select(e => e.CaseId).Distinct().Count(),
                    CanonicalJson.Digest(subset));
            }).ToArray();
            return new SplitReport(dataset, input.CommitId, input.ExpectedManifestDigest, true, partitions, []);
        }, () => db.RequireDatasetAsync(dataset));
}
