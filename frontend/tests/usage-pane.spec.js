// Usage 화면(D671) — 기간 · 타일 · 갈래 · 날짜별 막대 · 빈 · 로딩 · 오류. `/api/usage/summary` · `/api/spend/today` · `/api/usage` 는 이 파일의 스텁이고
// 숫자는 지어낸 값이다(실측이 아니다). 엔진 자기 스캐너의 숫자는 화면에 들지 않으므로 스텁에도 없다.
import { test, expect } from '@playwright/test'
import { pickTab } from './frame.js'

const days = (n, fill = () => ({})) => Array.from({ length: n }, (_, i) => {
  const d = new Date(Date.UTC(2026, 10, 19 - (n - 1 - i)))
  return { date: d.toISOString().slice(0, 10), turns: 0, chat_turns: 0, run_turns: 0, tokens: null, chat_tokens: 0, run_tokens: 0,
    unknown_token_turns: 0, floor_turns: 0, cost_usd: null, cost_reason: 'subscription', priced_turns: 0, unpriced_turns: 0, last_at: null, ...fill(i) }
})

const slot = (extra) => ({ turns: 0, chat_turns: 0, run_turns: 0, tokens: null, chat_tokens: 0, run_tokens: 0, unknown_token_turns: 0,
  floor_turns: 0, cost_usd: null, cost_reason: 'subscription', priced_turns: 0, unpriced_turns: 0, last_at: null, ...extra })

const recent = new Date(Date.now() - 2 * 60_000).toISOString()

function summary(period = '7d', { reporting = true, configured = true } = {}) {
  const n = { today: 1, '7d': 7, '30d': 30, '90d': 90 }[period]
  return {
    as_of: new Date().toISOString(), period: { id: period, start: '2026-11-13', end: '2026-11-19' },
    engine: { reporting, configured },
    totals: slot({ turns: 342, chat_turns: 290, run_turns: 52, tokens: 1_200_000, chat_tokens: 972_000, run_tokens: 228_000,
      cost_usd: 3.1, cost_reason: 'partial', priced_turns: 12, unpriced_turns: 1 }),
    breakdown: {
      agent: [
        { id: 'basic:claudeAgent', name: 'Claude', kind: 'chat', ...slot({ turns: 180, chat_turns: 180, tokens: 640_000, chat_tokens: 640_000, last_at: recent }) },
        { id: 'reviewer', name: 'M2 Codex Reviewer', kind: 'agent', ...slot({ turns: 40, chat_turns: 10, run_turns: 30, tokens: 210_000, last_at: recent }) },
        { id: 'flash', name: 'DeepSeek Flash', kind: 'agent', ...slot({ turns: 12, run_turns: 12, tokens: 30_000, cost_usd: 0.42, cost_reason: null, priced_turns: 12 }) },
        { id: 'quiet', name: 'Quiet Agent', kind: 'agent', ...slot({ turns: 2, run_turns: 2, tokens: null, unknown_token_turns: 2, cost_reason: 'unpriced', unpriced_turns: 2 }) },
        { id: 'metered', name: 'Metered Agent', kind: 'agent', ...slot({ turns: 3, run_turns: 3, tokens: 900, cost_usd: 0.01, cost_reason: 'partial',
          priced_turns: 1, unpriced_turns: 2, unpriced_reasons: { estimated: 1, no_tokens: 1 } }) },
      ],
      model: [{ id: 'claude-sonnet-5-5', name: 'claude-sonnet-5-5', kind: 'model', ...slot({ turns: 180, tokens: 640_000 }) }],
      team: [{ id: 'review-team', name: 'Review team', kind: 'team', ...slot({ turns: 30, run_turns: 30, tokens: 100_000 }) },
        { id: null, name: null, kind: 'none', ...slot({ turns: 312, tokens: 1_100_000 }) }],
      project: [{ id: 'proj-web', name: 'Web app', kind: 'project', ...slot({ turns: 300, tokens: 1_000_000 }) },
        { id: null, name: null, kind: 'none', ...slot({ turns: 42, tokens: 200_000 }) }],
    },
    days: days(n, (i) => (i === n - 1 ? { chat_tokens: 900, run_tokens: 300, chat_turns: 3, run_turns: 1 } : {})),
  }
}

