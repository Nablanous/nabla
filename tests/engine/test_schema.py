"""스키마 · validator 규칙 — 팀 문서 하나가 저장될 수 있는가.

그릇은 `tests/_teams.py` 의 순수 빌더다(지운 출하 프리셋의 그래프를 인라인으로 다시 지은 것). 아래 테스트 대부분이
"빌더 하나를 조금 고치면 오류 · 경고가 이렇게 바뀐다" 를 재므로, 맨 위 가드가 빌더와 그래프 코퍼스(`tests/fixtures/graphs/`)
전부에 오류 0·경고 0을 요구한다 — 실패 안내용 판정자는 뒤쪽 최종 후보로 유지한다.
"""
from __future__ import annotations

import pytest

import _teams
from _teams import debate, hierarchy, pipeline, solo
from backend.schema.validator import validate_file, validate_structure

from _paths import REPO_ROOT


ROOT = REPO_ROOT
REGISTRY = ROOT / "registry"
GRAPHS = sorted((ROOT / "tests" / "fixtures" / "graphs").glob("*.json"))

# 옛 패턴 블록(kind method — 개명 전 이름 component)의 오류 문구 — 앞의 `Node '<id>'` 는 캔버스가 노드를 짚는 데 읽는다
LEGACY = "pattern blocks were removed — replace this node with agent nodes"


# ── 기준선 — 공용 시험 팀은 오류 0·경고 0 ──────────────────────────
@pytest.mark.parametrize("build", _teams.ALL, ids=lambda f: f.__name__)
def test_the_shared_test_teams_are_clean(build):
    res = validate_structure(build(), registry_dir=REGISTRY)
    assert res.valid, f"{build.__name__} 검증 실패: {res.errors}"
    assert res.warnings == [], f"{build.__name__} 경고: {res.warnings}"


def test_the_graph_corpus_is_clean():
    """코퍼스 파일은 API 로 그대로 저장할 수 있는 팀 문서다(캔버스 라우팅 스펙이 POST 한다) — 파일째로 검증한다."""
    assert len(GRAPHS) >= 10, f"그래프 코퍼스가 비었거나 줄었다: {[p.name for p in GRAPHS]}"
    bad = {}
    for path in GRAPHS:
        res = validate_file(path, registry_dir=REGISTRY)
        if res.errors or res.warnings:
            bad[path.name] = {"errors": res.errors, "warnings": res.warnings}
    assert not bad, bad


# ── 옛 패턴 블록 — 노드마다 ERROR 한 줄 ───────────────────────────────
def _with_block(kind: str = "method", nid: str = "deb") -> dict:
    """solo 뒤에 옛 패턴 블록 하나를 이어 붙이고 그것을 최종 노드로 둔 문서 — 블록만 빼면 유효하다."""
    s = solo()
    s["graph"]["nodes"].append({"id": nid, "kind": kind, "method_id": "debate", "params": {}})
    s["graph"]["edges"].append({"from": "solver", "to": nid, "transfer": {"mode": "relay", "payload": "full"}})
    s["graph"]["final_output"] = nid
    return s


@pytest.mark.parametrize("kind", ["method", "component"])
def test_a_legacy_pattern_block_is_one_clear_error(kind):
    """빌더(옛 backend/methods.py)가 없어 패턴 블록은 전개할 수 없다. 스키마가 그 노드에 내던 여러 줄(kind 열거 · 모르는 칸
    method_id · params · 필수 칸 role_prompt · model) 대신 정확히 한 줄이다."""
    res = validate_structure(_with_block(kind), registry_dir=REGISTRY)
    assert res.errors == [f"Node 'deb': {LEGACY}"]
    assert not res.valid


