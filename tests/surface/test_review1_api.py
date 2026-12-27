"""검토 루프 1 — 승인 API 가 끝난 run 을 받아 준다 (D108 · M2). mock 어댑터, 임시 루트."""
from __future__ import annotations

import asyncio

import pytest

pytestmark = pytest.mark.human_api

from _surface_helpers import _c, _gated, _until_done, _until_waiting, app


def test_r1_approve_on_stopped_run_is_refused(app):
    async def go():
        async with _c(app) as c:
            r = await c.post("/api/runs", json={"query": "q", "structure": _gated()})
            run_id = r.json()["run_id"]
            await _until_waiting(c, run_id)
            assert (await c.post(f"/api/runs/{run_id}/stop")).status_code == 200
            done = await _until_done(c, run_id)
            assert done["status"] == "stopped"
            r2 = await c.post(f"/api/runs/{run_id}/nodes/gate/approve", json={"text": "late"})
            return r2.status_code

    assert asyncio.run(go()) in (404, 409)
