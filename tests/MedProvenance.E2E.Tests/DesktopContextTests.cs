using Avalonia.Controls;
using Avalonia.Headless.XUnit;
using Avalonia.VisualTree;
using MedProvenance.Desktop.ViewModels;
using MedProvenance.Desktop.Views;
using Xunit;

namespace MedProvenance.E2E.Tests;

public sealed class DesktopContextTests
{
    private static VersionChoice Version(string label) =>
        new(Guid.CreateVersion7(), label, "合成版本", "", "", 1, 1, null, null);

    [AvaloniaFact]
    public void EmptyBranchRequiresATargetOnlyForOnlineActions()
    {
        using var vm = new MainWindowViewModel();
        var window = new MainWindow { DataContext = vm, Width = 980, Height = 670 };
        try
        {
            window.Show();
            Button Find(string label) => Assert.Single(window.GetVisualDescendants().OfType<Button>(),
                button => button.IsEffectivelyVisible && button.Content?.ToString() == label);
            vm.Section = 2;
            var empty = new BranchChoice(Guid.CreateVersion7(), "main", null, 0, "ACTIVE");
            vm.Branches = [empty];
            vm.HistoryRef = empty;
            window.UpdateLayout();
            Assert.Equal("暂无快照", vm.HeaderSnapshot);
            Assert.Contains("首次提交", vm.SnapshotInfo);
            Assert.True(Find("新建工作区").IsEffectivelyEnabled);
            Assert.False(Find("创建恢复工作区").IsEffectivelyEnabled);
            Assert.False(Find("从所选快照创建分支").IsEffectivelyEnabled);
            vm.Section = 3;
            window.UpdateLayout();
            Assert.False(Find("复核并发布").IsEffectivelyEnabled);
            Assert.False(Find("读取发布记录").IsEffectivelyEnabled);
            vm.Section = 4;
            window.UpdateLayout();
            Assert.False(Find("发起在线核验").IsEffectivelyEnabled);
            Assert.False(Find("在线核对并导出").IsEffectivelyEnabled);
            Assert.True(Find("运行离线核验").IsEffectivelyEnabled);
            vm.Dataset = new(Guid.CreateVersion7(), "另一个库");
            Assert.Equal("未选择快照", vm.HeaderSnapshot);
            Assert.DoesNotContain("首次提交", vm.SelectedLabel);
        }
        finally { window.Close(); }
    }

    [AvaloniaTheory]
    [InlineData(980)]
    [InlineData(1270)]
    public void HistoryAndWorkspaceDisplaySeparateBranchesAndSnapshots(int width)
    {
        using var vm = new MainWindowViewModel();
        var window = new MainWindow { DataContext = vm, Width = width, Height = 670 };
        try
        {
            window.Show();
            var first = Version("V1");
            var second = Version("V2");
            var branch = new BranchChoice(Guid.CreateVersion7(), "WORK/review", second.Id, 2, "ACTIVE");
            vm.RefName = "main";
            vm.BaseLabel = $"工作区基准 · {first.Short}";
            vm.Branches = [branch];
            vm.HistoryRef = branch;
            vm.Versions = [second, first];
            vm.SelectedVersion = second;
            foreach (var section in new[] { 2, 3, 4, 1, 0, 2 })
            {
                vm.Status = "旧页面错误";
                vm.Section = section;
                window.UpdateLayout();
                var workspace = section is 0 or 1;
                var label = workspace ? vm.BaseLabel : $"快照 V2 · {second.Short}";
                Assert.Equal(workspace ? "main" : branch.Name, vm.HeaderBranch);
                Assert.Equal(label, vm.HeaderSnapshot);
                Assert.Empty(vm.Status);
                var header = Assert.Single(window.GetVisualDescendants().OfType<TextBlock>(),
                    t => t.IsEffectivelyVisible && t.Text == label);
                Assert.True(header.Bounds.Width > 0);
            }
            Assert.Same(second, vm.SelectedVersion);
            Assert.Equal("main", vm.RefName);
            Assert.Contains(first.Short, vm.BaseLabel);
        }
        finally { window.Close(); }
    }

