"""human 노드 — 승인·반려·중지·자동승인·정지 정책 (D108 · M2)."""
from __future__ import annotations

import asyncio

import pytest

from backend.executor.team_runner import TeamRunner

from _m2_helpers import edge, events_of, make_runner, node, run, team


def _gated():
    gate = {"id": "gate", "kind": "human", "prompt": "Approve the plan?"}
    return team([node("planner"), gate, node("implementer")],
                [edge("planner", "gate"), edge("gate", "implementer")], "implementer")


async def _wait_state(r: TeamRunner, nid: str, state: str, timeout: float = 3.0) -> None:
    for _ in range(int(timeout / 0.01)):
        if (r.node_states.get(nid) or {}).get("state") == state:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"{nid} never reached {state}: {r.node_states.get(nid)}")


def test_wait_policy_blocks_until_approved_and_passes_text_downstream(tmp_path):
    async def go():
        r = make_runner(_gated(), tmp_path, human_policy="wait")
        task = asyncio.create_task(r.run())
        await _wait_state(r, "gate", "waiting")
        assert r.waiting_nodes() == ["gate"]
        assert r.resolve_human("gate", True, "go ahead, but keep it small")
        out = await task
        return out, r

    out, r = asyncio.run(go())
    assert out["status"] == "completed"
    assert out["node_states"]["gate"]["state"] == "done"
    gate_exec = next(e for e in out["node_executions"] if e["node"] == "gate")
    assert gate_exec["interface"] == "human" and gate_exec["model"] is None
    # 결정 접두 + 코멘트, 결정은 구조화 필드(V2-E-1) — 거절 코멘트가 승인처럼 읽히지 않게
    assert gate_exec["output_raw"] == "approved: go ahead, but keep it small"
    assert gate_exec["output_parsed"] == {"decision": "approved", "comment": "go ahead, but keep it small"}
    impl = next(e for e in out["node_executions"] if e["node"] == "implementer")
    assert "go ahead, but keep it small" in impl["prompt_composed"]
    assert out["totals"]["calls"] == 2          # human 노드는 예산을 안 쓴다
    ev = [e for e in events_of(r) if e["event"] == "approval_required"]
    assert ev and ev[0]["prompt"] == "Approve the plan?"


def test_a_rejection_no_condition_takes_stops_the_run(tmp_path):
    """사람의 거절은 결정이다(D121) — 노드는 ok 로 끝나고, 나가는 엣지(조건 없음)가 거절을 받아 가지 않으므로 run 은
    게이트 거절과 같이 stopped·rejected 로 멈춘다. 예전엔 노드 failed·run failed 였다(tests/engine/test_human_decision.py)."""
    async def go():
        r = make_runner(_gated(), tmp_path, human_policy="wait")
        task = asyncio.create_task(r.run())
        await _wait_state(r, "gate", "waiting")
        assert r.resolve_human("gate", False, "not like this")
        return await task

    out = asyncio.run(go())
    assert out["status"] == "stopped"
    assert out["node_states"]["gate"]["state"] == "stopped"
    assert out["node_states"]["gate"]["reason"] == "rejected"
    gate_exec = next(e for e in out["node_executions"] if e["node"] == "gate")
    assert gate_exec["status"] == "ok" and gate_exec["output_raw"] == "rejected: not like this"
    assert not any(e["node"] == "implementer" for e in out["node_executions"])


def test_resolve_is_refused_when_not_waiting(tmp_path):
    r = make_runner(_gated(), tmp_path, human_policy="wait")
    assert r.resolve_human("gate", True) is False


def test_stop_while_waiting_ends_as_stopped(tmp_path):
    async def go():
        r = make_runner(_gated(), tmp_path, human_policy="wait")
        task = asyncio.create_task(r.run())
        await _wait_state(r, "gate", "waiting")
        r.request_stop()
        return await task

    out = asyncio.run(go())
    assert out["status"] == "stopped"


def test_auto_approve_policy_never_waits(tmp_path):
    out, r = run(_gated(), tmp_path, human_policy="auto_approve")
    assert out["status"] == "completed"
    assert next(e for e in out["node_executions"] if e["node"] == "gate")["output_raw"] == "approved: auto-approved"


def test_stop_policy_halts_at_the_gate_and_is_resumable(tmp_path):
    out, r = run(_gated(), tmp_path, human_policy="stop")
    assert out["status"] == "stopped"
    # 멈춘 run 에 비종결 상태를 남기지 않는다(검토 루프 1 #4) — 사유가 "사람을 기다리다 멈춤" 임을 남긴다
    assert out["node_states"]["gate"]["state"] == "stopped"
    assert out["node_states"]["gate"]["reason"] == "awaiting_input"
    assert out["outcome"]["stopped_by_user"] is False           # 사용자 중지가 아니다(검토 루프 1 #8)
    assert [e["node"] for e in out["node_executions"]] == ["planner"]
    # 재개(D19): planner 는 스킵, gate 부터 다시 — 이번엔 자동 승인으로 완주
    out2, r2 = run(_gated(), tmp_path, human_policy="auto_approve", resume_from=out)
    assert out2["status"] == "completed"
    assert out2["node_states"]["planner"]["state"] == "skipped"
    assert out2["node_states"]["gate"]["state"] == "done"


def test_validator_rejects_human_node_with_a_model(tmp_path):
    from backend.schema.validator import validate_structure
    from _m2_helpers import REGISTRY

    s = _gated()
    s["graph"]["nodes"][1]["model"] = {"id": "claude-code"}
    res = validate_structure(s, registry_dir=REGISTRY)
    assert not res.valid and any("human node does not run a model" in e for e in res.errors)
    s["graph"]["nodes"][1].pop("model")
    assert validate_structure(s, registry_dir=REGISTRY).valid
