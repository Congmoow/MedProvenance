using System.IO.Compression;
using MedProvenance.Application;
using MedProvenance.Application.Abstractions;
using MedProvenance.Domain;
using MedProvenance.Protocol;

namespace MedProvenance.Infrastructure;

public sealed record ExportInput(Guid[] ObjectIds, string ExpectedManifestDigest);
public sealed record ExportRow(Guid Id, Guid DatasetId, Guid CommitId, Guid RequestedByUserId, string RequestDigest,
    string ManifestDigest, string ObjectIdsJson, string SubsetManifestDigest, string Status,
    Guid? ArtifactFileObjectId, string? ErrorCode)
{
    public object Response(string? url = null, DateTimeOffset? expires = null) => new
    {
        Id,
        DatasetId,
        CommitId,
        ManifestDigest,
        object_ids = CanonicalJson.Decode<Guid[]>(ObjectIdsJson),
        SubsetManifestDigest,
        Status,
        download_url = url,
        expires_at = expires,
        poll_url = $"/api/v1/exports/{Id:D}",
        error = ErrorCode == null ? null : new { code = ErrorCode, message = "子集导出未完成。", request_id = Id }
    };
}

public sealed class Exports(PlatformSession db, History history, ContentStore store, IObjectStoragePort storage)
{
    private const string Sql = """
        SELECT id,dataset_id,commit_id,requested_by_user_id,request_digest,manifest_digest,
            object_ids_json::text AS object_ids_json,subset_manifest_digest,status,artifact_file_object_id,error_code
        FROM export_jobs
        """;

    public async Task<ExportRow> GetAsync(Guid id)
    {
        var row = await db.OneAsync<ExportRow>(Sql + " WHERE id=@id AND requested_by_user_id=@actor", new { id, actor = db.User.Id })
            ?? throw Errors.Hidden();
        await db.RequireDatasetAsync(row.DatasetId);
        return row;
    }

    public async Task<SubsetManifest> SubsetAsync(Guid dataset, Guid commit, string expected, Guid[] ids)
    {
        if (ids == null || ids.Any(x => x == Guid.Empty) || ids.Distinct().Count() != ids.Length) throw Errors.Invalid();
        var detail = await history.ReadAsync(dataset, commit);
        if (expected != detail.ManifestDigest) throw Errors.Conflict(ErrorCodes.ManifestMismatch);
        var states = await SnapshotRows.LoadAsync(db, commit, ids);
        if (states.Count != ids.Length) throw Errors.Hidden();
        var rows = await store.AuthorizedAsync(dataset, states.Values.Select(s => s.Sha256).Distinct().ToArray());
        if (rows.Count != states.Values.Select(s => s.Sha256).Distinct().Count()) throw Errors.Hidden();
        foreach (var row in rows) row.RequireReady();
        return new("1.0", dataset, commit, expected, ProtocolConstants.CanonicalizationScheme,
            states.Values.OrderBy(s => s.ObjectId).Select(s => s.Entry()).ToArray());
    }

    public Task<ExportRow> SubmitAsync(Guid dataset, Guid commit, ExportInput input, WriteKey key) =>
        db.TransactionAsync(async () =>
        {
            await db.RequireDatasetAsync(dataset);
            var actor = db.User.Id;
            var digest = CanonicalJson.Digest(new { commit_id = commit, input.ExpectedManifestDigest, input.ObjectIds });
            await db.ExecuteAsync("SELECT pg_advisory_xact_lock(hashtextextended(@k,5))",
                new { k = $"{dataset:D}/{actor:D}/{key.Key}" });
            var prior = await db.OneAsync<ExportRow>(Sql + """
                 WHERE dataset_id=@dataset AND requested_by_user_id=@actor AND idempotency_key=@key
                """, new { dataset, actor, key.Key });
            if (prior != null)
            {
                if (prior.RequestDigest != digest) throw Errors.Conflict(ErrorCodes.IdempotencyKeyReused);
                return prior;
            }
            var subset = await SubsetAsync(dataset, commit, input.ExpectedManifestDigest, input.ObjectIds);
            var id = Guid.CreateVersion7();
            await db.ExecuteAsync("""
                INSERT INTO export_jobs(id,dataset_id,commit_id,requested_by_user_id,idempotency_key,request_digest,
                    manifest_digest,object_ids_json,subset_manifest_digest,status,workflow_id,created_at,updated_at)
                VALUES (@id,@dataset,@commit,@actor,@key,@digest,@expectedManifestDigest,CAST(@objects AS jsonb),
                    @subsetDigest,'PENDING',@workflow,now(),now())
                """, new
            {
                id,
                dataset,
                commit,
                actor,
                key.Key,
                digest,
                input.ExpectedManifestDigest,
                objects = ContractJson.Encode(input.ObjectIds),
                subsetDigest = CanonicalJson.Digest(subset),
                workflow = $"export/{id:D}"
            });
            await db.AuditAsync("EXPORT_REQUESTED", "EXPORT", id, new { dataset_id = dataset });
            return await GetAsync(id);
        });

