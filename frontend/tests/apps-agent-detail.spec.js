// Agent Hub › 에이전트 상세 › Apps(MK4, agent-apps-gallery PRD §3.2 - D517 부터 앱을 잇는 유일한 자리다): 카탈로그의 앱마다 마크와 한 줄, 더해진 앱은 상태와 관리 단추,
// 아직 없는 앱은 `Connect`. 닿지 않는 에이전트는 이유 한 줄과 그 에이전트가 **낸** 요청 목록만 보인다 - 요청 기록의 `agent_id` 는 낸 쪽이 아니라 대상이므로
// 요청자(`origin` · `requested_by`)로 맞춘다(순수 모델 시험이 앞에, 화면 시험이 뒤에 있다). 에이전트 카드는 apps-fixtures 의 ROSTER 스텁이고 `/api/apps/**` 는 stubApps 가 답한다.
// 잇기 창은 apps-connect-dialog.spec.js, 끝까지 잇고 빼는 흐름은 apps-complete.spec.js, 개인 에이전트(dot 따위)의 Apps 창은 apps-personal.spec.js 에 있다.
import { test, expect } from './nablaTest.js'
import * as v from '../src/features/marketplace/catalogView.js'
import { AGENTS, CHAT_DELIVERY, CLAUDE_DELIVERY, NEEDS_SETTING, SHELL_WARNING, conn, connectedRow, openAgentApps, pick, stubApps, writes } from './apps-fixtures.js'

// 서버 문서의 요청 한 줄 - 대상(`agent_id`)과 낸 쪽(`origin` · `requested_by`)이 다르다
const via = (connection) => ({ origin: { kind: 'connection', connection_id: connection }, requested_by: `connection:${connection}` })
const MIXED = { requests: [
  { id: 'r1', agent_id: 'claude', app: 'github', state: 'pending', ...via('dot') },                                                                       // dot 이 Claude 를 위해
  { id: 'r2', agent_id: 'hermes', app: 'linear', state: 'approved', ...via('dot') },                                                                     // dot 이 Hermes 를 위해
  { id: 'r3', agent_id: 'codex', app: 'notion', state: 'pending', ...via('grok-bot') },
  { id: 'r4', agent_id: 'claude', app: 'slack', state: 'pending', origin: { kind: 'chat', chat_id: 'c1' }, requested_by: 'agent:claude' },              // Claude 가 자기를 위해
  { id: 'r5', agent_id: 'codex', app: 'supabase', state: 'connected', origin: { kind: 'run', run_id: 'run9', node: 'lead' }, requested_by: 'agent:hermes' },   // Hermes 가 Codex 를 위해
  { id: 'r6', agent_id: 'claude', app: 'github', state: 'denied', origin: { kind: 'apps_tab' } },                                                        // 사람이 Apps 탭에서
  { id: 'r7', agent_id: 'hermes', app: 'github', state: 'expired' },                                                                                     // 낸 쪽을 알 수 없다
  { id: 'r8', agent_id: 'codex', app: 'slack', state: 'pending', ...via('codex') },                                                                      // 연결 id 가 에이전트 id 와 같은 글
  { id: '', agent_id: 'claude', app: 'x', state: 'pending' },
] }
const ids = (list) => list.map((r) => r.id)

