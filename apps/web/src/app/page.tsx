export default function HomePage() {
  return (
    <main style={{ maxWidth: 840, margin: "0 auto" }}>
      <h1>MedProvenance Web Review &amp; Imaging Portal</h1>
      <p>
        Greenfield Stage 1 skeleton aligned with OpenAPI 3.1 (59 paths / 69 operations) and
        Manifest v4 + CaseShard v1 + Merkle v2.
      </p>
      <ul>
        <li>Zero browser wallet / viem dependency — institutional release anchoring runs exclusively on backend Signer.</li>
        <li>Authenticated OIDC PKCE (S256) and authorized OHIF / NiiVue imaging proxy boundaries.</li>
      </ul>
    </main>
  );
}
