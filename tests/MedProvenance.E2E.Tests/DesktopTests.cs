using System.Buffers.Binary;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Headless;
using Avalonia.Headless.XUnit;
using Avalonia.VisualTree;
using MedProvenance.Desktop.Services;
using MedProvenance.Desktop.ViewModels;
using MedProvenance.Desktop.Views;
using MedProvenance.HashInterop;
using Xunit;

[assembly: AvaloniaTestApplication(typeof(MedProvenance.E2E.Tests.DesktopBoot))]

namespace MedProvenance.E2E.Tests;

public static class DesktopBoot
{
    public static AppBuilder BuildAvaloniaApp() => AppBuilder.Configure<Desktop.App>()
        .UseSkia().UseHeadless(new AvaloniaHeadlessPlatformOptions { UseHeadlessDrawing = false });
}

public sealed class DesktopTests
{
    [AvaloniaFact]
    public async Task DesktopReadsPinnedPortalSnapshot()
    {
        if (Environment.GetEnvironmentVariable("MVM_PORTAL_CHECK") is not { } request) return;
        using var input = System.Text.Json.JsonDocument.Parse(request);
        var expected = input.RootElement;
        using var vm = new MainWindowViewModel { Section = 2, ApiAddress = Environment.GetEnvironmentVariable("MVM_TEST_API")! };
        await vm.ConnectCommand.ExecuteAsync(null);
        Assert.True(vm.Connected, vm.Status);
        vm.Dataset = vm.Datasets.Single(d => d.Id == expected.GetProperty("dataset").GetGuid());
        await vm.ViewHistoryCommand.ExecuteAsync(null);
        Assert.Equal(expected.GetProperty("ref").GetGuid(), vm.HistoryRef?.Id);
        Assert.Equal(expected.GetProperty("commit").GetGuid(), vm.SelectedVersion?.Id);
        Assert.Equal(expected.GetProperty("manifest").GetString(), vm.SelectedVersion?.Digest);
        Assert.Equal(expected.GetProperty("parent").GetGuid(), vm.SelectedVersion?.Parent);
        vm.HistoryRef = vm.Branches.Single(r => r.Id == expected.GetProperty("work").GetGuid());
        await vm.ViewHistoryCommand.ExecuteAsync(null);
        Assert.Equal(expected.GetProperty("root").GetGuid(), vm.SelectedVersion?.Id);
        if (Environment.GetEnvironmentVariable("MVM_PORTAL_RESULT") is { } receipt)
            await File.WriteAllTextAsync(receipt, expected.GetProperty("commit").GetString());
    }

    private static byte[] Volume()
    {
        var bytes = new byte[352 + 8 * 8 * 2];
        void Short(int pos, short n) => BinaryPrimitives.WriteInt16LittleEndian(bytes.AsSpan(pos), n);
        void Float(int pos, float n) => BinaryPrimitives.WriteSingleLittleEndian(bytes.AsSpan(pos), n);
        BinaryPrimitives.WriteInt32LittleEndian(bytes, 348);
        Short(40, 3); Short(42, 8); Short(44, 8); Short(46, 2);
        Short(70, 2); Short(72, 8);
        for (int i = 0; i <= 3; i++) Float(76 + i * 4, 1);
        Float(108, 352);
        Float(112, 2); Float(116, -10);
        "n+1\0"u8.CopyTo(bytes.AsSpan(344));
        for (int i = 0; i < 128; i++) bytes[352 + i] = (byte)(i % 64);
        return bytes;
    }

    [Fact]
    public async Task RejectsZeroLengthAndIgnoresIncompleteDownloads()
    {
        var temp = Directory.CreateTempSubdirectory("mvm-scan-");
        try
        {
            foreach (var name in new[] { "bad.dcm123", "bad.part", "bad.dcm.tmp", "bad.crdownload", "bad.zip" })
                File.WriteAllBytes(Path.Combine(temp.FullName, name), []);
            var engine = new ManagedStreamingHashEngine();
            Assert.Empty(await LocalCatalog.ScanAsync(temp.FullName, engine, default));
            File.WriteAllBytes(Path.Combine(temp.FullName, "empty.dcm"), []);
            await Assert.ThrowsAsync<InvalidDataException>(() => LocalCatalog.ScanAsync(temp.FullName, engine, default));
        }
        finally { temp.Delete(true); }
    }

