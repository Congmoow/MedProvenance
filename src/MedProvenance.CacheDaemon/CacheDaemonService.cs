using MedProvenance.HashInterop;

namespace MedProvenance.CacheDaemon;

/// <summary>
/// Zero-trust 3-tier CAS cache daemon (mvm-cache-daemon) skeleton:
/// every cached payload is SHA-256 verified before exposure to local training/viewing clients.
/// </summary>
public sealed class CacheDaemonService(ILogger<CacheDaemonService> logger, IHashEngine hashEngine) : BackgroundService
{
    public async Task<bool> VerifyCachedFileAsync(string path, string expectedSha256Hex, CancellationToken ct = default)
    {
        var (actualSha256, _) = await hashEngine.HashFileSha256Async(path, ct).ConfigureAwait(false);
        return string.Equals(actualSha256, expectedSha256Hex, StringComparison.Ordinal);
    }

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        logger.LogInformation("MedProvenance.CacheDaemon initialized with hash engine '{Engine}'.", hashEngine.EngineName);
        try
        {
            await Task.Delay(Timeout.Infinite, stoppingToken).ConfigureAwait(false);
        }
        catch (OperationCanceledException)
        {
            logger.LogInformation("MedProvenance.CacheDaemon stopped.");
        }
    }
}
