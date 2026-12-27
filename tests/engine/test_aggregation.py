"""집계의 계산 — 판정 모델의 점수에서 코드가 순위 · 중복 · 통과를 정한다(D563). 모델도 러너도 없이 입력과 출력만 본다."""
from __future__ import annotations

import pytest

from backend import aggregation
from backend.aggregation import AggregateError, finish
from backend.functions import Input

CRITERIA = [{"id": "accuracy", "weight": 3}, {"id": "cost", "weight": 1}]
DECL = {"criteria": CRITERIA}


def workers(**texts: str) -> list[Input]:
    return [Input(node=name, ok=bool(text), text=text) for name, text in texts.items()]


def row(candidate: str, accuracy: float = 5, cost: float = 5, **extra) -> dict:
    return {"candidate": candidate, "scores": {"accuracy": accuracy, "cost": cost}, "why": "because", "duplicate_of": "", **extra}


def answer(*rows: dict, **extra) -> dict:
    return {"scores": list(rows), "decision": "advance", "summary": "done", "feedback": "", **extra}


def test_the_code_ranks_by_weighted_score_not_by_the_order_the_model_wrote():
    out = finish(DECL, answer(row("a", accuracy=4, cost=10), row("b", accuracy=9, cost=1)), workers(a="one", b="two"))
    assert [(r["candidate"], r["score"]) for r in out["ranking"]] == [("b", 7.0), ("a", 5.5)]
    assert out["selected"] == "b" and out["score"] == 7.0


def test_select_mode_passes_the_winner_word_for_word():
    out = finish(DECL, answer(row("a", 9), row("b", 2)), workers(a="the winning text", b="other"))
    assert out["merged"] == "the winning text"


def test_merge_mode_needs_the_merged_text():
    decl = {**DECL, "mode": "merge"}
    assert finish(decl, answer(row("a"), row("b"), merged="both"), workers(a="x", b="y"))["merged"] == "both"
    with pytest.raises(AggregateError, match="merged"):
        finish(decl, answer(row("a"), row("b")), workers(a="x", b="y"))


def test_identical_outputs_collapse_before_ranking_even_if_the_judge_scored_both():
    out = finish(DECL, answer(row("a", 3), row("b", 9)), workers(a="same\ntext", b="  same\r\ntext\n"))
    assert [r["candidate"] for r in out["ranking"]] == ["a"]
    assert out["duplicates"] == [{"candidate": "b", "same_as": "a", "by": "identical"}]


def test_the_judge_can_mark_a_paraphrase_as_a_duplicate():
    out = finish(DECL, answer(row("a", 8), {"candidate": "b", "duplicate_of": "a"}), workers(a="one way", b="said differently"))
    assert [r["candidate"] for r in out["ranking"]] == ["a"]
    assert out["duplicates"] == [{"candidate": "b", "same_as": "a", "by": "judge"}]


def test_a_failed_worker_is_reported_and_needs_no_score():
    out = finish(DECL, answer(row("a")), workers(a="fine", b=""))
    assert out["failed"] == ["b"] and out["selected"] == "a"


def test_a_row_for_the_failed_worker_is_ignored():
    """규칙 절은 run 전에 지어져 실패한 작업자의 이름도 적고 있다 — 모델이 그 줄을 쓰는 것이 정상이다."""
    out = finish(DECL, answer(row("a", 8), row("b", 0)), workers(a="fine", b=""))
    assert [r["candidate"] for r in out["ranking"]] == ["a"]


@pytest.mark.parametrize("top,decision", [(7.0, "advance"), (6.99, "retry"), (6.996, "retry")])
def test_pass_score_is_decided_by_the_code_whatever_the_model_says(top, decision):
    out = finish({**DECL, "pass_score": 7}, answer(row("a", top, top), decision="advance" if decision == "retry" else "retry"), workers(a="x"))
    assert out["decision"] == decision and out["score"] == top


def test_a_weighted_average_that_meets_the_pass_score_on_paper_passes():
    """(3 × 7.1 + 6.7) / 4 는 부동소수로 6.999999999999999 다 — 날값으로 비교하면 통과를 놓친다."""
    out = finish({**DECL, "pass_score": 7}, answer(row("a", 7.1, 6.7)), workers(a="x"))
    assert out["decision"] == "advance" and out["score"] == 7.0


def test_scores_closer_than_a_hundredth_keep_their_order():
    out = finish(DECL, answer(row("a", 7.001, 7.001), row("b", 7.004, 7.004)), workers(a="x", b="y"))
    assert [(r["candidate"], r["score"]) for r in out["ranking"]] == [("b", 7.004), ("a", 7.001)]


def test_without_pass_score_the_model_decides_and_no_decision_is_not_a_pass():
    assert finish(DECL, answer(row("a"), decision=" Retry "), workers(a="x"))["decision"] == "retry"
    for word in ("maybe", "", None):
        with pytest.raises(AggregateError, match="decision must be"):
            finish(DECL, answer(row("a"), decision=word), workers(a="x"))


