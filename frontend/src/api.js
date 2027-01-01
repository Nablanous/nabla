import { COST_APPROVAL_MESSAGE } from './lib/spend.js'
import { refusalText, routeRefusal } from './lib/routeGate.js'
import { notifyPeopleChanged } from './lib/peopleChanged.js'
import { plainErrorText } from './lib/plainText.js'
import {
  ACCESS_LOST_CODE_HEADER,
  ACCESS_LOST_HEADER,
  ACCESS_VERSION_HEADER,
  trackAccessVersion,
} from './lib/accessLost.js'

// 사람 쓰기 - 서버에서 끝나면 사람 칸(Workspace, D607)이 다시 읽도록 신호를 울린다(실패는 그대로 던진다)
const peopleWrite = (promise) => promise.then((out) => { notifyPeopleChanged(); return out })

// 오류 본문의 `detail` 을 사람이 읽는 한 줄로 — FastAPI 는 문자열 말고도 요청 모델 검증 실패(422)에서
// `[{loc, msg, type}, …]` 배열을, 일부 라우트는 객체를 준다. 옛 코드는 그것을 그대로 Error 에 넣어
// 화면에 "[object Object]" 가 떴다(D118 감사 F-17).
export function detailText(detail) {
  if (detail == null || detail === '') return ''
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    return detail.map((d) => {
      if (typeof d === 'string') return d
      const at = Array.isArray(d?.loc) ? d.loc.filter((p) => p !== 'body').join('.') : ''
      return [at, d?.msg].filter(Boolean).join(': ') || JSON.stringify(d)
    }).join('; ')
  }
  if (typeof detail === 'object') return detail.message || detail.error || JSON.stringify(detail)
  return String(detail)
}

// 화면은 오류의 `message` 를 그대로 보인다(D736) - 기록에 쓰는 글(상태 이름 · 예외 · 스택 · id)이면 사람이 읽는 문장으로 바꾸고 원문은 `raw` 와 콘솔에 남긴다
function plainError(text, fields) {
  const err = Object.assign(new Error(plainErrorText(text)), fields)
  if (err.message !== text) { err.raw = text; console.info('[nabla]', text) }
  return err
}
// 브라우저가 던지는 네트워크 실패(TypeError)와 읽지 못한 답(SyntaxError)도 같은 길을 지난다. 취소는 그대로 둔다
async function plainly(work) {
  try { return await work() } catch (error) {
    throw error instanceof TypeError || error instanceof SyntaxError ? plainError(error.message) : error
  }
}

// 입구(AccessGate)를 잠근다. 상태를 읽고 부르는 쪽(`checkStreamAuth`)은 읽은 상태를 싣는다 - Free 가 닫은 멤버 세션의 까닭(`refused`, D548)을 입구가 거기서 읽어 그 화면을 보인다
export function authRequired(status = null) {
  window.dispatchEvent(new CustomEvent('nabla:auth-required', { detail: status }))
}

// 서버가 등급 때문에 거절한 답(Pro 문 PR #328 - 403 `<무엇> needs Nabla Pro`)은 `code` 가 `needs_pro` 인 오류다. 쓰기를 부른 화면은 그 줄을 그대로 보이고,
// `PRO_REQUIRED` 사건에는 요청 경로의 기능 범위(`scope`: `people` · `organizations` · `shared-sessions` · `memory` · `''`)를 실어 각 기능의 거절이 다른 열린 설정 창을 덮지 않게 한다(D702).
// 빈 좌석이 없다는 거절(`needs a free seat` · `needs another seat`)은 여기 들지 않는다. 화면의 잠금은 문이 아니다 - 문은 서버다.
export const NEEDS_PRO = 'needs_pro'
export const PRO_REQUIRED = 'nabla:pro-required'
export const PLAN_CHANGED = 'nabla:plan-changed'
const PRO_REFUSAL = /\bneeds Nabla Pro\b/

let planGeneration = 0
export const currentPlanGeneration = () => planGeneration
export const advancePlanGeneration = () => ++planGeneration
// 듣는 이는 dispatchEvent 안에서 곧바로(동기로) 불린다 - 자기 알림을 걸러야 하는 쪽은 `advancePlanGeneration()` 으로 세대를 먼저 받아 적어 두고 그 세대를 넘긴다
export function notifyPlanChanged(generation = ++planGeneration) {
  window.dispatchEvent(new CustomEvent(PLAN_CHANGED, { detail: { generation } }))
  return generation
}

export function proRefusalScope(url) {
  if (typeof url !== 'string' || !url) return ''
  let path = url
  try { path = new URL(url, 'http://local').pathname } catch { /* 경로 문자열 그대로 */ }
  if (path === '/api/people' || path.startsWith('/api/people/')) return 'people'
  if (path === '/api/organizations' || path.startsWith('/api/organizations/')) return 'organizations'
  if (path === '/api/shared-sessions' || path.startsWith('/api/shared-sessions/')) return 'shared-sessions'
  if (path === '/api/team-memory' || path.startsWith('/api/team-memory/') || path === '/api/memory' || path.startsWith('/api/memory/')) return 'memory'
  return ''
}

let authCheck = null
export function checkStreamAuth() {
  // HTTP·WS 가 동시에 실패해도 상태 확인은 하나다. 연결 실패만으로 앱을 잠그지 않는다.
  if (!authCheck) {
    authCheck = (async () => {
      try {
        const status = await api.authStatus()
        if (!status.authenticated) authRequired(status)
      } catch { /* 서버 재기동 중일 수 있다. 다음 요청에서 다시 확인한다. */ }
    })().finally(() => { authCheck = null })
  }
  return authCheck
}

// 호출자가 기다리기를 그만둘 수 있게 한다. 공유된 일(`checkStreamAuth` - 다른 호출자도 같은 약속을 기다린다)은 취소하지 않고 이 호출만 풀려난다.
function abortable(promise, signal) {
  if (!signal) return promise
  const stop = () => signal.reason || Object.assign(new Error('Aborted'), { name: 'AbortError' })
  if (signal.aborted) return Promise.reject(stop())
  return new Promise((resolve, reject) => {
    const onAbort = () => reject(stop())
    signal.addEventListener('abort', onAbort, { once: true })
    promise.then(resolve, reject).finally(() => signal.removeEventListener('abort', onAbort))
  })
}

// Free 설치가 멤버의 세션 자체를 닫은 403(D548) - 본문의 `refused` 가 상태(`/api/auth/status`)의 `refused` 와 같은 낱말로 그 까닭을 말한다. owner 가 받는 `… needs Nabla Pro` 403 은
// 그 동작의 거절이라 이 칸이 없다(앱을 잠그지 않는다). 본문은 사본으로 읽는다 - 호출자(`J`)가 같은 답을 그대로 읽는다
async function sessionRefused(response) {
  if (response.status !== 403) return false
  try {
    const body = await response.clone().json()
    return typeof body?.refused === 'string' && body.refused !== ''
  } catch { return false }
}

// 거른 길의 답(`lib/routeGate.js` - 이 PC 의 멤버에게 주인의 몫인 길) - 서버의 403 과 같은 꼴(`{detail}`)이라 부르는 쪽의 갈래(403 이면 물러나기 · 문장 보이기)가 그대로 돈다.
// `code` 가 보내지 않고 거른 것임을 말한다. `refused` 칸은 싣지 않는다 - 그 칸은 세션 자체를 닫은 답이라 입구를 잠근다
export const NOT_IN_ROLE = 'not_in_role'
const refusedResponse = (detail) => new Response(JSON.stringify({ detail, code: NOT_IN_ROLE }), { status: 403, headers: { 'Content-Type': 'application/json' } })
const responseMeta = new WeakMap()

// 내가 들어간 남의 팀(D780)과 본인의 다른 컴퓨터(D883)의 답 - 그 PC 의 말이지 이 앱의 로그인 · 등급 · 권한 판이 아니다
const isAway = (url) => typeof url === 'string' && /^(?:https?:\/\/[^/]+)?\/api\/(?:joined|computers)\//.test(url)

// 로그인보다 먼저 그린 화면(D795 - AccessGate)의 요청은 입구가 로그인을 마칠 때까지 떠나지 않는다 - 세션 없이 간 요청의 401 은 앱을 잠근다. 입구의 길(`/api/auth/`)만 지나간다
let held = null
/** 요청을 붙잡고, 놓아주는 함수를 돌려준다. */
export function holdRequests() {
  let release
  held = new Promise((resolve) => { release = () => { held = null; resolve() } })
  return release
}
/** 요청이 떠날 수 있으면 풀리는 약속 - 붙잡지 않았으면 이미 풀려 있다. */
export const requestsOpen = () => held || Promise.resolve()

export async function apiFetch(url, options) {
  if (held && !String(url).startsWith('/api/auth/')) await abortable(held, options?.signal)
  // 이 세션이 쓸 수 없다고 이미 아는 길은 서버로 보내지 않는다 - 주기 읽기가 그 길마다 403 을 쌓던 것이 여기서 그친다(문은 그대로 서버다)
  const refused = routeRefusal(options?.method || 'GET', url)
  if (refused) return refusedResponse(refused)
  const startedPlanGeneration = planGeneration
  const response = await plainly(() => fetch(url, options))
  if (response && typeof response === 'object') {
    responseMeta.set(response, { url: typeof url === 'string' ? url : '', planGeneration: startedPlanGeneration })
    const accessVer = !isAway(url) && response.headers?.get?.(ACCESS_VERSION_HEADER)
    if (accessVer) trackAccessVersion(accessVer)
  }
  if (response.status === 401) {
    // 401 뒤의 로그인 확인을 기다리는 동안에도 호출자의 신호가 서면 풀린다 - `fetch` 만 끊어서는 확인이 멈출 때 이 호출이 영영 안 끝난다
    await abortable(checkStreamAuth(), options?.signal)
    if (url !== '/api/auth/login') throw plainError('Authentication required', { status: 401 })
  } else if (!isAway(url) && await sessionRefused(response)) {
    // 401 과 같은 길 - 상태를 다시 읽어 열린 화면이 거절된 세션의 화면으로 바뀐다. 답은 그대로 돌려 호출자가 서버의 문장을 받는다
    await abortable(checkStreamAuth(), options?.signal)
  }
  return response
}

// 종량 비용 문(Nebula N1b-1) - 서버는 돈이 나가는 시작을 사람이 Inbox 에서 승인하기 전에는 열지 않는다. 승인 대기는 HTTP 202
// `{status: "needs_cost_approval", approval_id, estimate, pairs, daily}` 로 오고 아무것도 시작하지 않았다. 202 는 `r.ok` 라서 그대로 두면 시작 호출자가 "시작했다" 로
// 읽는다(run_id 가 없는데 붙는다 · 끝나지 않는 대기) - 그래서 오류로 올린다(`status` 202 · `code` needs_cost_approval · `card` 응답 본문).
// 예외는 Task 의 접수증이다: 만들기 · 후속 · 보고 위임 · 담당 인계(D609 - 새 담당이 종량이면 자식 Task 가 비용 승인을 기다린다)가 비용 대기로 돌려주는 202 는
// "Task 는 만들어졌고 승인을 기다린다" 는 정상 응답이라 데이터로 돌려준다.
const RECEIPT_PATH = /^\/api\/(?:tasks(?:\/|$)|inbox\/reports\/[^/]+\/delegate$|task-board\/[^/]+\/assignee$)/
const isReceipt = (r) => { try { return RECEIPT_PATH.test(new URL(r.url, window.location.origin).pathname) } catch { return false } }
export function costWaitError(card) {
  const err = new Error(COST_APPROVAL_MESSAGE)
  err.status = 202
  err.code = 'needs_cost_approval'
  err.card = card
  err.body = card
  return err
}

const J = async (r, { silentPro = false } = {}) => {
  if (!r.ok) {
    let msg = r.statusText || `HTTP ${r.status}`
    let body = null
    try { body = await r.json(); msg = detailText(body.detail) || msg } catch { /* 본문이 JSON 이 아니다 — 상태 문구 그대로 */ }
    // 서버의 계정 문이 다른 기기를 두고 쓴 문장(공유 네트워크)은 이 PC 의 멤버에게 맞는 문장으로 바꾼다 - 거름이 없으면 그대로다
    if (r.status === 403) msg = refusalText(msg)
    // 브라우저 세션이 필요한 허락(tailnet 신원 · D180)은 토큰 입구를 열어 세션을 만들게 한다. 들어간 팀의 PC 가 한 말은 이 앱의 입구를 잠그지 못한다
    if (r.status === 403 && body?.needs === 'session' && !isAway(responseMeta.get(r)?.url)) authRequired()
    const err = plainError(msg, { status: r.status }) // status 는 호출부에서 404 등 구분용
    // 비용 문의 거절(`cost_bound_unavailable` · `daily_cap_reached` · `estimate_grew` …)은 닫힌 `code` 와 본문(`body` - 하루 합계 등)을 싣는다. 문장은 서버의 `detail` 그대로다
    if (body && typeof body === 'object') {
      if (typeof body.code === 'string') err.code = body.code
      if (body.access_lost === true) err.accessLost = true
      if (typeof body.access_version === 'string') err.accessVersion = body.access_version
      err.body = body
    }
    if (r.headers?.get?.(ACCESS_LOST_HEADER) === '1') err.accessLost = true
    const headerCode = r.headers?.get?.(ACCESS_LOST_CODE_HEADER)
    if (headerCode && !err.code) err.code = headerCode
    const headerVer = r.headers?.get?.(ACCESS_VERSION_HEADER)
    if (headerVer && !err.accessVersion) err.accessVersion = headerVer
    if (r.status === 403 && PRO_REFUSAL.test(msg)) {
      err.code = NEEDS_PRO
      const meta = responseMeta.get(r)
      if (!silentPro && !isAway(meta?.url)) {
        window.dispatchEvent(new CustomEvent(PRO_REQUIRED, {
          detail: {
            scope: proRefusalScope(r.url || meta?.url || ''),
            planGeneration: meta?.planGeneration ?? planGeneration,
            // 서버의 닫힌 까닭(`over_seat_free` 등, 없으면 빈 글) - 초과 좌석은 Pro 를 권하는 잠금이 아니라 좌석 안내로 받는다(usePlan.js, Codex 13회차 P2)
            code: typeof body?.code === 'string' ? body.code : '',
          },
        }))
      }
    }
    throw err
  }
  const data = await plainly(() => r.json())
  if (r.status === 202 && data && data.status === 'needs_cost_approval' && !isReceipt(r)) throw costWaitError(data)
  return data
}
// 경로 조각은 항상 인코딩한다 — 팀·run id 는 지금은 슬러그지만 번들 불러오기·포크가 만든 id 를 그대로 싣는다
export const seg = (id) => encodeURIComponent(String(id))
const POST = (url, body, signal) =>
  apiFetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal }).then(J)
const PUT = (url, body, signal) =>
  apiFetch(url, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal }).then(J)