test('the requester comes from origin and requested_by, never from agent_id (that is the target)', () => {
  // 연결 출처면 그 연결이 낸 쪽이다 - agent_id 는 대상이고, origin 이 requested_by 보다 먼저다
  expect(v.requesterOf({ agent_id: 'claude', origin: { kind: 'connection', connection_id: 'dot' } })).toEqual({ kind: 'connection', id: 'dot' })
  expect(v.requesterOf({ agent_id: 'claude', origin: { kind: 'connection', connection_id: 'dot' }, requested_by: 'agent:claude' })).toEqual({ kind: 'connection', id: 'dot' })
  expect(v.requesterOf({ origin: { kind: 'connection' }, requested_by: 'connection:muse' })).toEqual({ kind: 'connection', id: 'muse' })
  // requested_by 의 세 철자: connection:<id> · agent:<id> · 접두 없는 글(에이전트 id) - 대화 · run 출처에서도 같다
  expect(v.requesterOf({ requested_by: 'connection:grok-bot' })).toEqual({ kind: 'connection', id: 'grok-bot' })
  expect(v.requesterOf({ requested_by: 'agent:hermes' })).toEqual({ kind: 'agent', id: 'hermes' })
  expect(v.requesterOf({ requested_by: 'hermes' })).toEqual({ kind: 'agent', id: 'hermes' })
  expect(v.requesterOf({ origin: { kind: 'chat', chat_id: 'c1' }, requested_by: ' agent:codex ' })).toEqual({ kind: 'agent', id: 'codex' })
  expect(v.requesterOf({ origin: { kind: 'run', run_id: 'r1', node: 'lead' }, requested_by: 'hermes' })).toEqual({ kind: 'agent', id: 'hermes' })
  // 사람이 Apps 탭에서 한 요청은 접두 없는 requested_by 가 있어도 에이전트가 아니다
  expect(v.requesterOf({ origin: { kind: 'apps_tab' }, requested_by: 'session' })).toEqual({ kind: 'person', id: '' })
  // 모르는 것은 unknown 이다 - 특히 대상(agent_id)을 낸 쪽으로 읽지 않는다
  const unknown = { kind: 'unknown', id: '' }
  for (const raw of [{ agent_id: 'claude' }, { agent_id: 'claude', origin: { kind: 'chat', chat_id: 'c' } }, { requested_by: '' }, { requested_by: 'agent:' },
    { requested_by: 'connection: ' }, { requested_by: 'session:abc' }, { requested_by: 'Agent:claude' }, { requested_by: 7 }, { requested_by: { id: 'dot' } },
    { origin: 'connection' }, { origin: { kind: 'connection', connection_id: 7 } }, {}, null, undefined, 7]) {
    expect(v.requesterOf(raw)).toEqual(unknown)
  }
})

test('a request row keeps its target, origin and requested_by next to the derived requester', () => {
  expect(v.requestRow({ id: 'r1', agent_id: 'claude', app: 'github', state: 'pending', ...via('dot') })).toEqual({
    id: 'r1', target: 'claude', app: 'github', state: 'pending', label: 'Waiting for you',
    origin: { kind: 'connection', id: 'dot' }, requestedBy: 'connection:dot', requester: { kind: 'connection', id: 'dot' },
  })
  expect(v.requestRow({ id: 'r2', origin: { kind: 'chat', chat_id: 'c1' } }).origin).toEqual({ kind: 'chat', id: 'c1' })
  expect(v.requestRow({ id: 'r3', origin: { kind: 'run', run_id: 'run9', node: 'lead' } }).origin).toEqual({ kind: 'run', id: 'run9' })
  expect(v.requestRow({ id: 'r4', state: 'odd_state' })).toMatchObject({ target: '', app: '', label: 'Odd state', origin: { kind: '', id: '' }, requestedBy: '', requester: { kind: 'unknown', id: '' } })
  expect(v.requestRow({ agent_id: 'claude' })).toBeNull()
  expect(v.requestRow(null)).toBeNull()
})

test('requests are filtered by who asked: a request from dot to Claude is dot\'s, not Claude\'s', () => {
  const all = v.requestRows(MIXED)
  expect(ids(all)).toEqual(['r1', 'r2', 'r3', 'r4', 'r5', 'r6', 'r7', 'r8'])         // 이름 없는 줄(id 가 빈)은 버린다
  // 개인 연결이 낸 요청 - 대상이 다른 에이전트여도 낸 연결의 목록에 오른다
  expect(ids(v.requestsFromConnection(all, 'dot'))).toEqual(['r1', 'r2'])
  expect(ids(v.requestsFromConnection(all, 'grok-bot'))).toEqual(['r3'])
  expect(v.requestsFromConnection(all, 'muse')).toEqual([])
  // 로스터 에이전트가 낸 요청 - 대상이 그 에이전트인 줄(r1 · r6 · r7)은 그 에이전트가 낸 것이 아니다
  expect(ids(v.requestsFromAgent(all, 'claude'))).toEqual(['r4'])
  expect(ids(v.requestsFromAgent(all, 'hermes'))).toEqual(['r5'])
  expect(v.requestsFromAgent(all, 'kimi')).toEqual([])
  // 연결 id 와 에이전트 id 는 이름공간이 다르다 - 같은 글이어도 서로의 줄을 가져오지 않는다
  expect(ids(v.requestsFromConnection(all, 'codex'))).toEqual(['r8'])
  expect(v.requestsFromAgent(all, 'codex')).toEqual([])
  expect(v.requestsFromAgent(all, 'dot')).toEqual([])
  // 낸 쪽을 모르는 요청(r7)과 사람의 요청(r6)은 어느 쪽 목록에도 없다
  for (const row of [...v.requestsFromConnection(all, 'dot'), ...v.requestsFromAgent(all, 'hermes'), ...v.requestsFromAgent(all, 'claude')]) {
    expect(['r6', 'r7']).not.toContain(row.id)
  }
  // 대상으로 거르면(예전의 agent_id 거름) 반대가 된다 - dot 의 요청이 Claude · Hermes 의 것으로 읽히고 낸 적 없는 줄까지 섞인다
  const byTarget = (id) => all.filter((r) => r.target === id)
  expect(ids(byTarget('claude'))).toEqual(['r1', 'r4', 'r6'])
  expect(ids(byTarget('hermes'))).toEqual(['r2', 'r7'])
  expect(v.requestRows(null)).toEqual([])
  expect(v.requestRows({})).toEqual([])
})

