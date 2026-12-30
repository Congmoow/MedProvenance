using System.Text;
using System.Text.Json;
using MedProvenance.HashInterop;
using MedProvenance.Protocol;
using Xunit;
using static MedProvenance.Protocol.Tests.FrozenVersionTests;

namespace MedProvenance.Protocol.Tests;

public sealed class NativeEngineTests
{
    private static string? PathToLibrary => Environment.GetEnvironmentVariable("MVM_HASH_LIBRARY");
    private sealed class NativeFactAttribute : FactAttribute
    {
        public NativeFactAttribute()
        {
            if (string.IsNullOrWhiteSpace(PathToLibrary)) Skip = "未指定 MVM_HASH_LIBRARY，原生向量由 Stage 2 脚本执行。";
        }
    }
    private static RustHashEngine Rust() => Assert.IsType<RustHashEngine>(HashEngines.Create("native", PathToLibrary));

    [Fact]
    public void MissingLibraryRespectsTheChosenMode()
    {
        var missing = Path.Combine(Path.GetTempPath(), Guid.NewGuid() + ".dll");
        Assert.IsType<ManagedStreamingHashEngine>(HashEngines.Create("auto", missing));
        Assert.IsType<ManagedStreamingHashEngine>(HashEngines.Create("managed", missing));
        Assert.Throws<DllNotFoundException>(() => HashEngines.Create("native", missing));
        Assert.Throws<ArgumentException>(() => HashEngines.Create("invalid", null));
    }

    [NativeFact]
    public void CanonicalBytesAndRejectedInputsAgree()
    {
        var rust = Rust();
        var managed = new ManagedStreamingHashEngine();
        Assert.Equal(managed.Sha256([]), rust.Sha256([]));
        Assert.Equal(managed.Sha256([0, 255, 0, 1]), rust.Sha256([0, 255, 0, 1]));
        foreach (var engine in new IHashEngine[] { managed, rust })
        {
            using var stream = new StreamingDigest(engine);
            stream.Add([0, 255]);
            stream.Add([]);
            stream.Add([0, 1]);
            Assert.Equal(engine.Sha256([0, 255, 0, 1]), stream.Finish());
            Assert.Throws<ObjectDisposedException>(() => stream.Add([1]));
        }
        foreach (var value in new[]{"""{"\ue000":1,"😀":2,"检查":"\n\tü"}""",
            """[true,0,9007199254740991,-9007199254740991,null]"""})
        {
            var data = Encoding.UTF8.GetBytes(value);
            var canonical = managed.Canonicalize(data);
            for (var i = 0; i < 100; i++) Assert.Equal(canonical, rust.Canonicalize(data));
            Assert.Equal(ProtocolConstants.Sha256Hex(canonical), rust.Digest(JsonSerializer.Deserialize<JsonElement>(data)));
        }
        foreach (var invalid in new[] { """{"a":1,"a":2}""", """{"x":{"a":0,"a":1}}""", "1.25", "9007199254740992", "null false" })
        {
            var data = Encoding.UTF8.GetBytes(invalid);
            Assert.NotNull(Record.Exception(() => managed.Canonicalize(data)));
            Assert.Throws<ProtocolException>(() => rust.Canonicalize(data));
        }
        Assert.Throws<ProtocolException>(() => rust.Canonicalize([0xff, 0x80]));
    }

    [NativeFact]
    public async Task UnicodeLongPathStreamingAndCancellation()
    {
        var engine = Rust();
        var dir = Directory.CreateTempSubdirectory("mvm-hash-");
        try
        {
            var folder = Directory.CreateDirectory(Path.Combine(dir.FullName, new string('a', 105), new string('b', 110), "合成检查"));
            var path = Path.Combine(folder.FullName, "input.bin");
            if (OperatingSystem.IsWindows()) Assert.True(path.Length > 260);
            var bytes = new byte[65536 * 4 + 3];
            new Random(810).NextBytes(bytes);
            await File.WriteAllBytesAsync(path, bytes);
            var managed = await new ManagedStreamingHashEngine().HashFileSha256Async(path);
            Assert.Equal(managed, await engine.HashFileSha256Async(path));
            using var source = new CancellationTokenSource();
            var repeated = await Task.WhenAll(Enumerable.Range(0, 16).Select(_ => engine.HashFileSha256Async(path, source.Token)));
            Assert.All(repeated, x => Assert.Equal(managed, x));
            Assert.True(engine.MeasureFile(path).HashNanoseconds > 0);
            source.Cancel();
            await Assert.ThrowsAnyAsync<OperationCanceledException>(() => engine.HashFileSha256Async(path, source.Token));
            await Assert.ThrowsAsync<IOException>(() => engine.HashFileSha256Async(path + ".missing"));
        }
        finally { dir.Delete(true); }
    }

