"""Build 진행판은 이벤트 배치를 한 번 색인하고 노드는 자기 몫만 본다.

옛 판은 배치가 올 때마다 노드마다 이벤트 전체를 훑었다(노드 수 × 이벤트 수) - 스폰이 많은 긴 run 에서 진행판이 배치마다 멎었다. 결과가 옛 판과 같다는 것과
일의 양이 노드 수에 따라 늘지 않는다는 것은 node 시험(`progress-rows.test.mjs`)이 잰다. 여기서는 그 시험을 돌리고, 진행판(`BuildProgress.jsx`)이 그 줄을 배치마다
한 번만 짓는지 · 줄을 짓는 곳(`progressRows.js`)이 색인을 줄 밖에서 한 번 만들어 넘기는지를 글로 잠근다.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

NODE_TEST = REPO_ROOT / "frontend" / "tests" / "node" / "progress-rows.test.mjs"
LIB = REPO_ROOT / "frontend" / "src" / "lib"
BOARD = REPO_ROOT / "frontend" / "src" / "components" / "BuildProgress.jsx"


def test_progress_rows_node_unit_tests():
    node = shutil.which("node")
    if not node:
        (pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip)("node not on PATH")
    proc = subprocess.run([node, "--test", str(NODE_TEST)], capture_output=True, text=True, encoding="utf-8", timeout=240)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_the_board_builds_its_rows_once_per_batch_and_folds_no_node_itself():
    src = BOARD.read_text(encoding="utf-8")
    assert "\r" not in src
    assert "import { progressRows } from '../lib/progressRows.js'" in src
    # 이벤트는 배치마다 새 배열로 온다(lib/useRun.js) - 줄은 그 배열이 바뀔 때만 다시 짓는다. models 는 앱의 한 목록이라 등록부를 다시 읽을 때만 바뀐다(D814)
    assert "const { models } = useLiveRegistry()" in src
    assert "const rows = useMemo(() => progressRows(structure, events, runDetail, roster, models), [structure, events, runDetail, roster, models])" in src
    assert src.count("progressRows(") == 1
    assert "foldNodeLive" not in src and "indexRunEvents" not in src, "per-node folding lives in lib/progressRows.js"
    # 옛 자리에서 불러 쓰던 곳(Playwright 스펙)을 위해 그대로 다시 내보낸다
    assert "export { progressRows }" in src


def test_rows_index_the_batch_once_and_no_row_scans_the_whole_stream():
    src = (LIB / "progressRows.js").read_text(encoding="utf-8")
    assert "\r" not in src
    assert "from 'react'" not in src, "node tests import it as it is"
    indexed = "const index = indexRunEvents(events, runDetail)"
    rows = src.index(".map((node) => {")
    assert src.count("indexRunEvents(") == 1 and src.index(indexed) < rows, "the index is built once, outside the per-row work"
    per_row = src[rows:]
    assert "foldNodeLive(events, runDetail, node.id, index)" in per_row
    # 줄마다의 일에 이벤트 · 기록 전체를 훑는 글이 없다 - 있으면 다시 노드 수 × 이벤트 수가 된다
    for scan in ("events.filter(", "events.find(", "events.some(", "events.map(", "for (const", ".node_executions", "[...observed]"):
        assert scan not in per_row, f"a row scans the whole stream again: {scan}"
    assert not re.search(r"\[\.\.\.observed\]\.some\(", src), "the template check reads a set, not every observed id per node"


def test_the_fold_takes_the_index_and_ignores_one_from_another_batch():
    src = (LIB / "liveState.js").read_text(encoding="utf-8")
    assert "\r" not in src
    assert "export function indexRunEvents(events = [], runDetail = null) {" in src
    assert "export function foldNodeLive(events = [], runDetail = null, nodeId, index = null) {" in src
    assert "export function recordedNodeOutputs(events = [], runDetail = null, nodeId, index = null) {" in src
    assert src.count("const ix = sameBatch(index, events, runDetail)") == 2, "both folds check that the index is this batch's"
    assert "index.events === events && index.runDetail === runDetail" in src
    # 색인 없이 부르는 화면(노드 패널 · 콘솔)은 전과 같이 돈다 - 넷째 인자는 고르는 것이다
    fold = src[src.index("export function foldNodeLive("):src.index("// 실행 전체에서 사람을 기다리는 노드들")]
    assert "const idx = mine ? mine[at] : at" in fold, "positions stay positions in the whole stream (the live snapshot cursor compares them)"
    assert "recordedNodeOutputs(events, runDetail, nodeId, ix)" in fold
