using Avalonia;
using MedProvenance.Desktop.Views;
using MedProvenance.HashInterop;

namespace MedProvenance.Desktop;

internal static class Program
{
    [STAThread]
    public static int Main(string[] args)
    {
        if (args is ["--check-install"])
        {
            // 离线验证已解包的程序、原生库和 XAML，不打开交互窗口或连接业务服务。
            try
            {
                var library = Path.Combine(AppContext.BaseDirectory, "mvm_hash_engine.dll");
                var native = HashEngines.Create("native", library);
                var managed = new ManagedStreamingHashEngine();
                if (native.Sha256("MedProvenance"u8) != managed.Sha256("MedProvenance"u8)) return 2;
                BuildAvaloniaApp().SetupWithoutStarting();
                var window = new MainWindow();
                window.Close();
                return 0;
            }
            catch (Exception)
            {
                // WinExe 仅用退出码报告安装检查失败，不把环境或本地路径写入日志。
                return 3;
            }
        }
        return BuildAvaloniaApp().StartWithClassicDesktopLifetime(args);
    }

    public static AppBuilder BuildAvaloniaApp() =>
        AppBuilder.Configure<App>()
            .UsePlatformDetect()
            .WithInterFont()
            .LogToTrace();
}
