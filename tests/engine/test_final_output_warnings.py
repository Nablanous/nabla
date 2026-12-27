"""최종 출력이 판정·워커 원문 묶음이면 저장 팀과 옛 run 을 깨지 않고 저자에게 알린다."""
from __future__ import annotations

import pytest

from _teams import solo
from backend.schema.validator import validate_structure


def _node(nid, **extra):
    return {"id": nid, "model": {"id": "test-model"}, "role_prompt": "과제를 수행한다.",
            "output_contract": "prose", **extra}


def _edge(src, dst, **extra):
    return {"from": src, "to": dst, "transfer": {"mode": "relay", "payload": "full"}, **extra}


def _loop():
    s = solo(sid="final_warning")
    s["graph"] = {
        "nodes": [_node("planner"), _node("writer"),
                  _node("reviewer", output_contract="structured_json",
                        output_schema={"verdict": "pass|fail", "issues": "list"})],
        "edges": [_edge("writer", "reviewer"),
                  _edge("reviewer", "writer", condition="output.verdict != 'pass'", max_iterations=3),
                  _edge("planner", "writer")],
        "final_output": "reviewer",
    }
    return s


@pytest.mark.parametrize("explicit_candidates", [False, True])
@pytest.mark.parametrize("final", ["writer", "reviewer"])
def test_prebuilt_verdict_loop_warns_only_for_the_judges_final(tmp_path, final, explicit_candidates):
    s = _loop()
    s["graph"]["final_output"] = final
    if explicit_candidates:
        s["graph"]["final_outputs"] = [final]
    result = validate_structure(s, registry_dir=tmp_path)
    assert result.valid, result.errors
    assert bool([w for w in result.warnings if "verdict judge" in w]) == (final == "reviewer")


@pytest.mark.parametrize("merge", [False, True])
@pytest.mark.parametrize("final", ["leader", "worker"])
def test_prebuilt_spawn_warns_only_for_the_templates_final(tmp_path, merge, final):
    s = solo(sid="spawn_final")
    edges = [_edge("leader", "worker", spawn={"from_field": "subtasks", "max_instances": 3})]
    if merge:
        edges.append(_edge("worker", "leader", max_iterations=1))
    s["graph"] = {
        "nodes": [_node("planner"), _node("leader", output_contract="structured_json",
                  output_schema={"subtasks": "list", "final_answer": "str"}, display_field="final_answer"),
                  _node("worker", is_template=True)],
        "edges": [*edges, _edge("planner", "leader")], "final_output": final,
    }
    result = validate_structure(s, registry_dir=tmp_path)
    assert result.valid, result.errors
    assert bool([w for w in result.warnings if "worker template" in w]) == (final == "worker")


@pytest.mark.parametrize("field", ["final_answer", "answer", "solution", "custom", None])
def test_a_reviewer_that_writes_an_answer_or_has_unknown_fields_is_not_warned(tmp_path, field):
    s = _loop()
    judge = s["graph"]["nodes"][-1]
    if field is None:
        judge.pop("output_schema")
    else:
        judge["output_schema"][field] = "str"
        if field == "custom":
            judge["display_field"] = field
    result = validate_structure(s, registry_dir=tmp_path)
    assert result.valid, result.errors
    assert not any("verdict judge" in w for w in result.warnings)


def test_text_marker_loop_is_not_mistaken_for_a_verdict_judge(tmp_path):
    s = _loop()
    s["graph"]["edges"][1]["condition"] = "text not contains 'DONE'"
    result = validate_structure(s, registry_dir=tmp_path)
    assert result.valid, result.errors
    assert not any("verdict judge" in w for w in result.warnings)


@pytest.mark.parametrize("finals", [["writer", "reviewer"], ["reviewer", "writer"]])
def test_verdict_warning_follows_candidate_order_even_when_final_output_is_the_writer(tmp_path, finals):
    s = _loop()
    s["graph"].update(final_output="writer", final_outputs=finals)
    result = validate_structure(s, registry_dir=tmp_path)
    assert result.valid, result.errors
    assert len([w for w in result.warnings if "verdict judge" in w]) == (finals[0] == "reviewer")


