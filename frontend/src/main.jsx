import React from 'react'
import { createRoot } from 'react-dom/client'
import { installDesktopTitlebar } from './lib/desktopTitlebar.js'
import { installNewBuildReload } from './lib/newBuild.js'
import { syncDesktopTheme } from './lib/theme.js'
import { installUnloadGuard } from './lib/unloadGuard.js'
import { isQuickWindow } from './features/quick-window/quickWindow.js'
import './index.css'

// 저장하지 않은 작업의 떠남 보호(D492) — React 보다 먼저 건다. 셸이 첫 화면 직후에 물어도 응답기가 이미 있어야 한다(등록부는 비어 있으면 "잃을 것 없음" 이다).
installUnloadGuard()

const root = createRoot(document.getElementById('root'))
installDesktopTitlebar()
syncDesktopTheme()
installNewBuildReload()
// UI 글꼴의 첫 조각은 앱보다 먼저 청한다 - 첫 화면이 다른 글꼴로 섰다가 바뀌지 않게 한다(D843)
document.fonts?.load('14px "Pretendard Variable"').catch(() => {})
scheduleIdleFonts()
// 앱 묶음은 여기서 읽는다 - 진입점은 앱의 코드를 정적으로 싣지 않는다. 데스크톱의 작은 창(D841)은 Chat 하나만 든 제 화면을 연다
const app = isQuickWindow(window.location.search) ? import('./features/quick-window/QuickApp.jsx') : import('./App.jsx')
app.then(
  ({ default: App }) => root.render(<React.StrictMode><App /></React.StrictMode>),
  () => root.render(
    <div role="alert" className="flex h-screen flex-col items-center justify-center gap-3 p-6" data-testid="app-failed">
      <p className="text-sm text-err">Nabla didn&apos;t load</p>
      <button type="button" className="btn-secondary" onClick={() => window.location.reload()}>Reload</button>
    </div>,
  ),
)

/** 첫 페인트 밖 유휴 시간에 읽는 글꼴 - 모노의 500 · 700(400 · 600 은 index.css 에 있다)과 한글 모노(`@fontsource/nanum-gothic-coding`, ~1 MB) */
function scheduleIdleFonts() {
  const scheduleFont = window.requestIdleCallback
    ? (fn) => window.requestIdleCallback(fn, { timeout: 3000 })
    : (fn) => setTimeout(fn, 1500)
  scheduleFont(() => {
    import('@fontsource/jetbrains-mono/500.css').catch(() => {})
    import('@fontsource/jetbrains-mono/700.css').catch(() => {})
    // 개발 서버의 자동화 브라우저는 1 MB 의 한글 글꼴을 읽지 않는다
    if (import.meta.env.DEV && navigator.webdriver) return
    import('@fontsource/nanum-gothic-coding/korean-400.css').catch(() => {})
    import('@fontsource/nanum-gothic-coding/korean-700.css').catch(() => {})
  })
}
