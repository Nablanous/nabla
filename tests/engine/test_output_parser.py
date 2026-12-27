"""output_parser JSON 추출 견고성 (Phase 2 리뷰 회귀 방지)."""
from __future__ import annotations

from backend.executor.output_parser import extract_last_json, parse_output


def test_apostrophe_before_json():
    # 산문의 아포스트로피가 뒤 JSON 을 삼키면 안 됨
    assert extract_last_json("I don't know, but here: {\"answer\": \"42\"}") == {"answer": "42"}


def test_stray_double_quote_before_json():
    assert extract_last_json('He said "hello {"b": 2}') == {"b": 2}


def test_code_fence():
    assert extract_last_json('설명입니다.\n```json\n{"x": 1, "y": 2}\n```') == {"x": 1, "y": 2}


def test_nested_and_last_wins():
    txt = '{"first": 1} 중간 설명 {"outer": {"inner": true}}'
    assert extract_last_json(txt) == {"outer": {"inner": True}}


def test_brace_inside_string_not_counted():
    assert extract_last_json('{"note": "값은 {중괄호} 포함", "ok": true}') == {"note": "값은 {중괄호} 포함", "ok": True}


def test_no_json():
    assert extract_last_json("여긴 JSON 이 없다") is None


def test_parse_output_prose():
    p = parse_output("그냥 산문 답", "prose")
    assert p.ok and p.value == "그냥 산문 답"


def test_parse_output_structured_fail():
    p = parse_output("JSON 아님", "structured_json")
    assert not p.ok
