"""Chat 의 pane 배치(이진 분할 트리)와 드롭 구역 판정을 실제 JS 모듈로 잰다.

`paneLayout.js` · `dropZones.js` 는 React · DOM 이 없는 순수 모듈이라 node 로 바로 부른다. 연산이 돌려준 배치는 매번 불변식
(Nabla 하나 · 제 pane 의 유일한 칸(D660) · 빈 pane 없음 · 웹 칸 한 번 · ratio 범위 · pane 6 이하 · focused 실재)을 재고 통째로 얼려서 다음
연산에 넘긴다 — 입력을 고치는 연산이 있으면 TypeError 로 드러난다. 배치는 한 줄 표기로 비교한다:
`R0.5([*N] @[a *b])` = row 분할 0.5, 왼쪽 pane [Nabla(active)], 오른쪽 pane [a, b(active)] 이고 오른쪽이 focused.
node 가 없으면 skip, `NABLA_REQUIRE_FRONTEND_TOOLS` 가 있으면 실패다(CI 의 프런트 단계).
"""
import json
import os
import re
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

BROWSER = REPO_ROOT / "frontend/src/features/browser"
MODEL = BROWSER / "paneLayout.js"
ZONES = BROWSER / "dropZones.js"

PRELUDE = r"""
import assert from 'node:assert/strict'
import { pathToFileURL } from 'node:url'
const m = await import(pathToFileURL(process.argv[1]))
const z = await import(pathToFileURL(process.argv[2]))

// 손으로 짠 배치의 id(p_...0001)와 겹치지 않게 높은 데서 센다
let counter = 0x1000
const mint = (prefix) => `${prefix}_${(++counter).toString(16).padStart(12, '0')}`
const O = { mint }
const hex = (n, width) => n.toString(16).padStart(width, '0')
const T = (n) => `bt_${hex(n, 16)}`
const [a, b, c, d, e, f, g, h] = [1, 2, 3, 4, 5, 6, 7, 8].map(T)
const NAME = new Map([['nabla', 'N'], [a, 'a'], [b, 'b'], [c, 'c'], [d, 'd'], [e, 'e'], [f, 'f'], [g, 'g'], [h, 'h']])
const nm = (id) => NAME.get(id) ?? id
const pn = (n) => `p_${hex(n, 12)}`
const sn = (n) => `s_${hex(n, 12)}`

// 배치를 한 줄로: R/C = row/column 분할과 ratio, [ ] = pane, * = active 칸, @ = focused pane
function show(node, focused) {
  if (node.kind === 'pane') {
    const tabs = node.tabs.map((t) => (t === node.active ? '*' : '') + nm(t)).join(' ')
    return `${node.id === focused ? '@' : ''}[${tabs}]`
  }
  return `${node.dir === 'row' ? 'R' : 'C'}${node.ratio}(${show(node.first, focused)} ${show(node.second, focused)})`
}
const sh = (layout) => show(layout.root, layout.focused)

function walk(node, visit) {
  visit(node)
  if (node.kind === 'split') { walk(node.first, visit); walk(node.second, visit) }
}
function deepFreeze(value) {
  if (value && typeof value === 'object' && !Object.isFrozen(value)) {
    Object.freeze(value)
    for (const inner of Object.values(value)) deepFreeze(inner)
  }
  return value
}
// 불변식 전부 + 허용된 키만 있는지
function check(layout) {
  assert.deepEqual(Object.keys(layout).sort(), ['focused', 'root'])
  const ids = new Set(), tabs = new Set()
  let nabla = 0, count = 0
  walk(layout.root, (node) => {
    assert.ok(!ids.has(node.id), `node id twice: ${node.id}`)
    ids.add(node.id)
    if (node.kind === 'pane') {
      count += 1
      assert.deepEqual(Object.keys(node).sort(), ['active', 'id', 'kind', 'tabs'])
      assert.match(node.id, m.PANE_ID)
      assert.ok(Array.isArray(node.tabs) && node.tabs.length >= 1, 'empty pane')
      assert.ok(node.tabs.includes(node.active), 'active is not one of the tabs')
      node.tabs.forEach((tab) => {
        assert.ok(!tabs.has(tab), `tab twice: ${tab}`)
        tabs.add(tab)
        if (tab === 'nabla') { nabla += 1; assert.equal(node.tabs.length, 1, `nabla shares its pane: ${node.tabs.map(nm).join(' ')}`) }
        else assert.ok(m.WEB_TAB_ID.test(tab) || m.APP_TAB_ID.test(tab), `not a web or app tab id: ${tab}`)
      })
    } else {
      assert.equal(node.kind, 'split')
      assert.deepEqual(Object.keys(node).sort(), ['dir', 'first', 'id', 'kind', 'ratio', 'second'])
      assert.match(node.id, m.SPLIT_ID)
      assert.ok(node.dir === 'row' || node.dir === 'column', node.dir)
      assert.ok(node.ratio >= m.MIN_RATIO && node.ratio <= m.MAX_RATIO, `ratio ${node.ratio}`)
    }
  })
  assert.equal(nabla, 1, 'nabla count')
  assert.ok(count >= 1 && count <= m.MAX_PANES, `pane count ${count}`)
  assert.ok(m.panes(layout).some((pane) => pane.id === layout.focused), 'focused pane does not exist')
  return layout
}
const ok = (layout) => deepFreeze(check(layout))

const P = (n, tabs, active = tabs[0]) => ({ kind: 'pane', id: pn(n), tabs, active })
const S = (n, dir, ratio, first, second) => ({ kind: 'split', id: sn(n), dir, ratio, first, second })
const LAY = (root, focusedPane) => ok({ root, focused: pn(focusedPane) })
const pid = (layout, tab) => m.paneOf(layout, tab).id
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("Node is required for browser pane layout tests")
    return node


def _run(body: str) -> None:
    source = PRELUDE + body + "\nconsole.log(JSON.stringify({ ok: true }))\n"
    result = subprocess.run([_node(), "--input-type=module", "-e", source, str(MODEL), str(ZONES)],
                            capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"ok": True}


def test_constants_ids_and_the_initial_layout():
    """상수 · id 모양 · mintId · initialLayout(mint 주입)."""
    _run(r"""
assert.equal(m.NABLA, 'nabla')
assert.deepEqual([m.MAX_PANES, m.MIN_RATIO, m.MAX_RATIO, m.MIN_PANE_WIDTH, m.MIN_PANE_HEIGHT, m.DIVIDER], [6, 0.1, 0.9, 240, 160, 6])
assert.ok(m.PANE_ID.test('p_0123456789ab') && m.SPLIT_ID.test('s_0123456789ab') && m.WEB_TAB_ID.test('bt_0123456789abcdef'))
for (const bad of ['p_0123456789AB', 'p_0123456789a', 'p_0123456789abc', 's_0123456789ab', ' p_0123456789ab', 'p_0123456789ab\n', 'nabla']) {
  assert.ok(!m.PANE_ID.test(bad), bad)
}
for (const bad of ['s_0123456789AB', 's_0123456789a', 'p_0123456789ab', 's_0123456789ab ']) assert.ok(!m.SPLIT_ID.test(bad), bad)
for (const bad of ['bt_0123456789abcde', 'bt_0123456789abcdeF', 'bt_0123456789abcdef0', 'nabla', 'bt_0123456789abcdeg']) {
  assert.ok(!m.WEB_TAB_ID.test(bad), bad)
}

const seen = new Set()
for (let i = 0; i < 300; i += 1) {
  const p = m.mintId('p'), s = m.mintId('s')
  assert.match(p, m.PANE_ID)
  assert.match(s, m.SPLIT_ID)
  seen.add(p)
  seen.add(s)
}
assert.equal(seen.size, 600)

const calls = []
const l = ok(m.initialLayout({ mint: (prefix) => { calls.push(prefix); return mint(prefix) } }))
assert.deepEqual(calls, ['p'])
assert.equal(l.root.kind, 'pane')
assert.deepEqual(l.root.tabs, ['nabla'])
assert.equal(l.root.active, 'nabla')
assert.equal(l.focused, l.root.id)
assert.equal(sh(l), '@[*N]')
const d1 = ok(m.initialLayout()), d2 = ok(m.initialLayout({ mint: 'not a function' }))
assert.match(d1.root.id, m.PANE_ID)
assert.match(d2.root.id, m.PANE_ID)
assert.notEqual(d1.root.id, d2.root.id)
""")


def test_reading_the_tree():
    """panes · findPane · paneOf · nablaPane · activeWebTabs · rightOfNabla — DOM 순서와 경계."""
    _run(r"""
const L = LAY(S(1, 'row', 0.5, P(1, ['nabla']),
  S(2, 'column', 0.4, P(2, [a, b, c], c), S(3, 'row', 0.5, P(3, [d]), P(4, [e, f], e)))), 3)
assert.deepEqual(m.panes(L).map((p) => p.id), [pn(1), pn(2), pn(3), pn(4)])
assert.equal(m.panes(L)[1], L.root.second.first)
assert.notEqual(m.panes(L), m.panes(L))
assert.equal(m.findPane(L, pn(3)), L.root.second.second.first)
for (const bad of ['p_ffffffffffff', undefined, null, sn(2)]) assert.equal(m.findPane(L, bad), null, String(bad))
assert.equal(m.paneOf(L, e).id, pn(4))
assert.equal(m.paneOf(L, 'nabla').id, pn(1))
assert.equal(m.paneOf(L, h), null)
assert.equal(m.paneOf(L, undefined), null)
assert.equal(m.nablaPane(L).id, pn(1))
assert.deepEqual(m.activeWebTabs(L), [{ paneId: pn(2), tabId: c }, { paneId: pn(3), tabId: d }, { paneId: pn(4), tabId: e }])
assert.deepEqual(m.activeWebTabs(ok(m.initialLayout(O))), [])
assert.deepEqual(m.panes(null), [])
assert.deepEqual(m.panes({}), [])

// Nabla 의 오른쪽: Nabla 가 first 쪽에 든 가장 가까운 row 분할의 second 첫 잎
assert.equal(m.rightOfNabla(L), pn(2))
assert.equal(m.rightOfNabla(LAY(P(1, ['nabla']), 1)), null)
assert.equal(m.rightOfNabla(LAY(S(1, 'row', 0.5, P(2, [b]), P(1, ['nabla'])), 1)), null)
assert.equal(m.rightOfNabla(LAY(S(1, 'column', 0.5, P(1, ['nabla']), P(2, [b])), 1)), null)
assert.equal(m.rightOfNabla(LAY(S(1, 'row', 0.5, S(2, 'column', 0.5, P(1, ['nabla']), P(3, [c])), P(2, [b])), 1)), pn(2))
assert.equal(m.rightOfNabla(LAY(S(1, 'row', 0.5, P(4, [d]), S(2, 'row', 0.5, P(1, ['nabla']), P(2, [b]))), 1)), pn(2))
assert.equal(m.rightOfNabla(LAY(S(1, 'row', 0.5, P(4, [d]), S(2, 'column', 0.5, P(1, ['nabla']), P(2, [b]))), 1)), null)
assert.equal(m.rightOfNabla(LAY(S(1, 'row', 0.5, P(1, ['nabla']),
  S(2, 'column', 0.5, S(3, 'row', 0.5, P(2, [b]), P(3, [c])), P(4, [d]))), 1)), pn(2))
""")


def test_new_browser_tab_flow():
    """New browser tab: Nabla pane 에서(⌘K - D660) 첫 분할(Nabla | 새 pane, 0.5), 두 번째는 같은 오른쪽 pane, 웹 pane 의 '+' 는 그 pane."""
    _run(r"""
let l = ok(m.initialLayout(O))
const nid = l.root.id
l = ok(m.openBrowserTab(l, nid, a, O))
assert.equal(sh(l), 'R0.5([*N] @[*a])')
assert.equal(l.root.dir, 'row')
assert.equal(l.root.first.id, nid)
const rid = pid(l, a)
assert.equal(m.rightOfNabla(l), rid)

