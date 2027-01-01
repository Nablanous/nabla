// 방 하나의 읽기(D766 · D780) - 바뀔 때까지 기다리며 읽는다. 5초마다 묻던 표를 갈음한다. 엔진 세션의 방(`GET /api/projects/{id}/room` - 이 PC 나 본인의 다른 컴퓨터의 것)과 팀 방(`team`
// 슬롯의 useTeamRoom)이 같은 걸음을 쓴다.
//   · 첫 읽기는 기다리지 않고, 그다음부터는 마지막 답의 `cursor` 를 들고 서버에서 기다린다 - 바뀌면 곧바로 온다.
//   · 창이 가려지거나 방을 떠나면 기다리던 요청을 끊는다. 다시 보이면 곧바로 새로 읽는다.
//   · 답은 방마다 이 창의 기억에 남는다 - 방을 오갈 때 마지막 모습이 먼저 서고 새 답이 그 위에 온다. 사람이 바뀌면 지운다(`forgetRooms`).
//   · 실패는 마지막 모습을 두고 문장을 달며 간격을 늘려 다시 읽는다. 볼 수 없게 됐으면(401 · 403 · 404) 기억까지 지우고 멈춘다.
import { useCallback, useEffect, useRef, useState } from 'react'
import { isScopedAccessLost, notifyAccessLost } from '../../lib/accessLost.js'
import { onPageShown, pageHidden } from '../../lib/visiblePoll.js'
import { hostKey, useHostApi } from './hostApi.js'

const WAIT_MS = 25_000
const QUIET_MS = 1_000             // 기다리지 않고 돌아온 그대로인 답이 쉬지 않고 돌지 않게
const FLOOR_MS = 250               // 바뀐 답은 곧바로 그리고 다음 읽기만 이만큼 쉰다 - 늘 곧바로 답하는 서버를 쉬지 않고 두드리지 않게
const SETTLE_MS = 500              // 첫 읽기에 아직 답이 빠진 줄이 있으면 백엔드가 답을 채워 보내는 다음 폴을 이만큼까지 기다려 줄이 위로 뛰지 않게 한다
const RETRY_MS = [1_000, 2_000, 4_000, 8_000]
const KEPT_MAX = 20
const memories = new Set()

/** 방의 열쇠 → 마지막 모습(최근에 본 방 `KEPT_MAX` 개). `drop` 은 하나를 잊는다 */
export function roomMemory() {
  const kept = new Map()
  memories.add(kept)
  return {
    get: (key) => kept.get(key) || null,
    put: (key, doc) => {
      kept.delete(key)
      kept.set(key, doc)
      for (const old of kept.keys()) { if (kept.size <= KEPT_MAX) break; kept.delete(old) }
    },
    drop: (key) => kept.delete(key),
  }
}

/** 다른 사람이 들어왔다 - 앞사람이 본 방의 기억을 모두 지운다 */
export const forgetRooms = () => { for (const kept of memories) kept.clear() }

/** 바뀔 때까지 기다리며 읽는다 - `{doc, error, code, lost, refresh, patch}`. `key` 가 방이고 비었으면 읽지 않는다.
 *  `read({after, waitMs, signal})` 은 그 방의 답(`cursor` 가 있다)이고 `merge(앞의 모습, 답)` 은 새 모습이다 - 바뀐 것이 없으면 앞의 것을 그대로 돌려준다.
 *  `refresh()` 는 기다리던 요청을 끊고 곧바로 다시 읽는다. `patch(fn)` 은 다음 답이 오기 전에 화면의 모습을 고친다(방금 보낸 것이 곧바로 서게).
 *  `ends(e)` 가 참인 실패는 사람이 손을 써야 풀린다 - 다시 읽지 않고 기억을 지운다 */
