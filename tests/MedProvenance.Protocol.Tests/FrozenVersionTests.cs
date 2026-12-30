using System.Text.Json;
using MedProvenance.Protocol;
using Xunit;

namespace MedProvenance.Protocol.Tests;

public sealed class FrozenVersionTests
{
    internal static JsonElement[] Vectors(int archive, string name)
        => Fixture($"archive-v{archive}", name + "-test-vectors.json");

    internal static JsonElement[] Fixture(string archive, string fileName)
    {
        var path = new DirectoryInfo(AppContext.BaseDirectory);
        while (path != null && !File.Exists(Path.Combine(path.FullName, "MedProvenance.sln"))) path = path.Parent;
        var file = Path.Combine(path!.FullName, "docs", "fixtures", archive, fileName);
        using var document = JsonDocument.Parse(File.ReadAllBytes(file));
        return document.RootElement.GetProperty("vectors").EnumerateArray().Select(x => x.Clone()).ToArray();
    }

    [Fact]
    public void CanonicalEncodingUsesUtf16OrderAndLiteralUnicode()
    {
        var value = JsonSerializer.Deserialize<JsonElement>("""{"\ue000":0,"😀":"<雪>&\n\t\u001f","a":-0}""");
        Assert.Equal("{\"a\":0,\"😀\":\"<雪>&\\n\\t\\u001f\",\"\ue000\":0}", CanonicalJson.Text(value));
    }

    [Theory]
    [InlineData("""{"k":0,"k":2}""")]
    [InlineData("-9007199254740992")]
    [InlineData("9007199254740992")]
    [InlineData("0.1")]
    [InlineData("1e2")]
    public void InvalidCanonicalInputsAreRejected(string json) =>
        Assert.Throws<ProtocolException>(() => CanonicalJson.Bytes(JsonSerializer.Deserialize<JsonElement>(json)));

    [Fact]
    public void ObjectStatesPreserveCanonicalBytesWhenPropertyOrderChanges()
    {
        var file = Environment.GetEnvironmentVariable("MVM_TEST_JSONB_STATES");
        var expected = Vectors(3, "changeset-v1").SelectMany(vector =>
                vector.GetProperty("changeset_object").GetProperty("items").EnumerateArray())
            .SelectMany(i => new[] { i.GetProperty("before_state"), i.GetProperty("after_state") })
            .Where(s => s.ValueKind == JsonValueKind.Object).ToArray();
        // 独立运行时逆序排列。跨进程验收另传入真实 PostgreSQL jsonb 读回结果。
        var actual = file == null ? expected.Select(s => JsonSerializer.SerializeToElement(
            s.EnumerateObject().Reverse().ToDictionary(p => p.Name, p => p.Value))).ToArray()
            : CanonicalJson.Decode<JsonElement[]>(File.ReadAllText(file));
        Assert.Equal(expected.Length, actual.Length);
        for (int i = 0; i < actual.Length; ++i)
        {
            var state = actual[i].Deserialize<ObjectState>(CanonicalJson.Options)!;
            Assert.Equal(CanonicalJson.Bytes(expected[i]), CanonicalJson.Bytes(state));
            Assert.Equal(expected[i].Deserialize<ObjectState>(CanonicalJson.Options)!.Entry(), state.Entry());
        }
    }

    [Fact]
    public void FlatRootsMatchAllHistoricalTrees()
    {
        foreach (var v in Vectors(1, "merkle-v1"))
            Assert.Equal(v.GetProperty("expected_root").GetString(),
                MerkleTree.Root(v.GetProperty("entries").EnumerateArray().OrderBy(e =>
                    e.GetProperty("object_id").GetString(), StringComparer.Ordinal)));
    }

    [Fact]
    public void ChangesetsReplayAndRestoreWithExactAnnotationBindings()
    {
        var manifests = Vectors(3, "manifest-v3");
        var changes = Vectors(3, "changeset-v1");
        Dictionary<Guid, ObjectState> states = [];
        for (var i = 0; i < changes.Length; ++i)
        {
            var set = changes[i].GetProperty("changeset_object").Deserialize<Changeset>(CanonicalJson.Options)!;
            var manifest = manifests[i].GetProperty("manifest_object").Deserialize<FlatManifest>(CanonicalJson.Options)!;
            Assert.Equal(changes[i].GetProperty("expected_changeset_digest").GetString(), CanonicalJson.Digest(set));
            states = set.Replay(states);
            var entries = ObjectState.ValidateSnapshot(states.Values);
            Assert.Equal(manifest.Files, entries);
            Assert.Equal(manifests[i].GetProperty("expected_manifest_digest").GetString(), CanonicalJson.Digest(manifest));
            Assert.Equal(manifests[i].GetProperty("expected_merkle_root").GetString(), MerkleTree.Root(entries));
            Assert.Throws<ProtocolException>(() => set.Replay(states));
        }
        var image = states.Values.First(s => s.Role == "image");
        states[image.ObjectId] = image with { Sha256 = new string('0', 64) };
        Assert.Equal("ANNOTATION_TARGET_STALE",
            Assert.Throws<ProtocolException>(() => ObjectState.ValidateSnapshot(states.Values)).Code);
        states.Remove(image.ObjectId);
        Assert.Equal("ANNOTATION_TARGET_MISSING",
            Assert.Throws<ProtocolException>(() => ObjectState.ValidateSnapshot(states.Values)).Code);
    }

