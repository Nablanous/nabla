"""재시도와 라운드 재진입은 이미 읽은 죽은 TUI를 교체 전에 닫는다."""
from __future__ import annotations

import asyncio

import pytest
from httpx import ASGITransport, AsyncClient

from backend import answer_source
from backend.executor import team_runner
from backend.main import create_app
from backend.terminal import idle
from backend.terminal import session as term

from _m2_helpers import make_runner, node, team
from _session_cleanup_helpers import finish_transcript, memory_terminal, terminal_registry  # noqa: F401


ROW = {"id": "fake", "name": "Fake TUI", "detect": "fake-tui", "launch": ["fake-tui"], "inject": "argv"}


@pytest.mark.parametrize("shape", ["retry-after-crash", "rounds-exit-after-answer"])
def test_replaced_dead_run_terminal_is_closed_before_replacement_and_after_run(
    tmp_path, terminal_registry, monkeypatch, shape,
):
    opened = []
    superseded_at_open = []

    def fake_open(_argv, **kwargs):
        superseded_at_open.extend(
            s.id for s in opened
            if s.node_id == kwargs.get("node_id") and terminal_registry.get(s.id) is s and not s.alive
        )
        session = memory_terminal(kwargs.pop("cwd"), terminal_registry, **kwargs)
        opened.append(session)
        return session

    async def tui(session, **_kwargs):
        if shape == "retry-after-crash" and len(opened) == 1:
            # 보이는 글 없이 죽은 첫 TUI는 같은 모델 재시도를 유발한다.
            session._emit("\x1b[2J")
            session._pty.live, session._pty.exitstatus = False, 1
            session._emit_exit(1)
            return "exited"
        if shape == "rounds-exit-after-answer":
            session._emit(f"answer from {session.node_id}\r\n")
            session._pty.live, session._pty.exitstatus = False, 0
            session._emit_exit(0)
            return "exited"
        session._emit("The answer is 42.\r\n")
        return "idle"

    monkeypatch.setattr(term, "open_session", fake_open)
    monkeypatch.setattr(idle, "wait_idle", tui)
    monkeypatch.setattr(answer_source, "spec_for", lambda *_a, **_k: None)
    monkeypatch.setattr(team_runner, "harness_row_for", lambda *_a: ROW)

    def pty_node(nid):
        return node(nid, transport="pty", harness_mode="inherit")

    if shape == "retry-after-crash":
        struct = team([pty_node("worker")], [], "worker", policy={"retry_per_node": 1})
    else:
        struct = team([pty_node("a"), pty_node("b")], [], "b",
                       groups=[{"id": "g", "nodes": ["a", "b"], "rounds": 2}])
    runner = make_runner(struct, tmp_path)
    result = asyncio.run(runner.run())
    assert result["status"] == "completed", result
    assert len(opened) == (2 if shape == "retry-after-crash" else 4)

    async def poll():
        async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test") as client:
            response = await client.get("/api/terminals")
            assert response.status_code == 200
            return response.json()["terminals"]

    listed = asyncio.run(poll())
    left = [s.id for s in opened if terminal_registry.get(s.id) is s]
    assert not left, f"dead run terminals survive the run end and the list call: {left}"
    assert not [t for t in listed if t.get("run_id") == runner.run_id]
    assert not superseded_at_open, f"dead run terminals survive until replacement: {superseded_at_open}"
    replaced = opened[:1] if shape == "retry-after-crash" else opened[:2]
    assert all(s.close_reason == "exited" for s in replaced)
    for index, session in enumerate(opened):
        finish_transcript(session)
        if shape == "rounds-exit-after-answer":
            expected = f"answer from {session.node_id}\r\n"
        else:
            expected = "\x1b[2J" if index == 0 else "The answer is 42.\r\n"
        assert session.transcript.read_bytes() == expected.encode()
        assert session.buffer() == ""
