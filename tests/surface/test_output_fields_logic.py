"""출력 칸 줄 편집기의 논리 - `frontend/src/lib/outputFields.js` 를 node 로 불러 잰다(UI3).

노드의 `output_schema` 는 `{ 이름: 설명 }` 객체 하나다. 줄 편집기는 그 객체를 줄로 읽고 되쓸 뿐이고 저장 꼴을 바꾸지 않는다: 같은 객체를 읽고 쓰면 같은 객체가 나와야
하고(키 순서까지), 어긋난 줄(이름이 비었거나 겹친다)은 쓰지 않고 이유를 돌려주며, 글이 아닌 옛 값은 사람이 그 줄의 설명을 건드리지 않는 한 그대로 남는다.
열거 힌트(`pass|fail`)는 서버 `output_parser.enum_values` 와 같은 답을 내야 조건 편집기가 값을 고르는 칸으로 바꿔도 파서와 어긋나지 않는다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from backend.executor.output_parser import enum_values

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "lib" / "outputFields.js"

# 열거 힌트 코퍼스 - 서버와 같은 답이어야 하는 것
HINTS = [
    "pass|fail", "pass | fail", "retry|stop — 설명", "work|reference - note", "a|b|c", "pass|", "|fail", "pass", "free text",
    "", "  ", "list", "str", "a.b|c-d|e_f", "pass|fail extra words", "yes|no?", "|", "a||b", "has space|x", None, 12,
]

SCENARIO = r"""
import { pathToFileURL } from 'node:url'
import fs from 'node:fs'
const m = await import(pathToFileURL(process.argv[2]).href)
const hints = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'))
const out = {}
const schema = { verdict: 'pass|fail', issues: 'list' }
out.rows = m.rowsOf(schema)
out.back = m.schemaOf(m.rowsOf(schema))
out.backKeys = Object.keys(m.schemaOf(m.rowsOf({ z: '1', a: '2', m: '3' })))
out.odd = [m.rowsOf(undefined), m.rowsOf(null), m.rowsOf([1, 2]), m.rowsOf('x'), m.rowsOf({})]

// 어긋난 줄: 빈 이름 · 공백 이름 · 겹치는 이름(첫 줄은 정상, 뒤가 어긋난다)
const bad = [{ name: 'a', description: '1' }, { name: '', description: 'x' }, { name: '  ', description: 'y' }, { name: 'a', description: '2' }, { name: ' a ', description: '3' }, { name: 'b', description: '4' }]
out.problems = m.rowProblems(bad)
out.badSchema = m.schemaOf(bad)
out.trim = m.schemaOf([{ name: '  verdict ', description: 'pass|fail' }])
out.noRows = [m.schemaOf([]), m.schemaOf(undefined), m.rowProblems(undefined)]
out.numeric = m.schemaOf([{ name: 'n', description: 5 }, { name: 'u' }])

// 글이 아닌 옛 값: 설명을 건드리지 않으면 원래 값, 고치면 글
const legacy = { score: 3, nested: { a: [1, 2] }, flag: true, note: 'free' }
const lrows = m.rowsOf(legacy)
out.legacyRows = lrows.map((r) => [r.name, r.description, 'raw' in r])
out.legacyUntouched = m.schemaOf(lrows)
const edited = lrows.map((r) => (r.name === 'nested' ? { ...r, description: 'a list of things' } : r))
out.legacyEdited = m.schemaOf(edited)

out.same = [m.sameSchema({ a: '1', b: '2' }, { a: '1', b: '2' }), m.sameSchema({ a: '1', b: '2' }, { b: '2', a: '1' }), m.sameSchema(undefined, {}), m.sameSchema(null, undefined), m.sameSchema({ a: '1' }, { a: '2' })]
out.enum = hints.map((h) => m.enumHint(h))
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
    work = tmp_path_factory.mktemp("output-fields")
    runner = work / "scenario.mjs"
    runner.write_text(SCENARIO, encoding="utf-8")
    hints = work / "hints.json"
    hints.write_text(json.dumps(HINTS), encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(MODULE), str(hints)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_a_schema_becomes_one_row_per_field_and_back_unchanged(result):
    assert result["rows"] == [{"name": "verdict", "description": "pass|fail"}, {"name": "issues", "description": "list"}]
    assert result["back"] == {"verdict": "pass|fail", "issues": "list"}
    assert result["backKeys"] == ["z", "a", "m"]                       # 키 순서가 그대로다 - 줄 순서가 곧 저장 순서다
    assert result["odd"] == [[], [], [], [], []]


def test_rows_with_a_missing_or_repeated_name_are_flagged_and_left_out(result):
    assert result["problems"] == ["", "empty", "empty", "duplicate", "duplicate", ""]
    assert result["badSchema"] == {"a": "1", "b": "4"}                 # 첫 `a` 가 이긴다 - 겹친 줄은 쓰지 않는다
    assert result["trim"] == {"verdict": "pass|fail"}
    assert result["noRows"] == [{}, {}, []]
    assert result["numeric"] == {"n": "5", "u": ""}                    # 글이 아닌 설명 값은 글로 쓴다 - 줄 편집기는 글만 만든다


def test_old_values_that_are_not_text_survive_until_a_person_edits_them(result):
    assert result["legacyRows"] == [["score", "3", True], ["nested", '{"a":[1,2]}', True], ["flag", "true", True], ["note", "free", False]]
    assert result["legacyUntouched"] == {"score": 3, "nested": {"a": [1, 2]}, "flag": True, "note": "free"}
    assert result["legacyEdited"] == {"score": 3, "nested": "a list of things", "flag": True, "note": "free"}


def test_comparing_schemas_looks_at_content_and_order(result):
    assert result["same"] == [True, False, True, True, False]


@pytest.mark.parametrize("index", range(len(HINTS)))
def test_the_enum_hint_agrees_with_the_server(result, index):
    assert result["enum"][index] == enum_values(HINTS[index]), HINTS[index]
