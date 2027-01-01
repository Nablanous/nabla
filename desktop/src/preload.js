'use strict'
// preload 브리지(D148) — 화면에 `window.nabla.desktop` 하나만 내놓는다. 창이 부르는 IPC 는 업데이터의 다섯(`updater:*` - 상태 읽기 ·
// 확인 · 다운로드 · `Update and restart`(D489) · 설치, 셸이 보낸 쪽이 앱 문서인지 본다)과 판 정보 `desktop:info`(판 문자열 셋 — 앱 · 백엔드 · 이 앱이
// 싣는 채팅 엔진(D659) — 만 돌려주어 확인 없이 답한다), 웹 탭의 `browser:*`(D188 — 업데이터와 같은 문을 지난다), 저장하지 않은 작업의 답 `unsaved:answer`(D492 - 같은 문),
// 절전 방지의 `keep-awake:*`(WP49 - 같은 문), 작은 창의 단축키 `quick-window:get` · `quick-window:set`(D841 - 같은 문, 셸이 아는 키만 받는다), Google · Connect 로그인 `signin:*`(D506 - 같은 문, 주소는 셸이 다시 검증한다), Nabla 계정 로그인 `plan:openSignIn`(D664 - 같은 문,
// 주소는 셸이 계정 인증 출처에 다시 댄다), Pro 업그레이드 페이지 `plan:openUpgrade`(같은 문, 주소는 셸의 고정값 하나), 앱 안 로그인 카드의 승인 페이지
// `agent-login:openPage`(D640 - 같은 문, 주소는 셸이 벤더 허용 목록에 다시 댄다), 숨긴 제목 줄의 창 컨트롤 색 `window:theme`(같은 문, `light` · `dark` 만), 사람이 누른 페어링 링크를 가져가는
// `pair:take`(D725 - 같은 문, 인자 없음)다. 셸이 미는 것은 `updater:status` · `browser:state` · `browser:focusAddress` · `browser:reveal` · `unsaved:request` · `keep-awake:state` ·
// `quick-window:open` · `pair:arrived` · `settings:open`(D832 - 맥의 메뉴) 다.
// sandbox 아래의 preload 는 다른 파일을 require 하지 못한다 — 이 파일 하나로 둔다. 웹 탭의 페이지에는 preload 가 없다(D189).
const { contextBridge, ipcRenderer } = require('electron')

let info = null
try {
  info = ipcRenderer.sendSync('desktop:info')
} catch {
  // 셸이 답하지 않으면 판을 모르는 채로 둔다
}

// 화면이 넘기는 값은 정해진 꼴로만 셸에 간다 — 칸 · 묻기 · 내려받기의 id · 사람이 친 글 · 동작 이름 · 숫자 · 참거짓
const idOf = (id) => (typeof id === 'string' ? id : null)
const textOf = (text) => (typeof text === 'string' ? text : '')

// 저장하지 않은 작업을 묻는 세 가지(D492) - 셸의 `unsaved.js` 의 KINDS 와 같다. 그 밖의 물음은 듣지 않는다.
const UNSAVED_KINDS = ['query', 'save', 'discard']

// 화면의 답은 평범한 자료만 셸에 간다 - 함수 · 순환 · 클래스는 JSON 으로 한 번 거르고, 거를 수 없으면 오류 한 줄이 된다(셸은 읽을 수 없는 답을 답이 없는 것으로 본다)
function plain(answer) {
  try {
    const text = JSON.stringify(answer === undefined ? null : answer)
    return text === undefined ? null : JSON.parse(text)
  } catch {
    return { error: 'unreadable answer' }
  }
}

