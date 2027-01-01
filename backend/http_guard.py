"""브라우저발 요청 차단(D117) — Host 허용목록과 교차 출처 요청 거절.

이 가드는 자격 검사보다 먼저 Host·Origin 을 본다. Origin 없는 CLI·curl 은 여기서는 통과하고, 다음 ApiAuth 가
토큰·세션을 검사한다. 여기서 막는 것은 "사용자의 브라우저가 남의 페이지에 조종당하는 것" 두 갈래다.

- **DNS rebinding** — 공격자 도메인이 127.0.0.1 로 다시 풀리면 그 페이지는 같은 출처로 로컬 API 를 읽고 쓴다.
  브라우저는 그때 **공격자 도메인 이름**을 Host 로 보내므로 Host 허용목록이 막는다. vite 프록시는 `changeOrigin`
  으로 Host 를 대상(`localhost:8000`)으로 바꿔 보내므로 프런트 경유 요청은 루프백 이름으로 온다.
- **CSRF** — multipart·본문 없는 POST 는 CORS preflight 없이 서버에 닿고 실행된다(CORS 는 응답 읽기만 막는다).
  Origin 이 허용목록 밖이면 거절한다. Origin 을 안 붙이는 브라우저 하위 요청(img·script 의 no-cors GET)은
  Fetch Metadata(`Sec-Fetch-Site: cross-site`)로 가린다 — GET 도 서브프로세스·외부 요청을 띄우는 자리가 있다.

Origin 목록은 CORS·WebSocket 과 **같은 리스트 객체**를 받는다(이 모듈의 `ALLOWED_ORIGINS` — main 이 다시 내보낸다).
목록이 갈라지면 한쪽만 잠긴 구멍이 생긴다. Host 허용목록은 루프백 이름 셋 + `NABLA_ALLOWED_HOSTS`(쉼표 구분, 포트는
무시)다 — 환경변수는 요청마다 읽는다(테스트·운영이 기동 뒤에 바꿀 수 있게).

**계정 로그인(LP2, D482) · 앱 로그인 · 플랜 로그인의 콜백은 최상위 문서 이동만 예외다.** 외부 OAuth 서버에서 돌아오는 이동은 `Sec-Fetch-Site: cross-site` 이고 Origin 이 없어서 위 두 번째 갈래에 걸린다. 그래서
`GET /api/auth/callback` · `GET /api/apps/oauth/callback` · `GET /api/plan/callback` 정확히 세 경로만, `Sec-Fetch-Mode: navigate` 이고 `Sec-Fetch-Dest: document` 일 때(Fetch Metadata 가 아예 없는 요청은 원래 통과한다) cross-site 거절을 건너뛴다.
`fetch`/`img`/`script`/`iframe` 같은 하위 요청은 여전히 막힌다. 콜백은 흐름 쿠키 · `state` 를 그대로 검사한다. Host·Origin 검사도 유지한다. 원격 MCP 의 동의 화면은 이 PC 의 화면이 아니라
게이트웨이의 공개 이름에 있다(D553, `mcp_oauth_consent`) - 이 가드의 예외가 아니다.

**사무실 LAN 리스너(LP1)** 뒤에서도 이 가드는 그대로다. LAN 의 Origin(`https://<PC 이름>:5173`)은 `NABLA_ALLOWED_ORIGINS` 로 들어오고(`serve-backend.ps1` 이 `NABLA_LAN_ORIGINS` 를
덧붙인다), 리스너의 `changeOrigin` 이 Host 를 루프백 이름으로 바꾸므로 Host 허용목록도 통과한다. LAN 요청을 루프백 요청과 가르는 것은 이 가드가 아니라 `backend/ingress.py` 의
신호이고, 그 요청이 받을 수 있는 자격(없음)은 `ApiAuth` 가 정한다. 이 모듈의 전달 · 프록시 흔적 목록(`FORWARD_HEADERS` · `FORWARD_PREFIXES`)은 `ingress.refusal` 이 같은 것을 쓴다.
"""
from __future__ import annotations

