// Apps 스펙(Agent Hub › 에이전트 상세 › Apps)의 공용 스텁(스펙 파일이 아니다 - testMatch 는 *.spec.js 만 본다). `/api/apps/**` 만 가짜로 답한다: 응답 모양과 오류 문구는 MK1 이 낸 것(`GET catalog` -> { apps },
// `GET agents` -> { agents: [{ agent_id, name, revision, reachable, reason, warnings, connections, registered_mcp, can_restore }] }, 쓰기는 `revision` 이 든 원문)을 따른다.
// 나머지 /api 는 격리 mock 인스턴스의 것이다. 키링 · 실제 앱 · 실모델은 부르지 않는다 - 서버가 없는 라우트도 여기서 흉내 낸다.
// 부른 요청은 `state.calls` 에 `{ method, path, query, body }` 로 남는다. 본문에는 시험이 넣은 가짜 비밀이 들어 있을 수 있으므로 출력하지 않는다.
import { expect } from '@playwright/test'
import { openBaseAgent } from './agentHub.js'
import { stubAgentsTab } from './agentsTab.js'

export const SHELL_WARNING = 'Agents with shell access can read app tokens on this computer'
export const CODEX_WARNING = 'Your Codex MCP servers stay on'

const entry = (o) => ({
  transport: 'http', credential: 'none', scopes: [], default_scopes: [], safety: {}, available: true, unavailable_reason: null,
  install_command: null, verified_at: '2026-10-23', needs_setting: null, ...o,
})

// 서버의 문장(backend/app_connections.py 의 NEEDS_SETTING, backend/chat_engine_apps.py 의 CHAT_BASE) - D661 1 의 `surfaces` 가 싣는다
export const NEEDS_SETTING = 'Needs a project setting Nabla cannot store yet'
export const CHAT_BASE = "In Chat, installed agents run without Nabla's apps"
// 러너 · Chat 의 전달 줄(backend/app_delivery.py 의 `public` · `chat_public` 꼴) - 화면이 `delivery` · `chat_delivery` 로 그린다
export const CLAUDE_DELIVERY = { id: 'claude', name: 'Claude Code', status: 'verified', checked: '2026-10-28', cli: '2.1.0', result: 'Listed and called a tool',
  method: '--mcp-config <call folder>/mcp.json for each call (--strict-mcp-config in a clean run)', source_url: null }
export const CHAT_DELIVERY = { id: 'chat:claudeAgent', name: 'Chat (Claude Code)', method: "nabla-apps relay in the agent's session, beside the chat engine's own tools (strict MCP config)",
  measured: false, checked: null, cli: null, result: null }

