"""WL1의 실제 러너 경로 - 유예, 사람 입력, 재스폰과 라운드 장벽."""
from __future__ import annotations

import asyncio
import json
import uuid
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from backend import composite, node_chat, storage
from backend.executor import team_runner
from backend.executor.adapters.base import AdapterResult
from backend.executor.sessions import PtySession
from backend.main import create_app
from backend.terminal import inject
from backend.terminal import session as term

from _m2_helpers import edge, make_runner, node, team
from _session_cleanup_helpers import finish_transcript, finished_clock, memory_terminal, terminal_registry  # noqa: F401


ROW = {"id": "fake", "name": "Fake TUI", "detect": "fake-tui", "launch": ["fake-tui"], "inject": "argv"}
GRACE = 30


def pty_node(nid, **kwargs):
    return node(nid, transport="pty", harness_mode="inherit", **kwargs)


class FakePty(PtySession):
    """TUI만 메모리로 바꾼다. 러너의 상태, 잠금, 예약과 대장 닫기는 실물이다."""
    registry = None
    made = []
    terminals = []
    seen = []
    behavior = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        type(self).made.append(self)

    async def send(self, prompt, node_spec, workspace_dir, *, on_output=None, **kwargs):
        self.calls += 1
        if self.session is None or not self.session.alive:
            sid = uuid.uuid4().hex[:12]
            path = self.transcript.with_name(f"{self.transcript.stem}.{sid}.ansi") if self.transcript else None
            self.session = memory_terminal(workspace_dir, type(self).registry, session_id=sid,
                                           run_id=self.run_id, node_id=self.node_id, transcript=path)
            type(self).terminals.append(self.session)
        terminal = self.session
        assert terminal.alive
        terminal._emit(f"{node_spec['id']} call {self.calls}\r\n")
        self.token = terminal.id
        type(self).seen.append((node_spec["id"], self, terminal))
        if on_output:
            on_output({"kind": "pty", "text": terminal.buffer()})
        result = await type(self).behavior(node_spec["id"], self) if type(self).behavior else "42"
        if isinstance(result, AdapterResult):
            return result
        output = AdapterResult(text=result, duration=0, tokens={}, session_token=terminal.id)
        output.confidence, output.answer_source, output.screen = "exact", "fake", result
        return output


@pytest.fixture
def fake_pty(monkeypatch, terminal_registry, finished_clock):
    def no_real_tui(*_args, **_kwargs):
        pytest.fail("WL1 FakePty test attempted to spawn a real terminal")

    monkeypatch.setattr(term, "_spawn", no_real_tui)
    FakePty.registry = terminal_registry
    FakePty.made, FakePty.terminals, FakePty.seen = [], [], []
    FakePty.behavior = None
    monkeypatch.setattr(team_runner, "PtySession", FakePty)
    monkeypatch.setattr(team_runner, "harness_row_for", lambda *_args: ROW)
    original_settings = storage.app_settings
    monkeypatch.setattr(storage, "app_settings", lambda: {**original_settings(),
                                                         "session_cleanup": {"finished_grace_s": GRACE}})
    yield FakePty
    terminal_registry.close_all()
    for session in FakePty.terminals:
        if session._transcript_thread is not None:
            finish_transcript(session)


