"""화면에 서는 글에 기술 문구(종료 코드 · HTTP 상태 · 예외 이름 · 스택 · id)가 새로 들어오면 실패한다(D736).

낱말 목록을 따로 두지 않는다. 오류를 사람의 말로 바꾸는 `frontend/src/lib/plainText.js` 의 판정을 셸과 Chat 의 소스에 적힌 글(문자열 · 템플릿 · JSX)에 그대로 댄다.
빈칸(`${…}` · `{…}`)은 숫자로 채워 `Exited with code ${code}` 도 잡는다. 실행 중에 들어오는 글은 같은 판정을 지나는 부품들이 막는다(`test_error_boundary_card.py`).
"""
from __future__ import annotations

import functools
import json
import os
import re
import shutil
import subprocess

import pytest

from _babel_scan import FRONTEND, babel_missing
from _paths import REPO_ROOT

ROOTS = ("frontend/src", "runtime/apps/web/src", "runtime/packages/client-runtime/src")
SOURCE = re.compile(r"\.[jt]sx?$")
TESTS = re.compile(r"\.(?:test|spec|stories|d)\.[jt]sx?$|/(?:__tests__|test|node_modules)/")

#: 걸리는 글이 화면에 그대로 서지 않는 파일과 그 까닭. `S01` 꼴은 기술 문구 감사의 항목 번호다 - 그 영역의 작업이 고치면 줄을 지운다
ALLOWED = {
    "frontend/src/api.js": "`plainError` 가 문장으로 바꾼다",
    "frontend/src/lib/errorText.js": "서버의 글을 알아보는 낱말이다",
    "frontend/src/features/agent-hub/connect/keyNextStepModel.js": "서버의 글을 알아보는 낱말이다",
    "frontend/src/components/inbox/RequestedTasks.jsx": "Status 는 낱말이다(`Status: Running`)",
    "runtime/apps/web/src/cloud/relayClientInstallDialog.ts": "오류 객체의 글이라 화면 앞에서 문장이 된다",
    "runtime/apps/web/src/components/media/mediaContent.ts": "오류 객체의 글이라 화면 앞에서 문장이 된다",
    "runtime/apps/web/src/environments/primary/auth.ts": "오류 객체의 글이라 화면 앞에서 문장이 된다",
    "runtime/packages/client-runtime/src/rpc/http.ts": "오류 객체의 글이라 화면 앞에서 문장이 된다",
    "runtime/packages/client-runtime/src/engineToolSummary.ts": "status 는 도구가 묻는 것의 이름이다(`task status`)",
    "runtime/apps/web/src/lib/chunkReloadGuard.ts": "브라우저의 오류를 알아보는 글이다",
    "runtime/apps/web/src/components/settings/AcpSessionManagementSection.tsx": "붙여 넣을 JSON 의 보기다",
    "runtime/apps/web/src/components/settings/ThemeImportDialog.tsx": "붙여 넣을 JSON 의 보기다",
    "frontend/src/components/settings/ConnectSection.jsx": "P07",
    "runtime/packages/client-runtime/src/relay/errorPresentation.ts": "P04",
}

SCRIPT = r"""
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { pathToFileURL } from 'node:url'

const { frontend, sources, samples } = JSON.parse(readFileSync(0, 'utf8'))
const load = createRequire(`${frontend}/package.json`)
const { parse } = load('@babel/parser')
const traverse = load('@babel/traverse').default
const { isTechnicalText, plainErrorText } = await import(pathToFileURL(`${frontend}/src/lib/plainText.js`))

const BLANK = '404'
const words = (text) => text.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim()
const isClassList = (text) => !/\s/.test(text) || /\]:|_&\]/.test(text)
const inLog = (path) => path.findParent((p) => p.isCallExpression() && p.get('callee.object').isIdentifier({ name: 'console' }))
const child = (node) => {
  if (node.type === 'JSXText') return node.value
  if (node.type !== 'JSXExpressionContainer') return ' '
  return node.expression.type === 'StringLiteral' ? node.expression.value : BLANK
}

const hits = []
const scan = (name, code) => {
  const plugins = name.endsWith('.ts') ? ['typescript'] : name.endsWith('.tsx') ? ['typescript', 'jsx'] : ['jsx']
  const check = (path, raw) => {
    const text = raw.replace(/\s+/g, ' ').trim()
    if (isTechnicalText(text) && words(plainErrorText(text)) !== words(text) && !inLog(path)) hits.push([name, path.node.loc.start.line, text])
  }
  const literal = (path, text) => { if (!isClassList(text)) check(path, text) }
  const element = (path) => { if (path.node.children.some((node) => node.type === 'JSXText' && /\w/.test(node.value))) check(path, path.node.children.map(child).join('')) }
  traverse(parse(code, { sourceType: 'module', plugins }), {
    StringLiteral: (path) => literal(path, path.node.value),
    TemplateLiteral: (path) => literal(path, path.node.quasis.map((part) => part.value.cooked ?? part.value.raw).join(BLANK)),
    JSXElement: element,
    JSXFragment: element,
  })
}
for (const [name, file] of Object.entries(sources)) scan(name, readFileSync(file, 'utf8'))
for (const [name, code] of Object.entries(samples)) scan(name, code)
console.log(JSON.stringify(hits))
"""

SAMPLES = {
    "bad.jsx": "\n".join([
        "const a = <p>Exited with code {code}</p>",
        "const b = `Request failed · HTTP ${status}`",
        "const c = 'The agent was killed by signal SIGTERM'",
        "const d = <>Thread 3f2c9a1e-12ab-4cde-8f01-1234567890ab is gone</>",
        "const e = { title: 'TypeError: x is undefined' }",
    ]),
    "good.tsx": "\n".join([
        "const a = <p className=\"flex [&>svg]:size-4\">{code}</p>",
        "const b = `Couldn't load ${name}`",
        "const c = ['Not found', 'Signal strength is low', 'ENOENT']",
        "console.error(`exited with code ${code as number}`)",
        "const d = <>Runs: {count}</>",
    ]),
}


@functools.cache
def _hits() -> list[tuple[str, int, str]]:
    if missing := babel_missing():
        (pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip)(missing)
    found = [path for root in ROOTS for path in (REPO_ROOT / root).rglob("*") if SOURCE.search(path.name) and path.is_file()]
    sources = {path.relative_to(REPO_ROOT).as_posix(): str(path) for path in found if not TESTS.search(path.as_posix())}
    assert len(sources) > 500, "소스를 읽지 못했다"
    sent = json.dumps({"frontend": FRONTEND.as_posix(), "sources": sources, "samples": SAMPLES})
    done = subprocess.run([shutil.which("node"), "--input-type=module", "-e", SCRIPT], input=sent, capture_output=True, encoding="utf-8", timeout=300)
    assert done.returncode == 0, done.stderr[-3000:]
    return [tuple(hit) for hit in json.loads(done.stdout)]


def test_the_scan_finds_technical_text_and_leaves_plain_text_alone():
    assert [line for name, line, _ in _hits() if name == "bad.jsx"] == [1, 2, 3, 4, 5]
    assert [hit for hit in _hits() if hit[0] == "good.tsx"] == []


def test_no_screen_says_a_code_a_status_an_exception_or_an_id():
    new = [f"{name}:{line}  {text[:160]}" for name, line, text in _hits() if name not in ALLOWED and name not in SAMPLES]
    assert not new, "사람이 읽는 짧은 문장으로 적는다. 원문은 접힌 Details 나 로그에만 둔다(docs/design-standard.md):\n" + "\n".join(new)
