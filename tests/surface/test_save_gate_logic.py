"""스킬 편집기는 저장이 도는 동안 칸을 잠그고, 저장 뒤의 일(`onSaved`)이 끝날 때까지 기다린다.

옛 판은 요청이 도는 동안에도 칸을 받았고 `onSaved` 를 기다리지 않고 잠금을 풀었다 - 그사이 친 글은 편집기가 닫히며 사라졌고, Save 가 다시 눌려 같은 스킬을
한 번 더 썼으며, 늦게 끝난 `onSaved` 가 그사이 사람이 연 다른 편집기를 닫았다. 문의 값은 node 시험(`save-gate.test.mjs`)이 잰다. 여기서는 그 시험을 돌리고,
편집기(`SkillEditor.jsx`)의 칸이 전부 그 문 뒤에 있는지 · 저장이 `onSaved` 를 기다리는지 · 목록(`Skills.jsx`)이 떠난 편집기의 화면을 옮기지 않는지를 글로 잠근다.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

NODE_TEST = REPO_ROOT / "frontend" / "tests" / "node" / "save-gate.test.mjs"
REPOSITORY = REPO_ROOT / "frontend" / "src" / "features" / "repository"
EDITOR = REPOSITORY / "SkillEditor.jsx"
SKILLS = REPOSITORY / "Skills.jsx"
LIB = REPO_ROOT / "frontend" / "src" / "lib" / "saveGate.js"
# 사람이 고치는 칸의 상태 넷 - 화면이 부르는 이름(왼쪽)은 문 뒤의 것이고, 원래 setter(오른쪽)는 저장과 보기 바꾸기만 쓴다
FIELDS = {"setFields": "applyFields", "setNameTouched": "applyNameTouched", "setContent": "applyContent", "setTouched": "applyTouched"}


def test_save_gate_node_unit_tests():
    node = shutil.which("node")
    if not node:
        (pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip)("node not on PATH")
    proc = subprocess.run([node, "--test", str(NODE_TEST)], capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_every_field_the_person_edits_sits_behind_the_gate():
    src = EDITOR.read_text(encoding="utf-8")
    assert "\r" not in src
    assert "import { saveGate } from '../../lib/saveGate.js'" in src
    for guarded, raw in FIELDS.items():
        assert src.count(f"const {guarded} = gate.current.guard({raw})") == 1, guarded
        assert f", {guarded}] = useState(" not in src, f"{guarded} must be the guarded setter, not the state setter itself"
    # 그리는 부분(JSX)은 문 뒤의 setter 만 부른다 - 원래 setter 가 하나라도 닿으면 그 칸은 저장 중에도 열린다
    markup = src[src.rindex("\n  return (\n"):]
    assert not re.search(r"\bapply(?:Fields|NameTouched|Content|Touched)\b", markup)
    handlers = src[src.index("  const put = (key, value) =>"):src.index("  const switchTo = async (next) => {")]
    assert not re.search(r"\bapply(?:Fields|NameTouched|Content|Touched)\b", handlers)


def test_save_holds_the_gate_until_what_follows_the_save_has_finished():
    src = EDITOR.read_text(encoding="utf-8")
    start = src.index("  const save = () => gate.current.run(async () => {")
    body = src[start:src.index("\n  })\n", start)]
    waited = "await onSaved(skill, () => alive.current)"
    assert body.count(waited) == 1
    # 저장 뒤의 일을 기다린 뒤에야 성공을 답하고 `saving` 을 끈다 - 떠남 보호의 Save 가 그 답을 받고 사람이 가려던 곳으로 간다
    assert body.index(waited) < body.index("return true\n    } catch") < body.index("finally { setSaving(false) }")
    assert len(re.findall(r"\bonSaved\(", src)) == 1, "the only call to onSaved is the awaited one"
    # 고친 표지는 잠금 안에서 원래 setter 로 끈다 - 문 뒤의 것은 저장 중이라 듣지 않는다
    assert "setTouched(false)" not in body and body.count("applyTouched(false)") == 2
    assert "  const alive = useRef(true)\n  useEffect(() => { alive.current = true; return () => { alive.current = false } }, [])\n" in src
    # 버튼과 떠남 보호는 그대로 같은 `save` 하나를 부른다(버튼의 모양 · 부품은 이 시험이 묶지 않는다)
    assert src.count("onSave={save}") == 1
    assert "save: onCommit || nameMissing || saving || switching ? undefined : save," in src


def test_the_view_does_not_change_while_a_save_runs():
    src = EDITOR.read_text(encoding="utf-8")
    start = src.index("  const switchTo = async (next) => {")
    body = src[start:src.index("\n  }\n", start)]
    assert "if (next === view || switching || gate.current.busy()) return" in body
    # 서버가 지은 글은 사람의 편집이 아니다 - 문 뒤가 아닌 원래 setter 로 받아, 보기와 그 글이 늘 같이 바뀐다
    assert "applyContent(r.content)" in body and "applyFields({ ...EMPTY_FIELDS, ...r.fields })" in body
    assert "setContent(" not in body and "setFields(" not in body


def test_a_late_save_does_not_move_a_screen_the_person_has_left():
    src = SKILLS.read_text(encoding="utf-8")
    assert "\r" not in src
    start = src.index("  const saved = async (skill, stillOpen = () => true) => {")
    body = src[start:src.index("\n  }\n", start)]
    left = body.index("if (!stillOpen()) return")
    assert body.index("await refreshSkills(true)") < left
    assert body.index("setToast(") < left, "the save is still announced after the person has moved on"
    for moved in ("setDetail(", "remember(", "toView("):
        assert left < body.index(moved), f"{moved} must wait for the check"
    # 고른 스킬과 그 기억 · 보기는 이 두 이름만 옮긴다(D769) - 그 자리에서 곧바로 쓰는 것이 없다
    assert "  const remember = (name) => { setSel(name); writeStored(SKILL_KEY, name) }\n" in src
    assert "  const toView = () => { setMode('view');" in src
    assert not re.search(r"\b(?:setSel|setMode|writeStored)\(", body)
    assert src.count("onSaved={saved}") == 2, "both skill editors (new · edit) hand the same function down"


def test_the_gate_is_a_pure_module():
    lib = LIB.read_text(encoding="utf-8")
    assert "\r" not in lib
    assert "export function saveGate()" in lib
    assert "import " not in lib, "node tests import it as it is"
