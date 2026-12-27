"""`GET /api/runs/{id}` 는 도는 중인 run 의 노드 상태(`node_states`)도 준다.

예전엔 도는 중 응답이 이벤트만 줬다 — 스트림이 끊겨 폴링으로 붙은 화면은 이벤트를 처음부터 다시 접기 전까지 어느 노드가
돌고 있는지 몰랐다. 응답은 runner 의 살아 있는 사전이 아니라 사본이어야 한다(핸들러는 스레드 풀, runner 는 이벤트 루프).
"""
from __future__ import annotations

import asyncio
import shutil

import pytest
from httpx import ASGITransport, AsyncClient

from backend import storage
from backend.executor.adapters.mock import MockAdapter
from backend.main import create_app
from backend.run_manager import RunHandle

from _paths import REPO_ROOT
from _optional import needs_seed_roster

GATE: dict[str, asyncio.Event] = {}


class BlockingMock(MockAdapter):
    async def call(self, prompt, node_spec, workspace_dir, **kw):
        ev = GATE.get("gate")
        if ev is not None:
            await ev.wait()
        return await super().call(prompt, node_spec, workspace_dir, **kw)


@pytest.fixture
def app(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    from backend import roster

    monkeypatch.setattr(roster, "default_transport", lambda doc: "headless")
    (tmp_path / "runs").mkdir(parents=True, exist_ok=True)
    (tmp_path / "structures").mkdir(parents=True, exist_ok=True)
    a = create_app()
    a.state.adapter_factory = lambda entry: BlockingMock(entry)
    GATE.clear()
    return a


def _c(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


def _team(sid="livestates"):
    return {"meta": {"id": sid, "name": "live states", "version": 1, "status": "testing"},
            "graph": {"nodes": [{"id": "one", "agent_ref": "claude", "role_prompt": "do", "transport": "headless"}],
                      "edges": [], "parallel_groups": [], "final_output": "one"},
            "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0}}


async def _until(pred, tries=400):
    for _ in range(tries):
        if pred():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("condition never held")


@needs_seed_roster
async def test_a_running_run_reports_its_live_node_states(app):
    GATE["gate"] = asyncio.Event()
    async with _c(app) as c:
        assert (await c.post("/api/structures", json=_team())).status_code == 200
        started = await c.post("/api/runs", json={"structure_id": "livestates", "query": "q", "mode": "web"})
        assert started.status_code == 200, started.text
        run_id = started.json()["run_id"]
        h = app.state.manager.handles[run_id]
        await _until(lambda: h.runner is not None and (h.runner.node_states.get("one") or {}).get("state") == "running")
        body = (await c.get(f"/api/runs/{run_id}")).json()
        assert body["status"] == "running"
        assert {"events", "next"} <= set(body)                       # 옛 폴링 계약은 그대로다
        assert body["node_states"]["one"]["state"] == "running"
        assert body["node_states"]["one"]["started_at"]
        GATE["gate"].set()
        await _until(h.done.is_set)
        done = (await c.get(f"/api/runs/{run_id}")).json()
        assert done["status"] == "completed"
        assert done["node_states"]["one"]["state"] == "done"


async def test_the_live_copy_is_detached_and_absent_without_a_runner(app):
    class _Runner:
        node_states = {"a": {"state": "running", "reason": None}}

    h = RunHandle("live000000001")
    app.state.manager.handles[h.run_id] = h
    async with _c(app) as c:
        bare = (await c.get(f"/api/runs/{h.run_id}")).json()
        assert bare["status"] == "running" and "node_states" not in bare
        h.runner = _Runner()
        body = (await c.get(f"/api/runs/{h.run_id}")).json()
    assert body["node_states"] == {"a": {"state": "running", "reason": None}}
    assert _Runner.node_states == {"a": {"state": "running", "reason": None}}


async def test_a_live_run_gives_its_whole_question_to_whoever_opens_it(app):
    """목록의 줄에는 물음의 앞부분만 있다 - 도는 run 을 연 화면은 전문을 받고, 새 사건만 이어 읽을 때는 되풀이해 받지 않는다."""
    class _Runner:
        structure: dict = {}
        node_states: dict = {}
        query = "Read every page of the shop and say what is unclear. " * 20
        origin = {"automation_id": "shop-words", "task": "Read every page of the shop"}

    h = RunHandle("live000000002")
    h.runner = _Runner()
    h.events.append({"event": "run_start"})
    app.state.manager.handles[h.run_id] = h
    async with _c(app) as c:
        opened = (await c.get(f"/api/runs/{h.run_id}")).json()
        followed = (await c.get(f"/api/runs/{h.run_id}", params={"since": 1})).json()
        listed = (await c.get("/api/runs/active")).json()["runs"][0]
    assert (opened["query"], opened["origin"]) == (_Runner.query, _Runner.origin)
    assert len(listed["query"]) < len(_Runner.query)
    assert followed["status"] == "running" and not {"query", "origin"} & set(followed)


def test_live_node_states_snapshot_does_not_freeze_later_events():
    import json
    import subprocess
    from pathlib import Path

    live_js = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "liveState.js").as_uri()
    script = f"""
import {{ foldNodeLive }} from {json.dumps(live_js)};
const runningDetail = {{
  status: 'running',
  next: 1,
  node_states: {{ a: {{ state: 'running', started_at: '2026-11-26T00:00:00Z' }} }},
}};
const initial = foldNodeLive([], runningDetail, 'a');
const afterEvents = foldNodeLive([
  {{ event: 'node_state', node: 'a', state: 'running', ts: '2026-11-26T00:00:00Z' }},
  {{ event: 'node_state', node: 'a', state: 'done', ts: '2026-11-26T00:01:00Z' }},
], runningDetail, 'a');
const finalDetail = {{
  status: 'completed',
  node_states: {{ a: {{ state: 'failed', reason: 'override' }} }},
}};
const settled = foldNodeLive([
  {{ event: 'node_state', node: 'a', state: 'running', ts: '2026-11-26T00:00:00Z' }},
], finalDetail, 'a');
console.log(JSON.stringify({{ initial: initial.state, afterEvents: afterEvents.state, settled: settled.state }}));
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True)
    got = json.loads(res.stdout)
    assert got == {"initial": "running", "afterEvents": "done", "settled": "failed"}


def test_running_nodes_snapshot_does_not_keep_edges_active_after_node_done():
    import json
    import subprocess
    from pathlib import Path

    graph_js = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "graph.js").as_uri()
    script = f"""
import {{ runningNodes, activeEdges }} from {json.dumps(graph_js)};
const graph = {{
  nodes: [{{ id: 'a' }}, {{ id: 'b' }}],
  edges: [{{ from: 'a', to: 'b' }}],
}};
const runningDetail = {{
  status: 'running',
  node_states: {{ a: {{ state: 'done' }}, b: {{ state: 'running' }} }},
}};
const initialRunning = [...runningNodes(graph, [], runningDetail)];
const liveEvents = [
  {{ event: 'node_end', node: 'a', status: 'ok' }},
  {{ event: 'node_start', node: 'b' }},
  {{ event: 'node_state', node: 'b', state: 'running' }},
  {{ event: 'node_state', node: 'b', state: 'done' }},
  {{ event: 'node_end', node: 'b', status: 'ok' }},
];
const afterDoneRunning = [...runningNodes(graph, liveEvents, runningDetail)];
const afterDoneEdges = [...activeEdges(graph, liveEvents, new Set(afterDoneRunning))];
const completedOverride = [...runningNodes(graph, [{{ event: 'node_end', node: 'b', status: 'ok' }}], {{
  status: 'completed',
  node_states: {{ b: {{ state: 'running' }} }},
}})];
console.log(JSON.stringify({{ initialRunning, afterDoneRunning, afterDoneEdges, completedOverride }}));
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True)
    got = json.loads(res.stdout)
    assert got == {
        "initialRunning": ["b"],
        "afterDoneRunning": [],
        "afterDoneEdges": [],
        "completedOverride": ["b"],
    }


def test_replayed_past_running_event_does_not_rewind_done_live_snapshot():
    import json
    import subprocess
    from pathlib import Path

    live_js = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "liveState.js").as_uri()
    graph_js = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "graph.js").as_uri()
    script = f"""
import {{ foldNodeLive, innerNodeStatus, aggregateInnerStatus }} from {json.dumps(live_js)};
import {{ runningNodes, activeEdges }} from {json.dumps(graph_js)};
const graph = {{
  nodes: [{{ id: 'a' }}, {{ id: 'b' }}],
  edges: [{{ from: 'a', to: 'b' }}],
}};
const doneSnapshot = {{
  status: 'running',
  next: 3,
  node_states: {{
    a: {{ state: 'done', iteration: 1, started_at: '2026-11-26T00:00:00Z', ended_at: '2026-11-26T00:01:00Z' }},
    b: {{ state: 'running', iteration: 1, started_at: '2026-11-26T00:01:01Z' }},
  }},
}};
const replayedPast = [
  {{ event: 'node_start', node: 'a', iteration: 1, ts: '2026-11-26T00:00:00Z' }},
  {{ event: 'node_state', node: 'a', state: 'running', iteration: 1, ts: '2026-11-26T00:00:00Z' }},
];
const foldPast = foldNodeLive(replayedPast, doneSnapshot, 'a');
const runPast = [...runningNodes(graph, replayedPast, doneSnapshot)];
const noTsDoneSnapshot = {{ status: 'running', node_states: {{ a: {{ state: 'done' }} }} }};
const foldPastNoTs = foldNodeLive([{{ event: 'node_start', node: 'a' }}], noTsDoneSnapshot, 'a');
const runPastNoTs = [...runningNodes(graph, [{{ event: 'node_start', node: 'a' }}], noTsDoneSnapshot)];
const loopRerun = [
  ...replayedPast,
  {{ event: 'node_state', node: 'a', state: 'done', iteration: 1, ts: '2026-11-26T00:01:00Z' }},
  {{ event: 'node_state', node: 'a', state: 'running', iteration: 2, ts: '2026-11-26T00:02:00Z' }},
];
const foldLoop = foldNodeLive(loopRerun, doneSnapshot, 'a');
const runLoop = [...runningNodes(graph, loopRerun, doneSnapshot)];
const idleInner = aggregateInnerStatus({{ 'blk.a': innerNodeStatus('idle'), 'blk.b': innerNodeStatus('idle') }}, false);
const queuedInner = aggregateInnerStatus({{ 'blk.a': innerNodeStatus('idle'), 'blk.b': innerNodeStatus('queued') }}, false);
const runningInner = aggregateInnerStatus({{ 'blk.a': innerNodeStatus('done'), 'blk.b': innerNodeStatus('idle') }}, false);
const doneInner = aggregateInnerStatus({{ 'blk.a': innerNodeStatus('done'), 'blk.b': innerNodeStatus('skipped') }}, true);
console.log(JSON.stringify({{
  foldPast: foldPast.state,
  runPast,
  foldPastNoTs: foldPastNoTs.state,
  runPastNoTs,
  foldLoop: foldLoop.state,
  runLoop,
  idleInner,
  queuedInner,
  runningInner,
  doneInner,
}}));
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True)
    got = json.loads(res.stdout)
    assert got == {
        "foldPast": "done",
        "runPast": ["b"],
        "foldPastNoTs": "done",
        "runPastNoTs": [],
        "foldLoop": "running",
        "runLoop": ["a", "b"],
        "idleInner": "idle",
        "queuedInner": "queued",
        "runningInner": "running",
        "doneInner": "done",
    }


def test_replayed_node_start_before_cursor_does_not_rewind_waiting_snapshot():
    import json
    import subprocess
    from pathlib import Path

    live_js = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "liveState.js").as_uri()
    graph_js = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "graph.js").as_uri()
    script = f"""
