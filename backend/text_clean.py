"""보이지 않는 글자 걷기(D592) — 에이전트끼리 주고받는 글에서 사람에게는 안 보이고 모델만 읽는 글자를 저장 · 길이 재기 · 가림보다 먼저 걷는다.

코드 포인트는 **정수 범위로만** 적는다 — 소스에 이스케이프 글이나 날 글자를 두면 리뷰 화면에서 안
보이고(Trojan Source) 도구가 이스케이프를 날 글자로 풀어 쓰는 일이 있었다. 줄 바꿈 · 탭은 남기고, 줄 · 문단 구분자는 줄 바꿈으로 바꾼다. 변이 선택자(U+FE00 ~ U+FE0F)는
앞 글자 바로 뒤의 하나만 남긴다 — 그림 글자의 꼴 하나는 지키고 긴 선택자 열에 바이트를 숨기지 못하게 한다.

대가: U+200D 를 걷으면 이어 붙인 그림 글자가 낱개로 갈라지고 U+200C 를 쓰는 문자의 꼴이 바뀐다(받아들인다).
"""
from __future__ import annotations

import re
from typing import Any

#: (종류, 처음, 끝) — 끝을 포함한다. 종류는 `strip` 이 돌려주는 수의 열쇠다
_DROP: tuple[tuple[str, int, int], ...] = (
    ("control", 0x00, 0x08), ("control", 0x0B, 0x0C), ("control", 0x0E, 0x1F), ("control", 0x7F, 0x9F),
    ("bidi", 0x061C, 0x061C), ("bidi", 0x200E, 0x200F), ("bidi", 0x202A, 0x202E), ("bidi", 0x2066, 0x2069),
    ("zero_width", 0x200B, 0x200D), ("zero_width", 0x2060, 0x2064), ("zero_width", 0xFEFF, 0xFEFF),
    ("zero_width", 0x00AD, 0x00AD), ("zero_width", 0x180E, 0x180E),
    ("tag", 0xE0000, 0xE007F),
    ("variation", 0xE0100, 0xE01EF),
)
_SELECTORS = (0xFE00, 0xFE0F)               # 앞 글자 바로 뒤의 하나만 남긴다
_SEPARATORS = (0x2028, 0x2029)              # 줄 · 문단 구분자 → 줄 바꿈
KINDS = ("control", "bidi", "zero_width", "tag", "variation", "separator")


def _kind(code: int) -> str | None:
    for kind, low, high in _DROP:
        if low <= code <= high:
            return kind
    return None


def strip(text: Any) -> tuple[str, dict[str, int]]:
    """글 → (걷은 글, 종류별로 걷은 수 — 0 인 종류는 싣지 않는다). 줄 끝은 `\\r\\n` · `\\r` 을 `\\n` 으로 맞춘다(그 바꿈은 세지 않는다).
    글이 아니면 빈 글이다."""
    if not isinstance(text, str):
        return "", {}
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    out: list[str] = []
    counts: dict[str, int] = {}
    previous_kept = False                     # 바로 앞에 남긴 것이 선택자가 아닌 글자인가(선택자 하나를 받을 자리)
    for ch in text:
        code = ord(ch)
        if code in _SEPARATORS:
            out.append("\n")
            counts["separator"] = counts.get("separator", 0) + 1
            previous_kept = False
            continue
        if _SELECTORS[0] <= code <= _SELECTORS[1]:
            if previous_kept:
                out.append(ch)
                previous_kept = False         # 같은 글자 뒤의 두 번째 선택자는 걷는다
            else:
                counts["variation"] = counts.get("variation", 0) + 1
            continue
        kind = _kind(code)
        if kind is not None:
            counts[kind] = counts.get(kind, 0) + 1
            continue
        out.append(ch)
        previous_kept = ch not in "\n\t"
    return "".join(out), counts


_JOINERS = (0x200C, 0x200D)                 # 낱말 안을 가르는 글자와 그림 글자를 잇는 글자
_UNSEEN = re.compile("[" + "".join(f"{chr(low)}-{chr(high)}" for low, high in (*((low, high) for _, low, high in _DROP), _SELECTORS)) + "]")


def _seen(ch: str) -> bool:
    return bool(ch) and _kind(ord(ch)) is None and not _SELECTORS[0] <= ord(ch) <= _SELECTORS[1]


def strip_unseen(text: str) -> tuple[str, int]:
    """남이 만든 글을 들일 때(D866) → (걷은 글, 걷은 수). `strip` 과 같은 표로 걷되 사람이 쓴 모양은 지킨다 — 양옆이 ASCII 밖의 글자인 U+200C · U+200D 하나는
    두고(이어 붙인 그림 글자, 페르시아 말), 줄 끝과 줄 구분자는 건드리지 않는다. 걷을 것이 없으면 받은 글 그대로다."""
    kept: list[str] = []
    start = gone = 0
    for hit in _UNSEEN.finditer(text):
        at, ch = hit.start(), hit[0]
        if at > start:
            kept.append(text[start:at])
        start = at + 1
        before, after = kept[-1][-1] if kept else "", text[at + 1:at + 2]
        if ord(ch) in _JOINERS:
            stays = before > chr(0x7F) and after > chr(0x7F) and _kind(ord(before)) is None and _kind(ord(after)) is None
        else:
            stays = _SELECTORS[0] <= ord(ch) <= _SELECTORS[1] and _seen(before) and before not in "\r\n\t"
        if stays:
            kept.append(ch)
        else:
            gone += 1
    return ("".join((*kept, text[start:])), gone) if gone else (text, 0)


def removed(counts: Any) -> int:
    """`strip` 의 수 → 걷은 글자의 합."""
    return sum(v for v in counts.values() if isinstance(v, int)) if isinstance(counts, dict) else 0


def one_line(value: Any, limit: int) -> str:
    """화면 · 디렉터리에 싣는 이름 한 줄 — 걷고, 줄 바꿈 · 탭 · 연속 빈칸을 빈칸 하나로, 길면 말줄임표로 자른다."""
    text, _ = strip(value)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: max(0, limit - 1)].rstrip() + "…"


#: What a reader takes for a double quote mark.
_QUOTE_MARKS = str.maketrans(dict.fromkeys(map(chr, (0x22, 0x2BA, 0x2DD, 0x201C, 0x201D, 0x201E, 0x201F, 0x2033, 0x275D, 0x275E, 0x301D, 0x301E, 0x301F, 0xFF02)), "'"))


def in_quotes(value: Any, limit: int) -> str:
    """One line that a sentence puts in double quotes. A quote mark inside it becomes a single one, so words from a model or a web page
    cannot end the quote and go on as if the sentence said them."""
    return one_line(value, limit).translate(_QUOTE_MARKS)
