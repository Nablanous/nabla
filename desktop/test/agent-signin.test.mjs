// 앱 안 로그인 카드의 승인 페이지(D640) - 셸이 시스템 브라우저로 여는 벤더 승인 페이지의 허용 목록과 그 브리지. electron 없이 돈다(브리지는 가짜 ipcMain 으로 잰다).
// 이 출구가 있는 까닭은 데스크톱 창의 `window.open` 이 웹 칸이 되기 때문이다(D193): 그 길(`tabs.openFromApp`)은 주소를 탭 파일(`tabs.json`)에 적고 칸을 보이라고
// 화면에 알린다(화면은 Settings 를 닫는다). 아래 마지막 두 시험은 진짜 `browser/tabs.js`(electron · 프로필 준비만 가짜, 프로필은 진짜 임시 폴더)로 그 차이를 잰다 -
// 웹 칸 길은 승인 주소를 디스크에 남기고 알림을 보내며, 이 브리지는 탭 파일을 만들지도 알림을 보내지도 않는다.
// 같은 규칙의 서버 · 화면 판정과 표가 같은지는 `tests/surface/test_sign_in_card_logic.py` 가 한 입력 표로 잰다.
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import fs from 'node:fs'
import Module, { createRequire } from 'node:module'
import os from 'node:os'
import path from 'node:path'
import { after, test } from 'node:test'

const require = createRequire(import.meta.url)
const { CHANNELS, SIGN_IN_PAGES, signInPage, createAgentSignInBridge } = require('../src/agent-signin.js')

// 꾸민 값이다 - 실제 벤더 출력의 질의 값은 시험에 옮기지 않는다
const PAGE = 'https://claude.com/cai/oauth/authorize?code=true&client_id=SYNTHETIC-CLIENT&response_type=code'
  + '&redirect_uri=https%3A%2F%2Fplatform.claude.com%2Foauth%2Fcode%2Fcallback&code_challenge=SYNTHETIC-CHALLENGE'
  + '&code_challenge_method=S256&state=SYNTHETIC-STATE'
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-agent-signin-'))
after(() => fs.rmSync(TMP, { recursive: true, force: true }))

function bridge({ sender = true, open = async () => {} } = {}) {
  const handlers = new Map()
  const opened = []
  const warned = []
  createAgentSignInBridge({
    ipcMain: { handle: (name, fn) => handlers.set(name, fn) },
    isAppSender: () => sender,
    openExternal: async (url) => { opened.push(url); return open(url) },
    log: { warn: (...args) => warned.push(args) },
  })
  return { call: (payload) => handlers.get(CHANNELS.open)({}, payload), handlers, opened, warned }
}

