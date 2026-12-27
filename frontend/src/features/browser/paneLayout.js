// 채팅 영역의 pane 배치 — 이진 분할 트리와 그 위의 순수 연산이다. React · DOM · import 가 없다.
//
//   layout = { root, focused }
//   pane   = { kind: 'pane',  id: 'p_<12 hex>', tabs: [칸 id…], active }
//   split  = { kind: 'split', id: 's_<12 hex>', dir: 'row' | 'column', ratio, first, second }
//
// 모든 함수는 새 layout 을 돌려주거나, 바뀐 게 없으면 받은 객체를 그대로(===) 돌려준다 — 부르는 쪽이 동일성으로 일을 건너뛴다.
// 입력은 고치지 않는다: 바뀐 길의 노드만 새로 만들고 나머지 하위 트리는 공유한다.
// 불변식: Nabla 칸은 트리에 하나뿐이고 제 pane 의 유일한 칸이며 움직이지 않는다(D660 - 그 pane 에는 띠가 서지 않는다) · pane 은 칸이 하나 이상
// (비면 걷고 부모를 접는다) · 웹 칸은 한 번만 · ratio 는 [MIN_RATIO, MAX_RATIO] · pane 은 MAX_PANES 이하 · focused 는 실재하는 pane.
// Nabla pane 을 겨누는 두기 · 더하기 · 옮기기 · 합치기와 첫 상태의 맞추기 · 저장본 읽기는 모두 Chat 옆 자리(`besideNabla`)로 돈다.
//
// 칸은 셋이다: Nabla 칸(예약 id) · 웹 칸(셸이 쥔 칸 — 셸의 칸 목록에 맞춘다) · 앱 칸(`at_<16 hex>` — 화면이 쥔 칸. 종류는 다른 기능이 붙인다(appTabs.js),
// 지금은 에이전트 handoff 의 터미널 칸이다). 앱 칸은 셸의 목록에 없으므로 맞추기(`reconcile`)가 걷지 않고, 이 창의 것이라 배치에 저장하지 않는다
// (`serializeLayout` 이 뺀다). 놓기 · 옮기기 · 쪼개기 규칙은 웹 칸과 같다.

export const NABLA = 'nabla'
export const MAX_PANES = 6
export const MIN_RATIO = 0.1
export const MAX_RATIO = 0.9
export const MIN_PANE_WIDTH = 240
export const MIN_PANE_HEIGHT = 160
export const DIVIDER = 6 // CSS px
export const PANE_ID = /^p_[0-9a-f]{12}$/
export const SPLIT_ID = /^s_[0-9a-f]{12}$/
export const WEB_TAB_ID = /^bt_[0-9a-f]{16}$/
export const APP_TAB_ID = /^at_[0-9a-f]{16}$/

// 화면이 쥔 앱 칸인가 — 셸에 보내는 것(뷰 자리 · 칸 순서)과 저장에서 빠진다
export const isAppTab = (id) => typeof id === 'string' && APP_TAB_ID.test(id)

const VERSION = 1
const MAX_TEXT = 64 * 1024 // 저장 글의 상한 — 사람이 고쳤거나 다른 판이 쓴 값이 무한히 커지지 않게
const MAX_DEPTH = 12 // 뿌리가 1 — 분할은 11 겹까지(재귀가 깊어지지 않게 pane 수와는 따로 막는다)
const HALF = 0.5
const BAD = new Error('layout rejected') // parseLayout 안에서만 던지고 거기서만 잡는다

// 놓는 쪽 → 분할 방향과 새 pane 이 앞(left · top)에 서는지
const SIDES = new Map([
  ['left', { dir: 'row', before: true }],
  ['right', { dir: 'row', before: false }],
  ['top', { dir: 'column', before: true }],
  ['bottom', { dir: 'column', before: false }],
])

