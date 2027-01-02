"""대화 줄 · Inbox 줄의 재료 - `frontend/src/lib/plainPreview.js` · `frontend/src/lib/sessionFace.js` 를 node 로 불러 잰다.

미리보기는 마크다운 표지를 걷은 한 줄이고, 얼굴은 대화 문서의 상대(에이전트 · 팀 · 옛 모델)를 푼다. 지금 쓰는 쪽은 Tasks 의 줄 · 상세와 Inbox 의 보낸 이다.
이 절은 대화 기록 판(`lib/chatHistory.js`, AF3)의 시험 안에 있었다 - 그 판을 Nabla 의 Chat 화면과 함께 걷으며(D654) 남는 두 모듈의 시험만 옮겼다.
순수성: 두 모듈은 React · DOM · 시계를 import 하지도 부르지도 않는다(Babel 로 코드만 읽는다).
node 가 없는 기계에서는 skip 이고 `NABLA_REQUIRE_FRONTEND_TOOLS=1` 이면 실패다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

FRONTEND = REPO_ROOT / "frontend"

# 함수를 이름으로 부르고 값은 JSON 으로 돌려받는다($exports 는 모듈 모양을 묻는 가짜 호출).
CALLS_RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
const run = ([name, args]) => {
  if (name === '$exports') return Object.keys(mod).sort()
  const value = mod[name]
  return typeof value === 'function' ? value(...args) : value
}
process.stdout.write(JSON.stringify(calls.map((call) => run(call) ?? null)))
"""

# 코드만 읽는다(Babel 이 주석을 걷는다) - import · 동적 import · 시계 / 타이머 / DOM / React 전역 · Math.random.
PURITY_SCANNER = r"""
const fs = require('fs')
const [frontend, target] = process.argv.slice(2)
const req = (m) => require(require.resolve(m, { paths: [frontend] }))
const parser = req('@babel/parser')
const traverse = req('@babel/traverse').default
const FORBIDDEN = new Set(['Date', 'performance', 'setTimeout', 'setInterval', 'clearTimeout', 'clearInterval', 'requestAnimationFrame',
  'cancelAnimationFrame', 'queueMicrotask', 'window', 'document', 'navigator', 'globalThis', 'self', 'localStorage', 'sessionStorage',
  'React', 'process', 'crypto', 'require'])
const ast = parser.parse(fs.readFileSync(target, 'utf8'), { sourceType: 'module', plugins: ['jsx'] })
const out = { imports: [], dynamicImports: 0, globals: [], random: 0, statements: ast.program.body.length }
traverse(ast, {
  enter(p) { if (p.node.type === 'Import' || p.node.type === 'ImportExpression') out.dynamicImports += 1 },
  ImportDeclaration(p) { out.imports.push(p.node.source.value) },
  ReferencedIdentifier(p) {
    const name = p.node.name
    if (FORBIDDEN.has(name) && !p.scope.hasBinding(name, true)) out.globals.push(name)
  },
  MemberExpression(p) {
    const { object, property, computed } = p.node
    const named = !computed && property.type === 'Identifier' && property.name === 'random'
    if (object.type === 'Identifier' && object.name === 'Math' && named) out.random += 1
  },
})
process.stdout.write(JSON.stringify(out))
"""


def _stop(message: str) -> None:
    stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
    stop(message)


def _node() -> str:
    node = shutil.which("node")
    if not node:
        _stop("node 가 PATH 에 없다 - 프런트 판정은 node 로 부른다")
    return node


def _babel() -> None:
    for tool in ("@babel/parser", "@babel/traverse"):
        if not (FRONTEND / "node_modules" / tool).is_dir():
            _stop(f"frontend/node_modules/{tool} 가 없다 - npm install 전의 체크아웃")


def _exec(tmp_path, name, source, *args):
    script = tmp_path / name
    script.write_text(source, encoding="utf-8")
    proc = subprocess.run([_node(), str(script), *map(str, args)], capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return proc


def _call(tmp_path, *calls, module):
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[name, args] for name, args in calls]), encoding="utf-8")
    return json.loads(_exec(tmp_path, "face-calls.mjs", CALLS_RUNNER, module, data).stdout)


# ── 대화 줄 · Inbox 줄의 재료 ──
PREVIEW = FRONTEND / "src" / "lib" / "plainPreview.js"
FACE = FRONTEND / "src" / "lib" / "sessionFace.js"


