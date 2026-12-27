"""노드 상태·타임스탬프·events.ndjson·run.json schema 2 (D108 · M2)."""
from __future__ import annotations

import json
from pathlib import Path

from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, events_of, node, run, team


def _pipeline():
    return team([node("a"), node("b")], [edge("a", "b")], "b")


def test_run_json_has_schema_2_and_terminal_states(tmp_path):
    out, r = run(_pipeline(), tmp_path)
    assert out["status"] == "completed"
    assert out["schema"] == 2
    assert Path(out["events_file"]).is_absolute() and out["events_file"].endswith("events.ndjson")
    assert Path(out["events_file"]).is_file() and out["run_dir"] == str(r.run_dir)
    assert set(out["node_states"]) == {"a", "b"}
    for st in out["node_states"].values():
        assert st["state"] == "done" and st["started_at"] and st["ended_at"]
    # 옛 키는 그대로다(불변식 5 — 추가만)
    for k in ("run_id", "node_executions", "loop_counts", "final_output", "totals", "status"):
        assert k in out


def test_events_ndjson_records_transitions_with_timestamps(tmp_path):
    out, r = run(_pipeline(), tmp_path)
    evs = events_of(r)
    assert evs, "events.ndjson 이 비어 있다"
    assert all("ts" in e and e["ts"].endswith("Z") for e in evs)
    seq = [e["state"] for e in evs if e["event"] == "node_state" and e["node"] == "a"]
    assert seq == ["queued", "running", "done"], seq
    starts = [e for e in evs if e["event"] == "node_start"]
    assert starts and all("agent_id" in e and "iteration" in e for e in starts)
    assert [e["event"] for e in evs][0] == "run_start"
    assert [e["event"] for e in evs][-1] == "run_end"
    # run_start 는 구조 스냅샷을 ndjson 에 안 싣는다(run.json 이 든다) — 상태 스냅샷만
    assert "structure" not in evs[0] and evs[0]["node_states"]["a"]["state"] == "idle"


def test_node_output_events_flow_from_adapter_progress(tmp_path):
    class Streaming(MockAdapter):
        async def call(self, prompt, node_spec, workspace_dir, *, on_progress=None, **kw):
            if on_progress:
                on_progress({"kind": "think", "text": "hmm", "node": node_spec["id"]})
                on_progress({"kind": "write", "tool": "Edit", "target": "a.py", "node": node_spec["id"]})
            return await super().call(prompt, node_spec, workspace_dir, on_progress=on_progress, **kw)

    seen = []
    out, r = run(_pipeline(), tmp_path, factory=lambda e: Streaming(e),
                 event_cb=lambda t, d: seen.append((t, d)))
    outs = [d for t, d in seen if t == "node_output"]
    assert [o["kind"] for o in outs if o["node"] == "a"] == ["think", "write"]
    assert outs[0]["ts"] and outs[0]["iteration"] == 1
    assert [e for e in events_of(r) if e["event"] == "node_output"]


def test_failed_node_state_carries_reason(tmp_path):
    s = team([node("a"), node("b")], [edge("a", "b")], "b", policy={"on_node_failure": "skip"})
    out, r = run(s, tmp_path, factory=lambda e: MockAdapter(e, fail_nodes={"a"}))
    assert out["node_states"]["a"]["state"] == "failed"
    assert out["node_states"]["a"]["reason"].startswith("errored")
    assert out["node_states"]["b"]["state"] == "done"


def test_timeout_maps_to_failed_with_timeout_reason(tmp_path):
    s = team([node("a", timeout_seconds=1)], [], "a")
    out, r = run(s, tmp_path, factory=lambda e: MockAdapter(e, hang_nodes={"a"}))
    assert out["node_states"]["a"] == {**out["node_states"]["a"], "state": "failed", "reason": "timeout"}


def test_a_call_without_a_limit_gets_half_an_hour_and_null_is_none(tmp_path):
    """5분이 기본이던 때에는 일하던 멤버가 끊기고 그 일이 통째로 사라졌다."""
    given = {}

    class Timed(MockAdapter):
        async def call(self, prompt, node_spec, workspace_dir, **kw):
            given[node_spec["id"]] = kw.get("timeout")
            return await super().call(prompt, node_spec, workspace_dir, **kw)

    nodes = [node("a"), node("b", timeout_seconds=60), node("c", timeout_seconds=None)]
    nodes[0].pop("timeout_seconds", None)
    run(team(nodes, [edge("a", "b"), edge("b", "c")], "c"), tmp_path, factory=lambda e: Timed(e))
    assert given == {"a": 1800, "b": 60, "c": None}


def test_stop_marks_state_stopped(tmp_path):
    class Slow(MockAdapter):
        async def call(self, prompt, node_spec, workspace_dir, **kw):
            import asyncio
            await asyncio.sleep(0.05)
            return AdapterResult(text="late", duration=0.05, tokens={"input": 1, "output": 1})

    import asyncio

    async def go():
        from _m2_helpers import make_runner
        r = make_runner(_pipeline(), tmp_path, factory=lambda e: Slow(e))
        task = asyncio.create_task(r.run())
        await asyncio.sleep(0.01)
        r.request_stop()
        return await task, r

    out, r = asyncio.run(go())
    assert out["status"] == "stopped"
    assert out["node_states"]["a"]["state"] == "stopped"
    assert out["node_states"]["a"]["reason"] == "stopped_by_user"


def test_branch_skip_is_a_skipped_state(tmp_path):
    router = node("r", output_contract="structured_json", output_schema={"route": "x|y"})
    s = team([router, node("x"), node("y")],
             [edge("r", "x", condition="output.route == 'x'"), edge("r", "y", condition="output.route == 'y'")],
             "x")
    s["graph"]["final_outputs"] = ["x", "y"]
    out, r = run(s, tmp_path)
    assert out["node_states"]["y"]["state"] == "skipped"
    assert out["node_states"]["y"]["reason"] == "branch"
    assert out["node_states"]["x"]["state"] == "done"
