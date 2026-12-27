"""Single-origin / single-port `/api/runtime/*` HTTP + WebSocket reverse proxy (D685 Milestone 2).

Proxies authenticated Nabla browser session traffic to the local loopback chat-engine runtime
over Nabla's single HTTP/WS port, enforcing:
  - Browser session authentication (`nabla_auth.kind == "session"`) only
  - Local loopback caller boundary (rejecting duplicate Host/Origin and cross-site fetches), or a
    verified remote tailnet owner session (D180 allowlist or D510 tailnet listener)
  - Strict loopback-only upstream origin resolution, pre-connect DNS loopback pinning, and
    fail-closed OS socket ownership check (`loopback_peer.owned_by_me`) before transmitting bytes
  - Strict path sanitization (no `.`/`..`, double-encoding, backslashes, `?`/`#`/`;`, control
    chars, or `//`) with post-`httpx.URL` RFC 3986 normalization re-verification against the full
    engine remote-refused path list
  - Authoritative `X-Nabla-Runtime-Base-Url` (fail-closed if unresolved) and `X-Nabla-Runtime-Remote: 1`
    (for remote callers) after stripping all forwarding, `cf-*`, `x-nabla-*`, and `nabla-engine-*` headers
  - No client credential reaches the engine: `Authorization`, `DPoP` and every cookie the engine could
    not have set through this proxy (Nabla's own and any `__Host-` cookie) are stripped
  - Cookie, `Location`, CORS, and HTML CSP isolation + request/WS payload size caps + guaranteed cleanup
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import posixpath
import re
import socket
import ssl
import threading
from typing import Any, Awaitable, Callable, Iterable, Optional
from urllib.parse import unquote, urlsplit

import httpcore
import httpx
from fastapi import Request, WebSocket
from fastapi.responses import JSONResponse, Response, StreamingResponse

from backend import api_auth, chat_engine, chat_engine_remote, http_guard, ingress, loopback_peer

_log = logging.getLogger("nabla.runtime_proxy")

PROXY_TARGET_ENV = "NABLA_RUNTIME_PROXY_TARGET"
RUNTIME_BASE_PATH = chat_engine.RUNTIME_BASE_PATH

HTTP_CONNECT_TIMEOUT = 5.0
HTTP_READ_TIMEOUT = 60.0
HTTP_WRITE_TIMEOUT = 30.0
HTTP_POOL_TIMEOUT = 5.0
WS_CONNECT_TIMEOUT = 10.0

MAX_PROXY_BODY_BYTES = 32 * 1024 * 1024
MAX_WS_MESSAGE_BYTES = 32 * 1024 * 1024

_HOP_BY_HOP = frozenset({
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
})

_UPSTREAM_STRIP_EXTRA = frozenset({
    "host",
    "origin",
    "cookie",
    "content-length",
    # The engine signs the browser in with its own session cookie; a client's bearer token or
    # DPoP proof (Nabla's API token, a paired device's key) is never the engine's to read.
    "authorization",
    "dpop",
})
_UPSTREAM_STRIP_PREFIXES = ("x-nabla-", "nabla-engine-", "cf-")

RUNTIME_BASE_URL_HEADER = "x-nabla-runtime-base-url"
RUNTIME_REMOTE_HEADER = "x-nabla-runtime-remote"
ORCHESTRATION_PROTOCOL_HEADER = "x-nabla-engine-orchestration-protocol"
_ORCHESTRATION_PROTOCOL_RE = re.compile(r"^[0-9]{1,8}$")

# Mirrors engine `packages/shared/src/nablaRemoteAccess.ts` REFUSED_PATHS + REFUSED_PATH_PREFIX.
_REFUSED_INTERNAL_PREFIXES = (
    "/api/nabla",
    "/api/connect",
    "/api/nabla-engine-connect",
    "/oauth",
    "/mcp",
    "/api/guest",
    "/api/hooks",
    "/api/auth/pairing-token",
    "/api/auth/connect-devices",
    "/connect-agent",
    "/approve-agent",
)
_REFUSED_RAW_PREFIXES = ("/.well-known/oauth-",)

_WS_HANDSHAKE_HEADERS = frozenset({
    "sec-websocket-key",
    "sec-websocket-version",
    "sec-websocket-extensions",
    "sec-websocket-protocol",
    "sec-websocket-accept",
})

# Preserve `content-encoding` because `proxy_http` streams raw upstream wire bytes (`aiter_raw`),
# so negotiated encodings (`br`, `zstd`, `gzip`, `deflate`) stay aligned with the payload end-to-end.
_DOWNSTREAM_STRIP_EXTRA = frozenset({
    "content-length",
    "set-cookie",
})

_HTML_BASELINE_CSP = "frame-ancestors 'self'; object-src 'none'; base-uri 'self'"

_NABLA_COOKIE_EXACT = frozenset({"nabla_session"})
_NABLA_COOKIE_PREFIXES = ("nabla_session_", "nabla_oauth_", "nabla_auth_", "nabla_handoff_")
_RAW_FORBIDDEN_ESCAPES = re.compile(r"(?i)%(?:0[0-9a-f]|1[0-9a-f]|7f|25|2f|5c|3f|23|3b)")
_RAW_DOT_SEGMENT = re.compile(r"(?i)(?:^|/)(?:\.|%2e){1,2}(?:/|$)")
_FORBIDDEN_PATH_CHARS = frozenset("\\?#;")
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_NO_BODY_STATUSES = frozenset({204, 304})


class RuntimeProxyError(Exception):
    """Structured error returned to the browser without leaking upstream secrets."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message

    def to_response(self) -> JSONResponse:
        return JSONResponse(
            status_code=self.status,
            content={"error": {"code": self.code, "message": self.message}, "detail": self.message},
        )


def _error_response(status: int, code: str, message: str) -> JSONResponse:
    return RuntimeProxyError(status, code, message).to_response()


