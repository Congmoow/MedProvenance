#:project ../../src/MedProvenance.HashInterop/MedProvenance.HashInterop.csproj
#:property PublishAot=false
#:property JsonSerializerIsReflectionEnabledByDefault=true
using System.Text;
using System.Text.Json;
using MedProvenance.HashInterop;
using MedProvenance.Protocol;

// 只生成协议元数据，文件字节另由真实取件用例计量。
var hasher=HashEngines.Configured();
var dataset=Guid.Parse("01800000-0000-7000-8000-000000000010");
var first=Guid.Parse("01800000-0000-7000-8000-000000000011");
var second=Guid.Parse("01800000-0000-7000-8000-000000000012");
var meta=hasher.Sha256("{}"u8);
var files=Enumerable.Range(1,100000).Select(i=>
{
    var id=Guid.Parse($"01800000-0000-7000-8000-{i:x12}");
    var code=$"case-{(i-1)%111:D3}";
    var sha=hasher.Sha256(Encoding.UTF8.GetBytes($"synthetic:{i}"));
    return new ManifestEntry(id,code,"other","OTHER",$"{code}/{i:D6}.bin",0,sha,meta,null);
}).ToArray();
var before=Snapshot.Build(dataset,first,null,null,meta,files,hasher:hasher);
var firstCase=before.Shards.Single(x=>x.CaseId==files[0].CaseId);
var proof=before.Prove(files[0].ObjectId);
var whole=CaseProof.From(proof);
var raw=CanonicalJson.Bytes(firstCase);
if(!hasher.Verify(proof,before.Root) || !whole.Verify(raw,before.Root,hasher))
    throw new InvalidDataException("包含证明与初始根不一致。");
var upper=32*proof.DatasetSiblings.Length;
var lower=32*proof.CaseSiblings.Length;
if(upper!=224||upper+lower!=544)throw new InvalidDataException("路径字节数与固定的合成规模不符。");
files[0]=files[0] with {RelativePath="changed/000001.bin"};
var after=Snapshot.Build(dataset,second,first,before.Digest,meta,files,before,hasher);
var replay=Snapshot.Build(dataset,second,first,before.Digest,meta,files);
if(after.ReusedCaseCount!=110||after.Root==before.Root||after.Digest!=replay.Digest||after.Root!=replay.Root)
    throw new InvalidDataException("复用结果与独立全量构建不一致。");
Console.WriteLine(JsonSerializer.Serialize(new
{
    synthetic=true,engine=hasher.EngineName,objects=files.Length,cases=before.Shards.Length,
    selected_case_entries=firstCase.Entries.Length,reused_cases=after.ReusedCaseCount,
    object_siblings_bytes=upper+lower,case_siblings_bytes=upper,object_proof_jcs_bytes=CanonicalJson.Bytes(proof).Length,
    case_proof_jcs_bytes=CanonicalJson.Bytes(whole).Length,shard_bytes=raw.Length,
    file_bytes_read=0,manifest=after.Digest,root=after.Root
}));
