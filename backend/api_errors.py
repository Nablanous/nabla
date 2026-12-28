"""HTTP · WebSocket 경계의 사용자 오류 문구 정리와 서버 로그 보존(R12).

도메인 검증 예외의 읽기 쉬운 안내 문장은 그대로 통과시키고, 종료 코드 · 예외 클래스명 ·
트레이스백 · OS 오류 번호 · 로컬 절대 경로 같은 기술 원문이 섞인 경우에만 서버 로그에
비밀을 가린 원문을 남긴 뒤 짧은 사람 말 폴백으로 바꾼다.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Optional

from backend import redact

_log = logging.getLogger("nabla.api")

_MAX_SAFE_DETAIL_LEN = 240

_TECHNICAL_PATTERNS = (
    re.compile(r"\bexited with (?:(?:code|status)\s*)?-?\d+\b|\bexited with (?:code|status)\b", re.IGNORECASE),
    re.compile(r"\bexit code\s+-?\d+\b", re.IGNORECASE),
    re.compile(r"\bPID\s*[:=]?\s*\d+\b", re.IGNORECASE),
    re.compile(r"\bSIG[A-Z0-9]+\b"),
    re.compile(r"\bHTTP\s+[45]\d{2}\b|\b(?:last\s+)?status[: ]+[45]\d{2}\b|\([45]\d{2}\)|\bAPI Error\b", re.IGNORECASE),
    re.compile(r"\b(?:Traceback \(most recent call last\)|WinError|Errno)\b"),
    re.compile(r"\[(?:WinError|Errno)\s+-?\d+\]"),
    re.compile(r"\b[A-Z][A-Za-z0-9]*(?:Error|Exception)\b"),
    re.compile(
        r"\bE(?:ACCES|ADDRINUSE|AGAIN|BUSY|CONNREFUSED|CONNRESET|EXIST|INVAL|IO|ISDIR|NOENT|NOMEM|NOTDIR|PERM|PIPE|TIMEDOUT)\b"
    ),
    re.compile(r'File "[^"]+", line \d+|\bline \d+ column \d+\b'),
    re.compile(r"^\s*(?:pty|terminal)\s*:", re.IGNORECASE),
    re.compile(r"\bnot found on PATH\b|\bargv array\b", re.IGNORECASE),
    re.compile(r"(?:^|[\s(\['\"`])(?:[A-Za-z]:[\\/]|\\\\)[^\s)\]'\"`,;:]+"),
    re.compile(r"(?:^|[\s(\['\"`])/+(?:[^\s/)\]'\"`,;:]+|(?=[\s)\]'\"`,;:.!?]|$))"),
    re.compile(r"(?:^|[\s(\['\"`])(?<![:\w\\])[\w.-]+(?:\\[\w.-]+)+(?=$|[\s)\]'\"`,;:.!?])"),
    re.compile(r"(?:^|[\s(\['\"`])\.\.?/[\w./-]+"),
    re.compile(r"(?:^|[\s(\['\"`])(?<![:/\w])(?:[\w.-]+/)+[\w.-]+\.[A-Za-z0-9]{1,8}\b"),
    re.compile(r"(?:^|[\s(\['\"`])(?<![:/\w])[\w.-]+/[\w.-]+/[\w./-]+"),
    re.compile(
        r"(?:^|[\s(\['\"`])(?<![:/\w])(?:[\w.-]*(?:\.[A-Za-z0-9]|[_\d-])[\w.-]*/[\w.-]*[\w-]|[\w.-]+/[\w.-]*(?:\.[A-Za-z0-9]|[_\d-])[\w.-]*[\w-])(?=$|[\s)\]'\"`,;:.!?])"
    ),
    re.compile(
        r"\b(?:open|read|reading|write|writing|create|creating|delete|deleting|remove|removing|access|accessing|find|load|loading|save|saving|stat|mkdir|unlink|rename|copy|move|repair|check|missing|path|file|dir|directory|folder|in|at|from|to|under)\s+['\"`]?[\w.-]+/[\w.-]*[\w-](?=$|[\s)\]'\"`,;:.!?])",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:^|[\s(\['\"`])(?<![:/\w])(?:apps|packages|src|lib|dist|build|var|etc|tmp|opt|home|users|data|cache|logs|worktrees|config|registry|runs|memory|inbox|backend|frontend|runtime|scripts|tests)/[\w.-]*[\w-](?=$|[\s)\]'\"`,;:.!?])",
        re.IGNORECASE,
    ),
    re.compile(r"`[\w.-]+/[\w./-]*[\w-]`"),
)

_RE_AUTH_SCHEME = re.compile(
    r"\b(Bearer|Basic|Digest|Token)\s+[A-Za-z0-9._~+/=-]+",
    re.IGNORECASE,
)
_RE_URL_SENSITIVE_PARAM = re.compile(
    r"([?&](?:x-(?:amz|goog)-(?:signature|security-token|credential|token)|(?:access|refresh|auth|id|session)[_-]?token|api[_-]?key|client[_-]?secret|signature|sig|token|secret|password|passwd|auth|key|session(?:[_-]?id)?|sid)=)[^&#\s'\"<>]+",
    re.IGNORECASE,
)
_MAX_EMBEDDED_JSON_DEPTH = 6
_RE_HAS_ANSI_OR_C1 = re.compile(r"[\x1b\x80-\x9f]")
_RE_ANSI_ESCAPE = re.compile(
    r"(?:\x1b(?:\[[0-9:;<=>?]*[ -/]*[@-~]|[\]PX^_][^\x07\x1b\x9b\x9c]*(?:\x07|\x1b\\|\x9c|(?=\x1b)|(?=\x9b)|\Z)|[ -/]+[0-~]|[@A-OQ-WY\\])|\x9b[0-9:;<=>?]*[ -/]*[@-~]|[\x90\x98\x9d\x9e\x9f][^\x07\x1b\x9b\x9c]*(?:\x07|\x1b\\|\x9c|(?=\x1b)|(?=\x9b)|\Z)|[\x80-\x8f\x91-\x97\x99\x9a\x9c])"
)
_RE_INCOMPLETE_ANSI_SUFFIX = re.compile(
    r"(?:\x1b(?:\[[0-9:;<=>?]*[ -/]*|[\]PX^_][^\x07\x1b\x9b\x9c]*(?:\x1b)?|[ -/]+)?|\x9b[0-9:;<=>?]*[ -/]*|[\x90\x98\x9d\x9e\x9f][^\x07\x1b\x9b\x9c]*(?:\x1b)?)\Z"
)
_RE_ASCII_KEY_ESCAPE = re.compile(
    r"\\{1,2}(?:u00([0-9a-fA-F]{2})|u\{0*([0-9a-fA-F]{1,2})\}|x([0-9a-fA-F]{2}))"
)
_RE_PRINTABLE_ASCII_ESCAPE = re.compile(
    r"\\{1,4}(?:u00([0-9a-fA-F]{2})|u\{0*([0-9a-fA-F]{1,2})\}|x([0-9a-fA-F]{2}))"
)
_RE_STRUCTURAL_ASCII_ESCAPE = re.compile(
    r"\\{1,4}(?:u00(?:22|27|3[ad]|5[bd]|7[bd])|u\{0*(?:22|27|3[ad]|5[bd]|7[bd])\}|x(?:22|27|3[ad]|5[bd]|7[bd]))",
    re.IGNORECASE,
)
_RE_POST_QUOTE_BOUNDARY = re.compile(
    r"(?:\Z|[\s,}\]):;]|\\{1,4}(?:u00(?:20|2c|3a|5d|7d)|u\{0*(?:20|2c|3a|5d|7d)\}|x(?:20|2c|3a|5d|7d)))",
    re.IGNORECASE,
)
_RE_POST_MULTILINE_QUOTE_BOUNDARY = re.compile(
    r"\s*(?:\Z|[\r\n,}\]):;]|\\{1,4}(?:u00(?:2c|3a|5d|7d)|u\{0*(?:2c|3a|5d|7d)\}|x(?:2c|3a|5d|7d)))",
    re.IGNORECASE,
)
# 앞머리를 읽는 갈래는 이름의 첫 글자에서만 시작한다 - 마침표가 길게 이어진 줄(진행 표시)에서 마침표마다 줄 끝까지 다시 읽지 않는다. 앞머리 없는 이름은 마침표 뒤에서도 읽는다(`req.sid`)
_KEY_HEAD = r"(?<![\w.-])[\w.-]*"
_KEY_START = r"(?<![\w-])"
_SENSITIVE_KEY_CORE = (
    rf"(?:{_KEY_HEAD}(?:set-)?cookies?|{_KEY_HEAD}session(?:[_-]?ids?|[_-]?tokens?)?|"
    rf"(?:{_KEY_HEAD}[_-]|{_KEY_START})sid|{_KEY_START}csrf[_-]?tokens?|{_KEY_START}authorization|(?:{_KEY_HEAD}[_-]|{_KEY_START})auth|"
    rf"{_KEY_HEAD}(?:tokens?|secrets?|passwords?|passwd|(?:api|private|signing|access|secret)[_-]?keys?|"
    r"credentials?|signatures?)(?:[_-]?\d+)?)"
)
_RE_SENSITIVE_PENDING_VALUE_END = re.compile(
    rf'(?:\\?["\']{_SENSITIVE_KEY_CORE}\\?["\']|(?<![\w-]){_SENSITIVE_KEY_CORE})\s*[:=]\s*\Z',
    re.IGNORECASE,
)
_RE_SENSITIVE_JSON_CONTAINER_START = re.compile(
    rf'(?:\\?["\']{_SENSITIVE_KEY_CORE}\\?["\']|(?<![\w-]){_SENSITIVE_KEY_CORE})\s*[:=]\s*[\[\{{]',
    re.IGNORECASE,
)
_RE_SENSITIVE_ESCAPED_JSON_SCALAR_START = re.compile(
    rf'\\?["\']{_SENSITIVE_KEY_CORE}\\?["\']\s*[:=]\s*\\["\']',
    re.IGNORECASE,
)


def _is_ascii_key_code(code: int) -> bool:
    return (
        code in (0x2D, 0x2E, 0x5F)
        or (0x30 <= code <= 0x39)
        or (0x41 <= code <= 0x5A)
        or (0x61 <= code <= 0x7A)
    )


def _decode_ascii_key_escapes(value: str) -> str:
    if "\\u" not in value and "\\x" not in value:
        return value

    def _replace(match: re.Match[str]) -> str:
        hex_part = match.group(1) or match.group(2) or match.group(3)
        if not hex_part:
            return match.group(0)
        code = int(hex_part, 16)
        return chr(code) if _is_ascii_key_code(code) else match.group(0)

    return _RE_ASCII_KEY_ESCAPE.sub(_replace, value)


def _decode_printable_ascii_escapes(value: str) -> str:
    if "\\u" not in value and "\\x" not in value:
        return value

    def _replace(match: re.Match[str]) -> str:
        hex_part = match.group(1) or match.group(2) or match.group(3)
        if not hex_part:
            return match.group(0)
        code = int(hex_part, 16)
        return chr(code) if 0x20 <= code <= 0x7E else match.group(0)

    return _RE_PRINTABLE_ASCII_ESCAPE.sub(_replace, value)


def _strip_ansi_escapes(value: str) -> str:
    if not _RE_HAS_ANSI_OR_C1.search(value):
        return value
    # Strip truncated trailing control sequences before and after complete escapes so C1 bodies never leak.
    stripped = _RE_ANSI_ESCAPE.sub("", _RE_INCOMPLETE_ANSI_SUFFIX.sub("", value))
    return _RE_INCOMPLETE_ANSI_SUFFIX.sub("", stripped)


_ESCAPED_STRING_CHAR_MAP = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}
_RE_ESCAPED_STRING_CHAR = re.compile(r'\\(["\\/bfnrt])')


def _decode_escaped_string_body(body: str) -> str:
    # Unescape JSON string backslash sequences without eagerly decoding \uXXXX/\xXX so inner
    # quoted values keep \u0022/\u0027 intact for stage-1/stage-2 redaction.
    return _RE_ESCAPED_STRING_CHAR.sub(lambda m: _ESCAPED_STRING_CHAR_MAP[m.group(1)], body)


def _match_structural_escape_at(text: str, index: int) -> Optional[tuple[str, int]]:
    n = len(text)
    if index >= n or text[index] != "\\":
        return None
    i = index
    slashes = 0
    while i < n and text[i] == "\\" and slashes < 4:
        slashes += 1
        i += 1
    if i >= n:
        return None
    kind = text[i]
    if kind == "x":
        if i + 2 >= n:
            return None
        hex_part = text[i + 1 : i + 3]
        if not all(c in "0123456789abcdefABCDEF" for c in hex_part):
            return None
        code = int(hex_part, 16)
        if not (0x20 <= code <= 0x7E):
            return None
        return (chr(code), i + 3 - index)
    if kind != "u" or i + 1 >= n:
        return None
    if text[i + 1] == "{":
        j = i + 2
        while j < n and text[j] == "0":
            j += 1
        hex_start = j
        while j < n and text[j] in "0123456789abcdefABCDEF" and j - hex_start < 2:
            j += 1
        if j >= n or text[j] != "}" or (j == hex_start and j == i + 2):
            return None
        hex_part = "0" if j == hex_start else text[hex_start:j]
        code = int(hex_part, 16)
        if not (0x20 <= code <= 0x7E):
            return None
        return (chr(code), j + 1 - index)
    if i + 4 >= n or text[i + 1] != "0" or text[i + 2] != "0":
        return None
    hex_part = text[i + 3 : i + 5]
    if not all(c in "0123456789abcdefABCDEF" for c in hex_part):
        return None
    code = int(hex_part, 16)
    if not (0x20 <= code <= 0x7E):
        return None
    return (chr(code), i + 5 - index)


def _scan_literal_quote(
    value: str, start: int, quote_char: str, allow_truncated_to_eof: bool
) -> tuple[int, bool, bool]:
    n = len(value)
    i = start + 1
    has_embedded_escape = False
    eol_idx = -1
    multiline_start = -1
    while i < n:
        ch = value[i]
        if ch in ("\n", "\r"):
            eol_idx = i
            multiline_start = i + 1
            break
        if ch == "\\":
            if i + 1 < n and value[i + 1] in ("\n", "\r"):
                eol_idx = i + 1
                multiline_start = i + 2
                break
            if i + 1 < n and value[i + 1] in (quote_char, "u", "x"):
                has_embedded_escape = True
            i = min(i + 2, n)
            continue
        if ch == quote_char:
            return (i + 1, True, has_embedded_escape)
        i += 1
    if eol_idx < 0:
        return (i, False, has_embedded_escape)
    j = multiline_start
    multi_has_embedded_escape = has_embedded_escape
    while j < n:
        ch = value[j]
        if ch == "\\":
            if j + 1 < n and value[j + 1] in (quote_char, "u", "x"):
                multi_has_embedded_escape = True
            j = min(j + 2, n)
            continue
        if ch == quote_char:
            if _RE_POST_MULTILINE_QUOTE_BOUNDARY.match(value, j + 1):
                return (j + 1, True, multi_has_embedded_escape)
            return (eol_idx, False, has_embedded_escape)
        j += 1
    if allow_truncated_to_eof:
        return (n, False, multi_has_embedded_escape)
    return (eol_idx, False, has_embedded_escape)


def _decode_unquoted_structural_escapes(value: str) -> str:
    if not _RE_STRUCTURAL_ASCII_ESCAPE.search(value):
        return value
    out: list[str] = []
    container_stack: list[tuple[str, bool]] = []
    changed = False

    def _last_char() -> str:
        for idx in range(len(out) - 1, -1, -1):
            piece = out[idx]
            if piece:
                return piece[-1]
        return ""

    def _tail(max_chars: int = 256) -> str:
        chunks: list[str] = []
        total = 0
        for idx in range(len(out) - 1, -1, -1):
            piece = out[idx]
            if not piece:
                continue
            chunks.append(piece)
            total += len(piece)
            if total >= max_chars:
                break
        chunks.reverse()
        joined = "".join(chunks)
        return joined[-max_chars:] if len(joined) > max_chars else joined

    def _append_gap(start: int, end: int) -> None:
        nonlocal changed
        if start >= end:
            return
        gap = value[start:end]
        has_structural = bool(_RE_STRUCTURAL_ASCII_ESCAPE.search(gap))
        if (
            not has_structural
            and "[" not in gap
            and "{" not in gap
            and "]" not in gap
            and "}" not in gap
        ):
            out.append(gap)
            return
        in_structural_quote: Optional[str] = None
        k = start
        while k < end:
            ch = value[k]
            if has_structural and ch == "\\":
                matched = _match_structural_escape_at(value, k)
                if matched is not None and k + matched[1] <= end:
                    m_ch, m_len = matched
                    if m_ch in ("]", "}"):
                        if in_structural_quote is not None:
                            out.append(value[k : k + m_len])
                            k += m_len
                            continue
                        if container_stack and not (
                            container_stack[-1][1] and container_stack[-1][0] == m_ch
                        ):
                            # Never decode \u005d/\u007d into literal ]/} inside a literal container.
                            out.append(value[k : k + m_len])
                            k += m_len
                            continue
                        if container_stack:
                            container_stack.pop()
                    elif m_ch == "[":
                        if in_structural_quote is None:
                            container_stack.append(("]", True))
                    elif m_ch == "{":
                        if in_structural_quote is None:
                            container_stack.append(("}", True))
                    elif m_ch in ('"', "'"):
                        if in_structural_quote == m_ch:
                            in_structural_quote = None
                        elif in_structural_quote is None and container_stack:
                            in_structural_quote = m_ch
                    out.append(m_ch)
                    changed = True
                    k += m_len
                    continue
            if in_structural_quote is None:
                if ch == "[":
                    container_stack.append(("]", False))
                elif ch == "{":
                    container_stack.append(("}", False))
                elif ch in ("]", "}") and container_stack and container_stack[-1][0] == ch:
                    container_stack.pop()
            out.append(ch)
            k += 1

    cursor = 0
    i = 0
    n = len(value)
    while i < n:
        if value[i] == "\\" and i + 1 < n and value[i + 1] == '"':
            start = i
            i += 2
            while i < n:
                ch = value[i]
                if ch in ("\n", "\r"):
                    break
                if ch == "\\":
                    slashes = 1
                    while i + slashes < n and value[i + slashes] == "\\":
                        slashes += 1
                    if i + slashes < n and value[i + slashes] == '"':
                        i += slashes + 1
                        if slashes % 4 == 1:
                            break
                        continue
                    i += slashes
                    continue
                i += 1
            _append_gap(cursor, start)
            out.append(value[start:i])
            cursor = i
            continue
        if value[i] == '"':
            start = i
            _append_gap(cursor, start)
            cursor = start
            allow_eof = bool(_RE_SENSITIVE_PENDING_VALUE_END.search(_tail()))
            end_idx, closed, _has_esc = _scan_literal_quote(value, start, '"', allow_eof)
            if not closed or _RE_POST_QUOTE_BOUNDARY.match(value, end_idx):
                out.append(value[start:end_idx])
                cursor = end_idx
                i = end_idx
                continue
            out.append('"')
            cursor = start + 1
            i = start + 1
            continue
        if value[i] == "'":
            start = i
            _append_gap(cursor, start)
            cursor = start
            last_ch = _last_char()
            if not last_ch or last_ch.isspace() or last_ch in "=:,([{":
                allow_eof = bool(_RE_SENSITIVE_PENDING_VALUE_END.search(_tail()))
                end_idx, closed, has_esc = _scan_literal_quote(value, start, "'", allow_eof)
                valid_close = not closed or bool(_RE_POST_QUOTE_BOUNDARY.match(value, end_idx))
                has_pending_key_in_body = (
                    closed
                    and not allow_eof
                    and has_esc
                    and bool(
                        _RE_SENSITIVE_PENDING_VALUE_END.search(
                            _decode_printable_ascii_escapes(value[start + 1 : end_idx - 1])[-256:]
                        )
                    )
                )
                if valid_close and (allow_eof or container_stack) and not has_pending_key_in_body:
                    out.append(value[start:end_idx])
                    cursor = end_idx
                    i = end_idx
                    continue
            out.append("'")
            cursor = start + 1
            i = start + 1
            continue
        i += 1
    _append_gap(cursor, n)
    if not changed:
        return value
    return "".join(out)


def _redact_embedded_json_strings(value: str, depth: int) -> str:
    if depth >= _MAX_EMBEDDED_JSON_DEPTH or (
        '\\"' not in value and "\\u" not in value and "\\x" not in value
    ):
        return value
    out: list[str] = []
    cursor = 0
    i = 0
    n = len(value)
    while i < n:
        if value[i] == "\\" and i + 1 < n and value[i + 1] == '"':
            # Bare escaped JSON string \"...\" outside an outer double-quoted string.
            start = i
            i += 2
            has_embedded_escape = False
            closed = False
            close_start = n
            while i < n:
                ch = value[i]
                if ch in ("\n", "\r"):
                    break
                if ch == "\\":
                    slashes = 1
                    while i + slashes < n and value[i + slashes] == "\\":
                        slashes += 1
                    if i + slashes < n and value[i + slashes] == '"':
                        if slashes % 4 == 1:
                            closed = True
                            close_start = i
                            i += slashes + 1
                            break
                        has_embedded_escape = True
                        i += slashes + 1
                        continue
                    if i + slashes < n and value[i + slashes] in ("u", "x"):
                        has_embedded_escape = True
                    i += slashes
                    continue
                i += 1
            if not has_embedded_escape:
                continue
            body = value[start + 2 : close_start if closed else i]
            decoded = _decode_escaped_string_body(body)
            redacted_inner = _redact_multiline_text_internal(decoded, depth + 1)
            if redacted_inner == decoded:
                continue
            encoded = json.dumps(
                json.dumps(redacted_inner, ensure_ascii=False), ensure_ascii=False
            )[1:-1]
            out.append(value[cursor:start])
            out.append(encoded if closed else encoded[:-2])
            cursor = i
            continue
        if value[i] == "'":
            start = i
            prev_raw = value[start - 1] if start > 0 else ""
            if start == 0 or prev_raw.isspace() or prev_raw in "=:,([{":
                i, closed, has_embedded_escape = _scan_literal_quote(value, start, "'", False)
                if not has_embedded_escape:
                    continue
                body = value[start + 1 : i - 1 if closed else i]
                decoded_single = body.replace("\\'", "'")
                redacted_inner = _redact_multiline_text_internal(decoded_single, depth + 1)
                if redacted_inner == decoded_single:
                    continue
                encoded = "'" + redacted_inner.replace("'", "\\'") + "'"
                out.append(value[cursor:start])
                out.append(encoded if closed else encoded[:-1])
                cursor = i
                continue
            i += 1
            continue
        if value[i] != '"':
            i += 1
            continue
        start = i
        i, closed, has_embedded_escape = _scan_literal_quote(value, start, '"', False)
        if not has_embedded_escape:
            continue
        body = value[start + 1 : i - 1 if closed else i]
        decoded = _decode_escaped_string_body(body)
        redacted_inner = _redact_multiline_text_internal(decoded, depth + 1)
        if redacted_inner == decoded:
            continue
        encoded = json.dumps(redacted_inner, ensure_ascii=False)
        out.append(value[cursor:start])
        out.append(encoded if closed else encoded[:-1])
        cursor = i
    if cursor == 0:
        return value
    out.append(value[cursor:])
    return "".join(out)


def _redact_sensitive_json_containers(value: str) -> str:
    out: list[str] = []
    cursor = 0
    for match in _RE_SENSITIVE_JSON_CONTAINER_START.finditer(value):
        if match.start() < cursor:
            continue
        open_idx = match.end() - 1
        open_char = value[open_idx]
        stack: list[tuple[str, bool]] = [("]" if open_char == "[" else "}", False)]
        i = open_idx + 1
        quote: Optional[str] = None
        quote_is_structural = False
        n = len(value)
        while i < n and stack:
            ch = value[i]
            if quote in ('"', "'"):
                if quote_is_structural and ch == "\\":
                    matched = _match_structural_escape_at(value, i)
                    if matched is not None:
                        m_ch, m_len = matched
                        if m_ch == quote:
                            quote = None
                            quote_is_structural = False
                        i += m_len
                        continue
                if ch == "\\":
                    i = min(i + 2, n)
                    continue
                if ch == quote:
                    quote = None
                    quote_is_structural = False
                i += 1
                continue
            if quote in ('\\"', "\\'"):
                if ch == "\\":
                    slashes = 1
                    while i + slashes < n and value[i + slashes] == "\\":
                        slashes += 1
                    if i + slashes < n and value[i + slashes] == quote[1]:
                        if slashes % 4 == 1:
                            quote = None
                            quote_is_structural = False
                        i += slashes + 1
                        continue
                    i += slashes
                    continue
                i += 1
                continue
            if ch == "\\":
                matched = _match_structural_escape_at(value, i)
                if matched is not None:
                    m_ch, m_len = matched
                    if m_ch in ('"', "'"):
                        quote = m_ch
                        quote_is_structural = True
                    elif m_ch == "[":
                        stack.append(("]", True))
                    elif m_ch == "{":
                        stack.append(("}", True))
                    elif m_ch in ("]", "}") and stack[-1][1] and stack[-1][0] == m_ch:
                        stack.pop()
                    i += m_len
                    continue
                if i + 1 < n and value[i + 1] in ('"', "'"):
                    quote = '\\"' if value[i + 1] == '"' else "\\'"
                    quote_is_structural = False
                    i += 2
                    continue
            if ch in ('"', "'"):
                quote = ch
                quote_is_structural = False
            elif ch == "[":
                stack.append(("]", False))
            elif ch == "{":
                stack.append(("}", False))
            elif ch in ("]", "}") and stack[-1][0] == ch:
                stack.pop()
            i += 1
        closed = not stack
        if open_char == "[":
            out.append(value[cursor : open_idx + 1])
            out.append('"<redacted>"')
            if closed:
                out.append("]")
        else:
            out.append(value[cursor:open_idx])
            out.append('"<redacted>"')
        cursor = i
    if cursor == 0:
        return value
    out.append(value[cursor:])
    return "".join(out)


def _redact_escaped_json_scalars(value: str) -> str:
    if '\\"' not in value and "\\'" not in value:
        return value
    out: list[str] = []
    cursor = 0
    n = len(value)
    for match in _RE_SENSITIVE_ESCAPED_JSON_SCALAR_START.finditer(value):
        if match.start() < cursor:
            continue
        value_start = match.end()
        q_char = value[value_start - 1]
        i = value_start
        closed = False
        while i < n:
            ch = value[i]
            if ch == "\\":
                slashes = 1
                while i + slashes < n and value[i + slashes] == "\\":
                    slashes += 1
                if i + slashes < n and value[i + slashes] == q_char:
                    if slashes % 4 == 1:
                        closed = True
                        i += slashes + 1
                        break
                    i += slashes + 1
                    continue
                i += slashes
                continue
            i += 1
        out.append(value[cursor:value_start])
        out.append("<redacted>")
        if closed:
            out.append(f"\\{q_char}")
        cursor = i
    if cursor == 0:
        return value
    out.append(value[cursor:])
    return "".join(out)


_RE_SENSITIVE_JSON_DOUBLE = re.compile(
    rf'(\\?["\']{_SENSITIVE_KEY_CORE}\\?["\']\s*[:=]\s*")((?:\\[\s\S]|[^"\\])*\\?)("|\Z)',
    re.IGNORECASE,
)
_RE_SENSITIVE_JSON_SINGLE = re.compile(
    rf"(\\?[\"']{_SENSITIVE_KEY_CORE}\\?[\"']\s*[:=]\s*')((?:\\[\s\S]|[^'\\])*\\?)('|\Z)",
    re.IGNORECASE,
)
_RE_SENSITIVE_JSON_UNQUOTED_SCALAR = re.compile(
    rf'(\\?["\']{_SENSITIVE_KEY_CORE}\\?["\']\s*[:=]\s*)(?!\\["\']|["\'\[\{{])(?!\[REDACTED\]|<redacted>)[^\s;,\}}\]\r\n]+',
    re.IGNORECASE,
)
_RE_COOKIE_HEADER_QUOTED = re.compile(
    r'((?:^|[\r\n]|(?<![\w"\']))\b(?:set-)?cookies?\s*:\s*)(?:"(?:\\[\s\S]|[^"\\])*\\?(?:"[^\r\n]*|\Z)|\'(?:\\[\s\S]|[^\'\\])*\\?(?:\'[^\r\n]*|\Z))',
    re.IGNORECASE,
)
_RE_COOKIE_HEADER = re.compile(
    r'((?:^|[\r\n]|(?<![\w"\']))\b(?:set-)?cookies?\s*:\s*)(?:"(?:\\[\s\S]|[^"\\])*\\?(?:"[^\r\n]*|\Z)|\'(?:\\[\s\S]|[^\'\\])*\\?(?:\'[^\r\n]*|\Z)|[^\r\n]+)',
    re.IGNORECASE,
)
_RE_AUTH_HEADER_QUOTED = re.compile(
    r'((?:^|[\r\n]|(?<![\w"\']))\bauthorization\s*:\s*(?:(?:Bearer|Basic|Digest|Token)\s+)?)(?:"(?:\\[\s\S]|[^"\\])*\\?(?:"[^\r\n]*|\Z)|\'(?:\\[\s\S]|[^\'\\])*\\?(?:\'[^\r\n]*|\Z))',
    re.IGNORECASE,
)
_RE_AUTH_HEADER = re.compile(
    r'((?:^|[\r\n]|(?<![\w"\']))\bauthorization\s*:\s*(?:(?:Bearer|Basic|Digest|Token)\s+)?)(?:"(?:\\[\s\S]|[^"\\])*\\?(?:"[^\r\n]*|\Z)|\'(?:\\[\s\S]|[^\'\\])*\\?(?:\'[^\r\n]*|\Z)|[^\r\n]+)',
    re.IGNORECASE,
)
_RE_SESSION_KV_QUOTED = re.compile(
    rf'((?:{_KEY_HEAD}(?:session(?:[_-]?ids?|[_-]?tokens?)?|cookies?|csrf[_-]?tokens?)|{_KEY_START}sid)\s*[:=]\s*)(?:"(?:\\[\s\S]|[^"\\])*\\?(?:"|\Z)|\'(?:\\[\s\S]|[^\'\\])*\\?(?:\'|\Z))',
    re.IGNORECASE,
)
_RE_SESSION_KV = re.compile(
    rf'((?:{_KEY_HEAD}(?:session(?:[_-]?ids?|[_-]?tokens?)?|cookies?|csrf[_-]?tokens?)|{_KEY_START}sid)\s*[:=]\s*)(?:"(?:\\[\s\S]|[^"\\])*\\?(?:"|\Z)|\'(?:\\[\s\S]|[^\'\\])*\\?(?:\'|\Z)|[^\s;,\r\n]+)',
    re.IGNORECASE,
)
_RE_GENERIC_KV_SECRET_QUOTED = re.compile(
    rf'((?<![\w-])["\']?{_SENSITIVE_KEY_CORE}["\']?\s*[:=]\s*)(?!["\']?(?:<redacted>|\[REDACTED\])["\']?)(?:"(?:\\[\s\S]|[^"\\])*\\?(?:"|\Z)|\'(?:\\[\s\S]|[^\'\\])*\\?(?:\'|\Z))',
    re.IGNORECASE,
)
_RE_GENERIC_KV_SECRET = re.compile(
    rf'((?<![\w-])["\']?{_SENSITIVE_KEY_CORE}["\']?\s*[:=]\s*)(?!["\']?(?:<redacted>|\[REDACTED\])["\']?)(?:"(?:\\[\s\S]|[^"\\])*\\?(?:"|\Z)|\'(?:\\[\s\S]|[^\'\\])*\\?(?:\'|\Z)|[^\s;,\r\n]+)',
    re.IGNORECASE,
)
_RE_CLI_SECRET_QUOTED = re.compile(
    r'((?:^|[\s(\[])(?:--?|/)(?:passwords?|passwd|api[_-]?keys?|access[_-]?tokens?|refresh[_-]?tokens?|tokens?|secrets?|credentials?|cookies?|signatures?)\s+)(?!["\']?(?:<redacted>|\[REDACTED\])["\']?)(?:"(?:\\[\s\S]|[^"\\])*\\?(?:"|\Z)|\'(?:\\[\s\S]|[^\'\\])*\\?(?:\'|\Z))',
    re.IGNORECASE,
)
_RE_CLI_SECRET_SAFE = re.compile(
    r'((?:^|[\s(\[])(?:--?|/)(?:passwords?|passwd|api[_-]?keys?|access[_-]?tokens?|refresh[_-]?tokens?|tokens?|secrets?|credentials?|cookies?|signatures?)\s+)(?!["\']?(?:<redacted>|\[REDACTED\])["\']?)(?:"(?:\\[\s\S]|[^"\\])*\\?(?:"|\Z)|\'(?:\\[\s\S]|[^\'\\])*\\?(?:\'|\Z)|\S+)',
    re.IGNORECASE,
)


def _redact_multiline_text_internal(text: str, depth: int) -> str:
    cleaned = _decode_ascii_key_escapes(_strip_ansi_escapes(str(text or "")))
    if not cleaned:
        return ""
    cleaned = _redact_embedded_json_strings(cleaned, depth)
    cleaned = redact._RE_PEM.sub("<redacted-key>", cleaned)
    cleaned = redact.hide_url_cred(cleaned)
    cleaned = _RE_URL_SENSITIVE_PARAM.sub(r"\1<redacted>", cleaned)
    # 1단계: 경계가 분명한 컨테이너·인용 비밀값을 먼저 가려 여러 줄 리터럴 안의 \u0022 조기 종료를 막는다.
    cleaned = _redact_sensitive_json_containers(cleaned)
    cleaned = _redact_escaped_json_scalars(cleaned)
    cleaned = _RE_SENSITIVE_JSON_DOUBLE.sub(r"\1<redacted>\3", cleaned)
    cleaned = _RE_SENSITIVE_JSON_SINGLE.sub(r"\1<redacted>\3", cleaned)
    cleaned = _RE_COOKIE_HEADER_QUOTED.sub(r"\1<redacted>", cleaned)
    cleaned = _RE_AUTH_HEADER_QUOTED.sub(r"\1<redacted>", cleaned)
    cleaned = _RE_SESSION_KV_QUOTED.sub(redact._keep_prefix, cleaned)
    cleaned = _RE_GENERIC_KV_SECRET_QUOTED.sub(redact._keep_prefix, cleaned)
    cleaned = _RE_CLI_SECRET_QUOTED.sub(redact._keep_prefix, cleaned)
    # 2단계: 비인용 스칼라 치환이 \u007b/\u0022를 덮어쓰기 전에 남은 비인용 구조 이스케이프를 확장한다.
    if depth < _MAX_EMBEDDED_JSON_DEPTH and _RE_STRUCTURAL_ASCII_ESCAPE.search(cleaned):
        expanded = _decode_unquoted_structural_escapes(cleaned)
        if expanded != cleaned:
            redacted_expanded = _redact_multiline_text_internal(expanded, depth + 1)
            if redacted_expanded != expanded:
                return redacted_expanded
    # 3단계: 비인용 스칼라·헤더·인증 스킴·단독 토큰을 마스킹한다.
    cleaned = _RE_SENSITIVE_JSON_UNQUOTED_SCALAR.sub(r"\1<redacted>", cleaned)
    cleaned = _RE_COOKIE_HEADER.sub(r"\1<redacted>", cleaned)
    cleaned = _RE_AUTH_HEADER.sub(r"\1<redacted>", cleaned)
    cleaned = _RE_AUTH_SCHEME.sub(r"\1 <redacted>", cleaned)
    cleaned = _RE_SESSION_KV.sub(redact._keep_prefix, cleaned)
    cleaned = _RE_GENERIC_KV_SECRET.sub(redact._keep_prefix, cleaned)
    cleaned = _RE_CLI_SECRET_SAFE.sub(redact._keep_prefix, cleaned)
    cleaned = redact._RE_KV_SECRET.sub(redact._keep_prefix, cleaned)
    cleaned = redact._RE_CLI_SECRET.sub(redact._keep_prefix, cleaned)
    cleaned = redact._RE_NCK.sub("<redacted>", cleaned)
    cleaned = redact._RE_NIV.sub("<redacted>", cleaned)
    cleaned = redact._RE_NOSTR.sub("<redacted>", cleaned)
    cleaned = redact._RE_TOKEN_PREFIX.sub("<redacted>", cleaned)
    return cleaned


def redact_multiline_text(text: str) -> str:
    """줄바꿈을 유지한 채 전체 스트림에서 토큰 · 자격증명 · 쿠키 · URL 비밀번호를 가린다."""
    return _redact_multiline_text_internal(text, 0)


def redact_log_text(text: str, *, limit: int = 500) -> str:
    """서버 로그에 남기기 전에 토큰 · 자격증명 · 쿠키 · URL 비밀번호를 가린다."""
    cleaned = redact_multiline_text(text)
    if not cleaned:
        return ""
    cleaned = " ".join(cleaned.splitlines()).strip()
    if len(cleaned) > limit:
        return cleaned[: max(0, limit - 1)].rstrip() + "…"
    return cleaned


def _contains_sensitive_text(text: str) -> bool:
    normalized = " ".join(text.splitlines()).strip()
    return redact_log_text(normalized, limit=len(normalized) + 64) != normalized


def is_technical_detail(text: str) -> bool:
    """사용자 화면에 그대로 나가면 안 되는 기술 오류 원문 · 자격증명 · 여러 줄 · 과장문인가."""
    raw = str(text or "").strip()
    if not raw:
        return True
    if "\n" in raw or "\r" in raw or _RE_HAS_ANSI_OR_C1.search(raw) or len(raw) > _MAX_SAFE_DETAIL_LEN:
        return True
    if _contains_sensitive_text(raw):
        return True
    return any(pattern.search(raw) for pattern in _TECHNICAL_PATTERNS)


def known_detail(exc: BaseException, *choices: str, fallback: str) -> str:
    """고정된 안내 중 하나만 내보낸다. 예외의 기술 진단이나 알 수 없는 문장은 옮기지 않는다."""
    return next((choice for choice in choices if exc.args == (choice,)), fallback)


def own_detail(exc: BaseException, *, fallback: str, logger: Optional[logging.Logger] = None, context: str = "API request") -> str:
    """우리가 지은 거절(`detail` 칸에 제 문장을 든 예외)은 그 문장 그대로 낸다. 그 밖의 예외는 까닭을 가려 서버 로그에 남기고 대신 안내를 낸다."""
    detail = getattr(exc, "detail", None)
    if isinstance(detail, str) and detail:
        return detail
    (logger or _log).warning("%s failed (%s): %s", context, type(exc).__name__, redact_log_text(str(exc)) or "<empty>")
    return fallback


def safe_api_detail(
    exc: BaseException,
    *,
    fallback: str,
    logger: Optional[logging.Logger] = None,
    context: str = "API request",
) -> str:
    """API 경계의 예외 문자열을 정리한다. 기술 원문은 비밀을 가려 서버 로그에만 남긴다."""
    raw = str(exc).strip()
    target_log = logger or _log
    if is_technical_detail(raw):
        target_log.warning(
            "%s failed (%s): %s",
            context,
            type(exc).__name__,
            redact_log_text(raw) or "<empty>",
        )
        return fallback
    return raw
