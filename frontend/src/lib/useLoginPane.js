// 줄 안의 로그인 카드(D474)의 상태 한 벌 — Agents 탭과 계정 줄(Agent Hub · Usage)이 같이 쓴다.
//
// · pane  — 열려 있는 카드 {agentId, title}. null 이면 닫혔다.
// · watchIds — 세션이 실제로 만들어진 모든 로그인 시도. 카드를 닫거나 다른 계정의 로그인을 시작해도 결과를 계속 기다린다.
//   정산 기한 뒤에는 느린 fresh 폴링으로 전환한다. 공식 신원 프로브가 여러 피어를 차례대로 재면 기한보다 늦게 중복 제거 영수증이 올 수 있다.
//   이번 시도 이후 보낸 fresh 조회의 성공 또는 중복 영수증만 기다림을 끝낸다(D640). 같은 등록의 새 세션은 이전 시도를 대체한다.
import { useCallback, useEffect, useRef, useState } from 'react'
import { confirmsDuplicateSignIn, confirmsSignIn, duplicateSignInNotice, duplicateSignInOutcome, signInLatch } from './signInCard.js'
import { statusRead, statusRequestMark, useAgentStatuses } from './useAgentStatus.js'

export const LOGIN_SETTLE_MS = 30_000

/** 카드가 쓰는 기한과 증거다. 다시 로그인할 때는 명령이 끝난 뒤에 보낸 조회부터 받는다. */
export function useSignInConfirmation({ status, mark, attempt, tracking, exited, codeSent = false }) {
  const signedAtOpen = useRef(status?.logged_in === true)
  const [exit, setExit] = useState(null)
  const [timeoutAttempt, setTimeoutAttempt] = useState(null)
  const [held, setHeld] = useState(null)
  const [dupHeld, setDupHeld] = useState(null)
  const currentExit = exit?.attempt === attempt ? exit : null
  const boundary = signedAtOpen.current ? currentExit?.mark : mark
  const read = statusRead(status)
  const latch = tracking ? signInLatch(held, read, boundary, attempt) : null
  const dupMine = dupHeld && dupHeld.attempt === attempt ? dupHeld : null
  const dupLatch = tracking ? (dupMine || (confirmsDuplicateSignIn(read, boundary)
    ? { seq: read.seq, attempt, outcome: duplicateSignInOutcome(status) } : null)) : null
  useEffect(() => { if (latch !== held) setHeld(latch) }, [latch, held])
  useEffect(() => { if (dupLatch !== dupHeld) setDupHeld(dupLatch) }, [dupLatch, dupHeld])
  useEffect(() => {
    if (tracking && exited) setExit({ attempt, mark: statusRequestMark() })
  }, [tracking, exited, attempt])
  const waiting = tracking && (exited || codeSent)
  useEffect(() => {
    if (!waiting) return undefined
    const timer = setTimeout(() => setTimeoutAttempt(attempt), LOGIN_SETTLE_MS)
    return () => clearTimeout(timer)
  }, [waiting, attempt])
  return { signedIn: Boolean(latch), duplicate: Boolean(dupLatch), duplicateOutcome: dupLatch?.outcome ?? null, timedOut: timeoutAttempt === attempt }
}

// 중복 영수증의 서버 보존 기간(60초)보다 짧은 간격으로 정산 이후에도 읽는다.
const LOGIN_POLL_MS = 3000
const LOGIN_RECEIPT_POLL_MS = 15000

