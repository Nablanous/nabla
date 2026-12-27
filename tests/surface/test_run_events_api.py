"""events 커서 · human 승인 API · /runs/active 의 노드 상태 (D108 · M2)."""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.human_api

from _surface_helpers import _c, _gated, _until_done, _until_waiting, app


async def test_events_cursor_and_approval_flow(app):
    async with _c(app) as c:
        r = await c.post("/api/runs", json={"query": "q", "structure": _gated()})
        assert r.status_code == 200, r.text
        rid = r.json()["run_id"]
        active = await _until_waiting(c, rid)
        assert active["nodes"]["gate"]["state"] == "waiting"
        assert active["nodes"]["planner"]["state"] == "done"

        ev = (await c.get(f"/api/runs/{rid}/events", params={"since": 0})).json()
        assert ev["events"] and ev["done"] is False
        kinds = {e["event"] for e in ev["events"]}
        assert {"run_start", "node_state", "node_start", "node_end", "approval_required"} <= kinds
        assert all("ts" in e for e in ev["events"])
        nxt = ev["next"]

        bad = await c.post(f"/api/runs/{rid}/nodes/planner/approve", json={"text": "x"})
        assert bad.status_code == 409
        ok = await c.post(f"/api/runs/{rid}/nodes/gate/approve", json={"text": "ship it"})
        assert ok.status_code == 200 and ok.json()["approved"] is True

        final = await _until_done(c, rid)
        assert final["status"] == "completed"
        assert final["node_states"]["gate"]["state"] == "done"
        assert final["node_states"]["gate"]["approval"]["proof"] == "session"
        assert len(final["node_states"]["gate"]["approval"]["session"]) == 8
        impl = next(e for e in final["node_executions"] if e["node"] == "impl")
        assert "ship it" in impl["prompt_composed"]

        ev2 = (await c.get(f"/api/runs/{rid}/events", params={"since": nxt})).json()
        assert ev2["done"] is True and ev2["events"][-1]["event"] == "run_end"
        assert ev2["next"] == nxt + len(ev2["events"])
        # 끝난 run 도 커서 0 부터 되감긴다
        whole = (await c.get(f"/api/runs/{rid}/events")).json()
        assert whole["events"][0]["event"] == "run_start"


async def test_reject_via_api(app):
    async with _c(app) as c:
        rid = (await c.post("/api/runs", json={"query": "q", "structure": _gated()})).json()["run_id"]
        await _until_waiting(c, rid)
        rj = await c.post(f"/api/runs/{rid}/nodes/gate/reject", json={"text": "no"})
        assert rj.status_code == 200 and rj.json()["approved"] is False
        final = await _until_done(c, rid)
        # 사람의 거절은 결정이다(D121) — 받아 가는 조건 엣지가 없으면 run 은 게이트 거절과 같이 stopped 다(예전 failed)
        assert final["status"] == "stopped"
        assert final["node_states"]["gate"]["reason"] == "rejected"


async def test_events_404_for_unknown_run(app):
    async with _c(app) as c:
        assert (await c.get("/api/runs/nope/events")).status_code == 404
        assert (await c.post("/api/runs/nope/nodes/x/approve", json={})).status_code == 404