export function useWaitingRead(key, active, memory, { read, merge, waitMs = WAIT_MS, ends = isScopedAccessLost, onLost = notifyAccessLost, settleFirst = null }) {
  const fresh = () => ({ key, doc: memory.get(key), error: '', code: '', lost: false })
  const [state, setState] = useState(fresh)
  const calls = useRef(null)
  calls.current = { read, merge, ends, onLost, settleFirst }
  const again = useRef(() => {})
  useEffect(() => {
    if (!active || !key) return undefined
    let live = true
    let control = null
    let timer = null
    let graceTimer = null
    let failures = 0
    const later = (ms, wait = true) => { clearTimeout(timer); timer = setTimeout(() => load(wait), ms) }
    const load = async (wait) => {
      clearTimeout(timer)
      if (!live || pageHidden()) return
      control?.abort()
      const mine = new AbortController()
      control = mine
      const after = memory.get(key)?.cursor || ''
      const waits = wait && !!after
      const began = Date.now()
      try {
        const answer = await calls.current.read({ after, waitMs: waits ? waitMs : 0, signal: mine.signal })
        if (!live || control !== mine) return
        failures = 0
        const before = memory.get(key)
        const doc = calls.current.merge(before, answer)
        const same = doc === before
        if (!same) memory.put(key, doc)
        if (!before && !same && calls.current.settleFirst?.(doc)) {
          clearTimeout(graceTimer)
          graceTimer = setTimeout(() => { graceTimer = null; if (live) setState(fresh()) }, SETTLE_MS)
          later(0, true)
          return
        }
        clearTimeout(graceTimer)
        graceTimer = null
        setState((s) => (same && s.key === key && s.doc && !s.error ? s : fresh()))
        later(Math.max(0, (same && waits ? QUIET_MS : FLOOR_MS) - (Date.now() - began)))
      } catch (e) {
        if (!live || control !== mine) return
        clearTimeout(graceTimer)
        graceTimer = null
        const error = (e && e.message) || String(e)
        const code = typeof e?.code === 'string' ? e.code : ''
        if (calls.current.ends(e)) {
          memory.drop(key)
          setState({ key, doc: null, error, code, lost: true })
          calls.current.onLost({ key, code, status: e?.status || 0, accessVersion: e?.accessVersion || '' })
          return
        }
        setState({ ...fresh(), error, code })
        later(RETRY_MS[Math.min(failures, RETRY_MS.length - 1)], false)
        failures += 1
      }
    }
    // 가려지면 끊는다 - 보지 않는 방을 서버가 지켜보지 않는다
    const onHide = () => { if (pageHidden()) { clearTimeout(timer); control?.abort(); control = null } }
    document.addEventListener('visibilitychange', onHide)
    const off = onPageShown(() => load(false))
    again.current = () => { clearTimeout(graceTimer); graceTimer = null; load(false) }
    setState((s) => (s.key === key ? s : fresh()))
    load(false)
    return () => { live = false; clearTimeout(timer); clearTimeout(graceTimer); control?.abort(); off(); document.removeEventListener('visibilitychange', onHide); again.current = () => {} }
  }, [key, active])  // eslint-disable-line react-hooks/exhaustive-deps
  const refresh = useCallback(() => again.current(), [])
  const patch = useCallback((change) => {
    const doc = memory.get(key)
    if (!doc) return
    memory.put(key, change(doc))
    setState((s) => (s.key === key ? { ...s, doc: memory.get(key) } : s))
  }, [key])  // eslint-disable-line react-hooks/exhaustive-deps
  const { doc, error, code, lost } = state.key === key ? state : fresh()
  return { doc, error, code, lost, refresh, patch }
}

const mine = roomMemory()
const latest = (before, doc) => (doc.unchanged ? before : doc)
const needsReplies = (doc) => doc?.engine?.state === 'ok' && Array.isArray(doc.sessions) && doc.sessions.length > 0 && doc.sessions.every((s) => !s?.reply) && doc.sessions.some((s) => s?.status === 'completed')

/** 한가한 시간에 방 하나를 roomMemory 에 미리 담아 둔다(waitMs=0, D927) */
export async function prefetchProjectRoom(host, projectId) {
  if (!host || !projectId) return null
  const key = hostKey(host, projectId)
  if (!key || mine.get(key)) return mine.get(key) || null
  const doc = await host.projectRoom(projectId, { after: '', waitMs: 0 })
  if (doc && !doc.unchanged) mine.put(key, doc)
  return doc
}

/** `{status: 'loading' | 'ok' | 'error' | 'access_lost', doc, error, code, refresh}` - `doc` 은 서버의 답 그대로고 `code` 는 실패의 낱말이다 */
export function useRoom(projectId, active = true, scope) {
  const host = useHostApi()
  const { doc, error, code, lost, refresh } = useWaitingRead(hostKey(host, scope?.key || projectId), active, mine, {
    read: (options) => host.projectRoom(projectId, options, scope), merge: latest, settleFirst: needsReplies,
  })
  return { status: lost ? 'access_lost' : doc ? 'ok' : error ? 'error' : 'loading', doc, error, code, refresh }
}
