"""Chat 시각 포맷·묶음의 순수 함수를 node 로 검증한다. 시계와 시간대를 주어 달력 경계를 재현한다."""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "lib" / "chatTimestamps.js"
NOW = "2026-10-26T12:00:00Z"
RUNNER = """
import { readFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'
const mod = await import(pathToFileURL(process.argv[2]).href)
const calls = JSON.parse(readFileSync(process.argv[3], 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([name, args]) => mod[name](...args))))
"""


def _calls(tmp_path, calls, tz="UTC"):
    node = shutil.which("node")
    if not node:
        (pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip)("node is required")
    runner = tmp_path / "timestamps.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps(calls), encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(MODULE), str(data)], capture_output=True, text=True,
                          encoding="utf-8", timeout=30, env={**os.environ, "TZ": tz})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout)


def test_messenger_dates_and_the_same_clock_as_every_other_page(tmp_path):
    times = ["2026-10-26T11:00:00Z", "2026-10-25T21:12:00Z", "2026-10-24T15:05:00Z",
             "2025-10-24T15:05:00Z", "2026-10-26T00:05:00Z", "2026-10-26T12:00:00Z"]
    assert _calls(tmp_path, [("formatChatTimestamp", [value, NOW]) for value in times]) == [
        "Today 11:00", "Yesterday 21:12", "Oct 24, 15:05", "Oct 24, 2025, 15:05",
        "Today 00:05", "Today 12:00"]


def test_calendar_rollover_and_browser_timezone(tmp_path):
    assert _calls(tmp_path, [("formatChatTimestamp", ["2025-12-31T23:59:00Z", "2026-01-01T00:01:00Z"])]) == ["Yesterday 23:59"]
    assert _calls(tmp_path, [("formatChatTimestamp", ["2026-10-25T16:12:00Z", NOW])], tz="Asia/Seoul") == ["Today 01:12"]


@pytest.mark.parametrize(("timestamp", "now", "expected"), [
    ("2026-11-01T04:30:00Z", "2026-11-02T05:05:00Z", "Yesterday 00:30"),
    ("2026-03-08T05:30:00Z", "2026-03-09T04:05:00Z", "Yesterday 00:30"),
    ("2026-03-07T23:59:00Z", "2026-03-09T04:05:00Z", "Mar 7, 18:59"),
])
def test_yesterday_is_a_calendar_day_across_dst(tmp_path, timestamp, now, expected):
    assert _calls(tmp_path, [("formatChatTimestamp", [timestamp, now])], tz="America/New_York") == [expected]


def test_invalid_or_missing_times_do_not_invent_a_date(tmp_path):
    values = [None, "", " ", "not a date", {}, [], True]
    calls = [("formatChatTimestamp", [value, NOW]) for value in values]
    calls += [("formatChatTimestamp", [NOW, None])]
    assert _calls(tmp_path, calls) == [""] * len(calls)


