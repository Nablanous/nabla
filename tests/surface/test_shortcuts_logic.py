"""단축키 표기 - `frontend/src/lib/shortcuts.js` 를 node 로 불러 잰다(UI3, ui-overhaul C14 · B14).

화면의 `⌘Z` 가 윈도우 사용자에게는 `Ctrl+Z` 로 읽혀야 한다. 판 문자열을 인자로 받는 순수 함수라 맥 · 윈도우 · 리눅스를 한 프로세스에서 모두 잰다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "lib" / "shortcuts.js"

SCENARIO = r"""
import { pathToFileURL } from 'node:url'
const m = await import(pathToFileURL(process.argv[2]).href)
const out = {}
const MAC = 'MacIntel', WIN = 'Win32', LIN = 'Linux x86_64'
const combos = ['mod+s', 'mod+z', 'mod+shift+z', 'mod+c', 'mod+d', 'mod+a', 'mod+enter', 'delete', 'esc', 'space', 'mod+alt+shift+k']
out.mac = Object.fromEntries(combos.map((c) => [c, m.shortcutLabel(c, MAC)]))
out.win = Object.fromEntries(combos.map((c) => [c, m.shortcutLabel(c, WIN)]))
out.lin = [m.shortcutLabel('mod+s', LIN), m.shortcutLabel('mod+shift+z', LIN)]
out.platforms = [MAC, 'iPhone', 'iPad', WIN, LIN, '', undefined, null].map((p) => m.isMacPlatform(p))
out.empty = [m.shortcutLabel(''), m.shortcutLabel(undefined), m.shortcutLabel('  +  ')]
out.unknown = [m.shortcutLabel('mod+f5', WIN), m.shortcutLabel('tab', WIN), m.shortcutLabel('mod+tab', MAC)]
out.tooltip = [m.withShortcut('Undo', 'mod+z', WIN), m.withShortcut('Undo', 'mod+z', MAC), m.withShortcut('Close', '', WIN)]
// IME 조합 키(lib/shortcuts.js 의 isComposingKey - Workspace 목록 · 봇 대화 입력창이 쓴다). 합성 이벤트와 날 이벤트의 두 꼴을 모두 읽는다
out.composing = [{ key: 'ArrowDown', isComposing: true }, { key: 'Tab', keyCode: 229 }, { key: 'Escape', nativeEvent: { isComposing: true } },
  { key: 'Home', nativeEvent: { keyCode: 229 } }, { key: 'ArrowDown' }, { key: 'Tab', keyCode: 9, nativeEvent: { isComposing: false, keyCode: 9 } }, null]
  .map((e) => m.isComposingKey(e))
// navigator 는 Node 21 부터 전역에 있다(CI 의 Node 20 에는 없다) - 판 읽기는 전역을 덮어써서 버전과 무관하게 잰다
const stub = (value) => Object.defineProperty(globalThis, 'navigator', { value, configurable: true, writable: true })
stub(undefined)
out.noNavigator = [m.detectPlatform(), m.shortcutLabel('mod+s')]
stub({ platform: 'MacIntel', userAgent: 'x' })
out.fromPlatform = m.detectPlatform()
stub({ userAgentData: { platform: 'macOS' }, platform: 'Win32', userAgent: 'x' })
out.fromUserAgentData = [m.detectPlatform(), m.shortcutLabel('mod+s')]       // userAgentData 가 platform 보다 먼저다
stub({ platform: '', userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)' })
out.fromUserAgent = m.shortcutLabel('mod+s')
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
    runner = tmp_path_factory.mktemp("shortcuts") / "scenario.mjs"
    runner.write_text(SCENARIO, encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(MODULE)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_mac_uses_glyphs_in_the_systems_order(result):
    mac = result["mac"]
    assert mac["mod+s"] == "⌘S"
    assert mac["mod+shift+z"] == "⇧⌘Z"             # 맥은 ⇧ 가 ⌘ 앞이다
    assert mac["mod+enter"] == "⌘↵"
    assert mac["mod+alt+shift+k"] == "⌥⇧⌘K"
    assert mac["delete"] == "Delete" and mac["esc"] == "Esc" and mac["space"] == "Space"


def test_other_platforms_spell_the_modifiers(result):
    win = result["win"]
    assert win["mod+s"] == "Ctrl+S"
    assert win["mod+shift+z"] == "Ctrl+Shift+Z"
    assert win["mod+enter"] == "Ctrl+Enter"
    assert win["mod+alt+shift+k"] == "Ctrl+Alt+Shift+K"
    assert win["delete"] == "Delete" and win["esc"] == "Esc" and win["space"] == "Space"
    assert result["lin"] == ["Ctrl+S", "Ctrl+Shift+Z"]


def test_only_apple_platforms_count_as_mac(result):
    assert result["platforms"] == [True, True, True, False, False, False, False, False]


def test_empty_and_unknown_combos_never_render_as_a_blank_hint(result):
    assert result["empty"] == ["", "", ""]
    assert result["unknown"] == ["Ctrl+F5", "Tab", "⌘Tab"]


def test_the_tooltip_helper_puts_the_label_in_parentheses(result):
    assert result["tooltip"] == ["Undo (Ctrl+Z)", "Undo (⌘Z)", "Close"]


def test_without_a_browser_the_label_falls_back_to_the_pc_spelling(result):
    assert result["noNavigator"] == ["", "Ctrl+S"]


def test_the_platform_is_read_from_the_most_specific_browser_field(result):
    assert result["fromPlatform"] == "MacIntel"
    assert result["fromUserAgentData"] == ["macOS", "⌘S"]       # 윈도우 platform 문자열보다 userAgentData 가 앞선다
    assert result["fromUserAgent"] == "⌘S"                      # platform 이 비면 userAgent 문자열로 읽는다


def test_composing_keys_belong_to_the_ime(result):
    """글자를 조합하는 중의 키는 IME 의 것이다 - Enter 로 보내지 않고 목록의 화살표 · Tab · Esc 도 가로채지 않는다(옛 lib/chatComposer.js 의 시험을 옮겼다, D654)."""
    assert result["composing"] == [True, True, True, True, False, False, False]
