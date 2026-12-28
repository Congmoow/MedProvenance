using System.Text.Json;
using MedProvenance.Application;
using MedProvenance.Domain;
using MedProvenance.Protocol;

namespace MedProvenance.Infrastructure;

public sealed record IndexRow(Guid Id, Guid DatasetId, Guid CommitId, string IndexType, string SourceManifestDigest,
    string SourceChangesetDigest, string? AgainstManifestDigest, string BuilderVersion, string? ParentIndexDigest,
    string? PayloadDigest, string? IndexDigest, string Status, Guid? PayloadObjectId, DateTime? BuiltAt)
{
    public string Identity(string digest, string? parent) => CanonicalJson.Digest(new
    {
        index_schema_version = "1.0",
        DatasetId,
        SourceManifestDigest,
        SourceChangesetDigest,
        IndexType,
        BuilderVersion,
        AgainstManifestDigest,
        parent_index_digest = parent,
        payload_digest = digest
    });
}

public sealed class VersionIndexes(PlatformSession db, History history, ContentStore store)
{
    private const string Builder = "mvm-index/1.0.0";
    private static readonly string[] Kinds = ["OBJECT_HISTORY", "CASE_HISTORY", "MERKLE_TREE", "STATS", "DIFF"];
    private const string Columns = """
        SELECT id,dataset_id,commit_id,index_type,source_manifest_digest,source_changeset_digest,
            against_manifest_digest,builder_version,parent_index_digest,payload_digest,index_digest,
            status,payload_object_id,built_at FROM derived_indexes

        """;

    public async Task QueueAsync(Guid dataset, Guid commit, string? kind)
    {
        if (kind != null && !Kinds.Contains(kind)) throw Errors.Invalid();
        await history.ReadAsync(dataset, commit);
        var inserts = await db.ManyAsync<IndexSpec>("""
            WITH RECURSIVE ancestors AS (
              SELECT * FROM manifests WHERE dataset_id=@dataset AND commit_id=@commit
              UNION ALL SELECT m.* FROM manifests m JOIN ancestors a ON a.parent_commit_id=m.commit_id
            )
            SELECT a.commit_id,a.manifest_digest,a.changeset_digest,a.parent_manifest_digest,k.kind
            FROM ancestors a CROSS JOIN unnest(@kinds::text[]) AS k(kind)
            WHERE (a.commit_id=@commit OR k.kind IN ('OBJECT_HISTORY','CASE_HISTORY'))
              AND (k.kind<>'DIFF' OR a.parent_commit_id IS NOT NULL)
              AND NOT EXISTS(SELECT 1 FROM derived_indexes d WHERE d.dataset_id=@dataset
                 AND d.source_manifest_digest=a.manifest_digest AND d.index_type=k.kind
                 AND d.builder_version=@builder AND d.against_manifest_digest IS NOT DISTINCT FROM
                       CASE WHEN k.kind='DIFF' THEN a.parent_manifest_digest ELSE NULL END)
            """, new { dataset, commit, kinds = kind == null ? Kinds : [kind], builder = Builder });
        if (inserts.Count == 0) return;
        var specs = inserts.Select(x => new
        {
            id = Guid.CreateVersion7(),
            x.CommitId,
            x.ManifestDigest,
            x.ChangesetDigest,
            x.Kind,
            against = x.Kind == "DIFF" ? x.ParentManifestDigest : null
        });
        await db.ExecuteAsync("""
            INSERT INTO derived_indexes(id,dataset_id,commit_id,index_type,source_manifest_digest,
                source_changeset_digest,against_manifest_digest,builder_version,build_mode,status)
            SELECT id,@dataset,commit_id,kind,manifest_digest,changeset_digest,against,@builder,
                CASE WHEN kind IN ('OBJECT_HISTORY','CASE_HISTORY') THEN 'INCREMENTAL' ELSE 'FULL_SNAPSHOT' END,'BUILDING'
            FROM jsonb_to_recordset(CAST(@specs AS jsonb)) AS s(id uuid,commit_id uuid,kind text,
                manifest_digest text,changeset_digest text,against text)
            ON CONFLICT DO NOTHING
            """, new { dataset, builder = Builder, specs = ContractJson.Encode(specs) });
    }

    private sealed record IndexSpec(Guid CommitId, string ManifestDigest, string ChangesetDigest, string? ParentManifestDigest, string Kind);

    public async Task<List<IndexRow>> ListAsync(Guid commit, string? kind, Position? after, int take)
    {
        var rows = await db.ManyAsync<IndexRow>(Columns + """
            WHERE commit_id=@commit AND status='READY' AND builder_version=@builder
            AND (CAST(@kind AS text) IS NULL OR index_type=@kind)
            AND (CAST(@at AS timestamptz) IS NULL OR (built_at,id)<(@at,@last))
            ORDER BY built_at DESC,id DESC LIMIT @take
            """, new { commit, kind, builder = Builder, at = after?.CreatedAt, last = after?.Id, take });
        var list = new List<IndexRow>();
        foreach (var row in rows)
        {
            if (row.Identity(row.PayloadDigest!, row.ParentIndexDigest) != row.IndexDigest)
                throw Errors.Conflict(ErrorCodes.ManifestMismatch);
            if (row.ParentIndexDigest != null)
            {
                var complete = await db.RequiredAsync<bool>("""
                    WITH RECURSIVE parents AS (
                      SELECT parent_index_digest FROM derived_indexes WHERE id=@id AND status='READY'
                      UNION ALL
                      SELECT p.parent_index_digest FROM derived_indexes p JOIN parents c ON p.index_digest=c.parent_index_digest
                        WHERE p.status='READY' AND p.dataset_id=@datasetId AND p.index_type=@indexType
                        AND p.builder_version=@builderVersion
                    ) SELECT EXISTS(SELECT 1 FROM parents WHERE parent_index_digest IS NULL)
                    """, row);
                if (!complete) continue;
            }
            list.Add(row);
        }
        return list;
    }

