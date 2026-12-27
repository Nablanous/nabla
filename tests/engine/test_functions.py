"""결정론 노드의 함수(D132) — `backend/functions.py` 의 넷. 순수 함수라 러너 없이 잰다.

여기서 잠그는 것은 "같은 입력에 같은 답" 과 "답을 못 내면 말한다" 다:
  - vote     정족수의 분모는 전체 표다(빠진 표를 빼고 세지 않는다). 동률은 결정이 아니다. 표는 공백·대소문자를 접고 센다.
  - pick     판정자가 적은 이름·익명 이름표·순번을 후보로 푼다. 못 풀면 실패한다(아무 후보나 내지 않는다).
  - concat   엣지 순서대로 잇고 빈·실패한 상류는 뺀다.
  - collect  목록을 모으고 같은 항목은 한 번만 싣는다. 상한에 잘린 수를 적는다.
  - 선언     읽지 않는 인자·빠진 인자·모르는 함수는 문제다.
"""
from __future__ import annotations

import json

import pytest

from backend import functions
from backend.functions import FunctionError, Input


def _json(node: str, value, ok: bool = True) -> Input:
    return Input(node=node, ok=ok, text=json.dumps(value, ensure_ascii=False), value=value)


def _text(node: str, text: str, ok: bool = True) -> Input:
    return Input(node=node, ok=ok, text=text, value=None)


# ── vote ───────────────────────────────────────────────────────────────
def test_a_majority_decides_and_carries_the_ballots():
    inputs = [_json("a", {"answer": "42", "work": "A"}), _json("b", {"answer": "42", "work": "B"}),
              _json("c", {"answer": "41", "work": "C"})]
    out = functions.apply({"name": "vote", "field": "answer"}, inputs)
    assert out.contract == "structured_json"
    v = out.value
    assert (v["decided"], v["winner"], v["votes"], v["ballots"], v["missing"]) == ("yes", "42", 2, 3, 0)
    assert v["tally"] == [{"value": "42", "votes": 2, "voters": ["a", "b"]},
                          {"value": "41", "votes": 1, "voters": ["c"]}]
    assert [c["node"] for c in v["cast"]] == ["a", "b", "c"]
    assert v["cast"][2] == {"node": "c", "vote": "41", "output": {"answer": "41", "work": "C"}}
    assert json.loads(out.text) == v, "원문은 값의 JSON 이다 — 하류가 구조화 페이로드로도 글로도 같은 것을 읽는다"
    assert out.facts["quorum"] == 2 and out.facts["tied"] is False


@pytest.mark.parametrize("answers,decided,winner", [
    (["a", "b", "c"], "no", ""),                   # 셋 다 다르다 — 동률
    (["x", "x", "y", "y"], "no", ""),              # 2 대 2
    (["x", "x", "y", "z"], "no", ""),              # 넷 중 둘은 과반이 아니다
    (["x", "x", "x", "y"], "yes", "x"),
    (["only"], "yes", "only"),
])
def test_a_tie_or_a_short_count_is_not_a_decision(answers, decided, winner):
    inputs = [_json(f"n{i}", {"answer": a}) for i, a in enumerate(answers)]
    v = functions.apply({"name": "vote", "field": "answer"}, inputs).value
    assert (v["decided"], v["winner"]) == (decided, winner)


def test_the_quorum_counts_every_voter_not_only_the_ones_who_answered():
    """셋 중 둘이 죽고 하나가 답했다 — 남은 하나의 만장일치가 아니다."""
    inputs = [_json("a", {"answer": "42"}), _json("b", {"answer": "42"}, ok=False), _text("c", "", ok=False)]
    v = functions.apply({"name": "vote", "field": "answer"}, inputs).value
    assert (v["decided"], v["votes"], v["ballots"], v["missing"]) == ("no", 1, 3, 2)
    assert [c["vote"] for c in v["cast"]] == ["42", None, None]
    assert v["cast"][1]["output"] is None, "실패한 상류의 출력은 싣지 않는다 — 부분 출력이 표처럼 읽히지 않게"


