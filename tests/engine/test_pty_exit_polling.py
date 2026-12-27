"""목록 폴링은 턴 도중 끝난 run PTY의 마지막 답과 오류를 지우지 않는다."""
from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from backend import answer_source
from backend.executor.adapters.base import is_no_retry_error
from backend.executor.sessions import PtySession
from backend.main import create_app
from backend.terminal import idle
from backend.terminal import session as term

from _session_cleanup_helpers import memory_terminal, terminal_registry  # noqa: F401


ROW = {"id": "fake", "name": "Fake TUI", "detect": "fake-tui", "launch": ["fake-tui"], "inject": "argv"}


@pytest.mark.parametrize("final_screen,code", [
    ("The answer is 42.\r\n", 0),
    ("API Error: 429 You've hit your usage limit\r\n", 1),
], ids=["answer", "usage-limit"])
async def test_exit_mid_turn_then_list_poll_keeps_the_final_screen(
    tmp_path, terminal_registry, monkeypatch, final_screen, code,
):
    def fake_open(_argv, **kwargs):
        return memory_terminal(kwargs.pop("cwd"), terminal_registry, **kwargs)

    async def exits_then_watch_polls(session, **_kwargs):
        session._emit(final_screen)
        session._pty.live, session._pty.exitstatus = False, code
        session._emit_exit(code)
        async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test") as client:
            assert (await client.get("/api/terminals")).status_code == 200
        return "exited"

    monkeypatch.setattr(term, "open_session", fake_open)
    monkeypatch.setattr(idle, "wait_idle", exits_then_watch_polls)
    monkeypatch.setattr(answer_source, "spec_for", lambda *_args, **_kwargs: None)
    wrapper = PtySession(ROW, run_id="r", node_id="worker")
    try:
        result = await wrapper.send("question", {"id": "worker"}, tmp_path)
        assert final_screen.strip() in (result.raw or "")
        assert final_screen.strip() in result.screen
        if code == 0:
            assert result.ok and "42" in result.text
        else:
            assert not result.ok and is_no_retry_error(result.error), result.error
        session = wrapper.session
        assert terminal_registry.get(session.id) is session
        assert session.buffer() == final_screen
    finally:
        wrapper.close()
    assert terminal_registry.get(session.id) is None and session.buffer() == ""
