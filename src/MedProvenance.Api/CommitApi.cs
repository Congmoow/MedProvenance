using System.Security.Cryptography;
using MedProvenance.Application;
using Microsoft.AspNetCore.DataProtection;

namespace MedProvenance.Api;

internal sealed class SnapshotPage
{
    private readonly ITimeLimitedDataProtector _protector;
    public Guid? Cursor { get; }
    public int Limit { get; }

    public SnapshotPage(HttpContext context, PlatformSession session, string scope)
    {
        var query = context.Request.Query;
        Limit = 50;
        if (query.TryGetValue("limit", out var requested))
        {
            if (!int.TryParse(requested, out var n) || n is < 1 or > 200) throw Errors.Invalid();
            Limit = n;
        }
        _protector = context.RequestServices.GetRequiredService<IDataProtectionProvider>()
            .CreateProtector("MedProvenance.Snapshot.v1", session.User.Id.ToString(), context.Request.Path.Value!, scope)
            .ToTimeLimitedDataProtector();
        if (!query.TryGetValue("cursor", out var value)) return;
        if (value.Count != 1 || value[0]!.Length is 0 or > 2048) throw Errors.Invalid();
        try { Cursor = Guid.Parse(_protector.Unprotect(value[0]!)); }
        catch (Exception e) when (e is CryptographicException or FormatException)
        { throw Errors.Invalid("分页凭据失效，请重新查询。"); }
    }

    public string? Trim<T>(List<T> results, Func<T, Guid> id, bool nextInclusive = false)
    {
        if (results.Count <= Limit) return null;
        var token = id(results[nextInclusive ? Limit : Limit - 1]);
        results.RemoveAt(Limit);
        return _protector.Protect(token.ToString(), TimeSpan.FromMinutes(15));
    }
}

internal static class CommitApi
{
    public static void MapCommits(this RouteGroupBuilder api)
    {
        api.MapPost("/workspaces/{id:guid}/commit", async (Guid id, CommitInput input, CommitRequests requests,
            HttpRequest req) => Results.Json(await requests.SubmitAsync(id, input, req.Key()), statusCode: 202))
            .WithName("createCommit");
        api.MapGet("/commit-requests/{id:guid}", async (Guid id, CommitRequests requests) =>
            Results.Ok(await requests.GetAsync(id))).WithName("getCommitRequest");
        var commits = api.MapGroup("/datasets/{dataset:guid}/commits");
        commits.MapGet("", async (Guid dataset, Guid ref_id, History history, PlatformSession db, HttpContext http) =>
        {
            var page = new SnapshotPage(http, db, ref_id.ToString());
            var items = await history.ListAsync(dataset, ref_id, page.Cursor, page.Limit + 1);
            var cursor = page.Trim(items, x => x.Id, true);
            return Results.Ok(new Page<CommitInfo>(items, cursor, cursor != null));
        }).WithName("listHistory");
        commits.MapGet("/{id:guid}", async (Guid dataset, Guid id, History history) =>
            Results.Ok(await history.ReadAsync(dataset, id))).WithName("getCommit");
        commits.MapGet("/{id:guid}/objects", async (Guid dataset, Guid id, History history, PlatformSession db, HttpContext http) =>
        {
            var commit = await history.ReadAsync(dataset, id);
            var page = new SnapshotPage(http, db, commit.ManifestDigest);
            var items = await history.EntriesAsync(id, page.Cursor ?? Guid.Empty, page.Limit + 1);
            var cursor = page.Trim(items, x => x.ObjectId);
            return Results.Ok(new { items, commit_id = id, commit.ManifestDigest, next_cursor = cursor, has_more = cursor != null });
        }).WithName("listCommitObjects");
        commits.MapGet("/{id:guid}/changeset", async (Guid dataset, Guid id, History history, PlatformSession db, HttpContext http) =>
        {
            var commit = await history.ReadAsync(dataset, id);
            var head = await history.ChangesetAsync(commit.ChangesetId);
            var page = new SnapshotPage(http, db, commit.ChangesetDigest);
            var items = await history.ChangesAsync(commit.ChangesetId, page.Cursor ?? Guid.Empty, page.Limit + 1);
            var cursor = page.Trim(items, x => x.ObjectId);
            return Results.Ok(new
            {
                id = commit.ChangesetId,
                dataset_id = dataset,
                commit_id = id,
                changeset_schema_version = "1.0",
                commit.ChangesetDigest,
                head.ChangesetObjectId,
                commit.ParentCommitId,
                head.ParentManifestDigest,
                author_id = commit.CreatedBy,
                commit.AuthoredAt,
                commit.Message,
                commit.RestoredFromCommitId,
                head.RestoredFromManifestDigest,
                head.ItemCount,
                items,
                next_cursor = cursor,
                has_more = cursor != null
            });
        }).WithName("getCommitChangeset");
        commits.MapGet("/{id:guid}/diff", async (Guid dataset, Guid id, Guid against, History history, PlatformSession db, HttpContext http) =>
        {
            var commit = await history.ReadAsync(dataset, id);
            var basis = await history.ReadAsync(dataset, against);
            var page = new SnapshotPage(http, db, $"{commit.ManifestDigest}/{basis.ManifestDigest}");
            var items = await history.DiffAsync(id, against, page.Cursor ?? Guid.Empty, page.Limit + 1);
            var cursor = page.Trim(items, x => x.ObjectId);
            return Results.Ok(new
            {
                dataset_id = dataset,
                commit_id = id,
                against_commit_id = against,
                commit.ManifestDigest,
                against_manifest_digest = basis.ManifestDigest,
                items,
                next_cursor = cursor,
                has_more = cursor != null
            });
        }).WithName("diffCommit");
    }
}
