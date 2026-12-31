using System.Collections.ObjectModel;
using System.Text.Json;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using MedProvenance.Desktop.Services;
using MedProvenance.Protocol;

namespace MedProvenance.Desktop.ViewModels;

public enum StagingState { Unstaged, Staged, Modified, Retained }

public sealed record WorkItem(Guid Id, string Path, string Kind, string Source, StagingState Stage, ObjectState? After)
{
    public bool Staged => Stage == StagingState.Staged;
    public bool NeedsAttention => Stage is StagingState.Modified or StagingState.Retained;
    public string State => Stage switch
    {
        StagingState.Staged => "已暂存",
        StagingState.Modified => "暂存后有修改",
        StagingState.Retained => "仍在暂存",
        _ => "未暂存"
    };
    public override string ToString() => Path;
}

public sealed partial class MainWindowViewModel
{
    private Guid? _workspace;
    private long _revision;
    private bool _workspaceOpen;
    private sealed record CommitDraft(long Revision, string Message, string? RetryKey, string? RetryBody);
    private readonly Dictionary<Guid, CommitDraft> _drafts = [];
    private readonly Dictionary<Guid, ObjectState> _pending = new();
    [ObservableProperty, NotifyPropertyChangedFor(nameof(ImportVisible)), NotifyPropertyChangedFor(nameof(StagingVisible)),
        NotifyPropertyChangedFor(nameof(HistoryVisible)), NotifyPropertyChangedFor(nameof(ReleaseVisible)),
        NotifyPropertyChangedFor(nameof(VerifyVisible)), NotifyPropertyChangedFor(nameof(HeaderBranch)),
        NotifyPropertyChangedFor(nameof(HeaderSnapshot)), NotifyPropertyChangedFor(nameof(HeaderSnapshotHint))]
    private int _section;
    public bool ImportVisible => Section == 0;
    public bool StagingVisible => Section == 1;
    [ObservableProperty, NotifyPropertyChangedFor(nameof(HeaderBranch))] private string _refName = "main";
    [ObservableProperty, NotifyPropertyChangedFor(nameof(HeaderSnapshot)), NotifyPropertyChangedFor(nameof(HeaderSnapshotHint))]
    private string _baseLabel = "未打开工作区";

    // 查看历史快照不能改变工作区的写入分支或基准。
    private bool UsesWorkspace => ImportVisible || StagingVisible;
    public string HeaderBranch => UsesWorkspace ? RefName : HistoryRef?.Name ?? RefName;
    public string HeaderSnapshot => UsesWorkspace ? WorkspaceLabel :
        SelectedVersion is { } version ? $"快照 {version.Label} · {version.Short}" :
        HistoryRef is { Head: null } ? "暂无快照" : "未选择快照";
    public string HeaderSnapshotHint => UsesWorkspace ? WorkspaceLabel : SelectedLabel;
    private string WorkspaceLabel => WorkspacePending ? "工作区待确认" : BaseLabel;

    partial void OnSectionChanged(int value) => ClearIdleStatus();
    [ObservableProperty] private string _stagingSummary = "登记影像后，将本次变化写入工作区。";
    [ObservableProperty] private string _validation = "";
    [ObservableProperty] private string _qualitySummary = "";
    [ObservableProperty] private bool _reviewRequired;
    [ObservableProperty, NotifyPropertyChangedFor(nameof(CanCommit))] private bool _previewPassed;
    [ObservableProperty] private string _newPath = "";
    [ObservableProperty] private string _workId = "";
    [ObservableProperty, NotifyPropertyChangedFor(nameof(EmptyWorkspace))]
    private IReadOnlyList<WorkItem> _workItems = [];
    public bool EmptyWorkspace => WorkItems.Count == 0;
    public bool HasWorkspace => _workspace.HasValue;
    public bool WorkspacePending => _workspace is { } id
        ? !Guid.TryParse(WorkId, out var input) || input != id
        : !string.IsNullOrWhiteSpace(WorkId);
    public bool CanStage => _workspaceOpen && !WorkspacePending;
    public bool CanCommit => CanStage && PreviewPassed && !string.IsNullOrWhiteSpace(Message);
    public bool CanWriteWorkspace => Connected && _pending.Count > 0 && !WorkspacePending && (_workspace == null || _workspaceOpen);
    public ObservableCollection<WorkItem> CheckedItems { get; } = [];