const isPlain = (value) => value !== null && typeof value === 'object' && !Array.isArray(value)
const isPane = (node) => isPlain(node) && node.kind === 'pane'
const isSplit = (node) => isPlain(node) && node.kind === 'split'
// 웹 칸 id 의 모양은 셸이 정한다 — 연산은 빈 글자열이 아니면 받고, 엄격한 모양 검사는 읽어 들이는 parseLayout 에만 둔다
const isTabId = (id) => typeof id === 'string' && id.length > 0
// 끼움 자리는 정수이거나 ±Infinity(맨 앞 · 맨 뒤)다. 1.2 나 NaN 은 호출한 쪽의 실수라 아무것도 하지 않는다
const isSlot = (index) => Number.isInteger(index) || index === Infinity || index === -Infinity
const clamp = (value, low, high) => Math.min(high, Math.max(low, value))

export function mintId(prefix) {
  const bytes = new Uint8Array(6)
  globalThis.crypto.getRandomValues(bytes)
  return `${prefix}_${Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')}`
}
const mintOf = (opts) => (opts && typeof opts.mint === 'function' ? opts.mint : mintId)

// ── 트리 도우미 ──────────────────────────────────────────────────────────────

function leaves(node, out = []) {
  if (isPane(node)) out.push(node)
  else if (isSplit(node)) { leaves(node.first, out); leaves(node.second, out) }
  return out
}
const firstLeaf = (node) => (isSplit(node) ? firstLeaf(node.first) : node)

// 뿌리에서 id 의 노드까지의 길(양 끝 포함). 없으면 null
function trailTo(node, id) {
  if (!isPlain(node)) return null
  if (node.id === id) return [node]
  if (!isSplit(node)) return null
  const below = trailTo(node.first, id) || trailTo(node.second, id)
  return below ? [node, ...below] : null
}

// id 의 노드를 replacement 로 바꾼다. null 이면 걷고 부모를 접는다(형제가 부모 자리를 차지). 바뀐 게 없으면 node 그대로
function replaceNode(node, id, replacement) {
  if (node.id === id) return replacement
  if (!isSplit(node)) return node
  const first = replaceNode(node.first, id, replacement)
  const second = replaceNode(node.second, id, replacement)
  if (first === node.first && second === node.second) return node
  if (first === null) return second
  if (second === null) return first
  return { ...node, first, second }
}

// pane 을 걷고 부모를 접는다. sibling 은 그 부모 자리를 이어받은 하위 트리. 뿌리 pane 은 걷지 않는다
function cut(root, paneId) {
  const trail = trailTo(root, paneId)
  if (!trail || trail.length < 2) return { root, sibling: null }
  const parent = trail[trail.length - 2]
  const leaf = trail[trail.length - 1]
  return { root: replaceNode(root, paneId, null), sibling: parent.first === leaf ? parent.second : parent.first }
}

// pane 에서 칸 하나를 뺀다(닫기 · 다른 pane 으로 떠나기). 빼는 칸이 active 였으면 오른쪽 이웃, 없으면 왼쪽 이웃이 이어받는다. 비면 null
function withoutTab(pane, tabId) {
  const at = pane.tabs.indexOf(tabId)
  if (at < 0) return pane
  const tabs = pane.tabs.filter((id) => id !== tabId)
  if (tabs.length === 0) return null
  if (pane.active !== tabId) return { ...pane, tabs }
  return { ...pane, tabs, active: tabs[Math.min(at, tabs.length - 1)] }
}

// 걷힌 pane 이 focused 였을 때 초점을 이어받는 pane — 형제 하위 트리의 첫 pane, 없으면 Nabla pane
function heirOf(root, sibling) {
  const next = sibling ? firstLeaf(sibling) : leaves(root).find((pane) => pane.tabs.includes(NABLA)) || firstLeaf(root)
  return next.id
}

// 새 노드 id 를 뽑는다. 트리에 이미 있는 id 와 겹치면 다시 뽑고, 끝내 못 뽑으면 null — 연산은 아무것도 하지 않는다
function idSource(root, mint) {
  const taken = new Set()
  const note = (node) => { taken.add(node.id); if (isSplit(node)) { note(node.first); note(node.second) } }
  note(root)
  return (prefix) => {
    for (let tries = 0; tries < 8; tries += 1) {
      const id = mint(prefix)
      if (typeof id === 'string' && !taken.has(id)) { taken.add(id); return id }
    }
    return null
  }
}

