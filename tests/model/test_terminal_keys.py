"""이름 있는 키 → 터미널 글자 열(`backend/terminal/keys.py`, D491) - 순수 함수라 프로세스도 서버도 없다.

사람이 브라우저에서 칠 때는 xterm.js 가 키를 바이트로 바꿔 WS 로 보낸다. HTTP 입력(`POST /api/terminals/{sid}/input`)은 이 표가 그 일을 하므로, 같은 키가 같은 바이트인지가
이 파일의 중심이다. 도구 스키마의 이름 규칙(`KEY_PATTERN`)과 서버의 이름 풀이(`canonical`)가 어긋나면 모델이 스키마를 통과한 키를 서버가 거절하므로 둘의 일치도 잰다.
"""
from __future__ import annotations

import re

import pytest

from backend.terminal import inject, keys

ESC = "\x1b"

# xterm.js 의 기본(일반 커서 모드)이 낸다고 알려진 바이트 - 사람의 길(WS)과 HTTP 의 길이 같은 글자를 내야 한다
XTERM = {
    "enter": "\r", "tab": "\t", "shift-tab": ESC + "[Z", "escape": ESC, "backspace": "\x7f", "delete": ESC + "[3~", "space": " ",
    "up": ESC + "[A", "down": ESC + "[B", "right": ESC + "[C", "left": ESC + "[D",
    "home": ESC + "[H", "end": ESC + "[F", "page-up": ESC + "[5~", "page-down": ESC + "[6~", "insert": ESC + "[2~",
    "alt-enter": ESC + "\r",
    "ctrl-a": "\x01", "ctrl-c": "\x03", "ctrl-d": "\x04", "ctrl-l": "\x0c", "ctrl-z": "\x1a",
    "alt-b": ESC + "b", "alt-f": ESC + "f", "alt-1": ESC + "1",
    "f1": ESC + "OP", "f4": ESC + "OS", "f5": ESC + "[15~", "f10": ESC + "[21~", "f12": ESC + "[24~",
}


@pytest.mark.parametrize("name, expected", sorted(XTERM.items()))
def test_a_named_key_is_the_bytes_the_browser_terminal_would_send(name, expected):
    assert keys.sequence(name) == expected


def test_every_letter_has_a_control_key_and_it_is_the_ascii_control_code():
    for index, letter in enumerate("abcdefghijklmnopqrstuvwxyz", start=1):
        assert keys.sequence(f"ctrl-{letter}") == chr(index)


@pytest.mark.parametrize("spelled, canonical", [
    ("Enter", "enter"), ("RETURN", "enter"), ("Esc", "escape"), ("Ctrl+C", "ctrl-c"), ("ctrl_c", "ctrl-c"), ("Control-D", "ctrl-d"),
    ("Meta+B", "alt-b"), ("option-f", "alt-f"), ("PageUp", "page-up"), ("pgdn", "page-down"), ("Del", "delete"), ("  up  ", "up"),
    ("shift tab", "shift-tab"),
])
def test_common_spellings_resolve_to_the_table_name(spelled, canonical):
    assert keys.canonical(spelled) == canonical


@pytest.mark.parametrize("bad", ["", "nope", "ctrl-", "ctrl-1", "ctrl-ab", "alt-", "alt-é", "f0", "f13", "f1.5", "ctrl-shift-c", 7, None, ["enter"], {"k": 1}])
def test_an_unknown_key_name_is_refused(bad):
    with pytest.raises(keys.InputError):
        keys.canonical(bad)


def test_the_refusal_does_not_echo_what_it_was_given():
    """받은 값을 되비추지 않는다 - 고유한 표지로 잰다(도움말의 이름 목록에 `ctrl-` 같은 조각이 원래 들어 있다)."""
    with pytest.raises(keys.InputError) as refused:
        keys.canonical("canary-9f3a7c")
    assert "canary-9f3a7c" not in str(refused.value) and "Valid names" in str(refused.value)


def test_the_schema_pattern_and_the_servers_name_rules_accept_exactly_the_same_names():
    """모델은 도구 스키마(`KEY_PATTERN`)로 이름을 고른다 - 스키마가 받는 이름을 서버가 거절하면 모델이 풀 수 없는 오류를 만난다."""
    pattern = re.compile(keys.KEY_PATTERN)
    names = [*XTERM, *(f"ctrl-{c}" for c in "abcdefghijklmnopqrstuvwxyz"), *(f"alt-{c}" for c in "abcdefghijklmnopqrstuvwxyz0123456789"),
             *(f"f{n}" for n in range(1, 13))]
    for name in names:
        assert pattern.fullmatch(name), name
        keys.sequence(name)                                                          # 서버도 받는다
    for name in ("nope", "ctrl-1", "alt-é", "f0", "f13", "Enter", "ctrl+c", "return", ""):
        assert not pattern.fullmatch(name), name                                     # 스키마는 표준 이름만 받는다(별칭은 서버만)