import json
import ipaddress
import os
import re
from typing import Any, Awaitable, Callable, Iterable
from urllib.parse import urlsplit

# dev 프런트 오리진. 데스크톱 셸은 `NABLA_DEV_ORIGINS=0` 으로 이 둘을 뺀다(D146) — env 의 출처는 더하기만 하므로, 빼지 않으면
# 사용자가 다른 프로젝트의 vite dev 서버를 5173 에 띄웠을 때 그 페이지가 설치본 백엔드에 쓰기와 터미널 WS 로 닿는다.
DEV_ORIGINS = ("http://localhost:5173", "http://127.0.0.1:5173")
DEV_ORIGINS_ENV = "NABLA_DEV_ORIGINS"


def _initial_origins(environ=os.environ) -> list[str]:
    """출처 목록의 처음 모양 — 기본 dev 출처(끌 수 있다) + `NABLA_ALLOWED_ORIGINS`(원격 접속 · 데스크톱 셸, 콤마 구분).

    목록에 없으면 화면은 뜨는데 실행 이벤트 WS 가 조용히 끊긴다(runs_api · terminal/api 의 origin 검사).
    예: NABLA_ALLOWED_ORIGINS="http://<host>:5173,http://<host>.<tailnet>.ts.net:5173"
    """
    dev = [] if (environ.get(DEV_ORIGINS_ENV) or "").strip() == "0" else list(DEV_ORIGINS)
    return dev + [o.strip() for o in (environ.get("NABLA_ALLOWED_ORIGINS") or "").split(",") if o.strip()]


# CORS 와 WebSocket 과 이 가드가 **같은 리스트 객체**를 쓴다 — import 때 한 번 만든다.
# 둘이 갈라지면 한쪽만 잠긴 구멍이 생기는데, 실제로 그랬다(CORS 만 있고 WS 는 무방비).
ALLOWED_ORIGINS = _initial_origins()

HOSTS_ENV = "NABLA_ALLOWED_HOSTS"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
# 브라우저가 preflight 에 쓰는 메서드 — CORS 미들웨어가 판정하도록 넘긴다(거절해도 응답은 어차피 못 읽는다).
_PASS_METHODS = frozenset({"OPTIONS"})
# 부작용이 있는 읽기(2차 감사 V2-S-9) — 파일 시스템·SMB(`/api/folders` 에 UNC 경로), 외부 호스트로 나가는 요청
# (custom 프로바이더의 모델 목록), CLI 실행(`/api/usage` 의 새로고침), 이 기계의 CLI 스캔, 이 기계의 자격 경로
# (`/api/settings/usage-accounts`). 브라우저가 보낸 것이면
# 같은 출처(`same-origin`)나 주소창(`none`)만 받는다 — `same-site`(같은 루프백의 다른 포트 페이지, Origin 없는
# 하위 요청)도 여기서는 거절한다. Fetch Metadata 가 없는 요청(CLI·curl·옛 브라우저)은 예전처럼 통과한다.
SENSITIVE_PATHS = (
    re.compile(r"^/api/folders(?:/.*)?$"),
    re.compile(r"^/api/registry/providers/[^/]+/models$"),
    re.compile(r"^/api/usage$"),
    re.compile(r"^/api/registry/roster/scan$"),
    re.compile(r"^/api/agent-catalog$"),
    re.compile(r"^/api/registry/roster/statuses$"),
    re.compile(r"^/api/registry/roster/[^/]+/status$"),
    re.compile(r"^/api/settings/usage-accounts$"),
    re.compile(r"^/api/projects/sources$"),
    re.compile(r"^/api/projects/github/repositories$"),
)
_SAME_ORIGIN_ONLY = frozenset({"same-origin", "none"})
# 계정 로그인 콜백(D482)의 경로는 로그인 흐름도 공유한다.
CALLBACK_PATH = "/api/auth/callback"
# 앱 로그인의 루프백 콜백(Apps — agent-apps-gallery PRD §6.2). 제공자 페이지가 이 주소로 돌려보내는 탐색은 늘 `Sec-Fetch-Site: cross-site` 다 —
# 라우트는 서버 메모리의 `state`(한 번 쓰기 · 10 분)로만 확인하고 값을 되비추지 않는다.
SIGN_IN_CALLBACK = "/api/apps/oauth/callback"
# Nabla 계정으로 Pro 를 여는 로그인(D664, `tenancy_account`)의 루프백 콜백 - Supabase 가 시스템 브라우저를 이 주소로 돌려보내는 탐색도 `cross-site` 다.
# 라우트는 서버 메모리의 공개 표지(한 번 쓰기 · 10 분)로만 흐름을 찾고 값을 되비추지 않는다.
PLAN_SIGN_IN_CALLBACK = "/api/plan/callback"
# 교차 사이트 거름의 예외는 이 정확한 경로들의 최상위 문서 탐색(`oauth_document_navigation` — GET · `navigate` · `document`) 하나뿐이다.
# Host 허용목록 · Origin 검사는 그대로 걸리고, img · script · iframe 같은 하위 요청과 Fetch Metadata 가 빠진 교차 사이트 요청은 막힌다.
_OAUTH_DOCUMENT_PATHS = frozenset({CALLBACK_PATH, SIGN_IN_CALLBACK, PLAN_SIGN_IN_CALLBACK})

