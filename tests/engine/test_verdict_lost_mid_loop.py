"""루프 도중 판정자가 JSON 판정을 잃으면 미해결로 남는다 — 무심사 통과가 아니다 (E-11, D116).

on_node_failure 가 skip 이면 2회차 판정의 parse_error 가 run 을 멈추지 않고, while 절이 거짓이 되어 루프가 조용히
끝났다 — status completed, unresolved 없음, CLI 종료 코드 0(그러면서 verifier_verdict 는 "fail" 이라는 모순).
텍스트 술어 쪽은 S6 이 이미 막았고 JSON 참조 쪽이 carry 로 열려 있었다. 종료 코드 0→1 변화는 사용자 승인 사항이다.

D410 부터 그 미해결은 status 도 `verification_failed` 로 적는다(종료 코드 3) — `completed` 는 검증 미해결이 없다는 뜻이 되었다.
"""
from __future__ import annotations

import json

from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, node, run, team

V = {"verdict": "pass|fail", "feedback": "str"}
F = json.dumps({"verdict": "fail", "feedback": "wrong"})


def test_a_json_verdict_lost_mid_loop_is_unresolved(tmp_path):
    s = team([node("worker"), node("verifier", output_contract="structured_json", output_schema=dict(V))],
             [edge("worker", "verifier"),
              edge("verifier", "worker", condition="output.verdict != 'pass'")],   # 조건만(D15)
             "worker", policy={"on_node_failure": "skip"})
    out, _ = run(s, tmp_path, factory=lambda e: MockAdapter(
        e, scripted={"verifier": [F, "I think it's fine", "still prose"]}))
    assert [x["status"] for x in out["node_executions"] if x["node"] == "verifier"] == ["ok", "parse_error"]
    un = out["outcome"]["unresolved"]
    assert len(un) == 1 and un[0]["checker"] == "verifier" and un[0]["iterations"] == 1
    assert "no JSON object found" in un[0]["gap"]
    assert out["status"] == "verification_failed", "판정을 못 읽은 채 끝난 run 은 completed 가 아니다(D410)"
    assert out["final_output"].startswith("⚠ UNVERIFIED"), "최종 결과가 통과한 글처럼 읽히면 안 된다(D412)"
    assert "could not give a readable verdict" in out["final_output"]
