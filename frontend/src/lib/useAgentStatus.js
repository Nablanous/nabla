// 에이전트 상태(설치·로그인·키) — 카드의 상태점과 채팅 픽커의 점이 같은 원천을 쓴다.
//
// 값은 `GET /api/registry/roster/{id}/status` 한 번으로 오고, 모듈 전역 캐시에 60초 둔다.
// 화면 여러 곳(Agents 카드·AgentDetail·Chat 픽커)이 같은 id 를 동시에 물어도 요청은 하나다(서버 fresh 를 청한 읽기는 fresh 가 아닌 요청에 합치지 않는다).
// 상태 서버가 아직 없거나(404) 실패하면 `null` — 점은 안 그린다. 거짓 초록보다 낫다.
import { useEffect, useRef, useState } from 'react'
import { api } from '../api.js'

const TTL_MS = 60_000
// 서버가 확인하는 중이라고 답한 편을 다시 묻기까지 - `checking` 은 첫 답이 아직 없는 것이고(다음 물음도 서버가 그 확인이 끝날 때까지 쥐고 있는다), `rechecking` 은
// 마지막 답을 그대로 낸 채 다시 재는 중이다(밖에서 마친 로그인을 카드가 몇 초 안에 본다, D864)
const CHECKING_MS = 2_000
const cache = new Map()   // id → { at, data, seq, promise?, fresh? }
const displayCache = new Map()
let forgotten = 0         // 이 번호까지 보낸 요청의 답은 두지 않는다(`forgetAgentStatuses`)
// 상태 요청의 번호(D640) - 보낼 때마다 하나씩 는다. 받은 상태 한 줄이 어느 요청의 답인지(`{seq, fresh}`)를 그 객체에 묶어 둔다(값을 바꾸지 않게 WeakMap).
// 앱 안 로그인 카드는 시도가 시작된 순간의 번호(`statusRequestMark`)를 재 두고, 그 뒤에 보낸 서버 fresh 조회의 답만 "로그인됐다" 의 근거로 쓴다.
let requestSeq = 0
const reads = new WeakMap()
const seqs = new WeakMap()

function fetchStatus(id, bypassCache = false, fresh = false, cachedOnly = false, opened = false) {
  const entries = cachedOnly ? displayCache : cache
  const hit = entries.get(id)
  const now = Date.now()
  // 도는 요청에 합친다 - 단 서버 fresh 를 청했는데 도는 것이 fresh 가 아니면 새로 보낸다(그 답은 로그인 확인의 근거가 못 된다)
  if (hit?.promise && (!fresh || hit.fresh)) return hit.promise
  if (!bypassCache && !fresh && hit && !hit.promise) {
    if (now - hit.at < TTL_MS) return Promise.resolve(hit.data)
  }
  // 클라이언트 캐시 우회와 서버 인증 프로브 재측정은 별개다. fresh는 로그인 대상의 폴링만 쓴다(S7).
  const seq = ++requestSeq
  // 늦게 온 앞 요청의 답이 뒤 요청의 캐시를 덮지 않는다
  const keep = (data) => {
    if (seq <= forgotten) return
    const cur = entries.get(id)
    if (!cur || (cur.seq ?? 0) <= seq) entries.set(id, { at: Date.now(), data, seq })
  }
  const promise = api.agentStatus(id, fresh, { cachedOnly, ...(opened && { opened }) })
    .then((data) => {
      if (data && typeof data === 'object') {
        reads.set(data, { seq, fresh: Boolean(fresh) })
        seqs.set(data, seq)
      }
      keep(data)
      return data
    })
    .catch(() => {
      // 조회 실패(503 · 네트워크 오류)는 서버의 확인된 `logged_in: false` 와 갈라 둔다 - `reads` 에는 넣지 않아 로그인 확인 근거가 되지 않는다
      const failed = { error: true, logged_in: null }
      seqs.set(failed, seq)
      keep(failed)
      return failed
    })
  entries.set(id, { at: now, data: hit?.data ?? null, seq, promise, fresh: Boolean(fresh) })
  return promise
}

/** 사람이 바뀌었다 - 앞 사람이 읽은 상태와 아직 오지 않은 그 답을 다음 사람의 화면이 쓰지 않는다. */
export function forgetAgentStatuses() {
  forgotten = requestSeq
  cache.clear()
  displayCache.clear()
}
if (typeof window !== 'undefined') window.addEventListener?.('nabla:auth-required', forgetAgentStatuses)

/** 방금 읽은 답(60초)만 모아 준다 - 효과가 한 박자 뒤에 얹을 값과 같아, 다시 연 화면의 줄이 "확인 중" 으로 깜빡이지 않고 첫 그림부터 선다. */
function recentStatuses(ids, cachedOnly) {
  const entries = cachedOnly ? displayCache : cache
  const now = Date.now()
  return Object.fromEntries((ids || []).flatMap((id) => {
    const hit = entries.get(id)
    return hit && !hit.promise && hit.data && now - hit.at < TTL_MS ? [[id, hit.data]] : []
  }))
}

/** 지금까지 보낸 상태 요청의 번호 - 로그인 시도가 시작된 순간에 재 두면 그 뒤에 보낸 요청의 답만 가려낼 수 있다(D640). */
export const statusRequestMark = () => requestSeq

/** 받은 상태 한 줄이 어느 요청의 답인가 - `{seq, fresh, loggedIn, loggedOut}`(모름 `null` 은 둘 다 거짓), 모르면(답이 아니다 · 실패) null.
 * `signInCard.confirmsSignIn` · `signInLatch` 가 읽는다. */