# HTTP 프록시·터널이 앞에 붙었다는 흔적 — 자동 세션(`local_ui_verdict`)과 loopback MCP 전송(`backend/mcp/http_transport.py`)이 **같은 목록**을
# 본다(전송이 새 목록을 짓지 않는다). 이름은 소문자이고, 접두는 `startswith` 로 맞춘다. 값이 비어 있어도 흔적이다.
FORWARD_HEADERS = frozenset({"x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "forwarded", "x-real-ip",
                             "cf-connecting-ip", "cf-ray", "via"})
FORWARD_PREFIXES = ("ngrok-", "tailscale-", "x-original-", "x-forwarded-")

Scope = dict[str, Any]
Receive = Callable[[], Awaitable[dict[str, Any]]]
Send = Callable[[dict[str, Any]], Awaitable[None]]


def host_name(value: str) -> str:
    """Host 헤더 → 소문자 호스트 이름(포트·끝 점 제거). `[::1]:8000` → `::1`."""
    v = (value or "").strip().lower()
    if v.startswith("["):
        end = v.find("]")
        return v[1:end] if end > 0 else ""
    if v.count(":") == 1:
        v = v.split(":", 1)[0]
    return v.rstrip(".")


def allowed_hosts() -> set[str]:
    extra = {host_name(h) for h in (os.environ.get(HOSTS_ENV) or "").split(",") if h.strip()}
    return set(LOOPBACK_HOSTS) | {h for h in extra if h}


def transport_verdict(scope: dict, headers) -> str | None:
    """전송 경계 — 요청이 이 PC 의 루프백에서 곧바로 서버 포트로 왔는가. 프록시 흔적(머리 이름), 중복 Host·Origin, 루프백이 아닌 상대,
    루프백 이름이 아니거나 서버 포트와 다른 Host 를 거절한다. 브라우저 조건(Origin·Fetch Metadata·세션)은 여기서 보지 않는다 —
    그것은 `local_ui_verdict`(자동 세션)와 `BrowserGuard`·`ApiAuth` 가 본다. Origin 을 안 싣는 Bearer 호출(데스크톱 셸·stdio MCP)도 이 문은 지난다."""
    for name in headers:
        name = name.lower()
        if name in FORWARD_HEADERS or name.startswith(FORWARD_PREFIXES):
            return "Direct local browser required"
    # 중복 Host·Origin 은 프록시와 앱이 서로 다른 값을 고를 수 있으므로 자격을 발급하지 않는다.
    names = [name.lower() for name, _ in scope.get("headers", [])]
    if names.count(b"host") > 1 or names.count(b"origin") > 1:
        return "Local browser required"
    try:
        peer = (scope.get("client") or ("",))[0]
        if not ipaddress.ip_address(peer).is_loopback:
            return "Local browser required"
    except ValueError:
        return "Local browser required"
    host = headers.get("host", "")
    authority = re.fullmatch(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::([0-9]{1,5}))?", host, re.IGNORECASE)
    server = scope.get("server")
    port = int(authority.group(1)) if authority and authority.group(1) else (443 if scope.get("scheme") in {"https", "wss"} else 80)
    if not authority or not server or port != server[1]:
        return "Local browser required"
    return None


