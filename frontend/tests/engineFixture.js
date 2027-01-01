// 채팅 엔진(D648) 스펙의 공용 가짜 - 스펙 파일이 아니다(testMatch 는 *.spec.js 만 본다). Nabla 의 엔진 라우트(포크 계약 `docs/nabla/interface.md` 5절의 꼴)를
// page.route 로 답하고, Chat 탭의 네이티브 런타임(`@nabla-engine/web/native`, D685 M3)은 가짜(tests/fakes/nativeRuntime.jsx)로 바꾼다. 실제 엔진 · 연결 열쇠 ·
// 모델 호출은 없다. 부른 횟수와 본문을 돌려주는 `calls` 에 남긴다.
import { expect } from '@playwright/test'

export const ENGINE_WEB = 'http://127.0.0.1:47733'
export const ENGINE_SERVER = 'http://127.0.0.1:47773'

/** `GET /api/engine/status` 의 답 - 구성됨 · 닿음이 기본이다 */
export const engineStatus = (extra = {}) => ({ configured: true, webOrigin: ENGINE_WEB, serverOrigin: ENGINE_SERVER, reachable: true, version: '0.0.0-test', ...extra })

/** 데스크톱 앱의 엔진 기록 파일(가짜 경로 - 화면이 그대로 보인다) */
export const ENGINE_LOG = 'C:\\Users\\someone\\AppData\\Local\\Nabla Test\\data\\logs\\engine.log'

/**
 * 데스크톱 앱(관리 모드, D659)의 상태 - 감독의 `managed` 칸이 선다(서버 `chat_engine._managed_status` 의 꼴). 출처는 감독의 엔진 하나이고 돌 때만 있다.
 * `refused` 는 구성되지 않음이고 그 문장이 `problems` 다. 그 밖은 구성됨이고 `running` 만 닿는다. `top` 은 위 칸을 덮는다(준비 문제가 있는 `running` 따위)
 */
export const managedStatus = (state = 'starting', managed = {}, top = {}) => {
  const running = state === 'running'
  return {
    configured: state !== 'refused', webOrigin: running ? ENGINE_WEB : null, serverOrigin: running ? ENGINE_WEB : null, reachable: running,
    version: running ? '0.0.0-test' : null, problems: state === 'refused' ? [managed.message || 'The chat engine is turned off on this computer'] : [],
    managed: { state, code: null, message: null, hint: null, version: '0.0.0-test', log: ENGINE_LOG, ...managed }, ...top,
  }
}

/** Chat 칸의 런타임이 섰다(`runtime-chat` 의 `data-view`) - 런타임 안의 화면을 재는 스펙은 이것 뒤에 연다 */
export async function engineViewsReady(page) {
  await expect(page.getByTestId('runtime-chat')).toHaveAttribute('data-view', 'ready', { timeout: 15_000 })
}

/** 런타임의 `/nabla/*` 페이지가 그린 Nabla 의 보기(Inbox · Tasks) */
export const engineSurface = (page, view) => page.getByTestId(`fake-runtime-${view}`)

/** 런타임 손잡이가 맡은 일(`openAgent` · `openThread` · `openView` · `projectCreated` · `openProject` · `connectPair` · `connectUnpair` · `signIn`) - 이름이 없으면 모두 */
export const runtimeCalls = (page, name) => page.evaluate((n) => window.__fakeRuntime?.calls(n) ?? [], name)

/** 런타임 사이드바의 Inbox · Tasks 줄(또는 스레드, `null`)을 누른 것과 같다 */
export const runtimeGo = (page, view) => page.evaluate((v) => window.__fakeRuntime.go(v), view)

/** 호스트가 런타임에 주는 값 하나(`theme` · `badges` · `projectSources` · `projects` · `orgs` · `orgMessages` · `titlebar`)의 지금 값 */
export const hostValue = (page, name) => page.evaluate((n) => window.__fakeRuntime?.host()?.[n].current() ?? null, name)

export const runtimeWaits = (page, threadIds) => page.evaluate((ids) => window.__fakeRuntime.wait(ids), threadIds)
/** Inbox · Tasks 줄이 든 런타임의 사이드바가 보인다(`true`) · 접혔다(`false`) */
export const runtimeRows = (page, shown) => page.evaluate((s) => window.__fakeRuntime.rows(s), shown)
/** 런타임의 화면에 그 대화가 떠 있다(`null` 이면 아직 보내지 않은 새 대화) */
export const runtimeShows = (page, threadId) => page.evaluate((id) => window.__fakeRuntime.showChat(id), threadId)

