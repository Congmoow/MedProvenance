using System.Text.Json;
using MedProvenance.Application;
using MedProvenance.Domain;
using MedProvenance.Protocol;

namespace MedProvenance.Infrastructure;

public sealed record RunRequest(Guid ExperimentInputId, string CodeRepository, string CodeCommitId, JsonElement Parameters,
    Dictionary<string, string> Environment, string ContainerImageDigest, DateTimeOffset? StartedAt,
    DateTimeOffset? CompletedAt, string Status);
public sealed record RunResult(string Status, DateTimeOffset StartedAt, DateTimeOffset? CompletedAt,
    JsonElement MetricsJson, string? ErrorCode);
public sealed record ArtifactRequest(Guid FileObjectId, string ArtifactType);
public sealed record Artifact(Guid Id, Guid RunId, Guid FileObjectId, string ArtifactType, DateTime CreatedAt)
{
    // PostgreSQL 的 JSON 时间带偏移，独立查询返回 UTC。两条读取路径统一输出 UTC。
    public DateTime CreatedAt { get; init; } = CreatedAt.ToUniversalTime();
}
public sealed record ExperimentRun(Guid Id, Guid ExperimentId, Guid ExperimentInputId, string CodeRepository,
    string CodeCommitId, JsonElement Parameters, string ParametersDigest, Dictionary<string, string> Environment,
    string ContainerImageDigest, DateTimeOffset? StartedAt, DateTimeOffset? CompletedAt, string Status,
    JsonElement MetricsJson, string? ErrorCode, Artifact[] Artifacts);

public sealed partial class Experiments
{
    private const string Runs = """
        SELECT (to_jsonb(r)||jsonb_build_object('artifacts',COALESCE(
            (SELECT jsonb_agg(a ORDER BY a.created_at,a.id) FROM experiment_artifacts a WHERE a.run_id=r.id),'[]'::jsonb)))::text
        FROM experiment_runs r WHERE r.experiment_id=@experiment

        """;

    private async Task<ExperimentRun> RunAsync(Guid experiment, Guid run)
    {
        var row = await db.OneAsync<string>(Runs + " AND r.id=@run FOR UPDATE OF r", new { experiment, run }) ?? throw Errors.Hidden();
        return CanonicalJson.Decode<ExperimentRun>(row);
    }

    private async Task<ExperimentInput> InputAsync(Guid experiment, Guid id)
    {
        var row = await db.OneAsync<string>(Inputs + " AND i.id=@id", new { experiment, id }) ?? throw Errors.Hidden();
        return CanonicalJson.Decode<ExperimentInput>(row);
    }

    private static void CheckTime(string status, DateTimeOffset? started, DateTimeOffset? completed)
    {
        if (status is not ("PENDING" or "RUNNING" or "SUCCEEDED" or "FAILED") ||
            (status == "PENDING") != (started == null) || (status is "SUCCEEDED" or "FAILED") != (completed != null) ||
            completed < started) throw Errors.Invalid("运行状态与时间不一致。");
    }

    public Task<ExperimentRun> StartAsync(Guid experiment, RunRequest input, WriteKey key) =>
        db.WriteAsync(key, input, 201, async () =>
        {
            CheckTime(input.Status, input.StartedAt, input.CompletedAt);
            if (input.Parameters.ValueKind != JsonValueKind.Object || input.Environment == null ||
                input.Environment.Values.Any(v => v == null) || string.IsNullOrWhiteSpace(input.CodeCommitId) ||
                !Uri.TryCreate(input.CodeRepository, UriKind.Absolute, out var repo) || repo.UserInfo.Length > 0 ||
                repo.Scheme is not ("https" or "http" or "ssh") || repo.Query.Length > 0 || repo.Fragment.Length > 0)
                throw Errors.Invalid("请提供不含凭据的仓库地址及规范运行参数。");
            ProtocolValidation.Hash(input.ContainerImageDigest);
            var frozen = await InputAsync(experiment, input.ExperimentInputId);
            if (frozen.CodeCommitId != input.CodeCommitId) throw Errors.Conflict(ErrorCodes.InvalidStateTransition);
            await releases.RequireReadyAsync(frozen.DatasetId, frozen.DatasetCommitId);
            var id = Guid.CreateVersion7();
            await db.ExecuteAsync("""
                INSERT INTO experiment_runs(id,experiment_id,experiment_input_id,status,code_repository,code_commit_id,
                    parameters,parameters_digest,environment,container_image_digest,started_at,completed_at)
                VALUES(@id,@experiment,@experimentInputId,@status,@codeRepository,@codeCommitId,
                    CAST(@parameters AS jsonb),@digest,CAST(@environment AS jsonb),@containerImageDigest,@startedAt,@completedAt)
                """, new
            {
                id,
                experiment,
                input.ExperimentInputId,
                input.Status,
                input.CodeRepository,
                input.CodeCommitId,
                parameters = CanonicalJson.Text(input.Parameters),
                digest = CanonicalJson.Digest(input.Parameters),
                environment = ContractJson.Encode(input.Environment),
                input.ContainerImageDigest,
                startedAt = input.StartedAt?.UtcDateTime,
                completedAt = input.CompletedAt?.UtcDateTime
            });
            await db.AuditAsync("EXPERIMENT_RUN_CREATED", "EXPERIMENT", experiment,
                new { frozen.DatasetId, run_id = id, input.ExperimentInputId, input.Status });
            return await RunAsync(experiment, id);
        }, () => RequireAsync(experiment, true));

