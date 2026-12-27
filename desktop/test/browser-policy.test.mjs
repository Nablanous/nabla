// 웹 탭의 판정(D188 · D189) — 주소 해석 · 이동 · 새 창 · 권한 · 키 · 사각형과 보이는 칸들의 자리(D196) · 탭 파일 · 프로필 자리와 DACL 판정.
// `node --test desktop/test/*.test.mjs`. electron · desktop/node_modules 없이 돈다. 반례는 PRD §7 BT1 의 목록을 싣는다.
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import path from 'node:path'
import { test } from 'node:test'

const require = createRequire(import.meta.url)
const policy = require('../src/browser/policy.js')
const { daclProblems } = require('../src/browser/profile.js')
const layout = require('../src/layout.js')

const APP = 'http://127.0.0.1:47218'
const ctx = { appOrigin: APP }

test('typed text becomes an https address, loopback becomes http, and nothing is searched', () => {
  const ok = (text, url) => assert.deepEqual(policy.parseAddress(text), { url }, text)
  ok('chatgpt.com', 'https://chatgpt.com/')
  ok('  chatgpt.com/c/1?x=2  ', 'https://chatgpt.com/c/1?x=2')
  ok('HTTPS://CHATGPT.COM', 'https://chatgpt.com/')
  ok('http://example.com', 'http://example.com/')
  ok('example.com:8080/x', 'https://example.com:8080/x')
  ok('localhost', 'http://localhost/')
  ok('localhost:3000/a', 'http://localhost:3000/a')
  ok('foo.localhost:5173', 'http://foo.localhost:5173/')
  ok('127.0.0.1:5173', 'http://127.0.0.1:5173/')
  ok('[::1]:3000', 'http://[::1]:3000/')
  ok('[0:0:0:0:0:0:0:1]:3000', 'http://[::1]:3000/')
  ok('한국.kr', 'https://xn--3e0b707e.kr/')                     // punycode 로 — 화면도 그대로 보인다
  ok('xn--3e0b707e.kr', 'https://xn--3e0b707e.kr/')
  ok('example.com.', 'https://example.com./')                    // 끝의 점은 그대로 둔다
  const err = (text, error) => assert.deepEqual(policy.parseAddress(text), { error }, text)
  err('', 'empty')
  err('   ', 'empty')
  err('nabla', 'address')                                        // 점 없는 낱말 — 검색이 아니라 거절이다(Q3)
  err('what is nabla', 'address')
  err('user@example.com', 'address')
  err('http//example.com', 'address')
  err('https://', 'address')
  err('example.com:99999', 'address')
  err('x'.repeat(policy.MAX_URL + 1), 'address')
  for (const text of ['javascript:alert(1)', 'JavaScript:alert(1)', 'file:///C:/Windows/win.ini', 'data:text/html,hi', 'about:blank',
    'mailto:a@b.c', 'chrome://settings', 'view-source:https://a.com', 'ftp://a.com']) err(text, 'scheme')
})

test('the app origin is refused in every spelling, in the top frame and in subframes', () => {
  for (const url of [
    'http://127.0.0.1:47218/', 'HTTP://127.0.0.1:47218/api/runs', 'http://localhost:47218/', 'http://LOCALHOST:47218/x',
    'http://localhost.:47218/', 'http://127.0.0.1.:47218/', 'http://[::1]:47218/', 'http://[0:0:0:0:0:0:0:1]:47218/',
    'http://[::ffff:127.0.0.1]:47218/', 'http://127.1:47218/', 'http://0x7f.0.0.1:47218/', 'http://2130706433:47218/',
    'http://127.000.000.001:047218/', 'http://127.9.9.9:47218/', 'http://foo.localhost:47218/', 'http://0.0.0.0:47218/',
    'https://127.0.0.1:47218/', 'http://127.0.0.1:47218/#nabla-token=x',
  ]) {
    assert.equal(policy.topLevelVerdict(url, ctx), 'app', url)
    assert.equal(policy.subframeVerdict(url, ctx), 'app', url)
    assert.equal(policy.isAppUrl(url, APP), true, url)
  }
  // 다른 포트의 루프백(사람이 띄운 개발 서버)은 연다 — 막는 것은 앱 출처뿐이다(PRD §6.8)
  for (const url of ['http://127.0.0.1:47219/', 'http://localhost:3000/', 'http://127.0.0.1/', 'http://[::1]:5173/']) {
    assert.equal(policy.topLevelVerdict(url, ctx), 'allow', url)
  }
  // 백엔드가 뜨기 전에는 앱이 없다
  assert.equal(policy.topLevelVerdict('http://127.0.0.1:47218/', { appOrigin: null }), 'allow')
})

// 채팅 엔진의 출처(D659) — 셸이 감독의 `engine.json` 에서 읽는 엔진의 출처도 앱 출처와 같은 'app' 이다. 웹 칸은 다른 세션이라 엔진을 열면 짝짓기
// 화면만 보이고, 엔진의 한 번 쓰는 주소가 탭 파일에 남는다. 엔진 출처를 모르면(관리 모드가 아니거나 엔진이 멈췄다) 그 포트는 보통 루프백이다.
const ENGINE = 'http://127.0.0.1:47222'
const both = { appOrigin: APP, engineOrigin: ENGINE }