    [AvaloniaFact]
    public void PublishedSnapshotShowsVerificationAndKeepsCompleteIdentifiers()
    {
        using var vm = new MainWindowViewModel { Section = 3 };
        var first = Version("V1");
        var released = Version("V2") with
        {
            HasRelease = true, Parent = first.Id, Restored = first.Id,
            Digest = new string('a', 64), Root = new string('b', 64)
        };
        vm.Versions = [released, first];
        vm.SelectedVersion = released;
        var window = new MainWindow { DataContext = vm, Width = 980, Height = 670 };
        try
        {
            window.Show();
            bool Visible(string name) => window.GetVisualDescendants().OfType<Button>()
                .Any(b => b.IsEffectivelyVisible && b.Content as string == name);
            Assert.True(vm.Published);
            Assert.True(Visible("前往完整性核验"));
            Assert.False(Visible("复核并发布"));
            Assert.Empty(vm.Receipt);
            Assert.Contains("读取发布记录", vm.ReleaseDetails);
            Assert.Equal(first.Id.ToString(), vm.HistoryDetails.Single(f => f.Label == "恢复来源").Value);
            var field = vm.HistoryDetails.Single(f => f.Label == "Manifest v4");
            Assert.Equal(released.Digest, field.Value);
            Assert.Contains("…", field.Display);
            Assert.Equal("复制完整Manifest v4", field.CopyName);
            vm.OpenVerificationCommand.Execute(null);
            Assert.True(vm.VerifyVisible);
            Assert.Same(released, vm.SelectedVersion);
            vm.Section = 3;
            vm.SelectedVersion = first;
            window.UpdateLayout();
            Assert.False(vm.Published);
            Assert.True(Visible("复核并发布"));
            Assert.False(Visible("前往完整性核验"));
            Assert.DoesNotContain(vm.HistoryDetails, f => f.Label == "恢复来源");
        }
        finally { window.Close(); }
    }

    [Theory]
    [InlineData(StagingState.Unstaged, "未暂存", false, false)]
    [InlineData(StagingState.Staged, "已暂存", true, false)]
    [InlineData(StagingState.Modified, "暂存后有修改", false, true)]
    [InlineData(StagingState.Retained, "仍在暂存", false, true)]
    public void StagingBadgesKeepTextAndRevisionStateTogether(StagingState stage, string text, bool staged, bool attention)
    {
        var row = new WorkItem(Guid.CreateVersion7(), "scan/phantom.dcm", "移动", "raw-imaging", stage, null);
        Assert.Equal(text, row.State);
        Assert.Equal(staged, row.Staged);
        Assert.Equal(attention, row.NeedsAttention);
    }

    [Fact]
    public void ChangingContextInvalidatesPriorResultsAndStatus()
    {
        using var vm = new MainWindowViewModel { Section = 2 };
        var old = Version("V1");
        var next = Version("V2");
        vm.SelectedVersion = old;
        vm.Status = "旧版本错误";
        vm.ReleaseDetails = "旧回执";
        vm.VerifyDetails = "PASS";
        vm.SelectedVersion = next;
        Assert.Empty(vm.Status);
        Assert.DoesNotContain("旧回执", vm.ReleaseDetails);
        Assert.DoesNotContain("PASS", vm.VerifyDetails);
        Assert.Contains(next.Id.ToString(), vm.HeaderSnapshotHint);
        vm.Differences = ["旧对比"];
        vm.Status = "旧对比";
        vm.Comparison = old;
        Assert.Empty(vm.Differences);
        Assert.Empty(vm.Status);
        vm.Status = "旧分支提示";
        vm.HistoryRef = new(Guid.CreateVersion7(), "WORK/next", null, 0, "ACTIVE");
        Assert.Empty(vm.Status);
        Assert.Null(vm.SelectedVersion);
        Assert.DoesNotContain(next.Short, vm.HeaderSnapshot);
        vm.Status = "旧数据集提示";
        vm.Dataset = new(Guid.CreateVersion7(), "第二个合成库");
        Assert.Empty(vm.Status);
        Assert.Null(vm.HistoryRef);
        Assert.Equal("main", vm.HeaderBranch);
        vm.Section = 4;
        vm.Status = "旧核验提示";
        vm.FullScope = false;
        Assert.Empty(vm.Status);
        vm.Available = false;
        vm.Status = "核验进行中";
        vm.Section = 2;
        Assert.Equal("核验进行中", vm.Status);
    }

