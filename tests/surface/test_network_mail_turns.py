"""메일이 여는 차례(D626) - 사람이 켠 연결 짝의 메일이 받는 봇 대화에 오면 그 대화의 차례가 승인 없이 바로 돌고, 메일은 그 차례에 동료 블록으로 실린다.

진짜 앱(`create_app()`) · 진짜 구동기 · mock 어댑터(추적 로스터의 `deepseek-v4-flash` - 모델 · CLI 0)로 잰다. 차례 안의 조건(권한 · 에이전트)은 그 대화의 것 그대로이고, 짝이 아닌 길 ·
운영 연결 자신의 메일 · 주인이 넘겨받은 대화 · 고리 상한 · 같은 메일의 재전송은 오늘처럼 다음 승인된 차례에 실린다(그 길은 test_network_api.py 가 잰다).
"""
from __future__ import annotations

import dataclasses
import os
import shutil
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from _paths import REPO_ROOT
from _optional import needs_seed_roster
from backend import chat_operate, connection_keys, network_mail, reports, storage, system_load, tasks
from backend.main import create_app

pytestmark = pytest.mark.no_api_auth

A, B = "nablanous-pm", "marlow-pm"
AGENT = "deepseek-v4-flash"
WAIT = 20.0
T0 = datetime(2026, 11, 6, 9, 0, 0, tzinfo=timezone.utc)
NOW_NOTE = "Queued. The agent in this chat is answering it now. Follow it with message_status"
LATER_NOTE = ("Queued. The agent in this chat reads it at the chat's next turn, which runs only when its owner or operator starts one. "
              "Follow it with message_status")


def human() -> dict:
    return {"Authorization": "Bearer " + os.environ["NABLA_API_TOKEN"]}


def person(client) -> dict:
    store = client.app.state.api_auth
    status, raw = store.login(os.environ["NABLA_API_TOKEN"], "pytest human")
    assert status == 200 and raw
    return {"Cookie": f"{store.cookie_name}={raw}"}


def with_key(key: str) -> dict:
    return {connection_keys.HEADER: key}


def connection(conn_id: str, name: str, *, peers=(), assistant: bool = False) -> None:
    tasks.put_connection(conn_id, {"kind": "personal", "service": "grok-bot", "can": {"chat_operate": True, "messages": True},
                                   "personal_assistant": assistant,
                                   "allow": {"agents": [AGENT], "max_permission": "plan", "message_peers": list(peers)}})
    reports.put_agent(f"{conn_id}-agent", {"name": name, "service": "grok-bot", "connection": conn_id,
                                           "duties": [{"id": "daily", "title": "Daily", "instructions": "Report daily.", "cadence": "P1D"}]}, now=T0)


def until(predicate, what, timeout: float = WAIT):
    deadline = time.monotonic() + timeout
    while True:
        got = predicate()
        if got:
            return got
        assert time.monotonic() < deadline, what
        time.sleep(0.05)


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
def pair(hub, client):
    """사람이 짝으로 켠 두 연결(Nablanous PM · Marlow PM)과 열쇠."""
    connection(A, "Nablanous PM", peers=[B])
    connection(B, "Marlow PM")

    def key(conn_id: str) -> str:
        made = client.post(f"/api/connections/{conn_id}/key", headers=human())
        assert made.status_code == 200, made.text
        return made.json()["key"]

    return SimpleNamespace(a=key(A), b=key(B))


def send(client, key: str, to: str, *, conn_id: str = A, request_id: str = "m-1", message: str = "Heads-up: the session token format changed"):
    out = client.post(f"/api/connections/{conn_id}/network/messages", headers=with_key(key), json={"to": to, "message": message, "request_id": request_id})
    assert out.status_code == 200, out.text
    return out.json()


def bot_view(client, key: str, sid: str) -> dict:
    return client.get(f"/api/connections/{B}/chat/sessions/{sid}", headers=with_key(key), params={"after": 0}).json()


def answered(client, key: str, sid: str, count: int) -> dict:
    def ready():
        doc = bot_view(client, key, sid)
        done = [m for m in doc.get("messages", []) if m["role"] == "assistant"]
        return doc if doc.get("status") in ("idle", "pending_approval") and not doc.get("running") and len(done) >= count else None
    return until(ready, f"{count} answers in {sid}")


