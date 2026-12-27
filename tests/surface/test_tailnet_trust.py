"""opt-in tailnet 신원 신뢰(D180) — 켬/끔, 로그인 제한, 루프백 상대, 헤더 모양, WS, Host·Origin 과 require_human, tailnet 브라우저 세션."""
from __future__ import annotations

import json

import pytest
from fastapi import Request
from starlette.testclient import TestClient
from starlette.websockets import WebSocket, WebSocketDisconnect

from backend import api_auth, approval_policy, atomic_io, audit, http_guard
from backend.main import create_app
from backend.terminal.api import login_denied

pytestmark = pytest.mark.no_api_auth
TOKEN = "nabla-test-api-token-0123456789abcdefghijklm"
# tailscale serve → vite(changeOrigin) → backend 에서 실측한 모양: 기기의 tailnet 주소 하나와 로그인.
TAILNET = {"Tailscale-User-Login": "owner@example.com", "X-Forwarded-For": "100.101.102.103",
           "X-Forwarded-Host": "my-pc.tailnet.ts.net:5173"}
OTHER = {**TAILNET, "Tailscale-User-Login": "other@example.com"}
# 브라우저 fetch 의 Sec-Fetch 머리(`tests/_team_world.py` 의 같은 값) - 코어 시험이 팀 도우미를 부르지 않게 여기 둔다(C2-21)
SAME_ORIGIN_FETCH = {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}
# 그 화면의 출처 - 운영에서는 `NABLA_ALLOWED_ORIGINS` 에 등록한다(D180). 브라우저의 fetch 는 같은 출처 · CORS 모양이다.
TAILNET_ORIGIN = "https://my-pc.tailnet.ts.net:5173"
BROWSER = {"Origin": TAILNET_ORIGIN, **SAME_ORIGIN_FETCH}
WHOAMI = "ws://localhost:8000/api/tailnet-probe/whoami"


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv(api_auth.TAILNET_ENV, "1")
    monkeypatch.delenv(api_auth.TAILNET_USERS_ENV, raising=False)
    # BrowserGuard · CORS · WS 가 같은 리스트 객체를 본다 - 앱을 만들기 전에 tailnet 출처를 더한다.
    origins = [*http_guard.ALLOWED_ORIGINS, TAILNET_ORIGIN]
    monkeypatch.setattr(http_guard, "ALLOWED_ORIGINS", origins)
    monkeypatch.setattr("backend.main.ALLOWED_ORIGINS", origins)
    app = create_app()
    app.add_api_route("/api/tailnet-probe", lambda: {"ok": True}, methods=["GET", "POST"])

    @app.post("/api/tailnet-human-probe")
    def human(request: Request):
        return {"by": api_auth.require_human(request)["by"]}

    @app.post("/api/tailnet-session-probe")
    def session_only(request: Request):
        api_auth.require_session(request)
        return {"ok": True}

    @app.get("/api/tailnet-login-terminal-probe")
    def login_terminal(request: Request):
        return {"denied": login_denied(request.scope, request.headers)}

    @app.websocket("/api/tailnet-probe/stream")
    async def stream(ws: WebSocket):
        await ws.accept()
        await ws.send_json({"ok": True})
        await ws.close()

    @app.websocket("/api/tailnet-probe/whoami")
    async def whoami(ws: WebSocket):
        await ws.accept()
        auth = (ws.scope.get("state") or {}).get("nabla_auth") or {}
        await ws.send_json({"kind": auth.get("kind"), "tailnet": auth.get("tailnet")})
        await ws.close()

    return app


def client_for(app, peer="127.0.0.1", host="localhost:8000"):
    return TestClient(app, base_url=f"http://{host}", client=(peer, 50000))


def sessions(app) -> dict:
    path = app.state.api_auth.sessions_path
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def write(headers):
    """쓰기 요청의 머리 - 브라우저는 같은 출처 POST 에도 Origin 을 싣는다."""
    return {**headers, "Origin": TAILNET_ORIGIN}


def tailnet_bootstrap(client, headers=TAILNET):
    response = client.post("/api/auth/bootstrap", headers={**BROWSER, **headers})
    assert response.status_code == 200 and response.json() == {"ok": True}, response.text
    return response


def ws_refused(client, headers):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(WHOAMI, headers=headers):
            pass


