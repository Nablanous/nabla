'use strict'
// 숨긴 제목 줄(Window Controls Overlay · macOS hiddenInset)과 그 창 컨트롤(— □ ×) 기호 색을 화면 테마에 맞추는 `window:theme` 브리지.
// 부를 수 있는 것은 앱 창의 최상위 앱 문서(`isAppSender`)뿐이고 받는 값은 `light` · `dark` 둘이다 - 다른 IPC 와 같은 문(`guard`)을 지난다.
// 답은 참거짓 하나다(보낸 쪽이 아니거나 창이 없거나 값이 틀리면 false). electron 을 import 하지 않는 순수 모듈이라 node 시험(`desktop/test/titlebar.test.mjs`)이 잰다.

const CHANNELS = Object.freeze({ theme: 'window:theme' })

// Nabla 의 52px 머리 띠(`.pane-header` · Rail · Chat)와 같은 높이다.
const TITLEBAR_HEIGHT = 52
const TITLEBAR_THEME = Object.freeze({
  light: Object.freeze({ bg: '#ffffff', overlay: Object.freeze({ color: '#00000000', symbolColor: '#1d1d1f', height: TITLEBAR_HEIGHT }) }),
  dark: Object.freeze({ bg: '#090909', overlay: Object.freeze({ color: '#00000000', symbolColor: '#eef0f4', height: TITLEBAR_HEIGHT }) }),
})

function windowTitlebarOptions(platform) {
  // 첫 화면(`splash.js`)은 흰 바탕이다 - 기호도 라이트로 열고, 앱 문서가 뜨면 고른 테마를 `window:theme` 로 보낸다.
  if (platform === 'win32') return { titleBarStyle: 'hidden', titleBarOverlay: TITLEBAR_THEME.light.overlay }
  if (platform === 'darwin') return { titleBarStyle: 'hiddenInset', trafficLightPosition: { x: 14, y: 12 } }
  return {}
}

// `onTheme(bg)` 는 같은 테마를 따르는 다른 창(작은 창, `quick-window.js`)에 바탕색을 건넨다.
function createWindowThemeBridge({ ipcMain, isAppSender, getWindow, platform, onTheme = () => {} }) {
  const guard = (fn) => (event, payload) => (isAppSender(event) ? fn(payload) : false)
  ipcMain.handle(CHANNELS.theme, guard((payload) => {
    const win = getWindow()
    const theme = payload && payload.theme
    if (!win || (theme !== 'light' && theme !== 'dark')) return false
    const spec = TITLEBAR_THEME[theme]
    if (typeof win.setBackgroundColor === 'function') win.setBackgroundColor(spec.bg)
    if (platform === 'win32' && typeof win.setTitleBarOverlay === 'function') win.setTitleBarOverlay(spec.overlay)
    onTheme(spec.bg)
    return true
  }))
}

module.exports = { CHANNELS, TITLEBAR_HEIGHT, TITLEBAR_THEME, windowTitlebarOptions, createWindowThemeBridge }
