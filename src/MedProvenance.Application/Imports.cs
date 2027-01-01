using System.Text.Json;
using MedProvenance.Application.Abstractions;
using MedProvenance.Domain;
using MedProvenance.Imaging;
using MedProvenance.Protocol;

namespace MedProvenance.Application;

public sealed record NewSubject(string DeidentificationProfile);
public sealed record Subject(Guid Id, string SubjectCode, string DeidentificationProfile);
public sealed record SubjectRow(Guid Id, string SubjectCode, string DeidentificationProfile,
    [property: System.Text.Json.Serialization.JsonIgnore] DateTime CreatedAt);
public sealed record Candidate(string Sha256, long SizeBytes);
public sealed record Preflight(Candidate[] Files);
public sealed record Match(string Sha256, Guid FileObjectId, long SizeBytes);
public sealed record ObjectDescriptor(Guid SubjectId, string ObjectType, string StableKey, string RelativePath,
    string Role, JsonElement? MetadataSnapshot);
public sealed record RegisterItem(Guid SubjectId, string ObjectType, string StableKey, string RelativePath,
    string Role, Guid FileObjectId, string ExpectedSha256, JsonElement? MetadataSnapshot = null)
{
    public ObjectDescriptor Describe() => new(SubjectId, ObjectType, StableKey, RelativePath, Role, MetadataSnapshot);
}
public sealed record RegisterBatch(RegisterItem[] Items);
public sealed record RegisteredObject(Guid ObjectId, Guid FileObjectId, string Sha256, long SizeBytes,
    string ContentStatus, ObjectState State);
public sealed record RegisteredBatch(Guid DatasetId, RegisteredObject[] Items);
public sealed record UploadedFile(Guid FileObjectId, string Sha256, long SizeBytes, string Format,
    JsonElement? SemanticMetadata, string ContentStatus);
public sealed record ImportPolicy(bool IsTest, IReadOnlySet<string> ApprovedReportHashes);

public sealed class Imports(PlatformSession db, ContentStore store, IObjectStoragePort storage, ImportPolicy policy)
{
    public async Task RequireUploadAsync(Guid dataset)
    {
        await db.RequireDatasetAsync(dataset, edit: true);
        if (db.User.PlatformRole is not ("DATA_STEWARD" or "SYS_ADMIN")) throw Errors.Denied();
    }

    public Task<Subject> CreateSubjectAsync(Guid dataset, NewSubject input, WriteKey key)
    {
        if (input.DeidentificationProfile != "tcia-idc-ps315-v1"
            && !(policy.IsTest && input.DeidentificationProfile == "synthetic-test"))
            throw Errors.Invalid("未启用的去标识配置。");
        return db.WriteAsync(key, input, 201, async () =>
        {
            var subject = new Subject(Guid.CreateVersion7(), "CASE-" + Guid.NewGuid().ToString("N"),
                input.DeidentificationProfile);
            await db.ExecuteAsync("""
                INSERT INTO subjects(id,subject_code,source_system,deidentification_profile,created_at)
                VALUES (@id,@subjectCode,'IMPORT',@deidentificationProfile,now());
                INSERT INTO dataset_subjects(dataset_id,subject_id,registered_by,created_at)
                VALUES (@dataset,@id,@actor,now());
                """, new { subject.Id, subject.SubjectCode, subject.DeidentificationProfile, dataset, actor = db.User.Id });
            await db.AuditAsync("SUBJECT_REGISTERED", "SUBJECT", subject.Id, new { dataset_id = dataset });
            return subject;
        }, () => RequireUploadAsync(dataset));
    }

    public async Task<List<SubjectRow>> SubjectsAsync(Guid dataset, Position? after, int take)
    {
        await db.RequireDatasetAsync(dataset);
        return await db.ManyAsync<SubjectRow>("""
            SELECT s.id,s.subject_code,s.deidentification_profile,s.created_at FROM subjects s
            JOIN dataset_subjects d ON d.subject_id=s.id
            WHERE d.dataset_id=@dataset AND (CAST(@at AS timestamptz) IS NULL OR (s.created_at,s.id)<(@at,@last))
            ORDER BY s.created_at DESC,s.id DESC LIMIT @take
            """, new { dataset, at = after?.CreatedAt, last = after?.Id, take });
    }

