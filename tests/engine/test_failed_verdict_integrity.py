"""실패한 호출의 판정, 그리고 거절된 사람의 코멘트는 루프·분기를 닫지 못한다 (2차 감사 V2-E-1, D116).

평가자의 재현 세 가지(`v2_failed_verdict.py`)를 옮겼다. 셋 다 기준선 a9f421c 에도 있던 구멍이다.
  1. 검증자 호출이 실패(ok=False)했는데 text 에 남은 `{"verdict": "pass"}` 가 skip 정책에서 루프를 닫았다 —
     completed, 미해결 없음, outcome.verifier_verdict pass.
  2. 라우터 호출이 실패했는데 text 의 판정으로 `ship` 분기가 열렸다.
  3. 사람이 "Not approved - numbers wrong" 로 거절했는데 `text contains 'approved'` 가 참이 되어 publish 가 돌았다.
사람 노드의 출력은 이제 결정 구조(`decision`·`comment`)이고 원문은 `approved: …`·`rejected: …` 다.
"""
from __future__ import annotations

import asyncio
import json

from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.schema.validator import validate_structure

from _m2_helpers import REGISTRY, edge, make_runner, node, run, team

V = {"verdict": "pass|fail", "feedback": "str"}
PASS_TEXT = json.dumps({"verdict": "pass", "feedback": "looks fine"})


class DiesAfterVerdict(MockAdapter):
    """판정 JSON 을 낸 뒤 비정상 종료한 CLI — 어댑터는 ok=False 인데 text 는 남는다(claude·kimi·grok·external 이 그렇다)."""

    def __init__(self, entry, judges):
        super().__init__(entry)
        self._judges = judges

    async def call(self, prompt, node_spec, ws, **kw):
        nid = node_spec["id"]
        if nid in self._judges:
            return AdapterResult(text=PASS_TEXT, duration=0.0, ok=False, error="claude exited with code 1")
        return await super().call(prompt, node_spec, ws, **kw)


def test_a_failed_checker_call_does_not_close_the_loop(tmp_path):
    s = team([node("worker"), node("verifier", output_contract="structured_json", output_schema=dict(V))],
             [edge("worker", "verifier"),
              edge("verifier", "worker", condition="output.verdict != 'pass'", max_iterations=3)],
             "worker", policy={"on_node_failure": "skip", "retry_per_node": 1})
    out, _ = run(s, tmp_path, factory=lambda e: DiesAfterVerdict(e, {"verifier"}))
    un = out["outcome"]["unresolved"]
    assert un and un[0]["checker"] == "verifier", "실패한 호출의 판정이 루프를 닫았다"
    assert "failed" in un[0]["gap"] and "produced no verdict" in un[0]["gap"]
    assert out["outcome"]["verifier_verdict"] != "pass"
    rec = [e for e in out["node_executions"] if e["node"] == "verifier"][-1]
    assert rec["status"] == "failed" and rec["output_parsed"] is None
    assert json.loads(rec["output_raw"])["verdict"] == "pass", "오류 표시용 원문은 기록에 남아야 한다"


def test_a_failed_router_call_opens_no_branch(tmp_path):
    s = team([node("worker"), node("router", output_contract="structured_json", output_schema=dict(V)),
              node("ship"), node("fix")],
             [edge("worker", "router"), edge("router", "ship", condition="output.verdict == 'pass'"),
              edge("router", "fix", condition="output.verdict == 'fail'")],
             "ship", policy={"on_node_failure": "skip", "retry_per_node": 0})
    s["graph"]["final_outputs"] = ["ship", "fix"]
    out, _ = run(s, tmp_path, factory=lambda e: DiesAfterVerdict(e, {"router"}))
    ran = {e["node"] for e in out["node_executions"]}
    assert "ship" not in ran and "fix" not in ran
    assert any(u.get("kind") == "branch" and u["checker"] == "router" for u in out["outcome"]["unresolved"])
    assert out["status"] != "completed"


def _human_team(cond_publish: str, cond_revise: str) -> dict:
    s = team([node("draft"), {"id": "approver", "kind": "human", "prompt": "Approve?"}, node("publish"), node("revise")],
             [edge("draft", "approver"), edge("approver", "publish", condition=cond_publish),
              edge("approver", "revise", condition=cond_revise)],
             "publish", policy={"on_node_failure": "skip"})
    s["graph"]["final_outputs"] = ["publish", "revise"]
    return s


def _run_human(s, tmp_path, approved: bool, comment: str):
    r = make_runner(s, tmp_path, human_policy="wait")
    r.event_cb = lambda t, d: r.resolve_human(d["node"], approved, comment) if t == "approval_required" else None
    return asyncio.run(r.run()), r


def test_a_rejection_comment_that_mentions_approval_does_not_publish(tmp_path):
    s = _human_team("text contains 'approved'", "text not contains 'approved'")
    out, _ = _run_human(s, tmp_path, False, "Not approved - numbers wrong")
    ran = [e["node"] for e in out["node_executions"]]
    assert "publish" not in ran, "거절 코멘트 속 낱말이 승인 분기를 열었다"
    assert "revise" in ran
    rec = next(e for e in out["node_executions"] if e["node"] == "approver")
    assert rec["output_raw"] == "rejected: Not approved - numbers wrong"
    assert rec["output_parsed"] == {"decision": "rejected", "comment": "Not approved - numbers wrong"}
    revise = next(e for e in out["node_executions"] if e["node"] == "revise")
    assert "rejected: Not approved - numbers wrong" in revise["prompt_composed"], "하류가 거절이라는 사실을 못 받았다"
    # 거절 코멘트는 고칠 거리다 — "실패한 노드의 빠진 입력" 표식(E-18)을 달지 않는다
    assert "이 노드는 실패했다" not in revise["prompt_composed"]


def test_an_approval_routes_by_the_decision_field(tmp_path):
    s = _human_team("output.decision == 'approved'", "output.decision != 'approved'")
    v = validate_structure(s, registry_dir=REGISTRY)
    assert v.valid and not v.warnings, (v.errors, v.warnings)
    out, _ = _run_human(s, tmp_path / "a", True, "ship it — although it's not approved by legal yet")
    ran = [e["node"] for e in out["node_executions"]]
    assert "publish" in ran and "revise" not in ran
    assert out["status"] == "completed" and not out["outcome"]["unresolved"]
    out2, _ = _run_human(s, tmp_path / "b", False, "approved? no")
    ran2 = [e["node"] for e in out2["node_executions"]]
    assert "revise" in ran2 and "publish" not in ran2


def test_a_resumed_approval_keeps_its_decision(tmp_path):
    s = _human_team("output.decision == 'approved'", "output.decision != 'approved'")
    s["graph"]["nodes"].append(node("tail"))
    s["graph"]["edges"].append(edge("publish", "tail"))
    s["graph"]["final_outputs"] = ["tail", "revise"]
    s["graph"]["final_output"] = "tail"
    s["policy"]["on_node_failure"] = "abort"
    first, _ = run(s, tmp_path / "a", factory=lambda e: MockAdapter(e, fail_nodes={"tail"}), human_policy="auto_approve")
    assert first["status"] == "failed"
    again, r = run(s, tmp_path / "b", human_policy="stop", resume_from=first)
    assert "approver" in r._resume_skip
    assert r.outputs["approver"].value == {"decision": "approved", "comment": "auto-approved"}
    assert [e["node"] for e in again["node_executions"]] == ["tail"]
    assert again["status"] == "completed"
