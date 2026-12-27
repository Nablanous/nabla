"""게이트에서 거절한 인계가 재검증을 못 넘으면 게이트 타깃은 돌지 않는다 (E-1, D109·D116).

예전 흐름: 거절 → 되돌리기 한 회차(once) → 검증자가 이번엔 fail → 게이트 엣지가 비활성이 되어 `_gate_edges` 가 비고,
호출부가 스케줄 시점의 낡은 분기 판정으로 타깃을 곧장 불러 **빈 입력으로** 실행했다(옛 research_design 팀: concept·cad·delivery,
completed·종료 코드 0). 지금 흐름: 조건 루프를 이어 돌고(pass 면 다시 묻는다), 끝내 못 넘으면 타깃을 `rejected` 로
건너뛰고 미해결(kind: gate)을 남긴다.
"""
from __future__ import annotations

import asyncio
import json

from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, make_runner, node, team

V = {"verdict": "pass|fail", "feedback": "str"}


def _team():
    return team(
        [node("planner", "plan it"),
         node("verifier", output_contract="structured_json", output_schema=dict(V)),
         node("concept", "make concept"), node("cad", "cad")],
        [edge("planner", "verifier"),
         edge("verifier", "planner", condition="output.verdict != 'pass'", max_iterations=3),
         edge("verifier", "concept", condition="output.verdict == 'pass'", approval=True),
         edge("concept", "cad")],
        "cad")


class Scripted(MockAdapter):
    """verifier 의 판정 순서를 정하고, 각 노드가 받은 프롬프트를 모은다."""

    def __init__(self, entry, verdicts, prompts):
        super().__init__(entry)
        self._verdicts, self._prompts = verdicts, prompts

    async def call(self, prompt, node_spec, ws, **kw):
        nid = node_spec["id"]
        self._prompts.setdefault(nid, []).append(prompt)
        if nid == "verifier":
            v = self._verdicts.pop(0) if self._verdicts else "fail"
            return AdapterResult(text=json.dumps({"verdict": v, "feedback": f"verdict {v}"}), duration=0.0, ok=True)
        return await super().call(prompt, node_spec, ws, **kw)


def _run(tmp_path, verdicts, answers, *, struct=None):
    prompts: dict[str, list[str]] = {}
    s = struct or _team()
    s["graph"]["final_outputs"] = [s["graph"]["final_output"], "verifier"]
    r = make_runner(s, tmp_path, factory=lambda e: Scripted(e, verdicts, prompts), human_policy="wait")
    asked: list[str] = []

    def cb(t, d):
        if t == "approval_required":
            ok, text = answers.pop(0) if answers else (True, None)
            asked.append(d["node"])
            r.resolve_human(d["node"], ok, text)

    r.event_cb = cb
    return asyncio.run(r.run()), r, prompts, asked


def test_a_rejected_handoff_that_fails_reverification_does_not_run_the_target(tmp_path):
    out, r, prompts, asked = _run(tmp_path, ["pass", "fail", "fail", "fail"], [(False, "dimensions are wrong")])
    assert asked == ["concept"]
    assert "concept" not in prompts and "cad" not in prompts, "거절한 인계가 승인 없이 흘렀다"
    assert out["node_states"]["concept"] == {**out["node_states"]["concept"], "state": "skipped", "reason": "rejected"}
    kinds = [u.get("kind") for u in out["outcome"]["unresolved"]]
    assert "gate" in kinds, out["outcome"]["unresolved"]
    assert out["loop_counts"]["verifier->planner"] == 3, "거절 뒤 조건 루프를 상한까지 이어 돌아야 한다"
    assert out["status"] == "verification_failed", "재검증을 못 넘은 게이트가 completed 로 끝나면 안 된다(D410)"
    assert "did not pass re-verification after the approver rejected the handoff — 'concept' was not run" in out["final_output"]


def test_a_rejection_that_is_fixed_asks_again_and_runs_the_target_with_the_verified_input(tmp_path):
    out, r, prompts, asked = _run(tmp_path, ["pass", "fail", "pass"], [(False, "units"), (True, "looks right now")])
    assert asked == ["concept", "concept"], "고친 인계는 사람에게 다시 물어야 한다"
    assert out["status"] == "completed" and not out["outcome"]["unresolved"]
    p = prompts["concept"][0]
    assert "(상류 입력 없음" not in p and "verdict pass" in p
    assert "looks right now" in p


# ── 테스트 품질(2차 감사) — 합류 타깃: `_branch_skippable` 이 대신 막아 주지 못하는 모양 ───────────────
def _join_team():
    """게이트 타깃 concept 가 게이트 말고도 **활성 입력**(spec→concept)을 받는다 — 입력이 하나뿐인 타깃은 게이트 엣지가 닫히면
    `_branch_skippable` 이 대신 건너뛰어, `_gate_closed` 를 지워도 위 테스트는 초록이었다(돌연변이 E1.gate_closed_add_off)."""
    return team(
        [node("spec"), node("planner", "plan it"),
         node("verifier", output_contract="structured_json", output_schema=dict(V)),
         node("concept", "make concept"), node("cad", "cad")],
        [edge("planner", "verifier"),
         edge("verifier", "planner", condition="output.verdict != 'pass'", max_iterations=3),
         edge("verifier", "concept", condition="output.verdict == 'pass'", approval=True),
         edge("spec", "concept"), edge("concept", "cad")],
        "cad")


def test_a_join_target_with_another_active_input_is_not_run_after_failed_reverification(tmp_path):
    out, r, prompts, asked = _run(tmp_path, ["pass", "fail", "fail", "fail"], [(False, "wrong")], struct=_join_team())
    assert asked == ["concept"]
    assert "concept" not in prompts, "거절 뒤 재검증 fail 인데 합류 타깃이 다른 입력만으로 돌았다"
    assert any(u.get("kind") == "gate" for u in out["outcome"]["unresolved"])


def test_a_group_member_behind_a_closed_gate_is_left_out_of_the_round(tmp_path):
    """병렬 그룹 멤버가 게이트 타깃이고 다른 활성 입력도 받을 때 — 게이트가 닫히면 그 멤버만 라운드에서 빠진다(그룹의 멤버
    재검사, 돌연변이 E1.group_recheck_off 가 초록이던 갈래)."""
    s = team(
        [node("spec"), node("planner", "plan it"),
         node("verifier", output_contract="structured_json", output_schema=dict(V)),
         node("concept", "make concept"), node("notes", "write notes"), node("final", "sum up")],
        [edge("planner", "verifier"),
         edge("verifier", "planner", condition="output.verdict != 'pass'", max_iterations=3),
         edge("verifier", "concept", condition="output.verdict == 'pass'", approval=True),
         edge("spec", "concept"), edge("spec", "notes"),
         edge("concept", "final"), edge("notes", "final")],
        "final", groups=[{"id": "g", "nodes": ["concept", "notes"], "rounds": 1}])
    out, r, prompts, asked = _run(tmp_path, ["pass", "fail", "fail", "fail"], [(False, "wrong")], struct=s)
    assert "concept" not in prompts, "닫힌 게이트 뒤의 그룹 멤버가 라운드에 들어갔다"
    assert "notes" in prompts, "같은 그룹의 다른 멤버는 돌아야 한다"
    assert out["node_states"]["concept"]["reason"] == "rejected"
