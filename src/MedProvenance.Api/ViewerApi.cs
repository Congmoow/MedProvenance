using System.Text.Json;
using FellowOakDicom;
using MedProvenance.Application;
using MedProvenance.Infrastructure;
using MedProvenance.Imaging;
using MedProvenance.Protocol;

namespace MedProvenance.Api;

internal sealed class Viewer(PlatformSession db, History history, ContentStore store, Downloads links,
    OrthancProjection projection, ImportPolicy policy, IConfiguration settings)
{
    private sealed record Source(Guid FileObjectId, string CaseId, string Role, string Format, string Metadata);

    public async Task<object> ResolveAsync(Guid dataset, Guid commit, Guid objectId)
    {
        await history.ReadAsync(dataset, commit);
        var item = await db.OneAsync<Source>("""
            SELECT file_object_id,case_id,role,format,metadata_snapshot::text AS metadata FROM commit_items
            WHERE commit_id=@commit AND object_id=@objectId
            """, new { commit, objectId }) ?? throw Errors.Hidden();
        var file = await store.InternalFileAsync(item.FileObjectId);
        file.RequireReady();
        string? modality = null, study = null, series = null, report = null;
        var view = "OTHER";
        int? frames = null;
        NiftiHeader? maskHeader = null;
        var frozenMeta = CanonicalJson.Decode<JsonElement>(item.Metadata);
        var annotationTargets = frozenMeta.TryGetProperty("annotation_targets", out var targets)
            ? targets.Deserialize<AnnotationTarget[]>(CanonicalJson.Options) : null;
        if (item.Format is "DICOM" or "NIfTI")
        {
            await using var spool = PrivateSpool.Create();
            await store.ReadVerifiedAsync(file.Blob, spool);
            var header = await ImagingHeader.ReadAsync(spool, policy.IsTest,
                policy.IsTest && policy.ApprovedReportHashes.Contains(file.Sha256), db.Cancellation);
            var semantic = header.Semantic!.Value;
            var frozen = frozenMeta.GetProperty("semantic");
            if (CanonicalJson.Digest(frozen) != header.SemanticDigest) throw Errors.Conflict(Domain.ErrorCodes.ManifestMismatch);
            if (item.Format == "NIfTI")
            {
                maskHeader = header.Volume;
                view = item.Role == "ANNOTATION" ? "MASK" : "NIFTI_VOLUME";
                var dimensions = semantic.GetProperty("dimensions");
                frames = dimensions.GetArrayLength() > 2 ? dimensions[2].GetInt32() : 1;
            }
            else
            {
                study = header.StudyUid;
                series = header.SeriesUid;
                modality = semantic.GetProperty("Modality").GetString();
                frames = semantic.GetProperty("NumberOfFrames").Deserialize<int?>() ?? 1;
                view = modality switch
                {
                    "SEG" => "MASK",
                    "SR" => "REPORT",
                    "CT" or "MR" or "PT" when header.SopClass != DicomUID.SecondaryCaptureImageStorage.UID
                        && header.PixelFormat != "RGB" => "DICOM_VOLUME",
                    _ => "DICOM_2D"
                };
                if (view == "REPORT") report = SlicePreview.Open(spool).Outline;
                if (projection.Enabled)
                {
                    var projectionId = await projection.ProjectAsync(spool, file.Sha256, header, db.Cancellation);
                    await db.ExecuteAsync("""
                        UPDATE image_instances SET orthanc_resource_id=@projectionId WHERE file_object_id=@fileObjectId
                        """, new { projectionId, file.FileObjectId });
                }
            }
        }
        var qc = await db.OneAsync<string>($"""
            SELECT q.outcome FROM file_objects f CROSS JOIN LATERAL ({ImagingQuality.Latest}) q
            WHERE f.id=@fileObjectId
            """, new { item.FileObjectId, scope = dataset.ToString("D") }) ?? "PENDING";
        var alignment = "NOT_APPLICABLE";
        if (item.Role == "ANNOTATION")
        {
            alignment = "REVIEW";
            if (qc == "PASS" && annotationTargets is { Length: 1 } && view == "MASK")
            {
                var target = annotationTargets[0];
                var image = (await SnapshotRows.LoadAsync(db, commit, [target.ObjectId])).GetValueOrDefault(target.ObjectId);
                if (image != null && image.Role == "image" && image.CaseId == item.CaseId && image.Format == item.Format &&
                    image.Sha256 == target.FileSha256 && image.Entry().SemanticMetadataDigest == target.SemanticMetadataDigest &&
                    (maskHeader != null
                        ? await AlignedNiftiAsync(dataset, commit, image, maskHeader)
                        : item.Format == "DICOM" && AlignedDicom(frozenMeta.GetProperty("semantic"), image.MetadataSnapshot.GetProperty("semantic"))))
                    alignment = "MATCH";
            }
        }
        var seconds = Math.Clamp(settings.GetValue("Viewer:LinkLifetimeSeconds", 600), 1, 600);
        var expires = DateTimeOffset.UtcNow.AddSeconds(seconds);
        string Url(string kind) => links.Issue(dataset, commit, file.Sha256, kind, expires, objectId);
        return new
        {
            commit_id = commit,
            object_id = objectId,
            file.Sha256,
            item.Format,
            content_url = Url("CONTENT"),
            thumbnail_url = view is "REPORT" or "OTHER" ? null : Url("THUMBNAIL"),
            modality,
            rendering = view,
            qc_status = qc,
            overlay_alignment = alignment,
            frame_count = frames,
            study_uid = study,
            series_uid = series,
            expires_at = expires,
            dicom_json_url = item.Format == "DICOM" && view != "REPORT" ? Url("OHIF") : null,
            report_outline = report,
            annotation_targets = annotationTargets
        };
    }

    private async Task<bool> AlignedNiftiAsync(Guid dataset, Guid commit, ObjectState image, NiftiHeader mask)
    {
        // 即使标注曾通过质检，也要核对当前快照的目标文件、单位和检查结果。
        var targetId = await db.OneAsync<Guid?>($"""
            SELECT f.id FROM commit_items i JOIN file_objects f ON f.id=i.file_object_id
            CROSS JOIN LATERAL ({ImagingQuality.Latest}) q
            WHERE i.commit_id=@commit AND i.object_id=@objectId AND f.sha256=@sha256
              AND f.media_type='application/nifti' AND f.content_status='READY' AND q.outcome='PASS'
            """, new { commit, image.ObjectId, image.Sha256, scope = dataset.ToString("D") });
        if (targetId == null) return false;
        var file = await store.InternalFileAsync(targetId.Value);
        file.RequireReady();
        await using var temp = PrivateSpool.Create();
        await store.ReadVerifiedAsync(file.Blob, temp);
        using var stream = NiftiHeader.Open(temp);
        return AlignedMask.NiftiCompatible(NiftiHeader.Read(stream), mask, 0);
    }

    private static bool AlignedDicom(JsonElement mask, JsonElement image)
    {
        // 未逐帧解析空间配准之前，不对多帧分割猜测对应切片。
        if (mask.GetProperty("NumberOfFrames").Deserialize<int?>() is > 1 ||
            image.GetProperty("NumberOfFrames").Deserialize<int?>() is > 1) return false;
        return new[] { "Rows", "Columns", "ImageOrientationPatient", "ImagePositionPatient", "PixelSpacing" }
            .All(key => mask.GetProperty(key).ValueKind != JsonValueKind.Null &&
                JsonElement.DeepEquals(mask.GetProperty(key), image.GetProperty(key)));
    }

    private sealed record Instance(Guid ObjectId, Guid FileObjectId, string CaseId,
        string? StudyUid, string? SeriesUid);
    public static async Task<object> DicomJsonAsync(DownloadTicket ticket, PlatformSession session, ContentStore store,
        Func<Guid, string, string> content)
    {
        var members = await session.ManyAsync<Instance>("""
            SELECT i.object_id,i.file_object_id,i.case_id,
                   study.study_instance_uid AS study_uid, s.series_instance_uid AS series_uid
            FROM commit_items chosen JOIN commit_items i
                ON i.commit_id=chosen.commit_id AND i.case_id=chosen.case_id
            LEFT JOIN image_instances x ON x.file_object_id=i.file_object_id
            LEFT JOIN series s ON s.id=x.series_id
            LEFT JOIN studies study ON study.id=s.study_id
            WHERE chosen.commit_id=@commit AND chosen.object_id=@objectId AND i.format='DICOM'
            ORDER BY (i.object_id=@objectId) DESC,i.object_id
            """, ticket);
        if (members.Count == 0 || members[0].ObjectId != ticket.ObjectId) throw Errors.Hidden();
        var rows = new List<object>();
        string? study = null, series = null, modality = null;
        foreach (var m in members)
        {
            // 首项先从授权版本的字节确定实际 UID。目录缺失的旧修订仍需逐个读头核对。
            if (study != null && m.StudyUid != null && m.SeriesUid != null &&
                (m.StudyUid != study || m.SeriesUid != series)) continue;
            var source = await store.InternalFileAsync(m.FileObjectId);
            if (m.ObjectId == ticket.ObjectId) source.RequireReady();
            await using var temp = PrivateSpool.Create();
            await store.ReadVerifiedAsync(source.Blob, temp);
            var dicom = await DicomFile.OpenAsync(temp, FileReadOption.SkipLargeTags);
            var ds = dicom.Dataset;
            var studyUid = ds.GetSingleValue<string>(DicomTag.StudyInstanceUID);
            var seriesUid = ds.GetSingleValue<string>(DicomTag.SeriesInstanceUID);
            if (study != null && (study != studyUid || series != seriesUid)) continue;
            // 缺少目录的候选先判定归属。只对本序列强制就绪，隔离成员不得签发链接或被漏掉。
            source.RequireReady();
            study = studyUid;
            series = seriesUid;
            modality = ds.GetSingleValueOrDefault(DicomTag.Modality, "OT");
            // 以白名单构造查看器数据，避免复制患者姓名和自由文本。
            var metadata = new Dictionary<string, object>
            {
                ["StudyInstanceUID"] = study,
                ["SeriesInstanceUID"] = series,
                ["Modality"] = modality,
                ["SOPInstanceUID"] = ds.GetSingleValue<string>(DicomTag.SOPInstanceUID),
                ["SOPClassUID"] = ds.GetSingleValue<string>(DicomTag.SOPClassUID),
                ["TransferSyntaxUID"] = ds.InternalTransferSyntax.UID.UID,
                ["PatientID"] = m.CaseId
            };
            foreach (var tag in new[]{DicomTag.Rows,DicomTag.Columns,DicomTag.InstanceNumber,DicomTag.SeriesNumber,
                DicomTag.NumberOfFrames,DicomTag.BitsAllocated,DicomTag.BitsStored,DicomTag.HighBit,
                DicomTag.PixelRepresentation,DicomTag.SamplesPerPixel,DicomTag.PlanarConfiguration})
                if (ds.TryGetSingleValue<int>(tag, out var v)) metadata[tag.DictionaryEntry.Keyword] = v;
            foreach (var tag in new[] { DicomTag.PhotometricInterpretation, DicomTag.FrameOfReferenceUID })
                if (ds.TryGetString(tag, out var value)) metadata[tag.DictionaryEntry.Keyword] = value;
            foreach (var tag in new[]{DicomTag.ImageOrientationPatient,DicomTag.ImagePositionPatient,
                DicomTag.SliceThickness,DicomTag.PixelSpacing,DicomTag.WindowWidth,DicomTag.WindowCenter,
                DicomTag.RescaleSlope,DicomTag.RescaleIntercept})
                if (ds.TryGetValues<double>(tag, out var values) && values.Length > 0)
                    metadata[tag.DictionaryEntry.Keyword] = values.Length == 1 ? (object)values[0] : values;
            rows.Add(new { metadata, url = content(m.ObjectId, source.Sha256) });
        }
        return new
        {
            studies = new[]{new Dictionary<string,object?>
        {
            ["StudyInstanceUID"]=study,["NumInstances"]=rows.Count,["Modalities"]=modality,
            ["series"]=new[]{new Dictionary<string,object?>{["SeriesInstanceUID"]=series,
              ["Modality"]=modality,["instances"]=rows}}
        }}
        };
    }
}
