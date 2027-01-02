// 살아 있는 공용 데이터 — 도는 run(활동)과 로스터·모델 카탈로그를 **한 곳에서 한 번** 읽는다(D118 감사 F-13).
//
// 옛 화면은 같은 것을 탭마다 따로 읽었다. `/api/runs/active` 를 App·Chat·Agents·Runs 가 각자 3초마다(Chat 은
// keep-alive 라 숨어서도) 두드렸고, 탭을 옮길 때마다 로스터를 App·Chat·Agents·Runs·Build 가 각자 불러 한 번의
// 전환에 같은 요청이 서너 번 나갔다. 결과가 따로 도착하니 사이드바와 Chat 픽커가 잠깐씩 서로 다른 로스터를 보였다.
//
// 여기서는 모듈 수준 저장소를 `useSyncExternalStore` 로 나눠 준다 — Provider 를 두지 않는다. 트리 어디서 렌더돼도
// (테스트·단독 마운트 포함) 같은 값을 보고, 감싸는 것을 잊어 조용히 빈 값이 되는 경로가 없다.
//   · 활동: 켜 둔 구독자가 하나라도 있으면 3초마다 **한 번** 읽는다. 탭이 안 보이면 쉰다. 한 응답을 둘로 나눠 준다:
//       구성원(useLiveActivity) — 누가 일하는가·누가 기다리는가·어느 run 이 도는가. 사이드바·Chat 픽커·Agents 카드가 읽는다.
//       세부(useLiveRuns)       — run 목록 전체(elapsed·says·calls 포함). Runs 탭의 In progress 띠만 읽는다.
//     run 이 도는 동안 `elapsed` 는 3초마다 바뀐다. 한 벌로 주던 옛 판은 그때마다 새 객체를 내서 App 과 memo 되지 않은
//     keep-alive pane 전부가 다시 그려졌다 — "같으면 같은 객체" 가 유휴일 때만 섰다(V2-F-6). 이제 구성원은 구성원이
//     바뀔 때만 새 객체다.
//   · 로스터·모델: `refreshRegistry()` 가 둘을 같이 읽는다. 이미 도는 요청이 있으면 그 약속을 돌려준다
//     (한 커밋 안에서 여러 탭이 동시에 불러도 요청은 한 벌).
//   · API 키가 바뀌었다는 창 사건: `announceApiKeysChanged()` · `onApiKeysChanged()` — Settings › Connections 가 알리고, 키에 따라 달라지는 읽기가 받는다
//     (설계 어시스턴트 확장의 실행체 후보 저장소, C1-33 에 이 파일에서 그 확장으로 옮겼다 - 그 저장소는 `loadedStore` 를 쓴다).
import { useEffect, useMemo, useSyncExternalStore } from 'react'
import { api } from '../api.js'
import { publishAgentPictures } from './agentPictures.js'
import { followProjectPictures } from './projectPictures.js'
import { jobView, projectRows } from './projects.js'
import { diffActivity, runName } from './activityEvents.js'
import { personalRows } from './personalAgent.js'
import { hasWorkingSessions } from './keepAwakeActivity.js'
import { waitingRequestCount } from './appRequests.js'
import { waitingHandoffs } from '../features/agent-handoff/handoffModel.js'
import { approvalQueue } from './startApproval.js'
import { onForgetLastSeen } from './lastSeen.js'
import { AUDIT_MOST, AUDIT_PAGE, missesRows, sinceOf, withNewRows, withOlderRows } from './auditRows.js'
import { subscribeRouteGate } from './routeGate.js'
import { intervalWhileVisible, pageHidden } from './visiblePoll.js'
import { needsPaste } from './assistantWork.js'
import { decisionCount } from './waitingDecisions.js'

/* ── 첫 화면 문 ─────────────────────────────────────────────────── */
// 앱이 Chat 으로 열리면 Chat 의 런타임이 설 때까지(늦어도 `SHELL_DATA_WAIT_MS` 뒤까지) 셸 곁의 첫 읽기를 미룬다 - HTTP/1.1 은 한 서버에 연결이 6 개라 그동안은
// 엔진 상태 · 런타임 묶음 · 로그인 청이 먼저 쓴다. 문을 닫고 여는 것은 App 이다(`setShellDataOpen`). 닫힌 동안 App 은 제 주기 읽기에 `enabled` 를 거짓으로 넘기고,
// App 밖에서 서는 자리(레일의 사용량 캐시 읽기 · 절전 방지의 활동 자리 · 계정 메뉴의 등급)는 여기를 구독해 쉰다. 기본은 열림이라 App 밖(로비 · 시험)은 그대로다.
export const SHELL_DATA_WAIT_MS = 350
const shellGate = { open: true, listeners: new Set() }
export function setShellDataOpen(open) {
  if (shellGate.open === open) return
  shellGate.open = open
  for (const fn of [...shellGate.listeners]) fn()
}
const subscribeShellGate = (fn) => { shellGate.listeners.add(fn); return () => shellGate.listeners.delete(fn) }
/** 지금 열려 있는가 - 첫 효과는 렌더 때의 값보다 새 값을 읽어야 한다(App 은 렌더 뒤 첫 효과 앞에서 닫는다) */
export const shellDataOpenNow = () => shellGate.open
/** 열려 있는가를 구독한다 - 바뀌면 다시 그린다 */
export const useShellDataOpen = () => useSyncExternalStore(subscribeShellGate, shellDataOpenNow, shellDataOpenNow)

// 보이는 Routines 탭만 활동 주기에 정의를 읽는다. 쓰기보다 먼저 시작한 읽기는 커밋한 값을 덮지 않는다.
// 읽는 것은 Nabla 가 쥔 Routine 정의 둘뿐이다 - 에이전트 · 팀 Routine(`GET /api/automations/routines`)과 Hermes 에서 가져와 Nabla 가 돌리는
// Routine(`GET /api/hermes-import/status`). Hermes 원본 cron(인벤토리 `GET /api/automations?source=hermes`)은 Routines 에 세우지 않으므로 읽지도 않는다(D745).
const routines = { users: 0, listeners: new Set(), inflight: null,
  state: { definitions: [], loading: true, error: null } }
function publishRoutines(state) {
  const prev = routines.state
  const sameErr = (prev.error?.message ?? prev.error ?? null) === (state.error?.message ?? state.error ?? null)
  if (prev.loading === state.loading && sameErr && JSON.stringify(prev.definitions) === JSON.stringify(state.definitions)) return
  routines.state = state
  for (const fn of routines.listeners) fn()
}
export function refreshAgentRoutines(force = false) {
  if (!routines.users || (!force && document.visibilityState !== 'visible')) return Promise.resolve()
  if (!force && routines.inflight) return routines.inflight
  return readAgentRoutines()
}
function readAgentRoutines() {
  const request = Promise.allSettled([api.routines(), api.hermesRoutines()]).then(([agents, imported]) => {
    if (routines.inflight !== request) return
    const previous = routines.state.definitions
    const definitions = (result, was) => result.status === 'fulfilled'
      ? (Array.isArray(result.value?.routines) ? result.value.routines : [])
      : previous.filter(was)
    const agentRows = definitions(agents, (row) => row.runner === 'agent' || row.runner === 'team')
    const importedRows = definitions(imported, (row) => row.runner !== 'agent' && row.runner !== 'team')
    publishRoutines({ definitions: [...agentRows, ...importedRows], loading: false, error: agents.reason || imported.reason || null })
  }).finally(() => { if (routines.inflight === request) routines.inflight = null })
  routines.inflight = request
  return request
}
export function commitAgentRoutine(id, saved) {
  routines.inflight = null
  const definitions = routines.state.definitions.filter((definition) => definition.id !== id)
  if (saved) definitions.push(saved)
  definitions.sort((a, b) => a.id.localeCompare(b.id))
  publishRoutines({ definitions, loading: false, error: null })
  return refreshAgentRoutines(true)
}
export function useLiveAgentRoutines(enabled = true) {
  const state = useSyncExternalStore((fn) => {
    routines.listeners.add(fn)
    return () => routines.listeners.delete(fn)
  }, () => routines.state)
  useEffect(() => {
    if (!enabled) return undefined
    routines.users += 1
    refreshAgentRoutines()
    return () => { routines.users -= 1 }
  }, [enabled])
  usePollingSeat(enabled)
  return state
}

// 감사 목록은 필터별 공용 저장소다(D927). 처음 한 쪽만 읽고, 3초 폴링은 새 줄(`since`)만 앞에 잇는다. 잇는 규칙은 auditRows.js 다.
// 화면을 내려도 최근 목록을 메모리에 남겨 돌아오면 곧바로 서고, 로그아웃과 사용자 전환 때 전부 비운다. 구독자 0 또는 숨은 창에서는 폴링하지 않는다.
const AUDIT_STORES = 12
const AUDIT_EVERY_MS = 3000
const audits = new Map()
let auditEpoch = 0

const auditKey = (filters) => JSON.stringify(Object.entries(filters).filter(([, v]) => v != null && v !== '').sort())
const freshAudit = () => ({ timer: null, inflight: false, loadingMore: false, loaded: false, keep: AUDIT_MOST,
  state: { items: [], hasMore: false, loadingMore: false, error: '', loading: true } })

const emitAudit = (store) => { for (const fn of [...store.listeners]) fn() }
const auditLater = (store) => {
  clearTimeout(store.timer)
  store.timer = setTimeout(() => { void readAudit(store) }, AUDIT_EVERY_MS)
}

function evictIdleAudits() {
  for (const [key, store] of [...audits]) {
    if (audits.size <= AUDIT_STORES) return
    if (!store.users && !store.listeners.size && !store.inflight) audits.delete(key)
  }
}

/** 읽어 둔 것을 모두 잊는다. 열려 있는 목록은 폴링의 다음 차례에 처음부터 다시 읽는다 */
function forgetAudits() {
  auditEpoch += 1
  for (const [key, store] of [...audits]) {
    clearTimeout(store.timer)
    Object.assign(store, freshAudit())
    if (store.users) auditLater(store)
    else if (!store.listeners.size) audits.delete(key)
    emitAudit(store)
  }
}
onForgetLastSeen((ev) => { if (ev.type === 'all') forgetAudits() })

function auditStore({ limit, ...filters }) {
  const page = Math.max(1, Math.min(AUDIT_MOST - 1, Number(limit) || AUDIT_PAGE))
  const key = auditKey({ ...filters, limit: page })
  const store = audits.get(key) || { filters, page, listeners: new Set(), users: 0, ...freshAudit() }
  audits.delete(key)                                   // 쓴 것을 맨 뒤로 - 앞에서부터 놓는다
  audits.set(key, store)
  evictIdleAudits()
  return store
}

const askAudit = async (store, more) => (await api.audit({ ...store.filters, ...more })).items || []

async function readAudit(store, { ahead = false } = {}) {
  clearTimeout(store.timer); store.timer = null
  if (store.inflight || (!ahead && (!store.users || document.visibilityState !== 'visible'))) return
  const epoch = auditEpoch
  const { page } = store
  store.inflight = true
  try {
    if (!store.loaded || !store.state.items.length) {
      const rows = await askAudit(store, { limit: page + 1 })
      if (epoch !== auditEpoch) return
      store.loaded = true
      store.state = { ...store.state, items: rows.slice(0, page), hasMore: rows.length > page, error: '', loading: false }
      emitAudit(store)
    } else {
      const since = sinceOf(store.state.items)
      let asked = page + 1
      let rows = await askAudit(store, { since, limit: asked })
      // 새 줄이 한 쪽을 넘겼다 - 사이가 비지 않게 한 번 넓혀 묻는다
      if (epoch === auditEpoch && missesRows(store.state.items, rows, asked)) {
        asked = AUDIT_MOST
        rows = await askAudit(store, { since, limit: asked })
      }
      if (epoch !== auditEpoch) return
      const next = withNewRows(store.state, rows, { asked, page, keep: store.loadingMore ? Infinity : store.keep })
      if (next !== store.state || store.state.error) {
        store.state = { ...store.state, items: next.items, hasMore: next.hasMore, error: '', loading: false }
        emitAudit(store)
      }
    }
  } catch (e) {
    if (epoch !== auditEpoch) return
    store.state = { ...store.state, error: e.message, loading: false }
    emitAudit(store)
  } finally {
    if (epoch === auditEpoch) {
      store.inflight = false
      if (store.users && document.visibilityState === 'visible') auditLater(store)
    }
  }
}

async function readOlderAudit(store) {
  if (store.loadingMore || !store.state.hasMore || !store.state.items.length) return
  const epoch = auditEpoch
  const { page } = store
  store.loadingMore = true
  store.state = { ...store.state, loadingMore: true, error: '' }
  emitAudit(store)
  try {
    const last = store.state.items.at(-1)
    let next = null
    for (const asked of [page + 1, AUDIT_MOST]) {
      const rows = await askAudit(store, { until: last.ts, limit: asked })
      if (epoch !== auditEpoch) return
      next = withOlderRows(store.state.items, rows, { asked, page })
      if (!next.stuck) break
    }
    // 그사이 목록이 새 줄로 갈렸으면 이 답은 지금 목록의 뒤가 아니다
    if (store.state.items.at(-1) !== last) next = store.state
    store.keep = Math.max(AUDIT_MOST, next.items.length)
    store.state = { ...store.state, items: next.items, hasMore: next.hasMore, loadingMore: false }
  } catch (e) {
    if (epoch !== auditEpoch) return
    store.state = { ...store.state, loadingMore: false, error: e.message }
  } finally {
    if (epoch === auditEpoch) { store.loadingMore = false; emitAudit(store) }
  }
}

/** 한가한 시간에 Activity 의 첫 쪽을 미리 읽어 둔다(D927) */
function prefetchAudit() {
  const store = auditStore({})
  return store.loaded ? Promise.resolve() : readAudit(store, { ahead: true })
}

/** `limit` 은 한 쪽의 줄 수다(없으면 50). 답은 `{ items, hasMore, loadingMore, error, loading, loadMore }` */
export function useLiveAudit(filters, enabled = true) {
  const key = auditKey(filters)
  const store = useMemo(() => auditStore(filters), [key])
  const subscribe = useMemo(() => (fn) => {
    store.listeners.add(fn)
    return () => { store.listeners.delete(fn) }
  }, [store])
  const state = useSyncExternalStore(subscribe, () => store.state)
  const loadMore = useMemo(() => () => readOlderAudit(store), [store])
  useEffect(() => {
    if (!enabled) return undefined
    store.users += 1
    void readAudit(store)
    const visible = () => { if (document.visibilityState === 'visible') void readAudit(store) }
    document.addEventListener('visibilitychange', visible)
    return () => {
      store.users -= 1
      if (!store.users) { clearTimeout(store.timer); store.timer = null; evictIdleAudits() }
      document.removeEventListener('visibilitychange', visible)
    }
  }, [store, enabled])
  return { ...state, loadMore }
}

/* ── 활동 ───────────────────────────────────────────────────────── */

