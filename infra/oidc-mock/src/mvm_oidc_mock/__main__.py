"""Entrypoint for guarded dev/test-only OIDC mock server."""

from __future__ import annotations

import sys

from .config import OidcMockConfig
from .server import create_oidc_mock_server


def main() -> int:
    try:
        config = OidcMockConfig.from_env()
    except RuntimeError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 1

    server, state = create_oidc_mock_server(config)
    print(
        f"mvm-oidc-mock listening on http://{config.host}:{config.port} "
        f"(env={config.env}, issuer={config.issuer}, kid={state.keypair.kid})",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
