"""D897. 임시 앱과 가짜 로그인, 가짜 신고 서버만 쓴다."""
import asyncio
import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor

import anyio
import httpx
import pytest
from starlette.testclient import TestClient

from _chat_engine_world import engine_connection
from backend import audit, chat_engine, connection_keys, connect_store, problem_reports_api as api
from backend.connect_errors import ConnectError
from backend.main import create_app
from conftest import TEST_API_TOKEN

pytestmark = pytest.mark.no_api_auth
TOKEN = {"Authorization": "Bearer " + TEST_API_TOKEN}
SHARE = "/api/share"
REPORTS = SHARE + "/reports"
ENGINE = f"/api/connections/{chat_engine.CONNECTION_ID}/engine/share"
DRAFT = {"kind": "bug", "by": "person", "area": "chat", "severity": "blocks", "title": "private-draft-title",
         "happened": "private-incident-text", "expected": "A reply", "excerpt": "private-excerpt",
         "agent": {"provider": "claudeAgent", "model": "gpt-6.3-astra"}}
RELAY = connect_store.DEFAULT_RELAY_URL
OTHER = "https://other.invalid"
LOCAL = {"base_url": "http://127.0.0.1:38129", "client": ("127.0.0.1", 50123)}


class Connect:
    def __init__(self):
        self.store = self
        self.relay = RELAY
        self.auth = {"account": {"user_id": "one", "email": "one@example.invalid"}, "relay_url": RELAY,
                     "access_token": "fake-report-login", "expires_at": 4_000_000_000}
        self.refreshes = []
        self.loads = []
        self.failure = None
        self.events = []

    def get_settings(self):
        return {"relay_url": self.relay}

    def load_auth(self, relay):
        self.loads.append(relay)
        return self.auth

    async def _require_access_token(self, relay):
        self.refreshes.append((relay, asyncio.get_running_loop()))
        if self.failure:
            raise self.failure
        return relay, self.auth["access_token"], self.auth

    async def start(self):
        self.events.append("connect")

    async def stop(self):
        self.events.append("stop")


class Site:
    def __init__(self, app, loop):
        self.now = 1_800_000_000
        self.loop = loop
        self.requests = []
        self.connect = Connect()
        app.state.connect_manager = self.connect
        self.service = api.build(app, loop, clock=lambda: self.now)
        self.service._transport = httpx.MockTransport(self.receive)
        app.state.problem_reports = self.service

    def receive(self, request):
        assert request.url.host == "connect.nablanous.com"
        self.requests.append(request)
        if request.method == "DELETE":
            return httpx.Response(200)
        return httpx.Response(200, json={"id": json.loads(request.content)["id"], "state": "new"})

    def queue(self):
        key = self.service.create(DRAFT)["id"]
        self.service.send(key, self.service.get(key)["digest"])
        return key


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    app = create_app()
    with anyio.from_thread.start_blocking_portal() as portal:
        local = Site(app, portal.call(asyncio.get_running_loop))
        local.client = TestClient(app, **LOCAL)
        local.client.portal = portal
        yield local
        local.service.close()
        local.client.close()


def human(client):
    response = client.post("/api/auth/login", json={"token": TEST_API_TOKEN})
    assert response.status_code == 200


def check(response, status=200):
    assert response.status_code == status
    assert response.headers.get("cache-control") == "no-store"
    return response.json()