def test_a_stated_quorum_replaces_the_majority():
    inputs = [_json(f"n{i}", {"verdict": v}) for i, v in enumerate(["pass", "pass", "fail"])]
    assert functions.apply({"name": "vote", "field": "verdict", "quorum": 3}, inputs).value["decided"] == "no"
    assert functions.apply({"name": "vote", "field": "verdict", "quorum": 2}, inputs).value["decided"] == "yes"
    one = [_json(f"n{i}", {"verdict": v}) for i, v in enumerate(["pass", "fail", "hold", "skip"])]
    assert functions.apply({"name": "vote", "field": "verdict", "quorum": 1}, one).value["decided"] == "no", \
        "정족수를 채워도 동률이면 결정이 아니다"


def test_ballots_are_compared_without_case_and_spacing():
    inputs = [_json("a", {"answer": " 3.20  m/s "}), _json("b", {"answer": "3.20 M/S"}), _json("c", {"answer": "3.2 m/s"})]
    v = functions.apply({"name": "vote", "field": "answer"}, inputs).value
    assert v["decided"] == "yes" and v["winner"] == "3.20  m/s", "보이는 값은 먼저 나온 표의 모양이다(앞뒤 공백만 걷는다)"
    assert v["tally"][1]["value"] == "3.2 m/s", "뜻이 같아도 글이 다르면 다른 표다 — 반올림·단위 환산은 판단이다"


def test_numbers_booleans_and_nested_fields_vote_too():
    inputs = [_json("a", {"meta": {"n": 3}}), _json("b", {"meta": {"n": 3.0}}), _json("c", {"meta": {"n": True}})]
    v = functions.apply({"name": "vote", "field": "meta.n"}, inputs).value
    assert v["winner"] == 3 and v["votes"] == 2
    assert v["tally"][1] == {"value": True, "votes": 1, "voters": ["c"]}, "참은 1 과 같은 표가 아니다"


@pytest.mark.parametrize("value", [{}, {"other": 1}, {"answer": ""}, {"answer": "   "}, {"answer": None}, "prose", None])
def test_an_output_without_the_field_is_a_missing_ballot(value):
    item = _json("a", value) if isinstance(value, dict) else _text("a", str(value or ""))
    v = functions.apply({"name": "vote", "field": "answer"}, [item, _json("b", {"answer": "x"})]).value
    assert v["missing"] == 1 and v["votes"] == 1 and v["decided"] == "no"


def test_vote_without_inputs_fails():
    with pytest.raises(FunctionError, match="no upstream output"):
        functions.apply({"name": "vote", "field": "answer"}, [])


# ── pick ───────────────────────────────────────────────────────────────
CANDIDATES = [_text("gen_a", "TEXT-A"), _text("gen_b", "TEXT-B\nsecond line"), _text("gen_c", "TEXT-C")]
LABELS = {"A": "gen_a", "B": "gen_b", "C": "gen_c"}


@pytest.mark.parametrize("choice", ["gen_b", "B", "b", "익명 참여자 B", "Candidate B", 2, "2"])
def test_pick_resolves_the_names_a_judge_can_write(choice):
    judge = _json("judge", {"best": choice, "why": "…"})
    out = functions.apply({"name": "pick", "selector": "judge", "field": "best"}, [*CANDIDATES, judge], labels=LABELS)
    assert out.contract == "prose" and out.value == out.text == "TEXT-B\nsecond line", "원문 그대로 — 한 글자도 바꾸지 않는다"
    assert out.facts == {"name": "pick", "selector": "judge", "choice": choice, "picked": "gen_b"}


def test_the_letter_follows_what_the_judge_saw_not_the_edge_order_here():
    """판정자에게 간 익명 이름표의 순서가 이 노드로 들어오는 순서와 달라도 이름표가 이긴다."""
    judge = _json("judge", {"best": "A"})
    out = functions.apply({"name": "pick", "selector": "judge", "field": "best"}, [*CANDIDATES, judge],
                          labels={"A": "gen_c", "B": "gen_a", "C": "gen_b"})
    assert out.text == "TEXT-C"


