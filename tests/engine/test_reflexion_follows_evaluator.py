"""Reflexion 의 반복 종료는 evaluator **자신의** 판정이 정한다 (E-32 → 2차 감사 V2-E-9).

E-32 는 reflector 의 `retry|stop` 을 없애고 evaluator 의 판정을 `pass|fail` 로 옮겨 적게 했다. 그래도 루프 조건은 reflector 가
옮긴 값을 봤다 — evaluator 가 늘 fail 이어도 reflector(LLM)가 pass 로 옮기면 completed·미해결 없음·종료 코드 0 이었다
(`v2_reflexion.py`). 조건 문법은 엣지 출발지의 출력만 보므로 구조를 바꿨다: reflector → actor → evaluator, 되돌림 엣지는
evaluator → reflector(`output.verdict != 'pass'`). reflector 는 교훈만 쓰고 판정 필드가 없다. 그 모양으로 짠 팀(`tests/_teams.py` 의
`reflexion`, 상한 4)에서 루프가 evaluator 로만 닫히는지 잰다.
"""
from __future__ import annotations

import json

from backend.composite import resolve_agents
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import run
from _teams import reflexion

FAIL = json.dumps({"verdict": "fail", "failed_items": ["x"], "feedback": "wrong"})
PASS = json.dumps({"verdict": "pass", "failed_items": [], "feedback": "ok"})


def _reflexion() -> dict:
    return resolve_agents(reflexion())


def test_a_failing_evaluator_ends_unresolved_at_the_cap(tmp_path):
    out, _ = run(_reflexion(), tmp_path, factory=lambda e: MockAdapter(e, scripted={"evaluator": [FAIL]}))
    assert out["loop_counts"]["evaluator->reflector"] == 4
    un = out["outcome"]["unresolved"]
    assert un and un[0]["checker"] == "evaluator"
    assert out["outcome"]["verifier_verdict"] == "fail"


def test_a_reflector_cannot_end_the_loop_whatever_it_writes(tmp_path):
    """평가자 재현 — evaluator 는 늘 fail 인데 reflector 가 판정처럼 보이는 필드를 내도 루프는 evaluator 로만 닫힌다."""
    sneaky = json.dumps({"lessons": [], "verdict": "pass"})
    out, _ = run(_reflexion(), tmp_path, factory=lambda e: MockAdapter(
        e, scripted={"evaluator": [FAIL], "reflector": [sneaky]}))
    assert out["loop_counts"]["evaluator->reflector"] == 4
    assert out["outcome"]["unresolved"] and out["outcome"]["verifier_verdict"] == "fail"


def test_a_passing_evaluator_ends_the_loop(tmp_path):
    out, _ = run(_reflexion(), tmp_path, factory=lambda e: MockAdapter(e, scripted={"evaluator": [FAIL, PASS]}))
    assert out["status"] == "completed"
    assert out["loop_counts"]["evaluator->reflector"] == 1
    assert not out["outcome"]["unresolved"] and out["outcome"]["verifier_verdict"] == "pass"
    order = [e["node"] for e in out["node_executions"]]
    assert order == ["reflector", "actor", "evaluator", "reflector", "actor", "evaluator"]
    second_reflection = [e for e in out["node_executions"] if e["node"] == "reflector"][1]
    assert "wrong" in second_reflection["prompt_composed"], "reflector 가 evaluator 의 평가를 받지 못했다"
