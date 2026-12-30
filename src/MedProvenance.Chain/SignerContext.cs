using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using MedProvenance.Protocol;

namespace MedProvenance.Chain;

public static class SignerContext
{
    public static string Digest(Deployment deployment, Guid anchor, string commitment) => CanonicalJson.Digest(new
    {
        anchor_id = anchor,
        commitment_digest = commitment,
        network_id = deployment.Root.NetworkId,
        deployment.Root.ContractAddress,
        publisher = deployment.Publisher.Address,
        signer_key_id = deployment.Publisher.KeyId,
        trust_profile_digest = deployment.RootDigest,
        contract_profile_digest = deployment.ProfileDigest
    });

    public static bool Matches(X509Certificate2? certificate, string pin) =>
        certificate != null && certificate.NotBefore.ToUniversalTime() <= DateTime.UtcNow
        && certificate.NotAfter.ToUniversalTime() > DateTime.UtcNow
        && certificate.GetCertHashString(HashAlgorithmName.SHA256).Equals(pin, StringComparison.OrdinalIgnoreCase);
}
