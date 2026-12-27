"""웹 칸 엔진의 주소 판정(D554) — 데스크톱 셸의 `policy.js` 와 같은 표인가, 그리고 화면이 보낸 입력의 검사.

판정 표가 두 언어에 있으니 같은 주소를 양쪽에 넣어 답을 대조한다. node 가 없는 기계에서는 대조만 건너뛰고 Python 쪽의 닻(아래 표의 기대값)은 그대로 돈다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from backend.web_engine import policy, stream
from _paths import REPO_ROOT

APP = 5173
TOP = [
    ("https://example.com/", "allow"),
    ("http://example.com:8080/x?y=1#z", "allow"),
    ("http://localhost:3000/", "allow"),
    ("http://127.0.0.1:5173/", "app"),
    ("http://localhost:5173/anything", "app"),
    ("https://localhost:5173/", "app"),
    ("http://[::1]:5173/", "app"),
    ("http://127.9.8.7:5173/", "app"),
    ("http://0.0.0.0:5173/", "app"),
    ("http://sub.localhost:5173/", "app"),
    ("http://example.com:5173/", "allow"),
    ("file:///c:/secret.txt", "scheme"),
    ("chrome://settings", "scheme"),
    ("javascript:alert(1)", "scheme"),
    ("data:text/html,hi", "scheme"),
    ("about:blank", "scheme"),
    ("view-source:https://example.com/", "scheme"),
    ("mailto:a@example.com", "external"),
    ("slack://open", "external"),
]
SUB = [
    ("https://example.com/", "allow"),
    ("http://localhost:5173/", "app"),
    ("about:blank", "allow"),
    ("about:srcdoc", "allow"),
    ("data:text/html,hi", "allow"),
    ("blob:https://example.com/1", "allow"),
    ("file:///c:/x", "scheme"),
    ("chrome://settings", "scheme"),
    ("mailto:a@example.com", "external"),
]


@pytest.mark.parametrize("url,expected", TOP)
def test_a_top_level_address_is_judged(url, expected):
    assert policy.top_level_verdict(url, {APP}) == expected


@pytest.mark.parametrize("url,expected", SUB)
def test_a_subframe_address_is_judged(url, expected):
    assert policy.subframe_verdict(url, {APP}) == expected


def test_the_shell_policy_gives_the_same_answers():
    """같은 표를 `desktop/src/browser/policy.js` 에 그대로 넣는다 — 한쪽만 고치면 여기서 갈린다."""
    if shutil.which("node") is None:
        if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS"):
            pytest.fail("node is required here")
        pytest.skip("node is not installed")
    script = """
const policy = require(process.argv[1]);
const rows = JSON.parse(process.argv[2]);
const appOrigin = 'http://127.0.0.1:5173';
console.log(JSON.stringify({
  top: rows.top.map((url) => policy.topLevelVerdict(url, { appOrigin })),
  sub: rows.sub.map((url) => policy.subframeVerdict(url, { appOrigin })),
}));
"""
    rows = {"top": [row[0] for row in TOP], "sub": [row[0] for row in SUB]}
    done = subprocess.run(["node", "-e", script, str(REPO_ROOT / "desktop" / "src" / "browser" / "policy.js"), json.dumps(rows)],
                          capture_output=True, text=True, timeout=30, check=True)
    answers = json.loads(done.stdout)
    assert answers["top"] == [row[1] for row in TOP]
    assert answers["sub"] == [row[1] for row in SUB]


@pytest.mark.parametrize("url", ["", None, 3, "example.com", "ftp://example.com/", "https://", "https://a:b@example.com/", "https://x" + "y" * 3000])
def test_only_a_full_web_address_is_taken_as_typed(url):
    assert policy.typed_url(url) is None


def test_an_allowed_origin_is_the_app_on_any_name():
    origins = {policy.origin_key("https://my-pc.tailnet.ts.net"), policy.origin_key("http://office-pc:5173")}
    assert policy.top_level_verdict("https://my-pc.tailnet.ts.net/chat", {APP}, origins) == "app"
    assert policy.top_level_verdict("https://MY-PC.tailnet.ts.net:443/", {APP}, origins) == "app"
    assert policy.subframe_verdict("http://office-pc:5173/", {APP}, origins) == "app"
    assert policy.top_level_verdict("http://my-pc.tailnet.ts.net/", {APP}, origins) == "allow"
    assert policy.top_level_verdict("https://other.example/", {APP}, origins) == "allow"


def test_a_full_web_address_is_kept_as_it_is():
    assert policy.typed_url("https://example.com/a?b=c#d") == "https://example.com/a?b=c#d"


# ── 화면이 보낸 입력 ─────────────────────────────────────────────────────────

def test_a_click_passes_with_only_the_fields_the_table_knows():
    method, params = stream.input_command({"kind": "mouse", "type": "mousePressed", "x": 10.5, "y": 20, "button": "left", "buttons": 1,
                                           "clickCount": 1, "modifiers": 2, "url": "ignored"})
    assert method == "Input.dispatchMouseEvent"
    assert params == {"type": "mousePressed", "x": 10.5, "y": 20.0, "button": "left", "buttons": 1, "clickCount": 1, "modifiers": 2}


@pytest.mark.parametrize("event", [
    None, "x", {}, {"kind": "eval"}, {"kind": "mouse", "type": "bad", "x": 1, "y": 1}, {"kind": "mouse", "type": "mouseMoved", "x": "1", "y": 1},
    {"kind": "mouse", "type": "mouseMoved", "x": float("nan"), "y": 1}, {"kind": "key", "type": "char", "key": "a"}, {"kind": "text", "text": ""},
    {"kind": "text", "text": 3},
])
def test_an_input_outside_the_table_is_dropped(event):
    assert stream.input_command(event) is None


def test_a_paste_is_capped_and_a_key_keeps_its_text_only_on_key_down():
    assert len(stream.input_command({"kind": "text", "text": "x" * 99_999})[1]["text"]) == stream.MAX_TEXT
    down = stream.input_command({"kind": "key", "type": "keyDown", "key": "a", "code": "KeyA", "windowsVirtualKeyCode": 65, "text": "a"})[1]
    assert down["text"] == "a" and down["unmodifiedText"] == "a"
    up = stream.input_command({"kind": "key", "type": "keyUp", "key": "a", "code": "KeyA", "windowsVirtualKeyCode": 65, "text": "a"})[1]
    assert "text" not in up


def test_views_keep_only_known_shapes_and_drop_the_position():
    rows = stream.view_rows([{"id": "bt_1", "x": 5, "y": 6, "width": 800.4, "height": 600, "scale": 2}, {"id": "bt_2", "width": 0, "height": 10},
                             {"width": 10, "height": 10}, "junk"])
    assert rows == {"bt_1": (800, 600, 2.0)}


PAGE_INPUT = r"""
import assert from 'node:assert/strict'
import { pathToFileURL } from 'node:url'
const m = await import(pathToFileURL(process.argv[1]))
const key = (over) => ({ key: 'a', code: 'KeyA', keyCode: 65, location: 0, repeat: false, ...over })

