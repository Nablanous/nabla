"""앱 로그인(Apps — agent-apps-gallery PRD §3.3 · §6.2 · §7) — 사람이 승인한 연결 요청의 로그인을 열고 끝낸다.

승인(`Connect`)은 그 에이전트에 앱을 더하거나 켜고(`app_connections.attach`) 연결 요청(`app_requests`)의 결정을 같은 잠금 안에서 쓴 뒤 — 로그인할
것이 없으면 `connected`, 아니면 `approved`(`app_requests.approving`) — 앱의 자격 종류에 맞는 로그인을 연다. 첫 확인 뒤에 이긴 Deny 는 연결을
바꾸지 못하게 하고, 로그인이 끝나기 전의 Deny 는 그 승인이 켠 연결을 다시 끈다(`app_connections.deny_request`, 리뷰 e1296d9a 의 P1).

- `oauth_dcr` · `oauth_client` — 제공자의 창. 발견 → (동적 등록) → PKCE 인가 주소(`app_oauth`). 콜백(`GET /api/apps/oauth/callback`)이 코드를
  토큰으로 바꾸고 `app_connections.commit_secret` 으로 확정한다. `oauth_client`(Slack · Google)는 사람이 넣은 앱별 client 자격이 먼저다 —
  없으면 로그인 대신 `client` 를 돌려주고, 화면이 client ID · secret 을 받아 키 라우트로 보낸다.
- `bearer` — 키 붙여넣기(`key`). 값은 본문으로만 오고 확정은 같은 `commit_secret` 이다.
- `none` — 로그인할 것이 없다. 더하는 순간 연결된다.
- Custom 이 키링의 값을 잃었으면 `values`(정의를 다시 넣는다 — 키 라우트, 확정은 `commit_secret`).

**`state` 는 서버 메모리에만 있다.** PKCE verifier 가 비밀이라 파일 · 응답 · 로그에 싣지 않는다 — 서버가 다시 뜨면 열린 로그인은 사라지고
사람이 다시 누른다. `state` 는 승인한 세션 꼬리 · 요청 id · verifier · 범위와 같은 스냅샷의 (`record_id`, 세대)에 묶이고, 한 번 쓰면 지운다(10 분).
콜백은 세션 쿠키가 아니라 `state` 로 확인한다 — 데스크톱 셸은 제공자 페이지를 앱과 남남인 웹 칸 프로필에서 연다(D189 · D193).

**확정의 마지막 문은 세대 대조다(§6.2).** 로그인 · 키 넣기는 시작할 때의 (`record_id`, 세대)를 쥐고 `commit_secret` 이 잠금 안에서 대조한다.
끊기 · 지우기가 그 사이에 왔으면 받은 토큰을 키링에 쓰지 않고 제공자 철회(`app_oauth.revoke_result`)를 부른 뒤 요청을 `cancelled` 로 닫는다.
요청이 확정 직전에 이미 닫혔으면(거절 · 끊기의 정리) 확정을 부르지 않고 같은 길로 버린다. **사람의 Deny 와 확정의 순서는 한 잠금이 정한다** —
`commit_secret` 이 요청 id 를 받아 요청이 아직 `approved` 일 때만 쓰고 같은 잠금 안에서 `connected` 로 닫는다(`app_requests.committing`).
마지막 확인 뒤에 온 Deny 가 이기면 받은 토큰을 같은 길로 버리고, 확정이 이기면 Deny 가 `already decided` 로 진다.

시험은 실제 제공자를 부르지 않는다 — `_http_client` 를 `httpx.MockTransport` 클라이언트로 바꾼다.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.parse import urlsplit, urlunsplit

import httpx

from backend import app_connections, app_oauth, app_requests, app_secrets, app_sources, audit, storage

CALLBACK_PATH = app_oauth.CALLBACK_PATH
MAX_OPEN = 64                 # 동시에 열린 로그인 — 넘으면 가장 오래된 것을 지운다
KEY_MAX = 16 * 1024
CLIENT_ID_MAX = 512
CLIENT_SECRET_MAX = 4096

# 사람이 보는 문장(영어, 값을 되비추지 않는다)
NOT_SIGNED_IN = "Sign-in failed"
REMOVED = "This connection was removed before sign-in finished"
NO_CONNECTION = "App connection not found"
WRONG_KIND = "This app does not sign in with a key"
NEEDS_CONFIGURATION = "Configure this app's required settings before signing in"

# 콜백 화면의 글 — 결과마다 고정이다(요청의 값 · 제공자의 글을 되비추지 않는다)
PAGES = {
    "connected": ("Signed in", "The app is connected. You can close this window and go back to Nabla."),
    "cancelled": ("Sign-in cancelled", REMOVED + ". Go back to Nabla to connect it again."),
    "denied": ("Sign-in cancelled", "Sign-in was cancelled at the provider. Go back to Nabla to try again."),
    "failed": ("Sign-in failed", "Sign-in did not finish. Go back to Nabla and try again."),
    "invalid": ("Sign-in link expired", "This sign-in link is no longer valid. Start sign-in again in Nabla."),
}

# 제공자가 콜백의 `error` 로 낼 수 있는 OAuth 코드 — 이 닫힌 목록의 낱말만 감사에 싣는다(RFC 6749 §4.1.2.1)
_PROVIDER_ERRORS = frozenset({"invalid_request", "unauthorized_client", "access_denied", "unsupported_response_type",
                              "invalid_scope", "server_error", "temporarily_unavailable"})


class SignInError(Exception):
    """로그인을 열거나 키를 넣을 수 없다 — 문장은 영어 한 줄(값 없음), `status` 는 HTTP 상태, `code` 는 감사 · 화면용 사유 코드다."""

    def __init__(self, message: str, status: int = 400, code: str = "failed"):
        super().__init__(message)
        self.status = status
        self.code = code


@dataclass(frozen=True)
class _Open:
    """열린 로그인 하나 — 서버 메모리에만. `pending` 의 verifier 는 비밀이다(repr 에 안 나온다)."""

    request_id: str
    agent_id: str
    app: str
    record_id: str
    generation: int
    session: str
    pending: app_oauth.PendingAuthorization = field(repr=False)


_LOCK = threading.Lock()
_OPEN: dict[str, _Open] = {}      # sha256(state) → 열린 로그인


def _http_client() -> Optional[httpx.Client]:
    """제공자에 보낼 HTTP 클라이언트 — None 이면 `app_oauth` 가 요청마다 만든다(리디렉트를 따라가지 않는다). 시험이 바꿔 끼운다."""
    return None


def _key(state: str) -> str:
    return hashlib.sha256(state.encode("utf-8")).hexdigest()


def _remember(entry: _Open) -> None:
    now = time.time()
    with _LOCK:
        for key, other in list(_OPEN.items()):
            # 만료된 것과 같은 요청의 앞 로그인은 지운다 — 요청 하나에 열린 로그인은 하나다
            if other.pending.expired(now) or other.request_id == entry.request_id:
                del _OPEN[key]
        while len(_OPEN) >= MAX_OPEN:
            del _OPEN[next(iter(_OPEN))]
        _OPEN[_key(entry.pending.state)] = entry


def _take(state: Any) -> Optional[_Open]:
    """`state` 의 열린 로그인을 꺼낸다(한 번만 — 두 번째 콜백은 없다). 모르는 · 지운 `state` 는 None."""
    if not isinstance(state, str) or not state or len(state) > 512:
        return None
    with _LOCK:
        entry = _OPEN.pop(_key(state), None)
    if entry is None or not entry.pending.matches_state(state):
        return None
    return entry


def forget(agent_id: str, app: str) -> int:
    """그 (에이전트, 앱)의 열린 로그인을 모두 지운다 — 끊기 · 지우기 · 거절이 부른다. 지운 수를 돌려준다."""
    with _LOCK:
        keys = [key for key, entry in _OPEN.items() if entry.agent_id == agent_id and entry.app == app]
        for key in keys:
            del _OPEN[key]
    return len(keys)


def _forget_request(request_id: str) -> None:
    with _LOCK:
        for key in [key for key, entry in _OPEN.items() if entry.request_id == request_id]:
            del _OPEN[key]


app_requests.on_closed(forget)


def open_count() -> int:
    """열린 로그인 수(시험 · 진단용)."""
    with _LOCK:
        return len(_OPEN)


# ── 감사 · 실패 ──────────────────────────────────────────────────────────────

def _audit_sign_in(agent_id: str, app: str, request_id: Optional[str], reason: str) -> None:
    detail = {"agent_id": agent_id, "app": app, "reason": reason}
    if request_id:
        detail["request"] = request_id
    audit.record("apps.sign_in", "App sign-in " + ("failed" if reason not in ("connected", "cancelled") else reason),
                 detail=detail, data_root=storage.root())


def _fail(entry_or_request: Any, code: str) -> None:
    """로그인이 끝나지 않았다 — 요청을 `failed` 로(사람이 다시 누를 수 있다) 바꾸고 감사 한 줄."""
    if isinstance(entry_or_request, _Open):
        request_id, agent_id, app = entry_or_request.request_id, entry_or_request.agent_id, entry_or_request.app
    else:
        request_id, agent_id, app = entry_or_request["id"], entry_or_request["agent_id"], entry_or_request["app"]
    app_requests.finish(request_id, app_requests.FAILED, code=code)
    _audit_sign_in(agent_id, app, request_id, code)


def _discard(entry: _Open, result: app_oauth.TokenResult, *, audited: bool) -> None:
    """받은 토큰을 버린다 — 키링에 쓰지 않고, 제공자 철회를 부르고(실패해도 버린다), 요청을 `cancelled` 로 닫는다."""
    try:
        app_oauth.revoke_result(result, http=_http_client())
    except Exception:  # noqa: BLE001 — 철회가 실패해도 토큰은 이미 버렸다
        pass
    app_requests.finish(entry.request_id, app_requests.CANCELLED, code="connection_closed")
    if not audited:
        _audit_sign_in(entry.agent_id, entry.app, entry.request_id, "cancelled")


# ── 범위 · 연결 ──────────────────────────────────────────────────────────────

def _catalog(app: str) -> dict[str, Any]:
    doc = app_sources.get(app)
    if not isinstance(doc, dict):
        raise SignInError(app_requests.UNKNOWN_APP, 404, "unknown_app")
    return doc


def read_scopes(app_doc: dict[str, Any]) -> list[str]:
    """읽기 호출이 낸 요청(`access: read`, 범위 `["read"]`)을 승인할 때 연결에 줄 범위 — 앱이 `read` 범위를 선언하면 그것 하나, 아니면
    카탈로그의 기본 범위(카탈로그는 기본을 읽기 범위로 둔다 — Slack 의 읽기 셋 · Google Drive 의 `drive.readonly`). 범위가 없는 앱은 빈 목록이다
    — 그런 앱의 읽기 전용은 범위가 아니라 호출마다의 다리가 정한다(§5.3). 읽기로만 붙는 앱(`reads_only`)은 청하는 범위가 모두 읽기라 늘 기본 범위다
    — `read` 하나로 줄이면 로그인을 이어 가는 `offline_access` 가 빠진다."""
    declared = list(app_doc.get("scopes") or [])
    narrow = "read" in declared and app_doc.get("reads_only") is not True
    return ["read"] if narrow else [s for s in app_doc.get("default_scopes") or [] if s in declared]


def connection_scopes(app_doc: dict[str, Any], request: dict[str, Any]) -> list[str]:
    """요청을 승인해 연결을 만들 때의 범위 — 읽기 요청은 `read_scopes`, 쓰기 요청은 요청이 적은 범위(카탈로그 안의 것만)."""
    if app_requests.access_of(request.get("access", app_requests.WRITE)) != app_requests.WRITE:
        return read_scopes(app_doc)
    declared = set(app_doc.get("scopes") or [])
    asked = [s for s in request.get("scopes") or [] if isinstance(s, str)]
    return [s for s in asked if s in declared] if asked else list(app_doc.get("default_scopes") or [])


def _connection(agent_id: str, app: str) -> dict[str, Any]:
    """그 에이전트의 연결 한 줄과 같은 저장본의 정체 · 세대 — 키링에 자격이 있는지까지 본 상태다."""
    found = app_connections.sign_in_snapshot(agent_id, app)
    if found is None:
        raise SignInError(NO_CONNECTION, 404, "no_connection")
    return found


def _resource_url(app_doc: dict[str, Any]) -> str:
    """OAuth 발견에 쓰는 서버 주소 — 카탈로그 서버 주소에서 질의 · 조각을 뗀 것(Supabase 의 `read_only` · `project_ref` 는 자원 id 가 아니다)."""
    url = (app_doc.get("server") or {}).get("url")
    if not isinstance(url, str) or not url.startswith("https://"):
        raise SignInError(NEEDS_CONFIGURATION, 409, "needs_configuration")
    parts = urlsplit(url)
    if re.search(r"[{}]", parts.path):
        raise SignInError(NEEDS_CONFIGURATION, 409, "needs_configuration")
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def _oauth_parameters(app_doc: dict[str, Any]) -> dict[str, str]:
    """제공자의 추가 인가 인자(Google 의 `access_type=offline` 따위) — 카탈로그의 것만, 글 값만."""
    extra = (app_doc.get("safety") or {}).get("oauth_parameters")
    if not isinstance(extra, dict):
        return {}
    return {k: v for k, v in extra.items() if isinstance(k, str) and isinstance(v, str)}


# ── 승인 → 로그인 열기 ───────────────────────────────────────────────────────

def _open_oauth(request: dict[str, Any], app_doc: dict[str, Any], connection: dict[str, Any], *,
                session: str, redirect_uri: str) -> str:
    agent_id, app = request["agent_id"], request["app"]
    # 범위를 읽은 뒤 세대를 다시 읽으면 앞 범위를 축소 후 세대에 묶을 수 있다. 시작 스냅샷만 쓴다.
    record_id, generation = connection["record_id"], connection["generation"]
    source = app_oauth.SOURCE_DCR if connection.get("credential") == "oauth_dcr" else app_oauth.SOURCE_APP
    http = _http_client()
    try:
        metadata = app_oauth.discover(_resource_url(app_doc), resource=(app_doc.get("server") or {}).get("resource"), http=http)
        if source == app_oauth.SOURCE_DCR:
            app_oauth.register(agent_id, app, metadata, redirect_uri=redirect_uri, http=http)
        pending = app_oauth.authorization_url(agent_id, app, metadata, redirect_uri=redirect_uri,
                                              scopes=list(connection.get("scopes") or []), client_source=source,
                                              extra_params=_oauth_parameters(app_doc))
    except app_oauth.OAuthError as exc:
        _fail(request, exc.code)
        raise SignInError(str(exc), 409 if exc.code in ("no_client", "registration_unsupported") else 502, exc.code) from None
    except ValueError:
        _fail(request, "bad_request")
        raise SignInError(NOT_SIGNED_IN, 400, "bad_request") from None
    _remember(_Open(request_id=request["id"], agent_id=agent_id, app=app, record_id=record_id, generation=generation,
                    session=str(session or "")[:8], pending=pending))
    return pending.url


def _sign_in_for(request: dict[str, Any], app_doc: dict[str, Any], *, session: str, redirect_uri: str) -> Optional[dict[str, Any]]:
    """승인된 요청의 로그인 — 화면이 열 창(`{kind: oauth, url}` · `key` · `client` · `values`) 또는 None(로그인할 것이 없어 이미 연결됐다).

    승인 · Apps 의 로그인이 연결을 켜면서 요청을 이미 `connected` 로 닫았으면(같은 잠금 안의 결정 — `app_connections.attach`) 열 것이 없다. 아래의
    `finish(CONNECTED)` 는 그 사이 다른 로그인이 연결을 끝낸 경우만 닫는다 — 이 길은 연결을 켜지 않는다."""
    if request.get("state") == app_requests.CONNECTED:
        return None
    connection = _connection(request["agent_id"], request["app"])
    if connection.get("state") == "connected" and connection.get("enabled"):
        app_requests.finish(request["id"], app_requests.CONNECTED)
        return None
    if connection.get("source") == "custom":
        return {"kind": "values"}
    credential = connection.get("credential")
    if credential == "none":
        app_requests.finish(request["id"], app_requests.CONNECTED)
        return None
    if credential == "bearer":
        return {"kind": "key"}
    if credential == "oauth_client" and app_oauth.app_client(request["app"]) is None:
        return {"kind": "client"}
    if credential in ("oauth_dcr", "oauth_client"):
        return {"kind": "oauth", "url": _open_oauth(request, app_doc, connection, session=session, redirect_uri=redirect_uri)}
    raise SignInError(NOT_SIGNED_IN, 409, "unsupported")


def _secrets_available() -> None:
    if not app_secrets.available():
        raise SignInError(app_secrets.UNAVAILABLE_MESSAGE, 503, "secure_storage_unavailable")


def approve(request_id: Any, *, session: str, redirect_uri: str) -> dict[str, Any]:
    """사람의 `Connect`(브라우저 세션만 — 라우트가 먼저 잰다) — `{"request": 요청, "sign_in": 창 | None}`.

    요청이 아직 승인할 수 있는지 먼저 보고(문장을 고르려는 것뿐이다), 그 에이전트에 앱을 더하거나 켠다(`attach` — 막힌 앱 · 닿지 않는 에이전트는
    여기서 거절되고 요청은 그대로다). 요청의 결정은 `attach` 가 연결 기록 잠금 안에서 연결 바꾸기와 함께 쓴다(`app_requests.approving`) — 첫
    확인 뒤에 Deny 가 이겼으면 연결을 바꾸지 않고 409 다(리뷰 e1296d9a 의 P1). 로그인할 것이 없으면 요청은 거기서 이미 `connected` 이고, 아니면
    `approved` 인 채 로그인을 연다."""
    request = app_requests.get(request_id)
    if request is None:
        raise SignInError(app_requests.NOT_FOUND, 404, "not_found")
    if request["state"] == app_requests.EXPIRED:
        raise SignInError(app_requests.EXPIRED_TEXT, 409, "expired")
    if request["state"] not in app_requests.APPROVABLE:
        raise SignInError(app_requests.DECIDED, 409, "decided")
    app_doc = _catalog(request["app"])
    if app_doc.get("credential") != "none":
        _secrets_available()
    try:
        app_connections.attach(request["agent_id"], request["app"], scopes=connection_scopes(app_doc, request),
                               request_id=request["id"], session=session)
    except app_requests.RequestError as exc:
        raise SignInError(str(exc), exc.status, "decided") from None
    except app_connections.AppError as exc:
        raise SignInError(str(exc), exc.status, "not_added") from None
    request = app_requests.get(request["id"]) or request
    sign_in = _sign_in_for(request, app_doc, session=session, redirect_uri=redirect_uri)
    return {"request": app_requests.get(request["id"]) or request, "sign_in": sign_in}


def start_for_connection(agent_id: str, app: str, *, session: str, redirect_uri: str) -> dict[str, Any]:
    """사람이 Apps(Installed · 앱 상세)에서 누른 `Sign in` — 요청 만들기와 승인이 한 동작이다(§3.3). 끊은 뒤 다시 누르면 새 세대로 연다.

    끊기(`close`)는 연결을 끄므로 꺼진 카탈로그 연결은 여기서 다시 켠다(`attach`) — 로그인을 누른 것이 켜는 뜻이고, 둘 다 넓히는 동작이라 같은 세션 문을 지난다.
    요청은 켠 뒤에 만들고 처음부터 결정된 꼴로 낸다 — 곧바로 쓸 수 있으면 `connected`, 로그인이 이어지면 `approved`(켰으면 `turned_on`). 사람의
    결정을 기다리는 틈이 없고, 로그인이 끝나기 전에 그 요청을 거절하면 켠 연결이 다시 꺼진다(`app_connections.deny_request`)."""
    connection = _connection(agent_id, app)
    if connection.get("source") == "custom":
        doc = app_requests.record_human(agent_id=agent_id, app=app, scopes=[], session=session)
        return {"request": doc, "sign_in": {"kind": "values"}}
    app_doc = _catalog(app)
    if app_doc.get("available") is False:
        raise SignInError(str(app_doc.get("unavailable_reason") or app_requests.UNAVAILABLE)[:200], 409, "unavailable")
    if connection.get("credential") != "none":
        _secrets_available()
    turned_on = False
    if not connection.get("enabled"):
        try:
            app_connections.attach(agent_id, app, scopes=list(connection.get("scopes") or []))
        except app_connections.AppError as exc:
            raise SignInError(str(exc), exc.status, "not_added") from None
        connection = _connection(agent_id, app)
        turned_on = True
    usable = bool(connection.get("enabled")) and (connection.get("state") == "connected" or connection.get("credential") == "none")
    doc = app_requests.record_human(agent_id=agent_id, app=app, scopes=list(connection.get("scopes") or []), session=session,
                                    connected=usable, turned_on=turned_on)
    sign_in = _sign_in_for(doc, app_doc, session=session, redirect_uri=redirect_uri)
    return {"request": app_requests.get(doc["id"]) or doc, "sign_in": sign_in}


def deny(request_id: Any, *, by: dict[str, Any], note: Any = "") -> dict[str, Any]:
    """사람의 `Deny` — 요청을 닫고 그 요청의 열린 로그인을 지운다(그 뒤 온 콜백은 거절된다). 결정은 승인 · 확정과 같은 잠금 순서를 지나고
    (`app_connections.deny_request` — 연결 기록 → 요청), 그 요청의 승인이 켠 연결은 로그인이 끝나기 전이면 다시 끈다."""
    try:
        request = app_requests.get(request_id)
        if request is None:
            raise app_requests.RequestError(app_requests.NOT_FOUND, 404)
        doc = app_connections.deny_request(request["agent_id"], request["app"], request["id"], by=by, note=note)
    except app_requests.RequestError as exc:
        raise SignInError(str(exc), exc.status, "decided") from None
    except app_connections.AppError as exc:
        raise SignInError(str(exc), exc.status, "not_closed") from None
    _forget_request(doc["id"])
    return doc


# ── 콜백 ─────────────────────────────────────────────────────────────────────

def _same_redirect(redirect_uri: str, host: Any, port: Any) -> bool:
    """콜백이 승인 때 정한 주소(`http://127.0.0.1:<포트>/…`)로 왔는가 — 다른 이름 · 다른 포트로 온 콜백은 받지 않는다."""
    parts = urlsplit(redirect_uri)
    return isinstance(host, str) and host.lower() == (parts.hostname or "") and port == parts.port


def complete(*, state: Any, code: Any, iss: Any, error: Any, host: Any, port: Any) -> str:
    """콜백 — 결과 이름(`PAGES` 의 열쇠)을 돌려준다. 값은 어디에도 되비추지 않는다.

    `state` 는 한 번만 쓴다(꺼내면 지운다). 승인 때의 리디렉트와 다른 주소 · 만료 · 제공자의 거절 · 교환 실패는 요청을 `failed` 로, 확정 전에
    요청이 닫혔거나 세대가 바뀌었으면 받은 토큰을 버리고 `cancelled` 로 닫는다."""
    entry = _take(state)
    if entry is None:
        return "invalid"
    if not _same_redirect(entry.pending.redirect_uri, host, port):
        _fail(entry, "redirect_mismatch")
        return "invalid"
    if error is not None:
        reason = error if isinstance(error, str) and error in _PROVIDER_ERRORS else "provider_error"
        _fail(entry, reason)
        return "denied" if reason == "access_denied" else "failed"
    if entry.pending.expired():
        _fail(entry, "state_expired")
        return "invalid"
    request = app_requests.get(entry.request_id)
    if request is None or request["state"] != app_requests.APPROVED:
        _audit_sign_in(entry.agent_id, entry.app, entry.request_id, "cancelled")
        return "cancelled"
    try:
        result = app_oauth.exchange(entry.pending, code=code, iss=iss if isinstance(iss, str) else None, http=_http_client())
    except app_oauth.OAuthError as exc:
        _fail(entry, exc.code)
        return "failed"
    except ValueError:
        _fail(entry, "bad_request")
        return "failed"
    # 확정 직전 — 그 사이 거절 · 끊기 · 지우기의 정리가 요청을 닫았으면 받은 토큰을 키링에 쓰지 않는다
    request = app_requests.get(entry.request_id)
    if request is None or request["state"] != app_requests.APPROVED:
        _discard(entry, result, audited=False)
        return "cancelled"
    try:
        app_connections.commit_secret(entry.agent_id, entry.app, app_secrets.FIELD_OAUTH_TOKENS, result.value,
                                      record_id=entry.record_id, generation=entry.generation, request_id=entry.request_id)
    except app_connections.RequestClosed:
        _discard(entry, result, audited=True)           # 바로 위 확인 뒤에 사람이 거절했다 — `commit_secret` 이 `apps.sign_in`(cancelled)을 남겼다
        return "cancelled"
    except Exception:  # noqa: BLE001 — 어떤 실패든 받은 토큰은 키링 밖에 남지 않게 버린다
        if _generation_moved(entry):
            _discard(entry, result, audited=True)       # `commit_secret` 이 `apps.sign_in`(cancelled)을 남겼다
            return "cancelled"
        try:
            app_oauth.revoke_result(result, http=_http_client())
        except Exception:  # noqa: BLE001
            pass
        _fail(entry, "commit_failed")
        return "failed"
    return "connected"                                  # `commit_secret` 이 같은 잠금 안에서 요청을 connected 로 닫았다


def _generation_moved(entry: _Open) -> bool:
    """로그인을 시작한 뒤 그 연결이 끊기거나 지워졌는가 — (record_id, 세대)가 바뀌었거나 연결 줄이 없다."""
    try:
        record = app_connections.read(entry.agent_id)
    except Exception:  # noqa: BLE001 — 기록을 못 읽으면 바뀐 것으로 친다(받은 토큰을 버리는 쪽)
        return True
    present = any(c.get("app") == entry.app for c in record.get("connections") or [])
    return (not present or record.get("record_id") != entry.record_id
            or (record.get("generations") or {}).get(entry.app, 0) != entry.generation)


# ── 키 · 정의 · client 넣기 ──────────────────────────────────────────────────

def _text_value(value: Any, limit: int, what: str) -> str:
    if not isinstance(value, str):
        raise SignInError(f"{what} must be text", 400, "bad_request")
    text = value.strip()
    if not text or len(text) > limit or any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise SignInError(f"Paste the {what} as one line of text", 400, "bad_request")
    return text


def _request_for(request_id: Any, agent_id: str, app: str) -> Optional[dict[str, Any]]:
    if request_id is None:
        return None
    doc = app_requests.get(request_id)
    if doc is None or doc.get("agent_id") != agent_id or doc.get("app") != app:
        raise SignInError(app_requests.NOT_FOUND, 404, "not_found")
    if doc["state"] != app_requests.APPROVED:
        raise SignInError(app_requests.DECIDED, 409, "decided")
    return doc


def enter_key(agent_id: str, app: str, body: Any, *, session: str) -> dict[str, Any]:
    """키 라우트(브라우저 세션만) — 본문은 셋 중 하나다. 값은 본문으로만 받고 응답 · 기록 · 감사 · 예외 문장에 싣지 않는다.

    - `{"value", "request_id"?}` — 키 · PAT(자격 종류 `bearer`). 확정은 `commit_secret`(시작할 때 쥔 세대로).
    - `{"server", "request_id"?}` — Custom 의 정의 전체를 다시 넣는다(`Enter values`). 확정은 같은 `commit_secret`.
    - `{"client_id", "client_secret"?}` — Slack · Google 의 사람이 만든 OAuth client 자격(앱마다 한 벌, `app_oauth.save_app_client`)."""
    if not isinstance(body, dict):
        raise SignInError("Send the key as a JSON object", 400, "bad_request")
    shapes = ({"value", "request_id"}, {"server", "request_id"}, {"client_id", "client_secret"})
    shape = next((s for s in shapes if set(body) <= s and set(body) & (s - {"request_id"})), None)
    if shape is None:
        raise SignInError("Send value, server, or client_id", 400, "bad_request")
    _secrets_available()
    record = app_connections.read(agent_id)
    connection = next((c for c in record["connections"] if c.get("app") == app), None)
    if connection is None:
        raise SignInError(NO_CONNECTION, 404, "no_connection")
    if "client_id" in shape:
        if connection.get("credential") != "oauth_client":
            raise SignInError("This app does not use your own sign-in client", 400, "bad_request")
        client_id = _text_value(body.get("client_id"), CLIENT_ID_MAX, "client ID")
        secret = body.get("client_secret")
        secret = None if secret in (None, "") else _text_value(secret, CLIENT_SECRET_MAX, "client secret")
        try:
            app_oauth.save_app_client(app, client_id=client_id, client_secret=secret)
        except (ValueError, TimeoutError):
            raise SignInError("Paste the client ID and secret from the app you created", 400, "bad_request") from None
        except app_secrets.SecureStorageUnavailable:
            raise SignInError(app_secrets.UNAVAILABLE_MESSAGE, 503, "secure_storage_unavailable") from None
        audit.record("apps.client", "App sign-in client saved", detail={"app": app, "agent_id": agent_id}, data_root=storage.root())
        return {"app": app, "client": "saved"}
    if "value" in shape:
        if connection.get("source") != "catalog" or connection.get("credential") != "bearer":
            raise SignInError(WRONG_KIND, 400, "bad_request")
        field_name, value = app_secrets.FIELD_BEARER, _text_value(body.get("value"), KEY_MAX, "key")
    else:
        if connection.get("source") != "custom" or not isinstance(body.get("server"), dict):
            raise SignInError("Only a Custom MCP takes its values again", 400, "bad_request")
        field_name = "definition"
        try:
            value = json.dumps(body["server"], ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError):
            raise SignInError("Invalid Custom MCP definition", 400, "bad_request") from None
    request = _request_for(body.get("request_id"), agent_id, app)
    record_id, generation = record["record_id"], record["generations"].get(app, 0)
    try:
        saved = app_connections.commit_secret(agent_id, app, field_name, value, record_id=record_id, generation=generation,
                                              request_id=None if request is None else request["id"])
    except app_connections.RequestClosed:
        raise SignInError(app_requests.DECIDED, 409, "decided") from None          # 그 사이 사람이 거절했다 — 키링에 쓰지 않았다
    except app_connections.AppError as exc:
        if exc.status == 409 and _moved(agent_id, app, record_id, generation):
            if request is not None:
                app_requests.finish(request["id"], app_requests.CANCELLED, code="connection_closed")
            raise SignInError(REMOVED, 409, "cancelled") from None
        raise SignInError(str(exc), exc.status, "bad_request") from None
    except app_secrets.SecureStorageUnavailable:
        raise SignInError(app_secrets.UNAVAILABLE_MESSAGE, 503, "secure_storage_unavailable") from None
    if request is not None:
        request = app_requests.get(request["id"]) or request      # `commit_secret` 이 같은 잠금 안에서 connected 로 닫았다
    return {**saved, "request": request}


def _moved(agent_id: str, app: str, record_id: str, generation: int) -> bool:
    try:
        record = app_connections.read(agent_id)
    except Exception:  # noqa: BLE001
        return True
    present = any(c.get("app") == app for c in record.get("connections") or [])
    return not present or record.get("record_id") != record_id or (record.get("generations") or {}).get(app, 0) != generation


def disconnect(agent_id: str, app: str) -> dict[str, Any]:
    """`Disconnect`(`require_human` — 좁히는 동작) — 백엔드 바탕의 `close` 하나를 지난다(세대 올리기 · 키링 지우기 · 철회). 열린 로그인 ·
    로그인 중인 요청의 정리는 `close` 가 잇는 `app_requests.closed` 가 한다."""
    try:
        return app_connections.close(agent_id, app)
    except app_connections.AppError as exc:
        raise SignInError(str(exc), exc.status, "not_closed") from None
