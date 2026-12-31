using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;

namespace MedProvenance.Desktop.ViewModels;

public sealed record BranchChoice(Guid Id, string Name, Guid? Head, long Version, string State)
{
    public override string ToString() => State == "ACTIVE" ? Name : $"{Name} · 已归档";
}

public sealed record VersionChoice(Guid Id, string Label, string Message, string Digest, string Root,
    long Count, long Cases, Guid? Parent, Guid? Restored, bool HasRelease = false)
{
    public string Short => Id.ToString()[..8] + "…" + Id.ToString()[^6..];
    public override string ToString() => $"{Label}  ·  {Short}   {Message}";
}

public sealed partial class MainWindowViewModel
{
    public bool HistoryVisible => Section == 2;
    [ObservableProperty, NotifyPropertyChangedFor(nameof(CanCommit))] private string _message = "";
    [ObservableProperty] private string _branchName = "";
    [ObservableProperty, NotifyPropertyChangedFor(nameof(HeaderBranch)), NotifyPropertyChangedFor(nameof(CanCreateWorkspace))]
    private BranchChoice? _historyRef;
    [ObservableProperty, NotifyPropertyChangedFor(nameof(HasSnapshot)), NotifyCanExecuteChangedFor(nameof(CompareCommand))]
    private VersionChoice? _selectedVersion;
    [ObservableProperty, NotifyCanExecuteChangedFor(nameof(CompareCommand))] private VersionChoice? _comparison;
    [ObservableProperty, NotifyPropertyChangedFor(nameof(HasComparisons))]
    private IReadOnlyList<VersionChoice> _comparisonOptions = [];
    public bool HasComparisons => ComparisonOptions.Count > 0;
    [ObservableProperty] private IReadOnlyList<BranchChoice> _branches = [];
    [ObservableProperty, NotifyPropertyChangedFor(nameof(HistorySummary)), NotifyPropertyChangedFor(nameof(HasVersions))]
    private IReadOnlyList<VersionChoice> _versions = [];
    public bool HasVersions => Versions.Count > 0;
    [ObservableProperty, NotifyPropertyChangedFor(nameof(HasDifferences))] private IReadOnlyList<string> _differences = [];
    public bool HasDifferences => Differences.Count > 0;
    [ObservableProperty] private string _comparisonHint = "选择两个版本后可比较差异。";
    public bool HasSnapshot => SelectedVersion != null;
    public bool CanCreateWorkspace => HistoryRef is { State: "ACTIVE" };
    private string SnapshotHint => HistoryRef is { Head: null }
        ? "当前分支暂无版本，请在暂存审阅中完成首次提交。"
        : "请在版本历史中载入分支并选择快照。";
    public string SelectedLabel => SelectedVersion is { } version ? $"{version.Label}   ·   {version.Id:D}" : SnapshotHint;
    public string SnapshotInfo => SelectedVersion is { } value
        ? $"{value.Label}   ·   {value.Count:N0} 份文件   ·   {value.Cases:N0} 个病例分片\n\n" +
          $"Commit\n{value.Id:D}\n\n父版本\n{value.Parent?.ToString() ?? "根版本"}\n\n" +
          (value.Restored == null ? "" : $"恢复来源\n{value.Restored:D}\n\n") +
          $"Manifest v4\n{value.Digest}\n\nMerkle v2\n{value.Root}"
        : SnapshotHint;
    [ObservableProperty] private string _commitStatus = "";
    private string? _retryKey;
    private string? _retryBody;
    private Guid? _historySource;

    partial void ResetHistory()
    {
        HistoryRef = null;
        SelectedVersion = null;
        Comparison = null;
        Versions = [];
        Branches = [];
        Differences = [];
        Message = "";
        CommitStatus = "";
        _retryKey = null;
        _historySource = null;
        ResetPublication();
    }

    partial void ResetPublication();

    partial void OnSelectedVersionChanged(VersionChoice? value)
    {
        ClearIdleStatus();
        Differences = [];
        UpdateComparison(value);
        ResetPublication();
        NotifySnapshotChanged();
    }

    private void NotifySnapshotChanged()
    {
        OnPropertyChanged(nameof(HistoryDetails));
        OnPropertyChanged(nameof(SnapshotSummary));
        OnPropertyChanged(nameof(HistorySummary));
        OnPropertyChanged(nameof(HeaderSnapshot));
        OnPropertyChanged(nameof(HeaderSnapshotHint));
        OnPropertyChanged(nameof(SelectedLabel));
        OnPropertyChanged(nameof(SnapshotInfo));
    }