async function stub(page, { onSummary, spend = { spent_usd: 1.2, cap_usd: 5 } } = {}) {
  const limits = { as_of: new Date().toISOString(), accounts: [], providers: {}, local: { days: [] } }
  await page.route((url) => url.pathname === '/api/usage', (route) => route.fulfill({ json: limits }))
  await page.route((url) => url.pathname === '/api/spend/today',
    (route) => (spend ? route.fulfill({ json: spend }) : route.fulfill({ status: 403, json: { detail: 'Forbidden' } })))
  await page.route((url) => url.pathname === '/api/usage/summary', (route) => onSummary(route, new URL(route.request().url()).searchParams.get('period')))
}

// Usage 탭은 팔레트의 Go to 로 연다 - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
async function openUsage(page) {
  await page.goto('/')
  await pickTab(page, 'Usage', 'stats')
  await expect(page.getByRole('heading', { name: 'Usage', exact: true })).toBeVisible()
}

test('the tiles sum up the period with the Chat share, Nabla prices and the daily cap', async ({ page }) => {
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  await stub(page, { onSummary: (route, period) => route.fulfill({ json: summary(period) }) })
  await openUsage(page)
  await expect(page.getByTestId('usage-tile-tokens')).toContainText('1.2M')
  await expect(page.getByTestId('usage-tile-tokens')).toContainText('Chat 81% · runs 19%')
  await expect(page.getByTestId('usage-tile-turns')).toContainText('342')
  await expect(page.getByTestId('usage-tile-turns')).toContainText('290 in Chat · 52 runs')
  await expect(page.getByTestId('usage-tile-cost')).toContainText('$3.10')
  await expect(page.getByTestId('usage-tile-cost')).toContainText("Nabla's model prices")
  await expect(page.getByTestId('usage-tile-spend')).toContainText('$1.20')
  await expect(page.getByTestId('usage-tile-spend')).toContainText('of $5.00 daily cap')
  await expect(page.getByTestId('usage-updated')).toContainText('Updated')
  await expect(page.getByText('Subscription turns show tokens only', { exact: true })).toBeVisible()
  expect(errors).toEqual([])
})

test('before the engine reports a turn the tiles say Chat is not counted yet', async ({ page }) => {
  await stub(page, { onSummary: (route, period) => route.fulfill({ json: summary(period, { reporting: false }) }) })
  await openUsage(page)
  await expect(page.getByTestId('usage-tile-tokens')).toContainText('Chat turns are not counted yet.')
  await expect(page.getByTestId('usage-tile-turns')).toContainText('From runs, Tasks and Routines')
})

test('without any chat engine the tokens tile says only what is counted', async ({ page }) => {
  await stub(page, { onSummary: (route, period) => route.fulfill({ json: summary(period, { reporting: false, configured: false }) }) })
  await openUsage(page)
  await expect(page.getByTestId('usage-tile-tokens')).toContainText('From runs, Tasks and Routines')
  await expect(page.getByTestId('usage-tile-tokens')).not.toContainText('Chat turns are not counted yet.')
  await expect(page.getByTestId('usage-tile-turns')).toContainText('From runs, Tasks and Routines')
})