test('a request says "for <target>" unless the agent asked for itself', () => {
  const all = v.requestRows(MIXED)
  const row = (id) => all.find((r) => r.id === id)
  const names = { claude: 'Claude Code', codex: 'Codex' }
  const nameOf = (id) => names[id] || id
  expect(v.requestTarget(row('r1'), nameOf)).toBe('Claude Code')       // dot -> Claude
  expect(v.requestTarget(row('r5'), nameOf)).toBe('Codex')             // Hermes -> Codex
  expect(v.requestTarget(row('r2'), nameOf)).toBe('hermes')            // 이름을 모르는 대상은 id 그대로
  expect(v.requestTarget(row('r4'), nameOf)).toBe('')                  // Claude -> Claude: 자기 자신을 위한 요청
  expect(v.requestTarget(row('r8'), nameOf)).toBe('Codex')             // 연결 codex -> 에이전트 codex: 낸 쪽이 다른 이름공간이라 자기 자신이 아니다
  expect(v.requestTarget(row('r6'), nameOf)).toBe('Claude Code')       // 사람 -> Claude
  expect(v.requestTarget({ target: '', requester: { kind: 'connection', id: 'dot' } }, nameOf)).toBe('')
  expect(v.requestTarget(row('r1'))).toBe('claude')                    // 이름 함수가 없으면 id
})

const withApps = () => [
  { ...AGENTS[0], connections: [conn('github', { credential: 'bearer', secret_ref: true })] },
  { ...AGENTS[1], connections: [conn('linear', { credential: 'oauth_dcr', scopes: ['read'] })] },
  AGENTS[2], AGENTS[3],
].map((a) => structuredClone(a))

test('the apps window lists every catalog app once with its mark: the ones on this agent show their state and controls, the others show Connect', async ({ page }) => {
  const state = await stubApps(page, { agents: withApps() })
  await openAgentApps(page, 'claude')
  // 레일에는 Apps 가 없다 - 앱을 잇는 자리는 에이전트 상세다
  await expect(page.locator('aside').getByRole('button', { name: 'Apps', exact: true })).toHaveCount(0)

  const pane = page.getByTestId('agent-apps')
  // 분류 구역마다 그 분류의 앱 - 카탈로그 아홉이 한 번씩, 더해진 GitHub 은 연결 줄이고 나머지는 `Connect` 줄이다. 다리에 붙을 수 없는 Supabase(`needs_setting`,
  // D661 5)는 `Connect` 대신 그 까닭 한 줄이다
  await expect(pane.locator('[data-testid^="agent-apps-section-"] h3')).toHaveText(['Productivity', 'Developer', 'Data', 'Browser & files'])
  await expect(pane.locator('[data-app-row]')).toHaveCount(9)
  await expect(pane.locator('[data-testid^="installed-row-"]')).toHaveCount(1)
  await expect(pane.locator('[data-testid^="agent-app-connect-"]')).toHaveCount(7)
  await expect(page.getByTestId('agent-app-connect-supabase')).toHaveCount(0)
  await expect(page.getByTestId('agent-app-needs-setting-supabase')).toHaveText(NEEDS_SETTING)
  for (const row of await pane.locator('[data-app-row]').all()) await expect(row.locator('[data-logo]').first()).toBeVisible()
  const github = connectedRow(page, 'claude', 'github')
  await expect(pane.getByTestId('agent-apps-section-developer')).toContainText('GitHub')
  await expect(github.getByTestId('installed-state')).toHaveText('Connected')
  await expect(page.getByTestId('agent-app-connect-github')).toHaveCount(0)
  // 다른 에이전트의 앱은 이 에이전트의 보기에 없다 - Codex 에 있는 Linear 는 여기서 아직 잇지 않은 앱이다
  await expect(connectedRow(page, 'codex', 'linear')).toHaveCount(0)
  await expect(page.getByTestId('agent-app-connect-linear')).toHaveAccessibleName('Connect Linear')

  // 경고는 줄에 펴 두지 않는다
  await expect(page.getByTestId('agent-apps-view')).not.toContainText(SHELL_WARNING)
  await pick(page, 'agent-apps-menu', 'agent-apps-about')
  const about = page.getByTestId('ask-box')
  await expect(about).toContainText(SHELL_WARNING)
  await about.getByRole('button', { name: 'OK' }).click()

  // 이 창에서 쓴다 - 서버의 같은 기록이다
  await pane.getByTestId('installed-switch-claude-github').click()
  await expect(pane.getByTestId('installed-switch-claude-github')).toHaveAttribute('aria-checked', 'false')
  await expect(github.getByTestId('installed-state')).toHaveText('Off')
  expect(writes(state).map((c) => c.body)).toEqual([{ enabled: false, base_revision: 0 }])
})