@pytest.mark.parametrize("failed", [False, True])
def test_finished_node_reaps_while_a_slower_sibling_keeps_the_run_alive(tmp_path, fake_pty, terminal_registry, finished_clock, failed):
    checked = []

    async def behavior(nid, session):
        if nid == "fast":
            session.session.feedback.claim("UserPromptSubmit")
            assert session.session.feedback.ready
        if nid == "slow":
            await finished_clock.wait_for("fast")
            fast = next(s for s in fake_pty.terminals if s.node_id == "fast")
            assert terminal_registry.get(fast.id) is fast and fast.alive
            finished_clock.advance(GRACE - 1)
            assert fast.alive, "유예가 지나기 전에는 닫지 않는다"
            finished_clock.advance(1)
            assert terminal_registry.get(fast.id) is None and not fast.alive and fast.buffer() == ""
            assert not fast.feedback.ready and fast.feedback.pending == 0 and not fast.feedback.awaiting_completion
            finish_transcript(fast)
            assert fast.transcript.is_file() and fast.transcript.with_suffix(".json").is_file()
            checked.append(True)
        if nid == "fast" and failed:
            return AdapterResult(text="", duration=0, ok=False, error="simulated vendor failure")
        return "42"

    fake_pty.behavior = behavior
    struct = team([pty_node("fast"), pty_node("slow")], [], "slow", policy={"on_node_failure": "skip"},
                  groups=[{"id": "pair", "nodes": ["fast", "slow"], "rounds": 1}])
    runner = make_runner(struct, tmp_path)
    result = asyncio.run(runner.run())
    assert checked == [True] and result["status"] == "completed"
    assert runner.node_states["fast"]["state"] == ("failed" if failed else "done")
    assert terminal_registry.stats()["closed"]["finished"] == 1
    assert terminal_registry.stats()["buffer_chars"] == 0
    assert not any(session.held for session in fake_pty.terminals), "러너의 send는 사람 입력이 아니다"


@pytest.mark.parametrize("guard", ["running", "waiting", "replacement", "turn_lock", "held"])
def test_grace_callback_rechecks_all_four_guards(tmp_path, fake_pty, terminal_registry, finished_clock, guard):
    async def go():
        spec = pty_node("worker")
        runner = make_runner(team([spec], [], "worker"), tmp_path)
        entry = runner.models[0]
        session = runner._session_for("worker", spec, entry, runner.adapter_factory(entry))
        await session.send("first", spec, tmp_path)
        terminal = session.session
        key = next(key for key, value in runner._sessions.items() if value is session)
        await runner._set_state("worker", "done")
        if guard in ("running", "waiting"):
            runner.node_states["worker"]["state"] = guard
        elif guard == "replacement":
            runner._sessions[key] = FakePty(ROW, run_id=runner.run_id, node_id="worker")
        elif guard == "turn_lock":
            await session.turn_lock.acquire()
        else:
            terminal.mark_held()
        try:
            finished_clock.advance(GRACE)
            assert terminal_registry.get(terminal.id) is terminal and terminal.alive and terminal.buffer()
            assert terminal_registry.stats()["closed"]["finished"] == 0
        finally:
            if session.turn_lock.locked():
                session.turn_lock.release()
            runner._close_sessions()
            session.close()
    asyncio.run(go())


@pytest.mark.parametrize("state", ["queued", "claimed", "awaiting_stop", "suspended"])
async def test_grace_preserves_unfinished_hook_delivery_until_run_end(
        tmp_path, fake_pty, terminal_registry, finished_clock, state):
    """사람 입력 표지가 없어도 미전달·미확인 피드백과 마지막 Stop을 유예 회수가 버리지 않는다."""
    spec = pty_node("worker")
    runner = make_runner(team([spec], [], "worker"), tmp_path)
    entry = runner.models[0]
    session = runner._session_for("worker", spec, entry, runner.adapter_factory(entry))
    await session.send("first", spec, tmp_path)
    terminal = session.session
    inbox = terminal.feedback
    inbox.claim("UserPromptSubmit")
    assert inbox.enqueue("finish this feedback", working=True)
    delivery = inbox.claim("PostToolUse") if state in ("claimed", "awaiting_stop") else None
    if state == "awaiting_stop":
        assert inbox.acknowledge(delivery["delivery_id"])
    elif state == "suspended":
        assert inbox.suspend() == 1
    assert not terminal.held and not session.turn_lock.locked()
    pending = inbox.pending
    try:
        await runner._set_state("worker", "failed" if state == "suspended" else "done")
        finished_clock.advance(GRACE)
        assert terminal_registry.get(terminal.id) is terminal and terminal.alive
        assert inbox.pending == pending
        if state != "suspended":
            if state == "queued":
                delivery = inbox.claim("PostToolUse")
            if state != "awaiting_stop":
                assert inbox.acknowledge(delivery["delivery_id"]), "유예 뒤에도 기존 ACK가 유효해야 한다"
            assert inbox.claim("Stop") == {"hook_response": {}}
            assert not inbox.awaiting_completion and inbox.pending == 0
    finally:
        runner._close_sessions()
    assert not terminal.alive and terminal.buffer() == ""
    assert inbox.pending == 0 and not inbox.awaiting_completion and not inbox.ready
    finish_transcript(terminal)


