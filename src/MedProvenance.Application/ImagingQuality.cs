namespace MedProvenance.Application;

public static class ImagingQuality
{
    public const string NiftiProfile = "nifti-qc-v2";

    // 在同一数据集、文件和内容摘要内只认最新结论。旧版 NIfTI 检查不保证完整读取或单位一致。
    // 三个调用方都使用 f 表示固定的 file_objects 行，@scope 是已授权的数据集 ID。
    public const string Latest = $"""
        SELECT after_json AS result,
            CASE WHEN action='IMPORT_CHECK' THEN
                CASE WHEN after_json->>'outcome'='READY' AND after_json->>'pending_deep_check'='false'
                          AND f.media_type<>'application/nifti' THEN 'NOT_REQUIRED' ELSE 'PENDING' END
            WHEN f.media_type='application/nifti' AND after_json->>'outcome'='PASS'
                 AND after_json->>'profile' IS DISTINCT FROM '{NiftiProfile}' THEN 'REVIEW'
            ELSE after_json->>'outcome' END AS outcome
        FROM audit_events
        WHERE resource_type='FILE_OBJECT' AND resource_id=f.id
          AND action IN ('IMPORT_CHECK','QC_COMPLETED') AND after_json->>'dataset_id'=@scope
          AND after_json->>'sha256'=f.sha256
        ORDER BY (action='QC_COMPLETED') DESC,created_at DESC,id DESC LIMIT 1
        """;
}
