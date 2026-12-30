"""Authentication, PKCE broker, JWKS verification, and RLS entitlement checks for Relay.

100% OSS-clean and standalone: never imports desktop Nabla modules and never uses
any privileged Supabase service-role key. Entitlement checks execute against
Supabase PostgREST using the user's own verified Supabase JWT under RLS.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import ssl
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlencode

import httpx
import jwt
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from backend.connect_protocol import (
    CLOCK_SKEW_S,
    PROTOCOL_VERSION,
    RELAY_ACCOUNT_JWT_TYP,
    b64url_encode,
    ed25519_private_key_from_pem,
    ed25519_private_key_to_pem,
    ed25519_public_jwk,
    ed25519_public_key_bytes,
    engine_account_claim,
    engine_account_key,
    generate_ed25519_keypair,
    google_picture,
    sign_account_role_proof,
    sign_engine_account_proof,
    sign_guest_proof,
    sign_mint_assertion,
    sign_pc_home_bind_proof,
)
from backend.connect_relay.config import RelayConfig

JWKS_TTL_S = 600.0
JWKS_REFETCH_GAP_S = 60.0
PENDING_LOGIN_TTL_S = 300.0
AUTH_CODE_TTL_S = 120.0
MAX_PENDING_LOGINS = 1024
HTTP_TIMEOUT_S = 10.0
MAX_RESPONSE_BYTES = 262_144
PREVIOUS_KEY_MAX_AGE_S = 7 * 86400
PREV_KEY_ROTATION_TTL_S = PREVIOUS_KEY_MAX_AGE_S
ENTITLEMENT_CACHE_TTL_S = 60.0
OAUTH_COOKIE_NAME = "nabla_connect_oauth"
GO_COOKIE_NAME = "nabla_connect_go"
_PAID_ENTITLEMENT_TIERS = frozenset({"pro", "team", "enterprise"})

_PKCE_CHALLENGE_RE = re.compile(r"^[A-Za-z0-9_-]{43,128}$")
_PKCE_VERIFIER_RE = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
_AUTH_CODE_RE = re.compile(r"^[A-Za-z0-9._~-]{1,512}$")
_OAUTH_STATE_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
_ACCOUNT_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_GOOGLE_SUB_RE = re.compile(r"^[!-~]{1,255}$")
_GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
_GOOGLE_ISSUERS = frozenset({"https://accounts.google.com", "accounts.google.com"})
_PC_HOME_USER_PROOF_MAX_AGE_S = 900
_ALG_FOR_KTY = {"EC": "ES256", "RSA": "RS256"}


class AuthError(Exception):
    """Structured authentication / authorization error mapped cleanly to HTTP/WS status."""

    def __init__(self, status_code: int, code: str, message: str | None = None) -> None:
        super().__init__(message or code)
        self.status_code = int(status_code)
        self.code = code
        self.message = message or code


@dataclass(frozen=True)
class VerifiedAccount:
    user_id: str
    email: str
    tier: str
    entitlement_ok: bool
    raw_token: str = field(default="", repr=False)
    picture: str = field(default="", repr=False)
    issued_at: int | None = None

    def profile(self, user: Any = None) -> dict[str, str]:
        """로그인 · 갱신 · 내 정보에 내보낼 필드만 고른다. Supabase 사용자 정보는 검증한 계정과 같을 때만 쓴다."""
        profile = {"user_id": self.user_id, "email": self.email, "tier": self.tier}
        picture = self.picture
        if isinstance(user, dict) and user.get("id") == self.user_id:
            identities = user.get("identities")
            if isinstance(identities, list):
                for identity in identities:
                    if isinstance(identity, dict) and identity.get("provider") == "google":
                        picture = google_picture(identity.get("identity_data")) or picture
                        break
            picture = picture or google_picture(user.get("user_metadata"))
        if picture:
            profile["picture"] = picture
        return profile


@lru_cache(maxsize=1)
def _tls_context() -> ssl.SSLContext:
    """Left alone, httpx reads the whole certificate store for every client it makes, and no tunnel moves meanwhile."""
    return httpx.create_ssl_context()


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _pkce_s256(verifier: str) -> str:
    return b64url_encode(hashlib.sha256(verifier.encode("ascii")).digest())


def _chmod_private(path: Path, mode: int) -> None:
    if os.name == "posix":
        try:
            os.chmod(path, mode)
        except OSError:
            pass


def _parse_iso_timestamp(raw: Any) -> float | None:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


# ── Sliding-Window Rate Limiter ───────────────────────────────────────────────


class SlidingWindowRateLimiter:
    """In-memory per-key sliding-window rate limiter."""

    def __init__(self, *, max_keys: int = 8192) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}
        self._max_keys = max_keys

    def allow(self, key: str, *, limit: int, window_s: float = 60.0, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else float(now)
        cutoff = ts - window_s
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                if len(self._buckets) >= self._max_keys:
                    # Prune expired buckets first; never evict active throttled keys.
                    stale = [k for k, dq in self._buckets.items() if not dq or dq[-1] <= cutoff]
                    for k in stale:
                        del self._buckets[k]
                    if len(self._buckets) >= self._max_keys:
                        return False
                bucket = deque()
                self._buckets[key] = bucket
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                return False
            bucket.append(ts)
            return True

    def used_up(self, key: str, *, limit: int, window_s: float = 60.0) -> bool:
        """Whether `key` is at its limit. Counts nothing."""
        cutoff = time.monotonic() - window_s
        with self._lock:
            return sum(1 for ts in self._buckets.get(key, ()) if ts > cutoff) >= limit


# ── Relay Ed25519 Signing Keyring ─────────────────────────────────────────────


class RelayKeyring:
    """Persistent Relay Ed25519 signing key with time-bounded previous-key rotation overlap."""

    def __init__(self, key_path: Path, prev_key_path: Path | None = None) -> None:
        self.key_path = Path(key_path)
        self.prev_key_path = Path(prev_key_path) if prev_key_path is not None else None
        self.private_key = self._load_or_create(self.key_path)
        self.public_key = self.private_key.public_key()
        self.kid = self._kid_for(self.public_key)

        raw_priv = self.private_key.private_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PrivateFormat.Raw,
            encryption_algorithm=serialization.NoEncryption(),
        )
        self._cookie_key = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=b"nabla-connect-oauth-cookie-v1",
            info=b"hmac-sha256",
        ).derive(raw_priv)

        self.previous_public_keys: dict[str, tuple[ed25519.Ed25519PublicKey, float]] = {}
        if self.prev_key_path is not None and self.prev_key_path.is_file():
            expires_at = self._prev_key_expires_at(self.prev_key_path)
            if expires_at is not None:
                prev_priv = ed25519_private_key_from_pem(self.prev_key_path.read_bytes())
                prev_pub = prev_priv.public_key()
                prev_kid = self._kid_for(prev_pub)
                if prev_kid != self.kid:
                    self.previous_public_keys[prev_kid] = (prev_pub, expires_at)

    @staticmethod
    def _prev_key_expires_at(prev_key_path: Path, *, now: float | None = None) -> float | None:
        """Strictly validate `.meta.json` and enforce a hard 7-day ceiling on previous keys (fail closed)."""
        ts = time.time() if now is None else float(now)
        meta_path = prev_key_path.with_suffix(".meta.json")
        if not meta_path.is_file():
            return None
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(meta, dict):
            return None
        raw_rot = meta.get("rotated_at")
        if isinstance(raw_rot, bool) or not isinstance(raw_rot, (int, float)):
            return None
        try:
            rotated_at = float(raw_rot)
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(rotated_at) or rotated_at <= 0.0 or rotated_at > ts + float(CLOCK_SKEW_S):
            return None
        max_allowed_expiry = min(rotated_at, ts) + float(PREVIOUS_KEY_MAX_AGE_S)
        raw_exp = meta.get("expires_at")
        if raw_exp is not None:
            if isinstance(raw_exp, bool) or not isinstance(raw_exp, (int, float)):
                return None
            try:
                meta_expires_at = float(raw_exp)
            except (TypeError, ValueError, OverflowError):
                return None
            if not math.isfinite(meta_expires_at) or meta_expires_at <= 0.0:
                return None
            effective_expires_at = min(meta_expires_at, max_allowed_expiry)
        else:
            effective_expires_at = max_allowed_expiry
        if effective_expires_at <= ts:
            return None
        return effective_expires_at

    def _active_previous_keys(self, *, now: float | None = None) -> dict[str, ed25519.Ed25519PublicKey]:
        ts = time.time() if now is None else float(now)
        return {kid: pub for kid, (pub, exp) in self.previous_public_keys.items() if ts < exp}

    def sign_oauth_cookie(self, state: str, expires_at: int) -> str:
        payload = f"{state}.{int(expires_at)}"
        sig = b64url_encode(hmac.new(self._cookie_key, payload.encode("utf-8"), hashlib.sha256).digest())
        return f"{payload}.{sig}"

    def verify_oauth_cookie(self, raw_cookie: str | None, *, now: float | None = None) -> str | None:
        if not isinstance(raw_cookie, str) or not raw_cookie or len(raw_cookie) > 512:
            return None
        parts = raw_cookie.split(".")
        if len(parts) != 3:
            return None
        state, exp_str, sig = parts
        if not _OAUTH_STATE_RE.fullmatch(state) or not exp_str.isascii() or not exp_str.isdigit() or not sig:
            return None
        exp = int(exp_str)
        ts = time.time() if now is None else float(now)
        if exp <= ts:
            return None
        payload = f"{state}.{exp}"
        expected = b64url_encode(hmac.new(self._cookie_key, payload.encode("utf-8"), hashlib.sha256).digest())
        if not hmac.compare_digest(expected.encode("utf-8"), sig.encode("utf-8")):
            return None
        return state

    @staticmethod
    def _kid_for(pub: ed25519.Ed25519PublicKey) -> str:
        digest = hashlib.sha256(ed25519_public_key_bytes(pub)).digest()
        return "relay_" + b64url_encode(digest[:12])

    @staticmethod
    def _load_or_create(path: Path) -> ed25519.Ed25519PrivateKey:
        path.parent.mkdir(parents=True, exist_ok=True)
        _chmod_private(path.parent, 0o700)
        if path.is_file():
            return ed25519_private_key_from_pem(path.read_bytes())
        priv, _ = generate_ed25519_keypair()
        pem = ed25519_private_key_to_pem(priv)
        tmp_path = path.with_suffix(path.suffix + f".tmp.{secrets.token_hex(6)}")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        fd = os.open(str(tmp_path), flags, 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(pem)
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        _chmod_private(tmp_path, 0o600)
        os.replace(tmp_path, path)
        _chmod_private(path, 0o600)
        return priv

    def jwks_document(self, issuer: str, *, now: float | None = None) -> dict[str, Any]:
        keys = [ed25519_public_jwk(self.public_key, self.kid)]
        for prev_kid, prev_pub in self._active_previous_keys(now=now).items():
            keys.append(ed25519_public_jwk(prev_pub, prev_kid))
        return {
            "issuer": issuer.rstrip("/"),
            "protocol_version": PROTOCOL_VERSION,
            "keys": keys,
        }

    def all_public_keys(self, *, now: float | None = None) -> dict[str, ed25519.Ed25519PublicKey]:
        keys = {self.kid: self.public_key}
        keys.update(self._active_previous_keys(now=now))
        return keys

    def sign_mint_assertion(
        self,
        *,
        issuer: str,
        owner_sub: str,
        host_device_id: str,
        client_device_id: str,
        client_jkt: str,
        client_jwk: Mapping[str, Any],
        client_label: str,
        client_enc_pub: str,
        client_mint_proof: str,
        requested_role: str = "client",
        ttl_s: int = 60,
    ) -> str:
        return sign_mint_assertion(
            self.private_key,
            self.kid,
            issuer,
            owner_sub=owner_sub,
            host_device_id=host_device_id,
            client_device_id=client_device_id,
            client_jkt=client_jkt,
            client_jwk=client_jwk,
            client_label=client_label,
            client_enc_pub=client_enc_pub,
            client_mint_proof=client_mint_proof,
            requested_role=requested_role,
            ttl_s=ttl_s,
        )

    def sign_engine_account_proof(
        self,
        *,
        issuer: str,
        device_id: str,
        engine_account: str,
        ttl_s: int = 1800,
    ) -> str:
        return sign_engine_account_proof(
            self.private_key,
            self.kid,
            issuer,
            device_id=device_id,
            engine_account=engine_account,
            ttl_s=ttl_s,
        )

    def sign_guest_proof(self, *, issuer: str, **claims: str) -> str:
        return sign_guest_proof(self.private_key, self.kid, issuer, **claims)

    def sign_account_role_proof(self, *, issuer: str, user_id: str, role: str) -> str:
        return sign_account_role_proof(self.private_key, self.kid, issuer, user_id=user_id, role=role)

    def sign_pc_home_bind_proof(
        self,
        *,
        issuer: str,
        device_id: str,
        mcp_issuer: str,
        mcp_public: str,
        person: str,
        tenant: str,
        offer_id: str,
        engine_account: str,
        ttl_s: int = 60,
    ) -> str:
        return sign_pc_home_bind_proof(
            self.private_key,
            self.kid,
            issuer,
            device_id=device_id,
            mcp_issuer=mcp_issuer,
            mcp_public=mcp_public,
            person=person,
            tenant=tenant,
            offer_id=offer_id,
            engine_account=engine_account,
            ttl_s=ttl_s,
        )

    def issue_account_tokens(
        self,
        *,
        issuer: str,
        user_id: str,
        email: str = "",
        tier: str = "self_hosted",
        access_ttl_s: int = 3600,
        refresh_ttl_s: int = 86400 * 30,
        now: float | None = None,
    ) -> dict[str, Any]:
        ts = int(time.time()) if now is None else int(now)
        access_exp = ts + int(access_ttl_s)
        refresh_exp = ts + int(refresh_ttl_s)
        headers = {"typ": RELAY_ACCOUNT_JWT_TYP, "alg": "EdDSA", "kid": self.kid}
        base = {
            "iss": issuer.rstrip("/"),
            "aud": "nabla-connect-relay",
            "sub": user_id,
            "email": email,
            "tier": tier,
            "iat": ts,
        }
        access_token = jwt.encode(
            {**base, "exp": access_exp, "token_use": "access", "jti": secrets.token_urlsafe(18)},
            self.private_key,
            algorithm="EdDSA",
            headers=headers,
        )
        refresh_token = jwt.encode(
            {**base, "exp": refresh_exp, "token_use": "refresh", "jti": secrets.token_urlsafe(18)},
            self.private_key,
            algorithm="EdDSA",
            headers=headers,
        )
        return {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "expires_at": access_exp,
            "account": {
                "user_id": user_id,
                "email": email,
                "tier": tier,
            },
        }

    def verify_account_token(
        self,
        token: str,
        *,
        issuer: str,
        expected_use: str = "access",
    ) -> dict[str, Any]:
        if not token or len(token) > 8192:
            raise AuthError(401, "invalid_token")
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise AuthError(401, "invalid_token") from exc
        if header.get("typ") != RELAY_ACCOUNT_JWT_TYP or header.get("alg") != "EdDSA":
            raise AuthError(401, "invalid_token_alg")
        kid = header.get("kid")
        pub = self.all_public_keys().get(kid) if isinstance(kid, str) else None
        if pub is None:
            raise AuthError(401, "unknown_kid")
        try:
            claims = jwt.decode(
                token,
                pub,
                algorithms=["EdDSA"],
                audience="nabla-connect-relay",
                issuer=issuer.rstrip("/"),
                leeway=CLOCK_SKEW_S,
                options={"require": ["exp", "iat", "iss", "aud", "sub", "token_use"]},
            )
        except jwt.PyJWTError as exc:
            raise AuthError(401, "invalid_token") from exc
        if claims.get("token_use") != expected_use:
            raise AuthError(401, "invalid_token_use")
        return claims


# ── In-Memory PKCE Pending Login Store ────────────────────────────────────────


@dataclass
class PendingLogin:
    login_id: str
    poll_token_hash: str
    state_hash: str
    go_token_hash: str
    code_challenge: str
    device_name: str
    created_at: float
    oauth_state: str | None = field(default=None, repr=False)
    auth_code: str | None = field(default=None, repr=False)
    code_received_at: float = 0.0
    error: str | None = None
    callback_used: bool = False


class PendingLoginStore:
    """In-memory-only store for active PKCE browser login flows."""

    def __init__(
        self,
        *,
        login_ttl_s: float = PENDING_LOGIN_TTL_S,
        code_ttl_s: float = AUTH_CODE_TTL_S,
        max_entries: int = MAX_PENDING_LOGINS,
    ) -> None:
        self._login_ttl_s = login_ttl_s
        self._code_ttl_s = code_ttl_s
        self._max_entries = max_entries
        self._lock = threading.Lock()
        self._by_id: OrderedDict[str, PendingLogin] = OrderedDict()
        self._state_to_id: dict[str, str] = {}
        self._go_to_id: dict[str, str] = {}

    def _is_expired(self, entry: PendingLogin, now: float) -> bool:
        if entry.callback_used:
            return (now - entry.code_received_at) > self._code_ttl_s
        return (now - entry.created_at) > self._login_ttl_s

    def _drop(self, login_id: str) -> None:
        entry = self._by_id.pop(login_id, None)
        if entry is not None:
            self._state_to_id.pop(entry.state_hash, None)
            if entry.go_token_hash:
                self._go_to_id.pop(entry.go_token_hash, None)

    def _purge(self, now: float) -> None:
        expired = [lid for lid, entry in self._by_id.items() if self._is_expired(entry, now)]
        for lid in expired:
            self._drop(lid)

    def create(self, *, code_challenge: str, device_name: str) -> tuple[str, str, str, str]:
        login_id = secrets.token_urlsafe(24)
        poll_token = secrets.token_urlsafe(32)
        state = secrets.token_urlsafe(32)
        go_token = secrets.token_urlsafe(24)
        now = time.time()
        entry = PendingLogin(
            login_id=login_id,
            poll_token_hash=_sha256_hex(poll_token),
            state_hash=_sha256_hex(state),
            go_token_hash=_sha256_hex(go_token),
            code_challenge=code_challenge,
            device_name=device_name,
            created_at=now,
            oauth_state=state,
        )
        with self._lock:
            self._purge(now)
            self._by_id[login_id] = entry
            self._state_to_id[entry.state_hash] = login_id
            self._go_to_id[entry.go_token_hash] = login_id
            while len(self._by_id) > self._max_entries:
                oldest_id = next(iter(self._by_id))
                self._drop(oldest_id)
        return login_id, poll_token, state, go_token

    def peek_go_token(self, go_token: str) -> PendingLogin | None:
        """The sign-in behind a link that nobody has continued yet. The link stays good."""
        now = time.time()
        with self._lock:
            self._purge(now)
            return self._by_id.get(self._go_to_id.get(_sha256_hex(go_token), ""))

    def consume_go_token(self, go_token: str) -> tuple[PendingLogin, str] | None:
        if not go_token:
            return None
        now = time.time()
        go_hash = _sha256_hex(go_token)
        with self._lock:
            self._purge(now)
            login_id = self._go_to_id.pop(go_hash, None)
            if login_id is None:
                return None
            entry = self._by_id.get(login_id)
            if entry is None or entry.callback_used or self._is_expired(entry, now) or not entry.oauth_state:
                self._drop(login_id)
                return None
            state = entry.oauth_state
            entry.oauth_state = None
            return entry, state

    def record_callback(self, state: str, *, code: str | None = None, error: str | None = None) -> bool:
        if not state:
            return False
        now = time.time()
        state_hash = _sha256_hex(state)
        with self._lock:
            self._purge(now)
            login_id = self._state_to_id.pop(state_hash, None)
            if login_id is None:
                return False
            entry = self._by_id.get(login_id)
            if entry is None or entry.callback_used or self._is_expired(entry, now):
                self._drop(login_id)
                return False
            entry.callback_used = True
            entry.code_received_at = now
            if error:
                entry.error = error[:120]
            elif code and _AUTH_CODE_RE.fullmatch(code):
                entry.auth_code = code
            else:
                entry.error = "missing_code"
            return True

    def poll(self, login_id: str, poll_token: str) -> tuple[str, PendingLogin | None]:
        if not login_id or not poll_token:
            return "not_found", None
        now = time.time()
        provided_hash = _sha256_hex(poll_token)
        with self._lock:
            self._purge(now)
            entry = self._by_id.get(login_id)
            if entry is None or not hmac.compare_digest(entry.poll_token_hash, provided_hash):
                return "not_found", None
            if self._is_expired(entry, now):
                self._drop(login_id)
                return "not_found", None
            if not entry.callback_used:
                return "pending", entry
            self._drop(login_id)
            if entry.error:
                return "error", entry
            return "ready", entry


# ── External JWKS Cache (ES256 / RS256 ONLY) ──────────────────────────────────


class ExternalJwksCache:
    """Async JWKS verifier accepting ONLY ES256 (EC P-256) and RS256 (RSA) keys."""

    def __init__(
        self,
        *,
        jwks_url: str,
        extra_headers: Mapping[str, str] | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.jwks_url = jwks_url
        self._extra_headers = dict(extra_headers or {})
        self._http_transport = http_transport
        self._lock = asyncio.Lock()
        self._keys: dict[str, tuple[str, Any]] = {}
        self._fetched_at = 0.0
        self._last_forced_refetch = 0.0

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=httpx.Timeout(HTTP_TIMEOUT_S),
            transport=self._http_transport,
            verify=_tls_context(),
            follow_redirects=False,
        )

    async def _fetch(self) -> None:
        headers = {"Accept": "application/json", **self._extra_headers}
        try:
            async with self._client() as client:
                response = await client.get(self.jwks_url, headers=headers)
        except (httpx.HTTPError, OSError) as exc:
            raise AuthError(503, "jwks_unreachable") from exc
        if response.status_code != 200 or len(response.content) > MAX_RESPONSE_BYTES:
            raise AuthError(503, "jwks_unavailable")
        try:
            body = response.json()
        except ValueError as exc:
            raise AuthError(503, "jwks_invalid_json") from exc
        raw_keys = body.get("keys") if isinstance(body, dict) else None
        if not isinstance(raw_keys, list) or len(raw_keys) > 64:
            raise AuthError(503, "jwks_invalid_shape")
        usable: dict[str, tuple[str, Any]] = {}
        for jwk_item in raw_keys:
            if not isinstance(jwk_item, dict):
                continue
            kid = jwk_item.get("kid")
            if not isinstance(kid, str) or not kid:
                continue
            if jwk_item.get("use") not in (None, "sig"):
                continue
            alg = _ALG_FOR_KTY.get(jwk_item.get("kty"))
            if alg is None:
                continue
            if alg == "ES256" and jwk_item.get("crv") != "P-256":
                continue
            if jwk_item.get("alg") not in (None, alg):
                continue
            try:
                key_obj = jwt.PyJWK.from_dict(jwk_item, algorithm=alg).key
            except Exception:  # noqa: BLE001
                continue
            usable[kid] = (alg, key_obj)
        self._keys = usable
        self._fetched_at = time.monotonic()

    async def get_key(self, kid: str) -> tuple[str, Any]:
        async with self._lock:
            now = time.monotonic()
            stale = (now - self._fetched_at) >= JWKS_TTL_S or not self._keys
            if kid in self._keys and not stale:
                return self._keys[kid]
            if stale:
                await self._fetch()
            elif (now - self._last_forced_refetch) >= JWKS_REFETCH_GAP_S:
                self._last_forced_refetch = now
                await self._fetch()
            if kid not in self._keys:
                raise AuthError(401, "unknown_kid")
            return self._keys[kid]


# ── Relay Auth Service ────────────────────────────────────────────────────────


class RelayAuthService:
    """Unified authentication service for supabase, oidc, and shared_secret modes."""

    def __init__(
        self,
        config: RelayConfig,
        *,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config
        self._http_transport = http_transport
        self.keyring = RelayKeyring(config.key_path, config.prev_key_path)
        self.pending_logins = PendingLoginStore()
        self.rate_limiter = SlidingWindowRateLimiter()
        self._jwks_cache: ExternalJwksCache | None = self._build_jwks_cache()
        self._google_jwks_cache = ExternalJwksCache(
            jwks_url=_GOOGLE_JWKS_URL,
            http_transport=self._http_transport,
        )
        self._entitlement_cache: dict[str, tuple[float, float | None, bool, str]] = {}
        self._verified_user_cache: dict[str, tuple[float, bool]] = {}

    def _build_jwks_cache(self) -> ExternalJwksCache | None:
        if self.config.auth_mode == "supabase" and self.config.supabase_url:
            headers = {}
            if self.config.supabase_publishable_key:
                headers["apikey"] = self.config.supabase_publishable_key
            return ExternalJwksCache(
                jwks_url=f"{self.config.supabase_url}/auth/v1/.well-known/jwks.json",
                extra_headers=headers,
                http_transport=self._http_transport,
            )
        if self.config.auth_mode == "oidc":
            jwks_url = self.config.oidc_jwks_url or (
                f"{self.config.oidc_issuer}/.well-known/jwks.json" if self.config.oidc_issuer else ""
            )
            if jwks_url:
                return ExternalJwksCache(
                    jwks_url=jwks_url,
                    http_transport=self._http_transport,
                )
        return None

    def _http_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=httpx.Timeout(HTTP_TIMEOUT_S),
            transport=self._http_transport,
            verify=_tls_context(),
            follow_redirects=False,
        )

    # ── PKCE Start / Callback / Poll / Refresh ────────────────────────────────

    def start_pkce_login(
        self,
        *,
        code_challenge: str,
        code_challenge_method: str,
        device_name: str,
    ) -> dict[str, Any]:
        if self.config.auth_mode == "shared_secret":
            raise AuthError(404, "oauth_not_enabled")
        if code_challenge_method.upper() != "S256":
            raise AuthError(400, "invalid_code_challenge_method")
        if not isinstance(code_challenge, str) or not _PKCE_CHALLENGE_RE.fullmatch(code_challenge):
            raise AuthError(400, "invalid_code_challenge")
        safe_device_name = (device_name or "Nabla Device").strip()[:120]

        login_id, poll_token, state, go_token = self.pending_logins.create(
            code_challenge=code_challenge,
            device_name=safe_device_name,
        )

        if self.config.auth_mode == "supabase":
            if not self.config.supabase_url:
                raise AuthError(503, "supabase_not_configured")
        else:
            authorize_base = self.config.oidc_authorize_url or (
                f"{self.config.oidc_issuer}/authorize" if self.config.oidc_issuer else ""
            )
            if not authorize_base or not self.config.oidc_client_id:
                raise AuthError(503, "oidc_not_configured")

        # Route BOTH Supabase and self-hosted OIDC through the single-use `/v1/auth/go` hop
        # so Electron's strict Relay-origin allowlist accepts both modes uniformly AND every
        # browser flow binds `/v1/auth/callback` to a signed HttpOnly SameSite=Lax cookie.
        authorize_url = f"{self.config.public_url}/v1/auth/go?{urlencode([('s', go_token)])}"

        return {
            "login_id": login_id,
            "poll_token": poll_token,
            "authorize_url": authorize_url,
            "expires_in": int(PENDING_LOGIN_TTL_S),
        }

    def _require_browser_login(self) -> None:
        if self.config.auth_mode == "shared_secret":
            raise AuthError(404, "oauth_go_not_enabled")
        if self.config.auth_mode == "supabase":
            if not self.config.supabase_url:
                raise AuthError(503, "supabase_not_configured")
        elif not (self.config.oidc_authorize_url or self.config.oidc_issuer) or not self.config.oidc_client_id:
            raise AuthError(503, "oidc_not_configured")

    def ask_before_sign_in(self, go_token: str) -> tuple[str, str]:
        """Return the name of the computer that made this link, and the cookie that the button on its page needs.

        Anyone can make a link, and the account goes to whoever made it. So opening one never signs in.
        """
        self._require_browser_login()
        entry = self.pending_logins.peek_go_token(go_token)
        if entry is None:
            raise AuthError(400, "invalid_or_expired_login")
        return entry.device_name, self.keyring.sign_oauth_cookie(f"go-{go_token}", int(time.time()) + int(PENDING_LOGIN_TTL_S))

    def prepare_oauth_go_redirect(self, go_token: str, go_cookie: str | None) -> tuple[str, str]:
        self._require_browser_login()
        if self.keyring.verify_oauth_cookie(go_cookie) != f"go-{go_token}":
            raise AuthError(403, "sign_in_not_asked")

        consumed = self.pending_logins.consume_go_token(go_token)
        if consumed is None:
            raise AuthError(400, "invalid_or_expired_login")
        entry, state = consumed

        if self.config.auth_mode == "supabase":
            query = urlencode(
                [
                    ("provider", "google"),
                    ("redirect_to", self.config.callback_url),
                    ("code_challenge", entry.code_challenge),
                    ("code_challenge_method", "S256"),
                ]
            )
            target_url = f"{self.config.supabase_url}/auth/v1/authorize?{query}"
        else:
            authorize_base = self.config.oidc_authorize_url or f"{self.config.oidc_issuer}/authorize"
            query = urlencode(
                [
                    ("response_type", "code"),
                    ("client_id", self.config.oidc_client_id),
                    ("redirect_uri", self.config.callback_url),
                    ("scope", "openid email profile"),
                    ("code_challenge", entry.code_challenge),
                    ("code_challenge_method", "S256"),
                    ("state", state),
                ]
            )
            target_url = f"{authorize_base}?{query}"

        cookie_val = self.keyring.sign_oauth_cookie(state, int(time.time()) + int(PENDING_LOGIN_TTL_S))
        return target_url, cookie_val

    def handle_oauth_callback(
        self,
        *,
        state: str | None,
        code: str | None,
        error: str | None,
        oauth_cookie: str | None = None,
    ) -> tuple[bool, str]:
        cookie_state = self.keyring.verify_oauth_cookie(oauth_cookie)
        if self.config.auth_mode == "supabase":
            if not cookie_state:
                return False, "Missing or invalid sign-in session cookie."
            effective_state = cookie_state
        else:
            if (
                not cookie_state
                or not isinstance(state, str)
                or not _OAUTH_STATE_RE.fullmatch(state)
                or not hmac.compare_digest(cookie_state.encode("utf-8"), state.encode("utf-8"))
            ):
                return False, "Missing or mismatched sign-in session state."
            effective_state = cookie_state
        if error:
            self.pending_logins.record_callback(effective_state, error=error)
            return False, f"Sign-in was cancelled or denied ({error[:64]})."
        if not code or not _AUTH_CODE_RE.fullmatch(code):
            self.pending_logins.record_callback(effective_state, error="missing_code")
            return False, "Missing authorization code from identity provider."
        recorded = self.pending_logins.record_callback(effective_state, code=code)
        if not recorded:
            return False, "This sign-in session has expired or was already completed."
        return True, "Sign-in received. You can close this browser tab and return to Nabla."

    async def poll_pkce_login(
        self,
        *,
        login_id: str,
        poll_token: str,
        code_verifier: str,
    ) -> tuple[int, dict[str, Any]]:
        if self.config.auth_mode == "shared_secret":
            raise AuthError(404, "oauth_not_enabled")
        if not isinstance(code_verifier, str) or not _PKCE_VERIFIER_RE.fullmatch(code_verifier):
            raise AuthError(400, "invalid_code_verifier")

        status, entry = self.pending_logins.poll(login_id, poll_token)
        if status == "not_found" or entry is None:
            raise AuthError(404, "login_not_found")
        if status == "pending":
            return 202, {"status": "pending"}
        if status == "error":
            raise AuthError(400, f"oauth_error:{entry.error or 'failed'}")

        if not hmac.compare_digest(_pkce_s256(code_verifier), entry.code_challenge):
            raise AuthError(400, "pkce_verifier_mismatch")
        if not entry.auth_code:
            raise AuthError(400, "missing_auth_code")

        token_data = await self._exchange_pkce_code(entry.auth_code, code_verifier)
        access_token = str(token_data.get("access_token") or "")
        refresh_token = str(token_data.get("refresh_token") or "")
        account = await self.verify_bearer_token(access_token, check_entitlement=True)
        expires_at = self._extract_expires_at(token_data, access_token)
        return 200, {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "expires_at": expires_at,
            "account": account.profile(token_data.get("user")),
            **await self._role_answer(account),
        }

    async def refresh_tokens(self, *, refresh_token: str) -> dict[str, Any]:
        if not isinstance(refresh_token, str) or not refresh_token.strip():
            raise AuthError(400, "missing_refresh_token")

        if self.config.auth_mode == "shared_secret":
            claims = self.keyring.verify_account_token(
                refresh_token.strip(),
                issuer=self.config.public_url,
                expected_use="refresh",
            )
            return self.keyring.issue_account_tokens(
                issuer=self.config.public_url,
                user_id=str(claims["sub"]),
                email=str(claims.get("email") or ""),
                tier=str(claims.get("tier") or "self_hosted"),
            )

        if self.config.auth_mode == "supabase":
            if not self.config.supabase_url or not self.config.supabase_publishable_key:
                raise AuthError(503, "supabase_not_configured")
            try:
                async with self._http_client() as client:
                    response = await client.post(
                        f"{self.config.supabase_url}/auth/v1/token",
                        params={"grant_type": "refresh_token"},
                        headers={
                            "apikey": self.config.supabase_publishable_key,
                            "Accept": "application/json",
                        },
                        json={"refresh_token": refresh_token.strip()},
                    )
            except (httpx.HTTPError, OSError) as exc:
                raise AuthError(503, "refresh_unreachable") from exc
            if response.status_code == 429 or response.status_code >= 500:
                raise AuthError(503, "refresh_unavailable")
            if response.status_code != 200 or len(response.content) > MAX_RESPONSE_BYTES:
                raise AuthError(401, "refresh_rejected")
            body = response.json()
        else:
            token_url = self.config.oidc_token_url or (
                f"{self.config.oidc_issuer}/token" if self.config.oidc_issuer else ""
            )
            if not token_url or not self.config.oidc_client_id:
                raise AuthError(503, "oidc_not_configured")
            try:
                async with self._http_client() as client:
                    response = await client.post(
                        token_url,
                        headers={"Accept": "application/json"},
                        data={
                            "grant_type": "refresh_token",
                            "client_id": self.config.oidc_client_id,
                            "refresh_token": refresh_token.strip(),
                        },
                    )
            except (httpx.HTTPError, OSError) as exc:
                raise AuthError(503, "refresh_unreachable") from exc
            if response.status_code == 429 or response.status_code >= 500:
                raise AuthError(503, "refresh_unavailable")
            if response.status_code != 200 or len(response.content) > MAX_RESPONSE_BYTES:
                raise AuthError(401, "refresh_rejected")
            body = response.json()

        access_token = str(body.get("access_token") or "")
        next_refresh = str(body.get("refresh_token") or refresh_token.strip())
        account = await self.verify_bearer_token(access_token, check_entitlement=True)
        return {
            "access_token": access_token,
            "refresh_token": next_refresh,
            "expires_at": self._extract_expires_at(body, access_token),
            "account": account.profile(body.get("user")),
            **await self._role_answer(account),
        }

    async def _role_answer(self, account: VerifiedAccount) -> dict[str, str]:
        """What this account is in the service (D882): signed for an admin, empty for everybody else.

        Without an answer from Supabase nothing is said, and the computer keeps what it was told before.
        """
        if self.config.auth_mode != "supabase":
            return {}
        try:
            await self.require_admin(account)
        except AuthError as exc:
            return {} if exc.status_code >= 500 else {"role_proof": ""}
        return {"role_proof": self.keyring.sign_account_role_proof(issuer=self.config.public_url, user_id=account.user_id, role="admin")}

    async def require_admin(self, account: VerifiedAccount) -> None:
        """D882. 로그인 때의 역할을 쓰지 않고 지금의 목록과 Google 신원을 함께 확인한다."""
        if self.config.auth_mode != "supabase" or account.email not in self.config.admin_emails:
            raise AuthError(403, "not_allowed")
        await self.google_identity(account)

    def login_shared_secret(self, *, secret: str, account_id: str | None = None) -> dict[str, Any]:
        if self.config.auth_mode != "shared_secret":
            raise AuthError(404, "shared_secret_disabled")
        if not self.config.shared_secret:
            raise AuthError(503, "shared_secret_not_configured")
        if not isinstance(secret, str) or not hmac.compare_digest(
            secret.encode("utf-8"), self.config.shared_secret.encode("utf-8")
        ):
            raise AuthError(401, "invalid_shared_secret")
        if account_id is not None and account_id.strip():
            candidate = account_id.strip()
            if candidate != "local-owner":
                raise AuthError(400, "account_id_not_allowed")
        return self.keyring.issue_account_tokens(
            issuer=self.config.public_url,
            user_id="local-owner",
            email="",
            tier="self_hosted",
        )

    async def _exchange_pkce_code(self, code: str, code_verifier: str) -> dict[str, Any]:
        if self.config.auth_mode == "supabase":
            if not self.config.supabase_url or not self.config.supabase_publishable_key:
                raise AuthError(503, "supabase_not_configured")
            try:
                async with self._http_client() as client:
                    response = await client.post(
                        f"{self.config.supabase_url}/auth/v1/token",
                        params={"grant_type": "pkce"},
                        headers={
                            "apikey": self.config.supabase_publishable_key,
                            "Accept": "application/json",
                        },
                        json={"auth_code": code, "code_verifier": code_verifier},
                    )
            except (httpx.HTTPError, OSError) as exc:
                raise AuthError(503, "token_exchange_unreachable") from exc
        else:
            token_url = self.config.oidc_token_url or (
                f"{self.config.oidc_issuer}/token" if self.config.oidc_issuer else ""
            )
            if not token_url or not self.config.oidc_client_id:
                raise AuthError(503, "oidc_not_configured")
            try:
                async with self._http_client() as client:
                    response = await client.post(
                        token_url,
                        headers={"Accept": "application/json"},
                        data={
                            "grant_type": "authorization_code",
                            "client_id": self.config.oidc_client_id,
                            "code": code,
                            "code_verifier": code_verifier,
                            "redirect_uri": self.config.callback_url,
                        },
                    )
            except (httpx.HTTPError, OSError) as exc:
                raise AuthError(503, "token_exchange_unreachable") from exc

        if response.status_code >= 500:
            raise AuthError(503, "token_exchange_unavailable")
        if response.status_code != 200 or len(response.content) > MAX_RESPONSE_BYTES:
            raise AuthError(401, "token_exchange_rejected")
        try:
            body = response.json()
        except ValueError as exc:
            raise AuthError(502, "token_exchange_invalid_json") from exc
        if not isinstance(body, dict) or not isinstance(body.get("access_token"), str) or not body["access_token"]:
            raise AuthError(502, "token_exchange_missing_token")
        return body

    @staticmethod
    def _extract_expires_at(token_data: Mapping[str, Any], access_token: str) -> int:
        raw_exp = token_data.get("expires_at")
        if isinstance(raw_exp, int) and not isinstance(raw_exp, bool):
            return raw_exp
        raw_in = token_data.get("expires_in")
        if isinstance(raw_in, int) and not isinstance(raw_in, bool):
            return int(time.time()) + raw_in
        try:
            unverified = jwt.decode(access_token, options={"verify_signature": False})
            if isinstance(unverified.get("exp"), int):
                return int(unverified["exp"])
        except jwt.PyJWTError:
            pass
        return int(time.time()) + 3600

    # ── Bearer Token Verification & RLS Entitlement Check ─────────────────────

    async def verify_bearer_token(
        self,
        token: str,
        *,
        check_entitlement: bool = True,
    ) -> VerifiedAccount:
        if not isinstance(token, str) or not token.strip() or len(token) > 8192:
            raise AuthError(401, "invalid_bearer_token")
        raw = token.strip()

        if self.config.auth_mode == "shared_secret":
            claims = self.keyring.verify_account_token(
                raw,
                issuer=self.config.public_url,
                expected_use="access",
            )
            raw_iat = claims.get("iat")
            issued_at = int(raw_iat) if isinstance(raw_iat, int) and not isinstance(raw_iat, bool) else None
            return VerifiedAccount(
                user_id=str(claims["sub"]),
                email=str(claims.get("email") or ""),
                tier=str(claims.get("tier") or "self_hosted"),
                entitlement_ok=True,
                raw_token=raw,
                issued_at=issued_at,
            )

        if self._jwks_cache is None:
            raise AuthError(503, "auth_provider_not_configured")

        try:
            header = jwt.get_unverified_header(raw)
        except jwt.PyJWTError as exc:
            raise AuthError(401, "invalid_token_header") from exc

        alg = header.get("alg")
        kid = header.get("kid")
        if alg not in ("ES256", "RS256") or not isinstance(kid, str) or not kid:
            raise AuthError(401, "disallowed_token_alg")

        key_alg, pub_key = await self._jwks_cache.get_key(kid)
        if alg != key_alg:
            raise AuthError(401, "token_alg_mismatch")

        if self.config.auth_mode == "supabase":
            expected_issuer = f"{self.config.supabase_url}/auth/v1"
            expected_audience = "authenticated"
        else:
            expected_issuer = self.config.oidc_issuer
            expected_audience = self.config.oidc_audience or self.config.oidc_client_id
            if not expected_issuer or not expected_audience:
                raise AuthError(503, "oidc_not_configured")

        decode_kwargs: dict[str, Any] = {
            "algorithms": [key_alg],
            "issuer": expected_issuer,
            "audience": expected_audience,
            "leeway": CLOCK_SKEW_S,
            "options": {"require": ["exp", "iat", "iss", "aud", "sub"]},
        }

        try:
            claims = jwt.decode(raw, pub_key, **decode_kwargs)
        except jwt.PyJWTError as exc:
            raise AuthError(401, "invalid_token_claims") from exc

        sub = claims.get("sub")
        if not isinstance(sub, str) or not sub.strip():
            raise AuthError(401, "missing_sub")

        if self.config.auth_mode == "supabase":
            if claims.get("role") not in (None, "authenticated"):
                raise AuthError(403, "invalid_role")
            if claims.get("is_anonymous") is True:
                raise AuthError(403, "anonymous_not_allowed")
            top_email_verified = claims.get("email_verified")
            if top_email_verified is True:
                pass
            elif top_email_verified is False:
                raise AuthError(403, "email_unverified")
            else:
                # Never trust user-writable user_metadata or amr alone; verify email_confirmed_at
                # authoritatively via Supabase GoTrue /auth/v1/user using the user's own JWT.
                if not await self._verify_supabase_user_email_confirmed(raw, sub):
                    raise AuthError(403, "email_unverified")
        else:
            if claims.get("email_verified") is not True:
                raise AuthError(403, "email_unverified")

        email = str(claims.get("email") or "").strip().lower()
        if self.config.allowed_emails:
            if not email or email not in self.config.allowed_emails:
                raise AuthError(403, "email_not_allowed")

        tier = "free"
        entitlement_ok = True
        if self.config.auth_mode == "supabase" and self.config.require_entitlement:
            entitlement_ok, tier = await self._check_supabase_entitlement(raw, sub)
            if check_entitlement and not entitlement_ok:
                raise AuthError(403, "entitlement_required")

        raw_iat = claims.get("iat")
        issued_at = int(raw_iat) if isinstance(raw_iat, int) and not isinstance(raw_iat, bool) else None
        return VerifiedAccount(
            user_id=sub,
            email=email,
            tier=tier,
            entitlement_ok=entitlement_ok,
            raw_token=raw,
            picture=google_picture(claims, claims.get("user_metadata")),
            issued_at=issued_at,
        )

    async def _supabase_user(self, user_jwt: str) -> dict:
        if not self.config.supabase_url or not self.config.supabase_publishable_key:
            raise AuthError(503, "supabase_not_configured")

        headers = {
            "Authorization": f"Bearer {user_jwt}",
            "apikey": self.config.supabase_publishable_key,
            "Accept": "application/json",
        }
        try:
            async with self._http_client() as client:
                response = await client.get(
                    f"{self.config.supabase_url}/auth/v1/user",
                    headers=headers,
                )
        except (httpx.HTTPError, OSError) as exc:
            raise AuthError(503, "user_verification_unreachable") from exc

        if response.status_code in (401, 403):
            return {}
        if response.status_code != 200 or len(response.content) > MAX_RESPONSE_BYTES:
            raise AuthError(503, "user_verification_unavailable")
        try:
            body = response.json()
        except ValueError as exc:
            raise AuthError(503, "user_verification_invalid_json") from exc
        return body if isinstance(body, dict) else {}

    async def google_identity(self, account: VerifiedAccount) -> tuple[str, str, str]:
        """Return the verified ``(google_sub, normalized_email, name)`` behind a Supabase Google account."""
        # 기존 Connect 인증을 거친 계정의 공급자 신원만 읽는다. user_metadata는 사용하지 않는다.
        if self.config.auth_mode != "supabase" or not account.raw_token or not account.email:
            raise AuthError(403, "engine_account_unverified")
        user = await self._supabase_user(account.raw_token)
        identities = user.get("identities")
        google = [i for i in identities if isinstance(i, dict) and i.get("provider") == "google"] if isinstance(identities, list) else []
        if (user.get("id") != account.user_id or user.get("is_anonymous") not in (None, False)
                or len(google) != 1):
            raise AuthError(403, "engine_account_unverified")
        identity = google[0]
        data = identity.get("identity_data")
        if (not isinstance(data, dict) or data.get("email_verified") is not True
                or not isinstance(data.get("email"), str) or data["email"].strip().lower() != account.email
                or not isinstance(data.get("sub"), str) or not data["sub"]
                or identity.get("id", data["sub"]) != data["sub"]
                or identity.get("provider_id", data["sub"]) != data["sub"]):
            raise AuthError(403, "engine_account_unverified")
        name = data.get("full_name") or data.get("name")
        return data["sub"], account.email, name if isinstance(name, str) else ""

    async def engine_account_identity(self, account: VerifiedAccount) -> tuple[str, str]:
        """Return verified ``(engine_account_key(google_sub), normalized_email)`` for a Supabase Google account."""
        google_sub, email, _ = await self.google_identity(account)
        try:
            return engine_account_key(google_sub), email
        except ValueError as exc:
            raise AuthError(403, "engine_account_unverified") from exc

    async def engine_account(self, account: VerifiedAccount, device: str) -> str:
        acct_key, email = await self.engine_account_identity(account)
        try:
            return engine_account_claim(device, acct_key, email)
        except ValueError as exc:
            raise AuthError(403, "engine_account_unverified") from exc

    async def verify_pc_home_user_proof(
        self,
        *,
        proof_type: str,
        proof_token: str,
        now: float | None = None,
    ) -> tuple[str, str]:
        """Verify a fresh browser Google ID token or Supabase JWT for PC Home discovery/bind (D756).

        Returns ``(engine_account_key(google_sub), normalized_email)``.
        """
        raw = (proof_token or "").strip()
        if not raw or len(raw) > 16_384:
            raise AuthError(401, "invalid_user_proof")

        if proof_type == "supabase_jwt":
            if self.config.auth_mode != "supabase":
                raise AuthError(403, "unsupported_proof_type")
            account = await self.verify_bearer_token(raw, check_entitlement=True)
            current = time.time() if now is None else float(now)
            if (
                account.issued_at is None
                or current - account.issued_at > _PC_HOME_USER_PROOF_MAX_AGE_S
                or account.issued_at > current + CLOCK_SKEW_S
            ):
                raise AuthError(401, "stale_user_proof")
            return await self.engine_account_identity(account)

        if proof_type != "google_id_token":
            raise AuthError(400, "unsupported_proof_type")

        if not self.config.trusted_google_client_ids:
            raise AuthError(403, "google_proof_not_configured")

        try:
            header = jwt.get_unverified_header(raw)
        except jwt.PyJWTError as exc:
            raise AuthError(401, "invalid_user_proof") from exc

        if header.get("alg") != "RS256":
            raise AuthError(401, "invalid_user_proof_alg")
        kid = header.get("kid")
        if not isinstance(kid, str) or not (1 <= len(kid) <= 128):
            raise AuthError(401, "missing_kid")

        key_alg, pub_key = await self._google_jwks_cache.get_key(kid)
        if key_alg != "RS256":
            raise AuthError(401, "invalid_user_proof_alg")

        try:
            claims = jwt.decode(
                raw,
                pub_key,
                algorithms=["RS256"],
                leeway=CLOCK_SKEW_S,
                options={
                    "verify_aud": False,
                    "verify_iss": False,
                    "require": ["iss", "aud", "sub", "iat", "exp"],
                },
            )
        except jwt.PyJWTError as exc:
            raise AuthError(401, "invalid_user_proof") from exc

        iss = claims.get("iss")
        aud = claims.get("aud")
        azp = claims.get("azp")
        sub = claims.get("sub")
        email_raw = claims.get("email")
        iat = claims.get("iat")
        exp = claims.get("exp")
        if (
            iss not in _GOOGLE_ISSUERS
            or not isinstance(aud, str)
            or aud not in self.config.trusted_google_client_ids
            or (azp is not None and azp != aud)
            or claims.get("email_verified") is not True
            or not isinstance(sub, str)
            or not _GOOGLE_SUB_RE.fullmatch(sub)
            or not isinstance(email_raw, str)
            or not email_raw.strip()
            or isinstance(iat, bool)
            or not isinstance(iat, int)
            or isinstance(exp, bool)
            or not isinstance(exp, int)
        ):
            raise AuthError(401, "invalid_user_proof_claims")

        current = time.time() if now is None else float(now)
        if current - iat > _PC_HOME_USER_PROOF_MAX_AGE_S or iat > current + CLOCK_SKEW_S:
            raise AuthError(401, "stale_user_proof")

        email = email_raw.strip().lower()
        if self.config.allowed_emails and email not in self.config.allowed_emails:
            raise AuthError(403, "email_not_allowed")

        try:
            return engine_account_key(sub), email
        except ValueError as exc:
            raise AuthError(401, "invalid_user_proof_claims") from exc

    async def _verify_supabase_user_email_confirmed(self, user_jwt: str, user_id: str) -> bool:
        """Verify email confirmation via GET /auth/v1/user (never trusting user_metadata)."""
        cache_key = _sha256_hex(f"{user_id}:{user_jwt}")
        now_mono = time.monotonic()
        cached = self._verified_user_cache.get(cache_key)
        if cached is not None and (now_mono - cached[0]) < 300.0:
            return cached[1]

        body = await self._supabase_user(user_jwt)
        confirmed = (
            isinstance(body, dict)
            and body.get("id") == user_id
            and isinstance(body.get("email_confirmed_at"), str)
            and bool(body["email_confirmed_at"].strip())
        )
        if len(self._verified_user_cache) >= 2048:
            self._verified_user_cache.clear()
        self._verified_user_cache[cache_key] = (now_mono, confirmed)
        return confirmed

    async def _check_supabase_entitlement(self, user_jwt: str, user_id: str) -> tuple[bool, str]:
        """Query PostgREST `/rest/v1/entitlements` using ONLY the user's JWT + publishable key."""
        if not self.config.supabase_url or not self.config.supabase_publishable_key:
            raise AuthError(503, "supabase_not_configured")

        cache_key = _sha256_hex(f"{user_id}:{user_jwt}")
        cached = self._entitlement_cache.get(cache_key)
        now_mono = time.monotonic()
        now_epoch = time.time()
        if cached is not None:
            cache_until, row_expires_ts, cached_entitled, cached_tier = cached
            if now_mono < cache_until and (
                not cached_entitled or (row_expires_ts is not None and row_expires_ts > now_epoch)
            ):
                return cached_entitled, cached_tier
            self._entitlement_cache.pop(cache_key, None)

        # Uses ONLY user's verified Supabase JWT + publishable key under RLS.
        headers = {
            "Authorization": f"Bearer {user_jwt}",
            "apikey": self.config.supabase_publishable_key,
            "Accept": "application/json",
        }
        try:
            async with self._http_client() as client:
                response = await client.get(
                    f"{self.config.supabase_url}/rest/v1/entitlements",
                    params={"select": "tier,expires_at"},
                    headers=headers,
                )
        except (httpx.HTTPError, OSError) as exc:
            raise AuthError(503, "entitlement_check_unreachable") from exc

        if response.status_code in (401, 403):
            return False, "free"
        if response.status_code != 200 or len(response.content) > MAX_RESPONSE_BYTES:
            raise AuthError(503, "entitlement_check_unavailable")

        try:
            rows = response.json()
        except ValueError as exc:
            raise AuthError(503, "entitlement_invalid_json") from exc

        if not isinstance(rows, list):
            return False, "free"

        now_epoch = time.time()
        now_mono = time.monotonic()
        entitled = False
        tier = "free"
        best_expires_ts: float | None = None
        for row in rows:
            if not isinstance(row, dict):
                continue
            row_tier = str(row.get("tier") or "").strip().lower()
            if row_tier not in _PAID_ENTITLEMENT_TIERS:
                continue
            expires_ts = _parse_iso_timestamp(row.get("expires_at"))
            if expires_ts is None or not math.isfinite(expires_ts) or expires_ts <= now_epoch:
                continue
            if best_expires_ts is None or expires_ts > best_expires_ts:
                entitled = True
                tier = row_tier
                best_expires_ts = expires_ts

        if len(self._entitlement_cache) >= 2048:
            self._entitlement_cache.clear()
        if entitled and best_expires_ts is not None:
            remaining_s = max(0.0, best_expires_ts - now_epoch)
            cache_until = now_mono + min(ENTITLEMENT_CACHE_TTL_S, remaining_s)
            self._entitlement_cache[cache_key] = (cache_until, best_expires_ts, True, tier)
        else:
            self._entitlement_cache[cache_key] = (now_mono + ENTITLEMENT_CACHE_TTL_S, None, False, "free")
        return entitled, tier