def test_identical_workers_are_one_candidate_whichever_row_has_the_score():
    out = finish(DECL, answer({"candidate": "a", "duplicate_of": "c"}, row("b", 2), row("c", 9)),
                 workers(a="strong answer", b="weak answer", c="strong answer"))
    assert out["selected"] == "a" and out["merged"] == "strong answer"
    assert out["duplicates"] == [{"candidate": "c", "same_as": "a", "by": "identical"}]


def test_two_workers_pointing_at_each_other_do_not_hand_the_win_to_the_weakest():
    both = answer({"candidate": "a", "duplicate_of": "b"}, {"candidate": "b", "duplicate_of": "a"}, row("c", 1))
    with pytest.raises(AggregateError, match="which has no score"):
        finish(DECL, both, workers(a="good one", b="good two", c="poor"))


def test_a_duplicate_of_a_scored_later_worker_counts():
    out = finish(DECL, answer({"candidate": "a", "duplicate_of": "b"}, row("b", 9)), workers(a="one way", b="said differently"))
    assert out["selected"] == "b" and out["duplicates"] == [{"candidate": "a", "same_as": "b", "by": "judge"}]


def test_code_that_differs_only_in_indentation_is_not_identical():
    a, b = "if x:\n    y()\nz()", "if x:\n    y()\n    z()"
    out = finish(DECL, answer(row("a", 3), row("b", 9)), workers(a=a, b=b))
    assert out["selected"] == "b" and out["duplicates"] == []


@pytest.mark.parametrize("word", ["none", "None", "N/A", "null", "-", " "])
def test_a_word_in_duplicate_of_is_not_a_mark(word):
    out = finish(DECL, answer(row("a", 8, duplicate_of=word), row("b", 3)), workers(a="x", b="y"))
    assert [r["candidate"] for r in out["ranking"]] == ["a", "b"]


def test_the_summary_comes_before_the_candidate_text_because_a_cap_cuts_the_end():
    keys = list(finish(DECL, answer(row("a")), workers(a="x")))
    assert keys == list(aggregation.FIELDS)
    assert keys.index("feedback") < keys.index("ranking") < keys.index("merged") == len(keys) - 1


def test_anonymous_labels_and_ordinals_resolve_to_nodes():
    out = finish(DECL, answer(row("A", 9), row("2", 1)), workers(a="x", b="y"), {"A": "a", "B": "b"})
    assert [r["candidate"] for r in out["ranking"]] == ["a", "b"]


@pytest.mark.parametrize("value,message", [
    (None, "JSON object"),
    ({"summary": "s"}, "no scores"),
    (answer(row("a")), "did not score candidate 'b'"),
    (answer(row("a"), row("ghost")), "names no candidate"),
    (answer(row("a"), {"candidate": "b", "scores": {"accuracy": 5}}), "no number for criterion 'cost'"),
    (answer(row("a", 11), row("b")), "outside 0 to 10"),
    (answer(row("a"), row("b"), summary=" "), "no summary"),
    (answer({"candidate": "a", "duplicate_of": "b"}, {"candidate": "b", "duplicate_of": "a"}), "which has no score"),
])
def test_an_answer_that_does_not_cover_the_candidates_is_refused(value, message):
    with pytest.raises(AggregateError, match=message):
        finish(DECL, value, workers(a="x", b="y"))


@pytest.mark.parametrize("value,message", [
    (answer(row("A")), "did not score candidate 'B'"),
    (answer(row("A"), {"candidate": "B", "scores": {"accuracy": 5}}), "candidate 'B' has no number"),
    (answer(row("A", 11), row("B")), "candidate 'A' scored 11"),
    (answer({"candidate": "A", "duplicate_of": "B"}, {"candidate": "B", "duplicate_of": "A"}), "candidate 'A' is marked the same as 'B'"),
])
def test_a_blind_judge_is_told_what_to_fix_in_the_labels_it_saw(value, message):
    with pytest.raises(AggregateError, match=message) as refused:
        finish(DECL, value, workers(a="x", b="y"), {"A": "a", "B": "b"})
    assert "'a'" not in str(refused.value) and "'b'" not in str(refused.value)


def test_blind_candidates_are_not_named_to_the_judge():
    compiled = aggregation.compile_node({"id": "judge", "aggregate": DECL}, [])
    assert "입력에 보이는 이름표" in compiled["role_prompt"]


def test_the_compiled_node_keeps_the_document_and_asks_for_the_declared_criteria():
    node = {"id": "judge", "role_prompt": "compare", "aggregate": {"criteria": [{"id": "accuracy", "description": "is it right", "weight": 2}], "mode": "merge"}}
    compiled = aggregation.compile_node(node, ["a", "b"])
    assert "output_schema" not in node and node["role_prompt"] == "compare"
    assert compiled["output_contract"] == "structured_json" and compiled["display_field"] == "merged"
    assert compiled["output_schema"]["scores"][0]["scores"] == {"accuracy": "number - 0 to 10"}
    assert "merged" in compiled["output_schema"]
    for word in ("compare", "accuracy (가중치 2): is it right", "a, b"):
        assert word in compiled["role_prompt"]
