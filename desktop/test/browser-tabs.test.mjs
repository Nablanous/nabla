// 웹 탭 셸의 접착(`desktop/src/browser/tabs.js`)을 진짜 파일로 잰다. electron 과 프로필 준비(`./profile`)만 가짜이고(`Module._load` 를 가로채
// tabs.js 가 부르는 그 둘만 바꾼다 - 이 파일의 프로세스에만 걸린다), `policy.js` · `keys.js` 는 진짜다. 판정 함수(policy.downloadVerdict)는
// browser-policy.test.mjs 가 재고, 여기서는 그 판정에 들어가는 "사람이 연 주소"(asked)가 프로필 실패 뒤의 다시 시도에서 어떻게 되는가를 잰다.
// 키는 앱 문서에 있다(사람이 도구 줄의 단추를 눌렀다) — 그래서 내려받기는 사람이 연 주소일 때만 받는다.
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import fs from 'node:fs'
import Module, { createRequire } from 'node:module'
import os from 'node:os'
import path from 'node:path'
import { after, test } from 'node:test'

const require = createRequire(import.meta.url)
const TABS = require.resolve('../src/browser/tabs.js')
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-browser-tabs-'))
const TYPED = 'download.example/file.zip'
const ADDRESS = 'https://download.example/file.zip'
let boots = 0

let fakes = null
const realLoad = Module._load
Module._load = function patched(request, parent, ...rest) {
  if (fakes && parent && parent.filename === TABS && Object.hasOwn(fakes, request)) return fakes[request]
  return realLoad.call(this, request, parent, ...rest)
}
after(() => {
  Module._load = realLoad
  fs.rmSync(TMP, { recursive: true, force: true })
})

// 가짜 셸 한 벌 + 진짜 tabs.js. 프로필은 repair() 전까지 준비에 실패한다. 프로필 폴더는 없는 자리라 탭 파일 쓰기는 실패로 끝난다.
// engine 은 셸이 감독의 `engine.json` 에서 읽은 엔진 출처(D659)다 — 함수면 판정마다 부른다.
function boot({ engine } = {}) {
  let broken = true
  const handlers = new Map()
  const views = []
  class Contents extends EventEmitter {
    navigationHistory = { canGoBack: () => false, canGoForward: () => false }
    isDestroyed() { return false }
    isFocused() { return false }
    getURL() { return '' }
    getTitle() { return '' }
    setWindowOpenHandler() {}
    loadURL() { return Promise.resolve() }            // 내려받기 주소는 문서가 되지 않는다 — 세션의 will-download 만 온다
    reload() {}
  }
  class View {
    constructor() {
      this.webContents = new Contents()
      this.visible = false
      views.push(this)
    }
    setVisible(visible) { this.visible = visible }
    getVisible() { return this.visible }
    setBounds() {}
  }
  const session = new EventEmitter()
  for (const name of ['setPermissionRequestHandler', 'setPermissionCheckHandler', 'setDevicePermissionHandler', 'setDisplayMediaRequestHandler']) {
    session[name] = () => {}
  }
  const win = { isFocused: () => true, webContents: { getZoomFactor: () => 1, focus() {} }, contentView: { addChildView() {}, removeChildView() {} } }
  fakes = {
    electron: { WebContentsView: View, dialog: {}, ipcMain: { handle: (name, fn) => handlers.set(name, fn) },
      session: { fromPath: () => session }, shell: { openExternal: async () => {} } },
    './profile': { ensurePrivateProfile: async () => { if (broken) throw Object.assign(new Error('profile'), { code: 'EPERM' }) } },
  }
  delete require.cache[TABS]
  const tabs = require(TABS).createBrowserTabs({ log: { info() {}, warn() {} }, profileDir: path.join(TMP, `profile-${++boots}`),
    getWindow: () => win, getAppOrigin: () => 'http://127.0.0.1:47218', isAppSender: () => true, send() {},
    ...(engine === undefined ? {} : { getEngineOrigin: typeof engine === 'function' ? engine : () => engine }) })
  fakes = null
  const call = (op, payload = {}) => handlers.get(`browser:${op}`)({}, payload)
  // 칸의 페이지가 내려받기를 시작한다 → 받았는가(취소하면 preventDefault)
  const download = () => {
    let cancelled = false
    const item = Object.assign(new EventEmitter(), { getFilename: () => 'file.zip', getSavePath: () => '', getReceivedBytes: () => 0, getTotalBytes: () => 0 })
    session.emit('will-download', { preventDefault() { cancelled = true } }, item, views.at(-1).webContents)
    return !cancelled
  }
  return { tabs, call, download, repair: () => { broken = false } }
}