    [Fact]
    public void ShardsRootsProofsAndCommitmentsMatchAllV4Vectors()
    {
        var proofs = Vectors(4, "merkle-v2").ToDictionary(x => x.GetProperty("id").GetString()!);
        var releases = Vectors(4, "commitment-v4").ToDictionary(x => x.GetProperty("id").GetString()!);
        Snapshot? previous = null;
        Snapshot? original = null;
        foreach (var vector in Vectors(4, "manifest-v4"))
        {
            var name = vector.GetProperty("id").GetString()!;
            var m = vector.GetProperty("manifest_object").Deserialize<Manifest>(CanonicalJson.Options)!;
            var shards = vector.GetProperty("case_shard_objects").EnumerateObject()
                .Select(f => f.Value.Deserialize<CaseShard>(CanonicalJson.Options)!).ToArray();
            var entries = shards.SelectMany(s => s.Entries).Reverse().ToArray();
            var restoring = name == "restore";
            var snap = Snapshot.Build(m.DatasetId, m.CommitId, m.ParentCommitId, m.ParentManifestDigest,
                m.ChangesetDigest, entries, restoring ? original : previous,
                restoredFrom: restoring ? (original!.Manifest.CommitId, original.Digest) : null);
            if (name == "root") original = snap;
            Assert.Equal(vector.GetProperty("expected_manifest_digest").GetString(), snap.Digest);
            Assert.Equal(vector.GetProperty("expected_merkle_root").GetString(), snap.Root);
            Assert.Equal(CanonicalJson.Bytes(m), CanonicalJson.Bytes(snap.Manifest));
            Assert.Equal(vector.GetProperty("reused_case_ids").GetArrayLength(), snap.ReusedCaseCount);
            foreach (var shard in snap.Shards)
            {
                var raw = vector.GetProperty("case_shard_objects").GetProperty(shard.CaseId);
                Assert.Equal(CanonicalJson.Bytes(raw), CanonicalJson.Bytes(shard));
            }
            foreach (var item in proofs[name].GetProperty("inclusion_proofs").EnumerateArray())
            {
                var proof = item.Deserialize<InclusionProof>(CanonicalJson.Options)!;
                Assert.Equal(CanonicalJson.Bytes(item), CanonicalJson.Bytes(snap.Prove(proof.ObjectId)));
                Assert.True(proof.Verify(snap.Root));
                var path = CaseProof.From(proof);
                var bytes = CanonicalJson.Bytes(snap.Shards[proof.ShardIndex]);
                Assert.True(path.Verify(bytes, snap.Root));
                Assert.False(path.Verify(bytes, new string('0', 64)));
                if (path.DatasetSiblings.Length > 0)
                {
                    var changed = path.DatasetSiblings.ToArray();
                    changed[0] = changed[0] with { Hash = new string('f', 64) };
                    Assert.False((path with { DatasetSiblings = changed }).Verify(bytes, snap.Root));
                }
                bytes[0] ^= 1;
                Assert.False(path.Verify(bytes, snap.Root));
                Assert.False((proof with { Entry = proof.Entry with { RelativePath = "tampered" } }).Verify(snap.Root));
                Assert.False((proof with { ShardIndex = proof.ShardIndex ^ 1 }).Verify(snap.Root));
                if (proof.DatasetSiblings.Length > 0)
                    Assert.False((proof with { DatasetSiblings = [] }).Verify(snap.Root));
            }
            if (releases.TryGetValue(name, out var release))
            {
                var pub = release.GetProperty("commitment_object").GetProperty("publisher").GetString()!;
                var commitment = snap.Commitment(pub);
                Assert.Equal(release.GetProperty("expected_commitment_digest").GetString(), commitment.Digest());
                Assert.Equal(release.GetProperty("chain_encoding").GetProperty("parentCommitId").GetString(),
                    ReleaseCommitment.Bytes32(m.ParentCommitId));
                Assert.Throws<ProtocolException>(() => (commitment with { MerkleSchemaVersion = "1.0" }).Digest());
            }
            previous = snap;
        }
    }

    [Fact]
    public void SubsetAndLegacyCommitmentDigestsMatch()
    {
        foreach (var v in Vectors(3, "subset-manifest-v1"))
        {
            var subset = v.GetProperty("subset_manifest_object").Deserialize<SubsetManifest>(CanonicalJson.Options)!;
            Assert.Equal(v.GetProperty("expected_subset_manifest_digest").GetString(), CanonicalJson.Digest(subset));
        }
        foreach (var v in Vectors(3, "commitment-v3"))
        {
            var commitment = v.GetProperty("commitment_object").Deserialize<ReleaseCommitment>(CanonicalJson.Options)!;
            Assert.Equal(v.GetProperty("expected_commitment_digest").GetString(), commitment.Digest());
        }
    }
}
