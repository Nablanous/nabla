"""정지 **뒤에** 시작한 사람 대기도 스스로 빠진다 (E-3).

`request_stop` 은 그 시점에 있던 이벤트만 깨운다. 병렬 그룹 [agent, human] 을 max_parallel 1 로 돌리면 human 은
agent 가 끝난 뒤(정지로 끊긴 뒤) 세마포어를 얻어 **새** 이벤트를 걸고 기다렸다 — 아무도 세우지 않아 run 이 끝나지
않고 run.json 이 안 써졌다. `_edge_gate` 는 이미 "무장 뒤 검사" 를 했고 `_run_human` 은 안 했다.
"""
from __future__ import annotations

import asyncio

from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import make_runner, node, team


class Blocking(MockAdapter):
    """정지로 취소될 때까지 끝나지 않는 호출 — 시간 가정 없이 '도는 중' 을 만든다."""

    async def call(self, prompt, node_spec, ws, **kw):
        await asyncio.Event().wait()
        return await super().call(prompt, node_spec, ws, **kw)


def test_a_human_node_that_starts_after_the_stop_does_not_wait_forever(tmp_path):
    s = team([node("w"), {"id": "h", "kind": "human", "prompt": "approve?"}, node("out")],
             [{"from": "w", "to": "out", "transfer": {"mode": "relay", "payload": "full"}},
              {"from": "h", "to": "out", "transfer": {"mode": "relay", "payload": "full"}}],
             "out", policy={"max_parallel": 1},
             groups=[{"id": "g", "nodes": ["w", "h"], "rounds": 1}])

    async def go():
        r = make_runner(s, tmp_path, factory=lambda e: Blocking(e), human_policy="wait")
        task = asyncio.create_task(r.run())
        for _ in range(500):
            if (r.node_states.get("w") or {}).get("state") == "running":
                break
            await asyncio.sleep(0.01)
        r.request_stop()
        return await asyncio.wait_for(task, timeout=10), r

    out, r = asyncio.run(go())
    assert out["status"] == "stopped"
    assert out["node_states"]["h"]["state"] == "stopped"
    assert out["outcome"]["stopped_by_user"] is True
    assert (r.run_dir / "run.json").exists()


def test_a_human_node_armed_after_the_stop_leaves_by_itself(tmp_path):
    """가드 자체를 잰다 — 정지가 먼저 오고 human 노드가 그 뒤에 이벤트를 건다(깨울 이벤트가 그때 없었다).
    human 노드가 병렬 슬롯을 안 잡게 된 뒤(E-29)로 그룹 시나리오는 무장이 정지보다 앞서므로 이 길을 따로 연다."""
    s = team([{"id": "h", "kind": "human", "prompt": "approve?"}, node("out")],
             [{"from": "h", "to": "out", "transfer": {"mode": "relay", "payload": "full"}}], "out")

    async def go():
        r = make_runner(s, tmp_path, human_policy="wait")
        r.request_stop()
        return await asyncio.wait_for(r.run(), timeout=10)

    out = asyncio.run(go())
    assert out["status"] == "stopped" and out["node_states"]["h"]["state"] == "stopped"


def test_a_stop_that_lands_with_the_last_approval_is_not_completed(tmp_path):
    """마지막 human 노드 승인과 정지가 겹치면(답이 먼저 와 노드가 끝났다) 예전엔 status completed 인데 outcome.stopped_by_user
    가 True 였다(2차 감사 V2-E-19). 사용자 중지는 completed 로 적히지 않는다(D116) — 승인은 기록에 남고 run 은 stopped 다."""
    s = team([node("draft"), {"id": "approve", "kind": "human", "prompt": "ok?"}],
             [{"from": "draft", "to": "approve", "transfer": {"mode": "relay", "payload": "full"}}], "approve")
    r = make_runner(s, tmp_path, human_policy="wait")

    def cb(t, d):
        if t == "approval_required":
            r.resolve_human(d["node"], True, "fine")
            r.request_stop()

    r.event_cb = cb
    out = asyncio.run(r.run())
    assert out["outcome"]["stopped_by_user"] is True
    assert out["status"] == "stopped", out["status"]