const ACTIVITY_MS = 3000
const ACTIVITY_READ_CAP_MS = 15_000    // run · 승인 읽기 한 번의 상한 - 넘으면 끊고 마지막 값을 둔다
const WATCHDOG_YIELD_CAP_MS = 1000
const TERMINAL_ABORT_BACKOFF_MS = [6000, 10000, 15000]
const MAX_TERMINAL_FETCHES = 3

// 구성원 접기 — 소비자가 읽는 것만: busyAgents·waitingAgents(집합), waitingRuns({run_id,node,name,reason,ask,task_id,chat_session_id}), anyLive, runIds
// `name` 은 Inbox 의 카드와 알림이 run 을 이름으로 말하게 한다(ux12-traycer-extras). `ask` 는 그 노드에 지금 걸린 질문(TB4, D617 - 서버의 `asks` 칸 하나,
// 없으면 null)이고 Inbox 가 질문 · 인계를 그리고 그 `ask_id` 로 답한다. `task_id` · `chat_session_id` 는 그 run 을 맡긴 기록이다
function foldMembers(runs, approvals = []) {
  const busy = new Set()
  const waiting = new Set()
  const waitingRuns = []
  for (const r of runs) {
    for (const a of r.busy_agents || []) busy.add(a)
    const asks = Array.isArray(r.asks) ? r.asks : []
    for (const [nid, st] of Object.entries(r.nodes || {})) {
      if (st?.state === 'running' && st.agent_id) busy.add(st.agent_id)
      if (st?.state === 'waiting') {
        if (st.agent_id) waiting.add(st.agent_id)
        waitingRuns.push({ run_id: r.run_id, node: nid, name: runName(r), reason: st.reason,
          ask: asks.find((a) => a?.node === nid) || null, task_id: r.task_id || null, chat_session_id: r.chat_session_id || null })
      }
    }
    // 옛 모양(active_nodes) 도 받는다 — 서버가 옛 버전이어도 점이 켜지게
    for (const n of r.active_nodes || []) if (n.agent_id) busy.add(n.agent_id)
  }
  const runIds = runs.map((r) => r.run_id)
  return { busyAgents: busy, waitingAgents: waiting, waitingRuns, approvals, anyLive: runs.length > 0, runIds }
}

// 구성원의 서명 — 순서와 무관하게 같은 구성원이면 같은 글자. 같은 노드에 새 질문이 걸리면(거절 뒤 다시 묻는 게이트 · 합류 노드의 둘째 게이트) 질문이 달라 바뀐다
const memberSig = (m) => JSON.stringify([[...m.busyAgents].sort(), [...m.waitingAgents].sort(),
  m.waitingRuns.map((w) => `${w.run_id}\u0000${w.node}\u0000${w.name}\u0000${w.reason || ''}\u0000${JSON.stringify(w.ask)}\u0000${w.task_id || ''}\u0000${w.chat_session_id || ''}`).sort(),
  [...m.runIds].sort(), m.approvals])

const EMPTY_MEMBERS = foldMembers([])
const EMPTY_RUNS = []

const EMPTY_TERMINALS = { rows: [], error: '', loaded: false }
// 터미널의 `idle_for` 는 3초마다 계속 증가한다. 표시 상태(`QUIET_S = 3` 경계)가 그대로이면
// 같은 서명으로 접어 불필요한 리렌더와 백오프 무력화를 막는다.
const TERMINAL_QUIET_S = 3
const isAgentOpenedTerminal = (t) => Boolean(t && typeof t.id === 'string' && t.opened_by && t.alive !== false && !t.login)
const terminalDisplaySig = (error, rows) => JSON.stringify([
  error,
  rows.map((t) => [
    t?.id, t?.label, t?.opened_by, t?.alive, t?.login,
    t?.turn || ((t?.idle_for ?? 0) < TERMINAL_QUIET_S ? 'working' : 'waiting'),
    t?.cols, t?.rows,
  ]),
])

const act = {
  members: EMPTY_MEMBERS, msig: memberSig(EMPTY_MEMBERS), runs: EMPTY_RUNS, sig: '[]',
  at: 0, users: 0, timer: null, nextAt: 0, inflight: false, visBound: false, cycleSeq: 0, terminalCycle: 0,
  awake: 0,   // 숨은 창에서도 읽어야 하는 자리 수 — 알림이 켜져 있으면 1(`keepActivityAwake`)
  powerUsers: 0, terminals: [], working: false, workingListeners: new Set(),
  memberListeners: new Set(), runListeners: new Set(), eventListeners: new Set(),
}

// `/api/terminals` 공용 저장소 — `useKeepAwakeActivity`(활동 주기 안)와 `useAgentTerminals` 가 요청 한 벌을 나눈다.
// 절전 방지 상태(`act.working`)는 `tickActivity` 가 run·터미널 응답을 한 쌍으로 받아 원자적으로 갱신하고,
// 터미널 UI 는 활동 폴링이 없거나 지연될 때만 자체 3초 워치독으로 이어 읽는다.
const termStore = {
  terminalUsers: 0, rows: [], sig: '', at: 0,
  snap: EMPTY_TERMINALS, listeners: new Set(),
  agentSig: '', agentSnap: EMPTY_TERMINALS, agentListeners: new Set(),
  inflight: null, inflightHidden: false, inflightStartedAt: 0,
  seq: 0, minSeq: 0, appliedSeq: 0, timer: null, visBound: false,
}

function isDocumentVisible() {
  return typeof document === 'undefined' || document.visibilityState === 'visible'
}

function syncWorkingState() {
  const next = act.powerUsers > 0 && hasWorkingSessions(act.members, act.terminals)
  if (next !== act.working) {
    act.working = next
    for (const listener of act.workingListeners) listener()
  }
}

function publishTerminals(rows, error = '') {
  const list = Array.isArray(rows) ? rows : termStore.rows
  const nextSig = terminalDisplaySig(error, list)
  const changed = !termStore.snap.loaded || nextSig !== termStore.sig
  termStore.rows = list
  termStore.at = Date.now()
  if (changed) {
    termStore.sig = nextSig
    termStore.snap = { rows: list, error, loaded: true }
    for (const listener of termStore.listeners) listener()
  }
  const agentRows = list.filter(isAgentOpenedTerminal)
  const nextAgentSig = terminalDisplaySig(error, agentRows)
  if (!termStore.agentSnap.loaded || nextAgentSig !== termStore.agentSig) {
    termStore.agentSig = nextAgentSig
    termStore.agentSnap = { rows: agentRows, error, loaded: true }
    for (const listener of termStore.agentListeners) listener()
  }
  return changed
}

function scheduleTerminals(ms = ACTIVITY_MS) {
  if (termStore.terminalUsers > 0 && isDocumentVisible() && !termStore.timer) {
    termStore.timer = setTimeout(() => tickTerminals(), ms)
  }
}

const activeTerminalControllers = new Set()
let terminalAbortStep = 0

function abortAllTerminalFetches() {
  for (const controller of activeTerminalControllers) {
    try { controller.abort() } catch { /* ignore */ }
  }
  activeTerminalControllers.clear()
  terminalAbortStep = 0
  termStore.inflight = null
  termStore.inflightHidden = false
  termStore.inflightStartedAt = 0
}

// 5초를 조금 넘기는 정상 응답도 첫 시도에 살리되, 단계적 취소 시한(6→10→15초)을 넘겨 멈춘 `/api/terminals` 요청은
// 실제 `fetch` 를 취소해 HTTP/1.1 연결 풀(최대 6개)이 다른 API(`/api/approvals` 등)까지 막지 않도록 동시 요청을 3개 이하로 제한한다.
// 자동 폴링이 3개 한도에 닿았을 때는 백오프 기한이 남은 기존 요청을 끊지 않고 양보하며, 수동 갱신(`allowEvict: true`)만 가장 오래된 요청을 교체한다.
function fetchTerminals({ allowEvict = false } = {}) {
  if (activeTerminalControllers.size >= MAX_TERMINAL_FETCHES) {
    if (!allowEvict) return null
    while (activeTerminalControllers.size >= MAX_TERMINAL_FETCHES) {
      const oldest = activeTerminalControllers.values().next().value
      if (!oldest) break
      activeTerminalControllers.delete(oldest)
      try { oldest.abort() } catch { /* ignore */ }
    }
  }
  const controller = typeof AbortController === 'function' ? new AbortController() : null
  let abortTimer = null
  if (controller) {
    activeTerminalControllers.add(controller)
    const abortMs = TERMINAL_ABORT_BACKOFF_MS[Math.min(terminalAbortStep, TERMINAL_ABORT_BACKOFF_MS.length - 1)]
    abortTimer = setTimeout(() => {
      abortTimer = null
      activeTerminalControllers.delete(controller)
      terminalAbortStep = Math.min(terminalAbortStep + 1, TERMINAL_ABORT_BACKOFF_MS.length - 1)
      try { controller.abort() } catch { /* ignore */ }
    }, abortMs)
  }
  const cleanup = () => {
    if (abortTimer !== null) { clearTimeout(abortTimer); abortTimer = null }
    if (controller) activeTerminalControllers.delete(controller)
  }
  let req
  try {
    req = controller ? api.terminals({ signal: controller.signal }) : api.terminals()
  } catch (err) {
    cleanup()
    return { promise: Promise.reject(err), controller }
  }
  const promise = Promise.resolve(req).then(
    (rows) => { cleanup(); terminalAbortStep = 0; return rows },
    (err) => { cleanup(); if (!controller?.signal?.aborted) terminalAbortStep = 0; throw err },
  )
  return { promise, controller }
}

function readTerminals({ force = false, invalidate = false, allowJoin = true, preserveForeground = false } = {}) {
  if (!force && termStore.inflight) {
    if (allowJoin) return termStore.inflight
    // 진행 중인 정상 포그라운드 조회가 있으면 같은 밀리초라도 인계 전 요청에 합류하지 않고 절전 방지용 별도 조회만 보낸다.
    if (preserveForeground && !termStore.inflightHidden && termStore.terminalUsers > 0 && Date.now() - termStore.inflightStartedAt < ACTIVITY_MS) {
      const started = fetchTerminals({ allowEvict: invalidate })
      if (!started) return Promise.resolve({ ok: false, timedOut: true, rows: termStore.rows, rawRows: act.terminals, changed: false, stale: true })
      return started.promise.then(
        (rows) => ({ ok: true, rows: termStore.rows, rawRows: Array.isArray(rows) ? rows : [], changed: false, stale: true }),
        () => ({ ok: false, rows: termStore.rows, rawRows: act.terminals, changed: false, stale: true }),
      )
    }
  }
  const replacingHidden = termStore.inflightHidden && isDocumentVisible()
  const started = fetchTerminals({ allowEvict: invalidate || replacingHidden })
  if (!started) {
    return Promise.resolve({ ok: false, timedOut: true, rows: termStore.rows, rawRows: act.terminals, changed: false, stale: true })
  }
  const seq = ++termStore.seq
  if (invalidate || replacingHidden) termStore.minSeq = seq
  termStore.inflightHidden = !isDocumentVisible()
  termStore.inflightStartedAt = Date.now()
  const clearInflight = () => {
    if (termStore.inflight === pending) {
      termStore.inflight = null
      termStore.inflightHidden = false
      termStore.inflightStartedAt = 0
    }
  }
  const { promise, controller } = started
  const pending = promise.then(
    (rows) => {
      clearInflight()
      const list = Array.isArray(rows) ? rows : []
      // 수동 갱신·숨은 요청 교체(`minSeq`)나 이미 더 새 응답이 반영된 경우(`appliedSeq`)만 오래된 응답을 버린다.
      // 3초 워치독 재시도는 `minSeq` 를 올리지 않아 3초를 조금 넘긴 정상 응답도 폐기되지 않는다.
      if (seq < termStore.minSeq || seq <= termStore.appliedSeq) {
        return { ok: true, rows: termStore.rows, rawRows: list, changed: false, stale: true }
      }
      termStore.appliedSeq = seq
      const changed = publishTerminals(list, '')
      return { ok: true, rows: termStore.rows, rawRows: list, changed, stale: false }
    },
    (e) => {
      clearInflight()
      if (controller?.signal?.aborted || seq < termStore.minSeq || seq <= termStore.appliedSeq) {
        return { ok: false, rows: termStore.rows, rawRows: act.terminals, changed: false, stale: true }
      }
      termStore.appliedSeq = seq
      const msg = e?.message || String(e)
      const nextSig = terminalDisplaySig(msg, termStore.rows)
      const changed = !termStore.snap.loaded || nextSig !== termStore.sig
      if (changed) {
        termStore.sig = nextSig
        termStore.snap = { ...termStore.snap, error: msg, loaded: true }
        for (const listener of termStore.listeners) listener()
      }
      const agentRows = termStore.agentSnap.rows
      const nextAgentSig = terminalDisplaySig(msg, agentRows)
      if (!termStore.agentSnap.loaded || nextAgentSig !== termStore.agentSig) {
        termStore.agentSig = nextAgentSig
        termStore.agentSnap = { ...termStore.agentSnap, error: msg, loaded: true }
        for (const listener of termStore.agentListeners) listener()
      }
      return { ok: false, rows: termStore.rows, rawRows: act.terminals, changed, stale: false }
    },
  )
  termStore.inflight = pending
  return pending
}

function withTerminalTimeout(promise, ms = ACTIVITY_MS) {
  let timer = null
  return Promise.race([
    promise.finally(() => { if (timer !== null) { clearTimeout(timer); timer = null } }),
    new Promise((resolve) => {
      timer = setTimeout(() => {
        timer = null
        resolve({ ok: false, timedOut: true, rows: termStore.rows, rawRows: act.terminals, changed: false, stale: true })
      }, ms)
    }),
  ])
}

async function tickTerminals({ force = false, invalidate = false } = {}) {
  clearTimeout(termStore.timer); termStore.timer = null
  if (termStore.terminalUsers === 0 && act.powerUsers === 0) return null
  if (!isDocumentVisible() && act.powerUsers === 0) return null
  const replaceHung = !force && Boolean(termStore.inflight) && (Date.now() - termStore.inflightStartedAt >= ACTIVITY_MS)
  if (!force && !replaceHung) {
    if (termStore.inflight) {
      const remaining = ACTIVITY_MS - (Date.now() - termStore.inflightStartedAt)
      scheduleTerminals(Math.max(1, remaining))
      return termStore.rows
    }
    // 정상 활동 폴링(`act.timer`)이 곧(1초 이내) 돌 예정이면 워치독이 중복 요청을 보내지 않고 그 직후로 맞춰 양보한다.
    const yieldWait = act.nextAt - Date.now()
    if (act.powerUsers > 0 && act.timer && yieldWait > 0 && yieldWait <= WATCHDOG_YIELD_CAP_MS) {
      scheduleTerminals(yieldWait + 25)
      return termStore.rows
    }
    const age = Date.now() - termStore.at
    if (termStore.snap.loaded && age < ACTIVITY_MS) {
      scheduleTerminals(ACTIVITY_MS - age)
      return termStore.rows
    }
  }
  const pending = readTerminals({ force: force || replaceHung, invalidate })
  // 요청 자체가 3초 이상 멈춰도 워치독이 다시 깨어나 새 조회를 시도할 수 있게 타이머를 미리 건다.
  scheduleTerminals(ACTIVITY_MS)
  const outcome = await pending
  if (termStore.terminalUsers === 0 && act.powerUsers === 0) return outcome?.rows ?? null
  if (outcome?.stale) return outcome.rows
  clearTimeout(termStore.timer); termStore.timer = null
  scheduleTerminals(ACTIVITY_MS)
  return outcome?.rows ?? null
}

