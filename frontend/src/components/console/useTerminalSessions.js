import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../api.js'
import { matchNodeTerminalSession } from '../../lib/terminalMatch.js'
import { intervalWhileVisible } from '../../lib/visiblePoll.js'

// 세션 폴링 간격 — pty 세션은 노드가 시작될 때 생긴다(첫 send). 살아 있는 동안만 2초마다, 가려진 창에서는 쉰다.
export const TERMINALS_POLL_MS = 2000
const SESSION_ABORT_BACKOFF_MS = [6000, 10000, 15000]

let sharedWaiter = null
let sharedController = null
let sharedAbortTimer = null
let sharedStartedAt = 0
let sharedTimeoutStep = 0
let activeSessions = 0
let activePollingSessions = 0

function clearAbortTimer() {
  if (sharedAbortTimer !== null) { clearTimeout(sharedAbortTimer); sharedAbortTimer = null }
}

function currentAbortMs() {
  return SESSION_ABORT_BACKOFF_MS[Math.min(sharedTimeoutStep, SESSION_ABORT_BACKOFF_MS.length - 1)]
}

function armAbortTimer() {
  clearAbortTimer()
  if (!sharedController || activePollingSessions === 0) return
  const controller = sharedController
  const remaining = Math.max(1, currentAbortMs() - (Date.now() - sharedStartedAt))
  sharedAbortTimer = setTimeout(() => {
    if (sharedController === controller) {
      sharedTimeoutStep = Math.min(sharedTimeoutStep + 1, SESSION_ABORT_BACKOFF_MS.length - 1)
      abortCurrentRequest()
    }
  }, remaining)
}

function abortCurrentRequest() {
  clearAbortTimer()
  if (sharedController) {
    const controller = sharedController
    sharedController = null
    sharedStartedAt = 0
    try { controller.abort() } catch { /* ignore */ }
  }
}

function abortSharedPull(reason = Object.assign(new Error('Aborted'), { name: 'AbortError' })) {
  abortCurrentRequest()
  sharedTimeoutStep = 0
  if (sharedWaiter) {
    const waiter = sharedWaiter
    sharedWaiter = null
    waiter.reject(reason)
  }
}

// 라이브 콘솔의 2초 폴링도 단계적 취소 시한(6→10→15초)과 진행 중 요청 합류를 둬 멈춘 응답이 HTTP/1.1 연결 풀을 점유하지 않게 한다.
// 명시적 Reconnect(`force: true`)나 소켓 회수 때는 기존 소켓만 닫고 공유 대기자(`sharedWaiter`)는 유지해
// `poll: false` 구독자까지 다음 응답을 함께 받으며, `poll: false` 만 있을 때는 강제 취소를 걸지 않는다.
function pullTerminals({ force = false } = {}) {
  if (!force && sharedWaiter && sharedController) return sharedWaiter.promise
  if (force) {
    sharedTimeoutStep = 0
    abortCurrentRequest()
  }
  if (!sharedWaiter) {
    let resolve
    let reject
    const promise = new Promise((res, rej) => { resolve = res; reject = rej })
    sharedWaiter = { promise, resolve, reject }
  }
  const waiter = sharedWaiter
  const controller = typeof AbortController === 'function' ? new AbortController() : null
  sharedController = controller
  sharedStartedAt = Date.now()
  armAbortTimer()
  let req
  try {
    req = controller ? api.terminals({ signal: controller.signal }) : api.terminals()
  } catch (err) {
    if (sharedController === controller) abortSharedPull(err)
    return waiter.promise
  }
  Promise.resolve(req).then(
    (list) => {
      if (sharedController !== controller) return
      clearAbortTimer()
      sharedController = null
      sharedStartedAt = 0
      sharedTimeoutStep = 0
      if (sharedWaiter === waiter) {
        sharedWaiter = null
        waiter.resolve(list)
      }
    },
    (err) => {
      if (sharedController !== controller) return
      clearAbortTimer()
      sharedController = null
      sharedStartedAt = 0
      sharedTimeoutStep = 0
      if (sharedWaiter === waiter) {
        sharedWaiter = null
        waiter.reject(err)
      }
    },
  )
  return waiter.promise
}

export function useTerminalSessions({ runId = null, enabled = true, poll = true, resetKey = null } = {}) {
  const [terminals, setTerminals] = useState([])
  const [error, setError] = useState(null)
  const [nonce, setNonce] = useState(0)
  const prevNonce = useRef(0)
  useEffect(() => {
    const isRefetch = nonce !== prevNonce.current
    prevNonce.current = nonce
    if (!enabled) return undefined
    let alive = true
    let attachedPromise = null
    activeSessions += 1
    if (poll) {
      activePollingSessions += 1
      if (sharedController && sharedAbortTimer === null) armAbortTimer()
    }
    if (resetKey !== null) {
      setTerminals([])
      setError(null)
    }
    const pull = (force = false) => {
      const next = pullTerminals({ force })
      if (next === attachedPromise) return
      attachedPromise = next
      next
        .then((list) => {
          if (attachedPromise === next) attachedPromise = null
          if (!alive) return
          setTerminals(list || [])
          setError(null)
        })
        .catch((e) => {
          if (attachedPromise === next) attachedPromise = null
          if (alive && e?.name !== 'AbortError') setError(e.message)
        })
    }
    pull(isRefetch)
    const stopPolling = poll ? intervalWhileVisible(() => pull(false), TERMINALS_POLL_MS) : null
    return () => {
      alive = false
      stopPolling?.()
      activeSessions -= 1
      if (poll) activePollingSessions -= 1
      if (activeSessions === 0) {
        abortSharedPull()
      } else if (activePollingSessions === 0) {
        clearAbortTimer()
        if (sharedWaiter && !sharedController) pullTerminals({ force: false })
      }
    }
  }, [enabled, poll, resetKey, nonce])

  const refetch = useCallback(() => setNonce((n) => n + 1), [])
  return { terminals, error, refetch }
}

export function useNodeTerminalSession({ runId = null, nodeId = null, enabled = true, poll = true } = {}) {
  const resetKey = `${runId ?? ''}:${nodeId ?? ''}`
  const { terminals, error, refetch } = useTerminalSessions({ runId, enabled, poll, resetKey })
  const session = useMemo(
    () => matchNodeTerminalSession(terminals, { runId, nodeId }),
    [terminals, runId, nodeId],
  )
  return { session, sessionId: session ? session.id : null, error, refetch }
}

export function useTerminalAttachment() {
  const [termState, setTermState] = useState('starting')
  const [termErr, setTermErr] = useState(null)
  const [attachNonce, setAttachNonce] = useState(0)
  const reconnect = useCallback(() => {
    setTermState('starting')
    setTermErr(null)
    setAttachNonce((n) => n + 1)
  }, [])
  return { termState, setTermState, termErr, setTermErr, attachNonce, reconnect }
}
