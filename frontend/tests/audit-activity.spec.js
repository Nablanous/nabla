// 실제 mock run의 기록·필터·run 이동·노드 목록과 숨은 탭의 폴링 중단을 잰다. 마지막 시험은 서버 없이 가짜 API 로 사람(member)이 행위자인 행의 이름을 잰다(playwright.people.config.js).
import { test, expect } from '@playwright/test'
import { openInbox, pickTab } from './frame.js'
import { json, openApp, stubApi } from './people.js'

// Runs 탭은 팔레트의 Go to 로 연다 - 계정 메뉴는 누가 로그인했을 때만 있다(D710). 아래 가짜 API 시험의 세션도 사람이 없다
async function openRuns(page) {
  await pickTab(page, 'Runs', 'runs')
}

test('Off runs without waiting and Activity filters, opens runs and stops hidden polling', async ({ page }) => {
  test.skip(process.env.NABLA_MOCK_E2E !== '1', 'Requires an isolated mock server')
  const { warning, updated_at, updated_by, ...policy } = await (await page.request.get('/api/approvals/policy')).json()
  expect((await page.request.put('/api/approvals/policy', { data: { ...policy, mode: 'none' } })).ok()).toBe(true)
  // 모델 하나 run(D27 - `POST /api/runs` 의 `model_id`) - 채팅 턴 입구는 D651 3단계에서 걷힌다
  const response = await page.request.post('/api/runs', { data: { query: '#approval-tool', model_id: 'claude-code', permission: 'full' } })
  expect(response.ok(), await response.text()).toBe(true)
  const { run_id } = await response.json()
  try {
    await expect.poll(async () => (await (await page.request.get(`/api/runs/${run_id}`)).json()).status).toBe('completed')
    expect(await (await page.request.get('/api/approvals')).json()).toEqual([])
    await page.goto('/')
    await openRuns(page)
    await page.getByRole('button', { name: 'Activity', exact: true }).click()
    const log = page.getByTestId('audit-activity')
    await expect(log.getByTestId('audit-row').first()).toBeVisible()
    // 거르기 목록은 사람 말이고 서버에 가는 value 는 예전 그대로다(UI8 S67)
    await expect(log.getByLabel('Activity kind').locator('option[value="tool"]')).toHaveText('Tool used')
    await expect(log.getByLabel('Activity kind').locator('option[value="run_start"]')).toHaveText('Run started')
    await expect(log.getByLabel('Activity category').locator('option[value="external_send"]')).toHaveText('External send')
    await expect(log.getByLabel('Activity category').locator('option[value="credential_use"]')).toHaveText('Credential used')
    await log.getByLabel('Activity run').fill(run_id)
    await log.getByLabel('Activity kind').selectOption('tool')
    await log.getByLabel('Activity category').selectOption('delete')
    await expect(log.getByTestId('audit-row')).toHaveCount(1)
    const row = log.getByTestId('audit-row')
    await expect(row).toContainText('Tool used')
    await expect(row).toContainText('Logged')
    await expect(row).toContainText('Delete')
    await expect(row).toContainText('delete_file')
    // 줄을 누르면 원래 열쇠 · id 와 그 run 으로 가는 길이 펼쳐진다
    await expect(row).toHaveAttribute('data-kind', 'tool')
    await expect(row.getByText(run_id, { exact: true })).toBeHidden()
    await row.locator('summary').click()
    await expect(row.getByTestId('audit-details')).toContainText('tracked')
    await expect(row.getByText(run_id, { exact: true })).toBeVisible()
    await log.getByRole('button', { name: 'Open run' }).click()
    await expect(log).toHaveCount(0)
    await page.getByTestId('run-timeline').getByRole('button').first().click()
    const panel = page.getByTestId('node-panel')
    await panel.getByRole('radio', { name: 'Activity', exact: true }).click()
    await expect(panel.getByTestId('node-activity')).toContainText('delete_file')
    let pulls = 0
    page.on('request', (req) => { if (req.url().includes('/api/audit?')) pulls += 1 })
    await page.getByRole('button', { name: 'Chat', exact: true }).click()
    const before = pulls
    await page.waitForTimeout(3800)
    expect(pulls).toBe(before)
    await openRuns(page)
    await page.getByRole('button', { name: 'Activity', exact: true }).first().click()
    await expect.poll(() => pulls).toBeGreaterThan(before)
  } finally { await page.request.post(`/api/runs/${run_id}/stop`, { timeout: 2000 }).catch(() => {}) }
})

