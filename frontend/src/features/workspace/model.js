// Workspace 의 화면 모델(D669 · D766) - 왼쪽 목록과 방이 읽는 한 모델이다. 코어(이 파일)는 한 사람 설치의 구현이고, 비공개 `team` 슬롯이
// `useWorkspaceModel` 을 내면 그것이 조직을 아는 구현으로 갈음한다(슬롯은 앱 수명 동안 그대로라 훅 수가 바뀌지 않는다). 화면은 조직이 어디 사는지 · 초대가 어떻게
// 가는지 묻지 않는다 - 이 모델의 값과 `can` · `actions` 만 본다.
//
//   places · place · choosePlace - 왼쪽 목록 머리의 전환기(useWorkspacePlaces - 조직이 없거나 라우트가 없으면 빈 목록이다)
//   can      - 무엇을 할 수 있나. 코어는 `addProject`(등록부를 읽을 수 있을 때)뿐이고 조직의 일은 모두 아니다
//   projects - 등록부(useLiveProjects 의 `{available, loaded, projects, error, denied}`)와 방마다의 세션 수 `sessions`(`{state, projects: {id: counts}}` 또는 null -
//              사이드바의 점과 굵은 이름이 읽는다)
//   room     - 훅 `room(projectId, active)` → `{status, engine, rows, reports, truncated, error, code, refresh}`(D766 - `reports` 는 맡은 개인 에이전트의 마지막 보고들, D813) - 방 하나의 세션을 한 번에 읽고 바뀔 때만 다시 받는다. 줄은 Session(platform.md 2.1)이다
//   sessions - 훅 `sessions(projectId, active)` → `{status, state, message, rows, archived, truncated, error, retry, refresh}` - 보관한 세션까지 담는다(보관함이 읽는다).
//              줄의 `actions` 는 모델이 정한다(코어 - engineSession). 세션 칸이 다시 읽은 껍데기는 `toSession(row)` 로 같은 판정을 지난다
//   overview · activity - 훅 `overview(projectId, active)` · `activity(projectId, active)` - 활동 칸의 쓰임 한 줄과 기록
//   members  - 조직의 사람(코어는 늘 `off`)
//   you      - 보는 사람의 id(공유 세션의 연 사람과 맞대어 `You` 를 정한다, 코어는 빈 글)
//   projectPlace(projectId) · peopleOf(projectId) - 그 프로젝트가 든 조직의 자리 · 그 프로젝트의 사람(코어는 늘 null - 한 사람 설치의 방에는 사람 얼굴이 없다)
//   organizations · orgSessions(active) - 조직과 그 프로젝트 · 폴더, 조직 프로젝트의 세션(코어는 늘 `off` - Chat 의 조직 구역에 보낼 재료다, 공유 명세 4.3)
//   act      - stop · archive · restore · message · createSession(엔진 세션), 조직의 일(`addToPlace` 포함)은 슬롯의 몫
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../api.js'
import { isAccessLostError, isScopedAccessLost, notifyAccessLost } from '../../lib/accessLost.js'
import { extensionSlot } from '../../lib/extensions.js'
import { useLiveProjects } from '../../lib/liveData.js'
import { engineSession, engineSessions, uncertainDelivery } from '../../lib/projectSessions.js'
import { hostKey, useHostApi } from './hostApi.js'
import { useRoom } from './useRoom.js'
import { useWorkspacePlaces } from './useWorkspacePlaces.js'

const SESSIONS_POLL_MS = 5000
const COUNTS_POLL_MS = 10000
const SLOW_POLL_MS = 15000
const NO_ROWS = Object.freeze([])
const NO_COUNTS = Object.freeze({ state: 'off', projects: Object.freeze({}) })
const OFF_MEMBERS = Object.freeze({ status: 'off', rows: NO_ROWS })
const OFF_ORGANIZATIONS = Object.freeze({ status: 'off', rows: NO_ROWS })
const OFF_ORG_SESSIONS = Object.freeze({ status: 'off', byProject: Object.freeze({}) })
const nobody = () => null
const noOrgSessions = () => OFF_ORG_SESSIONS

/** 누를 때마다 새 요청 열쇠 - 같은 누름의 다시 보내기는 같은 열쇠를 쓴다(엔진이 되풀이한다) */
export const requestKey = () => `ws-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`

/** 쓰던 글이 창을 닫아도 남으면 열쇠도 함께 남긴다. 편집하거나 새로 보내면 이전 키를 버린다. */
export function useSessionRequest(kept) {
  const local = useState(null)
  const [pending, setPending] = kept || local
  const reset = () => setPending(null)
  const run = async (retry, send, receiptField) => {
    const key = retry && pending?.key ? pending.key : requestKey()
    const attempt = { key, sending: true }
    setPending(attempt)
    // 늦게 온 답이 계정 변경이나 편집으로 버린 글의 열쇠를 되살리지 않는다.
    const finish = (next) => setPending((current) => current === attempt ? next : current)
    try {
      const receipt = await send(key)
      if (!receipt?.[receiptField]) throw new Error('Missing confirmation from Chat.')
      finish(null)
      return receipt
    } catch (error) {
      finish(uncertainDelivery(error, !!retry) ? { key, sending: false } : null)
      throw error
    }
  }
  return { uncertain: pending?.sending === false, sending: pending?.sending === true, run, reset }
}

