using System.Text.Json;
using MedProvenance.Application;
using MedProvenance.Domain;
using MedProvenance.Protocol;
using Temporalio.Activities;
using Temporalio.Common;
using Temporalio.Workflows;

namespace MedProvenance.Worker;

public sealed record ImagingTask(Guid Id, Guid FileId, string Queue);

[Workflow]
public sealed class ImagingWorkflow
{
    [WorkflowRun]
    public async Task RunAsync(ImagingTask task)
    {
        var local = new ActivityOptions { StartToCloseTimeout = TimeSpan.FromMinutes(2) };
        var input = await Workflow.ExecuteActivityAsync((ImagingActivities a) => a.SourceAsync(task), local);
        if (input.ValueKind == JsonValueKind.Null) return;
        var outcome = await Workflow.ExecuteActivityAsync<JsonElement>("InspectMedicalImage", [input],
            new ActivityOptions
            {
                TaskQueue = task.Queue,
                StartToCloseTimeout = TimeSpan.FromMinutes(30),
                HeartbeatTimeout = TimeSpan.FromMinutes(3),
                RetryPolicy = new RetryPolicy { InitialInterval = TimeSpan.FromSeconds(2), MaximumInterval = TimeSpan.FromMinutes(1) }
            });
        await Workflow.ExecuteActivityAsync((ImagingActivities a) => a.RecordAsync(task, outcome), local);
    }
}

public sealed class ImagingActivities(IServiceScopeFactory factory)
{
    private sealed record Source(Guid DatasetId, Guid ActorUserId, string Format, string? SemanticDigest, string Targets);
    private static Task<Source> ReadAsync(PlatformSession db, ImagingTask task) => db.RequiredAsync<Source>("""
        SELECT (after_json->>'dataset_id')::uuid AS dataset_id,actor_user_id,
            after_json->>'modality' AS format,after_json->>'semantic_digest' AS semantic_digest,
            coalesce(after_json->'target_hashes','[]'::jsonb)::text AS targets FROM audit_events
        WHERE id=@id AND resource_id=@fileId AND action='IMPORT_CHECK'
        """, task);

    [Activity]
    public async Task<JsonElement> SourceAsync(ImagingTask task)
    {
        await using var scope = factory.CreateAsyncScope();
        var db = scope.ServiceProvider.GetRequiredService<PlatformSession>();
        await db.ConnectWorkerAsync(ActivityExecutionContext.Current.CancellationToken);
        var store = scope.ServiceProvider.GetRequiredService<ContentStore>();
        var source = await ReadAsync(db, task);
        var row = await store.InternalFileAsync(task.FileId);
        if (row.ContentStatus != "READY") return JsonSerializer.SerializeToElement<object?>(null);
        var hashes = CanonicalJson.Decode<string[]>(source.Targets);
        var files = await store.AuthorizedAsync(source.DatasetId, hashes);
        object Input(FileRow file) => new
        {
            sha256 = file.Sha256,
            version = file.VersionId,
            size = file.SizeBytes,
            format = file.MediaType switch { "application/dicom" => "DICOM", "application/nifti" => "NIfTI", _ => "OTHER" }
        };
        return JsonSerializer.SerializeToElement(new { file = Input(row), targets = files.Where(x => x.ContentStatus == "READY").Select(Input) });
    }

    [Activity]
    public async Task RecordAsync(ImagingTask task, JsonElement response)
    {
        await using var scope = factory.CreateAsyncScope();
        var db = scope.ServiceProvider.GetRequiredService<PlatformSession>();
        await db.ConnectWorkerAsync(ActivityExecutionContext.Current.CancellationToken);
        var store = scope.ServiceProvider.GetRequiredService<ContentStore>();
        var source = await ReadAsync(db, task);
        var file = await store.InternalFileAsync(task.FileId);
        var status = response.GetProperty("outcome").GetString();
        if (status is not ("PASS" or "REVIEW" or "QUARANTINED")) throw Errors.Invalid();
        var findings = response.GetProperty("findings").EnumerateArray().Select(x => x.GetString()).ToList();
        if (source.SemanticDigest != response.GetProperty("semantic").GetString() && status == "PASS")
        {
            status = "REVIEW";
            findings.Add("SEMANTIC_MISMATCH");
        }
        var profile = response.TryGetProperty("profile", out var version) ? version.GetString() : "imaging-qc-v1";
        var frames = response.GetProperty("frames").GetInt32();
        if (source.Format == "NIfTI" && status == "PASS" && (profile != ImagingQuality.NiftiProfile || frames <= 0))
        {
            status = "REVIEW";
            findings.Add("INCOMPLETE_NIFTI_QC");
        }
        var result = new
        {
            sha256 = file.Sha256,
            profile,
            outcome = status,
            findings,
            frames,
            regions = response.GetProperty("regions").GetInt32()
        };
        var report = await store.PutJsonAsync(result);
        await db.TransactionAsync(async () =>
        {
            await db.ExecuteAsync("SELECT id FROM file_objects WHERE id=@fileId FOR UPDATE", task);
            if (await db.RequiredAsync<bool>("SELECT EXISTS(SELECT 1 FROM audit_events WHERE request_id=@id AND action='QC_COMPLETED')", task)) return false;
            var artifact = await store.RegisterAsync(report, "application/json");
            var parameters = new
            {
                id = Guid.CreateVersion7(),
                request = task.Id,
                source.ActorUserId,
                task.FileId,
                advisory = Guid.CreateVersion7(),
                json = ContractJson.Encode(new
                {
                    dataset_id = source.DatasetId,
                    profile,
                    outcome = status,
                    findings,
                    file.Sha256,
                    report_id = artifact.FileObjectId,
                    report_digest = artifact.Sha256
                })
            };
            await db.ExecuteAsync("""
                INSERT INTO audit_events(id,actor_user_id,action,resource_type,resource_id,request_id,after_json,created_at)
                VALUES (@id,@actorUserId,'QC_COMPLETED','FILE_OBJECT',@fileId,@request,CAST(@json AS jsonb),now())
                """, parameters);
            if (status == "QUARANTINED")
                await db.ExecuteAsync("""
                    UPDATE file_objects SET content_status='QUARANTINED' WHERE id=@fileId AND content_status='READY';
                    INSERT INTO audit_events(id,actor_user_id,action,resource_type,resource_id,request_id,after_json,created_at)
                    VALUES (@advisory,@actorUserId,'VERSION_ADVISORY_RECORDED','FILE_OBJECT',@fileId,@request,CAST(@json AS jsonb),now())
                    """, parameters);
            return true;
        });
    }
}