function bindTerminalVisibility() {
  if (termStore.visBound || typeof document === 'undefined') return
  termStore.visBound = true
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState !== 'visible') return
    if (termStore.terminalUsers === 0) return
    // 숨은 창 지연 요청·비어 있음은 즉시 교체(무효화)하고, 3초 이상 느린 포그라운드 요청은 기존 응답을 살린 채 재시도한다.
    if (termStore.inflightHidden || !termStore.inflight) {
      tickTerminals({ force: true, invalidate: true })
    } else if (Date.now() - termStore.inflightStartedAt >= ACTIVITY_MS) {
      tickTerminals({ force: true, invalidate: false })
    } else if (!termStore.timer) {
      const remaining = ACTIVITY_MS - (Date.now() - termStore.inflightStartedAt)
      scheduleTerminals(Math.max(1, remaining))
    }
  })
}

// `read(signal)` 을 상한 안에서 기다린다 - 넘으면 `signal` 로 끊어 연결을 돌려주고 거절한다
function capped(read, ms) {
  const controller = typeof AbortController === 'function' ? new AbortController() : null
  const request = read(controller?.signal)
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => { controller?.abort(); reject(new Error('Timed out')) }, ms)
    request.then((value) => { clearTimeout(timer); resolve(value) }, (error) => { clearTimeout(timer); reject(error) })
  })
}

// 곁 읽기 - 주기는 기다리지 않는다. 겹쳐 떠나지 않게 하는 것은 저장소다(도는 읽기가 있으면 그 약속을 돌려주고, 뒤에 떠난 강제 읽기가 그 자리를 갈음해 멈춘 읽기 뒤에도
// 주기가 이어진다). 실패를 삼키는 손잡이는 약속마다 한 번만 단다 - 멈춘 읽기에 기다림이 주기마다 쌓이지 않는다
const sideWatched = new WeakSet()
function pollSide(read) {
  let pending = null
  try { pending = read() } catch { return }
  if (!pending || sideWatched.has(pending)) return
  sideWatched.add(pending)
  pending.catch(() => {})
}
const pollTeams = () => (teamLibrary.users ? refreshTeams() : null)

async function tickActivity() {
  act.timer = null
  act.nextAt = 0
  if (act.users === 0 || act.inflight) return
  const visible = isDocumentVisible()
  if (!visible && act.awake === 0) return
  act.inflight = true
  const cycleId = ++act.cycleSeq
  // 개수는 늘, 목록은 Inbox가 보일 때만 같은 주기에 얹는다. 별도 타이머는 없다. 가려진 창을 깨워 두는 까닭(알림 · 절전 방지)은 run · 승인 · 터미널이라
  // 그 밖의 곁 읽기는 쉬고, 창이 다시 보이면 곧바로 읽는다(`bindVisibility`).
  if (visible) for (const read of [...INBOX_READS, refreshAgentRoutines, pollTeams, refreshSessionState]) pollSide(read)
  try {
    const rawTermPromise = act.powerUsers > 0
      ? readTerminals({ force: false, allowJoin: false, preserveForeground: true })
      : Promise.resolve(null)
    const [runResult, permissionResult, terminalResult] = await Promise.allSettled([
      capped((signal) => api.activeRuns({ signal }), ACTIVITY_READ_CAP_MS),
      capped((signal) => api.approvals({ signal }), ACTIVITY_READ_CAP_MS),
      act.powerUsers > 0 ? withTerminalTimeout(rawTermPromise, ACTIVITY_MS) : rawTermPromise,
    ])
    // run 과 승인은 따로 반영한다 - 한쪽만 실패하면 성공한 쪽을 새 값으로 두고 실패한 쪽은 마지막 값을 쥔다. 터미널 · 절전 방지 · 알림의 기준선은 run 을 읽었을 때만 움직인다
    const runsOk = runResult.status === 'fulfilled'
    const approvalsOk = permissionResult.status === 'fulfilled'
    const terminalTimedOut = act.powerUsers > 0 && terminalResult.status === 'fulfilled' && Boolean(terminalResult.value?.timedOut)
    if (runsOk && act.powerUsers > 0 && terminalResult.status === 'fulfilled' && terminalResult.value?.ok) {
      if (cycleId > act.terminalCycle) {
        act.terminalCycle = cycleId
        act.terminals = terminalResult.value.rawRows
      }
    } else if (runsOk && terminalTimedOut) {
      // 느린 정상 응답(예: 6.2초)이 다음 주기가 시작된 뒤에 도착하더라도 더 최신 터미널 응답이 반영되기 전이면 절전 방지에 반영한다.
      rawTermPromise.then((late) => {
        if (cycleId > act.terminalCycle && act.powerUsers > 0 && late?.ok) {
          act.terminalCycle = cycleId
          act.terminals = late.rawRows
          syncWorkingState()
        }
      })
    }
    if (runsOk || approvalsOk) {
      const list = !runsOk ? act.runs : Array.isArray(runResult.value) ? runResult.value : []
      const approvals = !approvalsOk ? act.members.approvals : Array.isArray(permissionResult.value) ? permissionResult.value : []
      const sig = JSON.stringify([list, approvals])
      const hadBaseline = act.at > 0   // 앞서 run 읽기가 한 번이라도 성공했다 — 처음 읽은 목록은 사건이 아니라 기준선이다
      if (runsOk) act.at = Date.now()
      if (sig !== act.sig) {
        const prevRuns = act.runs
        const prevWaiting = act.members.waitingRuns
        act.sig = sig
        act.runs = list
        const members = foldMembers(list, approvals)
        const msig = memberSig(members)
        if (msig !== act.msig) {
          act.msig = msig
          act.members = members
          for (const l of act.memberListeners) l()
        }
        for (const l of act.runListeners) l()
        if (act.eventListeners.size) {
          const events = diffActivity({ prevRuns, prevWaiting, nextRuns: list, nextWaiting: members.waitingRuns, hadBaseline })
          for (const ev of events) for (const l of act.eventListeners) { try { l(ev) } catch { /* 구독자의 오류가 폴링을 죽이면 안 된다 */ } }
        }
      }
    }
    // 터미널 응답이 시간 초과로 미확인일 때는 이미 켜진 절전 방지를 성급히 끄지 않고 다음 확인이나 늦은 응답을 기다린다.
    if (runsOk && (!terminalTimedOut || !act.working || hasWorkingSessions(act.members, act.terminals))) {
      syncWorkingState()
    }
  } catch { /* 서버 잠깐 없음 — 마지막 값 유지 */ }
  finally { act.inflight = false }
  scheduleActivity()
}

function scheduleActivity() {
  if (act.users > 0 && !act.timer && (isDocumentVisible() || act.awake > 0)) {
    act.nextAt = Date.now() + ACTIVITY_MS
    act.timer = setTimeout(tickActivity, ACTIVITY_MS)
  }
}

function bindVisibility() {
  if (act.visBound || typeof document === 'undefined') return
  act.visBound = true
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState !== 'visible') {
      if (act.awake === 0) { clearTimeout(act.timer); act.timer = null; act.nextAt = 0 }
    } else if (act.users > 0) { clearTimeout(act.timer); act.timer = null; act.nextAt = 0; tickActivity() }
  })
}

/** 지금 한 번 다시 읽는다(목록을 새로 고칠 때). 켜 둔 구독자가 없으면 아무것도 안 한다. */
export function refreshActivity() {
  if (act.users === 0) return
  clearTimeout(act.timer); act.timer = null; act.nextAt = 0
  tickActivity()
}

const subscribeTerminals = (listener) => {
  termStore.listeners.add(listener)
  return () => termStore.listeners.delete(listener)
}
const subscribeAgentTerminals = (listener) => {
  termStore.agentListeners.add(listener)
  return () => termStore.agentListeners.delete(listener)
}
const terminalsSnapshot = () => termStore.snap
const agentTerminalsSnapshot = () => termStore.agentSnap
const emptyTerminals = () => EMPTY_TERMINALS

/** 공용 터미널 목록을 즉시 다시 읽는다(닫기 직후 등). 숨은 창(절전 방지 꺼짐)에서는 읽지 않고, 진행 중이던 이전 응답이 새 값을 덮지 못하게 순번을 올린다. */
export function refreshLiveTerminals() {
  if (termStore.terminalUsers === 0 && act.powerUsers === 0) return Promise.resolve(null)
  if (!isDocumentVisible() && act.powerUsers === 0) return Promise.resolve(null)
  return tickTerminals({ force: true, invalidate: true })
}

/** 공용 터미널 저장소(`/api/terminals`) — `useKeepAwakeActivity` 와 요청 한 벌을 나눈다.
 *  `agentOnly: true` 는 연결이 연 살아 있는 터미널만 구독해 일반 콘솔 리사이즈 등 무관한 변경에서 리렌더를 건너뛴다. */
export function useLiveTerminals(enabled = true, { agentOnly = false } = {}) {
  useEffect(() => {
    if (!enabled) return undefined
    bindTerminalVisibility()
    termStore.terminalUsers += 1
    if (isDocumentVisible()) {
      if (termStore.inflightHidden) tickTerminals({ force: true, invalidate: true })
      else if (termStore.inflight || !termStore.snap.loaded || Date.now() - termStore.at >= ACTIVITY_MS) tickTerminals()
      else scheduleTerminals(Math.max(0, ACTIVITY_MS - (Date.now() - termStore.at)))
    }
    return () => {
      termStore.terminalUsers -= 1
      if (termStore.terminalUsers === 0) {
        clearTimeout(termStore.timer); termStore.timer = null
        if (act.powerUsers === 0) { termStore.rows = []; abortAllTerminalFetches() }
      }
    }
  }, [enabled])
  return useSyncExternalStore(
    agentOnly ? subscribeAgentTerminals : subscribeTerminals,
    enabled ? (agentOnly ? agentTerminalsSnapshot : terminalsSnapshot) : emptyTerminals,
    emptyTerminals,
  )
}

/** 활동 사건 구독 — `{type:'ended', run_id, name}`(run 이 목록에서 사라졌다) · `{type:'waiting', run_id, node, name}`(노드가 기다리기
 *  시작했다). 폴링에 끼지는 않는다 — 읽는 자리(`useAgentActivity`)가 있는 동안 3초마다 오는 읽기에서 사건이 나온다. 해제 함수를 돌려준다. */
export function onActivityEvent(listener) {
  act.eventListeners.add(listener)
  return () => act.eventListeners.delete(listener)
}

/** 창이 숨어도(가려지거나 최소화돼도) 활동 읽기를 쉬지 않게 한다 — 알림이나 설치본의 절전 방지가 켜져 있을 때 쓴다. 그렇지 않으면 창이 가려진 사이에 끝난 run 은
 *  돌아와서야 보이고 그때는 창에 포커스가 있어 알림이 안 간다. 주기(3초)와 요청 수는 그대로이고 숨은 창에서도 이어질 뿐이다(브라우저가
 *  숨은 창의 타이머를 늦추는 것은 그대로다). 해제 함수를 돌려준다. */
export function keepActivityAwake() {
  act.awake += 1
  if (act.awake === 1 && act.users > 0 && !act.timer && !act.inflight) scheduleActivity()
  let on = true
  return () => { if (on) { on = false; act.awake -= 1; if (act.awake === 0 && !isDocumentVisible()) { clearTimeout(act.timer); act.timer = null; act.nextAt = 0 } } }
}

const subscribeMembers = (l) => { act.memberListeners.add(l); return () => act.memberListeners.delete(l) }
const subscribeRuns = (l) => { act.runListeners.add(l); return () => act.runListeners.delete(l) }
const membersSnapshot = () => act.members
const runsSnapshot = () => act.runs
const emptyMembers = () => EMPTY_MEMBERS
const emptyRuns = () => EMPTY_RUNS

// 폴링에 한 자리로 낀다 — 첫 구독자이거나 값이 오래됐으면 바로 읽는다
function usePollingSeat(enabled) {
  useEffect(() => {
    if (!enabled) return undefined
    bindVisibility()
    act.users += 1
    if (act.users === 1 || Date.now() - act.at > ACTIVITY_MS) { clearTimeout(act.timer); act.timer = null; act.nextAt = 0; tickActivity() }
    else scheduleActivity()
    return () => {
      act.users -= 1
      if (act.users === 0) { clearTimeout(act.timer); act.timer = null; act.nextAt = 0 }
    }
  }, [enabled])
}

/** 도는 run 의 구성원 — `{busyAgents, waitingAgents, waitingRuns, anyLive, runIds}`. 구성원이 같으면 같은 객체다
 *  (run 이 도는 동안에도). `enabled` 가 거짓이면 빈 값이고 폴링에 끼지 않는다. 켜 둔 자리가 여럿이어도 요청은 3초에 한 번. */
export function useLiveActivity(enabled = true) {
  usePollingSeat(enabled)
  return useSyncExternalStore(subscribeMembers, enabled ? membersSnapshot : emptyMembers, emptyMembers)
}
export { useLiveActivity as useAgentActivity }

const subscribeWorking = (listener) => { act.workingListeners.add(listener); return () => act.workingListeners.delete(listener) }

// 절전 방지의 구독만 독립 터미널의 턴을 공용 주기에 얹는다. idle 터미널과 로그인 터미널은 작업으로 세지 않는다.
export function useKeepAwakeActivity(enabled) {
  const shellOpen = useShellDataOpen()
  const seated = enabled && shellOpen                 // 첫 화면 문이 닫힌 동안은 자리를 두지 않는다
  useEffect(() => {
    if (!seated) return undefined
    act.powerUsers += 1
    const release = keepActivityAwake()
    refreshActivity()
    return () => {
      act.powerUsers -= 1
      if (act.powerUsers === 0) {
        act.terminalCycle = act.cycleSeq
        act.terminals = []
        syncWorkingState()
        if (termStore.terminalUsers === 0) { termStore.rows = []; abortAllTerminalFetches() }
      }
      release()
    }
  }, [seated])
  usePollingSeat(seated)
  return useSyncExternalStore(subscribeWorking, () => enabled && act.working, () => false)
}

// 에이전트 하나의 활동 — 'busy' | 'waiting' | null (AgentPicker·카드의 점)
export const activityOf = (act, id) =>
  !act || !id ? null : act.waitingAgents.has(id) ? 'waiting' : act.busyAgents.has(id) ? 'busy' : null

/** 도는 run 목록 전체(`/api/runs/active` 응답 그대로) — 경과 시간 등으로 3초마다 바뀐다. Runs 의 In progress 띠용. */
export function useLiveRuns(enabled = true) {
  usePollingSeat(enabled)
  return useSyncExternalStore(subscribeRuns, enabled ? runsSnapshot : emptyRuns, emptyRuns)
}

