"""이름 있는 키 → 터미널이 받는 글자 열 (D491).

`POST /api/terminals/{sid}/input` 의 `text` 와 `keys` 를 PTY 에 쓸 한 덩어리로 바꾼다. 사람이 브라우저에서 칠 때는 xterm.js 가 키를 바이트로 바꿔 WS 로 보내고
(`TerminalView` 의 `term.onData`), HTTP 로 치는 쪽(연결 열쇠 · MCP)은 그 일을 이 표가 한다. 두 길은 같은 `TerminalSession.write` 로 합쳐지므로 같은 키는 같은
바이트여야 한다 - 표는 xterm.js 의 기본(일반 커서 모드)에 맞춘다. 순수 모듈이다(파일 · 프로세스 · 시계 없음) - 다리(`nabla mcp`)도 이름 규칙을 읽으려고 import 한다.

## 글자와 키를 가른다

- `text` 는 **글자만** 받는다. 제어 문자(ESC 포함)는 거절한다 - Ctrl-C 나 화살표는 `keys` 로 이름을 대고 친다. 날 ESC 를 받으면 여러 줄 붙여넣기의 닫는 표지(`ESC [ 201 ~`)를
  글 속에 심어 붙여넣기에서 빠져나온 뒤 나머지를 키 입력처럼 실행시킬 수 있다.
- 글은 **한 줄**이다. 개행(CR · LF)이 든 글은 거절한다 - 셸에서는 개행이 곧 Enter 라 "글만 치고 Enter 는 안 눌렀다" 는 약속이 깨지고, PowerShell 5.1 은 bracketed paste 를 몰라 붙여넣기 표지가
  글자로 보인다(사람의 셸 갈래가 한 줄만 받는 까닭과 같다). 여러 줄을 한 덩어리로 넣어야 하는 TUI 에이전트의 프롬프트는 `paste=True` 로 명시한다: 그때만 `inject.keystrokes` 와 같은 규칙으로 bracketed paste 에 감싼다.
- 글 끝에 Enter 를 붙이지 않는다. 보내려면 `keys` 에 `enter` 를 적는다 - 글과 키를 따로 말하게 해서 "쳤는데 안 보내졌다" 와 "보내졌다" 가 호출에 드러나게 한다.
"""
from __future__ import annotations

import re
from typing import Any, Optional

from backend.terminal import inject

MAX_TEXT = 16_000          # 한 번에 치는 글자 수 상한 - Task 의 본문 상한과 같다
MAX_KEYS = 64              # 한 번에 누르는 키 수 상한


class InputError(ValueError):
    """호출자가 고칠 수 있는 입력 오류 - 문장은 고정 영어이고 받은 값을 되비추지 않는다(라우트가 400 으로 옮긴다)."""


_NAMED = {
    "enter": "\r", "tab": "\t", "shift-tab": "\x1b[Z", "escape": "\x1b", "backspace": "\x7f", "delete": "\x1b[3~",
    "space": " ", "up": "\x1b[A", "down": "\x1b[B", "right": "\x1b[C", "left": "\x1b[D",
    "home": "\x1b[H", "end": "\x1b[F", "page-up": "\x1b[5~", "page-down": "\x1b[6~", "insert": "\x1b[2~",
    "alt-enter": "\x1b\r",      # 여러 TUI 가 줄바꿈으로 읽는다(전송이 아니다)
}
_FUNCTION = {1: "\x1bOP", 2: "\x1bOQ", 3: "\x1bOR", 4: "\x1bOS", 5: "\x1b[15~", 6: "\x1b[17~", 7: "\x1b[18~",
             8: "\x1b[19~", 9: "\x1b[20~", 10: "\x1b[21~", 11: "\x1b[23~", 12: "\x1b[24~"}
_ALIASES = {"return": "enter", "esc": "escape", "del": "delete", "ins": "insert", "pageup": "page-up", "pgup": "page-up",
            "pagedown": "page-down", "pgdn": "page-down", "bksp": "backspace"}
