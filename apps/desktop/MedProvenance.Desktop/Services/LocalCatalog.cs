using System.Collections.Concurrent;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using FellowOakDicom;
using MedProvenance.HashInterop;
using MedProvenance.Imaging;
using MedProvenance.Protocol;

namespace MedProvenance.Desktop.Services;

public sealed record LocalFile(string Path, string RelativePath, long Size, DateTime LastWrite, string Hash, string Role,
    string CaseKey, string? SopUid, string[] References, bool Synthetic)
{
    public string DisplayName => System.IO.Path.GetFileName(RelativePath);
    public string Detail => $"{Role}  ·  {Size / 1024.0:N1} KiB";
    public string ShortHash => Hash[..12];
    public ushort[] SegmentNumbers { get; init; } = [];
}

// 保持同一轮重试的路由不变，避免上传成功但响应丢失后改走批量注册。
public sealed class ImportPlan
{
    public string BatchId { get; } = Guid.NewGuid().ToString("N");
    public Dictionary<string, Guid?> OriginalMatches { get; } = [];
}

public static class LocalCatalog
{
    public static async Task<LocalFile[]> ScanAsync(string root, IHashEngine engine, CancellationToken token)
    {
        var files = new ConcurrentBag<LocalFile>();
        var inputs = Directory.EnumerateFiles(root, "*", new EnumerationOptions
        {
            RecurseSubdirectories = true,
            AttributesToSkip = FileAttributes.ReparsePoint,
            IgnoreInaccessible = false
        }).Where(path => path.EndsWith(".dcm", StringComparison.OrdinalIgnoreCase)
            || path.EndsWith(".nii", StringComparison.OrdinalIgnoreCase)
            || path.EndsWith(".nii.gz", StringComparison.OrdinalIgnoreCase));
        await Parallel.ForEachAsync(inputs, new ParallelOptions { MaxDegreeOfParallelism = 8, CancellationToken = token },
            async (path, ct) =>
            {
                var stamp = File.GetLastWriteTimeUtc(path);
                var (sha, bytes) = await engine.HashFileSha256Async(path, ct);
                if (bytes == 0 || File.GetLastWriteTimeUtc(path) != stamp) throw new InvalidDataException("文件为空或扫描中发生变化。");
                var relative = Path.GetRelativePath(root, path).Replace('\\', '/').Normalize();
                if (path.EndsWith(".dcm", StringComparison.OrdinalIgnoreCase))
                {
                    var ds = (await DicomFile.OpenAsync(path, FileReadOption.SkipLargeTags)).Dataset;
                    var modality = ds.GetSingleValueOrDefault(DicomTag.Modality, "");
                    var role = modality switch { "SEG" => "annotation", "SR" => "metadata", _ => "image" };
                    var subject = ds.GetSingleValueOrDefault(DicomTag.PatientID, "");
                    if (string.IsNullOrWhiteSpace(subject)) throw new InvalidDataException("缺少分组标识，无法自动划分病例。");
                    files.Add(new(path, relative, bytes, stamp, sha, role,
                        ProtocolConstants.Sha256Hex(Encoding.UTF8.GetBytes(subject)),
                        ds.GetSingleValueOrDefault(DicomTag.SOPInstanceUID, ""),
                        role == "annotation" ? References(ds).Distinct().ToArray() : [], subject == "SYNTHETIC")
                    {
                        SegmentNumbers = role == "annotation" ? AlignedMask.SegmentNumbers(ds) : []
                    });
                }
                else
                {
                    var name = Path.GetFileName(path).Split('.')[0].ToLowerInvariant();
                    var annotation = name.EndsWith("_seg") || name.StartsWith("labels-");
                    var subject = name.StartsWith("labels-") || name.StartsWith("volume-") ? name[7..]
                        : name.StartsWith("brats") && name.Contains('_') ? name[..name.LastIndexOf('_')] : relative;
                    files.Add(new(path, relative, bytes, stamp, sha, annotation ? "annotation" : "image",
                        "volume-" + subject, null, [], false));
                }
            });
        return files.OrderBy(f => f.RelativePath, StringComparer.Ordinal).ToArray();
    }

    private static IEnumerable<string> References(DicomDataset data)
    {
        if (data.TryGetString(DicomTag.ReferencedSOPInstanceUID, out var uid)) yield return uid;
        foreach (var nested in data.OfType<DicomSequence>().SelectMany(seq => seq.Items))
            foreach (var referenced in References(nested)) yield return referenced;
    }