// 읽기 순번으로 늦은 응답을 버리고 진행 중인 요청을 합치는 외부 저장소 공통 틀.
// `trackPending` 을 켠 저장소만 스냅샷에 `pending` 칸이 붙는다 - 읽기를 시작하면 참, 마지막으로 시작한 읽기가 정착하면 거짓이다. 정착 전에는 이전 값(rows · error)을 그대로
// 쥐므로 "읽은 값" 과 "지금 다시 읽는 중" 을 함께 볼 수 있다. 끈 저장소(기본)는 스냅샷 모양도 내보내는 횟수도 그대로다(D634 - Personal Agents 개요만 켠다).
function asyncStore(initial, read, {
  mapNext = (v) => v,
  mapError = (prev, e) => ({ ...prev, error: e.message || String(e), loaded: true }),
  dedupe = false,
  swallowError = false,
  trackPending = false,
} = {}) {
  const store = { snap: initial, promise: null, seq: 0, listeners: new Set(), users: 0 }
  store.emit = (next) => {
    if (dedupe && JSON.stringify(next) === JSON.stringify(store.snap)) return
    store.snap = next
    for (const fn of store.listeners) fn()
  }
  store.refresh = (force = false) => {
    if (store.promise && !force) return store.promise
    const seq = ++store.seq
    if (trackPending && !store.snap.pending) store.emit({ ...store.snap, pending: true })
    const settled = (snap) => (trackPending ? { ...snap, pending: false } : snap)
    const pending = read().then((val) => {
      if (seq === store.seq) store.emit(settled(mapNext(val, store.snap)))
      return val
    }).catch((e) => {
      if (seq === store.seq && mapError) store.emit(settled(mapError(store.snap, e)))
      else if (seq === store.seq && trackPending) store.emit(settled(store.snap))
      if (!swallowError) throw e
      return undefined
    }).finally(() => { if (store.promise === pending) store.promise = null })
    store.promise = pending
    return pending
  }
  store.subscribe = (fn) => { store.listeners.add(fn); return () => store.listeners.delete(fn) }
  store.snapshot = () => store.snap
  store.empty = () => initial
  return store
}

/** 한 번 읽으면 `loaded` 가 서는 저장소(`refresh(force)` · `subscribe` · `snapshot`) - 확장의 저장소도 이 틀을 쓴다(설계 어시스턴트의 실행체 후보, C1-33).
 *  `dedupe` 를 켜면 같은 값의 다시 읽기는 구독자를 깨우지 않고 객체도 그대로다 */
export function loadedStore(initial, read, { dedupe = false } = {}) {
  return asyncStore(initial, read, {
    mapNext: (next, prev) => ({ ...prev, ...next, error: null, loaded: true }),
    dedupe,
  })
}

// Repository 선택기들이 목록 한 벌을 나눈다. 읽기 순번으로 늦은 응답을 버리고 별도 타이머는 두지 않는다. `trackPending` · `dedupe` 는 asyncStore 의 같은 선택이다(기본 꺼짐)
function collection(read, { trackPending = false, dedupe = false } = {}) {
  return asyncStore({ rows: null, error: '' }, read, {
    mapNext: (rows) => ({ rows, error: '' }),
    mapError: (prev, e) => ({ ...prev, error: e.message }),
    trackPending,
    dedupe,
  })
}

function useCollection(store, active) {
  useEffect(() => { if (active) store.refresh().catch(() => {}) }, [store, active])
  return useSyncExternalStore(store.subscribe, store.snapshot, store.snapshot)
}

/* ── Inbox ─────────────────────────────────────────────────────── */
// 개수는 응답 두 개로 공유한다. 목록은 열린 탭의 구독자가 있을 때만 읽는다.
// `approvals` 는 같은 응답(시작 전 Task 목록)에서 거른 시작 승인의 차례다(바깥에서 시작한 일 · personal 봇의 팀 실행 요청, 오래된 것이 먼저) -
// 앱 어디서나 뜨는 승인 창과 Inbox 가 읽는다. 승인 창이 숨은 Inbox 에서도 서야 하므로 목록이 아니라 늘 도는 개수 쪽에 얹었다.
const EMPTY_INBOX_COUNTS = { unreadCount: 0, requestedCount: 0, approvals: [] }
const inboxCounts = asyncStore(
  EMPTY_INBOX_COUNTS,
  () => Promise.all([api.unreadReports(), api.requestedTasks()])
    .then(([unread, requested]) => {
      // 읽음과 별개다. 옛 서버는 물음 목록을 보내지 않는다(D900).
      const questions = unread.questions || []
      return { unreadCount: unread.total || 0, requestedCount: (requested.total || 0) + questions.length,
        approvals: approvalQueue(requested.tasks), questions }
    }),
  { mapError: null, dedupe: true, swallowError: true },
)
export const refreshInboxCounts = (force = false) => inboxCounts.refresh(force)
const approvalsSnapshot = () => inboxCounts.snap.approvals
const noApprovals = () => EMPTY_INBOX_COUNTS.approvals

/** 시작 승인을 기다리는 Task - 오래된 것이 먼저. 개수와 같은 읽기라 요청이 늘지 않는다. 결정 뒤의 `refreshInbox(true)` 가 이것도 다시 읽는다. */
export function useStartApprovals(enabled = true) {
  usePollingSeat(enabled)
  return useSyncExternalStore(inboxCounts.subscribe, enabled ? approvalsSnapshot : noApprovals, noApprovals)
}

// 사람의 결정을 기다리는 Apps 연결 요청(아래 `appRequests`)과 handoff 요청(아래 `runHandoffs` - run 이 청한 것 D568 과 대화가 청한 것)은 시작 전 Task 와 같은 "승인을 기다리는 일" 이라 `requestedCount` 에
// 더한다 - `App.jsx` 의 `inboxWaiting` 이 이 값을 그대로 읽는다. `appRequestCount` · `handoffRequestCount` 는 더해진 몫이다.
function withRequests(base, apps, handoffs) {
  const waitingApps = waitingRequestCount(apps.rows)
  const waitingHandoffRows = waitingHandoffs(handoffs.rows)
  if (!waitingApps && !waitingHandoffRows) return base
  return { ...base, requestedCount: base.requestedCount + waitingApps + waitingHandoffRows,
    ...(waitingApps ? { appRequestCount: waitingApps } : {}), ...(waitingHandoffRows ? { handoffRequestCount: waitingHandoffRows } : {}) }
}

export function useLiveInboxCounts(enabled = true) {
  usePollingSeat(enabled)
  const base = useSyncExternalStore(inboxCounts.subscribe, inboxCounts.snapshot, inboxCounts.empty)
  const apps = useSyncExternalStore(appRequests.subscribe, appRequests.snapshot, appRequests.empty)
  const handoffs = useSyncExternalStore(runHandoffs.subscribe, runHandoffs.snapshot, runHandoffs.empty)
  return useMemo(() => withRequests(base, apps, handoffs), [base, apps, handoffs])
}

// `requested` 는 승인을 기다리는 팀 실행 요청만(서버가 `source=run_request` 로 거른다), `runRequestTotal` 은 그 전체 수(목록은 최근 200건뿐이라 길이와 다를 수 있다).
// `reports` 는 보낸 이마다 마지막 하나다(D900)
const EMPTY_INBOX = { reports: [], tasks: [], requested: [], runRequestTotal: 0, overdue: [], agents: [], loaded: false, error: null }
const inbox = asyncStore(
  EMPTY_INBOX,
  () => Promise.all([api.inboxReports(), api.inboxTasks(), api.requestedRunRequests(), api.inboxOverdue(), api.personalAgents()])
    .then(([reports, tasks, requested, overdue, agents]) => ({
      reports: reports.reports || [], tasks: tasks.tasks || [],
      requested: requested.tasks || [], runRequestTotal: requested.run_requests || 0,
      overdue: overdue.overdue || [], agents: agents.personal_agents || [],
      loaded: true, error: null,
    })),
  {
    dedupe: true,
    swallowError: true,
    mapError: (prev, e) => ({ ...prev, loaded: true, error: e.message }),
  },
)

function refreshInboxLists(force = false) {
  if (inbox.users === 0) return Promise.resolve()
  return inbox.refresh(force)
}

// 공용 주기와 쓰기 뒤의 새로고침은 한 문을 지난다. 숨은 Inbox에는 목록 요청을 보내지 않는다.
// 비용 승인 목록(`refreshSpend`)도 같은 문이다 - 결정 뒤의 `refreshInbox(true)` 한 번이 Task · 실행 요청 · 비용 승인을 함께 다시 읽는다.
// 기다리는 엔진 요청(`refreshEngineRequests`, D651 3단계)도 이 문으로 3초마다 읽힌다 - 레일의 수가 Inbox 밖에서도 센다.
// 그 문의 읽기 하나하나 - 주기는 읽기마다 따로 본다(`pollSide`): 하나가 멈춰도 나머지는 이어 읽는다
const INBOX_READS = [(force) => refreshInboxCounts(force), (force) => refreshInboxLists(force), (force) => refreshSpend(force),
  (force) => refreshAppRequests(force), (force) => refreshRunHandoffs(force), (force) => refreshHardStops(force),
  (force) => refreshVerificationBaselines(force), (force) => refreshEngineRequests(force), (force) => refreshHandoffTakeovers(force),
  (force) => (force ? refreshSetupRequests(true) : null),      // 답한 뒤와 사람의 Refresh 만 - 3초 주기에는 얹지 않는다
  (force) => (force ? refreshRoutineDecisions() : null),
  (force) => (force ? refreshOpenCards(true) : null)]          // 내린 뒤와 사람의 Refresh 만 - 3초 주기에는 얹지 않는다
export function refreshInbox(force = false) {
  return Promise.all(INBOX_READS.map((read) => read(force)))
}

export function useLiveInbox(enabled = true) {
  useEffect(() => {
    if (!enabled) return undefined
    inbox.users += 1
    if (inbox.users === 1) refreshInboxLists()
    return () => { inbox.users -= 1 }
  }, [enabled])
  usePollingSeat(enabled)
  return useSyncExternalStore(inbox.subscribe, inbox.snapshot, inbox.empty)
}

/* ── 비용 승인(Nebula N1b-1) ───────────────────────────────────── */
// `GET /api/spend/approvals`(열린 것 - 대기 + 승인) 한 벌을 Inbox 가 읽는다. Inbox 와 같게 **보이는 자리가 있을 때만** 읽고(숨은 Inbox 는 요청 0)
// 공용 활동 주기(3초)에 얹힌다 - `refreshInbox` 가 이 읽기도 부른다. 별도 타이머는 없다. 라우트가 없는 옛 서버(404)는 조용히 빈 목록이다.
// `approvals` 는 서버가 최근 순으로 준 카드 그대로(승인 기록 + 장부의 남은 몫 + 오늘 남은 몫 안의 제안 + Task 범위의 요약)이고, `daily` 는 하루 합계다.
const EMPTY_SPEND = { approvals: [], daily: null, policy: null, loaded: false, error: null }
const spend = asyncStore(
  EMPTY_SPEND,
  () => api.spendApprovals({ state: 'open' }).then((doc) => ({
    approvals: Array.isArray(doc?.approvals) ? doc.approvals : [],
    daily: doc && doc.daily && typeof doc.daily === 'object' ? doc.daily : null,
    policy: doc && doc.policy && typeof doc.policy === 'object' ? doc.policy : null,
    loaded: true, error: null,
  })),
  {
    dedupe: true,
    swallowError: true,
    mapError: (prev, e) => ({ ...prev, loaded: true, error: e.status === 404 ? null : e.message }),
  },
)

/** 비용 승인 목록을 다시 읽는다. 보이는 Inbox 가 없으면(자리 0) 아무것도 안 한다. 결정 뒤에는 `refreshInbox(true)` 가 이것도 부른다. */
export function refreshSpend(force = false) {
  if (spend.users === 0) return Promise.resolve()
  return spend.refresh(force)
}

/** `{approvals, daily, policy, loaded, error}` - 열린 비용 승인. `enabled` 가 거짓이면(숨은 Inbox) 읽지 않는다. */
export function useLiveSpend(enabled = true) {
  useEffect(() => {
    if (!enabled) return undefined
    spend.users += 1
    if (spend.users === 1) refreshSpend()
    return () => { spend.users -= 1 }
  }, [enabled])
  usePollingSeat(enabled)
  return useSyncExternalStore(spend.subscribe, spend.snapshot, spend.empty)
}

/* ── 하드 스톱 승인(WP17) ──────────────────────────────────────── */
// `GET /api/hard-stop-approvals`(대기 기록만) 한 벌을 Inbox 가 읽는다. 비용 승인과 같게 **보이는 Inbox 가 있을 때만** 공용 활동 주기에 얹히고
// `refreshInbox` 가 이 읽기도 부른다. 별도 타이머는 없다. 이 PC 주인만 읽는 라우트라 닫힌 사람(403 - 사람 여럿 모드의 멤버)과 라우트가 없는 판(404)은 조용히 빈 목록이고
// 한 번 알아낸 뒤 더 읽지 않는다(`missing` - 사람의 동작 뒤 `force` 는 다시 알아본다). 그 밖의 실패는 마지막 줄을 두고 `error` 를 싣는다.
const EMPTY_HARD_STOPS = { rows: [], loaded: false, missing: false, error: null }
const hardStops = asyncStore(
  EMPTY_HARD_STOPS,
  () => api.hardStops.list().then((doc) => ({ rows: Array.isArray(doc) ? doc : [], loaded: true, missing: false, error: null })),
  {
    dedupe: true,
    swallowError: true,
    mapError: (prev, e) => (e.status === 404 || e.status === 403 ? { rows: [], loaded: true, missing: true, error: null }
      : { ...prev, loaded: true, error: e.message }),
  },
)

/** 대기 하드 스톱 승인을 다시 읽는다. 보이는 Inbox 가 없거나 닫힌 라우트면 아무것도 안 한다 - `force` 는 닫힌 라우트도 다시 알아본다.
 *  숨은 창에서도 쉰다 - 알림 · 절전 방지가 활동 주기를 깨워 두어도 서버가 기록 폴더 전체를 훑는 읽기는 하지 않는다. 창이 다시 보이면 주기가 곧 읽는다. */
export function refreshHardStops(force = false) {
  if (hardStops.users === 0 || (hardStops.snap.missing && !force) || document.visibilityState !== 'visible') return Promise.resolve()
  return hardStops.refresh(force)
}

/** `{rows, loaded, missing, error}` - 서버가 준 대기 기록 그대로. `enabled` 가 거짓이면(숨은 Inbox) 읽지 않는다. */
export function useLiveHardStops(enabled = true) {
  useEffect(() => {
    if (!enabled) return undefined
    hardStops.users += 1
    if (hardStops.users === 1) refreshHardStops()
    return () => { hardStops.users -= 1 }
  }, [enabled])
  usePollingSeat(enabled)
  return useSyncExternalStore(hardStops.subscribe, hardStops.snapshot, hardStops.empty)
}