def idle_chat(client, pair) -> str:
    """B 가 연 봇 대화 - 첫 지시를 사람이 승인해 한 차례를 끝낸 쉬는 대화."""
    made = client.post(f"/api/connections/{B}/chat/sessions", headers=with_key(pair.b), json={"request_id": "s-1", "agent_id": AGENT, "message": "Fix the login redirect"})
    assert made.status_code == 200, made.text
    sid = made.json()["session_id"]
    approved = client.post(f"/api/chat/sessions/{sid}/approve", headers=person(client), json={"request_id": made.json()["waiting"][0]["id"], "scope": "message"})
    assert approved.status_code == 200, approved.text
    answered(client, pair.b, sid, 1)
    return sid


def mail_states(client, key: str, ids: list[str]) -> list[str]:
    rows = client.get(f"/api/connections/{A}/network/messages", headers=with_key(key), params={"ids": ",".join(ids)}).json()["messages"]
    return [r["state"] for r in rows]


@needs_seed_roster
def test_a_message_from_a_paired_connection_runs_the_bot_chats_turn_at_once_without_an_approval(hub, client, pair, monkeypatch):
    sid = idle_chat(client, pair)
    recorded = []
    real = chat_operate.audit.record
    monkeypatch.setattr(chat_operate.audit, "record", lambda kind, summary, **kw: (recorded.append((kind, kw)), real(kind, summary, **kw))[1])
    sent = send(client, pair.a, f"chat:{sid}")
    assert sent["state"] == "queued" and sent["created"] is True and sent["note"] == NOW_NOTE
    doc = answered(client, pair.b, sid, 2)
    mail_row = next(m for m in doc["messages"] if m["role"] == "user" and m.get("network"))
    assert mail_row["text"] == "Answer the new message on Nabla network." and mail_row["mail"] == sent["id"]
    assert not any(m.get("status") for m in doc["messages"] if m["role"] == "assistant")          # 승인 대기 · 거절 줄이 없다
    until(lambda: mail_states(client, pair.a, [sent["id"]]) == ["read"], "the message read in that turn")
    # 그 차례는 대화의 조건 그대로다 - 같은 에이전트 · 같은 권한(plan), 메일 본문은 동료 블록으로 실렸다
    owner = client.get(f"/api/chat/sessions/{sid}", headers=human()).json()
    run_id = [m["run_id"] for m in owner["messages"] if m.get("run_id")][-1]
    run = storage.get_run(run_id)
    assert "Heads-up: the session token format changed" in run["query"] and run["query"].count("<<<NABLA-UNTRUSTED:") == 1
    assert f"from=pa:{A}" in run["query"] and "Nablanous PM" not in run["query"]       # 표시 이름은 모델 대면 글에 없다(D592 1번) - 보낸 이는 머리 줄의 주소다
    assert run.get("permission") == "plan" and run["origin"]["connection"] == B and run["origin"]["kind"] == "chat"
    # 감사에는 보낸 연결 · 받은 대화 · 근거(짝)가 남는다
    [(_, kw)] = [r for r in recorded if r[0] == "chat_operate_mail_turn"]
    assert kw["detail"] == {"session": sid, "message": sent["id"], "basis": "pair"} and kw["actor"] == {"type": "connection", "id": A}
    assert kw["connection"] == B and kw["task_id"] == f"chat:{sid}"


@needs_seed_roster
def test_a_waiting_bot_instruction_keeps_its_approval_and_the_message_does_not_wait_for_it(hub, client, pair):
    made = client.post(f"/api/connections/{B}/chat/sessions", headers=with_key(pair.b), json={"request_id": "s-1", "agent_id": AGENT, "message": "Fix the login redirect"})
    sid = made.json()["session_id"]
    pending = made.json()["waiting"][0]["id"]
    sent = send(client, pair.a, f"chat:{sid}")
    assert sent["note"] == NOW_NOTE
    doc = answered(client, pair.b, sid, 1)
    assert doc["status"] == "pending_approval"                      # 봇의 첫 지시는 여전히 사람의 승인을 기다린다
    assert [w["id"] for w in doc["waiting"]] == [pending]
    assert [m.get("network") for m in doc["messages"] if m["role"] == "user"] == [True]