// 사람 관리(LP2 · D482) 쓰기 - 본문이 없는 성공(204 · 빈 200)도 성공이다. `J` 는 빈 본문에서 `r.json()` 이 던져 끝난 일을 실패로 보인다.
const JE = async (r) => {
  if (!r.ok) return J(r)
  const text = await r.text()
  return text ? plainly(() => JSON.parse(text)) : null
}
const SEND = (method, url, body) =>
  apiFetch(url, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then(JE)
// 채팅 엔진 라우트의 답 - 성공과 FastAPI 꼴(`{detail}`)의 실패는 `J` 그대로다(세션 · Pro 거절 처리 포함). 계약 4절 꼴(`{error: {code, message, hint}}`)이 함께 오면
// 그 `code` · `hint` 를 Error 에 더하고, 그 꼴만 오면 같은 모양의 Error 로 옮긴다(`status` · `code` · `hint` · `body`). 본문은 사본으로 읽는다 - `J` 가 원본을 읽는다
const EJ = async (r) => {
  if (r.ok) return J(r)
  let body = null
  try { body = await r.clone().json() } catch { body = null }
  const failure = body && typeof body === 'object' && !Array.isArray(body) ? body.error : null
  if (!failure || typeof failure !== 'object' || Array.isArray(failure)) return J(r)
  if (body.detail != null) {
    try { return await J(r) } catch (err) {
      if (!err.code && typeof failure.code === 'string') err.code = failure.code
      if (typeof failure.hint === 'string') err.hint = failure.hint
      throw err
    }
  }
  const err = plainError(detailText(failure.message) || r.statusText || `HTTP ${r.status}`, { status: r.status })
  if (typeof failure.code === 'string') err.code = failure.code
  if (typeof failure.hint === 'string') err.hint = failure.hint
  if (body?.access_lost === true || r.headers?.get?.(ACCESS_LOST_HEADER) === '1') err.accessLost = true
  const headerVer = body?.access_version || r.headers?.get?.(ACCESS_VERSION_HEADER)
  if (typeof headerVer === 'string' && headerVer) err.accessVersion = headerVer
  err.body = body
  throw err
}

// 팀의 방이 부르는 것 한 벌(D780) - 이 PC 의 조직(`api`)과 내가 들어간 남의 팀(`joinedApi`)이 같은 함수를 쓴다. `base` 는 `/api` 자리에 서는 앞부분이고 답의 꼴은 같다.
// 거절은 대개 계약 4절 꼴(`EJ`)이다
const teamCalls = (base) => {
  const org = (id) => `${base}/organizations/${seg(id)}`
  const project = (id, projectId) => `${org(id)}/projects/${seg(projectId)}`
  const session = (sid) => `${base}/shared-sessions/${seg(sid)}`
  const send = (url, body, method = 'POST') =>
    apiFetch(url, { method, ...(body === undefined ? {} : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }) })
  const query = (params) => {
    const q = new URLSearchParams()
    for (const [key, value] of Object.entries(params)) for (const one of [value].flat()) if (one != null && one !== '') q.append(key, String(one))
    const text = q.toString()
    return text ? `?${text}` : ''
  }
  const none = (r) => (r.ok ? null : EJ(r))
  return {
    organizations: () => apiFetch(`${base}/organizations`).then(J),
    // 그 Workspace 의 공유 프로젝트(호스트 내용을 걷은 행)
    workspaceProjects: (id) => apiFetch(`${org(id)}/projects?children=1&deleted=1&workspace=1`).then(EJ),
    createChild: (id, body) => send(`${org(id)}/projects`, body).then(EJ),
    editChild: (id, pid, body) => send(project(id, pid), body, 'PATCH').then(EJ),
    deleteChild: (id, pid) => send(project(id, pid), undefined, 'DELETE').then(EJ),
    restoreChild: (id, pid) => send(`${project(id, pid)}/restore`, {}).then(EJ),
    moveConversation: (id, pid, row) => send(`${project(id, pid)}/threads/${seg(row.id)}${row.source === 'shared' ? '?shared=1' : ''}`, undefined, 'PUT').then(EJ),
    organizationProjects: (id) => apiFetch(`${org(id)}/projects`).then(J),
    // 방 하나 - 사람들의 말 · 함께 쓰는 세션 · 지금 있는 사람. `after` 를 주면 바뀐 묶음만 오고, 바뀔 때까지 `waitMs` 를 기다린다. 읽는 동안은 이 방에 있는 것이다
    teamRoom: (id, projectId, { after = '', waitMs = 0, signal } = {}) =>
      apiFetch(`${project(id, projectId)}/room${query({ here: 1, split: 1, after, wait_ms: waitMs || null })}`, { signal }).then(EJ),
    leaveTeamRoom: (id, projectId) => apiFetch(`${project(id, projectId)}/presence/leave`, { method: 'POST', keepalive: true }).then(EJ),
    // `calls` 는 이 말에서 `@` 로 부른 비서들의 id 다(D911 - 방의 `people.assistants`)
    sayInRoom: (id, projectId, text, requestId, calls = []) => send(`${project(id, projectId)}/room/messages`, { text, request_id: requestId, ...(calls.length ? { calls } : {}) }).then(EJ),
    unsayInRoom: (id, projectId, messageId) => send(`${project(id, projectId)}/room/messages/${seg(messageId)}`, undefined, 'DELETE').then(none),
    // 조직 메시지(D677 - 멀티플레이 M2). 목록 · 사람 보내기 · 보류 결정
    organizationMessages: (id, filter = {}) => apiFetch(`${org(id)}/messages${query(filter || {})}`).then(EJ),
    sendOrganizationMessage: (id, body) => send(`${org(id)}/messages`, body).then(EJ),
    decideOrganizationMessage: (id, messageId, decision, baseRevision = null) =>
      send(`${org(id)}/messages/${seg(messageId)}/decision`, { decision, ...(baseRevision ? { base_revision: baseRevision } : {}) }).then(EJ),
    // 조직 프로젝트의 작업 클레임(D678 - 멀티플레이 M3). 읽기는 프로젝트에 닿는 조직 멤버, 만들기 · 이어가기 · 해제는 Editor · 주인이다.
    // 겹침 경고는 409 `code: 'claimed'` 이고 `err.body.held_by` 에 보유 클레임 목록이 온다. `base_revision` 불일치는 409 `code: 'stale_revision'` 과 현재 상태다
    organizationProjectClaims: (id, projectId, { taskRef = null, paths = [] } = {}) =>
      apiFetch(`${project(id, projectId)}/claims${query({ task_ref: taskRef, path: paths })}`).then(EJ),
    createOrganizationProjectClaim: (id, projectId, body) => send(`${project(id, projectId)}/claims`, body).then(EJ),
    releaseOrganizationProjectClaim: (id, projectId, claimId, baseRevision = null) =>
      send(`${project(id, projectId)}/claims/${seg(claimId)}${query({ base_revision: baseRevision })}`, undefined, 'DELETE').then(none),
    // 조직 프로젝트 과제 보드(D679 - 멀티플레이 M4)
    taskBoards: () => apiFetch(`${base}/organizations/task-boards`).then(EJ),
    organizationProjectBoard: (id, projectId, { includeOlder = false } = {}) => apiFetch(`${project(id, projectId)}/board${query({ split: 1, include_older: includeOlder ? 1 : null })}`).then(EJ),
    // 조직 프로젝트의 할 일(D893). 적기 · 고치기 · 차례 · 끝내기는 Editor 와 주인, 시작은 주인, 지우기는 적은 사람과 주인이다.
    // 그새 바뀌었으면 409 `code: 'stale_revision'` 이고 `err.body.current` 에 지금의 할 일이 온다
    createOrganizationTodo: (id, projectId, body) => send(`${project(id, projectId)}/todos`, body).then(EJ),
    updateOrganizationTodo: (id, projectId, todoId, body) => send(`${project(id, projectId)}/todos/${seg(todoId)}`, body, 'PATCH').then(EJ),
    moveOrganizationTodo: (id, projectId, todoId, beforeId) => send(`${project(id, projectId)}/todos/${seg(todoId)}/move`, { before_id: beforeId }).then(EJ),
    startOrganizationTodo: (id, projectId, todoId, body) => send(`${project(id, projectId)}/todos/${seg(todoId)}/start`, body).then(EJ),
    finishOrganizationTodo: (id, projectId, todoId) => send(`${project(id, projectId)}/todos/${seg(todoId)}/finish`, {}).then(EJ),
    reopenOrganizationTodo: (id, projectId, todoId) => send(`${project(id, projectId)}/todos/${seg(todoId)}/reopen`, {}).then(EJ),
    removeOrganizationTodo: (id, projectId, todoId) => send(`${project(id, projectId)}/todos/${seg(todoId)}`, undefined, 'DELETE').then(none),
    // 공유 세션(D582) - 한 프로젝트의 목록(`{ sessions, can_share }`) · 상세 · 만들기 · 요청 보내기(202 `{ queued, session }`). 팀 모듈의 라우트라 공개판 · 볼 수 없는
    // 사람에게는 404 · 403 이고 화면은 물러난다. 보낼 수 있는지는 서버가 정하고 거절의 `detail` 이 화면에 그대로 선다. 만들기와 보내기는 누를 때마다 지은 `request_id` 를 싣는다 -
    // 답을 잃고 같은 이름으로 다시 보낸 것은 앞의 것을 돌려받는다
    sharedSessions: (projectId) => apiFetch(`${base}/shared-sessions${query({ project_id: projectId })}`).then(J),
    createSharedSession: (body) => send(`${base}/shared-sessions`, body).then(J),
    sharedSessionAgents: () => apiFetch(`${base}/shared-sessions/agents`).then(J),
    sharedSession: (sid) => apiFetch(session(sid)).then(J),
    sendSharedMessage: (sid, text, requestId) => send(`${session(sid)}/messages`, { text, request_id: requestId }).then(J),
    stopSharedSession: (sid, body = {}) => send(`${session(sid)}/stop`, body).then(J),
  }
}

