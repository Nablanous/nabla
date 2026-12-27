// Apps 의 공용 데이터 - 카탈로그와 에이전트별 기록을 **한 곳에서 한 번** 읽는다(lib/liveData.js 와 같은 관습: 모듈 수준 저장소 + useSyncExternalStore).
// Agent Hub 의 에이전트 상세(Apps 보기) · 개인 에이전트의 Apps 창 · 로그인 흐름이 같은 한 벌을 본다 - 한쪽에서 쓰면 다른 쪽도 곧바로 바뀐다.
//
//   · 카탈로그는 코드 트리의 읽기 전용 데이터라 한 번 읽으면 된다.
//   · 에이전트 기록은 보이게 될 때마다 다시 읽는다(다른 곳에서 로그인이 끝났을 수 있다). 폴링은 없다 - 상태가 바뀌는 것은 사람의 동작 뒤다.
//   · 쓰기는 이 모듈의 함수를 지난다. 쓰기가 성공하든 실패하든 기록을 **다시 읽는다**: 쓰기 응답은 파생 상태(연결됨 · 로그인 필요)가 없는 원문이고,
//     실패(`409` 낡은 판)는 화면의 `revision` 이 낡았다는 뜻이기 때문이다.
//   · 404 는 "이 판에 Apps 라우트가 없다" 로 읽고(`missing`) 오류와 갈라 보인다.
import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from 'react'
import { api } from '../../api.js'
import { useLiveRegistry } from '../../lib/liveData.js'
import { agentRows, appRows, indexById, requestRows } from './catalogView.js'

const NONE = Object.freeze([])
const listeners = new Set()
const emit = () => { for (const l of listeners) l() }
const subscribe = (l) => { listeners.add(l); return () => listeners.delete(l) }

const slot = () => ({ snap: { rows: NONE, loaded: false, missing: false, error: null }, inflight: null })
const catalog = slot()
const directory = slot()
const agents = slot()

// 진행 중인 읽기가 있으면 그 약속을 돌려준다. `force` 는 진행 중인 읽기가 **끝난 뒤** 새로 읽는다 - 쓰기 직전에 떠난 읽기의 낡은 응답을 받지 않으려는 것이다
function load(s, fetcher, toRows, force = false) {
  if (s.inflight) return force ? s.inflight.then(() => load(s, fetcher, toRows, false)) : s.inflight
  s.inflight = fetcher()
    .then((doc) => { s.snap = { rows: toRows(doc), loaded: true, missing: false, error: null } })
    .catch((error) => { s.snap = { rows: s.snap.rows, loaded: true, missing: error?.status === 404, error } })
    .finally(() => { s.inflight = null; emit() })
  return s.inflight
}

/** 읽지 못해 보일 것이 없다 */
export const unread = (read) => !!read.error && !read.missing && !read.rows.length

/** React 밖에서 읽는 자리 - 아래 훅들과 같은 저장소다. */
export const appsStore = { subscribe, catalog: () => catalog.snap, directory: () => directory.snap, agents: () => agents.snap }

export const refreshCatalog = (force = false) => load(catalog, api.apps.catalog, appRows, force)
/** 카탈로그 밖의 공식 앱(D727) */
export const refreshDirectory = (force = false) => load(directory, api.apps.directory, appRows, force)
export const refreshAgents = (force = false) => load(agents, api.apps.agents, agentRows, force)

/** `{ rows, loaded, missing, error }` - 보이는 동안(`active`) 처음 한 번 읽는다. */
export function useAppsCatalog(active = true) {
  useEffect(() => { if (active && !catalog.snap.loaded) refreshCatalog() }, [active])
  return useSyncExternalStore(subscribe, () => catalog.snap)
}
export function useAppsDirectory(active = true) {
  useEffect(() => { if (active && !directory.snap.loaded) refreshDirectory() }, [active])
  return useSyncExternalStore(subscribe, () => directory.snap)
}