test('the chat engine origin is refused like the app origin, in every spelling, frame and entry point', () => {
  for (const url of ['http://127.0.0.1:47222/', 'http://localhost:47222/#token=one-time', 'http://[::1]:47222/pair', 'http://127.1:47222/',
    'https://127.0.0.1:47222/', 'http://LOCALHOST.:47222/x']) {
    assert.equal(policy.topLevelVerdict(url, both), 'app', url)
    assert.equal(policy.subframeVerdict(url, both), 'app', url)
    assert.equal(policy.appLinkAction(url, both), 'ignore', url)               // 엔진 iframe 의 window.open · 엔진 프레임을 떠나는 이동
    assert.deepEqual(policy.windowOpenVerdict({ url, disposition: 'foreground-tab', ...both, active: true }), { action: 'deny', reason: 'app' })
    assert.equal(policy.isNablaUrl(url, both), true, url)
    assert.equal(policy.isAppUrl(url, APP), false, url)                       // 앱 출처의 판정은 그대로다
  }
  // 앱 출처는 그대로 막히고, 다른 루프백 포트는 연다
  assert.equal(policy.topLevelVerdict('http://127.0.0.1:47218/', both), 'app')
  assert.equal(policy.topLevelVerdict('http://127.0.0.1:47232/', both), 'allow')
  assert.equal(policy.appLinkAction('http://localhost:3000/', both), 'tab')
  // 엔진 출처를 모르면 그 포트는 막지 않는다
  assert.equal(policy.topLevelVerdict('http://127.0.0.1:47222/', ctx), 'allow')
  assert.equal(policy.topLevelVerdict('http://127.0.0.1:47222/', { ...ctx, engineOrigin: null }), 'allow')
  assert.equal(policy.sameLoopbackServer('http://localhost:47222/x', ENGINE), true)
  assert.equal(policy.sameLoopbackServer('http://example.com:47222/', ENGINE), false)
  assert.equal(policy.sameLoopbackServer('http://127.0.0.1:47222/', null), false)
})

test('a tab the engine address leaked into is dropped when the tab file is read', () => {
  const doc = { schema: 1, tabs: [{ id: ID(1), url: 'https://ok.example/', title: 'OK' }, { id: ID(2), url: 'http://127.0.0.1:47222/#token=x', title: '' }] }
  assert.deepEqual(policy.parseTabFile(JSON.stringify(doc), both), { tabs: [{ id: ID(1), url: 'https://ok.example/', title: 'OK' }], corrupt: false })
  assert.equal(policy.parseTabFile(JSON.stringify(doc), ctx).tabs.length, 2)
})

// Q1 (b)(2026-10-16, D191) — claude.ai · gemini.google.com 도 다른 사이트처럼 탭에 싣는다. 바깥 전용 목록은 비었고, 결정이 다시 채우면
// 쓰일 판정의 길(하위 이름 · 대소문자 · 끝의 점, 닮은 이름은 아님)은 목록을 넘겨 잰다.
const OUTSIDE = { ...ctx, outsideOnly: ['claude.ai', 'gemini.google.com'] }
const OUTSIDE_URLS = ['https://claude.ai/', 'https://CLAUDE.AI./login', 'https://x.claude.ai/', 'https://a.b.claude.ai/',
  'http://claude.ai/', 'https://claude.ai:443/new', 'https://gemini.google.com/app', 'https://GEMINI.google.com./']

test('claude.ai and gemini.google.com load in the tab like any other site (Q1 (b)); nothing is outside-only', () => {
  assert.deepEqual([...policy.OUTSIDE_ONLY], [])
  for (const url of OUTSIDE_URLS) {
    assert.equal(policy.topLevelVerdict(url, ctx), 'allow', url)
    assert.equal(policy.subframeVerdict(url, ctx), 'allow', url)
    assert.equal(policy.isOutsideOnlyHost(new URL(url).hostname), false, url)
  }
})

test('an outside-only list, when a decision fills it, matches subdomains, case and a trailing dot, but not look-alikes', () => {
  for (const url of OUTSIDE_URLS) {
    assert.equal(policy.topLevelVerdict(url, OUTSIDE), 'outside', url)
    assert.equal(policy.subframeVerdict(url, OUTSIDE), 'outside', url)
  }
  for (const url of ['https://claude.ai.evil.com/', 'https://notclaude.ai/', 'https://xn--laude-0ye.ai/', 'https://сlaude.ai/',
    'https://google.com/', 'https://accounts.google.com/', 'https://ai.google.dev/', 'https://chatgpt.com/']) {
    assert.equal(policy.topLevelVerdict(url, OUTSIDE), 'allow', url)
  }
  assert.deepEqual(policy.windowOpenVerdict({ url: 'https://claude.ai/', disposition: 'foreground-tab', appOrigin: APP, active: true,
    outsideOnly: OUTSIDE.outsideOnly }), { action: 'deny', reason: 'outside' })
  const file = JSON.stringify({ schema: 1, tabs: [{ id: `bt_${'1'.padStart(16, '0')}`, url: 'https://x.claude.ai/', title: 'outside' }] })
  assert.deepEqual(policy.parseTabFile(file, OUTSIDE), { tabs: [], corrupt: false })
})

test('only https and http open at the top; web pages keep their about, data and blob frames', () => {
  for (const url of ['javascript:alert(1)', 'file:///C:/x', 'data:text/html,hi', 'blob:https://a.com/1', 'about:blank', 'chrome://gpu',
    'devtools://devtools/x', 'view-source:https://a.com', 'not a url']) {
    assert.equal(policy.topLevelVerdict(url, ctx), 'scheme', url)
  }
  for (const url of ['mailto:a@b.c', 'tel:123', 'zoommtg://zoom.us/join', 'ms-word:ofe|u|https://a.com/x.docx', 'slack://open']) {
    assert.equal(policy.topLevelVerdict(url, ctx), 'external', url)
  }
  for (const url of ['about:blank', 'about:srcdoc', 'data:text/html,hi', 'blob:https://a.com/1', 'javascript:void(0)', 'https://a.com/']) {
    assert.equal(policy.subframeVerdict(url, ctx), 'allow', url)
  }
  for (const url of ['file:///C:/x', 'chrome://gpu', 'devtools://devtools/x']) assert.equal(policy.subframeVerdict(url, ctx), 'scheme', url)
})

