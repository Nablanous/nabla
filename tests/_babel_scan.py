"""프런트의 `@babel/parser` · `@babel/traverse` 로 JS · TS 소스를 읽어 재는 node 도우미 - 거버넌스 시험이 정규식이 놓치는 꼴(여러 줄 import,
식으로 지은 sandbox)을 구문 나무로 잰다(D685 M3 리뷰).

두 가지를 잰다. `frames` 는 JSX `<iframe>` 마다 `sandbox` 가 가질 수 있는 값을 정적으로 모두 푼다 - 글자 · 이음 · 조건 · 같은 파일의 `const` 만 풀고,
풀지 못하는 식 · 펼친 속성(`{...props}`) · 실행 중에 빠질 수 있는 값 · 값 없는 `sandbox`(React 에게는 `true` 라 속성을 빼고 그린다) · 스크립트로 만든
iframe 은 위반이다(닫힌 쪽으로 실패). sandbox 가 아예 없는 iframe 은 파일마다 센다. `imports` 는 정적 import · 다시 내보내기 · require(TS 의
`import x = require()` 포함)가 `runtime/` 안이나 `@nabla-engine/*` 를 가리키는지, 동적 import 가 어디서 무엇을 읽는지 적는다.

`js_function` 은 node 없이 글자로 함수 하나의 몸을 떼어 준다.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from _paths import REPO_ROOT

FRONTEND = REPO_ROOT / "frontend"
RUNTIME = REPO_ROOT / "runtime"

SCRIPT = r"""
'use strict'
const fs = require('fs')
const path = require('path')
const { parse } = require('@babel/parser')
const traverse = require('@babel/traverse').default

const request = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'))
const OMITTED = { omitted: true }
const MAX_VALUES = 64

function parseSource(file, text) {
  const plugins = /\.[cm]?ts$/.test(file) ? ['typescript'] : file.endsWith('.tsx') ? ['typescript', 'jsx'] : ['jsx']
  const sourceType = /\.c[jt]s$/.test(file) ? 'unambiguous' : 'module'
  return parse(text, { sourceType, plugins, sourceFilename: file })
}

function union(a, b) {
  if (a === null || b === null) return null
  const out = [...a, ...b]
  return out.length > MAX_VALUES ? null : out
}

function concat(a, b) {
  if (a === null || b === null || a.includes(OMITTED) || b.includes(OMITTED)) return null
  const out = []
  for (const x of a) for (const y of b) out.push(x + y)
  return out.length > MAX_VALUES ? null : out
}

// Every value the expression can take, OMITTED for a value that drops the attribute, or null when only running the code would tell.
function values(p, seen) {
  const n = p.node
  switch (n.type) {
    case 'StringLiteral':
      return [n.value]
    case 'TemplateLiteral': {
      let out = [n.quasis[0].value.cooked]
      const expressions = p.get('expressions')
      for (let i = 0; i < expressions.length; i++) {
        out = concat(concat(out, values(expressions[i], seen)), [n.quasis[i + 1].value.cooked])
        if (out === null) return null
      }
      return out
    }
    case 'BooleanLiteral':
    case 'NullLiteral':
      return [OMITTED]
    case 'Identifier': {
      if (n.name === 'undefined' && !p.scope.getBinding('undefined')) return [OMITTED]
      const binding = p.scope.getBinding(n.name)
      if (!binding || binding.kind !== 'const' || !binding.path.isVariableDeclarator() || seen.has(binding)) return null
      const init = binding.path.get('init')
      if (!init.node) return null
      seen.add(binding)
      const found = values(init, seen)
      seen.delete(binding)
      return found
    }
    case 'ConditionalExpression':
      return union(values(p.get('consequent'), seen), values(p.get('alternate'), seen))
    case 'LogicalExpression':
      return union(values(p.get('left'), seen), values(p.get('right'), seen))
    case 'BinaryExpression':
      return n.operator === '+' ? concat(values(p.get('left'), seen), values(p.get('right'), seen)) : null
    case 'TSAsExpression':
    case 'TSSatisfiesExpression':
    case 'TSNonNullExpression':
    case 'TSTypeAssertion':
    case 'ParenthesizedExpression':
      return values(p.get('expression'), seen)
    default:
      return null
  }
}

function calleeName(callee) {
  if (callee.type === 'Identifier') return callee.name
  if (callee.type === 'MemberExpression' && !callee.computed && callee.property.type === 'Identifier') return callee.property.name
  return null
}

function scanFrames(files) {
  const out = { frames: 0, unsandboxed: {}, violations: [] }
  const violation = (file, node, reason) => {
    out.violations.push({ file, line: node.loc ? node.loc.start.line : 0, reason })
  }
  for (const { path: file, text } of files) {
    let ast
    try {
      ast = parseSource(file, text)
    } catch (error) {
      out.violations.push({ file, line: 0, reason: `cannot be parsed: ${error.message}` })
      continue
    }
    traverse(ast, {
      JSXOpeningElement(p) {
        const name = p.node.name
        if (name.type !== 'JSXIdentifier' || name.name !== 'iframe') return
        out.frames += 1
        const attributes = p.get('attributes')
        if (attributes.some((attribute) => attribute.isJSXSpreadAttribute())) return violation(file, p.node, 'spread attributes hide its sandbox')
        const sandbox = attributes.find((attribute) => attribute.node.name && attribute.node.name.name === 'sandbox')
        if (!sandbox) {
          out.unsandboxed[file] = (out.unsandboxed[file] || 0) + 1
          return
        }
        const value = sandbox.node.value
        if (value === null) return violation(file, p.node, 'a bare sandbox is true to React, which leaves the attribute out')
        const found = value.type === 'StringLiteral' ? [value.value]
          : value.type === 'JSXExpressionContainer' ? values(sandbox.get('value').get('expression'), new Set()) : null
        if (found === null) return violation(file, p.node, 'its sandbox cannot be read without running the code')
        if (found.includes(OMITTED)) return violation(file, p.node, 'its sandbox can be left out at runtime')
        for (const one of found) {
          const tokens = new Set(one.split(/\s+/).filter(Boolean))
          if (tokens.has('allow-scripts') && tokens.has('allow-same-origin')) violation(file, p.node, `sandbox "${one}" gives scripts the app's origin`)
        }
      },
      CallExpression(p) {
        const first = p.node.arguments[0]
        if (calleeName(p.node.callee) === 'createElement' && first && first.type === 'StringLiteral' && first.value.toLowerCase() === 'iframe') {
          violation(file, p.node, 'creates an iframe from script')
        }
      },
    })
  }
  return out
}

