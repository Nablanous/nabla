// Agent Hub 의 `Personal Agents` 구역(D634, 옛 이름 `Bots`) - 자기 서비스 · 일정에서 돌고 MCP 로 Nabla 에 보고하는 에이전트를 로스터와 따로 모은 구역이다. MCP 로 잇는 클라우드 비서
// (`CLOUD`)의 자리가 늘 같은 차례로 먼저 서고, 그 뒤에 자리가 없는 앱과 사람이 하네스로 만든 등록된 줄(Jason 따위)이 선다. 붙은 비서는 제 자리에 선다(D873).
// 카드는 얼굴과 이름과 한 줄이다: 이어진 것은 제 색이고, 잇지 않은 것은 흐린 얼굴에 `Connect`(연결 창이 열리는 자리)나 `Not connected` 다. 툴팁도 그 상태를 말한다. 상태는 연결 · 열쇠 ·
// 등록(읽기 전용, 원문 · 해시 없음)이 정하고 카드의 `data-status` 에 선다. 카드를 누르면 열리는 창은 personal-connect.spec.js · personal-agent-detail.spec.js 가 잰다.
// 로스터 · 상태 · 사용량 · Del · 개요 · 연결 모두 스텁이다(`agentsTab.js`) - 실제 연결 · 열쇠 · 에이전트는 건드리지 않는다.
import { join } from 'node:path'
import { test, expect } from './nablaTest.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { CLOUD, CONNECTIONS } from './agentHubFixtures.js'
import { drawn } from './pictures.js'

const SHOTS = process.env.NABLA_PERSONAL_CONTACT_SHOTS || ''

// 홈에 카드가 서는 것은 특화 에이전트다(D769) - 기본 에이전트는 Providers 에만 있다
const ROSTER = [
  { id: 'code_reviewer', name: 'Code reviewer', harness_id: 'claude', harness_name: 'Claude Code', agent_class: 'custom', runtime: 'cli', engine: { command: 'claude' } },
  { id: 'release_bot', name: 'Release bot', harness_id: 'codex', harness_name: 'Codex', agent_class: 'custom', runtime: 'cli', engine: { command: 'codex' } },
]
const READY = { installed: true, logged_in: true, key: 'not_needed', login_available: true, readiness: { state: 'ready', reason: 'Signed in' } }
const STATUSES = { code_reviewer: READY, release_bot: READY }
const ago = (ms) => new Date(Date.now() - ms - 30_000).toISOString()
const HOUR = 3_600_000
const DAY = 86_400_000

// 서버가 주는 순서 그대로다(켜진 것 먼저, 철회된 것 마지막). `grok-bot` 연결의 에이전트는 클라우드 셋의 Grok Bot 줄이 대신 채운다
const PERSONAL = [
  { id: 'jason', name: 'Jason', service: 'hermes', connection: 'hermes-jason', status: 'active', max_permission: 'edits', last_report_at: ago(3 * HOUR), registered: true, runtime_agent: 'hermes' },
  { id: 'grok-bot-ops', name: 'Grok Bot', service: 'grok-bot', connection: 'grok-bot', status: 'active', max_permission: 'plan', last_report_at: null, registered: true, runtime_agent: null },
  { id: 'quiet', name: 'Quiet', service: 'dot', connection: 'quiet', status: 'reporting_off', max_permission: 'plan', last_report_at: ago(2 * DAY), registered: true, runtime_agent: null },
  { id: 'old-bot', name: 'Old bot', service: 'spark', connection: 'old-bot', status: 'revoked', max_permission: null, last_report_at: null, registered: true, runtime_agent: null },
]
// 비서의 자리가 늘 먼저 선다(owner 원문의 차례) + 자리가 없는 개요의 줄. Quiet 은 사람이 다른 연결 id 로 이은 dot 이라 dot 의 자리에 서고, Grok Bot 의 줄은 그 자리를 채운다
const SHOWN = ['Grok Bot', 'Quiet', 'Muse', 'Duet', 'Gemini', 'Jason', 'Old bot']
// 카드마다의 둘째 줄 — 설정만 마쳤고 호출이 없으면 `No contact yet`, 호출이 있으면 `Last contact …`
const SAYS = { 'Grok Bot': 'No contact yet', Quiet: 'Not connected', Muse: 'Connect', Duet: 'Connect', Gemini: 'Connect', Jason: 'Last contact 3h ago', 'Old bot': 'Not connected' }
// 카드에서 걷은 글(D634) - 마지막 보고 · OAuth · 열쇠 · 권한 상한 · 만든 곳 · 호출 전 Configured
const GONE = ['Active', 'Configured', 'Reporting off', 'Revoked', 'Last report', 'No reports yet', 'OAuth coming', 'Key issued', 'No key yet', 'Not available yet',
  'Key created', 'Status unavailable', 'Read-only', 'Can edit files', 'xAI', 'OpenAI', 'Meta', 'Hermes', 'Gemini Spark']
