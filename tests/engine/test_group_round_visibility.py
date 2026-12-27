"""병렬 그룹의 2라운드부터 멤버는 자기 직전 라운드와 다른 멤버의 직전 라운드를 같이 본다 (E-19).

옛 debate 프리셋의 토론자는 stateless 라 2라운드에서 자기 1라운드 주장을 못 보고 "반박·보완" 을 했다(Du et al. 2023 은
자기 답 + 타인 답을 준다). `cross_visibility.reasoning: false` 는 스키마와 프리셋에 있었지만 러너가 안 읽었다. 토론 팀은
`tests/_teams.py` 의 `debate`(산문 토론자 셋 · 그룹 2라운드 · 교차 가시성 reasoning T · source_identity F)다.
"""
from __future__ import annotations

import json

from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import node, run, team
from _teams import debate


class Positions(MockAdapter):
    prompts: dict[str, list[str]] = {}

    async def call(self, prompt, node_spec, ws, **kw):
        nid = node_spec["id"]
        type(self).prompts.setdefault(nid, []).append(prompt)
        n = len(type(self).prompts[nid])
        if node_spec.get("output_contract") == "structured_json":
            return AdapterResult(text=json.dumps({"claim": f"CLAIM-{nid}-{n}", "reasoning": f"SECRET-{nid}-{n}"}),
                                 duration=0.0, ok=True)
        return AdapterResult(text=f"POSITION-{nid}-round{n}", duration=0.0, ok=True)


def test_a_debater_sees_its_own_previous_round(tmp_path):
    Positions.prompts = {}
    out, _ = run(debate(), tmp_path, factory=lambda e: Positions(e))
    assert out["status"] == "completed"
    p2 = Positions.prompts["debater_a"][1]
    assert "[너의 직전 라운드]\nPOSITION-debater_a-round1" in p2
    assert "POSITION-debater_b-round1" in p2 and "POSITION-debater_c-round1" in p2


def test_cross_visibility_reasoning_false_hides_the_reasoning_key(tmp_path):
    Positions.prompts = {}
    schema = {"claim": "str", "reasoning": "str"}
    s = team([node("x", output_contract="structured_json", output_schema=schema),
              node("y", output_contract="structured_json", output_schema=schema)], [], "x",
             groups=[{"id": "g", "nodes": ["x", "y"], "rounds": 2,
                      "cross_visibility": {"reasoning": False, "source_identity": True}}])
    run(s, tmp_path, factory=lambda e: Positions(e))
    p2 = Positions.prompts["x"][1]
    assert "CLAIM-y-1" in p2 and "SECRET-y-1" not in p2
