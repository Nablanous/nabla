"""조사 → 검증 → 산출 팀의 실동작: 독립 검증 실패, 사람 게이트, 미연결 도구 인계, 블록으로 넣었을 때의 최종 출력.

팀은 `tests/_teams.py` 의 인라인 팀(`research_design` · `research_verify`)이다.
"""
from __future__ import annotations

import asyncio
import json

import pytest

from backend.composite import flatten_structure, resolve_agents
from backend.executor.adapters.mock import MockAdapter
from _m2_helpers import events_of, make_runner
from _teams import research_design, research_verify

TEAMS = {"research_design": research_design, "research_verify": research_verify}


def _runner(tmp_path, *, verdict="pass", human_policy="wait", team="research_design"):
    # resolve_agents를 거쳐 실제 평탄화 진입 계약을 유지한다.
    structure = resolve_agents(TEAMS[team]())
    response = {"verdict": verdict, "feedback": "Checked source and dimensional consistency.",
                "verified_design": "Dimensions in mm; image and Fusion tools are not connected.",
                "verified_report": "Source evidence reviewed."}
    blocked = json.dumps({"status": "blocked", "artifacts": [], "missing_tools": ["Fusion MCP"],
                          "handoff": "Create a new sketch after connecting Fusion.",
                          "approved_design": "Dimensions in mm", "design": "Reviewed design",
                          "final_answer": "Image and CAD artifacts were not generated."})
    scripted = {"verifier": [json.dumps(response)], "concept": [blocked], "cad": [blocked], "delivery": [blocked]}
    return make_runner(structure, tmp_path, human_policy=human_policy,
                       factory=lambda entry: MockAdapter(entry, scripted=scripted))


@pytest.mark.parametrize("team,downstream", [("research_design", "concept"), ("research_verify", "report")])
def test_failed_verification_cannot_reach_artifact_or_report_stage(tmp_path, team, downstream):
    runner = _runner(tmp_path, team=team, verdict="fail", human_policy="auto_approve")
    result = asyncio.run(runner.run())
    executed = [e["node"] for e in result["node_executions"]]
    assert downstream not in executed
    assert executed.count("verifier") == 3  # 최초 검증 + 허용된 계획 수정 두 번
    assert result["outcome"]["unresolved"]
    assert result["final_output_node"] == "verifier"
    assert not [e for e in events_of(runner) if e["event"] == "approval_required"]


def test_design_waits_for_review_then_keeps_missing_tools_as_handoffs(tmp_path):
    async def go():
        runner = _runner(tmp_path)
        task = asyncio.create_task(runner.run())
        try:
            async def wait_for_gate():
                while (runner.node_states.get("concept") or {}).get("state") != "waiting":
                    if task.done():
                        raise AssertionError(f"Run ended before review: {await task}")
                    await asyncio.sleep(0)
            await asyncio.wait_for(wait_for_gate(), timeout=3)
            before = events_of(runner)
            assert not any(e["event"] == "node_start" and e.get("node") in {"concept", "cad"} for e in before)
            request = next(e for e in before if e["event"] == "approval_required")
            assert "required image/Fusion tools" in request["prompt"]
            assert runner.resolve_human("concept", True, "Prepare handoffs; tools are not connected.")
            return await asyncio.wait_for(task, timeout=3)
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    result = asyncio.run(go())
    assert result["status"] == "completed"  # 호출은 완주했고, 실물 미완료는 출력에 따로 남는다.
    concept = next(e for e in result["node_executions"] if e["node"] == "concept")
    assert "Prepare handoffs; tools are not connected." in concept["prompt_composed"]
    for name in ("concept", "cad", "delivery"):
        record = next(e for e in result["node_executions"] if e["node"] == name)
        assert record["output_parsed"]["status"] == "blocked"
        assert record["output_parsed"]["artifacts"] == []
    assert "not generated" in result["final_output"]


def _saved_research(ref):
    """저장한 팀 조회 흉내 — org 블록이 가리키는 'research' 는 조사 → 설계 팀이다."""
    return research_design(sid="research") if ref == "research" else None


def test_nested_research_failure_preserves_the_verification_endpoint(tmp_path):
    """최종 출력인 블록의 하위 팀이 대안 출구(final_outputs)를 선언했으면 그 대안도 승격된다 — 검증이 끝내 실패하면 블록 안의
    verifier 가 전체의 최종 답이다(조건 실패의 검증 결과를 잃지 않는다)."""
    wrapper = {"meta": {"id": "research-block", "name": "Research block", "status": "draft"},
               "graph": {"nodes": [{"id": "work", "kind": "org", "org_ref": "research"}],
                         "edges": [], "final_output": "work"}, "policy": {"max_parallel": 2}}
    flat, _ = flatten_structure(wrapper, _saved_research)
    assert flat["graph"]["final_outputs"] == ["work.delivery", "work.verifier"]
    fail = json.dumps({"verdict": "fail", "feedback": "Missing source evidence.", "verified_design": ""})
    runner = make_runner(flat, tmp_path, human_policy="auto_approve",
                         factory=lambda entry: MockAdapter(entry, scripted={"work.verifier": [fail]}))
    result = asyncio.run(runner.run())
    assert result["final_output_node"] == "work.verifier"
    assert "Missing source evidence." in result["final_output"]
    assert not any(e["node"] == "work.concept" for e in result["node_executions"])


def test_intermediate_block_cannot_replace_the_parent_final_output():
    """중간 블록의 대안 출구는 승격하지 않는다 — 실패한 검증자가 뒤 업무를 우회해 전체 답이 되면 안 된다."""
    wrapper = {"meta": {"id": "research-before-tail", "name": "Research before delivery", "status": "draft"},
               "graph": {"nodes": [{"id": "work", "kind": "org", "org_ref": "research"},
                                    {"id": "tail", "model": {"id": "codex"}, "role_prompt": "최종 인계"}],
                         "edges": [{"from": "work", "to": "tail", "transfer": {"mode": "relay"}}],
                         "final_output": "tail"}, "policy": {}}
    flat, _ = flatten_structure(wrapper, _saved_research)
    assert flat["graph"]["final_output"] == "tail"
    assert "final_outputs" not in flat["graph"]
    assert {"from": "work.delivery", "to": "tail", "transfer": {"mode": "relay"}} in flat["graph"]["edges"]