@pytest.mark.parametrize("reason", ["run_end", "stopped"])
async def test_node_chat_hook_claim_survives_grace_and_shutdown_clears_it(
        tmp_path, fake_pty, terminal_registry, finished_clock, monkeypatch, reason):
    """실제 node chat·훅 API·ACK를 수명 콜백과 연결하고 run 종료의 강제 회수도 잰다."""
    async def no_typing(*_args, **_kwargs):
        pytest.fail("hook feedback fell back to terminal typing")

    monkeypatch.setattr(inject, "type_prompt", no_typing)
    spec = pty_node("worker")
    struct = team([spec], [], "worker")
    runner = make_runner(struct, tmp_path)
    entry = runner.models[0]
    session = runner._session_for("worker", spec, entry, runner.adapter_factory(entry))
    await session.send("first", spec, tmp_path)
    terminal = session.session
    handle = SimpleNamespace(runner=runner, done=asyncio.Event())
    context = {"manager": SimpleNamespace(handles={runner.run_id: handle}), "done": False,
               "run": {"structure": struct, "run_dir": str(runner.run_dir)}}
    path = f"/api/terminals/{terminal.id}/turn"
    headers = {"X-Nabla-Hook-Key": terminal.hook_key}
    try:
        async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test") as client:
            start = await client.post(path, headers=headers, json={"hook_event": "UserPromptSubmit"})
            assert start.status_code == 200
            result = await node_chat.chat(runner.run_id, "worker", "preserve my feedback", **context)
            assert result["ok"] and result["delivery"] == "hook_queued" and terminal.held
            claim = await client.post(path, headers=headers, json={"hook_event": "PostToolUse"})
            assert claim.status_code == 200
            delivery = claim.json()["delivery_id"]
            await runner._set_state("worker", "done")
            finished_clock.advance(GRACE)
            assert terminal_registry.get(terminal.id) is terminal and terminal.alive
            ack = await client.post(path, headers=headers, json={"feedback_ack": delivery})
            assert ack.status_code == 200 and ack.json() == {"acknowledged": True}
            stop = await client.post(path, headers=headers, json={"hook_event": "Stop"})
            assert stop.status_code == 200 and stop.json() == {"hook_response": {}}
            assert terminal.alive and terminal.held and not terminal.feedback.awaiting_completion
            # 종료는 대기열과 claim도 즉시 폐기한다. 뒤늦은 ACK는 다음 세션에 전달되지 않는다.
            await client.post(path, headers=headers, json={"hook_event": "UserPromptSubmit"})
            again = await node_chat.chat(runner.run_id, "worker", "pending at shutdown", **context)
            assert again["ok"] and terminal.feedback.pending == 1
            outstanding = await client.post(path, headers=headers, json={"hook_event": "Stop"})
            assert outstanding.status_code == 200 and outstanding.json()["hook_response"]["decision"] == "block"
            delivery = outstanding.json()["delivery_id"]
            if reason == "stopped":
                runner.request_stop()
            else:
                runner._close_sessions()
            assert not terminal.alive and terminal.buffer() == ""
            assert terminal.feedback.pending == 0 and not terminal.feedback.awaiting_completion
            assert not terminal.feedback.ready and not terminal.feedback.acknowledge(delivery)
            assert terminal_registry.get(terminal.id) is None
            finish_transcript(terminal)
            assert terminal.transcript.read_text(encoding="utf-8") == "worker call 1\n"
    finally:
        runner._close_sessions()


