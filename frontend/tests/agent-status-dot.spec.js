// D198 — Agents 의 상태는 서버 readiness 하나다. 일을 맡길 수 있는 카드는 모델 한 줄이고, 손볼 것이 있는 카드는 그 줄에 상태 낱말이 선다(D769 - 얼굴 위의 점은 걷었다).
// UI5 — 낱말과 카드의 툴팁은 서버 문장이 아니라 상태 낱말이다(Can't connect · Not installed …) - 서버 원문은 상세의 Technical details 에 있다.
// Rescan 은 `⋯` 메뉴에 있고 서버에 fresh 로 다시 묻고(공식 로그인 확인), 모델 호출(Test)은 하지 않는다. 모든 API 는 스텁이다.
import { test, expect } from './nablaTest.js'
import { openAdvanced, openAgents, stubAgentsTab } from './agentsTab.js'

const ROSTER = [
  { id: 'ready-cli', name: 'Ready CLI', harness_id: 'claude', harness_name: 'Claude Code', runtime: 'cli', engine: { command: 'claude' }, agent_class: 'custom' },
  { id: 'failing-cli', name: 'Failing CLI', harness_id: 'codex', harness_name: 'Codex CLI', runtime: 'cli', engine: { command: 'codex' }, agent_class: 'custom' },
  { id: 'offline-cli', name: 'Offline CLI', harness_id: 'kimi', harness_name: 'Kimi Code', runtime: 'cli', engine: { command: 'kimi' }, agent_class: 'custom' },
]
const READY = 'Signed in as ready@example.test · checked just now'
const FAILING = 'Last chat turn failed: sign-in rejected or expired · 2h ago'
const OFFLINE = 'Not installed on this computer'
const STATUSES = {
  'ready-cli': { installed: true, logged_in: true, key: 'not_needed', email: 'ready@example.test', login_available: true,
    readiness: { state: 'ready', reason: READY, source: 'check' } },
  'failing-cli': { installed: true, logged_in: true, key: 'not_needed', login_available: true,
    readiness: { state: 'failing', reason: FAILING, source: 'turn' } },
  'offline-cli': { installed: false, logged_in: null, key: 'not_needed', login_available: false,
    readiness: { state: 'offline', reason: OFFLINE, source: 'install' } },
}
// 서버의 문장(READY · FAILING · OFFLINE)이 아니라 상태 낱말이다
const WORD = { 'failing-cli': "Can't connect", 'offline-cli': 'Not installed' }

