// 프로젝트를 맡은 개인 에이전트(D813)의 가짜 서버 - 방의 세상(roomFixture.js)에 얹는다: `openRoom(page, 'web-app', managed({ managers: { [WEB]: manager() } }))`.
//
// 세상에 더하는 것은 붙은 원격 앱(`callers`)과 이 PC 의 연결(`connections`), 맡은 것(`managers` - 프로젝트 id 마다 하나), 보고 문서(`docs`)다. 맡기는 것은 사람이 비서에게 말로 하므로 화면에는 그 길이 없다 -
// 비서가 맡은 순간은 `state.managers[id] = manager({…})` 로 흉내낸다. 쓰기는 서버처럼 세상을 고치고 `state.asked` 에 남는다. 서버 쪽 판정(허락 · 주기 · 보고의 사실)은 tests/surface/test_project_managers.py 가 잰다.
import { WEB, ago } from './roomFixture.js'

const HOUR = 60
export const ahead = (minutes) => ago(-minutes)

/** PC Home 으로 붙은 원격 앱 하나(backend/pc_home_callers.py 의 `_resolve_entry`) */
export const caller = (id, name, service, over = {}) => ({
  id, name, gateway_name: name, bots: [], service, account_label: null, account_email: null, permission_tier: 'supervised', full_access_expires_at: null, full_access_scope: null,
  allowed_workspaces: null, allowed_agents: null, max_permission: null, limits: null, has_local_override: false, has_name_override: false, last_seen_at: ago(20), ...over,
})
export const GROK = caller('usr-grok', 'Grok Bot', 'grok-bot')
export const DUET = caller('usr-duet', 'Duet', 'claude-duet')
export const MUSE = caller('usr-muse', 'Muse', 'muse')
/** 이 PC 에서 도는 개인 에이전트의 연결(Hermes) */
export const HERMES = (over = {}) => ({
  schema: 1, id: 'jason', kind: 'personal', service: 'hermes', name: 'Jason', can: { threads: true, report: true }, full_access: false, full_access_expires_at: null, revoked_at: null,
  allow: { all: true, agents: [], teams: [], workspace_roots: [], max_permission: 'edits' }, ...over,
})

export const ROSTER = [{ id: 'claude', name: 'Claude Code', harness_id: 'claude', runtime: 'cli', agent_class: 'base', enabled: true }, { id: 'codex', name: 'Codex', harness_id: 'codex', runtime: 'cli', agent_class: 'base', enabled: true }]

export const GOAL = 'Ship the new checkout and keep the tests green.'
/** 맡은 것 하나(backend/project_managers_api.py 의 `_view`) */
export const manager = (over = {}) => {
  const { report, assistant, ...rest } = over
  return {
    project_id: WEB, project: 'web-app', goal: GOAL, check: 'PT1H', last_check_at: ago(12), since: ago(6 * 24 * HOUR), notes: [], stage: 'N2', paused: false, ...rest,
    assistant: { id: GROK.id, kind: 'caller', name: GROK.name, service: GROK.service, connected: true, edits: true, bot: null, ...assistant },
    report: { every: 'P1D', at: '18:00', last_at: ago(3 * HOUR), due_at: ahead(21 * HOUR), late: false, ...report },
  }
}

const listed = (thread_id, title, agent, minutes) => ({ thread_id, title, agent, at: ago(minutes) })
/** 프로젝트 보고 문서 하나(`GET /api/inbox/reports/{id}`) */
export const reportDoc = (id, over = {}) => {
  const { source, ...rest } = over
  const sender = source?.sender || { name: GROK.name, service: GROK.service }
  return {
    schema: 1, id, connection: 'pc-home', personal_agent: `remote:${GROK.id}`, sender: { id: `personal:remote:${GROK.id}:${sender.name}`, name: sender.name }, received_at: ago(3 * HOUR), duty: null, title: '2 done, 1 needs you',
    body: 'The checkout form is **done** and its tests pass.\n\nThe API review found one open question about the error format.', links: [], in_reply_to: null, suggested_tasks: [], state: 'unread', notes: [], actions: [],
    source: {
      kind: 'project', project_id: WEB, project: 'web-app', sender, next: ['Fix the login redirect', 'Update the dependencies after the release'],
      facts: { since: ago(27 * HOUR), state: 'ok', counts: { needs_you: 1, failed: 0, done: 2, in_progress: 1 }, needs_you: [listed('t-review', 'Review API errors', 'Code Reviewer', 3)], failed: [],
        done: [listed('t-tests', 'Migrate the test suite to Vitest', 'Development', 60), listed('t-hero', 'Try a shorter hero headline', 'Claude', 90)], in_progress: [listed('t-fix', 'Fix login redirect', 'Bug Fix', 0)], spend: null },
      ...source,
    }, ...rest,
  }
}
/** 방의 답에 서는 보고의 줄(backend/project_room.py 의 `_report`) */
export const reportRow = (doc) => ({ id: doc.id, at: doc.received_at, by: doc.source.sender, title: doc.title, text: doc.body.slice(0, 600) })

/** 개인 에이전트가 있는 세상 - `openRoom` 의 셋째 인자다. `docs` 는 `GET /api/inbox/reports/{id}` 가 아는 보고다(방에 서는 줄은 `rooms[id].reports` - `reportRow`). `limits` 는 범위를 좁혀 둔 연결의 수다 */
export const managed = (over = {}) => ({
  callers: [GROK, DUET, MUSE], connections: [], limits: {}, roots: [], managers: {}, docs: [], roster: ROSTER, asked: { notes: [], told: [], read: [], removed: [], callers: [], connections: [] }, more: managerServer, ...over,
})

