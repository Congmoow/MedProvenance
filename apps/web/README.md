# `apps/web` — Next.js Frontend Skeleton

Day-1 frontend workspace aligned with the authoritative OpenAPI 3.1 contract (`docs/contracts/openapi.yaml`).

## Architecture Boundaries

- **No `viem` / browser wallet dependency:** per `docs/02-system-overall-design.md` §4.3 & §11, all blockchain releases use the backend institutional signing service (`MedProvenance.Signer`); the browser never signs or submits Besu transactions directly.
- **Authenticated OIDC PKCE (`S256`):** browser fetches OIDC endpoints from `GET /api/v1/auth/configuration` (backed by `infra/oidc-mock` in `dev`/`test`).
- **Authorized Imaging Proxy:** OHIF (DICOM) and NiiVue (NIfTI) retrieve imaging bytes strictly through signed/authorized API proxy URLs from `GET /api/v1/datasets/{dataset_id}/commits/{commit_id}/objects/{object_id}/viewer`, never connecting directly to Orthanc or MinIO.

## OpenAPI Type Generation & Contract Mock

Generate strict TypeScript API types directly from `docs/contracts/openapi.yaml`:

```powershell
cd apps/web
npm install
npm run openapi:types
```

Start a local contract-driven mock API server (Prism) from `docs/contracts/openapi.yaml` for parallel UI development:

```powershell
cd apps/web
npm run mock:api
# Mock API listens on http://127.0.0.1:4010/api/v1
```
