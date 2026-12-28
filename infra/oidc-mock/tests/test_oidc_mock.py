"""Unit and HTTP smoke tests for services/oidc-mock (JWKS, PKCE S256, env guard)."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mvm_oidc_mock.config import OidcMockConfig, assert_mock_env_allowed  # noqa: E402
from mvm_oidc_mock.jwt_rs256 import (  # noqa: E402
    JwtVerificationError,
    b64url_encode,
    generate_rsa_keypair,
    verify_jwt_rs256,
)
from mvm_oidc_mock.server import create_oidc_mock_server  # noqa: E402


def _http_json(
    url: str,
    *,
    method: str = "GET",
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict]:
    req = Request(url, data=body, method=method, headers=headers or {})
    try:
        with urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


class TestOidcMockEnvGuard(unittest.TestCase):
    def test_refuses_prod_research_and_unset(self) -> None:
        for bad_env in (None, "", "prod", "production", "research", "staging"):
            with self.assertRaises(RuntimeError):
                assert_mock_env_allowed(bad_env)

    def test_allows_dev_and_test(self) -> None:
        self.assertEqual(assert_mock_env_allowed("dev"), "dev")
        self.assertEqual(assert_mock_env_allowed("TEST"), "test")

    def test_from_env_refuses_prod(self) -> None:
        old = os.environ.get("MVM_ENV")
        try:
            os.environ["MVM_ENV"] = "prod"
            with self.assertRaises(RuntimeError):
                OidcMockConfig.from_env()
        finally:
            if old is None:
                os.environ.pop("MVM_ENV", None)
            else:
                os.environ["MVM_ENV"] = old


class TestOidcMockHttpAndJwks(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.keypair = generate_rsa_keypair(bits=2048)
        initial_cfg = OidcMockConfig(
            env="test",
            host="127.0.0.1",
            port=0,
            issuer="http://127.0.0.1:0",
            audience="mvm-platform",
            client_id="mvm-web-test",
        )
        cls.server, cls.state = create_oidc_mock_server(initial_cfg, keypair=cls.keypair)
        cls.port = cls.server.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.state.config = OidcMockConfig(
            env="test",
            host="127.0.0.1",
            port=cls.port,
            issuer=cls.base_url,
            audience="mvm-platform",
            client_id="mvm-web-test",
        )
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def test_discovery_and_jwks(self) -> None:
        status, health = _http_json(f"{self.base_url}/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(health["status"], "ok")
        self.assertEqual(health["env"], "test")

        status, disc = _http_json(f"{self.base_url}/.well-known/openid-configuration")
        self.assertEqual(status, 200)
        self.assertEqual(disc["issuer"], self.base_url)
        self.assertEqual(disc["jwks_uri"], f"{self.base_url}/.well-known/jwks.json")
        self.assertIn("S256", disc["code_challenge_methods_supported"])
        self.assertEqual(disc["id_token_signing_alg_values_supported"], ["RS256"])

        status, jwks = _http_json(disc["jwks_uri"])
        self.assertEqual(status, 200)
        self.assertEqual(len(jwks["keys"]), 1)
        jwk = jwks["keys"][0]
        self.assertEqual(jwk["kty"], "RSA")
        self.assertEqual(jwk["alg"], "RS256")
        self.assertEqual(jwk["use"], "sig")
        self.assertEqual(jwk["kid"], self.keypair.kid)

    def test_pkce_s256_authorization_code_flow_and_negative_cases(self) -> None:
        verifier = "test-pkce-verifier-with-sufficient-entropy-0123456789"
        challenge = b64url_encode(hashlib.sha256(verifier.encode("ascii")).digest())
        redirect_uri = "http://127.0.0.1:3000/auth/callback"

        query = urlencode(
            {
                "response_type": "code",
                "client_id": "mvm-web-test",
                "redirect_uri": redirect_uri,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": "csrf-xyz",
                "nonce": "nonce-123",
                "dev_user": "steward-1",
                "format": "json",
            }
        )
        status, auth_resp = _http_json(f"{self.base_url}/oauth/authorize?{query}")
        self.assertEqual(status, 200)
        code = auth_resp["code"]
        self.assertEqual(auth_resp["state"], "csrf-xyz")

        # Negative: wrong PKCE verifier must be rejected without consuming code
        bad_body = urlencode(
            {
                "grant_type": "authorization_code",
                "code": code,
                "client_id": "mvm-web-test",
                "redirect_uri": redirect_uri,
                "code_verifier": "wrong-verifier-value",
            }
        ).encode("utf-8")
        status, err_resp = _http_json(
            f"{self.base_url}/oauth/token",
            method="POST",
            body=bad_body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        self.assertEqual(status, 400)
        self.assertEqual(err_resp["error"], "invalid_grant")

        # Positive: valid PKCE verifier yields RS256 access_token + id_token
        good_body = urlencode(
            {
                "grant_type": "authorization_code",
                "code": code,
                "client_id": "mvm-web-test",
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
            }
        ).encode("utf-8")
        status, token_resp = _http_json(
            f"{self.base_url}/oauth/token",
            method="POST",
            body=good_body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(token_resp["token_type"], "Bearer")

        # Negative: authorization code replay must fail
        status, replay_resp = _http_json(
            f"{self.base_url}/oauth/token",
            method="POST",
            body=good_body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        self.assertEqual(status, 400)
        self.assertEqual(replay_resp["error"], "invalid_grant")

        # Verify RS256 signature and claims against published JWKS
        _, jwks = _http_json(f"{self.base_url}/.well-known/jwks.json")
        access_claims = verify_jwt_rs256(
            token_resp["access_token"],
            jwks,
            expected_issuer=self.base_url,
            expected_audience="mvm-platform",
        )
        self.assertEqual(access_claims["sub"], "dev-oidc-sub-steward-1")
        self.assertEqual(access_claims["platform_role"], "DATA_STEWARD")

        id_claims = verify_jwt_rs256(
            token_resp["id_token"],
            jwks,
            expected_issuer=self.base_url,
            expected_audience="mvm-platform",
        )
        self.assertEqual(id_claims["nonce"], "nonce-123")

        # Negative: tampered token payload must fail signature verification
        hdr, pay, sig = token_resp["access_token"].split(".")
        tampered_claims = dict(access_claims, platform_role="SYS_ADMIN")
        tampered_pay = b64url_encode(json.dumps(tampered_claims).encode("utf-8"))
        tampered_token = f"{hdr}.{tampered_pay}.{sig}"
        with self.assertRaises(JwtVerificationError):
            verify_jwt_rs256(
                tampered_token,
                jwks,
                expected_issuer=self.base_url,
                expected_audience="mvm-platform",
            )

        # Userinfo accepts valid token and rejects tampered token
        status, userinfo = _http_json(
            f"{self.base_url}/oauth/userinfo",
            headers={"Authorization": f"Bearer {token_resp['access_token']}"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(userinfo["platform_role"], "DATA_STEWARD")

        status, _ = _http_json(
            f"{self.base_url}/oauth/userinfo",
            headers={"Authorization": f"Bearer {tampered_token}"},
        )
        self.assertEqual(status, 401)

    def test_dev_token_grant_covers_all_platform_roles(self) -> None:
        _, jwks = _http_json(f"{self.base_url}/.well-known/jwks.json")
        expected = {
            "researcher-1": "RESEARCHER",
            "steward-1": "DATA_STEWARD",
            "reviewer-1": "REVIEWER",
            "sysadmin-1": "SYS_ADMIN",
        }
        for user_key, role in expected.items():
            body = json.dumps({"grant_type": "dev_token", "dev_user": user_key}).encode("utf-8")
            status, resp = _http_json(
                f"{self.base_url}/oauth/token",
                method="POST",
                body=body,
                headers={"Content-Type": "application/json"},
            )
            self.assertEqual(status, 200)
            claims = verify_jwt_rs256(
                resp["access_token"],
                jwks,
                expected_issuer=self.base_url,
                expected_audience="mvm-platform",
            )
            self.assertEqual(claims["platform_role"], role)


if __name__ == "__main__":
    unittest.main()
