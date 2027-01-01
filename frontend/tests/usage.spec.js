// Usage 탭 — 계정 로그인·실행 기록 없이 전체 로스터와 계량 신뢰도, 그리고 계정마다 한 장인 구독 한도 카드를 검증한다.
// `/api/usage*` · `/api/settings/usage-accounts` 는 전부 스텁이다 — 메일은 example.com 의 지어낸 주소이고, 숫자는 이 파일에서 지어낸
// 값이다(실측값이 아니다). 리셋 시각은 `Date.now()` 에서 계산해 카운트다운 글을 결정적으로 만든다(30초 여유).
import { test, expect } from './nablaTest.js'
import { leaveConnectAdvanced, openConnectAdvanced, openConnectAgents, pickTab, railItem } from './frame.js'

const roster = [
  ['claude', 'Claude'], ['codex', 'Codex'], ['kimi', 'Kimi'], ['grok', 'Grok'],
  ['agy', 'Antigravity'], ['hermes', 'Hermes'], ['custom-research', 'Custom Research Agent'],
].map(([id, name]) => ({ id, name, runtime: 'cli', engine: { model_id: id } }))

const unknown = () => ({ calls: 2, tokens_total: null, measured_tokens: 0, estimated_tokens: 0,
  measured_calls: 0, estimated_calls: 0, unknown_calls: 2, cost_usd: null, seconds: 6 })

const HOUR = 3_600_000
const DAY = 24 * HOUR
const at = (ms) => new Date(Date.now() + ms).toISOString()

// 계정 칸이 없는 옛 응답 꼴 — 프로바이더마다 기본 계정 하나로 읽혀야 한다
function snapshot() {
  const agents = [...roster, { id: 'del', name: 'Del', runtime: 'platform' }].map(agent => ({
    id: agent.id, name: agent.name, runtime: agent.runtime, model_id: agent.engine?.model_id,
    quota: { known: false, fresh: false, remaining_percent: null, windows: [] },
    local: { today: unknown(), total: unknown() },
  }))
  // 실제 한도 0%와 미측정 null이 서로 다른 표시를 가져야 한다.
  agents.find(agent => agent.id === 'codex').quota = { known: true, fresh: true, remaining_percent: 0 }
  agents.find(agent => agent.id === 'agy').quota = { known: true, fresh: true, remaining_percent: 75 }
  return {
    as_of: '2026-09-09T02:00:00Z', agents,
    providers: {
      grok: { status: 'ok', quality: 'measured', quota_known: false, requests_today: 2,
        tokens_today: null, tokens_week: { input: 600, output: 40, total: 640 } },
      antigravity: { status: 'ok', quality: 'measured', quota_known: true, requests_today: null,
        tokens_today: { input: 90, output: 10, total: 100 }, tokens_source: 'Nabla run results',
        account: { status: 'ok', windows: [{ label: 'Weekly · Gemini', percent: 25 }] } },
    },
    local: { by_model: {}, by_agent: {}, days: [] },
  }
}

// 계정별 응답 — 기본 계정 다섯 + Claude 추가 계정 하나
function accounts() {
  const asOf = new Date().toISOString()
  return [
    { id: 'claude', vendor: 'claude', label: null, default: true, email: 'ada@example.com', plan: 'Max', status: 'ok', as_of: asOf,
      quality: 'measured', windows: [
        { id: 'session', label: 'Session (5h)', percent: 3, resets_at: at(2 * HOUR + 30_000), severity: 'normal', is_active: true },
        { id: 'weekly', label: 'Weekly (all)', percent: 34, resets_at: at(3 * DAY + 4 * HOUR + 30_000), severity: 'normal' }] },
    { id: 'claude:work', vendor: 'claude', label: 'Work', default: false, email: null, plan: 'Pro', status: 'ok', as_of: asOf,
      windows: [{ id: 'session', label: 'Session (5h)', percent: 61, resets_at: at(HOUR + 30_000), severity: 'normal' }] },
    { id: 'codex', vendor: 'codex', label: null, default: true, email: 'ada@example.com', plan: 'pro', status: 'ok', as_of: asOf,
      windows: [{ id: 'weekly', label: 'Weekly', percent: 100, resets_at: at(6 * DAY + 30_000) }] },
    { id: 'kimi', vendor: 'kimi', label: null, default: true, email: null, plan: null, status: 'no_auth', as_of: null, windows: [] },
    { id: 'grok', vendor: 'grok', label: null, default: true, email: null, plan: null, status: 'unknown', as_of: null, windows: [],
      note: 'Grok does not publish an account quota' },
    { id: 'antigravity', vendor: 'antigravity', label: null, default: true, email: null, plan: null, status: 'ok', as_of: asOf,
      windows: [{ id: 'gemini', label: 'Weekly · Gemini', percent: 25, resets_at: null, severity: 'normal' }] },
  ]
}