    [Fact]
    public void ComparisonUsesTheSelectedParentAndCannotCompareWithItself()
    {
        using var vm = new MainWindowViewModel { Section = 2 };
        var first = Version("V1");
        var middle = Version("V3") with { Parent = first.Id };
        var head = Version("V6") with { Parent = middle.Id };
        vm.Versions = [head, middle, first];
        vm.SelectedVersion = head;
        Assert.Same(middle, vm.Comparison);
        Assert.Contains("从 V3 到 V6", vm.ComparisonHint);
        vm.SelectedVersion = middle;
        Assert.Same(first, vm.Comparison);
        Assert.Contains("从 V1 到 V3", vm.ComparisonHint);
        Assert.DoesNotContain(middle, vm.ComparisonOptions);
        Assert.True(vm.CompareCommand.CanExecute(null));
        vm.Comparison = middle;
        Assert.False(vm.CompareCommand.CanExecute(null));
        vm.SelectedVersion = first;
        Assert.Null(vm.Comparison);
        Assert.False(vm.CompareCommand.CanExecute(null));
        vm.Comparison = head;
        Assert.True(vm.CompareCommand.CanExecute(null));
        vm.SelectedVersion = null;
        Assert.False(vm.HasComparisons);
        Assert.DoesNotContain("V1", vm.ComparisonHint);
        Assert.False(vm.CompareCommand.CanExecute(null));
    }

    [Fact]
    public async Task FailedReleaseActionsReplacePriorReceiptAndConnectionLabelReflectsState()
    {
        using var vm = new MainWindowViewModel { Section = 3 };
        Assert.Equal("连接服务", vm.ConnectLabel);
        vm.Connected = true;
        Assert.Equal("重新连接", vm.ConnectLabel);
        vm.ReleaseDetails = "旧回执";
        await vm.ReadReleaseCommand.ExecuteAsync(null);
        Assert.DoesNotContain("旧回执", vm.ReleaseDetails);
        Assert.Contains(vm.Status, vm.ReleaseDetails);
        vm.ReleaseDetails = "旧回执";
        await vm.PublishCommand.ExecuteAsync(null);
        Assert.DoesNotContain("旧回执", vm.ReleaseDetails);
        Assert.Contains(vm.Status, vm.ReleaseDetails);
    }

    [Fact]
    public async Task UnconfirmedWorkspaceBlocksWritesUntilCancelled()
    {
        using var vm = new MainWindowViewModel { Connected = true, Section = 1, WorkId = "错误编号" };
        Assert.True(vm.WorkspacePending);
        Assert.False(vm.CanStage);
        Assert.False(vm.CanCommit);
        Assert.False(vm.CanWriteWorkspace);
        Assert.Equal("工作区待确认", vm.HeaderSnapshot);
        await vm.OpenWorkspaceCommand.ExecuteAsync(null);
        Assert.Contains("有效的工作区 ID", vm.Status);
        foreach (var command in new[] { vm.AddToWorkspaceCommand, vm.StageSelectedCommand, vm.UnstageSelectedCommand,
                     vm.RenameCommand, vm.RefreshBaseCommand, vm.CommitCommand })
        {
            await command.ExecuteAsync(null);
            Assert.Contains("取消切换", vm.Status);
        }
        vm.CancelWorkspaceSwitchCommand.Execute(null);
        Assert.False(vm.WorkspacePending);
        Assert.Empty(vm.WorkId);
        Assert.Empty(vm.Status);
        Assert.Equal("未打开工作区", vm.HeaderSnapshot);
    }
}