const card = (page, connection) => page.locator(`[data-testid="personal-agent-card"][data-personal-agent="${connection}"]`)
const word = (page, connection) => card(page, connection).getByTestId('personal-agent-state')
/** 카드 하나의 상태(`data-status`)와 그 낱말. `label` 이 이어진 상태의 낱말이고, 없으면 잇지 않은 것이라 카드가 흐리다(`off` - 그 낱말). 점은 어디에도 없고(D769) 고칠 것이 있는 낱말만 또렷하다 */
async function expectState(page, connection, state, label = null, { good = true, off = 'Connect', tip = label || 'Not connected' } = {}) {
  await expect(card(page, connection), connection).toHaveAttribute('data-status', state)
  await expect(card(page, connection).locator('[data-list-row-trigger]'), connection).toHaveAttribute('title', new RegExp(` · ${tip}$`))
  if (label) await expect(card(page, connection), connection).not.toHaveAttribute('data-quiet', 'true')
  else await expect(card(page, connection), connection).toHaveAttribute('data-quiet', 'true')
  if (label || off) await expect(word(page, connection), connection).toHaveText(label || off)
  else await expect(word(page, connection), connection).toHaveCount(0)
  if (label && !good) await expect(word(page, connection), connection).toHaveAttribute('data-look', /attention|err/)
  else if (label || off) await expect(word(page, connection), connection).not.toHaveAttribute('data-look', /attention|err/)
}

async function open(page, personalAgents = PERSONAL, extra = {}) {
  await page.setViewportSize({ width: 1400, height: 900 })
  const calls = await stubAgentsTab(page, { roster: ROSTER, statuses: STATUSES, personalAgents, connections: CONNECTIONS, ...extra })
  await openAgents(page)
  await expect(page.locator('.agent-card')).toHaveCount(ROSTER.length)           // 로스터 카드는 먼저 그려진다
  return calls
}

test('each cloud assistant has one place, then agents made with a harness, and a card that is not connected is quiet and says so', async ({ page }) => {
  await open(page)
  const section = page.getByTestId('personal-agents')
  await expect(section).toBeVisible()
  await expect(page.getByRole('heading', { name: /^Personal Agents/ })).toBeVisible()
  await expect(section.getByText('Bots', { exact: true })).toHaveCount(0)
  await expect(page.getByTestId('personal-agents-heading')).toHaveText('Personal Agents')     // 묶음 제목에 개수를 싣지 않는다
  await expect(section.locator('.hub-card-label')).toHaveText(SHOWN)          // 클라우드 비서의 자리(표의 순서) 다음에 개요의 줄(서버의 순서 그대로)

  // 카드의 글은 이름과 한 줄이다 - 마지막 보고 · 권한 · 만든 곳이 없다
  const cards = section.getByTestId('personal-agent-card')
  await expect(cards).toHaveCount(SHOWN.length)
  await expect(cards).toHaveText(SHOWN.map((name) => `${name}${SAYS[name] || ''}`))
  const text = await section.innerText()
  for (const word of GONE) expect(text, word).not.toMatch(new RegExp(`\\b${word}\\b`))
  for (const id of ['personal-agent-status', 'personal-agent-last', 'personal-agent-cap', 'personal-agent-kind', 'personal-agent-connect']) {
    await expect(section.getByTestId(id), id).toHaveCount(0)
  }

  // 등록된 Grok Bot(열쇠 있음 · 호출 전)은 `No contact yet`, Jason(3시간 전 보고)은 `Last contact 3h ago`, 보고가 꺼진 Quiet · 철회된 Old bot · 열쇠가 없는 Muse · 연결이 없는 Duet · Gemini 는 흐리다. dot 의 빈 자리는 Quiet 이 채웠다
  await expectState(page, 'grok-bot', 'connected', 'No contact yet')
  await expect(card(page, 'dot')).toHaveCount(0)
  await expectState(page, 'muse', 'no_sign_in')
  await expectState(page, 'claude-duet', 'not_connected')
  await expectState(page, 'gemini', 'not_connected')
  await expectState(page, 'hermes-jason', 'connected', 'Last contact 3h ago')
  await expectState(page, 'quiet', 'reporting_off', null, { off: 'Not connected' })
  await expectState(page, 'old-bot', 'revoked', null, { off: 'Not connected' })
  await expect(section.getByTestId('personal-agent-state')).toHaveCount(SHOWN.length)

  // 얼굴은 모두 판 없이 놓인다(D746 - D524 의 얼굴 판을 걷었다) - 서비스 그림 · 하네스 마크(Jason 의 Hermes · Old bot 의 Gemini) · 캐릭터 사진(Quiet 은 dot 서비스)이
  // 테도 면도 없이 페이지에 바로 선다
  await expect(card(page, 'hermes-jason').locator('[data-logo="hermes"]')).toHaveCount(1)
  await expect(card(page, 'grok-bot').locator('[data-logo="grok-bot-avatar"]')).toHaveCount(1)
  await expect(card(page, 'quiet').locator('.personal-face img[data-logo="dot-avatar"]')).toHaveCount(1)
  await expect(page.locator('[data-personal-agent="grok-bot-ops"]')).toHaveCount(0)
  const faces = section.locator('.personal-face')
  await expect(faces).toHaveCount(SHOWN.length)
  const looks = await faces.evaluateAll((els) => els.map((el) => {
    const s = getComputedStyle(el)
    return { tile: el.classList.contains('personal-face'), bg: s.backgroundColor, edge: s.boxShadow, border: s.borderTopWidth }
  }))
  expect(new Set(looks.map((l) => JSON.stringify(l)))).toEqual(new Set([JSON.stringify({ tile: true, bg: 'rgba(0, 0, 0, 0)', edge: 'none', border: '0px' })]))
  await expect(section.locator('.agent-avatar')).toHaveCount(0)
})