@pytest.mark.parametrize("peer", ["127.0.0.1", "::1", "::ffff:127.0.0.1"])
def test_loopback_tailnet_identity_authenticates_without_token(app, peer):
    with client_for(app, peer) as client:
        assert client.get("/api/tailnet-probe", headers=TAILNET).status_code == 200
        assert client.get("/api/auth/status", headers=TAILNET).json() == {"authenticated": True, "via": "tailnet"}
        assert client.get("/api/tailnet-probe").status_code == 401


@pytest.mark.parametrize("value", [None, "", "0", "true", "yes", " 1", "on"])
def test_off_unless_exactly_one(app, monkeypatch, value):
    if value is None:
        monkeypatch.delenv(api_auth.TAILNET_ENV, raising=False)
    else:
        monkeypatch.setenv(api_auth.TAILNET_ENV, value)
    with client_for(app) as client:
        assert client.get("/api/tailnet-probe", headers=TAILNET).status_code == 401
        assert client.get("/api/auth/status", headers=TAILNET).json() == {"authenticated": False, "via": None}


@pytest.mark.parametrize("users,ok", [
    ("", True), (" , ", True), ("owner@example.com", True), ("other@example.com, owner@example.com", True),
    ("other@example.com", False), ("Owner@example.com", False), ("owner@example", False),
])
def test_optional_login_allowlist(app, monkeypatch, users, ok):
    monkeypatch.setenv(api_auth.TAILNET_USERS_ENV, users)
    with client_for(app) as client:
        assert client.get("/api/tailnet-probe", headers=TAILNET).status_code == (200 if ok else 401)


REMOTE_CHAT = {"NABLA_ENGINE_REMOTE_WEB_ORIGIN": "https://my-pc.tailnet.ts.net:8444", "NABLA_ENGINE_REMOTE_LOGINS": "owner@example.com"}


@pytest.mark.parametrize("users", [None, "", " , "])
@pytest.mark.parametrize("names", [("NABLA_ENGINE_REMOTE_WEB_ORIGIN",), ("NABLA_ENGINE_REMOTE_LOGINS",), tuple(REMOTE_CHAT)])
def test_an_empty_allowlist_trusts_no_login_while_remote_chat_is_configured(app, monkeypatch, caplog, users, names):
    # 원격 Chat(D667) 의 이름을 놓은 판에서 빈 목록은 "아무나" 가 아니라 "아무도" 다(R5 P1). 앱은 이름을 놓기 전에 지었다 -
    # 공장의 기동 거절도 lifespan 도 지나친 판(lifespan 을 돌리지 않는 ASGI 실행기 · 시험 앱)에서도 신뢰를 정하는 자리가 닫는다
    for name in names:
        monkeypatch.setenv(name, REMOTE_CHAT[name])
    if users is None:
        monkeypatch.delenv(api_auth.TAILNET_USERS_ENV, raising=False)
    else:
        monkeypatch.setenv(api_auth.TAILNET_USERS_ENV, users)
    monkeypatch.setattr(api_auth, "_open_trust_warned", False, raising=False)
    client = client_for(app)                                                                # lifespan 없이 - 그 판의 실행기처럼
    with caplog.at_level("WARNING", logger="nabla.auth"):
        assert client.get("/api/tailnet-probe", headers=TAILNET).status_code == 401
        assert client.get("/api/tailnet-probe", headers=OTHER).status_code == 401
        assert client.get("/api/auth/status", headers=TAILNET).json() == {"authenticated": False, "via": None}
        refused = client.post("/api/auth/bootstrap", headers={**BROWSER, **TAILNET})
        assert refused.status_code == 403 and "set-cookie" not in refused.headers
        ws_refused(client, TAILNET)
    assert sessions(app) == {}
    warnings = [r.getMessage() for r in caplog.records if r.name == "nabla.auth" and r.levelno == 30]
    assert warnings == [api_auth.OPEN_TRUST_WARNING]                                         # 고칠 변수를 부르는 경고 한 번, 값은 싣지 않는다
    assert "owner@example.com" not in caplog.text and "ts.net" not in caplog.text


def test_a_listed_allowlist_still_trusts_its_login_while_remote_chat_is_configured(app, monkeypatch):
    for name, value in REMOTE_CHAT.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv(api_auth.TAILNET_USERS_ENV, "owner@example.com")
    with client_for(app) as client:                                                         # 목록이 있으면 기동도 선다
        assert client.get("/api/tailnet-probe", headers=TAILNET).status_code == 200
        assert client.get("/api/tailnet-probe", headers=OTHER).status_code == 401


