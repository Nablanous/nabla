"""Chat 턴의 작업 기록(Trace, D588)이 쓰는 시간 글 — `frontend/src/lib/traceFormat.js` 의 순수 함수를 node 로 잰다.

길이(`durationText`)는 보일 값으로 단위를 고른다: 59.95초가 `60.0s` 가 아니라 `1m 0s` 다(검토 FE5). 모르는 길이(None)는 `—` 이고 0초와 다르다.
시각(`offsetText`)은 턴 시작 기준 `+분:초`, 한 시간부터 `+시:분:초` 다. 서버의 같은 글(`turn_trace.seconds_text`)과 같은 경계를 쓴다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "lib" / "traceFormat.js"
RUNNER = """
import { readFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'
const mod = await import(pathToFileURL(process.argv[2]).href)
const calls = JSON.parse(readFileSync(process.argv[3], 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([name, args]) => mod[name](...args))))
"""


def _calls(tmp_path, calls):
    node = shutil.which("node")
    if not node:
        (pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip)("node is required")
    runner = tmp_path / "trace-format.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps(calls), encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(MODULE), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout)


def test_durations_pick_the_unit_from_the_value_they_show(tmp_path):
    values = [None, -1, 0, 0.04, 4.8, 59.94, 59.95, 60, 75, 3599, 3600, 4000]
    assert _calls(tmp_path, [("durationText", [v]) for v in values]) == [
        "—", "—", "0.0s", "0.0s", "4.8s", "59.9s", "1m 0s", "1m 0s", "1m 15s", "59m 59s", "1h 0m", "1h 6m"]


def test_offsets_count_from_the_turn_start(tmp_path):
    values = [None, -1, 0, 3.9, 59.99, 75, 3600, 3723]
    assert _calls(tmp_path, [("offsetText", [v]) for v in values]) == [
        "", "", "+0:00", "+0:03", "+0:59", "+1:15", "+1:00:00", "+1:02:03"]


def test_the_server_text_uses_the_same_boundary():
    """CLI 의 글(`nabla trace`)도 같은 경계다 — 59.95초는 분 단위로 넘어간다."""
    from backend.turn_trace import seconds_text

    assert [seconds_text(v) for v in (59.94, 59.95, 75)] == ["59.9s", "1m 0s", "1m 15s"]
