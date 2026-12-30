"""프런트엔드 모듈의 식별자 검사 세 가지(1 · 2 는 D118).

1. **선언되지 않은 식별자가 0.** 2026-09 D118 감사 F-1: `SettingsModal` 이 `useAsk()` 를 부르지 않은 채
   `askConfirm`·`askEl` 을 썼다. Vite 빌드는 통과한다 — 번들러는 식별자를 전역으로 넘기고, 렌더되는 순간
   `ReferenceError` 가 나서 React 가 루트 전체를 언마운트했다(Settings 를 누르면 `#root` 가 0 바이트). 이 저장소엔
   eslint(no-undef)가 없어서 이 종류를 잡는 그물이 없었다.
2. **`useAsk()` 에서 받은 이름은 모두 쓰인다.** F-24(`ChatSessionList`)는 모양이 다르다 — 훅은 불렀고 `askEl` 도
   선언했지만 **그리지 않아서**, 삭제 확인 약속이 영원히 풀리지 않았다(세션을 지울 수 없었다). 선언된 이름이라
   1번 검사는 원리상 이것을 못 잡는다(1차 보고가 "같은 부류를 잡는다" 고 쓴 것은 틀렸다 — 2차 감사 V2-F-7). 그래서
   `useAsk()` 호출마다 결과를 구조 분해했는지, `askEl` 을 받았는지, 받은 이름마다 참조가 하나 이상인지 본다.
   이 검사는 `useAsk` 에만 적용된다 — "받아서 그려야 하는 반환값" 을 가진 다른 훅은 지금 없다.
3. **import 한 이름은 모두 쓰인다.** 쓰던 코드를 지우고 import 줄만 남겨도 빌드와 화면은 조용히 지나간다 —
   2026-11 정리 때 `frontend/src` 와 `frontend/tests` 에 이렇게 남은 바인딩이 아홉 개 있었고, 그물이 없어 따로 돌린
   조사 스크립트로만 찾았다.
   eslint(no-unused-vars) 대신 같은 스코프 분석으로, 모듈 스코프의 import 바인딩(이름 · 기본 · `* as`)마다 참조가
   하나 이상인지 본다. JSX 태그(`<Card />` · `<parts.Item />`)와 다시 내보내기(`export { a }`)는 참조로 세고, 같은
   이름의 매개변수가 가린 import 는 참조 없음으로 센다. 부작용 import(`import './x.css'`)는 바인딩이 없어 대상이
   아니다. 앱 소스 `frontend/src` 와 Playwright 스펙 · 도우미 `frontend/tests` 를 함께 잰다.

**새 의존성 없이** 잡는다: 프런트가 이미 가진 `@babel/parser`·`@babel/traverse`(Vite React 플러그인이 끌어오는
것)로 각 모듈을 파싱해 스코프를 따진다. `node` 나 `frontend/node_modules` 가 없는 기계(CI 의 파이썬 단독 잡)에서는
skip 한다 — 없는 도구로 실패시키면 레포가 특정 기계에 묶인다. CI 는 `npm ci` 뒤에 `NABLA_REQUIRE_FRONTEND_TOOLS=1` 로
다시 돌려 skip 을 실패로 바꾼다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from _paths import REPO_ROOT

FRONTEND = REPO_ROOT / "frontend"
SRC = FRONTEND / "src"
SPECS = FRONTEND / "tests"   # Playwright 스펙 · 픽스처 · 도우미 — 3번 검사만 여기까지 잰다(전역이 다른 node 코드라 1번은 안 맞는다)

# 브라우저·JS 전역 — 모듈이 선언 없이 써도 되는 이름. 새 전역을 쓰게 되면 여기에 더한다(이유를 한 줄).
GLOBALS = sorted({
    "window", "document", "console", "localStorage", "sessionStorage", "navigator", "location", "history",
    "fetch", "Promise", "JSON", "Math", "Date", "Number", "String", "Object", "Array", "Set", "Map", "WeakMap",
    "WeakSet", "Error", "TypeError", "RangeError", "URL", "URLSearchParams", "FormData", "WebSocket",
    "ResizeObserver", "IntersectionObserver", "MutationObserver", "requestAnimationFrame", "cancelAnimationFrame",
    "setTimeout", "clearTimeout", "setInterval", "clearInterval", "queueMicrotask", "getComputedStyle", "matchMedia",
    "HTMLElement", "Element", "Node", "Event", "KeyboardEvent", "MouseEvent", "CustomEvent", "Infinity", "NaN",
    "undefined", "parseInt", "parseFloat", "isNaN", "isFinite", "encodeURIComponent", "decodeURIComponent",
    "Boolean", "RegExp", "Symbol", "BigInt", "Intl", "structuredClone", "globalThis", "performance", "Blob", "File",
    "FileReader", "TextEncoder", "TextDecoder", "AbortController", "AbortSignal", "crypto", "alert", "confirm", "prompt",
    "reportError", "arguments",
    "Float64Array", "Int32Array", "Uint8Array", "Uint32Array",   # 형식화 배열 — 레이아웃 탐색과 루틴 ID 생성에 사용
    "DataView",   # 버퍼를 바이트 순서를 정해 쓴다 — graph.js 의 sha1Hex4 가 SHA-1 길이 칸을 빅엔디언으로 적는다
    "Response",   # Fetch API 의 답 — api.js 가 이 PC 의 멤버에게 닫힌 길(lib/routeGate.js)에 서버의 403 과 같은 꼴의 답을 짓는다
    "SyntaxError",   # 읽지 못한 답의 오류 — api.js 가 이것도 사람이 읽는 문장으로 바꾼다
    "TextDecoderStream",   # 흘러오는 답을 글자로 푼다 — Labs 의 Try it 이 모델의 답을 오는 대로 보인다
    "atob",   # base64 를 푼다 — lib/terminalCopy.js 가 터미널 속 프로그램이 복사한 글(OSC 52)을 읽는다
})

SCANNER = r"""
const path = require('path')
const fs = require('fs')
const [frontend, target, globalsJson, importsOnly] = process.argv.slice(2)
const req = (m) => require(require.resolve(m, { paths: [frontend] }))
const parser = req('@babel/parser')
const traverse = req('@babel/traverse').default
const ALLOW = new Set(JSON.parse(globalsJson))
const walk = (d) => fs.readdirSync(d, { withFileTypes: true }).flatMap((e) =>
  e.isDirectory() ? walk(path.join(d, e.name)) : /\.(jsx?|mjs)$/.test(e.name) ? [path.join(d, e.name)] : [])