test('the section is clearly distinct from the Agents list: separate, titled, same card and face size, and each card has one open button', async ({ page }) => {
  await open(page)
  const section = page.getByTestId('personal-agents')
  await expect(page.getByTestId('agents-heading')).toHaveText('Agents')
  await expect(page.getByTestId('agent-grid').getByTestId('personal-agent-card')).toHaveCount(0)
  await expect(page.locator('.agent-card')).toHaveCount(ROSTER.length)               // 개인 카드는 로스터 카드의 선택자를 쓰지 않는다
  await expect(section.getByText('Personal', { exact: true })).toHaveCount(0)
  await expect(page.getByRole('region', { name: /^Personal Agents/ })).toContainText('Personal Agents')
  const gridBox = await page.getByTestId('agent-grid').boundingBox()
  const sectionBox = await section.boundingBox()
  expect(sectionBox.y).toBeGreaterThan(gridBox.y + gridBox.height - 1)
  // 로스터와 개인 비서 카드는 폭과 높이와 얼굴 칸이 같고 얼굴은 카드의 같은 높이에 선다 - 한 줄이 있든 없든 카드의 키는 같다(D769)
  const tiles = page.locator('.agent-card, [data-testid="personal-agent-card"]')
  await expect(tiles).toHaveCount(ROSTER.length + SHOWN.length)
  const boxes = await tiles.evaluateAll((els) => els.map((el) => {
    const [box, face] = [el, el.querySelector('.hub-card-face')].map((one) => one.getBoundingClientRect())
    return { width: box.width, height: box.height, face: [face.width, face.height, face.y - box.y], line: Boolean(el.querySelector('.hub-card-sub')) }
  }))
  expect(boxes.every((b) => b.line)).toBe(true)
  for (const b of boxes) {
    expect(Math.abs(b.width - boxes[0].width)).toBeLessThanOrEqual(0.5)
    expect(Math.abs(b.height - boxes[0].height)).toBeLessThanOrEqual(0.5)
    expect(b.face).toEqual([48, 48, boxes[0].face[2]])
  }
  // 이름은 여는 단추에, 연결 상태는 그 아래의 낱말과 단추 설명에 있다.
  await expect(section.locator('button.hub-card-open')).toHaveCount(SHOWN.length)
  await expect(section.getByRole('button', { name: 'More actions' })).toHaveCount(CLOUD.length - 1)       // dot 의 자리는 Quiet 의 것이다
  await expect(section.getByRole('button', { name: 'Grok Bot', exact: true })).toHaveAttribute('title', /No contact yet/)
  await expect(section.getByRole('button', { name: 'Muse', exact: true })).toHaveAttribute('title', /Not connected/)
  await expect(section.getByRole('link')).toHaveCount(0)
})

