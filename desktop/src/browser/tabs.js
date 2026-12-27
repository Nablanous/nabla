'use strict'
// 웹 탭(D188 · D189) — Chat 탭의 웹 칸 하나가 셸의 WebContentsView 하나다. 이 파일은 Electron 접착층이다: 프로필 세션 · 뷰
// 만들기와 거두기 · 처리기 · IPC · 상태 밀기 · 탭 파일 쓰기. 판정(주소 · 이동 · 새 창 · 권한 · 키 · 사각형 · 탭 파일)은 전부 `policy.js` 다.
//
// 구획(D196): 화면이 Chat 영역을 구획으로 나눠 구획마다 고른 웹 칸을 보인다 — 그래서 셸에는 "고른 칸" 이 없다. 화면이 보이는 칸들의
// 자리를 `browser:views` 로 통째로 보내면(`placements`) 그 칸들이 한꺼번에 보이고, 키가 든 칸은 뷰 webContents 의 focus · blur 사건으로
// 알아 상태(`focused`)에 싣는다. 칸을 어느 구획에 놓는지는 화면의 일이고 셸은 칸을 연 칸(`opener`)만 알려 준다.
//
// 경계(D189): 웹 내용에는 preload 가 없어 IPC 를 부를 수단부터 없고, `browser:*` 채널은 앱 창의 최상위 앱 문서에서 온 것만 받는다
// (`isAppSender`, D148). 셸은 페이지를 읽거나 스크립트를 넣거나 쿠키를 읽지 않는다 — 화면으로 가는 것은 메타데이터(주소 · 제목 · 불러오는
// 중 · 뒤로/앞으로 · 안전 표시 · 막힌 사유 · 묻는 호스트 · 받는 파일 이름)뿐이고, 셸 로그에는 그것도 쓰지 않는다(탭 id · 사건 · 오류
// 코드만 — `note`). 예외는 사람이 고른 지우기(`clearData` — Settings › Browser 의 Clear browsing data)와 값을 읽지 않는 디스크 쓰기
// (`cookies.flushStore`) 둘이다.
//
// BT3(D192): 마이크 · 카메라는 보이고 포커스된 칸에서 온 요청만 사람에게 묻는다(도구 줄 아래 띠 — 답은 `browser:permission`, 60초 안에
// 답이 없으면 거절, 허락은 그 요청 한 번). 페이지의 alert · confirm · prompt 는 셸이 받아 칸의 도구 줄 아래에 출처를 붙여 보이고(답은
// `browser:dialog`), 숨은 칸의 것은 그 칸이 보일 때 그린다 — 자식 창의 것은 출처를 제목으로 단 네이티브 창이다. 내려받기는 저장 창에서
// 사람이 고른 것만 탭 줄 끝의 표시에 싣고 `Show in folder` 로만 연다(`browser:download`). 되살리기를 끄면 탭 파일을 지우고 다시 쓰지
// 않는다(`browser:settings` — 설정은 프로필의 `settings.json`).
//
// 세션은 처음 웹 칸이 실릴 때 만든다 — 웹 칸을 싣지 않은 실행은 프로필 폴더를 만들지도 고치지도 않는다(있으면 탭 파일 · 설정만 읽는다).
// 예외는 사람이 Settings › Browser 에서 고른 일(설정 저장 · 지우기)이다.
// 인증서 오류 · HTTP 인증은 처리기를 두지 않아 Electron 기본(믿지 않음 · 취소)이다 — 넘어가는 단추가 없다(D189 5). 블루투스 장치 고르기도
// 듣는 쪽이 없으면 Electron 이 모두 취소한다(그래서 듣지 않는다).
const crypto = require('node:crypto')
const fs = require('node:fs')
const path = require('node:path')

const { WebContentsView, dialog, ipcMain, session, shell } = require('electron')

const { nextZoom } = require('../keys')
const policy = require('./policy')
const { ensurePrivateProfile } = require('./profile')

const CHANNELS = Object.freeze({
  list: 'browser:list',
  create: 'browser:create',
  close: 'browser:close',
  navigate: 'browser:navigate',
  back: 'browser:back',
  forward: 'browser:forward',
  reload: 'browser:reload',
  stop: 'browser:stop',
  move: 'browser:move',
  views: 'browser:views',
  overlay: 'browser:overlay',
  openOutside: 'browser:openOutside',
  permission: 'browser:permission',
  dialog: 'browser:dialog',
  download: 'browser:download',
  clearData: 'browser:clearData',
  settings: 'browser:settings',
  state: 'browser:state',
  focusAddress: 'browser:focusAddress',
  reveal: 'browser:reveal',
})

const TAB_FILE = 'tabs.json'
const SETTINGS_FILE = 'settings.json'
const PERSIST_DELAY_MS = 1000         // 바뀐 것을 모아 쓴다 — 제목을 자주 바꾸는 페이지가 디스크를 두드리지 않게
const PROGRESS_PUSH_MS = 250          // 내려받기 진행은 이만큼 모아 민다 — updated 사건은 1초에도 여러 번 온다
const FLUSH_CAP_MS = 2000             // 끝낼 때 탭 파일 · 쿠키를 적는 상한(PRD §5.4)
const MAX_TEXT = 8192                 // 주소 칸에서 받는 글의 상한 — 넘으면 주소가 아니다
const LOG_FIELDS = Object.freeze(['tab', 'code', 'reason', 'kind', 'count'])
// 자식 창(로그인 팝업)에서 받는 키 — 주소 칸 · 새 칸 · 전체 화면은 앱 창의 것이라 페이지로 보낸다
const CHILD_KEYS = new Set(['close', 'reload', 'reload-hard', 'back', 'forward', 'zoom-in', 'zoom-out', 'zoom-reset', 'devtools'])

const delay = (ms) => new Promise((resolve) => {
  const timer = setTimeout(resolve, ms)
  if (timer.unref) timer.unref()
})