const commit = (layout, root, focused) => (root === layout.root && focused === layout.focused ? layout : { root, focused })

// 쪼갤 자리가 없을 때(MAX_PANES) 새 칸을 받는 pane — Nabla 가 아닌 마지막 pane(DOM 순서). 없으면 null - Nabla pane 은 칸을 받지 않는다
function lastResort(layout) {
  const all = panes(layout)
  for (let at = all.length - 1; at >= 0; at -= 1) if (!all[at].tabs.includes(NABLA)) return all[at]
  return null
}

// Chat 옆 자리(D660 - 옛 `openBesideNabla` 의 자리) — Nabla 오른쪽 pane 의 맨 뒤, 없으면 Nabla pane 을 오른쪽으로 쪼갠 새 pane, 쪼갤 자리도 없으면
// (MAX_PANES) Nabla 가 아닌 마지막 pane. Nabla pane 은 Nabla 하나만 들므로 그 pane 을 겨누는 놓기는 모두 여기로 온다.
// wantActive 면 칸이 고른 칸이 되고 그 pane 이 초점을 받는다. 아니면 사람이 보던 초점과 각 pane 의 active 를 건드리지 않는다 — 다만 초점이 있던
// pane 이 칸을 내주고 걷히면(쪼개기의 접힘) 그 칸을 받은 새 pane 이 초점을 잇는다
function besideNabla(layout, tabId, wantActive, opts) {
  const right = rightOfNabla(layout)
  if (right) return place(layout, tabId, right, undefined, wantActive, opts)
  const home = nablaPane(layout)
  const split = home ? splitCore(layout, home.id, tabId, 'right', opts) : layout
  if (split !== layout) {
    if (wantActive || !findPane(split, layout.focused)) return split
    return { root: split.root, focused: layout.focused }
  }
  const spare = lastResort(layout)
  return spare ? place(layout, tabId, spare.id, undefined, wantActive, opts) : layout
}

// ── 읽기 ─────────────────────────────────────────────────────────────────────

export function initialLayout(opts) {
  const id = mintOf(opts)('p')
  return { root: { kind: 'pane', id, tabs: [NABLA], active: NABLA }, focused: id }
}

// 잎 pane 들을 DOM 순서(깊이 우선, first → second)로
export function panes(layout) {
  return layout && layout.root ? leaves(layout.root) : []
}

export function findPane(layout, paneId) {
  return panes(layout).find((pane) => pane.id === paneId) || null
}

export function paneOf(layout, tabId) {
  return panes(layout).find((pane) => pane.tabs.includes(tabId)) || null
}

export function nablaPane(layout) {
  return paneOf(layout, NABLA) || panes(layout)[0] || null
}

// pane 마다 active 칸이 웹 칸인 것 — 셸에 보일 뷰의 목록이 된다
export function activeWebTabs(layout) {
  return panes(layout).filter((pane) => pane.active !== NABLA && !isAppTab(pane.active))
    .map((pane) => ({ paneId: pane.id, tabId: pane.active }))
}

// 배치에 놓인 앱 칸 — DOM 순서대로
export function appTabs(layout) {
  return panes(layout).flatMap((pane) => pane.tabs.filter(isAppTab))
}

// ── 초점 · 활성 ──────────────────────────────────────────────────────────────

export function activate(layout, tabId) {
  const pane = paneOf(layout, tabId)
  if (!pane) return layout
  const next = pane.active === tabId ? pane : { ...pane, active: tabId }
  return commit(layout, replaceNode(layout.root, pane.id, next), pane.id)
}

export function focusPane(layout, paneId) {
  return layout.focused === paneId || !findPane(layout, paneId) ? layout : { root: layout.root, focused: paneId }
}

// ── 칸 놓기 · 옮기기 · 닫기 ──────────────────────────────────────────────────

