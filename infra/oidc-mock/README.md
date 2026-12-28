# `infra/oidc-mock` — Dev/Test-Only OIDC & JWKS Mock Provider

Lightweight, zero-external-dependency Python 3.10+ OIDC Identity Provider for `MVM_ENV=dev` and `MVM_ENV=test`.

## Security Guard

- **Refuses to start unless `MVM_ENV` is explicitly `dev` or `test`.** Any unset, `research`, or `prod` value fails immediately with exit code 1.
- Generates an ephemeral 2048-bit RSA (`RS256`) signing keypair at process startup (zero private keys committed to Git).
- Enforces PKCE `S256` verification and single-use authorization code redemption on `grant_type=authorization_code`.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/healthz` | Liveness check |
| `GET` | `/.well-known/openid-configuration` | OIDC Discovery metadata |
| `GET` | `/.well-known/jwks.json` | RSA-2048 public JWKS (`RS256`) |
| `GET` | `/oauth/authorize` | Authorization Code + PKCE (`S256`) issuance |
| `POST` | `/oauth/token` | `authorization_code` (PKCE verified) and `dev_token` grants |
| `GET` | `/oauth/userinfo` | Bearer JWT verification and user profile claims |

## Local Run & Test

```powershell
$env:MVM_ENV = 'dev'
$env:PYTHONPATH = 'infra/oidc-mock/src'
.venv/Scripts/python.exe -m mvm_oidc_mock

# Run unit + HTTP smoke tests
.venv/Scripts/python.exe -I -B -X utf8 -m unittest discover -s infra/oidc-mock/tests -v
```
