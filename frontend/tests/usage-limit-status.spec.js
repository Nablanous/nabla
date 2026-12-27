import { test, expect } from './nablaTest.js'
import { pickTab } from './frame.js'
import { openAgentCard } from './agentHub.js'

const AGENTS = [
  {
    id: 'claude-limit',
    name: 'Claude Limited',
    harness_id: 'claude',
    runtime: 'cli',
    engine: { command: 'claude' },
  },
  {
    id: 'codex-no-reset',
    name: 'Codex Limited',
    harness_id: 'codex',
    runtime: 'cli',
    engine: { command: 'codex' },
  },
  {
    id: 'generic-err',
    name: 'Generic Error Agent',
    harness_id: 'hermes',
    runtime: 'cli',
    engine: { command: 'hermes' },
  },
]

const STATUS_BY_ID = {
  'claude-limit': {
    id: 'claude-limit',
    installed: true,
    logged_in: true,
    key: 'not_needed',
    email: 'limit-user@example.com',
    status: 'usage_limited',
    usage_limit: {
      status: 'usage_limited',
      label: '연결된 계정 사용량 초과',
      label_en: 'Connected account usage limit exceeded',
      provider: 'claude',
      kind: 'five_hour_limit',
      email: 'limit-user@example.com',
      resets_at: '2026-10-14T15:30:00+00:00',
      message: 'Claude AI usage limit reached|1760455800',
    },
    last_probe: {
      at: '2026-10-14T12:00:00',
      ok: false,
      status: 'usage_limited',
      warnings: ['Claude AI usage limit reached|1760455800'],
      usage_limit: {
        status: 'usage_limited',
        label: '연결된 계정 사용량 초과',
        email: 'limit-user@example.com',
        resets_at: '2026-10-14T15:30:00+00:00',
      },
    },
  },
  'codex-no-reset': {
    id: 'codex-no-reset',
    installed: true,
    logged_in: true,
    key: 'not_needed',
    email: null,
    status: 'usage_limited',
    usage_limit: {
      status: 'usage_limited',
      label: '연결된 계정 사용량 초과',
      label_en: 'Connected account usage limit exceeded',
      provider: 'codex',
      kind: 'quota_exceeded',
      email: null,
      resets_at: null,
      message: 'You exceeded your current quota',
    },
    last_probe: {
      at: '2026-10-14T12:05:00',
      ok: false,
      status: 'usage_limited',
      warnings: ['You exceeded your current quota'],
    },
  },
  'generic-err': {
    id: 'generic-err',
    installed: true,
    logged_in: true,
    key: 'not_needed',
    email: 'ok-user@example.com',
    last_probe: {
      at: '2026-10-14T12:10:00',
      ok: false,
      warnings: ['exit code 1: unexpected crash'],
    },
  },
}

const RUNS_LIST = [
  {
    run_id: 'run-ul-1',
    structure_id: 'single_claude-limit',
    structure_name: 'Claude Limited',
    query: 'Analyze repository architecture',
    status: 'failed',
    status_detail: 'usage_limited',
    usage_limit: {
      status: 'usage_limited',
      label: '연결된 계정 사용량 초과',
      label_en: 'Connected account usage limit exceeded',
      provider: 'claude',
      kind: 'five_hour_limit',
      email: 'limit-user@example.com',
      resets_at: '2026-10-14T15:30:00+00:00',
      message: 'Claude AI usage limit reached|1760455800',
    },
    timestamp: '2026-10-14T12:00:00',
    elapsed_sec: 2.4,
    total_calls: 1,
  },
  {
    run_id: 'run-err-2',
    structure_id: 'single_generic-err',
    structure_name: 'Generic Error Agent',
    query: 'Run broken command',
    status: 'failed',
    status_detail: null,
    usage_limit: null,
    timestamp: '2026-10-14T12:10:00',
    elapsed_sec: 1.1,
    total_calls: 1,
  },
]

const RUN_DETAILS = {
  'run-ul-1': {
    ...RUNS_LIST[0],
    outcome: {
      error: 'Claude AI usage limit reached|1760455800',
      reason: 'usage_limited',
      usage_limit: RUNS_LIST[0].usage_limit,
    },
    node_executions: [
      {
        node_id: 'agent',
        agent_id: 'claude-limit',
        model_id: 'claude-code',
        role: 'Agent',
        status: 'failed',
        status_detail: 'usage_limited',
        error: 'Claude AI usage limit reached|1760455800',
        usage_limit: RUNS_LIST[0].usage_limit,
        elapsed_sec: 2.4,
      },
    ],
  },
  'run-err-2': {
    ...RUNS_LIST[1],
    outcome: {
      error: 'exit code 1: segmentation fault',
      reason: 'failed',
    },
    node_executions: [
      {
        node_id: 'agent',
        agent_id: 'generic-err',
        model_id: 'hermes',
        role: 'Agent',
        status: 'failed',
        error: 'exit code 1: segmentation fault',
        elapsed_sec: 1.1,
      },
    ],
  },
}