// addTab · moveTab · openBrowserTab · placeWebTab 이 함께 쓰는 한 자리.
// index 는 대상 pane 의 칸 목록에 끼울 자리(0..길이)로, 옮기기 전의 목록 기준이다. 같은 pane 안에서 앞의 칸을 뒤로 옮길 때는
// 그 칸이 빠지는 만큼 한 칸 당겨진다(그래서 자기 앞 · 자기 뒤 자리는 제자리다). 주지 않으면 새 칸 · 다른 pane 의 칸은 맨 뒤,
// 같은 pane 의 칸은 제자리다. 대상이 Nabla pane 이면 끼움 자리는 버리고 Chat 옆 자리로 돈다(D660 - 그 pane 은 Nabla 하나만 든다).
function place(layout, tabId, paneId, index, wantActive, opts) {
  if (!isTabId(tabId) || tabId === NABLA) return layout
  const target = findPane(layout, paneId)
  const given = index !== undefined && index !== null
  if (!target || (given && !isSlot(index))) return layout
  if (target.tabs.includes(NABLA)) return besideNabla(layout, tabId, wantActive, opts)
  const source = paneOf(layout, tabId)
  let tabs = target.tabs
  if (source && source.id === target.id) {
    if (given) {
      const from = tabs.indexOf(tabId)
      const slot = clamp(index, 0, tabs.length)
      const to = slot > from ? slot - 1 : slot
      if (to !== from) {
        tabs = tabs.filter((id) => id !== tabId)
        tabs.splice(to, 0, tabId)
      }
    }
  } else {
    const slot = given ? clamp(index, 0, tabs.length) : tabs.length
    tabs = [...tabs.slice(0, slot), tabId, ...tabs.slice(slot)]
  }
  const active = wantActive ? tabId : target.active
  let root = replaceNode(layout.root, target.id, tabs === target.tabs && active === target.active ? target : { ...target, tabs, active })
  let focused = layout.focused
  if (source && source.id !== target.id) {
    const left = withoutTab(source, tabId)
    if (left) root = replaceNode(root, source.id, left)
    else {
      const gone = cut(root, source.id)
      root = gone.root
      if (!wantActive && focused === source.id) focused = heirOf(root, gone.sibling)
    }
  }
  return commit(layout, root, wantActive ? target.id : focused)
}

// Nabla pane 을 겨누면 Chat 옆을 쪼갤 수 있어 노드 id 를 뽑는다 — 시험은 opts.mint 를 넘긴다
export function addTab(layout, paneId, tabId, options, opts) {
  const { index, activate: wantActive = true } = options || {}
  return place(layout, tabId, paneId, index, wantActive, opts)
}

// 이미 놓인 칸만 옮긴다 — 닫히는 사이에 끌려 온 낡은 id 가 유령 칸을 만들지 않게. 새 칸을 놓는 길은 addTab 이다
export function moveTab(layout, tabId, targetPaneId, index, opts) {
  return paneOf(layout, tabId) ? place(layout, tabId, targetPaneId, index, true, opts) : layout
}

export function removeTab(layout, tabId) {
  if (tabId === NABLA) return layout
  const pane = paneOf(layout, tabId)
  if (!pane) return layout
  const left = withoutTab(pane, tabId)
  if (left) return commit(layout, replaceNode(layout.root, pane.id, left), layout.focused)
  const gone = cut(layout.root, pane.id)
  if (gone.root === layout.root) return layout
  return { root: gone.root, focused: layout.focused === pane.id ? heirOf(gone.root, gone.sibling) : layout.focused }
}

// ── 쪼개기 · pane 옮기기 ─────────────────────────────────────────────────────