@pytest.mark.parametrize("blank", ["", "   "])
def test_blank_remote_chat_names_leave_the_empty_allowlist_rule_as_it_was(app, monkeypatch, blank):
    for name in REMOTE_CHAT:
        monkeypatch.setenv(name, blank)                                                     # 빈칸뿐인 값은 놓지 않은 것이다(D667 결정 9, R1)
    with client_for(app) as client:
        assert client.get("/api/tailnet-probe", headers=OTHER).status_code == 200


@pytest.mark.parametrize("peer", ["100.101.102.103", "192.0.2.1", "fd7a:115c:a1e0::1", "testclient"])
def test_non_loopback_peer_never_trusts_the_header(app, peer):
    with client_for(app, peer) as client:
        assert client.get("/api/tailnet-probe", headers=TAILNET).status_code == 401
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("ws://localhost:8000/api/tailnet-probe/stream", headers=TAILNET):
                pass


@pytest.mark.parametrize("headers", [
    {k: v for k, v in TAILNET.items() if k != "Tailscale-User-Login"},
    {**TAILNET, "Tailscale-User-Login": " "},
    {k: v for k, v in TAILNET.items() if k != "X-Forwarded-For"},
    {**TAILNET, "X-Forwarded-For": "203.0.113.5"},
    {**TAILNET, "X-Forwarded-For": "127.0.0.1"},
    {**TAILNET, "X-Forwarded-For": "100.101.102.103, 203.0.113.5"},
    {**TAILNET, "Tailscale-Funnel-Request": "?1"},
    {**TAILNET, "CF-Connecting-IP": "203.0.113.5"}, {**TAILNET, "CF-Ray": "x"},
    {**TAILNET, "Forwarded": "for=203.0.113.5"}, {**TAILNET, "X-Real-IP": "203.0.113.5"},
    {**TAILNET, "Via": "1.1 proxy"}, {**TAILNET, "X-Original-Host": "x"}, {**TAILNET, "ngrok-trace-id": "x"},
])
def test_only_the_tailscale_serve_shape_is_trusted(app, headers):
    with client_for(app) as client:
        assert client.get("/api/tailnet-probe", headers=headers).status_code == 401


def test_duplicate_identity_headers_are_not_trusted(app):
    with client_for(app) as client:
        for name in ("Tailscale-User-Login", "X-Forwarded-For"):
            extra = "other@example.com" if name == "Tailscale-User-Login" else "100.64.0.9"
            headers = [*TAILNET.items(), (name, extra)]
            assert client.get("/api/tailnet-probe", headers=headers).status_code == 401


def test_ipv6_tailnet_source_is_trusted(app):
    with client_for(app) as client:
        headers = {**TAILNET, "X-Forwarded-For": "fd7a:115c:a1e0::42"}
        assert client.get("/api/tailnet-probe", headers=headers).status_code == 200


def test_websocket_uses_the_same_trust(app, monkeypatch):
    with client_for(app) as client:
        with client.websocket_connect("ws://localhost:8000/api/tailnet-probe/stream", headers=TAILNET) as ws:
            assert ws.receive_json() == {"ok": True}
        monkeypatch.setenv(api_auth.TAILNET_ENV, "0")
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("ws://localhost:8000/api/tailnet-probe/stream", headers=TAILNET):
                pass


def test_host_and_origin_checks_still_apply(app):
    with client_for(app) as client:
        assert client.get("/api/tailnet-probe", headers={**TAILNET, "Host": "evil.invalid"}).status_code == 403
        assert client.post("/api/tailnet-probe", headers={**TAILNET, "Origin": "http://evil.invalid"}).status_code == 403
        assert client.post("/api/tailnet-probe", headers={**TAILNET, "Origin": "http://localhost:5173"}).status_code == 200
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("ws://evil.invalid/api/tailnet-probe/stream", headers=TAILNET):
                pass


def test_token_and_session_take_precedence(app):
    with client_for(app) as client:
        headers = {**TAILNET, "Authorization": "Bearer " + TOKEN}
        assert client.get("/api/auth/status", headers=headers).json()["via"] == "token"
        login = client.post("/api/auth/login", json={"token": TOKEN})
        assert login.status_code == 200
        assert client.get("/api/auth/status", headers=TAILNET).json()["via"] == "session"