async function openUsage(page, body) {
  await page.route('**/api/registry/roster', route => route.fulfill({ json: roster }))
  await page.route('**/api/usage*', route => route.fulfill({ json: body }))
  await page.goto('/')
  await pickTab(page, 'Usage', 'stats')                             // 팔레트의 Go to - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  await expect(page.getByRole('heading', { name: 'Usage', exact: true })).toBeVisible()
}

test('an old answer without account rows still reads as one card per vendor, preserving unknown values', async ({ page }) => {
  const pageErrors = []
  page.on('pageerror', error => pageErrors.push(error.message))
  await openUsage(page, snapshot())
  // 에이전트별 한도 표(Connected agents)는 갈래 표(Breakdown)로 바뀌었다(D671) - 한도는 계정 카드에, 에이전트의 몫은 갈래 표에 있다
  await expect(page.getByRole('columnheader', { name: 'Account quota left', exact: true })).toHaveCount(0)

  // 계정 칸이 없는 옛 응답도 계정 카드로 읽힌다 — 프로바이더마다 기본 계정 하나, 메일은 모름
  const grokCard = page.getByTestId('usage-account-grok')
  await expect(grokCard).toContainText('observed calls')
  await expect(grokCard).toContainText('640 tokens in 7 days')
  await expect(grokCard).toContainText('Account quota unavailable')
  await expect(grokCard).not.toContainText('% used')
  await expect(grokCard.getByTestId('account-email')).toHaveCount(0)                    // 메일을 모르면 그 줄이 없다 - 지어내지도 `Email unknown` 도 쓰지 않는다(D703)
  await expect(grokCard).not.toContainText('Email unknown')
  const agyCard = page.getByTestId('usage-account-antigravity')
  await expect(agyCard).toContainText('25% used')
  await expect(agyCard.getByText('25% used', { exact: true })).toHaveAttribute('title', '75% left')      // 한 사실은 한 번 - 남은 몫은 툴팁이다(D769)
  await expect(agyCard).toContainText('100 tokens today')
  // 응답에 없는 벤더도 자리는 있다 — 값을 지어내지 않고 데이터가 없다고 말한다
  await expect(page.getByTestId('usage-account-claude')).toContainText('No usage data yet')
  await expect(page.getByTestId('usage-account-claude')).not.toContainText('%')
  expect(pageErrors).toEqual([])
})

test('Cursor, now Grok Build, keeps its line only for a person who still uses it', async ({ page }) => {
  const cursor = { id: 'cursor', vendor: 'cursor', label: null, default: true, email: null, plan: null, status: 'no_auth', as_of: null, windows: [] }
  const line = page.getByTestId('usage-vendor-cursor')
  // 로그인한 적도 없고 Cursor 로 도는 에이전트도 없다 - 접힌 줄에도 없다
  await openUsage(page, { ...snapshot(), accounts: [...accounts(), cursor] })
  await expect(page.getByTestId('usage-idle-vendors')).toBeVisible()
  await expect(line).toHaveCount(0)
  // 로그아웃된 Cursor 에이전트가 있다 - 접힌 줄에 남는다
  const agent = { id: 'cursor', name: 'Cursor', runtime: 'cli', provider_id: 'cursor', quota: { known: false }, local: { today: unknown(), total: unknown() } }
  await openUsage(page, { ...snapshot(), agents: [...snapshot().agents, agent], accounts: [...accounts(), cursor] })
  await expect(page.getByTestId('usage-idle-vendors').locator('[data-testid="usage-vendor-cursor"]')).toHaveCount(1)
  // 한도를 읽을 수 있다 - 에이전트가 없어도 그 숫자를 보인다
  await openUsage(page, { ...snapshot(), accounts: [...accounts(), { ...cursor, status: 'ok', as_of: new Date().toISOString(),
    windows: [{ id: 'total', label: 'Total', percent: 42, resets_at: null, severity: 'normal' }] }] })
  await expect(line).toContainText('42% used')
})

