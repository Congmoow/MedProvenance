using Microsoft.Data.Sqlite;

namespace MedProvenance.Signer;

/// <summary>
/// Manages the Signer's local SQLite 3 WAL transaction log using docs/contracts/signer-sqlite-schema.sql.
/// </summary>
public sealed class SignerLogStore(string databasePath)
{
    public string DatabasePath { get; } = databasePath;

    public async Task InitializeFromSchemaFileAsync(string schemaSqlPath, CancellationToken ct = default)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(schemaSqlPath);
        var dir = Path.GetDirectoryName(DatabasePath);
        if (!string.IsNullOrEmpty(dir))
        {
            Directory.CreateDirectory(dir);
        }

        var schemaSql = await File.ReadAllTextAsync(schemaSqlPath, ct).ConfigureAwait(false);
        await using var conn = new SqliteConnection($"Data Source={DatabasePath};Pooling=False");
        await conn.OpenAsync(ct).ConfigureAwait(false);
        await using var cmd = conn.CreateCommand();
        cmd.CommandText = schemaSql;
        await cmd.ExecuteNonQueryAsync(ct).ConfigureAwait(false);
    }

    public async Task<(string JournalMode, IReadOnlyList<string> Tables)> InspectAsync(CancellationToken ct = default)
    {
        await using var conn = new SqliteConnection($"Data Source={DatabasePath};Pooling=False");
        await conn.OpenAsync(ct).ConfigureAwait(false);

        string journalMode;
        await using (var pragma = conn.CreateCommand())
        {
            pragma.CommandText = "PRAGMA journal_mode;";
            journalMode = Convert.ToString(await pragma.ExecuteScalarAsync(ct).ConfigureAwait(false)) ?? string.Empty;
        }

        var tables = new List<string>();
        await using (var query = conn.CreateCommand())
        {
            query.CommandText = "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name;";
            await using var reader = await query.ExecuteReaderAsync(ct).ConfigureAwait(false);
            while (await reader.ReadAsync(ct).ConfigureAwait(false))
            {
                tables.Add(reader.GetString(0));
            }
        }

        return (journalMode, tables);
    }
}
