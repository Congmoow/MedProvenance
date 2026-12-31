using System.Text.Json;
using MedProvenance.Protocol;
using Xunit;

namespace MedProvenance.Protocol.Tests;

public sealed class EvidenceReplayTests
{
    private static readonly Guid Dataset = Guid.CreateVersion7();
    private static readonly Guid ObjectId = Guid.CreateVersion7();
    private static readonly Guid Author = Guid.CreateVersion7();
    private static readonly Guid[] Commits = [Guid.CreateVersion7(), Guid.CreateVersion7(), Guid.CreateVersion7()];
    private static readonly byte[] Content = "synthetic"u8.ToArray();

    private sealed record Package(BundleDescriptor Bundle, Dictionary<string, byte[]> Objects)
    {
        public Task<ReplayResult> Read(string expected) => Evidence.ReplayAsync(Bundle, Dataset, Commits[^1],
            expected, key => Objects.TryGetValue(key, out var bytes)
                ? Task.FromResult<Stream>(new MemoryStream(bytes, writable: false))
                : throw new FileNotFoundException());
    }

    private static Package History(Func<Changeset, Changeset>? changeFinal = null, int extraBytes = 0)
    {
        var objects = new Dictionary<string, byte[]>();
        var nodes = new List<EvidenceNode>();
        var first = new ObjectState("1.0", ObjectId, "case", "other", "OTHER", "original.bin", Content.Length + extraBytes,
            ProtocolConstants.Sha256Hex(Content), JsonSerializer.SerializeToElement(new { revision = 1 }));
        ObjectState? previous = null;
        Snapshot? parent = null;
        for (var i = 0; i < Commits.Length; i++)
        {
            var next = i == 1 ? first with { RelativePath = "moved.bin" } : first;
            var delta = new Changeset("1.0", Dataset, parent?.Manifest.CommitId, parent?.Digest, Author,
                $"2026-12-29T00:00:0{i}.000Z", "合成历史", i == 2 ? Commits[0] : null,
                i == 2 ? nodes[0].ManifestDigest : null,
                [new(ObjectId, Change.Classify(previous, next), previous, next)]);
            if (i == 2 && changeFinal != null) delta = changeFinal(delta);
            string digest = CanonicalJson.Digest(delta);
            var snapshot = Snapshot.Build(Dataset, Commits[i], delta.ParentCommitId,
                delta.ParentManifestDigest, digest, [next.Entry()], parent);
            objects[digest] = CanonicalJson.Bytes(delta);
            objects[snapshot.Digest] = CanonicalJson.Bytes(snapshot.Manifest);
            foreach (var shard in snapshot.Shards) objects[CanonicalJson.Digest(shard)] = CanonicalJson.Bytes(shard);
            nodes.Add(new(Commits[i], snapshot.Digest, digest, delta.ParentCommitId, delta.ParentManifestDigest));
            previous = next;
            parent = snapshot;
        }
        return new(new("1.0", ProtocolConstants.CanonicalizationScheme, Dataset, Commits[^1],
            nodes[^1].ManifestDigest, nodes.ToArray()), objects);
    }

    [Theory]
    [InlineData("author")]
    [InlineData("timestamp")]
    [InlineData("message")]
    [InlineData("restore")]
    public async Task SubstitutedHistoryCannotReplaceAnIndependentlyPinnedManifest(string field)
    {
        var original = History();
        var pin = original.Bundle.ManifestDigest;
        var intact = await original.Read(pin);
        var changed = History(delta => field switch
        {
            "author" => delta with { AuthorId = Guid.CreateVersion7() },
            "timestamp" => delta with { AuthoredAt = "2026-12-29T00:01:02.000Z" },
            "message" => delta with { Message = "另一次说明" },
            "restore" => delta with { RestoredFromCommitId = null, RestoredFromManifestDigest = null },
            _ => throw new ArgumentException()
        });

        // 末版文件未变。独立参照还须约束操作来源、时间与变更说明。
        var other = await changed.Read(changed.Bundle.ManifestDigest);
        Assert.Equal(intact.Snapshot.Root, other.Snapshot.Root);
        Assert.NotEqual(pin, other.Snapshot.Digest);
        var error = await Assert.ThrowsAsync<EvidenceException>(() => changed.Read(pin));
        Assert.Equal("EVIDENCE_MISMATCH", error.Status);

        var key = original.Bundle.Nodes[^1].ChangesetDigest;
        original.Objects[key] = changed.Objects[changed.Bundle.Nodes[^1].ChangesetDigest];
        error = await Assert.ThrowsAsync<EvidenceException>(() => original.Read(pin));
        Assert.Equal("CHANGESET_MISMATCH", error.Status);
        Assert.Equal(Commits[^1], error.Issue.CommitId);
    }

