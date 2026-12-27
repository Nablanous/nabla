"""로컬 UI 자동 세션의 브라우저·루프백 경계와 현재 승인 정책."""
from __future__ import annotations

import json

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocket, WebSocketDisconnect

from backend import api_auth, approval_policy, audit, http_guard
from backend.main import create_app

pytestmark = pytest.mark.no_api_auth
TOKEN = "nabla-test-api-token-0123456789abcdefghijklm"
BROWSER = {"Origin": "http://localhost:5173", "Sec-Fetch-Site": "same-origin",
           "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    app = create_app()
    app.add_api_route("/api/local-ui-probe", lambda: {"ok": True}, methods=["GET", "POST", "PUT", "PATCH", "DELETE"])

    @app.websocket("/api/local-ui-probe/stream")
    async def stream(ws: WebSocket):
        await ws.accept()
        await ws.send_json({"ok": True})
        await ws.close()

    return app


@pytest.fixture
def client(app):
    with TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 50000)) as client:
        yield client


def bootstrap(client):
    response = client.post("/api/auth/bootstrap", headers=BROWSER)
    assert response.status_code == 200, response.text
    return response


@pytest.mark.parametrize("peer,host,origin", [
    ("127.0.0.1", "localhost", "http://localhost:5173"),
    ("127.0.0.1", "127.0.0.1", "http://127.0.0.1:5173"),
    ("::1", "localhost", "http://localhost:5173"),
    ("::1", "[::1]", "http://localhost:5173"),
])
def test_browser_bootstrap_cookie_has_no_token_or_human_proof(app, peer, host, origin):
    with TestClient(app, base_url=f"http://{host}:8000", client=(peer, 50000)) as client:
        response = client.post("/api/auth/bootstrap", headers={**BROWSER, "Origin": origin})
        assert response.status_code == 200 and response.json() == {"ok": True}
        cookie = response.headers["set-cookie"]
        assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "Path=/" in cookie
        assert "Domain=" not in cookie and TOKEN not in cookie and TOKEN not in response.text
        assert response.headers["cache-control"] == "no-store"
        store = app.state.api_auth
        record = next(iter(json.loads(store.sessions_path.read_text(encoding="utf-8")).values()))
        assert record["local_ui"] is True and "elevated_until" not in record and "elevated_by" not in record
        assert client.get("/api/auth/status").json()["via"] == "session"
        assert client.get("/api/local-ui-probe").status_code == 200


@pytest.mark.parametrize("headers", [
    {}, {"User-Agent": "Mozilla/5.0"}, {"Origin": BROWSER["Origin"]},
    {k: v for k, v in BROWSER.items() if k != "Origin"},
    {**BROWSER, "Origin": "null"}, {**BROWSER, "Origin": "http://evil.invalid"},
    {**BROWSER, "Origin": "http://localhost:5999"},
    {**BROWSER, "Sec-Fetch-Site": "same-site"}, {**BROWSER, "Sec-Fetch-Site": "cross-site"},
    {**BROWSER, "Sec-Fetch-Site": "none"},
    {**BROWSER, "Sec-Fetch-Mode": "navigate"}, {**BROWSER, "Sec-Fetch-Dest": "document"},
    {**BROWSER, "Host": "evil.invalid"},
])
def test_missing_or_foreign_browser_signals_never_issue_a_cookie(client, headers):
    response = client.post("/api/auth/bootstrap", headers=headers)
    assert response.status_code == 403
    assert "set-cookie" not in response.headers
    assert not client.app.state.api_auth.sessions_path.exists()
    assert client.put("/api/approvals/policy", json=approval_policy.DEFAULT).status_code == 401


@pytest.mark.parametrize("peer", ["192.0.2.1", "::ffff:192.0.2.1", "testclient"])
def test_remote_peer_cannot_bootstrap_even_with_loopback_host_and_forwarded_headers(app, peer):
    with TestClient(app, base_url="http://localhost:8000", client=(peer, 50000)) as client:
        response = client.post("/api/auth/bootstrap", headers={**BROWSER,
            "X-Forwarded-For": "127.0.0.1", "X-Forwarded-Host": "localhost:5173"})
        assert response.status_code == 403 and "set-cookie" not in response.headers


def test_configured_remote_host_and_origin_do_not_enable_bootstrap(client, monkeypatch):
    monkeypatch.setenv("NABLA_ALLOWED_HOSTS", "remote.invalid")
    monkeypatch.setattr(http_guard, "ALLOWED_ORIGINS", [*http_guard.ALLOWED_ORIGINS, "http://remote.invalid:5173"])
    response = client.post("/api/auth/bootstrap", headers={**BROWSER,
        "Host": "remote.invalid:8000", "Origin": "http://remote.invalid:5173"})
    assert response.status_code == 403 and "set-cookie" not in response.headers


@pytest.mark.parametrize("host", ["localhost:5999", "127.0.0.1:5173", "[::1]:80", "localhost",
                                   "localhost:8000.evil", "localhost.:8000", "localhost:8000@evil.invalid"])
