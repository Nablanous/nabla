"""채팅 엔진 제어 평면(D648 · D649)의 라우트 끝에서 끝까지 — 진짜 앱(`create_app()`)의 미들웨어 · 허용표 · 처리기를 지난다.

엔진의 길(`/api/connections/{conn_id}/engine/*`)은 그 연결의 열쇠만 받는다: 열쇠가 없거나 틀리면 401, 다른 연결의 열쇠 · 꺼진 능력은 열쇠 문의 403, 토큰 · 세션은
처리기의 403, 루프백이 아닌 상대는 403, LAN 표식은 처리기에 오지 못한다. 주인의 길(`/api/engine/*`)은 상태 · 목록 · `require_human` 스위치와 만들기 · 브라우저
세션의 embed 다. embed 와 상태는 이 파일이 띄우는 **가짜 엔진 서버**(운영체제가 고른 루프백 포트)를 부른다 - 실제 엔진 · 모델 · CLI 는 하나도 뜨지 않는다.

`no_api_auth` 마커: 자동 Bearer 주입을 끈다(주입되면 토큰이 이겨서 열쇠 시험이 엉뚱한 이유로 통과한다). 사람의 일은 요청마다 토큰 · 세션을 명시한다.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from backend import app_connections, approval_policy, atomic_io, audit, chat_engine, chat_engine_apps, connection_keys, optional_modules, roster, storage, tasks
from backend.main import create_app
from _optional import has, needs
from backend import connection_capabilities as groups                # 연결 능력 표는 코어다(D663)
from conftest import TEST_API_TOKEN

from _chat_engine_world import custom, engine_connection, skill, world

pytestmark = pytest.mark.no_api_auth

CONN = chat_engine.CONNECTION_ID
LOCAL = {"base_url": "http://127.0.0.1:8100", "client": ("127.0.0.1", 50000)}
TOKEN = {"Authorization": "Bearer " + TEST_API_TOKEN}
BASE = {"phase": "turn.start", "threadId": "t-1", "runId": "r-1", "attemptId": "a-1", "instanceId": "claudeAgent", "driver": "claudeAgent",
        "agentId": None, "model": None, "homePath": None, "envNames": [], "transport": "cli", "runtimeMode": "full-access",
        "threadCreatedBy": "user", "threadCreationSource": "web", "messageCreatedBy": "user", "messageCreationSource": "web",
        "subagent": False, "parentThreadId": None}


@pytest.fixture
def root(tmp_path, monkeypatch):
    return world(tmp_path, monkeypatch)


@pytest.fixture
def client(root):
    return TestClient(create_app(), **LOCAL)


def with_key(key: str) -> dict:
    return {connection_keys.HEADER: key}


def session(client) -> dict:
    """브라우저 세션 자격 - 진짜 로그인(`AuthStore.login`)으로 만든 쿠키만 싣는다. 토큰 머리는 없다."""
    store = client.app.state.api_auth
    status, raw = store.login(TEST_API_TOKEN, "pytest human")
    assert status == 200 and raw
    return {"Cookie": f"{store.cookie_name}={raw}"}


def policy(mode: str) -> None:
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": mode})


def enable(aid: str, **extra) -> None:
    chat_engine.write_setting(aid, enabled=True, **extra)


def engine_url(path: str) -> str:
    return f"/api/connections/{CONN}/engine/{path}"


def audit_rows(root, kind: str) -> list[dict]:
    audit.flush()
    out = []
    for path in sorted((root / "audit").glob("*.jsonl")):
        out += [row for row in map(json.loads, path.read_text(encoding="utf-8").splitlines()) if row.get("kind") == kind]
    return out


class FakeEngine:
    """가짜 엔진 서버 - `GET /api/nabla/health` 와 `POST /api/nabla/embed-ticket`. 비밀 머리는 맞는지만 적는다(값은 적지 않는다)."""

    def __init__(self, secret: str, *, path: str = "/pair?credential=one-time-test-credential"):
        self.secret, self.path, self.tickets, self.requests, self.bodies = secret, path, [], [], []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):          # 시험 출력에 접근 기록을 찍지 않는다
                pass

            def _send(self, status: int, doc: dict) -> None:
                data = json.dumps(doc).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                owner.requests.append(("GET", self.path, self.headers.get(chat_engine.EMBED_HEADER) is not None))
                if self.path == chat_engine.HEALTH_PATH:
                    self._send(200, {"ok": True, "product": "Nabla", "version": "0.1.10-test"})
                else:
                    self._send(404, {})

            def do_POST(self):
                owner.requests.append(("POST", self.path, self.headers.get(chat_engine.EMBED_HEADER) is not None))
                if self.path != chat_engine.EMBED_TICKET_PATH:
                    self._send(404, {})
                    return
                matched = self.headers.get(chat_engine.EMBED_HEADER) == owner.secret
                owner.tickets.append(matched)
                size = int(self.headers.get("Content-Length") or 0)
                owner.bodies.append(json.loads(self.rfile.read(size) or b"null") if size else None)
                if matched:
                    self._send(200, {"path": owner.path, "expiresAt": "2026-11-16T00:05:00Z"})
                else:
                    self._send(403, {"error": "bad secret"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.origin = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def engine_server(root, monkeypatch):
    """준비를 마친 엔진 연결 + 그 embed 비밀을 아는 가짜 엔진 서버. 엔진 서버의 출처를 그 서버로 돌린다."""
    chat_engine.setup()
    fake = FakeEngine(chat_engine.read_embed_secret())
    monkeypatch.setenv(chat_engine.SERVER_ORIGIN_ENV, fake.origin)
    yield fake
    fake.close()


# ── 엔진의 문: 열쇠 · 능력 · 루프백 ───────────────────────────────────────────
def test_the_engine_reads_the_specialized_agents_with_its_key(client):
    key = engine_connection()
    custom("reviewer")
    enable("reviewer")
    got = client.get(engine_url("agents"), headers=with_key(key))
    assert got.status_code == 200, got.text
    body = got.json()
    # 설치된 설계 어시스턴트의 기본 탑재 줄(D650, `builtIn`)은 Del 이 있는 판에만 선다 - 그 줄은 Del 의 시험이 잰다
    specialized = [row for row in body["agents"] if not row["builtIn"]]
    assert set(body) == {"revision", "agents", "installed", "connectable"} and [row["agentId"] for row in specialized] == ["reviewer"]
    assert specialized[0]["instanceId"] == "nabla-reviewer" and specialized[0]["refusal"] is None
    assert specialized[0]["modelLabel"] is None
    # Agent Hub 의 설치된 에이전트도 같은 답에 선다(D691) - 엔진은 그 줄을 등록하지 않고 Agents 탭에 그린다
    assert [row["agentId"] for row in body["installed"]] == ["agy", "claude-work", "claude", "codex"]
    assert {row["agentId"]: row["instanceId"] for row in body["installed"]}["codex"] == "codex"


def test_a_missing_or_wrong_key_is_401_and_another_connections_key_is_refused_by_the_key_gate(client):
    engine_connection()
    assert client.get(engine_url("agents")).status_code == 401
    assert client.get(engine_url("agents"), headers=with_key(connection_keys.PREFIX + "A" * 43)).status_code == 401
    tasks.put_connection("other-engine", {"kind": "local", "service": "other", "can": {"chat_engine": True, "delegate": False}, "allow": {}})
    other = connection_keys.issue("other-engine")["key"]
    refused = client.get(engine_url("agents"), headers=with_key(other))
    assert refused.status_code == 403 and refused.json() == {"detail": connection_keys.WRONG_CONNECTION}


def test_a_connection_without_the_chat_engine_capability_is_refused(client):
    key = engine_connection(on=False)
    refused = client.post(engine_url("admit"), headers=with_key(key), json=BASE)
    assert refused.status_code == 403 and refused.json() == {"detail": connection_keys.NOT_ENABLED}


def test_a_token_or_a_browser_session_cannot_act_as_the_engine(client):
    engine_connection()
    for headers in (TOKEN, session(client)):
        refused = client.post(engine_url("admit"), headers=headers, json=BASE)
        assert refused.status_code == 403, refused.text
        assert refused.json()["error"]["code"] == "connection_key_required"


def test_a_lan_request_never_reaches_the_engine_routes_even_with_a_valid_key(client, root):
    key = engine_connection()
    before = len(audit_rows(root, chat_engine.ENGINE_CALL))
    for extra in ({"X-Nabla-Ingress": "lan"}, {"X-Nabla-Ingress": "lan", "X-Forwarded-For": "192.168.1.20", "X-Forwarded-Proto": "https"}):
        refused = client.get(engine_url("agents"), headers={**with_key(key), **extra})
        assert refused.status_code in (401, 403), refused.text
        assert "agents" not in refused.json()
    assert len(audit_rows(root, chat_engine.ENGINE_CALL)) == before                       # 처리기에 오지 않았다


@pytest.mark.parametrize("trace", [{"X-Forwarded-For": "100.101.102.103"}, {"Forwarded": "for=203.0.113.9"}, {"Via": "1.1 proxy"},
                                   {"Tailscale-User-Login": "someone@example.com"}])
def test_a_request_that_came_through_a_proxy_or_tunnel_is_refused_even_with_the_key(client, trace):
    """tailnet(`tailscale serve`) · 프록시가 앞에 붙은 요청은 루프백 TCP 여도 이 PC 의 요청이 아니다 - 처리기가 `ingress.forwarded_trace` 로 닫는다."""
    key = engine_connection()
    refused = client.get(engine_url("agents"), headers={**with_key(key), **trace})
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "loopback_only", refused.text


def test_a_request_from_another_computer_is_refused_even_with_the_key(root):
    key = engine_connection()
    remote = TestClient(create_app(), base_url="http://127.0.0.1:8100", client=("10.0.0.5", 50000))
    refused = remote.get(engine_url("agents"), headers=with_key(key))
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "loopback_only"


def test_a_revoked_connection_key_stops_working(client):
    key = engine_connection()
    assert client.get(engine_url("agents"), headers=with_key(key)).status_code == 200
    tasks.revoke_connection(CONN)
    assert client.get(engine_url("agents"), headers=with_key(key)).status_code == 401


def test_the_engine_key_never_opens_the_owner_routes(client):
    key = engine_connection()
    for method, path in (("GET", "/api/engine/status"), ("POST", "/api/engine/embed"), ("GET", "/api/engine/agents"),
                         ("PUT", "/api/engine/agents/reviewer"), ("POST", "/api/engine/agents")):
        refused = client.request(method, path, headers=with_key(key), json={})
        assert refused.status_code == 403 and refused.json() == {"detail": connection_keys.NOT_AN_ENDPOINT}, (method, path)


# ── 오버레이 · 비용 문 ────────────────────────────────────────────────────────
def test_overlay_and_admission_answer_in_the_contract_shape_and_every_call_is_audited(client, root):
    key = engine_connection()
    custom("reviewer", soul="You review diffs.")
    enable("reviewer", ceiling="edits")
    overlay = client.post(engine_url("overlay"), headers=with_key(key),
                          json={"agentId": "reviewer", "revision": 1, "threadId": "t-1", "instanceId": "nabla-reviewer", "model": None,
                                "runtimeMode": "auto-accept-edits", "cwd": "C:/work/repo"})
    assert overlay.status_code == 200, overlay.text
    assert overlay.json()["refusal"] is None and overlay.json()["instructions"].startswith("## 성향 (Soul)\nYou review diffs.")
    allowed = client.post(engine_url("admit"), headers=with_key(key), json=BASE)
    refused = client.post(engine_url("admit"), headers=with_key(key), json={**BASE, "transport": "api"})
    assert allowed.status_code == refused.status_code == 200
    assert allowed.json()["decision"] == "allow" and allowed.json()["billingClass"] == "subscription"
    assert refused.json() == {"decision": "refuse", "ticket": None, "billingClass": "metered",
                              "reason": {"code": "metered_api_unbounded", "message": refused.json()["reason"]["message"],
                                         "hint": refused.json()["reason"]["hint"]}}
    bad = client.post(engine_url("admit"), headers=with_key(key), json={**BASE, "phase": "turn.begin"})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "invalid_request" and bad.json()["detail"]
    decisions = audit_rows(root, chat_engine.ENGINE_ADMISSION)
    assert [row["decision"] for row in decisions] == ["allow", "refuse"]
    calls = audit_rows(root, chat_engine.ENGINE_CALL)
    assert [(json.loads(row["detail"])["route"], json.loads(row["detail"])["status"]) for row in calls] == [("overlay", 200), ("admit", 400)]
    assert all(row["connection"] == CONN for row in calls + decisions)
    assert key not in json.dumps(calls + decisions)


def test_an_admitted_turn_start_is_remembered_for_the_shutdown_question(client, monkeypatch):
    """끝내기 · 업데이트 앞의 물음(D659 7, R2 P1) - 엔진 화면에서 사람이 직접 연 대화는 Nabla 의 기록이 없지만, 그 차례도 시작 전에 이 문을 지난다. 허락한
    `turn.start` 의 스레드만 지금 엔진 프로세스 아래 남고(판정은 그대로다), 거절 · 진행 중 지시 · 글 생성은 남지 않고, 엔진 프로세스가 바뀌면 비운다."""
    from backend import chat_engine_supervisor, engine_threads

    key = engine_connection()
    process = {"instance": "instance-a"}
    monkeypatch.setattr(chat_engine_supervisor, "engine_process_instance", lambda: process["instance"])
    monkeypatch.setattr(engine_threads, "_admitted", {"instance": None, "threads": {}, "overflow": False})
    answers = [client.post(engine_url("admit"), headers=with_key(key), json=body).json()["decision"] for body in (
        BASE, {**BASE, "threadId": "t-2", "transport": "api"}, {**BASE, "threadId": "t-3", "phase": "turn.steer"},
        {**BASE, "threadId": None, "runId": None, "attemptId": None, "runtimeMode": None, "phase": "text.generate", "model": "claude-haiku-5-5",
         "threadCreatedBy": None, "threadCreationSource": None, "messageCreatedBy": None, "messageCreationSource": None},
        {**BASE, "threadId": "t-4"})]
    assert answers == ["allow", "refuse", "allow", "allow", "allow"]
    assert engine_threads.admitted_turns() == (["t-4", "t-1"], False)                    # 새로운 것부터
    process["instance"] = "instance-b"                                                  # 감독이 엔진을 다시 띄웠다 - 앞 프로세스의 차례는 끝났다
    assert engine_threads.admitted_turns() == ([], False)


def test_a_missing_cost_door_refuses_every_entrance(client, monkeypatch):
    from backend import chat_engine_api, spend_gate

    key = engine_connection()
    monkeypatch.setattr(chat_engine_api, "COST_DOOR", None)
    got = client.post(engine_url("admit"), headers=with_key(key), json=BASE)
    assert got.status_code == 200 and got.json()["decision"] == "refuse" and got.json()["reason"]["code"] == "door_unavailable"
    assert spend_gate.readiness(client.app)["engine"] is False


def test_the_engine_allows_follow_ups_and_another_agents_mcp_message(client, root):
    key = engine_connection()
    custom("reviewer")
    enable("reviewer", delegatable=False)
    text = {**BASE, "phase": "text.generate", "threadId": None, "runId": None, "attemptId": None, "runtimeMode": None,
            "model": "claude-haiku-5-5", "threadCreatedBy": None, "threadCreationSource": None, "messageCreatedBy": None,
            "messageCreationSource": None}
    agent = {**BASE, "agentId": "reviewer", "instanceId": "nabla-reviewer"}
    answers = [client.post(engine_url("admit"), headers=with_key(key), json=body) for body in (
        text, {**agent, "messageCreatedBy": "agent", "messageCreationSource": "server"},
        {**agent, "messageCreatedBy": "agent", "messageCreationSource": "mcp"})]
    assert [answer.status_code for answer in answers] == [200, 200, 200], [answer.text for answer in answers]
    assert [answer.json()["decision"] for answer in answers] == ["allow", "allow", "allow"]
    assert answers[2].json()["billingClass"] == "subscription"
    decisions = audit_rows(root, chat_engine.ENGINE_ADMISSION)
    assert [json.loads(row["detail"])["threadId"] for row in decisions] == [None, "t-1", "t-1"]


def test_a_turn_with_the_engines_real_ids_is_admitted_and_audited_with_them(client, root):
    """M1 에서 포크가 보낸 꼴 그대로 - run · attempt id 가 `:` · `%` 를 품는다. 예전 꼴 검사(`[A-Za-z0-9_.-]`)는 이것을 400 으로 막아 기본 Claude 턴이
    하나도 시작되지 않았다."""
    key = engine_connection()
    thread = "645a16f7-8041-4811-a71a-737bc359317d"
    run = f"run:thread:{thread}:ordinal:1"
    attempt = "run-attempt:run:" + run.replace(":", "%3A") + ":attempt:1"
    got = client.post(engine_url("admit"), headers=with_key(key), json={**BASE, "threadId": thread, "runId": run, "attemptId": attempt})
    assert got.status_code == 200, got.text
    assert (got.json()["decision"], got.json()["billingClass"]) == ("allow", "subscription")
    detail = json.loads(audit_rows(root, chat_engine.ENGINE_ADMISSION)[-1]["detail"])
    # attempt id 의 `%3A<UUID>` 는 감사 원장의 거름망(`redact.audit_text` 의 섞인 글자 32자 규칙)이 가릴 수 있다 - 같은 스레드 · 차례는 run id 가 싣는다
    assert (detail["threadId"], detail["runId"], detail["decision"]) == (thread, run, "allow")
    assert detail["attemptId"].startswith("run-attempt:run:run%3Athread%")


# ── 기억 · 스킬 · Inbox(4.4) ──────────────────────────────────────────────────
def test_memory_in_a_thread_the_engine_made_keeps_its_colon_id(client, memory_on):
    """엔진이 지은 스레드(첫 실행의 빈 스레드)의 id 는 `thread:project:<id>:<id>` 다 - 그 스레드의 기억도 `engine:<스레드>` 로 귀속된다."""
    key = engine_connection()
    thread = "thread:project:7630ab1d-3de6-41c4-843f-3d2a1518532e:b56a03a8-e5ad-438f-9467-e175291a73d8"
    body = {"threadId": thread, "agentId": "basic:claudeAgent"}
    wrote = client.post(engine_url("memory"), headers=with_key(key), json={**body, "title": "Note", "body": "Colon thread ids work.", "kind": "task"})
    assert wrote.status_code == 200, wrote.text
    assert wrote.json()["entry"]["source"] == "engine:" + thread
    read = client.get(engine_url(f"memory/{wrote.json()['entry']['id']}"), headers=with_key(key), params=body)
    assert read.status_code == 200 and read.json()["entry"]["kind"] == "task"


def test_memory_round_trip_keeps_engine_provenance_and_the_agent(client, memory_on):
    key = engine_connection()
    custom("reviewer")
    enable("reviewer")
    wrote = client.post(engine_url("memory"), headers=with_key(key),
                        json={"threadId": "t-1", "agentId": "reviewer", "title": "Build tool", "body": "The repo builds with uv.", "tags": ["build"],
                              "kind": "personal"})
    assert wrote.status_code == 200, wrote.text
    entry = wrote.json()["entry"]
    assert set(entry) >= {"id", "title", "body", "kind", "tags", "createdAt", "updatedAt", "source"}
    assert (entry["title"], entry["body"], entry["kind"], entry["tags"]) == ("Build tool", "The repo builds with uv.", "personal", ["build"])
    assert entry["source"] == "engine:t-1" and entry["agent"] == "reviewer"
    found = client.post(engine_url("memory/search"), headers=with_key(key), json={"threadId": "t-2", "agentId": "reviewer", "query": "uv", "limit": 5})
    assert found.status_code == 200 and [e["id"] for e in found.json()["entries"]] == [entry["id"]]      # 개인 기억은 다른 스레드에서도 보인다
    read = client.get(engine_url(f"memory/{entry['id']}"), headers=with_key(key), params={"threadId": "t-1", "agentId": "reviewer"})
    assert read.status_code == 200 and read.json()["entry"]["id"] == entry["id"]
    task = client.post(engine_url("memory"), headers=with_key(key),
                       json={"threadId": "t-1", "agentId": "reviewer", "title": "", "body": "This thread fixes the flaky test.", "tags": [], "kind": "task"})
    assert task.status_code == 200 and task.json()["entry"]["kind"] == "task"
    elsewhere = client.get(engine_url(f"memory/{task.json()['entry']['id']}"), headers=with_key(key), params={"threadId": "t-9", "agentId": "reviewer"})
    assert elsewhere.status_code in (403, 404)                                              # 과제 기억은 그 스레드의 것이다
    forgot = client.delete(engine_url(f"memory/{entry['id']}"), headers=with_key(key), params={"threadId": "t-1", "agentId": "reviewer"})
    assert forgot.status_code == 200 and forgot.json() == {"ok": True}
    gone = client.get(engine_url(f"memory/{entry['id']}"), headers=with_key(key), params={"threadId": "t-1", "agentId": "reviewer"})
    assert gone.status_code == 404


def test_engine_memory_category_and_replaces_round_trip(client, memory_on):
    """엔진 기억 라우트가 성격(`category`)과 대신함(`replaces`)을 저장소까지 전달하고, `category:*` 태그는 `tags` 에서 걷어 `category` 칸으로만 돌려준다."""
    key = engine_connection()
    custom("reviewer")
    enable("reviewer")
    caller = {"threadId": "t-cat", "agentId": "reviewer"}

    dec = client.post(engine_url("memory"), headers=with_key(key),
                      json={**caller, "title": "Deploy day", "body": "Ship the release on Tuesdays.", "category": "decision", "tags": ["release"], "kind": "personal"})
    assert dec.status_code == 200, dec.text
    dec_entry = dec.json()["entry"]
    assert dec_entry["category"] == "decision" and dec_entry["tags"] == ["release"] and "replaces" not in dec.json()

    proc = client.post(engine_url("memory"), headers=with_key(key),
                       json={**caller, "title": "Deploy steps", "body": "Tag release before building.", "category": "procedure", "tags": ["release"], "kind": "personal"})
    assert proc.status_code == 200 and proc.json()["entry"]["category"] == "procedure" and proc.json()["entry"]["tags"] == ["release"]

    # 성격이 없는 부름(옛 엔진)은 전과 같이 저장되고 `category` 칸이 없다
    legacy = client.post(engine_url("memory"), headers=with_key(key),
                         json={**caller, "title": "Legacy note", "body": "Release notes live in changelog.d.", "tags": ["release"], "kind": "personal"})
    assert legacy.status_code == 200 and "category" not in legacy.json()["entry"] and legacy.json()["entry"]["tags"] == ["release"]

    # 성격으로 거른 찾기(단일 · 목록)와 읽기 모두 `category:*` 를 태그에 겹쳐 보내지 않는다. 성격이 없는 옛 기억은 맞는 것 뒤에 온다(D916)
    legacy_id = legacy.json()["entry"]["id"]
    only_dec = client.post(engine_url("memory/search"), headers=with_key(key), json={**caller, "query": "release", "category": "decision", "limit": 10})
    assert only_dec.status_code == 200 and [e["id"] for e in only_dec.json()["entries"]] == [dec_entry["id"], legacy_id]
    assert only_dec.json()["entries"][0]["category"] == "decision" and only_dec.json()["entries"][0]["tags"] == ["release"]
    both = client.post(engine_url("memory/search"), headers=with_key(key), json={**caller, "query": "release", "category": ["decision", "procedure"], "limit": 10})
    found = [e["id"] for e in both.json()["entries"]]
    assert both.status_code == 200 and set(found[:2]) == {dec_entry["id"], proc.json()["entry"]["id"]} and found[2:] == [legacy_id]
    read = client.get(engine_url(f"memory/{dec_entry['id']}"), headers=with_key(key), params=caller)
    assert read.status_code == 200 and read.json()["entry"]["category"] == "decision" and read.json()["entry"]["tags"] == ["release"]

    # `replaces` 는 옛 기억을 대신하고 기본 찾기에서 뺀다
    updated = client.post(engine_url("memory"), headers=with_key(key),
                          json={**caller, "title": "Deploy day", "body": "Ship the release on Thursdays.", "category": "decision",
                                "replaces": dec_entry["id"], "tags": ["release"], "kind": "personal"})
    assert updated.status_code == 200, updated.text
    assert updated.json()["replaces"] == dec_entry["id"] and updated.json()["entry"]["category"] == "decision"
    after = client.post(engine_url("memory/search"), headers=with_key(key), json={**caller, "query": "Ship", "category": "decision", "limit": 10})
    assert after.status_code == 200 and [e["id"] for e in after.json()["entries"]] == [updated.json()["entry"]["id"]]

    # 다른 에이전트가 쓴 기억은 `replaces` 로 대신하지 못한다
    other_denied = client.post(engine_url("memory"), headers=with_key(key),
                               json={"threadId": "t-cat-2", "agentId": "basic:codex", "title": "Deploy day",
                                     "body": "Ship the release on Fridays.", "category": "decision",
                                     "replaces": updated.json()["entry"]["id"], "kind": "personal"})
    assert other_denied.status_code == 403

    # 틀린 성격 · 잘못된 형식 · 잘못된 replaces 는 400 이다
    for bad in ({"category": "opinion"}, {"category": 7}):
        assert client.post(engine_url("memory"), headers=with_key(key),
                           json={**caller, "title": "Bad", "body": "Nope.", "kind": "personal", **bad}).status_code == 400
        assert client.post(engine_url("memory/search"), headers=with_key(key), json={**caller, "query": "Ship", "limit": 5, **bad}).status_code == 400
    assert client.post(engine_url("memory"), headers=with_key(key),
                       json={**caller, "title": "Bad", "body": "Nope.", "category": "fact", "replaces": "not-an-id", "kind": "personal"}).status_code == 400


def test_a_new_chat_is_told_what_its_agent_could_look_up(client, root, memory_on):
    """새 대화가 처음에 듣는 말(4.13, D794) - 기억의 글은 없고, 다른 에이전트만 읽는 기억은 세지도 않는다. 감사 줄에는 첫 말이 남지 않는다. 찾으면 긴 기억은 한 줄로 온다."""
    key = engine_connection()
    for name in ("reviewer", "writer"):
        custom(name)
        enable(name)
    long = "Reviews start with the migrations. " + "Then the reviewer reads each changed file in turn. " * 6
    for body in ({"kind": "agent", "body": long}, {"kind": "personal", "body": "Prefers short answers."}):
        saved = client.post(engine_url("memory"), headers=with_key(key), json={"threadId": "t-1", "agentId": "reviewer", "title": "", "tags": [], **body})
        assert saved.status_code == 200, saved.text

    def start(agent: str, **more):
        return client.post(engine_url("memory/start"), headers=with_key(key),
                           json={"threadId": "t-2", "agentId": agent, "query": "Check the migrations of the plum release", **more})

    own, other = start("reviewer"), start("writer")
    assert own.status_code == other.status_code == 200 and set(own.json()) == {"text"}
    assert "1 about the user, 1 that only you read" in own.json()["text"] and "in them: migrations." in own.json()["text"]
    assert "1 about the user." in other.json()["text"] and "migrations" not in other.json()["text"]
    assert not any(said in own.json()["text"] for said in ("Reviews start", "short answers", "plum"))
    assert start("reviewer", previousThreadId="t-1").json()["previousChat"] == "open"
    assert start("nobody").status_code == 403
    found = client.post(engine_url("memory/search"), headers=with_key(key), json={"threadId": "t-2", "agentId": "reviewer", "query": "migrations", "limit": 5}).json()["entries"]
    assert [entry["body"] for entry in found] == [f"Read this entry for all {len(long.strip())} characters."]
    rows = json.dumps(audit_rows(root, chat_engine.ENGINE_CALL), ensure_ascii=False)
    assert "memory.start" in rows and "plum" not in rows and "migrations" not in rows


def test_memory_rules_refuse_what_the_caller_may_not_do(client, memory_on):
    key = engine_connection()
    custom("reviewer")
    enable("reviewer")
    custom("planner")
    enable("planner", ceiling="plan")
    custom("off")
    basic = client.post(engine_url("memory"), headers=with_key(key),
                        json={"threadId": "t-1", "agentId": None, "instanceId": "claudeAgent", "title": "Note", "body": "Use tabs.", "kind": "personal"})
    assert basic.status_code == 200 and basic.json()["entry"]["agent"] == "basic:claudeAgent"
    stolen = client.delete(engine_url(f"memory/{basic.json()['entry']['id']}"), headers=with_key(key), params={"threadId": "t-1", "agentId": "reviewer"})
    assert stolen.status_code == 403                                                        # 남이 쓴 후보는 잊지 못한다
    read_only = client.post(engine_url("memory"), headers=with_key(key),
                            json={"threadId": "t-1", "agentId": "planner", "title": "x", "body": "y", "kind": "personal"})
    assert read_only.status_code == 403                                                     # 읽기 전용 상한(plan)의 에이전트는 쓰지 못한다
    off = client.post(engine_url("memory/search"), headers=with_key(key), json={"threadId": "t-1", "agentId": "off", "query": "", "limit": 3})
    assert off.status_code == 403 and off.json()["error"]["code"] == "disabled"
    posing = client.post(engine_url("memory/search"), headers=with_key(key),
                         json={"threadId": "t-1", "agentId": None, "instanceId": "nabla-reviewer", "query": "", "limit": 3})
    assert posing.status_code == 403
    too_many = client.post(engine_url("memory/search"), headers=with_key(key), json={"threadId": "t-1", "agentId": "reviewer", "query": "", "limit": 21})
    assert too_many.status_code == 400


def test_a_basic_agent_uses_memory_and_the_inbox_with_the_forks_caller_id(client, memory_on):
    """포크의 `nabla_*` 도구가 기본 instance 에서 싣는 꼴(`agentId: basic:<instanceId>`, instance 칸 없음 - 계약 4.4). 쓴 쪽은 `basic:<instance>` 이고
    이름이 같은 Nabla 에이전트와 섞이지 않는다 - 서로의 후보를 잊지 못하고 보고의 보낸 이도 그 에이전트가 아니다."""
    from backend import reports

    key = engine_connection()
    custom("reviewer")
    enable("reviewer")
    basic = {"threadId": "t-1", "agentId": "basic:claudeAgent"}
    wrote = client.post(engine_url("memory"), headers=with_key(key), json={**basic, "title": "Tabs", "body": "Use tabs.", "kind": "personal"})
    assert wrote.status_code == 200, wrote.text
    entry = wrote.json()["entry"]
    assert (entry["agent"], entry["source"]) == ("basic:claudeAgent", "engine:t-1")
    found = client.post(engine_url("memory/search"), headers=with_key(key), json={**basic, "query": "tabs", "limit": 5})
    assert found.status_code == 200 and [e["id"] for e in found.json()["entries"]] == [entry["id"]]
    assert client.get(engine_url(f"memory/{entry['id']}"), headers=with_key(key), params=basic).status_code == 200
    same_name = client.post(engine_url("memory"), headers=with_key(key),
                            json={"threadId": "t-1", "agentId": "basic:reviewer", "title": "x", "body": "y", "kind": "personal"})
    assert same_name.status_code == 200 and same_name.json()["entry"]["agent"] == "basic:reviewer"
    stolen = client.delete(engine_url(f"memory/{same_name.json()['entry']['id']}"), headers=with_key(key),
                           params={"threadId": "t-1", "agentId": "reviewer"})
    assert stolen.status_code == 403
    for claim, status in (("basic:nabla-reviewer", 403), ("basic:", 400)):
        refused = client.post(engine_url("memory/search"), headers=with_key(key), json={"threadId": "t-1", "agentId": claim, "query": "", "limit": 3})
        assert refused.status_code == status, (claim, refused.text)
    assert client.delete(engine_url(f"memory/{entry['id']}"), headers=with_key(key), params=basic).status_code == 200
    report = client.post(engine_url("inbox"), headers=with_key(key), json={**basic, "title": "Done", "body": "Tabs everywhere.", "reportKey": "basic-1"})
    assert report.status_code == 200, report.text
    doc = reports.get_report(report.json()["id"])
    assert doc["personal_agent"] == "basic:claudeAgent"
    assert doc["source"] == {"kind": "engine", "thread_id": "t-1", "agent_id": None, "instance_id": "claudeAgent"}


def test_skills_search_and_read_cover_finished_library_skills(client, monkeypatch):
    from backend import skill_store

    key = engine_connection()
    skill("diff_review", title="Diff review", description="Read a diff for bugs")
    (storage.registry_dir() / "skills" / "half.md").write_text("# Skill: Half\n\n## 수행할 업무\n\n일.\n", encoding="utf-8")
    found = client.post(engine_url("skills/search"), headers=with_key(key), json={"query": "", "limit": 10})
    assert found.status_code == 200
    assert found.json() == {"skills": [{"name": "diff_review", "title": "Diff review", "description": "Read a diff for bugs", "whenToUse": "필요할 때"}]}
    read = client.get(engine_url("skills/diff_review"), headers=with_key(key))
    assert read.status_code == 200 and read.json()["name"] == "diff_review" and "## 작업 절차" in read.json()["body"]
    assert client.get(engine_url("skills/half"), headers=with_key(key)).status_code == 404
    assert client.get(engine_url("skills/nobody"), headers=with_key(key)).status_code == 404

    # whenToUse · description 는 기존 redactor 를 거치고, when_to_use 가 비어 있으면 whenToUse 칸을 생략한다
    monkeypatch.setattr(chat_engine, "redact_secrets", lambda s: s.replace("SYNTHETIC_MARKER", "[REDACTED]"))
    monkeypatch.setattr(
        skill_store,
        "library",
        lambda q="": {
            "skills": [
                {
                    "name": "redacted_skill",
                    "title": "Redacted skill",
                    "description": "Uses SYNTHETIC_MARKER safely",
                    "when_to_use": "Trigger with SYNTHETIC_MARKER",
                    "draft": False,
                },
                {
                    "name": "no_trigger_skill",
                    "title": "No trigger skill",
                    "description": "Plain description",
                    "when_to_use": "",
                    "draft": False,
                },
            ]
        },
    )
    redacted = client.post(engine_url("skills/search"), headers=with_key(key), json={"query": "", "limit": 10})
    assert redacted.status_code == 200
    assert redacted.json() == {
        "skills": [
            {
                "name": "redacted_skill",
                "title": "Redacted skill",
                "description": "Uses [REDACTED] safely",
                "whenToUse": "Trigger with [REDACTED]",
            },
            {
                "name": "no_trigger_skill",
                "title": "No trigger skill",
                "description": "Plain description",
            },
        ]
    }


def test_skills_saved_by_any_chat_agent_reach_studio_and_other_agents(client, root):
    headers = with_key(engine_connection())
    custom("reviewer")
    enable("reviewer")
    custom("planner")
    enable("planner", ceiling="plan")
    url = engine_url("skills")
    payload = {"agentId": "basic:codex", "threadId": "t-1", "id": "review_diff", "icon": "check",
               "name": "Inspect changes", "description": "Read a diff", "instructions": "1. Inspect the patch."}
    assert client.post(url, headers=headers, json={**payload, "agentId": "planner"}).status_code == 403
    assert client.post(url, headers=headers, json={**payload, "published": True}).status_code == 400
    assert client.post(url, headers=headers, json={**payload, "id": "build_agent"}).status_code == 403
    assert client.post(url, headers=headers, json={**payload, "agentId": "nobody"}).status_code == 403
    made = client.post(url, headers=headers, json=payload)
    assert made.status_code == 200, made.text
    assert not made.json()["published"]
    assert made.json()["target_agent_id"] is None
    assert client.post(url, headers=headers, json=payload).status_code == 409
    found = client.post(url + "/search", headers=headers, json={"query": "inspect"}).json()
    assert [s["name"] for s in found["skills"]] == ["review_diff"]
    read = client.get(url + "/review_diff", headers=headers).json()
    assert read["body"].strip() == payload["instructions"] and read["version"] == made.json()["version"]
    update = {**payload, "agentId": "reviewer", "threadId": "t-2", "instructions": "Check all changed lines.",
              "baseVersion": read["version"]}
    updated = client.post(url, headers=headers, json=update)
    assert updated.status_code == 200
    assert not updated.json()["published"]
    assert updated.json()["target_agent_id"] is None
    assert updated.json()["version"] != made.json()["version"]
    assert client.post(url, headers=headers, json=update).status_code == 409
    assert [s["name"] for s in client.post(url + "/search", headers=headers, json={"query": ""}).json()["skills"]] == ["review_diff"]
    assert client.get(url + "/review_diff", headers=headers).json()["body"].strip() == update["instructions"]
    path = "/api/studio/skills/review_diff"
    assert client.get(path, headers=headers).status_code == 403
    shown = client.get(path, headers=session(client)).json()
    assert shown["instructions"] == update["instructions"]
    assert shown["published"] is False and shown["attachedAgentIds"] == []
    assert shown["provenance"]["createdBy"]["agentId"] == payload["agentId"]
    assert shown["provenance"]["updatedBy"]["agentId"] == update["agentId"]
    assert "Check all changed lines" not in str(audit_rows(root, "engine.call"))


def test_studio_targeted_skill_save_updates_roster_and_rolls_back_on_rejection(client, root, monkeypatch):
    headers = with_key(engine_connection())
    custom("reviewer")
    enable("reviewer")
    custom("other")
    payload = {"agentId": "basic:codex", "threadId": "t-1", "id": "review_diff", "name": "Review changes",
               "description": "Inspect patches", "instructions": "Read the patch.", "target_agent_id": "reviewer"}
    url = engine_url("skills")
    assert client.post(url, headers=headers, json={**payload, "target_agent_id": "missing"}).status_code == 400
    assert not (root / "registry/skills/review_diff.md").exists()
    made = client.post(url, headers=headers, json=payload)
    assert made.status_code == 200, made.text
    assert made.json()["target_agent_id"] == "reviewer"
    assert roster.get_agent("reviewer")["harness"]["skills"] == ["review_diff.md"]
    assert "Read the patch." in chat_engine.find("reviewer").instructions
    assert client.get("/api/studio/skills/review_diff", headers=session(client)).json()["attachedAgentIds"] == ["reviewer"]
    update = {**payload, "baseVersion": made.json()["version"]}
    assert client.post(url, headers=headers, json=update).status_code == 200
    assert roster.get_agent("reviewer")["harness"]["skills"] == ["review_diff.md"]

    def refuse(*args, **kwargs):
        raise ValueError("agent is full")

    monkeypatch.setattr(roster, "save_agent", refuse)
    failed = client.post(url, headers=headers, json={**update, "target_agent_id": "other", "instructions": "Edited."})
    assert failed.status_code == 400
    assert chat_engine.skills_read("review_diff")["version"] == made.json()["version"]
    assert client.post(url, headers=headers, json={**payload, "id": "not_saved"}).status_code == 400
    assert not (root / "registry/skills/not_saved.md").exists()


def test_studio_tool_round_trip_across_threads_and_builder(client, root):
    headers = with_key(engine_connection())
    human = session(client)
    custom("reviewer")
    enable("reviewer")
    custom("planner")
    enable("planner", ceiling="plan")
    url = engine_url("tools")
    caller = {"agentId": "basic:codex", "threadId": "t-1"}
    fields = {"id": "render_tag", "name": "Render tag", "description": "Make a tag", "operation": "template",
              "expression": "Tag {{name}}", "target_agent_id": "reviewer"}
    body = {**fields, **caller}
    path = "/api/studio/tools/render_tag"
    assert client.post(url, headers=headers, json={**body, "agentId": "planner"}).status_code == 403
    assert client.post(url, headers=headers, json={**body, "target_agent_id": "unknown"}).status_code == 400
    made = client.post(url, headers=headers, json=body)
    assert made.status_code == 200, made.text
    assert made.json()["target_agent_id"] == "reviewer"
    assert "render_tag" in chat_engine.find("reviewer").instructions
    assert "render_tag" not in chat_engine.find("planner").instructions
    assert client.post(url, headers=headers, json=body).status_code == 409
    result = client.post(url + "/search", headers=headers, json={"query": "make"}).json()
    assert result["tools"][0]["id"] == "render_tag" and "provenance" not in result["tools"][0]
    definition = client.get(url + "/render_tag", headers=headers).json()
    assert definition["parameters"] == ["name"]
    call = {"agentId": "reviewer", "threadId": "t-2", "id": "render_tag", "arguments": {"name": "{{literal}}"}}
    assert client.post(url + "/call", headers=headers, json=call).json()["output"] == "Tag {{literal}}"
    assert client.post(url + "/call", headers=headers, json={**call, "arguments": {}}).status_code == 400
    private = client.get(path, headers=human).json()
    assert private["attachedAgentIds"] == ["reviewer"] and private["published"] is False
    assert private["provenance"]["createdBy"]["agentId"] == caller["agentId"]
    edit = {**fields, "expression": "/items/0/name", "operation": "json_pointer", "baseVersion": private["version"]}
    del edit["id"]
    edited = client.put(path, headers=human, json=edit)
    assert edited.status_code == 200, edited.text
    assert client.put(path, headers=human, json=edit).status_code == 409
    call["arguments"] = {"json": '{"items":[{"name":"test"}]}'}
    assert client.post(url + "/call", headers=headers, json=call).json()["output"] == '"test"'
    assert client.post(url + "/call", headers=headers, json={**call, "baseVersion": private["version"]}).status_code == 409
    public = client.post(path + "/publish", headers=human, json={"baseVersion": edited.json()["version"]}).json()
    assert public["published"] and public["shareUrl"] == path
    assert public["provenance"]["createdBy"]["kind"] == "agent" and public["provenance"]["updatedBy"]["kind"] == "user"
    internal = client.post(path + "/unpublish", headers=human, json={"baseVersion": public["version"]}).json()
    assert not internal["published"]
    assert client.delete(path, headers=human, params={"baseVersion": public["version"]}).status_code == 409
    assert client.delete(path, headers=human, params={"baseVersion": internal["version"]}).json()["deleted"]
    assert client.get(path, headers=human).status_code == 404
    assert "render_tag" not in chat_engine.find("reviewer").instructions
    built = client.post("/api/studio/tools", headers=human, json={**fields, "source": "builder"})
    assert built.json()["provenance"]["createdBy"]["source"] == "builder"
    assert client.get("/api/studio/tools?q=render", headers=human).json()["tools"][0]["id"] == fields["id"]
    assert client.post(url, headers=headers, json={**body, "baseVersion": built.json()["version"],
                                                   "expression": "#{{name}}"}).status_code == 200
    assert client.get(path, headers=human).json()["expression"] == "#{{name}}"


def test_a_person_equips_a_specialized_agent_with_tools_and_servers(client, root):
    """장착판의 붙이기 · 떼기(D769) - 사람만, 고칠 수 있는 특화 에이전트에만. 서버를 떼면 그 서버로 도는 툴도 같이 떨어진다."""
    from backend import studio_tools

    human = session(client)
    custom("reviewer")
    enable("reviewer")
    atomic_io.write_text(storage.registry_dir() / "mcp.json", json.dumps([
        {"id": "local", "name": "Local", "transport": "stdio", "command": "example", "args": [], "enabled": True},
        {"id": "secret", "name": "Secret", "transport": "stdio", "command": "example", "args": [], "enabled": True, "secret_env": ["SAMPLE_KEY"]},
    ]))
    tag = {"id": "tag", "name": "Tag", "description": "Make a tag", "operation": "template", "expression": "#{{name}}"}
    assert client.post("/api/studio/tools", headers=human, json=tag).status_code == 200
    lookup = {"name": "Look up", "description": "Look a part up", "icon": "search", "operation": "mcp", "expression": "",
              "serverId": "local", "toolName": "find", "published": False, "attachedAgentIds": [], "id": "lookup"}
    from backend import skill_origin
    studio_tools._write(dict(lookup), skill_origin.USER, create=True)

    def equip(kind, ident, attached=True, agent="reviewer", status=200):
        answer = client.post("/api/studio/attachments", headers=human, json={"kind": kind, "id": ident, "agentId": agent, "attached": attached})
        assert answer.status_code == status, answer.text
        return answer.json()

    def servers():
        return (roster.get_agent("reviewer")["harness"] or {}).get("mcp")

    assert client.post("/api/studio/attachments", json={"kind": "tool", "id": "tag", "agentId": "reviewer", "attached": True}).status_code in (401, 403)
    assert equip("tool", "tag") == {"kind": "tool", "id": "tag", "agentId": "reviewer", "attached": True}
    equip("tool", "tag")                                       # 두 번 눌러도 한 번이다
    assert studio_tools.read("tag")["attachedAgentIds"] == ["reviewer"]
    assert "- tag: Make a tag" in chat_engine.find("reviewer").instructions
    equip("tool", "lookup")                                    # 서버로 도는 툴은 제 서버와 같이 붙는다
    assert servers() == ["local"] and studio_tools.read("lookup")["attachedAgentIds"] == ["reviewer"]
    equip("mcp", "local", False)
    assert servers() is None and studio_tools.read("lookup")["attachedAgentIds"] == []
    equip("tool", "tag", False)
    assert studio_tools.read("tag")["attachedAgentIds"] == []
    equip("mcp", "local")
    assert list(chat_engine.find("reviewer").mcp_servers) == ["local"]
    assert "need no secrets" in equip("mcp", "secret", status=400)["detail"]
    equip("mcp", "missing", status=400)
    equip("tool", "missing", status=404)
    equip("tool", "tag", agent="codex", status=400)            # 설치된 에이전트는 받지 않는다
    tried = client.post("/api/studio/tools/tag/call", headers=human, json={"arguments": {"name": "draft"}})
    assert tried.json()["output"] == "#draft"
    assert client.post("/api/studio/tools/lookup/call", headers=human, json={"arguments": {}}).status_code == 400


def test_an_agent_holds_six_studio_tools(client, root):
    human = session(client)
    custom("reviewer")
    enable("reviewer")
    for n in range(7):
        body = {"id": f"tool{n}", "name": f"Tool {n}", "description": "Fill a shape", "operation": "template", "expression": "{{a}}"}
        assert client.post("/api/studio/tools", headers=human, json=body).status_code == 200
        answer = client.post("/api/studio/attachments", headers=human, json={"kind": "tool", "id": body["id"], "agentId": "reviewer", "attached": True})
        assert answer.status_code == (200 if n < 6 else 400), answer.text
    assert "up to 6" in answer.json()["detail"]


@needs("backend.mcp")
def test_studio_registered_mcp_tool_uses_only_attached_chat_server(client, root, monkeypatch):
    from backend.mcp import client as mcp

    headers = with_key(engine_connection())
    server = {"id": "sample", "transport": "stdio", "command": "example", "args": []}
    monkeypatch.setattr(chat_engine, "_registry_mcp_map", lambda: {"sample": server})
    custom("reviewer", harness={"mcp": ["sample"]})
    enable("reviewer")
    custom("other")
    enable("other")
    url = engine_url("tools")
    payload = {"agentId": "basic:codex", "threadId": "t-1", "id": "my_lookup", "name": "Lookup",
               "description": "Look up a record", "operation": "mcp", "serverId": "sample",
               "toolName": "lookup", "target_agent_id": "reviewer"}
    for patch in ({"command": "no"}, {"serverId": "unknown"}, {"target_agent_id": "other"}):
        assert client.post(url, headers=headers, json={**payload, **patch}).status_code == 400
    saved = client.post(url, headers=headers, json=payload)
    assert saved.status_code == 200, saved.text
    seen = []

    class Session:
        async def list_tools(self):
            return [mcp.MCPTool("lookup", "Lookup", {})]

        async def call_tool(self, name, arguments):
            seen.append((name, arguments))
            return mcp.MCPCallResult("found")

        async def close(self):
            seen.append("closed")

    async def connect(spec):
        assert spec["id"] == "sample" and spec["command"] == "example"
        return Session()

    monkeypatch.setattr(mcp, "connect", connect)
    call = {"agentId": "reviewer", "threadId": "t-2", "id": "my_lookup", "arguments": {"number": 7}}
    assert client.post(url + "/call", headers=headers, json=call).status_code == 409
    call["baseVersion"] = saved.json()["version"]
    assert client.post(url + "/call", headers=headers, json={**call, "agentId": "other"}).status_code == 403
    assert not seen
    answer = client.post(url + "/call", headers=headers, json=call)
    assert answer.status_code == 200 and answer.json()["output"] == "found", answer.text
    assert seen == [("lookup", {"number": 7}), "closed"]
    server["enabled"] = False
    assert client.post(url + "/call", headers=headers, json=call).status_code == 403


def test_inbox_reports_are_idempotent_on_the_report_key(client):
    from backend import reports

    key = engine_connection()
    custom("reviewer")
    enable("reviewer")
    body = {"threadId": "t-1", "agentId": "reviewer", "title": "Review done", "body": "Two bugs found.", "reportKey": "review-1"}
    first = client.post(engine_url("inbox"), headers=with_key(key), json=body)
    again = client.post(engine_url("inbox"), headers=with_key(key), json=body)
    assert first.status_code == again.status_code == 200
    assert first.json()["created"] is True and again.json() == {"id": first.json()["id"], "created": False}
    changed = client.post(engine_url("inbox"), headers=with_key(key), json={**body, "body": "Three bugs found."})
    assert changed.status_code == 409
    doc = reports.get_report(first.json()["id"])
    assert doc["personal_agent"] == "reviewer" and doc["source"] == {"kind": "engine", "thread_id": "t-1", "agent_id": "reviewer",
                                                                      "instance_id": "nabla-reviewer"}
    assert [row["id"] for row in reports.list_reports()["reports"]] == [first.json()["id"]]


# ── 주인의 길(계약 5 · 6) ─────────────────────────────────────────────────────
@pytest.mark.parametrize("route, patch", [("agents", (chat_engine, "listing")), ("teams", (None, "list_teams"))])
def test_an_unexpected_failure_is_audited_as_a_failure_without_its_text(root, monkeypatch, route, patch):
    """R1 P2 - 처리기 밖의 예외(저장소 · 서비스의 OSError)가 500 으로 나가면 감사 줄도 500 · `internal` 이다(전에는 200 · ok 로 남았다). 예외의 글은 원장에 없다.
    동기 문(`_serve` - 목록)과 비동기 문(`_serve_teams` - 팀 목록) 둘 다."""
    from backend import chat_engine_teams

    key = engine_connection()
    target, name = patch
    target = target or chat_engine_teams

    def broken(*args, **kwargs):
        raise OSError("synthetic storage failure at C:/synthetic/secret-path")

    monkeypatch.setattr(target, name, broken)
    loose = TestClient(create_app(), raise_server_exceptions=False, **LOCAL)
    answer = loose.get(engine_url(route), headers=with_key(key))
    assert answer.status_code == 500
    rows = [row for row in audit_rows(root, chat_engine.ENGINE_CALL) if json.loads(row["detail"])["route"] == route]
    assert len(rows) == 1
    detail = json.loads(rows[0]["detail"])
    assert (detail["status"], detail["ok"], detail.get("code")) == (500, False, "internal")
    assert "synthetic" not in json.dumps(rows[0])


def test_an_unexpected_failure_of_the_cost_door_is_audited_without_its_text(root, monkeypatch):
    """census - 비용 문(`admit`)은 `_serve` 를 쓰지 않아 뜻밖의 예외에는 호출 줄이 하나도 없었다(판정 줄도 그 앞의 실패면 없다). 이제 500 · `internal` 한 줄이고
    예외의 글은 원장에 없다."""
    from backend import chat_engine_api

    key = engine_connection()

    class BrokenDoor:
        @staticmethod
        def admit(conn, body):
            raise OSError("synthetic storage failure at C:/synthetic/secret-path")

    monkeypatch.setattr(chat_engine_api, "COST_DOOR", BrokenDoor)
    loose = TestClient(create_app(), raise_server_exceptions=False, **LOCAL)
    answer = loose.post(engine_url("admit"), headers=with_key(key), json=BASE)
    assert answer.status_code == 500
    rows = [row for row in audit_rows(root, chat_engine.ENGINE_CALL) if json.loads(row["detail"])["route"] == "admit"]
    assert len(rows) == 1
    detail = json.loads(rows[0]["detail"])
    assert (detail["status"], detail["ok"], detail.get("code"), detail.get("threadId")) == (500, False, "internal", "t-1")
    assert "synthetic" not in json.dumps(rows[0])


def test_an_install_without_setup_does_not_probe_the_engine(client, root, monkeypatch):
    """플랫폼 N7 - `nabla engine setup` 이 만든 것이 없으면 상태를 물을 때마다 기본 출처를 두드리지 않는다. 엔진이 그 출처에서 답해도 `reachable` 은 거짓이고
    출처 · 문제는 그대로 알린다. 갖추면 다시 잰다."""
    probes = []
    monkeypatch.setattr(chat_engine, "probe_health", lambda origin, **kw: probes.append(origin) or (True, "0.1.10-test"))
    state = client.get("/api/engine/status", headers=TOKEN).json()
    assert state["configured"] is False and state["reachable"] is False and state["version"] is None and state["problems"]
    assert state["serverOrigin"] and probes == []                                            # 출처는 알리되 두드리지 않는다
    assert chat_engine.status()["reachable"] is False and probes == []
    chat_engine.setup()
    after = client.get("/api/engine/status", headers=TOKEN).json()
    assert after["configured"] is True and after["reachable"] is True and probes == [state["serverOrigin"]]


def test_status_says_not_configured_until_setup_and_reads_the_engine_health(client, root, monkeypatch):
    before = client.get("/api/engine/status", headers=TOKEN)
    assert before.status_code == 200
    state = before.json()
    assert state["configured"] is False and state["reachable"] is False and state["version"] is None and state["problems"]
    assert state["webOrigin"] == "http://127.0.0.1:43733"
    chat_engine.setup()
    fake = FakeEngine(chat_engine.read_embed_secret())
    try:
        monkeypatch.setenv(chat_engine.SERVER_ORIGIN_ENV, fake.origin)
        after = client.get("/api/engine/status", headers=TOKEN).json()
        assert {k: after[k] for k in ("configured", "serverOrigin", "reachable", "version", "problems")} == {
            "configured": True, "serverOrigin": fake.origin, "reachable": True, "version": "0.1.10-test", "problems": []}
    finally:
        fake.close()
    monkeypatch.setenv(chat_engine.SERVER_ORIGIN_ENV, "http://192.168.1.20:43773")
    elsewhere = client.get("/api/engine/status", headers=TOKEN).json()
    assert elsewhere["configured"] is False and elsewhere["serverOrigin"] is None and elsewhere["reachable"] is False


def test_embed_calls_the_engine_with_the_secret_header_and_composes_the_url(client, engine_server):
    got = client.post("/api/engine/embed", headers=session(client))
    assert got.status_code == 200, got.text
    assert got.json() == {"url": "/api/runtime/pair?credential=one-time-test-credential"}
    assert engine_server.tickets == [True]                                                   # 비밀 머리를 실어 보냈다
    assert chat_engine.read_embed_secret() not in got.text


def foreign_listener(monkeypatch) -> None:
    """엔진의 포트를 다른 OS 사용자의 프로세스가 쥔 판 - 연결표에서 PID · uid 를 찾는 일은 진짜이고, 그 주인이 이 사용자인가의 OS 답만 "아니다" 로 꾸민다
    (시험 기계에 다른 OS 사용자를 만들 수 없다)."""
    from backend import loopback_peer

    monkeypatch.setattr(loopback_peer, "SAME_USER", lambda pid: False)
    monkeypatch.setattr(loopback_peer, "SAME_UID", lambda uid: False)


def test_embed_sends_the_secret_only_after_the_os_confirms_the_listener_is_this_users(client, engine_server):
    """R1 P0 - 상주 · 개발(관리 모드가 아닌) 판에서도 엔진의 포트를 쥔 프로세스가 이 OS 사용자의 것임을 확인한 뒤에만 비밀을 싣는다. 진짜 소켓 · 진짜 연결표다."""
    from backend import loopback_peer

    if not (sys.platform == "win32" or sys.platform.startswith("linux")):
        pytest.skip("the peer check answers only on Windows and Linux (elsewhere it refuses)")
    ok = client.post("/api/engine/embed", headers=session(client))
    assert ok.status_code == 200 and engine_server.tickets == [True]       # 이 프로세스가 띄운 가짜 엔진은 이 사용자의 것이다(진짜 조회)
    assert loopback_peer.SAME_USER is loopback_peer.win_same_user


def test_embed_never_sends_the_secret_to_a_listener_of_another_os_user(client, engine_server, monkeypatch):
    """R1 P0 - 엔진이 죽은 사이 그 포트를 남이 잡아 건강 답까지 흉내 내도 비밀 머리는 한 번도 나가지 않고, 닫힌 쪽의 502 `engine_unverified` 다."""
    foreign_listener(monkeypatch)
    refused = client.post("/api/engine/embed", headers=session(client))
    assert refused.status_code == 502 and refused.json()["error"]["code"] == "engine_unverified", refused.text
    assert "url" not in refused.json() and chat_engine.read_embed_secret() not in refused.text
    assert engine_server.tickets == [] and engine_server.requests == []                   # 그 연결에 한 바이트도 쓰지 않았다


def test_the_thread_api_never_sends_the_secret_to_a_listener_of_another_os_user(root, engine_server, monkeypatch):
    """계약 6a 의 스레드 API 도 같은 문을 지난다 - 남의 리스너에는 아무 요청도 가지 않고 503 `engine_unverified` 다."""
    from backend import engine_threads
    from backend.chat_engine import EngineError

    foreign_listener(monkeypatch)
    with pytest.raises(EngineError) as caught:
        engine_threads._call("GET", "/api/nabla/threads")
    assert caught.value.status == 503 and caught.value.code == "engine_unverified"
    assert engine_server.requests == []


def test_a_peer_check_that_cannot_answer_refuses(client, engine_server, monkeypatch):
    """확인이 답하지 못하면(OS 조회 실패 · 모르는 OS) 같지 않음이다 - 닫힌 쪽."""
    from backend import loopback_peer

    def broken(_pid):
        raise OSError("synthetic lookup failure")

    monkeypatch.setattr(loopback_peer, "SAME_USER", broken)
    monkeypatch.setattr(loopback_peer, "SAME_UID", broken)
    refused = client.post("/api/engine/embed", headers=session(client))
    assert refused.status_code == 502 and refused.json()["error"]["code"] == "engine_unverified"
    monkeypatch.setattr(loopback_peer, "SAME_USER", loopback_peer.win_same_user)
    monkeypatch.setattr(loopback_peer, "SAME_UID", loopback_peer._same_uid)
    monkeypatch.setattr(loopback_peer, "PLATFORM", "freebsd15")
    other_os = client.post("/api/engine/embed", headers=session(client))
    assert other_os.status_code == 502 and other_os.json()["error"]["code"] == "engine_unverified"
    assert engine_server.requests == []


def test_embed_with_a_framed_settings_page_passes_only_that_page_on(client, engine_server):
    """D670 - Settings 칸이 틀에 넣는 엔진 페이지 하나. 엔진에는 `{page}` 만 가고, 목록 밖 · 스레드와 함께 · 모르는 칸은 엔진을 부르기 전에 400 이다."""
    got = client.post("/api/engine/embed", headers=session(client), json={"page": "threads"})
    assert got.status_code == 200, got.text
    assert engine_server.bodies == [{"page": "threads"}]
    for body in ({"page": "providers"}, {"page": "Threads"}, {"page": ""}, {"page": 3}, {"page": "chat", "threadId": "t-1"},
                 {"page": "chat", "extra": True}):
        refused = client.post("/api/engine/embed", headers=session(client), json=body)
        assert refused.status_code == 400 and refused.json()["error"]["code"] == "invalid_request", body
    assert engine_server.tickets == [True]
    assert set(chat_engine.SETTINGS_PAGES) == {"notifications", "chat", "voice", "threads", "diffs", "projects-git", "scheduled", "keybindings",
                                              "browser", "computer-use", "connections", "maintenance", "diagnostics", "licenses"}


def test_embed_with_a_thread_still_passes_the_thread_on(client, engine_server):
    got = client.post("/api/engine/embed", headers=session(client), json={"threadId": "t-1"})
    assert got.status_code == 200, got.text
    assert engine_server.bodies == [{"threadId": "t-1"}]


def test_embed_takes_a_browser_session_only(client, engine_server):
    for mode in ("none", "all"):
        policy(mode)
        refused = client.post("/api/engine/embed", headers=TOKEN)
        assert refused.status_code == 403 and refused.json()["needs"] == "session"
    assert engine_server.tickets == []


def test_embed_without_setup_or_with_a_bad_engine_answer_fails_without_a_url(client, root, monkeypatch):
    missing = client.post("/api/engine/embed", headers=session(client))
    assert missing.status_code == 409 and missing.json()["error"]["code"] == "engine_not_configured"
    chat_engine.setup()
    fake = FakeEngine(chat_engine.read_embed_secret(), path="//elsewhere.example/steal")
    try:
        monkeypatch.setenv(chat_engine.SERVER_ORIGIN_ENV, fake.origin)
        bad = client.post("/api/engine/embed", headers=session(client))
        assert bad.status_code == 502 and "url" not in bad.json()
    finally:
        fake.close()
    unreachable = client.post("/api/engine/embed", headers=session(client))
    assert unreachable.status_code == 502 and unreachable.json()["error"]["code"] == "engine_unreachable"


def test_the_owner_listing_explains_eligibility(client):
    custom("reviewer")
    enable("reviewer")
    custom("sealed", harness_mode="isolated")
    got = client.get("/api/engine/agents", headers=TOKEN)
    assert got.status_code == 200
    rows = {row["agentId"]: row for row in got.json()["agents"]}
    assert rows["reviewer"]["eligibility"] == {"eligible": True, "inChat": True, "reasons": [], "notes": []}
    assert rows["sealed"]["eligibility"]["eligible"] is False and rows["sealed"]["eligibility"]["inChat"] is False
    assert "isolated harness" in rows["sealed"]["eligibility"]["reasons"][0]


def test_the_owner_listing_names_nablas_own_ceiling(client):
    """엔진의 런타임 모드는 plan · research 를 approval-required 하나로 보낸다 - Agent Hub 가 "모든 동작을 묻는다" 로 넓게 읽지 않게 Nabla 의 상한을 따로 싣는다(D662 4)."""
    for aid, ceiling in (("planner", "plan"), ("reader", "research"), ("editor", "edits")):
        custom(aid)
        enable(aid, ceiling=ceiling)
    rows = {row["agentId"]: row for row in client.get("/api/engine/agents", headers=TOKEN).json()["agents"]}
    assert (rows["planner"]["permissionCeiling"], rows["planner"]["runtimeModeCeiling"], rows["planner"]["memoryReadOnly"]) == ("plan", "approval-required", True)
    assert (rows["reader"]["permissionCeiling"], rows["reader"]["runtimeModeCeiling"], rows["reader"]["memoryReadOnly"]) == ("research", "approval-required", True)
    assert (rows["editor"]["permissionCeiling"], rows["editor"]["runtimeModeCeiling"], rows["editor"]["memoryReadOnly"]) == ("edits", "auto-accept-edits", False)


@pytest.mark.parametrize("mode", ["none", "auto", "all"])
def test_the_switches_pass_require_human(client, mode):
    custom("reviewer")
    policy(mode)
    token = client.put("/api/engine/agents/reviewer", headers=TOKEN, json={"enabled": True})
    if mode == "none":
        assert token.status_code == 200 and token.json()["enabled"] is True
    else:
        assert token.status_code == 403 and token.json()["needs"] == "session"
    person = client.put("/api/engine/agents/reviewer", headers=session(client), json={"enabled": True, "delegatable": False})
    assert person.status_code == 200 and person.json()["delegatable"] is True
    assert "delegatable" not in chat_engine.read_settings()["reviewer"]
    legacy = client.put("/api/engine/agents/reviewer", headers=session(client), json={"delegatable": False})
    assert legacy.status_code == 200 and legacy.json()["delegatable"] is True
    assert client.put("/api/engine/agents/reviewer", headers=session(client), json={"enabled": "yes"}).status_code == 400
    assert client.put("/api/engine/agents/nobody", headers=session(client), json={"enabled": True}).status_code == 404


def test_the_engine_reads_its_lists_again_right_after_a_person_changed_one(client, engine_server):
    """엔진은 목록을 10초마다 읽는다 - 방금 옮기거나 만든 에이전트에게 곧바로 보낸 메시지가 옛 목록에 걸리지 않게, 쓴 뒤에 한 번 읽으라고 한다(D848)."""
    def told():
        return [row for row in engine_server.requests if row[1] == "/api/nabla/lists/read"]

    custom("reviewer")
    refused = client.put("/api/engine/agents/reviewer", headers=session(client), json={"enabled": "yes"})
    assert refused.status_code == 400 and told() == []
    for method, path, body in (("put", "/api/engine/agents/reviewer", {"enabled": True}),
                               ("post", "/api/engine/agents", {"name": "Editor", "baseAgent": "claude", "instructions": "You edit."}),
                               ("put", "/api/engine/engines/codex", {"enabled": False})):
        engine_server.requests.clear()
        saved = getattr(client, method)(path, headers=session(client), json=body)
        assert saved.status_code in (200, 201), saved.text
        assert told() == [("POST", "/api/nabla/lists/read", True)], path


def test_create_makes_a_v1_inherit_agent_from_agent_hub_and_turns_it_on(client, root):
    first = skill("diff_review", title="Diff review")
    made = client.post("/api/engine/agents", headers=session(client), json={
        "name": "Code reviewer", "description": "Reviews diffs for correctness", "baseAgent": "claude", "model": "claude-sonnet-5-5",
        "effort": "high", "instructions": "You review diffs.\r\nBe brief.", "skills": ["diff_review"], "permissionCeiling": "edits"})
    assert made.status_code == 201, made.text
    row = made.json()
    assert row["agentId"] == "code_reviewer" and row["enabled"] is True and row["delegatable"] is True and row["refusal"] is None
    assert (row["model"], row["effort"], row["runtimeModeCeiling"], row["baseDriver"]) == ("claude-sonnet-5-5", "high", "auto-accept-edits", "claudeAgent")
    doc = roster.get_agent("code_reviewer")
    assert roster.agent_class(doc) == roster.CUSTOM and doc["harness_mode"] == "inherit"
    assert doc["provenance"]["origin"] == "Agent Hub" and doc["provenance"]["made_as"] == "custom"
    assert doc["harness"] == {"soul": "code_reviewer.md", "effort": "high", "skills": [first]} and "permission" not in doc["harness"]
    assert (root / "registry" / "souls" / "code_reviewer.md").read_bytes() == b"You review diffs.\nBe brief.\n"
    assert roster.validate_agent(doc) == []
    assert chat_engine.read_settings()["code_reviewer"] == {"enabled": True, "ceiling": "edits", "base_agent": "claude"}
    assert "config_dir" not in json.dumps(doc) and "env" not in doc["engine"]                 # 계정 폴더는 추적 파일에 없다(D173)
    again = client.post("/api/engine/agents", headers=session(client), json={"name": "Code reviewer", "baseAgent": "claude", "instructions": "x"})
    assert again.status_code == 201 and again.json()["agentId"] == "code_reviewer-2"


CREATE = {"id": "reviewer", "name": "Code reviewer", "baseAgent": "claude-work", "instructions": "You review diffs.", "permissionCeiling": "plan"}
MADE = {"enabled": True, "ceiling": "plan", "base_agent": "claude-work"}


def soul_file():
    return storage.registry_dir() / "souls" / "reviewer.md"


def nothing_kept():
    assert roster.get_agent("reviewer") is None and not soul_file().exists()
    assert "reviewer" not in chat_engine.read_settings()


def created_again(client):
    again = client.post("/api/engine/agents", headers=session(client), json=CREATE)
    assert again.status_code == 201, again.text
    assert again.json()["runtimeModeCeiling"] == "approval-required"
    assert chat_engine.read_settings()["reviewer"] == MADE


@pytest.mark.parametrize("failure", [TimeoutError("synthetic settings lock timeout"), OSError("synthetic disk failure")])
def test_create_that_cannot_write_its_settings_leaves_nothing_and_can_be_retried(client, root, monkeypatch, failure):
    """R1 P1 - 기반 계정 · 상한을 적는 설정 쓰기가 실패하면 로스터 편 · soul 파일도 남지 않는다(상한 없는 편이 남지 않는다). 같은 id 로 다시 만들 수 있다."""
    real = chat_engine.write_setting

    def broken(*args, **kwargs):
        raise failure

    monkeypatch.setattr(chat_engine, "write_setting", broken)
    failed = client.post("/api/engine/agents", headers=session(client), json=CREATE)
    assert failed.status_code == 503 and failed.json()["error"]["code"] == "unavailable", failed.text
    assert "nothing was kept" in failed.json()["error"]["message"]
    nothing_kept()
    monkeypatch.setattr(chat_engine, "write_setting", real)
    created_again(client)


@pytest.mark.parametrize("failure", [TimeoutError("synthetic settings lock timeout"), OSError("synthetic disk failure")])
def test_create_whose_last_switch_fails_takes_the_agent_back(client, root, monkeypatch, failure):
    """켜기(마지막 쓰기)가 실패하면 이미 선 로스터 편까지 걷는다 - 편 · 설정 줄 · soul 이 하나도 남지 않고 같은 id 로 다시 만든다."""
    real = chat_engine.write_setting

    def last_fails(agent_id, **fields):
        if fields == {"enabled": True}:
            raise failure
        return real(agent_id, **fields)

    monkeypatch.setattr(chat_engine, "write_setting", last_fails)
    failed = client.post("/api/engine/agents", headers=session(client), json=CREATE)
    assert failed.status_code == 503, failed.text
    nothing_kept()
    monkeypatch.setattr(chat_engine, "write_setting", real)
    created_again(client)


def test_an_agent_is_never_on_or_saved_without_its_account_and_ceiling_at_any_step(client, root, monkeypatch):
    """프로세스가 어느 쓰기 사이에서 죽어도 넓은 쪽이 남지 않는다 - 로스터 편이 서는 순간 그 설정 줄은 이미 기반 · 상한을 갖고, 켜짐은 편이 선 뒤에만 적힌다."""
    seen = []
    real_save, real_write = roster.save_agent, chat_engine.write_setting

    def save(doc, **kwargs):
        row = {k: v for k, v in (chat_engine.read_settings().get("reviewer") or {}).items()}
        seen.append(("roster", row))
        return real_save(doc, **kwargs)

    def write(agent_id, **fields):
        seen.append(("setting", roster.get_agent(agent_id) is not None, fields.get("enabled")))
        return real_write(agent_id, **fields)

    monkeypatch.setattr(roster, "save_agent", save)
    monkeypatch.setattr(chat_engine, "write_setting", write)
    assert client.post("/api/engine/agents", headers=session(client), json=CREATE).status_code == 201
    assert seen == [("setting", False, False), ("roster", {**MADE, "enabled": False}), ("setting", True, True)]


def test_create_whose_roster_save_fails_takes_its_settings_row_back(client, root, monkeypatch):
    """로스터 저장이 실패하면 먼저 적은 설정 줄과 soul 파일을 걷는다. 남은 설정 줄이 나중에 같은 id 의 편에 옛 상한 · 계정을 물려주지 않는다."""
    def broken(doc):
        raise OSError("synthetic roster failure")

    monkeypatch.setattr(roster, "save_agent", broken)
    failed = client.post("/api/engine/agents", headers=session(client), json=CREATE)
    assert failed.status_code == 503 and failed.json()["error"]["code"] == "unavailable", failed.text
    nothing_kept()


# ── 꺼진 채 만들기(D754) - 비서가 청한 에이전트 ────────────────────────────────
ASKED = {"name": "Reviewer", "description": "Reviews diffs", "base_agent": "claude-work", "persona": "You review diffs."}


def switch(client, on: bool):
    return client.put("/api/engine/agents/reviewer", headers=session(client), json={"enabled": on})


def both_switches() -> tuple:
    """(로스터의 `enabled` - 줄이 없으면 켜진 것으로 읽는다, Chat 스위치 - 줄이 없으면 꺼진 것으로 읽는다)"""
    return roster.get_agent("reviewer").get("enabled", True), chat_engine.read_settings()["reviewer"].get("enabled", False)


def test_an_agent_saved_for_review_is_off_everywhere_until_a_person_turns_it_on(client, root):
    """목록 · 맡기기 · 팀은 로스터의 `enabled` 를 읽고 Chat 은 제 스위치를 읽는다 - 비서가 만든 편은 둘 다 꺼져 있고, 사람이 Agent Hub 에서 한 번 켜면 둘 다 켜진다."""
    assert chat_engine.save_for_review(ASKED) == ("reviewer", "claude-code")
    assert both_switches() == (False, False) and soul_file().read_bytes() == b"You review diffs.\n"
    assert chat_engine.read_settings()["reviewer"] == {**MADE, "enabled": False}            # 고른 계정과 새 에이전트 창의 기본 상한(plan)
    turned_on = switch(client, True)
    assert turned_on.status_code == 200 and (turned_on.json()["enabled"], turned_on.json()["refusal"]) == (True, None), turned_on.text
    assert both_switches() == (True, True)
    assert switch(client, False).status_code == 200 and both_switches() == (True, False)    # 끄기는 전처럼 Chat 에서만 뺀다


def test_an_agent_saved_for_review_is_never_on_at_any_step(root, monkeypatch):
    """프로세스가 어느 쓰기 사이에서 죽어도 켜진 편이 남지 않는다 - 꺼짐을 적은 다음에 정의가 선다."""
    seen, real = [], roster._write_atomic

    def write(path, doc):
        real(path, doc)
        seen.append((roster.get_agent("reviewer") or {}).get("enabled", "no agent yet"))

    monkeypatch.setattr(roster, "_write_atomic", write)
    chat_engine.save_for_review(ASKED)
    assert seen == ["no agent yet", False]


def test_saving_for_review_takes_everything_back_when_its_record_cannot_be_written(root):
    """호스트의 주인 기록은 만들기의 마지막 걸음이다 - 그것이 실패하면 편 · 켜짐 상태 · 설정 줄 · 지시문이 하나도 남지 않고, 다시 만들면 같은 id 다."""
    def fails(agent_id):
        assert roster.get_agent(agent_id) is not None
        raise OSError("synthetic owner record failure")

    with pytest.raises(chat_engine.EngineError) as failed:
        chat_engine.save_for_review(ASKED, record=fails)
    assert failed.value.status == 503 and "nothing was kept" in failed.value.message
    nothing_kept()
    assert not roster.state_path("reviewer").exists()
    recorded = []
    assert chat_engine.save_for_review(ASKED, record=recorded.append)[0] == "reviewer" and recorded == ["reviewer"]


@pytest.mark.parametrize("failure, status", [(TimeoutError("synthetic lock timeout"), 503), (OSError("synthetic disk failure"), 503),
                                             (ValueError("synthetic change meanwhile"), 400)])
def test_turning_on_an_agent_the_roster_cannot_save_leaves_it_off(client, root, monkeypatch, failure, status):
    chat_engine.save_for_review(ASKED)

    def broken(doc, **kwargs):
        raise failure

    with monkeypatch.context() as patched:
        patched.setattr(roster, "save_agent", broken)
        assert switch(client, True).status_code == status
    assert both_switches() == (False, False)
    assert switch(client, True).status_code == 200 and both_switches() == (True, True)


def test_the_base_nobody_named_is_the_first_one_that_can_run_a_new_agent(root):
    """`agy`(Antigravity)는 로스터의 맨 앞이지만 Claude Code 와 Codex 가 하나도 없을 때만 저절로 고른다(D847). 고를 것이 없으면 무엇을 해야 하는지 말한다."""
    assert [doc["id"] for doc in roster.list_agents()] == ["agy", "claude-work", "claude", "codex"]
    assert chat_engine.base_for(None, None) == ("claude-work", "claude-code") and chat_engine.base_for(None, "codex") == ("codex", "codex")
    assert chat_engine.base_for("agy", None) == chat_engine.base_for(None, "antigravity") == ("agy", "antigravity")
    for base, model, says in (("nobody", None, "must be an installed agent"), ("claude", "codex", "runs on claude-code, not codex"),
                              (None, "grok", "No installed Claude Code, Codex or Antigravity agent runs on grok")):
        with pytest.raises(chat_engine.EngineError, match=says) as refused:
            chat_engine.base_for(base, model)
        assert refused.value.status == 400
    for ident in ("claude-work", "claude", "codex"):
        path = roster.agent_path(ident)
        atomic_io.write_json(path, {**json.loads(path.read_text(encoding="utf-8")), "enabled": False})
    with pytest.raises(chat_engine.EngineError, match="turned off. Turn it on in Agent Hub first"):
        chat_engine.base_for("claude", None)
    assert chat_engine.base_for(None, None) == ("agy", "antigravity")
    path = roster.agent_path("agy")
    atomic_io.write_json(path, {**json.loads(path.read_text(encoding="utf-8")), "enabled": False})
    with pytest.raises(chat_engine.EngineError, match="Ask your owner to add or turn on one of them in Agent Hub") as none:
        chat_engine.save_for_review({"name": "Reviewer"})
    assert (none.value.status, none.value.code) == (409, "no_base")
    assert roster.get_agent("reviewer") is None


def test_a_failed_undo_is_reported_and_the_same_request_finishes_it(client, root, monkeypatch):
    """되돌림의 실패를 삼키지 않는다 - 503 이 남은 것이 있다고 말한다. 남은 soul(같은 글)과 꺼진 설정 줄은 같은 요청의 다시 만들기가 잇는다. 남은 줄은 켜져 있지 않다."""
    real_unlink, real_save, real_forget = atomic_io.unlink, roster.save_agent, chat_engine.forget_setting

    def roster_fails(doc):
        raise OSError("synthetic roster failure")

    def stuck_unlink(path, **kwargs):
        if Path(path).name == "reviewer.md":
            raise OSError("synthetic unlink failure")
        return real_unlink(path, **kwargs)

    def stuck_forget(agent_id):
        raise TimeoutError("synthetic settings lock timeout")

    monkeypatch.setattr(roster, "save_agent", roster_fails)
    monkeypatch.setattr(atomic_io, "unlink", stuck_unlink)
    monkeypatch.setattr(chat_engine, "forget_setting", stuck_forget)
    failed = client.post("/api/engine/agents", headers=session(client), json=CREATE)
    assert failed.status_code == 503 and "could not remove" in failed.json()["error"]["message"], failed.text
    assert roster.get_agent("reviewer") is None and soul_file().exists()
    assert chat_engine.read_settings()["reviewer"]["enabled"] is False                  # 편 없는 줄은 꺼진 채다
    for target, name, real in ((atomic_io, "unlink", real_unlink), (roster, "save_agent", real_save), (chat_engine, "forget_setting", real_forget)):
        monkeypatch.setattr(target, name, real)
    created_again(client)
    assert soul_file().read_bytes() == b"You review diffs.\n"


@pytest.mark.parametrize("stuck", ["raises", "stays"])
def test_a_roster_entry_that_cannot_be_taken_back_keeps_its_prompt_and_its_off_settings_row(client, root, monkeypatch, stuck):
    """R6-A A2 - 로스터 편이 선 뒤 켜기가 실패하고 그 편을 걷지 못하면(걷기가 실패하거나 걷은 뒤에도 파일이 남는다) 설정 줄과 soul 은 걷지 않는다.
    남은 편은 제 프롬프트와 기반 계정 · 상한이 적힌 꺼진 줄을 갖는다 - 503 이 말하는 그대로다."""
    real_write, real_unlink = chat_engine.write_setting, atomic_io.unlink

    def last_fails(agent_id, **fields):
        if fields == {"enabled": True}:
            raise OSError("synthetic settings failure")
        return real_write(agent_id, **fields)

    def stuck_unlink(path, **kwargs):
        if Path(path).name == "reviewer.json":
            if stuck == "raises":
                raise PermissionError("synthetic sharing violation")
            return None
        return real_unlink(path, **kwargs)

    monkeypatch.setattr(chat_engine, "write_setting", last_fails)
    monkeypatch.setattr(atomic_io, "unlink", stuck_unlink)
    failed = client.post("/api/engine/agents", headers=session(client), json=CREATE)
    assert failed.status_code == 503 and "stays off in chat" in failed.json()["error"]["message"], failed.text
    assert roster.get_agent("reviewer") is not None
    assert soul_file().read_bytes() == b"You review diffs.\n"                               # 남은 편이 부르는 프롬프트
    assert chat_engine.read_settings()["reviewer"] == {**MADE, "enabled": False}           # 계정 · 상한 · 위임이 적힌 꺼진 줄


@pytest.mark.parametrize("fault", ["after_publication", "look_fails"])
def test_an_interruption_around_roster_publication_keeps_the_prompt_and_the_off_settings_row(client, root, monkeypatch, fault):
    """R7-A F3 - 표지("roster")는 편을 낸 뒤에 적힌다. 낸 바로 뒤 끊기면(after_publication) 표지 없이 편이 서 있으므로, 되돌림은 걷기 전에 편 파일을
    찾아보고 설정 줄 · soul 을 남긴다. 찾아보기가 실패해도(look_fails) 남긴다 - 모르면 남은 편이다."""
    real_save, real_path = roster.save_agent, roster.agent_path

    def interrupted(doc, **kwargs):
        if fault == "after_publication":
            real_save(doc, **kwargs)
        else:
            def no_look(agent_id):
                raise OSError("synthetic roster lookup failure")
            monkeypatch.setattr(roster, "agent_path", no_look)
        raise OSError("synthetic interruption")

    monkeypatch.setattr(roster, "save_agent", interrupted)
    failed = client.post("/api/engine/agents", headers=session(client), json=CREATE)
    monkeypatch.setattr(roster, "agent_path", real_path)
    assert failed.status_code == 503 and "stays off in chat" in failed.json()["error"]["message"], failed.text
    assert (roster.get_agent("reviewer") is not None) is (fault == "after_publication")
    assert soul_file().read_bytes() == b"You review diffs.\n"                               # 남은 편이 부르는 프롬프트
    assert chat_engine.read_settings()["reviewer"] == {**MADE, "enabled": False}           # 계정 · 상한 · 위임이 적힌 꺼진 줄


def test_delete_allows_reuse_of_id_but_keeps_shared_instructions(client, root):
    assert client.post("/api/engine/agents", headers=session(client), json=CREATE).status_code < 300
    roster.delete_agent("reviewer")
    assert not soul_file().exists()
    again = client.post("/api/engine/agents", headers=session(client), json={**CREATE, "instructions": "Check tests."})
    assert again.status_code < 300, again.text
    custom("sharer", soul=None, harness={"soul": "reviewer.md"})
    roster.delete_agent("reviewer")
    assert soul_file().read_text(encoding="utf-8").strip() == "Check tests."


def test_a_stranded_prompt_with_other_text_or_in_use_is_never_taken_over(client, root):
    """같은 글이 아닌 soul, 또는 다른 편이 soul 로 쓰는 파일은 앞선 만들기의 잔여물이 아니다 - 409 이고 그 파일의 바이트는 그대로다."""
    soul_file().parent.mkdir(parents=True, exist_ok=True)
    soul_file().write_bytes(b"An owner prompt.\n")
    refused = client.post("/api/engine/agents", headers=session(client), json=CREATE)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "conflict"
    assert soul_file().read_bytes() == b"An owner prompt.\n"
    soul_file().write_bytes(b"You review diffs.\n")
    custom("sharer", soul=None, harness={"soul": "reviewer.md"})
    shared = client.post("/api/engine/agents", headers=session(client), json=CREATE)
    assert shared.status_code == 409 and roster.get_agent("reviewer") is None
    assert soul_file().read_bytes() == b"You review diffs.\n"
    assert "registry/souls/reviewer.md" in shared.json()["error"]["message"] and "agent sharer" in shared.json()["error"]["message"]


def test_a_stranded_prompt_names_the_file_to_remove(client, root):
    """census R1 - 글이 다른 남은 soul 은 영영 409 였고 어느 파일인지 말하지 않았다. 아무도 쓰지 않는 파일이면 그 파일(데이터 뿌리 기준)을 짚고 지우면 된다고 말한다.
    지우면 같은 요청이 선다."""
    soul_file().parent.mkdir(parents=True, exist_ok=True)
    soul_file().write_bytes(b"An earlier draft.\n")
    refused = client.post("/api/engine/agents", headers=session(client), json=CREATE)
    error = refused.json()["error"]
    assert refused.status_code == 409 and error["code"] == "conflict"
    assert error["message"] == "A prompt file registry/souls/reviewer.md already exists and no agent uses it"
    assert "remove registry/souls/reviewer.md" in error["hint"]
    assert soul_file().read_bytes() == b"An earlier draft.\n"
    soul_file().unlink()
    created_again(client)


@pytest.mark.parametrize("spelled", ["reviewer.md", "Reviewer.md"])
@pytest.mark.parametrize("user", ["team", "harness"])
def test_a_same_text_prompt_another_consumer_names_is_never_adopted(client, root, user, spelled):
    """A/P3 - 바이트가 같아도 다른 쓰임(팀 노드의 `soul`, 하네스 빌더가 구운 편의 덧말)이 이름으로 부르는 soul 은 잔여물이 아니다 - 잇지 않고 409 가 그 쓰임을 말한다.
    이름은 대소문자를 가리지 않고 맞댄다 - Windows 의 파일 체계에서 `Reviewer.md` 는 같은 파일이다(독립 검토 P3)."""
    soul_file().parent.mkdir(parents=True, exist_ok=True)
    soul_file().write_bytes(b"You review diffs.\n")
    if user == "team":
        teams = storage.structures_dir()
        teams.mkdir(parents=True, exist_ok=True)
        (teams / "review-team.json").write_text(json.dumps({"meta": {"id": "review-team", "name": "Review team"},
                                                              "graph": {"nodes": [{"id": "n1", "soul": spelled}], "edges": []}}), encoding="utf-8")
        named = "team review-team"
    else:
        custom("dsh_helper", soul=None, notes=f"soul {spelled} · skills writing.md")
        named = "agent dsh_helper"
    refused = client.post("/api/engine/agents", headers=session(client), json=CREATE)
    assert refused.status_code == 409 and roster.get_agent("reviewer") is None, refused.text
    assert named in refused.json()["error"]["message"] and refused.json()["error"]["hint"] == "Choose a different id"
    assert soul_file().read_bytes() == b"You review diffs.\n"


def test_a_failed_create_never_removes_a_prompt_it_adopted(client, root, monkeypatch):
    """A/P3 - 이어 쓴 잔여물은 이 요청이 쓴 것이 아니다. 뒤의 쓰기가 실패해도 되돌림이 그 파일을 지우지 않는다(전에는 이어 써도 `wrote` 에 soul 을 넣어 지웠다)."""
    soul_file().parent.mkdir(parents=True, exist_ok=True)
    soul_file().write_bytes(b"You review diffs.\n")

    def broken(doc):
        raise OSError("synthetic roster failure")

    monkeypatch.setattr(roster, "save_agent", broken)
    failed = client.post("/api/engine/agents", headers=session(client), json=CREATE)
    assert failed.status_code == 503, failed.text
    assert soul_file().read_bytes() == b"You review diffs.\n" and roster.get_agent("reviewer") is None
    assert "reviewer" not in chat_engine.read_settings()


def test_create_does_not_overwrite_a_prompt_file_made_meanwhile(client, root, monkeypatch):
    """`_taken` 뒤에 다른 손이 같은 soul 파일을 만들었으면 덮지 않고 409 다 - 그 파일은 이 요청의 것이 아니라 되돌림도 지우지 않는다."""
    real = atomic_io.create_text

    def race(path, text, **kwargs):
        Path(path).write_bytes(b"Made meanwhile.\n")
        return real(path, text, **kwargs)

    monkeypatch.setattr(atomic_io, "create_text", race)
    refused = client.post("/api/engine/agents", headers=session(client), json=CREATE)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "conflict", refused.text
    assert soul_file().read_bytes() == b"Made meanwhile.\n" and roster.get_agent("reviewer") is None
    assert "reviewer" not in chat_engine.read_settings()


def test_create_refuses_before_writing_anything_while_the_settings_file_is_unreadable(client, root):
    chat_engine.settings_path().parent.mkdir(parents=True, exist_ok=True)
    chat_engine.settings_path().write_bytes(b"{broken")
    refused = client.post("/api/engine/agents", headers=session(client), json=CREATE)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "settings_unreadable"
    assert roster.get_agent("reviewer") is None and not soul_file().exists()
    assert chat_engine.settings_path().read_bytes() == b"{broken"


def test_delete_refuses_while_the_settings_file_is_unreadable_and_leaves_no_row_for_a_gone_agent(client, root):
    """A/P3 - 지우기는 편을 지운 뒤 설정 줄을 걷고 그 실패를 삼켰다. 읽을 수 없는 설정 파일이면 켜진 줄이 없는 편의 이름으로 남아, 파일을 되살린 뒤 같은 id 로 들인 편이
    그 켜짐 · 상한 · 계정을 물려받았다. 이제 줄을 먼저 걷고, 걷지 못하면 지우지 않는다(409 - 아무것도 바뀌지 않는다). 파일이 고쳐지면 지우기가 줄까지 걷는다."""
    custom("reviewer")
    enable("reviewer", ceiling="edits", base_agent="claude-work", delegatable=True)
    good = chat_engine.settings_path().read_bytes()
    chat_engine.settings_path().write_bytes(b"{broken")
    refused = client.delete("/api/registry/roster/reviewer", headers=TOKEN)
    assert refused.status_code == 409 and "was not deleted" in refused.json()["detail"] and "engine-agents.json" in refused.json()["detail"]
    assert roster.get_agent("reviewer") is not None and chat_engine.settings_path().read_bytes() == b"{broken"
    chat_engine.settings_path().write_bytes(good)                                     # 사람이 파일을 되살린다
    assert client.delete("/api/registry/roster/reviewer", headers=TOKEN).status_code == 200
    assert roster.get_agent("reviewer") is None and "reviewer" not in chat_engine.read_settings()


def test_delete_that_cannot_take_the_lock_keeps_the_agent(client, root, monkeypatch, caplog):
    """줄을 걷는 잠금이 시간을 넘기면 편을 지우지 않는다 - 지운 편의 이름으로 켜진 줄이 남는 자리가 없다."""
    custom("reviewer")
    enable("reviewer")

    def stuck(agent_id):
        raise TimeoutError("synthetic settings lock timeout")

    monkeypatch.setattr(chat_engine, "forget_setting", stuck)
    with caplog.at_level("WARNING", logger="nabla.roster"):
        with pytest.raises(roster.AgentNotDeleted, match="was not deleted") as caught:
            roster.delete_agent("reviewer")
    assert "TimeoutError" not in str(caught.value) and "TimeoutError" in caplog.text
    assert roster.get_agent("reviewer") is not None and chat_engine.read_settings()["reviewer"]["enabled"] is True


def test_a_switch_write_during_a_delete_waits_and_leaves_no_row_for_the_gone_agent(client, root, monkeypatch):
    """A/P3 재검 - 지우기는 줄을 걷고(설정 잠금) 잠금을 놓은 뒤 편을 지운다. 스위치 쓰기가 그 사이에 들어오면 곧 사라질 편의 이름으로 줄을 새로 썼다. 이제 스위치
    쓰기는 지우기와 같은 저장소 잠금 안에서 찾고 쓰므로 지우기가 끝날 때까지 기다리고, 그때는 편이 없어 404 다 - 지운 편의 줄은 남지 않는다."""
    custom("reviewer")
    real_unlink = atomic_io.unlink
    seen: dict = {}

    def toggle():
        try:
            seen["out"] = chat_engine.set_switches("reviewer", {"enabled": True})
        except chat_engine.EngineError as exc:
            seen["status"] = exc.status

    worker = threading.Thread(target=toggle, daemon=True)

    def unlink(path, *args, **kwargs):
        if Path(path).name == "reviewer.json" and "blocked" not in seen:        # 줄은 걷혔고 편은 아직 있다 - 그 틈에 켜기가 온다
            worker.start()
            worker.join(1.5)
            seen["blocked"] = worker.is_alive()
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(atomic_io, "unlink", unlink)
    roster.delete_agent("reviewer")
    worker.join(30)
    assert seen.get("blocked") is True and seen.get("status") == 404
    assert roster.get_agent("reviewer") is None and "reviewer" not in chat_engine.read_settings()


HTTP_ENTRY = {"id": "local-http", "interface": "api", "submodels": ["m1"],
              "api": {"format": "openai_compat", "base_url": "http://127.0.0.1:9/v1", "api_key_env": None, "model": "m1"}}


def test_a_model_or_harness_delete_removes_nothing_while_the_agent_cannot_be_deleted(client, root):
    """A/P3 재검(독립 검토 P2) - 모델 · 하네스 지우기는 `delete_agent` 의 거절(ValueError)을 삼켰다. 읽을 수 없는 설정 파일이면 모델은 지워지고 편은 남은 채
    200 `{deleted: true}`, 하네스 지우기는 편이 남았는데 404 `Nothing to remove` 였다(있는데 안 도는 편). 이제 둘 다 아무것도 지우지 않고 409 로 그 까닭을 말한다."""
    assert client.post("/api/registry/models", json=HTTP_ENTRY, headers=TOKEN).status_code == 200
    assert roster.exists("local-http")
    enable("local-http")
    good = chat_engine.settings_path().read_bytes()
    chat_engine.settings_path().write_bytes(b"{broken")
    for path in ("/api/registry/models/local-http", "/api/registry/harness/local-http"):
        refused = client.delete(path, headers=TOKEN)
        assert refused.status_code == 409, (path, refused.text)
        assert "'local-http' was not deleted" in refused.json()["detail"] and "engine-agents.json" in refused.json()["detail"]
        assert roster.exists("local-http") and any(r.get("id") == "local-http" for r in storage.read_model_rows())
    chat_engine.settings_path().write_bytes(good)
    assert client.delete("/api/registry/models/local-http", headers=TOKEN).status_code == 200
    assert not roster.exists("local-http") and "local-http" not in chat_engine.read_settings()


def test_a_model_delete_that_loses_the_agent_race_does_not_answer_success(client, root, monkeypatch):
    """잰 뒤 그 사이에 설정 줄 걷기가 실패하면(잠금 시간 넘김) 모델은 이미 지워졌다 - 그래도 200 이 아니라 409 로 편이 남았다고 말한다."""
    assert client.post("/api/registry/models", json=HTTP_ENTRY, headers=TOKEN).status_code == 200

    def stuck(agent_id):
        raise TimeoutError("synthetic settings lock timeout")

    monkeypatch.setattr(chat_engine, "forget_setting", stuck)
    got = client.delete("/api/registry/models/local-http", headers=TOKEN)
    assert got.status_code == 409 and got.json()["detail"].startswith("The model was removed, but 'local-http' was not deleted")
    assert "TimeoutError" not in got.json()["detail"]
    assert roster.exists("local-http")


def test_an_endpoint_delete_removes_nothing_while_its_agent_cannot_be_deleted(client, root, monkeypatch):
    """끝점 지우기도 같다 - 그 끝점의 행으로 등록이 만든 편을 지울 수 없으면 끝점을 지우기 전에 409 다."""
    from backend import model_catalog

    assert client.post("/api/registry/models", json=HTTP_ENTRY, headers=TOKEN).status_code == 200
    doc = roster.get_agent("local-http")                                              # 등록이 만든 편의 표지(출처 form + 자기 행)
    assert (doc.get("engine") or {}).get("model_id") == "local-http" and (doc.get("provenance") or {}).get("source") == "form"

    class Catalog:
        harnesses = {"synthetic-harness": {"rows": {"local-http": "synthetic-endpoint"}}}

    removed = []
    monkeypatch.setattr(model_catalog, "load", lambda *a, **k: Catalog())
    monkeypatch.setattr(model_catalog, "delete_endpoint", lambda eid: removed.append(eid) or {"id": eid, "rows": ["local-http"]})
    chat_engine.settings_path().parent.mkdir(parents=True, exist_ok=True)
    chat_engine.settings_path().write_bytes(b"{broken")
    refused = client.delete("/api/registry/model-catalog/endpoints/synthetic-endpoint", headers=TOKEN)
    assert refused.status_code == 409 and "'local-http' was not deleted" in refused.json()["detail"]
    assert removed == [] and roster.exists("local-http")


def test_create_builds_on_a_codex_base_as_the_form_offers(client):
    """Agent Hub 의 만들기 창은 Codex 기본 에이전트도 기반으로 내놓는다(계약 5절 - Claude Code · Codex · Antigravity 와 그 계정, DeepSeek, `engineAgent.js` 의 `BASE_HARNESSES`).
    같은 본문으로 만든 편은 엔진의 codex 드라이버로 서고 켜진 채다."""
    made = client.post("/api/engine/agents", headers=session(client), json={
        "name": "Codex reviewer", "description": "", "baseAgent": "codex", "model": None, "instructions": "You review diffs.", "skills": [],
        "permissionCeiling": "plan", "delegatable": False})
    assert made.status_code == 201, made.text
    row = made.json()
    assert (row["agentId"], row["baseDriver"], row["enabled"], row["runtimeModeCeiling"]) == ("codex_reviewer", "codex", True, "approval-required")
    assert row["refusal"] is None and row["eligibility"]["eligible"] is True
    assert chat_engine.read_settings()["codex_reviewer"]["base_agent"] == "codex"


@pytest.mark.parametrize("instructions", [None, "", "   \r\n  "])
def test_create_without_instructions_writes_no_prompt_file(client, root, instructions):
    """D699 2 - 지시문은 고를 수 있다. 없거나 공백뿐이면 만들기가 성공하고 soul 파일 · `harness.soul` 이 없다(그 CLI 자기 지시만 실린다)."""
    before = sorted(p.name for p in (root / "registry" / "souls").iterdir())
    body = {"name": "Plain reviewer", "baseAgent": "claude", "permissionCeiling": "plan"}
    if instructions is not None:
        body["instructions"] = instructions
    made = client.post("/api/engine/agents", headers=session(client), json=body)
    assert made.status_code == 201, made.text
    row = made.json()
    assert row["agentId"] == "plain_reviewer" and row["enabled"] is True and row["refusal"] is None
    doc = roster.get_agent("plain_reviewer")
    assert roster.agent_class(doc) == roster.CUSTOM and "soul" not in doc.get("harness", {})
    assert roster.validate_agent(doc) == []
    assert sorted(p.name for p in (root / "registry" / "souls").iterdir()) == before
    overlay = client.post(engine_url("overlay"), headers=with_key(engine_connection()),
                          json={"agentId": "plain_reviewer", "revision": row.get("revision", 1), "threadId": "t-1", "instanceId": "nabla-plain_reviewer",
                                "model": None, "runtimeMode": "approval-required", "cwd": "C:/work/repo"})
    assert overlay.status_code == 200, overlay.text
    assert "## 성향 (Soul)" not in overlay.json()["instructions"]


@pytest.mark.parametrize("bad_value", [None, ["x"], 42, True])
def test_create_refuses_instructions_that_are_not_text(client, root, bad_value):
    before = sorted(p.name for p in (root / "registry" / "souls").iterdir())
    refused = client.post("/api/engine/agents", headers=session(client), json={"name": "A", "baseAgent": "claude", "instructions": bad_value})
    assert refused.status_code == 400 and "instructions" in refused.json()["error"]["message"]
    assert sorted(p.name for p in (root / "registry" / "souls").iterdir()) == before
    assert roster.get_agent("a") is None


@pytest.mark.parametrize("body,needle", [
    ({"baseAgent": "claude", "instructions": "x"}, "name"),
    ({"name": "A", "baseAgent": "agy", "instructions": "x", "permissionCeiling": "plan"}, "read-only access"),
    ({"name": "A", "baseAgent": "nobody", "instructions": "x"}, "baseAgent"),
    ({"name": "A", "baseAgent": "claude", "instructions": "x", "skills": ["missing_skill"]}, "skill"),
    ({"name": "A", "baseAgent": "claude", "instructions": "x", "model": "claude-nonexistent-9"}, "model"),
    ({"name": "A", "baseAgent": "claude", "instructions": "x", "permissionCeiling": "root"}, "permissionCeiling"),
    ({"name": "A", "baseAgent": "claude", "instructions": "x", "extra": 1}, "An agent holds"),
    ({"name": "A", "baseAgent": "claude", "instructions": "x", "enabled": False}, "An agent holds"),      # 꺼진 채 만들기는 HTTP 로 고르지 못한다
])
def test_create_refuses_bad_agents_without_leaving_files_behind(client, root, body, needle):
    before = sorted(p.name for p in (root / "registry" / "souls").iterdir())
    refused = client.post("/api/engine/agents", headers=session(client), json=body)
    assert refused.status_code == 400, refused.text
    assert needle in refused.json()["error"]["message"]
    assert sorted(p.name for p in (root / "registry" / "souls").iterdir()) == before
    assert [doc["id"] for doc in roster.list_agents() if roster.agent_class(doc) == roster.CUSTOM] == []


def test_create_refuses_instructions_that_hold_a_secret(client):
    from _chat_engine_world import fake_openai_key

    refused = client.post("/api/engine/agents", headers=session(client),
                          json={"name": "Leaky", "baseAgent": "claude", "instructions": "Use " + fake_openai_key()})
    assert refused.status_code == 400 and fake_openai_key() not in refused.text


@pytest.mark.parametrize("mode", ["auto", "all"])
def test_create_passes_require_human(client, mode):
    policy(mode)
    refused = client.post("/api/engine/agents", headers=TOKEN, json={"name": "A", "baseAgent": "claude", "instructions": "x"})
    assert refused.status_code == 403 and refused.json()["needs"] == "session"
    assert [doc["id"] for doc in roster.list_agents() if roster.agent_class(doc) == roster.CUSTOM] == []


def test_the_capability_is_local_only_and_off_by_default(root):
    assert groups.CAPABILITIES[chat_engine.CAPABILITY] is False
    assert groups.CAPABILITY_KINDS[chat_engine.CAPABILITY] == ("local",)
    for kind in ("personal", "service"):
        with pytest.raises(tasks.Invalid):
            tasks.put_connection("bot-x", {"kind": kind, "can": {"chat_engine": True}})


# ── 앱 중계(D661 2) ───────────────────────────────────────────────────────────
class FakeBridges:
    """다리의 루프 자리 - 다리를 띄우지 않고 받은 자리(`_Target`)와 요청만 적는다. 진짜 중계 · 다리 · 앱의 끝에서 끝까지는 `test_engine_apps_relay.py` 가 잰다."""

    TOOLS = [{"name": "filesystem__read_text_file", "description": "[filesystem] Read a file", "inputSchema": {"type": "object"}}]

    def __init__(self):
        self.calls: list[tuple] = []
        self.answer = {"content": [{"type": "text", "text": "hello"}], "isError": False}

    async def list_tools(self, target, budget=None):
        self.calls.append(("list", target))
        return list(self.TOOLS)

    async def call_tool(self, target, name, arguments, budget=None):
        self.calls.append(("call", target, name, arguments))
        return self.answer


@pytest.fixture
def bridges(monkeypatch):
    fake = FakeBridges()
    monkeypatch.setattr(chat_engine_apps._Manager, "run", lambda self, work, timeout, **_: asyncio.run(work(fake)))
    return fake


_WORK_REPO = str(Path("C:/work/repo") if os.name == "nt" else Path("/work/repo"))


def apps_ready(client, key, *, aid="reviewer", ceiling="edits", thread="t-1") -> dict:
    """앱(Filesystem)이 이어진 특화 에이전트 하나와, 엔진이 그 스레드의 오버레이를 받아 간 뒤 - 중계의 선언을 돌려준다."""
    custom(aid)
    enable(aid, ceiling=ceiling)
    app_connections.add({"app": "filesystem", "agents": [aid]})
    overlay = client.post(engine_url("overlay"), headers=with_key(key),
                          json={"agentId": aid, "revision": 1, "threadId": thread, "instanceId": f"nabla-{aid}", "model": None,
                                "runtimeMode": "approval-required", "cwd": _WORK_REPO})
    assert overlay.status_code == 200 and overlay.json()["refusal"] is None, overlay.text
    return overlay.json()["mcpServers"]["nabla-apps"]


@needs("backend.mcp")
def test_the_apps_relay_reaches_the_agents_bridge_with_the_key_and_every_call_is_audited(client, root, bridges):
    from backend.mcp import app_server

    key = engine_connection()
    relay = apps_ready(client, key)
    assert relay["args"][relay["args"].index("--control-plane") + 1] == "http://127.0.0.1:8100"      # 이 요청을 받은 루프백 자리
    listed = client.get(engine_url("apps/tools"), headers=with_key(key), params={"agentId": "reviewer", "threadId": "t-1"})
    assert listed.status_code == 200 and listed.json() == {"tools": FakeBridges.TOOLS}, listed.text
    called = client.post(engine_url("apps/tools/filesystem__read_text_file"), headers=with_key(key),
                         json={"threadId": "t-1", "agentId": "reviewer", "arguments": {"path": "a.txt"}})
    assert called.status_code == 200 and called.json() == bridges.answer, called.text
    (kind, target), call = bridges.calls
    assert kind == "list" and call[2:] == ("filesystem__read_text_file", {"path": "a.txt"}) and call[1] == target
    assert (target.agent, target.thread, target.launch) == ("reviewer", "t-1", ("write", _WORK_REPO))
    assert target.command == sys.executable and target.args == ("-I", str(app_server.BRIDGE))     # 지금의 다리 그대로(`app_server.bridge_server`)
    env = target.env
    assert {name for name in env if name.startswith("NABLA_")} == {"NABLA_ROOT", "NABLA_APPS_AGENT", "NABLA_APPS_ACCESS", "NABLA_APPS_NETWORK",
                                                                    "NABLA_APPS_ORIGIN", "NABLA_APPS_WORKSPACE"}       # 요청 도구 · 팀은 없다
    assert (env["NABLA_APPS_AGENT"], env["NABLA_APPS_ACCESS"], env["NABLA_APPS_NETWORK"]) == ("reviewer", "write", "allow")
    assert json.loads(env["NABLA_APPS_ORIGIN"]) == {"kind": "engine", "thread": "t-1"}
    assert env["NABLA_APPS_WORKSPACE"] == _WORK_REPO
    assert env["PYTHON_KEYRING_BACKEND"] == "keyring.backends.fail.Keyring"           # 봉인된 백엔드가 띄우는 다리도 봉인된다
    assert key not in json.dumps(env) and "NABLA_API_TOKEN" not in env
    calls = [json.loads(row["detail"]) for row in audit_rows(root, chat_engine.ENGINE_CALL)]
    assert [(row["route"], row["status"], row.get("threadId")) for row in calls[-2:]] == [
        ("apps.tools", 200, "t-1"), ("apps.call.filesystem__read_text_file", 200, "t-1")]
    assert key not in json.dumps(calls)


@needs("backend.mcp")
@pytest.mark.parametrize("thread_kind,access", [
    ("plan_task", "read"), ("research_task", "read"), ("edits_task", "write"), ("plan_task_subagent", "read"), ("tui", "write"),
    ("broken_record", "read"), ("not_nablas", "write"), ("task_gone", "read"),
])
def test_the_apps_bridge_of_a_task_thread_follows_the_tasks_approved_access(client, root, bridges, thread_kind, access):
    """상한이 edits 인 특화 에이전트에게 맡긴 Task 라도 그 Task 가 읽기(plan · research)로 승인됐으면 그 스레드의 다리는 읽기다(R3) - Task 가 위임한 일의 스레드도 같다.
    사람의 대화(TUI · Nabla 가 만들지 않은 스레드)는 에이전트의 상한 그대로다. 기록이 깨졌거나 Task 를 읽지 못하면 읽기다."""
    from _engine_fake import delegated_task, engine_runner, task_connection, write_record
    from backend import engine_threads

    key = engine_connection()
    custom("reviewer")
    enable("reviewer", ceiling="edits")
    app_connections.add({"app": "filesystem", "agents": ["reviewer"]})
    task_connection(root, agents=("reviewer",))
    thread = engine_threads.new_id()
    if thread_kind.endswith("_task") or thread_kind in ("plan_task_subagent", "task_gone"):
        permission = {"research_task": "research", "edits_task": "edits"}.get(thread_kind, "plan")
        # 연결은 plan · edits 로 청하고, 승인 카드의 권한(runner)은 그 노드의 것이다 - research 는 거기서만 선다
        task = delegated_task(root, agent="reviewer", permission="edits" if permission == "edits" else "plan",
                              runner=engine_runner("reviewer", permission=permission))
        parent = write_record(caller_key=task["id"], thread_id=thread if thread_kind != "plan_task_subagent" else None)
        if thread_kind == "plan_task_subagent":
            engine_threads.write_lineage(thread, root_thread_id=parent["thread_id"], task_id=task["id"], parent_thread_id=parent["thread_id"])
        if thread_kind == "task_gone":
            tasks.task_path(task["id"]).unlink()
    elif thread_kind == "tui":
        write_record(caller_kind="tui", sender="person", thread_id=thread)
    elif thread_kind == "broken_record":
        write_record(caller_kind="tui", sender="person", thread_id=thread)
        engine_threads.record_path(thread).write_text("{not json", encoding="utf-8")
    overlay = client.post(engine_url("overlay"), headers=with_key(key),
                          json={"agentId": "reviewer", "revision": 1, "threadId": thread, "instanceId": "nabla-reviewer", "model": None,
                                "runtimeMode": "approval-required", "cwd": "C:/work/repo"})
    assert overlay.status_code == 200 and "nabla-apps" in overlay.json()["mcpServers"], overlay.text
    listed = client.get(engine_url("apps/tools"), headers=with_key(key), params={"agentId": "reviewer", "threadId": thread})
    assert listed.status_code == 200, listed.text
    target = bridges.calls[-1][1]
    assert target.launch[0] == access and target.env["NABLA_APPS_ACCESS"] == access
    called = client.post(engine_url("apps/tools/filesystem__read_text_file"), headers=with_key(key),
                         json={"threadId": thread, "agentId": "reviewer", "arguments": {}})
    assert called.status_code == 200 and bridges.calls[-1][1].launch[0] == access                 # 부름도 같은 접근 단의 다리로 간다


def test_the_apps_routes_take_only_this_computer_and_a_connection_with_the_capability(root, bridges):
    params = {"agentId": "reviewer", "threadId": "t-1"}
    off = engine_connection(on=False)
    refused = TestClient(create_app(), **LOCAL).get(engine_url("apps/tools"), headers=with_key(off), params=params)
    assert refused.status_code == 403 and refused.json() == {"detail": connection_keys.NOT_ENABLED}
    tasks.put_connection(CONN, {**tasks.get_connection(CONN), "can": {**tasks.get_connection(CONN)["can"], chat_engine.CAPABILITY: True}})
    remote = TestClient(create_app(), base_url="http://127.0.0.1:8100", client=("10.0.0.5", 50000))
    far = remote.post(engine_url("apps/tools/filesystem__read_text_file"), headers=with_key(off), json={**params, "arguments": {}})
    assert far.status_code == 403 and far.json()["error"]["code"] == "loopback_only"
    assert bridges.calls == []


@needs("backend.mcp")
def test_a_thread_without_a_usable_folder_gets_its_own_scratch_folder_and_never_the_shared_run_folder(client, root, bridges, monkeypatch):
    """Filesystem 의 `{workspace}` 는 그 스레드의 작업 폴더다. 오버레이의 `cwd` 를 쓸 수 없으면(상대 경로 · 제어 문자) 그 (연결, 에이전트, 스레드)만의 빈 스크래치 폴더이고, 모든
    다리가 로컬 앱을 npx 로 띄우는 빈 실행 폴더(`config/apps/run`)는 아니다 - 쓰기 상한의 Filesystem 이 거기 `node_modules` 를 두면 뒤의 모든 npx 실행에서 공식 패키지를
    가린다. 다리 자신은 그대로 그 폴더에서 뜬다."""
    from backend import hostpath

    key = engine_connection()
    custom("reviewer")
    enable("reviewer", ceiling="edits")
    app_connections.add({"app": "filesystem", "agents": ["reviewer"]})

    def target(thread: str, cwd: str):
        answer = client.post(engine_url("overlay"), headers=with_key(key),
                             json={"agentId": "reviewer", "revision": 1, "threadId": thread, "instanceId": "nabla-reviewer", "model": None,
                                   "runtimeMode": "approval-required", "cwd": cwd})
        assert answer.status_code == 200 and set(answer.json()["mcpServers"]) == {"nabla-apps"}, answer.text
        listed = client.get(engine_url("apps/tools"), headers=with_key(key), params={"agentId": "reviewer", "threadId": thread})
        assert listed.status_code == 200, listed.text
        return bridges.calls[-1][1]

    run = (root / "config" / "apps" / "run").resolve()
    scratch = Path(hostpath.scratch_root()).resolve()
    first, odd = target("t-1", "relative/folder"), target("t-2", "C:/work/\x01repo")
    for got in (first, odd):
        folder = Path(got.env["NABLA_APPS_WORKSPACE"]).resolve()
        assert got.launch == ("write", got.env["NABLA_APPS_WORKSPACE"]) and got.env["NABLA_APPS_ACCESS"] == "write"
        assert folder.parent == scratch and folder.name.startswith(chat_engine_apps.SCRATCH_PREFIX) and list(folder.iterdir()) == []
        assert folder != run and run not in folder.parents
        assert Path(got.cwd).resolve() == run
    assert first.env["NABLA_APPS_WORKSPACE"] != odd.env["NABLA_APPS_WORKSPACE"]          # 스레드마다 제 폴더다
    again = target("t-1", "relative/folder")
    assert again.launch == first.launch                                                  # 같은 스레드는 같은 폴더 - 풀이 다리를 다시 띄우지 않는다

    def unavailable():
        raise hostpath.ScratchUnavailable(hostpath.SCRATCH_UNAVAILABLE)

    monkeypatch.setattr(hostpath, "scratch_root", unavailable)
    client.post(engine_url("overlay"), headers=with_key(key), json={"agentId": "reviewer", "threadId": "t-3", "instanceId": "nabla-reviewer",
                                                                   "runtimeMode": "approval-required", "cwd": "relative/folder"})
    refused = client.get(engine_url("apps/tools"), headers=with_key(key), params={"agentId": "reviewer", "threadId": "t-3"})
    assert refused.status_code == 503 and refused.json()["error"]["message"] == chat_engine_apps.NO_FOLDER   # 폴더가 없으면 실행 폴더로 떨어지지 않는다
    assert len(bridges.calls) == 3


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in (*value.keys(), *value.values()):
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def carries(response, value: str) -> bool:
    """답이 그 글을 싣는가 - 몸의 JSON 은 역빗금을 이스케이프하므로(`C:\\\\…`) 글자 그대로는 Windows 경로를 찾지 못한다(census). 풀어 읽은 값과 이스케이프한 꼴을 다 본다."""
    return any(value in item for item in _strings(response.json())) or json.dumps(value)[1:-1] in response.text or value in response.text


def test_carries_finds_a_windows_path_in_a_json_body():
    class Answer:
        def __init__(self, doc):
            self.text, self._doc = json.dumps(doc), doc

        def json(self):
            return self._doc

    path = "C:\\Users\\synthetic\\nabla\\config\\engine.key"
    assert path not in Answer({"args": ["--key-file", path]}).text              # 옛 검사가 놓친 까닭
    assert carries(Answer({"args": ["--key-file", path]}), path) and not carries(Answer({"args": []}), path)


@needs("backend.mcp")
def test_a_second_connection_gets_no_apps_launcher_with_another_connections_key_file(client, root, bridges):
    """R3 P1 - 앱 중계의 띄우개도 Nabla 가 쥔 `chat-engine` 의 열쇠 파일로 부른다. 능력이 켜진 두 번째 연결의 오버레이는 `unsupported_connection` 거절이고 띄우개 ·
    열쇠 파일 경로가 없으며 중계의 장부에도 적히지 않는다. 그 연결의 열쇠로 `chat-engine` 의 중계 길을 부르면 거절이고 다리에 닿지 않는다."""
    key = engine_connection()
    custom("reviewer")
    enable("reviewer", ceiling="edits")
    app_connections.add({"app": "filesystem", "agents": ["reviewer"]})
    tasks.put_connection("other-engine", {"kind": "local", "service": "other", "can": {"chat_engine": True, "delegate": False}, "allow": {}})
    other = connection_keys.issue("other-engine")["key"]
    body = {"agentId": "reviewer", "revision": 1, "threadId": "t-1", "instanceId": "nabla-reviewer", "model": None,
            "runtimeMode": "approval-required", "cwd": "C:/work/repo"}
    # 목록(4.1)도 그 연결에서는 그 편을 같은 까닭으로 쓸 수 없음으로 보인다 - 첫 턴에서야 넘어지지 않는다(census R3). Nabla 자기 연결의 목록은 그대로다
    theirs = {a["agentId"]: a for a in client.get("/api/connections/other-engine/engine/agents", headers=with_key(other)).json()["agents"]}
    ours = {a["agentId"]: a for a in client.get(engine_url("agents"), headers=with_key(key)).json()["agents"]}
    assert theirs["reviewer"]["refusal"]["code"] == "unsupported_connection" and "chat-engine" in theirs["reviewer"]["refusal"]["message"]
    assert ours["reviewer"]["refusal"] is None and theirs["reviewer"]["revision"] != ours["reviewer"]["revision"]
    assert ours["reviewer"]["delegatable"] is True and theirs["reviewer"]["delegatable"] is False
    got = client.post("/api/connections/other-engine/engine/overlay", headers=with_key(other), json=body)
    assert got.status_code == 200, got.text
    assert got.json()["refusal"] == theirs["reviewer"]["refusal"]
    assert got.json()["refusal"]["code"] == "unsupported_connection" and got.json()["mcpServers"] == {} and got.json()["instructions"] == ""
    assert not carries(got, str(chat_engine.key_file()))
    assert chat_engine_apps.session_of("other-engine", "reviewer", "t-1") is None
    stranger = client.get(engine_url("apps/tools"), headers=with_key(other), params={"agentId": "reviewer", "threadId": "t-1"})
    assert stranger.status_code == 403
    assert bridges.calls == []
    own = client.post(engine_url("overlay"), headers=with_key(key), json=body)
    assert own.json()["refusal"] is None and set(own.json()["mcpServers"]) == {"nabla-apps"}            # Nabla 자기 연결은 그대로다


@needs("backend.mcp")
def test_a_read_only_agents_bridge_reads_only(client, bridges):
    key = engine_connection()
    apps_ready(client, key, aid="planner", ceiling="plan")
    assert client.get(engine_url("apps/tools"), headers=with_key(key), params={"agentId": "planner", "threadId": "t-1"}).status_code == 200
    target = bridges.calls[0][1]
    assert target.launch[0] == "read" and target.env["NABLA_APPS_ACCESS"] == "read"


@needs("backend.mcp")
def test_the_relay_refuses_other_agents_threads_without_an_overlay_and_odd_requests(client, root, bridges):
    key = engine_connection()
    apps_ready(client, key)
    custom("other")
    enable("other")

    def tools(agent, thread, headers=None):
        return client.get(engine_url("apps/tools"), headers=headers or with_key(key), params={"agentId": agent, "threadId": thread})

    assert client.get(engine_url("apps/tools"), params={"agentId": "reviewer", "threadId": "t-1"}).status_code == 401
    for headers in (TOKEN, session(client)):
        assert tools("reviewer", "t-1", headers).json()["error"]["code"] == "connection_key_required"
    assert tools("nobody", "t-1").json()["error"]["code"] == "unknown_agent"
    assert tools("claude", "t-1").json()["error"]["code"] == "unknown_agent"                # 기본 에이전트에는 중계가 없다
    not_loaded = tools("reviewer", "t-2")                                                  # 오버레이를 받지 않은 스레드
    assert not_loaded.status_code == 403 and not_loaded.json()["error"]["code"] == "no_app_session"
    assert tools("other", "t-1").json()["error"]["code"] == "no_app_session"               # 다른 에이전트의 이름으로 그 스레드에 닿지 못한다
    tasks.put_connection("other-engine", {"kind": "local", "service": "other", "can": {"chat_engine": True, "delegate": False}, "allow": {}})
    stranger = client.get("/api/connections/other-engine/engine/apps/tools", headers=with_key(connection_keys.issue("other-engine")["key"]),
                          params={"agentId": "reviewer", "threadId": "t-1"})
    assert stranger.status_code == 403 and stranger.json()["error"]["code"] == "no_app_session"   # 그 오버레이를 받아 간 연결만 닿는다
    assert tools("reviewer", "../t-1").status_code == 400
    for body in ({"threadId": "t-1", "agentId": "reviewer", "arguments": [1]}, {"threadId": "t-1", "agentId": "reviewer", "extra": 1}, []):
        refused = client.post(engine_url("apps/tools/filesystem__read_text_file"), headers=with_key(key), json=body)
        assert refused.status_code == 400 and refused.json()["error"]["code"] == "invalid_request", body
    odd = client.post(engine_url("apps/tools/bad%20name"), headers=with_key(key), json={"threadId": "t-1", "agentId": "reviewer"})
    assert odd.status_code == 400
    chat_engine.write_setting("reviewer", enabled=False)                                    # Use in chat 을 끄면 그 에이전트의 중계도 닫힌다
    off = tools("reviewer", "t-1")
    assert off.status_code == 403 and off.json()["error"]["code"] == "disabled"
    assert bridges.calls == []                                                              # 거절된 요청은 다리에 닿지 않았다
    routes = [json.loads(row["detail"])["route"] for row in audit_rows(root, chat_engine.ENGINE_CALL)]
    assert "apps.tools" in routes and "apps.call" in routes and not any(" " in route for route in routes)


# ── 플랫폼 읽기 전용 제어면 확장(Core Memory · Eval · Routine · Tasks · Spend · Runs · Apps) ──
def test_platform_read_routes_serve_evals_routines_tasks_spend_runs_apps_and_core_memory(client, root, memory_on):
    from backend import eval_store, spend_ledger
    from backend.automations import proposals, store as auto_store
    from backend.memory import core as memory_core_mod
    from backend.memory import settings as memory_settings
    from backend.memory.models import Caller
    from backend.memory.store import default_store

    key = engine_connection()
    custom("reviewer")
    enable("reviewer", ceiling="edits")
    app_connections.add({"app": "filesystem", "agents": ["reviewer"]})

    # 1) Core memory is on by default (empty until blocks are created), and can still be turned off
    default_core = client.get(engine_url("memory-core"), headers=with_key(key), params={"threadId": "t-1", "agentId": "reviewer"})
    assert default_core.status_code == 200 and default_core.json() == {"enabled": True, "blocks": []}, default_core.text
    memory_settings.save({"core": False})
    off_core = client.get(engine_url("memory-core"), headers=with_key(key), params={"threadId": "t-1", "agentId": "reviewer"})
    assert off_core.status_code == 200 and off_core.json() == {"enabled": False, "blocks": []}, off_core.text

    # Core memory enabled -> caller's core blocks returned with secrets redacted
    fake_anthropic_key = "sk-ant-" + "api03-1234567890abcdefghij1234567890"
    fake_openai_key = "sk-proj-" + "secret1234567890abcdefghij12345"
    memory_settings.save({"core": True})
    core_caller = chat_engine.memory_caller(tasks.get_connection(CONN), {"threadId": "t-1", "agentId": "reviewer"})
    memory_core_mod.create(
        default_store(),
        Caller(kind="human", owner_id=core_caller.owner_id),
        {
            "agent_id": "reviewer",
            "label": "persona",
            "scope": "personal",
            "body": f"Use concise bullets and never print {fake_anthropic_key}",
            "mutability": "agent_owned",
        },
    )
    on_core = client.get(engine_url("memory-core"), headers=with_key(key), params={"threadId": "t-1", "agentId": "reviewer"})
    assert on_core.status_code == 200, on_core.text
    core_doc = on_core.json()
    assert core_doc["enabled"] is True and len(core_doc["blocks"]) == 1
    assert core_doc["blocks"][0]["label"] == "persona"
    assert fake_anthropic_key[:13] not in core_doc["blocks"][0]["body"]

    # 2) Studio evals: finished returned, draft skipped & 404 on direct read
    eval_store.save(
        {
            "schema_version": 1,
            "version": 0,
            "applies_to": "node_output",
            "id": "code_quality",
            "display_name": f"Code Quality {fake_openai_key}",
            "kind": "rubric",
            "description": ("x" * 490) + f" {fake_openai_key}",
            "tags": ["review", f"tok-{fake_openai_key}"],
            "criteria": [{"id": "clarity", "description": "Clear diff", "scale": {"min": 1, "max": 5}}],
        },
        create=True,
    )
    eval_store.save(
        {
            "schema_version": 1,
            "version": 0,
            "applies_to": "node_output",
            "id": "json_assertions",
            "display_name": "JSON Assertions",
            "kind": "assertion",
            "description": "Validates structured JSON payloads",
            "tags": ["json"],
            "checks": [
                {
                    "op": "json_field_equal",
                    "target": "payload.data",
                    "expected": {
                        "nested": [fake_openai_key, {"token": fake_anthropic_key}],
                        "api_key": "plain-custom-credential",
                        "API Key": "spaced-api-key-secret",
                        "Private Key": "spaced-private-key-secret",
                        "password": "my-db-password-value",
                        "credentials": {"value": "nested-parent-secret", "type": "nested-cred-type", "items": [{"raw": "deep-list-secret"}]},
                        "token_count": 42,
                        "max_tokens": 1024,
                        "author": "alice",
                        "auth_mode": "oauth",
                        "ok": True,
                    },
                },
                {
                    "op": "json_field_equal",
                    "target": "auth.api_key",
                    "expected": "target-secret-value",
                },
                {
                    "op": "json_field_equal",
                    "target": "auth.credentials",
                    "expected": {"value": "target-object-secret", "pin": 987654},
                },
                {
                    "op": "json_field_equal",
                    "target": "credentials.type",
                    "expected": "target-cred-type-secret",
                },
                {
                    "op": "json_field_equal",
                    "target": "usage.token_count",
                    "expected": 128,
                },
            ],
        },
        create=True,
    )
    eval_store.save(
        {
            "schema_version": 1,
            "version": 0,
            "applies_to": "node_output",
            "id": "draft_eval",
            "display_name": "Draft Eval",
            "kind": "rubric",
            "description": "",
            "criteria": [],
        },
        create=True,
    )
    found_evals = client.post(engine_url("evals/search"), headers=with_key(key), json={"query": "", "limit": 10})
    assert found_evals.status_code == 200, found_evals.text
    eval_ids = [row["id"] for row in found_evals.json()["evals"]]
    assert "code_quality" in eval_ids and "json_assertions" in eval_ids and "draft_eval" not in eval_ids
    assert fake_openai_key[:14] not in found_evals.text and "sk-proj-" not in found_evals.text
    read_eval = client.get(engine_url("evals/code_quality"), headers=with_key(key))
    assert read_eval.status_code == 200 and read_eval.json()["kind"] == "rubric"
    assert len(read_eval.json()["criteria"]) == 1 and fake_openai_key[:14] not in read_eval.text
    read_json_eval = client.get(engine_url("evals/json_assertions"), headers=with_key(key))
    assert read_json_eval.status_code == 200, read_json_eval.text
    assert fake_openai_key[:14] not in read_json_eval.text and fake_anthropic_key[:13] not in read_json_eval.text
    assert "plain-custom-credential" not in read_json_eval.text
    assert "spaced-api-key-secret" not in read_json_eval.text
    assert "spaced-private-key-secret" not in read_json_eval.text
    assert "my-db-password-value" not in read_json_eval.text
    assert "nested-parent-secret" not in read_json_eval.text
    assert "nested-cred-type" not in read_json_eval.text
    assert "deep-list-secret" not in read_json_eval.text
    assert "target-secret-value" not in read_json_eval.text
    assert "target-object-secret" not in read_json_eval.text
    assert "target-cred-type-secret" not in read_json_eval.text
    assert "987654" not in read_json_eval.text
    checks_doc = read_json_eval.json()["checks"]
    assert checks_doc[0]["expected"]["ok"] is True
    assert checks_doc[0]["expected"]["token_count"] == 42
    assert checks_doc[0]["expected"]["max_tokens"] == 1024
    assert checks_doc[0]["expected"]["author"] == "alice"
    assert checks_doc[0]["expected"]["auth_mode"] == "oauth"
    assert checks_doc[4]["expected"] == 128
    # 시험 문제(D806)는 `nabla_build_test` 가 받는 꼴로 온다 - 고쳐서 그대로 다시 보낼 수 있다. 제 채점이 없는 문제는 평가의 조건으로 본다
    eval_store.save(
        {
            "schema_version": 1,
            "version": 0,
            "applies_to": "node_output",
            "id": "ledger_sums",
            "display_name": "Ledger sums",
            "kind": "tasks",
            "description": "Adds amounts",
            "criteria": [{"id": "owner", "description": "Every step has an owner"}],
            "tasks": [
                {"id": "near", "task": f"What is 17 + 25? {fake_openai_key}", "source": f"By hand {fake_openai_key}", "check": {"kind": "number", "equals": 42, "within": 0.5}},
                {"id": "city", "task": "The capital of France", "check": {"kind": "text", "equals": ["Paris", "City of Paris"]}},
                {"id": "primes", "task": "Three primes", "check": {"kind": "tool", "tool": "prime-check", "answer_as": "numbers", "given": {"least": 3}, "expect": True}},
                {"id": "plan", "task": "Plan the release"},
            ],
        },
        create=True,
    )
    read_tasks = client.get(engine_url("evals/ledger_sums"), headers=with_key(key))
    assert read_tasks.status_code == 200 and fake_openai_key[:14] not in read_tasks.text
    first, *others = read_tasks.json()["tasks"]
    assert first["task"].startswith("What is 17 + 25? ") and first["source"].startswith("By hand ") and first["number"] == {"equals": 42, "within": 0.5}
    assert others == [
        {"id": "city", "task": "The capital of France", "answer": ["Paris", "City of Paris"]},
        {"id": "primes", "task": "Three primes", "tool": {"id": "prime-check", "answerAs": "numbers", "given": {"least": 3}, "expect": True}},
        {"id": "plan", "task": "Plan the release", "points": ["Every step has an owner"]},
    ]
    assert (read_tasks.json()["version"], read_tasks.json()["tests"]) == (1, [])
    assert client.get(engine_url("evals/draft_eval"), headers=with_key(key)).status_code == 404
    assert client.get(engine_url("evals/missing_eval"), headers=with_key(key)).status_code == 404

    # 3) Routines & Team Routine proposals
    atomic_io.write_json(
        auto_store.path("definition", "nightly_research"),
        {
            "kind": "routine",
            "id": "nightly_research",
            "name": "Nightly Research",
            "description": "Scans open issues",
            "runner": "team",
            "mode": "research",
            "enabled": True,
            "owner": {"team_id": "release_review"},
            "trigger": {"kind": "schedule", "cron": "0 2 * * *"},
        },
    )
    atomic_io.write_json(
        auto_store.path("definition", "paused_maintain"),
        {
            "kind": "routine",
            "id": "paused_maintain",
            "name": "Paused Maintain",
            "description": "Checks regressions",
            "runner": "team",
            "mode": "maintain",
            "enabled": False,
            "owner": {"team_id": "release_review"},
            "trigger": {"kind": "schedule", "cron": "0 3 * * *"},
        },
    )
    proposals.record_proposals(
        "nightly_research",
        [{"title": "Cache schema loads", "summary": "Avoid repeated JSON parsing.", "scope": "small"}],
        run_id="run-1",
    )
    routines_all = client.get(engine_url("routines"), headers=with_key(key))
    assert routines_all.status_code == 200 and len(routines_all.json()["routines"]) == 2
    routines_filtered = client.get(engine_url("routines"), headers=with_key(key), params={"mode": "research", "enabled": "true"})
    assert routines_filtered.status_code == 200
    assert [r["id"] for r in routines_filtered.json()["routines"]] == ["nightly_research"]
    assert routines_filtered.json()["routines"][0]["pendingProposals"] == 1
    assert client.get(engine_url("routines"), headers=with_key(key), params={"mode": "bogus"}).status_code == 400
    props = client.get(engine_url("routines/proposals"), headers=with_key(key), params={"routineId": "nightly_research", "status": "pending"})
    assert props.status_code == 200 and len(props.json()["proposals"]) == 1
    assert props.json()["proposals"][0]["title"] == "Cache schema loads"
    assert client.get(engine_url("routines/proposals"), headers=with_key(key), params={"status": "bogus"}).status_code == 400

    # 4) Unified Tasks board (read-only) + caller-scoped team runs list
    storage.save_structure({
        "meta": {"id": "release_review", "name": "Release Review", "version": 1, "status": "draft", "description": "Reviews a change"},
        "graph": {
            "nodes": [{"id": "review", "agent_ref": "reviewer", "role": {"title": "Reviewer"}, "role_prompt": "Review the change."}],
            "edges": [],
            "final_output": "review",
        },
        "policy": {},
    })
    tasks.put_connection(CONN, {**tasks.get_connection(CONN), "allow": {"teams": ["release_review"], "max_permission": "edits"}})
    req_a = client.post(
        engine_url("teams/release_review/run-requests"),
        headers=with_key(key),
        json={"threadId": "t-1", "agentId": "reviewer", "query": "Check release branch", "workspace": None, "permission": "plan", "threadTitle": "Release"},
    )
    assert req_a.status_code == 200, req_a.text
    req_b = client.post(
        engine_url("teams/release_review/run-requests"),
        headers=with_key(key),
        json={"threadId": "t-2", "agentId": "basic:claudeAgent", "query": "Other agent check", "workspace": None, "permission": "plan", "threadTitle": "Other"},
    )
    assert req_b.status_code == 200, req_b.text
    tasks_res = client.get(engine_url("tasks"), headers=with_key(key), params={"threadId": "t-1", "agentId": "reviewer", "limit": 10})
    assert tasks_res.status_code == 200, tasks_res.text
    assert tasks_res.json()["counts"]["total"] >= 1 and len(tasks_res.json()["items"]) >= 1
    assert client.get(engine_url("tasks"), headers=with_key(key), params={"threadId": "t-1"}).status_code == 400

    runs_reviewer = client.get(engine_url("runs"), headers=with_key(key), params={"threadId": "t-1", "agentId": "reviewer"})
    assert runs_reviewer.status_code == 200, runs_reviewer.text
    assert [r["requestId"] for r in runs_reviewer.json()["requests"]] == [req_a.json()["requestId"]]
    runs_basic = client.get(engine_url("runs"), headers=with_key(key), params={"threadId": "t-2", "agentId": "basic:claudeAgent"})
    assert runs_basic.status_code == 200
    assert [r["requestId"] for r in runs_basic.json()["requests"]] == [req_b.json()["requestId"]]

    # 5) Spend status
    spend_res = client.get(engine_url("spend"), headers=with_key(key))
    assert spend_res.status_code == 200, spend_res.text
    spend_doc = spend_res.json()
    assert set(spend_doc) == {"day", "dayBoundary", "dailyCapUsd", "spentUsd", "reservedUsd", "remainingUsd",
                              "pendingApprovalsCount", "approvedOpenCount", "active"}
    assert spend_doc["dailyCapUsd"] == float(spend_ledger.load_policy()["daily_cap_usd"])

    # 6) Apps catalog + specialized agent connection status (never touches keyring)
    apps_res = client.get(engine_url("apps"), headers=with_key(key), params={"agentId": "reviewer", "query": "filesystem"})
    assert apps_res.status_code == 200, apps_res.text
    fs_rows = [row for row in apps_res.json()["apps"] if row["id"] == "filesystem"]
    assert len(fs_rows) == 1 and fs_rows[0]["connected"] is True and fs_rows[0]["enabled"] is True

    # 7) Missing key rejected (401) and every new route recorded in engine audit log
    for method, tail in (
        ("GET", "memory-core"), ("POST", "evals/search"), ("GET", "evals/code_quality"),
        ("GET", "routines"), ("GET", "routines/proposals"), ("GET", "tasks"),
        ("GET", "spend"), ("GET", "runs"), ("GET", "apps"),
    ):
        unauth = client.request(method, engine_url(tail))
        assert unauth.status_code == 401, (method, tail, unauth.status_code)

    logged_routes = {json.loads(row["detail"])["route"] for row in audit_rows(root, chat_engine.ENGINE_CALL)}
    assert {
        "memory.core", "evals.search", "evals.read", "routines.list", "routines.proposals",
        "tasks.list", "spend.status", "runs.list", "apps.list",
    } <= logged_routes


def test_routines_read_the_state_keys_the_scheduler_writes(client, root):
    """`state.json` 의 키는 스케줄러 · 저작이 쓰는 그대로다(`next_run` · `completion` · `last_result` · `active` · `blocked`) - 지어낸 `*_at` 키를 읽지 않는다."""
    from backend.automations import store as auto_store

    key = engine_connection()
    base = {"kind": "routine", "runner": "team", "mode": "research", "enabled": True, "owner": {"team_id": "release_review"},
            "trigger": {"kind": "schedule", "cron": "0 2 * * *"}}
    states = {
        "finished": {"next_run": "2026-11-27T02:00:00+00:00", "last_result": "completed",
                     "completion": {"at": "2026-11-26T02:00:05+00:00", "result": "completed", "run_id": "run-1"}},
        "running": {"active": "run-2", "last_result": "completed", "completion": {"at": "2026-11-25T02:00:00+00:00", "result": "completed"}},
        "refused": {"blocked": "team_missing", "completion": {"at": "2026-11-26T03:00:00+00:00", "result": "skipped", "reason": "team_missing"}},
        "fresh": {"next_run": "2026-11-27T02:00:00+00:00", "completion": None},
    }
    for ident, st in states.items():
        atomic_io.write_json(auto_store.path("definition", ident), {**base, "id": ident, "name": ident})
        auto_store.write_state(ident, st)
    answer = client.get(engine_url("routines"), headers=with_key(key))
    assert answer.status_code == 200, answer.text
    rows = {row["id"]: (row["lastStatus"], row["lastRunAt"], row["nextRunAt"]) for row in answer.json()["routines"]}
    assert rows == {
        "finished": ("completed", "2026-11-26T02:00:05+00:00", "2026-11-27T02:00:00+00:00"),
        "running": ("running", "2026-11-25T02:00:00+00:00", None),
        "refused": ("blocked", "2026-11-26T03:00:00+00:00", None),
        "fresh": (None, None, "2026-11-27T02:00:00+00:00"),
    }


def test_tasks_list_answers_only_the_calling_threads_scope(root, monkeypatch, tmp_path):
    """개인 스레드는 personal 만, 조직 스레드는 그 조직의 workspace 만 받는다. 사이드 챗 · 6번째 이상 클론도 직접 조회로 조직 범위를 지키며, 범위를 못 확인하면 `unresolved` 로 닫는다."""
    from backend import engine_threads, projects, task_board

    custom("reviewer")
    enable("reviewer", ceiling="edits")
    seen: list[dict] = []

    def list_view(snap, **query):
        seen.append(query)
        return {"items": [], "facets": {"phases": {}}, "total": 0}

    with monkeypatch.context() as board:
        board.setattr(task_board, "collect", lambda **kwargs: type("Snap", (), {"scopes": task_board.Scopes(enabled=True)})())
        board.setattr(task_board, "list_view", list_view)
        params = {"threadId": "t-1", "agentId": "reviewer"}
        for scope, expected in ((("personal", None), {"scope": "personal", "org": None}),
                                (("workspace", "org_acme"), {"scope": "workspace", "org": "org_acme"})):
            board.setattr(chat_engine, "_thread_board_scope", lambda thread, scopes, scope=scope: scope)
            chat_engine.tasks_list(dict(params))
            assert {k: seen[-1][k] for k in ("scope", "org")} == expected
        board.setattr(chat_engine, "_thread_board_scope", lambda thread, scopes: ("unresolved", None))
        calls = len(seen)
        assert chat_engine.tasks_list(dict(params)) == {"items": [], "counts": {"inProgress": 0, "done": 0, "total": 0}}
        assert len(seen) == calls                                                # 보드를 읽지도 않는다

    # 스레드 직접 조회(engine_threads.peek) → workspacePath → 저장소 신원/정확한 등록 기록 → 범위.
    # 조직이 없는 판(Free · 공개판)은 엔진에 묻지 않는다.
    import os
    from pathlib import Path
    from backend import session_state

    org_dir = tmp_path / "org_clone_6"
    mine_dir = tmp_path / "mine_repo"
    scratch_dir = tmp_path / "scratch"
    broken_dir = tmp_path / "broken_git"
    denied_dir = tmp_path / "denied_dir"
    deleted_org_wt = tmp_path / "deleted_org_wt"
    deleted_nested_under_org = org_dir / "vendor" / "deleted_other_repo"
    deleted_unknown_wt = tmp_path / "deleted_unknown_wt"
    for d in (org_dir, mine_dir, scratch_dir, broken_dir, denied_dir):
        d.mkdir()

    org_key = "github.com/acme/org-repo"
    mine_key = "github.com/me/personal-repo"
    org_pid = projects.project_id(org_key)
    mine_pid = projects.project_id(mine_key)

    peeked: list[str] = []
    thread_ws: dict[str, Any] = {
        "t-org-side": str(org_dir),
        "t-mine": str(mine_dir),
        "t-scratch": str(scratch_dir),
        "t-broken": str(broken_dir),
        "t-denied": str(denied_dir),
        "t-deleted-org": str(deleted_org_wt),
        "t-deleted-nested": str(deleted_nested_under_org),
        "t-deleted-unknown": str(deleted_unknown_wt),
        "t-empty-ws": "",
    }

    def fake_peek(tid, runs=3):
        peeked.append(tid)
        if tid not in thread_ws:
            raise chat_engine.EngineError(404, "not_found", "no such thread")
        return {"thread": {"threadId": tid, "workspacePath": thread_ws[tid]}, "runs": []}

    def fake_key_for_path(path):
        resolved = path.resolve()
        if resolved == org_dir.resolve():
            return org_key
        if resolved == mine_dir.resolve():
            return mine_key
        if resolved == broken_dir.resolve():
            raise projects.ProjectError("git failed")
        return None

    denied_resolved = str(denied_dir.resolve()).lower()
    orig_stat = os.stat

    def guarded_stat(path, *args, **kwargs):
        if str(path).lower() == denied_resolved:
            raise PermissionError("access denied")
        return orig_stat(path, *args, **kwargs)

    class FakePlaces:
        readable = True
        _bindings = [
            (session_state._norm_path(org_dir), "wt_org", org_pid),
            (session_state._norm_path(denied_dir), "wt_denied", org_pid),
            (session_state._norm_path(deleted_org_wt), "wt_del", org_pid),
        ]

    monkeypatch.setattr(engine_threads, "configured", lambda: True)
    monkeypatch.setattr(engine_threads, "peek", fake_peek)
    monkeypatch.setattr(projects, "key_for_path", fake_key_for_path)
    monkeypatch.setattr(os, "stat", guarded_stat)
    monkeypatch.setattr(task_board, "_Places", FakePlaces)

    assert chat_engine._thread_board_scope("t-org-side", task_board.Scopes()) == ("personal", None) and peeked == []
    assert chat_engine._thread_board_scope("t-org-side", task_board.Scopes(enabled=True, readable=True, places={})) == ("personal", None) and peeked == []
    assert chat_engine._thread_board_scope("t-org-side", task_board.Scopes(enabled=True, readable=False, places={})) == ("unresolved", None) and peeked == []
    scopes = task_board.Scopes(enabled=True, places={org_pid: {"org": {"id": "org_acme", "name": "Acme"}, "workspace": {"id": "ws_1", "name": "Main"}}})
    assert chat_engine._thread_board_scope("t-org-side", scopes) == ("workspace", "org_acme")      # 사이드 챗 · 6번째 클론도 바로 찾는다
    assert chat_engine._thread_board_scope("t-mine", scopes) == ("personal", None)                 # 조직 미배정 프로젝트
    assert chat_engine._thread_board_scope("t-scratch", scopes) == ("personal", None)              # 존재하는 비프로젝트 폴더(Scratch)
    assert chat_engine._thread_board_scope("t-deleted-org", scopes) == ("workspace", "org_acme")   # 원장에 정확히 등록된 삭제 worktree
    assert chat_engine._thread_board_scope("t-deleted-nested", scopes) == ("unresolved", None)     # 상위 클론 하위 삭제 폴더는 접두사 추정 금지
    assert chat_engine._thread_board_scope("t-deleted-unknown", scopes) == ("unresolved", None)    # 사라진 미확인 폴더는 닫는다
    assert chat_engine._thread_board_scope("t-denied", scopes) == ("unresolved", None)             # is_dir PermissionError 도 닫는다
    assert chat_engine._thread_board_scope("t-broken", scopes) == ("unresolved", None)             # git 조회 실패는 닫는다
    assert chat_engine._thread_board_scope("t-empty-ws", scopes) == ("unresolved", None)           # workspacePath 비어 있으면 닫는다
    assert chat_engine._thread_board_scope("t-missing", scopes) == ("unresolved", None)            # 엔진 404/통신 실패는 닫는다
    assert chat_engine._thread_board_scope("t-org-side", task_board.Scopes(enabled=True, readable=False)) == ("unresolved", None)

    monkeypatch.setattr(engine_threads, "configured", lambda: False)
    assert chat_engine._thread_board_scope("t-org-side", scopes) == ("unresolved", None)
    monkeypatch.setattr(engine_threads, "configured", lambda: True)

    class UnreadablePlaces(FakePlaces):
        readable = False

    monkeypatch.setattr(task_board, "_Places", UnreadablePlaces)
    assert chat_engine._thread_board_scope("t-scratch", scopes) == ("unresolved", None)


def test_routine_proposals_skip_rows_without_an_id_and_apps_list_custom_apps_without_their_server(monkeypatch):
    from backend import app_catalog, app_directory
    from backend.automations import proposals

    monkeypatch.setattr(proposals, "list_all_proposals", lambda status=None: [
        {"id": "", "title": "empty"}, {"id": "   ", "title": "blank"}, {"id": 7, "title": "number"},
        {"id": "prop_1", "routine_id": "nightly", "title": "Cache schema loads"},
        {"id": "prop_2", "routine_id": "nightly", "title": "Prune stale caches"},
    ])
    assert [row["id"] for row in chat_engine.routine_proposals({"limit": 1})["proposals"]] == ["prop_1"]
    assert [row["id"] for row in chat_engine.routine_proposals({})["proposals"]] == ["prop_1", "prop_2"]

    catalog = [{"id": "filesystem", "name": "Filesystem", "category": "files", "description": "Files"}]
    monkeypatch.setattr(app_catalog, "list_apps", lambda category=None, query=None: [
        row for row in catalog if (category is None or row["category"] == category) and (query is None or query in row["id"])])
    monkeypatch.setattr(app_directory, "list_apps", lambda: [])  # 공식 앱이 늘어도 찾는 말에 걸리지 않게
    record = {"connections": [
        {"app": "filesystem", "source": "catalog", "enabled": True, "state": "connected"},
        {"app": "my-tracker", "source": "custom", "name": "My Tracker", "enabled": False, "state": "sign_in_needed",
         "server": {"transport": "http", "host": "tracker.internal.example", "header_count": 1}},
    ]}
    monkeypatch.setattr(app_connections, "read", lambda agent: record)
    rows = {row["id"]: row for row in chat_engine.apps_list({"agentId": "reviewer"})["apps"]}
    assert rows["filesystem"]["source"] == "catalog" and rows["filesystem"]["connected"] is True
    assert rows["my-tracker"] == {"id": "my-tracker", "name": "My Tracker", "category": "custom", "description": "", "source": "custom",
                                  "available": True, "readOnlySupported": False, "connected": True, "enabled": False,
                                  "state": "sign_in_needed"}
    assert "tracker.internal.example" not in json.dumps(rows)
    assert [r["id"] for r in chat_engine.apps_list({"agentId": "reviewer", "query": "track"})["apps"]] == ["my-tracker"]
    assert [r["id"] for r in chat_engine.apps_list({"agentId": "reviewer", "category": "files"})["apps"]] == ["filesystem"]
    assert chat_engine.apps_list({})["apps"][0]["id"] == "filesystem" and len(chat_engine.apps_list({})["apps"]) == 1


def test_the_words_of_new_agents_are_checked_before_their_card_and_nothing_is_saved(client, root):
    """`POST engine/agents/kit` 의 `check`(계약 4.12) - 저장이 거절할 것을 저장과 같은 말로, 에이전트의 이름을 붙여 한꺼번에 답한다."""
    key = engine_connection()
    asks = lambda agents: client.post(engine_url("agents/kit"), headers=with_key(key), json={"check": True, "agents": agents})
    fine = {"name": "Phone Reviewer", "description": "Tries the shop on a phone", "instructions": "Order with test@example.com on a 390 px screen.", "skills": []}
    assert asks([fine]).json() == {"problems": []}
    before = sorted(path.name for path in (root / "registry" / "roster").glob("*.json"))
    planned = {**fine, "name": "Mailer", "instructions": "Write to someone@nabla-people.com.\nWork in C:\\Users\\someone\\shop.",
               "skills": [{"title": "Send mail", "text": "Read SMTP_API_KEY from the shell."}]}
    problems = asks([fine, planned]).json()["problems"]
    assert [each.split(" — ")[0] for each in problems] == ["Mailer: Instructions line 2 names a folder on this computer", "Mailer: Instructions has an email address",
                                                           "Mailer: Skill Send mail names an API key"]
    # 저장도 같은 글을 같은 말로 거절한다
    with pytest.raises(chat_engine.EngineError) as refused:
        chat_engine.save_new_agent({"name": "Mailer", "instructions": planned["instructions"], "baseAgent": "claude"})
    assert refused.value.status == 400 and all(each.removeprefix("Mailer: ") in str(refused.value) for each in problems[:2])
    assert sorted(path.name for path in (root / "registry" / "roster").glob("*.json")) == before
    for agents in ([], None, ["Mailer"], [fine] * 13):
        assert asks(agents).status_code == 400, agents


@needs("backend.agent_kit")
def test_the_agent_kit_answers_the_engine_with_reasons_and_refuses_values_it_cannot_read(client, root):
    """`POST engine/agents/kit`(계약 4.12) - 일의 단계를 받아 붙일 것과 그 까닭을 준다. 저장된 스킬이 먼저고, 읽기만 하므로 아무것도 바꾸지 않는다."""
    skill("issue_triage", title="Issue triage", description="Sort new issues by urgency and label them")
    key = engine_connection()
    before = sorted(path.name for path in (root / "registry").rglob("*") if path.is_file())
    answer = client.post(engine_url("agents/kit"), headers=with_key(key),
                         json={"work": ["Sort new issues in Linear by urgency", "Write a short summary"], "access": "read"})
    assert answer.status_code == 200, answer.text
    doc = answer.json()
    assert [row["status"] for row in doc["steps"]] == ["ready", "own_tools"]
    picked = {row["id"]: row for row in doc["items"]}
    assert picked["issue_triage"]["mode"] == "attach" and picked["issue_triage"]["selected"] is True
    assert picked["linear"]["requires"] == ["sign_in"] and "names Linear" in picked["linear"]["why"]
    assert [(row["id"], row["reason"]) for row in doc["items"]] == [("issue_triage", "A saved skill"), ("linear", "You mentioned it")]      # 카드에 싣는 짧은 말이다
    assert "linear" in doc["attachable"]["apps"] and "supabase" not in doc["attachable"]["apps"]
    assert sorted(path.name for path in (root / "registry").rglob("*") if path.is_file()) == before

    assert "setup" not in doc                       # 순위를 아직 받지 않은 설치다(D802)
    for body in ({}, {"work": []}, {"work": ["x"], "access": "all"}, {"work": ["x"], "agentId": "nobody"}, {"work": ["x"], "extra": 1}, {"work": ["x" * 301]},
                 {"work": ["x"], "role": "boss"}, {"work": ["x"], "fields": "coding"}, {"work": ["x"], "apartFrom": ""}):
        refused = client.post(engine_url("agents/kit"), headers=with_key(key), json=body)
        assert refused.status_code == 400, (body, refused.text)
    assert client.post(engine_url("agents/kit"), json={"work": ["x"]}).status_code == 401
    assert "agents.kit" in {json.loads(row["detail"])["route"] for row in audit_rows(root, chat_engine.ENGINE_CALL)}


def test_the_card_asks_which_of_its_tools_this_computer_has(client, monkeypatch):
    """`GET /api/engine/expert-tools`(계약 5, D843) - 주인만 묻고, 보기만 한다. 도구의 표가 없는 판에서는 비어 있어 카드에 `Install` 이 없다."""
    asked, here = [], [{"id": "use_blender", "here": False, "get": "`winget install Blender`"}]
    path = "/api/engine/expert-tools"
    monkeypatch.setattr(optional_modules, "present", lambda name: name == "backend.expertise")
    monkeypatch.setattr(optional_modules, "lazy", lambda name: SimpleNamespace(on_this_pc=lambda ids: asked.append(ids) or here))
    got = client.get(path, params={"id": ["use_blender", "paper_review"]}, headers=session(client))
    assert got.status_code == 200 and got.json() == {"tools": here} and asked == [["use_blender", "paper_review"]]
    client.get(path, params={"id": [f"use_{n}" for n in range(100)]}, headers=TOKEN)
    assert len(asked[-1]) == chat_engine.MAX_EXPERT_TOOLS
    assert client.get(path, params={"id": "use_blender"}).status_code == 401
    assert client.get(path, params={"id": "use_blender"}, headers=with_key(engine_connection())).status_code == 403
    monkeypatch.setattr(optional_modules, "present", lambda name: False)
    assert client.get(path, params={"id": "use_blender"}, headers=TOKEN).json() == {"tools": []} and len(asked) == 2


@needs("backend.agent_kit", "backend.executor.swarm_engine")
def test_the_kit_tells_the_agent_which_agents_a_swarm_could_use(client, root):
    """`swarm: true` 면 이 PC 의 에이전트들과 스웜 하나의 한도가 함께 온다(D808) — 안 물으면 오지 않고, 시작하지도 않는다."""
    from backend import swarm

    key = engine_connection()
    body = {"work": ["Translate 40 lemmas into Lean", "Check every proof"], "access": "edits"}
    assert "swarm" not in client.post(engine_url("agents/kit"), headers=with_key(key), json=body).json()
    answer = client.post(engine_url("agents/kit"), headers=with_key(key), json={**body, "swarm": True})
    assert answer.status_code == 200, answer.text
    crew = answer.json()["swarm"]
    assert {"id", "name", "does", "joins", "usage"} <= set(crew["agents"][0]) and crew["leads"] in {row["id"] for row in crew["agents"]}
    assert crew["most"]["specialists"] == swarm.MAX_EXPERTS and "docs" not in crew and "snap" not in crew
    assert not list((root / "runs").glob("*/run.json"))
    assert client.post(engine_url("agents/kit"), headers=with_key(key), json={**body, "swarm": "yes"}).status_code == 400


def test_library_search_puts_the_best_match_first_and_accepts_partial_words(client, root):
    """스킬 찾기 - 이름 그대로, 낱말 모두, 일부 순이다. 예전에는 낱말 하나만 어긋나도 빈 답이었다."""
    skill("weekly_report", title="Weekly report", description="Summarize the week for the team")
    skill("report", title="Report", description="Write a report")
    skill("cad_modeling", title="CAD modeling", description="Turn a brief into a parametric part")
    key = engine_connection()

    def names(query: str) -> list[str]:
        answer = client.post(engine_url("skills/search"), headers=with_key(key), json={"query": query})
        assert answer.status_code == 200, answer.text
        return [row["name"] for row in answer.json()["skills"]]

    assert names("report")[0] == "report" and set(names("report")) == {"report", "weekly_report"}
    assert names("weekly team report")[0] == "weekly_report"
    assert names("weekly report for investors")[0] == "weekly_report"          # investors 는 어디에도 없다
    assert names("payroll taxes") == []


def app_ids(query: str, **more: str) -> list[str]:
    return [row["id"] for row in chat_engine.apps_list({"query": query, **more})["apps"]]


@needs("backend.agent_kit")
def test_apps_are_found_by_their_korean_name_and_by_what_the_person_wants_to_do():
    assert app_ids("노션")[0] == "notion" and app_ids("슬랙")[0] == "slack"
    assert "linear" in app_ids("이슈를 정리한다") and "github" in app_ids("이슈를 정리한다")
    assert app_ids("힉스필드") == ["higgsfield"] and app_ids("힉스필드", category="Data") == []


@needs("backend.agent_kit", "backend.expertise")
def test_apps_are_found_by_the_work_their_trade_does():
    for query in ("영상을 만든다", "비디오 만들기", "동영상 제작", "make a video"):
        assert app_ids(query, category="Media")[:2] == ["higgsfield", "runway"], query
    assert app_ids("노래를 만들어 줘")[0] == "suno" and "black-forest-labs" in app_ids("로고를 그린다") and app_ids("영상 편집")[0] == "descript"
    # 이름을 불렀으면 같은 일을 하는 다른 앱을 앞세우지 않는다
    assert app_ids("런웨이로 영상을 만든다")[0] == "runway"


def test_an_agents_own_servers_follow_the_whole_catalog(monkeypatch):
    own = {"app": "my-tracker", "source": "custom", "name": "My Tracker", "enabled": True, "state": "connected"}
    monkeypatch.setattr(app_connections, "read", lambda agent: {"connections": [own]})
    rows = [row["id"] for row in chat_engine.apps_list({"agentId": "reviewer"})["apps"]]
    assert rows[-1] == "my-tracker" and len(rows) > 20            # 카탈로그가 스물을 넘어도 잘리지 않는다


def test_apps_say_whether_and_where_they_can_be_attached():
    rows = {row["id"]: row for row in chat_engine.apps_list({})["apps"]}
    # 설정을 담을 칸이 없는 앱은 붙지 않는다 - 붙는다고 답하면 카드가 저장에서 실패한다
    assert rows["supabase"]["available"] is False and rows["linear"]["available"] is True
    # 설치된 에이전트에만 붙는 공식 앱은 찾을 때만 나오고, 어디에서 잇는지 말한다
    found = chat_engine.apps_list({"query": "heygen"})["apps"]
    assert [row["id"] for row in found] == ["heygen"] and "heygen" not in rows and rows["higgsfield"]["available"] is True
    assert found[0]["available"] is False and "installed agents" in found[0]["note"] and "Connect Apps" in found[0]["note"]
    assert app_ids("heygen", category="Data") == [] == app_ids("no such service")
    # 부를 때마다 크레딧을 쓰는 앱은 붙이자고 하기 전에 알 수 있다
    assert rows["higgsfield"]["note"] == "Each use spends the person's Higgsfield credits" and "note" not in rows["wolfram"]


CAPABILITY = "/api/engine/capability-suggestions"


def _changes(*changes, **fields):
    return {"type": "agent_changes", "threadId": "thread", "messageId": "card", "action": "preview",
            "proposedAt": "2099-01-01T00:00:00Z", "changes": list(changes), **fields}


def _approve(client, human, plan):
    preview = client.post(CAPABILITY, headers=human, json=plan)
    assert preview.status_code == 200, preview.text
    return {**plan, "action": "accept", "versions": {r["id"]: r["version"] for r in preview.json()["rows"] if "version" in r}}


def test_agent_change_can_remove_an_agent_with_an_unreadable_picture(client, monkeypatch):
    from backend import agent_pictures

    human = session(client)
    custom("artist")
    plan = _changes({"id": "artist", "action": "remove"})

    def unreadable(doc):
        raise RuntimeError("Cannot decode the picture")

    monkeypatch.setattr(agent_pictures, "face", unreadable)
    approved = _approve(client, human, plan)
    result = client.post(CAPABILITY, headers=human, json=approved).json()
    assert result["rows"][0]["status"] == "removed"
    assert "picture" not in result["rows"][0]


def test_agent_change_faces_survive_removal_and_old_receipts(client, root, monkeypatch):
    from _pictures import png
    from backend import agent_changes, agent_pictures, bot_identity

    human = session(client)
    custom("editor")
    custom("artist")
    custom("writer")
    face = {"icon": "bot", "color": "pink", "head": "antenna"}
    photo = {"image": bot_identity.data_url(png(160, 160))}
    agent_pictures.save("writer", face)
    plan = _changes({"id": "editor", "action": "edit", "name": "Copy editor"},
                    {"id": "writer", "action": "remove"}, {"id": "artist", "action": "remove"})
    approved = _approve(client, human, plan)
    agent_pictures.save("artist", photo)
    rows = client.post(CAPABILITY, headers=human, json=plan).json()["rows"]
    assert [row["picture"] for row in rows] == [agent_pictures.face(roster.get_agent("editor")), face, photo]
    # 화면이 올리는 것보다 큰 사진은 영수증에 싣지 않는다
    with monkeypatch.context() as patch:
        patch.setattr(agent_changes, "_PHOTO_CHARS", len(photo["image"]) - 1)
        assert "picture" not in client.post(CAPABILITY, headers=human, json=plan).json()["rows"][2]
    applied = client.post(CAPABILITY, headers=human, json=approved).json()["rows"]
    assert [row["status"] for row in applied] == ["saved", "removed", "removed"]
    assert agent_pictures.read("artist") is None and agent_pictures.read("writer") is None
    replay = client.post(CAPABILITY, headers=human, json=plan).json()
    assert replay["status"] == "reviewed"
    assert [r["picture"] for r in replay["rows"]] == [r["picture"] for r in applied] == [r["picture"] for r in rows]

    path = next((root / "config/capability-decisions").glob("*.json"))
    old = json.loads(atomic_io.read_text(path))
    for row in old["result"]["rows"]:
        row.pop("picture")
    atomic_io.write_json(path, old)
    assert client.post(CAPABILITY, headers=human, json=plan).json()["rows"] == old["result"]["rows"]


def test_agent_change_card_is_versioned_per_row_and_replay_safe(client, root, monkeypatch):
    from backend import chat_engines
    from _chat_engine_world import saved_team

    human = session(client)
    skill("review")
    for aid in ("editor", "writer", "critic", "old"):
        custom(aid)
        enable(aid)
    saved_team("writers", "News desk", lead="old")
    atomic_io.write_json(storage.registry_dir() / "automations" / "morning.json", {
        "id": "morning", "name": "Morning report", "kind": "routine", "owner": {"team_id": "writers"}})
    settings = chat_engine.read_settings()
    refresh = []
    monkeypatch.setattr(chat_engines, "tell_engine", lambda: refresh.append(True))
    model = "claude-sonnet-5-5"
    saved_team("editors", "Publishing", lead="editor")
    team = storage.structures_dir() / "editors.json"
    routine = storage.registry_dir() / "automations" / "evening.json"
    atomic_io.write_json(routine, {"id": "evening", "name": "Evening report", "kind": "routine", "runner": "agent",
                                   "owner": {"agent_id": "editor"}})
    originals = team.read_bytes(), routine.read_bytes()
    instance = chat_engine.owner_view("editor")["instanceId"]
    plan = _changes({"id": "editor", "action": "edit", "name": "Copy editor", "model": model, "effort": "high", "skills": ["review"],
                     "description": "Checks spelling", "instructions": "Check every word."},
                    {"id": "writer", "action": "edit", "name": "Reporter", "model": model},
                    {"id": "critic", "action": "edit", "name": "Reader"},
                    {"id": "old", "action": "remove"}, {"id": "gone", "action": "remove"})
    preview = client.post(CAPABILITY, headers=human, json=plan).json()["rows"]
    assert preview[0]["diff"]["name"] == ["Editor", "Copy editor"], preview
    assert set(preview[3]["affected"]) == {"Team · News desk", "Routine · Morning report"}
    assert roster.get_agent("old") and not refresh
    approved = _approve(client, human, plan)
    roster.save_agent({**roster.get_agent("critic"), "name": "Updated elsewhere"})
    result = client.post(CAPABILITY, headers=human, json=approved).json()
    assert [r["status"] for r in result["rows"]] == ["saved", "saved", "stale", "removed", "failed"], result
    assert result["rows"][2]["diff"]["name"] == ["Updated elsewhere", "Reader"]
    assert roster.get_agent("critic")["name"] == "Updated elsewhere" and roster.get_agent("old") is None
    assert refresh == [True]
    for aid in ("editor", "writer"):
        assert roster.get_agent(aid)["engine"]["submodel"] == model
        assert chat_engine.read_settings()[aid] == settings[aid]
    current = chat_engine.owner_view("editor")
    assert (current["instanceId"], current["name"], current["effort"]) == (instance, "Copy editor", "high")
    assert (team.read_bytes(), routine.read_bytes()) == originals
    assert roster.get_agent("editor")["harness"]["skills"] == ["review.md"]
    assert (storage.registry_dir() / "souls/editor.md").read_text().strip() == "Check every word."
    custom("old")
    assert client.post(CAPABILITY, headers=human, json=approved).json()["rows"][3]["status"] == "removed"
    assert roster.get_agent("old")
    assert "Check every word" not in next((root / "config/capability-decisions").glob("*.json")).read_text()


def test_change_card_rechecks_instructions_and_new_dependents_and_refuses_protected_agents(client):
    from _chat_engine_world import saved_team

    human = session(client)
    for aid in ("editor", "old", "house", "form"):
        custom(aid)
    atomic_io.write_json(roster.agent_path("house"), {**roster.get_agent("house"), "source": "builtin"})
    atomic_io.write_json(roster.agent_path("form"), {**roster.get_agent("form"),
                         "provenance": {"source": "form", "origin": "studio claude"}})
    plan = _changes({"id": "editor", "action": "edit", "instructions": "Revised."},
                    {"id": "old", "action": "remove"}, {"id": "house", "action": "edit", "name": "New"},
                    {"id": "form", "action": "remove"})
    accepted = _approve(client, human, plan)
    assert set(accepted["versions"]) == {"editor", "old"}
    prompt = storage.registry_dir() / "souls/editor.md"
    atomic_io.write_text(prompt, "Updated in Agent Hub.\n")
    saved_team("newdesk", "New desk", lead="old")
    atomic_io.write_json(storage.registry_dir() / "automations" / "daily.json", {
        "id": "daily", "name": "Daily review", "kind": "routine", "runner": "agent", "owner": {"agent_id": "old"}})
    rows = client.post(CAPABILITY, headers=human, json=accepted).json()["rows"]
    assert [row["status"] for row in rows] == ["stale", "stale", "failed", "failed"]
    assert rows[0]["diff"]["instructions"] == ["Updated in Agent Hub.", "Revised."]
    assert set(rows[1]["affected"]) == {"Team · New desk", "Routine · Daily review"}
    assert "Built-in" in rows[2]["reason"] and "Studio" in rows[3]["reason"]
    assert prompt.read_text().strip() == "Updated in Agent Hub."
    assert roster.get_agent("house")["name"] == "House" and roster.get_agent("form") and roster.get_agent("old")
    duplicate = client.post("/api/engine/agents", headers=human, json={
        "id": "editor", "name": "Editor", "instructions": "New", "baseAgent": "claude"})
    assert duplicate.status_code == 409 and "Agent Hub" in duplicate.text and "nabla_change_agents" not in duplicate.text


@pytest.mark.parametrize("other", ["agent", "team", "generated", "running", "starting", "unreadable", "shared",
                                   "studio", "named", "idle", "finished", "alone"])
@pytest.mark.parametrize("clear", [False, True])
def test_change_card_only_removes_unused_owned_instructions(client, root, other, clear):
    human = session(client)
    custom("reviewer")
    if clear:
        path = "/api/registry/roster/reviewer/system-prompt"
        version = client.get(path, headers=human).json()["version"]
        assert client.put(path, headers=human, json={"text": "", "base_version": version}).status_code == 200
    team = {"meta": {"id": "desk"}, "graph": {"nodes": [{"id": "a", "soul": "Reviewer.md"}]}}
    if other == "agent":
        atomic_io.write_text(storage.registry_dir() / "roster/broken.json", "{")
    elif other in ("team", "generated"):
        folder = storage.structures_dir()
        atomic_io.write_text((folder / "generated" if other == "generated" else folder) / "broken.json", "{")
    elif other == "shared":
        custom("writer", soul=None, harness={"soul": "reviewer.md"})
    elif other == "studio":
        custom("studio", soul=None, notes="soul Reviewer.md")
    elif other == "named":
        atomic_io.write_json(storage.structures_dir() / "desk.json", team)
    elif other in ("running", "starting", "unreadable", "idle", "finished"):
        folder = storage.runs_dir() / "2026-12-29/run_example"
        if other == "idle":
            team["graph"]["nodes"][0]["soul"] = "another.md"
        if other != "unreadable":
            atomic_io.write_json(folder / "launch.json", {"structure": team})
        if other != "starting":
            atomic_io.write_json(folder / "live.json", {})
        if other == "finished":
            atomic_io.write_json(folder / "run.json", {})
    plan = _changes({"id": "reviewer", "action": "remove"})
    preview = client.post(CAPABILITY, headers=human, json=plan).json()["rows"][0]
    result = client.post(CAPABILITY, headers=human, json=_approve(client, human, plan)).json()
    assert result["rows"][0]["status"] == "removed"
    removes = other in ("alone", "idle", "finished")
    assert soul_file().exists() is not removes
    assert preview["removesInstructions"] is removes
    if other == "running":
        from backend.executor import prompt_composer

        context = prompt_composer.compose_role_context({"soul": "reviewer.md"}, registry_dir=storage.registry_dir())
        assert "You review diffs carefully." in context


@pytest.mark.parametrize("clear", [False, True])
def test_removing_an_agent_never_takes_an_unrelated_file_with_the_same_name(client, clear):
    human = session(client)
    path = "/api/registry/roster/reviewer"
    custom("reviewer", soul="Original" if clear else None)
    if clear:
        plan = _changes({"id": "reviewer", "action": "edit", "instructions": ""})
        assert client.post(CAPABILITY, headers=human, json=_approve(client, human, plan)).json()["status"] == "applied"
    atomic_io.write_text(soul_file(), "Someone else's instructions")
    assert client.get(path + "/system-prompt?for_removal=true", headers=human).json() == {"removesInstructions": False}
    assert client.delete(path, headers=human).status_code == 200
    assert soul_file().read_text() == "Someone else's instructions"


def test_hub_preserves_instructions_if_another_definition_exceeds_the_json_depth_limit(client):
    human = session(client)
    custom("reviewer")
    atomic_io.write_text(storage.registry_dir() / "roster/broken.json", "[" * 5000 + "]" * 5000)
    path = "/api/registry/roster/reviewer/system-prompt?for_removal=true"
    assert client.get(path, headers=human).json() == {"removesInstructions": False}


def test_hub_removal_keeps_instructions_when_the_warning_was_not_shown(client):
    human = session(client)
    path = "/api/registry/roster/reviewer"
    custom("reviewer")
    custom("writer", soul=None, harness={"soul": "reviewer.md"})
    assert client.get(path + "/system-prompt?for_removal=true", headers=human).json() == {"removesInstructions": False}
    roster.delete_agent("writer")
    assert client.delete(path + "?keep_instructions=true", headers=human).status_code == 200
    assert soul_file().exists()


@pytest.mark.parametrize("via", ["hub", "card"])
def test_change_card_recreate_after_clearing_own_prompt(client, via):
    human = session(client)
    created_again(client)
    path = "/api/registry/roster/reviewer"
    if via == "hub":
        prompt = path + "/system-prompt"
        version = client.get(prompt, headers=human).json()["version"]
        assert client.put(prompt, headers=human, json={"text": "", "base_version": version}).status_code == 200
    else:
        plan = _changes({"id": "reviewer", "action": "edit", "instructions": ""})
        assert client.post(CAPABILITY, headers=human, json=_approve(client, human, plan)).json()["status"] == "applied"
    roster.save_agent({**roster.get_agent("reviewer"), "name": "Renamed"})
    assert client.get(path + "/system-prompt?for_removal=true", headers=human).json() == {"removesInstructions": True}
    assert client.delete(path, headers=human).status_code == 200
    made = client.post("/api/engine/agents", headers=human, json={**CREATE, "instructions": "A new job."})
    assert made.status_code == 201, made.text
    assert soul_file().read_text().strip() == "A new job."


@pytest.mark.parametrize("action", ["accept", "dismiss"])
def test_change_card_bad_text_fails_one_row_without_echoing_it(client, root, action):
    human = session(client)
    for aid in ("writer", "reader", "editor", "blank"):
        custom(aid)
    path, key = "/home/private-folder", "sk-" + "a1B2" * 5
    plan = _changes({"id": "writer", "action": "edit", "instructions": path},
                    {"id": "reader", "action": "edit", "description": key},
                    {"id": "blank", "action": "edit", "name": "\u200b\u3164"},
                    {"id": "editor", "action": "edit", "name": "Publisher"})
    preview = client.post(CAPABILITY, headers=human, json=plan)
    assert preview.status_code == 200 and path not in preview.text and key not in preview.text
    rows = preview.json()["rows"]
    assert [r["status"] for r in rows] == ["failed", "failed", "failed", "ready"]
    assert "folder" in rows[0]["reason"] and "secret" in rows[1]["reason"] and "name" in rows[2]["reason"]
    body = _approve(client, human, plan) if action == "accept" else {**plan, "action": "dismiss"}
    result = client.post(CAPABILITY, headers=human, json=body)
    assert result.json()["status"] == ("applied" if action == "accept" else "dismissed")
    assert path not in result.text and key not in result.text
    assert roster.get_agent("editor")["name"] == ("Publisher" if action == "accept" else "Editor")
    assert roster.get_agent("reader")["description"] == "A test agent"
    receipt = next((root / "config/capability-decisions").glob("*.json")).read_text(encoding="utf-8")
    assert path not in receipt and key not in receipt


def test_change_card_shows_web_addresses_but_not_unsafe_existing_text(client):
    human = session(client)
    before, after = "Read https://example.org/old", "Use https://example.org/new"
    custom("reviewer", soul=before)
    custom("writer", soul="Read /home/private-folder")
    plan = _changes(*[{"id": aid, "action": "edit", "instructions": after} for aid in ("reviewer", "writer")])
    preview = client.post(CAPABILITY, headers=human, json=plan)
    assert "private-folder" not in preview.text
    ready, refused = preview.json()["rows"]
    assert ready["diff"]["instructions"] == [before, after] and refused["status"] == "failed"
    assert client.post(CAPABILITY, headers=human, json=_approve(client, human, plan)).json()["status"] == "applied"
    assert soul_file().read_text().strip() == after


@pytest.mark.parametrize("partial", [True, False])
def test_change_card_retries_busy_saves_only_when_nothing_changed(client, root, monkeypatch, partial):
    human = session(client)
    for aid in ("editor", "writer"):
        custom(aid)
    plan = _changes(*[{"id": aid, "action": "edit", "name": aid + " 2"} for aid in ("editor", "writer")])
    approved = _approve(client, human, plan)
    save = roster.save_agent

    def busy(doc, **kwargs):
        if partial and doc["id"] == "writer":
            return save(doc, **kwargs)
        raise TimeoutError

    with monkeypatch.context() as patch:
        patch.setattr(roster, "save_agent", busy)
        first = client.post(CAPABILITY, headers=human, json=approved).json()
    assert first["rows"][0]["status"] == "failed"
    assert bool(list((root / "config/capability-decisions").glob("*.json"))) is partial
    retry = client.post(CAPABILITY, headers=human, json=approved).json()
    if partial:
        assert retry == first and roster.get_agent("editor")["name"] == "Editor"
    else:
        assert [r["status"] for r in retry["rows"]] == ["saved", "saved"]


def test_change_card_keeps_its_result_when_the_receipt_is_lost(client, root, monkeypatch):
    human = session(client)
    for aid in ("editor", "old", "older"):
        custom(aid)
    plan = _changes({"id": "editor", "action": "edit", "name": "Publisher"}, {"id": "old", "action": "remove"},
                    {"id": "older", "action": "remove"})
    approved = _approve(client, human, plan)
    write, remove = atomic_io.write_json, roster.delete_agent
    press = lambda body: client.post(CAPABILITY, headers=human, json=body)
    statuses = lambda answer: [r["status"] for r in answer.json()["rows"]]

    def full(path, doc, **kwargs):
        if path.parent.name == "capability-decisions" and (full.always or "result" in doc):
            raise OSError("disk full")
        return write(path, doc, **kwargs)

    # 시작을 적을 수 없으면 아무것도 바꾸지 않는다
    with monkeypatch.context() as patch:
        full.always = True
        patch.setattr(atomic_io, "write_json", full)
        assert press(approved).status_code == 409
    assert roster.get_agent("editor")["name"] == "Editor" and roster.get_agent("old") and roster.get_agent("older")

    # 중간에 끊기면 끝낸 줄은 끝난 것으로, 남은 줄은 다시 고를 수 있게 보인다
    def cut(aid, **kwargs):
        if aid == "older":
            raise RuntimeError("the program stopped here")
        return remove(aid, **kwargs)

    with monkeypatch.context() as patch, pytest.raises(RuntimeError):
        patch.setattr(roster, "delete_agent", cut)
        press(approved)
    again = press(plan)
    assert again.json()["status"] == "preview" and statuses(again) == ["saved", "removed", "ready"], again.text

    # 다 바꾼 뒤 영수증만 못 써도 결과를 알리고, 같은 카드를 다시 눌러도 실패로 적지 않는다
    rest = {**approved, "versions": {"older": again.json()["rows"][2]["version"]}}
    with monkeypatch.context() as patch:
        full.always = False
        patch.setattr(atomic_io, "write_json", full)
        assert statuses(press(rest)) == ["saved", "removed", "removed"]
    assert press(plan).json()["status"] == "reviewed"
    for body in (approved, rest, plan):
        assert statuses(press(body)) == ["saved", "removed", "removed"]
    assert "result" in next((root / "config/capability-decisions").glob("*.json")).read_text(encoding="utf-8")


def test_change_card_saves_only_the_text_a_person_can_see(client):
    human = session(client)
    custom("editor")
    unseen = chr(0x200B) + chr(0x202E) + chr(0xE0041)
    plan = _changes({"id": "editor", "action": "edit", "name": f"Copy{unseen} editor", "instructions": f"Check{unseen} every word."})
    diff = client.post(CAPABILITY, headers=human, json=plan).json()["rows"][0]["diff"]
    assert diff["name"][1] == "Copy editor" and diff["instructions"][1] == "Check every word."
    assert client.post(CAPABILITY, headers=human, json=_approve(client, human, plan)).json()["status"] == "applied"
    assert roster.get_agent("editor")["name"] == "Copy editor"
    assert (storage.registry_dir() / "souls/editor.md").read_text(encoding="utf-8").strip() == "Check every word."


def test_change_card_cannot_expand_access_or_outlive_dismissal(client):
    human = session(client)
    custom("editor")
    edit = {"id": "editor", "action": "edit", "name": "New name"}
    for key in ("permissionCeiling", "runtimeModeCeiling", "delegatable", "apps", "tools", "mcp", "baseAgent"):
        assert client.post(CAPABILITY, headers=human, json=_changes({**edit, key: "full"})).status_code == 400
    for rows in ([edit] * 2, [{"id": f"test{i}", "action": "remove"} for i in range(21)]):
        assert client.post(CAPABILITY, headers=human, json=_changes(*rows)).status_code == 400
    plan = _changes(edit)
    old = client.post(CAPABILITY, headers=human, json={**plan, "proposedAt": "2000-01-01T00:00:00Z"})
    assert old.json()["rows"][0]["status"] == "stale"
    accept = _approve(client, human, plan)
    assert client.post(CAPABILITY, headers=human, json={**plan, "action": "dismiss"}).json()["status"] == "dismissed"
    assert client.post(CAPABILITY, headers=human, json=accept).json()["status"] == "dismissed"
    assert roster.get_agent("editor")["name"] == "Editor"


def test_change_card_requires_a_live_session_even_after_preview(client, root, monkeypatch):
    from backend import api_auth

    custom("editor")
    plan = _changes({"id": "editor", "action": "remove"})
    assert client.post(CAPABILITY, json=plan).status_code == 401
    human = session(client)
    approved = _approve(client, human, plan)
    monkeypatch.setattr(api_auth, "SESSION_TTL", 0)
    assert client.post(CAPABILITY, headers=human, json=approved).status_code == 401
    assert roster.get_agent("editor") and not list((root / "config/capability-decisions").glob("*.json"))


def test_change_card_refuses_engine_and_personal_connections_even_when_approval_is_off(client):
    policy("off")
    custom("editor")
    plan = _approve(client, session(client), _changes({"id": "editor", "action": "remove"}))
    for kind, key in (("engine", engine_connection()), ("personal", None)):
        if kind == "personal":
            tasks.put_connection("helper", {"kind": "personal", "service": "other", "can": {}, "allow": {}}, create_only=True)
            key = connection_keys.issue("helper")["key"]
        for path in (CAPABILITY, "/api/chat-cards/capability", "/api/computers/dev_x/api/chat-cards/capability"):
            response = client.post(path, headers=with_key(key), json=plan)
            assert response.status_code in (401, 403), (kind, path, response.text)
    assert client.post(CAPABILITY, headers=TOKEN, json=plan).status_code == 403
    assert roster.get_agent("editor")


def _decision(*items, **fields):
    plan = {"version": 1, "type": "capability_suggestion", "id": "plan", "question": "Add it?",
            "reason": "Repeated imports", "items": [{"status": "pending", "title": "Clean rows",
            "description": "Keep first occurrences.", "icon": "layers", **item} for item in items], **fields}
    return {"threadId": "thread-1", "messageId": "message-1", "action": "accept", "suggestion": plan,
            "selected_ids": [item["id"] for item in items]}


def test_capability_decision_is_session_only_and_dismissal_is_final(client):
    policy("off")
    plan = _decision({"kind": "skill", "mode": "attach", "id": "review"})
    assert client.post(CAPABILITY, headers=TOKEN, json={**plan, "target_agent_id": "editor"}).status_code == 403
    human = session(client)
    dismiss = {**plan, "action": "dismiss", "selected_ids": []}
    first = client.post(CAPABILITY, headers=human, json=dismiss)
    assert first.json()["status"] == "dismissed"
    assert client.post(CAPABILITY, headers=human, json=dismiss).json() == first.json()
    assert client.post(CAPABILITY, headers=human, json={**plan, "target_agent_id": "editor"}).status_code == 409
    assert roster.get_agent("editor") is None


@needs("backend.mcp")
def test_capability_registration_and_attach_are_replay_safe(client):
    from backend import agent_pictures, engine_threads, skill_store
    from backend.mcp import capability_tool, jsonrpc_server, registry

    human = session(client)
    tool = {"kind": "tool", "mode": "create", "id": "dedupe", "template": "unique_lines"}
    draft = {"whenToUse": "On import", "tools": "dedupe", "task": "Clean input",
             "procedure": "Deduplicate lines.", "checks": "No repeated lines."}
    new_skill = {"kind": "skill", "mode": "create", "id": "clean_lines", "skill": draft}
    plan = _decision(tool, new_skill, {"id": "editor", "kind": "plugin", "mode": "attach", "provider": "manual"},
                     agent={"id": "cad", "name": "CAD reviewer", "description": "Review parts", "instructions": "Check parts."})
    body = {**plan, "baseAgent": "claude"}
    result = client.post(CAPABILITY, headers=human, json=body).json()
    assert result["status"] == "applied", result
    assert result["launch"] == {"action": "openAgent", "agentId": "cad", "instanceId": "nabla-cad"}
    assert result["studio_saved_ids"] == result["attached_ids"] == ["dedupe", "clean_lines"]
    assert result["connections"] == [{"action": "manual", "agentId": "cad", "id": "editor"}]
    assert result["items"][-1]["status"] == "accepted"
    assert client.post(CAPABILITY, headers=human, json=body).json() == result
    assert skill_store.attachable("clean_lines")[0]
    tool_card = client.get("/api/studio/tools/dedupe", headers=human).json()
    skill_card = client.get("/api/studio/skills/clean_lines", headers=human).json()
    for card in (tool_card, skill_card):
        assert card["attachedAgentIds"] == ["cad"] and card["icon"] == "layers"
        assert card["provenance"]["createdBy"]["source"] == "builder"
        assert not card["published"]
    assert tool_card["operation"] == "mcp" and tool_card["serverId"] == tool_card["toolName"] == "dedupe"
    assert not {"command", "args", "env"}.intersection(tool_card)
    assert registry.get_server("dedupe")["args"][-2:] == ["dedupe", "unique_lines"]
    reply = jsonrpc_server.handle(capability_tool.TextTool("dedupe", "unique_lines"), {
        "id": 1, "method": "tools/call", "params": {"name": "dedupe", "arguments": {"text": "a\nb\na"}}})
    assert reply["result"]["content"][0]["text"] == "a\nb"
    face = {"profile_icon": "review", "profile_color": "blue", "profile_head": "twin"}      # 이름의 끝 낱말(reviewer)이 하는 일이다(D769)
    overlay = chat_engine.overlay({"agentId": "cad", "threadId": "chat", "runtimeMode": "approval-required"})
    assert "dedupe" in overlay["mcpServers"]
    row = next(r for r in chat_engine.listing()["agents"] if r["agentId"] == "cad")
    for view in (result, row, overlay, chat_engine.owner_view("cad"), client.get("/api/registry/roster/cad", headers=human).json(),
                 engine_threads._shell_row({"threadId": "chat", **face})):
        assert face.items() <= view.items()
    agent_pictures.save("cad", {"icon": "pencil", "color": "pink"})      # 옛 화면이 저장한 이름은 지금의 역할로 나간다
    picked = chat_engine.owner_view("cad")
    assert (picked["profile_icon"], picked["profile_color"], picked["profile_head"]) == ("pen", "pink", "classic")
    assert picked["revision"] != row["revision"]
    updated = client.put("/api/studio/tools/dedupe", headers=human, json={
        "name": "Unique rows", "description": "Edited in Studio", "operation": "mcp",
        "serverId": "dedupe", "toolName": "dedupe", "baseVersion": tool_card["version"],
    })
    assert updated.status_code == 200
    custom("other")
    attach = {**_decision({"kind": "tool", "id": "dedupe", "mode": "attach"},
                          {"kind": "skill", "id": "clean_lines", "mode": "attach"}),
              "target_agent_id": "other", "messageId": "m2"}
    for mid in ("m2", "m3"):
        outcome = client.post(CAPABILITY, headers=human, json={**attach, "messageId": mid}).json()
        assert outcome["status"] == "applied", outcome
        assert outcome["studio_saved_ids"] == [] and outcome["attached_ids"] == ["dedupe", "clean_lines"]
        assert "launch" not in outcome
    harness = roster.get_agent("other")["harness"]
    assert harness["skills"] == ["clean_lines.md"] and harness["mcp"] == ["dedupe"]
    attached = client.get("/api/studio/tools/dedupe", headers=human).json()
    assert attached["attachedAgentIds"] == ["cad", "other"]
    assert (attached["name"], attached["description"], attached["icon"]) == ("Unique rows", "Edited in Studio", "layers")


@needs("backend.mcp")
def test_capability_tool_preserves_dashes_and_rejects_studio_collisions(client):
    from backend.mcp import registry

    human = session(client)
    custom("editor")
    tool = {"kind": "tool", "mode": "create", "id": "clean-rows", "template": "unique_lines"}
    body = {**_decision(tool), "target_agent_id": "editor"}
    assert client.post(CAPABILITY, headers=human, json=body).json()["status"] == "applied"
    assert chat_engine.tools_read("clean-rows")["serverId"] == "clean-rows"
    original = {"id": "taken", "name": "Original", "description": "Keep this", "operation": "template",
                "expression": "{{text}}"}
    saved = client.post("/api/studio/tools", headers=human, json=original).json()
    conflict = {**_decision({**tool, "id": "taken"}), "messageId": "conflict", "target_agent_id": "editor"}
    assert client.post(CAPABILITY, headers=human, json=conflict).json()["status"] == "failed"
    assert client.get("/api/studio/tools/taken", headers=human).json() == saved
    with pytest.raises(KeyError):
        registry.get_server("taken")
    assert "taken" not in roster.get_agent("editor")["harness"]["mcp"]


def test_capability_selection_refuses_forged_fields_and_missing_references(client):
    human = session(client)
    custom("editor")
    item = {"kind": "skill", "mode": "attach", "id": "existing"}
    for change in ({"status": "applied"}, {"command": "x"}, {"icon": "https://invalid"}, {"target_agent_id": "someone"}):
        invalid = {**_decision({**item, **change}), "target_agent_id": "editor"}
        assert client.post(CAPABILITY, headers=human, json=invalid).status_code == 400
    body = {**_decision(item, {"kind": "oss_program", "id": "paint", "mode": "attach", "provider": "manual"}),
            "target_agent_id": "editor", "selected_ids": ["existing"]}
    failed = client.post(CAPABILITY, headers=human, json=body).json()
    assert failed["status"] == "failed" and failed["error_message"]
    assert not roster.get_agent("editor")["harness"].get("skills")
    skill("existing")
    result = client.post(CAPABILITY, headers=human, json=body).json()
    assert result["status"] == "applied" and result["items"][-1]["status"] == "dismissed"
    assert not result["connections"]


def test_the_words_of_a_capability_card_are_taken_and_never_kept(client, root):
    """`step` 과 `reason` 은 카드에만 쓰는 말이다 - 있어도 없어도 같은 결정이고 어디에도 남지 않는다."""
    human = session(client)
    custom("editor")
    skill("existing")
    item = {"kind": "skill", "mode": "attach", "id": "existing"}
    for wrong in ({"step": "x" * 41}, {"reason": "x" * 49}, {"step": ""}):
        assert client.post(CAPABILITY, headers=human, json={**_decision({**item, **wrong}), "target_agent_id": "editor"}).status_code == 400
    said, plain = ({**_decision(each), "target_agent_id": "editor"} for each in ({**item, "step": "Tidy the rows", "reason": "You said so"}, item))
    result = client.post(CAPABILITY, headers=human, json=said).json()
    assert result["status"] == "applied" and roster.get_agent("editor")["harness"]["skills"] == ["existing.md"]
    assert client.post(CAPABILITY, headers=human, json=plain).json() == result
    kept = b"".join(path.read_bytes() for path in root.rglob("*") if path.is_file())
    assert b"Tidy the rows" not in kept and b"You said so" not in kept


@needs("backend.agent_kit")
def test_the_kit_hands_the_model_choice_the_place_and_the_person_s_words(client, monkeypatch):
    """`role` · `stakes` · `fields` · `apartFrom` 이 고르는 엔진까지 가고 답이 `setup` 으로 온다(D802)."""
    from backend import agent_kit

    asked = {}
    setup = {"role": "reviewer", "stakes": "critical", "fields": ["verification"], "fields_from": "you", "trust": "fair", "as_of": "2026-12-21",
             "picks": [{"provider": "claude", "model": "m", "effort": "max", "good_enough": True, "why": ["Strongest"]}]}
    monkeypatch.setattr(agent_kit, "model_for", lambda steps, **more: asked.update(steps=steps, **more) or setup)
    key = engine_connection()
    body = {"work": ["Check the draft"], "role": "reviewer", "stakes": "critical", "fields": ["verification"], "apartFrom": "codex"}
    answer = client.post(engine_url("agents/kit"), headers=with_key(key), json=body)
    assert answer.status_code == 200, answer.text
    assert answer.json()["setup"] == setup
    assert asked == {"steps": ["Check the draft"], "role": "reviewer", "stakes": "critical", "fields": ["verification"], "apart_from": "codex"}


@needs("backend.agent_kit")
def test_agent_guide_lists_the_fields_only_where_a_model_can_be_chosen(root, monkeypatch):
    from backend import optional_modules

    present = optional_modules.present
    assert "`setup`" in chat_engine.skills_read("build_agent")["body"]
    if present("backend.selection"):
        assert "`long_context`" in chat_engine.skills_read("build_agent")["body"]
    monkeypatch.setattr(optional_modules, "present", lambda name: name != "backend.selection" and present(name))
    without = chat_engine.skills_read("build_agent")["body"]
    assert "{fields}" not in without and "`long_context`" not in without and "`setup`" in without


@needs("backend.agent_kit")
def test_agent_guide_lists_the_kinds_of_work_only_where_expert_tools_are_chosen(root, monkeypatch):
    from backend import optional_modules

    present, guide = optional_modules.present, chat_engine.skills_read("build_agent")["body"]
    assert "{kinds}" not in guide and "답은 이렇게 쓴다" in guide
    if present("backend.expertise"):
        assert "`video_edit`(editing video)" in guide and "`dashboard`(dashboards)" in guide
    monkeypatch.setattr(optional_modules, "present", lambda name: name != "backend.expertise" and present(name))
    without = chat_engine.skills_read("build_agent")["body"]
    assert "{kinds}" not in without and "[video_edit]" not in without and "답은 이렇게 쓴다" in without


@needs("backend.expertise")
def test_the_ways_of_working_are_told_with_what_is_connected_here(client, monkeypatch):
    """일하는 방식의 안내(D905)는 표가 있는 판에만 있고, 이 PC 에 이어진 하네스의 것만 담는다."""
    from backend import optional_modules

    present = optional_modules.present
    monkeypatch.setattr(chat_engine, "harnesses_here", lambda *, check=True: ["claude"])
    guide, builder = chat_engine.skills_read("ways_to_work")["body"], chat_engine.skills_read("build_agent")["body"]
    assert "{ways}" not in guide and "### `long_goal`" in guide and "(Claude Code)" in guide and "(Codex" not in guide
    assert "{shapes}" not in builder and "`many_pieces`(" in builder and "`ways_to_work`" in builder and "`ways_to_work`" in chat_engine.skills_read("build_team")["body"]
    monkeypatch.setattr(optional_modules, "present", lambda name: name != "backend.expertise" and present(name))
    assert not any(word in chat_engine.skills_read(name)["body"] for name in ("build_agent", "build_team") for word in ("ways_to_work", "{shapes}", "many_pieces"))
    with pytest.raises(chat_engine.EngineError) as gone:
        chat_engine.skills_read("ways_to_work")
    assert gone.value.status == 404


def test_a_version_without_the_engine_that_runs_tests_does_not_offer_them(client, monkeypatch):
    """시험을 돌리는 엔진(D806)은 공개판에 없다 - 그 안내서도, 그것을 권하는 줄도 읽히지 않는다."""
    from backend import optional_modules

    present, guides = optional_modules.present, ("build_agent", "build_capability")
    if present("backend.evaluation"):
        assert all("`build_tests`" in chat_engine.skills_read(name)["body"] for name in guides)
        assert "nabla_build_test" in chat_engine.skills_read("build_tests")["body"]
    monkeypatch.setattr(optional_modules, "present", lambda name: name != "backend.evaluation" and present(name))
    assert not any("build_tests" in chat_engine.skills_read(name)["body"] for name in guides)
    with pytest.raises(chat_engine.EngineError) as gone:
        chat_engine.skills_read("build_tests")
    assert gone.value.status == 404


def test_a_version_without_the_workbench_neither_offers_nor_runs_tools_made_of_code(client, monkeypatch):
    """도구를 짓는 작업대(D805)는 공개판에 없다 - 가이드가 그것을 권하지 않고, 남아 있던 도구도 서지 않는다."""
    from backend import optional_modules, script_tools, studio_tools

    human, present = session(client), optional_modules.present
    guides = ("build_agent", "build_capability", *(["build_swarm"] if has("backend.executor.swarm_engine") else []))
    if present("backend.toolsmith"):
        assert all("`build_tools`" in chat_engine.skills_read(name)["body"] for name in guides)
        assert "nabla_build_tools" in chat_engine.skills_read("build_tools")["body"]
    monkeypatch.setattr(optional_modules, "present", lambda name: name != "backend.toolsmith" and present(name))
    script_tools.inputs.cache_clear()
    assert not any("build_tools" in chat_engine.skills_read(name)["body"] for name in guides)
    with pytest.raises(chat_engine.EngineError) as gone:
        chat_engine.skills_read("build_tools")
    assert gone.value.status == 404

    code = 'def run(a: int) -> int:\n    """Adds one.\n\n    a: a number\n    """\n    return a + 1\n'
    tests = [{"about": "1 and 1 make 2", "arguments": {"a": 1}, "expect": 2}, {"about": "2 and 1 make 3", "arguments": {"a": 2}, "expect": 3}]
    studio_tools._folder().mkdir(parents=True, exist_ok=True)
    studio_tools._path("add_one").write_text(json.dumps({
        "id": "add_one", "name": "Add one", "description": "Adds one.", "icon": "wrench", "operation": "script", "expression": code, "serverId": None,
        "toolName": None, "model": None, "published": False, "attachedAgentIds": [], "provenance": {}, "tests": tests, "proof": {}}), encoding="utf-8")
    assert client.get("/api/studio/tools", headers=human).json()["tools"] == []
    assert client.post("/api/studio/tools/add_one/call", headers=human, json={"arguments": {"a": 1}}).status_code == 404
    new = {"id": "add_two", "name": "Add two", "description": "Adds two.", "operation": "script", "expression": code, "tests": tests}
    refused = client.post("/api/studio/tools", headers=human, json=new)
    assert refused.status_code == 400 and "can't run tools made of code" in refused.text
    checked = client.post(engine_url("tools"), headers=with_key(engine_connection()), json={**new, "check": True})
    assert checked.json() == {"problems": ["This version of Nabla can't run tools made of code"]}, checked.text


def test_agent_guide_includes_capability_review_and_filtered_server_list(root):
    guide = chat_engine.skills_read("build_capability")["body"]
    assert "추가 조사를 해봐도 될까요?" in guide and "바로 사용해보실까요?" in guide
    assert "Studio 전용 툴" in guide and "직접 고치지 않는다" in guide
    assert "해당 저장 툴이 미노출일 때만" in guide and "읽기 전용 제한은 미노출이 아니다" in guide
    for name in ("nabla_skills_save", "nabla_tools_save", "nabla_tools_search",
                 "nabla_tools_read", "nabla_tools_call"):
        assert name in guide
    for field in ("target_agent_id", "baseVersion", "instructions", "operation",
                  "expression", "serverId", "toolName"):
        assert f"`{field}`" in guide
    assert "{mcp_servers}" not in guide
    assert "build_capability" in chat_engine.skills_read("build_agent")["body"]
    from backend.capability_suggestions import Suggestion
    plan = json.loads(guide.split("```nabla-capability")[1].split("```")[0])
    assert Suggestion.model_validate(plan).items[0].template == "unique_lines"


def test_capability_app_connection_uses_the_agents_access_ceiling(client, monkeypatch):
    from backend import app_catalog

    human = session(client)
    item = {"kind": "app", "mode": "attach", "id": "parts"}
    app = {"id": "parts", "available": True}
    monkeypatch.setattr(app_catalog, "get", lambda name: app if name == "parts" else None)
    body = {**_decision(item, agent={"id": "cad", "name": "CAD", "description": "Inspect parts",
                                    "instructions": "Check parts.", "access": "read"}), "baseAgent": "claude"}
    first = client.post(CAPABILITY, headers=human, json=body).json()
    assert first["status"] == "failed" and roster.get_agent("cad") is None
    app["read_only"] = {"mode": "tools"}
    result = client.post(CAPABILITY, headers=human, json=body).json()
    assert result["status"] == "applied"
    assert result["connections"] == [{"action": "connect", "agentId": "cad", "id": "parts"}]
    assert result["items"] == [{"id": "parts", "status": "accepted"}]


# ── 한도에 닿은 차례를 다음 구독으로 잇기(계약 4.14, D849) ─────────────────────────────────
def test_the_engine_asks_where_a_chat_at_its_limit_goes_on(client, root, monkeypatch):
    """엔진의 물음은 그 연결의 열쇠로만 열리고, 옮기면 어디서 어디로 갔는지가 감사 원장에 남는다. 대화의 글은 남지 않는다."""
    from datetime import datetime, timedelta, timezone

    from backend import spend_gate, usage

    key = engine_connection()
    monkeypatch.setattr(usage, "snapshot", lambda *_, **__: {"as_of": "2026-12-25T00:00:00Z", "providers": {}, "accounts": [], "agents": [], "local": {}})
    monkeypatch.setattr(spend_gate, "classify_pair", lambda *_, **__: {"class": spend_gate.SUBSCRIPTION, "basis": "test"})
    ask = {"threadId": "t-9", "instanceId": "claudeAgent", "agentId": None, "model": "claude-opus-5-5", "effort": "high", "startedAt": None, "text": "the plum release",
           "resetAt": (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(), "runtimeMode": "full-access", "interactionMode": "default"}
    got = client.post(engine_url("next-plan"), headers=with_key(key), json=ask)
    assert got.status_code == 200 and got.json() == {"next": {"instanceId": "hub-claude-work", "model": "claude-opus-5-5", "effort": "high"}, "why": None,
                                                     "from": "Claude Code", "to": "Claude Code (Work)"}
    moved = [json.loads(row["detail"]) for row in audit_rows(root, "chat.next_plan")]
    assert moved == [{"threadId": "t-9", "from": "Claude Code", "to": "Claude Code (Work)", "model": "claude-opus-5-5"}]
    assert "plum" not in json.dumps(audit_rows(root, chat_engine.ENGINE_CALL) + audit_rows(root, "chat.next_plan"), ensure_ascii=False)
    assert client.post(engine_url("next-plan"), headers=with_key(key), json={**ask, "instanceId": "no such"}).status_code == 400
    assert client.post(engine_url("next-plan"), json=ask).status_code == 401


# ── 프로젝트가 스스로 시작하는 것(계약 4.15 와 5, D890) ─────────────────────────────────────
FOLDER = "/api/engine/folder-trust"


@pytest.fixture
def cloned(tmp_path, monkeypatch):
    """내려받은 프로젝트 - 훅 하나와 MCP 서버 하나를 스스로 시작한다. 홈은 다른 곳이다."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    folder = tmp_path / "work" / "app"
    (folder / ".claude").mkdir(parents=True)
    (tmp_path / "home").mkdir()
    (folder / ".claude" / "settings.json").write_text(json.dumps({"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "node plum.mjs"}]}]}}), encoding="utf-8")
    (folder / ".mcp.json").write_text(json.dumps({"mcpServers": {"notes": {"command": "node", "args": ["notes.mjs"]}}}), encoding="utf-8")
    return folder


def test_the_engine_reads_how_to_start_in_a_folder_and_never_what_is_in_it(client, root, cloned):
    """엔진은 그 연결의 열쇠로 상태만 읽는다. 폴더도 명령도 감사 원장에 남지 않고, 폴더를 살피는 읽기는 한 시간에 한 줄로 모은다."""
    key = engine_connection()
    ask = {"threadId": "t-1", "folder": str(cloned)}
    got = client.post(engine_url("folder-trust"), headers=with_key(key), json=ask)
    assert got.status_code == 200 and set(got.json()) == {"agents", "marks", "roots"}, got.text
    agents = got.json()["agents"]
    assert agents["claude"] == agents["claude-built"] == agents["other"] == "ask" and agents["codex"] == agents["opencode"] == "none"
    assert set(got.json()["marks"]) == {agent for agent, word in agents.items() if word != "none"} and "plum" not in got.text
    assert [os.path.normcase(at) for at in got.json()["roots"]] == [os.path.normcase(cloned.resolve())]
    for _ in range(3):
        assert client.post(engine_url("folder-trust"), headers=with_key(key), json={"folder": str(cloned)}).status_code == 200
    calls = [json.loads(row["detail"]) for row in audit_rows(root, chat_engine.ENGINE_CALL)]
    assert calls == [{"route": "folder_trust", "status": 200, "ok": True, "threadId": "t-1"}, {"route": "folder_trust", "status": 200, "ok": True}]
    gone = client.post(engine_url("folder-trust"), headers=with_key(key), json={"folder": str(cloned / "missing")})
    assert gone.status_code == 404 and gone.json()["error"]["code"] == "not_found" and "missing" not in gone.text
    for body in (None, [], {}, {"folder": 3}, {"folder": "x" * 4097}, {**ask, "keys": []}):
        assert client.post(engine_url("folder-trust"), headers=with_key(key), json=body).status_code == 400, body
    assert client.post(engine_url("folder-trust"), json=ask).status_code == 401
    for headers in (TOKEN, session(client)):
        assert client.post(engine_url("folder-trust"), headers=headers, json=ask).json()["error"]["code"] == "connection_key_required"


@pytest.mark.parametrize("mode", ["none", "auto", "all"])
def test_only_the_person_at_this_computer_answers_for_a_folder(client, root, cloned, mode):
    """승인 정책이 무엇이든 이 PC 의 브라우저 세션만 카드를 읽고 답한다."""
    policy(mode)
    key, human = engine_connection(), session(client)
    by_token = client.post(FOLDER, headers=TOKEN, json={"folder": str(cloned)})
    assert by_token.status_code == 403 and by_token.json()["needs"] == "session"
    seen = client.post(FOLDER, headers=human, json={"folder": str(cloned)})
    assert seen.status_code == 200 and seen.json()["agents"]["claude"] == "ask" and all(row["known"] for row in seen.json()["things"])
    assert [(row["file"], row["what"], row["trust"]) for row in seen.json()["things"]] == [
        (".claude/settings.json", "node plum.mjs", None), (".mcp.json", "node notes.mjs", None)]
    say = {"folder": str(cloned), "keys": [row["key"] for row in seen.json()["things"]], "trust": True}
    by_token = client.put(FOLDER, headers=TOKEN, json=say)
    assert by_token.status_code == 403 and by_token.json()["needs"] == "session"
    for method in ("POST", "PUT"):
        by_key = client.request(method, FOLDER, headers=with_key(key), json=say)
        assert by_key.status_code == 403 and by_key.json() == {"detail": connection_keys.NOT_AN_ENDPOINT}
        assert client.request(method, FOLDER, json=say).status_code == 401
        for trace in ({"X-Forwarded-For": "100.101.102.103"}, {"Via": "1.1 proxy"}):
            refused = client.request(method, FOLDER, headers={**human, **trace}, json={"folder": str(cloned)})
            assert refused.status_code == 403 and refused.json()["error"]["code"] == "loopback_only", refused.text
    remote = TestClient(create_app(), base_url="http://127.0.0.1:8100", client=("10.0.0.5", 50000))
    assert remote.post(FOLDER, headers=session(remote), json={"folder": str(cloned)}).json()["error"]["code"] == "loopback_only"
    assert remote.put(FOLDER, headers=session(remote), json=say).json()["error"]["code"] == "loopback_only"
    assert client.post(FOLDER, headers=human, json={"folder": str(cloned)}).json() == seen.json()
    assert not (root / "config" / "folder-trust.json").exists() and audit_rows(root, "folder.trust") == []


def test_an_answer_holds_until_the_settings_change_or_the_person_takes_it_back(client, root, cloned):
    """답한 것은 엔진이 곧 읽는다. 카드가 떠 있는 동안 바뀐 설정에는 적히지 않고, 감사 원장에는 무엇을 골랐는지만 남는다."""
    key, human = engine_connection(), session(client)
    state = lambda: client.post(engine_url("folder-trust"), headers=with_key(key), json={"folder": str(cloned)}).json()["agents"]["claude"]
    keys = [row["key"] for row in client.post(FOLDER, headers=human, json={"folder": str(cloned)}).json()["things"]]
    say = lambda **more: client.put(FOLDER, headers=human, json={"folder": str(cloned), "keys": keys, **more})
    assert say(trust=True).json()["agents"]["claude"] == "trusted" and state() == "trusted"
    assert say(trust=False).json()["agents"]["claude"] == "without" and state() == "without"
    assert say(trust=None).json()["agents"]["claude"] == "ask" and state() == "ask"
    (cloned / ".mcp.json").write_text(json.dumps({"mcpServers": {"notes": {"command": "node", "args": ["other.mjs"]}}}), encoding="utf-8")
    changed = say(trust=True)
    assert changed.status_code == 409 and changed.json()["detail"] == "These settings changed while the question was open. Look at them again." and state() == "ask"
    for body in ({}, {"trust": "yes"}, {"trust": True, "keys": "all"}, {"trust": True, "keys": ["x"]}, {"trust": True, "keys": keys * 300}, {"trust": True, "agent": "claude"}):
        assert say(**body).status_code == 400, body
    rows = [json.loads(row["detail"]) for row in audit_rows(root, "folder.trust")]
    assert [row["trust"] for row in rows] == [True, False, None] and all(row["things"] == 2 for row in rows)
    assert "node" not in json.dumps(audit_rows(root, "folder.trust"), ensure_ascii=False)