test('new windows: tabs and small pop-ups from the visible, focused tab only; nothing to the app or outside hosts', () => {
  const open = (over) => policy.windowOpenVerdict({ url: 'https://a.com/', disposition: 'foreground-tab', appOrigin: APP, active: true, ...over })
  assert.deepEqual(open({}), { action: 'tab', background: false })
  assert.deepEqual(open({ disposition: 'background-tab' }), { action: 'tab', background: true })
  assert.deepEqual(open({ disposition: 'default' }), { action: 'tab', background: false })
  assert.deepEqual(open({ disposition: 'other' }), { action: 'tab', background: false })
  assert.deepEqual(open({ disposition: 'new-window' }), { action: 'popup' })
  assert.deepEqual(open({ disposition: 'new-window', url: 'about:blank' }), { action: 'popup' })    // 빈 창을 연 뒤 주소를 넣는 로그인
  assert.deepEqual(open({ disposition: 'new-window', fromPopup: true }), { action: 'tab', background: false })  // 자식 창은 하나
  assert.deepEqual(open({ active: false }), { action: 'deny', reason: 'popup' })
  assert.deepEqual(open({ disposition: 'new-window', active: false }), { action: 'deny', reason: 'popup' })
  assert.deepEqual(open({ url: 'http://localhost:47218/' }), { action: 'deny', reason: 'app' })
  assert.deepEqual(open({ url: 'https://claude.ai/' }), { action: 'tab', background: false })            // Q1 (b) — 다른 사이트처럼
  assert.deepEqual(open({ url: 'file:///C:/x' }), { action: 'deny', reason: 'scheme' })
  assert.deepEqual(open({ url: 'mailto:a@b.c' }), { action: 'deny', reason: 'external' })
})

test('pop-up windows take the size the page asked for, inside a small range', () => {
  assert.deepEqual(policy.popupSize('width=500,height=600'), { width: 500, height: 600 })
  assert.deepEqual(policy.popupSize(' WIDTH = 480 , height=700,left=-9999,top=99999'), { width: 480, height: 700 })
  assert.deepEqual(policy.popupSize('width=10,height=99999'), { width: policy.POPUP_MIN.width, height: policy.POPUP_MAX.height })
  assert.deepEqual(policy.popupSize(''), { width: 520, height: 640 })
  assert.deepEqual(policy.popupSize('width=abc'), { width: 520, height: 640 })
})

test('permissions: only a clipboard write from the visible, focused tab', () => {
  assert.equal(policy.permissionVerdict('clipboard-sanitized-write', { active: true }), true)
  assert.equal(policy.permissionVerdict('clipboard-sanitized-write', { active: false }), false)
  for (const p of ['media', 'notifications', 'geolocation', 'display-capture', 'clipboard-read', 'openExternal', 'hid', 'usb', 'serial',
    'midi', 'midiSysex', 'fileSystem', 'window-management', 'local-fonts', 'idle-detection', 'keyboardLock', 'pointerLock',
    'storage-access', 'top-level-storage-access', 'local-network-access', 'loopback-network', 'local-network', 'fullscreen',
    'speaker-selection', 'mediaKeySystem', 'unknown', 'deprecated-sync-clipboard-read', 'a-permission-chromium-adds-later']) {
    assert.equal(policy.permissionVerdict(p, { active: true }), false, p)
  }
})

test('the page key table: only the listed keys, and only on key down', () => {
  const down = (key, mods = {}) => ({ type: 'keyDown', key, control: false, meta: false, alt: false, shift: false, isAutoRepeat: false, ...mods })
  const win = { platform: 'win32' }
  const cases = [
    [down('l', { control: true }), 'focus-address'], [down('L', { control: true }), 'focus-address'],
    [down('r', { control: true }), 'reload'], [down('F5'), 'reload'],
    [down('R', { control: true, shift: true }), 'reload-hard'], [down('F5', { shift: true }), 'reload-hard'], [down('F5', { control: true }), 'reload-hard'],
    [down('ArrowLeft', { alt: true }), 'back'], [down('ArrowRight', { alt: true }), 'forward'],
    [down('w', { control: true }), 'close'], [down('t', { control: true }), 'new-tab'],
    [down('=', { control: true }), 'zoom-in'], [down('+', { control: true, shift: true }), 'zoom-in'],
    [down('-', { control: true }), 'zoom-out'], [down('_', { control: true, shift: true }), 'zoom-out'], [down('0', { control: true }), 'zoom-reset'],
    [down('F11'), 'fullscreen'],
  ]
  for (const [input, want] of cases) assert.equal(policy.pageKeyAction(input, win), want, JSON.stringify(input))
  for (const input of [down('c', { control: true }), down('v', { control: true }), down('k', { control: true }), down('Tab', { control: true }),
    down('w', { control: true, shift: true }), down('t', { control: true, shift: true }), down('ArrowLeft'), down('Backspace'),
    down('ArrowLeft', { alt: true, shift: true }), down('l', { control: true, alt: true }), down('l', { meta: true }), down('F12'),
    { ...down('w', { control: true }), isAutoRepeat: true }, { ...down('t', { control: true }), isAutoRepeat: true },
    { ...down('r', { control: true }), type: 'keyUp' }, null]) {
    assert.equal(policy.pageKeyAction(input, win), null, JSON.stringify(input))
  }
  assert.equal(policy.pageKeyAction(down('F12'), { platform: 'win32', dev: true }), 'devtools')     // 개발 실행만
  assert.equal(policy.pageKeyAction(down('l', { meta: true }), { platform: 'darwin' }), 'focus-address')
  assert.equal(policy.pageKeyAction(down('l', { control: true }), { platform: 'darwin' }), null)
})

