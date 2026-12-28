using MedProvenance.Protocol;
using Npgsql;
using NpgsqlTypes;
using static NpgsqlTypes.NpgsqlDbType;

namespace MedProvenance.Infrastructure;

// 三次 COPY 与版本头及引用推进共用同一连接和事务。每条语句只触发一次成员校验。
internal sealed class SnapshotWriter(NpgsqlConnection connection, CancellationToken ct)
{
    public async Task WriteChangesAsync(Guid changeset, Change[] items, Dictionary<string, Guid> ids)
    {
        await using var writer = await connection.BeginBinaryImportAsync("""
            COPY changeset_items(changeset_id,object_id,change_type,before_file_object_id,after_file_object_id,
              before_path,after_path,before_state_json,after_state_json) FROM STDIN (FORMAT BINARY)
            """, ct);
        foreach (var item in items)
        {
            await writer.StartRowAsync(ct);
            await writer.WriteAsync(changeset, Uuid, ct);
            await writer.WriteAsync(item.ObjectId, Uuid, ct);
            await writer.WriteAsync(item.ChangeType, Text, ct);
            foreach (var state in new[] { item.BeforeState, item.AfterState })
            {
                if (state == null) await writer.WriteNullAsync(ct);
                else await writer.WriteAsync(ids[state.Sha256], Uuid, ct);
            }
            await NullableString(writer, item.BeforeState?.RelativePath, Text);
            await NullableString(writer, item.AfterState?.RelativePath, Text);
            await NullableString(writer, item.BeforeState == null ? null : CanonicalJson.Text(item.BeforeState), Jsonb);
            await NullableString(writer, item.AfterState == null ? null : CanonicalJson.Text(item.AfterState), Jsonb);
        }
        await writer.CompleteAsync(ct);
    }

    private async Task NullableString(NpgsqlBinaryImporter writer, string? value, NpgsqlDbType type)
    {
        if (value == null) await writer.WriteNullAsync(ct);
        else await writer.WriteAsync(value, type, ct);
    }

    public async Task WriteMembersAsync(Guid commit, Guid manifest, ObjectState[] states, ManifestEntry[] entries,
        Dictionary<string, Guid> ids)
    {
        await using (var writer = await connection.BeginBinaryImportAsync("""
            COPY commit_items(commit_id,object_id,file_object_id,case_id,format,relative_path,role,metadata_snapshot)
            FROM STDIN (FORMAT BINARY)
            """, ct))
        {
            foreach (var s in states)
            {
                await writer.StartRowAsync(ct);
                await writer.WriteAsync(commit, Uuid, ct);
                await writer.WriteAsync(s.ObjectId, Uuid, ct);
                await writer.WriteAsync(ids[s.Sha256], Uuid, ct);
                await writer.WriteAsync(s.CaseId, Text, ct);
                await writer.WriteAsync(s.Format, Text, ct);
                await writer.WriteAsync(s.RelativePath, Text, ct);
                await writer.WriteAsync(s.Role.ToUpperInvariant(), Text, ct);
                await writer.WriteAsync(CanonicalJson.Text(s.MetadataSnapshot), Jsonb, ct);
            }
            await writer.CompleteAsync(ct);
        }
        await using (var writer = await connection.BeginBinaryImportAsync("""
            COPY manifest_entries(manifest_id,object_id,case_id,format,relative_path,role,file_object_id,size_bytes,
                sha256,metadata_digest,semantic_metadata_digest,leaf_hash) FROM STDIN (FORMAT BINARY)
            """, ct))
        {
            foreach (var e in entries)
            {
                await writer.StartRowAsync(ct);
                await writer.WriteAsync(manifest, Uuid, ct);
                await writer.WriteAsync(e.ObjectId, Uuid, ct);
                await writer.WriteAsync(e.CaseId, Text, ct);
                await writer.WriteAsync(e.Format, Text, ct);
                await writer.WriteAsync(e.RelativePath, Text, ct);
                await writer.WriteAsync(e.Role, Text, ct);
                await writer.WriteAsync(ids[e.Sha256], Uuid, ct);
                await writer.WriteAsync(e.SizeBytes, Bigint, ct);
                await writer.WriteAsync(e.Sha256, Text, ct);
                await writer.WriteAsync(e.MetadataDigest, Text, ct);
                await NullableString(writer, e.SemanticMetadataDigest, Text);
                await writer.WriteAsync(Convert.ToHexStringLower(MerkleTree.Leaf(e)), Text, ct);
            }
            await writer.CompleteAsync(ct);
        }
    }
}
