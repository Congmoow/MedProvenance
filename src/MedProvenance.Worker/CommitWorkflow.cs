using MedProvenance.Infrastructure;
using MedProvenance.Diagnostics;
using Temporalio.Activities;
using Temporalio.Common;
using Temporalio.Workflows;

namespace MedProvenance.Worker;

[Workflow]
public sealed class CommitWorkflow
{
    [WorkflowRun]
    public async Task RunAsync(Guid request)
    {
        var options = new ActivityOptions
        {
            StartToCloseTimeout = TimeSpan.FromMinutes(45),
            HeartbeatTimeout = TimeSpan.FromSeconds(45),
            RetryPolicy = new RetryPolicy { InitialInterval = TimeSpan.FromSeconds(1), MaximumInterval = TimeSpan.FromSeconds(30) }
        };
        if (await Workflow.ExecuteActivityAsync((CommitActivities a) => a.ApplyAsync(request, false), options))
            await Workflow.ExecuteActivityAsync((CommitActivities a) => a.ApplyAsync(request, true), options);
    }
}

public sealed class CommitActivities(IServiceScopeFactory scopes, ILogger<CommitActivities> logger)
{
    [Activity]
    public async Task<bool> ApplyAsync(Guid request, bool finalize)
    {
        var activity = ActivityExecutionContext.Current;
        PlatformTrace.Delay(activity.Info.CurrentAttemptScheduledTime, activity.Info.StartedTime);
        await using var scope = scopes.CreateAsyncScope();
        using var heartbeat = CancellationTokenSource.CreateLinkedTokenSource(activity.CancellationToken);
        var beats = HeartbeatAsync(activity, heartbeat.Token);
        try
        {
            var processor = scope.ServiceProvider.GetRequiredService<CommitProcessor>();
            return await processor.ProcessAsync(request, finalize, activity.CancellationToken);
        }
        catch (Exception ex) when (!activity.CancellationToken.IsCancellationRequested)
        {
            logger.LogWarning("请求 {Id} 暂未完成，阶段 {Stage}，错误 {Error}，位置 {Location}，SQL 状态 {Code}",
                request, finalize ? "提交" : "准备", ex.GetType().Name, ex.TargetSite?.Name,
                (ex as Npgsql.PostgresException)?.SqlState);
            // 工作流历史只写请求 ID 与阶段，不传数据库错误原文或影像信息。
            throw new InvalidOperationException("版本事务暂未完成，请按相同请求重试。");
        }
        finally
        {
            await heartbeat.CancelAsync();
            await beats;
        }
    }

    internal static async Task HeartbeatAsync(ActivityExecutionContext context, CancellationToken ct)
    {
        using var interval = new PeriodicTimer(TimeSpan.FromSeconds(10));
        try
        {
            while (await interval.WaitForNextTickAsync(ct)) context.Heartbeat();
        }
        catch (OperationCanceledException) when (ct.IsCancellationRequested) { }
    }
}