test('the view rectangle: CSS px times the app zoom, rounded at the edges, never negative', () => {
  assert.deepEqual(policy.toViewBounds({ x: 10, y: 20, width: 300, height: 200 }, 1), { x: 10, y: 20, width: 300, height: 200 })
  assert.deepEqual(policy.toViewBounds({ x: 10, y: 20, width: 300, height: 200 }, 1.25), { x: 13, y: 25, width: 375, height: 250 })
  assert.deepEqual(policy.toViewBounds({ x: 0.4, y: 0.6, width: 10.2, height: 10.2 }, 1), { x: 0, y: 1, width: 11, height: 10 })
  assert.deepEqual(policy.toViewBounds({ x: -50, y: -5, width: 100, height: -3 }, 1), { x: 0, y: 0, width: 50, height: 0 })
  assert.deepEqual(policy.toViewBounds({ x: 1, y: 1, width: 1, height: 1 }, Number.NaN), { x: 1, y: 1, width: 1, height: 1 })
  for (const bad of [null, {}, { x: '1', y: 1, width: 1, height: 1 }, { x: 1, y: 1, width: Infinity, height: 1 }, { x: 1, y: 1, width: 1 }]) {
    assert.equal(policy.toViewBounds(bad, 1), null, JSON.stringify(bad))
  }
})

const ID = (n) => `bt_${String(n).padStart(16, '0')}`

// D196 — 화면이 구획마다 고른 웹 칸을 한꺼번에 보인다. `browser:views` 는 보이는 칸들의 자리를 통째로 보내고, 셸은 한 줄이라도 틀리면 통째로
// 거절한다(반쪽만 받아 일부 칸이 옛 자리에 남지 않게). 닫은 뒤에 고를 칸은 이제 화면이 구획마다 정하므로 셸에는 그 판정이 없다.
test('the visible views: a Map of tab id to DIP rectangle, converted one by one exactly like a single rectangle', () => {
  const A = ID(1)
  const B = ID(2)
  const rows = [{ id: A, x: 10, y: 20, width: 300, height: 200 }, { id: B, x: 310.4, y: 20, width: 300.2, height: 200 }]
  const views = policy.parseViews(rows, 1.25)
  assert.ok(views instanceof Map)
  assert.deepEqual([...views.keys()], [A, B], '화면이 보낸 순서 그대로')
  for (const row of rows) assert.deepEqual(views.get(row.id), policy.toViewBounds(row, 1.25), row.id)
  assert.deepEqual(views.get(A), { x: 13, y: 25, width: 375, height: 250 })
  assert.deepEqual(views.get(B), { x: 388, y: 25, width: 375, height: 250 })
  assert.deepEqual(Object.keys(views.get(A)).sort(), ['height', 'width', 'x', 'y'], '자리만 남는다 — 줄의 다른 칸은 버린다')
  // 이웃한 구획이 한 가장자리를 나누면 반올림해도 틈도 겹침도 없다(가장자리마다 같은 식으로 반올림한다)
  const side = policy.parseViews([{ id: A, x: 0, y: 0, width: 100.4, height: 50 }, { id: B, x: 100.4, y: 0, width: 99.6, height: 50 }], 1)
  assert.equal(side.get(A).x + side.get(A).width, side.get(B).x)
  assert.equal(side.get(B).x + side.get(B).width, 200)
  // 음수는 0 으로 잘리고, 알 수 없는 확대 비율은 1 로 본다 — 낱개의 변환과 같은 규칙이다
  assert.deepEqual(policy.parseViews([{ id: A, x: -50, y: -5, width: 100, height: -3 }], 1).get(A), { x: 0, y: 0, width: 50, height: 0 })
  assert.deepEqual(policy.parseViews(rows, Number.NaN).get(A), policy.parseViews(rows, 1).get(A))
  assert.deepEqual(policy.parseViews([{ id: A, x: 0, y: 0, width: 0, height: 0 }], 1).get(A), { x: 0, y: 0, width: 0, height: 0 })     // 접힌 구획
})

test('the visible views: an empty list shows nothing, and anything unclean is refused whole', () => {
  const good = { id: ID(1), x: 0, y: 0, width: 10, height: 10 }
  const refused = (rows, why) => assert.equal(policy.parseViews(rows, 1), null, why)
  const empty = policy.parseViews([], 1)
  assert.ok(empty instanceof Map && empty.size === 0, '빈 목록은 빈 Map — 모든 뷰가 숨는다')
  assert.ok(policy.parseViews([good], 1) instanceof Map)
  // 배열이 아니다
  for (const bad of [null, undefined, {}, 'x', 7, new Map(), { length: 1, 0: good }]) refused(bad, `not an array: ${String(bad)}`)
  // 상한 — 16 은 받고 17 은 거절한다
  const many = (n) => Array.from({ length: n }, (_, i) => ({ ...good, id: ID(i + 1) }))
  assert.equal(policy.MAX_VIEWS, 16)
  assert.equal(policy.parseViews(many(policy.MAX_VIEWS), 1).size, policy.MAX_VIEWS)
  refused(many(policy.MAX_VIEWS + 1), 'too many views')
  // 줄이 객체가 아니다
  for (const bad of [null, undefined, 7, 'x', true, [], [good]]) refused([good, bad], `row is not an object: ${JSON.stringify(bad)}`)
  // 칸 id 가 아니다 — 문자열 모양이 틀렸거나 없다
  for (const id of ['bt_x', 'nabla', 'BT_0000000000000002', 'bt_000000000000000G', ' bt_0000000000000002', 'bt_../../x', '', null, undefined, 7]) {
    refused([good, { ...good, id }], `bad id: ${String(id)}`)
  }
  refused([{ x: 0, y: 0, width: 1, height: 1 }], 'a row without an id')
  // 같은 id 가 되풀이된다
  refused([good, { ...good }], 'the same id twice')
  refused([good, { ...good, id: ID(2) }, { ...good, y: 5 }], 'the same id again later')
  // 자리를 못 읽는다 — 문자열 · NaN · 무한대 · 빠진 칸
  for (const rect of [{ x: '1', y: 0, width: 10, height: 10 }, { x: 0, y: 0, width: Number.NaN, height: 10 }, { x: 0, y: 0, width: 10, height: Infinity },
    { x: 0, y: 0, width: 10 }, { y: 0, width: 10, height: 10 }, { x: null, y: 0, width: 10, height: 10 }, {}]) {
    refused([good, { id: ID(2), ...rect }], `bad rectangle: ${JSON.stringify(rect)}`)
  }
  // 한 줄이 틀리면 앞의 좋은 줄도 받지 않는다 — 반쪽짜리 자리가 셸에 남지 않는다
  refused([good, { ...good, id: ID(2), width: 'wide' }], 'one bad row poisons the list')
})