def test_every_legacy_block_gets_its_own_line_and_other_nodes_keep_their_schema_errors():
    s = _with_block()
    s["graph"]["nodes"].insert(0, {"id": "old", "kind": "component", "method_id": "best_of_n"})
    res = validate_structure(s, registry_dir=REGISTRY)
    assert res.errors == [f"Node 'old': {LEGACY}", f"Node 'deb': {LEGACY}"]      # 선언 순서
    # 덮는 것은 패턴 블록 자리의 스키마 오류뿐이다 — 다른 노드의 스키마 오류는 그대로 나온다
    s["graph"]["nodes"][1].pop("role_prompt")                                       # solver
    res = validate_structure(s, registry_dir=REGISTRY)
    assert res.errors[:2] == [f"Node 'old': {LEGACY}", f"Node 'deb': {LEGACY}"]
    assert any(e.startswith("schema[graph/nodes/1") for e in res.errors[2:]), res.errors
    assert not any(e.startswith(("schema[graph/nodes/0", "schema[graph/nodes/2")) for e in res.errors), res.errors


def test_a_legacy_pattern_block_inside_a_nested_team_is_named_through_the_block():
    """저장한 팀이 옛 팀을 org 블록으로 품으면 그 안의 패턴 블록은 블록 경로를 앞에 단 같은 문구다."""
    inner = _with_block()
    inner["meta"]["id"] = "inner"
    wrapper = solo(sid="wrapper")
    wrapper["graph"]["nodes"].append({"id": "blk", "kind": "org", "org_ref": "inner"})
    wrapper["graph"]["edges"].append({"from": "solver", "to": "blk", "transfer": {"mode": "relay", "payload": "full"}})
    wrapper["graph"]["final_output"] = "blk"
    res = validate_structure(wrapper, registry_dir=REGISTRY,
                             structure_lookup=lambda sid: inner if sid == "inner" else None)
    assert res.errors == [f"Organization block 'blk'→'inner': Node 'deb': {LEGACY}"]


def test_a_legacy_nested_exit_reports_removal_before_any_branch_contract_error():
    inner = _with_block()
    inner["meta"]["id"] = "inner"
    wrapper = solo(sid="wrapper")
    wrapper["graph"]["nodes"].extend([
        {"id": "blk", "kind": "org", "org_ref": "inner"},
        {**wrapper["graph"]["nodes"][0], "id": "after"},
    ])
    wrapper["graph"]["edges"].extend([
        {"from": "solver", "to": "blk", "transfer": {"mode": "relay", "payload": "full"}},
        {"from": "blk", "to": "after", "condition": "output.verdict == 'pass'",
         "transfer": {"mode": "relay", "payload": "full"}},
    ])
    wrapper["graph"]["final_output"] = "after"
    res = validate_structure(wrapper, registry_dir=REGISTRY, structure_lookup=lambda _: inner)
    assert res.errors == [f"Organization block 'blk'→'inner': Node 'deb': {LEGACY}"]


def test_memory_window_is_an_agent_field_with_bounds():
    """S13 — `memory_window` 는 에이전트 노드의 것(1~50). 블록(org)에 놓으면 agent-only 오류, 범위 밖은 스키마 오류."""
    s = solo()
    agent = next(n for n in s["graph"]["nodes"] if n.get("kind") not in ("org", "human"))
    agent["memory"] = "session"
    for ok in (1, 3, 50):                                    # 경계 둘을 직접 본다 — 1~50 이 2~49 가 아님을
        agent["memory_window"] = ok
        assert validate_structure(s, registry_dir=REGISTRY).valid, ok
    for bad in (0, 51):
        agent["memory_window"] = bad
        assert not validate_structure(s, registry_dir=REGISTRY).valid, bad
    del agent["memory_window"]
    # 블록(org)에 놓으면 agent-only 오류 — solo 에는 블록이 없어 여기서 하나 만들고, 다른 이유의 invalid 로 통과하지 않게 문구를 직접 잰다
    s["graph"]["nodes"].append({"id": "T", "kind": "org", "org_ref": "team", "memory_window": 3})
    res = validate_structure(s, registry_dir=REGISTRY)
    assert any("agent-only fields not allowed" in e and "memory_window" in e for e in res.errors), res.errors


