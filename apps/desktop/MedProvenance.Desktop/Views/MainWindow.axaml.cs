using Avalonia.Controls;
using Avalonia.Interactivity;
using Avalonia.Platform.Storage;
using MedProvenance.Desktop.ViewModels;

namespace MedProvenance.Desktop.Views;

public partial class MainWindow : Window
{
    public MainWindow() : this(null) { }

    public MainWindow(string? fontSizePath)
    {
        InitializeComponent();
        // 小窗口中给数据集表单和账号菜单预留空间，不在展开菜单时挪动导航。
        SizeChanged += (_, e) => NavigationRail.Classes.Set("compact", e.NewSize.Height < 720);
        WindowButtons.IsVisible = OperatingSystem.IsWindows();
        if (WindowButtons.IsVisible) WindowButtons.Attach(this);
        Preferences.Initialize(fontSizePath, ApplyTextSize);
        Preferences.Dismissed += () => ProfileButton.Focus();
        Closed += (_, _) =>
        {
            WindowButtons.Detach();
            (DataContext as MainWindowViewModel)?.Dispose();
        };
    }

    private void OpenPreferences(object? sender, RoutedEventArgs e)
    {
        ProfileButton.Flyout?.Hide();
        Preferences.Open();
    }

    private void ApplyTextSize(TextSizeChoice choice)
    {
        // 只调整文字层级，影像缩放、窗宽窗位和原生标题栏保持独立。
        var size = choice.Size;
        SizeSummary.Text = choice.ToString();
        FontSize = size;
        Resources["ControlTextSize"] = Math.Max(12d, size - 1);
        Resources["CaptionTextSize"] = Math.Max(11d, size - 2);
        Resources["NavTextSize"] = size + 1d;
        Resources["HeadingTextSize"] = size + 2d;
        Resources["TitleTextSize"] = size + 12d;
    }

    private async void CopyField(object? sender, RoutedEventArgs e)
    {
        if (sender is not Button { DataContext: SnapshotField field } || DataContext is not MainWindowViewModel vm) return;
        try
        {
            if (Clipboard == null) throw new InvalidOperationException();
            await Clipboard.SetTextAsync(field.Value);
            vm.Status = $"已复制完整{field.Label}。";
        }
        catch (Exception) { vm.Status = "无法访问剪贴板，请悬停查看完整内容。"; }
    }

    private async void ChooseFolder(object? sender, RoutedEventArgs e)
    {
        if (DataContext is not MainWindowViewModel vm) return;
        var folders = await StorageProvider.OpenFolderPickerAsync(new FolderPickerOpenOptions
        {
            Title = "选择脱敏 DICOM 或 NIfTI 影像目录",
            AllowMultiple = false
        });
        if (folders.FirstOrDefault()?.TryGetLocalPath() is { } path) await vm.Scan(path);
    }
}