test('the shell keeps no selected tab, so nothing here picks a neighbour after a close', () => {
  assert.equal('selectAfterClose' in policy, false)
  assert.equal(typeof policy.parseViews, 'function')
})

test('the tab file keeps address, title and order only, and comes back the same', () => {
  const tabs = [{ id: ID(1), url: 'https://chatgpt.com/c/1', title: 'ChatGPT', view: {}, state: 'live' },
    { id: ID(2), url: 'https://docs.python.org/3/', title: 'x'.repeat(500) }]
  const text = policy.serializeTabFile(tabs)
  assert.ok(text.endsWith('}\n') && !text.includes('\r'), 'LF 한 줄')
  assert.deepEqual(JSON.parse(text), { schema: 1, tabs: [{ id: ID(1), url: 'https://chatgpt.com/c/1', title: 'ChatGPT' },
    { id: ID(2), url: 'https://docs.python.org/3/', title: 'x'.repeat(policy.MAX_TITLE) }] })
  assert.deepEqual(policy.parseTabFile(text, ctx), { tabs: JSON.parse(text).tabs, corrupt: false })
})

test('a tab file is checked when read: bad rows drop, a broken file reads as empty and is marked corrupt', () => {
  const doc = {
    schema: 1,
    tabs: [
      { id: ID(1), url: 'https://ok.example/', title: 'OK' },
      { id: ID(1), url: 'https://dup.example/', title: 'duplicate id' },
      { id: 'tab-1', url: 'https://bad-id.example/', title: '' },
      { id: ID(3), url: 'http://localhost:47218/', title: 'the app' },
      { id: ID(4), url: 'https://x.claude.ai/', title: 'Claude' },                // Q1 (b) — 남는다
      { id: ID(5), url: 'file:///C:/secret.txt', title: 'file' },
      { id: ID(6), url: `https://long.example/${'a'.repeat(policy.MAX_URL)}`, title: 'too long' },
      { id: ID(7), url: 42, title: 'not a string' },
      { id: ID(8), url: 'http://plain.example/', title: 7 },
      null,
    ],
  }
  assert.deepEqual(policy.parseTabFile(JSON.stringify(doc), ctx), {
    tabs: [{ id: ID(1), url: 'https://ok.example/', title: 'OK' }, { id: ID(4), url: 'https://x.claude.ai/', title: 'Claude' },
      { id: ID(8), url: 'http://plain.example/', title: '' }],
    corrupt: false,
  })
  for (const broken of ['', '{', 'null', '[]', '"x"', '{"schema": 2, "tabs": []}', '{"schema": 1}', '{"schema": 1, "tabs": {}}',
    ' '.repeat(4 * 1024 * 1024 + 1)]) {
    assert.deepEqual(policy.parseTabFile(broken, ctx), { tabs: [], corrupt: true }, broken.slice(0, 30))
  }
  assert.deepEqual(policy.parseTabFile(undefined, ctx), { tabs: [], corrupt: true })
  assert.equal(policy.isTabId('bt_3f2a9c0d1e4b5a67'), true)
  for (const bad of ['bt_3F2A9C0D1E4B5A67', 'bt_3f2a', 'bt_../../x', ' bt_3f2a9c0d1e4b5a67', null, 7]) assert.equal(policy.isTabId(bad), false, String(bad))
})

test('the browser profile is a sibling of the data root, per identity, never inside it', () => {
  const saved = process.env.LOCALAPPDATA
  process.env.LOCALAPPDATA = path.join(path.sep, 'Users', 'someone', 'AppData', 'Local')
  try {
    for (const id of [layout.DEV, { dataFolder: 'Nabla' }, { dataFolder: 'Nabla Test' }]) {
      const root = layout.dataRoot(id)
      const profile = layout.browserProfile(id)
      assert.equal(path.dirname(profile), path.dirname(root), id.dataFolder)
      assert.equal(path.basename(profile), 'browser')
      const rel = path.relative(root, profile)
      assert.ok(rel.startsWith('..') && !path.isAbsolute(rel), `${profile} must not be inside ${root}`)
      assert.ok(profile.includes(id.dataFolder))
    }
    assert.notEqual(layout.browserProfile({ dataFolder: 'Nabla' }), layout.browserProfile({ dataFolder: 'Nabla Test' }))
  } finally {
    if (saved === undefined) delete process.env.LOCALAPPDATA
    else process.env.LOCALAPPDATA = saved
  }
})