// 두 번째 +: Nabla pane 에서 눌러도 이미 있는 오른쪽 pane 에 붙고, 새 칸이 active, 그 pane 이 focused
l = ok(m.activate(l, 'nabla'))
assert.equal(sh(l), 'R0.5(@[*N] [*a])')
l = ok(m.openBrowserTab(l, nid, b, O))
assert.equal(sh(l), 'R0.5([*N] @[a *b])')
assert.equal(pid(l, b), rid)

// 웹 pane 에서 누르면 그 pane 맨 뒤
l = ok(m.openBrowserTab(l, rid, c, O))
assert.equal(sh(l), 'R0.5([*N] @[a b *c])')

// 오른쪽 영역이 둘로 갈린 뒤 Nabla 의 +는 Nabla 에 가장 가까운(first 쪽) pane 으로 간다
l = ok(m.splitWithTab(l, rid, c, 'bottom', O))
assert.equal(sh(l), 'R0.5([*N] C0.5([a *b] @[*c]))')
l = ok(m.openBrowserTab(l, nid, d, O))
assert.equal(sh(l), 'R0.5([*N] C0.5(@[a b *d] [*c]))')
l = ok(m.openBrowserTab(l, pid(l, c), e, O))
assert.equal(sh(l), 'R0.5([*N] C0.5([a b *d] @[c *e]))')
assert.deepEqual(m.activeWebTabs(l), [{ paneId: pid(l, d), tabId: d }, { paneId: pid(l, e), tabId: e }])

// 출발 pane 이 없으면 Nabla pane 에서 누른 것과 같다
const one = ok(m.initialLayout(O))
assert.equal(sh(ok(m.openBrowserTab(one, 'p_ffffffffffff', a, O))), 'R0.5([*N] @[*a])')
const two = ok(m.openBrowserTab(one, one.root.id, a, O))
assert.equal(sh(ok(m.openBrowserTab(two, 'p_ffffffffffff', b, O))), 'R0.5([*N] @[a *b])')
assert.equal(sh(ok(m.openBrowserTab(two, undefined, b, O))), 'R0.5([*N] @[a *b])')

// 이미 그 pane 에 있는 칸은 자리를 바꾸지 않고 활성화만
const three = ok(m.openBrowserTab(two, pid(two, a), b, O))
assert.equal(sh(ok(m.openBrowserTab(three, pid(three, a), a, O))), 'R0.5([*N] @[*a b])')
for (const bad of ['', null, undefined, 5, 'nabla']) assert.equal(m.openBrowserTab(two, nid, bad, O), two, String(bad))
""")


def test_split_with_tab_sides_folds_and_no_ops():
    """네 방향(dir 과 first/second), 접히는 pane, 자기 pane 의 유일한 칸 · 나쁜 입력은 그대로, 노드 id 뽑기."""
    _run(r"""
const base = LAY(S(1, 'row', 0.5, P(1, ['nabla']), P(2, [a, b], b)), 2)
assert.equal(sh(base), 'R0.5([*N] @[a *b])')
const want = {
  left: 'R0.5([*N] R0.5(@[*b] [*a]))', right: 'R0.5([*N] R0.5([*a] @[*b]))',
  top: 'R0.5([*N] C0.5(@[*b] [*a]))', bottom: 'R0.5([*N] C0.5([*a] @[*b]))',
}
for (const [side, text] of Object.entries(want)) {
  const next = ok(m.splitWithTab(base, pn(2), b, side, O))
  assert.equal(sh(next), text, side)
  assert.equal(next.root.first, base.root.first)
  assert.equal(m.panes(next).length, 3)
  const born = m.paneOf(next, b)
  assert.equal(next.focused, born.id)
  assert.deepEqual([born.tabs, born.active], [[b], b])
}
// 다른 pane 의 칸을 Nabla pane 옆으로 — 가장자리로 쪼개기는 Nabla pane 에도 된다(새 pane 이 생기고 Nabla 는 혼자 남는다)
assert.equal(sh(ok(m.splitWithTab(base, pn(1), b, 'left', O))), 'R0.5(R0.5(@[*b] [*N]) [*a])')
assert.equal(sh(ok(m.splitWithTab(base, pn(1), b, 'bottom', O))), 'R0.5(C0.5([*N] @[*b]) [*a])')
// 비어서 접히는 pane: 칸은 새 pane 으로 옮겨 가고 빈 pane 은 걷힌다
const stacked = LAY(S(1, 'row', 0.5, P(1, ['nabla']), S(2, 'column', 0.5, P(2, [a]), P(3, [b]))), 3)
assert.equal(sh(ok(m.splitWithTab(stacked, pn(1), b, 'bottom', O))), 'R0.5(C0.5([*N] @[*b]) [*a])')
assert.equal(sh(ok(m.splitWithTab(stacked, pn(2), b, 'left', O))), 'R0.5([*N] R0.5(@[*b] [*a]))')

// 아무 일도 하지 않는 경우는 받은 객체 그대로
const two = LAY(S(1, 'row', 0.5, P(1, ['nabla']), P(2, [a])), 2)
for (const side of ['left', 'right', 'top', 'bottom']) assert.equal(m.splitWithTab(two, pn(2), a, side, O), two, side)
assert.equal(m.splitWithTab(base, pn(2), 'nabla', 'left', O), base)
assert.equal(m.splitWithTab(base, 'p_ffffffffffff', b, 'left', O), base)
assert.equal(m.splitWithTab(base, sn(1), b, 'left', O), base)
for (const side of ['middle', 'LEFT', 'center', '', undefined, null, 5, 'constructor', '__proto__', 'toString']) {
  assert.equal(m.splitWithTab(base, pn(2), b, side, O), base, String(side))
}
for (const bad of ['', null, undefined, 5, {}]) assert.equal(m.splitWithTab(base, pn(2), bad, 'left', O), base)
assert.equal(m.splitWithTab(base, pn(2), c, 'right', O), base)       // 놓이지 않은 칸은 쪼개 내지 않는다

// 새 노드 id: pane 먼저, split 다음. 겹치는 id 는 다시 뽑고, 끝내 못 뽑으면 아무것도 하지 않는다
const log = []
const spied = ok(m.splitWithTab(base, pn(2), b, 'right', { mint: (prefix) => { log.push(prefix); return mint(prefix) } }))
assert.deepEqual(log, ['p', 's'])
assert.match(m.paneOf(spied, b).id, m.PANE_ID)
assert.match(spied.root.second.id, m.SPLIT_ID)
assert.equal(m.splitWithTab(base, pn(2), b, 'right', { mint: () => 'p_00000000dead' }), base)
const queue = [pn(1), 'p_00000000beef', 's_00000000beef']
const retried = ok(m.splitWithTab(base, pn(2), b, 'right', { mint: () => queue.shift() }))
assert.equal(m.paneOf(retried, b).id, 'p_00000000beef')
assert.equal(retried.root.second.id, 's_00000000beef')
""")


def test_the_nabla_pane_holds_only_nabla():
    """Nabla 칸은 어떤 연산으로도 움직이지 않고 제 pane 의 유일한 칸이다(D660). 그 pane 을 겨누는 더하기 · 옮기기는 끼움 자리를 버리고 Chat 옆 자리
    (Nabla 오른쪽 pane 의 맨 뒤, 없으면 오른쪽 쪼개기)로 돈다. 그 pane 은 통째로 옮길 수 있지만 다른 pane 에 합쳐지지 않는다."""
    _run(r"""
const L3 = LAY(S(1, 'row', 0.5, P(1, ['nabla']), S(2, 'column', 0.5, P(2, [a, b], b), P(3, [c]))), 3)
const nid = pn(1), rid = pn(2)
assert.equal(m.moveTab(L3, 'nabla', rid, 0), L3)
assert.equal(m.moveTab(L3, 'nabla', nid, 5), L3)
assert.equal(m.splitWithTab(L3, rid, 'nabla', 'left', O), L3)
assert.equal(m.addTab(L3, rid, 'nabla'), L3)
assert.equal(m.addTab(L3, nid, 'nabla', { index: 0 }), L3)
assert.equal(m.removeTab(L3, 'nabla'), L3)
assert.equal(m.openBrowserTab(L3, nid, 'nabla', O), L3)
assert.equal(m.openBesideNabla(L3, 'nabla', O), L3)
assert.equal(m.placeWebTab(L3, 'nabla'), L3)
assert.equal(m.placeWebTab(L3, 'nabla', { activate: true }), L3)
const rec = m.reconcile(L3, ['nabla', a, b, c])
assert.equal(rec.layout, L3)
assert.deepEqual(rec.orphans, [])

// 옮기기 · 더하기가 Nabla pane 을 겨누면 Nabla 오른쪽 pane(첫 잎 pn 2)의 맨 뒤 — 끼움 자리는 버리고, 비는 pane 은 접힌다
assert.equal(sh(ok(m.moveTab(L3, c, nid, 0, O))), 'R0.5([*N] @[a b *c])')
assert.equal(sh(ok(m.moveTab(L3, c, nid, Infinity, O))), 'R0.5([*N] @[a b *c])')
assert.equal(sh(ok(m.addTab(L3, nid, d, { index: 0 }, O))), 'R0.5([*N] C0.5(@[a b *d] [*c]))')
assert.equal(sh(ok(m.addTab(L3, nid, d, { activate: false }, O))), 'R0.5([*N] C0.5([a *b d] @[*c]))')
// 이미 Chat 옆 pane 에 있는 칸은 제자리 - 고르기만, 고르지 않으면 그대로
assert.equal(sh(ok(m.addTab(L3, nid, a, { index: 0 }, O))), 'R0.5([*N] C0.5(@[*a b] [*c]))')
assert.equal(m.addTab(ok(m.focusPane(L3, rid)), nid, a, { activate: false }, O).root, L3.root)
// 나쁜 끼움 자리는 그대로 아무것도 하지 않는다
for (const bad of [1.2, NaN, '0']) assert.equal(m.moveTab(L3, c, nid, bad, O), L3, String(bad))

// Nabla 오른쪽 pane 이 없으면 Nabla pane 을 오른쪽으로 쪼갠다 — 왼쪽에 있던 웹 pane 은 칸을 내주고 접힌다
const lone = ok(m.initialLayout(O))
assert.equal(sh(ok(m.addTab(lone, lone.root.id, a, {}, O))), 'R0.5([*N] @[*a])')
assert.equal(sh(ok(m.addTab(lone, lone.root.id, a, { activate: false }, O))), 'R0.5(@[*N] [*a])')
const leftWeb = LAY(S(1, 'row', 0.5, P(2, [a]), P(1, ['nabla'])), 2)
assert.equal(sh(ok(m.moveTab(leftWeb, a, nid, 0, O))), 'R0.5([*N] @[*a])')
// 고르지 않고 옮겨도, 초점이 있던 pane 이 접히면 그 칸을 받은 새 pane 이 초점을 잇는다
assert.equal(sh(ok(m.addTab(leftWeb, nid, a, { activate: false }, O))), 'R0.5([*N] @[*a])')
assert.equal(sh(ok(m.addTab(ok(m.focusPane(leftWeb, nid)), nid, a, { activate: false }, O))), 'R0.5(@[*N] [*a])')

// Nabla pane 은 통째로 옮길 수 있다
const moved = ok(m.movePane(L3, nid, pn(3), 'bottom', O))
assert.equal(sh(moved), 'C0.5([a *b] C0.5([*c] @[*N]))')
assert.deepEqual(m.nablaPane(moved).tabs, ['nabla'])
// 하지만 다른 pane 에 합쳐지지 않는다(웹 칸과 한 pane 에 서게 된다)
assert.equal(m.mergePane(L3, nid, rid), L3)
assert.equal(m.mergePane(L3, nid, pn(3)), L3)
""")


def test_activate_add_and_move_tabs():
    """activate · focusPane · addTab(index · activate) · moveTab(끼움 자리) 의 자리와 활성 규칙."""
    _run(r"""
