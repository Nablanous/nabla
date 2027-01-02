// 에이전트 상태(설치·로그인·키) — 카드의 상태점과 채팅 픽커의 점이 같은 원천을 쓴다(D640 · D927).
// 일반 읽기는 `GET /api/registry/roster/statuses` 한 번으로 묶어 받고(최대 200건), `fresh` 로그인 확인은 단건 라우트만 쓴다.
import { useEffect, useRef, useState } from 'react'
import { api } from '../api.js'
import { createAgentStatusClient } from './agentStatusStore.js'
import { refreshRegistry } from './liveData.js'
import { onForgetLastSeen } from './lastSeen.js'
import { intervalWhileVisible } from './visiblePoll.js'

const CHECKING_MS = 2_000

const client = createAgentStatusClient({
  fetchSingle: (id, fresh, opts) => api.agentStatus(id, fresh, opts),
  fetchBulk: (ids, opts) => api.agentStatuses(ids, opts),
})

/** 사람이 바뀌었다 - 앞 사람이 읽은 상태와 아직 오지 않은 그 답을 다음 사람의 화면이 쓰지 않는다. */
export function forgetAgentStatuses() {
  client.forget()
}
if (typeof window !== 'undefined') window.addEventListener?.('nabla:auth-required', forgetAgentStatuses)
onForgetLastSeen((ev) => { if (ev.type === 'all') forgetAgentStatuses() })

/** 한가한 시간에 캐시 전용 상태만 미리 읽어 둔다(로그인 확인을 시작하지 않는다, D927). 이미 아는 편은 묻지 않는다. */
export function prefetchAgentStatuses(ids) {
  const known = client.recentStatuses(ids, false)
  const list = (ids || []).filter((id) => id && !(id in known))
  if (!list.length) return Promise.resolve([])
  return Promise.all(client.fetchMany(list, { cachedOnly: true, opened: false }).map(([, p]) => p))
}

/** 지금까지 보낸 상태 요청의 번호 - 로그인 시도가 시작된 순간에 재 두면 그 뒤에 보낸 요청의 답만 가려낼 수 있다(D640). */
export const statusRequestMark = () => client.statusRequestMark()

/** 받은 상태 한 줄이 어느 요청의 답인가 - `{seq, fresh, loggedIn, loggedOut}`(모름 `null` 은 둘 다 거짓), 모르면(답이 아니다 · 실패) null. */
export const statusRead = (status) => client.statusRead(status)

/** 화면과 화면 밖 로그인 감시의 답을 합칠 때 앞 요청이 뒤 요청을 덮지 않게 한다. */
export function mergeAgentStatuses(screen, watched) {
  const merged = { ...screen }
  for (const [id, status] of Object.entries(watched || {})) {
    if (!(id in merged) || (client.seqOf(status) ?? -1) > (client.seqOf(merged[id]) ?? -1)) merged[id] = status
  }
  return merged
}

function hasLoginResult(status) {
  return status?.error !== true && (Boolean(status?.duplicate_of) || status?.uniqueness_verified === false
    || typeof status?.logged_in === 'boolean')
}

/** 확인된 로그인 판정은 근거가 없는 캐시 응답으로 지우지 않는다. 판정끼리는 요청 순서대로 합친다. */
export function mergeAgentLoginStatuses(...sources) {
  const merged = {}
  for (const source of sources) {
    for (const [id, status] of Object.entries(source || {})) {
      const current = merged[id]
      const known = hasLoginResult(status)
      const currentKnown = hasLoginResult(current)
      if (!(id in merged) || (known !== currentKnown ? known : (client.seqOf(status) ?? -1) > (client.seqOf(current) ?? -1))) {
        merged[id] = status
      }
    }
  }
  return merged
}