const out = { undeclared: [], ask: [], imports: [] }
for (const f of walk(target)) {
  const file = path.relative(target, f).split(path.sep).join('/')
  const ast = parser.parse(fs.readFileSync(f, 'utf8'), { sourceType: 'module', plugins: ['jsx'] })
  traverse(ast, {
    Program(p) {
      for (const [name, b] of Object.entries(p.scope.bindings)) {
        if (b.kind === 'module' && !b.referenced) out.imports.push({ file, line: b.identifier.loc.start.line, name })
      }
      if (importsOnly) p.stop()
    },
    ReferencedIdentifier(p) {
      const n = p.node.name
      if (p.node.type === 'JSXIdentifier' && /^[a-z]/.test(n)) return   // <div> 같은 소문자 태그
      if (p.scope.hasBinding(n, true) || ALLOW.has(n)) return
      out.undeclared.push({ file, line: p.node.loc.start.line, name: n })
    },
    CallExpression(p) {
      if (p.node.callee.type !== 'Identifier' || p.node.callee.name !== 'useAsk') return
      const line = p.node.loc.start.line
      const decl = p.parentPath
      if (!decl.isVariableDeclarator() || decl.node.id.type !== 'ObjectPattern') {
        out.ask.push({ file, line, name: 'useAsk()', why: 'result is not destructured — cannot check that askEl is rendered' })
        return
      }
      const names = decl.node.id.properties.map((q) => (q.value && q.value.name) || (q.key && q.key.name)).filter(Boolean)
      if (!names.includes('askEl')) out.ask.push({ file, line, name: 'askEl', why: 'not taken from useAsk() — the dialog can never show' })
      for (const n of names) {
        const b = decl.scope.getBinding(n)
        if (!b || b.referencePaths.length === 0) out.ask.push({ file, line, name: n, why: 'taken from useAsk() but never used' })
      }
    },
  })
}
process.stdout.write(JSON.stringify(out))
"""


def _tools_or_skip() -> str:
    # CI 는 `npm ci` 뒤의 단계에서 `NABLA_REQUIRE_FRONTEND_TOOLS=1` 로 이 검사를 다시 돌린다 — 그때 도구가 없으면
    # skip 이 아니라 실패다. skip 으로 두면 "검사가 있다" 는 믿음만 남고 F-1 같은 결함이 다시 초록으로 지나간다.
    stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
    node = shutil.which("node")
    if not node:
        stop("node 가 PATH 에 없다 — 프런트 식별자 검사는 node 로 돈다")
    for mod in ("@babel/parser", "@babel/traverse"):
        if not (FRONTEND / "node_modules" / mod).is_dir():
            stop(f"frontend/node_modules/{mod} 가 없다 — npm install 전의 체크아웃")
    return node


def _scan(target: Path, tmp_path: Path, *, imports_only: bool = False) -> dict[str, list[dict]]:
    node = _tools_or_skip()
    script = tmp_path / "scan-identifiers.cjs"
    script.write_text(SCANNER, encoding="utf-8")
    args = [node, str(script), str(FRONTEND), str(target), json.dumps(GLOBALS)]
    if imports_only:
        args.append("imports-only")
    proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


@pytest.fixture(scope="module")
def source_scan(tmp_path_factory):
    """같은 워커에서 소스의 구문 트리와 스코프를 한 번만 만들고 세 판정의 결과만 나눠 쓴다."""
    return _scan(SRC, tmp_path_factory.mktemp("identifiers"))


def test_the_scanner_catches_the_settings_modal_crash(tmp_path):
    """그물이 실제로 작동하는지 자기검증 — F-1 과 같은 모양(훅을 안 부르고 그 결과를 쓴다)을 잡아야 한다."""
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "Broken.jsx").write_text(
        "import { useState } from 'react'\n"
        "export default function Broken() {\n"
        "  const [v] = useState(0)\n"
        "  const go = async () => { if (await askConfirm('x')) return v }\n"
        "  return <div onClick={go}>{askEl}<Missing /></div>\n"
        "}\n", encoding="utf-8")
    names = sorted({h["name"] for h in _scan(bad, tmp_path)["undeclared"]})
    assert names == ["Missing", "askConfirm", "askEl"]


def test_frontend_modules_have_no_undeclared_identifiers(source_scan):
    hits = source_scan["undeclared"]
    assert not hits, "선언 없이 쓰는 식별자(렌더 때 ReferenceError):\n" + "\n".join(
        f"  src/{h['file']}:{h['line']}  {h['name']}" for h in hits)


def test_the_ask_scanner_catches_the_session_list_shape(tmp_path):
    """자기검증 — F-24 모양(훅은 불렀고 askEl 도 받았지만 그리지 않는다)과 그 이웃 셋을 잡아야 한다.
    1번 검사(미선언 식별자)는 이 파일들에서 아무것도 못 찾는다는 것도 함께 확인한다."""
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "NotRendered.jsx").write_text(      # F-24 그대로
        "import { useAsk } from './AskBox.jsx'\n"
        "export default function List() {\n"
        "  const { askConfirm, askEl } = useAsk()\n"
        "  const del = async () => { if (await askConfirm('Delete?')) return 1 }\n"
        "  return <button onClick={del}>Delete</button>\n"
        "}\n", encoding="utf-8")
    (bad / "NoElement.jsx").write_text(        # askEl 을 받지도 않았다
        "import { useAsk } from './AskBox.jsx'\n"
        "export function A() { const { askText } = useAsk(); return <i onClick={() => askText('x')} /> }\n",
        encoding="utf-8")
    (bad / "Whole.jsx").write_text(            # 구조 분해하지 않아 확인할 수 없다
        "import { useAsk } from './AskBox.jsx'\n"
        "export function B() { const ask = useAsk(); return ask.askEl }\n", encoding="utf-8")
    (bad / "Fine.jsx").write_text(             # 정상 — 걸리면 안 된다
        "import { useAsk } from './AskBox.jsx'\n"
        "export function C() { const { askConfirm, askEl } = useAsk()\n"
        "  return <div onClick={() => askConfirm('y')}>{askEl}</div> }\n", encoding="utf-8")
    result = _scan(bad, tmp_path)
    hits = sorted((h["file"], h["name"]) for h in result["ask"])
    assert hits == [("NoElement.jsx", "askEl"), ("NotRendered.jsx", "askEl"), ("Whole.jsx", "useAsk()")]
    assert result["undeclared"] == []            # 1번 검사로는 원리상 안 보인다 — 그래서 이 검사가 따로 있다


def test_every_use_ask_result_is_rendered_and_used(source_scan):
    hits = source_scan["ask"]
    assert not hits, "useAsk() 결과를 받아 놓고 쓰지 않는 자리(확인 상자가 안 뜨거나 약속이 안 풀린다):\n" + "\n".join(
        f"  src/{h['file']}:{h['line']}  {h['name']} — {h['why']}" for h in hits)


def test_the_import_scanner_catches_unused_bindings(tmp_path):
    """자기검증 — 이름 · 별칭 · 기본 import 와 매개변수에 가린 import 는 잡고, JSX 태그 · 이름공간 멤버 태그 ·
    다시 내보내기로만 쓰는 import 와 부작용 import 는 놓아야 한다."""
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "Mixed.jsx").write_text(
        "import React, { useState, useMemo as memo } from 'react'\n"
        "import * as parts from './parts.jsx'\n"
        "import def from './def.js'\n"
        "import { Card } from './Card.jsx'\n"
        "import { again } from './again.js'\n"
        "import { shadowed } from './shadowed.js'\n"
        "import './side-effect.css'\n"
        "export { again }\n"
        "export default function A() {\n"
        "  const [v] = useState(0)\n"
        "  const f = (shadowed) => shadowed + v\n"
        "  return <Card><parts.Item n={f(1)} /></Card>\n"
        "}\n", encoding="utf-8")
    (bad / "Fine.js").write_text(              # 정상 — 걸리면 안 된다
        "import { a, b as c } from './x.js'\n"
        "export const sum = () => a + c\n", encoding="utf-8")
    imports = _scan(bad, tmp_path, imports_only=True)["imports"]
    assert _scan(bad, tmp_path)["imports"] == imports
    hits = sorted((h["file"], h["line"], h["name"]) for h in imports)
    assert hits == [("Mixed.jsx", 1, "React"), ("Mixed.jsx", 1, "memo"),
                    ("Mixed.jsx", 3, "def"), ("Mixed.jsx", 6, "shadowed")]


@pytest.mark.parametrize("target", [SRC, SPECS], ids=["src", "tests"])
def test_frontend_modules_have_no_unused_imports(target, tmp_path, request):
    result = request.getfixturevalue("source_scan") if target == SRC else _scan(target, tmp_path, imports_only=True)
    hits = result["imports"]
    where = target.relative_to(FRONTEND).as_posix()
    assert not hits, "import 했지만 어디서도 쓰지 않는 이름(쓰던 코드를 지우고 남은 줄):\n" + "\n".join(
        f"  {where}/{h['file']}:{h['line']}  {h['name']}" for h in hits)
