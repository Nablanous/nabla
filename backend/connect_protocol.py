"""Shared Nabla Connect (D684) wire protocol, cryptography, and SSRF guardrails.

This module is 100% OSS-clean (`open`) and self-contained so it can be imported by
both the standalone Relay Server (`backend/connect_relay/`) and the Nabla desktop
Host/Client daemon (`backend/connect_client.py`) without pulling in desktop-only
or private modules.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import struct
import time
from dataclasses import dataclass
from typing import Any, Mapping, Sequence
from urllib.parse import urlsplit

import jwt
from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, x25519
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

# ── Protocol Constants & Hard Limits ──────────────────────────────────────────

PROTOCOL_VERSION = 1

# 외부 MCP는 기존 기기 간 터널과 분리한다. 호스트가 연산 이름을 고정된 요청으로 바꾼다.
ENGINE_MCP_ROUTES = {
    "resource": ("GET", "/.well-known/oauth-protected-resource/mcp"),
    "issuer": ("GET", "/.well-known/oauth-authorization-server"),
    "register": ("POST", "/oauth/mcp/register"),
    "approval": ("POST", "/oauth/mcp/approval"),
    "decision": ("POST", "/oauth/mcp/decision"),
    "token": ("POST", "/oauth/mcp/token"),
    "rpc": ("POST", "/mcp"),
    "terminate": ("DELETE", "/mcp"),
}
ENGINE_MCP_MAX_REQUEST = 128 * 1024
ENGINE_MCP_MAX_RESPONSE = 2 * 1024 * 1024
ENGINE_MCP_CHUNK = 40 * 1024
ENGINE_MCP_CONCURRENCY = 8
ENGINE_MCP_SOURCE_HEADER = "x-nabla-connect-mcp-source"
# Connect의 HTTP 프록시는 30초 안에 응답 헤더가 필요하다. 엔진 대기 15초, PC 20초, 릴레이 24초.
ENGINE_MCP_TIMEOUT = 24
ENGINE_MCP_HOST_TIMEOUT = 20

# 초대받은 사람의 요청(D780). 봉한 바이트의 한도와 시간이고, 안쪽 꼴은 `backend/connect_guest.py` 가 정한다.
GUEST_VERSION = 1
GUEST_OPS = ("key", "enter", "call")
GUEST_MAX_REQUEST = 128 * 1024
GUEST_MAX_REPLY = 1024 * 1024
GUEST_CHUNK = 40 * 1024
GUEST_HOST_CONCURRENCY = 32
GUEST_ACCOUNT_CONCURRENCY = 8
GUEST_TIMEOUT = 25
GUEST_HOST_TIMEOUT = 21

MAX_DEVICES_PER_OWNER = 20
MAX_CONCURRENT_TUNNEL_SESSIONS_PER_HOST = 16
MAX_CONCURRENT_STREAMS_PER_SESSION = 64

MAX_FRAME_BYTES = 262_144  # 256 KiB
STREAM_CHUNK_BYTES = 65_536  # 64 KiB
MAX_HTTP_BODY_BYTES = 16 * 1024 * 1024  # 16 MiB
MAX_TUNNEL_BUFFER_BYTES = 16 * 1024 * 1024  # 16 MiB total buffered body per tunnel session
MAX_WS_FRAME_BYTES = MAX_FRAME_BYTES - 64  # a WebSocket message up to this size is one frame, a larger one goes in parts (D816)
MAX_WS_MESSAGE_BYTES = 16 * 1024 * 1024  # 16 MiB
MAX_SESSION_BUFFERED_BYTES = 16 * 1024 * 1024  # 16 MiB aggregate receive queue budget per client session

MINT_RATE_LIMIT_PER_MIN = 10
AUTH_START_RATE_LIMIT_PER_MIN = 20
AUTH_POLL_RATE_LIMIT_PER_MIN = 120
AUTH_REFRESH_RATE_LIMIT_PER_MIN = 30
HOST_WS_RATE_LIMIT_PER_MIN = 30
CLIENT_WS_RATE_LIMIT_PER_MIN = 30
MAX_UNAUTH_HOST_WS = 64
MAX_GLOBAL_UNAUTH_WS = 128
MAX_GLOBAL_ACTIVE_WS = 512

TUNNEL_IDLE_TIMEOUT_S = 300
MINT_TIMEOUT_S = 15
PENDING_APPROVAL_TTL_S = 300
CREDENTIAL_TTL_S = 120
JTI_REPLAY_TTL_S = 120
CLOCK_SKEW_S = 60
MAX_MINT_ASSERTION_TTL_S = 300
MAX_CLIENT_MINT_PROOF_TTL_S = 120
MAX_ENGINE_ACCOUNT_PROOF_TTL_S = 3600
MAX_PC_HOME_BIND_PROOF_TTL_S = 120

TUNNEL_REKEY_MAX_FRAMES = 1 << 30
TUNNEL_REKEY_MAX_SECONDS = 3600

MINT_ASSERTION_TYP = "nabla-connect-mint+jwt"
CLIENT_MINT_PROOF_TYP = "nabla-connect-client-mint+jwt"
ENGINE_ACCOUNT_PROOF_TYP = "nabla-connect-engine-account+jwt"
# In two parts: written in one, the name check of the open edition reads it as the name of a computer.
PC_HOME_AUDIENCE = "nabla-" "pc-home"
PC_HOME_BIND_PROOF_TYP = f"{PC_HOME_AUDIENCE}-bind+jwt"
GUEST_PROOF_TYP = "nabla-connect-guest+jwt"
ACCOUNT_ROLE_PROOF_TYP = "nabla-connect-account-role+jwt"
PC_HOME_BIND_PREFIX = "Bearer nbhb1."
PC_HOME_PREFIX = "Bearer nbh1."
# Response header the Relay adds when a computer accepted a gateway-signed request (D870): that computer's registered
# name and platform as base64url JSON. Computers from before D870 do not tell their own name.
COMPUTER_HEADER = "X-Nabla-Computer"
# A computer's own call to the remote MCP gateway (D870), signed with its device key: `Authorization: Bearer nbc1.<signature>`.
COMPUTER_CALL_PREFIX = "nbc1."
MAX_COMPUTER_CALL_BYTES = 16 * 1024
_COMPUTER_CALL_DOMAIN = b"nabla-computer-call-v1\n"
_COMPUTER_KEY_RE = re.compile(r"[A-Za-z0-9_-]{43}")
DEFAULT_TRUSTED_MCP_ISSUERS = ("https://mcp.nablanous.com",)
# Pinned Ed25519 public verifying values (base64url raw 32 bytes) for official remote MCP gateways (D756).
# Tuple per origin allows zero-downtime rotation while rejecting self-asserted or misconfigured bindings.
_DEFAULT_TRUSTED_MCP_PINS: dict[str, tuple[str, ...]] = {
    "https://mcp.nablanous.com": ("8kwj8dn3AMWfJ4A0LZtm_LUTQVsP0xdRnws3zyb16Wc",),
}
DEFAULT_TRUSTED_MCP_KEYS: Mapping[str, tuple[str, ...]] = _DEFAULT_TRUSTED_MCP_PINS
DPOP_TYP = "dpop+jwt"
RELAY_ACCOUNT_JWT_TYP = "nabla-connect-account+jwt"

# Relay 는 데스크톱의 owner_identity 를 싣지 않는다. 사용자가 고칠 수 있는 메타데이터는 Google 사진 서버의 HTTPS 주소로만 좁힌다.
_GOOGLE_PHOTO = re.compile(
    r"https://lh[0-9]+\.googleusercontent\.com(?::443)?/[A-Za-z0-9._~%!$&()*+,;=:@/?#-]+", re.I | re.ASCII
)

ALLOWED_TUNNEL_HTTP_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})

# Binary tunnel wire frame types
WIRE_HS_CLIENT = 0x01
WIRE_HS_HOST = 0x02
WIRE_HS_CLIENT_AUTH = 0x03
WIRE_ENCRYPTED = 0x10

SESSION_UUID_BYTES = 16
_ENCRYPTED_OVERHEAD_BYTES = 1 + 8 + 16  # type (1) + seq_no (8) + GCM tag (16)
_INNER_HEADER_BYTES = 4 + 1  # stream_id (4) + opcode (1)

# Decrypted inner multiplexed stream opcodes
OP_HTTP_REQ_HEAD = 0x01
OP_HTTP_REQ_BODY = 0x02
OP_HTTP_REQ_END = 0x03
OP_HTTP_RES_HEAD = 0x04
OP_HTTP_RES_BODY = 0x05
OP_HTTP_RES_END = 0x06
OP_WS_OPEN = 0x10
OP_WS_OPEN_OK = 0x11
OP_WS_OPEN_ERR = 0x12
OP_WS_TEXT = 0x13
OP_WS_BINARY = 0x14
OP_WS_CLOSE = 0x15
OP_WS_PART = 0x16  # more of the same message follows; the OP_WS_TEXT or OP_WS_BINARY that ends it says what it is (D816)
OP_STREAM_RST = 0x20
OP_PING = 0x30
OP_PONG = 0x31

VALID_INNER_OPCODES = frozenset(
    {
        OP_HTTP_REQ_HEAD,
        OP_HTTP_REQ_BODY,
        OP_HTTP_REQ_END,
        OP_HTTP_RES_HEAD,
        OP_HTTP_RES_BODY,
        OP_HTTP_RES_END,
        OP_WS_OPEN,
        OP_WS_OPEN_OK,
        OP_WS_OPEN_ERR,
        OP_WS_TEXT,
        OP_WS_BINARY,
        OP_WS_CLOSE,
        OP_WS_PART,
        OP_STREAM_RST,
        OP_PING,
        OP_PONG,
    }
)

CROCKFORD_BASE32_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
OFFLINE_PAIRING_PREFIX = "nabla-pair://v1/"

_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_DEVICE_ID_RE = re.compile(r"^dev_[a-z2-7]{26}$")
_LOOPBACK_HOST_RE = re.compile(r"^127\.0\.0\.1:([0-9]{1,5})$")
_HEADER_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
#: The one ``x-nabla-*`` header a caller may send: the engine answers its lists, conversations and older messages only to a client that names its protocol
ENGINE_PROTOCOL_HEADER = "x-nabla-engine-orchestration-protocol"
_ENGINE_PROTOCOL_RE = re.compile(r"^[0-9]{1,8}$")

_ALLOWED_DIRECT_V4_NETS = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
    ipaddress.IPv4Network("100.64.0.0/10"),  # Tailscale / RFC 6598 CGNAT
)
_ALLOWED_DIRECT_V6_NETS = (
    ipaddress.IPv6Network("fc00::/7"),  # IPv6 ULA (includes Tailscale fd7a::/48)
)
_BLOCKED_DIRECT_V6_NETS = (
    ipaddress.IPv6Network("fd00:ec2::/32"),  # AWS EC2 IMDSv2 / VPC metadata IPv6 range
)
_DIRECT_DNS_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_BLOCKED_DIRECT_HOST_EXACT = frozenset(
    {
        "localhost",
        "metadata",
        "instance-data",
        "metadata.google.internal",
        "metadata.goog",
    }
)
_BLOCKED_DIRECT_HOST_SUFFIXES = (
    ".localhost",
    ".metadata.google.internal",
    ".metadata.goog",
    ".nip.io",
    ".sslip.io",
    ".xip.io",
    ".localtest.me",
)

_FORBIDDEN_EXACT_HEADERS = frozenset(
    {
        "cookie",
        "forwarded",
        "x-real-ip",
        "via",
        "x-nabla-embed-secret",
        "x-nabla-connection-key",
        "x-nabla-connect-tunnel",
        "x-nabla-connect-device",
    }
)
_FORBIDDEN_PREFIX_HEADERS = (
    "x-forwarded-",
    "x-nabla-",
    "x-original-",
    "cf-",
    "tailscale-",
    "ngrok-",
)
_HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
    }
)
_WS_UPGRADE_HEADERS = frozenset({"connection", "upgrade"})


# ── Exceptions ────────────────────────────────────────────────────────────────


class ProtocolError(ValueError):
    """Base error for Nabla Connect protocol, framing, and crypto failures."""

    def __init__(self, message: str, *, code: str = "protocol_error") -> None:
        super().__init__(message)
        self.code = code


class DpopVerificationError(ProtocolError):
    """Raised when an ES256 DPoP proof fails verification."""


class MintAssertionError(ProtocolError):
    """Raised when a Relay EdDSA Mint Assertion JWT fails verification."""


class ClientMintProofError(MintAssertionError):
    """Raised when a Client ES256 mint proof JWT fails verification."""


class HandshakeError(ProtocolError):
    """Raised when an E2EE tunnel handshake fails validation or signature checks."""


class TunnelCipherError(ProtocolError):
    """Raised on AEAD tag failure, out-of-order/replayed seq_no, or oversize frame."""


def google_picture(*sources: Any) -> str:
    """표시 전용 사진 한 장. 계정 식별 · 이메일 확인 · 권한 판정에 쓰지 않는다."""
    for source in sources:
        if not isinstance(source, Mapping):
            continue
        for key in ("picture", "avatar_url"):
            value = source.get(key)
            if isinstance(value, str) and len(value) <= 2048 and _GOOGLE_PHOTO.fullmatch(value):
                return value
    return ""


# ── Base64url & Canonical JSON Helpers ────────────────────────────────────────


def b64url_encode(data: bytes) -> str:
    """Encode raw bytes to unpadded URL-safe Base64 ASCII."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(value: str) -> bytes:
    """Strictly decode unpadded (or padded) URL-safe Base64 ASCII."""
    if not isinstance(value, str) or not value:
        raise ProtocolError("empty base64url value", code="invalid_base64url")
    stripped = value.rstrip("=")
    if not stripped or not _B64URL_RE.fullmatch(stripped):
        raise ProtocolError("invalid base64url characters", code="invalid_base64url")
    padded = stripped + "=" * (-len(stripped) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except ValueError as exc:
        raise ProtocolError("invalid base64url encoding", code="invalid_base64url") from exc


ENGINE_DEVICE_HEADER = "x-nabla-engine-device"


def engine_account_key(google_sub: str) -> str:
    """같은 Google 신원의 앱과 동의 건을 하나의 예산으로 묶는다."""
    if not isinstance(google_sub, str) or not re.fullmatch(r"[!-~]{1,255}", google_sub):
        raise ValueError("Invalid Google identity")
    return hashlib.sha256(canonical_json(["engine-owner-v1", google_sub]).encode()).hexdigest()


def engine_account_claim(device: str, account_key: str, email: str) -> str:
    """공개 링크에는 Google 식별자와 메일 대신 기기별 대조값만 보낸다."""
    if (not _DEVICE_ID_RE.fullmatch(device) or not re.fullmatch(r"[0-9a-f]{64}", account_key)
            or not isinstance(email, str) or not email.strip()):
        raise ValueError("Missing engine account")
    return hashlib.sha256(canonical_json([device, account_key, email.strip().lower()]).encode()).hexdigest()


def engine_mcp_issuer(origin: str, device_id: str) -> str:
    if not _DEVICE_ID_RE.fullmatch(device_id) or not re.fullmatch(
        r"https://[a-z0-9.-]+(?::[0-9]{1,5})?", origin
    ):
        raise ValueError("Engine MCP needs a configured HTTPS relay origin and device")
    return f"{origin}/v1/devices/{device_id}/engine"


def engine_mcp_headers(operation: str, headers: Any) -> dict[str, str]:
    if operation not in ENGINE_MCP_ROUTES or not isinstance(headers, dict):
        raise ValueError("Invalid engine MCP request")
    mcp = operation in ("rpc", "terminate")
    patterns = {
        "authorization": r"(?i:Bearer) [a-zA-Z0-9._~+/=-]{1,8192}",
        "mcp-session-id": r"[!-~]{1,512}",
        "mcp-protocol-version": r"\d{4}-\d{2}-\d{2}",
    } if mcp else {}
    if operation == "approval":
        patterns[ENGINE_MCP_SOURCE_HEADER] = r"[0-9a-f]{32}"
    for key, value in headers.items():
        if (key not in patterns or not isinstance(value, str)
                or not re.fullmatch(patterns[key], value, flags=re.ASCII)):
            raise ValueError("Invalid engine MCP header")
    if mcp and "authorization" not in headers:
        raise ValueError("Missing engine MCP authorization")
    return {
        **headers,
        "accept": "application/json, text/event-stream" if mcp else "application/json",
        "content-type": "application/x-www-form-urlencoded" if operation == "token" else "application/json",
        "accept-encoding": "identity",
    }


def canonical_json(value: Any) -> str:
    """Canonical compact JSON with sorted keys (matches Engine stableStringify)."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


# ── Ed25519 Host / Relay Identity Helpers ─────────────────────────────────────


def generate_ed25519_keypair() -> tuple[ed25519.Ed25519PrivateKey, ed25519.Ed25519PublicKey]:
    """Generate a fresh Ed25519 identity keypair."""
    priv = ed25519.Ed25519PrivateKey.generate()
    return priv, priv.public_key()


def ed25519_public_key_bytes(pub: ed25519.Ed25519PublicKey | ed25519.Ed25519PrivateKey) -> bytes:
    """Extract raw 32-byte Ed25519 public key bytes."""
    if isinstance(pub, ed25519.Ed25519PrivateKey):
        pub = pub.public_key()
    return pub.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )


def ed25519_public_key_to_b64(pub: ed25519.Ed25519PublicKey | ed25519.Ed25519PrivateKey) -> str:
    """Encode a 32-byte Ed25519 public key as unpadded base64url."""
    return b64url_encode(ed25519_public_key_bytes(pub))


def ed25519_public_key_from_b64(pub_b64: str) -> ed25519.Ed25519PublicKey:
    """Decode a base64url raw 32-byte Ed25519 public key."""
    raw = b64url_decode(pub_b64)
    if len(raw) != 32:
        raise ProtocolError("Ed25519 public key must be 32 bytes", code="invalid_public_key")
    try:
        return ed25519.Ed25519PublicKey.from_public_bytes(raw)
    except ValueError as exc:
        raise ProtocolError("invalid Ed25519 public key", code="invalid_public_key") from exc


def ed25519_private_key_to_pem(priv: ed25519.Ed25519PrivateKey) -> bytes:
    """Serialize an Ed25519 private key to unencrypted PKCS8 PEM."""
    return priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )


def ed25519_private_key_from_pem(pem_data: bytes | str) -> ed25519.Ed25519PrivateKey:
    """Load an Ed25519 private key from PKCS8 PEM."""
    raw = pem_data.encode("utf-8") if isinstance(pem_data, str) else pem_data
    try:
        key = serialization.load_pem_private_key(raw, password=None)
    except (TypeError, ValueError) as exc:
        raise ProtocolError("invalid Ed25519 PEM private key", code="invalid_private_key") from exc
    if not isinstance(key, ed25519.Ed25519PrivateKey):
        raise ProtocolError("PEM key is not Ed25519", code="invalid_private_key")
    return key


def ed25519_keypair_to_json_dict(priv: ed25519.Ed25519PrivateKey) -> dict[str, str]:
    """Serialize an Ed25519 keypair + derived device_id to a JSON-safe dict."""
    priv_raw = priv.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub_raw = ed25519_public_key_bytes(priv)
    return {
        "kty": "OKP",
        "crv": "Ed25519",
        "d": b64url_encode(priv_raw),
        "x": b64url_encode(pub_raw),
        "device_id": derive_device_id(pub_raw),
    }


def _eq_str(a: str, b: str) -> bool:
    """Constant-time UTF-8 string equality (avoids TypeError on non-ASCII strings in hmac.compare_digest)."""
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def ed25519_keypair_from_json_dict(data: Mapping[str, Any]) -> ed25519.Ed25519PrivateKey:
    """Load an Ed25519 private key from a JSON dict created by ed25519_keypair_to_json_dict."""
    if not isinstance(data, Mapping) or data.get("kty") != "OKP" or data.get("crv") != "Ed25519":
        raise ProtocolError("invalid Ed25519 JSON keypair metadata", code="invalid_private_key")
    priv_raw = b64url_decode(str(data.get("d") or ""))
    if len(priv_raw) != 32:
        raise ProtocolError("Ed25519 private key must be 32 bytes", code="invalid_private_key")
    priv = ed25519.Ed25519PrivateKey.from_private_bytes(priv_raw)
    pub_raw = ed25519_public_key_bytes(priv)
    if "x" in data and not _eq_str(str(data["x"]), b64url_encode(pub_raw)):
        raise ProtocolError("Ed25519 public key mismatch in JSON keypair", code="invalid_private_key")
    if "device_id" in data and not verify_device_id(str(data["device_id"]), pub_raw):
        raise ProtocolError("Ed25519 device_id mismatch in JSON keypair", code="invalid_private_key")
    return priv


def ed25519_public_jwk(pub: ed25519.Ed25519PublicKey | ed25519.Ed25519PrivateKey, kid: str) -> dict[str, str]:
    """Export an Ed25519 public key as a JWKS entry (`alg: EdDSA`)."""
    return {
        "kty": "OKP",
        "crv": "Ed25519",
        "alg": "EdDSA",
        "use": "sig",
        "kid": kid,
        "x": ed25519_public_key_to_b64(pub),
    }


def derive_device_id(pub_raw_32b: bytes) -> str:
    """Derive canonical Host device_id from a raw 32-byte Ed25519 public key.

    Format: ``"dev_" + base32_lower(sha256(pub_raw_32b))[:26]``.
    """
    if not isinstance(pub_raw_32b, (bytes, bytearray)) or len(pub_raw_32b) != 32:
        raise ProtocolError("Ed25519 public key must be exactly 32 bytes", code="invalid_public_key")
    digest = hashlib.sha256(bytes(pub_raw_32b)).digest()
    encoded = base64.b32encode(digest).decode("ascii").rstrip("=").lower()
    return "dev_" + encoded[:26]


def verify_device_id(device_id: str, pub_raw_32b: bytes) -> bool:
    """Verify that ``device_id`` matches ``derive_device_id(pub_raw_32b)``."""
    if not isinstance(device_id, str) or not _DEVICE_ID_RE.fullmatch(device_id):
        return False
    if not isinstance(pub_raw_32b, (bytes, bytearray)) or len(pub_raw_32b) != 32:
        return False
    expected = derive_device_id(bytes(pub_raw_32b))
    return _eq_str(device_id, expected)


def _resolve_ed25519_pub(pub: ed25519.Ed25519PublicKey | bytes | str) -> tuple[ed25519.Ed25519PublicKey, bytes]:
    if isinstance(pub, ed25519.Ed25519PublicKey):
        return pub, ed25519_public_key_bytes(pub)
    if isinstance(pub, str):
        cleaned = pub.strip()
        if cleaned.startswith("-----BEGIN "):
            try:
                loaded = serialization.load_pem_public_key(cleaned.encode("utf-8"))
            except ValueError as exc:
                raise ProtocolError("invalid Ed25519 PEM public key", code="invalid_public_key") from exc
            if not isinstance(loaded, ed25519.Ed25519PublicKey):
                raise ProtocolError("PEM public key is not Ed25519", code="invalid_public_key")
            return loaded, ed25519_public_key_bytes(loaded)
        raw = b64url_decode(cleaned)
        if len(raw) == 32:
            try:
                key = ed25519.Ed25519PublicKey.from_public_bytes(raw)
                return key, raw
            except ValueError as exc:
                raise ProtocolError("invalid Ed25519 public key", code="invalid_public_key") from exc
        if len(raw) == 44:
            try:
                loaded = serialization.load_der_public_key(raw)
                if isinstance(loaded, ed25519.Ed25519PublicKey):
                    return loaded, ed25519_public_key_bytes(loaded)
            except ValueError as exc:
                raise ProtocolError("invalid Ed25519 SPKI public key", code="invalid_public_key") from exc
        raise ProtocolError("Ed25519 public key must be 32 bytes", code="invalid_public_key")
    if isinstance(pub, (bytes, bytearray)) and len(pub) == 32:
        raw = bytes(pub)
        return ed25519.Ed25519PublicKey.from_public_bytes(raw), raw
    raise ProtocolError("invalid Ed25519 public key representation", code="invalid_public_key")


def build_device_registration_payload(
    *,
    device_id: str,
    owner_user_id: str,
    timestamp: int,
    name: str = "",
    platform: str = "",
    engine_environment_id: str | None = None,
    engine_signing_public_key: str | None = None,
    direct_endpoints: Sequence[str] = (),
    nonce: str = "",
) -> dict[str, Any]:
    """Build the canonical signed device registration payload dict."""
    return {
        "device_id": device_id,
        "direct_endpoints": list(direct_endpoints),
        "engine_environment_id": engine_environment_id,
        "engine_signing_public_key": engine_signing_public_key,
        "name": name,
        "nonce": nonce,
        "owner_user_id": owner_user_id,
        "platform": platform,
        "ts": int(timestamp),
    }


def _device_registration_message(payload_json: str) -> bytes:
    return b"nabla-connect-register-v2|" + payload_json.encode("utf-8")


def sign_device_registration(
    priv: ed25519.Ed25519PrivateKey,
    *,
    device_id: str,
    owner_user_id: str,
    timestamp: int | None = None,
    name: str = "",
    platform: str = "",
    engine_environment_id: str | None = None,
    engine_signing_public_key: str | None = None,
    direct_endpoints: Sequence[str] = (),
    nonce: str | None = None,
) -> tuple[str, int, str]:
    """Sign a canonical JSON Host device registration payload with the Host's Ed25519 key.

    Returns ``(signature_b64, timestamp, nonce)``.
    """
    ts = int(time.time()) if timestamp is None else int(timestamp)
    resolved_nonce = nonce if (isinstance(nonce, str) and nonce) else secrets.token_urlsafe(16)
    payload = build_device_registration_payload(
        device_id=device_id,
        owner_user_id=owner_user_id,
        timestamp=ts,
        name=name,
        platform=platform,
        engine_environment_id=engine_environment_id,
        engine_signing_public_key=engine_signing_public_key,
        direct_endpoints=direct_endpoints,
        nonce=resolved_nonce,
    )
    msg = _device_registration_message(canonical_json(payload))
    return b64url_encode(priv.sign(msg)), ts, resolved_nonce


def verify_device_registration(
    pub: ed25519.Ed25519PublicKey | bytes | str,
    signature_b64: str,
    *,
    device_id: str,
    owner_user_id: str,
    timestamp: int,
    name: str = "",
    platform: str = "",
    engine_environment_id: str | None = None,
    engine_signing_public_key: str | None = None,
    direct_endpoints: Sequence[str] = (),
    nonce: str = "",
    now: float | None = None,
    max_skew_s: int = CLOCK_SKEW_S,
) -> bool:
    """Verify a Host device registration self-signature and device_id binding."""
    try:
        pub_key, pub_raw = _resolve_ed25519_pub(pub)
        if not verify_device_id(device_id, pub_raw):
            return False
        current = time.time() if now is None else float(now)
        if isinstance(timestamp, bool) or not isinstance(timestamp, int):
            return False
        if abs(current - timestamp) > max_skew_s:
            return False
        sig = b64url_decode(signature_b64)
        if len(sig) != 64:
            return False
        payload = build_device_registration_payload(
            device_id=device_id,
            owner_user_id=owner_user_id,
            timestamp=timestamp,
            name=name,
            platform=platform,
            engine_environment_id=engine_environment_id,
            engine_signing_public_key=engine_signing_public_key,
            direct_endpoints=direct_endpoints,
            nonce=nonce,
        )
        msg = _device_registration_message(canonical_json(payload))
        pub_key.verify(sig, msg)
        return True
    except (ProtocolError, InvalidSignature, ValueError):
        return False


def verify_device_registration_record(
    pub: ed25519.Ed25519PublicKey | bytes | str,
    registration_payload_json: str | None,
    signature_b64: str | None,
    *,
    expected_device_id: str | None = None,
    expected_owner_user_id: str | None = None,
) -> dict[str, Any] | None:
    """Verify a stored Host-signed device registration record returned by GET /v1/devices.

    Does not check registration age skew (registration may have occurred earlier); instead
    verifies Host Ed25519 signature over canonical JSON and ``device_id`` / ``owner_user_id`` binding.
    """
    if (
        not isinstance(registration_payload_json, str)
        or not registration_payload_json
        or len(registration_payload_json) > 16_384
        or not isinstance(signature_b64, str)
        or not signature_b64
    ):
        return None
    try:
        pub_key, pub_raw = _resolve_ed25519_pub(pub)
        sig = b64url_decode(signature_b64)
        if len(sig) != 64:
            return None
        parsed = json.loads(registration_payload_json)
        if not isinstance(parsed, dict):
            return None
        if canonical_json(parsed) != registration_payload_json:
            return None
        rec_device_id = parsed.get("device_id")
        if not isinstance(rec_device_id, str) or not verify_device_id(rec_device_id, pub_raw):
            return None
        if expected_device_id is not None and rec_device_id != expected_device_id:
            return None
        if expected_owner_user_id is not None and parsed.get("owner_user_id") != expected_owner_user_id:
            return None
        pub_key.verify(sig, _device_registration_message(registration_payload_json))
        return parsed
    except (ProtocolError, InvalidSignature, ValueError, json.JSONDecodeError):
        return None


def direct_probe_sign_payload(environment_id: str, challenge: str) -> bytes:
    """Canonical challenge message signed by the Host Engine's Ed25519 key for Direct probes."""
    return b"nabla-direct-v1|" + environment_id.encode("utf-8") + b"|" + challenge.encode("utf-8")


def sign_direct_probe_proof(
    priv: ed25519.Ed25519PrivateKey,
    *,
    environment_id: str,
    challenge: str,
) -> str:
    """Sign a Direct endpoint probe challenge with the Engine's Ed25519 signing key."""
    return b64url_encode(priv.sign(direct_probe_sign_payload(environment_id, challenge)))


def verify_direct_probe_proof(
    pub: ed25519.Ed25519PublicKey | bytes | str,
    signature_b64: str,
    *,
    environment_id: str,
    challenge: str,
) -> bool:
    """Verify the Engine's Ed25519 signature over a Direct endpoint probe challenge."""
    if not isinstance(environment_id, str) or not environment_id or not isinstance(challenge, str) or not challenge:
        return False
    try:
        pub_key, _ = _resolve_ed25519_pub(pub)
        sig = b64url_decode(signature_b64)
        if len(sig) != 64:
            return False
        pub_key.verify(sig, direct_probe_sign_payload(environment_id, challenge))
        return True
    except (ProtocolError, InvalidSignature, ValueError):
        return False


def _host_hello_message(*, device_id: str, nonce: str) -> bytes:
    return f"nabla-connect-host-hello-v1|{device_id}|{nonce}".encode("utf-8")


def sign_host_hello(priv: ed25519.Ed25519PrivateKey, *, device_id: str, nonce: str) -> str:
    """Sign a Relay WS ``hello_challenge`` nonce with the Host's Ed25519 private key."""
    return b64url_encode(priv.sign(_host_hello_message(device_id=device_id, nonce=nonce)))


def verify_host_hello(
    pub: ed25519.Ed25519PublicKey | bytes | str,
    signature_b64: str,
    *,
    device_id: str,
    nonce: str,
) -> bool:
    """Verify a Host WS ``hello_auth`` challenge-response signature."""
    if not isinstance(nonce, str) or not nonce:
        return False
    try:
        pub_key, pub_raw = _resolve_ed25519_pub(pub)
        if not verify_device_id(device_id, pub_raw):
            return False
        sig = b64url_decode(signature_b64)
        if len(sig) != 64:
            return False
        pub_key.verify(sig, _host_hello_message(device_id=device_id, nonce=nonce))
        return True
    except (ProtocolError, InvalidSignature, ValueError):
        return False


# ── A computer's call about itself to the remote MCP gateway (D870) ───────────


def sign_computer_call(priv: ed25519.Ed25519PrivateKey, body: bytes) -> str:
    """Sign the whole body of a computer's call with its device key."""
    return COMPUTER_CALL_PREFIX + b64url_encode(priv.sign(_COMPUTER_CALL_DOMAIN + body))


def verify_computer_call(
    signature: str, body: bytes, *, audience: str, now: float | None = None, max_skew_s: int = CLOCK_SKEW_S
) -> tuple[str, dict[str, Any]]:
    """Verify a computer's call and return ``(device_id, call)``.

    The device ID comes from the key that signed the body, so a computer can only speak about itself. The caller still has to
    refuse a nonce it has seen and to verify the account proof inside the call.
    """
    if len(body) > MAX_COMPUTER_CALL_BYTES or not isinstance(signature, str) or not signature.startswith(COMPUTER_CALL_PREFIX):
        raise ProtocolError("invalid computer call", code="invalid_call")
    try:
        call = json.loads(body)
        if not _COMPUTER_KEY_RE.fullmatch(call["key"]):  # raw base64url only, never PEM or DER
            raise ValueError("not a raw public key")
        pub_key, pub_raw = _resolve_ed25519_pub(call["key"])
        pub_key.verify(b64url_decode(signature[len(COMPUTER_CALL_PREFIX):]), _COMPUTER_CALL_DOMAIN + body)
        issued, nonce = call["issued"], call["nonce"]
    except (ProtocolError, InvalidSignature, ValueError, KeyError, TypeError, RecursionError) as exc:
        raise ProtocolError("computer call signature verification failed", code="invalid_call") from exc
    if (call.get("audience") != audience or type(issued) is not int or not 0 < issued < 2**40
            or not isinstance(nonce, str) or not re.fullmatch(r"[0-9a-f]{32}", nonce)):
        raise ProtocolError("invalid computer call", code="invalid_call")
    if abs((time.time() if now is None else now) - issued) > max_skew_s:
        raise ProtocolError("computer call is not fresh", code="clock_wrong")
    return derive_device_id(pub_raw), call


# ── EC P-256 (ES256) DPoP Key & Proof Helpers ─────────────────────────────────


def generate_dpop_keypair() -> tuple[ec.EllipticCurvePrivateKey, ec.EllipticCurvePublicKey]:
    """Generate a fresh EC NIST P-256 (`ES256`) keypair for Client DPoP identity."""
    priv = ec.generate_private_key(ec.SECP256R1())
    return priv, priv.public_key()


def dpop_public_jwk(key: ec.EllipticCurvePublicKey | ec.EllipticCurvePrivateKey) -> dict[str, str]:
    """Export an EC P-256 public key as a canonical public JWK (`kty, crv, x, y`)."""
    pub = key.public_key() if isinstance(key, ec.EllipticCurvePrivateKey) else key
    if not isinstance(pub.curve, ec.SECP256R1):
        raise ProtocolError("DPoP key must use EC P-256", code="invalid_dpop_key")
    nums = pub.public_numbers()
    return {
        "kty": "EC",
        "crv": "P-256",
        "x": b64url_encode(nums.x.to_bytes(32, "big")),
        "y": b64url_encode(nums.y.to_bytes(32, "big")),
    }


def dpop_keypair_to_json_dict(priv: ec.EllipticCurvePrivateKey) -> dict[str, str]:
    """Serialize an EC P-256 DPoP keypair + RFC 7638 thumbprint to a JSON-safe dict."""
    if not isinstance(priv.curve, ec.SECP256R1):
        raise ProtocolError("DPoP key must use EC P-256", code="invalid_dpop_key")
    pub_jwk = dpop_public_jwk(priv)
    priv_val = priv.private_numbers().private_value
    return {
        **pub_jwk,
        "d": b64url_encode(priv_val.to_bytes(32, "big")),
        "jkt": compute_dpop_jkt(pub_jwk),
    }


def dpop_keypair_from_json_dict(data: Mapping[str, Any]) -> ec.EllipticCurvePrivateKey:
    """Load an EC P-256 DPoP private key from a JSON dict."""
    if not isinstance(data, Mapping) or data.get("kty") != "EC" or data.get("crv") != "P-256":
        raise ProtocolError("invalid EC P-256 DPoP JSON keypair", code="invalid_dpop_key")
    d_raw = b64url_decode(str(data.get("d") or ""))
    if len(d_raw) != 32:
        raise ProtocolError("EC P-256 private scalar must be 32 bytes", code="invalid_dpop_key")
    d_int = int.from_bytes(d_raw, "big")
    priv = ec.derive_private_key(d_int, ec.SECP256R1())
    pub_jwk = dpop_public_jwk(priv)
    if "x" in data and not _eq_str(str(data["x"]), pub_jwk["x"]):
        raise ProtocolError("DPoP JWK x coordinate mismatch", code="invalid_dpop_key")
    if "y" in data and not _eq_str(str(data["y"]), pub_jwk["y"]):
        raise ProtocolError("DPoP JWK y coordinate mismatch", code="invalid_dpop_key")
    if "jkt" in data and not _eq_str(str(data["jkt"]), compute_dpop_jkt(pub_jwk)):
        raise ProtocolError("DPoP JWK thumbprint mismatch", code="invalid_dpop_key")
    return priv


def _validate_p256_public_jwk(jwk: Mapping[str, Any], *, forbid_private: bool = False) -> tuple[dict[str, str], ec.EllipticCurvePublicKey]:
    if not isinstance(jwk, Mapping):
        raise DpopVerificationError("DPoP JWK must be an object", code="malformed_proof")
    if forbid_private and "d" in jwk:
        raise DpopVerificationError("DPoP JWK header must not include private parameter 'd'", code="malformed_proof")
    kty = jwk.get("kty")
    crv = jwk.get("crv")
    x_val = jwk.get("x")
    y_val = jwk.get("y")
    if kty != "EC" or crv != "P-256" or not isinstance(x_val, str) or not isinstance(y_val, str):
        raise DpopVerificationError("DPoP JWK must be EC P-256 with x and y", code="malformed_proof")
    x_raw = b64url_decode(x_val)
    y_raw = b64url_decode(y_val)
    if len(x_raw) != 32 or len(y_raw) != 32:
        raise DpopVerificationError("EC P-256 coordinates must be 32 bytes", code="malformed_proof")
    try:
        pub_key = ec.EllipticCurvePublicNumbers(
            int.from_bytes(x_raw, "big"),
            int.from_bytes(y_raw, "big"),
            ec.SECP256R1(),
        ).public_key()
    except ValueError as exc:
        raise DpopVerificationError("invalid EC P-256 point", code="malformed_proof") from exc
    clean = {"kty": "EC", "crv": "P-256", "x": x_val, "y": y_val}
    return clean, pub_key


def dpop_public_key_from_jwk(jwk: Mapping[str, Any]) -> ec.EllipticCurvePublicKey:
    """Validate a public EC P-256 JWK (forbidding private 'd') and return its public key."""
    _, pub_key = _validate_p256_public_jwk(jwk, forbid_private=True)
    return pub_key


def compute_dpop_jkt(jwk: Mapping[str, Any]) -> str:
    """Compute RFC 7638 canonical SHA-256 JWK thumbprint for an EC P-256 JWK.

    Matches Engine's ``computeDpopJwkThumbprint`` verbatim.
    """
    clean, _ = _validate_p256_public_jwk(jwk, forbid_private=False)
    thumbprint_input = canonical_json(
        {
            "crv": clean["crv"],
            "kty": clean["kty"],
            "x": clean["x"],
            "y": clean["y"],
        }
    )
    return b64url_encode(hashlib.sha256(thumbprint_input.encode("utf-8")).digest())


def normalize_dpop_htu(url: str) -> str:
    """Normalize a URL for RFC 9449 DPoP ``htu`` comparison.

    Lowercases scheme and host, strips default ports, strips query and fragment,
    and ensures a non-empty path (``"/"``). Matches WHATWG ``new URL(url)``.
    """
    if not isinstance(url, str) or not url.strip():
        raise DpopVerificationError("invalid DPoP htu URL", code="url_mismatch")
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError as exc:
        raise DpopVerificationError("malformed DPoP htu URL", code="url_mismatch") from exc
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https", "ws", "wss"):
        raise DpopVerificationError("unsupported DPoP htu scheme", code="url_mismatch")
    if parts.username is not None or parts.password is not None:
        raise DpopVerificationError("DPoP htu must not contain credentials", code="url_mismatch")
    host = (parts.hostname or "").lower()
    if not host:
        raise DpopVerificationError("DPoP htu missing host", code="url_mismatch")
    if ":" in host and not host.startswith("["):
        host_formatted = f"[{host}]"
    else:
        host_formatted = host
    default_port = 443 if scheme in ("https", "wss") else 80
    port_part = f":{port}" if port is not None and port != default_port else ""
    path = parts.path if parts.path else "/"
    return f"{scheme}://{host_formatted}{port_part}{path}"


@dataclass(frozen=True)
class DpopProofClaims:
    """Verified claims extracted from an ES256 DPoP proof JWT."""

    jkt: str
    jwk: dict[str, str]
    jti: str
    iat: int
    htm: str
    htu: str
    nonce: str | None = None
    ath: str | None = None


def create_dpop_proof(
    private_key: ec.EllipticCurvePrivateKey,
    method: str,
    url: str,
    nonce: str | None = None,
    *,
    jti: str | None = None,
    iat: int | None = None,
    access_token: str | None = None,
) -> str:
    """Create a signed RFC 9449 ``ES256`` DPoP proof JWT."""
    if not isinstance(private_key.curve, ec.SECP256R1):
        raise ProtocolError("DPoP private key must be EC P-256", code="invalid_dpop_key")
    pub_jwk = dpop_public_jwk(private_key)
    payload: dict[str, Any] = {
        "htm": method.upper(),
        "htu": normalize_dpop_htu(url),
        "jti": jti if jti is not None else secrets.token_urlsafe(24),
        "iat": int(time.time()) if iat is None else int(iat),
    }
    if nonce is not None:
        payload["nonce"] = nonce
    if access_token is not None:
        payload["ath"] = b64url_encode(hashlib.sha256(access_token.encode("ascii")).digest())
    headers = {
        "typ": DPOP_TYP,
        "alg": "ES256",
        "jwk": pub_jwk,
    }
    return jwt.encode(payload, private_key, algorithm="ES256", headers=headers)


def verify_dpop_proof(
    dpop_jwt: str,
    expected_method: str,
    expected_url: str,
    *,
    now: float | None = None,
    max_skew_s: int = CLOCK_SKEW_S,
    expected_jkt: str | None = None,
    expected_nonce: str | None = None,
    expected_access_token: str | None = None,
) -> DpopProofClaims:
    """Strictly verify an ``ES256`` EC P-256 DPoP proof JWT."""
    if not isinstance(dpop_jwt, str) or not dpop_jwt.strip():
        raise DpopVerificationError("missing DPoP proof", code="missing_proof")
    token = dpop_jwt.strip()
    if len(token) > 8192 or token.count(".") != 2:
        raise DpopVerificationError("malformed DPoP JWT", code="malformed_proof")
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise DpopVerificationError("unreadable DPoP header", code="malformed_proof") from exc

    if header.get("typ") != DPOP_TYP:
        raise DpopVerificationError("invalid DPoP typ header", code="malformed_proof")
    if header.get("alg") != "ES256":
        raise DpopVerificationError("DPoP alg must be ES256", code="invalid_alg")

    clean_jwk, pub_key = _validate_p256_public_jwk(header.get("jwk"), forbid_private=True)
    try:
        payload = jwt.decode(
            token,
            pub_key,
            algorithms=["ES256"],
            options={
                "verify_signature": True,
                "verify_aud": False,
                "verify_iss": False,
                "verify_exp": False,
                "verify_nbf": False,
                "verify_iat": False,
                "require": ["htm", "htu", "jti", "iat"],
            },
        )
    except jwt.PyJWTError as exc:
        raise DpopVerificationError("invalid DPoP signature or payload", code="invalid_signature") from exc

    htm = payload.get("htm")
    if not isinstance(htm, str) or htm.upper() != expected_method.upper():
        raise DpopVerificationError("DPoP htm method mismatch", code="method_mismatch")

    raw_htu = payload.get("htu")
    if not isinstance(raw_htu, str) or not raw_htu:
        raise DpopVerificationError("DPoP htu missing", code="url_mismatch")
    try:
        parsed_raw_htu = urlsplit(raw_htu)
    except ValueError as exc:
        raise DpopVerificationError("DPoP htu malformed", code="url_mismatch") from exc
    if parsed_raw_htu.query or parsed_raw_htu.fragment:
        raise DpopVerificationError("DPoP htu must not contain query or fragment", code="url_mismatch")
    norm_claimed = normalize_dpop_htu(raw_htu)
    norm_expected = normalize_dpop_htu(expected_url)
    if norm_claimed != norm_expected:
        raise DpopVerificationError("DPoP htu URL mismatch", code="url_mismatch")

    jti = payload.get("jti")
    if not isinstance(jti, str) or not (1 <= len(jti) <= 256):
        raise DpopVerificationError("invalid DPoP jti", code="malformed_proof")

    iat = payload.get("iat")
    if isinstance(iat, bool) or not isinstance(iat, int):
        raise DpopVerificationError("invalid DPoP iat", code="malformed_proof")

    current = time.time() if now is None else float(now)
    if abs(current - iat) > max_skew_s:
        raise DpopVerificationError("DPoP proof outside allowed time window", code="time_window")

    jkt = compute_dpop_jkt(clean_jwk)
    if expected_jkt is not None and not _eq_str(jkt, expected_jkt):
        raise DpopVerificationError("DPoP key thumbprint mismatch", code="key_mismatch")

    nonce = payload.get("nonce")
    if nonce is not None and not isinstance(nonce, str):
        raise DpopVerificationError("invalid DPoP nonce", code="malformed_proof")
    if expected_nonce is not None and (nonce is None or not _eq_str(nonce, expected_nonce)):
        raise DpopVerificationError("DPoP nonce mismatch", code="nonce_mismatch")

    ath = payload.get("ath")
    if ath is not None and not isinstance(ath, str):
        raise DpopVerificationError("invalid DPoP ath", code="malformed_proof")
    if expected_access_token is not None:
        expected_ath = b64url_encode(hashlib.sha256(expected_access_token.encode("ascii")).digest())
        if ath is None or not _eq_str(ath, expected_ath):
            raise DpopVerificationError("DPoP ath mismatch", code="access_token_hash_mismatch")

    return DpopProofClaims(
        jkt=jkt,
        jwk=clean_jwk,
        jti=jti,
        iat=iat,
        htm=htm.upper(),
        htu=norm_claimed,
        nonce=nonce,
        ath=ath,
    )


# ── Human Verification Code ───────────────────────────────────────────────────


def compute_verification_code(host_device_id: str, client_jkt: str) -> str:
    """Compute deterministic 6-char Crockford Base32 verification code ``XXX-XXX``."""
    if not isinstance(host_device_id, str) or not host_device_id:
        raise ProtocolError("host_device_id is required", code="invalid_input")
    if not isinstance(client_jkt, str) or not client_jkt:
        raise ProtocolError("client_jkt is required", code="invalid_input")
    digest = hashlib.sha256(f"nabla-connect-v1:{host_device_id}:{client_jkt}".encode("utf-8")).digest()
    top30 = ((digest[0] << 24) | (digest[1] << 16) | (digest[2] << 8) | digest[3]) >> 2
    chars = [CROCKFORD_BASE32_ALPHABET[(top30 >> (25 - 5 * i)) & 0x1F] for i in range(6)]
    return f"{''.join(chars[:3])}-{''.join(chars[3:])}"


# ── Client Mint Proof (ES256) & Relay Mint Assertion JWT (EdDSA) ──────────────


@dataclass(frozen=True)
class ClientMintProofClaims:
    """Verified claims extracted from a Client-signed ES256 mint proof JWT."""

    host_device_id: str
    client_jkt: str
    client_jwk: dict[str, str]
    client_enc_pub: str
    requested_role: str
    jti: str
    iat: int
    exp: int
    client_label: str = ""
    pairing_proof: str = ""
    approved_only: bool = False
    manual_connect: bool = False
    approval_id: str = ""


def _canonical_client_label(raw: str | None) -> str:
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ProtocolError("client_label must be a string", code="invalid_claims")
    return raw.strip()[:120]


def sign_client_mint_proof(
    client_dpop_priv: ec.EllipticCurvePrivateKey,
    *,
    host_device_id: str,
    client_enc_pub: str,
    requested_role: str = "client",
    client_label: str = "",
    pairing_proof: str = "",
    approved_only: bool = False,
    manual_connect: bool = False,
    approval_id: str = "",
    jti: str | None = None,
    iat: int | None = None,
    now: float | None = None,
    ttl_s: int = 60,
) -> str:
    """Create a Client-signed ES256 proof binding ``client_enc_pub``, ``requested_role``, ``client_label``, and ``host_device_id``.

    ``pairing_proof`` is optional: the tag of a one-time pairing code (``connect_pairing``). Older Relays and Hosts ignore it.
    """
    if not isinstance(client_dpop_priv.curve, ec.SECP256R1):
        raise ProtocolError("client key must be EC P-256", code="invalid_dpop_key")
    if not isinstance(host_device_id, str) or not host_device_id:
        raise ProtocolError("host_device_id is required", code="invalid_input")
    if requested_role not in ("client", "peer"):
        raise ProtocolError("requested_role must be 'client' or 'peer'", code="invalid_role")
    if len(b64url_decode(client_enc_pub)) != 32:
        raise ProtocolError("client_enc_pub must be 32-byte X25519 public key", code="invalid_public_key")
    if isinstance(ttl_s, bool) or int(ttl_s) < 1:
        raise ProtocolError("client mint proof ttl_s must be positive", code="invalid_claims")
    canonical_label = _canonical_client_label(client_label)
    pub_jwk = dpop_public_jwk(client_dpop_priv)
    client_jkt = compute_dpop_jkt(pub_jwk)
    issued_at = int(iat) if iat is not None else (int(time.time()) if now is None else int(now))
    payload = {
        "aud": host_device_id,
        "sub": client_jkt,
        "client_enc_pub": client_enc_pub,
        "requested_role": requested_role,
        "client_label": canonical_label,
        "jti": jti if jti is not None else secrets.token_urlsafe(24),
        "iat": issued_at,
        "exp": issued_at + int(ttl_s),
    }
    if approval_id:
        payload["approval_id"] = approval_id
    if manual_connect is True:
        payload["manual_connect"] = True
    if approved_only:
        payload["approved_only"] = True
    if pairing_proof:
        payload["pairing_proof"] = pairing_proof
    headers = {
        "typ": CLIENT_MINT_PROOF_TYP,
        "alg": "ES256",
        "jwk": pub_jwk,
    }
    return jwt.encode(payload, client_dpop_priv, algorithm="ES256", headers=headers)


def verify_client_mint_proof(
    token: str,
    *,
    expected_host_device_id: str,
    expected_client_jwk: Mapping[str, Any] | None = None,
    expected_client_jkt: str | None = None,
    expected_client_label: str | None = None,
    now: float | None = None,
    max_skew_s: int = CLOCK_SKEW_S,
) -> ClientMintProofClaims:
    """Strictly verify a Client-signed ES256 mint proof against pinned/expected client JWK."""
    if not isinstance(token, str) or not token.strip() or len(token) > 8192:
        raise ClientMintProofError("invalid client mint proof token", code="invalid_client_mint_proof")
    raw = token.strip()
    if raw.count(".") != 2:
        raise ClientMintProofError("malformed client mint proof JWT", code="invalid_client_mint_proof")
    try:
        header = jwt.get_unverified_header(raw)
    except jwt.PyJWTError as exc:
        raise ClientMintProofError("unreadable client mint proof header", code="invalid_client_mint_proof") from exc

    if header.get("typ") != CLIENT_MINT_PROOF_TYP:
        raise ClientMintProofError("invalid client mint proof typ", code="invalid_client_mint_proof")
    if header.get("alg") != "ES256":
        raise ClientMintProofError("client mint proof alg must be ES256", code="invalid_alg")

    try:
        clean_jwk, header_pub_key = _validate_p256_public_jwk(header.get("jwk"), forbid_private=True)
    except ProtocolError as exc:
        raise ClientMintProofError(str(exc), code="invalid_client_mint_proof") from exc

    jkt = compute_dpop_jkt(clean_jwk)
    verify_pub_key = header_pub_key
    if expected_client_jwk is not None:
        try:
            pinned_jwk, pinned_pub_key = _validate_p256_public_jwk(expected_client_jwk, forbid_private=True)
        except ProtocolError as exc:
            raise ClientMintProofError("invalid pinned client JWK", code="key_mismatch") from exc
        if pinned_jwk != clean_jwk:
            raise ClientMintProofError("client mint proof JWK does not match pinned client JWK", code="key_mismatch")
        verify_pub_key = pinned_pub_key

    if expected_client_jkt is not None and not _eq_str(jkt, expected_client_jkt):
        raise ClientMintProofError("client mint proof jkt mismatch", code="key_mismatch")

    try:
        claims = jwt.decode(
            raw,
            verify_pub_key,
            algorithms=["ES256"],
            audience=expected_host_device_id,
            options={
                "verify_signature": True,
                "verify_aud": True,
                "verify_iss": False,
                "verify_exp": False,
                "verify_nbf": False,
                "verify_iat": False,
                "require": ["aud", "sub", "client_enc_pub", "requested_role", "client_label", "jti", "iat", "exp"],
            },
        )
    except jwt.PyJWTError as exc:
        raise ClientMintProofError("client mint proof signature or claims invalid", code="invalid_client_mint_proof") from exc

    if not _eq_str(str(claims.get("sub") or ""), jkt):
        raise ClientMintProofError("client mint proof sub mismatch", code="key_mismatch")

    exp = claims.get("exp")
    iat = claims.get("iat")
    if isinstance(exp, bool) or not isinstance(exp, int) or isinstance(iat, bool) or not isinstance(iat, int):
        raise ClientMintProofError("invalid client mint proof exp/iat", code="invalid_claims")
    if exp <= iat:
        raise ClientMintProofError("invalid client mint proof lifetime", code="invalid_claims")
    if (exp - iat) > MAX_CLIENT_MINT_PROOF_TTL_S:
        raise ClientMintProofError("client mint proof lifetime exceeds maximum", code="ttl_too_long")
    current = time.time() if now is None else float(now)
    if current - max_skew_s >= exp:
        raise ClientMintProofError("client mint proof expired", code="expired")
    if iat > current + max_skew_s:
        raise ClientMintProofError("client mint proof issued in future", code="future_iat")

    jti = claims.get("jti")
    if not isinstance(jti, str) or not (1 <= len(jti) <= 256):
        raise ClientMintProofError("invalid client mint proof jti", code="invalid_claims")
    role = claims.get("requested_role")
    if role not in ("client", "peer"):
        raise ClientMintProofError("invalid client mint proof requested_role", code="invalid_claims")
    raw_label = claims.get("client_label")
    if not isinstance(raw_label, str) or len(raw_label) > 120 or raw_label != raw_label.strip():
        raise ClientMintProofError("invalid client mint proof client_label", code="invalid_claims")
    if expected_client_label is not None:
        canonical_expected = _canonical_client_label(expected_client_label)
        if not _eq_str(raw_label, canonical_expected):
            raise ClientMintProofError("client mint proof client_label mismatch", code="label_mismatch")
    enc_pub = str(claims.get("client_enc_pub") or "")
    try:
        if len(b64url_decode(enc_pub)) != 32:
            raise ClientMintProofError("invalid client_enc_pub in client mint proof", code="invalid_claims")
    except ProtocolError as exc:
        raise ClientMintProofError(str(exc), code="invalid_claims") from exc
    pairing_proof = claims.get("pairing_proof", "")
    if not isinstance(pairing_proof, str) or not re.fullmatch(r"(?:[A-Za-z0-9_-]{43})?", pairing_proof):
        raise ClientMintProofError("invalid client mint proof pairing_proof", code="invalid_claims")

    approved_only = claims.get("approved_only", False)
    if not isinstance(approved_only, bool) or (approved_only and (pairing_proof or role != "client")):
        raise ClientMintProofError("invalid approved_only request", code="invalid_claims")

    manual_connect = claims.get("manual_connect", False)
    if not isinstance(manual_connect, bool) or (manual_connect and (approved_only or pairing_proof or role != "client")):
        raise ClientMintProofError("invalid manual_connect request", code="invalid_claims")

    approval_id = claims.get("approval_id", "")
    if not isinstance(approval_id, str) or (approval_id and (
        manual_connect or approved_only or pairing_proof or not re.fullmatch(r"apr_[0-9a-f]{24}", approval_id)
    )):
        raise ClientMintProofError("invalid approval_id request", code="invalid_claims")

    return ClientMintProofClaims(
        host_device_id=expected_host_device_id,
        client_jkt=jkt,
        client_jwk=clean_jwk,
        client_enc_pub=enc_pub,
        requested_role=role,
        jti=jti,
        iat=iat,
        exp=exp,
        client_label=raw_label,
        pairing_proof=pairing_proof,
        approved_only=approved_only,
        manual_connect=manual_connect,
        approval_id=approval_id,
    )


def sign_mint_assertion(
    relay_priv_key: ed25519.Ed25519PrivateKey,
    kid: str,
    issuer: str,
    *,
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
    jti: str | None = None,
    now: float | None = None,
) -> str:
    """Sign a short-lived Relay EdDSA Mint Assertion JWT carrying the Client's ES256 mint proof."""
    if requested_role not in ("client", "peer"):
        raise ProtocolError("requested_role must be 'client' or 'peer'", code="invalid_role")
    clean_jwk, _ = _validate_p256_public_jwk(client_jwk, forbid_private=True)
    if not _eq_str(compute_dpop_jkt(clean_jwk), client_jkt):
        raise ProtocolError("client_jkt does not match client_jwk", code="key_mismatch")
    if len(b64url_decode(client_enc_pub)) != 32:
        raise ProtocolError("client_enc_pub must be 32-byte X25519 public key", code="invalid_public_key")
    if not isinstance(client_mint_proof, str) or not client_mint_proof.strip() or len(client_mint_proof) > 8192:
        raise ProtocolError("client_mint_proof is required", code="invalid_client_mint_proof")
    if isinstance(ttl_s, bool) or int(ttl_s) < 1:
        raise ProtocolError("mint assertion ttl_s must be positive", code="invalid_claims")
    issued_at = int(time.time()) if now is None else int(now)
    payload = {
        "iss": issuer.rstrip("/"),
        "aud": host_device_id,
        "sub": owner_sub,
        "iat": issued_at,
        "exp": issued_at + int(ttl_s),
        "jti": jti if jti is not None else secrets.token_urlsafe(24),
        "client_device_id": client_device_id,
        "client_jkt": client_jkt,
        "client_jwk": clean_jwk,
        "client_label": client_label,
        "client_enc_pub": client_enc_pub,
        "client_mint_proof": client_mint_proof.strip(),
        "requested_role": requested_role,
    }
    headers = {"typ": MINT_ASSERTION_TYP, "alg": "EdDSA", "kid": kid}
    return jwt.encode(payload, relay_priv_key, algorithm="EdDSA", headers=headers)


def verify_mint_assertion(
    token: str,
    relay_jwks: Mapping[str, Any] | Sequence[Mapping[str, Any]],
    expected_issuer: str,
    expected_host_device_id: str,
    expected_owner_sub: str,
    *,
    now: float | None = None,
    max_skew_s: int = CLOCK_SKEW_S,
) -> dict[str, Any]:
    """Strictly verify a Relay EdDSA Mint Assertion JWT against Relay JWKS."""
    if not isinstance(token, str) or not token or len(token) > 8192:
        raise MintAssertionError("invalid mint assertion token", code="malformed_assertion")
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise MintAssertionError("unreadable mint assertion header", code="malformed_assertion") from exc

    if header.get("typ") != MINT_ASSERTION_TYP:
        raise MintAssertionError("invalid mint assertion typ", code="invalid_typ")
    if header.get("alg") != "EdDSA":
        raise MintAssertionError("mint assertion alg must be EdDSA", code="invalid_alg")
    kid = header.get("kid")
    if not isinstance(kid, str) or not kid:
        raise MintAssertionError("mint assertion missing kid", code="missing_kid")

    keys = relay_jwks.get("keys") if isinstance(relay_jwks, Mapping) else relay_jwks
    if not isinstance(keys, Sequence):
        raise MintAssertionError("invalid Relay JWKS structure", code="invalid_jwks")

    matched_pub: ed25519.Ed25519PublicKey | None = None
    for entry in keys:
        if not isinstance(entry, Mapping):
            continue
        if entry.get("kid") != kid:
            continue
        if entry.get("kty") != "OKP" or entry.get("crv") != "Ed25519":
            continue
        if entry.get("alg") not in (None, "EdDSA") or entry.get("use") not in (None, "sig"):
            continue
        x_val = entry.get("x")
        if isinstance(x_val, str):
            try:
                matched_pub = ed25519_public_key_from_b64(x_val)
            except ProtocolError:
                matched_pub = None
            break

    if matched_pub is None:
        raise MintAssertionError("unknown Relay signing key kid", code="unknown_kid")

    try:
        claims = jwt.decode(
            token,
            matched_pub,
            algorithms=["EdDSA"],
            audience=expected_host_device_id,
            issuer=expected_issuer.rstrip("/"),
            options={
                "verify_signature": True,
                "verify_aud": True,
                "verify_iss": True,
                "verify_exp": False,
                "verify_nbf": False,
                "verify_iat": False,
                "require": [
                    "iss",
                    "aud",
                    "sub",
                    "exp",
                    "iat",
                    "jti",
                    "client_device_id",
                    "client_jkt",
                    "client_jwk",
                    "client_label",
                    "client_enc_pub",
                    "client_mint_proof",
                    "requested_role",
                ],
            },
        )
    except jwt.PyJWTError as exc:
        raise MintAssertionError("mint assertion verification failed", code="invalid_assertion") from exc

    if claims.get("sub") != expected_owner_sub:
        raise MintAssertionError("mint assertion owner sub mismatch", code="sub_mismatch")

    exp = claims.get("exp")
    iat = claims.get("iat")
    if isinstance(exp, bool) or not isinstance(exp, int) or isinstance(iat, bool) or not isinstance(iat, int):
        raise MintAssertionError("invalid exp/iat types", code="invalid_claims")
    current = time.time() if now is None else float(now)
    if exp <= iat:
        raise MintAssertionError("exp must be after iat", code="invalid_claims")
    if (exp - iat) > MAX_MINT_ASSERTION_TTL_S:
        raise MintAssertionError("mint assertion lifetime exceeds maximum", code="ttl_too_long")
    if current - max_skew_s >= exp:
        raise MintAssertionError("mint assertion expired", code="expired")
    if iat > current + max_skew_s:
        raise MintAssertionError("mint assertion issued in future", code="future_iat")

    jti = claims.get("jti")
    if not isinstance(jti, str) or not (1 <= len(jti) <= 256):
        raise MintAssertionError("invalid mint assertion jti", code="invalid_claims")
    if claims.get("requested_role") not in ("client", "peer"):
        raise MintAssertionError("invalid requested_role", code="invalid_claims")
    if not isinstance(claims.get("client_device_id"), str) or not claims["client_device_id"]:
        raise MintAssertionError("invalid client_device_id", code="invalid_claims")
    if not isinstance(claims.get("client_label"), str):
        raise MintAssertionError("invalid client_label", code="invalid_claims")
    client_mint_proof = claims.get("client_mint_proof")
    if not isinstance(client_mint_proof, str) or not client_mint_proof.strip() or len(client_mint_proof) > 8192:
        raise MintAssertionError("invalid client_mint_proof", code="invalid_client_mint_proof")

    try:
        clean_jwk, _ = _validate_p256_public_jwk(claims.get("client_jwk"), forbid_private=True)
        if not _eq_str(compute_dpop_jkt(clean_jwk), str(claims.get("client_jkt") or "")):
            raise MintAssertionError("client_jkt mismatch", code="key_mismatch")
        if len(b64url_decode(str(claims.get("client_enc_pub") or ""))) != 32:
            raise MintAssertionError("invalid client_enc_pub length", code="invalid_claims")
    except ProtocolError as exc:
        raise MintAssertionError(str(exc), code=exc.code) from exc

    return claims


def sign_engine_account_proof(
    relay_priv_key: ed25519.Ed25519PrivateKey,
    kid: str,
    issuer: str,
    *,
    device_id: str,
    engine_account: str,
    ttl_s: int = 1800,
    jti: str | None = None,
    now: float | None = None,
) -> str:
    """Sign a Relay EdDSA proof binding a registered Connect device to its verified Google account claim."""
    if not _DEVICE_ID_RE.fullmatch(device_id) or not re.fullmatch(r"[0-9a-f]{64}", engine_account):
        raise ProtocolError("invalid device_id or engine_account claim", code="invalid_claims")
    if isinstance(ttl_s, bool) or not (1 <= int(ttl_s) <= MAX_ENGINE_ACCOUNT_PROOF_TTL_S):
        raise ProtocolError("engine account proof ttl_s out of range", code="invalid_claims")
    issued_at = int(time.time()) if now is None else int(now)
    payload = {
        "iss": issuer.rstrip("/"),
        "aud": PC_HOME_AUDIENCE,
        "sub": device_id,
        "engine_account": engine_account,
        "iat": issued_at,
        "exp": issued_at + int(ttl_s),
        "jti": jti if jti is not None else secrets.token_urlsafe(24),
    }
    headers = {"typ": ENGINE_ACCOUNT_PROOF_TYP, "alg": "EdDSA", "kid": kid}
    return jwt.encode(payload, relay_priv_key, algorithm="EdDSA", headers=headers)


def verify_engine_account_proof(
    token: str,
    relay_jwks: Mapping[str, Any] | Sequence[Mapping[str, Any]],
    expected_issuer: str,
    expected_device_id: str,
    expected_engine_account: str,
    *,
    now: float | None = None,
    max_skew_s: int = CLOCK_SKEW_S,
) -> dict[str, Any]:
    """Strictly verify a Relay EdDSA engine-account ownership proof against Relay JWKS."""
    if (
        not isinstance(token, str)
        or not token
        or len(token) > 8192
        or not _DEVICE_ID_RE.fullmatch(expected_device_id)
        or not re.fullmatch(r"[0-9a-f]{64}", expected_engine_account)
    ):
        raise ProtocolError("invalid engine account proof token", code="malformed_proof")
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise ProtocolError("unreadable engine account proof header", code="malformed_proof") from exc

    if header.get("typ") != ENGINE_ACCOUNT_PROOF_TYP:
        raise ProtocolError("invalid engine account proof typ", code="invalid_typ")
    if header.get("alg") != "EdDSA":
        raise ProtocolError("engine account proof alg must be EdDSA", code="invalid_alg")
    kid = header.get("kid")
    if not isinstance(kid, str) or not kid:
        raise ProtocolError("engine account proof missing kid", code="missing_kid")

    keys = relay_jwks.get("keys") if isinstance(relay_jwks, Mapping) else relay_jwks
    if not isinstance(keys, Sequence):
        raise ProtocolError("invalid Relay JWKS structure", code="invalid_jwks")

    matched_pub: ed25519.Ed25519PublicKey | None = None
    for entry in keys:
        if not isinstance(entry, Mapping) or entry.get("kid") != kid:
            continue
        if entry.get("kty") != "OKP" or entry.get("crv") != "Ed25519":
            continue
        if entry.get("alg") not in (None, "EdDSA") or entry.get("use") not in (None, "sig"):
            continue
        x_val = entry.get("x")
        if isinstance(x_val, str):
            try:
                matched_pub = ed25519_public_key_from_b64(x_val)
            except ProtocolError:
                matched_pub = None
            break

    if matched_pub is None:
        raise ProtocolError("unknown Relay signing key kid", code="unknown_kid")

    try:
        claims = jwt.decode(
            token,
            matched_pub,
            algorithms=["EdDSA"],
            audience=PC_HOME_AUDIENCE,
            issuer=expected_issuer.rstrip("/"),
            options={
                "verify_signature": True,
                "verify_aud": True,
                "verify_iss": True,
                "verify_exp": False,
                "verify_nbf": False,
                "verify_iat": False,
                "require": ["iss", "aud", "sub", "engine_account", "iat", "exp", "jti"],
            },
        )
    except jwt.PyJWTError as exc:
        raise ProtocolError("engine account proof verification failed", code="invalid_proof") from exc

    if not _eq_str(str(claims.get("sub") or ""), expected_device_id):
        raise ProtocolError("engine account proof device mismatch", code="device_mismatch")
    if not _eq_str(str(claims.get("engine_account") or ""), expected_engine_account):
        raise ProtocolError("engine account proof claim mismatch", code="account_mismatch")

    exp = claims.get("exp")
    iat = claims.get("iat")
    if isinstance(exp, bool) or not isinstance(exp, int) or isinstance(iat, bool) or not isinstance(iat, int):
        raise ProtocolError("invalid exp/iat types", code="invalid_claims")
    current = time.time() if now is None else float(now)
    if exp <= iat or (exp - iat) > MAX_ENGINE_ACCOUNT_PROOF_TTL_S:
        raise ProtocolError("invalid engine account proof lifetime", code="ttl_too_long")
    if current - max_skew_s >= exp:
        raise ProtocolError("engine account proof expired", code="expired")
    if iat > current + max_skew_s:
        raise ProtocolError("engine account proof issued in future", code="future_iat")
    jti = claims.get("jti")
    if not isinstance(jti, str) or not (1 <= len(jti) <= 256):
        raise ProtocolError("invalid engine account proof jti", code="invalid_claims")
    return claims


_PC_HOME_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_PC_HOME_OFFER_RE = re.compile(r"^[0-9a-f]{64}$")
_PC_HOME_NONCE_RE = re.compile(r"^[0-9a-f]{32}$")


def pc_home_bind_message(
    *,
    mcp_issuer: str,
    device_id: str,
    person: str,
    tenant: str,
    offer_id: str,
    issued: int,
    nonce: str,
) -> bytes:
    """Canonical domain-separated message signed by a remote MCP gateway for PC Home bind (D756)."""
    if (
        not isinstance(mcp_issuer, str)
        or not mcp_issuer.strip()
        or not _DEVICE_ID_RE.fullmatch(device_id)
        or not _PC_HOME_ID_RE.fullmatch(person)
        or not _PC_HOME_ID_RE.fullmatch(tenant)
        or not _PC_HOME_OFFER_RE.fullmatch(offer_id)
        or isinstance(issued, bool)
        or not isinstance(issued, int)
        or not _PC_HOME_NONCE_RE.fullmatch(nonce)
    ):
        raise ProtocolError("invalid pc home bind request fields", code="invalid_claims")
    payload = canonical_json(
        {
            "device_id": device_id,
            "issued": int(issued),
            "mcp_issuer": mcp_issuer.rstrip("/"),
            "nonce": nonce,
            "offer_id": offer_id,
            "person": person,
            "tenant": tenant,
        }
    )
    return f"{PC_HOME_AUDIENCE}-bind-v1|{payload}".encode("utf-8")


def sign_pc_home_bind_request(
    mcp_priv_key: ed25519.Ed25519PrivateKey,
    *,
    mcp_issuer: str,
    device_id: str,
    person: str,
    tenant: str,
    offer_id: str,
    issued: int,
    nonce: str,
) -> str:
    """Sign a PC Home automatic bind request with the remote MCP gateway's Ed25519 private key."""
    msg = pc_home_bind_message(
        mcp_issuer=mcp_issuer,
        device_id=device_id,
        person=person,
        tenant=tenant,
        offer_id=offer_id,
        issued=issued,
        nonce=nonce,
    )
    return b64url_encode(mcp_priv_key.sign(msg))


def verify_pc_home_bind_request(
    mcp_pub: ed25519.Ed25519PublicKey | bytes | str,
    signature_b64: str,
    *,
    mcp_issuer: str,
    device_id: str,
    person: str,
    tenant: str,
    offer_id: str,
    issued: int,
    nonce: str,
    now: float | None = None,
    max_past_s: int = 15,
    max_future_s: int = 5,
) -> bool:
    """Verify the remote MCP gateway's Ed25519 signature and freshness window for a PC Home bind request."""
    try:
        pub_key, _ = _resolve_ed25519_pub(mcp_pub)
        current = time.time() if now is None else float(now)
        if isinstance(issued, bool) or not isinstance(issued, int):
            return False
        if not (current - max_past_s <= issued <= current + max_future_s):
            return False
        sig = b64url_decode(signature_b64)
        if len(sig) != 64:
            return False
        msg = pc_home_bind_message(
            mcp_issuer=mcp_issuer,
            device_id=device_id,
            person=person,
            tenant=tenant,
            offer_id=offer_id,
            issued=issued,
            nonce=nonce,
        )
        pub_key.verify(sig, msg)
        return True
    except (ProtocolError, InvalidSignature, ValueError):
        return False


def sign_pc_home_bind_proof(
    relay_priv_key: ed25519.Ed25519PrivateKey,
    kid: str,
    issuer: str,
    *,
    device_id: str,
    mcp_issuer: str,
    mcp_public: str,
    person: str,
    tenant: str,
    offer_id: str,
    engine_account: str,
    ttl_s: int = 60,
    jti: str | None = None,
    now: float | None = None,
) -> str:
    """Sign a short-lived Relay EdDSA assertion authorizing a trusted MCP gateway to bind a PC Home (D756)."""
    if (
        not _DEVICE_ID_RE.fullmatch(device_id)
        or not isinstance(mcp_issuer, str)
        or not mcp_issuer.strip()
        or not _PC_HOME_ID_RE.fullmatch(person)
        or not _PC_HOME_ID_RE.fullmatch(tenant)
        or not _PC_HOME_OFFER_RE.fullmatch(offer_id)
        or not re.fullmatch(r"[0-9a-f]{64}", engine_account)
    ):
        raise ProtocolError("invalid pc home bind proof claims", code="invalid_claims")
    _resolve_ed25519_pub(mcp_public)
    if isinstance(ttl_s, bool) or not (1 <= int(ttl_s) <= MAX_PC_HOME_BIND_PROOF_TTL_S):
        raise ProtocolError("pc home bind proof ttl_s out of range", code="invalid_claims")
    issued_at = int(time.time()) if now is None else int(now)
    aud = engine_mcp_issuer(issuer.rstrip("/"), device_id) + "/mcp"
    payload = {
        "iss": issuer.rstrip("/"),
        "aud": aud,
        "sub": device_id,
        "mcp_issuer": mcp_issuer.rstrip("/"),
        "mcp_public": mcp_public,
        "person": person,
        "tenant": tenant,
        "offer_id": offer_id,
        "engine_account": engine_account,
        "iat": issued_at,
        "exp": issued_at + int(ttl_s),
        "jti": jti if jti is not None else secrets.token_urlsafe(24),
    }
    headers = {"typ": PC_HOME_BIND_PROOF_TYP, "alg": "EdDSA", "kid": kid}
    return jwt.encode(payload, relay_priv_key, algorithm="EdDSA", headers=headers)


def verify_pc_home_bind_proof(
    token: str,
    relay_jwks: Mapping[str, Any] | Sequence[Mapping[str, Any]],
    expected_issuer: str,
    expected_device_id: str,
    *,
    allowed_mcp_issuers: Sequence[str] = DEFAULT_TRUSTED_MCP_ISSUERS,
    allowed_mcp_keys: Mapping[str, str | Sequence[str]] | None = None,
    now: float | None = None,
    max_skew_s: int = CLOCK_SKEW_S,
) -> dict[str, Any]:
    """Strictly verify a Relay EdDSA PC Home bind proof against Relay JWKS, issuer allowlist, and pinned gateway keys."""
    if (
        not isinstance(token, str)
        or not token
        or len(token) > 8192
        or not _DEVICE_ID_RE.fullmatch(expected_device_id)
    ):
        raise ProtocolError("invalid pc home bind proof token", code="malformed_proof")
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise ProtocolError("unreadable pc home bind proof header", code="malformed_proof") from exc

    if header.get("typ") != PC_HOME_BIND_PROOF_TYP:
        raise ProtocolError("invalid pc home bind proof typ", code="invalid_typ")
    if header.get("alg") != "EdDSA":
        raise ProtocolError("pc home bind proof alg must be EdDSA", code="invalid_alg")
    kid = header.get("kid")
    if not isinstance(kid, str) or not kid:
        raise ProtocolError("pc home bind proof missing kid", code="missing_kid")

    keys = relay_jwks.get("keys") if isinstance(relay_jwks, Mapping) else relay_jwks
    if not isinstance(keys, Sequence):
        raise ProtocolError("invalid Relay JWKS structure", code="invalid_jwks")

    matched_pub: ed25519.Ed25519PublicKey | None = None
    for entry in keys:
        if not isinstance(entry, Mapping) or entry.get("kid") != kid:
            continue
        if entry.get("kty") != "OKP" or entry.get("crv") != "Ed25519":
            continue
        if entry.get("alg") not in (None, "EdDSA") or entry.get("use") not in (None, "sig"):
            continue
        x_val = entry.get("x")
        if isinstance(x_val, str):
            try:
                matched_pub = ed25519_public_key_from_b64(x_val)
            except ProtocolError:
                matched_pub = None
            break

    if matched_pub is None:
        raise ProtocolError("unknown Relay signing key kid", code="unknown_kid")

    clean_issuer = expected_issuer.rstrip("/")
    expected_aud = engine_mcp_issuer(clean_issuer, expected_device_id) + "/mcp"
    try:
        claims = jwt.decode(
            token,
            matched_pub,
            algorithms=["EdDSA"],
            audience=expected_aud,
            issuer=clean_issuer,
            options={
                "verify_signature": True,
                "verify_aud": True,
                "verify_iss": True,
                "verify_exp": False,
                "verify_nbf": False,
                "verify_iat": False,
                "require": [
                    "iss",
                    "aud",
                    "sub",
                    "mcp_issuer",
                    "mcp_public",
                    "person",
                    "tenant",
                    "offer_id",
                    "engine_account",
                    "iat",
                    "exp",
                    "jti",
                ],
            },
        )
    except jwt.PyJWTError as exc:
        raise ProtocolError("pc home bind proof verification failed", code="invalid_proof") from exc

    if not _eq_str(str(claims.get("sub") or ""), expected_device_id):
        raise ProtocolError("pc home bind proof device mismatch", code="device_mismatch")
    allowed = {u.rstrip("/") for u in allowed_mcp_issuers if isinstance(u, str) and u.strip()}
    mcp_issuer = claims.get("mcp_issuer")
    if not isinstance(mcp_issuer, str) or mcp_issuer.rstrip("/") not in allowed:
        raise ProtocolError("untrusted mcp_issuer in pc home bind proof", code="untrusted_mcp_issuer")
    if not isinstance(claims.get("mcp_public"), str):
        raise ProtocolError("invalid mcp_public in pc home bind proof", code="invalid_claims")
    _resolve_ed25519_pub(claims["mcp_public"])
    if allowed_mcp_keys is not None:
        norm_keys = {k.rstrip("/"): v for k, v in allowed_mcp_keys.items() if isinstance(k, str) and k.strip()}
        pinned = norm_keys.get(mcp_issuer.rstrip("/"))
        if pinned is None:
            raise ProtocolError("mcp_issuer has no pinned gateway public key", code="mcp_key_not_configured")
        pinned_list = (pinned,) if isinstance(pinned, str) else tuple(pinned)
        if not any(isinstance(p, str) and _eq_str(claims["mcp_public"], p) for p in pinned_list):
            raise ProtocolError("mcp_public does not match pinned gateway public key", code="mcp_key_mismatch")
    if (
        not isinstance(claims.get("person"), str)
        or not _PC_HOME_ID_RE.fullmatch(claims["person"])
        or not isinstance(claims.get("tenant"), str)
        or not _PC_HOME_ID_RE.fullmatch(claims["tenant"])
        or not isinstance(claims.get("offer_id"), str)
        or not _PC_HOME_OFFER_RE.fullmatch(claims["offer_id"])
        or not isinstance(claims.get("engine_account"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", claims["engine_account"])
    ):
        raise ProtocolError("invalid pc home bind proof claims", code="invalid_claims")

    exp = claims.get("exp")
    iat = claims.get("iat")
    if isinstance(exp, bool) or not isinstance(exp, int) or isinstance(iat, bool) or not isinstance(iat, int):
        raise ProtocolError("invalid exp/iat types", code="invalid_claims")
    current = time.time() if now is None else float(now)
    if exp <= iat or (exp - iat) > MAX_PC_HOME_BIND_PROOF_TTL_S:
        raise ProtocolError("invalid pc home bind proof lifetime", code="ttl_too_long")
    if current - max_skew_s >= exp:
        raise ProtocolError("pc home bind proof expired", code="expired")
    if iat > current + max_skew_s:
        raise ProtocolError("pc home bind proof issued in future", code="future_iat")
    jti = claims.get("jti")
    if not isinstance(jti, str) or not (1 <= len(jti) <= 256):
        raise ProtocolError("invalid pc home bind proof jti", code="invalid_claims")
    return claims


def _relay_signing_key(relay_jwks: Mapping[str, Any], kid: Any) -> ed25519.Ed25519PublicKey:
    entry = next(
        (
            key for key in relay_jwks.get("keys", ())
            if isinstance(key, Mapping) and key.get("kid") == kid and key.get("kty") == "OKP"
            and key.get("crv") == "Ed25519" and key.get("alg") in (None, "EdDSA") and key.get("use") in (None, "sig")
            and isinstance(key.get("x"), str)
        ),
        None,
    )
    if entry is None:
        raise ProtocolError("unknown Relay signing key kid", code="unknown_kid")
    return ed25519_public_key_from_b64(entry["x"])


# ── Guest identity proof (D780) ───────────────────────────────────────────────

GUEST_PROOF_TTL_S = 60
_GUEST_SUB_RE = re.compile(r"[!-~]{1,255}")


def guest_body_digest(sealed: bytes) -> str:
    """The proof names one sealed request, so it cannot be carried over to another."""
    return b64url_encode(hashlib.sha256(sealed).digest())


def sign_guest_proof(
    relay_priv_key: ed25519.Ed25519PrivateKey,
    kid: str,
    issuer: str,
    *,
    device_id: str,
    user_id: str,
    google_sub: str,
    email: str,
    name: str,
    body_digest: str,
    now: float | None = None,
) -> str:
    """Relay EdDSA proof: this Google account sent exactly this sealed request to this computer."""
    if not _DEVICE_ID_RE.fullmatch(device_id) or not _GUEST_SUB_RE.fullmatch(google_sub) or not user_id or not email:
        raise ProtocolError("invalid guest identity claims", code="invalid_claims")
    issued_at = int(time.time()) if now is None else int(now)
    payload = {
        "iss": issuer.rstrip("/"),
        "aud": device_id,
        "sub": user_id,
        "google_sub": google_sub,
        "email": email,
        "name": name[:200],
        "body": body_digest,
        "iat": issued_at,
        "exp": issued_at + GUEST_PROOF_TTL_S,
        "jti": secrets.token_urlsafe(24),
    }
    return jwt.encode(payload, relay_priv_key, algorithm="EdDSA", headers={"typ": GUEST_PROOF_TYP, "alg": "EdDSA", "kid": kid})


def verify_guest_proof(
    token: str,
    relay_jwks: Mapping[str, Any],
    *,
    expected_issuer: str,
    expected_device_id: str,
    body_digest: str,
    now: float | None = None,
    max_skew_s: int = CLOCK_SKEW_S,
) -> dict[str, Any]:
    """Strictly verify a guest proof. The caller spends ``jti`` once."""
    if not isinstance(token, str) or not token or len(token) > 8192:
        raise ProtocolError("invalid guest proof token", code="malformed_proof")
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise ProtocolError("unreadable guest proof header", code="malformed_proof") from exc
    if header.get("typ") != GUEST_PROOF_TYP or header.get("alg") != "EdDSA":
        raise ProtocolError("invalid guest proof header", code="invalid_typ")
    relay_key = _relay_signing_key(relay_jwks, header.get("kid"))
    try:
        claims = jwt.decode(
            token,
            relay_key,
            algorithms=["EdDSA"],
            audience=expected_device_id,
            issuer=expected_issuer.rstrip("/"),
            options={
                "verify_exp": False, "verify_nbf": False, "verify_iat": False,
                "require": ["iss", "aud", "sub", "google_sub", "email", "body", "iat", "exp", "jti"],
            },
        )
    except jwt.PyJWTError as exc:
        raise ProtocolError("guest proof verification failed", code="invalid_proof") from exc
    iat, exp, jti = claims["iat"], claims["exp"], claims["jti"]
    if type(iat) is not int or type(exp) is not int or not 0 < exp - iat <= GUEST_PROOF_TTL_S:
        raise ProtocolError("invalid guest proof lifetime", code="invalid_claims")
    current = time.time() if now is None else float(now)
    if current - max_skew_s >= exp or iat > current + max_skew_s:
        raise ProtocolError("guest proof expired", code="expired")
    if (
        any(not isinstance(claims[key], str) or not claims[key] for key in ("sub", "google_sub", "email"))
        or not _GUEST_SUB_RE.fullmatch(claims["google_sub"])
        or not isinstance(claims.get("name", ""), str)
        or not isinstance(jti, str) or not 1 <= len(jti) <= 256
        or not isinstance(claims["body"], str) or not _eq_str(claims["body"], body_digest)
    ):
        raise ProtocolError("invalid guest proof claims", code="invalid_claims")
    return claims


# ── Account role proof (D882) ─────────────────────────────────────────────────

ACCOUNT_ROLE_AUDIENCE = "nabla"
ACCOUNT_ROLES = ("admin",)
ACCOUNT_ROLE_PROOF_TTL_S = 30 * 86400
ACCOUNT_ROLE_CLOCK_SKEW_S = 86400
_ACCOUNT_ID_RE = re.compile(r"[!-~]{1,255}")


@dataclass(frozen=True)
class AccountRole:
    """What the Relay said an account is."""

    user_id: str
    role: str
    issued_at: int
    expires_at: int

    def valid_at(self, now: float) -> bool:
        return self.issued_at - ACCOUNT_ROLE_CLOCK_SKEW_S <= now < self.expires_at


def sign_account_role_proof(
    relay_priv_key: ed25519.Ed25519PrivateKey,
    kid: str,
    issuer: str,
    *,
    user_id: str,
    role: str,
    now: float | None = None,
) -> str:
    """Relay EdDSA proof: this account has this role in the service. It names the account by its id, never by its address."""
    if role not in ACCOUNT_ROLES or not isinstance(user_id, str) or not _ACCOUNT_ID_RE.fullmatch(user_id):
        raise ProtocolError("invalid account role claims", code="invalid_claims")
    issued_at = int(time.time()) if now is None else int(now)
    payload = {
        "iss": issuer.rstrip("/"),
        "aud": ACCOUNT_ROLE_AUDIENCE,
        "sub": user_id,
        "role": role,
        "iat": issued_at,
        "exp": issued_at + ACCOUNT_ROLE_PROOF_TTL_S,
    }
    headers = {"typ": ACCOUNT_ROLE_PROOF_TYP, "alg": "EdDSA", "kid": kid}
    return jwt.encode(payload, relay_priv_key, algorithm="EdDSA", headers=headers)


def read_account_role_proof(token: str, relay_jwks: Mapping[str, Any], *, expected_issuer: str) -> AccountRole:
    """Strictly check who signed an account role proof and what it says.

    A computer keeps the answer and reads it again and again, so the time is not looked at here: ask ``valid_at`` each time.
    """
    if not isinstance(token, str) or not token or len(token) > 8192:
        raise ProtocolError("invalid account role proof token", code="malformed_proof")
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise ProtocolError("unreadable account role proof header", code="malformed_proof") from exc
    if header.get("typ") != ACCOUNT_ROLE_PROOF_TYP or header.get("alg") != "EdDSA":
        raise ProtocolError("invalid account role proof header", code="invalid_typ")
    relay_key = _relay_signing_key(relay_jwks, header.get("kid"))
    try:
        claims = jwt.decode(
            token,
            relay_key,
            algorithms=["EdDSA"],
            audience=ACCOUNT_ROLE_AUDIENCE,
            issuer=expected_issuer.rstrip("/"),
            options={
                "verify_exp": False, "verify_nbf": False, "verify_iat": False,
                "require": ["iss", "aud", "sub", "role", "iat", "exp"],
            },
        )
    except jwt.PyJWTError as exc:
        raise ProtocolError("account role proof verification failed", code="invalid_proof") from exc
    user_id, role, iat, exp = claims["sub"], claims["role"], claims["iat"], claims["exp"]
    if type(iat) is not int or type(exp) is not int or not 0 < exp - iat <= ACCOUNT_ROLE_PROOF_TTL_S:
        raise ProtocolError("invalid account role proof lifetime", code="invalid_claims")
    if role not in ACCOUNT_ROLES or not isinstance(user_id, str) or not _ACCOUNT_ID_RE.fullmatch(user_id):
        raise ProtocolError("invalid account role proof claims", code="invalid_claims")
    return AccountRole(user_id, role, iat, exp)


# ── X25519 & Mint Credential E2EE Envelope ────────────────────────────────────


def generate_x25519_keypair() -> tuple[x25519.X25519PrivateKey, x25519.X25519PublicKey]:
    """Generate an ephemeral X25519 keypair."""
    priv = x25519.X25519PrivateKey.generate()
    return priv, priv.public_key()


def x25519_public_key_bytes(pub: x25519.X25519PublicKey | x25519.X25519PrivateKey) -> bytes:
    """Extract raw 32-byte X25519 public key bytes."""
    if isinstance(pub, x25519.X25519PrivateKey):
        pub = pub.public_key()
    return pub.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )


def x25519_public_key_to_b64(pub: x25519.X25519PublicKey | x25519.X25519PrivateKey) -> str:
    """Encode a 32-byte X25519 public key as unpadded base64url."""
    return b64url_encode(x25519_public_key_bytes(pub))


def x25519_public_key_from_b64(pub_b64: str) -> x25519.X25519PublicKey:
    """Decode a base64url raw 32-byte X25519 public key."""
    raw = b64url_decode(pub_b64)
    if len(raw) != 32:
        raise ProtocolError("X25519 public key must be 32 bytes", code="invalid_public_key")
    try:
        return x25519.X25519PublicKey.from_public_bytes(raw)
    except ValueError as exc:
        raise ProtocolError("invalid X25519 public key", code="invalid_public_key") from exc


def _reject_all_zero(secret: bytes) -> None:
    if len(secret) != 32 or hmac.compare_digest(secret, b"\x00" * 32):
        raise ProtocolError("degenerate all-zero X25519 shared secret", code="invalid_ecdh")


def _x25519_exchange(
    priv: x25519.X25519PrivateKey,
    pub: x25519.X25519PublicKey,
    *,
    err_cls: type[ProtocolError] = ProtocolError,
) -> bytes:
    try:
        secret = priv.exchange(pub)
    except ValueError as exc:
        raise err_cls("degenerate all-zero X25519 shared secret", code="invalid_ecdh") from exc
    if len(secret) != 32 or hmac.compare_digest(secret, b"\x00" * 32):
        raise err_cls("degenerate all-zero X25519 shared secret", code="invalid_ecdh")
    return secret


def _mint_envelope_aad(host_device_id: str, client_jkt: str, aad_jti: str) -> bytes:
    return f"{host_device_id}|{client_jkt}|{aad_jti}".encode("utf-8")


def encrypt_mint_credential(
    payload_dict: Mapping[str, Any],
    client_enc_pub_b64: str,
    *,
    host_device_id: str,
    client_jkt: str,
    aad_jti: str,
) -> dict[str, str]:
    """Encrypt a minted Engine pairing credential E2EE to the Client's ephemeral X25519 key."""
    peer_pub = x25519_public_key_from_b64(client_enc_pub_b64)
    peer_pub_raw = x25519_public_key_bytes(peer_pub)
    eph_priv, eph_pub = generate_x25519_keypair()
    eph_pub_raw = x25519_public_key_bytes(eph_pub)

    shared_secret = _x25519_exchange(eph_priv, peer_pub)

    aes_key = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=eph_pub_raw + peer_pub_raw,
        info=b"nabla-connect-mint-v1",
    ).derive(shared_secret)

    nonce = os.urandom(12)
    aad = _mint_envelope_aad(host_device_id, client_jkt, aad_jti)
    plaintext = json.dumps(dict(payload_dict), separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ciphertext = AESGCM(aes_key).encrypt(nonce, plaintext, aad)
    return {
        "host_ephemeral_pub": b64url_encode(eph_pub_raw),
        "nonce": b64url_encode(nonce),
        "ciphertext": b64url_encode(ciphertext),
        "aad_jti": aad_jti,
    }


def decrypt_mint_credential(
    envelope: Mapping[str, Any],
    client_enc_priv: x25519.X25519PrivateKey,
    *,
    host_device_id: str,
    client_jkt: str,
    aad_jti: str,
) -> dict[str, Any]:
    """Decrypt an E2EE mint credential envelope using the Client's ephemeral X25519 private key."""
    if not isinstance(envelope, Mapping):
        raise ProtocolError("mint envelope must be a mapping", code="invalid_envelope")
    if "aad_jti" in envelope and not _eq_str(str(envelope["aad_jti"]), aad_jti):
        raise ProtocolError("mint envelope aad_jti mismatch", code="aad_mismatch")

    host_eph_pub = x25519_public_key_from_b64(str(envelope.get("host_ephemeral_pub") or ""))
    host_eph_raw = x25519_public_key_bytes(host_eph_pub)
    client_pub_raw = x25519_public_key_bytes(client_enc_priv)

    nonce = b64url_decode(str(envelope.get("nonce") or ""))
    ciphertext = b64url_decode(str(envelope.get("ciphertext") or ""))
    if len(nonce) != 12 or len(ciphertext) < 16:
        raise ProtocolError("invalid mint envelope nonce or ciphertext", code="invalid_envelope")

    shared_secret = _x25519_exchange(client_enc_priv, host_eph_pub)

    aes_key = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=host_eph_raw + client_pub_raw,
        info=b"nabla-connect-mint-v1",
    ).derive(shared_secret)

    aad = _mint_envelope_aad(host_device_id, client_jkt, aad_jti)
    try:
        plaintext = AESGCM(aes_key).decrypt(nonce, ciphertext, aad)
    except InvalidTag as exc:
        raise ProtocolError("mint credential decryption failed", code="decryption_failed") from exc

    try:
        parsed = json.loads(plaintext.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError("mint credential payload is not valid JSON", code="invalid_envelope") from exc
    if not isinstance(parsed, dict):
        raise ProtocolError("mint credential payload must be a JSON object", code="invalid_envelope")
    return parsed


def _host_mint_response_message(
    *,
    host_device_id: str,
    client_jkt: str,
    aad_jti: str,
    host_ephemeral_pub: str,
    nonce: str,
    ciphertext: str,
) -> bytes:
    payload = canonical_json(
        {
            "aad_jti": aad_jti,
            "ciphertext": ciphertext,
            "client_jkt": client_jkt,
            "host_device_id": host_device_id,
            "host_ephemeral_pub": host_ephemeral_pub,
            "nonce": nonce,
        }
    )
    return b"nabla-connect-mint-res-v1|" + payload.encode("utf-8")


def sign_host_mint_response(
    host_ed25519_priv: ed25519.Ed25519PrivateKey,
    *,
    host_device_id: str,
    client_jkt: str,
    aad_jti: str,
    host_ephemeral_pub: str,
    nonce: str,
    ciphertext: str,
) -> str:
    """Sign an E2EE mint response envelope with Host's pinned Ed25519 identity key."""
    if not verify_device_id(host_device_id, ed25519_public_key_bytes(host_ed25519_priv)):
        raise ProtocolError("host_device_id does not match host_ed25519_priv", code="invalid_host_key")
    msg = _host_mint_response_message(
        host_device_id=host_device_id,
        client_jkt=client_jkt,
        aad_jti=aad_jti,
        host_ephemeral_pub=host_ephemeral_pub,
        nonce=nonce,
        ciphertext=ciphertext,
    )
    return b64url_encode(host_ed25519_priv.sign(msg))


def verify_host_mint_response(
    host_ed25519_pub: ed25519.Ed25519PublicKey | bytes | str,
    signature_b64: str,
    *,
    host_device_id: str,
    client_jkt: str,
    aad_jti: str,
    host_ephemeral_pub: str,
    nonce: str,
    ciphertext: str,
) -> bool:
    """Verify Host's Ed25519 signature over an E2EE mint response envelope."""
    try:
        pub_key, pub_raw = _resolve_ed25519_pub(host_ed25519_pub)
        if not verify_device_id(host_device_id, pub_raw):
            return False
        sig = b64url_decode(signature_b64)
        if len(sig) != 64:
            return False
        msg = _host_mint_response_message(
            host_device_id=host_device_id,
            client_jkt=client_jkt,
            aad_jti=aad_jti,
            host_ephemeral_pub=host_ephemeral_pub,
            nonce=nonce,
            ciphertext=ciphertext,
        )
        pub_key.verify(sig, msg)
        return True
    except (ProtocolError, InvalidSignature, ValueError):
        return False


# ── Tunnel E2EE Handshake, Cipher & Stream Framing ────────────────────────────


def pack_session_frame(session_uuid: bytes, payload: bytes) -> bytes:
    """Pack a Host WS binary frame: ``[16B session_uuid][opaque payload]``."""
    if not isinstance(session_uuid, (bytes, bytearray)) or len(session_uuid) != SESSION_UUID_BYTES:
        raise ProtocolError("session_uuid must be exactly 16 bytes", code="invalid_session_id")
    if not isinstance(payload, (bytes, bytearray)):
        raise ProtocolError("payload must be bytes", code="invalid_frame")
    if len(payload) > MAX_FRAME_BYTES:
        raise ProtocolError("tunnel payload exceeds MAX_FRAME_BYTES", code="frame_too_large")
    return bytes(session_uuid) + bytes(payload)


def unpack_session_frame(raw: bytes) -> tuple[bytes, bytes]:
    """Unpack a Host WS binary frame into ``(session_uuid_16b, payload)``."""
    if not isinstance(raw, (bytes, bytearray)) or len(raw) < SESSION_UUID_BYTES:
        raise ProtocolError("session frame shorter than 16 bytes", code="invalid_frame")
    payload = bytes(raw[SESSION_UUID_BYTES:])
    if len(payload) > MAX_FRAME_BYTES:
        raise ProtocolError("tunnel payload exceeds MAX_FRAME_BYTES", code="frame_too_large")
    return bytes(raw[:SESSION_UUID_BYTES]), payload


def tunnel_handshake_sign_payload(
    host_device_id: str,
    client_eph_pub: bytes,
    host_eph_pub: bytes,
    client_nonce: bytes,
    host_nonce: bytes,
) -> bytes:
    """Transcript signed by Host's Ed25519 identity key during tunnel handshake."""
    return (
        b"nabla-tunnel-v1|"
        + host_device_id.encode("utf-8")
        + client_eph_pub
        + host_eph_pub
        + client_nonce
        + host_nonce
    )


def tunnel_client_auth_sign_payload(
    host_device_id: str,
    client_eph_pub: bytes,
    host_eph_pub: bytes,
    client_nonce: bytes,
    host_nonce: bytes,
) -> bytes:
    """Transcript signed by Client's EC P-256 (ES256) key in Frame 3 (mutual auth)."""
    return (
        b"nabla-tunnel-client-v1|"
        + host_device_id.encode("utf-8")
        + client_eph_pub
        + host_eph_pub
        + client_nonce
        + host_nonce
    )


def derive_tunnel_keys(
    shared_secret: bytes,
    *,
    host_device_id: str,
    client_nonce: bytes,
    host_nonce: bytes,
) -> tuple[bytes, bytes]:
    """Derive directional AES-256-GCM session keys ``(c2h_key, h2c_key)``."""
    _reject_all_zero(shared_secret)
    if len(client_nonce) != 16 or len(host_nonce) != 16:
        raise HandshakeError("handshake nonces must be 16 bytes", code="invalid_handshake")
    material = HKDF(
        algorithm=hashes.SHA256(),
        length=64,
        salt=client_nonce + host_nonce,
        info=b"nabla-tunnel-v1|" + host_device_id.encode("utf-8"),
    ).derive(shared_secret)
    return material[:32], material[32:]


@dataclass(frozen=True)
class ClientHandshake:
    """Frame 1 (Client -> Host): ephemeral X25519 key + nonce + client_jkt."""

    client_eph_pub: bytes
    client_nonce: bytes
    client_jkt: str

    def encode(self) -> bytes:
        if len(self.client_eph_pub) != 32:
            raise HandshakeError("client_eph_pub must be 32 bytes", code="invalid_handshake")
        if len(self.client_nonce) != 16:
            raise HandshakeError("client_nonce must be 16 bytes", code="invalid_handshake")
        jkt_bytes = self.client_jkt.encode("utf-8")
        if not (1 <= len(jkt_bytes) <= 128):
            raise HandshakeError("client_jkt must be 1..128 bytes", code="invalid_handshake")
        return bytes([WIRE_HS_CLIENT]) + self.client_eph_pub + self.client_nonce + jkt_bytes

    @classmethod
    def decode(cls, frame: bytes) -> ClientHandshake:
        if not isinstance(frame, (bytes, bytearray)) or len(frame) < 50 or len(frame) > MAX_FRAME_BYTES:
            raise HandshakeError("invalid client handshake frame length", code="invalid_handshake")
        if frame[0] != WIRE_HS_CLIENT:
            raise HandshakeError("unexpected handshake frame type", code="invalid_handshake")
        eph = bytes(frame[1:33])
        nonce = bytes(frame[33:49])
        try:
            jkt = bytes(frame[49:]).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise HandshakeError("client_jkt is not valid UTF-8", code="invalid_handshake") from exc
        if not (1 <= len(jkt) <= 128):
            raise HandshakeError("invalid client_jkt length", code="invalid_handshake")
        return cls(client_eph_pub=eph, client_nonce=nonce, client_jkt=jkt)


@dataclass(frozen=True)
class HostHandshake:
    """Frame 2 (Host -> Client): ephemeral X25519 key + nonce + Ed25519 signature."""

    host_eph_pub: bytes
    host_nonce: bytes
    signature: bytes

    def encode(self) -> bytes:
        if len(self.host_eph_pub) != 32 or len(self.host_nonce) != 16 or len(self.signature) != 64:
            raise HandshakeError("invalid host handshake field sizes", code="invalid_handshake")
        return bytes([WIRE_HS_HOST]) + self.host_eph_pub + self.host_nonce + self.signature

    @classmethod
    def decode(cls, frame: bytes) -> HostHandshake:
        if not isinstance(frame, (bytes, bytearray)) or len(frame) != 113:
            raise HandshakeError("host handshake frame must be 113 bytes", code="invalid_handshake")
        if frame[0] != WIRE_HS_HOST:
            raise HandshakeError("unexpected host handshake frame type", code="invalid_handshake")
        return cls(
            host_eph_pub=bytes(frame[1:33]),
            host_nonce=bytes(frame[33:49]),
            signature=bytes(frame[49:113]),
        )


@dataclass(frozen=True)
class ClientAuthHandshake:
    """Frame 3 (Client -> Host): Client EC P-256 signature over full handshake transcript."""

    signature: bytes

    def encode(self) -> bytes:
        if not isinstance(self.signature, (bytes, bytearray)) or not (1 <= len(self.signature) <= 128):
            raise HandshakeError("invalid client auth signature length", code="invalid_handshake")
        return bytes([WIRE_HS_CLIENT_AUTH]) + bytes(self.signature)

    @classmethod
    def decode(cls, frame: bytes) -> ClientAuthHandshake:
        if not isinstance(frame, (bytes, bytearray)) or len(frame) < 2 or len(frame) > 129:
            raise HandshakeError("invalid client auth handshake frame length", code="invalid_handshake")
        if frame[0] != WIRE_HS_CLIENT_AUTH:
            raise HandshakeError("unexpected client auth handshake frame type", code="invalid_handshake")
        return cls(signature=bytes(frame[1:]))


class TunnelCipher:
    """Directional AES-256-GCM tunnel cipher with strict monotonic sequence counters."""

    def __init__(
        self,
        *,
        send_key: bytes,
        recv_key: bytes,
        max_frame_bytes: int = MAX_FRAME_BYTES,
        max_frames: int = TUNNEL_REKEY_MAX_FRAMES,
        max_age_s: float = TUNNEL_REKEY_MAX_SECONDS,
    ) -> None:
        if len(send_key) != 32 or len(recv_key) != 32:
            raise TunnelCipherError("AES-256-GCM keys must be 32 bytes", code="invalid_key")
        self._send_aes = AESGCM(send_key)
        self._recv_aes = AESGCM(recv_key)
        self._send_seq = 0
        self._expected_recv_seq = 0
        self._max_frame_bytes = int(max_frame_bytes)
        self._max_frames = int(max_frames)
        self._max_age_s = float(max_age_s)
        self._created_at = time.monotonic()

    @property
    def send_seq(self) -> int:
        return self._send_seq

    @property
    def recv_seq(self) -> int:
        return self._expected_recv_seq

    def needs_rekey(self) -> bool:
        return self._send_seq >= self._max_frames or (time.monotonic() - self._created_at) >= self._max_age_s

    def encrypt(self, plaintext: bytes) -> bytes:
        if self.needs_rekey() or self._send_seq >= (1 << 64):
            raise TunnelCipherError("tunnel cipher requires rekey", code="rekey_required")
        if len(plaintext) + _ENCRYPTED_OVERHEAD_BYTES > self._max_frame_bytes:
            raise TunnelCipherError("plaintext exceeds MAX_FRAME_BYTES", code="frame_too_large")
        seq_bytes = struct.pack(">Q", self._send_seq)
        nonce = b"\x00\x00\x00\x00" + seq_bytes
        header = bytes([WIRE_ENCRYPTED]) + seq_bytes
        ciphertext = self._send_aes.encrypt(nonce, plaintext, header)
        self._send_seq += 1
        return header + ciphertext

    def decrypt(self, frame: bytes) -> bytes:
        if not isinstance(frame, (bytes, bytearray)):
            raise TunnelCipherError("frame must be bytes", code="invalid_frame")
        if len(frame) > self._max_frame_bytes:
            raise TunnelCipherError("encrypted frame exceeds MAX_FRAME_BYTES", code="frame_too_large")
        if len(frame) < _ENCRYPTED_OVERHEAD_BYTES:
            raise TunnelCipherError("encrypted frame truncated", code="invalid_frame")
        if frame[0] != WIRE_ENCRYPTED:
            raise TunnelCipherError("unexpected encrypted frame type", code="invalid_frame")
        seq_bytes = bytes(frame[1:9])
        seq = struct.unpack(">Q", seq_bytes)[0]
        if seq != self._expected_recv_seq:
            raise TunnelCipherError(
                f"out-of-order or replayed sequence number: got {seq}, expected {self._expected_recv_seq}",
                code="seq_mismatch",
            )
        nonce = b"\x00\x00\x00\x00" + seq_bytes
        header = bytes(frame[:9])
        try:
            plaintext = self._recv_aes.decrypt(nonce, bytes(frame[9:]), header)
        except InvalidTag as exc:
            raise TunnelCipherError("AEAD authentication failed", code="invalid_tag") from exc
        self._expected_recv_seq += 1
        return plaintext


def client_start_handshake(client_jkt: str) -> tuple[x25519.X25519PrivateKey, ClientHandshake]:
    """Begin Client side of the 2-message E2EE tunnel handshake."""
    eph_priv, eph_pub = generate_x25519_keypair()
    hs = ClientHandshake(
        client_eph_pub=x25519_public_key_bytes(eph_pub),
        client_nonce=os.urandom(16),
        client_jkt=client_jkt,
    )
    return eph_priv, hs


def host_complete_handshake(
    client_hs_frame: bytes,
    *,
    host_device_id: str,
    host_identity_priv: ed25519.Ed25519PrivateKey,
) -> tuple[HostHandshake, TunnelCipher, ClientHandshake]:
    """Process Client handshake frame on Host, sign Host response, and derive TunnelCipher."""
    if not verify_device_id(host_device_id, ed25519_public_key_bytes(host_identity_priv)):
        raise HandshakeError("host_device_id does not match host_identity_priv", code="invalid_host_key")
    client_hs = ClientHandshake.decode(client_hs_frame)
    try:
        client_pub = x25519.X25519PublicKey.from_public_bytes(client_hs.client_eph_pub)
    except ValueError as exc:
        raise HandshakeError("invalid client ephemeral X25519 key", code="invalid_handshake") from exc

    host_eph_priv, host_eph_pub = generate_x25519_keypair()
    host_eph_raw = x25519_public_key_bytes(host_eph_pub)
    host_nonce = os.urandom(16)

    sig_payload = tunnel_handshake_sign_payload(
        host_device_id,
        client_hs.client_eph_pub,
        host_eph_raw,
        client_hs.client_nonce,
        host_nonce,
    )
    signature = host_identity_priv.sign(sig_payload)
    shared_secret = _x25519_exchange(host_eph_priv, client_pub, err_cls=HandshakeError)
    c2h_key, h2c_key = derive_tunnel_keys(
        shared_secret,
        host_device_id=host_device_id,
        client_nonce=client_hs.client_nonce,
        host_nonce=host_nonce,
    )
    host_hs = HostHandshake(host_eph_pub=host_eph_raw, host_nonce=host_nonce, signature=signature)
    cipher = TunnelCipher(send_key=h2c_key, recv_key=c2h_key)
    return host_hs, cipher, client_hs


def client_finish_handshake(
    host_hs_frame: bytes,
    *,
    client_eph_priv: x25519.X25519PrivateKey,
    client_hs: ClientHandshake,
    host_device_id: str,
    host_public_key_ed25519: ed25519.Ed25519PublicKey | bytes | str,
) -> TunnelCipher:
    """Verify Host handshake Ed25519 signature against pinned Host key and derive TunnelCipher."""
    host_hs = HostHandshake.decode(host_hs_frame)
    host_pub, host_pub_raw = _resolve_ed25519_pub(host_public_key_ed25519)
    if not verify_device_id(host_device_id, host_pub_raw):
        raise HandshakeError("pinned host_public_key_ed25519 does not match host_device_id", code="host_key_mismatch")

    sig_payload = tunnel_handshake_sign_payload(
        host_device_id,
        client_hs.client_eph_pub,
        host_hs.host_eph_pub,
        client_hs.client_nonce,
        host_hs.host_nonce,
    )
    try:
        host_pub.verify(host_hs.signature, sig_payload)
    except InvalidSignature as exc:
        raise HandshakeError("Host handshake Ed25519 signature verification failed", code="invalid_signature") from exc

    try:
        peer_eph_pub = x25519.X25519PublicKey.from_public_bytes(host_hs.host_eph_pub)
    except ValueError as exc:
        raise HandshakeError("invalid host ephemeral X25519 key", code="invalid_handshake") from exc

    shared_secret = _x25519_exchange(client_eph_priv, peer_eph_pub, err_cls=HandshakeError)
    c2h_key, h2c_key = derive_tunnel_keys(
        shared_secret,
        host_device_id=host_device_id,
        client_nonce=client_hs.client_nonce,
        host_nonce=host_hs.host_nonce,
    )
    return TunnelCipher(send_key=c2h_key, recv_key=h2c_key)


def client_complete_handshake_auth(
    client_dpop_priv: ec.EllipticCurvePrivateKey,
    *,
    host_device_id: str,
    client_hs: ClientHandshake,
    host_hs: HostHandshake | bytes,
) -> ClientAuthHandshake:
    """Produce Frame 3 (Client -> Host) signing the full tunnel handshake transcript with Client's EC P-256 key."""
    if not isinstance(client_dpop_priv.curve, ec.SECP256R1):
        raise HandshakeError("client key must be EC P-256", code="invalid_dpop_key")
    resolved_host_hs = HostHandshake.decode(host_hs) if isinstance(host_hs, (bytes, bytearray)) else host_hs
    payload = tunnel_client_auth_sign_payload(
        host_device_id,
        client_hs.client_eph_pub,
        resolved_host_hs.host_eph_pub,
        client_hs.client_nonce,
        resolved_host_hs.host_nonce,
    )
    signature = client_dpop_priv.sign(payload, ec.ECDSA(hashes.SHA256()))
    return ClientAuthHandshake(signature=signature)


def host_verify_client_auth(
    client_auth_frame: bytes,
    *,
    client_jwk: Mapping[str, Any],
    host_device_id: str,
    client_hs: ClientHandshake,
    host_hs: HostHandshake,
) -> None:
    """Verify Frame 3 Client EC P-256 signature against locally pinned ``approved_clients.client_jwk``."""
    auth_hs = ClientAuthHandshake.decode(client_auth_frame)
    try:
        clean_jwk, pub_key = _validate_p256_public_jwk(client_jwk, forbid_private=True)
    except ProtocolError as exc:
        raise HandshakeError("invalid pinned client JWK", code="invalid_client_key") from exc
    if not _eq_str(compute_dpop_jkt(clean_jwk), client_hs.client_jkt):
        raise HandshakeError("pinned client JWK thumbprint mismatch", code="client_jkt_mismatch")
    payload = tunnel_client_auth_sign_payload(
        host_device_id,
        client_hs.client_eph_pub,
        host_hs.host_eph_pub,
        client_hs.client_nonce,
        host_hs.host_nonce,
    )
    try:
        pub_key.verify(auth_hs.signature, payload, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature as exc:
        raise HandshakeError("Client handshake ECDSA signature verification failed", code="invalid_client_signature") from exc


def encode_inner_frame(stream_id: int, opcode: int, payload: bytes = b"") -> bytes:
    """Encode decrypted inner stream frame: ``[4B uint32_be stream_id][1B opcode][payload]``."""
    if not (0 <= stream_id <= 0xFFFFFFFF):
        raise ProtocolError("stream_id out of uint32 range", code="invalid_frame")
    if opcode not in VALID_INNER_OPCODES:
        raise ProtocolError(f"unknown inner opcode 0x{opcode:02x}", code="invalid_opcode")
    if not isinstance(payload, (bytes, bytearray)):
        raise ProtocolError("inner frame payload must be bytes", code="invalid_frame")
    max_inner = MAX_FRAME_BYTES - _ENCRYPTED_OVERHEAD_BYTES
    if _INNER_HEADER_BYTES + len(payload) > max_inner:
        raise ProtocolError("inner frame exceeds encrypted frame budget", code="frame_too_large")
    return struct.pack(">IB", stream_id, opcode) + bytes(payload)


def decode_inner_frame(data: bytes) -> tuple[int, int, bytes]:
    """Decode decrypted inner stream frame into ``(stream_id, opcode, payload)``."""
    if not isinstance(data, (bytes, bytearray)) or len(data) < _INNER_HEADER_BYTES:
        raise ProtocolError("inner frame truncated", code="invalid_frame")
    stream_id, opcode = struct.unpack(">IB", data[:5])
    if opcode not in VALID_INNER_OPCODES:
        raise ProtocolError(f"unknown inner opcode 0x{opcode:02x}", code="invalid_opcode")
    return stream_id, opcode, bytes(data[5:])


def encode_json_frame(stream_id: int, opcode: int, body: Mapping[str, Any]) -> bytes:
    """Encode a JSON-carrying inner stream frame."""
    raw = json.dumps(dict(body), separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return encode_inner_frame(stream_id, opcode, raw)


def decode_json_payload(payload: bytes) -> dict[str, Any]:
    """Decode a UTF-8 JSON object from an inner stream frame payload."""
    try:
        parsed = json.loads(payload.decode("utf-8"))
    except (ValueError, RecursionError) as exc:  # Also a number or a nesting that Python refuses to read.
        raise ProtocolError("inner JSON payload invalid", code="invalid_frame") from exc
    if not isinstance(parsed, dict):
        raise ProtocolError("inner JSON payload must be an object", code="invalid_frame")
    return parsed


def ws_message_frames(stream_id: int, opcode: int, data: bytes) -> Iterator[bytes]:
    """The frames of one WebSocket message. Use it only for a peer that said `parts`: an older one ends the session at an opcode it
    does not know."""
    start = 0
    if len(data) > MAX_WS_FRAME_BYTES:
        while len(data) - start > STREAM_CHUNK_BYTES:
            yield encode_inner_frame(stream_id, OP_WS_PART, data[start : start + STREAM_CHUNK_BYTES])
            start += STREAM_CHUNK_BYTES
    yield encode_inner_frame(stream_id, opcode, data[start:])


def encode_ws_close_payload(code: int, reason: str = "") -> bytes:
    """Encode ``OP_WS_CLOSE`` payload: ``[2B uint16_be code][utf8 reason]``."""
    if not (0 <= code <= 0xFFFF):
        raise ProtocolError("WebSocket close code out of uint16 range", code="invalid_frame")
    return struct.pack(">H", code) + reason.encode("utf-8")


def decode_ws_close_payload(payload: bytes) -> tuple[int, str]:
    """Decode ``OP_WS_CLOSE`` payload into ``(code, reason)``."""
    if len(payload) < 2:
        return 1000, ""
    code = struct.unpack(">H", payload[:2])[0]
    reason = payload[2:].decode("utf-8", errors="replace")
    return code, reason


# ── SSRF Guard, Header Sanitizer & Offline Pairing Codec ──────────────────────


def is_allowed_direct_ip(ip_str: str) -> bool:
    """Return True ONLY for explicit literal IPs in RFC1918, Tailscale CGNAT, or IPv6 ULA.

    Strictly rejects public IPs, loopback (`127.0.0.0/8`, `::1`), cloud metadata /
    link-local (`169.254.0.0/16`, `fe80::/10`, `fd00:ec2::/32`), multicast,
    unspecified, zone IDs, and DNS hostnames.
    """
    if not isinstance(ip_str, str):
        return False
    cleaned = ip_str.strip()
    if not cleaned or "%" in cleaned:
        return False
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    try:
        addr = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if addr.is_loopback or addr.is_link_local or addr.is_multicast or addr.is_unspecified:
        return False
    if isinstance(addr, ipaddress.IPv4Address):
        return any(addr in net for net in _ALLOWED_DIRECT_V4_NETS)
    if any(addr in net for net in _BLOCKED_DIRECT_V6_NETS):
        return False
    return any(addr in net for net in _ALLOWED_DIRECT_V6_NETS)


def is_loopback_direct_ip(ip_str: str) -> bool:
    """Return True ONLY for explicit literal loopback endpoints ``127.0.0.1`` or ``::1``."""
    if not isinstance(ip_str, str):
        return False
    cleaned = ip_str.strip()
    if not cleaned or "%" in cleaned:
        return False
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    try:
        addr = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return False
        return addr == ipaddress.IPv6Address("::1")
    return addr == ipaddress.IPv4Address("127.0.0.1")


def is_allowed_direct_https_hostname(host: str) -> bool:
    """Return True for valid multi-label DNS hostnames eligible for authenticated ``https://`` Direct endpoints.

    Allows Tailscale MagicDNS (``*.ts.net``), private LAN/mDNS (``*.local``, ``*.home.arpa``, etc.),
    and valid TLS FQDNs while blocking ``localhost``, cloud metadata hostnames, wildcard IP reflectors
    (``nip.io`` / ``sslip.io`` / ``xip.io`` / ``localtest.me``), single-label hosts, and numeric IP encodings.
    """
    if not isinstance(host, str):
        return False
    cleaned = host.strip().lower()
    if not cleaned or len(cleaned) > 253 or cleaned.endswith(".") or cleaned.startswith("."):
        return False
    if any(ord(ch) <= 0x20 or ord(ch) >= 0x7F for ch in cleaned):
        return False
    if cleaned in _BLOCKED_DIRECT_HOST_EXACT:
        return False
    if any(cleaned.endswith(suffix) for suffix in _BLOCKED_DIRECT_HOST_SUFFIXES):
        return False
    labels = cleaned.split(".")
    if len(labels) < 2:
        return False
    for label in labels:
        if not _DIRECT_DNS_LABEL_RE.fullmatch(label):
            return False
    tld = labels[-1]
    # Reject numeric/hex/octal obfuscated IPv4 literals (e.g. 0177.0.0.1, 0x7f.0.0.1)
    if tld.isdigit() or tld.startswith("0x"):
        return False
    if all(lbl.isdigit() or lbl.startswith("0x") for lbl in labels):
        return False
    return True


def validate_direct_endpoint_url(url: str, allow_loopback: bool = True) -> tuple[bool, str]:
    """Validate and normalize a transport-authenticated Direct endpoint origin URL.

    Accepts ONLY endpoints that ``LocalDeviceProxy`` can cryptographically authenticate:
      - ``https://<host>[:port]`` where ``<host>`` is an allowed private IP literal
        (RFC1918, Tailscale CGNAT, IPv6 ULA excluding AWS IMDS ``fd00:ec2::/32``),
        explicit loopback literal ``127.0.0.1``/``::1`` (only when ``allow_loopback=True``),
        OR a valid multi-label DNS hostname (e.g. ``*.ts.net``, ``*.local``).
      - ``http://127.0.0.1:<port>`` or ``http://[::1]:<port>`` (only when ``allow_loopback=True``,
        explicit port required; authenticated via OS ``loopback_peer.owned_by_me`` + Ed25519
        ``directProof``).

    Strictly rejects unauthenticated non-loopback cleartext ``http://`` endpoints
    (consistently returning ``direct_tls_required``), public/cloud-metadata/link-local literal IPs,
    userinfo, queries, fragments, non-root paths, and invalid schemes/ports.

    Returns ``(True, normalized_origin)`` or ``(False, error_reason)``.
    """
    if not isinstance(url, str) or not url.strip() or len(url) > 256:
        return False, "invalid_url"
    raw = url.strip()
    if any(ord(ch) <= 0x20 or ord(ch) >= 0x7F or ch == "\\" for ch in raw):
        return False, "invalid_url"
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        return False, "malformed_url"

    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        return False, "invalid_scheme"
    if parts.username is not None or parts.password is not None:
        return False, "credentials_not_allowed"
    if parts.query or parts.fragment:
        return False, "query_or_fragment_not_allowed"
    if parts.path not in ("", "/"):
        return False, "path_not_allowed"
    host = parts.hostname
    if not host or "%" in host:
        return False, "missing_host"
    if port is not None and not (1 <= port <= 65535):
        return False, "invalid_port"

    parsed_ip: ipaddress.IPv4Address | ipaddress.IPv6Address | None = None
    try:
        parsed_ip = ipaddress.ip_address(host)
    except ValueError:
        parsed_ip = None

    if scheme == "http":
        if parsed_ip is not None and is_loopback_direct_ip(host):
            if not allow_loopback:
                return False, "loopback_not_allowed"
            if port is None:
                return False, "port_required"
            formatted_host = f"[{parsed_ip.compressed}]" if isinstance(parsed_ip, ipaddress.IPv6Address) else parsed_ip.compressed
            return True, f"http://{formatted_host}:{port}"
        return False, "direct_tls_required"

    # scheme == "https"
    if parsed_ip is not None:
        if is_loopback_direct_ip(host):
            if not allow_loopback:
                return False, "loopback_not_allowed"
        elif not is_allowed_direct_ip(host):
            return False, "ip_not_allowed"
        formatted_host = f"[{parsed_ip.compressed}]" if isinstance(parsed_ip, ipaddress.IPv6Address) else parsed_ip.compressed
        port_suffix = f":{port}" if port is not None and port != 443 else ""
        return True, f"https://{formatted_host}{port_suffix}"

    if not is_allowed_direct_https_hostname(host):
        return False, "host_not_allowed"
    norm_host = host.lower()
    port_suffix = f":{port}" if port is not None and port != 443 else ""
    return True, f"https://{norm_host}{port_suffix}"


def sanitize_tunneled_headers(
    headers: Sequence[tuple[str, str]],
    *,
    fallback_host: str,
    allow_ws_upgrade: bool = False,
) -> list[tuple[str, str]]:
    """Strip forbidden proxy/auth/hop-by-hop headers before forwarding to Host Engine.

    Preserves ``Host`` only when it strictly matches ``127.0.0.1:<valid_port>``
    (for end-to-end DPoP ``htu`` verification); otherwise rewrites to ``fallback_host``.
    ``ENGINE_PROTOCOL_HEADER`` passes once, and only as a plain number.
    """
    connection_nominated: set[str] = set()
    for name, value in headers:
        if isinstance(name, str) and name.strip().lower() == "connection" and isinstance(value, str):
            for token in value.split(","):
                tok = token.strip().lower()
                if tok:
                    connection_nominated.add(tok)

    sanitized: list[tuple[str, str]] = []
    preserved_host: str | None = None
    names_protocol = False

    for raw_name, raw_value in headers:
        if not isinstance(raw_name, str) or not isinstance(raw_value, str):
            continue
        if "\r" in raw_name or "\n" in raw_name or "\x00" in raw_name:
            continue
        if "\r" in raw_value or "\n" in raw_value or "\x00" in raw_value:
            continue
        name = raw_name.strip()
        if not name or not _HEADER_NAME_RE.fullmatch(name):
            continue
        lower = name.lower()

        if lower == "host":
            if preserved_host is None:
                candidate = raw_value.strip()
                match = _LOOPBACK_HOST_RE.fullmatch(candidate)
                if match and 1 <= int(match.group(1)) <= 65535:
                    preserved_host = candidate
            continue

        if lower == ENGINE_PROTOCOL_HEADER and lower not in connection_nominated:
            version = raw_value.strip()
            if not names_protocol and _ENGINE_PROTOCOL_RE.fullmatch(version):
                names_protocol = True
                sanitized.append((name, version))
            continue

        if lower in _FORBIDDEN_EXACT_HEADERS:
            continue
        if any(lower.startswith(prefix) for prefix in _FORBIDDEN_PREFIX_HEADERS):
            continue
        if lower in _HOP_BY_HOP_HEADERS:
            if not (allow_ws_upgrade and lower in _WS_UPGRADE_HEADERS):
                continue
        if lower in connection_nominated:
            if not (allow_ws_upgrade and lower in _WS_UPGRADE_HEADERS):
                continue

        sanitized.append((name, raw_value))

    final_host = preserved_host if preserved_host is not None else fallback_host
    sanitized.insert(0, ("Host", final_host))
    return sanitized


def encode_offline_pairing_code(payload: Mapping[str, Any]) -> str:
    """Encode an offline LAN/Tailscale pairing payload as ``nabla-pair://v1/<base64url>``."""
    cleaned = _validate_offline_pairing_payload(payload)
    raw = json.dumps(cleaned, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return OFFLINE_PAIRING_PREFIX + b64url_encode(raw)


def decode_offline_pairing_code(code: str) -> dict[str, Any]:
    """Decode and strictly validate an offline ``nabla-pair://v1/...`` pairing code."""
    if not isinstance(code, str):
        raise ProtocolError("pairing code must be a string", code="invalid_pairing_code")
    stripped = code.strip()
    if len(stripped) > 8192 or not stripped.startswith(OFFLINE_PAIRING_PREFIX):
        raise ProtocolError("invalid offline pairing code prefix", code="invalid_pairing_code")
    raw = b64url_decode(stripped[len(OFFLINE_PAIRING_PREFIX) :])
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError("offline pairing payload is not valid JSON", code="invalid_pairing_code") from exc
    if not isinstance(parsed, dict):
        raise ProtocolError("offline pairing payload must be a JSON object", code="invalid_pairing_code")
    return _validate_offline_pairing_payload(parsed)


def _validate_offline_pairing_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    endpoints = payload.get("endpoints")
    if not isinstance(endpoints, list) or not endpoints or len(endpoints) > 16:
        raise ProtocolError("offline pairing payload requires 1..16 endpoints", code="invalid_pairing_code")
    normalized_endpoints: list[str] = []
    for ep in endpoints:
        ok, norm_or_err = validate_direct_endpoint_url(ep if isinstance(ep, str) else "")
        if not ok:
            raise ProtocolError(f"invalid direct endpoint: {norm_or_err}", code="invalid_direct_endpoint")
        if norm_or_err not in normalized_endpoints:
            normalized_endpoints.append(norm_or_err)

    environment_id = payload.get("environment_id")
    credential = payload.get("credential")
    label = payload.get("label", "")
    expires_at = payload.get("expires_at")
    if not isinstance(environment_id, str) or not environment_id.strip():
        raise ProtocolError("offline pairing missing environment_id", code="invalid_pairing_code")
    if not isinstance(credential, str) or not credential.strip():
        raise ProtocolError("offline pairing missing credential", code="invalid_pairing_code")
    if not isinstance(label, str) or len(label) > 120:
        raise ProtocolError("offline pairing invalid label", code="invalid_pairing_code")
    if expires_at is None or isinstance(expires_at, bool) or not isinstance(expires_at, (int, float, str)):
        raise ProtocolError("offline pairing missing expires_at", code="invalid_pairing_code")

    result: dict[str, Any] = {
        "endpoints": normalized_endpoints,
        "environment_id": environment_id.strip(),
        "credential": credential.strip(),
        "label": label,
        "expires_at": expires_at,
    }
    if "protocol_version" in payload:
        pv = payload["protocol_version"]
        if pv != PROTOCOL_VERSION:
            raise ProtocolError("unsupported offline pairing protocol_version", code="invalid_pairing_code")
        result["protocol_version"] = PROTOCOL_VERSION
    if payload.get("engine_signing_public_key") is not None:
        raw_sig_pub = payload["engine_signing_public_key"]
        if not isinstance(raw_sig_pub, str) or not raw_sig_pub.strip():
            raise ProtocolError("offline pairing invalid engine_signing_public_key", code="invalid_pairing_code")
        _resolve_ed25519_pub(raw_sig_pub.strip())
        result["engine_signing_public_key"] = raw_sig_pub.strip()
    return result


__all__ = [
    # Constants
    "PROTOCOL_VERSION",
    "MAX_DEVICES_PER_OWNER",
    "MAX_CONCURRENT_TUNNEL_SESSIONS_PER_HOST",
    "MAX_CONCURRENT_STREAMS_PER_SESSION",
    "MAX_FRAME_BYTES",
    "STREAM_CHUNK_BYTES",
    "MAX_HTTP_BODY_BYTES",
    "MAX_TUNNEL_BUFFER_BYTES",
    "MAX_WS_FRAME_BYTES",
    "MAX_WS_MESSAGE_BYTES",
    "MAX_SESSION_BUFFERED_BYTES",
    "MINT_RATE_LIMIT_PER_MIN",
    "AUTH_START_RATE_LIMIT_PER_MIN",
    "AUTH_POLL_RATE_LIMIT_PER_MIN",
    "AUTH_REFRESH_RATE_LIMIT_PER_MIN",
    "HOST_WS_RATE_LIMIT_PER_MIN",
    "CLIENT_WS_RATE_LIMIT_PER_MIN",
    "MAX_UNAUTH_HOST_WS",
    "MAX_GLOBAL_UNAUTH_WS",
    "MAX_GLOBAL_ACTIVE_WS",
    "TUNNEL_IDLE_TIMEOUT_S",
    "MINT_TIMEOUT_S",
    "PENDING_APPROVAL_TTL_S",
    "CREDENTIAL_TTL_S",
    "JTI_REPLAY_TTL_S",
    "CLOCK_SKEW_S",
    "MAX_MINT_ASSERTION_TTL_S",
    "MAX_CLIENT_MINT_PROOF_TTL_S",
    "TUNNEL_REKEY_MAX_FRAMES",
    "TUNNEL_REKEY_MAX_SECONDS",
    "MINT_ASSERTION_TYP",
    "CLIENT_MINT_PROOF_TYP",
    "ENGINE_ACCOUNT_PROOF_TYP",
    "ACCOUNT_ROLE_PROOF_TYP",
    "PC_HOME_BIND_PROOF_TYP",
    "PC_HOME_BIND_PREFIX",
    "MAX_PC_HOME_BIND_PROOF_TTL_S",
    "DEFAULT_TRUSTED_MCP_ISSUERS",
    "DEFAULT_TRUSTED_MCP_KEYS",
    "DPOP_TYP",
    "RELAY_ACCOUNT_JWT_TYP",
    "ALLOWED_TUNNEL_HTTP_METHODS",
    "WIRE_HS_CLIENT",
    "WIRE_HS_HOST",
    "WIRE_HS_CLIENT_AUTH",
    "WIRE_ENCRYPTED",
    "SESSION_UUID_BYTES",
    "OP_HTTP_REQ_HEAD",
    "OP_HTTP_REQ_BODY",
    "OP_HTTP_REQ_END",
    "OP_HTTP_RES_HEAD",
    "OP_HTTP_RES_BODY",
    "OP_HTTP_RES_END",
    "OP_WS_OPEN",
    "OP_WS_OPEN_OK",
    "OP_WS_OPEN_ERR",
    "OP_WS_TEXT",
    "OP_WS_BINARY",
    "OP_WS_CLOSE",
    "OP_WS_PART",
    "OP_STREAM_RST",
    "OP_PING",
    "OP_PONG",
    "VALID_INNER_OPCODES",
    "CROCKFORD_BASE32_ALPHABET",
    "OFFLINE_PAIRING_PREFIX",
    # Exceptions
    "ProtocolError",
    "DpopVerificationError",
    "MintAssertionError",
    "ClientMintProofError",
    "HandshakeError",
    "TunnelCipherError",
    # Base64url & JSON
    "b64url_encode",
    "b64url_decode",
    "canonical_json",
    # Ed25519 Identity
    "generate_ed25519_keypair",
    "ed25519_public_key_bytes",
    "ed25519_public_key_to_b64",
    "ed25519_public_key_from_b64",
    "ed25519_private_key_to_pem",
    "ed25519_private_key_from_pem",
    "ed25519_keypair_to_json_dict",
    "ed25519_keypair_from_json_dict",
    "ed25519_public_jwk",
    "derive_device_id",
    "verify_device_id",
    "build_device_registration_payload",
    "sign_device_registration",
    "verify_device_registration",
    "verify_device_registration_record",
    "direct_probe_sign_payload",
    "sign_direct_probe_proof",
    "verify_direct_probe_proof",
    "sign_host_hello",
    "verify_host_hello",
    # EC P-256 DPoP
    "generate_dpop_keypair",
    "dpop_public_jwk",
    "dpop_public_key_from_jwk",
    "dpop_keypair_to_json_dict",
    "dpop_keypair_from_json_dict",
    "compute_dpop_jkt",
    "normalize_dpop_htu",
    "DpopProofClaims",
    "create_dpop_proof",
    "verify_dpop_proof",
    # Verification code
    "compute_verification_code",
    # Client Mint Proof & Relay Mint Assertion
    "ClientMintProofClaims",
    "sign_client_mint_proof",
    "verify_client_mint_proof",
    "sign_mint_assertion",
    "verify_mint_assertion",
    "sign_engine_account_proof",
    "verify_engine_account_proof",
    "pc_home_bind_message",
    "sign_pc_home_bind_request",
    "verify_pc_home_bind_request",
    "sign_pc_home_bind_proof",
    "verify_pc_home_bind_proof",
    "COMPUTER_CALL_PREFIX",
    "MAX_COMPUTER_CALL_BYTES",
    "sign_computer_call",
    "verify_computer_call",
    "guest_body_digest",
    "sign_guest_proof",
    "verify_guest_proof",
    "AccountRole",
    "sign_account_role_proof",
    "read_account_role_proof",
    # X25519 & Mint E2EE envelope + Host Mint Response signature
    "generate_x25519_keypair",
    "x25519_public_key_bytes",
    "x25519_public_key_to_b64",
    "x25519_public_key_from_b64",
    "encrypt_mint_credential",
    "decrypt_mint_credential",
    "sign_host_mint_response",
    "verify_host_mint_response",
    # Tunnel handshake, cipher & stream framing
    "pack_session_frame",
    "unpack_session_frame",
    "tunnel_handshake_sign_payload",
    "tunnel_client_auth_sign_payload",
    "derive_tunnel_keys",
    "ClientHandshake",
    "HostHandshake",
    "ClientAuthHandshake",
    "TunnelCipher",
    "client_start_handshake",
    "host_complete_handshake",
    "client_finish_handshake",
    "client_complete_handshake_auth",
    "host_verify_client_auth",
    "encode_inner_frame",
    "decode_inner_frame",
    "encode_json_frame",
    "decode_json_payload",
    "encode_ws_close_payload",
    "ws_message_frames",
    "decode_ws_close_payload",
    # SSRF, headers, offline pairing
    "is_allowed_direct_ip",
    "is_loopback_direct_ip",
    "is_allowed_direct_https_hostname",
    "validate_direct_endpoint_url",
    "sanitize_tunneled_headers",
    "encode_offline_pairing_code",
    "decode_offline_pairing_code",
]
