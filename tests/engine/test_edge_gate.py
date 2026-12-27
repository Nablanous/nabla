"""엣지 승인 게이트 — edge `approval` 의 엔진 의미론 (D109 · S4 edge-human-gate).

`kind: human` 노드(D108, `test_human_node.py`)와 다른 점을 고정한다: 게이트는 **노드가 아니라
인계에** 붙고, 게이트에서 멈춘 노드는 **시작한 적이 없으므로** `node_start`/`node_end` 짝을
내지 않는다(불변식 6 — 새 사실은 `reason` 으로만).
"""
from __future__ import annotations

import asyncio

from backend.executor.team_runner import TeamRunner
from backend.schema.validator import validate_structure

from _m2_helpers import edge, events_of, make_runner, node, run, team


def _straight():
    """planner → implementer, 인계에 승인 게이트."""
    return team([node("planner"), node("implementer")],
                [edge("planner", "implementer", approval=True)],
                "implementer")


def _with_back_loop():
    """coder → checker → publisher. checker→coder 는 조건 루프, checker→publisher 에 게이트."""
    checker = node("checker", output_contract="structured_json",
                   output_schema={"verdict": "pass|fail", "failed_items": "list",
                                  "feedback": "str"})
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


async def _wait_asks(r: TeamRunner, nid: str, n: int, timeout: float = 5.0) -> list[dict]:
    """`approval_required` 가 이 노드로 n 번 올 때까지. 게이트가 다시 묻는 것을 기다린다."""
    for _ in range(int(timeout / 0.01)):
        asks = [e for e in events_of(r)
                if e["event"] == "approval_required" and e.get("node") == nid]
        if len(asks) >= n:
            return asks
        await asyncio.sleep(0.01)
    raise AssertionError(f"{nid} was asked fewer than {n} times")


def _prompt_of(out: dict, nid: str) -> str:
    return "\n".join(e["prompt_composed"] for e in out["node_executions"] if e["node"] == nid)


# ── 승인 ────────────────────────────────────────────────────────────

def test_approval_comment_reaches_the_downstream_node(tmp_path):
    async def go():
        r = make_runner(_straight(), tmp_path, human_policy="wait")
        task = asyncio.create_task(r.run())
        await _wait_state(r, "implementer", "waiting")
        assert r.waiting_nodes() == ["implementer"]
        assert r.resolve_human("implementer", True, "keep the diff under 50 lines")
        return await task, r

    out, r = asyncio.run(go())
    assert out["status"] == "completed"
    impl = _prompt_of(out, "implementer")
    assert "[승인자 코멘트]" in impl
    assert "keep the diff under 50 lines" in impl
    ask = next(e for e in events_of(r) if e["event"] == "approval_required")
    assert ask["node"] == "implementer"
    assert ask["edge"] == "planner->implementer"


def test_an_approval_without_a_comment_adds_no_block(tmp_path):
    async def go():
        r = make_runner(_straight(), tmp_path, human_policy="wait")
        task = asyncio.create_task(r.run())
        await _wait_state(r, "implementer", "waiting")
        r.resolve_human("implementer", True)
        return await task

    out = asyncio.run(go())
    assert out["status"] == "completed"
    assert "[승인자 코멘트]" not in _prompt_of(out, "implementer")


# ── 거절 ────────────────────────────────────────────────────────────

def test_rejection_without_a_loop_stops_the_run(tmp_path):
    async def go():
        r = make_runner(_straight(), tmp_path, human_policy="wait")
        task = asyncio.create_task(r.run())
        await _wait_state(r, "implementer", "waiting")
        r.resolve_human("implementer", False, "wrong approach")
        return await task, r

    out, r = asyncio.run(go())
    assert out["status"] == "stopped"
    st = out["node_states"]["implementer"]
    assert st["state"] == "stopped" and st["reason"] == "rejected"
    # 게이트에서 멈춘 노드는 **부른 적이 없다** — 실행 기록도 없다.
    assert not any(e["node"] == "implementer" for e in out["node_executions"])


