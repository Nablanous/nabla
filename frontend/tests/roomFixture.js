// Workspace 의 방(D766) 스펙이 함께 쓰는 가짜 서버 - `/api/*` 를 route 하나가 지어낸다. 실제 백엔드 · 엔진 · 로그인 파일에 닿지 않는다.
//
// 세상(`world`)은 프로젝트와 방마다의 엔진 세션, 공유 세션, 조직이다. 스펙은 돌려받은 `state` 를 고치고 `state.change(pid)` 로 방이 바뀌었음을 알린다 - 방은 서버처럼
// 바뀔 때까지 기다리는 읽기(`GET /api/projects/{id}/room?after=&wait_ms=`)라 그때 곧바로 답한다. 쓰기(시작 · 답장 · 멈춤 · 보관 · 숨기기)는 서버처럼 세상을 고치고
// `state.calls` 에 남는다. 팀의 방(`GET /api/organizations/{org}/projects/{id}/room`, D780)은 세상을 고치면 알리지 않아도 곧 바뀐다. `state.on['METHOD /경로']` 에 처리기를 두면 그것이 먼저 답한다(실패 · 늦은 답) - `undefined` 를 돌려주면 기본 답으로 이어진다. 경로의 꼴로 가르는 더 큰 가짜는 `state.more(call)` 이다 - 답했으면 참을 돌려준다.
// 같은 이름(`request_id`)으로 다시 온 부탁에는 서버처럼 앞의 답을 돌려준다. `state.lose` 에 적은 부탁(`'METHOD /경로'`)은 일은 되고 그 답만 한 번 사라진다 - 본인의 다른 컴퓨터로 가는 길이 그 사이 끊긴 때다.
// 서버 쪽 판정(폴더 글자 · 커서 · 마지막 답)은 tests/surface/test_project_room.py 와 test_project_sessions_api.py 가 잰다.
import { expect } from '@playwright/test'
import { railItem } from './frame.js'

export const HOME = 'C:\\Users\\fixture\\src'
export const WEB = 'a'.repeat(16)
export const API = 'b'.repeat(16)
export const DOCS = 'c'.repeat(16)
export const ORG = `org_${'a'.repeat(32)}`
export const PAT = { id: 'usr_owner', name: 'Pat Owner' }
export const PAUL = { id: 'usr_paul', name: 'Paul Kim' }
export const MINA = { id: 'usr_mina', name: 'Mina Lee' }

export const OWNER = { authenticated: true, via: 'session', sign_in: ['google'], person: { ...PAT, access_role: 'owner' } }
export const MEMBER = { authenticated: true, via: 'account', sign_in: ['google'], person: { ...PAUL, access_role: 'editor' } }
export const PRO = { tier: 'pro', state: 'valid', expires_at: '2027-12-01T00:00:00Z', seats: 10, used_seats: 3, license_id: 'lic_test' }

export const ago = (minutes) => new Date(Date.now() - minutes * 60_000).toISOString()
const DAY = 24 * 60

/** 등록부 기록 하나(backend/projects.py 의 `_view`) */
export const project = (id, name, over = {}) => ({
  project_id: id, project_key: `github.com/octo/${name}`, name, remote: `https://github.com/octo/${name}.git`,
  clones: [{ path: `${HOME}\\${name}`, repo_id: 'eeeeeeeeeeeeeeee' }], default_branch: null, hidden: false, github_status: true,
  autonomy: { stage: 'N1', paused: false }, brief: '', ...over,
})

/** 방의 엔진 세션 하나(backend/project_room.py 의 줄). `turns` 는 상세(`GET …/sessions/{id}`)만 싣는 차례다 - 새것부터 `{asked, finalText, at, by}` */
export const thread = (threadId, title, over = {}) => ({
  threadId, title, status: 'completed', pendingRequest: false, agentId: null, instanceId: 'claudeAgent', driver: 'claudeAgent',
  createdAt: ago(180), lastActivityAt: ago(60), agentName: 'Claude', madeBy: null, worktree: null, reply: null, ...over,
})
export const codex = { driver: 'codex', instanceId: 'codex', agentName: 'Codex' }
export const reviewer = { agentId: 'code_reviewer', instanceId: 'nabla-code_reviewer', driver: 'codex', agentName: 'Code Reviewer' }