@pytest.mark.parametrize("choice", ["gen_z", "D", "", 0, 4, True, None, ["gen_a"], "the second one"])
def test_pick_fails_when_the_choice_names_nobody(choice):
    judge = _json("judge", {"best": choice})
    with pytest.raises(FunctionError, match="names no candidate"):
        functions.apply({"name": "pick", "selector": "judge", "field": "best"}, [*CANDIDATES, judge], labels=LABELS)


def test_pick_fails_rather_than_guessing():
    decl = {"name": "pick", "selector": "judge", "field": "best"}
    with pytest.raises(FunctionError, match="gave no output"):
        functions.apply(decl, CANDIDATES)
    with pytest.raises(FunctionError, match="failed"):
        functions.apply(decl, [*CANDIDATES, _json("judge", {"best": "gen_a"}, ok=False)])
    with pytest.raises(FunctionError, match="no field 'best'"):
        functions.apply(decl, [*CANDIDATES, _json("judge", {"winner": "gen_a"})])
    with pytest.raises(FunctionError, match="no candidate to choose from"):
        functions.apply(decl, [_json("judge", {"best": "gen_a"})])
    with pytest.raises(FunctionError, match="has no output"):
        functions.apply(decl, [_text("gen_a", "", ok=False), _json("judge", {"best": "gen_a"})])


# ── concat ─────────────────────────────────────────────────────────────
def test_concat_joins_in_order_and_skips_the_empty():
    inputs = [_text("intro", "  One.  "), _text("dead", "partial", ok=False), _text("blank", "   "), _text("end", "Two.")]
    out = functions.apply({"name": "concat"}, inputs)
    assert out.text == "One.\n\nTwo." and out.contract == "prose"
    assert out.facts == {"name": "concat", "joined": ["intro", "end"], "skipped": ["dead", "blank"]}
    named = functions.apply({"name": "concat", "labels": True, "separator": "\n---\n"}, inputs)
    assert named.text == "[intro]\nOne.\n---\n[end]\nTwo."


def test_concat_with_nothing_to_join_fails():
    with pytest.raises(FunctionError, match="empty or failed"):
        functions.apply({"name": "concat"}, [_text("a", ""), _text("b", "x", ok=False)])


# ── collect ────────────────────────────────────────────────────────────
def test_collect_gathers_once_and_counts_what_it_left_out():
    inputs = [_json("a", {"items": ["Read the spec", "run tests"]}),
              _json("b", {"items": ["read the  spec", "Write docs", "", None]}),
              _json("c", {"items": "not a list"}), _json("d", {"items": ["late"]}, ok=False)]
    out = functions.apply({"name": "collect", "field": "items"}, inputs)
    assert out.value == {"items": ["Read the spec", "run tests", "Write docs"], "count": 3, "sources": 2,
                         "missing": 2, "dropped": 0}
    assert out.facts == {"name": "collect", "field": "items", "missing_from": ["c", "d"], "repeated": 1}


def test_collect_keeps_repeats_when_asked_and_cuts_at_the_limit():
    inputs = [_json("a", {"items": ["x", "y"]}), _json("b", {"items": ["x", "z"]})]
    assert functions.apply({"name": "collect", "field": "items", "unique": False}, inputs).value["items"] == ["x", "y", "x", "z"]
    cut = functions.apply({"name": "collect", "field": "items", "limit": 2}, inputs).value
    assert (cut["items"], cut["count"], cut["dropped"]) == (["x", "y"], 2, 1)


def test_collect_holds_objects_too():
    inputs = [_json("a", {"items": [{"k": 1, "j": 2}]}), _json("b", {"items": [{"j": 2, "k": 1}, {"k": 2}]})]
    assert functions.apply({"name": "collect", "field": "items"}, inputs).value["items"] == [{"k": 1, "j": 2}, {"k": 2}]