// 대상 pane 을 쪼개 그 옆에 [tabId] 한 칸짜리 새 pane 을 둔다. tabId 가 놓여 있으면 거기서 빼 오고(비면 그 pane 은 접힌다),
// 아직 놓이지 않았으면 새 pane 만 생긴다. 접히는 pane 이 있으면 pane 수가 그대로라 MAX_PANES 에 닿아 있어도 된다.
function splitCore(layout, targetPaneId, tabId, side, opts) {
  const where = SIDES.get(side)
  if (!where || !isTabId(tabId) || tabId === NABLA) return layout
  const target = findPane(layout, targetPaneId)
  if (!target) return layout
  const source = paneOf(layout, tabId)
  const own = Boolean(source) && source.id === target.id
  if (own && target.tabs.length === 1) return layout
  const folds = Boolean(source) && !own && source.tabs.length === 1
  if (panes(layout).length + 1 - (folds ? 1 : 0) > MAX_PANES) return layout
  const next = idSource(layout.root, mintOf(opts))
  const paneId = next('p')
  const splitId = next('s')
  if (!paneId || !splitId) return layout
  let root = layout.root
  let rest = target
  if (own) {
    rest = withoutTab(target, tabId)
    root = replaceNode(root, target.id, rest)
  } else if (source) {
    const left = withoutTab(source, tabId)
    root = left ? replaceNode(root, source.id, left) : cut(root, source.id).root
  }
  const born = { kind: 'pane', id: paneId, tabs: [tabId], active: tabId }
  const split = {
    kind: 'split', id: splitId, dir: where.dir, ratio: HALF,
    first: where.before ? born : rest, second: where.before ? rest : born,
  }
  return { root: replaceNode(root, target.id, split), focused: paneId }
}

// 놓인 칸만 쪼개 낸다(moveTab 과 같은 까닭). 새 칸의 pane 은 openBrowserTab · placeWebTab 이 splitCore 로 만든다
export function splitWithTab(layout, targetPaneId, tabId, side, opts) {
  return paneOf(layout, tabId) ? splitCore(layout, targetPaneId, tabId, side, opts) : layout
}

// pane 통째로 대상 pane 옆에 옮긴다. pane 은 그대로(id · 칸 · active)고 부모 분할만 새로 생긴다
export function movePane(layout, paneId, targetPaneId, side, opts) {
  const where = SIDES.get(side)
  const moving = findPane(layout, paneId)
  const target = findPane(layout, targetPaneId)
  if (!where || !moving || !target || moving.id === target.id) return layout
  const trail = trailTo(layout.root, moving.id)
  const parent = trail.length > 1 ? trail[trail.length - 2] : null
  // 이미 그 자리에 붙어 있으면 분할을 새로 만들지 않는다(비율이 50 대 50 으로 되돌아가고 id 가 바뀐다)
  if (parent && parent.dir === where.dir && (where.before
    ? parent.first === moving && parent.second === target : parent.second === moving && parent.first === target)) {
    return focusPane(layout, moving.id)
  }
  const splitId = idSource(layout.root, mintOf(opts))('s')
  if (!splitId) return layout
  const split = {
    kind: 'split', id: splitId, dir: where.dir, ratio: HALF,
    first: where.before ? moving : target, second: where.before ? target : moving,
  }
  return { root: replaceNode(cut(layout.root, moving.id).root, target.id, split), focused: moving.id }
}

// paneId 의 칸을 모두 대상 pane 뒤에 붙이고 pane 을 걷는다. 대상 active 는 옮겨 온 pane 의 active 를 이어받는다.
// Nabla pane 은 Nabla 하나만 든다(D660): Nabla pane 을 다른 pane 에 합치지 않고, Nabla pane 에 합치기는 Chat 옆으로 돈다 — Nabla 오른쪽 pane 이 있으면
// 거기 합치고(그 pane 자신이면 그대로), 없으면 이 pane 을 통째로 Nabla 오른쪽에 옮긴다(pane 수가 늘지 않는다)
export function mergePane(layout, paneId, targetPaneId, opts) {
  const source = findPane(layout, paneId)
  const target = findPane(layout, targetPaneId)
  if (!source || !target || source.id === target.id || source.tabs.includes(NABLA)) return layout
  if (target.tabs.includes(NABLA)) {
    const right = rightOfNabla(layout)
    if (right === source.id) return layout
    return right ? mergePane(layout, source.id, right, opts) : movePane(layout, source.id, target.id, 'right', opts)
  }
  const merged = replaceNode(layout.root, target.id, { ...target, tabs: [...target.tabs, ...source.tabs], active: source.active })
  const gone = cut(merged, source.id)
  if (gone.root === merged) return layout
  return { root: gone.root, focused: target.id }
}