def test_a_preview_is_one_plain_line(tmp_path):
    cases = [
        ("Plain words stay.", "Plain words stay."),
        ("  several\n\n  lines   and\tspaces ", "several lines and spaces"),
        ("## Title\n\nBody", "Title Body"),
        ("- one\n* two\n1. three\n2) four", "one two three four"),
        ("> quoted reply", "quoted reply"),
        ("**bold** and __strong__ and `code` and ~~gone~~", "bold and strong and code and gone"),
        ("*one star* and _one line_ here", "one star and one line here"),
        ("See [the guide](https://example.org/a) now", "See the guide now"),
        ("![diagram](https://example.org/a.png) below", "diagram below"),
        ("```python\nprint(1)\n```\nDone", "print(1) Done"),
        ("Tags <b>go</b> away", "Tags go away"),
        ("`Promise<T>` now returns `Array<string>`", "Promise<T> now returns Array<string>"),
        ("Changed `__init__.py` and `a_b_c`", "Changed __init__.py and a_b_c"),
        ("Set `*args` and `**kwargs`", "Set *args and **kwargs"),
        ("``a ` b`` two ticks", "a ` b two ticks"),
        ("List<String> without backticks", "List<String> without backticks"),
        ("```ts\nconst a = b<T>(__c__)\n```\nDone", "const a = b<T>(__c__) Done"),
        ("<b>bold</b> text and <br> break", "bold text and break"),
        ("Changed `__init__.py", "Changed __init__.py"),
        ("~~~html\n<b>__text__</b>", "<b>__text__</b>"),
        ("Changed `__init__.py\n~~~html\n<b>__text__</b>", "Changed __init__.py <b>__text__</b>"),
        ("```npm test```\n\n**Done** with _it_", "npm test Done with it"),
        ("Promise<object> and Props<P> stay", "Promise<object> and Props<P> stay"),
        ("Press the ` key, then **Enter**", "Press the key, then Enter"),
        ("Use ` once.\n\n- **run** `x`", "Use once. run x"),
        ("snake_case_name and 2*3*4 stay", "snake_case_name and 2*3*4 stay"),
        ("a < b and c > d stay", "a < b and c > d stay"),
        ("한글 **굵게** 그대로", "한글 굵게 그대로"),
        ("", ""),
    ]
    got = _call(tmp_path, *[("plainPreview", [text]) for text, _ in cases], module=PREVIEW)
    assert got == [want for _, want in cases]
    assert _call(tmp_path, ("plainPreview", [None]), ("plainPreview", [5]), module=PREVIEW) == ["", ""]


def test_the_session_face_follows_the_document(tmp_path):
    team, both, agent, old, nothing, empty = _call(
        tmp_path,
        ("sessionFace", [{"structure": "crew"}]),
        ("sessionFace", [{"structure": "crew", "agent": "claude"}]),      # agent 가 이긴다 - TUI 의 restore_session 과 같다
        ("sessionFace", [{"agent": "claude"}]),
        ("sessionFace", [{"model": {"id": "claude-code", "submodel": "opus"}}]),
        ("sessionFace", [{}]),
        ("sessionFace", []),
        module=FACE,
    )
    assert team == {"kind": "team", "name": None, "members": []}
    assert both == agent == {"kind": "agent", "agent": None, "agentRef": "claude"}
    assert old == {"kind": "agent", "agent": {"engine": {"model_id": "claude-code", "submodel": "opus"}}, "agentRef": None}
    assert nothing == empty == {"kind": "agent", "agent": None, "agentRef": None}


def test_work_without_a_saved_team_wears_the_faces_of_who_did_it(tmp_path):
    one, two, nobody = _call(tmp_path, *[("sessionFace", [{"crew": crew}]) for crew in (["claude"], ["claude", "codex"], [])], module=FACE)
    assert one == {"kind": "agent", "agent": None, "agentRef": "claude"}
    assert (two, nobody) == ({"kind": "crew", "members": ["claude", "codex"]}, {"kind": "crew", "members": []})


def test_the_new_modules_stay_pure(tmp_path):
    _babel()
    for target in (PREVIEW, FACE):
        proc = _exec(tmp_path, "face-purity.cjs", PURITY_SCANNER, FRONTEND, target)
        scan = json.loads(proc.stdout)
        assert scan["statements"] >= 1, target
        assert scan == {**scan, "imports": [], "dynamicImports": 0, "globals": [], "random": 0}, target