def test_back_edge_with_condition_needs_no_max_iterations():
    # D15: 조건 루프는 해결될 때까지 무제한 — max_iterations 없어도 유효
    s = pipeline()
    for e in s["graph"]["edges"]:
        if e["from"] == "verifier" and e["to"] == "worker":
            e.pop("max_iterations", None)
            assert e.get("condition")  # 조건은 유지
    res = validate_structure(s, registry_dir=REGISTRY)
    assert res.valid, res.errors


def test_back_edge_without_condition_or_max_rejected():
    # 조건도 상한도 없는 재시도 루프 = 무한 반복 → 거부
    s = pipeline()
    for e in s["graph"]["edges"]:
        if e["from"] == "verifier" and e["to"] == "worker":
            e.pop("max_iterations", None)
            e.pop("condition", None)
    res = validate_structure(s, registry_dir=REGISTRY)
    assert not res.valid
    assert any("infinite loop" in err for err in res.errors)


def test_aggregation_loop_needs_no_condition_or_max():
    # 집계 루프(템플릿 소스 worker→leader)는 기본 1회 — 둘 다 없어도 유효
    s = hierarchy()
    for e in s["graph"]["edges"]:
        if e["from"] == "worker" and e["to"] == "leader":
            e.pop("max_iterations", None)
            e.pop("condition", None)
    res = validate_structure(s, registry_dir=REGISTRY)
    assert res.valid, res.errors


def test_aggregation_loop_condition_warns():
    # 집계 루프의 condition 은 실행기가 무시 → 조용한 오작동 방지 경고
    s = hierarchy()
    for e in s["graph"]["edges"]:
        if e["from"] == "worker" and e["to"] == "leader":
            e["condition"] = "output.verdict == 'fail'"
    res = validate_structure(s, registry_dir=REGISTRY)
    assert res.valid
    assert any("aggregation loop" in w for w in res.warnings)


def _prose_verifier():
    """pipeline 의 verifier 를 산문 노드로 되돌린 구조."""
    s = pipeline()
    for n in s["graph"]["nodes"]:
        if n["id"] == "verifier":
            n["output_contract"] = "prose"
            n.pop("output_schema", None)
            n.pop("display_field", None)
    return s


def test_condition_loop_from_prose_node_warns():
    # 조건 루프인데 from 노드가 prose 이고 조건이 **JSON 필드를 참조**한다 → 평가 불가 경고.
    # S6 이후에도 이 경고는 남는다 — 통째로 없애면 진짜 오류가 조용해진다.
    res = validate_structure(_prose_verifier(), registry_dir=REGISTRY)
    assert res.valid
    assert any("the loop never runs" in w for w in res.warnings)


def test_a_text_predicate_loop_from_a_prose_node_is_fine():
    # S6: 산문 노드 + 텍스트 술어 → 원문에 대고 판정하므로 경고가 없다
    s = _prose_verifier()
    for e in s["graph"]["edges"]:
        if e.get("condition") is not None:
            e["condition"] = "text not contains 'LGTM'"
    res = validate_structure(s, registry_dir=REGISTRY)
    assert res.valid
    assert not any("the loop never runs" in w for w in res.warnings)
    assert res.warnings == []


def test_a_forward_text_branch_from_a_prose_node_is_fine():
    # S6: 정방향 분기도 같은 규칙 — 산문 소스 + 텍스트 술어면 ERROR 가 아니다
    s = solo()
    nodes = s["graph"]["nodes"]
    nodes.append({"id": "extra", "model": nodes[0]["model"], "role_prompt": "덧붙여라"})
    s["graph"]["edges"].append(
        {"from": nodes[0]["id"], "to": "extra", "condition": "text contains 'MORE'",
         "transfer": {"mode": "relay"}})
    s["graph"]["final_outputs"] = [s["graph"]["final_output"], "extra"]
    res = validate_structure(s, registry_dir=REGISTRY)
    assert res.errors == []
    # 같은 자리에 JSON 참조를 걸면 여전히 ERROR (산문 소스라 평가 불가)
    s["graph"]["edges"][-1]["condition"] = "output.route == 'more'"
    bad = validate_structure(s, registry_dir=REGISTRY)
    assert any("forward branch condition" in e for e in bad.errors)
    # 문법 오류 안내는 **두 문법을 다 말한다** — 새 문법을 배우는 사람이 오타를 냈을 때
    # 존재하지 않는다고 안내받는 문법만 보면 안 된다(빈 표지도 여기로 온다)
    s["graph"]["edges"][-1]["condition"] = "text contains ''"
    typo = validate_structure(s, registry_dir=REGISTRY)
    msg = next(e for e in typo.errors if "syntax error" in e)
    assert "output.field == 'value'" in msg and "text [not] contains 'marker'" in msg