// 처음의 공식 서버 아홉 - 모양은 backend/app_catalog.json 과 같고 글은 짧게 줄였다
export const CATALOG = [
  entry({ id: 'github', name: 'GitHub', description: 'Explore repositories, issues and pull requests.', category: 'Developer',
    docs_url: 'https://github.com/github/github-mcp-server', credential: 'bearer',
    safety: { read_only: true, needs_credentials: 'A fine-grained personal access token with only the repository permissions you need.',
      notes: ['Remote read-only and toolset headers limit the tools; they are not OAuth scopes.'] } }),
  entry({ id: 'slack', name: 'Slack', description: 'Search conversations and read channel history.', category: 'Productivity',
    docs_url: 'https://docs.slack.dev/ai/mcp-server/', credential: 'oauth_client',
    scopes: ['search:read.public', 'search:read.private', 'channels:history', 'channels:read', 'chat:write', 'files:read', 'users:read', 'reactions:write'],
    default_scopes: ['search:read.public', 'channels:history', 'channels:read'],
    safety: { needs_credentials: 'Client ID and secret from your own internal Slack app, then OAuth sign-in.', notes: ['Only internal or directory-published apps can use Slack MCP.'] } }),
  entry({ id: 'notion', name: 'Notion', description: 'Search and work with workspace pages.', category: 'Productivity',
    docs_url: 'https://developers.notion.com/docs/mcp', credential: 'oauth_dcr',
    safety: { needs_credentials: 'Notion OAuth sign-in, or an MCP token from a workspace owner.', notes: ['Guest accounts cannot authorize MCP.'] } }),
  entry({ id: 'linear', name: 'Linear', description: 'Read issues and projects.', category: 'Developer',
    docs_url: 'https://linear.app/docs/mcp', credential: 'oauth_dcr', scopes: ['read', 'write'], default_scopes: ['read'],
    safety: { read_only: true, needs_credentials: 'Linear OAuth sign-in or a restricted API key.', notes: ['The default endpoint exposes only read tools.'] } }),
  entry({ id: 'google-drive', name: 'Google Drive', description: 'Find and read Drive files.', category: 'Productivity',
    docs_url: 'https://developers.google.com/workspace/drive/api/guides/configure-mcp-server', credential: 'oauth_client',
    scopes: ['https://www.googleapis.com/auth/drive.readonly', 'https://www.googleapis.com/auth/drive.file'],
    default_scopes: ['https://www.googleapis.com/auth/drive.readonly'],
    safety: { read_only: true, developer_preview: true, needs_credentials: 'Your Google Cloud OAuth client ID and secret.', notes: ['Requires the Developer Preview Program.'] } }),
  entry({ id: 'filesystem', name: 'Filesystem', description: 'Read and edit files in folders you allow.', category: 'Browser & files', transport: 'stdio',
    docs_url: 'https://github.com/modelcontextprotocol/servers/tree/main/src/filesystem', install_command: 'npx -y @modelcontextprotocol/server-filesystem <dirs>',
    safety: { needs_credentials: null, notes: ['File writes, edits and moves can overwrite or remove data.'] } }),
  entry({ id: 'playwright', name: 'Playwright browser', description: 'Automate an isolated browser.', category: 'Browser & files', transport: 'stdio',
    docs_url: 'https://github.com/microsoft/playwright-mcp', install_command: 'npx @playwright/mcp@latest', safety: { needs_credentials: null, notes: [] } }),
  entry({ id: 'supabase', name: 'Supabase', description: 'Inspect a selected project with read-only access.', category: 'Data',
    docs_url: 'https://supabase.com/docs/guides/getting-started/mcp', credential: 'oauth_dcr', needs_setting: NEEDS_SETTING,
    safety: { read_only: true, needs_credentials: 'Supabase OAuth sign-in, or a scoped personal access token.', notes: ['Select a project before connecting.'] } }),
  entry({ id: 'vercel', name: 'Vercel', description: 'Access Vercel resources after client approval.', category: 'Developer',
    docs_url: 'https://vercel.com/docs/agent-resources/vercel-mcp', credential: 'oauth_client', available: false,
    unavailable_reason: 'Vercel only accepts reviewed and approved MCP clients. Nabla is not approved.', safety: { needs_credentials: 'OAuth sign-in through an approved client.', notes: [] } }),
]

/** 에이전트 기록의 연결 한 건 - 시작 상태를 줄 때 쓴다. */
export const conn = (app, o = {}) => ({
  app, source: 'catalog', enabled: true, scopes: [], credential: 'none', secret_ref: false, state: 'connected', added_at: '2026-10-23T00:00:00Z', added_by: 'session', ...o,
})

export const AGENTS = [
  { id: 'claude', name: 'Claude Code', reachable: true, warnings: [SHELL_WARNING], registered_mcp: ['docs'] },
  { id: 'codex', name: 'Codex', reachable: true, warnings: [SHELL_WARNING, CODEX_WARNING] },
  { id: 'hermes', name: 'Hermes', reachable: false, reason: 'Not available for agents running in WSL yet', warnings: [SHELL_WARNING] },
  { id: 'kimi', name: 'Kimi', reachable: false, reason: "Not available for this agent's runner", warnings: [SHELL_WARNING] },
]

