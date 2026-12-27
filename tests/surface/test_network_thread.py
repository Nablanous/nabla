"""두 에이전트 사이 대화(D628) — 봇 대화에 메일을 보낸 연결과 그 대화의 운영 연결 사이에 오간 메일을 두 방향으로 읽는 사람의 라우트
(`GET /api/chat/sessions/{sid}/network/thread?with=pa:<id>`)를 진짜 앱(`create_app()`) 위에서 잰다.

대화는 두 연결의 영수증(보낸 쪽 기록)에서 상대에게 보낸 것만 골라 받은 상자의 본문 · 상태로 짓는다 - 받는 쪽 자료만으로 짓지 않는다(D614 3번).
그래서 셋째 연결의 메일, 그 둘이 주인의 대화에 보낸 메일, 거절된 보내기는 그 대화에 서지 않는다. 읽기는 메일의 상태를 바꾸지 않는다.
"""
from __future__ import annotations

import os
import shutil
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from _paths import REPO_ROOT
from _optional import needs_seed_roster
from backend import agent_trust, chat_operate, connection_keys, network_mail, reports, sessions, tasks
from backend.main import create_app

pytestmark = pytest.mark.no_api_auth

A, B, C, D = "nablanous-pm", "marlow-pm", "beacon-pm", "spark-ops"
AGENT = "deepseek-v4-flash"
T0 = datetime(2026, 11, 6, 9, 0, 0, tzinfo=timezone.utc)
# 사용자에게 보이는 문장은 상수를 import 하지 않고 글자 그대로 적는다 - 문장이 바뀌면 이 시험이 알린다
NOT_BOT_CHAT = "Only a chat that a connection runs has a conversation between two agents"
WITH_HINT = "with is the address of a connection that messaged this chat, such as pa:<id>"
NOT_AN_ENDPOINT = "A connection key cannot use this endpoint"


def human() -> dict:
    return {"Authorization": "Bearer " + os.environ["NABLA_API_TOKEN"]}


def with_key(key: str) -> dict:
    return {connection_keys.HEADER: key}


def connection(conn_id: str, name: str, *, peers=()) -> None:
    tasks.put_connection(conn_id, {"kind": "personal", "service": "grok-bot", "can": {"chat_operate": True, "messages": True},
                                   "allow": {"agents": [AGENT], "max_permission": "plan", "message_peers": list(peers)}})
    reports.put_agent(f"{conn_id}-agent", {"name": name, "service": "grok-bot", "connection": conn_id,
                                           "duties": [{"id": "daily", "title": "Daily", "instructions": "Report daily.", "cadence": "P1D"}]}, now=T0)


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
def net(hub, client):
    """Marlow PM(B)이 운영하는 봇 대화 하나 - Nablanous PM(A)과 Beacon PM(C)이 둘 다 B 와 짝이고(A · C 는 서로 짝이 아니다), A 는 Spark Ops(D)와도 짝이다."""
    connection(A, "Nablanous PM", peers=[B, D])
    connection(B, "Marlow PM", peers=[C])
    connection(C, "Beacon PM")
    connection(D, "Spark Ops")

    def key(conn_id: str) -> str:
        made = client.post(f"/api/connections/{conn_id}/key", headers=human())
        assert made.status_code == 200, made.text
        return made.json()["key"]

    keys = SimpleNamespace(a=key(A), b=key(B), c=key(C))
    chat = {"request_id": "s-1", "agent_id": AGENT, "message": "Fix the login redirect", "title": "Login redirect"}
    asked = client.post(f"/api/connections/{B}/chat/sessions", headers=with_key(keys.b), json=chat)
    made = client.post(f"/api/connections/{B}/chat/sessions", headers=with_key(keys.b), json={**chat, "confirmation_id": asked.json()["confirmation_id"]})     # 사람이 그러라고 했다(D763)
    assert made.status_code == 200, made.text
    sid, deadline = made.json()["session_id"], time.monotonic() + 30
    while True:                                 # 첫 차례가 끝난 뒤에 메일을 보낸다 - 바쁜 PC 에서 늦게 뜬 첫 차례가 먼저 온 메일을 싣고 가면 상태가 저절로 바뀐다
        doc = client.get(f"/api/connections/{B}/chat/sessions/{sid}", headers=with_key(keys.b), params={"after": 0}).json()
        if doc.get("status") == "idle" and any(m["role"] == "assistant" for m in doc.get("messages", ())):
            return SimpleNamespace(keys=keys, sid=sid)
        assert time.monotonic() < deadline, doc
        time.sleep(0.05)


def send(client, key: str, conn_id: str, to: str, request_id: str, message: str, **more) -> dict:
    out = client.post(f"/api/connections/{conn_id}/network/messages", headers=with_key(key),
                      json={"to": to, "message": message, "request_id": request_id, **more})
    assert out.status_code == 200, out.text
    return out.json()


def thread(client, sid: str, with_addr, headers=None):
    params = {} if with_addr is None else {"with": with_addr}
    return client.get(f"/api/chat/sessions/{sid}/network/thread", headers=headers or human(), params=params)