const L = LAY(S(1, 'row', 0.5, P(1, ['nabla']), P(2, [a, b, c], a)), 1)
assert.equal(sh(L), 'R0.5(@[*N] [*a b c])')

// activate: 그 칸의 pane 의 active 와 focused
assert.equal(sh(ok(m.activate(L, c))), 'R0.5([*N] @[a b *c])')
assert.equal(m.activate(L, 'nabla'), L)
assert.equal(m.activate(L, h), L)
const act = ok(m.activate(L, a))
assert.equal(sh(act), 'R0.5([*N] @[*a b c])')
assert.equal(act.root, L.root)
const foc = ok(m.focusPane(L, pn(2)))
assert.equal(sh(foc), 'R0.5([*N] @[*a b c])')
assert.equal(foc.root, L.root)
for (const same of [pn(1), 'p_ffffffffffff', sn(1), undefined]) assert.equal(m.focusPane(L, same), L, String(same))

// addTab: 새 칸은 끼워 넣는다(index 는 [0..길이]로 맞춘다. Nabla pane 을 겨누면 끼움 자리를 버리고 Chat 옆 자리 - D660)
assert.equal(sh(ok(m.addTab(L, pn(2), d))), 'R0.5([*N] @[a b c *d])')
assert.equal(sh(ok(m.addTab(L, pn(2), d, { index: 1 }))), 'R0.5([*N] @[a *d b c])')
assert.equal(sh(ok(m.addTab(L, pn(2), d, { index: 99 }))), 'R0.5([*N] @[a b c *d])')
assert.equal(sh(ok(m.addTab(L, pn(2), d, { index: -5 }))), 'R0.5([*N] @[*d a b c])')
assert.equal(sh(ok(m.addTab(L, pn(2), d, { index: Infinity }))), 'R0.5([*N] @[a b c *d])')
assert.equal(sh(ok(m.addTab(L, pn(2), d, { index: -Infinity }))), 'R0.5([*N] @[*d a b c])')
assert.equal(sh(ok(m.addTab(L, pn(2), d, { index: null }))), 'R0.5([*N] @[a b c *d])')
assert.equal(sh(ok(m.addTab(L, pn(2), d, undefined))), 'R0.5([*N] @[a b c *d])')
assert.equal(sh(ok(m.addTab(L, pn(1), d, { index: 0 }, O))), 'R0.5([*N] @[a b c *d])')
assert.equal(sh(ok(m.addTab(L, pn(2), d, { activate: false }))), 'R0.5(@[*N] [*a b c d])')
// 다른 pane 에 이미 있으면 옮긴다. 비는 pane 은 걷힌다. Nabla pane 을 겨눈 칸이 이미 Chat 옆 pane 에 있으면 제자리다
assert.equal(sh(ok(m.addTab(L, pn(1), b, {}, O))), 'R0.5([*N] @[a *b c])')
const stack = LAY(S(1, 'row', 0.5, P(1, ['nabla']), S(2, 'column', 0.5, P(2, [a]), P(3, [b]))), 3)
assert.equal(sh(ok(m.addTab(stack, pn(2), b))), 'R0.5([*N] @[a *b])')
// activate:false 로 옮기면 초점 · active 는 그대로. 다만 초점이 있던 pane 이 비어 걷히면 형제로 넘어간다
assert.equal(m.addTab(L, pn(1), b, { activate: false }, O), L)
assert.equal(sh(ok(m.addTab(stack, pn(2), b, { activate: false }))), 'R0.5([*N] @[*a b])')
assert.equal(sh(ok(m.addTab(ok(m.focusPane(stack, pn(1))), pn(2), b, { activate: false }))), 'R0.5(@[*N] [*a b])')
// 같은 pane: index 가 없으면 제자리(활성만), 있으면 재정렬
assert.equal(sh(ok(m.addTab(L, pn(2), c))), 'R0.5([*N] @[a b *c])')
assert.equal(m.addTab(L, pn(2), a, { activate: false }), L)
assert.equal(m.addTab(L, pn(2), c, { activate: false }), L)
assert.equal(sh(ok(m.addTab(L, pn(2), c, { index: 0 }))), 'R0.5([*N] @[*c a b])')
assert.equal(sh(ok(m.addTab(L, pn(2), a, { index: 3 }))), 'R0.5([*N] @[b c *a])')
// 나쁜 입력은 아무것도 하지 않는다
assert.equal(m.addTab(L, 'p_ffffffffffff', d), L)
assert.equal(m.addTab(L, sn(1), d), L)
for (const bad of [1.2, NaN, 'x', {}, true]) assert.equal(m.addTab(L, pn(2), d, { index: bad }), L, String(bad))
for (const bad of ['', null, undefined, 5]) assert.equal(m.addTab(L, pn(2), bad), L, String(bad))

// moveTab: index 는 옮기기 전 목록의 끼움 자리(0..길이). 같은 pane 안에서는 빠지는 만큼 한 칸 당겨진다
const L4 = LAY(S(1, 'row', 0.5, P(1, ['nabla']), P(2, [a, b, c, d], a)), 1)
assert.equal(sh(ok(m.moveTab(L4, a, pn(2), 3))), 'R0.5([*N] @[b c *a d])')
assert.equal(sh(ok(m.moveTab(L4, a, pn(2), 4))), 'R0.5([*N] @[b c d *a])')
assert.equal(sh(ok(m.moveTab(L4, d, pn(2), 0))), 'R0.5([*N] @[*d a b c])')
assert.equal(sh(ok(m.moveTab(L4, d, pn(2), 1))), 'R0.5([*N] @[a *d b c])')
assert.equal(sh(ok(m.moveTab(L4, d, pn(2), 99))), 'R0.5([*N] @[a b c *d])')
assert.equal(sh(ok(m.moveTab(L4, d, pn(2), -99))), 'R0.5([*N] @[*d a b c])')
assert.equal(sh(ok(m.moveTab(L4, b, pn(2), 1))), 'R0.5([*N] @[a *b c d])')
assert.equal(sh(ok(m.moveTab(L4, b, pn(2), 2))), 'R0.5([*N] @[a *b c d])')
const L4b = ok(m.activate(L4, b))
assert.equal(m.moveTab(L4b, b, pn(2), 1), L4b)
assert.equal(m.moveTab(L4b, b, pn(2), 2), L4b)
assert.equal(m.moveTab(L4b, b, pn(2)), L4b)
assert.equal(sh(ok(m.moveTab(L4b, b, pn(2), 3))), 'R0.5([*N] @[a c *b d])')
assert.equal(sh(ok(m.moveTab(L4b, b, pn(2), 0))), 'R0.5([*N] @[*b a c d])')
assert.equal(sh(ok(m.moveTab(L4, b, pn(2)))), 'R0.5([*N] @[a *b c d])')

// 다른 pane 으로: 끼움 자리 그대로, 목적 pane 이 active · focused, 비는 pane 은 걷힌다
const L5 = LAY(S(1, 'row', 0.5, P(1, ['nabla']), S(2, 'column', 0.5, P(2, [a, b], a), P(3, [c, d], c))), 1)
assert.equal(sh(L5), 'R0.5(@[*N] C0.5([*a b] [*c d]))')
assert.equal(sh(ok(m.moveTab(L5, c, pn(2), 1))), 'R0.5([*N] C0.5(@[a *c b] [*d]))')
assert.equal(sh(ok(m.moveTab(L5, c, pn(2), 2))), 'R0.5([*N] C0.5(@[a b *c] [*d]))')
assert.equal(sh(ok(m.moveTab(L5, c, pn(2)))), 'R0.5([*N] C0.5(@[a b *c] [*d]))')
// Nabla pane 으로 옮기면 Nabla 오른쪽 pane(위쪽 웹 pane)의 맨 뒤 — 끼움 자리 1 은 버린다
assert.equal(sh(ok(m.moveTab(L5, c, pn(1), 1, O))), 'R0.5([*N] C0.5(@[a b *c] [*d]))')
const step1 = ok(m.moveTab(L5, c, pn(2), 0))
const step2 = ok(m.moveTab(step1, d, pn(2), 0))
assert.equal(sh(step1), 'R0.5([*N] C0.5(@[*c a b] [*d]))')
assert.equal(sh(step2), 'R0.5([*N] @[*d c a b])')
// 놓이지 않은 칸 · 없는 pane · 나쁜 끼움 자리는 아무것도 하지 않는다
assert.equal(m.moveTab(L5, h, pn(2), 0), L5)
assert.equal(m.moveTab(L5, c, 'p_ffffffffffff', 0), L5)
assert.equal(m.moveTab(L5, c, sn(1), 0), L5)
for (const bad of [1.2, NaN, '1', true, {}]) assert.equal(m.moveTab(L5, c, pn(2), bad), L5, String(bad))
""")


def test_remove_tab_picks_neighbours_and_collapses():
    """닫은 칸이 active 였으면 오른쪽 이웃, 없으면 왼쪽. 마지막 칸이면 pane 이 걷히고 초점은 형제 하위 트리로."""
    _run(r"""
const R = (active) => LAY(S(1, 'row', 0.5, P(1, ['nabla']), P(2, [a, b, c], active)), 2)
const Ra = R(a), Rb = R(b), Rc = R(c)
assert.equal(sh(ok(m.removeTab(Rb, b))), 'R0.5([*N] @[a *c])')
assert.equal(sh(ok(m.removeTab(Rc, c))), 'R0.5([*N] @[a *b])')
assert.equal(sh(ok(m.removeTab(Ra, a))), 'R0.5([*N] @[*b c])')
assert.equal(sh(ok(m.removeTab(Ra, b))), 'R0.5([*N] @[*a c])')
assert.equal(sh(ok(m.removeTab(Ra, c))), 'R0.5([*N] @[*a b])')
assert.equal(m.removeTab(Ra, h), Ra)
assert.equal(m.removeTab(Ra, 'nabla'), Ra)
assert.equal(m.removeTab(Ra, undefined), Ra)

// 마지막 칸: pane 이 걷히고 형제가 부모 자리를 차지한다(다른 분할의 ratio 는 그대로)
const col = LAY(S(1, 'row', 0.3, P(1, ['nabla']), S(2, 'column', 0.7, P(2, [a]), P(3, [b]))), 3)
const afterB = ok(m.removeTab(col, b))
assert.equal(sh(afterB), 'R0.3([*N] @[*a])')
assert.equal(afterB.root.first, col.root.first)
assert.equal(afterB.root.second, col.root.second.first)
assert.equal(sh(ok(m.removeTab(LAY(S(1, 'row', 0.5, P(1, ['nabla']), P(2, [a])), 2), a))), '@[*N]')

// focused 가 걷히면 형제 하위 트리의 첫 pane. 걷히지 않은 pane 이 focused 면 그대로
const deep = (focus) => LAY(S(1, 'row', 0.5, P(1, ['nabla']),
  S(2, 'column', 0.5, S(3, 'row', 0.5, P(2, [a]), P(3, [b])), P(4, [c]))), focus)
assert.equal(sh(ok(m.removeTab(deep(4), c))), 'R0.5([*N] R0.5(@[*a] [*b]))')
assert.equal(sh(ok(m.removeTab(deep(1), c))), 'R0.5(@[*N] R0.5([*a] [*b]))')
assert.equal(sh(ok(m.removeTab(deep(3), a))), 'R0.5([*N] C0.5(@[*b] [*c]))')
assert.equal(sh(ok(m.removeTab(deep(3), b))), 'R0.5([*N] C0.5(@[*a] [*c]))')
const first = LAY(S(1, 'row', 0.5, P(1, ['nabla']), S(2, 'column', 0.5, P(2, [a]), S(3, 'row', 0.5, P(3, [b]), P(4, [c])))), 2)
assert.equal(sh(ok(m.removeTab(first, a))), 'R0.5([*N] R0.5(@[*b] [*c]))')
""")


def test_a_tab_leaving_a_web_pane_hands_over_to_its_neighbour():
    """옮기기 · 나누기로 웹 pane 의 고른 칸이 떠나면 닫기와 같이 오른쪽 이웃, 없으면 왼쪽 이웃이 고른 칸이 된다. 고르지 않은 칸이 떠나면 고른 칸은 그대로다.
    (옛 판에는 Nabla pane 에서 보던 웹 칸이 떠나면 대화를 보이는 갈래가 있었다 - D660 부터 Nabla pane 에는 웹 칸이 없다.)"""
    _run(r"""
