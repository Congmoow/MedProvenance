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
    IOptions<TemporalOptions> options, IServiceProvider services,ISqlConnectionFactory connections) : BackgroundService
{
    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        var opts=options.Value;
        while(!stoppingToken.IsCancellationRequested)
        {
            try
            {
                var client=await TemporalClient.ConnectAsync(new TemporalClientConnectOptions(opts.TargetHost)
                {
                    Namespace=opts.Namespace
                });
                var config=new TemporalWorkerOptions(opts.DefaultTaskQueue)
                    .AddWorkflow<CommitWorkflow>()
                    .AddAllActivities(services.GetRequiredService<CommitActivities>());
                using var worker=new TemporalWorker(client,config);
                using var run=CancellationTokenSource.CreateLinkedTokenSource(stoppingToken);
                logger.LogInformation("已连接工作流队列 {Queue}",opts.DefaultTaskQueue);
                var poll=DispatchAsync(client,opts.DefaultTaskQueue,run.Token);
                try { await worker.ExecuteAsync(run.Token); }
                finally
                {
                    await run.CancelAsync();
                    await poll;
                }
            }
            catch(OperationCanceledException) when(stoppingToken.IsCancellationRequested) { return; }
            catch(Exception ex)
            {
                logger.LogWarning("工作流连接中断，将重连。错误类型 {Type}",ex.GetType().Name);
                await Task.Delay(3000,stoppingToken);
            }
        }
    }

    private async Task DispatchAsync(ITemporalClient client,string queue,CancellationToken ct)
    {
        while(!ct.IsCancellationRequested)
        {
            try
            {
                Guid[] requests;
                await using (var sql=await connections.OpenRuntimeConnectionAsync(ct))
                {
                    requests=(await sql.QueryAsync<Guid>(new CommandDefinition("""
                        SELECT id FROM commit_requests WHERE status IN ('PENDING','PREPARING','READY') ORDER BY created_at
                        """,cancellationToken:ct))).ToArray();
                }
                foreach(var id in requests)
                {
                    ct.ThrowIfCancellationRequested();
                    try
                    {
                        await client.StartWorkflowAsync((CommitWorkflow flow)=>flow.RunAsync(id),
                            new WorkflowOptions($"commit/{id:D}",queue)
                            {
                                IdReusePolicy=WorkflowIdReusePolicy.AllowDuplicateFailedOnly,
                                IdConflictPolicy=WorkflowIdConflictPolicy.UseExisting,
                                Rpc=new RpcOptions { CancellationToken=ct, Timeout=TimeSpan.FromSeconds(8) }
                            });
                    }
                    catch(WorkflowAlreadyStartedException) { }
                }
            }
            catch(Exception ex) when (!ct.IsCancellationRequested)
            {
                logger.LogWarning("派发重试，错误类型 {Type}",ex.GetType().Name);
            }
            await Task.Delay(1000,ct);
        }
    }
}
