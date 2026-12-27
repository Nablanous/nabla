// 데스크톱 셸의 숨긴 제목 줄(Windows Window Controls Overlay · macOS hiddenInset) 상태와 여백을 동기화한다.
// 일반 웹 브라우저에서는 `window.nabla.desktop` 이 없어 아무 속성도 걸지 않는다(레이아웃 변화 0).
import { useSyncExternalStore } from 'react'

const DEFAULT_OVERLAY_RIGHT = 138
const DEFAULT_TITLEBAR_HEIGHT = 52
const MACOS_TITLEBAR_HEIGHT = 36
const INERT = Object.freeze({ mode: null, insetRight: 0, height: 0 })

const desktop = () => (typeof window !== 'undefined' && window.nabla && window.nabla.desktop) || null
const wco = () => (typeof navigator !== 'undefined' && navigator.windowControlsOverlay) || null

function measure() {
  const d = desktop()
  if (!d) return INERT
  if (d.titleBarOverlay) {
    const overlay = wco()
    if (overlay) {
      if (!overlay.visible) return { mode: 'wco', insetRight: 0, height: DEFAULT_TITLEBAR_HEIGHT }
      const rect = overlay.getTitlebarAreaRect()
      const insetRight = Math.max(0, Math.round(window.innerWidth - rect.width - rect.x))
      const height = Math.max(40, Math.round(rect.height || DEFAULT_TITLEBAR_HEIGHT))
      return { mode: 'wco', insetRight, height }
    }
    const full = typeof document !== 'undefined' && Boolean(document.fullscreenElement)
    return { mode: 'wco', insetRight: full ? 0 : DEFAULT_OVERLAY_RIGHT, height: DEFAULT_TITLEBAR_HEIGHT }
  }
  if (d.platform === 'darwin') {
    return { mode: 'inset', insetRight: 0, height: MACOS_TITLEBAR_HEIGHT }
  }
  return INERT
}

let current = INERT
let installed = false
const listeners = new Set()

function applyRoot(state) {
  if (typeof document === 'undefined') return
  const root = document.documentElement
  if (!state.mode) {
    delete root.dataset.desktopTitlebar
    root.style.removeProperty('--titlebar-right')
    root.style.removeProperty('--titlebar-height')
    return
  }
  root.dataset.desktopTitlebar = state.mode
  root.style.setProperty('--titlebar-right', `${state.insetRight}px`)
  root.style.setProperty('--titlebar-height', `${state.height}px`)
}

function refresh() {
  const next = measure()
  applyRoot(next)
  if (next.mode === current.mode && next.insetRight === current.insetRight && next.height === current.height) return
  current = Object.freeze(next)
  listeners.forEach((fn) => fn())
}

/** 루트 문서에 데스크톱 숨긴 제목 줄 속성과 여백 변수를 건다. 최상위 앱 문서에서만 한 번 부른다. */
export function installDesktopTitlebar() {
  refresh()
  if (installed || !current.mode || typeof window === 'undefined') return
  installed = true
  const overlay = wco()
  overlay?.addEventListener?.('geometrychange', refresh)
  window.addEventListener('resize', refresh)
  document.addEventListener('fullscreenchange', refresh)
}

const subscribe = (fn) => {
  listeners.add(fn)
  return () => listeners.delete(fn)
}
const snapshot = () => current

/** 데스크톱 숨긴 제목 줄 상태 `{ mode: 'wco' | 'inset' | null, insetRight, height }`. */
export function useDesktopTitlebar() {
  return useSyncExternalStore(subscribe, snapshot, () => INERT)
}

/** 주어진 요소 사각형(`rect`)이 창 오른쪽 위 오버레이(— □ ×)와 겹치는 가로 폭(px)과 상단 닿음 여부를 잰다. */
export function titlebarRightOverlap(rect, viewportWidth, titlebar) {
  if (!titlebar?.mode || !rect || (rect.width === 0 && rect.height === 0)) {
    return { atTop: false, insetRight: 0 }
  }
  const atTop = rect.top < Math.max(1, titlebar.height)
  if (!atTop || titlebar.insetRight <= 0) return { atTop, insetRight: 0 }
  const gapRight = Math.max(0, viewportWidth - rect.right)
  return { atTop: true, insetRight: Math.max(0, Math.ceil(titlebar.insetRight - gapRight)) }
}