/* ── 검증 기준선 승인(Protected Verification Baseline) ────────────── */
const EMPTY_VERIFICATION_BASELINES = { rows: [], loaded: false, missing: false, error: null }
const verificationBaselines = asyncStore(
  EMPTY_VERIFICATION_BASELINES,
  () => api.verificationBaselines.list().then((doc) => ({ rows: Array.isArray(doc) ? doc : [], loaded: true, missing: false, error: null })),
  {
    dedupe: true,
    swallowError: true,
    mapError: (prev, e) => (e.status === 404 || e.status === 403 ? { rows: [], loaded: true, missing: true, error: null }
      : { ...prev, loaded: true, error: e.message }),
  },
)

export function refreshVerificationBaselines(force = false) {
  if (verificationBaselines.users === 0 || (verificationBaselines.snap.missing && !force) || document.visibilityState !== 'visible') return Promise.resolve()
  return verificationBaselines.refresh(force)
}

export function useLiveVerificationBaselines(enabled = true) {
  useEffect(() => {
    if (!enabled) return undefined
    verificationBaselines.users += 1
    if (verificationBaselines.users === 1) refreshVerificationBaselines()
    return () => { verificationBaselines.users -= 1 }
  }, [enabled])
  usePollingSeat(enabled)
  return useSyncExternalStore(verificationBaselines.subscribe, verificationBaselines.snapshot, verificationBaselines.empty)
}

/* ── Apps 연결 요청 (agent-apps-gallery MK6) ──────────────────── */
// `GET /api/apps/requests` 한 벌 - 줄은 서버가 준 그대로(`rows`)이고 읽는 화면이 `features/marketplace/connect/connectModel` 로 읽는다. 세 곳이 같은 줄을 본다:
// Inbox 탭의 수(대기 요청의 수 - `useLiveInboxCounts`), Chat 턴 아래의 연결 카드, Inbox 의 카드. 읽기는 Inbox 개수와 같은 문(`refreshInbox`)에서 공용 활동 주기에
// 얹히고 별도 타이머는 없다.
// 요청 라우트가 없는 판(404)은 한 번 알아낸 뒤 더 읽지 않는다(`missing`) - 화면이 열려 있는 동안 3초마다 404 를 두드리지 않는다. 그 밖의 실패는 마지막 줄을 그대로 두고
// `error` 를 싣는다(읽지 못한 것을 "요청이 없다" 로 말하지 않는다).
const EMPTY_APP_REQUESTS = { rows: [], loaded: false, missing: false, error: null }
const appRequests = asyncStore(
  EMPTY_APP_REQUESTS,
  () => api.apps.requests().then((doc) => ({
    rows: Array.isArray(doc?.requests) ? doc.requests : Array.isArray(doc) ? doc : [], loaded: true, missing: false, error: null,
  })),
  {
    dedupe: true,
    swallowError: true,
    mapError: (prev, e) => (e.status === 404 ? { rows: [], loaded: true, missing: true, error: null } : { ...prev, loaded: true, error: e.message }),
  },
)

/** 요청 목록을 다시 읽는다. 라우트가 없는 판이면 읽지 않는다 - `force`(사람의 동작 뒤)는 다시 알아본다. */
export function refreshAppRequests(force = false) {
  if (appRequests.snap.missing && !force) return Promise.resolve()
  return appRequests.refresh(force)
}

/** `{rows, loaded, missing, error}` - 서버가 준 요청 줄들. `enabled` 가 거짓이면 처음 읽지 않는다(공용 주기는 App 이 늘 돌린다). */
export function useLiveAppRequests(enabled = true) {
  useEffect(() => { if (enabled && !appRequests.snap.loaded) refreshAppRequests() }, [enabled])
  usePollingSeat(enabled)
  return useSyncExternalStore(appRequests.subscribe, appRequests.snapshot, appRequests.empty)
}

/* ── 채팅 엔진의 기다리는 요청 (D651 3단계) ─────────────────────────────── */
// `GET /api/engine/requests` 한 벌 - Nabla 가 만든 엔진 스레드(위임 Task · 터미널 대화)에서 사람의 답을 기다리는 요청이다(서버의 감시자가 엔진에 물어 세운 메모리 표).
// 줄은 서버가 준 그대로(`rows`)이고 읽는 화면이 `lib/agentsWaiting` 의 `engineRequestRows` 로 읽는다. Inbox 의 수와 Inbox 의 줄이
// 같은 줄을 본다. 앱 연결 요청처럼 Inbox 개수와 같은 문(`refreshInbox`)에서 공용 활동 주기에 얹히고 별도 타이머는 없다. 라우트가 없는 판(404)과 이 사람에게 닫힌 라우트
// (403 - 이 PC 주인만이다)는 한 번 알아낸 뒤 더 읽지 않는다(`missing`). 요청 글(`detail`)은 화면에만 간다 - 이 저장소 밖에 남기지 않는다.
const EMPTY_ENGINE_REQUESTS = { rows: [], loaded: false, missing: false, error: null }
const engineRequests = asyncStore(
  EMPTY_ENGINE_REQUESTS,
  () => api.engine.requests().then((doc) => ({
    rows: Array.isArray(doc?.requests) ? doc.requests : [], loaded: true, missing: false, error: null,
  })),
  {
    dedupe: true,
    swallowError: true,
    mapError: (prev, e) => (e.status === 404 || e.status === 403 ? { rows: [], loaded: true, missing: true, error: null }
      : { ...prev, loaded: true, error: e.message }),
  },
)

/** 기다리는 엔진 요청을 다시 읽는다. 라우트가 없거나 닫힌 판이면 읽지 않는다 - `force`(사람의 동작 뒤)는 다시 알아본다. */
export function refreshEngineRequests(force = false) {
  if (engineRequests.snap.missing && !force) return Promise.resolve()
  return engineRequests.refresh(force)
}

/** `{rows, loaded, missing, error}` - 서버가 준 요청 줄들. `enabled` 가 거짓이면 읽지 않고 빈 값이다(멤버의 앱 - 이 PC 주인의 길이다). */
export function useLiveEngineRequests(enabled = true) {
  useEffect(() => { if (enabled && !engineRequests.snap.loaded) refreshEngineRequests() }, [enabled])
  usePollingSeat(enabled)
  return useSyncExternalStore(engineRequests.subscribe, enabled ? engineRequests.snapshot : engineRequests.empty, engineRequests.empty)
}

/* ── Inbox 의 handoff (D568 · D654) ───────────────────────────────── */
// `GET /api/agent-handoffs` 한 벌(출처를 가리지 않는다 - run 이 청한 것과 대화가 청한 것, 서버가 새것부터 상한까지) - 줄은 서버가 준 그대로(`rows`)이고 읽는 화면이
// `features/agent-handoff/handoffModel` 로 읽는다. 대화가 청한 것은 Nabla 의 Chat 화면이 그 대화의 턴 아래에서 읽었고, 그 화면을 걷은 뒤로는 Inbox 가 함께 든다. Inbox 탭의 수(대기 기록의 수 -
// `useLiveInboxCounts`)와 Inbox 의 카드가 같은 줄을 본다. 앱 연결 요청처럼 Inbox 개수와 같은 문(`refreshInbox`)에서 공용 활동 주기에 얹히고 별도 타이머는 없다.
// 라우트가 없는 판(404)과 이 사람에게 닫힌 라우트(403 - 사람 여럿 모드의 멤버, 능력 표 `host`)는 한 번 알아낸 뒤 더 읽지 않는다(`missing`).
const EMPTY_RUN_HANDOFFS = { rows: [], loaded: false, missing: false, error: null }
const runHandoffs = asyncStore(
  EMPTY_RUN_HANDOFFS,
  () => api.handoffs.list().then((doc) => ({
    rows: Array.isArray(doc?.handoffs) ? doc.handoffs : [], loaded: true, missing: false, error: null,
  })),
  {
    dedupe: true,
    swallowError: true,
    mapError: (prev, e) => (e.status === 404 || e.status === 403 ? { rows: [], loaded: true, missing: true, error: null }
      : { ...prev, loaded: true, error: e.message }),
  },
)

/** Inbox 의 handoff 를 다시 읽는다. 라우트가 없거나 닫힌 판이면 읽지 않는다 - `force`(사람의 동작 뒤)는 다시 알아본다. */
export function refreshRunHandoffs(force = false) {
  if (runHandoffs.snap.missing && !force) return Promise.resolve()
  return runHandoffs.refresh(force)
}

/** `{rows, loaded, missing, error}` - Inbox 의 handoff 기록(서버 줄 그대로). `enabled` 가 거짓이면 처음 읽지 않는다. */
export function useLiveRunHandoffs(enabled = true) {
  useEffect(() => { if (enabled && !runHandoffs.snap.loaded) refreshRunHandoffs() }, [enabled])
  usePollingSeat(enabled)
  return useSyncExternalStore(runHandoffs.subscribe, runHandoffs.snapshot, runHandoffs.empty)
}

/* ── 구조화 인수인계 · 침묵 감지 이어받기 (Persistent Agent v2 Phase 4) ── */
const EMPTY_HANDOFF_TAKEOVERS = { alerts: [], proposals: [], thresholdSeconds: 900, enabled: true, loaded: false, missing: false, error: null }
const handoffTakeovers = asyncStore(
  EMPTY_HANDOFF_TAKEOVERS,
  () => Promise.all([api.structuredHandoffs.silence(), api.structuredHandoffs.list({ status: 'proposed' })]).then(([sil, list]) => ({
    alerts: Array.isArray(sil?.alerts) ? sil.alerts : [],
    proposals: Array.isArray(list?.handoffs) ? list.handoffs : [],
    thresholdSeconds: Number.isFinite(sil?.threshold_seconds) ? sil.threshold_seconds : 900,
    enabled: sil?.enabled !== false,
    loaded: true,
    missing: false,
    error: null,
  })),
  {
    dedupe: true,
    swallowError: true,
    mapError: (prev, e) => (e.status === 404 || e.status === 403
      ? { ...EMPTY_HANDOFF_TAKEOVERS, loaded: true, missing: true }
      : { ...prev, loaded: true, error: e.message }),
  },
)

export function refreshHandoffTakeovers(force = false) {
  if (handoffTakeovers.users === 0 || (handoffTakeovers.snap.missing && !force) || document.visibilityState !== 'visible') return Promise.resolve()
  return handoffTakeovers.refresh(force)
}

export function useLiveHandoffTakeovers(enabled = true) {
  useEffect(() => {
    if (!enabled) return undefined
    handoffTakeovers.users += 1
    if (handoffTakeovers.users === 1) refreshHandoffTakeovers()
    return () => { handoffTakeovers.users -= 1 }
  }, [enabled])
  usePollingSeat(enabled)
  return useSyncExternalStore(handoffTakeovers.subscribe, handoffTakeovers.snapshot, handoffTakeovers.empty)
}

/* ── 개인 에이전트 깨우기의 알림 (D499) ─────────────────────────────── */
// `GET /api/pa-wake` 의 `alerts` 한 벌을 Inbox 의 카드와 레일의 수가 함께 본다. 3초 주기에 얹지 않고 아래의 느린 읽기(30초)가 읽는다. 라우트가 없는 판(404)과
// 이 사람에게 닫힌 라우트(403)는 한 번 알아낸 뒤 더 읽지 않는다(`missing`). 그 밖의 실패는 마지막 알림을 두고 `error` 를 싣는다.
const EMPTY_WAKE_ALERTS = { alerts: [], loaded: false, missing: false, error: null }
const wakeAlerts = asyncStore(
  EMPTY_WAKE_ALERTS,
  () => api.wakeAlerts.list().then((doc) => ({ alerts: Array.isArray(doc?.alerts) ? doc.alerts : [], loaded: true, missing: false, error: null })),
  {
    dedupe: true,
    swallowError: true,
    mapError: (prev, e) => (e?.status === 404 || e?.status === 403 ? { ...EMPTY_WAKE_ALERTS, loaded: true, missing: true }
      : { ...prev, loaded: true, error: e }),
  },
)

function refreshWakeAlerts(force = false) {
  if (wakeAlerts.snap.missing && !force) return Promise.resolve()
  return wakeAlerts.refresh(force)
}

/** `{alerts, loaded, missing, error, reload(force)}` - Inbox 가 보이게 되면 바로 읽고 그 뒤로는 느린 읽기가 잇는다. `reload(true)`(동작 뒤 · Refresh)는 닫힌 길도 다시 알아본다. */
export function useWakeAlerts(active = true) {
  useEffect(() => { if (active) refreshWakeAlerts() }, [active])
  const state = useSyncExternalStore(wakeAlerts.subscribe, active ? wakeAlerts.snapshot : wakeAlerts.empty, wakeAlerts.empty)
  return { ...state, reload: refreshWakeAlerts }
}

/* ── 루틴 설정 요청(D894) ──────────────────────────────────────── */
// `GET /api/setup-requests?state=pending` 한 벌을 Inbox 의 카드와 레일의 수가 함께 본다. 서버는 요청마다 담당과 계정을 다시 보고 그동안 루틴 정의의 잠금을 쥔다
// (넷에 0.2초쯤). 그래서 깨우기처럼 3초 주기에 얹지 않는다: Inbox 가 보이게 될 때와 답한 뒤에 읽고, 나머지는 아래의 느린 읽기(30초)가 잇는다.
// 이 PC 의 사람 세션 전용이라 403 · 404 는 조용히 닫고 사람이 바뀌기 전에는 다시 묻지 않는다.
const EMPTY_SETUP_REQUESTS = { rows: [], loaded: false, missing: false, error: null }
const setupRequests = asyncStore(
  EMPTY_SETUP_REQUESTS,
  () => api.setupRequests('pending').then((doc) => ({
    rows: Array.isArray(doc?.requests) ? doc.requests : [], loaded: true, missing: false, error: null,
  })),
  {
    dedupe: true,
    swallowError: true,
    mapError: (prev, e) => (e.status === 404 || e.status === 403 ? { rows: [], loaded: true, missing: true, error: null }
      : { ...prev, loaded: true, error: e.message }),
  },
)

/** 대기 루틴 설정 요청을 다시 읽는다. 닫힌 라우트면 아무것도 안 한다 - `force` 는 닫힌 라우트도 다시 알아본다. */
function refreshSetupRequests(force = false) {
  if (setupRequests.snap.missing && !force) return Promise.resolve()
  return setupRequests.refresh(force)
}

/** `{rows, loaded, missing, error}` - 서버가 준 대기 설정 요청. Inbox 가 보이게 되면 바로 읽고 그 뒤로는 느린 읽기가 잇는다. */
export function useLiveSetupRequests(active = true) {
  useEffect(() => { if (active) refreshSetupRequests() }, [active])
  return useSyncExternalStore(setupRequests.subscribe, setupRequests.snapshot, setupRequests.empty)
}

