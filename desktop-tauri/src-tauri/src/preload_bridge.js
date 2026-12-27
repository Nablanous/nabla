// preload 브리지(D148)의 Tauri 판 — 화면에 `window.nabla.desktop` 하나만 내놓는다. 채널 이름 · 넘기는 꼴 · 정규화는 `desktop/src/preload.js` 와 같다.
// 셸은 이 글을 주 웹뷰(`main`)에만 싣는다(웹 칸 · 자식 창은 Tauri 밖의 WebView2 라 이 글도 Tauri 의 IPC 도 없다, D189). Windows 의 WebView2 는
// 하위 프레임(엔진 iframe, D659)에서도 이 글을 돌리므로, 최상위 앱 문서(`http://127.0.0.1:<포트>/`)가 아니면 아무것도 걸지 않고 열쇠도 쓰지
// 않는다 — 셸은 모든 요청에서 보낸 쪽과 열쇠를 다시 잰다(`security::is_app_sender`).
// 셸이 미는 것(`updater:status` · `browser:state` · `browser:focusAddress` · `browser:reveal` · `unsaved:request` · `keep-awake:state`)은
// `__NABLA_DESKTOP_PUSH__` 로 들어온다.
;(() => {
  'use strict'
  if (window.top !== window.self) return
  if (location.protocol !== 'http:' || location.hostname !== '127.0.0.1' || location.pathname !== '/') return
  if (Object.prototype.hasOwnProperty.call(window, 'nabla')) return

  const INFO = __NABLA_INFO__
  // 셸이 실행마다 지은 열쇠 — 이 글에만 구워지고, 최상위 프레임의 브리지만 요청 머리에 싣는다. 하위 프레임의 이 글은 위에서 이미 돌아갔다.
  const KEY = __NABLA_KEY__

  // Tauri 의 IPC 는 이 글보다 늦게 실린다 — 부를 때마다 찾는다
  const invoke = (channel, ...args) => {
    const internals = window.__TAURI_INTERNALS__
    if (!internals || typeof internals.invoke !== 'function') return Promise.reject(new Error('the shell bridge is not ready'))
    return internals.invoke('nabla_ipc', { channel, args }, { headers: { 'Nabla-Bridge-Key': KEY } })
  }

  const listeners = new Map()
  const on = (channel, listener) => {
    if (!listeners.has(channel)) listeners.set(channel, new Set())
    listeners.get(channel).add(listener)
    return () => { listeners.get(channel).delete(listener) }
  }
  Object.defineProperty(window, '__NABLA_DESKTOP_PUSH__', {
    value: (channel, payload) => {
      for (const listener of [...(listeners.get(channel) || [])]) {
        try {
          listener(payload)
        } catch {
          // 화면의 듣는 쪽이 던져도 다른 듣는 쪽에는 간다
        }
      }
    },
  })

  // 백엔드의 판은 셸이 준비 확인 때 받은 `/health` 의 것이다 — 문서가 뜬 뒤 한 번 묻는다(화면은 Settings 에서야 읽는다)
  let backendVersion = null
  invoke('desktop:info').then((info) => {
    if (info && typeof info.backendVersion === 'string') backendVersion = info.backendVersion
  }, () => {})

  const idOf = (id) => (typeof id === 'string' ? id : null)
  const textOf = (text) => (typeof text === 'string' ? text : '')
  const UNSAVED_KINDS = ['query', 'save', 'discard']

  function plain(answer) {
    try {
      const text = JSON.stringify(answer === undefined ? null : answer)
      return text === undefined ? null : JSON.parse(text)
    } catch {
      return { error: 'unreadable answer' }
    }
  }

  const subscribe = (channel, map = (payload) => payload) => (callback) => {
    if (typeof callback !== 'function') return () => {}
    return on(channel, (payload) => callback(map(payload)))
  }
  const idPayload = (payload) => (payload && typeof payload.id === 'string' ? payload.id : null)

  const desktop = {
    version: INFO.version || null,
    get backendVersion() { return backendVersion },
    engineVersion: INFO.engineVersion || null,
    platform: INFO.platform,
    // 이 셸은 운영체제의 제목 줄을 그대로 쓴다(창 컨트롤 오버레이가 없다) — 화면은 제목 줄 여백을 두지 않는다
    titleBarOverlay: false,
    setTitleBarTheme: (theme) => invoke('window:theme', { theme: theme === 'dark' ? 'dark' : 'light' }),
    getStatus: () => invoke('updater:getStatus'),
    onStatus: subscribe('updater:status'),
    check: () => invoke('updater:check'),
    download: () => invoke('updater:download'),
    updateAndRestart: () => invoke('updater:updateAndRestart'),
    quitAndInstall: (options) => invoke('updater:quitAndInstall', { confirmed: (options && options.confirmed) || false }),
    dismissJustUpdated: () => invoke('updater:dismissJustUpdated'),
    keepAwake: {
      getState: () => invoke('keep-awake:get'),
      setEnabled: (enabled) => invoke('keep-awake:enabled', { enabled: typeof enabled === 'boolean' ? enabled : null }),
      setWorking: (working) => invoke('keep-awake:working', { working: typeof working === 'boolean' ? working : null }),
      onState: subscribe('keep-awake:state'),
    },
    unsaved: {
      respond: (handler) => {
        if (typeof handler !== 'function') return () => {}
        return on('unsaved:request', async (request) => {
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
            await invoke('unsaved:answer', { id, kind, answer: plain(answer) })
          } catch {
            // 셸이 이미 기다림을 접었다 - 답할 곳이 없다
          }
        })
      },
    },
    signIn: { openBrowser: (url) => invoke('signin:openBrowser', { url: textOf(url) }) },
    planSignIn: { openSignIn: (url) => invoke('plan:openSignIn', { url: textOf(url) }) },
    upgrade: { open: () => invoke('plan:openUpgrade') },
    agentSignIn: { openPage: (url) => invoke('agent-login:openPage', { url: textOf(url) }) },
    browser: {
      list: () => invoke('browser:list'),
      create: (options) => invoke('browser:create', { text: textOf(options && options.text) }),
      close: (id) => invoke('browser:close', { id: idOf(id) }),
      navigate: (id, text) => invoke('browser:navigate', { id: idOf(id), text: textOf(text) }),
      back: (id) => invoke('browser:back', { id: idOf(id) }),
      forward: (id) => invoke('browser:forward', { id: idOf(id) }),
      reload: (id) => invoke('browser:reload', { id: idOf(id) }),
      stop: (id) => invoke('browser:stop', { id: idOf(id) }),
      move: (id, index) => invoke('browser:move', { id: idOf(id), index: Number.isInteger(index) ? index : null }),
      views: (rows) => invoke('browser:views', {
        views: Array.isArray(rows) ? rows.slice(0, 16).map((r) => ({
          id: idOf(r && r.id), x: r && r.x, y: r && r.y, width: r && r.width, height: r && r.height,
        })) : [],
      }),
      overlay: (open) => invoke('browser:overlay', { open: open === true }),
      openOutside: (id) => invoke('browser:openOutside', { id: idOf(id) }),
      permission: (requestId, allow) => invoke('browser:permission', { requestId: idOf(requestId), allow: allow === true }),
      dialog: (dialogId, answer) => invoke('browser:dialog', {
        dialogId: idOf(dialogId), ok: Boolean(answer && answer.ok === true), text: textOf(answer && answer.text),
        block: Boolean(answer && answer.block === true),
      }),
      download: (downloadId, action) => invoke('browser:download', { downloadId: idOf(downloadId), action: textOf(action) }),
      clearData: () => invoke('browser:clearData'),
      settings: (patch) => invoke('browser:settings', {
        restoreTabs: patch && typeof patch.restoreTabs === 'boolean' ? patch.restoreTabs : null,
      }),
      onState: subscribe('browser:state'),
      onFocusAddress: subscribe('browser:focusAddress', idPayload),
      onReveal: subscribe('browser:reveal', idPayload),
    },
  }

  Object.freeze(desktop.keepAwake)
  Object.freeze(desktop.unsaved)
  Object.freeze(desktop.signIn)
  Object.freeze(desktop.planSignIn)
  Object.freeze(desktop.upgrade)
  Object.freeze(desktop.agentSignIn)
  Object.freeze(desktop.browser)
  Object.defineProperty(window, 'nabla', { value: Object.freeze({ desktop: Object.freeze(desktop) }), enumerable: true })
})()