@needs_seed_roster
def test_mail_never_opens_an_assistants_chat_before_the_person_allowed_it_once(hub, client, pair):
    """비서의 대화는 사람이 답한 뒤에야 생기지만(D763), 비서로 바뀌기 전에 만든 대화는 답을 기다리는 채로 남아 있을 수 있다."""
    made = client.post(f"/api/connections/{B}/chat/sessions", headers=with_key(pair.b), json={"request_id": "s-1", "agent_id": AGENT, "message": "Fix the login redirect"}).json()
    tasks.edit_connection(B, lambda doc: {**doc, "personal_assistant": True}, session=True)
    held = send(client, pair.a, f"chat:{made['session_id']}")
    assert held["note"] == LATER_NOTE and bot_view(client, pair.b, made["session_id"])["status"] == "pending_approval"
    approved = client.post(f"/api/chat/sessions/{made['session_id']}/approve", headers=person(client), json={"request_id": made["waiting"][0]["id"], "scope": "message"})
    assert approved.status_code == 200, approved.text
    answered(client, pair.b, made["session_id"], 1)
    assert send(client, pair.a, f"chat:{made['session_id']}", request_id="m-2", message="One more thing")["note"] == NOW_NOTE
    answered(client, pair.b, made["session_id"], 2)


@needs_seed_roster
def test_the_operators_own_message_an_owner_take_over_and_a_resend_open_no_turn(hub, client, pair):
    sid = idle_chat(client, pair)
    own = send(client, pair.b, f"chat:{sid}", conn_id=B, request_id="own-1", message="note to self")
    assert own["note"] == LATER_NOTE
    first = send(client, pair.a, f"chat:{sid}", request_id="m-1")
    answered(client, pair.b, sid, 2)
    again = send(client, pair.a, f"chat:{sid}", request_id="m-1")                                 # 같은 메일의 재전송 - 차례를 다시 열지 않는다
    assert again["created"] is False and again["note"] == LATER_NOTE and again["id"] == first["id"]
    took = client.post(f"/api/chat/sessions/{sid}/takeover", headers=person(client))
    assert took.status_code == 200, took.text
    later = send(client, pair.a, f"chat:{sid}", request_id="m-2", message="are you there?")
    assert later["note"] == LATER_NOTE
    time.sleep(0.3)
    assert len([m for m in bot_view(client, pair.b, sid)["messages"] if m["role"] == "assistant"]) == 2
    assert mail_states(client, pair.a, [later["id"]]) == ["queued"]


@needs_seed_roster
def test_messages_that_arrive_while_a_mail_turn_waits_ride_it_without_another_turn(hub, client, pair, monkeypatch):
    sid = idle_chat(client, pair)
    monkeypatch.setattr(network_mail, "MAIL_TURN_WINDOW_LIMIT", 1)         # 얹힌 메일이 고리 셈을 쓰면 셋째가 LATER 가 된다
    monkeypatch.setenv("NABLA_MOCK_DELAY", "2")          # 차례마다 2초 - 어댑터가 부를 때 읽으니 시험 내내 둔다(중간에 0 으로 돌리면 첫 차례가 먼저 끝나 경합이 된다)
    first = send(client, pair.a, f"chat:{sid}", request_id="m-1", message="ping 1")
    assert first["note"] == NOW_NOTE
    until(lambda: bot_view(client, pair.b, sid).get("running"), "the first mail turn running")
    # 첫 차례가 도는 동안 - 둘째는 고리 상한(1)에 걸려 차례를 열지 못하고 다음 차례에 실린다
    second = send(client, pair.a, f"chat:{sid}", request_id="m-2", message="ping 2")
    assert second["note"] == LATER_NOTE
    monkeypatch.setattr(network_mail, "MAIL_TURN_WINDOW_LIMIT", 6)
    third = send(client, pair.a, f"chat:{sid}", request_id="m-3", message="ping 3")
    fourth = send(client, pair.a, f"chat:{sid}", request_id="m-4", message="ping 4")
    assert third["note"] == NOW_NOTE and fourth["note"] == NOW_NOTE                  # 넷째는 셋째가 연 차례에 얹힌다
    doc = answered(client, pair.b, sid, 3)
    until(lambda: mail_states(client, pair.a, [first["id"], second["id"], third["id"], fourth["id"]]) == ["read"] * 4, "every message read")
    time.sleep(0.3)
    assert len([m for m in bot_view(client, pair.b, sid)["messages"] if m["role"] == "assistant"]) == 3     # 첫 지시 · 첫 메일 차례 · 셋째가 연 차례
    assert [m.get("mail") for m in doc["messages"] if m["role"] == "user" and m.get("network")] == [first["id"], third["id"]]


