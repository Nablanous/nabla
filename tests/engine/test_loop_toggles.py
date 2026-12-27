"""루프·스폰 토글과 가드레일 출구(D139) — 새 대화로 다시 쓰기, 회차 공유, 하나씩 차례로 펼치기, `release`.

모두 켜는 칸 하나다. 새 협업 모양은 러너의 패턴 이름 분기가 아니라 팀 JSON 의 칸으로 표현한다(불변식 — AGENTS.md).
"""
from __future__ import annotations

import json

import pytest

from backend import functions
from backend.executor.adapters.mock import MockAdapter
from backend.schema.validator import validate_structure

from _m2_helpers import edge, node, run, team

V = {"verdict": "pass|fail", "feedback": "str"}
P = json.dumps({"verdict": "pass", "feedback": "ok"})
F = json.dumps({"verdict": "fail", "feedback": "tighten the intro"})


def _j(nid, schema, **extra):
    return node(nid, output_contract="structured_json", output_schema=dict(schema), **extra)


def _prompts(out, nid) -> list[str]:
    return [e["prompt_composed"] for e in out["node_executions"] if e["node"] == nid]


def _refine(**loop) -> dict:
    return team([node("writer"), _j("judge", V)],
                [edge("writer", "judge"),
                 edge("judge", "writer", condition="output.verdict != 'pass'", max_iterations=2, **loop)],
                "writer")


# ── fresh_context ─────────────────────────────────────────────────────
def test_fresh_context_drops_the_previous_attempt_but_keeps_the_feedback(tmp_path):
    scripted = {"writer": ["DRAFT-ONE", "DRAFT-TWO"], "judge": [F, P]}
    out, _ = run(_refine(), tmp_path / "a", factory=lambda e: MockAdapter(e, scripted=scripted))
    assert "DRAFT-ONE" in _prompts(out, "writer")[1], "기본은 앞 시도를 싣는다(세션이 안 잇는 mock)"
    out, r = run(_refine(fresh_context=True), tmp_path / "b", factory=lambda e: MockAdapter(e, scripted=scripted))
    second = _prompts(out, "writer")[1]
    assert "[너의 직전 시도]" not in second and "DRAFT-ONE" not in second
    assert "[검증 피드백]" in second and "tighten the intro" in second
    assert out["status"] == "completed"


def test_fresh_context_opens_a_new_session_each_round(tmp_path, monkeypatch):
    import backend.executor.team_runner as tr

    made: list[object] = []

    class Counted(tr.HeadlessSession):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            made.append(self)

    monkeypatch.setattr(tr, "HeadlessSession", Counted)
    scripted = {"writer": ["A", "B", "C"], "judge": [F, F, P]}
    run(_refine(fresh_context=True), tmp_path, factory=lambda e: MockAdapter(e, scripted=scripted))
    fresh = len(made)
    made.clear()
    run(_refine(), tmp_path / "plain", factory=lambda e: MockAdapter(e, scripted=scripted))
    # 다시 도는 본문은 writer·judge 둘이고 두 회차를 더 돌았다 — 회차마다 둘 다 새 대화다(판정자도 앞 판정에 끌려가지 않는다)
    assert fresh - len(made) == 4, (fresh, len(made))


# ── share_round ───────────────────────────────────────────────────────
def _panel(**loop) -> dict:
    return team([node("writer"), node("critic_a"), node("critic_b"), _j("judge", V)],
                [edge("writer", "critic_a"), edge("writer", "critic_b"),
                 edge("critic_a", "judge"), edge("critic_b", "judge"),
                 edge("judge", "writer", condition="output.verdict != 'pass'", max_iterations=1, **loop)],
                "judge")


def test_share_round_shows_each_body_node_its_peers_last_output(tmp_path):
    scripted = {"writer": ["W1", "W2"], "critic_a": ["A-NOTES-1", "A2"], "critic_b": ["B-NOTES-1", "B2"],
                "judge": [F, P]}
    out, _ = run(_panel(share_round=True), tmp_path, factory=lambda e: MockAdapter(e, scripted=scripted))
    writer2 = _prompts(out, "writer")[1]
    assert "[동료의 직전 결과]" in writer2 and "A-NOTES-1" in writer2 and "B-NOTES-1" in writer2
    a2 = _prompts(out, "critic_a")[1]
    assert "B-NOTES-1" in a2, "옆 비평가의 직전 결과를 본다"
    assert "[검증 피드백]" in a2, "진입점이 아닌 본문 노드도 판정을 본다"
    assert a2.count("[동료의 직전 결과]") == 1, "직접 상류(writer)는 엣지로 이미 받으므로 빠진다"


def test_without_share_round_peers_stay_private(tmp_path):
    scripted = {"writer": ["W1", "W2"], "critic_a": ["A-NOTES-1", "A2"], "critic_b": ["B-NOTES-1", "B2"],
                "judge": [F, P]}
    out, _ = run(_panel(), tmp_path, factory=lambda e: MockAdapter(e, scripted=scripted))
    assert "B-NOTES-1" not in _prompts(out, "critic_a")[1]
    assert "A-NOTES-1" not in _prompts(out, "writer")[1]


