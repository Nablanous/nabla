"""조건 문법이 프런트와 백엔드에서 갈리지 않는다 (S6).

`text [not] contains '<표지>'` 는 **두 언어로 두 번 적혀 있다** — 백엔드 `_TEXT_RE`(평가와
저장 가부를 정한다)와 프런트 `TEXT_COND_RE`(경고를 띄울지 말지를 정한다). 둘이 갈리면
"경고가 안 뜨는데 저장은 거절" 또는 그 반대가 되고, 설계가 "첫 hop(인스펙터)과 셋째
hop(validator)이 같은 규칙을 말하는지" 를 S1 검증의 핵심으로 잡은 것이 무너진다.

선례가 둘 있다 — `test_tab_roles.py` 가 `App.jsx` 의 탭 배열을 읽고,
`test_event_consumers.py` 가 러너의 `_emit` 리터럴마다 소비자를 찾는다. 같은 방식으로
JSX 안의 정규식 리터럴을 읽어 같은 코퍼스에 대고 백엔드와 대조한다.
"""
from __future__ import annotations

import re

import pytest

from backend.safe_condition import is_text_condition

from _paths import REPO_ROOT

INSPECTOR = REPO_ROOT / "frontend" / "src" / "components" / "inspector" / "EdgeEditor.jsx"  # D118 R2 — 연결 편집기가 Inspector.jsx 에서 갈라져 나왔다

# 두 문법을 다 담은 코퍼스 — 텍스트 술어로 받아야 하는 것과 받으면 안 되는 것.
CORPUS = [
    "text contains 'LGTM'",
    "text not contains 'LGTM'",
    'text contains "LGTM"',
    "text contains 'looks good to me'",
    "  text   not   contains   'LGTM'  ",
    "text contains LGTM",
    "text contains ''",
    "text contains 'a' ; 'b'",
    "text notcontains 'LGTM'",
    "text matches /LGTM/",
    "text == 'LGTM'",
    "output.text contains 'LGTM'",
    "output.text == 'LGTM'",
    "body contains 'LGTM'",
    "output.verdict != 'pass'",
    "output.score == 0",
    "__import__('os')",
    "",
]


def _frontend_regex() -> re.Pattern[str]:
    """`Inspector.jsx` 의 `TEXT_COND_RE` 리터럴을 꺼내 파이썬 정규식으로 컴파일한다.

    이 부분집합(앵커·`\\s`·비캡처 그룹·부정 문자 클래스)은 두 언어의 문법이 같아서 그대로
    컴파일된다. 안 되면 프런트가 파이썬에 없는 것을 쓰기 시작했다는 뜻이라 그것도 신호다.
    """
    src = INSPECTOR.read_text(encoding="utf-8")
    m = re.search(r"const\s+TEXT_COND_RE\s*=\s*/(.+)/\s*$", src, re.MULTILINE)
    assert m, "Inspector.jsx 에서 TEXT_COND_RE 리터럴을 못 찾았다 — 이름이 바뀌었나?"
    return re.compile(m.group(1))


def test_the_frontend_regex_exists_and_compiles():
    assert _frontend_regex().pattern


@pytest.mark.parametrize("expr", CORPUS)
def test_both_sides_agree_on_what_a_text_predicate_is(expr):
    front = _frontend_regex().match(expr) is not None
    assert front is is_text_condition(expr), (
        f"'{expr}' — 프런트 {front} vs 백엔드 {is_text_condition(expr)}: "
        "Inspector.jsx 의 TEXT_COND_RE 와 safe_condition 의 문법이 갈렸다"
    )


def test_the_frontend_regex_has_no_global_flag():
    """`/…/g` 는 `.test()` 가 lastIndex 상태를 갖게 만들어 호출마다 결과가 뒤집힌다."""
    src = INSPECTOR.read_text(encoding="utf-8")
    m = re.search(r"const\s+TEXT_COND_RE\s*=\s*/.+/(\w*)\s*$", src, re.MULTILINE)
    assert m and "g" not in (m.group(1) or "")