// log · profileDir(`layout.browserProfile`) · getWindow() → 앱 창 | null · getAppOrigin() → 앱 출처 | null ·
// getEngineOrigin() → 채팅 엔진의 출처 | null(D659 — 감독의 `engine.json`, 앱 출처처럼 어느 프레임에서도 열지 않는다) ·
// isAppSender(event)(main.js 의 문, D148) · send(channel, payload)(앱 창으로) · dev(개발 실행 — F12)
function createBrowserTabs({ log, profileDir, getWindow, getAppOrigin, getEngineOrigin = () => null, isAppSender, send, dev = false }) {
  // 판정이 받는 Nabla 의 출처 둘 — 판정마다 새로 묻는다(엔진은 감독이 다른 포트로 다시 띄울 수 있다)
  const nabla = () => ({ appOrigin: getAppOrigin(), engineOrigin: getEngineOrigin() })
  const tabs = []                     // 셸이 쥔 칸의 순서(탭 파일의 순서) — 구획에 놓는 것은 화면이다(Nabla 칸은 화면의 것이라 여기 없다)
  const owners = new Map()            // webContents → {tab, kind: 'view' | 'child', window}
  let placements = new Map()          // 화면이 보이라고 한 웹 칸 id → 뷰의 자리(DIP) — 칸 여럿이 한꺼번에 보인다. 비면 모든 뷰가 숨는다(D196)
  const opening = new Set()           // views 가 싣기 시작한 되살린 칸 — 세션을 기다리는 사이 다시 온 views 가 같은 칸을 두 번 싣지 않게(자리에서 빠지면 비운다)
  let focusedTab = null               // 키가 든 웹 칸 — 뷰 webContents 의 focus · blur 사건으로 안다(화면이 그 칸의 구획을 표시한다)
  let overlay = false                 // 앱 위에 창 · 메뉴가 떠 있다 — 보이는 뷰를 숨긴다(PRD §4.5)
  let browserSession = null
  let profile = null                  // 프로필 폴더 준비의 약속(실패하면 다음에 다시)
  let restored = false
  let dirty = false
  let persistTimer = null
  let writing = Promise.resolve()
  let pushQueued = false
  let quitting = false
  const prompts = []                  // 마이크 · 카메라 묻기 — 사람의 답을 기다리는 요청(먼저 온 것이 앞)
  const dialogs = []                  // 페이지의 alert · confirm · prompt — 사람의 답을 기다리는 것(먼저 온 것이 앞)
  const nativeDialogs = new Map()     // 자식 창 webContents → 떠 있는 네이티브 대화상자의 AbortController 들
  let downloads = []                  // 내려받기 표시 — 새것이 앞(policy.capDownloads 의 상한)
  let progressTimer = null
  let settings = { ...policy.DEFAULT_SETTINGS }
  let settingsRead = false

  // 셸 로그(데이터 뿌리 아래 — 사람이 공유하기도 한다)에 웹 칸은 이것으로만 적는다. 실리는 칸은 LOG_FIELDS 뿐이라 주소 · 제목 · 페이지
  // 글이 넘어와도 버려진다(D189 4).
  function note(level, event, fields = {}) {
    const out = {}
    for (const key of LOG_FIELDS) if (fields[key] !== undefined && fields[key] !== null) out[key] = fields[key]
    log[level](`web tab ${event}`, out)
  }

  // 칸 `bt_` · 묻기 `bp_` · 대화상자 `bg_` · 내려받기 `bd_` + 16진 16자
  function token(prefix, taken) {
    for (;;) {
      const id = `${prefix}_${crypto.randomBytes(8).toString('hex')}`
      if (!taken(id)) return id
    }
  }

  function newId() {
    return token('bt', (id) => tabs.some((t) => t.id === id))
  }

  // state 는 페이지의 것이다: empty(주소 전) · restored(되살렸고 아직 싣지 않음) · live(뷰가 있다) · failed(불러오기 실패) ·
  // crashed(렌더러가 무너짐). url · title 도 페이지의 것이다. 페이지 대신 한 줄을 보이는 덮개는 cover 에 따로 쥔다 —
  // {state: 'outside'(바깥 전용 — Open in system browser) | 'blocked'(막힌 주소), url, reason}. 덮인 동안 숨은 페이지가 스스로 움직여도(SPA
  // 이동 · 제목) 덮개의 주소는 바뀌지 않는다.
  // view 와 그 webContents(wc)를 따로 쥔다 — 닫힌 WebContentsView 의 `webContents` 는 undefined 가 된다(Electron 43 실측)
  // opener 는 이 칸을 연 칸의 id 다(페이지의 새 창 · 새 칸 키) — 화면이 새 칸을 연 칸 곁에 놓는 데만 쓰고 메모리에만 있다(탭 파일에 싣지 않는다).
  // asked 는 사람이 이 칸에 주소를 열었고(Nabla 의 주소 칸 · Open · 링크, 또는 쓰는 페이지가 앞으로 연 새 칸) 그 이동이 아직 문서가 되지
  // 않았다는 표시다 — 그 주소가 내려받기면 키가 앱 문서 · 연 페이지에 있어도 받는다(policy.downloadVerdict). 문서가 되면(did-navigate) ·
  // 덮개가 되면 · 실패하거나 멈추면 · 내려받기가 오면 지운다.
  function newTab({ id = newId(), url = '', title = '', state = 'empty', opener = null } = {}) {
    return { id, url, title, state, loading: false, error: null, notice: null, cover: null, view: null, wc: null, child: null, opener,
      asked: false }
  }

  function find(id) {
    return policy.isTabId(id) ? tabs.find((t) => t.id === id) || null : null
  }

  function live(tab) {
    return Boolean(tab.wc) && !tab.wc.isDestroyed()
  }

  function pageUrl(tab) {
    return live(tab) ? tab.wc.getURL() : ''
  }

  function hasPage(tab) {
    return /^https?:/i.test(pageUrl(tab))
  }

  function ownerOf(wc) {
    return (wc && owners.get(wc)) || null
  }

  // 칸이 지금 보이는가 — 화면이 이 칸의 자리를 보냈고(구획에서 고른 칸), 덮이지 않았고, 앱 위에 뜬 것이 없다. 여러 칸이 동시에 참일 수 있다.
  function shown(tab) {
    return placements.has(tab.id) && !tab.cover && !overlay && tab.state === 'live' && live(tab) && Boolean(getWindow())
  }

  // 보이고 포커스된 칸(또는 자식 창)인가 — 새 창 · 클립보드 허락은 그때만이다(D189 6 · 7)
  function isActive(owner, wc) {
    const win = getWindow()
    if (!owner || !win || !wc || wc.isDestroyed()) return false
    if (owner.kind === 'child') return !owner.window.isDestroyed() && owner.window.isVisible() && owner.window.isFocused()
    return shown(owner.tab) && win.isFocused() && wc.isFocused()
  }

  // ---- 상태 밀기 · 탭 파일

  // 화면에 보일 칸 — 덮였으면 덮개의 상태 · 주소이고 제목은 비운다(화면이 호스트를 보인다). 덮개를 걷는 뒤로는 밑에 페이지가 있을 때만.
  function publicTab(tab) {
    const nav = live(tab) ? tab.wc.navigationHistory : null
    const { cover } = tab
    const page = !cover && tab.state !== 'empty'
    return {
      id: tab.id,
      url: cover ? cover.url : tab.url,
      title: cover ? '' : tab.title,
      state: cover ? cover.state : tab.state,
      loading: !cover && tab.state === 'live' && tab.loading,
      canGoBack: cover ? hasPage(tab) : Boolean(nav && nav.canGoBack()),
      canGoForward: !cover && Boolean(nav && nav.canGoForward()),
      secure: page && /^https:/i.test(tab.url) ? true : page && /^http:/i.test(tab.url) ? false : null,
      blocked: cover && cover.state === 'blocked' ? cover.reason : null,
      error: cover ? null : tab.error,
      notice: tab.notice,
      opener: tab.opener || null,
    }
  }

  // 묻는 띠 — 요청한 프레임의 호스트와 그 칸의 페이지 호스트(다르면 화면이 둘 다 보인다) · 장치
  function publicPrompt(prompt) {
    return { id: prompt.id, tab: prompt.tab.id, host: prompt.host, page: policy.promptHost(prompt.tab.url), devices: [...prompt.devices] }
  }

  // 저장 창에서 자리를 고르기 전의 내려받기는 싣지 않는다(고르지 않고 닫으면 목록에서 빠진다). 경로는 보내지 않는다 — 이름만.
  function publicDownload(row) {
    return { id: row.id, name: row.name, state: row.state, received: row.received, total: row.total }
  }

  // 페이지의 대화상자 — 출처의 호스트(요청한 프레임 · 그 칸의 페이지)와 종류 · 글(상한에서 자름). 화면은 고른 칸의 것만 그린다.
  function publicDialog(entry) {
    return { id: entry.id, tab: entry.tab.id, host: entry.host, page: entry.page, type: entry.type, message: entry.message,
      defaultText: entry.defaultText, blockable: entry.blockable }
  }

  // 화면으로 가는 것 — 메타데이터와, 페이지가 사람에게 띄운 대화상자의 글(출처를 붙여 그 사이트의 말로 보인다)뿐이다(D189 4).
  // `focused` 는 키가 든 웹 칸의 id(없으면 null — 앱 문서에 포커스가 있다)이고, 어느 칸이 어느 구획에서 고른 칸인지는 화면의 것이라 싣지 않는다.
  function snapshot() {
    return {
      tabs: tabs.map(publicTab),
      focused: focusedTab,
      prompts: prompts.map(publicPrompt),
      dialogs: dialogs.map(publicDialog),
      downloads: downloads.filter((row) => row.chosen || row.state !== 'progressing').map(publicDownload),
      settings: { ...settings },
    }
  }

  // 바뀔 때마다 통째로 민다 — 한 틱의 여러 사건은 한 번으로
  function push() {
    if (pushQueued) return
    pushQueued = true
    setImmediate(() => {
      pushQueued = false
      send(CHANNELS.state, snapshot())
    })
  }

  function changed(persistToo = false) {
    push()
    if (persistToo) schedulePersist()
  }

  function setNotice(tab, notice) {
    tab.notice = notice
    changed()
  }

  // 탭 파일에 실을 줄 — 페이지 주소가 있는 칸만(덮개의 주소는 싣지 않는다 — 덮인 칸은 밑의 페이지 주소다).
  function persistRows() {
    return tabs.filter((tab) => tab.state !== 'empty' && /^https?:/i.test(tab.url))
      .map((tab) => ({ id: tab.id, url: tab.url, title: tab.title }))
  }

  function schedulePersist() {
    dirty = true
    if (quitting) return
    clearTimeout(persistTimer)
    persistTimer = setTimeout(() => {
      persistTimer = null
      writeSoon()
    }, PERSIST_DELAY_MS)
    if (persistTimer.unref) persistTimer.unref()
  }

  function writeSoon() {
    writing = writing.then(writeTabs, writeTabs)
    return writing
  }

  async function replaceFile(tmp, file) {
    for (let attempt = 0; ; attempt++) {
      try {
        await fs.promises.rename(tmp, file)
        return
      } catch (err) {
        // 백신 · 색인기가 잠깐 쥐면 Windows 는 공유 위반을 낸다 — 몇 번 다시 한다
        if (attempt >= 4 || !['EPERM', 'EBUSY', 'EACCES'].includes(err.code)) {
          await fs.promises.rm(tmp, { force: true }).catch(() => {})
          throw err
        }
        await delay(50 * (attempt + 1))
      }
    }
  }

  // 임시 파일 + 이름 바꾸기(LF) — 프로필 폴더가 준비된 뒤에 부른다
  async function writeAtomic(file, text) {
    const tmp = `${file}.tmp`
    await fs.promises.writeFile(tmp, text)
    await replaceFile(tmp, file)
  }

  // 적을 줄도 없고 파일도 없으면 프로필 폴더를 만들지 않는다. 되살리기가 꺼져 있으면 쓰지 않는다(끌 때 파일을 지웠다).
  async function writeTabs() {
    if (!dirty) return
    dirty = false
    if (!settings.restoreTabs) return
    const rows = persistRows()
    const file = path.join(profileDir, TAB_FILE)
    try {
      if (!rows.length && !fs.existsSync(file)) return
      await ensureProfile()
      await writeAtomic(file, policy.serializeTabFile(rows))
    } catch (err) {
      note('warn', 'tab file not written', { code: err && err.code })
    }
  }

  // 프로필 자리가 링크 · 정션 · 파일이 아닌 보통 폴더인가(없으면 거짓) — 그 밖이면 읽지도 지우지도 않는다
  function plainProfile() {
    try {
      const st = fs.lstatSync(profileDir)
      return !st.isSymbolicLink() && st.isDirectory()
    } catch {
      return false
    }
  }

  // 탭 파일과 옆에 남긴 사본(깨진 것 · 쓰다 만 것)을 지운다 — 되살리기를 끄거나 사람이 지우기를 골랐을 때. 미뤄 둔 쓰기 뒤에 줄을 선다.
  function dropTabFile() {
    dirty = false
    clearTimeout(persistTimer)
    persistTimer = null
    const file = path.join(profileDir, TAB_FILE)
    const drop = async () => {
      if (!plainProfile()) return
      for (const name of [file, `${file}.corrupt`, `${file}.tmp`]) {
        await fs.promises.rm(name, { force: true }).catch((err) => note('warn', 'tab file not removed', { code: err && err.code }))
      }
    }
    writing = writing.then(drop, drop)
    return writing
  }

  // 설정 파일(`settings.json`)을 읽는다 — 첫 IPC 때 한 번. 없거나 깨졌으면 기본값(되살린다)이다.
  function readSettings() {
    if (settingsRead) return
    settingsRead = true
    if (!plainProfile()) return
    try {
      settings = policy.parseSettings(fs.readFileSync(path.join(profileDir, SETTINGS_FILE), 'utf8'))
    } catch {
      // 설정 파일이 없다 — 기본값
    }
  }

  // 탭 파일을 읽어 칸을 되살린다(Q4 — 주소 · 제목 · 순서만, 고를 때 싣는다). 첫 IPC 때 한 번 — 그때는 앱 출처를 안다. 사람이
  // Settings › Browser 에서 되살리기를 껐으면 읽지 않는다.
  function restore() {
    if (restored) return
    restored = true
    readSettings()
    if (!settings.restoreTabs) return
    const file = path.join(profileDir, TAB_FILE)
    let text
    try {
      const st = fs.lstatSync(profileDir)
      if (st.isSymbolicLink() || !st.isDirectory()) {
        note('warn', 'profile is not a plain folder; tabs not restored')
        return
      }
      text = fs.readFileSync(file, 'utf8')
    } catch {
      return                                              // 프로필 · 탭 파일이 없다 — 처음 실행
    }
    const { tabs: rows, corrupt } = policy.parseTabFile(text, nabla())
    if (corrupt) {
      try {
        fs.renameSync(file, `${file}.corrupt`)
      } catch {
        // 남기지 못해도 빈 목록으로 시작한다 — 다음 쓰기가 덮는다
      }
      note('warn', 'tab file was unreadable; kept aside')
    }
    for (const row of rows) if (!find(row.id)) tabs.push(newTab({ ...row, state: 'restored' }))
    if (rows.length) note('info', 'restored', { count: rows.length })
  }

  // ---- 세션 · 처리기

  function ensureProfile() {
    if (!profile) {
      profile = ensurePrivateProfile(profileDir).catch((err) => {
        profile = null
        throw err
      })
    }
    return profile
  }

  async function ensureSession() {
    if (browserSession) return browserSession
    await ensureProfile()
    if (!browserSession) {
      const ses = session.fromPath(profileDir)
      installHandlers(ses)
      browserSession = ses
      note('info', 'profile ready')
    }
    return browserSession
  }

  // 권한 처리기 넷(D189 7) — 처리기가 없으면 Electron 은 요청을 허락한다. 앱 창(defaultSession)의 허락 목록(D156)과 섞지 않는다.
  // 요청 처리기만 `media` 를 사람에게 묻는다(BT3 — 답이 올 때까지 callback 을 쥔다). 확인 처리기는 동기 판정 그대로라 `media` 는 늘
  // 거짓이다 — 허락은 그 요청 한 번뿐이고 남는 허락이 없다(Q5 (a)).
  function installHandlers(ses) {
    ses.setPermissionRequestHandler((wc, permission, callback, details) => {
      const owner = ownerOf(wc)
      const action = owner
        ? policy.permissionRequestAction(permission, { active: isActive(owner, wc), child: owner.kind === 'child' })
        : 'deny'
      if (action === 'ask' && ask(owner, details, callback)) return
      if (action !== 'allow' && owner) {
        note('info', 'permission refused', { tab: owner.tab.id, kind: permission })
        if (permission === 'media') setNotice(owner.tab, { kind: 'media', devices: policy.mediaDevices(details && details.mediaTypes) || [] })
        else if (permission === 'openExternal') setNotice(owner.tab, { kind: 'external' })
      }
      callback(action === 'allow')
    })
    ses.setPermissionCheckHandler((wc, permission) => {
      const owner = ownerOf(wc)
      return Boolean(owner) && policy.permissionVerdict(permission, { active: isActive(owner, wc) })
    })
    ses.setDevicePermissionHandler(() => false)
    ses.setDisplayMediaRequestHandler((_request, callback) => callback({}))
    ses.on('will-download', onDownload)
  }

  // ---- 마이크 · 카메라 묻기(PRD §6.6 · Q5 (a))

  // 사람에게 묻는다 — 도구 줄 아래 띠 하나. 누가(요청한 프레임의 호스트) · 무엇을(장치) 말할 수 없거나 그 칸에 쌓인 묻기가 상한이면
  // 묻지 않는다(false — 부르는 쪽이 거절한다). 60초 안에 답이 없으면 거절한다.
  function ask(owner, details, callback) {
    const tab = owner.tab
    const devices = policy.mediaDevices(details && details.mediaTypes)
    const host = policy.promptHost((details && (details.securityOrigin || details.requestingUrl)) || '')
    if (!devices || !host || prompts.filter((p) => p.tab === tab).length >= policy.MAX_PROMPTS_PER_TAB) return false
    const prompt = { id: token('bp', (id) => prompts.some((p) => p.id === id)), tab, host, devices, callback, timer: null }
    prompt.timer = setTimeout(() => settle(prompt, false, 'timeout'), policy.PROMPT_TIMEOUT_MS)
    prompts.push(prompt)
    note('info', 'permission asked', { tab: tab.id, kind: 'media' })
    changed()
    return true
  }

  // 묻기를 닫는다 — callback 은 한 번만 부른다. 사람이 답했으면 페이지로 포커스를 돌려준다(띠를 누르며 앱 문서로 간 포커스 — 그대로
  // 두면 페이지의 다음 요청이 "포커스 없는 칸" 으로 거절된다). 시간이 다 돼 거절됐으면 칸에 한 줄을 남긴다.
  function settle(prompt, allow, reason) {
    const at = prompts.indexOf(prompt)
    if (at < 0) return false
    prompts.splice(at, 1)
    clearTimeout(prompt.timer)
    const tab = prompt.tab
    if (allow) note('info', 'permission allowed', { tab: tab.id, kind: 'media' })
    else note('info', 'permission refused', { tab: tab.id, kind: 'media', reason })
    if (reason === 'person' && shown(tab)) tab.wc.focus()
    if (reason === 'timeout') setNotice(tab, { kind: 'media', devices: [...prompt.devices] })
    try {
      prompt.callback(allow)
    } catch {
      // 요청한 페이지가 이미 사라졌다
    }
    changed()
    return true
  }

  // 그 칸의 묻기를 모두 거절로 닫는다 — 칸이 닫히거나 다른 문서로 가거나 무너졌을 때
  function settleTab(tab, reason) {
    for (const prompt of prompts.filter((p) => p.tab === tab)) settle(prompt, false, reason)
  }

  // ---- 페이지의 alert · confirm · prompt(D192 — 제품 주인의 결정, 2026-10-16)
  //
  // Electron 43 은(43.7.7 · 43.10.1 에서 확인) 페이지의 대화상자를 내부 사건 `-run-dialog`(그리고 `-cancel-dialogs`)로 받아 앱 이름을 제목으로 단 네이티브 창을
  // 띄운다 — 공개 API 가 없다(실행 파일에 든 lib/browser/api/web-contents 의 스크립트로 확인). 그 창은 사이트의 글을 Nabla 의 물음처럼
  // 보이고 숨은 칸에서도 뜬다(D190 관측). 그래서 웹 내용의 webContents 에서 그 기본 듣는 쪽을 걷고 셸이 받는다 — 칸의 것은 도구 줄 아래
  // 띠(화면이 고른 칸의 것만 그리므로 숨은 칸의 것은 그 칸이 보일 때 나온다), 자식 창(로그인 팝업)의 것은 출처를 제목으로 단 네이티브
  // 창이다. 같은 출처의 둘째부터 "더 띄우지 않기" 를 준다(safeDialogs). 판이 고정이라(D145) 사건 이름이 바뀌면 스모크가 잡는다 — 그때
  // 이 듣는 쪽은 불리지 않고 Electron 기본(앱 이름의 창)으로 돌아간다.
  function takeDialogs(owner, wc) {
    const counts = new Map()                              // 출처 → 띄운 수(-1 은 사람이 막았다) — 칸이 사는 동안
    wc.removeAllListeners('-run-dialog')
    wc.removeAllListeners('-cancel-dialogs')
    wc.on('-run-dialog', (event, callback) => runDialog(owner, wc, counts, event, callback))
    wc.on('-cancel-dialogs', () => dropDialogs(wc))
  }

  function runDialog(owner, wc, counts, event, callback) {
    const reply = (ok, text = '') => {
      if (!wc.isDestroyed()) callback(Boolean(ok), text)
    }
    const type = event && event.dialogType
    const frame = event && event.frame
    const origin = (frame && frame.origin) || ''
    if (!policy.DIALOG_TYPES.includes(type)) return reply(false)
    const gate = policy.dialogGate(counts, origin)
    if (!gate.show) return reply(false)                   // 사람이 이 출처의 대화상자를 막았다
    const tab = owner.tab
    const page = policy.promptHost(wc.getURL())
    const entry = { tab, wc, counts, origin, type, reply, blockable: gate.blockable,
      host: policy.promptHost(origin), page, message: policy.dialogText(event.messageText),
      defaultText: type === 'prompt' ? policy.dialogText(event.defaultPromptText, policy.MAX_PROMPT_TEXT) : '' }
    note('info', 'page dialog', { tab: tab.id, kind: type })
    if (owner.kind === 'child') return void nativeDialog(owner, wc, entry)
    if (dialogs.filter((d) => d.wc === wc).length >= policy.MAX_DIALOGS_PER_TAB) return reply(false)
    entry.id = token('bg', (id) => dialogs.some((d) => d.id === id))
    dialogs.push(entry)
    // 보이고 키도 든 칸(isActive)일 때만 앱 문서로 키를 옮긴다 — 띠의 단추가 Enter · Esc 를 받는다(페이지는 답을 기다리며 멈춰 있다).
    // 보이기만 하는 칸(D196 — 사람이 다른 pane 의 채팅 · 페이지에 쓰는 중)의 것은 띠만 그리고 키를 두고 간다. 옮기면 쓰던 글(암호일 수 있다)이
    // 그 사이트의 prompt 로 가고 Enter 가 그 사이트에 보낸다.
    const win = getWindow()
    if (win && isActive(owner, wc)) win.webContents.focus()
    changed()
  }

  // 자식 창의 대화상자 — 도구 줄이 없어 네이티브 창으로 묻되 제목을 출처로 단다. 글 칸이 없으므로 prompt 는 Electron 처럼 답 없이 닫는다.
  async function nativeDialog(owner, wc, entry) {
    if (entry.type === 'prompt') return entry.reply(false)
    const controller = new AbortController()
    const open = nativeDialogs.get(wc) || new Set()
    nativeDialogs.set(wc, open.add(controller))
    const options = { type: 'none', title: entry.host || entry.page || 'This page', message: entry.message, noLink: true,
      signal: controller.signal, ...(entry.blockable ? { checkboxLabel: "Don't let this site show more dialogs" } : {}),
      ...(entry.type === 'confirm' ? { buttons: ['OK', 'Cancel'], defaultId: 0, cancelId: 1 } : { buttons: ['OK'], defaultId: 0, cancelId: 0 }) }
    try {
      const parent = owner.window && !owner.window.isDestroyed() ? owner.window : null
      const result = await (parent ? dialog.showMessageBox(parent, options) : dialog.showMessageBox(options))
      if (controller.signal.aborted) return
      if (result.checkboxChecked) entry.counts.set(entry.origin, -1)
      entry.reply(result.response === 0)
    } finally {
      open.delete(controller)
    }
  }

  // 칸의 띠에서 누른 답 — ok(OK · 아니면 Cancel) · text(prompt 의 글) · block("더 띄우지 않기"). 답한 뒤 페이지로 포커스를 돌려준다.
  function answerDialog({ dialogId, ok, text, block } = {}) {
    const entry = policy.isDialogId(dialogId) ? dialogs.find((d) => d.id === dialogId) : null
    if (!entry) return { error: 'dialog' }
    dialogs.splice(dialogs.indexOf(entry), 1)
    if (block === true && entry.blockable) entry.counts.set(entry.origin, -1)
    if (shown(entry.tab)) entry.tab.wc.focus()
    const accepted = entry.type === 'alert' || ok === true
    entry.reply(accepted, entry.type === 'prompt' && accepted ? policy.dialogText(text, policy.MAX_PROMPT_TEXT) : '')
    changed()
    return { ok: true }
  }

  // Chromium 이 대화상자를 거둔다(`-cancel-dialogs` — 다른 문서로 가거나 페이지가 사라질 때). 답하지 않고 걷는다(Electron 의 기본과 같다).
  function dropDialogs(wc) {
    for (const controller of nativeDialogs.get(wc) || []) controller.abort()
    nativeDialogs.delete(wc)
    const before = dialogs.length
    for (let i = dialogs.length - 1; i >= 0; i--) if (dialogs[i].wc === wc) dialogs.splice(i, 1)
    if (dialogs.length !== before) changed()
  }

  // 칸을 닫는다 — 기다리는 대화상자에 아니오로 답해 페이지를 풀어 둔다(멈춘 페이지는 beforeunload 를 돌리지 못한다)
  function closeTabDialogs(tab) {
    const waiting = dialogs.filter((d) => d.tab === tab)
    for (const entry of waiting) {
      dialogs.splice(dialogs.indexOf(entry), 1)
      entry.reply(false)
    }
    if (waiting.length) changed()
  }

  // ---- 내려받기(D189 8 · PRD §6.7)

  // 저장 자리를 코드로 정하지 않아 Electron 이 저장 창을 띄우고 사람이 고른다. 받는 것은 보이고 포커스된 칸(자식 창)의 것과, 사람이 막 연
  // 주소(asked)의 것뿐이다(policy.downloadVerdict, D196) — 보이기만 하는 pane 의 페이지는 다른 곳에 쓰는 사람 앞에 저장 창을 띄우지 못한다.
  // 연 페이지(opener)가 키를 쥔 것은 "다른 페이지" 가 아니다. 받은 파일을 열지 않는다 — 표시에는 `Show in folder` 만 있다. 저장 창에서
  // 고르지 않고 닫은 것은 목록에서 뺀다.
  function onDownload(event, item, wc) {
    const owner = ownerOf(wc)
    const tab = owner ? owner.tab : null
    const asked = Boolean(owner) && owner.kind === 'view' && tab.asked
    if (asked) tab.asked = false                          // 사람이 연 주소의 몫은 한 번이다
    const accept = Boolean(owner) && policy.downloadVerdict({ active: isActive(owner, wc), asked, shown: shown(tab),
      otherPageFocused: focusedTab !== null && focusedTab !== tab.id && focusedTab !== tab.opener })
    if (!accept) {
      event.preventDefault()
      if (owner) setNotice(tab, { kind: 'download' })
      note('info', 'download cancelled', { tab: tab ? tab.id : undefined, reason: 'inactive' })
      return
    }
    const id = tab.id
    const row = { id: token('bd', (d) => downloads.some((r) => r.id === d)), tab: id, item, chosen: false, state: 'progressing',
      received: 0, total: 0, name: policy.downloadName(item.getFilename()) }
    const refresh = () => {
      const saved = item.getSavePath()
      if (saved && !row.chosen) {
        row.chosen = true
        row.name = policy.downloadName(path.basename(saved))
      }
      row.received = item.getReceivedBytes()
      row.total = item.getTotalBytes()
    }
    downloads = policy.capDownloads([row, ...downloads])
    note('info', 'download', { tab: id })
    item.on('updated', () => {
      refresh()
      progressed()
    })
    item.once('done', (_event, state) => {
      refresh()
      row.state = state === 'interrupted' ? 'failed' : state
      if (state === 'cancelled' && !row.chosen) downloads = downloads.filter((r) => r !== row)
      note('info', 'download ended', { tab: id, kind: state })
      changed()
    })
  }

  // 진행은 모아서 민다
  function progressed() {
    if (progressTimer) return
    progressTimer = setTimeout(() => {
      progressTimer = null
      push()
    }, PROGRESS_PUSH_MS)
  }

  // 화면의 표시에서 누른 것 — cancel(받는 중) · show(끝난 것을 폴더에서 — 열지 않는다) · dismiss(끝난 것을 목록에서 뺀다)
  function downloadAction({ downloadId, action } = {}) {
    const row = policy.isDownloadId(downloadId) ? downloads.find((r) => r.id === downloadId) : null
    if (!row) return { error: 'download' }
    if (action === 'cancel' && row.state === 'progressing') {
      row.item.cancel()
      return { ok: true }
    }
    if (action === 'show' && row.state === 'completed') {
      shell.showItemInFolder(row.item.getSavePath())
      note('info', 'download shown', { tab: row.tab })
      return { ok: true }
    }
    if (action === 'dismiss' && row.state !== 'progressing') {
      downloads = downloads.filter((r) => r !== row)
      changed()
      return { ok: true }
    }
    return { error: 'download' }
  }

  // ---- 뷰

  // 웹 내용의 렌더러(D189 2) — 칸 · 새 칸 · 자식 창이 모두 이 칸을 쓴다(상속에 기대지 않는다). preload 는 없다.
  function webPreferences() {
    return {
      session: browserSession,
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
      nodeIntegrationInSubFrames: false,
      webSecurity: true,
      allowRunningInsecureContent: false,
      experimentalFeatures: false,
      webviewTag: false,
      safeDialogs: true,
    }
  }

  function attach(tab, view) {
    tab.view = view
    tab.wc = view.webContents
    const owner = { tab, kind: 'view', window: null }
    owners.set(tab.wc, owner)
    wire(owner, tab.wc)
    view.setVisible(false)
    const win = getWindow()
    if (win) win.contentView.addChildView(view)
  }

  // 칸의 webContents — 뷰가 없으면 만든다. 기다리는 사이 칸이 닫혔으면 null.
  async function openView(tab) {
    if (live(tab)) return tab.wc
    await ensureSession()
    if (!find(tab.id)) return null
    if (!live(tab)) {
      attach(tab, new WebContentsView({ webPreferences: webPreferences() }))
      note('info', 'view created', { tab: tab.id })
    }
    return tab.wc
  }

  // 뷰를 보이거나 숨기고 제자리에 놓는다 — 화면이 자리를 보낸 칸은 모두 보인다(구획마다 하나, 여럿이 동시에). 키가 든 뷰를 숨기면 앱
  // 문서로 포커스를 돌린다(숨은 페이지가 키를 받지 않게).
  function layout() {
    const win = getWindow()
    for (const tab of tabs) {
      if (!live(tab)) continue
      const visible = shown(tab)
      if (visible) tab.view.setBounds(placements.get(tab.id))
      if (!visible && win && tab.view.getVisible() && tab.wc.isFocused()) win.webContents.focus()
      tab.view.setVisible(visible)
    }
  }

  // 주소가 바뀌면 제목을 비운다 — 제목 없는 페이지로 가면 page-title-updated 가 오지 않아 앞 페이지의 제목이 남는다. 같은 주소를 다시
  // 실으면(새로고침 · 무너진 뒤) 그 사건이 오지 않으므로 둔다(Electron 43 실측). 기록 항목(navigationHistory)의 제목은 읽지 않는다 —
  // 그 항목에는 폼 값을 품은 pageState 가 같이 실려 온다.
  function titleAfter(tab, url) {
    return url === tab.url ? tab.title : ''
  }

  // 페이지 대신 한 줄을 보이는 덮개 — 바깥 전용(Open in system browser) · 막힘. 밑의 페이지가 있으면 산 채로 숨긴다(뒤로 가면 다시 보인다).
  function coverWith(tab, state, url, reason = null) {
    tab.cover = { state, url, reason }
    tab.asked = false                                     // 덮개가 된 주소는 이동하지 않는다
    layout()
    changed()
    return state === 'outside' ? 'outside' : reason
  }

  // 주소를 칸에 싣는다 — 부르는 쪽이 판정했어도 여기서 한 번 더 본다(되살린 칸 · 고른 칸)
  async function load(tab, url) {
    const verdict = policy.topLevelVerdict(url, nabla())
    if (verdict === 'outside') return coverWith(tab, 'outside', url)
    if (verdict !== 'allow') return coverWith(tab, 'blocked', url, verdict)
    const wc = await openView(tab)
    if (!wc) return 'closed'
    Object.assign(tab, { state: 'live', url, title: titleAfter(tab, url), cover: null, error: null, notice: null, loading: true })
    layout()
    changed(true)
    wc.loadURL(url).catch(() => {})                     // 실패는 did-fail-load 가 칸에 적는다
    return 'allow'
  }

  function closeTab(tab) {
    closeTabDialogs(tab)
    if (live(tab)) {
      // 페이지의 beforeunload 를 듣는다 — 닫히면 'destroyed' 가 칸을 거둔다
      tab.wc.close({ waitForBeforeUnload: true })
      return
    }
    removeTab(tab)
  }

  // 칸을 목록에서 거둔다. 그 칸의 묻기는 거절로 닫는다. 닫은 뒤 그 구획에서 어느 칸이 보일지는 화면이 정한다(D196) — 셸은 이웃을 고르거나
  // 싣지 않고, 화면이 새로 보낸 `views` 가 되살린 칸을 싣는다. force(지우기)면 자식 창은 묻지 않고 없앤다(사람이 지우기를 골랐다 —
  // 페이지의 beforeunload 를 듣지 않는다).
  function removeTab(tab, { force = false } = {}) {
    const at = tabs.indexOf(tab)
    if (at < 0) return
    tabs.splice(at, 1)
    placements.delete(tab.id)
    opening.delete(tab.id)
    if (focusedTab === tab.id) focusedTab = null
    settleTab(tab, 'closed')
    closeTabDialogs(tab)
    if (tab.child && !tab.child.isDestroyed()) {
      if (force) tab.child.destroy()
      else tab.child.close()
    }
    if (tab.view) {
      const win = getWindow()
      if (win) win.contentView.removeChildView(tab.view)
      owners.delete(tab.wc)
      tab.view = null
      tab.wc = null
    }
    note('info', 'closed', { tab: tab.id })
    layout()
    changed(true)
  }

  // 페이지가 연 이동을 막았다(D189 1 · 5). 연결 앱 스킴은 한 줄 알림, 바깥 전용은 "바깥에서 연다" 덮개, 앱 출처 · 금지 스킴은 페이지가
  // 이미 있으면 한 줄 알림이고 아직 없으면 막힘 덮개다. 자식 창에서 막힌 것은 연 칸의 한 줄이다.
  function refused(owner, verdict, url) {
    const tab = owner.tab
    note('info', 'blocked navigation', { tab: tab.id, reason: verdict })
    if (verdict === 'external') return setNotice(tab, { kind: 'external' })
    if (owner.kind === 'child') return setNotice(tab, verdict === 'outside' ? { kind: 'outside', url } : { kind: 'blocked', reason: verdict })
    if (verdict === 'outside') return void coverWith(tab, 'outside', url)
    if (!hasPage(tab)) return void coverWith(tab, 'blocked', url, verdict)
    return setNotice(tab, { kind: 'blocked', reason: verdict })
  }

  // 페이지의 beforeunload 가 떠남을 막았다 — 셸이 묻는다(브라우저의 "Leave site?" 자리, 웹 자리 밖의 창이다). 묻지 않으면 Electron 은
  // 닫기 · 이동을 말없이 취소해 × 를 눌러도 아무 일이 없어 보인다. 끝내는 중이면 묻지 않고 떠난다.
  function confirmLeave(owner) {
    if (quitting) return true
    const parent = owner.kind === 'child' ? owner.window : getWindow()
    const options = { type: 'question', buttons: ['Leave', 'Stay'], defaultId: 1, cancelId: 1, noLink: true,
      message: 'Leave this page?', detail: 'Changes you made may not be saved.' }
    const choice = parent && !parent.isDestroyed() ? dialog.showMessageBoxSync(parent, options) : dialog.showMessageBoxSync(options)
    return choice === 0
  }

  function wire(owner, wc) {
    const tab = owner.tab
    const asView = owner.kind === 'view'
    const top = (url) => policy.topLevelVerdict(url, nabla())
    const sub = (url) => policy.subframeVerdict(url, nabla())
    takeDialogs(owner, wc)
    wc.setWindowOpenHandler((details) => openWindow(owner, wc, details))
    // 주 프레임 — 링크 · location 바꾸기
    wc.on('will-navigate', (event) => {
      const verdict = top(event.url)
      if (verdict === 'allow') return
      event.preventDefault()
      refused(owner, verdict, event.url)
    })
    // 하위 프레임 — 앱 출처는 어느 프레임에서도 열지 않는다(D189 1). 주 프레임은 위의 will-navigate 가 본다.
    wc.on('will-frame-navigate', (event) => {
      if (event.isMainFrame) return
      const verdict = sub(event.url)
      if (verdict === 'allow') return
      event.preventDefault()
      note('info', 'blocked a frame', { tab: tab.id, reason: verdict })
    })
    // 서버 리다이렉트는 위 둘이 아니라 여기로 온다 — 셸이 연 주소(loadURL)의 리다이렉트도 지난다
    wc.on('will-redirect', (event) => {
      const verdict = event.isMainFrame ? top(event.url) : sub(event.url)
      if (verdict === 'allow') return
      event.preventDefault()
      if (event.isMainFrame) refused(owner, verdict, event.url)
      else note('info', 'blocked a frame', { tab: tab.id, reason: verdict })
    })
    wc.on('before-input-event', (event, input) => onKey(owner, wc, event, input))
    wc.on('will-prevent-unload', (event) => {
      if (confirmLeave(owner)) event.preventDefault()
    })
    wc.on('render-process-gone', (_event, details) => {
      note('warn', 'page stopped', { tab: tab.id, code: details && details.reason })
      dropDialogs(wc)
      if (!asView) return
      settleTab(tab, 'crashed')
      Object.assign(tab, { state: 'crashed', loading: false })
      layout()
      changed()
    })
    wc.on('destroyed', () => {
      owners.delete(wc)
      if (asView && tab.wc === wc && !quitting) removeTab(tab)
    })
    if (!asView) return
    // 키가 든 칸을 안다(D196) — 뷰의 webContents 만이다(자식 창의 포커스는 화면이 알 일이 아니다). 포커스가 뷰에서 앱 문서로 가면 blur 가
    // 와 비고, 칸에서 칸으로 가면 blur · focus 의 순서와 상관없이 마지막 칸이 남는다(blur 는 자기 칸일 때만 지운다). 앱 창이 포커스를
    // 잃어도(다른 앱으로 전환) 같은 사건이 온다 — 화면은 null 로 구획 표시를 지우지 않는다.
    wc.on('focus', () => {
      focusedTab = tab.id
      changed()
    })
    wc.on('blur', () => {
      if (focusedTab === tab.id) {
        focusedTab = null
        changed()
      }
    })
    wc.on('did-start-loading', () => {
      tab.loading = true
      changed()
    })
    wc.on('did-stop-loading', () => {
      tab.loading = false
      // 문서를 바꾸지 않고 끝난 이동(내려받기 · 204 · 멈춤)은 칸의 주소 · 제목을 지금 문서의 것으로 되돌린다 — 친 주소가 남으면
      // 새로고침이 그 내려받기를 다시 한다(브라우저의 주소 칸도 되돌아간다). 제목은 지금 문서의 것이다(기록 항목은 읽지 않는다).
      const committed = pageUrl(tab)
      if (tab.state === 'live' && !tab.cover && /^https?:/i.test(committed) && committed !== tab.url) {
        Object.assign(tab, { url: committed, title: policy.capTitle(wc.getTitle()) })
        changed(true)
        return
      }
      changed()
    })
    // 다른 문서로 갔다 — 앞 페이지가 낸 묻기는 거절로 닫는다(묻는 띠가 새 페이지의 것처럼 남지 않게). 사람이 연 주소가 문서가 됐으니 그
    // 뒤에 페이지가 스스로 시작하는 내려받기는 보이고 포커스된 칸의 것만 받는다(asked 를 지운다)
    wc.on('did-navigate', (_event, url) => {
      if (/^https?:/i.test(url)) tab.asked = false
      settleTab(tab, 'navigated')
      dropDialogs(wc)
      Object.assign(tab, { url, title: titleAfter(tab, url), state: 'live', error: null, notice: null })
      layout()
      changed(true)
    })
    wc.on('did-navigate-in-page', (_event, url, isMainFrame) => {
      if (!isMainFrame) return
      tab.url = url
      changed(true)
    })
    wc.on('did-fail-load', (_event, code, description, _url, isMainFrame) => {
      if (!isMainFrame || code === -3) return             // -3 ERR_ABORTED — 멈춤 · 막은 이동 · 다음 이동에 밀린 것(내려받기로 바뀐 이동도)
      Object.assign(tab, { state: 'failed', loading: false, error: { code, name: String(description || '') }, asked: false })
      layout()
      changed()
      note('info', 'load failed', { tab: tab.id, code })
    })
    wc.on('page-title-updated', (_event, title) => {
      tab.title = policy.capTitle(title)
      changed(true)
    })
    wc.on('did-create-window', (child) => adoptChild(tab, child))
  }

  // ---- 새 창(D189 6 · PRD §6.5)

  function popupOptions(features) {
    const win = getWindow()
    const size = policy.popupSize(features)
    const options = { ...size, show: true, autoHideMenuBar: true, minimizable: false, fullscreenable: false, webPreferences: webPreferences() }
    if (win) {
      const b = win.getBounds()
      Object.assign(options, { parent: win, x: Math.round(b.x + (b.width - size.width) / 2), y: Math.round(b.y + (b.height - size.height) / 2) })
    }
    return options
  }

  function openWindow(owner, wc, details) {
    const tab = owner.tab
    const verdict = policy.windowOpenVerdict({ url: details.url, disposition: details.disposition, ...nabla(),
      active: isActive(owner, wc), fromPopup: owner.kind === 'child' })
    if (verdict.action === 'deny') {
      note('info', 'blocked a new window', { tab: tab.id, reason: verdict.reason })
      if (verdict.reason === 'popup') setNotice(tab, { kind: 'popup', url: details.url })
      else if (verdict.reason === 'outside') setNotice(tab, { kind: 'outside', url: details.url })
      else if (verdict.reason === 'external') setNotice(tab, { kind: 'external' })
      return { action: 'deny' }
    }
    if (verdict.action === 'popup') {
      if (tab.child && !tab.child.isDestroyed()) {
        tab.child.focus()                                   // 같은 칸의 자식 창은 하나 — 둘째는 먼저 것을 앞으로
        return { action: 'deny' }
      }
      // 연 칸이 닫히면 같이 닫힌다(Electron 의 기본 — outlivesOpener 없음)
      return { action: 'allow', overrideBrowserWindowOptions: popupOptions(details.features) }
    }
    return {
      action: 'allow',
      // Electron 의 기본은 연 칸을 닫으면 새 칸도 닫는다(43 실측 — 연 칸이 다른 사이트로 가는 것으로는 닫히지 않는다). 칸은 따로 산다.
      outlivesOpener: true,
      overrideBrowserWindowOptions: { webPreferences: webPreferences() },
      createWindow: (options) => adoptTab(tab, options, details, verdict.background),
    }
  }

  // 페이지가 연 새 칸 — Chromium 이 이미 만든 webContents(연 칸과 같은 세션 · 위의 webPreferences)를 뷰가 받는다. 연 칸 바로 뒤에 두고
  // 연 칸을 `opener` 로 알린다(D196 — 화면이 연 칸의 구획에 놓는다). 앞으로 연 칸은 상태를 민 뒤에 보이라고 알린다(화면이 칸을 안 다음에
  // 놓고 고르게). 뒤로 연 칸(가운데 클릭)은 알리지 않는다 — 연 칸 곁에 놓이기만 하고 구획의 고른 칸은 그대로다.
  function adoptTab(opener, options, details, background) {
    const tab = newTab({ state: 'live', url: details.url === 'about:blank' ? '' : details.url, opener: opener.id })
    // 앞으로 연 칸은 사람이 쓰는 페이지가 연 것이다(windowOpenVerdict 가 보이고 포커스된 칸에서만 연다) — `target=_blank` 내려받기 링크가
    // 그 칸에서 받는다. 키는 연 페이지에 남아 있으므로 내려받기 판정은 연 페이지를 "다른 페이지" 로 치지 않는다(onDownload)
    tab.asked = !background
    const at = tabs.indexOf(opener)
    tabs.splice(at < 0 ? tabs.length : at + 1, 0, tab)
    const guest = options && options.webContents
    attach(tab, guest ? new WebContentsView({ webContents: guest }) : new WebContentsView({ webPreferences: webPreferences() }))
    if (!guest) tab.wc.loadURL(details.url).catch(() => {})
    note('info', 'opened by a page', { tab: tab.id, reason: background ? 'background' : 'foreground' })
    changed(true)
    if (!background) setImmediate(() => send(CHANNELS.reveal, { id: tab.id }))
    return tab.wc
  }

  // 크기를 정한 팝업(로그인)의 자식 창 — 같은 세션, preload 없음, 같은 이동 규칙. 그 안에서 연 것은 새 웹 칸이다.
  function adoptChild(tab, child) {
    if (!find(tab.id)) {
      child.destroy()
      return
    }
    tab.child = child
    const owner = { tab, kind: 'child', window: child }
    owners.set(child.webContents, owner)
    wire(owner, child.webContents)
    // 자식 창에는 Nabla 의 주소 칸이 없다 — 제목에 페이지가 단 글 대신 출처의 호스트를 보여, 로그인 창을 흉내 내는 페이지가 제목으로 속이지 못하게 한다(D214)
    child.on('page-title-updated', (event) => event.preventDefault())
    const showHost = () => {
      if (!child.isDestroyed()) child.setTitle(policy.promptHost(child.webContents.getURL()) || '')
    }
    child.webContents.on('did-navigate', showHost)
    showHost()
    child.on('closed', () => {
      if (tab.child === child) tab.child = null
    })
    note('info', 'pop-up window', { tab: tab.id })
  }

  // ---- 키(PRD §4.6) — 페이지에 포커스가 있을 때만 여기로 온다

  function onKey(owner, wc, event, input) {
    const action = policy.pageKeyAction(input, { dev })
    if (!action || (owner.kind === 'child' && !CHILD_KEYS.has(action))) return
    event.preventDefault()
    const tab = owner.tab
    const win = getWindow()
    const nav = wc.navigationHistory
    switch (action) {
      case 'focus-address':
        if (win) {
          win.webContents.focus()
          send(CHANNELS.focusAddress, { id: tab.id })
        }
        break
      case 'reload':
      case 'reload-hard':
        if (owner.kind === 'child') {
          if (action === 'reload') wc.reload()
          else wc.reloadIgnoringCache()
        } else {
          reload(tab, action === 'reload-hard').catch((err) => note('warn', 'could not open', { tab: tab.id, code: err && err.code }))
        }
        break
      case 'back':
        if (owner.kind === 'child') {
          if (nav.canGoBack()) nav.goBack()
        } else back(tab)
        break
      case 'forward':
        if (owner.kind === 'child') {
          if (nav.canGoForward()) nav.goForward()
        } else forward(tab)
        break
      case 'close':
        if (owner.kind === 'child') owner.window.close()
        else closeTab(tab)
        break
      case 'new-tab':
        newTabFromKey(owner)
        break
      case 'fullscreen':
        if (win) win.setFullScreen(!win.isFullScreen())
        break
      case 'devtools':
        if (wc.isDevToolsOpened()) wc.closeDevTools()
        else wc.openDevTools({ mode: 'detach' })
        break
      default:
        wc.setZoomLevel(nextZoom(wc.getZoomLevel(), action))
    }
  }

  // 페이지에서 누른 Ctrl+T — 빈 칸을 누른 칸 바로 뒤에 만들고(`opener`), 앱 문서로 포커스를 옮긴 뒤 화면이 그 칸을 놓고 고르고 주소 칸에
  // 포커스를 두게 한다(D196). 상태를 먼저 밀고 그 뒤에 알린다 — 화면이 칸을 안 다음에 놓아야 한다.
  function newTabFromKey(owner) {
    const tab = newTab({ opener: owner.tab.id })
    const at = tabs.indexOf(owner.tab)
    tabs.splice(at < 0 ? tabs.length : at + 1, 0, tab)
    note('info', 'created', { tab: tab.id })
    changed()
    const win = getWindow()
    if (win) win.webContents.focus()
    setImmediate(() => {
      send(CHANNELS.reveal, { id: tab.id })
      send(CHANNELS.focusAddress, { id: tab.id })
    })
  }

  // ---- 칸 동작(IPC 와 키가 같이 쓴다)

  function back(tab) {
    if (tab.cover) {
      if (!hasPage(tab)) return
      tab.cover = null                                    // 덮개를 걷고 밑의 페이지로
      layout()
      changed()
      return
    }
    const nav = live(tab) ? tab.wc.navigationHistory : null
    if (nav && nav.canGoBack()) nav.goBack()
  }

  function forward(tab) {
    if (tab.cover) return
    const nav = live(tab) ? tab.wc.navigationHistory : null
    if (nav && nav.canGoForward()) nav.goForward()
  }

  async function reload(tab, hard = false) {
    if (tab.cover || tab.state === 'empty') return
    if (!live(tab)) {
      if (tab.url) await load(tab, tab.url)
      return
    }
    if (tab.state === 'failed' || tab.state === 'crashed') {
      Object.assign(tab, { state: 'live', error: null })
      layout()
      changed()
    }
    if (hard) tab.wc.reloadIgnoringCache()
    else tab.wc.reload()
  }

  // 사람이 친 글을 판정한다 → {url} | {error}. 앱 출처 · 엔진 출처면 'app'(화면이 Nabla 칸을 고른다 — Chat 의 Nabla 칸이 엔진이다), 웹이 아닌 스킴이면 'scheme'.
  function judgeTyped(text) {
    if (typeof text !== 'string' || text.length > MAX_TEXT) return { error: 'address' }
    const parsed = policy.parseAddress(text)
    if (parsed.error) return { error: parsed.error === 'empty' ? 'address' : parsed.error }
    const verdict = policy.topLevelVerdict(parsed.url, nabla())
    if (verdict === 'app') return { error: 'app' }
    if (verdict === 'scheme' || verdict === 'external') return { error: 'scheme' }
    return { url: parsed.url }
  }

  // 프로필을 준비하지 못해 뷰를 만들지 못했다 — 사람이 연 주소를 칸에 남겨(되살린 칸과 같은 상태) 도구 줄에서 다시 시도하거나 시스템 브라우저로 열 수 있게 한다.
  // 주소를 버리면 칸이 빈 채로 남아 오류 한 줄 말고는 갈 길이 없다.
  async function loadOrReport(tab, url) {
    try {
      await load(tab, url)
      return null
    } catch (err) {
      note('warn', 'could not open', { tab: tab.id, code: err && err.code })
      Object.assign(tab, { url, title: titleAfter(tab, url), state: 'restored', loading: false, asked: false })
      setNotice(tab, { kind: 'profile' })
      schedulePersist()
      return { error: 'profile' }
    }
  }

  async function create({ text } = {}) {
    const typed = typeof text === 'string' ? text : ''
    let url = null
    if (typed.trim()) {
      const judged = judgeTyped(typed)
      if (judged.error) return judged
      url = judged.url
    }
    const tab = newTab()
    tab.asked = Boolean(url)                              // 사람이 누른 Open · Open link 의 주소
    tabs.push(tab)
    note('info', 'created', { tab: tab.id })
    changed()
    const failed = url ? await loadOrReport(tab, url) : null
    return failed ? { id: tab.id, ...failed } : { id: tab.id }
  }

  // 앱 문서(Nabla 화면)의 링크 · 새 창(D193) — 시스템 브라우저가 아니라 같은 세션의 새 웹 칸으로 연다. 칸은 되살린 칸처럼 주소만 쥐고 만들고,
  // 화면에 그 칸을 보이라고 민다(`browser:reveal` — 화면이 Chat 으로 가서 그 칸을 고르면 고르기가 싣는다). 앱 출처 · 엔진 출처(D659) · http(s) 밖
  // 주소는 열지 않는다. 주 프로세스의 앱 창 처리기(main.js · navigation.js)가 부른다 — 화면의 IPC 가 아니다.
  function openFromApp(url) {
    restore()
    if (policy.appLinkAction(url, nabla()) !== 'tab') return null
    const tab = newTab({ url, state: 'restored' })
    tab.asked = true                                      // 사람이 누른 Nabla 의 링크 — 놓이면 싣는다
    tabs.push(tab)
    note('info', 'opened from the app', { tab: tab.id })
    changed(true)
    // 상태 밀기(setImmediate) 뒤에 — 화면이 새 칸을 안 다음에 고르게
    setImmediate(() => send(CHANNELS.reveal, { id: tab.id }))
    return tab.id
  }

  async function navigate({ id, text } = {}) {
    const tab = find(id)
    if (!tab) return { error: 'tab' }
    const judged = judgeTyped(text)
    if (judged.error) return judged
    tab.asked = true                                      // 주소 칸에 친 주소 — 파일이면 키가 앱 문서에 있어도 받는다
    return (await loadOrReport(tab, judged.url)) || { ok: true }
  }

  function move({ id, index } = {}) {
    const tab = find(id)
    if (!tab || !Number.isInteger(index)) return { error: 'tab' }
    tabs.splice(tabs.indexOf(tab), 1)
    tabs.splice(Math.max(0, Math.min(index, tabs.length)), 0, tab)
    changed(true)
    return { ok: true }
  }

  // 화면이 보낸 보이는 칸들의 자리(D196) — 구획마다 고른 웹 칸 하나씩이다. 자리(CSS px)는 앱 창의 확대 비율을 곱해 DIP 로 바꾼다(앱의
  // 확대를 바꿔도 뷰가 제자리에 있다). 통째로 갈아 끼우므로 목록에 없는 칸은 숨는다. 셸이 모르는 id 는 그대로 두되 어느 뷰도 보이지 않는다.
  // 되살린 칸이 처음 보이게 되면 이때 싣는다(고른 칸이 아니라 보이는 칸이 싣는 단위다 — 보이지 않는 되살린 칸은 프로세스도 없다).
  function setViews({ views } = {}) {
    const win = getWindow()
    const next = policy.parseViews(views, win ? win.webContents.getZoomFactor() : 1)
    if (!next) return { error: 'bounds' }
    placements = next
    for (const id of opening) if (!next.has(id)) opening.delete(id)
    for (const id of next.keys()) {
      const tab = find(id)
      // 세션을 기다리는 사이에 다시 오는 views(자리가 조금씩 바뀔 때마다 온다)가 같은 칸을 두 번 싣지 않게 한 번 시작한 칸은 건너뛴다. 덮인 칸은
      // 상태가 되살린 채 그대로라 다시 싣지 않고, 실패하면 이 칸이 자리에서 빠졌다 돌아올 때까지 다시 해 보지 않는다(Reload 는 따로 다시 한다).
      if (!tab || tab.state !== 'restored' || tab.cover || opening.has(id)) continue
      opening.add(id)
      load(tab, tab.url).catch((err) => {
        note('warn', 'could not open', { tab: tab.id, code: err && err.code })
        setNotice(tab, { kind: 'profile' })
      })
    }
    layout()
    return { ok: true }
  }

  function setOverlay({ open } = {}) {
    overlay = open === true
    layout()
    return { ok: true }
  }

  // 사람이 도구 줄 메뉴에서 고른 Open in system browser(D193) — 셸이 시스템 브라우저를 여는 길은 이것과 창의 Google 로그인(D506, `signin.js`)
  // 둘이다. 보이는 주소(덮였으면 덮개의 주소, 아니면 페이지의 지금 주소)를 기본 브라우저로 — http(s) 만이다(D189 6).
  function openOutside(tab) {
    const url = tab.cover ? tab.cover.url : hasPage(tab) ? pageUrl(tab) : tab.url
    if (!/^https?:\/\//i.test(url || '')) return { error: 'scheme' }
    shell.openExternal(url).catch(() => {})
    note('info', 'opened outside', { tab: tab.id })
    return { ok: true }
  }

  // Settings › Browser 의 Clear browsing data — 화면이 사람에게 확인을 받은 뒤 부른다(PRD §5.4). 묻기를 거절로 닫고, 칸 · 자식 창을
  // 거두고(페이지가 지우는 사이 저장소에 다시 쓰지 않게 — beforeunload 를 묻지 않는다, 사람이 지우기를 골랐다), 끝난 내려받기의 줄을
  // 빼고, 그 세션의 쿠키 · 저장소 · 캐시를 `clearData()` 로 지운 뒤 디스크에 적고, 탭 파일을 지운다. 받는 중인 내려받기는 그대로 둔다.
  // 프로필이 아직 없으면(웹 칸을 연 적이 없다) 지울 것이 없다.
  async function clearBrowsingData() {
    for (const prompt of [...prompts]) settle(prompt, false, 'cleared')
    for (const tab of [...tabs]) {
      const wc = live(tab) ? tab.wc : null
      removeTab(tab, { force: true })
      if (wc && !wc.isDestroyed()) wc.close()
    }
    placements = new Map()
    downloads = downloads.filter((row) => row.state === 'progressing')
    layout()
    changed()
    let failed = false
    if (browserSession || plainProfile()) {
      try {
        const ses = await ensureSession()
        await ses.clearData()
        await ses.cookies.flushStore()
      } catch (err) {
        failed = true
        note('warn', 'browsing data not cleared', { code: err && err.code })
      }
    }
    await dropTabFile()
    if (!failed) note('info', 'browsing data cleared')
    changed()
    return failed ? { error: 'profile' } : { ok: true }
  }

  // Settings › Browser 의 설정 — 지금은 되살리기 하나(Q4). 끄면 탭 파일을 지우고 다시 쓰지 않으며, 켜면 지금의 칸을 적는다. 설정을 적을
  // 프로필을 준비하지 못하면 바꾸지 않는다.
  async function changeSettings({ restoreTabs } = {}) {
    if (typeof restoreTabs !== 'boolean') return { error: 'settings' }
    try {
      await ensureProfile()
      await writeAtomic(path.join(profileDir, SETTINGS_FILE), policy.serializeSettings({ ...settings, restoreTabs }))
    } catch (err) {
      note('warn', 'settings not written', { code: err && err.code })
      return { error: 'profile' }
    }
    settings = { ...settings, restoreTabs }
    note('info', 'settings changed', { kind: restoreTabs ? 'restore-on' : 'restore-off' })
    if (restoreTabs) schedulePersist()
    else await dropTabFile()
    changed()
    return { ok: true }
  }

  const withTab = (fn) => (payload) => {
    const tab = find(payload.id)
    return tab ? fn(tab) : { error: 'tab' }
  }

  // 보낸 쪽이 앱 창의 최상위 앱 문서가 아니면 거절한다(D148 의 문) — `browser:*` 는 모두 이것을 지난다
  const guarded = (fn) => (event, payload) => {
    if (!isAppSender(event)) throw new Error('not allowed')
    restore()
    return fn(payload && typeof payload === 'object' && !Array.isArray(payload) ? payload : {})
  }
  ipcMain.handle(CHANNELS.list, guarded(() => snapshot()))
  ipcMain.handle(CHANNELS.create, guarded((p) => create(p)))
  ipcMain.handle(CHANNELS.close, guarded(withTab((tab) => {
    closeTab(tab)
    return { ok: true }
  })))
  ipcMain.handle(CHANNELS.navigate, guarded((p) => navigate(p)))
  ipcMain.handle(CHANNELS.back, guarded(withTab((tab) => {
    back(tab)
    return { ok: true }
  })))
  ipcMain.handle(CHANNELS.forward, guarded(withTab((tab) => {
    forward(tab)
    return { ok: true }
  })))
  ipcMain.handle(CHANNELS.reload, guarded(withTab(async (tab) => {
    try {
      await reload(tab)
    } catch (err) {
      note('warn', 'could not open', { tab: tab.id, code: err && err.code })
      setNotice(tab, { kind: 'profile' })
      return { error: 'profile' }
    }
    return { ok: true }
  })))
  ipcMain.handle(CHANNELS.stop, guarded(withTab((tab) => {
    tab.asked = false                                     // 멈춘 이동은 문서가 되지 않는다 — 사람이 연 주소의 몫도 거둔다
    if (live(tab)) tab.wc.stop()
    return { ok: true }
  })))
  ipcMain.handle(CHANNELS.move, guarded((p) => move(p)))
  ipcMain.handle(CHANNELS.views, guarded((p) => setViews(p)))
  ipcMain.handle(CHANNELS.overlay, guarded((p) => setOverlay(p)))
  ipcMain.handle(CHANNELS.openOutside, guarded(withTab(openOutside)))
  // 묻는 띠의 Allow · Block — 사람이 누른 답. 이미 닫힌 묻기(시간 넘김 · 칸 닫힘)면 'prompt'.
  ipcMain.handle(CHANNELS.permission, guarded(({ requestId, allow }) => {
    const prompt = policy.isPromptId(requestId) ? prompts.find((p) => p.id === requestId) : null
    if (!prompt) return { error: 'prompt' }
    settle(prompt, allow === true, 'person')
    return { ok: true }
  }))
  ipcMain.handle(CHANNELS.dialog, guarded((p) => answerDialog(p)))
  ipcMain.handle(CHANNELS.download, guarded((p) => downloadAction(p)))
  ipcMain.handle(CHANNELS.clearData, guarded(() => clearBrowsingData()))
  ipcMain.handle(CHANNELS.settings, guarded((p) => changeSettings(p)))

  // 앱 문서가 바뀌거나 무너졌다 — 뷰의 자리는 앱 문서가 정하므로 모두 숨긴다(페이지는 산 채로 둔다). 새 앱 문서가 `views` 로 보이는 칸들의
  // 자리를 다시 보낸다(D196). 화면이 아직 부르지 않았으면 칸이 없다.
  function hideAll() {
    if (!restored) return
    placements = new Map()
    opening.clear()
    overlay = false
    layout()
    changed()
  }

  // 끝낼 때(창 닫기 · 업데이트 설치의 두 번째 단계 앞) — 미뤄 둔 탭 파일을 쓰고 쿠키 저장소를 디스크에 적는다. 값을 읽지 않는다.
  // 둘을 같이 돌리고 짧은 상한 안에서 기다린다. 이 뒤로는 칸이 거둬져도 탭 파일을 다시 쓰지 않는다(빈 목록으로 덮지 않게).
  async function flush() {
    quitting = true
    clearTimeout(persistTimer)
    persistTimer = null
    const tabsWritten = writeSoon()
    const cookiesWritten = browserSession
      ? browserSession.cookies.flushStore().catch((err) => note('warn', 'cookie flush failed', { code: err && err.code }))
      : null
    await Promise.race([Promise.all([tabsWritten, cookiesWritten]), delay(FLUSH_CAP_MS)])
  }

  return { hideAll, flush, snapshot, openFromApp }
}

module.exports = { createBrowserTabs, CHANNELS }
