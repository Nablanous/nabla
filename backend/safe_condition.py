"""안전한 조건식 파서/평가기.

엣지의 `condition`은 오직 다음 두 문법만 지원한다 (eval 금지):

**JSON 필드 참조** — 파싱된 출력 객체의 필드를 본다.

    output.<field>[.<subfield>...] <op> <literal>

- op       : ==  |  !=
- literal  : '작은따옴표 문자열' | "큰따옴표 문자열" | 숫자 | true | false | null

예) output.verdict != 'pass'   # 검증 루프는 fail-closed 로 — D71/D72
    output.score != 0
    output.meta.ok == true

**텍스트 술어(S6)** — 노드가 낸 **원문 텍스트**를 본다. 산문을 내는 검증자로도 "통과할
때까지 돌리기" 를 만들 수 있게 하는 갈래다.

    text [not] contains '<표지>'

예) text not contains 'LGTM'          # 표지가 나올 때까지 돈다
    text contains 'looks good to me'  # 공백이 든 표지도 따옴표 안에서는 그대로

좌변은 `text` 하나뿐이다. `output.` 접두사는 "파싱된 JSON 객체의 필드" 라는 뜻으로 굳어
있어서(`_resolve` 가 dict 를 판다) 산문에 그것을 쓰면 실제 JSON 키 `text` 와 구별할 수 없다.
표지는 **따옴표로 묶인 빈 문자열이 아닌** 문자열만 받는다 — 빈 표지는 `contains` 를 항상 참,
`not contains` 를 항상 거짓으로 만들어 무한 루프 또는 0회 루프를 조용히 만든다. 대소문자는
구별한다(`LGTM` 을 내라고 지시받은 검증자가 `lgtm` 을 냈다면 그것은 지시 불이행이다).

정규식·산술은 넣지 않는다 — 이 모듈의 존재 이유가 임의 코드 평가를 막는 것이다.
"""
from __future__ import annotations

import re
from typing import Any, Optional, Tuple

_COND_RE = re.compile(
    r"""^\s*output\.([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\s*(==|!=)\s*(.+?)\s*$"""
)

TEXT_SUBJECT = "text"
"""텍스트 술어의 유일한 좌변. 평가 객체는 `{TEXT_SUBJECT: <원문 텍스트>}` 다."""

_TEXT_OPS = ("contains", "not contains")

# 표지는 따옴표 안에서 끝나야 한다 — `text contains 'a' ; 'b'` 같은 꼬리표를 거절한다.
_TEXT_RE = re.compile(
    r"""^\s*text\s+(not\s+)?contains\s+(?:'([^']*)'|"([^"]*)")\s*$"""
)


def parse_condition(expr: str) -> Optional[Tuple[str, str, Any]]:
    """조건식을 (field_path, op, literal) 로 파싱. 문법에 안 맞으면 None.

    텍스트 술어는 `(TEXT_SUBJECT, 'contains'|'not contains', <표지 문자열>)` 을 돌려준다.
    평가 객체가 dict 라는 점은 같으므로 `_resolve` 경로가 하나로 유지된다.
    """
    if not isinstance(expr, str):
        return None
    mt = _TEXT_RE.match(expr)
    if mt:
        marker = mt.group(2) if mt.group(2) is not None else mt.group(3)
        if not marker:
            return None  # 빈 표지 — 항상 참/항상 거짓이 되는 무음 사고
        return TEXT_SUBJECT, ("not contains" if mt.group(1) else "contains"), marker
    m = _COND_RE.match(expr)
    if not m:
        return None
    field_path, op, raw = m.group(1), m.group(2), m.group(3).strip()
    literal = _parse_literal(raw)
    if literal is _INVALID:
        return None
    return field_path, op, literal


_INVALID = object()


def _parse_literal(raw: str) -> Any:
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ("'", '"'):
        return raw[1:-1]
    low = raw.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low == "null":
        return None
    try:
        if re.fullmatch(r"-?\d+", raw):
            return int(raw)
        return float(raw)
    except ValueError:
        return _INVALID


def is_valid_condition(expr: str) -> bool:
    return parse_condition(expr) is not None


def is_text_condition(expr: str) -> bool:
    """이 조건이 **원문 텍스트**를 보는가(참) JSON 필드를 보는가(거짓).

    러너(`_loop_should_continue`·`_edge_active`)와 validator 가 평가 대상을 고를 때 쓰는 유일한
    질의다. 세 모듈이 각자 정규식을 들면 문법이 갈린다.

    연산자로 판정한다 — 좌변 이름만 보면 실제 JSON 키가 `text` 인 `output.text == 'x'` 를
    텍스트 술어로 오인한다.
    """
    parsed = parse_condition(expr)
    return parsed is not None and parsed[1] in _TEXT_OPS


def _resolve(output: Any, field_path: str) -> Any:
    cur = output
    for part in field_path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


_MISSING = object()


def eval_condition(expr: str, output: Any) -> bool:
    """조건식을 출력 dict에 대해 평가. 파싱 실패 → False.

    필드 없음은 연산자별로 갈린다: `==` → False, `!=` → True (아래 주석 참조).
    """
    parsed = parse_condition(expr)
    if parsed is None:
        return False
    field_path, op, literal = parsed
    actual = _resolve(output, field_path)
    if op in _TEXT_OPS:
        # 부재·비문자열은 '표지가 없다' 로 읽는다 — `!=` 와 같은 방향이다. 판정을 못 읽었을 때
        # `not contains` 가 참이라야 루프가 계속 돌고, 미검증 산출물이 통과하지 않는다.
        if not isinstance(actual, str):
            return op == "not contains"
        return (literal in actual) if op == "contains" else (literal not in actual)
    if actual is _MISSING:
        # 필드 부재의 뜻은 연산자에 달렸다. `==` 는 '없는 값과 같을 수 없다' 로 False 가
        # 맞다. 그러나 `!=` 까지 False 로 만들면 **판정 자체가 사라졌을 때 루프가 안 돈다** —
        # 검증기가 스키마를 어겨 verdict 를 빠뜨리거나 파서가 다른 객체를 집으면 미검증
        # 산출물이 조용히 통과한다(fail-open). 없는 값은 'pass' 가 아니므로 `!=` 는 참이다.
        return op == "!="
    if op == "==":
        return actual == literal
    return actual != literal