def test_the_gate_emits_no_node_end(tmp_path):
    """불변식 6 — status 어휘는 `node_end` 의 계약이다. 게이트 노드는 그 줄을 만들지 않는다."""
    async def go():
        r = make_runner(_straight(), tmp_path, human_policy="wait")
        task = asyncio.create_task(r.run())
        await _wait_state(r, "implementer", "waiting")
        r.resolve_human("implementer", False, "no")
        await task
        return r

    r = asyncio.run(go())
    evs = events_of(r)
    assert not any(e["event"] in ("node_start", "node_end") and e.get("node") == "implementer"
                   for e in evs)
    # 새 상태 토큰을 만들지 않았다 — 새 사실은 node_state 의 reason 이다.
    assert any(e["event"] == "node_state" and e.get("node") == "implementer"
               and e.get("reason") == "rejected" for e in evs)


def test_rejection_with_a_loop_edge_runs_one_more_round(tmp_path):
    async def go():
        r = make_runner(_with_back_loop(), tmp_path, human_policy="wait")
        task = asyncio.create_task(r.run())
        await _wait_asks(r, "publisher", 1)
        before = dict(r.loop_counts)
        r.resolve_human("publisher", False, "표가 여전히 비어 있다")
        await _wait_asks(r, "publisher", 2)          # 되돌린 회차가 끝나고 다시 묻는다
        after = dict(r.loop_counts)
        r.resolve_human("publisher", True, "이제 됐다")
        return await task, before, after

    out, before, after = asyncio.run(go())
    assert out["status"] == "completed"
    key = "checker->coder"
    assert after[key] == before[key] + 1, "거절이 뒤 루프를 정확히 한 회차 더 돌려야 한다"
    # 코멘트가 [검증 피드백] 자리에 들어갔다.
    assert "[검증 피드백]" in _prompt_of(out, "coder")
    assert "표가 여전히 비어 있다" in _prompt_of(out, "coder")
    # 최종 승인 코멘트는 게이트 타깃으로.
    assert "이제 됐다" in _prompt_of(out, "publisher")


def test_rejection_stops_once_the_loop_cap_is_spent(tmp_path):
    """되돌릴 회차가 남지 않으면 게이트는 rejected 로 닫는다 — 상한은 새로 만들지 않는다."""
    # max_iterations=3 중 한 회차는 검증자 루프가 이미 쓴다 → 거절이 되돌릴 수 있는 것은 둘.
    # 셋째 거절은 되돌릴 곳이 없어 게이트가 닫는다.
    async def go():
        r = make_runner(_with_back_loop(), tmp_path, human_policy="wait")
        task = asyncio.create_task(r.run())
        for i in (1, 2, 3):
            await _wait_asks(r, "publisher", i)
            assert r.resolve_human("publisher", False, f"reject #{i}")
        return await task, r

    out, r = asyncio.run(go())
    assert out["status"] == "stopped"
    assert out["node_states"]["publisher"]["reason"] == "rejected"
    assert r.loop_counts["checker->coder"] == 3, "max_iterations 를 넘어 돌지 않는다"


# ── human_policy 세 갈래 ────────────────────────────────────────────

def test_auto_approve_never_waits(tmp_path):
    out, r = run(_straight(), tmp_path, human_policy="auto_approve")
    assert out["status"] == "completed"
    assert not [e for e in events_of(r) if e["event"] == "approval_required"]
    assert "[승인자 코멘트]" not in _prompt_of(out, "implementer")