    public async Task ProcessAsync(Guid id)
    {
        var row = await db.OneAsync<IndexRow>(Columns + " WHERE id=@id", new { id });
        if (row == null || row.Status != "BUILDING") return;
        var detail = await db.RequiredAsync<Source>("""
            SELECT c.parent_commit_id,c.changeset_id,m.entry_count,m.case_shards_json::text AS refs,c.merkle_root
            FROM dataset_commits c JOIN manifests m ON m.commit_id=c.id WHERE c.id=@commitId
            AND m.manifest_digest=@sourceManifestDigest AND m.changeset_digest=@sourceChangesetDigest
            """, row);
        var historical = row.IndexType is "OBJECT_HISTORY" or "CASE_HISTORY";
        string? parent = null;
        if (historical && detail.ParentCommitId.HasValue)
        {
            var previous = await db.OneAsync<IndexRow>(Columns + """
                WHERE commit_id=@parentCommitId AND index_type=@indexType AND builder_version=@builder AND status='READY'
                """, new { detail.ParentCommitId, row.IndexType, builder = Builder }) ??
                throw new InvalidOperationException("父索引尚未就绪。");
            if (previous.Identity(previous.PayloadDigest!, previous.ParentIndexDigest) != previous.IndexDigest)
                throw Errors.Conflict(ErrorCodes.ManifestMismatch);
            await using var payload = PrivateSpool.Create();
            await store.ReadVerifiedAsync((await store.InternalFileAsync(previous.PayloadObjectId!.Value)).Blob, payload);
            parent = previous.IndexDigest;
        }
        object value;
        if (historical || row.IndexType == "DIFF")
        {
            var all = await history.ChangesAsync(detail.ChangesetId, Guid.Empty, int.MaxValue);
            var events = all.OrderBy(item => item.ObjectId).SelectMany(item =>
            {
                var cases = new[] { item.BeforeState?.CaseId, item.AfterState?.CaseId }.OfType<string>().Distinct()
                    .Order(StringComparer.Ordinal);
                return cases.Select(c => new
                {
                    case_id = c,
                    item.ObjectId,
                    item.ChangeType,
                    before_path = item.BeforeState?.RelativePath,
                    after_path = item.AfterState?.RelativePath
                });
            }).ToArray();
            value = row.IndexType switch
            {
                "DIFF" => new { row.CommitId, detail.ParentCommitId, items = all },
                "CASE_HISTORY" => new
                {
                    row.CommitId,
                    parent_index_digest = parent,
                    events = events.OrderBy(e => e.case_id, StringComparer.Ordinal)
                    .ThenBy(e => e.ObjectId).ToArray()
                },
                _ => new { row.CommitId, parent_index_digest = parent, events = events.DistinctBy(e => e.ObjectId).ToArray() }
            };
        }
        else if (row.IndexType == "MERKLE_TREE")
        {
            var cases = CanonicalJson.Decode<ShardRef[]>(detail.Refs);
            if (MerkleTree.Root(cases, true) != detail.MerkleRoot) throw Errors.Conflict(ErrorCodes.ManifestMismatch);
            value = new { row.CommitId, case_shards = cases, detail.MerkleRoot };
        }
        else
        {
            var stats = await db.RequiredAsync<string>("""
                SELECT jsonb_build_object('total_bytes',coalesce(sum(size_bytes),0),
                    'case_count',count(distinct case_id),'entry_count',count(*))::text
                FROM manifest_entries e JOIN manifests m ON m.id=e.manifest_id WHERE m.commit_id=@commitId
                """, row);
            value = JsonSerializer.Deserialize<JsonElement>(stats);
        }
        var blob = await store.PutJsonAsync(value);
        var digest = row.Identity(blob.Sha256, parent);
        await db.TransactionAsync(async () =>
        {
            var locked = await db.OneAsync<IndexRow>(Columns + " WHERE id=@id FOR UPDATE", new { id });
            if (locked == null || locked.Status != "BUILDING") return false;
            var file = await store.RegisterAsync(blob, "application/json");
            var mode = historical ? (parent == null ? "FULL_REBUILD" : "INCREMENTAL") : "FULL_SNAPSHOT";
            await db.ExecuteAsync("""
                UPDATE derived_indexes SET parent_index_digest=@parent,payload_digest=@sha256,
                    payload_object_id=@fileObjectId,build_mode=@mode,index_digest=@digest,built_at=now(),status='READY'
                WHERE id=@id
                """, new { id, parent, blob.Sha256, file.FileObjectId, mode, digest });
            return true;
        });
    }

    private sealed record Source(Guid? ParentCommitId, Guid ChangesetId, long EntryCount, string Refs, string MerkleRoot);
}
