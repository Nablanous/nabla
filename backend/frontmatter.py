"""한 머리 문법 — 파일 첫 줄의 `---` 블록 하나를 YAML 의 엄격한 부분집합으로 읽고 쓴다(K1a 설계 §2.2 · §2.6).

노드 스킬(`skill_store`)과 Del 의 스킬(`platform_skills.parse`)이 같이 쓴다. YAML 의 부분집합이라 Obsidian 이 속성으로 읽고,
라이브러리 없이 읽을 수 있어 휴대 가능한 하네스의 조건을 지킨다. **표준 라이브러리만 import 한다** — 기억 저장소가 이것을
불러도 Del · 스킬 모듈이 딸려 오지 않게(`tests/model/test_frontmatter.py` 가 잰다).

읽기는 예외를 던지지 않는다 — 칸이 되지 못한 줄은 문제 코드로 돌려준다. 쓰기(`render`)는 머리 줄을 끼워 넣을 수 있는 값
(줄바꿈 · 제어 문자)을 `ValueError` 로 거절한다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Mapping, Optional, Sequence

MAX_HEAD_LINES = 64
MAX_VALUE_CHARS = 2000

KEY_RE = re.compile(r"[a-z][a-z0-9_]{0,31}")
# 따옴표 없이 쓰면 YAML 이 다르게 읽는 첫 글자(지시자) — 읽기는 받되 `unsafe_plain` 을 적고, 쓰기는 따옴표를 씌운다
_INDICATORS = frozenset("-?:,[]{}#&*!|>'\"%@`")
# YAML 이 문자열이 아닌 타입으로 읽는 낱말(1.1 의 y · n 포함, 대소문자 무관)과 수 · 날짜 꼴 — 쓰기는 따옴표를 씌운다
_TYPED_WORDS = frozenset({"true", "false", "yes", "no", "on", "off", "y", "n", "null", "~"})
_NUMBER_RE = re.compile(r"[-+]?(?:\d[\d_]*(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?|[-+]?\.(?:inf|nan)|0[xob][0-9a-fA-F_]+",
                        re.IGNORECASE)
_DATE_RE = re.compile(r"\d{4}-\d{1,2}-\d{1,2}")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


@dataclass(frozen=True)
class Doc:
    has_head: bool
    head: dict[str, str]           # 칸이 된 것만, 읽은 순서
    body: str                      # 닫는 줄 뒤 그대로(줄바꿈 정규화만)
    problems: tuple[str, ...]      # §2.2 의 문제 코드 — 순서대로, 한 번씩


def _unsafe_plain(value: str) -> bool:
    """따옴표 없는 값을 YAML(Obsidian)이 글자 그대로의 문자열로 읽지 않는 꼴인가."""
    return (value[:1] in "[{&*!|>%@`#,]}" or value.startswith(("- ", "? ", ": ")) or value in ("-", "?", ":")
            or ": " in value or " #" in value or value.endswith(":"))


def _value(raw: str) -> tuple[Optional[str], Optional[str]]:
    """`key:` 뒤의 글 → (값, 문제). 값이 None 이면 칸이 되지 않는다."""
    if raw.startswith("'"):
        inner = raw[1:-1]
        if len(raw) < 2 or not raw.endswith("'") or "'" in inner.replace("''", ""):
            return None, "bad_line"
        value, problem = inner.replace("''", "'"), None
    elif raw.startswith('"'):
        inner = raw[1:-1]
        if len(raw) < 2 or not raw.endswith('"'):
            return None, "bad_line"
        if "\\" in inner:
            return None, "unsupported_escape"
        if '"' in inner:
            return None, "bad_line"
        value, problem = inner, None
    else:
        value, problem = raw, ("unsafe_plain" if raw and _unsafe_plain(raw) else None)
    if len(value) > MAX_VALUE_CHARS:
        return None, "value_too_long"
    return value, problem


def read(text: str) -> Doc:
    """글 → Doc. 예외 없음 — 머리가 없거나 닫히지 않으면 `has_head=False` 이고 본문은 글 전체다."""
    text = text if isinstance(text, str) else ""
    problems: list[str] = []
    if text.startswith("\ufeff"):
        text = text[1:]
        problems.append("bom")
    if "\r" in text:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        problems.append("crlf")
    lines = text.split("\n")
    # 여는 줄 뒤 64줄 안에 정확히 `---` 인 줄이 있어야 머리다
    close = next((i for i in range(1, min(len(lines), MAX_HEAD_LINES + 2)) if lines[i] == "---"), None)
    if lines[0] != "---" or close is None:
        return Doc(False, {}, text, tuple(problems))
    head: dict[str, str] = {}
    for line in lines[1:close]:
        if not line.strip() or line.startswith("#"):
            continue
        if line[0] in " \t" or line.startswith("- ") or line == "-":
            problems.append("nested_value")
            continue
        key, sep, rest = line.partition(":")
        if not sep or (rest and rest[0] not in " \t"):
            problems.append("bad_line")
            continue
        key = key.rstrip()
        if not KEY_RE.fullmatch(key):
            problems.append("bad_key")
            continue
        value, problem = _value(rest.strip())
        if problem:
            problems.append(problem)
        if value is None:
            continue
        if key in head:
            problems.append("duplicate_key")
        head[key] = value
    return Doc(True, head, "\n".join(lines[close + 1:]), tuple(dict.fromkeys(problems)))


def plain_ok(value: str) -> bool:
    """따옴표 없이 써도 YAML 이 같은 문자열로 읽는가."""
    if not value or value != value.strip() or "\t" in value:
        return False
    if value[0] in _INDICATORS or _unsafe_plain(value):
        return False
    return not (value.lower() in _TYPED_WORDS or _NUMBER_RE.fullmatch(value) or _DATE_RE.match(value))


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def render(head: Mapping[str, str], body: str, *, order: Sequence[str] = ()) -> str:
    """정규형 — `---` · 칸(`order` 의 순서, 나머지는 읽은 순서) · `---` · 본문(끝 줄바꿈 하나). 값의 줄바꿈 · 제어 문자는 ValueError."""
    keys = [k for k in order if k in head] + [k for k in head if k not in order]
    out = ["---"]
    for key in keys:
        value = head[key]
        if not isinstance(key, str) or not KEY_RE.fullmatch(key):
            raise ValueError(f"{key!r} is not a valid header key")
        if not isinstance(value, str):
            raise ValueError(f"{key}: the value must be text")
        if _CONTROL_RE.search(value):
            raise ValueError(f"{key}: a header value cannot hold a line break or a control character")
        if len(value) > MAX_VALUE_CHARS:
            raise ValueError(f"{key}: a header value is limited to {MAX_VALUE_CHARS} characters")
        out.append(f"{key}: {value if plain_ok(value) else _quote(value)}")
    out.append("---")
    rest = body.replace("\r\n", "\n").replace("\r", "\n").rstrip() if isinstance(body, str) else ""
    return "\n".join(out) + "\n" + (rest + "\n" if rest else "")
