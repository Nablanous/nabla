// Agent Hub 스펙의 공용 가짜 데이터(스펙이 아니다 - testMatch 는 *.spec.js 만 본다). 로스터 · 팀 · Personal agents · 연결은 전부 지어낸 표본이고 실제 CLI · 로그인 · 모델 호출 · 연결 열쇠는 없다.
// 팀 목록은 `GET /api/structures` 를 통째로 가짜로 답한다(서버에 저장하지 않으니 격리 인스턴스가 없어도 카드와 플로우를 잴 수 있다). 카드가 읽는 run 줄은 `/api/runs` 가짜다.
export const ROSTER = [
  { id: 'claude-code', name: 'Claude Code', harness_id: 'claude', runtime: 'cli', engine: { command: 'claude', model_id: 'claude-code' } },
  { id: 'codex', name: 'Codex', harness_id: 'codex', runtime: 'cli', engine: { command: 'codex', model_id: 'codex' } },
  { id: 'antigravity', name: 'Antigravity', harness_id: 'antigravity', runtime: 'cli', engine: { command: 'agy' } },
  { id: 'grok', name: 'Grok Build', harness_id: 'grok', runtime: 'cli', engine: { command: 'grok', model_id: 'grok-cli' } },
  { id: 'kimi', name: 'Kimi', harness_id: 'kimi', runtime: 'cli', engine: { command: 'kimi', model_id: 'kimi' } },
  { id: 'cursor', name: 'Cursor', harness_id: 'cursor', runtime: 'cli', engine: { command: 'cursor-agent' } },
]
export const READY = { installed: true, logged_in: true, key: 'not_needed', login_available: true, readiness: { state: 'ready', reason: 'Signed in', source: 'check', at: null } }
export const STATUSES = Object.fromEntries(ROSTER.map((a) => [a.id, READY]))

// 하네스마다 [서버가 붙이는 이름(registry/harnesses.json), 모델 카탈로그의 id, 이 표본이 고른 모델]
const HARNESS = { claude: ['Claude', 'claude-code', 'claude-opus-4-8'], codex: ['Codex', 'codex', 'gpt-5.6-codex'], grok: ['Grok Build', 'grok-cli', 'grok-4.5'], kimi: ['Kimi', 'kimi', 'kimi-k3'] }
/** 사람이 만든 특화 에이전트 하나 - 서버의 로스터 응답이 내는 꼴이다(`agent_class: 'custom'` · 하네스의 이름 `harness_name`). `model` 이 null 이면 그 하네스의 제 모델로 돈다 */
export const specialized = (id, name, base = 'claude', model = HARNESS[base][2], extra = {}) => ({
  id, name, harness_id: base, harness_name: HARNESS[base][0], runtime: 'cli', source: 'user', agent_class: 'custom', enabled: true,
  engine: { command: base, model_id: HARNESS[base][1], ...(model && { submodel: model }) }, ...extra,
})
/** Agent Hub 의 홈에 카드로 서는 표본 여섯(D769) - 하네스 넷, 한글 이름, 제 모델을 고르지 않은 에이전트가 하나씩 든다 */
export const SPECIALIZED = [
  specialized('code-reviewer', 'Code reviewer', 'claude'), specialized('market-researcher', '시장 조사 담당', 'grok'), specialized('data-analyst', 'Data analyst', 'codex'),
  specialized('blog-writer', '블로그 작가', 'claude', 'claude-sonnet-5'), specialized('customer-support', 'Customer support', 'claude', null), specialized('translator', 'Translator', 'kimi'),
]
/** 기본 에이전트까지 든 로스터 - 기본 에이전트는 홈에 카드가 없고(Providers 가 보인다) 팀의 단계와 특화 에이전트의 바탕으로만 나온다 */
export const HUB_ROSTER = [...ROSTER.map((a) => ({ ...a, agent_class: 'base' })), ...SPECIALIZED]
export const HUB_STATUSES = Object.fromEntries(HUB_ROSTER.map((a) => [a.id, READY]))
/** 표본 여섯의 얼굴 - 서버가 이름에서 고르는 것(`GET /api/registry/agent-pictures`)과 같은 뜻이다. 로스터를 스텁하면 서버는 이 에이전트들을 모르므로 얼굴 목록도 함께 답한다 */
export const PICTURES = {
  'code-reviewer': { icon: 'review', color: 'blue', head: 'twin' }, 'market-researcher': { icon: 'research', color: 'teal', head: 'antenna' }, 'data-analyst': { icon: 'chart', color: 'green', head: 'hexa' },
  'blog-writer': { icon: 'pen', color: 'amber', head: 'band' }, 'customer-support': { icon: 'chat', color: 'violet', head: 'phones' }, translator: { icon: 'globe', color: 'amber', head: 'cat' },
}
export const stubPictures = (page, pictures = PICTURES) => page.route((url) => url.pathname === '/api/registry/agent-pictures',
  (route) => (route.request().method() === 'GET' ? route.fulfill({ json: pictures }) : route.fallback()))
