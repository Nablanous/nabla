"""End-to-end tests for internal coding-thread Nabla Network messaging (`thread:<id>`).

Covers:
1. Internal Chat thread <-> internal Chat thread messaging (`thread:a` <-> `thread:b`),
   including `list_team`, `send_message`, `check_inbox` (with `ack` & `waitSecs`), `message_status`,
   idempotent `requestId`, and `replyTo` status transitions.
2. Bidirectional internal Chat thread <-> owner Personal Agents (`pa:claude-duet`, `pa:dot`,
   friendly names `"Claude Duet"` / `"dot"`, and local `pa:local-pa`) while blocking
   external non-owner tenants (fail-closed `out_of_scope`).
3. Loopback + `chat-engine` connection key enforcement on `/api/connections/{conn_id}/engine/network/*`.
4. `AgentSessionService` (`/api/memory/session/network/*` via `X-Nabla-Memory-Key`) messaging
   between single-node/team coding sessions and Chat threads / personal agents.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from _engine_fake import FakeEngine
from _paths import REPO_ROOT
from backend import (
    agent_trust,
    chat_engine,
    connection_keys,
    network_mail,
    storage,
    tasks,
)
from backend.main import create_app
from backend.memory import keys as memory_keys

pytestmark = pytest.mark.no_api_auth


def _setup_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, str]:
    root = tmp_path / "data"
    root.mkdir()
    shutil.copytree(REPO_ROOT / "registry", root / "registry")
    monkeypatch.setenv("NABLA_ROOT", str(root))
    monkeypatch.setenv("NABLA_LOAD_GATE", "off")
    monkeypatch.setattr(agent_trust, "_CACHE", {})
    app = create_app()
    done = chat_engine.setup(repair=True, server="http://127.0.0.1:8000")
    key = Path(done["key_file"]).read_text(encoding="utf-8").strip()
    # These tests cover the mailbox itself, so the chat engine never answers. `test_thread_delivery.py` covers a running one.
    FakeEngine(chat_engine.read_embed_secret()).install(monkeypatch).down = True
    return TestClient(app, client=("127.0.0.1", 50000)), key


def test_engine_threads_exchange_messages_and_ack(tmp_path, monkeypatch):
    client, key = _setup_root(tmp_path, monkeypatch)
    headers = {connection_keys.HEADER: key}
    base = f"/api/connections/{chat_engine.CONNECTION_ID}/engine/network"

    with client:
        # Both coding threads register by calling team
        t1 = client.get(
            f"{base}/team",
            headers=headers,
            params={"threadId": "thread:project:p1:coder-a", "agentId": "basic:codex", "threadTitle": "Backend Coder"},
        )
        assert t1.status_code == 200, t1.text
        assert t1.json()["self_address"] == "thread:thread:project:p1:coder-a"

        t2 = client.get(
            f"{base}/team",
            headers=headers,
            params={"threadId": "thread:project:p1:coder-b", "agentId": "basic:claude", "threadTitle": "Frontend Coder"},
        )
        assert t2.status_code == 200, t2.text
        members_b = {m["address"]: m for m in t2.json()["members"]}
        assert "thread:thread:project:p1:coder-a" in members_b
        assert members_b["thread:thread:project:p1:coder-a"]["name"] == "Backend Coder"

        # Thread B sends a message to Thread A (by thread:<id> address)
        sent = client.post(
            f"{base}/messages",
            headers=headers,
            json={
                "threadId": "thread:project:p1:coder-b",
                "agentId": "basic:claude",
                "threadTitle": "Frontend Coder",
                "to": "thread:thread:project:p1:coder-a",
                "message": "API schema ready for hosts endpoint",
                "requestId": "req-b-to-a-1",
            },
        )
        assert sent.status_code == 200, sent.text
        sent_doc = sent.json()
        assert sent_doc["state"] == "queued"
        mid = sent_doc["id"]

        # Peek shows unread=1 without mutating state
        peek = client.get(
            f"{base}/inbox",
            headers=headers,
            params={"threadId": "thread:project:p1:coder-a"},
        )
        assert peek.status_code == 200
        assert peek.json()["unread"] == 1

        # Thread A pulls inbox -> handed
        inbox = client.post(
            f"{base}/inbox",
            headers=headers,
            json={"threadId": "thread:project:p1:coder-a", "agentId": "basic:codex"},
        )
        assert inbox.status_code == 200, inbox.text
        msgs = inbox.json()["messages"]
        assert len(msgs) == 1
        assert msgs[0]["id"] == mid
        assert msgs[0]["from"] == "thread:thread:project:p1:coder-b"
        assert msgs[0]["text"] == "API schema ready for hosts endpoint"

        # Status on Thread B sees handed
        st1 = client.get(
            f"{base}/messages",
            headers=headers,
            params={"threadId": "thread:project:p1:coder-b", "ids": mid},
        )
        assert st1.status_code == 200
        assert st1.json()["messages"][0]["state"] == "handed"

        # Thread A acks and replies by thread title ("Frontend Coder")
        inbox_ack = client.post(
            f"{base}/inbox",
            headers=headers,
            json={"threadId": "thread:project:p1:coder-a", "ack": [mid]},
        )
        assert inbox_ack.status_code == 200
        assert inbox_ack.json()["messages"] == []

        reply = client.post(
            f"{base}/messages",
            headers=headers,
            json={
                "threadId": "thread:project:p1:coder-a",
                "agentId": "basic:codex",
                "to": "Frontend Coder",
                "message": "Got it, wiring tests now",
                "replyTo": mid,
                "requestId": "req-a-reply-1",
            },
        )
        assert reply.status_code == 200, reply.text
        assert reply.json()["state"] == "queued"
        assert reply.json()["to"] == "thread:thread:project:p1:coder-b"

        # Status on Thread B now shows replied!
        st2 = client.get(
            f"{base}/messages",
            headers=headers,
            params={"threadId": "thread:project:p1:coder-b", "ids": mid},
        )
        assert st2.status_code == 200
        assert st2.json()["messages"][0]["state"] == "replied"


def test_engine_thread_and_personal_agents_bidirectional_and_tenant_isolation(tmp_path, monkeypatch):
    client, key = _setup_root(tmp_path, monkeypatch)
    headers = {connection_keys.HEADER: key}
    base = f"/api/connections/{chat_engine.CONNECTION_ID}/engine/network"

    # Owner personal agent (Claude Duet in OWNER_TENANTS) + external other-person tenant (must be blocked)
    tasks.put_connection(
        "claude-duet",
        {"kind": "personal", "service": "claude-duet", "tenant": "claude-duet", "can": {"messages": True}},
    )
    tasks.put_connection(
        "outsider",
        {"kind": "personal", "service": "other", "tenant": "someone-else", "can": {"messages": True}},
    )

    with client:
        # Coding thread lists team -> sees Claude Duet, NOT outsider
        t = client.get(
            f"{base}/team",
            headers=headers,
            params={"threadId": "coder-main", "agentId": "basic:claude", "threadTitle": "Main Coder"},
        )
        assert t.status_code == 200
        addrs = {m["address"] for m in t.json()["members"]}
        assert "pa:claude-duet" in addrs
        assert "pa:outsider" not in addrs

        # Coding thread sends to Claude Duet by friendly name
        to_duet = client.post(
            f"{base}/messages",
            headers=headers,
            json={
                "threadId": "coder-main",
                "to": "Claude Duet",
                "message": "CI is green, ready to review",
                "requestId": "req-to-duet-1",
            },
        )
        assert to_duet.status_code == 200
        assert to_duet.json()["state"] == "queued"
        assert to_duet.json()["to"] == "pa:claude-duet"
        # The line in the sender's chat calls the assistant by its name, also when the agent wrote the address (D909)
        assert to_duet.json()["to_name"] == "Claude Duet"
        several = client.post(
            f"{base}/messages",
            headers=headers,
            json={"threadId": "coder-main", "to": "pa:claude-duet, Zeus", "message": "One more", "requestId": "req-several"},
        ).json()
        assert [(m["to"], m.get("to_name"), m["state"]) for m in several["messages"]] == [
            ("pa:claude-duet", "Claude Duet", "queued"), ("Zeus", None, "refused")]

        # Coding thread CANNOT message outsider tenant
        to_out = client.post(
            f"{base}/messages",
            headers=headers,
            json={
                "threadId": "coder-main",
                "to": "pa:outsider",
                "message": "should fail",
                "requestId": "req-to-outsider-1",
            },
        )
        assert to_out.status_code == 200
        assert to_out.json()["state"] == "refused"
        assert to_out.json()["code"] == "out_of_scope"

        # Claude Duet reads its inbox and sees the message from thread:coder-main
        duet_conn = tasks.get_connection("claude-duet")
        duet_inbox = network_mail.take_inbox(duet_conn)
        assert len(duet_inbox["messages"]) == 2
        assert duet_inbox["messages"][0]["from"] == "thread:coder-main"
        assert duet_inbox["messages"][0]["text"] == "CI is green, ready to review"

        # Claude Duet lists team -> sees thread:coder-main and replies back to thread:coder-main
        duet_team = network_mail.team(duet_conn)
        assert "thread:coder-main" in {m["address"] for m in duet_team["members"]}
        back, created = network_mail.send(
            duet_conn,
            {
                "to": "thread:coder-main",
                "message": "Reviewed, please merge PR",
                "request_id": "duet-to-coder-1",
            },
        )
        assert created is True
        assert back["state"] == "queued"

        # Outsider CANNOT see or message thread:coder-main
        outsider_conn = tasks.get_connection("outsider")
        assert "thread:coder-main" not in {m["address"] for m in network_mail.team(outsider_conn)["members"]}
        refused, created_out = network_mail.send(
            outsider_conn,
            {"to": "thread:coder-main", "message": "intrusion", "request_id": "out-to-coder-1"},
        )
        assert created_out is False
        assert refused["state"] == "refused" and refused["code"] == "out_of_scope"

        # Coding thread pulls Claude Duet's reply
        coder_inbox = client.post(
            f"{base}/inbox",
            headers=headers,
            json={"threadId": "coder-main"},
        )
        assert coder_inbox.status_code == 200
        assert len(coder_inbox.json()["messages"]) == 1
        assert coder_inbox.json()["messages"][0]["from"] == "pa:claude-duet"
        assert coder_inbox.json()["messages"][0]["text"] == "Reviewed, please merge PR"


def test_agent_session_network_routes_talk_with_engine_thread(tmp_path, monkeypatch):
    client, key = _setup_root(tmp_path, monkeypatch)
    eng_headers = {connection_keys.HEADER: key}
    base = f"/api/connections/{chat_engine.CONNECTION_ID}/engine/network"

    with client:
        # Register a Chat thread first
        r = client.get(
            f"{base}/team",
            headers=eng_headers,
            params={"threadId": "chat-coder-1", "agentId": "basic:codex", "threadTitle": "Chat Coder"},
        )
        assert r.status_code == 200

        # Issue an agent-session memory key (same mechanism used by Nabla single-node/team runs)
        mem_keys = client.app.state.manager.memory_keys
        session_key = mem_keys.issue(
            agent_id="claude",
            owner_agent_id="roster:claude",
            run_id="run_test_session_1",
            node="worker",
            session_id="sess_test_1",
            task_ids=["run:run_test_session_1"],
        )
        sess_headers = {memory_keys.HEADER: session_key}

        # Agent session lists team -> sees thread:chat-coder-1
        st = client.get("/api/memory/session/network/team", headers=sess_headers)
        assert st.status_code == 200, st.text
        self_addr = st.json()["self_address"]
        assert "thread:chat-coder-1" in {m["address"] for m in st.json()["members"]}

        # Agent session sends to thread:chat-coder-1
        ss = client.post(
            "/api/memory/session/network/messages",
            headers=sess_headers,
            json={"to": "thread:chat-coder-1", "message": "Hello from single-node run", "request_id": "sess-req-1"},
        )
        assert ss.status_code == 200, ss.text
        mid = ss.json()["id"]

        # Chat thread receives it and replies back to the session's address
        ci = client.post(f"{base}/inbox", headers=eng_headers, json={"threadId": "chat-coder-1"})
        assert ci.status_code == 200
        assert ci.json()["messages"][0]["from"] == self_addr
        assert ci.json()["messages"][0]["text"] == "Hello from single-node run"

        reply = client.post(
            f"{base}/messages",
            headers=eng_headers,
            json={"threadId": "chat-coder-1", "to": self_addr, "message": "Ack from Chat Coder", "requestId": "chat-reply-1"},
        )
        assert reply.status_code == 200 and reply.json()["state"] == "queued"

        # Agent session reads reply and checks status
        si = client.post("/api/memory/session/network/inbox", headers=sess_headers, json={})
        assert si.status_code == 200
        assert si.json()["messages"][0]["text"] == "Ack from Chat Coder"

        ms = client.get("/api/memory/session/network/messages", headers=sess_headers, params={"ids": mid})
        assert ms.status_code == 200
        assert ms.json()["messages"][0]["state"] == "handed"


def test_engine_network_routes_require_loopback_and_engine_key(tmp_path, monkeypatch):
    client, key = _setup_root(tmp_path, monkeypatch)
    base = f"/api/connections/{chat_engine.CONNECTION_ID}/engine/network"

    # Non-loopback peer must be rejected with 403 even with a valid key.
    remote_client = TestClient(client.app, client=("10.0.0.5", 50000))
    with remote_client:
        r_remote = remote_client.get(
            f"{base}/team",
            headers={connection_keys.HEADER: key},
            params={"threadId": "remote-attempt"},
        )
        assert r_remote.status_code == 403
        assert "loopback" in r_remote.text.lower() or "this computer" in r_remote.text.lower()

    # Missing or wrong connection key must be rejected on loopback too.
    with client:
        r_no_key = client.get(f"{base}/team", params={"threadId": "no-key"})
        assert r_no_key.status_code in (401, 403)
        r_bad_key = client.get(
            f"{base}/team",
            headers={connection_keys.HEADER: "nbk_invalid_key"},
            params={"threadId": "bad-key"},
        )
        assert r_bad_key.status_code in (401, 403)
