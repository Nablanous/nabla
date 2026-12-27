"""MCP 앱의 OAuth 클라이언트(Apps — agent-apps-gallery PRD §6.2) — 발견 · 동적 등록(DCR) · PKCE · 교환 · 새로 고침 · 철회.

httpx 위의 동기 함수들이다 — 라우트(대부분 동기 def)와 다리가 그대로 부른다. 라우트 · 화면 · 연결 기록(`config/apps/`) · 감사는 이
모듈이 쓰지 않는다. 부르는 쪽이 돌려받은 값 객체와 사유 코드(`OAuthError.code`)로 상태를 바꾸고 감사를 남긴다.

**비밀은 `app_secrets`(OS 키링)의 세 칸에만 둔다.**

- (에이전트, 앱) `oauth_client` — 동적 등록 결과(client id · secret · 등록 접근 토큰). 등록은 (에이전트, 앱)마다 따로다.
- (`app_secrets.APP_CLIENT`, 앱) `oauth_client` — 사람이 넣은 앱별 client 자격(Slack · Google, `save_app_client`). 그것으로 받은
  토큰은 다시 에이전트마다다.
- (에이전트, 앱) `oauth_tokens` — 액세스 · 새로 고침 토큰과 그것을 낸 발급자 · 토큰 끝점 · 철회 끝점 · 자원 · client id.
  **새로 고침 · 철회는 이 칸에 적힌 끝점으로만 간다** — 토큰을 낸 곳이 아닌 끝점으로 토큰을 보내지 않는다.

**토큰 칸은 이 모듈이 쓰지 않는다(PRD §6.2 · §7).** `exchange` · `refresh` 는 받은 토큰을 `TokenResult` 로 돌려줄 뿐이고, 부르는 쪽이
그 에이전트의 잠금(`app_secrets.lock`) 안에서 연결 기록의 `record_id` · 세대를 대조한 뒤 `app_connections.commit_secret` 으로 확정한다
— 로그인 · 새로 고침이 도는 사이 끊기 · 지우기가 끼어들면 그 대조가 받은 토큰을 버린다. 이 모듈이 키링에 쓰는 것은 client 자격 둘
(`register` · `save_app_client`)뿐이고 그것도 잠금 안에서 쓴다.

돌려주는 값 객체에는 비밀이 없다. 예외는 셋이다 — `PendingAuthorization.code_verifier`(부르는 쪽이 서버 안에만 쥐었다가 `exchange` 에
돌려준다), `TokenResult.value`(확정할 토큰 칸), `access_token()` 의 반환값(다리가 그 호출의 `Authorization` 머리에만 쓴다). 앞의 둘은
repr 에 안 나오고, 셋 다 파일 · 응답 · 로그에 싣지 않는다. 예외 문장은 영어 한 줄이고 토큰 · secret · 응답 본문 · OAuth
`error_description` 을 싣지 않는다.

**규칙** — MCP 인가 규격(2025-11-25)과 RFC 를 따른다.

- 발견: 보호 자원 메타데이터(RFC 9728 — 401 의 `WWW-Authenticate: resource_metadata` 또는 잘 알려진 주소, 경로를 넣은 주소 먼저) →
  `resource` 가 서버 주소와 같은지 확인 → 인가 서버 메타데이터(RFC 8414 · OIDC Discovery, 규격의 순서) → `issuer` 가 같은지 확인.
  `code_challenge_methods_supported` 에 `S256` 이 없으면 멈춘다.
- 주소: https 만, 사용자 정보 · 조각(`#`) 없음, 리디렉트는 따라가지 않는다, 응답은 크기 상한 안에서만 읽는다.
- DCR(RFC 7591): 받는 서버(`registration_endpoint`)만. 공개 클라이언트(`token_endpoint_auth_method: none`) + PKCE 로 등록한다.
- PKCE S256 · `state` 한 번 쓰기(`STATE_TTL_SEC`, 10 분) · 리디렉트는 정확히 `http://127.0.0.1:<port>/api/apps/oauth/callback`
  (RFC 8252 의 루프백) · `resource` 를 인가 · 토큰 요청에 싣는다(RFC 8707) · 응답의 `iss` 를 확인한다(RFC 9207).
  `state` 를 승인한 세션 · 요청 id 에 묶고 한 번만 쓰게 하는 것은 부르는 쪽(콜백 라우트)이다.
- 새로 고침: 그 에이전트의 잠금(`app_secrets.lock`)을 쥔 채로만 한다 — 잠금 → 기록 · 세대 확인 → 제공자 → 같은 잠금 안에서 확정
  (PRD §6.2). 여러 다리가 같은 토큰을 함께 새로 고치면 회전하는 새로 고침 토큰이 서로를 무효로 만든다. 잠금 안에서 다시 읽으므로,
  기다린 사이 다른 다리가 고쳐 확정했으면 제공자를 부르지 않는다. 액세스 토큰을 꺼내는 `access_token` 은 새로 고치지 않는다 — 만료가
  가까우면 `RefreshNeeded` 를 내고 다리가 위의 순서를 밟는다.
- 철회(RFC 7009): 저장된 철회 끝점에 새로 고침 토큰 → 액세스 토큰 순서로. 키링 항목은 지우지 않는다 — 부르는 쪽이 `revoke` 다음에
  `app_secrets.delete_all` 을 부른다(철회가 실패해도).

시험은 실제 앱 · 실제 OAuth 서버를 부르지 않는다 — `http=` 에 `httpx.MockTransport` 를 단 클라이언트를 넘긴다(`https://` 의 시험용
호스트 이름으로).
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import math
import re
import secrets
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import Callable, ClassVar, Iterator, Mapping, Optional, Sequence

import httpx

from backend import app_secrets

CALLBACK_PATH = "/api/apps/oauth/callback"
STATE_TTL_SEC = 600
# 동적 등록의 client_name — 제공자의 동의 화면에 보이는 이름이다(표시면).
CLIENT_NAME = "Nabla"

AUTH_NONE = "none"
AUTH_BASIC = "client_secret_basic"
AUTH_POST = "client_secret_post"
AUTH_METHODS = (AUTH_NONE, AUTH_BASIC, AUTH_POST)

SOURCE_DCR = "dcr"   # (에이전트, 앱) 동적 등록
SOURCE_APP = "app"   # 사람이 넣은 앱별 client 자격(app_secrets.APP_CLIENT 자리)

_TIMEOUT = httpx.Timeout(15.0, connect=5.0)
_MAX_BODY = 256 * 1024
_MAX_URL = 2048
# app_secrets 와 같은 id 규칙 — 키링 열쇠 · 잠금 파일 이름의 조각이 되는 값이라 부르기 전에 여기서 먼저 잰다(문장에는 싣지 않는다).
_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
# 제공자가 낸 OAuth `error` 코드 — RFC 가 정한 이 닫힌 목록의 낱말일 때만 그대로 싣고, 다른 글이면 `UNKNOWN_ERROR` 로 바꾼다.
# 꼴(소문자 · 숫자 · 64 자)로 거르면 제공자가 요청의 새로 고침 토큰을 `error` 에 되비출 때 토큰이 그대로 지나간다 — 목록만이
# 경계다. `error_description` 은 언제나 버린다(무엇을 되비추는지 모른다).
_OAUTH_ERRORS = frozenset({
    # RFC 6749 §4.1.2.1(인가 끝점) · §5.2(토큰 끝점)
    "invalid_request", "unauthorized_client", "access_denied", "unsupported_response_type", "invalid_scope",
    "server_error", "temporarily_unavailable", "invalid_client", "invalid_grant", "unsupported_grant_type",
    # RFC 7009 §2.2.1(철회) · RFC 8707 §2(resource)
    "unsupported_token_type", "invalid_target",
    # RFC 7591 §3.2.2(동적 등록)
    "invalid_redirect_uri", "invalid_client_metadata", "invalid_software_statement", "unapproved_software_statement",
})
UNKNOWN_ERROR = "unknown_error"
# RFC 6749 §3.3 의 scope-token — 공백 · 따옴표 · 역슬래시 · 제어 문자 · 비 ASCII 가 없다.
_SCOPE_TOKEN_RE = re.compile(r"^[\x21\x23-\x5b\x5d-\x7e]{1,256}$")
_EXTRA_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
# 인가 요청의 핵심 인자 — 제공자 추가 인자나 끝점 주소의 질의가 덮지 못한다.
_CORE_PARAMS = frozenset({"response_type", "client_id", "redirect_uri", "state", "code_challenge",
                          "code_challenge_method", "scope", "resource"})
_MAX_SCOPES = 64
_MAX_CLIENT_ID = 512
_MAX_SECRET = 4096
_MAX_TOKEN = 16384
_MAX_CODE = 4096
_MAX_EXTRA_VALUE = 512
_MAX_EXPIRES_IN = 10 * 365 * 24 * 3600
_DIGITS_RE = re.compile(r"^[0-9]{1,32}$")
# 토큰 응답에 `expires_in` 칸이 아예 없다 — 명시한 null(잘못 준 값)과 가르는 표지(`_expires_at`).
_MISSING = object()
_SECRET_EXPIRY_MARGIN = 60
_PRM_WELL_KNOWN = "/.well-known/oauth-protected-resource"
_AS_WELL_KNOWN = "/.well-known/oauth-authorization-server"
_OIDC_WELL_KNOWN = "/.well-known/openid-configuration"
_RESOURCE_METADATA_RE = re.compile(r'resource_metadata\s*=\s*(?:"([^"]*)"|([^\s,"]+))', re.IGNORECASE)

# 사람이 보는 문장 — 사유 코드마다 하나(값 · 응답 본문은 싣지 않는다).
_MESSAGES = {
    "bad_url": "The app's sign-in address is not a secure https URL",
    "discovery_failed": "Could not find this app's sign-in settings",
    "resource_mismatch": "The app's sign-in settings name a different server",
    "issuer_mismatch": "The sign-in server did not identify itself as expected",
    "pkce_unsupported": "The sign-in server does not support secure sign-in (PKCE S256)",
    "registration_unsupported": "This app's sign-in server does not accept new clients",
    "registration_failed": "The sign-in server did not register Nabla",
    "no_client": "Set up this app's sign-in client first",
    "client_changed": "This app's sign-in client changed; sign in again",
    "redirect_mismatch": "The sign-in return address is not allowed",
    "bad_request": "The sign-in response is malformed",
    "state_expired": "The sign-in took too long; start it again",
    "iss_missing": "The sign-in response did not say which server sent it",
    "token_rejected": "The sign-in server rejected the request",
    "unsupported_token_type": "The sign-in server returned an unsupported token type",
    "bad_response": "The sign-in server sent a response Nabla cannot read",
    "network": "Could not reach the sign-in server",
    "not_signed_in": "Sign in to this app first",
    "no_refresh_token": "Sign in to this app again",
    "refresh_rejected": "Sign in to this app again",
    "refresh_needed": "This app's sign-in needs to be refreshed",
}


class OAuthError(Exception):
    """OAuth 단계의 실패 — `code` 는 감사 · 화면용 짧은 사유 코드다(값이 아니다).

    코드: `bad_url` · `discovery_failed` · `resource_mismatch` · `issuer_mismatch` · `pkce_unsupported` · `registration_unsupported` ·
    `registration_failed` · `no_client` · `client_changed` · `redirect_mismatch` · `bad_request` · `state_expired` · `iss_missing` ·
    `token_rejected` · `unsupported_token_type` · `bad_response` · `network`.
    `status` 는 HTTP 상태(있으면), `error` 는 제공자가 낸 OAuth `error` 코드 — RFC 6749 · 7009 · 7591 · 8707 의 알려진 낱말
    (`invalid_grant` 따위)일 때만 그 낱말이고, 다른 글이면 `UNKNOWN_ERROR`(`unknown_error`), 없으면 None 이다. 제공자의 글 자체와
    설명 글은 싣지 않는다.
    """

    def __init__(self, code: str, message: Optional[str] = None, *, status: Optional[int] = None,
                 error: Optional[str] = None) -> None:
        super().__init__(message or code)
        self.code = code
        self.status = status
        self.error = error


class SignInNeeded(OAuthError):
    """다시 로그인해야 한다 — 부르는 쪽이 연결 상태를 `sign_in_needed` 로 바꾸고 감사 한 줄을 남긴다.

    코드: `not_signed_in`(토큰 칸이 없다) · `no_refresh_token`(만료됐는데 새로 고침 토큰이 없다) · `refresh_rejected`(제공자가 새로
    고침을 거절했다) · `client_changed`(토큰을 받은 client 가 키링의 client 와 다르다)."""


class RefreshNeeded(OAuthError):
    """액세스 토큰의 만료가 가깝다(또는 지났다) — `access_token` 이 낸다(코드 `refresh_needed`). 다시 로그인할 일은 아니다.

    다리가 그 에이전트의 잠금(`app_secrets.lock`) 안에서 기록 · 세대를 확인하고 `refresh` 를 부른 뒤 그 결과를 `commit_secret` 으로
    확정하고 `access_token` 을 다시 부른다."""


@dataclass(frozen=True)
class ServerMetadata:
    """`discover` 의 결과 — 비밀이 없다. `resource` 는 인가 · 토큰 요청의 `resource` 값(검증된 보호 자원 id)이다."""

    resource: str
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: Optional[str] = None
    revocation_endpoint: Optional[str] = None
    scopes_supported: tuple[str, ...] = ()
    token_endpoint_auth_methods: tuple[str, ...] = ()
    iss_parameter_supported: bool = False


@dataclass(frozen=True)
class ClientInfo:
    """키링에 둔 client 자격의 비밀 아닌 쪽. `source` 는 `SOURCE_DCR` · `SOURCE_APP`, `auth_method` 는 `AUTH_METHODS` 의 하나."""

    client_id: str
    source: str
    auth_method: str
    issuer: Optional[str]
    redirect_uris: tuple[str, ...]
    has_secret: bool


@dataclass(frozen=True)
class PendingAuthorization:
    """`authorization_url` 이 연 로그인 하나 — 부르는 쪽(승인 라우트)이 `state` 로 찾아 서버 안에 쥐고, 콜백에서 `exchange` 에 돌려준다.

    `code_verifier` 는 비밀이다(repr 에 안 나온다) — 파일 · 응답 · 로그에 싣지 않는다. `expires_at` 이 지나면 `exchange` 가 거절한다."""

    agent_id: str
    app_id: str
    url: str
    state: str
    code_verifier: str = field(repr=False)
    redirect_uri: str = ""
    resource: Optional[str] = None
    issuer: str = ""
    token_endpoint: str = ""
    revocation_endpoint: Optional[str] = None
    client_id: str = ""
    client_source: str = SOURCE_DCR
    auth_method: str = AUTH_NONE
    scopes: tuple[str, ...] = ()
    iss_required: bool = False
    created_at: float = 0.0
    expires_at: float = 0.0

    def expired(self, now: Optional[float] = None) -> bool:
        return (time.time() if now is None else now) > self.expires_at

    def matches_state(self, state: object) -> bool:
        """콜백의 `state` 가 이 로그인의 것인가 — 상수 시간 비교."""
        return isinstance(state, str) and hmac.compare_digest(state.encode("utf-8"), self.state.encode("utf-8"))


@dataclass(frozen=True)
class TokenInfo:
    """키링의 토큰 칸의 비밀 아닌 쪽 — 화면 · 상태 판정용."""

    issuer: str
    token_type: str
    expires_at: Optional[float]
    scopes: tuple[str, ...]
    has_refresh_token: bool
    client_source: str


@dataclass(frozen=True)
class TokenResult:
    """`exchange` · `refresh` 가 받은 토큰 — 서버 안에서만 쥐는 값이다. 이 모듈은 키링에 쓰지 않았다(PRD §6.2 · §7).

    부르는 쪽이 그 에이전트의 잠금(`app_secrets.lock`) 안에서 연결 기록의 `record_id` · 세대가 로그인 · 새로 고침을 시작할 때 쥔 값과
    같은지 보고, 같을 때만 `app_connections.commit_secret` 으로 (`agent_id`, `app_id`, `FIELD`) 칸에 `value` 를 둔다 — 다르면 버린다.
    `value` 는 비밀(토큰 칸의 JSON)이다: repr 에 안 나오고 파일 · 응답 · 로그에 싣지 않는다. `changed` 가 거짓이면 `refresh` 가 새로
    고칠 필요가 없었다는 것이고 `value` 는 키링에 있는 그대로다 — 확정할 것이 없다. `info` 는 그 토큰의 비밀 아닌 요약이다."""

    FIELD: ClassVar[str] = app_secrets.FIELD_OAUTH_TOKENS

    agent_id: str
    app_id: str
    info: TokenInfo
    changed: bool
    value: str = field(repr=False)


@dataclass(frozen=True)
class Revocation:
    """`revoke` 의 결과. `revoked` 가 거짓이고 `reason` 이 `nothing_stored` 가 아니면 화면이 `Revoke access at <provider> too` 를 보인다.

    `reason`: `None`(철회됨) · `nothing_stored`(토큰도 키도 없다) · `key`(사람이 넣은 키 · PAT — Nabla 가 철회할 수 없다) ·
    `unsupported`(철회 끝점이 없다) · `network`(닿지 못했다) · `rejected`(끝점이 오류로 답했다, `status` 에 HTTP 상태)."""

    revoked: bool
    reason: Optional[str]
    status: Optional[int] = None


def _fail(code: str, cls: type = OAuthError, *, status: Optional[int] = None,
          error: Optional[str] = None) -> OAuthError:
    return cls(code, _MESSAGES.get(code, code), status=status, error=error)


def _check_ids(agent_id: object, app_id: object) -> None:
    # 값은 문장에 싣지 않는다(인자를 바꿔 부른 쪽의 실수가 비밀을 옮기지 않게) — app_secrets 와 같은 원칙.
    if not isinstance(agent_id, str) or not _ID_RE.fullmatch(agent_id):
        raise ValueError("invalid agent id")
    if not isinstance(app_id, str) or not _ID_RE.fullmatch(app_id):
        raise ValueError("invalid app id")


def _printable(value: str) -> bool:
    return all(0x21 <= ord(c) <= 0x7E for c in value)


def _https_url(value: object) -> str:
    """https 이고 호스트가 있으며 사용자 정보 · 조각 · 공백 · 제어 문자가 없는 주소만 — 아니면 `bad_url`."""
    if not isinstance(value, str) or not value or len(value) > _MAX_URL or "#" in value or not _printable(value):
        raise _fail("bad_url")
    parts = _split(value)
    if (parts is None or parts.scheme.lower() != "https" or not parts.hostname or parts.username is not None
            or parts.password is not None):
        raise _fail("bad_url")
    return value


def _split(value: str) -> Optional[urllib.parse.SplitResult]:
    """`urlsplit` + 포트 확인 — 못 풀면 None. 예외는 이 안에서 끝낸다: 원래 예외가 `__context__` 로 따라가 주소를 옮기지 않게."""
    try:
        parts = urllib.parse.urlsplit(value)
        parts.port  # noqa: B018 — 숫자가 아닌 포트는 여기서 ValueError
    except ValueError:
        return None
    return parts


def _netloc(parts: urllib.parse.SplitResult) -> str:
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    port = parts.port
    return host if port in (None, 443) else f"{host}:{port}"


def _origin(url: str) -> str:
    return f"https://{_netloc(urllib.parse.urlsplit(url))}"


def _canonical(url: str) -> str:
    """자원 id 를 견줄 꼴 — 스킴 · 호스트는 소문자, 기본 포트 없음, 조각 없음, 경로 끝의 `/` 하나는 뗀다."""
    parts = urllib.parse.urlsplit(url)
    path = parts.path[:-1] if parts.path.endswith("/") else parts.path
    return urllib.parse.urlunsplit(("https", _netloc(parts), path, parts.query, ""))


@contextlib.contextmanager
def _http(http: Optional[httpx.Client]) -> Iterator[httpx.Client]:
    if http is not None:
        yield http
        return
    with httpx.Client(timeout=_TIMEOUT, follow_redirects=False, trust_env=False) as client:
        yield client


@dataclass(frozen=True)
class _Reply:
    status: int
    headers: httpx.Headers
    body: bytes


def _send(client: httpx.Client, method: str, url: str, *, data: Optional[dict] = None,
          json_body: Optional[dict] = None, headers: Optional[dict] = None, read_body: bool = True) -> _Reply:
    """요청 하나 — 리디렉트는 따라가지 않고(3xx 는 그대로 돌려준다) 본문은 상한 안에서만 읽는다. 닿지 못하면 `network`.

    httpx 의 예외 문장은 주소와 상대의 글을 싣는다 — 우리 예외는 `except` 밖에서 내어 `__cause__` 도 `__context__` 도 잇지 않는다."""
    _https_url(url)
    response = None
    try:
        request = client.build_request(method, url, data=data, json=json_body, headers=headers)
        response = client.send(request, stream=True, follow_redirects=False)
    except (httpx.HTTPError, httpx.InvalidURL, httpx.StreamError, OSError, ValueError):
        response = None
    if response is None:
        raise _fail("network")
    failed: Optional[str] = None
    body = b""
    try:
        if read_body:
            chunks: list[bytes] = []
            size = 0
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > _MAX_BODY:
                    failed = "bad_response"
                    break
                chunks.append(chunk)
            body = b"".join(chunks)
    except (httpx.HTTPError, httpx.StreamError, OSError):
        failed = "network"
    finally:
        response.close()
    if failed is not None:
        raise _fail(failed)
    return _Reply(response.status_code, response.headers, body)


def _json_object(reply: _Reply) -> Optional[dict]:
    try:
        doc = json.loads(reply.body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def _error_code(reply: _Reply) -> Optional[str]:
    """답의 OAuth `error` — 없으면 None, `_OAUTH_ERRORS` 의 낱말이면 그것, 다른 무엇이든 `UNKNOWN_ERROR`(그 글은 버린다)."""
    doc = _json_object(reply)
    code = doc.get("error") if doc else None
    if code is None:
        return None
    return code if isinstance(code, str) and code in _OAUTH_ERRORS else UNKNOWN_ERROR


def _get_json(client: httpx.Client, url: str) -> Optional[dict]:
    """메타데이터 하나 — 200 의 JSON 객체일 때만. 없거나(404 · 3xx · 5xx) 읽을 수 없으면 None, 닿지 못하면 `network`."""
    reply = _send(client, "GET", url, headers={"Accept": "application/json"})
    return _json_object(reply) if reply.status == 200 else None


def _str_list(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(v for v in value if isinstance(v, str) and v)


def _protected_resource(client: httpx.Client, server: str, resource_metadata_url: Optional[str],
                        named: Optional[str] = None) -> Optional[dict]:
    """보호 자원 메타데이터(RFC 9728) — 검증한 문서, 못 찾으면 None. `resource` 가 서버와 다르면 `resource_mismatch`.
    `named`(사람이 읽어 적어 둔 그 서버의 자원 이름)는 서버와 같은 출처일 때만 그 이름 그대로 받는다."""
    parts = urllib.parse.urlsplit(server)
    origin = _origin(server)
    root_url = origin + _PRM_WELL_KNOWN

    def accepted(doc: dict, metadata_url: str) -> dict:
        resource = doc.get("resource")
        try:
            _https_url(resource)
        except OAuthError:
            raise _fail("resource_mismatch") from None
        allowed = {_canonical(server)}
        if _canonical(metadata_url) == _canonical(root_url):
            allowed.add(_canonical(origin))
        if named is not None and _origin(named) == origin:
            allowed.add(_canonical(named))
        if _canonical(resource) not in allowed:
            raise _fail("resource_mismatch")
        return doc

    if resource_metadata_url is not None:
        url = _https_url(resource_metadata_url)
        doc = _get_json(client, url)
        if doc is None:
            raise _fail("discovery_failed")
        return accepted(doc, url)
    path = parts.path.rstrip("/")
    candidates = ([origin + _PRM_WELL_KNOWN + path] if path else []) + [root_url]
    for url in candidates:
        doc = _get_json(client, url)
        if doc is not None:
            return accepted(doc, url)
    # 401 의 `WWW-Authenticate` 가 알려 주는 주소 — 본문은 읽지 않는다(GET 이 이벤트 스트림을 열 수 있다).
    probe = _send(client, "GET", server, headers={"Accept": "application/json, text/event-stream"}, read_body=False)
    if probe.status == 401:
        for header in probe.headers.get_list("www-authenticate"):
            match = _RESOURCE_METADATA_RE.search(header)
            if not match:
                continue
            try:
                url = _https_url(match.group(1) or match.group(2))
            except OAuthError:
                continue
            doc = _get_json(client, url)
            if doc is not None:
                return accepted(doc, url)
    return None


def _authorization_server(client: httpx.Client, issuer: str) -> dict:
    """인가 서버 메타데이터(RFC 8414 · OIDC Discovery) — 규격의 순서로 찾고 `issuer` 가 같은지 확인한다."""
    issuer = _https_url(issuer)
    parts = urllib.parse.urlsplit(issuer)
    origin = _origin(issuer)
    path = parts.path.rstrip("/")
    if path:
        candidates = [origin + _AS_WELL_KNOWN + path, origin + _OIDC_WELL_KNOWN + path, origin + path + _OIDC_WELL_KNOWN]
    else:
        candidates = [origin + _AS_WELL_KNOWN, origin + _OIDC_WELL_KNOWN]
    for url in candidates:
        doc = _get_json(client, url)
        if doc is None:
            continue
        declared = doc.get("issuer")
        if not isinstance(declared, str):
            raise _fail("issuer_mismatch")
        same = declared == issuer or (not path and declared.rstrip("/") == issuer.rstrip("/"))
        if not same:
            raise _fail("issuer_mismatch")
        return doc
    raise _fail("discovery_failed")


def _optional_https(value: object) -> Optional[str]:
    return None if value is None else _https_url(value)


def _metadata(resource: str, doc: dict, prm_scopes: tuple[str, ...]) -> ServerMetadata:
    if not isinstance(doc.get("authorization_endpoint"), str) or not isinstance(doc.get("token_endpoint"), str):
        raise _fail("discovery_failed")
    methods = doc.get("code_challenge_methods_supported")
    if not isinstance(methods, list) or "S256" not in methods:
        raise _fail("pkce_unsupported")
    return ServerMetadata(
        resource=resource,
        issuer=doc["issuer"],
        authorization_endpoint=_https_url(doc["authorization_endpoint"]),
        token_endpoint=_https_url(doc["token_endpoint"]),
        registration_endpoint=_optional_https(doc.get("registration_endpoint")),
        revocation_endpoint=_optional_https(doc.get("revocation_endpoint")),
        scopes_supported=prm_scopes or _str_list(doc.get("scopes_supported")),
        token_endpoint_auth_methods=_str_list(doc.get("token_endpoint_auth_methods_supported")),
        iss_parameter_supported=doc.get("authorization_response_iss_parameter_supported") is True,
    )


def _load_json(agent_id: str, app_id: str, field_name: str, root: app_secrets.RootLike) -> Optional[dict]:
    raw = app_secrets.get(agent_id, app_id, field_name, root=root)
    if raw is None:
        return None
    try:
        doc = json.loads(raw)
    except ValueError:
        return None
    return doc if isinstance(doc, dict) and doc.get("v") == 1 else None


def _dump(doc: dict) -> str:
    return json.dumps(doc, separators=(",", ":"), sort_keys=True)


def _store_client(owner: str, app_id: str, doc: dict, root: app_secrets.RootLike) -> None:
    """client 자격 칸 하나를 둔다 — 그 주인(에이전트 · `APP_CLIENT`)의 잠금 안에서(부르는 쪽이 이미 쥐었으면 다시 들어간다)."""
    with app_secrets.lock(owner, root=root):
        app_secrets.put(owner, app_id, app_secrets.FIELD_OAUTH_CLIENT, _dump(doc), root=root)


def _valid_client_id(value: object) -> bool:
    return isinstance(value, str) and 0 < len(value) <= _MAX_CLIENT_ID and _printable(value)


def _valid_secret(value: object) -> bool:
    return isinstance(value, str) and 0 < len(value) <= _MAX_SECRET and "\x00" not in value


def _client_blob(agent_id: str, app_id: str, source: str, root: app_secrets.RootLike) -> Optional[dict]:
    """키링의 client 자격 — 꼴이 맞을 때만(아니면 없는 것으로 본다)."""
    owner = app_secrets.APP_CLIENT if source == SOURCE_APP else agent_id
    doc = _load_json(owner, app_id, app_secrets.FIELD_OAUTH_CLIENT, root)
    if doc is None or doc.get("source") != source or not _valid_client_id(doc.get("client_id")):
        return None
    secret = doc.get("client_secret")
    if secret is not None and not _valid_secret(secret):
        return None
    method = doc.get("auth_method")
    if method is not None and method not in AUTH_METHODS:
        return None
    if source == SOURCE_DCR and (method is None or not isinstance(doc.get("issuer"), str)):
        return None
    if method in (AUTH_BASIC, AUTH_POST) and secret is None:
        return None
    return doc


def _default_method(secret: Optional[str]) -> str:
    return AUTH_BASIC if secret else AUTH_NONE


def _client_info(doc: dict) -> ClientInfo:
    secret = doc.get("client_secret")
    return ClientInfo(
        client_id=doc["client_id"],
        source=doc["source"],
        auth_method=doc.get("auth_method") or _default_method(secret),
        issuer=doc.get("issuer") if doc["source"] == SOURCE_DCR else None,
        redirect_uris=_str_list(doc.get("redirect_uris")),
        has_secret=bool(secret),
    )


def _secret_alive(doc: dict, now: float) -> bool:
    expires = doc.get("client_secret_expires_at", 0)
    return not expires or expires > now + _SECRET_EXPIRY_MARGIN


def _same_client(doc: dict, source: str, client_id: str, issuer: str) -> bool:
    """키링의 client 자격 `doc` 이 그 토큰 · 로그인을 낸 client 인가 — client id 가 같고, 동적 등록이면 발급자도 같아야 한다.

    client id 는 발급자 안에서만 고유하다(RFC 6749 §2.2) — 같은 (에이전트, 앱)을 다른 발급자에 다시 등록해 같은 id 를 받아도 다른
    client 이고, 그 secret 을 앞 발급자의 끝점으로 보내면 새 발급자의 비밀이 샌다. 사람이 넣은 앱 client 에는 발급자 칸이 없다."""
    if not hmac.compare_digest(doc["client_id"].encode("utf-8"), client_id.encode("utf-8")):
        return False
    return source != SOURCE_DCR or doc.get("issuer") == issuer


def _credentials(agent_id: str, app_id: str, source: str, client_id: str, issuer: str,
                 root: app_secrets.RootLike, cls: type) -> Optional[str]:
    """그 토큰을 받은 client 의 secret — client 가 없으면 `no_client`(교환) · 바뀌었으면(id 나 동적 등록의 발급자가 다르면)
    `client_changed`. 새로 고침은 둘 다 `client_changed` 다(`cls` 가 SignInNeeded). 요청을 짓기 전에 부른다 — 거절이면 아무것도
    보내지 않는다."""
    doc = _client_blob(agent_id, app_id, source, root)
    if doc is None:
        raise _fail("no_client" if cls is OAuthError else "client_changed", cls)
    if not _same_client(doc, source, client_id, issuer):
        raise _fail("client_changed", cls)
    return doc.get("client_secret")


def _client_auth(form: dict, headers: dict, method: str, client_id: str, secret: Optional[str],
                 cls: type = OAuthError) -> None:
    """토큰 · 철회 요청의 client 인증(RFC 6749 §2.3.1) — basic 은 form-urlencoded 한 id:secret 를 머리에, post 는 본문에.
    secret 이 있어야 하는 방식인데 없으면 client 가 바뀐 것이다(교환은 `no_client`, 새로 고침은 `client_changed`)."""
    if method in (AUTH_BASIC, AUTH_POST) and not secret:
        raise _fail("no_client" if cls is OAuthError else "client_changed", cls)
    if method == AUTH_BASIC:
        pair = f"{urllib.parse.quote_plus(client_id)}:{urllib.parse.quote_plus(secret)}"
        headers["Authorization"] = "Basic " + base64.b64encode(pair.encode("utf-8")).decode("ascii")
    elif method == AUTH_POST:
        form["client_id"] = client_id
        form["client_secret"] = secret
    else:
        form["client_id"] = client_id


def _expires_at(value: object, now: float) -> Optional[float]:
    """토큰 응답의 `expires_in`(초)을 만료 시각으로 — 칸이 **없을 때만**(`_MISSING`) None(수명을 모른다 — RFC 6749 §5.1 은 권고로만
    둔다). 부르는 쪽은 `doc.get("expires_in", _MISSING)` 으로 넘긴다.

    0 은 바로 만료다. **준 값이 잘못됐으면**(null · 음수 · 숫자 아닌 글 · NaN · 무한 · bool · 목록 따위) 수명 미지정과 섞지 않고 바로
    만료로 친다 — 모르는 수명을 무기한으로 바꾸지 않는다. RFC 6749 §5.1 은 값을 초 단위 숫자로 정하고 생략을 따로 다루므로, 명시한
    null 은 생략이 아니라 잘못 준 값이다. 숫자 글은 ASCII 숫자만(`str.isdigit` 은 다른 문자 체계의 숫자도 참이다), 실수는 내림해
    받는다. 10 년을 넘으면 10 년으로 줄인다."""
    if value is _MISSING:
        return None
    seconds: Optional[int] = None
    if isinstance(value, str) and _DIGITS_RE.fullmatch(value):
        seconds = int(value)
    elif isinstance(value, int) and not isinstance(value, bool):
        seconds = value
    elif isinstance(value, float) and math.isfinite(value):
        seconds = math.floor(value)
    if seconds is None or seconds < 0:
        return now
    return now + min(seconds, _MAX_EXPIRES_IN)


def _token_reply(reply: _Reply, *, rejected: type) -> dict:
    """토큰 끝점의 답 — 4xx 는 `token_rejected`(새로 고침이면 `refresh_rejected` 의 SignInNeeded), 5xx 는 `network`."""
    if reply.status >= 500:
        raise _fail("network", status=reply.status)
    if 400 <= reply.status < 500:
        code = "refresh_rejected" if rejected is SignInNeeded else "token_rejected"
        raise _fail(code, rejected, status=reply.status, error=_error_code(reply))
    if reply.status != 200:
        raise _fail("bad_response", status=reply.status)
    doc = _json_object(reply)
    if doc is None:
        raise _fail("bad_response", status=reply.status)
    access = doc.get("access_token")
    if not isinstance(access, str) or not 0 < len(access) <= _MAX_TOKEN or not _printable(access):
        raise _fail("bad_response", status=reply.status)
    token_type = doc.get("token_type")
    if token_type is not None and (not isinstance(token_type, str) or token_type.lower() != "bearer"):
        raise _fail("unsupported_token_type", status=reply.status)
    refresh_token = doc.get("refresh_token")
    if refresh_token is not None and (not isinstance(refresh_token, str) or not 0 < len(refresh_token) <= _MAX_TOKEN
                                      or not _printable(refresh_token)):
        raise _fail("bad_response", status=reply.status)
    scope = doc.get("scope")
    if scope is not None and (not isinstance(scope, str) or len(scope) > _MAX_TOKEN):
        raise _fail("bad_response", status=reply.status)
    return doc


def _token_blob(agent_id: str, app_id: str, root: app_secrets.RootLike) -> Optional[dict]:
    """키링의 토큰 칸 — 꼴이 맞을 때만(쓰다 끊겼거나 다른 꼴이면 없는 것으로 본다)."""
    doc = _load_json(agent_id, app_id, app_secrets.FIELD_OAUTH_TOKENS, root)
    if doc is None:
        return None
    for key in ("issuer", "token_endpoint", "client_id", "access_token"):
        if not isinstance(doc.get(key), str) or not doc[key]:
            return None
    if doc.get("client_source") not in (SOURCE_DCR, SOURCE_APP) or doc.get("auth_method") not in AUTH_METHODS:
        return None
    expires = doc.get("expires_at")
    if expires is not None and (isinstance(expires, bool) or not isinstance(expires, (int, float))):
        return None
    return doc


def _token_info(doc: dict) -> TokenInfo:
    scope = doc.get("scope")
    return TokenInfo(
        issuer=doc["issuer"],
        token_type="Bearer",
        expires_at=doc.get("expires_at"),
        scopes=tuple(scope.split()) if isinstance(scope, str) else (),
        has_refresh_token=bool(doc.get("refresh_token")),
        client_source=doc["client_source"],
    )


def _result(agent_id: str, app_id: str, blob: dict, *, changed: bool) -> TokenResult:
    return TokenResult(agent_id=agent_id, app_id=app_id, info=_token_info(blob), changed=changed, value=_dump(blob))


def redirect_uri(port: int, host: str = "127.0.0.1") -> str:
    """루프백 리디렉트 주소 — `http://127.0.0.1:<port>/api/apps/oauth/callback`(`host` 는 `127.0.0.1` · `::1` 만)."""
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("invalid callback port")
    if host == "127.0.0.1":
        netloc = f"127.0.0.1:{port}"
    elif host == "::1":
        netloc = f"[::1]:{port}"
    else:
        raise ValueError("the callback host must be 127.0.0.1 or ::1")
    return f"http://{netloc}{CALLBACK_PATH}"


def check_redirect_uri(uri: str) -> str:
    """`uri` 가 이 모듈이 받는 루프백 리디렉트(정확히 `redirect_uri()` 꼴)인가 — 맞으면 그대로, 아니면 `OAuthError("redirect_mismatch")`."""
    if not isinstance(uri, str) or len(uri) > 256:
        raise _fail("redirect_mismatch")
    parts = _split(uri)
    host = parts.hostname if parts is not None else None
    port = parts.port if parts is not None else None
    if host not in ("127.0.0.1", "::1") or port is None or not 1 <= port <= 65535:
        raise _fail("redirect_mismatch")
    # 글자 그대로 같아야 한다 — 대문자 스킴 · 앞자리 0 포트 · 질의 · 조각 · 사용자 정보 · 다른 경로가 여기서 다 걸린다.
    if uri != redirect_uri(port, host):
        raise _fail("redirect_mismatch")
    return uri


def discover(server_url: str, *, resource: Optional[str] = None, resource_metadata_url: Optional[str] = None,
             http: Optional[httpx.Client] = None) -> ServerMetadata:
    """MCP 서버 `server_url` 의 보호 자원 메타데이터와 인가 서버 메타데이터를 찾는다(네트워크, 비밀 없음).

    `resource_metadata_url` 은 서버가 401 의 `WWW-Authenticate` 로 알려 준 주소(있으면 그것만 쓴다). `resource` 는 서버가 제 주소 대신 쓰는 자원 이름을
    사람이 미리 읽어 적어 둔 것이다(주소의 경로까지 적지 않고 호스트만 대는 서버가 있다). 실패는 `OAuthError`."""
    server = _https_url(server_url)
    with _http(http) as client:
        prm = _protected_resource(client, server, resource_metadata_url, resource)
        if prm is None:
            # 보호 자원 메타데이터가 없는 옛 서버(2025-03-26 규격) — 서버의 출처가 곧 발급자다. 발급자 확인은 같다.
            doc = _authorization_server(client, _origin(server))
            return _metadata(_canonical(server), doc, ())
        servers = _str_list(prm.get("authorization_servers"))
        if not servers:
            raise _fail("discovery_failed")
        doc = _authorization_server(client, servers[0])
        return _metadata(prm["resource"], doc, _str_list(prm.get("scopes_supported")))


def register(agent_id: str, app_id: str, metadata: ServerMetadata, *, redirect_uri: str, force: bool = False,
             root: app_secrets.RootLike = None, http: Optional[httpx.Client] = None,
             now: Optional[float] = None) -> ClientInfo:
    """(에이전트, 앱)의 동적 등록(DCR) — 결과를 키링 (에이전트, 앱) `oauth_client` 에 둔다.

    같은 발급자에 같은 리디렉트로 만든 등록이 살아 있으면 다시 등록하지 않고 그것을 돌려준다(`force` 면 새로). 서버가 등록을 받지
    않으면 `OAuthError("registration_unsupported")` — 그 앱은 키(토큰) 길만 연다."""
    _check_ids(agent_id, app_id)
    if not isinstance(metadata, ServerMetadata):
        raise ValueError("metadata must come from discover()")
    check_redirect_uri(redirect_uri)
    if not metadata.registration_endpoint:
        raise _fail("registration_unsupported")
    endpoint = _https_url(metadata.registration_endpoint)
    now = time.time() if now is None else now
    if not force:
        existing = _client_blob(agent_id, app_id, SOURCE_DCR, root)
        if (existing is not None and existing.get("issuer") == metadata.issuer
                and redirect_uri in _str_list(existing.get("redirect_uris")) and _secret_alive(existing, now)):
            return _client_info(existing)
    body = {
        "client_name": CLIENT_NAME,
        "redirect_uris": [redirect_uri],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": AUTH_NONE,
    }
    with _http(http) as client:
        reply = _send(client, "POST", endpoint, json_body=body, headers={"Accept": "application/json"})
    if reply.status not in (200, 201):
        raise _fail("registration_failed", status=reply.status, error=_error_code(reply))
    doc = _json_object(reply)
    client_id = doc.get("client_id") if doc else None
    secret = doc.get("client_secret") if doc else None
    if not _valid_client_id(client_id) or (secret is not None and not _valid_secret(secret)):
        raise _fail("registration_failed", status=reply.status)
    declared = doc.get("token_endpoint_auth_method")
    method = declared if declared in AUTH_METHODS else _default_method(secret)
    if method in (AUTH_BASIC, AUTH_POST) and secret is None:
        raise _fail("registration_failed", status=reply.status)
    expires = doc.get("client_secret_expires_at", 0)
    if isinstance(expires, bool) or not isinstance(expires, int) or expires < 0:
        expires = 0
    registration_uri = doc.get("registration_client_uri")
    registration_token = doc.get("registration_access_token")
    blob = {
        "v": 1,
        "source": SOURCE_DCR,
        "issuer": metadata.issuer,
        "client_id": client_id,
        "client_secret": secret,
        "client_secret_expires_at": expires,
        "auth_method": method,
        "redirect_uris": [redirect_uri],
        "registration_client_uri": registration_uri if isinstance(registration_uri, str) else None,
        "registration_access_token": registration_token if _valid_secret(registration_token) else None,
    }
    _store_client(agent_id, app_id, blob, root)
    return _client_info(blob)


def save_app_client(app_id: str, *, client_id: str, client_secret: Optional[str] = None,
                    auth_method: Optional[str] = None, root: app_secrets.RootLike = None) -> ClientInfo:
    """사람이 넣은 앱별 OAuth client 자격(Slack · Google)을 키링 (`APP_CLIENT`, 앱) `oauth_client` 에 둔다 — 있으면 바꾼다.

    `auth_method` 를 비우면 secret 이 있을 때 `client_secret_basic`, 없을 때 `none` 이다. 꼴이 틀리면 `ValueError`."""
    if not isinstance(app_id, str) or not _ID_RE.fullmatch(app_id):
        raise ValueError("invalid app id")
    if not _valid_client_id(client_id):
        raise ValueError("invalid OAuth client id")
    if client_secret is not None and not _valid_secret(client_secret):
        raise ValueError("invalid OAuth client secret")
    if auth_method is not None and auth_method not in AUTH_METHODS:
        raise ValueError("invalid OAuth client authentication method")
    if auth_method in (AUTH_BASIC, AUTH_POST) and client_secret is None:
        raise ValueError("this OAuth client authentication method needs a client secret")
    # 방식을 비워 두면 키링에도 비운 채 둔다 — 로그인을 열 때 인가 서버가 알리는 방식으로 고른다(`authorization_url`).
    blob = {"v": 1, "source": SOURCE_APP, "client_id": client_id, "client_secret": client_secret,
            "auth_method": auth_method}
    _store_client(app_secrets.APP_CLIENT, app_id, blob, root)
    return _client_info(blob)


def client_info(agent_id: str, app_id: str, *, root: app_secrets.RootLike = None) -> Optional[ClientInfo]:
    """(에이전트, 앱)의 동적 등록 — 없으면 `None`."""
    _check_ids(agent_id, app_id)
    doc = _client_blob(agent_id, app_id, SOURCE_DCR, root)
    return _client_info(doc) if doc is not None else None


def app_client(app_id: str, *, root: app_secrets.RootLike = None) -> Optional[ClientInfo]:
    """사람이 넣은 앱별 client 자격 — 없으면 `None`."""
    if not isinstance(app_id, str) or not _ID_RE.fullmatch(app_id):
        raise ValueError("invalid app id")
    doc = _client_blob(app_secrets.APP_CLIENT, app_id, SOURCE_APP, root)
    return _client_info(doc) if doc is not None else None


def authorization_url(agent_id: str, app_id: str, metadata: ServerMetadata, *, redirect_uri: str,
                      scopes: Sequence[str] = (), client_source: str = SOURCE_DCR, send_resource: bool = True,
                      extra_params: Optional[Mapping[str, str]] = None, root: app_secrets.RootLike = None,
                      now: Optional[float] = None) -> PendingAuthorization:
    """로그인 주소 하나를 만든다(네트워크 없음) — PKCE S256 verifier · `state` 를 새로 짓고 `PendingAuthorization` 으로 돌려준다.

    `client_source` 가 `dcr` 이면 먼저 `register` 가 있어야 하고 그 등록이 `redirect_uri` 를 들어야 한다(`no_client` ·
    `redirect_mismatch`). `app` 이면 `save_app_client` 가 먼저다. `send_resource=False` 는 `resource` 를 받지 않는 제공자용이다.
    `extra_params` 는 제공자의 추가 인자(Google 의 `access_type=offline` 따위) — 핵심 인자(`client_id` · `state` · …)는 덮지 못한다."""
    _check_ids(agent_id, app_id)
    if client_source not in (SOURCE_DCR, SOURCE_APP):
        raise ValueError("unknown OAuth client source")
    if not isinstance(metadata, ServerMetadata):
        raise ValueError("metadata must come from discover()")
    check_redirect_uri(redirect_uri)
    if isinstance(scopes, str):
        raise ValueError("scopes must be a list of scope names")
    scope_list = list(scopes or ())
    if len(scope_list) > _MAX_SCOPES or not all(isinstance(s, str) and _SCOPE_TOKEN_RE.fullmatch(s) for s in scope_list):
        raise ValueError("invalid OAuth scopes")
    extras = dict(extra_params or {})
    for key, value in extras.items():
        if (not isinstance(key, str) or not _EXTRA_KEY_RE.fullmatch(key) or key in _CORE_PARAMS
                or not isinstance(value, str) or not 0 < len(value) <= _MAX_EXTRA_VALUE or not value.isprintable()):
            raise ValueError("invalid extra sign-in parameter")
    endpoint = _https_url(metadata.authorization_endpoint)
    existing_query = urllib.parse.urlsplit(endpoint).query
    if any(key in _CORE_PARAMS for key, _value in urllib.parse.parse_qsl(existing_query, keep_blank_values=True)):
        raise _fail("bad_url")
    token_endpoint = _https_url(metadata.token_endpoint)
    revocation_endpoint = _optional_https(metadata.revocation_endpoint)

    if client_source == SOURCE_DCR:
        doc = _client_blob(agent_id, app_id, SOURCE_DCR, root)
        # 다른 발급자에 만든 등록은 이 서버의 client 가 아니다 — 다시 등록하게 한다.
        if doc is None or doc.get("issuer") != metadata.issuer:
            raise _fail("no_client")
        if redirect_uri not in _str_list(doc.get("redirect_uris")):
            raise _fail("redirect_mismatch")
        method = doc["auth_method"]
    else:
        doc = _client_blob(app_secrets.APP_CLIENT, app_id, SOURCE_APP, root)
        if doc is None:
            raise _fail("no_client")
        method = doc.get("auth_method")
        if method is None:
            listed = metadata.token_endpoint_auth_methods
            if not doc.get("client_secret"):
                method = AUTH_NONE
            elif not listed or AUTH_BASIC in listed:
                method = AUTH_BASIC
            elif AUTH_POST in listed:
                method = AUTH_POST
            else:
                method = AUTH_BASIC

    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    state = secrets.token_urlsafe(32)
    resource = metadata.resource if send_resource else None
    params = [("response_type", "code"), ("client_id", doc["client_id"]), ("redirect_uri", redirect_uri),
              ("state", state), ("code_challenge", challenge), ("code_challenge_method", "S256")]
    if scope_list:
        params.append(("scope", " ".join(scope_list)))
    if resource:
        params.append(("resource", resource))
    params.extend(sorted(extras.items()))
    query = urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
    parts = urllib.parse.urlsplit(endpoint)
    url = urllib.parse.urlunsplit(parts._replace(query=f"{existing_query}&{query}" if existing_query else query))
    now = time.time() if now is None else now
    return PendingAuthorization(
        agent_id=agent_id, app_id=app_id, url=url, state=state, code_verifier=verifier, redirect_uri=redirect_uri,
        resource=resource, issuer=metadata.issuer, token_endpoint=token_endpoint,
        revocation_endpoint=revocation_endpoint, client_id=doc["client_id"], client_source=client_source,
        auth_method=method, scopes=tuple(scope_list), iss_required=bool(metadata.iss_parameter_supported),
        created_at=now, expires_at=now + STATE_TTL_SEC,
    )


def exchange(pending: PendingAuthorization, *, code: str, iss: Optional[str] = None,
             root: app_secrets.RootLike = None, http: Optional[httpx.Client] = None,
             now: Optional[float] = None) -> TokenResult:
    """콜백의 인가 코드를 토큰으로 바꾼다 — 키링에 쓰지 않고 `TokenResult` 로 돌려준다(확정은 부르는 쪽의 `commit_secret`).

    `pending` 이 만료됐으면 `state_expired`, 응답의 `iss` 가 발급자와 다르면 `issuer_mismatch`, 발급자가 `iss` 를 약속했는데 없으면
    `iss_missing`. 코드를 한 번만 쓰게 하는 것(같은 `state` 의 두 번째 콜백 거절)은 부르는 쪽이다. 잠금은 쥐지 않아도 된다 — 확정이
    잠금 안에서 세대를 대조한다."""
    if not isinstance(pending, PendingAuthorization):
        raise ValueError("pending must come from authorization_url()")
    _check_ids(pending.agent_id, pending.app_id)
    now = time.time() if now is None else now
    if pending.expired(now):
        raise _fail("state_expired")
    if iss is not None:
        if not isinstance(iss, str) or iss != pending.issuer:
            raise _fail("issuer_mismatch")
    elif pending.iss_required:
        raise _fail("iss_missing")
    if not isinstance(code, str) or not 0 < len(code) <= _MAX_CODE or not _printable(code):
        raise _fail("bad_request")
    if pending.client_source not in (SOURCE_DCR, SOURCE_APP) or pending.auth_method not in AUTH_METHODS:
        raise ValueError("pending must come from authorization_url()")
    token_endpoint = _https_url(pending.token_endpoint)
    secret = _credentials(pending.agent_id, pending.app_id, pending.client_source, pending.client_id, pending.issuer, root,
                          OAuthError)
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": pending.redirect_uri,
            "code_verifier": pending.code_verifier}
    if pending.resource:
        form["resource"] = pending.resource
    headers = {"Accept": "application/json"}
    _client_auth(form, headers, pending.auth_method, pending.client_id, secret)
    with _http(http) as client:
        reply = _send(client, "POST", token_endpoint, data=form, headers=headers)
    doc = _token_reply(reply, rejected=OAuthError)
    blob = {
        "v": 1,
        "issuer": pending.issuer,
        "token_endpoint": token_endpoint,
        "revocation_endpoint": pending.revocation_endpoint,
        "resource": pending.resource,
        "client_id": pending.client_id,
        "client_source": pending.client_source,
        "auth_method": pending.auth_method,
        "access_token": doc["access_token"],
        "token_type": "Bearer",
        "expires_at": _expires_at(doc.get("expires_in", _MISSING), now),
        "refresh_token": doc.get("refresh_token"),
        "scope": doc.get("scope") if doc.get("scope") is not None else (" ".join(pending.scopes) or None),
        "obtained_at": now,
    }
    return _result(pending.agent_id, pending.app_id, blob, changed=True)


def token_info(agent_id: str, app_id: str, *, root: app_secrets.RootLike = None) -> Optional[TokenInfo]:
    """(에이전트, 앱)의 토큰 칸 요약 — 없으면 `None`(네트워크 없음)."""
    _check_ids(agent_id, app_id)
    doc = _token_blob(agent_id, app_id, root)
    return _token_info(doc) if doc is not None else None


def refresh(agent_id: str, app_id: str, *, force: bool = False, min_valid: float = 60.0,
            root: app_secrets.RootLike = None, http: Optional[httpx.Client] = None,
            now: Optional[float] = None) -> TokenResult:
    """키링의 토큰을 새로 고친다 — 그 에이전트의 잠금(`app_secrets.lock`)을 쥔 채로만 부른다(아니면 요청 없이 `app_secrets.LockNotHeld`).

    키링에 쓰지 않고 `TokenResult` 로 돌려준다 — 부르는 쪽이 **같은 잠금 안에서** 확정한다(잠금 → 기록 · 세대 확인 → 이 함수 →
    `commit_secret`, PRD §6.2). 토큰은 잠금 안에서 다시 읽으므로, 기다린 사이 다른 다리가 고쳐 확정했고 `min_valid` 초 넘게 남았으면
    (`force` 가 아니면) 제공자를 부르지 않는다(`changed` 가 거짓). 회전한 새로 고침 토큰을 받으면 결과에 싣고, 응답에 없으면 앞의 것을
    남긴다. 다시 로그인해야 하면 `SignInNeeded`, 닿지 못했거나 제공자가 5xx 로 답했으면 `OAuthError("network")`(키링은 그대로 —
    나중에 다시 해도 된다)."""
    _check_ids(agent_id, app_id)
    if not app_secrets.held(agent_id, root=root):
        raise app_secrets.LockNotHeld()
    blob = _token_blob(agent_id, app_id, root)
    if blob is None:
        raise _fail("not_signed_in", SignInNeeded)
    now = time.time() if now is None else now
    expires = blob.get("expires_at")
    if not force and (expires is None or expires - now > min_valid):
        return _result(agent_id, app_id, blob, changed=False)
    refresh_token = blob.get("refresh_token")
    if not isinstance(refresh_token, str) or not refresh_token:
        raise _fail("no_refresh_token", SignInNeeded)
    secret = _credentials(agent_id, app_id, blob["client_source"], blob["client_id"], blob["issuer"], root, SignInNeeded)
    form = {"grant_type": "refresh_token", "refresh_token": refresh_token}
    if blob.get("resource"):
        form["resource"] = blob["resource"]
    headers = {"Accept": "application/json"}
    _client_auth(form, headers, blob["auth_method"], blob["client_id"], secret, SignInNeeded)
    # 토큰을 낸 끝점으로만 — 키링에 적힌 것이고 카탈로그 · 메타데이터를 다시 읽지 않는다.
    token_endpoint = _https_url(blob["token_endpoint"])
    with _http(http) as client:
        reply = _send(client, "POST", token_endpoint, data=form, headers=headers)
    doc = _token_reply(reply, rejected=SignInNeeded)
    updated = dict(blob)
    updated["access_token"] = doc["access_token"]
    updated["token_type"] = "Bearer"
    updated["expires_at"] = _expires_at(doc.get("expires_in", _MISSING), now)
    if doc.get("refresh_token"):
        updated["refresh_token"] = doc["refresh_token"]
    if doc.get("scope") is not None:
        updated["scope"] = doc["scope"]
    updated["obtained_at"] = now
    return _result(agent_id, app_id, updated, changed=True)


def access_token(agent_id: str, app_id: str, *, min_valid: float = 60.0, root: app_secrets.RootLike = None,
                 now: Optional[float] = None) -> str:
    """그 호출에 쓸 액세스 토큰(비밀) — 다리 전용이다. 새로 고치지 않는다(새로 고친 토큰을 확정할 문이 이 모듈에 없다).

    만료가 `min_valid` 초 안이면 `RefreshNeeded` — 다리가 잠금 안에서 `refresh` 하고 확정한 뒤 다시 부른다. 새로 고침 토큰이 없으면
    `SignInNeeded("no_refresh_token")`, 토큰 칸이 없으면 `SignInNeeded("not_signed_in")`."""
    _check_ids(agent_id, app_id)
    blob = _token_blob(agent_id, app_id, root)
    if blob is None:
        raise _fail("not_signed_in", SignInNeeded)
    current = time.time() if now is None else now
    expires = blob.get("expires_at")
    if expires is not None and expires - current <= min_valid:
        if not blob.get("refresh_token"):
            raise _fail("no_refresh_token", SignInNeeded)
        raise _fail("refresh_needed", RefreshNeeded)
    return blob["access_token"]


def _revocation_inputs(agent_id: str, app_id: str, root: app_secrets.RootLike):
    """철회에 쓸 (토큰 칸, 철회 끝점, client 자격) — 철회할 것이 없으면 그 사유의 `Revocation`. 잠금을 못 잡으면 `TimeoutError`."""
    blob = _token_blob(agent_id, app_id, root)
    if blob is None:
        names = app_secrets.fields(agent_id, app_id, root=root)
        key = app_secrets.has(agent_id, app_id, app_secrets.FIELD_BEARER, root=root) or any(
            name.startswith(("header.", "env.")) for name in names)
        return Revocation(False, "key" if key else "nothing_stored")
    try:
        endpoint = _https_url(blob.get("revocation_endpoint"))
    except OAuthError:
        return Revocation(False, "unsupported")
    return blob, endpoint, _client_blob(agent_id, app_id, blob["client_source"], root)


def revoke(agent_id: str, app_id: str, *, root: app_secrets.RootLike = None,
           http: Optional[httpx.Client] = None) -> Revocation:
    """제공자 쪽 철회 — 저장된 철회 끝점에 새로 고침 · 액세스 토큰을 보낸다. 키링 항목은 지우지 않는다.

    제공자 · 네트워크 실패에는 예외를 내지 않고 `Revocation` 으로 알린다. 예외는 꼴이 틀린 id(`ValueError`)와 키링을 쓸 수 없을 때
    (`app_secrets.SecureStorageUnavailable`)뿐이다. `Disconnect` · `Remove` · 에이전트 지우기가 부르고, 이어서 `app_secrets.delete_all`
    을 부른다."""
    return prepare_revoke(agent_id, app_id, root=root, http=http)()


def prepare_revoke(agent_id: str, app_id: str, *, root: app_secrets.RootLike = None,
                   http: Optional[httpx.Client] = None) -> Callable[[], Revocation]:
    """철회에 필요한 값만 메모리에 쥔 호출을 반환한다. 키링을 지운 뒤 잠금 밖에서 실행한다.

    반환 함수는 네트워크 요청 때 키링을 다시 읽지 않는다. 닫기와 새로 고침의 경쟁을 막으려면
    부르는 쪽이 에이전트 잠금 안에서 준비·세대 증가·키링 삭제를 함께 수행한다.
    """
    _check_ids(agent_id, app_id)
    stored = None
    try:
        stored = _revocation_inputs(agent_id, app_id, root)
    except TimeoutError:
        pass
    if stored is None:
        # 키링 잠금을 못 잡았다 — 키링을 지금 쓸 수 없는 것과 같다(이 함수의 예외는 둘뿐이다). except 밖에서 낸다.
        raise app_secrets.SecureStorageUnavailable()
    return lambda: _revoke_stored(stored, http=http)


def revoke_result(result: TokenResult, *, root: app_secrets.RootLike = None,
                  http: Optional[httpx.Client] = None) -> Revocation:
    """확정하지 못한 토큰의 제공자 쪽 철회 — 로그인이 도는 사이 끊기 · 지우기 · 거절이 와서 받은 토큰을 버릴 때(PRD §6.2).

    `result` 는 `exchange` · `refresh` 가 돌려준 값이고 키링에는 없다. 그 토큰을 낸 철회 끝점으로만 보내고(`revoke` 와 같은 규칙), 키링에는 쓰지도
    지우지도 않는다. 그 토큰을 받은 client 의 자격이 키링에 남아 있으면 그 secret 으로 인증하고, 끊기가 지웠으면 공개 client 로(id 만) 보낸다.
    제공자 · 네트워크 실패는 예외 없이 `Revocation` 으로 알린다. 예외는 꼴이 틀린 입력(`ValueError`)과 키링을 쓸 수 없을 때뿐이다."""
    if not isinstance(result, TokenResult):
        raise ValueError("result must come from exchange() or refresh()")
    _check_ids(result.agent_id, result.app_id)
    try:
        blob = json.loads(result.value)
    except ValueError:
        blob = None
    if not isinstance(blob, dict) or not isinstance(blob.get("client_id"), str) or not isinstance(blob.get("issuer"), str) \
            or blob.get("client_source") not in (SOURCE_DCR, SOURCE_APP) or blob.get("auth_method") not in AUTH_METHODS:
        return Revocation(False, "unsupported")
    try:
        endpoint = _https_url(blob.get("revocation_endpoint"))
    except OAuthError:
        return Revocation(False, "unsupported")
    client = None
    try:
        client = _client_blob(result.agent_id, result.app_id, blob["client_source"], root)
    except TimeoutError:
        pass   # 키링 잠금을 못 잡았다 — 공개 client 로 보낸다(secret 을 모르는 채로)
    return _revoke_stored((blob, endpoint, client), http=http)


def _revoke_stored(stored, *, http: Optional[httpx.Client] = None) -> Revocation:
    """메모리에 고정된 이전 자격만 철회한다. 같은 앱에 나중에 넣은 자격은 건드리지 않는다."""
    if isinstance(stored, Revocation):
        return stored
    blob, endpoint, client = stored
    # 그 토큰을 받은 client 일 때만 그 secret 으로 인증한다 — id 가 같아도 다른 발급자의 등록이면 secret 을 보내지 않는다.
    same_client = client is not None and _same_client(client, blob["client_source"], blob["client_id"], blob["issuer"])
    tokens = [(blob[name], name) for name in ("refresh_token", "access_token")
              if isinstance(blob.get(name), str) and blob[name]]
    failure: Optional[Revocation] = None
    with _http(http) as session:
        for token, hint in tokens:
            form = {"token": token, "token_type_hint": hint}
            headers = {"Accept": "application/json"}
            try:
                if same_client:
                    _client_auth(form, headers, blob["auth_method"], blob["client_id"], client.get("client_secret"))
                else:
                    # client 자격이 사라졌거나 바뀌었으면 공개 client 로(secret 없이 id 만) — 받아 주지 않으면 `rejected` 로 알린다.
                    form["client_id"] = blob["client_id"]
                reply = _send(session, "POST", endpoint, data=form, headers=headers)
            except OAuthError as exc:
                failure = failure or Revocation(False, "network" if exc.code == "network" else "rejected")
                continue
            if reply.status != 200:
                failure = failure or Revocation(False, "rejected", status=reply.status)
    return failure or Revocation(True, None)