test('Subscription limits show one card per account, grouped by vendor, with its name, a hidden email, plan, bars and reset countdowns', async ({ page }) => {
  const pageErrors = []
  page.on('pageerror', error => pageErrors.push(error.message))
  await openUsage(page, { ...snapshot(), accounts: accounts() })

  const order = await page.locator('[data-testid^="usage-vendor-"]').evaluateAll(els => els.map(e => e.dataset.testid))
  expect(order).toEqual(['usage-vendor-claude', 'usage-vendor-codex', 'usage-vendor-grok', 'usage-vendor-antigravity', 'usage-vendor-kimi', 'usage-vendor-gemini'])
  // 할 말이 없는 벤더(로그인한 적 없음 · 읽을 것 없음)는 빈 줄로 늘어서지 않고 목록 끝의 접힌 줄 하나에 모인다(D769)
  const idle = page.getByTestId('usage-idle-vendors')
  await expect(idle.locator('[data-testid^="usage-vendor-"]')).toHaveCount(2)
  await expect(page.getByTestId('usage-account-kimi')).toBeHidden()
  await idle.locator('summary').click()
  await expect(page.getByTestId('usage-account-kimi')).toBeVisible()
  const claude = page.getByTestId('usage-vendor-claude')
  await expect(claude).toContainText('2 accounts')
  await expect(claude.locator('[data-testid^="usage-account-"]')).toHaveCount(2)

  // 기본 계정 — 이름 · 가린 메일 · 플랜 · 창마다 막대와 리셋 카운트다운. 메일은 눈 단추를 눌러야 선다(D703)
  const main = page.getByTestId('usage-account-claude')
  await expect(main.getByTestId('account-heading-name')).toHaveText('Claude')
  await expect(main.getByTestId('account-email')).toHaveAttribute('data-shown', 'false')
  await expect(main).not.toContainText('ada@example.com')
  await main.getByTestId('account-email-toggle').click()
  await expect(main.getByTestId('account-email')).toContainText('ada@example.com')
  await expect(main).toContainText('Max')
  await expect(main).toContainText('CLI sign-in')
  await expect(main).toContainText('Session (5h)')
  await expect(main).toContainText('3% used')
  await expect(main).toContainText('in 2h 0m')
  await expect(main).toContainText('Active')
  await expect(main).toContainText('Weekly (all)')
  await expect(main).toContainText('34% used')
  await expect(main).toContainText('in 3d 4h')
  // 더한 계정 — 숫자는 그 계정의 것이고, 메일을 모르면 그 줄이 없다
  const work = page.getByTestId('usage-account-claude:work')
  await expect(work.getByTestId('account-email')).toHaveCount(0)
  await expect(work.getByTestId('account-heading-name')).toHaveText('Claude (Work)')
  await expect(work).toContainText('Work')
  await expect(work).toContainText('Pro')
  await expect(work).toContainText('61% used')
  await expect(work).toContainText('in 1h 0m')
  await expect(work).not.toContainText('34% used')
  await expect(work).not.toContainText('CLI sign-in')

  await expect(page.getByTestId('usage-account-codex')).toContainText('100% used')
  await expect(page.getByTestId('usage-account-kimi').getByTestId('account-email')).toHaveCount(0)
  await expect(page.getByTestId('usage-account-kimi')).toContainText('Not connected')
  // 계정 쿼터를 알려 주지 않는 벤더는 모름으로 남는다 — 0% 도 100% 남음도 아니다
  const grok = page.getByTestId('usage-account-grok')
  await expect(grok).toContainText('Quota unknown')
  await expect(grok).toContainText('Grok does not publish an account quota')
  await expect(grok).not.toContainText('% used')
  await expect(grok).not.toContainText('% left')

  // 레일의 사용률도 같은 계정을 계정마다 보인다 - 같은 벤더의 계정이 둘이면 이름 · 툴팁 · 사용량 창에 이름표가 붙는다
  const trigger = page.getByTestId('sidebar-usage-trigger')
  await expect(trigger).toHaveAttribute('aria-label', /Claude \(Work\) 61% used/)
  await trigger.hover()
  await expect(page.getByTestId('rail-tooltip')).toContainText('Claude (Work) 61%')
  await trigger.click()
  await expect(page.getByTestId('usage-popover-row-claude:work')).toContainText('Claude (Work)')
  await expect(page.getByTestId('usage-popover-row-claude:work')).toContainText('61% used')
  await expect(page.getByTestId('usage-popover-row-claude')).toContainText('Claude (default)')          // 창의 줄은 메일이 아니라 꼬리로 갈린다(D703)
  await expect(page.getByTestId('usage-popover-row-claude')).not.toContainText('ada@example.com')
  expect(pageErrors).toEqual([])
})