    public async Task<object> PreflightAsync(Guid dataset, Preflight request)
    {
        await RequireUploadAsync(dataset);
        if (request.Files is not { Length: >= 1 and <= 1000 }) throw Errors.Invalid();
        foreach (var file in request.Files)
        {
            if (file == null || file.SizeBytes is < 0 or > ProtocolConstants.MaxSafeInteger) throw Errors.Invalid();
            ProtocolValidation.Hash(file.Sha256);
        }
        var matches = (await store.AuthorizedAsync(dataset, request.Files.Select(f => f.Sha256).ToArray()))
            .Where(f => f.ContentStatus == "READY").ToDictionary(f => new Candidate(f.Sha256, f.SizeBytes));
        return new
        {
            dataset_id = dataset,
            existing_in_dataset = request.Files.Where(matches.ContainsKey)
                .Select(c => new Match(c.Sha256, matches[c].FileObjectId, c.SizeBytes)),
            missing_in_dataset = request.Files.Where(c => !matches.ContainsKey(c)).Select(c => c.Sha256)
        };
    }

    private async Task<Subject> FindSubjectAsync(Guid dataset, Guid subjectId) =>
        await db.OneAsync<Subject>("""
            SELECT s.id,s.subject_code,s.deidentification_profile FROM subjects s
            JOIN dataset_subjects d ON d.subject_id=s.id WHERE d.dataset_id=@dataset AND s.id=@subjectId
            """, new { dataset, subjectId }) ?? throw Errors.Hidden();

    private async Task<ImagingHeader> InspectAsync(Stream stream, string digest)
    {
        try
        {
            return await ImagingHeader.ReadAsync(stream, policy.IsTest,
                policy.IsTest && policy.ApprovedReportHashes.Contains(digest), db.Cancellation);
        }
        catch (Exception ex) when (ex is not (OperationCanceledException or OutOfMemoryException))
        {
            throw Errors.Invalid("文件格式、头字段或去标识检查失败。");
        }
    }

    public async Task<object> UploadAsync(Guid dataset, Stream stream, string? format, JsonElement? semantic,
        ObjectDescriptor? descriptor, WriteKey key)
    {
        await RequireUploadAsync(dataset);
        var subject = descriptor == null ? null : await FindSubjectAsync(dataset, descriptor.SubjectId);
        var digest = await ContentStore.DigestAsync(stream, db.Cancellation);
        ImagingHeader header;
        try
        {
            header = await InspectAsync(stream, digest);
            if (format != null && format != header.Format) throw Errors.Invalid("文件内容与格式提示不符。");
            if (semantic is { } supplied && header.SemanticDigest != CanonicalJson.Digest(supplied))
                throw Errors.Invalid("影像语义提示不一致。");
            if (descriptor != null) _ = Describe(descriptor, subject!, header, digest, stream.Length);
        }
        catch (Exception ex) when (ex is MedProvenanceException or ProtocolException or JsonException)
        {
            await db.AuditAsync("IMPORT_CHECK", "DATASET", dataset, new { sha256 = digest, outcome = "REJECTED" });
            throw;
        }

        var blob = await storage.PutAsync(stream, digest, header.MediaType, db.Cancellation);
        var payload = new { descriptor, format, semantic, digest, blob.SizeBytes };
        // 保持响应的强类型，确保从幂等表读回时与首个请求完全一致。
        async Task<FileRow> BindAsync()
        {
            var row = await store.RegisterAsync(blob, header.MediaType);
            await db.ExecuteAsync("""
                INSERT INTO dataset_file_objects(dataset_id,file_object_id,uploaded_by,created_at)
                VALUES (@dataset,@fileObjectId,@actor,now()) ON CONFLICT DO NOTHING
                """, new { dataset, row.FileObjectId, actor = db.User.Id });
            await db.AuditAsync("IMPORT_CHECK", "FILE_OBJECT", row.FileObjectId, new
            {
                dataset_id = dataset,
                sha256 = digest,
                profile = header.Check,
                checker = "mvm-header/1",
                modality = header.Format,
                outcome = "READY",
                checks = new[] { "FORMAT", "HEADER", "STORAGE_READBACK" },
                pending_deep_check = header.NeedsDeepCheck,
                semantic_digest = header.SemanticDigest,
                target_hashes = descriptor?.MetadataSnapshot is { } metadata &&
                    metadata.TryGetProperty("annotation_targets", out var targets)
                        ? targets.EnumerateArray().Select(t => t.GetProperty("file_sha256").GetString()).Distinct().ToArray()
                        : []
            });
            return row;
        }
        if (descriptor == null)
            return await db.WriteAsync(key, payload, 201, async () =>
            {
                var row = await BindAsync();
                return new UploadedFile(row.FileObjectId, digest, row.SizeBytes, header.Format, header.Semantic, "READY");
            }, () => RequireUploadAsync(dataset));
        return await db.WriteAsync(key, payload, 201, async () =>
        {
            var row = await BindAsync();
            return await InsertAsync(dataset, descriptor, subject!, header, row);
        }, () => RequireUploadAsync(dataset));
    }

