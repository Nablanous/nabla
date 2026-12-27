"""네 작성기의 상관 키 · span · 멱등성. 모델과 터미널 프로세스는 띄우지 않는다."""
from __future__ import annotations

import concurrent.futures
import json
import shutil
from types import SimpleNamespace

import pytest

from backend import audit, roster, session_state, sessions, storage, tasks
from backend.executor import team_runner
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.terminal import session as terminal
from _m2_helpers import events_of, make_runner, node, team


@pytest.fixture(autouse=True)
def _no_real_tui(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("Tracking tests must not launch a real TUI")

    monkeypatch.setattr(team_runner, "PtySession", refuse)


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(roster, "get_agent", lambda ident: None)
    team_runner._TRACKING_CHAT_TURNS.clear()
    yield tmp_path
    audit.flush()
    team_runner._TRACKING_CHAT_TURNS.clear()


def _rows(root):
    assert audit.flush()
    return [json.loads(line) for path in sorted((root / "audit").glob("*.jsonl"))
            for line in path.read_text(encoding="utf-8").splitlines()]


class _TrackingAdapter(MockAdapter):
    """모델 호출 없이 실제 실행 경로의 추적을 재며 mock 제외는 파리티 시험에서 따로 잰다."""


def _runner(root, **kwargs):
    return make_runner(team([node("worker", agent_ref="fixture-agent", transport="headless")], [], "worker"),
                       root / "runs", factory=_TrackingAdapter, mock_headless=True, **kwargs)


@pytest.mark.parametrize("call_status", ["ok", "error"])
async def test_saved_chat_run_keeps_its_link_after_handles_are_lost(isolated, call_status):
    class FinishedAdapter(MockAdapter):
        async def call(self, *args, **kwargs):
            return AdapterResult(text="Fixture answer" if call_status == "ok" else "", duration=0.01,
                                 ok=call_status == "ok", error="Fixture failure" if call_status == "error" else None)

    sessions.save_doc({"id": "restart-chat", "messages": [
        {"role": "assistant", "text": "Earlier successful answer", "run_id": "legacy-turn"},
    ]})
    runner = make_runner(team([node("worker", transport="headless")], [], "worker"),
                         isolated / "runs", factory=FinishedAdapter, mode="chat", mock_headless=True)
    runner.chat_session_id = "restart-chat"
    result = await runner.run()
    saved = json.loads((runner.run_dir / "run.json").read_text(encoding="utf-8"))
    assert result["status"] == ("completed" if call_status == "ok" else "failed")
    assert saved["chat_session_id"] == "restart-chat"
    assert sessions.load_doc("restart-chat")["messages"][-1]["run_id"] == "legacy-turn"

    # 새 핸들과 새 메시지 없이 실제 작성된 run.json 만으로 최신 턴을 다시 찾는다.
    row = session_state.snapshot(root=isolated)["sessions"]["chat:restart-chat"]
    assert row["state"] == ("Done" if call_status == "ok" else "Failed")
    assert row["since"] == saved["timestamp"]
    assert row["unread"] is True


async def test_runner_enriches_existing_facts_and_keeps_progress_vocabulary(isolated):
    runner = _runner(isolated)
    result = await runner.run()
    rows = _rows(isolated)
    assert result["status"] == "completed"
    starts = [row for row in rows if row["kind"] == "node_start"]
    ends = [row for row in rows if row["kind"] == "node_end"]
    assert len(starts) == len(ends) == 1
    start, end = starts[0], ends[0]
    assert start["schema"] == 2
    assert start["agent_id"] == "fixture-agent"
    assert start["task_id"] == f"run:{runner.run_id}"
    assert start["session_id"] == f"run:{runner.run_id}/worker"
    assert start["turn"] == end["turn"] == 1
    session = next(row for row in rows if row["kind"] == "session.started")
    assert start["payload"]["span_id"] == end["payload"]["span_id"]
    assert start["payload"]["parent_span_id"] == session["payload"]["span_id"]
    assert session["payload"]["parent_span_id"] == f"task:run:{runner.run_id}"
    assert end["payload"]["status"] == "ok"
    assert "turn.started" not in {row["kind"] for row in rows}
    assert not ({"session.started", "session.ended", "usage.sample", "turn.started", "turn.completed"}
                & {row["event"] for row in events_of(runner)})
    assert not {"session_id", "span_id", "turn"} & set(result["node_executions"][0])


async def test_task_origin_is_carried_to_usage_tools_and_session(isolated):
    runner = _runner(isolated)
    runner.origin = {"task_id": "task_" + "1" * 32, "connection": "fixture-connection", "project_key": "fixture/project"}
    await runner.run()
    runner._output_sink("worker", 1)({"kind": "tool", "tool": "read_file", "target": "sample.py"})
    rows = _rows(isolated)
    relevant = [row for row in rows if row["kind"] in {"node_start", "node_end", "tool", "session.started", "usage.sample", "task_end"}]
    assert {row["kind"] for row in relevant} == {"node_start", "node_end", "tool", "session.started", "usage.sample", "task_end"}
    assert all(row["task_id"] == runner.origin["task_id"] for row in relevant)
    assert all(row["connection"] == "fixture-connection" and row["project_key"] == "fixture/project" for row in relevant)
    assert next(row for row in rows if row["kind"] == "usage.sample")["ref"] == f"call:{runner.run_id}/0"


async def test_chat_runs_share_session_and_recover_ordinal_after_restart(isolated):
    for expected in (1, 2, 3):
        if expected == 3:
            team_runner._TRACKING_CHAT_TURNS.clear()
        runner = _runner(isolated, mode="chat")
        runner.chat_session_id = "fixture-chat"
        await runner.run()
        rows = _rows(isolated)
        current = [row for row in rows if row.get("run_id") == runner.run_id and row["kind"] == "node_start"]
        assert len(current) == 1
        assert current[0]["session_id"] == current[0]["task_id"] == "chat:fixture-chat"
        assert current[0]["turn"] == expected and current[0]["source"] == "chat"
    assert len([row for row in rows if row["kind"] == "session.started"]) == 1
    starts = [row["payload"]["span_id"] for row in rows if row["kind"] == "node_start"]
    assert len(set(starts)) == 3


def test_session_turn_reservation_is_serial_for_concurrent_callers(isolated):
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        turns = list(pool.map(lambda _: team_runner._reserve_session_turn(isolated, "chat:parallel"), range(24)))
    assert sorted(turns) == list(range(1, 25))


async def test_unknown_agent_keeps_legacy_fact_without_claiming_model_as_agent(isolated):
    runner = make_runner(team([node("worker")], [], "worker"), isolated / "runs", mock_headless=True)
    await runner.run()
    rows = _rows(isolated)
    legacy = next(row for row in rows if row["kind"] == "node_start")
    assert legacy["agent"] == "claude-code"
    assert "agent_id" not in legacy
    assert not any(row["kind"] == "session.started" for row in rows)


def test_repeated_dispatch_iteration_does_not_reuse_turn_span(isolated):
    runner = _runner(isolated)
    for kind in ("node_start", "node_end", "node_start", "node_end"):
        runner._record_event(kind, {"node": "worker", "iteration": 1, "model": "claude-code", "status": "ok"})
    starts = [row for row in _rows(isolated) if row["kind"] == "node_start"]
    assert [row["turn"] for row in starts] == [1, 2]
    assert [row["iteration"] for row in starts] == [1, 1]
    assert starts[0]["payload"]["span_id"] != starts[1]["payload"]["span_id"]


@pytest.mark.parametrize("template_agent", [None, "template-agent"])
def test_pool_instance_uses_observed_agent_instead_of_template(isolated, template_agent):
    struct = team([node("worker", agent_ref=template_agent)], [], "worker")
    runner = make_runner(struct, isolated / "runs", mock_headless=True)
    facts = {"node": "worker#0", "iteration": 1, "agent_id": "assigned-agent", "model": "claude-code"}
    runner._record_event("node_start", facts.copy())
    runner._track_usage({**facts, "tokens": {"total": 12}, "seconds": .1, "status": "ok"}, 0)
    runner._record_event("node_end", {**facts, "status": "ok"})
    rows = _rows(isolated)
    assert {row["kind"] for row in rows} == {"node_start", "node_end", "session.started", "usage.sample"}
    assert all(row["agent_id"] == "assigned-agent" for row in rows)


class _Pty:
    pid = None
    exitstatus = 0

    def __init__(self):
        self.live = True
        self.written = []

    def isalive(self):
        return self.live

    def write(self, text):
        self.written.append(text)

    def terminate(self, force=False):
        self.live = False


def _terminal(root, monkeypatch, **kwargs):
    monkeypatch.setattr(terminal, "_spawn", lambda *args: _Pty())
    monkeypatch.setattr(terminal.TerminalSession, "_pump", lambda self: None)
    return terminal.TerminalSession(["fixture-executable"], cwd=root / "cwd", env={},
                                    agent_id="fixture-agent", data_root=root, **kwargs).start()


def test_terminal_hooks_and_close_are_idempotent(isolated, monkeypatch):
    term = _terminal(isolated, monkeypatch)
    term.set_turn("stop")
    term.set_turn("start")
    term.set_turn("start")
    term.set_turn("stop")
    term.set_turn("stop")
    term.set_turn("start")
    term.close(wait=True)
    term.close(wait=True)
    term._emit_exit(0)
    rows = _rows(isolated)
    assert [row["kind"] for row in rows] == ["session.started", "turn.started", "turn.completed", "turn.started", "turn.completed", "session.ended"]
    assert [row["turn"] for row in rows if row["kind"] == "turn.started"] == [1, 2]
    assert [row["payload"]["status"] for row in rows if row["kind"] == "turn.completed"] == ["idle", "stopped"]
    assert all(row["task_id"] == row["session_id"] == f"term:{term.id}" for row in rows)


def test_terminal_exit_closes_once_and_runner_pty_is_not_counted_twice(isolated, monkeypatch):
    term = _terminal(isolated, monkeypatch, run_id="fixture-run", node_id="worker")
    term.set_turn("start")
    term.set_turn("stop")
    term._emit_exit(0)
    term.close(wait=True)
    assert _rows(isolated) == []
    term = _terminal(isolated, monkeypatch)
    term.set_turn("start")
    term._emit_exit(1)
    term.close(wait=True)
    ended = [row for row in _rows(isolated) if row["kind"] == "session.ended"]
    assert len(ended) == 1 and ended[0]["payload"]["status"] == "failed"


def test_terminal_ledger_rows_keep_the_session_state_after_the_registry_forgets_it(isolated, monkeypatch):
    term = _terminal(isolated, monkeypatch)
    term.set_turn("start")
    assert audit.flush()
    # 서버가 다시 떠서 터미널 대장이 비었다 — 남은 근거는 실제 작성기가 쓴 원장 행뿐이다(WP22 가 WP04 를 읽는다)
    monkeypatch.setattr(terminal.registry, "_by_id", {})
    key = f"term:{term.id}"
    row = session_state.snapshot(root=isolated)["sessions"][key]
    assert (row["state"], row["evidence"]) == ("Running", "hook")
    term.set_turn("stop")
    term.close(wait=True)
    assert audit.flush()
    assert session_state.snapshot(root=isolated)["sessions"][key]["state"] is None


async def test_runner_node_rows_roll_up_into_the_run_state_without_its_run_record(isolated):
    runner = _runner(isolated)
    assert (await runner.run())["status"] == "completed"
    assert ("node_end", f"run:{runner.run_id}/worker") in {(row["kind"], row.get("session_id")) for row in _rows(isolated)}
    # run 기록을 못 읽는(보존 창 밖) run — 상태는 러너가 쓴 옛 종류 node_start · node_end 를 정규화해 run 줄로 접은 것이다
    shutil.rmtree(runner.run_dir)
    row = session_state.snapshot(root=isolated)["sessions"][f"run:{runner.run_id}"]
    assert (row["state"], row["unread"], row["evidence"]) == ("Done", True, "run")


async def test_withdraw_records_only_the_real_transition(isolated):
    task_id = "task_" + "2" * 32
    task = {"id": task_id, "status": "requested", "approval": {"state": "pending"},
            "assignee": {"agent_id": "fixture-agent"}, "runs": [], "connection": "fixture-connection"}
    tasks._insert(task)
    service = tasks.TaskService(SimpleNamespace(view=lambda rid: None))
    first = await service.stop(task_id)
    again = await service.stop(task_id)
    assert first["action"] == "withdrawn" and again["action"] == "none"
    rows = [row for row in _rows(isolated) if row["kind"] == "task.withdrawn"]
    assert len(rows) == 1 and rows[0]["task_id"] == task_id