/** 가짜 서버가 부른다(`state.more`) - 답했으면 참이다 */
export function managerServer({ key, method, pathname, body, reply, refuse, state }) {
  const done = (json) => { reply(json); return true }
  if (key === 'GET /api/connect/pc-home/callers') {
    return done({ callers: state.callers, local_connection: { id: 'pc-home', exists: state.callers.length > 0, limits: null, workspace_roots: state.roots, max_permission: 'edits' } })
  }
  if (key === 'GET /api/connections') return done({ connections: state.connections, limits: state.limits, remote_mcp: { configured: false, url: null, source: null, oauth_connections: [] } })
  const remote = /^\/api\/connect\/pc-home\/callers\/([^/]+)$/.exec(pathname)
  if (remote && method === 'PUT') {
    const { allow_all: all, ...sent } = body()
    state.asked.callers.push({ id: remote[1], ...sent, ...(all && { allow_all: all }) })
    const change = (one) => (one.id === remote[1] ? { ...one, ...sent, ...(all && { allowed_agents: null, allowed_workspaces: null, limits: null }) } : one)
    state.callers = state.callers.map(change)
    return done(state.callers.find((one) => one.id === remote[1]))
  }
  const local = /^\/api\/connections\/([^/]+)$/.exec(pathname)
  if (local && state.connections.some((one) => one.id === local[1])) {
    if (method === 'PUT') {
      const sent = body()
      state.asked.connections.push(sent)
      state.connections = state.connections.map((one) => (one.id === local[1] ? sent : one))
      if (sent.allow?.all) delete state.limits[local[1]]
    }
    return done(state.connections.find((one) => one.id === local[1]))
  }
  if (key === 'GET /api/personal-agents') return done({ personal_agents: state.connections.map((one) => ({ id: one.id, connection: one.id, name: one.name, service: one.service, status: 'active', registered: true, last_report_at: null, max_permission: 'edits', runtime_agent: null })) })
  if (key === 'GET /api/structures') return done([])
  if (key === 'GET /api/ready-teams') return done({ teams: [] })
  // 자율 단계와 멈춤은 프로젝트의 것이다 - 맡은 것의 답이 그 값을 싣는다. 이 요청에는 방의 가짜 서버가 답한다
  const patched = method === 'PATCH' && /^\/api\/projects\/([^/]+)$/.exec(pathname)
  if (patched && state.managers[patched[1]]) Object.assign(state.managers[patched[1]], body().autonomy)
  if (key === 'GET /api/project-managers') return done({ managers: Object.values(state.managers) })
  const mine = /^\/api\/projects\/([^/]+)\/manager(\/notes)?$/.exec(pathname)
  if (mine) {
    const [, pid, notes] = mine
    if (method === 'DELETE') { state.asked.removed.push(pid); delete state.managers[pid] }
    if (notes) {
      if (!state.managers[pid]) { refuse(409, 'No personal agent manages this project'); return true }
      state.asked.told.push({ pid, text: body().text })
      state.managers[pid] = { ...state.managers[pid], notes: [...state.managers[pid].notes, { at: ago(0), text: body().text, read: false }] }
    }
    return done({ manager: state.managers[pid] || null })
  }
  if (key === 'GET /api/inbox/reports') return done({ reports: state.docs, skipped: 0 })
  const at = /^\/api\/inbox\/reports\/([^/]+)(?:\/(state|notes))?$/.exec(pathname)
  if (at) {
    const doc = state.docs.find((one) => one.id === at[1])
    if (!doc) { refuse(404, 'Report not found'); return true }
    if (at[2] === 'state') { doc.state = body().state; state.asked.read.push(doc.id) }
    if (at[2] === 'notes') { state.asked.notes.push({ id: doc.id, text: body().text }); doc.notes = [...doc.notes, { at: ago(0), text: body().text }] }
    return done(doc)
  }
  return false
}

const OWN = new Set(['/api/personal-agents', '/api/structures', '/api/ready-teams'])          // Agent Hub 의 스텁(agentsTab.js · agentHubFixtures.js)이 답하는 길
/** 제 가짜 서버를 쓰는 스펙(Agent Hub)에 이 답만 얹는다 - 나머지 길은 그 스펙의 것이 답한다. 그 스펙의 스텁을 건 뒤에 부른다. `connections` 를 주지 않으면 연결도 그 스펙의 것이다 */
export async function stubManagers(page, { projects, ...over }) {
  const state = { projects, ...managed(over) }
  await page.route('**/api/**', (route) => {
    const request = route.request()
    const { pathname } = new URL(request.url())
    const method = request.method()
    const reply = (json, status = 200) => route.fulfill({ status, json }).catch(() => {})
    const refuse = (status, detail) => reply({ detail }, status)
    if (method === 'GET' && pathname === '/api/projects') return reply(state.projects)
    if (OWN.has(pathname) || (pathname === '/api/connections' && !over.connections)) return route.fallback()
    return managerServer({ key: `${method} ${pathname}`, method, pathname, body: () => request.postDataJSON(), reply, refuse, state }) ? undefined : route.fallback()
  })
  return state
}