    private void UpdateWorkspaceControls()
    {
        OnPropertyChanged(nameof(WorkspacePending));
        OnPropertyChanged(nameof(HasWorkspace));
        OnPropertyChanged(nameof(CanStage));
        OnPropertyChanged(nameof(CanCommit));
        OnPropertyChanged(nameof(CanWriteWorkspace));
        OnPropertyChanged(nameof(HeaderSnapshot));
        OnPropertyChanged(nameof(HeaderSnapshotHint));
    }

    partial void OnWorkIdChanged(string value)
    {
        ClearIdleStatus();
        UpdateWorkspaceControls();
    }

    [RelayCommand]
    private void CancelWorkspaceSwitch() => WorkId = _workspace?.ToString() ?? "";

    private void RequireWorkspaceTarget()
    {
        if (WorkspacePending) throw new InvalidOperationException("请先打开输入的工作区，或取消切换。");
        if (_workspace != null && !_workspaceOpen) throw new InvalidOperationException("当前工作区不可编辑，请刷新工作区。");
    }

    // 仅在本次数据集会话内保留未提交说明。不同修订不得沿用旧说明或重试键。
    private void SwitchWorkspaceDraft(Guid next, long revision)
    {
        if (_workspace == next) return;
        if (_workspace is { } previous && !string.IsNullOrWhiteSpace(Message))
            _drafts[previous] = new(_revision, Message, _retryKey, _retryBody);
        var draft = _drafts.Remove(next, out var saved) && saved.Revision == revision ? saved : null;
        Message = draft?.Message ?? "";
        _retryKey = draft?.RetryKey;
        _retryBody = draft?.RetryBody;
        NewPath = "";
    }

    partial void ResetWorkspace()
    {
        _workspace = null;
        _revision = 0;
        _workspaceOpen = false;
        _drafts.Clear();
        _pending.Clear();
        CheckedItems.Clear();
        WorkItems = [];
        NewPath = "";
        WorkId = "";
        RefName = "main";
        BaseLabel = "未打开工作区";
        Validation = "";
        PreviewPassed = ReviewRequired = false;
        QualitySummary = "";
        StagingSummary = "登记影像后，将本次变化写入工作区。";
        ResetHistory();
        UpdateWorkspaceControls();
    }
    partial void ResetHistory();

    partial void RegistrationChanged()
    {
        foreach (var item in Registered.Values) _pending.TryAdd(item.ObjectId, item);
        StagingSummary = $"{_pending.Count:N0} 份本地登记可写入工作区。";
        OnPropertyChanged(nameof(CanWriteWorkspace));
        Section = 1;
    }

