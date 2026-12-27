"""에이전트 자기 설정의 앱 REST(`/api/apps/native/...`) — 문(세션 · 사람 확인 · 로컬 UI), 오류 모양, 터미널 단계.

실제 CLI 와 터미널은 띄우지 않는다. 명령 이음매는 가짜로 argv 만 적고, `agent_login.start` 는 가짜 세션을 낸다. 가짜 start 는 실행 중인
이벤트 루프를 요구한다 — 터미널을 여는 라우트가 `async def` 가 아니면(스레드에서 열면) 여기서 깨진다.
"""
from __future__ import annotations

import asyncio
import json
import subprocess

import pytest
from starlette.testclient import TestClient

from backend import agent_login, app_catalog, app_directory, approval_policy, atomic_io, harness_catalog, native_apps, roster
from backend.harness_inventory import safe
from backend.main import create_app

pytestmark = pytest.mark.no_api_auth
TOKEN = "nabla-test-api-token-0123456789abcdefghijklm"
BEARER = {"Authorization": "Bearer " + TOKEN}
LOCAL = {"Origin": "http://localhost:5173", "Sec-Fetch-Site": "same-origin"}
NOTION = "https://mcp.notion.com/mcp"
NOTION_ADD = ("claude", "mcp", "add", "-s", "user", "-t", "http", "notion", NOTION)


class Shell:
    def __init__(self):
        self.writes: list[tuple[str, ...]] = []
        self.answers: dict[tuple[str, ...], tuple[int, str, str]] = {}

    def __call__(self, argv, *, env, cwd, timeout, source="harness_inventory"):
        call = (safe.exe_name(argv[0]), *argv[1:])
        reads = {("claude", "plugin", "list", "--json"): "[]", ("codex", "plugin", "list", "--json"): '{"installed": []}',
                 ("codex", "mcp", "list", "--json"): "[]",
                 ("claude", "mcp", "list"): f"notion: {NOTION} (HTTP) - \u2714 Connected\n"}
        if call in reads:
            return subprocess.CompletedProcess(argv, 0, reads[call], "")
        assert source == "native_apps", call
        self.writes.append(call)
        rc, out, err = self.answers.get(call, (0, "", ""))
        return subprocess.CompletedProcess(argv, rc, out, err)


def _doc(agent_id: str) -> dict:
    return {"id": agent_id, "name": agent_id.title(), "runtime": "cli", "provenance": {"source": "harness-catalog"},
            "engine": {"model_id": agent_id, "command": agent_id}}


@pytest.fixture
def world(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "KIMI_CODE_HOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path / "data"))
    docs = {agent: _doc(agent) for agent in ("claude", "codex", "kimi")}
    monkeypatch.setattr(roster, "get_agent", lambda aid: docs.get(aid))
    monkeypatch.setattr(roster, "model_entry", lambda doc: None)
    monkeypatch.setattr(harness_catalog, "installed_path", lambda name: f"C:\\fake\\{name}.exe")
    shell = Shell()
    monkeypatch.setattr(native_apps.context, "run_command", shell)
    return {"home": home, "shell": shell}


@pytest.fixture
def client(world):
    with TestClient(create_app(), base_url="http://localhost:8000", client=("127.0.0.1", 50000)) as c:
        yield c


@pytest.fixture
def opened(monkeypatch):
    calls = []

    class Session:
        def __init__(self, plan):
            self.plan = plan

        def info(self):
            return {"id": "native-1", "label": self.plan.label, "login": self.plan.agent_id, "alive": True}

    def start(plan, cols=None, rows=None, *, loop=None):
        assert loop is not None and loop.is_running()
        with pytest.raises(RuntimeError):
            asyncio.get_running_loop()
        calls.append((plan, cols, rows))
        return Session(plan)

    monkeypatch.setattr(agent_login, "start", start)
    return calls


def _session(client) -> dict:
    status, raw = client.app.state.api_auth.login(TOKEN, "Native apps fixture")
    assert status == 200
    return {"Cookie": f"{client.app.state.api_auth.cookie_name}={raw}"}


def _policy(mode: str) -> None:
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": mode})


def _added(world, url: str = NOTION) -> None:
    (world["home"] / ".claude.json").write_text(json.dumps({"mcpServers": {"notion": {"type": "http", "url": url}}}),
                                                encoding="utf-8")


def test_view_is_a_plain_read(client):
    response = client.get("/api/apps/native/claude", headers=BEARER)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["supported"], body["family"], body["harness_name"]) == (True, "claude", "Claude Code")
    assert [row["app"] for row in body["apps"]] == [app["id"] for app in (*app_catalog.list_apps(), *app_directory.list_apps())]
    assert client.get("/api/apps/native/nobody", headers=BEARER).json() == {"detail": "Agent not found"}
    assert client.get("/api/apps/native/claude").status_code == 401


@pytest.mark.parametrize("mode", ["none", "all"])
def test_add_needs_a_browser_session_in_every_policy(client, world, mode):
    _policy(mode)
    refused = client.post("/api/apps/native/claude/notion", headers=BEARER, json={})
    assert refused.status_code == 403 and refused.json()["needs"] == "session"
    assert world["shell"].writes == []
    added = client.post("/api/apps/native/claude/notion", headers=_session(client), json={})
    assert added.status_code == 200, added.text
    assert set(added.json()) == {"view"} and world["shell"].writes == [NOTION_ADD]