def test_an_empty_collection_is_an_answer_not_a_failure():
    """모을 것이 없었다는 것도 답이다 — 하류의 스폰은 인스턴스 0개로 끝난다."""
    out = functions.apply({"name": "collect", "field": "items"}, [_json("a", {"items": []})])
    assert out.value["items"] == [] and out.value["count"] == 0


# ── 선언 ───────────────────────────────────────────────────────────────
def _node(**decl):
    return {"id": "f", "kind": "function", "function": decl}


@pytest.mark.parametrize("decl,needle", [
    ({"name": "vote"}, "needs 'field'"),
    ({"name": "pick", "field": "best"}, "needs 'selector'"),
    ({"name": "vote", "field": "answer", "separator": ","}, "does not read 'separator'"),
    ({"name": "concat", "field": "x"}, "does not read 'field'"),
    ({"name": "vote", "field": "answer", "quorum": 0}, "'quorum' must be an integer of 1 or more"),
    ({"name": "vote", "field": "answer", "quorum": True}, "'quorum' must be"),
    ({"name": "vote", "field": "has space"}, "'field' must be"),
    ({"name": "collect", "field": "items", "unique": "yes"}, "'unique' must be true or false"),
    ({"name": "tournament"}, "unknown function 'tournament'"),
    ({}, "unknown function"),
])
def test_a_wrong_declaration_is_a_problem(decl, needle):
    said = functions.problems(_node(**decl))
    assert any(needle in p for p in said), said
    with pytest.raises(FunctionError):
        functions.apply(decl, [_json("a", {"answer": 1, "items": []})])


def test_a_missing_declaration_is_a_problem():
    assert functions.problems({"id": "f", "kind": "function"}) == ["a function node needs a 'function' object"]


@pytest.mark.parametrize("decl", [
    {"name": "vote", "field": "answer"}, {"name": "vote", "field": "meta.answer", "quorum": 2},
    {"name": "pick", "selector": "judge", "field": "best"}, {"name": "concat"},
    {"name": "concat", "separator": "", "labels": False}, {"name": "collect", "field": "items", "unique": True, "limit": 4},
])
def test_a_right_declaration_has_no_problem(decl):
    assert functions.problems(_node(**decl)) == []


def test_the_table_the_schema_and_the_runner_agree():
    """함수를 더하면 표·스키마 enum·실행 표가 같이 움직인다. 글을 내는 함수는 조건이 읽을 키가 없다."""
    from backend.schema.validator import load_schema

    decl = load_schema()["$defs"]["node"]["properties"]["function"]
    assert tuple(decl["properties"]["name"]["enum"]) == functions.NAMES == tuple(functions._RUN)
    args = {k for spec in functions.FUNCTIONS.values() for k in (*spec["required"], *spec["optional"])}
    assert args | {"name"} == set(decl["properties"]), "스키마가 받는 인자와 함수가 읽는 인자가 같아야 한다"
    assert decl["additionalProperties"] is False
    for name, spec in functions.FUNCTIONS.items():
        node = _node(name=name)
        assert functions.contract_of(node) == spec["contract"]
        assert bool(functions.output_fields(node)) == (spec["contract"] == "structured_json")
    assert functions.contract_of({"id": "a"}) == "prose" and functions.spec_of({"id": "a", "kind": "agent"}) is None


def test_the_functions_do_not_change_their_inputs():
    value = {"answer": "42", "items": ["a"]}
    inputs = [_json("a", value), _json("b", {"answer": "42", "items": ["a", "b"]})]
    before = json.dumps([i.value for i in inputs], sort_keys=True)
    for decl in ({"name": "vote", "field": "answer"}, {"name": "collect", "field": "items"}, {"name": "concat"}):
        first = functions.apply(decl, inputs)
        again = functions.apply(decl, inputs)
        assert first.text == again.text and first.value == again.value
    assert json.dumps([i.value for i in inputs], sort_keys=True) == before