export const THREADS = () => [
  thread('t-fix', 'Fix login redirect', { status: 'running', lastActivityAt: ago(0), createdAt: ago(12), reply: { text: 'I read the redirect handler. The bug is in the return URL check.', at: ago(8) } }),
  thread('t-review', 'Review API errors', { ...reviewer, status: 'waiting', pendingRequest: true, lastActivityAt: ago(3), createdAt: ago(40) }),
  thread('t-tests', 'Migrate the test suite to Vitest', { ...codex, lastActivityAt: ago(60), worktree: 'web-app-vitest',
    reply: { text: 'All 42 tests pass on Vitest.\n\n- Moved the setup file\n- Replaced `jest.fn` with `vi.fn`\n- Deleted the old config', at: ago(60) } }),
  thread('t-deps', 'Update dependencies', { ...codex, status: 'failed', lastActivityAt: ago(DAY), reply: { text: 'npm could not resolve the peer dependency of react-router.', at: ago(DAY) } }),
  thread('t-hero', 'Try a shorter hero headline', { lastActivityAt: ago(DAY + 90), reply: { text: '**Three options**\n\n1. Ship faster\n2. Ship with your agents\n3. Your team, plus agents', at: ago(DAY + 90) } }),
  thread('t-ping', 'Ping pong check', { status: 'interrupted', lastActivityAt: ago(3 * DAY) }),
]

export const TARGETS = [
  { id: 'claude', kind: 'basic', name: 'Claude', driver: 'claudeAgent', providerName: 'Claude', accountName: 'Personal', accountVersion: 'v1', available: true, refusal: null },
  { id: 'codex', kind: 'basic', name: 'Codex', driver: 'codex', providerName: 'Codex', accountName: 'Work', accountVersion: 'v2', available: true, refusal: null },
  { id: 'code_reviewer', kind: 'specialized', name: 'Code Reviewer', driver: 'codex', available: false, refusal: { code: 'not_delegatable', message: 'Turn on Use in Chat for this agent in Agent Hub.' } },
]

const ON = { available: true, reason: null }
const SOURCES = { sources: { local: ON, github: ON, url: ON, new: ON }, create_github: { available: false, reason: 'off', requires_session: true, default_visibility: 'private' } }

/** 원클릭 관리형 프로젝트의 기록(D747) */
export const managedRow = (key, over = {}) => ({
  ...project(`m${key.slice(0, 15)}`, 'Untitled project'), project_key: `c:\\nabla\\managed-projects\\${key}`, remote: null,
  clones: [{ path: `C:\\nabla\\managed-projects\\${key}`, repo_id: 'ffffffffffffffff' }], managed: { name_source: 'default', requested_org_id: null, assignment_pending: false }, ...over,
})

/** 공유 세션의 상세(backend/people_sessions.py 의 `_detail`)와 목록의 한 줄(`_summary`) */
export const sharedDetail = (id, title, over = {}) => ({
  id, title, project_id: WEB, owner: PAUL, agent: { id: 'codex', name: 'Codex' }, permission: 'edits', created_at: ago(90), updated_at: ago(30), turns: 1, status: 'idle', queued: 0,
  running: null, queue: [], you: { id: PAT.id, role: 'owner', can_send: true, reason: null },
  messages: [
    { role: 'user', id: 'q_1', author: PAUL, text: 'Check the billing endpoints', timestamp: ago(31) },
    { role: 'assistant', reply_to: 'q_1', text: 'Both endpoints answer **200**. The invoice list is slow.', timestamp: ago(30), status: null },
  ], ...over,
})
export const summary = ({ messages: _messages, queue, you: _you, running, ...rest }) => ({ ...rest, running: running ? { author: running.author, since: running.started_at } : null, queued: queue.length })

const orgMember = (who, role, over = {}) => ({ member_id: who.id, user_id: who.id, email: `${who.id.slice(4)}@example.test`, name: who.name, access_role: role, status: 'active', workspace: true, added_at: ago(9 * DAY), invite: null, access: true, ...over })
export const ACME = (projects = [WEB]) => ({
  id: ORG, name: 'Acme', created_at: ago(30 * DAY), created_by: PAT.id, workspace: { id: `ws_${'a'.repeat(32)}`, name: 'Acme' }, workspace_member: true,
  members: [orgMember(PAUL, 'editor'), orgMember(MINA, 'viewer')], projects,
})
export const PEOPLE = () => [
  { ...PAT, initials: 'PO', role: 'owner', here_now: true, last_seen_at: ago(0), you: true },
  { ...PAUL, initials: 'PK', role: 'editor', here_now: true, last_seen_at: ago(1), you: false },
  { ...MINA, initials: 'ML', role: 'viewer', here_now: false, last_seen_at: ago(200), you: false },
]