@pytest.mark.parametrize("mode,status", [("none", 200), ("auto", 403), ("all", 403)])
def test_require_human_accepts_tailnet_only_while_approvals_are_off(app, mode, status):
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": mode})
    with client_for(app) as client:
        res = client.post("/api/tailnet-human-probe", headers={**TAILNET, "Origin": "http://localhost:5173"})
        assert res.status_code == status
        if status == 200:
            assert res.json() == {"by": "tailnet"}
        else:
            assert res.json()["needs"] == "session"


# ── tailnet 브라우저 세션 - bootstrap 이 그 로그인에 묶인 세션을 낸다(#235) ─────────────────────────
def test_tailnet_bootstrap_cookie_is_a_session_on_the_next_http_and_ws_request(app):
    with client_for(app) as client:
        assert client.post("/api/tailnet-session-probe", headers=write(TAILNET)).json()["needs"] == "session"
        response = tailnet_bootstrap(client)
        cookie = response.headers["set-cookie"]
        assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "Path=/" in cookie
        assert f"Max-Age={api_auth.SESSION_TTL}" in cookie and "Domain=" not in cookie and TOKEN not in cookie
        assert response.headers["cache-control"] == "no-store"
        (record,) = sessions(app).values()
        assert record["via"] == "tailnet" and record["tailnet"] == "owner@example.com" and "local_ui" not in record
        # 쿠키 왕복 - 다음 HTTP · WS 요청은 세션이고, 세션만 받는 문(require_session)이 열린다
        assert client.get("/api/auth/status", headers=TAILNET).json() == {"authenticated": True, "via": "session"}
        assert client.post("/api/tailnet-session-probe", headers=write(TAILNET)).status_code == 200
        assert client.post("/api/tailnet-human-probe", headers=write(TAILNET)).json() == {"by": "session"}
        with client.websocket_connect(WHOAMI, headers=write(TAILNET)) as ws:
            assert ws.receive_json() == {"kind": "session", "tailnet": "owner@example.com"}
        # 신뢰된 tailnet 요청이 아니면 같은 쿠키도 자격이 아니다 - 루프백 자동 세션의 경계를 넓히지 않는다
        assert client.get("/api/tailnet-probe").status_code == 401
        assert client.get("/api/auth/status").json() == {"authenticated": False, "via": None}
        # 로그인 터미널(D474)은 여전히 이 PC 의 로컬 UI 에게만 있다
        assert client.get("/api/tailnet-login-terminal-probe", headers=TAILNET).json()["denied"]
        rows = audit.read(kind="login", data_root=app.state.api_auth.root)
        assert [row["summary"] for row in rows] == ["Tailnet browser session opened"]


@pytest.mark.parametrize("mode", ["auto", "all"])
def test_enabled_approvals_accept_the_tailnet_session(app, mode):
    policy = {**approval_policy.DEFAULT, "mode": mode}
    atomic_io.write_json(approval_policy.path(), policy)
    with client_for(app) as client:
        refused = client.put("/api/approvals/policy", json=policy, headers=write(TAILNET))
        assert refused.status_code == 403 and refused.json()["needs"] == "session"      # tailnet 신원만으로는 켜진 승인을 못 지난다(D180)
        tailnet_bootstrap(client)
        saved = client.put("/api/approvals/policy", json=policy, headers=write(TAILNET))
        assert saved.status_code == 200 and saved.json()["mode"] == mode


def test_repeated_tailnet_bootstrap_reuses_the_cookie_and_evicts_nothing(app):
    with client_for(app) as client:
        store = app.state.api_auth
        assert client.post("/api/auth/login", json={"token": TOKEN}).status_code == 200
        token_cookie = client.cookies.get(store.cookie_name)
        client.cookies.clear()
        assert "set-cookie" in tailnet_bootstrap(client).headers
        tailnet_cookie = client.cookies.get(store.cookie_name)
        for _ in range(api_auth.MAX_SESSIONS + 1):
            assert "set-cookie" not in tailnet_bootstrap(client).headers               # 페이지를 다시 열어도 새 쿠키가 없다
        assert client.cookies.get(store.cookie_name) == tailnet_cookie
        assert sorted(record["via"] for record in sessions(app).values()) == ["tailnet", "token"]
        assert len(audit.read(kind="login", data_root=store.root)) == 2                  # 토큰 로그인 하나 · tailnet 세션 하나
        client.cookies.clear()
        earlier = client.get("/api/auth/status", headers={"Cookie": f"{store.cookie_name}={token_cookie}"})
        assert earlier.json() == {"authenticated": True, "via": "session"}