const web = LAY(S(1, 'row', 0.5, P(1, ['nabla']), P(2, [a, b, c], b)), 2)
assert.equal(sh(ok(m.splitWithTab(web, pn(2), b, 'right', O))), 'R0.5([*N] R0.5([a *c] @[*b]))')
const two = (active) => LAY(S(1, 'row', 0.5, P(1, ['nabla']), S(2, 'column', 0.5, P(2, [a, b, c], active), P(3, [d]))), 2)
assert.equal(sh(ok(m.moveTab(two(b), b, pn(3)))), 'R0.5([*N] C0.5([a *c] @[d *b]))')
assert.equal(sh(ok(m.moveTab(two(c), c, pn(3)))), 'R0.5([*N] C0.5([a *b] @[d *c]))')
assert.equal(sh(ok(m.moveTab(two(c), a, pn(3)))), 'R0.5([*N] C0.5([b *c] @[d *a]))')
assert.equal(sh(ok(m.splitWithTab(two(a), pn(3), a, 'bottom', O))), 'R0.5([*N] C0.5([*b c] C0.5([*d] @[*a])))')
assert.equal(sh(ok(m.removeTab(two(b), b))), 'R0.5([*N] C0.5(@[a *c] [*d]))')
""")


def test_move_pane_and_merge_pane():
    """movePane(옆에 붙이기 · 이미 그 자리면 그대로 · Nabla pane 도 가능), mergePane(Nabla pane 은 합쳐지지 않고, Nabla pane 에 합치기는 Chat 옆으로 - D660)."""
    _run(r"""
const L = LAY(S(1, 'row', 0.5, P(1, ['nabla']), S(2, 'column', 0.5, P(2, [a]), P(3, [b]))), 3)
assert.equal(sh(L), 'R0.5([*N] C0.5([*a] @[*b]))')
assert.equal(sh(ok(m.movePane(L, pn(3), pn(2), 'left', O))), 'R0.5([*N] R0.5(@[*b] [*a]))')
assert.equal(sh(ok(m.movePane(L, pn(3), pn(2), 'right', O))), 'R0.5([*N] R0.5([*a] @[*b]))')
assert.equal(sh(ok(m.movePane(L, pn(3), pn(2), 'top', O))), 'R0.5([*N] C0.5(@[*b] [*a]))')
// 이미 그 자리(아래)에 있으면 분할을 새로 만들지 않는다
assert.equal(m.movePane(L, pn(3), pn(2), 'bottom', O), L)
const away = ok(m.focusPane(L, pn(1)))
const stay = ok(m.movePane(away, pn(3), pn(2), 'bottom', O))
assert.equal(sh(stay), 'R0.5([*N] C0.5([*a] @[*b]))')
assert.equal(stay.root, away.root)
// 옮겨진 pane 은 id · 칸 · active 가 그대로이고 부모 분할만 새로 생긴다(비율은 0.5 로 새로)
const wide = LAY(S(1, 'row', 0.3, P(1, ['nabla']), S(2, 'column', 0.8, P(2, [a]), P(3, [b]))), 3)
const rel = ok(m.movePane(wide, pn(3), pn(2), 'left', O))
assert.equal(sh(rel), 'R0.3([*N] R0.5(@[*b] [*a]))')
assert.equal(m.findPane(rel, pn(3)), wide.root.second.second)
assert.equal(m.findPane(rel, pn(2)), wide.root.second.first)
// Nabla pane 도 옮길 수 있다
assert.equal(sh(ok(m.movePane(L, pn(1), pn(3), 'bottom', O))), 'C0.5([*a] C0.5([*b] @[*N]))')
assert.equal(sh(ok(m.movePane(L, pn(1), pn(2), 'left', O))), 'C0.5(R0.5(@[*N] [*a]) [*b])')
// 같은 pane · 없는 pane · 나쁜 방향은 그대로
assert.equal(m.movePane(L, pn(2), pn(2), 'left', O), L)
assert.equal(m.movePane(L, 'p_ffffffffffff', pn(2), 'left', O), L)
assert.equal(m.movePane(L, pn(2), 'p_ffffffffffff', 'left', O), L)
assert.equal(m.movePane(L, pn(2), pn(3), 'middle', O), L)
assert.equal(m.movePane(L, sn(1), pn(3), 'left', O), L)
const log = []
ok(m.movePane(L, pn(3), pn(2), 'left', { mint: (prefix) => { log.push(prefix); return mint(prefix) } }))
assert.deepEqual(log, ['s'])
assert.equal(m.movePane(L, pn(3), pn(2), 'left', { mint: () => sn(1) }), L)

// mergePane: 칸을 대상 뒤에 붙이고, 대상 active 는 옮겨 온 pane 의 active, focused 는 대상
const M1 = LAY(S(1, 'row', 0.5, P(1, ['nabla']), S(2, 'column', 0.5, P(2, [a, b], a), P(3, [c, d], d))), 1)
assert.equal(sh(ok(m.mergePane(M1, pn(3), pn(2)))), 'R0.5([*N] @[a b c *d])')
assert.equal(sh(ok(m.mergePane(M1, pn(2), pn(3)))), 'R0.5([*N] @[c d *a b])')
// Nabla pane 은 다른 pane 에 합쳐지지 않는다(웹 칸과 한 pane 에 서게 된다)
const M2 = LAY(S(1, 'row', 0.5, P(1, ['nabla']), S(2, 'column', 0.5, P(2, [a]), P(3, [b, c], c))), 1)
assert.equal(m.mergePane(M2, pn(1), pn(2)), M2)
assert.equal(m.mergePane(M2, pn(1), pn(3)), M2)
// Nabla pane 에 합치기는 Chat 옆으로 — Nabla 오른쪽 pane(pn 2)에 합치고, 그 pane 자신이면 그대로다
assert.equal(sh(ok(m.mergePane(M2, pn(3), pn(1), O))), 'R0.5([*N] @[a b *c])')
assert.equal(m.mergePane(M2, pn(2), pn(1), O), M2)
// Nabla 오른쪽 pane 이 없으면 그 pane 을 통째로 Nabla 오른쪽에 옮긴다 - id · 칸 · active 가 그대로이고 pane 수가 늘지 않는다
const M3 = LAY(S(1, 'row', 0.5, P(2, [a, b], b), P(1, ['nabla'])), 1)
const beside = ok(m.mergePane(M3, pn(2), pn(1), O))
assert.equal(sh(beside), 'R0.5([*N] @[a *b])')
assert.equal(m.findPane(beside, pn(2)), M3.root.first)
assert.equal(m.panes(beside).length, 2)
assert.equal(m.mergePane(M2, pn(1), pn(1)), M2)
assert.equal(m.mergePane(M2, pn(1), 'p_ffffffffffff'), M2)
assert.equal(m.mergePane(M2, 'p_ffffffffffff', pn(1)), M2)
assert.equal(m.mergePane(M2, sn(1), pn(1)), M2)
""")


def test_pane_count_cap():
    """MAX_PANES: 쪼갤 자리가 없으면 쪼개지 않고, '+' 와 셸의 새 칸은 마지막 웹 pane 으로 간다."""
    _run(r"""
const stack = () => S(2, 'column', 0.5, P(2, [a]), S(3, 'column', 0.5, P(3, [b]),
  S(4, 'column', 0.5, P(4, [c]), S(5, 'column', 0.5, P(5, [d]), P(6, [e])))))
const L6 = LAY(S(1, 'row', 0.5, P(1, ['nabla']), stack()), 6)
assert.equal(m.panes(L6).length, m.MAX_PANES)
assert.equal(sh(L6), 'R0.5([*N] C0.5([*a] C0.5([*b] C0.5([*c] C0.5([*d] @[*e])))))')

// 일곱째 pane 이 생길 분할은 막힌다
const L6f = ok(m.addTab(L6, pn(6), f, { activate: false }))
assert.equal(m.splitWithTab(L6f, pn(6), f, 'right', O), L6f)
assert.equal(m.splitWithTab(L6f, pn(2), f, 'left', O), L6f)
// 칸이 유일해 pane 이 접히면 pane 수가 그대로라 쪼갤 수 있다
const folded = ok(m.splitWithTab(L6, pn(2), e, 'left', O))
assert.equal(m.panes(folded).length, 6)
assert.equal(sh(folded), 'R0.5([*N] C0.5(R0.5(@[*e] [*a]) C0.5([*b] C0.5([*c] [*d]))))')
// pane 을 옮기는 일은 수가 늘지 않는다
const moved = ok(m.movePane(L6, pn(6), pn(2), 'right', O))
assert.equal(m.panes(moved).length, 6)
assert.equal(sh(moved), 'R0.5([*N] C0.5(R0.5([*a] @[*e]) C0.5([*b] C0.5([*c] [*d]))))')

// '+': Nabla 오른쪽 pane 이 있으면 거기 붙고 쪼갤 일이 없다
assert.equal(sh(ok(m.openBrowserTab(L6, pn(1), f, O))), 'R0.5([*N] C0.5(@[a *f] C0.5([*b] C0.5([*c] C0.5([*d] [*e])))))')
// Nabla 오른쪽이 없고 쪼갤 자리도 없으면 Nabla 가 아닌 마지막 pane(DOM 순서)에 붙는다
const L6r = LAY(S(1, 'row', 0.5, stack(), P(1, ['nabla'])), 1)
assert.equal(m.rightOfNabla(L6r), null)
assert.equal(sh(L6r), 'R0.5(C0.5([*a] C0.5([*b] C0.5([*c] C0.5([*d] [*e])))) @[*N])')
assert.equal(sh(ok(m.openBrowserTab(L6r, pn(1), f, O))), 'R0.5(C0.5([*a] C0.5([*b] C0.5([*c] C0.5([*d] @[e *f])))) [*N])')
assert.equal(sh(ok(m.placeWebTab(L6r, f, undefined, O))), 'R0.5(C0.5([*a] C0.5([*b] C0.5([*c] C0.5([*d] [*e f])))) @[*N])')
assert.equal(sh(ok(m.placeWebTab(L6r, f, { activate: true }, O))), 'R0.5(C0.5([*a] C0.5([*b] C0.5([*c] C0.5([*d] @[e *f])))) [*N])')
// 한 자리가 비면(다섯 pane) Nabla pane 을 오른쪽으로 쪼갠다
const five = ok(m.removeTab(L6r, e))
assert.equal(sh(five), 'R0.5(C0.5([*a] C0.5([*b] C0.5([*c] [*d]))) @[*N])')
const six = ok(m.openBrowserTab(five, pn(1), f, O))
assert.equal(sh(six), 'R0.5(C0.5([*a] C0.5([*b] C0.5([*c] [*d]))) R0.5([*N] @[*f]))')
assert.equal(m.panes(six).length, 6)
assert.equal(m.rightOfNabla(six), pid(six, f))
""")


def test_place_web_tab():
    """셸이 만든 칸: 연 칸 바로 뒤 → 웹 pane 에 있는 초점 → Chat 옆 자리(Nabla 오른쪽 → 쪼개기). 기본은 활성화하지 않는다."""
    _run(r"""
const B = LAY(S(1, 'row', 0.5, P(1, ['nabla']), P(2, [a, b], b)), 2)
const BN = ok(m.focusPane(B, pn(1)))
assert.equal(sh(B), 'R0.5([*N] @[a *b])')
assert.equal(sh(BN), 'R0.5(@[*N] [a *b])')

