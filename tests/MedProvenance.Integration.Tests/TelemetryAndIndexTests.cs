using System.Text.Json;
using MedProvenance.Diagnostics;
using MedProvenance.Infrastructure;
using MedProvenance.Protocol;
using Xunit;

namespace MedProvenance.Integration.Tests;

public sealed class TelemetryAndIndexTests
{
    [Fact]
    public async Task ExportsOnlyTheFiveApprovedFieldsOnSuccessAndFailure()
    {
        var folder = Directory.CreateTempSubdirectory("mvm-trace-");
        try
        {
            Assert.Null(PlatformTrace.Enable(PlatformService.Study, ""));
            Assert.Throws<ArgumentException>(() => PlatformTrace.Enable(PlatformService.Study, "relative"));
            using (var provider = PlatformTrace.Enable(PlatformService.Study, folder.FullName))
            {
                Assert.NotNull(provider);
                var now = DateTime.UtcNow;
                PlatformTrace.Delay(now.AddSeconds(-3), now);
                using (var span = PlatformTrace.Start(Operation.Request))
                {
                    Assert.NotNull(span);
                    span.SetTag("test_id", "DO_NOT_EXPORT");
                    span.DisplayName = "DO_NOT_EXPORT";
                }
                await Assert.ThrowsAsync<IOException>(() => PlatformTrace.Track(Operation.ContentRead,
                    () => Task.FromException(new IOException("DO_NOT_EXPORT"))));
            }
            var file = Assert.Single(Directory.GetFiles(folder.FullName));
            var text = await File.ReadAllTextAsync(file);
            Assert.DoesNotContain("DO_NOT_EXPORT", text);
            var data = text.Split('\n', StringSplitOptions.RemoveEmptyEntries)
                .Select(line => JsonSerializer.Deserialize<JsonElement>(line)).ToList();
            foreach (var record in data)
            {
                Assert.Equal(new[] { "service", "operation", "started_utc", "duration_ns", "error" },
                    record.EnumerateObject().Select(x => x.Name));
                Assert.True(record.GetProperty("duration_ns").GetInt64() >= 0);
            }
            Assert.Contains(data, x => x.GetProperty("operation").GetString() == "ContentRead" && x.GetProperty("error").GetBoolean());
            Assert.Contains(data, x => x.GetProperty("operation").GetString() == "Request" && !x.GetProperty("error").GetBoolean());
            Assert.Contains(data, x => x.GetProperty("operation").GetString() == "QueueWait" &&
                x.GetProperty("duration_ns").GetInt64() == 3_000_000_000);
        }
        finally { folder.Delete(true); }
    }

    [Fact]
    public void SharedPayloadPreservesFrozenDeltaShapeAndDeletionHistory()
    {
        var commit = Guid.CreateVersion7();
        var id = Guid.CreateVersion7();
        var second = Guid.CreateVersion7();
        var parent = new string('4', 64);
        var meta = JsonSerializer.SerializeToElement(new { });
        var old = new ObjectState("1.0", id, "A", "other", "OTHER", "a", 1, new string('1', 64), meta);
        var moved = old with { CaseId = "B", RelativePath = "b" };
        var prior = old with { ObjectId = second, RelativePath = "removed" };
        Change[] changes = [new(id, "MOVED_AND_MODIFIED", old, moved), new(second, "DELETED", prior, null)];
        var objects = HistoryPayload.Build(commit, "OBJECT_HISTORY", parent, changes);
        var cases = HistoryPayload.Build(commit, "CASE_HISTORY", parent, changes);
        Assert.Equal(2, objects.Events.Length);
        Assert.Equal(3, cases.Events.Length);
        Assert.Equal(new[] { "A", "A", "B" }, cases.Events.Select(e => e.CaseId));
        Assert.Contains(cases.Events, e => e.ChangeType == "DELETED" && e.AfterPath == null && e.BeforePath == "removed");
        var expected = new
        {
            commit_id = commit,
            parent_index_digest = parent,
            events = cases.Events.Select(e => new
            {
                case_id = e.CaseId,
                object_id = e.ObjectId,
                change_type = e.ChangeType,
                before_path = e.BeforePath,
                after_path = e.AfterPath
            })
        };
        Assert.Equal(CanonicalJson.Bytes(expected), CanonicalJson.Bytes(cases));
        Assert.Equal(CanonicalJson.Digest(cases), CanonicalJson.Digest(HistoryPayload.Build(commit,
            "CASE_HISTORY", parent, changes.Reverse())));
        var item = new IndexRow(Guid.CreateVersion7(), Guid.CreateVersion7(), commit, "CASE_HISTORY", new string('2', 64),
            new string('3', 64), null, HistoryPayload.Builder, parent, null, null, "READY", null, null);
        var digest = CanonicalJson.Digest(cases);
        Assert.NotEqual(item.Identity(digest, parent), item.Identity(digest, null));
        Assert.NotEqual(item.Identity(digest, parent), (item with { BuilderVersion = "new" }).Identity(digest, parent));
        Assert.Throws<ArgumentException>(() => HistoryPayload.Build(commit, "DIFF", parent, changes));
    }
}