def test_cookieless_tailnet_bootstrap_is_capped_per_login(app):
    with client_for(app) as client:
        store = app.state.api_auth
        assert client.post("/api/auth/login", json={"token": TOKEN}).status_code == 200
        token_cookie = client.cookies.get(store.cookie_name)
        client.cookies.clear()
        tailnet_bootstrap(client, OTHER)
        other_cookie = client.cookies.get(store.cookie_name)
        for _ in range(api_auth.MAX_SESSIONS + 1):
            client.cookies.clear()                                                        # 쿠키를 버리는 클라이언트
            assert "set-cookie" in tailnet_bootstrap(client).headers
        logins = [record.get("tailnet") for record in sessions(app).values() if record["via"] == "tailnet"]
        assert logins.count("owner@example.com") == api_auth.MAX_PER_PERSON and logins.count("other@example.com") == 1
        client.cookies.clear()
        token = client.get("/api/auth/status", headers={"Cookie": f"{store.cookie_name}={token_cookie}"})
        assert token.json() == {"authenticated": True, "via": "session"}
        other = client.get("/api/auth/status", headers={**OTHER, "Cookie": f"{store.cookie_name}={other_cookie}"})
        assert other.json() == {"authenticated": True, "via": "session"}


@pytest.mark.parametrize("env", [
    {api_auth.TAILNET_ENV: "0"}, {api_auth.TAILNET_ENV: None},
    {api_auth.TAILNET_USERS_ENV: "other@example.com"}, {api_auth.ACCOUNT_LOGIN_ENV: "google"},
])
def test_withdrawn_trust_refuses_the_tailnet_session(app, monkeypatch, env):
    with client_for(app) as client:
        tailnet_bootstrap(client)
        for name, value in env.items():
            if value is None:
                monkeypatch.delenv(name, raising=False)
            else:
                monkeypatch.setenv(name, value)
        assert client.get("/api/auth/status", headers=TAILNET).json() == {"authenticated": False, "via": None}
        assert client.post("/api/tailnet-session-probe", headers=write(TAILNET)).status_code == 401
        ws_refused(client, write(TAILNET))
        assert client.post("/api/auth/bootstrap", headers={**BROWSER, **TAILNET}).status_code == 403


def test_another_tailnet_login_does_not_inherit_the_session(app):
    with client_for(app) as client:
        store = app.state.api_auth
        tailnet_bootstrap(client)
        owner_cookie = client.cookies.get(store.cookie_name)
        assert client.get("/api/auth/status", headers=OTHER).json() == {"authenticated": True, "via": "tailnet"}
        assert client.post("/api/tailnet-session-probe", headers=write(OTHER)).json()["needs"] == "session"
        with client.websocket_connect(WHOAMI, headers=write(OTHER)) as ws:
            assert ws.receive_json() == {"kind": "tailnet", "tailnet": None}
        # 그 로그인의 bootstrap 은 자기 세션을 새로 받는다 - 옛 세션을 이어 쓰지 않는다
        assert "set-cookie" in tailnet_bootstrap(client, OTHER).headers
        assert client.cookies.get(store.cookie_name) != owner_cookie
        assert sorted(record["tailnet"] for record in sessions(app).values()) == ["other@example.com", "owner@example.com"]
        assert client.get("/api/auth/status", headers=OTHER).json()["via"] == "session"
        assert client.get("/api/auth/status", headers=TAILNET).json()["via"] == "tailnet"


def test_lan_requests_never_accept_the_tailnet_session(app):
    lan = {"X-Nabla-Ingress": "lan", "X-Forwarded-For": "192.168.0.20"}
    with client_for(app) as client:
        tailnet_bootstrap(client)
        assert client.get("/api/auth/status", headers=lan).json() == {"authenticated": False, "via": None, "remote": True}
        assert client.get("/api/tailnet-probe", headers=lan).status_code == 401
        ws_refused(client, lan)
        refused = client.post("/api/auth/bootstrap", headers={**BROWSER, **lan})
        assert refused.status_code == 403 and "set-cookie" not in refused.headers
        assert client.get("/api/auth/status", headers=TAILNET).json()["via"] == "session"     # 대조: 같은 쿠키가 tailnet 에서는 세션이다