import {{ foldNodeLive }} from {json.dumps(live_js)};
import {{ runningNodes, activeEdges }} from {json.dumps(graph_js)};
const graph = {{
  nodes: [{{ id: 'a' }}, {{ id: 'b' }}],
  edges: [{{ from: 'a', to: 'b' }}],
}};
const waitingSnapshot = {{
  status: 'running',
  next: 3,
  node_states: {{
    a: {{ state: 'done', iteration: 1, started_at: '2026-11-26T00:00:00.000Z', ended_at: '2026-11-26T00:00:05.000Z' }},
    b: {{ state: 'waiting', reason: 'awaiting_permission', iteration: 1, started_at: '2026-11-26T00:00:06.000Z' }},
  }},
}};
const partialReplay = [
  {{ event: 'node_end', node: 'a', status: 'ok', ts: '2026-11-26T00:00:05.000Z' }},
  {{ event: 'node_start', node: 'b', iteration: 1, ts: '2026-11-26T00:00:06.050Z' }},
];
const foldWaiting = foldNodeLive(partialReplay, waitingSnapshot, 'b');
const runWaiting = [...runningNodes(graph, partialReplay, waitingSnapshot)];
const edgesWaiting = [...activeEdges(graph, partialReplay, new Set(runWaiting))];
const resumedAfterCursor = [
  ...partialReplay,
  {{ event: 'permission_required', node: 'b', ts: '2026-11-26T00:00:07.000Z' }},
  {{ event: 'permission_resolved', node: 'b', ts: '2026-11-26T00:00:09.000Z' }},
  {{ event: 'node_state', node: 'b', state: 'running', iteration: 1, ts: '2026-11-26T00:00:09.010Z' }},
];
const foldResumed = foldNodeLive(resumedAfterCursor, waitingSnapshot, 'b');
const runResumed = [...runningNodes(graph, resumedAfterCursor, waitingSnapshot)];
const edgesResumed = [...activeEdges(graph, resumedAfterCursor, new Set(runResumed))];
console.log(JSON.stringify({{
  foldWaiting: foldWaiting.state,
  runWaiting,
  edgesWaiting,
  foldResumed: foldResumed.state,
  runResumed,
  edgesResumed,
}}));
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True)
    got = json.loads(res.stdout)
    assert got == {
        "foldWaiting": "waiting",
        "runWaiting": [],
        "edgesWaiting": [],
        "foldResumed": "running",
        "runResumed": ["b"],
        "edgesResumed": ["e0"],
    }