/* ── 대화에 묻힌 계획 · 질문 카드(D912) ────────────────────────── */
// `GET /api/engine/open-cards` 한 벌을 Inbox 의 카드와 레일의 수가 함께 본다. 3초 공용 주기에는 얹지 않고 Inbox 가 보이게 될 때 · 내린 뒤 · 30초 느린 읽기
// (`DECISION_STORES`)가 읽는다. 고른 것이 이 카드인 동안에만 OpenCards 가 3초마다 다시 읽는다. 이 PC 의 사람 세션 전용이라 403 · 404 는 조용히 닫고 사람이 바뀌기
// 전에는 다시 묻지 않는다. 엔진이 꺼졌거나 옛 판(503)이면 `error` 를 남겨 "없음" 으로 보이지 않는다.
const EMPTY_OPEN_CARDS = { rows: [], loaded: false, missing: false, error: null }
const openCards = asyncStore(
  EMPTY_OPEN_CARDS,
  () => api.engine.openCards().then((doc) => ({
    rows: Array.isArray(doc?.cards) ? doc.cards : [], loaded: true, missing: false, error: null,
  })),
  {
    dedupe: true,
    swallowError: true,
    mapError: (prev, e) => (e.status === 404 || e.status === 403
      ? { rows: [], loaded: true, missing: true, error: null }
      : e.status === 409 && e.code === 'engine_not_configured'
        ? { rows: [], loaded: true, missing: false, error: null }
        : { ...prev, loaded: true, error: e.message }),
  },
)

/** 기다리는 Chat 계획 · 질문 카드를 다시 읽는다. 닫힌 라우트면 아무것도 안 한다 - `force` 는 닫힌 라우트도 다시 알아본다. */
export function refreshOpenCards(force = false) {
  if (openCards.snap.missing && !force) return Promise.resolve()
  return openCards.refresh(force)
}

/** `{rows, loaded, missing, error}` - 서버가 준 기다리는 Chat 카드. Inbox 가 보이게 되면 바로 읽고 그 뒤로는 느린 읽기가 잇는다. */
export function useLiveOpenCards(active = true) {
  useEffect(() => { if (active) refreshOpenCards() }, [active])
  return useSyncExternalStore(openCards.subscribe, openCards.snapshot, openCards.empty)
}

// 레일과 Inbox 는 물음의 목록만 공유한다. 본문은 고른 카드에서만 읽는다.
const routineQuestions = asyncStore(
  EMPTY_OPEN_CARDS,
  () => api.routineDecisions().then(({ questions }) => ({
    rows: Array.isArray(questions) ? questions : [], loaded: true, missing: !Array.isArray(questions), error: null,
  })),
  {
    dedupe: true, swallowError: true,
    mapError: (prev, error) => [403, 404].includes(error.status)
      ? { ...EMPTY_OPEN_CARDS, loaded: true, missing: true }
      : { ...prev, loaded: true, error: error.message },
  },
)
export const refreshRoutineDecisions = () => routineQuestions.refresh(true)
export function useRoutineDecisions(active) {
  useEffect(() => { if (active && !routineQuestions.snap.missing) routineQuestions.refresh() }, [active])
  return useSyncExternalStore(routineQuestions.subscribe, routineQuestions.snapshot, routineQuestions.empty)
}

/* ── Inbox 를 열기 전에도 세는 결정 ─────────────────────────────────── */
// 비용 승인 · 하드 스톱 · 검증 기준선 · 이어받기의 카드는 보이는 Inbox 에서만 3초마다 읽는다(서버가 기록 폴더를 훑는다). 그것만으로는 Inbox 를 열지 않은 사람이 기다리는 결정을
// 모르므로 앱이 같은 저장소를 30초마다 한 번 읽어 수를 센다. 보이는 Inbox 가 이미 읽는 목록과 닫힌 길은 건너뛰고, 가려진 창은 쉬다가 다시 보이면 곧 읽는다.
// 주인의 비서 목록과 맡긴 일(D925). 세 화면과 레일이 같은 응답을 보며, 늦게 온 읽기가 방금 한 일을 되돌리지 않는다.
const NO_WORK = { assistants: [], items: [], loaded: false, error: null, missing: false }
const assistantWork = asyncStore(NO_WORK, async () => {
  const doc = await api.assistantWork()
  const assistants = Array.isArray(doc?.assistants) ? doc.assistants : []
  const items = Array.isArray(doc?.items) ? doc.items : []
  return { assistants, items, loaded: true, error: null, missing: false }
}, {
  dedupe: true, swallowError: true, trackPending: true,
  mapError: (prev, error) => [401, 403, 404].includes(error.status)
    ? { ...NO_WORK, loaded: true, missing: true }
    : { ...prev, loaded: true, error: error.message },
})
export const refreshAssistantWork = () => assistantWork.refresh(true)
export function useAssistantWork(active = true) {
  useEffect(() => { if (active && !assistantWork.snap.missing) assistantWork.refresh() }, [active])
  return useSyncExternalStore(assistantWork.subscribe, assistantWork.snapshot, assistantWork.empty)
}

const DECISIONS_MS = 30_000
const DECISION_STORES = [spend, hardStops, verificationBaselines, handoffTakeovers, wakeAlerts, setupRequests, openCards, routineQuestions, assistantWork]
const readDecisions = () => { for (const store of DECISION_STORES) if (!store.users && !store.snap.missing) store.refresh() }
const subscribeDecisions = (listener) => {
  const stops = DECISION_STORES.map((store) => store.subscribe(listener))
  return () => stops.forEach((stop) => stop())
}
const decisionsNow = () => assistantWork.snap.items.filter(needsPaste).length + routineQuestions.snap.rows.length + decisionCount({ approvals: spend.snap.approvals, hardStops: hardStops.snap.rows, baselines: verificationBaselines.snap.rows,
  wakes: wakeAlerts.snap.alerts, takeovers: handoffTakeovers.snap, setupRequests: setupRequests.snap.rows, openCards: openCards.snap.rows })
const noDecisions = () => 0

/** Inbox 에서 사람의 결정을 기다리는 수. 수가 그대로면 셸을 다시 그리지 않는다. */
export function useWaitingDecisions(enabled = true) {
  useEffect(() => {
    if (!enabled) return undefined
    if (!pageHidden()) readDecisions()
    return intervalWhileVisible(readDecisions, DECISIONS_MS)
  }, [enabled])
  return useSyncExternalStore(subscribeDecisions, enabled ? decisionsNow : noDecisions, noDecisions)
}

// 거름(`lib/routeGate.js` - 사람 여럿 모드의 멤버)이 바뀌면 닫힌 길로 알아 둔 것을 모두 잊는다 - 같은 창에서 멤버가 나가고 주인이 들어오면(앱은 덮개 아래에 그대로다) 다음 주기가
// 다시 묻는다. 아니면 멤버의 판에서 지어진 403 이 남아 주인의 Inbox 카드 · 레일 수가 새로 고칠 때까지 비어 있다.
// 앞 사람의 판에서 이미 떠난 읽기의 답도 버린다: 바뀐 뒤에 닿은 403 이 길을 도로 닫으면 사람이 또 바뀔 때까지 아무도 묻지 않는다
const CLOSED_TO_SOME = [[engineRequests, EMPTY_ENGINE_REQUESTS], [runHandoffs, EMPTY_RUN_HANDOFFS], [hardStops, EMPTY_HARD_STOPS],
  [verificationBaselines, EMPTY_VERIFICATION_BASELINES], [handoffTakeovers, EMPTY_HANDOFF_TAKEOVERS], [wakeAlerts, EMPTY_WAKE_ALERTS],
  [setupRequests, EMPTY_SETUP_REQUESTS], [openCards, EMPTY_OPEN_CARDS], [routineQuestions, EMPTY_OPEN_CARDS]]
subscribeRouteGate(() => {
  assistantWork.seq += 1
  assistantWork.promise = null
  assistantWork.emit(NO_WORK)
  for (const [store, empty] of CLOSED_TO_SOME) {
    store.seq += 1
    store.promise = null
    if (store.snap.missing) store.emit({ ...empty })
  }
})

/* ── 세션 상태 · 미읽음 표지와 worktree/project 롤업(WP22, D169) ── */
// `GET /api/session-state` 한 벌을 Chat 목록과 향후 Project/Worktree 레일이 함께 본다. 보이는 구독자가 있을 때만
// 공용 활동 주기(3초)에 얹히고(`dedupe: true` 라 상태나 미읽음이 바뀔 때만 리스너를 깨운다), 읽음/미읽음 표시 직후에는
// `refreshSessionState(true)` 로 즉시 갱신한다.
const EMPTY_SESSION_STATE = { sessions: {}, worktrees: {}, projects: {}, loaded: false, error: null }
const sessionStates = asyncStore(
  EMPTY_SESSION_STATE,
  () => api.sessionState().then((doc) => ({
    sessions: doc && doc.sessions && typeof doc.sessions === 'object' ? doc.sessions : {},
    worktrees: doc && doc.worktrees && typeof doc.worktrees === 'object' ? doc.worktrees : {},
    projects: doc && doc.projects && typeof doc.projects === 'object' ? doc.projects : {},
    loaded: true, error: null,
  })),
  {
    dedupe: true,
    swallowError: true,
    mapError: (prev, e) => ({ ...prev, loaded: true, error: e.status === 404 ? null : e.message }),
  },
)

export function refreshSessionState(force = false) {
  if (sessionStates.users === 0 && !force) return Promise.resolve()
  return sessionStates.refresh(force)
}

export function useLiveSessionState(enabled = true) {
  useEffect(() => {
    if (!enabled) return undefined
    sessionStates.users += 1
    if (sessionStates.users === 1) refreshSessionState()
    return () => { sessionStates.users -= 1 }
  }, [enabled])
  usePollingSeat(enabled)
  return useSyncExternalStore(sessionStates.subscribe, sessionStates.snapshot, sessionStates.empty)
}

/* ── Personal agents (Agents 탭) ───────────────────────────────── */
// Agents 탭의 `Personal agents` 구역이 읽는 개요 한 벌(`GET /api/personal-agents?view=overview`). 서버가 보고 파일을 훑으므로(`reports.last_report_stamps`) 타이머로 읽지
// 않는다 - 탭이 보일 때와 창이 포커스를 되찾을 때(CLI 로 등록하고 돌아온 사람)만 읽는다. 읽기가 실패하면 마지막으로 읽은 줄을 그대로 두고, 옛 서버가 선택자를 몰라
// 개요 대신 문서 목록을 주면 `personalRows` 가 전부 버려 구역이 숨는다 - 어느 쪽이든 탭의 나머지는 그대로다.
// `pending` 을 낸다 - 다시 읽는 동안 화면은 마지막으로 읽은 줄을 그대로 그리되(등이 포커스마다 깜빡이지 않게) Register 처럼 등록을 전제로 쓰는 동작은 멈춘다(D634, PR #531 검토 2회차)
const personalAgents = collection(() => api.personalAgentsOverview().then(personalRows), { trackPending: true })

/** 개요를 지금 다시 읽는다 - 사람이 무언가 바꾼 뒤(등록 · 지우기 · 열쇠 · Check connection, D634) 구역의 등이 곧바로 따라온다. */
export const refreshPersonalAgents = () => personalAgents.refresh(true).catch(() => {})

export function useLivePersonalAgents(active = true) {
  const state = useCollection(personalAgents, active)
  useEffect(() => {
    if (!active) return undefined
    const onFocus = () => { personalAgents.refresh(true).catch(() => {}) }
    window.addEventListener('focus', onFocus)
    return () => window.removeEventListener('focus', onFocus)
  }, [active])
  return state
}

/* ── 로스터 · 모델 카탈로그 ─────────────────────────────────────── */

const EMPTY_REGISTRY = { roster: null, models: null, pictures: null, error: null, loaded: false }
const rosterRows = (r) => (Array.isArray(r) ? r : Array.isArray(r?.agents) ? r.agents : [])
let agentsRead = null                                   // 마지막으로 떠난 읽기의 로스터 몫
const reg = loadedStore(EMPTY_REGISTRY, () => {
  agentsRead = api.roster().then(rosterRows)
  const profilesReq = typeof api.profiles === 'function'
    ? Promise.resolve(api.profiles()).catch(() => null)
    : Promise.resolve(null)
  return Promise.all([api.models(), agentsRead, profilesReq, api.agentPictures().catch(() => null)]).then(([models, rawRoster, profDoc, pictures]) => {
    const rawModels = Array.isArray(models) ? models : []
    const profList = Array.isArray(profDoc?.agents) ? profDoc.agents : Array.isArray(profDoc) ? profDoc : []
    const recByAgent = new Map()
    const recBySubmodel = new Map()
    for (const p of profList) {
      if (!p || typeof p !== 'object' || !Array.isArray(p.recommended) || !p.recommended.length) continue
      if (p.agent_id) recByAgent.set(p.agent_id, p.recommended)
      for (const rec of p.recommended) {
        if (rec?.submodel) {
          const prev = recBySubmodel.get(rec.submodel) || []
          recBySubmodel.set(rec.submodel, [...prev, rec])
        }
      }
    }
    const roster = rawRoster.map((ag) => {
      if (!ag || typeof ag !== 'object') return ag
      if (Array.isArray(ag.recommended) && ag.recommended.length) return ag
      const fromProf = recByAgent.get(ag.id)
      return fromProf ? { ...ag, recommended: fromProf } : ag
    })
    const list = rawModels.map((m) => {
      if (!m || typeof m !== 'object') return m
      if (Array.isArray(m.recommended) && m.recommended.length) return m
      const subs = Array.isArray(m.submodels) ? m.submodels : []
      const matched = subs.flatMap((s) => recBySubmodel.get(s) || [])
      return matched.length ? { ...m, recommended: matched } : m
    })
    return { roster, models: list, ...(pictures && { pictures }) }
  })
}, { dedupe: true })
reg.subscribe(() => publishAgentPictures(reg.snap.pictures, reg.snap.roster))

/** 로스터·모델을 다시 읽는다. 성공하면 `{roster, models}` 로 풀린다.
 *  · 기본은 도는 요청이 있으면 그것을 같이 기다린다(탭 전환처럼 "최신이면 된다" 는 자리).
 *  · `force` 는 무언가를 **바꾼 뒤** 의 다시 읽기다 — 도는 요청은 바꾸기 전에 떠났을 수 있으므로 새로 읽고,
 *    늦게 도착한 앞 요청이 새 결과를 덮지 않게 마지막 요청만 저장소에 쓴다. */
export function refreshRegistry(force = false) {
  return reg.refresh(force)
}

/** 등록된 에이전트만 - 같은 읽기에 합쳐지되 모델 목록은 기다리지 않는다. 그 목록은 CLI 마다 로그인을 물어 몇 초가 걸리고, 처음 여는 화면은 등록이 비었는지만 알면 선다 */
export function readAgents() {
  refreshRegistry().catch(() => {})
  return agentsRead
}

/** `{roster, models, pictures, error, loaded}` — 읽기 전엔 roster·models 가 null 이다. `pictures` 는 특화 에이전트가 고른 얼굴(`{id: 얼굴}`, D737)이고 못 읽으면 앞의 것을 든다. 다시 읽기는 `refreshRegistry()`. */
export function useLiveRegistry() {
  return useSyncExternalStore(reg.subscribe, reg.snapshot, reg.snapshot)
}

/** React 밖에서 같은 저장소를 읽는 길 - Chat 의 팀 실행 카드(features/chat/teamRuns.js)가 이름을 푼다 */
export const registry = Object.freeze({ current: reg.snapshot, subscribe: reg.subscribe })

