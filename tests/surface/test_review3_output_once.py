"""출력 조각은 이벤트 스트림에 **한 번**만 (검토 루프 3 #1).

서버가 `node_output` 을 `node_progress` 로 복제하고 progress_cb 로 한 번 더 실어 Build 의 Live 절에
같은 줄이 세 번 찍혔다. 이제 러너의 `node_output` 하나만 흐른다. mock · 격리 루트.
"""
from __future__ import annotations

import pytest

from backend.executor.adapters.mock import MockAdapter

from _surface_helpers import _c, make_surface_app, until_events_done


class Chatty(MockAdapter):
    """답하기 전에 진행 조각 셋을 흘린다 — 어댑터가 스트리밍하는 흉내."""

    async def call(self, prompt, node_spec, workspace_dir, **kw):
        cb = kw.get("on_progress")
        if cb is not None:
            for t in ("alpha", "beta", "gamma"):
                cb({"kind": "say", "text": t})
        return await super().call(prompt, node_spec, workspace_dir, **kw)


@pytest.fixture
def app(tmp_path, monkeypatch):
    return make_surface_app(tmp_path, monkeypatch, adapter_cls=Chatty)


def _solo():
    return {
        "meta": {"id": "solo_out", "name": "solo", "version": 1, "status": "draft"},
        "graph": {"nodes": [{"id": "a", "model": {"id": "claude-code"}, "role_prompt": "say"}],
                  "edges": [], "parallel_groups": [], "final_output": "a"},
        "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0},
    }


async def _wait_done(c, run_id):
    return (await until_events_done(c, run_id, tries=500))["events"]


async def test_each_output_delta_appears_exactly_once(app):
    async with _c(app) as c:
        r = await c.post("/api/runs", json={"structure": _solo(), "query": "hi", "permission": "plan"})
        assert r.status_code == 200, r.text
        events = await _wait_done(c, r.json()["run_id"])
    outs = [e["text"] for e in events if e["event"] == "node_output"]
    assert outs == ["alpha", "beta", "gamma"], outs
    assert not [e for e in events if e["event"] == "node_progress"]