def test_bootstrap_requires_the_actual_backend_port(client, host):
    response = client.post("/api/auth/bootstrap", headers={**BROWSER, "Host": host})
    assert response.status_code == 403 and "set-cookie" not in response.headers


PROXY_HEADERS = ["X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Proto", "Forwarded", "X-Real-IP",
                 "CF-Connecting-IP", "CF-Ray", "Ngrok-Forwarded-For", "ngrok-skip-browser-warning",
                 "Tailscale-User-Login", "Tailscale-User-Name", "X-Original-Host", "X-Original-URL", "Via",
                 "X-Forwarded-Port"]


@pytest.mark.parametrize("name", PROXY_HEADERS)
@pytest.mark.parametrize("value", ["", "127.0.0.1"])
def test_proxy_header_presence_blocks_bootstrap_and_auto_cookie_but_not_token_login(client, name, value):
    bootstrap(client)
    headers = {**BROWSER, name: value}
    response = client.post("/api/auth/bootstrap", headers=headers)
    assert response.status_code == 403 and "set-cookie" not in response.headers
    assert client.get("/api/local-ui-probe", headers=headers).status_code == 401
    assert client.get("/api/auth/status", headers=headers).json()["authenticated"] is False
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("ws://localhost:8000/api/local-ui-probe/stream", headers=headers):
            pass
    assert client.post("/api/auth/login", headers=headers, json={"token": TOKEN}).status_code == 200
    assert client.get("/api/local-ui-probe", headers=headers).status_code == 200


@pytest.mark.parametrize("name,value", [("Host", "localhost:5999"), ("Origin", "http://localhost:5999")])
def test_duplicate_authorities_cannot_bootstrap(client, name, value):
    headers = [*BROWSER.items(), ("Host", "localhost:8000"), (name, value)]
    response = client.post("/api/auth/bootstrap", headers=headers)
    assert response.status_code == 403 and "set-cookie" not in response.headers


def test_ipv6_ui_origin_is_allowed_only_when_configured(client, monkeypatch):
    monkeypatch.setattr(http_guard, "ALLOWED_ORIGINS", [*http_guard.ALLOWED_ORIGINS, "http://[::1]:5173"])
    response = client.post("/api/auth/bootstrap", headers={**BROWSER, "Host": "[::1]:8000", "Origin": "http://[::1]:5173"})
    # 이 앱의 BrowserGuard 도 같은 출처 목록 객체를 읽는다.
    assert response.status_code == 403
    monkeypatch.setattr("backend.main.ALLOWED_ORIGINS", http_guard.ALLOWED_ORIGINS)
    with TestClient(create_app(), base_url="http://[::1]:8000", client=("::1", 50000)) as ipv6:
        response = ipv6.post("/api/auth/bootstrap", headers={**BROWSER, "Origin": "http://[::1]:5173"})
        assert response.status_code == 200


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_auto_cookie_writes_require_local_origin_and_reject_csrf(client, method):
    bootstrap(client)
    for headers, status in (({}, 401), ({"Sec-Fetch-Site": "same-origin"}, 401),
                            ({"Origin": "http://evil.invalid"}, 403), ({**BROWSER, "Sec-Fetch-Site": "same-site"}, 401)):
        assert client.request(method, "/api/local-ui-probe", headers=headers).status_code == status
    assert client.request(method, "/api/local-ui-probe", headers=BROWSER).status_code == 200
    assert client.request(method, "/api/local-ui-probe", headers={"Authorization": "Bearer " + TOKEN}).status_code == 200


def test_auto_cookie_is_not_usable_by_remote_peer_or_host(app, client, monkeypatch):
    bootstrap(client)
    cookie = client.cookies.get(app.state.api_auth.cookie_name)
    with TestClient(app, base_url="http://localhost:8000", client=("192.0.2.1", 50000)) as remote:
        remote.cookies.set(app.state.api_auth.cookie_name, cookie)
        assert remote.get("/api/local-ui-probe", headers=BROWSER).status_code == 401
        assert remote.get("/api/local-ui-probe", headers={"Authorization": "Bearer " + TOKEN}).status_code == 200
    monkeypatch.setenv("NABLA_ALLOWED_HOSTS", "remote.invalid")
    assert client.get("/api/local-ui-probe", headers={"Host": "remote.invalid"}).status_code == 401


