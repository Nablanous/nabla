// 앱 칸(`at_<16 hex>` — pane 트리에서 화면이 쥔 셋째 칸, D196)의 종류 대장과 이름표.
//
// 칸 종류는 다른 기능이 붙인다(지금은 features/terminals 의 터미널 칸 — 에이전트 handoff 가 연다). 이 폴더는 그 칸을 놓고(browserBridge.placeAppTab) · 이름을 그리고
// (BrowserStrip) · 몸통을 그 pane 자리에 겹치고(BrowserChat) · 사람의 닫기를 그 종류에 넘길 뿐이다. 서버를 부르는 것은 종류를 붙인 기능이다 — features/browser 는
// api.js 도 다른 기능도 import 하지 않는다(tests/surface/test_browser_pane_layout.py). 종류는 그 기능의 모듈이 불릴 때 한 번 붙고 바뀌지 않는다.
import { useSyncExternalStore } from 'react'
import { dropAppTab } from './browserBridge.js'

const kinds = new Map()          // 종류 이름 → { Body, close, Icon }
const tabs = new Map()           // 칸 id → { kind, title }
const listeners = new Set()
let snapshot = new Map()
const emit = () => { snapshot = new Map(tabs); for (const listener of listeners) listener() }

/**
 * 칸 종류 하나를 붙인다. `Body({ tabId })` — 그 칸의 몸통(칸이 배치에 있는 동안 늘 마운트돼 있고 고른 칸일 때만 보인다), `close(tabId)` — 사람이 칸을 닫으려 할 때
 * (묻거나 바로 닫는 것은 종류가 정한다 — 닫을 때 `forgetAppTab` 과 `dropAppTab` 을 부른다), `Icon` — 탭 줄의 작은 표지(선택).
 */
export function registerAppTabKind(name, { Body, close, Icon = null }) {
  kinds.set(name, { Body, close, Icon })
  emit()
}

/** 칸의 이름표를 적는다(새 칸 · 이름 바뀜) — 종류가 칸을 놓기 전에 부른다. */
export function setAppTab(id, { kind, title }) {
  tabs.set(id, { kind, title: String(title || '') })
  emit()
}

/** 칸의 이름표를 지운다 — 칸이 닫힐 때. */
export function forgetAppTab(id) {
  if (tabs.delete(id)) emit()
}

/** 칸의 종류 — 모르는 칸(종류를 붙인 기능이 없다 · 이름표가 지워졌다)은 null. */
export const appTabKind = (id) => kinds.get(tabs.get(id)?.kind) || null

/** 사람이 앱 칸을 닫으려 한다 — 그 종류에 넘기고, 모르는 칸은 배치에서만 뺀다. */
export function closeAppTab(id) {
  const kind = appTabKind(id)
  if (kind?.close) kind.close(id)
  else { forgetAppTab(id); dropAppTab(id) }
}

/** 칸 id → `{ kind, title }` 의 지도(바뀔 때만 새 객체). */
export function useAppTabs() {
  return useSyncExternalStore((listener) => { listeners.add(listener); return () => listeners.delete(listener) },
    () => snapshot, () => snapshot)
}