// 대상(`agent_id`)이 같아도 낸 쪽이 다르면 다른 줄이다 - 예전에는 `agent_id === 'hermes'` 인 줄(dot 이 Hermes 를 위해 낸 것, 사람의 것, 낸 쪽을 모르는 것)이 전부 Hermes 의 요청으로 보였다
const HERMES_REQUESTS = [
  { id: 'apr_1', agent_id: 'codex', app: 'github', state: 'pending', origin: { kind: 'run', run_id: 'run_1', node: 'lead' }, requested_by: 'agent:hermes' },     // Hermes 가 Codex 를 위해
  { id: 'apr_2', agent_id: 'hermes', app: 'linear', state: 'approved', origin: { kind: 'chat', chat_id: 'chat_1' }, requested_by: 'hermes' },                     // Hermes 가 자기를 위해
  { id: 'apr_3', agent_id: 'hermes', app: 'slack', state: 'pending', ...via('dot') },                                                                            // dot 이 Hermes 를 위해
  { id: 'apr_4', agent_id: 'hermes', app: 'notion', state: 'pending', origin: { kind: 'apps_tab' } },                                                           // 사람이 Apps 에서
  { id: 'apr_5', agent_id: 'hermes', app: 'supabase', state: 'pending' },                                                                                        // 낸 쪽을 알 수 없다
  { id: 'apr_6', agent_id: 'claude', app: 'slack', state: 'pending', origin: { kind: 'chat', chat_id: 'chat_2' }, requested_by: 'agent:claude' },              // 다른 에이전트의 것
]

test('an agent that cannot take apps shows the reason and what it asked for, matched by who asked and not by the target', async ({ page }) => {
  await stubApps(page, { agents: withApps(), requests: HERMES_REQUESTS })
  await openAgentApps(page, 'hermes')
  const pane = page.getByTestId('agent-apps')
  await expect(pane.getByTestId('agent-apps-reason')).toHaveText('Not available for agents running in WSL yet')
  // 닿지 않는 에이전트에는 새로 잇는 길이 없다 - `Connect` 가 없고 Custom MCP 는 꺼져 있다. 그래도 목록은 열린다(찾기도 된다)
  await page.getByTestId('agent-apps-menu').click()
  await expect(page.getByTestId('agent-apps-custom')).toHaveAttribute('aria-disabled', 'true')
  await expect(page.getByTestId('agent-apps-custom')).toHaveAttribute('title', 'Not available for agents running in WSL yet')
  await page.keyboard.press('Escape')
  await expect(pane.locator('[data-testid^="agent-app-connect-"]')).toHaveCount(0)
  await expect(page.getByTestId('agent-apps-search')).toBeVisible()
  const requests = pane.getByTestId('agent-apps-requests')
  await expect(requests).toContainText('Requests from this agent')
  // Hermes 가 낸 둘뿐이다: Codex 를 위해 낸 것은 `for Codex` 로 대상을 말하고, 자기를 위해 낸 것은 대상을 말하지 않는다
  await expect(requests.getByTestId('agent-apps-requests-title')).toHaveText(['GitHub for Codex', 'Linear'])
  await expect(requests.getByTestId('agent-apps-requests-state')).toHaveText(['Waiting for you', 'Approved'])
  await expect(requests.getByRole('listitem')).toHaveCount(2)
  // dot 이 Hermes 를 위해 낸 것(Slack) · 사람의 것(Notion) · 낸 쪽을 모르는 것(Supabase) · 다른 에이전트의 것은 Hermes 의 요청이 아니다
  for (const other of ['Slack', 'Notion', 'Supabase']) await expect(requests).not.toContainText(other)
  // 앱이 하나도 없어도 목록은 선다 - 이름이 여는 창은 정보뿐이고 왜 잇지 못하는지 말한다
  await expect(pane.getByTestId('installed-agent-hermes')).toBeVisible()
  await expect(pane.locator('[data-testid^="agent-app-row-"]').first()).toBeVisible()
  await pane.getByTestId('agent-app-open-github').click()
  const info = page.getByTestId('connect-app')
  await expect(info.getByRole('heading', { name: 'GitHub', exact: true })).toBeVisible()
  await expect(info.getByTestId('connect-app-blocked')).toHaveText('Not available for agents running in WSL yet')
  await expect(info.getByTestId('connect-app-confirm')).toHaveCount(0)
  await info.getByTestId('connect-app-close').click()
  await expect(info).toHaveCount(0)
})