@needs_seed_roster
def test_the_thread_holds_both_directions_between_the_sender_and_the_chats_operator_and_nothing_else(client, net, monkeypatch):
    # 짝의 메일이 여는 차례(D626)를 끈다 - 그 차례가 도는 동안에는 메일의 상태가 저절로 바뀌어 "읽기는 상태를 바꾸지 않는다" 를 잴 수 없다(부하에서 깨지던 시험)
    monkeypatch.setattr(chat_operate, "mail_turn", lambda *args, **kwargs: False)
    # 짝이 아닌 상대가 거절되는 길(D592)을 잰다 - 주인의 신뢰 정책(D741)이 켜져 있으면 같은 주인의 연결끼리는 짝 없이도 간다
    agent_trust.set_policy({"open_messages": False}, session=False)
    k, sid = net.keys, net.sid
    a1 = send(client, k.a, A, f"chat:{sid}", "a-1", "The session token format changed")
    a2 = send(client, k.a, A, f"pa:{B}", "a-2", "Ping me when the redirect fix lands")
    b1 = send(client, k.b, B, f"pa:{A}", "b-1", "Thanks, I will update the parser", reply_to=a1["id"])
    c1 = send(client, k.c, C, f"chat:{sid}", "c-1", "Unrelated note from Beacon")           # 셋째 연결 - A 와 B 사이 대화가 아니다
    refused = send(client, k.c, C, f"pa:{A}", "c-2", "Not paired")                          # 거절된 보내기 - 저장되지 않는다
    assert refused["state"] == "refused"
    a_to_d = send(client, k.a, A, f"pa:{D}", "a-3", "A note for Spark Ops")                 # 둘 중 하나가 다른 이에게 보낸 것은 빠진다
    b_to_c = send(client, k.b, B, f"pa:{C}", "b-2", "A note for Beacon")
    before = client.get(f"/api/chat/sessions/{sid}/network", headers=human()).json()

    got = thread(client, sid, f"pa:{A}")
    assert got.status_code == 200, got.text
    doc = got.json()
    assert doc["between"] == [{"address": f"pa:{A}", "name": "Nablanous PM"}, {"address": f"pa:{B}", "name": "Marlow PM"}]
    assert [m["id"] for m in doc["messages"]] == [a1["id"], a2["id"], b1["id"]] and doc["total"] == 3
    first, second, third = doc["messages"]
    assert (first["from"], first["from_name"], first["to"], first["to_kind"], first["to_title"]) == (f"pa:{A}", "Nablanous PM", f"chat:{sid}", "chat", "Login redirect")
    assert first["text"] == "The session token format changed" and first["state"] == "replied"
    assert (second["to"], second["to_kind"], second["state"]) == (f"pa:{B}", "inbox", "queued") and "to_title" not in second
    assert (third["from"], third["to"], third["reply_to"], third["thread_id"]) == (f"pa:{B}", f"pa:{A}", a1["id"], a1["thread_id"])
    assert not {c1["id"], a_to_d["id"], b_to_c["id"]} & {m["id"] for m in doc["messages"]}

    # 셋째 연결과의 대화는 따로다 - B 가 C 의 메일함에 보낸 것도 그 대화에 선다
    other = thread(client, sid, f"pa:{C}").json()
    assert [m["id"] for m in other["messages"]] == [c1["id"], b_to_c["id"]] and other["between"][0]["name"] == "Beacon PM"
    # 읽기는 상태를 바꾸지 않는다
    assert client.get(f"/api/chat/sessions/{sid}/network", headers=human()).json()["mail"] == before["mail"]


@needs_seed_roster
def test_the_thread_is_a_human_read_of_a_bot_chat_only(client, net):
    k, sid = net.keys, net.sid
    keyed = thread(client, sid, f"pa:{A}", headers=with_key(k.a))
    assert keyed.status_code == 403 and keyed.json() == {"detail": NOT_AN_ENDPOINT}         # 연결 열쇠는 사람의 라우트에 닿지 못한다
    for bad in (None, "", "chat:" + sid, f"pa:{B}", "pa:", "owner", "pa:Not An Id"):
        out = thread(client, sid, bad)
        assert out.status_code == 400 and out.json()["detail"] == WITH_HINT, (bad, out.text)
    assert thread(client, "20261106-215700-zz99", f"pa:{A}").status_code == 404
    assert thread(client, "not a chat id", f"pa:{A}").status_code == 404
    owner = "20261106-215700-ab12"
    sessions.save_doc({"id": owner, "title": "Owner's API work", "mode": "agent", "agent": AGENT, "messages": [{"role": "user", "text": "Plan the API"}]})
    out = thread(client, owner, f"pa:{A}")
    assert out.status_code == 400 and out.json()["detail"] == NOT_BOT_CHAT                    # 한쪽이 사람인 대화는 두 에이전트 사이 대화가 아니다


@needs_seed_roster
def test_a_quiet_pair_has_an_empty_thread_and_a_revoked_sender_keeps_its_history(client, net):
    k, sid = net.keys, net.sid
    empty = thread(client, sid, f"pa:{A}").json()
    assert empty["messages"] == [] and empty["total"] == 0
    sent = send(client, k.a, A, f"chat:{sid}", "a-1", "Before I go")
    assert client.post(f"/api/connections/{A}/revoke", headers=human()).status_code == 200
    kept = thread(client, sid, f"pa:{A}").json()
    assert [m["id"] for m in kept["messages"]] == [sent["id"]]


@needs_seed_roster
def test_the_thread_keeps_only_the_latest_messages(client, net, monkeypatch):
    monkeypatch.setattr(network_mail, "THREAD_MAX", 2)
    k, sid = net.keys, net.sid
    ids = [send(client, k.a, A, f"chat:{sid}", f"a-{n}", f"note {n}")["id"] for n in range(3)]
    doc = thread(client, sid, f"pa:{A}").json()
    assert [m["id"] for m in doc["messages"]] == ids[1:] and doc["total"] == 3