/** 그림용 - 이 컴퓨터의 이름(Personal Agents 묶음의 `Run on`)을 지어낸 이름으로 바꾼다. 실제 기기 이름이 그림에 찍히지 않게 */
export const stubComputerName = (page, name = 'Office PC') => page.route('**/api/connect/status', async (route) => {
  const response = await route.fetch()
  const body = await response.json()
  return route.fulfill({ response, json: { ...body, this_device: body.this_device ? { ...body.this_device, name } : body.this_device } })
})

// 장착판과 고르기 창이 읽는 도서관의 표본 - 스킬 · Studio 도구 · MCP 서버. 붙일 수 없는 서버(비밀이 필요한 것 · 꺼진 것 · 원격)가 하나씩 든다
const skill = (file, title, description) => ({ file, name: file.replace(/\.md$/, ''), title, description, tags: [], draft: false, reasons: [], visibility: 'public', used_by: { agents: [], teams: [] } })
export const SKILLS = [skill('review_checklist.md', 'Review checklist', 'Checks a change for bugs before it ships'), skill('code_review.md', 'Code review', 'Reviews a pull request'),
  skill('source_check.md', '출처 확인', '주장마다 근거를 확인합니다')]
const tool = (id, name, description, operation, parameters, attachedAgentIds = []) => ({ id, name, description, operation, parameters, attachedAgentIds, icon: 'wrench', published: false,
  visibility: 'private', editable: true, version: 'a'.repeat(64), shareUrl: null, provenance: { author: 'user' } })
export const TOOLS = [tool('diff_summary', 'Diff summary', 'Lists what changed in a patch', 'template', ['diff'], ['code-reviewer']),
  tool('unit_convert', 'Unit converter', 'Converts lengths and weights', 'template', ['value', 'unit']), tool('json_pick', 'JSON picker', 'Reads one value out of JSON', 'json_pointer', ['json'])]
const server = (id, name, notes, extra = {}) => ({ id, name, notes, transport: 'stdio', command: 'npx', args: ['-y', id], enabled: true, source: 'user', env: {}, secret_env: [], secrets: [],
  connectable: true, reason: '', ...extra })
export const SERVERS = [server('sentry', 'mcp-server-sentry', 'Errors from production'), server('warehouse', 'Data warehouse', 'Read-only SQL'),
  server('mail', 'Mail archive', 'Search old mail', { connectable: false, secret_env: ['MAIL_TOKEN'], secrets: [{ env: 'MAIL_TOKEN', configured: false }] }),
  server('old_wiki', 'Old wiki', 'Read-only pages', { enabled: false }),
  server('web_index', 'Web index', 'Search the web', { transport: 'http', url: 'https://index.example.test/mcp', command: undefined, args: undefined })]
/** 도서관의 목록 셋을 가짜로 답한다(읽기만 - 쓰기는 그대로 지나간다) */
export async function stubLibrary(page, { skills = SKILLS, tools = TOOLS, servers = SERVERS } = {}) {
  const lists = { '/api/skills': { skills, tags: [] }, '/api/studio/tools': { tools }, '/api/mcp/servers': { servers } }
  await page.route((url) => url.pathname in lists, (route) => (route.request().method() === 'GET'
    ? route.fulfill({ json: lists[new URL(route.request().url()).pathname] }) : route.fallback()))
}

const T = { mode: 'relay', payload: 'full' }
const policy = { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 }
const node = (id, agent, title, extra = {}) => ({ id, agent_ref: agent, role: { title }, role_prompt: `Act as ${title}`, ...extra })
const team = (id, name, description, nodes, edges, { runs = 0, group } = {}) => ({
  meta: { id, name, version: 1, status: 'draft', description, ...(group ? { group } : {}), stats: { runs } },
  graph: { nodes, edges, parallel_groups: [], final_output: nodes[nodes.length - 1].id },
  policy, base_version: 'fixture',
})

