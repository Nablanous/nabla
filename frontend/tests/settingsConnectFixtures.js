// Settings › Connections 스펙 · 그림이 같이 쓰는 가짜 응답 — 지어낸 표본이다(실제 계정 · 키 · 주소가 아니다). 키 값은 어디에도 없다:
// 서버는 값을 돌려주지 않고, 화면이 보내는 값은 시험이 정한 가짜 문자열뿐이다.
import { openConnectAgents, openSettingsSection } from './frame.js'

export const CATALOG = {
  installed: [
    { id: 'claude', name: 'Claude Code', location: 'Windows', distro: null, binary: 'claude', path: 'C:/tools/claude.exe',
      agent_id: 'claude', website: 'https://code.claude.com/docs/en/setup', enabled: true, default: true, works_in: 'chat', agents: [] },
    { id: 'codex', name: 'Codex', location: 'Windows', distro: null, binary: 'codex', path: 'C:/tools/codex.cmd',
      agent_id: 'codex', website: 'https://github.com/openai/codex', enabled: true, default: false, works_in: 'chat', agents: [] },
    { id: 'grok', name: 'Grok Build', location: 'Windows', distro: null, binary: 'grok', path: 'C:/tools/grok.exe',
      agent_id: 'grok', website: 'https://docs.grok.com/build/overview', enabled: true, default: false, works_in: 'teams', version: '2.0.25', agents: [] },
    { id: 'kimi', name: 'Kimi', location: 'Windows', distro: null, binary: 'kimi', path: 'C:/tools/kimi.exe',
      agent_id: null, website: 'https://github.com/MoonshotAI/kimi-code', enabled: false, default: false, works_in: 'teams', agents: [] },
  ],
  available: [
    { id: 'copilot', name: 'GitHub Copilot CLI', website: 'https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/install-copilot-cli',
      source: 'https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/install-copilot-cli', note: null, works_in: 'terminal',
      install: 'npm install -g @github/copilot', wsl_install: null },
    { id: 'antigravity', name: 'Antigravity', website: 'https://www.antigravity.google/docs/cli/install/', source: 'https://www.antigravity.google/docs/cli/install/',
      note: null, works_in: 'chat', install: 'irm https://antigravity.google/cli/install.ps1 | iex', wsl_install: null },
    { id: 'opencode', name: 'OpenCode', website: 'https://opencode.ai/docs/', source: 'https://opencode.ai/docs/', note: null, works_in: 'chat',
      install: 'npm install -g --allow-scripts=@opencode/cli @opencode/cli', wsl_install: null },
    // 키로 도는 하네스(D880) - 아래의 KEYS 에 그 키가 이미 있어, 이 줄은 설치만 남은 사람의 것이다
    { id: 'dsh', name: 'DeepSeek', website: 'https://github.com/deepseek-ai/deepseek-harness', source: 'https://github.com/deepseek-ai/deepseek-harness', note: null,
      works_in: 'chat_only', install: 'npm install -g @deepseek-ai/dsh', wsl_install: null },
    { id: 'devin', name: 'Devin', website: 'https://docs.devin.ai/cli', source: 'https://docs.devin.ai/cli', note: null, works_in: 'terminal', install: 'synthetic installer', wsl_install: null },
    // 구독 표에 없는 코딩 에이전트(D862) - 이 PC 의 명령이 있는 것, WSL 의 명령만 있는 것, 공식 안내만 있는 것이 하나씩이고, 띄울 길이 없는 행은 서버가 `works_in` 을 비운다
    { id: 'goose', name: 'Goose', website: 'https://goose-docs.ai/', source: 'https://goose-docs.ai/', note: null, works_in: 'terminal', install: null, wsl_install: 'synthetic unix installer' },
    { id: 'aider', name: 'Aider', website: 'https://aider.chat/', source: 'https://aider.chat/docs/install.html', note: null, works_in: 'terminal',
      install: 'python -m pip install aider-install', wsl_install: null },
    { id: 'rovo', name: 'Rovo Dev', website: 'https://support.atlassian.com/rovo/', source: 'https://support.atlassian.com/rovo/', note: null, works_in: 'terminal', install: null, wsl_install: null },
    { id: 'claude-agent-teams', name: 'Claude Agent Teams', website: 'https://code.claude.com/docs/en/agent-teams', source: 'https://code.claude.com/docs/en/agent-teams',
      note: 'A Claude Code feature; follow the official setup guide.', works_in: null, install: null, wsl_install: null },
  ],
  // Cursor 는 Grok Build 가 됐다 - 서버는 새로 깔라고 내놓지 않고 어디로 이어졌는지를 싣는다(`grok_build.annotate`)
  successors: { cursor: { id: 'grok', name: 'Grok Build', docs: 'https://docs.grok.com/build/whats-new', ready: true, agent_id: 'grok' } },
  distros: [],
  errors: [],
  logins: {
    claude: { command: 'claude auth login', docs: 'https://code.claude.com/docs/en/cli-reference', device: null },
    codex: { command: 'codex login', docs: 'https://github.com/openai/codex', device: { command: 'codex login --device-auth', site: null } },
    cursor: { command: 'cursor-agent login', docs: 'https://docs.cursor.com/en/cli/reference/authentication', device: null },
    kimi: { command: 'kimi login', docs: 'https://moonshotai.github.io/kimi-cli/en/reference/kimi-command.html', device: null },
    grok: { command: 'grok login', docs: 'https://docs.grok.com/build/cli/reference', device: { command: 'grok login --device-auth', site: null } },
    hermes: { command: 'hermes auth', docs: 'https://hermes-agent.nousresearch.com/docs/reference/cli-commands/', device: null },
    opencode: { command: 'opencode auth login', docs: 'https://opencode.ai/docs/cli/#login', device: null },
    copilot: { command: 'copilot login', docs: 'https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/authenticate-copilot-cli',
      device: { command: 'copilot login --device-code', site: 'https://github.com/login/device' } },
  },
}