    [Fact]
    public async Task EmptyAndBrokenAncestryAreNotMissingBytes()
    {
        var package = History();
        var pin = package.Bundle.ManifestDigest;
        var nodes = package.Bundle.Nodes;
        foreach (var chain in new EvidenceNode[][] { [], [nodes[2]], [nodes[0], null!, nodes[2]], [nodes[0], null!] })
        {
            var malformed = package with { Bundle = package.Bundle with { Nodes = chain } };
            var mismatch = await Assert.ThrowsAsync<EvidenceException>(() => malformed.Read(pin));
            Assert.Equal("EVIDENCE_MISMATCH", mismatch.Status);
        }
        package.Objects.Clear();
        var missing = await Assert.ThrowsAsync<EvidenceException>(() => package.Read(pin));
        Assert.Equal("INCOMPLETE", missing.Status);
        Assert.Equal("MISSING", missing.Issue.Reason);
        Assert.Equal(Commits[0], missing.Issue.CommitId);
    }

    [Fact]
    public async Task NullChangeIsReportedAgainstItsChangeset()
    {
        var invalid = History(delta => delta with { Items = [null!] });
        var failure = await Assert.ThrowsAsync<EvidenceException>(() => invalid.Read(invalid.Bundle.ManifestDigest));
        Assert.Equal("CHANGESET_MISMATCH", failure.Status);
        Assert.Equal(Commits[2], failure.Issue.CommitId);
    }

    [Fact]
    public async Task RestoredSnapshotHasToMatchTheReferencedAncestor()
    {
        var basis = History();
        var invalid = History(change => change with
        {
            RestoredFromCommitId = Commits[1],
            RestoredFromManifestDigest = basis.Bundle.Nodes[1].ManifestDigest
        });
        var failure = await Assert.ThrowsAsync<EvidenceException>(() => invalid.Read(invalid.Bundle.ManifestDigest));
        Assert.Equal("CHANGESET_MISMATCH", failure.Status);
        Assert.Equal(Commits[2], failure.Issue.CommitId);
    }

    private sealed class ForwardOnly(byte[] bytes) : MemoryStream(bytes, writable: false)
    {
        public override bool CanSeek => false;
        public override long Length => throw new NotSupportedException();
        public override long Position
        {
            get => throw new NotSupportedException();
            set => throw new NotSupportedException();
        }
    }

    private sealed class InterruptedRead : MemoryStream
    {
        public override bool CanSeek => false;
        public override ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken ct = default)
            => ValueTask.FromException<int>(new IOException("读取中断"));
    }

    [Theory]
    [InlineData("UNREACHABLE")]
    [InlineData("ACCESS_DENIED")]
    public async Task FailedReadsDoNotCountAsCheckedFiles(string reason)
    {
        var package = History();
        var replay = await package.Read(package.Bundle.ManifestDigest);
        var result = await Evidence.CheckFilesWithCountsAsync(replay, _ => reason == "ACCESS_DENIED"
            ? throw new UnauthorizedAccessException()
            : Task.FromResult<Stream>(new InterruptedRead()));
        Assert.Equal(0, result.CheckedFiles);
        var issue = Assert.Single(result.Differences);
        Assert.Equal(reason, issue.IssueCode);
        Assert.Null(issue.ActualSha256);
    }

    [Fact]
    public async Task SeekableStreamChecksTheEntireFile()
    {
        var package = History();
        var replay = await package.Read(package.Bundle.ManifestDigest);
        var mismatch = await Evidence.CheckFilesAsync(replay,
            _ => Task.FromResult<Stream>(new MemoryStream([42, .. Content]) { Position = 1 }));
        Assert.Equal("FILE_MISMATCH", Assert.Single(mismatch).IssueCode);
        var valid = await Evidence.CheckFilesAsync(replay,
            _ => Task.FromResult<Stream>(new MemoryStream(Content) { Position = 1 }));
        Assert.Empty(valid);
    }

    [Theory]
    [InlineData(0)]
    [InlineData(1)]
    [InlineData(-1)]
    public async Task FullReadCountsBytesWhenTheStreamDoesNotReportALength(int extraBytes)
    {
        var package = History(extraBytes: extraBytes);
        var replay = await package.Read(package.Bundle.ManifestDigest);
        var result = await Evidence.CheckFilesAsync(replay, _ => Task.FromResult<Stream>(new ForwardOnly(Content)));
        if (extraBytes == 0) Assert.Empty(result);
        else
        {
            var mismatch = Assert.Single(result);
            Assert.Equal("FILE_MISMATCH", mismatch.IssueCode);
            Assert.Equal(mismatch.ExpectedSha256, mismatch.ActualSha256);
        }
    }
}