def test_use_run_poll_fallback_updates_live_node_states_and_guards_final_summary():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    use_run = (root / "frontend" / "src" / "lib" / "useRun.js").read_text(encoding="utf-8")
    editor = (root / "frontend" / "src" / "components" / "StructureEditor.jsx").read_text(encoding="utf-8")
    assert "r.node_states" in use_run and "setRunDetail" in use_run
    assert "runA.runDetail.status !== 'running'" in editor


async def test_get_run_captures_live_snapshot_on_event_loop(app):
    loop = asyncio.get_running_loop()
    observed: list[asyncio.AbstractEventLoop] = []

    class _Runner:
        @property
        def node_states(self):
            observed.append(asyncio.get_running_loop())
            return {"a": {"state": "waiting", "reason": "awaiting_permission"}}

    h = RunHandle("live000000002")
    h.events.append({"event": "node_state", "node": "a", "state": "waiting"})
    h.runner = _Runner()
    app.state.manager.handles[h.run_id] = h
    async with _c(app) as c:
        body = (await c.get(f"/api/runs/{h.run_id}")).json()
    assert observed == [loop]
    assert body["node_states"] == {"a": {"state": "waiting", "reason": "awaiting_permission"}}
    assert body["next"] == 1


def test_spawn_template_fold_uses_worker_instance_snapshot_while_template_is_idle():
    import json
    import subprocess
    from pathlib import Path

    live_js = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "liveState.js").as_uri()
    script = f"""
import {{ foldNodeLive, snapshotRecordForNode }} from {json.dumps(live_js)};
const events = [
  {{ event: 'spawn', template: 'worker', instances: ['worker#1', 'worker#2'] }},
  {{ event: 'node_state', node: 'worker#1', state: 'running', ts: '2026-11-26T00:00:01Z' }},
  {{ event: 'node_state', node: 'worker#2', state: 'done', ts: '2026-11-26T00:00:02Z' }},
];
const pollSnapshot = {{
  status: 'running',
  next: 3,
  node_states: {{
    worker: {{ state: 'idle' }},
    'worker#1': {{ state: 'running', started_at: '2026-11-26T00:00:01Z' }},
    'worker#2': {{ state: 'done', started_at: '2026-11-26T00:00:01Z', ended_at: '2026-11-26T00:00:02Z' }},
  }},
}};
const waitingSnapshot = {{
  status: 'running',
  next: 3,
  node_states: {{
    worker: {{ state: 'idle' }},
    'worker#1': {{ state: 'running', started_at: '2026-11-26T00:00:01Z' }},
    'worker#2': {{ state: 'waiting', reason: 'awaiting_permission', started_at: '2026-11-26T00:00:01Z' }},
  }},
}};
const finishedDetail = {{
  status: 'completed',
  node_states: {{
    worker: {{ state: 'done', ended_at: '2026-11-26T00:00:05Z' }},
    'worker#1': {{ state: 'done' }},
    'worker#2': {{ state: 'done' }},
  }},
}};
console.log(JSON.stringify({{
  polled: foldNodeLive(events, pollSnapshot, 'worker').state,
  waiting: foldNodeLive(events, waitingSnapshot, 'worker').state,
  finished: foldNodeLive(events, finishedDetail, 'worker').state,
  bestFailed: snapshotRecordForNode({{ worker: {{ state: 'idle' }}, 'worker#1': {{ state: 'done' }}, 'worker#2': {{ state: 'failed' }} }}, 'worker', true)?.state,
  loopIter2: snapshotRecordForNode({{ worker: {{ state: 'done' }}, 'worker#1': {{ state: 'running' }} }}, 'worker', true)?.state,
}}));
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True)
    got = json.loads(res.stdout)
    assert got == {
        "polled": "running",
        "waiting": "waiting",
        "finished": "done",
        "bestFailed": "failed",
        "loopIter2": "running",
    }


def test_spawn_template_stays_running_when_one_worker_finishes_and_another_runs():
    import json
    import subprocess
    from pathlib import Path

    live_js = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "liveState.js").as_uri()
    script = f"""
