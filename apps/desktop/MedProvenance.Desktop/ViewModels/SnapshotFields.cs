namespace MedProvenance.Desktop.ViewModels;

// 展示紧凑的索引值。悬停和复制始终使用原始内容，不能把缩写当作校验输入。
public sealed record SnapshotField(string Label, string Value, bool Identifier = false)
{
    public string Display => Identifier && Value.Length > 24 ? $"{Value[..8]}…{Value[^5..]}" : Value;
    public string CopyName => $"复制完整{Label}";
}

public sealed partial class MainWindowViewModel
{
    public IReadOnlyList<SnapshotField> HistoryDetails
    {
        get
        {
            if (SelectedVersion is not { } version) return [];
            var values = new List<SnapshotField>
            {
                new("Commit", version.Id.ToString("D"), true),
                new("分支 Ref", HistoryRef?.Name ?? RefName),
                new("父版本", version.Parent?.ToString("D") ?? "根版本", version.Parent.HasValue)
            };
            if (version.Restored is { } source) values.Add(new("恢复来源", source.ToString("D"), true));
            values.Add(new("变更摘要", version.Message));
            values.Add(new("Manifest v4", version.Digest, true));
            values.Add(new("CaseShard v1", $"{version.Cases:N0} 个病例分片"));
            values.Add(new("Merkle v2", version.Root, true));
            return values;
        }
    }

    public string SnapshotSummary => SelectedVersion is { } version
        ? $"{version.Label}    ·    {version.Count:N0} 份文件" : "未选择快照";
    public string HistorySummary => Versions.Count == 0 ? "载入分支历史，查看快照与差异。" :
        $"{HeaderBranch}    ·    {Versions.Count:N0} 个版本";
}
