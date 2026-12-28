#:project ../../apps/desktop/MedProvenance.Desktop/MedProvenance.Desktop.csproj
#:property PublishAot=false
#:property JsonSerializerIsReflectionEnabledByDefault=true
using System.Text.Json;
using MedProvenance.Desktop.Services;
using MedProvenance.HashInterop;

using var api = new PortalClient(args[0]);
using var timeout = new CancellationTokenSource(TimeSpan.FromMinutes(6));
var ct=timeout.Token;
_ = await api.ConnectAsync("steward-1",ct);
var dataset=Guid.Parse(args[1]);
var files=await LocalCatalog.ScanAsync(args[2],new ManagedStreamingHashEngine(),ct);
if (files.Length!=1001) throw new Exception("目录过滤或扫描数量错误。");
var single = new[] { files[0] };
var plan=new ImportPlan();
var first=await LocalCatalog.ImportAsync(api,dataset,single,plan,null,ct);
var replay=await LocalCatalog.ImportAsync(api,dataset,single,plan,null,ct);
if(first.Single().Value.ObjectId != replay.Single().Value.ObjectId)
    throw new Exception("上传响应丢失后重试产生了另一个逻辑对象。");
using var cancelled=new CancellationTokenSource();
cancelled.Cancel();
try
{
    await LocalCatalog.ImportAsync(api,dataset,files,new ImportPlan(),null,cancelled.Token);
    throw new Exception("未响应取消。");
}
catch (OperationCanceledException) { }
var bulk=await LocalCatalog.ImportAsync(api,dataset,files,new ImportPlan(),null,ct);
if (bulk.Count!=1001 || bulk.Values.Select(x=>x.ObjectId).Distinct().Count()!=1001)
    throw new Exception("批量分片未完整登记。");
Console.WriteLine("桌面端扫描、重试、取消和千项分片登记通过");