# ── spawn.sequential ──────────────────────────────────────────────────
def _steps(sequential: bool) -> dict:
    return team([_j("planner", {"steps": "list", "final_answer": "str"}), node("step", is_template=True),
                 node("report")],
                [edge("planner", "step", spawn={"from_field": "steps", "max_instances": 3, "sequential": sequential}),
                 edge("step", "report")],
                "report", policy={"max_parallel": 3})


def test_sequential_spawn_hands_each_step_the_results_before_it(tmp_path):
    plan = json.dumps({"steps": ["one", "two", "three"], "final_answer": ""})
    out, _ = run(_steps(True), tmp_path, factory=lambda e: MockAdapter(e, scripted={
        "planner": [plan], "step": ["OUT-0", "OUT-1", "OUT-2"]}))
    p0, p1, p2 = [e["prompt_composed"] for e in out["node_executions"] if e["node"].startswith("step#")]
    assert "[앞 단계 결과]" not in p0
    assert "OUT-0" in p1 and "OUT-1" not in p1
    assert "OUT-0" in p2 and "OUT-1" in p2
    assert [e["node"] for e in out["node_executions"] if e["node"].startswith("step#")] == ["step#0", "step#1", "step#2"]


def test_parallel_spawn_is_unchanged(tmp_path):
    plan = json.dumps({"steps": ["one", "two"], "final_answer": ""})
    out, _ = run(_steps(False), tmp_path, factory=lambda e: MockAdapter(e, scripted={
        "planner": [plan], "step": ["OUT-0", "OUT-1"]}))
    assert all("[앞 단계 결과]" not in p for p in (_prompts(out, "step#0") + _prompts(out, "step#1")))


# ── release ───────────────────────────────────────────────────────────
def _in(nid, text="", value=None, ok=True):
    return functions.Input(node=nid, ok=ok, text=text, value=value)


DECL = {"name": "release", "selector": "guard", "field": "verdict", "equals": "pass"}


def test_release_passes_the_draft_word_for_word_when_the_guard_approves():
    got = functions.apply(DECL, [_in("guard", "{}", {"verdict": " PASS "}), _in("worker", "the exact draft\n")])
    assert got.text == "the exact draft\n" and got.facts["released"] == "worker"


@pytest.mark.parametrize("inputs,why", [
    ([_in("guard", "{}", {"verdict": "fail"}), _in("worker", "draft")], "held"),
    ([_in("guard", "{}", {}), _in("worker", "draft")], "held"),
    ([_in("guard", ok=False), _in("worker", "draft")], "failed"),
    ([_in("guard", "{}", {"verdict": "pass"}), _in("a", "x"), _in("b", "y")], "exactly one input"),
    ([_in("guard", "{}", {"verdict": "pass"}), _in("worker", "   ")], "no output to release"),
])
def test_release_holds_everything_else(inputs, why):
    with pytest.raises(functions.FunctionError, match=why):
        functions.apply(DECL, inputs)


def test_release_declaration_is_checked():
    assert any("needs 'equals'" in p for p in functions.problems(
        {"kind": "function", "function": {"name": "release", "selector": "g", "field": "verdict"}}))


# ── validator ─────────────────────────────────────────────────────────
def test_a_loop_back_to_a_template_is_an_error():
    s = team([_j("lead", {"subtasks": "list"}), node("worker", is_template=True), _j("check", V)],
             [edge("lead", "worker", spawn={"from_field": "subtasks"}), edge("worker", "check"),
              edge("check", "worker", condition="output.verdict != 'pass'", max_iterations=2)],
             "check")
    assert any("cannot go back to worker template" in e for e in validate_structure(s).errors)


def test_an_aggregation_cap_above_one_is_a_warning():
    s = team([_j("lead", {"subtasks": "list", "final_answer": "str"}), node("worker", is_template=True)],
             [edge("lead", "worker", spawn={"from_field": "subtasks"}), edge("worker", "lead", max_iterations=2)],
             "lead")
    res = validate_structure(s)
    assert res.errors == [] and any("merges once per spawn" in w for w in res.warnings)


def test_loop_toggles_on_a_forward_edge_are_flagged():
    s = team([node("a"), node("b")], [edge("a", "b", fresh_context=True)], "b")
    assert any("only works on a loop edge" in w for w in validate_structure(s).warnings)


def test_release_needs_exactly_one_other_input():
    fn = {"id": "deliver", "kind": "function",
          "function": {"name": "release", "selector": "guard", "field": "verdict", "equals": "pass"}}
    s = team([node("a"), node("b"), _j("guard", V), fn],
             [edge("a", "guard"), edge("a", "deliver"), edge("b", "deliver"), edge("b", "guard"),
              edge("guard", "deliver")], "deliver")
    assert any("passes exactly one input through" in e for e in validate_structure(s).errors)