def _raw_headers(scope: dict[str, Any]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for raw_name, raw_value in scope.get("headers") or []:
        out.append((raw_name.decode("latin-1").lower(), raw_value.decode("latin-1")))
    return out


def _first_headers(scope: dict[str, Any]) -> dict[str, str]:
    headers: dict[str, str] = {}
    for name, value in _raw_headers(scope):
        headers.setdefault(name, value)
    return headers


def _header_count(scope: dict[str, Any], header_name: bytes) -> int:
    target = header_name.lower()
    return sum(1 for name, _ in (scope.get("headers") or []) if name.lower() == target)


def _has_duplicate_host_or_origin(scope: dict[str, Any]) -> bool:
    return _header_count(scope, b"host") > 1 or _header_count(scope, b"origin") > 1


def _is_loopback_peer(scope: dict[str, Any]) -> bool:
    peer = ingress.peer(scope)
    if not peer:
        return False
    try:
        return ipaddress.ip_address(peer).is_loopback
    except ValueError:
        return False


def is_remote_caller(scope: dict[str, Any]) -> bool:
    """Return True when the caller is not a direct local loopback request."""
    return not (not ingress.is_lan(scope) and not ingress.forwarded_trace(scope) and _is_loopback_peer(scope))


def _allowed_remote_origin(origin: str, *, include_public: bool = False) -> bool:
    if origin in http_guard.ALLOWED_ORIGINS:
        return True
    if include_public:
        public = ingress.public_origin()
        if public and origin == public:
            return True
    return False


def _remote_browser_shape_ok(scope: dict[str, Any], headers: dict[str, str], *, include_public: bool = False) -> bool:
    if _has_duplicate_host_or_origin(scope):
        return False
    origin = headers.get("origin")
    fetch_site = (headers.get("sec-fetch-site") or "").strip().lower()
    if fetch_site and fetch_site != "same-origin":
        return False
    if origin is not None:
        if not _allowed_remote_origin(origin, include_public=include_public):
            return False
    kind = scope.get("type")
    method = str(scope.get("method") or "GET").upper()
    if kind == "websocket" or method in _WRITE_METHODS:
        return origin is not None and _allowed_remote_origin(origin, include_public=include_public)
    # Remote GET/HEAD/OPTIONS must prove browser origin or same-origin fetch metadata.
    return (origin is not None) or (fetch_site == "same-origin")


def authorize_caller(scope: dict[str, Any], auth: Any) -> Optional[str]:
    """Return None if caller is permitted to use `/api/runtime/*`, otherwise a refusal reason string."""
    if not isinstance(auth, dict) or auth.get("kind") != "session":
        return "session_required"
    if _has_duplicate_host_or_origin(scope):
        return "duplicate_headers"
    lan = ingress.is_lan(scope)
    headers = _first_headers(scope)
    # 1. Local loopback direct browser session (always allowed when authenticated as a session).
    if not lan and not ingress.forwarded_trace(scope) and _is_loopback_peer(scope):
        fetch_site = (headers.get("sec-fetch-site") or "").strip().lower()
        if fetch_site == "cross-site":
            return "cross_site"
        return None
    # 2. Remote owner sessions, on the one runtime path Nabla's native Chat uses (D685 M3).
    # 2a. Remote Google owner session via tailnet listener (D510).
    if api_auth.remote_owner_session(auth):
        if not ingress.via_tailnet_listener(scope):
            return "remote_listener_required"
        if not _remote_browser_shape_ok(scope, headers, include_public=True):
            return "browser_shape"
        return None
    # 2b. Remote tailnet owner session (D180 + chat_engine_remote allowlist).
    if lan:
        return "lan_refused"
    if chat_engine_remote.startup_problem() is not None:
        return "open_tailnet_trust"
    login = api_auth.tailnet_login(scope)
    if not login or auth.get("tailnet") != login:
        return "not_tailnet_session"
    if login not in chat_engine_remote.remote_logins():
        return "login_not_allowed"
    if not _remote_browser_shape_ok(scope, headers, include_public=False):
        return "browser_shape"
    return None


def ws_origin_allowed(websocket: WebSocket) -> bool:
    """Validate browser WebSocket Origin against `http_guard.ALLOWED_ORIGINS` (or single-origin public origin)."""
    if _has_duplicate_host_or_origin(websocket.scope):
        return False
    origin = websocket.headers.get("origin")
    if origin is None:
        return True
    if origin in http_guard.ALLOWED_ORIGINS:
        return True
    public = ingress.public_origin()
    return bool(public and origin == public)


def resolve_upstream_origin() -> str:
    """Resolve the strictly loopback upstream origin for the runtime proxy.

    Precedence:
      1. Explicit `NABLA_RUNTIME_PROXY_TARGET` (validated strictly loopback; invalid fails closed).
      2. Active managed supervisor origin (`chat_engine._managed()`).
      3. Configured engine server origin (`chat_engine.origins()[1]`).
    """
    raw_override = (os.environ.get(PROXY_TARGET_ENV) or "").strip()
    if raw_override:
        validated = chat_engine._loopback_origin(raw_override)
        if validated is None:
            raise RuntimeProxyError(502, "invalid_upstream", "Runtime proxy target must be a loopback http(s) origin")
        return validated
    managed = chat_engine._managed()
    if managed is not None:
        if managed.get("state") != "running":
            raise RuntimeProxyError(502, "upstream_unavailable", "The chat engine runtime is not running")
        validated = chat_engine._loopback_origin(managed.get("origin"))
        if validated is None:
            raise RuntimeProxyError(502, "invalid_upstream", "The managed chat engine origin is invalid")
        return validated
    _web, server, _problems = chat_engine.origins()
    validated = chat_engine._loopback_origin(server)
    if validated is None:
        raise RuntimeProxyError(502, "upstream_unavailable", "The chat engine server origin is not configured")
    return validated


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


def _iterative_unquote(value: str, max_passes: int = 4) -> list[str]:
    forms = [value]
    current = value
    for _ in range(max_passes):
        nxt = unquote(current)
        if nxt == current:
            break
        forms.append(nxt)
        current = nxt
    return forms


def _is_refused_path(path: str) -> bool:
    low = path.lower()
    if any(low.startswith(prefix) for prefix in _REFUSED_RAW_PREFIXES):
        return True
    return any(low == prefix or low.startswith(prefix + "/") for prefix in _REFUSED_INTERNAL_PREFIXES)


def _check_relative_candidate(candidate: str, *, check_raw_escapes: bool = False) -> None:
    if _has_control_chars(candidate) or any(ch in _FORBIDDEN_PATH_CHARS for ch in candidate):
        raise RuntimeProxyError(400, "invalid_path", "Invalid characters in runtime proxy path")
    if check_raw_escapes:
        if _RAW_FORBIDDEN_ESCAPES.search(candidate):
            raise RuntimeProxyError(400, "invalid_path", "Forbidden escape sequence in runtime proxy path")
        if _RAW_DOT_SEGMENT.search(candidate):
            raise RuntimeProxyError(400, "invalid_path", "Dot path segments are not allowed")
    if candidate.startswith("/") or "//" in candidate:
        raise RuntimeProxyError(400, "invalid_path", "Path traversal or double-slash is not allowed")
    if any(seg in (".", "..") for seg in candidate.split("/")):
        raise RuntimeProxyError(400, "invalid_path", "Dot path segments are not allowed")


def _extract_raw_suffix(raw_scope_path: Optional[bytes]) -> Optional[str]:
    if not raw_scope_path:
        return None
    try:
        raw_text = raw_scope_path.decode("latin-1")
    except Exception:
        return None
    if raw_text == RUNTIME_BASE_PATH:
        return ""
    if raw_text.startswith(RUNTIME_BASE_PATH + "/"):
        return raw_text[len(RUNTIME_BASE_PATH) + 1:]
    return raw_text


def sanitize_proxy_path(path: str, raw_scope_path: Optional[bytes] = None, query: str = "") -> str:
    """Validate and normalize a proxy subpath to an upstream path starting with `/`.

    Rejects `.`/`..` segments, double-encoding, backslashes, `?`/`#`/`;`, NUL/control
    characters, `//`, and engine remote-refused paths across raw and iteratively decoded forms.
    """
    if not isinstance(path, str):
        raise RuntimeProxyError(400, "invalid_path", "Invalid runtime proxy path")
    if _has_control_chars(path) or _has_control_chars(query):
        raise RuntimeProxyError(400, "invalid_path", "Control characters are not allowed in runtime proxy path")
    raw_suffix = _extract_raw_suffix(raw_scope_path)
    if raw_suffix is not None:
        _check_relative_candidate(raw_suffix, check_raw_escapes=True)
        for form in _iterative_unquote(raw_suffix):
            _check_relative_candidate(form)
            if _is_refused_path("/" + form if form else "/"):
                raise RuntimeProxyError(403, "path_refused", "This internal engine route is not accessible via the runtime proxy")
    _check_relative_candidate(path, check_raw_escapes=True)
    for form in _iterative_unquote(path):
        _check_relative_candidate(form)
    normalized = "/" + path if path else "/"
    for form in _iterative_unquote(normalized):
        if _is_refused_path(form):
            raise RuntimeProxyError(403, "path_refused", "This internal engine route is not accessible via the runtime proxy")
    return normalized


def verify_upstream_url(target_url: str, expected_path: str) -> httpx.URL:
    """Parse with `httpx.URL` and verify wire-level normalized path matches `expected_path` and is allowed."""
    try:
        parsed = httpx.URL(target_url)
    except (httpx.InvalidURL, ValueError) as exc:
        raise RuntimeProxyError(400, "invalid_path", "Invalid upstream runtime URL") from exc
    wire_path = parsed.path
    raw_path_text = parsed.raw_path.decode("latin-1").split("?", 1)[0]
    if wire_path != expected_path:
        raise RuntimeProxyError(400, "invalid_path", "Upstream URL normalization mismatch")
    for candidate in (wire_path, raw_path_text, *_iterative_unquote(raw_path_text)):
        if (
            not candidate.startswith("/")
            or _has_control_chars(candidate)
            or any(ch in _FORBIDDEN_PATH_CHARS for ch in candidate)
            or "//" in candidate
            or any(seg in (".", "..") for seg in candidate.split("/"))
        ):
            raise RuntimeProxyError(400, "invalid_path", "Unsafe normalized upstream path")
        if _is_refused_path(candidate):
            raise RuntimeProxyError(403, "path_refused", "This internal engine route is not accessible via the runtime proxy")
    return parsed


def _store_cookie_names(app: Any) -> set[str]:
    names: set[str] = set()
    try:
        store = app.state.api_auth
    except AttributeError:
        return names
    for attr in ("cookie_name", "flow_cookie_name", "handoff_cookie_name"):
        try:
            val = getattr(store, attr)
        except AttributeError:
            val = None
        if isinstance(val, str) and val:
            names.add(val.lower())
    return names


def _is_nabla_cookie(name: str, extra_strip: Iterable[str] = ()) -> bool:
    low = name.strip().lower()
    if not low:
        return True
    if low in _NABLA_COOKIE_EXACT or low in extra_strip:
        return True
    return any(low.startswith(prefix) for prefix in _NABLA_COOKIE_PREFIXES)


def strip_nabla_cookies(cookie_headers: Iterable[str], extra_strip: Iterable[str] = ()) -> Optional[str]:
    """Keep only the cookies the engine could have set through this proxy: Nabla's session, auth and
    oauth cookies and every `__Host-` cookie (Nabla's MCP consent cookies; `rewrite_set_cookie` never lets
    the engine set one) are stripped."""
    extra = {name.lower() for name in extra_strip if name}
    kept: list[str] = []
    for header in cookie_headers:
        if not header:
            continue
        for part in header.split(";"):
            item = part.strip()
            if not item or "=" not in item:
                continue
            cname, _sep, _cval = item.partition("=")
            if _is_nabla_cookie(cname, extra) or cname.strip().lower().startswith("__host-"):
                continue
            kept.append(item)
    return "; ".join(kept) if kept else None


def _normalize_cookie_path(raw_path: str, base_path: str) -> str:
    p = raw_path.strip()
    if not p or p == "/" or "\\" in p or _has_control_chars(p):
        return base_path
    if not p.startswith("/"):
        return base_path
    if any(seg in (".", "..") for seg in p.split("/")) or any(seg in (".", "..") for seg in unquote(p).split("/")):
        return base_path
    candidate = p if (p == base_path or p.startswith(base_path + "/")) else base_path + p
    norm = posixpath.normpath(candidate)
    if norm == base_path or norm.startswith(base_path + "/"):
        return norm
    return base_path


def rewrite_set_cookie(
    header_value: str,
    base_path: str = RUNTIME_BASE_PATH,
    *,
    extra_strip_cookies: Iterable[str] = (),
    force_secure: bool = False,
) -> Optional[str]:
    """Scope an upstream `Set-Cookie` header to `Path=/api/runtime` with strict isolation.

    Returns `None` to drop cookies that attempt to shadow Nabla auth cookies, use `__Host-`
    (incompatible with non-root `Path=/api/runtime`), or violate `__Secure-` constraints.
    Strips `Domain=`, collapses duplicate `Path=` attributes, and enforces `Secure` on TLS.
    """
    raw = header_value.strip()
    if not raw:
        return None
    parts = [p.strip() for p in raw.split(";")]
    first = parts[0]
    if "=" not in first:
        return None
    cname, _eq, _cval = first.partition("=")
    cname_clean = cname.strip()
    extra = {name.lower() for name in extra_strip_cookies if name}
    if not cname_clean or _is_nabla_cookie(cname_clean, extra):
        return None
    low_name = cname_clean.lower()
    if low_name.startswith("__host-"):
        return None

    out = [first]
    resolved_path: Optional[str] = None
    has_secure = False
    for attr in parts[1:]:
        if not attr:
            continue
        k, sep, v = attr.partition("=")
        k_low = k.strip().lower()
        if k_low == "domain":
            # Enforce host-only cookies so upstream cannot widen scope across sibling subdomains.
            continue
        if k_low == "path" and sep:
            # Collapse multiple Path attributes to one safe path strictly within base_path.
            candidate = _normalize_cookie_path(v, base_path)
            resolved_path = base_path if (resolved_path is not None and resolved_path != candidate) else candidate
            continue
        if k_low == "secure" and not sep:
            has_secure = True
            out.append(attr)
            continue
        out.append(attr)

    if low_name.startswith("__secure-") and not (has_secure or force_secure):
        return None
    out.append(f"Path={resolved_path or base_path}")
    if force_secure and not has_secure:
        out.append("Secure")
    return "; ".join(out)


def _effective_port(scheme: str, port: Optional[int]) -> int:
    if port is not None:
        return port
    return 443 if scheme == "https" else 80


def _safe_runtime_redirect(path_part: str, query: str, fragment: str, base_path: str) -> Optional[str]:
    if not path_part or _has_control_chars(path_part) or "\\" in path_part:
        return None
    if not path_part.startswith("/"):
        return None
    if any(seg in (".", "..") for seg in path_part.split("/")) or any(seg in (".", "..") for seg in unquote(path_part).split("/")):
        return None
    trailing_slash = path_part.endswith("/") and path_part != "/"
    if path_part == base_path or path_part.startswith(base_path + "/"):
        norm = posixpath.normpath(path_part)
    else:
        norm = posixpath.normpath(base_path + path_part)
    if not (norm == base_path or norm.startswith(base_path + "/")):
        return None
    if trailing_slash and not norm.endswith("/"):
        norm += "/"
    out = norm
    if query:
        out += "?" + query
    if fragment:
        out += "#" + fragment
    return out


def rewrite_location(location: str, upstream_origin: str, base_path: str = RUNTIME_BASE_PATH) -> Optional[str]:
    """Rewrite root-relative or upstream-origin `Location` headers under `/api/runtime`.

    Returns `None` to drop dangerous schemes (`javascript:`, `data:`, etc.), protocol-relative
    URLs (`//...`), or dot-segment traversals that could escape `/api/runtime`.
    """
    loc = location.strip()
    if not loc or _has_control_chars(loc) or "\\" in loc:
        return None
    if loc.startswith("//"):
        return None
    if loc.startswith("/"):
        try:
            parsed_rel = urlsplit(loc)
        except ValueError:
            return None
        return _safe_runtime_redirect(parsed_rel.path or "/", parsed_rel.query, parsed_rel.fragment, base_path)
    try:
        parsed = urlsplit(loc)
        up = urlsplit(upstream_origin)
        parsed_port = parsed.port
        up_port = up.port
    except ValueError:
        return None
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.hostname:
        return None
    if (
        scheme == up.scheme.lower()
        and parsed.hostname.lower() == (up.hostname or "").lower()
        and _effective_port(scheme, parsed_port) == _effective_port(up.scheme.lower(), up_port)
    ):
        return _safe_runtime_redirect(parsed.path or "/", parsed.query, parsed.fragment, base_path)
    return loc


def _connection_tokens(raw_headers: Iterable[tuple[str, str]]) -> set[str]:
    tokens: set[str] = set()
    for name, value in raw_headers:
        if name == "connection":
            for tok in value.split(","):
                t = tok.strip().lower()
                if t:
                    tokens.add(t)
    return tokens


def _is_forwarded_header(name: str) -> bool:
    return (
        name in http_guard.FORWARD_HEADERS
        or name.startswith(http_guard.FORWARD_PREFIXES)
        or name.startswith("cf-")
    )


def _valid_public_host(raw: str, *, scheme: str = "http") -> Optional[str]:
    candidate = raw.strip()
    if not candidate or "," in candidate or any(ch in candidate for ch in " \t\r\n/?#@\\"):
        return None
    if candidate.startswith("["):
        end_bracket = candidate.find("]")
        if end_bracket <= 1:
            return None
        rest = candidate[end_bracket + 1:]
        if rest:
            if not rest.startswith(":"):
                return None
            raw_port = rest[1:]
            if not raw_port or not raw_port.isdigit() or raw_port.startswith("0"):
                return None
    elif ":" in candidate:
        if candidate.count(":") > 1:
            return None
        _host_part, raw_port = candidate.rsplit(":", 1)
        if not raw_port or not raw_port.isdigit() or raw_port.startswith("0"):
            return None
    try:
        parsed = urlsplit(f"{scheme}://{candidate}")
        port = parsed.port
    except ValueError:
        return None
    if parsed.username or parsed.password or not parsed.hostname or parsed.path or parsed.query or parsed.fragment:
        return None
    if port is not None and not (1 <= port <= 65535):
        return None
    host = parsed.hostname.lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    default_port = 443 if scheme == "https" else 80
    if port is not None and port != default_port:
        return f"{host}:{port}"
    return host


def _canonical_origin(raw: str) -> Optional[str]:
    text = raw.strip()
    if not text or any(ch in text for ch in " \t\r\n\\"):
        return None
    try:
        parsed = urlsplit(text)
    except ValueError:
        return None
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        return None
    if parsed.username or parsed.password or parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        return None
    host = _valid_public_host(parsed.netloc, scheme=scheme)
    if not host:
        return None
    return f"{scheme}://{host}"


def _is_verified_public_origin(scheme: str, netloc: str) -> bool:
    """Verify a remote public authority against exact canonicalized allowed origins (scheme + host + port)."""
    origin = _canonical_origin(f"{scheme}://{netloc}")
    if not origin:
        return False
    allowed: set[str] = set()
    for raw in http_guard.ALLOWED_ORIGINS:
        canon = _canonical_origin(raw)
        if canon:
            allowed.add(canon)
    public = ingress.public_origin()
    if public:
        canon_pub = _canonical_origin(public)
        if canon_pub:
            allowed.add(canon_pub)
    return origin in allowed


def resolve_public_base_url(scope: dict[str, Any], base_path: str = RUNTIME_BASE_PATH) -> Optional[str]:
    """Compute the authoritative public base URL (e.g. `https://host:8443/api/runtime`) for DPoP htu."""
    if _has_duplicate_host_or_origin(scope):
        return None
    headers = _first_headers(scope)
    if ingress.via_tailnet_listener(scope):
        public = ingress.public_origin()
        canon_pub = _canonical_origin(public) if public else None
        return f"{canon_pub}{base_path}" if canon_pub else None
    if ingress.forwarded_trace(scope):
        if _header_count(scope, b"x-forwarded-host") > 1 or _header_count(scope, b"x-forwarded-proto") > 1:
            return None
        raw_fwd_host = headers.get("x-forwarded-host") or ""
        raw_fwd_proto = headers.get("x-forwarded-proto") or ""
        if "," in raw_fwd_host or "," in raw_fwd_proto:
            return None
        fwd_proto = (raw_fwd_proto.strip().lower() or "https")
        if fwd_proto not in ("http", "https"):
            return None
        fwd_host = _valid_public_host(raw_fwd_host, scheme=fwd_proto)
        if not fwd_host:
            return None
        if not _is_verified_public_origin(fwd_proto, fwd_host):
            return None
        expected_origin = f"{fwd_proto}://{fwd_host}"
        origin = headers.get("origin")
        if origin is not None and _canonical_origin(origin) != expected_origin:
            return None
        return f"{expected_origin}{base_path}"

    # Direct local loopback: when the browser reaches the backend via a dev proxy (e.g. Vite
    # `changeOrigin: true`), Host is rewritten to the backend port while Origin preserves the
    # verified loopback browser origin used to sign DPoP htu.
    origin = headers.get("origin")
    if origin is not None and origin in http_guard.ALLOWED_ORIGINS:
        canon_origin = _canonical_origin(origin)
        if canon_origin is not None and (urlsplit(canon_origin).hostname or "").lower() in _LOOPBACK_HOSTS:
            return f"{canon_origin}{base_path}"

    raw_scheme = str(scope.get("scheme") or "http").lower()
    scheme = "https" if raw_scheme in ("https", "wss") else "http"
    host = _valid_public_host(headers.get("host") or "", scheme=scheme)
    if host and http_guard.host_name(host) not in http_guard.allowed_hosts():
        return None
    if not host:
        server = scope.get("server")
        if isinstance(server, (list, tuple)) and len(server) >= 2 and server[0]:
            s_host = str(server[0])
            s_port = int(server[1])
            raw_srv = f"[{s_host}]:{s_port}" if ":" in s_host and not s_host.startswith("[") else f"{s_host}:{s_port}"
            host = _valid_public_host(raw_srv, scheme=scheme)
    if not host or http_guard.host_name(host) not in http_guard.allowed_hosts():
        return None
    return f"{scheme}://{host}{base_path}"


def build_upstream_headers(
    scope: dict[str, Any],
    upstream_origin: str,
    *,
    extra_strip_cookies: Iterable[str] = (),
    websocket: bool = False,
    public_base_url: Optional[str] = None,
    is_remote: Optional[bool] = None,
) -> list[tuple[str, str]]:
    """Sanitize incoming headers for the upstream loopback runtime request."""
    raw = _raw_headers(scope)
    drop = _HOP_BY_HOP | _UPSTREAM_STRIP_EXTRA | _connection_tokens(raw)
    if websocket:
        drop = drop | _WS_HANDSHAKE_HEADERS
    parsed_up = urlsplit(upstream_origin)
    upstream_netloc = parsed_up.netloc
    cookies: list[str] = []
    saw_origin = False
    saw_accept_encoding = False
    saw_orchestration_protocol = False
    out: list[tuple[str, str]] = []
    for name, value in raw:
        if name == "cookie":
            cookies.append(value)
            continue
        if name == "origin":
            saw_origin = True
            continue
        if name in drop or _is_forwarded_header(name):
            continue
        if name == ORCHESTRATION_PROTOCOL_HEADER:
            trimmed = value.strip()
            if not saw_orchestration_protocol and _ORCHESTRATION_PROTOCOL_RE.fullmatch(trimmed):
                saw_orchestration_protocol = True
                out.append((name, trimmed))
            continue
        if name.startswith(_UPSTREAM_STRIP_PREFIXES):
            continue
        if name == "accept-encoding":
            if value.strip():
                saw_accept_encoding = True
                out.append((name, value))
            continue
        out.append((name, value))
    if not websocket:
        out.append(("host", upstream_netloc))
        if saw_origin:
            out.append(("origin", upstream_origin))
        if not saw_accept_encoding:
            # Prevent httpx from injecting a default `Accept-Encoding: gzip, deflate` when the caller
            # did not negotiate compression, since responses are streamed raw with `Content-Encoding` intact.
            out.append(("accept-encoding", "identity"))
    resolved_public = public_base_url if public_base_url is not None else resolve_public_base_url(scope)
    if not resolved_public:
        raise RuntimeProxyError(400, "invalid_authority", "Could not determine a verified public authority for runtime proxy")
    out.append((RUNTIME_BASE_URL_HEADER, resolved_public))
    remote_flag = is_remote_caller(scope) if is_remote is None else is_remote
    if remote_flag:
        out.append((RUNTIME_REMOTE_HEADER, "1"))
    filtered_cookie = strip_nabla_cookies(cookies, extra_strip=extra_strip_cookies)
    if filtered_cookie:
        out.append(("cookie", filtered_cookie))
    return out


def build_downstream_headers(
    upstream_headers: httpx.Headers,
    upstream_origin: str,
    base_path: str = RUNTIME_BASE_PATH,
    *,
    extra_strip_cookies: Iterable[str] = (),
    force_secure: bool = False,
) -> tuple[list[tuple[str, str]], list[str]]:
    """Sanitize upstream HTTP response headers and return `(headers, rewritten_set_cookies)`."""
    raw_pairs = [(k.lower(), v) for k, v in upstream_headers.multi_items()]
    conn_tokens = _connection_tokens(raw_pairs)
    if "content-encoding" in conn_tokens and any(name == "content-encoding" and value.strip() for name, value in raw_pairs):
        # Refuse upstream responses that mark `Content-Encoding` as hop-by-hop via `Connection` (RFC 9110 §7.6.1):
        # stripping `Content-Encoding` while streaming raw compressed bytes would return corrupt unlabeled payloads.
        raise RuntimeProxyError(502, "upstream_invalid_response", "The chat engine returned an invalid encoded response")
    drop = _HOP_BY_HOP | _DOWNSTREAM_STRIP_EXTRA | conn_tokens
    out: list[tuple[str, str]] = []
    content_type = ""
    has_exact_baseline_csp = False
    for name, value in raw_pairs:
        if name in drop or name.startswith("access-control-"):
            continue
        if name == "location":
            rewritten = rewrite_location(value, upstream_origin, base_path)
            if rewritten is not None:
                out.append(("location", rewritten))
        else:
            if name == "content-type" and not content_type:
                content_type = value.split(";", 1)[0].strip().lower()
            if name == "content-security-policy" and value.strip() == _HTML_BASELINE_CSP:
                has_exact_baseline_csp = True
            out.append((name, value))
    if content_type in ("text/html", "application/xhtml+xml") and not has_exact_baseline_csp:
        # Emit Nabla's baseline CSP as an independent header so browsers enforce the
        # intersection of all CSP headers: upstream may tighten restrictions, never weaken them.
        out.append(("content-security-policy", _HTML_BASELINE_CSP))
    cookies: list[str] = []
    for raw_cookie in upstream_headers.get_list("set-cookie"):
        rewritten_cookie = rewrite_set_cookie(
            raw_cookie,
            base_path,
            extra_strip_cookies=extra_strip_cookies,
            force_secure=force_secure,
        )
        if rewritten_cookie is not None:
            cookies.append(rewritten_cookie)
    return out, cookies


def _is_socket_loopback_peer(sock: Optional[socket.socket]) -> bool:
    if sock is None:
        return False
    try:
        peer = sock.getpeername()
        addr = peer[0].split("%", 1)[0] if isinstance(peer, tuple) and peer else ""
        return bool(addr and ipaddress.ip_address(addr).is_loopback)
    except (OSError, ValueError):
        return False


def verify_peer_socket(sock: Optional[socket.socket]) -> bool:
    """Fail-closed loopback IP + OS peer ownership verification via `loopback_peer.owned_by_me`."""
    if not _is_socket_loopback_peer(sock):
        return False
    try:
        return bool(loopback_peer.owned_by_me(sock))
    except Exception:
        return False


def _resolve_loopback_addresses(host: str, port: int) -> list[tuple[int, int, int, Any, str]]:
    """Resolve `host` and keep ONLY strictly loopback IP literals (defends against DNS rebinding)."""
    if host.lower() not in _LOOPBACK_HOSTS:
        raise loopback_peer.PeerNotVerified("Runtime proxy target must be loopback")
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    loopback_targets: list[tuple[int, int, int, Any, str]] = []
    for family, socktype, proto, _canon, sockaddr in infos:
        ip_text = sockaddr[0].split("%", 1)[0]
        try:
            ip = ipaddress.ip_address(ip_text)
        except ValueError:
            continue
        if ip.is_loopback:
            loopback_targets.append((family, socktype, proto, sockaddr, ip_text))
    if not loopback_targets:
        raise loopback_peer.PeerNotVerified("Runtime proxy target did not resolve to a loopback address")
    return loopback_targets


class _AsyncOwnedPeerBackend(httpcore.AsyncNetworkBackend):
    """Async mirror of `loopback_peer._verifying_backend`: pins loopback IP and verifies OS owner before bytes."""

    def __init__(self) -> None:
        self._inner = httpcore.AnyIOBackend()

    async def connect_tcp(self, host: str, port: int, timeout: Optional[float] = None,
                          local_address: Optional[str] = None, socket_options: Any = None):
        targets = await asyncio.to_thread(_resolve_loopback_addresses, host, port)
        last_err: Optional[Exception] = None
        for _family, _socktype, _proto, _sockaddr, ip_literal in targets:
            try:
                stream = await self._inner.connect_tcp(
                    ip_literal, port, timeout=timeout, local_address=local_address, socket_options=socket_options
                )
            except (OSError, httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                last_err = exc
                continue
            try:
                sock = stream.get_extra_info("socket")
                verified = await asyncio.to_thread(verify_peer_socket, sock)
            except BaseException:
                await asyncio.shield(stream.aclose())
                raise
            if not verified:
                await stream.aclose()
                raise loopback_peer.PeerNotVerified(
                    "The process on that loopback port does not belong to this computer user"
                )
            return stream
        raise last_err or httpcore.ConnectError("Could not connect to loopback runtime")

    async def connect_unix_socket(self, path: str, timeout: Optional[float] = None, socket_options: Any = None):
        raise loopback_peer.PeerNotVerified("Only loopback TCP is checked")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


_APP_POOL_ATTR = "_runtime_proxy_http_pool"


class _NullCookies(httpx.Cookies):
    """Strictly empty, immutable cookie container so a pooled reverse-proxy client never stores or leaks cookies."""

    def extract_cookies(self, response: httpx.Response) -> None:
        return None

    def set_cookie_header(self, request: httpx.Request) -> None:
        return None

    def set(self, name: str, value: str, domain: str = "", path: str = "/") -> None:
        return None

    def update(self, cookies: Any = None) -> None:
        return None

    def __len__(self) -> int:
        return 0

    def __bool__(self) -> bool:
        return False


class _StatelessAsyncClient(httpx.AsyncClient):
    """Pooled `httpx.AsyncClient` that shares verified loopback TCP connections without cross-request cookie state."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._cookies = _NullCookies()

    def _merge_cookies(self, cookies: Any = None) -> Any:
        return None


def build_async_http_client() -> httpx.AsyncClient:
    """Construct a stateless pooled `httpx.AsyncClient` with `follow_redirects=False` and fail-closed peer verification."""
    timeout = httpx.Timeout(
        connect=HTTP_CONNECT_TIMEOUT,
        read=HTTP_READ_TIMEOUT,
        write=HTTP_WRITE_TIMEOUT,
        pool=HTTP_POOL_TIMEOUT,
    )
    ssl_ctx = loopback_peer.default_ssl_context(trust_env=False)
    transport = httpx.AsyncHTTPTransport(trust_env=False, verify=ssl_ctx)
    pool = getattr(transport, "_pool", None)
    if not isinstance(pool, httpcore.AsyncConnectionPool):
        raise loopback_peer.PeerNotVerified("This httpx version cannot verify loopback peers")
    transport._pool = httpcore.AsyncConnectionPool(
        ssl_context=ssl_ctx,
        max_connections=64,
        max_keepalive_connections=16,
        keepalive_expiry=30.0,
        network_backend=_AsyncOwnedPeerBackend(),
    )
    return _StatelessAsyncClient(
        timeout=timeout,
        follow_redirects=False,
        trust_env=False,
        transport=transport,
    )


def get_http_client(app: Any) -> tuple[httpx.AsyncClient, bool]:
    """Return a reusable `(client, is_shared)` HTTP client bound to `(app, running_loop)`.

    Every new TCP connection opened by the pool still executes `_AsyncOwnedPeerBackend.connect_tcp()`.
    """
    state = getattr(app, "state", None)
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if state is None or loop is None:
        return build_async_http_client(), False
    cached = getattr(state, _APP_POOL_ATTR, None)
    if isinstance(cached, tuple) and len(cached) == 3:
        cached_loop, cached_factory, cached_client = cached
        if (
            cached_loop is loop
            and cached_factory is build_async_http_client
            and not cached_client.is_closed
        ):
            return cached_client, True
        if cached_loop is loop and not cached_client.is_closed:
            loop.create_task(cached_client.aclose())
    client = build_async_http_client()
    setattr(state, _APP_POOL_ATTR, (loop, build_async_http_client, client))
    return client, True


async def close_http_client(app: Any) -> None:
    """Close any pooled runtime proxy `httpx.AsyncClient` stored on `app.state`."""
    state = getattr(app, "state", None)
    if state is None:
        return
    cached = getattr(state, _APP_POOL_ATTR, None)
    if cached is None:
        return
    try:
        delattr(state, _APP_POOL_ATTR)
    except AttributeError:
        pass
    if isinstance(cached, tuple) and len(cached) == 3:
        _loop, _factory, client = cached
        if not client.is_closed:
            await asyncio.shield(client.aclose())


def _connect_verified_loopback_socket(
    host: str,
    port: int,
    timeout: float,
    cancel_event: Optional[threading.Event] = None,
) -> socket.socket:
    """Open a loopback TCP socket and verify peer ownership BEFORE any WebSocket handshake bytes are sent."""
    if host.lower() not in _LOOPBACK_HOSTS:
        raise RuntimeProxyError(502, "invalid_upstream", "Runtime proxy target must be loopback")
    targets = _resolve_loopback_addresses(host, port)
    last_err: Optional[OSError] = None
    for family, socktype, proto, sockaddr, _ip_literal in targets:
        if cancel_event is not None and cancel_event.is_set():
            raise OSError("Runtime WebSocket connect cancelled")
        sock = socket.socket(family, socktype, proto)
        sock.settimeout(timeout)
        try:
            sock.connect(sockaddr)
        except OSError as exc:
            sock.close()
            last_err = exc
            continue
        if cancel_event is not None and cancel_event.is_set():
            sock.close()
            raise OSError("Runtime WebSocket connect cancelled")
        if not verify_peer_socket(sock):
            sock.close()
            raise loopback_peer.PeerNotVerified(
                "The process on that loopback port does not belong to this computer user"
            )
        sock.setblocking(False)
        if cancel_event is not None and cancel_event.is_set():
            sock.close()
            raise OSError("Runtime WebSocket connect cancelled")
        return sock
    raise last_err or OSError("Could not connect to loopback runtime")


class _OwnedStreamingResponse(StreamingResponse):
    """StreamingResponse that guarantees upstream cleanup even if ASGI response start fails or cancels."""

    def __init__(
        self,
        content: Any,
        *,
        cleanup: Callable[[], Awaitable[None]],
        status_code: int = 200,
        media_type: Optional[str] = None,
    ) -> None:
        super().__init__(content, status_code=status_code, media_type=media_type)
        self._cleanup = cleanup

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self._cleanup()


def _extract_auth(conn: Any) -> Any:
    try:
        return conn.state.nabla_auth
    except AttributeError:
        return None


async def _read_bounded_body(request: Request, max_bytes: Optional[int] = None) -> bytes:
    limit = MAX_PROXY_BODY_BYTES if max_bytes is None else max_bytes
    raw_len = request.headers.get("content-length")
    if raw_len is not None:
        try:
            if int(raw_len) > limit:
                raise RuntimeProxyError(413, "payload_too_large", "Runtime proxy request body exceeds the allowed limit")
        except ValueError:
            pass
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total += len(chunk)
        if total > limit:
            raise RuntimeProxyError(413, "payload_too_large", "Runtime proxy request body exceeds the allowed limit")
        chunks.append(chunk)
    return b"".join(chunks)


async def proxy_http(request: Request, path: str = "") -> Response:
    """Reverse-proxy an HTTP request to the local loopback runtime with streaming & cookie isolation."""
    auth = _extract_auth(request)
    refused = authorize_caller(request.scope, auth)
    if refused is not None:
        _log.warning("Runtime HTTP proxy refused (%s)", refused)
        return _error_response(403, "runtime_proxy_refused", "Runtime proxy access is not allowed for this request")
    try:
        upstream_path = sanitize_proxy_path(path, request.scope.get("raw_path"), request.url.query)
        upstream_origin = resolve_upstream_origin()
        target_url = upstream_origin + upstream_path
        if request.url.query:
            target_url += "?" + request.url.query
        verified_url = verify_upstream_url(target_url, upstream_path)
        resolved_public = resolve_public_base_url(request.scope)
        if not resolved_public:
            raise RuntimeProxyError(400, "invalid_authority", "Could not determine a verified public authority for runtime proxy")
        extra_cookies = _store_cookie_names(request.app)
        upstream_headers = build_upstream_headers(
            request.scope,
            upstream_origin,
            extra_strip_cookies=extra_cookies,
            public_base_url=resolved_public,
            is_remote=is_remote_caller(request.scope),
        )
        method = request.method.upper()
        body = b"" if method in ("GET", "HEAD", "OPTIONS") else await _read_bounded_body(request)
    except RuntimeProxyError as exc:
        _log.warning("Runtime HTTP proxy refused (%s)", exc.code)
        return exc.to_response()

    try:
        client, shared_client = get_http_client(request.app)
    except loopback_peer.PeerNotVerified:
        _log.warning("Runtime HTTP proxy refused (upstream_unverified)")
        return _error_response(502, "upstream_unverified", chat_engine.PEER_UNVERIFIED)

    upstream_resp: Optional[httpx.Response] = None
    stream_owned = False
    try:
        req = client.build_request(method, verified_url, headers=upstream_headers, content=body if body else None)
        try:
            upstream_resp = await client.send(req, stream=True)
        except loopback_peer.PeerNotVerified:
            _log.warning("Runtime HTTP proxy refused (upstream_unverified)")
            return _error_response(502, "upstream_unverified", chat_engine.PEER_UNVERIFIED)
        except httpx.InvalidURL:
            _log.warning("Runtime HTTP proxy refused (upstream_invalid_redirect)")
            return _error_response(502, "upstream_invalid_response", "The chat engine returned an invalid redirect URL")
        except (httpx.HTTPError, OSError) as exc:
            _log.debug("Runtime HTTP proxy upstream error (%s)", type(exc).__name__)
            return _error_response(502, "upstream_unreachable", "Nabla could not reach the chat engine runtime")

        try:
            resp_headers, set_cookies = build_downstream_headers(
                upstream_resp.headers,
                upstream_origin,
                extra_strip_cookies=extra_cookies,
                force_secure=ingress.cookie_secure(request.scope) or resolved_public.startswith("https://"),
            )
        except RuntimeProxyError as exc:
            _log.warning("Runtime HTTP proxy refused (%s)", exc.code)
            return exc.to_response()
        status = upstream_resp.status_code

        if method == "HEAD" or status in _NO_BODY_STATUSES or 100 <= status < 200:
            response = Response(status_code=status)
            for name, value in resp_headers:
                response.headers.append(name, value)
            for cookie in set_cookies:
                response.headers.append("set-cookie", cookie)
            return response

        owned_resp = upstream_resp
        owned_client = None if shared_client else client
        cleaned = False

        async def _close_upstream() -> None:
            nonlocal cleaned
            if cleaned:
                return
            cleaned = True
            try:
                await asyncio.shield(owned_resp.aclose())
            finally:
                if owned_client is not None:
                    await asyncio.shield(owned_client.aclose())

        async def _stream_body():
            try:
                async for chunk in owned_resp.aiter_raw():
                    if chunk:
                        yield chunk
            except (httpx.HTTPError, OSError, asyncio.CancelledError):
                pass
            finally:
                await _close_upstream()

        response = _OwnedStreamingResponse(_stream_body(), cleanup=_close_upstream, status_code=status)
        for name, value in resp_headers:
            response.headers.append(name, value)
        for cookie in set_cookies:
            response.headers.append("set-cookie", cookie)
        stream_owned = True
        return response
    finally:
        if not stream_owned:
            try:
                if upstream_resp is not None:
                    await asyncio.shield(upstream_resp.aclose())
            finally:
                if not shared_client:
                    await asyncio.shield(client.aclose())


def _safe_ws_close_code(code: Optional[int]) -> int:
    if code is None:
        return 1000
    if code in (1000, 1001, 1002, 1003, 1007, 1008, 1009, 1010, 1011) or 3000 <= code <= 4999:
        return code
    return 1000


async def proxy_websocket(websocket: WebSocket, path: str = "") -> None:
    """Bidirectional WebSocket relay to the local loopback runtime with pre-accept auth & peer verification."""
    # Enforce Origin, session-only auth, locality/remote-owner, and path sanitization BEFORE accept().
    if not ws_origin_allowed(websocket):
        _log.warning("Runtime WS proxy refused (origin_not_allowed)")
        await websocket.close(code=1008)
        return
    auth = _extract_auth(websocket)
    refused = authorize_caller(websocket.scope, auth)
    if refused is not None:
        _log.warning("Runtime WS proxy refused (%s)", refused)
        await websocket.close(code=1008)
        return
    query = websocket.url.query
    try:
        upstream_path = sanitize_proxy_path(path, websocket.scope.get("raw_path"), query)
        upstream_origin = resolve_upstream_origin()
        http_check_url = upstream_origin + upstream_path + (("?" + query) if query else "")
        verified_http = verify_upstream_url(http_check_url, upstream_path)
        extra_cookies = _store_cookie_names(websocket.app)
        ws_headers = build_upstream_headers(
            websocket.scope,
            upstream_origin,
            extra_strip_cookies=extra_cookies,
            websocket=True,
            is_remote=is_remote_caller(websocket.scope),
        )
    except RuntimeProxyError as exc:
        _log.warning("Runtime WS proxy refused (%s)", exc.code)
        await websocket.close(code=1008)
        return

    parsed = urlsplit(upstream_origin)
    ws_scheme = "wss" if parsed.scheme == "https" else "ws"
    # Reuse the exact RFC 3986 percent-encoded wire path+query validated by `verify_upstream_url`
    # so WS and HTTP send byte-for-byte identical request targets upstream.
    raw_wire_target = verified_http.raw_path.decode("ascii")
    ws_uri = f"{ws_scheme}://{parsed.netloc}{raw_wire_target}"

    host = parsed.hostname or ""
    port = _effective_port(parsed.scheme, parsed.port)
    raw_subproto = websocket.headers.get("sec-websocket-protocol") or ""
    subprotocols = [p.strip() for p in raw_subproto.split(",") if p.strip()]
    ws_origin = upstream_origin if websocket.headers.get("origin") is not None else None

    import websockets
    from websockets.asyncio.client import connect as ws_connect

    cancel_event = threading.Event()
    handoff_lock = threading.Lock()
    orphan_holder: list[Optional[socket.socket]] = [None]

    def _connect_with_handoff() -> Optional[socket.socket]:
        sock_local = _connect_verified_loopback_socket(host, port, WS_CONNECT_TIMEOUT, cancel_event)
        with handoff_lock:
            if cancel_event.is_set():
                try:
                    sock_local.close()
                except OSError:
                    pass
                return None
            orphan_holder[0] = sock_local
            return sock_local

    try:
        sock = await asyncio.to_thread(_connect_with_handoff)
        with handoff_lock:
            orphan_holder[0] = None
            if sock is None:
                raise asyncio.CancelledError()
    except asyncio.CancelledError:
        cancel_event.set()
        with handoff_lock:
            orphan = orphan_holder[0]
            orphan_holder[0] = None
        if orphan is not None:
            try:
                orphan.close()
            except OSError:
                pass
        raise
    except loopback_peer.PeerNotVerified:
        _log.warning("Runtime WS proxy refused (upstream_unverified)")
        await websocket.close(code=1008)
        return
    except (RuntimeProxyError, OSError):
        _log.warning("Runtime WS proxy refused (upstream_unreachable)")
        await websocket.close(code=1011)
        return

    upstream_ws = None
    sock_owned_by_ws = False
    try:
        connect_kwargs: dict[str, Any] = {
            "sock": sock,
            "origin": ws_origin,
            "additional_headers": ws_headers,
            "subprotocols": subprotocols or None,
            "proxy": None,
            "compression": None,
            "open_timeout": WS_CONNECT_TIMEOUT,
            "max_size": MAX_WS_MESSAGE_BYTES,
        }
        if ws_scheme == "wss":
            connect_kwargs["ssl"] = loopback_peer.default_ssl_context(trust_env=True, system=True)
            connect_kwargs["server_hostname"] = host

        try:
            upstream_ws = await ws_connect(ws_uri, **connect_kwargs)
            sock_owned_by_ws = True
        except Exception as exc:  # noqa: BLE001
            _log.debug("Runtime WS proxy upstream connect failed (%s)", type(exc).__name__)
            await websocket.close(code=1011)
            return

        try:
            await websocket.accept(subprotocol=upstream_ws.subprotocol)
        except (*http_guard.ws_disconnect_errors(), RuntimeError):
            return

        close_code = 1000

        async def client_to_upstream() -> int:
            while True:
                msg = await websocket.receive()
                mtype = msg.get("type")
                if mtype == "websocket.disconnect":
                    return _safe_ws_close_code(msg.get("code"))
                if msg.get("text") is not None:
                    text = msg["text"]
                    if len(text) * 4 > MAX_WS_MESSAGE_BYTES and len(text.encode("utf-8")) > MAX_WS_MESSAGE_BYTES:
                        return 1009
                    await upstream_ws.send(text)
                elif msg.get("bytes") is not None:
                    data = msg["bytes"]
                    if len(data) > MAX_WS_MESSAGE_BYTES:
                        return 1009
                    await upstream_ws.send(data)

        async def upstream_to_client() -> int:
            try:
                async for frame in upstream_ws:
                    if isinstance(frame, bytes):
                        await websocket.send_bytes(frame)
                    else:
                        await websocket.send_text(frame)
            except websockets.exceptions.ConnectionClosed as exc:
                return _safe_ws_close_code(exc.code)
            return _safe_ws_close_code(upstream_ws.close_code)

        c2u = asyncio.create_task(client_to_upstream())
        u2c = asyncio.create_task(upstream_to_client())
        try:
            done, pending = await asyncio.wait({c2u, u2c}, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                if not task.cancelled():
                    exc = task.exception()
                    if exc is None:
                        result = task.result()
                        if isinstance(result, int):
                            close_code = _safe_ws_close_code(result)
        except (*http_guard.ws_disconnect_errors(), asyncio.CancelledError):
            for task in (c2u, u2c):
                task.cancel()
            await asyncio.gather(c2u, u2c, return_exceptions=True)
        finally:
            try:
                await asyncio.shield(upstream_ws.close(code=close_code))
            except Exception:  # noqa: BLE001
                pass
            await asyncio.shield(http_guard.ws_close_quietly(websocket, code=close_code))
            upstream_ws = None
    finally:
        if upstream_ws is not None:
            try:
                await asyncio.shield(upstream_ws.close())
            except Exception:  # noqa: BLE001
                pass
        elif not sock_owned_by_ws:
            try:
                sock.close()
            except OSError:
                pass