test('a personal agent without a name reads Personal agent, never its connection id', async ({ page }) => {
  // `filled` 는 서버의 실제 모양이다 - 에이전트 문서가 없는 연결은 `name` 을 연결 id 로 채우고 `registered` 가 거짓이다(`reports.agent_overview`)
  const nameless = { ...PERSONAL[0], name: '', connection: 'nameless-conn-7' }
  const filled = { ...PERSONAL[2], name: 'server-filled-conn-9', connection: 'server-filled-conn-9', registered: false, status: 'active' }
  const state = { rows: [nameless] }
  await open(page, () => state.rows)
  const section = page.getByTestId('personal-agents')
  const show = async (rows, labels) => {
    state.rows = rows
    await page.evaluate(() => window.dispatchEvent(new Event('focus')))
    await expect(section.locator('.hub-card-label')).toHaveText(labels)
    for (const row of rows) await expect(card(page, row.connection)).toBeVisible()
  }
  await expect(card(page, nameless.connection).locator('.hub-card-label')).toHaveText('Personal agent')
  await expect(section).not.toContainText(nameless.connection)
  await show([filled], ['Grok Bot', 'Personal agent', 'Muse', 'Duet', 'Gemini'])                       // dot 의 자리다
  await expect(section).not.toContainText(filled.connection)
  // 등록이 없는 연결은 보고가 켜져 있어도 등이 없다 - 담당 업무도 보고도 서지 않는다
  await expectState(page, filled.connection, 'not_registered', null, { off: 'Not connected' })
  // 이름 없는 둘이 나란히 서도 이름은 그대로다 - 둘을 가르는 계정 줄만 붙는다
  await show([nameless, filled], ['Grok Bot', 'Personal agent', 'Muse', 'Duet', 'Gemini', 'Personal agent'])
  await expect(card(page, nameless.connection).getByTestId('hub-card-subtitle')).toHaveText(nameless.connection)
})

test('bots that share a name say which account each one is, on the card and in the name a screen reader reads', async ({ page }) => {
  await open(page, [{ ...PERSONAL[0], connection: 'jason-home' }, { ...PERSONAL[0], id: 'jason-2', connection: 'jason-work' }, PERSONAL[2]])
  const section = page.getByTestId('personal-agents')
  for (const account of ['jason-home', 'jason-work']) {
    await expect(card(page, account).locator('.hub-card-label')).toHaveText('Jason')
    await expect(card(page, account).getByTestId('hub-card-subtitle')).toHaveText(account)
    await expect(section.getByRole('button', { name: `Jason (${account})`, exact: true })).toHaveCount(1)
  }
  // 이름이 하나뿐인 카드는 계정 줄이 없다
  await expect(card(page, 'quiet').getByTestId('hub-card-subtitle')).toHaveCount(0)
  await expect(section.getByRole('button', { name: 'Quiet', exact: true })).toHaveCount(1)
})

test('a registered cloud agent keeps the name its owner gave it', async ({ page }) => {
  await open(page, [{ ...PERSONAL[1], name: 'Grok Bot (ops)' }])
  await expect(card(page, 'grok-bot').locator('.hub-card-label')).toHaveText('Grok Bot (ops)')
  await expect(page.getByTestId('personal-agents').getByRole('button', { name: 'Grok Bot (ops)', exact: true })).toHaveAttribute('title', /No contact yet/)
})

test('the section is cards only, with no list rows and no view switch', async ({ page }) => {
  await open(page)
  await expect(page.getByTestId('personal-agents')).toBeVisible()
  await expect(page.getByTestId('personal-agent-card')).toHaveCount(SHOWN.length)
  await expect(page.getByTestId('personal-agent-list')).toHaveCount(0)
  await expect(page.getByTestId('personal-agent-row')).toHaveCount(0)
  await expect(page.getByTestId('agents-view')).toHaveCount(0)                         // 보기는 카드 하나다(D631)
})