// 연 칸(opener)이 놓여 있으면 그 바로 뒤. 활성화 · 초점은 activate 일 때만
assert.equal(sh(ok(m.placeWebTab(BN, c, { opener: a }, O))), 'R0.5(@[*N] [a c *b])')
assert.equal(sh(ok(m.placeWebTab(BN, c, { opener: a, activate: true }, O))), 'R0.5([*N] @[a *c b])')
assert.equal(sh(ok(m.placeWebTab(BN, c, { opener: b }, O))), 'R0.5(@[*N] [a *b c])')
// opener 가 없거나 놓여 있지 않거나 Nabla 면 기본 자리
assert.equal(sh(ok(m.placeWebTab(BN, c, { opener: h }, O))), 'R0.5(@[*N] [a *b c])')
assert.equal(sh(ok(m.placeWebTab(BN, c, { opener: 'nabla' }, O))), 'R0.5(@[*N] [a *b c])')
assert.equal(sh(ok(m.placeWebTab(BN, c, { opener: null }, O))), 'R0.5(@[*N] [a *b c])')

// 초점이 있는 웹 pane 이 Nabla 오른쪽 pane 이 아니면 초점 쪽이 이긴다
const split2 = LAY(S(1, 'row', 0.5, P(1, ['nabla']), S(2, 'column', 0.5, P(2, [a]), P(3, [b]))), 3)
assert.equal(sh(ok(m.placeWebTab(split2, c, undefined, O))), 'R0.5([*N] C0.5([*a] @[*b c]))')
assert.equal(sh(ok(m.placeWebTab(ok(m.focusPane(split2, pn(1))), c, undefined, O))), 'R0.5(@[*N] C0.5([*a c] [*b]))')
// 기본 자리: 초점이 웹 pane 이면 거기 맨 뒤(활성화 안 함), Nabla pane 이면 Nabla 오른쪽 pane 맨 뒤
assert.equal(sh(ok(m.placeWebTab(B, c, undefined, O))), 'R0.5([*N] @[a *b c])')
assert.equal(sh(ok(m.placeWebTab(B, c, {}, O))), 'R0.5([*N] @[a *b c])')
assert.equal(sh(ok(m.placeWebTab(BN, c, undefined, O))), 'R0.5(@[*N] [a *b c])')
assert.equal(sh(ok(m.placeWebTab(BN, c, { activate: true }, O))), 'R0.5([*N] @[a b *c])')
// 오른쪽 pane 이 없으면 Nabla pane 을 오른쪽으로 쪼갠다. 초점은 activate 일 때만 새 pane 으로 옮겨 간다
const solo = ok(m.initialLayout(O))
assert.equal(sh(ok(m.placeWebTab(solo, c, undefined, O))), 'R0.5(@[*N] [*c])')
assert.equal(sh(ok(m.placeWebTab(solo, c, { activate: true }, O))), 'R0.5([*N] @[*c])')

// 이미 놓인 칸은 그대로(activate 일 때만 활성화)
assert.equal(m.placeWebTab(B, a), B)
assert.equal(m.placeWebTab(B, a, { opener: b }), B)
assert.equal(sh(ok(m.placeWebTab(B, a, { activate: true }))), 'R0.5([*N] @[*a b])')
assert.equal(m.placeWebTab(B, b, { activate: true }), B)
for (const bad of ['', null, undefined, 5]) assert.equal(m.placeWebTab(B, bad), B, String(bad))
""")


def test_reconcile_with_the_shell():
    """reconcile: 셸에 없는 칸은 걷고, 놓이지 않은 칸은 orphans(initial 이면 셸 순서대로 Chat 옆 자리에 고르지 않은 채로, 초점은 그대로 - D660)."""
    _run(r"""
const B = LAY(S(1, 'row', 0.5, P(1, ['nabla']), P(2, [a, b], b)), 2)
const same = m.reconcile(B, [a, b])
assert.equal(same.layout, B)
assert.deepEqual(same.orphans, [])
const extra = m.reconcile(B, [c, b, a, d])
assert.equal(extra.layout, B)
assert.deepEqual(extra.orphans, [c, d])
assert.deepEqual(m.reconcile(B, [a, a, 'nabla', null, 5, '', b, c, c]).orphans, [c])
assert.equal(sh(ok(m.reconcile(B, [b]).layout)), 'R0.5([*N] @[*b])')
assert.equal(sh(ok(m.reconcile(B, [a]).layout)), 'R0.5([*N] @[*a])')
assert.equal(sh(ok(m.reconcile(B, []).layout)), '@[*N]')
assert.equal(sh(ok(m.reconcile(B, undefined).layout)), '@[*N]')
// 여러 pane: 걷힌 pane 은 접히고 초점은 형제로
const T3 = LAY(S(1, 'row', 0.5, P(1, ['nabla']), S(2, 'column', 0.5, P(2, [a]), P(3, [b]))), 3)
assert.equal(sh(ok(m.reconcile(T3, [a]).layout)), 'R0.5([*N] @[*a])')
assert.equal(sh(ok(m.reconcile(T3, [b]).layout)), 'R0.5([*N] @[*b])')
assert.equal(sh(ok(m.reconcile(T3, []).layout)), '@[*N]')
const kept = m.reconcile(T3, [a, b, c])
assert.equal(kept.layout, T3)
assert.deepEqual(kept.orphans, [c])
const dropped = ok(m.reconcile(T3, [a]).layout)
assert.equal(dropped.root.first, T3.root.first)
assert.equal(dropped.root.second, T3.root.second.first)

// initial: 놓이지 않은 칸은 셸 순서대로 Chat 옆 자리에 고르지 않은 채로 놓이고 orphans 는 빈다. Nabla pane 에는 붙지 않고 초점은 그대로다 —
// 앱은 늘 Chat 으로 시작한다(옛 판은 Nabla pane 뒤에 붙였다, D196 9). 쪼갤 때의 새 노드 id 는 options.mint 가 뽑는다
const start = m.reconcile(ok(m.initialLayout(O)), [a, b, c], { initial: true, mint })
assert.deepEqual(start.orphans, [])
assert.equal(sh(ok(start.layout)), 'R0.5(@[*N] [*a b c])')
const saved = LAY(S(1, 'row', 0.5, P(1, ['nabla']), P(2, [b, c], c)), 2)
assert.equal(sh(saved), 'R0.5([*N] @[b *c])')
const upgraded = m.reconcile(saved, [a, b, c, d], { initial: true, mint })
assert.deepEqual(upgraded.orphans, [])
assert.equal(sh(ok(upgraded.layout)), 'R0.5([*N] @[b *c a d])')
// Nabla 가 오른쪽 끝이면(오른쪽 pane 이 없다) Nabla pane 을 오른쪽으로 쪼갠다
const leftWeb = LAY(S(1, 'row', 0.5, P(2, [b]), P(1, ['nabla'])), 1)
assert.equal(sh(ok(m.reconcile(leftWeb, [a, b], { initial: true, mint }).layout)), 'R0.5([*b] R0.5(@[*N] [*a]))')
// 저장된 배치가 아는 칸이 셸에 없으면 걷힌다 - 걷힌 pane 의 초점은 Nabla pane 이 잇고, 새 칸은 쪼갠 오른쪽에 선다
assert.equal(sh(ok(m.reconcile(saved, [d], { initial: true, mint }).layout)), 'R0.5(@[*N] [*d])')
// 이미 맞으면 그대로
const noop = m.reconcile(saved, [b, c], { initial: true })
assert.equal(noop.layout, saved)
assert.deepEqual(noop.orphans, [])
// initial 이 아니면(옵션 없음 · 빈 옵션) orphans 를 놓지 않는다
assert.equal(m.reconcile(saved, [a, b, c, d], {}).layout, saved)
assert.deepEqual(m.reconcile(saved, [a, b, c, d], {}).orphans, [a, d])
assert.deepEqual(m.reconcile(saved, [a, b, c, d], { initial: false }).orphans, [a, d])
""")


def test_ratio_and_minimum_sizes():
    """setRatio 범위 · minSize 합과 최댓값 · clampRatio 가 두 자식의 최소 크기를 지키되 안 맞으면 물러나는 것."""
    _run(r"""
const near = (actual, expected) => assert.ok(Math.abs(actual - expected) < 1e-9, `${actual} !== ${expected}`)
const L = LAY(S(1, 'row', 0.5, P(1, ['nabla']), S(2, 'column', 0.5, P(2, [a]), P(3, [b]))), 3)

// setRatio: [MIN_RATIO, MAX_RATIO] 로 맞추고, 바뀐 게 없거나 알 수 없는 id 면 그대로
assert.equal(sh(ok(m.setRatio(L, sn(1), 0.3))), 'R0.3([*N] C0.5([*a] @[*b]))')
assert.equal(sh(ok(m.setRatio(L, sn(2), 0.05))), 'R0.5([*N] C0.1([*a] @[*b]))')
assert.equal(sh(ok(m.setRatio(L, sn(2), 5))), 'R0.5([*N] C0.9([*a] @[*b]))')
assert.equal(sh(ok(m.setRatio(L, sn(2), -1))), 'R0.5([*N] C0.1([*a] @[*b]))')
assert.equal(sh(ok(m.setRatio(L, sn(2), Infinity))), 'R0.5([*N] C0.9([*a] @[*b]))')
assert.equal(sh(ok(m.setRatio(L, sn(2), -Infinity))), 'R0.5([*N] C0.1([*a] @[*b]))')
const edge = ok(m.setRatio(L, sn(2), 0.1))
assert.equal(m.setRatio(edge, sn(2), 0.05), edge)
assert.equal(m.setRatio(L, sn(2), 0.5), L)
assert.equal(m.setRatio(L, sn(9), 0.3), L)
assert.equal(m.setRatio(L, pn(2), 0.3), L)
for (const bad of [NaN, '0.3', null, undefined, {}]) assert.equal(m.setRatio(L, sn(2), bad), L, String(bad))
const shared = ok(m.setRatio(L, sn(2), 0.3))
assert.equal(shared.root.first, L.root.first)
assert.equal(shared.root.second.first, L.root.second.first)

// minSize: 분할과 같은 축이면 합 + DIVIDER, 다른 축이면 큰 쪽
const pa = P(1, [a]), pb = P(2, [b]), pc = P(3, [c])
assert.deepEqual([m.minSize(pa, 'x'), m.minSize(pa, 'y')], [240, 160])
assert.equal(m.minSize(pa, 'z'), 0)
const row2 = S(1, 'row', 0.5, pa, pb), col2 = S(1, 'column', 0.5, pa, pb)
assert.deepEqual([m.minSize(row2, 'x'), m.minSize(row2, 'y')], [486, 160])
assert.deepEqual([m.minSize(col2, 'x'), m.minSize(col2, 'y')], [240, 326])
assert.deepEqual([m.minSize(S(2, 'row', 0.5, row2, pc), 'x'), m.minSize(S(2, 'row', 0.5, row2, pc), 'y')], [732, 160])
assert.deepEqual([m.minSize(S(2, 'column', 0.5, row2, pc), 'x'), m.minSize(S(2, 'column', 0.5, row2, pc), 'y')], [486, 326])
assert.deepEqual([m.minSize(S(2, 'row', 0.5, col2, pc), 'x'), m.minSize(S(2, 'row', 0.5, col2, pc), 'y')], [486, 326])
const six = LAY(S(1, 'row', 0.5, P(1, ['nabla']), S(2, 'column', 0.5, P(2, [a]), S(3, 'column', 0.5, P(3, [b]),
  S(4, 'column', 0.5, P(4, [c]), S(5, 'column', 0.5, P(5, [d]), P(6, [e])))))), 6)
assert.deepEqual([m.minSize(six.root, 'x'), m.minSize(six.root, 'y')], [486, 824])

