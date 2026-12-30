#:project ../../apps/desktop/MedProvenance.Desktop/MedProvenance.Desktop.csproj
#:property PublishAot=false
#:property JsonSerializerIsReflectionEnabledByDefault=true
using MedProvenance.Desktop.ViewModels;

using var vm = new MainWindowViewModel
{
    EvidenceDirectory=args[0],
    LocalImages=args[1],
    AnchorPin=args[2],
    TrustPath=args[3],
    TrustPin=args[4],
    FullScope=args[5]=="FULL"
};
await vm.VerifyOfflineCommand.ExecuteAsync(null);
if (!vm.VerifyDetails.StartsWith(args[6]+" ",StringComparison.Ordinal))
    throw new InvalidOperationException("离线核验结果不符 "+vm.Status+" "+vm.VerifyDetails);
Console.WriteLine($"{args[5]} {args[6]}");