def test_stop_policy_halts_at_the_gate(tmp_path):
    """CLI 기본. 게이트를 만나면 멈추고 `nabla resume` 이 이어간다."""
    out, r = run(_straight(), tmp_path, human_policy="stop")
    assert out["status"] == "stopped"
    assert not out["outcome"]["stopped_by_user"], "사용자 중지가 아니다 — 게이트다"
    asks = [e for e in events_of(r) if e["event"] == "approval_required"]
    assert asks and asks[0]["node"] == "implementer"
    assert out["node_states"]["implementer"]["state"] == "stopped"

    # docstring 의 뒷절 — "resume 이 이어간다" 를 실제로 잰다(예전엔 멈추는 데서 끝났다).
    # 재개가 게이트를 몰래 건너뛰면 안 된다: 같은 stop 정책이면 다시 선다.
    again, r2 = run(_straight(), tmp_path, human_policy="stop", resume_from=out)
    assert again["status"] == "stopped"
    assert [e["node"] for e in again["node_executions"]] == [], "재개가 planner 를 다시 불렀거나 게이트를 건넜다"
    assert any(e["event"] == "approval_required" for e in events_of(r2))
    # `nabla resume <id> --auto-approve` — planner 는 복원, implementer 만 돈다
    done, _ = run(_straight(), tmp_path, human_policy="auto_approve", resume_from=out)
    assert done["status"] == "completed"
    assert [e["node"] for e in done["node_executions"]] == ["implementer"]


def test_stop_while_waiting_at_a_gate_ends_as_stopped(tmp_path):
    async def go():
        r = make_runner(_straight(), tmp_path, human_policy="wait")
        task = asyncio.create_task(r.run())
        await _wait_state(r, "implementer", "waiting")
        r.request_stop()
        return await task

    out = asyncio.run(go())
    assert out["status"] == "stopped"
    assert not any(e["node"] == "implementer" for e in out["node_executions"])


# ── 게이트가 서지 않는 자리 ─────────────────────────────────────────

def test_an_inactive_edge_does_not_raise_a_gate(tmp_path):
    """지나가지 않는 길에는 문을 세우지 않는다 — 상류가 스킵된 엣지."""
    r = make_runner(_straight(), tmp_path, human_policy="wait")
    assert [e["from"] for e in r._gate_edges("implementer")] == ["planner"]
    r._skipped.add("planner")
    assert r._gate_edges("implementer") == []


def test_an_edge_without_approval_raises_no_gate(tmp_path):
    r = make_runner(team([node("a"), node("b")], [edge("a", "b")], "b"), tmp_path,
                    human_policy="wait")
    assert r._gate_edges("b") == []


def test_a_stop_that_lands_before_the_gate_arms_does_not_hang(tmp_path):
    """`request_stop` 은 그 시점의 `_human_events` 만 깨운다 — 늦게 온 게이트는 스스로 빠져야 한다.

    안 그러면 아무도 세우지 않을 이벤트를 기다려 run 이 `run()` 의 finally 에 못 닿고,
    run.json 이 안 써지고 live.json 하트비트가 영원히 남는다.
    """
    async def go():
        r = make_runner(_straight(), tmp_path, human_policy="wait")
        r.request_stop()                     # 게이트가 무장하기 전에 정지가 도착한다
        return await asyncio.wait_for(r.run(), timeout=10)

    out = asyncio.run(go())
    assert out["status"] == "stopped"


def test_every_incoming_gate_is_asked_not_just_the_first(tmp_path):
    """합류 노드에 승인 엣지가 둘이면 문이 둘이다 — 하나만 묻고 지나가면 게이트 우회다."""
    struct = team(
        [node("left"), node("right"), node("join")],
        [edge("left", "join", approval=True), edge("right", "join", approval=True)],
        "join",
    )

    async def go():
        r = make_runner(struct, tmp_path, human_policy="wait")
        task = asyncio.create_task(r.run())
        await _wait_asks(r, "join", 1)
        assert r.resolve_human("join", True, "left is fine")
        await _wait_asks(r, "join", 2)
        assert r.resolve_human("join", True, "right is fine too")
        return await task, r

    out, r = asyncio.run(go())
    assert out["status"] == "completed"
    asks = [e for e in events_of(r) if e["event"] == "approval_required"]
    assert sorted(e["edge"] for e in asks) == ["left->join", "right->join"]
    join = _prompt_of(out, "join")
    assert "left is fine" in join and "right is fine too" in join