import {{ foldNodeLive, resolveNodeSnapshot }} from {json.dumps(live_js)};
const bothRunningSnap = {{
  status: 'running',
  next: 2,
  node_states: {{
    worker: {{ state: 'idle' }},
    'worker#0': {{ state: 'running', started_at: '2026-11-26T00:00:01Z' }},
    'worker#1': {{ state: 'running', started_at: '2026-11-26T00:00:01Z' }},
  }},
}};
const oneDoneEvents = [
  {{ event: 'node_state', node: 'worker#0', state: 'running', ts: '2026-11-26T00:00:01Z' }},
  {{ event: 'node_state', node: 'worker#1', state: 'running', ts: '2026-11-26T00:00:01Z' }},
  {{ event: 'node_state', node: 'worker#0', state: 'done', ts: '2026-11-26T00:00:05Z' }},
];
const bothDoneEvents = [
  ...oneDoneEvents,
  {{ event: 'node_state', node: 'worker#1', state: 'done', ts: '2026-11-26T00:00:06Z' }},
];
// Snapshot without prior events (e.g. only worker#0 done arrives after snapshot with next=0)
const deltaOnlySnap = {{ ...bothRunningSnap, next: 0 }};
const deltaOnlyDone = [{{ event: 'node_state', node: 'worker#0', state: 'done', ts: '2026-11-26T00:00:05Z' }}];
// Canvas-equivalent resolveNodeSnapshot check
const canvasOneDone = resolveNodeSnapshot(
  bothRunningSnap.node_states,
  {{ 'worker#0': {{ state: 'done', status: 'done' }} }},
  {{ 'worker#0': {{ idx: 2, ts: '2026-11-26T00:00:05Z', iteration: null, state: 'done' }} }},
  'worker',
  true,
  2,
);
console.log(JSON.stringify({{
  foldOneDone: foldNodeLive(oneDoneEvents, bothRunningSnap, 'worker').state,
  foldDeltaOnly: foldNodeLive(deltaOnlyDone, deltaOnlySnap, 'worker').state,
  foldStreamOnly: foldNodeLive(oneDoneEvents, null, 'worker').state,
  foldBothDone: foldNodeLive(bothDoneEvents, bothRunningSnap, 'worker').state,
  canvasOneDone: canvasOneDone?.state,
}}));
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True)
    got = json.loads(res.stdout)
    assert got == {
        "foldOneDone": "running",
        "foldDeltaOnly": "running",
        "foldStreamOnly": "running",
        "foldBothDone": "done",
        "canvasOneDone": "running",
    }


