"""고르는 카드 줄의 키보드 판정 - `frontend/src/lib/choiceNav.js` 를 node 로 불러 잰다(UI5).

Create agent 의 길 고르기와 API 제공자 고르기는 라디오 그룹이다: 방향키는 포커스와 선택을 함께 옮기고(줄 끝에서는 돈다),
Tab 은 고른 카드 하나에만 선다(roving tabIndex). 고른 게 없으면 첫 카드가 Tab 자리다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "lib" / "choiceNav.js"

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([fn, args]) => mod[fn](...args) ?? null)))
"""

WAYS = ["command", "http", "endpoint", "dsh"]


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _js(tmp_path, *calls):
    runner = tmp_path / "choice-nav.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[fn, args] for fn, args in calls]), encoding="utf-8")
    proc = subprocess.run([_node(), str(runner), str(MODULE), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_arrow_keys_move_forward_and_back_and_wrap_at_the_ends(tmp_path):
    out = _js(tmp_path,
              ("nextChoice", [WAYS, "command", "ArrowRight"]),
              ("nextChoice", [WAYS, "command", "ArrowDown"]),
              ("nextChoice", [WAYS, "dsh", "ArrowRight"]),                 # 끝에서 처음으로
              ("nextChoice", [WAYS, "http", "ArrowLeft"]),
              ("nextChoice", [WAYS, "http", "ArrowUp"]),
              ("nextChoice", [WAYS, "command", "ArrowLeft"]),              # 처음에서 끝으로
              ("nextChoice", [WAYS, "endpoint", "Home"]),
              ("nextChoice", [WAYS, "endpoint", "End"]))
    assert out == ["http", "http", "command", "command", "command", "dsh", "command", "dsh"]


def test_up_and_down_jump_a_row_in_a_grid(tmp_path):
    """여러 줄로 접힌 판(얼굴 고르기, D856) - 위아래는 한 줄을 건너뛰고 좌우는 그대로 하나씩이다. 마지막 줄 아래는 같은 칸의 첫 줄이다."""
    grid = [f"r{row}c{column}" for row in range(3) for column in range(4)]
    out = _js(tmp_path,
              ("nextChoice", [grid, "r0c1", "ArrowDown", 4]),
              ("nextChoice", [grid, "r1c1", "ArrowUp", 4]),
              ("nextChoice", [grid, "r2c3", "ArrowDown", 4]),
              ("nextChoice", [grid, "r0c2", "ArrowUp", 4]),
              ("nextChoice", [grid, "r0c3", "ArrowRight", 4]),
              ("nextChoice", [WAYS, "http", "ArrowDown", len(WAYS)]))       # 한 줄이 전부면 제자리다
    assert out == ["r1c1", "r0c1", "r0c3", "r2c2", "r1c0", "http"]


def test_other_keys_and_empty_groups_are_left_alone(tmp_path):
    out = _js(tmp_path,
              ("nextChoice", [WAYS, "command", "Enter"]),
              ("nextChoice", [WAYS, "command", " "]),
              ("nextChoice", [WAYS, "command", "Tab"]),
              ("nextChoice", [WAYS, "command", "a"]),
              ("nextChoice", [[], "command", "ArrowRight"]),
              ("nextChoice", [None, "command", "ArrowRight"]))
    assert out == [None] * 6                                              # null 이면 호출 쪽이 키를 막지 않는다(브라우저 기본 동작)


def test_a_value_outside_the_group_starts_from_the_matching_end(tmp_path):
    out = _js(tmp_path,
              ("nextChoice", [WAYS, "gone", "ArrowRight"]),
              ("nextChoice", [WAYS, "gone", "ArrowLeft"]),
              ("nextChoice", [WAYS, None, "ArrowDown"]),
              ("nextChoice", [["only"], "only", "ArrowRight"]),
              ("nextChoice", [["only"], "only", "ArrowLeft"]))
    assert out == ["command", "dsh", "command", "only", "only"]


def test_the_tab_stop_is_the_chosen_card_or_the_first(tmp_path):
    out = _js(tmp_path,
              ("tabStop", [WAYS, "endpoint"]),
              ("tabStop", [WAYS, "gone"]),
              ("tabStop", [WAYS, None]),
              ("tabStop", [[], "command"]),
              ("tabStop", [None, "command"]))
    assert out == ["endpoint", "command", "command", None, None]