def test_owner_round_trip_and_card_bytes(site):
    c = site.client
    human(c)
    assert check(c.get(SHARE)) == {"reports": "ask", "with_account": True, "account": "one@example.invalid",
                                  "usage": {"offered": False, "on": False}}
    for body in ({"usage": True, "reports": "off"}, {"usage": False}, {"reports": "auto"}):
        assert check(c.put(SHARE, json=body), 409) == {"detail": "not_offered"}
    updated = check(c.put(SHARE, json={"with_account": False}))
    assert updated["reports"] == "ask" and not updated["with_account"]
    created = check(c.post(REPORTS, json={**DRAFT, "by": "agent"}))
    assert set(created) == {"id", "status"} and created["status"] == "waiting"
    path = REPORTS + "/" + created["id"]
    first = check(c.get(path))
    data = json.loads(first["outgoing"])
    assert data["by"] == "person" and "excerpt" not in data
    assert set(data["app"]) == {"version", "commit", "os", "os_version", "arch", "surface", "lang"}
    assert not first["with_account"]
    card = check(c.patch(path, json={"with_account": True, "excerpt": True}))
    assert json.loads(card["outgoing"])["excerpt"] == DRAFT["excerpt"]
    assert check(c.post(path + "/send", json={"digest": first["digest"]}), 409) == {"detail": "changed"}
    for _ in range(2):
        assert check(c.post(path + "/send", json={"digest": card["digest"]}))["status"] == "queued"
    assert check(c.get(REPORTS))[0]["id"] == created["id"]
    assert site.connect.loads and set(site.connect.loads) == {RELAY}
    assert not site.connect.refreshes and not site.requests
    site.service.run_once()
    assert site.connect.refreshes == [(RELAY, site.loop)]
    sent, = site.requests
    assert sent.content == card["outgoing"].encode()
    assert sent.headers["Authorization"] == "Bearer fake-report-login"
    other = check(c.post(REPORTS, json=DRAFT))
    dismiss = REPORTS + "/" + other["id"] + "/dismiss"
    assert check(c.post(dismiss))["status"] == "not_sent"
    assert check(c.post(dismiss), 409) == {"detail": "changed"}
    check(c.delete(SHARE))
    assert [r.method for r in site.requests] == ["POST", "DELETE"]
    assert check(c.get(REPORTS)) == []
    assert check(c.get(path), 404) == {"detail": "not_found"}


def denials(client, site, status, headers=None):
    s = site.service
    key = s.create(DRAFT)["id"]
    path = REPORTS + "/" + key
    card = s.get(key)
    for method, url, body in [
        ("PUT", SHARE, {"with_account": False}), ("PUT", SHARE, {"reports": "auto"}),
        ("PATCH", path, {"excerpt": True}), ("POST", path + "/send", {"digest": card["digest"]}),
        ("POST", path + "/dismiss", {}), ("DELETE", SHARE, None),
    ]:
        result = check(client.request(method, url, headers=headers, json=body), status)
        if status == 409:
            assert result == {"detail": "on_that_computer"}
        s.run_once()
        assert not site.requests and not site.connect.refreshes
        assert s.get(key) == card and s.settings()["with_account"]


def test_unauthenticated_token_and_engine_cannot_consent(site):
    c = site.client
    denials(c, site, 401)
    key = {connection_keys.HEADER: engine_connection()}
    assert check(c.get(ENGINE, headers=key)) == {"reports": "ask"}
    denials(c, site, 403, key)
    for url in (SHARE, REPORTS):
        check(c.get(url, headers=key), 403)
    human(c)
    # 세션과 토큰을 같이 보내도 토큰으로 판정한다.
    denials(c, site, 403, TOKEN)
    assert check(c.get(SHARE, headers=TOKEN))["reports"] == "ask"
    item = check(c.post(REPORTS, headers=TOKEN, json=DRAFT))
    view = check(c.get(REPORTS + "/" + item["id"], headers=TOKEN))
    assert json.loads(view["outgoing"])["by"] == "agent"


def test_forwarded_owner_session_cannot_consent(site):
    human(site.client)
    denials(site.client, site, 409, {"X-Forwarded-For": "192.0.2.1"})


