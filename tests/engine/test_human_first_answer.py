"""사람의 답은 질문마다 첫 답 하나만 받는다(D575).

같은 질문에 두 번째 결정(다른 브라우저, CLI, 두 번째 사람)이 오면 덮어쓰지도 조용히 버리지도 않고 거절한다.
엣지 게이트는 타깃 노드 id 로 묻기 때문에 합류 노드는 한 id 로 질문을 여럿 연달아 낸다. 그래서 질문마다
`approval_required` 에 `ask_id` 가 붙고, 앞 질문의 id 로 온 늦은 답은 지금 질문의 답이 되지 않는다.
"""
from __future__ import annotations

import asyncio

from backend.executor.team_runner import TeamRunner

from _m2_helpers import edge, events_of, make_runner, node, run, team

FIRST = {"proof": "session", "session": "aaaa1111"}
SECOND = {"proof": "session", "session": "bbbb2222"}


def _gated():
    gate = {"id": "gate", "kind": "human", "prompt": "Approve the plan?"}
    return team([node("planner"), gate, node("implementer")],
                 [edge("planner", "gate"), edge("gate", "implementer")], "implementer")


def _join():
    """합류 노드에 승인 엣지가 둘이다. 한 노드 id 로 질문이 둘 연달아 온다(D109)."""
    return team([node("left"), node("right"), node("join")],
                 [edge("left", "join", approval=True), edge("right", "join", approval=True)], "join")


def _with_back_loop():
    """coder → checker → publisher. checker→coder 는 조건 루프, checker→publisher 에 게이트."""
    checker = node("checker", output_contract="structured_json",
                   output_schema={"verdict": "pass|fail", "failed_items": "list", "feedback": "str"})
    return team(
        [node("coder"), checker, node("publisher")],
        [edge("coder", "checker"),
         edge("checker", "coder", condition="output.verdict == 'fail'", max_iterations=3),
         edge("checker", "publisher", approval=True)],
        "publisher",
    )


async def _wait_state(r: TeamRunner, nid: str, state: str, timeout: float = 5.0) -> None:
    for _ in range(int(timeout / 0.01)):
        if (r.node_states.get(nid) or {}).get("state") == state:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"{nid} never reached {state}: {r.node_states.get(nid)}")


async def _asks(r: TeamRunner, nid: str, n: int, timeout: float = 5.0) -> list[dict]:
    """이 노드에 온 `approval_required` 가 n 개가 될 때까지 기다려 그 사건들을 돌려준다."""
    for _ in range(int(timeout / 0.01)):
        asks = [e for e in events_of(r) if e["event"] == "approval_required" and e.get("node") == nid]
        if len(asks) >= n:
            return asks
        await asyncio.sleep(0.01)
    raise AssertionError(f"{nid} was asked fewer than {n} times")


def _prompt_of(out: dict, nid: str) -> str:
    return "\n".join(e["prompt_composed"] for e in out["node_executions"] if e["node"] == nid)


def test_a_second_decision_on_the_same_question_is_refused_and_the_first_approval_stands(tmp_path):
    async def go():
        r = make_runner(_gated(), tmp_path, human_policy="wait")
        task = asyncio.create_task(r.run())
        ask = (await _asks(r, "gate", 1))[0]
        assert ask["ask_id"]
        assert r.resolve_human("gate", True, "FIRST-NOTE", proof=FIRST, ask_id=ask["ask_id"])
        # 대기자가 깨어나기 전, 같은 틱에 온 두 번째 · 세 번째 결정
        assert r.resolve_human("gate", True, "SECOND-NOTE", proof=SECOND) is False
        assert r.resolve_human("gate", False, "THIRD-NOTE") is False
        return await task

    out = asyncio.run(go())
    assert out["status"] == "completed"
    gate = next(e for e in out["node_executions"] if e["node"] == "gate")
    assert gate["output_parsed"] == {"decision": "approved", "comment": "FIRST-NOTE"}
    assert out["node_states"]["gate"]["approval"] == FIRST
    impl = _prompt_of(out, "implementer")
    assert "FIRST-NOTE" in impl
    assert "SECOND-NOTE" not in impl and "THIRD-NOTE" not in impl


