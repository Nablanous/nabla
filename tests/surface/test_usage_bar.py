"""사이드바 사용률의 순수 규칙 — `frontend/src/lib/usageBar.js` 를 node 로 불러 잰다.

화면(`SidebarUsage.jsx`)은 서식과 판정을 전부 이 모듈에서 받는다. 눈으로는 안 보이는 것들을 표로 잠근다.

1. 퍼센트 — `left` 는 **반올림한 사용률의 보수**라 두 숫자의 합이 100 이다. 숫자가 아니면 두 모드 모두 0(모르는 값을 "100% 남음" 으로
   보이지 않는다). 가두기는 0-100.
2. 리셋 카운트다운 — `47m` · `3h 54m` · `6d 7h`, 내림, 0 이하는 `now`. 다음 라벨이 바뀔 때까지만 자는 지연.
3. 가장 빡빡한 창 — 높은 사용률, 같으면 더 빠른 리셋, 리셋을 모르는 쪽이 진다.
4. **서버 parity** — 같은 프로바이더 dict 를 파이썬 `usage._quota` · `usage._severity_of` 와 이 모듈에 먹여 같은 창 · 같은 퍼센트 ·
   같은 색이 나오는지 잰다(kimi 의 `account.windows` 형 · 계정 쿼터 실패 형 · 이미 리셋된 창 · 시간대 없는 ISO 포함).
   사이드바의 숫자가 Usage 탭 표의 `Account quota left` 와 어긋나지 않게 하는 장치다.
5. 행 상태 — 실패 사유(`failure_kind` · `retry_at`) · 로그아웃 · 계정 한도 없음 · `last_ok` 로 보이는 값. 계정의 막힘(`accountProblem` — `Not connected` ·
   `Login expired` · `Usage unavailable` 과 풀 수 있는 길)도 같은 낱말(`PROBLEM_LABEL`)로 잰다(D483).
6. 행 조립 — 로스터에 연결된 프로바이더만, 최악순, 줄은 퍼센트가 있는 것만 최대 넷 + 넘친 수. 응답이 이상하면 빈 배열.
7. 계정 행 — `accounts[]` 가 있으면 계정마다 한 행(숫자는 계정의 것), 없거나 비었으면 프로바이더마다 기본 계정 하나(그때의 행은
   6 의 행과 같다). Settings 에서 더한 계정은 로스터와 무관하게 늘 보이고, 같은 벤더의 계정이 여럿 보이면 행마다 꼬리가 붙는다.
   레일은 그 행을 구독 계정마다 하나로 묶는다(`subscriptionRows` - 같은 벤더 · 같은 메일이면 한 행, 둘 다 아는 플랜이 다르거나 메일을 모르면 따로).

node 가 없으면 skip 이다(`NABLA_REQUIRE_FRONTEND_TOOLS` 가 있으면 실패).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from _paths import REPO_ROOT

from backend import usage

USAGE_BAR = REPO_ROOT / "frontend" / "src" / "lib" / "usageBar.js"

# 인자에 JSON 으로 못 싣는 값(NaN · Infinity)을 문자열 표지로 받아 되살린다.
RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const revive = (v) => {
  if (v === '__NaN__') return NaN
  if (v === '__Inf__') return Infinity
  if (Array.isArray(v)) return v.map(revive)
  if (v && typeof v === 'object') return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, revive(x)]))
  return v
}
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([fn, args]) =>
  (typeof mod[fn] === 'function' ? mod[fn](...revive(args)) : mod[fn]) ?? null)))
"""

NOW = datetime(2026, 10, 1, 12, 0, 0, tzinfo=timezone.utc)
NOW_MS = int(NOW.timestamp() * 1000)
MIN = 60_000
HOUR = 60 * MIN
DAY = 24 * HOUR


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _js(tmp_path, *calls):
    """usageBar.js 의 함수를 차례로 부른 결과 — calls 는 (함수 이름, [인자…])."""
    node = _node()
    runner = tmp_path / "usage-bar.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[fn, args] for fn, args in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(USAGE_BAR), str(data)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def _iso(delta: timedelta) -> str:
    return (NOW + delta).isoformat()


def test_provider_ids_match_backend_poll_sources(tmp_path):
    providers = _js(tmp_path, ("PROVIDERS", []))[0]
    ids = [p["id"] for p in providers]
    assert len(ids) == len(set(ids))
    assert set(ids) == set(usage._TTL)


def test_cursor_account_row_keeps_all_windows(tmp_path):
    from backend.usage_sources import parse_cursor

    provider = {**parse_cursor({"billingCycleEnd": _iso(timedelta(days=3)), "individualUsage": {
        "plan": {"totalPercentUsed": 22, "autoPercentUsed": 12, "apiPercentUsed": 76},
        "onDemand": {"enabled": True, "used": 30, "limit": 120}}}), "as_of": NOW.isoformat()}
    account = usage._default_account("cursor", provider, None, None)
    snap = {"accounts": [account], "agents": [{"id": "test-cursor", "provider_id": "cursor"}]}
    rows = _js(tmp_path, ("accountRows", [snap, {"now": NOW_MS}]))[0]
    assert len(rows) == 1 and rows[0]["vendor"] == "cursor"
    assert {w["id"] for w in rows[0]["windows"]} == {"included", "auto", "api", "on_demand"}


# ── 1. 퍼센트 ─────────────────────────────────────────────────────────
def test_percent_complement_is_taken_after_rounding(tmp_path):
    out = _js(tmp_path,
              ("displayedPercent", [33.4, "used"]), ("displayedPercent", [33.4, "left"]),
              ("displayedPercent", [20.5, "used"]), ("displayedPercent", [20.5, "left"]),   # 반올림한 보수: 79, 보수의 반올림이면 80
              ("displayedPercent", [0, "left"]), ("displayedPercent", [100, "left"]),
              ("displayedPercent", [150, "used"]), ("displayedPercent", [150, "left"]),
              ("displayedPercent", [-5, "used"]), ("displayedPercent", [-5, "left"]),
              ("percentText", [34, "used"]), ("percentText", [34, "left"]))
    assert out == [33, 67, 21, 79, 100, 0, 100, 0, 0, 100, "34%", "66%"]
    for used in (0.4, 10.5, 33.4, 49.5, 66.6, 99.5):                       # 두 숫자의 합은 늘 100
        used_n, left_n = _js(tmp_path, ("displayedPercent", [used, "used"]), ("displayedPercent", [used, "left"]))
        assert used_n + left_n == 100, used


def test_invalid_percent_is_never_shown_as_remaining_capacity(tmp_path):
    out = _js(tmp_path,
              ("displayedPercent", ["__NaN__", "used"]), ("displayedPercent", ["__NaN__", "left"]),
              ("displayedPercent", ["__Inf__", "left"]), ("displayedPercent", [None, "left"]),
              ("displayedPercent", ["12", "left"]),
              ("clampUsedPercent", ["__NaN__"]), ("clampUsedPercent", [250]), ("clampUsedPercent", [-3]),
              ("clampUsedPercent", [41.6]))
    assert out == [0, 0, 0, 0, 0, 0, 100, 0, 42]


# ── 2. 리셋 카운트다운 ────────────────────────────────────────────────
def test_reset_duration_table(tmp_path):
    cases = [(-1, "now"), (0, "now"), (59_999, "0m"), (47 * MIN, "47m"), (59 * MIN + 59_000, "59m"), (60 * MIN, "1h"),
             (3 * HOUR + 54 * MIN, "3h 54m"), (23 * HOUR + 59 * MIN, "23h 59m"), (24 * HOUR, "1d"),
             (6 * DAY + 7 * HOUR, "6d 7h"), (6 * DAY + 59 * MIN, "6d"), (6 * DAY + 7 * HOUR + 59 * MIN, "6d 7h")]
    out = _js(tmp_path, *[("formatResetDuration", [ms]) for ms, _ in cases],
              ("formatResetDuration", ["__NaN__"]), ("formatResetDuration", [None]),
              ("formatResetCountdown", [3 * HOUR + 54 * MIN]), ("formatResetCountdown", [0]))
    assert out == [want for _, want in cases] + ["now", "now", "Resets in 3h 54m", "Resets now"]


