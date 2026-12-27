"""검토 루프 2 — 중지 경로 e2e: human 대기 중 API 중지, 세션 재사용 중 중지 — 상태·짝·409."""
from __future__ import annotations

import asyncio

import pytest

pytestmark = pytest.mark.human_api

from backend.executor.adapters.mock import MockAdapter

from _surface_helpers import _c, make_surface_app, until_active, until_events_done
from _optional import needs_seed_roster


class SlowMock(MockAdapter):
    async def call(self, prompt, node_spec, workspace_dir, **kw):
        await asyncio.sleep(0.15)
        return await super().call(prompt, node_spec, workspace_dir, **kw)


@pytest.fixture
def app(tmp_path, monkeypatch):
    # S9 — 실 로스터(상속 데스크탑 에이전트 + 카탈로그 launch 행)를 복사하므로 `agent_ref` 노드의 기본이 pty 가 된다.
    # 이 스펙은 MockAdapter 의 headless 결합만 본다 — 실 TUI 를 띄우면 안 되니 기본을 headless 로 고정한다.
    return make_surface_app(tmp_path, monkeypatch, adapter_cls=SlowMock, headless_default=True)


def _team(with_gate: bool):
    nodes = [{"id": "a", "agent_ref": "claude", "role_prompt": "a"}]
    edges = []
    if with_gate:
        nodes.append({"id": "gate", "kind": "human", "prompt": "ok?"})
        edges.append({"from": "a", "to": "gate", "transfer": {"mode": "relay"}})
        prev = "gate"
    else:
        prev = "a"
    nodes += [{"id": "b", "agent_ref": "codex", "role_prompt": "b"},
              {"id": "c", "agent_ref": "kimi", "role_prompt": "c"}]
    edges += [{"from": prev, "to": "b", "transfer": {"mode": "relay"}},
              {"from": "b", "to": "c", "transfer": {"mode": "relay"}}]
    return {
        "meta": {"id": "r2stop", "name": "r2 stop", "version": 1, "status": "testing"},
        "graph": {"nodes": nodes, "edges": edges, "parallel_groups": [], "final_output": "c"},
        "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0},
    }


async def _until_active(c, run_id, pred, tries=600):
    return await until_active(c, run_id, pred, tries=tries)


async def _until_done(c, run_id, tries=600):
    return (await until_events_done(c, run_id, tries=tries))["events"]


def _balanced(events):
    starts = [e["node"] for e in events if e["event"] == "node_start"]
    ends = [e["node"] for e in events if e["event"] == "node_end"]
    return sorted(starts) == sorted(ends), (starts, ends)


@needs_seed_roster
async def test_r2_stop_while_waiting_for_human(app):
    async with _c(app) as c:
        await c.post("/api/structures", json=_team(True))
        rid = (await c.post("/api/runs", json={"structure_id": "r2stop", "query": "q"})).json()["run_id"]
        await _until_active(c, rid, lambda run: "gate" in run.get("waiting", []))
        r = await c.post(f"/api/runs/{rid}/stop")
        assert r.status_code == 200, r.text
        events = await _until_done(c, rid)
        ok, detail = _balanced(events)
        assert ok, detail
        rec = (await c.get(f"/api/runs/{rid}")).json()
        assert rec["status"] == "stopped"
        st = rec["node_states"]
        assert st["gate"]["state"] == "stopped" and st["gate"]["reason"] == "stopped_by_user"
        assert st["b"]["state"] in ("idle", "stopped", "skipped") and st["c"]["state"] in ("idle", "stopped", "skipped")
        assert rec["outcome"]["stopped_by_user"] is True
        # 끝난 run 에 승인·중지는 4xx
        assert (await c.post(f"/api/runs/{rid}/nodes/gate/approve", json={})).status_code in (404, 409)


@needs_seed_roster
async def test_r2_stop_mid_chain_balances_events(app):
    async with _c(app) as c:
        await c.post("/api/structures", json=_team(False))
        rid = (await c.post("/api/runs", json={"structure_id": "r2stop", "query": "q"})).json()["run_id"]
        await _until_active(c, rid, lambda run: (run.get("nodes") or {}).get("b", {}).get("state") == "running")
        assert (await c.post(f"/api/runs/{rid}/stop")).status_code == 200
        events = await _until_done(c, rid)
        ok, detail = _balanced(events)
        assert ok, detail
        rec = (await c.get(f"/api/runs/{rid}")).json()
        assert rec["status"] == "stopped"
        st = rec["node_states"]
        assert st["a"]["state"] == "done"
        assert st["b"]["state"] == "stopped" and st["b"]["reason"] == "stopped_by_user"
        assert st["c"]["state"] in ("idle", "stopped", "skipped")
        # 마지막 node_end 는 stopped 토큰(불변식 6 어휘)
        last_end = [e for e in events if e["event"] == "node_end"][-1]
        assert last_end["status"] == "stopped"