/** id 목록의 상태를 {id: status|null} 로. `enabled` 가 거짓이면 아무것도 안 부른다. */
export function useAgentStatuses(ids, enabled = true, pollMs = 0, pollIds = null,
                                 { freshPoll = false, refreshOnFocus = false, cachedOnly = false, retainLoginResults = false } = {}) {
  const key = (ids || []).join('\u0000')
  const pollKey = (pollIds || []).join('\u0000')
  const [map, setMap] = useState(() => (enabled ? client.recentStatuses(ids, cachedOnly) : {}))
  const [loginResults, setLoginResults] = useState({})
  const [tick, setTick] = useState(0)
  // 다음 읽기 한 번을 서버 fresh 로 — Rescan 이 공식 로그인 확인(D198)을 다시 재게 한다. null · 'all' · id 집합.
  const freshNext = useRef(null)
  useEffect(() => {
    if (!enabled || !key) return
    let alive = true
    const list = key.split('\u0000').filter(Boolean)
    const apply = (id, s) => {
      if (!alive) return
      if (retainLoginResults && hasLoginResult(s)) {
        setLoginResults((prev) => (client.seqOf(s) ?? -1) > (client.seqOf(prev[id]) ?? -1) ? { ...prev, [id]: s } : prev)
      }
      setMap((prev) => {
        const was = prev[id] && client.seqOf(prev[id])
        const got = s && client.seqOf(s)
        if (was != null && got != null && got < was) return prev
        if (prev[id] === s) return prev
        return { ...prev, [id]: s }
      })
    }
    const again = new Set()
    const unknown = new Set()    // 로그인을 아직 모르는 편(`checking`)
    // 일반 읽기는 묶음 라우트 한 번으로 보내고, `checking` / `rechecking` 편들도 2초 뒤 한 묶음으로 다시 묻는다(D927)
    const read = (which, bypassCache = false, fresh = false, opened = false) => {
      if (!which.length) return
      const pairs = client.fetchMany(which, { bypassCache, fresh, cachedOnly: cachedOnly && !fresh, opened })
      const recheck = []
      let done = 0
      let learned = false
      for (const [id, promise] of pairs) {
        promise.then((s) => {
          apply(id, s)
          if (alive && (s?.checking === true || s?.rechecking === true)) recheck.push(id)
          if (s?.checking === true) unknown.add(id)
          else if (unknown.delete(id)) learned = true
          done += 1
          // 모델 목록은 모르는 로그인을 기다리지 않고 먼저 답했다 - 알게 된 뒤에 한 번 더 읽는다(D927)
          if (alive && done === pairs.length && learned) refreshRegistry().catch(() => {})
          if (alive && done === pairs.length && recheck.length > 0) {
            const nextIds = [...new Set(recheck)]
            const later = setTimeout(() => { again.delete(later); read(nextIds, true) }, CHECKING_MS)
            again.add(later)
          }
        })
      }
    }
    const freshIds = freshNext.current
    freshNext.current = null
    if (freshIds) {
      const isFresh = (id) => freshIds === 'all' || freshIds.has(id)
      read(list.filter(isFresh), true, true)
      read(list.filter((id) => !isFresh(id)))
    } else read(list, false, false, !cachedOnly)
    const focus = () => read(list, true, false, true)
    if (refreshOnFocus) window.addEventListener('focus', focus)
    const only = pollKey ? pollKey.split('\u0000').filter((id) => list.includes(id)) : list
    const stopPoll = pollMs && only.length ? intervalWhileVisible(() => read(only, true, freshPoll && !!pollKey), pollMs) : null
    return () => { alive = false; stopPoll?.(); again.forEach(clearTimeout); window.removeEventListener('focus', focus) }
  }, [key, enabled, tick, pollMs, pollKey, freshPoll, refreshOnFocus, cachedOnly, retainLoginResults])
  // 프로브·키 저장 뒤에 다시 읽게 하는 손잡이. `fresh` 는 서버의 공식 로그인 확인 캐시까지 다시 잰다(Rescan, D198 — 서버가 10초 바닥을 지킨다)
  const refresh = (id, { fresh = false } = {}) => {
    client.clear(id, cachedOnly && !fresh)
    if (fresh) freshNext.current = id ? new Set([id]) : 'all'
    setTick((t) => t + 1)
  }
  return { statuses: map, loginResults, refresh }
}
