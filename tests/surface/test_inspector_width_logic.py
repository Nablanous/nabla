"""인스펙터 칸의 폭 규칙 - `frontend/src/lib/inspectorWidth.js` 를 node 로 불러 잰다(UI3, ui-overhaul §8.6 · OQ-U7).

360px 로 시작해 왼쪽 가장자리를 끌어 320 ~ 560px 사이에서 고르고, 그 폭은 이 브라우저의 localStorage 에만 남는다. 저장소의 값은 읽을 때 범위로 눌러 담는다 -
옛 값이나 손으로 고친 값이 칸을 깨지 않게. 순수 함수라 저장소 없이 끌기 · 방향키 계산까지 한 프로세스에서 잰다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "lib" / "inspectorWidth.js"

SCENARIO = r"""
import { pathToFileURL } from 'node:url'
const m = await import(pathToFileURL(process.argv[2]).href)
const out = {}
out.constants = [m.INSPECTOR_WIDTH.min, m.INSPECTOR_WIDTH.max, m.INSPECTOR_WIDTH.initial, m.INSPECTOR_WIDTH.step, m.INSPECTOR_WIDTH_KEY]
out.frozen = Object.isFrozen(m.INSPECTOR_WIDTH)
out.clamp = [100, 319, 320, 359.6, 360, 561, 900, '420', '  500 '].map((v) => m.clampInspectorWidth(v))
out.clampJunk = ['abc', NaN, undefined, null, '', '   ', {}, Infinity].map((v) => m.clampInspectorWidth(v))
// 저장소에서 읽은 글을 그대로 넘긴다 - 범위 밖의 숫자는 가까운 끝으로, 소수는 반올림
out.stored = ['400', '99999', '-5', '0', '360.7', '559.4'].map((v) => m.clampInspectorWidth(v))
// 왼쪽으로 끌수록 넓어진다 - startX 에서 20px 왼쪽이면 +20, 오른쪽이면 -20, 범위 끝에서 멈춘다
out.drag = [
  m.widthAfterDrag(360, 800, 780), m.widthAfterDrag(360, 800, 820), m.widthAfterDrag(360, 800, 800),
  m.widthAfterDrag(360, 800, 0), m.widthAfterDrag(360, 800, 5000), m.widthAfterDrag('400', '800', '790'),
]
out.keys = Object.fromEntries(['ArrowLeft', 'ArrowRight', 'Home', 'End', 'ArrowUp', 'Enter', 'a'].map((k) => [k, m.widthAfterKey(360, k)]))
out.keyEdges = [m.widthAfterKey(556, 'ArrowLeft'), m.widthAfterKey(324, 'ArrowRight'), m.widthAfterKey(560, 'ArrowLeft'), m.widthAfterKey(320, 'ArrowRight')]
out.keyFromOutOfRange = [m.widthAfterKey(9999, 'ArrowRight'), m.widthAfterKey(1, 'ArrowLeft')]
process.stdout.write(JSON.stringify(out))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 - 프런트 판정은 node 로 부른다")
    return node


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    node = _node()
    runner = tmp_path_factory.mktemp("inspector-width") / "scenario.mjs"
    runner.write_text(SCENARIO, encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(MODULE)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_the_range_and_the_start_are_the_spec_values(result):
    assert result["constants"] == [320, 560, 360, 16, "nabla.build.inspectorWidth"]
    assert result["frozen"] is True


def test_any_number_is_pressed_into_the_range(result):
    assert result["clamp"] == [320, 320, 320, 360, 360, 560, 560, 420, 500]


def test_junk_falls_back_to_the_start_width(result):
    # 없음 · 빈 글 · 숫자로 읽히지 않는 값은 가까운 끝이 아니라 처음 폭이다(무한대도 숫자가 아니다)
    assert result["clampJunk"] == [360, 360, 360, 360, 360, 360, 360, 360]


def test_a_stored_value_is_read_back_clamped(result):
    assert result["stored"] == [400, 560, 320, 320, 361, 559]


def test_dragging_left_widens_and_stops_at_the_ends(result):
    assert result["drag"] == [380, 340, 360, 560, 320, 410]


def test_arrow_keys_move_the_left_edge_by_a_step(result):
    keys = result["keys"]
    assert keys["ArrowLeft"] == 376 and keys["ArrowRight"] == 344        # 가장자리가 왼쪽에 있어 ← 가 넓힌다
    assert keys["Home"] == 320 and keys["End"] == 560
    assert keys["ArrowUp"] is None and keys["Enter"] is None and keys["a"] is None   # 다른 키는 손잡이가 받지 않는다
    assert result["keyEdges"] == [560, 320, 560, 320]                   # 끝에서 멈춘다
    assert result["keyFromOutOfRange"] == [544, 336]                    # 범위 밖에서 시작해도 먼저 눌러 담은 뒤 한 걸음
