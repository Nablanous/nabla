"""사람 말 시각 — `frontend/src/lib/format.js` 의 `fmtWhen` 을 node 로 불러 표로 잰다(ui-overhaul C12, UI8).

`Today 14:02` · `Yesterday 09:15` · `Oct 21` · `Oct 21, 2025`. 브라우저 시간대의 24시간제이고 로캘을 타지 않는다. 시험은 날짜를 로컬 구성요소로 짓기 때문에
기계의 시간대가 무엇이든 같은 답이 나온다. node 가 없으면 skip 이다(`NABLA_REQUIRE_FRONTEND_TOOLS` 가 있으면 실패).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "lib" / "format.js"

# 입력의 [년, 월(1~12), 일, 시, 분] 은 로컬 구성요소로 짓고, 문자열 · 숫자 · null 은 그대로 부른다
RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
const build = (v) => (Array.isArray(v) ? new Date(v[0], v[1] - 1, v[2], v[3] ?? 0, v[4] ?? 0, v[5] ?? 0).getTime() : v)
process.stdout.write(JSON.stringify(calls.map(([iso, now]) => {
  // 배열 -> 그 로컬 순간의 ISO(Z) 문자열, {ms: 배열} -> 그 순간의 epoch ms 숫자, 그 밖은 그대로
  const a = Array.isArray(iso) ? new Date(build(iso)).toISOString() : (iso && typeof iso === 'object' ? build(iso.ms) : iso)
  return mod.fmtWhen(a, build(now))
})))
"""

NOW = [2026, 10, 23, 15, 30]


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _when(tmp_path, *rows):
    runner = tmp_path / "when.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([list(r) for r in rows]), encoding="utf-8")
    proc = subprocess.run([_node(), str(runner), str(MODULE), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_today_and_yesterday_carry_a_24_hour_clock(tmp_path):
    out = _when(tmp_path,
                ([2026, 10, 23, 14, 2], NOW),                    # 오늘
                ([2026, 10, 23, 0, 5], NOW),                     # 자정 직후도 오늘 - 12시간제의 12:05 AM 이 아니다
                ([2026, 10, 22, 9, 15], NOW),                    # 어제
                ([2026, 10, 22, 23, 59], [2026, 10, 23, 0, 1]))  # 두 시각이 2분 차이여도 날짜가 다르면 어제
    assert out == ["Today 14:02", "Today 00:05", "Yesterday 09:15", "Yesterday 23:59"]


def test_older_days_are_a_date_and_the_year_shows_only_when_it_differs(tmp_path):
    out = _when(tmp_path,
                ([2026, 10, 21, 8, 0], NOW),                     # 사흘 전
                ([2026, 1, 3, 8, 0], NOW),                       # 올해 초 - 일은 두 자리로 채우지 않는다
                ([2025, 12, 31, 23, 0], NOW),                    # 작년
                ([2026, 12, 25, 10, 0], NOW))                    # 미래의 다른 날 - 어제도 오늘도 아니니 날짜
    assert out == ["Oct 21", "Jan 3", "Dec 31, 2025", "Dec 25"]


def test_a_later_time_on_the_same_day_is_still_today(tmp_path):
    assert _when(tmp_path, ([2026, 10, 23, 23, 59], NOW)) == ["Today 23:59"]


def test_the_clock_across_a_year_boundary_is_yesterday(tmp_path):
    assert _when(tmp_path, ([2025, 12, 31, 22, 30], [2026, 1, 1, 9, 0])) == ["Yesterday 22:30"]


def test_unreadable_values_are_an_empty_string_so_the_caller_hides_the_piece(tmp_path):
    out = _when(tmp_path, (None, NOW), ("", NOW), ("not a date", NOW), ("undefined", NOW))
    assert out == ["", "", "", ""]


def test_a_millisecond_number_and_a_utc_string_name_the_same_local_moment(tmp_path):
    # 같은 순간을 ISO(Z) 문자열과 epoch ms 숫자로 줘도 같은 로컬 표기가 나온다
    out = _when(tmp_path, ([2026, 10, 22, 9, 15], NOW), ({"ms": [2026, 10, 22, 9, 15]}, NOW))
    assert out == ["Yesterday 09:15", "Yesterday 09:15"]
