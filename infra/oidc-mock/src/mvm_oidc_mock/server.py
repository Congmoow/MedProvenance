"""HTTP server and PKCE/JWKS state machine for mvm-oidc-mock."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
import time
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from .config import MockUser, OidcMockConfig, assert_mock_env_allowed
from .jwt_rs256 import (
    JwtVerificationError,
    RsaKeyPair,
    b64url_encode,
    generate_rsa_keypair,
    sign_jwt_rs256,
    verify_jwt_rs256,
)


@dataclass
class _AuthCodeRecord:
    code: str
    client_id: str
    redirect_uri: str
    code_challenge: str
    user: MockUser
    nonce: str | None
    expires_at: float
    used: bool = False


class OidcMockState:
    """In-memory OIDC + PKCE S256 mock authority strictly limited to dev/test."""

    def __init__(
        self,
        config: OidcMockConfig,
        keypair: RsaKeyPair | None = None,
    ) -> None:
        assert_mock_env_allowed(config.env)
        self.config = config
        self.keypair = keypair or generate_rsa_keypair(bits=config.rsa_bits)
        self._lock = threading.Lock()
        self._codes: dict[str, _AuthCodeRecord] = {}

    def discovery_document(self) -> dict[str, Any]:
        iss = self.config.issuer.rstrip("/")
        return {
            "issuer": iss,
            "authorization_endpoint": f"{iss}/oauth/authorize",
            "token_endpoint": f"{iss}/oauth/token",
            "userinfo_endpoint": f"{iss}/oauth/userinfo",
            "jwks_uri": f"{iss}/.well-known/jwks.json",
            "response_types_supported": ["code"],
            "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["RS256"],
            "grant_types_supported": ["authorization_code", "dev_token"],
            "code_challenge_methods_supported": ["S256"],
            "scopes_supported": ["openid", "profile", "email"],
            "token_endpoint_auth_methods_supported": ["none"],
            "mvm_mock_env": self.config.env,
        }

    def jwks_document(self) -> dict[str, Any]:
        return {"keys": [self.keypair.to_public_jwk()]}

    def issue_authorization_code(
        self,
        *,
        client_id: str,
        redirect_uri: str,
        code_challenge: str,
        code_challenge_method: str,
        user_key: str = "researcher-1",
        nonce: str | None = None,
    ) -> str:
        if client_id != self.config.client_id:
            raise ValueError(f"unknown client_id: {client_id!r}")
        if not redirect_uri:
            raise ValueError("redirect_uri is required")
        if code_challenge_method != "S256":
            raise ValueError("only PKCE code_challenge_method=S256 is supported")
        if not code_challenge or len(code_challenge) < 32:
            raise ValueError("valid PKCE code_challenge is required")
        user = self.config.users.get(user_key)
        if user is None:
            raise ValueError(f"unknown dev user: {user_key!r}")

        code = secrets.token_urlsafe(32)
        record = _AuthCodeRecord(
            code=code,
            client_id=client_id,
            redirect_uri=redirect_uri,
            code_challenge=code_challenge,
            user=user,
            nonce=nonce,
            expires_at=time.time() + self.config.code_ttl_seconds,
        )
        with self._lock:
            self._codes[code] = record
        return code

    def _mint_tokens(self, user: MockUser, *, nonce: str | None = None) -> dict[str, Any]:
        now = int(time.time())
        exp = now + self.config.token_ttl_seconds
        base_claims: dict[str, Any] = {
            "iss": self.config.issuer.rstrip("/"),
            "sub": user.subject,
            "aud": self.config.audience,
            "iat": now,
            "nbf": now,
            "exp": exp,
            "jti": secrets.token_hex(16),
            "email": user.email,
            "name": user.name,
            "platform_role": user.platform_role,
        }
        access_claims = {**base_claims, "token_use": "access", "scope": "openid profile email"}
        id_claims = {**base_claims, "token_use": "id", "azp": self.config.client_id}
        if nonce:
            id_claims["nonce"] = nonce
        return {
            "token_type": "Bearer",
            "expires_in": self.config.token_ttl_seconds,
            "access_token": sign_jwt_rs256(access_claims, self.keypair),
            "id_token": sign_jwt_rs256(id_claims, self.keypair),
            "scope": "openid profile email",
        }

    def exchange_authorization_code(
        self,
        *,
        code: str,
        client_id: str,
        redirect_uri: str,
        code_verifier: str,
    ) -> dict[str, Any]:
        if not code or not code_verifier:
            raise ValueError("code and code_verifier are required")
        with self._lock:
            record = self._codes.get(code)
            if record is None:
                raise ValueError("invalid authorization code")
            if record.used:
                raise ValueError("authorization code already redeemed")
            if time.time() > record.expires_at:
                raise ValueError("authorization code expired")
            if record.client_id != client_id or record.redirect_uri != redirect_uri:
                raise ValueError("client_id or redirect_uri mismatch")
            computed = b64url_encode(hashlib.sha256(code_verifier.encode("ascii")).digest())
            if not hmac.compare_digest(computed, record.code_challenge):
                raise ValueError("PKCE code_verifier mismatch")
            record.used = True
        return self._mint_tokens(record.user, nonce=record.nonce)

    def issue_dev_token(self, user_key: str = "researcher-1") -> dict[str, Any]:
        assert_mock_env_allowed(self.config.env)
        user = self.config.users.get(user_key)
        if user is None:
            raise ValueError(f"unknown dev user: {user_key!r}")
        return self._mint_tokens(user)

    def verify_bearer_token(self, token: str) -> dict[str, Any]:
        return verify_jwt_rs256(
            token,
            self.jwks_document(),
            expected_issuer=self.config.issuer.rstrip("/"),
            expected_audience=self.config.audience,
        )


def _append_query_params(url: str, extra: dict[str, str]) -> str:
    parsed = urlparse(url)
    existing = parse_qs(parsed.query, keep_blank_values=True)
    for k, v in extra.items():
        existing[k] = [v]
    new_query = urlencode(existing, doseq=True)
    return urlunparse(parsed._replace(query=new_query))


def create_oidc_mock_server(
    config: OidcMockConfig,
    keypair: RsaKeyPair | None = None,
) -> tuple[ThreadingHTTPServer, OidcMockState]:
    """Create a ThreadingHTTPServer bound to config.host:config.port."""
    assert_mock_env_allowed(config.env)
    state = OidcMockState(config=config, keypair=keypair)

    class OidcRequestHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            params = {k: v[0] for k, v in parse_qs(parsed.query).items() if v}

            if path == "/healthz":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "status": "ok",
                        "env": state.config.env,
                        "issuer": state.config.issuer,
                        "kid": state.keypair.kid,
                    },
                )
                return

            if path == "/.well-known/openid-configuration":
                self._send_json(HTTPStatus.OK, state.discovery_document())
                return

            if path == "/.well-known/jwks.json":
                self._send_json(HTTPStatus.OK, state.jwks_document())
                return

            if path == "/oauth/authorize":
                if params.get("response_type") != "code":
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {
                            "error": "unsupported_response_type",
                            "error_description": "expected code",
                        },
                    )
                    return
                try:
                    code = state.issue_authorization_code(
                        client_id=params.get("client_id", ""),
                        redirect_uri=params.get("redirect_uri", ""),
                        code_challenge=params.get("code_challenge", ""),
                        code_challenge_method=params.get("code_challenge_method", ""),
                        user_key=params.get("dev_user", "researcher-1"),
                        nonce=params.get("nonce"),
                    )
                except ValueError as exc:
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"error": "invalid_request", "error_description": str(exc)},
                    )
                    return

                if params.get("format") == "json":
                    self._send_json(
                        HTTPStatus.OK,
                        {"code": code, "state": params.get("state")},
                    )
                    return

                redirect_params = {"code": code}
                if "state" in params:
                    redirect_params["state"] = params["state"]
                location = _append_query_params(params["redirect_uri"], redirect_params)
                self.send_response(HTTPStatus.FOUND)
                self.send_header("Location", location)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return

            if path == "/oauth/userinfo":
                auth = self.headers.get("Authorization", "")
                if not auth.startswith("Bearer "):
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "invalid_token"})
                    return
                token = auth[len("Bearer "):].strip()
                try:
                    claims = state.verify_bearer_token(token)
                except JwtVerificationError as exc:
                    self._send_json(
                        HTTPStatus.UNAUTHORIZED,
                        {"error": "invalid_token", "error_description": str(exc)},
                    )
                    return
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "sub": claims["sub"],
                        "email": claims.get("email"),
                        "name": claims.get("name"),
                        "platform_role": claims.get("platform_role"),
                    },
                )
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path != "/oauth/token":
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
                return

            content_len = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(content_len).decode("utf-8") if content_len > 0 else ""
            content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()

            try:
                if content_type == "application/json":
                    form = json.loads(raw_body or "{}")
                    if not isinstance(form, dict):
                        raise ValueError("JSON body must be an object")
                else:
                    form = {k: v[0] for k, v in parse_qs(raw_body).items() if v}
            except Exception as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "invalid_request", "error_description": str(exc)},
                )
                return

            grant_type = form.get("grant_type")
            try:
                if grant_type == "authorization_code":
                    tokens = state.exchange_authorization_code(
                        code=str(form.get("code", "")),
                        client_id=str(form.get("client_id", "")),
                        redirect_uri=str(form.get("redirect_uri", "")),
                        code_verifier=str(form.get("code_verifier", "")),
                    )
                elif grant_type == "dev_token":
                    tokens = state.issue_dev_token(
                        user_key=str(form.get("dev_user", "researcher-1")),
                    )
                else:
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"error": "unsupported_grant_type"},
                    )
                    return
            except ValueError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "invalid_grant", "error_description": str(exc)},
                )
                return

            self._send_json(HTTPStatus.OK, tokens)

    server = ThreadingHTTPServer((config.host, config.port), OidcRequestHandler)
    return server, state