def test_spawn_template_does_not_leak_usage_limit_from_failed_worker_while_sibling_runs():
    import json
    import subprocess
    from pathlib import Path

    live_js = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "liveState.js").as_uri()
    script = f"""
import {{ foldNodeLive }} from {json.dumps(live_js)};
const ul = {{ kind: 'usage_limit', message: 'rate limit', reset_at: '2026-11-26T01:00:00Z' }};
const events = [
  {{ event: 'node_state', node: 'worker#0', state: 'running', ts: '2026-11-26T00:00:01Z' }},
  {{ event: 'node_state', node: 'worker#1', state: 'running', ts: '2026-11-26T00:00:01Z' }},
  {{ event: 'node_end', node: 'worker#0', status: 'failed', usage_limit: ul, ts: '2026-11-26T00:00:03Z' }},
  {{ event: 'node_state', node: 'worker#0', state: 'failed', reason: 'usage_limited', usage_limit: ul, ts: '2026-11-26T00:00:03Z' }},
];
const pollSnap = {{
  status: 'running',
  next: 4,
  node_states: {{
    worker: {{ state: 'idle' }},
    'worker#0': {{ state: 'failed', reason: 'usage_limited', usage_limit: ul }},
    'worker#1': {{ state: 'running', started_at: '2026-11-26T00:00:01Z' }},
  }},
}};
const streamRunning = foldNodeLive(events, null, 'worker');
const pollRunning = foldNodeLive(events, pollSnap, 'worker');
const allDone = foldNodeLive([
  ...events,
  {{ event: 'node_state', node: 'worker#1', state: 'done', ts: '2026-11-26T00:00:05Z' }},
], pollSnap, 'worker');
console.log(JSON.stringify({{
  stream: {{ state: streamRunning.state, reason: streamRunning.reason, ul: Boolean(streamRunning.usage_limit) }},
  poll: {{ state: pollRunning.state, reason: pollRunning.reason, ul: Boolean(pollRunning.usage_limit) }},
  afterDone: {{ state: allDone.state, reason: allDone.reason, ul: Boolean(allDone.usage_limit) }},
}}));
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True)
    got = json.loads(res.stdout)
    assert got == {
        "stream": {"state": "running", "reason": None, "ul": False},
        "poll": {"state": "running", "reason": None, "ul": False},
        "afterDone": {"state": "failed", "reason": "usage_limited", "ul": True},
    }


async def test_set_state_running_clears_stale_usage_limit_and_status_detail(tmp_path):
    from backend.executor.team_runner import TeamRunner

    reg = tmp_path / "registry"
    (reg / "roster").mkdir(parents=True)
    runs = tmp_path / "runs"
    runs.mkdir()
    runner = TeamRunner(
        _team(),
        "q",
        registry_dir=reg,
        runs_root=runs,
        models={},
        adapter_factory=lambda entry: MockAdapter(entry),
    )
    await runner._set_state(
        "one",
        "failed",
        reason="usage_limited",
        iteration=1,
        usage_limit={"kind": "usage_limit", "message": "rate limit"},
        status_detail="429",
    )
    assert runner.node_states["one"]["usage_limit"]
    assert runner.node_states["one"]["status_detail"] == "429"
    await runner._set_state("one", "running", iteration=2)
    assert runner.node_states["one"]["state"] == "running"
    assert "usage_limit" not in runner.node_states["one"]
    assert "status_detail" not in runner.node_states["one"]
    # 2회차 429 후 3회차가 running 진입 없이 aborted_budget 으로 막혀도 이전 한도가 남지 않는다
    await runner._set_state(
        "one",
        "failed",
        reason="usage_limited",
        iteration=2,
        usage_limit={"kind": "usage_limit", "message": "rate limit"},
        status_detail="429",
    )
    await runner._set_state("one", "failed", reason="aborted_budget", iteration=3)
    assert runner.node_states["one"]["reason"] == "aborted_budget"
    assert "usage_limit" not in runner.node_states["one"]
    assert "status_detail" not in runner.node_states["one"]


def test_rerun_and_settled_done_template_ignore_stale_usage_limit():
    import json
    import subprocess
    from pathlib import Path

    live_js = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "liveState.js").as_uri()
    script = f"""