test('an agent that cannot take apps keeps the ones it has: they can be turned off but not on, and nothing new can be connected', async ({ page }) => {
  const hermes = { ...AGENTS[2], connections: [conn('github', { credential: 'bearer', secret_ref: true }), conn('notion', { credential: 'oauth_dcr', enabled: false })] }
  await stubApps(page, { agents: [AGENTS[0], AGENTS[1], hermes, AGENTS[3]].map((a) => structuredClone(a)) })
  await openAgentApps(page, 'hermes')
  const pane = page.getByTestId('agent-apps')
  await expect(pane.getByTestId('agent-apps-reason')).toHaveText('Not available for agents running in WSL yet')
  // 더해진 두 앱은 관리 단추를 든 줄이고 나머지 앱의 줄에는 `Connect` 가 없다
  await expect(pane.locator('[data-app-row][data-kind="connected"]')).toHaveCount(2)
  await expect(pane.locator('[data-testid^="agent-app-connect-"]')).toHaveCount(0)
  await expect(pane.getByTestId('installed-switch-hermes-github')).toBeEnabled()
  await expect(pane.getByTestId('installed-switch-hermes-notion')).toBeDisabled()
  await expect(pane.getByTestId('installed-remove-hermes-notion')).toBeEnabled()
})

test('an agent that cannot take apps keeps Restore previous after its last app is removed, and Restore brings the app back', async ({ page }) => {
  const hermes = { ...AGENTS[2], connections: [conn('notion', { credential: 'oauth_dcr', enabled: false })] }
  const state = await stubApps(page, { agents: [AGENTS[0], AGENTS[1], hermes, AGENTS[3]].map((a) => structuredClone(a)) })
  await openAgentApps(page, 'hermes')
  const pane = page.getByTestId('agent-apps')
  await page.getByTestId('agent-apps-menu').click()
  await expect(page.getByTestId('agent-apps-trademarks')).toBeVisible()
  await expect(page.getByTestId('installed-restore-hermes')).toHaveCount(0)        // 아직 되돌릴 판이 없다
  await page.keyboard.press('Escape')
  await pane.getByTestId('installed-remove-hermes-notion').click()
  const ask = page.getByTestId('ask-box')
  await ask.getByRole('button', { name: 'Remove', exact: true }).click()
  // 줄이 하나도 남지 않아도 되돌릴 길은 남는다 - 새로 잇지 못하는 에이전트라 앱을 되찾을 자리가 여기뿐이다
  await expect(pane.locator('[data-app-row][data-kind="connected"]')).toHaveCount(0)
  await pick(page, 'agent-apps-menu', 'installed-restore-hermes')
  await expect(ask).toContainText('Restore the previous apps?')
  await ask.getByRole('button', { name: 'Restore', exact: true }).click()
  await expect(connectedRow(page, 'hermes', 'notion')).toBeVisible()
  await expect(pane.getByTestId('installed-switch-hermes-notion')).toHaveAttribute('aria-checked', 'false')
  expect(writes(state).map((c) => [c.method, c.path])).toEqual([['DELETE', '/api/apps/agents/hermes/connections/notion'], ['POST', '/api/apps/agents/hermes/restore']])
})

