// 입력칸이 고를 상대(D766) - Chat 이 돌릴 수 있는 에이전트(`GET /api/engine/targets`). 로스터와 엔진을 함께 읽으므로 방마다 묻지 않는다: 이 창이 컴퓨터마다 하나를 나눠 쓰고(본인의 다른
// 컴퓨터의 방은 그 컴퓨터의 에이전트를 부른다, D885), 방이 그려진 뒤 한 번 읽어 두며 1분 안의 답은 그대로 쓴다. 더 낡았으면 입력칸을 다시 쓸 때(포커스 · 고르기) 새로 읽는다. 계정이
// 바뀌었는지는 서버가 만들 때 다시 잰다(409 `account_changed`) - 그때 `reload` 로 새로 읽는다.
import { useEffect, useMemo, useSyncExternalStore } from 'react'
import { readStored, writeStored } from '../../lib/storage.js'
import { hostKey, useHostApi } from './hostApi.js'

const FRESH_MS = 60_000
const LAST_KEY = 'nabla.workspace.agent'
const toKey = (projectId) => `nabla.workspace.to.${projectId}`
const EMPTY = Object.freeze({ rows: null, error: '', at: 0 })

const targetsOf = (doc) => (Array.isArray(doc?.targets) ? doc.targets : []).filter((t) => t && typeof t.id === 'string' && t.id)

/** Chat 이 서 있지 않다는 답인가. 본인의 다른 컴퓨터의 409 는 그 밖의 까닭일 수도 있다(옛 판 · 이어지지 않음) */
export const notSetUp = (e, away = false) => e?.status === 409 && (!away || e.code === 'engine_not_configured')

/** 컴퓨터 하나의 상대 목록 - `reload()` 는 늘 읽고 새 줄을 주며, `freshen()` 은 낡았을 때만 읽는다 */
function targetStore(host) {
  let state = EMPTY
  let reading = null
  const listeners = new Set()
  const publish = (next) => { state = next; for (const fn of listeners) fn() }
  const failed = (e) => (notSetUp(e, !!host.at) ? `Chat is not set up on ${host.at ? 'that' : 'this'} computer.` : 'Could not load agents.')
  const reload = () => {
    reading ||= host.engine.targets()
      .then((doc) => publish({ rows: targetsOf(doc), error: '', at: Date.now() }))
      .catch((e) => publish({ rows: state.rows || [], error: failed(e), at: 0 }))
      .then(() => { reading = null; return state.rows || [] })
    return reading
  }
  return {
    reload, freshen: () => { if (Date.now() - state.at > FRESH_MS) reload() }, forget: () => publish(EMPTY),
    subscribe: (fn) => { listeners.add(fn); return () => listeners.delete(fn) }, snapshot: () => state,
  }
}
const stores = new Map()             // 곳마다 늘 같은 객체라 그것이 열쇠다(`api` · `computerApi`)
const storeOf = (host) => {
  if (!stores.has(host)) stores.set(host, targetStore(host))
  return stores.get(host)
}

/** 다른 사람이 들어왔다 - 앞사람이 읽은 목록을 버린다 */
export const forgetTargets = () => { for (const store of stores.values()) store.forget() }

/** 지금 쓸 수 있는 상대인가 - 엔진에서 돌고 계정의 판이 있다 */
export const usable = (t) => !!t && t.available === true && !!t.accountVersion

/** 고른 적이 없는 방의 첫 상대 - Chat 과 같은 규칙이다(14-chat.md): Claude, 없으면 첫 기본 에이전트다. 저장한 에이전트는 제 지시대로 움직이므로 사람이 고르기 전에 저절로 맡지 않는다 -
 *  쓸 수 있는 것이 그것뿐일 때만 선다 */
export const firstTarget = (rows) => rows.find((t) => t.id === 'claude') || rows.find((t) => t.kind === 'basic') || rows[0] || null

/** `{rows: null | Target[], error, reload, freshen}` - 이 방이 사는 컴퓨터의 것이다. `wanted` 가 참이 되면 읽는다(1분 안의 답은 그대로 쓴다) */
export function useChatTargets(wanted) {
  const host = useHostApi()
  const store = useMemo(() => storeOf(host), [host])
  const { rows, error } = useSyncExternalStore(store.subscribe, store.snapshot, () => EMPTY)
  useEffect(() => { if (wanted) store.freshen() }, [wanted, store])
  return { rows, error, reload: store.reload, freshen: store.freshen }
}

/** 이 브라우저가 마지막에 고른 상대 `{id, name, driver}` - 목록이 오기 전에도 입력칸이 그 이름과 얼굴을 보인다. 없으면 null. 본인의 다른 컴퓨터의 것은 id 만 남겨 이름이 비어 있다 */
export function lastAgent(host) {
  try {
    const doc = JSON.parse(readStored(hostKey(host, LAST_KEY), ''))
    return doc && typeof doc.id === 'string' && doc.id ? { id: doc.id, name: typeof doc.name === 'string' ? doc.name : '', driver: typeof doc.driver === 'string' ? doc.driver : null } : null
  } catch { return null }
}
export const rememberAgent = (host, t) => writeStored(hostKey(host, LAST_KEY), JSON.stringify(host.at ? { id: t.id } : { id: t.id, name: t.name, driver: t.driver || null }))

/** 팀의 방에서 마지막에 누구에게 썼나(D780) - `'people'` | `'agent'`, 고른 적이 없으면 ''. 방마다 다르다(이 브라우저에 남는다) */
export const lastTo = (host, projectId) => { const to = readStored(hostKey(host, toKey(projectId)), ''); return to === 'people' || to === 'agent' ? to : '' }
export const rememberTo = (host, projectId, to) => writeStored(hostKey(host, toKey(projectId)), to)