const LOST_ANSWER = 'The connection was lost, so check that computer before you try again'          // backend/connect_own.py
const sleep = (ms) => new Promise((resolve) => { const timer = setTimeout(resolve, ms); timer.unref?.() })

/** 방에서 사람이 한 말 하나(backend/people_room.py 의 `_message`) */
export const said = (id, author, text, over = {}) => ({ id: `rm_${id}`, at: ago(5), author: { id: author.id, name: author.name }, text, mine: author.id === PAT.id, can_delete: true, ...over })

const markOf = (doc) => { let h = 5381; for (const ch of JSON.stringify(doc)) h = ((h * 33) ^ ch.charCodeAt(0)) >>> 0; return h.toString(16) }
/** 팀 방의 읽기(backend/people_room.py 의 `answer`) - `look` 이 지금의 방 `{messages, truncated, sessions, can_share, people, assistants, presence_on}` 이다(`assistants` 는 주인에게만 있다). 화면이 이미 가진 묶음은 싣지 않고,
 *  모두 가졌으면 바뀔 때까지(늦어도 `wait_ms`) 기다린다 */
export async function teamRoom(url, look) {
  const after = (url.searchParams.get('after') || '').split('.')
  const until = Date.now() + (Number(url.searchParams.get('wait_ms')) || 0)
  for (;;) {
    const now = look()
    const parts = { messages: { rows: now.messages || [], truncated: now.truncated === true }, sessions: { rows: now.sessions || [], can_share: now.can_share === true }, people: { presence_on: now.presence_on !== false, rows: now.people || [], ...(now.assistants ? { assistants: now.assistants } : {}) } }
    const marks = Object.values(parts).map(markOf)
    if (marks.some((mark, i) => mark !== after[i]) || Date.now() >= until) return { cursor: marks.join('.'), access_version: 'v1', ...Object.fromEntries(Object.entries(parts).filter((_, i) => marks[i] !== after[i])) }
    await sleep(60)
  }
}

/** 자기 가짜 서버를 쓰는 스펙의 팀 방 - 방의 읽기와 떠나기면 답하고 참이다. `look(projectId, orgId)` 는 `teamRoom` 의 것이다. 화면이 이미 닫혔으면 답하지 못해도 된다 */
export async function serveTeamRoom(route, look) {
  const url = new URL(route.request().url())
  const at = /^\/api\/organizations\/([^/]+)\/projects\/([^/]+)\/(room|presence\/leave)$/.exec(url.pathname)
  if (!at) return false
  const json = at[3] === 'room' ? await teamRoom(url, () => look(decodeURIComponent(at[2]), decodeURIComponent(at[1]))) : { ok: true }
  await route.fulfill({ json }).catch(() => {})
  return true
}

