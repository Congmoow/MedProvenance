using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.Chrome;
using Avalonia.Headless;
using Avalonia.Headless.XUnit;
using Avalonia.Input;
using Avalonia.Threading;
using Avalonia.VisualTree;
using MedProvenance.Desktop.ViewModels;
using MedProvenance.Desktop.Views;
using Xunit;

namespace MedProvenance.E2E.Tests;

public sealed class DesktopDisplayTests
{
    [AvaloniaTheory]
    [InlineData(980, 670)]
    [InlineData(1270, 850)]
    public async Task TextSizesChangeAndPersistWithoutChangingTheSelectedSnapshot(int width, int height)
    {
        var directory = Directory.CreateTempSubdirectory("mvm-display-");
        var path = Path.Combine(directory.FullName, "font-size.txt");
        using var vm = new MainWindowViewModel();
        var window = new MainWindow(path) { DataContext = vm, Width = width, Height = height };
        try
        {
            window.Show();
            await Layout(window);
            Assert.Equal("MedProvenance", window.Title);
            Assert.Equal(window.Title, Avalonia.Application.Current?.Name);
            Assert.NotNull(window.Icon);
            Assert.Single(window.GetVisualDescendants().OfType<TextBlock>(), t => t.Text == "MedProvenance");
            var preferences = window.FindControl<DisplayPreferences>("Preferences")!;
            var picker = preferences.FindControl<ListBox>("TextSizes")!;
            Assert.False(preferences.IsVisible);
            Assert.DoesNotContain(window.GetVisualDescendants().OfType<ListBox>(),
                item => item.IsEffectivelyVisible && item.Name == "TextSizes");
            Assert.Equal(new[] { 12, 14, 16 }, picker.Items.Cast<TextSizeChoice>().Select(x => x.Size));
            Assert.Equal(14, Assert.IsType<TextSizeChoice>(picker.SelectedItem).Size);
            var snapshot = new VersionChoice(Guid.CreateVersion7(), "V2", "合成影像", new string('1', 64),
                new string('2', 64), 1, 1, null, null, true);
            vm.Identity = "Dev Data Steward";
            vm.Connected = true;
            vm.Datasets.Add(new DatasetChoice(Guid.CreateVersion7(), "医学影像多模态合成队列 · 纵向复核样本"));
            vm.Dataset = vm.Datasets[0];
            vm.RefName = "WORK/review-long-label";
            vm.Versions = [snapshot];
            vm.SelectedVersion = snapshot;
            foreach (var size in new[] { 12, 16, 14, 16 })
            {
                await OpenPreferences(window);
                var choice = picker.Items.Cast<TextSizeChoice>().Single(x => x.Size == size);
                Click(picker.ContainerFromItem(choice)!);
                await Layout(window);
                Assert.Equal(choice, picker.SelectedItem);
                Assert.Equal(size, preferences.FindControl<TextBlock>("Preview")!.FontSize);
                SaveFrame(window, $"preferences-{size}-{width}");
                Click(preferences.FindControl<Button>("Done")!);
                await Layout(window);
                Assert.False(preferences.IsVisible);
                Assert.Equal(size, window.FontSize);
                Assert.Equal(size.ToString(), File.ReadAllText(path));
                Assert.Same(snapshot, vm.SelectedVersion);
                var form = window.FindControl<ScrollViewer>("DatasetForm")!;
                Assert.True(form.Extent.Height <= form.Viewport.Height + 1, $"数据集表单需要额外滚动，字号 {size}");
                var title = Assert.Single(window.GetVisualDescendants().OfType<TextBlock>(),
                    t => t.IsEffectivelyVisible && t.Classes.Contains("title"));
                Assert.Equal(size + 12, title.FontSize);
                var strip = window.FindControl<Border>("TitleStrip")!;
                Assert.Equal(Win32Properties.Win32HitTestValue.Caption, Win32Properties.GetNonClientHitTestResult(strip));
                foreach (var name in new[] { "DatasetPicker", "ConnectButton" })
                    Assert.Equal(Win32Properties.Win32HitTestValue.Client,
                        Win32Properties.GetNonClientHitTestResult(window.FindControl<Control>(name)!));
                var contextItems = new[] { "DatasetIcon", "DatasetPicker", "DatasetDivider", "SnapshotContext", "ConnectButton" };
                var end = 0d;
                foreach (var name in contextItems)
                {
                    var control = window.FindControl<Control>(name)!;
                    var pos = control.TranslatePoint(default, window)!.Value;
                    Assert.True(control.Bounds.Width > 0 && pos.X >= end, $"{name} 覆盖了相邻区域");
                    end = pos.X + control.Bounds.Width;
                }
                var captions = window.FindControl<CaptionButtons>("WindowButtons")!;
                Assert.Equal(OperatingSystem.IsWindows(), captions.IsVisible);
                if (captions.IsVisible)
                {
                    var connect = window.FindControl<Button>("ConnectButton")!;
                    var button = connect.TranslatePoint(default, window)!.Value;
                    var edge = captions.TranslatePoint(default, window)!.Value;
                    Assert.True(button.X + connect.Bounds.Width < edge.X);
                }
                if (size == 16 && vm.Section == 0)
                {
                    for (var section = 0; section < 5; section++)
                    {
                        vm.Section = section;
                        await Layout(window);
                        foreach (var button in window.GetVisualDescendants().OfType<Button>()
                                     .Where(b => b.IsEffectivelyVisible))
                        {
                            var pos = button.TranslatePoint(default, window);
                            Assert.True(pos?.X >= 0 && pos.Value.X + button.Bounds.Width <= width + 1,
                                button.Content?.ToString());
                        }
                        if (section == 2)
                        {
                            var ids = window.GetVisualDescendants().OfType<SelectableTextBlock>()
                                .Where(t => t.IsEffectivelyVisible && t.DataContext is SnapshotField { Identifier: true }).ToList();
                            Assert.NotEmpty(ids);
                            Assert.All(ids, id => Assert.True(id.TextLayout.TextLines.Count == 1, id.Text));
                        }
                        SaveFrame(window, $"size-{size}-{width}-{section}");
                    }
                }
                else SaveFrame(window, $"size-{size}-{width}-{vm.Section}");
            }
            window.Close();
            var restored = new MainWindow(path);
            try { Assert.Equal(16, restored.FontSize); }
            finally { restored.Close(); }
            File.WriteAllText(path, "invalid");
            var fallback = new MainWindow(path);
            try { Assert.Equal(14, fallback.FontSize); }
            finally { fallback.Close(); }
        }
        finally
        {
            if (window.IsVisible) window.Close();
            if (File.Exists(path)) File.Delete(path);
            directory.Delete();
        }
    }