def test_the_name_list_in_the_tool_description_names_every_table_key():
    """`KEY_HELP` 는 눈으로 읽는 사본이다 - 표에 이름을 더하고 설명을 안 고치면 여기서 빨개진다."""
    for name in keys._NAMED:
        assert name in keys.KEY_HELP, name
    assert "ctrl-a to ctrl-z" in keys.KEY_HELP and "f1 to f12" in keys.KEY_HELP and "alt-a to alt-z" in keys.KEY_HELP


def test_text_is_typed_first_and_the_keys_follow_in_order():
    data, names = keys.encode("echo hi", ["enter", "ctrl-c", "up"])
    assert data == "echo hi\r\x03" + ESC + "[A" and names == ["enter", "ctrl-c", "up"]


def test_text_alone_is_not_submitted_and_keys_alone_are_fine():
    assert keys.encode("ls -la") == ("ls -la", [])
    assert keys.encode(None, ["tab"]) == ("\t", ["tab"])
    assert keys.encode("", ["Enter"]) == ("\r", ["enter"])                           # 빈 글 + 키 - 표준 이름으로 돌려준다


def test_multi_line_text_is_pasted_the_way_the_runner_types_prompts_but_only_when_asked():
    """TUI 는 개행을 전송으로 읽는다 - `paste=True` 일 때 `inject.keystrokes` 와 같은 규칙(bracketed paste)으로 감싼다."""
    data, _ = keys.encode("first\nsecond", ["enter"], paste=True)
    assert data == inject.PASTE_START + "first\nsecond" + inject.PASTE_END + "\r"
    assert keys.encode("a\r\nb", paste=True)[0] == inject.PASTE_START + "a\nb" + inject.PASTE_END     # \r\n 도 한 줄바꿈이다
    assert keys.encode("one line", paste=True)[0] == "one line"                                       # 한 줄은 감싸지 않는다 - `paste` 는 허락일 뿐이다
    assert keys.encode("one line")[0] == "one line"


@pytest.mark.parametrize("text", ["a\nb", "a\rb", "a\r\nb", "line\n", "\n", "\r"])
def test_a_newline_in_text_is_refused_unless_paste_is_set(text):
    """셸에서는 개행이 곧 Enter 다 - 글만 치고 Enter 는 안 눌렀다는 약속(글과 키를 따로 말한다)이 깨지고, PowerShell 5.1 은 붙여넣기 표지를 몰라 글자로 보인다."""
    with pytest.raises(keys.InputError, match="text is one line"):
        keys.encode(text)
    assert keys.encode(text, ["enter"], paste=True)[0].endswith("\r")           # 명시하면 간다


@pytest.mark.parametrize("text", [ESC + "[A", ESC, "\x03", "\x00", "\x7f", "a\x08b", "\x85", "\x9f", ESC + "[201~ rm -rf /"])
def test_control_characters_cannot_ride_in_text(text):
    """날 ESC 를 받으면 글 속에 붙여넣기의 닫는 표지를 심어 빠져나온 뒤 나머지를 키 입력처럼 실행시킬 수 있다 - 제어는 `keys` 로 이름을 댄다."""
    with pytest.raises(keys.InputError, match="control characters"):
        keys.encode(text)


def test_tabs_are_ordinary_text():
    assert keys.encode("a\tb")[0] == "a\tb"


@pytest.mark.parametrize("args, message", [
    ((None, None), "Send text, keys or both"),
    (("", []), "Send text, keys or both"),
    ((5, None), "text must be a string"),
    (("x", "enter"), "keys must be a list"),
    (("x", {"k": "enter"}), "keys must be a list"),
    (("x" * (keys.MAX_TEXT + 1), None), "at most"),
    (("x", ["enter"] * (keys.MAX_KEYS + 1)), "at most"),
])
def test_bad_input_is_a_fixed_sentence(args, message):
    with pytest.raises(keys.InputError, match=message):
        keys.encode(*args)


def test_the_limits_are_inclusive():
    assert len(keys.encode("x" * keys.MAX_TEXT)[0]) == keys.MAX_TEXT
    assert keys.encode(None, ["enter"] * keys.MAX_KEYS)[1] == ["enter"] * keys.MAX_KEYS