const hidden = () => typeof document !== 'undefined' && document.visibilityState === 'hidden'

/** 보이는 동안 `every` 마다 읽는 훅 - `[state, retry]`.
 *  - 권한 상실(`isAccessLostError`)이면 캐시(`doc`)를 즉시 비우고 폴링을 멈추며 `nabla:access-lost` 를 알린다.
 *  - 일시 오류는 마지막 값을 유지하되 `error` · `refreshError` 로 노출해 숨기지 않는다. */
export function usePolled(key, read, active, every, accessLost = isAccessLostError) {
  const [state, setState] = useState({ key, doc: null, error: '', accessLost: false })
  const [attempt, setAttempt] = useState(0)
  const readRef = useRef(read)
  readRef.current = read
  useEffect(() => {
    if (!active || key == null) return undefined
    let live = true
    let stopped = false
    let timer = null
    const load = () => {
      if (stopped) return
      if (hidden()) { timer = setTimeout(load, every); return }
      readRef.current()
        .then((doc) => { if (live) setState({ key, doc, error: '', accessLost: false }) })
        .catch((e) => {
          if (!live) return
          const message = (e && e.message) || String(e)
          if (accessLost(e)) {
            stopped = true
            setState({ key, doc: null, error: message, accessLost: true })
            notifyAccessLost({ key, status: e?.status || 0, accessVersion: e?.accessVersion || '' })
            return
          }
          setState((s) => ({ key, doc: s.key === key ? s.doc : null, error: message, accessLost: false }))
        })
        .finally(() => { if (live && !stopped && every) timer = setTimeout(load, every) })
    }
    load()
    return () => { live = false; stopped = true; clearTimeout(timer) }
  }, [key, active, attempt, every, accessLost])
  const mine = state.key === key ? state : { key, doc: null, error: '', accessLost: false }
  return [mine, () => setAttempt((n) => n + 1)]
}

/** 방 하나의 엔진 세션(D766) - 줄은 Session 이다. 아래의 읽기들은 그 방이 사는 컴퓨터에 묻는다(`useHostApi`) */
export function useProjectRoom(projectId, active = true, scope) {
  const { status, doc, error, code, refresh } = useRoom(projectId, active, scope)
  return useMemo(() => ({ status, engine: doc?.engine || null, rows: engineSessions(doc?.sessions), reports: doc?.reports || NO_ROWS, truncated: doc?.engine?.truncated === true, error, code, refresh }),
    [status, doc, error, code, refresh])
}

/** 한 프로젝트의 엔진 세션 - 보이는 동안 5초마다. 줄은 Session 이다(동작은 코어의 판정). 보관한 세션과 쓰임까지 읽으므로 그것을 보일 때만 부른다(방은 `useProjectRoom`) */
export function useProjectSessions(projectId, active = true, scope) {
  const host = useHostApi()
  const [state, retry] = usePolled(hostKey(host, scope?.key || projectId), () => host.projectSessions(projectId, scope), active, SESSIONS_POLL_MS, isScopedAccessLost)
  const doc = state.doc
  const status = state.accessLost ? 'access_lost' : doc ? 'ok' : state.error ? 'error' : 'loading'
  const rows = useMemo(() => (Array.isArray(doc?.rows) ? engineSessions(doc.rows) : NO_ROWS), [doc])
  const archived = useMemo(() => (Array.isArray(doc?.archived) ? engineSessions(doc.archived) : NO_ROWS), [doc])
  return {
    status, state: doc?.state || null, message: doc?.message || '', rows, archived, truncated: doc?.truncated === true,
    error: state.error, refreshError: doc ? state.error : '', accessLost: state.accessLost === true, retry, refresh: retry,
  }
}

/** 프로젝트마다 도는 · 기다리는 세션 수 - `{state, projects: {id: {working, waiting, total, lastActivityAt}}}`. 첫 답이 오기 전에만 null 이다(라우트가 없거나 읽지 못하면 빈 수다).
 *  `host` 는 셀 컴퓨터다(방 목록은 방 밖에 있어 부르는 쪽이 준다) */
export function useSessionCounts(active = true, host = api) {
  const [state] = usePolled(hostKey(host, 'counts'), () => host.projectSessionCounts().catch((e) => (e?.status === 404 ? NO_COUNTS : Promise.reject(e))), active, COUNTS_POLL_MS)
  return state.doc || (state.error ? NO_COUNTS : null)
}

