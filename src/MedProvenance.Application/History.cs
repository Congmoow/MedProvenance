using MedProvenance.Protocol;

namespace MedProvenance.Application;

public sealed record CommitInfo(Guid Id, Guid DatasetId, int CommitNumber, string Label, string Message, DateTime AuthoredAt,
    Guid? RestoredFromCommitId, string Status, Guid? ParentCommitId, Guid ChangesetId, string ChangesetDigest,
    string ManifestDigest, string MerkleRoot, Guid ManifestObjectId, string ManifestSchemaVersion, string MerkleSchemaVersion,
    long EntryCount, long CaseShardCount, Guid CreatedBy, DateTime CreatedAt, string CreatorDisplayName)
{
    // 只在血缘列表附上当前发布状态，不更改冻结的 Commit 详情。
    [System.Text.Json.Serialization.JsonIgnore(Condition = System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull)]
    public bool? HasRelease { get; init; }
}

public sealed record ChangesetHeader(Guid ChangesetObjectId, string? ParentManifestDigest,
    string? RestoredFromManifestDigest, long ItemCount);

public sealed class History(PlatformSession db)
{
    private const string Query = """
        SELECT c.id,c.dataset_id,c.commit_number,c.label,s.message,s.authored_at,s.restored_from_commit_id,c.status,
            c.parent_commit_id,c.changeset_id,s.changeset_digest,c.manifest_digest,c.merkle_root,c.manifest_object_id,
            m.manifest_schema_version,m.merkle_schema_version,m.entry_count,m.case_shard_count,c.created_by,c.created_at,
            u.display_name AS creator_display_name
        FROM dataset_commits c
        JOIN changesets s ON s.id=c.changeset_id
        JOIN manifests m ON m.commit_id=c.id
        JOIN users u ON u.id=c.created_by
        """;

    public async Task<CommitInfo> ReadAsync(Guid dataset, Guid id)
    {
        await db.RequireDatasetAsync(dataset);
        return await db.OneAsync<CommitInfo>(Query + " WHERE c.dataset_id=@dataset AND c.id=@id", new { dataset, id })
            ?? throw Errors.Hidden();
    }

    public async Task<List<CommitInfo>> ListAsync(Guid dataset, Guid branch, Guid? start, int take)
    {
        await db.RequireDatasetAsync(dataset);
        var reference = await db.OneAsync<DatasetRef>("SELECT * FROM dataset_refs WHERE dataset_id=@dataset AND id=@branch",
            new { dataset, branch }) ?? throw Errors.Hidden();
        var head = start ?? reference.TargetCommitId;
        if (head == null) return [];
        var versions = await db.ManyAsync<CommitInfo>("""
            WITH RECURSIVE versions AS (
                SELECT id,parent_commit_id,1 AS depth FROM dataset_commits WHERE id=@head AND dataset_id=@dataset
                UNION ALL
                SELECT c.id,c.parent_commit_id,v.depth+1 FROM versions v
                JOIN dataset_commits c ON c.id=v.parent_commit_id WHERE c.dataset_id=@dataset AND v.depth<@take
            )

            """ + Query + " JOIN versions v ON v.id=c.id ORDER BY v.depth", new { head, dataset, take });
        var released = (await db.ManyAsync<Guid>("""
            SELECT commit_id FROM release_records WHERE dataset_id=@dataset AND commit_id=ANY(@ids) AND status='RELEASED'
            """, new { dataset, ids = versions.Select(x => x.Id).ToArray() })).ToHashSet();
        return versions.Select(c => c with { HasRelease = released.Contains(c.Id) }).ToList();
    }

    public Task<List<ManifestEntry>> EntriesAsync(Guid commit, Guid after, int take) =>
        db.ManyAsync<ManifestEntry>("""
            SELECT e.object_id,e.case_id,e.role,e.format,e.relative_path,e.size_bytes,e.sha256,
                e.metadata_digest,e.semantic_metadata_digest
            FROM manifests m JOIN manifest_entries e ON e.manifest_id=m.id
            WHERE m.commit_id=@commit AND e.object_id > @after ORDER BY e.object_id LIMIT @take
            """, new { commit, after, take });

    public Task<ChangesetHeader> ChangesetAsync(Guid id) => db.RequiredAsync<ChangesetHeader>("""
        SELECT changeset_object_id,parent_manifest_digest,restored_from_manifest_digest,item_count
        FROM changesets WHERE id=@id
        """, new { id });

    public async Task<List<Change>> ChangesAsync(Guid id, Guid after, int take)
    {
        var raw = await db.ManyAsync<string>("""
            SELECT jsonb_build_object('object_id',object_id,'change_type',change_type,
                'before_state',before_state_json,'after_state',after_state_json)::text
            FROM changeset_items WHERE changeset_id=@id AND object_id > @after ORDER BY object_id LIMIT @take
            """, new { id, after, take });
        return raw.Select(CanonicalJson.Decode<Change>).ToList();
    }

    public async Task<List<Change>> DiffAsync(Guid commit, Guid against, Guid after, int take)
    {
        var ids = (await db.ManyAsync<Guid>("""
            SELECT object_id FROM commit_items WHERE commit_id IN (@commit,@against) AND object_id>@after
            GROUP BY object_id ORDER BY object_id LIMIT @take
            """, new { commit, against, after, take })).ToArray();
        var before = await SnapshotRows.LoadAsync(db, against, ids);
        var final = await SnapshotRows.LoadAsync(db, commit, ids);
        return ids.Select(id =>
        {
            var left = before.GetValueOrDefault(id);
            var right = final.GetValueOrDefault(id);
            return new Change(id, Change.Classify(left, right), left, right);
        }).ToList();
    }
}
