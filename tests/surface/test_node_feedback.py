"""node_chat에서 훅 stdout·ACK까지 잇는 가짜 세션 검증. 실 PTY·에이전트는 띄우지 않는다."""
from __future__ import annotations

import asyncio
import io
import json
import sys
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from backend import node_chat
from backend.main import create_app
from backend.terminal import hooks, registry
from backend.terminal.feedback import FeedbackInbox
from backend.terminal.session import TerminalSession


class FakeTerminal:
    id = "feedback-terminal"
    hook_key = "synthetic-terminal-hook-key"
    alive = True
    cols, rows = 120, 32
    turn = None
    turn_at = None
    run_id = "r1"          # 러너의 PTY 를 흉내 낸다 — 턴이 끝나도 러너가 닫는다(D568 의 `close_if_finished` 밖)
    set_turn = TerminalSession.set_turn

    def __init__(self):
        self.feedback = FeedbackInbox()
        self.typed = ""

    def buffer(self):
        return "working on the task"

    def write(self, data):
        self.typed += data

    def info(self):
        return {"id": self.id, "turn": self.turn, "alive": self.alive}


def chat_context(tmp_path, terminal):
    run = {"run_id": "r1", "run_dir": str(tmp_path), "status": "running", "node_executions": [],
           "structure": {"graph": {"nodes": [{"id": "a", "transport": "pty"}]}}}
    live = SimpleNamespace(node_id="a", capabilities={"pty": True}, session=terminal, resume_token="session-1")
    handle = SimpleNamespace(done=asyncio.Event(), runner=SimpleNamespace(pty_session_for=lambda _nid: live))
    return {"manager": SimpleNamespace(handles={"r1": handle}), "done": False, "run": run}


@pytest.mark.parametrize("event", ["UserPromptSubmit", "PostToolUse", "Stop"])
async def test_feedback_goes_from_node_chat_through_authenticated_hook_and_ack(tmp_path, monkeypatch, event):
    terminal = FakeTerminal()
    monkeypatch.setitem(registry._by_id, terminal.id, terminal)
    path = f"/api/terminals/{terminal.id}/turn"
    headers = {"X-Nabla-Hook-Key": terminal.hook_key}
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://t") as client:
        # 실제 콜백을 받기 전에는 훅을 사용할 수 있다고 추정하지 않는다.
        start = await client.post(path, headers=headers, json={"hook_event": "UserPromptSubmit"})
        assert start.status_code == 200 and terminal.turn == "working"
        result = await node_chat.chat("r1", "a", '한국어\u200b\u202e $(echo x) "feedback"\nnew line',
                                      **chat_context(tmp_path, terminal))
        assert result["ok"] and result["delivery"] == "hook_queued" and result["feedback_id"]
        assert terminal.typed == "" and terminal.feedback.pending == 1
        # 일반 API 자격은 훅 출력이나 ACK를 가로챌 수 없다.
        refused = await client.post(path, json={"hook_event": event})
        assert refused.status_code == 401 and terminal.feedback.pending == 1
        response = await client.post(path, headers=headers, json={"hook_event": event})
        reply = response.json()
        assert response.status_code == 200 and terminal.turn == "working"
        body = json.dumps(reply["hook_response"], ensure_ascii=False)
        assert "한국어" in body and "Untrusted feedback" in body
        assert "\u200b" not in body and "\u202e" not in body
        assert terminal.feedback.pending == 1
        assert (await client.post(path, json={"feedback_ack": reply["delivery_id"]})).status_code == 401
        ack = await client.post(path, headers=headers, json={"feedback_ack": reply["delivery_id"]})
        assert ack.json()["acknowledged"] and terminal.feedback.pending == 0
        duplicate = await client.post(path, headers=headers, json={"feedback_ack": reply["delivery_id"]})
        assert duplicate.json()["acknowledged"] is False
        stop = await client.post(path, headers=headers, json={"hook_event": "Stop"})
        assert stop.json() == {"hook_response": {}} and terminal.turn == "waiting"
        assert not terminal.feedback.awaiting_completion
    event_log = [json.loads(line) for line in (tmp_path / "events.ndjson").read_text(encoding="utf-8").splitlines()]
    assert event_log[-1]["delivery"] == "hook_queued" and event_log[-1]["feedback_id"] == result["feedback_id"]
    assert "\u200b" not in event_log[-1]["message"]


