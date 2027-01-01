"""Local persistent storage for Nabla Connect Host & Client (D684, Section 6.2 & 6.3).

100% OSS-clean (`open`): zero imports of private tenancy/people/presence/mcp modules.

Storage layout under ``<NABLA_ROOT>/config/connect/`` (mode ``0700`` on POSIX,
best-effort private ACL on Windows):
  - ``connect.sqlite`` (WAL mode, ``0600``): ``settings``, ``approved_clients``,
    ``pending_approvals``, ``pending_revocations``, ``pending_peer_unlinks``, ``seen_jti``, ``saved_remote_devices``, ``disconnected_devices``.
  - ``device_key.json`` (``0600``): persistent Host Ed25519 keypair + derived ``device_id``.
  - ``client_dpop_key.json`` (``0600``): persistent Client EC P-256 (``ES256``) DPoP
    keypair + RFC 7638 ``client_jkt``.
  - Auth tokens (``access_token``, ``refresh_token``, ``expires_at``, ``account``,
    ``auth_mode``, ``relay_url``) and named secrets: stored in the system's key store,
    in parts (``backend.app_secrets``: Windows takes 2,560 bytes an entry and a sign-in
    is longer), under ``nabla-connect:<folder>:<name>``. ``auth.json`` (``0600``) has them
    only when there is no such store, it does not take them, ``NABLA_CONNECT_KEYRING=off``,
    ``PYTHON_KEYRING_BACKEND=keyring.backends.fail.Keyring``, or under pytest without
    explicit opt-in. Raw tokens are never logged.
  - ``account_role.json`` (``0600``): what the relay said the signed-in account is in
    the service (D882). Not a secret of the keyring: it is signed, and too long for it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import socket
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import ec, ed25519

from backend import app_secrets, atomic_io, connect_protocol as cp, storage

_log = logging.getLogger("nabla.connect.store")

DEFAULT_RELAY_URL = "https://connect.nablanous.com"
KEYRING_SERVICE = "nabla-connect"
KEYRING_ENV = "NABLA_CONNECT_KEYRING"
RELAY_URL_ENV = "NABLA_CONNECT_RELAY_URL"
ACCOUNT_ROLE_FILE = "account_role.json"

_ALLOWED_SETTING_KEYS = frozenset(
    {
        "relay_url",
        "host_enabled",
        "allow_remote_mcp",
        "require_device_approval",
        "direct_mode",
        "prefer_direct",
        "device_name",
        "host_removed",
    }
)
_ALLOWED_DIRECT_MODES = frozenset({"off", "private"})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_PROVISIONAL_PAIRINGS_KEY = "_provisional_pairings"
_CREDENTIAL_WITHDRAWALS_KEY = "_credential_withdrawals"
# 사람이 `Agent delegation`(`peer`) 카드로만 승인한 기기들. 여기 없는 승인은 원격 접속(`client`)까지 닿는다.
_DELEGATION_ONLY_KEY = "_delegation_only_clients"
# 이미 승인을 거둔 지운 컴퓨터 알림을 settings 표에 적는다(D924). 릴레이 목록 상한(MAX_REMOVED_PER_OWNER)을 넘지 않게 유지한다.
_HANDLED_REMOVED_DEVICES_KEY = "_handled_removed_devices"
MAX_HANDLED_REMOVED_DEVICES = 64


def _removal_notice_key(owner_user_id: str, device_id: str) -> str:
    return json.dumps([owner_user_id, device_id], separators=(",", ":"), ensure_ascii=False)

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS settings (
  key                    TEXT PRIMARY KEY,
  value_json             TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approved_clients (
  client_jkt             TEXT PRIMARY KEY,
  client_device_id       TEXT NOT NULL,
  client_label           TEXT NOT NULL,
  client_jwk_json        TEXT NOT NULL DEFAULT '',
  engine_client_id       TEXT,
  approved_at            INTEGER NOT NULL,
  last_used_at           INTEGER NOT NULL,
  owner_user_id          TEXT
);

CREATE TABLE IF NOT EXISTS pending_approvals (
  approval_id            TEXT PRIMARY KEY,
  client_jkt             TEXT NOT NULL,
  client_device_id       TEXT NOT NULL,
  client_label           TEXT NOT NULL,
  client_jwk_json        TEXT NOT NULL DEFAULT '',
  verification_code      TEXT NOT NULL,
  requested_role         TEXT NOT NULL,
  created_at             INTEGER NOT NULL,
  expires_at             INTEGER NOT NULL,
  status                 TEXT NOT NULL,
  owner_user_id          TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS pending_revocations (
  client_jkt             TEXT PRIMARY KEY,
  engine_client_id       TEXT,
  created_at             INTEGER NOT NULL,
  attempts               INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS pending_peer_unlinks (
  environment_id         TEXT PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS seen_jti (
  jti                    TEXT PRIMARY KEY,
  expires_at             INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_connect_seen_jti_exp ON seen_jti(expires_at);

CREATE TABLE IF NOT EXISTS disconnected_devices (
  device_id                  TEXT PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS saved_remote_devices (
  device_id                  TEXT PRIMARY KEY,
  name                       TEXT NOT NULL,
  public_key_ed25519         TEXT,
  engine_signing_public_key  TEXT,
  engine_environment_id      TEXT NOT NULL,
  relay_url                  TEXT,
  direct_endpoints_json      TEXT NOT NULL DEFAULT '[]',
  local_proxy_port           INTEGER NOT NULL,
  peer_linked                INTEGER NOT NULL DEFAULT 0,
  auto_connect               INTEGER NOT NULL DEFAULT 1,
  created_at                 INTEGER NOT NULL,
  last_connected_at          INTEGER,
  owner_user_id              TEXT
);
"""


def default_connect_dir(data_root: Path | str | None = None) -> Path:
    """Return ``<data_root>/config/connect`` (defaults to ``storage.root()/config/connect``)."""
    root = Path(data_root) if data_root is not None else storage.root()
    return root / "config" / "connect"


def _chmod_private(path: Path, mode: int) -> None:
    if os.name == "posix":
        try:
            os.chmod(path, mode)
        except OSError:
            pass


def _ensure_private_dir(path: Path) -> Path:
    path = Path(path).absolute()
    path.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        _chmod_private(path, 0o700)
    else:
        try:
            from backend import private_paths

            private_paths.private_directory(path)
        except OSError:
            pass
    return path


def normalize_relay_url(raw: str) -> str:
    """Validate and normalize a Connect Relay base URL (https, or http only for loopback)."""
    if not isinstance(raw, str) or not raw.strip() or len(raw.strip()) > 256:
        raise ValueError("relay_url must be a valid https URL")
    cleaned = raw.strip().rstrip("/")
    try:
        parts = urlsplit(cleaned)
        port = parts.port
    except ValueError as exc:
        raise ValueError("relay_url is malformed") from exc
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError("relay_url must use https (or http for loopback only)")
    if not parts.hostname:
        raise ValueError("relay_url must include a host")
    if parts.username is not None or parts.password is not None:
        raise ValueError("relay_url must not include credentials")
    if parts.query or parts.fragment:
        raise ValueError("relay_url must not include query or fragment")
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("relay_url port out of range")
    host = parts.hostname.lower()
    if scheme == "http" and host not in _LOOPBACK_HOSTS:
        raise ValueError("relay_url must use https for non-loopback hosts")
    host_fmt = f"[{host}]" if ":" in host else host
    default_port = 443 if scheme == "https" else 80
    port_suffix = f":{port}" if port is not None and port != default_port else ""
    path = parts.path.rstrip("/")
    return f"{scheme}://{host_fmt}{port_suffix}{path}"


def _relay_keyring_username(relay_url: str) -> str:
    try:
        norm = normalize_relay_url(relay_url)
    except ValueError:
        norm = str(relay_url or "").strip().rstrip("/")
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()
    return f"relay_{digest}"


def _legacy_relay_keyring_username(relay_url: str) -> str:
    try:
        parts = urlsplit(normalize_relay_url(relay_url))
        return (parts.netloc or "default").lower()
    except ValueError:
        return "default"