/** 같은 순서의 사슬 하나: 연구 → 요약 → 사실 확인(orchestrator 없음) */
export const RESEARCH_TEAM = team('research-scan', 'Research Scan', 'Web research, a cited summary and an independent fact check',
  [node('research', 'antigravity', 'Research'), node('summary', 'claude-code', 'Summary'), node('factcheck', 'codex', 'Fact check')],
  [{ from: 'research', to: 'summary', transfer: T }, { from: 'summary', to: 'factcheck', transfer: T }], { runs: 2 })

/** orchestrator(감독자)가 이끌고 reviewer 가 coder 로 되돌리는 루프가 있는 팀 */
export const LEAD_TEAM = team('build-review', 'Build and review', 'A lead splits the work and the reviewer sends it back until it passes',
  [node('lead', 'claude-code', 'Lead', { dispatch: true, output_contract: 'structured_json', output_schema: { next: 'coder|done' } }),
    node('coder', 'codex', 'Coder'), node('reviewer', 'kimi', 'Reviewer', { output_contract: 'structured_json', output_schema: { verdict: 'pass|revise' } }),
    node('docs', 'grok', 'Docs')],
  [{ from: 'lead', to: 'coder', condition: "output.next == 'coder'", transfer: T }, { from: 'coder', to: 'reviewer', transfer: T },
    { from: 'reviewer', to: 'coder', condition: "output.verdict == 'revise'", transfer: T }, { from: 'reviewer', to: 'docs', condition: "output.verdict == 'pass'", transfer: T }],
  { runs: 8 })

/** 한 단계에 병렬 노드가 둘인 팀 */
export const FANOUT_TEAM = team('daily-digest', 'Daily digest', 'Collect once, summarize and translate side by side, then publish',
  [node('collect', 'grok', 'Collect'), node('summarize', 'claude-code', 'Summarize'), node('translate', 'kimi', 'Translate'), node('publish', 'cursor', 'Publish')],
  [{ from: 'collect', to: 'summarize', transfer: T }, { from: 'collect', to: 'translate', transfer: T },
    { from: 'summarize', to: 'publish', transfer: T }, { from: 'translate', to: 'publish', transfer: T }])

export const TEAMS = [RESEARCH_TEAM, LEAD_TEAM, FANOUT_TEAM]

/** 팀 목록 · run 목록을 가짜로 답한다. 목록 응답은 문서의 배열이고 run 은 `{total, runs}` 다. */
export async function stubTeams(page, teams = TEAMS, runs = []) {
  await page.route((url) => url.pathname === '/api/structures', (route) => (route.request().method() === 'GET'
    ? route.fulfill({ json: teams }) : route.continue()))
  await page.route((url) => url.pathname === '/api/runs', (route) => route.fulfill({ json: { total: runs.length, runs } }))
}

const ago = (ms) => new Date(Date.now() - ms - 30_000).toISOString()
const HOUR = 3_600_000
/** 연결하기 전에도 Personal Agents 에 서는 클라우드 서비스(personalServices.js 의 표) - 표의 순서다 */
export const CLOUD = ['Grok Bot', 'Dots', 'Muse', 'Duet', 'Gemini']
/** 개인 에이전트 개요의 줄 - Jason(Hermes)은 등록된 에이전트이고 나머지 클라우드 셋은 연결 · 열쇠에서 상태가 읽힌다 */
export const JASON = { id: 'jason', name: 'Jason', service: 'hermes', connection: 'hermes-jason', status: 'active', max_permission: 'edits', last_report_at: ago(3 * HOUR) }

const conn = (id, service, extra = {}) => ({
  schema: 1, id, kind: 'personal', service, tenant: id, transport: 'stdio', can: { report: true, team_drafts: true, memory_read: true, library: true },
  allow: { agents: [], teams: [], workspace_roots: [], max_permission: 'plan' }, auto_accept: [], created_at: ago(30 * HOUR), updated_at: ago(30 * HOUR), revoked_at: null, ...extra,
})
/** 클라우드 셋의 표본 상태 - Grok Bot 은 열쇠까지, Muse 는 연결만, dot 은 연결이 없다 */
export const CONNECTIONS = {
  connections: [conn('grok-bot', 'grok-bot'), conn('muse', 'muse')],
  keys: { 'grok-bot': { issued_at: ago(2 * HOUR), rotated_at: null } },
}