def test_engine_scoped_key_agent_and_polling(site, tmp_path):
    c = site.client
    key = {connection_keys.HEADER: engine_connection()}
    for _ in range(3):
        assert check(c.get(ENGINE, headers=key)) == {"reports": "ask"}
    assert not site.connect.loads
    for path in (ENGINE, ENGINE + "/reports"):
        method = "GET" if path == ENGINE else "POST"
        check(c.request(method, path, headers=TOKEN, json=DRAFT), 403)
        check(c.request(method, path.replace(chat_engine.CONNECTION_ID, "other"), headers=key, json=DRAFT), 403)
    for provider, expected in (("claudeAgent", "claude"), ("unknown-provider", "custom")):
        body = {**DRAFT, "agent": {**DRAFT["agent"], "provider": provider}}
        item = check(c.post(ENGINE + "/reports", headers=key, json=body))
        assert set(item) == {"id", "status"}
        sent = json.loads(site.service.get(item["id"])["outgoing"])
        assert sent["by"] == "agent" and sent["agent"]["provider"] == expected
    site.service.update_settings(reports="off")
    error = check(c.post(ENGINE + "/reports", headers=key, json=DRAFT), 409)
    assert error["error"]["code"] == "off"
    audit.flush()
    rows = [json.loads(line) for file in (tmp_path / "audit").glob("*.jsonl")
            for line in file.read_text(encoding="utf-8").splitlines()]
    assert sum(row.get("summary") == "Engine share (200)" for row in rows) == 1
    assert not site.requests


def test_engine_capability_required(site):
    key = {connection_keys.HEADER: engine_connection(on=False)}
    check(site.client.get(ENGINE, headers=key), 403)
    check(site.client.post(ENGINE + "/reports", headers=key, json=DRAFT), 403)
    assert not site.service.list_reports() and not site.requests


@pytest.mark.parametrize("failure", ["missing", "expired", "server", "offline", "timeout", "mismatched"])
def test_uncertain_login_is_retried(site, failure, monkeypatch):
    key = site.queue()
    manager = site.connect
    auth = manager.auth.copy()
    if failure == "missing":
        site.client.app.state.connect_manager = None
    elif failure == "expired":
        manager.auth["expires_at"] = 1
    elif failure == "server":
        manager.failure = ConnectError(503, "unavailable", "fake-login-failure")
    elif failure == "offline":
        manager.failure = OSError("offline")
    elif failure == "timeout":
        async def wait(relay):
            await asyncio.Event().wait()
        monkeypatch.setattr(api, "_LOGIN_TIMEOUT", 0.05)
        monkeypatch.setattr(manager, "_require_access_token", wait)
    else:
        async def mismatch(relay):
            return relay, "fake-different-token", manager.auth
        monkeypatch.setattr(manager, "_require_access_token", mismatch)
    site.service.run_once()
    assert not site.requests
    row = site.service.get(key)
    assert row["status"] == "queued" and row["with_account"]
    site.client.app.state.connect_manager = manager
    manager.auth, manager.failure = auth, None
    if failure in ("timeout", "mismatched"):
        monkeypatch.delattr(manager, "_require_access_token")
    site.now += 60
    site.service.run_once()
    assert len(site.requests) == 1 and "Authorization" in site.requests[0].headers


@pytest.mark.parametrize("change", ["before", "after", "wrong_record", "changed_user", "sign_in_again"])
def test_other_relays_and_changed_sign_ins_never_supply_a_token(site, change):
    manager = site.connect
    if change == "before":
        manager.relay = OTHER
        assert site.service.settings()["account"] is None
    key = site.queue()
    if change == "after":
        manager.relay = OTHER
    elif change == "wrong_record":
        manager.auth["relay_url"] = OTHER
    elif change == "changed_user":
        manager.auth["account"]["user_id"] = "someone-else"
    elif change == "sign_in_again":
        manager.failure = ConnectError(401, "not_signed_in", "Sign in again")
    site.service.run_once()
    sent, = site.requests
    assert "Authorization" not in sent.headers and not site.service.get(key)["with_account"]
    assert all(relay == RELAY for relay, _ in manager.refreshes)
    if change in ("before", "after"):
        assert not manager.refreshes


