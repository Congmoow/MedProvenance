using MedProvenance.Application;
using MedProvenance.Infrastructure;
using MedProvenance.Protocol;

namespace MedProvenance.Api;

internal static class WithdrawalApi
{
    public static void MapWithdrawals(this RouteGroupBuilder api)
    {
        api.MapGet("/datasets/{dataset:guid}/subjects/{subject:guid}/blast-radius",
            async (Guid dataset, Guid subject, Withdrawals withdrawals, PlatformSession db, HttpContext http) =>
        {
            var impact = await withdrawals.InspectAsync(dataset, subject);
            // 三类结果共享一个游标。分页期间若分支、发布或实验关系变化，必须重新检查。
            var page = new SnapshotPage(http, db, CanonicalJson.Digest(impact));
            var records = impact.Commits.Cast<object>().Concat(impact.Refs).Concat(impact.Experiments);
            static Guid Key(object item) => new(Convert.FromHexString(CanonicalJson.Digest(item)[..32]));
            var items = records.SkipWhile(x => page.Cursor.HasValue && Key(x) != page.Cursor)
                .Skip(page.Cursor.HasValue ? 1 : 0).Take(page.Limit + 1).ToList();
            var next = page.Trim(items, Key);
            return Results.Ok(new
            {
                dataset_id = dataset,
                subject_id = subject,
                impact.CaseId,
                affected_commits = items.OfType<AffectedCommit>(),
                affected_refs = items.OfType<AffectedRef>(),
                affected_experiments = items.OfType<AffectedExperiment>(),
                next_cursor = next,
                has_more = next != null
            });
        }).WithName("getSubjectBlastRadius");
        api.MapPost("/datasets/{dataset:guid}/subjects/{subject:guid}/redaction-workspace",
            async (Guid dataset, Guid subject, RedactionRequest input, Withdrawals service, HttpRequest request) =>
            Results.Json(await service.CreateAsync(dataset, subject, input, request.Key()), statusCode: 201))
            .WithName("createRedactionWorkspace");
    }
}