@pytest.mark.parametrize("boundary", ["registry", "terminal", "unregistered"])
def test_failed_grace_close_retains_ownership_for_run_end_retry(tmp_path, fake_pty, terminal_registry, finished_clock, monkeypatch, caplog, boundary):
    """유예 콜백의 닫기 실패가 루프 오류를 내거나 run 끝의 재회수를 잃게 하지 않는다."""
    async def go():
        spec = pty_node("worker")
        runner = make_runner(team([spec], [], "worker"), tmp_path)
        entry = runner.models[0]
        session = runner._session_for("worker", spec, entry, runner.adapter_factory(entry))
        await session.send("first", spec, tmp_path)
        terminal = session.session
        key = next(key for key, value in runner._sessions.items() if value is session)
        close = terminal_registry.close if boundary == "registry" else terminal.close
        attempts, errors = [], []
        if boundary == "unregistered":
            terminal_registry._by_id.pop(terminal.id)

        def fail_once(*args, **kwargs):
            attempts.append(terminal.id)
            if len(attempts) == 1:
                raise OSError("simulated terminal close failure")
            return close(*args, **kwargs)

        monkeypatch.setattr(terminal_registry if boundary == "registry" else terminal, "close", fail_once)
        loop = asyncio.get_running_loop()
        previous_handler = loop.get_exception_handler()
        loop.set_exception_handler(lambda _loop, context: errors.append(context))
        try:
            await runner._set_state("worker", "done")
            finished_clock.advance(GRACE)
            assert errors == [], "자동 닫기 실패가 asyncio 콜백 밖으로 새면 안 된다"
            assert attempts == [terminal.id]
            assert runner._sessions[key] is session and session.session is terminal
            assert terminal.alive and terminal.buffer()
            if boundary == "unregistered":
                assert "retaining for retry" in caplog.text
            # 대장의 pop 뒤에 실제 TerminalSession.close가 실패해도 래퍼의 참조로 다시 닫는다.
            assert terminal_registry.get(terminal.id) is (terminal if boundary == "registry" else None)
            runner._close_sessions()
            assert attempts == [terminal.id, terminal.id]
            assert not terminal.alive and terminal.buffer() == "" and terminal_registry.get(terminal.id) is None
            if boundary == "registry":
                assert terminal_registry.stats()["closed"]["run_end"] == 1
        finally:
            runner._close_sessions()
            session.close()
            loop.set_exception_handler(previous_handler)

    asyncio.run(go())


@pytest.mark.parametrize("protected", ["dialog", "shared"])
def test_dialog_failure_and_run_scoped_shared_session_do_not_schedule_a_close(tmp_path, fake_pty, finished_clock, protected):
    async def go():
        spec = pty_node("worker", **({"agent_ref": "fixture", "session_scope": "run"} if protected == "shared" else {}))
        runner = make_runner(team([spec], [], "worker"), tmp_path)
        entry = runner.models[0]
        session = runner._session_for("worker", spec, entry, runner.adapter_factory(entry))
        await session.send("first", spec, tmp_path)
        terminal = session.session
        await runner._set_state("worker", "failed" if protected == "dialog" else "done",
                                reason="pty: waiting on a dialog" if protected == "dialog" else None)
        assert runner._finished_handles == {}
        finished_clock.advance(GRACE)
        assert terminal.alive and terminal.buffer()
        runner._close_sessions()
        assert not terminal.alive and terminal.buffer() == ""
    asyncio.run(go())