export function useLoginPane({ settleMs = LOGIN_SETTLE_MS } = {}) {
  const [pane, setPane] = useState(null)
  const [watch, setWatch] = useState({ ids: [], pollMs: 0 })
  const timers = useRef(new Map())
  const attempts = useRef(new Map())
  const publish = useCallback(() => {
    const ids = [...attempts.current.keys()]
    const fast = [...attempts.current.values()].some((a) => a.fast)
    setWatch({ ids, pollMs: ids.length ? (fast ? LOGIN_POLL_MS : LOGIN_RECEIPT_POLL_MS) : 0 })
  }, [])
  useEffect(() => () => {
    for (const timer of timers.current.values()) clearTimeout(timer)
  }, [])
  const open = useCallback((agentId, title) => setPane({ agentId, title }), [])
  const begin = useCallback((agentId, { signedInAtStart = false, context = null } = {}) => {
    clearTimeout(timers.current.get(agentId))
    timers.current.delete(agentId)
    attempts.current.set(agentId, { mark: statusRequestMark(), signedInAtStart, settledMark: null, context, fast: true })
    publish()
  }, [publish])
  // 다시 로그인할 때에는 이전 신원의 성공 상태로 정산을 멈추지 않는다.
  const confirms = useCallback((agentId, status) => {
    const current = attempts.current.get(agentId)
    return Boolean(current && confirmsSignIn(statusRead(status), current.signedInAtStart ? current.settledMark : current.mark))
  }, [])
  const closePane = useCallback(() => setPane(null), [])
  // 창이 끝났거나 닫혔다 - 빠른 폴링을 늦추되 확인되지 않은 시도는 보존한다.
  const settle = useCallback((agentId, { exited = false } = {}) => {
    const current = attempts.current.get(agentId)
    if (!current) return
    // 닫기만 한 재로그인은 옛 성공 상태로 끝내지 않는다. 실제 종료 뒤의 조회만 성공으로 인정한다.
    if (exited && current.settledMark == null) current.settledMark = statusRequestMark()
    clearTimeout(timers.current.get(agentId))
    timers.current.set(agentId, setTimeout(() => {
      if (attempts.current.get(agentId) !== current) return
      timers.current.delete(agentId)
      current.fast = false
      publish()
    }, settleMs))
  }, [settleMs, publish])
  const settleOutstanding = useCallback(() => {
    for (const [id, current] of attempts.current) {
      if (current.fast && !timers.current.has(id)) settle(id)
    }
  }, [settle])
  const stopWatching = useCallback((agentId) => {
    clearTimeout(timers.current.get(agentId))
    timers.current.delete(agentId)
    if (attempts.current.delete(agentId)) publish()
  }, [publish])
  // 중복 영수증은 부모가 한 번만 소비한다. 사라진 등록에도 fresh 조회의 답이 도착할 수 있다.
  const takeDuplicate = useCallback((agentId, status) => {
    const current = attempts.current.get(agentId)
    if (!current || !confirmsDuplicateSignIn(statusRead(status), current.mark)) return null
    const outcome = duplicateSignInOutcome(status)
    stopWatching(agentId)
    return { context: current.context, outcome }
  }, [stopWatching])
  return { pane, watchIds: watch.ids, pollMs: watch.pollMs, open, begin, closePane, settle, settleOutstanding, stopWatching, confirms, takeDuplicate }
}

/** 화면보다 오래 사는 로그인 감시. 영수증은 표시하는 화면이 없어도 받으며 사람이 닫을 때까지 보존한다. */
export function useLoginWatch({ visible = true, onDuplicate = null, onConfirmed = null } = {}) {
  const login = useLoginPane()
  const { statuses, refresh } = useAgentStatuses(login.watchIds, login.watchIds.length > 0, login.pollMs,
    login.watchIds, { freshPoll: true })
  const [receipts, setReceipts] = useState([])
  const dismiss = useCallback((agentId) => setReceipts((cur) => cur.filter((r) => r.agentId !== agentId)), [])
  const begin = useCallback((agentId, options) => {
    // 같은 등록의 실제 새 세션은 서버에서도 이전 영수증을 대체한다. 같은 자리에서 그 제공자의 다른 계정으로 다시 시작해도 "이미 이어진 계정" 은 지난 일이다 -
    // 남은 일(지우지 못한 계정 · 되돌리지 못한 설정)을 말하는 영수증은 사람이 닫을 때까지 둔다
    const at = options?.context
    const past = (r) => Boolean(at?.providerId) && r.context?.providerId === at.providerId && r.context.surface === at.surface && !duplicateSignInNotice(r.outcome).detail
    setReceipts((cur) => cur.filter((r) => r.agentId !== agentId && !past(r)))
    login.begin(agentId, options)
  }, [login.begin])
  useEffect(() => {
    if (!visible) login.settleOutstanding()
  }, [visible, login.watchIds, login.settleOutstanding])
  useEffect(() => {
    for (const agentId of login.watchIds) {
      const status = statuses[agentId]
      const receipt = login.takeDuplicate(agentId, status)
      if (receipt) {
        setReceipts((cur) => [...cur.filter((r) => r.agentId !== agentId), { agentId, ...receipt }])
        onDuplicate?.(agentId, receipt)
      } else if (login.confirms(agentId, status)) {
        login.stopWatching(agentId)
        onConfirmed?.(agentId)
      }
    }
  }, [statuses, login.watchIds])  // eslint-disable-line react-hooks/exhaustive-deps
  return { ...login, begin, statuses, refresh, receipts, dismiss }
}