test('the profile DACL check: protected, no inherited entries, only this account, SYSTEM and Administrators', () => {
  const me = 'S-1-5-21-1-2-3-1001'
  assert.deepEqual(daclProblems(`D:PAI(A;OICI;FA;;;BA)(A;OICI;FA;;;SY)(A;OICI;FA;;;${me})`, me), [])
  assert.deepEqual(daclProblems(`D:P(A;OICI;FA;;;S-1-5-32-544)(A;OICI;FA;;;S-1-5-18)(A;OICI;FA;;;${me})`, me), [])
  assert.deepEqual(daclProblems(`D:P(A;OICI;FA;;;${me})(D;OICI;FA;;;WD)`, me), [])           // 거절 ACE 는 좁히는 쪽이다
  assert.deepEqual(daclProblems(`D:AI(A;OICIID;FA;;;SY)(A;OICIID;FA;;;${me})`, me), ['inherits', 'inherited-ace'])
  // 이 기계의 %LOCALAPPDATA% 가 물려주는 꼴(2026-10-16) — 다른 로컬 계정의 읽기
  assert.deepEqual(daclProblems(`D:AI(A;OICIID;0x1200a9;;;S-1-5-21-9-9-9-1003)(A;OICIID;FA;;;SY)(A;OICIID;FA;;;${me})`, me),
    ['inherits', 'inherited-ace', 'foreign:S-1-5-21-9-9-9-1003'])
  assert.deepEqual(daclProblems(`D:PAI(A;OICI;FR;;;WD)(A;OICI;FA;;;${me})`, me), ['foreign:WD'])
  assert.deepEqual(daclProblems(`D:PAI(A;OICI;FA;;;S-1-5-21-1-2-3-1002)`, me), ['foreign:S-1-5-21-1-2-3-1002'])
  for (const bad of ['', null, 'O:BAG:SY', 'garbage']) assert.deepEqual(daclProblems(bad, me), ['unreadable'], String(bad))
  assert.deepEqual(daclProblems(`D:P(A;OICI;FA;;;${me})`, null), ['unreadable'])
})

// ---- BT3(D192) — 마이크 · 카메라 묻기 · 페이지의 대화상자 · 내려받기 표시 · 설정 파일

test('media is asked of a person only from the visible, focused tab; pop-up windows and everything else are refused', () => {
  assert.equal(policy.permissionRequestAction('media', { active: true }), 'ask')
  assert.equal(policy.permissionRequestAction('media', { active: false }), 'deny')
  assert.equal(policy.permissionRequestAction('media', { active: true, child: true }), 'deny')     // 자식 창에는 물을 도구 줄이 없다
  assert.equal(policy.permissionRequestAction('clipboard-sanitized-write', { active: true }), 'allow')
  assert.equal(policy.permissionRequestAction('clipboard-sanitized-write', { active: false }), 'deny')
  for (const p of ['notifications', 'geolocation', 'display-capture', 'clipboard-read', 'openExternal', 'local-network-access',
    'loopback-network', 'local-network', 'fullscreen', 'unknown']) {
    assert.equal(policy.permissionRequestAction(p, { active: true }), 'deny', p)
  }
  // 확인 처리기(동기)는 media 를 늘 거짓으로 본다 — 허락은 그 요청 한 번뿐이다(Q5 (a))
  assert.equal(policy.permissionVerdict('media', { active: true }), false)
  assert.equal(policy.PROMPT_TIMEOUT_MS, 60_000)
  assert.equal(policy.MAX_PROMPTS_PER_TAB, 3)
})

test('the permission bar names the devices and the requesting host as the address bar shows it', () => {
  assert.deepEqual(policy.mediaDevices(['audio']), ['microphone'])
  assert.deepEqual(policy.mediaDevices(['video']), ['camera'])
  assert.deepEqual(policy.mediaDevices(['audio', 'video']), ['camera', 'microphone'])
  for (const bad of [[], null, undefined, ['audio', 'screen'], 'audio']) assert.equal(policy.mediaDevices(bad), null, JSON.stringify(bad))
  assert.equal(policy.promptHost('https://chatgpt.com'), 'chatgpt.com')
  assert.equal(policy.promptHost('https://CHATGPT.com./c/1'), 'chatgpt.com')
  assert.equal(policy.promptHost('https://한국.kr/'), 'xn--3e0b707e.kr')                // punycode 그대로 — 닮은 글자에 속지 않게
  assert.equal(policy.promptHost('http://127.0.0.1:5173/x'), '127.0.0.1')
  for (const bad of ['null', '', 'data:text/html,x', 'file:///C:/x', 'about:blank', undefined]) assert.equal(policy.promptHost(bad), null, String(bad))
  assert.equal(policy.isPromptId('bp_0123456789abcdef'), true)
  for (const bad of ['bp_0123', 'bt_0123456789abcdef', 'bp_0123456789ABCDEF', null]) assert.equal(policy.isPromptId(bad), false, String(bad))
})

test('page dialogs: the second one from an origin offers to stop more, a blocked origin shows none, text is capped', () => {
  const counts = new Map()
  assert.deepEqual(policy.dialogGate(counts, 'https://a.example'), { show: true, blockable: false })
  assert.deepEqual(policy.dialogGate(counts, 'https://a.example'), { show: true, blockable: true })
  assert.deepEqual(policy.dialogGate(counts, 'https://b.example'), { show: true, blockable: false })   // 출처마다 따로 센다
  counts.set('https://a.example', -1)                                                                   // 사람이 막았다
  assert.deepEqual(policy.dialogGate(counts, 'https://a.example'), { show: false })
  assert.equal(counts.get('https://a.example'), -1)
  assert.deepEqual([...policy.DIALOG_TYPES], ['alert', 'confirm', 'prompt'])
  assert.equal(policy.dialogText('x'.repeat(policy.MAX_DIALOG_TEXT + 50)).length, policy.MAX_DIALOG_TEXT)
  assert.equal(policy.dialogText('y'.repeat(9000), policy.MAX_PROMPT_TEXT).length, policy.MAX_PROMPT_TEXT)
  assert.equal(policy.dialogText(undefined), '')
  assert.equal(policy.dialogText({ toString: () => 'not text' }), '')
  assert.equal(policy.MAX_DIALOGS_PER_TAB, 3)
  assert.equal(policy.isDialogId('bg_0123456789abcdef'), true)
  for (const bad of ['bg_01', 'bp_0123456789abcdef', null, 7]) assert.equal(policy.isDialogId(bad), false, String(bad))
})