for (const [name, personalAgents] of [
  ['nothing is registered', []],
  ['the read fails', null],
  ['an older server answers the plain document list instead of the overview', [{ id: 'jason', name: 'Jason', service: 'hermes', connection: 'hermes-jason', duties: [] }]],
  ['the answer has no usable rows', [null, 'x', { connection: 'c', status: 'paused' }]],
]) {
  test(`the cloud agents are still listed while ${name}, and the rest of the tab is unaffected`, async ({ page }) => {
    const calls = await open(page, personalAgents)
    await expect.poll(() => calls.personalUrls.length).toBeGreaterThan(0)            // 읽었는데도 등록된 줄이 없다
    await expect(page.getByTestId('personal-agents')).toBeVisible()
    await expect(page.getByTestId('personal-agents').getByTestId('personal-agent-card')).toHaveCount(CLOUD.length)
    await expect(page.getByTestId('personal-agents').locator('.hub-card-label')).toHaveText(CLOUD)
    await expect(page.getByTestId('personal-agents').getByText('Jason')).toHaveCount(0)
    await expect(page.getByTestId('agents-heading')).toBeVisible()
    await expect(page.getByTestId('agent-grid')).toBeVisible()
  })
}

test('it asks for the read-only overview on entry and again when the window regains focus', async ({ page }) => {
  const state = { rows: [PERSONAL[0]] }
  const calls = await open(page, () => state.rows)
  await expect.poll(() => calls.personalUrls).toContain('/api/personal-agents?view=overview')
  expect(calls.personalUrls.every((url) => url === '/api/personal-agents?view=overview')).toBe(true)      // 선택자 하나뿐 - 연결 · 에이전트를 가리키는 인자는 없다
  await expect(page.getByTestId('personal-agents').getByTestId('personal-agent-card')).toHaveCount(1 + CLOUD.length)
  await expectState(page, 'grok-bot', 'not_registered')                               // 열쇠는 있지만 아직 등록 전이다
  state.rows = [PERSONAL[0], PERSONAL[1], PERSONAL[2]]                                // 그 사이 CLI 로 둘이 더 등록됐다
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect(page.getByTestId('personal-agents').getByTestId('personal-agent-card')).toHaveCount(1 + CLOUD.length)      // Quiet 은 dot 의, Grok Bot 은 제 자리에 선다
  await expect(card(page, 'quiet')).toBeVisible()
  await expectState(page, 'grok-bot', 'connected', 'No contact yet')
})

test('a cloud agent light follows its connection, key and registration, and only status is read', async ({ page }) => {
  const connections = {
    connections: [CONNECTIONS.connections[0],
      { ...CONNECTIONS.connections[0], id: 'dot', service: 'chatgpt' },                                   // dot 은 열쇠가 아니라 OAuth 다
      { ...CONNECTIONS.connections[1], revoked_at: ago(HOUR) }],                                          // 철회된 연결
    keys: { ...CONNECTIONS.keys, dot: { issued_at: ago(HOUR), rotated_at: null } },
  }
  const registered = (connection) => ({ id: connection, name: '', service: 'other', connection, status: 'active', max_permission: 'plan', last_report_at: null, registered: true })
  const calls = await open(page, ['grok-bot', 'dot'].map(registered), { connections })
  await expectState(page, 'grok-bot', 'connected', 'No contact yet')
  await expectState(page, 'muse', 'revoked', null, { off: 'Not connected' })
  await expectState(page, 'dot', 'no_sign_in')                                        // 열쇠가 있어도 dot 은 싣지 못한다 - OAuth 설정이 없다
  // 읽기뿐이다 - 연결 목록과, 있고 철회되지 않은 연결의 열쇠 상태. 쓰기 · 발급 · 회전은 구역이 부르지 않는다
  const urls = calls.connections.urls
  expect(urls).toContain('GET /api/connections')
  expect(urls).toContain('GET /api/connections/grok-bot/key')
  expect(urls).toContain('GET /api/connections/dot/key')
  expect(urls).not.toContain('GET /api/connections/muse/key')                         // 철회된 연결은 열쇠를 읽지 않는다
  expect(urls.every((u) => u.startsWith('GET '))).toBe(true)
  expect(calls.connections.puts).toEqual([])
  expect(calls.connections.issued).toEqual([])
  expect(calls.personalWrites).toEqual([])
})