    partial void OnHistoryRefChanged(BranchChoice? value)
    {
        ClearIdleStatus();
        if (value != null && _historySource == value.Id)
        {
            NotifySnapshotChanged();
            return;
        }
        if (SelectedVersion == null)
        {
            ResetPublication();
            NotifySnapshotChanged();
        }
        SelectedVersion = Comparison = null;
        Versions = [];
        _historySource = null;
    }

    partial void OnComparisonChanged(VersionChoice? value)
    {
        Differences = [];
        UpdateComparisonHint();
        ClearIdleStatus();
    }

    private void UpdateComparison(VersionChoice? selected)
    {
        ComparisonOptions = selected == null ? [] : Versions.Where(v => v.Id != selected.Id).ToArray();
        Comparison = ComparisonOptions.FirstOrDefault(v => v.Id == selected?.Parent);
        UpdateComparisonHint();
    }

    private void UpdateComparisonHint() => ComparisonHint = CanCompare
        ? $"从 {Comparison!.Label} 到 {SelectedVersion!.Label}，点击「比较差异」查看对象变化。"
        : "选择两个版本后可比较差异。";

    private async Task LoadHistory(CancellationToken ct, Guid? prefer = null, Guid? selected = null)
    {
        var previous = prefer ?? HistoryRef?.Id;
        var against = selected == SelectedVersion?.Id ? Comparison?.Id : null;
        var refs = await Api.ListAsync($"datasets/{DatasetId}/refs", ct);
        Branches = refs.Select(r => new BranchChoice(r.GetProperty("id").GetGuid(), r.GetProperty("name").GetString()!,
            Guid.TryParse(r.GetProperty("target_commit_id").GetString(), out var h) ? h : null,
            r.GetProperty("lock_version").GetInt64(), r.GetProperty("state").GetString()!)).ToArray();
        HistoryRef = Branches.FirstOrDefault(x => x.Id == previous) ?? Branches.Single(r => r.Name == RefName);
        var source = HistoryRef.Id;
        var history = await Api.ListAsync($"datasets/{DatasetId}/commits?ref_id={source}", ct);
        _historySource = source;
        Versions = history.Select(row => new VersionChoice(row.GetProperty("id").GetGuid(), row.GetProperty("label").GetString()!,
            row.GetProperty("message").GetString()!, row.GetProperty("manifest_digest").GetString()!,
            row.GetProperty("merkle_root").GetString()!, row.GetProperty("entry_count").GetInt64(),
            row.GetProperty("case_shard_count").GetInt64(),
            Guid.TryParse(row.GetProperty("parent_commit_id").GetString(), out var p) ? p : null,
            Guid.TryParse(row.GetProperty("restored_from_commit_id").GetString(), out var r) ? r : null,
            row.TryGetProperty("has_release", out var release) && release.ValueKind == System.Text.Json.JsonValueKind.True)).ToArray();
        var target = Versions.FirstOrDefault(x => x.Id == selected) ?? Versions.FirstOrDefault();
        if (SelectedVersion == target) UpdateComparison(target);
        else SelectedVersion = target;
        if (against != null && target?.Id == selected)
            Comparison = ComparisonOptions.FirstOrDefault(v => v.Id == against) ?? Comparison;
        Status = $"已读取 {HistoryRef.Name} 的 {Versions.Count} 个版本。";
    }

    [RelayCommand]
    private Task ViewHistory() => Run(ct => LoadHistory(ct, selected: SelectedVersion?.Id));

    [RelayCommand]
    private Task Commit() => Run(async ct =>
    {
        RequireWorkspaceTarget();
        if (_workspace == null || string.IsNullOrWhiteSpace(Message)) throw new InvalidOperationException("请打开工作区并填写提交说明。");
        var body = $"{_workspace:D}/{_revision}/{Message}";
        if (_retryBody != body || _retryKey == null) _retryKey = Guid.NewGuid().ToString();
        _retryBody = body;
        CommitStatus = "提交受理中";
        var result = await Api.PostAsync($"workspaces/{_workspace}/commit",
            new { expected_workspace_lock_version = _revision, message = Message }, ct, _retryKey);
        var request = result.GetProperty("id").GetGuid();
        while (true)
        {
            var job = await Api.GetAsync($"commit-requests/{request}", ct);
            var state = job.GetProperty("status").GetString();
            Status = $"提交任务 {request:D}    ·    {state}";
            CommitStatus = state!;
            if (state == "FAILED")
            {
                _retryKey = null;
                await LoadWorkspace(ct);
                throw new InvalidOperationException($"提交未完成 · {job.GetProperty("error_code").GetString()}，工作区已保留。");
            }
            if (state == "COMMITTED")
            {
                _retryKey = null;
                var commit = job.GetProperty("commit_id").GetGuid();
                Message = "";
                await LoadWorkspace(ct);
                await LoadHistory(ct, job.GetProperty("target_ref_id").GetGuid(), commit);
                Section = 2;
                Status = $"已冻结快照 {commit:D}";
                return;
            }
            await Task.Delay(500, ct);
        }
    }, _ => CommitStatus = "");

