"""승인 API 는 질문마다 첫 답만 받는다(D575). 거절한 답은 409 이고, 승인 상자가 보일 까닭이 문구로 갈린다."""
from __future__ import annotations

import asyncio

import pytest

pytestmark = pytest.mark.human_api

from _surface_helpers import _c, _until_done, _until_waiting, app


def _team(sid: str, nodes: list[dict], edges: list[dict], final: str) -> dict:
    return {
        "meta": {"id": sid, "name": sid, "version": 1, "status": "draft"},
        "graph": {"nodes": nodes, "edges": edges, "parallel_groups": [], "final_output": final},
        "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0},
    }


def _two_waits() -> dict:
    """planner → gate → hold → impl. gate 에 답한 뒤에도 run 은 hold 에서 기다리며 살아 있다."""
    return _team("two-waits", [
        {"id": "planner", "model": {"id": "claude-code"}, "role_prompt": "plan"},
        {"id": "gate", "kind": "human", "prompt": "ok?"},
        {"id": "hold", "kind": "human", "prompt": "still ok?"},
        {"id": "impl", "model": {"id": "claude-code"}, "role_prompt": "do"},
    ], [
        {"from": "planner", "to": "gate", "transfer": {"mode": "relay"}},
        {"from": "gate", "to": "hold", "transfer": {"mode": "relay"}},
        {"from": "hold", "to": "impl", "transfer": {"mode": "relay"}},
    ], "impl")


def _join() -> dict:
    """합류 노드에 승인 엣지가 둘이다. 같은 노드 id 로 질문이 둘 연달아 온다(D109)."""
    return _team("join", [
        {"id": "left", "model": {"id": "claude-code"}, "role_prompt": "left"},
        {"id": "right", "model": {"id": "claude-code"}, "role_prompt": "right"},
        {"id": "join", "model": {"id": "claude-code"}, "role_prompt": "join"},
    ], [
        {"from": "left", "to": "join", "transfer": {"mode": "relay"}, "approval": True},
        {"from": "right", "to": "join", "transfer": {"mode": "relay"}, "approval": True},
    ], "join")


async def _asks(c, rid: str, node: str, n: int, tries: int = 500) -> list[dict]:
    """이 노드에 온 `approval_required` 사건이 n 개가 될 때까지 기다려 돌려준다."""
    for _ in range(tries):
        events = (await c.get(f"/api/runs/{rid}/events", params={"since": 0})).json()["events"]
        asks = [e for e in events if e["event"] == "approval_required" and e.get("node") == node]
        if len(asks) >= n:
            return asks
        await asyncio.sleep(0.01)
    raise AssertionError(f"{node} was asked fewer than {n} times")


async def test_a_second_answer_to_the_same_question_is_refused(app):
    async with _c(app) as c:
        rid = (await c.post("/api/runs", json={"query": "q", "structure": _two_waits()})).json()["run_id"]
        await _until_waiting(c, rid, "gate")
        first = await c.post(f"/api/runs/{rid}/nodes/gate/approve", json={"text": "FIRST-NOTE"})
        assert first.status_code == 200, first.text
        again = await c.post(f"/api/runs/{rid}/nodes/gate/approve", json={"text": "SECOND-NOTE"})
        late = await c.post(f"/api/runs/{rid}/nodes/gate/reject", json={"text": "THIRD-NOTE"})
        for refused in (again, late):
            assert refused.status_code == 409, refused.text
            assert refused.json()["detail"] == "Node 'gate' was already answered (approved)"
        await _until_waiting(c, rid, "hold")
        assert (await c.post(f"/api/runs/{rid}/nodes/hold/approve", json={})).status_code == 200
        final = await _until_done(c, rid)
    assert final["status"] == "completed"
    gate = next(e for e in final["node_executions"] if e["node"] == "gate")
    assert gate["output_raw"] == "approved: FIRST-NOTE"


async def test_an_answer_carrying_an_earlier_question_id_is_refused(app):
    async with _c(app) as c:
        rid = (await c.post("/api/runs", json={"query": "q", "structure": _join()})).json()["run_id"]
        a = (await _asks(c, rid, "join", 1))[0]["ask_id"]
        first = await c.post(f"/api/runs/{rid}/nodes/join/approve", json={"text": "A-NOTE", "ask_id": a})
        assert first.status_code == 200, first.text
        asks = await _asks(c, rid, "join", 2)
        assert asks[1]["ask_id"] and asks[1]["ask_id"] != a
        stale = await c.post(f"/api/runs/{rid}/nodes/join/reject", json={"text": "STALE-NOTE", "ask_id": a})
        assert stale.status_code == 409, stale.text
        assert stale.json()["detail"] == "That question to 'join' was already answered"
        # ask_id 가 없는 본문(옛 클라이언트, CLI)은 지금 걸린 질문의 답이다
        second = await c.post(f"/api/runs/{rid}/nodes/join/approve", json={"text": "B-NOTE"})
        assert second.status_code == 200, second.text
        final = await _until_done(c, rid)
    assert final["status"] == "completed"
    join = next(e for e in final["node_executions"] if e["node"] == "join")["prompt_composed"]
    assert "A-NOTE" in join and "B-NOTE" in join
    assert "STALE-NOTE" not in join
