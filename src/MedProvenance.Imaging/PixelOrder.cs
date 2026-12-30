using FellowOakDicom;

namespace MedProvenance.Imaging;

// 映射方向为原图 (x,y) 到 SEG (列,行)。仅允许整数索引的一一置换，绝不插值。
internal readonly record struct PixelOrder(bool Swap, bool ReverseX, bool ReverseY)
{
    private int Column(int x, int y, int width) => ReverseX ? width - 1 - (Swap ? y : x) : Swap ? y : x;
    private int Row(int x, int y, int height) => ReverseY ? height - 1 - (Swap ? x : y) : Swap ? x : y;

    internal SlicePreview Align(SlicePreview mask)
    {
        if (this == default) return mask;
        int width = Swap ? mask.Height : mask.Width, height = Swap ? mask.Width : mask.Height;
        var pixels = new byte[mask.Pixels.Length];
        for (var y = 0; y < height; y++)
        for (var x = 0; x < width; x++)
        {
            var src = Row(x, y, mask.Height) * mask.Width + Column(x, y, mask.Width);
            Buffer.BlockCopy(mask.Pixels, checked(src * 4), pixels, checked((y * width + x) * 4), 4);
        }
        return mask with { Width = width, Height = height, Pixels = pixels, Reindexed = true };
    }

    private sealed record Grid(int Width, int Height, double[] Origin, double[] Axes, double[] Step)
    {
        internal double Point(int x, int y, int k) =>
            Origin[k] + x * Step[1] * Axes[k] + y * Step[0] * Axes[k + 3];

        private static Grid? Load(DicomDataset ds, DicomDataset? group, DicomDataset? shared)
        {
            double[] Values(DicomTag sequence, DicomTag field)
            {
                var local = group?.Contains(sequence) == true;
                var common = shared?.Contains(sequence) == true;
                if (local && common) return [];
                var raw = local ? group : common ? shared : ds;
                if (local || common)
                {
                    if (!raw!.TryGetSequence(sequence, out var seq) || seq.Items.Count != 1) return [];
                    raw = seq.Items[0];
                }
                return raw!.TryGetValues<double>(field, out var values) ? values : [];
            }

            var step = Values(DicomTag.PixelMeasuresSequence, DicomTag.PixelSpacing);
            var origin = Values(DicomTag.PlanePositionSequence, DicomTag.ImagePositionPatient);
            var axes = Values(DicomTag.PlaneOrientationSequence, DicomTag.ImageOrientationPatient);
            if (!ds.TryGetSingleValue<ushort>(DicomTag.Rows, out var h) || h == 0 ||
                !ds.TryGetSingleValue<ushort>(DicomTag.Columns, out var w) || w == 0 ||
                step.Length != 2 || origin.Length != 3 || axes.Length != 6 ||
                !step.All(n => n > 0 && double.IsFinite(n)) ||
                !origin.All(double.IsFinite) || !axes.All(double.IsFinite)) return null;
            double Dot(int i, int j) => axes[i]*axes[j] + axes[i+1]*axes[j+1] + axes[i+2]*axes[j+2];
            if (Math.Abs(Dot(0, 0)-1) >= 1e-4 || Math.Abs(Dot(3, 3)-1) >= 1e-4 ||
                Math.Abs(Dot(0, 3)) >= 1e-4) return null;
            return new Grid(w, h, origin, axes, step);
        }

        internal static Grid? Read(DicomDataset ds, DicomDataset? plane)
        {
            if (!ds.Contains(DicomTag.SharedFunctionalGroupsSequence)) return Load(ds, plane, null);
            return ds.TryGetSequence(DicomTag.SharedFunctionalGroupsSequence, out var seq) && seq.Items.Count == 1
                ? Load(ds, plane, seq.Items[0]) : null;
        }
    }

    private bool Matches(Grid source, Grid mask)
    {
        if (mask.Width != (Swap ? source.Height : source.Width) ||
            mask.Height != (Swap ? source.Width : source.Height)) return false;

        // 对应方向和间距必须一致。即使只有一行或一列，也不能仅凭角点推断走向。
        for (var axis = 0; axis < 2; axis++)
        {
            int targetAxis = Swap ? 1 - axis : axis;
            int sign = (targetAxis == 0 ? ReverseX : ReverseY) ? -1 : 1;
            if (Math.Abs(source.Step[1-axis] - mask.Step[1-targetAxis]) > 1e-5) return false;
            for (var k = 0; k < 3; k++)
                if (Math.Abs(source.Axes[3*axis+k] - sign * mask.Axes[3*targetAxis+k]) > 1e-5)
                    return false;
        }
        // 仿射网格的四角同时限制原点漂移和累积误差，单位为毫米。
        var tolerance = Math.Min(1e-4, Math.Min(source.Step.Min(), mask.Step.Min()) * 1e-3);
        foreach (var y in new[] { 0, source.Height-1 })
        foreach (var x in new[] { 0, source.Width-1 })
        {
            int u = Column(x,y,mask.Width), v = Row(x,y,mask.Height);
            double squared = 0;
            for (var k = 0; k < 3; k++)
            {
                double delta = source.Point(x,y,k) - mask.Point(u,v,k);
                squared += delta * delta;
            }
            if (!double.IsFinite(squared) || squared > tolerance*tolerance) return false;
        }
        return true;
    }

    internal static PixelOrder? Match(DicomDataset source, DicomDataset? frame,
        DicomDataset mask, DicomDataset label, bool allowReindex)
    {
        var a = Grid.Read(source, frame);
        var b = Grid.Read(mask, label);
        if (a == null || b == null) return null;
        if (!allowReindex && a.Origin.Zip(b.Origin).Any(p => Math.Abs(p.First-p.Second) > 1e-5))
            return null;
        PixelOrder? match = null;
        for (var bits = 0; bits < (allowReindex ? 8 : 1); bits++)
        {
            var order = new PixelOrder((bits & 1) != 0, (bits & 2) != 0, (bits & 4) != 0);
            if (!order.Matches(a, b)) continue;
            if (match.HasValue) return null;
            match = order;
        }
        return match;
    }
}