    private async Task LoadWorkspace(CancellationToken ct, Guid? requested = null, string? branch = null)
    {
        var workspaceId = requested ?? _workspace ?? throw new InvalidOperationException("请先创建或打开工作区。");
        var path = $"workspaces/{workspaceId}";
        var workspace = await Api.GetAsync(path, ct);
        if (workspace.GetProperty("id").GetGuid() != workspaceId || workspace.GetProperty("dataset_id").GetGuid() != DatasetId)
            throw new InvalidOperationException("工作区不属于当前数据集。");
        if (requested != null && branch == null)
        {
            var refs = await Api.ListAsync($"datasets/{DatasetId}/refs", ct);
            branch = refs.Single(x => x.GetProperty("id").GetGuid() == workspace.GetProperty("target_ref_id").GetGuid())
                .GetProperty("name").GetString()!;
        }
        var lockVersion = workspace.GetProperty("lock_version").GetInt64();
        var commit = workspace.GetProperty("base_commit_id").GetString();
        var rows = await Api.ListAsync(path + "/changes", ct);
        var stage = await Api.GetAsync(path + "/staging", ct);
        var preview = await Api.GetAsync(path + "/staging/preview", ct);
        if (stage.GetProperty("workspace_id").GetGuid() != workspaceId || preview.GetProperty("workspace_id").GetGuid() != workspaceId ||
            stage.GetProperty("workspace_lock_version").GetInt64() != lockVersion ||
            preview.GetProperty("workspace_lock_version").GetInt64() != lockVersion ||
            stage.GetProperty("staging_digest").GetString() != preview.GetProperty("staging_digest").GetString())
            throw new InvalidOperationException("读取期间工作区已变化，请重新打开或刷新。");
        var selected = stage.GetProperty("items").EnumerateArray()
            .ToDictionary(x => x.GetProperty("object_id").GetGuid(), x => x.GetProperty("source_change_revision").GetInt64());
        var changes = rows.Select(row =>
        {
            var after = row.GetProperty("after_state").Deserialize<ObjectState?>(CanonicalJson.Options);
            var before = row.GetProperty("before_state").Deserialize<ObjectState?>(CanonicalJson.Options);
            var id = row.GetProperty("object_id").GetGuid();
            var status = !selected.TryGetValue(id, out var revision) ? StagingState.Unstaged :
                revision == row.GetProperty("change_revision").GetInt64() ? StagingState.Staged : StagingState.Modified;
            var kind = row.GetProperty("change_type").GetString() switch
            {
                "ADDED" => "新增",
                "MOVED" => "移动",
                "MODIFIED" => "修改",
                "DELETED" => "删除",
                _ => "移动并修改"
            };
            return new WorkItem(id, (after ?? before)!.RelativePath, kind, row.GetProperty("source_layer").GetString()!, status, after);
        }).ToList();
        var current = changes.Select(c => c.Id).ToHashSet();
        foreach (var row in stage.GetProperty("items").EnumerateArray())
        {
            var id = row.GetProperty("object_id").GetGuid();
            if (current.Contains(id)) continue;
            var state = row.GetProperty("staged_state").Deserialize<ObjectState?>(CanonicalJson.Options)
                ?? row.GetProperty("before_state").Deserialize<ObjectState>(CanonicalJson.Options)!;
            changes.Add(new WorkItem(id, state.RelativePath, "已撤销", "—", StagingState.Retained, null));
        }
        var summary = $"{rows.Count:N0} 项修改    ·    暂存 {selected.Count:N0} 项    ·    快照预计 {preview.GetProperty("result_entry_count").GetInt32():N0} 份";
        var quality = preview.TryGetProperty("semantic_triage", out var triage) && triage.ValueKind == JsonValueKind.Object
            ? $"候选快照质检   ·   自动通过 {triage.GetProperty("auto_clean_count").GetInt32():N0} 份，待复核 {triage.GetProperty("review_required_count").GetInt32():N0} 份（含未完成深度检查）"
            : "未取得质检汇总。预览通过不代表深度检查已完成。";
        var valid = preview.GetProperty("valid").GetBoolean();
        var open = workspace.GetProperty("status").GetString() == "OPEN";
        var validation = valid
            ? "预览通过   ·   " + preview.GetProperty("staging_digest").GetString()![..16]
            : string.Join("，", preview.GetProperty("conflicts").EnumerateArray().Select(x => x.GetProperty("message").GetString()));
        // 详情、暂存与预览均属于同一修订后，才能替换当前写入目标。
        SwitchWorkspaceDraft(workspaceId, lockVersion);
        _workspace = workspaceId;
        _workspaceOpen = open;
        PreviewPassed = valid;
        ReviewRequired = triage.ValueKind == JsonValueKind.Object && triage.GetProperty("review_required_count").GetInt32() > 0;
        _revision = lockVersion;
        WorkId = workspaceId.ToString();
        RefName = branch ?? RefName;
        BaseLabel = commit == null ? "工作区基准 · 空" : $"工作区基准 · {commit[..8]}…{commit[^6..]}";
        CommitStatus = "";
        CheckedItems.Clear();
        WorkItems = changes;
        StagingSummary = summary;
        QualitySummary = quality;
        Validation = validation;
        UpdateWorkspaceControls();
        Status = $"工作区修订 {_revision}    ·    {WorkId}";
    }

