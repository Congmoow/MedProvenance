using MedProvenance.Protocol;

namespace MedProvenance.Infrastructure;

public sealed record HistoryEvent(string CaseId, Guid ObjectId, string ChangeType, string? BeforePath, string? AfterPath);

/// <summary>由索引服务和研究测量共用。每版只追加本次事件，查询时沿固定父摘要取回历史。</summary>
public sealed record HistoryPayload(Guid CommitId, string? ParentIndexDigest, HistoryEvent[] Events)
{
    public const string Builder = "mvm-index/1.0.0";

    public static HistoryPayload Build(Guid commit, string kind, string? parent, IEnumerable<Change> changes)
    {
        var events = changes.OrderBy(item => item.ObjectId).SelectMany(item =>
        {
            var cases = new[] { item.BeforeState?.CaseId, item.AfterState?.CaseId }
                .OfType<string>().Distinct().Order(StringComparer.Ordinal);
            return cases.Select(c => new HistoryEvent(c, item.ObjectId, item.ChangeType,
                item.BeforeState?.RelativePath, item.AfterState?.RelativePath));
        });
        var rows = kind switch
        {
            "OBJECT_HISTORY" => events.DistinctBy(e => e.ObjectId).ToArray(),
            "CASE_HISTORY" => events.OrderBy(e => e.CaseId, StringComparer.Ordinal).ThenBy(e => e.ObjectId).ToArray(),
            _ => throw new ArgumentException("仅支持对象与病例历史。", nameof(kind))
        };
        return new(commit, parent, rows);
    }
}
