"""봇 대화(D587) - 연결이 MCP 로 Chat 대화를 시작하고 지시를 보내고 읽고 멈추는 서버 경로를 진짜 앱(`create_app()`) 위에서 끝까지 돌린다.

판정은 화면이 아니라 서버의 응답 · 디스크의 대화 문서 · 러너에 넘어간 요청으로 잰다. 차례는 mock 어댑터로 도는 추적 로스터의 API 에이전트(`deepseek-v4-flash`)가 돈다 - 모델 · CLI 는
하나도 뜨지 않는다. 자격은 명시한다: 연결 열쇠(`with_key`), 전역 토큰(`human()`), 진짜 로그인으로 만든 브라우저 세션(`person(client)`).
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import shutil
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

import _pictures as pic
from _paths import REPO_ROOT
from backend import atomic_io, chat_operate, chat_replay, connection_keys, reports, sessions, storage, system_load, tasks
from backend.main import create_app
from _optional import needs, needs_seed_roster

pytestmark = pytest.mark.no_api_auth

BOT, OTHER, LOCAL = "grok-bot", "dot-home", "jason"
AGENT = "deepseek-v4-flash"              # 추적되는 로스터의 API 에이전트 - mock 어댑터로 돈다
WAIT = 20.0
T0 = datetime(2026, 11, 6, 9, 0, 0, tzinfo=timezone.utc)
# 사용자에게 보이는 문장은 상수를 import 하지 않고 글자 그대로 적는다 - 문장이 바뀌면 이 시험이 알린다
KEY_NOT_ENABLED = "This connection is not allowed to use this endpoint"
WRONG_CONNECTION = "A connection key can act only for its own connection"
NOT_AN_ENDPOINT = "A connection key cannot use this endpoint"
NOT_ENABLED = "Chats are turned off for this connection. Ask the owner to turn on Chats for this connection in Nabla (Settings › Agent access)"
APPROVE_SESSION_ONLY = ("An instruction that a connection sent to a chat can be approved only from a browser session in the Nabla web app, "
                        "not with the API token or a connection key")
TURN_ON_SESSION_ONLY = "Chats can be turned on for a connection only from a browser session in the Nabla web app (Settings › Agent access)"
OPERATED_BUSY = "This chat still has an instruction running or waiting. Stop the chat first, then delete it."
REQUEST_REUSED = "This request_id was already used for a different request. Use a new request_id"
CLOSED = "This chat is closed. Start a new chat"


# ── 도우미 ───────────────────────────────────────────────────────────────
def human() -> dict:
    return {"Authorization": "Bearer " + os.environ["NABLA_API_TOKEN"]}


def person(client) -> dict:
    store = client.app.state.api_auth
    status, raw = store.login(os.environ["NABLA_API_TOKEN"], "pytest human")
    assert status == 200 and raw
    return {"Cookie": f"{store.cookie_name}={raw}"}


def with_key(key: str) -> dict:
    return {connection_keys.HEADER: key}


def issue(client, conn_id: str) -> str:
    response = client.post(f"/api/connections/{conn_id}/key", headers=human())
    assert response.status_code == 200, response.text
    return response.json()["key"]


def bot_connection(conn_id: str = BOT, *, kind: str = "personal", on: bool = True, agents=(AGENT,), max_permission: str = "plan",
                   roots=(), name: str | None = "Grok Bot", assistant: bool = False) -> dict:
    """사람이 Chats 를 켠 연결(CLI · 데이터 뿌리의 파일을 직접 쓰는 사람의 길이라 세션 전용 능력도 켠다). personal 이면 표시 이름이 될 개인 에이전트도 묶는다.
    이 파일은 사람에게 물을 대화가 없어 Nabla 의 승인을 기다리는 연결(`personal_assistant: false`)을 잰다. 비서가 제 대화에서 묻는 길(D763)은 `test_assistant_answers.py` 다."""
    tasks.put_connection(conn_id, {"kind": kind, "service": "grok-bot" if kind == "personal" else "claude", "can": {"chat_operate": on},
                                   "personal_assistant": assistant,
                                   "allow": {"agents": list(agents), "workspace_roots": list(roots), "max_permission": max_permission}})
    if kind == "personal" and name:
        reports.put_agent(f"{conn_id}-agent", {"name": name, "service": "grok-bot", "connection": conn_id,
                                               "duties": [{"id": "daily", "title": "Daily", "instructions": "Report daily.", "cadence": "P1D"}]},
                          now=T0)
    return tasks.get_connection(conn_id)


def start(client, key: str, *, conn_id: str = BOT, request_id: str = "c-1", message: str = "Summarise the README", **more):
    return client.post(f"/api/connections/{conn_id}/chat/sessions", headers=with_key(key),
                       json={"request_id": request_id, "agent_id": AGENT, "message": message, **more})


def read(client, key: str, sid: str, *, conn_id: str = BOT, **params):
    return client.get(f"/api/connections/{conn_id}/chat/sessions/{sid}", headers=with_key(key), params=params or None)


def send(client, key: str, sid: str, *, request_id: str, message: str = "Then list the risks", conn_id: str = BOT):
    return client.post(f"/api/connections/{conn_id}/chat/sessions/{sid}/messages", headers=with_key(key),
                       json={"request_id": request_id, "message": message})


def approve(client, sid: str, request_id: str, headers: dict, scope: str = "message"):
    return client.post(f"/api/chat/sessions/{sid}/approve", headers=headers, json={"request_id": request_id, "scope": scope})


def until(client, key: str, sid: str, *, answers: int, status: str = "idle", timeout: float = WAIT) -> dict:
    """그 대화의 답 줄이 `answers` 개가 되고 상태가 `status` 가 될 때까지 읽는다."""
    deadline = time.monotonic() + timeout
    while True:
        doc = read(client, key, sid, after=0).json()
        done = [m for m in doc.get("messages", []) if m["role"] == "assistant"]
        if doc.get("status") == status and len(done) >= answers:
            return doc
        assert time.monotonic() < deadline, doc
        time.sleep(0.05)


def on_disk(root, sid: str) -> dict:
    """디스크의 대화 문서. 도는 차례가 같은 문서를 `os.replace` 로 바꾸는 순간의 열기는 Windows 에서 공유 위반(PermissionError)이다 - 쓰기 쪽
    (`atomic_io`)과 같은 짧은 재시도로 읽는다(`wait_run_id` 가 50 ms 마다 읽는 동안 봇의 차례가 문서를 고친다)."""
    path = root / "runs" / "chat" / "sessions" / f"{sid}.json"
    return json.loads(atomic_io._retrying(path.read_bytes).decode("utf-8"))


def spy_turns(client) -> list[dict]:
    """러너에 넘어가는 차례의 요청을 담는다 - 봇 대화의 차례는 노드 하나 run 이라(D651 3단계) 진짜 `Launchers.team_run` 을 그대로 부른다."""
    manager = client.app.state.manager
    seen: list[dict] = []
    real = manager.launchers.team_run

    async def team_run(req, **kwargs):
        seen.append({"req": req, "kwargs": kwargs})
        return await real(req, **kwargs)

    manager.launchers = dataclasses.replace(manager.launchers, team_run=team_run)
    return seen


def run_doc(run_id: str) -> dict:
    found = storage.get_run(run_id)
    assert isinstance(found, dict), run_id
    return found


@pytest.fixture
def hub(tmp_path, monkeypatch):
    root = tmp_path / "data"
    root.mkdir()
    shutil.copytree(REPO_ROOT / "registry", root / "registry")
    monkeypatch.setenv("NABLA_ROOT", str(root))
    monkeypatch.setenv("NABLA_MOCK", "1")
    monkeypatch.setenv("NABLA_LOAD_GATE", "off")
    return SimpleNamespace(root=root)


@pytest.fixture
def client(hub):
    with TestClient(create_app()) as c:
        yield c


@pytest.fixture
def bot(hub, client):
    """Chats 를 켠 personal 연결 `grok-bot` + 열쇠."""
    bot_connection(BOT)
    return SimpleNamespace(key=issue(client, BOT))


# ── 1. 끝까지 한 바퀴 ─────────────────────────────────────────────────────
@needs_seed_roster
def test_a_bot_chat_waits_for_the_owner_then_runs_isolated_and_shows_up_as_the_bots_chat(hub, client, bot):
    seen = spy_turns(client)
    made = start(client, bot.key)
    assert made.status_code == 200, made.text
    body = made.json()
    sid = body["session_id"]
    assert body["created"] is True and body["status"] == "pending_approval" and body["poll_after_seconds"] == 15
    assert body["waiting"] == [{"id": body["waiting"][0]["id"], "request_id": "c-1", "text": "Summarise the README", "at": body["waiting"][0]["at"],
                                "status": "pending_approval", "expires_at": body["waiting"][0]["expires_at"]}]
    assert body["agent"]["agent_id"] == AGENT and body["permission"] == "plan" and body["workspace"] is None
    assert seen == []                                                        # 아무것도 돌지 않았다 - 사람의 승인을 기다린다

    # 사람의 Chat history 에 그 봇의 대화로 선다 - 따로 만든 저장소가 아니다
    listed = client.get("/api/chat/sessions", headers=human()).json()["sessions"]
    row = next(r for r in listed if r["id"] == sid)
    assert row["operator"] == {"kind": "connection", "id": BOT, "service": "grok-bot", "name": "Grok Bot",
                               "since": tasks.get_connection(BOT)["created_at"]}
    state = client.get("/api/session-state", headers=human()).json()["sessions"][f"chat:{sid}"]
    assert state["state"] == "Waiting" and state["evidence"] == "approval"

    # 승인은 브라우저 세션만이다 - 토큰(이 PC 의 봇이 읽을 수 있다)과 열쇠는 못 누른다
    item = body["waiting"][0]["id"]
    refused = approve(client, sid, item, human())
    assert refused.status_code == 403 and refused.json()["needs"] == "session" and refused.json()["detail"] == APPROVE_SESSION_ONLY
    keyed = approve(client, sid, item, with_key(bot.key))
    assert keyed.status_code == 403 and keyed.json() == {"detail": NOT_AN_ENDPOINT}
    approved = approve(client, sid, item, person(client))
    assert approved.status_code == 200, approved.text
    assert approved.json()["operated"]["agent_name"]

    doc = until(client, bot.key, sid, answers=1)
    question, answer = doc["messages"]
    assert question["role"] == "user" and question["from"] == "you" and question["request_id"] == "c-1" and question["text"] == "Summarise the README"
    assert answer["role"] == "assistant" and answer["reply_to"] == question["id"] and answer.get("status") is None and answer["text"].strip()
    stored = on_disk(hub.root, sid)
    assert stored["messages"][0]["author"] == "conn:grok-bot" and stored["messages"][1]["speaker"] == AGENT
    assert stored["queue"] == [] and stored["running"] is None and stored["history"] == [["Summarise the README", answer["text"]]]

    # 러너에 넘어간 차례: 노드 하나 run(D651 3단계) - 격리 · headless · 요청 MCP 없음 · 그 에이전트가 거는 엄격한 권한 · run 브랜치 없음 · 그 대화 · 그 연결의 출처
    assert len(seen) == 1
    req, kwargs = seen[0]["req"], seen[0]["kwargs"]
    spec = req.agent
    # 이 API 에이전트는 제한할 행동이 없어 엄격 검사만 건너뛴다(`permission_fields`) - 대화의 단은 그대로 run 권한이다
    assert (spec.id, spec.harness_mode, spec.transport, spec.mcp, spec.strict_permission) == (AGENT, "isolated", "headless", [], False)
    assert (spec.model, spec.effort, spec.resume_token, spec.role_prompt) == (None, None, None, None)
    assert (req.query, req.permission, req.source, req.workspace, req.mcp, req.structure, req.model_id) == (
        "Summarise the README", "plan", "chat", None, [], None, None)
    assert kwargs == {"origin": {"kind": "chat", "chat_id": sid, "connection": BOT, "service": "grok-bot", "via": "mcp"},
                      "session_id": sid, "question": "Summarise the README", "run_branch": False}
    run = run_doc(stored["messages"][1]["run_id"])
    # run 기록: 옛 채팅 턴과 같은 `source: chat` · 대화 id(대화마다의 예산 · 기억의 과제) · 그 연결의 출처, 노드는 격리 · headless 다
    assert (run["source"], run["mode"], run.get("chat_session_id"), run["origin"]["connection"]) == ("chat", "chat", sid, BOT)
    node = run["structure"]["graph"]["nodes"][0]
    assert (node["agent_ref"], node["harness_mode"], node["transport"], node["permission"]) == (AGENT, "isolated", "headless", "plan")
    # 이 대화의 답은 봇이 읽는다 - 주인의 개인 기억 · Apps 를 싣지 않는 쪽으로 판정된다
    assert sessions.shared_or_unreadable(sid) is True


@needs_seed_roster
def test_the_next_instruction_waits_again_unless_the_owner_approved_the_whole_chat(hub, client, bot):
    seen = spy_turns(client)
    body = start(client, bot.key).json()
    sid = body["session_id"]
    assert approve(client, sid, body["waiting"][0]["id"], person(client)).status_code == 200
    until(client, bot.key, sid, answers=1)
    second = send(client, bot.key, sid, request_id="c-2").json()
    assert second["status"] == "pending_approval" and second["created"] is True and len(seen) == 1
    # 대화 하나의 상시 허락 - 그 지시와 그 뒤의 이 봇 지시가 승인 없이 돈다
    granted = approve(client, sid, second["waiting"][0]["id"], person(client), scope="chat")
    assert granted.status_code == 200 and granted.json()["operated"]["grant"]["scope"] == "chat"
    until(client, bot.key, sid, answers=2)
    third = send(client, bot.key, sid, request_id="c-3", message="And the open questions").json()
    assert third["status"] in ("queued", "running") and third["approval"]["scope"] == "chat"
    doc = until(client, bot.key, sid, answers=3)
    assert len(seen) == 3
    # 앞 대화는 재개 열쇠가 아니라 대화록으로 다시 싣는다(봇 · 사람의 이름 없이)
    third = seen[2]["req"]
    assert third.query.startswith("[이전 대화") and "사용자: Summarise the README" in third.query
    assert third.query.endswith("And the open questions") and third.agent.resume_token is None
    assert seen[2]["kwargs"]["question"] == "And the open questions"
    assert [m["request_id"] for m in doc["messages"] if m["role"] == "user"] == ["c-1", "c-2", "c-3"]
    # 사람이 친 질문과 함께 실어 run 이 앞 대화의 범위(D535)를 안다 - 명령줄이 넘치는 CLI 는 그 범위만 줄인다
    run = run_doc(on_disk(hub.root, sid)["messages"][-1]["run_id"])
    assert run["replay_chars"] == chat_replay.history_chars(third.query, "And the open questions") > 0


@needs_seed_roster
def test_the_owner_can_reject_an_instruction_and_the_bot_reads_why(hub, client, bot):
    seen = spy_turns(client)
    body = start(client, bot.key).json()
    sid, item = body["session_id"], body["waiting"][0]["id"]
    rejected = client.post(f"/api/chat/sessions/{sid}/reject", headers=human(), json={"request_id": item})
    assert rejected.status_code == 200, rejected.text
    doc = read(client, bot.key, sid).json()
    assert doc["status"] == "idle" and doc["waiting"] == []
    assert [(m["role"], m.get("status")) for m in doc["messages"]] == [("user", None), ("assistant", "rejected")]
    assert doc["messages"][1]["text"] == "The owner declined this instruction."
    again = approve(client, sid, item, person(client))
    assert again.status_code == 409 and again.json()["detail"] == "This instruction is not waiting for approval"
    assert seen == []


# ── 2. 멱등 · 소유 · 능력 ──────────────────────────────────────────────────
@needs_seed_roster
def test_the_same_request_id_returns_the_same_chat_and_a_different_request_conflicts(hub, client, bot):
    first = start(client, bot.key).json()
    again = start(client, bot.key)
    assert again.status_code == 200 and again.json()["session_id"] == first["session_id"] and again.json()["created"] is False
    other = start(client, bot.key, message="Something else")
    assert other.status_code == 409 and other.json()["detail"] == REQUEST_REUSED
    sid = first["session_id"]
    sent = send(client, bot.key, sid, request_id="s-1").json()
    repeat = send(client, bot.key, sid, request_id="s-1")
    assert repeat.status_code == 200 and repeat.json()["created"] is False and len(repeat.json()["waiting"]) == len(sent["waiting"]) == 2
    changed = send(client, bot.key, sid, request_id="s-1", message="Different words")
    assert changed.status_code == 409 and changed.json()["detail"] == REQUEST_REUSED
    reuse_start = send(client, bot.key, sid, request_id="c-1")
    assert reuse_start.status_code == 409


@needs_seed_roster
def test_a_chat_without_a_title_is_named_by_its_first_line_and_a_long_one_ends_with_an_ellipsis(hub, client, bot):
    def title(request_id: str, **more) -> str:
        return start(client, bot.key, request_id=request_id, **more).json()["title"]

    assert title("t-1", message="Check the login page\nThen write what you found") == "Check the login page"
    long = title("t-2", message="Reply with exactly CHAT-GROK-BOT and nothing else. Do not use any tool.")
    assert long == "Reply with exactly CHAT-GROK-BOT and nothing else. Do not u…" and len(long) == chat_operate.TITLE_CHARS
    assert title("t-3", message="x", title="Login\u200b  check") == "Login check"      # 보이지 않는 글자와 겹친 빈칸은 걷는다


@needs_seed_roster
def test_another_connection_cannot_see_or_touch_the_chat(hub, client, bot):
    sid = start(client, bot.key).json()["session_id"]
    bot_connection(OTHER, name="dot")
    other = issue(client, OTHER)
    # 남의 경로는 열쇠 문이 닫고, 자기 경로로 남의 대화를 물으면 없는 대화다
    assert read(client, other, sid).json() == {"detail": WRONG_CONNECTION}
    for response in (read(client, other, sid, conn_id=OTHER), send(client, other, sid, request_id="x", conn_id=OTHER),
                     client.post(f"/api/connections/{OTHER}/chat/sessions/{sid}/stop", headers=with_key(other), json={})):
        assert response.status_code == 404 and response.json() == {"detail": "Chat not found"}
    assert client.get(f"/api/connections/{OTHER}/chat/sessions", headers=with_key(other)).json()["chats"] == []
    assert [c["session_id"] for c in client.get(f"/api/connections/{BOT}/chat/sessions", headers=with_key(bot.key)).json()["chats"]] == [sid]


def test_the_routes_are_shut_until_a_person_turns_chats_on_and_only_a_browser_session_can_turn_it_on(hub, client):
    bot_connection(BOT, on=False)
    key = issue(client, BOT)
    for response in (start(client, key), client.get(f"/api/connections/{BOT}/chat/agents", headers=with_key(key))):
        assert response.status_code == 403 and response.json() == {"detail": KEY_NOT_ENABLED}
    # 전역 토큰으로 온 다리 호출도 처리기가 같은 기준으로 닫는다
    via_token = client.get(f"/api/connections/{BOT}/chat/agents", headers=human())
    assert via_token.status_code == 403 and via_token.json() == {"detail": NOT_ENABLED}
    doc = client.get(f"/api/connections/{BOT}", headers=human()).json()
    wider = {**doc, "can": {**doc["can"], "chat_operate": True}}
    refused = client.put(f"/api/connections/{BOT}", headers=human(), json=wider)
    assert refused.status_code == 403 and refused.json()["needs"] == "session" and refused.json()["detail"] == TURN_ON_SESSION_ONLY
    assert client.put(f"/api/connections/{BOT}", headers=with_key(key), json=wider).status_code == 403
    turned = client.put(f"/api/connections/{BOT}", headers=person(client), json=wider)
    assert turned.status_code == 200 and tasks.get_connection(BOT)["can"]["chat_operate"] is True
    assert client.get(f"/api/connections/{BOT}/chat/agents", headers=with_key(key)).status_code == 200
    # service 연결은 켜지 못한다
    with pytest.raises(tasks.Invalid):
        tasks.put_connection("svc", {"kind": "service", "can": {"chat_operate": True, "delegate": False}})


@needs_seed_roster
def test_chat_agents_lists_only_the_allowed_agents_and_workspace_names_without_paths(hub, client, tmp_path):
    folder = tmp_path / "work"
    folder.mkdir()
    bot_connection(BOT, agents=(AGENT, "not-a-real-agent"), roots=({"name": "work", "path": str(folder)},))
    key = issue(client, BOT)
    answer = client.get(f"/api/connections/{BOT}/chat/agents", headers=with_key(key)).json()
    assert [a["agent_id"] for a in answer["agents"]] == [AGENT]
    assert answer["workspaces"] == ["work"] and answer["max_permission"] == "plan" and answer["permissions"] == ["plan"]
    assert str(folder) not in json.dumps(answer) and str(folder).replace("\\", "/") not in json.dumps(answer)
    # 에이전트의 Nostr 공개 이름(D589) — 바깥 봇에 내는 자리라 처음이면 서버가 그 자리에서 만든다(봉인된 가짜 키링). 두 번째 답도 같은 이름이다
    npub = answer["agents"][0]["npub"]
    assert npub.startswith("npub1") and "nsec1" not in json.dumps(answer)
    again = client.get(f"/api/connections/{BOT}/chat/agents", headers=with_key(key)).json()
    assert again["agents"][0]["npub"] == npub


@needs_seed_roster
def test_start_refuses_an_agent_outside_the_allow_list_a_permission_above_the_limit_and_a_bad_workspace(hub, client, bot):
    outside = client.post(f"/api/connections/{BOT}/chat/sessions", headers=with_key(bot.key),
                          json={"request_id": "a-1", "agent_id": "codex", "message": "Hi"})
    assert outside.status_code == 403 and outside.json()["detail"] == (
        "This agent is not allowed for this connection. Pick one from chat_agents, or "
        "ask the owner to allow it for this connection in Nabla (Settings › Agent access)"
    )
    above = start(client, bot.key, request_id="a-2", permission="edits")
    assert above.status_code == 403 and above.json()["detail"] == (
        "This connection allows plan permission only. "
        "Ask the owner to allow edits for this connection in Nabla (Settings › Agent access)"
    )
    full = start(client, bot.key, request_id="a-3", permission="full")
    assert full.status_code == 403 and full.json()["detail"] == chat_operate.PERMISSION_HINT
    nowhere = start(client, bot.key, request_id="a-4", workspace="not-enabled")
    assert nowhere.status_code == 403 and nowhere.json()["detail"] == (
        "This workspace is not allowed for this connection. "
        "Ask the owner to allow it for this connection in Nabla (Settings › Agent access)"
    )
    escape = start(client, bot.key, request_id="a-5", workspace="../up")
    assert escape.status_code == 400
    extra = client.post(f"/api/connections/{BOT}/chat/sessions", headers=with_key(bot.key),
                        json={"request_id": "a-6", "agent_id": AGENT, "message": "Hi", "platform_agent": "del"})
    assert extra.status_code == 400
    assert not list((hub.root / "runs" / "chat" / "sessions").glob("*.json"))


@needs_seed_roster
def test_a_connection_can_keep_at_most_five_instructions_waiting_for_the_owner(hub, client, bot):
    sid = start(client, bot.key).json()["session_id"]
    for n in range(2, 6):
        assert send(client, bot.key, sid, request_id=f"w-{n}").status_code == 200
    full = send(client, bot.key, sid, request_id="w-6")
    assert full.status_code == 429 and "5 instructions waiting for the owner's approval" in full.json()["detail"]


@needs_seed_roster
def test_the_other_limits_hold_message_length_busy_chats_queue_length_and_a_grant_that_expires(hub, client, bot, monkeypatch):
    # PRD §5.4 의 나머지 한도 - 글 한 칸의 길이(400) · 일하는 대화 셋(429) · 대화 하나의 큐(409) · 대화 하나의 상시 허락은 24시간
    long = start(client, bot.key, request_id="l-1", message="x" * (sessions.REQUEST_TEXT_MAX + 1))
    assert long.status_code == 400 and long.json()["detail"] == f"message can be at most {sessions.REQUEST_TEXT_MAX} characters"
    busy = [start(client, bot.key, request_id=f"b-{n}").json()["session_id"] for n in range(1, 4)]
    fourth = start(client, bot.key, request_id="b-4")
    assert fourth.status_code == 429 and fourth.json()["detail"].startswith("This connection already has 3 chats with work in progress.")
    monkeypatch.setattr(sessions, "QUEUE_MAX", 2)
    assert send(client, bot.key, busy[0], request_id="q-2").status_code == 200
    over = send(client, bot.key, busy[0], request_id="q-3")
    assert over.status_code == 409 and "instructions waiting. Send more after some finish" in over.json()["detail"]
    monkeypatch.setattr(sessions, "QUEUE_MAX", 20)
    for sid in busy:
        assert client.post(f"/api/connections/{BOT}/chat/sessions/{sid}/stop", headers=with_key(bot.key), json={"close": True}).status_code == 200
    body = start(client, bot.key, request_id="g-1").json()
    sid = body["session_id"]
    assert approve(client, sid, body["waiting"][0]["id"], person(client), scope="chat").status_code == 200
    until(client, bot.key, sid, answers=1)
    assert read(client, bot.key, sid).json()["approval"]["scope"] == "chat"
    later = datetime.now(timezone.utc) + timedelta(hours=25)
    monkeypatch.setattr(chat_operate, "_now", lambda: later)
    expired = read(client, bot.key, sid).json()
    assert expired["approval"] == {"scope": "message"}
    again = send(client, bot.key, sid, request_id="g-2").json()
    assert again["status"] == "pending_approval" and again["waiting"][0]["status"] == "pending_approval"


# ── 3. 사람의 화면 · 멈춤 · 지우기 ─────────────────────────────────────────
@needs_seed_roster
def test_the_owner_reads_the_chat_with_its_bot_fields_but_cannot_overwrite_or_delete_it_while_work_waits(hub, client, bot):
    sid = start(client, bot.key).json()["session_id"]
    doc = client.get(f"/api/chat/sessions/{sid}", headers=human()).json()
    assert doc["operator"]["id"] == BOT and doc["queue"][0]["approval"] == "pending" and doc["operated"]["status"] == "pending_approval"
    # 대화 문서의 통째 저장 라우트는 D651 3단계에 걷혔다 - 봇의 지시와 답을 덮을 문이 없다
    overwrite = client.put(f"/api/chat/sessions/{sid}", headers=human(), json={"messages": [{"role": "user", "text": "forged"}]})
    assert overwrite.status_code == 405
    assert on_disk(hub.root, sid)["messages"] == []
    busy = client.delete(f"/api/chat/sessions/{sid}", headers=human())
    assert busy.status_code == 409 and busy.json()["detail"] == OPERATED_BUSY
    stopped = client.post(f"/api/chat/sessions/{sid}/stop", headers=human(), json={"close": True})
    assert stopped.status_code == 200 and stopped.json()["closed"]["by"] == "owner"
    gone = client.delete(f"/api/chat/sessions/{sid}", headers=human())
    assert gone.status_code == 200


@needs_seed_roster
def test_the_bot_stops_its_chat_and_a_closed_chat_takes_no_more_instructions(hub, client, bot):
    sid = start(client, bot.key).json()["session_id"]
    send(client, bot.key, sid, request_id="s-2")
    stopped = client.post(f"/api/connections/{BOT}/chat/sessions/{sid}/stop", headers=with_key(bot.key), json={"close": True})
    assert stopped.status_code == 200, stopped.text
    body = stopped.json()
    assert body["status"] == "closed" and body["waiting"] == [] and body["closed"]["by"] == "connection"
    assert [m.get("status") for m in body["messages"] if m["role"] == "assistant"] == ["withdrawn", "withdrawn"]
    later = send(client, bot.key, sid, request_id="s-3")
    assert later.status_code == 409 and later.json()["detail"] == CLOSED
    again = client.post(f"/api/connections/{BOT}/chat/sessions/{sid}/stop", headers=with_key(bot.key), json={"close": True})
    assert again.status_code == 200 and again.json()["status"] == "closed"            # 몇 번을 불러도 같다


@needs_seed_roster
def test_an_instruction_the_owner_never_decides_expires_after_a_day(hub, client, bot, monkeypatch):
    sid = start(client, bot.key).json()["session_id"]
    later = datetime.now(timezone.utc) + timedelta(hours=25)
    monkeypatch.setattr(chat_operate, "_now", lambda: later)
    doc = read(client, bot.key, sid).json()
    assert doc["status"] == "idle" and doc["waiting"] == []
    assert doc["messages"][-1]["status"] == "withdrawn" and "expired" in doc["messages"][-1]["text"]


@needs_seed_roster
def test_a_turn_left_running_by_a_restart_is_closed_as_interrupted_when_someone_reads_the_chat(hub, client, bot):
    sid = start(client, bot.key).json()["session_id"]

    def strand(doc):
        head, *rest = doc["queue"]
        doc["queue"], doc["running"] = rest, {**head, "approval": "approved", "started_at": doc["created_at"], "run_id": "deadbeef0000"}
        return doc

    sessions.update_doc(sid, strand)
    deadline = time.monotonic() + WAIT
    while True:
        doc = read(client, bot.key, sid).json()
        if doc["status"] == "idle":
            break
        assert time.monotonic() < deadline, doc
        time.sleep(0.05)
    assert doc["messages"][-1]["status"] == "interrupted" and "Nabla restarted" in doc["messages"][-1]["text"]


@needs_seed_roster
def test_a_local_connection_can_operate_chats_too_and_the_driver_rechecks_the_connection_before_each_turn(hub, client):
    bot_connection(LOCAL, kind="local")
    key = issue(client, LOCAL)
    body = start(client, key, conn_id=LOCAL).json()
    sid = body["session_id"]
    assert body["status"] == "pending_approval"
    # 사람이 그 사이 에이전트를 허용 목록에서 뺐다 - 승인해도 그 차례는 돌지 않고 까닭과 함께 끝난다
    doc = tasks.get_connection(LOCAL)
    tasks.put_connection(LOCAL, {**{k: doc[k] for k in ("kind", "service", "can")}, "allow": {**doc["allow"], "agents": ["codex"]}})
    assert approve(client, sid, body["waiting"][0]["id"], person(client)).status_code == 200
    deadline = time.monotonic() + WAIT
    while True:
        done = read(client, key, sid, conn_id=LOCAL).json()
        if done["status"] == "idle" and done["messages"]:
            break
        assert time.monotonic() < deadline, done
        time.sleep(0.05)
    assert done["messages"][-1]["status"] == "failed" and "no longer enabled" in done["messages"][-1]["text"]


@needs_seed_roster
def test_the_bot_view_pages_the_transcript_with_after(hub, client, bot):
    body = start(client, bot.key).json()
    sid = body["session_id"]
    approve(client, sid, body["waiting"][0]["id"], person(client), scope="chat")
    until(client, bot.key, sid, answers=1)
    send(client, bot.key, sid, request_id="p-2")
    until(client, bot.key, sid, answers=2)
    head = read(client, bot.key, sid, after=0).json()
    assert head["next_after"] == 4 and head["has_more"] is False and len(head["messages"]) == 4
    tail = read(client, bot.key, sid, after=2).json()
    assert [m["role"] for m in tail["messages"]] == ["user", "assistant"] and tail["messages"][0]["request_id"] == "p-2"
    bad = read(client, bot.key, sid, after=-1)
    assert bad.status_code == 400


# ── MCP 감사(D594) ──────────────────────────────────────────────────────────────────────────
def _ledger_lines(root, *, wait_for: str | None = None) -> list[dict]:
    from backend import audit

    # 대화 정산 뒤 다른 스레드가 감사 사건을 낸다. flush는 이미 큐에 들어간 것만 기다리므로 필요한 사건이 실제로 들어올 때까지 본다.
    deadline = time.monotonic() + WAIT
    while True:
        assert audit.flush()
        rows = [json.loads(line) for path in sorted((root / "audit").glob("*.jsonl")) for line in path.read_bytes().splitlines()]
        if wait_for is None or any(row["kind"] == wait_for for row in rows):
            return rows
        assert time.monotonic() < deadline, (wait_for, rows)
        time.sleep(0.01)


ORIGIN = {"via": "mcp", "connection": BOT, "name": "Grok Bot", "service": "grok-bot"}


@needs_seed_roster
def test_a_bot_chats_rows_and_what_its_agent_did_in_the_turn_carry_the_mcp_origin(hub, client, bot):
    """봇 대화의 행(시작 · 끝 · 멈춤)과 차례 안에서 에이전트가 한 일(러너의 run · 턴 · 세션 행)에 `origin.via=mcp` 와 조작한 연결이 선다. 사람의 결정에는 출처가 없다."""
    body = start(client, bot.key).json()
    sid = body["session_id"]
    chat_operate.decide(sid, body["waiting"][0]["id"], approve=True)      # 사람의 승인 - 라우트의 브라우저 세션 검사는 위의 시험이 잰다. 여기서는 원장을 본다
    until(client, bot.key, sid, answers=1)
    run_id = on_disk(hub.root, sid)["messages"][1]["run_id"]
    stopped = client.post(f"/api/connections/{BOT}/chat/sessions/{sid}/stop", headers=with_key(bot.key), json={"close": True})
    assert stopped.status_code == 200, stopped.text
    lines = _ledger_lines(hub.root, wait_for="chat_operate_answered")

    def only(kind):
        found = [row for row in lines if row["kind"] == kind]
        assert len(found) == 1, (kind, found)
        return found[0]

    started, approved, answered, closed = (only(kind) for kind in ("chat_operate_started", "chat_operate_approved",
                                                                    "chat_operate_answered", "chat_operate_stopped"))
    assert started["origin"] == ORIGIN and started["connection"] == BOT and started["task_id"] == f"chat:{sid}"
    assert "origin" not in approved and approved["connection"] == BOT and approved["task_id"] == f"chat:{sid}"
    assert answered["origin"] == ORIGIN and answered["actor"] == {"type": "agent", "id": AGENT} and answered["run_id"] == run_id
    assert json.loads(answered["detail"])["status"] == "answered" and answered["task_id"] == f"chat:{sid}"
    assert closed["origin"] == ORIGIN and closed["actor"] == {"type": "connection", "id": BOT}
    # 차례 안에서 에이전트가 한 일 - 러너가 쓴 행 전부가 그 연결의 MCP 조작으로 선다
    turn = [row for row in lines if row.get("run_id") == run_id and row.get("schema") == 2]
    assert {"run_start", "node_start", "node_end", "run_end"} <= {row["kind"] for row in turn}
    assert [(row["kind"], row.get("origin")) for row in turn if row.get("origin") != ORIGIN] == []
    assert all(row.get("connection") == BOT and row.get("task_id") == f"chat:{sid}" for row in turn if row.get("node"))


@needs_seed_roster
def test_a_turn_that_never_starts_still_leaves_an_answer_line_with_the_mcp_origin(hub, client, bot):
    body = start(client, bot.key).json()
    sid = body["session_id"]
    # 사람이 그 사이 에이전트를 허용 목록에서 뺐다 - 차례는 돌지 않고(run 이 없다) 그 끝이 원장에 선다
    doc = tasks.get_connection(BOT)
    tasks.put_connection(BOT, {**{k: doc[k] for k in ("kind", "service", "can")}, "allow": {**doc["allow"], "agents": ["codex"]}})
    chat_operate.decide(sid, body["waiting"][0]["id"], approve=True)
    deadline = time.monotonic() + WAIT
    while True:
        done = read(client, bot.key, sid).json()
        if done["status"] == "idle" and done["messages"]:
            break
        assert time.monotonic() < deadline, done
        time.sleep(0.05)
    answered = [row for row in _ledger_lines(hub.root, wait_for="chat_operate_answered") if row["kind"] == "chat_operate_answered"]
    assert len(answered) == 1 and answered[0]["origin"] == ORIGIN and "run_id" not in answered[0]
    assert json.loads(answered[0]["detail"])["status"] == "failed" and answered[0]["summary"] == "A bot's instruction ended: failed"


@pytest.fixture
def load(monkeypatch):
    """진짜 시작 문(D568)이 읽는 부하 - `can_start` 를 0 으로 두면 바쁜 PC 이고 올리면 자리가 난다."""
    reading = {"can_start": 0, "limited_by": ["cpu"], "cpu": {"logical": 16, "used_percent": 97.0}}
    monkeypatch.delenv("NABLA_LOAD_GATE")
    monkeypatch.setattr(system_load, "SAMPLE_INTERVAL_S", 0.05)
    monkeypatch.setattr(system_load.sampler, "latest", lambda max_age=system_load.FRESH_S: dict(reading))
    return reading


def refused_once(client, key: str, sid: str, turns: list) -> dict:
    """시작 문이 한 번 거절하고 지시가 큐로 돌아온 뒤의 대화."""
    deadline = time.monotonic() + WAIT
    while True:
        doc = read(client, key, sid).json()
        if turns and doc["status"] == "queued":
            return doc
        assert time.monotonic() < deadline, doc
        time.sleep(0.02)


@needs_seed_roster
def test_an_approved_instruction_waits_in_the_queue_while_the_computer_is_busy_and_then_runs(hub, client, bot, load):
    turns = spy_turns(client)
    body = start(client, bot.key).json()
    sid, item = body["session_id"], body["waiting"][0]["id"]
    assert approve(client, sid, item, person(client)).status_code == 200
    waiting = refused_once(client, bot.key, sid, turns)
    assert waiting["messages"] == [] and waiting["running"] is None                                # 버리지 않는다 - 답 줄이 없다
    assert [(w["id"], w["status"]) for w in waiting["waiting"]] == [(item, "queued")]
    assert waiting["note"].startswith("This computer's CPU is at 97%") and chat_operate.WAITING_FOR_ROOM in waiting["note"]        # 봇이 제 사람에게 왜 늦는지 말할 수 있다
    time.sleep(0.3)
    assert len(turns) == 1 and read(client, bot.key, sid).json()["status"] == "queued"             # 바쁜 동안 문을 두드리지 않는다
    load["can_start"] = 4
    done = until(client, bot.key, sid, answers=1)
    assert len(turns) == 2 and done["note"] == chat_operate.NOTE
    assert [(m["role"], m.get("status")) for m in done["messages"]] == [("user", None), ("assistant", None)]


@needs_seed_roster
def test_an_instruction_waiting_for_a_busy_computer_can_be_stopped_and_the_wait_has_a_limit(hub, client, bot, load, monkeypatch):
    turns = spy_turns(client)
    body = start(client, bot.key).json()
    sid = body["session_id"]
    assert approve(client, sid, body["waiting"][0]["id"], person(client), scope="chat").status_code == 200
    refused_once(client, bot.key, sid, turns)
    stopped = client.post(f"/api/connections/{BOT}/chat/sessions/{sid}/stop", headers=with_key(bot.key), json={})
    assert stopped.status_code == 200, stopped.text
    assert until(client, bot.key, sid, answers=1)["messages"][-1]["status"] == "withdrawn"
    monkeypatch.setattr(system_load, "ROOM_WAIT_S", 0.0)                                            # 기다릴 시간이 다 됐다 - 까닭을 달고 끝난다
    assert send(client, bot.key, sid, request_id="c-2").status_code == 200
    last = until(client, bot.key, sid, answers=2)["messages"][-1]
    assert (last["status"], last["text"]) == ("failed", chat_operate.PC_BUSY)


@needs("backend.mcp", "backend.task_delegation")
def test_the_bridge_lists_the_chat_tools_only_with_the_capability_and_starts_a_chat_with_honest_annotations(hub, client, bot):
    from backend.mcp import groups
    from backend.mcp.task_server import ToolSession
    from backend.task_delegation import TaskDelegation

    keys = hub.root.parent / "keys"
    keys.mkdir()
    (keys / "bot.key").write_bytes((bot.key + "\n").encode("ascii"))
    service = TaskDelegation("http://127.0.0.1:8000", connection=BOT, key_file=str(keys / "bot.key"), transport=client._transport)
    session = ToolSession(service)
    names = [tool.name for tool in asyncio.run(session.list_tools())]
    assert names[-7:] == ["chat_agents", "chat_start", "chat_send", "chat_get", "chat_list", "chat_stop", "chat_settle"]
    tools = {tool.name: tool for tool in groups.enabled_tools({"chat_operate": True}, "personal")}
    assert {n for n, t in tools.items() if t.annotations["readOnlyHint"]} == {"chat_agents", "chat_get", "chat_list"}
    assert tools["chat_stop"].annotations["destructiveHint"] is True
    assert tools["chat_settle"].annotations["destructiveHint"] is False and tools["chat_settle"].annotations["idempotentHint"] is True
    assert all(tools[n].annotations["openWorldHint"] for n in ("chat_start", "chat_send"))
    result = asyncio.run(session.call_tool("chat_start", {"request_id": "b-1", "agent_id": AGENT, "message": "Hello from the bridge"}))
    assert not result.is_error, result.text
    assert json.loads(result.text)["status"] == "pending_approval"
    bad = asyncio.run(session.call_tool("chat_start", {"request_id": "b-2", "agent_id": AGENT}))
    assert bad.is_error and json.loads(bad.text)["missing"] == ["message"]


# ── 4. 사람의 개입(D595) ──────────────────────────────────────────────────
OWNER_SESSION_ONLY = ("A message to a bot's chat can be sent only from a browser session in the Nabla web app, "
                      "not with the API token or a connection key")
HAND_BACK_SESSION_ONLY = ("A bot's chat can be handed back only from a browser session in the Nabla web app, "
                          "not with the API token or a connection key")
TAKEN_OVER = "The owner took over this chat. Ask the owner to hand it back"
TAKEN_OVER_TEXT = "The owner took over this chat."


def say(client, sid: str, headers: dict, *, request_id: str = "u-1", message: str = "Wait, check the tests first", **more):
    return client.post(f"/api/chat/sessions/{sid}/messages", headers=headers, json={"request_id": request_id, "message": message, **more})


def wait_status(client, key: str, sid: str, status: str, timeout: float = WAIT) -> dict:
    deadline = time.monotonic() + timeout
    while True:
        doc = read(client, key, sid, after=0).json()
        if doc["status"] == status:
            return doc
        assert time.monotonic() < deadline, doc
        time.sleep(0.05)


def wait_run_id(hub, sid: str, timeout: float = WAIT) -> str:
    """도는 차례에 run 이 붙을 때까지 기다린다 - 멈춤이 곧바로 그 run 을 멈추는 길을 잰다."""
    deadline = time.monotonic() + timeout
    while True:
        running = on_disk(hub.root, sid).get("running") or {}
        if running.get("run_id"):
            return running["run_id"]
        assert time.monotonic() < deadline, running
        time.sleep(0.05)


def start_running(client, hub, key: str, *, request_id: str = "c-1") -> str:
    """대화를 열고 사람이 승인해 첫 차례가 도는 중이 되게 한다(`NABLA_MOCK_DELAY` 가 길어야 한다)."""
    first = start(client, key, request_id=request_id).json()
    sid = first["session_id"]
    assert approve(client, sid, first["waiting"][0]["id"], person(client)).status_code == 200
    wait_status(client, key, sid, "running")
    wait_run_id(hub, sid)
    return sid


@needs_seed_roster
def test_the_owner_message_needs_a_browser_session_and_runs_without_approval_ahead_of_the_bots_waiting_instruction(hub, client, bot):
    seen = spy_turns(client)
    sid = start(client, bot.key).json()["session_id"]
    refused = say(client, sid, human())
    assert refused.status_code == 403 and refused.json()["needs"] == "session" and refused.json()["detail"] == OWNER_SESSION_ONLY
    keyed = say(client, sid, with_key(bot.key))
    assert keyed.status_code == 403 and keyed.json() == {"detail": NOT_AN_ENDPOINT}
    assert seen == [] and [q["author"] for q in on_disk(hub.root, sid)["queue"]] == ["conn:grok-bot"]

    sent = say(client, sid, person(client))
    assert sent.status_code == 200, sent.text
    assert sent.json()["created"] is True and sent.json()["stopped_run"] is False
    # 봇의 첫 지시는 아직 사람의 승인을 기다리고, 사람의 지시는 승인 없이 먼저 돈다
    doc = until(client, bot.key, sid, answers=1, status="pending_approval")
    question, answer = doc["messages"]
    assert question["from"] == "owner" and question["text"] == "Wait, check the tests first" and "request_id" not in question
    assert answer["role"] == "assistant" and answer.get("status") is None and answer["text"].strip()
    assert [w["request_id"] for w in doc["waiting"]] == ["c-1"] and doc["waiting"][0]["status"] == "pending_approval"
    assert doc["control"] == "bot" and doc["owner_turn"] is False
    assert len(seen) == 1 and seen[0]["kwargs"]["question"] == "Wait, check the tests first"
    req, kwargs = seen[0]["req"], seen[0]["kwargs"]
    assert (req.agent.id, req.agent.harness_mode, req.agent.transport, req.agent.mcp, req.source) == (AGENT, "isolated", "headless", [], "chat")
    assert kwargs["session_id"] == sid and kwargs["run_branch"] is False and kwargs["origin"]["connection"] == BOT
    stored = on_disk(hub.root, sid)
    assert stored["messages"][0]["author"] == "owner" and stored["messages"][0]["id"] == stored["messages"][1]["reply_to"]
    assert [q["request_id"] for q in stored["queue"]] == ["c-1"]

    again = say(client, sid, person(client))                                  # 같은 키 · 같은 글은 처음 것이다
    assert again.status_code == 200 and again.json()["created"] is False
    changed = say(client, sid, person(client), message="Different words")
    assert changed.status_code == 409 and changed.json()["detail"] == REQUEST_REUSED
    assert say(client, sid, person(client), request_id="u-2", interrupt="yes").status_code == 400
    assert say(client, sid, person(client), request_id="u-3", message="   ").status_code == 400

    # 사람이 봇의 첫 지시를 승인하면 이어서 돈다 - 앞 대화에 사람의 질문이 이름 없이 실린다
    assert approve(client, sid, doc["waiting"][0]["id"], person(client)).status_code == 200
    final = until(client, bot.key, sid, answers=2)
    assert [m["from"] for m in final["messages"] if m["role"] == "user"] == ["owner", "you"]
    assert len(seen) == 2 and "사용자: Wait, check the tests first" in seen[1]["req"].query


@needs_seed_roster
def test_an_owner_message_waits_for_the_running_turn_by_default(hub, client, bot, monkeypatch):
    monkeypatch.setenv("NABLA_MOCK_DELAY", "2")
    sid = start_running(client, hub, bot.key)
    sent = say(client, sid, person(client), request_id="u-1", message="After this one, summarise the diff")
    assert sent.status_code == 200 and sent.json()["stopped_run"] is False
    mid = read(client, bot.key, sid).json()
    assert mid["status"] == "running" and mid["running"]["request_id"] == "c-1" and mid["owner_turn"] is True            # 도는 차례를 끊지 않았다
    final = until(client, bot.key, sid, answers=2)
    rows = [(m["role"], m.get("from"), m.get("status")) for m in final["messages"]]
    assert rows == [("user", "you", None), ("assistant", None, None), ("user", "owner", None), ("assistant", None, None)]


@pytest.fixture
def held_first_turn(monkeypatch):
    import threading
    from backend.executor.adapters.mock import MockAdapter

    entered = threading.Event()
    real_call = MockAdapter.call

    # run id 발급은 어댑터가 지연 환경변수를 읽기 전일 수 있다. 첫 호출을 실제로 붙잡아 중지하고, 다음 사람의 호출은 곧바로 끝낸다.
    async def hold_first(self, *args, **kwargs):
        if not entered.is_set():
            entered.set()
            await asyncio.Future()
        return await real_call(self, *args, **kwargs)

    monkeypatch.setattr(MockAdapter, "call", hold_first)
    return entered


@needs_seed_roster
def test_send_now_stops_the_running_turn_and_runs_the_owner_message_next_while_the_bots_other_instructions_keep_waiting(hub, client, bot, held_first_turn):
    sid = start_running(client, hub, bot.key)
    assert held_first_turn.wait(WAIT)
    queued = send(client, bot.key, sid, request_id="c-2")
    assert queued.status_code == 200 and queued.json()["status"] == "running"
    started = time.monotonic()
    sent = say(client, sid, person(client), request_id="u-1", message="Drop that and do this instead", interrupt=True)
    assert sent.status_code == 200 and sent.json()["stopped_run"] is True, sent.text
    final = until(client, bot.key, sid, answers=2, status="pending_approval", timeout=15)
    assert time.monotonic() - started < 15
    rows = [(m["role"], m.get("from"), m.get("status")) for m in final["messages"]]
    assert rows == [("user", "you", None), ("assistant", None, "stopped"), ("user", "owner", None), ("assistant", None, None)]
    assert final["messages"][1]["text"].strip() and final["messages"][1]["text"] != "Stopped."                        # 사람이 끊었다는 까닭이 남는다
    assert [w["request_id"] for w in final["waiting"]] == ["c-2"] and final["waiting"][0]["status"] == "pending_approval"   # 봇의 둘째 지시는 그대로 기다린다
    # 멈춘 지시는 큐에 다시 들어가지 않는다 - 봇은 stopped 를 읽고 필요하면 다시 보낸다
    assert on_disk(hub.root, sid)["running"] is None and [q["request_id"] for q in on_disk(hub.root, sid)["queue"]] == ["c-2"]


@needs_seed_roster
def test_the_bots_own_stop_leaves_the_owners_lines_alone(hub, client, bot, held_first_turn):
    sid = start_running(client, hub, bot.key)
    assert held_first_turn.wait(WAIT)
    assert say(client, sid, person(client), request_id="u-1", message="Then check the logs").status_code == 200
    stopped = client.post(f"/api/connections/{BOT}/chat/sessions/{sid}/stop", headers=with_key(bot.key), json={})
    assert stopped.status_code == 200 and stopped.json()["stopped_run"] is True, stopped.text
    final = until(client, bot.key, sid, answers=2, timeout=15)
    rows = [(m["role"], m.get("from"), m.get("status")) for m in final["messages"]]
    assert rows == [("user", "you", None), ("assistant", None, "stopped"), ("user", "owner", None), ("assistant", None, None)]      # 봇의 멈춤은 사람의 줄을 거두지 않는다


@needs_seed_roster
def test_take_over_withdraws_the_bots_instructions_blocks_new_ones_and_only_a_session_hands_the_chat_back(hub, client, bot):
    first = start(client, bot.key).json()
    sid = first["session_id"]
    assert len(send(client, bot.key, sid, request_id="c-2").json()["waiting"]) == 2
    taken = client.post(f"/api/chat/sessions/{sid}/takeover", headers=human())             # 토큰도 된다 - 봇을 줄이는 쪽이다
    assert taken.status_code == 200, taken.text
    assert taken.json()["control"]["by"] == "owner" and taken.json()["queue"] == [] and taken.json()["operated"]["control"]["by"] == "owner"
    assert client.get(f"/api/chat/sessions/{sid}", headers=human()).json()["operated"]["control"]["by"] == "owner"
    doc = read(client, bot.key, sid, after=0).json()
    assert doc["control"] == "owner" and doc["waiting"] == [] and doc["status"] == "idle"
    assert [(m.get("status"), m["text"]) for m in doc["messages"] if m["role"] == "assistant"] == [("withdrawn", TAKEN_OVER_TEXT)] * 2
    assert client.post(f"/api/chat/sessions/{sid}/takeover", headers=human()).status_code == 200                # 몇 번을 눌러도 같다

    blocked = send(client, bot.key, sid, request_id="c-3")
    assert blocked.status_code == 409 and blocked.json()["detail"] == TAKEN_OVER
    close = client.post(f"/api/connections/{BOT}/chat/sessions/{sid}/stop", headers=with_key(bot.key), json={"close": True})
    assert close.status_code == 409 and close.json()["detail"] == TAKEN_OVER                               # 넘겨받은 대화를 봇이 닫지 못한다
    assert client.post(f"/api/connections/{BOT}/chat/sessions/{sid}/stop", headers=with_key(bot.key), json={}).status_code == 200
    assert read(client, bot.key, sid).status_code == 200                                                    # 읽기는 된다

    said = say(client, sid, person(client), request_id="u-1", message="I will take it from here")           # 사람은 계속 말한다
    assert said.status_code == 200, said.text
    until(client, bot.key, sid, answers=3)

    no_token = client.post(f"/api/chat/sessions/{sid}/release", headers=human())
    assert no_token.status_code == 403 and no_token.json()["needs"] == "session" and no_token.json()["detail"] == HAND_BACK_SESSION_ONLY
    no_key = client.post(f"/api/chat/sessions/{sid}/release", headers=with_key(bot.key))
    assert no_key.status_code == 403 and no_key.json() == {"detail": NOT_AN_ENDPOINT}
    assert read(client, bot.key, sid).json()["control"] == "owner"
    back = client.post(f"/api/chat/sessions/{sid}/release", headers=person(client))
    assert back.status_code == 200 and back.json().get("control") is None and back.json()["operated"]["control"] is None
    assert client.post(f"/api/chat/sessions/{sid}/release", headers=person(client)).status_code == 200      # 몇 번을 눌러도 같다
    again = send(client, bot.key, sid, request_id="c-4")
    assert again.status_code == 200 and again.json()["status"] == "pending_approval" and again.json()["control"] == "bot"


@needs_seed_roster
def test_take_over_also_withdraws_a_whole_chat_approval_so_handing_back_starts_with_approvals_again(hub, client, bot):
    first = start(client, bot.key).json()
    sid = first["session_id"]
    assert approve(client, sid, first["waiting"][0]["id"], person(client), scope="chat").status_code == 200
    until(client, bot.key, sid, answers=1)
    assert on_disk(hub.root, sid)["grant"] is not None
    assert client.post(f"/api/chat/sessions/{sid}/takeover", headers=person(client)).status_code == 200
    assert on_disk(hub.root, sid)["grant"] is None
    assert client.post(f"/api/chat/sessions/{sid}/release", headers=person(client)).status_code == 200
    later = send(client, bot.key, sid, request_id="c-2").json()
    assert later["status"] == "pending_approval" and later["approval"] == {"scope": "message"}


@needs_seed_roster
def test_a_closed_chat_takes_no_owner_message_and_cannot_be_taken_over_but_a_missing_one_is_a_404(hub, client, bot):
    sid = start(client, bot.key).json()["session_id"]
    assert client.post(f"/api/chat/sessions/{sid}/stop", headers=human(), json={"close": True}).status_code == 200
    closed = say(client, sid, person(client))
    assert closed.status_code == 409 and closed.json()["detail"] == CLOSED
    assert client.post(f"/api/chat/sessions/{sid}/takeover", headers=human()).status_code == 409
    missing = "mcp-" + "f" * 20
    assert say(client, missing, person(client)).status_code == 404
    assert client.post(f"/api/chat/sessions/{missing}/takeover", headers=human()).status_code == 404
    assert client.post(f"/api/chat/sessions/{missing}/release", headers=person(client)).status_code == 404
    sessions.save_doc({"id": "plain-chat", "messages": [{"role": "user", "text": "hi"}]})               # 사람의 옛 대화 - 봇 대화가 아니다
    assert say(client, "plain-chat", person(client)).status_code == 404                                  # 봇 대화가 아닌 대화에는 닿지 않는다


# ── 화자 신원(D593) - 연결 하나를 나눠 쓰는 봇이 저마다의 이름 · 그림으로 선다 ─────────────────────────────────
@needs_seed_roster
def test_bots_sharing_one_connection_each_show_their_own_name_and_picture_and_the_list_carries_each_picture_once(hub, client, bot):
    """Grok Bot 의 연결 · 열쇠 하나를 Nablanous PM 과 Marlow PM 이 나눠 쓴다 - 대화마다 그 봇의 이름 · 그림이 서고, 그림은 목록 응답에 한 번씩만 간다."""
    nab, jay = pic.data_url(pic.png(rgb=(140, 90, 50))), pic.data_url(pic.png(rgb=(80, 120, 230)))
    a = start(client, bot.key, request_id="n-1", caller={"id": "nablanous-pm", "name": "Nablanous PM", "avatar": nab})
    assert a.status_code == 200, a.text
    b = start(client, bot.key, request_id="j-1", message="Plan the Marlow release", caller={"id": "marlow-pm", "name": "Marlow PM", "avatar": jay}).json()
    c = start(client, bot.key, request_id="n-2", message="Another chat from the same bot", caller={"id": "nablanous-pm"}).json()   # id 만 - 등록부의 이름 · 그림
    a = a.json()
    # 봇이 읽는 대화 - 제 신원(id · 이름, 그림은 돌려주지 않는다)
    assert a["waiting"][0]["caller"] == c["waiting"][0]["caller"] == {"id": "nablanous-pm", "name": "Nablanous PM"}
    assert b["waiting"][0]["caller"] == {"id": "marlow-pm", "name": "Marlow PM"}
    listed = client.get(f"/api/connections/{BOT}/chat/sessions", headers=with_key(bot.key)).json()["chats"]
    assert {row["caller"]["name"] for row in listed} == {"Nablanous PM", "Marlow PM"}
    # 사람의 Chat history - 줄마다 시작한 봇. 연결의 이름(사람이 정한다)은 그대로 `name` 이다
    rows = client.get("/api/chat/sessions", headers=human()).json()["sessions"]
    ops = {r["id"]: r["operator"] for r in rows}
    oa, ob, oc = ops[a["session_id"]], ops[b["session_id"]], ops[c["session_id"]]
    assert oa["name"] == ob["name"] == "Grok Bot"
    assert (oa["caller"]["name"], ob["caller"]["name"], oc["caller"]["name"]) == ("Nablanous PM", "Marlow PM", "Nablanous PM")
    assert oa["caller"]["avatar"] == oc["caller"]["avatar"] != ob["caller"]["avatar"]
    # 그림은 응답에서 그 그림을 처음 쓰는 줄에만 data: URL 로 간다(최신순 - 같은 봇의 앞 대화는 주소만)
    carried = [r["operator"]["caller"].get("avatar_url") for r in rows]
    assert sorted(u for u in carried if u) == sorted([nab, jay])
    # 찾기 결과도 같은 규칙이다 - 그 결과 안에서 처음 쓰는 줄이 그림을 싣는다
    found = client.get("/api/chat/sessions", headers=human(), params={"q": "Summarise"}).json()["sessions"]
    assert [r["operator"]["caller"].get("avatar_url") for r in found] == [nab]
    # 대화 하나 읽기 - 문서의 신원과 덧칸의 그림(주소 → data: URL)
    owner = client.get(f"/api/chat/sessions/{b['session_id']}", headers=human()).json()
    assert owner["operator"]["caller"]["name"] == owner["queue"][0]["caller"]["name"] == "Marlow PM"
    assert owner["operated"]["avatars"] == {owner["operator"]["caller"]["avatar"]: jay}
    # 디스크에는 그림마다 하나 - 내용 주소다
    assert sorted(p.stem for p in (hub.root / "inbox" / "avatars").iterdir()) == sorted(
        r["caller"]["avatar"].split(":", 1)[1] for r in (oa, ob))


@needs_seed_roster
def test_an_instruction_without_a_caller_speaks_as_the_bot_that_started_the_chat_and_a_named_one_as_itself(hub, client, bot):
    face = pic.data_url(pic.png())
    body = start(client, bot.key, caller={"id": "nablanous-pm", "name": "Nablanous PM", "avatar": face}).json()
    sid = body["session_id"]
    plain = send(client, bot.key, sid, request_id="c-2")                       # 신원 없이 - 이 대화를 시작한 봇을 잇는다
    assert plain.status_code == 200, plain.text
    named = client.post(f"/api/connections/{BOT}/chat/sessions/{sid}/messages", headers=with_key(bot.key),
                        json={"request_id": "c-3", "message": "Note from Marlow", "caller": {"name": "Marlow PM"}}).json()
    assert [w["caller"]["name"] for w in named["waiting"]] == ["Nablanous PM", "Nablanous PM", "Marlow PM"]
    # 거절된 지시도 대화록에 그 봇의 이름으로 남는다(거절은 토큰으로도 된다)
    rejected = client.post(f"/api/chat/sessions/{sid}/reject", headers=human(), json={"request_id": named["waiting"][2]["id"]})
    assert rejected.status_code == 200, rejected.text
    view = read(client, bot.key, sid, after=0).json()
    assert [(m["role"], m.get("caller", {}).get("name"), m.get("status")) for m in view["messages"]] == [
        ("user", "Marlow PM", None), ("assistant", None, "rejected")]
    stored = on_disk(hub.root, sid)
    assert stored["messages"][0]["caller"]["name"] == "Marlow PM" and stored["messages"][0]["author"] == "conn:grok-bot"
    assert [q["caller"]["name"] for q in stored["queue"]] == ["Nablanous PM", "Nablanous PM"]
    # 같은 request_id 의 재시도는 처음 신원 그대로다(신원을 바꿔 보내도 새 지시가 아니다)
    again = client.post(f"/api/connections/{BOT}/chat/sessions/{sid}/messages", headers=with_key(bot.key),
                        json={"request_id": "c-2", "message": "Then list the risks", "caller": {"name": "Beacon PM"}}).json()
    assert again["created"] is False and [w["caller"]["name"] for w in again["waiting"]] == ["Nablanous PM", "Nablanous PM"]


@needs_seed_roster
def test_a_wrong_caller_is_refused_with_a_fixable_message_and_starts_nothing(hub, client, bot):
    bot_connection(OTHER, name="dot")                       # 다른 연결의 봇 - 사람이 정한 이름이 `dot` 이다
    cases = [({"name": "You"}, "caller.name can't be a name Nabla uses for people or for itself"),
             ({"name": "DOT"}, "caller.name is the name of a bot on another connection. Pick your own name"),
             ({"name": "Spoof", "avatar": "https://example.invalid/face.png"}, "caller.avatar must be a data: URL of a PNG, JPEG or WebP picture"),
             ({"name": "Spoof", "avatar": pic.data_url(pic.png_head(4000, 4000))}, "at most 256 KB and 1024 pixels a side"),
             ({"id": "never-seen"}, "Nabla does not know this caller.id yet"),
             ("Nablanous PM", "caller holds id, name and avatar")]
    for n, (caller, hint) in enumerate(cases):
        refused = start(client, bot.key, request_id=f"bad-{n}", caller=caller)
        assert refused.status_code == 400 and hint in refused.json()["detail"], (caller, refused.text)
    assert client.get("/api/chat/sessions", headers=human()).json()["sessions"] == []
    assert not (hub.root / "inbox" / "avatars").exists()


@needs("backend.mcp", "backend.task_delegation")
def test_the_stdio_bridge_carries_the_clients_title_and_picture_from_initialize_and_an_argument_still_wins(hub, client, bot):
    from backend.mcp import jsonrpc_server
    from backend.mcp.task_server import ToolSession
    from backend.task_delegation import TaskDelegation

    keys = hub.root.parent / "keys"
    keys.mkdir()
    (keys / "bot.key").write_bytes((bot.key + "\n").encode("ascii"))
    session = ToolSession(TaskDelegation("http://127.0.0.1:8000", connection=BOT, key_file=str(keys / "bot.key"), transport=client._transport))
    face = pic.data_url(pic.png(rgb=(40, 160, 90)))

    def initialize(info: dict) -> dict:
        return jsonrpc_server.handle(session, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                               "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": info}})

    def call(arguments: dict) -> dict:
        result = asyncio.run(session.call_tool("chat_start", {"agent_id": AGENT, **arguments}))
        assert not result.is_error, result.text
        return json.loads(result.text)

    assert initialize({"name": "grok-bot", "title": "Beacon PM", "version": "3", "icons": [{"src": face, "mimeType": "image/png"}]})["result"]
    first = call({"request_id": "ci-1", "message": "From the bridge"})
    assert first["waiting"][0]["caller"]["name"] == "Beacon PM"
    owner = client.get(f"/api/chat/sessions/{first['session_id']}", headers=human()).json()
    assert list(owner["operated"]["avatars"].values()) == [face]
    # 인자가 이긴다
    assert call({"request_id": "ci-2", "message": "Named", "caller": {"name": "Marlow PM"}})["waiting"][0]["caller"]["name"] == "Marlow PM"
    # clientInfo 가 다른 연결의 봇 이름이면 버린다 - 호출은 실패하지 않고 연결의 이름으로 선다
    bot_connection(OTHER, name="dot")
    initialize({"name": "x", "version": "1", "title": "dot"})
    assert "caller" not in call({"request_id": "ci-3", "message": "Lenient"})["waiting"][0]
    # 스키마가 인자의 겉모양을 다리에서 먼저 거른다
    bad = asyncio.run(session.call_tool("chat_start", {"request_id": "ci-4", "agent_id": AGENT, "message": "x", "caller": {"name": "x", "email": "y"}}))
    assert bad.is_error and json.loads(bad.text)["field"] == "caller"


@needs_seed_roster
def test_the_face_service_follows_the_bots_personal_agent_even_when_the_connection_service_is_grok(hub, client):
    """이 PC 의 실제 Grok Bot 연결처럼 연결의 서비스가 `grok` 이고 개인 에이전트의 서비스가 `grok-bot` 이면, 목록 줄과 대화 하나 읽기가 `agent_service: grok-bot` 을 싣는다 -
    화면이 Agent Hub › Bots 카드와 같은 Grok Bot 얼굴을 고른다. 개인 에이전트가 없는 local 연결은 싣지 않는다."""
    tasks.put_connection("grok-live", {"kind": "personal", "service": "grok", "can": {"chat_operate": True}, "personal_assistant": False,
                                       "allow": {"agents": [AGENT], "workspace_roots": [], "max_permission": "plan"}})
    reports.put_agent("grok-live-pa", {"name": "Grok Bot", "service": "grok-bot", "connection": "grok-live",
                                       "duties": [{"id": "daily", "title": "Daily", "instructions": "Report daily.", "cadence": "P1D"}]}, now=T0)
    bot_connection(LOCAL, kind="local")
    grok_key, local_key = issue(client, "grok-live"), issue(client, LOCAL)
    grok = start(client, grok_key, conn_id="grok-live", request_id="g-1", caller={"name": "Beacon PM"}).json()
    local = start(client, local_key, conn_id=LOCAL, request_id="l-1").json()
    rows = {r["id"]: r for r in client.get("/api/chat/sessions", headers=human()).json()["sessions"]}
    assert rows[grok["session_id"]]["agent_service"] == "grok-bot" and rows[grok["session_id"]]["operator"]["service"] == "grok"
    assert "agent_service" not in rows[local["session_id"]]
    assert client.get(f"/api/chat/sessions/{grok['session_id']}", headers=human()).json()["operated"]["agent_service"] == "grok-bot"
    assert client.get(f"/api/chat/sessions/{local['session_id']}", headers=human()).json()["operated"]["agent_service"] is None


@needs_seed_roster
def test_chat_agents_exposes_description_and_chat_get_supports_wait_secs(hub, client, bot):
    """chat_agents 는 각 에이전트의 description 을 함께 돌려주고, chat_get 은 wait_secs(0..30) 를 검증·지원한다."""
    listed = client.get(f"/api/connections/{BOT}/chat/agents", headers=with_key(bot.key)).json()
    assert len(listed["agents"]) == 1 and "description" in listed["agents"][0]
    assert isinstance(listed["agents"][0]["description"], str)

    body = start(client, bot.key, request_id="w-1").json()
    sid = body["session_id"]
    # 잘못된 wait_secs 는 400 으로 거절한다
    for bad in ("-1", "31", "abc"):
        res = read(client, bot.key, sid, wait_secs=bad)
        assert res.status_code == 400 and "wait_secs" in res.json()["detail"], (bad, res.text)

    # 이미 완료된(idle) 대화에 wait_secs=2 를 주면 기다리지 않고 즉시 돌아온다
    assert approve(client, sid, body["waiting"][0]["id"], person(client)).status_code == 200
    until(client, bot.key, sid, answers=1)
    t0 = time.monotonic()
    immediate = read(client, bot.key, sid, after=0, wait_secs=2)
    elapsed = time.monotonic() - t0
    assert immediate.status_code == 200 and immediate.json()["status"] == "idle" and len(immediate.json()["messages"]) == 2
    assert elapsed < 1.5

    # 새 지시가 승인 대기(pending_approval) 중일 때 wait_secs=1 로 기다려도 타임아웃 뒤 정상 응답한다
    send(client, bot.key, sid, request_id="w-2", message="Second question")
    t1 = time.monotonic()
    waited = read(client, bot.key, sid, after=2, wait_secs=1)
    assert waited.status_code == 200 and waited.json()["status"] == "pending_approval"
    assert time.monotonic() - t1 >= 0.8


@needs("backend.mcp", "backend.task_delegation")
def test_chat_get_mcp_tool_forwards_wait_secs(hub, client, bot):
    from backend.mcp.task_server import ToolSession
    from backend.task_delegation import TaskDelegation

    keys = hub.root.parent / "keys"
    keys.mkdir()
    (keys / "bot.key").write_bytes((bot.key + "\n").encode("ascii"))
    service = TaskDelegation("http://127.0.0.1:8000", connection=BOT, key_file=str(keys / "bot.key"), transport=client._transport)
    session = ToolSession(service)
    tools = {tool.name: tool for tool in asyncio.run(session.list_tools())}
    assert "wait_secs" in tools["chat_get"].input_schema["properties"]

    started = json.loads(asyncio.run(session.call_tool("chat_start", {"request_id": "mw-1", "agent_id": AGENT, "message": "Hi"})).text)
    sid = started["session_id"]
    assert approve(client, sid, started["waiting"][0]["id"], person(client)).status_code == 200
    until(client, bot.key, sid, answers=1)
    got = asyncio.run(session.call_tool("chat_get", {"session_id": sid, "after": 0, "wait_secs": 2}))
    assert not got.is_error, got.text
    assert json.loads(got.text)["status"] == "idle"