test('cloud agents light up with OAuth and no connection key only when OAuth is set up for their connection and registered', async ({ page }) => {
  const connections = {
    connections: [
      { ...CONNECTIONS.connections[0], id: 'dot', service: 'chatgpt', tenant: 'dot' },
      { ...CONNECTIONS.connections[0], id: 'grok-bot', service: 'grok-bot', tenant: 'grok-bot' },
      { ...CONNECTIONS.connections[0], id: 'muse', service: 'muse', tenant: 'muse' },
    ],
    keys: {},
    remote: { configured: true, url: 'https://mcp.nablanous.com/mcp', source: 'oauth', oauth_connections: ['dot', 'grok-bot'] },
  }
  await open(page, [
    { id: 'dot', name: 'dot', service: 'dot', connection: 'dot', status: 'active', max_permission: 'plan', last_report_at: null, last_contact_at: ago(5 * 60_000), registered: true },
    { id: 'grok-bot', name: 'Grok Bot', service: 'grok-bot', connection: 'grok-bot', status: 'active', max_permission: 'plan', last_report_at: null, last_contact_at: null, registered: true },
    { id: 'muse', name: 'Muse', service: 'other', connection: 'muse', status: 'active', max_permission: 'plan', last_report_at: null, registered: true },
  ], { connections })
  await expectState(page, 'dot', 'connected', 'Last contact 5m ago')
  await expectState(page, 'grok-bot', 'connected', 'No contact yet')
  await expectState(page, 'muse', 'no_sign_in')
})

test('a bot whose sign-in has to be renewed keeps a word that says so', async ({ page }) => {
  // 이어 둔 봇의 로그인이 끝났다(`remote_mcp.access` 의 `reconnect`) - 잇지 않은 카드처럼 낱말을 걷으면 고칠 것이 있다는 말이 사라진다(D769)
  const connections = {
    connections: [{ ...CONNECTIONS.connections[0], id: 'dot', service: 'chatgpt', tenant: 'dot' }], keys: {},
    remote: { configured: true, url: 'https://mcp.nablanous.com/mcp', source: 'oauth', oauth_connections: ['dot'], access: { dot: { reconnect: true } } },
  }
  await open(page, [{ id: 'dot', name: 'dot', service: 'dot', connection: 'dot', status: 'active', max_permission: 'plan', last_report_at: null, registered: true }], { connections })
  await expectState(page, 'dot', 'connected', 'Reconnect required', { good: false })
  await expect(page.getByTestId('personal-agents').getByTestId('personal-agent-state')).toHaveText(['Connect', 'Reconnect required', 'Connect', 'Connect', 'Connect'])
})

test('while the connection list is still loading, a registered cloud agent is never drawn as a removable agent', async ({ page }) => {
  // PR #531 검토 P1 - 연결을 읽는 동안 등록된 Muse 가 하네스 줄(`service: null`)로 서서 자격을 보지 않은 초록이 켜지고, 그 상세의 Remove 가 Muse 의 고정 연결을 철회할 수 있었다
  const muse = { id: 'muse', name: 'Muse', service: 'other', connection: 'muse', status: 'active', max_permission: 'plan', last_report_at: null, registered: true }
  let release
  const gate = new Promise((resolve) => { release = resolve })
  await page.setViewportSize({ width: 1400, height: 900 })
  await stubAgentsTab(page, { roster: ROSTER, statuses: STATUSES, personalAgents: [muse, PERSONAL[0]], connections: CONNECTIONS })
  await page.route('**/api/connections', async (route) => { await gate; await route.fallback() })     // 연결 목록이 아직 오지 않았다
  await openAgents(page)
  await expect(card(page, 'hermes-jason')).toBeVisible()                              // 개요는 읽혔다 - 하네스 에이전트는 선다
  await expect(page.getByTestId('personal-agents').locator('.hub-card-label')).toHaveText(['Jason'])
  await expect(card(page, 'muse')).toHaveCount(0)                                     // 고정 서비스의 줄은 읽는 동안 서지 않는다
  release()
  await expect(card(page, 'muse')).toBeVisible()
  await expect(page.getByTestId('personal-agents').locator('.hub-card-label')).toHaveText([...CLOUD, 'Jason'])
  await card(page, 'muse').click()                                                    // 클라우드 카드다 - MCP 봇 창이 열리고 Remove 가 있는 상세는 열리지 않는다
  await expect(page.getByTestId('personal-connect')).toBeVisible()
  await expect(page.getByTestId('personal-agent-detail')).toHaveCount(0)
})