test('Cursor account shows all quota windows and its reported On-demand limit', async ({ page }) => {
  const reset = at(3 * DAY)
  await openUsage(page, { ...snapshot(), accounts: [{ id: 'cursor', vendor: 'cursor', default: true,
    status: 'ok', plan: 'Pro', as_of: at(0),
    on_demand: { enabled: true, spent_usd: 4.2, limit_usd: 24 },
    windows: [
      { id: 'included', label: 'Included', percent: 27, resets_at: reset },
      { id: 'auto', label: 'Auto', percent: 18, resets_at: reset },
      { id: 'api', label: 'API', percent: 72, resets_at: reset },
      { id: 'on_demand', label: 'On-demand', percent: 17.5, resets_at: reset },
    ] }] })
  const card = page.getByTestId('usage-account-cursor')
  for (const label of ['Included', 'Auto', 'API', 'On-demand']) {
    await expect(card.getByText(label, { exact: true })).toBeVisible()
  }
  await expect(card.getByTestId('on-demand')).toContainText('$4.20 spent')
  await expect(card.getByTestId('on-demand')).toContainText('$24.00 limit')
  await expect(card.getByTestId('on-demand')).toHaveText(/· On$/)
  await expect(card).toContainText('72% used')
  await expect(card.getByTestId('next-reset')).toBeVisible()
})

test('Oldest data includes OAuth window observations under a fresh feed', async ({ page }) => {
  const old = at(-2 * HOUR)
  await openUsage(page, { ...snapshot(), accounts: [{ id: 'claude', vendor: 'claude', default: true, status: 'ok',
    as_of: at(0), windows: [{ id: 'session', label: 'Session', percent: 30 },
      { id: 'fable', label: 'Fable weekly', percent: 97, as_of: old }] }] })
  await expect(page.getByTestId('usage-data-age')).toContainText('2h ago')
})

