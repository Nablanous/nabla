"""Chat · Inbox · Tasks · Settings 는 한 문서 안의 React 앱 하나다(D685 Milestone 3) - Nabla 와 런타임 사이에 틀(iframe)도 창 사이의 글(postMessage)도 없다.

남는 iframe 은 런타임이 남의 내용을 가두는 상자뿐이다(`CONTENT_FRAMES`). 상자는 스크립트와 앱의 출처를 함께 주지 않는다 - `allow-scripts` 와
`allow-same-origin` 을 함께 받은 문서는 제 sandbox 속성을 지우고 상자를 벗는다. sandbox 는 구문 나무로 읽어 가질 수 있는 값을 모두 풀고, 풀지 못하면
실패한다(`tests/_babel_scan.py` - 프런트의 `@babel/parser` 가 있어야 돈다). 새 iframe 이 꼭 필요하면 그 까닭과 함께 표에 더한다.
두 소스 나무를 파일 시스템에서 바로 훑는다 - 아직 추적하지 않은 새 파일과 공개판 사본(D663)도 잰다.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from _babel_scan import babel_missing, scan
from _paths import REPO_ROOT

APP = REPO_ROOT / "frontend" / "src"
RUNTIME = REPO_ROOT / "runtime" / "apps" / "web" / "src"
#: 런타임 안의 Nabla 층 - Nabla 의 호스트를 받는 코드다
RUNTIME_NABLA = RUNTIME / "nabla"
SOURCE = {".js", ".jsx", ".ts", ".tsx"}

#: 남의 내용을 가두는 상자 - 파일 → 그 안에 드는 것
CONTENT_FRAMES = {
    "runtime/apps/web/src/components/chat/McpAppFrame.tsx": "an MCP app's own interface",
    "runtime/apps/web/src/components/files/BrowserDocumentFrame.tsx": "HTML and PDF files from a thread",
    "runtime/apps/web/src/components/files/DocumentPages.tsx": "converted document pages",
    "runtime/apps/web/src/components/files/FontViewer.tsx": "a font preview",
    "runtime/apps/web/src/components/guest/GuestHtmlRender.tsx": "HTML a guest renders",
}
#: sandbox 없이 서는 상자 - 파일 → 그 수. Chromium 의 PDF 플러그인은 sandbox 를 받은 틀에서 돌지 않는다(그 src 는 파일 하나의 자산 허가다)
UNSANDBOXED = {"runtime/apps/web/src/components/files/BrowserDocumentFrame.tsx": 1}

FRAME = re.compile(r"<iframe\b|createElement\(\s*['\"]iframe['\"]\s*\)")
SANDBOX_SET = re.compile(r"\.sandbox\s*=(?!=)|\.sandbox\.(?:add|replace|toggle|value)\b|setAttribute\(\s*['\"]sandbox['\"]")
# 창의 글만 - WebSocket 의 `onmessage` · `socket.addEventListener('message', …)` 는 창 사이 길이 아니다
POST = re.compile(r"\.postMessage\(|(?:^|[^\w.]|\bwindow\.)addEventListener\(\s*['\"]message['\"]|\bwindow\.(?:top|parent|opener)\b|\.contentWindow\b")
EMBED = re.compile(r"\?surface=|\.get\(\s*['\"]surface['\"]\s*\)|__nablaSurfaceHost|nabla:surface-host")


def _sources(root: Path) -> list[Path]:
    """시험이 아닌 소스 파일 - 시험(`*.test.*` · `test/`)은 상자를 흉내 내려고 iframe 을 쓸 수 있다"""
    return sorted(path for path in root.rglob("*")
                  if path.suffix in SOURCE and path.is_file() and ".test." not in path.name and "test" not in path.relative_to(root).parts)


def _rel(path: Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


def _babel():
    missing = babel_missing()
    if missing:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop(missing)


def test_the_scan_reads_both_trees():
    # 빈 입력으로 초록이 되지 않게 - 두 나무의 진입점과 상자를 읽었는가
    names = {_rel(path) for path in _sources(APP) + _sources(RUNTIME)}
    assert {"frontend/src/main.jsx", "frontend/src/features/chat/runtimeHost.js", "runtime/apps/web/src/nabla/native.tsx"} <= names
    assert set(CONTENT_FRAMES) <= names


def test_nabla_and_the_runtime_draw_no_frame_but_the_content_boxes():
    framed = {_rel(path) for path in _sources(APP) + _sources(RUNTIME) if FRAME.search(path.read_text(encoding="utf-8"))}
    assert framed == set(CONTENT_FRAMES), (
        f"only the content boxes may draw an iframe; new: {sorted(framed - set(CONTENT_FRAMES))}, gone: {sorted(set(CONTENT_FRAMES) - framed)}")


def test_no_script_writes_a_sandbox():
    for path in _sources(APP) + _sources(RUNTIME):
        assert not SANDBOX_SET.search(path.read_text(encoding="utf-8")), f"{_rel(path)} sets a sandbox from script - write it on the element"


def test_no_box_gives_its_scripts_the_app_origin(tmp_path):
    """JSX 의 `<iframe>` 마다 sandbox 가 가질 수 있는 값을 모두 푼다 - 풀지 못하는 식 · 펼친 속성 · 빠질 수 있는 값 · 값 없는 sandbox · 스크립트로 만든
    iframe 은 실패다"""
    _babel()
    files = {}
    for path in _sources(APP) + _sources(RUNTIME):
        text = path.read_text(encoding="utf-8")
        if "iframe" in text.lower():
            files[_rel(path)] = text
    found = scan(tmp_path, "frames", files)
    assert found["violations"] == []
    assert found["unsandboxed"] == UNSANDBOXED
    assert found["frames"] >= len(CONTENT_FRAMES)                 # 빈 입력으로 초록이 되지 않게


def test_the_sandbox_reading_fails_closed(tmp_path):
    """읽는 쪽이 정말 닫힌 쪽으로 실패하는지 - 이어 붙인 값 · 상수 · 템플릿으로 지은 두 권한, 모르는 식, 펼친 속성, 빠질 수 있는 값, 값 없는 sandbox 와
    `true`(React 는 둘 다 속성을 빼고 그린다), 스크립트로 만든 iframe"""
    _babel()
    bad = {
        "concat.tsx": 'export const A = () => <iframe title="a" sandbox={"allow-scripts" + " allow-same-origin"} />;',
        "const.tsx": ('const BOTH = `allow-scripts ${"allow-same-origin"}`;\n'
                      'export const B = (p: { ok: boolean }) => <iframe title="b" sandbox={p.ok ? "allow-forms" : BOTH} />;'),
        "dynamic.tsx": 'export const C = (p: { flags: string }) => <iframe title="c" sandbox={p.flags} />;',
        "spread.tsx": 'export const D = (p: object) => <iframe title="d" sandbox="" {...p} />;',
        "omitted.tsx": 'export const E = (p: { on: boolean }) => <iframe title="e" sandbox={p.on ? "allow-forms" : undefined} />;',
        "created.ts": 'export const F = () => document.createElement("iframe");',
        "bare.tsx": 'export const H = () => <iframe title="h" sandbox />;',
        "true.tsx": 'export const I = () => <iframe title="i" sandbox={true} />;',
    }
    found = scan(tmp_path, "frames", bad)
    assert sorted({violation["file"] for violation in found["violations"]}) == sorted(bad)
    good = {"good.tsx": ('const S = "allow-scripts allow-forms";\n'
                         'export const G = (p: { x: boolean }) => <iframe title="g" sandbox={p.x ? S : ""} />;\n'
                         'export const J = () => <iframe title="j" sandbox="" />;')}
    assert scan(tmp_path, "frames", good) == {"frames": 2, "unsandboxed": {}, "violations": []}


def test_the_app_and_the_runtime_nabla_layer_post_no_messages_between_windows():
    """Nabla 와 런타임은 호스트(같은 React 트리 안의 값과 함수)로만 잇는다 - 다른 창을 부르거나 듣지 않는다"""
    for path in _sources(APP) + _sources(RUNTIME_NABLA):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            assert not POST.search(line), f"{_rel(path)}:{number}: {line.strip()}"


def test_the_entry_has_no_embed_mode():
    """옛 `?surface=` 문서(틀 안의 Inbox · Tasks · Settings)는 없다 - 그 주소는 여느 앱이다"""
    for path in _sources(APP):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            assert not EMBED.search(line), f"{_rel(path)}:{number}: {line.strip()}"
