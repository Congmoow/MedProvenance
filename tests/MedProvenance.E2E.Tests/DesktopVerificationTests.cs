using System.IO.Compression;
using System.Text.Json;
using Avalonia.Controls;
using Avalonia.Headless;
using Avalonia.Headless.XUnit;
using Avalonia.VisualTree;
using MedProvenance.Chain;
using MedProvenance.Desktop.ViewModels;
using MedProvenance.Desktop.Views;
using MedProvenance.Protocol;
using Xunit;

namespace MedProvenance.E2E.Tests;

public sealed class DesktopVerificationTests : IDisposable
{
    private readonly DirectoryInfo _directory = Directory.CreateTempSubdirectory("mvm-offline-");
    private readonly Guid _commit = Guid.CreateVersion7();
    private readonly string _trustPin;
    private readonly string _anchorPin;
    private string LocalPath(string name) => Path.Combine(_directory.FullName, name);

    public DesktopVerificationTests()
    {
        // 构造独立的公开测试信任根和单版本证据，不依赖已部署的链或任何私钥。
        var address = "0x" + new string('1', 40);
        var block = "0x" + new string('2', 64);
        var root = new TrustRoot("1.0", "123", "123", block, "0x" + new string('3', 40),
            new string('4', 64), 1, 1, block, "QBFT", [address], [new(address, "test", 1, null)]);
        _trustPin = CanonicalJson.Digest(root);
        File.WriteAllBytes(LocalPath("trust.json"), CanonicalJson.Bytes(root));
        var dataset = Guid.CreateVersion7();
        var files = Enumerable.Range(0, 3).Select(i => new ObjectState("1.0", Guid.CreateVersion7(), "case",
            "other", "OTHER", $"{i}.bin", 1, ProtocolConstants.Sha256Hex([(byte)i]),
            JsonSerializer.SerializeToElement(new { }))).OrderBy(s => s.ObjectId).ToArray();
        var delta = new Changeset("1.0", dataset, null, null, Guid.CreateVersion7(), "2026-12-31T00:00:00.000Z",
            "合成文件", null, null, files.Select(s => new Change(s.ObjectId, "ADDED", null, s)).ToArray());
        var digest = CanonicalJson.Digest(delta);
        var snapshot = Snapshot.Build(dataset, _commit, null, null, digest, files.Select(s => s.Entry()));
        var anchor = new PinnedAnchor(_trustPin, root.NetworkId, root.ContractAddress, snapshot.Commitment(address),
            new Confirmation(1, block, "0x" + new string('5', 64)));
        _anchorPin = CanonicalJson.Digest(anchor);
        File.WriteAllBytes(LocalPath("anchor.json"), CanonicalJson.Bytes(anchor));
        using var archive = ZipFile.Open(LocalPath("evidence.zip"), ZipArchiveMode.Create);
        void Add<T>(string name, T value)
        {
            using var output = archive.CreateEntry(name).Open();
            output.Write(CanonicalJson.Bytes(value));
        }
        Add("bundle.json", new BundleDescriptor("1.0", ProtocolConstants.CanonicalizationScheme, dataset, _commit,
            snapshot.Digest, [new(_commit, snapshot.Digest, digest, null, null)]));
        Add("objects/" + digest, delta);
        Add("objects/" + snapshot.Digest, snapshot.Manifest);
        foreach (var shard in snapshot.Shards) Add("objects/" + CanonicalJson.Digest(shard), shard);
    }

    private MainWindowViewModel Workbench() => new()
    {
        EvidenceDirectory = _directory.FullName, LocalImages = LocalPath("images"),
        TrustPath = LocalPath("trust.json"), TrustPin = _trustPin, AnchorPin = _anchorPin
    };

    [Theory]
    [InlineData(3, false, "PASS")]
    [InlineData(3, true, "FILE_MISMATCH")]
    [InlineData(2, true, "FILE_MISMATCH")]
    [InlineData(2, false, "INCOMPLETE")]
    [InlineData(0, false, "INCOMPLETE")]
    public async Task FullAuditCountsCompletedReadsIncludingMismatches(int present, bool changed, string status)
    {
        using var vm = Workbench();
        Directory.CreateDirectory(vm.LocalImages);
        for (var i = 0; i < present; i++)
            File.WriteAllBytes(Path.Combine(vm.LocalImages, $"{i}.bin"), [(byte)(changed && i == 0 ? 42 : i)]);

        var result = await OfflineAudit.VerifyAsync(LocalPath("evidence.zip"), vm.LocalImages,
            LocalPath("anchor.json"), _anchorPin, vm.TrustPath, _trustPin, CancellationToken.None);
        Assert.Equal(status, result.Status);
        Assert.Equal(3, result.ExpectedFiles);
        Assert.Equal(present, result.CheckedFiles);
        Assert.Equal(3 - present, result.Differences.Count(d => d.IssueCode == "MISSING"));
        Assert.Equal(changed ? 1 : 0, result.Differences.Count(d => d.IssueCode == "FILE_MISMATCH"));
        await vm.VerifyOfflineCommand.ExecuteAsync(null);
        Assert.StartsWith(status + " ", vm.VerifyDetails);
        Assert.Contains("应检 3 份", vm.VerifyDetails);
        Assert.Contains($"读取文件 {present} 份", vm.VerifyDetails);
        Assert.Contains($"缺失 {3 - present} 份", vm.VerifyDetails);
        Assert.Contains($"内容不符 {(changed ? 1 : 0)} 份", vm.VerifyDetails);
    }