/** 시험의 세상 - `over` 는 그 위에 얹는 값이다 */
export function world(over = {}) {
  const state = {
    theme: 'light', access: OWNER, plan: PRO,
    projects: [project(WEB, 'web-app', { brief: 'The customer web app. Ships every Tuesday.' }), project(API, 'api-server'), project(DOCS, 'docs')], projectsStatus: 200,
    rooms: { [WEB]: { threads: THREADS(), archived: [thread('t-old', 'Old spike', { archived: true, lastActivityAt: ago(9 * DAY) })] }, [API]: { threads: [thread('a-1', 'Add rate limits', { lastActivityAt: ago(300) })] }, [DOCS]: { threads: [] } },
    icons: {}, photos: {},                              // 폴더가 가진 아이콘과 사람이 올린 사진 - 프로젝트 id → data: URL
    engine: { state: 'ok', message: null, truncated: false }, targets: TARGETS, targetsStatus: 200, roster: [], chats: [], chatDocs: {}, worktrees: {}, sessionState: { sessions: {}, worktrees: {}, projects: {} },
    tasks: [], activity: {}, sources: SOURCES, job: null, add: null,
    organizations: { personal: { id: 'org_home', name: 'Personal', workspace: { id: 'ws_home', name: 'Personal' } }, organizations: [] }, organizationsStatus: 200,
    orgProjects: {}, people: PEOPLE(), assistants: null, said: {}, shared: {}, canShare: true, sharedStatus: 200, sharedAgents: [{ id: 'codex', name: 'Codex', permissions: { plan: null, edits: null } }, { id: 'claude', name: 'Claude', permissions: { plan: null, edits: null } }],
    claims: [], board: { columns: [] }, now: { presence_on: true, people: [], sessions: [] }, messages: [], orgSettings: { member_sessions: false, agent_messages: 'on', claim_idle_minutes: 45, can_edit: true, owner_name: PAT.name },
    storage: {}, on: {}, more: null, lose: [],
    calls: { log: [], starts: [], replies: [], stops: [], archives: [], patches: [], pictures: [], posts: [], folders: 0, shares: [], sends: [], says: [], unsays: [], left: [], rooms: [], claims: [], notes: [], targets: 0 },
    ...over,
  }
  const versions = {}
  const waiting = {}
  /** 그 방이 바뀌었다 - 기다리던 읽기가 곧바로 답한다 */
  state.change = (pid = WEB) => { versions[pid] = (versions[pid] || 0) + 1; for (const wake of waiting[pid] || []) wake(); waiting[pid] = [] }
  state.cursor = (pid) => `${pid.slice(0, 2)}-${versions[pid] || 0}`
  state.changed = (pid, ms) => Promise.race([new Promise((resolve) => { (waiting[pid] ||= []).push(resolve) }), sleep(ms)])
  state.picture = (pid) => (state.photos[pid] ? { image: state.photos[pid], chosen: true } : state.icons[pid] ? { image: state.icons[pid], chosen: false } : null)
  state.thread = (tid) => Object.values(state.rooms).flatMap((r) => [...(r.threads || []), ...(r.archived || [])]).find((t) => t.threadId === tid) || null
  return state
}

const shell = ({ turns: _turns, reply: _reply, ...row }) => ({ archived: false, usage: null, ...row })
const runsOf = (row) => (row.turns || [{ asked: row.title, finalText: row.status === 'running' ? null : row.reply?.text || null, at: row.lastActivityAt }]).slice(0, 5).map((turn, i) => ({
  runId: `${row.threadId}:${100 - i}`, status: turn.finalText === null && i === 0 ? row.status : turn.status || 'completed', startedAt: turn.at, completedAt: turn.finalText === null ? null : turn.at,
  asked: turn.asked ? { text: turn.asked, by: turn.by || 'user' } : null, finalText: turn.finalText,
}))