@pytest.mark.parametrize("extra", [{"Tailscale-Funnel-Request": "?1"}, {"X-Real-IP": "203.0.113.5"},
                                   {"Forwarded": "for=203.0.113.5"}, {"CF-Connecting-IP": "203.0.113.5"}])
def test_funnel_and_foreign_proxies_never_accept_the_tailnet_session(app, extra):
    with client_for(app) as client:
        tailnet_bootstrap(client)
        assert client.get("/api/auth/status", headers={**TAILNET, **extra}).json() == {"authenticated": False, "via": None}
        assert client.post("/api/tailnet-session-probe", headers=write({**TAILNET, **extra})).status_code == 401
        ws_refused(client, write({**TAILNET, **extra}))
        assert client.get("/api/auth/status", headers=TAILNET).json()["via"] == "session"


def test_a_replayed_cookie_from_a_non_loopback_peer_is_not_a_session(app):
    with client_for(app) as client:
        tailnet_bootstrap(client)
        cookie = {"Cookie": f"{app.state.api_auth.cookie_name}={client.cookies.get(app.state.api_auth.cookie_name)}"}
    with client_for(app, peer="192.168.0.20") as remote:
        assert remote.get("/api/auth/status", headers={**TAILNET, **cookie}).json() == {"authenticated": False, "via": None}
        assert remote.post("/api/tailnet-session-probe", headers=write({**TAILNET, **cookie})).status_code == 401


@pytest.mark.parametrize("headers", [
    {k: v for k, v in BROWSER.items() if k != "Origin"},
    {k: v for k, v in BROWSER.items() if k != "Sec-Fetch-Site"},
    {k: v for k, v in BROWSER.items() if k != "Sec-Fetch-Mode"},
    {k: v for k, v in BROWSER.items() if k != "Sec-Fetch-Dest"},
    {**BROWSER, "Sec-Fetch-Site": "same-site"}, {**BROWSER, "Sec-Fetch-Mode": "navigate"},
    {**BROWSER, "Sec-Fetch-Dest": "document"}, {},
])
def test_tailnet_bootstrap_needs_the_browser_fetch_shape(app, headers):
    # 머리만 실은 tailnet 클라이언트가 POST 한 번으로 켜진 승인까지 지나는 세션을 얻지 못한다 - 루프백 bootstrap(D162)과 같은 브라우저 조건이다.
    with client_for(app) as client:
        response = client.post("/api/auth/bootstrap", headers={**headers, **TAILNET})
        assert response.status_code == 403 and "set-cookie" not in response.headers
        assert sessions(app) == {}


def test_tailnet_bootstrap_refuses_duplicate_origins(app):
    with client_for(app) as client:
        headers = [*BROWSER.items(), *TAILNET.items(), ("Origin", TAILNET_ORIGIN)]
        response = client.post("/api/auth/bootstrap", headers=headers)
        assert response.status_code == 403 and "set-cookie" not in response.headers


@pytest.mark.parametrize("extra", [{"Tailscale-Funnel-Request": "?1"}, {"X-Real-IP": "203.0.113.5"},
                                   {"Forwarded": "for=203.0.113.5"}, {"CF-Connecting-IP": "203.0.113.5"}])
def test_tailnet_bootstrap_refuses_funnel_and_foreign_proxies(app, extra):
    with client_for(app) as client:
        res = client.post("/api/auth/bootstrap", headers={**BROWSER, **TAILNET, **extra})
        assert res.status_code == 403 and "set-cookie" not in res.headers


def test_tailnet_bootstrap_refuses_non_loopback_peer(app):
    with client_for(app, peer="192.168.0.20") as client:
        res = client.post("/api/auth/bootstrap", headers={**BROWSER, **TAILNET})
        assert res.status_code == 403 and "set-cookie" not in res.headers


def test_tailnet_bootstrap_refuses_non_tailnet_source(app):
    with client_for(app) as client:
        res = client.post("/api/auth/bootstrap", headers={**BROWSER, **TAILNET, "X-Forwarded-For": "192.168.0.20"})
        assert res.status_code == 403 and "set-cookie" not in res.headers
