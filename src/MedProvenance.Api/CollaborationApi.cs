using MedProvenance.Application;

namespace MedProvenance.Api;

internal static class CollaborationApi
{
    public static void MapCollaboration(this RouteGroupBuilder api)
    {
        var group = api.MapGroup("/datasets/{dataset:guid}");
        group.MapPatch("", async (Guid dataset, DatasetUpdate input, Collaboration service, HttpRequest req) =>
            Results.Ok(await service.UpdateAsync(dataset, input, req.Key()))).WithName("updateDataset");
        group.MapGet("/members", (Guid dataset, Collaboration service, PlatformSession db, HttpContext http) =>
            HttpContract.PageAsync<DatasetMember>(http, db, (p, n) => service.MembersAsync(dataset, p, n),
                x => new(x.CreatedAt, x.UserId))).WithName("listMembers");
        group.MapPost("/members", async (Guid dataset, MemberGrant input, Collaboration service, HttpRequest req) =>
            Results.Ok(await service.ChangeMembershipAsync(dataset, input.UserId, input.Role, req.Key()))).WithName("grantMember");
        group.MapDelete("/members/{user:guid}", async (Guid dataset, Guid user, Collaboration service, HttpRequest req) =>
            Results.Ok(await service.ChangeMembershipAsync(dataset, user, null, req.Key()))).WithName("revokeMember");
        group.MapGet("/workspaces", (Guid dataset, Collaboration service, PlatformSession db, HttpContext http) =>
            HttpContract.PageAsync<Workspace>(http, db, (p, n) => service.ListAsync(dataset, p, n),
                x => new(x.CreatedAt, x.Id))).WithName("listWorkspaces");
        api.MapPost("/workspaces/{id:guid}/close", async (Guid id, RefreshInput input, Collaboration service, HttpRequest req) =>
            Results.Ok(await service.CloseAsync(id, input, req.Key()))).WithName("closeWorkspace");
        group.MapGet("/audit-events", (Guid dataset, Collaboration service, PlatformSession db, HttpContext http) =>
            HttpContract.PageAsync<AuditEvent>(http, db, (p, n) => service.AuditAsync(dataset, p, n),
                x => new(x.CreatedAt, x.Id))).WithName("listAudit");
    }
}
