using System.Text.Json;
using MedProvenance.Application;

namespace MedProvenance.Api;

internal static class WorkspaceApi
{
    public static void MapWorkspaces(this RouteGroupBuilder api)
    {
        api.MapPost("/datasets/{id:guid}/workspaces", async (Guid id, NewWorkspace input, Workspaces service, HttpRequest req) =>
            Results.Json(await service.CreateAsync(id, input, req.Key()), statusCode: 201)).WithName("createWorkspace");

        var workspaces = api.MapGroup("/workspaces/{id:guid}");
        workspaces.MapGet("", async (Guid id, Workspaces service) => Results.Ok(await service.GetAsync(id)))
            .WithName("getWorkspace");
        workspaces.MapGet("/changes", (Guid id, Workspaces service, PlatformSession db, HttpContext ctx) =>
            db.TransactionAsync(async () =>
            {
                var ws = await service.GetAsync(id, locked: true);
                return await HttpContract.PageAsync<ChangePageItem>(ctx, db, (p, n) => service.ChangesAsync(ws, p, n),
                    c => new(c.CreatedAt, c.Id), ws.LockVersion.ToString(), c => JsonSerializer.Deserialize<JsonElement>(c.Value));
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
        workspaces.MapGet("/staging", async (Guid id, Workspaces service) =>
            Results.Ok(await service.ReadStageAsync(id))).WithName("getStagingIndex");
        workspaces.MapPost("/staging", async (Guid id, Stage input, Workspaces service, HttpRequest req) =>
            Results.Ok(await service.StageAsync(id, input, req.Key()))).WithName("stageChanges");
        workspaces.MapPost("/staging:unstage-batch", async (Guid id, Unstage input, Workspaces service, HttpRequest req) =>
            Results.Ok(await service.StageAsync(id, new(input.ExpectedWorkspaceLockVersion, input.ObjectIds, input.UnstageAll),
                req.Key(), true))).WithName("unstageChangesBatch");
        workspaces.MapDelete("/staging/{objectId:guid}", async (Guid id, Guid objectId, long expected_workspace_lock_version,
            Workspaces service, HttpRequest req) =>
            Results.Ok(await service.StageAsync(id, new(expected_workspace_lock_version, [objectId]), req.Key(), true)))
            .WithName("unstageObject");
        workspaces.MapGet("/staging/preview", async (Guid id, Workspaces service) =>
            Results.Ok(await service.PreviewAsync(id))).WithName("previewStaging");
    }
}