/** 런타임이 Nabla 의 자리 하나를 청한다(호스트의 `openPlace`, 계약 6절 「Open a Nabla place」) */
export const runtimeOpensPlace = (page, place) => page.evaluate((p) => window.__fakeRuntime.host().openPlace(p), place)

/** 런타임 채팅의 입력칸 - Chat 칸의 pane 스펙이 "칸이 다시 마운트되지 않았다(쓰던 글이 그대로다)" 와 키보드 초점을 잰다 */
export const engineDraft = (page) => page.getByTestId('fake-runtime-chat').locator('textarea')

/**
 * 상태 · 한 번 쓰는 주소 · 데스크톱의 다시 열기를 가짜로 답하고 네이티브 런타임을 가짜로 바꾼다.
 *   statuses  상태 읽기마다의 답(마지막 것이 되풀이된다). 수면 그 HTTP 상태의 실패다. 함수면 `(n, calls)` 로 n 번째 읽기의 답을 짓는다(다시 열기 뒤의 답 따위)
 *   embed     n 번째 주소 청에 대한 답 `(n, body) => {status?, json}` - 기본은 `{url: /api/runtime/#token=ticket-<n>}`
 *   embedHold 이 약속이 풀릴 때까지 주소 청의 답을 잡아 둔다(런타임이 아직 로그인하지 못한 판)
 *   setup     n 번째 `POST /api/engine/setup`(D659)에 대한 답 `(n, body) => {status?, json}` - 기본은 감독이 다시 시도를 받은 답이다.
 *             `calls.setups` 에 본문을, `calls.setupAt` 에 마지막 청 때의 상태 읽기 수를 남긴다
 *   runtime   가짜 런타임의 설정(`{ready: 'fail' | 'hold', remembered: true}`) - 페이지가 읽히기 전에 둔다
 *   stood     지난번에 이 브라우저에서 Chat 이 섰다(D783) - 앱이 기억하는 목록으로 Chat 을 먼저 그려 본다
 * 주소 청의 몸은 차례대로 `calls.embedBodies` 에 남는다.
 */
export async function stubEngineChat(page, { statuses = [engineStatus()], embed = null, holdStatus = null, embedHold = null, setup = null,
  runtime = null, stood = false } = {}) {
  const calls = { status: 0, embed: 0, embedBodies: [], setups: [], setupAt: null }
  if (runtime) await page.addInitScript((config) => { window.__FAKE_RUNTIME__ = config }, runtime)
  if (stood) await page.addInitScript(() => { if (!sessionStorage.getItem('stood')) { sessionStorage.setItem('stood', '1'); localStorage.setItem('nabla.chat.stood', '1') } })
  await page.route((url) => url.pathname.endsWith('/src/nabla/native.tsx'),
    (route) => route.fulfill({ contentType: 'text/javascript', body: "export * from '/tests/fakes/nativeRuntime.jsx'" }))
  await page.route((url) => url.pathname === '/api/engine/status', async (route) => {
    const n = (calls.status += 1)
    const body = typeof statuses === 'function' ? statuses(n, calls) : statuses[Math.min(n - 1, statuses.length - 1)]
    if (holdStatus) await holdStatus
    return typeof body === 'number' ? route.fulfill({ status: body, json: { detail: 'Not available in this fixture' } }) : route.fulfill({ json: body })
  })
  await page.route((url) => url.pathname === '/api/engine/setup', (route) => {
    const body = route.request().postDataJSON()
    calls.setups.push(body)
    calls.setupAt = calls.status
    const repair = body?.repair !== false
    const answer = setup ? setup(calls.setups.length, body) : { json: { ok: true, repaired: repair, changed: repair ? ['capability'] : [], restarted: true } }
    return route.fulfill({ status: answer.status || 200, json: answer.json })
  })
  await page.route((url) => url.pathname === '/api/engine/embed', async (route) => {
    const n = (calls.embed += 1)
    const body = route.request().postDataJSON()
    calls.embedBodies.push(body)
    if (embedHold) await embedHold
    const answer = embed ? embed(n, body) : { json: { url: `/api/runtime/#token=ticket-${n}` } }
    return route.fulfill({ status: answer.status || 200, json: answer.json })
  })
  return calls
}

