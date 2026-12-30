using System.Text.Json;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using MedProvenance.Chain;
using MedProvenance.Desktop.Services;

namespace MedProvenance.Desktop.ViewModels;

public sealed partial class MainWindowViewModel
{
    public bool ReleaseVisible => Section == 3;
    public bool VerifyVisible => Section == 4;
    [ObservableProperty] private string _releaseNote = "";
    [ObservableProperty] private string _releaseDetails = "从版本历史选择需要正式发布的快照。";
    [ObservableProperty] private string _verifyDetails = "选择证据重放或全量核验。";
    [ObservableProperty] private string _selectedLabel = "未选择快照";
    [ObservableProperty] private string _evidenceDirectory = "";
    [ObservableProperty] private string _localImages = "";
    [ObservableProperty] private string _anchorPin = "";
    [ObservableProperty] private string _trustPath = Environment.GetEnvironmentVariable("MVM_TRUST_ROOT_PATH") ?? "";
    [ObservableProperty] private string _trustPin = Environment.GetEnvironmentVariable("MVM_TRUST_ROOT_SHA256") ?? "";
    [ObservableProperty] private bool _fullScope = true;
    [ObservableProperty] private bool _useChain = true;
    private string? _releaseKey;
    private string? _frozenNote;
    private Guid? _releaseTarget;

    partial void ResetPublication()
    {
        ReleaseDetails = "尚未读取发布状态。";
        VerifyDetails = "选择证据重放或全量核验。";
        SelectedLabel = SelectedVersion == null ? "未选择快照" : $"{SelectedVersion.Label}   ·   {SelectedVersion.Id:D}";
        _releaseKey = null;
        _frozenNote = null;
        _releaseTarget = null;
        ReleaseNote = "";
    }

    private static string ReleaseText(JsonElement row) =>
        $"发布状态   {row.GetProperty("status").GetString()}\n\n机构地址\n{row.GetProperty("publisher_address").GetString()}\n\n" +
        $"承诺摘要\n{row.GetProperty("commitment_digest").GetString() ?? "等待复核"}\n\n" +
        $"交易哈希\n{row.GetProperty("tx_hash").GetString() ?? "等待签名"}";

    [RelayCommand]
    private Task ReadRelease() => Run(async ct =>
    {
        var (item, _) = SelectionForHistory();
        var result = await Api.GetAsync($"datasets/{DatasetId}/commits/{item.Id}/release", ct);
        ReleaseDetails = ReleaseText(result);
        Status = "已读取当前快照的发布记录。";
    });

    [RelayCommand]
    private Task Publish() => Run(async ct =>
    {
        var (item, _) = SelectionForHistory();
        if (_releaseTarget != item.Id || _frozenNote != ReleaseNote)
        {
            _releaseKey = Guid.NewGuid().ToString();
            _releaseTarget = item.Id;
            _frozenNote = ReleaseNote;
        }
        var service = new ReleaseClient(Api, DatasetId, item.Id);
        var progress = new Progress<string>(s => ReleaseDetails = s);
        var result = await service.ReleaseAsync(_releaseKey!, _frozenNote, progress, ct);
        ReleaseDetails = ReleaseText(result);
        Status = "链上确认与回执对账已完成。";
    });

    [RelayCommand]
    private Task VerifyOnline() => Run(async ct =>
    {
        var (item, _) = SelectionForHistory();
        var service = new ReleaseClient(Api, DatasetId, item.Id);
        var result = await service.VerifyAsync(item.Digest, FullScope ? "FULL" : "EVIDENCE_REPLAY",
            UseChain ? "CHAIN_ANCHOR" : "LOCAL_SNAPSHOT", ct);
        VerifyDetails = $"{result.GetProperty("status").GetString()}    ·    {result.GetProperty("verification_scope").GetString()}" +
            $"    ·    {result.GetProperty("trust_basis").GetString()}\n" +
            $"证据可用性   {result.GetProperty("evidence_availability").GetString()}    历史重放   {result.GetProperty("changeset_replay_status").GetString()}\n" +
            $"实测清单   {result.GetProperty("manifest_digest_actual").GetString() ?? "未取得"}";
        foreach (var issue in result.GetProperty("evidence_issues").EnumerateArray().Take(12))
            VerifyDetails += $"\n{issue.GetProperty("component").GetString()} · {issue.GetProperty("reason").GetString()} · " +
                issue.GetProperty("message").GetString();
        Status = "已取得核验报告。";
    });

    [RelayCommand]
    private Task SaveEvidence() => Run(async ct =>
    {
        var (item, _) = SelectionForHistory();
        if (!Directory.Exists(EvidenceDirectory)) throw new InvalidOperationException("请填写已存在的证据导出目录。");
        var service = new ReleaseClient(Api, DatasetId, item.Id);
        var settings = new ChainOptions
        {
            TrustRootPath = TrustPath,
            TrustRootSha256 = TrustPin,
            RpcUrl = Environment.GetEnvironmentVariable("MVM_BESU_RPC_URL") ?? "",
            ProfilePath = Environment.GetEnvironmentVariable("MVM_CONTRACT_PROFILE_PATH") ?? "",
            KeyId = Environment.GetEnvironmentVariable("MVM_SIGNER_KEY_ID") ?? ""
        };
        var material = await service.ExportAsync(EvidenceDirectory, settings, ct);
        EvidenceDirectory = material.Directory;
        AnchorPin = material.AnchorPin;
        VerifyDetails = "证据已独立重放通过。请通过可信渠道另存锚定文件摘要。";
        Status = "已导出 evidence.zip 和独立的 anchor.json。";
    });

    [RelayCommand]
    private Task VerifyOffline() => Run(async ct =>
    {
        if (FullScope && !Directory.Exists(LocalImages)) throw new InvalidOperationException("全量核验需要本地影像根目录。");
        var result = await OfflineAudit.VerifyAsync(Path.Combine(EvidenceDirectory, "evidence.zip"),
            FullScope ? LocalImages : null, Path.Combine(EvidenceDirectory, "anchor.json"), AnchorPin, TrustPath, TrustPin, ct);
        VerifyDetails = $"{result.Status}    ·    {result.Scope}    ·    {result.CommitId:D}\n" +
            $"实测根    {result.Root ?? "未取得"}\n读取文件 {result.CheckedFiles} 份，差异 {result.Differences.Length} 项\n" +
            result.EvidenceIssue?.Message +
            string.Join("\n", result.Differences.Select(x => $"{x.ObjectId:D}    {x.IssueCode}"));
        Status = "离线核验结束。";
    });
}
