"""실패를 알리는 부품들은 짧은 한 줄과 다음 동작만 보인다(D723 · D736) - 화면 울타리(`ErrorBoundary`) · `Notice` · `ErrorState` · `ErrorLine` · `ErrorNote` · `Toast`.

부품마다 같은 날것의 오류(종료 코드 · 예외 이름 · 스택 · id)를 넣어 그리고, 마크업을 접힌 만큼만 읽는다. 처음 보이는 글은 한 줄과 단추뿐이고, `Details` 를 펼쳐도 사람이
읽는 말이며, 원문은 그 안에서 한 번 더 접힌 `Original message` 에 그대로 남는다. 울타리는 React 의 서버 렌더가 타지 않으므로 인스턴스에 오류 상태를 넣고 `render()` 를 그린다.
"""
import functools
import json
import os
import shutil
import subprocess
from html.parser import HTMLParser

import pytest

from _paths import REPO_ROOT

UUID = "3f2c9a1e-12ab-4cde-8f01-1234567890ab"
RAW = f"Codex CLI exited with code 1: TypeError: thread {UUID} is undefined\n    at start (codex.js:3:9)"
STACK = "    at Broken (Broken.jsx:3:1)\n    at Runs (Runs.jsx:9:3)"
MARKS = ("exited with code", "TypeError", "undefined", UUID, ".js")

ENTRY = r"""
import { renderToStaticMarkup as render } from 'react-dom/server'
import ErrorBoundary from './src/components/ErrorBoundary.jsx'
import ErrorLine from './src/components/ErrorLine.jsx'
import Notice from './src/components/Notice.jsx'
import Toast from './src/components/Toast.jsx'
import ErrorNote from './src/components/inbox/ErrorNote.jsx'
import ErrorState from './src/components/ui/ErrorState.jsx'

const RAW = process.env.RAW_ERROR
const act = () => {}
const crash = (props, error = new Error(RAW)) => {
  const boundary = new ErrorBoundary({ children: null, ...props })
  boundary.state = { error, stack: process.env.RAW_STACK }
  return render(boundary.render())
}

export const cases = {
  notice: render(<Notice tone="err" title={RAW} action={{ label: 'Retry', onClick: act }} onClose={act}>The next run uses the new settings.</Notice>),
  state: render(<ErrorState title="Couldn't load runs" detail={RAW} onRetry={act} />),
  page: render(<ErrorState page title="Couldn't load runs" detail={RAW} onRetry={act} />),
  quiet: render(<ErrorState title="Couldn't load runs" detail="Couldn't load runs." onRetry={act} />),
  line: render(<ErrorLine text="Couldn't send this message" raw={RAW} onRetry={act} />),
  note: render(<ErrorNote error={{ line: "Couldn't save", detail: RAW }} />),
  toast: render(<Toast message={{ text: RAW, tone: 'err' }} onClose={act} />),
  crash: crash({ label: 'Runs' }),
  crash_text: crash({}, RAW),
  crash_stale: crash({ label: 'Runs' }, Object.assign(new Error(RAW), { reloadPage: true })),
  crash_dialog: crash({ label: 'Settings', overlay: true, onClose: act }),
}
"""

SCRIPT = r"""
const esbuild = require('esbuild')
const Module = require('module')
const path = require('path')
const result = esbuild.buildSync({
  stdin: { contents: process.env.ENTRY, resolveDir: process.cwd(), sourcefile: 'failure-parts-entry.jsx', loader: 'jsx' },
  bundle: true, write: false, platform: 'node', format: 'cjs', jsx: 'automatic', external: ['react', 'react-dom'],
  define: { 'import.meta.glob': 'emptyGlob', 'import.meta.env': '{}' },
  banner: { js: 'const emptyGlob = () => ({})' },
})
const filename = path.resolve('failure-parts-test.cjs')
const compiled = new Module(filename)
compiled.paths = Module._nodeModulePaths(process.env.NODE_PATH || process.cwd())
compiled._compile(result.outputFiles[0].text, filename)
process.stdout.write(JSON.stringify(compiled.exports.cases))
"""


