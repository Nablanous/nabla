"""다섯 칸 cron, 몇 분마다, 한 번 실행. 시계는 호출부가 주입한다."""
from __future__ import annotations

import re
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

UTC = timezone.utc
EVERY_MAX = 31 * 24 * 60          # `every_minutes` 의 상한(분)
UNTIMED = ('on_event', 'webhook')  # 다음 때가 없는 것 - 시간대는 하루 몫의 날을 가른다
MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
DAYS = {d: i for i, d in enumerate(("sun", "mon", "tue", "wed", "thu", "fri", "sat"))}
CRON_MACROS = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}

# cron 식의 모양: 숫자 · * ? # / , - L W 와 달 · 요일 약어로만 된 필드 5~7 개, 또는 @매크로.
# 평가기가 다 지원하지 않아도(L · W · #) 모양이 맞으면 일정 칸에 싣는다 — 이 모양이 아닌 글
# (crontab 의 깨진 줄, 저장소의 자유 글)은 사람 이름이 들 수 있어 싣지 않는다
_CRON_ATOM = r"(?:[0-9*?#/,LW-]|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|sun|mon|tue|wed|thu|fri|sat)+"
CRON_EXPR_RE = re.compile(
    rf"(?i)@(?:yearly|annually|monthly|weekly|daily|midnight|hourly|reboot)|{_CRON_ATOM}(?: {_CRON_ATOM}){{4,6}}"
)


def cron_display(expr: str) -> str:
    """일정 칸에 쓸 `cron <식>` — 식이 cron 모양이 아니면 식 대신 고정 표지를 낸다."""
    text = " ".join(expr.split())
    return f"cron {text}" if CRON_EXPR_RE.fullmatch(text) else "cron (unrecognized expression)"


