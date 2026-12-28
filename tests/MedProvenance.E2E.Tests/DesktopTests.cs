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
    private static byte[] Volume()
    {
        var bytes = new byte[352+8*8*2];
        void Short(int pos,short n) => BinaryPrimitives.WriteInt16LittleEndian(bytes.AsSpan(pos),n);
        void Float(int pos,float n) => BinaryPrimitives.WriteSingleLittleEndian(bytes.AsSpan(pos),n);
        BinaryPrimitives.WriteInt32LittleEndian(bytes,348);
        Short(40,3); Short(42,8); Short(44,8); Short(46,2);
        Short(70,2); Short(72,8);
        for(int i=0;i<=3;i++) Float(76+i*4,1);
        Float(108,352);
        Float(112,2); Float(116,-10);
        "n+1\0"u8.CopyTo(bytes.AsSpan(344));
        for(int i=0;i<128;i++) bytes[352+i]=(byte)(i%64);
        return bytes;
    }

    [Fact]
    public async Task RejectsZeroLengthAndIgnoresIncompleteDownloads()
    {
        var temp=Directory.CreateTempSubdirectory("mvm-scan-");
        try
        {
            foreach (var name in new[] {"bad.dcm123","bad.part","bad.dcm.tmp","bad.crdownload","bad.zip"})
                File.WriteAllBytes(Path.Combine(temp.FullName,name),[]);
            var engine=new ManagedStreamingHashEngine();
            Assert.Empty(await LocalCatalog.ScanAsync(temp.FullName,engine,default));
            File.WriteAllBytes(Path.Combine(temp.FullName,"empty.dcm"),[]);
            await Assert.ThrowsAsync<InvalidDataException>(() => LocalCatalog.ScanAsync(temp.FullName,engine,default));
        }
        finally { temp.Delete(true); }
    }

    [AvaloniaTheory]
    [InlineData(980,670)]
    [InlineData(1270,850)]
    public async Task DesktopScansAndNavigatesLocalSlices(int width, int height)
    {
        var temp=Directory.CreateTempSubdirectory("mvm-preview-");
        var vm=new MainWindowViewModel();
        var window=new MainWindow { DataContext=vm, Width=width, Height=height };
        try
        {
            window.Show();
            var folder=Directory.CreateDirectory(Path.Combine(temp.FullName,new string('x',120),new string('y',110)));
            await File.WriteAllBytesAsync(Path.Combine(folder.FullName,"本地样本.nii"),Volume());
            await vm.Scan(temp.FullName);
            Assert.Single(vm.Files);
            Assert.NotNull(vm.Current);
            await vm.PreviousCommand.ExecuteAsync(null);
            Assert.NotNull(vm.Image);
            Assert.Equal(1,vm.Frame);
            Assert.Equal(2,vm.FrameCount);
            await vm.NextCommand.ExecuteAsync(null);
            Assert.Equal(2,vm.Frame);
            await Avalonia.Threading.Dispatcher.UIThread.InvokeAsync(() => window.UpdateLayout(),
                Avalonia.Threading.DispatcherPriority.Background);
            using var capture=window.CaptureRenderedFrame();
            Assert.NotNull(capture);
            Assert.True(capture.PixelSize.Width>=width);
            foreach(var button in window.GetVisualDescendants().OfType<Button>().Where(b=>b.IsEffectivelyVisible))
            {
                var pos=button.TranslatePoint(default,window);
                Assert.True(pos?.X>=0 && pos.Value.X+button.Bounds.Width<=width+1,button.Content?.ToString());
            }
            if (Environment.GetEnvironmentVariable("MVM_UI_TEST_OUTPUT") is { } path)
                capture.Save(Path.Combine(path,$"desktop-{width}.png"));
        }
        finally
        {
            window.Close();
            temp.Delete(true);
        }
    }
}