    [RelayCommand]
    private Task OpenWorkspace() => Run(async ct =>
    {
        if (!Guid.TryParse(WorkId, out var id)) throw new InvalidOperationException("请输入有效的工作区 ID。");
        await LoadWorkspace(ct, id);
    });

    private async Task StartWorkspace(CancellationToken ct, string branch)
    {
        var refs = await Api.ListAsync($"datasets/{DatasetId}/refs", ct);
        var head = refs.Single(r => r.GetProperty("name").GetString() == branch);
        var result = await Api.PostAsync($"datasets/{DatasetId}/workspaces", new
        {
            target_ref_id = head.GetProperty("id"),
            base_commit_id = head.GetProperty("target_commit_id")
        }, ct);
        var id = result.GetProperty("id").GetGuid();
        WorkId = id.ToString();
        await LoadWorkspace(ct, id, branch);
    }

    [RelayCommand]
    private Task AddToWorkspace() => Run(async ct =>
    {
        RequireWorkspaceTarget();
        if (_pending.Count == 0) throw new InvalidOperationException("没有待写入的影像。");
        if (_workspace == null) await StartWorkspace(ct, RefName);
        foreach (var batch in _pending.Values.ToArray().Chunk(1000))
        {
            var result = await Api.PostAsync($"workspaces/{_workspace}/changes:batch", new
            {
                expected_workspace_lock_version = _revision,
                items = batch.Select(s => new
                {
                    object_id = s.ObjectId,
                    after_state = s,
                    source_layer = s.Role == "annotation" ? "annotations" : "default"
                })
            }, ct);
            _revision = result.GetProperty("workspace_lock_version").GetInt64();
            foreach (var item in batch) _pending.Remove(item.ObjectId);
            OnPropertyChanged(nameof(CanWriteWorkspace));
        }
        await LoadWorkspace(ct);
    });

    [RelayCommand]
    private Task StageSelected() => SetStage(true);
    [RelayCommand]
    private Task UnstageSelected() => SetStage(false);
    private Task SetStage(bool stage) => Run(async ct =>
    {
        RequireWorkspaceTarget();
        if (CheckedItems.Count == 0) throw new InvalidOperationException("请先选中一项或多项变化。");
        foreach (var batch in CheckedItems.ToArray().Chunk(1000))
        {
            var result = await Api.PostAsync($"workspaces/{_workspace}/staging" + (stage ? "" : ":unstage-batch"), new
            {
                object_ids = batch.Select(x => x.Id),
                expected_workspace_lock_version = _revision
            }, ct);
            _revision = result.GetProperty("workspace_lock_version").GetInt64();
        }
        await LoadWorkspace(ct);
    });

    [RelayCommand]
    private Task Rename() => Run(async ct =>
    {
        RequireWorkspaceTarget();
        if (CheckedItems.Count != 1 || CheckedItems[0].After is not { } state || string.IsNullOrWhiteSpace(NewPath))
            throw new InvalidOperationException("请选择一个有效对象并填写新的相对路径。");
        await Api.PostAsync($"workspaces/{_workspace}/changes", new
        {
            expected_workspace_lock_version = _revision,
            object_id = state.ObjectId,
            after_state = state with { RelativePath = NewPath.Trim().Normalize() }
        }, ct);
        NewPath = "";
        await LoadWorkspace(ct);
    });
}