    private static ObjectState Describe(ObjectDescriptor d, Subject subject, ImagingHeader header, string digest, long length)
    {
        if (string.IsNullOrWhiteSpace(d.StableKey) || d.StableKey.Length > 512 ||
            d.Role is not ("image" or "annotation" or "metadata" or "other") ||
            d.ObjectType != d.Role.ToUpperInvariant() && !(d.ObjectType == "CASE" && d.Role == "metadata")
            || header.RequiredRole != null && d.Role != header.RequiredRole ||
            header.Check == "synthetic-test" && subject.DeidentificationProfile != "synthetic-test")
            throw Errors.Invalid();
        var meta = d.MetadataSnapshot?.Deserialize<Dictionary<string, JsonElement>>(CanonicalJson.Options) ?? [];
        if (meta.TryGetValue("semantic", out var s) && header.SemanticDigest != CanonicalJson.Digest(s))
            throw Errors.Invalid("上传语义必须与服务端解析结果一致。");
        if (meta.Keys.Any(k => k is not ("semantic" or "annotation_targets" or "split_tag")))
            throw Errors.Invalid("仅接收受控的语义字段、标注目标与划分标签。");
        if (header.Semantic is { } semantic) meta["semantic"] = semantic;
        var state = new ObjectState("1.0", Guid.CreateVersion7(), subject.SubjectCode, d.Role, header.Format,
            d.RelativePath, length, digest, JsonSerializer.SerializeToElement(meta));
        _ = state.Entry();
        _ = SplitGuard.Tag(state);
        return state;
    }

    private async Task<RegisteredObject> InsertAsync(Guid dataset, ObjectDescriptor descriptor,
        Subject subject, ImagingHeader header, FileRow row)
    {
        var state = Describe(descriptor, subject, header, row.Sha256, row.SizeBytes);
        await db.ExecuteAsync("""
            INSERT INTO data_objects(id,object_type,subject_id,stable_key,created_at)
            VALUES (@objectId,@objectType,@subjectId,@stable,now())
            """, new { state.ObjectId, descriptor.ObjectType, descriptor.SubjectId, stable = $"{dataset:D}/{descriptor.StableKey}" });
        if (header.Format == "DICOM") await ProjectAsync(db, subject.Id, header, row.FileObjectId);
        return new(state.ObjectId, row.FileObjectId, row.Sha256, row.SizeBytes, "READY", state);
    }

