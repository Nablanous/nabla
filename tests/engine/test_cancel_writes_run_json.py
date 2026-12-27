"""바깥에서 run 태스크가 취소돼도 run.json 이 남고 상태가 종결된다 — 그리고 취소는 다시 올라간다 (E-10).

서버 재시작(AGENTS.md 가 병합 뒤마다 요구한다)·Ctrl-C 는 run 태스크를 취소한다. 예전엔 `run()` 이 그대로 빠져나가
종결 스윕·run.json·스크래치 정리가 생략됐다 — 사람을 기다리던 노드는 `waiting` 으로 남고 live.json 이 남았으며,
재개는 run.json 이 있어야 해서 run 을 통째로 잃었다. 지금은 status stopped·outcome.interrupted 로 남아 재개할 수 있다.
"""
from __future__ import annotations

import asyncio

import pytest
from _m2_helpers import edge, make_runner, node, run, team

from backend.executor.adapters.mock import MockAdapter


async def _cancel_when(r, task, pred):
    for _ in range(500):
        if pred():
            break
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_a_cancel_while_waiting_at_a_gate_leaves_a_resumable_run_json(tmp_path):
    s = team([node("a"), node("b")], [edge("a", "b", approval=True)], "b")

    async def go():
        r = make_runner(s, tmp_path, human_policy="wait")
        t = asyncio.create_task(r.run())
        await _cancel_when(r, t, lambda: r.waiting_nodes() == ["b"])
        return r

    r = asyncio.run(go())
    out = __import__("json").loads((r.run_dir / "run.json").read_text(encoding="utf-8"))
    assert out["status"] == "stopped" and out["outcome"]["interrupted"] is True
    assert out["outcome"]["stopped_by_user"] is False
    assert out["node_states"]["b"]["state"] == "stopped" and out["node_states"]["b"]["reason"] == "interrupted"
    assert not (r.run_dir / "live.json").exists()
    # 재개 — a 는 복원, b 에서 다시 묻는다
    out2, _ = run(s, tmp_path / "resume", human_policy="auto_approve", resume_from=out)
    assert out2["status"] == "completed" and out2["node_states"]["a"]["state"] == "skipped"