def test_typed_node_chat_returns_while_its_work_outlasts_the_finished_grace(tmp_path, fake_pty, finished_clock, monkeypatch):
    async def go():
        done, release_run, release_human, human_started = (asyncio.Event() for _ in range(4))

        async def behavior(nid, session):
            if nid == "slow":
                await release_run.wait()
            return "42"

        async def event(kind, event):
            if kind == "node_state" and event.get("node") == "fast" and event.get("state") == "done":
                done.set()

        work = []

        async def type_and_return(terminal, _message, **_kwargs):
            assert terminal.held, "첫 await 전에 held가 서야 유예 콜백과 경합하지 않는다"

            async def user_work():
                human_started.set()
                await release_human.wait()
                terminal._emit("human task finished")

            work.append(asyncio.create_task(user_work()))
            return "idle"

        fake_pty.behavior = behavior
        monkeypatch.setattr(inject, "type_prompt", type_and_return)
        struct = team([pty_node("fast"), pty_node("slow")], [edge("fast", "slow")], "slow")
        runner = make_runner(struct, tmp_path, event_cb=event)
        handle = SimpleNamespace(runner=runner, done=asyncio.Event())
        task = asyncio.create_task(runner.run())
        try:
            await asyncio.wait_for(done.wait(), 3)
            terminal = runner.pty_session_for("fast").session
            result = await node_chat.chat(runner.run_id, "fast", "continue working", done=False,
                                          manager=SimpleNamespace(handles={runner.run_id: handle}),
                                          run={"structure": struct, "run_dir": str(runner.run_dir)})
            assert result["mode"] == node_chat.MODE_TYPED and result["ok"] and result["answer"] is None
            await asyncio.wait_for(human_started.wait(), 1)
            finished_clock.advance(GRACE)
            assert not work[0].done() and terminal.alive and terminal.buffer()
            assert runner.node_states["fast"]["state"] == "done" and not runner.pty_session_for("fast").turn_lock.locked()
            release_human.set()
            await work[0]
            release_run.set()
            assert (await asyncio.wait_for(task, 3))["status"] == "completed"
            assert not terminal.alive and terminal.buffer() == ""
        finally:
            release_human.set()
            release_run.set()
            if not task.done():
                runner.request_stop()
            await asyncio.gather(task, *work, return_exceptions=True)
    asyncio.run(go())


