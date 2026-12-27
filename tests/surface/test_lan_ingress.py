"""사무실 LAN 파일럿 LP1 - **백엔드 층**의 LAN 거름(`backend/ingress.py` + `ApiAuth` + `auth_api`).

LAN 요청을 알아보는 입력은 둘이다 - 표식 머리 `X-Nabla-Ingress`(값을 안 본다)와 리스너의 출발 주소 `127.0.0.2`. 어느 하나만 있어도 LAN 요청이고, LAN 요청은 이 PC 의 자격을 하나도 받지 못한다
(이 단계의 LAN 은 화면과 401 뿐이다). 리스너가 함께 붙이는 `X-Forwarded-For`(주소 하나) · `X-Forwarded-Proto: https` 는 분류 입력이 아니라 기존 방어(자동 세션 · tailnet)를 보강하는 머리다 -
XFF 만 있고 표식 · 출발 주소가 없는 요청은 LAN 이 아니다(아래 대조 시험). 리스너 층의 같은 거절은 `tests/governance/test_lan_listener_config.py`(순수 함수)와
`test_lan_listener_e2e.py`(실제 `vite preview`)가 잰다 - 위조는 두 층이 따로 거절한다.

여기서는 실제 앱(`create_app()`)에 신호가 붙은 요청을 직접 보낸다. 모든 "자격이 아니다" 시험은 같은 자격이 루프백에서는 **통한다**는 대조를 곁들인다 - 자격이 고장 나서 401 인 것과 구분하려는 것이다.
`no_api_auth` 마커가 필수다(없으면 conftest 가 모든 요청에 시험용 Bearer 를 붙인다). 열쇠 · 토큰은 전부 시험 안에서 만든 가짜이고 데이터 뿌리는 tmp 의 `NABLA_ROOT` 하나다.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocket, WebSocketDisconnect

from _optional import needs

from backend import api_auth, audit, connection_keys, http_guard, ingress, static_ui, tasks
from backend.main import create_app

pytestmark = pytest.mark.no_api_auth
TOKEN = "nabla-test-api-token-0123456789abcdefghijklm"
LAN_ORIGIN = "https://lan-pc.test:5173"
LISTENER = ("127.0.0.2", 50000)            # 리스너가 백엔드로 나올 때의 TCP 상대
LOOPBACK = ("127.0.0.1", 50000)
BROWSER = {"Origin": "http://localhost:5173", "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}
TAILNET = {"Tailscale-User-Login": "owner@example.com", "X-Forwarded-For": "100.101.102.103", "X-Forwarded-Host": "my-pc.tailnet.ts.net:5173"}
STAMP = [("X-Nabla-Ingress", "lan"), ("X-Forwarded-For", "192.168.10.23"), ("X-Forwarded-Proto", "https")]
WS_URL = "ws://localhost:8000/api/lan-probe/stream"


def lan(*extra, origin: str | None = LAN_ORIGIN, stamp=STAMP) -> list[tuple[str, str]]:
    """리스너가 붙이는 신호 + (있다면) LAN Origin + 시험이 더하는 머리. 같은 이름을 두 번 줄 수 있게 목록이다."""
    headers = list(stamp)
    if origin is not None:
        headers.append(("Origin", origin))
    for item in extra:
        headers.extend(item.items() if isinstance(item, dict) else [item])
    return headers


def make_app(tmp_path, monkeypatch, *, ui: bool = False):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv(ingress.ORIGINS_ENV, LAN_ORIGIN)
    if ui:                                                     # 빌드된 화면을 붙인 앱 - `/` · `/assets/…` 가 루프백에서는 실제로 서야 "LAN 에서 404" 가 뜻을 가진다
        dist = tmp_path / "dist"
        (dist / "assets").mkdir(parents=True)
        (dist / "index.html").write_text("<!doctype html><title>screen</title>", encoding="utf-8")
        (dist / "assets" / "x.js").write_text("console.log('x')", encoding="utf-8")
        monkeypatch.setenv(static_ui.DIST_ENV, str(dist))
    # 운영은 `serve-backend.ps1` 이 LAN 출처를 `NABLA_ALLOWED_ORIGINS` 에 덧붙인다 - BrowserGuard · CORS · WS 가 같은 리스트 객체를 본다.
    origins = [*http_guard.ALLOWED_ORIGINS, LAN_ORIGIN]
    monkeypatch.setattr(http_guard, "ALLOWED_ORIGINS", origins)
    monkeypatch.setattr("backend.main.ALLOWED_ORIGINS", origins)
    app = create_app()
    app.add_api_route("/api/lan-probe", lambda: {"ok": True}, methods=["GET", "POST", "PUT", "DELETE"], include_in_schema=False)       # 문서에 싣지 않는다(경고 없이 /openapi.json 이 읽힌다)

    @app.websocket("/api/lan-probe/stream")
    async def stream(ws: WebSocket):
        await ws.accept()
        await ws.send_json({"ok": True})
        await ws.close()

    return app


@pytest.fixture
def app(tmp_path, monkeypatch):
    return make_app(tmp_path, monkeypatch)


@pytest.fixture
def ui_app(tmp_path, monkeypatch):
    return make_app(tmp_path, monkeypatch, ui=True)


SEEN: list[tuple[str, str | None]] = []          # `ingress.refusal` 이 요청 종류마다 돌려준 값
ACTED: list[tuple[str, str]] = []                # `ApiAuth._refuse` 가 실제로 닫은 것 - 거절 함수가 문장을 줘도 ApiAuth 가 무시하는 고장을 가린다


@pytest.fixture(autouse=True)
def refusal_spy(monkeypatch):
    """`ingress.refusal` 이 어느 요청 종류에 무엇을 돌려줬는지 적는다 - WS 거절은 어느 문이 닫았든 코드가 같은 1008 이라, **위조라서 닫았는지 자격이 없어서 닫았는지**는 이것으로만 구분된다."""
    SEEN.clear()
    ACTED.clear()
    original = ingress.refusal

    def spy(scope):
        why = original(scope)
        SEEN.append((scope["type"], why))
        return why

    monkeypatch.setattr(ingress, "refusal", spy)
    refuse = api_auth.ApiAuth._refuse

    async def acted(kind, scope, receive, send, detail, *args, **kwargs):
        # 진짜 `_refuse` 의 시그니처를 베끼지 않고 나머지 인자(`status` 와 키워드 전용 `refused` · `headers`)를 그대로 넘긴다 - 베낀 사본은
        # `_refuse` 에 인자가 늘 때마다 그 인자를 넘기는 거절에서 TypeError 로 터진다(#888 의 `headers=` 가 계정 세션 거절을 그렇게 깨뜨렸다)
        ACTED.append((kind, detail))
        await refuse(kind, scope, receive, send, detail, *args, **kwargs)

    monkeypatch.setattr(api_auth.ApiAuth, "_refuse", staticmethod(acted))


def client_for(app, peer=LISTENER, host="localhost:8000"):
    return TestClient(app, base_url=f"http://{host}", client=peer)


@pytest.fixture
def lan_client(app):
    with client_for(app) as client:
        yield client


@pytest.fixture
def loopback(app):
    with client_for(app, LOOPBACK) as client:
        yield client


def assert_refused_ws(client, headers, url=WS_URL, *, by=...):
    """WS handshake 가 accept 전에 닫힌다(1008) - 서버는 이것을 handshake 거절(403)로 내보낸다. `httpx.Headers` 라서 같은 이름을 두 줄 줄 수 있다.
    `by` 를 주면 **누가 닫았는지**도 잰다: 문장이면 `ingress.refusal` 이 그 문장으로 위조라서 닫은 것이고, `None` 이면 거절을 통과한 요청이 자격이 없어서 닫힌 것이다(코드는 둘 다 1008)."""
    before, acted_before = len(SEEN), len(ACTED)
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(url, headers=httpx.Headers(headers)):
            pass
    assert exc.value.code == 1008
    if by is not ...:
        assert SEEN[before:] == [("websocket", by)], SEEN[before:]
        assert ACTED[acted_before:] == ([("websocket", by)] if by else []), ACTED[acted_before:]                  # 거절 함수의 판정을 ApiAuth 가 실제로 따랐다(자격이 없어서 닫힌 경우는 따를 것이 없다)


# ── 신호 판정 ─────────────────────────────────────────────────────────────────────
def scope_of(headers=(), client=("203.0.113.9", 4000), scheme="http"):
    return {"type": "http", "scheme": scheme, "client": client, "headers": [(k.lower().encode(), v.encode()) for k, v in headers]}


@pytest.mark.parametrize("value", ["", "lan", "LAN", "0", "loopback", "anything at all", " "])
def test_lan_marker_any_value(app, value):
    """표식은 값을 보지 않는다 - 있으면 LAN 이다. 값으로 LAN 이 아닌 척할 수 없다."""
    assert ingress.is_lan(scope_of([("X-Nabla-Ingress", value)]))
    with client_for(app, LOOPBACK) as client:
        headers = lan(stamp=[("X-Nabla-Ingress", value), ("X-Forwarded-For", "192.168.10.23")])
        assert client.get("/api/lan-probe", headers=headers + [("Authorization", "Bearer " + TOKEN)]).status_code == 401
        assert client.get("/api/auth/status", headers=headers).json()["remote"] is True


@pytest.mark.parametrize("peer,expected", [
    (("127.0.0.2", 1), True), (("::ffff:127.0.0.2", 1), True),
    (("127.0.0.1", 1), False), (("127.0.0.3", 1), False), (("::1", 1), False), (("192.168.10.23", 1), False),
    (("testclient", 1), False), (None, False), ((), False),
])
def test_listener_source_address_is_a_classification_input(peer, expected):
    scope = {"type": "http", "client": peer, "headers": []}
    assert ingress.is_lan(scope) is expected


def test_no_signal_is_not_lan():
    assert not ingress.is_lan(scope_of([("Host", "localhost:8000"), ("Origin", "http://localhost:5173")], client=("127.0.0.1", 1)))


@pytest.mark.parametrize("scheme,headers,expected", [
    ("http", [], False), ("https", [], True), ("wss", [], True),
    ("http", [("X-Nabla-Ingress", "lan")], True), ("https", [("X-Nabla-Ingress", "lan")], True),
])
def test_lan_cookie_secure(scheme, headers, expected):
    """백엔드가 보는 scheme 은 리스너 뒤라 루프백 http 다 - LAN 표식이면 scheme 과 무관하게 `Secure` 다(LP2 가 첫 LAN 세션을 만든다)."""
    assert ingress.cookie_secure(scope_of(headers, client=("127.0.0.1", 1), scheme=scheme)) is expected


def test_lan_logout_cookie_is_secure_even_over_http(lan_client, loopback):
    secure = lan_client.post("/api/auth/logout", headers=lan())
    assert secure.status_code == 200 and "Secure" in secure.headers["set-cookie"] and "Max-Age=0" in secure.headers["set-cookie"]
    plain = loopback.post("/api/auth/logout")
    assert plain.status_code == 200 and "Secure" not in plain.headers["set-cookie"]


# ── 자격이 아니다 (루프백에서는 통하는 같은 자격이 LAN 에서는 401) ──────────────────────────────
def test_lan_bearer_token_401(app, lan_client, loopback):
    bearer = {"Authorization": "Bearer " + TOKEN}
    assert loopback.get("/api/lan-probe", headers=bearer).status_code == 200
    assert lan_client.get("/api/lan-probe", headers=lan(bearer)).status_code == 401
    assert lan_client.get("/api/auth/status", headers=lan(bearer)).json() == {"authenticated": False, "via": None, "remote": True}
    assert_refused_ws(lan_client, lan(bearer))


def test_lan_token_login_403(app, lan_client, loopback):
    """올바른 기계 토큰으로도 LAN 에서는 세션을 못 받는다. 실패 한도(10회)도 소모하지 않는다 - 기계 토큰을 두들길 입구가 아니다."""
    for _ in range(12):
        response = lan_client.post("/api/auth/login", json={"token": TOKEN}, headers=lan())
        assert response.status_code == 403 and response.json() == {"detail": ingress.SIGN_IN}
        assert "set-cookie" not in response.headers
    assert not app.state.api_auth.sessions_path.exists()
    assert loopback.post("/api/auth/login", json={"token": TOKEN}).status_code == 200           # 한도는 그대로다


def test_lan_bootstrap_forged_browser_headers_403(app, lan_client, loopback):
    """§2.2 의 0 - 비브라우저 클라이언트가 지어 붙인 루프백 Origin · Fetch Metadata 로는 전권 세션을 받지 못한다(리스너 뒤라 TCP 상대는 루프백이다)."""
    forged = lan_client.post("/api/auth/bootstrap", headers=lan(BROWSER, origin=None))
    assert forged.status_code == 403 and forged.json() == {"detail": ingress.ORIGIN_REFUSED}
    # 리스너가 통과시킬 모양(LAN 출처 + 브라우저 머리)이어도 라우트가 닫는다
    honest = lan_client.post("/api/auth/bootstrap", headers=lan({"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}))
    assert honest.status_code == 403 and honest.json() == {"detail": ingress.SIGN_IN}
    # 표식만 있고 아무 것도 지어 붙이지 않은 요청, 표식 없이 지어 붙인 루프백 요청의 대조
    for headers in (lan(BROWSER, stamp=[("X-Nabla-Ingress", "lan"), ("X-Forwarded-For", "192.168.10.23")], origin=None),
                    lan(BROWSER, stamp=[("X-Nabla-Ingress", "lan")], origin=None)):
        assert lan_client.post("/api/auth/bootstrap", headers=headers).status_code == 403
    assert "set-cookie" not in forged.headers and "set-cookie" not in honest.headers
    assert not app.state.api_auth.sessions_path.exists()
    assert loopback.post("/api/auth/bootstrap", headers=BROWSER).status_code == 200


@pytest.mark.parametrize("local_ui", [True, False])
def test_lan_session_cookie_401(app, lan_client, loopback, local_ui):
    """루프백에서 받은 세션(`local_ui` 자동 로그인이든 토큰 로그인이든)은 LAN 에서 자격이 아니다 - LP2 전에는 LAN 에 세션이 없다."""
    store = app.state.api_auth
    if local_ui:
        assert loopback.post("/api/auth/bootstrap", headers=BROWSER).status_code == 200
    else:
        assert loopback.post("/api/auth/login", json={"token": TOKEN}).status_code == 200
    cookie = {"Cookie": f"{store.cookie_name}={loopback.cookies.get(store.cookie_name)}"}
    assert loopback.get("/api/lan-probe").status_code == 200
    before = store.sessions_path.read_bytes()
    assert client_for(app, LOOPBACK).get("/api/lan-probe", headers=cookie).status_code == 200
    assert lan_client.get("/api/lan-probe", headers=lan(cookie)).status_code == 401
    assert lan_client.get("/api/auth/status", headers=lan(cookie)).json()["authenticated"] is False
    assert_refused_ws(lan_client, lan(cookie))
    assert lan_client.post("/api/auth/logout", headers=lan(cookie)).status_code == 200
    assert loopback.get("/api/lan-probe").status_code == 200                       # LAN 의 로그아웃이 이 PC 의 세션을 폐기하지 못한다
    assert store.sessions_path.read_bytes().count(b"\"created\"") == before.count(b"\"created\"")


def test_lan_tailnet_headers_are_refused_and_never_trusted(app, lan_client, monkeypatch):
    """`NABLA_TRUST_TAILSCALE=1` 이어도 LAN 요청은 tailnet 신원을 받지 못한다. 문이 둘이다: (1) `Tailscale-*` 머리는 표식 요청에서 403, (2) 그 거절이 빠졌다고 해도 tailnet 판정을 건너뛴다."""
    monkeypatch.setenv(api_auth.TAILNET_ENV, "1")
    with client_for(app, LOOPBACK) as loopback:
        assert loopback.get("/api/lan-probe", headers=TAILNET).status_code == 200            # 대조: 켜진 설치에서 tailnet 은 통한다
    assert lan_client.get("/api/lan-probe", headers=lan(TAILNET)).status_code == 403
    assert lan_client.get("/api/auth/status", headers=lan(TAILNET)).status_code == 403
    assert_refused_ws(lan_client, lan(TAILNET), by=ingress.FORWARD_REFUSED)
    monkeypatch.setattr(ingress, "refusal", lambda scope: None)                               # 문 (1) 이 고장 났다고 치자
    stamp = [("X-Nabla-Ingress", "lan"), ("X-Forwarded-For", "100.101.102.103"), ("X-Forwarded-Proto", "https")]
    only = lan({"Tailscale-User-Login": "owner@example.com"}, stamp=stamp)
    assert lan_client.get("/api/lan-probe", headers=only).status_code == 401
    assert lan_client.get("/api/auth/status", headers=only).json()["authenticated"] is False
    assert_refused_ws(lan_client, only)


def test_xff_alone_without_marker_cannot_bootstrap_or_use_tailnet(app, monkeypatch):
    """XFF 의 보강 쪽 - 표식 판정이 빠진 길이 있어도 리스너가 붙인 XFF 가 `local_ui_verdict` · `tailnet_login` 을 막는다(표식 · 출발 주소 없이 XFF 만 있는 루프백 요청). 분류 쪽은 바로 아래 대조 시험이다."""
    monkeypatch.setenv(api_auth.TAILNET_ENV, "1")
    xff = {"X-Forwarded-For": "192.168.10.23", "X-Forwarded-Proto": "https"}
    with client_for(app, LOOPBACK) as client:
        assert client.post("/api/auth/bootstrap", headers={**BROWSER, **xff}).status_code == 403
        assert client.get("/api/lan-probe", headers={**xff, "Tailscale-User-Login": "owner@example.com"}).status_code == 401


def test_xff_and_proto_alone_do_not_classify_a_request_as_lan(app):
    """XFF · proto 는 LAN 을 알아보는 **입력이 아니다**(입력은 표식과 출발 주소 둘뿐) - 위 시험의 보강일 뿐이다. 표식 · 출발 주소 없이 XFF 만 있는 요청은 LAN 이 아니라 D162 · D180 이 늘 다뤄 온
    원격 요청이라, 유효한 기계 토큰이 지금처럼 통한다(모든 XFF 를 LAN 으로 바꾸면 tailnet 경로가 깨진다). 이것은 LAN 의 공격 경로가 아니다 - 리스너를 거치지 않고 8000 에 닿는 LAN 길은 없다(루프백 바인드).
    같은 머리에 표식이나 출발 주소가 더해지는 순간 같은 토큰이 자격이 아니게 되는 대조까지 잰다."""
    xff = [("X-Forwarded-For", "192.168.10.23"), ("X-Forwarded-Proto", "https")]
    bearer = ("Authorization", "Bearer " + TOKEN)
    assert not ingress.is_lan(scope_of(xff, client=LOOPBACK))
    with client_for(app, LOOPBACK) as client:
        assert client.get("/api/lan-probe", headers=[*xff, bearer]).status_code == 200
        assert client.get("/api/auth/status", headers=[*xff, bearer]).json() == {"authenticated": True, "via": "token"}      # `remote` 칸이 없다 - LAN 이 아니다
        assert client.get("/api/lan-probe", headers=[("X-Nabla-Ingress", "lan"), *xff, bearer]).status_code == 401          # 표식 하나가 더해지면 LAN
    with client_for(app, LISTENER) as client:
        assert client.get("/api/lan-probe", headers=[*xff, bearer]).status_code == 403                                        # 출발 주소가 더해지면 LAN(표식이 없으니 거절)


def test_lan_approval_memory_connection_keys_refused(app, loopback, lan_client, monkeypatch):
    """승인 키 · 기억 키 · 연결 열쇠는 이 PC 안의 에이전트의 것이다 - LAN 에서는 자격이 아니고, 열쇠 갈래의 본문 버퍼(`_read_body`)도 돌지 않는다."""
    manager = app.state.manager
    approval = {"X-Nabla-Approval-Key": manager.approvals.issue_key("run-one", "bound-node", agent="bound-agent", iteration=1)}
    memory = {"X-Nabla-Memory-Key": manager.memory_keys.issue(run_id="r1", agent_id="claude", task_ids=["run:r1"], session_id="run:r1/w", node="w")}
    tasks.put_connection("conn-a", {"kind": "local", "service": "claude", "can": {}, "allow": {"agents": [], "teams": []}})
    connection = {connection_keys.HEADER: connection_keys.issue("conn-a")["key"]}
    cases = [("POST", "/api/approvals", approval), ("GET", "/api/memory/search", memory), ("POST", "/api/memory/session/mcp", memory),
             ("GET", "/api/connections/conn-a", connection),
             ("POST", "/api/tasks", connection),
             ("POST", "/api/connections/conn-a/teams/t1/run-requests", connection)]         # D472 가 연 실행 요청 길 - 이 열쇠 문도 LAN 에서는 닿지 않는다
    reads = []
    original = api_auth._read_body

    async def spy(receive, limit):
        reads.append(limit)
        return await original(receive, limit)

    monkeypatch.setattr(api_auth, "_read_body", spy)
    for method, path, key in cases:
        assert loopback.request(method, path, headers=key, json={}).status_code != 401, path          # 대조: 루프백에서는 열쇠가 자격이다
    assert reads, "the connection-key body buffer should run for a loopback key request"
    reads.clear()
    for method, path, key in cases:
        assert lan_client.request(method, path, headers=lan(key), json={}).status_code == 401, path
    assert reads == []


def test_lan_terminal_hook_key_is_not_a_credential(app, lan_client, loopback, monkeypatch):
    """`POST /api/terminals/{sid}/turn` 은 라우트가 자기 열쇠(`X-Nabla-Hook-Key`)를 보는 면제 입구다 - LAN 요청에서는 그 열쇠도 자격이 아니다."""
    from backend.terminal import session as term

    stub = SimpleNamespace(hook_key="hook-key-for-this-test", set_turn=lambda state: None, info=lambda: {"id": "t1"})
    monkeypatch.setattr(term.registry, "get", lambda sid: stub)
    key = {"X-Nabla-Hook-Key": stub.hook_key}
    assert loopback.post("/api/terminals/t1/turn", headers=key, json={"state": "start"}).status_code == 200
    assert lan_client.post("/api/terminals/t1/turn", headers=lan(key), json={"state": "start"}).status_code == 401


@needs("backend.mcp")          # Apps 라우트는 MCP 가 있는 설치에만 실린다(D663) - 없는 설치에는 이 입구 자체가 없다
def test_lan_app_sign_in_callback_is_not_an_exempt_entrance(app, lan_client, loopback, monkeypatch):
    """`GET /api/apps/oauth/callback`(Apps — agent-apps-gallery PRD §6.2)은 라우트가 서버 메모리의 `state` 만 보는 면제 입구다 - 루프백에서는 자격 없이 라우트에 닿고
    (모르는 `state` 라 고정 글의 400), LAN 요청에서는 면제가 없어 라우트에 닿기 전에 401 이다. 라우트가 정말 불리지 않았는지 호출 센서로 잰다."""
    from backend import app_sign_in

    calls = []
    real = app_sign_in.complete
    monkeypatch.setattr(app_sign_in, "complete", lambda **kwargs: calls.append(kwargs) or real(**kwargs))
    params = {"state": "not-a-real-state", "code": "c"}
    reached = loopback.get("/api/apps/oauth/callback", params=params)
    assert reached.status_code == 400 and "no longer valid" in reached.text and len(calls) == 1
    refused = lan_client.get("/api/apps/oauth/callback", params=params, headers=lan(origin=None))
    assert refused.status_code == 401 and len(calls) == 1


def test_lan_websocket_refused(app, lan_client, loopback):
    store = app.state.api_auth
    assert loopback.post("/api/auth/bootstrap", headers=BROWSER).status_code == 200
    cookie = {"Cookie": f"{store.cookie_name}={loopback.cookies.get(store.cookie_name)}", "Origin": "http://localhost:5173"}
    with client_for(app, LOOPBACK) as other:
        with other.websocket_connect(WS_URL, headers=cookie) as ws:                           # 대조: 같은 쿠키가 루프백 WS 에서는 통한다
            assert ws.receive_json() == {"ok": True}
    assert_refused_ws(lan_client, lan({"Cookie": cookie["Cookie"]}), by=None)                 # 거절을 통과했고 자격이 없어서 닫힌다
    assert_refused_ws(lan_client, lan(), by=None)
    assert_refused_ws(lan_client, lan({"Authorization": "Bearer " + TOKEN}), by=None)


# ── 위조는 거절한다 (지우고 계속하지 않는다) ─────────────────────────────────────────────────────
@pytest.mark.parametrize("origin", [
    "http://localhost:5173", "http://127.0.0.1:5173",              # 루프백 dev 출처 - BrowserGuard 는 통과시키지만 LAN 표식 요청은 거절한다
    "https://lan-pc.test:5174", "https://lan-pc.test", "http://lan-pc.test:5173", "https://LAN-PC.test:5173",
    "https://lan-pc.test:5173/", "null", "https://lan-pc.test:5173 ", "https://evil.example:5173",
])
def test_lan_foreign_origin_403(app, lan_client, origin):
    response = lan_client.get("/api/lan-probe", headers=lan(origin=origin))
    assert response.status_code == 403
    assert_refused_ws(lan_client, lan(origin=origin), by=ingress.ORIGIN_REFUSED)              # WS 는 가드가 Host 만 보므로 모든 출처가 이 거름까지 온다
    if origin in http_guard.ALLOWED_ORIGINS:                                                   # HTTP 는 가드가 먼저 막는 출처의 본문이 가드의 것이다
        assert response.json() == {"detail": ingress.ORIGIN_REFUSED}


@pytest.mark.parametrize("second", [LAN_ORIGIN, "https://evil.example:5173"])
def test_lan_duplicate_origin_403(app, lan_client, second):
    """Origin 이 둘이면 둘 다 허용 출처여도 위조의 흔적이다(`lan()` 이 하나를 이미 붙인다)."""
    headers = lan(("Origin", second))
    assert [name for name, _ in headers].count("Origin") == 2
    response = lan_client.get("/api/lan-probe", headers=headers)
    assert response.status_code == 403 and response.json() == {"detail": ingress.ORIGIN_REFUSED}
    assert_refused_ws(lan_client, headers, by=ingress.ORIGIN_REFUSED)


def test_lan_origin_is_read_per_request_and_empty_setting_refuses_every_origin(app, lan_client, monkeypatch):
    assert lan_client.get("/api/lan-probe", headers=lan()).status_code == 401                 # LAN 출처 → 거절이 아니라 자격 없음
    monkeypatch.setenv(ingress.ORIGINS_ENV, "")
    assert lan_client.get("/api/lan-probe", headers=lan()).status_code == 403
    # 운영은 두 목록(`NABLA_ALLOWED_ORIGINS` 의 BrowserGuard · `NABLA_LAN_ORIGINS` 의 백엔드 거름)을 같은 값에서 채운다 - 시험도 가드의 목록에 같이 넣어 이 거름만 잰다
    http_guard.ALLOWED_ORIGINS.extend(["https://other.test:5173", "http://lan-pc.test:5173"])
    monkeypatch.setenv(ingress.ORIGINS_ENV, "http://lan-pc.test:5173, https://OTHER.test:5173/")      # https 만, 끝의 '/' 와 대소문자는 접는다
    assert lan_client.get("/api/lan-probe", headers=lan(origin="https://other.test:5173")).status_code == 401
    refused = lan_client.get("/api/lan-probe", headers=lan(origin="http://lan-pc.test:5173"))
    assert refused.status_code == 403 and refused.json() == {"detail": ingress.ORIGIN_REFUSED}
    assert lan_client.get("/api/lan-probe", headers=lan(origin=None)).status_code == 401              # Origin 없는 같은 출처 GET 은 거절이 아니다


@pytest.mark.parametrize("stamp", [
    [("X-Nabla-Ingress", "lan"), ("X-Forwarded-For", "100.64.0.5, 192.168.10.23")],               # 여러 값
    [("X-Nabla-Ingress", "lan"), ("X-Forwarded-For", "192.168.10.23"), ("X-Forwarded-For", "10.0.0.1")],   # 두 줄
    [("X-Nabla-Ingress", "lan")],                                                                # 없음
    [("X-Nabla-Ingress", "lan"), ("X-Forwarded-For", "")],
    [("X-Nabla-Ingress", "lan"), ("X-Forwarded-For", "not-an-address")],
    [("X-Nabla-Ingress", "lan"), ("X-Forwarded-For", "192.168.10.23:4000")],
    [("X-Nabla-Ingress", "lan"), ("X-Forwarded-For", "192.168.10.23"), ("X-Forwarded-Proto", "http")],
    [("X-Nabla-Ingress", "lan"), ("X-Forwarded-For", "192.168.10.23"), ("X-Forwarded-Proto", "https"), ("X-Forwarded-Proto", "https")],
    [("X-Nabla-Ingress", "lan"), ("X-Nabla-Ingress", "lan"), ("X-Forwarded-For", "192.168.10.23")],     # 표식이 둘
])
def test_lan_malformed_stamp_403(app, lan_client, stamp):
    """리스너는 XFF 를 LAN 클라이언트 주소 하나로, proto 를 https 하나로, 표식을 하나로만 붙인다 - 다른 모양은 리스너가 만든 요청이 아니다."""
    assert lan_client.get("/api/lan-probe", headers=lan(stamp=stamp)).status_code == 403
    assert_refused_ws(lan_client, lan(stamp=stamp), by=ingress.FORWARD_REFUSED)


def test_lan_multiple_xff_403(app, lan_client):
    response = lan_client.get("/api/lan-probe", headers=lan(stamp=[("X-Nabla-Ingress", "lan"), ("X-Forwarded-For", "100.64.0.5, 192.168.10.23")]))
    assert response.status_code == 403 and response.json() == {"detail": ingress.FORWARD_REFUSED}


@pytest.mark.parametrize("address", ["192.168.10.23", "10.0.0.7", "2001:db8::1", "fe80::1", "::ffff:192.168.10.23"])
def test_lan_single_address_xff_passes_the_refusal(app, lan_client, address):
    stamp = [("X-Nabla-Ingress", "lan"), ("X-Forwarded-For", address), ("X-Forwarded-Proto", "https")]
    assert lan_client.get("/api/lan-probe", headers=lan(stamp=stamp)).status_code == 401           # 거절이 아니라 자격 없음


FORWARDING_HEADERS = ["X-Forwarded-Host", "X-Forwarded-Port", "X-Forwarded-Server", "X-Forwarded-Prefix", "Forwarded", "X-Real-IP", "Via",
                      "Tailscale-User-Login", "Tailscale-User-Name", "Tailscale-Funnel-Request", "CF-Connecting-IP", "CF-Ray",
                      "CF-Visitor", "X-Original-Host", "X-Original-URL", "ngrok-skip-browser-warning", "Ngrok-Trace-Id"]


@pytest.mark.parametrize("name", FORWARDING_HEADERS)
@pytest.mark.parametrize("value", ["", "1.2.3.4"])
def test_lan_forwarding_and_identity_headers_403(app, lan_client, name, value):
    """클라이언트가 보낸 전달 · 신원 머리는 값이 비어 있어도 거절이다(HTTP 403 · WS handshake 거절). 표식 요청에서 리스너가 붙이는 세 머리 말고는 올 수 없다."""
    headers = lan((name, value), {"Authorization": "Bearer " + TOKEN})
    response = lan_client.get("/api/lan-probe", headers=headers)
    assert response.status_code == 403 and response.json() == {"detail": ingress.FORWARD_REFUSED}
    assert_refused_ws(lan_client, headers, by=ingress.FORWARD_REFUSED)


@pytest.mark.parametrize("host", ["evil.invalid", "evil.invalid:8000", "lan-pc.test:5173", "10.0.0.5:8000"])
def test_lan_spoofed_host_403(app, lan_client, host):
    """Host 허용목록(BrowserGuard)은 신호와 무관하게 먼저 본다 - LAN 표식이 붙어도 낯선 Host 는 HTTP 403, WS handshake 거절이다."""
    assert lan_client.get("/api/lan-probe", headers=lan({"Host": host})).status_code == 403
    assert_refused_ws(lan_client, lan({"Host": host}))


def test_lan_credential_header_names_are_not_forwarding_spoofs(app, lan_client):
    """승인 키 · 기억 키 · 연결 열쇠 · 훅 열쇠 이름은 *자격* 머리다 - 거절(403)이 아니라 건너뛰어 401 로 끝난다(위 `…keys_refused` 가 값이 든 경우를 잰다)."""
    for name in ("X-Nabla-Approval-Key", "X-Nabla-Memory-Key", "X-Nabla-Connection-Key", "X-Nabla-Hook-Key", "X-Nabla-Anything"):
        assert lan_client.get("/api/lan-probe", headers=lan((name, "made-up"))).status_code == 401


# ── 출발 주소만 있는 요청 / 표식만 있는 요청 ─────────────────────────────────────────────────────
def test_listener_source_address_without_marker_is_refused_not_trusted(app):
    """출발 주소(127.0.0.2)만 있고 표식이 없으면 리스너가 표시하다 만 요청이다 - 루프백으로 믿지 않고 거절한다."""
    with client_for(app, LISTENER) as client:
        response = client.get("/api/lan-probe", headers={"Authorization": "Bearer " + TOKEN})
        assert response.status_code == 403 and response.json() == {"detail": ingress.FORWARD_REFUSED}
        assert client.post("/api/auth/bootstrap", headers=BROWSER).status_code == 403
        assert client.get("/health").status_code == 404
    with client_for(app, ("::ffff:127.0.0.2", 50000)) as mapped:
        assert mapped.get("/api/lan-probe", headers={"Authorization": "Bearer " + TOKEN}).status_code == 403


def test_other_loopback_addresses_are_ordinary_loopback(app):
    with client_for(app, ("127.0.0.3", 50000)) as client:
        assert client.get("/api/lan-probe", headers={"Authorization": "Bearer " + TOKEN}).status_code == 200


def test_marker_from_any_peer_is_lan(app):
    for peer in (LOOPBACK, ("192.168.10.23", 50000), ("::1", 50000)):
        with client_for(app, peer) as client:
            assert client.get("/api/lan-probe", headers=lan({"Authorization": "Bearer " + TOKEN})).status_code == 401


@pytest.mark.parametrize("path", ["/health", "/", "/index.html", "/assets/x.js"])
def test_lan_marker_sees_nothing_outside_api(ui_app, path):
    """리스너는 `/api` 밖을 넘기지 않고 백엔드도 같은 선을 긋는다 - 인증 없는 `/health`(데이터 뿌리 · pid · 커밋)와 붙인 화면 파일이 LAN 표식 요청에는 서지 않는다.
    화면을 붙인 앱에서 재므로(`NABLA_UI_DIST`) 루프백에서는 같은 경로가 **서는** 것이 대조이고, 안 붙인 앱은 어차피 404 라 아무것도 증명하지 못한다."""
    with client_for(ui_app, LOOPBACK) as loopback, client_for(ui_app) as lan_client:
        assert loopback.get(path).status_code == 200
        response = lan_client.get(path, headers=lan())
        assert response.status_code == 404 and response.json() == {"detail": "Not Found"}


def test_lan_marker_gets_a_plain_404_for_a_path_that_does_not_exist_either(lan_client):
    response = lan_client.get("/mcp", headers=lan())
    assert response.status_code == 404 and response.json() == {"detail": "Not Found"}


@pytest.mark.parametrize("path", ["/openapi.json", "/docs", "/redoc"])
def test_lan_marker_cannot_read_the_api_documents(app, lan_client, loopback, path):
    """자격 없이 401 인 것은 이 PR 전에도 그랬다 - 시험은 **유효한 토큰을 든 LAN 요청**이 문서를 못 읽는지를 잰다(루프백에서는 같은 토큰으로 읽힌다)."""
    token = {"Authorization": "Bearer " + TOKEN}
    assert loopback.get(path, headers=token).status_code == 200                               # 대조
    assert lan_client.get(path, headers=lan(token)).status_code == 401
    assert lan_client.get(path, headers=lan()).status_code == 401


# ── LAN 요청은 상태를 쓰지 않는다 ──────────────────────────────────────────────────────────────
def test_lan_requests_leave_no_session_and_no_audit_row(app, lan_client):
    store = app.state.api_auth
    for _ in range(3):
        lan_client.post("/api/auth/login", json={"token": TOKEN}, headers=lan())
        lan_client.post("/api/auth/bootstrap", headers=lan(BROWSER, origin=None))
        lan_client.get("/api/lan-probe", headers=lan({"Authorization": "Bearer " + TOKEN}))
        lan_client.get("/api/auth/status", headers=lan())
        lan_client.post("/api/auth/logout", headers=lan())
    assert not store.sessions_path.exists()
    assert audit.read(data_root=store.root) == []


# ── 루프백 단독 사용은 바뀌지 않는다 ─────────────────────────────────────────────────────────────
def test_loopback_unchanged(app, loopback, monkeypatch):
    """표식 · 출발 주소가 없는 요청은 지금과 같다 - 자동 로그인 · 토큰 로그인 · Bearer · tailnet · 상태 모양 · 쿠키."""
    assert loopback.get("/api/auth/status").json() == {"authenticated": False, "via": None}            # `remote` 칸이 생기지 않는다
    assert loopback.get("/health").status_code == 200
    assert loopback.get("/api/lan-probe").status_code == 401
    boot = loopback.post("/api/auth/bootstrap", headers=BROWSER)
    assert boot.status_code == 200 and "Secure" not in boot.headers["set-cookie"]
    assert loopback.get("/api/auth/status").json() == {"authenticated": True, "via": "session"}
    assert loopback.get("/api/lan-probe").status_code == 200
    loopback.cookies.clear()
    login = loopback.post("/api/auth/login", json={"token": TOKEN})
    assert login.status_code == 200 and "Secure" not in login.headers["set-cookie"]
    assert loopback.get("/api/lan-probe", headers={"Authorization": "Bearer " + TOKEN}).status_code == 200
    monkeypatch.setenv(api_auth.TAILNET_ENV, "1")
    loopback.cookies.clear()
    assert loopback.get("/api/auth/status", headers=TAILNET).json() == {"authenticated": True, "via": "tailnet"}
    assert loopback.get("/api/lan-probe", headers=TAILNET).status_code == 200
    with loopback.websocket_connect(WS_URL, headers=TAILNET) as ws:
        assert ws.receive_json() == {"ok": True}


def test_refusal_helper_is_pure_and_names_no_value():
    """거절 문장은 고정 영어이고 요청의 값을 되비추지 않는다."""
    scope = scope_of([("X-Nabla-Ingress", "lan"), ("X-Forwarded-For", "192.168.10.23"), ("Via", "secret-proxy-name")])
    assert ingress.refusal(scope) == ingress.FORWARD_REFUSED and "secret-proxy-name" not in ingress.refusal(scope)
    assert ingress.refusal(scope_of([("X-Nabla-Ingress", "lan"), ("X-Forwarded-For", "192.168.10.23")])) is None
    assert json.dumps([ingress.SIGN_IN, ingress.ORIGIN_REFUSED, ingress.FORWARD_REFUSED]).isascii()
    # 사용자에게 보이는 문장은 원문 그대로 잠근다(상수끼리만 비교하면 문장이 망가져도 시험이 따라간다) - 리스너의 같은 문장은 별도 시험이 이 상수와 같은지 잰다
    assert (ingress.SIGN_IN, ingress.ORIGIN_REFUSED, ingress.FORWARD_REFUSED, ingress.NOT_FOUND) == (
        "Sign in with your Nabla account on this network", "Origin not allowed on this network", "Forwarded headers are not allowed", "Not Found")


# ── LP2(D482) - tailnet 모드의 보조 신호 · 공개 출처 · 원격 쓰기의 Origin ─────────────────────────────────────
PUBLIC = "https://pc.example.ts.net"
LOGIN = "X-Nabla-Tailnet-Login"


@pytest.fixture
def lan_origin_env(monkeypatch):
    """`app` 없이 `ingress.refusal` 만 재는 시험의 허용 출처 - `make_app` 이 앱 시험에 심는 값과 같다."""
    monkeypatch.setenv(ingress.ORIGINS_ENV, LAN_ORIGIN)


def lan_scope(*extra, method="GET", origin=LAN_ORIGIN):
    """`ingress.refusal` 에 먹이는 순수 scope - 리스너가 붙이는 신호 셋 + (있다면) Origin + 시험이 더하는 머리."""
    headers = [(name.lower().encode(), value.encode()) for name, value in lan(*extra, origin=origin)]
    return {"type": "http", "method": method, "client": LISTENER, "scheme": "http", "headers": headers}


@pytest.mark.parametrize("value", ["owner@example.test", "x", "a" * 320, "UPPER lower 12345 !@#$%^&*()", "한".encode("utf-8").decode("latin-1")])
def test_one_tailnet_login_header_is_accepted_when_it_is_printable_ascii_up_to_320(lan_origin_env, value):
    if not value.isascii():
        assert ingress.refusal(lan_scope((LOGIN, value))) == ingress.FORWARD_REFUSED        # latin-1 로 풀린 UTF-8 바이트 - 출력 가능한 ASCII 가 아니다
        return
    assert ingress.refusal(lan_scope((LOGIN, value))) is None
    assert ingress.advisory_login(lan_scope((LOGIN, value))) == value


@pytest.mark.parametrize("headers", [
    [(LOGIN, "a@b.example"), (LOGIN, "a@b.example")],                       # 둘 - 같은 값이어도 위조의 흔적이다
    [(LOGIN, "a@b.example"), (LOGIN, "c@d.example")],
    [(LOGIN, "")],                                                          # 빈 값
    [(LOGIN, "a" * 321)],                                                   # 320자 초과
    [(LOGIN, "tab\there")], [(LOGIN, "bell\x07here")], [(LOGIN, "del\x7fhere")],      # 제어 문자
    [(LOGIN, "café@example.test".encode("utf-8").decode("latin-1"))],              # 비 ASCII
])
def test_a_duplicate_or_misshapen_tailnet_login_is_refused_not_ignored(lan_origin_env, headers):
    assert ingress.refusal(lan_scope(*headers)) == ingress.FORWARD_REFUSED
    assert ingress.advisory_login(lan_scope(*headers)) is None


def test_the_tailnet_login_is_refused_over_http_and_websocket_when_misshapen(app, lan_client):
    bad = [(LOGIN, "a@b.example"), (LOGIN, "c@d.example")]
    assert lan_client.get("/api/lan-probe", headers=lan(*bad)).status_code == 403
    assert_refused_ws(lan_client, lan(*bad), by=ingress.FORWARD_REFUSED)
    assert lan_client.get("/api/lan-probe", headers=lan((LOGIN, "a@b.example"))).status_code == 401           # 한 번이고 모양이 맞으면 거절이 아니라 자격 없음


def test_the_advisory_login_is_read_only_from_the_exact_header(app):
    assert ingress.advisory_login(lan_scope()) is None and ingress.advisory_login(lan_scope(("X-Nabla-Tailnet-Login-Extra", "x"))) is None
    assert ingress.advisory_login(lan_scope(("Tailscale-User-Login", "x"))) is None             # 원래 머리는 리스너가 지우고 백엔드는 받지도 않는다(`refusal` 이 403)
    assert ingress.refusal(lan_scope(("Tailscale-User-Login", "x"))) == ingress.FORWARD_REFUSED


def test_the_tailnet_login_never_authenticates_or_changes_the_credential_outcome(app, lan_client, loopback, monkeypatch):
    """어떤 값이든(기계 토큰 · 세션 · owner 메일을 닮은 값 포함) 이 머리는 자격을 만들지 않는다 - 있든 없든 같은 요청이 같은 답을 받는다. D180 이 켜져 있어도 같다."""
    monkeypatch.setenv(api_auth.TAILNET_ENV, "1")
    monkeypatch.setenv(api_auth.TAILNET_USERS_ENV, "owner@example.test")
    for value in ("owner@example.test", "someone@example.test", "x"):
        with_header = lan((LOGIN, value))
        assert lan_client.get("/api/lan-probe", headers=with_header).status_code == 401
        assert lan_client.get("/api/auth/status", headers=with_header).json() == {"authenticated": False, "via": None, "remote": True}
        assert lan_client.get("/api/lan-probe", headers=lan((LOGIN, value), {"Authorization": "Bearer " + TOKEN})).status_code == 401
        assert_refused_ws(lan_client, with_header, by=None)
        assert lan_client.post("/api/auth/login", json={"token": TOKEN}, headers=with_header).status_code == 403
    assert loopback.get("/api/lan-probe", headers={LOGIN: "owner@example.test"}).status_code == 401           # 표식 없는 루프백 요청에서는 이 머리가 아무 뜻이 없다


def test_the_public_origin_is_an_allowed_origin_only_in_its_exact_https_form(app, lan_client, monkeypatch):
    monkeypatch.setenv(ingress.PUBLIC_ORIGIN_ENV, PUBLIC + "/")                                  # 끝 슬래시와 대소문자는 접는다
    assert ingress.public_origin() == PUBLIC and PUBLIC in ingress.lan_origins() and LAN_ORIGIN in ingress.lan_origins()
    http_guard.ALLOWED_ORIGINS.append(PUBLIC)                                                    # 운영은 `serve-backend.ps1` 이 같은 값을 허용 출처에도 덧붙인다
    assert lan_client.get("/api/lan-probe", headers=lan(origin=PUBLIC)).status_code == 401       # 거절이 아니라 자격 없음
    assert lan_client.get("/api/lan-probe", headers=lan(origin=PUBLIC.upper())).status_code == 403    # 브라우저가 보내는 Origin 은 정확히 같아야 한다
    for bad in ("http://pc.example.ts.net", "https://pc.example.ts.net:8443", "https://pc.example.ts.net/app", "https://user@pc.example.ts.net",
                "https://pc.example.ts.net?x=1", "ftp://pc.example.ts.net", "pc.example.ts.net", "https://", "https://bad_label.ts.net", "", "   "):
        monkeypatch.setenv(ingress.PUBLIC_ORIGIN_ENV, bad)
        assert ingress.public_origin() == "" and PUBLIC not in ingress.lan_origins(), bad
    monkeypatch.delenv(ingress.PUBLIC_ORIGIN_ENV)
    assert ingress.public_origin() == "" and ingress.lan_origins() == {LAN_ORIGIN}
    assert lan_client.get("/api/lan-probe", headers=lan(origin=PUBLIC)).status_code == 403            # 설정이 없으면 공개 출처도 받지 않는다


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_a_remote_write_needs_an_origin(app, lan_client, method):
    """브라우저는 같은 출처 POST 에도 Origin 을 싣는다 - 없는 쓰기는 리스너를 거치지 않은 도구의 것이라 거절한다. 읽기는 Origin 이 없어도 된다."""
    refused = lan_client.request(method, "/api/lan-probe", headers=lan(origin=None), json={})
    assert refused.status_code == 403 and refused.json() == {"detail": ingress.ORIGIN_REFUSED}
    assert lan_client.request(method, "/api/lan-probe", headers=lan(), json={}).status_code == 401       # Origin 이 있으면 거절이 아니라 자격 없음
    assert ingress.refusal(lan_scope(method=method, origin=None)) == ingress.ORIGIN_REFUSED
    assert ingress.refusal(lan_scope(method=method)) is None


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS"])
def test_a_remote_read_or_preflight_needs_no_origin(app, lan_client, method):
    assert ingress.refusal(lan_scope(method=method, origin=None)) is None
    assert lan_client.request(method, "/api/lan-probe", headers=lan(origin=None)).status_code != 403


def test_a_websocket_handshake_is_judged_by_the_origin_it_carries_not_by_a_method(lan_origin_env):
    scope = {**lan_scope(origin=None), "type": "websocket"}
    scope.pop("method")
    assert ingress.refusal(scope) is None                                                         # Origin 이 있다면 허용 출처여야 한다는 LP1 의 규칙은 그대로, 없다고 새로 거절하지는 않는다


@pytest.mark.parametrize("name,value,expected", [
    ("X-Forwarded-For", "203.0.113.9", True), ("Via", "1.1 proxy", True), ("Forwarded", "for=1.2.3.4", True), ("X-Real-IP", "1.2.3.4", True),
    ("CF-Ray", "abc", True), ("CF-Connecting-IP", "1.2.3.4", True), ("Tailscale-User-Login", "x", True), ("tailscale-funnel-request", "?1", True),
    ("ngrok-trace-id", "x", True), ("X-Original-URL", "/x", True), ("X-Forwarded-Prefix", "/x", True),
    ("Authorization", "Bearer x", False), ("Cookie", "a=b", False), ("Origin", "http://localhost:5173", False), ("X-Nabla-Tailnet-Login", "x", False),
])
def test_forwarded_trace_uses_the_shared_proxy_trace_lists(name, value, expected):
    assert ingress.forwarded_trace(scope_of([(name, value)])) is expected
    assert not ingress.forwarded_trace(scope_of([]))