def test_a_cancel_during_a_model_call_pairs_the_node_end_as_stopped(tmp_path):
    class Blocking(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            await asyncio.Event().wait()

    seen = []
    s = team([node("a")], [], "a")

    async def go():
        r = make_runner(s, tmp_path, factory=lambda e: Blocking(e),
                        event_cb=lambda t, d: seen.append((t, d.get("status"), d.get("reason"))))
        t = asyncio.create_task(r.run())
        await _cancel_when(r, t, lambda: (r.node_states["a"].get("state") == "running"))
        return r

    r = asyncio.run(go())
    assert [st for t, st, _ in seen if t == "node_end"] == ["stopped"], "끊긴 호출의 node_end 짝이 stopped 가 아니다"
    assert r.node_states["a"]["state"] == "stopped" and r.node_states["a"]["reason"] == "interrupted"
    assert (r.run_dir / "run.json").exists()


def test_cancel_during_finalize_states_integration_still_persists_run_json_and_clears_live(tmp_path, monkeypatch):
    """`_finalize_states` 안의 `_integration_record` 스레드 대기 중 취소가 들어와도 run.json · 체크포인트 · live.json 정리가 유실되지 않는다."""
    import json
    import threading

    from backend.executor.team_runner import TeamRunner

    entered = threading.Event()
    release = threading.Event()

    def slow_integration(self):
        entered.set()
        release.wait(timeout=5.0)
        return {"merge": {"state": "clean", "conflicts": [], "nodes": [], "pairs": []}}

    monkeypatch.setattr(TeamRunner, "_integration_record", slow_integration)
    s = team([node("a"), node("b")], [edge("a", "b")], "b")

    async def go():
        r = make_runner(s, tmp_path)
        t = asyncio.create_task(r.run())
        await _cancel_when(r, t, entered.is_set)
        return r

    try:
        r = asyncio.run(go())
    finally:
        release.set()

    out = json.loads((r.run_dir / "run.json").read_text(encoding="utf-8"))
    assert out["status"] == "completed"
    assert [e["node"] for e in out["node_executions"]] == ["a", "b"]
    assert not (r.run_dir / "live.json").exists()
    assert r._hb_closed is True
    assert r._events_fh is None
    events = [json.loads(line) for line in (r.run_dir / "events.ndjson").read_text(encoding="utf-8").splitlines() if line]
    assert any(ev.get("event") == "run_end" for ev in events)


def test_cancel_during_finalize_states_still_closes_all_nodes_and_preserves_checkpoints(tmp_path):
    """`_finalize_states` 스윕의 비동기 콜백 도중 취소가 들어와도 남은 queued 노드 종결·run.json·live.json 정리 후 재개 가능하다."""
    import json

    s = team(
        [node("a"), node("b"), node("c")],
        [edge("a", "b"), edge("a", "c")],
        "b",
        groups=[{"id": "g", "nodes": ["b", "c"], "rounds": 1}],
    )

    async def go():
        task_ref: list[asyncio.Task] = []
        state = {"in_finalize": False, "cancel_fired": False}

        async def cb(event_type, data):
            if (state["in_finalize"] and event_type == "node_state"
                    and data.get("node") in ("b", "c") and data.get("state") == "skipped"
                    and not state["cancel_fired"]):
                state["cancel_fired"] = True
                task_ref[0].cancel()
                await asyncio.sleep(0)

        r = make_runner(s, tmp_path, event_cb=cb)
        orig_slot = r._slot
        orig_finalize = r._finalize_states

        async def fail_group_slot(nid, spec):
            if nid in ("b", "c"):
                raise RuntimeError("simulated slot failure before _run_node")
            return await orig_slot(nid, spec)

        async def tracked_finalize(*args, **kwargs):
            state["in_finalize"] = True
            try:
                return await orig_finalize(*args, **kwargs)
            finally:
                state["in_finalize"] = False

        r._slot = fail_group_slot
        r._finalize_states = tracked_finalize
        t = asyncio.create_task(r.run())
        task_ref.append(t)
        with pytest.raises(asyncio.CancelledError):
            await t
        return r, state

    r, state = asyncio.run(go())
    assert state["cancel_fired"] is True
    out = json.loads((r.run_dir / "run.json").read_text(encoding="utf-8"))
    assert out["status"] == "failed"
    assert [e["node"] for e in out["node_executions"] if e["status"] == "ok"] == ["a"]
    for nid in ("b", "c"):
        assert out["node_states"][nid]["state"] == "skipped"
        assert out["node_states"][nid]["reason"] == "aborted"
    assert not (r.run_dir / "live.json").exists()
    assert r._hb_closed is True
    # 저장된 체크포인트로 재개 시 a 는 건너뛰고 b·c 만 실행된다.
    out2, _ = run(s, tmp_path / "resume", resume_from=out)
    assert out2["status"] == "completed"
    assert out2["node_states"]["a"]["state"] == "skipped" and out2["node_states"]["a"]["reason"] == "resume"
    assert sorted(e["node"] for e in out2["node_executions"]) == ["b", "c"]


@pytest.mark.parametrize("cancel_on", ["run_start", "run_end"])
def test_cancel_during_run_boundary_event_callback_still_persists_and_clears_live(tmp_path, cancel_on):
    """`run_start` · `run_end` 비동기 이벤트 콜백 중 취소가 들어와도 run.json 저장 · live.json 제거 · 핸들 닫기가 보장된다."""
    import json

    s = team([node("a")], [], "a")

    async def go():
        task_ref: list[asyncio.Task] = []
        fired = False

        async def cb(event_type, data):
            nonlocal fired
            if event_type == cancel_on and not fired:
                fired = True
                task_ref[0].cancel()
                await asyncio.sleep(0)

        r = make_runner(s, tmp_path, event_cb=cb)
        t = asyncio.create_task(r.run())
        task_ref.append(t)
        with pytest.raises(asyncio.CancelledError):
            await t
        return r

    r = asyncio.run(go())
    out = json.loads((r.run_dir / "run.json").read_text(encoding="utf-8"))
    if cancel_on == "run_start":
        assert out["status"] == "stopped" and out["outcome"]["interrupted"] is True
    else:
        assert out["status"] == "completed"
        assert [e["node"] for e in out["node_executions"]] == ["a"]
    assert not (r.run_dir / "live.json").exists()
    assert r._hb_closed is True
    assert r._events_fh is None


def test_local_exec_host_cancel_during_finalization_persists_checkpoints_and_ends_live_status(tmp_path, monkeypatch):
    """LocalExecHost 가 띄운 run 태스크가 종결 처리 중 취소돼도 체크포인트·출처·핸들 결과·라이브 종료가 모두 정리된 뒤 취소가 전파된다."""
    import json
    import shutil
    import threading

    from _paths import REPO_ROOT

    from backend import run_manager, storage
    from backend.approvals import ApprovalQueue
    from backend.exec_host import RunBundle
    from backend.executor.team_runner import TeamRunner
    from backend.local_exec_host import LocalExecHost, LocalRunBindings
    from backend.memory.keys import MemoryKeys

    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    (tmp_path / "runs").mkdir()
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")

    entered = threading.Event()
    release = threading.Event()

    def slow_integration(self):
        entered.set()
        release.wait(timeout=5.0)
        return {"merge": {"state": "clean", "conflicts": [], "nodes": [], "pairs": []}}

    monkeypatch.setattr(TeamRunner, "_integration_record", slow_integration)
    s = team([node("a"), node("b")], [edge("a", "b")], "b")

    async def go():
        bg: set[asyncio.Task] = set()
        finished = {"called": False, "result_at_finish": None}
        started_handle = {}
        host = LocalExecHost()
        bundle = RunBundle(
            structure=s, query="check cancel", mode="manual", run_id="cancelfin001",
            source="chat", platform_agent="del",
        )

        def on_started(h):
            started_handle["h"] = h

        def on_finished():
            finished["called"] = True
            finished["result_at_finish"] = started_handle["h"].result

        bindings = LocalRunBindings(
            adapter_factory=lambda e: MockAdapter(e),
            approvals=ApprovalQueue(),
            memory_keys=MemoryKeys(),
            on_started=on_started,
            on_finished=on_finished,
            bg_tasks=bg,
        )
        handle = host.start(bundle, bindings)
        task = next(iter(bg))
        for _ in range(500):
            if entered.is_set():
                break
            await asyncio.sleep(0.01)
        assert entered.is_set()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return handle, finished

    try:
        handle, finished = asyncio.run(go())
    finally:
        release.set()

    assert finished["called"] is True
    assert isinstance(finished["result_at_finish"], dict)
    assert handle.done.is_set() is True
    assert handle.runner is None
    assert isinstance(handle.result, dict)
    assert handle.result["status"] == "completed"
    assert handle.result.get("source") == "chat"
    assert handle.result.get("platform_agent") == "del"
    run_file = handle.run_dir / "run.json"
    assert run_file.is_file()
    persisted = json.loads(run_file.read_text(encoding="utf-8"))
    assert [e["node"] for e in persisted["node_executions"]] == ["a", "b"]
    assert persisted.get("source") == "chat" and persisted.get("platform_agent") == "del"
    assert not (handle.run_dir / "live.json").exists()
    assert run_manager._disk_live_runs(set()) == []


def test_local_exec_host_cancel_mid_run_populates_resumable_handle_result_and_clears_live(tmp_path, monkeypatch):
    """LocalExecHost 에서 노드 실행 중 취소돼도 체크포인트와 출처가 run.json·handle.result 에 남아 재개할 수 있고 라이브 표시가 닫힌다."""
    import json
    import shutil

    from _paths import REPO_ROOT

    from backend import run_manager, storage
    from backend.approvals import ApprovalQueue
    from backend.exec_host import RunBundle
    from backend.local_exec_host import LocalExecHost, LocalRunBindings
    from backend.memory.keys import MemoryKeys

    class BlockB(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            if node_spec["id"] == "b":
                await asyncio.Event().wait()
            return await super().call(prompt, node_spec, ws, **kw)

    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    (tmp_path / "runs").mkdir()
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    s = team([node("a"), node("b")], [edge("a", "b")], "b")

    async def go():
        bg: set[asyncio.Task] = set()
        finished = {"called": False}
        host = LocalExecHost()
        bundle = RunBundle(structure=s, query="mid-run cancel", mode="manual", run_id="cancelmid001", source="chat")
        bindings = LocalRunBindings(
            adapter_factory=lambda e: BlockB(e),
            approvals=ApprovalQueue(),
            memory_keys=MemoryKeys(),
            on_started=lambda _h: None,
            on_finished=lambda: finished.__setitem__("called", True),
            bg_tasks=bg,
        )
        handle = host.start(bundle, bindings)
        task = next(iter(bg))
        for _ in range(500):
            if handle.runner is not None and handle.runner.node_states["b"].get("state") == "running":
                break
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return handle, finished

    handle, finished = asyncio.run(go())
    assert finished["called"] is True
    assert handle.done.is_set() is True
    assert isinstance(handle.result, dict) and handle.result["status"] == "stopped"
    assert handle.result["outcome"]["interrupted"] is True
    assert handle.result.get("source") == "chat"
    persisted = json.loads((handle.run_dir / "run.json").read_text(encoding="utf-8"))
    assert [e["node"] for e in persisted["node_executions"] if e["status"] == "ok"] == ["a"]
    assert persisted["node_states"]["b"]["state"] == "stopped"
    assert not (handle.run_dir / "live.json").exists()
    assert run_manager._disk_live_runs(set()) == []
    resumed, _ = run(s, tmp_path / "resume", resume_from=persisted)
    assert resumed["status"] == "completed"
    assert [e["node"] for e in resumed["node_executions"]] == ["b"]


def test_local_exec_host_cancel_during_after_run_keeps_run_record_and_ends_live_status(tmp_path, monkeypatch):
    """runner.run() 완료 직후 LocalExecHost 의 after_run 훅에서 취소돼도 run.json·handle.result·라이브 종료가 보존된다."""
    import json
    import shutil

    from _paths import REPO_ROOT

    from backend import run_manager, storage
    from backend.approvals import ApprovalQueue
    from backend.exec_host import RunBundle
    from backend.local_exec_host import LocalExecHost, LocalRunBindings
    from backend.memory.keys import MemoryKeys

    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    (tmp_path / "runs").mkdir()
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    s = team([node("a")], [], "a")

    async def go():
        bg: set[asyncio.Task] = set()
        finished = {"called": False}
        in_hook = asyncio.Event()

        async def slow_hook(_doc):
            in_hook.set()
            await asyncio.Event().wait()

        host = LocalExecHost()
        bundle = RunBundle(
            structure=s, query="after-run cancel", mode="manual", run_id="cancelaft001",
            source="chat", platform_agent="del",
        )
        bindings = LocalRunBindings(
            adapter_factory=lambda e: MockAdapter(e),
            approvals=ApprovalQueue(),
            memory_keys=MemoryKeys(),
            on_started=lambda _h: None,
            on_finished=lambda: finished.__setitem__("called", True),
            after_run=slow_hook,
            bg_tasks=bg,
        )
        handle = host.start(bundle, bindings)
        task = next(iter(bg))
        await asyncio.wait_for(in_hook.wait(), timeout=5.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return handle, finished

    handle, finished = asyncio.run(go())
    assert finished["called"] is True
    assert handle.done.is_set() is True
    assert isinstance(handle.result, dict) and handle.result["status"] == "completed"
    persisted = json.loads((handle.run_dir / "run.json").read_text(encoding="utf-8"))
    assert persisted["status"] == "completed"
    assert persisted.get("source") == "chat" and persisted.get("platform_agent") == "del"
    assert [e["node"] for e in persisted["node_executions"]] == ["a"]
    assert not (handle.run_dir / "live.json").exists()
    assert run_manager._disk_live_runs(set()) == []


def test_local_exec_host_cancel_before_task_starts_persists_run_json_and_closes_handle(tmp_path, monkeypatch):
    """LocalExecHost.start() 직후 `_go()` 가 시작되기도 전에 태스크가 취소돼도 run.json 저장과 핸들 정리가 한 번 수행된다."""
    import json
    import shutil

    from _paths import REPO_ROOT

    from backend import run_manager, storage
    from backend.approvals import ApprovalQueue
    from backend.exec_host import RunBundle
    from backend.local_exec_host import LocalExecHost, LocalRunBindings
    from backend.memory.keys import MemoryKeys

    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    (tmp_path / "runs").mkdir()
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    s = team([node("a")], [], "a")

    async def go():
        bg: set[asyncio.Task] = set()
        finished = {"count": 0}
        host = LocalExecHost()
        bundle = RunBundle(
            structure=s, query="pre-start cancel", mode="manual", run_id="cancelpre001",
            source="chat", platform_agent="del",
        )
        bindings = LocalRunBindings(
            adapter_factory=lambda e: MockAdapter(e),
            approvals=ApprovalQueue(),
            memory_keys=MemoryKeys(),
            on_started=lambda _h: None,
            on_finished=lambda: finished.__setitem__("count", finished["count"] + 1),
            bg_tasks=bg,
        )
        handle = host.start(bundle, bindings)
        task = next(iter(bg))
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return handle, finished

    handle, finished = asyncio.run(go())
    assert finished["count"] == 1
    assert handle.done.is_set() is True
    assert handle.runner is None
    assert isinstance(handle.result, dict) and handle.result["status"] == "stopped"
    assert handle.result["outcome"]["interrupted"] is True
    persisted = json.loads((handle.run_dir / "run.json").read_text(encoding="utf-8"))
    assert persisted["status"] == "stopped" and persisted["outcome"]["interrupted"] is True
    assert persisted.get("source") == "chat" and persisted.get("platform_agent") == "del"
    assert not (handle.run_dir / "live.json").exists()
    assert run_manager._disk_live_runs(set()) == []


def test_hanging_async_event_cb_after_single_cancel_does_not_block_checkpoint_write(tmp_path):
    """첫 취소 이후 호출되는 비동기 종료 콜백이 무한 대기하더라도 체크포인트 쓰기와 종결이 막히지 않는다."""
    import json

    class BlockB(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            if node_spec["id"] == "b":
                await asyncio.Event().wait()
            return await super().call(prompt, node_spec, ws, **kw)

    s = team([node("a"), node("b")], [edge("a", "b")], "b")

    async def go():
        async def hanging_cb(event_type, data):
            if event_type in ("node_end", "node_state", "run_end") and data.get("status") == "stopped" or (
                event_type == "node_state" and data.get("state") == "stopped"
            ):
                await asyncio.Event().wait()

        r = make_runner(s, tmp_path, factory=lambda e: BlockB(e), event_cb=hanging_cb)
        t = asyncio.create_task(r.run())
        for _ in range(500):
            if r.node_states["b"].get("state") == "running":
                break
            await asyncio.sleep(0.01)
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(t, timeout=5.0)
        return r

    r = asyncio.run(go())
    out = json.loads((r.run_dir / "run.json").read_text(encoding="utf-8"))
    assert out["status"] == "stopped" and out["outcome"]["interrupted"] is True
    assert [e["node"] for e in out["node_executions"] if e["status"] == "ok"] == ["a"]
    assert out["node_states"]["b"]["state"] == "stopped"
    assert not (r.run_dir / "live.json").exists()
    assert r._hb_closed is True


def test_cancel_in_node_end_ok_callback_keeps_node_state_done_not_stopped(tmp_path):
    """성공한 노드의 `node_end(ok)` 콜백에서 취소돼도 그 노드의 상태는 `done` 으로 유지되고 재개 시 건너뛴다."""
    import json

    s = team([node("a"), node("b")], [edge("a", "b")], "b")

    async def go():
        task_ref: list[asyncio.Task] = []
        fired = False

        async def cb(event_type, data):
            nonlocal fired
            if event_type == "node_end" and data.get("node") == "a" and data.get("status") == "ok" and not fired:
                fired = True
                task_ref[0].cancel()
                await asyncio.sleep(0)

        r = make_runner(s, tmp_path / "run1", event_cb=cb)
        t = asyncio.create_task(r.run())
        task_ref.append(t)
        with pytest.raises(asyncio.CancelledError):
            await t
        return r

    r = asyncio.run(go())
    out = json.loads((r.run_dir / "run.json").read_text(encoding="utf-8"))
    assert out["status"] == "stopped" and out["outcome"]["interrupted"] is True
    assert [e["node"] for e in out["node_executions"] if e["status"] == "ok"] == ["a"]
    assert out["node_states"]["a"]["state"] == "done"
    assert not (r.run_dir / "live.json").exists()
    resumed, _ = run(s, tmp_path / "run2", resume_from=out)
    assert resumed["status"] == "completed"
    assert [e["node"] for e in resumed["node_executions"]] == ["b"]


def test_local_exec_host_cancel_during_in_flight_record_keeps_handle_result_in_sync_with_disk(tmp_path, monkeypatch):
    """`_record` 의 `storage.update_run` 쓰기 도중 취소돼도 진행 중인 쓰기 결과를 회수해 handle.result 와 디스크를 일치시킨다."""
    import json
    import shutil
    import threading

    from _paths import REPO_ROOT

    from backend import storage
    from backend.approvals import ApprovalQueue
    from backend.exec_host import RunBundle
    from backend.local_exec_host import LocalExecHost, LocalRunBindings
    from backend.memory.keys import MemoryKeys

    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    (tmp_path / "runs").mkdir()
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    s = team([node("a")], [], "a")

    entered = threading.Event()
    release = threading.Event()
    orig_update = storage.update_run

    def slow_update(rid, fields):
        if "custom_extra" in fields:
            entered.set()
            release.wait(timeout=5.0)
        return orig_update(rid, fields)

    monkeypatch.setattr(storage, "update_run", slow_update)

    async def go():
        bg: set[asyncio.Task] = set()
        finished = {"called": False}

        async def hook(_doc):
            return {"custom_extra": "persisted-value"}

        host = LocalExecHost()
        bundle = RunBundle(structure=s, query="record cancel", mode="manual", run_id="cancelrec001")
        bindings = LocalRunBindings(
            adapter_factory=lambda e: MockAdapter(e),
            approvals=ApprovalQueue(),
            memory_keys=MemoryKeys(),
            on_started=lambda _h: None,
            on_finished=lambda: finished.__setitem__("called", True),
            after_run=hook,
            bg_tasks=bg,
        )
        handle = host.start(bundle, bindings)
        task = next(iter(bg))
        for _ in range(500):
            if entered.is_set():
                break
            await asyncio.sleep(0.01)
        assert entered.is_set()
        task.cancel()
        await asyncio.sleep(0.05)
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        return handle, finished

    handle, finished = asyncio.run(go())
    assert finished["called"] is True
    assert handle.done.is_set() is True
    persisted = json.loads((handle.run_dir / "run.json").read_text(encoding="utf-8"))
    assert persisted.get("custom_extra") == "persisted-value"
    assert handle.result.get("custom_extra") == "persisted-value"


def test_cancel_during_worktree_creation_records_late_worktree_in_run_json_without_blocking_event_loop(
    tmp_path, monkeypatch,
):
    """`git worktree add` 실행 중 run 이 취소돼도 이벤트 루프가 멈추지 않고 즉시 `stopped` 를 확정하며,
    이미 시작된 스레드가 뒤늦게 worktree 를 완성하면 삭제 경합 없이 `run.json` 의 `worktrees` 에 원자적으로 반영해
    디스크 상태와 실행 기록을 일치시킨다."""
    import json
    import subprocess
    import threading
    import time

    from backend import workspace as ws_mod

    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        subprocess.run(["git", *args], cwd=repo, check=True)
    (repo / "f.txt").write_text("base\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True)

    entered = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    orig_add = ws_mod.add_worktree

    def gated_add(repo_path, run_dir, run_id, node_id):
        entered.set()
        release.wait(timeout=10.0)
        try:
            return orig_add(repo_path, run_dir, run_id, node_id)
        finally:
            finished.set()

    monkeypatch.setattr(ws_mod, "add_worktree", gated_add)

    s = team(
        [node("w", workspace={"mode": "worktree"})],
        [],
        "w",
        policy={"workspace": "required"},
    )

    async def go():
        r = make_runner(s, tmp_path / "runs", workspace=str(repo))
        t = asyncio.create_task(r.run())
        for _ in range(500):
            if entered.is_set():
                break
            await asyncio.sleep(0.01)
        assert entered.is_set()
        t0 = time.monotonic()
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
        probe = asyncio.Event()
        asyncio.get_running_loop().call_soon(probe.set)
        await probe.wait()
        return r, time.monotonic() - t0

    r, elapsed = asyncio.run(go())
    # 루프가 생성 스레드를 기다렸다면 문(10초)이 풀릴 때까지 멈춘다 - 그보다 넉넉히 짧으면 된다
    assert elapsed < 5, f"event loop stalled for {elapsed:.3f}s during worktree cancel"
    doc = json.loads((r.run_dir / "run.json").read_text(encoding="utf-8"))
    assert doc["status"] == "stopped"
    assert not (r.run_dir / "live.json").exists()

    # 멈춰 있던 생성 스레드를 풀어 주면 뒤늦게 만들어진 worktree 가 삭제되지 않고 `run.json` 과 `final_result` 에 기록된다.
    release.set()
    assert finished.wait(timeout=10.0)
    deadline = time.monotonic() + 5.0
    persisted = {}
    while time.monotonic() < deadline:
        persisted = json.loads((r.run_dir / "run.json").read_text(encoding="utf-8"))
        if "w" in (persisted.get("worktrees") or {}):
            break
        time.sleep(0.02)
    expected_wt = str(r.run_dir / "worktrees" / "w")
    assert persisted.get("worktrees", {}).get("w") == expected_wt
    assert (r.final_result or {}).get("worktrees", {}).get("w") == expected_wt
    assert (r.run_dir / "worktrees" / "w" / "f.txt").read_text(encoding="utf-8") == "base\n"


def test_cancel_parallel_aggregations_targeting_same_node_pairs_node_start_and_node_end(tmp_path):
    """두 템플릿이 병렬 재시도에서 같은 상류 노드를 집계할 때 취소돼도 모든 `node_start` 가 1:1 `node_end` 로 닫힌다."""
    import json

    from _paths import REPO_ROOT

    from backend.executor.adapters.base import AdapterResult
    from backend.schema.validator import validate_structure

    leader_schema = {"subtasks": "list"}
    worker_schema = {"summary": "str"}
    critic_schema = {"verdict": "str"}

    def _j(nid: str, schema: dict, **kw):
        return node(nid, output_contract="structured_json", output_schema=schema, **kw)

    s = team(
        [
            node("manager"),
            _j("lead_a", leader_schema),
            _j("lead_b", leader_schema),
            _j("w1", worker_schema, is_template=True),
            _j("w2", worker_schema, is_template=True),
            _j("critic_a", critic_schema),
            _j("critic_b", critic_schema),
            node("final"),
        ],
        [
            edge("manager", "lead_a"),
            edge("manager", "lead_b"),
            edge("lead_a", "w1", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "w2", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("w1", "manager", max_iterations=1),
            edge("w2", "manager", max_iterations=1),
            edge("w1", "critic_a"),
            edge("w2", "critic_b"),
            edge("critic_a", "lead_a", condition="output.verdict == 'fail'", max_iterations=2),
            edge("critic_b", "lead_b", condition="output.verdict == 'fail'", max_iterations=2),
            edge("manager", "final"),
            edge("critic_a", "final"),
            edge("critic_b", "final"),
        ],
        "final",
        groups=[
            {"id": "leads", "nodes": ["lead_a", "lead_b"], "rounds": 1},
            {"id": "critics", "nodes": ["critic_a", "critic_b"], "rounds": 1},
        ],
    )
    assert validate_structure(s, registry_dir=REPO_ROOT / "registry").errors == []

    agg_started = asyncio.Event()
    counts: dict[str, int] = {}

    class _ParallelAggAdapter(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            nid = node_spec["id"]
            counts[nid] = counts.get(nid, 0) + 1
            n = counts[nid]
            if nid == "manager":
                # 1회차 초기 계획 + 2~3회차 첫 집계 뒤, 병렬 재시도 중 4회차 집계에서 멈춰 취소를 맞는다.
                if n >= 4:
                    agg_started.set()
                    await asyncio.sleep(60)
                return AdapterResult(text=f"mgr-{n}", duration=0.0, ok=True)
            if nid in ("lead_a", "lead_b"):
                return AdapterResult(
                    text=json.dumps({"subtasks": [f"{nid}-task-{n}"]}),
                    duration=0.0, ok=True,
                )
            if nid.startswith(("w1#", "w2#")):
                return AdapterResult(
                    text=json.dumps({"summary": f"{nid}-{n}"}),
                    duration=0.0, ok=True,
                )
            if nid in ("critic_a", "critic_b"):
                verdict = "fail" if n == 1 else "pass"
                return AdapterResult(
                    text=json.dumps({"verdict": verdict}),
                    duration=0.0, ok=True,
                )
            return AdapterResult(text="final-ok", duration=0.0, ok=True)

    async def go():
        r = make_runner(s, tmp_path / "runs", factory=lambda e: _ParallelAggAdapter(e))
        t = asyncio.create_task(r.run())
        await asyncio.wait_for(agg_started.wait(), timeout=5.0)
        # 형제 재시도 루프도 `w2 -> manager` 집계 진입점(대상 잠금 대기)까지 닿게 잠깐 양보한다.
        await asyncio.sleep(0.05)
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
        return r

    r = asyncio.run(go())
    doc = json.loads((r.run_dir / "run.json").read_text(encoding="utf-8"))
    assert doc["status"] == "stopped"
    assert not (r.run_dir / "live.json").exists()
    events = [
        json.loads(line)
        for line in (r.run_dir / "events.ndjson").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    starts = [(ev["node"], ev.get("iteration")) for ev in events if ev.get("event") == "node_start"]
    ends = [(ev["node"], ev.get("iteration")) for ev in events if ev.get("event") == "node_end"]
    mgr_starts = [pair for pair in starts if pair[0] == "manager"]
    mgr_ends = [pair for pair in ends if pair[0] == "manager"]
    assert len(mgr_starts) >= 4
    assert mgr_starts == mgr_ends, f"unpaired manager events: starts={mgr_starts} ends={mgr_ends}"
    assert sorted(starts) == sorted(ends), f"unpaired events: starts={starts} ends={ends}"


def test_cancel_general_retry_and_aggregation_targeting_same_node_pairs_node_start_and_node_end(tmp_path):
    """일반 재시도와 간접 집계가 같은 노드를 동시에 겨냥해도 노드 잠금으로 직렬화돼 `node_end` 가 유실되지 않는다."""
    import json

    from _paths import REPO_ROOT

    from backend.executor.adapters.base import AdapterResult
    from backend.schema.validator import validate_structure

    lead_schema = {"tasks_a": "list", "tasks_b": "list"}
    worker_schema = {"summary": "str"}
    critic_schema = {"verdict": "str"}

    def _j(nid: str, schema: dict, **kw):
        return node(nid, output_contract="structured_json", output_schema=schema, **kw)

    s = team(
        [
            node("manager"),
            _j("a", lead_schema),
            _j("w", worker_schema, is_template=True),
            _j("critic_m", critic_schema),
            _j("critic_a", critic_schema),
            node("final"),
        ],
        [
            edge("manager", "a"),
            edge("a", "w", spawn={"from_field": "tasks_a", "max_instances": 2}),
            edge("a", "w", spawn={"from_field": "tasks_b", "max_instances": 2}),
            edge("w", "manager", max_iterations=1),
            edge("manager", "critic_m"),
            edge("w", "critic_a"),
            edge("critic_m", "manager", condition="output.verdict == 'fail'", max_iterations=1),
            edge("critic_a", "a", condition="output.verdict == 'fail'", max_iterations=1),
            edge("manager", "final"),
            edge("critic_m", "final"),
            edge("critic_a", "final"),
        ],
        "final",
        groups=[{"id": "critics", "nodes": ["critic_m", "critic_a"], "rounds": 1}],
    )
    assert validate_structure(s, registry_dir=REPO_ROOT / "registry").errors == []

    mgr_retry_entered = asyncio.Event()
    a_workers_done = asyncio.Event()
    counts: dict[str, int] = {}

    class _RetryAndAggAdapter(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            nid = node_spec["id"]
            counts[nid] = counts.get(nid, 0) + 1
            n = counts[nid]
            if nid == "manager":
                # 1회차 초기 계획 + 2회차 첫 집계 뒤, 3회차 일반 재시도를 대기시키며 `a` 의 재스폰 집계가
                # 같은 `manager` 노드에 겹치지 않고 직렬화되는지 확인한다.
                if n == 3:
                    mgr_retry_entered.set()
                    await asyncio.wait_for(a_workers_done.wait(), timeout=5.0)
                    await asyncio.sleep(0.05)
                elif n >= 4:
                    await asyncio.sleep(60)
                return AdapterResult(text=f"mgr-{n}", duration=0.0, ok=True)
            if nid == "a":
                return AdapterResult(
                    text=json.dumps({"tasks_a": [f"A-{n}"], "tasks_b": [f"B-{n}"]}),
                    duration=0.0, ok=True,
                )
            if nid.startswith("w#"):
                if n >= 2 and nid == "w#a-tasks_b#0":
                    await asyncio.wait_for(mgr_retry_entered.wait(), timeout=5.0)
                    a_workers_done.set()
                return AdapterResult(text=json.dumps({"summary": f"{nid}-{n}"}), duration=0.0, ok=True)
            if nid in ("critic_m", "critic_a"):
                verdict = "fail" if n == 1 else "pass"
                return AdapterResult(text=json.dumps({"verdict": verdict}), duration=0.0, ok=True)
            return AdapterResult(text="final-ok", duration=0.0, ok=True)

    async def go():
        task_holder: dict[str, asyncio.Task] = {}

        async def on_event(ev_type, data):
            if ev_type == "node_start" and data.get("node") == "manager" and (data.get("iteration") or 0) >= 4:
                task_holder["task"].cancel()
                await asyncio.sleep(0)

        r = make_runner(s, tmp_path / "runs", event_cb=on_event, factory=lambda e: _RetryAndAggAdapter(e))
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r

    r = asyncio.run(go())
    doc = json.loads((r.run_dir / "run.json").read_text(encoding="utf-8"))
    assert doc["status"] == "stopped"
    assert not (r.run_dir / "live.json").exists()
    events = [
        json.loads(line)
        for line in (r.run_dir / "events.ndjson").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    starts = [(ev["node"], ev.get("iteration")) for ev in events if ev.get("event") == "node_start"]
    ends = [(ev["node"], ev.get("iteration")) for ev in events if ev.get("event") == "node_end"]
    mgr_starts = [pair for pair in starts if pair[0] == "manager"]
    mgr_ends = [pair for pair in ends if pair[0] == "manager"]
    assert len(mgr_starts) >= 4
    assert mgr_starts == mgr_ends, f"unpaired manager events: starts={mgr_starts} ends={mgr_ends}"
    assert sorted(starts) == sorted(ends), f"unpaired events: starts={starts} ends={ends}"


def test_cancel_in_retry_loop_callback_does_not_burn_unexecuted_budget_on_resume(tmp_path):
    """첫 `loop(kind='retry')` 콜백에서 취소되면 본문이 돌지 않은 회차 예산이 소진되지 않아 재개 시 재시도가 실행된다."""
    import json

    from _paths import REPO_ROOT

    from backend.executor.adapters.base import AdapterResult
    from backend.schema.validator import validate_structure

    lead_schema = {"subtasks": "list"}
    worker_schema = {"result": "str"}
    critic_schema = {"verdict": "str"}

    def _j(nid: str, schema: dict, **kw):
        return node(nid, output_contract="structured_json", output_schema=schema, **kw)

    s = team(
        [
            _j("a", lead_schema),
            _j("w", worker_schema, is_template=True),
            _j("critic", critic_schema),
            node("synth"),
        ],
        [
            edge("a", "w", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("w", "critic"),
            edge("critic", "a", condition="output.verdict == 'fail'", max_iterations=1),
            edge("w", "synth"),
            edge("critic", "synth"),
        ],
        "synth",
    )
    assert validate_structure(s, registry_dir=REPO_ROOT / "registry").errors == []

    class _RetryBudgetAdapter(MockAdapter):
        def __init__(self, entry, *, critic_verdicts: list[str]):
            super().__init__(entry)
            self._verdicts = list(critic_verdicts)
            self.calls: list[str] = []

        async def call(self, prompt, node_spec, ws, **kw):
            nid = node_spec["id"]
            self.calls.append(nid)
            if nid == "a":
                return AdapterResult(text=json.dumps({"subtasks": [f"T{len(self.calls)}"]}), duration=0.0, ok=True)
            if nid.startswith("w#"):
                return AdapterResult(text=json.dumps({"result": f"{nid}:ok"}), duration=0.0, ok=True)
            if nid == "critic":
                v = self._verdicts.pop(0) if len(self._verdicts) > 1 else self._verdicts[0]
                return AdapterResult(text=json.dumps({"verdict": v}), duration=0.0, ok=True)
            return AdapterResult(text="synth-ok", duration=0.0, ok=True)

    async def _cancel_on_retry_loop():
        task_holder: dict[str, asyncio.Task] = {}

        async def on_event(ev_type, data):
            if ev_type == "loop" and data.get("kind") == "retry":
                task_holder["task"].cancel()
                await asyncio.sleep(0)

        r = make_runner(
            s, tmp_path / "runs",
            event_cb=on_event,
            factory=lambda e: _RetryBudgetAdapter(e, critic_verdicts=["fail", "pass"]),
        )
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    out1 = asyncio.run(_cancel_on_retry_loop())
    assert out1 is not None and out1["status"] == "stopped"
    # 본문이 한 번도 돌지 않았으므로 `critic->a` 회차 예산이 0으로 유지된다.
    assert out1["loop_counts"].get("critic->a", 0) == 0

    box2: list[_RetryBudgetAdapter] = []

    def f2(entry):
        a = _RetryBudgetAdapter(entry, critic_verdicts=["pass"])
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "runs", factory=f2, resume_from=out1)
    assert out2["status"] == "completed"
    assert "a" in box2[0].calls and "w#0" in box2[0].calls and "critic" in box2[0].calls and "synth" in box2[0].calls
    assert out2["loop_counts"].get("critic->a") == 1


def test_cancel_during_aggregation_while_general_retry_waits_on_lock_does_not_burn_retry_budget(tmp_path):
    """일반 재시도가 노드 잠금에서 대기하는 동안 같은 노드의 집계가 끝나며 취소돼도 미시작 재시도의 예산이 소진되지 않는다."""
    import json

    from _paths import REPO_ROOT

    from backend.executor.adapters.base import AdapterResult
    from backend.schema.validator import validate_structure

    lead_schema = {"tasks_a": "list", "tasks_b": "list"}
    worker_schema = {"summary": "str"}
    critic_schema = {"verdict": "str"}

    def _j(nid: str, schema: dict, **kw):
        return node(nid, output_contract="structured_json", output_schema=schema, **kw)

    s = team(
        [
            node("manager"),
            _j("a", lead_schema),
            _j("w", worker_schema, is_template=True),
            _j("critic_m", critic_schema),
            _j("critic_a", critic_schema),
            node("final"),
        ],
        [
            edge("manager", "a"),
            edge("a", "w", spawn={"from_field": "tasks_a", "max_instances": 2}),
            edge("a", "w", spawn={"from_field": "tasks_b", "max_instances": 2}),
            edge("w", "manager", max_iterations=1),
            edge("manager", "critic_m"),
            edge("w", "critic_a"),
            edge("critic_m", "manager", condition="output.verdict == 'fail'", max_iterations=1),
            edge("critic_a", "a", condition="output.verdict == 'fail'", max_iterations=1),
            edge("manager", "final"),
            edge("critic_m", "final"),
            edge("critic_a", "final"),
        ],
        "final",
        groups=[{"id": "critics", "nodes": ["critic_m", "critic_a"], "rounds": 1}],
    )
    assert validate_structure(s, registry_dir=REPO_ROOT / "registry").errors == []

    agg2_entered = asyncio.Event()
    retry_waiting = asyncio.Event()
    counts: dict[str, int] = {}

    class _AggFirstAdapter(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            nid = node_spec["id"]
            counts[nid] = counts.get(nid, 0) + 1
            n = counts[nid]
            if nid == "manager":
                if n == 3:
                    agg2_entered.set()
                    await asyncio.wait_for(retry_waiting.wait(), timeout=5.0)
                    await asyncio.sleep(0.05)
                return AdapterResult(text=f"mgr-{n}", duration=0.0, ok=True)
            if nid == "a":
                return AdapterResult(
                    text=json.dumps({"tasks_a": [f"A-{n}"], "tasks_b": [f"B-{n}"]}),
                    duration=0.0, ok=True,
                )
            if nid.startswith("w#"):
                return AdapterResult(text=json.dumps({"summary": f"{nid}-{n}"}), duration=0.0, ok=True)
            if nid in ("critic_m", "critic_a"):
                verdict = "fail" if n == 1 else "pass"
                return AdapterResult(text=json.dumps({"verdict": verdict}), duration=0.0, ok=True)
            return AdapterResult(text="final-ok", duration=0.0, ok=True)

    async def go():
        task_holder: dict[str, asyncio.Task] = {}

        async def on_event(ev_type, data):
            if ev_type == "loop" and data.get("edge") == "critic_m->manager":
                # 일반 재시도가 집계가 잠금을 잡은 뒤에 잠금 대기로 들어가게 한다.
                await asyncio.wait_for(agg2_entered.wait(), timeout=5.0)
                retry_waiting.set()
            if (ev_type == "node_end" and data.get("node") == "manager"
                    and data.get("status") == "ok" and (data.get("iteration") or 0) == 3):
                task_holder["task"].cancel()
                await asyncio.sleep(0)

        r = make_runner(s, tmp_path / "runs", event_cb=on_event, factory=lambda e: _AggFirstAdapter(e))
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    out = asyncio.run(go())
    assert out is not None and out["status"] == "stopped"
    # `manager` 3회차는 `w -> manager` 집계 한 건뿐이고 `critic_m -> manager` 재시도는 시작조차 못 했으므로 예산은 0이다.
    assert out["loop_counts"].get("critic_m->manager", 0) == 0


def test_serialized_aggregation_and_general_retry_produce_strictly_monotonic_iterations(tmp_path):
    """노드 잠금으로 직렬화된 집계와 일반 재시도가 같은 `manager` 를 연속 실행해도 회차 번호가 중복되지 않는다."""
    import json

    from _paths import REPO_ROOT

    from backend.executor.adapters.base import AdapterResult
    from backend.schema.validator import validate_structure

    lead_schema = {"tasks_a": "list", "tasks_b": "list"}
    worker_schema = {"summary": "str"}
    critic_schema = {"verdict": "str"}

    def _j(nid: str, schema: dict, **kw):
        return node(nid, output_contract="structured_json", output_schema=schema, **kw)

    s = team(
        [
            node("manager"),
            _j("a", lead_schema),
            _j("w", worker_schema, is_template=True),
            _j("critic_m", critic_schema),
            _j("critic_a", critic_schema),
            node("final"),
        ],
        [
            edge("manager", "a"),
            edge("a", "w", spawn={"from_field": "tasks_a", "max_instances": 2}),
            edge("a", "w", spawn={"from_field": "tasks_b", "max_instances": 2}),
            edge("w", "manager", max_iterations=1),
            edge("manager", "critic_m"),
            edge("w", "critic_a"),
            edge("critic_m", "manager", condition="output.verdict == 'fail'", max_iterations=1),
            edge("critic_a", "a", condition="output.verdict == 'fail'", max_iterations=1),
            edge("manager", "final"),
            edge("critic_m", "final"),
            edge("critic_a", "final"),
        ],
        "final",
        groups=[{"id": "critics", "nodes": ["critic_m", "critic_a"], "rounds": 1}],
    )
    assert validate_structure(s, registry_dir=REPO_ROOT / "registry").errors == []

    agg2_loop_entered = asyncio.Event()
    retry_proposed = asyncio.Event()
    counts: dict[str, int] = {}

    class _MonoAdapter(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            nid = node_spec["id"]
            counts[nid] = counts.get(nid, 0) + 1
            n = counts[nid]
            if nid == "manager":
                return AdapterResult(text=f"mgr-{n}", duration=0.0, ok=True)
            if nid == "a":
                return AdapterResult(
                    text=json.dumps({"tasks_a": [f"A-{n}"], "tasks_b": [f"B-{n}"]}),
                    duration=0.0, ok=True,
                )
            if nid.startswith("w#"):
                return AdapterResult(text=json.dumps({"summary": f"{nid}-{n}"}), duration=0.0, ok=True)
            if nid in ("critic_m", "critic_a"):
                verdict = "fail" if n == 1 else "pass"
                return AdapterResult(text=json.dumps({"verdict": verdict}), duration=0.0, ok=True)
            return AdapterResult(text="final-ok", duration=0.0, ok=True)

    async def go():
        agg_loops = 0

        async def on_event(ev_type, data):
            nonlocal agg_loops
            if ev_type == "loop" and data.get("edge") == "w->manager":
                agg_loops += 1
                if agg_loops == 2:
                    # 집계가 잠금 안에서 `loop` 를 낸 채 멈춘 동안 일반 재시도가 회차를 계산해 잠금에서 대기하게 한다.
                    agg2_loop_entered.set()
                    await asyncio.wait_for(retry_proposed.wait(), timeout=5.0)
                    await asyncio.sleep(0.05)
            elif ev_type == "loop" and data.get("edge") == "critic_m->manager":
                await asyncio.wait_for(agg2_loop_entered.wait(), timeout=5.0)
                retry_proposed.set()

        r = make_runner(s, tmp_path / "runs", event_cb=on_event, factory=lambda e: _MonoAdapter(e))
        return await r.run()

    out = asyncio.run(go())
    assert out["status"] == "completed"
    mgr_iters = [e["iteration"] for e in out["node_executions"] if e["node"] == "manager"]
    assert mgr_iters == sorted(mgr_iters) and len(mgr_iters) == len(set(mgr_iters)), mgr_iters
    assert mgr_iters == [1, 2, 3, 4], mgr_iters


def test_cancel_in_dispatch_return_loop_callback_preserves_budget_for_supervisor_review_on_resume(tmp_path):
    """`loop(kind='dispatch')` 콜백에서 취소돼도 감독자 재호출 전 예산이 소진되지 않아 재개 시 finish 에 도달한다."""
    import json

    from _paths import REPO_ROOT

    from backend.executor.adapters.base import AdapterResult
    from backend.schema.validator import validate_structure

    mgr_schema = {"next": "lead|done", "reason": "str"}

    def _j(nid: str, schema: dict, **kw):
        return node(nid, output_contract="structured_json", output_schema=schema, **kw)

    s = team(
        [
            _j("manager", mgr_schema, dispatch=True),
            node("lead"),
            node("finish"),
        ],
        [
            edge("manager", "lead", condition="output.next == 'lead'"),
            edge("lead", "manager", max_iterations=1),
            edge("manager", "finish", condition="output.next == 'done'"),
        ],
        "finish",
    )
    assert validate_structure(s, registry_dir=REPO_ROOT / "registry").errors == []

    class _DispatchAdapter(MockAdapter):
        def __init__(self, entry, *, mgr_plans: list[dict]):
            super().__init__(entry)
            self._mgr = list(mgr_plans)
            self.calls: list[str] = []

        async def call(self, prompt, node_spec, ws, **kw):
            nid = node_spec["id"]
            self.calls.append(nid)
            if nid == "manager":
                plan = self._mgr.pop(0) if len(self._mgr) > 1 else self._mgr[0]
                return AdapterResult(text=json.dumps(plan), duration=0.0, ok=True)
            return AdapterResult(text=f"{nid}-ok", duration=0.0, ok=True)

    async def _cancel_on_dispatch_loop():
        task_holder: dict[str, asyncio.Task] = {}

        async def on_event(ev_type, data):
            if ev_type == "loop" and data.get("kind") == "dispatch":
                task_holder["task"].cancel()
                await asyncio.sleep(0)

        r = make_runner(
            s, tmp_path / "runs",
            event_cb=on_event,
            factory=lambda e: _DispatchAdapter(e, mgr_plans=[
                {"next": "lead", "reason": "go"},
                {"next": "done", "reason": "finish"},
            ]),
        )
        t = asyncio.create_task(r.run())
        task_holder["task"] = t
        with pytest.raises(asyncio.CancelledError):
            await t
        return r.final_result

    out1 = asyncio.run(_cancel_on_dispatch_loop())
    assert out1 is not None and out1["status"] == "stopped"
    assert out1["loop_counts"].get("lead->manager", 0) == 0

    box2: list[_DispatchAdapter] = []

    def f2(entry):
        a = _DispatchAdapter(entry, mgr_plans=[{"next": "done", "reason": "reviewed"}])
        box2.append(a)
        return a

    out2, _ = run(s, tmp_path / "runs", factory=f2, resume_from=out1)
    assert out2["status"] == "completed", out2
    assert not out2["outcome"]["unresolved"]
    assert "manager" in box2[0].calls and "finish" in box2[0].calls


def test_local_exec_host_cancel_before_start_on_resume_preserves_spawn_checkpoints(tmp_path, monkeypatch):
    """`LocalExecHost.start()` 로 재개한 태스크를 시작 전 즉시 취소해도 완료된 팬아웃 체크포인트가 보존된다."""
    import json
    import shutil

    from _paths import REPO_ROOT

    from backend import storage
    from backend.approvals import ApprovalQueue
    from backend.exec_host import RunBundle
    from backend.executor.adapters.base import AdapterResult
    from backend.local_exec_host import LocalExecHost, LocalRunBindings
    from backend.memory.keys import MemoryKeys

    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    runs_root = tmp_path / "runs"
    runs_root.mkdir()
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: runs_root)

    lead_schema = {"subtasks": "list", "final_answer": "str"}
    worker_schema = {"result": "str"}
    s = team(
        [
            node("lead_a", output_contract="structured_json", output_schema=lead_schema),
            node("lead_b", output_contract="structured_json", output_schema=lead_schema),
            node("worker", output_contract="structured_json", output_schema=worker_schema, is_template=True),
            node("synth"),
        ],
        [
            edge("lead_a", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("lead_b", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
            edge("worker", "synth"),
        ],
        "synth",
    )

    class _TwoFanoutAdapter(MockAdapter):
        def __init__(self, entry, *, fail_nodes=None):
            super().__init__(entry, fail_nodes=fail_nodes)
            self._fail_nodes = set(fail_nodes or ())
            self.calls: list[str] = []

        async def call(self, prompt, node_spec, ws, **kw):
            nid = node_spec["id"]
            self.calls.append(nid)
            if nid in self._fail_nodes:
                return AdapterResult(text="", duration=0.0, ok=False, error="fail")
            if nid == "lead_a":
                return AdapterResult(text=json.dumps({"subtasks": ["A0"], "final_answer": ""}), duration=0.0, ok=True)
            if nid == "lead_b":
                return AdapterResult(text=json.dumps({"subtasks": ["B0"], "final_answer": ""}), duration=0.0, ok=True)
            if nid.startswith("worker#"):
                return AdapterResult(text=json.dumps({"result": f"{nid}:done"}), duration=0.0, ok=True)
            return AdapterResult(text="synth-ok", duration=0.0, ok=True)

    out1, _ = run(s, runs_root, factory=lambda e: _TwoFanoutAdapter(e, fail_nodes={"synth"}))
    assert out1["status"] == "failed"
    assert len(out1.get("spawn_checkpoints") or {}) == 2

    async def _cancel_before_start():
        bg: set[asyncio.Task] = set()
        host = LocalExecHost()
        bundle = RunBundle(
            structure=s,
            query="q",
            mode="manual",
            run_id="rescancel001",
        )
        bindings = LocalRunBindings(
            adapter_factory=lambda e: _TwoFanoutAdapter(e),
            approvals=ApprovalQueue(),
            memory_keys=MemoryKeys(),
            on_started=lambda _h: None,
            on_finished=lambda: None,
            resume_from=out1,
            bg_tasks=bg,
        )
        handle = host.start(bundle, bindings)
        task = next(iter(bg))
        # 이벤트 루프에 제어를 넘기기 전에 즉시 취소한다.
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return handle

    handle = asyncio.run(_cancel_before_start())
    assert isinstance(handle.result, dict)
    assert handle.result["status"] == "stopped"
    assert len(handle.result.get("spawn_checkpoints") or {}) == 2
    assert handle.result["node_states"]["lead_a"]["reason"] == "resume"
    assert handle.result["node_states"]["lead_b"]["reason"] == "resume"
    on_disk = json.loads((handle.run_dir / "run.json").read_text(encoding="utf-8"))
    assert len(on_disk.get("spawn_checkpoints") or {}) == 2

    box3: list[_TwoFanoutAdapter] = []

    def f3(entry):
        a = _TwoFanoutAdapter(entry)
        box3.append(a)
        return a

    out3, _ = run(s, runs_root, factory=f3, resume_from=on_disk)
    assert out3["status"] == "completed"
    assert box3[0].calls == ["synth"], box3[0].calls



def test_worktree_direct_checkout_preserves_submodules_branch_hooks_and_reftable(tmp_path):
    """`add_worktree` 는 최종 경로에 직접 `git worktree add -b` 로 체크아웃하므로:
    1) `post-checkout` 훅에서 `git submodule update --init` 으로 초기화한 서브모듈이 깨지지 않고,
    2) `git symbolic-ref -q --short HEAD` 를 요구하는 브랜치 의존 훅도 정상 실행되며,
    3) `--ref-format=reftable` 저장소에서도 정상 동작한다."""
    import os
    import subprocess

    from backend import workspace as ws_mod

    # 1) 서브모듈 초기화 + 브랜치 검증 `post-checkout` 훅 테스트
    sub_repo = tmp_path / "sub_origin"
    sub_repo.mkdir()
    for args in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        subprocess.run(["git", *args], cwd=sub_repo, check=True)
    (sub_repo / "lib.txt").write_text("sub v1\n", encoding="utf-8")
    subprocess.run(["git", "add", "lib.txt"], cwd=sub_repo, check=True)
    subprocess.run(["git", "commit", "-qm", "sub0"], cwd=sub_repo, check=True)

    repo = tmp_path / "repo_sub"
    repo.mkdir()
    for args in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        subprocess.run(["git", *args], cwd=repo, check=True)
    (repo / "README.md").write_text("root v1\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "c0"], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "protocol.file.allow=always", "submodule", "add", "-q", sub_repo.as_posix(), "vendor/sub"],
        cwd=repo, check=True,
    )
    subprocess.run(["git", "commit", "-qm", "add submodule"], cwd=repo, check=True)

    hook_log = tmp_path / "hook_branches.log"
    hook = repo / ".git" / "hooks" / "post-checkout"
    hook.write_text(
        "#!/bin/sh\n"
        "br=$(git symbolic-ref -q --short HEAD) || exit 1\n"
        f'echo "$br" >> "{hook_log.as_posix()}"\n'
        "git -c protocol.file.allow=always submodule update --init --recursive -q || exit 1\n",
        encoding="utf-8", newline="\n",
    )
    os.chmod(hook, 0o755)

    rid = "subhook001"
    wt = ws_mod.add_worktree(repo, tmp_path / "runs" / f"run_{rid}", rid, "w")
    assert f"nabla/{rid}/w" in hook_log.read_text(encoding="utf-8").splitlines()
    assert (wt / "vendor" / "sub" / "lib.txt").read_text(encoding="utf-8") == "sub v1\n"
    st = subprocess.run(["git", "status", "--porcelain"], cwd=wt, capture_output=True, text=True, check=False)
    assert st.returncode == 0, st.stderr
    sub_st = subprocess.run(
        ["git", "status", "--porcelain"], cwd=wt / "vendor" / "sub", capture_output=True, text=True, check=False,
    )
    assert sub_st.returncode == 0, sub_st.stderr

    # 2) `--ref-format=reftable` 저장소
    repo_rt = tmp_path / "repo_reftable"
    repo_rt.mkdir()
    init_r = subprocess.run(
        ["git", "init", "-q", "--ref-format=reftable"], cwd=repo_rt, capture_output=True, text=True, check=False,
    )
    if init_r.returncode == 0:
        for args in (["config", "user.email", "t@t"], ["config", "user.name", "t"]):
            subprocess.run(["git", *args], cwd=repo_rt, check=True)
        (repo_rt / "a.txt").write_text("rt\n", encoding="utf-8")
        subprocess.run(["git", "add", "a.txt"], cwd=repo_rt, check=True)
        subprocess.run(["git", "commit", "-qm", "rt0"], cwd=repo_rt, check=True)
        c0_rt = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=repo_rt, capture_output=True, text=True, check=True,
        ).stdout.strip()
        rid_rt = "reftable01"
        wt_rt = ws_mod.add_worktree(repo_rt, tmp_path / "runs" / f"run_{rid_rt}", rid_rt, "w")
        assert subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=wt_rt, capture_output=True, text=True, check=True,
        ).stdout.strip() == c0_rt
        assert subprocess.run(
            ["git", "symbolic-ref", "-q", "HEAD"], cwd=wt_rt, capture_output=True, text=True, check=True,
        ).stdout.strip() == f"refs/heads/nabla/{rid_rt}/w"


def test_worktree_never_deletes_preexisting_branch_foreign_files_or_other_worktrees(tmp_path, monkeypatch):
    """`add_worktree` 와 취소 경로는 기존 브랜치·외부 파일·다른 worktree 를 절대 삭제하지 않으며,
    타임아웃은 `WorkspaceError` 로 감싸 러너가 공유 폴더로 안전하게 폴백한다."""
    import json
    import subprocess
    import threading
    import time

    from backend import workspace as ws_mod

    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        subprocess.run(["git", *args], cwd=repo, check=True)
    (repo / "README.md").write_text("v1\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "c0"], cwd=repo, check=True)
    c0 = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()
    subprocess.run(["git", "branch", "other-branch", c0], cwd=repo, check=True)

    # 1) 경합 중 다른 브랜치의 worktree 와 미커밋 파일이 `dest` 를 점유하면 실패 시에도 보존된다.
    rid1 = "otherwt001"
    run_dir1 = tmp_path / "runs" / f"run_{rid1}"
    dest1 = run_dir1 / "worktrees" / "w"
    orig_git = ws_mod._git
    hijacked = {"done": False}

    def hijack_before_add(repo_path, *args, **kw):
        if len(args) >= 2 and args[0] == "worktree" and args[1] == "add" and not hijacked["done"]:
            hijacked["done"] = True
            orig_git(repo_path, "worktree", "add", str(dest1), "other-branch")
            (dest1 / "keep_other.txt").write_text("other worktree dirty file\n", encoding="utf-8")
        return orig_git(repo_path, *args, **kw)

    monkeypatch.setattr(ws_mod, "_git", hijack_before_add)
    with pytest.raises(ws_mod.WorkspaceError):
        ws_mod.add_worktree(repo, run_dir1, rid1, "w")
    assert (dest1 / "keep_other.txt").read_text(encoding="utf-8") == "other worktree dirty file\n"

    # 2) 기존 브랜치가 있을 때 attach 중 취소돼도 기존 브랜치가 보존되고 늦게 완료된 worktree 가 `run.json` 에 기록된다.
    monkeypatch.setattr(ws_mod, "_git", orig_git)
    rid2 = "prebr00001"
    pre_branch = f"nabla/{rid2}/w"
    subprocess.run(["git", "branch", pre_branch, c0], cwd=repo, check=True)
    entered = threading.Event()
    release = threading.Event()
    done_th = threading.Event()
    orig_add = ws_mod.add_worktree

    def gated_add(repo_path, run_dir, rid, node_id):
        entered.set()
        release.wait(timeout=10.0)
        try:
            return orig_add(repo_path, run_dir, rid, node_id)
        finally:
            done_th.set()

    monkeypatch.setattr(ws_mod, "add_worktree", gated_add)
    s = team([node("w", workspace={"mode": "worktree"})], [], "w", policy={"workspace": "required"})

    async def go():
        r = make_runner(s, tmp_path / "runs", workspace=str(repo), run_id=rid2)
        t = asyncio.create_task(r.run())
        for _ in range(500):
            if entered.is_set():
                break
            await asyncio.sleep(0.01)
        assert entered.is_set()
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
        return r

    r2 = asyncio.run(go())
    release.set()
    assert done_th.wait(timeout=10.0)
    deadline = time.monotonic() + 5.0
    doc2 = {}
    while time.monotonic() < deadline:
        doc2 = json.loads((r2.run_dir / "run.json").read_text(encoding="utf-8"))
        if "w" in (doc2.get("worktrees") or {}):
            break
        time.sleep(0.02)
    assert doc2.get("worktrees", {}).get("w") == str(r2.run_dir / "worktrees" / "w")
    kept = subprocess.run(
        ["git", "rev-parse", "--verify", f"refs/heads/{pre_branch}"],
        cwd=repo, capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert kept == c0

    # 3) `git worktree add` 타임아웃은 `WorkspaceError` 로 변환돼 러너가 공유 폴더로 폴백한다.
    monkeypatch.undo()
    monkeypatch.setattr(
        ws_mod, "_git",
        lambda rp, *a, **kw: (_ for _ in ()).throw(subprocess.TimeoutExpired(cmd=["git", *a], timeout=1))
        if len(a) >= 2 and a[0] == "worktree" and a[1] == "add" else orig_git(rp, *a, **kw),
    )
    out_tmo, _ = run(s, tmp_path / "runs", workspace=str(repo), run_id="wttmo00001")
    assert out_tmo["status"] == "completed"
    assert "w" in (out_tmo.get("worktree_errors") or {})


def test_late_worktree_record_serializes_with_storage_set_rating_and_invalidates_cache(tmp_path, monkeypatch):
    """취소 뒤 늦게 완료된 worktree 기록(`_record_late_worktree`)과 `storage.set_rating` 이 겹쳐도
    `storage._RUN_JSON_LOCK` 으로 직렬화돼 평점과 worktree 경로가 모두 보존되고 캐시가 무효화된다."""
    import json
    import subprocess
    import threading
    import time

    from backend import storage
    from backend import workspace as ws_mod

    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        subprocess.run(["git", *args], cwd=repo, check=True)
    (repo / "README.md").write_text("v1\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "c0"], cwd=repo, check=True)

    runs_root = tmp_path / "runs"
    runs_root.mkdir()
    monkeypatch.setattr(storage, "runs_dir", lambda: runs_root)

    entered = threading.Event()
    release = threading.Event()
    done_th = threading.Event()
    orig_add = ws_mod.add_worktree

    def gated_add(repo_path, run_dir, rid, node_id):
        entered.set()
        release.wait(timeout=10.0)
        try:
            return orig_add(repo_path, run_dir, rid, node_id)
        finally:
            done_th.set()

    monkeypatch.setattr(ws_mod, "add_worktree", gated_add)
    run_id = "raterace01"
    s = team([node("w", workspace={"mode": "worktree"})], [], "w", policy={"workspace": "required"})

    async def go():
        r = make_runner(s, runs_root, workspace=str(repo), run_id=run_id)
        t = asyncio.create_task(r.run())
        for _ in range(500):
            if entered.is_set():
                break
            await asyncio.sleep(0.01)
        assert entered.is_set()
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
        return r

    r = asyncio.run(go())
    # 캐시에 초기 run.json 을 올려 둔 뒤, 늦은 worktree 완료와 평점 저장을 동시에 실행한다.
    assert storage.get_run(run_id) is not None
    rating_err: list[BaseException] = []

    def save_rating():
        try:
            storage.set_rating(run_id, 5, "keep this rating")
        except BaseException as exc:
            rating_err.append(exc)

    th_rate = threading.Thread(target=save_rating, daemon=True)
    th_rate.start()
    release.set()
    th_rate.join(timeout=10.0)
    assert not rating_err, rating_err
    assert done_th.wait(timeout=10.0)
    deadline = time.monotonic() + 5.0
    disk = {}
    while time.monotonic() < deadline:
        disk = json.loads((r.run_dir / "run.json").read_text(encoding="utf-8"))
        if "w" in (disk.get("worktrees") or {}) and disk.get("rating") == 5:
            break
        time.sleep(0.02)
    assert disk.get("rating") == 5 and disk.get("rating_comment") == "keep this rating"
    assert disk.get("worktrees", {}).get("w") == str(r.run_dir / "worktrees" / "w")
    loaded = storage.get_run(run_id)
    assert loaded is not None
    assert loaded.get("rating") == 5
    assert loaded.get("worktrees", {}).get("w") == str(r.run_dir / "worktrees" / "w")
