"""플랫폼 스킬 `engineering-pipeline-example` 의 팀 문서가 말한 대로 검증되고 도는가.

스킬 본문의 JSON 이 곧 설계 하네스가 베끼는 문서다. 자리표시자를 에이전트로 바꾸면 검증기 ERROR 0·WARNING 0,
설계 하네스의 저장 검사(승인 범위·예산)를 통과하고, mock 실행에서 사람 결정 → 계획 ⇄ 검증 → 승인 게이트 → CAD → 보고
순서로 돌며, 검증이 끝내 실패하면 CAD·보고가 돌지 않는다. 모델 호출 0.
"""
from __future__ import annotations

import asyncio
import copy
import json
import re

import pytest

from backend.executor.adapters.mock import MockAdapter
from backend.schema.validator import validate_structure
from _m2_helpers import events_of, make_runner
from backend.optional_modules import lazy
from _optional import needs

# Del 은 공개판에 없다(F5) - 이름만 쥐고 처음 쓸 때 읽는다. 그 이름을 쓰는 시험은 `needs` 로 Del 없는 설치에서 빠진다(D663)
platform_agents = lazy("backend.platform_agents")
platform_skills = lazy("backend.platform_skills")

AGENTS = {"<research-agent>": "codex", "<calc-agent>": "claude", "<planner-agent>": "claude",
          "<verifier-agent>": "codex", "<cad-agent>": "claude", "<report-agent>": "codex"}
MODEL_OF = {"codex": "codex", "claude": "claude-code"}


def _example() -> dict:
    skill = platform_skills.load("del", "engineering-pipeline-example")
    assert skill is not None
    block = re.search(r"```json\n(.*?)\n```", skill["content"], re.S)
    assert block, "the example skill must carry one json code block"
    return json.loads(block.group(1))


def _assigned(doc: dict) -> dict:
    doc = copy.deepcopy(doc)
    for node in doc["graph"]["nodes"]:
        if "agent_ref" in node:
            node["agent_ref"] = AGENTS[node["agent_ref"]]
    return doc


def _inline_models(doc: dict) -> dict:
    """러너를 직접 만드는 테스트용 — agent_ref 를 같은 모델의 인라인 참조로(로스터를 안 읽는다)."""
    doc = _assigned(doc)
    for node in doc["graph"]["nodes"]:
        if "agent_ref" in node:
            node["model"] = {"id": MODEL_OF[node.pop("agent_ref")]}
    return doc


@pytest.fixture
def registry(tmp_path, monkeypatch):
    from backend import storage
    reg = tmp_path / "registry"
    (reg / "roster").mkdir(parents=True)
    models = [
        {"id": "codex", "provider": "openai", "interface": "cli", "command": "codex", "available": True,
         "cli_model": "gpt-5.6-terra", "submodels": ["gpt-5.6-terra"], "efforts": ["low", "high"]},
        {"id": "claude-code", "provider": "anthropic", "interface": "cli", "command": "claude", "available": True,
         "cli_model": "claude-sonnet-5", "submodels": ["claude-sonnet-5"], "efforts": ["low", "high"]},
    ]
    (reg / "models.json").write_text(json.dumps(models), encoding="utf-8")
    for aid, mid in MODEL_OF.items():
        (reg / "roster" / f"{aid}.json").write_text(json.dumps(
            {"id": aid, "name": aid.title(), "runtime": "cli", "engine": {"model_id": mid}, "surface": "headless"}),
            encoding="utf-8")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    return reg


def _plan(max_calls: int = 24, cad_tools: list | None = None) -> dict:
    steps = [{"id": f"s-{aid}", "purpose": "p", "agent_id": aid, "model_id": mid, "domain": "general",
              "rationale": "r", "tools": (cad_tools or []) if aid == "claude" else []} for aid, mid in MODEL_OF.items()]
    return {"kind": "team", "steps": steps, "budget": {"max_calls": max_calls, "max_parallel": 1}}


@needs("backend.platform_skills")
def test_example_has_placeholders_only_where_agents_go():
    doc = _example()
    refs = {n.get("agent_ref") for n in doc["graph"]["nodes"] if n.get("kind", "agent") == "agent"}
    assert refs == set(AGENTS)
    human = [n for n in doc["graph"]["nodes"] if n.get("kind") == "human"]
    assert [n["id"] for n in human] == ["choose"] and "model" not in human[0] and "agent_ref" not in human[0]


@needs("backend.platform_skills")
def test_example_is_valid_with_no_warnings(registry):
    result = validate_structure(_assigned(_example()), registry_dir=registry, structure_lookup=lambda _id: None)
    assert result.valid, result.errors
    # 검증 실패로 보고가 돌지 않을 때 verifier가 실패 사유를 전하는 대안이다(D33).
    assert result.warnings == []


