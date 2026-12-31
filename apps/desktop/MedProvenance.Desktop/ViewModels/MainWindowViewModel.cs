using System.Collections.ObjectModel;
using System.Runtime.InteropServices;
using Avalonia;
using Avalonia.Media.Imaging;
using Avalonia.Platform;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using MedProvenance.Desktop.Services;
using MedProvenance.HashInterop;
using MedProvenance.Imaging;
using MedProvenance.Protocol;

namespace MedProvenance.Desktop.ViewModels;

public sealed record DatasetChoice(Guid Id, string Name)
{
    public override string ToString() => Name;
}

public sealed partial class MainWindowViewModel : ObservableObject, IDisposable
{
    private PortalClient? _client;
    private CancellationTokenSource? _job;
    private readonly Dictionary<string, string[]> _bindings = [];
    private ImportPlan _batch = new();
    private int _previewVersion;
    [ObservableProperty, NotifyPropertyChangedFor(nameof(HasMask))] private LocalFile? _mask;
    public bool HasMask => Mask != null;
    [ObservableProperty] private bool _dicomMaskActive;
    [ObservableProperty] private bool _allowReindex;
    [ObservableProperty] private IReadOnlyList<string> _segmentOptions = [];
    [ObservableProperty] private int _segmentIndex;

    private void ResetOverlay()
    {
        Mask = null;
        DicomMaskActive = false;
        AllowReindex = false;
        SegmentIndex = 0;
        SegmentOptions = [];
    }

    partial void OnSegmentIndexChanged(int value)
    {
        if (HasMask) _ = PreviewAsync(Frame - 1);
    }

    partial void OnAllowReindexChanged(bool value)
    {
        if (HasMask) _ = PreviewAsync(Frame - 1);
    }
    [ObservableProperty] private string _apiAddress = Environment.GetEnvironmentVariable("MVM_API_URL") ?? "http://127.0.0.1:8000/api/v1/";
    [ObservableProperty] private string _name = "";
    [ObservableProperty] private string _identity = "未连接";
    [ObservableProperty] private string _status = "可先在本地选择影像目录。导入前请连接服务。";
    [ObservableProperty] private string _summary = "未选择目录";
    [ObservableProperty, NotifyPropertyChangedFor(nameof(FolderName))] private string _folder = "";
    public string FolderName => Folder.Length == 0 ? "本地文件" : new DirectoryInfo(Folder).Name;
    [ObservableProperty] private string _previewTitle = "本地快检";
    [ObservableProperty] private string _previewCaption = "选中左侧影像可查看切片";
    [ObservableProperty, NotifyPropertyChangedFor(nameof(ShowOutline))] private string _outline = "";
    public bool ShowOutline => Outline.Length != 0;
    [ObservableProperty] private bool _available = true;
    [ObservableProperty, NotifyPropertyChangedFor(nameof(ConnectLabel)), NotifyPropertyChangedFor(nameof(CanWriteWorkspace)),
        NotifyPropertyChangedFor(nameof(CanImport)), NotifyPropertyChangedFor(nameof(CanImportSelection))]
    private bool _connected;
    public string ConnectLabel => Connected ? "重新连接" : "连接服务";
    [ObservableProperty] private DatasetChoice? _dataset;
    [ObservableProperty] private LocalFile? _current;
    [ObservableProperty, NotifyPropertyChangedFor(nameof(Empty)), NotifyPropertyChangedFor(nameof(CanImport)),
        NotifyPropertyChangedFor(nameof(CanImportSelection))]
    private IReadOnlyList<LocalFile> _files = [];
    public bool Empty => Files.Count == 0;
    public bool CanImport => Connected && Dataset != null && !Empty;
    public bool CanImportSelection => CanImport && Selection.Count > 0;
    [ObservableProperty] private Bitmap? _image;
    [ObservableProperty, NotifyPropertyChangedFor(nameof(CanPrevious)), NotifyPropertyChangedFor(nameof(CanNext))]
    private int _frame = 1;
    [ObservableProperty, NotifyPropertyChangedFor(nameof(CanNext))] private int _frameCount = 1;
    public bool CanPrevious => Frame > 1;
    public bool CanNext => Frame < FrameCount;
    [ObservableProperty] private string _windowWidth = "";
    [ObservableProperty] private string _windowCenter = "";
    [ObservableProperty] private string _imported = "尚未登记影像";
    public ObservableCollection<DatasetChoice> Datasets { get; } = [];
    public ObservableCollection<LocalFile> Selection { get; } = [];
    public MainWindowViewModel()
    {
        Selection.CollectionChanged += (_, _) => OnPropertyChanged(nameof(CanImportSelection));
    }
    public Dictionary<string, ObjectState> Registered { get; } = [];
    private PortalClient Api => _client ?? throw new InvalidOperationException("请先连接服务。");
    private Guid DatasetId => Dataset?.Id ?? throw new InvalidOperationException("请选择数据集。");