def local_ui_verdict(scope: dict, headers, *, bootstrap: bool = False) -> str | None:
    """자동 세션은 실제 루프백 상대·서버 포트·로컬 UI 만 받으며 프록시 흔적은 거절한다."""
    why = transport_verdict(scope, headers)
    if why is not None:
        return why
    origin = headers.get("origin")
    required = bootstrap or scope.get("type") == "websocket" or scope.get("method") not in {"GET", "HEAD", "OPTIONS"}
    if required and not origin:
        return "Local UI Origin required"
    if origin is not None:
        try:
            local = urlsplit(origin).hostname in LOOPBACK_HOSTS
        except ValueError:
            local = False
        if not local or origin not in ALLOWED_ORIGINS:
            return "Local UI Origin required"
    site = headers.get("sec-fetch-site")
    if (bootstrap or site is not None) and site != "same-origin":
        return "Same-origin browser request required"
    if bootstrap and (headers.get("sec-fetch-mode") != "cors" or headers.get("sec-fetch-dest") != "empty"):
        return "Browser fetch required"
    return None


def tailnet_ui_verdict(scope: dict, headers) -> str | None:
    """신뢰된 tailnet 요청(D180)이 자동 세션을 받을 때의 브라우저 조건. 전송 경계(루프백 상대 · 신원 머리 하나 · tailnet 주소 · Funnel 과 다른 프록시 흔적 없음)는 `api_auth.tailnet_login` 이
    이미 쟀다. 여기서는 `local_ui_verdict` 의 bootstrap 과 같은 브라우저 fetch 모양(하나뿐인 Host · Origin, 허용 목록의 Origin, 같은 출처, CORS fetch)을 보되 루프백 Origin 은 요구하지 않는다 -
    화면이 tailnet 주소에서 열리기 때문이다. 머리만 실은 tailnet 클라이언트가 한 번의 POST 로 켜진 승인까지 지나는 세션을 얻지 못하게 하는 문이다."""
    names = [name.lower() for name, _ in scope.get("headers", [])]
    if names.count(b"host") > 1 or names.count(b"origin") > 1:
        return "Browser request required"
    origin = headers.get("origin")
    if not origin or origin not in ALLOWED_ORIGINS:
        return "Allowed UI Origin required"
    if headers.get("sec-fetch-site") != "same-origin":
        return "Same-origin browser request required"
    if headers.get("sec-fetch-mode") != "cors" or headers.get("sec-fetch-dest") != "empty":
        return "Browser fetch required"
    return None


def sensitive(path: str) -> bool:
    return any(rx.match(path or "") for rx in SENSITIVE_PATHS)


def oauth_document_navigation(*, method: str, path: str, fetch_mode: str | None, fetch_dest: str | None) -> bool:
    """OAuth 콜백(계정 로그인 · 앱 로그인)의 정확한 GET 경로에 대한 최상위 문서 이동만 허용한다."""
    return (method == "GET" and path in _OAUTH_DOCUMENT_PATHS and (fetch_mode or "").strip().lower() == "navigate"
            and (fetch_dest or "").strip().lower() == "document")