    [AvaloniaTheory]
    [InlineData(980, 670)]
    [InlineData(1270, 850)]
    public async Task DesktopScansAndNavigatesLocalSlices(int width, int height)
    {
        var temp = Directory.CreateTempSubdirectory("mvm-preview-");
        var vm = new MainWindowViewModel();
        var window = new MainWindow { DataContext = vm, Width = width, Height = height };
        try
        {
            window.Show();
            var folder = Directory.CreateDirectory(Path.Combine(temp.FullName, new string('x', 120), new string('y', 110)));
            await File.WriteAllBytesAsync(Path.Combine(folder.FullName, "本地样本.nii"), Volume());
            await vm.Scan(temp.FullName);
            var scanned = Assert.Single(vm.Files);
            Assert.Equal(temp.Name, vm.FolderName);
            Assert.False(vm.CanImport);
            vm.Connected = true;
            Assert.False(vm.CanImport);
            vm.Dataset = new(Guid.CreateVersion7(), "本地演示");
            Assert.True(vm.CanImport);
            vm.Selection.Clear();
            Assert.False(vm.CanImportSelection);
            vm.Selection.Add(scanned);
            Assert.True(vm.CanImportSelection);
            vm.Connected = false;
            Assert.False(vm.CanImportSelection);
            Assert.NotNull(vm.Current);
            await vm.PreviousCommand.ExecuteAsync(null);
            Assert.NotNull(vm.Image);
            Assert.Equal(1, vm.Frame);
            Assert.Equal(2, vm.FrameCount);
            Assert.False(vm.CanPrevious);
            Assert.True(vm.CanNext);
            Assert.False(vm.HasMask);
            await vm.NextCommand.ExecuteAsync(null);
            Assert.True(vm.CanPrevious);
            Assert.False(vm.CanNext);
            Assert.Equal(2, vm.Frame);
            Assert.Contains("NIfTI", vm.PreviewCaption);
            await Avalonia.Threading.Dispatcher.UIThread.InvokeAsync(() => window.UpdateLayout(),
                Avalonia.Threading.DispatcherPriority.Background);
            AvaloniaHeadlessPlatform.ForceRenderTimerTick(3);
            using var capture = window.CaptureRenderedFrame();
            Assert.NotNull(capture);
            Assert.True(capture.PixelSize.Width >= width);
            foreach (var button in window.GetVisualDescendants().OfType<Button>().Where(b => b.IsEffectivelyVisible))
            {
                var pos = button.TranslatePoint(default, window);
                Assert.True(pos?.X >= 0 && pos.Value.X + button.Bounds.Width <= width + 1, button.Content?.ToString());
            }
            if (Environment.GetEnvironmentVariable("MVM_UI_TEST_OUTPUT") is { } path)
                capture.Save(Path.Combine(path, $"desktop-{width}.png"));
        }
        finally
        {
            window.Close();
            temp.Delete(true);
        }
    }