// 보이는 칸에 내려받기 주소를 쳤는데 프로필을 못 열었고, 그 뒤 프로필이 돌아왔다
async function refusedThenRepaired() {
  const shell = boot()
  const { id } = await shell.call('create')
  await shell.call('views', { views: [{ id, x: 0, y: 0, width: 800, height: 600 }] })
  assert.deepEqual(await shell.call('navigate', { id, text: TYPED }), { error: 'profile' })
  const [tab] = shell.tabs.snapshot().tabs
  assert.equal(tab.url, ADDRESS)
  assert.deepEqual(tab.notice, { kind: 'profile' })
  shell.repair()
  return { shell, id, tab }
}

test('Try again after a profile failure opens the kept address as typed, so its download is accepted', async () => {
  const { shell, id, tab } = await refusedThenRepaired()
  // WebToolbar 의 Try again 이 보내는 것 — 칸이 쥔 주소를 친 주소처럼
  assert.deepEqual(await shell.call('navigate', { id, text: tab.url }), { ok: true })
  assert.equal(shell.tabs.snapshot().tabs[0].state, 'live')
  assert.equal(shell.download(), true)
  assert.equal(shell.tabs.snapshot().tabs[0].notice, null)
})

// 채팅 엔진의 출처(D659) — 앱 문서 · 엔진 iframe 이 연 엔진 주소도, 사람이 친 엔진 주소도 웹 칸이 되지 않는다. 엔진 출처는 판정마다 새로 묻는다.
test('an engine address from the app window or the address bar never becomes a web tab', async () => {
  let engine = 'http://127.0.0.1:47222'
  const shell = boot({ engine: () => engine })
  assert.equal(shell.tabs.openFromApp('http://127.0.0.1:47222/#token=one-time'), null)
  assert.equal(shell.tabs.openFromApp('http://localhost:47222/pair'), null)
  assert.deepEqual(await shell.call('create', { text: '127.0.0.1:47222' }), { error: 'app' })      // 화면이 Nabla 칸(엔진 채팅)을 고른다
  const { id } = await shell.call('create')
  assert.deepEqual(await shell.call('navigate', { id, text: 'http://localhost:47222/' }), { error: 'app' })
  assert.deepEqual(shell.tabs.snapshot().tabs.map((t) => t.url), [''])
  assert.equal(typeof shell.tabs.openFromApp('https://example.com/docs'), 'string')                // 다른 주소는 그대로 웹 칸이다
  engine = 'http://127.0.0.1:47232'                                                               // 감독이 엔진을 다른 포트로 다시 띄웠다
  assert.equal(shell.tabs.openFromApp('http://127.0.0.1:47232/'), null)
  assert.equal(typeof shell.tabs.openFromApp('http://127.0.0.1:47222/'), 'string')
  // 엔진 출처를 넘기지 않는 셸(옛 호출)은 엔진을 모른다
  assert.equal(typeof boot().tabs.openFromApp('http://127.0.0.1:47222/'), 'string')
})

test('a reload of a tab with no page is not a person opening its address, so its download is cancelled', async () => {
  const { shell, id } = await refusedThenRepaired()
  assert.deepEqual(await shell.call('reload', { id }), { ok: true })
  assert.equal(shell.tabs.snapshot().tabs[0].state, 'live')
  assert.equal(shell.download(), false)
  assert.deepEqual(shell.tabs.snapshot().tabs[0].notice, { kind: 'download' })
})