    public static async Task<Dictionary<string, ObjectState>> ImportAsync(PortalClient api, Guid dataset,
        IReadOnlyList<LocalFile> files, ImportPlan plan, IProgress<int>? progress, CancellationToken ct,
        IReadOnlyDictionary<string, string[]>? confirmed = null,
        IReadOnlyDictionary<string, ObjectState>? prior = null, IReadOnlyList<LocalFile>? catalog = null)
    {
        var batchId = plan.BatchId;
        var prefix = $"datasets/{dataset}";
        var map = new ConcurrentDictionary<string, ObjectState>();
        var subjects = new Dictionary<string, Guid>();
        foreach (var group in files.GroupBy(f => f.CaseKey))
        {
            var result = await api.PostAsync($"{prefix}/subjects", new
            {
                deidentification_profile = group.First().Synthetic ? "synthetic-test" : "tcia-idc-ps315-v1"
            }, ct, ProtocolConstants.Sha256Hex(Encoding.UTF8.GetBytes(batchId + group.Key)));
            subjects.Add(group.Key, result.GetProperty("id").GetGuid());
        }

        object? Targets(LocalFile file)
        {
            if (file.Role != "annotation") return null;
            var images = (catalog ?? files).Where(f => f.Role == "image" && f.CaseKey == file.CaseKey
                && (map.ContainsKey(f.RelativePath) || prior?.GetValueOrDefault(f.RelativePath)?.Sha256 == f.Hash));
            if (file.References.Length > 0) images = images.Where(f => f.SopUid != null && file.References.Contains(f.SopUid));
            else if (file.SopUid != null)
            {
                if (confirmed == null || !confirmed.TryGetValue(file.RelativePath, out var manual))
                    throw new InvalidOperationException("SEG 缺少直接引用，请先选择目标影像并确认绑定。");
                images = images.Where(f => manual.Contains(f.RelativePath));
            }
            var targets = images.Select(f => map.GetValueOrDefault(f.RelativePath) ?? prior![f.RelativePath]).OrderBy(s => s.ObjectId)
                .Select(s => new AnnotationTarget(s.ObjectId, s.Sha256, s.Entry().SemanticMetadataDigest)).ToArray();
            if (targets.Length == 0 || file.References.Length > 0 && targets.Length != file.References.Length)
                throw new InvalidOperationException("标注的目标影像缺失或不唯一。");
            return new { annotation_targets = targets };
        }

        void Accept(LocalFile file, JsonElement registered)
        {
            var state = registered.GetProperty("state").Deserialize<ObjectState>(CanonicalJson.Options)!;
            if (file.Hash != state.Sha256 || state.RelativePath != file.RelativePath) throw new InvalidDataException("登记内容与扫描不符。");
            map[file.RelativePath] = state;
            progress?.Report(map.Count);
        }

        // 先取得影像的稳定标识，再将标注绑定到已登记影像。未选中项不参与导入。
        foreach (var batch in files.OrderBy(f => f.Role == "annotation").Chunk(1000))
        {
            var checks = await api.PostAsync($"{prefix}/files/preflight",
                new { files = batch.Select(f => new { sha256 = f.Hash, size_bytes = f.Size }) }, ct);
            var available = checks.GetProperty("existing_in_dataset").EnumerateArray().GroupBy(x => x.GetProperty("sha256").GetString()!)
                .ToDictionary(g => g.Key, g => g.First().GetProperty("file_object_id").GetGuid());
            var hits = new Dictionary<string, Guid>();
            foreach (var file in batch)
            {
                plan.OriginalMatches.TryAdd(file.Hash, available.TryGetValue(file.Hash, out var hit) ? hit : null);
                if (plan.OriginalMatches[file.Hash] is { } existingId)
                    hits[file.Hash] = existingId;
            }
            foreach (var group in batch.GroupBy(f => f.Role == "annotation"))
            {
                string Stable(LocalFile f) => ProtocolConstants.Sha256Hex(Encoding.UTF8.GetBytes(
                    $"{batchId}/{f.RelativePath}/{f.Hash}"));
                var existing = group.Where(f => hits.ContainsKey(f.Hash)).ToArray();
                if (existing.Length > 0)
                {
                    var items = existing.Select(f =>
                    {
                        var data = new Dictionary<string, object>
                        {
                            ["subject_id"] = subjects[f.CaseKey],
                            ["object_type"] = f.Role.ToUpperInvariant(),
                            ["stable_key"] = Stable(f),
                            ["relative_path"] = f.RelativePath,
                            ["role"] = f.Role,
                            ["file_object_id"] = hits[f.Hash],
                            ["expected_sha256"] = f.Hash
                        };
                        if (Targets(f) is { } metadata) data["metadata_snapshot"] = metadata;
                        return data;
                    }).ToArray();
                    var result = await api.PostAsync($"{prefix}/objects:batch-register", new { items }, ct,
                        "batch-" + CanonicalJson.Digest(items));
                    foreach (var pair in existing.Zip(result.GetProperty("items").EnumerateArray())) Accept(pair.First, pair.Second);
                }
                await Parallel.ForEachAsync(group.Where(f => !hits.ContainsKey(f.Hash)),
                    new ParallelOptions { MaxDegreeOfParallelism = 8, CancellationToken = ct },
                    async (f, cancel) => Accept(f, await api.UploadAsync(dataset, f, subjects[f.CaseKey], Stable(f), Targets(f), cancel)));
            }
        }
        return new(map);
    }
}
