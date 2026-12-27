// Chat 옆 pane 의 터미널 칸 — pane 트리의 앱 칸 종류 하나(features/browser/appTabs.js 에 `terminal` 로 붙는다, terminalPane.js). 칸 id(`at_<16 hex>`) → 붙을
// 터미널 세션과 그 칸의 이름표.
//
// 칸은 이미 서버에 있는 세션에 **붙기만** 한다(TerminalView 의 `sessionId`). 세션을 여는 것은 그 칸을 부른 쪽이다 — 지금은 에이전트 handoff 의 Approve(서버가
// 사람이 여는 에이전트 터미널과 같은 문으로 연다). 칸을 닫으면 그 세션을 먼저 닫고 서버가 닫았다고 답한 뒤에 칸을 뺀다: 사람이 승인해 이 창에서 띄운 에이전트이고,
// 뷰어 없이 남은 세션은 모델을 계속 부를 수 있다(D107) — 멈추지 못했는데 칸만 사라지면 보이지 않는 에이전트가 남는다. 살아 있으면 칸 안에서 한 번 묻는다. 칸은 이 창에만 있다 — 배치에 저장하지 않고(paneLayout.serializeLayout), 다시 붙는 길은 카드의 `Show terminal` 이다.
import { useSyncExternalStore } from 'react'
import { api } from '../../api.js'
import { errorText } from '../../lib/errorText.js'
import { forgetAppTab, setAppTab } from '../browser/appTabs.js'
import { activateTab, dropAppTab, placeAppTab } from '../browser/browserBridge.js'

export const TERMINAL_KIND = 'terminal'
const tabs = new Map()          // 칸 id → { id, sessionId, title, agent, agentId, handoffId, permissionMode, cwd, closing, stopping, closeError }
const listeners = new Set()
let snapshot = new Map()
const emit = () => { snapshot = new Map(tabs); for (const listener of listeners) listener() }

function mintTabId() {
  const bytes = new Uint8Array(8)
  globalThis.crypto.getRandomValues(bytes)
  return `at_${Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')}`
}

export const terminalTabFor = (sessionId) => [...tabs.values()].find((tab) => tab.sessionId === sessionId) || null

/** 세션 하나에 붙는 칸을 Chat 옆에 연다 — 같은 세션의 칸이 이미 있으면 그 칸을 고른다. 칸 id 를 돌려준다(세션 id 가 없으면 null). */
export function openTerminalTab({ sessionId, title = '', agent = null, agentId = null, handoffId = null, permissionMode = 'default', cwd = '' }) {
  if (typeof sessionId !== 'string' || !sessionId) return null
  const open = terminalTabFor(sessionId)
  if (open) { activateTab(open.id); return open.id }
  const id = mintTabId()
  const name = String(title || 'Terminal')
  tabs.set(id, { id, sessionId, title: name, agent, agentId, handoffId,
    permissionMode: permissionMode === 'bypass' ? 'bypass' : 'default', cwd: String(cwd || ''), closing: false, stopping: false, closeError: null })
  emit()
  setAppTab(id, { kind: TERMINAL_KIND, title: name })
  placeAppTab(id)
  return id
}

/** 닫기를 청한다 — 칸을 보이고 그 칸 안에서 묻는다(끝난 세션이면 칸이 바로 닫는다). 모르는 칸은 배치에서만 뺀다. */
export function requestCloseTerminalTab(id) {
  const tab = tabs.get(id)
  if (!tab) { forgetAppTab(id); dropAppTab(id); return }
  if (!tab.closing) { tabs.set(id, { ...tab, closing: true }); emit() }
  activateTab(id)
}

/** 닫기를 거둔다 — 칸은 그대로 남는다. */
export function keepTerminalTab(id) {
  const tab = tabs.get(id)
  if (!tab || !tab.closing || tab.stopping) return
  tabs.set(id, { ...tab, closing: false, closeError: null })
  emit()
}

/** 칸을 닫는다. `stop` 이면 세션을 **먼저** 닫고 서버가 닫았다고 답한 뒤에만(이미 끝난 세션의 404 도 같은 결과다) 칸을 뺀다 — 그 밖의
 *  실패(네트워크 · 5xx)면 에이전트가 아직 돌 수 있으니 칸과 닫기 확인을 남기고 까닭을 칸에 적는다(`closeError`, 다시 누르면 다시 닫는다).
 *  칸을 뺐으면 true. */
export async function closeTerminalTab(id, { stop = true } = {}) {
  const tab = tabs.get(id)
  if (stop && tab) {
    if (tab.stopping) return false
    tabs.set(id, { ...tab, stopping: true, closeError: null })
    emit()
    try {
      await api.closeTerminal(tab.sessionId)
    } catch (e) {
      if (e?.status !== 404) {
        const now = tabs.get(id)
        if (now) {
          tabs.set(id, { ...now, stopping: false, closing: true, closeError: errorText(e, { doing: `stop ${now.title}` }) })
          emit()
        }
        return false
      }
    }
  }
  if (tabs.has(id)) { tabs.delete(id); emit() }
  forgetAppTab(id)
  dropAppTab(id)
  return true
}

/** 칸 하나의 이름표(없으면 null) — 바뀔 때만 다시 그린다. */
export function useTerminalTab(id) {
  const all = useSyncExternalStore((listener) => { listeners.add(listener); return () => listeners.delete(listener) },
    () => snapshot, () => snapshot)
  return all.get(id) || null
}