test('Settings › Usage accounts adds an account, shows why a path is refused, and saves the whole list', async ({ page }) => {
  const vendors = [{ id: 'claude', name: 'Claude' }, { id: 'codex', name: 'Codex' }, { id: 'kimi', name: 'Kimi' }]
  const puts = []
  let saved = []
  await page.route('**/api/settings/usage-accounts', async (route) => {
    const req = route.request()
    if (req.method() === 'PUT') {
      const body = req.postDataJSON()
      puts.push(body)
      if (body.accounts.some(a => a.path !== undefined && !/^(?:[A-Za-z]:\\|\/)/.test(a.path))) {
        return route.fulfill({ status: 400, json: { detail: 'Account 1: the path must be absolute' } })
      }
      saved = body.accounts.map((a, i) => ({ id: a.id || `acct-${i + 1}`, vendor: a.vendor, label: a.label,
        configured: true, email: 'work@example.com' }))
      return route.fulfill({ json: { ok: true, accounts: saved, vendors } })
    }
    return route.fulfill({ json: { accounts: saved, vendors } })
  })
  await page.goto('/')
  // D670 - Usage accounts 는 Agent Hub › Connect agents 다(계정 메뉴를 거치지 않는다 - D710)
  const advanced = await openConnectAdvanced(await openConnectAgents(page))            // 사용 계정은 Providers 의 Advanced 에 있다
  const section = advanced.getByTestId('usage-accounts-settings')
  await expect(section.getByRole('button', { name: 'Add account' })).toBeVisible()
  await expect(section.getByTestId('usage-account-row')).toHaveCount(0)
  await expect(section.getByRole('button', { name: 'Save accounts' })).toHaveCount(0)   // 바뀐 것이 없으면 저장 단추도 없다

  await section.getByRole('button', { name: 'Add account' }).click()
  await section.getByLabel('Account 1 vendor').selectOption('codex')
  await section.getByLabel('Account 1 label').fill('Work laptop')
  await section.getByLabel('Account 1 path').fill('relative/codex-home')
  await section.getByRole('button', { name: 'Save accounts' }).click()
  await expect(section.getByRole('alert')).toContainText('the path must be absolute')

  await section.getByLabel('Account 1 path').fill('C:\\Users\\ada\\codex-work')
  await section.getByRole('button', { name: 'Save accounts' }).click()
  await expect(section.getByRole('status')).toContainText('Saved')
  await expect(section.getByRole('alert')).toHaveCount(0)
  await expect(section.getByTestId('usage-account-row')).toHaveCount(1)
  expect(puts.at(-1)).toEqual({ accounts: [{ id: null, vendor: 'codex', path: 'C:\\Users\\ada\\codex-work', label: 'Work laptop' }] })
  await expect(section.getByLabel('Account 1 path')).toHaveValue('')
  await expect(section).not.toContainText('work@example.com')                          // 사용 계정의 메일도 가린 글이다(D703) - 가린 동안 DOM 에 없다
  await expect(section.locator('.private-text[data-shown="false"]')).toHaveCount(1)
  await section.getByLabel('Account 1 label').fill('Renamed')
  await section.getByLabel('Account 1 vendor').selectOption('kimi')
  await expect(section.locator('.private-text')).toHaveCount(0)                         // 벤더를 바꾸면 그 메일은 줄에서 빠진다
  await section.getByLabel('Account 1 vendor').selectOption('codex')
  await expect(section.getByLabel('Account 1 path')).toHaveAttribute('placeholder', 'Saved. Enter a path to replace it')
  await section.getByRole('button', { name: 'Save accounts' }).click()
  await expect.poll(() => puts.at(-1)).toEqual({ accounts: [{ id: 'acct-1', vendor: 'codex', label: 'Renamed' }] })

  await section.getByRole('button', { name: 'Remove account 1' }).click()
  await section.getByRole('button', { name: 'Save accounts' }).click()
  await expect.poll(() => puts.at(-1)).toEqual({ accounts: [] })
  await expect(section.getByTestId('usage-account-row')).toHaveCount(0)
})