export function setRatio(layout, splitId, ratio) {
  if (typeof ratio !== 'number' || Number.isNaN(ratio)) return layout
  const trail = trailTo(layout.root, splitId)
  const split = trail && trail[trail.length - 1]
  if (!isSplit(split)) return layout
  const next = clamp(ratio, MIN_RATIO, MAX_RATIO)
  if (split.ratio === next) return layout
  return { root: replaceNode(layout.root, splitId, { ...split, ratio: next }), focused: layout.focused }
}

// ── '+' 와 셸이 만든 칸의 자리 ───────────────────────────────────────────────

// Nabla pane 의 오른쪽에 붙은 pane: Nabla 잎에서 위로 올라가 Nabla 가 first 쪽 하위 트리에 든 가장 가까운 row 분할을 찾고,
// 그 분할의 second 하위 트리 첫 pane 이 답이다
export function rightOfNabla(layout) {
  const home = nablaPane(layout)
  const trail = home ? trailTo(layout.root, home.id) : null
  if (!trail) return null
  for (let at = trail.length - 2; at >= 0; at -= 1) {
    const up = trail[at]
    if (up.dir === 'row' && up.first === trail[at + 1]) return firstLeaf(up.second).id
  }
  return null
}

// '+' → New browser tab. 늘 새 칸을 active 로 하고 그 pane 에 초점을 준다.
// 웹 pane 에서는 그 pane 맨 뒤에 붙이고, Nabla pane(없는 pane 포함 - ⌘K 의 New browser tab, D660)에서는 Chat 옆 자리다
export function openBrowserTab(layout, fromPaneId, tabId, opts) {
  if (!isTabId(tabId) || tabId === NABLA) return layout
  const from = findPane(layout, fromPaneId)
  if (from && !from.tabs.includes(NABLA)) return place(layout, tabId, from.id, undefined, true, opts)
  return besideNabla(layout, tabId, true, opts)
}

// 화면이 여는 칸(앱 칸)의 자리 — Chat 옆 자리(Nabla 오른쪽 pane, 없으면 Nabla pane 을 오른쪽으로 쪼갠다). 새 칸이 active 이고 초점을 받는다
export function openBesideNabla(layout, tabId, opts) {
  return isTabId(tabId) && tabId !== NABLA ? besideNabla(layout, tabId, true, opts) : layout
}

// 셸이 만든 칸(페이지의 새 탭 · Ctrl+T · 앱 링크)의 자리. 이미 놓인 칸은 그대로 두고 activate 일 때만 활성으로 만든다.
// 연 칸(opener)이 놓여 있으면 그 바로 뒤, 아니면 초점이 웹 pane 에 있을 때 거기 맨 뒤, 아니면 Chat 옆 자리다.
// activate 가 아니면 사람이 보던 초점과 각 pane 의 active 를 건드리지 않는다
export function placeWebTab(layout, tabId, options, opts) {
  if (!isTabId(tabId) || tabId === NABLA) return layout
  const { opener = null, activate: wantActive = false } = options || {}
  if (paneOf(layout, tabId)) return wantActive ? activate(layout, tabId) : layout
  const host = opener && opener !== NABLA ? paneOf(layout, opener) : null
  if (host) return place(layout, tabId, host.id, host.tabs.indexOf(opener) + 1, wantActive, opts)
  const focusedPane = findPane(layout, layout.focused)
  if (focusedPane && !focusedPane.tabs.includes(NABLA)) return place(layout, tabId, focusedPane.id, undefined, wantActive, opts)
  return besideNabla(layout, tabId, wantActive, opts)
}

