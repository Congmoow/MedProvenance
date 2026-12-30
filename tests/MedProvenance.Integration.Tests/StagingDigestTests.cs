using System.Text.Json;
using MedProvenance.Application;
using MedProvenance.Protocol;
using Xunit;

namespace MedProvenance.Integration.Tests;

public sealed class StagingDigestTests
{
    [Theory]
    [InlineData(0)]
    [InlineData(1)]
    [InlineData(1001)]
    public void StreamingDigestMatchesTheOriginalCanonicalArray(int count)
    {
        var attributes = JsonSerializer.SerializeToElement(new
        {
            note = "引号 \"，换行\n与反斜杠 \\",
            nested = new { labels = new[] { "左", "右" }, active = true, value = 42 }
        });
        var original = new ObjectState("1.0", Guid.CreateVersion7(), "A", "other",
            "OTHER", "原文.bin", 1, new string('1', 64), attributes);
        var changes = Enumerable.Range(0, count).Select(i =>
        {
            var state = original with { ObjectId = Guid.CreateVersion7(), RelativePath = $"文件/{i}.bin" };
            return (i % 3) switch
            {
                0 => new Change(state.ObjectId, "ADDED", null, state),
                1 => new Change(state.ObjectId, "DELETED", state, null),
                _ => new Change(state.ObjectId, "MOVED", state, state with { RelativePath = $"新目录/{i}.bin" })
            };
        }).OrderBy(x => x.ObjectId).ToArray();

        var expected = CanonicalJson.Digest(changes);
        Assert.Equal(expected, StagingIndex.Digest(changes));
        if (count > 1) Assert.NotEqual(expected, StagingIndex.Digest(changes.Reverse()));
    }
}
