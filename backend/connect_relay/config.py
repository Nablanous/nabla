"""Configuration for the Nabla Connect Relay Server."""

from __future__ import annotations

import base64
import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import urlsplit

from backend.connect_protocol import ProtocolError, ed25519_public_key_from_b64, ed25519_public_key_to_b64

VALID_AUTH_MODES = frozenset({"supabase", "oidc", "shared_secret"})
_GOOGLE_CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]+\.apps\.googleusercontent\.com$")
_ED25519_PUB_B64_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
_DEFAULT_TRUSTED_MCP_ISSUERS = ("https://mcp.nablanous.com",)


def _parse_bool(raw: str | None, *, default: bool = False) -> bool:
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _parse_csv_emails(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    out: list[str] = []
    for item in raw.split(","):
        cleaned = item.strip().lower()
        if cleaned and cleaned not in out:
            out.append(cleaned)
    return tuple(out)


def _parse_csv_google_client_ids(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    out: list[str] = []
    for item in raw.split(","):
        cleaned = item.strip()
        if not cleaned:
            continue
        if not _GOOGLE_CLIENT_ID_RE.fullmatch(cleaned):
            raise ValueError(f"invalid Google OAuth client ID: {cleaned!r}")
        if cleaned not in out:
            out.append(cleaned)
    return tuple(out)


def _validate_mcp_issuer_origin(raw: str) -> str:
    cleaned = raw.strip()
    norm = _normalize_url(cleaned)
    parts = urlsplit(norm)
    if parts.scheme.lower() != "https" and parts.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError(f"trusted MCP issuer must use https: {cleaned!r}")
    if parts.path or parts.query or parts.fragment or parts.username is not None or parts.password is not None:
        raise ValueError(f"trusted MCP issuer must be an origin without path/query: {cleaned!r}")
    return norm


def _validate_ed25519_pub_b64(raw: str) -> str:
    cleaned = raw.strip()
    if not _ED25519_PUB_B64_RE.fullmatch(cleaned):
        raise ValueError("trusted MCP public key must be an unpadded 32-byte base64url Ed25519 key")
    try:
        pub = ed25519_public_key_from_b64(cleaned)
    except ProtocolError as exc:
        raise ValueError("invalid trusted MCP Ed25519 public key") from exc
    if ed25519_public_key_to_b64(pub) != cleaned:
        raise ValueError("non-canonical trusted MCP Ed25519 public key")
    return cleaned


def _parse_csv_mcp_issuers(raw: str | None) -> tuple[str, ...]:
    if raw is None or not raw.strip():
        return _DEFAULT_TRUSTED_MCP_ISSUERS
    out: list[str] = []
    for item in raw.split(","):
        cleaned = item.strip()
        if not cleaned:
            continue
        norm = _validate_mcp_issuer_origin(cleaned)
        if norm not in out:
            out.append(norm)
    return tuple(out)


def _parse_mcp_key_pins(raw: str | None) -> tuple[tuple[str, tuple[str, ...]], ...]:
    if raw is None or not raw.strip():
        return ()
    grouped: dict[str, list[str]] = {}
    for entry in raw.split(","):
        cleaned = entry.strip()
        if not cleaned:
            continue
        if "=" not in cleaned:
            raise ValueError("NABLA_CONNECT_TRUSTED_MCP_KEYS entries must be <origin>=<ed25519_pub>")
        raw_origin, _, raw_pubs = cleaned.partition("=")
        origin = _validate_mcp_issuer_origin(raw_origin)
        pubs = [p.strip() for p in raw_pubs.split("|") if p.strip()]
        if not pubs:
            raise ValueError("NABLA_CONNECT_TRUSTED_MCP_KEYS entry is missing a public key")
        bucket = grouped.setdefault(origin, [])
        for raw_pub in pubs:
            pub = _validate_ed25519_pub_b64(raw_pub)
            if pub not in bucket:
                bucket.append(pub)
    return tuple((origin, tuple(keys)) for origin, keys in grouped.items())


def _normalize_trusted_mcp_keys(raw: Any) -> tuple[tuple[str, tuple[str, ...]], ...]:
    if not raw:
        return ()
    items = raw.items() if isinstance(raw, Mapping) else raw
    grouped: dict[str, list[str]] = {}
    for entry in items:
        if not isinstance(entry, tuple) or len(entry) != 2:
            raise ValueError("trusted_mcp_keys entries must be (origin, key_or_keys) pairs")
        raw_origin, raw_val = entry
        if not isinstance(raw_origin, str):
            raise ValueError("trusted_mcp_keys origin must be a string")
        origin = _validate_mcp_issuer_origin(raw_origin)
        raw_pubs: Sequence[Any] = (raw_val,) if isinstance(raw_val, str) else raw_val
        if not isinstance(raw_pubs, Sequence) or not raw_pubs:
            raise ValueError("trusted_mcp_keys must map each origin to at least one Ed25519 public key")
        bucket = grouped.setdefault(origin, [])
        for item in raw_pubs:
            if not isinstance(item, str):
                raise ValueError("trusted_mcp_keys public key must be a string")
            pub = _validate_ed25519_pub_b64(item)
            if pub not in bucket:
                bucket.append(pub)
    return tuple((origin, tuple(keys)) for origin, keys in grouped.items())


def _looks_like_service_role_key(key: str) -> bool:
    if key.startswith("sb_secret_"):
        return True
    parts = key.split(".")
    if len(parts) != 3:
        return False
    try:
        padded = parts[1] + "=" * (-len(parts[1]) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except (ValueError, UnicodeError):
        return False
    return isinstance(payload, dict) and payload.get("role") == "service_role"


def _normalize_url(raw: str) -> str:
    cleaned = raw.strip().rstrip("/")
    if not cleaned:
        return ""
    parts = urlsplit(cleaned)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise ValueError(f"invalid URL: {raw!r}")
    return cleaned


def _default_data_dir() -> Path:
    if os.name == "posix":
        return Path("/var/lib/nabla-connect")
    return Path(tempfile.gettempdir()) / "nabla-connect"


@dataclass(frozen=True)
class RelayConfig:
    """Validated runtime configuration for the Nabla Connect Relay Server."""

    public_url: str = "http://127.0.0.1:8787"
    auth_mode: str = "shared_secret"
    data_dir: Path = field(default_factory=_default_data_dir)

    # Supabase mode (zero service-role key; publishable key + user JWT under RLS only)
    supabase_url: str = ""
    supabase_publishable_key: str = field(default="", repr=False)

    # Generic OIDC mode
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_audience: str = ""
    oidc_authorize_url: str = ""
    oidc_token_url: str = ""
    oidc_jwks_url: str = ""

    # Self-hosted shared_secret mode
    shared_secret: str = field(default="", repr=False)

    # Access & entitlement controls
    require_entitlement: bool = False
    allowed_emails: tuple[str, ...] = ()
    # The people who run this service. Their computers are told so with a signed answer; the addresses never leave the server
    admin_emails: tuple[str, ...] = ()

    # Trusted Remote MCP PC Home discovery/bind controls (D756)
    trusted_mcp_issuers: tuple[str, ...] = _DEFAULT_TRUSTED_MCP_ISSUERS
    trusted_google_client_ids: tuple[str, ...] = ()
    trusted_mcp_keys: tuple[tuple[str, tuple[str, ...]], ...] = ()

    # The table the app reads to pick a model (D774). Only a server that carries `backend.selection_build` can work it out
    selection: bool = False

    # Bind settings
    bind_host: str = "127.0.0.1"
    bind_port: int = 8787

    # 신고와 하루 요약을 받는 릴레이만 켠다(D897).
    insights: bool = False

    def __post_init__(self) -> None:
        if self.auth_mode not in VALID_AUTH_MODES:
            raise ValueError(f"NABLA_CONNECT_AUTH_MODE must be one of {sorted(VALID_AUTH_MODES)}")
        object.__setattr__(self, "public_url", _normalize_url(self.public_url))
        object.__setattr__(self, "data_dir", Path(self.data_dir))
        if self.supabase_url:
            object.__setattr__(self, "supabase_url", _normalize_url(self.supabase_url))
        if self.supabase_publishable_key and _looks_like_service_role_key(self.supabase_publishable_key):
            raise ValueError("NABLA_SUPABASE_PUBLISHABLE_KEY must be the publishable/anon key, never a privileged key")
        if self.oidc_issuer:
            object.__setattr__(self, "oidc_issuer", _normalize_url(self.oidc_issuer))
        if self.oidc_authorize_url:
            object.__setattr__(self, "oidc_authorize_url", _normalize_url(self.oidc_authorize_url))
        if self.oidc_token_url:
            object.__setattr__(self, "oidc_token_url", _normalize_url(self.oidc_token_url))
        if self.oidc_jwks_url:
            object.__setattr__(self, "oidc_jwks_url", _normalize_url(self.oidc_jwks_url))
        if self.auth_mode == "oidc":
            if not self.oidc_issuer:
                raise ValueError("NABLA_CONNECT_OIDC_ISSUER is required when auth_mode='oidc'")
            if not (self.oidc_audience or self.oidc_client_id):
                raise ValueError(
                    "NABLA_CONNECT_OIDC_AUDIENCE or NABLA_CONNECT_OIDC_CLIENT_ID is required when auth_mode='oidc'"
                )
        if not (1 <= int(self.bind_port) <= 65535):
            raise ValueError("NABLA_CONNECT_BIND_PORT must be between 1 and 65535")
        norm_issuers: list[str] = []
        for iss in self.trusted_mcp_issuers:
            norm = _normalize_url(iss)
            parts = urlsplit(norm)
            if parts.scheme.lower() != "https" and parts.hostname not in ("127.0.0.1", "localhost", "::1"):
                raise ValueError(f"trusted_mcp_issuers entry must use https: {iss!r}")
            if norm and norm not in norm_issuers:
                norm_issuers.append(norm)
        object.__setattr__(self, "trusted_mcp_issuers", tuple(norm_issuers))
        norm_gids: list[str] = []
        for gid in self.trusted_google_client_ids:
            cleaned = str(gid).strip()
            if not cleaned:
                continue
            if not _GOOGLE_CLIENT_ID_RE.fullmatch(cleaned):
                raise ValueError(f"trusted_google_client_ids entry is invalid: {cleaned!r}")
            if cleaned not in norm_gids:
                norm_gids.append(cleaned)
        object.__setattr__(self, "trusted_google_client_ids", tuple(norm_gids))
        object.__setattr__(self, "trusted_mcp_keys", _normalize_trusted_mcp_keys(self.trusted_mcp_keys))

    @property
    def trusted_mcp_keys_map(self) -> dict[str, tuple[str, ...]]:
        return dict(self.trusted_mcp_keys)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "relay.sqlite"

    @property
    def key_path(self) -> Path:
        return self.data_dir / "relay_key.pem"

    @property
    def prev_key_path(self) -> Path:
        return self.data_dir / "relay_key_prev.pem"

    @property
    def callback_url(self) -> str:
        return f"{self.public_url}/v1/auth/callback"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> RelayConfig:
        source = os.environ if env is None else env
        raw_dir = source.get("NABLA_CONNECT_DATA_DIR", "").strip()
        data_dir = Path(raw_dir) if raw_dir else _default_data_dir()
        raw_port = source.get("NABLA_CONNECT_BIND_PORT", "8787").strip() or "8787"
        return cls(
            public_url=source.get("NABLA_CONNECT_PUBLIC_URL", "http://127.0.0.1:8787").strip() or "http://127.0.0.1:8787",
            auth_mode=(source.get("NABLA_CONNECT_AUTH_MODE", "shared_secret").strip().lower() or "shared_secret"),
            data_dir=data_dir,
            supabase_url=source.get("NABLA_SUPABASE_URL", "").strip(),
            supabase_publishable_key=source.get("NABLA_SUPABASE_PUBLISHABLE_KEY", "").strip(),
            oidc_issuer=source.get("NABLA_CONNECT_OIDC_ISSUER", "").strip(),
            oidc_client_id=source.get("NABLA_CONNECT_OIDC_CLIENT_ID", "").strip(),
            oidc_audience=source.get("NABLA_CONNECT_OIDC_AUDIENCE", "").strip(),
            oidc_authorize_url=source.get("NABLA_CONNECT_OIDC_AUTHORIZE_URL", "").strip(),
            oidc_token_url=source.get("NABLA_CONNECT_OIDC_TOKEN_URL", "").strip(),
            oidc_jwks_url=source.get("NABLA_CONNECT_OIDC_JWKS_URL", "").strip(),
            shared_secret=source.get("NABLA_CONNECT_SHARED_SECRET", ""),
            require_entitlement=_parse_bool(source.get("NABLA_CONNECT_REQUIRE_ENTITLEMENT"), default=False),
            allowed_emails=_parse_csv_emails(source.get("NABLA_CONNECT_ALLOWED_EMAILS")),
            admin_emails=_parse_csv_emails(source.get("NABLA_CONNECT_ADMIN_EMAILS")),
            trusted_mcp_issuers=_parse_csv_mcp_issuers(source.get("NABLA_CONNECT_TRUSTED_MCP_ISSUERS")),
            trusted_google_client_ids=_parse_csv_google_client_ids(source.get("NABLA_CONNECT_GOOGLE_CLIENT_IDS")),
            trusted_mcp_keys=_parse_mcp_key_pins(source.get("NABLA_CONNECT_TRUSTED_MCP_KEYS")),
            selection=_parse_bool(source.get("NABLA_CONNECT_SELECTION")),
            insights=_parse_bool(source.get("NABLA_CONNECT_INSIGHTS")),
            bind_host=source.get("NABLA_CONNECT_BIND_HOST", "127.0.0.1").strip() or "127.0.0.1",
            bind_port=int(raw_port),
        )