// clampRatio: 두 자식이 각자 최소 크기를 지킬 수 있는 범위로
near(m.clampRatio(row2, 1006, 0.05), 0.24)
near(m.clampRatio(row2, 1006, 0.95), 0.76)
near(m.clampRatio(row2, 1006, 0.5), 0.5)
near(m.clampRatio(row2, 486, 0.2), 0.5)
// 컨테이너가 두 최소의 합보다 작으면 [MIN_RATIO, MAX_RATIO] 로 물러난다
near(m.clampRatio(row2, 400, 0.05), 0.1)
near(m.clampRatio(row2, 400, 0.95), 0.9)
near(m.clampRatio(row2, 400, 0.3), 0.3)
near(m.clampRatio(row2, 0, 0.95), 0.9)
near(m.clampRatio(row2, NaN, 0.05), 0.1)
near(m.clampRatio(row2, -50, 0.5), 0.5)
// 세로 분할은 높이로, 최소 비율이 MIN_RATIO 보다 작으면 MIN_RATIO 가 이긴다
near(m.clampRatio(col2, 2006, 0.05), 0.1)
near(m.clampRatio(col2, 2006, 0.95), 0.9)
near(m.clampRatio(col2, 666, 0.01), 160 / 660)
near(m.clampRatio(col2, 666, 0.99), 1 - 160 / 660)
// 자식이 분할이면 그 최소 크기로
const nest = S(1, 'row', 0.5, row2, pc)
near(m.clampRatio(nest, 1500, 0.1), 486 / 1494)
near(m.clampRatio(nest, 1500, 0.9), 1 - 240 / 1494)
// 쓸 수 없는 ratio 는 분할의 지금 값으로
near(m.clampRatio(row2, 1006, NaN), 0.5)
near(m.clampRatio(S(1, 'row', 0.3, pa, pb), 1006, undefined), 0.3)
near(m.clampRatio(row2, 1006, Infinity), 0.76)
""")


def test_serialize_keeps_only_whitelisted_keys_and_round_trips():
    """serializeLayout 은 허용 키만 쓴다(url · 제목 0). parseLayout(serializeLayout(x)) 는 x 와 같다."""
    _run(r"""
const L = LAY(S(1, 'row', 0.3, P(1, ['nabla']), S(2, 'column', 0.65, P(2, [a, b, c], c), P(3, [d]))), 3)
const text = m.serializeLayout(L)
assert.equal(typeof text, 'string')
assert.ok(text.startsWith('{"v":1,"root":'))
assert.deepEqual(Object.keys(JSON.parse(text)), ['v', 'root', 'focused'])
assert.deepEqual(m.parseLayout(text), L)
assert.equal(m.serializeLayout(m.parseLayout(text)), text)
assert.equal(JSON.parse(text).focused, pn(3))

// 칸 객체가 url · 제목을 들고 있어도, 노드에 다른 키가 있어도 id 와 허용 키만 남는다
const dirty = {
  root: { kind: 'split', id: sn(1), dir: 'row', ratio: 0.5, label: 'x', url: 'https://leak.example/a',
    first: { kind: 'pane', id: pn(1), tabs: ['nabla'], active: 'nabla', url: 'https://leak.example/b', title: 'Leak' },
    second: { kind: 'pane', id: pn(2), tabs: [{ id: a, url: 'https://leak.example/c?token=1', title: 'Leak 2' }, c], active: a, title: 'T' } },
  focused: pn(2), cookie: 'k',
}
const dirtyText = m.serializeLayout(dirty)
assert.ok(!/url|title|leak|example|label|cookie|token/.test(dirtyText), dirtyText)
assert.deepEqual(JSON.parse(dirtyText), {
  v: 1, focused: pn(2),
  root: { kind: 'split', id: sn(1), dir: 'row', ratio: 0.5,
    first: { kind: 'pane', id: pn(1), tabs: ['nabla'], active: 'nabla' },
    second: { kind: 'pane', id: pn(2), tabs: [a, c], active: a } },
})
// 쓸 수 없는 ratio 는 저장하지 않는다(읽을 때 배치 전체가 버려지므로)
const ratioOf = (ratio) => JSON.parse(m.serializeLayout({ root: S(1, 'row', ratio, P(1, ['nabla']), P(2, [a])), focused: pn(1) })).root.ratio
assert.deepEqual([ratioOf(NaN), ratioOf(7), ratioOf(-3), ratioOf(0.25)], [0.5, 0.9, 0.1, 0.25])
// 깨진 입력으로도 던지지 않고, 읽으면 null
for (const junk of [null, undefined, {}, { root: null }, { root: 5, focused: 1 }]) {
  const out = m.serializeLayout(junk)
  assert.equal(typeof out, 'string')
  assert.equal(m.parseLayout(out), null)
}
""")


def test_parse_forgives_what_is_safe_to_fix():
    """겹친 칸은 처음 것만 · Nabla 없으면 첫 pane 에 · Nabla pane 이 함께 든 칸은 Chat 옆 자리로(D660 - 옛 판의 저장본) · 빈 pane 걷기 ·
    나쁜 active/focused · ratio 맞춤 · 모르는 키 버림."""
    _run(r"""
const J = (root, extra) => JSON.stringify({ v: 1, root, ...extra })
const pane = (n, tabs, extra) => ({ kind: 'pane', id: pn(n), tabs, ...extra })
const split = (n, dir, ratio, first, second) => ({ kind: 'split', id: sn(n), dir, ratio, first, second })
const read = (text) => ok(m.parseLayout(text, O))

// 겹친 칸: pane 안에서도 pane 사이에서도 DOM 순서로 먼저 나온 것만. Nabla pane 이 함께 들던 칸은 Nabla 오른쪽 pane 의 맨 뒤로, 고르지 않은 채로
assert.equal(sh(read(J(split(1, 'row', 0.5, pane(1, ['nabla', a, a], { active: a }), pane(2, [a, b], { active: a }))))), 'R0.5(@[*N] [*b a])')
assert.equal(sh(read(J(split(1, 'row', 0.5, pane(1, ['nabla', 'nabla', a]), pane(2, ['nabla', b]))))), 'R0.5(@[*N] [*b a])')
// Nabla 가 없으면 첫 pane 에 두고 그 pane 의 칸은 Chat 옆으로. Nabla 가 뒤쪽에 있어도 같다(앞뒤의 칸 모두 셸 순서 그대로)
assert.equal(sh(read(J(pane(1, [a], { active: a })))), 'R0.5(@[*N] [*a])')
assert.equal(sh(read(J(split(1, 'row', 0.5, pane(1, [a]), pane(2, [b]))))), 'R0.5(@[*N] [*b a])')
assert.equal(sh(read(J(pane(1, [a, 'nabla', b], { active: 'nabla' })))), 'R0.5(@[*N] [*a b])')
assert.equal(sh(read(J(pane(1, [a, 'nabla'], { active: a })))), 'R0.5(@[*N] [*a])')
// Nabla pane 이 오른쪽 끝이면 그 pane 을 오른쪽으로 쪼갠다 - 초점은 Nabla pane 에 남는다
assert.equal(sh(read(J(split(1, 'row', 0.5, pane(1, [a]), pane(2, [b, 'nabla']))))), 'R0.5([*a] R0.5(@[*N] [*b]))')
// 여섯 pane 이 이미 서 있고 쪼갤 자리가 없으면 Nabla 가 아닌 마지막 pane 의 맨 뒤
let full = pane(6, [f])
for (let i = 5; i >= 2; i -= 1) full = split(i, 'row', 0.5, pane(i, [T(i)]), full)
assert.equal(sh(read(J(split(1, 'row', 0.5, full, pane(1, ['nabla', h]))))), 'R0.5(R0.5([*b] R0.5([*c] R0.5([*d] R0.5([*e] [*f h])))) @[*N])')
// 빈 pane(칸이 없거나 전부 겹쳐 사라진 pane)은 걷고 부모를 접는다
assert.equal(sh(read(J(split(1, 'row', 0.5, pane(1, []), pane(2, ['nabla', a]))))), 'R0.5(@[*N] [*a])')
assert.equal(sh(read(J(split(1, 'row', 0.5, pane(1, ['nabla']), pane(2, []))))), '@[*N]')
assert.equal(sh(read(J(split(1, 'column', 0.5, split(2, 'row', 0.5, pane(1, []), pane(2, [])), pane(3, ['nabla']))))), '@[*N]')
assert.equal(sh(read(J(split(1, 'row', 0.5, pane(1, ['nabla', a]), pane(2, [a]))))), 'R0.5(@[*N] [*a])')
// 웹 pane 의 active 가 칸 안에 없으면 첫 칸, 쓸 수 있는 active 는 지킨다
for (const active of [c, 5, null, 'nope', undefined, 'nabla']) {
  assert.equal(sh(read(J(split(1, 'row', 0.5, pane(1, ['nabla']), pane(2, [a, b], { active }))))), 'R0.5(@[*N] [*a b])', String(active))
}
assert.equal(sh(read(J(split(1, 'row', 0.5, pane(1, ['nabla']), pane(2, [a, b], { active: b }))))), 'R0.5(@[*N] [a *b])')
// Nabla pane 의 active 는 늘 Nabla 다
for (const active of [a, 'nope', null]) assert.equal(sh(read(J(pane(1, ['nabla'], { active })))), '@[*N]', String(active))
// 새 노드 id 는 opts.mint 로 뽑고 트리에 있는 id 와 겹치지 않는다. 주지 않으면 무작위로 뽑는다
const migrated = read(J(pane(1, ['nabla', a]), { focused: pn(1) }))
assert.equal(sh(migrated), 'R0.5(@[*N] [*a])')
assert.equal(migrated.root.first.id, pn(1))
assert.match(m.paneOf(migrated, a).id, m.PANE_ID)
assert.match(migrated.root.id, m.SPLIT_ID)
assert.equal(sh(ok(m.parseLayout(J(pane(1, ['nabla', a]))))), 'R0.5(@[*N] [*a])')
// focused: 실재하는 pane 이면 그대로, 아니면(없음 · 모르는 id · 다른 종류 · 걷힌 pane) Nabla pane
const two = split(1, 'row', 0.5, pane(1, ['nabla']), pane(2, [a]))
assert.equal(sh(read(J(two, { focused: pn(2) }))), 'R0.5([*N] @[*a])')
for (const focused of [pn(9), 7, null, sn(1), 'x', undefined]) assert.equal(sh(read(J(two, { focused }))), 'R0.5(@[*N] [*a])', String(focused))
assert.equal(sh(read(J(split(1, 'row', 0.5, pane(1, ['nabla']), pane(2, [])), { focused: pn(2) }))), '@[*N]')
// ratio 는 범위로 맞춘다
for (const [ratio, want] of [[5, 0.9], [-3, 0.1], [0.05, 0.1], [0, 0.1], [0.4, 0.4]]) {
  assert.equal(sh(read(J(split(1, 'row', ratio, pane(1, ['nabla']), pane(2, [a]))))), `R${want}(@[*N] [*a])`, String(ratio))
}
// 모르는 키는 버려진다(ok 가 노드의 키 집합까지 잰다)
const junk = split(1, 'row', 0.5, pane(1, ['nabla'], { url: 'https://x.example', x: 1 }), pane(2, [a], { title: 'T' }))
assert.equal(sh(read(J({ ...junk, label: 'y' }, { cookie: 'k' }))), 'R0.5(@[*N] [*a])')
// 여섯 pane 은 받는다. 세는 것은 빈 pane 을 걷어 낸 결과다(날것 여덟 중 둘이 비었으면 여섯)
let chain = pane(6, [T(6)])
for (let i = 5; i >= 2; i -= 1) chain = split(i, 'row', 0.5, pane(i, [T(i)]), chain)
const six = read(J(split(1, 'row', 0.5, pane(1, ['nabla']), chain)))
assert.equal(m.panes(six).length, 6)
let wide = pane(8, [h])
for (let i = 7; i >= 2; i -= 1) wide = split(i, 'row', 0.5, pane(i, i <= 3 ? [] : [T(i)]), wide)
assert.equal(m.panes(read(J(split(1, 'row', 0.5, pane(1, ['nabla']), wide)))).length, 6)
// 깊이는 뿌리가 1, 분할 11 겹(깊이 12)까지 받는다(나머지 가지가 전부 비면 걷혀서 Nabla pane 만 남는다)
const chainOf = (splits) => {
  let node = pane(1, ['nabla'])
  for (let i = 1; i <= splits; i += 1) node = split(i, 'row', 0.5, node, pane(i + 1, []))
  return node
}
assert.equal(sh(read(J(chainOf(11)))), '@[*N]')
// 64 KiB 는 받고 그 위는 거절
const tiny = J(pane(1, ['nabla']))
assert.equal(sh(read(tiny + ' '.repeat(65536 - tiny.length))), '@[*N]')
assert.equal(m.parseLayout(tiny + ' '.repeat(65537 - tiny.length)), null)
""")


def test_parse_rejects_what_is_broken():
    """깨진 글 · 다른 판 · 알 수 없는 종류 · 나쁜 id · 너무 깊거나 많거나 큰 것은 null, 던지지 않는다."""
    _run(r"""
