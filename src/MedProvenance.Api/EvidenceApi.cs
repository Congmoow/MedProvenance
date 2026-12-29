using System.IO.Compression;
using System.Security.Cryptography;
using System.Text.Json;
using MedProvenance.Application;
using MedProvenance.Infrastructure;
using MedProvenance.Protocol;
using Microsoft.AspNetCore.DataProtection;

namespace MedProvenance.Api;

internal sealed record DownloadTicket(Guid Dataset, Guid Commit, string Digest, string Kind, Guid? ObjectId = null);
internal sealed class Downloads(IDataProtectionProvider provider, PlatformSession db,
    EvidenceService evidence, ContentStore store, History history)
{
    private ITimeLimitedDataProtector Protector => provider.CreateProtector(
        "MedProvenance.Content.v1", db.User.Id.ToString()).ToTimeLimitedDataProtector();

    public string Issue(Guid dataset, Guid commit, string digest, string kind, DateTimeOffset expiry, Guid? objectId = null)
    {
        var ticket = new DownloadTicket(dataset, commit, digest, kind, objectId);
        return "/api/v1/downloads/" + Protector.Protect(ContractJson.Encode(ticket), expiry);
    }

    public async Task<IResult> BundleAsync(CommitInfo commit, EvidenceSource source)
    {
        var verified = await evidence.LoadAsync(commit, source);
        var expires = DateTimeOffset.UtcNow.AddMinutes(10);
        var objects = new List<object>();
        foreach (var digest in verified.Replay.Objects.Order(StringComparer.Ordinal))
        {
            var file = await store.ByDigestAsync(digest);
            objects.Add(new
            {
                sha256 = digest,
                size_bytes = file.SizeBytes,
                expires_at = expires,
                download_url = Issue(commit.DatasetId, commit.Id, digest, "PROTOCOL", expires)
            });
        }
        return Results.Ok(new
        {
            evidence_bundle_object_id = source.ObjectId,
            evidence_bundle_digest = source.Digest,
            verified.Descriptor,
            objects,
            bundle_download_url = Issue(commit.DatasetId, commit.Id, source.Digest, "BUNDLE", expires),
            expires_at = expires
        });
    }

    public async Task<IResult> OpenAsync(string token, int? frame, double? center, double? width)
    {
        DownloadTicket item;
        DateTimeOffset expiration;
        try { item = CanonicalJson.Decode<DownloadTicket>(Protector.Unprotect(token, out expiration)); }
        catch (Exception e) when (e is CryptographicException or FormatException or JsonException) { throw Errors.Hidden(); }
        var detail = await history.ReadAsync(item.Dataset, item.Commit);
        var temp = PrivateSpool.Create();
        try
        {
            if (item.Kind == "BUNDLE")
            {
                var source = await evidence.FindAsync(detail.Id);
                if (source == null || source.Digest != item.Digest) throw Errors.Hidden();
                var bundle = await evidence.LoadAsync(detail, source);
                using (var zip = new ZipArchive(temp, ZipArchiveMode.Create, true))
                {
                    async Task Add(string name, string digest)
                    {
                        await using var content = await evidence.OpenAsync(digest);
                        if (await ContentStore.DigestAsync(content, db.Cancellation) != digest) throw new InvalidDataException();
                        await using var destination = await zip.CreateEntry(name, CompressionLevel.Fastest).OpenAsync(db.Cancellation);
                        await content.CopyToAsync(destination, db.Cancellation);
                    }
                    await Add("bundle.json", source.Digest);
                    foreach (var digest in bundle.Replay.Objects.Order(StringComparer.Ordinal))
                        await Add("objects/" + digest, digest);
                }
                temp.Position = 0;
                return Results.Stream(temp, "application/zip", $"evidence-{item.Commit:D}.zip");
            }
            if (item.Kind is not ("PROTOCOL" or "CONTENT" or "EXPORT" or "REPORT" or "INDEX" or "THUMBNAIL" or "OHIF")) throw Errors.Hidden();
            var file = await store.ByDigestAsync(item.Digest);
            file.RequireReady();
            if (item.Kind == "EXPORT")
            {
                var access = await db.RequiredAsync<bool>("""
                    SELECT EXISTS(SELECT 1 FROM export_jobs j WHERE j.commit_id=@commit
                        AND j.artifact_file_object_id=@fileObjectId AND j.status='COMPLETED'
                        AND j.requested_by_user_id=@actor AND NOT EXISTS(
                            SELECT 1 FROM commit_items i JOIN file_objects f ON f.id=i.file_object_id
                            WHERE i.commit_id=j.commit_id AND j.object_ids_json ? i.object_id::text
                              AND f.content_status<>'READY'))
                    """, new { item.Commit, file.FileObjectId, actor = db.User.Id });
                if (!access) throw Errors.Hidden();
            }
            if (item.Kind is "CONTENT" or "THUMBNAIL" or "OHIF")
            {
                var member = await db.RequiredAsync<bool>("""
                    SELECT EXISTS(SELECT 1 FROM commit_items WHERE commit_id=@commit AND file_object_id=@id AND object_id=@objectId)
                    """, new { item.Commit, item.ObjectId, id = file.FileObjectId });
                if (!member) throw Errors.Hidden();
            }
            if (item.Kind == "OHIF")
            {
                await temp.DisposeAsync();
                // 读取序列目录不能续期。每张切片沿用当前用户的原始查看器授权截止时间。
                return Results.Ok(await Viewer.DicomJsonAsync(item, db, store, (id, digest) =>
                    Issue(item.Dataset, item.Commit, digest, "CONTENT", expiration, id)));
            }
            await store.ReadVerifiedAsync(file.Blob, temp);
            if (item.Kind == "THUMBNAIL")
            {
                await using (temp)
                {
                    if (frame is < 0 || width is <= 0 || (center != null && !double.IsFinite(center.Value))
                        || (width != null && !double.IsFinite(width.Value))) throw Errors.Invalid();
                    var mask = await db.RequiredAsync<bool>("""
                        SELECT role='ANNOTATION' FROM commit_items WHERE commit_id=@commit AND object_id=@objectId
                        """, new { item.Commit, item.ObjectId });
                    var preview = Imaging.SlicePreview.Open(temp, frame, center, width, mask);
                    if (frame >= preview.FrameCount) throw Errors.Invalid();
                    return Results.File(FramePng.Encode(preview), "image/png");
                }
            }
            return Results.Stream(temp, file.MediaType, file.Sha256, enableRangeProcessing: true);
        }
        catch
        {
            await temp.DisposeAsync();
            throw;
        }
    }
}