/** `/api/*` 를 모두 이 세상으로 답한다. `under` 를 주면 그 길 아래의 `/api/*` 만이다 - 본인의 다른 컴퓨터(`/api/computers/<id>`)는 먼저 세운 제 세상이 답한다(ownComputersFixture.js) */
export async function serve(page, state, under = '') {
  const { calls } = state
  const answered = {}
  const once = (sent, act) => (sent.request_id ? (answered[sent.request_id] ||= act()) : act())
  if (!under) await page.addInitScript(({ theme, storage }) => {
    try { localStorage.setItem('nabla.theme', theme); for (const [key, value] of Object.entries(storage)) if (localStorage.getItem(key) === null) localStorage.setItem(key, value) } catch { /* 막힌 저장소 */ }
  }, { theme: state.theme, storage: state.storage })
  await page.route(`**${under}/api/**`, async (route) => {
    const request = route.request()
    const method = request.method()
    const url = new URL(request.url())
    const pathname = url.pathname.slice(under.length)
    if (!under && pathname.startsWith('/api/computers/')) return route.fallback()
    const key = `${method} ${pathname}`
    // 화면이 끊은 요청(떠난 방의 기다리는 읽기)에 답하는 것은 실패해도 된다
    const reply = (json, status = 200) => {
      const lost = state.lose.indexOf(key)
      if (lost >= 0) state.lose.splice(lost, 1)
      return route.fulfill(lost < 0 ? { status, json } : { status: 502, json: { detail: LOST_ANSWER, code: 'connection_lost' } }).catch(() => {})
    }
    const refuse = (status, detail) => reply({ detail }, status)
    const body = () => request.postDataJSON()
    calls.log.push(key)
    if (state.on[key]) {
      const answer = await state.on[key](request, url)
      if (answer !== undefined) return reply(answer.json, answer.status || 200)
    }
    if (await state.more?.({ key, method, pathname, url, body, reply, refuse, state })) return undefined

    // ── 앱이 열릴 때 읽는 것 ──
    if (key === 'GET /api/auth/status') return reply(state.access)
    if (key === 'GET /api/settings') return reply({ theme: state.theme })
    if (key === 'GET /api/onboarding') return reply({ state: 'completed', at: '2026-10-28T00:00:00Z', auto_open: false })
    if (key === 'GET /api/tenancy') return reply({ tenancy: 'ready', organization: { id: `org_${'0'.repeat(32)}`, name: 'Personal' }, team_space: { id: `ws_${'0'.repeat(32)}`, name: 'Default' }, data_classes: [] })
    if (key === 'GET /api/plan') return state.plan ? reply(state.plan) : refuse(404, 'Not Found')
    if (key === 'GET /api/plan/account') return reply({ available: false, reason: 'not configured', here: true, signed_in: false, email: null, source: null })
    if (key === 'GET /api/people') return reply({ owner: { ...PAT, email: 'pat@example.test' }, people: [] })
    if (key === 'GET /api/people/invites') return reply({ invites: [] })
    if (key === 'GET /api/presence') return reply({ people: [] })
    if (key === 'GET /api/registry/roster') return reply(state.roster)
    if (key === 'GET /api/usage') return reply({})
    if (key === 'GET /api/tasks') return reply({ tasks: [], run_requests: 0 })
    if (key === 'GET /api/task-board') return reply({ schema: 'nabla.task_board/1', items: state.tasks, truncated: false })
    if (key === 'GET /api/session-state') return reply(state.sessionState)
    if (key === 'GET /api/chat/sessions') return reply({ sessions: state.chats })
    const chat = /^\/api\/chat\/sessions\/([^/]+)$/.exec(pathname)
    if (chat && method === 'GET') { const doc = state.chatDocs[decodeURIComponent(chat[1])]; return doc ? reply(doc) : refuse(404, 'Session not found') }
    if (key === 'GET /api/engine/targets') { calls.targets += 1; return state.targetsStatus === 200 ? reply({ targets: state.targets }) : refuse(state.targetsStatus, 'Chat is not set up') }
    if (key === 'GET /api/spend/agents') return reply({ agents: [] })

    // ── 프로젝트와 방 ──
    if (pathname === '/api/projects') {
      if (state.projectsStatus !== 200) return refuse(state.projectsStatus, state.projectsStatus === 403 ? 'Not available for this account' : state.projectsStatus === 404 ? 'Not Found' : 'The registry is down')
      if (method === 'GET') return reply(state.projects.filter((p) => url.searchParams.get('include_hidden') === 'true' || p.hidden !== true))
      const sent = body()
      calls.posts.push(sent)
      if (sent.source !== 'managed') return state.add ? reply(...state.add(sent)) : refuse(400, 'Not faked')
      const row = managedRow(sent.request_id)
      if (!state.projects.some((p) => p.project_id === row.project_id)) { state.projects.push(row); state.rooms[row.project_id] = { threads: [] } }
      if (sent.org_id) state.organizations.organizations.find((o) => o.id === sent.org_id)?.projects.push(row.project_id)
      return reply({ project: row })
    }
    if (key === 'GET /api/projects/sources') return reply(state.sources)
    if (key === 'GET /api/projects/pictures') return reply(Object.fromEntries(state.projects.map((p) => [p.project_id, state.picture(p.project_id)]).filter(([, picture]) => picture)))
    if (pathname.startsWith('/api/projects/jobs/')) return state.job ? reply(typeof state.job === 'function' ? await state.job(method) : state.job) : refuse(404, 'No such job')
    if (key === 'GET /api/projects/session-counts') {
      const live = Object.entries(state.rooms).map(([id, { threads = [] }]) => [id, {
        working: threads.filter((t) => ['preparing', 'queued', 'starting', 'running'].includes(t.status) && !t.pendingRequest).length, waiting: threads.filter((t) => t.pendingRequest).length, total: threads.length,
        lastActivityAt: threads.map((t) => t.lastActivityAt).sort().at(-1) || null,
      }])
      return reply({ state: state.engine.state, projects: state.engine.state === 'ok' ? Object.fromEntries(live) : {} })
    }
    const at = /^\/api\/projects\/([^/]+)(?:\/(.*))?$/.exec(pathname)
    if (at) {
      const pid = decodeURIComponent(at[1])
      const rest = at[2] || ''
      const room = (state.rooms[pid] ||= { threads: [] })
      if (!rest && method === 'PATCH') {
        const changes = body()
        calls.patches.push({ pid, changes })
        const i = state.projects.findIndex((p) => p.project_id === pid)
        if (i < 0) return refuse(404, 'Project not found; use nabla projects list')
        const row = state.projects[i]
        if (typeof changes.first_prompt === 'string') {
          if (row.managed?.name_source === 'default') state.projects[i] = { ...row, name: changes.first_prompt.slice(0, 48), managed: { ...row.managed, name_source: 'prompt' } }
        } else state.projects[i] = { ...row, ...changes, ...(changes.autonomy && { autonomy: { ...row.autonomy, ...changes.autonomy } }) }
        return reply(state.projects[i])
      }
      if (rest === 'picture' && method === 'PUT') {
        const { picture } = body()
        calls.pictures.push({ pid, picture })
        state.photos[pid] = picture?.image || ''
        return reply({ project_id: pid, picture: state.picture(pid) })
      }
      if (rest === 'room') {
        const after = url.searchParams.get('after') || ''
        const wait = Number(url.searchParams.get('wait_ms')) || 0
        calls.rooms.push({ pid, after, wait })
        if (state.roomStatus) return refuse(state.roomStatus, state.roomStatus === 404 ? 'Project not found; use nabla projects list' : 'The room is down')
        if (after === state.cursor(pid) && wait) await state.changed(pid, wait)
        if (after === state.cursor(pid)) return reply({ cursor: after, unchanged: true })
        const ok = state.engine.state === 'ok'
        return reply({ cursor: state.cursor(pid), engine: state.engine, sessions: ok ? (room.threads || []).map(({ turns: _turns, ...row }) => row) : [], reports: room.reports || [] })
      }
      if (rest === 'sessions' && method === 'GET') return reply({ ...state.engine, rows: (room.threads || []).map(shell), archived: (room.archived || []).map(shell) })
      if (rest === 'sessions' && method === 'POST') {
        const sent = body()
        const n = calls.starts.push({ pid, body: sent })
        const target = state.targets.find((t) => t.id === sent.agent?.id)
        const row = thread(`t-new-${n}`, sent.text.slice(0, 60), { status: 'running', createdAt: ago(0), lastActivityAt: ago(0), agentName: target?.name || 'Agent', driver: target?.driver || null, instanceId: sent.agent?.id, turns: [{ asked: sent.text, finalText: null, at: ago(0) }] })
        room.threads = [row, ...(room.threads || [])]
        state.change(pid)
        return reply({ threadId: row.threadId, projectId: pid, status: 'preparing', replayed: false })
      }
      const one = /^sessions\/([^/]+)(?:\/(stop|archive|messages))?$/.exec(rest)
      if (one) {
        const tid = decodeURIComponent(one[1])
        const row = [...(room.threads || []), ...(room.archived || [])].find((t) => t.threadId === tid)
        if (!row) return refuse(404, "This session is not in this project's folders.")
        if (!one[2]) return reply({ session: shell(row), runs: runsOf(row), pendingRequests: row.pendingRequest ? 1 : 0 })
        const sent = body()
        if (one[2] === 'stop') { calls.stops.push(tid); Object.assign(row, { status: 'interrupted', pendingRequest: false }); state.change(pid); return reply({ runId: `${tid}:100`, status: 'interrupt_requested' }) }
        if (one[2] === 'archive') {
          calls.archives.push({ tid, archived: sent.archived })
          room.threads = (room.threads || []).filter((t) => t !== row)
          room.archived = (room.archived || []).filter((t) => t !== row)
          if (sent.archived) room.archived.unshift({ ...row, archived: true })
          else { const { archived: _archived, ...back } = row; room.threads.unshift(back) }
          state.change(pid)
          return reply({ threadId: tid, archived: sent.archived, replayed: false })
        }
        const live = row.status === 'running'
        calls.replies.push({ tid, body: sent })
        row.turns = [{ asked: sent.text, finalText: null, at: ago(0) }, ...(row.turns || [{ asked: row.title, finalText: row.reply?.text || 'Done.', at: row.lastActivityAt }])]
        Object.assign(row, { status: 'running', lastActivityAt: ago(0) })
        state.change(pid)
        return reply({ messageId: `m-${calls.replies.length}`, runId: `${tid}:101`, status: live ? 'queued' : 'started', delivery: live ? 'queued' : 'started', replayed: false })
      }
      if (rest === 'activity') return reply({ sessions: state.engine.state, rows: state.activity[pid] || [], truncated: false })
      if (rest === 'worktrees') return reply({ worktrees: state.worktrees[pid] || [] })
      if (rest === 'open-folder') { calls.folders += 1; return reply({ opened: true }) }
      return refuse(404, 'Not Found')
    }

    // ── 공유 세션 ──
    if (key === 'GET /api/shared-sessions') {
      if (state.sharedStatus !== 200) return refuse(state.sharedStatus, 'Not Found')
      const pid = url.searchParams.get('project_id')
      const mine = state.access.via === 'account' || state.organizations.organizations.some((o) => o.projects?.includes(pid))
      return reply({ sessions: Object.values(state.shared).filter((s) => s.project_id === pid).map(summary), can_share: mine && state.canShare })
    }
    if (key === 'GET /api/shared-sessions/agents') return reply({ agents: state.sharedAgents })
    if (key === 'POST /api/shared-sessions') {
      const sent = body()
      calls.shares.push(sent)
      const me = { id: state.access.person.id, name: state.access.person.name }
      return reply(once(sent, () => {
        const id = `s-new-${calls.shares.length}`
        return (state.shared[id] = sharedDetail(id, sent.text.slice(0, 60), { project_id: sent.project_id, owner: me, permission: sent.permission, created_at: ago(0), updated_at: ago(0), status: 'running', messages: [],
          running: { id: 'q_1', author: me, text: sent.text, at: ago(0), started_at: ago(0), run_id: 'run_1' }, you: { id: me.id, role: state.access.person.access_role, can_send: true, reason: null } }))
      }), 201)
    }
    const share = /^\/api\/shared-sessions\/([^/]+)(?:\/(messages|stop))?$/.exec(pathname)
    if (share) {
      const doc = state.shared[decodeURIComponent(share[1])]
      if (!doc) return refuse(404, 'Shared session not found')
      if (!share[2]) return reply(doc)
      const sent = body()
      if (share[2] === 'stop') { Object.assign(doc, { status: sent.close === true ? 'closed' : 'idle', running: null }); return reply(doc) }
      calls.sends.push({ sid: doc.id, ...sent })
      const queued = once(sent, () => {
        const row = { id: `q_${calls.sends.length + 10}`, author: { id: state.access.person.id, name: state.access.person.name }, text: sent.text, at: ago(0), position: doc.queue.length + 1 }
        doc.queue = [...doc.queue, row]
        return { id: row.id }
      })
      return reply({ queued, session: doc }, 202)
    }

    // ── 조직 ──
    if (key === 'GET /api/organizations') return state.organizationsStatus === 200 ? reply(state.organizations) : refuse(state.organizationsStatus, 'Not Found')
    if (key === 'GET /api/organizations/access-state') return reply({ access_version: 'v1', organizations: state.organizations.organizations.map((o) => o.id) })
    const org = /^\/api\/organizations\/([^/]+)(?:\/(.*))?$/.exec(pathname)
    if (org) {
      const row = state.organizations.organizations.find((o) => o.id === decodeURIComponent(org[1]))
      const rest = org[2] || ''
      if (!row) return refuse(404, 'No such organization')
      if (rest === 'projects') return reply({ projects: state.orgProjects[row.id] || (row.projects || []).map((id) => ({ project_id: id, name: state.projects.find((p) => p.project_id === id)?.name || id, default_branch: null })) })
      if (rest === 'settings') return reply(state.orgSettings)
      if (rest === 'allows') return reply({ allows: [] })
      if (rest === 'now') return reply(state.now)
      if (rest === 'activity') return reply({ rows: [], cursor: null })
      if (rest === 'messages' && method === 'POST') { const sent = body(); calls.notes.push(sent); return reply(once(sent, () => ({ state: 'delivered' })), 201) }
      if (rest === 'messages') return reply({ messages: state.messages, owner_name: PAT.name })
      const assign = /^projects\/([^/]+)$/.exec(rest)
      if (assign && method === 'PUT') { row.projects = [...new Set([...row.projects, decodeURIComponent(assign[1])])]; return reply(row) }
      const talk = /^projects\/([^/]+)\/(?:room(?:\/messages(?:\/([^/]+))?)?|presence\/leave)$/.exec(rest)
      if (talk) {
        const pid = decodeURIComponent(talk[1])
        if (rest.endsWith('/leave')) { calls.left.push(pid); return reply({ ok: true }) }
        const mine = () => (state.said[pid] ||= [])
        if (method === 'POST') {
          const sent = body()
          calls.says.push({ pid, ...sent })
          const { id, name } = state.access.person
          const called = (sent.calls || []).map((as) => state.assistants.find((one) => one.id === as)).map((one) => ({ id: one.id, name: one.name, service: one.service, state: 'waiting' }))
          const row = said(sent.request_id, { id, name }, sent.text, { at: ago(0), mine: true, ...(called.length ? { calls: called } : {}) })
          if (!mine().some((m) => m.id === row.id)) mine().push(row)
          return reply({ message: row }, 201)
        }
        if (method === 'DELETE') { const id = decodeURIComponent(talk[2]); calls.unsays.push(id); state.said[pid] = mine().filter((m) => m.id !== id); return reply({ ok: true }) }
        if (state.roomLost) return refuse(state.roomLost, 'Not Found')
        const you = state.access.person?.id
        return reply(await teamRoom(url, () => ({ messages: mine(), sessions: Object.values(state.shared).filter((s) => s.project_id === pid).map(summary), can_share: state.canShare, presence_on: state.now.presence_on, people: state.people.map((p) => ({ ...p, you: p.id === you })), assistants: state.assistants })))
      }
      if (/^projects\/[^/]+\/people$/.test(rest)) return reply({ state: 'ok', presence_on: true, ttl_seconds: 30, people: state.people, access_version: 'v1' })
      if (/^projects\/[^/]+\/claims$/.test(rest)) {
        if (method !== 'POST') return reply({ claims: state.claims })
        const sent = body()
        calls.claims.push(sent)
        return reply({ claim: once(sent, () => ({ id: `cl_${calls.claims.length}`, task_ref: sent.task_ref })) }, 201)
      }
      if (/^projects\/[^/]+\/board$/.test(rest)) return reply(state.board)
      return refuse(404, 'Not Found')
    }
    if (method !== 'GET') return refuse(405, 'Not faked')
    return reply([])
  })
}

