"""글 속 메일 주소의 자리 - 화면 `frontend/src/lib/privateText.js` 의 판정(`addresses` · `quotedStart` · 겹친 자리 합치기)을 옮긴 것이다(D703).

백엔드는 Test 결과의 답 · 까닭(`harness_probe`)과 MCP 줄의 오류 · 상태 설명(`harness_inventory.safe.reason`)을 정해진 길이로 자른다. 자를 자리가
주소 가운데면 잘린 주소(`review-owner` · `"review-owner·w…`)가 화면의 메일 판정을 빠져나가 가림 밖에 남는다 - 그래서 그 주소 끝까지 남긴다.
화면보다 좁으면 그 틈에서 새므로 같거나 넓게 잡는다(판 번호 `codex@0.120.0` 도 주소로 본다 - 넓게 잡으면 덜 자를 뿐이다).
"""
from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left
from typing import Iterator

# 화면의 정규식 둘. `re` 에는 `\p{L}\p{N}\p{M}` 이 없어 ASCII 밖의 글자를 같은 길이의 대표 글자로 바꾼 글(`_shape`)에 건다.
# 주소는 `@` 에서 찾는다 - 글자마다 주소가 시작하는지 보면 `@` 가 없는 긴 낱말(base64 · 자릿수)에서 길이의 제곱으로 느려져 앱이 멈춘다
_LOCAL = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~.-]"
_AT = re.compile(rf"(?<!{_LOCAL}){_LOCAL}*@")                       # `@` 와 그 앞에 이어진 로컬 부분의 글자
_DOMAIN = re.compile(
    r"\[(?:[Ii][Pp][Vv]6:[0-9A-Fa-f:.]+|[0-9]{1,3}(?:\.[0-9]{1,3}){3})\]"
    r"|(?:[A-Za-z0-9-]+\.)+[A-Za-z0-9][A-Za-z0-9-]{1,62}(?![A-Za-z0-9-])")
_IDN_DOTS = frozenset(map(chr, (0x3002, 0xFF0E, 0xFF61)))
# 주소 하나가 차지할 수 있는 길이보다 넉넉한 폭(RFC 5321 은 주소를 254자로 묶는다) - 자를 자리 뒤로 이만큼만 읽어 아주 긴 글에서도 판정이 빠르다
_ADDRESS_REACH = 512


def _shape(text: str) -> str:
    """ASCII 는 그대로, 그 밖의 글자 · 숫자 · 결합 문자는 `a`, 국제화 마침표(`。` `．` `｡`)는 `.`, 나머지는 `,` 로 바꾼 같은 길이의 글"""
    return "".join(ch if ch < "\x80" else "." if ch in _IDN_DOTS else "a" if unicodedata.category(ch)[0] in "LNM" else ","
                   for ch in text)


def _escaped(text: str, at: int) -> bool:
    """`at` 의 글자가 이스케이프되었는가 - 바로 앞에 이어진 역슬래시가 홀수 개다."""
    first = at
    while first and text[first - 1] == "\\":
        first -= 1
    return (at - first) % 2 == 1


def _opening_quotes(text: str, close: int) -> Iterator[int]:
    """닫는 따옴표 `close` 의 짝이 될 수 있는 여는 따옴표들, 가까운 것부터 - 같은 줄의 이스케이프되지 않은 첫 따옴표까지다."""
    at = close
    while _escaped(text, at) == (at != close):               # 닫는 따옴표는 이스케이프되지 않았고, 사이의 따옴표는 모두 이스케이프되었다
        left = text.rfind('"', 0, at)
        if left < 0 or "\n" in text[left:at] or "\r" in text[left:at]:
            return
        if left < close - 1:                                 # 빈 따옴표(`""@…`)는 로컬 부분이 아니다
            yield left
        at = left


def _addresses(text: str) -> list[tuple[int, int]]:
    """주소마다 `[시작, 끝)` - 왼쪽부터 겹치지 않게. 따옴표 로컬 부분(`"o connor"@…`) 안에 든 주소는 바깥 주소의 일부다."""
    found: list[tuple[int, int]] = []

    def taken(quote: int) -> bool:
        before = bisect_left(found, quote, key=lambda span: span[0])
        return before > 0 and found[before - 1][1] > quote

    for m in _AT.finditer(text):
        domain = _DOMAIN.match(text, m.end())
        if domain is None:
            continue
        at = m.end() - 1
        if at and text[at - 1] == '"':
            quotes = [quote for quote in _opening_quotes(text, at - 1) if not taken(quote)]
            if not quotes:
                continue
            start = quotes[-1]
            while found and found[-1][0] > start:
                found.pop()
        else:
            start = max(m.start(), found[-1][1] if found else 0)
            while start < at and text[start] in "'.":
                start += 1
            if start == at:
                continue
        found.append((start, domain.end()))
    return found


def _quoted_start(text: str, start: int) -> int:
    """역슬래시가 바로 앞선 여는 따옴표는 앞 따옴표 글 안의 이스케이프다 - 같은 줄의 이스케이프되지 않은 앞 따옴표까지 주소로 넓힌다(화면 `quotedStart`)."""
    if text[start] != '"' or start == 0 or text[start - 1] != "\\":
        return start
    for i in range(start - 2, -1, -1):
        if text[i] in "\r\n":
            break
        if text[i] == '"' and (i == 0 or text[i - 1] != "\\"):
            return i
    return start


def _spans(shaped: str) -> list[tuple[int, int]]:
    r"""주소마다 `[시작, 끝)` - 넓힌 따옴표 주소가 앞 주소를 품으면(`"hint@inside.test review-owner\\"…"@…`) 하나로 합친다(화면 `splitEmails`)."""
    spans: list[tuple[int, int]] = []
    for left, right in _addresses(shaped):
        start = _quoted_start(shaped, left)
        while spans and spans[-1][1] > start:
            start = min(start, spans.pop()[0])
        spans.append((start, right))
    return spans


def email_spans(text: str) -> list[tuple[int, int]]:
    """글 속 주소마다 `[시작, 끝)` - 화면 `emailSpans` 의 짝이다. 가리는 쪽(`automations.inventory.redact.sanitize_field`)과 자르는 쪽이 같은 판정을 쓴다."""
    return _spans(_shape(text))


def clip_outside_emails(text: str, limit: int) -> str:
    """`limit` 자로 자르되 주소 가운데서는 자르지 않는다 - 자를 자리가 주소 안이면 그 주소 끝까지 남긴다(화면 `clipOutsideEmails` 와 같은 규칙)."""
    if len(text) <= limit:
        return text
    for start, end in email_spans(text[: limit + _ADDRESS_REACH]):
        if start >= limit:
            break
        if end > limit:
            return text[:end]
    return text[:limit]