// Custom 정의가 실을 수 있는 칸 - 서버의 스키마처럼 닫혀 있다(옛 비밀 표시 `secret_env` · `secret_headers` 도 모르는 칸이라 400 이다)
const CUSTOM_KEYS = ['name', 'description', 'server']
const SERVER_KEYS = ['transport', 'command', 'args', 'env', 'url', 'headers']
const onlyKeys = (o, keys) => !!o && typeof o === 'object' && !Array.isArray(o) && Object.keys(o).every((k) => keys.includes(k))
const DOWNLOADER = /^(?:npx|npm|pnpm|yarn|bunx|uvx|uv|pip|pipx|docker|podman)$/i

// 서버처럼 정의에서 요약만 짓는다(PRD §5.1): HTTP 는 호스트 · 머리 개수, stdio 는 실행 파일 이름(꼴이 아니면 `custom command`) · 개수 · 내려받기 표시. 값은 남기지 않는다
function customSummary(srv) {
  if (srv.transport === 'http') {
    let host = ''
    try { host = new URL(srv.url).hostname } catch { /* 주소가 아니면 호스트도 없다 */ }
    return { transport: 'http', host, header_count: Object.keys(srv.headers || {}).length }
  }
  const exe = String(srv.command || '').trim().split(/[\\/]/).pop() || ''
  return {
    transport: 'stdio', program: /^[A-Za-z0-9._-]{1,64}$/.test(exe) ? exe : 'custom command',
    arg_count: (srv.args || []).length, env_count: Object.keys(srv.env || {}).length,
    may_download: DOWNLOADER.test(exe.split(/\s+/)[0].replace(/\.(exe|cmd|bat|ps1)$/i, '')),
  }
}

/**
 * `/api/apps/**` 를 가짜 서버로 바꾼다. 옵션: `agents`(시작 상태 - `connections` 를 미리 줄 수 있다), `catalog`, `directory`(목록의 앱. null 이면 404), `requests`(null 이면 라우트가 없다 = 404),
 * `testResult`, `removeWarning`. 돌려주는 `state` 로 시험이 요청을 읽고 `fail(...)` 로 다음 요청 하나를 실패시킨다.
 */