    partial void OnDatasetChanged(DatasetChoice? value)
    {
        OnPropertyChanged(nameof(CanImport));
        OnPropertyChanged(nameof(CanImportSelection));
        ClearIdleStatus();
        Registered.Clear();
        Imported = "尚未登记影像";
        _batch = new();
        ResetWorkspace();
    }

    partial void ResetWorkspace();

    private void ClearIdleStatus()
    {
        if (Available) Status = "";
    }

    private async Task Run(Func<CancellationToken, Task> action, Action<string>? onFailure = null)
    {
        if (!Available) return;
        Available = false;
        Status = "";
        using var job = new CancellationTokenSource();
        _job = job;
        void Fail(string message)
        {
            Status = message;
            onFailure?.Invoke(message);
        }
        try { await action(job.Token); }
        catch (OperationCanceledException) { Fail("操作已取消。已登记的内容保留。"); }
        catch (HttpRequestException) { Fail("未能连接服务，请检查 API 地址与依赖状态。"); }
        catch (Exception ex) when (ex is InvalidOperationException or InvalidDataException or ProtocolException)
        { Fail(ex.Message); }
        catch (Exception) { Fail("处理失败。请检查文件、目录访问权限和服务状态。"); }
        finally { _job = null; Available = true; }
    }

    [RelayCommand]
    private void Cancel() => _job?.Cancel();

    [RelayCommand]
    private Task Connect() => Run(async ct =>
    {
        Connected = false;
        Dataset = null;
        Datasets.Clear();
        _client?.Dispose();
        Identity = "未连接";
        _client = new PortalClient(ApiAddress);
        var profile = await Api.ConnectAsync("steward-1", ct);
        Identity = profile.GetProperty("display_name").GetString()!;
        foreach (var row in await Api.ListAsync("datasets", ct))
            if (row.GetProperty("status").GetString() == "ACTIVE")
                Datasets.Add(new(row.GetProperty("id").GetGuid(), row.GetProperty("name").GetString()!));
        Dataset = Datasets.FirstOrDefault();
        Connected = true;
        Status = Dataset == null ? "已连接。创建一个数据集开始导入。" : "已载入可用数据集。";
    });

    [RelayCommand]
    private Task CreateDataset() => Run(async ct =>
    {
        if (string.IsNullOrWhiteSpace(Name)) throw new InvalidOperationException("请填写数据集名称。");
        var data = await Api.PostAsync("datasets", new { name = Name.Trim(), data_type = "MIXED" }, ct);
        DatasetChoice choice = new(data.GetProperty("id").GetGuid(), data.GetProperty("name").GetString()!);
        Datasets.Insert(0, choice);
        Dataset = choice;
        Name = "";
        Status = "数据集已创建，当前分支 main。";
    });

    public Task Scan(string folder) => Run(async ct =>
    {
        Status = "正在计算文件摘要并读取影像目录…";
        var files = await Task.Run(() => LocalCatalog.ScanAsync(folder, HashEngines.Configured(), ct), ct);
        if (folder != Folder)
        {
            Registered.Clear();
            Imported = "尚未登记影像";
            _batch = new();
            ResetWorkspace();
        }
        Selection.Clear();
        _bindings.Clear();
        ResetOverlay();
        Folder = folder;
        Files = files;
        Current = files.FirstOrDefault();
        var bytes = files.Sum(f => f.Size);
        var size = bytes < 1048576 ? $"{bytes / 1024d:N1} KiB" : $"{bytes / 1048576d:N1} MiB";
        Summary = $"{files.Length:N0} 份文件   ·   {files.Select(f => f.CaseKey).Distinct().Count():N0} 个病例   ·   {size}";
        Status = files.Length == 0 ? "目录中没有可读的 DICOM 或 NIfTI。" : "本地扫描完成。按住 Ctrl 或 Shift 可多选。";
    });

    [RelayCommand]
    private Task ImportSelected() => Import(Selection.ToArray());

    [RelayCommand]
    private Task ImportAll() => Import(Files);

    private Task Import(IReadOnlyList<LocalFile> files) => Run(async ct =>
    {
        if (files.Count == 0) throw new InvalidOperationException("请先选择文件。");
        var pending = files.Where(f => !Registered.TryGetValue(f.RelativePath, out var s) || s.Sha256 != f.Hash).ToArray();
        if (pending.Length == 0) throw new InvalidOperationException("所选文件已经登记。");
        var progress = new Progress<int>(n => Status = $"正在登记 {n:N0} / {pending.Length:N0}");
        var api = Api;
        var dataset = DatasetId;
        var results = await Task.Run(() => LocalCatalog.ImportAsync(api, dataset, pending, _batch, progress, ct, _bindings, Registered, Files), ct);
        foreach (var result in results) Registered[result.Key] = result.Value;
        Imported = $"已登记 {Registered.Count:N0} 份";
        Status = "登记完成。可在工作区中选择本次提交的变化。";
        RegistrationChanged();
    });

    partial void RegistrationChanged();

