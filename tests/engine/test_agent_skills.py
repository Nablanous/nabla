"""에이전트 스킬(D157) — 로스터 `harness.skills` → 평탄화의 노드 `agent_skills` → 조립의 합산 상한."""
from __future__ import annotations

import json
import shutil

import jsonschema
import pytest

from _paths import REPO_ROOT
from _teams import solo

from backend import composite, roster
from backend.executor import prompt_composer
from backend.executor.prompt_composer import REGISTRY_FILE_CAP, SKILL_BUDGET_CHARS
from backend.executor.team_runner import TeamRunner


def _agent(**harness):
    return {"id": "scout", "name": "Scout", "runtime": "cli", "engine": {"model_id": "claude-code"}, "source": "user",
            "harness": harness}


@pytest.fixture
def reg(tmp_path):
    d = tmp_path / "registry"
    (d / "skills").mkdir(parents=True)
    for name, size in (("agent_a.md", 100), ("agent_b.md", 100), ("node_x.md", 100), ("shared.md", 100)):
        (d / "skills" / name).write_text(f"# Skill: {name}\n\n" + "가" * size, encoding="utf-8")
    return d


def test_the_roster_hands_its_skills_to_the_node_as_agent_skills():
    overlay = roster.node_overlay(_agent(skills=["agent_a.md"]))
    assert overlay["agent_skills"] == ["agent_a.md"] and "skills" not in overlay
    assert "agent_skills" not in roster.node_overlay(_agent())
    flat = composite.resolve_agents(
        {"meta": {"id": "t"}, "graph": {"nodes": [{"id": "n", "kind": "agent", "agent_ref": "scout",
                                                   "skills": ["node_x.md"]}], "edges": []}},
        lambda aid: _agent(skills=["agent_a.md"]) if aid == "scout" else None, catalog={})
    node = flat["graph"]["nodes"][0]
    assert node["agent_skills"] == ["agent_a.md"] and node["skills"] == ["node_x.md"]


def test_agent_skills_come_before_the_node_procedure_and_a_shared_skill_is_listed_once(reg):
    node = {"id": "n", "role_prompt": "역할", "skills": ["node_x.md", "shared.md"],
            "agent_skills": ["agent_a.md", "shared.md", "missing.md"]}
    prompt = prompt_composer.compose_prompt(node, "", registry_dir=reg)
    order = [prompt.index(t) for t in ("Agent skill: agent_a.md", "Skill: node_x.md", "Skill: shared.md")]
    assert order == sorted(order)
    assert prompt.count("shared.md)") == 1 and "missing.md" not in prompt
    assert "Agent skill: agent_a.md" in prompt_composer.compose_role_context(node, registry_dir=reg)


def test_node_skills_claim_the_budget_first_and_dropped_agent_skills_are_named(reg):
    big = "나" * REGISTRY_FILE_CAP                     # 노드 스킬 셋이 상한을 다 쓴다
    for name in ("n1.md", "n2.md", "n3.md"):
        (reg / "skills" / name).write_text(big, encoding="utf-8")
    node = {"id": "n", "skills": ["n1.md", "n2.md", "n3.md"], "agent_skills": ["agent_a.md"]}
    prompt = prompt_composer.compose_prompt(node, "", registry_dir=reg)
    assert all(f"Skill: {n})" in prompt for n in ("n1.md", "n2.md", "n3.md"))      # 노드가 받던 것은 그대로
    assert "Agent skill: agent_a.md" not in prompt
    assert "싣지 못한 스킬" in prompt and "agent_a.md" in prompt
    assert f"{SKILL_BUDGET_CHARS:,}자" in prompt


def test_a_skill_that_fits_after_a_dropped_one_still_goes_in(reg):
    (reg / "skills" / "huge.md").write_text("다" * (SKILL_BUDGET_CHARS + 1), encoding="utf-8")
    agents, nodes, dropped = prompt_composer.skill_plan(
        {"skills": ["node_x.md"], "agent_skills": ["huge.md", "agent_b.md"]},
        lambda name: (reg / "skills" / name).read_text(encoding="utf-8")[:REGISTRY_FILE_CAP])
    assert [n for n, _ in nodes] == ["node_x.md"]
    assert [n for n, _ in agents] == ["huge.md", "agent_b.md"]               # 파일은 편당 8,000자로 잘려 들어간다
    (reg / "skills" / "wide.md").write_text("라" * 10, encoding="utf-8")
    agents, _, dropped = prompt_composer.skill_plan(
        {"skills": [], "agent_skills": ["huge.md", "wide.md"]},
        lambda name: (reg / "skills" / name).read_text(encoding="utf-8"))
    assert dropped == ["huge.md"] and [n for n, _ in agents] == ["wide.md"]


def test_a_node_without_agent_skills_gets_the_same_prompt_as_before(reg):
    node = {"id": "n", "role_prompt": "역할", "skills": ["node_x.md"]}
    prompt = prompt_composer.compose_prompt(node, "", registry_dir=reg)
    assert "Agent skill" not in prompt and "싣지 못한 스킬" not in prompt
    assert "## 스킬 (Skill: node_x.md)\n# Skill: node_x.md" in prompt


def test_a_pool_seat_swaps_the_agent_skills_with_the_assignee():
    every = _agent(soul="s.md", effort="high", dynamic_workflow=True, raw=True, mcp=["m"], fallback_models=["f"],
                   skills=["agent_a.md"])
    assert set(roster.node_overlay(every)) <= set(TeamRunner._AGENT_FIELDS)


def test_the_agent_manifest_shape_is_checked():
    assert roster.validate_agent(_agent(skills=["agent_a.md", "agent_b.md"])) == []
    for bad, words in ((["a.md", "b.md", "c.md", "d.md"], "at most 3"), (["a.md", "a.md"], "twice"),
                       (["../a.md"], "skill file names"), (["a"], "skill file names"), ("a.md", "skill file names")):
        assert any(words in e for e in roster.validate_agent(_agent(skills=bad))), bad
    assert any("rubric" in e for e in roster.validate_agent(_agent(rubric="r.md")))      # 배역의 것은 그대로 막는다(D95)
    schema = json.loads(roster.schema_path().read_text(encoding="utf-8"))
    jsonschema.validate(_agent(skills=["agent_a.md"]), schema)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(_agent(skills=["A.md"]), schema)


def test_the_validator_warns_but_does_not_block_on_agent_skills(tmp_path):
    from backend.schema import validator

    registry = tmp_path / "registry"               # 있는 스킬 한 편 — 출하 노드 스킬이 없어서 사본에 둔다
    shutil.copytree(REPO_ROOT / "registry", registry)
    (registry / "skills").mkdir(exist_ok=True)
    (registry / "skills" / "agent_a.md").write_bytes(b"# Skill: a\n")
    struct = solo()                                # 경고 0 의 기준선 — 노드 하나(solver)
    assert validator.validate_structure(struct, registry).warnings == []
    node = next(n for n in struct["graph"]["nodes"] if n["id"] == "solver")
    node["agent_skills"] = ["agent_a.md", "gone.md"]
    res = validator.validate_structure(struct, registry)
    assert res.errors == [] and res.valid
    assert sorted(res.warnings) == [
        "Node 'solver': agent skill 'gone.md' not found — it is left out of the prompt",
        "Node 'solver': agent_skills come from an agent — attach skills on the agent, "
        "or list this node's own skills under skills",
    ]