/** 프로젝트의 쓰임(활동 칸의 한 줄) - 보이는 동안 15초마다 */
export function useProjectOverview(projectId, active = true) {
  const host = useHostApi()
  const [state, retry] = usePolled(hostKey(host, projectId), () => host.projectOverview(projectId), active, SLOW_POLL_MS)
  return { doc: state.doc, error: state.error, refreshError: state.doc ? state.error : '', accessLost: state.accessLost === true, retry }
}

/** Activity - 이 프로젝트의 기록과 공통 Tasks 계약의 이 프로젝트 일(본인의 다른 컴퓨터는 그 계약을 열지 않아 기록만이다). 보이는 동안 15초마다.
 *  실패를 빈 배열로 삼키지 않고 `error` · `tasksError` · `refreshError` 로 그대로 드러낸다. */
export function useProjectActivity(projectId, active = true, scope) {
  const host = useHostApi()
  const [log, retryLog] = usePolled(hostKey(host, scope?.key || projectId), () => host.projectActivity(projectId, scope), active, SLOW_POLL_MS)
  const [tasks, retryTasks] = usePolled(hostKey(host, projectId), () => host.taskBoard({ project: projectId, limit: 100 }), active && !scope?.child && !!host.taskBoard, SLOW_POLL_MS)
  const retry = useCallback(() => { retryLog(); retryTasks() }, [retryLog, retryTasks])
  const accessLost = log.accessLost === true || tasks.accessLost === true
  const combinedError = log.error || tasks.error || ''
  const hasRows = Array.isArray(log.doc?.rows)
  const status = accessLost ? 'access_lost' : hasRows ? 'ok' : combinedError ? 'error' : 'loading'
  return {
    status,
    rows: log.doc?.rows || null,
    truncated: log.doc?.truncated === true,
    tasks: tasks.doc?.items || NO_ROWS,
    tasksError: tasks.error,
    error: combinedError,
    refreshError: hasRows ? combinedError : '',
    accessLost,
    retry,
  }
}

/** 엔진 세션의 동작 한 벌 - `host` 는 그 세션이 사는 컴퓨터다(`api` 또는 `computerApi`) */
export const sessionActs = (host) => ({
  stop: (projectId, threadId) => host.stopProjectSession(projectId, threadId, requestKey()),
  archive: (projectId, threadId) => host.archiveProjectSession(projectId, threadId, true, requestKey()),
  restore: (projectId, threadId) => host.archiveProjectSession(projectId, threadId, false, requestKey()),
  message: (projectId, threadId, text, key) => host.messageProjectSession(projectId, threadId, text, key),
  createSession: (projectId, body, key, scope) => host.createProjectSession(projectId, { ...body, requestKey: key }, scope),
})
const act = Object.freeze(sessionActs(api))

/** 코어의 모델 - 한 사람 설치. `listing` 은 왼쪽 목록이 보이는가(세션 수를 읽는다), `onPlaceGone(name)` 은 고른 조직이 사라졌을 때(전환기의 알림),
 *  `initialPlace` 는 처음 고를 자리(조직을 아는 모델이 이 브라우저에 기억한 값을 준다). 조직을 아는 모델(`team` 슬롯)은 이 모델 위에 조직의 칸을 얹는다 - 갈래를 따로 두지 않는다 */
export function useCoreWorkspaceModel({ active = true, listing = true, organizationOpen = false, onPlaceGone = () => {}, initialPlace = '' } = {}) {
  const live = useLiveProjects(active)
  const switcher = useWorkspacePlaces(active && !organizationOpen, onPlaceGone, initialPlace)
  // 왼쪽 목록의 점 - 프로젝트마다 이 PC 의 Chat 에서 도는 · 기다리는 세션(10초마다, 목록이 보일 때만)
  const counts = useSessionCounts(active && listing && live.available === true)
  const projects = useMemo(() => ({ ...live, sessions: counts }), [live, counts])
  const members = useCallback(() => OFF_MEMBERS, [])
  return {
    active,
    places: switcher.places, place: switcher.place, choosePlace: switcher.choose, switcher,
    can: { createOrganization: 'unavailable', join: false, invite: false, addProject: live.available === true, manageMembers: false, leave: false, delete: false },
    projects, room: useProjectRoom, sessions: useProjectSessions, toSession: engineSession, overview: useProjectOverview, activity: useProjectActivity, members, act,
    projectPlace: nobody, peopleOf: nobody, organizations: OFF_ORGANIZATIONS, orgSessions: noOrgSessions, you: '',
  }
}

/** Workspace 의 화면 모델 - `team` 슬롯이 내면 그것, 아니면 코어(한 사람 설치) */
export function useWorkspaceModel(args) {
  const impl = extensionSlot('team').useWorkspaceModel || useCoreWorkspaceModel
  return impl(args)
}