export async function stubApps(page, options = {}) {
  const state = {
    catalog: options.catalog || CATALOG,
    directory: options.directory || null,
    agents: (options.agents || AGENTS).map((a) => ({ connections: [], backups: [], revision: 0, ...structuredClone(a) })),
    requests: options.requests ?? null,
    testResult: options.testResult || { ok: true, tool_count: 12, error: null },
    removeWarning: options.removeWarning || null,
    calls: [],
    failures: [],
    // 약속을 두면 그 읽기 · 쓰기가 약속이 풀릴 때까지 답하지 않는다 - 로딩 상태와 "쓰는 동안 묶음이 잠긴다" 를 붙들어 보려는 것이다
    holdCatalog: null,
    holdAgents: null,
    holdWrite: null,
  }
  state.fail = (method, pattern, status, detail) => state.failures.push({ method, pattern, status, detail })
  const find = (id) => state.agents.find((a) => a.id === id)
  state.app = (id) => [...state.catalog, ...(state.directory || [])].find((a) => a.id === id)
  // 닿는 자리(D661 1) - 에이전트가 주지 않으면 서버처럼 짓는다: Runs 는 그 에이전트의 판정, Chat 은 기본 에이전트의 까닭(특화 에이전트는 표본이 `surfaces` 를 준다).
  // 연결의 자리는 에이전트의 자리 위에 그 앱의 까닭(Supabase 의 설정)을 얹는다
  const agentSurfaces = (a) => a.surfaces || { runs: { reachable: a.reachable, reason: a.reason || null }, chat: { reachable: false, reason: CHAT_BASE, measured: false } }
  const connSurfaces = (a, c) => {
    const s = agentSurfaces(a)
    const own = state.catalog.find((x) => x.id === c.app)?.needs_setting || null
    const at = (x) => (x.reachable && own ? { ...x, reachable: false, reason: own } : { ...x })
    return { runs: at(s.runs), chat: { ...at(s.chat), measured: Boolean(s.chat.measured) && !own && s.chat.reachable } }
  }
  const view = (a) => ({
    agent_id: a.id, name: a.name, revision: a.revision, reachable: a.reachable, reason: a.reason || null, warnings: a.warnings || [],
    connections: a.connections.map((c) => ({ surfaces: connSurfaces(a, c), ...c })), registered_mcp: a.registered_mcp || [], registered_mcp_read_only: true,
    can_restore: a.backups.length > 0, delivery: a.delivery === undefined ? null : a.delivery, surfaces: agentSurfaces(a),
    chat_delivery: a.chat_delivery === undefined ? null : a.chat_delivery, agent_class: a.agent_class || 'custom', unusable: a.unusable || {},
  })
  const raw = (a) => ({ schema: 1, agent_id: a.id, revision: a.revision, connections: a.connections.map((c) => ({ ...c })) })
  const save = (a, next) => { a.backups.push({ revision: a.revision, connections: a.connections.map((c) => ({ ...c })) }); a.connections = next; a.revision += 1 }
  const err = (route, status, detail) => route.fulfill({ status, json: { detail } })

  await page.route('**/api/apps/**', async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    const method = req.method()
    const path = url.pathname
    let body = null
    if (method !== 'GET' && method !== 'DELETE') { try { body = req.postDataJSON() } catch { body = null } }
    state.calls.push({ method, path, query: url.search, body })
    const planned = state.failures.findIndex((f) => f.method === method && new RegExp(f.pattern).test(path))
    if (planned >= 0) { const f = state.failures.splice(planned, 1)[0]; return err(route, f.status, f.detail) }

    if (method === 'GET' && path === '/api/apps/catalog') {
      if (state.holdCatalog) await state.holdCatalog
      return route.fulfill({ json: { apps: state.catalog } })
    }
    if (method === 'GET' && path === '/api/apps/directory' && state.directory) return route.fulfill({ json: { apps: state.directory } })
    let m = path.match(/^\/api\/apps\/catalog\/([^/]+)$/)
    if (method === 'GET' && m) { const hit = state.catalog.find((a) => a.id === m[1]); return hit ? route.fulfill({ json: hit }) : err(route, 404, 'App not found') }
    if (method === 'GET' && path === '/api/apps/agents') {
      if (state.holdAgents) await state.holdAgents
      return route.fulfill({ json: { agents: state.agents.map(view) } })
    }
    m = path.match(/^\/api\/apps\/agents\/([^/]+)$/)
    if (method === 'GET' && m) { const a = find(m[1]); return a ? route.fulfill({ json: view(a) }) : err(route, 404, 'Agent not found') }
    if (method === 'GET' && path === '/api/apps/requests') return state.requests === null ? err(route, 404, 'Not Found') : route.fulfill({ json: { requests: state.requests } })

    if (method === 'POST' && path === '/api/apps/connections') {
      const ids = Array.isArray(body?.agents) ? body.agents : []
      if (!ids.length) return err(route, 400, 'Choose at least one agent')
      const custom = body.custom != null
      const app = custom ? { id: body.app, name: body.custom.name, credential: 'none', scopes: [], default_scopes: [], available: true } : state.app(body.app)
      if (!app) return err(route, 404, 'App not found')
      if (!app.available) return err(route, 409, app.unavailable_reason || 'This app is unavailable')
      const targets = ids.map(find)
      if (targets.some((a) => !a)) return err(route, 404, 'Agent not found')
      const blocked = targets.find((a) => !a.reachable)
      if (blocked) return err(route, 409, blocked.reason)
      if (targets.some((a) => a.connections.some((c) => c.app === app.id))) return err(route, 409, 'This app is already added to an agent')
      const scopes = body.scopes ?? app.default_scopes ?? []
      if (!scopes.every((s) => (app.scopes || []).includes(s))) return err(route, 400, 'Choose supported app scopes')
      let credential = app.credential
      let server = null
      if (custom) {
        const srv = body.custom.server
        if (!onlyKeys(body.custom, CUSTOM_KEYS) || !onlyKeys(srv, SERVER_KEYS)) return err(route, 400, 'Invalid Custom MCP fields')
        // 서버처럼 값은 기록에 두지 않는다 - 정의 전체는 키링(이 스텁에는 없다)으로 가고 기록에는 서버가 지은 요약만 남는다
        server = customSummary(srv)
      }
      const docs = []
      for (const a of targets) {
        const conn = { app: app.id, source: custom ? 'custom' : 'catalog', enabled: true, scopes, credential, secret_ref: custom,
          added_at: '2026-10-23T00:00:00Z', added_by: 'session', state: credential === 'none' ? 'connected' : 'sign_in_needed' }
        if (custom) Object.assign(conn, { server, name: app.name })
        save(a, [...a.connections, conn])
        docs.push(raw(a))
      }
      return route.fulfill({ json: { agents: docs, requests: docs.map((d, i) => ({ id: `apr_${i}`, agent_id: d.agent_id, app: app.id, state: 'approved' })) } })
    }

    m = path.match(/^\/api\/apps\/agents\/([^/]+)\/connections\/([^/]+)$/)
    if (m && (method === 'PATCH' || method === 'DELETE')) {
      if (state.holdWrite) await state.holdWrite
      const a = find(m[1])
      if (!a) return err(route, 404, 'Agent not found')
      const conn = a.connections.find((c) => c.app === m[2])
      const base = method === 'PATCH' ? body?.base_revision : Number(url.searchParams.get('base_revision'))
      if (base !== a.revision) return err(route, 409, 'Apps changed. Reload and try again')
      if (!conn) return err(route, 404, 'App connection not found')
      if (method === 'PATCH') {
        if (body.enabled === true && !a.reachable) return err(route, 409, a.reason)
        save(a, a.connections.map((c) => (c.app === m[2] ? { ...c, ...(typeof body.enabled === 'boolean' ? { enabled: body.enabled } : {}), ...(body.scopes ? { scopes: body.scopes } : {}) } : c)))
        return route.fulfill({ json: raw(a) })
      }
      save(a, a.connections.filter((c) => c.app !== m[2]))
      return route.fulfill({ json: { ...raw(a), warning: state.removeWarning } })
    }

    m = path.match(/^\/api\/apps\/agents\/([^/]+)\/connections\/([^/]+)\/test$/)
    if (method === 'POST' && m) {
      const a = find(m[1])
      const conn = a?.connections.find((c) => c.app === m[2])
      if (!conn || !conn.enabled || conn.state !== 'connected') return err(route, 409, 'Enable and sign in to this app before testing')
      return route.fulfill({ json: state.testResult })
    }

    m = path.match(/^\/api\/apps\/agents\/([^/]+)\/restore$/)
    if (method === 'POST' && m) {
      const a = find(m[1])
      if (!a) return err(route, 404, 'Agent not found')
      if (body?.base_revision !== a.revision) return err(route, 409, 'Apps changed. Reload and try again')
      const previous = a.backups[a.backups.length - 1]
      if (!previous) return err(route, 404, 'No previous Apps record')
      save(a, previous.connections.map((c) => ({ ...c })))
      return route.fulfill({ json: raw(a) })
    }

    return err(route, 404, 'Not Found')
  })
  return state
}

