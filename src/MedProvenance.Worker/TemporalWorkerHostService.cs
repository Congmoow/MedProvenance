using MedProvenance.Infrastructure;
using MedProvenance.Infrastructure.Options;
using Microsoft.Extensions.Options;

namespace MedProvenance.Worker;

public sealed class TemporalWorkerHostService(
    ILogger<TemporalWorkerHostService> logger,
    IOptions<TemporalOptions> temporalOptions) : BackgroundService
{
    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        var opts = temporalOptions.Value;
        logger.LogInformation(
            "MedProvenance.Worker (Temporal C# Worker skeleton) initialized for queue '{Queue}' at '{Host}'.",
            opts.DefaultTaskQueue,
            opts.TargetHost);

        try
        {
            await Task.Delay(Timeout.Infinite, stoppingToken).ConfigureAwait(false);
        }
        catch (OperationCanceledException)
        {
            logger.LogInformation("MedProvenance.Worker shutting down cleanly.");
        }
    }
}
