namespace MedProvenance.Signer;

public sealed class SigningOptions
{
    public int Port { get; set; }
    public bool EnableTestNonceRecovery { get; set; }
    public string Certificate { get; set; } = "";
    public string CertificatePassword { get; set; } = "";
    public string ClientPin { get; set; } = "";
    public string KeyStore { get; set; } = "";
    public string KeyPassword { get; set; } = "";
    public string Journal { get; set; } = "";
    public string SchemaPath { get; set; } = "";
    public string SealKey { get; set; } = "";
    public string ReadConnection { get; set; } = "";
}
