using System.Collections.ObjectModel;
using System.Text.Json;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using MedProvenance.Desktop.Services;
using MedProvenance.Protocol;

namespace MedProvenance.Desktop.ViewModels;

public sealed record WorkItem(Guid Id, string Path, string Kind, string Source, string State, ObjectState? After)
{
    public override string ToString() => Path;
}

public sealed partial class MainWindowViewModel
{
    private Guid? _workspace;
    private long _revision;
    private readonly Dictionary<Guid, ObjectState> _pending = new();
    [ObservableProperty, NotifyPropertyChangedFor(nameof(ImportVisible)), NotifyPropertyChangedFor(nameof(StagingVisible)),
        NotifyPropertyChangedFor(nameof(HistoryVisible)), NotifyPropertyChangedFor(nameof(ReleaseVisible)),
        NotifyPropertyChangedFor(nameof(VerifyVisible))]
    private int _section;
    public bool ImportVisible => Section == 0;
    public bool StagingVisible => Section == 1;
    [ObservableProperty] private string _refName = "main";
    [ObservableProperty] private string _baseLabel = "未选择快照";
    [ObservableProperty] private string _stagingSummary = "登记影像后，将本次变化写入工作区。";
    [ObservableProperty] private string _validation = "";
    [ObservableProperty] private string _newPath = "";
    [ObservableProperty] private string _workId = "";
    [ObservableProperty] private IReadOnlyList<WorkItem> _workItems = [];
    [ObservableProperty] private bool _canStage;
    public ObservableCollection<WorkItem> CheckedItems { get; } = [];

    partial void ResetWorkspace()
    {
        _workspace = null;
        _revision = 0;
        _pending.Clear();
        WorkItems = [];
        WorkId = "";
        RefName = "main";
        BaseLabel = "未选择快照";
        Validation = "";
        StagingSummary = "登记影像后，将本次变化写入工作区。";
        CanStage = false;
        ResetHistory();
    }
    partial void ResetHistory();

    partial void RegistrationChanged()
    {
        foreach (var item in Registered.Values) _pending.TryAdd(item.ObjectId, item);
        StagingSummary = $"{_pending.Count:N0} 份本地登记可写入工作区。";
        Section = 1;
    }

    private async Task LoadWorkspace(CancellationToken ct)
    {
        if (_workspace == null) throw new InvalidOperationException("请先创建或打开工作区。");
        var path = $"workspaces/{_workspace}";
        var workspace = await Api.GetAsync(path, ct);
        if (workspace.GetProperty("dataset_id").GetGuid() != DatasetId)
            throw new InvalidOperationException("工作区不属于当前数据集。");
        WorkId = _workspace.Value.ToString();
        _revision = workspace.GetProperty("lock_version").GetInt64();
        var commit = workspace.GetProperty("base_commit_id").GetString();
        BaseLabel = commit == null ? "空基准" : commit[..8] + "…" + commit[^4..];
        var rows = await Api.ListAsync(path + "/changes", ct);
        var stage = await Api.GetAsync(path + "/staging", ct);
        var preview = await Api.GetAsync(path + "/staging/preview", ct);
        var selected = stage.GetProperty("items").EnumerateArray()
            .ToDictionary(x => x.GetProperty("object_id").GetGuid(), x => x.GetProperty("source_change_revision").GetInt64());
        var changes = rows.Select(row =>
        {
            var after = row.GetProperty("after_state").Deserialize<ObjectState?>(CanonicalJson.Options);
            var before = row.GetProperty("before_state").Deserialize<ObjectState?>(CanonicalJson.Options);
            var id = row.GetProperty("object_id").GetGuid();
            var status = !selected.TryGetValue(id, out var revision) ? "未暂存" :
                revision == row.GetProperty("change_revision").GetInt64() ? "已暂存" : "暂存后有修改";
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
            changes.Add(new WorkItem(id, state.RelativePath, "已撤销", "—", "仍在暂存", null));
        }
        CheckedItems.Clear();
        WorkItems = changes;
        CanStage = workspace.GetProperty("status").GetString() == "OPEN";
        StagingSummary = $"{rows.Count:N0} 项修改    ·    暂存 {selected.Count:N0} 项    ·    快照预计 {preview.GetProperty("result_entry_count").GetInt32():N0} 份";
        Validation = preview.GetProperty("valid").GetBoolean()
            ? "预览通过   ·   " + preview.GetProperty("staging_digest").GetString()![..16]
            : string.Join("，", preview.GetProperty("conflicts").EnumerateArray().Select(x => x.GetProperty("message").GetString()));
        Status = $"工作区修订 {_revision}    ·    {WorkId}";
    }

    [RelayCommand]
    private Task OpenWorkspace() => Run(async ct =>
    {
        if (!Guid.TryParse(WorkId, out var id)) throw new InvalidOperationException("请输入工作区 ID。");
        var doc = await Api.GetAsync($"workspaces/{id}", ct);
        if (doc.GetProperty("dataset_id").GetGuid() != DatasetId) throw new InvalidOperationException("工作区与数据集不一致。");
        var refs = await Api.ListAsync($"datasets/{DatasetId}/refs", ct);
        RefName = refs.Single(x => x.GetProperty("id").GetGuid() == doc.GetProperty("target_ref_id").GetGuid())
            .GetProperty("name").GetString()!;
        _workspace = id;
        await LoadWorkspace(ct);
    });

    private async Task StartWorkspace(CancellationToken ct)
    {
        var refs = await Api.ListAsync($"datasets/{DatasetId}/refs", ct);
        var head = refs.Single(r => r.GetProperty("name").GetString() == RefName);
        var result = await Api.PostAsync($"datasets/{DatasetId}/workspaces", new
        {
            target_ref_id = head.GetProperty("id"),
            base_commit_id = head.GetProperty("target_commit_id")
        }, ct);
        _workspace = result.GetProperty("id").GetGuid();
        _revision = result.GetProperty("lock_version").GetInt64();
        WorkId = _workspace.Value.ToString();
    }

    [RelayCommand]
    private Task AddToWorkspace() => Run(async ct =>
    {
        if (_workspace == null) await StartWorkspace(ct);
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
        }
        await LoadWorkspace(ct);
    });

    [RelayCommand]
    private Task StageSelected() => SetStage(true);
    [RelayCommand]
    private Task UnstageSelected() => SetStage(false);
    private Task SetStage(bool stage) => Run(async ct =>
    {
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
