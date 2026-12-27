"""절단 하나는 한 번만 기록된다 (E-26).

게이트 미리보기·루프 회차마다 같은 입력을 다시 조립해, 엣지 하나의 같은 절단이 `outcome.truncated` 에 네 번
적혔다 — CLI 는 앞 세 줄만 보여 주므로 다른 엣지의 절단이 가려질 수 있었다.
"""
from __future__ import annotations

import asyncio
import json

from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, make_runner, node, team

V = {"verdict": "pass|fail", "feedback": "str"}


class Long(MockAdapter):
    async def call(self, prompt, node_spec, ws, **kw):
        if node_spec["id"] == "a":
            return AdapterResult(text="X" * 500, duration=0.0, ok=True)
        if node_spec["id"] == "z":
            return AdapterResult(text="Z" * 500, duration=0.0, ok=True)
        return await super().call(prompt, node_spec, ws, **kw)


def test_the_same_truncation_is_recorded_once_per_edge(tmp_path):
    cap = {"mode": "relay", "payload": "full", "cap": 10}
    s = team([node("a"), node("z"), node("b"), node("v", output_contract="structured_json", output_schema=V)],
             [dict(edge("a", "b", approval=True), transfer=cap), dict(edge("z", "b"), transfer=cap),
              edge("b", "v"), edge("v", "b", condition="output.verdict != 'pass'", max_iterations=3)],
             "b")
    F = json.dumps({"verdict": "fail", "feedback": "no"})

    async def go():
        r = make_runner(s, tmp_path, factory=lambda e: Long(e, scripted={"v": [F, F, json.dumps(
            {"verdict": "pass", "feedback": "ok"})]}), human_policy="wait")
        r.event_cb = lambda t, d: r.resolve_human(d["node"], True, None) if t == "approval_required" else None
        return await r.run()

    out = asyncio.run(go())
    assert out["loop_counts"]["v->b"] == 2
    assert [t["edge"] for t in out["outcome"]["truncated"]] == ["a->b", "z->b"]