def test_a_rejection_that_lands_first_wins_over_a_later_approval(tmp_path):
    async def go():
        r = make_runner(_gated(), tmp_path, human_policy="wait")
        task = asyncio.create_task(r.run())
        await _wait_state(r, "gate", "waiting")
        assert r.resolve_human("gate", False, "NOT-LIKE-THIS")
        assert r.resolve_human("gate", True, "SHIP-IT", proof=FIRST) is False
        return await task

    out = asyncio.run(go())
    assert out["status"] == "stopped"
    st = out["node_states"]["gate"]
    assert st["state"] == "stopped" and st["reason"] == "rejected"
    assert "approval" not in st
    gate = next(e for e in out["node_executions"] if e["node"] == "gate")
    assert gate["output_raw"] == "rejected: NOT-LIKE-THIS"
    assert not any(e["node"] == "implementer" for e in out["node_executions"])


def test_each_gate_into_a_join_node_is_its_own_question(tmp_path):
    async def go():
        r = make_runner(_join(), tmp_path, human_policy="wait")
        task = asyncio.create_task(r.run())
        a = (await _asks(r, "join", 1))[0]["ask_id"]
        assert r.resolve_human("join", True, "A-NOTE", ask_id=a)
        assert r.resolve_human("join", True, "A-AGAIN", ask_id=a) is False
        assert r.resolve_human("join", False, "A-REJECT") is False
        asks = await _asks(r, "join", 2)
        b = asks[1]["ask_id"]
        assert b and b != a
        # 앞 질문의 id 를 든 늦은 답은 지금 질문(B)의 답이 되지 않는다
        assert r.resolve_human("join", True, "STALE-NOTE", ask_id=a) is False
        assert r.resolve_human("join", True, "B-NOTE", ask_id=b)
        return await task, asks

    out, asks = asyncio.run(go())
    assert out["status"] == "completed"
    assert sorted(e["edge"] for e in asks) == ["left->join", "right->join"]
    join = _prompt_of(out, "join")
    assert "A-NOTE" in join and "B-NOTE" in join
    for refused in ("A-AGAIN", "A-REJECT", "STALE-NOTE"):
        assert refused not in join


def test_a_reask_after_a_rejection_is_a_new_question(tmp_path):
    async def go():
        r = make_runner(_with_back_loop(), tmp_path, human_policy="wait")
        task = asyncio.create_task(r.run())
        a = (await _asks(r, "publisher", 1))[0]["ask_id"]
        assert r.resolve_human("publisher", False, "TABLE-IS-EMPTY", ask_id=a)
        asks = await _asks(r, "publisher", 2)          # 되돌린 회차가 끝나고 다시 묻는다
        b = asks[1]["ask_id"]
        assert b and b != a
        assert r.resolve_human("publisher", True, "STALE-NOTE", ask_id=a) is False
        assert r.resolve_human("publisher", True, "NOW-FINE", ask_id=b)
        return await task

    out = asyncio.run(go())
    assert out["status"] == "completed"
    assert "TABLE-IS-EMPTY" in _prompt_of(out, "coder")
    publisher = _prompt_of(out, "publisher")
    assert "NOW-FINE" in publisher and "STALE-NOTE" not in publisher


def test_a_resumed_run_asks_with_a_new_id(tmp_path):
    """재개는 새 러너다. 멈추기 전 질문의 id 로는 재개한 run 의 질문에 답하지 못한다."""
    stopped, r1 = run(_gated(), tmp_path, human_policy="stop")
    assert stopped["status"] == "stopped"
    a = next(e for e in events_of(r1) if e["event"] == "approval_required")["ask_id"]

    async def go():
        r2 = make_runner(_gated(), tmp_path, human_policy="wait", resume_from=stopped)
        task = asyncio.create_task(r2.run())
        b = (await _asks(r2, "gate", 1))[0]["ask_id"]
        assert b and b != a
        assert r2.resolve_human("gate", True, "STALE-NOTE", ask_id=a) is False
        assert r2.resolve_human("gate", True, "GO", ask_id=b)
        return await task

    out = asyncio.run(go())
    assert out["status"] == "completed"
    gate = next(e for e in out["node_executions"] if e["node"] == "gate")
    assert gate["output_raw"] == "approved: GO"