test('only a blocked agent says its state on its card, in a status word where the model stands', async ({ page }) => {
  // Del 카드는 서버의 목록이 Del 을 낼 때만 선다(D707)
  await page.route((url) => url.pathname === '/api/platform-agents', (route) => route.fulfill({ json: { agents: [{ id: 'del', name: 'Del' }] } }))
  await stubAgentsTab(page, { roster: ROSTER, statuses: STATUSES })
  await openAgents(page)
  await expect(page.locator('.agent-card')).toHaveCount(3)
  await expect(page.getByTestId('del-card')).toBeVisible()
  const card = (id) => page.locator(`.agent-card[data-agent-id="${id}"]`)
  for (const { id, name, harness_name: harness } of ROSTER) {
    await expect(card(id).locator('.hub-card-label')).toHaveText(name)
    await expect(card(id)).toHaveText(`${name}${WORD[id] || harness}`)
    if (WORD[id]) await expect(page.getByTestId(`agent-state-${id}`)).toHaveAttribute('data-state', STATUSES[id].readiness.state)
    // 점은 어디에도 없다. 준비된 에이전트와 준비된 Del 에는 상태가 서지 않는다
    await expect(card(id).locator('.running-arc')).toHaveCount(0)
  }
  await expect(card('ready-cli').getByTestId('hub-card-state')).toHaveCount(0)
  await expect(page.getByTestId('del-card')).toHaveText('Del')
  // 빨간 것은 실패뿐이다 - 설치되지 않은 것은 진한 글이다
  await expect(page.getByTestId('agent-state-failing-cli')).toHaveAttribute('data-look', 'err')
  await expect(page.getByTestId('agent-state-offline-cli')).toHaveAttribute('data-look', 'attention')
  await expect(page.getByTestId('agent-open-failing-cli')).toHaveAttribute('title', /Can't connect$/)
  await expect(page.getByTestId('agent-open-offline-cli')).toHaveAttribute('title', /Not installed$/)
  await expect(page.getByTestId('agent-open-ready-cli')).not.toHaveAttribute('title', /Ready$/)
  const html = await page.content()
  for (const sentence of [READY, FAILING, OFFLINE, 'ready@example.test']) expect(html).not.toContain(sentence)      // 메일도 없다(D703)
})

test('the server\'s readiness sentence is kept in the detail\'s Technical details, not on the card', async ({ page }) => {
  await stubAgentsTab(page, { roster: ROSTER, statuses: STATUSES })
  await openAgents(page)
  await page.locator('.agent-card[data-agent-id="failing-cli"]').getByRole('button', { name: /Failing CLI/ }).click()
  await expect(page.getByTestId('agent-detail-status')).toHaveText("Can't connect")
  await expect(page.getByTestId('agent-status-detail')).toBeHidden()          // 접혀 있다
  await openAdvanced(page, 'agent-technical-details')
  await expect(page.getByTestId('agent-status-detail')).toContainText(FAILING)
})

test('Rescan re-checks readiness on the server (fresh) and never probes a model', async ({ page }) => {
  const calls = await stubAgentsTab(page, { roster: ROSTER, statuses: STATUSES })
  await openAgents(page)
  await expect(page.getByTestId('agent-state-failing-cli')).toHaveAttribute('data-state', 'failing')
  expect(calls.statusUrls.some((u) => u.includes('fresh=1'))).toBe(false)
  await page.getByTestId('agents-more').click()                                // Rescan 은 `⋯` 메뉴의 항목이다
  await page.getByTestId('setup-rescan').click()
  await expect.poll(() => calls.statusUrls.filter((u) => u.includes('fresh=1')).map((u) => u.split('/').at(-2)))
    .toEqual(expect.arrayContaining(['ready-cli', 'failing-cli', 'offline-cli']))
  expect(calls.probes).toBe(0)
})

test('an agent on a plan-inactive account shows Plan inactive on its card and detail instead of Ready', async ({ page }) => {
  await stubAgentsTab(page, {
    roster: [ROSTER[0]],
    statuses: { 'ready-cli': STATUSES['ready-cli'] },
  })
  await page.route('**/api/usage*', (route) => route.fulfill({ json: {
    as_of: new Date().toISOString(),
    providers: { claude: { status: 'error', failure_kind: 'plan-inactive', windows: [] } },
    local: { by_model: {}, by_agent: {}, days: [] },
    agents: [{ id: 'ready-cli', name: 'Ready CLI', provider_id: 'claude', account_id: 'claude', quota: { known: false, fresh: false, windows: [] } }],
    accounts: [{ id: 'claude', vendor: 'claude', default: true, status: 'error', failure_kind: 'plan-inactive', error: 'HTTP 403', windows: [] }],
  } }))
  await openAgents(page)
  await expect(page.getByTestId('agent-state-ready-cli')).toHaveText('Plan inactive')
  await expect(page.getByTestId('agent-open-ready-cli')).toHaveAttribute('title', /Plan inactive$/)
  await page.locator('.agent-card[data-agent-id="ready-cli"]').getByRole('button', { name: /Ready CLI/ }).click()
  await expect(page.getByTestId('agent-detail-status')).toHaveText('Plan inactive')
  await expect(page.getByTestId('billing-detail-ready-cli')).toHaveText('Open billing')
  await expect(page.getByTestId('billing-detail-ready-cli')).toHaveAttribute('href', 'https://claude.ai/settings/billing')
})
