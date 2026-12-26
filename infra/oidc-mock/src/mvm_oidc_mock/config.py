"""Configuration and strict environment guard for mvm-oidc-mock."""

from __future__ import annotations

from dataclasses import dataclass, field
import os


ALLOWED_MOCK_ENVS = frozenset({"dev", "test"})


@dataclass(frozen=True)
class MockUser:
    user_key: str
    subject: str
    email: str
    name: str
    platform_role: str


DEFAULT_MOCK_USERS: dict[str, MockUser] = {
    "researcher-1": MockUser(
        user_key="researcher-1",
        subject="dev-oidc-sub-researcher-1",
        email="researcher1@dev.mvm.local",
        name="Dev Researcher",
        platform_role="RESEARCHER",
    ),
    "steward-1": MockUser(
        user_key="steward-1",
        subject="dev-oidc-sub-steward-1",
        email="steward1@dev.mvm.local",
        name="Dev Data Steward",
        platform_role="DATA_STEWARD",
    ),
    "reviewer-1": MockUser(
        user_key="reviewer-1",
        subject="dev-oidc-sub-reviewer-1",
        email="reviewer1@dev.mvm.local",
        name="Dev Reviewer",
        platform_role="REVIEWER",
    ),
    "sysadmin-1": MockUser(
        user_key="sysadmin-1",
        subject="dev-oidc-sub-sysadmin-1",
        email="sysadmin1@dev.mvm.local",
        name="Dev System Admin",
        platform_role="SYS_ADMIN",
    ),
}


def assert_mock_env_allowed(env_name: str | None) -> str:
    """Refuse to start outside explicit dev/test profiles."""
    normalized = (env_name or "").strip().lower()
    if normalized not in ALLOWED_MOCK_ENVS:
        raise RuntimeError(
            "mvm-oidc-mock is strictly forbidden outside dev/test environments; "
            f"received MVM_ENV={env_name!r}. Set MVM_ENV=dev or MVM_ENV=test."
        )
    return normalized


@dataclass(frozen=True)
class OidcMockConfig:
    env: str
    host: str = "127.0.0.1"
    port: int = 8090
    issuer: str = "http://127.0.0.1:8090"
    audience: str = "mvm-platform"
    client_id: str = "mvm-web-dev"
    token_ttl_seconds: int = 3600
    code_ttl_seconds: int = 300
    rsa_bits: int = 2048
    users: dict[str, MockUser] = field(default_factory=lambda: dict(DEFAULT_MOCK_USERS))

    def __post_init__(self) -> None:
        assert_mock_env_allowed(self.env)
        if self.rsa_bits < 1024:
            raise ValueError("rsa_bits must be >= 1024")
        if self.token_ttl_seconds <= 0 or self.code_ttl_seconds <= 0:
            raise ValueError("TTL values must be positive")

    @classmethod
    def from_env(cls) -> OidcMockConfig:
        env = assert_mock_env_allowed(os.environ.get("MVM_ENV"))
        host = os.environ.get("MVM_OIDC_MOCK_HOST", "127.0.0.1")
        port = int(os.environ.get("MVM_OIDC_MOCK_PORT", "8090"))
        issuer = os.environ.get("MVM_OIDC_ISSUER", f"http://127.0.0.1:{port}").rstrip("/")
        audience = os.environ.get("MVM_OIDC_AUDIENCE", "mvm-platform")
        client_id = os.environ.get("MVM_OIDC_CLIENT_ID", "mvm-web-dev")
        token_ttl = int(os.environ.get("MVM_OIDC_TOKEN_TTL_SECONDS", "3600"))
        return cls(
            env=env,
            host=host,
            port=port,
            issuer=issuer,
            audience=audience,
            client_id=client_id,
            token_ttl_seconds=token_ttl,
        )