test('a green light keeps the last reading while the overview is read again (intended)', async ({ page }) => {
  // D634 · PR #531 검토 2회차의 판단 - 다시 읽는 동안 등은 마지막으로 읽은 값 그대로다. 포커스가 돌아올 때마다 꺼졌다 켜지면 연결이 끊긴 것처럼 보이고, 등은 파괴적 동작의 문이
  // 아니다(그 동안 멈추는 것은 Register 다 - personal-connect.spec.js). 이 시험이 그 동작을 의도로 잠근다
  await open(page, [PERSONAL[0]])
  await expectState(page, 'hermes-jason', 'connected', 'Last contact 3h ago')
  let release
  const gate = new Promise((resolve) => { release = resolve })
  let held = 0
  await page.route((url) => url.pathname === '/api/personal-agents' && url.searchParams.get('view') === 'overview', async (route) => {
    held += 1
    await gate
    await route.fallback()
  })
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect.poll(() => held).toBeGreaterThan(0)                                    // 다시 읽기가 걸려 있다
  await expectState(page, 'hermes-jason', 'connected', 'Last contact 3h ago')
  release()
  await expect.poll(() => held).toBeGreaterThan(0)
  await expectState(page, 'hermes-jason', 'connected', 'Last contact 3h ago')
})

test('a connection list that cannot be read shows no light instead of claiming anything', async ({ page }) => {
  await open(page, [], { connections: { failList: true } })
  await expect(page.getByTestId('personal-agents').locator('.hub-card-label')).toHaveText(CLOUD)
  for (const connection of ['grok-bot', 'dot', 'muse', 'claude-duet', 'gemini']) await expectState(page, connection, 'unavailable', null, { off: 'Not verified', tip: 'Not verified' })
})

test('only the allowlisted fields reach the screen', async ({ page }) => {
  const leaky = { ...PERSONAL[0], key: 'nck_FAKEKEYFAKEKEYFAKEKEYFAKEKEYFAKEKEYFAKEKEY', sha256: 'deadbeef'.repeat(8), api_token: 'TOKEN-ABC123',
    duties: [{ id: 'daily', instructions: 'TOP-SECRET-INSTRUCTION' }], allow: { workspace_roots: [{ name: 'w', path: 'C:\\Secret\\Folder' }] },
    can: { report: true }, auto_accept: [] }
  // 연결 문서와 열쇠 상태에도 남의 칸이 끼어 있다 - 상태만 읽는다
  const connections = {
    connections: [{ ...CONNECTIONS.connections[0], allow: { agents: ['codex'], teams: [], max_permission: 'plan', workspace_roots: [{ name: 'w', path: 'C:\\Secret\\Folder' }] },
      sha256: 'deadbeef'.repeat(8), secret: 'TOKEN-ABC123' }],
    keys: { 'grok-bot': { issued_at: ago(HOUR), rotated_at: null, sha256: 'deadbeef'.repeat(8), key: 'nck_FAKEKEYFAKEKEYFAKEKEYFAKEKEYFAKEKEYFAKEKEY' } },
  }
  await open(page, [leaky], { connections })
  await expect(page.getByTestId('personal-agents')).toBeVisible()
  await expectState(page, 'grok-bot', 'not_registered')
  const text = await page.getByTestId('personal-agents').innerText()
  const html = await page.getByTestId('personal-agents').innerHTML()
  for (const secret of ['nck_', 'deadbeef', 'TOKEN-ABC123', 'TOP-SECRET', 'Secret', 'workspace']) {
    expect(text).not.toContain(secret)
    expect(html).not.toContain(secret)
  }
})