@pytest.mark.parametrize(("mode", "token_allowed"), [("none", True), ("all", False)])
def test_remove_follows_the_human_check(client, world, mode, token_allowed):
    _added(world)
    _policy(mode)
    response = client.delete("/api/apps/native/claude/notion", headers=BEARER)
    if token_allowed:
        assert response.status_code == 200, response.text
    else:
        assert response.status_code == 403 and response.json()["needs"] == "session"
        assert world["shell"].writes == []
        assert client.delete("/api/apps/native/claude/notion", headers=_session(client)).status_code == 200
    assert world["shell"].writes[-1] == ("claude", "mcp", "remove", "-s", "user", "notion")


def test_check_follows_the_human_check_and_needs_a_live_check(client, world):
    _added(world)
    _policy("all")
    assert client.post("/api/apps/native/claude/check", headers=BEARER).status_code == 403
    _policy("none")
    checked = client.post("/api/apps/native/claude/check", headers=BEARER)
    assert checked.status_code == 200, checked.text
    view = checked.json()["view"]
    assert view["live"]["checked_at"] is not None
    assert next(r for r in view["apps"] if r["app"] == "notion")["status"] == "connected"
    assert client.post("/api/apps/native/kimi/check", headers=BEARER).status_code == 400
    assert client.post("/api/apps/native/nobody/check", headers=BEARER).status_code == 404


def test_sign_in_needs_a_session_and_the_local_ui(client, world, opened):
    _added(world)
    session = _session(client)
    assert client.post("/api/apps/native/claude/notion/sign-in", headers=BEARER).status_code == 403
    assert client.post("/api/apps/native/claude/notion/sign-in", headers=session).status_code == 403
    cross = {**session, "Origin": "http://localhost:5173", "Sec-Fetch-Site": "cross-site"}
    assert client.post("/api/apps/native/claude/notion/sign-in", headers=cross).status_code == 403
    assert opened == []
    response = client.post("/api/apps/native/claude/notion/sign-in", headers={**session, **LOCAL}, json={"cols": 90})
    assert response.status_code == 200, response.text
    terminal = response.json()["terminal"]
    assert terminal["opened"] is True and terminal["id"] == "native-1"
    plan, cols, rows = opened[0]
    assert plan.argv[1:] == ("mcp", "login", "notion") and (cols, rows) == (90, None)
    note = client.post("/api/apps/native/kimi/notion/sign-in", headers={**session, **LOCAL})
    assert note.status_code == 200 and note.json() == {"note": "In Kimi, run /mcp-config login notion to sign in to Notion."}


def test_terminal_add_opens_on_the_event_loop_with_the_window_size(client, world, opened):
    response = client.post("/api/apps/native/codex/notion", headers={**_session(client), **LOCAL},
                           json={"options": {}, "cols": 100, "rows": 30})
    assert response.status_code == 200, response.text
    assert response.json()["terminal"]["opened"] is True
    plan, cols, rows = opened[0]
    assert plan.argv[1:] == ("mcp", "add", "notion", "--url", NOTION) and (cols, rows) == (100, 30)
    assert world["shell"].writes == []


def test_terminal_add_from_outside_the_local_ui_is_refused_before_opening(client, world, opened):
    response = client.post("/api/apps/native/codex/notion", headers=_session(client), json={})
    assert response.status_code == 403 and opened == []


def test_error_shapes(client, world, monkeypatch):
    session = _session(client)
    unknown = client.post("/api/apps/native/claude/no-such-app", headers=session, json={})
    assert unknown.status_code == 404 and unknown.json() == {"detail": "App not found"}
    missing = client.post("/api/apps/native/claude/filesystem", headers=session, json={"options": {}})
    assert missing.status_code == 400 and missing.json() == {"detail": "Folder is required"}
    bad = client.post("/api/apps/native/claude/notion", headers=session, json={"options": ["x"]})
    assert bad.status_code == 400
    _added(world, "https://other.example/mcp")
    conflict = client.post("/api/apps/native/claude/notion", headers=session, json={})
    assert conflict.status_code == 409 and conflict.json() == {"detail": "Claude Code already has a different server named notion"}
    world["shell"].answers[("claude", "mcp", "add", "-s", "user", "playwright", "--", "npx", "@playwright/mcp@latest", "--isolated", "--headless")] = (
        1, "", "Error: something broke at https://example.com/x?token=fake-quux\nmore\n")
    failed = client.post("/api/apps/native/claude/playwright", headers=session, json={})
    detail = failed.json()["detail"]
    assert failed.status_code == 502
    assert detail == "Setup failed. Try again."
    assert "exited with code" not in detail and "fake-quux" not in detail and "\n" not in detail

    def broken(plan, cols=None, rows=None, *, loop=None):
        raise OSError("no console")

    monkeypatch.setattr(agent_login, "start", broken)
    closed = client.post("/api/apps/native/codex/notion", headers={**session, **LOCAL}, json={})
    assert closed.status_code == 503 and closed.json() == {"detail": "Could not open the local terminal"}