test('downloads: names are a capped last path part, the list keeps every running item and drops the oldest finished', () => {
  assert.equal(policy.downloadName('report.pdf'), 'report.pdf')
  assert.equal(policy.downloadName('C:\\Users\\me\\Downloads\\report.pdf'), 'report.pdf')
  assert.equal(policy.downloadName('../../etc/passwd'), 'passwd')
  assert.equal(policy.downloadName('a\u0000b\u001f.txt'), 'ab.txt')
  assert.equal(policy.downloadName(''), 'download')
  assert.equal(policy.downloadName(null), 'download')
  assert.equal(policy.downloadName('n'.repeat(500)).length, 200)
  const row = (id, state) => ({ id, state })
  const rows = [row('new', 'progressing'), row('done1', 'completed'), row('run', 'progressing'), row('done2', 'failed'), row('old', 'cancelled')]
  assert.deepEqual(policy.capDownloads(rows, 3).map((r) => r.id), ['new', 'done1', 'run'])
  assert.deepEqual(policy.capDownloads([row('a', 'progressing'), row('b', 'progressing'), row('c', 'progressing')], 2).map((r) => r.id),
    ['a', 'b', 'c'])                                                                                   // 받는 중인 것은 버리지 않는다
  assert.equal(policy.capDownloads(rows).length, rows.length)
  assert.equal(policy.MAX_DOWNLOADS, 20)
  assert.equal(policy.isDownloadId('bd_0123456789abcdef'), true)
  for (const bad of ['bd_xyz', 'bt_0123456789abcdef', undefined]) assert.equal(policy.isDownloadId(bad), false, String(bad))
})

test('downloads: only from the visible, focused page, or from an address a person just opened from Nabla while no other page has the keys', () => {
  const take = (over) => policy.downloadVerdict({ active: false, asked: false, shown: true, otherPageFocused: false, ...over })
  assert.equal(take({ active: true }), true)                                        // 페이지 안의 링크 · 단추
  assert.equal(take({ active: true, otherPageFocused: true }), true)                // active 가 곧 이 페이지의 키다
  // D196 — 보이기만 하는 pane: 사람은 채팅(앱 문서)이나 다른 pane 의 페이지에 쓰고 있다. 페이지가 스스로 시작한 것은 받지 않는다
  assert.equal(take({}), false)
  assert.equal(take({ otherPageFocused: true }), false)
  // 주소 칸에 친 파일 주소 · Nabla 의 링크 · Open — 키는 앱 문서에 있다
  assert.equal(take({ asked: true }), true)
  assert.equal(take({ asked: true, otherPageFocused: true }), false)               // 그사이 다른 pane 의 페이지로 갔다
  assert.equal(take({ asked: true, shown: false }), false)                         // 숨은 칸은 어느 쪽으로도 받지 않는다
  assert.equal(take({ active: false, shown: false }), false)
  assert.equal(policy.downloadVerdict(), false)
  for (const truthy of [1, 'yes', {}]) {
    assert.equal(take({ active: truthy }), false, `active ${JSON.stringify(truthy)}`)   // 참 값만 — 꼴이 틀리면 받지 않는다
    assert.equal(take({ asked: truthy }), false, `asked ${JSON.stringify(truthy)}`)
  }
})

test('the settings file restores tabs unless a person turned it off; anything unreadable reads as the default', () => {
  assert.deepEqual(policy.DEFAULT_SETTINGS, { restoreTabs: true })
  assert.deepEqual(policy.parseSettings('{"schema": 1, "restoreTabs": false}'), { restoreTabs: false })
  assert.deepEqual(policy.parseSettings('{"schema": 1, "restoreTabs": true}'), { restoreTabs: true })
  for (const text of ['', '{', 'null', '[]', '{"schema": 2, "restoreTabs": false}', '{"schema": 1, "restoreTabs": "no"}', undefined]) {
    assert.deepEqual(policy.parseSettings(text), { restoreTabs: true }, String(text))
  }
  const text = policy.serializeSettings({ restoreTabs: false })
  assert.ok(text.endsWith('}\n') && !text.includes('\r'), 'LF 한 줄')
  assert.deepEqual(JSON.parse(text), { schema: 1, restoreTabs: false })
  assert.deepEqual(policy.parseSettings(text), { restoreTabs: false })
})

// D193 — 앱 문서(Nabla 화면)의 링크 · 새 창은 시스템 브라우저가 아니라 웹 칸이다. 앱 출처 · http(s) 밖 주소는 어디로도 열지 않는다.
test('links and new windows from the Nabla window open as web tabs, never in the system browser', () => {
  for (const url of ['https://chatgpt.com/', 'http://localhost:3000/', 'https://claude.ai/new', 'https://learn.microsoft.com/windows/wsl/install',
    'http://127.0.0.1:47219/', 'https://example.com/a?b=c#d']) {
    assert.equal(policy.appLinkAction(url, ctx), 'tab', url)
  }
  for (const url of ['http://127.0.0.1:47218/', 'http://localhost:47218/api/runs', 'mailto:a@b.c', 'javascript:alert(1)', 'file:///C:/x',
    'zoommtg://zoom.us/join', 'not a url', '', `https://long.example/${'a'.repeat(policy.MAX_URL)}`, null, undefined, 42]) {
    assert.equal(policy.appLinkAction(url, ctx), 'ignore', String(url).slice(0, 40))
  }
  // 바깥 전용 목록이 차면 그 호스트도 칸을 만들고 칸이 덮개를 쓴다(시스템 브라우저로 보내지 않는다)
  assert.equal(policy.appLinkAction('https://x.claude.ai/', OUTSIDE), 'tab')
})

// D214 — 웹 내용의 UA. 가운데 토큰(앱 이름은 판마다 다르다 · `Electron/…`)을 걷고 Chrome 판은 `<major>.0.0.0` 으로 줄인다.
const WINDOWS = 'Windows NT 10.0; Win64; x64'
const uaOf = (platform, middle) => `Mozilla/5.0 (${platform}) AppleWebKit/537.36 (KHTML, like Gecko) ${middle} Safari/537.36`
const CLEAN_UA = uaOf(WINDOWS, 'Chrome/150.0.0.0')