test('a usage account saved with an email label shows it hidden until Rename, and leaving Advanced or the tab closes the editor', async ({ page }) => {
  const LABEL = 'owner@example.test'
  const EDITED = 'ops@example.test'
  const vendors = [{ id: 'claude', name: 'Claude' }, { id: 'codex', name: 'Codex' }]
  const puts = []
  let saved = [{ id: 'acct-1', vendor: 'codex', label: LABEL, configured: true, email: null }]
  await page.route('**/api/settings/usage-accounts', async (route) => {
    const req = route.request()
    if (req.method() === 'PUT') {
      const body = req.postDataJSON()
      puts.push(body)
      saved = body.accounts.map((a, i) => ({ id: a.id || `acct-${i + 1}`, vendor: a.vendor, label: a.label, configured: true, email: null }))
      return route.fulfill({ json: { ok: true, accounts: saved, vendors } })
    }
    return route.fulfill({ json: { accounts: saved, vendors } })
  })
  const leaks = async () => { const html = await page.content(); return [LABEL, EDITED].filter((m) => html.includes(m)) }
  await page.goto('/')
  const setup = await openConnectAgents(page)
  const advanced = await openConnectAdvanced(setup)
  const section = advanced.getByTestId('usage-accounts-settings')
  const label = section.getByTestId('usage-account-row').locator('.private-text')
  // 저장한 메일 이름표는 가린 글이다 - 편집 칸(그 value 속성)은 Rename 을 누르기 전에는 없다
  await expect(label).toHaveAttribute('data-shown', 'false')
  await expect(section.getByLabel('Account 1 label')).toHaveCount(0)
  expect(await leaks()).toEqual([])
  // Rename 은 사람이 고른 드러냄이다 - 원래 이름표가 든 칸이 열리고 포커스를 받는다
  await section.getByRole('button', { name: 'Rename account 1' }).click()
  const input = section.getByLabel('Account 1 label')
  await expect(input).toBeFocused()
  await expect(input).toHaveValue(LABEL)
  await input.fill(EDITED)
  // 다른 것을 보러 가면 편집 칸이 그 자리에서 닫혀 다시 가린다 - 고친 글은 남는다
  await leaveConnectAdvanced(setup)
  expect(await leaks()).toEqual([])
  await openConnectAdvanced(setup)
  await expect(label).toHaveAttribute('data-shown', 'false')
  await expect(section.getByRole('button', { name: 'Save accounts' })).toBeVisible()
  // 다른 탭으로 가도 같다
  await section.getByRole('button', { name: 'Rename account 1' }).click()
  await expect(section.getByLabel('Account 1 label')).toHaveValue(EDITED)
  await railItem(page, 'Routines').click()
  await expect(page.getByTestId('automations-tab')).toBeVisible({ timeout: 15000 })   // 이 페이지에서 처음 여는 탭이라 화면 묶음을 늦게 읽는다
  expect(await leaks()).toEqual([])
  // 레일로 돌아오면 Agent Hub 는 홈으로 간다(D746) - 저장하지 않은 계정 목록은 미저장 변경이라 먼저 묻고, Cancel 은 그 화면에 남는다
  await railItem(page, 'Agent Hub').click()
  const ask = page.getByTestId('ask-box')
  await expect(ask).toContainText('Discard unsaved changes?')
  expect(await leaks()).toEqual([])
  await ask.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(ask).toHaveCount(0)
  await expect(section.getByLabel('Account 1 label')).toHaveCount(0)
  await expect(label).toHaveAttribute('data-shown', 'false')
  // 저장은 고친 이름표를 보내고, 저장한 메일 이름표는 다시 가린 채 선다
  await section.getByRole('button', { name: 'Save accounts' }).click()
  await expect.poll(() => puts.at(-1)).toEqual({ accounts: [{ id: 'acct-1', vendor: 'codex', label: EDITED }] })
  await expect(section.getByRole('status')).toContainText('Saved')
  await expect(section.getByLabel('Account 1 label')).toHaveCount(0)
  expect(await leaks()).toEqual([])
})

test('a plain label typed into an email is hidden when Advanced or the tab is left, and the draft is kept', async ({ page }) => {
  const DRAFT = 'owner@example.test'
  const vendors = [{ id: 'claude', name: 'Claude' }, { id: 'codex', name: 'Codex' }]
  const puts = []
  let saved = [{ id: 'acct-1', vendor: 'codex', label: 'Work', configured: true, email: null }]
  await page.route('**/api/settings/usage-accounts', async (route) => {
    const req = route.request()
    if (req.method() === 'PUT') {
      const body = req.postDataJSON()
      puts.push(body)
      saved = body.accounts.map((a, i) => ({ id: a.id || `acct-${i + 1}`, vendor: a.vendor, label: a.label, configured: true, email: null }))
      return route.fulfill({ json: { ok: true, accounts: saved, vendors } })
    }
    return route.fulfill({ json: { accounts: saved, vendors } })
  })
  const leaks = async () => (await page.content()).includes(DRAFT)
  await page.goto('/')
  const setup = await openConnectAgents(page)
  const advanced = await openConnectAdvanced(setup)
  const section = advanced.getByTestId('usage-accounts-settings')
  const label = section.getByTestId('usage-account-row').locator('.private-text')
  // 메일이 아닌 이름표는 칸에서 바로 고친다 - 고친 글이 메일이 되면 Advanced 를 떠나는 그 자리에서 칸이 닫혀 가린 글로 선다
  await expect(section.getByLabel('Account 1 label')).toHaveValue('Work')
  await section.getByLabel('Account 1 label').fill(DRAFT)
  await leaveConnectAdvanced(setup)
  expect(await leaks()).toBe(false)
  await openConnectAdvanced(setup)
  await expect(label).toHaveAttribute('data-shown', 'false')
  await expect(section.getByLabel('Account 1 label')).toHaveCount(0)
  // 다른 탭으로 가도 같다
  await section.getByRole('button', { name: 'Rename account 1' }).click()
  await expect(section.getByLabel('Account 1 label')).toHaveValue(DRAFT)
  await railItem(page, 'Routines').click()
  await expect(page.getByTestId('automations-tab')).toBeVisible({ timeout: 15000 })   // 이 페이지에서 처음 여는 탭이라 화면 묶음을 늦게 읽는다
  expect(await leaks()).toBe(false)
  // 레일로 돌아오면 Agent Hub 는 홈으로 간다(D746) - 저장하지 않은 계정 목록은 먼저 묻고, Cancel 은 그 화면에 남는다
  await railItem(page, 'Agent Hub').click()
  const ask = page.getByTestId('ask-box')
  await expect(ask).toContainText('Discard unsaved changes?')
  expect(await leaks()).toBe(false)
  await ask.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(ask).toHaveCount(0)
  await expect(label).toHaveAttribute('data-shown', 'false')
  // 고친 글은 남아 그대로 저장된다
  await section.getByRole('button', { name: 'Save accounts' }).click()
  await expect.poll(() => puts.at(-1)).toEqual({ accounts: [{ id: 'acct-1', vendor: 'codex', label: DRAFT }] })
  expect(await leaks()).toBe(false)
})