// 셸의 칸 목록에 맞춘다. 셸에 없는 웹 칸은 removeTab 처럼 걷고, 어디에도 없는 칸(orphans)은 셸 순서대로 돌려준다. 앱 칸은 셸의 칸이 아니라 그대로 둔다.
// initial 이면 orphans(되살린 칸 · 저장된 배치가 못 본 칸)를 셸 순서대로 Chat 옆 자리에 고르지 않은 채로 놓고 빈 목록을 돌려준다 — 초점은 그대로라
// 앱은 늘 Chat 으로 시작한다(D660 - 옛 판은 Nabla pane 뒤에 붙였다). 아니면 orphans 는 놓지 않는다 — 부르는 쪽이 placeWebTab 으로 놓는다.
// options.mint 는 그 자리를 쪼갤 때 새 노드 id 를 뽑는다(시험용)
export function reconcile(layout, webTabIds, options) {
  const initial = Boolean(options && options.initial)
  const wanted = []
  const known = new Set()
  for (const id of Array.isArray(webTabIds) ? webTabIds : []) {
    if (isTabId(id) && id !== NABLA && !isAppTab(id) && !known.has(id)) { known.add(id); wanted.push(id) }
  }
  let next = layout
  for (const pane of panes(layout)) {
    for (const id of pane.tabs) if (id !== NABLA && !isAppTab(id) && !known.has(id)) next = removeTab(next, id)
  }
  const orphans = wanted.filter((id) => !paneOf(next, id))
  if (!initial) return { layout: next, orphans }
  for (const id of orphans) next = besideNabla(next, id, false, options)
  return { layout: next, orphans: [] }
}

// ── 크기 ─────────────────────────────────────────────────────────────────────

// 노드가 그 축(x 가로 · y 세로)으로 줄어들 수 있는 가장 작은 크기. 분할과 같은 축이면 둘의 합에 분할선 두께, 다른 축이면 큰 쪽
export function minSize(node, axis) {
  if (axis !== 'x' && axis !== 'y') return 0
  if (isSplit(node)) {
    const first = minSize(node.first, axis)
    const second = minSize(node.second, axis)
    return (axis === 'x') === (node.dir === 'row') ? first + second + DIVIDER : Math.max(first, second)
  }
  return axis === 'x' ? MIN_PANE_WIDTH : MIN_PANE_HEIGHT
}

// 끄는 도중의 ratio 를 다듬는다. 분할 축으로 두 자식이 각자 최소 크기를 지킬 수 있으면 그 범위로, 컨테이너가 두 최소의 합보다
// 작으면 [MIN_RATIO, MAX_RATIO] 로 물러난다. 컨테이너 크기는 분할선 두께를 포함한 CSS px 다
export function clampRatio(split, containerPx, ratio) {
  const wanted = typeof ratio === 'number' && !Number.isNaN(ratio) ? ratio : split && Number.isFinite(split.ratio) ? split.ratio : HALF
  const usable = containerPx - DIVIDER
  if (isSplit(split) && Number.isFinite(usable) && usable > 0) {
    const axis = split.dir === 'column' ? 'y' : 'x'
    const low = Math.max(MIN_RATIO, minSize(split.first, axis) / usable)
    const high = Math.min(MAX_RATIO, 1 - minSize(split.second, axis) / usable)
    if (low <= high) return clamp(wanted, low, high)
  }
  return clamp(wanted, MIN_RATIO, MAX_RATIO)
}

// ── 저장 ─────────────────────────────────────────────────────────────────────

const tabIdOf = (tab) => (typeof tab === 'string' ? tab : tab && typeof tab.id === 'string' ? tab.id : null)

// 허용 목록 키만 쓴다 — 칸 객체가 url · 제목을 들고 있어도 id 만 남는다. 앱 칸은 이 창의 것이라 쓰지 않는다 — 그 칸만 든 pane 은 빈 pane 으로
// 적혀 읽을 때 접힌다(readNode)
function writeNode(node) {
  if (isPane(node)) {
    const tabs = Array.isArray(node.tabs) ? node.tabs.map(tabIdOf).filter((id) => id && !isAppTab(id)) : []
    const active = tabIdOf(node.active)
    return { kind: 'pane', id: node.id, tabs, active: isAppTab(active) ? null : active }
  }
  if (isSplit(node)) {
    const ratio = Number.isFinite(node.ratio) ? clamp(node.ratio, MIN_RATIO, MAX_RATIO) : HALF
    return { kind: 'split', id: node.id, dir: node.dir, ratio, first: writeNode(node.first), second: writeNode(node.second) }
  }
  return null
}

export function serializeLayout(layout) {
  return JSON.stringify({
    v: VERSION,
    root: writeNode(layout && layout.root),
    focused: layout && typeof layout.focused === 'string' ? layout.focused : null,
  })
}