export function statusRead(status) {
  const read = status && typeof status === 'object' ? reads.get(status) : null
  return read ? {
    ...read,
    loggedIn: status.logged_in === true,
    loggedOut: status.logged_in === false,
    duplicate: Boolean(status.duplicate_of),
    unverified: status.uniqueness_verified === false,
  } : null
}

/** 화면과 화면 밖 로그인 감시의 답을 합칠 때 앞 요청이 뒤 요청을 덮지 않게 한다. */
export function mergeAgentStatuses(screen, watched) {
  const merged = { ...screen }
  for (const [id, status] of Object.entries(watched || {})) {
    if (!(id in merged) || (seqs.get(status) ?? -1) > (seqs.get(merged[id]) ?? -1)) merged[id] = status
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
      if (!(id in merged) || (known !== currentKnown ? known : (seqs.get(status) ?? -1) > (seqs.get(current) ?? -1))) {
        merged[id] = status
      }
    }
  }
  return merged
}

/** id 목록의 상태를 {id: status|null} 로. `enabled` 가 거짓이면 아무것도 안 부른다.
 *
 * `pollMs` 를 주면 그 간격으로 캐시를 건너뛰고 다시 읽는다. Agents는 기본 60초,
 * 앱 안 로그인(D474)이 확인되기 전에는 해당 등록들을 빠르게 읽고, 카드 정산 기한 뒤에도 느리게 읽는다. 서버 fresh는 명시한 로그인 대상의
 * 폴링(`freshPoll`)만 쓴다. 포커스 재읽기(`refreshOnFocus`)는 소비자가 켜며 서버 캐시는 유지한다.
 *
 * ⚠️ `pollIds` 는 **그중 다시 읽을 것**이다. 안 주면 전부인데, 그러면 터미널 하나를 여는
 * 동안 로스터 전체가 3초마다 다시 불려 요청이 편 수만큼 곱해진다(iterate 1회차). 아직 결과를 기다리는 로그인들만 다시 읽는다.
 */
export function useAgentStatuses(ids, enabled = true, pollMs = 0, pollIds = null,
                                 { freshPoll = false, refreshOnFocus = false, cachedOnly = false, retainLoginResults = false } = {}) {
  const key = (ids || []).join('\u0000')
  const pollKey = (pollIds || []).join('\u0000')
  const [map, setMap] = useState(() => (enabled ? recentStatuses(ids, cachedOnly) : {}))
  const [loginResults, setLoginResults] = useState({})
  const [tick, setTick] = useState(0)
  // 다음 읽기 한 번을 서버 fresh 로 — Rescan 이 공식 로그인 확인(D198)을 다시 재게 한다. null · 'all' · id 집합.
  const freshNext = useRef(null)
  useEffect(() => {
    if (!enabled || !key) return
    let alive = true
    const list = key.split('\u0000').filter(Boolean)
    const apply = (id, s) => {
      // 폴링은 일부만 읽으므로 **덮지 않고 얹는다** — 느린 CLI 상태 프로브 하나가 다른 행 전체를 막지 않게 각 편이 끝나는 대로 곧바로 반영한다. 늦게 온 앞 요청의 답은 뒤 요청의 답을 덮지 않는다
      if (!alive) return
      if (retainLoginResults && hasLoginResult(s)) {
        setLoginResults((prev) => (seqs.get(s) ?? -1) > (seqs.get(prev[id]) ?? -1) ? { ...prev, [id]: s } : prev)
      }
      setMap((prev) => {
        const was = prev[id] && seqs.get(prev[id])
        const got = s && seqs.get(s)
        if (was != null && got != null && got < was) return prev
        if (prev[id] === s) return prev
        return { ...prev, [id]: s }
      })
    }
    const again = new Set()
    // `opened` 는 사람이 화면을 열거나 창으로 돌아와서 한 읽기다 - 주기 읽기는 사람이 자리를 비워도 돌아 그것을 말하지 않는다. 캐시만 읽는 화면은 창으로 돌아온 때만 말한다 -
    // 설치 표를 다시 읽는 것으로 로그인 확인을 띄우지 않는다(D864)
    const read = (which, bypassCache = false, fresh = false, opened = false) => {
      for (const id of which) {
        fetchStatus(id, bypassCache, fresh, cachedOnly && !fresh, opened).then((s) => {
          apply(id, s)
          if (!alive || (s?.checking !== true && s?.rechecking !== true)) return
          const later = setTimeout(() => { again.delete(later); read([id], true) }, CHECKING_MS)
          again.add(later)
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
    const timer = pollMs && only.length ? setInterval(() => read(only, true, freshPoll && !!pollKey), pollMs) : null
    return () => { alive = false; clearInterval(timer); again.forEach(clearTimeout); window.removeEventListener('focus', focus) }
  }, [key, enabled, tick, pollMs, pollKey, freshPoll, refreshOnFocus, cachedOnly, retainLoginResults])
  // 프로브·키 저장 뒤에 다시 읽게 하는 손잡이. `fresh` 는 서버의 공식 로그인 확인 캐시까지 다시 잰다(Rescan, D198 — 서버가 10초 바닥을 지킨다)
  const refresh = (id, { fresh = false } = {}) => {
    const entries = cachedOnly && !fresh ? displayCache : cache
    if (id) entries.delete(id); else entries.clear()
    if (fresh) freshNext.current = id ? new Set([id]) : 'all'
    setTick((t) => t + 1)
  }
  return { statuses: map, loginResults, refresh }
}
