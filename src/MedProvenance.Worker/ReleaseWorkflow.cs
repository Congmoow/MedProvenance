using MedProvenance.Infrastructure;
using MedProvenance.Diagnostics;
using Temporalio.Activities;
using Temporalio.Common;
using Temporalio.Workflows;

namespace MedProvenance.Worker;

public sealed record ReleaseWorkflowInput(Guid ReleaseRequestId, Guid DatasetCommitId);

[Workflow]
public sealed class ReleaseWorkflow
{
    [WorkflowRun]
    public async Task RunAsync(ReleaseWorkflowInput input)
    {
        for (var step = 0; step < 3; ++step)
        {
            var options = new ActivityOptions
            {
                StartToCloseTimeout = TimeSpan.FromMinutes(step == 0 ? 30 : step == 1 ? 1 : 10),
                ScheduleToCloseTimeout = TimeSpan.FromHours(step == 1 ? 1 : 24),
                HeartbeatTimeout = TimeSpan.FromSeconds(30),
                RetryPolicy = new RetryPolicy { InitialInterval = TimeSpan.FromSeconds(1), MaximumInterval = TimeSpan.FromSeconds(30) }
            };
            if (!await Workflow.ExecuteActivityAsync((ReleaseActivities a) => a.ReleaseAsync(input, step), options)) return;
        }
    }
}

public sealed class ReleaseActivities(IServiceScopeFactory scopes, ILogger<ReleaseActivities> logger)
{
    [Activity]
    public async Task<bool> ReleaseAsync(ReleaseWorkflowInput input, int step)
    {
        var context = ActivityExecutionContext.Current;
        PlatformTrace.Delay(context.Info.CurrentAttemptScheduledTime, context.Info.StartedTime);
        await using var scope = scopes.CreateAsyncScope();
        using var timer = CancellationTokenSource.CreateLinkedTokenSource(context.CancellationToken);
        var tick = CommitActivities.HeartbeatAsync(context, timer.Token);
        try
        {
            var phase = step switch { 0 => Operation.ReleaseCheck, 1 => Operation.ReleaseSend, _ => Operation.ReleaseConfirm };
            return await PlatformTrace.Track(phase, () => scope.ServiceProvider.GetRequiredService<ReleaseProcessor>()
                .ExecuteAsync(input.ReleaseRequestId, input.DatasetCommitId, step, context.CancellationToken));
        }
        catch (Exception e) when (!context.CancellationToken.IsCancellationRequested)
        {
            logger.LogWarning("发布请求 {Id} 阶段 {Step} 等待重试，类型 {Type}，状态 {Code}",
                input.ReleaseRequestId, step, e.GetType().Name, (e as Npgsql.PostgresException)?.SqlState);
            throw new InvalidOperationException("发布阶段待重试。");
        }
        finally
        {
            await timer.CancelAsync();
            await tick;
        }
    }
}
