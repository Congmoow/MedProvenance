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
    private const string VerificationPrompt = "选择证据重放或全量核验。";
    [ObservableProperty] private string _releaseNote = "";
    [ObservableProperty] private string _releaseDetails = "从版本历史选择需要正式发布的快照。";
    [ObservableProperty] private string _verifyDetails = VerificationPrompt;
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
        VerifyDetails = VerificationPrompt;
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
        ReleaseDetails = "正在读取发布记录…";
        var (item, _) = SelectionForHistory();
        var result = await Api.GetAsync($"datasets/{DatasetId}/commits/{item.Id}/release", ct);
        ReleaseDetails = ReleaseText(result);
        Status = "已读取当前快照的发布记录。";
    }, reason => ReleaseDetails = reason.StartsWith("NOT_FOUND", StringComparison.Ordinal)
        ? "未取得该快照的发布记录。快照可能尚未发布，或当前账号无权查看。"
        : $"读取发布记录未完成\n{reason}");

    [RelayCommand]
    private Task Publish() => Run(async ct =>
    {
        ReleaseDetails = "正在复核发布请求…";
        var (item, _) = SelectionForHistory();
        if (_releaseTarget != item.Id || _frozenNote != ReleaseNote)
        {
            _releaseKey = Guid.NewGuid().ToString();
            _releaseTarget = item.Id;
            _frozenNote = ReleaseNote;
        }
        var service = new ReleaseClient(Api, DatasetId, item.Id);
        var progress = new Progress<string>(s =>
        {
            if (_job?.Token == ct && !ct.IsCancellationRequested) ReleaseDetails = s;
        });
        var result = await service.ReleaseAsync(_releaseKey!, _frozenNote, progress, ct);
        ReleaseDetails = ReleaseText(result);
        Status = "链上确认与回执对账已完成。";
    }, reason => ReleaseDetails = $"发布操作未完成，请读取发布记录确认最终状态。\n{reason}");

    private string VerificationScope => FullScope ? "FULL" : "EVIDENCE_REPLAY";
    private string TrustBasis => UseChain ? "CHAIN_ANCHOR" : "LOCAL_SNAPSHOT";

    private void ResetVerification()
    {
        VerifyDetails = VerificationPrompt;
        ClearIdleStatus();
    }

    partial void OnFullScopeChanged(bool value) => ResetVerification();
    partial void OnUseChainChanged(bool value) => ResetVerification();
    partial void OnLocalImagesChanged(string value) => ResetVerification();
    partial void OnEvidenceDirectoryChanged(string value) => ResetVerification();
    partial void OnAnchorPinChanged(string value) => ResetVerification();
    partial void OnTrustPathChanged(string value) => ResetVerification();
    partial void OnTrustPinChanged(string value) => ResetVerification();

    // 先替换上次结论，再做参数校验。失败和取消也必须更新主结果区。
    private Task RunVerification(string context, Func<CancellationToken, Task<string>> operation) =>
        Run(async ct =>
        {
            Status = $"正在{context}…";
            VerifyDetails = Status;
            ct.ThrowIfCancellationRequested();
            var details = await operation(ct);
            ct.ThrowIfCancellationRequested();
            VerifyDetails = details;
        }, reason => VerifyDetails = $"{context} 未完成\n{reason}");

    [RelayCommand]
    private Task VerifyOnline() => RunVerification($"在线核验 · {SelectedLabel} · {VerificationScope} · {TrustBasis}", async ct =>
    {
        var (item, _) = SelectionForHistory();
        var service = new ReleaseClient(Api, DatasetId, item.Id);
        var result = await service.VerifyAsync(item.Digest, VerificationScope, TrustBasis, ct);
        var details = $"{result.GetProperty("status").GetString()}    ·    在线核验    ·    {result.GetProperty("verification_scope").GetString()}" +
            $"    ·    {result.GetProperty("trust_basis").GetString()}\n" +
            $"快照   {item.Label} · {item.Id:D}\n" +
            $"证据可用性   {result.GetProperty("evidence_availability").GetString()}    历史重放   {result.GetProperty("changeset_replay_status").GetString()}\n" +
            $"实测清单   {result.GetProperty("manifest_digest_actual").GetString() ?? "未取得"}";
        foreach (var issue in result.GetProperty("evidence_issues").EnumerateArray().Take(12))
            details += $"\n{issue.GetProperty("component").GetString()} · {issue.GetProperty("reason").GetString()} · " +
                issue.GetProperty("message").GetString();
        Status = "已取得核验报告。";
        return details;
    });

    [RelayCommand]
    private Task SaveEvidence() => RunVerification($"在线核对并导出 · {SelectedLabel}", async ct =>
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
        Status = "已导出 evidence.zip 和独立的 anchor.json。";
        return $"快照 {item.Label} · {item.Id:D} 的证据已独立重放通过。请通过可信渠道另存锚定文件摘要。";
    });

    [RelayCommand]
    private Task VerifyOffline() => RunVerification($"离线核验 · {VerificationScope}", async ct =>
    {
        if (FullScope && !Directory.Exists(LocalImages)) throw new InvalidOperationException("全量核验需要本地影像根目录。");
        var result = await OfflineAudit.VerifyAsync(Path.Combine(EvidenceDirectory, "evidence.zip"),
            FullScope ? LocalImages : null, Path.Combine(EvidenceDirectory, "anchor.json"), AnchorPin, TrustPath, TrustPin, ct);
        var lines = new List<string>
        {
            $"{result.Status}    ·    离线核验    ·    {result.Scope}",
            $"证据包快照   {result.CommitId:D}"
        };
        if (SelectedVersion is { } selected && selected.Id != result.CommitId)
            lines.Add($"此结果仅适用于离线证据包，与当前在线快照 {selected.Label} 无关。");
        lines.Add($"实测根    {result.Root ?? "未取得"}");
        if (result.ExpectedFiles is int expected)
        {
            var missing = result.Differences.Count(x => x.IssueCode == "MISSING");
            var mismatch = result.Differences.Count(x => x.IssueCode == "FILE_MISMATCH");
            var unreadable = result.Differences.Length - missing - mismatch;
            lines.Add($"应检 {expected} 份，读取文件 {result.CheckedFiles} 份，缺失 {missing} 份，读取失败 {unreadable} 份，内容不符 {mismatch} 份。");
        }
        else lines.Add("未执行影像文件核对，读取文件 0 份。");
        if (result.EvidenceIssue != null) lines.Add(result.EvidenceIssue.Message);
        lines.AddRange(result.Differences.Select(x => $"{x.ObjectId:D}    {x.IssueCode}"));
        Status = "离线核验结束。";
        return string.Join("\n", lines);
    });
}
