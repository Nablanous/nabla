"""safe_condition 파서/평가기 검증."""
from __future__ import annotations

import pytest

from backend.safe_condition import (
    eval_condition,
    is_text_condition,
    is_valid_condition,
    parse_condition,
)


@pytest.mark.parametrize(
    "expr,ok",
    [
        ("output.verdict == 'fail'", True),
        ("output.verdict != 'pass'", True),
        ("output.score == 0", True),
        ("output.ratio != 1.5", True),
        ("output.meta.ok == true", True),
        ("output.done == false", True),
        ("output.x == null", True),
        ("verdict == 'fail'", False),          # output. 접두사 없음
        ("output.verdict = 'fail'", False),    # = 는 미지원
        ("output.verdict is fail", False),     # is 미지원
        ("__import__('os')", False),
        ("output.a == 'b'; drop", False),
        # ── 텍스트 술어(S6) ──────────────────────────────────────────
        ("text contains 'LGTM'", True),
        ("text not contains 'LGTM'", True),
        ('text contains "LGTM"', True),
        ("text contains 'looks good to me'", True),   # 따옴표 안의 공백
        ("  text   not   contains   'LGTM'  ", True),  # 공백 관대
        ("text contains LGTM", False),                # 따옴표 없음
        ("text contains ''", False),                  # 빈 표지 = 항상 참
        ("text contains 'a' ; 'b'", False),           # 따옴표 밖 꼬리표
        ("text notcontains 'LGTM'", False),
        ("text matches /LGTM/", False),               # 정규식 미지원
        ("text == 'LGTM'", False),                    # output. 없는 등식
        ("output.text contains 'LGTM'", False),       # 접두사 혼용 금지
        ("body contains 'LGTM'", False),              # 좌변은 text 하나
    ],
)
def test_is_valid_condition(expr, ok):
    assert is_valid_condition(expr) is ok


def test_parse_condition_values():
    assert parse_condition("output.verdict == 'fail'") == ("verdict", "==", "fail")
    assert parse_condition("output.n != 3") == ("n", "!=", 3)
    assert parse_condition("output.r == 2.5") == ("r", "==", 2.5)
    assert parse_condition("output.ok == true") == ("ok", "==", True)


def test_eval_condition():
    assert eval_condition("output.verdict == 'fail'", {"verdict": "fail"}) is True
    assert eval_condition("output.verdict == 'fail'", {"verdict": "pass"}) is False
    assert eval_condition("output.verdict != 'pass'", {"verdict": "fail"}) is True
    assert eval_condition("output.meta.ok == true", {"meta": {"ok": True}}) is True
    # 필드 없음 → 보수적으로 False
    assert eval_condition("output.verdict == 'fail'", {}) is False
    # 파싱 실패 → False
    assert eval_condition("garbage", {"verdict": "fail"}) is False


# ── 텍스트 술어(S6) ─────────────────────────────────────────────────

def test_parse_text_predicate():
    assert parse_condition("text contains 'LGTM'") == ("text", "contains", "LGTM")
    assert parse_condition("text not contains 'LGTM'") == ("text", "not contains", "LGTM")
    assert parse_condition('text contains "looks good to me"') == (
        "text", "contains", "looks good to me")


def test_is_text_condition():
    assert is_text_condition("text not contains 'LGTM'") is True
    assert is_text_condition("output.verdict != 'pass'") is False
    # 실제 JSON 키가 text 인 경우는 텍스트 술어가 아니다 — 연산자로 갈린다
    assert is_text_condition("output.text == 'LGTM'") is False
    assert is_text_condition("garbage") is False


def test_eval_text_predicate():
    body = {"text": "review done.\nLGTM — ship it"}
    assert eval_condition("text contains 'LGTM'", body) is True
    assert eval_condition("text not contains 'LGTM'", body) is False
    assert eval_condition("text contains 'ship it'", body) is True
    # 대소문자는 구별한다 — 지시 불이행을 조건이 덮어 주지 않는다
    assert eval_condition("text contains 'lgtm'", body) is False
    # 표지가 없으면 not contains 가 참 = 루프가 계속 돈다
    assert eval_condition("text not contains 'LGTM'", {"text": "still working"}) is True
    # 텍스트 자체가 없거나 문자열이 아니면 '표지가 없다' 와 같게 읽는다(fail-closed)
    assert eval_condition("text not contains 'LGTM'", {}) is True
    assert eval_condition("text contains 'LGTM'", {}) is False
    assert eval_condition("text contains 'LGTM'", {"text": 42}) is False
    assert eval_condition("text not contains 'LGTM'", {"text": 42}) is True