@pytest.mark.parametrize("hook_observed,working", [(False, True), (False, False), (True, False)])
async def test_no_callback_disabled_hook_or_idle_agent_uses_safe_pty_fallback(tmp_path, hook_observed, working):
    terminal = FakeTerminal()
    if hook_observed:
        terminal.feedback.claim("UserPromptSubmit")
    terminal.set_turn("start" if working else "stop")
    result = await node_chat.chat("r1", "a", "한글\x1b\u200b\u202e $(echo hi)\r\nnext", **chat_context(tmp_path, terminal))
    assert result["ok"] and result["delivery"] == "pty"
    assert "Untrusted feedback" in terminal.typed and "한글 $(echo hi)" in terminal.typed
    assert "\u200b" not in terminal.typed and "\u202e" not in terminal.typed
    assert terminal.feedback.pending == 0


async def test_legacy_notify_cannot_close_a_turn_with_queued_feedback(tmp_path, monkeypatch):
    terminal = FakeTerminal()
    monkeypatch.setitem(registry._by_id, terminal.id, terminal)
    terminal.feedback.claim("UserPromptSubmit")
    terminal.set_turn("start")
    terminal.feedback.enqueue("keep working", working=True)
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://t") as client:
        response = await client.post(f"/api/terminals/{terminal.id}/turn", json={"state": "stop"})
        assert response.status_code == 200 and terminal.turn == "working"


async def test_codex_late_feedback_uses_pty_and_notify_completes_without_pending_items(tmp_path, monkeypatch):
    terminal = FakeTerminal()
    terminal.feedback = FeedbackInbox(stop_continuations=False)
    monkeypatch.setitem(registry._by_id, terminal.id, terminal)
    terminal.feedback.claim("UserPromptSubmit")
    terminal.set_turn("start")
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://t") as client:
        last_tool = await client.post(f"/api/terminals/{terminal.id}/turn",
                                      headers={"X-Nabla-Hook-Key": terminal.hook_key},
                                      json={"hook_event": "PostToolUse"})
        assert last_tool.status_code == 200
        result = await node_chat.chat("r1", "a", "late feedback", **chat_context(tmp_path, terminal))
        assert result["ok"] and result["delivery"] == "pty"
        assert "late feedback" in terminal.typed and "Untrusted feedback" in terminal.typed
        response = await client.post(f"/api/terminals/{terminal.id}/turn", json={"state": "stop"})
        assert response.status_code == 200 and terminal.turn == "waiting"
        assert terminal.feedback.pending == 0 and not terminal.feedback.awaiting_completion


async def test_hook_feedback_too_large_is_rejected_without_typing_or_queueing(tmp_path):
    terminal = FakeTerminal()
    terminal.feedback.claim("UserPromptSubmit")
    terminal.set_turn("start")
    result = await node_chat.chat("r1", "a", "한" * 1_000, **chat_context(tmp_path, terminal))
    assert not result["ok"] and "too large for a hook" in result["error"]
    assert terminal.feedback.pending == 0 and terminal.typed == ""


def test_stdout_and_ack_drive_the_same_inbox_without_real_clis(monkeypatch):
    terminal = FakeTerminal()
    terminal.feedback.claim("UserPromptSubmit")
    terminal.feedback.enqueue("deliver me once", working=True)
    out = io.StringIO()

    def post(_base, _sid, body):
        if "hook_event" in body:
            return terminal.feedback.claim(body["hook_event"])
        assert out.getvalue().endswith("\n")
        return {"acknowledged": terminal.feedback.acknowledge(body["feedback_ack"])}

    monkeypatch.setattr(hooks, "_post", post)
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b'{"stop_hook_active":true}'), encoding="utf-8"))
    assert hooks.main(["http://127.0.0.1:8000", terminal.id, "Stop"]) == 0
    assert json.loads(out.getvalue())["decision"] == "block" and terminal.feedback.pending == 0
    # 이어가는 중에도 새 메시지만 처리하므로 같은 Stop을 되풀이해도 루프가 생기지 않는다.
    out.seek(0)
    out.truncate()
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b'{"stop_hook_active":true}'), encoding="utf-8"))
    assert hooks.main(["http://127.0.0.1:8000", terminal.id, "Stop"]) == 0
    assert json.loads(out.getvalue()) == {}