    public async Task ProcessAsync(Guid id)
    {
        var job = await db.RequiredAsync<ExportRow>(Sql + " WHERE id=@id", new { id });
        if (job.Status is "COMPLETED" or "FAILED") return;
        try
        {
            await db.BindJobOwnerAsync(job.RequestedByUserId);
            var ids = CanonicalJson.Decode<Guid[]>(job.ObjectIdsJson);
            var subset = await SubsetAsync(job.DatasetId, job.CommitId, job.ManifestDigest, ids);
            if (CanonicalJson.Digest(subset) != job.SubsetManifestDigest)
                throw Errors.Conflict(ErrorCodes.ManifestMismatch);
            await db.ExecuteAsync("UPDATE export_jobs SET status='RUNNING',updated_at=now() WHERE id=@id AND status='PENDING'", new { id });
            var authorized = (await store.AuthorizedAsync(job.DatasetId, subset.Entries.Select(x => x.Sha256).Distinct().ToArray()))
                .ToDictionary(x => x.Sha256);
            await using var stream = PrivateSpool.Create();
            using (var zip = new ZipArchive(stream, ZipArchiveMode.Create, true))
            {
                ZipArchiveEntry Entry(string name)
                {
                    var entry = zip.CreateEntry(name, CompressionLevel.NoCompression);
                    entry.LastWriteTime = new DateTimeOffset(1980, 1, 1, 0, 0, 0, TimeSpan.Zero);
                    return entry;
                }
                await using (var manifest = await Entry("subset.json").OpenAsync(db.Cancellation))
                    await manifest.WriteAsync(CanonicalJson.Bytes(subset), db.Cancellation);
                foreach (var item in subset.Entries)
                {
                    await using var temp = PrivateSpool.Create();
                    var file = authorized[item.Sha256];
                    file.RequireReady();
                    await store.ReadVerifiedAsync(file.Blob, temp);
                    await using var dest = await Entry("files/" + item.RelativePath).OpenAsync(db.Cancellation);
                    await temp.CopyToAsync(dest, db.Cancellation);
                }
            }
            var blob = await storage.PutAsync(stream, await ContentStore.DigestAsync(stream, db.Cancellation), "application/zip", db.Cancellation);
            await db.TransactionAsync(async () =>
            {
                var status = await db.RequiredAsync<string>("SELECT status FROM export_jobs WHERE id=@id FOR UPDATE", new { id });
                if (status != "RUNNING") return false;
                await db.RequireDatasetAsync(job.DatasetId);
                var file = await store.RegisterAsync(blob, "application/zip");
                await db.ExecuteAsync("""
                    UPDATE export_jobs SET artifact_file_object_id=@fileObjectId,status='COMPLETED',updated_at=now() WHERE id=@id
                    """, new { id, file.FileObjectId });
                await db.AuditAsync("EXPORT_COMPLETED", "EXPORT", id, new { dataset_id = job.DatasetId });
                return true;
            });
        }
        catch (Exception ex) when (ex is MedProvenanceException or InvalidDataException or ProtocolException)
        {
            var code = ex is MedProvenanceException e ? e.Code : ErrorCodes.ManifestMismatch;
            await db.ExecuteAsync("""
                UPDATE export_jobs SET status='FAILED',error_code=@code,updated_at=now() WHERE id=@id AND status IN ('PENDING','RUNNING')
                """, new { id, code });
        }
    }
}
