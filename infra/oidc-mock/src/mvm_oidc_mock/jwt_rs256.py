"""Pure-stdlib RS256 (PKCS#1 v1.5 + SHA-256) JWT signing, JWKS export, and verification."""

from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import hmac
import json
import math
import secrets
import time
from typing import Any


# RFC 8017 Section 9.2 Notes 1 DER DigestInfo prefix for SHA-256
_SHA256_DIGEST_INFO_PREFIX = bytes.fromhex(
    "3031300d060960864801650304020105000420"
)

_SMALL_PRIMES = (
    3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53, 59, 61, 67,
    71, 73, 79, 83, 89, 97, 101, 103, 107, 109, 113, 127, 131, 137, 139,
    149, 151, 157, 163, 167, 173, 179, 181, 191, 193, 197, 199, 211, 223,
    227, 229, 233, 239, 241, 251, 257, 263, 269, 271, 277, 281, 283, 293,
    307, 311, 313, 317, 331, 337, 347, 349, 353, 359, 367, 373, 379, 383,
    389, 397, 401, 409, 419, 421, 431, 433, 439, 443, 449, 457, 461, 463,
    467, 479, 487, 491, 499, 503, 509, 521, 523, 541,
)


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(text: str) -> bytes:
    padding = "=" * ((4 - len(text) % 4) % 4)
    return base64.urlsafe_b64decode((text + padding).encode("ascii"))