def test_del_write_independent_verify_shape_has_no_warnings(tmp_path):
    """Del team-shapes의 작성 ⇄ 독립 검증 + pass 보고 갈래: 실패 안내용 checker는 두 번째 후보다."""
    (tmp_path / "models.json").write_text(
        '[{"id": "test-model"}, {"id": "checker-model"}]', encoding="utf-8", newline="\n")
    s = solo(sid="del_write_verify")
    s["graph"] = {
        "nodes": [_node("writer"),
                  _node("checker", model={"id": "checker-model"}, output_contract="structured_json", memory="stateless",
                        output_schema={"verdict": "pass|fail", "feedback": "고칠 점"}),
                  _node("report")],
        "edges": [_edge("writer", "checker"),
                  _edge("checker", "writer", condition="output.verdict != 'pass'", max_iterations=2),
                  _edge("checker", "report", condition="output.verdict == 'pass'")],
        "final_output": "report", "final_outputs": ["report", "checker"],
    }
    result = validate_structure(s, registry_dir=tmp_path)
    assert result.valid, result.errors
    assert result.warnings == []


def test_a_non_first_worker_template_candidate_still_warns(tmp_path):
    s = solo(sid="spawn_fallback")
    s["graph"] = {
        "nodes": [_node("leader", output_contract="structured_json",
                        output_schema={"subtasks": "list", "final_answer": "str"}),
                  _node("worker", is_template=True)],
        "edges": [_edge("leader", "worker", spawn={"from_field": "subtasks", "max_instances": 3})],
        "final_output": "leader", "final_outputs": ["leader", "worker"],
    }
    result = validate_structure(s, registry_dir=tmp_path)
    assert result.valid, result.errors
    assert len([w for w in result.warnings if "worker template" in w]) == 1


def test_the_judge_warning_names_how_to_declare_the_answer_field(tmp_path):
    """"declare the judge's answer field" 만으로는 어떻게인지 알 수 없었다(2026-10-19 research-scan) — 칸 이름 `display_field` 와 후보를 말한다."""
    result = validate_structure(_loop(), registry_dir=tmp_path)
    (warning,) = [w for w in result.warnings if "verdict judge" in w]
    assert warning.startswith("final_output 'reviewer' is a verdict judge with no answer field — ")
    assert warning.endswith("declare the judge's answer field with display_field (one of: issues)")


def test_a_display_field_that_is_not_in_the_output_schema_is_warned(tmp_path):
    s = _loop()
    judge = s["graph"]["nodes"][-1]
    judge["display_field"] = "isues"                              # 오타 — 모델은 이 칸을 쓰라는 말을 못 듣는다
    (warning,) = [w for w in validate_structure(s, registry_dir=tmp_path).warnings if "display_field" in w]
    assert warning.startswith("Node 'reviewer': display_field 'isues' is not a key of its output_schema (verdict, issues)")
    assert "whole JSON" in warning
    judge["display_field"] = "issues"                             # 있는 칸이면 조용하다
    assert not any("display_field" in w for w in validate_structure(s, registry_dir=tmp_path).warnings)


@pytest.mark.parametrize("make", [
    lambda: _node("free", output_contract="structured_json", display_field="anything"),                      # 칸 목록이 없는 JSON 노드
    lambda: _node("prose", display_field="anything"),                                                        # 산문 노드는 칸이 없다
    lambda: _node("was_json", output_schema={"answer": "str"}, display_field="old_field"),                   # 산문으로 바꾸고 남은 칸 — 답은 원문이라 읽지 않는다
    lambda: {"id": "tally", "kind": "function", "role": {"title": "Tally"}, "function": {"name": "vote", "field": "answer"},
             "display_field": "winner"},                                                                     # 결정론 노드의 출력 칸은 함수가 정한다
])
def test_display_field_without_a_declared_schema_is_not_warned(tmp_path, make):
    s = solo(sid="df_quiet")
    s["graph"] = {"nodes": [make()], "edges": [], "final_output": make()["id"]}
    result = validate_structure(s, registry_dir=tmp_path)
    assert not any("is not a key of its output_schema" in w for w in result.warnings), result.warnings
