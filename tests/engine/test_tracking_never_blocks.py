"""추적 장애는 결과 · 진행 이벤트 · Task 철회 · 터미널 입력과 회수를 바꾸지 않는다."""
from __future__ import annotations

import asyncio
import queue
import threading
from types import SimpleNamespace

import pytest

from backend import atomic_io, audit, roster, storage, tasks
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.executor import team_runner
from backend.terminal import session as terminal
from _m2_helpers import events_of, make_runner, node, team


@pytest.fixture(autouse=True)
def _no_real_tui(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("Tracking tests must not launch a real TUI")

    monkeypatch.setattr(team_runner, "PtySession", refuse)


class _Adapter(MockAdapter):
    async def call(self, *args, on_progress=None, **kwargs):
        if on_progress:
            on_progress({"kind": "tool", "tool": "read_file", "target": "fixture.py"})
            on_progress({"kind": "text", "text": "fixture answer"})
        return AdapterResult(text="fixture answer", duration=.125, tokens={"input": 11, "output": 7, "total": 18})


def _runner(root):
    return make_runner(team([node("worker", agent_ref="fixture-agent", transport="headless")], [], "worker"),
                       root / "runs", factory=_Adapter, mock_headless=True)


@pytest.mark.parametrize("failure", ["emitter", "invalid", "queue", "disk", "subscriber"])
async def test_telemetry_failure_preserves_runner_result_and_progress(tmp_path, monkeypatch, failure):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(roster, "get_agent", lambda ident: None)
    baseline_runner = _runner(tmp_path)
    baseline = await baseline_runner.run()
    assert audit.flush()
    subscriber_seen = threading.Event()
    unsubscribe = None

    def fail(*args, **kwargs):
        raise RuntimeError("fixture emitter failure")

    if failure == "emitter":
        monkeypatch.setattr(audit, "emit", fail)
    elif failure == "invalid":
        original = audit.emit

        def invalid(*args, **kwargs):
            kwargs["payload"] = {"unregistered_fixture_field": True}
            return original(*args, **kwargs)

        monkeypatch.setattr(audit, "emit", invalid)
    elif failure == "queue":
        def full(*args, **kwargs):
            raise queue.Full

        monkeypatch.setattr(audit, "_enqueue", full)
    elif failure == "disk":
        def unwritable(*args, **kwargs):
            raise OSError("fixture disk full")

        monkeypatch.setattr(atomic_io, "append_jsonl", unwritable)
    else:
        def subscriber(target, row):
            subscriber_seen.set()
            raise RuntimeError("fixture subscriber failure")

        unsubscribe = audit.subscribe(subscriber)
    try:
        runner = _runner(tmp_path)
        result = await runner.run()
        assert audit.flush()
        assert result["status"] == baseline["status"] == "completed"
        assert result["final_output"] == baseline["final_output"]
        assert result["call_executions"] == baseline["call_executions"]
        # run 의 벽시계만 별도로 잰다. 호출이 보고한 시간과 계량 · 결과는 위·아래에서 완전히 비교한다.
        assert {key: value for key, value in result["totals"].items() if key != "seconds"} == {
            key: value for key, value in baseline["totals"].items() if key != "seconds"}
        assert result["totals"]["seconds"] >= 0
        assert [(row["event"], row.get("node"), row.get("status")) for row in events_of(runner)] == [
            (row["event"], row.get("node"), row.get("status")) for row in events_of(baseline_runner)]
        if failure == "subscriber":
            assert await asyncio.to_thread(subscriber_seen.wait, 1)
    finally:
        if unsubscribe is not None:
            unsubscribe()


async def test_broken_emitter_does_not_block_task_withdrawal(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    task_id = "task_" + "3" * 32
    tasks._insert({"id": task_id, "status": "requested", "approval": {"state": "pending"},
                   "assignee": {"agent_id": "fixture-agent"}, "runs": [], "connection": "fixture-connection"})

    def fail(*args, **kwargs):
        raise OSError("fixture broken emitter")

    monkeypatch.setattr(audit, "emit", fail)
    service = tasks.TaskService(SimpleNamespace(view=lambda rid: None))
    response = await service.stop(task_id)
    assert response["action"] == response["task"]["status"] == "withdrawn"
    assert (await service.stop(task_id))["action"] == "none"


def test_broken_emitter_does_not_block_terminal_input_or_cleanup(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("fixture broken emitter")

    monkeypatch.setattr(audit, "emit", fail)
    pty = SimpleNamespace(live=True, written=[], pid=None)
    pty.isalive = lambda: pty.live
    pty.write = pty.written.append
    pty.terminate = lambda force=False: setattr(pty, "live", False)
    monkeypatch.setattr(terminal, "_spawn", lambda *args: pty)
    monkeypatch.setattr(terminal.TerminalSession, "_pump", lambda self: None)
    term = terminal.TerminalSession(["fixture-executable"], cwd=tmp_path / "cwd", env={},
                                    agent_id="fixture-agent", data_root=tmp_path).start()
    try:
        term.set_turn("start")
        written = term.write("fixture input")
        term.set_turn("stop")
        written.result(timeout=10)
        assert term.turn == "waiting" and term._pty.written == ["fixture input"]
    finally:
        term.close(wait=True)
    assert not term.alive and not term._pty.live


def test_terminal_tracking_metadata_failure_cannot_skip_state_or_cleanup(tmp_path, monkeypatch):
    pty = SimpleNamespace(live=True, pid=None)
    pty.isalive = lambda: pty.live
    pty.terminate = lambda force=False: setattr(pty, "live", False)
    monkeypatch.setattr(terminal, "_spawn", lambda *args: pty)
    monkeypatch.setattr(terminal.TerminalSession, "_pump", lambda self: None)

    def invalid_stamp(stamp):
        raise ValueError("fixture invalid tracking timestamp")

    monkeypatch.setattr(terminal.TerminalSession, "_tracking_stamp", staticmethod(invalid_stamp))
    term = terminal.TerminalSession(["fixture-executable"], cwd=tmp_path / "cwd", env={},
                                    agent_id="fixture-agent", data_root=tmp_path).start()
    term.set_turn("start")
    assert term.turn == "working"
    term._emit_exit(0)
    assert term.exit_note == "Finished" and term.exitstatus == 0
    term.close(wait=True)
    assert not term.alive and not pty.live
