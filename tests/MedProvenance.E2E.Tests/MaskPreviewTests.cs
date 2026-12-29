using System.Buffers.Binary;
using Avalonia.Headless.XUnit;
using FellowOakDicom;
using MedProvenance.Desktop.ViewModels;
using MedProvenance.Imaging;
using Xunit;

namespace MedProvenance.E2E.Tests;

public sealed class MaskPreviewTests : IDisposable
{
    private readonly DirectoryInfo _root = Directory.CreateTempSubdirectory("mvm-preview-");
    private string Source => Path.Combine(_root.FullName, "source.dcm");
    private string Mask => Path.Combine(_root.FullName, "mask.dcm");

    private static DicomDataset Header(string uid, bool mask) => new DicomDataset()
        .Add(DicomTag.SOPClassUID, mask ? DicomUID.SegmentationStorage.UID : DicomUID.CTImageStorage.UID)
        .Add(DicomTag.SOPInstanceUID, uid)
        .Add(DicomTag.PatientID, "SYNTHETIC")
        .Add(DicomTag.Modality, mask ? "SEG" : "CT")
        .Add(DicomTag.FrameOfReferenceUID, "2.25.401")
        .Add(DicomTag.SamplesPerPixel, (ushort)1)
        .Add(DicomTag.PhotometricInterpretation, "MONOCHROME2")
        .Add(DicomTag.Rows, (ushort)3).Add(DicomTag.Columns, (ushort)3)
        .Add(DicomTag.BitsAllocated, mask ? (ushort)1 : (ushort)16)
        .Add(DicomTag.BitsStored, mask ? (ushort)1 : (ushort)16)
        .Add(DicomTag.HighBit, mask ? (ushort)0 : (ushort)15)
        .Add(DicomTag.PixelRepresentation, (ushort)0);

    private static DicomDataset Plane(string sop, int z, string preserved = "YES")
    {
        var source = new DicomDataset()
            .Add(DicomTag.ReferencedSOPClassUID, DicomUID.CTImageStorage.UID)
            .Add(DicomTag.ReferencedSOPInstanceUID, sop)
            .Add(DicomTag.SpatialLocationsPreserved, preserved);
        var derivation = new DicomDataset().Add(new DicomSequence(DicomTag.SourceImageSequence, source));
        var position = new DicomDataset().Add(DicomTag.ImagePositionPatient, "0", "0", z.ToString());
        return new DicomDataset()
            .Add(new DicomSequence(DicomTag.DerivationImageSequence, derivation))
            .Add(new DicomSequence(DicomTag.PlanePositionSequence, position));
    }

    private void WritePair(DicomDataset first, DicomDataset second, string space = "2.25.401")
    {
        var image = Header("2.25.11", false)
            .Add(DicomTag.PixelSpacing, "1", "1")
            .Add(DicomTag.ImagePositionPatient, "0", "0", "0")
            .Add(DicomTag.ImageOrientationPatient, "1", "0", "0", "0", "1", "0")
            .Add(new DicomOtherWord(DicomTag.PixelData, new ushort[9]));
        new DicomFile(image).Save(Source);
        var shared = new DicomDataset()
            .Add(new DicomSequence(DicomTag.PixelMeasuresSequence,
                new DicomDataset().Add(DicomTag.PixelSpacing, "1", "1")))
            .Add(new DicomSequence(DicomTag.PlaneOrientationSequence,
                new DicomDataset().Add(DicomTag.ImageOrientationPatient, "1", "0", "0", "0", "1", "0")));
        // 3×3 两帧连续写入，分别只点亮帧内第 1 和第 5 号像素。帧间不做字节填充。
        var segmentation = Header("2.25.22", true)
            .AddOrUpdate(DicomTag.FrameOfReferenceUID, space)
            .Add(DicomTag.NumberOfFrames, "2")
            .Add(DicomTag.SegmentationType, "BINARY")
            .Add(new DicomSequence(DicomTag.PerFrameFunctionalGroupsSequence, first, second))
            .Add(new DicomSequence(DicomTag.SharedFunctionalGroupsSequence, shared))
            .Add(new DicomOtherByte(DicomTag.PixelData, new byte[] { 2, 64, 0, 0 }));
        new DicomFile(segmentation).Save(Mask);
    }

