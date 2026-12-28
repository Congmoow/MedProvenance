using CommunityToolkit.Mvvm.ComponentModel;
using MedProvenance.Protocol;

namespace MedProvenance.Desktop.ViewModels;

public sealed partial class MainWindowViewModel : ObservableObject
{
    [ObservableProperty]
    private string _title = "MedProvenance Desktop Workbench";

    [ObservableProperty]
    private string _protocolBanner =
        $"Manifest v{ProtocolConstants.ManifestV4SchemaVersion} + CaseShard v{ProtocolConstants.CaseShardSchemaVersion} + Merkle v{ProtocolConstants.MerkleV2SchemaVersion} (Greenfield Stage 1A Skeleton)";
}