// Agent Hub 의 카드가 서는 로스터 - 위 AGENTS 와 같은 id · 이름이다(Apps 기록의 에이전트와 카드가 한 벌이다). 로스터 · 카드 상태 같은 Agents 화면의 읽기는
// agentsTab.js 의 스텁이 답한다 - 이 기계(격리 인스턴스)의 로스터 파일이 바뀌어도 Apps 스펙의 카드가 흔들리지 않는다.
// 홈의 카드는 특화 에이전트의 것이라(D769) 모두 `agent_class: 'custom'` 이다 - 앱 창은 두 부류에서 같고, 부류가 판정을 가르는 시험은 제 로스터에 `base` 를 적는다.
// `source: 'user'` 는 없다 - 고칠 수 있는 특화 에이전트의 Add 는 창이 아니라 메뉴(Browse apps · Custom MCP)를 연다(agent-equipment.spec.js 가 잰다).
export const ROSTER = [
  { id: 'claude', name: 'Claude Code', harness_id: 'claude', runtime: 'cli', agent_class: 'custom', engine: { command: 'claude' } },
  { id: 'codex', name: 'Codex', harness_id: 'codex', runtime: 'cli', agent_class: 'custom', engine: { command: 'codex' } },
  { id: 'hermes', name: 'Hermes', harness_id: 'hermes', runtime: 'cli', agent_class: 'custom', engine: { command: 'hermes' } },
  { id: 'kimi', name: 'Kimi', harness_id: 'kimi', runtime: 'cli', agent_class: 'custom', engine: { command: 'kimi' } },
]