def test_fallback_model_policy_no_longer_warns():
    # on_node_failure=fallback_model 은 구현됨(노드 fallback_models + settings model_fallback)
    # — 더 이상 '미구현' 경고를 내지 않는다
    s = solo()
    s["policy"]["on_node_failure"] = "fallback_model"
    res = validate_structure(s, registry_dir=REGISTRY)
    assert res.valid
    assert not any("fallback_model" in w for w in res.warnings)


def test_final_output_not_a_node_rejected():
    s = solo()
    s["graph"]["final_output"] = "ghost"
    res = validate_structure(s, registry_dir=REGISTRY)
    assert not res.valid
    assert any("final_output" in err for err in res.errors)


def test_policy_caps_optional():
    # 상한 없는 policy = 무제한 실행(해결될 때까지) — 유효
    s = solo()
    s["policy"].pop("max_total_calls", None)
    s["policy"].pop("max_parallel", None)
    res = validate_structure(s, registry_dir=REGISTRY)
    assert res.valid, res.errors


def test_missing_registry_reference_rejected():
    s = pipeline()
    for n in s["graph"]["nodes"]:
        if n["id"] == "verifier":
            n["rubric"] = "does_not_exist.md"
    res = validate_structure(s, registry_dir=REGISTRY)
    assert not res.valid
    assert any("rubric" in err for err in res.errors)


def test_bad_condition_syntax_rejected():
    s = pipeline()
    for e in s["graph"]["edges"]:
        if e["from"] == "verifier":
            e["condition"] = "output.verdict is fail; drop table"
    res = validate_structure(s, registry_dir=REGISTRY)
    assert not res.valid
    assert any("condition" in err for err in res.errors)


def test_unknown_model_id_rejected():
    s = solo()
    s["graph"]["nodes"][0]["model"] = {"id": "nonexistent-model"}
    res = validate_structure(s, registry_dir=REGISTRY)
    assert not res.valid


def test_submodel_requires_id():
    s = solo()
    # tier + submodel → 거부
    s["graph"]["nodes"][0]["model"] = {"tier": "frontier", "submodel": "claude-opus-5"}
    res = validate_structure(s, registry_dir=REGISTRY)
    assert not res.valid
    assert any("submodel" in err for err in res.errors)
    # id + submodel → 허용
    s["graph"]["nodes"][0]["model"] = {"id": "claude-code", "submodel": "claude-opus-5"}
    res = validate_structure(s, registry_dir=REGISTRY)
    assert res.valid, res.errors


def test_orphan_node_warns_but_valid():
    s = solo()
    s["graph"]["nodes"].append(
        {
            "id": "orphan",
            "model": {"tier": "frontier"},
            "role_prompt": "고아 노드",
            "output_contract": "prose",
        }
    )
    res = validate_structure(s, registry_dir=REGISTRY)
    assert res.valid  # 연결 안 된 노드는 경고일 뿐 거부 아님
    assert any("orphan" in w for w in res.warnings)