def test_a_rejection_that_cannot_change_anything_closes_the_gate(tmp_path):
    """되돌려도 같은 산출물이 나오는 정체 상태면 게이트는 다시 묻지 않고 rejected 로 닫는다.

    되돌리기를 성공으로 세면 사람은 영원히 같은 것을 다시 보게 되고, 그 회차가
    `loops_unresolved` 에 쌓여 최종 승인된 run 의 종료 코드까지 뒤집는다.
    """
    checker = node("checker", output_contract="structured_json",
                   output_schema={"verdict": "pass|fail", "feedback": "str"})
    struct = team(
        [node("coder"), checker, node("publisher")],
        [edge("coder", "checker"),
         edge("checker", "coder", condition="output.verdict == 'fail'", max_iterations=3),
         edge("checker", "publisher", approval=True)],
        "publisher",
    )
    # coder 가 회차마다 똑같은 것을 내놓게 고정한다 → 지문이 겹쳐 정체로 잡힌다.
    scripted = {"coder": ["the same draft"] * 8}

    def factory(entry):
        from backend.executor.adapters.mock import MockAdapter
        return MockAdapter(entry, scripted=scripted)

    async def go():
        r = make_runner(struct, tmp_path, human_policy="wait", factory=factory)
        task = asyncio.create_task(r.run())
        await _wait_asks(r, "publisher", 1)
        before = [u for u in r.loops_unresolved if u["edge"] == "checker->coder"]
        assert r.resolve_human("publisher", False, "still empty")
        return await asyncio.wait_for(task, timeout=15), r, len(before)

    out, r, before = asyncio.run(go())
    assert out["status"] == "stopped"
    assert out["node_states"]["publisher"]["reason"] == "rejected"
    # 사람의 거절은 검증자 미해결이 **아니다** — 거절 되돌리기가 항목을 얹으면 `_last_verdict` 가 fail 을 돌려
    # 최종 승인된 run 의 종료 코드·경고 배너까지 뒤집는다. 게이트 앞 검증자 루프의 기록은 그대로여야 한다
    # (mock 검증자는 1회차 fail·2회차 pass 라 그 루프는 해결로 끝난다 — E-22 이전엔 같은 원고의 pass 가
    # "정체" 로 잘못 적혀 여기서 1 이었다).
    mine = [u for u in out["outcome"]["unresolved"] if u["edge"] == "checker->coder"]
    assert len(mine) == before, "거절 되돌리기가 loops_unresolved 에 항목을 얹었다"


def test_the_yolo_flag_follows_the_node_permission(tmp_path):
    """게이트를 세운 팀에서 TUI 가 묻지도 않고 파일을 고치던 모순을 닫았다(마스터 플랜 위험 6)."""
    r = make_runner(_straight(), tmp_path, human_policy="wait", pty_yolo=True)
    assert r.pty_yolo is True
    assert r._node_permission({"permission": "full"}) == "full"
    for perm in ("edits", "plan"):
        assert r.pty_yolo and r._node_permission({"permission": perm}) != "full"


# ── validator ───────────────────────────────────────────────────────

def _messages(struct) -> str:
    res = validate_structure(struct)
    return "\n".join(res.warnings) + "\n" + "\n".join(res.errors)


def test_approval_on_a_spawn_edge_warns(tmp_path):
    leader = node("leader", output_contract="structured_json",
                  output_schema={"subtasks": "list"})
    worker = node("worker", is_template=True)
    struct = team([leader, worker, node("final")],
                  [edge("leader", "worker", spawn={"from_field": "subtasks",
                                                   "max_instances": 2}, approval=True),
                   edge("worker", "leader", max_iterations=1),
                   edge("leader", "final")],
                  "final")
    msg = _messages(struct)
    assert "approval on a spawn edge is ignored" in msg


def test_approval_on_a_loop_edge_warns(tmp_path):
    struct = _with_back_loop()
    struct["graph"]["edges"][1]["approval"] = True
    msg = _messages(struct)
    assert "approval on a loop edge is ignored" in msg


def test_approval_on_a_forward_edge_is_clean(tmp_path):
    res = validate_structure(_straight())
    assert res.errors == []
    assert not [w for w in res.warnings if "approval" in w]