@needs("backend.platform_agents", "backend.platform_skills")
def test_example_passes_the_design_harness_save_checks(registry, monkeypatch):
    """설계 하네스의 저장 경로와 같은 검사 — 제안 검증 + 승인 범위(에이전트·모델·도구·예산). 사람 노드는 범위 밖이다."""
    from backend import platform_api
    from backend.mcp import registry as mcp_registry
    monkeypatch.setattr(mcp_registry, "list_servers", lambda **_: [{"id": "fusion", "enabled": True}])
    doc = _assigned(_example())
    checked = platform_agents.validate_proposal("del", {"kind": "team", "document": doc})
    assert checked["valid"], checked["errors"]
    assert platform_api.check_plan_scope({"plan": _plan()}, checked)["valid"]
    # 예산이 스킬이 계산한 값보다 작으면 저장이 거절된다
    tight = platform_agents.validate_proposal("del", {"kind": "team", "document": doc})
    assert not platform_api.check_plan_scope({"plan": _plan(max_calls=20)}, tight)["valid"]
    # Fusion 변형: MCP 를 잇는 실행체(claude)의 cad 노드에 fusion — 계획 step tools 에 있으면 통과, 없으면 범위 밖
    fusion = copy.deepcopy(doc)
    next(n for n in fusion["graph"]["nodes"] if n["id"] == "cad")["mcp"] = ["fusion"]
    ok = platform_agents.validate_proposal("del", {"kind": "team", "document": fusion})
    assert ok["valid"], ok["errors"]
    assert platform_api.check_plan_scope({"plan": _plan(cad_tools=["fusion"])}, copy.deepcopy(ok))["valid"]
    assert not platform_api.check_plan_scope({"plan": _plan()}, ok)["valid"]
    # MCP 를 안 잇는 실행체(codex)에 fusion 을 주면 제안 자체가 거절된다
    wrong = copy.deepcopy(fusion)
    next(n for n in wrong["graph"]["nodes"] if n["id"] == "cad")["agent_ref"] = "codex"
    bad = platform_agents.validate_proposal("del", {"kind": "team", "document": wrong})
    assert not bad["valid"] and "does not support registered MCP" in " ".join(bad["errors"])


def _executed(result: dict) -> list[str]:
    return [e["node"] for e in result["node_executions"]]


def _prompt(result: dict, node: str, which: int = -1) -> str:
    return [e for e in result["node_executions"] if e["node"] == node][which]["prompt_composed"]


@needs("backend.platform_skills")
def test_mock_run_follows_decision_verification_gate_cad_report(tmp_path):
    runner = make_runner(_inline_models(_example()), tmp_path, human_policy="auto_approve")
    result = asyncio.run(runner.run())
    assert result["status"] == "completed", result.get("outcome")
    assert _executed(result) == ["research", "calc_check", "requirements", "choose", "planner", "verifier",
                                 "planner", "verifier", "cad", "report"]   # mock 검증자는 첫 회차 fail → 한 번 되돌린다
    assert result["final_output_node"] == "report"
    assert not result["outcome"]["unresolved"]
    verifier = _prompt(result, "verifier")
    assert "[수용 기준]" in verifier and "Every approved requirement maps to a parameter" in verifier
    assert "approved: auto-approved" in verifier                        # 사람 결정 노드의 출력이 검증자에게 닿는다
    planner = _prompt(result, "planner")                                 # handoff 엣지로는 결정이 JSON 으로 실린다
    assert '"decision": "approved"' in planner and '"comment": "auto-approved"' in planner
    assert "[인계 지시] from Requirement decision (node choose)" in planner


@needs("backend.platform_skills")
def test_failed_verification_never_reaches_cad_or_report(tmp_path):
    fail = json.dumps({"verdict": "fail", "failed_items": ["AC-1 체공 — 이유: 에너지 가정 없음"], "evidence": ["x"],
                       "feedback": "state the usable-energy fraction", "verified_design": ""})
    runner = make_runner(_inline_models(_example()), tmp_path, human_policy="auto_approve",
                         factory=lambda entry: MockAdapter(entry, scripted={"verifier": [fail] * 3}))
    result = asyncio.run(runner.run())
    executed = _executed(result)
    assert "cad" not in executed and "report" not in executed
    assert executed.count("verifier") == 3                               # 첫 검증 + 상한 2 회차
    assert result["final_output_node"] == "verifier" and result["outcome"]["unresolved"]
    assert not [e for e in events_of(runner) if e["event"] == "approval_required" and e.get("node") == "cad"]


@needs("backend.platform_skills")
def test_human_decision_and_gate_wait_for_a_person(tmp_path):
    async def go():
        runner = make_runner(_inline_models(_example()), tmp_path)
        task = asyncio.create_task(runner.run())

        async def waiting(node):
            while (runner.node_states.get(node) or {}).get("state") != "waiting":
                if task.done():
                    raise AssertionError(f"run ended before {node} asked: {await task}")
                await asyncio.sleep(0)
        try:
            await asyncio.wait_for(waiting("choose"), timeout=5)
            assert not any(e["event"] == "node_start" and e.get("node") == "planner" for e in events_of(runner))
            assert runner.resolve_human("choose", True, "Option B, hover 25 min")
            await asyncio.wait_for(waiting("cad"), timeout=5)
            assert not any(e["event"] == "node_start" and e.get("node") == "cad" for e in events_of(runner))
            assert runner.resolve_human("cad", True, "Model only the frame first")
            return await asyncio.wait_for(task, timeout=5)
        finally:
            if not task.done():
                task.cancel()
    result = asyncio.run(go())
    assert result["status"] == "completed"
    assert '"comment": "Option B, hover 25 min"' in _prompt(result, "planner", 0)
    assert "approved: Option B, hover 25 min" in _prompt(result, "verifier", 0)
    cad = _prompt(result, "cad")
    assert "[승인자 코멘트]" in cad and "Model only the frame first" in cad