/** 계약 4.1 의 줄 하나 - 특화 에이전트(Claude Code 기반) */
export const engineRow = (agentId, name, extra = {}) => ({
  agentId, instanceId: `nabla-${agentId}`, name, description: '', accentColor: null, baseDriver: 'claudeAgent', homePath: null,
  model: null, allowedModels: [], effort: null, runtimeModeCeiling: 'approval-required', delegatable: false, enabled: false,
  builtIn: false, revision: 1, refusal: null, ...extra,
})

/**
 * `GET /api/engine/agents` · `PUT /api/engine/agents/{id}` · `POST /api/engine/agents` 를 메모리 목록으로 답한다. PUT 은 그 줄의 칸을 바꾸고 revision 을 올린다.
 * 만들기는 `created` 의 줄을 목록에 더하고 그 줄을 201 로 돌려준다 - 서버처럼 Use in chat 이 켜진 채다. `failPut` 이 수면 PUT 이 그 상태로 실패하고(계약 4절의 `{error}` 꼴),
 * 함수(`(id, body) => {status, code, message} | null`)면 그 답으로 실패한다.
 */
export async function stubEngineAgents(page, { agents = [], created = null, failPut = null } = {}) {
  const state = { agents: agents.map((a) => ({ ...a })), puts: [], posts: [], reads: 0 }
  await page.route((url) => url.pathname === '/api/engine/agents' || url.pathname.startsWith('/api/engine/agents/'), (route) => {
    const request = route.request()
    const method = request.method()
    const id = decodeURIComponent(new URL(request.url()).pathname.replace(/^\/api\/engine\/agents\/?/, ''))
    if (!id && method === 'GET') {
      state.reads += 1
      return route.fulfill({ json: { revision: `r${state.reads}`, agents: state.agents } })
    }
    if (!id && method === 'POST') {
      const body = request.postDataJSON()
      state.posts.push(body)
      const row = engineRow(created?.agentId || 'new_agent', body.name, { ...(created || {}), enabled: true, delegatable: Boolean(body.delegatable) })
      state.agents.push(row)
      return route.fulfill({ status: 201, json: row })
    }
    if (id && method === 'PUT') {
      const body = request.postDataJSON()
      state.puts.push({ id, body })
      const refused = typeof failPut === 'function' ? failPut(id, body) : failPut && { status: failPut, code: 'refused', message: 'This setting was refused in the fixture' }
      if (refused) return route.fulfill({ status: refused.status, json: { error: { code: refused.code, message: refused.message } } })
      const row = state.agents.find((a) => a.agentId === id)
      if (!row) return route.fulfill({ status: 404, json: { error: { code: 'not_found', message: 'Agent not found' } } })
      Object.assign(row, body, body.baseAgent ? { baseAgentId: body.baseAgent } : {}, { revision: row.revision + 1 })
      // 서버처럼 Use in chat 을 켜면 `disabled` 거절이 걷히고 그 줄은 엔진의 Agent 선택기에 선다
      if (body.enabled === true && row.refusal?.code === 'disabled') {
        row.refusal = null
        if (row.eligibility) row.eligibility = { ...row.eligibility, inChat: true, reasons: [] }
      }
      return route.fulfill({ json: row })
    }
    return route.fulfill({ status: 404, json: { detail: 'not stubbed' } })
  })
  return state
}

/** `GET /api/engine/teams` 의 답 - 엔진에 허락할 팀과 엔진 연결의 상한(D656) */
export const engineTeamsView = ({ teams = [], maxPermission = 'plan', roots = [] } = {}) => ({
  connection: 'chat-engine', teams: teams.map((row) => ({ allowed: false, saved: true, ...row })), max_permission: maxPermission, workspace_roots: roots,
})

/**
 * `GET /api/engine/teams` · `PUT /api/engine/teams/{id}` · `PUT /api/engine/team-limits` 를 메모리 목록으로 답한다(D656). 쓰기는 서버처럼 목록과 같은 꼴로 답한다.
 * `failPut` 이 수면 쓰기가 그 상태로 실패한다(계약 4절의 `{error}` 꼴과 FastAPI 의 `detail`). 읽은 횟수와 쓰기의 본문을 돌려주는 `state` 에 남긴다.
 */
