// 화면 테마 — Light · Dark · System(기본 Light). 정본은 설정(`GET/PUT /api/settings` 의 `theme` — 서버는 gitignore 된 config/ui.json 에 둔다)이고,
// 이 브라우저의 localStorage 사본(`nabla.theme`)은 첫 그리기 전에 index.html 의 짧은 스크립트가 `data-theme` 를 먼저 걸게 하는
// 데만 쓴다 — 그 스크립트가 없으면 라이트 기본 화면이 다크로 한 번 번쩍인다(또는 그 반대). 키 이름과 기본값은 그 스크립트와 같다.
//
// <html> 의 두 속성:
//   data-theme        — 실제로 칠하는 판(`light` · `dark`). index.css 의 `:root[data-theme="dark"]` 가 이것을 본다
//   data-theme-choice — 사용자가 고른 값(`light` · `dark` · `system`). System 이면 OS 의 밝기가 바뀔 때 data-theme 만 따라간다
import { useSyncExternalStore } from 'react'
import { api } from '../api.js'
import { readStored, writeStored } from './storage.js'

export const THEMES = ['light', 'dark', 'system']
export const THEME_LABELS = { light: 'Light', dark: 'Dark', system: 'System' }
export const DEFAULT_THEME = 'light'
export const THEME_KEY = 'nabla.theme'
const DARK_QUERY = '(prefers-color-scheme: dark)'

export const normalizeTheme = (v) => (THEMES.includes(v) ? v : DEFAULT_THEME)

function systemPrefersDark() {
  try { return !!window.matchMedia?.(DARK_QUERY).matches } catch { return false }
}

/** 고른 값 → 칠할 판. System 은 지금 OS 의 밝기를 읽는다. */
export const resolveTheme = (choice, prefersDark = systemPrefersDark()) => {
  const c = normalizeTheme(choice)
  return c === 'system' ? (prefersDark ? 'dark' : 'light') : c
}

let choice = normalizeTheme(readStored(THEME_KEY, DEFAULT_THEME))
const listeners = new Set()

function syncTitleBar(resolved) {
  const fn = typeof window !== 'undefined' && window.nabla?.desktop?.setTitleBarTheme
  if (typeof fn === 'function') Promise.resolve(fn(resolved)).catch(() => {})
}

function paint() {
  const root = document.documentElement
  const resolved = resolveTheme(choice)
  root.dataset.theme = resolved
  root.dataset.themeChoice = choice
  syncTitleBar(resolved)
}

/** 데스크톱 셸의 창 컨트롤 기호 색과 창 바탕을 현재 칠한 판(light · dark)에 맞춘다. */
export function syncDesktopTheme() {
  syncTitleBar(resolveTheme(choice))
}

/** 바로 칠하고 사본에 적는다. 서버 저장은 부르는 쪽(Settings)이 따로 한다 — 실패하면 다음 로드에 서버 값으로 돌아간다. */
export function applyTheme(next) {
  choice = normalizeTheme(next)
  writeStored(THEME_KEY, choice)
  paint()
  listeners.forEach((fn) => fn())
}

export const currentTheme = () => choice

let watching = false
/** OS 의 밝기가 바뀌면 System 을 고른 창만 다시 칠한다. 한 번만 건다. */
export function watchSystemTheme() {
  if (watching) return
  watching = true
  window.addEventListener('storage', (event) => {
    if (event.key !== THEME_KEY && event.key !== null) return
    // 큐에 쌓인 이벤트 뒤에 다른 쓰기·clear 가 있었을 수 있다. 지금 사본을 읽어 마지막 값으로 모으되 다시 쓰지 않는다.
    choice = normalizeTheme(readStored(THEME_KEY, DEFAULT_THEME))
    paint()
    listeners.forEach((fn) => fn())
  })
  let media = null
  try { media = window.matchMedia?.(DARK_QUERY) || null } catch { media = null }
  if (!media?.addEventListener) return
  media.addEventListener('change', () => { if (choice === 'system') paint() })
}

/** 설정 파일의 값으로 맞춘다 — 옛 서버(칸이 없다)나 읽기 실패면 사본을 그대로 둔다. */
export async function syncThemeFromSettings() {
  try {
    const s = await api.settings()
    if (typeof s?.theme === 'string') applyTheme(s.theme)
  } catch { /* 설정을 못 읽어도 화면은 사본의 판으로 돈다 */ }
}

const subscribe = (fn) => { listeners.add(fn); return () => listeners.delete(fn) }
/** 고른 값(`light` · `dark` · `system`)을 구독한다. */
export const useThemeChoice = () => useSyncExternalStore(subscribe, currentTheme, currentTheme)
