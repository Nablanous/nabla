// 스웜 지도의 읽기(D765) — 지도는 사건이 온 만큼, 카드는 그 에이전트가 도는 동안 2초마다 다시 읽는다. 모양은 lib/swarm.js 가 고른다.
import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { api } from '../api.js'
import { layOver } from './swarm.js'

const EMPTY = { id: null, docs: null, done: false, error: null }
const QUIET_MS = 5000                                       // 사건이 없어도(다른 프로세스가 돌리는 스웜) 도는 동안은 이만큼마다 읽는다
const CARD_MS = 2000
// 다시 읽는 사이의 최소 간격 — 바뀐 조각만 오지만, 조각이 수천이면 그 사이 바뀐 것도 수백이다
const gapOf = (docs) => (Math.max(0, ...(docs || []).map((d) => d.counts?.total || 0)) > 1000 ? 2000 : 1000)

/** 이 run 의 스웜 지도들 `{ docs, done, error, reload }`. `tick` 이 바뀌면(새 사건) 다시 읽되 간격보다 자주는 묻지 않는다. 두 번째부터는 앞서 받은 뒤로 바뀐 조각만 받아 얹는다(D851).
 *  `reload()` 는 사람이 방금 조작했을 때의 길이다 — 간격을 기다리지 않고 바로 읽고, 새 답이 화면에 선 뒤에 끝난다(조작 전에 물은 답은 버린다). */
export function useSwarmDocs(runId, { live = false, tick = 0, paused = false } = {}) {
  const [state, setState] = useState(EMPTY)
  const poke = useRef(null)
  const kept = useRef(null)                                 // 앞서 받은 지도 `{ id, rev, docs }`
  useEffect(() => {
    if (!runId || paused) return undefined
    let alive = true
    let timer = null
    let due = 0
    let last = 0
    let gap = 1000
    let busy = false
    let again = false
    const waiting = []                                      // `reload()` 를 부르고 새 답을 기다리는 것들
    const at = (ms) => {                                    // 더 이른 예약이 있으면 그것을 둔다
      const when = Date.now() + ms
      if (timer && due <= when) return
      clearTimeout(timer)
      due = when
      timer = setTimeout(pull, ms)
    }
    async function look() {
      const had = kept.current?.id === runId ? kept.current : null
      const got = await api.runSwarms(runId, had?.rev)
      const docs = layOver(had?.docs, got.swarms)
      if (docs || !had) return { id: runId, rev: got.rev || 0, docs: docs || [], done: !!got.done }
      kept.current = null                                   // 얹을 자리가 없는 답이다 — 처음부터 다시 받는다
      return look()
    }
    async function pull() {
      timer = null
      if (busy) { again = true; return }
      busy = true
      again = false
      const asked = waiting.splice(0)
      try {
        const got = await look()
        if (!alive || waiting.length) return
        kept.current = got
        gap = gapOf(got.docs)
        setState({ id: runId, docs: got.docs, done: got.done, error: null })
      } catch (error) {
        if (alive) setState((s) => (s.id === runId ? { ...s, error } : { ...EMPTY, id: runId, error }))
      } finally {
        busy = false
        last = Date.now()
        for (const wake of asked) wake()
        if (alive && waiting.length) at(0)
        else if (alive && again) at(gap)
        else if (alive && live) at(QUIET_MS)
      }
    }
    poke.current = (wake = null) => {
      if (wake) waiting.push(wake)
      at(wake ? 0 : Math.max(0, last + gap - Date.now()))
    }
    pull()
    return () => { alive = false; clearTimeout(timer); poke.current = null; for (const wake of waiting.splice(0)) wake() }
  }, [runId, live, paused])
  useEffect(() => { if (tick) poke.current?.() }, [tick])
  const mine = state.id === runId ? state : EMPTY
  return { docs: mine.docs, done: mine.done, error: mine.error, reload: () => new Promise((wake) => { if (poke.current) poke.current(wake); else wake() }) }
}

/** 하나를 읽고, 도는 동안은 다시 읽는다 — `stamp` 가 바뀌면(상태가 바뀌었다) 바로 한 번 더. `key` 가 없으면 읽지 않는다. */
export function useFetched(key, read, { every = 0, stamp = '' } = {}) {
  const [state, setState] = useState({ key: null, value: null, error: null })
  const reader = useRef(read)
  reader.current = read
  useEffect(() => {
    if (!key) return undefined
    let alive = true
    let timer = null
    const pull = async () => {
      try {
        const value = await reader.current()
        if (alive) setState({ key, value, error: null })
      } catch (error) {
        if (alive) setState((s) => (s.key === key && s.value ? { ...s, error } : { key, value: null, error }))
      }
      if (alive && every) timer = setTimeout(pull, every)
    }
    pull()
    return () => { alive = false; clearTimeout(timer) }
  }, [key, every, stamp])
  return state.key === key ? state : { key, value: null, error: null }
}

/** 노드 하나의 카드 `{ card, error }` — 스킬 · 도구 · 하위 에이전트 · 세션(`GET /api/runs/{id}/nodes/{node}/card`). */
export function useNodeCard(runId, node, { running = false, stamp = '' } = {}) {
  const got = useFetched(runId && node ? `${runId}\n${node}` : null, () => api.nodeCard(runId, node), { every: running ? CARD_MS : 0, stamp })
  return { card: got.value, error: got.error }
}

/** 조각 하나의 전문 `{ piece, error }` — 과제 · 조건 · 결과. */
export function useSwarmPiece(runId, doc, item, stamp = '') {
  const got = useFetched(runId && doc && item ? `${runId}\n${doc.node}\n${doc.iteration}\n${item}` : null,
    () => api.swarmPiece(runId, doc.node, item, doc.iteration), { stamp })
  return { piece: got.value, error: got.error }
}

// ── 초침 ── 도는 타일이 예순이어도 시계는 하나다
const watchers = new Set()
let clock = null
const watch = (fn) => {
  watchers.add(fn)
  if (!clock) clock = setInterval(() => { for (const w of watchers) w() }, 1000)
  return () => { watchers.delete(fn); if (!watchers.size) { clearInterval(clock); clock = null } }
}
const still = () => () => {}
const nowSecond = () => Math.floor(Date.now() / 1000)
const never = () => 0
/** 지금(ms) — `on` 인 동안 1초마다 다시 그린다. */
export function useSecond(on) {
  const s = useSyncExternalStore(on ? watch : still, on ? nowSecond : never)
  return s ? s * 1000 : Date.now()
}
