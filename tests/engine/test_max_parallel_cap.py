"""policy.max_parallel 이 동시 호출 수의 **정확한** 상한이다 — 넘지도, 그보다 좁히지도 않는다.

그룹 순차화(peak 1)와 완전 병렬(peak = 멤버 수)은 다른 테스트가 재지만, 멤버가 상한보다 많을 때 상한만큼만 겹치는지는
아무도 안 쟀다. 세마포어를 노드별로 고르는 길(`_sem_for`·`_slot`, E-9·E-29)을 바꿀 때 조용히 깨질 수 있는 자리다.
"""
from __future__ import annotations

import asyncio

from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, make_runner, node, team


class Gauge(MockAdapter):
    """동시에 몇 개가 안에 있는지 잰다. 상한만큼 모일 때까지 붙잡아 '우연히 순차' 를 배제한다 — 상한이 더 좁게
    걸려 있으면 모이지 못하고 대기 시간 초과로 풀려 peak 가 상한보다 작게 나온다(멈추지 않고 실패한다)."""

    def __init__(self, entry, live, cap, total):
        super().__init__(entry)
        self._live = live
        self._cap = cap
        self._total = total

    async def call(self, prompt, node_spec, ws, **kw):
        if node_spec["id"] == "syn":
            return await super().call(prompt, node_spec, ws, **kw)
        live = self._live
        live["now"] += 1
        live["started"] += 1
        live["peak"] = max(live["peak"], live["now"])
        if live["now"] >= self._cap:
            live["full"].set()
        try:
            # 뒤에 올 호출이 남아 있을 때만 모이기를 기다린다 — 마지막 홀수 호출이 짝을 기다리며 서지 않게
            if live["started"] < self._total:
                try:
                    await asyncio.wait_for(live["full"].wait(), timeout=5)
                except asyncio.TimeoutError:
                    pass
            # 상한이 뚫려 있으면 같은 틱에 준비된 형제들이 이 사이에 들어온다
            await asyncio.sleep(0.02)
        finally:
            live["now"] -= 1
            if live["now"] < self._cap:
                live["full"].clear()
        return await super().call(prompt, node_spec, ws, **kw)


def _team(members: int, cap: int):
    ids = [f"m{i}" for i in range(members)]
    return team([node(i) for i in ids] + [node("syn")],
                [edge(i, "syn") for i in ids], "syn",
                policy={"max_parallel": cap},
                groups=[{"id": "g", "nodes": ids, "rounds": 1}])


def test_a_group_larger_than_the_cap_overlaps_exactly_cap_calls(tmp_path):
    live = {"now": 0, "started": 0, "peak": 0, "full": asyncio.Event()}

    def factory(e):
        return Gauge(e, live, 2, 5)

    async def go():
        live["full"] = asyncio.Event()   # 실행 루프 안에서 만든다
        return await make_runner(_team(5, 2), tmp_path, factory=factory).run()

    out = asyncio.run(go())
    assert out["status"] == "completed"
    assert live["peak"] == 2, f"max_parallel 2 인데 peak={live['peak']}"
    assert sorted(e["node"] for e in out["node_executions"] if e["node"] != "syn") == [f"m{i}" for i in range(5)]


def test_independent_standalone_nodes_run_one_at_a_time(tmp_path):
    """그룹이 아닌 독립 노드는 선언 순서로 하나씩 돈다(스케줄러가 준비된 standalone 을 순서대로 await) — 상한과 무관하게
    peak 1 이다. 이 사실이 바뀌면(standalone 병렬화) 상한 검사를 여기에도 걸어야 하므로 현재 동작을 고정해 둔다."""
    live = {"now": 0, "started": 0, "peak": 0, "full": asyncio.Event()}
    s = team([node("a"), node("b"), node("c"), node("syn")],
             [edge("a", "syn"), edge("b", "syn"), edge("c", "syn")], "syn", policy={"max_parallel": 3})

    async def go():
        live["full"] = asyncio.Event()
        return await make_runner(s, tmp_path, factory=lambda e: Gauge(e, live, 1, 3)).run()

    out = asyncio.run(go())
    assert out["status"] == "completed" and live["peak"] == 1