def _validate_and_serialize_client_jwk(client_jwk: Mapping[str, Any] | str, expected_jkt: str) -> str:
    """Validate public EC P-256 JWK against expected RFC 7638 thumbprint and serialize canonically."""
    if isinstance(client_jwk, str):
        try:
            parsed = json.loads(client_jwk)
        except ValueError as exc:
            raise ValueError("client_jwk must be valid JSON") from exc
    elif isinstance(client_jwk, Mapping):
        parsed = dict(client_jwk)
    else:
        raise ValueError("client_jwk must be a JWK mapping")
    if not isinstance(parsed, dict):
        raise ValueError("client_jwk must be a JSON object")
    if "d" in parsed:
        raise ValueError("client_jwk must not include private key material")
    try:
        cp.dpop_public_key_from_jwk(parsed)
        computed_jkt = cp.compute_dpop_jkt(parsed)
    except cp.ProtocolError as exc:
        raise ValueError(f"invalid client_jwk: {exc}") from exc
    if computed_jkt != expected_jkt:
        raise ValueError("client_jwk thumbprint does not match client_jkt")
    canonical = {
        "crv": "P-256",
        "kty": "EC",
        "x": str(parsed["x"]),
        "y": str(parsed["y"]),
    }
    return json.dumps(canonical, sort_keys=True, separators=(",", ":"))


def _default_relay_url() -> str:
    env_url = (os.environ.get(RELAY_URL_ENV) or "").strip()
    if env_url:
        try:
            return normalize_relay_url(env_url)
        except ValueError:
            pass
    return DEFAULT_RELAY_URL


def _default_device_name() -> str:
    try:
        host = (socket.gethostname() or "").strip().removesuffix(".local")      # macOS 는 이웃을 찾는 꼬리표를 붙여 답한다
    except OSError:
        host = ""
    if host and len(host) <= 120 and "\n" not in host and "\r" not in host:
        return host
    return "My Computer"


def _keyring_enabled() -> bool:
    raw = (os.environ.get(KEYRING_ENV) or "").strip().lower()
    if raw in ("off", "0", "false", "no", "disabled"):
        return False
    if raw in ("on", "1", "true", "yes", "enabled"):
        return True
    if os.environ.get("PYTHON_KEYRING_BACKEND") == "keyring.backends.fail.Keyring":
        return False
    # Never touch the OS Credential Manager during automated pytest runs unless opted in.
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    return True


def account_profile(data: Mapping[str, Any]) -> dict[str, str]:
    """저장과 상태 응답에 쓰는 공개 필드만 고른다. 예전 Relay 의 세션도 다시 로그인할 필요가 없다."""
    account = data.get("account") if isinstance(data.get("account"), Mapping) else {}
    profile = {key: str(account.get(key) or "") for key in ("user_id", "email", "tier")}
    picture, name = cp.google_picture(account), ""
    # 예전 Relay 가 이미 확인한 Supabase 세션에는 사진이 JWT 에만 남아 있다. 이름은 늘 JWT 에만 있다. 로컬에서는 서명을 확인하지 않으므로
    # 같은 계정의 표시용 사진과 이름만 꺼낸다. 로그인 여부, 신원, 등급은 절대 이 값으로 판단하지 않는다.
    token = data.get("access_token")
    if (
        data.get("auth_mode", "supabase") == "supabase" and profile["user_id"]
        and isinstance(token, str) and len(token) <= 8192
    ):
        try:
            claims = jwt.decode(token, options={"verify_signature": False})
        except (jwt.PyJWTError, ValueError, RecursionError):
            claims = {}
        if claims.get("sub") == profile["user_id"]:
            shown = claims["user_metadata"] if isinstance(claims.get("user_metadata"), Mapping) else {}
            picture = picture or cp.google_picture(claims, shown)
            name = next((str(shown[key])[:200] for key in ("full_name", "name") if isinstance(shown.get(key), str)), "")
    if picture:
        profile["picture"] = picture
    if name:
        profile["name"] = name
    return profile


def _usable_keyring():
    """The system's key store, or None: then the secrets of this computer stay in the ``0600`` file."""
    if not _keyring_enabled():
        return None
    try:
        return app_secrets.open_store()
    except Exception:  # noqa: BLE001 - none here, or only one that writes plain text
        return None