// 읽은 노드를 걸러 새로 짓는다. 구조가 깨졌으면 BAD 를 던지고, 칸이 하나도 안 남은 pane 은 null(부모가 접는다)
function readNode(raw, depth, seen) {
  if (depth > MAX_DEPTH || !isPlain(raw)) throw BAD
  if (typeof raw.id !== 'string' || seen.ids.has(raw.id)) throw BAD
  if (raw.kind === 'pane') {
    if (!PANE_ID.test(raw.id) || !Array.isArray(raw.tabs)) throw BAD
    seen.ids.add(raw.id)
    const tabs = []
    for (const id of raw.tabs) {
      if (typeof id !== 'string' || (id !== NABLA && !WEB_TAB_ID.test(id))) throw BAD
      if (seen.tabs.has(id)) continue // 겹치는 칸은 DOM 순서로 먼저 나온 것만 둔다
      seen.tabs.add(id)
      tabs.push(id)
    }
    if (tabs.length === 0) return null
    // 못 쓰는 active 는 null 로 두었다가 Nabla 자리를 바로잡은 뒤(settle) 그 pane 의 첫 칸으로 채운다
    return { kind: 'pane', id: raw.id, tabs, active: typeof raw.active === 'string' && tabs.includes(raw.active) ? raw.active : null }
  }
  if (raw.kind === 'split') {
    if (!SPLIT_ID.test(raw.id) || (raw.dir !== 'row' && raw.dir !== 'column')) throw BAD
    if (typeof raw.ratio !== 'number' || !Number.isFinite(raw.ratio)) throw BAD
    seen.ids.add(raw.id)
    const first = readNode(raw.first, depth + 1, seen)
    const second = readNode(raw.second, depth + 1, seen)
    if (!first || !second) return first || second
    return { kind: 'split', id: raw.id, dir: raw.dir, ratio: clamp(raw.ratio, MIN_RATIO, MAX_RATIO), first, second }
  }
  throw BAD
}

function settle(node) {
  if (isSplit(node)) return { ...node, first: settle(node.first), second: settle(node.second) }
  return node.active === null ? { ...node, active: node.tabs[0] } : node
}

// localStorage 가 돌려준 글을 읽는다. 사람이나 다른 판이 고쳤을 수 있어 엄격히 거르되, 안전하게 고칠 수 있는 것만 고친다.
// Nabla 가 없으면 첫 pane 에 두고, Nabla pane 이 함께 든 칸(옛 판의 배치 - D660 전에는 웹 칸이 Nabla 곁에 섰다)은 셸 순서 그대로 Chat 옆 자리에
// 고르지 않은 채로 옮긴다 - 옛 판도 시작마다 그 pane 에서 Nabla 를 골랐다. opts.mint 는 그 자리를 쪼갤 때 새 노드 id 를 뽑는다(시험용)
export function parseLayout(text, opts) {
  if (typeof text !== 'string' || text.length === 0 || text.length > MAX_TEXT) return null
  try {
    const data = JSON.parse(text)
    if (!isPlain(data) || data.v !== VERSION) return null
    let root = readNode(data.root, 1, { ids: new Set(), tabs: new Set() })
    if (!root) return null
    const home = leaves(root).find((pane) => pane.tabs.includes(NABLA)) || firstLeaf(root)
    const guests = home.tabs.filter((id) => id !== NABLA)
    root = settle(replaceNode(root, home.id, { ...home, tabs: [NABLA], active: NABLA }))
    const all = leaves(root)
    if (all.length > MAX_PANES) return null
    const focused = typeof data.focused === 'string' && all.some((pane) => pane.id === data.focused) ? data.focused : home.id
    let layout = { root, focused }
    for (const id of guests) layout = besideNabla(layout, id, false, opts)
    return layout
  } catch {
    return null
  }
}

// ── 표시 ─────────────────────────────────────────────────────────────────────

// 칸 이름: 제목, 없으면 주소의 호스트, 그것도 없으면 'New browser tab'
export function webTabTitle(webTab) {
  if (webTab && webTab.title) return webTab.title
  try {
    return new URL(webTab && webTab.url).hostname || 'New browser tab'
  } catch {
    return 'New browser tab'
  }
}