// 올바른 꼴의 입력은 결과에 앱 이름도 Electron 도 남지 않아야 한다
function webUa(ua) {
  const out = policy.webUserAgent(ua)
  assert.doesNotMatch(out, /electron|nabla/i, ua)
  return out
}

test('the web user agent drops the app token and Electron and reduces Chrome to its major version', () => {
  for (const app of ['NablaDev/0.2.0', 'Nabla/0.3.1', 'NablaTest/0.0.2103', 'dev-nabla/0.2.0', 'nabla/1.0.0']) {
    assert.equal(webUa(`Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) ${app} Chrome/150.0.7871.250 Electron/43.7.7 Safari/537.36`),
      CLEAN_UA, app)
  }
  // 개발 실행에서 잰 Electron 43.7.7 의 기본값 그대로(앱 이름 "Nabla Dev")
  assert.equal(webUa('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) NablaDev/0.2.0 Chrome/150.0.7871.250 Electron/43.7.7 Safari/537.36'),
    CLEAN_UA)
  // 앱 이름이 Electron 인 실행 — 앱 토큰이 없다
  assert.equal(webUa('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0.7871.250 Electron/43.7.7 Safari/537.36'), CLEAN_UA)
  // 점이 덜 붙은 Chrome 판도 <major>.0.0.0 으로 맞춘다
  assert.equal(webUa(uaOf(WINDOWS, 'Nabla/0.3.1 Chrome/150 Electron/43.7.7')), CLEAN_UA)
  assert.equal(webUa(uaOf(WINDOWS, 'Chrome/151.0.1.2.3')), uaOf(WINDOWS, 'Chrome/151.0.0.0'))
})

test('the web user agent keeps the platform part of every system as it is', () => {
  for (const platform of [WINDOWS, 'Macintosh; Intel Mac OS X 10_15_7', 'X11; Linux x86_64']) {
    assert.equal(webUa(uaOf(platform, 'Nabla/0.3.1 Chrome/150.0.7871.250 Electron/43.7.7')), uaOf(platform, 'Chrome/150.0.0.0'), platform)
  }
})

test('the web user agent drops unknown tokens anywhere in the middle and keeps only the one Chrome token', () => {
  assert.equal(webUa(uaOf(WINDOWS, 'Foo/1 Chrome/150.0.1.2 Bar/2.0')), CLEAN_UA)
  assert.equal(webUa(uaOf(WINDOWS, 'Chrome/150.0.7871.250 Foo/1 Bar')), CLEAN_UA)
  assert.equal(webUa(uaOf(WINDOWS, 'Foo Bar/2 Chrome/150 Baz/3 Qux')), CLEAN_UA)
  // Chrome 처럼 보이는 다른 이름은 Chrome 토큰이 아니라 그냥 버려지는 토큰이다
  assert.equal(webUa(uaOf(WINDOWS, 'HeadlessChrome/149.0.0.0 Chrome/150.0.7871.250')), CLEAN_UA)
})

test('the web user agent is idempotent: a clean one maps to itself and twice equals once', () => {
  assert.equal(webUa(CLEAN_UA), CLEAN_UA)
  for (const ua of [uaOf(WINDOWS, 'NablaDev/0.2.0 Chrome/150.0.7871.250 Electron/43.7.7'), uaOf(WINDOWS, 'Chrome/150.0.7871.250 Electron/43.7.7'),
    uaOf('Macintosh; Intel Mac OS X 10_15_7', 'Nabla/0.3.1 Chrome/150.0.7871.250 Electron/43.7.7'), uaOf('X11; Linux x86_64', 'Foo/1 Chrome/150.0.1.2 Bar/2.0'),
    // 맞출 수 없는 꼴도 두 번 부른 결과가 한 번과 같다(그대로 돌려주므로)
    'curl/8.4.0', uaOf(WINDOWS, 'Electron/43.7.7')]) {
    const once = policy.webUserAgent(ua)
    assert.equal(policy.webUserAgent(once), once, ua)
  }
})

test('the web user agent returns an unknown shape unchanged and reads missing input as empty', () => {
  for (const ua of [
    '', 'curl/8.4.0', 'not a user agent at all',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) Gecko/20100101 Firefox/140.0',
    uaOf(WINDOWS, 'NablaDev/0.2.0 Electron/43.7.7'),                                     // Chrome 토큰이 없다
    uaOf(WINDOWS, 'Chrome/150.0.7871.250 Chrome/149.0.0.0 Electron/43.7.7'),             // Chrome 토큰이 둘이다
    uaOf('Windows NT 10.0; (Win64); x64', 'Chrome/150.0.7871.250 Electron/43.7.7'),      // 플랫폼 칸 안에 괄호가 또 있다
    uaOf('Windows NT (10.0)', 'Chrome/150.0.7871.250 Electron/43.7.7'),
    uaOf('', 'Chrome/150.0.7871.250 Electron/43.7.7'),                                   // 빈 플랫폼 칸
    uaOf(WINDOWS, 'Chrome/abc Electron/43.7.7'),                                         // 버전이 숫자가 아니다
    uaOf(WINDOWS, 'HeadlessChrome/150.0.0.0'),                                           // Chrome 토큰이 아니다
    uaOf(WINDOWS, 'Chrome/150.0.7871.250  Electron/43.7.7'),                             // 토큰 사이가 한 칸이 아니다
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0.7871.250 Electron/43.7.7',   // Safari 꼬리가 없다
    'Mozilla/4.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0.7871.250 Safari/537.36',
    ` ${uaOf(WINDOWS, 'Chrome/150.0.7871.250')}`, `${uaOf(WINDOWS, 'Chrome/150.0.7871.250')}\n`,
  ]) {
    assert.equal(policy.webUserAgent(ua), ua, JSON.stringify(ua))
  }
  assert.equal(policy.webUserAgent(undefined), '')
  assert.equal(policy.webUserAgent(null), '')
})