assert.equal(m.modifiersOf({ altKey: true, shiftKey: true }), 9)
assert.equal(m.modifiersOf({ ctrlKey: true, metaKey: true }), 6)
assert.deepEqual([0, 1, 2, 3, 4, -1].map(m.mouseButton), ['left', 'middle', 'right', 'back', 'forward', 'none'])

const down = m.keyEvent(key(), 'down')
assert.equal(down.type, 'keyDown')
assert.equal(down.text, 'a')
assert.equal(down.windowsVirtualKeyCode, 65)
assert.equal(m.keyEvent(key({ key: 'Enter', code: 'Enter', keyCode: 13 }), 'down').text, '\r')
assert.equal(m.keyEvent(key({ ctrlKey: true }), 'down').type, 'rawKeyDown')
assert.equal(m.keyEvent(key({ ctrlKey: true }), 'down').text, undefined)
assert.equal(m.keyEvent(key({ key: 'ArrowLeft', code: 'ArrowLeft', keyCode: 37 }), 'down').type, 'rawKeyDown')
const up = m.keyEvent(key(), 'up')
assert.equal(up.type, 'keyUp')
assert.equal(up.text, undefined)

const rect = { left: 100, top: 50, width: 400, height: 300 }
assert.deepEqual(m.pagePoint({ clientX: 300, clientY: 200 }, rect, { w: 800, h: 600 }), { x: 400, y: 300 })
assert.deepEqual(m.pagePoint({ clientX: 300, clientY: 200 }, rect, null), { x: 200, y: 150 })

assert.equal(m.appKeyAction(key({ key: 'l', ctrlKey: true })), 'focus-address')
assert.equal(m.appKeyAction(key({ key: 'L', metaKey: true })), 'focus-address')
assert.equal(m.appKeyAction(key({ key: 'l', ctrlKey: true, shiftKey: true })), null)
assert.equal(m.appKeyAction(key({ key: 'r', ctrlKey: true })), 'reload')
assert.equal(m.appKeyAction(key({ key: 'F5' })), 'reload')
assert.equal(m.appKeyAction(key({ key: 'ArrowLeft', altKey: true })), 'back')
assert.equal(m.appKeyAction(key({ key: 'ArrowRight', altKey: true })), 'forward')
assert.equal(m.appKeyAction(key({ key: 'ArrowLeft' })), null)
assert.equal(m.appKeyAction(key({ key: 'l' })), null)

const first = m.nextClick(null, { x: 10, y: 10 }, 0, 1000)
const second = m.nextClick(first, { x: 12, y: 9 }, 0, 1200)
const third = m.nextClick(second, { x: 12, y: 9 }, 0, 1400)
assert.deepEqual([first.count, second.count, third.count], [1, 2, 3])
assert.equal(m.nextClick(third, { x: 12, y: 9 }, 0, 1500).count, 3)
assert.equal(m.nextClick(first, { x: 10, y: 10 }, 0, 2000).count, 1)
assert.equal(m.nextClick(first, { x: 30, y: 10 }, 0, 1100).count, 1)
assert.equal(m.nextClick(first, { x: 10, y: 10 }, 2, 1100).count, 1)

assert.equal(m.clipboardKey(key({ key: 'v', ctrlKey: true })), 'v')
assert.equal(m.clipboardKey(key({ key: 'C', metaKey: true })), 'c')
assert.equal(m.clipboardKey(key({ key: 'x', ctrlKey: true })), 'x')
assert.equal(m.clipboardKey(key({ key: 'v', ctrlKey: true, altKey: true })), null)
assert.equal(m.clipboardKey(key({ key: 'a', ctrlKey: true })), null)
assert.equal(m.clipboardKey(key({ key: 'v' })), null)
"""


def test_page_input_is_built_the_way_the_engine_reads_it():
    if shutil.which("node") is None:
        if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS"):
            pytest.fail("node is required here")
        pytest.skip("node is not installed")
    done = subprocess.run(["node", "--input-type=module", "-e", PAGE_INPUT, str(REPO_ROOT / "frontend" / "src" / "features" / "browser" / "pageInput.js")],
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
