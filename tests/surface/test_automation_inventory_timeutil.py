from __future__ import annotations

from datetime import datetime, time, timedelta, timezone

import pytest

from backend.automations.inventory.timeutil import (
    cron_next,
    from_epoch_usec,
    normalize_iso,
    parse_clock,
    parse_systemd_text_ts,
)
from backend.automations.inventory.sources import wsl

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 10, 12, 22, 0, 0, tzinfo=KST)


def test_parse_clock():
    assert parse_clock("오전 9:00:00") == time(9, 0)
    assert parse_clock("오후 10:01:34") == time(22, 1, 34)
    assert parse_clock("11:30:00 PM") == time(23, 30)
    assert parse_clock("N/A") is None
    assert parse_clock("오후 13:00:00") is None


def test_systemd_text_and_epoch():
    assert parse_systemd_text_ts("Tue 2026-10-13 16:37:04 KST", KST).isoformat() == "2026-10-13T16:37:04+09:00"
    assert parse_systemd_text_ts("", KST) is None
    assert from_epoch_usec(1791877024018745, KST).replace(microsecond=0).isoformat() == "2026-10-13T16:37:04+09:00"
    assert from_epoch_usec(0, KST) is None
    assert from_epoch_usec(None, KST) is None


def test_from_epoch_usec_overflow_is_none():
    # 범위 밖 에포크는 던지지 않고 이 타임스탬프 하나만 None 이다
    assert from_epoch_usec(18446744073709551615, KST) is None
    assert from_epoch_usec(-1, KST) is None
    assert from_epoch_usec("garbage", KST) is None


def test_from_epoch_usec_nonfinite_is_none():
    # JSON 1e309 는 float inf 로 파싱되고 int(inf) 는 OverflowError 다 — 이 값만 None
    assert from_epoch_usec(float("inf"), KST) is None
    assert from_epoch_usec(float("-inf"), KST) is None
    assert from_epoch_usec(float("nan"), KST) is None
    assert from_epoch_usec("1e309", KST) is None
    # 유한하지만 범위 밖인 큰 float 도 던지지 않고 None 이다
    assert from_epoch_usec(1e300, KST) is None


def test_list_timers_json_inf_epoch_keeps_healthy_rows():
    # 1e309(inf) 쓰레기가 와도 같은 배치의 건강한 타이머는 살아 있다
    text = (
        '[{"unit": "inf.timer", "activates": "inf.service", "next": 1e309, "last": 0},'
        ' {"unit": "str.timer", "activates": "str.service", "next": "1e309", "last": 0},'
        ' {"unit": "huge.timer", "activates": "huge.service", "next": 1e300, "last": 0},'
        ' {"unit": "healthy.timer", "activates": "healthy.service", "next": 1791877024018745, "last": 1791876000000000}]'
    )
    rows = wsl.parse_list_timers_json(text, KST)
    assert len(rows) == 4
    assert [r["unit"] for r in rows] == ["inf.timer", "str.timer", "huge.timer", "healthy.timer"]
    assert rows[0]["next"] is None
    assert rows[1]["next"] is None
    assert rows[2]["next"] is None
    assert rows[3]["next"].replace(microsecond=0).isoformat() == "2026-10-13T16:37:04+09:00"


def test_list_timers_json_garbage_epoch_keeps_healthy_rows():
    # list-timers JSON 의 한 쓰레기 에포크가 같은 배포판의 건강한 타이머를 떨구지 않는다
    text = (
        '[{"unit": "garbage.timer", "activates": "garbage.service", "next": 18446744073709551615, "last": 0},'
        ' {"unit": "healthy.timer", "activates": "healthy.service", "next": 1791877024018745, "last": 1791876000000000}]'
    )
    rows = wsl.parse_list_timers_json(text, KST)
    assert len(rows) == 2
    assert rows[0]["unit"] == "garbage.timer"
    assert rows[0]["next"] is None
    assert rows[1]["unit"] == "healthy.timer"
    assert rows[1]["next"].replace(microsecond=0).isoformat() == "2026-10-13T16:37:04+09:00"


def test_systemd_text_ts_timezone_token():
    # 소스 시간대 토큰이 호스트(KST)와 다르면 토큰대로 읽어 호스트 시간대로 변환한다
    assert parse_systemd_text_ts("Tue 2026-10-13 03:00:00 UTC", KST).isoformat() == "2026-10-13T12:00:00+09:00"
    assert parse_systemd_text_ts("Tue 2026-10-13 03:00:00 GMT", KST).isoformat() == "2026-10-13T12:00:00+09:00"
    assert parse_systemd_text_ts("Mon 2026-10-12 22:00:00 EST", KST).isoformat() == "2026-10-13T12:00:00+09:00"
    assert parse_systemd_text_ts("Tue 2026-10-13 08:30:00 +05:30", KST).isoformat() == "2026-10-13T12:00:00+09:00"
    # 호스트가 UTC-8 이면 날짜 경계를 넘어 변환한다
    pst = timezone(timedelta(hours=-8))
    assert parse_systemd_text_ts("Tue 2026-10-13 03:00:00 UTC", pst).isoformat() == "2026-10-12T19:00:00-08:00"
    # 토큰이 없으면 옛 동작대로 호스트 시간대로 읽는다
    assert parse_systemd_text_ts("2026-10-13 16:37:04", KST).isoformat() == "2026-10-13T16:37:04+09:00"