const J = (root, extra) => JSON.stringify({ v: 1, root, ...extra })
const pane = (n, tabs, extra) => ({ kind: 'pane', id: pn(n), tabs, ...extra })
const split = (n, dir, ratio, first, second) => ({ kind: 'split', id: sn(n), dir, ratio, first, second })
const bad = (text, why) => assert.equal(m.parseLayout(text), null, why)
const good = pane(1, ['nabla'])
assert.notEqual(m.parseLayout(J(good)), null)

for (const junk of [undefined, null, 5, true, {}, [], ['x'], '', ' ', 'nope', '{', '[]', 'null', '5', '"x"', '{}', '{"v":1}']) bad(junk, String(junk))
for (const v of [2, 0, '1', 1.5, null, true]) bad(JSON.stringify({ v, root: good }), `v ${v}`)
bad(JSON.stringify({ root: good }), 'no version')
// 뿌리 · 종류
for (const root of [undefined, null, 5, 'x', [], [good], {}, { kind: 'leaf', id: pn(1), tabs: ['nabla'] }, { ...good, kind: 'PANE' }, { ...good, kind: undefined }, { ...good, kind: 5 }]) {
  bad(J(root), JSON.stringify(root))
}
// id 의 모양
for (const id of ['p_XYZ', 'p_00000000000A', 'p_00000000000', 'p_0000000000000', sn(1), 'nabla', 5, null, undefined, '']) {
  bad(J({ ...good, id }), `pane id ${String(id)}`)
}
for (const id of ['s_XYZ', 's_00000000000A', pn(5), 5, null, undefined]) {
  bad(J({ ...split(1, 'row', 0.5, pane(1, ['nabla']), pane(2, [a])), id }), `split id ${String(id)}`)
}
// 분할의 dir · ratio · 자식
for (const dir of ['diagonal', 'Row', 'ROW', '', 5, null, undefined]) bad(J(split(1, dir, 0.5, pane(1, ['nabla']), pane(2, [a]))), `dir ${String(dir)}`)
for (const ratio of ['0.5', null, true, [0.5], {}, undefined]) bad(J(split(1, 'row', ratio, pane(1, ['nabla']), pane(2, [a]))), `ratio ${String(ratio)}`)
bad(J(split(1, 'row', 0.5, pane(1, ['nabla']), pane(2, [a]))).replace('"ratio":0.5', '"ratio":1e999'), 'infinite ratio')
for (const [first, second] of [[undefined, pane(2, [a])], [pane(1, ['nabla']), undefined], [null, pane(2, [a])], ['x', pane(2, [a])], [pane(1, ['nabla']), 5]]) {
  bad(J(split(1, 'row', 0.5, first, second)), 'missing child')
}
// 칸 목록과 칸 id
for (const tabs of [undefined, null, 'nabla', {}, 5]) bad(J({ ...good, tabs }), `tabs ${String(tabs)}`)
for (const tab of ['NABLA', 'bt_xyz', 'bt_ABCDEF0123456789', 'bt_0123456789abcde', 'x', '', 5, null, { id: a }, [a]]) {
  bad(J(pane(1, ['nabla', tab])), `tab ${JSON.stringify(tab)}`)
}
// 노드 id 가 겹침
bad(J(split(1, 'row', 0.5, pane(1, ['nabla']), pane(1, [a]))), 'pane id twice')
bad(J(split(1, 'row', 0.5, split(2, 'row', 0.5, pane(1, ['nabla']), pane(2, [a])), split(2, 'row', 0.5, pane(3, [b]), pane(4, [c])))), 'split id twice')
// 남는 pane 이 하나도 없다
bad(J(pane(1, [])), 'empty root pane')
bad(J(split(1, 'row', 0.5, pane(1, []), pane(2, []))), 'all panes empty')
// 너무 많은 pane(일곱) · 너무 깊은 트리 · 너무 큰 글
let seven = pane(7, [h])
for (let i = 6; i >= 2; i -= 1) seven = split(i, 'row', 0.5, pane(i, [T(i)]), seven)
bad(J(split(1, 'row', 0.5, pane(1, ['nabla']), seven)), 'seven panes')
let deep = pane(1, ['nabla'])
for (let i = 1; i <= 13; i += 1) deep = split(i, 'row', 0.5, deep, pane(i + 1, [T(i)]))
bad(J(deep), 'too deep and too many')
// 깊이만 넘는 경우(걷히는 빈 가지뿐이라 pane 수는 문제가 아니다): 분할 12 겹 = 깊이 13
let hollow = pane(1, ['nabla'])
for (let i = 1; i <= 12; i += 1) hollow = split(i, 'row', 0.5, hollow, pane(i + 1, []))
bad(J(hollow), 'depth 13')
const tiny = J(good)
bad(tiny + ' '.repeat(65537 - tiny.length), '64 KiB + 1')
bad('x'.repeat(100000), 'huge')
// 글자 수가 한도 안이어도 JSON 중첩이 깊은 것은 던지지 않고 null
bad('['.repeat(30000) + ']'.repeat(30000), 'array bomb')
bad('{"a":'.repeat(10000) + '1' + '}'.repeat(10000), 'object bomb')
""")


def test_drop_zones():
    """dropZoneAt: 정규화한 변 거리 < 0.25 면 그 변, 같으면 left/right 우선, allowSplit=false 와 밖의 점."""
    _run(r"""
const R = { x: 100, y: 50, width: 400, height: 200 }
const zone = (x, y, options) => z.dropZoneAt(R, { x, y }, options)
assert.equal(zone(300, 150), 'center')
assert.equal(zone(110, 150), 'left')
assert.equal(zone(490, 150), 'right')
assert.equal(zone(300, 55), 'top')
assert.equal(zone(300, 245), 'bottom')
// 임계 0.25 는 포함하지 않는다
assert.equal(zone(199, 150), 'left')
assert.equal(zone(200, 150), 'center')
assert.equal(zone(401, 150), 'right')
assert.equal(zone(400, 150), 'center')
assert.equal(zone(300, 99), 'top')
assert.equal(zone(300, 100), 'center')
assert.equal(zone(300, 201), 'bottom')
assert.equal(zone(300, 200), 'center')
// 가장 가까운 변이 이긴다(변마다 자기 방향 크기로 나눈 거리)
assert.equal(zone(160, 60), 'top')
assert.equal(zone(120, 140), 'left')
assert.equal(zone(480, 140), 'right')
assert.equal(zone(300, 240), 'bottom')
// 같은 거리면 left/right 가 top/bottom 보다 앞서고, left 가 right 보다 앞선다
assert.equal(zone(140, 70), 'left')
assert.equal(zone(460, 230), 'right')
assert.equal(zone(120, 60), 'left')
assert.equal(zone(480, 240), 'right')
for (const [x, y, want] of [[100, 50, 'left'], [500, 50, 'right'], [100, 250, 'left'], [500, 250, 'right']]) assert.equal(zone(x, y), want, `${x},${y}`)
// allowSplit=false 면 늘 center
for (const [x, y] of [[110, 150], [490, 150], [300, 55], [300, 245], [100, 50]]) assert.equal(zone(x, y, { allowSplit: false }), 'center')
for (const options of [undefined, null, {}, { allowSplit: true }, { allowSplit: undefined }]) assert.equal(zone(110, 150, options), 'left', String(options))
// 사각형 밖의 점은 안으로 끌어들인 뒤 잰다
assert.equal(zone(0, 150), 'left')
assert.equal(zone(9999, 150), 'right')
assert.equal(zone(300, -50), 'top')
assert.equal(zone(300, 9999), 'bottom')
assert.equal(zone(-100, -100), 'left')
assert.equal(zone(9999, 9999), 'right')
assert.equal(zone(0, 150, { allowSplit: false }), 'center')
// 사각형 모양: left/top 꼴도 DOMRect 꼴도 받는다
assert.equal(z.dropZoneAt({ left: 100, top: 50, width: 400, height: 200 }, { x: 110, y: 150 }), 'left')
assert.equal(z.dropZoneAt({ x: 100, y: 50, left: 100, top: 50, right: 500, bottom: 250, width: 400, height: 200 }, { x: 300, y: 245 }), 'bottom')
// 변 방향 크기로 나누므로 좁고 긴 사각형에서도 같은 비율로 가른다
const tall = { x: 0, y: 0, width: 100, height: 1000 }
assert.equal(z.dropZoneAt(tall, { x: 30, y: 5 }), 'top')
assert.equal(z.dropZoneAt(tall, { x: 20, y: 500 }), 'left')
assert.equal(z.dropZoneAt(tall, { x: 50, y: 500 }), 'center')
// 판정할 수 없는 입력은 center
for (const rect of [null, undefined, {}, { x: 0, y: 0, width: 0, height: 100 }, { x: 0, y: 0, width: 100, height: -1 }, { x: 0, y: 0, width: NaN, height: 100 }]) {
  assert.equal(z.dropZoneAt(rect, { x: 1, y: 1 }), 'center', JSON.stringify(rect))
}
for (const point of [null, undefined, {}, { x: NaN, y: 1 }, { x: 1, y: Infinity }, { x: '1', y: 1 }]) {
  assert.equal(z.dropZoneAt(R, point), 'center', JSON.stringify(point))
}
""")


def test_web_tab_title():
    """webTabTitle: 제목, 없으면 호스트(punycode 그대로), 그것도 없으면 'New browser tab'."""
    _run(r"""
assert.equal(m.webTabTitle({ title: 'Docs', url: 'https://a.example/' }), 'Docs')
assert.equal(m.webTabTitle({ title: 'x' }), 'x')
assert.equal(m.webTabTitle({ title: '', url: 'https://sub.example.com/path?q=1' }), 'sub.example.com')
assert.equal(m.webTabTitle({ url: 'https://xn--bcher-kva.example/path' }), 'xn--bcher-kva.example')
assert.equal(m.webTabTitle({ url: 'https://bücher.example/' }), 'xn--bcher-kva.example')
for (const webTab of [{ url: '' }, { url: 'not a url' }, {}, undefined, null, { url: 5 }, { url: 'about:blank' }, { title: '', url: '' }]) {
  assert.equal(m.webTabTitle(webTab), 'New browser tab', JSON.stringify(webTab))
}
""")


def test_app_tabs_open_beside_the_chat_and_stay_out_of_the_shell_and_storage():
    """앱 칸(`at_<16 hex>` — 에이전트 handoff 의 터미널 칸): Chat 오른쪽에 열리고(없으면 쪼갠다), 셸 맞추기가 걷지 않고, 셸의 뷰 목록 · 저장에서 빠진다."""
    _run(r"""