// 앱이 하나도 없지만 되돌릴 판(백업)은 있는 에이전트 - 어느 모양에서든 Restore previous 가 선다
const SAVED = { revision: 1, backups: [{ revision: 0, connections: [conn('github', { enabled: false })] }] }
for (const { name, id, catalog, failCatalog, empty } of [
  { name: 'an agent that cannot take apps', id: 'hermes' },
  { name: 'a catalog that cannot be read', id: 'claude', failCatalog: true },
  { name: 'an empty catalog', id: 'claude', catalog: [], empty: 'No apps to connect yet' },
]) {
  test(`Restore previous shows with no apps left but a saved set: ${name}`, async ({ page }) => {
    const agents = AGENTS.map((a) => structuredClone(a.id === id ? { ...a, ...SAVED } : a))
    const state = await stubApps(page, { agents, ...(catalog ? { catalog } : {}) })
    if (failCatalog) await page.route('**/api/apps/catalog', (route) => route.fulfill({ status: 500, json: { detail: 'down' } }))
    await openAgentApps(page, id)
    const pane = page.getByTestId('agent-apps')
    await expect(pane.locator('[data-app-row][data-kind="connected"]')).toHaveCount(0)
    if (empty) await expect(pane.getByTestId('agent-apps-empty')).toHaveText(empty)
    else await expect(pane.getByTestId('agent-apps-empty')).toHaveCount(0)
    await pick(page, 'agent-apps-menu', `installed-restore-${id}`)
    await page.getByTestId('ask-box').getByRole('button', { name: 'Restore', exact: true }).click()
    await expect(connectedRow(page, id, 'github')).toBeVisible()
    expect(writes(state).map((c) => [c.method, c.path])).toEqual([['POST', `/api/apps/agents/${id}/restore`]])
  })
}

const requestReads = (state) => state.calls.filter((c) => c.method === 'GET' && c.path === '/api/apps/requests').length

test('an agent that asked for nothing shows no request list, even when others asked for apps on its behalf', async ({ page }) => {
  // Kimi 는 닿지 않는 에이전트다 - 대상이 Kimi 인 줄(dot 의 요청)만 있다
  const state = await stubApps(page, { agents: withApps(), requests: [{ id: 'apr_1', agent_id: 'kimi', app: 'github', state: 'pending', ...via('dot') }] })
  await openAgentApps(page, 'kimi')
  const pane = page.getByTestId('agent-apps')
  await expect(pane.getByTestId('agent-apps-reason')).toHaveText("Not available for this agent's runner")
  // 요청을 읽었고(뼈대가 걷혔고) 그래도 목록이 없다
  await expect.poll(() => requestReads(state)).toBeGreaterThan(0)
  await expect(pane.getByTestId('agent-apps-requests-loading')).toHaveCount(0)
  await expect(pane.getByTestId('agent-apps-requests')).toHaveCount(0)
})

test('without a requests route an unreachable agent shows its reason and no request list', async ({ page }) => {
  const state = await stubApps(page, { agents: withApps() })
  await openAgentApps(page, 'kimi')
  const pane = page.getByTestId('agent-apps')
  await expect(pane.getByTestId('agent-apps-reason')).toHaveText("Not available for this agent's runner")
  await expect.poll(() => requestReads(state)).toBeGreaterThan(0)
  await expect(pane.getByTestId('agent-apps-requests-loading')).toHaveCount(0)
  await expect(pane.getByTestId('agent-apps-requests')).toHaveCount(0)
  await expect(pane.getByTestId('agent-apps-requests-error')).toHaveCount(0)
})

test('a failed requests read on an unreachable agent says so with Try again instead of showing nothing', async ({ page }) => {
  const state = await stubApps(page, { agents: withApps(), requests: HERMES_REQUESTS })
  // 앱이 시작할 때 공용 저장소(Inbox 탭의 수 - MK6)가 같은 주소를 먼저 읽으므로 "다음 읽기 하나" 를 실패시키는 `state.fail` 은 그 읽기가 가져간다.
  // 플래그가 켜진 동안 오는 모든 읽기를 실패시키고 Try again 직전에 끈다 - 이 화면의 읽기가 어느 순서로 오든 같은 결과다
  let failing = true
  await page.route('**/api/apps/requests', (route) => (failing && route.request().method() === 'GET'
    ? route.fulfill({ status: 500, json: { detail: 'boom' } }) : route.fallback()))
  await openAgentApps(page, 'hermes')
  const pane = page.getByTestId('agent-apps')
  await expect(pane.getByTestId('agent-apps-reason')).toHaveText('Not available for agents running in WSL yet')
  await expect(pane.getByTestId('agent-apps-requests-error')).toContainText("Couldn't load the requests")
  await expect(pane.getByTestId('agent-apps-requests-row')).toHaveCount(0)
  failing = false
  await pane.getByTestId('agent-apps-requests-retry').click()
  await expect(pane.getByTestId('agent-apps-requests-title')).toHaveText(['GitHub for Codex', 'Linear'])
  await expect(pane.getByTestId('agent-apps-requests-error')).toHaveCount(0)
  expect(requestReads(state)).toBeGreaterThanOrEqual(1)             // 실패한 읽기는 스텁에 닿지 않는다 - 닿은 것은 Try again 이후의 읽기다
})