/** 가짜 서버를 세우고 앱을 열어 Workspace 로 간다 */
export async function openWorkspace(page, over = {}) {
  const state = world(over)
  await serve(page, state)
  await page.goto('/')
  await expect(railItem(page, 'Workspace')).toBeVisible({ timeout: 20_000 })
  await railItem(page, 'Workspace').click()
  await expect(page.getByTestId('workspace-tab')).toBeVisible({ timeout: 15_000 })
  return state
}

/** 방 목록의 줄 - 접근 이름은 프로젝트 이름이다 */
export const roomRow = (page, name) => page.getByTestId('workspace-nav').getByRole('button', { name, exact: true })
/** 흐름의 메시지 하나 */
export const message = (page, id) => page.locator(`[data-testid="room-message"][data-session-id="${id}"]`)

/** 방 하나를 열고 그 화면을 돌려준다 */
export async function openRoom(page, name = 'web-app', over = {}) {
  const state = await openWorkspace(page, over)
  await roomRow(page, name).click()
  const view = page.getByTestId('project-view')
  await expect(view.getByRole('heading', { level: 1 })).toHaveText(name)
  await expect.poll(() => view.evaluate((el) => el.contains(document.activeElement))).toBe(true)     // 누른 줄의 포커스가 방으로 옮겨 앉은 뒤에 시작한다
  return { state, view }
}
