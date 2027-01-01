"""Chat 에 쓸 엔진(D672)의 라우트 끝에서 끝까지 - 진짜 앱(`create_app()`)의 미들웨어 · 허용표 · 처리기를 지난다.

엔진의 길 `GET /api/connections/{conn}/engine/engines` 는 그 연결의 열쇠만 받고 호출 줄(`engine.call`)을 남긴다. 사람의 길은 목록(이 PC 주인) · `Use in Chat` ·
Power 비춤(사람 확인 문)이고, Agent Hub 의 설정 화면 주소는 `POST /api/engine/embed {engine}` 다. 엔진은 이 파일이 띄우는 **가짜 엔진 서버**(운영체제가 고른
루프백 포트)다 - `GET /api/nabla/engines` 와 `POST /api/nabla/embed-ticket` 만 답하고, 비밀 머리가 맞는지만 적는다.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from starlette.testclient import TestClient

from backend import agent_status, audit, chat_engine, chat_engines, connection_keys, roster_api
from backend.main import create_app
from conftest import TEST_API_TOKEN

from _chat_engine_world import account, world

pytestmark = pytest.mark.no_api_auth

CONN = chat_engine.CONNECTION_ID
LOCAL = {"base_url": "http://127.0.0.1:8100", "client": ("127.0.0.1", 50000)}
TOKEN = {"Authorization": "Bearer " + TEST_API_TOKEN}
LISTING = {"drivers": [{"driver": d, "displayName": d, "defaultInstanceId": d, "secondAccounts": d in ("claudeAgent", "codex")}
                       for d in ("claudeAgent", "codex", "antigravity", "muse")]
           + [{"driver": "acpRegistry", "displayName": "ACP Registry", "defaultInstanceId": None, "secondAccounts": False}],
           "instances": [{"instanceId": "codex", "driver": "codex", "kind": "default", "displayName": None, "enabled": True, "installed": True,
                          "version": "0.170.0", "status": "ready", "message": "Uses C:\\synthetic\\home", "auth": "authenticated", "authLabel": "ChatGPT Plus",
                          "signInInChat": False, "running": False, "listed": True, "pendingEnabled": None},
                         {"instanceId": "gemini_cli", "driver": "acpRegistry", "kind": "added", "displayName": "Gemini CLI", "enabled": False, "installed": True,
                          "version": None, "status": "warning", "message": None, "auth": "unknown", "authLabel": None, "signInInChat": True,
                          "running": False, "listed": True, "pendingEnabled": None}],
           "keepAwake": False, "runningKnown": True, "appliedRevision": "r9"}


class FakeEngine:
    def __init__(self, secret: str):
        self.secret, self.tickets, self.reads = secret, [], 0
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, status: int, doc: dict) -> None:
                data = json.dumps(doc).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path == chat_engines.LISTING_PATH and self.headers.get(chat_engine.EMBED_HEADER) == owner.secret:
                    owner.reads += 1
                    self._send(200, LISTING)
                else:
                    self._send(404, {})

            def do_POST(self):
                if self.path != chat_engine.EMBED_TICKET_PATH or self.headers.get(chat_engine.EMBED_HEADER) != owner.secret:
                    self._send(403, {})
                    return
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}") if length else {}
                owner.tickets.append(body)
                engine = body.get("engine")
                self._send(200, {"path": f"/nabla/engines/{engine}#token=synthetic-ticket" if engine else "/#token=synthetic-ticket"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.origin = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def root(tmp_path, monkeypatch):
    return world(tmp_path, monkeypatch)


@pytest.fixture
def client(root):
    return TestClient(create_app(), **LOCAL)


@pytest.fixture
def engine(root, monkeypatch):
    chat_engine.setup()
    fake = FakeEngine(chat_engine.read_embed_secret())
    monkeypatch.setenv(chat_engine.SERVER_ORIGIN_ENV, fake.origin)
    yield fake
    fake.close()


def session(client) -> dict:
    store = client.app.state.api_auth
    status, raw = store.login(TEST_API_TOKEN, "pytest human")
    assert status == 200 and raw
    return {"Cookie": f"{store.cookie_name}={raw}"}


def calls(root) -> list[dict]:
    audit.flush()
    out = []
    for path in sorted((root / "audit").glob("*.jsonl")):
        out += [row for row in map(json.loads, path.read_text(encoding="utf-8").splitlines()) if row.get("kind") == chat_engine.ENGINE_CALL]
    return out


def test_the_engine_reads_the_engine_list_with_its_key_and_the_call_is_audited_without_the_message(client, root, engine):
    key = chat_engine.key_file().read_text(encoding="utf-8").strip()
    folder = account("claude-team", root)
    got = client.get(f"/api/connections/{CONN}/engine/engines", headers={connection_keys.HEADER: key})
    assert got.status_code == 200, got.text
    body = got.json()
    by = {row["instanceId"]: row for row in body["engines"]}
    assert set(body) == {"revision", "engines", "keepAwake"}
    assert set(by) == {"claudeAgent", "hub-claude-work", "codex", "antigravity", "muse", "hub-claude-team", "gemini_cli"}
    assert by["hub-claude-team"]["homePath"] == str(folder) and by["gemini_cli"]["enabled"] is False and by["muse"]["enabled"] is False
    rows = [row for row in calls(root) if "Engine engines (200)" in json.dumps(row, ensure_ascii=False)]
    assert rows and "synthetic" not in json.dumps(rows) and str(folder) not in json.dumps(rows)


def test_a_token_or_session_cannot_read_the_engine_list_as_the_engine(client, engine):
    for headers in (TOKEN, session(client)):
        refused = client.get(f"/api/connections/{CONN}/engine/engines", headers=headers)
        assert refused.status_code == 403 and refused.json()["error"]["code"] == "connection_key_required"


def test_setup_refusal_is_row_data_on_both_control_routes(client, engine, monkeypatch):
    monkeypatch.setattr(agent_status, "installation", lambda doc, **kwargs: (doc["id"] != "codex", None))
    headers = {connection_keys.HEADER: chat_engine.key_file().read_text(encoding="utf-8").strip()}
    agents = client.get(f"/api/connections/{CONN}/engine/agents", headers=headers)
    engines = client.get(f"/api/connections/{CONN}/engine/engines", headers=headers)
    assert agents.status_code == engines.status_code == 200
    assert "Retry-After" not in agents.headers and "Retry-After" not in engines.headers
    agent = next(row for row in agents.json()["installed"] if row["agentId"] == "codex")
    instance = next(row for row in engines.json()["engines"] if row["instanceId"] == "codex")
    assert instance["enabled"] is False and instance["refusal"] == agent["refusal"]
    assert agent["refusal"]["code"] == "not_installed"


@pytest.mark.parametrize("wait, enabled", [(5.0, True), (0.05, False)])
def test_the_engine_hears_of_an_account_after_its_first_sign_in_check(client, engine, monkeypatch, wait, enabled):
    """앱이 막 떠 로그인을 확인하는 중이면 그 확인을 잠깐 기다려 답한다 - 늦으면 꺼짐이다."""
    checked = threading.Event()
    real = chat_engines.setup_refusal
    monkeypatch.setattr(chat_engines, "setup_refusal", lambda doc: real(doc) if doc["id"] != "codex" or checked.is_set()
                        else chat_engine._refusal("account_unverified", "Checking sign-in"))
    monkeypatch.setattr(roster_api, "_first_answer_missing", lambda doc: doc["id"] == "codex" and not checked.is_set())
    answered = threading.Event()                                                 # 늦는 확인은 엔진이 답을 받은 뒤에 끝난다 - 초로 재면 바쁜 PC 에서 갈린다
    monkeypatch.setattr(roster_api, "_refill", lambda doc: (answered.wait(0.3 if enabled else 30), checked.set()))
    monkeypatch.setattr(roster_api, "_status_refresh", {})
    monkeypatch.setattr(chat_engines, "FIRST_CHECK_WAIT", wait)
    headers = {connection_keys.HEADER: chat_engine.key_file().read_text(encoding="utf-8").strip()}
    engines = client.get(f"/api/connections/{CONN}/engine/engines", headers=headers).json()["engines"]
    answered.set()
    codex = next(row for row in engines if row["instanceId"] == "codex")
    assert codex["enabled"] is enabled and (codex.get("refusal") or {}).get("code") == (None if enabled else "account_unverified")
    assert checked.wait(5)                                                       # 뒤 확인이 다음 시험의 세계로 새지 않는다


@pytest.mark.parametrize("route", ["agents", "engines"])
def test_one_engine_read_checks_each_account_once(client, engine, monkeypatch, route):
    """엔진은 두 목록을 10초마다 읽는다 - 가장 비싼 계정 확인은 한 조회에 한 번이다(D797)."""
    asked, real = [], chat_engines.setup_refusal
    monkeypatch.setattr(chat_engines, "setup_refusal", lambda doc: asked.append(doc["id"]) or real(doc))
    headers = {connection_keys.HEADER: chat_engine.key_file().read_text(encoding="utf-8").strip()}
    assert client.get(f"/api/connections/{CONN}/engine/{route}", headers=headers).status_code == 200
    assert "codex" in asked and len(asked) == len(set(asked))


def test_agent_hub_reads_and_switches_engines(client, root, engine):
    got = client.get("/api/engine/engines", headers=TOKEN)
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["engine"]["state"] == "ready" and body["appliedRevision"] == "r9" and "homePath" not in got.text
    codex = next(e for e in body["engines"] if e["instanceId"] == "codex")
    assert codex["useInChat"] is True and codex["instance"]["authLabel"] == "ChatGPT Plus"
    off = client.put("/api/engine/engines/codex", headers=session(client), json={"enabled": False})
    assert off.status_code == 200, off.text
    assert next(e for e in off.json()["engines"] if e["instanceId"] == "codex")["useInChat"] is False
    bad = client.put("/api/engine/engines/nabla-helper", headers=session(client), json={"enabled": True})
    assert bad.status_code == 404
    awake = client.put("/api/engine/keep-awake", headers=session(client), json={"enabled": True})
    assert awake.status_code == 200 and awake.json() == {"keepAwake": True}


def test_a_connection_key_cannot_switch_engines(client, engine):
    key = chat_engine.key_file().read_text(encoding="utf-8").strip()
    for path, body in (("/api/engine/engines/codex", {"enabled": False}), ("/api/engine/keep-awake", {"enabled": True})):
        refused = client.put(path, headers={connection_keys.HEADER: key}, json=body)
        assert refused.status_code in (401, 403), refused.text
    assert client.get("/api/engine/engines", headers={connection_keys.HEADER: key}).status_code in (401, 403)


def test_embed_opens_an_engine_setup_page(client, engine):
    got = client.post("/api/engine/embed", headers=session(client), json={"engine": "codex"})
    assert got.status_code == 200, got.text
    assert got.json() == {"url": "/api/runtime/nabla/engines/codex#token=synthetic-ticket"}   # 단일 출처(D685 M3)
    assert engine.tickets == [{"engine": "codex"}]
    added = client.post("/api/engine/embed", headers=session(client), json={"engine": "add"})
    assert added.status_code == 200 and engine.tickets[-1] == {"engine": "add"}
    for bad in ({"engine": "nabla-helper"}, {"engine": "codex", "threadId": "t-1"}, {"engine": "../x"}):
        refused = client.post("/api/engine/embed", headers=session(client), json=bad)
        assert refused.status_code == 400, refused.text
    assert len(engine.tickets) == 2


def test_a_corrupt_chat_engines_file_fails_closed_across_control_and_owner_routes(client, root, engine):
    """`config/chat-engines.json` 이 깨지면 엔진 폴링 · 주인 목록 모두 꺼짐으로 닫고 파일을 덮지 않으며, 스위치 · keep-awake 쓰기는 409 `settings_unreadable` 이다."""
    key = chat_engine.key_file().read_text(encoding="utf-8").strip()
    assert client.put("/api/engine/engines/codex", headers=session(client), json={"enabled": False}).status_code == 200
    assert client.put("/api/engine/keep-awake", headers=session(client), json={"enabled": True}).status_code == 200
    path = chat_engines._store_path()
    saved = path.read_bytes()
    damaged = b'{"schema": 1, "engines": {"codex": {"enabled": false'
    path.write_bytes(damaged)

    ctrl = client.get(f"/api/connections/{CONN}/engine/engines", headers={connection_keys.HEADER: key})
    assert ctrl.status_code == 200, ctrl.text
    assert ctrl.json()["keepAwake"] is None and not any(row["enabled"] for row in ctrl.json()["engines"])
    assert path.read_bytes() == damaged

    owner = client.get("/api/engine/engines", headers=TOKEN)
    assert owner.status_code == 200, owner.text
    assert owner.json()["keepAwake"] is None
    assert not any(row["enabled"] or row["useInChat"] for row in owner.json()["engines"])
    assert not any(a["useInChat"] for a in owner.json()["agents"].values())
    assert path.read_bytes() == damaged

    for route, payload in (("/api/engine/engines/codex", {"enabled": True}), ("/api/engine/keep-awake", {"enabled": False})):
        refused = client.put(route, headers=session(client), json=payload)
        assert refused.status_code == 409 and refused.json()["error"]["code"] == "settings_unreadable", refused.text
    assert path.read_bytes() == damaged

    path.write_bytes(saved)
    restored = client.get(f"/api/connections/{CONN}/engine/engines", headers={connection_keys.HEADER: key}).json()
    by = {row["instanceId"]: row for row in restored["engines"]}
    assert restored["keepAwake"] is True and by["codex"]["enabled"] is False and by["claudeAgent"]["enabled"] is True


def test_engine_claude_usage_flows_to_usage_api_and_agent_kit_when_oauth_returns_429(
    client, root, engine, monkeypatch, unsealed_usage_snapshot
):
    """백엔드 OAuth 조회가 429 로 실패해도 엔진 목록의 30% 남음 값이 `/api/usage` 와 `nabla_agent_kit` swarm 줄에 `30% left` 로 나온다."""
    import urllib.error
    from datetime import datetime, timedelta, timezone
    from backend import usage, usage_ledger, usage_sources
    from _optional import has

    now = datetime(2026, 12, 31, 4, 54, 0, tzinfo=timezone.utc)

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    monkeypatch.setattr(usage, "datetime", FixedDateTime)
    monkeypatch.setattr(usage.time, "monotonic", lambda: now.timestamp())
    monkeypatch.setattr(usage, "_FORCE_MIN_INTERVAL", 0.0)
    second_dir = account("claude-2", root)
    default_creds = root.parent / "home" / ".claude" / ".credentials.json"
    for folder, sign_in in ((default_creds.parent, "default"), (second_dir, "second")):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {"accessToken": sign_in}}), encoding="utf-8")
    monkeypatch.setattr(usage, "_claude_creds_path", lambda: default_creds)
    monkeypatch.setattr(usage, "_official_claude_email", lambda *a, **kw: None)
    monkeypatch.setattr(usage_ledger, "aggregate", lambda agents: {"by_agent": {}, "by_model": {}, "days": []})
    for name in ("codex", "kimi", "grok", "antigravity"):
        monkeypatch.setattr(usage, name + "_usage", lambda force=False: {"status": "no_data", "windows": []})
    for name in ("cursor", "gemini"):
        monkeypatch.setattr(usage_sources, name + "_usage", lambda force=False: {"status": "no_data", "windows": []})
    monkeypatch.setattr(usage_sources, "grok_billing", lambda: {"status": "ok"})

    oauth_calls = []

    def fail_429(token):
        oauth_calls.append(token)
        raise urllib.error.HTTPError("https://example.invalid", 429, "rate limited", {"Retry-After": "3600"}, None)

    monkeypatch.setattr(usage, "_fetch_claude_usage", fail_429)

    checked_at = (now - timedelta(minutes=3)).isoformat()
    resets = (now + timedelta(days=3)).isoformat()
    listing_with_usage = {
        **LISTING,
        "instances": [
            *LISTING["instances"],
            {
                "instanceId": "claudeAgent", "driver": "claudeAgent", "kind": "default", "displayName": None,
                "enabled": True, "installed": True, "version": "2.1.314", "status": "ready", "checkedAt": checked_at,
                "message": None, "auth": "authenticated", "authLabel": "Claude Max", "signInInChat": False,
                "running": False, "listed": True, "pendingEnabled": None,
                "usageLimits": {
                    "checkedAt": checked_at,
                    "windows": [{"id": "seven_day", "label": "Weekly", "usedPercent": 70, "resetsAt": resets}],
                },
            },
            {
                "instanceId": "hub-claude-2", "driver": "claudeAgent", "kind": "second", "displayName": "Claude Code (claude-2)",
                "enabled": True, "installed": True, "version": "2.1.314", "status": "ready", "checkedAt": checked_at,
                "message": None, "auth": "authenticated", "authLabel": "Claude Max", "signInInChat": False,
                "running": False, "listed": True, "pendingEnabled": None,
                "usageLimits": {
                    "checkedAt": checked_at,
                    "windows": [{"id": "seven_day", "label": "Weekly", "usedPercent": 70, "resetsAt": resets}],
                },
            },
        ],
    }
    monkeypatch.setitem(globals(), "LISTING", listing_with_usage)

    resp = client.get("/api/usage", headers=TOKEN)
    assert resp.status_code == 200, resp.text
    accounts = {a["id"]: a for a in resp.json()["accounts"]}
    assert accounts["claude"]["status"] == "ok" and accounts["claude"]["windows"][0]["percent"] == 70.0
    assert accounts["claude:agent-claude-2"]["status"] == "ok" and accounts["claude:agent-claude-2"]["windows"][0]["percent"] == 70.0
    assert oauth_calls == []
    reads_after_live = engine.reads
    assert reads_after_live == 1

    # cached=1 은 바깥(엔진·OAuth)을 부르지 않고 같은 값을 낸다.
    cached_resp = client.get("/api/usage?cached=1", headers=TOKEN)
    assert cached_resp.status_code == 200
    assert engine.reads == reads_after_live and oauth_calls == []
    cached_accounts = {a["id"]: a for a in cached_resp.json()["accounts"]}
    assert cached_accounts["claude:agent-claude-2"]["windows"][0]["percent"] == 70.0

    if has("backend.agent_kit", "backend.swarm_launch"):
        from backend import agent_kit

        kit = agent_kit.recommend(["Review the pull request"], for_swarm=True)
        swarm_agents = {a["id"]: a for a in kit["swarm"]["agents"]}
        assert "30% left" in swarm_agents["claude-2"]["usage"], swarm_agents
        assert "30% left" in swarm_agents["claude"]["usage"], swarm_agents
        assert engine.reads == reads_after_live and oauth_calls == []

    # 구독이 끝나 거절된 계정은 창에 여유가 있어도 일을 받지 못한다(D906) - 팀과 스웜이 읽는 여유도 그 말을 따른다
    from backend import agent_profiles, roster

    def state(agent_id: str) -> tuple[str, str | None]:
        doc = roster.get_agent(agent_id)
        room = agent_profiles._build_capacity_section(doc, roster.model_entry(doc), agent_profiles.snapshot_data(usage_snapshot=usage.snapshot(True), outcomes={}),
                                                      computed_at=now.isoformat())
        return room["state"], room["why"]

    assert state("claude-2") == state("claude") == ("warning", None)
    listing_with_usage["instances"][-1]["closed"] = {"why": "refused", "until": None}
    assert state("claude-2") == ("exhausted", "account_refused") and state("claude") == ("warning", None)
    del listing_with_usage["instances"][-1]["closed"]
    assert state("claude-2") == ("warning", None)