def test_next_tick_delay_sleeps_until_the_label_can_change(tmp_path):
    out = _js(tmp_path,
              ("resetCountdownNextTickDelay", [0, [90_000]]),                            # 1m 30s 남음 - 30초 뒤 '1m' → '0m'
              ("resetCountdownNextTickDelay", [0, [DAY + 30 * MIN + 5_000]]),            # 하루 이상 - 시간 경계(30분 5초 뒤)
              ("resetCountdownNextTickDelay", [0, [90_000, 20_000]]),                     # 둘 중 더 일찍 바뀌는 쪽
              ("resetCountdownNextTickDelay", [100, [100, 50]]),                          # 이미 지난 리셋은 무시
              ("resetCountdownNextTickDelay", [0, ["__NaN__"]]),
              ("resetCountdownNextTickDelay", [0, []]))
    assert out == [30_001, 30 * MIN + 5_000 + 1, 20_001, None, None, None]


def test_window_labels(tmp_path):
    out = _js(tmp_path,
              ("formatWindowLabel", [10080]), ("formatWindowLabel", [300]), ("formatWindowLabel", [60]),
              ("formatWindowLabel", [45]), ("formatWindowLabel", [20160]), ("formatWindowLabel", [2880]),
              ("formatWindowLabel", [120]), ("formatWindowLabel", [90]), ("formatWindowLabel", [0]),
              ("formatWindowLabel", [None]),
              ("windowChipLabel", [{"windowMinutes": 300, "resetsAt": 3 * HOUR + 54 * MIN}, 0]),   # 리셋을 알면 남은 시간
              ("windowChipLabel", [{"windowMinutes": 300, "resetsAt": None}, 0]),                  # 모르면 창 길이
              ("formatAge", [40]), ("formatAge", [90]), ("formatAge", [3700]), ("formatAge", [-1]))
    assert out == ["wk", "5h", "1h", "45m", "2wk", "2d", "2h", "90m", "", "", "3h 54m", "5h", "40s", "1m", "1h", ""]


# ── 3. 가장 빡빡한 창 ─────────────────────────────────────────────────
def test_tightest_window_ties_prefer_the_sooner_known_reset(tmp_path):
    soon, late = _iso(timedelta(days=1)), _iso(timedelta(days=2))
    cases = [
        ([{"id": "a", "percent": 30, "resets_at": soon}, {"id": "b", "percent": 70, "resets_at": late}], "b"),       # 높은 사용률
        ([{"id": "a", "percent": 50, "resets_at": late}, {"id": "b", "percent": 50, "resets_at": soon}], "b"),       # 같으면 빠른 리셋
        ([{"id": "a", "percent": 50, "resets_at": None}, {"id": "b", "percent": 50, "resets_at": late}], "b"),       # 모르는 쪽이 진다
        ([{"id": "a", "percent": 50, "resets_at": late}, {"id": "b", "percent": 50, "resets_at": None}], "a"),
        ([{"id": "a", "percent": 50}, {"id": "b", "percent": 50}], "a"),                                              # 둘 다 모르면 먼저 온 것
    ]
    out = _js(tmp_path, *[("tightestWindow", [ws]) for ws, _ in cases], ("tightestWindow", [[]]))
    assert [w["id"] for w in out[:-1]] == [want for _, want in cases]
    assert out[-1] is None