test('the breakdown switches between agent, model, team and project, and an absent cell is a dash with its reason', async ({ page }) => {
  await stub(page, { onSummary: (route, period) => route.fulfill({ json: summary(period) }) })
  await openUsage(page)
  const agents = page.getByTestId('usage-table-agent')
  await expect(agents.getByRole('columnheader')).toHaveText(['Agent', 'Turns', 'Tokens', 'API cost', 'Last used'])
  const claude = page.getByTestId('usage-row-agent-basic:claudeAgent')
  await expect(claude.getByRole('cell')).toHaveText(['ClaudeChat', '180', '640k', '—', '2m ago'])
  await expect(claude.getByRole('cell').nth(3)).toHaveAttribute('title', 'Subscription turns show tokens only.')
  await expect(page.getByTestId('usage-row-agent-flash').getByRole('cell').nth(3)).toHaveText('$0.4200')
  const quiet = page.getByTestId('usage-row-agent-quiet').getByRole('cell')
  await expect(quiet.nth(2)).toHaveText('—')
  await expect(quiet.nth(2)).toHaveAttribute('title', 'These turns reported no token counts.')
  await expect(quiet.nth(3)).toHaveAttribute('title', 'The model catalog has no price for these calls.')
  // 단가는 있는데 토큰이 재어지지 않은 호출은 "단가 없음" 이 아니라 그 까닭을 말한다
  await expect(page.getByTestId('usage-row-agent-metered').getByRole('cell').nth(3)).toHaveAttribute('title',
    'Some calls could not be priced, so this is a lower bound. Some calls reported estimated tokens only. Some calls reported no measured tokens.')
  await expect(page.getByText('Unknown', { exact: true })).toHaveCount(0)

  await page.getByTestId('usage-breakdown-team').click()
  await expect(page.getByTestId('usage-table-team').getByRole('columnheader').first()).toHaveText('Team')
  await expect(page.getByTestId('usage-row-team-review-team')).toContainText('Review team')
  await expect(page.getByTestId('usage-row-team-none')).toContainText('No team')
  await page.getByTestId('usage-breakdown-project').click()
  await expect(page.getByTestId('usage-row-project-proj-web')).toContainText('Web app')
  await expect(page.getByTestId('usage-row-project-none')).toContainText('No project')
  await page.getByTestId('usage-breakdown-model').click()
  await expect(page.getByTestId('usage-row-model-claude-sonnet-5-5')).toContainText('640k')
})

test('a period has one bar per day split into Chat and runs', async ({ page }) => {
  await stub(page, { onSummary: (route, period) => route.fulfill({ json: summary(period) }) })
  await openUsage(page)
  await expect(page.getByTestId('usage-by-day').locator('[data-testid^="usage-day-"]')).toHaveCount(7)
  const last = page.getByTestId('usage-day-2026-11-19')
  await expect(last).toHaveAttribute('title', /Chat 900 tokens · 3 turns\nRuns 300 tokens · 1 turns/)
  await page.getByTestId('usage-period-30d').click()
  await expect(page.getByTestId('usage-by-day').locator('[data-testid^="usage-day-"]')).toHaveCount(30)
})

test('switching the period reads that period, and a slow earlier answer never replaces the later one', async ({ page }) => {
  const asked = []
  let releaseSlow
  const slow = new Promise((resolve) => { releaseSlow = resolve })
  await stub(page, {
    onSummary: async (route, period) => {
      asked.push(period)
      if (period === '30d') await slow
      const body = summary(period)
      body.totals.turns = { today: 5, '7d': 342, '30d': 999, '90d': 4000 }[period]
      await route.fulfill({ json: body }).catch(() => {})
    },
  })
  await openUsage(page)
  await expect(page.getByTestId('usage-tile-turns')).toContainText('342')
  await page.getByTestId('usage-period-30d').click()
  await expect(page.getByTestId('usage-tiles-loading')).toBeVisible()        // 고른 기간의 값이 올 때까지는 뼈대다
  await expect(page.getByTestId('usage-tile-turns')).toHaveCount(0)
  await page.getByTestId('usage-period-90d').click()
  await expect(page.getByTestId('usage-tile-turns')).toContainText('4,000')
  releaseSlow()
  await page.waitForTimeout(300)
  await expect(page.getByTestId('usage-tile-turns')).toContainText('4,000')
  expect(asked).toEqual(expect.arrayContaining(['7d', '30d', '90d']))
})

test('loading shows skeleton tiles and rows, never Unknown', async ({ page }) => {
  let release
  const gate = new Promise((resolve) => { release = resolve })
  await stub(page, { onSummary: async (route, period) => { await gate; await route.fulfill({ json: summary(period) }).catch(() => {}) } })
  await openUsage(page)
  await expect(page.getByTestId('usage-tiles-loading')).toBeVisible()
  await expect(page.getByTestId('usage-breakdown-loading')).toBeVisible()
  await expect(page.getByText('Unknown', { exact: true })).toHaveCount(0)
  release()
  await expect(page.getByTestId('usage-tiles')).toBeVisible()
})

