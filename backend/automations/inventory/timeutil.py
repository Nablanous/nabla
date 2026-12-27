"""오전·오후 시각·systemd 시각·다섯 칸 cron의 다음 시각을 해석한다. Vixie cron의 날짜·요일 결합 규칙을 따른다."""

from __future__ import annotations

import math
import re
from datetime import datetime, time, timedelta, timezone, tzinfo

_AMPM = {"AM": "AM", "PM": "PM", "오전": "AM", "오후": "PM"}
_AMPM_RE = r"(AM|PM|am|pm|오전|오후)"

_TIME = re.compile(
    rf"(?:(?P<ap1>{_AMPM_RE})\s*)?(?P<H>\d{{1,2}}):(?P<M>\d{{2}})(?::(?P<S>\d{{2}}))?\s*(?P<ap2>{_AMPM_RE})?"
)

_NONE_VALUES = {"", "n/a", "never", "disabled", "none", "-", "n/a."}


def parse_clock(text: str) -> time | None:
    """오전·오후 또는 AM·PM이 붙은 시각과 24시간 표기를 time으로 읽는다."""
    if not text or text.strip().lower() in _NONE_VALUES:
        return None
    m = _TIME.search(text)
    if not m:
        return None
    hour, minute, sec = int(m["H"]), int(m["M"]), int(m["S"] or 0)
    ap = m["ap1"] or m["ap2"]
    if ap:
        ap = _AMPM[ap.upper() if ap.isascii() else ap]
        if not 1 <= hour <= 12:
            return None
        if ap == "AM" and hour == 12:
            hour = 0
        elif ap == "PM" and hour != 12:
            hour += 12
    if hour > 23 or minute > 59 or sec > 59:
        return None
    return time(hour, minute, sec)


_SYSTEMD_TS = re.compile(r"(?:[A-Z][a-z]{2}\s+)?(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})(?:\s+([A-Za-z0-9+:-]+))?")

# systemd %Z 토큰 -> UTC 오프셋(초). UTC 계열과 뜻이 하나로 갈리는 약어만 담는다.
# CST/IST/BST/AST/CDT 처럼 나라마다 오프셋이 다른 약어는 잘못 읽는 것보다 모름이 낫다.
# PST/PDT 도 그렇다 — tzdb 의 Asia/Manila 가 UTC+8 에 PST 를 쓴다(Pacific 은 UTC-8). 마닐라의
# "03:00 PST" 를 UTC-8 로 읽으면 16 시간이 틀어지므로 표에 두지 않고 None + note 로 내린다
_ZONE_TOKENS: dict[str, int] = {
    "UTC": 0, "GMT": 0, "UT": 0, "Z": 0,
    "WET": 0, "WEST": 1 * 3600,
    "CET": 1 * 3600, "CEST": 2 * 3600, "EET": 2 * 3600, "EEST": 3 * 3600,
    "MSK": 3 * 3600,
    "EST": -5 * 3600, "EDT": -4 * 3600,
    "MST": -7 * 3600, "MDT": -6 * 3600,
    "AKST": -9 * 3600, "AKDT": -8 * 3600, "HST": -10 * 3600,
    "KST": 9 * 3600, "JST": 9 * 3600, "SGT": 8 * 3600, "HKT": 8 * 3600,
    "AEST": 10 * 3600, "AEDT": 11 * 3600,
    "NZST": 12 * 3600, "NZDT": 13 * 3600,
}
_ZONE_OFFSET = re.compile(r"^([+-])(\d{1,2})(?::?(\d{2}))?$")


def _zone_tz(token: str) -> tzinfo | None:
    """systemd %Z 토큰의 고정 오프셋 tzinfo. 모르거나 모호한 약어는 None."""
    key = token.upper()
    if key in _ZONE_TOKENS:
        return timezone(timedelta(seconds=_ZONE_TOKENS[key]))
    m = _ZONE_OFFSET.match(token)
    if not m:
        return None
    hours, minutes = int(m.group(2)), int(m.group(3) or 0)
    if hours > 14 or minutes > 59:
        return None
    delta = timedelta(hours=hours, minutes=minutes)
    return timezone(delta if m.group(1) == "+" else -delta)


def parse_systemd_text_ts(text: str, tz: tzinfo) -> datetime | None:
    """'Tue 2026-10-13 16:37:04 KST' 형태를 명시된 시간대로 읽어 호스트 시간대 `tz` 로 변환한다.

    시간대 토큰이 없으면 옛 동작대로 호스트 시간대로 읽는다(WSL 은 보통 호스트와 시간대를
    공유한다). 토큰을 해석할 수 없거나 날짜·시각이 잘못됐으면 None 을 돌려준다. 틀린 시각을
    확신 있게 보내지 않는다.
    """
    if not text:
        return None
    m = _SYSTEMD_TS.search(text)
    if not m:
        return None
    try:
        naive = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    if m.group(2) is None:
        return naive.replace(tzinfo=tz)
    src = _zone_tz(m.group(2))
    if src is None:
        return None
    return to_tz(naive.replace(tzinfo=src), tz)


def to_tz(dt: datetime, tz: tzinfo) -> datetime | None:
    """dt 를 tz 로 옮긴다. 9999-12-31 처럼 옮기면 datetime 범위를 넘는 값은 None 이다 —
    여기서 OverflowError 가 나가면 호출부가 같은 배치의 건강한 행까지 통째로 잃는다."""
    try:
        return dt.astimezone(tz)
    except (OverflowError, ValueError):
        return None


def from_epoch_usec(value: object, tz: tzinfo) -> datetime | None:
    """systemd의 epoch 마이크로초를 해석한다. 0과 None은 실행 없음이다."""
    if value in (None, 0, "0", "") or isinstance(value, bool):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        # JSON 의 1e309 같은 값은 float inf 로 파싱된다 — int(inf) 는 OverflowError,
        # int(nan) 은 ValueError 다. 둘 다 이 타임스탬프 하나만 None 으로 버린다
        return None
    try:
        usec = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return None
    if usec <= 0:
        return None
    try:
        return datetime.fromtimestamp(usec / 1_000_000, tz=tz)
    except (OverflowError, OSError, ValueError):
        # 범위 밖 에포크(예: 2^64-1)는 이 타임스탬프 하나만 None 으로 버린다.
        # 여기서 던지면 호출부가 같은 배치의 건강한 타이머까지 통째로 잃는다.
        return None


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat(timespec="seconds") if dt else None


def normalize_iso(value: object, tz: tzinfo) -> str | None:
    """ISO 시각을 주어진 시간대의 초 정밀도로 바꾼다. 시간대 없는 값은 그 시간대의 지역 시각이다."""
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return iso(to_tz(dt, tz))


# ---------------------------------------------------------------- cron
from ..schedule import (  # noqa: E402, F401
    CRON_EXPR_RE,
    CRON_MACROS,
    DAYS as _DOWS,
    MONTHS as _MONTHS,
    _atom,
    _field,
    cron_display,
    cron_next,
)