/** Build·Agents 가 쓰던 모양 — `active` 가 참이 될 때마다 다시 읽는다(keep-alive 탭). registry 는 둘 다 온 뒤에만 선다.
 *  돌려주는 `refresh` 는 바꾼 뒤의 다시 읽기(force)다 — 옛 useRegistry 의 refresh 가 늘 새로 읽었던 것과 같다. */
const forceRefresh = () => refreshRegistry(true)
export function useRegistryView(active) {
  const snap = useLiveRegistry()
  useEffect(() => { if (active) refreshRegistry().catch(() => {}) }, [active])
  const registry = useMemo(() => (snap.roster && snap.models ? { models: snap.models, roster: snap.roster } : null),
    [snap.roster, snap.models])
  return { registry, error: snap.error, refresh: forceRefresh }
}
export { useRegistryView as useRegistry }

/* ── 스킬 저장소(D157) ──────────────────────────────────────────── */
// `GET /api/skills` 한 벌을 Skills 탭과 붙이는 자리(Agents 상세 · Build 인스펙터)가 같이 본다. 폴링하지 않는다 — 자리가 켜질 때와
// 무언가를 바꾼 뒤(force)에만 읽는다. 실패해도 마지막 목록을 든다.

const EMPTY_SKILLS = { skills: null, tags: [], error: null, loaded: false }
const skl = loadedStore(EMPTY_SKILLS, () =>
  api.skills().then((d) => ({
    skills: Array.isArray(d?.skills) ? d.skills : [],
    tags: Array.isArray(d?.tags) ? d.tags : [],
  })),
)

/** 저장소를 다시 읽는다. 성공하면 `{skills, tags}` 로 풀린다. `force` 의 뜻은 refreshRegistry 와 같다. */
export function refreshSkills(force = false) {
  return skl.refresh(force)
}

/** `{skills, tags, error, loaded}` — 읽기 전엔 skills 가 null 이다. `active` 가 참이 될 때마다 다시 읽는다(keep-alive 탭 · 열린 픽커). */
export function useLiveSkills(active = true) {
  return useCollection(skl, active)
}

const evalLibrary = collection(() => api.evals().then((d) => d.evals || []))
const bundleLibrary = collection(() => api.repositoryBundles().then((d) => d.bundles || []))
const teamLibrary = collection(() => api.structures(), { dedupe: true })
// Studio 의 도구 · MCP 서버 목록 - Studio 의 두 보기와 에이전트의 장착 목록(features/agent-hub/equipment.js)이 한 벌을 본다
const studioTools = collection(() => api.studioTools.list().then((d) => d.tools || []), { dedupe: true })
const mcpServers = collection(() => api.mcpServers(), { dedupe: true })
export const refreshEvals = (force = false) => evalLibrary.refresh(force)
export const refreshBundles = (force = false) => bundleLibrary.refresh(force)
export const refreshTeams = (force = false) => teamLibrary.refresh(force)
export const refreshStudioTools = (force = false) => studioTools.refresh(force)
export const refreshMcpServers = (force = false) => mcpServers.refresh(force)
export function useLiveEvals(active = true) { return useCollection(evalLibrary, active) }
export function useLiveBundles(active = true) { return useCollection(bundleLibrary, active) }
export function useLiveStudioTools(active = true) { return useCollection(studioTools, active) }
export function useLiveMcpServers(active = true) { return useCollection(mcpServers, active) }
export function useLiveTeams(active = true) {
  const result = useCollection(teamLibrary, active)
  useEffect(() => { if (!active) return undefined; teamLibrary.users += 1; return () => { teamLibrary.users -= 1 } }, [active])
  usePollingSeat(active)
  return result
}

/** 미리 읽기(readAhead.js, D927)가 채우는 저장소 - 아직 오지 않은 것만 읽는다. 온 것은 그 화면이 열릴 때 스스로 새로 읽는다. */
export const readFirst = Object.freeze({
  registry: () => (reg.snap.loaded ? Promise.resolve(reg.snap) : refreshRegistry()),
  projects: () => (prj.snap.loaded ? Promise.resolve(prj.snap) : refreshProjects()),
  teams: () => (teamLibrary.snap.rows ? Promise.resolve(teamLibrary.snap.rows) : refreshTeams()),
  routines: () => (routines.state.loading ? (routines.inflight || readAgentRoutines()) : Promise.resolve()),
  skills: () => (skl.snap.loaded ? Promise.resolve() : refreshSkills()),
  activity: prefetchAudit,
})

/* ── 설계 어시스턴트 Del 의 켜고 끔 ─────────────────────── */
// 실행체 후보 저장소(`refreshPlatformCandidates` · `usePlatformCandidates`)는 Settings › Design assistant 와 함께 그 확장으로 옮겼다가(C1-33) D651 3단계에
// 걷었다 - Del 은 채팅 엔진의 Claude Code 구독으로만 돌아 그 칸은 카탈로그의 모델 행만 읽는다. 그래서 지금은 `onApiKeysChanged` 를 듣는 곳이 없다.
// Repository 의 Del 스킬 묶음(D557) 저장소도 그 확장으로 옮겼다 - Repository 는 확장의 읽기 전용 묶음 제공자(`assistant.repository`)로 그 묶음을 받는다(C1-34).
// 계획 카드의 벤치마크 근거 저장소(`usePlanEvidence`)는 Chat 의 상대 목록 슬롯과 함께 그 확장으로 옮겼다(C1-35, features/del/chatTargets.js).

// Settings › Design assistant 가 Del 을 켜거나 끈 뒤 보내는 창 사건(D581) — 상대 목록을 이미 읽은 화면(Chat · Agent Hub)이 다시 읽는다
export const DEL_ACCESS_EVENT = 'nabla:del-access'

/** Settings 가 Del 을 켜거나 끈 뒤 부른다 — 이 창은 창 사건으로, 같은 앱의 다른 창은 `localStorage` 의 같은 열쇠(`storage` 사건)로 안다. */
export function announceDelAccess() {
  window.dispatchEvent(new Event(DEL_ACCESS_EVENT))
  try { localStorage.setItem(DEL_ACCESS_EVENT, String(Date.now())) } catch { /* 저장소가 막힌 창 — 이 창만 안다 */ }
}

// Settings › Connections 가 API 키를 바꾼 뒤 보내는 창 사건 — 키에 따라 달라지는 읽기(설계 어시스턴트 확장의 실행체 후보)가 받아 다시 읽는다(C1-33).
// 코어는 누가 받는지 모른다. 이 창 안에서만 돈다(옛날에도 Connections 가 이 창의 저장소만 다시 읽었다)
export const API_KEYS_EVENT = 'nabla:api-keys-changed'

/** API 키를 저장 · 지운 뒤 부른다(Settings › Connections 의 `keysChanged`). 받는 쪽은 사건 안에서 바로 돈다 */
export function announceApiKeysChanged() {
  window.dispatchEvent(new Event(API_KEYS_EVENT))
}

/** API 키가 바뀐 때를 받는다. 끊는 함수를 돌려준다 */
export function onApiKeysChanged(fn) {
  window.addEventListener(API_KEYS_EVENT, fn)
  return () => window.removeEventListener(API_KEYS_EVENT, fn)
}

/* ── 구독 사용량 ────────────────────────────────────────────────── */
// `GET /api/usage` 를 사이드바(SidebarUsage)와 Usage 탭(Stats)이 **한 벌**로 나눠 읽는다(탭마다 폴링 금지).
//   · 사이드바는 서버 캐시만 읽는다(`?cached=1`) — 원격 조회의 주체는 서버의 `warm_usage` 이고, 화면은 그 결과를 읽을 뿐이라
//     프로바이더 호출은 한 건도 늘지 않는다(kimi 토큰 회전 빈도도 그대로다).
//   · Usage 탭이 켜져 있는 동안은 같은 주기로 **전체 읽기**(`api.usage()`)를 한다 — 서버의 TTL 캐시를 거치므로 호출이 늘지 않고
//     캐시를 채워 준다. `Refresh` 만 `?refresh=1` 이다(`refreshUsage(true)`).
//   · 주기는 60초(서버 `warm_usage` 와 같다 - 서버 쪽 주기는 안 바꾼다). 숨은 탭에서는 읽지 않고, 다시 보이면 낡았을 때 바로 읽는다.
//   · 이상한 응답(배열 · 404 · 5xx · 끊김)은 버리고 `error` 만 둔다 - 마지막 `data` 는 유지하고 페이지 오류는 없다.
// 스냅샷 `{ data, full, lastFull, error, at, loaded }`: `full` 은 이 `data` 가 전체 읽기로 온 것인가, `lastFull` 은 마지막 전체 읽기의
// 값이다(Usage 탭이 캐시 읽기의 `no_data` 카드를 보지 않게 - 사이드바가 그 사이에 값을 덮어도 탭은 마지막 전체 값을 든다).
// `at` 은 마지막 성공 읽기의 시각(ms) — 화면이 나이를 계산한다.

const USAGE_POLL_MS = 60_000
const EMPTY_USAGE = { data: null, full: false, lastFull: null, error: null, at: 0, loaded: false }
const usg = {
  snap: EMPTY_USAGE, seats: { cached: 0, full: 0 }, timer: null, inflight: null, fullInflight: null,
  seq: 0, applied: 0, visBound: false, listeners: new Set(),
}

const emitUsage = (patch) => { usg.snap = { ...usg.snap, ...patch }; for (const l of usg.listeners) l() }
const validUsage = (d) => !!d && typeof d === 'object' && !Array.isArray(d)
  && !!d.providers && typeof d.providers === 'object' && !Array.isArray(d.providers)

/** 한 번 읽는다 — `full` 이면 전체 읽기, 아니면 캐시만. `refresh` 는 캐시 우회(사용자가 누를 때만). 늘 풀리고 던지지 않는다
 *  (`data` 또는 null). 요청 순번이 가장 늦은 응답만 저장소에 쓴다 - 늦게 온 앞 요청이 새 결과를 덮지 않는다. */
function readUsage(full, refresh = false) {
  const my = ++usg.seq
  const call = refresh ? api.usage(true) : full ? api.usage() : api.usageCached()
  const promise = Promise.resolve(call)
    .then((d) => {
      if (!validUsage(d)) throw new Error('Unexpected usage response')
      if (my >= usg.applied) {
        usg.applied = my
        const wasFull = full || refresh
        emitUsage({ data: d, full: wasFull, lastFull: wasFull ? d : usg.snap.lastFull, error: null, at: Date.now(), loaded: true })
      }
      return d
    })
    .catch((e) => {
      if (my >= usg.applied) emitUsage({ error: (e && e.message) || String(e), loaded: true })
      return null
    })
    .finally(() => {
      if (usg.inflight === promise) usg.inflight = null
      if (usg.fullInflight === promise) usg.fullInflight = null
      scheduleUsage()
    })
  usg.inflight = promise
  if (full || refresh) usg.fullInflight = promise
  return promise
}

const usageUsers = () => usg.seats.cached + usg.seats.full

function scheduleUsage(ms = USAGE_POLL_MS) {
  if (usageUsers() > 0 && !usg.timer && isDocumentVisible()) usg.timer = setTimeout(tickUsage, ms)
}

function tickUsage() {
  usg.timer = null
  if (usageUsers() === 0 || usg.inflight || !isDocumentVisible()) return
  readUsage(usg.seats.full > 0)
}

function bindUsageVisibility() {
  if (usg.visBound || typeof document === 'undefined') return
  usg.visBound = true
  document.addEventListener('visibilitychange', () => {
    clearTimeout(usg.timer); usg.timer = null
    if (document.visibilityState !== 'visible' || usageUsers() === 0) return
    const age = Date.now() - usg.snap.at
    if (age > USAGE_POLL_MS) tickUsage()
    else scheduleUsage(Math.max(1, USAGE_POLL_MS - age))
  })
}

/** 지금 한 번 다시 읽는다. 기본은 도는 읽기에 합쳐진다. `force` 는 캐시를 우회한다(`?refresh=1`) — 팝오버와 Usage 탭의
 *  새로 고침 버튼, 그리고 막힌 계정의 Retry · 로그인을 마친 뒤만 쓴다. `full` 은 캐시를 우회하지 않는 전체 읽기(`api.usage()`)다 -
 *  계정 폴더를 바꾼 직후처럼 서버가 한 계정의 캐시만 비웠을 때, 그 칸만 새로 조회하고 나머지는 TTL 캐시를 탄다.
 *  `afterChange` 는 서버가 **방금 바뀌었다**는 표지다 - 바뀌기 전에 시작한 도는 읽기(Usage 탭의 주기 읽기 · Refresh)에 합치지 않고 새 요청을 보낸다. 합치면 새 폴더는
 *  조회되지 않고 저장 전의 응답이 화면에 남는다. 그 옛 응답이 늦게 와도 요청 순번(`seq` · `applied`)이 버려 새 결과를 덮지 못한다.
 *  켜 둔 자리가 없어도 읽는다. 늘 풀린다(`data` 또는 null) — 실패는 저장소의 `error` 다. */
export function refreshUsage(force = false, { full = false, afterChange = false } = {}) {
  const shared = afterChange ? null : full ? usg.fullInflight : usg.inflight
  if (shared && !force) return shared
  clearTimeout(usg.timer); usg.timer = null
  return readUsage(full || usg.seats.full > 0, force)
}

const subscribeUsage = (l) => { usg.listeners.add(l); return () => usg.listeners.delete(l) }
const usageSnapshot = () => usg.snap
const emptyUsage = () => EMPTY_USAGE

/** 구독 사용량 스냅샷 — `{ data, full, lastFull, error, at, loaded }`. `full: true` 면 이 자리는 전체 읽기를 원한다(Usage 탭).
 *  `enabled` 가 거짓이면 빈 값이고 폴링에 끼지 않는다. 자리가 여럿이어도 요청은 주기에 한 번이다. */
export function useLiveUsage({ full = false, enabled = true } = {}) {
  const shellOpen = useShellDataOpen()
  useEffect(() => {
    // 캐시만 읽는 자리(레일)의 첫 읽기는 첫 화면 문을 따른다 - 전체 읽기(Usage 탭)는 사람이 연 화면이라 바로 읽는다
    if (!enabled || (!full && !shellDataOpenNow())) return undefined
    bindUsageVisibility()
    const key = full ? 'full' : 'cached'
    usg.seats[key] += 1
    // 첫 자리이거나, 값이 낡았거나, 전체 읽기를 원하는데 아직 전체 값이 없으면 바로 읽는다
    const needNow = usageUsers() === 1 || Date.now() - usg.snap.at > USAGE_POLL_MS
    if (full && !usg.snap.lastFull && !usg.fullInflight) {
      // 사이드바의 캐시 읽기가 이미 떠 있어도 전체 읽기는 따로 바로 시작한다(그 읽기는 캐시만이라 탭이 쓸 값이 아니다)
      clearTimeout(usg.timer); usg.timer = null
      readUsage(true)
    } else if (needNow && !usg.inflight) { clearTimeout(usg.timer); usg.timer = null; tickUsage() } else scheduleUsage()
    return () => {
      usg.seats[key] -= 1
      if (usageUsers() === 0) { clearTimeout(usg.timer); usg.timer = null }
    }
  }, [enabled, full, shellOpen])
  return useSyncExternalStore(subscribeUsage, enabled ? usageSnapshot : emptyUsage, emptyUsage)
}