def test_systemd_text_ts_unknown_zone_is_none():
    # 모호한(CST/IST/BST/PST/PDT) · 모르는 · 범위 밖 토큰과 잘못된 날짜는 틀린 시각보다 None.
    # PST 는 Pacific(UTC-8)과 Asia/Manila(UTC+8)가 같이 쓴다
    for text in (
        "Tue 2026-10-13 03:00:00 CST",
        "Tue 2026-10-13 03:00:00 IST",
        "Tue 2026-10-13 03:00:00 BST",
        "Tue 2026-10-13 03:00:00 PST",
        "Tue 2026-10-13 03:00:00 PDT",
        "Tue 2026-10-13 03:00:00 XYZ",
        "Tue 2026-10-13 03:00:00 +25",
        "Tue 2026-13-40 03:00:00 UTC",
    ):
        assert parse_systemd_text_ts(text, KST) is None


def test_normalize_iso():
    assert normalize_iso("2026-10-12T07:39:19.293061+00:00", KST) == "2026-10-12T16:39:19+09:00"
    assert normalize_iso("2026-10-12T19:30:00Z", KST) == "2026-10-13T04:30:00+09:00"
    assert normalize_iso("2026-10-12T05:10:50", KST) == "2026-10-12T05:10:50+09:00"
    assert normalize_iso(None, KST) is None
    assert normalize_iso("nope", KST) is None


def test_timezone_moves_past_datetime_range_are_none():
    # 9999-12-31 -14:00 을 KST 로 옮기면 10000 년이 된다 — 던지지 않고 그 시각만 None
    assert normalize_iso("9999-12-31T23:59:59-14:00", KST) is None
    assert normalize_iso("0001-01-01T00:00:00+14:00", timezone(timedelta(hours=-12))) is None
    assert parse_systemd_text_ts("Fri 9999-12-31 23:59:59 -14", KST) is None


def test_from_epoch_usec_rejects_bool():
    # JSON true 는 int 1 이 아니라 형식 오류다
    assert from_epoch_usec(True, KST) is None
    assert from_epoch_usec(False, KST) is None


def _n(expr, after=NOW):
    r = cron_next(expr, after)
    return r.strftime("%Y-%m-%d %H:%M %a") if r else None


def test_cron_next_basic():
    # NOW = Mon 2026-10-12 22:00 KST
    assert _n("10 5 * * *") == "2026-10-13 05:10 Tue"
    assert _n("30 7,18 * * *") == "2026-10-13 07:30 Tue"
    assert _n("*/15 * * * *") == "2026-10-12 22:15 Mon"
    assert _n("0 22 * * *") == "2026-10-13 22:00 Tue"  # strictly after
    assert _n("0 6 * * mon-fri", datetime(2026, 10, 16, 7, 0, tzinfo=KST)) == "2026-10-19 06:00 Mon"
    assert _n("0 0 1 1 *") == "2027-01-01 00:00 Fri"
    assert _n("@daily") == "2026-10-13 00:00 Tue"
    assert _n("@hourly") == "2026-10-12 23:00 Mon"
    assert _n("0 9 * * 7") == "2026-10-18 09:00 Sun"  # 7 == Sunday
    assert _n("0 12 * jan,feb *") == "2027-01-01 12:00 Fri"
    assert _n("5/20 * * * *") == "2026-10-12 22:05 Mon"


def test_cron_vixie_dom_dow_or():
    # both restricted -> either matches: 13th of the month OR Friday
    assert _n("0 9 13 * fri") == "2026-10-13 09:00 Tue"
    assert _n("0 9 13 * fri", datetime(2026, 10, 13, 10, 0, tzinfo=KST)) == "2026-10-16 09:00 Fri"
    # only dom restricted -> AND with '*' dow
    assert _n("0 9 31 * *") == "2026-10-31 09:00 Sat"


def test_cron_star_step_keeps_wildcard_bit():
    # `*` 로 시작하는 필드(`*`, `*/n`)는 star 비트가 서서 restricted 가 아니다
    # NOW = Mon 2026-10-12 22:00 KST
    # 옛 코드는 `*/2` 를 restricted 로 보고 OR 해서 "2026-10-13" 을 냈다
    assert _n("0 9 */2 * mon") == "2026-10-19 09:00 Mon"
    # AND 라서 짝수 날 월요일(10-26, 11-02)은 건너뛴다
    assert _n("0 9 */2 * mon", datetime(2026, 10, 19, 10, 0, tzinfo=KST)) == "2026-11-09 09:00 Mon"
    # `*` 와 `*/1` 은 같은 와일드카드다
    assert _n("0 9 * * mon") == "2026-10-19 09:00 Mon"
    assert _n("0 9 */1 * mon") == "2026-10-19 09:00 Mon"
    # 둘 다 와일드카드면 AND: 홀수 날짜이면서 일·화·목·토
    assert _n("0 9 */2 * */2") == "2026-10-13 09:00 Tue"
    # dom restricted + dow `*/n` -> AND
    assert _n("0 9 13 * */2") == "2026-10-13 09:00 Tue"
    assert _n("0 9 13 * */2", datetime(2026, 10, 13, 10, 0, tzinfo=KST)) == "2026-12-13 09:00 Sun"
    # 둘 다 진짜 restricted 일 때만 OR: 13일 또는 월요일
    assert _n("0 9 13 * mon") == "2026-10-13 09:00 Tue"
    assert _n("0 9 13 * mon", datetime(2026, 10, 13, 10, 0, tzinfo=KST)) == "2026-10-19 09:00 Mon"


def test_cron_never_and_invalid():
    assert cron_next("0 0 30 2 *", NOW) is None  # Feb 30 never happens
    assert cron_next("@reboot", NOW) is None
    for bad in ("0 0 L * *", "61 * * * *", "* * *", "0 0 * * 1#2", "*/0 * * * *"):
        with pytest.raises(ValueError):
            cron_next(bad, NOW)