internal static class EvidenceApi
{
    public static void MapEvidence(this RouteGroupBuilder api)
    {
        var commits = api.MapGroup("/datasets/{dataset:guid}/commits/{id:guid}");
        commits.MapPost("/exports", async (Guid dataset, Guid id, ExportInput input, Exports exports, HttpRequest req) =>
            Results.Json((await exports.SubmitAsync(dataset, id, input, req.Key())).Response(), statusCode: 202))
            .WithName("createExport");
        api.MapGet("/exports/{id:guid}", async (Guid id, Exports exports, ContentStore store, Downloads files) =>
        {
            var job = await exports.GetAsync(id);
            if (job.ArtifactFileObjectId is not { } output) return Results.Ok(job.Response());
            var file = await store.InternalFileAsync(output);
            var expiry = DateTimeOffset.UtcNow.AddMinutes(10);
            return Results.Ok(job.Response(files.Issue(job.DatasetId, job.CommitId, file.Sha256, "EXPORT", expiry), expiry));
        }).WithName("getExport");
        commits.MapGet("/indexes", async (Guid dataset, Guid id, string? index_type, VersionIndexes service,
            Downloads files, PlatformSession db, HttpContext http) =>
        {
            await service.QueueAsync(dataset, id, index_type);
            var expiry = DateTimeOffset.UtcNow.AddMinutes(10);
            return await HttpContract.PageAsync<IndexRow>(http, db,
                (p, n) => service.ListAsync(id, index_type, p, n), row => new(row.BuiltAt!.Value, row.Id), index_type ?? "", row => new
                {
                    row.IndexType,
                    row.IndexDigest,
                    row.PayloadDigest,
                    payload_download_url = files.Issue(dataset, id, row.PayloadDigest!, "INDEX", expiry),
                    expires_at = expiry
                });
        }).WithName("listIndexes");
        commits.MapGet("/evidence", async (Guid dataset, Guid id, string expected_manifest_digest, History history,
            EvidenceService evidence, Downloads files) =>
        {
            var commit = await history.ReadAsync(dataset, id);
            if (commit.ManifestDigest != expected_manifest_digest) throw Errors.Conflict(Domain.ErrorCodes.ManifestMismatch);
            var source = await evidence.FindAsync(id);
            return source == null ? Results.Json((await evidence.QueueAsync(commit)).View(), statusCode: 202)
                : await files.BundleAsync(commit, source);
        }).WithName("resolveEvidence");
        commits.MapGet("/evidence/{digest}", async (Guid dataset, Guid id, string digest, History history,
            EvidenceService evidence, Downloads files) =>
        {
            var commit = await history.ReadAsync(dataset, id);
            var source = await evidence.FindAsync(id);
            if (source == null || source.Digest != digest) throw Errors.Hidden();
            return await files.BundleAsync(commit, source);
        }).WithName("getEvidence");
        api.MapGet("/evidence-jobs/{id:guid}", async (Guid id, EvidenceService evidence) =>
            Results.Ok((await evidence.JobAsync(id)).View())).WithName("getEvidenceJob");
        commits.MapPost("/verify", async (Guid dataset, Guid id, VerifyInput input, Verifications verify, HttpRequest req) =>
            Results.Json(await verify.StartAsync(dataset, id, input, req.Key()), statusCode: 202)).WithName("verifyCommit");
        api.MapGet("/verification/{id:guid}", async (Guid id, Verifications service, PlatformSession db,
            ContentStore store, Downloads files) =>
        {
            var result = await service.GetAsync(id);
            if (result.ReportObjectId is not { } reportId) return Results.Ok(result);
            var dataset = await db.RequiredAsync<Guid>("SELECT dataset_id FROM dataset_commits WHERE id=@commitId",
                new { result.CommitId });
            var file = await store.InternalFileAsync(reportId);
            var expiry = DateTimeOffset.UtcNow.AddMinutes(10);
            return Results.Ok(result with
            {
                ReportDownloadUrl = files.Issue(dataset, result.CommitId, file.Sha256, "REPORT", expiry),
                ReportExpiresAt = expiry
            });
        }).WithName("getVerification");
        commits.MapGet("/verifications", (Guid dataset, Guid id, Verifications service, PlatformSession db,
            HttpContext http) => HttpContract.PageAsync<Verification>(http, db,
                (p, n) => service.ListAsync(dataset, id, p, n), row => new(row.StartedAt, row.Id)))
            .WithName("listCommitVerifications");
        commits.MapGet("/objects/{objectId:guid}/viewer", async (Guid dataset, Guid id, Guid objectId, Viewer handler) =>
            Results.Ok(await handler.ResolveAsync(dataset, id, objectId))).WithName("resolveViewer");
        api.MapGet("/downloads/{token}", (string token, int? frame, double? center, double? width, Downloads files) =>
            files.OpenAsync(token, frame, center, width));
    }
}