    [NativeFact]
    public void BuildersReleaseOnceAndRejectReusedOrDuplicateInputs()
    {
        var rust = Rust();
        foreach (var vector in Vectors(1, "merkle-v1"))
        {
            using var entries = rust.NewTree();
            using var cached = rust.NewTree();
            foreach (var element in vector.GetProperty("entries").EnumerateArray().Reverse())
            {
                var leaf = entries.Push(CanonicalJson.Bytes(element));
                Assert.Equal(MerkleTree.Leaf(element), leaf);
                cached.PushHash(element.GetProperty("object_id").GetString()!, leaf);
            }
            var result = entries.Finish();
            Assert.Equal(vector.GetProperty("expected_root").GetString(), result.Root);
            Assert.Equal(result, cached.Finish());
            Assert.Throws<InvalidOperationException>(() => entries.Finish());
            entries.Dispose();
            entries.Dispose();
            Assert.Throws<ObjectDisposedException>(() => entries.PushHash("ok", new byte[32]));
        }
        using var tree = rust.NewTree();
        Assert.Throws<ArgumentException>(() => tree.PushHash("id", new byte[31]));
        Assert.Throws<ProtocolException>(() => tree.Push("{}"u8));
        tree.PushHash("same", new byte[32]);
        tree.PushHash("same", new byte[32]);
        Assert.Equal("DUPLICATE_OBJECT_ID", Assert.Throws<ProtocolException>(() => tree.Finish()).Code);
    }

    [NativeFact]
    public void NativeAndManagedAgreeForFrozenVersionsAndProofs()
    {
        var native = Rust();
        foreach (var v in Vectors(3, "manifest-v3"))
        {
            var m = v.GetProperty("manifest_object").Deserialize<FlatManifest>(CanonicalJson.Options)!;
            Assert.Equal(v.GetProperty("expected_manifest_digest").GetString(), native.Digest(m));
            Assert.Equal(v.GetProperty("expected_merkle_root").GetString(), native.CaseRoot(m.Files));
        }
        foreach (var v in Vectors(4, "manifest-v4"))
        {
            var m = v.GetProperty("manifest_object").Deserialize<Manifest>(CanonicalJson.Options)!;
            var items = v.GetProperty("case_shard_objects").EnumerateObject().SelectMany(s =>
                s.Value.Deserialize<CaseShard>(CanonicalJson.Options)!.Entries).ToArray();
            var result = Snapshot.Build(m.DatasetId, m.CommitId, m.ParentCommitId, m.ParentManifestDigest, m.ChangesetDigest,
                items.Reverse(), hasher: native);
            Assert.Equal(v.GetProperty("expected_manifest_digest").GetString(), result.Digest);
            Assert.Equal(v.GetProperty("expected_merkle_root").GetString(), result.Root);
            Assert.Equal(CanonicalJson.Bytes(m), native.Canonicalize(JsonSerializer.SerializeToUtf8Bytes(result.Manifest, CanonicalJson.Options)));
        }
        foreach (var v in Vectors(4, "merkle-v2"))
        {
            var root = v.GetProperty("expected_merkle_root").GetString()!;
            foreach (var item in v.GetProperty("inclusion_proofs").EnumerateArray())
            {
                var proof = item.Deserialize<InclusionProof>(CanonicalJson.Options)!;
                Assert.True(native.Verify(proof, root));
                foreach (var change in new[]{proof with {LeafIndex= -1},proof with {ShardIndex=proof.CaseShardCount},
                    proof with{CaseId="inconsistent"},proof with{Entry=proof.Entry with {SizeBytes=proof.Entry.SizeBytes+1}},
                    proof with{CaseShardRef=proof.CaseShardRef with{CaseManifestDigest=new string('0',64)}}})
                {
                    Assert.False(change.Verify(root));
                    Assert.False(native.Verify(change, root));
                }
            }
        }
    }

    [NativeFact]
    public void IncrementalRecipesAgreeBeforeAndAfter()
    {
        var engine = Rust();
        static ManifestEntry Make(int i) => new(Guid.Parse($"{Math.Max(1, 2 * (i + 1)):x32}"), "CASE001", "image", "OTHER",
            i < 0 ? "CASE001/-00001.bin" : $"CASE001/{i:D6}.bin", 1024,
            ProtocolConstants.Sha256Hex(Encoding.UTF8.GetBytes($"file:{i}")), ProtocolConstants.Sha256Hex("{}"u8), null);
        foreach (var v in Fixture("l0-v1", "merkle-incremental-v1.json"))
        {
            int[] List(string name) => v.TryGetProperty(name, out var a) ? a.Deserialize<int[]>()! : [];
            var count = v.GetProperty("initial_count").GetInt32();
            var current = Enumerable.Range(0, count).ToDictionary(i => i, Make);
            void Check(string key)
            {
                var entries = current.Values.OrderBy(e => e.ObjectId).ToArray();
                var expected = v.GetProperty(key).GetString();
                Assert.Equal(expected, MerkleTree.Root(entries));
                Assert.Equal(expected, engine.CaseRoot(entries));
            }
            Check("before_root");
            foreach (var i in List("delete_indices")) current.Remove(i);
            foreach (var i in List("replace_indices")) current[i] = Make(i) with { RelativePath = $"changed/{i:D6}.bin" };
            if (v.TryGetProperty("append_count", out var n))
                foreach (var i in Enumerable.Range(count, n.GetInt32())) current[i] = Make(i);
            if (v.TryGetProperty("insert_at_front", out var front) && front.GetBoolean()) current[-1] = Make(-1);
            Check("after_root");
        }
    }
}