    [AvaloniaFact]
    public async Task WorkspaceRejectsEmptySelectionAndCanStageAnImportedSlice()
    {
        var temp = Directory.CreateTempSubdirectory("mvm-workspace-");
        var vm = new MainWindowViewModel { Section = 1 };
        var window = new MainWindow { DataContext = vm, Width = 1160, Height = 760 };
        try
        {
            window.Show();
            await vm.StageSelectedCommand.ExecuteAsync(null);
            Assert.Contains("请先选中", vm.Status);
            if (Environment.GetEnvironmentVariable("MVM_TEST_API") is { } api)
            {
                vm.ApiAddress = api;
                await vm.ConnectCommand.ExecuteAsync(null);
                Assert.True(vm.Connected, vm.Status);
                vm.Name = "桌面测试 " + Guid.NewGuid().ToString("N")[..6];
                await vm.CreateDatasetCommand.ExecuteAsync(null);
                Assert.NotNull(vm.Dataset);
                var synthetic = Environment.GetEnvironmentVariable("MVM_DESKTOP_SAMPLES");
                if (synthetic == null)
                {
                    await File.WriteAllBytesAsync(Path.Combine(temp.FullName, "a.nii"), Volume());
                    await File.WriteAllBytesAsync(Path.Combine(temp.FullName, "b.nii"), Volume());
                }
                await vm.Scan(synthetic ?? temp.FullName);
                await vm.ImportAllCommand.ExecuteAsync(null);
                Assert.True(vm.Registered.Count == 2, vm.Status);
                await vm.AddToWorkspaceCommand.ExecuteAsync(null);
                Assert.True(vm.WorkItems.Count == 2, vm.Status);
                Assert.True(vm.HasWorkspace);
                vm.CheckedItems.Add(vm.WorkItems[0]);
                await vm.StageSelectedCommand.ExecuteAsync(null);
                Assert.True(vm.WorkItems.Count(x => x.State == "已暂存") == 1, vm.Status);
                Assert.StartsWith("预览通过", vm.Validation);
                Assert.True(vm.PreviewPassed);
                var original = vm.WorkId;
                vm.Message = "保留这份草稿";
                Assert.True(vm.CanCommit);
                vm.WorkId = Guid.CreateVersion7().ToString();
                await vm.OpenWorkspaceCommand.ExecuteAsync(null);
                Assert.True(vm.WorkspacePending);
                Assert.False(vm.CanCommit);
                Assert.False(vm.CanStage);
                vm.CancelWorkspaceSwitchCommand.Execute(null);
                Assert.Equal(original, vm.WorkId);
                Assert.Equal("保留这份草稿", vm.Message);
                Assert.True(vm.CanCommit);
                Assert.Contains("待复核", vm.QualitySummary);
                await vm.ViewHistoryCommand.ExecuteAsync(null);
                await vm.NewWorkspaceCommand.ExecuteAsync(null);
                Assert.NotEqual(original, vm.WorkId);
                Assert.True(vm.EmptyWorkspace);
                Assert.True(vm.HasWorkspace);
                Assert.NotEmpty(vm.QualitySummary);
                Assert.Empty(vm.Message);
                vm.WorkId = original;
                await vm.OpenWorkspaceCommand.ExecuteAsync(null);
                Assert.Equal("保留这份草稿", vm.Message);
                Assert.True(vm.CanCommit);
            }
            await Avalonia.Threading.Dispatcher.UIThread.InvokeAsync(() => window.UpdateLayout(),
                Avalonia.Threading.DispatcherPriority.Background);
            AvaloniaHeadlessPlatform.ForceRenderTimerTick(3);
            using var capture = window.CaptureRenderedFrame();
            Assert.NotNull(capture);
            if (Environment.GetEnvironmentVariable("MVM_UI_TEST_OUTPUT") is { } path)
                capture.Save(Path.Combine(path, "desktop-workspace.png"));
            if (Environment.GetEnvironmentVariable("MVM_TEST_API") != null)
            {
                vm.Message = "冻结选择";
                await vm.CommitCommand.ExecuteAsync(null).WaitAsync(TimeSpan.FromSeconds(60));
                Assert.True(vm.Versions.Count == 1, vm.Status);
                var root = vm.Versions.Single();
                Assert.Equal(1, root.Count);
                vm.Section = 1;
                vm.CheckedItems.Add(Assert.Single(vm.WorkItems));
                await vm.StageSelectedCommand.ExecuteAsync(null);
                vm.Message = "补齐第二份影像";
                await vm.CommitCommand.ExecuteAsync(null).WaitAsync(TimeSpan.FromSeconds(60));
                Assert.True(vm.Versions.Count == 2, vm.Status);
                await vm.CompareCommand.ExecuteAsync(null);
                Assert.Single(vm.Differences);
                vm.SelectedVersion = vm.Versions[1];
                await vm.RestoreCommand.ExecuteAsync(null);
                Assert.True(vm.Section == 1, vm.Status);
                await vm.CommitCommand.ExecuteAsync(null).WaitAsync(TimeSpan.FromSeconds(60));
                Assert.Equal(root.Root, vm.SelectedVersion?.Root);
                Assert.NotEqual(root.Digest, vm.SelectedVersion?.Digest);
                Assert.Equal(root.Id, vm.SelectedVersion?.Restored);
                await Avalonia.Threading.Dispatcher.UIThread.InvokeAsync(() => window.UpdateLayout(),
                    Avalonia.Threading.DispatcherPriority.Background);
                AvaloniaHeadlessPlatform.ForceRenderTimerTick(3);
                using var history = window.CaptureRenderedFrame();
                Assert.NotNull(history);
                if (Environment.GetEnvironmentVariable("MVM_UI_TEST_OUTPUT") is { } output)
                    history.Save(Path.Combine(output, "desktop-history.png"));
                if (Environment.GetEnvironmentVariable("MVM_TEST_EXPORT") is { } export)
                {
                    vm.Section = 3;
                    await vm.PublishCommand.ExecuteAsync(null).WaitAsync(TimeSpan.FromSeconds(60));
                    Assert.Contains("RELEASED", vm.ReleaseDetails);
                    Assert.True(vm.Published);
                    Assert.Contains(vm.Receipt, field => field.Label == "交易哈希" && field.Value.StartsWith("0x", StringComparison.Ordinal));
                    vm.Section = 4;
                    await vm.VerifyOnlineCommand.ExecuteAsync(null).WaitAsync(TimeSpan.FromSeconds(60));
                    Assert.True(vm.VerifyDetails.StartsWith("PASS", StringComparison.Ordinal), vm.VerifyDetails);
                    vm.EvidenceDirectory = export;
                    await vm.SaveEvidenceCommand.ExecuteAsync(null).WaitAsync(TimeSpan.FromSeconds(60));
                    Assert.True(vm.AnchorPin.Length == 64, vm.Status);
                    await File.WriteAllTextAsync(Path.Combine(export, "pin.txt"), vm.AnchorPin);

                    // 在未发布的根版本重放另一份证据，随后在线核验必须单独报告本次失败。
                    Assert.NotNull(vm.SelectedVersion);
                    var published = vm.SelectedVersion.Id;
                    vm.SelectedVersion = root;
                    vm.FullScope = false;
                    await vm.VerifyOfflineCommand.ExecuteAsync(null);
                    Assert.StartsWith("PASS", vm.VerifyDetails);
                    Assert.Contains(published.ToString(), vm.VerifyDetails);
                    await vm.VerifyOnlineCommand.ExecuteAsync(null).WaitAsync(TimeSpan.FromSeconds(60));
                    Assert.DoesNotContain("PASS", vm.VerifyDetails);
                    Assert.Contains(root.Id.ToString(), vm.VerifyDetails);
                    Assert.Contains("NOT_FOUND", vm.VerifyDetails);
                }
            }
        }
        finally
        {
            window.Close();
            temp.Delete(true);
        }
    }
}