/** 앱 id → 줄. 요청과 연결은 카탈로그 밖의 앱(D861)도 가리킨다 */
export function useAppsById(active = true) {
  const { rows } = useAppsCatalog(active)
  const { rows: listed } = useAppsDirectory(active)
  return useMemo(() => indexById([...listed, ...rows]), [listed, rows])
}

/** `{ rows, loaded, missing, error }` - 보이게 될 때마다 다시 읽는다(진행 중인 읽기는 합쳐진다). */
export function useAppsAgents(active = true) {
  useEffect(() => { if (active) refreshAgents() }, [active])
  return useSyncExternalStore(subscribe, () => agents.snap)
}

// 요청 읽기는 진행 중인 것이 있으면 합친다 - 개발 모드(StrictMode)의 효과 두 번 실행과 한 번에 열리는 두 보기가 같은 읽기를 두 번 보내지 않는다
let requestsRead = null
const readRequests = () => {
  if (!requestsRead) requestsRead = api.apps.requests().finally(() => { requestsRead = null })
  return requestsRead
}

/**
 * 요청 목록(`GET /api/apps/requests`)의 모든 줄 `{ rows, loaded, missing, error, retry }` - 이 화면이 쥐는 지역 상태다(요청은 대기에서 승인 · 연결로 바뀌므로 모듈 저장소에 오래 두지 않는다).
 * 누가 낸 요청인지는 화면이 `requestsFromAgent` · `requestsFromConnection` 으로 거른다. 404 는 "이 판에 요청 라우트가 없다" 라 빈 목록이고(`missing`) 오류가 아니다.
 * 그 밖의 실패는 `error` 이고 이미 읽은 줄은 그대로 둔다. `retry` 는 다시 읽는다 - 읽는 동안 `busy` 가 참이고 오류 줄(과 그 안의 단추)은 결과가 올 때까지 그대로 남는다(포커스를 잃지 않게).
 */
export function useAppRequests(active = true) {
  const [state, setState] = useState({ rows: NONE, loaded: false, missing: false, error: null, busy: false })
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    if (!active) return undefined
    let stale = false
    readRequests()
      .then((doc) => { if (!stale) setState({ rows: requestRows(doc), loaded: true, missing: false, error: null, busy: false }) })
      .catch((error) => {
        const missing = error?.status === 404
        if (!stale) setState((cur) => ({ rows: cur.rows, loaded: true, missing, error: missing ? null : error, busy: false }))
      })
    return () => { stale = true }
  }, [active, attempt])
  const retry = useCallback(() => { setState((cur) => ({ ...cur, busy: true })); setAttempt((n) => n + 1) }, [])
  return { ...state, retry }
}

/** 로스터 문서의 id 표 - 에이전트의 얼굴(로고)은 id 만이 아니라 로스터 문서로 풀린다(Hermes 처럼 하네스가 문서에서 정해지는 에이전트). 아직 못 읽었으면 빈 표다. */
export function useRosterById() {
  const live = useLiveRegistry()
  return useMemo(() => new Map((live.roster || []).map((a) => [a.id, a])), [live.roster])
}

// ── 쓰기 ─────────────────────────────────────────────────────────────────────

async function mutate(call) {
  try { return await call() } finally { await refreshAgents(true) }
}

/** 앱을 여러 에이전트에 더한다 - 본문은 `addBody` · `customBody` 가 짓는다. */
export const addApp = (body) => mutate(() => api.apps.add(body))
export const setEnabled = (agent, app, enabled) => mutate(() => api.apps.patchConnection(agent.id, app, { enabled, base_revision: agent.revision }))
export const removeApp = (agent, app) => mutate(() => api.apps.removeConnection(agent.id, app, agent.revision))
export const restoreApps = (agent) => mutate(() => api.apps.restore(agent.id, agent.revision))
export const disconnectApp = (agent, app) => mutate(() => api.apps.disconnect(agent.id, app))
/** 연결 시험은 기록을 바꾸지 않는다 - 다시 읽지 않는다. */
export const testApp = (agentId, app) => api.apps.testConnection(agentId, app)
