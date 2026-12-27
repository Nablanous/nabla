// 사용자 시험에서 확인한 결함의 화면 회귀망. Probe·Usage·대화 응답은 스텁이고 실제 모델 호출은 없다.
import { test, expect } from './nablaTest.js'
import { fmtCost, fmtStamp } from '../src/lib/format.js'
import { openAgentTeams, teamAction } from './agentHub.js'
import { openAdvanced } from './agentsTab.js'
import { openSkills, pickTab } from './frame.js'

const DAY = 86400_000

test('Cards hide probe noise; CLI detail preserves age, version and progress', async ({ page }) => {
  const last_probe = { at: new Date(Date.now() - 30 * DAY).toISOString(), ok: true, seconds: 2, version: '1.2.3' }
  const agents = [
    { id: 'test-cli', name: 'Test CLI', runtime: 'cli', engine: { model_id: 'claude-code' }, last_probe },
    { id: 'test-http', name: 'Test HTTP', runtime: 'openai_compat', engine: { model_id: 'test-http' } },
  ]
  // Probe 표시 검사는 설치된 CLI를 스캔하는 시간에 의존하지 않는다.
  await page.route('**/api/models', (r) => r.fulfill({ json: [
    { id: 'claude-code', interface: 'cli', adapter: 'claude', command: 'claude', available: true },
    { id: 'test-http', interface: 'openai_compat', available: true },
  ] }))
  await page.route('**/api/registry/roster', (r) => r.fulfill({ json: agents }))
  await page.route('**/api/registry/roster/adopt-all', (r) => r.fulfill({ json: { added: [], errors: [] } }))
  await page.route('**/api/registry/roster/*/status*', (r) => r.fulfill({ json: { installed: true, logged_in: true, key: 'present', last_probe } }))
  let finish
  let done = new Promise((resolve) => { finish = resolve })
  await page.route('**/api/registry/roster/test-cli/probe', async (r) => {
    await done
    return r.fulfill({ json: { ok: true, seconds: 3, version: '1.2.4', answer: 'NABLA_PROBE_OK' } })
  })
  await page.goto('/')
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  const cli = page.locator('.agent-card').filter({ hasText: 'Test CLI' })
  const http = page.locator('.agent-card').filter({ hasText: 'Test HTTP' })
  await expect(http.getByRole('button', { name: 'Test', exact: true })).toHaveCount(0)
  await expect(cli.getByTestId('probe-age')).toHaveCount(0)
  await expect(cli.getByRole('button', { name: 'Test', exact: true })).toHaveCount(0)
  await cli.getByRole('button', { name: /Test CLI/ }).click()
  await openAdvanced(page, 'agent-connection')
  await expect(page.getByTestId('probe-age')).toContainText('30d ago · CLI v1.2.3')
  await expect(page.getByTestId('probe-age')).toContainText('Test again')
  await page.getByTestId('agent-detail-more').click()
  await page.getByTestId('agent-detail-test').click()
  try {
    await expect(page.getByTestId('agent-test-busy')).toContainText('Testing…')
  } finally { finish() }
  // 결과의 머리는 한 줄이고, 버전이 든 옛 한 줄은 접힌 Details 안에 있다
  await expect(page.getByTestId('probe-headline')).toHaveText('Works · 3s')
  await page.getByTestId('probe-details').locator('summary').click()
  await expect(page.getByTestId('probe-details').getByText('CLI v1.2.4', { exact: false })).toBeVisible()
  // 시험이 도는 동안 상세를 떠나면 늦게 온 결과는 다음 방문에 서지 않는다(D724 2)
  done = new Promise((resolve) => { finish = resolve })
  await page.getByTestId('agent-detail-more').click()
  await page.getByTestId('agent-detail-test').click()
  await expect(page.getByTestId('agent-test-busy')).toBeVisible()
  await page.getByRole('button', { name: 'Back to Agent Hub', exact: true }).last().click()
  await cli.getByRole('button', { name: 'More actions' }).click()
  await expect(page.getByRole('menuitem', { name: 'Testing…' })).toBeDisabled()
  await page.keyboard.press('Escape')
  const settled = page.waitForResponse('**/api/registry/roster')
  finish()
  await settled
  await cli.getByRole('button', { name: /Test CLI/ }).click()
  await expect(page.getByRole('heading', { name: 'Test CLI', exact: true })).toBeVisible()
  await expect(page.getByTestId('agent-test-busy')).toHaveCount(0)
  await expect(page.getByTestId('probe-headline')).toHaveCount(0)
  await page.getByRole('button', { name: 'Back to Agent Hub', exact: true }).last().click()
  const card = page.locator('.agent-card').filter({ hasText: 'Test HTTP' })
  await expect(card.getByRole('button', { name: 'Test', exact: true })).toHaveCount(0)
  await expect(page.getByTestId('probe-age')).toHaveCount(0)
  await card.getByRole('button', { name: /Test HTTP/ }).first().click()
  await expect(page.getByRole('heading', { name: 'Test HTTP', exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Test', exact: true })).toHaveCount(0)
  await expect(page.getByText('not measured — press Test', { exact: true })).toHaveCount(0)
})

test('Usage shows the oldest measurement and the next future reset rather than snapshot time', async ({ page }) => {
  const now = Date.now()
  const body = { as_of: new Date(now).toISOString(), accounts: [
    { id: 'claude', vendor: 'claude', status: 'ok', as_of: new Date(now - 2 * 3600_000).toISOString(), windows: [
      { id: 'past', percent: 1, resets_at: new Date(now - DAY).toISOString() },
      { id: 'later', percent: 2, resets_at: new Date(now + DAY).toISOString() },
      { id: 'next', percent: 3, resets_at: new Date(now + 3 * 3600_000).toISOString() },
      { id: 'invalid', percent: 4, resets_at: 'bad-date' },
    ] },
    { id: 'codex', vendor: 'codex', status: 'error', retry_at: new Date(now + 10 * 60_000).toISOString(), windows: [], last_ok: {
      as_of: new Date(now - 5 * 3600_000).toISOString(), windows: [{ id: 'weekly', percent: 20 }] } },
  ], providers: {}, local: { days: [] } }
  await page.route('**/api/usage*', (r) => r.fulfill({ json: body }))
  await page.goto('/')
  await pickTab(page, 'Usage', 'stats')                             // 팔레트의 Go to - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  await expect(page.getByTestId('usage-data-age')).toContainText('5h ago')
  await expect(page.getByTestId('usage-account-claude').getByTestId('next-reset')).toContainText(/Next reset .*in (2h 59m|3h 0m)/)
  await expect(page.getByTestId('usage-account-codex').getByTestId('next-reset')).toHaveCount(0)
  await expect(page.getByTestId('usage-account-codex').getByTestId('usage-retry-at')).toContainText(/^Next check in (9|10)m$/)
  await expect(page.getByTestId('usage-account-claude').getByTestId('usage-retry-at')).toHaveCount(0)
})

// Del 이 Nabla 의 Chat 에서 지은 카드(`design-built`)의 지워진 결과 · Chat 으로 돌아올 때 다시 읽기 시험은 그 화면과 함께 걷었다(D654)

test('run currency is rounded and older timestamps include the year', () => {
  expect(fmtCost(64.525)).toBe('$64.53')
  expect(fmtCost(0.004436)).toBe('$0.0044')
  expect(fmtCost(0)).toBe('$0.00')
  expect(fmtCost(null)).toBe('—')
  const now = Date.parse('2026-10-10T12:00:00Z')
  expect(fmtStamp('2026-10-09T12:00:00Z', now)).toBe('10-09 12:00')
  expect(fmtStamp('2025-10-09T12:00:00Z', now)).toBe('2025-10-09 12:00')
})

test('a draft skill badge explains internal reason codes in readable text', async ({ page }) => {
  const skill = { name: 'draft_info', file: 'draft_info.md', title: 'Draft info', draft: true,
    reasons: ['no_head', 'missing_part:task', 'missing_part:checks'], tags: [] }
  await page.route('**/api/skills?*', (r) => r.fulfill({ json: { skills: [skill], tags: [] } }))
  await page.route('**/api/skills/draft_info', (r) => r.fulfill({ json: { ...skill, path: 'skills/draft_info.md', chars: 0 } }))
  await page.goto('/')
  await openSkills(page)
  const badge = page.getByTestId('skill-row-draft_info').getByText('Draft', { exact: true })
  await expect(badge).toHaveAttribute('title', 'No header — an older format\nNo Task section\nNo Checks section')
  await page.getByTestId('skill-row-draft_info').click()
  await expect(page.getByTestId('skill-state')).toHaveAttribute('title', "Drafts can't be added to agents. Agents that already have it keep it.")
  // 상태 줄은 첫 까닭과 나머지의 수를 말하고, 모두는 그 글의 툴팁이다(D769)
  await expect(page.getByTestId('skill-status')).toContainText('Older format and 2 more')
  await expect(page.getByTestId('skill-status').getByText('Older format and 2 more')).toHaveAttribute('title', 'No header — an older format\nNo Task section\nNo Checks section')
})

test('an older saved team with HTML entities displays its name as text without rewriting it', async ({ page, request }) => {
  test.skip(process.env.NABLA_MOCK_E2E !== '1', 'Creates a team in the isolated mock instance only')
  const API = process.env.NABLA_API_URL
  const id = `entities_${Date.now().toString(36)}`
  const team = { meta: { id, name: 'Research &amp; Review &#39;A&#39;', version: 1, status: 'draft' },
    graph: { nodes: [{ id: 'answer', agent_ref: 'claude', role_prompt: 'Answer' }], edges: [], final_output: 'answer' },
    policy: { max_parallel: 1 } }
  expect((await request.post(`${API}/api/structures`, { data: team })).ok()).toBe(true)
  try {
    await page.goto('/')
    await openAgentTeams(page)
    const card = page.getByTestId('team-row').filter({ hasText: "Research & Review 'A'" })
    await expect(card).toBeVisible()
    await teamAction(page, "Research & Review 'A'", 'Open')            // 카드는 얼굴 · 이름뿐이라(D524) 조직도 창의 Open 이다
    await expect(page.getByTestId("team-detail").getByRole("heading", { name: "Research & Review 'A'" })).toBeVisible()
    const saved = await (await request.get(`${API}/api/structures/${id}`)).json()
    expect(saved.meta.name).toBe(team.meta.name)
    const decoded = await page.evaluate(async () => {
      const { displayName } = await import('/src/lib/format.js')
      return [displayName('AT&T &notable'), displayName('&lt;script&gt;alert(1)&lt;/script&gt;')]
    })
    expect(decoded).toEqual(['AT&T &notable', '<script>alert(1)</script>'])
  } finally {
    await request.delete(`${API}/api/structures/${id}`)
  }
})
