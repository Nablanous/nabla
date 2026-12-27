"""팀 모양 그림의 두 배치(D769)가 같은가 - App 의 Agent Hub(`frontend/src/features/agent-hub/teamShape.js`)와 Chat 의 빌더 카드
(`runtime/apps/web/src/nabla/builder/teamShape.ts`)는 서로를 들여올 수 없어 자리 계산을 한 벌씩 든다. 같은 크기와 같은 단계를 주고 답을 맞춘다.

칸의 기본 크기는 화면마다 다르므로 크기는 시험이 준다. Node 22.18 이상(형 지우기가 기본)이 없으면 건너뛴다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

APP = REPO_ROOT / "frontend" / "src" / "features" / "agent-hub" / "teamShape.js"
CHAT = REPO_ROOT / "runtime" / "apps" / "web" / "src" / "nabla" / "builder" / "teamShape.ts"

LEAD = {"w": 200, "h": 132, "pad": 8, "face": 64}
CELL = {"w": 128, "h": 134, "pad": 12, "face": 52, "gapX": 28, "gapY": 8}
TREE = {"lead": LEAD, "cell": CELL, "gap": 4, "drop": 40, "perRow": 7}

DRIVER = r"""
import { readFileSync } from 'node:fs'
const shape = await import(process.argv[2])
const calls = JSON.parse(readFileSync(0, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([name, ...args]) => shape[name](...args))))
"""


def _node() -> str:
    stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
    node = shutil.which("node")
    if not node:
        stop("node is not installed")
    version = subprocess.run([node, "--version"], capture_output=True, text=True, check=True).stdout.strip().lstrip("v")
    if tuple(int(part) for part in version.split(".")[:2]) < (22, 18):
        stop(f"node {version} does not strip TypeScript types by default")
    return node


def _run(tmp_path, module, calls):
    driver = tmp_path / "driver.mjs"
    driver.write_text(DRIVER, encoding="utf-8")
    done = subprocess.run([_node(), str(driver), module.as_uri()], input=json.dumps(calls), capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def _place(step, col, row):
    return {"id": step, "col": col, "row": row}


def _link(start, end, **rest):
    return {"from": start, "to": end, **rest}


LINE = [_place("a", 0, 0), _place("b", 1, 0), _place("c", 2, 0)]
FORK = [_place("a", 0, 1), _place("b", 1, 0), _place("c", 1, 1), _place("d", 1, 2), _place("e", 2, 1)]
FLOWS = {
    "in a line": (LINE, [_link("a", "b"), _link("b", "c")]),
    "back over the faces": (LINE, [_link("a", "b"), _link("b", "c"), _link("c", "a", back=True, note="Up to 2x")]),
    "past a step": (LINE, [_link("a", "b"), _link("b", "c"), _link("a", "c", approval=True)]),
    "two lines around": (LINE, [_link("a", "b"), _link("b", "c"), _link("a", "c"), _link("c", "b", back=True), _link("c", "a", back=True)]),
    "side by side": (FORK, [_link("a", "b"), _link("a", "c"), _link("a", "d"), _link("b", "e"), _link("c", "e"), _link("d", "e"), _link("e", "d", back=True)]),
    "half a cell down": ([_place("a", 0, 0.5), _place("b", 1, 0), _place("c", 1, 1)], [_link("a", "b"), _link("a", "c")]),
    "to itself": (LINE, [_link("a", "b"), _link("b", "b", back=True), _link("b", "gone")]),
    "nothing joined": (LINE, []),
}


def test_the_app_and_the_chat_put_a_team_in_the_same_place(tmp_path):
    calls = [["treeShape", count, {**TREE, "perRow": per_row}] for count in range(0, 16) for per_row in (3, 7)]
    calls += [["flowShape", places, links, {"cell": CELL}] for places, links in FLOWS.values()]
    calls += [["bend", [[0, 0], [40, 0], [40, 30], [41, 30]], 12], ["bend", [[0, 0], [10, 0]], 12]]
    app, chat = _run(tmp_path, APP, calls), _run(tmp_path, CHAT, calls)
    for call, ours, theirs in zip(calls, app, chat, strict=True):
        assert ours == theirs, call


def test_a_picture_keeps_its_faces_apart_and_inside(tmp_path):
    """그림은 아무것도 재지 않으므로 칸이 겹치거나 그림 밖으로 나가면 화면에서 그대로 깨진다."""
    for shape in _run(tmp_path, CHAT, [["treeShape", count, {**TREE, "perRow": per_row}] for count in range(1, 16) for per_row in (2, 5)]):
        boxes = [(shape["lead"]["x"], 0, LEAD), *((cell["x"], cell["y"], CELL) for cell in shape["cells"])]
        for i, (x, y, size) in enumerate(boxes):
            assert 0 <= x and x + size["w"] <= shape["width"] and y + size["h"] <= shape["height"]
            assert not any(x < ox + o["w"] and ox < x + size["w"] and y < oy + o["h"] and oy < y + size["h"] for ox, oy, o in boxes[i + 1:])