/**
 * Agent Hub 에서 그 에이전트의 상세를 열고 Apps 줄의 앱 창에서 모든 앱을 편다(⋯ 의 `All apps`). `all: false` 면 창만 연다.
 * 특화 에이전트는 홈의 카드에서, 기본 에이전트는 Providers 에서 연다(D769). 카드는 `roster`(기본 ROSTER)의 스텁에서 온다.
 * `/api/apps/**` 는 부르는 쪽이 먼저 stubApps 로 건다. 백엔드를 막 띄운 뒤의 첫 읽기는 느릴 수 있어 카드를 넉넉히 기다린다.
 */
/** `shown: false` - Apps 가 닿지 않는 에이전트(그 칸이 숨는다)의 상세를 연다. 상세가 선 것까지만 기다린다 */
export async function openAgentApps(page, id = 'claude', { roster = ROSTER, shown = true, all = true, theme = null } = {}) {
  await stubAgentsTab(page, { roster, theme })
  await page.goto('/')
  await page.locator('aside').getByRole('button', { name: 'Agent Hub', exact: true }).click()
  if (roster.find((agent) => agent.id === id)?.agent_class === 'base') await openBaseAgent(page, id)
  else {
    const card = page.locator(`.agent-card[data-agent-id="${id}"] button`).first()
    await expect(card).toBeVisible({ timeout: 30_000 })
    await card.click()
  }
  if (!shown) {
    await expect(page.getByTestId('agent-detail')).toBeVisible()
    return
  }
  await page.getByTestId('agent-apps-toggle').click()
  if (all) await pick(page, 'agent-apps-menu', 'agent-apps-all')
  await expect(page.getByTestId('agent-apps')).toBeVisible()
}

/** ⋯ 메뉴를 열고 항목을 누른다. `menu` - 앱 창은 `agent-apps-menu`, 더해진 앱의 줄은 `installed-more-<에이전트>-<앱>` */
export async function pick(page, menu, item) {
  await page.getByTestId(menu).click()
  await page.getByTestId(item).click()
}

/** Connect Apps 가 쓰는 저장소로 앱을 잇는다 */
export const connectApp = (page, agentId, appId) => page.evaluate(async (target) => {
  const { appConnections } = await import('/src/features/connect-apps/appConnections.js')
  appConnections.connect([target])
}, { agentId, appId })

/** 앱 창의 줄 - 더해진 앱은 `installed-row-<에이전트>-<앱>`, 아직 없는 카탈로그 앱은 `agent-app-row-<앱>` 이다. */
export const connectedRow = (page, agent, app) => page.getByTestId(`installed-row-${agent}-${app}`)
export const availableRow = (page, app) => page.getByTestId(`agent-app-row-${app}`)

/** 읽기 요청을 뺀 쓰기 요청만. */
export const writes = (state) => state.calls.filter((c) => c.method !== 'GET')
