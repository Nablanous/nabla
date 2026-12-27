"""글 속 메일 주소의 자리 - 화면 `frontend/src/lib/privateText.js` 의 판정(`EMAIL` · `quotedStart` · 겹친 자리 합치기)을 옮긴 것이다(D703).

백엔드는 Test 결과의 답 · 까닭(`harness_probe`)과 MCP 줄의 오류 · 상태 설명(`harness_inventory.safe.reason`)을 정해진 길이로 자른다. 자를 자리가
주소 가운데면 잘린 주소(`review-owner` · `"review-owner·w…`)가 화면의 메일 판정을 빠져나가 가림 밖에 남는다 - 그래서 그 주소 끝까지 남긴다.
화면보다 좁으면 그 틈에서 새므로 같거나 넓게 잡는다(판 번호 `codex@0.120.0` 도 주소로 본다 - 넓게 잡으면 덜 자를 뿐이다).
"""
from __future__ import annotations

import re
import unicodedata

# 화면의 `EMAIL` 정규식. `re` 에는 `\p{L}\p{N}\p{M}` 이 없어 ASCII 밖의 글자를 같은 길이의 대표 글자로 바꾼 글(`_shape`)에 건다
_EMAIL_SHAPE = re.compile(
    r'(?:"(?:[^"\\\r\n]|\\.)+"|[A-Za-z0-9!#$%&*+/=?^_`{|}~-][A-Za-z0-9!#$%&\'*+/=?^_`{|}~.-]*)@'
    r'(?:\[(?:[Ii][Pp][Vv]6:[0-9A-Fa-f:.]+|[0-9]{1,3}(?:\.[0-9]{1,3}){3})\]'
    r'|(?:[A-Za-z0-9-]+\.)+[A-Za-z0-9][A-Za-z0-9-]{1,62}(?![A-Za-z0-9-]))')
_IDN_DOTS = frozenset(map(chr, (0x3002, 0xFF0E, 0xFF61)))
# 주소 하나가 차지할 수 있는 길이보다 넉넉한 폭(RFC 5321 은 주소를 254자로 묶는다) - 자를 자리 뒤로 이만큼만 읽어 아주 긴 글에서도 판정이 빠르다
_ADDRESS_REACH = 512


def _shape(text: str) -> str:
    """ASCII 는 그대로, 그 밖의 글자 · 숫자 · 결합 문자는 `a`, 국제화 마침표(`。` `．` `｡`)는 `.`, 나머지는 `,` 로 바꾼 같은 길이의 글"""
    return "".join(ch if ch < "\x80" else "." if ch in _IDN_DOTS else "a" if unicodedata.category(ch)[0] in "LNM" else ","
                   for ch in text)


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
    for m in _EMAIL_SHAPE.finditer(shaped):
        start = _quoted_start(shaped, m.start())
        while spans and spans[-1][1] > start:
            start = min(start, spans.pop()[0])
        spans.append((start, m.end()))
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
