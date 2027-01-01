using System.Text.Json;
using MedProvenance.Application;
using MedProvenance.Domain;

namespace MedProvenance.Api;

internal static class WorkspaceApi
{
    private const string Review = "application/vnd.medprovenance.workspace-review+json";
    private const string Receipt = "application/vnd.medprovenance.staging-receipt+json";

    private static bool Requested(HttpContext context, string representation)
    {
        context.Response.Headers.Append("Vary", "Accept");
        return string.Equals(context.Request.Headers.Accept.ToString().Trim(), representation, StringComparison.OrdinalIgnoreCase);
    }

    private static IResult StageResult(HttpContext context, StagingIndex index) =>
        Requested(context, Receipt) ? Results.Json(new
        {
            index.WorkspaceId,
            index.WorkspaceLockVersion,
            index.StagingDigest,
            selected_object_count = index.Items.Count(x => x.Selected)
        }, contentType: Receipt) : Results.Ok(index);

    public static void MapWorkspaces(this RouteGroupBuilder api)
    {
        api.MapPost("/datasets/{id:guid}/workspaces", async (Guid id, NewWorkspace input, Workspaces service, HttpRequest req) =>
            Results.Json(await service.CreateAsync(id, input, req.Key()), statusCode: 201)).WithName("createWorkspace");

        var workspaces = api.MapGroup("/workspaces/{id:guid}");
        workspaces.MapGet("", async (Guid id, Workspaces service) => Results.Ok(await service.GetAsync(id)))
            .WithName("getWorkspace");
        workspaces.MapGet("/changes", (Guid id, Workspaces service, PlatformSession db, HttpContext ctx,
            string? actor_kind, string? source_layer, Guid? object_id, long? expected_workspace_lock_version) =>
            db.TransactionAsync(async () =>
            {
                var ws = await service.GetAsync(id, locked: true);
                var filter = new ChangeFilter(actor_kind, source_layer, actor_kind == null && source_layer == null);
                filter.Validate();
                if (object_id == Guid.Empty || expected_workspace_lock_version is < 0 or > 9007199254740991)
                    throw Errors.Invalid();
                if (expected_workspace_lock_version is long version && version != ws.LockVersion)
                    throw Errors.Conflict(ErrorCodes.WorkspaceMoved);
                var compact = Requested(ctx, Review);
                var scope = !compact && filter.AllChanges && object_id == null ? ws.LockVersion.ToString()
                    : JsonSerializer.Serialize(new { ws.LockVersion, filter, object_id, compact });
                var count = compact ? await service.ChangeCountAsync(ws, filter, object_id) : 0;
                return await HttpContract.PageAsync<ChangePageItem>(ctx, db,
                    (p, n) => service.ChangesAsync(ws, p, n, filter, object_id, compact), c => new(c.CreatedAt, c.Id), scope,
                    c => JsonSerializer.Deserialize<JsonElement>(c.Value),
                    compact ? (rows, cursor, more) => Results.Json(new
                    {
                        workspace_id = ws.Id,
                        workspace_lock_version = ws.LockVersion,
                        total_count = count,
                        items = rows.Select(c => JsonSerializer.Deserialize<JsonElement>(c.Value)),
                        next_cursor = cursor,
                        has_more = more
                    }, contentType: Review) : null);
            })).WithName("listWorkspaceChanges");
        workspaces.MapPost("/changes", async (Guid id, EditRequest input, Workspaces service, HttpRequest req) =>
        {
            var item = new Edit(input.ObjectId, input.AfterState, input.ActorKind, input.SourceLayer, input.ProvenanceMeta);
            var batch = new BatchEdit(input.ExpectedWorkspaceLockVersion, [item]);
            var result = await service.EditAsync(id, batch, req.Key(), true);
            return Results.Json(result.Items.Single(), statusCode: 201);
        }).WithName("recordChange");
        workspaces.MapPost("/changes:batch", async (Guid id, BatchEdit input, Workspaces service, HttpRequest req) =>
            Results.Ok(await service.EditAsync(id, input, req.Key()))).WithName("recordChangesBatch");
        workspaces.MapGet("/staging", async Task<IResult> (Guid id, Workspaces service, PlatformSession db,
            HttpContext ctx, long? expected_workspace_lock_version) =>
        {
            if (!Requested(ctx, Review))
                return Results.Ok(await service.ReadStageAsync(id));
            return await db.TransactionAsync(async () =>
            {
                var ws = await service.GetAsync(id, locked: true);
                if (expected_workspace_lock_version is null or < 0 or > 9007199254740991)
                    throw Errors.Invalid();
                if (expected_workspace_lock_version != ws.LockVersion)
                    throw Errors.Conflict(ErrorCodes.WorkspaceMoved);
                // 暂存摘要的每次变化都会推进工作区修订。游标还绑定用户、工作区路径及响应类型。
                return await HttpContract.PageAsync<Workspaces.RetainedItem>(ctx, db,
                    (after, take) => service.RetainedAsync(ws, after, take),
                    row => new(row.CreatedAt, row.ObjectId), $"retained/{ws.LockVersion}",
                    respond: (rows, cursor, more) => Results.Json(new
                    {
                        workspace_id = ws.Id,
                        workspace_lock_version = ws.LockVersion,
                        items = rows,
                        next_cursor = cursor,
                        has_more = more
                    }, contentType: Review));
            });
        }).WithName("getStagingIndex");
        workspaces.MapPost("/staging", async (Guid id, Stage input, Workspaces service, HttpRequest req) =>
            StageResult(req.HttpContext, await service.StageAsync(id, input, req.Key()))).WithName("stageChanges");
        workspaces.MapPost("/staging:unstage-batch", async (Guid id, Unstage input, Workspaces service, HttpRequest req) =>
            StageResult(req.HttpContext, await service.StageAsync(id, new(input.ExpectedWorkspaceLockVersion, input.ObjectIds,
                input.UnstageAll, ChangeFilter: input.ChangeFilter),
                req.Key(), true))).WithName("unstageChangesBatch");
        workspaces.MapDelete("/staging/{objectId:guid}", async (Guid id, Guid objectId, long expected_workspace_lock_version,
            Workspaces service, HttpRequest req) =>
            Results.Ok(await service.StageAsync(id, new(expected_workspace_lock_version, [objectId]), req.Key(), true)))
            .WithName("unstageObject");
        workspaces.MapGet("/staging/preview", async (Guid id, Workspaces service, HttpContext ctx) =>
        {
            var compact = Requested(ctx, Review);
            var body = await service.PreviewAsync(id, compact);
            return compact ? Results.Json(body, contentType: Review) : Results.Ok(body);
        }).WithName("previewStaging");
    }
}
