using MedProvenance.Domain;

namespace MedProvenance.Application;

public sealed record DatasetUpdate(string? Name = null, string? Description = null, string? Status = null);
public sealed record MemberGrant(Guid UserId, string Role);
public sealed record DatasetMember(Guid UserId, string Role, DateTime CreatedAt);
public sealed record AuditEvent(Guid Id, string Action, string ResourceType, Guid ResourceId, DateTime CreatedAt);

public sealed class Collaboration(PlatformSession db, Workspaces workspaces, Datasets datasets)
{
    public Task<Dataset> UpdateAsync(Guid dataset, DatasetUpdate input, WriteKey key) =>
        db.WriteAsync(key, input, 200, async () =>
        {
            if (input is { Name: null, Description: null, Status: null } || input.Status is not (null or "ACTIVE" or "ARCHIVED")
                || input.Name != null && (string.IsNullOrWhiteSpace(input.Name) || input.Name.EnumerateRunes().Count() > 200))
                throw Errors.Invalid();
            var row = await db.OneAsync<Dataset>("""
                UPDATE datasets SET name=coalesce(@name,name),description=coalesce(@description,description),
                    status=coalesce(@status,status),updated_at=now()
                WHERE id=@dataset AND status='ACTIVE' AND owner_id=@actor RETURNING *,'OWNER'::text AS membership_role
                """, new { input.Name, input.Description, input.Status, dataset, actor = db.User.Id })
                ?? throw Errors.Conflict(ErrorCodes.InvalidStateTransition);
            await db.AuditAsync(row.Status == "ARCHIVED" ? "DATASET_ARCHIVED" : "DATASET_UPDATED", "DATASET", dataset);
            return await datasets.GetAsync(dataset);
        }, () => db.RequireDatasetAsync(dataset, owner: true));

    public async Task<List<DatasetMember>> MembersAsync(Guid dataset, Position? after, int take)
    {
        await db.RequireDatasetAsync(dataset, owner: true);
        return await db.ManyAsync<DatasetMember>("""
            SELECT user_id,role,created_at FROM dataset_members WHERE dataset_id=@dataset
              AND (CAST(@at AS timestamptz) IS NULL OR (created_at,user_id)<(@at,@last))
            ORDER BY created_at DESC,user_id DESC LIMIT @take
            """, new { dataset, at = after?.CreatedAt, last = after?.Id, take });
    }

    public Task<DatasetMember> ChangeMembershipAsync(Guid dataset, Guid user, string? role, WriteKey key) =>
        db.WriteAsync(key, new { user, role }, 200, async () =>
        {
            if (role is not (null or "VIEWER" or "EDITOR" or "REVIEWER") || user == Guid.Empty)
                throw Errors.Invalid();
            if (user == db.User.Id) throw Errors.Denied();
            var recipient = new { dataset, user, role, actor = db.User.Id };
            DatasetMember? member;
            if (role == null)
            {
                member = await db.OneAsync<DatasetMember>("""
                    DELETE FROM dataset_members WHERE dataset_id=@dataset AND user_id=@user AND role<>'OWNER'
                    RETURNING user_id,role,created_at
                    """, recipient);
            }
            else
            {
                member = await db.OneAsync<DatasetMember>("""
                    INSERT INTO dataset_members(dataset_id,user_id,role,granted_by,created_at)
                    SELECT @dataset,id,@role,@actor,now() FROM users WHERE id=@user AND status='ACTIVE'
                    ON CONFLICT(dataset_id,user_id) DO UPDATE SET role=excluded.role,granted_by=excluded.granted_by
                      WHERE dataset_members.role<>'OWNER'
                    RETURNING user_id,role,created_at
                    """, recipient);
            }
            if (member == null) throw Errors.Hidden();
            await db.AuditAsync(role == null ? "MEMBER_REVOKED" : "MEMBER_GRANTED", "DATASET", dataset,
                new { user_id = user, role = member.Role });
            return member;
        }, () => db.RequireDatasetAsync(dataset, edit: true, owner: true));

    public async Task<List<Workspace>> ListAsync(Guid dataset, Position? after, int take)
    {
        var access = await db.RequireDatasetAsync(dataset);
        if (access.Role is not ("OWNER" or "EDITOR") || db.User.PlatformRole == "REVIEWER") return [];
        return await db.ManyAsync<Workspace>("""
            SELECT * FROM workspaces WHERE dataset_id=@dataset AND owner_id=@actor AND status<>'CLOSED'
              AND (CAST(@at AS timestamptz) IS NULL OR (created_at,id)<(@at,@last))
            ORDER BY created_at DESC,id DESC LIMIT @take
            """, new { dataset, actor = db.User.Id, at = after?.CreatedAt, last = after?.Id, take });
    }

    public Task<Workspace> CloseAsync(Guid workspace, RefreshInput input, WriteKey key) =>
        db.WriteAsync(key, input, 200, async () =>
        {
            var ws = await workspaces.GetAsync(workspace, true, true);
            Workspaces.CheckOpen(ws, input.ExpectedWorkspaceLockVersion);
            var updated = await db.RequiredAsync<Workspace>("""
                UPDATE workspaces SET status='CLOSED',lock_version=lock_version+1,updated_at=now()
                 WHERE id=@workspace RETURNING *
                """, new { workspace });
            await db.AuditAsync("WORKSPACE_CLOSED", "WORKSPACE", workspace);
            return updated;
        }, () => workspaces.GetAsync(workspace, true));

    public async Task<List<AuditEvent>> AuditAsync(Guid dataset, Position? after, int take)
    {
        var access = await db.RequireDatasetAsync(dataset);
        if (access.Role is not ("OWNER" or "REVIEWER") && db.User.PlatformRole != "SYS_ADMIN") throw Errors.Denied();
        return await db.ManyAsync<AuditEvent>("""
            SELECT a.id,a.action,a.resource_type,a.resource_id,a.created_at
            FROM audit_events a WHERE (CAST(@at AS timestamptz) IS NULL OR (a.created_at,a.id)<(@at,@last)) AND (
                (a.resource_type='DATASET' AND a.resource_id=@dataset)
                OR (a.resource_type IN ('SUBJECT','FILE_OBJECT') AND a.after_json->>'dataset_id'=@key)
                OR (a.resource_type='WORKSPACE' AND EXISTS(
                    SELECT 1 FROM workspaces w WHERE w.id=a.resource_id AND w.dataset_id=@dataset))
                OR (a.resource_type='REF' AND EXISTS(
                    SELECT 1 FROM dataset_refs r WHERE r.id=a.resource_id AND r.dataset_id=@dataset))
                OR (a.resource_type='COMMIT' AND EXISTS(
                    SELECT 1 FROM dataset_commits c WHERE c.id=a.resource_id AND c.dataset_id=@dataset))
                OR (a.resource_type='VERIFICATION' AND EXISTS(
                    SELECT 1 FROM verification_records v JOIN dataset_commits c ON c.id=v.commit_id
                      WHERE v.id=a.resource_id AND c.dataset_id=@dataset))
                OR (a.resource_type='CHAIN_ANCHOR' AND EXISTS(
                    SELECT 1 FROM chain_anchors ca WHERE ca.id=a.resource_id AND ca.dataset_id=@dataset))
                OR (a.resource_type IN ('EXPERIMENT','EXPORT') AND a.after_json->>'dataset_id'=@key)
            ) ORDER BY a.created_at DESC,a.id DESC LIMIT @take
            """, new { dataset, key = dataset.ToString(), at = after?.CreatedAt, last = after?.Id, take });
    }
}