test('a usage account path typed with an email is hidden when Advanced or the tab is left, and the draft is kept', async ({ page }) => {
  const PATH_EMAIL = 'path.owner@example.test'
  const PATH = `C:\\Profiles\\${PATH_EMAIL}\\.codex`
  const vendors = [{ id: 'claude', name: 'Claude' }, { id: 'codex', name: 'Codex' }]
  const puts = []
  let saved = [{ id: 'acct-1', vendor: 'codex', label: 'Work', configured: true, email: null }]
  await page.route('**/api/settings/usage-accounts', async (route) => {
    const req = route.request()
    if (req.method() === 'PUT') {
      const body = req.postDataJSON()
      puts.push(body)
      saved = body.accounts.map((a, i) => ({ id: a.id || `acct-${i + 1}`, vendor: a.vendor, label: a.label, configured: true, email: null }))
      return route.fulfill({ json: { ok: true, accounts: saved, vendors } })
    }
    return route.fulfill({ json: { accounts: saved, vendors } })
  })
  const leaks = async () => (await page.content()).includes(PATH_EMAIL)
  await page.goto('/')
  const setup = await openConnectAgents(page)
  const advanced = await openConnectAdvanced(setup)
  const section = advanced.getByTestId('usage-accounts-settings')
  const path = section.getByRole('textbox', { name: 'Account 1 path', exact: true })
  // 경로 칸도 이름표 칸과 같다 - 친 글에 메일이 들면 Advanced 를 떠나는 그 자리에서 칸이 닫혀 가린 글로 선다
  await path.fill(PATH)
  await leaveConnectAdvanced(setup)
  expect(await leaks()).toBe(false)
  await openConnectAdvanced(setup)
  await expect(path).toHaveCount(0)
  await expect(section.getByTestId('usage-account-path').locator('.private-text')).toHaveAttribute('data-shown', 'false')
  // 다른 탭으로 가도 같다 - 다시 연 칸에는 친 글이 그대로 있다
  await section.getByRole('button', { name: 'Edit the path of account 1' }).click()
  await expect(path).toHaveValue(PATH)
  await railItem(page, 'Routines').click()
  await expect(page.getByTestId('automations-tab')).toBeVisible({ timeout: 15000 })   // 이 페이지에서 처음 여는 탭이라 화면 묶음을 늦게 읽는다
  expect(await leaks()).toBe(false)
  // 레일로 돌아오면 Agent Hub 는 홈으로 간다(D746) - 저장하지 않은 계정 목록은 먼저 묻고, Cancel 은 그 화면에 남는다
  await railItem(page, 'Agent Hub').click()
  const ask = page.getByTestId('ask-box')
  await expect(ask).toContainText('Discard unsaved changes?')
  expect(await leaks()).toBe(false)
  await ask.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(ask).toHaveCount(0)
  await expect(path).toHaveCount(0)
  await section.getByRole('button', { name: 'Save accounts' }).click()
  await expect.poll(() => puts.at(-1)).toEqual({ accounts: [{ id: 'acct-1', vendor: 'codex', path: PATH, label: 'Work' }] })
  expect(await leaks()).toBe(false)
})