// 사람(member)이 행위자인 행은 서버가 읽을 때 붙인 이름으로 보인다(`audit_api._named`). 서버도 run 도 필요 없다 - 목록 응답만 지어낸다.
test.describe('with every answer made up', () => {
  test.use({ storageState: { cookies: [], origins: [] }, extraHTTPHeaders: {}, viewport: { width: 1200, height: 900 } })

  test('Activity names the member behind a row, and says Member when the server knew no name', async ({ page }) => {
    const ago = (minutes) => new Date(Date.now() - minutes * 60_000).toISOString()
    const member = (name) => ({ type: 'member', id: 'usr_ada', via: 'google', ...(name === undefined ? {} : { name }) })
    const items = [
      { ts: ago(1), kind: 'login', summary: 'Signed in with Google', actor: member('Ada Lovelace') },
      { ts: ago(2), kind: 'logout', summary: 'Signed out', actor: member() },                                // 사람 파일이 모르는 사람 - 서버가 이름을 못 붙였다
      { ts: ago(3), kind: 'login', summary: 'Signed in with Google', actor: member('Eve‮evil') },        // 방향 제어 문자는 걷힌다
      { ts: ago(4), kind: 'token_rotated', summary: 'Token rotated', actor: { type: 'session', id: '3fa9c2d1' } },
    ]
    await stubApi(page, { 'GET /api/auth/status': json({ authenticated: true, via: 'session' }), 'GET /api/audit': json({ items }),
      'GET /api/registry/roster': json([]), 'GET /api/registry/models': json([]) })
    await openApp(page)
    await openRuns(page)
    await page.getByRole('button', { name: 'Activity', exact: true }).click()
    const log = page.getByTestId('audit-activity')
    await expect(log.getByTestId('audit-row')).toHaveCount(4)
    await expect(log.getByTestId('audit-actor')).toHaveText(['Ada Lovelace', 'Member', 'Eve evil', 'Browser session'])
    // 종류 이름이 이미 말한 요약은 줄에 되풀이하지 않는다(`Signed out` · `Token rotated`)
    await expect(log.getByTestId('audit-row').nth(0).locator('summary')).toContainText('Signed in with Google')
    await expect(log.getByTestId('audit-row').nth(1).locator('summary').getByText('Signed out')).toHaveCount(1)
    // 열쇠 · id 는 접힌 칸에 그대로 있다
    await expect(log.getByTestId('audit-row').first().getByTestId('audit-details')).toContainText('member: usr_ada')
  })
})

test('Open run from Activity keeps later Open in Runs links working', async ({ page }) => {
  test.skip(process.env.NABLA_MOCK_E2E !== '1', 'Requires an isolated mock server')
  // Activity 의 Open run 과 App 딥링크(Inbox 카드의 Open run)가 같은 seq 를 만들던 회귀. 스텁만 쓰고 Run 을 누르지 않는다.
  // dev 의 StrictMode 는 마운트 효과를 두 번 돌려 같은 run 을 두 번 읽을 수 있다 — 횟수가 아니라 요청 여부를 본다.
  const opened = []
  await page.route('**/api/runs/active', (route) => route.fulfill({ json: { runs: [{
    run_id: 'gatewait0001', structure_id: 'gate', structure_name: 'Gate', mode: 'org', query: 'gate', calls: 1, elapsed: 4,
    active_nodes: [], busy_agents: [], agents: [], done_nodes: 0, total_nodes: 1, says: [],
    nodes: { reviewer: { state: 'waiting' } }, waiting: ['reviewer'] }] } }))
  await page.route(/\/api\/audit(\?|$)/, (route) => route.fulfill({ json: { items: [
    { ts: '2026-10-11T00:00:00.000Z', kind: 'tool', summary: 'delete_file', run_id: 'activity0001', actor: { type: 'agent', id: 'audit-actor-fixture' } }] } }))
  await page.route(/\/api\/runs\/(activity0001|gatewait0001)$/, (route) => {
    opened.push(new URL(route.request().url()).pathname.split('/').pop())
    return route.fulfill({ status: 404, json: { detail: 'Run not found' } })
  })
  await page.goto('/')
  await openRuns(page)
  await page.getByRole('button', { name: 'Activity', exact: true }).click()
  // 행위자는 `agent: audit-actor-fixture` 가 아니라 이름이고, 종류는 날 열쇠가 아니라 사람 말이다(UI8 S67)
  const row = page.getByTestId('audit-activity').getByTestId('audit-row')
  await expect(row.getByTestId('audit-actor')).toHaveText('Audit Actor Fixture')
  await expect(row).toContainText('Tool used')
  await row.locator('summary').click()
  await page.getByTestId('audit-activity').getByRole('button', { name: 'Open run' }).click()
  await expect.poll(() => opened).toContain('activity0001')
  await openInbox(page)
  await page.getByTestId('inbox-agents-waiting').getByRole('button', { name: 'Open run', exact: true }).click()
  await expect.poll(() => opened).toContain('gatewait0001')
})
