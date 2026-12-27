"""Studio 의 Save as · Duplicate 는 늦은 응답으로 캔버스와 되돌리기 이력을 덮지 않는다.

옛 판은 이름 상자 · 목록 읽기 · 저장을 기다린 뒤 묻지 않고 캔버스를 요청을 보낼 때의 사본으로 바꾸고 이력을 비웠다 - 기다리는 사이의 편집이 사라졌고,
그사이 다른 팀을 열었으면 그 캔버스가 통째로 사본에 덮였다. 판정은 `frontend/src/lib/canvasSave.js` 가 하고 node 시험이 값을 잰다. 여기서는 그 시험을 돌리고,
편집기(`StructureEditor.jsx`)가 두 길 모두에서 그 판정만 지나 캔버스를 만지는지를 글로 잠근다.
"""
from __future__ import annotations

import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

NODE_TEST = REPO_ROOT / "frontend" / "tests" / "node" / "canvas-save.test.mjs"
EDITOR = REPO_ROOT / "frontend" / "src" / "components" / "StructureEditor.jsx"
LIB = REPO_ROOT / "frontend" / "src" / "lib" / "canvasSave.js"
# 캔버스의 문서 · 이력 · 저장 표지를 바꾸는 글 - 사본을 쓰는 두 함수는 이것을 직접 부르지 않는다
CANVAS_WRITES = ("resetHist(", "setWorking(", "loadedSnap.current =", "isNewTeam.current =", "setAttachId(", "hist.current =", "canvasGen.current +=")


def _body(src: str, head: str) -> str:
    """편집기 본문의 함수 하나 - `head` 줄부터 같은 들여쓰기의 닫는 중괄호까지."""
    start = src.index(head)
    return src[start:src.index("\n  }\n", start)]


def test_canvas_save_node_unit_tests():
    node = shutil.which("node")
    if not node:
        (pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip)("node not on PATH")
    proc = subprocess.run([node, "--test", str(NODE_TEST)], capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr


@pytest.mark.parametrize("head", ["  const saveAs = async () => {", "  const duplicateTeam = async () => {"])
def test_copy_requests_take_a_ticket_first_and_reach_the_canvas_only_through_the_check(head):
    src = EDITOR.read_text(encoding="utf-8")
    assert "\r" not in src
    body = _body(src, head)
    ticket = "const ticket = canvasTicket(canvasGen.current, hist.current)"
    assert body.count(ticket) == 1, "the canvas ticket is taken once"
    assert body.index(ticket) < body.index("await "), "the ticket is taken before anything is awaited - the name box included"
    assert body.count("adoptCopy(c, working, ticket)") == 1
    assert body.index("await api.saveStructure(c)") < body.index("adoptCopy(c, working, ticket)")
    for write in CANVAS_WRITES:
        assert write not in body, f"{head.strip()} writes the canvas directly: {write}"


def test_the_copy_lands_only_when_the_check_says_it_is_still_that_canvas():
    src = EDITOR.read_text(encoding="utf-8")
    body = _body(src, "  const adoptCopy = (copy, from, ticket) => {")
    check = "landCopy({ ticket, nowGen: canvasGen.current, from, current: workingRef.current, copy, history: hist.current })"
    assert check in body, "the check sees the canvas as it is now - generation, document and history"
    refused = body.index("if (!landed) return false")
    for write in CANVAS_WRITES:
        assert write in body and refused < body.index(write), f"{write} must come after the refusal"
    # 요청 중에 움직인 캔버스는 이력을 옮겨 받고, 그대로였던 캔버스만 새 이력으로 시작한다
    kept = body.index("if (landed.history) {")
    assert kept < body.index("...landed.history") < body.index("} else resetHist(copy)")
    assert body.count("resetHist(") == 1
    assert "setWorking(landed.doc)" in body


def test_the_check_is_a_pure_module_the_editor_imports():
    src = EDITOR.read_text(encoding="utf-8")
    lib = LIB.read_text(encoding="utf-8")
    assert "\r" not in lib
    assert "import { canvasTicket, landCopy } from '../lib/canvasSave.js'" in src
    assert "from 'react'" not in lib and "document." not in lib and "window." not in lib, "node tests import it as it is"
    for name in ("canvasTicket", "landCopy", "ontoCopy"):
        assert f"export function {name}(" in lib
