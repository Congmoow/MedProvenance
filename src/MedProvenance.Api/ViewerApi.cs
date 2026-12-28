using System.Text.Json;
using FellowOakDicom;
using MedProvenance.Application;
using MedProvenance.Infrastructure;
using MedProvenance.Imaging;
using MedProvenance.Protocol;

namespace MedProvenance.Api;

internal sealed class Viewer(PlatformSession db, History history, ContentStore store, Downloads links,
    OrthancProjection projection, ImportPolicy policy)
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
        var expires = DateTimeOffset.UtcNow.AddMinutes(10);
        string Url(string kind) => links.Issue(dataset, commit, file.Sha256, kind, expires, objectId);
        string? modality = null, study = null, series = null, dicomJson = null, report = null;
        var view = "OTHER";
        int? frames = null;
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
                view = "NIFTI_VOLUME";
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
                else dicomJson = Url("OHIF");
                if (projection.Enabled)
                {
                    var projectionId = await projection.ProjectAsync(spool, file.Sha256, header, db.Cancellation);
                    await db.ExecuteAsync("""
                        UPDATE image_instances SET orthanc_resource_id=@projectionId WHERE file_object_id=@fileObjectId
                        """, new { projectionId, file.FileObjectId });
                }
            }
        }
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
            frame_count = frames,
            study_uid = study,
            series_uid = series,
            expires_at = expires,
            dicom_json_url = dicomJson,
            report_outline = report,
            annotation_targets = annotationTargets
        };
    }

    private sealed record Instance(Guid ObjectId, Guid FileObjectId, string CaseId);
    public static async Task<object> DicomJsonAsync(DownloadTicket ticket, PlatformSession session, ContentStore store,
        Func<Guid, string, string> content)
    {
        var members = await session.ManyAsync<Instance>("""
            WITH chosen AS (
                SELECT i.case_id,x.series_id FROM commit_items i LEFT JOIN image_instances x ON x.file_object_id=i.file_object_id
                WHERE i.commit_id=@commit AND i.object_id=@objectId
            )
            SELECT i.object_id,i.file_object_id,i.case_id FROM commit_items i
            LEFT JOIN image_instances x ON x.file_object_id=i.file_object_id JOIN chosen c ON c.case_id=i.case_id
            WHERE i.commit_id=@commit AND (x.series_id=c.series_id OR i.object_id=@objectId)
            ORDER BY i.object_id
            """, ticket);
        if (members.Count == 0) throw Errors.Hidden();
        var rows = new List<object>();
        string? study = null, series = null, modality = null;
        foreach (var m in members)
        {
            var source = await store.InternalFileAsync(m.FileObjectId);
            source.RequireReady();
            await using var temp = PrivateSpool.Create();
            await store.ReadVerifiedAsync(source.Blob, temp);
            var dicom = await DicomFile.OpenAsync(temp, FileReadOption.SkipLargeTags);
            var ds = dicom.Dataset;
            var studyUid = ds.GetSingleValue<string>(DicomTag.StudyInstanceUID);
            var seriesUid = ds.GetSingleValue<string>(DicomTag.SeriesInstanceUID);
            if ((study != null && study != studyUid) || (series != null && series != seriesUid)) throw Errors.Invalid();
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