// 방 하나가 부르는 것 한 벌(D766 · D885) - 이 PC 의 프로젝트(`api`)와 본인의 다른 컴퓨터에 있는 프로젝트(`computerApi`)가 같은 함수를 쓴다.
// 프로젝트 폴더의 엔진 세션(D669 - backend/project_sessions.py, 포크 계약 6a 의 폴더 읽기 · 보관). 읽기 `{state: ok | off | unreachable | error, message, rows, archived,
// truncated}`, 쓰기는 누를 때마다 지은 `requestKey` 를 싣는다(답을 잃고 다시 보내면 엔진이 같은 명령으로 되풀이한다). 목록의 Sessions 칸은 `projectSessionCounts` 다
const projectCalls = (base) => {
  const project = (id) => `${base}/projects/${seg(id)}`
  const scopeQuery = (scope, params = {}) => {
    const q = new URLSearchParams(params)
    if (scope) {
      q.set('org_id', scope.orgId)
      if (scope.child) q.set('child', scope.child)
    }
    return q.size ? `?${q}` : ''
  }
  const session = (id, threadId) => `${project(id)}/sessions/${seg(threadId)}`
  return {
    // 방 하나를 한 번에 읽는다(D766 - backend/project_room.py) - `{cursor, engine, sessions, reports}`. `after` 가 지금과 같으면 바뀔 때까지 `waitMs` 를 기다렸다가 답하고,
    // 그대로면 `{cursor, unchanged: true}` 다
    projectRoom: (id, { after = '', waitMs = 0, signal } = {}, scope) => apiFetch(`${project(id)}/room${scopeQuery(scope, { after, wait_ms: String(waitMs) })}`, { signal }).then(J),
    projectSessions: (id, scope) => apiFetch(`${project(id)}/sessions${scopeQuery(scope)}`).then(J),
    projectSession: (id, threadId) => apiFetch(session(id, threadId)).then(J),
    projectSessionCounts: () => apiFetch(`${base}/projects/session-counts`).then(J),
    createProjectSession: (id, body, scope) => apiFetch(`${project(id)}/sessions${scopeQuery(scope)}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then(EJ),
    stopProjectSession: (id, threadId, requestKey) => POST(`${session(id, threadId)}/stop`, { requestKey }),
    archiveProjectSession: (id, threadId, archived, requestKey) => POST(`${session(id, threadId)}/archive`, { archived, requestKey }),
    messageProjectSession: (id, threadId, text, requestKey) => POST(`${session(id, threadId)}/messages`, { text, requestKey }),
    // Overview 의 수 · Activity 의 기록(D669)
    projectOverview: (id) => apiFetch(`${project(id)}/overview`).then(J),
    projectActivity: (id, scope) => apiFetch(`${project(id)}/activity${scopeQuery(scope)}`).then(J),
  }
}

const joinedCalls = new Map()
/** 내가 들어간 남의 팀(`joined()` 의 `jn_…`)의 방이 부르는 것 - 이 PC 의 백엔드가 그 팀의 PC 로 전한다. 곳마다 늘 같은 객체다(캐시의 열쇠로 쓴다) */
export function joinedApi(placeId) {
  if (!joinedCalls.has(placeId)) joinedCalls.set(placeId, teamCalls(`/api/joined/${seg(placeId)}/api`))
  return joinedCalls.get(placeId)
}

const computers = new Map()
/** 본인의 다른 컴퓨터(Connect 의 `device_id`)의 제공자와 로그인(D883), 그리고 그 컴퓨터의 조직과 그 프로젝트의 방(D885). 이 PC 의 백엔드가 이어 둔 길로 그 컴퓨터에 전하고, 무엇이
 *  열리는지는 그 컴퓨터가 정한다. `at` 은 그 컴퓨터의 열쇠다 - 같은 프로젝트 id 가 두 컴퓨터에 있을 수 있어, 이 창의 기억은 그 앞에 이것을 단다(`hostKey`). 컴퓨터마다 늘 같은 객체다 */
function organizationActivity(base, id, query = {}, options) {
  const p = new URLSearchParams()
  for (const key of ['person', 'agent', 'project', 'kind', 'since', 'until', 'cursor', 'limit']) {
    if (query[key] != null && query[key] !== '') p.set(key, String(query[key]))
  }
  const qs = p.toString()
  return apiFetch(`${base}/organizations/${seg(id)}/activity${qs ? `?${qs}` : ''}`, options).then(EJ)
}

export function computerApi(deviceId) {
  if (!computers.has(deviceId)) computers.set(deviceId, computerCalls(deviceId))
  return computers.get(deviceId)
}
const computerCalls = (deviceId) => {
  const base = `/api/computers/${seg(deviceId)}/api`
  const signIn = (attempt) => `${base}/provider-sign-ins/${seg(attempt)}`
  return {
    at: `own:${deviceId}`,
    ...teamCalls(base),
    ...projectCalls(base),
    organizationChat: ({ threads = true } = {}) => apiFetch(`${base}/organizations/chat` + (threads ? '' : '?threads=false')).then(J),
    organizationNow: (id) => apiFetch(`${base}/organizations/${seg(id)}/now`).then(EJ),
    organizationActivity: (id, query, options) => organizationActivity(base, id, query, options),
    engine: { targets: () => apiFetch(`${base}/engine/targets`).then(EJ) },
    stopRun: (id) => POST(`${base}/runs/${seg(id)}/stop`, {}),
    agentHub: () => apiFetch(`${base}/agent-hub`).then(J),
    agentHubAgent: (id) => apiFetch(`${base}/agent-hub/agents/${seg(id)}`).then(J),
    providerAccounts: ({ opened = false, signal } = {}) => apiFetch(`${base}/provider-accounts${opened ? '?opened=true' : ''}`, { signal }).then(J),
    startSignIn: (agentId, attempt) => POST(`${base}/provider-sign-ins`, { agent_id: agentId, attempt }),
    signIn: (attempt, signal) => apiFetch(signIn(attempt), { signal }).then(J),
    sendSignInCode: (attempt, code) => POST(`${signIn(attempt)}/code`, { code }),
    endSignIn: (attempt) => apiFetch(signIn(attempt), { method: 'DELETE', keepalive: true }).then(J),   // 페이지가 닫히는 중에도 보낸다
    // 그 컴퓨터의 대화에 선 에이전트 카드(D886) - 고를 것 · 그 컴퓨터에 있는 도구 · 저장(`kind` 는 engine · api) · 이미 있는 것이 카드의 것인가
    newAgents: () => apiFetch(`${base}/new-agents`).then(J),
    programs: (ids) => apiFetch(`${base}/new-agents/programs?${new URLSearchParams(ids.map((id) => ['id', id]))}`).then(J),
    createAgent: (kind, agent) => POST(`${base}/new-agents`, { kind, agent }),
    checkAgent: (plan) => POST(`${base}/new-agents/check`, plan),
    cards: cardCalls(`${base}/chat-cards`),
  }
}

/** 그 컴퓨터의 대화에 선 나머지 카드와 목록(D886 · D918 · D919) - 팀 · 도구 · 평가 · 능력 · 루틴 · 설정 요청 · 기다림 · 공급자와, 카드 하나(`{ thread, item }`)가 시작한 스웜이나 시험. 이미 카드의 것이 있으면 저장은 그것으로 답한다 */
function cardCalls(base) {
  const read = (path, signal) => apiFetch(`${base}/${path}`, signal ? { signal } : undefined).then(J)
  const send = (path, body) => POST(`${base}/${path}`, body)
  const routine = (id) => `routines/${seg(id)}`
  const setup = (id) => `setup-requests/${seg(id)}`
  return {
    models: () => read('models'),
    teams: (ids) => read(`teams?${new URLSearchParams(ids.map((id) => ['id', id]))}`),
    createTeam: (team, opens) => send('teams', { team, opens }),
    checkTeam: (team) => send('teams/check', { team }),
    saveTool: (tool) => send('tools', tool),
    createEval: (definition) => send('evals', { definition }),
    attachEval: (id, target, targetId) => send('evals/attach', { eval: id, target, targetId }),
    decideCapability: (decision) => send('capability', decision),
    routines: (signal) => read('routines', signal),
    routine: (id) => read(routine(id)),
    turnRoutineOn: (id, seen) => send(`${routine(id)}/on`, { seen }),
    turnRoutineOff: (id, seen) => send(`${routine(id)}/off`, { seen: seen ?? '' }),
    runRoutine: (id, seen) => send(`${routine(id)}/run`, { seen }),
    waiting: (signal) => read('waiting', signal),
    setupRequest: (id, set) => {
      const qs = set ? new URLSearchParams(Object.entries(set).filter(([, value]) => value != null)).toString() : ''
      return read(`${setup(id)}${qs ? `?${qs}` : ''}`)
    },
    approveSetup: (id, seen, set) => send(`${setup(id)}/approve`, set && Object.keys(set).length ? { seen, set } : { seen }),
    declineSetup: (id) => send(`${setup(id)}/decline`, {}),
    providers: () => read('providers'),
    crew: (ask) => send('crew', ask),
    testPlan: (ask) => send('test-plan', ask),
    startSwarm: (order) => send('swarm', order),
    startTest: (order) => send('test', order),
    run: ({ thread, item }) => read(`run?${new URLSearchParams({ thread, item })}`),
    stopRun: ({ thread, item }) => send('run/stop', { thread, item }),
    resumeRun: ({ thread, item }) => send('run/resume', { thread, item }),
    useTest: ({ thread, item }) => send('run/use', { thread, item }),
  }
}

// ── 모든 API 호출은 이 파일 하나를 지난다. 밖의 fetch 는 번들 다운로드 한 곳뿐이다. ──
// M0(2026-09-03) 에서 기억·두뇌·볼트·프로젝트·수면·named MoA·Knowledge 편집·MCP 화면의
// 메서드를 걷어냈다. 팀 패턴 카탈로그(`/api/methods`)도 출하 프리셋과 함께 걷었다(2026-10-11) — 팀은 빈 캔버스에서 짓는다.
// 남은 것은 팀(구조)·에이전트 로스터·하네스·스킬·터미널·실행·설정·통계다.
let settingsRead = null
function readSettings(fresh = false) {
  // 테마와 Chat 기본값의 초기 읽기는 한 요청을 공유한다. 새 대화는 최신 기본값을 따로 읽는다.
  if (settingsRead && !fresh) return settingsRead
  const pending = apiFetch('/api/settings').then(J).finally(() => {
    if (settingsRead === pending) settingsRead = null
  })
  settingsRead = pending
  return pending
}

export const api = {
  forwardAssistantWork: (id) => POST('/api/assistant-work/' + seg(id) + '/forwarded', {}),
  withdrawAssistantWork: (id) => POST('/api/assistant-work/' + seg(id) + '/withdraw', {}),
  assistantStrengths: (address, strengths) => PUT('/api/assistant-work/assistants/' + seg(address), { strengths }),
  onboarding: () => apiFetch('/api/onboarding').then(J),
  saveOnboarding: (state) => PUT('/api/onboarding', { state }),
  hermesConnectStatus: ({ cachedOnly = false } = {}) => apiFetch(`/api/hermes/connect/status${cachedOnly ? '?cached_only=1' : ''}`).then(J),
  connectHermes: (body = {}) => POST('/api/hermes/connect', body),
  disconnectHermes: (body = {}) => POST('/api/hermes/disconnect', body),
  detectHermes: (signal) => apiFetch('/api/hermes-import/detect', { signal }).then(J),
  previewHermes: (body, signal) => POST('/api/hermes-import/preview', body, signal),
  importHermes: (body, signal) => POST('/api/hermes-import/import', body, signal),
  hermesRoutines: (signal) => apiFetch('/api/hermes-import/status', { signal }).then(J),
  routines: (projectId = '') => apiFetch(projectId ? `/api/automations/routines?project_id=${encodeURIComponent(projectId)}` : '/api/automations/routines').then(J),
  routineDecisions: (id = 'pending', signal) => apiFetch('/api/automations/routines?decisions=' + seg(id), { signal, cache: 'no-store' }).then(J),
  answerRoutineDecision: (routine, id, run) => POST(`/api/automations/routines/${seg(routine)}/decision`, { id, run }),
  share: () => apiFetch('/api/share').then(J),
  setReportMode: (reports) => PUT('/api/share', { reports }),
  deleteReports: () => SEND('DELETE', '/api/share'),
  reports: () => apiFetch('/api/share/reports').then(J),
  createReport: (draft) => POST('/api/share/reports', draft),
  report: (id) => apiFetch(`/api/share/reports/${seg(id)}`).then(J),
  editReport: (id, patch) => SEND('PATCH', `/api/share/reports/${seg(id)}`, patch),
  sendReport: (id, digest) => POST(`/api/share/reports/${seg(id)}/send`, { digest }),
  dismissReport: (id) => POST(`/api/share/reports/${seg(id)}/dismiss`),
  setupRequests: (state = 'pending') => apiFetch(`/api/setup-requests?${new URLSearchParams({ state })}`).then(J),
  setupRequest: (id, set) => apiFetch(`/api/setup-requests/${seg(id)}${set ? '?' + new URLSearchParams(set) : ''}`).then(J),
  approveSetup: (id, seen, set) => POST(`/api/setup-requests/${seg(id)}/approve`, { seen, set }),
  declineSetup: (id) => POST(`/api/setup-requests/${seg(id)}/decline`),
  createRoutine: (body) => POST('/api/automations/routines', body),
  updateRoutine: (id, body) => PUT(`/api/automations/routines/${seg(id)}`, body),
  routineEvents: (id, signal) => apiFetch(`/api/automations/routines/${seg(id)}/events`, { signal }).then(J),
  routineProposals: (id, status = '') => apiFetch(`/api/automations/routines/${seg(id)}/proposals${status ? `?status=${encodeURIComponent(status)}` : ''}`).then(J),
  decideRoutineProposal: (id, proposalId, body) => POST(`/api/automations/routines/${seg(id)}/proposals/${seg(proposalId)}/decide`, body),
  // webhook Routine(D824) - 주소는 이 컴퓨터의 열쇠에서 지은 비밀이라 볼 때마다 읽고 어디에도 담아 두지 않는다
  routineWebhook: (id) => apiFetch(`/api/automations/routines/${seg(id)}/webhook`).then(J),
  routineWebhookRequest: (id, requestId) => apiFetch(`/api/automations/routines/${seg(id)}/webhook/requests/${seg(requestId)}`).then(J),
  renewRoutineAddress: (id) => POST(`/api/automations/routines/${seg(id)}/webhook/address`, {}),
  // `seen` - 누른 사람이 본 줄의 `consent`. 그사이 에이전트가 하는 일을 바꿨으면 서버가 켜거나 돌리지 않는다(D823)
  enableRoutine: (id, enabled, signal, seen) => PUT(`/api/automations/routines/${seg(id)}/enabled`, { enabled, ...(seen && { seen }) }, signal),
  runRoutine: (id, signal, seen) => POST(`/api/automations/routines/${seg(id)}/run`, { ...(seen && { seen }) }, signal),
  originalCron: (id, action, signal) => POST(`/api/automations/routines/${seg(id)}/original`, { action }, signal),
  deleteRoutine: (id, signal) => apiFetch(`/api/automations/routines/${seg(id)}`, { method: 'DELETE', signal }).then(J),
  // 알림 채널(D182) — 응답의 주소 · 비밀은 가린 꼴뿐이다. 쓰기는 사람 확인을 지난다
  notifications: () => apiFetch('/api/notifications').then(J),
  createNotificationChannel: (body) => POST('/api/notifications/channels', body),
  updateNotificationChannel: (id, body) => PUT(`/api/notifications/channels/${seg(id)}`, body),
  deleteNotificationChannel: (id) => apiFetch(`/api/notifications/channels/${seg(id)}`, { method: 'DELETE' }).then(J),
  testNotificationChannel: (id) => POST(`/api/notifications/channels/${seg(id)}/test`, {}),
  saveAlerts: (target, id, body) => PUT(`/api/notifications/subscriptions/${seg(target)}/${seg(id)}`, body),
  // 개인 에이전트 깨우기(D497 · D499, WP59) - Settings › Personal agent wake. 읽기는 personal 연결마다의 깨우는 길 · 상태 · 가린 주소 · 구독이고 비밀이 없다.
  // 쓰기는 모두 이 PC 의 브라우저 세션만이다(토큰 · 연결 열쇠 · tailnet 은 `needs: "session"` 403 → 잠금 해제 흐름). 지은 비밀(`secret`)은 등록 · 회전의 응답에 한 번만 온다.
  // `secret` 본문은 `{mode: 'generate'}` 또는 `{mode: 'paste', value}` 다. 호스트 허락 · 거두기는 Inbox 의 카드가 부른다
  paWake: {
    view: () => apiFetch('/api/pa-wake').then(J),
    register: (connId, body) => PUT(`/api/pa-wake/connections/${seg(connId)}/webhook`, body),
    update: (connId, body) => apiFetch(`/api/pa-wake/connections/${seg(connId)}/webhook`, {
      method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then(J),
    remove: (connId) => apiFetch(`/api/pa-wake/connections/${seg(connId)}/webhook`, { method: 'DELETE' }).then(J),
    rotate: (connId, body) => POST(`/api/pa-wake/connections/${seg(connId)}/webhook/rotate`, body),
    finishRotation: (connId) => POST(`/api/pa-wake/connections/${seg(connId)}/webhook/finish-rotation`, {}),
    resume: (connId) => POST(`/api/pa-wake/connections/${seg(connId)}/webhook/resume`, {}),
    test: (connId) => POST(`/api/pa-wake/connections/${seg(connId)}/webhook/test`, {}),
    setEvents: (connId, enabled) => PUT(`/api/pa-wake/connections/${seg(connId)}/events`, { enabled }),
    removeSubscription: (subId) => apiFetch(`/api/pa-wake/subscriptions/${seg(subId)}`, { method: 'DELETE' }).then(J),
  },
  // 확인 요청 자체의 401 이 확인을 재귀 호출하지 않게 한다.
  authStatus: () => plainly(() => fetch('/api/auth/status')).then(J),
  bootstrap: () => plainly(() => fetch('/api/auth/bootstrap', { method: 'POST' })).then(J),
  audit: (filters = {}) => apiFetch('/api/audit?' + new URLSearchParams(Object.entries(filters).filter(([, v]) => v != null && v !== ''))).then(J),
  approvalPolicy: () => apiFetch('/api/approvals/policy').then(J),
  approvals: (options) => apiFetch('/api/approvals?state=pending', options?.signal ? { signal: options.signal } : undefined).then(J),
  allowAction: (id) => POST(`/api/approvals/${seg(id)}/allow`, {}),
  denyAction: (id) => POST(`/api/approvals/${seg(id)}/deny`, {}),
  saveApprovalPolicy: (policy) => PUT('/api/approvals/policy', policy),
  login: (token) => apiFetch('/api/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token }) }).then(J),
  logout: async () => { const result = await apiFetch('/api/auth/logout', { method: 'POST' }).then(J); authRequired(); return result },
  // 사람 여럿 모드의 계정 로그인(LP2 · D482) - 시작은 Google 로 갈 주소를 주고(404 = 계정 로그인이 꺼져 있다), 나머지는 계정 세션과 이 PC 의 주인(토큰 세션 · Google 로 들어온 owner 세션, D507)이 쓴다.
  // 초대 링크로 들어오면 그 토큰을 시작 본문에만 싣는다. 데스크톱 창(D506)은 `handoff` 로 시작해 일회용 값을 받고, 시스템 브라우저에서 끝난 결과를 `googleHandoff` 로 묻는다
  // ({state: pending | signed_in | failed}).
  googleStart: ({ inviteToken, handoff } = {}) => POST('/api/auth/google/start', { ...(inviteToken ? { invite_token: inviteToken } : {}), ...(handoff ? { handoff: true } : {}) }),
  googleHandoff: (handoff) => POST('/api/auth/google/handoff', { handoff }),
  me: () => apiFetch('/api/auth/me').then(J),
  presence: () => apiFetch('/api/presence').then(J),
  people: () => apiFetch('/api/people').then(J),
  invitePerson: (email, access_role = 'viewer') => peopleWrite(SEND('POST', '/api/people', { email, access_role })),
  // `projectId` 를 주면 그 프로젝트의 링크(`project_scope.project_id`)만이다(D747 - 프로젝트 머리의 Share 창)
  inviteLinks: (projectId = '') => apiFetch('/api/people/invites' + (projectId ? '?' + new URLSearchParams({ project_id: projectId }) : '')).then(JE),
  createInviteLink: (body) => peopleWrite(SEND('POST', '/api/people/invites', body)),
  revokeInviteLink: (id) => peopleWrite(apiFetch(`/api/people/invites/${seg(id)}`, { method: 'DELETE' }).then(JE)),
  // 초대 메일 SMTP 설정 · 시험(D680 - 멀티플레이 M5). 이 PC 주인만 닿고 비밀번호는 응답에 없다
  inviteMail: () => apiFetch('/api/people/invite-mail').then(EJ),
  saveInviteMail: (body) =>
    apiFetch('/api/people/invite-mail', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then(EJ),
  removeInviteMail: () => apiFetch('/api/people/invite-mail', { method: 'DELETE' }).then((r) => (r.ok ? null : EJ(r))),
  testInviteMail: () =>
    apiFetch('/api/people/invite-mail/test', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }).then(EJ),
  setPersonRole: (id, access_role) => peopleWrite(SEND('PATCH', `/api/people/${seg(id)}`, { access_role })),
  // 이 PC 가 그 동료의 에이전트 실행을 받는가(D211 - 동료마다 켜는 스위치, 기본 꺼짐). 답은 그 사람의 한 줄(`run_agents` 포함)이다
  setPersonRunAgents: (id, on) => peopleWrite(SEND('PATCH', `/api/people/${seg(id)}`, { run_agents: on === true })),
  removePerson: (id) => peopleWrite(apiFetch(`/api/people/${seg(id)}`, { method: 'DELETE' }).then(JE)),
  leaveTeamMode: () => SEND('POST', '/api/auth/team-mode/leave', {}),
  // 이 설치의 등급(Pro 문 PR #328) - owner 만 읽는다: `{ tier: 'pro' | 'free', state, expires_at, seats, used_seats, license_id }`. 이 라우트가 없는 서버는 404 - 화면은 그것을 Free 와 같게 읽는다(`usePlan`).
  plan: () => apiFetch('/api/plan').then(J),
  // Nabla 계정으로 Pro 를 연다(D664) - 계정 줄 `{available, reason, here, auth_origin, signed_in, email, source}` · 시작(`{url, flow, nonce}`) · 창이 묻는 결과 · 다시 받기 · 로그아웃.
  // 이 라우트가 없는 서버(공개판)는 404 다 - Settings › Plan 은 계정 줄을 그리지 않는다.
  planAccount: () => apiFetch('/api/plan/account').then(J),
  planSignIn: () => POST('/api/plan/sign-in', {}),
  planSignInStatus: (flow, nonce) => POST('/api/plan/sign-in/status', { flow, nonce }),
  planRefresh: () => POST('/api/plan/refresh', {}),
  planSignOut: () => POST('/api/plan/sign-out', {}),
  // 조직(C3 · D547) - 라우트는 사람 관리와 같은 owner 의 관리 문 뒤에 있다. 계정 로그인 설정이 없는 설치와 라우트가 없는 옛 서버는 목록을 404 로 답한다(화면은 Personal 만 그린다).
  // Free 설치의 owner 는 읽기까지 403 `Using organizations needs Nabla Pro` 를 받는다(Pro 문 PR #328) - Workspace 의 조직 화면(team 슬롯, D674)은 등급과 이 답의 상태(200 · 403 · 404)로 할 수 있는 일을 정한다.
  // 멤버 주소(`member_id`)는 `usr_` id 이거나 메일에서 낸 `pending_` 값이다 - 메일을 경로에 싣지 않는다. 쓰기는 본문이 없는 성공도 성공이다(`JE`).
  ...teamCalls('/api'),
  createOrganization: (name) => SEND('POST', '/api/organizations', { name }),
  renameOrganization: (id, name) => SEND('PATCH', `/api/organizations/${seg(id)}`, { name }),
  deleteOrganization: (id) => apiFetch(`/api/organizations/${seg(id)}`, { method: 'DELETE' }).then(JE),
  // `{ email, access_role, workspace }` → `{ member, outcome, invite, url, email_delivery }` - `url`(이메일에 묶인 일회용 링크)은 이 응답에만 한 번 있다.
  // `again: true` 는 이미 부른 사람에게 다시 보낸다(D878) - 화면이 아직 원문을 쥐고 있으면 `url` 로 함께 보내 그 링크를 그대로 쓴다
  addOrganizationMember: (id, body) => SEND('POST', `/api/organizations/${seg(id)}/members`, body),
  removeOrganizationMember: (id, memberId) => apiFetch(`/api/organizations/${seg(id)}/members/${seg(memberId)}`, { method: 'DELETE' }).then(JE),
  setOrganizationWorkspaceMember: (id, memberId, present) =>
    apiFetch(`/api/organizations/${seg(id)}/workspace-members/${seg(memberId)}`, { method: present ? 'PUT' : 'DELETE' }).then(JE),
  assignOrganizationProject: (id, projectId) => apiFetch(`/api/organizations/${seg(id)}/projects/${seg(projectId)}`, { method: 'PUT' }).then(JE),
  unassignOrganizationProject: (id, projectId) => apiFetch(`/api/organizations/${seg(id)}/projects/${seg(projectId)}`, { method: 'DELETE' }).then(JE),
  // Chat 의 조직 구역 재료(D675) - `{ organizations, threads, threadsState, sessions }`. `threads: false` 면 엔진을 부르지 않는다(동료 세션 화면)
  organizationChat: ({ threads = true, silentPro = false } = {}) =>
    apiFetch('/api/organizations/chat' + (threads ? '' : '?threads=false')).then((r) => J(r, { silentPro })),
  // 조직 설정 · 허락한 보내는 이 · 조직 Activity(D676 - 멀티플레이 M1). 그 조직의 멤버가 읽고(아니면 404), 설정 · 내보내기는 이 PC 의 주인만, 규칙은 받는 주인이 지운다. 거절은 계약 4절 꼴이다
  organizationSettings: (id) => apiFetch(`/api/organizations/${seg(id)}/settings`).then(EJ),
  setOrganizationSettings: (id, patch) =>
    apiFetch(`/api/organizations/${seg(id)}/settings`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(patch) }).then(EJ),
  organizationAllows: (id) => apiFetch(`/api/organizations/${seg(id)}/allows`).then(EJ),
  removeOrganizationAllow: (id, allowId) =>
    apiFetch(`/api/organizations/${seg(id)}/allows/${seg(allowId)}`, { method: 'DELETE' }).then((r) => (r.ok ? null : EJ(r))),
  organizationActivity: (id, query, options) => organizationActivity('/api', id, query, options),
  exportOrganizationActivity: (id, query = {}) => {
    const p = new URLSearchParams()
    for (const key of ['person', 'agent', 'project', 'kind', 'since', 'until', 'format']) {
      if (query[key] != null && query[key] !== '') p.set(key, String(query[key]))
    }
    const qs = p.toString()
    return apiFetch(`/api/organizations/${seg(id)}/activity/export${qs ? `?${qs}` : ''}`).then(async (r) => {
      if (!r.ok) return EJ(r)
      const header = r.headers.get('Content-Disposition') || ''
      const match = /filename="([^"]+)"/i.exec(header)
      return { blob: await r.blob(), filename: match ? match[1] : '' }
    })
  },
  organizationNow: (orgId) => apiFetch(`/api/organizations/${seg(orgId)}/now`).then(EJ),
  // 다른 PC 의 사람을 초대하는 링크(D780) - `{reach: 'ready' | 'sign_in' | 'off' | 'connecting' | 'unavailable', links}` · 만들기(원문 `url` 은 이 답에만 한 번 있다) · 취소
  teamInviteLinks: (id) => apiFetch(`/api/organizations/${seg(id)}/invite-links`).then(EJ),
  createTeamInviteLink: (id, access_role = 'editor') => POST(`/api/organizations/${seg(id)}/invite-links`, { access_role }),
  cancelTeamInviteLink: (id, inviteId) => apiFetch(`/api/organizations/${seg(id)}/invite-links/${seg(inviteId)}`, { method: 'DELETE' }).then(JE),
  // 내가 들어간 남의 팀(D780) - 목록 · 초대 미리 보기(링크를 쓰지 않는다) · 들어가기 · 다시 로그인 · 나가기. 그 팀의 방은 `joinedApi(id)` 가 부른다
  joined: () => apiFetch('/api/joined').then(J),
  peekInvite: (link, signal) => POST('/api/joined/peek', { link }, signal),
  joinTeam: (link) => POST('/api/joined', { link }),
  signInToTeam: (id) => POST(`/api/joined/${seg(id)}/sign-in`, {}),
  leaveTeam: (id) => apiFetch(`/api/joined/${seg(id)}`, { method: 'DELETE' }).then(JE),
  // Inbox — 위임과 승인은 서버의 공통 require_human 정책을 지난다.
  inboxReports: () => apiFetch('/api/inbox/reports?limit=200').then(J),
  unreadReports: () => apiFetch('/api/inbox/reports?state=unread&limit=1').then(J),
  decideQuestion: ({ id, revision }, answer) => apiFetch(`/api/inbox/reports/${seg(id)}/${answer ? 'answer' : 'dismiss'}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'If-Match': `"${revision}"` }, body: JSON.stringify(answer),
  }).then(J),
  // 한 이의 보고 모두 - 위의 목록에는 보낸 이마다 마지막 하나만 선다(D900). `sender` 는 줄의 `sender.id` 다
  senderReports: (sender) => apiFetch('/api/inbox/reports?' + new URLSearchParams({ sender })).then(J),
  inboxReport: (id) => apiFetch(`/api/inbox/reports/${seg(id)}`).then(J),
  reportState: (id, state, options = null) => POST(
    `/api/inbox/reports/${seg(id)}/state`,
    options?.ifState ? { state, if_state: options.ifState } : { state },
  ),
  reportNote: (id, text) => POST(`/api/inbox/reports/${seg(id)}/notes`, { text }),
  delegationPreview: (id, suggestion) => apiFetch(`/api/inbox/reports/${seg(id)}/delegation-preview?suggestion=${suggestion}`).then(J),
  delegateReport: (id, suggestion, expectedRequestId) => POST(`/api/inbox/reports/${seg(id)}/delegate`, { suggestion, expected_request_id: expectedRequestId }),
  inboxOverdue: () => apiFetch('/api/inbox/overdue').then(J),
  personalAgents: () => apiFetch('/api/personal-agents').then(J),
  // Agents 탭의 Personal agents 구역 - 읽기 전용 개요(이름 · 서비스 · 연결 상태 · 권한 상한 · 마지막 보고). 열쇠 · 담당 업무 · 폴더 경로는 오지 않는다
  assistantWork: (filter = {}) => apiFetch('/api/assistant-work?' + new URLSearchParams(filter)).then(J),
  personalAgentsOverview: () => apiFetch('/api/personal-agents?view=overview').then(J),
  // 지우기(하네스 에이전트 상세의 Remove - 연결도 철회한다). 서버의 `require_human` 이다(D634)
  removePersonalAgent: (id) => apiFetch(`/api/personal-agents/${seg(id)}`, { method: 'DELETE' }).then(J),
  // Agent Hub 의 Personal agents 구역과 How to connect 창 - 연결 문서와 열쇠 상태를 읽는다(열쇠 상태는 발급 · 회전 시각뿐 - 원문도 해시도 오지 않는다).
  // 만들기 · 열쇠 발급 · 회전은 사람(브라우저 세션 또는 승인 정책 Off 의 토큰)의 일이고 열쇠 원문은 발급 · 회전의 응답에 한 번만 온다 - 화면은 상태에 담아 그 창에서만 보이고 저장하지 않는다.
  // `putConnection` 은 문서를 통째로 바꾼다 - 기존 연결은 저장 직전에 다시 읽은 문서에서 바꿀 칸만 고친다(Connection keys의 Terminal 스위치도 같다).
  connections: () => apiFetch('/api/connections').then(J),
  connection: (id) => apiFetch(`/api/connections/${seg(id)}`).then(J),
  putConnection: (id, body) => PUT(`/api/connections/${seg(id)}`, body),
  putConnectionPaMode: (id, body) => PUT(`/api/connections/${seg(id)}/pa-mode`, body),
  putConnectionPermissionTier: (id, body) => PUT(`/api/connections/${seg(id)}/permission-tier`, body),
  putConnectionIdentity: (id, body) => PUT(`/api/connections/${seg(id)}/identity`, body),
  connectionActivity: (id, limit = 40) => apiFetch(`/api/connections/${seg(id)}/activity?limit=${Number(limit) || 40}`).then(J),
  connectionKey: (id) => apiFetch(`/api/connections/${seg(id)}/key`).then(J),
  issueConnectionKey: (id) => POST(`/api/connections/${seg(id)}/key`, {}),
  // 연결 철회(되살리지 못한다 - 그 id 는 다시 쓰지 못한다). 하네스 에이전트 상세의 Remove 가 등록이 없는 연결에 쓴다(D634)
  revokeConnection: (id) => POST(`/api/connections/${seg(id)}/revoke`, {}),
  rotateConnectionKey: (id) => POST(`/api/connections/${seg(id)}/key/rotate`, {}),
  inboxTasks: () => apiFetch('/api/tasks?limit=200').then(J),
  // 승인을 기다리는 팀 실행 요청만(D472) - 같은 `requested` 상태의 다른 Task 가 200건 상한을 채워도 요청이 밀려나지 않는다
  requestedRunRequests: () => apiFetch('/api/tasks?status=requested&source=run_request&limit=200').then(J),
  // 시작 전 Task(최근 50건) - 개수(`total`)와 시작 승인을 기다리는 Task 의 차례를 같은 응답에서 읽는다(앱 어디서나 뜨는 승인 창).
  // 3초마다 온전한 Task 문서(지시 · 맥락이 건마다 32K 자까지)를 받으므로 작게 둔다 - 기다릴 수 있는 수가 연결마다 시작 승인 5 · 실행 요청 3 으로 묶여 있다(D551 · D472)
  requestedTasks: () => apiFetch('/api/tasks?status=requested&limit=50').then(J),
  // `options.signal` 로 끊을 수 있다 - 승인 카드가 끝나지 않는 읽기를 시간으로 끊는다
  taskDetail: (id, options) => apiFetch(`/api/tasks/${seg(id)}`, options).then(J),
  // 본문은 `{comment?}` 이고, 승인은 팀 실행 요청(D472)에 한해 `share_result`(끝난 run 의 결과 요약을 그 요청의 에이전트에게 돌려줄지)도 받는다.
  approveTask: (id, body = {}) => POST(`/api/tasks/${seg(id)}/approve`, body),
  rejectTask: (id, body = {}) => POST(`/api/tasks/${seg(id)}/reject`, body),
  stopTask: (id) => POST(`/api/tasks/${seg(id)}/stop`, {}),
  // Tasks 보드(D590) - 맡긴 일의 목록(`kind` · `team` · `project` 거름, facets 와 함께)과 일 하나의 상세. 세 입구(Tasks · Team › Tasks · Inbox)가 같은 ref 로 연다.
  // D597 의 거름(범위 `scope` · 조직 `org` · 묶음 `phase` · `status` · `assignee` · 변경분 `since` · 쪽 `cursor`)도 같은 길로 간다 - 판정은 서버가 한다
  taskBoard: (query = {}) => {
    const p = new URLSearchParams()
    for (const key of ['kind', 'team', 'project', 'limit', 'scope', 'org', 'phase', 'status', 'assignee', 'since', 'cursor']) {
      if (query[key] != null && query[key] !== '') p.set(key, String(query[key]))
    }
    const qs = p.toString()
    return apiFetch(`/api/task-board${qs ? `?${qs}` : ''}`).then(J)
  },
  taskBoardItem: (ref, options) => apiFetch(`/api/task-board/${seg(ref)}`, options).then(J),
  // 위임 Task 의 재시도(TB5, D627) - 브라우저 세션만. `baseRevision` 은 본 줄의 revision(D609 CAS, 없으면 싣지 않는다)
  retryTask: (ref, baseRevision = null) => POST(`/api/task-board/${seg(ref)}/retry`, /^[0-9a-f]{16}$/.test(baseRevision || "") ? { base_revision: baseRevision } : {}),
  // 담당 인계(D609) - 보드의 일을 다른 에이전트에게 넘긴다. 서버가 같은 일을 실은 새 자식 Task 를 만들고 그 시작은 PC 주인의 승인을 기다린다.
  // 답은 `{task, from}` 이고, 새 담당이 종량이면 202 접수증(`status: "needs_cost_approval"` + 같은 둘)이다. `baseRevision` 은 본 줄의 revision(CAS, 없으면 싣지 않는다)
  handOffTask: (ref, agentId, baseRevision = null) => POST(`/api/task-board/${seg(ref)}/assignee`, {
    assignee: { kind: 'agent', id: String(agentId) },
    ...(/^[0-9a-f]{16}$/.test(baseRevision || '') ? { base_revision: baseRevision } : {}),
  }),
  // ── 종량 API 비용 문(Nebula N1b-1) - 쓰기는 모두 브라우저 세션만이다(토큰은 `needs: "session"` 403 → 잠금 해제 흐름). 읽기는 일반 인증이면 된다 ──
  spendPolicy: () => apiFetch('/api/spend/policy').then(J),
  // 쓰지 않는다 - 상한을 낮추면 줄어들 살아 있는 승인(`shrinks`)을 먼저 보인다
  spendPolicyPreview: (body) => POST('/api/spend/policy/preview', body),
  saveSpendPolicy: (body) => PUT('/api/spend/policy', body),
  spendToday: () => apiFetch('/api/spend/today').then(J),
  // `state` open(대기 + 승인) | all | 쉼표로 이은 상태, `scope` 는 task · run · chat_session · nebula_session · node_chat · diagnostic. 응답 {approvals, daily, policy}
  spendApprovals: ({ state = 'open', scope = '', limit = 100 } = {}) =>
    apiFetch('/api/spend/approvals?' + new URLSearchParams({ state, limit: String(limit), ...(scope ? { scope } : {}) })).then(J),
  // 본문 {approved_usd?, share_result?, comment?} - `approved_usd` 는 사람이 정하는 최대 지출(USD)이고 없으면 카드의 제안이다
  approveSpend: (id, body = {}) => POST(`/api/spend/approvals/${seg(id)}/approve`, body),
  // 대기 승인은 거절, 시작 전의 Task 승인은 철회, 대화 예산은 회수 - 같은 라우트다
  rejectSpend: (id, body = {}) => POST(`/api/spend/approvals/${seg(id)}/reject`, body),
  spendAgents: () => apiFetch('/api/spend/agents').then(J),
  /** 에이전트 하나의 과금 - 벤더에게 물어서라도 답한다. 없는 에이전트면 null */
  spendAgent: (agentId) => apiFetch(`/api/spend/agents?agent=${seg(agentId)}`).then(J).then((doc) => doc.agents?.[0] ?? null),
  // `billing` subscription | metered | local | null(지움). 종량이 증명된 에이전트는 선언해도 종량이다 - 쓴 뒤 spendAgents 로 서버가 말하는 것을 다시 읽는다
  declareBilling: (agentId, billing) => PUT(`/api/spend/billing/${seg(agentId)}`, { billing }),
  // 방금 잰 출력 상한을 저장한다(D835) - `probeModel` 의 답이 실은 `measurement.id` 다. 증거 행은 서버가 쥐고 있어 보내지 않는다
  saveMeasuredCap: (measurement) => POST('/api/spend/bounds', { measurement }),
  // ── 하드 스톱 승인(WP17) - 읽기 · 결정 모두 이 PC 주인만이다(능력 표 `host`). 목록은 대기 기록만 준다(기한 · 판이 바뀐 것은 서버가 뺀다).
  // 결정은 브라우저 세션만 받고(토큰 · 연결 열쇠 · tailnet 은 `needs: "session"` 403 → 잠금 해제 흐름) 본문은 읽은 기록의 `binding` 그대로다 ──
  hardStops: {
    list: () => apiFetch('/api/hard-stop-approvals').then(J),
    approve: (id, binding) => POST(`/api/hard-stop-approvals/${seg(id)}/approve`, { binding }),
    reject: (id, binding) => POST(`/api/hard-stop-approvals/${seg(id)}/reject`, { binding }),
  },
  // ── 검증 기준선 승인(Protected Verification Baseline) - 읽기 · 결정 모두 호스트 전용이며 결정은 브라우저 세션만 받는다 ──
  verificationBaselines: {
    list: () => apiFetch('/api/verification-baseline-approvals').then(J),
    approve: (id, binding) => POST(`/api/verification-baseline-approvals/${seg(id)}/approve`, { binding }),
    reject: (id, binding) => POST(`/api/verification-baseline-approvals/${seg(id)}/reject`, { binding }),
  },
  // ── 개인 에이전트 깨우기의 Inbox 카드(D499, WP59) - 읽기는 Settings 와 같은 한 벌(`GET /api/pa-wake`)이고 카드는 그 `alerts` 다(비밀 · 주소 없음).
  // 허락 · 거두기 · 다시 켜기는 이 PC 주인(능력 표 `host`)의 브라우저 세션만이다(D510 원격 owner 세션 포함 - 토큰 · 연결 열쇠 · tailnet 신원은 `needs: "session"` 403 → 잠금 해제 흐름).
  // `host` 는 알림에 온 호스트 이름 그대로(포트가 붙을 수 있다)이고 경로 조각으로 인코딩한다 ──
  wakeAlerts: {
    list: () => apiFetch('/api/pa-wake').then(J),
    allowHost: (connId, host) => POST(`/api/pa-wake/connections/${seg(connId)}/hosts`, { host }),
    dismissHost: (connId, host) => apiFetch(`/api/pa-wake/connections/${seg(connId)}/hosts/${seg(host)}`, { method: 'DELETE' }).then(J),
    resume: (connId) => POST(`/api/pa-wake/connections/${seg(connId)}/webhook/resume`, {}),
  },
  platformAgents: () => apiFetch('/api/platform-agents').then(J).then((d) => d.agents || []),
  // 설정 › Design assistant 의 고정 실행체 목록(D115) — 연결된 후보와 지금의 고정값. 모델 호출 0.
  // `evidence` 를 켜면 계획 카드의 벤치마크 근거(`evidence`, AA 캐시만 읽는다)를 같이 받는다
  platformCandidates: (platform, { evidence = false } = {}) =>
    apiFetch(`/api/platform-agents/${seg(platform)}/candidates${evidence ? '?evidence=1' : ''}`).then(J),
  // Agents 의 Del 카드 · 상세(D198) — 하네스 · 고정 실행체 · 시스템 프롬프트 요약 · 스킬 · 도구 · MCP · 상태 점. 이 응답에는 쓰기 손잡이가 없다(지시문 · 스킬 파일은 아래 문)
  platformProfile: (platform) => apiFetch(`/api/platform-agents/${seg(platform)}/profile`).then(J),
  // Repository 의 Del 묶음(D557) — Del 이 읽는 스킬을 그대로 읽는다. 저장소(`skills`)와 다른 라우트이고 쓰기 손잡이는 없다
  platformSkills: (platform) => apiFetch(`/api/platform-agents/${seg(platform)}/skills`).then(J),
  platformSkill: (platform, name) => apiFetch(`/api/platform-agents/${seg(platform)}/skills/${seg(name)}`).then(J),
  // Del 의 지시문 · 스킬 파일 전문 — {file, text, chars, limit, version, editable, reason}(스킬은 `name` 도). 고치기는 이 PC 의 owner 계정의 브라우저 세션만이고
  // 그 밖에는 `editable: false` 와 까닭이 온다. 쓰기는 `{text, base_version}` - 판이 낡으면 409, 파일 그대로
  delSystemPrompt: (platform) => apiFetch(`/api/platform-agents/${seg(platform)}/system-prompt`).then(J),
  saveDelSystemPrompt: (platform, body) => PUT(`/api/platform-agents/${seg(platform)}/system-prompt`, body),
  delSkillFile: (platform, name) => apiFetch(`/api/platform-agents/${seg(platform)}/skills/${seg(name)}/file`).then(J),
  saveDelSkillFile: (platform, name, body) => PUT(`/api/platform-agents/${seg(platform)}/skills/${seg(name)}/file`, body),
  // Nabla 의 Chat 화면이 쓰던 설계 대화의 손잡이(계획 올리기 · 승인 · 초안 · 되돌리기 · 제안 저장)는 그 화면과 함께 걷었다(D654) - 서버 라우트는 그대로이고
  // 채팅 엔진 위의 Del 은 Inbox 의 Design plan 구역(`engine.designPlans` 와 그 승인 · 거절)이 다룬다
  // ── 팀(Structure JSON) ──
  structures: () => apiFetch('/api/structures').then(J),
  structure: (id) => apiFetch('/api/structures/' + seg(id)).then(J),
  teamReview: (id, period = '7d') => apiFetch('/api/structures/' + seg(id) + '/review?period=' + encodeURIComponent(period)).then(J),
  saveStructure: (s) => POST('/api/structures', s),
  patchTeamAttachment: (id, body) => POST(`/api/structures/${seg(id)}/repository-attachments`, body),
  patchAgentAttachment: (id, body) => POST(`/api/registry/roster/${seg(id)}/repository-attachments`, body),
  deleteStructure: (id) => apiFetch('/api/structures/' + seg(id), { method: 'DELETE' }).then(J),
  validate: (s) => POST('/api/structures/validate', s),
  fork: (id, name) => POST(`/api/structures/${seg(id)}/fork`, { name }),
  // 준비된 팀(D812) — 더하면 보통의 팀과 에이전트가 된다
  readyTeams: () => apiFetch('/api/ready-teams').then(J),
  readyTeam: (id) => apiFetch(`/api/ready-teams/${seg(id)}`).then(J),
  addReadyTeam: (id) => POST(`/api/ready-teams/${seg(id)}/add`),
  // 번들(.nabla.zip) — 구조 + 참조 자산 내보내기/불러오기
  exportStructureUrl: (id) => `/api/structures/${seg(id)}/export`,
  // `confirm` — 번들의 실행 선언(새 모델·노드의 권한 상향)을 그대로 들인다. 없으면 서버는 꺼진 채 들인다(2차 감사 V2-S-5).
  importStructure: (file, { onConflict = 'fork', dryRun = false, confirm = false, baseVersions = null, replaceAgentDefaults = false } = {}) => {
    const fd = new FormData()
    fd.append('file', file)
    if (baseVersions) fd.append('base_versions', JSON.stringify(baseVersions))
    return apiFetch(`/api/structures/import?on_conflict=${onConflict}&dry_run=${dryRun}&confirm=${!!confirm}&replace_agent_defaults=${!!replaceAgentDefaults}`,
      { method: 'POST', body: fd }).then(J)
  },

  // ── 모델 카탈로그 (registry/models.json) ──
  models: () => apiFetch('/api/registry/models').then(J),
  saveModel: (entry) => POST('/api/registry/models', entry),
  // 종량 API 는 비용 창이 먼저다 - `press` 는 엔트리가 아니라 누름이라 `_spend` 칸으로 실어 보낸다:
  // `{context_window?}`(창 계산만 - 보내지 않는다) 또는 `{confirm: true, reservation_usd_milli, context_window?}`(사람이 Run test 를 누른 한 번 - 돈이 나간다)
  probeModel: (entry, press = null) => POST('/api/registry/models/probe', press ? { ...entry, _spend: press } : entry),
  // 모델 카탈로그(하네스 × 제공 끝점 × 모델) — 조합 평면 보기와 사용자 끝점 등록. 등록은 키 **이름**만 받고 값은 어디서도 받지 않는다.
  modelCatalog: () => apiFetch('/api/registry/model-catalog').then(J),
  registerEndpoint: (body) => POST('/api/registry/model-catalog/endpoints', body),
  deleteEndpoint: (id) => apiFetch('/api/registry/model-catalog/endpoints/' + seg(id), { method: 'DELETE' }).then(J),

  // ── 설정 · API 키 — 응답에 키 값은 없다(configured/masked/source 만). `/api/settings/api-keys` 쓰기는 아래 OS 키링 갈래(`store: keyring`)만 부른다 ──
  // chat_defaults 는 웹과 CLI 가 공유하는 단일 출처(D77). GET 은 저장된 설정에 `usage_poll_forced`(env NABLA_USAGE_POLL 이 정한
  // 사용량 폴링 — 없으면 null, S19)를 덧붙인다. PUT 은 모르는 키를 버린다 — 사용량 폴링 토글은 `{usage_poll: bool}` 만 보낸다.
  settings: readSettings,
  saveSettings: (patch) => PUT('/api/settings', patch),
  // 응답 {keys, env_path, file_mode_enforced} — 마지막은 그 OS 가 파일 권한 600 을 실제로 강제하는가(S19, 옛 서버는 없다 = 거짓)
  apiKeys: () => apiFetch('/api/settings/api-keys').then(J),
  // Settings › Connections — 키 하나를 OS 키링에 넣거나(값) 끊는다(빈 값). 넣기는 브라우저 세션만이고 응답에 값은 없다(`store: keyring` 갈래)
  saveSecureKey: (name, value) => PUT('/api/settings/api-keys', { keys: { [name]: value }, store: 'keyring' }),
  removeSecureKey: (name) => PUT('/api/settings/api-keys', { keys: { [name]: '' }, store: 'keyring' }),
  // 개인 에이전트 끊기(Settings › Connections · Agent Hub 의 MCP 봇 창) — 열쇠만 거둔다(연결 문서는 남아 새 열쇠로 다시 잇는다). 연결 철회(`/revoke`)는 되살릴 수 없어
  // 끊기에 쓰지 않는다 - 확인 창을 거치는 하네스 에이전트의 Remove 만 등록이 없는 연결에 쓴다(`revokeConnection`, D634)
  revokeConnectionKey: (id) => apiFetch(`/api/connections/${seg(id)}/key`, { method: 'DELETE' }).then(J),
  // Settings › Connections › Remote MCP — 원격 MCP 의 OAuth 비상 단추 둘. 둘 다 이 PC 주인의 브라우저 세션만 받는다(`require_session`, 능력 표 host).
  // 일괄 철회는 grant · 코드 · 대기 동의를 무효로 하고 OAuth 는 켜 둔다({revoked: true}). 끄기는 OAuth 상태를 비워 등록까지 지운다({enabled: false})
  revokeAllMcpOAuth: () => POST('/api/mcp-oauth/revoke-all', {}),
  disableMcpOAuth: () => POST('/api/mcp-oauth/disable', {}),
  // 사용량의 추가 계정 — {accounts: [{id, vendor, path, label}], vendors: [{id, name}]}. 저장은 목록 통째(서버가 검증하고 400 이면
  // 아무것도 안 쓴다). 기본 계정(이 기계의 CLI 로그인)은 목록에 없다 — 늘 보인다
  usageAccounts: () => apiFetch('/api/settings/usage-accounts').then(J),
  saveUsageAccounts: (accounts) => PUT('/api/settings/usage-accounts', { accounts }),
  memoryEmbeddings: () => apiFetch('/api/settings/memory-embeddings').then(J),
  saveMemoryEmbeddings: (body) => PUT('/api/settings/memory-embeddings', body),

  // ── 에이전트 로스터(D94) — Del 이 등록·관리하고 Nabla 가 노드에 놓는다 ──
  prompts: () => apiFetch('/api/registry/prompts').then(J).then((d) => d.prompts ?? []),   // 역할 md 목록(S10)
  refreshAgentModels: (id) => POST(`/api/registry/roster/${seg(id)}/models`, {}),   // 모델 목록 새로 고침(S10)
  roster: () => apiFetch('/api/registry/roster').then(J),
  // 소유자 보기는 브라우저 세션만 받는다 - 토큰 · tailnet · 계정 세션의 403 은 예상된 답이라 J 를 지나지 않고 에이전트 보기로 물러난다.
  // J 는 `needs: "session"` 403 에 로그인 덮개를 연다(이 읽기는 탭을 바꿀 때마다 돌아 탭마다 "Sign in to Nabla" 가 떴다).
  profiles: (audience = 'owner') =>
    apiFetch(`/api/registry/profiles?audience=${seg(audience)}`)
      .then((r) => (audience === 'owner' && r.status === 403 ? apiFetch('/api/registry/profiles?audience=agent') : r))
      .then(J),
  rosterAgent: (id) => apiFetch('/api/registry/roster/' + seg(id)).then(J),   // 한 편(파생 칸 포함) — 저장 직전에 다시 읽는다
  saveRosterAgent: (doc) => POST('/api/registry/roster', doc),
  // 에이전트의 시스템 프롬프트(soul) — {agent_id, editable, reason, file, text, limit, version}. 저장은 그 에이전트 자기 파일에만 간다(copy-on-write).
  // `base_version` 은 읽은 판이고 그사이 바뀌었으면 409, 빈 글은 지우기다
  agentSystemPrompt: (id) => apiFetch(`/api/registry/roster/${seg(id)}/system-prompt`).then(J),
  agentPromptRemoval: (id) => apiFetch(`/api/registry/roster/${seg(id)}/system-prompt?for_removal=true`).then(J),
  saveAgentSystemPrompt: (id, { text, base_version }) => PUT(`/api/registry/roster/${seg(id)}/system-prompt`, { text, base_version }),
  agentPictures: () => apiFetch('/api/registry/agent-pictures').then(J),
  saveAgentPicture: (id, picture) => PUT(`/api/registry/roster/${seg(id)}/picture`, { picture }),
  // 그 에이전트의 CLI 가 스스로 읽는 지시 파일(D692) — {agent_id, name, family, files: [{label, path, exists, bytes, text, truncated, sharedWith, skippedFor,
  // ignored, when, error}], notShown: [{path, count, exact}], isolation, note}. 읽기만 있다
  agentInstructions: (id) => apiFetch(`/api/registry/roster/${seg(id)}/instructions`).then(J),
  agentSettings: (id) => apiFetch(`/api/registry/roster/${seg(id)}/settings`).then(J),
  deleteRosterAgent: (id, opts = null) => {
    const params = new URLSearchParams()
    if (opts?.keepInstructions) params.set('keep_instructions', 'true')
    if (opts?.checkDependents) {
      params.set('check_dependents', 'true')
      for (const ref of opts.skipRefs || []) params.append('skip_ref', ref)
    }
    const qs = params.toString()
    return apiFetch('/api/registry/roster/' + seg(id) + (qs ? `?${qs}` : ''), { method: 'DELETE' }).then(J)
  },
  // Studio 가 지은 편(schema 2)을 지우는 문(D195) — 정의 · 페르소나 · 바인딩을 같이 치운다. 판(`revision`)이 낡으면 409. 로스터 문은 이 편을 거절한다
  deleteAgentSpec: (id, baseRevision) => apiFetch('/api/registry/agent-specs/' + seg(id)
    + (Number.isInteger(baseRevision) ? `?base_revision=${baseRevision}` : ''), { method: 'DELETE' }).then(J),
  // Setup 띠(S12) — Node · git · dsh · 로그인 1 이상. 모델 호출 0. 응답 {node: {ok, version, path}, git: {ok, version, path}, dsh: {ok, path, install},
  // logins: {ok, count, agents}, checked_at} — `git` 은 S19 부터(옛 서버는 없다). 설치본은 서버가 먼저 저장된 PATH 를 다시 읽어(셸이 켜는
  // 스위치 NABLA_PATH_REFRESH) 앱을 켠 채 깐 node · git 도 본다 — 상주는 다시 읽지 않는다
  setup: () => apiFetch('/api/registry/setup').then(J),
  // 자동 등록(D110) — 찾은 것 중 로스터에 없는 것을 manifest 만으로 들인다. 사람 없이 도는 길이라 확인을 보내지 않는다.
  // 부르는 자리는 둘뿐 — Agents 진입(앱 수명당 한 번)과 Setup 띠의 Rescan(사람이 누를 때, S19). 기동 때 저절로 돌지 않는다.
  // ⚠️ 모델을 부르지 않는다(과금 0). 응답 {added: [manifest], skipped: [{id,status}], errors: [{id,error}], disabled_models: [id]}
  adoptAllAgents: () => POST('/api/registry/roster/adopt-all', {}),
  // M1 — 로스터 에이전트 한 편을 실제로 한 번 불러 headless argv·스트리밍·재개 방식을 잰다.
  // ⚠️ 성공하면 모델을 한 번 부른다(과금). 응답 {ok, seconds, answer, headless, stream, resume, warnings[]}
  probeAgent: (id) => POST(`/api/registry/roster/${seg(id)}/probe`, {}),
  // 에이전트의 Nostr 신원(D589, backend/nostr_identity_api.py) — `kind` 는 'roster' | 'platform'. 한 줄 읽기는 신원이 없으면 서버가 그 자리에서 만든다(키링이
  // 없으면 `unavailable`). 목록은 만들지 않는다. 쓰기는 브라우저 세션만이고, 백업 · 되살리기는 이 PC 의 브라우저만 받는다. 비밀 열쇠(nsec)는 어느 답에도 없다
  agentIdentities: () => apiFetch('/api/agent-identities').then(J),
  agentIdentity: (kind, id) => apiFetch(`/api/agent-identities/${seg(kind)}/${seg(id)}`).then(J),
  createAgentIdentity: (kind, id) => POST(`/api/agent-identities/${seg(kind)}/${seg(id)}`, {}),
  createMissingAgentIdentities: () => POST('/api/agent-identities/create-missing', {}),
  rotateAgentIdentity: (kind, id, confirm) => POST(`/api/agent-identities/${seg(kind)}/${seg(id)}/rotate`, { confirm }),
  backupAgentIdentity: (kind, id, passphrase, logN) => POST(`/api/agent-identities/${seg(kind)}/${seg(id)}/export`, { passphrase, log_n: logN }),
  backupAllAgentIdentities: (passphrase, logN) => POST('/api/agent-identities/export', { passphrase, log_n: logN }),
  restoreAgentIdentities: (body) => POST('/api/agent-identities/restore', body),
  relinkAgentIdentity: (kind, id) => POST(`/api/agent-identities/${seg(kind)}/${seg(id)}/relink`, {}),
  adoptAgentIdentity: (kind, id) => POST(`/api/agent-identities/${seg(kind)}/${seg(id)}/adopt`, {}),
  deleteAgentIdentity: (kind, id, confirm) =>
    apiFetch(`/api/agent-identities/${seg(kind)}/${seg(id)}?confirm=${encodeURIComponent(confirm)}`, { method: 'DELETE' }).then(J),
  // 하네스가 들고 있는 MCP 서버 · 플러그인(에이전트 상세 `MCP & plugins`) — 읽기는 서버를 띄우지 않고, 연결 확인은 띄운다
  agentInventory: (id) => apiFetch(`/api/registry/roster/${seg(id)}/inventory`).then(J),
  checkAgentInventory: (id) => POST(`/api/registry/roster/${seg(id)}/inventory/check`, {}),
  // D693 - 줄 하나를 그 CLI 자기 설정에서 켜고 끈다(`kind` 는 servers · plugins). 새로 읽은 인벤토리가 돌아온다
  setAgentInventoryItem: (id, kind, name, enabled) => PUT(`/api/registry/roster/${seg(id)}/inventory/${kind}/${seg(name)}`, { enabled }),
  // 앱 안 로그인 터미널(D474) — 공식 고정 명령을 PTY 세션으로 열고 세션 정보를 돌려준다. 본문은 창 크기만 읽는다. 화면은 WS 로만 간다.
  loginAgent: (id, size = {}) => POST(`/api/registry/roster/${seg(id)}/login`, size),
  // 앱 안 Sign out — 그 등록의 공식 로그아웃 하위 명령을 서버가 한 번 돌린다(본문 없음, 브라우저 세션만). 상태의 `logout_available` 이 참일 때만 부른다
  logoutAgent: (id) => POST(`/api/registry/roster/${seg(id)}/logout`, {}),
  // 설치 · 갱신 창(D519) — 카탈로그 행의 공식 고정 문장을 PTY 세션으로 실행한다. 사람이 창에서 Enter 를 누른 뒤에만 부른다. 본문은 action · 창 크기뿐이다
  setupAgent: (harnessId, action, size = {}) => POST(`/api/agent-catalog/${seg(harnessId)}/setup`, { action, ...size }),
  // 깔린 판(`--version`)과 설치 · 갱신 문장(`offer`) — 창이 Enter 전에 문장을 보이고, 끝난 뒤 판을 다시 읽는다
  agentVersion: (harnessId) => apiFetch(`/api/agent-catalog/${seg(harnessId)}/version`).then(J),
  // 설치·로그인·키 상태 — {installed, path, logged_in, key: needed|present|missing, last_probe}
  // `fresh` 는 로그인 흐름의 폴링만 쓴다 — 서버의 auth_probe 캐시를 바닥(10초) 너머에서 다시 잰다(S7)
  // `opened` 는 사람이 화면을 열거나 창으로 돌아와서 한 읽기다 - 서버가 로그아웃된 CLI 를 다시 자주 확인한다(D864)
  agentStatus: (id, fresh = false, { cachedOnly = false, opened = false } = {}) =>
    apiFetch(`/api/registry/roster/${seg(id)}/status${cachedOnly ? `?cached_only=1${opened ? '&opened=1' : ''}` : fresh ? '?fresh=1' : opened ? '?opened=1' : ''}`).then(J),
  // 에이전트 상태 묶음 읽기(D927, 최대 200개) - `fresh` 는 단건 라우트(`agentStatus`)만 쓴다
  agentStatuses: (ids, { cachedOnly = false, opened = false } = {}) => {
    const params = new URLSearchParams({ ids: (ids || []).join(',') })
    if (cachedOnly) params.set('cached_only', '1')
    if (opened) params.set('opened', '1')
    return apiFetch(`/api/registry/roster/statuses?${params}`).then(J)
  },

  // Studio 카드 계약(NablaStudioSkill)과 기존 편집기는 같은 버전의 파일을 읽는다.
  studioSkills: {
    list: (q = '') => apiFetch('/api/studio/skills?' + new URLSearchParams({ q })).then(J),
    get: (id) => apiFetch(`/api/studio/skills/${seg(id)}`).then(J),
    create: (body) => POST('/api/studio/skills', body),
    update: (id, body) => PUT(`/api/studio/skills/${seg(id)}`, body),
    publish: (id, baseVersion) => POST(`/api/studio/skills/${seg(id)}/publish`, { baseVersion }),
    unpublish: (id, baseVersion) => POST(`/api/studio/skills/${seg(id)}/unpublish`, { baseVersion }),
    delete: (id, baseVersion) => apiFetch(`/api/studio/skills/${seg(id)}?baseVersion=${seg(baseVersion)}`, { method: 'DELETE' }).then(J),
  },
  studioTools: {
    list: (q = '') => apiFetch('/api/studio/tools?' + new URLSearchParams({ q })).then(J),
    get: (id) => apiFetch(`/api/studio/tools/${seg(id)}`).then(J),
    create: (body) => POST('/api/studio/tools', body),
    update: (id, body) => PUT(`/api/studio/tools/${seg(id)}`, body),
    publish: (id, baseVersion) => POST(`/api/studio/tools/${seg(id)}/publish`, { baseVersion }),
    unpublish: (id, baseVersion) => POST(`/api/studio/tools/${seg(id)}/unpublish`, { baseVersion }),
    delete: (id, baseVersion) => apiFetch(`/api/studio/tools/${seg(id)}?baseVersion=${seg(baseVersion)}`, { method: 'DELETE' }).then(J),
    // 저장한 도구를 부르기 · 저장하지 않은 정의를 한 번 돌려 보기(D768 - 본문은 정의의 칸과 `arguments` 다)
    call: (id, args, baseVersion) => POST(`/api/studio/tools/${seg(id)}/call`, { arguments: args, baseVersion }),
    try: (body, signal) => POST('/api/studio/tools/try', body, signal),
  },
  // 특화 에이전트에 도구 · MCP 서버 붙이기와 떼기(D769) - `kind` 는 tool | mcp. 스킬은 patchAgentAttachment 가 붙인다
  equipAgent: (kind, id, agentId, attached) => POST('/api/studio/attachments', { kind, id, agentId, attached }),
  // ── 스킬 저장소(D157) — `registry/skills/*.md` 가 정본인 도서관. 붙이기는 여기 없다: 에이전트는 saveRosterAgent 의
  // `harness.skills`, 노드는 팀 저장이 붙인다. 목록 응답 {skills: [요약], tags: [전체 꼬리표]} · 상세는 요약 + 글 · 칸 · Used by.
  // 쓰기 body 는 {content}(파일 글) 또는 {fields}(폼의 칸 — 글은 서버가 짓는다) 하나다.
  skills: ({ q = '', tag = '' } = {}) =>
    apiFetch('/api/skills?' + new URLSearchParams({ activity: 'true', ...(q ? { q } : {}), ...(tag ? { tag } : {}) })).then(J),
  skill: (name) => apiFetch('/api/skills/' + seg(name)).then(J),
  // 쓰지 않고 판정만 — 편집기의 초안 표시와 폼 ↔ Markdown 바꾸기. 응답은 상세 모양에서 Used by 를 뺀 것
  previewSkill: (body) => POST('/api/skills/preview', body),
  evals: () => apiFetch('/api/evals').then(J),
  repositoryBundles: () => apiFetch('/api/repository-bundles').then(J),
  repositoryBundle: (name) => apiFetch('/api/repository-bundles/' + seg(name)).then(J),
  previewRepositoryBundle: (body) => POST('/api/repository-bundles/preview', body),
  saveRepositoryBundle: (name, content) => apiFetch('/api/repository-bundles' + (name ? '/' + seg(name) : ''),
    { method: name ? 'PUT' : 'POST', headers: { 'Content-Type': 'application/json' }, body: content }).then(J),
  installRepositoryBundle: (name, body) => POST(`/api/repository-bundles/${seg(name)}/install`, body),
  enableRepositoryBundle: (name, body) => PUT(`/api/repository-bundles/${seg(name)}/enabled`, body),
  uninstallRepositoryBundle: (name, row) => apiFetch(`/api/repository-bundles/${seg(name)}/installation?base_version=${row.base_version}&installation_version=${row.installation_version}`, { method: 'DELETE' }).then(J),
  deleteRepositoryBundle: (name, base) => apiFetch(`/api/repository-bundles/${seg(name)}?base_version=${base}`, { method: 'DELETE' }).then(J),
  downloadRepositoryBundle: (name, base) => apiFetch(`/api/repository-bundles/${seg(name)}/export?base_version=${base}`, { method: 'POST' }).then(async (r) => { if (!r.ok) return J(r); return r.blob() }),
  importRepositoryBundle: (file, options = {}) => {
    const body = new FormData(); body.append('file', file)
    for (const [key, value] of Object.entries(options)) if (value != null) body.append(key, String(value))
    return apiFetch('/api/repository-bundles/import', { method: 'POST', body }).then(J)
  },
  eval: (id) => apiFetch('/api/evals/' + seg(id)).then(J),
  previewEval: (body) => POST('/api/evals/preview', body),
  createEval: (body) => POST('/api/evals', body),
  updateEval: (id, body) => PUT('/api/evals/' + seg(id), body),
  deleteEval: (id, baseVersion) => apiFetch('/api/evals/' + seg(id) + '?base_version=' + baseVersion, { method: 'DELETE' }).then(J),
  // 평가를 돌리는 시험(D806) - 지금 시작하면 무엇과 무엇을 견주는가(아무것도 시작하지 않는다) · 그 평가로 치른 시험들 · 시험 한 장. 시작은 대화의 카드가 한다(`engine.startTest`)
  planEval: (body) => POST('/api/evals/plan', body),
  evalRuns: (id) => apiFetch('/api/evals/' + seg(id) + '/runs').then(J),
  evalRun: (id) => apiFetch('/api/eval-runs/' + seg(id)).then(J),
  // 그 시험이 바꾸자고 한 설정을 에이전트에 옮긴다 - 같은 하네스면 그 에이전트를 바꾸고, 다르면 그 하네스에 새 에이전트를 만든다
  applyEvalRun: (id) => POST('/api/eval-runs/' + seg(id) + '/use', {}),
  createSkill: (body) => POST('/api/skills', body),
  updateSkill: (name, body) => PUT('/api/skills/' + seg(name), body),
  deleteSkill: (name) => apiFetch('/api/skills/' + seg(name), { method: 'DELETE' }).then(J),
  // 파일 · 폴더 가져오기 — files [{path, content}](md 만 글을 싣는다). dry_run 은 아무것도 안 쓰고 항목마다 판정을 준다.
  // `confirm: true` 는 키 · 개인 경로처럼 보이는 줄이 있다는 경고를 사람이 본 뒤에만 보낸다(needs_confirm)
  importSkills: (files, { dryRun = false, confirm = false } = {}) =>
    POST('/api/skills/import', { files, dry_run: dryRun, confirm }),
  skillProposals: ({ status = '' } = {}) =>
    apiFetch('/api/skill-proposals' + (status ? '?' + new URLSearchParams({ status }) : '')).then(J),
  approveSkillProposal: (id, body) => POST('/api/skill-proposals/' + seg(id) + '/approve', body),
  rejectSkillProposal: (id, body) => POST('/api/skill-proposals/' + seg(id) + '/reject', body),

  // ── 등록 자리의 API 키(D105) — 그 런타임이 읽는 파일에 넣는다(dsh 는 ~/.dsh/.env) ──
  credential: (runtime, name) =>
    apiFetch(`/api/registry/credentials?runtime=${seg(runtime)}&name=${seg(name)}`).then(J),
  saveCredential: (runtime, name, value) =>
    POST('/api/registry/credentials', { runtime, name, value }),

  // ── dsh 런타임 에이전트(D96·D103·D104) ──
  // 프로바이더 프리셋별 모델 목록 프록시(S13) — 키는 응답에 없다(서버가 env 에서 읽는다). 모델 호출이 아니라 과금 0
  // 키 env 이름은 보내지 않는다 — 프리셋이 안다(쿼리로 받은 호스트에 .env 의 키를 실어 보내는 길을 두지 않는다, 설계 회차 1). base_url 은 local·custom 만
  providerModels: (id, { base_url, role, verify_key } = {}) => {
    const p = new URLSearchParams()
    if (base_url) p.set('base_url', base_url)
    if (role) p.set('role', role)
    if (verify_key) p.set('verify_key', '1')
    const qs = p.toString()
    return apiFetch(`/api/registry/providers/${seg(id)}/models${qs ? '?' + qs : ''}`).then(J)
  },
  discoverLocalModels: (labsUrl = null) =>
    apiFetch('/api/registry/local-models/discover' + (labsUrl ? '?labs_url=' + seg(labsUrl) : '')).then(J),
  // MCP 서버 목록·추가(S13 — 인스펙터 API 가족의 Tools 픽커). M0 이 걷어낸 MCP 화면과 달리 이 둘만 되살린다(D108: 픽커는 인스펙터 안)
  mcpServers: (signal) => apiFetch('/api/mcp/servers', { signal }).then(J).then((d) => d.servers ?? []),
  // 만들기 전용 - id 가 이미 쓰이고 있으면 409(err.status)이고 아무것도 쓰지 않는다. 이름에서 id 를 짓는 폼은 이쪽을 부른다.
  createMcpServer: (body) => POST('/api/mcp/servers?create=1', body),
  saveMcpServer: (body) => POST('/api/mcp/servers', body),
  // 저장하지 않고 붙어 본다 - 답은 늘 200 이고 `{ ok, error, stage, server_name, seconds, tools }` 다
  probeMcpServer: (body) => POST('/api/mcp/servers/probe', body),
  deleteMcpServer: (id) => apiFetch(`/api/mcp/servers/${seg(id)}`, { method: 'DELETE' }).then(J),
  harnessCatalog: () => apiFetch('/api/registry/harness/catalog').then(J),
  saveHarnessAgent: (spec) => POST('/api/registry/harness', spec),
  harnessPatch: (id) => apiFetch('/api/registry/harness/' + seg(id)).then(J),
  deleteHarnessAgent: (id) => apiFetch('/api/registry/harness/' + seg(id), { method: 'DELETE' }).then(J),
  // 저장된 패치를 실제로 부팅시켜 본다. ⚠️ 모델을 한 번 부르므로 과금이 붙는다.
  verifyHarnessAgent: (id) => POST('/api/registry/harness/verify', { id }),

  // ── Studio 다중 하네스 에이전트 빌더(dsh · hermes · claude · codex · opencode · kimi · grok · gemini · pi · prime-agent) ──
  studioHarnessCatalog: () => apiFetch('/api/registry/studio-harnesses/catalog').then(J),
  saveStudioHarnessAgent: (spec) => POST('/api/registry/studio-harnesses', spec),
  studioHarnessAgent: (id) => apiFetch('/api/registry/studio-harnesses/' + seg(id)).then(J),
  deleteStudioHarnessAgent: (id) => apiFetch('/api/registry/studio-harnesses/' + seg(id), { method: 'DELETE' }).then(J),

  // ── 작업 폴더(Chat 의 폴더 버튼) — 브라우저는 로컬 경로를 못 얻으니 서버가 목록·생성·git init 을 한다 ──
  folders: (path = '', showHidden = false) =>
    apiFetch('/api/folders?' + new URLSearchParams({ ...(path ? { path } : {}), ...(showHidden ? { show_hidden: 'true' } : {}) })).then(J),
  createFolder: (parent, name, gitInit = true) => POST('/api/folders', { parent, name, git_init: gitInit }),
  gitInitFolder: (path) => POST('/api/folders/git-init', { path }),
  recentFolders: () => apiFetch('/api/folders/recent').then(J).then((d) => d.recent ?? []),
  knownProjects: () => apiFetch('/api/folders/projects').then(J).then((d) => d.projects ?? []),

  // ── 터미널 세션(D107) — 에이전트를 살아 있는 유사 터미널에 띄운다 ──
  // ⚠️ 창을 닫으면 **반드시** closeTerminal 을 부른다. 안 부르면 프로세스가 고아로 남는다.
  terminals: (options) => apiFetch('/api/terminals', options?.signal ? { signal: options.signal } : undefined).then(J).then((d) => d.terminals ?? []),
  agentCatalog: (refresh = false) => apiFetch(`/api/agent-catalog${refresh ? '?refresh=1' : ''}`).then(J),
  setCatalogEnabled: (id, distro, enabled) => PUT(`/api/agent-catalog/${seg(id)}/enabled`, { distro, enabled }),
  setCatalogDefault: (agent_id) => PUT('/api/agent-catalog/default', { agent_id }),
  registerAccount: (id, account) => POST(`/api/agent-catalog/${seg(id)}/accounts`, account),
  setAccountEnabled: (id, enabled) => PUT(`/api/agent-catalog/accounts/${seg(id)}/enabled`, { enabled }),
  // 등록된 계정을 **이미 있는 다른 폴더**에 다시 잇는다(자격은 읽지도 옮기지도 않는다). body: { config_dir, existing: true }
  relinkAccount: (id, body) => PUT(`/api/agent-catalog/accounts/${seg(id)}/config_dir`, body),
  // 목록 · Chat · 사용량에 서는 이름만 바꾼다(D884). 답은 다른 계정 라우트처럼 설치 표다
  renameAccount: (id, name) => PUT(`/api/agent-catalog/accounts/${seg(id)}/name`, { name }),
  // 계정 의존성 검사 · 고아 복구 · 명시적 재바인딩(prop-2026-12-08-3)
  accountDependencies: (id) => apiFetch(`/api/account-dependencies/${seg(id)}`).then(J),
  orphanedAccountDependencies: () => apiFetch('/api/account-dependencies/orphans').then(J),
  rebindAccountDependencies: (body) => POST('/api/account-dependencies/rebind', body),
  openTerminal: (body) => POST('/api/terminals', body),
  terminal: (id, screen = false) =>
    apiFetch(`/api/terminals/${seg(id)}${screen ? '?screen=true' : ''}`).then(J),
  closeTerminal: (id) => apiFetch('/api/terminals/' + seg(id), { method: 'DELETE' }).then(J),
  terminalStreamUrl: (id) => {
    const proto = location.protocol === 'https:' ? 'wss' : 'ws'
    return `${proto}://${location.host}/api/terminals/${seg(id)}/stream`
  },

  // ── 에이전트 handoff(agent-handoff 설계) ── 요청은 에이전트(Del 의 도구 · run 의 앱 다리)가 만들고 화면은 읽고 결정만 한다. Approve 는 브라우저 세션만이고(토큰은 403
  // `needs: "session"`) 응답의 `terminal.id` 에 Chat 탭의 터미널 칸이 붙는다(features/terminals). 라우트가 없는 판은 404 로 답하고 화면은 카드를 그리지 않는다.
  // 화면은 Inbox 하나다(D654) - 출처를 가리지 않고 읽는다. 사람이 직접 넘기기와 대화 옆 칸(D604)의 중계는 그 칸과 함께 서버에서도 걷었다(D651 3단계)
  handoffs: {
    // Inbox 의 카드와 Inbox 탭의 수가 읽는다 - run 이 청한 것(D568)과 대화가 청한 것, 새것부터 서버의 상한까지
    list: () => apiFetch('/api/agent-handoffs').then(J),
    // `{ cwd?: string | null, cols?, rows? }` — cwd 는 사람이 카드에서 고른 폴더(null 이면 새 스크래치 폴더)
    approve: (id, body = {}) => POST(`/api/agent-handoffs/${seg(id)}/approve`, body),
    cancel: (id, body = {}) => POST(`/api/agent-handoffs/${seg(id)}/cancel`, body),
  },

  // ── 실행 ──
  createRun: (body) => POST('/api/runs', body),
  stopRun: (id) => POST(`/api/runs/${seg(id)}/stop`, {}),
  recentTeamRuns: async (id) => {
    const query = new URLSearchParams({ structure_id: id, limit: '5', offset: '0' })
    const page = await apiFetch('/api/runs?' + query).then(J)
    return (Array.isArray(page) ? page : page.runs || []).slice(0, 5)
  },
  // 최신순 앞쪽 limit 건의 요약 행 한 장 — Agent Teams 카드가 팀마다 마지막 run 을 고른다(새 라우트 없음, 배열 응답도 받는다)
  recentRuns: async (limit = 200) => {
    const query = new URLSearchParams({ limit: String(limit), offset: '0' })
    const page = await apiFetch('/api/runs?' + query).then(J)
    return Array.isArray(page) ? page : page.runs || []
  },
  runs: async ({ structureId } = {}) => {
    const rows = []
    const seen = new Set()
    let offset = 0
    while (true) {
      const query = new URLSearchParams({ limit: '500', offset: String(offset) })
      if (structureId != null) query.set('structure_id', structureId)
      const page = await apiFetch('/api/runs?' + query).then(J)
      const batch = Array.isArray(page) ? page : page.runs || []
      for (const row of batch) {
        if (!seen.has(row.run_id)) { seen.add(row.run_id); rows.push(row) }
      }
      offset += batch.length
      if (!batch.length || Array.isArray(page) || offset >= (page.total ?? offset)) return rows
    }
  },
  runsSummary: () => apiFetch('/api/runs/summary').then(J),
  deleteRun: (id) => apiFetch('/api/runs/' + seg(id), { method: 'DELETE' }).then(J),
  // `since`(이벤트 번호)를 주면 도는 run 은 그 뒤 이벤트와 `next` 만 준다(감사 S-16). 끝난 run 은 무시하고 run.json 전량.
  run: (id, since = null) => apiFetch('/api/runs/' + seg(id) + (since != null ? `?since=${since}` : '')).then(J),
  rate: (id, rating, comment) => POST(`/api/runs/${seg(id)}/rating`, { rating, comment }),
  resumeRun: (id, requestId = null) => POST(`/api/runs/${seg(id)}/resume`, requestId ? { request_id: requestId } : {}),
  // M2 이벤트 v2 — run 디렉터리의 append-only events.ndjson 을 커서(줄 번호)부터 읽는다.
  runEvents: (id, since = 0) => apiFetch(`/api/runs/${seg(id)}/events?since=${since}`).then(J),
  // 턴의 작업 기록(D588) — 같은 events.ndjson 를 서버가 단계로 접은 것(시각 · 길이 · 생각 출처). 화면은 계산하지 않고 그리기만 한다
  runTrace: (id) => apiFetch(`/api/runs/${seg(id)}/trace`).then(J),
  // 게이트 인계의 전문(V2-F-1) — approval_required 는 앞 2,000자만 싣는다. `#` 인스턴스 노드도 seg 가 %23 으로 싼다.
  gateContext: (id, node, iteration) => apiFetch(`/api/runs/${seg(id)}/gates/${seg(node)}/${seg(iteration)}`).then(J),
  // 그 노드가 쓴 PTY 터미널의 기록(WL1) — 세션이 닫힌 뒤 노드 패널이 화면을 다시 그린다. 닫히기 전에는 빈 목록이다
  nodeTerminals: (id, node) => apiFetch(`/api/runs/${seg(id)}/nodes/${seg(node)}/terminals`).then(J),
  // 지금 도는 run 과 노드별 상태 — 캔버스·Del 카드의 working 표시 원천
  activeRuns: (options) => apiFetch('/api/runs/active', options?.signal ? { signal: options.signal } : undefined).then(J).then((d) => d.runs ?? d),
  // 채팅 엔진에서 지금 도는 차례(위임 Task · 터미널 대화, D659) - 서버가 엔진에 지금 묻는다. `{threads, unchecked}` - unchecked 는 서버가 확인하지 못한 차례의 수
  // (Chat 탭에서 직접 연 대화 등, D659 7). 엔진이 답하지 않으면 503 이고 그것은 빈 목록이 아니다. 켜진 엔진이 그 수를 말하지 않으면 하나로 본다
  activeEngineTurns: () => apiFetch('/api/engine/threads?active=1').then(EJ).then((d) => {
    if (!d || !Array.isArray(d.threads)) throw new Error('The chat engine did not say what is running')
    const unchecked = d.engine === 'off' ? 0 : Number.isInteger(d.unchecked) && d.unchecked >= 0 ? d.unchecked : 1
    return { threads: d.threads, unchecked }
  }),
  // Human 노드(kind: human) · 엣지 게이트 · 에스컬레이션 게이트 승인·반려 — 실행이 waiting 으로 멈춰 있을 때 깨운다. askId 는 답하는 질문의 id 다(approval_required 의 ask_id, D575)
  approveNode: (runId, node, text = '', askId = null, action = null) =>
    POST(`/api/runs/${seg(runId)}/nodes/${seg(node)}/approve`, { text, ...(askId ? { ask_id: askId } : {}), ...(action ? { action } : {}) }),
  rejectNode: (runId, node, text = '', askId = null, action = null) =>
    POST(`/api/runs/${seg(runId)}/nodes/${seg(node)}/reject`, { text, ...(askId ? { ask_id: askId } : {}), ...(action ? { action } : {}) }),
  // 노드 대화(S11) — run 의 노드 하나에 따로 말을 건다. 판정은 서버(typed · resume · context), 도는 headless 는 409(busy).
  // run 이 없는 Build 의 "Ask with this role" 은 노드 하나 run 이다 — `createRun({query, agent: {id, …노드의 칸}, permission?, network?})`(D651 3단계)
  nodeChat: (runId, node, message) =>
    POST(`/api/runs/${seg(runId)}/nodes/${seg(node)}/chat`, { message }),
  // ── 스웜(D765) ── 시작은 따로 없다: 즉석 스웜은 createRun 의 `swarm` 칸이고 저장한 스웜 팀은 여느 팀과 같다. 여기는 읽기와 조작이다.
  // 즉석 스웜에 세울 수 있는 에이전트들 — 지금 일할 수 있나 · 어느 계정에 얼마나 남았나 · 안 고르면 누가 불리나
  swarmWorkers: () => apiFetch('/api/swarm/workers').then(J),
  // 계정 하나가 한꺼번에 돌리는 에이전트의 천장(D850) — null 이면 기본으로 돌아간다. 도는 스웜 모두에 바로 걸린다. 사람만 바꾼다
  setSwarmAccount: (account, atOnce) => PUT(`/api/swarm/accounts/${seg(account)}`, { at_once: atOnce }),
  // 이 일을 지금 시작하면 누가 나누고 누가 무엇으로 도는가 `{agents, specialists, coordinator, models, warnings}` — 시작하지 않는다. 보낼 칸은 `{task, agents, coordinator?, items?, models?}`
  swarmSuggest: (body) => POST('/api/swarm/suggest', body),
  // 이 run 의 스웜 지도들 `{run_id, done, rev, swarms[]}` — 스웜마다의 `live` 가 참일 때만 조작할 수 있다. 앞서 받은 `rev` 를 대면 그 뒤로 바뀐 조각만 온다(D851 - 얹는 것은 lib/swarm.js `layOver`)
  runSwarms: (runId, since = 0) => apiFetch(`/api/runs/${seg(runId)}/swarm${since ? `?since=${since}` : ''}`).then(J),
  // 조각 하나의 전문(과제 · 조건 · 결과 글)
  swarmPiece: (runId, node, item, iteration = null) =>
    apiFetch(`/api/runs/${seg(runId)}/swarm/piece?` + new URLSearchParams({ node, item, ...(iteration ? { iteration: String(iteration) } : {}) })).then(J).then((d) => d.piece),
  // 호출 하나가 받은 글과 낸 답의 전문 `{prompt, output}` — 호출이 많은 run 의 기록은 앞부분만 들고 폴더의 이름(`texts.folder`)을 적는다(D851)
  callTexts: (runId, folder) => apiFetch(`/api/runs/${seg(runId)}/texts/${seg(folder)}`).then(J),
  // 그 호출이 흘린 말 `{stream, done}` — 도는 호출은 `since` 번째 줄부터, 끝난 호출은 전부다
  callStream: (runId, folder, since = 0) => apiFetch(`/api/runs/${seg(runId)}/texts/${seg(folder)}?since=${since}`).then(J),
  // 도는 스웜의 조작 — `{ action: add | scale | cancel | retry | pause | resume | finish, node, items?, max_workers?, item? }`. `max_workers: 'auto'` 는 건 수를 거둔다
  controlSwarm: (runId, body) => POST(`/api/runs/${seg(runId)}/swarm`, body),
  // 노드 하나의 카드 — 어떤 에이전트이고 무슨 스킬 · 도구를 갖췄고 안에서 어떤 하위 에이전트가 도는가. 스웜이 아닌 노드도 읽힌다
  nodeCard: (runId, node) => apiFetch(`/api/runs/${seg(runId)}/nodes/${seg(node)}/card`).then(J),
  // 사건을 모아서 받는다(`{event: 'batch', events: […]}` — 하나뿐이면 그 사건 그대로다)
  streamUrl: (id) => {
    const proto = location.protocol === 'https:' ? 'wss' : 'ws'
    return `${proto}://${location.host}/api/runs/${seg(id)}/stream?batch=1`
  },

  // ── 사용량 — 구독 한도(claude/codex/kimi/grok/antigravity) + Nabla 로컬 집계 ──
  usage: (refresh = false) => apiFetch('/api/usage' + (refresh ? '?refresh=1' : '')).then(J),
  // 서버 캐시만 읽는다 — 프로바이더에 나가지 않는다(사이드바의 자동 읽기). `refresh` 와 같이 보내지 않는다.
  usageCached: () => apiFetch('/api/usage?cached=1').then(J),
  // Usage 화면의 한 벌(D671) — 기간(today · 7d · 30d · 90d)의 토큰 · 턴 · API 비용(호출마다 토큰 × 카탈로그 단가), 갈래(agent · model · team · project), 날짜별 막대.
  // run 원장과 엔진의 턴 보고만 읽는다(프로바이더에 나가지 않는다). `signal` 로 낡은 요청을 끊는다.
  usageSummary: (period = '7d', signal) => apiFetch('/api/usage/summary?' + new URLSearchParams({ period }), { signal }).then(J),

  // ── 채팅 세션 (runs/chat/sessions - 읽기, 불변식 5) ── Nabla 의 Chat 화면은 걷었다(D654). 지금 읽는 쪽은 Inbox · Workspace 의 세션 줄 · 봇 대화 창이다.
  // 대화를 만들고 · 통째 저장하고 · 지우고 · 상대를 바꿀 때 인계하던 손잡이와 주인의 대화를 Nabla network 에 열고 닫던 손잡이는 그 화면과 함께 걷었다.
  // `q` 가 다듬은 뒤 비면 지금과 같은 목록(`GET /api/chat/sessions`), 아니면 대화 검색(`?q=` — 제목 먼저, 줄마다 `match` 칸). 인자 없는 호출은 그대로다.
  chatSessions: ({ q } = {}) => api.chatSearch(q).then((d) => d.sessions),
  // 같은 읽기지만 응답 전체를 준다 — `bodyLimit` 은 본문을 최근 이만큼만 찾았다는 서버의 말(없으면 null)
  chatSearch: (q) => {
    const text = typeof q === 'string' ? q.trim() : ''
    return apiFetch('/api/chat/sessions' + (text ? '?q=' + seg(text) : '')).then(J)
      .then((d) => ({ sessions: Array.isArray(d && d.sessions) ? d.sessions : [], bodyLimit: Number.isFinite(d && d.body_limit) ? d.body_limit : null }))
  },
  chatSession: (id) => apiFetch('/api/chat/sessions/' + seg(id)).then(J),
  // 봇 대화(D587) - 연결이 MCP 로 연 대화의 지시를 승인 · 거절하고, 도는 차례를 멈추거나 대화를 닫는다. 승인은 브라우저 세션만이다(서버가 판정한다)
  approveChatInstruction: (id, requestId, scope = 'message') => POST('/api/chat/sessions/' + seg(id) + '/approve', { request_id: requestId, scope }),
  rejectChatInstruction: (id, requestId) => POST('/api/chat/sessions/' + seg(id) + '/reject', { request_id: requestId }),
  stopOperatedChat: (id, close = false) => POST('/api/chat/sessions/' + seg(id) + '/stop', { close }),
  settleOperatedChat: (id, settled = true, summary = '') => POST('/api/chat/sessions/' + seg(id) + '/settle', { settled: Boolean(settled), ...(summary ? { summary } : {}) }),
  // 사람의 개입(D595) - 메시지 · 돌려주기는 브라우저 세션만이고 넘겨받기는 토큰도 된다. `interrupt` 는 도는 차례를 멈추고 곧바로 보낸다(`Send now`)
  sendOperatedChatMessage: (id, requestId, message, interrupt = false) => POST('/api/chat/sessions/' + seg(id) + '/messages', { request_id: requestId, message, interrupt }),
  takeOverOperatedChat: (id) => POST('/api/chat/sessions/' + seg(id) + '/takeover', {}),
  handBackOperatedChat: (id) => POST('/api/chat/sessions/' + seg(id) + '/release', {}),
  // 두 에이전트 사이 대화(D628) - 봇 대화에 메일을 보낸 연결(`pa:<id>`)과 그 대화의 운영 연결 사이에 오간 메일, 두 방향. 읽기만 한다
  chatNetworkThread: (id, withAddress) => apiFetch('/api/chat/sessions/' + seg(id) + '/network/thread?with=' + encodeURIComponent(withAddress)).then(J),
  // ── 세션 상태 · 미읽음 표지와 worktree/project 롤업 (WP22, D169) ──
  sessionState: () => apiFetch('/api/session-state').then(J),
  // 읽음 표지 - 사람이 그 세션을 봤다(봇 대화 창을 열었다). `unread: true` 는 다시 안 읽음으로 둔다
  markSessionSeen: (key, { unread = false } = {}) => POST('/api/session-state/seen', { key, ...(unread ? { unread: true } : {}) }),

  // ── 기억 (D175 — 개인·과제 기억 목록·검색·삭제) ──
  memoryStatus: () => apiFetch('/api/memory/status').then(J),
  // `place` 는 과제 기억을 가른다 - project(프로젝트의 것) | task(그 밖). `agent` 는 쉼표로 여럿을 받는다(D770)
  memorySearch: ({ q = '', scope = '', place = '', task_id = '', agent = '', tags = '', kind = '', category = '', status = '', mode = '', limit = 50 } = {}) => {
    const p = new URLSearchParams()
    if (q) p.set('q', q)
    if (scope) p.set('scope', scope)
    if (place) p.set('place', place)
    if (task_id) p.set('task_id', task_id)
    if (agent) p.set('agent', agent)
    if (tags) p.set('tags', tags)
    if (kind) p.set('kind', kind)
    if (category) p.set('category', category)
    if (status) p.set('status', status)
    if (mode) p.set('mode', mode)
    if (limit) p.set('limit', String(limit))
    const qs = p.toString()
    return apiFetch('/api/memory/search' + (qs ? '?' + qs : '')).then(J)
  },
  createMemory: (body) => POST('/api/memory', body),
  // 글 고치기 - 읽은 판(`version`)을 함께 보낸다. 그사이 바뀌었으면 409 다. 사람이 고친 기억은 확인한 것이 된다
  replaceMemory: ({ id, version, body }) => POST('/api/memory', { operation: 'replace', id, expected_version: version, body }),
  setMemoryStatus: (id, status) => SEND('PATCH', '/api/memory/' + seg(id), { status }),
  deleteMemory: (id) => apiFetch('/api/memory/' + seg(id), { method: 'DELETE' }).then(J),
  memoryHistory: (id, offset = 0) => apiFetch('/api/memory/' + seg(id) + '/history?limit=50&offset=' + encodeURIComponent(offset)).then(J),
  memoryCoreBlocks: () => apiFetch('/api/memory/core?include_body=true').then(J),
  deleteMemoryCoreBlock: (id) => apiFetch('/api/memory/core/' + seg(id), { method: 'DELETE' }).then(J),
  // 기억 그래프(D716) - 한 항목에서 depth 걸음 안의 이웃과 링크. relations 는 배열이고 서버에는 쉼표로 간다
  memoryGraph: ({ id, depth = 1, relations = [], direction = 'both', includeRetired = false, limit = 50 }) => {
    const p = new URLSearchParams({ id: String(id), depth: String(depth), direction, limit: String(limit) })
    if (relations.length) p.set('relation', relations.join(','))
    if (includeRetired) p.set('include_retired', 'true')
    return apiFetch('/api/memory/graph?' + p.toString()).then(J)
  },
  // 전체 지식 그래프 개요(Obsidian 스타일 그래프 뷰용) — 호출자가 읽을 수 있는 기억 · 링크 · 자동 추출 개념 허브
  memoryGraphOverview: ({ scope = '', place = '', q = '', tags = '', agent = '', includeRetired = false, includeConcepts = true, limit = 240 } = {}) => {
    const p = new URLSearchParams({ limit: String(limit), include_concepts: includeConcepts ? 'true' : 'false' })
    if (scope) p.set('scope', scope)
    if (place) p.set('place', place)
    if (q) p.set('q', q)
    if (tags) p.set('tags', tags)
    if (agent) p.set('agent', agent)
    if (includeRetired) p.set('include_retired', 'true')
    return apiFetch('/api/memory/graph/overview?' + p.toString()).then(J)
  },
  linkMemories: ({ source, target, relation }) => POST('/api/memory/graph/links', { source, target, relation }),
  autoLinkMemory: (source) => POST('/api/memory/graph/links', { source, auto: true }),
  unlinkMemories: (linkId) => apiFetch('/api/memory/graph/links/' + seg(linkId), { method: 'DELETE' }).then(J),
  // 자동 저장(D717) · Curator(D718) 설정과 정제 대기열 - 설정 쓰기는 준 칸만 바꾼다(병합)
  memorySettings: () => apiFetch('/api/settings/memory').then(J),
  saveMemorySettings: (patch) => PUT('/api/settings/memory', patch),
  memoryCaptures: ({ state = '', limit = 20 } = {}) => {
    const p = new URLSearchParams({ limit: String(limit) })
    if (state) p.set('state', state)
    return apiFetch('/api/memory/captures?' + p.toString()).then(J)
  },
  retryMemoryCapture: (id) => apiFetch('/api/memory/captures/' + seg(id) + '/retry', { method: 'POST' }).then(J),

  // ── 팀 기억 (D543, Pro — 조직 · 조직 Workspace 의 기억. 계정 세션이 닿는 기억은 이 라우트들뿐이다) ──
  teamMemoryScopes: () => apiFetch('/api/team-memory/scopes').then(J),
  teamMemorySearch: ({ q = '', scope = '', workspace_id = '', org_id = '', status = '', limit = 50 } = {}) => {
    const p = new URLSearchParams()
    if (q) p.set('q', q)
    if (scope) p.set('scope', scope)
    if (workspace_id) p.set('workspace_id', workspace_id)
    if (org_id) p.set('org_id', org_id)
    if (status) p.set('status', status)
    if (limit) p.set('limit', String(limit))
    const qs = p.toString()
    return apiFetch('/api/team-memory/search' + (qs ? '?' + qs : '')).then(J)
  },
  saveTeamMemory: (body) => POST('/api/team-memory', body),
  // 사람의 상태 바꿈 - `confirmed`(확정) · `retired`(폐기) · `inferred`(폐기한 것을 되살리기, 후보로 돌아온다). 전이는 서버가 판정한다
  setTeamMemoryStatus: (id, status) => apiFetch('/api/team-memory/' + seg(id), { method: 'PATCH', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ status }) }).then(J),
  deleteTeamMemory: (id) => apiFetch('/api/team-memory/' + seg(id), { method: 'DELETE' }).then(J),
  // 잠그기(D785) - 에이전트는 글 대신 `name` 을 보고, 읽으려면 사람에게 청한다. 요청의 답은 `allow`(이 run · 대화만) · `always` · `refuse` · `end`(준 허락 거두기)다
  lockTeamMemory: (id, name) => PUT('/api/team-memory/' + seg(id) + '/lock', { locked: true, name }),
  unlockTeamMemory: (id) => PUT('/api/team-memory/' + seg(id) + '/lock', { locked: false }),
  teamMemoryRequests: () => apiFetch('/api/team-memory/access/requests').then(J),
  answerTeamMemoryRequest: (id, decision) => POST('/api/team-memory/access/requests/' + seg(id), { decision }),
  // 한 기억의 옛 판들 - temporal 계층이 꺼진 설치는 409 와 까닭 한 문장이다. `limit` 은 서버 상한(50)까지
  teamMemoryHistory: (id, offset = 0, limit = 50) => apiFetch('/api/team-memory/' + seg(id) + '/history?limit=' + encodeURIComponent(limit) + '&offset=' + encodeURIComponent(offset)).then(J),

  // 현재 조직·팀 스페이스의 읽기 전용 요약(기존 신원 진단의 화면용 투영).
  teamSpaceSummary: (signal) => apiFetch('/api/tenancy?view=summary', { signal }).then(J),

  // ── 프로젝트 등록부 · 추가 길 (WP11 · D224) ──
  // 계약은 라우트(backend/projects_api.py)가 정한다. 라우트가 없는 판은 404 로
  // 답하고 화면은 물러난다. 계약이 바뀌면 이 메서드들과 lib/projects.js 를 같은 커밋에서 고친다.
  // `includeHidden` 이면 숨긴 프로젝트(`hidden: true` 줄)도 싣는다 - Workspace 목록 아래의 Hidden projects 가 그것을 다시 보이게 한다
  projects: ({ includeHidden = false } = {}) => apiFetch('/api/projects' + (includeHidden ? '?include_hidden=true' : '')).then(J),
  // 이름 · 기본 브랜치(null = 자동) · GitHub status · 숨기기를 고친다. 서버가 병합한 기록 전체를 돌려준다
  updateProject: (id, changes) => apiFetch('/api/projects/' + seg(id), {
    method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(changes),
  }).then(J),
  // 프로젝트의 worktree - Nabla 가 만든 것과 git 이 아는 바깥 것(`managed: false`). 등록된 클론 자신은 싣지 않는다
  projectWorktrees: (id) => apiFetch('/api/projects/' + seg(id) + '/worktrees').then(J).then((d) => (Array.isArray(d && d.worktrees) ? d.worktrees : [])),
  // 방 하나와 그 세션들, Overview · Activity
  ...projectCalls('/api'),
  // 프로젝트의 사진(D813) `{project_id: {image, chosen}}`. 저장은 `{image}` 나 null(거두기)이고 답의 `picture` 가 그 뒤에 보일 그림이다
  projectPictures: () => apiFetch('/api/projects/pictures').then(J),
  saveProjectPicture: (id, picture) => PUT('/api/projects/' + seg(id) + '/picture', { picture }),
  // 프로젝트를 맡은 개인 에이전트(D813 - backend/project_managers_api.py) - `{manager}`(없으면 null)와 맡긴 프로젝트 전부 `{managers}`
  projectManager: (id) => apiFetch('/api/projects/' + seg(id) + '/manager').then(J),
  noteProjectManager: (id, text) => POST('/api/projects/' + seg(id) + '/manager/notes', { text }),
  removeProjectManager: (id) => apiFetch('/api/projects/' + seg(id) + '/manager', { method: 'DELETE' }).then(J),
  projectManagers: () => apiFetch('/api/project-managers').then(J),
  // Overview 의 Open folder - 이 PC 의 파일 관리자로 첫 클론을 연다(이 PC 의 루프백에서만)
  openProjectFolder: (id) => POST('/api/projects/' + seg(id) + '/open-folder', {}),
  // Nabla 가 만든 worktree 와 그 로컬 브랜치를 지운다(WP21). 잃을 것이 있으면 409 이고 오류의 문장이 서버의 까닭 그대로다. 성공은 `{ removed, branch_deleted, warnings }`
  removeWorktree: (id) => apiFetch('/api/worktrees/' + seg(id), { method: 'DELETE' }).then(J),
  projectSources: ({ deferGithub = false } = {}) => apiFetch('/api/projects/sources' + (deferGithub ? '?defer_github=true' : '')).then(J),
  // 본문은 `source`(local · github · url · new)와 절대 경로 `path`, 그 길의 칸이다(§3.3). 어느 길이든 202 로 일(`job_id`)을 돌려준다
  addProject: (body) => POST('/api/projects', body),
  // 원클릭 관리형 프로젝트(D747 - 계약은 PR #978). 200 의 `{project}` 이고 일이 없다. 같은 `requestId`(소문자 16진 32자)의 다시 보내기는 같은 프로젝트를 돌려준다.
  // `orgId` 를 주면 서버가 그 조직에 바로 배정한다(조직 관리 문을 지난다)
  createManagedProject: (requestId, orgId = '') => POST('/api/projects', { source: 'managed', request_id: requestId, ...(orgId ? { org_id: orgId } : {}) }),
  // 첫 프롬프트로 이름을 제안한다 - 서버는 이름이 아직 `Untitled project`(`managed.name_source: default`)일 때만 바꾸고 병합한 기록을 돌려준다
  suggestProjectName: (id, firstPrompt) => apiFetch('/api/projects/' + seg(id), {
    method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ first_prompt: firstPrompt }),
  }).then(J),
  projectJob: (id, waitMs = 0) => apiFetch('/api/projects/jobs/' + seg(id) + (waitMs ? '?wait_ms=' + waitMs : '')).then(J),
  // 멈추기 — 서버가 멈춘 뒤(또는 이미 끝난) 일을 돌려준다. 등록 쓰기 · GitHub 만들기가 시작됐으면 그 결과를 기다린다
  cancelProjectJob: (id) => apiFetch('/api/projects/jobs/' + seg(id), { method: 'DELETE' }).then(J),
  // 이 PC 의 `gh` 로그인으로 그 계정의 레포를 찾는다(글은 이름 · 설명에서 거른다). `gh` 를 못 쓰면 200 의 `available: false` 와 까닭이다
  githubRepos: (q = '') => apiFetch('/api/projects/github/repositories?' + new URLSearchParams({ q: String(q ?? '').trim() })).then(J),

  // ── 채팅 엔진(D648 · D651) — Nabla 화면의 주인 API(포크 저장소의 계약 `docs/nabla/interface.md` 5절). 엔진의 웹 · 서버 출처는 `status()` 가 실행 중에 알려 주고
  // 빌드에 굽지 않는다. `embed()` 는 브라우저 세션만 받고 한 번 쓰는 주소 `{url}` 를 준다 - Chat 의 네이티브 런타임이 처음과 끊긴 뒤에 그 `#token=` 으로
  // 로그인한다(features/chat/runtimeHost.js, D685 M3).
  // `setAgent` 는 `require_human` 이고 본문은 `{enabled}` 이거나 `{localModel}` · `{tools}` 하나이거나, 다른 계정이나 회사로 옮기는
  // `{baseAgent, model?, effort?, permissionCeiling?, runtimeModeCeiling?}` 다(D848). `createAgent`(특화 에이전트 만들기)는 계약 5절의 표에 없는 길이라 본문 꼴은
  // `backend/chat_engine.py` 의 `create_agent` 가 정한다. 오류 본문은 FastAPI 의 `{detail}` 이거나 계약 4절의 `{error: {code, message, hint}}` 다 - 둘 다 읽는다 ──
  engine: {
    status: () => apiFetch('/api/engine/status').then(EJ),
    embed: () => apiFetch('/api/engine/embed', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }).then(EJ),
    agents: () => apiFetch('/api/engine/agents').then(EJ),
    // TUI · Workspace 의 New session 이 고를 상대(D651 · D669) - `{targets: [{id, kind, name, driver, available, refusal, …}]}`. 엔진에서 돌 수 없는 줄은 까닭과 함께다
    targets: () => apiFetch('/api/engine/targets').then(EJ),
    // Chat 에 쓸 엔진(D672) - Agent Hub 의 엔진마다 `Use in Chat` 과 엔진이 알린 상태, 그 스위치와 Power 비춤(사람 확인 문)
    engines: () => apiFetch('/api/engine/engines').then(EJ),
    setEngine: (id, enabled) => apiFetch(`/api/engine/engines/${seg(id)}`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ enabled }) }).then(EJ),
    setKeepAwake: (enabled) => apiFetch('/api/engine/keep-awake', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ enabled }) }).then(EJ),
    setAgent: (id, body) => apiFetch(`/api/engine/agents/${seg(id)}`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then(EJ),
    decideCapability: (decision) => POST('/api/engine/capability-suggestions', decision),
    // 카드에 실린 전문 도구(`use_blender`)가 이 PC 에 있는가(D843) - `{tools: [{id, here, get}]}`. 표에 없는 것은 빠진다
    expertTools: (ids) => apiFetch(`/api/engine/expert-tools?${new URLSearchParams(ids.map((id) => ['id', id]))}`).then(EJ),
    createAgent: (body) => apiFetch('/api/engine/agents', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then(EJ),
    // 엔진 위 Del 의 계획(D650 · D652) - 승인을 기다리는 계획 `{plans: [{threadId, revision, planHash, plan, …}]}` 과 Inbox 카드의 승인 · 거절(사람 확인 문).
    // 본문은 사람이 본 계획의 `{revision, planHash}` 다(옛 승인과 같은 바인딩). 이 길은 Del 의 라우터가 낸다 - Del 이 없는 판에는 404 다
    designPlans: () => apiFetch('/api/engine/design/plans').then(EJ),
    approveDesignPlan: (threadId, { revision, planHash }) => apiFetch(`/api/engine/design/plans/${seg(threadId)}/approve`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ revision, planHash }) }).then(EJ),
    rejectDesignPlan: (threadId, { revision, planHash }) => apiFetch(`/api/engine/design/plans/${seg(threadId)}/reject`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ revision, planHash }) }).then(EJ),
    // 엔진의 Del 이 고친 저장(D657) - 아직 되돌리지 않은 것 `{changes: [{threadId, revision, kind, targetId, name, planTitle, savedAt, undoable, problem}]}` 과 Inbox 의
    // Undo(사람 확인 문, 본문은 그 줄의 `{revision}`). 고치기 전의 사본으로 되돌리고, 그 뒤 다시 고친 대상은 409 로 거절한다. Del 이 없는 판에는 404 다
    designChanges: () => apiFetch('/api/engine/design/changes').then(EJ),
    undoDesignChange: (threadId, { revision }) => apiFetch(`/api/engine/design/changes/${seg(threadId)}/undo`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ revision }) }).then(EJ),
    // Nabla 가 만든 엔진 스레드(위임 Task · 터미널 대화)에서 사람의 답을 기다리는 요청(D651 3단계 - 설계 §4.8) - `{requests: [{threadId, requestId, kind, title, detail,
    // answer, caller, agent, …}], watching}`(Inbox 의 엔진 줄). 답은 `{decision: accept | decline}` - 넓히는 답(accept)은 사람 확인 문이고 연결이
    // 맡긴 Task 의 스레드면 브라우저 세션만이다(D551). 엔진 화면에서 먼저 답했으면 409 `request_not_pending` 이다. 요청 id 는 `:` · `%` 를 품을 수 있어 조각으로 부호화한다
    requests: () => apiFetch('/api/engine/requests').then(EJ),
    answerRequest: (threadId, requestId, body) => apiFetch(`/api/engine/threads/${seg(threadId)}/requests/${seg(requestId)}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then(EJ),
    // 답을 받지 못한 계획 · 질문 카드(D912) - 목록과 Inbox 에서 내리기(이 PC 의 사람 세션만)
    openCards: () => apiFetch('/api/engine/open-cards').then(EJ),
    dismissOpenCard: (itemId) => apiFetch('/api/engine/open-cards/dismiss', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ itemId }) }).then(EJ),
    // 엔진에 허락할 팀과 상한(D656) - `{connection, teams: [{id, name, allowed, saved}], max_permission, workspace_roots: [{name, path}]}`. 쓰기 둘은
    // `require_human` 이고 같은 꼴로 답한다. 엔진이 준비되지 않은 판(연결이 없다)은 409 `engine_not_configured` 다
    teams: () => apiFetch('/api/engine/teams').then(EJ),
    setTeam: (id, allowed) => apiFetch(`/api/engine/teams/${seg(id)}`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ allowed }) }).then(EJ),
    setTeamLimits: (body) => apiFetch('/api/engine/team-limits', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then(EJ),
    // 대화의 카드에서 시작하는 스웜(D808) - 그 카드의 스웜이 어디까지 왔는가 `{run}`, 시작하기 전이면 `{run: null, git, permission}`. 시작은 브라우저 세션만이고, 같은 카드로 이미
    // 시작했으면 새로 띄우지 않고 그 run 을 돌려준다. 멈춤 · 이어 하기는 여느 run 과 같다(`stopRun` · `resumeRun`)
    swarm: (thread, item) => apiFetch('/api/engine/swarms?' + new URLSearchParams({ thread, item })).then(EJ),
    startSwarm: (body) => apiFetch('/api/engine/swarms', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then(EJ),
    // 프로젝트가 스스로 시작하는 것과 사람의 답(D890) - `{folder, agents, things}`. 답은 이 PC 의 브라우저 세션만이고 `keys` 는 화면에 보인 것 모두다. `trust: null` 은 답을 지운다
    folderTrust: (folder) => apiFetch('/api/engine/folder-trust', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ folder }) }).then(EJ),
    answerFolderTrust: (folder, keys, trust) => apiFetch('/api/engine/folder-trust', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ folder, keys, trust }) }).then(EJ),
    // 시험 카드의 Start(D806) - 답은 `startSwarm` 과 같고, 어디까지 왔는지는 `swarm` 이 채점표(`run.test`)와 함께 답한다
    startTest: (body) => apiFetch('/api/engine/tests', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then(EJ),
    // 데스크톱 앱(관리 모드, D659)의 다시 열기 - `{repair: true}` 는 `nabla engine setup` 처럼 사람이 끈 엔진 연결 · 거둔 열쇠를 다시 열고 감독에게 다시 시도를 청한다
    // (Chat 탭의 `Turn the chat engine back on`). `{repair: false}` 는 아무것도 다시 열지 않고 다시 시도만 청한다(`failed` 칸의 Retry). 브라우저 세션만이고 이 PC 의
    // 루프백만이다. 답은 `{ok, repaired, changed, restarted}`
    setup: ({ repair = true, signal } = {}) => apiFetch('/api/engine/setup', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ repair: repair === true }), signal }).then(EJ),
  },

  // ── 구조화 인수인계 · 원클릭 재개 패키지 · 체크포인트 · 침묵 감지 (Persistent Agent v2 Phase 4) ──
  // 같은 주인의 믿는 에이전트(D741) - Settings › Agent access 의 두 스위치. 켜기는 이 PC 의 브라우저 세션만이다(토큰 · 계정 세션은 403)
  agentTrust: {
    get: () => apiFetch('/api/agent-trust').then(J),
    put: (body) => PUT('/api/agent-trust', body),
  },
  // 연결 하나가 Nabla network 에서 보내고 받은 메시지(D741) - Agent Hub 의 에이전트 활동이 한 줄씩 그린다(lib/agentMessages.js). 읽기만 한다
  networkActivity: (connectionId, limit = 20) =>
    apiFetch(`/api/network/activity?${new URLSearchParams({ connection: connectionId, limit: String(limit) })}`).then(J),
  structuredHandoffs: {
    list: (params = {}) => {
      const qs = new URLSearchParams(Object.entries(params).filter(([, v]) => v != null && v !== '')).toString()
      return apiFetch('/api/handoffs' + (qs ? '?' + qs : '')).then(J)
    },
    pack: (params = {}) => {
      const qs = new URLSearchParams(Object.entries(params).filter(([, v]) => v != null && v !== '')).toString()
      return apiFetch('/api/handoffs/pack' + (qs ? '?' + qs : '')).then(J)
    },
    submit: (body) => POST('/api/handoffs', body),
    decide: (id, body) => POST(`/api/handoffs/${seg(id)}/decide`, body),
    silence: () => apiFetch('/api/handoffs/silence').then(J),
    setSilenceConfig: (body) => PUT('/api/handoffs/silence/config', body),
    dismissSilence: (ref) => POST(`/api/handoffs/silence/${seg(ref)}/dismiss`, {}),
    checkpoints: (ref) => apiFetch(`/api/handoffs/checkpoints/${seg(ref)}`).then(J),
    addCheckpoint: (ref, body) => POST(`/api/handoffs/checkpoints/${seg(ref)}`, body),
  },

  // ── Apps (agent-apps-gallery PRD §7) ──
  // 라우트 이름과 문은 PRD §7 이고 응답 모양은 MK1 이 낸 것을 따른다: 읽기는 `{ apps }` · `{ agents }`(에이전트마다 닿는가 · 상태 · 기록의 `revision`),
  // 쓰기는 비밀 없는 기록 문서(`revision` 이 든 원문)를 돌려주므로 화면은 쓴 뒤 `agents()` 를 다시 읽어 상태를 얻는다(features/marketplace/useApps.js).
  // 값(키 · 비밀 머리 · 비밀 env)은 본문으로만 가고 응답에는 돌아오지 않는다 — 어떤 메서드도 값을 URL 쿼리에 싣지 않는다.
  // 요청 · 승인 · 거절 · 키 · 끊기는 MK3 의 라우트다. 그 라우트가 없는 판은 404 로 답하고 화면은 물러난다.
  apps: {
    catalog: () => apiFetch('/api/apps/catalog').then(J),
    directory: () => apiFetch('/api/apps/directory').then(J),
    agents: () => apiFetch('/api/apps/agents').then(J),
    // `{ app, agents: [id…], scopes?, custom? }` - 여럿에 더하기(대기 요청과 승인이 한 동작이다). 켜는 일이라 브라우저 세션만 받는다
    add: (body) => POST('/api/apps/connections', body),
    // `{ enabled?, scopes?, base_revision }` - 켜기 · 범위는 세션, 끄기는 `require_human`. `base_revision` 이 낡으면 409
    patchConnection: (agent, app, body) => apiFetch(`/api/apps/agents/${seg(agent)}/connections/${seg(app)}`, {
      method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then(J),
    removeConnection: (agent, app, baseRevision) => apiFetch(`/api/apps/agents/${seg(agent)}/connections/${seg(app)}`
      + (Number.isInteger(baseRevision) ? `?base_revision=${baseRevision}` : ''), { method: 'DELETE' }).then(J),
    // initialize + tools/list 만 부른다 - `{ ok, tool_count, error }`
    testConnection: (agent, app) => POST(`/api/apps/agents/${seg(agent)}/connections/${seg(app)}/test`, {}),
    restore: (agent, baseRevision) => POST(`/api/apps/agents/${seg(agent)}/restore`, { base_revision: baseRevision }),
    requests: () => apiFetch('/api/apps/requests').then(J),
    approveRequest: (id) => POST(`/api/apps/requests/${seg(id)}/approve`, {}),
    denyRequest: (id, body = {}) => POST(`/api/apps/requests/${seg(id)}/deny`, body),
    setKey: (agent, app, body) => POST(`/api/apps/agents/${seg(agent)}/connections/${seg(app)}/key`, body),
    // 사람이 Installed · 앱 상세에서 누른 `Sign in` - 요청 만들기와 승인이 한 동작이고 응답은 승인과 같다(`{ request, sign_in }`)
    signIn: (agent, app) => POST(`/api/apps/agents/${seg(agent)}/connections/${seg(app)}/sign-in`, {}),
    disconnect: (agent, app) => POST(`/api/apps/agents/${seg(agent)}/connections/${seg(app)}/disconnect`, {}),
    // 에이전트 자기 설정에 앱을 넣고 빼는 공식 길(`backend/native_apps_api.py`) - 읽기는 보기 문서, 쓰기는 `{ view }` 또는 공식 대화형 명령을 띄운 터미널 세션 `{ terminal }` 이다.
    // 이 라우트가 없는 판은 404 로 답하고 화면은 다리만의 목록으로 물러난다(useNativeApps). 로그인 본문의 창 크기는 로그인 터미널(`loginAgent`)과 같은 칸이다
    native: {
      view: (agent) => apiFetch(`/api/apps/native/${seg(agent)}`).then(J),
      add: (agent, app, options = {}) => POST(`/api/apps/native/${seg(agent)}/${seg(app)}`, { options }),
      remove: (agent, app) => apiFetch(`/api/apps/native/${seg(agent)}/${seg(app)}`, { method: 'DELETE' }).then(J),
      signIn: (agent, app, size = {}) => POST(`/api/apps/native/${seg(agent)}/${seg(app)}/sign-in`, size),
      check: (agent) => POST(`/api/apps/native/${seg(agent)}/check`, {}),
    },
  },
}

// Connect 로그아웃이 시작되는 순간 - Computers · Account · 계정 메뉴 어디서 부르든 보내기 전에 알린다. Computers 가 닫혀 있어도
// 그 앞에 떠난 연결 · 코드 교환의 늦은 답이 로그아웃 뒤에 Open in Chat 을 켜지 못한다(D684)
const connectSignOutListeners = new Set()
export function onConnectSignOut(listener) {
  connectSignOutListeners.add(listener)
  return () => connectSignOutListeners.delete(listener)
}

// ── Nabla Connect — remote device-to-device hosting, pairing, approvals & PeerLinks ──
// 승인을 기다리는 창은 처음 받은 번호로만 이어 간다. 옛 서버는 이 칸을 무시한다.
function connectionAttempt(options) {
  if (options?.waitId != null) return { wait_id: options.waitId }
  return options?.manual ? { manual_connect: true } : {}
}

export const connectApi = {
  getStatus: () => apiFetch('/api/connect/status').then(J),
  updateSettings: (patch) => PUT('/api/connect/settings', patch),
  // 이 컴퓨터와 주인의 AI 앱(D870) - `notice` 는 알림을 띄울지 묻는 되풀이다. 연결, 기본 선택, 앱 제거는 이 컴퓨터 앞의 사람이 누른 것만 받는다
  pcHome: ({ notice = false } = {}) => apiFetch(`/api/connect/pc-home${notice ? '?notice=1' : ''}`).then(JE),
  usePcHome: () => POST('/api/connect/pc-home', {}),
  makePcHomeMain: () => PUT('/api/connect/pc-home/main', {}),
  removePcHomeApp: (id) => apiFetch(`/api/connect/pc-home/apps/${seg(id)}`, { method: 'DELETE' }).then(JE),
  closePcHomeNotice: (kind) => PUT('/api/connect/pc-home/notice', { kind }),
  revokePcHome: () => apiFetch('/api/connect/pc-home', { method: 'DELETE' }).then(JE),
  pendingAssistantAccess: () => apiFetch('/api/connect/assistant-access').then(J),
  chooseAssistantAccess: (body) => PUT('/api/connect/assistant-access', body),
  pcHomeCallers: () => apiFetch('/api/connect/pc-home/callers').then(J),
  updatePcHomeCaller: (callerId, body) => PUT(`/api/connect/pc-home/callers/${seg(callerId)}`, body),
  pcHomeCallerActivity: (callerId, limit = 40) => apiFetch(`/api/connect/pc-home/callers/${seg(callerId)}/activity?limit=${Number(limit) || 40}`).then(J),
  updatePcHomeWorkspaces: (body) => PUT('/api/connect/pc-home/workspaces', body),
  startAuth: (body = {}, options) => POST('/api/connect/auth/start', body && body.relay_url ? { relay_url: body.relay_url } : {}, options?.signal),
  pollAuth: (loginId, options) => POST('/api/connect/auth/poll', { login_id: loginId }, options?.signal),
  loginSharedSecret: ({ relay_url, shared_secret } = {}) =>
    POST('/api/connect/auth/shared-secret', { ...(relay_url ? { relay_url } : {}), shared_secret }),
  logout: () => {
    for (const listener of [...connectSignOutListeners]) listener()
    return POST('/api/connect/auth/logout', {})
  },
  listDevices: () => apiFetch('/api/connect/devices').then(J),
  deleteDevice: (deviceId) => apiFetch(`/api/connect/devices/${seg(deviceId)}`, { method: 'DELETE' }).then(JE),
  pairDevice: (deviceId) => POST(`/api/connect/devices/${seg(deviceId)}/connect`, { requested_role: 'pair' }),
  resumeDevice: (deviceId) => POST(`/api/connect/devices/${seg(deviceId)}/connect`, { requested_role: 'resume' }),
  connectDevice: (deviceId, options) => POST(`/api/connect/devices/${seg(deviceId)}/connect`, connectionAttempt(options), options?.signal),
  disconnectDevice: (deviceId) => POST(`/api/connect/devices/${seg(deviceId)}/disconnect`, {}),
  listApprovals: () => apiFetch('/api/connect/approvals').then(J),
  approveRequest: (approvalId) => POST(`/api/connect/approvals/${seg(approvalId)}/approve`, {}),
  denyRequest: (approvalId) => POST(`/api/connect/approvals/${seg(approvalId)}/deny`, {}),
  listClients: () => apiFetch('/api/connect/clients').then(J),
  revokeClient: (clientJkt) => apiFetch(`/api/connect/clients/${seg(clientJkt)}`, { method: 'DELETE' }).then(JE),
  createPairingCode: (options) => POST('/api/connect/pairing-codes', {}, options?.signal),
  getPairingCode: (codeId) => apiFetch(`/api/connect/pairing-codes/${seg(codeId)}`).then(J),
  cancelPairingCode: (codeId) => apiFetch(`/api/connect/pairing-codes/${seg(codeId)}`, { method: 'DELETE', keepalive: true }).then(JE),   // 페이지가 닫히는 중에도 보낸다
  redeemPairingCode: (code, options) => POST('/api/connect/pairing-codes/redeem', { code }, options?.signal),
  createPairingLink: (body = {}) => POST('/api/connect/pairing-link', body),
  createDirectPairing: () => POST('/api/connect/direct-pairing/create', {}),
  redeemDirectPairing: (pairingCode, options) => POST('/api/connect/direct-pairing/redeem', { pairing_code: pairingCode }, options?.signal),
  listPeerLinks: () => apiFetch('/api/connect/peer-links').then(J),
  enablePeerLink: (deviceId, options) => POST('/api/connect/peer-links', { device_id: deviceId, ...connectionAttempt(options) }),
  disablePeerLink: (environmentId) => apiFetch(`/api/connect/peer-links/${seg(environmentId)}`, { method: 'DELETE' }).then(JE),
}

api.connect = connectApi