import {{ foldNodeLive }} from {json.dumps(live_js)};
const ul = {{ kind: 'usage_limit', message: 'rate limit' }};
const staleRunningSnap = {{
  status: 'running',
  next: 1,
  node_states: {{
    a: {{ state: 'running', iteration: 2, usage_limit: ul, status_detail: '429' }},
  }},
}};
const settledDone = {{
  status: 'completed',
  node_states: {{
    worker: {{ state: 'done' }},
    'worker#0': {{ state: 'failed', reason: 'usage_limited', usage_limit: ul }},
    'worker#1': {{ state: 'done' }},
  }},
  node_executions: [
    {{ node: 'worker#0', status: 'failed', usage_limit: ul }},
    {{ node: 'worker#1', status: 'ok' }},
  ],
}};
const settledDoneUlLast = {{
  ...settledDone,
  node_executions: [
    {{ node: 'worker#1', status: 'ok' }},
    {{ node: 'worker#0', status: 'failed', usage_limit: ul }},
  ],
}};
console.log(JSON.stringify({{
  staleRunning: {{ state: foldNodeLive([], staleRunningSnap, 'a').state, ul: Boolean(foldNodeLive([], staleRunningSnap, 'a').usage_limit) }},
  settledDone: {{ state: foldNodeLive([], settledDone, 'worker').state, ul: Boolean(foldNodeLive([], settledDone, 'worker').usage_limit) }},
  settledDoneUlLast: {{ state: foldNodeLive([], settledDoneUlLast, 'worker').state, ul: Boolean(foldNodeLive([], settledDoneUlLast, 'worker').usage_limit) }},
}}));
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True)
    got = json.loads(res.stdout)
    assert got == {
        "staleRunning": {"state": "running", "ul": False},
        "settledDone": {"state": "done", "ul": False},
        "settledDoneUlLast": {"state": "done", "ul": False},
    }