test('bots made in one app each stand under their own names, and a connected assistant has no empty card beside it (D775)', async ({ page }) => {
  const seat = (id, name, service, extra = {}) => ({ id, name, service, bots: [], account_label: null, permission_tier: 'supervised_strict', last_seen_at: ago(HOUR), ...extra })
  const callers = [
    seat('duet-seat', 'Claude Duet 1', 'claude-duet', { gateway_name: 'Claude' }),
    seat('grok-seat', 'Grok Bot', 'grok-bot', { bots: [{ id: 'class-pm', name: '수업 PM', last_seen_at: ago(3 * HOUR) }, { id: 'nablanous-pm', name: 'Nablanous PM', last_seen_at: ago(DAY) }] }),
  ]
  const writes = []
  const home = { id: 'pc-home', exists: true, limits: null, workspace_roots: [], max_permission: 'plan' }
  await page.route('**/api/connect/pc-home/callers', (route) => route.fulfill({ json: { callers, local_connection: home } }))
  await page.route('**/api/connect/pc-home/callers/*', (route) => {
    const body = route.request().postDataJSON()
    writes.push(body)
    callers[1] = { ...callers[1], bots: callers[1].bots.filter((bot) => bot.id !== body.forget_bot) }
    return route.fulfill({ json: callers[1] })
  })
  await open(page, [], { connections: {} })
  const names = page.getByTestId('personal-agents').locator('.hub-card-label')
  await expect(names).toHaveText(['수업 PM', 'Nablanous PM', 'Dots', 'Muse', 'Claude Duet 1', 'Gemini'])

  // 봇의 상세는 그 봇의 이름과 마지막으로 온 때다. 허락은 연결의 것이라 함께 쓰는 봇을 말한다
  await expect(card(page, 'grok-seat:class-pm').getByTestId('personal-agent-state')).toHaveText('Last contact 3h ago')
  await expect(card(page, 'duet-seat').getByTestId('personal-agent-state')).toHaveText('Last contact 1h ago')
  await page.getByRole('button', { name: '수업 PM', exact: true }).click()
  const detail = page.getByTestId('personal-agent-detail')
  await expect(detail.getByRole('heading', { name: '수업 PM', exact: true })).toBeVisible()
  await expect(detail.getByTestId('personal-agent-contact')).toHaveText('Last contact 3h ago')
  await detail.getByTestId('agent-detail-more').click()
  await page.getByTestId('personal-agent-info').click()
  await expect(page.getByTestId('personal-agent-same-access')).toContainText('Nablanous PM')
  await page.keyboard.press('Escape')
  await detail.getByTestId('agent-detail-more').click()
  await page.getByRole('menuitem', { name: 'Edit account…' }).click()
  const identity = page.getByTestId('personal-agent-identity')
  await expect(identity.getByTestId('personal-identity-label')).toBeVisible()
  await expect(identity.getByTestId('personal-identity-name')).toHaveCount(0)        // 봇의 이름은 봇이 댄다
  await page.keyboard.press('Escape')

  // 목록에서 지우면 홈으로 돌아가고 남은 봇만 선다
  await detail.getByTestId('agent-detail-more').click()
  await page.getByTestId('personal-agent-forget-bot').click()
  await expect(names).toHaveText(['Nablanous PM', 'Dots', 'Muse', 'Claude Duet 1', 'Gemini'])
  expect(writes).toEqual([{ forget_bot: 'class-pm' }])
})

test('every personal agent card shows last contact or No contact yet on desktop and mobile widths', async ({ page }) => {
  const connections = {
    connections: [
      { ...CONNECTIONS.connections[0], id: 'grok-bot', service: 'grok-bot', tenant: 'grok-bot' },
      { ...CONNECTIONS.connections[0], id: 'dot', service: 'chatgpt', tenant: 'dot' },
    ],
    keys: {},
    contacts: { 'grok-bot': ago(5 * 60_000) },
    remote: { configured: true, url: 'https://mcp.nablanous.com/mcp', source: 'oauth', oauth_connections: ['grok-bot', 'dot'] },
  }
  const rows = [
    { id: 'grok-bot', name: 'Grok Bot', service: 'grok-bot', connection: 'grok-bot', status: 'active', max_permission: 'plan', last_report_at: null, last_contact_at: ago(5 * 60_000), registered: true },
    { id: 'dot', name: 'Dots', service: 'dot', connection: 'dot', status: 'active', max_permission: 'plan', last_report_at: null, last_contact_at: null, registered: true },
    { ...PERSONAL[0], last_contact_at: ago(2 * HOUR) },
  ]
  await open(page, rows, { connections })
  await expectState(page, 'grok-bot', 'connected', 'Last contact 5m ago')
  await expectState(page, 'dot', 'connected', 'No contact yet')
  await expectState(page, 'hermes-jason', 'connected', 'Last contact 2h ago')
  if (SHOTS) {
    await drawn(page)
    await page.screenshot({ path: join(SHOTS, 'personal-agents-desktop.png'), animations: 'disabled' })
  }

  await page.setViewportSize({ width: 390, height: 844 })
  await expect(card(page, 'grok-bot')).toBeVisible()
  await expect(card(page, 'dot')).toBeVisible()
  const overflow = await page.getByTestId('personal-agents').evaluate((el) => el.scrollWidth > el.clientWidth + 2)
  expect(overflow).toBe(false)
  if (SHOTS) {
    await drawn(page)
    await page.screenshot({ path: join(SHOTS, 'personal-agents-mobile.png'), animations: 'disabled' })
  }
})
