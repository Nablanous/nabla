"""하네스 모드의 해소 — manifest 기본 · 노드 오버라이드 · 권한 기본 · 역할 파일 (D111, S8).

어댑터 쪽 단언(플래그 0개)은 `tests/surface/test_harness_inherit_flags.py` 에 있다. 여기는 그 앞단이다 —
어느 노드가 상속으로 도는지를 **누가 정하는가**(출처 → manifest → 노드), 상속 노드의 권한 기본, 그리고
`role_file` 이 조립·검증·번들에서 어떻게 읽히는가.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from _m2_helpers import make_runner, node, team
from backend import composite, roster, storage
from backend.executor.prompt_composer import compose_prompt, compose_role_context
from backend.schema.validator import validate_structure


@pytest.fixture
def reg(tmp_path, monkeypatch):
    d = tmp_path / "registry"
    (d / "roster").mkdir(parents=True)
    (d / "prompts").mkdir()
    (d / "souls").mkdir()
    (d / "models.json").write_text(json.dumps([
        {"id": "claude-code", "interface": "cli", "command": "claude", "agentic": True,
         "cli_model": "claude-fable-5", "submodels": ["claude-fable-5"]},
    ]), encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: d)
    return d


def _agent(aid: str, *, persist=True, **over):
    doc = {"id": aid, "name": aid.title(), "runtime": "cli", "engine": {"model_id": "claude-code"},
           "capabilities": {}, "auth": {}, "source": "user"}
    doc.update(over)
    if persist:
        roster.save_agent(doc)
    return doc


# ── 기본은 출처가 정한다 ───────────────────────────────────────────────
def test_manifest_default_follows_provenance(reg):
    """이 기계의 CLI 를 스캔해 들인 것은 상속, 폼·번들·dsh 제작은 격리 — 옛 manifest 열 편을 손대지 않는다."""
    scanned = _agent("claude", provenance={"source": "harness-catalog"})
    formed = _agent("hermes-form", provenance={"source": "form"}, persist=False)
    bare = _agent("bare", persist=False)
    assert roster.default_harness_mode(scanned) == "inherit"
    assert roster.default_harness_mode(formed) == "isolated"
    assert roster.default_harness_mode(bare) == "isolated", "출처를 모르면 격리 — 종전 동작"
    # manifest 가 명시하면 출처보다 그것이 먼저다
    assert roster.default_harness_mode({**scanned, "harness_mode": "isolated"}) == "isolated"
    assert roster.node_overlay(scanned)["harness_mode"] == "inherit"


def test_the_manifest_accepts_the_mode_and_rejects_a_guess(reg):
    _agent("ok", harness_mode="inherit")
    assert roster.get_agent("ok")["harness_mode"] == "inherit"
    with pytest.raises(ValueError):
        _agent("bad", harness_mode="hybrid")


def test_node_override_wins(reg):
    """평탄화(`composite.resolve_agents`)가 로스터 기본을 심되 노드가 적은 값이 이긴다."""
    _agent("claude", provenance={"source": "harness-catalog"})
    struct = team([node("a", agent_ref="claude"),
                   node("b", agent_ref="claude", harness_mode="isolated")], [], "a")
    for n in struct["graph"]["nodes"]:
        n.pop("model", None)              # agent_ref 가 모델을 정한다
    out = composite.resolve_agents(struct)
    modes = {n["id"]: n.get("harness_mode") for n in out["graph"]["nodes"]}
    assert modes == {"a": "inherit", "b": "isolated"}
    # raw 모델 노드(agent_ref 없음)는 아무것도 안 심는다 — 어댑터는 그것을 격리로 읽는다
    plain = composite.resolve_agents(team([node("c")], [], "c"))
    assert "harness_mode" not in plain["graph"]["nodes"][0]


# ── 권한 기본 ───────────────────────────────────────────────────────────
def test_inherit_nodes_default_to_edits(tmp_path):
    """상속 + full 은 개인 MCP·훅까지 승인 없이 도는 조합이라 노드가 명시할 때만이다."""
    r = make_runner(team([node("a")], [], "a"), tmp_path)             # run 권한 기본 = full
    assert r._node_permission({"id": "a"}) == "full"                       # 격리 노드: 종전 그대로
    assert r._node_permission({"id": "a", "harness_mode": "inherit"}) == "edits"
    assert r._node_permission({"id": "a", "harness_mode": "inherit", "permission": "full"}) == "full"
    assert r._node_permission({"id": "a", "harness_mode": "inherit", "permission": "plan"}) == "plan"
    # run 이 plan 이면 그보다 넓히지 않는다 — 다노드 팀에서 plan 은 프롬프트 지시로 통일(D28)이라 edits
    rp = make_runner(team([node("a"), node("b")], [], "a"), tmp_path / "p", permission="plan")
    assert rp._node_permission({"id": "a", "harness_mode": "inherit"}) == "edits"


# ── 역할 파일 ───────────────────────────────────────────────────────────
def test_role_file_is_composed_next_to_the_soul(reg):
    (reg / "prompts" / "researcher.md").write_text("# Researcher\nFind three sources.", encoding="utf-8")
    (reg / "souls" / "skeptic.md").write_text("Doubt everything.", encoding="utf-8")
    n = node("a", role_prompt="inline role", role_file="researcher.md", soul="skeptic.md")
    text = compose_prompt(n, "", registry_dir=reg)
    i_role = text.index("inline role")
    i_file = text.index("Find three sources.")
    i_soul = text.index("Doubt everything.")
    assert i_role < i_file < i_soul, "role_prompt → role_file → soul 순"
    assert "역할 파일 (Role file)" in text


def test_a_missing_role_file_is_an_error(reg):
    struct = team([node("a", role_file="ghost.md")], [], "a")
    res = validate_structure(struct, registry_dir=reg)
    assert not res.valid
    assert any("role file 'ghost.md' not found" in e for e in res.errors), res.errors
    (reg / "prompts" / "ghost.md").write_text("boo", encoding="utf-8")
    assert validate_structure(struct, registry_dir=reg).valid


def test_the_isolation_header_is_dropped_for_inherited_nodes(reg):
    """"개인 설정 파일의 맥락을 전부 무시하라" 는 문구는 자기 하네스 그대로 도는 에이전트와 어긋난다."""
    n = node("a", harness_mode="inherit")
    assert "[실험 노드 안내]" not in compose_prompt(n, "", registry_dir=reg, include_isolation_header=False)
    assert "[실험 노드 안내]" in compose_prompt(node("b"), "", registry_dir=reg)
    assert "[실험 노드 안내]" not in compose_role_context(n, registry_dir=reg, include_isolation_header=False)
    assert "[실험 노드 안내]" in compose_role_context(node("b"), registry_dir=reg)


def test_a_node_that_overrides_the_mode_is_not_warned(reg):
    """`harness_mode` 는 노드가 덮어쓰라고 있는 다이얼이다 — manifest 기본과 달라도 validator 가 어긋남으로 경고하지 않는다."""
    _agent("claude", provenance={"source": "harness-catalog"})
    n = node("a", agent_ref="claude", harness_mode="isolated")
    n.pop("model")
    res = validate_structure(team([n], [], "a"), registry_dir=reg)
    assert res.valid, res.errors
    assert not [w for w in res.warnings if "harness_mode" in w], res.warnings


def test_the_run_record_does_not_claim_a_catalog_default_for_an_inherited_node(tmp_path):
    """상속 노드는 카탈로그 기본 모델을 안 보내므로 기록도 bare id 다 — `claude-code:claude-fable-5` 라고 적으면 거짓말이다."""
    from _m2_helpers import run

    _, r = run(team([node("iso"), node("inh", harness_mode="inherit"),
                     node("picked", harness_mode="inherit", model={"id": "claude-code", "submodel": "claude-opus-5"})],
                    [], "iso"), tmp_path)
    assert r.model_resolution["iso"].startswith("claude-code:"), r.model_resolution
    assert r.model_resolution["inh"] == "claude-code", r.model_resolution
    assert r.model_resolution["picked"] == "claude-code:claude-opus-5", r.model_resolution