def test_post_run_clears_earlier_429_and_honors_legacy_executions():
    import json
    import subprocess
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    live_js = (root / "frontend" / "src" / "lib" / "liveState.js").as_uri()
    graph_js = (root / "frontend" / "src" / "lib" / "graph.js").as_uri()
    node_panel = (root / "frontend" / "src" / "components" / "NodePanel.jsx").read_text(encoding="utf-8")
    assert "const nodeUl = info.usage_limit || null" in node_panel
    script = f"""
import {{ foldNodeLive }} from {json.dumps(live_js)};
import {{ runningNodes, activeEdges }} from {json.dumps(graph_js)};
const ul = {{ kind: 'usage_limit', message: 'rate limit' }};
const failedAfter429 = {{
  status: 'failed',
  node_states: {{
    worker: {{ state: 'failed', reason: 'timeout', iteration: 3 }},
  }},
  node_executions: [
    {{ node: 'worker', status: 'failed', iteration: 2, usage_limit: ul }},
    {{ node: 'worker', status: 'timeout', iteration: 3 }},
  ],
}};
const partialIter2Events = [
  {{ event: 'node_end', node: 'worker', status: 'failed', iteration: 2, usage_limit: ul, ts: '2026-11-26T00:00:02Z' }},
  {{ event: 'node_state', node: 'worker', state: 'failed', reason: 'usage_limited', iteration: 2, usage_limit: ul, ts: '2026-11-26T00:00:02Z' }},
];
const liveIter3Timeout = {{
  status: 'running',
  next: 4,
  node_states: {{
    worker: {{ state: 'failed', reason: 'timeout', iteration: 3 }},
  }},
}};
const settledIter3Done = {{
  status: 'completed',
  node_states: {{
    worker: {{ state: 'done', iteration: 3 }},
  }},
  node_executions: [
    {{ node: 'worker', status: 'failed', iteration: 2, usage_limit: ul }},
    {{ node: 'worker', status: 'ok', iteration: 3 }},
  ],
}};
const graph = {{ nodes: [{{ id: 'a' }}, {{ id: 'b' }}], edges: [{{ from: 'a', to: 'b' }}] }};
const legacyWithoutStates = {{
  status: 'completed',
  node_executions: [{{ node: 'a', status: 'ok' }}, {{ node: 'b', status: 'ok' }}],
}};
const partialStart = [{{ event: 'node_end', node: 'a', status: 'ok' }}, {{ event: 'node_start', node: 'b' }}];
const abortedBudgetIter3 = {{
  status: 'aborted_budget',
  node_states: {{
    worker: {{ state: 'failed', reason: 'aborted_budget', iteration: 3 }},
  }},
  node_executions: [
    {{ node: 'worker', status: 'failed', iteration: 2, usage_limit: ul }},
  ],
}};
const iterless429Event = [
  {{ event: 'node_state', node: 'worker', state: 'running', iteration: 3, ts: '2026-11-26T00:00:01Z' }},
  {{ event: 'node_end', node: 'worker', status: 'failed', usage_limit: ul, ts: '2026-11-26T00:00:02Z' }},
];
const bareIter3Failed = {{
  status: 'failed',
  node_states: {{
    worker: {{ state: 'failed', reason: null, iteration: 3 }},
  }},
}};
const r1 = foldNodeLive([], failedAfter429, 'worker');
const r2 = foldNodeLive(partialStart, legacyWithoutStates, 'b');
const r3 = foldNodeLive(partialIter2Events, liveIter3Timeout, 'worker');
const r4 = foldNodeLive(partialIter2Events, settledIter3Done, 'worker');
const r5 = foldNodeLive([], abortedBudgetIter3, 'worker');
const r6 = foldNodeLive(iterless429Event, bareIter3Failed, 'worker');
const legacyRunning = [...runningNodes(graph, partialStart, legacyWithoutStates)];
const legacyEdges = [...activeEdges(graph, partialStart, new Set(legacyRunning))];
console.log(JSON.stringify({{
  failedAfter429: {{ state: r1.state, reason: r1.reason, ul: Boolean(r1.usage_limit) }},
  legacy: {{ state: r2.state, ul: Boolean(r2.usage_limit), running: legacyRunning, edges: legacyEdges }},
  liveIter3Timeout: {{ state: r3.state, reason: r3.reason, ul: Boolean(r3.usage_limit) }},
  settledIter3Done: {{ state: r4.state, reason: r4.reason, ul: Boolean(r4.usage_limit) }},
  abortedBudgetIter3: {{ state: r5.state, reason: r5.reason, ul: Boolean(r5.usage_limit) }},
  iterlessEventAgainstIter3: {{ state: r6.state, reason: r6.reason, ul: Boolean(r6.usage_limit) }},
}}));
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True)
    got = json.loads(res.stdout)
    assert got == {
        "failedAfter429": {"state": "failed", "reason": "timeout", "ul": False},
        "legacy": {"state": "done", "ul": False, "running": [], "edges": []},
        "liveIter3Timeout": {"state": "failed", "reason": "timeout", "ul": False},
        "settledIter3Done": {"state": "done", "reason": None, "ul": False},
        "abortedBudgetIter3": {"state": "failed", "reason": "aborted_budget", "ul": False},
        "iterlessEventAgainstIter3": {"state": "failed", "reason": None, "ul": False},
    }
    exec_view = (root / "frontend" / "src" / "components" / "ExecutionView.jsx").read_text(encoding="utf-8")
    assert "settledInner[ex.node]" in exec_view and "sameSnapshotIteration(winInner, ex)" in exec_view
    assert "innerNodeStatus(rawRec.state, rawRec)" in exec_view

    # P3 회귀: 2회차 429 → 3회차 queued → skipped/aborted 스트림, 회차 없는 429 뒤 3회차 일반 실패, 중첩 노드 usage_limited 스냅샷
    script2 = f"""
