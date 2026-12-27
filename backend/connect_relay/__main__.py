"""CLI runner for the self-hostable Nabla Connect Relay Server.

Usage:
    python -m backend.connect_relay
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

import uvicorn

from backend import _winaccept
from backend.connect_relay.app import create_relay_app
from backend.connect_relay.config import RelayConfig

_log = logging.getLogger("nabla.connect_relay")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Nabla Connect Relay Server")
    parser.add_argument("--host", default=None, help="Bind host (overrides NABLA_CONNECT_BIND_HOST)")
    parser.add_argument("--port", type=int, default=None, help="Bind port (overrides NABLA_CONNECT_BIND_PORT)")
    parser.add_argument("--public-url", default=None, help="Public URL (overrides NABLA_CONNECT_PUBLIC_URL)")
    parser.add_argument("--auth-mode", default=None, choices=("supabase", "oidc", "shared_secret"))
    parser.add_argument("--data-dir", default=None, help="Data directory (overrides NABLA_CONNECT_DATA_DIR)")
    args = parser.parse_args(argv)

    base = RelayConfig.from_env()
    config = RelayConfig(
        public_url=args.public_url or base.public_url,
        auth_mode=args.auth_mode or base.auth_mode,
        data_dir=Path(args.data_dir) if args.data_dir else base.data_dir,
        supabase_url=base.supabase_url,
        supabase_publishable_key=base.supabase_publishable_key,
        oidc_issuer=base.oidc_issuer,
        oidc_client_id=base.oidc_client_id,
        oidc_audience=base.oidc_audience,
        oidc_authorize_url=base.oidc_authorize_url,
        oidc_token_url=base.oidc_token_url,
        oidc_jwks_url=base.oidc_jwks_url,
        shared_secret=base.shared_secret,
        require_entitlement=base.require_entitlement,
        allowed_emails=base.allowed_emails,
        selection=base.selection,
        bind_host=args.host or base.bind_host,
        bind_port=args.port if args.port is not None else base.bind_port,
    )

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    _log.info(
        "Starting Nabla Connect Relay on %s:%s (auth_mode=%s, public_url=%s)",
        config.bind_host,
        config.bind_port,
        config.auth_mode,
        config.public_url,
    )
    app = create_relay_app(config)
    _winaccept.install()
    uvicorn.run(
        app,
        host=config.bind_host,
        port=config.bind_port,
        ws_ping_interval=25,
        ws_ping_timeout=20,
        ws_max_size=270336,
        limit_concurrency=1024,
        timeout_keep_alive=30,
        proxy_headers=True,
        forwarded_allow_ips="127.0.0.1",
        access_log=False,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