const X = 'at_' + hex(1, 16), Y = 'at_' + hex(2, 16)
NAME.set(X, 'X'); NAME.set(Y, 'Y')
assert.ok(m.isAppTab(X) && m.APP_TAB_ID.test(Y) && !m.WEB_TAB_ID.test(X) && !m.isAppTab(a) && !m.isAppTab('nabla'))
for (const bad of ['at_0123456789abcde', 'at_0123456789ABCDEF', 'tt_0123456789abcdef', 'at_0123456789abcdef0', ' at_0123456789abcdef', null, 5]) {
  assert.ok(!m.isAppTab(bad), String(bad))
}
// 놓기 — Nabla 혼자면 오른쪽으로 쪼개고, 오른쪽 pane 이 있으면 거기에 붙는다(새 칸이 active, 초점)
const one = ok(m.openBesideNabla(ok(m.initialLayout(O)), X, O))
assert.equal(sh(one), 'R0.5([*N] @[*X])')
const two = ok(m.openBesideNabla(one, Y, O))
assert.equal(sh(two), 'R0.5([*N] @[X *Y])')
const web = LAY(S(1, 'row', 0.5, P(1, ['nabla']), P(2, [a])), 1)
assert.equal(sh(ok(m.openBesideNabla(web, X, O))), 'R0.5([*N] @[a *X])')
// 셸 맞추기 — 앱 칸은 셸 목록에 없어도 남고, 셸이 앱 칸 id 를 보내도 고아로 받지 않는다
const mixed = LAY(S(1, 'row', 0.5, P(1, ['nabla']), P(2, [a, X], X)), 2)
assert.equal(m.reconcile(mixed, [a]).layout, mixed)
assert.equal(sh(ok(m.reconcile(mixed, []).layout)), 'R0.5([*N] @[*X])')
assert.deepEqual(m.reconcile(mixed, [a, Y]).orphans, [])
assert.equal(sh(ok(m.reconcile(mixed, [], { initial: true }).layout)), 'R0.5([*N] @[*X])')
// 셸의 뷰 목록에는 웹 칸만, 앱 칸 목록은 따로
assert.deepEqual(m.activeWebTabs(mixed), [])
assert.deepEqual(m.appTabs(two), [X, Y])
assert.deepEqual(m.activeWebTabs(ok(m.activate(mixed, a))), [{ paneId: pn(2), tabId: a }])
// 저장 — 앱 칸은 쓰지 않는다. 그 칸만 든 pane 은 읽을 때 접히고, active 였던 앱 칸 자리는 그 pane 의 첫 칸이 잇는다
assert.equal(sh(ok(m.parseLayout(m.serializeLayout(two)))), '@[*N]')
const both = LAY(S(1, 'row', 0.5, P(1, ['nabla']), S(2, 'column', 0.5, P(2, [X]), P(3, [b, Y], Y))), 3)
const text = m.serializeLayout(both)
assert.ok(!text.includes('at_'), text)
assert.equal(sh(ok(m.parseLayout(text))), 'R0.5([*N] @[*b])')
// 닫기 — 빈 pane 은 접힌다
assert.equal(sh(ok(m.removeTab(one, X))), '@[*N]')
assert.equal(sh(ok(m.removeTab(two, Y))), 'R0.5([*N] @[*X])')
""")


def test_the_browser_feature_imports_no_other_feature():
    """앱 칸의 종류는 다른 기능이 붙인다(appTabs.js) — features/browser 는 다른 기능 폴더를 import 하지 않는다(그 기능이 서버를 부르므로 api.js 로 새는 길이 된다)."""
    spec = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(?\s*)(['"])([^'"\n]+)\1""")
    files = sorted(p for p in BROWSER.rglob("*") if p.suffix in {".js", ".jsx", ".mjs"})
    assert any(p.name == "appTabs.js" for p in files)
    hits = [f"{p.relative_to(REPO_ROOT).as_posix()}: {s}" for p in files for m in spec.finditer(p.read_text(encoding="utf-8"))
            for s in [m.group(2)] if s.startswith("../") and not s.startswith(("../../components/", "../../lib/"))]
    assert not hits, "features/browser 가 다른 기능을 import 한다:\n" + "\n".join(hits)


def test_untouched_subtrees_are_shared_and_inputs_stay_frozen():
    """바뀐 길의 노드만 새로 만든다 — 나머지는 같은 객체. 입력은 고쳐지지 않는다(시험틀이 얼려서 넘긴다)."""
    _run(r"""
const L = LAY(S(1, 'row', 0.5, P(1, ['nabla']), S(2, 'column', 0.5, P(2, [a, b], a), S(3, 'row', 0.5, P(3, [c]), P(4, [d])))), 2)
assert.throws(() => L.root.second.first.tabs.push(h), TypeError)       // 시험틀 자체 확인
assert.throws(() => { L.root.second.ratio = 0.1 }, TypeError)

const act = ok(m.activate(L, b))
assert.notEqual(act.root, L.root)
assert.equal(act.root.first, L.root.first)
assert.notEqual(act.root.second, L.root.second)
assert.notEqual(act.root.second.first, L.root.second.first)
assert.equal(act.root.second.second, L.root.second.second)

const rat = ok(m.setRatio(L, sn(3), 0.3))
assert.equal(rat.root.first, L.root.first)
assert.equal(rat.root.second.first, L.root.second.first)
assert.notEqual(rat.root.second.second, L.root.second.second)
assert.equal(rat.root.second.second.first, L.root.second.second.first)

const rem = ok(m.removeTab(L, c))
assert.equal(rem.root.first, L.root.first)
assert.equal(rem.root.second.first, L.root.second.first)
assert.equal(rem.root.second.second, L.root.second.second.second)

const mv = ok(m.movePane(L, pn(4), pn(2), 'left', O))
assert.equal(m.findPane(mv, pn(4)), L.root.second.second.second)
assert.equal(m.findPane(mv, pn(2)), L.root.second.first)
assert.equal(m.findPane(mv, pn(3)), L.root.second.second.first)

const added = ok(m.addTab(L, pn(3), e))
assert.equal(added.root.first, L.root.first)
assert.equal(added.root.second.first, L.root.second.first)
assert.equal(added.root.second.second.second, L.root.second.second.second)
assert.deepEqual(L.root.second.second.first.tabs, [c])
const ordered = ok(m.moveTab(L, b, pn(2), 0))
assert.deepEqual(L.root.second.first.tabs, [a, b])
assert.deepEqual(ordered.root.second.first.tabs, [b, a])
""")


def test_random_walks_keep_every_invariant():
    """무작위 연산열(고정 시드)을 돌려 매 걸음 불변식 · 칸 보존 · 저장 왕복을 잰다."""
    _run(r"""
function rng(seed) {
  let s = seed >>> 0
  return () => {
    s = (s + 0x6d2b79f5) >>> 0
    let t = s
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}
const pool = Array.from({ length: 12 }, (_, i) => T(i + 1))
const tabsOf = (layout) => m.panes(layout).flatMap((pane) => pane.tabs).sort()
const sizes = new Set()
let atCap = 0, steps = 0
for (let seed = 1; seed <= 60; seed += 1) {
  const rand = rng(seed)
  const pick = (list) => list[Math.floor(rand() * list.length)]
  let l = ok(m.initialLayout(O))
  for (let step = 0; step < 250; step += 1) {
    const ps = m.panes(l)
    const splits = []
    walk(l.root, (node) => { if (node.kind === 'split') splits.push(node.id) })
    const pane = () => (rand() < 0.05 ? 'p_ffffffffffff' : pick(ps).id)
    const tab = () => (rand() < 0.08 ? 'nabla' : pick(pool))
    const side = () => pick(['left', 'right', 'top', 'bottom'])
    const slot = () => pick([undefined, null, -1, 0, 1, 2, 3, 4, 99, Infinity, -Infinity, 1.5])
    const before = tabsOf(l)
    const ops = [
      ['add', () => m.openBrowserTab(l, pane(), tab(), O)],
      ['add', () => m.openBrowserTab(l, pane(), tab(), O)],
      ['add', () => m.placeWebTab(l, tab(), { opener: rand() < 0.5 ? tab() : null, activate: rand() < 0.5 }, O)],
      ['add', () => m.addTab(l, pane(), tab(), { index: slot(), activate: rand() < 0.7 }, O)],
      ['add', () => m.addTab(l, m.nablaPane(l).id, tab(), { index: slot(), activate: rand() < 0.5 }, O)],
      ['keep', () => m.moveTab(l, tab(), pane(), slot(), O)],
      ['keep', () => m.moveTab(l, tab(), m.nablaPane(l).id, slot(), O)],
      ['keep', () => m.splitWithTab(l, pane(), tab(), side(), O)],
      ['keep', () => m.movePane(l, pane(), pane(), side(), O)],
      ['keep', () => m.mergePane(l, pane(), pane(), O)],
      ['keep', () => m.mergePane(l, pane(), m.nablaPane(l).id, O)],
      ['keep', () => m.activate(l, tab())],
      ['keep', () => m.focusPane(l, pane())],
      ['keep', () => m.setRatio(l, rand() < 0.1 || !splits.length ? sn(0xdead) : pick(splits), pick([-1, 0, 0.05, 0.3, 0.5, 0.95, 2, NaN, Infinity]))],
      ['drop', () => m.removeTab(l, tab())],
      ['drop', () => m.removeTab(l, tab())],
      ['sync', () => m.reconcile(l, pool.filter(() => rand() < 0.7), { initial: rand() < 0.3, mint }).layout],
    ]
    const [kind, run] = pick(ops)
    const next = ok(run())
    const after = tabsOf(next)
    if (kind === 'keep') assert.deepEqual(after, before, `${kind} seed ${seed} step ${step}`)
    else if (kind === 'add') {
      assert.ok(before.every((id) => after.includes(id)) && after.length - before.length <= 1, `${kind} seed ${seed} step ${step}`)
    } else if (kind === 'drop') {
      assert.ok(after.every((id) => before.includes(id)) && before.length - after.length <= 1, `${kind} seed ${seed} step ${step}`)
    } else assert.ok(after.includes('nabla') && after.every((id) => id === 'nabla' || pool.includes(id)), `${kind} seed ${seed} step ${step}`)
    assert.deepEqual(m.parseLayout(m.serializeLayout(next)), next, `round trip seed ${seed} step ${step}`)
    const right = m.rightOfNabla(next)
    assert.ok(right === null || (m.findPane(next, right) !== null && right !== m.nablaPane(next).id), `right of nabla seed ${seed} step ${step}`)
    for (const row of m.activeWebTabs(next)) assert.equal(m.findPane(next, row.paneId).active, row.tabId)
    sizes.add(m.panes(next).length)
    if (m.panes(next).length === m.MAX_PANES) atCap += 1
    steps += 1
    l = next
  }
}
assert.equal(steps, 60 * 250)
assert.ok(atCap > 0, 'the walks never reached MAX_PANES')
assert.ok([1, 2, 3, 4].every((n) => sizes.has(n)), [...sizes].join())
""")


def test_browser_feature_never_imports_the_api_module():
    """features/browser 는 순수 모델 · 브리지 · 화면만 갖는다 — 서버 호출 모듈(api.js)을 import 하지 않는다."""
    spec = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\s*\(\s*)(['"])([^'"\n]+)\1""")

    def imports(text: str) -> list[str]:
        return [m.group(2) for m in spec.finditer(text)]

    def reaches_api(specifier: str) -> bool:
        base = specifier.split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1]
        return base in ("api", "api.js")

    # 자기검증: 이 그물이 실제로 import 꼴을 잡는다
    sample = ("import { api } from '../../api.js'\nimport x from \"../api\"\nexport { y } from '../../api.js?raw'\n"
              "const z = await import('../../api.js')\nimport './api.js'\nimport ok from './address.js'\nimport r from 'react'\n")
    assert [reaches_api(s) for s in imports(sample)] == [True, True, True, True, True, False, False]

    files = sorted(p for p in BROWSER.rglob("*") if p.suffix in {".js", ".jsx", ".mjs"})
    names = {p.name for p in files}
    assert {"paneLayout.js", "dropZones.js", "address.js"} <= names, f"features/browser 파일을 못 찾았다: {sorted(names)}"
    hits = [f"{p.relative_to(REPO_ROOT).as_posix()}: {s}"
            for p in files for s in imports(p.read_text(encoding="utf-8")) if reaches_api(s)]
    assert not hits, "features/browser 가 api.js 를 import 한다(서버 호출은 브리지 밖으로 새면 안 된다):\n" + "\n".join(hits)
