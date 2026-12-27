"""같은 산출물이 다시 나와도 판정자가 이번엔 통과시켰으면 정체(미해결)가 아니다 (E-22).

예전엔 지문 반복을 판정보다 먼저 봐서, 검증자가 pass 로 바꿔 report 까지 돈 run 이 unresolved(stalled,
last_verdict=pass)·verifier_verdict fail 로 적혀 CLI 가 종료 코드 1 과 모순된 경고를 냈다.
"""
from __future__ import annotations

import json

from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, node, run, team

V = {"verdict": "pass|fail", "feedback": "str"}
F = json.dumps({"verdict": "fail", "feedback": "hmm"})
P = json.dumps({"verdict": "pass", "feedback": "on reflection it is right"})


class Same(MockAdapter):
    async def call(self, prompt, node_spec, ws, **kw):
        if node_spec["id"] == "worker":
            return AdapterResult(text="IDENTICAL ANSWER", duration=0.0, ok=True)
        return await super().call(prompt, node_spec, ws, **kw)


def _team():
    s = team([node("worker"), node("verifier", output_contract="structured_json", output_schema=dict(V)),
              node("report")],
             [edge("worker", "verifier"),
              edge("verifier", "worker", condition="output.verdict != 'pass'", max_iterations=3),
              edge("verifier", "report", condition="output.verdict == 'pass'")],
             "report")
    s["graph"]["final_outputs"] = ["report", "verifier"]
    return s


def test_an_identical_answer_that_now_passes_is_resolved(tmp_path):
    out, r = run(_team(), tmp_path, factory=lambda e: Same(e, scripted={"verifier": [F, P]}))
    assert out["status"] == "completed" and out["final_output_node"] == "report"
    assert not out["outcome"]["unresolved"]
    assert out["outcome"]["verifier_verdict"] == "pass"


def test_an_identical_answer_that_still_fails_is_a_stall(tmp_path):
    out, r = run(_team(), tmp_path, factory=lambda e: Same(e, scripted={"verifier": [F]}))
    un = out["outcome"]["unresolved"]
    assert len(un) == 1 and un[0].get("stalled") is True
    assert out["loop_counts"]["verifier->worker"] == 1