def int_to_b64url(value: int) -> str:
    byte_len = max(1, (value.bit_length() + 7) // 8)
    return b64url_encode(value.to_bytes(byte_len, "big"))


def b64url_to_int(text: str) -> int:
    return int.from_bytes(b64url_decode(text), "big")


def _is_probable_prime(n: int, rounds: int = 32) -> bool:
    if n < 2:
        return False
    for p in _SMALL_PRIMES:
        if n == p:
            return True
        if n % p == 0:
            return False
    d = n - 1
    s = 0
    while d % 2 == 0:
        d //= 2
        s += 1
    for _ in range(rounds):
        a = secrets.randbelow(n - 3) + 2
        x = pow(a, d, n)
        if x == 1 or x == n - 1:
            continue
        for _ in range(s - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _generate_prime(bits: int) -> int:
    while True:
        candidate = secrets.randbits(bits) | (1 << (bits - 1)) | (1 << (bits - 2)) | 1
        if _is_probable_prime(candidate):
            return candidate


@dataclass(frozen=True)
class RsaKeyPair:
    kid: str
    n: int
    e: int
    d: int

    @property
    def modulus_bytes(self) -> int:
        return (self.n.bit_length() + 7) // 8

    def to_public_jwk(self) -> dict[str, str]:
        return {
            "kty": "RSA",
            "use": "sig",
            "alg": "RS256",
            "kid": self.kid,
            "n": int_to_b64url(self.n),
            "e": int_to_b64url(self.e),
        }


def generate_rsa_keypair(bits: int = 2048, e: int = 65537) -> RsaKeyPair:
    """Generate an ephemeral RSA keypair for dev/test RS256 signing."""
    if bits < 1024 or bits % 2 != 0:
        raise ValueError("RSA key size must be an even integer >= 1024")
    half = bits // 2
    while True:
        p = _generate_prime(half)
        q = _generate_prime(half)
        if p == q:
            continue
        phi = (p - 1) * (q - 1)
        if math.gcd(e, phi) != 1:
            continue
        n = p * q
        if n.bit_length() != bits:
            continue
        d = pow(e, -1, phi)
        thumb_src = json.dumps(
            {"e": int_to_b64url(e), "kty": "RSA", "n": int_to_b64url(n)},
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        kid = f"dev-{hashlib.sha256(thumb_src).hexdigest()[:16]}"
        return RsaKeyPair(kid=kid, n=n, e=e, d=d)


def _pkcs1_v15_sha256_em(message: bytes, em_len: int) -> bytes:
    digest = hashlib.sha256(message).digest()
    t = _SHA256_DIGEST_INFO_PREFIX + digest
    if em_len < len(t) + 11:
        raise ValueError("RSA modulus too short for PKCS#1 v1.5 SHA-256")
    ps = b"\xff" * (em_len - len(t) - 3)
    return b"\x00\x01" + ps + b"\x00" + t


def sign_jwt_rs256(claims: dict[str, Any], keypair: RsaKeyPair) -> str:
    header = {"alg": "RS256", "typ": "JWT", "kid": keypair.kid}
    header_b64 = b64url_encode(
        json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    payload_b64 = b64url_encode(
        json.dumps(claims, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    em = _pkcs1_v15_sha256_em(signing_input, keypair.modulus_bytes)
    sig_int = pow(int.from_bytes(em, "big"), keypair.d, keypair.n)
    sig_bytes = sig_int.to_bytes(keypair.modulus_bytes, "big")
    return f"{header_b64}.{payload_b64}.{b64url_encode(sig_bytes)}"


class JwtVerificationError(ValueError):
    """Raised when JWT signature or claim validation fails."""


def verify_jwt_rs256(
    token: str,
    jwks: dict[str, Any],
    *,
    expected_issuer: str,
    expected_audience: str,
    now: int | None = None,
    leeway_seconds: int = 30,
) -> dict[str, Any]:
    """Verify an RS256 JWT against a JWKS document and expected iss/aud/exp claims."""
    parts = token.split(".")
    if len(parts) != 3:
        raise JwtVerificationError("malformed JWT structure")
    header_b64, payload_b64, sig_b64 = parts

    try:
        header = json.loads(b64url_decode(header_b64).decode("utf-8"))
        claims = json.loads(b64url_decode(payload_b64).decode("utf-8"))
        sig_bytes = b64url_decode(sig_b64)
    except Exception as exc:
        raise JwtVerificationError(f"invalid JWT encoding: {exc}") from exc

    if not isinstance(header, dict) or not isinstance(claims, dict):
        raise JwtVerificationError("JWT header and payload must be JSON objects")
    if header.get("alg") != "RS256":
        raise JwtVerificationError(f"unsupported JWT alg: {header.get('alg')!r}")
    kid = header.get("kid")
    if not isinstance(kid, str) or not kid:
        raise JwtVerificationError("missing JWT kid")

    keys = jwks.get("keys") if isinstance(jwks, dict) else None
    if not isinstance(keys, list):
        raise JwtVerificationError("invalid JWKS payload")
    jwk = next((k for k in keys if isinstance(k, dict) and k.get("kid") == kid), None)
    if jwk is None:
        raise JwtVerificationError(f"unknown kid: {kid}")
    if jwk.get("kty") != "RSA" or jwk.get("alg") != "RS256":
        raise JwtVerificationError("JWK is not an RS256 RSA key")

    n = b64url_to_int(jwk["n"])
    e = b64url_to_int(jwk["e"])
    k_len = (n.bit_length() + 7) // 8
    if len(sig_bytes) != k_len:
        raise JwtVerificationError("signature length mismatch")

    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_em = _pkcs1_v15_sha256_em(signing_input, k_len)
    sig_int = int.from_bytes(sig_bytes, "big")
    if sig_int >= n:
        raise JwtVerificationError("signature representative out of range")
    recovered_em = pow(sig_int, e, n).to_bytes(k_len, "big")
    if not hmac.compare_digest(recovered_em, expected_em):
        raise JwtVerificationError("invalid RS256 signature")

    current_ts = int(time.time()) if now is None else now
    if claims.get("iss") != expected_issuer:
        raise JwtVerificationError(f"issuer mismatch: {claims.get('iss')!r}")

    aud = claims.get("aud")
    aud_ok = aud == expected_audience or (isinstance(aud, list) and expected_audience in aud)
    if not aud_ok:
        raise JwtVerificationError(f"audience mismatch: {aud!r}")

    exp = claims.get("exp")
    if not isinstance(exp, int) or current_ts > exp + leeway_seconds:
        raise JwtVerificationError("token expired or missing exp")

    nbf = claims.get("nbf")
    if nbf is not None and (not isinstance(nbf, int) or current_ts + leeway_seconds < nbf):
        raise JwtVerificationError("token not yet valid")

    return claims