/** 옛 Cursor CLI 가 깔린 PC 의 줄(D862) - `switch` 는 갈아타는 공식 명령이고 이 PC 에 새 Grok Build 가 없을 때만 온다 */
export const SWITCH_NOTE = "Sign in first if you haven't. You can go back later, and your settings, sessions and sign-ins stay on this computer. "
  + 'On a company plan, an admin has to unify the plans first.'
export const CURSOR = { id: 'cursor', name: 'Cursor', location: 'Windows', distro: null, binary: 'cursor-agent', path: 'C:/tools/cursor-agent.cmd',
  agent_id: 'cursor', website: 'https://docs.grok.com/build/whats-new', enabled: true, default: false, works_in: 'teams', agents: [],
  switch: { command: 'cursor-agent update --channel grok', docs: 'https://docs.grok.com/build/whats-new', note: SWITCH_NOTE } }

export const ROSTER = [
  { id: 'claude', name: 'Claude Code', harness_id: 'claude', runtime: 'cli', enabled: true },
  { id: 'codex', name: 'Codex', harness_id: 'codex', runtime: 'cli', enabled: true },
  { id: 'grok', name: 'Grok Build', harness_id: 'grok', runtime: 'cli', enabled: true },
  { id: 'hermes', name: 'Hermes · personal', harness_id: 'hermes', runtime: 'cli', enabled: true, engine: { wsl_distro: 'Ubuntu' } },
]

export const STATUSES = {
  claude: { id: 'claude', installed: true, logged_in: true, email: 'demo@example.com', login_available: true },
  codex: { id: 'codex', installed: true, logged_in: false, login_available: true },
  grok: { id: 'grok', installed: true, logged_in: null, login_available: true },
  hermes: { id: 'hermes', installed: true, logged_in: null, login_available: false },
}

export const KEYS = {
  keys: [
    { env: 'ANTHROPIC_API_KEY', label: 'Anthropic', provider: 'anthropic', purpose: null, docs_url: 'https://console.anthropic.com/settings/keys',
      models: ['claude-api'], configured: true, masked: null, source: 'keyring', shadowed: false },
    { env: 'OPENAI_API_KEY', label: 'OpenAI', provider: 'openai', purpose: null, docs_url: 'https://platform.openai.com/api-keys',
      models: ['openai-api'], configured: false, masked: null, source: null, shadowed: false },
    { env: 'GEMINI_API_KEY', label: 'Google', provider: 'google', purpose: null, docs_url: 'https://aistudio.google.com/apikey',
      models: ['gemini-api'], configured: false, masked: null, source: null, shadowed: false },
    { env: 'XAI_API_KEY', label: 'xAI', provider: 'xai', purpose: null, docs_url: 'https://console.x.ai/',
      models: ['grok-api'], configured: false, masked: null, source: null, shadowed: false },
    { env: 'DEEPSEEK_API_KEY', label: 'DeepSeek', provider: 'deepseek', purpose: null, docs_url: 'https://platform.deepseek.com/api_keys',
      models: ['deepseek-api', 'deepseek-v4-flash'], configured: true, masked: '••••••••TEST', source: 'file', shadowed: false },
    { env: 'AA_API_KEY', label: 'Artificial Analysis', provider: null, purpose: 'Model metrics for the Benchmarks tab and for Del\'s model comparison',
      docs_url: 'https://artificialanalysis.ai/', models: [], configured: false, masked: null, source: null, shadowed: false },
  ],
  env_path: 'C:\\Users\\you\\Nabla\\.env',
  file_mode_enforced: false,
  secure_storage: { available: true, backend: 'windows', reason: null },
}

// 원격 주소 — 게이트웨이의 공개 이름 하나(`mcp.nablanous.com`)에 OAuth 를 켠 설정이 서버에서 오는 꼴. 설정이 있는 판과 없는 판을 둘 다 그린다
export const REMOTE_SET = { configured: true, url: 'https://mcp.nablanous.com/mcp', source: 'oauth', oauth_connections: ['dot'] }
export const REMOTE_UNSET = { configured: false, url: null, source: null, oauth_connections: [] }

