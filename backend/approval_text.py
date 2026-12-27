"""승인 카드에 싣는 글. 사람은 이 글만 읽고 허락한다.

감사의 거름망(`redact.audit_text`)은 모르는 경로를 만나면 그 줄의 끝까지 지운다. 기록에는 그편이 안전하지만 카드에서는 거꾸로다: `ls C:/logs && rm -rf D:/work` 가
`ls <path>` 로 보여서, 뒤에 붙은 명령을 모르고 허락하게 된다. 여기서는 열쇠의 값과 아는 폴더의 앞부분만 가린다. 가린 자리에는 늘 표지가 남고, 셸이 새로 실행할 글
(다음 명령 · 파이프 · `$(…)`)은 열쇠처럼 생겼어도 가리지 않는다. 가를 수 없으면 보인다. 무엇이 열쇠인지는 `redact` 의 표를 그대로 읽는다.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from backend import redact

HIDDEN = "<redacted>"
_SHELL = re.compile(r"[;|&<>()`\n'\"]|\$\(")            # 값이 끝나거나 셸이 새로 실행하는 자리
_PATH = re.compile(r"[\"']?(?:~|\.{0,2}|[A-Za-z]:)[\\/]")
_WORD = r"[^\s;|&<>()`'\"$]+"
_SCHEMES = frozenset({"bearer", "basic", "token"})
_AUTH = re.compile(rf"(?i)\b(authorization[\"']?[ \t]*[:=][ \t]*(?:{'|'.join(sorted(_SCHEMES))})[ \t]+){_WORD}")
_HOOK = re.compile(rf"(?i)(https?://(?:[\w-]+\.)*(?:web)?hooks?\.[\w.-]+/){_WORD}")       # 주소 자체가 열쇠인 웹훅(Slack · Teams · Zapier)
_LOGIN = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^\s/@]*:[^\s/@]+@")                     # `postgres://아이디:비밀번호@…` 도
_KEY_LINES = re.compile(r"[A-Za-z0-9+/=]{40,}(?:(?:\s|\\[rn])+[A-Za-z0-9+/=]{40,})*")


def _random(word: str) -> bool:
    """글자의 종류가 자주 바뀌는 낱말인가. 만든 열쇠는 그렇고 `Screenshot_20261227-101530_KakaoTalk` 같은 이름은 아니다. 이름까지 가리면 무엇을 지우는지 모른다."""
    kinds = ["a" if c.islower() else "A" if c.isupper() else "0" for c in word if c.isalnum()]
    return bool(kinds) and sum(a != b for a, b in zip(kinds, kinds[1:])) * 5 >= len(kinds) * 2


def _value(m: re.Match[str]) -> str:
    """`token=…` · `--token …` 에서 값 하나만 가린다. 줄을 넘은 것, 경로, 앞 글의 닫는 따옴표에서 시작한 것, 셸 글자가 든 것은 값이 아니다."""
    before, value = m[1], m[2]
    if "\n" in before or before[0] == "/" or value.lower() in _SCHEMES or (_PATH.match(value) and not _random(value)):
        return m[0]
    quote = value[0]
    if quote in "\"'":
        opens = m.string.count(quote, 0, m.start(2)) % 2 == 0
        whole = len(value) > 1 and value[-1] == quote and not _SHELL.search(value[1:-1])
        return f"{before}{quote}{HIDDEN}{quote}" if opens and whole else m[0]
    ends = _SHELL.search(value)
    if ends is None:
        return before + HIDDEN
    return before + HIDDEN + value[ends.start():] if ends.start() else m[0]


def _told(name: str, value: Any, clean: Callable[[str], str]) -> str:
    if value is None or value in ("", [], {}):
        return ""
    if redact._RE_KV_SECRET.search(f"{name}=x") and not isinstance(value, bool):
        return HIDDEN
    if isinstance(value, str):
        return clean(value)
    if isinstance(value, Mapping):
        return "\n".join(f"{key}:\n  {_inside(told)}" if "\n" in told else f"{key}: {told}" for key, told in asked_rows(value, clean))
    if isinstance(value, list):
        rows = [f"- {_inside(told)}" if isinstance(item, (Mapping, list)) else told for item in value if (told := _told(name, item, clean))]
        apart = any("," in row or "\n" in row or row.startswith("- ") for row in rows)
        return ("\n" if apart else ", ").join(rows)
    return json.dumps(value)


def _inside(text: str) -> str:
    return text.replace("\n", "\n  ")


def asked_rows(arguments: Mapping[str, Any], clean: Callable[[str], str]) -> list[list[str]]:
    """앱의 도구에 보내는 것을 사람이 읽을 `[[이름, 값], …]` 로. 묶음은 `이름: 값` 줄로 푼다: JSON 으로 적으면 메일의 본문이 `\\n` 이 박힌 한 줄이 된다.
    이름이 열쇠의 것이면 값을 통째로 가리고, 빈 칸은 뺀다."""
    rows = [[clean(str(name)), _told(str(name), value, clean)] for name, value in arguments.items()]
    return [row for row in rows if row[1]]


def asked_text(text: str, *, data_root: Path, workspace: str | None = None) -> str:
    """허락을 청하는 글 하나. 홈 · 데이터 · 스크래치 · 작업 폴더의 앞부분은 `<home>` 처럼 줄이고 열쇠의 값은 `<redacted>` 로 바꾼다."""
    text = redact._audit_redactor(str(data_root), workspace or None)(text)
    text = redact._RE_PEM.sub(lambda m: _KEY_LINES.sub(HIDDEN, m[0]), text)
    text = _AUTH.sub(rf"\1{HIDDEN}", text)
    text = redact._RE_BEARER.sub(lambda m: m[0] if "\n" in m[0] else f"Bearer {HIDDEN}", text)
    text = redact._RE_CLI_SECRET.sub(_value, redact._RE_KV_SECRET.sub(_value, text))
    text = _HOOK.sub(rf"\1{HIDDEN}", text)
    for pattern in (redact._RE_NCK, redact._RE_NIV, redact._RE_NOSTR, redact._RE_TOKEN_PREFIX, redact._RE_HEX_32):
        text = pattern.sub(HIDDEN, text)
    text = redact._RE_MIXED_32.sub(lambda m: HIDDEN if _random(m[0]) else m[0], text)
    return _LOGIN.sub(lambda m: m[0] if _SHELL.search(m[0]) else f"{m[1]}{HIDDEN}@", text)
