using System.IO.Compression;
using System.Security.Cryptography;
using System.Text.Json;
using MedProvenance.Application;
using MedProvenance.Infrastructure;
using MedProvenance.Protocol;
using Microsoft.AspNetCore.DataProtection;

namespace MedProvenance.Api;

internal sealed record DownloadTicket(Guid Dataset, Guid Commit, string Digest, string Kind);
internal sealed class Downloads(IDataProtectionProvider provider, PlatformSession db,
    EvidenceService evidence, ContentStore store, History history)
{
    private ITimeLimitedDataProtector Protector => provider.CreateProtector(
        "MedProvenance.Content.v1", db.User.Id.ToString()).ToTimeLimitedDataProtector();

    public string Issue(Guid dataset, Guid commit, string digest, string kind, DateTimeOffset expiry)
    {
        var ticket = new DownloadTicket(dataset, commit, digest, kind);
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

    public async Task<IResult> OpenAsync(string token)
    {
        DownloadTicket item;
        try { item = CanonicalJson.Decode<DownloadTicket>(Protector.Unprotect(token)); }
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
            if (item.Kind is not ("PROTOCOL" or "CONTENT" or "EXPORT" or "REPORT" or "INDEX")) throw Errors.Hidden();
            var file = await store.ByDigestAsync(item.Digest);
            file.RequireReady();
            if (item.Kind == "CONTENT")
            {
                var member = await db.RequiredAsync<bool>("""
                    SELECT EXISTS(SELECT 1 FROM commit_items WHERE commit_id=@commit AND file_object_id=@id)
                    """, new { item.Commit, id = file.FileObjectId });
                if (!member) throw Errors.Hidden();
            }
            await store.ReadVerifiedAsync(file.Blob, temp);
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
        api.MapGet("/verification/{id:guid}", async (Guid id, Verifications service) =>
            Results.Ok(await service.GetAsync(id))).WithName("getVerification");
        api.MapGet("/downloads/{token}", (string token, Downloads files) => files.OpenAsync(token));
    }
}