    private (VersionChoice Version, BranchChoice Branch) SelectionForHistory()
    {
        if (SelectedVersion == null || HistoryRef == null || _historySource != HistoryRef.Id)
            throw new InvalidOperationException("请载入所选分支并选择快照。");
        return (SelectedVersion, HistoryRef);
    }

    private bool CanCompare => SelectedVersion != null && Comparison != null && Comparison.Id != SelectedVersion.Id;

    [RelayCommand(CanExecute = nameof(CanCompare))]
    private Task Compare() => Run(async ct =>
    {
        var (version, _) = SelectionForHistory();
        if (Comparison == null || Comparison.Id == version.Id) throw new InvalidOperationException("请选择另一份快照进行对比。");
        var changes = await Api.ListAsync($"datasets/{DatasetId}/commits/{version.Id}/diff?against={Comparison.Id}", ct);
        Differences = changes.Where(x => x.GetProperty("change_type").GetString() != "UNCHANGED").Select(x =>
        {
            var before = x.GetProperty("before_state");
            var after = x.GetProperty("after_state");
            string? PathOf(System.Text.Json.JsonElement s) => s.ValueKind == System.Text.Json.JsonValueKind.Object ?
                s.GetProperty("relative_path").GetString() : null;
            var text = PathOf(after) ?? PathOf(before);
            var tags = new List<string>();
            if (PathOf(before) != null && PathOf(after) != null)
            {
                if (PathOf(before) != PathOf(after)) text = PathOf(before) + " → " + PathOf(after);
                if (before.GetProperty("sha256").GetString() != after.GetProperty("sha256").GetString()) tags.Add("字节变化");
                if (!System.Text.Json.JsonElement.DeepEquals(before.GetProperty("metadata_snapshot"),
                    after.GetProperty("metadata_snapshot"))) tags.Add("元数据变化");
            }
            return $"{x.GetProperty("change_type").GetString()}    {text}    {string.Join(" · ", tags)}";
        }).ToArray();
        Status = $"{Comparison.Label} → {version.Label}   ·   {Differences.Count} 项变化";
        if (!HasDifferences) ComparisonHint = "两个版本没有对象变化。";
    });

    [RelayCommand]
    private Task CreateBranch() => Run(async ct =>
    {
        var (version, branch) = SelectionForHistory();
        if (string.IsNullOrWhiteSpace(BranchName)) throw new InvalidOperationException("请输入分支名称。");
        var row = await Api.PostAsync($"datasets/{DatasetId}/branches", new
        {
            source_ref_id = branch.Id,
            base_commit_id = version.Id,
            name = BranchName.Trim(),
            purpose = "科研数据整理",
            expected_source_head = branch.Head,
            expected_source_lock_version = branch.Version
        }, ct);
        BranchName = "";
        await LoadHistory(ct, row.GetProperty("id").GetGuid());
    });

    [RelayCommand]
    private Task NewWorkspace() => Run(async ct =>
    {
        var branch = HistoryRef ?? throw new InvalidOperationException("请选择分支。");
        await StartWorkspace(ct, branch.Name);
        Section = 1;
    });

    [RelayCommand]
    private Task Restore() => Run(async ct =>
    {
        var (version, branch) = SelectionForHistory();
        var result = await Api.PostAsync($"datasets/{DatasetId}/commits/{version.Id}/restore", new
        {
            target_ref_id = branch.Id,
            expected_ref_target = branch.Head,
            expected_ref_lock_version = branch.Version
        }, ct);
        var id = result.GetProperty("id").GetGuid();
        WorkId = id.ToString();
        await LoadWorkspace(ct, id, branch.Name);
        Section = 1;
        Message = $"恢复 {version.Label} 的内容";
        Status = "已创建恢复工作区。核对无误后再提交，原版本保留。";
    });

    [RelayCommand]
    private Task RefreshBase() => Run(async ct =>
    {
        RequireWorkspaceTarget();
        if (_workspace == null) throw new InvalidOperationException("请先选择工作区。");
        await Api.PostAsync($"workspaces/{_workspace}/refresh", new { expected_workspace_lock_version = _revision }, ct);
        await LoadWorkspace(ct);
    });
}
