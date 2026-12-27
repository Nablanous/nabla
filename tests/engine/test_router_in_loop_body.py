"""루프 본문 안의 라우터는 회차마다 분기를 다시 판정한다 (2차 감사 V2-E-10, D116).

`_emit_branch` 는 처음 한 번만 불렸다. 재실행한 라우터가 판정을 잃으면(산문 답·스크랩) A·B 둘 다 조용히 건너뛰어지고
미해결은 없었으며 `branches` 에는 첫 회차의 낡은 값(`router->A: True`)이 남았다 — completed·종료 코드 0. 평가자의
`v2_router_in_body.py` 를 옮겼다. validator 는 본문 안 라우터에서 본문 밖으로 가는 조건 엣지를 경고한다.
"""
from __future__ import annotations

import json

from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.schema.validator import validate_structure

from _m2_helpers import REGISTRY, edge, node, run, team

R = {"route": "a|b"}
V = {"verdict": "pass|fail", "feedback": "str"}


class Script(MockAdapter):
    def __init__(self, entry, router_answers):
        super().__init__(entry)
        self._router = list(router_answers)

    async def call(self, prompt, node_spec, ws, **kw):
        nid = node_spec["id"]
        n = self._counts[nid] = self._counts.get(nid, 0) + 1
        if nid == "router":
            return AdapterResult(text=self._router[min(n, len(self._router)) - 1], duration=0.0, ok=True)
        if nid == "checker":
            return AdapterResult(text=json.dumps({"verdict": "fail" if n == 1 else "pass", "feedback": "x"}),
                                 duration=0.0, ok=True)
        return AdapterResult(text=f"{nid} out {n}", duration=0.0, ok=True)


def _team():
    s = team([node("writer"), node("router", output_contract="structured_json", output_schema=dict(R)),
              node("checker", output_contract="structured_json", output_schema=dict(V)), node("A"), node("B")],
             [edge("writer", "router"), edge("router", "checker"),
              edge("checker", "writer", condition="output.verdict != 'pass'", max_iterations=2),
              edge("router", "A", condition="output.route == 'a'"), edge("router", "B", condition="output.route == 'b'")],
             "checker", policy={"on_node_failure": "skip", "retry_per_node": 0})
    s["graph"]["final_outputs"] = ["A", "B", "checker"]
    return s


def test_a_router_that_loses_its_verdict_on_rerun_leaves_the_branch_unresolved(tmp_path):
    # 둘째 실행(루프 회차)은 JSON 재요청까지 산문 — 판정을 잃는다
    out, _ = run(_team(), tmp_path, factory=lambda e: Script(e, [json.dumps({"route": "a"}), "I cannot decide."]))
    assert [e["status"] for e in out["node_executions"] if e["node"] == "router"] == ["ok", "parse_error"]
    ran = {e["node"] for e in out["node_executions"]}
    assert "A" not in ran and "B" not in ran
    un = [u for u in out["outcome"]["unresolved"] if u.get("kind") == "branch"]
    assert len(un) == 1 and un[0]["checker"] == "router", out["outcome"]["unresolved"]
    assert out["branches"]["router->A"] is False, "첫 회차의 낡은 분기 값이 남았다"


def test_a_router_that_regains_its_verdict_clears_the_old_record(tmp_path):
    """앞 회차에 판정을 잃었어도 마지막 회차에 되찾았으면 그 판정이 분기를 정하고 미해결은 지운다."""
    # 첫 실행은 JSON 재요청까지 산문(판정 없음), 루프가 다시 돌린 회차에 route b
    out, _ = run(_team(), tmp_path, factory=lambda e: Script(e, ["no idea", "still no idea", json.dumps({"route": "b"})]))
    ran = [e["node"] for e in out["node_executions"]]
    assert "B" in ran and "A" not in ran
    assert not [u for u in out["outcome"]["unresolved"] if u.get("kind") == "branch"]
    assert out["status"] == "completed"


def test_the_validator_warns_about_a_branch_leaving_the_loop_body_from_a_rerun_router():
    v = validate_structure(_team(), registry_dir=REGISTRY)
    assert v.valid
    leaving = [w for w in v.warnings if "leaving the retry loop" in w]
    assert len(leaving) == 2 and all("'router''s last run" in w for w in leaving), v.warnings