export async function stubEngineTeams(page, { view = engineTeamsView(), failPut = null } = {}) {
  const state = { view: JSON.parse(JSON.stringify(view)), reads: 0, puts: [] }
  await page.route((url) => url.pathname === '/api/engine/teams' || url.pathname.startsWith('/api/engine/teams/')
    || url.pathname === '/api/engine/team-limits', (route) => {
    const request = route.request()
    const { pathname } = new URL(request.url())
    if (request.method() === 'GET' && pathname === '/api/engine/teams') {
      state.reads += 1
      return route.fulfill({ json: state.view })
    }
    if (request.method() !== 'PUT') return route.fulfill({ status: 404, json: { detail: 'not stubbed' } })
    const body = request.postDataJSON()
    const id = pathname.startsWith('/api/engine/teams/') ? decodeURIComponent(pathname.slice('/api/engine/teams/'.length)) : null
    state.puts.push(id ? { id, body } : { limits: body })
    if (failPut) {
      const message = 'This change was refused in the fixture'
      return route.fulfill({ status: failPut, json: { error: { code: 'refused', message }, detail: message } })
    }
    if (id) {
      const row = state.view.teams.find((s) => s.id === id)
      if (!row) return route.fulfill({ status: 404, json: { error: { code: 'not_found', message: 'Nabla has no saved team with this id' }, detail: 'Nabla has no saved team with this id' } })
      row.allowed = body.allowed
    } else {
      state.view.max_permission = body.max_permission
    }
    return route.fulfill({ json: state.view })
  })
  return state
}

/** `GET /api/engine/requests` 의 줄 하나 - Nabla 가 만든 엔진 스레드에서 사람의 답을 기다리는 요청(D651 3단계 - 설계 §4.8). 기본은 위임 Task 스레드의 명령 승인이다 */
export const engineRequest = (requestId, extra = {}) => ({
  threadId: '0d6c2a8e-5b1f-4c3e-9a7d-2f6b8c1e4a90', requestId, runId: 'run:thread:0d6c2a8e-5b1f-4c3e-9a7d-2f6b8c1e4a90:ordinal:1',
  kind: 'command', title: 'Run a command', detail: 'npm test', createdAt: '2026-11-17T01:00:00Z', answer: 'approve',
  caller: { kind: 'task', key: `task_${'a'.repeat(32)}`, label: 'Fix the login redirect' },
  agent: { name: 'Code reviewer', agentId: 'code_reviewer', rosterAgent: 'code_reviewer' }, acceptNeedsSession: true, ...extra,
})

/**
 * 기다리는 엔진 요청과 그 답을 메모리로 답한다(D651 3단계) - `GET /api/engine/requests` · `POST /api/engine/threads/{thread}/requests/{request}`.
 *   requests  서버 줄 그대로(`engineRequest`) - `state.requests` 를 바꾸면 다음 읽기(공용 3초 주기)가 본다
 *   answer    답 하나의 응답 `({thread, request, body}) => {status?, json}`(약속이어도 된다) - 기본은 서버처럼 그 줄을 걷고(`forget_request`) `{requestId, status: 'answered'}`
 * 답은 `state.answers` 에 `{thread, request, path, body}` 로 남는다(`path` 는 부호화된 그대로의 경로다 - 요청 id 의 `:` 는 `%3A`).
 */
export async function stubEngineRequests(page, { requests = [], answer = null } = {}) {
  const state = { requests: requests.map((row) => ({ ...row })), reads: 0, answers: [] }
  await page.route((url) => url.pathname === '/api/engine/requests', (route) => {
    state.reads += 1
    return route.fulfill({ json: { requests: state.requests, watching: true } })
  })
  await page.route((url) => /^\/api\/engine\/threads\/[^/]+\/requests\/[^/]+$/.test(url.pathname), async (route) => {
    const path = new URL(route.request().url()).pathname
    const [, , , , thread, , request] = path.split('/').map((part, i) => (i === 4 || i === 6 ? decodeURIComponent(part) : part))
    const body = route.request().postDataJSON()
    state.answers.push({ thread, request, path, body })
    const forget = () => { state.requests = state.requests.filter((row) => !(row.threadId === thread && row.requestId === request)) }
    if (answer) {
      const out = await answer({ thread, request, body, forget })
      return route.fulfill({ status: out.status || 200, json: out.json })
    }
    forget()
    return route.fulfill({ json: { requestId: request, status: 'answered' } })
  })
  return state
}