    [AvaloniaFact]
    public async Task ProfileMenuSupportsKeyboardResetAndEscapeOffline()
    {
        using var vm = new MainWindowViewModel();
        var window = new MainWindow { DataContext = vm };
        try
        {
            window.Show();
            await Layout(window);
            await OpenPreferences(window);
            var preferences = window.FindControl<DisplayPreferences>("Preferences")!;
            Press(window, PhysicalKey.ArrowLeft);
            await Layout(window);
            Assert.Equal(12, window.FontSize);
            Press(window, PhysicalKey.ArrowRight);
            Assert.Equal(14, window.FontSize);
            Press(window, PhysicalKey.End);
            Assert.Equal(16, window.FontSize);
            Click(preferences.FindControl<Button>("ResetSize")!);
            Assert.Equal(14, window.FontSize);
            Press(window, PhysicalKey.Escape);
            await Layout(window);
            Assert.False(preferences.IsVisible);
            Assert.True(window.FindControl<Button>("ProfileButton")!.IsFocused);
            Assert.Equal(0, vm.Section);
            await OpenPreferences(window);
            Click(preferences.FindControl<Button>("ClosePreferences")!);
            await Layout(window);
            Assert.False(preferences.IsVisible);
            Assert.Equal(14, window.FontSize);
        }
        finally { window.Close(); }
    }

    private static async Task OpenPreferences(MainWindow window)
    {
        var profile = window.FindControl<Button>("ProfileButton")!;
        var menu = Assert.IsType<Flyout>(profile.Flyout);
        Click(profile);
        await Layout(window);
        Assert.True(menu.IsOpen);
        var item = Assert.IsType<Button>(menu.Content);
        var address = window.FindControl<StackPanel>("ServerPanel")!;
        Assert.Contains("menuOpen", address.Classes);
        var form = window.FindControl<ScrollViewer>("DatasetForm")!;
        Assert.True(form.Extent.Height <= form.Viewport.Height + 1,
            $"菜单展开后表单需要 {form.Extent.Height}，实际显示 {form.Viewport.Height}");
        Click(item);
        await Layout(window);
        Assert.False(menu.IsOpen);
        Assert.True(window.FindControl<DisplayPreferences>("Preferences")!.IsVisible);
    }

    private static void Press(Window window, PhysicalKey key)
    {
        window.KeyPressQwerty(key, RawInputModifiers.None);
        window.KeyReleaseQwerty(key, RawInputModifiers.None);
    }

    private static void Click(Control item)
    {
        var root = TopLevel.GetTopLevel(item)!;
        var point = item.TranslatePoint(new Point(item.Bounds.Width / 2, item.Bounds.Height / 2), root)!.Value;
        root.MouseDown(point, MouseButton.Left);
        root.MouseUp(point, MouseButton.Left);
    }

    private static async Task Layout(Window window)
    {
        await Dispatcher.UIThread.InvokeAsync(window.UpdateLayout, DispatcherPriority.Background);
        AvaloniaHeadlessPlatform.ForceRenderTimerTick(3);
    }

    private static void SaveFrame(Window window, string name)
    {
        if (Environment.GetEnvironmentVariable("MVM_UI_TEST_OUTPUT") is not { } output) return;
        using var frame = window.CaptureRenderedFrame();
        Assert.NotNull(frame);
        frame.Save(Path.Combine(output, name + ".png"));
    }
}
