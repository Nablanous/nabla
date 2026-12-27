"""출력 파서의 경계 사례 두 가지 (E-24).

  - JSON 앞 산문에 짝 없는 `{` 가 하나만 있어도(`if (ok) { return;`) 균형 스캐너가 깊이 0 으로 못 돌아와 None 이었다.
  - 판정 JSON 뒤에 "예시: {...}" 가 붙으면 예시가 판정을 덮어 verdict 가 사라졌다 — 스키마 키를 가진 객체를 우선한다.
"""
from __future__ import annotations

import json

from backend.executor.output_parser import extract_last_json, parse_output

SCHEMA = {"verdict": "pass|fail", "feedback": "str"}


def test_a_stray_open_brace_before_the_json_no_longer_hides_it():
    text = 'In JS write if (ok) { return; then:\n{"verdict": "pass", "feedback": "ok"}'
    assert extract_last_json(text) == {"verdict": "pass", "feedback": "ok"}
    assert parse_output(text, "structured_json", SCHEMA).ok


def test_the_verdict_object_wins_over_a_trailing_example():
    text = '{"verdict": "fail", "feedback": "x"}\nExample of expected output: {"status": "ok"}'
    assert parse_output(text, "structured_json", SCHEMA).value == {"verdict": "fail", "feedback": "x"}
    assert extract_last_json(text) == {"status": "ok"}, "스키마를 모르면 종전대로 마지막 객체"


def test_nested_objects_are_still_read_whole():
    obj = {"verdict": "fail", "feedback": "x", "details": {"a": {"b": 1}}}
    text = "prose { stray\n" + json.dumps(obj)
    assert extract_last_json(text, prefer_keys=list(SCHEMA)) == obj