import {{ foldNodeLive, innerNodeStatus, aggregateInnerStatus }} from {json.dumps(live_js)};
const ul = {{ kind: 'usage_limit', message: 'rate limit' }};
const queuedThenAborted = [
  {{ event: 'node_state', node: 'w', state: 'failed', reason: 'usage_limited', iteration: 2, usage_limit: ul }},
  {{ event: 'node_state', node: 'w', state: 'queued', iteration: 3 }},
  {{ event: 'node_state', node: 'w', state: 'failed', reason: 'aborted_budget', iteration: 3 }},
];
const iterlessThenNormalFail = [
  {{ event: 'node_end', node: 'w', status: 'failed', usage_limit: ul }},
  {{ event: 'node_end', node: 'w', status: 'failed', iteration: 3, error: 'boom' }},
];
const bareIter3 = {{ status: 'failed', node_states: {{ w: {{ state: 'failed', reason: null, iteration: 3 }} }} }};
const f1 = foldNodeLive(queuedThenAborted, null, 'w');
const f2 = foldNodeLive(iterlessThenNormalFail, bareIter3, 'w');
const innerUl = aggregateInnerStatus({{ 'outer.w': innerNodeStatus('failed', {{ state: 'failed', reason: 'usage_limited', usage_limit: ul }}) }}, false);
console.log(JSON.stringify({{
  queuedThenAborted: {{ state: f1.state, reason: f1.reason, ul: Boolean(f1.usage_limit) }},
  iterlessThenNormalFail: {{ state: f2.state, reason: f2.reason, ul: Boolean(f2.usage_limit) }},
  innerUl,
}}));
"""
    res2 = subprocess.run(["node", "--input-type=module", "-e", script2], capture_output=True, text=True, check=True)
    assert json.loads(res2.stdout) == {
        "queuedThenAborted": {"state": "failed", "reason": "aborted_budget", "ul": False},
        "iterlessThenNormalFail": {"state": "failed", "reason": "boom", "ul": False},
        "innerUl": "usage_limited",
    }
