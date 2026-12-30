using System.Text.Json;
using MedProvenance.Protocol;

namespace MedProvenance.Application;

public sealed partial class Workspaces
{
    private sealed record Origin(string ActorKind, string SourceLayer, int Count);
    private sealed record Assessment(string Sha256, Guid? SeriesId, string? Outcome, bool Phi, bool Drift);

    // 来源计数针对工作区的全部当前变化。领域门禁只看基础快照与已冻结修订合成的候选快照。
    private async Task<(object, object, HashSet<Guid>)> ReviewAsync(Workspace ws, IReadOnlyDictionary<Guid, ObjectState> states,
        Guid[] fileIds, HashSet<string> blocked, SplitConflict[] leakage)
    {
        var origins = await db.ManyAsync<Origin>("""
            SELECT actor_kind,source_layer,count(*)::int AS count FROM workspace_changes
            WHERE workspace_id=@id AND change_type<>'UNCHANGED' GROUP BY actor_kind,source_layer
            """, new { ws.Id });
        var qc = await db.ManyAsync<Assessment>("""
            SELECT f.sha256,i.series_id,q.result->>'outcome' AS outcome,
                coalesce((q.result->'findings') ?| ARRAY['DECLARED_BURNED_IN','PIXEL_TEXT'],false) AS phi,
                coalesce((q.result->'findings') ?| ARRAY['SPATIAL_MISMATCH','SPATIAL_REFERENCE_UNKNOWN',
                    'DECODE_OR_GEOMETRY_ERROR'],false) AS drift
            FROM file_objects f LEFT JOIN image_instances i ON i.file_object_id=f.id
            LEFT JOIN LATERAL (
                SELECT after_json AS result FROM audit_events
                WHERE resource_type='FILE_OBJECT' AND resource_id=f.id AND action='QC_COMPLETED'
                    AND after_json->>'dataset_id'=@scope AND after_json->>'sha256'=f.sha256
                ORDER BY created_at DESC,id DESC LIMIT 1
            ) q ON true WHERE f.id=ANY(@fileIds)
            """, new { fileIds, scope = ws.DatasetId.ToString("D") });
        var members = states.Values.ToArray();
        var buckets = new List<object>();
        var flagged = new HashSet<Guid>();
        var samples = new HashSet<Guid>();
        Guid[] Bucket(string category, string severity, IEnumerable<Guid> ids)
        {
            var unique = ids.Distinct().Order().ToArray();
            if (unique.Length == 0) return unique;
            flagged.UnionWith(unique);
            var sample = unique.Take(20).ToArray();
            samples.UnionWith(sample);
            buckets.Add(new { category, severity, count = unique.Length, sample_object_ids = sample });
            return unique;
        }
        IEnumerable<Guid> Objects(IEnumerable<string> hashes)
        {
            var index = hashes.ToHashSet();
            return members.Where(x => index.Contains(x.Sha256)).Select(x => x.ObjectId);
        }
        bool Stale(ObjectState annotation) => annotation.MetadataSnapshot.GetProperty("annotation_targets")
            .EnumerateArray().Select(t => t.Deserialize<AnnotationTarget>(CanonicalJson.Options)!)
            .Any(t => !states.TryGetValue(t.ObjectId, out var target) || target.Role != "image"
                || target.CaseId != annotation.CaseId || t.FileSha256 != target.Sha256
                || t.SemanticMetadataDigest != target.Entry().SemanticMetadataDigest);

        var quarantined = Bucket("QUARANTINED_FILE", "BLOCKING", Objects(blocked));
        Bucket("PHI_RISK", "BLOCKING", Objects(qc.Where(x => x.Phi)
            .Select(x => x.Sha256)));
        var stale = Bucket("ANNOTATION_TARGET_STALE", "BLOCKING",
            members.Where(x => x.Role == "annotation" && Stale(x)).Select(x => x.ObjectId));
        Bucket("SUBJECT_SPLIT_LEAKAGE", "BLOCKING", leakage.SelectMany(x => x.ObjectIds));
        var duplicates = members.GroupBy(x => x.Sha256).Where(g => g.Select(x => x.CaseId).Distinct().Skip(1).Any())
            .Select(g => g.Key).Order(StringComparer.Ordinal).ToArray();
        var across = leakage.Where(x => x.Kind == "PIXEL_SHA256_OVERLAP").Select(x => x.Key).ToHashSet();
        Bucket("CROSS_CASE_DUPLICATE_PIXEL", "BLOCKING", Objects(duplicates.Where(across.Contains)));
        Bucket("CROSS_CASE_DUPLICATE_PIXEL", "WARNING", Objects(duplicates.Where(x => !across.Contains(x))));
        Bucket("SPATIAL_GEOMETRY_DRIFT", "WARNING", Objects(qc.Where(x => x.Drift).Select(x => x.Sha256)));

        // 尚未执行深度检查的影像不能被计为自动通过。
        var clean = qc.Where(x => x.Outcome == "PASS").Select(x => x.Sha256).ToHashSet();
        var count = members.Count(x => clean.Contains(x.Sha256) && !flagged.Contains(x.ObjectId));
        int Actor(string kind) => origins.Where(x => x.ActorKind == kind).Sum(x => x.Count);
        return (new
        {
            subject_count = members.Select(x => x.CaseId).Distinct().Count(),
            series_count = qc.Select(x => x.SeriesId).OfType<Guid>().Distinct().Count(),
            auto_clean_count = count,
            review_required_count = members.Length - count,
            human_change_count = Actor("HUMAN"),
            qc_worker_change_count = Actor("QC_WORKER"),
            ai_agent_change_count = Actor("AI_AGENT"),
            by_layer = origins.GroupBy(x => x.SourceLayer).OrderBy(g => g.Key, StringComparer.Ordinal)
                .Select(g => new { source_layer = g.Key, change_count = g.Sum(x => x.Count) }),
            anomaly_buckets = buckets
        }, new
        {
            blocking_passed = leakage.Length == 0 && quarantined.Length == 0 && stale.Length == 0 && !qc.Any(x => x.Outcome == "QUARANTINED"),
            subject_split_leakage_cases = leakage.Where(x => x.Kind == "SUBJECT_OVERLAP").Select(x => x.Key).ToArray(),
            cross_case_duplicate_sha256 = duplicates,
            quarantined_object_ids = quarantined
        }, samples);
    }
}