_CTRL = re.compile(r"^ctrl-([a-z])$")
_ALT = re.compile(r"^alt-([a-z0-9])$")
_F = re.compile(r"^f([1-9]|1[0-2])$")

#: 도구 스키마가 쓰는 이름 규칙 - 표와 같은 곳에서 만든다(다리와 서버가 갈라지지 않게). 별칭은 서버만 받는다.
KEY_PATTERN = ("^(?:" + "|".join(sorted(_NAMED, key=lambda n: (-len(n), n))) + "|ctrl-[a-z]|alt-[a-z0-9]|f(?:[1-9]|1[0-2]))$")
#: 도구 설명에 적는 이름 목록 - 눈으로 읽는 사본이다(`test_terminal_keys.py` 가 표와 같은지 잰다)
KEY_HELP = ("enter, tab, shift-tab, escape, backspace, delete, space, up, down, left, right, home, end, page-up, page-down, insert, "
            "alt-enter, ctrl-a to ctrl-z, alt-a to alt-z, alt-0 to alt-9, f1 to f12")


def canonical(name: object) -> str:
    """키 이름 → 표의 이름(소문자 · 하이픈). `Ctrl+C` · `ctrl_c` · `Return` 같은 흔한 꼴을 받는다. 모르는 이름은 `InputError`."""
    if not isinstance(name, str):
        raise InputError("Each key must be a name such as enter or ctrl-c")
    key = re.sub(r"[\s+_]+", "-", name.strip().lower())
    key = re.sub(r"^(?:control|ctl)-", "ctrl-", key)
    key = re.sub(r"^(?:meta|option|opt)-", "alt-", key)
    key = _ALIASES.get(key, key)
    if key in _NAMED or _CTRL.match(key) or _ALT.match(key) or _F.match(key):
        return key
    raise InputError(f"Unknown key name. Valid names: {KEY_HELP}")


def sequence(name: object) -> str:
    """키 이름 → PTY 에 쓸 글자 열."""
    key = canonical(name)
    if key in _NAMED:
        return _NAMED[key]
    if m := _CTRL.match(key):
        return chr(ord(m.group(1)) - 96)
    if m := _ALT.match(key):
        return "\x1b" + m.group(1)
    return _FUNCTION[int(_F.match(key).group(1))]


def _check_text(text: str, paste: bool) -> None:
    if len(text) > MAX_TEXT:
        raise InputError(f"text is at most {MAX_TEXT} characters per request")
    for ch in text:
        code = ord(ch)
        if (code < 0x20 and ch not in "\t\r\n") or code == 0x7F or 0x80 <= code <= 0x9F:
            raise InputError("text cannot contain control characters - press keys such as enter or ctrl-c with keys")
    if not paste and ("\n" in text or "\r" in text):
        raise InputError("text is one line - press enter with keys, or set paste to true to send several lines as one paste")


def encode(text: Optional[str] = None, keys: Any = None, *, paste: bool = False) -> tuple[str, list[str]]:
    """`text` 와 `keys` → (PTY 에 쓸 글자 열, 누른 키의 표준 이름들). 글을 먼저 치고 키를 순서대로 누른다. 둘 다 비면 `InputError`.
    `paste` 가 참일 때만 글에 여러 줄을 넣을 수 있고, 그때는 bracketed paste 로 감싼다."""
    if text is not None and not isinstance(text, str):
        raise InputError("text must be a string")
    if keys is None:
        raw: list[object] = []
    elif isinstance(keys, (list, tuple)):
        raw = list(keys)
    else:
        raise InputError("keys must be a list of key names")
    if len(raw) > MAX_KEYS:
        raise InputError(f"keys holds at most {MAX_KEYS} names per request")
    if not text and not raw:
        raise InputError("Send text, keys or both")
    names = [canonical(k) for k in raw]
    out = ""
    if text:
        _check_text(text, paste)
        out += inject.keystrokes(text, submit=False)
    out += "".join(sequence(n) for n in names)
    return out, names