def test_dead_subgraph_warns():
    # A=final_output, B<->C 는 A 와 완전 단절된 죽은 루프 → 경고
    s = {
        "meta": {"id": "t", "name": "t", "status": "draft"},
        "graph": {
            "nodes": [
                {"id": "A", "model": {"tier": "frontier"}, "role_prompt": "a"},
                {"id": "B", "model": {"tier": "frontier"}, "role_prompt": "b"},
                {"id": "C", "model": {"tier": "frontier"}, "role_prompt": "c"},
            ],
            "edges": [
                {"from": "B", "to": "C", "transfer": {"mode": "relay"}},
                {"from": "C", "to": "B", "max_iterations": 2, "transfer": {"mode": "relay"}},
            ],
            "final_output": "A",
        },
        "policy": {"max_total_calls": 5, "max_parallel": 1},
    }
    res = validate_structure(s, registry_dir=REGISTRY)
    assert res.valid
    assert any("dead-end" in w or "unreachable" in w for w in res.warnings)


def test_inputs_ghost_rejected():
    s = debate()
    for n in s["graph"]["nodes"]:
        if n["id"] == "synthesizer":
            n["inputs"] = ["debater_a", "ghost_node"]
    res = validate_structure(s, registry_dir=REGISTRY)
    assert not res.valid
    assert any("inputs" in err for err in res.errors)


def test_forward_edge_condition_requires_json_source():
    # D33: 정방향 condition 은 실행기가 평가한다 — prose 소스면 ERROR(무음 스킵 방지). 옛 'v0 무시' 경고는 제거됨.
    # JSON 소스의 정방향 분기가 경고 없이 유효하다는 쪽은 맨 위 가드의 router 빌더가 잰다.
    s = debate()
    edge = s["graph"]["edges"][0]
    src = next(n for n in s["graph"]["nodes"] if n["id"] == edge["from"])
    assert src.get("output_contract", "prose") == "prose", "이 테스트의 전제는 산문 소스다"
    edge["condition"] = "output.x == 'y'"
    res = validate_structure(s, registry_dir=REGISTRY)
    assert not res.valid
    assert any("forward branch condition" in e for e in res.errors)


def test_unsupported_transfer_warns():
    s = solo()
    s["graph"]["nodes"].append(
        {"id": "b", "model": {"tier": "frontier"}, "role_prompt": "b", "output_contract": "prose"}
    )
    s["graph"]["edges"].append(
        {"from": "solver", "to": "b", "transfer": {"mode": "workspace", "payload": "summary"}}
    )
    s["graph"]["final_output"] = "b"
    res = validate_structure(s, registry_dir=REGISTRY)
    assert res.valid
    assert any("workspace" in w for w in res.warnings)
    assert any("summary" in w for w in res.warnings)


def test_spawn_target_not_template_rejected():
    s = hierarchy()
    for n in s["graph"]["nodes"]:
        if n["id"] == "worker":
            n["is_template"] = False
    res = validate_structure(s, registry_dir=REGISTRY)
    assert not res.valid
    assert any("is_template" in err for err in res.errors)


def test_degraded_mode_hard_fails(monkeypatch):
    import backend.schema.validator as v

    monkeypatch.setattr(v, "Draft202012Validator", None)
    res = v.validate_structure(solo(), registry_dir=REGISTRY)
    assert not res.valid
    assert any("jsonschema" in err for err in res.errors)


def test_additional_property_rejected():
    s = solo()
    s["meta"]["bogus_field"] = 123
    res = validate_structure(s, registry_dir=REGISTRY)
    assert not res.valid


def test_extra_top_level_key_rejected():
    s = solo()
    s["extra"] = {}
    res = validate_structure(s, registry_dir=REGISTRY)
    assert not res.valid


def test_edge_approval_and_role_scope_survive_validation():
    """S1 node-edge-diet(2026-09-04): 엣지 `approval` 은 스키마가 받아들이고(엔진 의미론은 S4),
    옛 저장 팀의 `role.scope` 는 계속 통과한다 — 전 객체가 additionalProperties:false 라 둘 다
    스키마에 있어야 저장·로드 왕복이 된다."""
    doc = pipeline()
    doc["graph"]["edges"][0]["approval"] = True
    doc["graph"]["nodes"][0].setdefault("role", {})["scope"] = "legacy scope line"
    res = validate_structure(doc, registry_dir=REGISTRY)
    assert res.valid, res.errors
    assert not [w for w in res.warnings if "approval" in w or "scope" in w], res.warnings
