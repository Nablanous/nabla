"""엣지 조건 줄 편집기의 논리 - `frontend/src/lib/conditionBuilder.js` 를 node 로 불러 백엔드 파서(`backend/safe_condition.py`)와 대조한다(UI3).

편집기는 백엔드가 받는 꼴만 지어야 하고(짓은 글을 백엔드가 같은 뜻으로 읽는다), 읽은 식을 다시 지어도 뜻이 변하지 않아야 한다. 편집기가 못 짓는 식은 `null` 로
돌려줘 화면이 `Expression` 글칸에 그대로 두게 한다 - 그 "못 읽는 식" 의 목록도 여기서 잠근다(조용히 늘면 사용자가 쓰던 식이 편집기에서 사라진다).
`TEXT_COND_RE` 는 EdgeEditor.jsx 에 남아 있고 그 대조는 test_condition_grammar_parity.py 의 몫이다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from backend.executor.output_parser import enum_values
from backend.safe_condition import eval_condition, is_text_condition, parse_condition

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "lib" / "conditionBuilder.js"
TEXT = "@text"

# (subject, op, value) -> 지은 글에 대한 백엔드 판정 (field, op, literal)
DRAFTS_OK = [
    ((TEXT, "contains", "LGTM"), ("text", "contains", "LGTM")),
    ((TEXT, "not contains", "LGTM"), ("text", "not contains", "LGTM")),
    ((TEXT, "contains", "looks good to me"), ("text", "contains", "looks good to me")),
    ((TEXT, "contains", "it's ok"), ("text", "contains", "it's ok")),              # 작은따옴표를 품으면 큰따옴표로 감싼다
    ((TEXT, "contains", 'say "hi"'), ("text", "contains", 'say "hi"')),
    ((TEXT, "contains", " "), ("text", "contains", " ")),                          # 공백 하나도 표지다 - 비었다고 보지 않는다
    (("verdict", "!=", "pass"), ("verdict", "!=", "pass")),
    (("verdict", "==", "pass"), ("verdict", "==", "pass")),
    (("verdict", "==", "  pass  "), ("verdict", "==", "pass")),                    # 글 값은 앞뒤 공백을 걷는다
    (("score", "==", "5"), ("score", "==", 5)),
    (("score", "!=", "0"), ("score", "!=", 0)),
    (("x", "==", "1.5"), ("x", "==", 1.5)),
    (("x", "==", "-3"), ("x", "==", -3)),
    (("ok", "==", "true"), ("ok", "==", True)),
    (("ok", "!=", "false"), ("ok", "!=", False)),
    (("x", "==", "null"), ("x", "==", None)),
    (("x", "==", "'5'"), ("x", "==", "5")),                                        # 따옴표로 감싸 치면 숫자처럼 보여도 글이다
    (("x", "==", '"5"'), ("x", "==", "5")),
    (("x", "==", "TRUE"), ("x", "==", "TRUE")),                                    # 대소문자가 다르면 글이다
    (("x", "==", "it's"), ("x", "==", "it's")),
    (("x", "==", "''"), ("x", "==", "")),
    (("meta.ok", "==", "true"), ("meta.ok", "==", True)),                          # 하위 칸 경로
    (("text", "==", "LGTM"), ("text", "==", "LGTM")),                              # 실제 JSON 칸 이름이 text 여도 원문 술어와 섞이지 않는다
]
DRAFTS_BAD = [
    ((TEXT, "contains", ""), "empty"),
    (("verdict", "==", "   "), "empty"),
    ((TEXT, "contains", "a'b\"c"), "quotes"),
    (("x", "==", "a'b\"c"), "quotes"),
    (("my-field", "==", "x"), "field"),
    (("", "==", "x"), "field"),
    (("1abc", "==", "x"), "field"),
    ((TEXT, "==", "x"), "op"),
    (("verdict", "contains", "x"), "op"),
    (("verdict", "~", "x"), "op"),
]

EXPRS = [
    "text contains 'LGTM'",
    "text not contains 'LGTM'",
    "  text   not   contains   'LGTM'  ",
    'text contains "looks good to me"',
    "output.verdict != 'pass'",
    'output.verdict != "pass"',
    "output.score == 0",
    "output.score != 12",
    "output.score == 1.5",
    "output.score == -2",
    "output.ok == true",
    "output.ok == True",
    "output.ok != FALSE",
    "output.x == null",
    "output.x == '5'",
    "output.x == 'true'",
    "output.x == ''",
    "output.x == ' a '",
    "output.x == 'it's'",
    "output.meta.ok == true",
    "output.text == 'LGTM'",
    "output.verdict==\"pass\"",
    # 못 읽는 식 - 백엔드가 거절하는 것
    "text contains ''",
    "text contains LGTM",
    "text notcontains 'LGTM'",
    "text matches /LGTM/",
    "text == 'LGTM'",
    "body contains 'LGTM'",
    "output.my-field == 1",
    "output.x = 1",
    "output.x == pass",
    "__import__('os')",
    "",
    # 못 읽는 식 - 백엔드는 받지만 편집기는 짓지 못해 Expression 에 남는 것(조용히 늘면 안 된다)
    "output.x == 1e3",
    "output.x == +5",
    "output.x == 'a'b\"c'",
]
# 백엔드는 받는데 편집기가 읽지 않는 식 - 이 목록이 사용자 식이 편집기에서 사라질 수 있는 전부다
EDITOR_SKIPS_BACKEND_VALID = {"output.x == 1e3", "output.x == +5", "output.x == 'a'b\"c'"}

# 칸을 바꿀 때 저장된 조건을 어떻게 하는가 - set(지은 글을 올린다) · clear(값을 비웠다: 조건을 쓰지 않는다) · hold(못 짓는 초안: 저장된 조건을 건드리지 않는다)
# 리뷰(P2)가 짚은 예: 승인 표지를 `it's "approved"` 로 바꾸면 따옴표 오류 한 줄을 남기고 엣지의 가드가 작업본에서 사라졌다.
OUTCOMES = [
    ((TEXT, "contains", "LGTM"), "set"),
    (("verdict", "!=", "pass"), "set"),
    ((TEXT, "contains", ""), "clear"),
    (("verdict", "==", "   "), "clear"),
    ((TEXT, "contains", 'it\'s "approved"'), "hold"),
    (("x", "==", "a'b\"c"), "hold"),
    (("my-field", "==", "x"), "hold"),
    (("verdict", "~", "x"), "hold"),
    ((TEXT, "==", "x"), "hold"),
]
QUOTES_PROBLEM = "A value cannot contain both kinds of quote mark"

# 열거 칸 - 설명이 `a|b` 꼴이면 값은 그 중에서 고른다. 백엔드의 열거는 문자열이고 출력 파서와 JSON Schema 가 그 칸을 문자열로만 받는다.
# 숫자 · 불리언 · null 처럼 읽히는 선택지(`1` `true` `null` `-3` `2.5`)가 함정이다(리뷰 P2).
ENUM_SCHEMA = {"status": "1|2", "flag": "true|false", "kind": "null|present", "score": "-3|2.5|x", "verdict": "pass|fail", "word": "True|False"}
ENUM_PICKS = [(field, op, choice) for field, hint in ENUM_SCHEMA.items() for choice in enum_values(hint) for op in ("==", "!=")]
NUMBER_BOOLEAN_NULL_LOOKING = {"1", "2", "true", "false", "null", "-3", "2.5"}      # 따옴표 없이 지으면 글이 아닌 리터럴이 되는 선택지

SCENARIO = r"""
import { pathToFileURL } from 'node:url'
import fs from 'node:fs'
const m = await import(pathToFileURL(process.argv[2]).href)
const cases = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'))
const out = {}
out.drafts = cases.drafts.map(([subject, op, value]) => m.buildCondition({ subject, op, value }))
out.exprs = cases.exprs.map((expr) => {
  const parsed = m.parseCondition(expr)
  return { parsed, rebuilt: parsed ? m.buildCondition(parsed) : null }
})
out.noInput = [m.buildCondition(), m.buildCondition({}), m.parseCondition(undefined), m.parseCondition(42)]
out.ops = [m.opForKind('contains', false), m.opForKind('not contains', false), m.opForKind('==', true), m.opForKind('!=', true)]
const schema = { verdict: 'pass|fail', issues: 'list', 'bad-name': 'x', note: 'free text' }
out.usable = m.usableFields(schema)
out.usableOdd = [m.usableFields(null), m.usableFields([1, 2]), m.usableFields('x')]
out.optsProse = m.subjectOptions({ srcIsJson: false, schema, current: null })
out.optsJson = m.subjectOptions({ srcIsJson: true, schema, current: null })
out.optsCurrent = m.subjectOptions({ srcIsJson: true, schema, current: 'meta.ok' })
out.optsJsonKnown = m.subjectOptions({ srcIsJson: true, schema, current: 'verdict' })
out.defaults = [m.defaultDraft({ srcIsJson: false, schema }), m.defaultDraft({ srcIsJson: true, schema }), m.defaultDraft({ srcIsJson: true, schema: {} })]
out.choices = [m.valueChoices(schema, 'verdict'), m.valueChoices(schema, 'note'), m.valueChoices(schema, m.TEXT_SUBJECT), m.valueChoices(null, 'verdict')]
out.consts = [m.TEXT_SUBJECT, m.TEXT_OPS, m.JSON_OPS, m.OP_LABEL]
// 줄 편집기가 칸을 바꿀 때 저장된 조건을 어떻게 하는가(set · clear · hold)
out.outcomes = cases.outcomes.map(([subject, op, value]) => m.draftOutcome({ subject, op, value }))
out.outcomeNoInput = [m.draftOutcome(), m.draftOutcome({})]
// 열거 칸(`pass|fail` 꼴 설명)의 선택지 - 값 칸의 글(enumValue)로 지은 조건과, 따옴표 없이 그대로 지은 조건(예전 동작)
out.enumChoices = cases.enumSchema ? Object.fromEntries(Object.keys(cases.enumSchema).map((k) => [k, m.valueChoices(cases.enumSchema, k)])) : {}
out.enumValues = cases.enumPicks.map(([, , choice]) => m.enumValue(choice))
out.enumBuilt = cases.enumPicks.map(([subject, op, choice]) => m.buildCondition({ subject, op, value: m.enumValue(choice) }))
out.enumRaw = cases.enumPicks.map(([subject, op, choice]) => m.buildCondition({ subject, op, value: choice }))
out.enumRead = out.enumBuilt.map((b) => m.parseCondition(b.condition))
out.legacy = m.parseCondition('output.status == 1')
process.stdout.write(JSON.stringify(out))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 - 프런트 판정은 node 로 부른다")
    return node


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    node = _node()
    work = tmp_path_factory.mktemp("condition-builder")
    runner = work / "scenario.mjs"
    runner.write_text(SCENARIO, encoding="utf-8")
    cases = work / "cases.json"
    cases.write_text(json.dumps({
        "drafts": [d for d, _ in DRAFTS_OK] + [d for d, _ in DRAFTS_BAD], "exprs": EXPRS,
        "outcomes": [d for d, _ in OUTCOMES], "enumSchema": ENUM_SCHEMA, "enumPicks": ENUM_PICKS,
    }), encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(MODULE), str(cases)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_every_built_condition_is_read_back_by_the_backend_the_same_way(result):
    for (draft, expected), out in zip(DRAFTS_OK, result["drafts"]):
        assert out["ok"] is True, (draft, out)
        parsed = parse_condition(out["condition"])
        assert parsed == expected, (draft, out["condition"], parsed)


def test_a_text_draft_builds_a_text_predicate_and_a_field_draft_does_not(result):
    for (draft, _), out in zip(DRAFTS_OK, result["drafts"]):
        assert is_text_condition(out["condition"]) is (draft[0] == TEXT), (draft, out["condition"])


def test_drafts_the_editor_cannot_build_say_why_and_write_nothing(result):
    outs = result["drafts"][len(DRAFTS_OK):]
    assert [o.get("reason") for o in outs] == [reason for _, reason in DRAFTS_BAD]
    assert all(o["ok"] is False and "condition" not in o for o in outs)


def test_a_missing_draft_is_incomplete_not_an_exception(result):
    assert [o["ok"] for o in result["noInput"][:2]] == [False, False]
    assert result["noInput"][2:] == [None, None]


def test_what_the_editor_reads_it_rebuilds_with_the_same_meaning(result):
    for expr, out in zip(EXPRS, result["exprs"]):
        if out["parsed"] is None:
            continue
        assert out["rebuilt"]["ok"] is True, (expr, out)
        assert parse_condition(out["rebuilt"]["condition"]) == parse_condition(expr), (expr, out)


def test_an_expression_the_backend_rejects_is_not_read(result):
    for expr, out in zip(EXPRS, result["exprs"]):
        if parse_condition(expr) is None:
            assert out["parsed"] is None, expr


def test_the_expressions_the_editor_skips_are_exactly_the_known_ones(result):
    skipped = {expr for expr, out in zip(EXPRS, result["exprs"]) if out["parsed"] is None and parse_condition(expr) is not None}
    assert skipped == EDITOR_SKIPS_BACKEND_VALID


def test_values_read_back_show_as_typed(result):
    by = dict(zip(EXPRS, (o["parsed"] for o in result["exprs"])))
    assert by["text contains 'LGTM'"] == {"subject": TEXT, "op": "contains", "value": "LGTM"}
    assert by["  text   not   contains   'LGTM'  "]["op"] == "not contains"
    assert by["output.verdict != 'pass'"] == {"subject": "verdict", "op": "!=", "value": "pass"}
    assert by["output.score == 0"]["value"] == "0"
    assert by["output.ok == True"]["value"] == "true"                    # 백엔드가 대소문자를 가리지 않는 낱말은 소문자로 보인다
    assert by["output.x == '5'"]["value"] == "'5'"                       # 숫자처럼 읽히는 글은 따옴표와 함께 - 다시 지어도 글이다
    assert by["output.x == 'true'"]["value"] == "'true'"
    assert by["output.x == ''"]["value"] == "''"
    assert by["output.x == ' a '"]["value"] == "' a '"
    assert by["output.x == 'it's'"]["value"] == "it's"
    assert by["output.text == 'LGTM'"]["subject"] == "text"              # JSON 칸 text 는 원문 술어(@text)와 다르다
    assert by["output.meta.ok == true"]["subject"] == "meta.ok"


def test_switching_between_text_and_field_keeps_the_direction(result):
    assert result["ops"] == ["==", "!=", "contains", "not contains"]


def test_the_first_choices_are_the_output_then_the_usable_fields(result):
    assert result["usable"] == ["verdict", "issues", "note"]             # `bad-name` 은 문법의 칸 경로가 될 수 없다
    assert result["usableOdd"] == [[], [], []]
    assert result["optsProse"] == [{"value": TEXT, "label": "Output"}]
    assert [o["value"] for o in result["optsJson"]] == [TEXT, "verdict", "issues", "note"]
    assert [o["value"] for o in result["optsCurrent"]][-1] == "meta.ok"   # 손으로 쓴 경로는 덧붙여 보인다
    assert [o["value"] for o in result["optsJsonKnown"]] == [TEXT, "verdict", "issues", "note"]


def test_a_new_condition_starts_on_the_first_field_of_a_json_output(result):
    assert result["defaults"] == [
        {"subject": TEXT, "op": "contains", "value": ""},
        {"subject": "verdict", "op": "==", "value": ""},
        {"subject": TEXT, "op": "contains", "value": ""},
    ]


def test_an_enum_description_turns_the_value_into_a_choice(result):
    assert result["choices"] == [["pass", "fail"], None, None, None]


def test_the_constants_are_stable(result):
    subject, text_ops, json_ops, labels = result["consts"]
    assert subject == TEXT and text_ops == ["contains", "not contains"] and json_ops == ["==", "!="]
    assert labels == {"contains": "contains", "not contains": "does not contain", "==": "is", "!=": "is not"}


# ── 못 짓는 초안은 저장된 조건을 건드리지 않는다(리뷰 P2) ────────────────────────────────────────────────────────────
def test_only_an_explicitly_emptied_value_clears_a_condition(result):
    """set 은 지은 글을 올리고, clear 는 값을 비웠을 때만 조건을 지우며(분기는 늘 돈다), hold 는 아무것도 올리지 않고 까닭을 말한다."""
    assert [o["action"] for o in result["outcomes"]] == [action for _, action in OUTCOMES]
    for (draft, action), out in zip(OUTCOMES, result["outcomes"]):
        if action == "set":
            assert out["condition"] and out["problem"] == "", (draft, out)
        elif action == "clear":
            assert "condition" not in out and out["problem"] == "", (draft, out)
        else:
            assert "condition" not in out and out["problem"], (draft, out)             # 못 짓는 초안은 지울 글도 올릴 글도 없고 까닭만 있다


def test_a_held_draft_says_why_in_words(result):
    held = {tuple(draft): out for (draft, action), out in zip(OUTCOMES, result["outcomes"]) if action == "hold"}
    assert held[(TEXT, "contains", 'it\'s "approved"')]["problem"] == QUOTES_PROBLEM
    assert held[("my-field", "==", "x")]["problem"] == "Field names use letters, digits and underscores"
    assert held[("verdict", "~", "x")]["problem"] == "Choose how to compare"


def test_a_missing_draft_holds_instead_of_clearing(result):
    """초안이 없으면 지을 수 없다 - 지우는 쪽이 아니라 붙드는 쪽으로 떨어진다."""
    assert [o["action"] for o in result["outcomeNoInput"]] == ["hold", "hold"]
    assert all(o["problem"] and "condition" not in o for o in result["outcomeNoInput"])


# ── 열거 선택지는 글 리터럴이다(리뷰 P2) ──────────────────────────────────────────────────────────────────────────────
def test_the_editor_offers_the_alternatives_the_backend_accepts(result):
    for field, hint in ENUM_SCHEMA.items():
        assert result["enumChoices"][field] == enum_values(hint), field


def test_a_picked_choice_builds_a_string_literal_the_backend_matches(result):
    """맞는 답(문자열)이 `==` 에서는 같고 `!=` 에서는 다르며, 다른 선택지는 그 반대다 - 숫자 · 불리언 · null 처럼 읽히는 선택지도 마찬가지다."""
    assert len(ENUM_PICKS) == 2 * sum(len(enum_values(h)) for h in ENUM_SCHEMA.values())
    for (field, op, choice), built in zip(ENUM_PICKS, result["enumBuilt"]):
        assert built["ok"] is True, (field, op, choice, built)
        cond = built["condition"]
        parsed = parse_condition(cond)
        assert parsed == (field, op, choice) and isinstance(parsed[2], str), (cond, parsed)         # 리터럴이 문자열 그대로다
        assert eval_condition(cond, {field: choice}) is (op == "=="), (cond, "right answer")
        for other in enum_values(ENUM_SCHEMA[field]):
            if other != choice:
                assert eval_condition(cond, {field: other}) is (op == "!="), (cond, other)


def test_without_the_enum_rule_a_number_like_choice_never_matches_its_own_answer(result):
    """음성 대조 - 따옴표 없이 값을 그대로 넘기면(예전 동작) `output.status == 1` 이 되어 문자열 "1" 과 영영 같지 않다. 위 시험의 이빨이다."""
    wrong = set()
    for (field, op, choice), raw in zip(ENUM_PICKS, result["enumRaw"]):
        if eval_condition(raw["condition"], {field: choice}) is not (op == "=="):
            wrong.add(choice)
    assert wrong == NUMBER_BOOLEAN_NULL_LOOKING                    # 글로 읽히는 선택지(pass · present · x · True)는 어긋나지 않는다


def test_a_picked_choice_reads_back_as_the_same_choice(result):
    """저장된 식을 다시 읽으면 값 칸에 들어가는 글이 선택지의 글과 같다 - 화면의 선택 상자가 그 선택지를 고른 채로 보인다."""
    for (field, op, _), value, read in zip(ENUM_PICKS, result["enumValues"], result["enumRead"]):
        assert read == {"subject": field, "op": op, "value": value}, (field, op, value, read)


def test_choices_that_read_as_other_literals_carry_quotes_and_plain_words_do_not(result):
    by = {c: v for (_, _, c), v in zip(ENUM_PICKS, result["enumValues"])}
    assert by["1"] == "'1'" and by["true"] == "'true'" and by["null"] == "'null'" and by["-3"] == "'-3'" and by["2.5"] == "'2.5'"
    assert by["True"] == "'True'"                                   # 대소문자가 달라도 낱말로 읽힐 수 있어 따옴표와 함께다
    assert by["pass"] == "pass" and by["x"] == "x" and by["present"] == "present"


def test_an_unquoted_legacy_literal_is_not_one_of_the_choices(result):
    """따옴표 없는 `output.status == 1` 은 숫자다. 값 칸에는 `1` 로 읽히지만 선택지의 글(`'1'`)과 달라서, 화면이 덧붙여 보여 선택지와 섞이지 않는다."""
    assert result["legacy"]["value"] == "1"
    assert "1" not in result["enumValues"] and "'1'" in result["enumValues"]