contextBridge.exposeInMainWorld('nabla', {
  desktop: {
    version: (info && info.version) || null,
    backendVersion: (info && info.backendVersion) || null,
    // 이 앱이 싣는 채팅 엔진의 판(D659, 엔진 층의 매니페스트 — `<서버 판>-nabla.<포크 커밋>`). 엔진 층이 없는 판은 null
    engineVersion: (info && info.engineVersion) || null,
    // 숨긴 제목 줄의 꼴(`window-theme.js` 의 windowTitlebarOptions 와 같은 판정) — 판 정보 `desktop:info` 에 싣지 않고 preload 의 process 에서 읽는다
    platform: process.platform,
    titleBarOverlay: process.platform === 'win32',
    setTitleBarTheme: (theme) => ipcRenderer.invoke('window:theme', { theme: theme === 'dark' ? 'dark' : 'light' }),
    getStatus: () => ipcRenderer.invoke('updater:getStatus'),
    onStatus: (callback) => {
      if (typeof callback !== 'function') return () => {}
      const listener = (_event, status) => callback(status)
      ipcRenderer.on('updater:status', listener)
      return () => ipcRenderer.removeListener('updater:status', listener)
    },
    check: () => ipcRenderer.invoke('updater:check'),
    download: () => ipcRenderer.invoke('updater:download'),
    // 사람의 클릭 한 번으로 받고 이어서 설치한다(D489) — 곧바로 상태를 돌려주고 이후는 `onStatus` 가 말한다. 도는 일이 있으면 셸이 설치하지 않고 보류한다
    updateAndRestart: () => ipcRenderer.invoke('updater:updateAndRestart'),
    // confirmed — 사람이 본 목록 {runs: [id], terminals: [id], engine: [스레드#run], unchecked: n}(n 은 본 "확인하지 못한 채팅 엔진의 차례" 수).
    // 셸이 다시 세어 그 밖의 일이 돌면 설치를 보류한다
    quitAndInstall: (options) => ipcRenderer.invoke('updater:quitAndInstall', { confirmed: (options && options.confirmed) || false }),
    // 도는 대화가 걸음을 마치기를 기다리는 동안(D903 결정 4) — 바로 재시작하거나 기다리기와 설치를 물린다
    restartNow: () => ipcRenderer.invoke('updater:restartNow'),
    cancelRestart: () => ipcRenderer.invoke('updater:cancelRestart'),
    dismissJustUpdated: () => ipcRenderer.invoke('updater:dismissJustUpdated'),
    // 설치본만 지원한다. working 은 Running · Waiting 세션이 하나라도 있는가의 합성값이며, 차단기의 실제 상태는 셸이 돌려준다.
    keepAwake: {
      getState: () => ipcRenderer.invoke('keep-awake:get'),
      setEnabled: (enabled) => ipcRenderer.invoke('keep-awake:enabled', { enabled: typeof enabled === 'boolean' ? enabled : null }),
      setWorking: (working) => ipcRenderer.invoke('keep-awake:working', { working: typeof working === 'boolean' ? working : null }),
      onState: (callback) => {
        if (typeof callback !== 'function') return () => {}
        const listener = (_event, state) => callback(state)
        ipcRenderer.on('keep-awake:state', listener)
        return () => ipcRenderer.removeListener('keep-awake:state', listener)
      },
    },
    // 작은 창(D841) — 어느 앱에서나 부르는 단축키를 고른다. 상태는 {shortcut, choices: [{value, label}], taken}(taken - 다른 앱이 쥐고 있다)이고, 고르지 못한 키는
    // `refused` 로 돌아온다. onOpen 은 작은 창이 이 창에서 열어 달라고 한 것({threadId} · {place} · 빈 것)을 받는다.
    quickWindow: {
      getState: () => ipcRenderer.invoke('quick-window:get'),
      setShortcut: (shortcut) => ipcRenderer.invoke('quick-window:set', { shortcut: typeof shortcut === 'string' ? shortcut : null }),
      onOpen: (callback) => {
        if (typeof callback !== 'function') return () => {}
        const listener = (_event, request) => callback(request || {})
        ipcRenderer.on('quick-window:open', listener)
        return () => ipcRenderer.removeListener('quick-window:open', listener)
      },
    },
    // 저장하지 않은 작업(D492) — 셸이 창을 닫거나 끝내거나 새로고침하거나 업데이트를 설치하기 전에 화면에 묻는다. 화면은 응답기 하나를 건다: handler(kind) 가
    // 'query'(저장하지 않은 항목의 목록) · 'save'(저장할 수 있는 것을 저장) · 'discard'(버리기로 한 것의 정리)에 평범한 자료로 답한다. 답은 셸이 낸 물음의 id 로만 간다.
    unsaved: {
      respond: (handler) => {
        if (typeof handler !== 'function') return () => {}
        const listener = async (_event, request) => {
          const id = idOf(request && request.id)
          const kind = textOf(request && request.kind)
          if (!id || !UNSAVED_KINDS.includes(kind)) return
          let answer
          try {
            answer = await handler(kind)
          } catch (err) {
            answer = { error: String((err && err.message) || err).slice(0, 200) }
          }
          try {
            await ipcRenderer.invoke('unsaved:answer', { id, kind, answer: plain(answer) })
          } catch {
            // 셸이 이미 기다림을 접었다(상한이 지났다) - 답할 곳이 없다
          }
        }
        ipcRenderer.on('unsaved:request', listener)
        return () => ipcRenderer.removeListener('unsaved:request', listener)
      },
    },
    // Google · Connect 로그인(D506) - 주소는 셸이 검증해 시스템 브라우저로 연다. 서버에서 성공을 확인한 창은 인자 없이 포커스만 요청한다.
    signIn: {
      openBrowser: (url) => ipcRenderer.invoke('signin:openBrowser', { url: textOf(url) }),
      focusWindow: () => ipcRenderer.invoke('signin:focusWindow'),
    },
    // Nabla 계정 로그인(D664) — Settings › Plan 이 받은 로그인 주소를 셸이 검증해 시스템 브라우저로 연다. 답은 { ok, error? } 이고, 결과(라이선스)는 창이 서버에 묻는다.
    planSignIn: {
      openSignIn: (url) => ipcRenderer.invoke('plan:openSignIn', { url: textOf(url) }),
    },
    // Pro 업그레이드 페이지 — 화면의 `Upgrade your plan` 이 부른다. 주소는 넘기지 않는다(셸이 고정 주소 하나를 시스템 브라우저로 연다). 답은 { ok, error? } 다.
    upgrade: {
      open: () => ipcRenderer.invoke('plan:openUpgrade'),
    },
    // 공급자 결제 페이지 — 화면의 `Open billing` 이 공급자 이름만 넘긴다(셸이 고정 표의 주소를 시스템 브라우저로 연다). 답은 { ok, error? } 다.
    billing: {
      open: (vendor) => ipcRenderer.invoke('account:openBilling', { vendor: textOf(vendor) }),
    },
    // 사람이 누른 페어링 링크(D725) — take() 는 셸이 든 링크를 한 번만 준다(없으면 빈 글). 새 링크가 오면 onArrived 가 내용 없이 알린다.
    pairLink: {
      take: () => ipcRenderer.invoke('pair:take'),
      onArrived: (callback) => {
        if (typeof callback !== 'function') return () => {}
        const listener = () => callback()
        ipcRenderer.on('pair:arrived', listener)
        return () => ipcRenderer.removeListener('pair:arrived', listener)
      },
    },
    // 메뉴 막대의 Settings…(D832, 맥에만 있다) — 사람이 고르면 셸이 내용 없이 알리고 화면이 제 Settings 를 연다.
    menu: {
      onSettings: (callback) => {
        if (typeof callback !== 'function') return () => {}
        const listener = () => callback()
        ipcRenderer.on('settings:open', listener)
        return () => ipcRenderer.removeListener('settings:open', listener)
      },
    },
    // 앱 안 로그인 카드의 승인 페이지(D640) — 벤더 CLI 가 찍은 주소를 셸이 허용 목록에 다시 대고 시스템 브라우저로 연다(웹 칸 · 탭 파일 밖). 답은 { ok, error? } 다.
    agentSignIn: {
      openPage: (url) => ipcRenderer.invoke('agent-login:openPage', { url: textOf(url) }),
    },
    // Connect Apps 의 앱 로그인 페이지(D861) - 서버가 지은 로그인 주소를 셸이 다시 보고 시스템 브라우저로 연다(웹 칸 · 탭 파일 밖). 답은 { ok, error? } 다.
    appSignIn: {
      openPage: (url) => ipcRenderer.invoke('app-signin:openPage', { url: textOf(url) }),
    },
    // Chat 의 웹 탭(D188) — 칸 하나가 셸의 WebContentsView 하나다. 주소는 친 글 그대로 보내고 판정은 셸이 한다. 상태는 셸이 통째로 민다.
    browser: {
      list: () => ipcRenderer.invoke('browser:list'),
      create: (options) => ipcRenderer.invoke('browser:create', { text: textOf(options && options.text) }),
      close: (id) => ipcRenderer.invoke('browser:close', { id: idOf(id) }),
      navigate: (id, text) => ipcRenderer.invoke('browser:navigate', { id: idOf(id), text: textOf(text) }),
      back: (id) => ipcRenderer.invoke('browser:back', { id: idOf(id) }),
      forward: (id) => ipcRenderer.invoke('browser:forward', { id: idOf(id) }),
      reload: (id) => ipcRenderer.invoke('browser:reload', { id: idOf(id) }),
      stop: (id) => ipcRenderer.invoke('browser:stop', { id: idOf(id) }),
      move: (id, index) => ipcRenderer.invoke('browser:move', { id: idOf(id), index: Number.isInteger(index) ? index : null }),
      // 지금 보이는 웹 칸들과 그 자리(구획마다 고른 칸 하나, D196) — [{id, x, y, width, height}](CSS px)를 통째로 보낸다. 빈 배열은 모든
      // 뷰를 숨긴다. 상한(16)을 넘는 줄은 여기서 자르고, 자리의 판정과 앱 창의 확대 비율 곱하기는 셸이 한다.
      views: (rows) => ipcRenderer.invoke('browser:views', {
        views: Array.isArray(rows) ? rows.slice(0, 16).map((r) => ({
          id: idOf(r && r.id), x: r && r.x, y: r && r.y, width: r && r.width, height: r && r.height,
        })) : [],
      }),
      // 앱 위에 창 · 메뉴 · 팔레트가 떠 있다 — 보이는 뷰를 숨긴다(네이티브 뷰는 HTML 위에 그려진다)
      overlay: (open) => ipcRenderer.invoke('browser:overlay', { open: open === true }),
      openOutside: (id) => ipcRenderer.invoke('browser:openOutside', { id: idOf(id) }),
      // 마이크 · 카메라 묻기의 답(BT3) — 사람이 띠에서 누른 Allow(true) · Block(false). 허락은 그 요청 한 번이다.
      permission: (requestId, allow) => ipcRenderer.invoke('browser:permission', { requestId: idOf(requestId), allow: allow === true }),
      // 페이지의 alert · confirm · prompt 에 사람이 띠에서 한 답 — OK(true) · Cancel(false), prompt 의 글, "더 띄우지 않기"
      dialog: (dialogId, answer) => ipcRenderer.invoke('browser:dialog', {
        dialogId: idOf(dialogId), ok: Boolean(answer && answer.ok === true), text: textOf(answer && answer.text),
        block: Boolean(answer && answer.block === true),
      }),
      // 내려받기 표시의 동작 — cancel · show(폴더에서 보이기 — 열지 않는다) · dismiss(목록에서 빼기)
      download: (downloadId, action) => ipcRenderer.invoke('browser:download', { downloadId: idOf(downloadId), action: textOf(action) }),
      // Settings › Browser 의 Clear browsing data — 화면이 사람에게 확인을 받은 뒤에만 부른다
      clearData: () => ipcRenderer.invoke('browser:clearData'),
      // Settings › Browser 의 설정 — {restoreTabs} 만 셸에 간다
      settings: (patch) => ipcRenderer.invoke('browser:settings', {
        restoreTabs: patch && typeof patch.restoreTabs === 'boolean' ? patch.restoreTabs : null,
      }),
      onState: (callback) => {
        if (typeof callback !== 'function') return () => {}
        const listener = (_event, state) => callback(state)
        ipcRenderer.on('browser:state', listener)
        return () => ipcRenderer.removeListener('browser:state', listener)
      },
      // 페이지에 포커스가 있을 때의 Ctrl+L · 새 칸의 Ctrl+T — 화면이 {id} 칸이 든 구획의 주소 칸으로 포커스를 옮긴다(id 가 없으면 null)
      onFocusAddress: (callback) => {
        if (typeof callback !== 'function') return () => {}
        const listener = (_event, payload) => callback(payload && typeof payload.id === 'string' ? payload.id : null)
        ipcRenderer.on('browser:focusAddress', listener)
        return () => ipcRenderer.removeListener('browser:focusAddress', listener)
      },
      // 앱 문서의 링크 · 새 창을 셸이 웹 칸으로 열었다(D193) — 화면이 Chat 으로 가서 그 칸({id})을 고른다
      onReveal: (callback) => {
        if (typeof callback !== 'function') return () => {}
        const listener = (_event, payload) => callback(payload && typeof payload.id === 'string' ? payload.id : null)
        ipcRenderer.on('browser:reveal', listener)
        return () => ipcRenderer.removeListener('browser:reveal', listener)
      },
    },
  },
})