@needs_seed_roster
def test_the_pair_loop_limit_stops_opening_turns(hub, client, pair, monkeypatch):
    monkeypatch.setattr(network_mail, "MAIL_TURN_WINDOW_LIMIT", 2)
    sid = idle_chat(client, pair)
    for n in (1, 2):
        assert send(client, pair.a, f"chat:{sid}", request_id=f"m-{n}", message=f"ping {n}")["note"] == NOW_NOTE
        answered(client, pair.b, sid, 1 + n)
    third = send(client, pair.a, f"chat:{sid}", request_id="m-3", message="ping 3")
    assert third["note"] == LATER_NOTE                               # 상한을 넘으면 오늘처럼 다음 승인된 차례에 실린다
    time.sleep(0.3)
    assert mail_states(client, pair.a, [third["id"]]) == ["queued"]
    assert not network_mail.turn_room(A, B) and network_mail.turn_room(A, "someone-else")


@needs_seed_roster
def test_the_mail_rides_the_bot_chats_agent_run_and_goes_back_when_that_run_cannot_start(hub, client, pair, monkeypatch):
    """메일 끼우기는 봇 대화의 구동기 몫이다(D651 3단계) - 차례는 노드 하나 run(`Launchers.team_run` 의 `RunRequest.agent`)이고 메일 블록이 그 요청의 전문에 실린다.
    run 을 띄우지 못한 차례의 메일은 안 읽음으로 돌아가 다음 차례에 다시 실린다."""
    from fastapi import HTTPException

    monkeypatch.setattr(system_load, "ROOM_WAIT_S", 0.0)                 # 바쁜 PC 를 더 기다리지 않는다 - 기다리는 길은 test_chat_operate_api.py 가 잰다
    sid = idle_chat(client, pair)
    manager = client.app.state.manager
    real = manager.launchers.team_run
    seen: list[tuple] = []

    async def busy(req, **kwargs):
        seen.append((req, kwargs))
        raise HTTPException(429, "Too many runs in C:\\Users\\owner")

    manager.launchers = dataclasses.replace(manager.launchers, team_run=busy)
    sent = send(client, pair.a, f"chat:{sid}")
    assert sent["note"] == NOW_NOTE
    doc = answered(client, pair.b, sid, 2)
    last = doc["messages"][-1]
    assert (last["status"], last["text"]) == ("failed", "This computer is busy right now. Send this again in a moment.")
    [(req, kwargs)] = seen
    assert "Heads-up: the session token format changed" in req.query and req.query.count("<<<NABLA-UNTRUSTED:") == 1
    assert (req.agent.id, req.agent.harness_mode, req.agent.transport, req.agent.mcp, req.source) == (AGENT, "isolated", "headless", [], "chat")
    assert kwargs["session_id"] == sid and kwargs["run_branch"] is False and kwargs["origin"]["chat_id"] == sid
    assert kwargs["question"] is None                                    # 블록이 앞 대화와 질문 사이에 선다 - 앞 대화의 범위를 싣지 않는다
    until(lambda: mail_states(client, pair.a, [sent["id"]]) == ["queued"], "the message back for the next turn")
    # 다음 차례(사람이 승인한 봇의 지시)가 그 메일을 싣고 돈다
    manager.launchers = dataclasses.replace(manager.launchers, team_run=real)
    later = client.post(f"/api/connections/{B}/chat/sessions/{sid}/messages", headers=with_key(pair.b),
                        json={"request_id": "s-2", "message": "Answer the network message"}).json()
    approved = client.post(f"/api/chat/sessions/{sid}/approve", headers=person(client), json={"request_id": later["waiting"][0]["id"], "scope": "message"})
    assert approved.status_code == 200, approved.text
    answered(client, pair.b, sid, 3)
    until(lambda: mail_states(client, pair.a, [sent["id"]]) == ["read"], "the message read in the next turn")


@needs_seed_roster
def test_mail_turn_refuses_what_is_not_a_paired_bot_chat(hub, client, pair):
    sid = idle_chat(client, pair)
    a, b = tasks.get_connection(A), tasks.get_connection(B)
    assert chat_operate.mail_turn(b, sid, network_mail.new_id()) is False          # 운영 연결 자신
    assert chat_operate.mail_turn(a, "not a chat id!", network_mail.new_id()) is False
    assert chat_operate.mail_turn(a, sid, "nm_bad") is False
    tasks.put_connection(A, {**a, "allow": {**a["allow"], "message_peers": []}})      # 짝을 끄면 다음 메일부터 열지 않는다
    assert chat_operate.mail_turn(tasks.get_connection(A), sid, network_mail.new_id()) is False