    public Task<ExperimentRun> RecordAsync(Guid experiment, Guid run, RunResult input, WriteKey key) =>
        db.WriteAsync(key, input, 200, async () =>
        {
            var current = await RunAsync(experiment, run);
            CheckTime(input.Status, input.StartedAt, input.CompletedAt);
            if (input.MetricsJson.ValueKind != JsonValueKind.Object || input.Status == "PENDING" ||
                input.Status != "FAILED" && input.ErrorCode != null) throw Errors.Invalid();
            if (current.Status is "SUCCEEDED" or "FAILED" || current.StartedAt != null &&
                current.StartedAt.Value.UtcTicks / 10 != input.StartedAt.UtcTicks / 10)
                throw Errors.Conflict(ErrorCodes.InvalidStateTransition);
            var frozen = await InputAsync(experiment, current.ExperimentInputId);
            await db.ExecuteAsync("""
                UPDATE experiment_runs SET status=@status,started_at=@startedAt,completed_at=@completedAt,
                    metrics_json=CAST(@metrics AS jsonb),error_code=@errorCode WHERE id=@run AND experiment_id=@experiment
                """, new
            {
                run,
                experiment,
                input.Status,
                startedAt = input.StartedAt.UtcDateTime,
                completedAt = input.CompletedAt?.UtcDateTime,
                metrics = input.MetricsJson.GetRawText(),
                input.ErrorCode
            });
            await db.AuditAsync("EXPERIMENT_RESULT_RECORDED", "EXPERIMENT", experiment,
                new { frozen.DatasetId, run_id = run, input.Status });
            return await RunAsync(experiment, run);
        }, () => RequireAsync(experiment, true));

    public Task<Artifact> ArtifactAsync(Guid experiment, Guid run, ArtifactRequest input, WriteKey key) =>
        db.WriteAsync(key, input, 201, async () =>
        {
            if (string.IsNullOrWhiteSpace(input.ArtifactType)) throw Errors.Invalid();
            var current = await RunAsync(experiment, run);
            var frozen = await InputAsync(experiment, current.ExperimentInputId);
            var file = await db.OneAsync<Guid?>("""
                SELECT f.id FROM file_objects f JOIN dataset_file_objects d ON d.file_object_id=f.id
                WHERE f.id=@fileObjectId AND d.dataset_id=@datasetId FOR SHARE OF f
                """, new { input.FileObjectId, frozen.DatasetId }) ?? throw Errors.Hidden();
            var row = await store.InternalFileAsync(file);
            row.RequireReady();
            await using var temp = PrivateSpool.Create();
            await store.ReadVerifiedAsync(row.Blob, temp);
            var previous = await db.OneAsync<Artifact>("""
                SELECT id,run_id,file_object_id,artifact_type,created_at FROM experiment_artifacts
                WHERE run_id=@run AND file_object_id=@file
                """, new { run, file });
            if (previous != null) return previous.ArtifactType == input.ArtifactType ? previous :
                throw Errors.Conflict(ErrorCodes.ObjectConflict);
            var result = await db.RequiredAsync<Artifact>("""
                INSERT INTO experiment_artifacts(id,run_id,file_object_id,artifact_type,created_at)
                VALUES(@id,@run,@file,@artifactType,now()) RETURNING id,run_id,file_object_id,artifact_type,created_at
                """, new { id = Guid.CreateVersion7(), run, file, input.ArtifactType });
            await db.AuditAsync("EXPERIMENT_ARTIFACT_REGISTERED", "EXPERIMENT", experiment,
                new { frozen.DatasetId, run_id = run, artifact_id = result.Id });
            return result;
        }, () => RequireAsync(experiment, true));
}