/* ── 프로젝트 등록부 (WP11 · D224) ──────────────────────────────── */
// `GET /api/projects` 한 벌을 Workspace 탭(목록)과 Chat 의 프로젝트 칩이 나눠 읽는다(탭마다 폴링 금지). 구독 사용량 저장소와 같은 꼴이다 - 보이는 자리 수 ·
// 타이머 하나(30초) · 숨은 창은 쉰다 · 다시 보이면 낡았을 때 바로 읽는다(ADE PRD M1).
//   · 404 는 "이 판에는 등록부 라우트가 없다" 다 - `{ projects: [], available: false }` 로 두고 화면이 물러난다(설계 메모 §3.6). Chat 의 칩은 그려지지 않는다.
//   · 403 은 "이 자격으로는 못 읽는다" 다 - 등록부는 이 PC 주인의 것(`host` 능력)이라 공유 모드의 멤버 계정은 늘 거절된다. 다시 해도 같으므로 오류 + Retry 가
//     아니라 `available: false` 와 서버의 문장(`denied`)으로 두고 화면이 까닭 한 줄로 물러난다. 30초 읽기는 그대로 돈다(주인으로 다시 들어오면 풀린다).
//   · 그 밖의 실패(서버 꺼짐 · 5xx · 이상한 응답)는 "없다" 가 아니다 - 마지막 값을 두고 `error` 만 단다.
//   · 요청 순번이 가장 늦은 응답만 쓴다(늦게 온 앞 요청이 새 결과를 덮지 않는다). 값이 같으면 새 객체를 내지 않아 구독자가 다시 그려지지 않는다.
//   · 보이는 프로젝트만 읽는다 - 숨긴 줄은 Workspace 목록이 보일 때 따로 한 번 읽는다(features/workspace/Workspace.jsx 의 useHiddenProjects).
//   · 이 창이 숨기기에 성공한 프로젝트는 다시 읽기를 기다리지 않고 바로 뺀다(dropProject) - 그 다시 읽기가 실패해도 낡은 줄이 남지 않는다.
// 스냅샷 `{ projects, available, denied, error, loaded }`: 읽기 전에는 projects · available 이 null, error · denied 는 문장 또는 '' 이다.

const PROJECTS_POLL_MS = 30_000
const EMPTY_PROJECTS = { projects: null, available: null, denied: '', error: '', loaded: false }
const prj = {
  snap: EMPTY_PROJECTS, seats: 0, timer: null, inflight: null, seq: 0, applied: 0, at: 0, visBound: false, listeners: new Set(),
}

// 읽은 시각(`at`)은 스냅샷 밖에 둔다 - 폴링이 값은 그대로인데 객체만 바꾸는 일이 없게
function emitProjects(next) {
  if (JSON.stringify(next) === JSON.stringify(prj.snap)) return
  prj.snap = next
  for (const l of prj.listeners) l()
}

/** 한 번 읽는다. 늘 풀리고 던지지 않는다 - 결과는 저장소의 스냅샷이다. 성공과 404 만 `applied` 를 올린다(오류는 더 새로운 성공을 가리지 못한다). */
function readProjects() {
  const my = ++prj.seq
  const promise = Promise.resolve()
    .then(() => api.projects())
    .then((doc) => {
      const rows = projectRows(doc)
      if (!rows) throw new Error('Unexpected response from the server')
      if (my < prj.applied) return
      prj.applied = my
      prj.at = Date.now()
      emitProjects({ projects: rows, available: true, denied: '', error: '', loaded: true })
      followProjectPictures(rows)
    })
    .catch((e) => {
      if (my < prj.applied) return
      if (e && (e.status === 404 || e.status === 403)) {
        prj.applied = my
        prj.at = Date.now()
        emitProjects({ projects: [], available: false, denied: e.status === 403 ? (e.message || 'Not allowed') : '', error: '', loaded: true })
      } else {
        emitProjects({ ...prj.snap, error: (e && e.message) || String(e), loaded: true })
      }
    })
    .finally(() => {
      if (prj.inflight === promise) prj.inflight = null
      scheduleProjects()
    })
  prj.inflight = promise
  return promise
}

function scheduleProjects(ms = PROJECTS_POLL_MS) {
  if (prj.seats > 0 && !prj.timer && isDocumentVisible()) prj.timer = setTimeout(tickProjects, ms)
}

function tickProjects() {
  prj.timer = null
  if (prj.seats === 0 || prj.inflight || !isDocumentVisible()) return
  readProjects()
}

function bindProjectsVisibility() {
  if (prj.visBound || typeof document === 'undefined') return
  prj.visBound = true
  document.addEventListener('visibilitychange', () => {
    clearTimeout(prj.timer); prj.timer = null
    if (document.visibilityState !== 'visible' || prj.seats === 0) return
    const age = Date.now() - prj.at
    if (age > PROJECTS_POLL_MS) tickProjects()
    else scheduleProjects(Math.max(1, PROJECTS_POLL_MS - age))
  })
}

/** 등록부를 다시 읽는다(추가 · 일이 끝난 뒤). 기본은 도는 읽기에 합쳐지고 `force` 는 새로 읽는다. 켜 둔 자리가 없어도 읽는다. 늘 풀린다 - 스냅샷으로. */
export function refreshProjects(force = false) {
  if (prj.inflight && !force) return prj.inflight.then(() => prj.snap)
  clearTimeout(prj.timer); prj.timer = null
  return readProjects().then(() => prj.snap)
}

/** 숨기기에 성공한 프로젝트를 보이는 목록에서 바로 뺀다(D536 4). 다시 읽기를 기다리면 그 읽기가 실패했을 때 낡은 줄이 남아, 그 줄로 다시 연 설정 창을 다음 읽기가
 *  닫았다(Codex 6차 검토 P2). 순번을 올려 그 전에 떠난 읽기(숨기기 전의 목록일 수 있다)가 늦게 와도 그 줄을 되살리지 않는다. */
export function dropProject(projectId) {
  prj.applied = ++prj.seq
  if (prj.snap.projects) emitProjects({ ...prj.snap, projects: prj.snap.projects.filter((p) => p.project_id !== projectId) })
}

const subscribeProjects = (l) => { prj.listeners.add(l); return () => prj.listeners.delete(l) }
const projectsSnapshot = () => prj.snap

/** `{ projects, available, denied, error, loaded }` - `active` 가 참인 동안만 30초마다 읽는다(자리가 여럿이어도 요청은 주기에 한 번). 첫 자리이거나 30초가
 *  지났으면 바로 읽는다. `available === false` 면 이 판에 등록부가 없거나(404) 이 자격으로 못 읽는다(403 - `denied` 가 서버의 문장) - 목록은 안내 한 줄이고 Chat 의
 *  프로젝트 칩은 그려지지 않는다. */
export function useLiveProjects(active = true) {
  useEffect(() => {
    if (!active) return undefined
    bindProjectsVisibility()
    prj.seats += 1
    if ((prj.seats === 1 || Date.now() - prj.at > PROJECTS_POLL_MS) && !prj.inflight) { clearTimeout(prj.timer); prj.timer = null; tickProjects() }
    else scheduleProjects()
    return () => {
      prj.seats -= 1
      if (prj.seats === 0) { clearTimeout(prj.timer); prj.timer = null }
    }
  }, [active])
  return useSyncExternalStore(subscribeProjects, projectsSnapshot, projectsSnapshot)
}

/* ── 프로젝트를 더하는 일 (WP11 · D224) ─────────────────────────── */
// Add project 의 네 길은 모두 서버의 백그라운드 일이다(`POST /api/projects` 가 202 로 일을 준다 - 로컬 폴더 등록도). 이 창이 띄운 일의 목록 한 벌을
// Workspace 목록의 일 줄과 창의 일 보기가 같이 본다 - 일 목록 라우트는 없으므로(설계 메모 §3.4) 새로 고침하면 화면은 그 일을 잊고, 서버에서 끝난 일은
// 다음 등록부 읽기에 프로젝트로 선다. 새 로컬 레포는 첫 읽기를 바로 보내 완료를 기다린다. 다른 일과 기한을 넘긴 일은
// 0.5초 뒤부터 1.5초마다 읽는다. 숨은 창은 쉰다. 일이 `done` 이 되면 등록부를 바로 다시 읽는다.
// 줄 `{ job_id, name, source, state, step, progress, project, project_id, error, cleanup, notice }` - `notice` 는 멈추기 요청이 닿지 않았을 때의 문장(지역)이다.

const JOB_FIRST_POLL_MS = 500
const JOB_POLL_MS = 1500
const NO_JOBS = []
const pjob = { rows: NO_JOBS, timer: null, inflight: false, polling: new Set(), listeners: new Set() }
const isJobActive = (row) => row.state === 'running' || row.state === 'cancelling'

function setJobs(rows) {
  pjob.rows = rows
  for (const l of pjob.listeners) l()
}

// 줄 하나만 바꾼다 - 줄이 없으면(치워졌다) 아무것도 안 하고, 값이 그대로면 구독자를 깨우지 않는다. 바뀐(또는 그대로인) 줄을 돌려준다
function patchJob(id, patch) {
  const row = pjob.rows.find((r) => r.job_id === id)
  if (!row) return null
  if (Object.keys(patch).every((k) => row[k] === patch[k])) return row
  const next = { ...row, ...patch }
  setJobs(pjob.rows.map((r) => (r === row ? next : r)))
  return next
}

// 읽은 결과를 줄에 얹는다. 끝난 줄은 늦게 온 응답이 되돌리지 못하고, 멈추는 중에 도착한 "아직 도는 중" 은 멈추는 중을 되돌리지 못한다(서버가 끝났다고 말해야 바뀐다)
function applyJob(id, view) {
  const row = pjob.rows.find((r) => r.job_id === id)
  if (!row || !isJobActive(row)) return
  const state = row.state === 'cancelling' && view.state === 'running' ? 'cancelling' : view.state
  patchJob(id, { ...view, state })
  if (state === 'done') refreshProjects(true)
}

async function pollJob(id, waitMs = 0) {
  if (pjob.polling.has(id)) return
  pjob.polling.add(id)
  try {
    applyJob(id, jobView(await api.projectJob(id, waitMs)))
  } catch (e) {
    if (e && e.status === 404) applyJob(id, { ...jobView(null), state: 'failed', error: 'This job is no longer known' })
    // 그 밖의 실패(서버 꺼짐 · 5xx)는 일이 끝났다는 뜻이 아니다 - 마지막 값을 두고 다음 틱에 다시 묻는다
  } finally {
    pjob.polling.delete(id)
  }
}

function scheduleJobs(ms = JOB_POLL_MS) {
  if (!pjob.timer && pjob.rows.some(isJobActive)) pjob.timer = setTimeout(tickJobs, ms)
}

async function tickJobs() {
  pjob.timer = null
  if (pjob.inflight) return
  const active = pjob.rows.filter(isJobActive)
  if (!active.length) return
  if (typeof document !== 'undefined' && document.visibilityState !== 'visible') { scheduleJobs(); return }
  pjob.inflight = true
  try { await Promise.all(active.map((r) => pollJob(r.job_id))) }
  finally { pjob.inflight = false }
  scheduleJobs()
}

/** 방금 시작한 일을 쫓기 시작한다 - `doc` 은 `POST /api/projects` 가 돌려준 일 그대로이고 `name` 은 화면이 말할 이름이다. 이미 쫓는 일이면 아무것도
 *  안 한다. 끝난 지난 줄은 이때 치운다. 응답이 벌써 끝난 일이면(빠른 로컬 등록) 등록부를 바로 다시 읽는다. */
export function trackProjectJob(doc, name = '', { waitForLocal = false } = {}) {
  const id = doc && typeof doc === 'object' && typeof doc.job_id === 'string' ? doc.job_id : ''
  if (!id || pjob.rows.some((r) => r.job_id === id)) return
  const view = jobView(doc)
  const row = { job_id: id, name: String(name || ''), source: typeof doc.source === 'string' ? doc.source : '', ...view, notice: '' }
  setJobs([...pjob.rows.filter((r) => r.state !== 'done'), row])
  if (view.state === 'done') refreshProjects(true)
  // 이미 도는 클론의 타이머와 무관하게 시작한다. 예전 서버가 즉시 진행 중으로 답해도 일반 폴링이 이어진다.
  if (waitForLocal && isJobActive(row) && (typeof document === 'undefined' || document.visibilityState === 'visible')) {
    pollJob(id, JOB_POLL_MS)
  }
  scheduleJobs(JOB_FIRST_POLL_MS)
}

/** 일을 멈춘다 - 줄은 바로 `cancelling` 이 되고, 서버가 돌려준 결과(`cancelled` · 이미 끝났으면 `done`)를 그대로 얹는다. 요청이 닿지 않으면 도는 일로
 *  되돌리고 `notice` 에 문장을 단다(일이 이미 사라졌으면 404 - 끝난 일로 둔다). */
export async function cancelProjectJob(id) {
  const row = pjob.rows.find((r) => r.job_id === id)
  if (!row || row.state !== 'running') return
  patchJob(id, { state: 'cancelling', notice: '' })
  try {
    applyJob(id, jobView(await api.cancelProjectJob(id)))
  } catch (e) {
    if (e && e.status === 404) applyJob(id, { ...jobView(null), state: 'failed', error: 'This job is no longer known' })
    else if (pjob.rows.find((r) => r.job_id === id)?.state === 'cancelling') patchJob(id, { state: 'running', notice: (e && e.message) || String(e) })
  }
  scheduleJobs()
}

/** 줄을 치운다(실패 · 멈춤 줄의 `Dismiss`, 창이 끝난 일의 결과를 가져간 뒤). 도는 일의 줄을 치우면 쫓기만 그만두고 서버의 일은 계속된다. */
export function dismissProjectJob(id) {
  if (pjob.rows.some((r) => r.job_id === id)) setJobs(pjob.rows.filter((r) => r.job_id !== id))
}

const subscribeJobs = (l) => { pjob.listeners.add(l); return () => pjob.listeners.delete(l) }
const jobsSnapshot = () => pjob.rows

/** 이 창이 띄운 일의 줄 목록 - 줄이 바뀔 때만 새 배열이다. */
export function useProjectJobs() {
  return useSyncExternalStore(subscribeJobs, jobsSnapshot, jobsSnapshot)
}

// 맡긴 일의 주소는 연결 id 와 다르다. 빈 스레드로 걸러 본문 없이 주소록만 한 번 읽는다.
const workDirectory = collection(() => api.assistantWork({ thread_id: '' }).then((out) => out.assistants || []), { dedupe: true })

export function useWorkAssistant(address) {
  const { rows } = useCollection(workDirectory, address?.startsWith('pa:home-'))
  return rows?.find((row) => row.address === address)
}