test('Agent Hub rows carry no limit badge or email, and the agent page shows the usage_limited badge, the local reset time and a hidden email', async ({ page }) => {
  await page.route('**/api/registry/roster', r => r.fulfill({ json: AGENTS }))
  await page.route('**/api/registry/roster/adopt-all', r => r.fulfill({ json: { added: [], errors: [] } }))
  await page.route('**/api/registry/roster/scan*', r => r.fulfill({ json: [] }))
  await page.route('**/api/registry/setup', r => r.fulfill({ json: {} }))
  await page.route('**/api/registry/roster/*/status*', r => {
    const id = new URL(r.request().url()).pathname.split('/').at(-2)
    return r.fulfill({ json: STATUS_BY_ID[id] || { id, installed: true } })
  })

  await page.goto('/')
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()

  // 홈의 카드는 바깥 표면이다(D703 · D708) - 배지 · 리셋 시각 · 메일은 카드가 아니라 연 에이전트의 상세에 선다
  const rows = page.locator('.agent-card')
  await expect(rows).toHaveCount(3)
  await expect(rows.getByTestId('usage-limit-badge')).toHaveCount(0)
  expect(await page.content()).not.toContain('limit-user@example.com')

  // 화면은 자기 영어 글을 그린다 - 서버가 label 로 보낸 한국어 문구(위 스텁)는 어디에도 보이지 않는다(ui-overhaul C13 · S26)
  const detail = page.getByTestId('agent-detail')
  const heading = detail.getByRole('heading', { level: 1 })
  await page.getByTestId('agent-open-claude-limit').click()
  await expect(heading).toHaveText('Claude Limited')
  await expect(detail.getByTestId('agent-detail-header').getByTestId('usage-limit-badge')).toContainText('Usage limit reached')
  await expect(detail.getByTestId('usage-limit-reset').first()).toContainText('Resets')
  await expect(detail.getByTestId('agent-detail-account')).toHaveAttribute('data-shown', 'false')    // 상세의 메일은 가린 글이다
  expect(await page.content()).not.toContain('limit-user@example.com')
  await expect(page.locator('body')).not.toContainText('연결된 계정')

  await openAgentCard(page, 'codex-no-reset')
  await expect(heading).toHaveText('Codex Limited')
  await expect(detail.getByTestId('agent-detail-header').getByTestId('usage-limit-badge')).toContainText('Usage limit reached')
  await expect(detail.getByTestId('usage-limit-reset')).toHaveCount(0)

  await openAgentCard(page, 'generic-err')
  await expect(heading).toHaveText('Generic Error Agent')
  await expect(detail.getByTestId('usage-limit-badge')).toHaveCount(0)
})

test('Runs view shows usage_limited status, email, and reset time while keeping generic errors as Failed', async ({ page }) => {
  await page.route('**/api/registry/roster', r => r.fulfill({ json: AGENTS }))
  await page.route('**/api/registry/roster/*/status*', r => {
    const id = new URL(r.request().url()).pathname.split('/').at(-2)
    return r.fulfill({ json: STATUS_BY_ID[id] || { id, installed: true } })
  })
  await page.route(/\/api\/runs(\?|$)/, r => r.fulfill({ json: RUNS_LIST }))
  await page.route('**/api/runs/run-ul-1', r => r.fulfill({ json: RUN_DETAILS['run-ul-1'] }))
  await page.route('**/api/runs/run-err-2', r => r.fulfill({ json: RUN_DETAILS['run-err-2'] }))

  await page.goto('/')
  await pickTab(page, 'Runs', 'runs')                               // 팔레트의 Go to - 계정 메뉴는 누가 로그인했을 때만 있다(D710)

  // Runs list row for usage-limited run names its state (the row is a dot and words, D701); the badge, email and reset time are in the detail
  const ulRow = page.locator('[data-testid="run-row"]').filter({ hasText: 'Analyze repository architecture' })
  await expect(ulRow).toContainText('Usage limit reached')
  await expect(ulRow.getByTestId('usage-limit-badge')).toHaveCount(0)

  // Generic failed run still shows "Failed" and no usage-limit badge
  const errRow = page.locator('[data-testid="run-row"]').filter({ hasText: 'Run broken command' })
  await expect(errRow.getByTestId('usage-limit-badge')).toHaveCount(0)
  await expect(errRow).toContainText('Failed')

  // Runs detail view for usage-limited run shows the distinct badge in header & node execution (2 in detail, none in the list)
  await ulRow.click()
  await expect(page.getByTestId('usage-limit-badge')).toHaveCount(2)
  // 배지의 메일은 가린 글이다(D703) - 가린 동안 DOM 에 없고 배지의 툴팁에도 없다. 눈 단추를 누르면 선다
  const limitEmail = page.getByTestId('usage-limit-email').first()
  await expect(limitEmail).toHaveAttribute('data-shown', 'false')
  expect(await page.content()).not.toContain('limit-user@example.com')
  await page.getByTestId('usage-limit-email-toggle').first().click()
  await expect(limitEmail).toContainText('limit-user@example.com')
  await expect(page.getByTestId('usage-limit-reset').first()).toContainText('Resets')
  await expect(page.locator('body')).not.toContainText('연결된 계정')       // 서버 payload 의 한국어 label 은 그리지 않는다

  // Selecting the generic failed run shows no usage-limit badge anywhere
  await errRow.click()
  await expect(page.getByTestId('usage-limit-badge')).toHaveCount(0)
})
