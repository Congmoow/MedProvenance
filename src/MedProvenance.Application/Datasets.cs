using MedProvenance.Domain;

namespace MedProvenance.Application;

public sealed record CreateDataset(string Name, string DataType, string Description = "");
public sealed record Dataset(Guid Id, string Name, string Description, string DataType, Guid OwnerId,
    string Status, DateTime CreatedAt, DateTime UpdatedAt, string MembershipRole)
{
    public Guid? MainCommitId { get; init; }
    public string? HeadLabel { get; init; }
    public long EntryCount { get; init; }
    public long CaseCount { get; init; }
    public long TotalBytes { get; init; }
    public Guid? CoverObjectId { get; init; }
    public string? ReleaseStatus { get; init; }
}

public sealed record DatasetRef(Guid Id, Guid DatasetId, string Name, Guid? TargetCommitId, Guid UpdatedBy,
    long LockVersion, DateTime UpdatedAt, string Kind, string State, Guid? ForkCommitId, string? ForkManifestDigest,
    Guid? OriginRefId, Guid? OriginHeadCommitId, long? OriginRefLockVersion, string Purpose, Guid CreatedBy,
    DateTime CreatedAt, Guid? ArchivedBy, DateTime? ArchivedAt);

public sealed class Datasets(PlatformSession db)
{
    public Task<Dataset> CreateAsync(WriteKey key, CreateDataset input)
    {
        if (db.User.PlatformRole is not ("RESEARCHER" or "DATA_STEWARD")) throw Errors.Denied();
        if (string.IsNullOrWhiteSpace(input.Name) || input.Name.EnumerateRunes().Count() > 200
            || input.Description is null || input.DataType is not ("DICOM" or "NIFTI" or "MIXED"))
            throw Errors.Invalid();

        return db.WriteAsync(key, input, 201, async () =>
        {
            var actor = db.User.Id;
            var id = Guid.CreateVersion7();
            var dataset = await db.RequiredAsync<Dataset>("""
                INSERT INTO datasets(id,name,description,data_type,owner_id,status,created_at,updated_at)
                VALUES (@id,@name,@description,@dataType,@actor,'ACTIVE',now(),now()) RETURNING *,'OWNER'::text AS membership_role
                """, new { id, input.Name, input.Description, input.DataType, actor });
            await db.ExecuteAsync("""
                INSERT INTO dataset_members(dataset_id,user_id,role,granted_by,created_at)
                VALUES (@id,@actor,'OWNER',@actor,now());
                INSERT INTO dataset_refs(id,dataset_id,name,target_commit_id,updated_by,lock_version,updated_at,
                                         kind,state,purpose,created_by,created_at)
                VALUES (@refId,@id,'main',NULL,@actor,0,now(),'MAIN','ACTIVE','main',@actor,now());
                """, new { id, actor, refId = Guid.CreateVersion7() });
            await db.AuditAsync("DATASET_CREATED", "DATASET", id);
            return dataset;
        });
    }

    public async Task<Dataset> GetAsync(Guid id)
    {
        if (id == Guid.Empty) throw Errors.Invalid();
        var row = await db.OneAsync<Dataset>("""
            SELECT d.*,m.role AS membership_role FROM datasets d JOIN dataset_members m ON m.dataset_id=d.id
            WHERE d.id=@id AND m.user_id=@actor
            """, new { id, actor = db.User.Id }) ?? throw Errors.Hidden();
        return (await WithSummariesAsync([row])).Single();
    }

    private sealed record Summary(Guid DatasetId, Guid Id, string Label, long EntryCount, long CaseShardCount,
        long TotalBytes, Guid? CoverObjectId, string? ReleaseStatus);

    public async Task<List<Dataset>> ListAsync(Position? after, int take)
    {
        var datasets = await db.ManyAsync<Dataset>("""
            SELECT d.*,m.role AS membership_role FROM datasets d JOIN dataset_members m ON m.dataset_id=d.id
            WHERE m.user_id=@actor AND (CAST(@at AS timestamptz) IS NULL OR (d.created_at,d.id)<(@at,@last))
            ORDER BY d.created_at DESC,d.id DESC LIMIT @take
            """, new { actor = db.User.Id, at = after?.CreatedAt, last = after?.Id, take });
        return await WithSummariesAsync(datasets);
    }

    private async Task<List<Dataset>> WithSummariesAsync(List<Dataset> datasets)
    {
        if (datasets.Count == 0) return datasets;
        var summaries = await db.ManyAsync<Summary>("""
            SELECT c.dataset_id,c.id,c.label,m.entry_count,m.case_shard_count,
                coalesce((SELECT sum(e.size_bytes) FROM manifest_entries e WHERE e.manifest_id=m.id),0)::bigint AS total_bytes,
                (SELECT e.object_id FROM manifest_entries e JOIN file_objects f ON f.id=e.file_object_id
                 WHERE e.manifest_id=m.id AND e.role='image' AND f.content_status='READY'
                 ORDER BY e.object_id LIMIT 1) AS cover_object_id,
                (SELECT status FROM release_records WHERE commit_id=c.id ORDER BY created_at DESC LIMIT 1) AS release_status
            FROM dataset_refs r JOIN dataset_commits c ON r.target_commit_id=c.id
            JOIN manifests m ON c.id=m.commit_id WHERE r.kind='MAIN' AND r.dataset_id=ANY(@ids)
            """, new { ids = datasets.Select(d => d.Id).ToArray() });
        var byId = summaries.ToDictionary(s => s.DatasetId);
        return datasets.Select(d => byId.TryGetValue(d.Id, out var h) ? d with
        {
            MainCommitId = h.Id,
            HeadLabel = h.Label,
            EntryCount = h.EntryCount,
            CaseCount = h.CaseShardCount,
            TotalBytes = h.TotalBytes,
            CoverObjectId = h.CoverObjectId,
            ReleaseStatus = h.ReleaseStatus
        } : d).ToList();
    }

    public async Task<List<DatasetRef>> RefsAsync(Guid id, Position? after, int take, bool branches = false)
    {
        await db.RequireDatasetAsync(id);
        return await db.ManyAsync<DatasetRef>("""
            SELECT r.* FROM dataset_refs r JOIN dataset_members m ON m.dataset_id=r.dataset_id
            WHERE r.dataset_id=@id AND m.user_id=@actor AND (NOT @branches OR r.kind='WORK')
             AND (CAST(@at AS timestamptz) IS NULL OR (r.created_at,r.id)<(@at,@last))
            ORDER BY r.created_at DESC,r.id DESC LIMIT @take
            """, new { id, actor = db.User.Id, at = after?.CreatedAt, last = after?.Id, take, branches });
    }
}