// 하네스가 가진 것만 선다 - Apps 가 닿지 않는 에이전트 · Apps 라우트가 없는 판은 "닿지 않는다" 한 줄 대신 Apps 칸째 없다
test('an agent the Apps list does not know, and a server without the routes, have no Apps block and no not-available line', async ({ page }) => {
  await stubApps(page, { agents: [AGENTS[1], AGENTS[2]].map((a) => structuredClone(a)) })
  await openAgentApps(page, 'claude', { shown: false })
  await expect(page.getByTestId('agent-apps-view')).toBeHidden()
  await expect(page.getByText("Apps aren't available for this agent")).toBeHidden()
  await expect(page.locator('[data-app-row]')).toHaveCount(0)

  const bare = await page.context().newPage()
  await bare.route('**/api/apps/**', (route) => route.fulfill({ status: 404, json: { detail: 'Not Found' } }))
  await openAgentApps(bare, 'claude', { shown: false })
  await expect(bare.getByTestId('agent-apps-view')).toBeHidden()
  await expect(bare.getByText("Apps aren't available on this version")).toBeHidden()
  await expect(bare.locator('[data-app-row]')).toHaveCount(0)
  await bare.close()
})

// 도는 자리와 까닭은 이름의 툴팁에 있다. 쓸 수 없는 앱만 줄에서 한마디로 말한다
test('where a connected app works is in its tooltip, and a search opens the folded categories', async ({ page }) => {
  await stubApps(page, { agents: [{ ...structuredClone(AGENTS[0]), delivery: CLAUDE_DELIVERY,
    connections: [conn('github', { credential: 'bearer' }), conn('supabase', { credential: 'oauth_dcr', state: 'sign_in_needed' })] }, ...AGENTS.slice(1)] })
  await openAgentApps(page, 'claude')
  const pane = page.getByTestId('agent-apps')
  await expect(page.getByTestId('agent-app-open-github')).toHaveAttribute('title', 'GitHub\nWorks in: Runs')
  await expect(connectedRow(page, 'claude', 'github').getByTestId('installed-works-in')).toHaveCount(0)
  await expect(connectedRow(page, 'claude', 'supabase').getByTestId('installed-works-in')).toHaveText('Not usable yet')
  await expect(page.getByTestId('agent-app-open-supabase')).toHaveAttribute('title', `Supabase\nNot usable yet\nRuns: ${NEEDS_SETTING}`)
  // 분류 구역은 접히는 묶음이다 - 접어도 줄은 마운트된 채 숨는다
  const developer = pane.getByTestId('agent-apps-section-developer')
  await expect(developer.getByRole('button', { name: 'Developer', exact: true })).toHaveAttribute('aria-expanded', 'true')
  await developer.getByRole('button', { name: 'Developer', exact: true }).click()
  await expect(connectedRow(page, 'claude', 'github')).toBeHidden()
  await expect(connectedRow(page, 'claude', 'github')).toHaveCount(1)
  await developer.getByRole('button', { name: 'Developer', exact: true }).click()
  await expect(connectedRow(page, 'claude', 'github')).toBeVisible()
  // 검색을 시작하면 접은 구역이 펴진다 - 맞는 줄이 접힌 구역 안에 숨지 않는다
  await developer.getByRole('button', { name: 'Developer', exact: true }).click()
  await expect(connectedRow(page, 'claude', 'github')).toBeHidden()
  await page.getByRole('searchbox', { name: 'Search apps' }).fill('github')
  await expect(connectedRow(page, 'claude', 'github')).toBeVisible()
  await expect(developer.getByRole('button', { name: 'Developer', exact: true })).toHaveAttribute('aria-expanded', 'true')
})