test('an empty period says so and keeps the tiles', async ({ page }) => {
  await stub(page, {
    onSummary: (route, period) => route.fulfill({ json: { ...summary(period), totals: slot(), breakdown: { agent: [], model: [], team: [], project: [] }, days: days(7) } }),
  })
  await openUsage(page)
  await expect(page.getByTestId('usage-empty')).toHaveText('No usage in this period')
  await expect(page.getByTestId('usage-tile-turns')).toContainText('0')
  await expect(page.getByTestId('usage-tile-cost')).toContainText('—')
  await expect(page.getByTestId('usage-breakdown')).toHaveCount(0)
})

test('a period with Del relay spend before engine turn reports still shows Breakdown and By day', async ({ page }) => {
  const relaySlot = slot({ turns: 0, cost_usd: 0.042, cost_reason: null, relay_requests: 2, relay_cost_usd: 0.042, last_at: recent })
  await stub(page, {
    onSummary: (route, period) => route.fulfill({
      json: {
        ...summary(period),
        totals: relaySlot,
        breakdown: {
          agent: [{ id: 'del', name: 'Del', kind: 'agent', ...relaySlot }],
          model: [{ id: 'openai/gpt-6-luna', name: 'openai/gpt-6-luna', kind: 'model', ...relaySlot }],
          team: [{ id: null, name: null, kind: 'none', ...relaySlot }],
          project: [{ id: null, name: null, kind: 'none', ...relaySlot }],
        },
        days: days(7, (i) => (i === 6 ? { cost_usd: 0.042, cost_reason: null, relay_requests: 2, relay_cost_usd: 0.042, last_at: recent } : {})),
      },
    }),
  })
  await openUsage(page)
  await expect(page.getByTestId('usage-empty')).toHaveCount(0)
  await expect(page.getByTestId('usage-tile-cost')).toContainText('$0.0420')
  await expect(page.getByTestId('usage-breakdown')).toBeVisible()
  await expect(page.getByTestId('usage-row-agent-del')).toContainText('$0.0420')
  await page.getByTestId('usage-breakdown-project').click()
  await expect(page.getByTestId('usage-row-project-none')).toContainText('$0.0420')
  await expect(page.getByTestId('usage-by-day')).toBeVisible()
  await expect(page.getByTestId('usage-day-2026-11-19')).toHaveAttribute('title', /API cost \$0\.0420/)
})

test('a failed read says Couldn\'t load usage with Retry, and Retry reads again', async ({ page }) => {
  let fail = true
  let reads = 0
  await stub(page, {
    spend: null,
    onSummary: (route, period) => {
      reads += 1
      return fail ? route.fulfill({ status: 500, json: { detail: 'Usage summary failed' } }) : route.fulfill({ json: summary(period) })
    },
  })
  await openUsage(page)
  const alert = page.getByTestId('usage-summary-error')
  await expect(alert).toContainText("Couldn't load usage")
  fail = false
  const before = reads
  await alert.getByRole('button', { name: 'Retry' }).click()
  await expect(page.getByTestId('usage-tiles')).toBeVisible()
  expect(reads).toBeGreaterThan(before)
  await expect(page.getByTestId('usage-tile-spend')).toContainText('—')     // 지출을 못 읽어도 그 칸만 비운다
})

test('a failed read of a newly chosen period shows only the error, never the numbers of the earlier period', async ({ page }) => {
  await stub(page, {
    onSummary: (route, period) => (period === '30d'
      ? route.fulfill({ status: 500, json: { detail: 'Usage summary failed' } })
      : route.fulfill({ json: summary(period) })),
  })
  await openUsage(page)
  await expect(page.getByTestId('usage-tile-turns')).toContainText('342')
  await page.getByTestId('usage-period-30d').click()
  await expect(page.getByTestId('usage-summary-error')).toContainText("Couldn't load usage")
  await expect(page.getByTestId('usage-tiles')).toHaveCount(0)
  await expect(page.getByTestId('usage-tile-turns')).toHaveCount(0)
  await expect(page.getByTestId('usage-by-day')).toHaveCount(0)
  await expect(page.getByTestId('usage-updated')).toHaveCount(0)
  await page.getByTestId('usage-period-7d').click()
  await expect(page.getByTestId('usage-tile-turns')).toContainText('342')
})
