"""그룹 멤버들의 재작업 루프는 본문이 겹치지 않으면 동시에 돈다 (E-20).

gauntlet 의 파트별 재작업(critic_x→builder_x)은 그룹 처리 뒤 멤버 순서대로 하나씩 돌아, 첫 라운드는 병렬인데
재작업 라운드는 레인 수만큼 벽시계가 늘었다(감사 재현: 첫 라운드 동시성 3, 재작업 1). 팀은 `tests/_teams.py` 의 `gauntlet` 이다.
"""
from __future__ import annotations

import asyncio
import json

from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, make_runner, node, team
from _teams import gauntlet


class Lanes(MockAdapter):
    """재작업 회차의 빌더 셋이 **동시에 안에** 있어야 풀리는 장벽 — 시간 가정 없이 병렬을 잰다."""

    def __init__(self, entry, state):
        super().__init__(entry)
        self._st = state

    async def call(self, prompt, node_spec, ws, **kw):
        nid = node_spec["id"]
        n = self._st["calls"][nid] = self._st["calls"].get(nid, 0) + 1
        if nid.startswith("builder") and n == 2:                  # 재작업 회차
            self._st["in_rework"] += 1
            self._st["peak"] = max(self._st["peak"], self._st["in_rework"])
            if self._st["peak"] >= 3:
                self._st["all_in"].set()
            try:
                await asyncio.wait_for(self._st["all_in"].wait(), timeout=10)
            except asyncio.TimeoutError:
                pass
            self._st["in_rework"] -= 1
        if nid.startswith("critic") or nid == "final_critic":
            v = "fail" if (nid.startswith("critic") and n == 1) else "pass"
            return AdapterResult(text=json.dumps({"winner": "work", "verdict": v, "biggest_gap": "g",
                                                  "instruction": "i"}), duration=0.0, ok=True)
        if nid == "lead":
            return AdapterResult(text=json.dumps({"bar": "b", "parts": ["p1", "p2", "p3"]}), duration=0.0, ok=True)
        return AdapterResult(text=f"{nid} output #{n}", duration=0.0, ok=True)


def test_gauntlet_rework_lanes_run_in_parallel(tmp_path):
    # 레인 셋(builder_x ⇄ critic_x)이 그룹 parts · gauntlet 으로 묶인 9노드 팀 — max_parallel 3 이라야 셋이 같이 돈다
    s = gauntlet()

    async def go():
        st = {"calls": {}, "in_rework": 0, "peak": 0, "all_in": asyncio.Event()}
        r = make_runner(s, tmp_path, factory=lambda e: Lanes(e, st))
        return await r.run(), st

    out, st = asyncio.run(go())
    assert out["status"] == "completed" and not out["outcome"]["unresolved"]
    assert st["peak"] == 3, f"재작업 레인이 병렬로 돌지 않았다(peak={st['peak']})"
    assert {k: v for k, v in out["loop_counts"].items() if k.startswith("critic")} == {
        "critic_a->builder_a": 1, "critic_b->builder_b": 1, "critic_c->builder_c": 1}


def test_overlapping_loop_bodies_still_run_one_at_a_time(tmp_path):
    """두 판정 노드의 루프 본문이 같은 노드를 품으면 동시에 돌리면 안 된다 — 같은 노드를 두 루프가 고친다.

    호출 **순서**로 잰다(2차 감사 테스트 품질). 예전 테스트는 w 호출의 동시성(peak)을 쟀는데, 같은 노드의 호출은 세션의
    turn_lock 이 어차피 직렬화해서 두 루프가 동시에 돌아도 peak 가 1 이었다 — 겹침 가드를 지워도 초록(돌연변이
    E20.overlap_ignored). 하나씩이면 첫 라운드(w, c1, c2) 뒤가 [w, c1, w, c2] 이고, 겹쳐 돌면 [w, w, c1, c2] 류로 섞인다.
    """
    V = {"verdict": "pass|fail", "feedback": "str"}
    order: list[str] = []

    class Rec(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            order.append(node_spec["id"])
            await asyncio.sleep(0.02)
            return await super().call(prompt, node_spec, ws, **kw)

    s = team([node("w"), node("c1", output_contract="structured_json", output_schema=V),
              node("c2", output_contract="structured_json", output_schema=V)],
             [edge("w", "c1"), edge("w", "c2"),
              edge("c1", "w", condition="output.verdict != 'pass'", max_iterations=1),
              edge("c2", "w", condition="output.verdict != 'pass'", max_iterations=1)],
             "w", groups=[{"id": "g", "nodes": ["c1", "c2"], "rounds": 1}])
    out = asyncio.run(make_runner(s, tmp_path, factory=lambda e: Rec(e)).run())
    assert out["status"] == "completed"
    assert order[3:] == ["w", "c1", "w", "c2"], order