def test_private_fields_stay_out_of_errors_audit_and_logs(site, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    c = site.client
    key = engine_connection()
    headers = {connection_keys.HEADER: key}
    engine = TestClient(c.app, **LOCAL)
    engine.portal = c.portal
    human(c)
    errors = []
    for body in (["private-incident-text"], {**DRAFT, "extra": "private-incident-text"},
                 {**DRAFT, "agent": {"provider": [], "model": "private-incident-text"}}):
        errors.append(check(c.post(REPORTS, json=body), 422))
        errors.append(check(engine.post(ENGINE + "/reports", headers=headers, json=body), 422))
    errors.append(check(c.post(REPORTS, content=b'{"private-incident-text":'), 422))
    errors.append(check(c.put(SHARE, json={"self": "private-incident-text"}), 422))
    item = check(engine.post(ENGINE + "/reports", headers=headers, json=DRAFT))
    path = REPORTS + "/" + item["id"]
    errors.append(check(c.patch(path, json={"report_id": "private-incident-text"}), 422))
    card = check(c.patch(path, json={"excerpt": True}))
    errors.append(check(c.post(path + "/send", json={"digest": card["digest"], "extra": 1}), 422))
    assert all(e["detail"] == "invalid" for e in errors)
    check(c.post(path + "/send", json={"digest": card["digest"]}))
    site.service.run_once()
    install = site.requests[0].headers["X-Nabla-Install"].split(".")[1]

    def fail(request):
        raise httpx.ReadTimeout(install + DRAFT["title"], request=request)

    site.service._transport = httpx.MockTransport(fail)
    errors.append(check(c.delete(SHARE), 503))
    assert errors[-1] == {"detail": "try_again"}
    audit.flush()
    ledger = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "audit").rglob("*.jsonl"))
    assert "Engine share.reports" in ledger
    combined = caplog.text + ledger + json.dumps(errors)
    for marker in (TEST_API_TOKEN, key, install, site.connect.auth["access_token"], DRAFT["title"],
                   DRAFT["happened"], DRAFT["excerpt"]):
        assert marker not in combined


def test_tailnet_login_can_read_and_draft_only(site, monkeypatch):
    monkeypatch.setenv("NABLA_TRUST_TAILSCALE", "1")
    monkeypatch.setenv("NABLA_TRUST_TAILSCALE_USERS", "owner@example.test")
    headers = {"Tailscale-User-Login": "owner@example.test", "X-Forwarded-For": "100.101.102.103",
               "X-Forwarded-Host": "my-pc.tailnet.ts.net"}
    check(site.client.get(SHARE, headers=headers))
    item = check(site.client.post(REPORTS, headers=headers, json=DRAFT))
    assert json.loads(site.service.get(item["id"])["outgoing"])["by"] == "agent"
    denials(site.client, site, 403, headers)