    [RelayCommand]
    private void BindTargets()
    {
        var masks = Selection.Where(x => x.Role == "annotation").ToArray();
        var frames = Selection.Where(x => x.Role == "image").ToArray();
        if (masks.Length != 1 || frames.Length == 0 || frames.Any(x => x.CaseKey != masks[0].CaseKey))
        {
            Status = "请同时选中一份标注与同病例的目标影像。";
            return;
        }
        _bindings[masks[0].RelativePath] = frames.Select(x => x.RelativePath).ToArray();
        ResetOverlay();
        if (masks[0].SopUid != null)
        {
            SegmentOptions = ["仅唯一匹配", .. masks[0].SegmentNumbers.Select(n => $"分割段 {n}")];
            SegmentIndex = 0;
            DicomMaskActive = true;
        }
        Mask = masks[0];
        Status = $"已绑定 {frames.Length} 份目标影像。仅在切片对应关系与空间信息明确时叠加。";
        _ = PreviewAsync(Frame - 1);
    }

    partial void OnCurrentChanged(LocalFile? value)
    {
        FrameCount = Frame = 1;
        _ = PreviewAsync(null);
    }

    [RelayCommand]
    private Task Previous() => PreviewAsync(Math.Max(0, Frame - 2));
    [RelayCommand]
    private Task Next() => PreviewAsync(Math.Min(FrameCount - 1, Frame));
    [RelayCommand]
    private Task Adjust() => PreviewAsync(Frame - 1);
    [RelayCommand]
    private Task ClearMask()
    {
        ResetOverlay();
        return PreviewAsync(Frame - 1);
    }

    private async Task PreviewAsync(int? frame)
    {
        var item = Current;
        var version = ++_previewVersion;
        var old = Image;
        Image = null;
        old?.Dispose();
        Outline = "";
        PreviewTitle = item?.DisplayName ?? "本地快检";
        PreviewCaption = item == null ? "选中左侧影像可查看切片" : "正在读取切片…";
        if (item == null) return;
        double? center = double.TryParse(WindowCenter, out var c) ? c : null;
        double? width = double.TryParse(WindowWidth, out var w) && w > 0 ? w : null;
        var mask = Mask;
        var allowReindex = DicomMaskActive && AllowReindex;
        ushort? segment = mask != null && SegmentIndex > 0 && SegmentIndex <= mask.SegmentNumbers.Length
            ? mask.SegmentNumbers[SegmentIndex - 1] : null;
        try
        {
            var slice = await Task.Run(() => SlicePreview.Open(item.Path, frame, center, width));
            var pairing = "";
            if (mask != null && item.Role == "image" && mask.CaseKey == item.CaseKey &&
                _bindings.TryGetValue(mask.RelativePath, out var targets) && targets.Contains(item.RelativePath))
            {
                // 确认绑定只确定目标集合，文件选择顺序不能确定 SEG 帧与源切片的对应关系。
                pairing = "   ·   配对待复核，未叠加";
                try
                {
                    if (File.GetLastWriteTimeUtc(item.Path) == item.LastWrite &&
                        File.GetLastWriteTimeUtc(mask.Path) == mask.LastWrite)
                    {
                        var layer = await Task.Run(() => AlignedMask.Open(
                            item.Path, mask.Path, slice.Frame, segment, allowReindex));
                        if (layer != null)
                        {
                            slice = slice.Overlay(layer);
                            pairing = "   ·   已叠加标注" + (segment.HasValue ? $" · 段 {segment}" : "")
                                + (layer.Reindexed ? " · 已按物理坐标重排" : "");
                        }
                    }
                }
                catch (Exception ex) when (ex is IOException or InvalidDataException or UnauthorizedAccessException
                    or FormatException or ArgumentException or FellowOakDicom.DicomException)
                {
                    pairing = "   ·   无法核对标注，已保留原图";
                }
            }
            if (version != _previewVersion) return;
            Frame = slice.Frame + 1;
            FrameCount = slice.FrameCount;
            if (slice.Outline != null)
            {
                Outline = slice.Outline;
                PreviewCaption = "SR · 结构化报告";
                return;
            }
            var bitmap = new WriteableBitmap(new PixelSize(slice.Width, slice.Height), new Vector(96, 96),
                PixelFormat.Rgba8888, AlphaFormat.Unpremul);
            using (var fb = bitmap.Lock())
                for (int y = 0; y < slice.Height; y++)
                    Marshal.Copy(slice.Pixels, y * slice.Width * 4, fb.Address + y * fb.RowBytes, slice.Width * 4);
            Image = bitmap;
            PreviewCaption = $"{slice.Kind}   ·   {slice.Width} × {slice.Height}   ·   {Frame} / {FrameCount}{pairing}";
        }
        catch (Exception)
        {
            if (version == _previewVersion) PreviewCaption = "无法预览，请检查文件与切片配对。";
        }
    }

    public void Dispose()
    {
        ++_previewVersion;
        _job?.Cancel();
        Image?.Dispose();
        _client?.Dispose();
    }
}