# ── 4. 서버 parity ────────────────────────────────────────────────────
def _provider_cases():
    fresh = NOW.isoformat()
    future = _iso(timedelta(hours=5))
    past = _iso(timedelta(hours=-5))
    return {
        "generic": {"status": "ok", "as_of": fresh, "windows": [
            {"id": "s", "percent": 12, "resets_at": future}, {"id": "w", "percent": 40, "resets_at": future},
            {"id": "gone", "percent": 99, "resets_at": past},                      # 이미 리셋된 창
            {"id": "none", "percent": None, "resets_at": future},                  # 모르는 값
            {"id": "bool", "percent": True, "resets_at": future},                  # 불리언은 숫자가 아니다
            {"id": "neg", "percent": -5, "resets_at": future},
            {"id": "str", "percent": "40", "resets_at": future}]},
        "kimi-account": {"status": "ok", "as_of": fresh, "windows": [], "percent": 5,
                         "account": {"status": "ok", "as_of": fresh,
                                     "windows": [{"label": "Weekly", "percent": 61.5, "resets_at": future},
                                                 {"label": "Session (5h)", "percent": 10, "resets_at": future}]}},
        "account-failed": {"status": "ok", "as_of": fresh, "windows": [{"percent": 12, "resets_at": future}],
                           "account": {"status": "error", "windows": [{"percent": 99, "resets_at": future}]}},
        "antigravity": {"status": "ok", "as_of": fresh, "windows": [{"percent": 5.4, "resets_at": future}],
                        "account": {"status": "ok", "as_of": fresh, "windows": [{"percent": 5.4, "resets_at": future}]}},
        "naive-iso": {"status": "ok", "as_of": fresh, "windows": [
            {"percent": 70, "resets_at": (NOW + timedelta(hours=1)).replace(tzinfo=None).isoformat()},
            {"percent": 88, "resets_at": (NOW - timedelta(hours=1)).replace(tzinfo=None).isoformat()}]},
        "zulu-micro": {"status": "ok", "as_of": fresh, "windows": [
            {"percent": 33, "resets_at": (NOW + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S.123456Z")}]},
        "bad-reset": {"status": "ok", "as_of": fresh, "windows": [{"percent": 20, "resets_at": "someday"}]},   # 읽을 수 없으면 지금 창
        "empty": {"status": "ok", "as_of": fresh, "windows": []},
        "nothing": {"status": "no_data"},
        "last-ok-only": {"status": "error", "as_of": fresh, "windows": [],
                         "last_ok": {"windows": [{"percent": 99, "resets_at": future}], "as_of": fresh}},       # 라우팅이 모르는 자리
    }


def test_live_windows_and_tightest_match_the_server_quota(tmp_path):
    cases = _provider_cases()
    names = list(cases)
    live = _js(tmp_path, *[("liveWindows", [cases[n], NOW_MS]) for n in names])
    tight = _js(tmp_path, *[("tightestWindow", [w]) for w in live])
    for name, windows, tightest in zip(names, live, tight):
        quota = usage._quota(cases[name], now=NOW)
        # 같은 창 집합(개수와 퍼센트) - `_quota` 가 `dict(w)` 로 복사하므로 값으로 비교한다
        assert sorted(w["percent"] for w in windows) == sorted(w["percent"] for w in quota["windows"]), name
        server_left = quota["remaining_percent"] if quota["known"] else None
        client_left = None if tightest is None or cases[name].get("status") != "ok" else 100 - tightest["percent"]
        assert client_left == server_left, name
    # 마지막 성공값은 라우팅이 읽는 자리가 아니다 - 두 쪽 모두 창이 없다
    assert live[names.index("last-ok-only")] == [] and usage._quota(cases["last-ok-only"], now=NOW)["windows"] == []


def test_severity_matches_the_server_thresholds(tmp_path):
    percents = [0, 10, 69.9, 70, 70.1, 89.9, 90, 99.9, 100]
    out = _js(tmp_path, *[("severityOf", [{"percent": p}]) for p in percents])
    assert out == [usage._severity_of(p) for p in percents]
    given = _js(tmp_path, ("severityOf", [{"percent": 10, "severity": "critical"}]),     # 서버가 준 값이 우선
                ("severityOf", [{"percent": 99, "severity": "bogus"}]),                  # 모르는 값은 계산으로
                ("severityOf", [{"percent": None}]), ("severityOf", [None]))
    assert given == ["critical", "critical", "normal", "normal"]


# ── 5. 행 상태 ────────────────────────────────────────────────────────
def test_row_state_table(tmp_path):
    retry = (NOW + timedelta(minutes=12, seconds=30)).isoformat()
    ctx = {"now": NOW_MS}
    out = _js(tmp_path,
              ("rowState", [{"status": "ok"}, {**ctx, "hasWindows": True}]),
              ("rowState", [{"status": "no_auth"}, ctx]),
              ("rowState", [{"status": "ok", "failure_kind": "missing-credentials"}, ctx]),
              ("rowState", [{"status": "error", "failure_kind": "rate-limited", "retry_at": retry}, ctx]),
              ("rowState", [{"status": "error", "failure_kind": "rate-limited", "retry_at": (NOW + timedelta(seconds=40)).isoformat()}, ctx]),
              ("rowState", [{"status": "error", "failure_kind": "rate-limited", "retry_at": (NOW - timedelta(minutes=1)).isoformat()}, ctx]),
              ("rowState", [{"status": "auth_expired", "failure_kind": "stale-token"}, ctx]),
              ("rowState", [{"status": "error", "failure_kind": "network"}, ctx]),
              ("rowState", [{"status": "error", "failure_kind": "server"}, ctx]),
              ("rowState", [{"status": "error", "failure_kind": "parse"}, ctx]),
              ("rowState", [{"status": "error"}, ctx]),
              ("rowState", [{"status": "unavailable"}, ctx]),
              ("rowState", [{"status": "ok"}, ctx]),                       # 창이 없는데 ok - grok 처럼 계정 한도가 없다
              ("rowState", [{"status": "no_data"}, ctx]),
              ("rowState", [{"status": "error", "failure_kind": "server"},
                            {**ctx, "hasWindows": True, "fromLastOk": True, "lastOkAgeS": 725}]))
    # (kind, 이름, note, 사유) - 이름은 막힘의 셋(Not connected · Login expired · Usage unavailable)이고 구체 사유는 보조 칸이다(D483)
    assert [(s["kind"], s["label"], s["note"], s["reason"]) for s in out] == [
        ("usage", None, None, None),
        ("sign-in", "Not connected", None, None),
        ("sign-in", "Not connected", None, None),
        ("waiting", "Usage unavailable", None, "Next check in 12m"),              # 한도가 아니라 사용량을 묻는 호출이 막힌 것이다
        ("waiting", "Usage unavailable", None, "Next check soon"),                # 1분이 남지 않았다 - `in 0m` 은 말이 되지 않는다
        ("error", "Usage unavailable", None, "Checked too often"),               # 지난 retry_at 은 말하지 않는다
        ("error", "Login expired", None, None),
        ("error", "Usage unavailable", None, "Network error"),
        ("error", "Usage unavailable", None, "Server error"),
        ("error", "Usage unavailable", None, "Unreadable response"),
        ("error", "Usage unavailable", None, "Lookup failed"),
        ("unavailable", "Usage unavailable", None, None),
        ("empty", "No account quota", None, None),
        ("empty", "No usage data yet", None, None),
        ("usage", "Usage unavailable", "Showing data from 12m ago", "Server error"),
    ]


def test_the_sidebar_row_and_the_account_problem_name_every_failure_the_same_way(tmp_path):
    """같은 입력을 두 함수에 먹여 이름과 사유가 갈라지지 않는지 잰다(리뷰 P3) - 로그인 만료 · 자격 없음 · 조회 실패 각각, 그리고 창이 `last_ok` 로 보이는 동안도."""
    retry = (NOW + timedelta(minutes=12, seconds=30)).isoformat()
    ctx = {"now": NOW_MS}
    inputs = [
        {"status": "no_auth"},
        {"status": "no_auth", "failure_kind": "missing-credentials"},
        {"status": "auth_expired", "failure_kind": "stale-token"},
        {"status": "auth_expired"},
        {"status": "error", "failure_kind": "stale-token"},
        {"status": "error", "failure_kind": "network"},
        {"status": "error", "failure_kind": "server"},
        {"status": "error", "failure_kind": "parse"},
        {"status": "error", "failure_kind": "rate-limited", "retry_at": retry},
        {"status": "error", "failure_kind": "rate-limited", "retry_at": (NOW - timedelta(minutes=1)).isoformat()},
        {"status": "error"},
        {"status": "unavailable"},
    ]
    calls = []
    for p in inputs:
        calls += [("rowState", [p, ctx]), ("accountProblem", [p, ctx]),
                  ("rowState", [p, {**ctx, "hasWindows": True, "fromLastOk": True, "lastOkAgeS": 60}])]
    out = _js(tmp_path, *calls)
    for i, p in enumerate(inputs):
        row, problem, stale = out[3 * i], out[3 * i + 1], out[3 * i + 2]
        assert problem is not None, p
        assert row["label"] == problem["label"], p                      # 사이드바 줄의 이름 = 계정 막힘의 이름
        assert row["reason"] == problem["reason"], p                    # 구체 사유도 같다
        if p["status"] not in ("no_auth", "unavailable"):               # 로그아웃 · 설치 안 됨은 옛 값을 들지 않는다(서버 `_LAST_OK_KINDS` 는 실패 종류가 있는 것만) - 그 조합은 없다
            assert stale["label"] == problem["label"] and stale["reason"] == problem["reason"], p      # 옛 값이 보이는 동안도
    assert {o["label"] for o in out[0::3]} == {"Not connected", "Login expired", "Usage unavailable"}   # 이름은 이 셋뿐이다


def test_account_problem_names_what_blocks_an_account_and_how_to_fix_it(tmp_path):
    retry = (NOW + timedelta(minutes=12, seconds=30)).isoformat()
    ctx = {"now": NOW_MS}
    live = [{"id": "session", "percent": 5}]
    out = _js(tmp_path,
              ("accountProblem", [{"status": "ok", "windows": live}, ctx]),
              ("accountProblem", [{"status": "ok", "failure_kind": "stale-token", "windows": live}, ctx]),   # 값이 나오면 실패 칸이 남아 있어도 막힘이 아니다
              ("accountProblem", [{"status": "no_data"}, ctx]),                                              # 아직 못 읽은 것은 막힘이 아니다
              ("accountProblem", [{"status": "unknown"}, ctx]),
              ("accountProblem", [{"status": "no_auth", "failure_kind": "missing-credentials"}, ctx]),
              ("accountProblem", [{"status": "auth_expired", "failure_kind": "stale-token"}, ctx]),
              ("accountProblem", [{"status": "auth_expired"}, ctx]),
              ("accountProblem", [{"status": "error", "failure_kind": "stale-token"}, ctx]),
              ("accountProblem", [{"status": "error", "failure_kind": "network"}, ctx]),
              ("accountProblem", [{"status": "error", "failure_kind": "rate-limited", "retry_at": retry}, ctx]),
              ("accountProblem", [{"status": "error"}, ctx]),
              ("accountProblem", [{"status": "unavailable"}, ctx]),
              ("accountProblem", [{"status": "auth_expired", "failure_kind": "stale-token", "windows": [],
                                   "last_ok": {"windows": [{"id": "session", "percent": 40}]}}, ctx]),     # 옛 값이 보여도 막힘은 막힘이다
              ("accountProblem", [None, ctx]), ("accountProblem", [[], ctx]), ("accountProblem", ["no_auth", ctx]))

    def shape(problem):
        return None if problem is None else (problem["kind"], problem["label"], problem["reason"], problem["fixes"])

    expired = ("login-expired", "Login expired", None, ["login", "change-folder"])
    assert [shape(p) for p in out] == [
        None, None, None, None,
        ("not-connected", "Not connected", None, ["login", "change-folder"]),
        expired, expired, expired,
        ("unavailable", "Usage unavailable", "Network error", ["retry"]),
        ("unavailable", "Usage unavailable", "Next check in 12m", []),                 # 그때까지 서버가 묻지 않는다 - 눌러도 아무 일이 없는 단추를 두지 않는다
        ("unavailable", "Usage unavailable", "Lookup failed", ["retry"]),
        ("unavailable", "Usage unavailable", None, ["retry"]),
        expired,
        None, None, None,
    ]
    assert all(p["hint"] for p in out if p)
    # 사이드바 줄(rowState)과 막힘 이름이 같은 낱말이다 - 한 곳(PROBLEM_LABEL)에서만 정한다
    names = _js(tmp_path, ("PROBLEM_LABEL", []))[0]
    assert names == {
        "not-connected": "Not connected",
        "login-expired": "Login expired",
        "plan-inactive": "Plan inactive",
        "refused": "Access refused",
        "limit-reached": "Limit reached",
        "unavailable": "Usage unavailable",
    }
    rows = _js(tmp_path,
               ("rowState", [{"status": "no_auth"}, ctx]),
               ("rowState", [{"status": "auth_expired", "failure_kind": "stale-token"}, ctx]),
               ("rowState", [{"status": "error", "failure_kind": "plan-inactive"}, ctx]),
               ("rowState", [{"status": "error", "failure_kind": "refused"}, ctx]),
               ("rowState", [{"status": "no_data", "closed": {"why": "limit", "until": None}}, ctx]),
               ("rowState", [{"status": "unavailable"}, ctx]))
    assert [r["label"] for r in rows] == [
        names["not-connected"], names["login-expired"], names["plan-inactive"],
        names["refused"], names["limit-reached"], names["unavailable"],
    ]


# ── 6. 행 조립 ────────────────────────────────────────────────────────
def _snapshot(**overrides):
    future = lambda h: _iso(timedelta(hours=h))  # noqa: E731
    snap = {
        "as_of": NOW.isoformat(),
        "providers": {
            "claude": {"status": "ok", "plan": "max", "windows": [
                {"label": "Session (5h)", "percent": 3, "resets_at": future(2), "severity": "normal"},
                {"label": "Weekly (all)", "percent": 34, "resets_at": future(76), "severity": "normal"}]},
            "codex": {"status": "ok", "plan": "pro", "windows": [{"label": "Weekly", "percent": 13, "resets_at": future(151)}]},
            "kimi": {"status": "ok", "windows": [], "account": {"status": "ok", "windows": [
                {"label": "Weekly", "percent": 71, "resets_at": future(30)}]}},
            "grok": {"status": "ok", "windows": []},
            "antigravity": {"status": "ok", "windows": [{"label": "Gemini · weekly", "percent": 5.4, "resets_at": future(100)}]},
        },
        "agents": [{"id": "a", "provider_id": "claude"}, {"id": "b", "provider_id": "codex"}, {"id": "c", "provider_id": "kimi"},
                   {"id": "d", "provider_id": "grok"}, {"id": "e", "provider_id": "antigravity"}, {"id": "del", "provider_id": None}],
    }
    snap.update(overrides)
    return snap


def test_provider_rows_are_worst_first_and_lines_need_a_percent(tmp_path):
    rows, split, summary = _js(tmp_path, ("providerRows", [_snapshot(), {"now": NOW_MS}]), ("sidebarLines", [[]]),
                               ("summaryText", [[], "used"]))
    assert [r["id"] for r in rows] == ["kimi", "claude", "codex", "antigravity", "grok"]   # 사용률 내림차순, 값 없는 grok 은 맨 끝
    kimi, claude, _codex, _agy, grok = rows
    assert kimi["percent"] == 71 and kimi["severity"] == "warning"       # 서버가 severity 를 안 줘도 70 이상이면 warning
    assert claude["percent"] == 34 and claude["tightest"]["label"] == "Weekly (all)" and claude["plan"] == "max"
    assert grok["line"] is False and grok["state"]["label"] == "No account quota" and grok["percent"] is None
    assert split == {"lines": [], "more": 0} and summary == "no usage data yet"


def test_sidebar_lines_cap_and_overflow(tmp_path):
    rows = _js(tmp_path, ("providerRows", [_snapshot(), {"now": NOW_MS}]))[0]
    lines, more = _js(tmp_path, ("sidebarLines", [rows]), ("sidebarLines", [rows, 2]))
    assert [r["id"] for r in lines["lines"]] == ["kimi", "claude", "codex", "antigravity"] and lines["more"] == 0
    assert [r["id"] for r in more["lines"]] == ["kimi", "claude"] and more["more"] == 2
    summary_used, summary_left = _js(tmp_path, ("summaryText", [rows, "used"]), ("summaryText", [rows, "left"]))
    assert summary_used.startswith("Kimi 71% used, Claude 34% used")
    assert summary_left.startswith("Kimi 29% left, Claude 66% left")


def test_only_roster_linked_providers_appear_and_a_missing_roster_falls_back_to_windows(tmp_path):
    linked_only = _snapshot(agents=[{"id": "a", "provider_id": "claude"}])
    no_roster = _snapshot()
    del no_roster["agents"]
    rows_a, rows_b = _js(tmp_path, ("providerRows", [linked_only, {"now": NOW_MS}]), ("providerRows", [no_roster, {"now": NOW_MS}]))
    assert [r["id"] for r in rows_a] == ["claude"]
    assert [r["id"] for r in rows_b] == ["kimi", "claude", "codex", "antigravity"]       # 창이 있는 것만(grok 은 빠진다)


def test_stale_values_and_last_ok(tmp_path):
    snap = _snapshot()
    snap["providers"]["claude"]["cache_age_seconds"] = 90.0
    snap["providers"]["codex"]["cache_age_seconds"] = 900.0
    snap["providers"]["kimi"] = {"status": "error", "failure_kind": "rate-limited", "windows": [],
                                 "retry_at": (NOW + timedelta(minutes=12)).isoformat(),
                                 "last_ok": {"windows": [{"label": "Weekly", "percent": 71, "resets_at": _iso(timedelta(hours=30))}],
                                             "as_of": (NOW - timedelta(minutes=12)).isoformat(), "plan": "Kimi Code"}}
    fresh, aged = _js(tmp_path, ("providerRows", [snap, {"now": NOW_MS, "at": NOW_MS}]),
                      ("providerRows", [snap, {"now": NOW_MS + 4 * MIN, "at": NOW_MS}]))
    by = {r["id"]: r for r in fresh}
    assert by["claude"]["stale"] is False and by["claude"]["ageSeconds"] == 90.0
    assert by["codex"]["stale"] is True and by["codex"]["ageSeconds"] == 900.0           # 캐시 나이가 5분을 넘었다
    kimi = by["kimi"]
    assert kimi["fromLastOk"] is True and kimi["stale"] is True and kimi["percent"] == 71 and kimi["line"] is True
    assert kimi["state"]["note"] == "Showing data from 12m ago"
    assert kimi["state"]["label"] == "Usage unavailable" and kimi["state"]["reason"].startswith("Next check in 12m")
    assert kimi["plan"] == "Kimi Code"
    # 읽기가 실패해 낡아가는 동안에도 나이는 쌓인다 - 4분 뒤 claude(90초)는 5분을 넘는다
    assert {r["id"]: r["stale"] for r in aged}["claude"] is True


def test_last_ok_windows_that_already_reset_are_dropped(tmp_path):
    snap = _snapshot()
    snap["providers"]["kimi"] = {"status": "error", "failure_kind": "network", "windows": [],
                                 "last_ok": {"windows": [{"percent": 71, "resets_at": _iso(timedelta(hours=-1))}],
                                             "as_of": (NOW - timedelta(minutes=5)).isoformat()}}
    rows = _js(tmp_path, ("providerRows", [snap, {"now": NOW_MS}]))[0]
    kimi = next(r for r in rows if r["id"] == "kimi")
    # 옛 71% 는 줄이 아니다. 마지막 성공값 뒤에 리셋됐으니 사용량을 모른다 - 그 읽기의 나이와 지금의 실패 사유를 함께 든다
    assert kimi["line"] is False and kimi["percent"] is None and kimi["expired"] is True
    assert kimi["state"] == {"kind": "expired", "label": "Unknown, last read 5m ago", "note": "Network error"}


def test_strange_responses_yield_no_rows_and_never_throw(tmp_path):
    out = _js(tmp_path,
              ("providerRows", [[], {}]), ("providerRows", [None, {}]), ("providerRows", ["text", {}]),
              ("providerRows", [{"providers": []}, {}]), ("providerRows", [{"providers": None}, {}]),
              ("providerRows", [{"providers": {"claude": None, "codex": "x", "kimi": []}}, {"now": NOW_MS}]),
              ("providerRows", [{"providers": {"claude": {"windows": "nope"}}, "agents": "nope"}, {"now": NOW_MS}]),
              ("providerRows", [{"providers": {"mystery": {"status": "ok", "windows": [{"percent": 20}]}}}, {"now": NOW_MS}]))
    assert out[:5] == [[], [], [], [], []]
    assert out[5] == [] and out[6] == []                          # 창이 없고 로스터 정보도 없다 - 보일 게 없다
    assert [r["id"] for r in out[7]] == ["mystery"] and out[7][0]["name"] == "Mystery"       # 모르는 프로바이더도 이름은 가진다


def test_parse_iso_ms_treats_a_missing_zone_as_utc(tmp_path):
    out = _js(tmp_path, ("parseIsoMs", ["2026-10-01T12:00:00"]), ("parseIsoMs", ["2026-10-01T12:00:00Z"]),
              ("parseIsoMs", ["2026-10-01T21:00:00+09:00"]), ("parseIsoMs", ["nope"]), ("parseIsoMs", [None]), ("parseIsoMs", [""]))
    assert out == [NOW_MS, NOW_MS, NOW_MS, None, None, None]


def test_stale_flips_at_five_minutes_with_no_reset_time_and_no_new_read(tmp_path):
    """리셋 시각을 가진 창이 없고 읽기가 계속 실패해도(`at` 이 그대로) 시계가 가면 5분 뒤 묵음이 된다 - 시계는 주입한다.
    화면은 보이는 동안 1분 틱으로 `now` 를 다시 읽어 이 계산을 다시 돌린다(스펙이 그 배선을 잰다)."""
    snap = {"providers": {"claude": {"status": "ok", "windows": [{"label": "Weekly (all)", "percent": 34}]}},
            "agents": [{"id": "a", "provider_id": "claude"}]}
    offsets = [0, 4 * MIN, 5 * MIN, 5 * MIN + 1_000, 6 * MIN]
    out = _js(tmp_path, *[("providerRows", [snap, {"now": NOW_MS + off, "at": NOW_MS}]) for off in offsets])
    claude = [rows[0] for rows in out]
    assert [r["stale"] for r in claude] == [False, False, False, True, True]        # 정확히 300초는 아직 아니다(문턱은 초과)
    assert [r["ageSeconds"] for r in claude] == [0, 240, 300, 301, 360]
    assert all(r["percent"] == 34 and r["line"] is True for r in claude)             # 묵음일 뿐 값은 그대로다

# ── 7. 계정 행(accounts[]) ─────────────────────────────────────────────
def _assert_no_email_in_names(rows):
    """D703 - 꼬리 · 이름은 레일 툴팁 · 사용량 창 · 접근 이름에 실리는 바깥 표면이다. 그 행 메일의 앞부분도 `@` 도 들지 않는다."""
    assert rows
    for r in rows:
        local = (r.get("email") or "").strip().split("@")[0].lower()
        for key in ("tag", "title"):
            text = str(r.get(key) or "").lower()
            assert "@" not in text and not (len(local) >= 3 and local in text), (r["id"], key, text)


def _accounts_snapshot():
    """기본 계정 다섯(서버의 `_default_account` 꼴) + Claude 추가 계정 하나. 메일 · 숫자는 지어낸 값이다."""
    future = lambda h: _iso(timedelta(hours=h))  # noqa: E731
    snap = _snapshot()
    snap["accounts"] = [
        {"id": "claude", "vendor": "claude", "label": None, "default": True, "email": "ada@example.com", "plan": "max",
         "status": "ok", "as_of": NOW.isoformat(), "windows": [
             {"id": "session", "label": "Session (5h)", "percent": 3, "resets_at": future(2), "severity": "normal"},
             {"id": "weekly", "label": "Weekly (all)", "percent": 34, "resets_at": future(76), "severity": "normal"}]},
        {"id": "claude:work", "vendor": "claude", "label": "Work", "default": False, "email": None, "plan": "pro",
         "status": "ok", "as_of": NOW.isoformat(), "windows": [
             {"id": "session", "label": "Session (5h)", "percent": 82, "resets_at": future(1), "severity": "warning"}]},
        {"id": "codex", "vendor": "codex", "label": None, "default": True, "email": "ada@example.com", "plan": "pro",
         "status": "ok", "as_of": NOW.isoformat(), "windows": [{"id": "weekly", "label": "Weekly", "percent": 13, "resets_at": future(151)}]},
        {"id": "kimi", "vendor": "kimi", "label": None, "default": True, "email": None, "plan": None, "status": "ok",
         "as_of": NOW.isoformat(), "windows": [{"id": "Weekly", "label": "Weekly", "percent": 71, "resets_at": future(30)}]},
        {"id": "grok", "vendor": "grok", "label": None, "default": True, "email": None, "plan": None, "status": "unknown",
         "as_of": None, "windows": []},
        {"id": "antigravity", "vendor": "antigravity", "label": None, "default": True, "email": None, "plan": None,
         "status": "ok", "as_of": NOW.isoformat(), "windows": [{"id": "g", "label": "Gemini · weekly", "percent": 5.4, "resets_at": future(100)}]},
    ]
    return snap


def test_accounts_of_falls_back_to_one_default_account_per_provider(tmp_path):
    snap = _snapshot()
    accounts, rows_p, rows_a = _js(tmp_path, ("accountsOf", [snap]), ("providerRows", [snap, {"now": NOW_MS}]),
                                   ("accountRows", [snap, {"now": NOW_MS}]))
    assert [a["id"] for a in accounts] == ["claude", "codex", "kimi", "grok", "antigravity"]
    assert all(a["default"] is True and a["email"] is None and a["vendor"] == a["id"] for a in accounts)
    kimi = next(a for a in accounts if a["id"] == "kimi")
    assert "account" not in kimi and [w["percent"] for w in kimi["windows"]] == [71]      # 창은 서버 `_windows_of` 의 자리에서
    # 옛 응답의 계정 행은 프로바이더 행과 같다 - id · 순서 · 퍼센트 · 상태
    pick = lambda rows: [(r["id"], r["name"], r["percent"], r["line"], r["state"]["label"], r["plan"]) for r in rows]  # noqa: E731
    assert pick(rows_a) == pick(rows_p)
    assert all(r["tag"] is None and r["title"] == r["name"] and r["isDefault"] is True for r in rows_a)


def test_account_rows_are_per_account_worst_first_with_tags_only_when_a_vendor_has_several(tmp_path):
    rows, summary = _js(tmp_path, ("accountRows", [_accounts_snapshot(), {"now": NOW_MS}]),
                        ("summaryText", [_js(tmp_path, ("accountRows", [_accounts_snapshot(), {"now": NOW_MS}]))[0], "used"]))
    assert [r["id"] for r in rows] == ["claude:work", "kimi", "claude", "codex", "antigravity", "grok"]
    by = {r["id"]: r for r in rows}
    # 숫자는 계정마다 - 두 Claude 계정이 합쳐지거나 서로의 창을 갖지 않는다
    assert by["claude"]["percent"] == 34 and by["claude:work"]["percent"] == 82
    assert by["claude:work"]["vendor"] == "claude" and by["claude:work"]["name"] == "Claude" and by["claude:work"]["isDefault"] is False
    assert by["claude"]["email"] == "ada@example.com" and by["claude:work"]["email"] is None
    assert by["claude"]["tag"] == "default" and by["claude:work"]["tag"] == "Work"                   # 이름표, 없으면 기본 계정은 default - 메일 앞부분이 아니다(D703)
    assert by["claude:work"]["title"] == "Claude (Work)"
    assert by["codex"]["tag"] is None and by["codex"]["title"] == "Codex"                            # 계정이 하나인 벤더는 꼬리가 없다
    assert by["grok"]["line"] is False and by["grok"]["percent"] is None                             # 모르는 쿼터는 0 이 아니다
    assert summary.startswith("Claude (Work) 82% used, Kimi 71% used, Claude (default) 34% used")
    assert "ada" not in summary
    _assert_no_email_in_names(rows)


def test_extra_accounts_show_without_a_roster_link_but_default_accounts_follow_the_roster(tmp_path):
    snap = _accounts_snapshot()
    snap["agents"] = [{"id": "b", "provider_id": "codex"}]
    no_roster = _accounts_snapshot()
    del no_roster["agents"]
    linked, bare = _js(tmp_path, ("accountRows", [snap, {"now": NOW_MS}]), ("accountRows", [no_roster, {"now": NOW_MS}]))
    assert [r["id"] for r in linked] == ["claude:work", "codex"]          # 더한 계정은 늘, 기본 계정은 연결된 벤더만
    assert linked[0]["tag"] is None                                       # 보이는 Claude 계정이 하나면 꼬리가 없다
    assert [r["id"] for r in bare] == ["claude:work", "kimi", "claude", "codex", "antigravity"]   # 로스터가 없으면 창이 있는 기본 계정만


def test_extra_account_states_and_tags(tmp_path):
    snap = _accounts_snapshot()
    snap["accounts"] += [
        {"id": "codex:spare", "vendor": "codex", "label": None, "default": False, "email": None, "plan": None,
         "status": "no_auth", "windows": []},
        {"id": "kimi:lab", "vendor": "kimi", "label": None, "default": False, "email": None, "plan": None,
         "status": "error", "failure_kind": "rate-limited", "retry_at": (NOW + timedelta(minutes=12)).isoformat(), "windows": [],
         "last_ok": {"windows": [{"label": "Weekly", "percent": 40, "resets_at": _iso(timedelta(hours=30))}],
                     "as_of": (NOW - timedelta(minutes=12)).isoformat(), "plan": "Kimi Code"}},
    ]
    rows = _js(tmp_path, ("accountRows", [snap, {"now": NOW_MS}]))[0]
    by = {r["id"]: r for r in rows}
    assert by["codex:spare"]["state"]["kind"] == "sign-in" and by["codex:spare"]["line"] is False
    assert by["codex:spare"]["tag"] == "2" and by["codex"]["tag"] == "default"                     # 이름표가 없는 추가 계정은 순번(2 부터), 기본 계정은 메일을 알아도 default
    lab = by["kimi:lab"]
    assert lab["fromLastOk"] is True and lab["percent"] == 40 and lab["plan"] == "Kimi Code"
    assert lab["state"]["label"] == "Usage unavailable" and lab["state"]["reason"].startswith("Next check in 12m")
    assert lab["tag"] == "2" and lab["title"] == "Kimi (2)"
    assert by["kimi"]["tag"] == "default"
    _assert_no_email_in_names(rows)


def test_extra_accounts_without_a_label_count_from_two_in_id_order(tmp_path):
    """D703 - 이름표 없는 추가 계정의 순번은 id 차례다. 행의 차례(최악순)가 바뀌어도 같은 계정은 같은 순번이고, 이름표가 있는 계정은 세지 않는다.
    메일을 이름표로 적은 계정은 이름표가 없는 것으로 본다 - 이름표는 레일 툴팁 · 사용량 창에 그대로 실린다."""
    weekly = lambda percent: [{"id": "weekly", "label": "Weekly", "percent": percent, "resets_at": _iso(timedelta(days=2))}]  # noqa: E731
    acct = lambda ident, percent, **extra: {"id": ident, "vendor": "codex", "label": None, "default": False, "email": None,  # noqa: E731
                                            "plan": None, "status": "ok", "as_of": NOW.isoformat(), "windows": weekly(percent), **extra}
    for low, high in ((10, 90), (90, 10)):
        snap = {"accounts": [acct("codex", 50, default=True, email="self.owner@example.com"), acct("codex:zeta", low, email="zed.person@example.com"),
                             acct("codex:alpha", high, email="alfa.person@example.com"), acct("codex:named", 30, label="Team"),
                             acct("codex:mailed", 20, label="work.mailbox@example.com")]}
        rows = _js(tmp_path, ("accountRows", [snap, {"now": NOW_MS}]))[0]
        assert {r["id"]: r["tag"] for r in rows} == {"codex": "default", "codex:alpha": "2", "codex:mailed": "3", "codex:zeta": "4",
                                                    "codex:named": "Team"}, (low, high)
        assert next(r for r in rows if r["id"] == "codex:mailed")["label"] is None
        _assert_no_email_in_names(rows)
        assert not any("mailbox" in str(r.get(key)) for r in rows for key in ("tag", "title", "label"))


def test_group_by_vendor_keeps_first_appearance_order(tmp_path):
    rows = _js(tmp_path, ("accountRows", [_accounts_snapshot(), {"now": NOW_MS}]))[0]
    groups, raw = _js(tmp_path, ("groupByVendor", [rows]), ("groupByVendor", [_accounts_snapshot()["accounts"]]))
    assert [(g["vendor"], [i["id"] for i in g["items"]]) for g in groups] == [
        ("claude", ["claude:work", "claude"]), ("kimi", ["kimi"]), ("codex", ["codex"]),
        ("antigravity", ["antigravity"]), ("grok", ["grok"])]
    assert [g["vendor"] for g in raw] == ["claude", "codex", "kimi", "grok", "antigravity"] and raw[0]["name"] == "Claude"
    assert _js(tmp_path, ("groupByVendor", [None]), ("groupByVendor", [[None, {"vendor": ""}, "x"]])) == [[], []]


def test_subscription_rows_put_one_subscription_on_one_row(tmp_path):
    """레일의 행은 구독 계정마다 하나다(2026-11-06) - 응답의 계정 칸은 자격 폴더마다라(기본 홈 · 폴더를 따로 가진 에이전트마다 `agent-<id>`) 같은 구독에
    로그인한 폴더 둘이 두 행이 됐다. 벤더와 메일(앞뒤 공백 · 대소문자 무시)이 같으면 한 행이고, 둘 다 아는 플랜이 다르면(같은 메일의 다른 좌석) 묶지 않으며,
    메일을 모르면 신원을 몰라 묶지 않는다. 숫자는 가장 믿을 만한 읽기(줄 > 묵지 않음 > 젊음), id · 자리는 기본 계정(없으면 id 차례의 첫 행)이다."""
    weekly = lambda percent: [{"id": "weekly", "label": "Weekly (all)", "percent": percent, "resets_at": _iso(timedelta(days=2))}]  # noqa: E731
    acct = lambda ident, vendor, **extra: {"id": ident, "vendor": vendor, "label": None, "default": False, "email": None, "plan": None,  # noqa: E731
                                           "status": "ok", "as_of": NOW.isoformat(), **extra}
    snap = {"accounts": [
        acct("claude", "claude", default=True, email="owner@example.com", plan="max", cache_age_seconds=400, windows=weekly(38)),
        acct("claude:agent-claude-2", "claude", label="Claude 2", email=" Owner@Example.com ", plan="Max", windows=weekly(40)),
        acct("claude:agent-team", "claude", label="Team seat", email="owner@example.com", plan="team", windows=weekly(75)),
        acct("claude:lab", "claude", label="lab", windows=weekly(10)),
        acct("claude:spare", "claude", label="spare", windows=weekly(12)),
        acct("codex", "codex", default=True, email="owner@example.com", windows=weekly(20)),
        acct("codex:b", "codex", email="pair@example.com", windows=weekly(30)),
        acct("codex:a", "codex", email="pair@example.com", windows=[]),
    ], "agents": [
        {"id": "claude", "name": "Claude Code", "provider_id": "claude", "account_id": "claude"},
        {"id": "study-tutor", "name": "Study Tutor", "provider_id": "claude", "account_id": "claude"},
        {"id": "claude-2", "name": "Claude Two", "provider_id": "claude", "account_id": "claude:agent-claude-2"},
        {"id": "team", "name": "Team Agent", "provider_id": "claude", "account_id": "claude:agent-team"},
        {"id": "codex", "name": "Codex", "provider_id": "codex", "account_id": "codex"},
        {"id": "kimi", "name": "Kimi", "provider_id": "kimi", "account_id": None},
        "noise", {"name": "Ghost", "account_id": "claude:nowhere"},
    ]}
    rows = _js(tmp_path, ("accountRows", [snap, {"now": NOW_MS}]))[0]
    assert len(rows) == 8                                                                          # 폴더마다 한 행 - 묶기 전
    merged, odd = _js(tmp_path, ("subscriptionRows", [rows, snap]),
                      ("subscriptionRows", [[None, 3, {"id": "x"}, {"vendor": "claude"}], None]))
    by = {r["id"]: r for r in merged}
    assert sorted(by) == ["claude", "claude:agent-team", "claude:lab", "claude:spare", "codex", "codex:a"]
    claude = by["claude"]
    # 같은 메일 · 같은 플랜의 두 폴더 - 기본 계정이 자리를 잡고 숫자는 묵지 않은 읽기(40, 기본 홈의 38 은 400초 묵었다)
    assert claude["accounts"] == ["claude", "claude:agent-claude-2"] and claude["percent"] == 40 and claude["stale"] is False
    assert claude["isDefault"] is True and claude["email"] == "owner@example.com" and claude["label"] is None
    assert claude["agents"] == ["Claude Code", "Study Tutor", "Claude Two"]                         # 응답의 account_id 가 가리키는 에이전트만, 로스터 차례
    assert claude["tag"] == "default" and claude["title"] == "Claude (default)"                     # 묶인 행은 이름표를 떼고 default · 순번으로 꼬리를 단다(메일이 아니다)
    assert by["claude:agent-team"]["accounts"] == ["claude:agent-team"] and by["claude:agent-team"]["percent"] == 75   # 플랜이 다르면 다른 좌석
    assert by["claude:agent-team"]["agents"] == ["Team Agent"] and by["claude:agent-team"]["title"] == "Claude (Team seat)"
    assert by["claude:lab"]["agents"] == [] and by["claude:spare"]["percent"] == 12                 # 메일을 모르면 묶지 않는다
    assert by["codex"]["accounts"] == ["codex"] and by["codex"]["tag"] == "default"                # 다른 벤더는 메일이 같아도 따로다
    pair = by["codex:a"]
    # 기본 계정이 없으면 id 차례의 첫 행이 자리를 잡고(읽기가 바뀌어도 칸이 그대로), 숫자는 줄이 있는 읽기
    assert pair["accounts"] == ["codex:a", "codex:b"] and pair["percent"] == 30 and pair["line"] is True and pair["tag"] == "2"
    assert [r["percent"] for r in merged] == sorted([r["percent"] for r in merged], reverse=True)  # 최악순
    assert odd == []
    _assert_no_email_in_names(rows + merged)


def test_subscription_rows_take_the_newest_observation_and_never_guess_a_seat(tmp_path):
    """Codex 2회차 P2 둘(PR #418). (1) 묶음의 대표는 관측이 가장 새로운 읽기다 - 조회 나이만 재면 어제 관측(10%)을 방금 다시 읽은 폴더가 1분 전 관측(90%)을
    10초 전에 읽은 폴더를 이겼다. 마지막 성공값끼리면 그 성공값의 시각으로 잰다. (2) 같은 메일에 아는 플랜이 둘 이상이면 플랜을 모르는 행은 어느 좌석의 것인지
    몰라 따로 서고, 아는 플랜이 하나면 그 좌석에 든다 - 행의 차례(최악순)가 바뀌어도 같은 답이다."""
    future = lambda days: _iso(timedelta(days=days))  # noqa: E731
    weekly = lambda percent: [{"id": "weekly", "label": "Weekly", "percent": percent, "resets_at": future(2)}]  # noqa: E731
    acct = lambda ident, vendor, **extra: {"id": ident, "vendor": vendor, "label": None, "default": False, "email": "x@y.z", "plan": None,  # noqa: E731
                                           "status": "ok", **extra}
    failing = lambda ident, percent, minutes_ago: acct(ident, "kimi", status="error", windows=[], last_ok={  # noqa: E731
        "windows": weekly(percent), "as_of": _iso(-timedelta(minutes=minutes_ago)), "plan": None})
    seats = lambda pro, team: [acct("cursor:pro", "cursor", email="s@s.s", plan="pro", as_of=NOW.isoformat(), windows=weekly(pro)),  # noqa: E731
                               acct("cursor:team", "cursor", email="s@s.s", plan="Team", as_of=NOW.isoformat(), windows=weekly(team)),
                               acct("cursor:x", "cursor", email="S@s.s", as_of=NOW.isoformat(), windows=weekly(50))]
    snap = {"accounts": [
        acct("codex:idle", "codex", as_of=_iso(-timedelta(days=1)), cache_age_seconds=0, windows=weekly(10)),
        acct("codex:busy", "codex", email="X@y.z", as_of=_iso(-timedelta(minutes=1)), cache_age_seconds=10, windows=weekly(90)),
        failing("kimi:old", 90, 20), failing("kimi:new", 10, 2),
        acct("grok:pro", "grok", plan="pro", as_of=NOW.isoformat(), windows=weekly(30)),
        acct("grok:x", "grok", as_of=NOW.isoformat(), windows=weekly(60)),
    ]}
    rows = _js(tmp_path, ("accountRows", [snap, {"now": NOW_MS}]))[0]
    assert [r["observedAt"] for r in rows if r["id"] == "codex:idle"] == [NOW_MS - DAY]               # 관측 시각은 응답의 as_of
    merged = _js(tmp_path, ("subscriptionRows", [rows, snap, {"now": NOW_MS}]))[0]
    by = {r["id"]: r for r in merged}
    assert by["codex:busy"]["percent"] == 90 and by["codex:busy"]["accounts"] == ["codex:busy", "codex:idle"]   # 어제 관측이 1분 전 관측을 덮지 않는다
    assert by["kimi:new"]["percent"] == 10 and by["kimi:new"]["fromLastOk"] is True                 # 2분 전 성공값이 20분 전 성공값을 이긴다
    assert by["grok:pro"]["accounts"] == ["grok:pro", "grok:x"] and by["grok:pro"]["percent"] == 30   # 아는 플랜이 하나면 그 좌석
    # 아는 플랜이 둘이면 모르는 행은 따로 - 퍼센트를 뒤바꿔(최악순이 바뀌어도) 묶음은 같다
    for pro, team in ((30, 70), (70, 30)):
        seat_snap = {"accounts": seats(pro, team)}
        seat_rows = _js(tmp_path, ("accountRows", [seat_snap, {"now": NOW_MS}]))[0]
        groups = _js(tmp_path, ("subscriptionRows", [seat_rows, seat_snap, {"now": NOW_MS}]))[0]
        assert sorted(tuple(r["accounts"]) for r in groups) == [("cursor:pro",), ("cursor:team",), ("cursor:x",)], (pro, team)


def test_the_observation_time_is_the_shown_windows_own_when_it_has_one(tmp_path):
    """Codex 3회차 P2(PR #418) - Claude 의 statusLine 피드가 새로 오면 서버(`_merge_claude_feed`)는 감싸는 `as_of` 를 피드 시각으로 바꾸지만, 피드에 없는
    OAuth 창은 제 옛 관측 시각(창의 `as_of`)을 지닌 채 남는다. 줄에 오른 창이 그 옛 창이면 행의 관측 시각도 그 창의 것이다 - 감싸는 시각을 쓰면 20분 묵은 80% 가
    다른 폴더의 1분 전 90% 를 이겼다. 창에 시각이 없으면 예전처럼 응답의 `as_of` 다."""
    window = lambda wid, percent, hours, **extra: {"id": wid, "label": wid, "percent": percent, "resets_at": _iso(timedelta(hours=hours)), **extra}  # noqa: E731
    snap = {"accounts": [
        {"id": "claude", "vendor": "claude", "label": None, "default": True, "email": "o@x.io", "plan": "max", "status": "ok",
         "as_of": NOW.isoformat(), "windows": [window("session", 10, 3),
                                               window("weekly_opus", 80, 48, as_of=_iso(-timedelta(minutes=20)))]},
        {"id": "claude:agent-b", "vendor": "claude", "label": "B", "default": False, "email": "o@x.io", "plan": "max", "status": "ok",
         "as_of": _iso(-timedelta(minutes=1)), "windows": [window("weekly", 90, 48)]},
    ], "agents": [{"id": "claude", "provider_id": "claude", "account_id": "claude"}]}
    rows = _js(tmp_path, ("accountRows", [snap, {"now": NOW_MS}]))[0]
    by = {r["id"]: r for r in rows}
    assert by["claude"]["percent"] == 80 and by["claude"]["observedAt"] == NOW_MS - 20 * MIN       # 줄에 오른 창(80%)의 시각
    assert by["claude:agent-b"]["observedAt"] == NOW_MS - MIN                                       # 창에 시각이 없으면 응답의 as_of
    merged = _js(tmp_path, ("subscriptionRows", [rows, snap, {"now": NOW_MS}]))[0]
    assert [(r["id"], r["percent"], r["accounts"]) for r in merged] == [("claude", 90, ["claude", "claude:agent-b"])]


def test_strange_account_lists_never_throw(tmp_path):
    base = {"providers": {"claude": {"status": "ok", "windows": [{"percent": 20}]}}}
    out = _js(tmp_path,
              ("accountRows", [{**base, "accounts": "nope"}, {"now": NOW_MS}]),          # 칸이 이상하면 프로바이더로
              ("accountRows", [{**base, "accounts": []}, {"now": NOW_MS}]),              # 비었으면(계정 층 실패) 프로바이더로
              ("accountRows", [{**base, "accounts": [None, 3, {"id": "x"}, {"vendor": "claude"}]}, {"now": NOW_MS}]),
              ("accountRows", [{"accounts": [{"id": "mystery:a", "vendor": "mystery", "default": False, "windows": "x"}]}, {"now": NOW_MS}]),
              ("accountRows", [None, {}]), ("accountsOf", [[]]), ("accountsOf", ["text"]))
    assert [[r["id"] for r in rows] for rows in out[:3]] == [["claude"], ["claude"], ["claude"]]
    assert [(r["id"], r["name"], r["line"]) for r in out[3]] == [("mystery:a", "Mystery", False)]
    assert out[4:] == [[], [], []]


# ── 8. 지금 쓸 수 있는 버킷(D198) ────────────────────────────────────────
def _w(wid, percent, hours=None, **extra):
    out = {"id": wid, "label": wid.title(), "percent": percent, **extra}
    if hours is not None:
        out["resets_at"] = _iso(timedelta(hours=hours))
    return out


def test_usable_now_folds_exhausted_scoped_buckets_and_blocks_on_common_ones(tmp_path):
    cases = [
        [_w("session", 12, 2), _w("weekly", 40, 70)],                                                 # 다 찬 것 없음 = 가장 빡빡한 창
        [_w("included", 40, 50), _w("auto", 20, 50, scope_families=["auto"]),
         _w("api", 100, 50, scope_families=["cursor-api"])],                                           # 범위 버킷만 다 참 → 접고 남은 것
        [_w("session", 100, 3), _w("weekly", 100, 30), _w("opus", 50, 30, scope_families=["claude-opus"])],  # 공통 창이 참 → 막힘
        [_w("flash", 100, 5, scope_families=["gemini-flash"]), _w("pro", 100, 2, scope_families=["gemini-pro"])],  # 전부 참
        [_w("included", 30, 50), _w("on_demand", 100, 50, account_only=True)],                       # on-demand 가 차도 막히지 않는다
        [_w("session", 100), _w("weekly", 100, 30)],                                                 # 막은 창의 리셋을 모른다
        [],
    ]
    out = _js(tmp_path, *[("usableNow", [ws]) for ws in cases])
    assert out[0]["window"]["id"] == "weekly" and out[0]["blocked"] is False and out[0]["exhausted"] == []
    assert out[1]["window"]["id"] == "included" and out[1]["blocked"] is False
    assert [w["id"] for w in out[1]["exhausted"]] == ["api"]
    assert out[2]["blocked"] is True and out[2]["window"]["percent"] == 100
    assert out[2]["usableAt"] == NOW_MS + 30 * HOUR        # 공통 창 둘이 모두 풀려야 다시 쓴다(가장 늦은 리셋)
    assert out[3]["blocked"] is True and out[3]["usableAt"] == NOW_MS + 2 * HOUR   # 범위 버킷만 있으면 가장 먼저 풀리는 것
    assert out[4]["window"]["id"] == "included" and out[4]["blocked"] is False
    assert out[5]["blocked"] is True and out[5]["usableAt"] is None
    assert out[6] is None


def test_usable_now_for_one_fixed_model_blocks_on_every_used_up_window(tmp_path):
    """에이전트 카드(`fixedModel`) — 창이 이미 그 모델에 걸리는 것뿐이라 다 찬 범위 창도 막는다(PR #111 Codex 리뷰의 P2).
    다시 쓸 수 있는 때는 다 찬 창이 모두 풀리는 가장 늦은 리셋이다. 옵션이 없으면(사이드바 · 계정 단위) 예전처럼 접는다."""
    model_used = [_w("session", 30, 2), _w("opus", 100, 30, scope_families=["claude-opus"])]
    two_used = [_w("included", 40, 50), _w("api", 100, 5, scope_families=["cursor-api"]), _w("weekly", 100, 20)]
    open_ = [_w("session", 12, 2), _w("opus", 60, 30, scope_families=["claude-opus"])]
    out = _js(tmp_path, ("usableNow", [model_used, {"fixedModel": True}]), ("usableNow", [model_used]),
              ("usableNow", [two_used, {"fixedModel": True}]), ("usableNow", [open_, {"fixedModel": True}]))
    assert out[0]["blocked"] is True and out[0]["window"]["id"] == "opus" and out[0]["usableAt"] == NOW_MS + 30 * HOUR
    assert out[1]["blocked"] is False and out[1]["window"]["id"] == "session"
    assert [w["id"] for w in out[1]["exhausted"]] == ["opus"]
    assert out[2]["blocked"] is True and out[2]["window"]["id"] == "weekly" and out[2]["usableAt"] == NOW_MS + 20 * HOUR
    assert out[3]["blocked"] is False and out[3]["window"]["id"] == "opus" and out[3]["exhausted"] == []


def test_sidebar_rows_show_the_usable_bucket_and_one_blocked_line(tmp_path):
    """Cursor 의 API 풀이 다 차도 줄은 남은 버킷의 퍼센트다. Claude 의 5시간 창이 차면 줄 하나가 100% 이고 꼬리가 읽는 `usableAt` 은 풀리는 때다."""
    snap = {"accounts": [
        {"id": "cursor", "vendor": "cursor", "default": True, "status": "ok", "as_of": NOW.isoformat(), "windows": [
            _w("included", 40, 50), _w("auto", 20, 50, scope_families=["auto"]),
            _w("api", 100, 50, scope_families=["cursor-api"])]},
        {"id": "claude", "vendor": "claude", "default": True, "status": "ok", "as_of": NOW.isoformat(), "windows": [
            _w("session", 100, 3), _w("weekly", 35, 70)]},
    ], "agents": [{"id": "a", "provider_id": "cursor"}, {"id": "b", "provider_id": "claude"}]}
    rows = _js(tmp_path, ("accountRows", [snap, {"now": NOW_MS}]))[0]
    by = {r["id"]: r for r in rows}
    cursor, claude = by["cursor"], by["claude"]
    assert cursor["percent"] == 40 and cursor["blocked"] is False and cursor["line"] is True
    assert cursor["tightest"]["id"] == "api"                      # 서버 parity 의 가장 빡빡한 창은 그대로 들고 있다
    assert [w["id"] for w in cursor["exhausted"]] == ["api"]
    assert claude["blocked"] is True and claude["percent"] == 100 and claude["severity"] == "critical"
    assert claude["usableAt"] == NOW_MS + 3 * HOUR


# ── Del 의 월간 한도(D581) — 금액 창은 다른 구독처럼 읽고 쓴 금액 대 남은 금액을 더 말한다 ─────────────
def _monthly(used, limit=20.0, **extra):
    percent = round(min(100.0, used / limit * 100), 1)
    return {"id": "monthly", "label": "Monthly", "percent": percent, "resets_at": "2026-11-01T00:00:00Z",
            "used": used, "limit": limit, "remaining": round(max(0.0, limit - used), 2), "unit": "usd", **extra}


def test_spend_text_says_spent_of_the_quota_and_what_is_left(tmp_path):
    out = _js(tmp_path, ("spendText", [_monthly(8.0)]), ("spendText", [_monthly(20.0)]),
              ("spendText", [_monthly(3.0, remaining=None)]),
              ("spendText", [{"id": "weekly", "percent": 30, "used": 120, "limit": 400, "remaining": 280}]),   # kimi 의 개수 창
              ("spendText", [{"id": "monthly", "unit": "usd", "percent": None, "used": None, "limit": 20.0}]))
    assert out == ["$8.00 of $20.00 spent · $12.00 left", "$20.00 of $20.00 spent · $0.00 left",
                   "$3.00 of $20.00 spent · $17.00 left", None, None]


def test_dels_quota_is_its_own_account_row_on_the_rail(tmp_path):
    snapshot = {"providers": {}, "agents": [{"id": "del", "provider_id": "del"}],
                "accounts": [{"id": "del", "vendor": "del", "default": True, "email": None, "label": "GPT-6 Luna (OpenRouter)",
                              "plan": "Monthly quota", "kind": "quota", "status": "ok", "as_of": NOW.isoformat(),
                              "windows": [_monthly(8.0)]}]}
    [rows] = _js(tmp_path, ("accountRows", [snapshot, {"now": NOW_MS, "at": NOW_MS}]))
    assert [(r["id"], r["name"], r["plan"], r["percent"], r["label"]) for r in rows] == [
        ("del", "Del", "Monthly quota", 40, "GPT-6 Luna (OpenRouter)")]


def test_subscription_rows_keeps_shared_by_when_email_stripping_causes_duplicate_names(tmp_path):
    """D703 - 메일을 걷은 뒤 서로 다른 에이전트가 같은 이름으로 겹쳐도 id 기준으로 구분해 `Shared by` 가 유지되고 메일은 남지 않는다."""
    snap = {
        "accounts": [
            {"id": "claude", "vendor": "claude", "default": True, "label": None, "email": "shared@example.com", "plan": "max",
             "status": "ok", "as_of": NOW.isoformat(), "windows": [_w("weekly", 30, 48)]},
            {"id": "claude:agent-claude-work", "vendor": "claude", "default": False, "label": "shared@example.com", "email": "shared@example.com",
             "plan": "max", "status": "ok", "as_of": NOW.isoformat(), "windows": [_w("weekly", 30, 48)]},
        ],
        "agents": [
            {"id": "claude", "name": "Claude", "provider_id": "claude", "account_id": "claude"},
            {"id": "claude-work", "name": "Claude · shared@example.com", "provider_id": "claude", "account_id": "claude:agent-claude-work"},
        ],
    }
    rows = _js(tmp_path, ("accountRows", [snap, {"now": NOW_MS}]))[0]
    merged = _js(tmp_path, ("subscriptionRows", [rows, snap, {"now": NOW_MS}]))[0]
    assert len(merged) == 1
    assert merged[0]["agents"] == ["Claude", "Claude (claude-work)"]
    assert all("@" not in name for name in merged[0]["agents"])


def test_antigravity_auth_expired_shows_login_expired_and_disabled_shows_no_problem(tmp_path):
    """Antigravity 인증 실패는 'Login expired' 로, 비활성 프로바이더는 막힘 없음으로 표시된다."""
    retry = (NOW + timedelta(minutes=5)).isoformat()
    ctx = {"now": NOW_MS}
    expired = {"id": "antigravity", "vendor": "antigravity", "status": "auth_expired",
               "failure_kind": "stale-token", "error": "Sign in to Antigravity again",
               "retry_at": retry, "windows": []}
    disabled = {"id": "antigravity", "vendor": "antigravity", "status": "no_data",
                "disabled": True, "windows": []}
    row_exp, prob_exp, row_dis, prob_dis = _js(
        tmp_path,
        ("rowState", [expired, ctx]),
        ("accountProblem", [expired, ctx]),
        ("rowState", [disabled, ctx]),
        ("accountProblem", [disabled, ctx]),
    )
    assert row_exp["kind"] == "error" and row_exp["label"] == "Login expired"
    assert prob_exp["kind"] == "login-expired" and prob_exp["label"] == "Login expired"
    assert row_dis["kind"] == "empty" and prob_dis is None