class ConnectStore:
    """Thread-safe local storage for Nabla Connect settings, keys, approvals, and tokens."""

    def __init__(self, connect_dir: Path | str | None = None) -> None:
        self.connect_dir = _ensure_private_dir(
            Path(connect_dir) if connect_dir is not None else default_connect_dir()
        )
        self.db_path = self.connect_dir / "connect.sqlite"
        self.device_key_path = self.connect_dir / "device_key.json"
        self.dpop_key_path = self.connect_dir / "client_dpop_key.json"
        self.auth_file_path = self.connect_dir / "auth.json"
        self.role_path = self.connect_dir / ACCOUNT_ROLE_FILE
        self._folder_id = app_secrets.root_id(self.connect_dir)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self.db_path),
            check_same_thread=False,
            isolation_level=None,
        )
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.executescript(_SCHEMA_SQL)
            self._migrate_schema_locked()
        self._chmod_db_files()
        self._jti_writes = 0
        self._device_key_cache: tuple[ed25519.Ed25519PrivateKey, str, str] | None = None
        self._dpop_key_cache: tuple[ec.EllipticCurvePrivateKey, dict[str, str], str] | None = None

    def _migrate_schema_locked(self) -> None:
        migrations = (
            ("approved_clients", "client_jwk_json", "TEXT NOT NULL DEFAULT ''"),
            ("pending_approvals", "client_jwk_json", "TEXT NOT NULL DEFAULT ''"),
            ("saved_remote_devices", "engine_signing_public_key", "TEXT"),
            ("saved_remote_devices", "auto_connect", "INTEGER NOT NULL DEFAULT 1"),
            ("pending_revocations", "attempts", "INTEGER NOT NULL DEFAULT 0"),
            ("saved_remote_devices", "owner_user_id", "TEXT"),
            ("approved_clients", "owner_user_id", "TEXT"),
            ("pending_approvals", "owner_user_id", "TEXT NOT NULL DEFAULT ''"),
        )
        for table, column, ddl in migrations:
            cols = {str(r["name"]) for r in self._conn.execute(f"PRAGMA table_info({table})").fetchall()}
            if column not in cols:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")

        # 옛 판이 철회를 모르고 새로 위임했다. 남은 철회는 그 앞의 위임을 지우려던 것이다(enqueue_peer_unlink).
        self._conn.execute("""DELETE FROM pending_peer_unlinks WHERE environment_id IN
                              (SELECT engine_environment_id FROM saved_remote_devices WHERE peer_linked = 1)""")
        # 0.7.8 로 다시 열어 쓴 카드에도 계정이 없다. 누구의 요청인지 짐작하지 않는다.
        self._conn.execute("UPDATE pending_approvals SET status = 'expired' WHERE status = 'pending' AND owner_user_id = ''")

    def _chmod_db_files(self) -> None:
        for candidate in (
            self.db_path,
            Path(f"{self.db_path}-wal"),
            Path(f"{self.db_path}-shm"),
        ):
            if candidate.exists():
                _chmod_private(candidate, 0o600)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ── Settings ──────────────────────────────────────────────────────────────

    def _defaults(self) -> dict[str, Any]:
        return {
            "relay_url": _default_relay_url(),
            "host_enabled": False,
            "host_removed": False,  # The account's owner removed this computer on another one, which switched `host_enabled` off (D828).
            "allow_remote_mcp": True,
            "require_device_approval": True,
            "direct_mode": "off",
            "prefer_direct": True,
            "device_name": _default_device_name(),
        }

    def has_setting(self, key: str) -> bool:
        if key not in _ALLOWED_SETTING_KEYS:
            return False
        with self._lock:
            row = self._conn.execute("SELECT 1 FROM settings WHERE key = ?", (key,)).fetchone()
        return row is not None

    def get_settings(self) -> dict[str, Any]:
        result = self._defaults()
        with self._lock:
            rows = self._conn.execute("SELECT key, value_json FROM settings").fetchall()
        for row in rows:
            key = str(row["key"])
            if key not in _ALLOWED_SETTING_KEYS:
                continue
            try:
                val = json.loads(row["value_json"])
            except (ValueError, TypeError):
                val = None
            if key == "allow_remote_mcp":
                # 기본은 켜짐이지만, 적어 둔 값을 읽을 수 없으면 껐던 것일 수 있다. 꺼진 것으로 보고 사람이 다시 켜게 한다.
                result[key] = val is True
            elif key in ("host_enabled", "host_removed", "require_device_approval", "prefer_direct"):
                if isinstance(val, bool):
                    result[key] = val
            elif key == "direct_mode":
                if isinstance(val, str) and val in _ALLOWED_DIRECT_MODES:
                    result[key] = val
            elif key == "relay_url":
                if isinstance(val, str):
                    try:
                        result[key] = normalize_relay_url(val)
                    except ValueError:
                        pass
            elif key == "device_name":
                if isinstance(val, str) and val.strip() and len(val.strip()) <= 120:
                    result[key] = val.strip()
        return result

    def update_settings(self, patch: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, Mapping):
            raise ValueError("settings patch must be an object")
        unknown = set(patch.keys()) - _ALLOWED_SETTING_KEYS
        if unknown:
            raise ValueError(f"unknown settings keys: {', '.join(sorted(unknown))}")
        validated: dict[str, Any] = {}
        for key, raw_val in patch.items():
            if key in ("host_enabled", "host_removed", "allow_remote_mcp", "require_device_approval", "prefer_direct"):
                if not isinstance(raw_val, bool):
                    raise ValueError(f"{key} must be a boolean")
                validated[key] = raw_val
            elif key == "direct_mode":
                if not isinstance(raw_val, str) or raw_val not in _ALLOWED_DIRECT_MODES:
                    raise ValueError("direct_mode must be 'off' or 'private'")
                validated[key] = raw_val
            elif key == "relay_url":
                if not isinstance(raw_val, str):
                    raise ValueError("relay_url must be a string")
                validated[key] = normalize_relay_url(raw_val)
            elif key == "device_name":
                if not isinstance(raw_val, str):
                    raise ValueError("device_name must be a string")
                cleaned = raw_val.strip()
                if not cleaned or len(cleaned) > 120 or "\n" in cleaned or "\r" in cleaned:
                    raise ValueError("device_name must be 1..120 single-line characters")
                validated[key] = cleaned

        if validated:
            with self._lock:
                self._conn.execute("BEGIN IMMEDIATE")
                try:
                    for key, val in validated.items():
                        self._conn.execute(
                            """
                            INSERT INTO settings (key, value_json) VALUES (?, ?)
                            ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
                            """,
                            (key, json.dumps(val, separators=(",", ":"), ensure_ascii=False)),
                        )
                    self._conn.execute("COMMIT")
                except Exception:
                    self._conn.execute("ROLLBACK")
                    raise
        return self.get_settings()

    # ── Persistent Identity Keys ──────────────────────────────────────────────

    def get_or_create_device_key(self) -> tuple[ed25519.Ed25519PrivateKey, str, str]:
        """Return ``(private_key, public_key_ed25519_b64, device_id)``."""
        with self._lock:
            if self._device_key_cache is not None and self.device_key_path.exists():
                return self._device_key_cache
            priv: ed25519.Ed25519PrivateKey | None = None
            if self.device_key_path.exists():
                try:
                    raw = json.loads(self.device_key_path.read_text(encoding="utf-8"))
                    priv = cp.ed25519_keypair_from_json_dict(raw)
                except (OSError, ValueError, cp.ProtocolError) as exc:
                    _log.warning("connect_store: regenerating corrupted device_key.json (%s)", type(exc).__name__)
                    priv = None
            if priv is None:
                priv, _ = cp.generate_ed25519_keypair()
                doc = cp.ed25519_keypair_to_json_dict(priv)
                atomic_io.write_json(self.device_key_path, doc, mode=0o600)
                _chmod_private(self.device_key_path, 0o600)
            pub_b64 = cp.ed25519_public_key_to_b64(priv)
            device_id = cp.derive_device_id(cp.ed25519_public_key_bytes(priv))
            self._device_key_cache = (priv, pub_b64, device_id)
            return self._device_key_cache

    def get_or_create_dpop_key(self) -> tuple[ec.EllipticCurvePrivateKey, dict[str, str], str]:
        """Return ``(private_key, public_jwk, client_jkt)``."""
        with self._lock:
            if self._dpop_key_cache is not None and self.dpop_key_path.exists():
                return self._dpop_key_cache
            priv: ec.EllipticCurvePrivateKey | None = None
            if self.dpop_key_path.exists():
                try:
                    raw = json.loads(self.dpop_key_path.read_text(encoding="utf-8"))
                    priv = cp.dpop_keypair_from_json_dict(raw)
                except (OSError, ValueError, cp.ProtocolError) as exc:
                    _log.warning("connect_store: regenerating corrupted client_dpop_key.json (%s)", type(exc).__name__)
                    priv = None
            if priv is None:
                priv, _ = cp.generate_dpop_keypair()
                doc = cp.dpop_keypair_to_json_dict(priv)
                atomic_io.write_json(self.dpop_key_path, doc, mode=0o600)
                _chmod_private(self.dpop_key_path, 0o600)
            pub_jwk = cp.dpop_public_jwk(priv)
            jkt = cp.compute_dpop_jkt(pub_jwk)
            self._dpop_key_cache = (priv, pub_jwk, jkt)
            return self._dpop_key_cache

    # ── Auth Token Storage (OS Keyring + 0600 auth.json Fallback) ─────────────

    def _read_auth_file(self) -> dict[str, Any]:
        if not self.auth_file_path.exists():
            return {}
        try:
            doc = json.loads(self.auth_file_path.read_text(encoding="utf-8"))
            return doc if isinstance(doc, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_auth_file(self, doc: Mapping[str, Any]) -> None:
        if not doc:
            atomic_io.unlink(self.auth_file_path, missing_ok=True)
            return
        atomic_io.write_json(self.auth_file_path, dict(doc), mode=0o600)
        _chmod_private(self.auth_file_path, 0o600)

    # What reached the key store leaves auth.json, so an entry that is still in the file is the newest one and is read first.

    def _entry(self, name: str) -> str:
        """The name in the key store. Each data folder has its own: two Nablas that renew one sign-in would sign each other out."""
        return f"{KEYRING_SERVICE}:{self._folder_id}:{name}"

    def _keep(self, name: str, value: str, in_file: Mapping[str, Any]) -> None:
        stored, kr = self._read_auth_file(), _usable_keyring()
        if kr is not None:
            try:
                app_secrets.write_named(kr, self._entry(name), value)
                if stored.pop(name, None) is not None:
                    self._write_auth_file(stored)
                self._drop_shared(kr, name)
                return
            except Exception as exc:  # noqa: BLE001
                _log.warning("connect_store: keyring write failed (%s); falling back to auth.json", type(exc).__name__)
        self._write_auth_file({**stored, name: dict(in_file)})

    def _kept(self, name: str) -> str | None:
        """What the key store has under this name: in this folder's entry, else in the one that all folders shared before 0.7.7."""
        kr = _usable_keyring()
        if kr is None:
            return None
        for read in (lambda: app_secrets.read_named(kr, self._entry(name)), lambda: kr.get_password(KEYRING_SERVICE, name)):
            try:
                if value := read():
                    return value
            except Exception:  # noqa: BLE001 - a store that cannot be read is like one without the entry
                pass
        return None

    def _forget(self, name: str) -> None:
        stored, kr = self._read_auth_file(), _usable_keyring()
        if kr is not None:
            try:
                app_secrets.delete_named(kr, self._entry(name))
            except Exception as exc:  # noqa: BLE001
                _log.warning("connect_store: could not remove an entry from the keyring (%s)", type(exc).__name__)
            self._drop_shared(kr, name)
        if stored.pop(name, None) is not None:
            self._write_auth_file(stored)

    @staticmethod
    def _drop_shared(kr: Any, name: str) -> None:
        try:
            kr.delete_password(KEYRING_SERVICE, name)
        except Exception:  # noqa: BLE001 - there is none
            pass

    def save_auth(self, relay_url: str, data: Mapping[str, Any]) -> None:
        """Persist auth credentials for ``relay_url`` without logging secrets."""
        norm_url = normalize_relay_url(relay_url)
        user = _relay_keyring_username(norm_url)
        record = {
            "access_token": str(data.get("access_token") or ""),
            "refresh_token": str(data.get("refresh_token") or ""),
            "expires_at": int(data.get("expires_at") or 0),
            "account": account_profile(data),
            "auth_mode": str(data.get("auth_mode") or "supabase"),
            "relay_url": norm_url,
        }
        with self._lock:
            self._keep(user, json.dumps(record, separators=(",", ":"), ensure_ascii=False), record)

    def load_auth(self, relay_url: str) -> dict[str, Any] | None:
        """Load persisted auth credentials for ``relay_url`` (returns None if signed out)."""
        try:
            norm_url = normalize_relay_url(relay_url)
        except ValueError:
            return None
        user = _relay_keyring_username(norm_url)
        legacy_user = _legacy_relay_keyring_username(norm_url)

        def _matches_relay(parsed: Any) -> dict[str, Any] | None:
            if isinstance(parsed, str):
                try:
                    parsed = json.loads(parsed)
                except ValueError:
                    return None
            if not isinstance(parsed, dict) or not parsed.get("access_token"):
                return None
            stored_url = parsed.get("relay_url")
            if not isinstance(stored_url, str):
                return None
            try:
                if normalize_relay_url(stored_url) != norm_url:
                    return None
            except ValueError:
                return None
            return dict(parsed)

        with self._lock:
            stored = self._read_auth_file()
            for look in (lambda: stored.get(user), lambda: self._kept(user), lambda: self._kept(legacy_user), lambda: stored.get(legacy_user)):
                matched = _matches_relay(look())
                if matched is not None:
                    return matched
            return None

    def save_role_proof(self, proof: str) -> None:
        """Keep what the relay said the signed-in account is in the service (D882). Empty: it has no role there."""
        with self._lock:
            atomic_io.write_json(self.role_path, {"proof": proof}, mode=0o600)
            _chmod_private(self.role_path, 0o600)

    def role_known(self) -> bool:
        return self.role_path.exists()

    def put_secret(self, name: str, value: str) -> None:
        """이름 붙은 비밀 하나(D780 - 들어간 팀의 세션). 계정 자격과 같은 곳에 둔다: OS 키링, 없으면 `0600` 파일."""
        with self._lock:
            self._keep(name, value, {"secret": value})

    def get_secret(self, name: str) -> str | None:
        with self._lock:
            entry = self._read_auth_file().get(name)
            return (entry.get("secret") if isinstance(entry, dict) else None) or self._kept(name)

    def drop_secret(self, name: str) -> None:
        with self._lock:
            self._forget(name)

    def clear_auth(self, relay_url: str) -> None:
        """Delete stored auth credentials for ``relay_url`` from both keyring and auth.json."""
        try:
            norm_url = normalize_relay_url(relay_url)
        except ValueError:
            norm_url = relay_url
        user = _relay_keyring_username(norm_url)
        legacy_user = _legacy_relay_keyring_username(norm_url)
        with self._lock:
            atomic_io.unlink(self.role_path, missing_ok=True)
            self._forget(user)
            kr = _usable_keyring()
            if kr is not None:
                try:
                    raw_legacy = kr.get_password(KEYRING_SERVICE, legacy_user)
                    if raw_legacy:
                        parsed = json.loads(raw_legacy)
                        if isinstance(parsed, dict) and parsed.get("relay_url") == norm_url:
                            kr.delete_password(KEYRING_SERVICE, legacy_user)
                except Exception:  # noqa: BLE001
                    pass
            existing = self._read_auth_file()
            legacy_entry = existing.get(legacy_user)
            if isinstance(legacy_entry, dict) and legacy_entry.get("relay_url") == norm_url:
                existing.pop(legacy_user, None)
                self._write_auth_file(existing)

    # ── Atomic JTI Replay Cache ───────────────────────────────────────────────

    def check_and_record_jti(self, jti: str, expires_at: int, *, now: int | None = None) -> bool:
        """Atomically record ``jti`` if unseen/expired. Returns True once, False on replay."""
        if not isinstance(jti, str) or not jti:
            return False
        ts = int(time.time()) if now is None else int(now)
        exp = max(int(expires_at), ts + 1)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._jti_writes += 1
                # Always prune expired row for this key and periodically sweep table.
                self._conn.execute(
                    "DELETE FROM seen_jti WHERE jti = ? AND expires_at <= ?",
                    (jti, ts),
                )
                if self._jti_writes % 64 == 0:
                    self._conn.execute("DELETE FROM seen_jti WHERE expires_at <= ?", (ts,))
                cur = self._conn.execute(
                    "INSERT OR IGNORE INTO seen_jti (jti, expires_at) VALUES (?, ?)",
                    (jti, exp),
                )
                inserted = cur.rowcount == 1
                self._conn.execute("COMMIT")
                return inserted
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    # ── Approved Clients ──────────────────────────────────────────────────────

    def is_client_approved(self, client_jkt: str) -> bool:
        if not isinstance(client_jkt, str) or not client_jkt:
            return False
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM approved_clients WHERE client_jkt = ?",
                (client_jkt,),
            ).fetchone()
        return row is not None

    def may_only_delegate(self, client_jkt: str) -> bool:
        """사람이 이 기기에 승인한 것은 에이전트에게 맡기기까지다. 원격 접속은 그것을 품지만 거꾸로는 아니라 다시 물어야 한다."""
        with self._lock:
            return client_jkt in self._load_json_map_locked(_DELEGATION_ONLY_KEY)

    def _set_delegation_only_locked(self, client_jkt: str, only: bool) -> None:
        limited = self._load_json_map_locked(_DELEGATION_ONLY_KEY)
        if only != (client_jkt in limited):
            if only:
                limited[client_jkt] = {}
            else:
                del limited[client_jkt]
            self._save_json_map_locked(_DELEGATION_ONLY_KEY, limited)

    def allow_remote_access(self, client_jkt: str) -> None:
        """맞는 일회용 코드는 원격 접속을 승인한다(D725). 그 전에 맡기기만 승인했던 기기도 그렇다."""
        with self._lock:
            self._set_delegation_only_locked(client_jkt, False)

    def get_approved_client(self, client_jkt: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM approved_clients WHERE client_jkt = ?",
                (client_jkt,),
            ).fetchone()
        return dict(row) if row is not None else None

    def get_approved_client_jwk(self, client_jkt: str) -> dict[str, str] | None:
        """Return the locally pinned public EC P-256 JWK for an approved client, verified against client_jkt."""
        row = self.get_approved_client(client_jkt)
        if row is None:
            return None
        raw = row.get("client_jwk_json")
        if not isinstance(raw, str) or not raw.strip():
            return None
        try:
            canonical = _validate_and_serialize_client_jwk(raw, client_jkt)
            return json.loads(canonical)
        except ValueError:
            return None

    def approve_client(
        self,
        *,
        client_jkt: str,
        client_device_id: str,
        client_label: str,
        client_jwk: Mapping[str, Any] | str,
        engine_client_id: str | None = None,
        owner_user_id: str = "",
        now: int | None = None,
    ) -> dict[str, Any]:
        ts = int(time.time()) if now is None else int(now)
        jwk_json = _validate_and_serialize_client_jwk(client_jwk, client_jkt)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    """
                    INSERT INTO approved_clients (
                        client_jkt, client_device_id, client_label, client_jwk_json,
                        engine_client_id, approved_at, last_used_at, owner_user_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(client_jkt) DO UPDATE SET
                        client_device_id = excluded.client_device_id,
                        client_label = excluded.client_label,
                        client_jwk_json = excluded.client_jwk_json,
                        engine_client_id = COALESCE(excluded.engine_client_id, approved_clients.engine_client_id),
                        last_used_at = excluded.last_used_at
                    """,
                    (client_jkt, client_device_id, client_label, jwk_json, engine_client_id, ts, ts, owner_user_id),
                )
                row = self._conn.execute(
                    "SELECT * FROM approved_clients WHERE client_jkt = ?",
                    (client_jkt,),
                ).fetchone()
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        assert row is not None
        return dict(row)

    def touch_approved_client(
        self,
        client_jkt: str,
        *,
        engine_client_id: str | None = None,
        now: int | None = None,
    ) -> None:
        ts = int(time.time()) if now is None else int(now)
        with self._lock:
            self._conn.execute(
                """
                UPDATE approved_clients
                SET last_used_at = ?,
                    engine_client_id = COALESCE(?, engine_client_id)
                WHERE client_jkt = ?
                """,
                (ts, engine_client_id, client_jkt),
            )

    def bind_approved_client(self, client_jkt: str, owner_user_id: str) -> None:
        """사람이 요청한 연결의 답이 전달된 뒤에만 기존 승인을 지금 계정에 묶는다."""
        with self._lock:
            self._conn.execute(
                "UPDATE approved_clients SET owner_user_id = ? WHERE client_jkt = ?", (owner_user_id, client_jkt)
            )

    def list_approved_clients(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT client_jkt, client_device_id, client_label, engine_client_id, approved_at, last_used_at
                FROM approved_clients
                ORDER BY approved_at DESC, client_jkt ASC
                """
            ).fetchall()
        return [dict(r) for r in rows]

    def client_jkts_for_device(self, device_id: str) -> list[str]:
        """지정한 컴퓨터(client_device_id)의 영구 승인과 미확정 임시 승인 열쇠 지문을 모두 돌려준다(D924)."""
        if not isinstance(device_id, str) or not device_id:
            return []
        jkts: list[str] = []
        seen: set[str] = set()
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT client_jkt
                FROM approved_clients
                WHERE client_device_id = ?
                ORDER BY approved_at ASC, client_jkt ASC
                """,
                (device_id,),
            ).fetchall()
            for r in rows:
                jkt = str(r["client_jkt"])
                if jkt and jkt not in seen:
                    seen.add(jkt)
                    jkts.append(jkt)
            for jkt, rec in self._load_provisional_map_locked().items():
                if rec.get("client_device_id") == device_id and jkt and jkt not in seen:
                    seen.add(jkt)
                    jkts.append(jkt)
        return jkts

    def expire_device_approvals(self, device_id: str) -> None:
        """지운 컴퓨터가 낸 승인 대기 카드와 아직 받아 가지 않은 승인 카드를 닫는다(D924)."""
        if not isinstance(device_id, str) or not device_id:
            return
        with self._lock:
            self._conn.execute(
                "UPDATE pending_approvals SET status = 'removed' WHERE client_device_id = ? AND status IN ('pending', 'approved')",
                (device_id,),
            )

    def is_removal_handled(self, owner_user_id: str, device_id: str, removed_at: int) -> bool:
        """이 계정에서 해당 컴퓨터의 지우기 알림을 이미 처리했는지 확인한다(D924). 로컬 시계는 보지 않는다."""
        if not owner_user_id or not device_id or type(removed_at) is not int or removed_at <= 0:
            return False
        key = _removal_notice_key(owner_user_id, device_id)
        with self._lock:
            rec = self._load_json_map_locked(_HANDLED_REMOVED_DEVICES_KEY).get(key)
        if rec is None:
            return False
        seen = rec.get("removed_at")
        return type(seen) is int and seen >= removed_at

    def mark_removal_handled(self, owner_user_id: str, device_id: str, removed_at: int) -> None:
        """승인을 모두 거둔 뒤에 처리 완료로 적고, settings 기록이 목록 상한을 넘지 않게 정리한다(D924)."""
        if not owner_user_id or not device_id or type(removed_at) is not int or removed_at <= 0:
            return
        key = _removal_notice_key(owner_user_id, device_id)
        limit = max(1, int(MAX_HANDLED_REMOVED_DEVICES))
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                cur = self._load_json_map_locked(_HANDLED_REMOVED_DEVICES_KEY)
                existing = cur.get(key)
                prev_at = existing.get("removed_at") if isinstance(existing, Mapping) else None
                next_at = max(removed_at, prev_at) if type(prev_at) is int else removed_at
                max_order = max(
                    (int(v.get("order")) for v in cur.values() if type(v.get("order")) is int),
                    default=0,
                )
                cur[key] = {"removed_at": next_at, "order": max_order + 1}
                if len(cur) > limit:
                    ranked = sorted(
                        cur.items(),
                        key=lambda item: (
                            item[1].get("removed_at") if type(item[1].get("removed_at")) is int else 0,
                            item[1].get("order") if type(item[1].get("order")) is int else 0,
                        ),
                        reverse=True,
                    )
                    cur = dict(ranked[:limit])
                self._save_json_map_locked(_HANDLED_REMOVED_DEVICES_KEY, cur)
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def _load_json_map_locked(self, key: str) -> dict[str, dict[str, Any]]:
        row = self._conn.execute(
            "SELECT value_json FROM settings WHERE key = ?",
            (key,),
        ).fetchone()
        if row is None:
            return {}
        try:
            parsed = json.loads(row["value_json"])
        except (ValueError, TypeError):
            return {}
        if not isinstance(parsed, dict):
            return {}
        return {str(k): dict(v) for k, v in parsed.items() if isinstance(k, str) and isinstance(v, Mapping)}

    def _save_json_map_locked(self, key: str, data: Mapping[str, Mapping[str, Any]]) -> None:
        if not data:
            self._conn.execute("DELETE FROM settings WHERE key = ?", (key,))
            return
        serialized = json.dumps(
            {str(k): dict(v) for k, v in data.items()},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        self._conn.execute(
            """
            INSERT INTO settings (key, value_json) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
            """,
            (key, serialized),
        )

    def _load_provisional_map_locked(self) -> dict[str, dict[str, Any]]:
        return self._load_json_map_locked(_PROVISIONAL_PAIRINGS_KEY)

    def _save_provisional_map_locked(self, data: Mapping[str, Mapping[str, Any]]) -> None:
        self._save_json_map_locked(_PROVISIONAL_PAIRINGS_KEY, data)

    def _remove_provisional_locked(self, client_jkt: str) -> dict[str, Any] | None:
        cur = self._load_provisional_map_locked()
        removed = cur.pop(client_jkt, None)
        if removed is not None:
            self._save_provisional_map_locked(cur)
        return removed

    def save_provisional_client(
        self,
        *,
        client_jkt: str,
        client_device_id: str,
        client_label: str,
        client_jwk: Mapping[str, Any] | str,
        owner_user_id: str = "",
        credential_id: str | None = None,
        engine_client_id: str | None = None,
        now: int | None = None,
    ) -> dict[str, Any]:
        """스키마 변경 없이 미확정 코드 페어링 상태를 영구 승인(approved_clients)과 분리해 기록한다.

        같은 기기의 옛 기록이 다른 자격을 들고 있었다면 그 자격은 버리지 않고 회수 대기열로 옮기고
        ``displaced_credential_id`` 로 알려 준다.
        """
        ts = int(time.time()) if now is None else int(now)
        jwk_json = _validate_and_serialize_client_jwk(client_jwk, client_jkt)
        entry: dict[str, Any] = {
            "client_jkt": client_jkt,
            "client_device_id": client_device_id,
            "client_label": client_label,
            "client_jwk_json": jwk_json,
            "owner_user_id": owner_user_id,
            "credential_id": credential_id,
            "engine_client_id": engine_client_id,
            "created_at": ts,
        }
        displaced: str | None = None
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                cur = self._load_provisional_map_locked()
                previous = cur.get(client_jkt)
                old_cred = str((previous or {}).get("credential_id") or "").strip()
                if old_cred and old_cred != (credential_id or ""):
                    self._add_credential_withdrawal_locked(old_cred, client_jkt, ts)
                    displaced = old_cred
                cur[client_jkt] = entry
                self._save_provisional_map_locked(cur)
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        return {**entry, "displaced_credential_id": displaced}

    def get_provisional_client(self, client_jkt: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self._load_provisional_map_locked().get(client_jkt)
        return dict(rec) if rec is not None else None

    def list_provisional_clients(self) -> list[dict[str, Any]]:
        """끝나지 못한 임시 승인을 지우지 않고 읽는다. 정리는 Chat 의 답을 받은 뒤 ``settle_provisional_client`` 가 한다."""
        with self._lock:
            return [dict(rec) for rec in self._load_provisional_map_locked().values()]

    def settle_provisional_client(
        self,
        client_jkt: str,
        *,
        credential_id: str | None,
        withdraw_credential: bool,
        revoke_device: bool,
        engine_client_id: str | None = None,
        now: int | None = None,
    ) -> dict[str, Any]:
        """끝나지 못한 임시 승인 하나를 한 트랜잭션에서 접는다.

        임시 기록을 지우는 순간 남은 일도 같이 적는다. 아직 거두지 못한 자격은 자격 회수 대기열에, 기기 전체를
        끊어야 하면 철회 대기열에 넣는다. 그 사이 사람이 승인해 approved_clients 에 행이 있으면 그 승인은 그대로
        두고 기기 철회도 적지 않는다. 기록은 같은 자격의 것일 때만 지운다.
        """
        ts = int(time.time()) if now is None else int(now)
        cred = (credential_id or "").strip()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                cur = self._load_provisional_map_locked()
                rec = cur.get(client_jkt)
                removed: dict[str, Any] | None = None
                if rec is not None and str(rec.get("credential_id") or "").strip() == cred:
                    removed = cur.pop(client_jkt)
                    self._save_provisional_map_locked(cur)
                approved = (
                    self._conn.execute(
                        "SELECT 1 FROM approved_clients WHERE client_jkt = ?",
                        (client_jkt,),
                    ).fetchone()
                    is not None
                )
                queued = revoke_device and not approved
                if queued:
                    self._conn.execute(
                        """
                        INSERT INTO pending_revocations (client_jkt, engine_client_id, created_at, attempts)
                        VALUES (?, ?, ?, 0)
                        ON CONFLICT(client_jkt) DO UPDATE SET
                            engine_client_id = COALESCE(excluded.engine_client_id, pending_revocations.engine_client_id)
                        """,
                        (client_jkt, engine_client_id, ts),
                    )
                if withdraw_credential and cred:
                    self._add_credential_withdrawal_locked(cred, client_jkt, ts)
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        return {"approved": approved, "removed": removed, "revocation_queued": queued}

    # ── Credential Withdrawal Queue ───────────────────────────────────────────
    # 전달되지 못한 자격 하나하나를 Chat 이 거두었다고(또는 이미 쓰였다고) 답할 때까지 들고 있는다. 재시작해도 남는다.

    def _add_credential_withdrawal_locked(self, credential_id: str, client_jkt: str | None, ts: int) -> None:
        cur = self._load_json_map_locked(_CREDENTIAL_WITHDRAWALS_KEY)
        entry = cur.get(credential_id)
        if entry is None:
            cur[credential_id] = {"credential_id": credential_id, "client_jkt": client_jkt or None, "created_at": ts}
        elif client_jkt and not entry.get("client_jkt"):
            entry["client_jkt"] = client_jkt
        else:
            return
        self._save_json_map_locked(_CREDENTIAL_WITHDRAWALS_KEY, cur)

    def add_credential_withdrawal(
        self,
        credential_id: str,
        *,
        client_jkt: str | None = None,
        now: int | None = None,
    ) -> None:
        cred = (credential_id or "").strip()
        if not cred:
            return
        ts = int(time.time()) if now is None else int(now)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._add_credential_withdrawal_locked(cred, client_jkt, ts)
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def remove_credential_withdrawal(self, credential_id: str) -> bool:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                cur = self._load_json_map_locked(_CREDENTIAL_WITHDRAWALS_KEY)
                removed = cur.pop(credential_id, None) is not None
                if removed:
                    self._save_json_map_locked(_CREDENTIAL_WITHDRAWALS_KEY, cur)
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        return removed

    def list_credential_withdrawals(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(v) for v in self._load_json_map_locked(_CREDENTIAL_WITHDRAWALS_KEY).values()]

    def get_credential_withdrawal(self, credential_id: str) -> dict[str, Any] | None:
        with self._lock:
            entry = self._load_json_map_locked(_CREDENTIAL_WITHDRAWALS_KEY).get(credential_id)
        return dict(entry) if entry is not None else None

    def promote_provisional_client(
        self,
        *,
        client_jkt: str,
        client_device_id: str,
        client_label: str,
        client_jwk: Mapping[str, Any] | str,
        engine_client_id: str | None = None,
        withdraw_credential_id: str | None = None,
        keep_owner: bool = True,
        now: int | None = None,
    ) -> dict[str, Any]:
        """전달·사용이 확정된 임시 승인을 하나의 트랜잭션에서 영구 승인(approved_clients)으로 승격한다.

        ``withdraw_credential_id`` 가 있으면 그 자격의 회수 의무도 같은 트랜잭션에 적는다. 승격만 남고 의무가 사라지는
        틈이 없다.
        """
        ts = int(time.time()) if now is None else int(now)
        jwk_json = _validate_and_serialize_client_jwk(client_jwk, client_jkt)
        withdraw = (withdraw_credential_id or "").strip()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                provisional = self._remove_provisional_locked(client_jkt)
                owner_user_id = ((provisional or {}).get("owner_user_id") or "") if keep_owner else ""
                self._set_delegation_only_locked(client_jkt, False)
                if withdraw:
                    self._add_credential_withdrawal_locked(withdraw, client_jkt, ts)
                self._conn.execute(
                    """
                    INSERT INTO approved_clients (
                        client_jkt, client_device_id, client_label, client_jwk_json,
                        engine_client_id, approved_at, last_used_at, owner_user_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(client_jkt) DO UPDATE SET
                        client_device_id = excluded.client_device_id,
                        client_label = excluded.client_label,
                        client_jwk_json = excluded.client_jwk_json,
                        engine_client_id = COALESCE(excluded.engine_client_id, approved_clients.engine_client_id),
                        last_used_at = excluded.last_used_at
                    """,
                    (client_jkt, client_device_id, client_label, jwk_json, engine_client_id, ts, ts, owner_user_id),
                )
                row = self._conn.execute(
                    "SELECT * FROM approved_clients WHERE client_jkt = ?",
                    (client_jkt,),
                ).fetchone()
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        assert row is not None
        return dict(row)

    def revoke_client_atomic(
        self,
        client_jkt: str,
        *,
        now: int | None = None,
    ) -> dict[str, Any] | None:
        """Atomically delete ``approved_clients`` row and enqueue ``pending_revocations`` in one transaction."""
        ts = int(time.time()) if now is None else int(now)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute(
                    "SELECT * FROM approved_clients WHERE client_jkt = ?",
                    (client_jkt,),
                ).fetchone()
                removed_prov = self._remove_provisional_locked(client_jkt)
                if row is None and removed_prov is None:
                    self._conn.execute("COMMIT")
                    return None
                source = row if row is not None else removed_prov
                assert source is not None
                engine_client_id = (
                    str(source["engine_client_id"])
                    if source["engine_client_id"]
                    else None
                )
                if row is not None:
                    self._conn.execute(
                        "DELETE FROM approved_clients WHERE client_jkt = ?",
                        (client_jkt,),
                    )
                    # 뺀 기기의 것은 남기지 않는다 - 맡기기만 승인된 기기는 원격 접속을 묻는 카드를 띄워 두었을 수 있다.
                    self._set_delegation_only_locked(client_jkt, False)
                    self._conn.execute(
                        "UPDATE pending_approvals SET status = 'expired' WHERE client_jkt = ? AND status = 'pending'",
                        (client_jkt,),
                    )
                self._conn.execute(
                    """
                    INSERT INTO pending_revocations (client_jkt, engine_client_id, created_at, attempts)
                    VALUES (?, ?, ?, 0)
                    ON CONFLICT(client_jkt) DO UPDATE SET
                        engine_client_id = COALESCE(excluded.engine_client_id, pending_revocations.engine_client_id)
                    """,
                    (client_jkt, engine_client_id, ts),
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        return dict(source)

    # ── Persistent Engine Revocation Queue ────────────────────────────────────

    def enqueue_pending_revocation(
        self,
        client_jkt: str,
        *,
        engine_client_id: str | None = None,
        now: int | None = None,
    ) -> dict[str, Any]:
        ts = int(time.time()) if now is None else int(now)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    """
                    INSERT INTO pending_revocations (client_jkt, engine_client_id, created_at, attempts)
                    VALUES (?, ?, ?, 0)
                    ON CONFLICT(client_jkt) DO UPDATE SET
                        engine_client_id = COALESCE(excluded.engine_client_id, pending_revocations.engine_client_id)
                    """,
                    (client_jkt, engine_client_id, ts),
                )
                row = self._conn.execute(
                    "SELECT * FROM pending_revocations WHERE client_jkt = ?",
                    (client_jkt,),
                ).fetchone()
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        assert row is not None
        return dict(row)

    def get_pending_revocation(self, client_jkt: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT client_jkt, engine_client_id, created_at, attempts FROM pending_revocations WHERE client_jkt = ?",
                (client_jkt,),
            ).fetchone()
        return dict(row) if row is not None else None

    def record_pending_revocation_attempt(self, client_jkt: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE pending_revocations SET attempts = attempts + 1 WHERE client_jkt = ?",
                (client_jkt,),
            )

    def list_pending_revocations(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT client_jkt, engine_client_id, created_at, attempts FROM pending_revocations ORDER BY created_at ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def remove_pending_revocation(self, client_jkt: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM pending_revocations WHERE client_jkt = ?",
                (client_jkt,),
            )
            return cur.rowcount > 0

    # ── Pending Approvals ─────────────────────────────────────────────────────

    def _expire_stale_approvals_locked(self, now: int) -> None:
        self._conn.execute(
            "UPDATE pending_approvals SET status = 'expired' WHERE status = 'pending' AND (expires_at <= ? OR owner_user_id = '')",
            (now,),
        )

    def consume_recent_denial(self, client_jkt: str, *, now: int | None = None) -> bool:
        """If ``client_jkt`` has an unnotified unexpired denial, consume it and return True."""
        ts = int(time.time()) if now is None else int(now)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._expire_stale_approvals_locked(ts)
                row = self._conn.execute(
                    """
                    SELECT approval_id FROM pending_approvals
                    WHERE client_jkt = ? AND status = 'denied' AND expires_at > ?
                    ORDER BY created_at DESC LIMIT 1
                    """,
                    (client_jkt, ts),
                ).fetchone()
                if row is None:
                    self._conn.execute("COMMIT")
                    return False
                self._conn.execute(
                    "UPDATE pending_approvals SET status = 'denied_notified' WHERE approval_id = ?",
                    (row["approval_id"],),
                )
                self._conn.execute("COMMIT")
                return True
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    @staticmethod
    def _approval_allowed_locked(
        device_id: str, owner_user_id: str, unchanged: Callable[[str], bool] | None,
    ) -> bool:
        """카드를 쓰거나 승인하는 거래 안에서 계정과 요청이 도착한 뒤의 끊김을 함께 확인한다."""
        return bool(owner_user_id and (unchanged is None or unchanged(device_id)))

    def create_or_get_pending_approval(
        self,
        *,
        client_jkt: str,
        client_device_id: str,
        client_label: str,
        client_jwk: Mapping[str, Any] | str,
        verification_code: str,
        requested_role: str = "client",
        owner_user_id: str,
        unchanged: Callable[[str], bool] | None = None,
        waiting_for: str = "",
        ttl_s: int = cp.PENDING_APPROVAL_TTL_S,
        now: int | None = None,
    ) -> dict[str, Any] | None:
        ts = int(time.time()) if now is None else int(now)
        role = requested_role if requested_role in ("client", "peer") else "client"
        jwk_json = _validate_and_serialize_client_jwk(client_jwk, client_jkt)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._expire_stale_approvals_locked(ts)
                if not self._approval_allowed_locked(client_device_id, owner_user_id, unchanged):
                    self._conn.execute("COMMIT")
                    return None
                if waiting_for:
                    # 조회는 서명한 카드 한 장만 읽는다. 다른 역할이나 새 요청의 카드는 건드리지 않는다.
                    row = self._conn.execute(
                        """SELECT * FROM pending_approvals WHERE approval_id = ? AND status = 'pending'
                           AND client_jkt = ? AND client_device_id = ? AND owner_user_id = ? AND requested_role = ?""",
                        (waiting_for, client_jkt, client_device_id, owner_user_id, role),
                    ).fetchone()
                    self._conn.execute("COMMIT")
                    return dict(row) if row else None
                # 화면에 뜬 카드는 거기 보인 것만 뜻한다. 다른 것을 청하거나 다른 계정으로 청하면 그 카드를 닫고 새 번호로 묻는다.
                self._conn.execute(
                    "UPDATE pending_approvals SET status = 'expired' WHERE client_jkt = ? AND status = 'pending' AND (requested_role <> ? OR owner_user_id <> ?)",
                    (client_jkt, role, owner_user_id),
                )
                existing = self._conn.execute(
                    """
                    SELECT * FROM pending_approvals
                    WHERE client_jkt = ? AND status = 'pending' AND expires_at > ?
                    ORDER BY created_at DESC LIMIT 1
                    """,
                    (client_jkt, ts),
                ).fetchone()
                if existing is not None:
                    self._conn.execute(
                        """
                        UPDATE pending_approvals
                        SET client_device_id = ?, client_label = ?, client_jwk_json = ?, requested_role = ?
                        WHERE approval_id = ?
                        """,
                        (client_device_id, client_label, jwk_json, role, existing["approval_id"]),
                    )
                    updated = self._conn.execute(
                        "SELECT * FROM pending_approvals WHERE approval_id = ?",
                        (existing["approval_id"],),
                    ).fetchone()
                    self._conn.execute("COMMIT")
                    assert updated is not None
                    return dict(updated)

                approval_id = "apr_" + secrets.token_hex(12)
                expires_at = ts + int(ttl_s)
                self._conn.execute(
                    """
                    INSERT INTO pending_approvals (
                        approval_id, client_jkt, client_device_id, client_label, client_jwk_json,
                        verification_code, requested_role, created_at, expires_at, status, owner_user_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                    """,
                    (
                        approval_id,
                        client_jkt,
                        client_device_id,
                        client_label,
                        jwk_json,
                        verification_code,
                        role,
                        ts,
                        expires_at,
                        owner_user_id,
                    ),
                )
                row = self._conn.execute(
                    "SELECT * FROM pending_approvals WHERE approval_id = ?",
                    (approval_id,),
                ).fetchone()
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        assert row is not None
        return dict(row)

    def list_pending_approvals(self, *, now: int | None = None) -> list[dict[str, Any]]:
        ts = int(time.time()) if now is None else int(now)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._expire_stale_approvals_locked(ts)
                rows = self._conn.execute(
                    """
                    SELECT approval_id, client_device_id, client_label, client_jkt,
                           verification_code, requested_role, created_at, expires_at, status
                    FROM pending_approvals
                    WHERE status = 'pending' AND expires_at > ?
                    ORDER BY created_at DESC
                    """,
                    (ts,),
                ).fetchall()
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        return [dict(r) for r in rows]

    def expire_pending_approvals(self) -> None:
        """로그아웃한 계정으로 청한 카드는 다음 계정의 화면에 남지 않는다."""
        with self._lock:
            self._conn.execute("UPDATE pending_approvals SET status = 'expired' WHERE status = 'pending'")

    def approve_pending(
        self, approval_id: str, *, owner_user_id: str, unchanged: Callable[[str], bool] | None = None,
        now: int | None = None,
    ) -> dict[str, Any] | None:
        """`owner_user_id` 는 지금 로그인한 계정이다. 다른 계정으로 청한 카드는 승인하지 않는다."""
        ts = int(time.time()) if now is None else int(now)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._expire_stale_approvals_locked(ts)
                row = self._conn.execute(
                    "SELECT * FROM pending_approvals WHERE approval_id = ?",
                    (approval_id,),
                ).fetchone()
                if (row is None or row["status"] != "pending" or int(row["expires_at"]) <= ts
                        or row["owner_user_id"] != owner_user_id
                        or not self._approval_allowed_locked(row["client_device_id"], owner_user_id, unchanged)):
                    self._conn.execute("COMMIT")
                    return None
                try:
                    jwk_json = _validate_and_serialize_client_jwk(row["client_jwk_json"], row["client_jkt"])
                except ValueError:
                    self._conn.execute("COMMIT")
                    return None
                self._conn.execute(
                    "UPDATE pending_approvals SET status = 'approved' WHERE approval_id = ?",
                    (approval_id,),
                )
                if row["requested_role"] != "peer":
                    self._set_delegation_only_locked(row["client_jkt"], False)
                elif not self.is_client_approved(row["client_jkt"]):
                    self._set_delegation_only_locked(row["client_jkt"], True)
                self._conn.execute(
                    """
                    INSERT INTO approved_clients (
                        client_jkt, client_device_id, client_label, client_jwk_json,
                        engine_client_id, approved_at, last_used_at, owner_user_id
                    ) VALUES (?, ?, ?, ?, NULL, ?, ?, ?)
                    ON CONFLICT(client_jkt) DO UPDATE SET
                        client_device_id = excluded.client_device_id,
                        client_label = excluded.client_label,
                        client_jwk_json = excluded.client_jwk_json,
                        last_used_at = excluded.last_used_at,
                        owner_user_id = CASE WHEN ? = 'peer' THEN approved_clients.owner_user_id ELSE excluded.owner_user_id END
                    """,
                    (row["client_jkt"], row["client_device_id"], row["client_label"], jwk_json,
                     ts, ts, owner_user_id, row["requested_role"]),
                )
                updated = self._conn.execute(
                    "SELECT * FROM pending_approvals WHERE approval_id = ?",
                    (approval_id,),
                ).fetchone()
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        return dict(updated) if updated is not None else None

    def waited_approval(
        self, approval_id: str, *, client_jkt: str, client_device_id: str, owner_user_id: str, requested_role: str,
        now: int | None = None,
    ) -> str:
        """기다리던 요청의 카드가 지금 어떤 상태인지. 그 요청의 카드가 아니면 빈 글이다."""
        with self._lock:
            self._expire_stale_approvals_locked(int(time.time()) if now is None else int(now))
            row = self._conn.execute(
                """SELECT status FROM pending_approvals WHERE approval_id = ?
                   AND client_jkt = ? AND client_device_id = ? AND owner_user_id = ? AND requested_role = ?""",
                (approval_id, client_jkt, client_device_id, owner_user_id, requested_role),
            ).fetchone()
        return str(row["status"]) if row is not None else ""

    def close_pending_approval(self, client_jkt: str) -> None:
        """This device got in another way, so there is nothing left to approve. One that may only delegate still waits for remote access."""
        with self._lock:
            self._conn.execute(
                "UPDATE pending_approvals SET status = 'approved' WHERE client_jkt = ? AND status = 'pending' AND (? OR requested_role = 'peer')",
                (client_jkt, not self.may_only_delegate(client_jkt)),
            )

    def deny_pending(self, approval_id: str, *, now: int | None = None) -> dict[str, Any] | None:
        ts = int(time.time()) if now is None else int(now)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._expire_stale_approvals_locked(ts)
                row = self._conn.execute(
                    "SELECT * FROM pending_approvals WHERE approval_id = ?",
                    (approval_id,),
                ).fetchone()
                if row is None or row["status"] != "pending":
                    self._conn.execute("COMMIT")
                    return None
                self._conn.execute(
                    "UPDATE pending_approvals SET status = 'denied' WHERE approval_id = ?",
                    (approval_id,),
                )
                updated = self._conn.execute(
                    "SELECT * FROM pending_approvals WHERE approval_id = ?",
                    (approval_id,),
                ).fetchone()
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        return dict(updated) if updated is not None else None

    # ── Saved Remote Devices ──────────────────────────────────────────────────

    @staticmethod
    def _row_to_saved(row: sqlite3.Row) -> dict[str, Any]:
        try:
            endpoints = json.loads(row["direct_endpoints_json"])
            if not isinstance(endpoints, list):
                endpoints = []
        except (ValueError, TypeError):
            endpoints = []
        return {
            "device_id": row["device_id"],
            "name": row["name"],
            "public_key_ed25519": row["public_key_ed25519"],
            "engine_signing_public_key": row["engine_signing_public_key"],
            "engine_environment_id": row["engine_environment_id"],
            "relay_url": row["relay_url"],
            "direct_endpoints": [str(ep) for ep in endpoints if isinstance(ep, str)],
            "local_proxy_port": int(row["local_proxy_port"]),
            "peer_linked": bool(row["peer_linked"]),
            "auto_connect": bool(row["auto_connect"]),
            "owner_user_id": row["owner_user_id"],
            "created_at": int(row["created_at"]),
            "last_connected_at": int(row["last_connected_at"]) if row["last_connected_at"] is not None else None,
        }

    def upsert_saved_device(
        self,
        *,
        device_id: str,
        name: str,
        engine_environment_id: str,
        local_proxy_port: int,
        public_key_ed25519: str | None = None,
        engine_signing_public_key: str | None = None,
        relay_url: str | None = None,
        direct_endpoints: Sequence[str] = (),
        peer_linked: bool | None = None,
        auto_connect: bool | None = None,
        owner_user_id: str = "",
        manual_connect: bool = False,
        manual_delegation: bool = False,
        now: int | None = None,
    ) -> dict[str, Any]:
        ts = int(time.time()) if now is None else int(now)
        endpoints_json = json.dumps(list(direct_endpoints), separators=(",", ":"))
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                existing = self._conn.execute(
                    "SELECT * FROM saved_remote_devices WHERE device_id = ?",
                    (device_id,),
                ).fetchone()
                if existing is not None:
                    # 위임은 그 환경에만 했다. 같은 컴퓨터라도 엔진의 환경이 바뀌면 옛 표시를 물려주지 않는다.
                    same = existing["engine_environment_id"] == engine_environment_id
                    next_peer = int(bool(peer_linked) if peer_linked is not None else same and existing["peer_linked"])
                    next_auto = int(bool(auto_connect)) if auto_connect is not None else int(existing["auto_connect"])
                    self._conn.execute(
                        """
                        UPDATE saved_remote_devices
                        SET name = ?,
                            public_key_ed25519 = COALESCE(?, public_key_ed25519),
                            engine_signing_public_key = COALESCE(?, engine_signing_public_key),
                            engine_environment_id = ?,
                            relay_url = ?,
                            direct_endpoints_json = ?,
                            local_proxy_port = ?,
                            peer_linked = ?,
                            auto_connect = ?,
                            owner_user_id = ?,
                            last_connected_at = ?
                        WHERE device_id = ?
                        """,
                        (
                            name,
                            public_key_ed25519,
                            engine_signing_public_key,
                            engine_environment_id,
                            relay_url,
                            endpoints_json,
                            int(local_proxy_port),
                            next_peer,
                            next_auto,
                            owner_user_id if manual_connect or manual_delegation else existing["owner_user_id"],
                            ts,
                            device_id,
                        ),
                    )
                else:
                    self._conn.execute(
                        """
                        INSERT INTO saved_remote_devices (
                            device_id, name, public_key_ed25519, engine_signing_public_key,
                            engine_environment_id, relay_url, direct_endpoints_json,
                            local_proxy_port, peer_linked, auto_connect, owner_user_id, created_at, last_connected_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            device_id,
                            name,
                            public_key_ed25519,
                            engine_signing_public_key,
                            engine_environment_id,
                            relay_url,
                            endpoints_json,
                            int(local_proxy_port),
                            int(bool(peer_linked)) if peer_linked is not None else 0,
                            int(bool(auto_connect)) if auto_connect is not None else 1,
                            owner_user_id,
                            ts,
                            ts,
                        ),
                    )
                if manual_connect:
                    self._conn.execute("DELETE FROM disconnected_devices WHERE device_id = ?", (device_id,))
                row = self._conn.execute(
                    "SELECT * FROM saved_remote_devices WHERE device_id = ?",
                    (device_id,),
                ).fetchone()
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        assert row is not None
        return self._row_to_saved(row)

    def get_saved_device(self, device_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM saved_remote_devices WHERE device_id = ?",
                (device_id,),
            ).fetchone()
        return self._row_to_saved(row) if row is not None else None

    def list_saved_devices(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM saved_remote_devices ORDER BY created_at ASC, device_id ASC"
            ).fetchall()
        return [self._row_to_saved(r) for r in rows]

    def delete_saved_device(self, device_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM saved_remote_devices WHERE device_id = ?",
                (device_id,),
            )
            return cur.rowcount > 0

    def enqueue_peer_unlink(self, environment_id: str) -> None:
        """엔진이 위임을 지울 때 쓰는 번호만 남긴다. 컴퓨터의 주소와 함께 지우지 않는다.

        표시도 함께 내린다. 이 표를 모르는 0.7.8 이 그 뒤에 새로 위임하면 표시만 다시 서고, 다음에 열 때 옛 철회를 버린다.
        """
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            self.set_peer_linked_by_env(environment_id, False)
            self._conn.execute("INSERT OR IGNORE INTO pending_peer_unlinks VALUES (?)", (environment_id,))

    def list_pending_peer_unlinks(self) -> list[str]:
        with self._lock:
            return [row[0] for row in self._conn.execute("SELECT environment_id FROM pending_peer_unlinks")]

    def settle_peer_link(self, environment_id: str, *, linked_device: str | None = None) -> None:
        """철회에 성공했거나 새 위임이 자리를 대신하면 이전 철회와 표시를 한 거래로 정리한다."""
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            if linked_device is None:
                self.set_peer_linked_by_env(environment_id, False)
            else:
                self._conn.execute(
                    "UPDATE saved_remote_devices SET peer_linked = 1 WHERE device_id = ? AND engine_environment_id = ?",
                    (linked_device, environment_id),
                )
            self._conn.execute("DELETE FROM pending_peer_unlinks WHERE environment_id = ?", (environment_id,))

    def set_peer_linked(self, device_id: str, linked: bool) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE saved_remote_devices SET peer_linked = ? WHERE device_id = ?",
                (1 if linked else 0, device_id),
            )

    def set_peer_linked_by_env(self, environment_id: str, linked: bool) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE saved_remote_devices SET peer_linked = ? WHERE engine_environment_id = ?",
                (1 if linked else 0, environment_id),
            )

    def disconnect_device(self, device_id: str, *, both_directions: bool = False) -> None:
        """주소가 없어도 끊은 기록을 남긴다. 지우기를 누르면 한 트랜잭션에서 양쪽 자동 연결을 막는다."""
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            if not device_id.startswith("direct_"):
                self._conn.execute("INSERT OR IGNORE INTO disconnected_devices (device_id) VALUES (?)", (device_id,))
            self._conn.execute("UPDATE saved_remote_devices SET auto_connect = 0 WHERE device_id = ?", (device_id,))
            if both_directions:
                # 반대 방향 승인은 delete_device 가 이어서 revoke_client 로 거둔다(D924).
                # 그 사이 틈을 막기 위해 계정과 이 컴퓨터가 낸 카드를 한 트랜잭션에서 먼저 닫는다.
                self._conn.execute("UPDATE approved_clients SET owner_user_id = '' WHERE client_device_id = ?", (device_id,))
                self._conn.execute("UPDATE pending_approvals SET status = 'removed' WHERE client_device_id = ?", (device_id,))
                provisional = self._load_provisional_map_locked()
                changed = False
                for entry in provisional.values():
                    if entry.get("client_device_id") == device_id:
                        entry["owner_user_id"] = ""
                        changed = True
                if changed:
                    self._save_provisional_map_locked(provisional)

    def can_auto_connect(self, device_id: str, saved: Mapping[str, Any] | None, owner_user_id: str) -> bool:
        """목록, 서명한 재연결, 기동 시 프록시 복원이 함께 쓰는 판정(D887)."""
        if saved and not saved["auto_connect"]:
            return False
        if saved and not saved["relay_url"]:
            return True
        if not owner_user_id or (saved and saved["owner_user_id"] != owner_user_id):
            return False
        return not self.was_disconnected(device_id)

    def was_disconnected(self, device_id: str) -> bool:
        with self._lock:
            return self._conn.execute(
                "SELECT 1 FROM disconnected_devices WHERE device_id = ?", (device_id,)
            ).fetchone() is not None


__all__ = [
    "ConnectStore",
    "DEFAULT_RELAY_URL",
    "KEYRING_ENV",
    "KEYRING_SERVICE",
    "RELAY_URL_ENV",
    "default_connect_dir",
    "normalize_relay_url",
]
