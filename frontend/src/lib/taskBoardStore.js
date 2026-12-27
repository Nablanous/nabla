// Tasks 보드(D590)의 읽기 한 벌 - 본문(tabs/Tasks.jsx)과 그 왼쪽 칸의 프로젝트 목록(components/tasks/TaskProjectIndex.jsx)이 같은 응답 하나를 본다.
// 보는 자리가 있을 때만 4초마다 다시 읽고(브라우저 탭이 숨으면 멈춘다), 숨은 Tasks 는 요청 0 이다. 늦게 온 앞 응답은 읽기 순번으로 버린다.
// 거름은 서버가 건다 - 범위(`scope`: `personal` · `workspace` = Organization)와 조직(`org`, 빈 값은 모든 조직)이 D597 의 둘이고, 종류 · 팀은 D590 의 것이다.
// 고른 프로젝트(`project`)와 상세를 열 일(`pick`)은 화면에서 거른다 - 판의 목록과 본문이 같은 값을 본다(Inbox 의 `inboxPick` 과 같은 나눔, D571 5).
// 범위를 바꾸면 고른 프로젝트는 풀린다(프로젝트는 한 범위에만 든다).
import { useEffect, useSyncExternalStore } from 'react'
import { api } from '../api.js'
import { projectIndexRows } from './taskBoard.js'

const POLL_MS = 4000
const EMPTY = { items: [], total: 0, truncated: false, facets: { projects: [], teams: [], kinds: {}, phases: {}, scopes: {} }, loaded: false, error: null, scope: '' }

const store = {
  snap: EMPTY,
  query: { kind: 'all', team: '', scope: 'personal', org: '' },
  project: 'all',
  listeners: new Set(),
  users: 0,
  seq: 0,
  timer: null,
}

function emit(next) {
  store.snap = next
  for (const fn of store.listeners) fn()
}

const queryKey = (q) => `${q.scope}|${q.org}|${q.kind}|${q.team}`

/** 지금의 거름으로 다시 읽는다. 실패는 앞의 목록을 남기고 오류 한 줄을 든다. 응답은 그 물음의 범위를 든다(`scope` - 범위를 바꾼 직후의 앞 범위 목록을 그리지 않게) */
export function refreshTaskBoard() {
  const my = ++store.seq
  const { kind, team, scope, org } = store.query
  const key = queryKey(store.query)
  return api.taskBoard({ kind, team: kind === 'team' ? team : '', scope, org: scope === 'workspace' ? org : '' }).then((doc) => {
    if (my !== store.seq) return
    const facets = doc?.facets && typeof doc.facets === 'object' ? doc.facets : EMPTY.facets
    // 고른 프로젝트가 지금 거름의 응답에 없으면 푼다 - 범위를 바꾸는 사이 앞 범위의 줄을 눌렀거나 그 프로젝트의 일이 사라졌다. 거르기는 화면에서 하므로
    // 남겨 두면 빈 목록에 묶이고 다음 읽기도 풀지 않는다
    if (key === queryKey(store.query) && store.project !== 'all' && !projectIndexRows(facets).some((r) => r.id === store.project)) store.project = 'all'
    emit({ items: Array.isArray(doc?.items) ? doc.items : [], total: Number(doc?.total) || 0, truncated: !!doc?.truncated,
      facets, loaded: true, error: null, scope: key })
  }).catch((e) => {
    if (my !== store.seq) return
    emit({ ...store.snap, loaded: true, error: e })
  })
}

function tick() {
  if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
  refreshTaskBoard()
}

function start() {
  store.users += 1
  if (store.users === 1) {
    refreshTaskBoard()
    store.timer = setInterval(tick, POLL_MS)
  }
}

function stop() {
  store.users -= 1
  if (store.users <= 0) {
    store.users = 0
    clearInterval(store.timer)
    store.timer = null
  }
}

const subscribe = (fn) => { store.listeners.add(fn); return () => store.listeners.delete(fn) }
const snapshot = () => store.snap

/** 보드의 응답 - `active` 인 동안만 읽는다. `current` 는 그 응답이 지금 거름의 것인가다(범위를 바꾼 직후에는 거짓 - 화면은 앞 범위의 목록을 그리지 않는다) */
export function useTaskBoard(active = true) {
  useEffect(() => {
    if (!active) return undefined
    start()
    return stop
  }, [active])
  const snap = useSyncExternalStore(subscribe, snapshot, snapshot)
  return { ...snap, current: snap.scope === queryKey(store.query) }
}

/** 범위 · 조직 · 종류 · 팀 거름 - 바꾸면 곧바로 다시 읽는다(목록은 서버가 거른다 - CLI 와 같은 결과). 범위나 조직이 바뀌면 고른 프로젝트를 푼다 */
export function setTaskQuery(next) {
  const before = store.query
  store.query = { ...store.query, ...next }
  if (store.query.kind !== 'team') store.query.team = ''
  if (store.query.scope !== 'workspace') store.query.org = ''
  if (before.scope !== store.query.scope || before.org !== store.query.org) store.project = 'all'
  emit({ ...store.snap })
  return refreshTaskBoard()
}

/** 사람이 바뀌면(같은 창에서 로그아웃 뒤 다른 사람 - 주인 뒤의 멤버, D601) 앞사람이 읽은 목록 · 거름 · 고른 프로젝트를 버린다 - 다음 사람의 판에 앞사람의 일이 한 번도
 *  그려지지 않게. 이미 떠난 앞 응답은 읽기 순번으로 버리고, 보는 자리가 있으면 새 거름으로 곧바로 다시 읽는다. `query` 는 새 사람의 첫 거름이다 */
export function resetTaskBoard(query = {}) {
  store.seq += 1
  store.query = { kind: 'all', team: '', scope: 'personal', org: '', ...query }
  store.project = 'all'
  emit(EMPTY)
  if (store.users > 0) refreshTaskBoard()
}

const querySnapshot = () => store.query
export function useTaskQuery() {
  return useSyncExternalStore(subscribe, querySnapshot, querySnapshot)
}

/** 고른 프로젝트('all' · 프로젝트 id · 'none') - 판의 목록과 본문이 같이 본다. 거르기는 화면에서 한다(다시 읽지 않는다) */
export function setTaskProject(project) {
  store.project = project || 'all'
  emit({ ...store.snap })
}

const projectSnapshot = () => store.project
export function useTaskProject() {
  return useSyncExternalStore(subscribe, projectSnapshot, projectSnapshot)
}