    [Fact]
    public void ReorderedSourceAndPackedBitsSelectTheSecondFrame()
    {
        WritePair(Plane("2.25.12", 2), Plane("2.25.11", 0));
        var overlay = AlignedMask.Open(Source, Mask, 0);
        Assert.NotNull(overlay);
        Assert.Equal(1, overlay.Frame);
        Assert.Equal(2, overlay.FrameCount);
        Assert.Equal([5], Enumerable.Range(0, 9).Where(i => overlay.Pixels[4 * i + 3] != 0));
        var original = SlicePreview.Open(Source);
        Assert.NotEqual(original.Pixels, original.Overlay(overlay).Pixels);
        Assert.Null(AlignedMask.Open(Source, Mask, 1));
    }

    [Theory]
    [InlineData("missing")]
    [InlineData("duplicate")]
    [InlineData("shift")]
    [InlineData("resampled")]
    [InlineData("space")]
    public void CannotInferAnOverlayFromDimensionsOrSelectionOrder(string fault)
    {
        var first = Plane(fault == "duplicate" ? "2.25.11" : "2.25.12", 0);
        var second = Plane("2.25.11", fault == "shift" ? 1 : 0, fault == "resampled" ? "NO" : "YES");
        if (fault == "missing") second.Remove(DicomTag.DerivationImageSequence);
        WritePair(first, second, fault == "space" ? "2.25.402" : "2.25.401");
        Assert.Null(AlignedMask.Open(Source, Mask, 0));
        Assert.True(SlicePreview.Open(Source).Pixels.Length > 0);
    }

    [AvaloniaTheory]
    [InlineData(0, "已叠加标注")]
    [InlineData(1, "配对待复核")]
    public async Task BindingShowsTheMatchedMaskOrKeepsTheOriginalSlice(int offset, string caption)
    {
        WritePair(Plane("2.25.12", 2), Plane("2.25.11", offset));
        using var vm = new MainWindowViewModel();
        await vm.Scan(_root.FullName);
        var target = Assert.Single(vm.Files, item => item.Role == "image");
        var mask = Assert.Single(vm.Files, item => item.Role == "annotation");
        vm.Current = target;
        vm.Selection.Clear();
        vm.Selection.Add(mask);
        vm.Selection.Add(target);
        vm.BindTargetsCommand.Execute(null);
        await vm.AdjustCommand.ExecuteAsync(null);
        Assert.NotNull(vm.Image);
        Assert.Contains(caption, vm.PreviewCaption);
        await vm.ClearMaskCommand.ExecuteAsync(null);
        Assert.NotNull(vm.Image);
        Assert.DoesNotContain(caption, vm.PreviewCaption);
    }

    private static byte[] Volume(byte unit, float displacement)
    {
        var data = new byte[352 + 18];
        void Float(int start, float value) => BinaryPrimitives.WriteSingleLittleEndian(data.AsSpan(start), value);
        BinaryPrimitives.WriteInt32LittleEndian(data, 348);
        data[40] = 3; data[42] = 3; data[44] = 3; data[46] = 2;
        data[70] = 2; data[72] = 8;
        for (int i = 0; i < 4; i++) Float(76 + 4 * i, 1);
        Float(108, 352); Float(112, 1);
        data[123] = unit;
        data[254] = 1;
        Float(280, 1); Float(300, 1); Float(320, 1); Float(292, displacement);
        "n+1\0"u8.CopyTo(data.AsSpan(344));
        data[352 + 9 + 4] = 1;
        return data;
    }

    [Theory]
    [InlineData(2, 2, 0, true)]
    [InlineData(0, 0, 0, false)]
    [InlineData(2, 1, 0, false)]
    [InlineData(2, 2, 1, false)]
    public void NiftiNeedsKnownUnitsAndTheSameGrid(byte left, byte right, int drift, bool allowed)
    {
        File.WriteAllBytes(Source, Volume(left, 0));
        File.WriteAllBytes(Mask, Volume(right, drift));
        var overlay = AlignedMask.Open(Source, Mask, 1);
        Assert.Equal(allowed, overlay != null);
        if (overlay != null)
        {
            Assert.Equal(1, overlay.Frame);
            Assert.Equal([4], Enumerable.Range(0, 9).Where(i => overlay.Pixels[4 * i + 3] != 0));
        }
    }

    public void Dispose() => _root.Delete(recursive: true);
}
