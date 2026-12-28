using Dapper;
using MedProvenance.Application.Abstractions;
using MedProvenance.Infrastructure.Options;
using Microsoft.Extensions.Options;
using Temporalio.Api.Enums.V1;
using Temporalio.Client;
using Temporalio.Exceptions;
using Temporalio.Worker;

namespace MedProvenance.Worker;

public sealed class TemporalWorkerHostService(ILogger<TemporalWorkerHostService> logger,
    IOptions<TemporalOptions> options, IServiceProvider services, ISqlConnectionFactory connections) : BackgroundService
{
    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        var opts = options.Value;
        while (!stoppingToken.IsCancellationRequested)
        {
            try
            {
                var client = await TemporalClient.ConnectAsync(new TemporalClientConnectOptions(opts.TargetHost)
                {
                    Namespace = opts.Namespace
                });
                var config = new TemporalWorkerOptions(opts.DefaultTaskQueue)
                    .AddWorkflow<CommitWorkflow>()
                    .AddWorkflow<ReleaseWorkflow>()
                    .AddWorkflow<EvidenceWorkflow>()
                    .AddAllActivities(services.GetRequiredService<EvidenceActivities>())
                    .AddAllActivities(services.GetRequiredService<ReleaseActivities>())
                    .AddAllActivities(services.GetRequiredService<CommitActivities>());
                using var worker = new TemporalWorker(client, config);
                using var run = CancellationTokenSource.CreateLinkedTokenSource(stoppingToken);
                logger.LogInformation("已连接工作流队列 {Queue}", opts.DefaultTaskQueue);
                var poll = DispatchAsync(client, opts.DefaultTaskQueue, run.Token);
                try { await worker.ExecuteAsync(run.Token); }
                finally
                {
                    await run.CancelAsync();
                    await poll;
                }
            }
            catch (OperationCanceledException) when (stoppingToken.IsCancellationRequested) { return; }
            catch (Exception ex)
            {
                logger.LogWarning("工作流连接中断，将重连。错误类型 {Type}", ex.GetType().Name);
                await Task.Delay(3000, stoppingToken);
            }
        }
    }

    private async Task DispatchAsync(ITemporalClient client, string queue, CancellationToken ct)
    {
        while (!ct.IsCancellationRequested)
        {
            try
            {
                Guid[] requests;
                ReleaseWorkflowInput[] releases;
                EvidenceTask[] evidence;
                await using (var sql = await connections.OpenRuntimeConnectionAsync(ct))
                {
                    requests = (await sql.QueryAsync<Guid>(new CommandDefinition("""
                        SELECT id FROM commit_requests WHERE status IN ('PENDING','PREPARING','READY') ORDER BY created_at
                        """, cancellationToken: ct))).ToArray();
                    releases = (await sql.QueryAsync<ReleaseWorkflowInput>(new CommandDefinition("""
                        SELECT q.id AS release_request_id,q.commit_id AS dataset_commit_id
                        FROM outbox_events o JOIN release_requests q ON q.id=o.aggregate_id
                        WHERE o.event_type='ReleaseRequested' AND o.available_at<=now()
                          AND q.status IN ('PENDING','RUNNING','RETRYABLE') ORDER BY o.created_at
                        """, cancellationToken: ct))).ToArray();
                    evidence = (await sql.QueryAsync<EvidenceTask>(new CommandDefinition("""
                        SELECT id,'evidence' AS kind FROM evidence_build_jobs WHERE status IN ('PENDING','RUNNING')
                        UNION ALL SELECT id,'verify' AS kind FROM verification_records WHERE status='RUNNING'
                        """, cancellationToken: ct))).ToArray();
                }
                foreach (var task in evidence)
                {
                    try
                    {
                        await client.StartWorkflowAsync((EvidenceWorkflow flow) => flow.RunAsync(task),
                            new WorkflowOptions($"{task.Kind}/{task.Id:D}", queue)
                            {
                                IdReusePolicy = WorkflowIdReusePolicy.AllowDuplicateFailedOnly,
                                IdConflictPolicy = WorkflowIdConflictPolicy.UseExisting,
                                Rpc = new RpcOptions { CancellationToken = ct, Timeout = TimeSpan.FromSeconds(8) }
                            });
                    }
                    catch (WorkflowAlreadyStartedException) { }
                }
                foreach (var id in requests)
                {
                    ct.ThrowIfCancellationRequested();
                    try
                    {
                        await client.StartWorkflowAsync((CommitWorkflow flow) => flow.RunAsync(id),
                            new WorkflowOptions($"commit/{id:D}", queue)
                            {
                                IdReusePolicy = WorkflowIdReusePolicy.AllowDuplicateFailedOnly,
                                IdConflictPolicy = WorkflowIdConflictPolicy.UseExisting,
                                Rpc = new RpcOptions { CancellationToken = ct, Timeout = TimeSpan.FromSeconds(8) }
                            });
                    }
                    catch (WorkflowAlreadyStartedException) { }
                }
                foreach (var release in releases)
                {
                    ct.ThrowIfCancellationRequested();
                    try
                    {
                        await client.StartWorkflowAsync((ReleaseWorkflow flow) => flow.RunAsync(release),
                            new WorkflowOptions($"release/{release.ReleaseRequestId:D}", queue)
                            {
                                IdReusePolicy = WorkflowIdReusePolicy.AllowDuplicateFailedOnly,
                                IdConflictPolicy = WorkflowIdConflictPolicy.UseExisting,
                                Rpc = new RpcOptions { CancellationToken = ct, Timeout = TimeSpan.FromSeconds(8) }
                            });
                    }
                    catch (WorkflowAlreadyStartedException) { }
                    await using var sql = await connections.OpenRuntimeConnectionAsync(ct);
                    await sql.ExecuteAsync(new CommandDefinition("""
                        UPDATE outbox_events SET status='DISPATCHED',attempts=attempts+1
                        WHERE aggregate_id=@releaseRequestId AND status='PENDING'
                        """, release, cancellationToken: ct));
                }
            }
            catch (Exception ex) when (!ct.IsCancellationRequested)
            {
                logger.LogWarning("派发重试，错误类型 {Type}", ex.GetType().Name);
            }
            await Task.Delay(1000, ct);
        }
    }
}