def instant(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if dt.tzinfo is None:
        raise ValueError('A scheduled time must include a UTC offset')
    return dt.astimezone(UTC)


def _atom(tok: str, names: dict[str, int] | None) -> int:
    t = tok.strip().lower()
    if names and t in names:
        return names[t]
    if not t.isdigit():
        raise ValueError(f"bad cron token: {tok}")
    return int(t)


def _field(spec: str, lo: int, hi: int, names: dict[str, int] | None = None) -> tuple[set[int], bool]:
    """(값 집합, restricted) 를 돌려준다.

    restricted 는 Vixie cron 의 star 비트를 뒤집은 것이다: `*` 로 시작하는 필드(`*`, `*/n`)
    는 스텝이 붙어도 와일드카드라 restricted 가 아니다. dom 과 dow 가 둘 다 restricted 일
    때만 둘을 OR 로 묶고, 하나라도 와일드카드면 AND 다.
    """
    values: set[int] = set()
    restricted = not spec.startswith("*")
    for part in spec.split(","):
        step = 1
        if "/" in part:
            part, step_s = part.split("/", 1)
            step = int(step_s)
            if step < 1 or step > hi + 1:
                raise ValueError("Invalid cron step")
        if part == "*":
            start, end = lo, hi
        elif "-" in part:
            a, b = part.split("-", 1)
            start, end = _atom(a, names), _atom(b, names)
        else:
            start = _atom(part, names)
            end = hi if step != 1 else start
        if not lo <= start <= end <= hi:
            raise ValueError(f"Invalid cron range: {part}")
        values.update(range(start, end + 1, step))
    return values, restricted


def _parse_cron(
    expr: str, *, allow_macros: bool = False
) -> tuple[set[int], set[int], set[int], bool, set[int], set[int], bool]:
    raw = expr.strip()
    if allow_macros:
        raw = CRON_MACROS.get(raw.lower(), raw)
    parts = raw.split()
    if len(parts) != 5 or (not allow_macros and len(expr) > 160):
        raise ValueError('Use a five-field cron schedule')
    minutes, _ = _field(parts[0], 0, 59)
    hours, _ = _field(parts[1], 0, 23)
    doms, dom_r = _field(parts[2], 1, 31)
    months, _ = _field(parts[3], 1, 12, MONTHS)
    dows, dow_r = _field(parts[4], 0, 7, DAYS)
    if 7 in dows:
        dows = (dows - {7}) | {0}
    return minutes, hours, doms, dom_r, months, dows, dow_r


def fields(expr: str) -> list[set[int]]:
    minutes, hours, doms, _, months, dows, _ = _parse_cron(expr, allow_macros=False)
    return [minutes, hours, doms, months, dows]


def matches(expr: str, dt: datetime) -> bool:
    minutes, hours, doms, dom_r, months, dows, dow_r = _parse_cron(expr, allow_macros=False)
    dom, dow = dt.day in doms, (dt.weekday() + 1) % 7 in dows
    calendar = (dom or dow) if (dom_r and dow_r) else (dom and dow)
    return dt.minute in minutes and dt.hour in hours and dt.month in months and calendar


def cron_next(
    expr: str, after: datetime, max_days: int = 366 * 5, *, allow_macros: bool = True
) -> datetime | None:
    """after보다 뒤인 첫 cron 시각. 다섯 칸과 매크로를 받고 Vixie의 날짜·요일 star 규칙을 따른다. max_days 안에 없으면 None이다."""
    if allow_macros and expr.strip().lower() == "@reboot":
        return None
    minutes, hours, doms, dom_r, months, dows, dow_r = _parse_cron(expr, allow_macros=allow_macros)
    tz = after.tzinfo
    if tz is not None:
        after_utc = after.astimezone(UTC).replace(second=0, microsecond=0)
        start = (after_utc + timedelta(minutes=1)).astimezone(tz)
    else:
        after_utc = None
        start = (after + timedelta(minutes=1)).replace(second=0, microsecond=0)
    day = start.date()
    sorted_hours = sorted(hours)
    sorted_minutes = sorted(minutes)
    for _ in range(max_days):
        if day.month in months:
            dom_ok = day.day in doms
            dow_ok = ((day.weekday() + 1) % 7) in dows  # Python Mon=0 -> cron Mon=1, Sun=0
            day_ok = (dom_ok or dow_ok) if (dom_r and dow_r) else (dom_ok and dow_ok)
            if day_ok:
                for h in sorted_hours:
                    if day == start.date() and h < start.hour:
                        continue
                    for mi in sorted_minutes:
                        if day == start.date() and h == start.hour and mi < start.minute:
                            continue
                        cand = datetime.combine(day, time(h, mi), tzinfo=tz)
                        if tz is not None:
                            cand_utc = cand.astimezone(UTC)
                            roundtrip = cand_utc.astimezone(tz)
                            if (roundtrip.date(), roundtrip.hour, roundtrip.minute) != (day, h, mi):
                                continue
                            if after_utc is not None and cand_utc <= after_utc:
                                continue
                        return cand
        day += timedelta(days=1)
    return None


def validate(trigger: dict) -> None:
    kind = trigger.get('kind')
    if kind in UNTIMED:
        ZoneInfo(trigger['timezone'])
        return
    if kind != 'schedule':
        raise ValueError('Only schedule triggers are supported')
    ZoneInfo(trigger['timezone'])
    if trigger.get('every_minutes') is not None:
        every = trigger['every_minutes']
        if type(every) is not int or not 1 <= every <= EVERY_MAX:
            raise ValueError(f'every_minutes must be a whole number from 1 to {EVERY_MAX:,}')
    elif trigger.get('once_at'):
        instant(trigger['once_at'])
    else:
        fields(trigger['cron'])


def next_at(trigger: dict, after: datetime, *, anchor: datetime | None = None) -> str | None:
    """after 보다 뒤인 첫 때. 몇 분마다는 `anchor`(앞의 때)에서 센다 - 도는 데 걸린 시간만큼 밀리지 않는다. 없으면 after 에서 센다."""
    validate(trigger)
    if trigger.get('kind') in UNTIMED:
        return None
    after = after.astimezone(UTC)
    if trigger.get('every_minutes') is not None:
        base, step = (anchor or after).astimezone(UTC).replace(microsecond=0), timedelta(minutes=trigger['every_minutes'])
        return (base + step * (max(0, (after - base) // step) + 1)).isoformat()
    if trigger.get('once_at'):
        at = instant(trigger['once_at'])
        return at.isoformat() if at > after else None
    tz = ZoneInfo(trigger['timezone'])
    # 윤년의 2월 29일까지 포함한다. 존재하지 않는 날짜는 유한하게 거절한다.
    found = cron_next(trigger['cron'], after.astimezone(tz), max_days=366 * 8, allow_macros=False)
    if found is None:
        raise ValueError('The cron schedule has no occurrence within eight years')
    return found.astimezone(UTC).isoformat()


def upcoming(trigger: dict, due: str, now: datetime) -> str:
    """`due` 부터 이어지는 이 일정에서 now 뒤의 첫 때 - `due` 가 아직 오지 않았으면 그것이다."""
    at = instant(due)
    return due if at > now else next_at(trigger, now, anchor=at)


def every_text(minutes: int) -> str:
    """`every_minutes` 를 사람 말로 - `Every 45 minutes` · `Every 2 hours`. 화면의 `intervalText`(frontend/src/lib/cronText.js)와 같은 말이다."""
    count, unit = next(((minutes // size, word) for size, word in ((1440, 'day'), (60, 'hour')) if minutes % size == 0), (minutes, 'minute'))
    return f'Every {unit}' if count == 1 else f'Every {count} {unit}s'


def runs_per_day(trigger: dict) -> int:
    """이 일정이 하루에 가장 많이 도는 횟수 - 하루 몫의 기본값과 모자란다는 경고를 여기서 잰다."""
    if trigger.get('every_minutes') is not None:
        return -(-1440 // trigger['every_minutes'])
    if trigger.get('cron'):
        minutes, hours, *_ = fields(trigger['cron'])
        return len(minutes) * len(hours)
    return 1
