using MedProvenance.Application;
using MedProvenance.Infrastructure;
using MedProvenance.Diagnostics;
using Temporalio.Activities;
using Temporalio.Common;
using Temporalio.Workflows;

namespace MedProvenance.Worker;

public sealed record EvidenceTask(Guid Id, string Kind);

[Workflow]
public sealed class EvidenceWorkflow
{
    [WorkflowRun]
    public Task RunAsync(EvidenceTask task) => Workflow.ExecuteActivityAsync(
        (EvidenceActivities a) => a.VerifyAsync(task), new ActivityOptions
        {
            StartToCloseTimeout = TimeSpan.FromMinutes(45),
            HeartbeatTimeout = TimeSpan.FromSeconds(45),
            RetryPolicy = new RetryPolicy { InitialInterval = TimeSpan.FromSeconds(1), MaximumInterval = TimeSpan.FromSeconds(30) }
        });
}

public sealed class EvidenceActivities(IServiceScopeFactory scopes, ILogger<EvidenceActivities> logger)
{
    [Activity]
    public async Task VerifyAsync(EvidenceTask task)
    {
        var context = ActivityExecutionContext.Current;
        PlatformTrace.Delay(context.Info.CurrentAttemptScheduledTime, context.Info.StartedTime);
        await using var scope = scopes.CreateAsyncScope();
        using var timer = CancellationTokenSource.CreateLinkedTokenSource(context.CancellationToken);
        var tick = CommitActivities.HeartbeatAsync(context, timer.Token);
        try
        {
            var services = scope.ServiceProvider;
            await services.GetRequiredService<PlatformSession>().ConnectWorkerAsync(context.CancellationToken);
            switch (task.Kind)
            {
                case "verify": await services.GetRequiredService<Verifications>().ProcessAsync(task.Id); break;
                case "export": await services.GetRequiredService<Exports>().ProcessAsync(task.Id); break;
                case "index": await services.GetRequiredService<VersionIndexes>().ProcessAsync(task.Id); break;
                case "abandon": await services.GetRequiredService<FenceProcessor>().ProcessAsync(task.Id); break;
                case "evidence": await services.GetRequiredService<EvidenceService>().BuildAsync(task.Id); break;
                default: throw new InvalidOperationException("未知核验任务。");
            }
        }
        catch (Exception e) when (!context.CancellationToken.IsCancellationRequested)
        {
            var frame = new System.Diagnostics.StackTrace(e, true).GetFrames()
                .FirstOrDefault(f => f.GetMethod()?.DeclaringType?.Namespace?.StartsWith("MedProvenance") == true);
            logger.LogWarning("核验 {Id} 等待重试，类型 {Type}，SQL 状态 {State}，位置 {Line}",
                task.Id, e.GetType().Name, (e as Npgsql.PostgresException)?.SqlState, frame?.GetFileLineNumber());
            throw new InvalidOperationException("核验阶段需要重试。");
        }
        finally
        {
            await timer.CancelAsync();
            await tick;
        }
    }
}
