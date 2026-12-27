"""로컬 호스트 계약과 이전 TeamRunner 직행 경로의 동등성을 잰다."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI

from backend import cli, db, storage
from backend.exec_host import ExecHost, RunBundle
from backend.local_exec_host import LocalExecHost
from backend.run_manager import RunHandle, RunManager
from _m2_helpers import MODELS, make_runner, node, team
from _teams import pipeline


@pytest.fixture
def manager(tmp_path, monkeypatch):
    from backend.executor.adapters.mock import MockAdapter

    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "host-runs")
    monkeypatch.setenv("NABLA_MOCK", "1")
    app = FastAPI()
    app.state.bg_tasks = set()
    app.state.adapter_factory = lambda entry: MockAdapter(entry)
    return RunManager(app)


def _keys(value):
    """중첩 기록까지 키·목록 길이를 비교한다. 시각·경로 값만 비교에서 빠진다."""
    if isinstance(value, dict):
        return {key: _keys(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_keys(item) for item in value]
    return type(value).__name__


@pytest.mark.parametrize("resume", [False, True])
async def test_local_matches_direct_engine_result_events_and_cli(manager, tmp_path, capsys, resume):
    spec = pipeline()
    checkpoint = None
    if resume:
        previous = make_runner(spec, tmp_path / "previous", mock_headless=True)
        checkpoint = await previous.run()
    events = []
    direct = make_runner(spec, tmp_path / "direct", run_id="equivalence001", mode="manual",
                         mock_headless=True, resume_from=checkpoint,
                         event_cb=lambda event, data: events.append({"event": event, **data}))
    expected = await direct.run()
    rid = manager.start(spec, "q", "manual", run_id="equivalence001", models=MODELS,
                        resume_from=checkpoint)
    handle = manager.handles[rid]
    await asyncio.wait_for(handle.done.wait(), 5)
    actual = handle.result
    assert actual["status"] == expected["status"] == "completed"
    assert _keys(actual) == _keys(expected)
    for key in ("schema", "structure", "query", "mode", "permission", "final_output", "loop_counts"):
        assert actual.get(key) == expected.get(key)
    for key in ("calls", "tokens_in", "tokens_out", "cost_usd"):
        assert actual["totals"].get(key) == expected["totals"].get(key)
    signature = lambda ev: (ev["event"], ev.get("node"), ev.get("iteration"), ev.get("status"))
    assert [signature(ev) for ev in handle.events] == [signature(ev) for ev in events]
    assert _keys(handle.events) == _keys(events)
    for sequence in (events, handle.events):
        for ev in sequence:
            cli._print_event(ev["event"], {key: value for key, value in ev.items() if key != "event"})
        rendered = capsys.readouterr().err
        if sequence is events:
            expected_lines = rendered
        else:
            assert rendered == expected_lines
    assert handle.runner is None
    saved = json.loads((handle.run_dir / "run.json").read_text(encoding="utf-8"))
    assert saved == actual
    assert manager.active_count() == 0 and manager._reserved == 0


async def test_manager_uses_injected_host_and_registers_before_running(manager, monkeypatch):
    calls = []

    class SpyHost(LocalExecHost):
        def start(self, bundle, bindings):
            calls.append(bundle)
            original = bindings.on_started

            def register(handle):
                assert not handle.events and not handle.done.is_set()
                original(handle)

            bindings.on_started = register
            return super().start(bundle, bindings)

    manager.exec_host = SpyHost()
    assert isinstance(manager.exec_host, ExecHost)
    import backend.run_manager as module

    monkeypatch.setattr(module, "TeamRunner", lambda *a, **kw: pytest.fail("manager bypassed the host"))
    rid = manager.start(team([node("answer")], [], "answer"), "q", "chat", models=MODELS)
    await asyncio.wait_for(manager.handles[rid].done.wait(), 5)
    assert len(calls) == 1 and isinstance(calls[0], RunBundle)
    assert calls[0].scope is None
    assert manager.handles[rid].result["status"] == "completed"


async def test_done_follows_postprocessing_index_and_reservation_cleanup(manager, monkeypatch, tmp_path):
    entered, release = asyncio.Event(), asyncio.Event()
    order = []

    async def after_run(result):
        order.append("hook")
        assert result["source"] == "chat"
        entered.set()
        await release.wait()
        return {"host_contract_test": True}

    monkeypatch.setattr(db, "index_run", lambda rid: order.append("index"))
    monkeypatch.setattr("backend.workspace.workspace_diff", lambda ws: {"diff": ""})
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    rid = manager.start(team([node("answer")], [], "answer"), "q", "chat", models=MODELS,
                        source="chat", workspace=workspace, after_run=after_run)
    handle = manager.handles[rid]
    await asyncio.wait_for(entered.wait(), 5)
    assert not handle.done.is_set() and manager._active_ws and manager.app.state.bg_tasks
    release.set()
    await asyncio.wait_for(handle.done.wait(), 5)
    assert order == ["hook", "index"]
    assert handle.result["host_contract_test"] is True
    assert "workspace" in handle.result and not manager._active_ws
    await asyncio.sleep(0)  # 태스크의 완료 콜백도 돌아간다.
    assert not manager.app.state.bg_tasks


async def test_stop_reaches_waiting_human_and_closes_handle(manager):
    rid = manager.start(team([{"id": "review", "kind": "human"}], [], "review"), "q", "manual",
                        models=MODELS)
    handle = manager.handles[rid]
    async with asyncio.timeout(5):
        while not any(ev["event"] == "approval_required" for ev in handle.events):
            await asyncio.sleep(0)
    manager.exec_host.stop(handle)
    await asyncio.wait_for(handle.done.wait(), 5)
    assert handle.result["status"] == "stopped"
    assert manager.active_count() == 0


async def test_injected_host_preserves_alerts_and_notifies_after_cleanup(manager, monkeypatch, tmp_path):
    """호스트 이음매를 지나도 대기 알림과 확정 결과 알림이 한 번씩 오고 완료 신호보다 먼저 온다."""
    order, approvals, ended = [], [], []
    original_revoke = manager.memory_keys.revoke_run

    def revoke(run_id):
        order.append("revoke")
        original_revoke(run_id)

    class SpyHost(LocalExecHost):
        def start(self, bundle, bindings):
            assert bindings.event_cb is not None
            order.append("host")
            return super().start(bundle, bindings)

    class SpyNotifier:
        def approval(self, context, event, data):
            handle = manager.handles[context["run_id"]]
            assert handle.events[-1] == {"event": event, **data}
            approvals.append((event, data))

        def run_ended(self, context, result):
            handle = manager.handles[context["run_id"]]
            assert not handle.done.is_set() and not manager._active_ws
            assert result["host_contract_test"] is True
            order.append("notify")
            ended.append(result)

    async def after_run(result):
        order.append("hook")
        return {"host_contract_test": True}

    manager.exec_host = SpyHost()
    manager.app.state.notifier = SpyNotifier()
    monkeypatch.setattr(manager.memory_keys, "revoke_run", revoke)
    monkeypatch.setattr(db, "index_run", lambda rid: order.append("index"))
    monkeypatch.setattr("backend.workspace.workspace_diff", lambda ws: {"diff": ""})
    rid = manager.start(team([{"id": "review", "kind": "human"}], [], "review"), "q", "manual",
                        models=MODELS, after_run=after_run, workspace=tmp_path)
    handle = manager.handles[rid]
    async with asyncio.timeout(5):
        while not approvals:
            await asyncio.sleep(0)
    assert [event for event, _ in approvals] == ["approval_required"]
    manager.exec_host.stop(handle)
    await asyncio.wait_for(handle.done.wait(), 5)
    assert order == ["host", "hook", "index", "revoke", "notify"]
    assert ended == [handle.result] and handle.result["status"] == "stopped"
    assert manager.active_count() == 0 and manager._reserved == 0


async def test_engine_failure_still_sets_done_and_releases_reservation(manager, monkeypatch, tmp_path):
    from backend.executor.team_runner import TeamRunner

    async def fail(self):
        raise RuntimeError("contract failure")

    monkeypatch.setattr(TeamRunner, "run", fail)
    rid = manager.start(team([node("answer")], [], "answer"), "q", "manual", models=MODELS,
                        workspace=tmp_path)
    handle = manager.handles[rid]
    await asyncio.wait_for(handle.done.wait(), 5)
    assert handle.result == {"run_id": rid, "status": "failed", "error": "contract failure"}
    assert handle.events == [{"event": "run_error", "error": "contract failure"}]
    assert not manager._active_ws and manager._reserved == 0


def test_binding_setup_failure_releases_reserved_slot_and_workspace(manager, monkeypatch, tmp_path):
    def fail():
        raise RuntimeError("binding setup failed")

    monkeypatch.setattr(manager, "_factory", fail)
    with pytest.raises(RuntimeError, match="binding setup failed"):
        manager.start(team([node("answer")], [], "answer"), "q", "manual", workspace=tmp_path)
    assert manager._reserved == 0 and not manager._active_ws and not manager.handles


def test_capabilities_input_and_resize_are_local_terminal_operations():
    host = LocalExecHost()
    assert isinstance(host, ExecHost)
    caps = host.capabilities()
    caps["pty"] = False
    assert host.capabilities()["pty"] is True
    calls = []
    terminal = SimpleNamespace(write=lambda data: calls.append(("input", data)),
                               resize=lambda cols, rows: calls.append(("resize", cols, rows)))
    handle = RunHandle("terminal-contract")
    assert not host.input(handle, "n", "q") and not host.resize(handle, "n", 80, 24)
    handle.runner = SimpleNamespace(pty_session_for=lambda n: SimpleNamespace(session=terminal) if n == "n" else None)
    assert host.input(handle, "n", "q") and host.resize(handle, "n", 80, 24)
    assert not host.input(handle, "absent", "q")
    assert calls == [("input", "q"), ("resize", 80, 24)]
    handle.done.set()
    assert not host.input(handle, "n", "q") and not host.resize(handle, "n", 80, 24)


@pytest.mark.parametrize("env,expected", [(None, None), ("http://127.0.0.1:8641/", "http://127.0.0.1:8641"),
                                          ("http://192.168.0.5:8000", None)])
async def test_the_runner_gets_this_servers_own_address_and_never_a_guessed_one(manager, monkeypatch, env, expected):
    """서버 run 의 승인 훅 · 기억 다리 · PTY 턴 훅은 이 서버의 자기 주소(`self_address.own_base()`)로 돌아온다. 없거나 루프백이 아니면 None 이라
    러너가 그 기능들을 닫는다 - 예전 기본값 `http://127.0.0.1:8000` 은 다른 포트의 격리 인스턴스에서 상주 서버를 불렀다(PR #570)."""
    if env is None:
        monkeypatch.delenv("NABLA_API_BASE", raising=False)
    else:
        monkeypatch.setenv("NABLA_API_BASE", env)
    rid = manager.start(pipeline(), "q", "manual", models=MODELS)
    handle = manager.handles[rid]
    assert handle.runner.api_base == expected
    await asyncio.wait_for(handle.done.wait(), 5)
    assert handle.runner is None


# Task 에서 온 run 의 단계 체크포인트(Persistent Agent v2 Phase 4)와 종료 처리(`_finish_once`)의 순서 - 병합으로 두 동작이 한 자리에서 만난다
STEP_TASK_ID = "task_" + "c" * 32


def _start_with_held_step_checkpoints(tmp_path, monkeypatch, *, run_id, after_run=None):
    """`node_end` 의 단계 체크포인트 쓰기를 붙잡은 채 LocalExecHost 로 한 노드 run 을 띄울 준비. 쓰기는 `release` 가 열릴 때까지 스레드에서 멈춘다."""
    import shutil
    import threading

    from _paths import REPO_ROOT

    from backend import task_checkpoints
    from backend.approvals import ApprovalQueue
    from backend.executor.adapters.mock import MockAdapter
    from backend.local_exec_host import LocalRunBindings
    from backend.memory.keys import MemoryKeys

    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    (tmp_path / "runs").mkdir()
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    entered, release = threading.Event(), threading.Event()
    order: list[str] = []
    monkeypatch.setattr(db, "index_run", lambda rid: order.append("index"))

    def held_checkpoint(task_id, *, run_id, event, structure=None):
        assert task_id == STEP_TASK_ID
        entered.set()
        release.wait(timeout=5.0)
        order.append(f"checkpoint:{event.get('node')}")

    monkeypatch.setattr(task_checkpoints, "record_run_step_checkpoint", held_checkpoint)

    def start(bg):
        bundle = RunBundle(structure=team([node("a")], [], "a"), query="q", mode="manual", run_id=run_id,
                           origin={"task_id": STEP_TASK_ID, "connection": "dots-personal"})
        bindings = LocalRunBindings(
            adapter_factory=lambda e: MockAdapter(e),
            approvals=ApprovalQueue(),
            memory_keys=MemoryKeys(),
            on_started=lambda _h: None,
            on_finished=lambda: order.append("finished"),
            after_run=after_run,
            bg_tasks=bg,
        )
        return LocalExecHost().start(bundle, bindings)

    return start, entered, release, order


async def _until(pred):
    async with asyncio.timeout(5):
        while not pred():
            await asyncio.sleep(0.01)


async def test_finished_checkpoint_does_not_spin_before_its_discard_callback(monkeypatch):
    from backend.local_exec_host import _drain_step_checkpoints

    task = asyncio.create_task(asyncio.sleep(0))
    await task
    checkpoints = {task}
    task.add_done_callback(checkpoints.discard)
    # 끝난 작업만 모으면 이벤트 루프에 제어가 안 돌아갈 수 있다. 회귀해도 타임아웃에 의존하지 않고 두 번째에 실패한다.
    gather = asyncio.gather
    seen = set()

    def gather_once(*tasks, **kwargs):
        assert seen.isdisjoint(tasks)
        seen.update(tasks)
        return gather(*tasks, **kwargs)

    monkeypatch.setattr(asyncio, "gather", gather_once)
    await _drain_step_checkpoints(checkpoints)
    assert not checkpoints


async def test_checkpoint_added_during_drain_is_also_awaited(monkeypatch):
    from backend.local_exec_host import _drain_step_checkpoints

    checkpoints = set()
    release = asyncio.Event()
    second = None

    def schedule(coro):
        task = asyncio.create_task(coro)
        checkpoints.add(task)
        task.add_done_callback(checkpoints.discard)
        return task

    async def write():
        nonlocal second
        second = schedule(release.wait())

    gather = asyncio.gather

    def gather_batch(*tasks, **kwargs):
        pending = gather(*tasks, **kwargs)
        # 첫 묶음을 기다리는 동안 생긴 쓰기를 실제로 다음 묶음에 넣어야만 풀어 준다.
        if second is not None and second in tasks:
            assert not second.done()
            release.set()
        return pending

    monkeypatch.setattr(asyncio, "gather", gather_batch)
    first = schedule(write())
    try:
        await _drain_step_checkpoints(checkpoints)
        assert release.is_set(), "두 번째 쓰기가 대기 대상에서 빠졌다"
        assert first.done() and second is not None and second.result() is True
        assert not checkpoints
    finally:
        release.set()
        if second is not None:
            await second


def test_a_delegated_task_run_ends_only_after_its_step_checkpoints_are_written(tmp_path, monkeypatch):
    """`node_end` 마다 띄운 체크포인트 쓰기가 끝나기 전에는 run 이 끝나지 않는다 - on_finished · done 은 쓰기 뒤에 한 번."""
    start, entered, release, order = _start_with_held_step_checkpoints(tmp_path, monkeypatch, run_id="stepcpwait01")

    async def go():
        bg: set[asyncio.Task] = set()
        handle = start(bg)
        task = next(iter(bg))
        await _until(lambda: entered.is_set() and "index" in order)
        await asyncio.sleep(0.05)
        assert not handle.done.is_set() and "finished" not in order
        release.set()
        await asyncio.wait_for(handle.done.wait(), 5)
        await task
        return handle

    handle = asyncio.run(go())
    assert order == ["index", "checkpoint:a", "finished"]
    assert handle.result["status"] == "completed"


def test_a_cancel_while_step_checkpoints_drain_keeps_the_completed_result_and_finishes_once(tmp_path, monkeypatch):
    """끝까지 간 run 이 체크포인트 쓰기를 기다리는 사이 취소가 두 번 들어와도 쓰기를 마저 기다린 뒤 한 번만 끝내고 취소를 다시 올린다.
    `_on_task_done` 이 완료된 결과(사후 훅이 적은 필드 포함)를 취소된 run 의 결과로 다시 확정하지 않는다."""
    async def hook(_doc):
        return {"custom_extra": "kept"}

    start, entered, release, order = _start_with_held_step_checkpoints(tmp_path, monkeypatch, run_id="stepcpcncl01",
                                                                         after_run=hook)

    async def go():
        bg: set[asyncio.Task] = set()
        handle = start(bg)
        task = next(iter(bg))
        await _until(lambda: entered.is_set() and "index" in order)
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.sleep(0.02)
        task.cancel()
        await asyncio.sleep(0.05)
        assert not handle.done.is_set() and "finished" not in order
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        return handle

    handle = asyncio.run(go())
    assert order == ["index", "checkpoint:a", "finished"]
    assert handle.done.is_set()
    assert handle.result["status"] == "completed" and handle.result.get("custom_extra") == "kept"
    persisted = json.loads((handle.run_dir / "run.json").read_text(encoding="utf-8"))
    assert persisted.get("custom_extra") == "kept"
