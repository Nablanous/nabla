"""떠 있는 알림의 자리 - `frontend/src/lib/toastSpot.js` 의 `findSpot` 을 node 로 불러 잰다.

화면을 네모(`[왼쪽, 위, 오른쪽, 아래, 값]`)로 주고 알림이 선 자리가 그 네모를 덮는지 본다. 실제 화면은 `frontend/tests/auto-register.spec.js` 가 잰다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "lib" / "toastSpot.js"
VIEW = {"width": 960, "height": 600}
TOAST = {"width": 300, "height": 40}
CONTROL = 1000

RUNNER = r"""
import { pathToFileURL } from 'node:url'
const [modPath, input] = process.argv.slice(2)
const { findSpot } = await import(pathToFileURL(modPath).href)
const { size, view, blocks } = JSON.parse(input)
const spot = findSpot(size, view, (x, y) => blocks.reduce((sum, [l, t, r, b, cost]) => sum + (x >= l && x < r && y >= t && y < b ? cost : 0), 0))
const right = view.width - 20 - spot.i * 12
const bottom = view.height - 20 - spot.j * 12
process.stdout.write(JSON.stringify([right - size.width, bottom - size.height, right, bottom]))
"""


def _spot(tmp_path, *blocks):
    """알림이 선 네모 `(왼쪽, 위, 오른쪽, 아래)`"""
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 - 프런트 판정은 node 로 부른다")
    runner = tmp_path / "toast-spot.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    done = subprocess.run([node, str(runner), str(MODULE), json.dumps({"size": TOAST, "view": VIEW, "blocks": blocks})],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return tuple(json.loads(done.stdout))


def _overlaps(box, block):
    return box[0] < block[2] and block[0] < box[2] and box[1] < block[3] and block[1] < box[3]


CORNER = (640, 540, 940, 580)


def test_an_empty_corner_keeps_the_toast_in_the_corner(tmp_path):
    assert _spot(tmp_path) == CORNER


def test_text_in_the_corner_does_not_move_the_toast(tmp_path):
    assert _spot(tmp_path, (640, 552, 760, 564, 0.1)) == CORNER


@pytest.mark.parametrize("block", [
    (0, 400, 960, 600, CONTROL),       # 자란 입력칸
    (620, 0, 960, 600, CONTROL),       # 오른쪽 끝까지 찬 패널
    (900, 550, 930, 570, CONTROL),     # 구석의 단추 하나
])
def test_the_toast_leaves_controls_uncovered_and_stays_in_the_window(tmp_path, block):
    box = _spot(tmp_path, block)
    assert not _overlaps(box, block)
    assert box[0] >= 0 and box[1] >= 0 and box[2] <= VIEW["width"] and box[3] <= VIEW["height"]


def test_a_full_window_gets_the_least_covered_place(tmp_path):
    crowded, lighter = (0, 300, 960, 600, CONTROL), (0, 0, 960, 300, CONTROL / 10)
    box = _spot(tmp_path, crowded, lighter)
    assert not _overlaps(box, crowded)