@pytest.mark.parametrize("dispatch", [False, True])
def test_repeating_producer_reuses_outside_spawn_instances_after_the_grace(tmp_path, fake_pty, finished_clock, dispatch):
    """생산자 되돌림 밖의 worker에는 집계 되돌림이 없어도 같은 tmpl#i가 다시 온다."""
    workers_done = asyncio.Queue()

    async def event(kind, event):
        if kind == "node_state" and event.get("node", "").startswith("worker#") and event.get("state") == "done":
            workers_done.put_nowait(event["node"])

    async def behavior(nid, session):
        if nid == "manager":
            if session.calls > 1:
                completed = {await asyncio.wait_for(workers_done.get(), 5) for _ in range(2)}
                assert completed == {"worker#0", "worker#1"}
                finished_clock.advance(GRACE)
                assert all(terminal.alive and terminal.buffer() for terminal in fake_pty.terminals if terminal.node_id.startswith("worker#"))
            return json.dumps({"next": "lead" if session.calls < 3 else "finish"}) if dispatch else "manage"
        if nid == "lead":
            return json.dumps({"subtasks": ["a", "b"], "verdict": "fail" if session.calls == 1 else "pass"})
        return "done"

    fake_pty.behavior = behavior
    manager = pty_node("manager", **({"dispatch": True, "output_contract": "structured_json",
                                      "output_schema": {"next": "lead|finish"}} if dispatch else {}))
    nodes = [manager, pty_node("lead", output_contract="structured_json", output_schema={"subtasks": "list", "verdict": "pass|fail"}),
             pty_node("worker", is_template=True)]
    edges = [edge("manager", "lead", **({"condition": "output.next == 'lead'"} if dispatch else {})),
             edge("lead", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
             edge("lead", "manager", max_iterations=2, **({} if dispatch else {"condition": "output.verdict != 'pass'"}))]
    if dispatch:
        nodes.append(pty_node("finish"))
        edges.append(edge("manager", "finish", condition="output.next == 'finish'"))
    runner = make_runner(team(nodes, edges, "finish" if dispatch else "lead"), tmp_path, event_cb=event)
    result = asyncio.run(runner.run())
    assert result["status"] == "completed", result.get("error")
    for nid in ("worker#0", "worker#1"):
        calls = [(session, terminal) for name, session, terminal in fake_pty.seen if name == nid]
        assert len(calls) == 2 and calls[0][0] is calls[1][0] and calls[0][1] is calls[1][1]
    assert terminal_registry_empty(fake_pty)


@pytest.mark.parametrize("nested", [False, True])
def test_edge_free_round_group_reuses_fast_session_across_a_slow_sibling_barrier(tmp_path, fake_pty, finished_clock, nested):
    fast_done = asyncio.Queue()

    async def event(kind, event):
        if kind == "node_state" and event.get("node", "").endswith("fast") and event.get("state") == "done":
            fast_done.put_nowait(None)

    async def behavior(nid, session):
        if nid.endswith("slow"):
            await asyncio.wait_for(fast_done.get(), 5)
            finished_clock.advance(GRACE)
            fast = next(terminal for terminal in fake_pty.terminals if terminal.node_id.endswith("fast"))
            assert fast.alive and fast.buffer()
        return "42"

    fake_pty.behavior = behavior
    struct = team([pty_node("fast"), pty_node("slow")], [], "fast",
                  groups=[{"id": "rounds", "nodes": ["fast", "slow"], "rounds": 2}])
    if nested:
        struct["meta"]["id"] = "inner"
        outer = team([{"id": "block", "kind": "org", "org_ref": "inner"}], [], "block")
        struct, warnings = composite.flatten_structure(outer, lambda _sid: struct)
        assert not warnings
    runner = make_runner(struct, tmp_path, event_cb=event)
    result = asyncio.run(runner.run())
    assert result["status"] == "completed"
    calls = [(session, terminal) for nid, session, terminal in fake_pty.seen if nid.endswith("fast")]
    assert len(calls) == 2 and calls[0][0] is calls[1][0] and calls[0][1] is calls[1][1]
    assert terminal_registry_empty(fake_pty)


def terminal_registry_empty(fake_pty):
    return not fake_pty.registry.list() and all(not terminal.alive and terminal.buffer() == "" for terminal in fake_pty.terminals)


def test_stop_closes_held_sessions_immediately_and_records_their_screens(tmp_path, fake_pty, finished_clock):
    async def go():
        slow_started = asyncio.Event()

        async def behavior(nid, session):
            if nid == "fast":
                session.session.mark_held()
            if nid == "slow":
                slow_started.set()
                await asyncio.Event().wait()
            return "42"

        fake_pty.behavior = behavior
        struct = team([pty_node("fast"), pty_node("slow")], [edge("fast", "slow")], "slow")
        runner = make_runner(struct, tmp_path)
        task = asyncio.create_task(runner.run())
        try:
            await asyncio.wait_for(slow_started.wait(), 3)
            fast = runner.pty_session_for("fast").session
            finished_clock.advance(GRACE)
            assert fast.held and fast.alive
            runner.request_stop()
            assert terminal_registry_empty(fake_pty)
            result = await asyncio.wait_for(task, 3)
            assert result["status"] == "stopped"
            for terminal in fake_pty.terminals:
                finish_transcript(terminal)
                assert terminal.transcript.is_file()
        finally:
            if not task.done():
                runner.request_stop()
            await asyncio.gather(task, return_exceptions=True)
    asyncio.run(go())