    internal static async Task ProjectAsync(PlatformSession db, Guid subject, ImagingHeader h, Guid file)
    {
        // 仅同一病例的同一影像序列需要串行创建目录，投影身份不能替代内容摘要。
        await db.ExecuteAsync("SELECT pg_advisory_xact_lock(hashtextextended(@scope,1))",
            new { scope = $"{subject:D}/{h.StudyUid}" });
        var study = await db.OneAsync<Guid?>("""
            SELECT id FROM studies WHERE subject_id=@subject AND study_instance_uid=@uid LIMIT 1
            """, new { subject, uid = h.StudyUid });
        if (study == null)
        {
            study = Guid.CreateVersion7();
            await db.ExecuteAsync("""
                INSERT INTO studies(id,subject_id,study_instance_uid) VALUES (@study,@subject,@uid)
                """, new { study, subject, uid = h.StudyUid });
        }
        var series = await db.OneAsync<Guid?>("""
            SELECT id FROM series WHERE study_id=@study AND series_instance_uid=@uid LIMIT 1
            """, new { study, uid = h.SeriesUid });
        if (series == null)
        {
            series = Guid.CreateVersion7();
            await db.ExecuteAsync("""
                INSERT INTO series(id,study_id,series_instance_uid,modality) VALUES (@series,@study,@uid,@modality)
                """, new { series, study, uid = h.SeriesUid, modality = h.Semantic!.Value.GetProperty("Modality").GetString() ?? "OT" });
        }
        await db.ExecuteAsync("""
            INSERT INTO image_instances(id,series_id,sop_instance_uid,file_object_id,metadata_json)
            VALUES (@id,@series,@uid,@file,CAST(@json AS jsonb)) ON CONFLICT(file_object_id) DO NOTHING
            """, new { id = Guid.CreateVersion7(), series, uid = h.SopUid, file, json = ContractJson.Encode(h.Semantic) });
    }

    public async Task<RegisteredBatch> RegisterAsync(Guid dataset, RegisterBatch batch, WriteKey key)
    {
        await RequireUploadAsync(dataset);
        if (batch.Items is not { Length: >= 1 and <= 1000 } || batch.Items.Any(x => x == null)) throw Errors.Invalid();
        var hashes = batch.Items.Select(x => x.ExpectedSha256).Distinct().ToArray();
        foreach (var hash in hashes) ProtocolValidation.Hash(hash);
        var files = (await store.AuthorizedAsync(dataset, hashes)).ToDictionary(f => f.FileObjectId);
        var headers = new Dictionary<Guid, ImagingHeader>();
        var subjects = new Dictionary<Guid, Subject>();
        foreach (var item in batch.Items)
        {
            if (!files.TryGetValue(item.FileObjectId, out var file))
                throw new MedProvenanceException(ErrorCodes.FileNotInDataset, 422, "文件未绑定至本数据集。");
            file.RequireReady();
            if (file.Sha256 != item.ExpectedSha256) throw Errors.Invalid();
            if (!subjects.ContainsKey(item.SubjectId))
                subjects[item.SubjectId] = await FindSubjectAsync(dataset, item.SubjectId);
            if (!headers.ContainsKey(item.FileObjectId))
            {
                await using var stream = PrivateSpool.Create();
                await store.ReadVerifiedAsync(file.Blob, stream);
                headers[item.FileObjectId] = await InspectAsync(stream, file.Sha256);
            }
        }
        return await db.WriteAsync(key, batch, 201, async () =>
        {
            var rows = await db.ManyAsync<string>("""
                SELECT content_status FROM file_objects WHERE id=ANY(@ids) ORDER BY id FOR SHARE
                """, new { ids = files.Keys.ToArray() });
            if (rows.Any(s => s != "READY")) throw Errors.Conflict(ErrorCodes.FileQuarantined);
            var created = new List<RegisteredObject>();
            foreach (var item in batch.Items)
                created.Add(await InsertAsync(dataset, item.Describe(), subjects[item.SubjectId],
                    headers[item.FileObjectId], files[item.FileObjectId]));
            await db.AuditAsync("OBJECTS_REGISTERED", "DATASET", dataset, new { count = created.Count });
            return new RegisteredBatch(dataset, created.ToArray());
        }, () => RequireUploadAsync(dataset));
    }
}