test('the shell takes only the vendor sign-in pages, letter for letter', () => {
  for (const url of [PAGE, 'https://claude.ai/oauth/authorize?state=x', 'https://auth.openai.com/oauth/authorize?state=x',
    'https://auth.openai.com:443/oauth/authorize', 'https://auth.openai.com/codex/device', 'https://www.kimi.ai/code/authorize_device?user_code=WXYZ-2468',
    'https://www.kimi.com/code/authorize_device', 'https://github.com/login/device', 'https://auth.x.ai/oauth2/authorize?state=x',
    'HTTPS://Claude.COM/cai/oauth/authorize?x=1']) {
    assert.equal(signInPage(url), url, url)
  }
  for (const url of [
    PAGE.replace('https://', 'http://'), PAGE.replace('claude.com', 'claude.com.evil.example'), PAGE.replace('claude.com', 'login.claude.com'),
    PAGE.replace('claude.com', 'claude.com:8443'), PAGE.replace('claude.com', 'claude.com:'), PAGE.replace('claude.com', 'claude.com.'),
    PAGE.replace('https://', 'https://user:pw@'), PAGE.replace('https://', 'https://claude.com@'), PAGE.replace('claude.com', 'claude%2Ecom'),
    'https://claude.com/cai/x/../oauth/authorize', 'https://claude.com/cai/./oauth/authorize', 'https://claude.com/cai/oauth/authorize/',
    'https://claude.com?/cai/oauth/authorize', 'https://claude.com/docs', PAGE + '#', PAGE + '#frag', PAGE.replace('state=', 'st ate='),
    PAGE.replace('state=', 'st\\ate='), PAGE.replace('state=', 'st\tate='), PAGE.replace('state=', 'st\u00e9ate='), 'https://\uff43laude.com/cai/oauth/authorize',
    'https:\\\\claude.com/cai/oauth/authorize', 'javascript:alert(1)//https://claude.com/cai/oauth/authorize',
    `https://claude.com/cai/oauth/authorize?x=${'a'.repeat(5000)}`, '', null, 42, { url: PAGE },
  ]) {
    assert.equal(signInPage(url), null, String(url))
  }
  // 표는 벤더 페이지만 - 모두 정확한 소문자 호스트와 `/` 로 시작하는 경로다
  assert.ok(SIGN_IN_PAGES.length >= 4 && Object.isFrozen(SIGN_IN_PAGES))
  for (const [host, page] of SIGN_IN_PAGES) assert.ok(host === host.toLowerCase() && !/[/:?#]/.test(host) && page.startsWith('/') && !/[?#]/.test(page))
  assert.equal(signInPage(PAGE, []), null)
  assert.equal(signInPage(PAGE, [['claude.com', '/other']]), null)
})

test('the bridge opens the exact page once and answers ok', async () => {
  const b = bridge()
  assert.deepEqual([...b.handlers.keys()], ['agent-login:openPage'])
  assert.deepEqual(await b.call({ url: PAGE }), { ok: true })
  assert.deepEqual(b.opened, [PAGE])
})

test('the bridge refuses other senders, other shapes and other addresses without opening anything', async () => {
  assert.throws(() => bridge({ sender: false }).call({ url: PAGE }), /not allowed/)
  const b = bridge()
  for (const payload of [null, 'x', [PAGE], {}, { url: PAGE, extra: 1 }, { href: PAGE }]) {
    assert.deepEqual(await b.call(payload), { ok: false, error: 'payload' }, JSON.stringify(payload))
  }
  for (const url of ['https://evil.example/cai/oauth/authorize', PAGE.replace('https://', 'http://'), 'file:///C:/Windows/System32/calc.exe', 42]) {
    assert.deepEqual(await b.call({ url }), { ok: false, error: 'address' }, String(url))
  }
  assert.deepEqual(b.opened, [])
})

test('a failure to open says so and logs only the error name, never the address', async () => {
  const b = bridge({ open: async () => { throw new TypeError(`could not open ${PAGE}`) } })
  assert.deepEqual(await b.call({ url: PAGE }), { ok: false, error: 'open' })
  assert.equal(b.warned.length, 1)
  assert.ok(!JSON.stringify(b.warned).includes('SYNTHETIC'), JSON.stringify(b.warned))
  assert.ok(JSON.stringify(b.warned).includes('TypeError'))
})

// ── 진짜 웹 칸 셸과 함께 ──────────────────────────────────────────────────────────────────────────────
const TABS = require.resolve('../src/browser/tabs.js')
let fakes = null
const realLoad = Module._load
Module._load = function patched(request, parent, ...rest) {
  if (fakes && parent && parent.filename === TABS && Object.hasOwn(fakes, request)) return fakes[request]
  return realLoad.call(this, request, parent, ...rest)
}
after(() => { Module._load = realLoad })

let boots = 0
// 가짜 electron 과 프로필 준비 + 진짜 tabs.js. 프로필은 진짜 임시 폴더라 탭 파일은 실제로 쓰인다. `sent` 는 셸이 화면에 민 알림(이름, 값)이다.
function bootTabs() {
  class Contents extends EventEmitter {
    navigationHistory = { canGoBack: () => false, canGoForward: () => false }
    isDestroyed() { return false }
    isFocused() { return false }
    getURL() { return '' }
    getTitle() { return '' }
    setWindowOpenHandler() {}
    loadURL() { return Promise.resolve() }
    reload() {}
  }
  class View {
    constructor() { this.webContents = new Contents(); this.visible = false }
    setVisible(visible) { this.visible = visible }
    getVisible() { return this.visible }
    setBounds() {}
  }
  const session = new EventEmitter()
  for (const name of ['setPermissionRequestHandler', 'setPermissionCheckHandler', 'setDevicePermissionHandler', 'setDisplayMediaRequestHandler']) session[name] = () => {}
  session.cookies = { flushStore: async () => {} }
  const win = { isFocused: () => true, webContents: { getZoomFactor: () => 1, focus() {} }, contentView: { addChildView() {}, removeChildView() {} } }
  const profileDir = path.join(TMP, `profile-${++boots}`)
  fs.mkdirSync(profileDir)
  const sent = []
  fakes = {
    electron: { WebContentsView: View, dialog: {}, ipcMain: { handle() {} }, session: { fromPath: () => session }, shell: { openExternal: async () => {} } },
    './profile': { ensurePrivateProfile: async () => {} },
  }
  delete require.cache[TABS]
  const tabs = require(TABS).createBrowserTabs({ log: { info() {}, warn() {} }, profileDir,
    getWindow: () => win, getAppOrigin: () => 'http://127.0.0.1:47218', isAppSender: () => true, send: (name, value) => sent.push([name, value]) })
  fakes = null
  return { tabs, sent, file: path.join(profileDir, 'tabs.json') }
}
const settle = () => new Promise((resolve) => setImmediate(resolve))

test('the web-tab path that window.open takes in the desktop window writes the approval address to tabs.json and reveals the tab', async () => {
  // 고치기 전의 길(main.js 의 setWindowOpenHandler → openInTab → tabs.openFromApp) - 이 시험이 쓰기와 알림을 볼 수 있다는 대조다
  const { tabs, sent, file } = bootTabs()
  assert.ok(tabs.openFromApp(PAGE))
  await settle()
  await tabs.flush()
  assert.ok(fs.readFileSync(file, 'utf8').includes('SYNTHETIC-STATE'))
  assert.ok(sent.some(([name]) => name === 'browser:reveal'), JSON.stringify(sent))
})

test('the sign-in bridge opens the page outside and leaves tabs.json and the reveal alone', async () => {
  const { tabs, sent, file } = bootTabs()
  const b = bridge()
  assert.deepEqual(await b.call({ url: PAGE }), { ok: true })
  await settle()
  await tabs.flush()
  assert.deepEqual(b.opened, [PAGE])
  assert.equal(fs.existsSync(file), false)
  assert.equal(fs.existsSync(`${file}.tmp`), false)
  assert.deepEqual(sent.filter(([name]) => name === 'browser:reveal'), [])
  assert.deepEqual(tabs.snapshot().tabs, [])
})
