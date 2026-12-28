// Chat 탭에 열어 달라고 맡긴 것 하나 - 모듈 수준 저장소다(Provider 없음, engineStatus.js 와 같은 꼴).
// `build-agent` · `prompt-draft` 부탁은 실제 초안 생성이 끝날 때까지 `done` 약속을 쥐고, 시간 초과·새 부탁·취소 시 `AbortController`로 늦은 초안 생성을 막는다.
import { useSyncExternalStore } from 'react'

const BUILD_AGENT_TIMEOUT_MS = 20_000
const ABORTED_SIGNAL = (() => { const c = new AbortController(); c.abort(); return c.signal })()
const isDraftRequestKind = (kind) => kind === 'build-agent' || kind === 'prompt-draft'

let pending = null          // {kind, agentId | threadId | view, at, seq}
let activeBuild = null      // 아직 끝나지 않은 in-flight 초안 부탁(`build-agent` · `prompt-draft`)
let seq = 0
const listeners = new Set()
const waiters = new WeakMap()
const emit = () => { for (const fn of [...listeners]) fn() }

const clearWaiter = (request) => {
  const waiter = request ? waiters.get(request) : null
  if (!waiter) return null
  waiters.delete(request)
  if (waiter.timer !== null) clearTimeout(waiter.timer)
  if (activeBuild === request) activeBuild = null
  return waiter
}

/** 진행 중인 `build-agent` 부탁의 취소 신호 */
export function openRequestSignal(request) {
  const waiter = request ? waiters.get(request) : null
  return waiter ? waiter.controller.signal : ABORTED_SIGNAL
}

export function settleOpenRequest(request, result) {
  const waiter = clearWaiter(request)
  if (!waiter) return
  if (result?.ok !== true) waiter.controller.abort()
  waiter.resolve(result)
}

export function cancelOpenRequest(request, reason = 'cancelled') {
  if (!request) return
  takeOpenRequest(request)
  const waiter = clearWaiter(request)
  if (!waiter) return
  waiter.controller.abort()
  waiter.resolve({ ok: false, reason })
}

export function cancelActiveBuildRequest(reason = 'chat_unavailable') {
  if (isDraftRequestKind(pending?.kind)) cancelOpenRequest(pending, reason)
  if (activeBuild) cancelOpenRequest(activeBuild, reason)
}

const put = (request) => {
  if (pending) cancelOpenRequest(pending, 'cancelled')
  if (activeBuild) cancelOpenRequest(activeBuild, 'cancelled')
  const next = { ...request, seq: ++seq }
  pending = next
  emit()
  return next
}

/** `environmentId` 는 본인의 다른 컴퓨터에 있는 에이전트의 자리다(D886) - 없으면 이 PC 의 에이전트다 */
export const requestOpenAgent = (agentId, { environmentId } = {}, now = Date.now()) => put({ kind: 'agent', agentId, environmentId, at: now })
export const requestOpenThread = (threadId, now = Date.now()) => put({ kind: 'thread', threadId, at: now })
export const requestOpenBotChat = (sessionId, now = Date.now()) => put({ kind: 'bot-chat', sessionId, at: now })
export const requestOpenView = (view, now = Date.now()) => put({ kind: 'view', view, at: now })
/** Nabla Connect 로 이은 PC 하나를 Chat 에 보인다(D684) - 이 PC 로 떨어지지 않게 그 PC 의 환경 id 를 끝까지 싣는다. `label` 은 런타임 목록에 이름이 오기 전까지의 이름,
 *  `threadId` 는 그 PC 의 대화 하나(D885 - 다른 컴퓨터에 있는 조직의 세션)이다. 없으면 그 PC 의 최근 대화가 열린다 */
export const requestOpenEnvironment = (environmentId, { label, threadId } = {}, now = Date.now()) =>
  put({
    kind: 'environment', environmentId, label: typeof label === 'string' ? label : '',
    ...(typeof threadId === 'string' && threadId ? { threadId } : {}), at: now,
  })

function trackDraftRequest(request, timeoutMs) {
  const controller = new AbortController()
  activeBuild = request
  const done = new Promise((resolve) => {
    const timer = Number.isFinite(timeoutMs) && timeoutMs > 0
      ? setTimeout(() => cancelOpenRequest(request, 'chat_unavailable'), timeoutMs)
      : null
    timer?.unref?.()
    waiters.set(request, { resolve, timer, controller })
  })
  return { request, done, signal: controller.signal }
}

export function requestOpenBuildAgent(draft, now = Date.now(), { timeoutMs = BUILD_AGENT_TIMEOUT_MS } = {}) {
  const request = put({
    kind: 'build-agent',
    provider: typeof draft?.provider === 'string' ? draft.provider.trim() : '',
    providerLabel: typeof draft?.providerLabel === 'string' ? draft.providerLabel.trim() : '',
    model: typeof draft?.model === 'string' ? draft.model.trim() : '',
    at: now,
  })
  return trackDraftRequest(request, timeoutMs)
}

/** Chat 작성창에 프롬프트를 미리 채워 넣는 초안 부탁(자동 전송하지 않는다). `folder` 를 실으면 그 폴더의 프로젝트에서 열린다 */
export function requestOpenPromptDraft(draft, now = Date.now(), { timeoutMs = BUILD_AGENT_TIMEOUT_MS } = {}) {
  const request = put({
    kind: 'prompt-draft',
    prompt: typeof draft?.prompt === 'string' ? draft.prompt.replace(/\r\n?/g, '\n').trim() : '',
    draftKind: typeof draft?.kind === 'string' ? draft.kind.trim().toLowerCase() : '',
    folder: typeof draft?.folder === 'string' ? draft.folder.trim() : '',
    at: now,
  })
  return trackDraftRequest(request, timeoutMs)
}

/** 보낸(또는 버린) 부탁을 걷는다 - 그 사이 새 부탁이 왔으면 새 부탁은 남는다 */
export function takeOpenRequest(request) {
  if (!pending || !request || pending.seq !== request.seq) return
  pending = null
  emit()
}

const subscribe = (fn) => { listeners.add(fn); return () => listeners.delete(fn) }
const snapshot = () => pending
const latest = () => seq

export const useLatestOpenSeq = () => useSyncExternalStore(subscribe, latest, latest)
export const currentOpenRequest = snapshot
export const useOpenRequest = () => useSyncExternalStore(subscribe, snapshot, snapshot)