def test_lifespan_runs_one_worker_and_closes_before_connect(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    app = create_app()
    manager = Connect()
    app.state.connect_manager = manager
    started, release, idle = threading.Event(), threading.Event(), threading.Event()
    requests = []
    real_build = api.build

    def block(request):
        requests.append(request)
        started.set()
        assert release.wait(15)
        return httpx.Response(503)

    def observed(app, loop):
        assert manager.events == ["connect"]
        service = real_build(app, loop)
        service._transport = httpx.MockTransport(block)
        run, close = service.run_once, service.close

        def cycle():
            run()
            idle.set()

        def finish():
            close()
            manager.events.append("close")

        service.run_once, service.close = cycle, finish
        return service

    monkeypatch.setattr(api, "build", observed)
    with ThreadPoolExecutor(max_workers=1) as pool:
        client = TestClient(app, **LOCAL)
        client.__enter__()
        service = app.state.problem_reports
        try:
            assert idle.wait(5)
            worker = service._worker
            service.start()
            assert worker is service._worker and worker.is_alive()
            assert not requests and not manager.loads and not manager.refreshes
            human(client)
            item = check(client.post(REPORTS, json=DRAFT))
            path = REPORTS + "/" + item["id"]
            digest = check(client.get(path))["digest"]
            check(client.post(path + "/send", json={"digest": digest}))
            assert started.wait(5)
        finally:
            try:
                pool.submit(client.__exit__, None, None, None).result(timeout=2)
            finally:
                release.set()
                service.close()
        assert manager.events[:3] == ["connect", "close", "stop"]
        assert service.get(item["id"])["status"] == "queued"
        assert len(requests) == 1


def test_worker_start_failure_keeps_app_available(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    app = create_app()
    app.state.connect_manager = Connect()

    def failed(*args):
        raise OSError("private-incident-text")

    monkeypatch.setattr(api.ProblemReports, "start", failed)
    with TestClient(app, **LOCAL) as c:
        assert c.get("/health").status_code == 200
        assert check(c.get(SHARE, headers=TOKEN), 503) == {"detail": "unavailable"}
    assert "private-incident-text" not in caplog.text


def test_cli_calls_owner_routes_without_sending(site, monkeypatch, capsys):
    from backend import cli, cli_api

    real = cli_api.Client
    calls = []

    def handle(request):
        assert request.url.host == "127.0.0.1" and request.url.port == 38129
        assert request.headers.get("Authorization") == TOKEN["Authorization"]
        calls.append((request.method, request.url.path))
        response = site.client.request(request.method, request.url.path, headers=TOKEN, content=request.content)
        return httpx.Response(response.status_code, json=response.json())

    monkeypatch.setenv("NABLA_API_URL", LOCAL["base_url"])
    monkeypatch.setattr(cli_api, "Client", lambda base: real(base, transport=httpx.MockTransport(handle)))
    parser = cli._build_parser("report")

    def run(*args):
        command = parser.parse_args(["report", *args])
        return command.fn(command)

    assert run("new", "--title", "Lost reply", "--happened", "Reply disappeared", "--step", "Reload") == 0
    result = capsys.readouterr()
    key = json.loads(result.out)["id"]
    assert result.err.strip() == "Open Nabla to review and send it."
    assert run("list") == 0 and json.loads(capsys.readouterr().out)[0]["id"] == key
    assert run("show", key) == 0
    card = json.loads(capsys.readouterr().out)
    body = json.loads(card["outgoing"])
    assert body["by"] == "agent" and body["steps"] == ["Reload"] and card["status"] == "waiting"
    with pytest.raises(SystemExit):
        run("send", key)
    assert run("show", "../service") == 2
    monkeypatch.setenv("NABLA_API_URL", OTHER)
    assert run("list") == 2
    site.service.run_once()
    assert calls == [("POST", REPORTS), ("GET", REPORTS), ("GET", REPORTS + "/" + key)]
    assert not site.requests


def test_cli_old_server_refusal_never_echoes_input(monkeypatch, capsys):
    from backend import cli, cli_api

    class OldServer:
        def __init__(self, base):
            pass

        def post(self, path, data):
            raise cli_api.ApiError(404, data["happened"])

        def close(self):
            pass

    monkeypatch.setenv("NABLA_API_URL", LOCAL["base_url"])
    monkeypatch.setattr(cli_api, "Client", OldServer)
    args = cli._build_parser("report").parse_args(["report", "new", "--title", "Oops", "--happened", DRAFT["happened"]])
    assert args.fn(args) == 1
    output = capsys.readouterr()
    assert not output.out and "404" in output.err and DRAFT["happened"] not in output.err


def test_connect_not_ready_when_approved_does_not_mean_signed_out(site):
    site.client.app.state.connect_manager = None
    assert site.service.settings()["account"] is None
    key = site.queue()
    site.service.run_once()
    assert not site.requests
    assert site.service.get(key)["status"] == "queued"
    site.client.app.state.connect_manager = site.connect
    site.now += 60
    site.service.run_once()
    # 승인할 때 보지 못한 계정은 나중에도 붙이지 않는다.
    assert len(site.requests) == 1 and "Authorization" not in site.requests[0].headers
    assert not site.service.get(key)["with_account"]


def test_unknown_fields_cannot_dismiss_or_erase(site):
    c = site.client
    human(c)
    key = check(c.post(REPORTS, json=DRAFT))["id"]
    path = REPORTS + "/" + key
    for method, url in (("POST", path + "/dismiss"), ("DELETE", SHARE)):
        assert check(c.request(method, url, json={"unexpected": "private-incident-text"}), 422) == {"detail": "invalid"}
    assert check(c.get(path))["status"] == "waiting"
    assert not site.requests