export const CONNECTIONS = [
  { id: 'grok-bot', kind: 'personal', service: 'grok-bot', can: { report: true }, allow: { max_permission: 'plan' }, created_at: '2026-10-20T01:00:00Z', revoked_at: null },
  { id: 'dot', kind: 'personal', service: 'chatgpt', can: { report: true }, allow: { max_permission: 'plan' }, created_at: '2026-10-21T01:00:00Z', revoked_at: null },
]
export const CONNECTION_KEYS = {
  'grok-bot': { issued_at: '2026-10-22T09:00:00Z', rotated_at: null },
  dot: null,
}

/** `/api/**` 을 모두 가짜로 받는다(인증 · 승인만 진짜 서버로). 쓰기는 `writes` 에 (방법, 경로, 본문)으로 남긴다 — 본문의 키 값은 시험이 정한 가짜다.
 *  `elsewhere` 는 목록(GET /api/connections)에는 없지만 하나 읽기(GET /api/connections/{id})에는 있는 연결 — 목록을 읽은 뒤 다른 곳에서 만든 것이다. */
export async function stubConnect(page, { theme = 'light', keys = KEYS, remote = REMOTE_SET, connections = CONNECTIONS, statuses = STATUSES,
  connectionKeys = CONNECTION_KEYS, catalog = CATALOG, roster = ROSTER, elsewhere = [], onWrite = null } = {}) {
  const writes = []
  const state = { keys: structuredClone(keys), connections: structuredClone(connections), connectionKeys: { ...connectionKeys }, statuses: structuredClone(statuses) }
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    const path = url.pathname
    if (/^\/api\/(auth|approvals)\//.test(path)) return route.continue()
    const method = req.method()
    // Agent Hub 를 열면 앱이 이 PC 의 CLI 를 한 번 훑는다(D498) - 연결 묶음이 Agent Hub › Connect agents 로 옮긴 뒤(D670) 그 부름은 이 시험들이 재는 쓰기가 아니다
    if (path === '/api/registry/roster/adopt-all') return route.fulfill({ json: { added: [], skipped: [], errors: [], disabled_models: [] } })
    if (method !== 'GET') {
      let body = null
      try { body = req.postDataJSON() } catch { body = null }
      writes.push({ method, path, body })
      if (onWrite) {
        const answer = await onWrite({ method, path, body, state })
        if (answer) return route.fulfill(answer)
      }
    }
    if (path === '/api/settings') return route.fulfill({ json: { theme } })
    if (path === '/api/settings/api-keys') {
      if (method === 'PUT') return route.fulfill({ json: { ok: true, changed: [], keys: state.keys.keys, secure_storage: state.keys.secure_storage } })
      return route.fulfill({ json: state.keys })
    }
    if (path === '/api/agent-catalog') return route.fulfill({ json: catalog })
    if (path === '/api/registry/roster') return route.fulfill({ json: roster })
    const status = path.match(/^\/api\/registry\/roster\/([^/]+)\/status$/)
    if (status) return route.fulfill({ json: state.statuses[decodeURIComponent(status[1])] || { installed: false, logged_in: null } })
    if (path === '/api/connections') return route.fulfill({ json: { connections: state.connections, remote_mcp: remote } })
    const key = path.match(/^\/api\/connections\/([^/]+)\/key$/)
    if (key && method === 'GET') {
      const id = decodeURIComponent(key[1])
      return route.fulfill({ json: { connection: id, key: state.connectionKeys[id] ?? null } })
    }
    const one = path.match(/^\/api\/connections\/([^/]+)$/)
    if (one && method === 'GET') {
      const id = decodeURIComponent(one[1])
      const doc = [...state.connections, ...elsewhere].find((c) => c?.id === id)
      return doc ? route.fulfill({ json: doc }) : route.fulfill({ status: 404, json: { detail: 'Connection not found' } })
    }
    if (path === '/api/platform-agents/del/candidates') return route.fulfill({ json: { platform: 'del', candidates: [], pinned: null } })
    if (path === '/api/usage/accounts' || path === '/api/settings/usage-accounts') return route.fulfill({ json: { accounts: [], vendors: [] } })
    if (path === '/api/notifications') return route.fulfill({ json: { channels: [], subscriptions: [] } })
    if (path === '/api/chat/sessions') return route.fulfill({ json: { sessions: [] } })
    if (path === '/api/runs/active') return route.fulfill({ json: { runs: [] } })
    if (path === '/api/registry/models') return route.fulfill({ json: [] })
    return route.fulfill({ json: [] })
  })
  return { writes, state }
}

/**
 * 옛 Settings › Connections 의 묶음이 선 자리를 연다(D670) - 구독 · 개인 에이전트(`connect`, 기본)는 Agent Hub › Connect agents, API 키(`keys`)는 Settings › API keys,
 * 원격 MCP(`remote`)는 Settings › Agent access 다. 그 자리(화면 · 칸)를 돌려준다.
 */
export async function openSettings(page, part = 'connect') {
  await page.goto('/')
  if (part === 'connect') return openConnectAgents(page)
  const pane = await openSettingsSection(page, part === 'keys' ? 'api-keys' : 'agent-access')
  if (part === 'keys') await pane.getByTestId('connect-api-keys').waitFor()
  return pane
}
