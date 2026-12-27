// 입력칸이 고를 상대(D766) - Chat 이 돌릴 수 있는 에이전트(`GET /api/engine/targets`). 로스터와 엔진을 함께 읽으므로 방마다 묻지 않는다: 이 창이 하나를 나눠 쓰고,
// 방이 그려진 뒤 한 번 읽어 두며 1분 안의 답은 그대로 쓴다. 더 낡았으면 입력칸을 다시 쓸 때(포커스 · 고르기) 새로 읽는다. 계정이 바뀌었는지는 서버가 만들 때 다시 잰다(409 `account_changed`) - 그때 `reload` 로 새로 읽는다.
import { useCallback, useEffect, useSyncExternalStore } from 'react'
import { api } from '../../api.js'
import { readStored, writeStored } from '../../lib/storage.js'

const FRESH_MS = 60_000
const LAST_KEY = 'nabla.workspace.agent'
const toKey = (projectId) => `nabla.workspace.to.${projectId}`
const EMPTY = Object.freeze({ rows: null, error: '', at: 0 })
let state = EMPTY
let reading = null
const listeners = new Set()
const publish = (next) => { state = next; for (const fn of listeners) fn() }
const subscribe = (fn) => { listeners.add(fn); return () => listeners.delete(fn) }
const snapshot = () => state

const targetsOf = (doc) => (Array.isArray(doc?.targets) ? doc.targets : []).filter((t) => t && typeof t.id === 'string' && t.id)

function read() {
  reading ||= api.engine.targets()
    .then((doc) => publish({ rows: targetsOf(doc), error: '', at: Date.now() }))
    .catch((e) => publish({ rows: state.rows || [], error: e?.status === 409 ? 'Chat is not set up on this computer.' : 'Could not load agents.', at: 0 }))
    .then(() => { reading = null; return state.rows || [] })
  return reading
}

/** 다른 사람이 들어왔다 - 앞사람이 읽은 목록을 버린다 */
export const forgetTargets = () => publish(EMPTY)

/** 지금 쓸 수 있는 상대인가 - 엔진에서 돌고 계정의 판이 있다 */
export const usable = (t) => !!t && t.available === true && !!t.accountVersion

/** 고른 적이 없는 방의 첫 상대 - Chat 과 같은 규칙이다(14-chat.md): Claude, 없으면 첫 기본 에이전트다. 저장한 에이전트는 제 지시대로 움직이므로 사람이 고르기 전에 저절로 맡지 않는다 -
 *  쓸 수 있는 것이 그것뿐일 때만 선다 */
export const firstTarget = (rows) => rows.find((t) => t.id === 'claude') || rows.find((t) => t.kind === 'basic') || rows[0] || null

const freshen = () => { if (Date.now() - state.at > FRESH_MS) read() }

/** `{rows: null | Target[], error, reload, freshen}` - `wanted` 가 참이 되면 읽는다(1분 안의 답은 그대로 쓴다). `freshen()` 은 낡았을 때만, `reload()` 는 늘 읽고 새 줄을 준다 */
export function useChatTargets(wanted) {
  const { rows, error } = useSyncExternalStore(subscribe, snapshot, () => EMPTY)
  useEffect(() => { if (wanted) freshen() }, [wanted])
  const reload = useCallback(() => read(), [])
  return { rows, error, reload, freshen }
}

/** 이 브라우저가 마지막에 고른 상대 `{id, name, driver}` - 목록이 오기 전에도 입력칸이 그 이름과 얼굴을 보인다. 없으면 null */
export function lastAgent() {
  try {
    const doc = JSON.parse(readStored(LAST_KEY, ''))
    return doc && typeof doc.id === 'string' && doc.id ? { id: doc.id, name: typeof doc.name === 'string' ? doc.name : doc.id, driver: typeof doc.driver === 'string' ? doc.driver : null } : null
  } catch { return null }
}
export const rememberAgent = (t) => writeStored(LAST_KEY, JSON.stringify({ id: t.id, name: t.name, driver: t.driver || null }))

/** 팀의 방에서 마지막에 누구에게 썼나(D780) - `'people'` | `'agent'`, 고른 적이 없으면 ''. 방마다 다르다(이 브라우저에 남는다) */
export const lastTo = (projectId) => { const to = readStored(toKey(projectId), ''); return to === 'people' || to === 'agent' ? to : '' }
export const rememberTo = (projectId, to) => writeStored(toKey(projectId), to)