def verdict(*, method: str, host: str | None, origin: str | None, fetch_site: str | None,
            allowed_origins: Iterable[str], path: str = "", fetch_mode: str | None = None,
            fetch_dest: str | None = None) -> str | None:
    """거절 사유(표시 문자열) 또는 None(통과). 순수 함수 — 미들웨어와 테스트가 같은 판정을 본다."""
    if host is None or host_name(host) not in allowed_hosts():
        return "Host not allowed"
    if method in _PASS_METHODS:
        return None
    site = (fetch_site or "").strip().lower()
    if site and sensitive(path) and site not in _SAME_ORIGIN_ONLY:
        return "Cross-site request blocked"
    if origin is not None:
        return None if origin in allowed_origins else "Cross-origin request blocked"
    if site == "cross-site" and not oauth_document_navigation(method=method, path=path, fetch_mode=fetch_mode, fetch_dest=fetch_dest):
        return "Cross-site request blocked"
    return None


# ── WebSocket 끝맺음 — run 스트림·터미널 스트림이 같이 쓴다 ────────────────────────
# 상대가 먼저 떠난 연결에 보내면 uvicorn 은 `ClientDisconnected`(OSError 의 하위)를 내고, Starlette 는 연결 중이면 그것을
# `WebSocketDisconnect(1006)` 로 바꾸고, 이미 닫은 뒤의 send 는 RuntimeError 다. 셋 다 "클라이언트가 떠났다" 는 정상 종료다 —
# 예전엔 finally 의 close 가 RuntimeError 만 삼켜 앞의 둘이 "Exception in ASGI application" 으로 찍혔다(프런트 e2e 서버 로그).
def ws_disconnect_errors() -> tuple[type[BaseException], ...]:
    from starlette.websockets import WebSocketDisconnect

    return (WebSocketDisconnect, OSError)


def ws_gone(ws: Any) -> bool:
    """이 연결에 더 보낼 수 없는가 — 우리가 닫았거나(`application_state`) 상대가 닫았다(`client_state`)."""
    from starlette.websockets import WebSocketState

    return WebSocketState.DISCONNECTED in (ws.application_state, ws.client_state)


async def ws_close_quietly(ws: Any, code: int = 1000) -> None:
    """닫는다 — 상대가 이미 떠났으면 조용히. 받은 쪽이 끊김을 알렸으면 close 를 보내지 않는다(ASGI 규약)."""
    if ws_gone(ws):
        return
    try:
        await ws.close(code=code)
    except (*ws_disconnect_errors(), RuntimeError):
        pass


class BrowserGuard:
    """순수 ASGI 미들웨어 — http 와 websocket 둘 다 본다(WebSocket 의 Origin 은 라우트가 accept 전에 따로 본다)."""

    def __init__(self, app: Callable[..., Awaitable[None]], *, allowed_origins: list[str]):
        self.app = app
        self.allowed_origins = allowed_origins        # 리스트 객체 그대로 — main 이 늘리면 여기도 본다

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        kind = scope.get("type")
        if kind not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers: dict[str, str] = {}
        for k, v in scope.get("headers") or []:
            headers.setdefault(k.decode("latin-1").lower(), v.decode("latin-1"))
        if kind == "websocket":
            host = headers.get("host")
            if host is None or host_name(host) not in allowed_hosts():
                # accept 전에 닫으면 서버가 핸드셰이크를 403 으로 거절한다(ASGI websocket 규약)
                msg = await receive()
                if msg.get("type") == "websocket.connect":
                    await send({"type": "websocket.close", "code": 1008})
                return
            await self.app(scope, receive, send)
            return
        why = verdict(method=str(scope.get("method") or "GET").upper(), host=headers.get("host"),
                      origin=headers.get("origin"), fetch_site=headers.get("sec-fetch-site"),
                      allowed_origins=self.allowed_origins, path=str(scope.get("path") or ""),
                      fetch_mode=headers.get("sec-fetch-mode"), fetch_dest=headers.get("sec-fetch-dest"))
        if why is None:
            await self.app(scope, receive, send)
            return
        body = json.dumps({"detail": why}).encode("utf-8")
        await send({"type": "http.response.start", "status": 403,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode("ascii"))]})
        await send({"type": "http.response.body", "body": body})
