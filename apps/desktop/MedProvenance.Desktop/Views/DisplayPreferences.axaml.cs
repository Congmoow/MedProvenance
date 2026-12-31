using Avalonia.Controls;
using Avalonia.Input;
using Avalonia.Interactivity;
using Avalonia.Threading;

namespace MedProvenance.Desktop.Views;

public sealed record TextSizeChoice(int Size, string Label)
{
    public string UnitLabel => $"{Size} px";
    public override string ToString() => $"{Label} {UnitLabel}";
}

public partial class DisplayPreferences : UserControl
{
    private static readonly TextSizeChoice[] Choices = [new(12, "小号"), new(14, "标准"), new(16, "大号")];
    private static readonly TextSizeChoice DefaultSize = Choices[1];
    private string? _fontSizePath;

    public DisplayPreferences()
    {
        InitializeComponent();
        TextSizes.ItemsSource = Choices;
        TextSizes.AddHandler(KeyDownEvent, NavigateSizes, RoutingStrategies.Tunnel);
    }

    public event Action? Dismissed;

    internal void Initialize(string? fontSizePath, Action<TextSizeChoice> apply)
    {
        _fontSizePath = fontSizePath;
        var initial = ReadSize(fontSizePath);
        TextSizes.SelectedItem = initial;
        apply(initial);
        TextSizes.SelectionChanged += (_, _) =>
        {
            if (TextSizes.SelectedItem is not TextSizeChoice choice) return;
            apply(choice);
            SaveStatus.Text = SaveSize(choice.Size) ? "字号已保存到本机。" : "无法保存字号，本次打开期间仍然生效。";
        };
    }

    private static TextSizeChoice ReadSize(string? path)
    {
        try
        {
            if (path != null && File.Exists(path) && int.TryParse(File.ReadAllText(path), out var size))
                return Choices.FirstOrDefault(c => c.Size == size) ?? DefaultSize;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            // 偏好文件不可读时仍允许离线启动。
        }
        return DefaultSize;
    }

    private bool SaveSize(int size)
    {
        if (_fontSizePath == null) return false;
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(_fontSizePath)!);
            File.WriteAllText(_fontSizePath, size.ToString(System.Globalization.CultureInfo.InvariantCulture));
            return true;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            return false;
        }
    }

    private void NavigateSizes(object? sender, KeyEventArgs e)
    {
        if (e.Key is not (Key.Left or Key.Right or Key.Home or Key.End)) return;
        var last = Choices.Length - 1;
        var index = e.Key switch
        {
            Key.Home => 0,
            Key.End => last,
            Key.Left => Math.Max(0, TextSizes.SelectedIndex - 1),
            _ => Math.Min(last, TextSizes.SelectedIndex + 1)
        };
        TextSizes.SelectedIndex = index;
        TextSizes.ContainerFromIndex(index)?.Focus(NavigationMethod.Directional);
        e.Handled = true;
    }

    internal void Open()
    {
        SaveStatus.Text = "选择后立即生效，自动保存到本机。";
        IsVisible = true;
        // 菜单收起完成后，将键盘焦点交给当前字号。
        Dispatcher.UIThread.Post(() =>
        {
            if (IsVisible) (TextSizes.ContainerFromIndex(TextSizes.SelectedIndex) ?? TextSizes).Focus();
        }, DispatcherPriority.Loaded);
    }

    private void RestoreDefault(object? sender, RoutedEventArgs e) => TextSizes.SelectedItem = DefaultSize;

    private void DismissBackdrop(object? sender, PointerPressedEventArgs e)
    {
        if (e.GetCurrentPoint(this).Properties.IsLeftButtonPressed)
        {
            e.Handled = true;
            Close();
        }
    }

    private void Dismiss(object? sender, RoutedEventArgs e) => Close();

    private void Close()
    {
        IsVisible = false;
        Dismissed?.Invoke();
    }

    protected override void OnKeyDown(KeyEventArgs e)
    {
        if (e.Key == Key.Escape)
        {
            e.Handled = true;
            Close();
        }
        else base.OnKeyDown(e);
    }
}