test('Check connections tests the connected apps one at a time, and no other test starts meanwhile', async ({ page }) => {
  const special = { id: 'claude', name: 'Claude Code', reachable: true, warnings: [SHELL_WARNING], delivery: CLAUDE_DELIVERY, chat_delivery: CHAT_DELIVERY,
    surfaces: { runs: { reachable: true, reason: null }, chat: { reachable: true, reason: null, measured: false } },
    connections: [conn('github', { credential: 'bearer' }), conn('filesystem'), conn('linear', { credential: 'oauth_dcr', state: 'sign_in_needed' }), conn('playwright', { enabled: false })] }
  const state = await stubApps(page, { agents: [special, ...AGENTS.slice(1)] })
  // 시험은 차례로 돈다 - 동시에 도는 시험의 수를 재고, 붙든 동안은 답하지 않는다(나중에 건 길이 stubApps 의 길보다 먼저다)
  const tests = { order: [], inflight: 0, most: 0, held: null }
  const hold = () => { let release; tests.held = new Promise((resolve) => { release = resolve }); return release }
  await page.route('**/api/apps/agents/*/connections/*/test', async (route) => {
    tests.inflight += 1
    tests.most = Math.max(tests.most, tests.inflight)
    tests.order.push(new URL(route.request().url()).pathname.split('/').at(-2))
    await tests.held
    tests.inflight -= 1
    return route.fulfill({ json: { ok: true, tool_count: 3, error: null } })
  })
  await openAgentApps(page, 'claude')
  const checking = page.getByTestId('agent-apps-view').getByText('Checking…')
  // 줄을 보이게 굴린 뒤 한 프레임을 기다려 누른다 - 굴리면 열린 메뉴가 닫히는데, 그 알림은 다음 프레임에 온다
  const off = async (menu, item) => {
    await page.getByTestId(menu).scrollIntoViewIfNeeded()
    await page.evaluate(() => new Promise((done) => { requestAnimationFrame(() => done()) }))
    await page.getByTestId(menu).click()
    await expect(page.getByTestId(item)).toHaveAttribute('aria-disabled', 'true')
    await page.keyboard.press('Escape')
  }
  await expect(page.getByTestId('agent-app-open-github')).toHaveAttribute('title', 'GitHub\nWorks in: Runs · Chat (not yet measured)')
  expect(tests.order).toEqual([])                                                    // 열기만으로는 아무것도 시험하지 않는다(D516)
  // 화면의 차례(구역 → 줄)로 켜지고 연결된 앱
  const shownOrder = await page.locator('[data-kind="connected"][data-enabled="true"][data-state="connected"]').evaluateAll((els) => els.map((el) => el.dataset.appRow))
  expect([...shownOrder].sort()).toEqual(['filesystem', 'github'])
  let release = hold()
  await pick(page, 'agent-apps-menu', 'agent-apps-check')
  await expect(checking).toBeVisible()
  // 도는 동안 줄의 Test 는 꺼진다 - 같은 앱을 겹쳐 시험하거나 두 시험이 함께 돌지 않는다
  for (const app of ['github', 'filesystem']) await off(`installed-more-claude-${app}`, `installed-test-claude-${app}`)
  release()
  await expect(checking).toHaveCount(0)
  await expect(connectedRow(page, 'claude', 'filesystem').getByTestId('installed-test-result')).toHaveText('Works · 3 tools')
  await expect(connectedRow(page, 'claude', 'github').getByTestId('installed-test-result')).toHaveText('Works · 3 tools')
  expect(tests.order).toEqual(shownOrder)                                            // 켜지고 연결된 앱만, 화면의 차례로
  expect(tests.most).toBe(1)
  // 줄 하나의 Test 가 도는 동안은 목록 전체의 확인이 꺼진다
  release = hold()
  await pick(page, 'installed-more-claude-github', 'installed-test-claude-github')
  await expect(connectedRow(page, 'claude', 'github')).toContainText('Testing GitHub…')
  await off('agent-apps-menu', 'agent-apps-check')
  release()
  await expect(connectedRow(page, 'claude', 'github').getByTestId('installed-test-result')).toHaveText('Works · 3 tools')
  expect(tests.order).toEqual([...shownOrder, 'github'])
  expect(tests.most).toBe(1)
  expect(writes(state).filter((c) => !c.path.endsWith('/test'))).toEqual([])        // 시험은 기록을 바꾸지 않는다
})