@pytest.mark.parametrize("operation", ["status", "login", "logout", "bootstrap"])
def test_failed_cookie_recheck_keeps_auth_recovery_routes_open(app, client, operation):
    bootstrap(client)
    cookie = client.cookies.get(app.state.api_auth.cookie_name)
    with TestClient(app, base_url="http://localhost:8000", client=("192.0.2.1", 50000)) as remote:
        remote.cookies.set(app.state.api_auth.cookie_name, cookie)
        if operation == "status":
            assert remote.get("/api/auth/status").json() == {"authenticated": False, "via": None}
        elif operation == "login":
            response = remote.post("/api/auth/login", json={"token": TOKEN})
            assert response.status_code == 200 and "set-cookie" in response.headers
            assert remote.get("/api/local-ui-probe").status_code == 200
        elif operation == "logout":
            response = remote.post("/api/auth/logout")
            assert response.status_code == 200 and "Max-Age=0" in response.headers["set-cookie"]
            assert app.state.api_auth.session(cookie) is None
        else:
            response = remote.post("/api/auth/bootstrap", headers=BROWSER)
            assert response.status_code == 403 and "set-cookie" not in response.headers


def test_auto_cookie_websocket_requires_local_ui_origin(client):
    bootstrap(client)
    for headers in ({}, {"Origin": "http://evil.invalid"}):
        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect("ws://localhost:8000/api/local-ui-probe/stream", headers=headers):
                pass
        assert exc.value.code == 1008
    with client.websocket_connect("ws://localhost:8000/api/local-ui-probe/stream", headers={"Origin": BROWSER["Origin"]}) as ws:
        assert ws.receive_json() == {"ok": True}


@pytest.mark.parametrize("mode", ["none", "auto", "all"])
def test_bootstrap_reuses_session_and_follows_policy_without_pin(client, mode):
    bootstrap(client)
    assert client.get("/api/approvals/policy").json()["mode"] == "none"
    policy = {**approval_policy.DEFAULT, "mode": mode}
    assert client.put("/api/approvals/policy", json=policy, headers=BROWSER).status_code == 200
    cookie = client.cookies.get(client.app.state.api_auth.cookie_name)
    assert "set-cookie" not in bootstrap(client).headers
    assert client.cookies.get(client.app.state.api_auth.cookie_name) == cookie
    assert client.put("/api/approvals/policy", json=policy, headers=BROWSER).status_code == 200
    response = client.put("/api/approvals/policy", json=policy, headers={**BROWSER, "Authorization": "Bearer " + TOKEN})
    assert response.status_code == (200 if mode == "none" else 403)
    if mode != "none":
        assert response.json()["needs"] == "session"
    assert client.put("/api/auth/pin", json={"pin": "123456"}, headers=BROWSER).status_code == 404
    assert client.post("/api/auth/elevate", json={"pin": "123456"}, headers=BROWSER).status_code == 404
    # 새 자동 세션에도 현재 정책을 적용하며 PIN 상태는 노출하지 않는다.
    client.cookies.clear()
    bootstrap(client)
    assert client.get("/api/auth/status").json() == {"authenticated": True, "via": "session"}
    assert client.get("/api/approvals/policy").json()["mode"] == mode
    assert client.put("/api/approvals/policy", json=policy, headers=BROWSER).status_code == 200


def test_bootstrap_audits_new_sessions_without_logging_reuse_or_credentials(client):
    bootstrap(client)
    store = client.app.state.api_auth
    cookie = client.cookies.get(store.cookie_name)
    actor = {"type": "session", "id": store.session(cookie)[:8]}
    rows = audit.read(kind="login", data_root=store.root)
    assert len(rows) == 1 and rows[0]["actor"] == actor
    assert TOKEN not in json.dumps(rows) and cookie not in json.dumps(rows)
    bootstrap(client)
    assert audit.read(kind="login", data_root=store.root) == rows


def test_bootstrap_storage_failure_and_https_cookie(client, monkeypatch, app):
    def unavailable(*args, **kwargs):
        raise OSError("busy")

    with monkeypatch.context() as patch:
        patch.setattr(app.state.api_auth, "bootstrap", unavailable)
        response = client.post("/api/auth/bootstrap", headers=BROWSER)
        assert response.status_code == 503 and "set-cookie" not in response.headers
    monkeypatch.setattr(http_guard, "ALLOWED_ORIGINS", [*http_guard.ALLOWED_ORIGINS, "https://localhost:5173"])
    monkeypatch.setattr("backend.main.ALLOWED_ORIGINS", http_guard.ALLOWED_ORIGINS)
    with TestClient(create_app(), base_url="https://localhost:8000", client=("127.0.0.1", 50000)) as secure:
        response = secure.post("/api/auth/bootstrap", headers={**BROWSER, "Origin": "https://localhost:5173"})
        assert response.status_code == 200 and "Secure" in response.headers["set-cookie"]


def test_logout_and_rotation_revoke_auto_cookie_and_bootstrap_starts_a_new_session(client, monkeypatch):
    bootstrap(client)
    assert client.post("/api/auth/logout", headers=BROWSER).status_code == 200
    assert client.get("/api/local-ui-probe").status_code == 401
    bootstrap(client)
    store = client.app.state.api_auth
    monkeypatch.delenv("NABLA_API_TOKEN")
    api_auth.ensure_token(store.root, rotate=True)
    assert client.get("/api/local-ui-probe").status_code == 401
    bootstrap(client)
    assert client.get("/api/auth/status").json() == {"authenticated": True, "via": "session"}