@functools.cache
def _cases() -> dict[str, str]:
    frontend = REPO_ROOT / "frontend"
    node_modules = frontend / "node_modules"
    if not (node_modules / "esbuild").exists() and len(REPO_ROOT.parents) >= 2:
        alt = REPO_ROOT.parents[1] / "nabla" / "frontend" / "node_modules"
        if (alt / "esbuild").exists():
            node_modules = alt
    if not shutil.which("node") or not (node_modules / "esbuild").exists():
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("frontend tools are not installed")
    env = dict(os.environ, NODE_PATH=str(node_modules), ENTRY=ENTRY, RAW_ERROR=RAW, RAW_STACK=STACK)
    result = subprocess.run(["node", "-"], input=SCRIPT, cwd=frontend, env=env, capture_output=True, encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


class _Shown(HTMLParser):
    """`opened` 겹까지 펼쳤을 때 사람에게 닿는 글 - 요소의 글과 이름 · 툴팁(`aria-label` · `title`)."""

    def __init__(self, opened: int):
        super().__init__()
        self.opened, self.depth, self.summary, self.texts = opened, 0, False, []

    @property
    def reaches(self) -> bool:
        return self.depth <= self.opened or (self.summary and self.depth == self.opened + 1)

    def handle_starttag(self, tag, attrs):
        self.depth += tag == "details"
        self.summary = self.summary or tag == "summary"
        self.texts += [value for key, value in attrs if key in ("aria-label", "title") and value and self.reaches]

    def handle_endtag(self, tag):
        self.depth -= tag == "details"
        self.summary = self.summary and tag != "summary"

    def handle_data(self, data):
        if self.reaches:
            self.texts.append(data)


def _shown(html: str, opened: int = 0) -> list[str]:
    reader = _Shown(opened)
    reader.feed(html)
    return list(dict.fromkeys(reader.texts))                  # 단추의 이름과 툴팁처럼 같은 글은 한 번 센다


def test_a_failure_shows_one_line_and_its_next_action():
    seen = {name: _shown(html) for name, html in _cases().items()}
    assert seen == {
        "notice": ["Error", "Codex CLI stopped.", "Details", "Retry", "Dismiss"],
        "state": ["Error", "Couldn't load runs", "Details", "Retry"],
        "page": ["Error", "Couldn't load runs", "Details", "Retry"],
        "quiet": ["Error", "Couldn't load runs", "Retry"],             # 더 할 말이 없으면 Details 도 없다
        "line": ["Couldn't send this message", "Retry", "Details"],
        "note": ["Couldn't save", "Details"],
        "toast": ["Error", "Codex CLI stopped.", "Dismiss"],
        "crash": ["Error", "Couldn't show Runs", "Details", "Try again"],
        "crash_text": ["Error", "Couldn't show this screen", "Details", "Try again"],
        "crash_stale": ["Error", "Couldn't show Runs", "Details", "Reload"],
        "crash_dialog": ["Couldn't show Settings", "Error", "Details", "Try again", "Dismiss"],
    }


@pytest.mark.parametrize("name", ["notice", "state", "note", "crash", "crash_text", "crash_dialog"])
def test_the_raw_text_stays_one_fold_deeper_than_details(name):
    html = _cases()[name]
    opened = " ".join(_shown(html, opened=1))
    assert "Original message" in opened and not [mark for mark in MARKS if mark in opened]
    assert RAW in "".join(_shown(html, opened=2))


def test_extra_notes_are_folded_and_the_crash_report_keeps_the_component_stack():
    assert "The next run uses the new settings." in _shown(_cases()["notice"], opened=1)
    assert f"Runs: {RAW}\n\n{STACK.strip()}" in _shown(_cases()["crash"], opened=2)            # 복사해 버그 보고에 붙이는 글