function scanImports(files, runtimeRoot, nativeSpecifier) {
  const out = { static: [], dynamic: [], violations: [] }
  const intoRuntime = (file, specifier) => {
    if (specifier.startsWith('@nabla-engine/')) return true
    if (!specifier.startsWith('.')) return false
    const relative = path.relative(runtimeRoot, path.resolve(path.dirname(file), specifier))
    return relative === '' || (!relative.startsWith('..') && !path.isAbsolute(relative))
  }
  const literal = (node) => node && (node.type === 'StringLiteral' ? node.value
    : node.type === 'TemplateLiteral' ? node.quasis[0].value.cooked : null)
  const dynamicImport = (file, node, argument) => {
    const specifier = literal(argument)
    if (specifier === null) return
    if (specifier === nativeSpecifier) out.dynamic.push({ file, line: node.loc.start.line, specifier })
    else if (intoRuntime(file, specifier)) out.violations.push({ file, line: node.loc.start.line, specifier, reason: 'reads the runtime other than through its native module' })
  }
  for (const { path: file, text } of files) {
    let ast
    try {
      ast = parseSource(file, text)
    } catch (error) {
      out.violations.push({ file, line: 0, specifier: '', reason: `cannot be parsed: ${error.message}` })
      continue
    }
    traverse(ast, {
      'ImportDeclaration|ExportNamedDeclaration|ExportAllDeclaration'(p) {
        const source = p.node.source
        if (source && intoRuntime(file, source.value)) out.static.push({ file, line: p.node.loc.start.line, specifier: source.value, kind: p.node.type })
      },
      TSImportEqualsDeclaration(p) {
        const reference = p.node.moduleReference
        if (reference.type === 'TSExternalModuleReference' && intoRuntime(file, reference.expression.value)) {
          out.static.push({ file, line: p.node.loc.start.line, specifier: reference.expression.value, kind: p.node.type })
        }
      },
      ImportExpression(p) {
        dynamicImport(file, p.node, p.node.source)
      },
      CallExpression(p) {
        const callee = p.node.callee
        const first = p.node.arguments[0]
        if (callee.type === 'Import') dynamicImport(file, p.node, first)
        else if (callee.type === 'Identifier' && callee.name === 'require' && first && first.type === 'StringLiteral' && intoRuntime(file, first.value)) {
          out.static.push({ file, line: p.node.loc.start.line, specifier: first.value, kind: 'require' })
        }
      },
    })
  }
  return out
}

const result = request.mode === 'frames' ? scanFrames(request.files)
  : scanImports(request.files, request.runtimeRoot, request.nativeSpecifier)
process.stdout.write(JSON.stringify(result))
"""


def js_function(text: str, name: str) -> str:
    """`function <name>(` 의 몸. 인자의 기본값도 함수를 부를 수 있어(`choice = createChoice()`) 인자 목록도 괄호의 짝으로 건넌다.
    문자열과 템플릿에는 짝이 맞는 괄호만 있는 소스에 쓴다."""
    start = re.search(rf"\bfunction {name}\(", text)
    assert start, f"function {name} 이 없다"

    def pair(at: int) -> int:
        opening, depth = text[at], 0
        closing = {"(": ")", "{": "}"}[opening]
        for i in range(at, len(text)):
            depth += (text[i] == opening) - (text[i] == closing)
            if depth == 0:
                return i
        raise AssertionError(f"function {name} 의 끝을 못 찾았다")

    open_at = text.index("{", pair(start.end() - 1))
    return text[open_at:pair(open_at) + 1]


def babel_missing() -> str | None:
    """node 와 프런트의 `@babel/parser` · `@babel/traverse` 가 없으면 그 까닭, 있으면 None"""
    if not shutil.which("node"):
        return "node is not on PATH"
    for package in ("parser", "traverse"):
        if not (FRONTEND / "node_modules" / "@babel" / package / "package.json").is_file():
            return f"frontend/node_modules/@babel/{package} is missing (run npm ci in frontend)"
    return None


def scan(workdir: Path, mode: str, files: dict[str, str], **extra) -> dict:
    """`files` 는 경로 → 본문이다. 경로는 판정에만 쓰인다(`imports` 는 상대 경로를 그 자리에서 푼다)."""
    script = workdir / "babel_scan.cjs"
    script.write_text(SCRIPT, encoding="utf-8")
    request = workdir / f"babel_scan_{mode}.json"
    request.write_text(json.dumps({"mode": mode, "files": [{"path": p, "text": t} for p, t in files.items()], **extra}),
                       encoding="utf-8")
    proc = subprocess.run([shutil.which("node"), str(script), str(request)], cwd=str(FRONTEND),
                          env=dict(os.environ, NODE_PATH=str(FRONTEND / "node_modules")),
                          capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert proc.returncode == 0, proc.stderr[-3000:]
    return json.loads(proc.stdout)