test('Usage tab and sidebar dialog distinguish Plan inactive, Access refused, and Limit reached with Open billing', async ({ page }) => {
  const asOf = new Date().toISOString()
  const resets = at(3 * HOUR + 30_000)
  const blockedSnapshot = {
    as_of: asOf,
    providers: { claude: { status: 'error', failure_kind: 'plan-inactive', windows: [] } },
    local: { by_model: {}, by_agent: {}, days: [] },
    agents: [
      { id: 'claude', name: 'Claude Code', provider_id: 'claude', account_id: 'claude', quota: { known: false, fresh: false, windows: [] } },
      { id: 'claude-work', name: 'Claude Code · Work', provider_id: 'claude', account_id: 'claude:work', quota: { known: true, fresh: true, windows: [] } },
      { id: 'codex', name: 'Codex', provider_id: 'codex', account_id: 'codex', quota: { known: false, fresh: false, windows: [] } },
      { id: 'kimi', name: 'Kimi', provider_id: 'kimi', account_id: 'kimi', quota: { known: false, fresh: false, windows: [] } },
    ],
    accounts: [
      { id: 'claude', vendor: 'claude', label: null, default: true, email: 'first@example.test', plan: 'Max',
        status: 'error', failure_kind: 'plan-inactive', error: 'HTTP 403', windows: [] },
      { id: 'claude:work', vendor: 'claude', label: 'Work', default: false, email: 'work@example.test', plan: 'Pro',
        status: 'ok', as_of: asOf, windows: [{ id: 'session', label: 'Session (5h)', percent: 34, resets_at: resets, severity: 'normal' }] },
      { id: 'codex', vendor: 'codex', label: null, default: true, email: null, plan: 'Pro',
        status: 'error', failure_kind: 'refused', error: 'HTTP 403', windows: [] },
      { id: 'kimi', vendor: 'kimi', label: null, default: true, email: null, plan: null,
        status: 'no_data', windows: [], closed: { why: 'limit', until: resets } },
    ],
  }
  await openUsage(page, blockedSnapshot)

  // plan-inactive Claude: Plan inactive + 안내 + Open billing(정확한 주소) + Retry, Login expired 나 Sign in 없음
  const first = page.getByTestId('usage-account-claude')
  await expect(first).toContainText('Plan inactive')
  await expect(first).toContainText('The plan may have ended, or a payment is past due. Signing in again does not change this')
  await expect(first).not.toContainText('Login expired')
  await expect(first).not.toContainText('Sign in to this account again')
  await expect(first.getByTestId('account-billing-claude')).toHaveText('Open billing')
  await expect(first.getByTestId('account-billing-claude')).toHaveAttribute('href', 'https://claude.ai/settings/billing')
  await expect(first.getByTestId('account-retry-claude')).toBeVisible()
  await expect(first.getByRole('button', { name: /Sign in/ })).toHaveCount(0)

  // 둘째 Claude(정상)
  const work = page.getByTestId('usage-account-claude:work')
  await expect(work).toContainText('34% used')

  // refused (결제 주소 없는 벤더는 Open billing 없음)
  const codex = page.getByTestId('usage-account-codex')
  await expect(codex).toContainText('Access refused')
  await expect(codex).toContainText('The provider turned this account away. Check its plan, or sign in again')
  await expect(codex.getByTestId('account-billing-codex')).toHaveCount(0)

  // closed limit
  const kimi = page.getByTestId('usage-account-kimi')
  await expect(kimi).toContainText('Limit reached')
  await expect(kimi).toContainText('Resets in 3h')

  // 사이드바 사용량 창에도 같은 낱말이 선다
  await page.getByTestId('sidebar-usage-trigger').click()
  const dialog = page.getByTestId('usage-popover')
  await expect(dialog).toBeVisible()
  await expect(dialog.getByTestId('usage-popover-row-claude')).toContainText('Plan inactive')
  await expect(dialog.getByTestId('usage-popover-row-claude:work')).toContainText('34% used')
  await expect(dialog.getByTestId('usage-popover-row-codex')).toContainText('Access refused')
  await expect(dialog.getByTestId('usage-popover-row-kimi')).toContainText('Limit reached')
})
