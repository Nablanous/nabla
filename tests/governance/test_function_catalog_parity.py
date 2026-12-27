"""결정론 노드의 함수 표가 두 벌이다(D132) — 백엔드 `backend/functions.py` 와 화면 `frontend/src/lib/functions.js`.

화면의 표는 편집 패널이 그릴 칸과 노드 추가 메뉴의 항목을 정한다. 둘이 어긋나면 화면이 없는 함수를 넣게 하거나(저장이
거절된다) 있는 함수를 못 고르게 한다. 이름·읽는 인자·필수 인자·출력의 종류를 대조한다. 글(라벨·설명)은 대조하지 않는다.
"""
from __future__ import annotations

import re

from backend import functions

from _paths import REPO_ROOT

SOURCE = REPO_ROOT / "frontend" / "src" / "lib" / "functions.js"
_ENTRY = re.compile(r"\{\s*name:\s*'(?P<name>\w+)'(?P<body>.*?)required:\s*\[(?P<required>[^\]]*)\]\s*\}", re.S)
_ARGS = re.compile(r"args:\s*\[(?P<args>[^\]]*)\]")
_OUTPUT = re.compile(r"output:\s*'(?P<output>\w+)'")


def _names(listing: str) -> tuple[str, ...]:
    return tuple(re.findall(r"'(\w+)'", listing))


def _frontend_table() -> dict[str, dict]:
    text = SOURCE.read_text(encoding="utf-8")
    table = {}
    for m in _ENTRY.finditer(text):
        body = m.group("body")
        table[m.group("name")] = {
            "args": _names(_ARGS.search(body).group("args")),
            "required": _names(m.group("required")),
            "output": _OUTPUT.search(body).group("output"),
        }
    return table


def test_the_screen_offers_the_functions_the_engine_runs():
    table = _frontend_table()
    assert tuple(table) == functions.NAMES, "함수의 이름과 순서가 같아야 한다"
    for name, spec in functions.FUNCTIONS.items():
        mine = table[name]
        assert set(mine["args"]) == set(spec["required"]) | set(spec["optional"]), (name, mine["args"])
        assert set(mine["required"]) == set(spec["required"]), (name, mine["required"])
        assert mine["output"] == ("JSON" if spec["contract"] == functions.STRUCTURED else "text"), name


def test_the_seed_the_screen_writes_passes_the_engine_check():
    """화면이 새 노드에 채워 넣는 선언(`seedFunction`)은 필수 인자를 전부 든다 — 넣자마자 저장이 거절되지 않게."""
    text = SOURCE.read_text(encoding="utf-8")
    seed = text[text.index("export function seedFunction"):text.index("export function switchFunction")]
    for name, spec in functions.FUNCTIONS.items():
        for key in spec["required"]:
            assert re.search(rf"name === '{name}'\)[^\n]*decl\.{key} =", seed), \
                f"seedFunction 이 {name} 의 필수 인자 {key} 를 채우지 않는다"