    [Theory]
    [InlineData("online")]
    [InlineData("offline")]
    [InlineData("export")]
    public async Task NewAttemptReplacesPreviousPassEvenWhenValidationFails(string operation)
    {
        using var vm = Workbench();
        vm.FullScope = false;
        await vm.VerifyOfflineCommand.ExecuteAsync(null);
        Assert.StartsWith("PASS", vm.VerifyDetails);
        Assert.Contains(_commit.ToString(), vm.VerifyDetails);
        Assert.Contains("读取文件 0 份", vm.VerifyDetails);
        if (operation == "offline") vm.AnchorPin = new string('0', 64);
        var command = operation switch
        {
            "online" => vm.VerifyOnlineCommand,
            "offline" => vm.VerifyOfflineCommand,
            _ => vm.SaveEvidenceCommand
        };
        await command.ExecuteAsync(null);
        Assert.DoesNotContain("PASS", vm.VerifyDetails);
        Assert.Contains(vm.Status, vm.VerifyDetails);
        Assert.True(vm.Available);
        vm.AnchorPin = _anchorPin;
        await vm.VerifyOfflineCommand.ExecuteAsync(null);
        Assert.StartsWith("PASS", vm.VerifyDetails);
    }

    [Fact]
    public async Task CancellingANewAttemptClearsTheOldPassBeforeReading()
    {
        using var vm = Workbench();
        vm.FullScope = false;
        await vm.VerifyOfflineCommand.ExecuteAsync(null);
        Assert.StartsWith("PASS", vm.VerifyDetails);
        string? pending = null;
        vm.PropertyChanged += (_, e) =>
        {
            if (e.PropertyName != nameof(vm.VerifyDetails) || pending != null) return;
            pending = vm.VerifyDetails;
            vm.CancelCommand.Execute(null);
        };
        await vm.VerifyOfflineCommand.ExecuteAsync(null);
        Assert.StartsWith("正在", pending);
        Assert.DoesNotContain("PASS", vm.VerifyDetails);
        Assert.Contains("取消", vm.VerifyDetails);
        Assert.True(vm.Available);
    }

    [Fact]
    public async Task OfflinePassIdentifiesItsOwnSnapshotAndClearsWhenInputsChange()
    {
        using var vm = Workbench();
        vm.SelectedVersion = new(Guid.CreateVersion7(), "V6", "另一快照", "", "", 1, 1, null, null);
        vm.FullScope = false;
        await vm.VerifyOfflineCommand.ExecuteAsync(null);
        Assert.StartsWith("PASS", vm.VerifyDetails);
        Assert.Contains("离线", vm.VerifyDetails);
        Assert.True(vm.VerificationPassed);
        Assert.Equal("证据重放通过", vm.VerificationTitle);
        Assert.Contains(_commit.ToString(), vm.VerifyDetails);
        Assert.Contains("V6", vm.VerifyDetails);
        vm.FullScope = true;
        Assert.Equal("等待核验", vm.VerificationTitle);
        Assert.False(vm.VerificationPassed);
        Assert.DoesNotContain("PASS", vm.VerifyDetails);
        vm.FullScope = false;
        await vm.VerifyOfflineCommand.ExecuteAsync(null);
        Assert.StartsWith("PASS", vm.VerifyDetails);
        vm.EvidenceDirectory = LocalPath("other");
        Assert.DoesNotContain("PASS", vm.VerifyDetails);
    }

    [AvaloniaFact]
    public async Task ResultPanelShowsCurrentFailureAndEmptyDirectoryCounts()
    {
        using var vm = Workbench();
        var window = new MainWindow { DataContext = vm, Width = 980, Height = 670 };
        try
        {
            window.Show();
            vm.Section = 4;
            vm.FullScope = false;
            await vm.VerifyOfflineCommand.ExecuteAsync(null);
            var panel = Assert.Single(window.GetVisualDescendants().OfType<SelectableTextBlock>(),
                text => text.IsEffectivelyVisible && text.Text == vm.VerifyDetails);
            Assert.StartsWith("PASS", panel.Text);
            await vm.VerifyOnlineCommand.ExecuteAsync(null);
            Assert.DoesNotContain("PASS", panel.Text);
            Assert.True(vm.VerificationFailed);
            Assert.False(vm.VerificationPassed);
            Assert.Contains(vm.Status, panel.Text);
            Capture("failure");

            vm.FullScope = true;
            Directory.CreateDirectory(vm.LocalImages);
            await vm.VerifyOfflineCommand.ExecuteAsync(null);
            Assert.Contains("读取文件 0 份", panel.Text);
            Assert.Contains("缺失 3 份", panel.Text);
            Capture("missing");
        }
        finally { window.Close(); }

        void Capture(string name)
        {
            if (Environment.GetEnvironmentVariable("MVM_UI_TEST_OUTPUT") is not { } output) return;
            window.UpdateLayout();
            AvaloniaHeadlessPlatform.ForceRenderTimerTick(3);
            using var frame = window.CaptureRenderedFrame();
            Assert.NotNull(frame);
            frame.Save(Path.Combine(output, $"desktop-verify-{name}.png"));
        }
    }

    public void Dispose() => _directory.Delete(true);
}
