"""사람 노드는 기다리는 동안 병렬 슬롯을 쥐지 않는다 (E-29).

예전엔 human 노드가 세마포어 안에서 기다려, 슬롯이 하나(공유 작업 폴더·max_parallel 1)면 사람이 답할 때까지
같은 그룹의 다른 노드가 전부 멈췄다 — 승인자는 그 노드의 결과를 보고 판단할 수도 없었다.
"""
from __future__ import annotations

import asyncio

from _m2_helpers import make_runner, node, team


def test_a_waiting_human_does_not_block_its_group_sibling(tmp_path):
    s = team([{"id": "h", "kind": "human", "prompt": "approve?"}, node("w"), node("out")],
             [{"from": "h", "to": "out", "transfer": {"mode": "relay", "payload": "full"}},
              {"from": "w", "to": "out", "transfer": {"mode": "relay", "payload": "full"}}],
             "out", policy={"max_parallel": 1},
             groups=[{"id": "g", "nodes": ["h", "w"], "rounds": 1}])

    async def go():
        r = make_runner(s, tmp_path, human_policy="wait")

        async def approve_after_sibling():
            for _ in range(1000):
                if (r.node_states.get("w") or {}).get("state") == "done":
                    break
                await asyncio.sleep(0.01)
            r.resolve_human("h", True, "ok")

        r.event_cb = lambda t, d: asyncio.ensure_future(approve_after_sibling()) \
            if t == "approval_required" else None
        return await asyncio.wait_for(r.run(), timeout=15)

    out = asyncio.run(go())
    assert out["status"] == "completed"
    order = [e["node"] for e in out["node_executions"]]
    assert order.index("w") < order.index("h"), "사람이 기다리는 동안 형제 노드가 못 돌았다"
