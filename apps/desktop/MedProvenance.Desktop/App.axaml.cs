using Avalonia;
using Avalonia.Controls.ApplicationLifetimes;
using Avalonia.Markup.Xaml;
using MedProvenance.Desktop.ViewModels;
using MedProvenance.Desktop.Views;

namespace MedProvenance.Desktop;

public partial class App : Application
{
    public override void Initialize() => AvaloniaXamlLoader.Load(this);

    public override void OnFrameworkInitializationCompleted()
    {
        if (ApplicationLifetime is IClassicDesktopStyleApplicationLifetime desktop)
        {
            var home = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            var fontSizePath = string.IsNullOrEmpty(home) ? null :
                Path.Combine(home, "MedProvenance", "Preferences", "desktop-font-size.txt");
            desktop.MainWindow = new MainWindow(fontSizePath)
            {
                DataContext = new MainWindowViewModel(),
            };
        }

        base.OnFrameworkInitializationCompleted();
    }
}
