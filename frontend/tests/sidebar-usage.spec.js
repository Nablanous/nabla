// 레일의 사용률(ux08-sidebar-usage · app-frame · D576) — 어느 탭에서나 레일 아래에 줄이 있는 계정 전부의 used % 평균을 고리로 보이고, 그 고리를 누르면 사용량 창이 열린다.
// 고리 위의 작은 화살표가 계정마다의 고리 줄(`usage-strip`)을 여닫는다(처음은 접힘). 계정마다의 퍼센트는 툴팁 둘째 줄 · 펼친 줄 · 창에, 막대 · 리셋까지 남은 시간과 모델 · 에이전트마다의 토큰은 창에 있다.
// 창(D724)은 가운데 서는 880px 대화상자다: 머리(제목 · 값의 나이 · 새로 고침 · Usage details · 닫기)는 서 있고 몸통만 스크롤하며, 차례는 계정 · 모델 · 에이전트다.
// 마지막 읽기 뒤에 리셋된 한도는 옛 퍼센트로 남지 않는다 - 읽기가 실패하는 동안 시계가 리셋을 지나면 고리는 비고 창은 `--` 와 마지막 읽기의 나이를 보인다.
//
// `/api/usage*` 는 전부 스텁한다 — 실제 프로바이더(Claude OAuth · agy · kimi)를 부르지 않고, 스냅샷의 숫자는 이 파일에서 지어낸
// 값이다(AA 같은 실측값이 아니다). 리셋 시각은 `Date.now()` 에서 계산해 `3d 4h` 같은 글을 결정적으로 만든다(30초 여유).
// 요청 URL 을 전부 기록해 "레일의 자동 읽기는 서버 캐시만(`cached=1`)이고 `refresh=1` 은 사용자가 누를 때만" 과 "창을 열면 모델 요약만 새로 읽는다" 를 잰다.
// 창의 그림(밝은 판 · 어두운 판)은 `testInfo.attach` 로 남기고, `NABLA_USAGE_SCREENSHOTS=<폴더>` 를 주면 그 폴더에도 쓴다(레포에는 쓰지 않는다).
import { test, expect } from './nablaTest.js'
import { mkdirSync, writeFileSync } from 'node:fs'
import { accountItem, expectRosterLoaded, openAccountMenu, rail, railItem, signedIn } from './frame.js'

// 헤드리스 Chromium 은 기본 인자 `--hide-scrollbars` 로 스크롤바를 그리지 않는다 - 이 파일의 그림(창의 몸통 · 여섯을 넘는 계정 줄의 얇은 길)이 사람이 보는 그대로이게
// 그 인자를 빼고 띄운다. 이 앱의 스크롤바는 모두 `::-webkit-scrollbar` 로 꾸민 것이라 그 인자가 있어도 자리는 같이 잡힌다 - 재는 값은 어느 쪽이든 같다.
// 띄우는 인자는 묶음(describe) 안에서 바꿀 수 없어(새 워커가 필요하다) 파일 머리에 둔다
test.use({ launchOptions: { ignoreDefaultArgs: ['--hide-scrollbars'] } })

const MIN = 60_000
const HOUR = 60 * MIN
const DAY = 24 * HOUR
const at = (ms) => new Date(Date.now() + ms).toISOString()
const win = (label, percent, resetsInMs, extra = {}) => ({
  id: label.toLowerCase().replace(/\W+/g, '_'), label, percent, resets_at: at(resetsInMs), ...extra,
})

const unknown = () => ({ calls: 0, tokens_total: null, measured_tokens: 0, estimated_tokens: 0,
  measured_calls: 0, estimated_calls: 0, unknown_calls: 0, cost_usd: null, seconds: 0 })

/** 응답 한 벌 — `providers` 는 프로바이더 id → 값, `linked` 는 로스터에 연결된(`agents[].provider_id`) 프로바이더 id 들. */
function snapshot(providers, linked = Object.keys(providers)) {
  return {
    as_of: new Date().toISOString(),
    providers,
    local: { by_model: {}, by_agent: {}, days: [] },
    agents: linked.map((id) => ({
      id: `agent-${id}`, name: id, runtime: 'cli', model_id: id, provider_id: id,
      quota: { known: false, fresh: false, remaining_percent: null, windows: [] },
      local: { today: unknown(), total: unknown() },
    })),
  }
}

const PERIOD_DAYS = { today: 1, '7d': 7, '30d': 30, '90d': 90 }
/** 모델 요약(`/api/usage/summary`) 한 벌 — 하루에 1M 토큰을 모델 셋이 6 : 3 : 1 로 쓴다. 비용은 종량 모델(`openai/gpt-6-luna`)만 안다. 에이전트의 몫은 `agentsSnapshot` 의 것이다. */
function modelSummary(period) {
  const n = PERIOD_DAYS[period]
  const model = (id, tokens, turns, over) => ({ id, name: id, kind: 'model', tokens: tokens * n, turns: turns * n, cost_usd: null, cost_reason: 'subscription', ...over })
  const spent = (id, tokens, turns, over) => ({ ...model(id, tokens, turns), kind: 'agent', tokens: tokens && tokens * n, ...over })
  return {
    as_of: at(0), period: { id: period }, engine: { reporting: true, configured: true },
    totals: { tokens: 1_000_000 * n, turns: 40 * n, cost_usd: 1.5, cost_reason: 'partial' },
    breakdown: { agent: [
      spent('basic:codex', 90_000, 30, { kind: 'chat', agent_id: 'codex-main' }), spent('claude-main', 12_000, 4), spent('codex-main', 10_000, 2),
      spent('hermes-main', 900, 5, { unknown_token_turns: n }), spent('claude-session', null, 1, { unknown_token_turns: n }),
    ], team: [], project: [], model: [
      model('claude-opus-5-5', 600_000, 30), model('gpt-6-codex', 300_000, 9), model('openai/gpt-6-luna', 100_000, 1, { cost_usd: 1.5, cost_reason: null }),
    ] },
    days: Array.from({ length: n }, (_, i) => ({ date: at((i + 1 - n) * DAY).slice(0, 10), tokens: 1_000_000, turns: 40 })),
  }
}

/** 요청 URL 을 기록하며 `body()` 를 돌려주는 스텁. `body` 가 함수면 그때그때 부른다. 모델 요약은 고른 기간의 `modelSummary` 다. */
async function stub(page, body, urls = []) {
  await page.route('**/api/usage/summary*', (route) => route.fulfill({ json: modelSummary(new URL(route.request().url()).searchParams.get('period')) }))
  await page.route('**/api/usage*', (route) => {
    urls.push(route.request().url())
    const b = typeof body === 'function' ? body(route) : body
    if (b === undefined) return undefined   // 함수가 직접 route 를 처리했다
    return route.fulfill({ json: b })
  })
  return urls
}

const trigger = (page) => page.getByTestId('sidebar-usage-trigger')
const ring = (page) => page.getByTestId('usage-ring')
const usageWindow = (page) => page.getByTestId('usage-popover')
const row = (page, id) => page.getByTestId(`usage-popover-row-${id}`)
/** 계정 칸 오른쪽 위의 큰 퍼센트 - 지금 가장 빡빡한 한도다 */
const used = (page, id, percent) => page.getByTestId(`usage-popover-percent-${id}`).filter({ hasText: new RegExp(`^${percent}%$`) })
const agent = (page, id) => page.getByTestId(`usage-agent-row-${id}`)
const tokens = (page, id) => page.getByTestId(`usage-agent-tokens-${id}`)
const tip = (page) => page.getByTestId('rail-tooltip')
/** 읽은 값이 고리 · 이름에 반영됐다 - 이름(`aria-label`)이 계정마다의 퍼센트를 싣는다 */
const loaded = (page, text) => expect(trigger(page)).toHaveAttribute('aria-label', typeof text === 'string' ? new RegExp(text) : text)

const standard = () => snapshot({
  claude: { status: 'ok', plan: 'max', windows: [win('Session (5h)', 3, 2 * HOUR + 30_000), win('Weekly (all)', 34, 3 * DAY + 4 * HOUR + 30_000)] },
  codex: { status: 'ok', plan: 'pro', windows: [win('Weekly', 13, 6 * DAY + 7 * HOUR + 30_000)] },
  kimi: { status: 'ok', windows: [], account: { status: 'ok', windows: [win('Weekly', 71, 30 * HOUR + 30_000)] } },
  grok: { status: 'ok', windows: [] },
})

function collectErrors(page) {
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  return errors
}

/** 사용량 창을 연다 - 고리를 누르고 보일 때까지 기다린다 */
async function openWindow(page) {
  await trigger(page).click()
  await expect(usageWindow(page)).toBeVisible()
  return usageWindow(page)
}

test('the ring shows the average of every account with a reading; each account with its percent and reset countdown is in the tooltip and the window', async ({ page }) => {
  const errors = collectErrors(page)
  await stub(page, standard())
  await page.goto('/')
  await loaded(page, /^Subscription usage: 39% used on average, Kimi 71% used, Claude 34% used, Codex 13% used$/)
  // 고리의 호는 줄이 있는 계정 셋(kimi 71 · claude 34 · codex 13)의 평균이고 가운데에는 글이 없다(D712). 평균 39 는 경고 문턱(70) 아래라 평소 단계다 - 가장 높은 계정이 71 이어도 그렇다
  await expect(ring(page)).toHaveAttribute('data-percent', '39')
  await expect(ring(page).locator('text')).toHaveCount(0)
  expect(((await ring(page).textContent()) || '').trim()).toBe('')
  await expect(ring(page)).toHaveAttribute('data-tone', 'normal')
  await expect(ring(page).locator('circle').nth(1)).toHaveClass(/text-ink/)             // 무채색 호(D712)
  await expect(ring(page).locator('circle').first()).toHaveClass(/text-line2/)
  // 툴팁 둘째 줄은 고리 숫자의 뜻(`Average 39%`)이 먼저이고 계정마다의 퍼센트가 최악순으로 이어진다 - 로스터에 연결된 프로바이더 중 퍼센트가 있는 것만(grok 은 계정 한도가 없어 줄이 아니다)
  await trigger(page).hover()
  await expect(tip(page)).toContainText('Subscription usage')
  await expect(tip(page)).toContainText('Average 39% · Kimi 71% · Claude 34% · Codex 13%')
  await expect(tip(page)).not.toContainText('Grok')
  // 퍼센트와 리셋 카운트다운은 창의 계정마다 - claude 는 창이 둘이고, kimi 의 창은 `account.windows` 에 있다
  await openWindow(page)
  await expect(row(page, 'claude')).toContainText('34% used')
  await expect(row(page, 'claude')).toContainText('Resets in 3d 4h')
  await expect(row(page, 'codex')).toContainText('13% used')
  await expect(row(page, 'codex')).toContainText('Resets in 6d 7h')
  await expect(row(page, 'kimi')).toContainText('71% used')
  await expect(row(page, 'kimi')).toContainText('Resets in 1d 6h')
  expect(errors).toEqual([])
})

// 고리의 호 - 퍼센트에서 정해진다(lib/railStatus.js 의 `ringArc`): 0 은 호 없음, 1 은 2px 눈금, 34 는 비례, 99 는 닫히지 않는 틈, 100 은 대시 없는 닫힌 원. 가운데에는 숫자가 없다(D712).
test('the ring arc follows the percent: none at 0, a tick at 1, a gap at 99 and a closed circle at 100', async ({ page }) => {
  let percent = 0
  await stub(page, () => snapshot({ claude: { status: 'ok', windows: [win('Weekly (all)', percent, DAY)] } }))
  const C = 2 * Math.PI * 11
  const arc = (p) => ring(p).locator('circle').nth(1)
  const seen = []
  for (const [value, expectation] of [[0, 'none'], [1, 'tick'], [34, 'part'], [99, 'gap'], [100, 'closed']]) {
    percent = value
    await page.goto('/')
    await loaded(page, new RegExp(`Claude ${value}% used$`))
    await expect(ring(page)).toHaveAttribute('data-percent', String(value))
    const circles = await ring(page).locator('circle').count()
    if (expectation === 'none') { expect(circles).toBe(1); continue }
    expect(circles).toBe(2)
    const dash = await arc(page).getAttribute('stroke-dasharray')
    if (expectation === 'closed') { expect(dash).toBeNull(); seen.push('closed'); continue }
    const [length, rest] = dash.split(' ').map(Number)
    expect(rest).toBeCloseTo(C, 1)
    if (expectation === 'tick') expect(length).toBeCloseTo(2, 1)
    if (expectation === 'part') expect(length).toBeCloseTo(0.34 * C, 1)
    if (expectation === 'gap') expect(length).toBeCloseTo(C - 2, 1)
    seen.push(expectation)
  }
  expect(seen).toEqual(['tick', 'part', 'gap', 'closed'])
  const size = await ring(page).boundingBox()
  expect([Math.round(size.width), Math.round(size.height)]).toEqual([26, 26])
  await expect(ring(page).locator('text')).toHaveCount(0)                           // 100 에서도 가운데는 비어 있다
})

test('more than four providers collapse into a +N tail in the tooltip and the rest live in the window', async ({ page }) => {
  const providers = {
    claude: { status: 'ok', windows: [win('Weekly (all)', 40, DAY)] },
    codex: { status: 'ok', windows: [win('Weekly', 30, DAY)] },
    kimi: { status: 'ok', windows: [], account: { status: 'ok', windows: [win('Weekly', 20, DAY)] } },
    antigravity: { status: 'ok', windows: [win('Gemini · weekly', 10, DAY)] },
    mystery: { status: 'ok', windows: [win('Weekly', 5, DAY)] },
  }
  await stub(page, snapshot(providers))
  await page.goto('/')
  await loaded(page, /Mystery 5% used$/)
  await trigger(page).hover()
  await expect(tip(page)).toContainText('Average 21% · Claude 40% · Codex 30% · Kimi 20% · Antigravity 10% · +1 more')    // 평균은 다섯 전부의 몫이고, 줄은 최대 넷이며 나머지는 `+N more`
  await expect(tip(page)).not.toContainText('Mystery')
  await openWindow(page)
  await expect(page.locator('[data-testid^="usage-popover-row-"]')).toHaveCount(5)
  await expect(row(page, 'mystery')).toContainText('Mystery')
})

test('an unknown quota is no line and a real zero is a 0', async ({ page }) => {
  await stub(page, snapshot({
    claude: { status: 'ok', windows: [win('Weekly (all)', 0, 3 * DAY)] },
    grok: { status: 'ok', windows: [] },
    codex: { status: 'no_data', windows: [], as_of: null },
  }))
  await page.goto('/')
  await loaded(page, /^Subscription usage: Claude 0% used$/)       // 실제 0 은 0% - 모르는 것(grok · codex)은 줄이 아니다
  await expect(ring(page)).toHaveAttribute('data-percent', '0')
  await expect(ring(page)).toHaveAttribute('data-tone', 'normal')
  expect(await ring(page).locator('circle').count()).toBe(1)        // 0 은 호를 그리지 않는다 - 트랙만 남는다
  await trigger(page).hover()
  await expect(tip(page)).toContainText('Claude 0%')
  await expect(tip(page)).not.toContainText('Average')                     // 줄이 하나면 평균이라 부를 것이 없다
  await expect(tip(page)).not.toContainText('Grok')
  await expect(tip(page)).not.toContainText('Codex')
  await openWindow(page)
  await expect(row(page, 'grok')).toContainText('No account quota')
  await expect(row(page, 'grok')).not.toContainText('%')
  await expect(row(page, 'codex')).toContainText('No usage data yet')
  await expect(row(page, 'claude')).toContainText('0%')
})

test('with nothing to show the ring is an empty track, the description says why and the window gives the reason', async ({ page }) => {
  await stub(page, snapshot({ claude: { status: 'no_data', windows: [], as_of: null } }))
  await page.goto('/')
  await expect(trigger(page)).toHaveAccessibleDescription('No usage data yet')      // 읽기가 끝나 사유가 정해졌다
  await expect(ring(page)).toHaveAttribute('data-tone', 'empty')
  await expect(ring(page)).toHaveAttribute('data-percent', '')
  await expect(ring(page).locator('text')).toHaveCount(0)
  await expect(trigger(page)).toHaveAttribute('aria-label', 'Subscription usage: no usage data yet')
  expect(await ring(page).locator('circle').count()).toBe(1)        // 빈 고리 - 트랙만
  await trigger(page).hover()
  await expect(tip(page)).toContainText('No usage data yet')
  await openWindow(page)
  await expect(usageWindow(page)).toContainText('No usage data yet')
})

test('bars and numbers use the severity, falling back to 70 and 90 when the window has none; the ring is their average', async ({ page }) => {
  await stub(page, snapshot({
    claude: { status: 'ok', windows: [win('Weekly (all)', 10, DAY)] },                                  // severity 없음, 10 -> acc
    codex: { status: 'ok', windows: [win('Weekly', 75, DAY)] },                                          // severity 없음, 75 -> warn
    antigravity: { status: 'ok', windows: [win('Gemini · weekly', 95, DAY)] },                           // severity 없음, 95 -> err
    kimi: { status: 'ok', windows: [], account: { status: 'ok', windows: [win('Weekly', 20, DAY, { severity: 'critical' })] } },   // 서버 값이 우선
  }))
  await page.goto('/')
  await loaded(page, /^Subscription usage: 50% used on average, Antigravity 95% used/)
  // 고리는 넷의 평균(10 · 75 · 95 · 20 -> 50)이다. 95 가 있어도 위험이 아닌 계정이 있으니 빨갛지 않고 평균이 문턱 아래라 평소 단계 - 무채색 호다
  await expect(ring(page)).toHaveAttribute('data-percent', '50')
  await expect(ring(page)).toHaveAttribute('data-tone', 'normal')
  await expect(ring(page).locator('circle').nth(1)).toHaveClass(/text-ink/)
  await openWindow(page)
  const fill = (id) => row(page, id).getByTestId('usage-bar-fill')
  await expect(fill('claude')).toHaveClass(/bg-mut/)
  await expect(fill('codex')).toHaveClass(/bg-mut/)
  await expect(fill('antigravity')).toHaveClass(/bg-err/)
  await expect(fill('kimi')).toHaveClass(/bg-err/)
  // 빨강은 위험뿐이다(D723)
  await expect(used(page, 'codex', 75)).toHaveClass(/text-ink/)
  await expect(used(page, 'antigravity', 95)).toHaveClass(/text-err/)
})

test('the ring opens the usage window: a header with Refresh, Usage details and Close, then accounts and models with the age of their data, and agents', async ({ page }) => {
  const errors = collectErrors(page)
  const measured = standard()
  for (const provider of Object.values(measured.providers)) provider.cache_age_seconds = 900
  await stub(page, measured)
  await page.goto('/')
  await loaded(page, /Claude 34% used/)
  await expect(trigger(page)).toHaveAttribute('aria-expanded', 'false')
  await trigger(page).click()
  await expect(trigger(page)).toHaveAttribute('aria-expanded', 'true')
  await expect(trigger(page)).toHaveAttribute('aria-controls', 'usage-popover')
  await expect(page.locator('#usage-popover')).toHaveAttribute('role', 'dialog')
  const pop = page.getByRole('dialog', { name: 'Usage', exact: true })
  await expect(pop.getByRole('heading', { name: 'Usage', exact: true })).toBeVisible()
  await expect(pop.getByTestId('usage-accounts-section').getByText(/^Updated/)).toHaveText('Updated 15m ago')       // 한도는 서버가 잰 때다
  await expect(pop.getByTestId('usage-models').getByText(/^Updated/)).toHaveText('Updated just now')               // 모델은 창이 열리며 읽었다
  for (const name of ['Refresh usage', 'Usage details', 'Close']) await expect(pop.getByRole('button', { name, exact: true })).toBeVisible()
  expect(await pop.getByRole('heading', { level: 3 }).allTextContents()).toEqual(['Accounts', 'Models', 'Agents'])
  expect(errors).toEqual([])
})

test('the Models section lists each model of the chosen period with its share, tokens, turns and the cost that is known', async ({ page }) => {
  const errors = collectErrors(page)
  await stub(page, standard())
  await page.goto('/')
  await loaded(page, /Claude 34% used/)
  await openWindow(page)
  const models = page.getByTestId('usage-models')
  const cells = (id) => page.getByTestId(`usage-model-${id}`).getByRole('cell')
  await expect(models).toContainText('7M tokens')                                     // 처음은 7일의 합이다
  await expect(models).toContainText('280 turns · $1.50')
  await expect(page.getByTestId('usage-models-days').locator('> span')).toHaveCount(7)
  // 이름 · 몫 · 토큰 · 턴 · 비용 - 구독 턴의 비용은 모르는 값이라 0 이 아니라 `—` 이고 까닭은 툴팁이다
  await expect(cells('claude-opus-5-5').nth(1).getByRole('img')).toHaveAttribute('aria-label', '60%')
  await expect(cells('claude-opus-5-5').nth(2)).toHaveText('4.2M')
  await expect(cells('claude-opus-5-5').nth(3)).toHaveText('210')
  await expect(cells('claude-opus-5-5').nth(4)).toHaveText('—')
  await expect(cells('claude-opus-5-5').nth(4)).toHaveAttribute('title', 'Subscription turns show tokens only.')
  await expect(cells('openai/gpt-6-luna').nth(4)).toHaveText('$1.50')
  await page.getByTestId('usage-models-period').getByText('Today', { exact: true }).click()
  await expect(cells('claude-opus-5-5').nth(2)).toHaveText('600k')
  await expect(page.getByTestId('usage-models-days')).toHaveCount(0)
  expect(errors).toEqual([])
})

test('a failing model summary leaves the accounts readable, Retry reads it again, and a failed refresh keeps the last values', async ({ page }) => {
  let fail = true
  await stub(page, standard())
  await page.route('**/api/usage/summary*', (route) => (fail ? route.fulfill({ status: 500, json: { detail: 'Summary failed' } }) : route.fallback()))
  await page.goto('/')
  await loaded(page, /Claude 34% used/)
  await openWindow(page)
  await expect(page.getByTestId('usage-models')).toContainText("Couldn't load model usage")
  await expect(row(page, 'claude')).toContainText('34% used')
  fail = false
  await page.getByTestId('usage-models').getByRole('button', { name: 'Retry' }).click()
  await expect(page.getByTestId('usage-models-table')).toBeVisible()
  await expect(page.getByTestId('usage-models')).not.toContainText("Couldn't load model usage")
  fail = true
  await page.getByTestId('usage-refresh').click()
  await expect(page.getByTestId('usage-models')).toContainText("Couldn't load model usage")
  await expect(page.getByTestId('usage-models-table')).toBeVisible()
})

test('the window lists every account worst first with per-window bars and Usage details opens the Usage tab', async ({ page }) => {
  const errors = collectErrors(page)
  await stub(page, standard())
  await page.goto('/')
  await loaded(page, /Claude 34% used/)
  const pop = await openWindow(page)
  await expect(pop.getByRole('heading', { name: 'Accounts', exact: true })).toBeVisible()
  // 최악순: kimi 71, claude 34, codex 13, 그다음 값 없는 grok
  const rows = page.locator('[data-testid^="usage-popover-row-"]')
  await expect(rows).toHaveCount(4)
  expect(await rows.evaluateAll((els) => els.map((e) => e.getAttribute('data-testid')))).toEqual([
    'usage-popover-row-kimi', 'usage-popover-row-claude', 'usage-popover-row-codex', 'usage-popover-row-grok'])
  const claude = page.getByTestId('usage-popover-row-claude')
  await expect(claude).toContainText('Claude')
  await expect(claude).toContainText('max')
  await expect(claude).toContainText('Session (5h)')
  await expect(claude).toContainText('Weekly (all)')
  await expect(claude).toContainText('Resets in 3d 4h')
  await expect(claude.getByTestId('usage-bar-fill')).toHaveCount(2)
  // 한 줄이 칸 안에 든다 - 이름 · 막대 · 퍼센트 · 리셋 글이 잘리지 않는다
  const list = page.getByTestId('usage-popover-list')
  expect(await list.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
  await page.getByTestId('usage-details').click()
  await expect(pop).toHaveCount(0)
  await expect(page.getByRole('heading', { name: 'Usage', exact: true })).toBeVisible()   // 기존 Usage 탭
  expect(errors).toEqual([])
})

// Agents 칸 - 한도는 응답의 `agents[]`(Agent Hub 카드와 같은 규칙: 그 계정 · 모델에 걸리는 창 중 지금 쓸 수 있는 버킷의 used %)이고, 토큰은 모델 요약의 에이전트 갈래다
function agentsSnapshot() {
  const base = standard()
  base.agents = [
    { id: 'idle-api', name: 'DeepSeek helper', runtime: 'api', model_id: 'deepseek-api', provider_id: null, quota: { known: false, fresh: false, windows: [] } },
    { id: 'claude-main', name: 'Claude Code', runtime: 'cli', model_id: 'claude-code', provider_id: 'claude', email: 'ada@example.com',
      quota: { known: true, fresh: true, remaining_percent: 66, windows: [win('Weekly (all)', 34, 3 * DAY + 4 * HOUR + 30_000)] } },
    { id: 'codex-main', name: 'Codex', runtime: 'cli', model_id: 'codex', provider_id: 'codex',
      quota: { known: true, fresh: false, remaining_percent: 87, windows: [win('Weekly', 13, 6 * DAY)] } },
    { id: 'claude-session', name: 'Claude session', runtime: 'cli', model_id: 'claude-code', provider_id: 'claude',
      quota: { known: true, fresh: true, remaining_percent: 0, windows: [win('Session (5h)', 100, 2 * HOUR + 30_000)] } },
    { id: 'del', name: 'Del', runtime: 'platform', model_id: null, provider_id: null, quota: { known: false, fresh: false, windows: [] } },
    { id: 'hermes-main', name: 'Hermes', runtime: 'cli', model_id: 'hermes', provider_id: null, quota: { known: false, fresh: false, windows: [] } },
  ]
  return base
}

test('the Agents section shows each agent with its limit and what it used in the chosen period, in Chat too, busiest first', async ({ page }) => {
  const errors = collectErrors(page)
  await stub(page, agentsSnapshot())
  await page.goto('/')
  await loaded(page, /Claude 34% used/)
  const pop = await openWindow(page)
  await expect(pop.getByRole('heading', { name: 'Agents', exact: true })).toBeVisible()
  await expect(page.getByTestId('usage-agents-period')).toHaveText('7 days')
  // Codex 는 실행보다 Chat 에서 더 썼다 - 그 계정의 Chat 줄이 이 에이전트의 것이다
  await expect(tokens(page, 'codex-main')).toHaveText('700k tokens')
  await expect(tokens(page, 'claude-main')).toHaveText('84k tokens')
  await expect(tokens(page, 'claude-main')).toHaveAttribute('title', '84,000 tokens')
  await expect(tokens(page, 'hermes-main')).toHaveAttribute('title', '6,300 tokens. 7 turns reported no tokens.')
  await expect(tokens(page, 'claude-session')).toHaveText('7 turns')                 // 토큰을 모르면 줄이 턴 수를 말한다
  await expect(tokens(page, 'del')).toHaveText('Not used')
  const rows = page.locator('[data-testid^="usage-agent-row-"]')
  expect(await rows.evaluateAll((els) => els.map((e) => e.getAttribute('data-testid').slice('usage-agent-row-'.length)))).toEqual([
    'codex-main', 'claude-main', 'hermes-main', 'claude-session', 'idle-api', 'del'])
  await expect(agent(page, 'claude-main')).toContainText('Claude Code')
  await expect(page.getByTestId('usage-agent-limit-claude-main')).toHaveText('34% used')
  await expect(page.getByTestId('usage-agent-limit-claude-main')).toHaveAttribute('title', /Weekly \(all\) · 34% used · resets in 3d 4h/)
  await expect(agent(page, 'del').locator('[data-mark="del"]')).toHaveCount(1)       // Del 은 플랫폼 마크다
  await expect(agent(page, 'del')).not.toContainText('%')                            // 쿼터를 모르면 한도 글이 없다
  // 묵은 쿼터는 값은 그대로 두고 dim 이다
  await expect(agent(page, 'codex-main')).toContainText('13% used')
  await expect(page.getByTestId('usage-agent-limit-codex-main')).toHaveClass(/text-dim/)
  // 다 찬 한도는 100% 에 빨강, 다시 쓸 수 있는 때는 툴팁이 말한다
  await expect(page.getByTestId('usage-agent-limit-claude-session')).toHaveText('100% used')
  await expect(page.getByTestId('usage-agent-limit-claude-session')).toHaveClass(/text-err/)
  await expect(page.getByTestId('usage-agent-limit-claude-session')).toHaveAttribute('title', /used up — usable again in 2h/)
  await page.getByTestId('usage-models-period').getByText('Today', { exact: true }).click()
  await expect(page.getByTestId('usage-agents-period')).toHaveText('Today')
  await expect(tokens(page, 'codex-main')).toHaveText('100k tokens')
  expect(errors).toEqual([])
})

test('Escape, a press outside and Close each close the usage window and give the focus back to the ring', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  await stub(page, standard())
  await page.goto('/')
  await loaded(page, /Claude 34% used/)
  const close = {
    escape: () => page.keyboard.press('Escape'),
    outside: () => page.mouse.click(1240, 400),
    button: () => usageWindow(page).getByRole('button', { name: 'Close', exact: true }).click(),
  }
  for (const [way, act] of Object.entries(close)) {
    await openWindow(page)
    await act()
    await expect(usageWindow(page), way).toHaveCount(0)
    await expect(trigger(page), way).toBeFocused()
  }
})

test('the keyboard reaches the header buttons and the scrolling body, and Tab stays inside the window', async ({ page }) => {
  await stub(page, standard())
  await page.goto('/')
  await loaded(page, /Claude 34% used/)
  await trigger(page).focus()
  await page.keyboard.press('Enter')
  const pop = usageWindow(page)
  await expect(pop).toBeFocused()                                                   // 첫 포커스는 단추가 아니라 창이다 - 첫 Enter 가 새로 고침을 걸지 않는다
  const stops = [page.getByTestId('usage-refresh'), page.getByTestId('usage-details'), pop.getByRole('button', { name: 'Close', exact: true }),
    page.getByRole('region', { name: 'Usage by account, model and agent' })]        // 몸통은 키보드로 굴릴 수 있다
  for (const stop of stops) {
    await page.keyboard.press('Tab')
    await expect(stop).toBeFocused()
  }
  await stops[0].focus()
  await page.keyboard.press('Shift+Tab')                                            // 첫 요소에서 거꾸로 - 레일로 새지 않고 마지막 요소로 돈다
  expect(await pop.evaluate((el) => el.contains(document.activeElement))).toBe(true)
  await page.keyboard.press('Tab')
  await expect(stops[0]).toBeFocused()
})

test('the window shows used percentages across a reload', async ({ page }) => {
  await stub(page, standard())
  await page.goto('/')
  for (let visit = 0; visit < 2; visit++) {
    await loaded(page, /Claude 34% used/)
    await expect(ring(page)).toHaveAttribute('data-percent', '39')
    await openWindow(page)
    await expect(row(page, 'claude')).toContainText('34% used')
    await expect(row(page, 'claude').getByTestId('usage-bar-fill').nth(1)).toHaveAttribute('style', /width: 34%/)     // 둘째 창(Weekly)의 막대
    await expect(usageWindow(page).getByRole('button', { name: 'Left', exact: true })).toHaveCount(0)
    await expect(usageWindow(page).getByRole('button', { name: 'Used', exact: true })).toHaveCount(0)
    if (visit === 0) await page.reload()
  }
})

test('a blocked storage does not break the rail', async ({ page }) => {
  const errors = collectErrors(page)
  await page.addInitScript(() => {
    Object.defineProperty(window, 'localStorage', { get() { throw new Error('blocked') } })
  })
  await stub(page, standard())
  await page.goto('/')
  await loaded(page, /Claude 34% used/)
  await expect(ring(page)).toHaveAttribute('data-percent', '39')
  await openWindow(page)
  await expect(row(page, 'claude')).toContainText('34% used')
  expect(errors).toEqual([])
})

test('automatic reads carry cached=1 and never refresh=1; opening the window reads the limits from memory; only Refresh sends refresh=1', async ({ page }) => {
  const urls = await stub(page, agentsSnapshot(), [])
  // 창이 읽는 두 저장소 - 사용량(`/api/usage`)과 로스터 목록(`/api/registry/roster` · `models` · `profiles`). 에이전트마다의 상태(`roster/<id>/status`)는
  // Chat 이 로스터를 읽은 뒤에 부르는 것이라 창과 상관없이 시작 직후에 몰려 나온다 - 세지 않는다
  const reads = []
  page.on('request', (r) => { if (/^\/api\/(usage$|registry\/(roster|models|profiles)$)/.test(new URL(r.url()).pathname)) reads.push(r.url()) })
  await page.goto('/')
  await expectRosterLoaded(page)
  await loaded(page, /Claude 34% used/)
  expect(urls.length).toBeGreaterThan(0)
  for (const u of urls) {
    expect(u, u).toContain('cached=1')
    expect(u, u).not.toContain('refresh=1')
  }
  // 창을 열어도(계정 · 에이전트 · 얼굴을 그려도) 사용량 · 로스터 읽기가 늘지 않는다 - 이미 든 응답과 로스터를 그린다
  const before = reads.length
  await openWindow(page)
  await expect(tokens(page, 'claude-main')).toHaveText('84k tokens')
  await page.waitForTimeout(1000)
  expect(reads.slice(before)).toEqual([])
  await page.getByTestId('usage-refresh').click()
  await expect.poll(() => urls.some((u) => u.includes('refresh=1'))).toBe(true)
})

test('the model summary is read only while the window is open, and the spend gate is never asked', async ({ page }) => {
  const reads = []
  page.on('request', (r) => { const url = new URL(r.url()); if (/^\/api\/(usage\/summary|spend\/today)$/.test(url.pathname)) reads.push(url.pathname + url.search) })
  await stub(page, standard())
  await page.clock.install()
  await page.goto('/')
  await loaded(page, /Claude 34% used/)
  expect(reads).toEqual([])
  await openWindow(page)
  await expect(page.getByTestId('usage-models-table')).toBeVisible()
  expect([...new Set(reads)]).toEqual(['/api/usage/summary?period=7d'])
  await page.keyboard.press('Escape')
  await expect(usageWindow(page)).toHaveCount(0)
  const before = reads.length
  await page.clock.fastForward(3 * MIN)
  await page.waitForTimeout(300)
  expect(reads.length).toBe(before)
})

test('the Usage tab reads the full snapshot through the same store, while the rail keeps reading the cache', async ({ page }) => {
  const urls = await stub(page, standard(), [])
  await page.goto('/')
  await loaded(page, /Claude 34% used/)
  const before = urls.length
  expect(urls.every((u) => u.includes('cached=1'))).toBe(true)
  await openWindow(page)
  await page.getByTestId('usage-details').click()
  await expect(page.getByRole('heading', { name: 'Usage', exact: true })).toBeVisible()
  // 탭이 켜지면 전체 읽기(캐시 표시 없음) 하나가 떠나고, 서버의 TTL 캐시를 거치므로 프로바이더 호출은 늘지 않는다
  await expect.poll(() => urls.slice(before).filter((u) => !u.includes('cached=1') && !u.includes('refresh=1')).length).toBeGreaterThan(0)
  expect(urls.slice(before).some((u) => u.includes('refresh=1'))).toBe(false)
  await expect(page.getByText('Subscription limits')).toBeVisible()
  await loaded(page, /Claude 34% used/)                              // 레일은 그대로
})

test('polling stops while the page is hidden and resumes when it is visible again', async ({ page }) => {
  const urls = await stub(page, standard(), [])
  await page.clock.install()
  await page.goto('/')
  await expect.poll(() => urls.length).toBe(1)
  await page.clock.fastForward(61_000)
  await expect.poll(() => urls.length).toBe(2)             // 보이는 동안은 60초 주기
  const setHidden = (hidden) => page.evaluate((h) => {
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => (h ? 'hidden' : 'visible') })
    document.dispatchEvent(new Event('visibilitychange'))
  }, hidden)
  await setHidden(true)
  await page.clock.fastForward(130_000)
  await page.waitForTimeout(300)
  expect(urls.length).toBe(2)                              // 숨은 동안은 읽지 않는다
  await setHidden(false)
  await expect.poll(() => urls.length).toBe(3)             // 다시 보이면 낡았으므로 바로 읽는다
})

test('an array body, a 404, a 500 and a dropped connection never raise a page error', async ({ page }) => {
  const errors = collectErrors(page)
  let mode = 'array'
  await stub(page, (route) => {
    if (mode === 'array') return []
    if (mode === 'string') return 'text'
    if (mode === 'providers-array') return { providers: [] }
    if (mode === '404') { route.fulfill({ status: 404, body: 'nope' }); return undefined }
    if (mode === '500') { route.fulfill({ status: 500, body: 'boom' }); return undefined }
    route.abort()
    return undefined
  })
  for (const m of ['array', 'string', 'providers-array', '404', '500', 'abort']) {
    mode = m
    await page.goto('/')
    await expect(ring(page)).toHaveAttribute('data-tone', 'empty')
    await expect(ring(page)).toHaveAttribute('data-percent', '')
    await expect(trigger(page)).toHaveAttribute('aria-label', 'Subscription usage: no usage data yet')
    await expect(trigger(page)).toHaveAccessibleDescription(/Usage unavailable|No usage data yet/)
    await expect(page.getByTestId('usage-strip-toggle')).toHaveCount(0)            // 계정이 하나도 없으면 화살표도 없다
    await openWindow(page)
    await expect(page.getByTestId('usage-accounts-section')).toContainText(/Couldn't load limits|No usage data yet/)
    await page.keyboard.press('Escape')
  }
  expect(errors).toEqual([])
})

test('a failing read keeps the last value on screen', async ({ page }) => {
  const errors = collectErrors(page)
  let fail = false
  await stub(page, (route) => {
    if (!fail) return standard()
    route.fulfill({ status: 500, body: 'boom' })
    return undefined
  })
  await page.goto('/')
  await loaded(page, /Claude 34% used/)
  fail = true
  await openWindow(page)
  await page.getByTestId('usage-refresh').click()
  await expect(page.getByTestId('usage-refresh')).toBeEnabled()
  await loaded(page, /Claude 34% used/)
  await expect(row(page, 'claude')).toContainText('34% used')
  expect(errors).toEqual([])
})

test('a stale value is dimmed with its age in words and a rate-limited provider shows last_ok with the retry time', async ({ page }) => {
  await stub(page, snapshot({
    claude: { status: 'ok', cache_age_seconds: 900, windows: [win('Weekly (all)', 34, 3 * DAY + 4 * HOUR + 30_000)] },
    kimi: {
      status: 'error', failure_kind: 'rate-limited', retry_at: at(12 * MIN + 30_000), windows: [],
      last_ok: { windows: [win('Weekly', 71, 30 * HOUR + 30_000)], as_of: at(-12 * MIN), plan: 'Kimi Code' },
    },
  }))
  await page.goto('/')
  // 두 계정(claude 34 · kimi 71 - 마지막 성공값)이 다 묵었으므로 평균(53)이 dim 이다. 색만으로 말하지 않게 나이는 글로도 있다(이름에 없는 것만 설명에 둔다)
  await expect(ring(page)).toHaveAttribute('data-tone', 'stale')
  await expect(ring(page)).toHaveAttribute('data-percent', '53')
  await expect(ring(page).locator('circle').nth(1)).toHaveClass(/text-dim/)
  await expect(trigger(page)).toHaveAccessibleDescription(/Claude: Updated 15m ago/)
  await expect(trigger(page)).toHaveAccessibleDescription(/Kimi: Showing data from 12m ago/)
  await openWindow(page)
  const kimi = row(page, 'kimi')
  await expect(kimi).toContainText('71%')
  await expect(kimi.getByTestId('usage-popover-reason')).toHaveText('Next check in 12m12m ago')   // 까닭 하나와 값의 나이
  await expect(kimi.getByTitle('Showing data from 12m ago')).toHaveText('12m ago')
  await expect(kimi).toContainText('Kimi Code')
  await expect(used(page, 'claude', 34)).toHaveClass(/text-dim/)                        // 묵은 계정의 숫자도 dim
})

test('a signed-out provider says so in the window and is not in the ring or the name', async ({ page }) => {
  await stub(page, snapshot({
    claude: { status: 'no_auth', failure_kind: 'missing-credentials', windows: [] },
    codex: { status: 'ok', windows: [win('Weekly', 13, DAY)] },
  }))
  await page.goto('/')
  await loaded(page, /^Subscription usage: Codex 13% used$/)       // 로그인 안 된 claude 는 줄이 아니다
  await expect(ring(page)).toHaveAttribute('data-percent', '13')
  await openWindow(page)
  await expect(row(page, 'claude')).toContainText('Not connected')
})

test('the Account item is the only rail item for the account, Menu is gone, and opening the usage window closes the account menu', async ({ page }) => {
  await stub(page, standard())
  await signedIn(page)
  await page.goto('/')
  await loaded(page, /Claude 34% used/)
  await expect(railItem(page, 'Account')).toHaveCount(1)
  await expect(railItem(page, 'Menu')).toHaveCount(0)
  await expect(trigger(page)).toHaveAccessibleName(/^Subscription usage/)
  expect(await trigger(page).getAttribute('aria-label')).not.toMatch(/menu/i)
  const menu = await openAccountMenu(page)
  await expect(menu.getByRole('menu', { name: 'Account menu' })).toBeVisible()
  // 사용량 창을 열면 계정 메뉴가 닫힌다(한 번에 하나다) - 키보드로도 열린다
  await trigger(page).focus()
  await page.keyboard.press('Enter')
  await expect(usageWindow(page)).toBeVisible()
  await expect(menu).toHaveCount(0)
  await expect(trigger(page)).toHaveAttribute('aria-expanded', 'true')
  await expect(accountItem(page)).toHaveAttribute('aria-expanded', 'false')
})

test('the footer keeps its test id and holds the usage ring and the Account item; the Usage tab is reachable from the account menu', async ({ page }) => {
  await stub(page, standard())
  await signedIn(page)
  await page.goto('/')
  const footer = page.getByTestId('sidebar-footer')
  await expect(footer.getByTestId('sidebar-usage')).toBeVisible()
  await expect(footer.getByRole('button', { name: 'Account', exact: true })).toBeVisible()
  await (await openAccountMenu(page)).getByRole('menuitem', { name: 'Usage', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Usage', exact: true })).toBeVisible()
  await expect(page.getByTestId('sidebar-usage-trigger')).toBeVisible()      // 탭을 옮겨도 레일은 그대로
  await expect(accountItem(page)).toHaveAccessibleDescription('Usage is open')    // 열려 있는 보조 탭은 계정 항목이 말한다
})

// 계정 메뉴의 키보드 모델 - 열면 첫 줄, ↑↓ 순환, Home · End, Tab 은 묶음 밖의 Details 로 가고 그다음 Tab 이 경계라 닫는다. 고르면 닫고 가며 창(Settings)은 얼굴로 포커스를 돌려준다.
test('the account menu keeps its keyboard model; a choice closes it, marks the face without renaming it, and Settings returns the focus to the face', async ({ page }) => {
  await stub(page, standard())
  await signedIn(page)
  await page.goto('/')
  const face = accountItem(page)
  const menu = page.getByRole('menu', { name: 'Account menu' })
  const items = menu.getByRole('menuitem')
  await face.focus()
  await page.keyboard.press('Enter')
  await expect(items.nth(0)).toBeFocused()                              // 열면 첫 줄
  await expect(items.last()).toBeEnabled()                              // 로그인 상태를 읽는 동안 마지막 줄은 꺼져 있고 화살표가 건너뛴다
  const last = (await items.count()) - 1
  expect(last).toBeGreaterThanOrEqual(3)                                // Runs · Usage · Settings · Sign out (받을 판이 있으면 Update 가 더해진다)
  await page.keyboard.press('ArrowUp')
  await expect(items.nth(last)).toBeFocused()                           // 처음에서 ↑ 는 끝으로 돌아간다
  await page.keyboard.press('ArrowDown')
  await expect(items.nth(0)).toBeFocused()
  await page.keyboard.press('End')
  await expect(items.nth(last)).toBeFocused()
  await page.keyboard.press('Home')
  await expect(items.nth(0)).toBeFocused()
  await page.keyboard.press('Tab')                                      // 줄은 Tab 순서 밖이고 묶음 밖에 닿을 것이 없다(D746 - 접힌 Details 는 걷었다) - 경계라 닫고 포커스는 얼굴로
  await expect(menu).toHaveCount(0)
  await expect(face).toBeFocused()
  // 고르면 닫고 간다 - 열려 있는 보조 탭은 칸의 알약 · 설명이 말하고 이름은 그대로이며, 계정 항목은 페이지가 아니라 aria-current 가 없다
  await face.click()
  await menu.getByRole('menuitem', { name: 'Runs', exact: true }).click()
  await expect(menu).toHaveCount(0)
  await expect(face).toHaveAccessibleName('Account')
  await expect(face).toHaveAccessibleDescription('Runs is open')
  await expect(face).not.toHaveAttribute('aria-current', /.+/)
  await expect(face).toBeFocused()
  // Settings 는 창이다 - 팝오버를 닫고 얼굴에 포커스를 준 뒤 열어서, 창을 닫으면 얼굴로 돌아온다
  await face.click()
  await menu.getByRole('menuitem', { name: 'Settings', exact: true }).click()
  const settings = page.getByRole('dialog', { name: 'Settings' })
  await expect(settings).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(settings).toHaveCount(0)
  await expect(face).toBeFocused()
})

// ── 계정 줄(D576) - 고리 위의 작은 화살표가 계정마다의 고리(가운데 서비스 로고)를 세로로 펼친다 ──────────────────────────────────

const stripToggle = (page) => page.getByTestId('usage-strip-toggle')
const strip = (page) => page.getByTestId('usage-strip')
const cell = (page, id) => page.getByTestId(`usage-strip-${id}`)
const cellRing = (page, id) => cell(page, id).getByTestId('usage-account-ring')
const cellIds = (page) => strip(page).locator('[data-testid^="usage-strip-"]').evaluateAll((els) => els.map((e) => e.getAttribute('data-testid')))

test('the account strip starts folded, opens to one cell per account in vendor order with each account\'s own tone, and folds again', async ({ page }) => {
  const errors = collectErrors(page)
  await stub(page, standard())
  await page.goto('/')
  await loaded(page, /Claude 34% used/)
  const toggle = stripToggle(page)
  await expect(toggle).toHaveAccessibleName('Show subscription accounts')
  await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  await expect(strip(page)).toHaveCount(0)                                           // 처음은 접혀 있다
  await toggle.click()
  await expect(toggle).toHaveAccessibleName('Hide subscription accounts')
  await expect(toggle).toHaveAttribute('aria-expanded', 'true')
  await expect(strip(page)).toHaveAccessibleName('Subscription accounts')
  // 칸의 자리는 사용량이 바뀌어도 움직이지 않는다 - 최악순(kimi · claude · codex · grok)이 아니라 벤더 차례다
  expect(await cellIds(page)).toEqual(['usage-strip-claude', 'usage-strip-codex', 'usage-strip-kimi', 'usage-strip-grok'])
  // 칸의 이름은 계정 이름 · 사용량 · 리셋까지 남은 시간이다(D703 - 쟁반에 글자가 없으니 리셋은 이름과 툴팁이 말한다)
  await expect(cell(page, 'claude')).toHaveAttribute('aria-label', 'Claude: 34% used · resets in 3d 4h')
  await expect(cell(page, 'codex')).toHaveAttribute('aria-label', 'Codex: 13% used · resets in 6d 7h')
  await expect(cell(page, 'kimi')).toHaveAttribute('aria-label', 'Kimi: 71% used · resets in 1d 6h')
  await expect(cell(page, 'grok')).toHaveAttribute('aria-label', /^Grok Build: ./)      // 줄이 없는 계정은 사유를 말한다
  // 칸마다 제 퍼센트의 단계다 - 레일 고리(평균 39 - 평소)와 상관없다
  await expect(cellRing(page, 'claude')).toHaveAttribute('data-tone', 'normal')
  await expect(cellRing(page, 'codex')).toHaveAttribute('data-tone', 'normal')
  await expect(cellRing(page, 'kimi')).toHaveAttribute('data-tone', 'warning')
  await expect(cellRing(page, 'grok')).toHaveAttribute('data-tone', 'empty')
  await expect(ring(page)).toHaveAttribute('data-tone', 'normal')
  await expect(cell(page, 'kimi').locator('svg').first()).toBeVisible()                // 가운데 로고와 호
  // 칸에 포인터를 올리면 레일 툴팁이 계정 이름과 사용량을 말한다
  await cell(page, 'claude').hover()
  await expect(tip(page)).toContainText('Claude')
  await expect(tip(page)).toContainText('34% used · resets in 3d 4h')
  // 다시 누르면 접힌다
  await toggle.click()
  await expect(strip(page)).toHaveCount(0)
  await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  await expect(toggle).toHaveAccessibleName('Show subscription accounts')
  // 펼친 모습은 저장하지 않는다 - 앱을 다시 열면 접혀 있다
  await toggle.click()
  await expect(strip(page)).toBeVisible()
  await page.reload()
  await loaded(page, /Claude 34% used/)
  await expect(strip(page)).toHaveCount(0)
  await expect(stripToggle(page)).toHaveAttribute('aria-expanded', 'false')
  expect(errors).toEqual([])
})

test('inside a vendor the default account comes first, and the cells keep that order whatever the usage is', async ({ page }) => {
  await stub(page, {
    ...snapshot({ claude: { status: 'ok', windows: [win('Weekly (all)', 60, DAY)] }, codex: { status: 'ok', windows: [win('Weekly', 20, DAY)] } }),
    accounts: [
      { id: 'claude:work', vendor: 'claude', default: false, label: 'work', status: 'ok', windows: [win('Weekly (all)', 90, DAY)] },
      { id: 'codex', vendor: 'codex', default: true, status: 'ok', windows: [win('Weekly', 20, DAY)] },
      { id: 'claude', vendor: 'claude', default: true, status: 'ok', windows: [win('Weekly (all)', 60, DAY)] },
    ],
  })
  await page.goto('/')
  await loaded(page, /^Subscription usage: 57% used on average, Claude \(work\) 90% used, Claude \(default\) 60% used, Codex 20% used$/)
  await stripToggle(page).click()
  expect(await cellIds(page)).toEqual(['usage-strip-claude', 'usage-strip-claude:work', 'usage-strip-codex'])
  await expect(cellRing(page, 'claude')).toHaveAttribute('data-tone', 'normal')
  await expect(cellRing(page, 'claude:work')).toHaveAttribute('data-tone', 'critical')
  await expect(cell(page, 'claude:work')).toHaveAttribute('aria-label', /^Claude \(work\): 90% used · resets in /)
})

test('the strip carries no text at all: 32px rings in a 40px tray, and each ring names its account, usage and reset in its tooltip, never an email', async ({ page }) => {
  const errors = collectErrors(page)
  const long = 'bartholomew.quintessential@example-company.com'
  const lab = 'research lab shared plan'
  const weekly = (percent) => [win('Weekly', percent, DAY + 30_000)]
  await stub(page, {
    ...snapshot({ claude: { status: 'ok', windows: weekly(60) }, codex: { status: 'ok', windows: weekly(20) }, kimi: { status: 'ok', windows: weekly(45) } }),
    accounts: [
      { id: 'claude', vendor: 'claude', default: true, email: long, status: 'ok', windows: weekly(60) },
      { id: 'claude:work', vendor: 'claude', default: false, label: 'work', status: 'ok', windows: weekly(30) },
      { id: 'codex', vendor: 'codex', default: true, email: 'a@x.io', status: 'ok', windows: weekly(20) },
      { id: 'codex:team', vendor: 'codex', default: false, label: 'team', email: 'b@x.io', status: 'ok', windows: weekly(10) },
      { id: 'kimi', vendor: 'kimi', default: true, status: 'ok', windows: weekly(45) },
      { id: 'kimi:lab', vendor: 'kimi', default: false, label: lab, status: 'ok', windows: weekly(5) },
    ],
  })
  await page.goto('/')
  await loaded(page, /used on average/)
  const aside = rail(page)
  expect(await aside.locator('[title]').count()).toBe(0)                                // 접혀 있으면 레일에는 title 이 없다
  await stripToggle(page).click()
  await expect(strip(page)).toBeVisible()
  // D703 - 고리 밑의 메일 · 이름표 줄(D576 9 의 예외)을 걷었다. 펼친 뒤에도 레일에는 title 도 낱말도 없고, 메일은 DOM 어디에도 없다
  await expect(page.getByTestId('usage-account-caption')).toHaveCount(0)
  expect(await aside.locator('[title]').count()).toBe(0)
  expect(await aside.evaluate((el) => el.innerText.split(/\s+/).filter((word) => /[A-Za-z]/.test(word)))).toEqual([])
  expect(await page.content()).not.toMatch(/bartholomew|a@x\.io|b@x\.io/)
  // 칸은 모두 32px 정사각이고 쟁반은 40px 다
  for (const id of ['claude', 'claude:work', 'codex', 'codex:team', 'kimi', 'kimi:lab']) {
    const box = await cell(page, id).boundingBox()
    expect([Math.round(box.width), Math.round(box.height)], id).toEqual([32, 32])
  }
  expect(Math.round((await strip(page).boundingBox()).width)).toBe(40)
  // 같은 벤더의 계정은 이름표 · default 로 갈린다 - 메일 앞부분이 아니다
  await expect(cell(page, 'claude')).toHaveAttribute('aria-label', 'Claude (default): 60% used · resets in 1d')
  await expect(cell(page, 'claude:work')).toHaveAttribute('aria-label', 'Claude (work): 30% used · resets in 1d')
  await expect(cell(page, 'codex')).toHaveAttribute('aria-label', 'Codex (default): 20% used · resets in 1d')
  await expect(cell(page, 'codex:team')).toHaveAttribute('aria-label', 'Codex (team): 10% used · resets in 1d')
  await expect(cell(page, 'kimi:lab')).toHaveAttribute('aria-label', `Kimi (${lab}): 5% used · resets in 1d`)
  // 툴팁은 첫 줄 이름, 둘째 줄 사용량과 리셋까지 남은 시간이다
  await cell(page, 'claude:work').hover()
  await expect(tip(page)).toContainText('Claude (work)')
  await expect(tip(page)).toContainText('30% used · resets in 1d')
  expect(errors).toEqual([])
})

test('the ring turns red only when every account with a reading is critical', async ({ page }) => {
  await stub(page, snapshot({
    claude: { status: 'ok', windows: [win('Weekly (all)', 95, DAY)] },
    codex: { status: 'ok', windows: [win('Weekly', 92, DAY)] },
  }))
  await page.goto('/')
  await loaded(page, /^Subscription usage: 94% used on average, Claude 95% used, Codex 92% used$/)
  await expect(ring(page)).toHaveAttribute('data-percent', '94')
  await expect(ring(page)).toHaveAttribute('data-tone', 'critical')
  await expect(ring(page).locator('circle').nth(1)).toHaveClass(/text-err/)
  await stripToggle(page).click()
  await expect(cellRing(page, 'claude')).toHaveAttribute('data-tone', 'critical')
  await expect(cellRing(page, 'codex')).toHaveAttribute('data-tone', 'critical')
})

// ── 여섯을 넘는 계정 줄(2026-11-06) - 쟁반은 여섯째 칸의 아래 끝에서 서고 나머지 칸은 쟁반 안에서만 스크롤한다 ─────────────────────────────

const STRIP_VISIBLE = 6
const weeklyUse = (percent) => [win('Weekly', percent, DAY)]
/** 구독 계정 아홉 - 칸은 모두 32px 정사각이라(D703 - 고리 밑 글 줄을 걷었다) 쟁반의 높이는 여섯 칸 · 다섯 틈 · 위아래 여백의 상수다 */
const nineAccounts = () => ({
  ...snapshot({
    claude: { status: 'ok', windows: weeklyUse(62) }, codex: { status: 'ok', windows: weeklyUse(20) }, kimi: { status: 'ok', windows: weeklyUse(71) },
    grok: { status: 'ok', windows: weeklyUse(5) }, antigravity: { status: 'ok', windows: weeklyUse(88) }, cursor: { status: 'ok', windows: weeklyUse(40) },
  }),
  accounts: [
    { id: 'claude', vendor: 'claude', default: true, email: 'owner@example.com', status: 'ok', windows: weeklyUse(62) },
    { id: 'claude:work', vendor: 'claude', default: false, label: 'work', email: 'work@example.com', status: 'ok', windows: weeklyUse(35) },
    { id: 'claude:lab', vendor: 'claude', default: false, label: 'lab', status: 'ok', windows: weeklyUse(12) },
    { id: 'codex', vendor: 'codex', default: true, email: 'owner@example.com', status: 'ok', windows: weeklyUse(20) },
    { id: 'codex:team', vendor: 'codex', default: false, label: 'team', status: 'ok', windows: weeklyUse(48) },
    { id: 'kimi', vendor: 'kimi', default: true, status: 'ok', windows: weeklyUse(71) },
    { id: 'grok', vendor: 'grok', default: true, status: 'ok', windows: weeklyUse(5) },
    { id: 'antigravity', vendor: 'antigravity', default: true, email: 'owner@example.com', status: 'ok', windows: weeklyUse(88) },
    { id: 'cursor', vendor: 'cursor', default: true, email: 'dev@example.com', status: 'ok', windows: weeklyUse(40) },
  ],
})
const NINE_IN_ORDER = ['claude', 'claude:lab', 'claude:work', 'codex', 'codex:team', 'kimi', 'grok', 'antigravity', 'cursor'].map((id) => `usage-strip-${id}`)

/** 쟁반의 모양 - 보이는 칸(스크롤 영역 안에 통째로 든 칸)의 순번, 일곱째 칸이 비쳐 보이는 높이, 여섯째 칸의 아래 끝 + 아래 여백과 쟁반 높이 */
const stripShape = (page) => strip(page).evaluate((el, visible) => {
  const box = el.getBoundingClientRect()
  const top = box.top + el.clientTop
  const bottom = top + el.clientHeight
  const cells = Array.from(el.children).map((li) => li.getBoundingClientRect())
  const style = getComputedStyle(el)
  const cut = cells[visible - 1] ? cells[visible - 1].bottom - box.top + el.scrollTop + parseFloat(style.paddingBottom) : null
  return {
    overflow: style.overflowY, scrollable: el.scrollHeight > el.clientHeight, tabIndex: el.getAttribute('tabindex'),
    height: box.height, width: box.width, cut, gutter: el.offsetWidth - el.clientWidth,
    shown: cells.map((r, i) => (r.top >= top - 0.5 && r.bottom <= bottom + 0.5 ? i : null)).filter((i) => i !== null),
    peek: cells[visible] ? Math.max(0, bottom - cells[visible].top) : 0,
  }
}, STRIP_VISIBLE)

test.describe('more than six subscription accounts', () => {
  // PR 그림(레일 48px)이 또렷하게 2배로 찍는다 - 재는 값은 CSS px 그대로다(스크롤바를 그리는 것은 파일 머리의 `launchOptions`)
  test.use({ deviceScaleFactor: 2 })

  test('the strip stops at the sixth cell and the rest scroll inside the tray, by wheel and by keyboard', async ({ page }, testInfo) => {
    const errors = collectErrors(page)
    // 포인터를 치우고 칸 · 화살표의 포인터 면(`transition-colors`)이 다 사라진 뒤에 찍는다 - 바로 찍으면 사라지는 중인 면이 남는다
    const calm = async () => {
      await page.mouse.move(800, 200)
      await expect.poll(() => page.evaluate(() => [...document.querySelectorAll('[data-testid="usage-strip"] .rail-hover, [data-testid="usage-strip-toggle"]')]
        .every((el) => getComputedStyle(el).backgroundColor === 'rgba(0, 0, 0, 0)'))).toBe(true)
    }
    await page.setViewportSize({ width: 1280, height: 800 })
    await stub(page, nineAccounts())
    await page.goto('/')
    await loaded(page, /used on average/)
    await stripToggle(page).click()
    const list = strip(page)
    await expect(list).toBeVisible()
    // 칸은 아홉 다 그려지고 차례는 그대로다 - 쟁반은 높이만 묶는다
    expect(await cellIds(page)).toEqual(NINE_IN_ORDER)
    const first = await stripShape(page)
    expect(first.overflow).toBe('auto')
    expect(first.scrollable).toBe(true)
    expect(first.shown).toEqual([0, 1, 2, 3, 4, 5])                                        // 처음 여섯 칸이 통째로 보이고
    expect(first.peek).toBeLessThanOrEqual(1)                                              // 일곱째는 스크롤 아래에서 시작한다(잘린 칸이 비치지 않는다)
    expect(Math.abs(first.height - first.cut)).toBeLessThanOrEqual(1)                      // 높이는 여섯째 칸의 아래 끝 + 아래 여백이다
    expect(Math.round(first.height)).toBe(6 * 32 + 5 * 4 + 8)                              // 여섯 칸 · 다섯 틈 · 위아래 여백 - 재는 코드 없이 CSS 상수다(D703)
    expect(Math.round(first.width)).toBe(40)                                               // 쟁반 폭은 그대로(40px)
    expect(first.gutter).toBeGreaterThan(0)                                                // 얇은 길이 있다 - 양쪽 홈을 합쳐도 8px 다
    expect(first.gutter).toBeLessThanOrEqual(8)
    // 칸은 레일 가운데에 선다 - 길이 오른쪽에만 자리를 먹으면 고리가 아래 화살표 · 사용률 고리보다 왼쪽으로 밀린다
    const middle = (b) => b.x + b.width / 2
    const ringBox = await trigger(page).boundingBox()
    for (const id of ['claude', 'kimi']) expect(Math.abs(middle(await cell(page, id).boundingBox()) - middle(ringBox))).toBeLessThanOrEqual(0.5)
    // 홈을 뺀 안쪽이 칸 폭 그대로다 - 칸이 쟁반 밖으로 밀리지 않는다
    const tray = await list.boundingBox()
    const claudeCell = await cell(page, 'claude').boundingBox()
    expect(claudeCell.x).toBeGreaterThanOrEqual(tray.x)
    expect(claudeCell.x + claudeCell.width).toBeLessThanOrEqual(tray.x + tray.width)
    await expect(cell(page, 'kimi')).toBeInViewport({ ratio: 1 })
    await expect(cell(page, 'grok')).not.toBeInViewport()                                 // 쟁반 밖(스크롤 아래)은 화면에 없다
    await expect(cell(page, 'cursor')).not.toBeInViewport()
    // 그림 - 접힌 레일 아래 묶음 전체(쟁반 위 여백부터 화면 아래까지)
    const footer = await page.getByTestId('sidebar-footer').boundingBox()
    const top = Math.max(0, Math.floor(tray.y - 24))
    const clip = { x: 0, y: top, width: 200, height: Math.ceil(footer.y + footer.height) - top }
    await calm()
    await keep(page, testInfo, 'usage-strip-expanded-gt6', clip)

    // 휠은 쟁반 안만 굴린다 - 끝까지 굴리면 마지막 칸이 통째로 보이고 첫 칸은 위로 사라진다. 레일의 다른 항목은 그 자리에 있다
    const toggleBefore = await stripToggle(page).boundingBox()
    await cell(page, 'kimi').hover()
    await page.mouse.wheel(0, 600)
    await expect.poll(() => list.evaluate((el) => Math.ceil(el.scrollTop + el.clientHeight) >= el.scrollHeight)).toBe(true)
    const end = await stripShape(page)
    expect(end.shown).toEqual([3, 4, 5, 6, 7, 8])                                          // 아래 끝에서도 칸이 잘려 보이지 않는다
    await expect(cell(page, 'cursor')).toBeInViewport({ ratio: 1 })
    await expect(cell(page, 'claude')).not.toBeInViewport()
    expect(await stripToggle(page).boundingBox()).toEqual(toggleBefore)
    expect(Math.abs((await list.boundingBox()).height - first.height)).toBeLessThanOrEqual(0.5)   // 굴려도 쟁반 높이는 그대로
    await calm()
    await keep(page, testInfo, 'usage-strip-scrolled', clip)
    // 굴린 칸에도 포인터 툴팁은 그 칸의 이름과 사용량이다
    await cell(page, 'cursor').hover()
    await expect(tip(page)).toContainText('Cursor')
    await expect(tip(page)).toContainText('40% used')
    await page.mouse.move(800, 200)

    // 키보드 - 로빙 tabIndex 로 쟁반이 화살표 바로 앞 Tab 한 자리에 든다. Home · ↑ ↓ · End 로 고리 사이를 이동하면 쟁반이 스크롤되고 개별 링의 툴팁(계정명 · 리셋 시간)이 열린다
    await stripToggle(page).focus()
    await page.keyboard.press('Shift+Tab')
    await expect(cell(page, 'claude')).toBeFocused()
    expect(await cell(page, 'claude').evaluate((el) => [getComputedStyle(el).outlineStyle, getComputedStyle(el).outlineOffset])).toEqual(['solid', '-2px'])
    await expect(tip(page)).toContainText('Claude')
    await expect(tip(page)).toContainText('resets in')
    await page.keyboard.press('End')
    await expect(cell(page, 'cursor')).toBeFocused()
    await expect.poll(() => list.evaluate((el) => Math.ceil(el.scrollTop + el.clientHeight) >= el.scrollHeight)).toBe(true)
    await expect(tip(page)).toContainText('Cursor')
    await page.keyboard.press('Home')
    await expect(cell(page, 'claude')).toBeFocused()
    await expect.poll(() => list.evaluate((el) => el.scrollTop)).toBe(0)
    for (let i = 0; i < 6; i += 1) await page.keyboard.press('ArrowDown')                    // 레일의 ↑ ↓ 이동이 가로채지 않는다 - 여섯째 아래로 내려가며 스크롤된다
    await expect(cell(page, 'grok')).toBeFocused()
    await expect.poll(() => list.evaluate((el) => el.scrollTop)).toBeGreaterThan(0)
    await expect(tip(page)).toContainText('Grok')
    // 접었다 펴면 처음 칸부터 다시 보인다
    await stripToggle(page).click()
    await expect(list).toHaveCount(0)
    await stripToggle(page).click()
    await expect(list).toBeVisible()
    expect((await stripShape(page)).shown).toEqual([0, 1, 2, 3, 4, 5])
    expect(errors).toEqual([])
  })
})

test('six accounts or fewer stand in full - no scroll, no height cap and no tab stop on the tray', async ({ page }) => {
  const six = nineAccounts()
  six.accounts = six.accounts.filter((a) => ['claude', 'claude:work', 'claude:lab', 'codex', 'codex:team', 'kimi'].includes(a.id))
  await stub(page, six)
  await page.goto('/')
  await loaded(page, /used on average/)
  await stripToggle(page).click()
  expect(await cellIds(page)).toEqual(NINE_IN_ORDER.slice(0, 6))
  const shape = await stripShape(page)
  expect(shape).toMatchObject({ overflow: 'visible', scrollable: false, tabIndex: null, gutter: 0, shown: [0, 1, 2, 3, 4, 5], peek: 0 })
  expect(await strip(page).evaluate((el) => el.style.maxHeight)).toBe('')
  expect(Math.round(shape.width)).toBe(40)
})

// ── 구독 계정마다 한 칸(2026-11-06) - 응답의 계정 칸은 자격 폴더마다라 같은 구독에 로그인한 두 폴더(에이전트)가 두 칸이었다 ──────────

const agentOn = (id, name, provider, account) => ({
  id, name, runtime: 'cli', model_id: provider, provider_id: provider, account_id: account,
  quota: { known: false, fresh: false, remaining_percent: null, windows: [] }, local: { today: unknown(), total: unknown() },
})
/** Claude Code 는 기본 홈(`claude`), Claude Two 는 자기 폴더(`claude:agent-claude-2`)로 등록됐고 두 폴더가 같은 구독(메일은 대소문자만 다르다)에 로그인했다 */
const sharedSubscription = () => ({
  ...snapshot({ claude: { status: 'ok', plan: 'max', windows: weeklyUse(40) }, codex: { status: 'ok', plan: 'pro', windows: weeklyUse(20) } }),
  accounts: [
    { id: 'claude', vendor: 'claude', default: true, email: 'owner@example.com', plan: 'max', status: 'ok', windows: weeklyUse(40) },
    { id: 'claude:agent-claude-2', vendor: 'claude', default: false, label: 'Claude Two', email: 'Owner@Example.com', plan: 'max', status: 'ok', windows: weeklyUse(40) },
    { id: 'codex', vendor: 'codex', default: true, email: 'a@x.io', plan: 'pro', status: 'ok', windows: weeklyUse(20) },
  ],
  agents: [agentOn('claude', 'Claude Code', 'claude', 'claude'), agentOn('claude-2', 'Claude Two', 'claude', 'claude:agent-claude-2'),
    agentOn('codex', 'Codex', 'codex', 'codex')],
})

test.describe('one subscription shared by two agents', () => {
  test.use({ deviceScaleFactor: 2 })      // PR 그림이 또렷하게 - 재는 값은 CSS px 그대로다

  test('is one cell that names both agents, the ring counts it once, and the window lists it once', async ({ page }, testInfo) => {
    const errors = collectErrors(page)
    await page.setViewportSize({ width: 1280, height: 800 })
    await stub(page, sharedSubscription())
    await page.goto('/')
    // 고리는 구독을 한 번만 센다 - (40 + 20) / 2 = 30. 폴더마다였으면 (40 + 40 + 20) / 3 = 33 이었다. 이름에 꼬리도 없다(Claude 칸이 하나다)
    await loaded(page, /^Subscription usage: 30% used on average, Claude 40% used, Codex 20% used$/)
    await expect(ring(page)).toHaveAttribute('data-percent', '30')
    await stripToggle(page).click()
    expect(await cellIds(page)).toEqual(['usage-strip-claude', 'usage-strip-codex'])        // 세 폴더가 아니라 두 구독
    await expect(cell(page, 'claude')).toHaveAttribute('aria-label', /^Claude: 40% used · resets in [^·]+ · Shared by Claude Code, Claude Two$/)
    await expect(cell(page, 'codex')).toHaveAttribute('aria-label', /^Codex: 20% used · resets in [^·]+$/)     // 에이전트가 하나면 이름을 붙이지 않는다
    await expect(page.getByTestId('usage-account-caption')).toHaveCount(0)                  // 칸 밑에 메일이 없다(D703)
    expect(await page.content()).not.toMatch(/owner@example\.com/i)
    await cell(page, 'claude').hover()
    await expect(tip(page)).toContainText('Shared by Claude Code, Claude Two')
    const tray = await strip(page).boundingBox()
    const footer = await page.getByTestId('sidebar-footer').boundingBox()
    const top = Math.max(0, Math.floor(tray.y - 24))
    await keep(page, testInfo, 'usage-strip-shared-account', { x: 0, y: top, width: 360, height: Math.ceil(footer.y + footer.height) - top })
    // 창 - Claude 계정 칸은 하나이고 그 칸이 함께 쓰는 에이전트를 말한다. Agents 는 에이전트마다 그대로다
    await page.mouse.move(800, 200)
    const pop = await openWindow(page)
    await expect(row(page, 'claude')).toBeVisible()
    await expect(page.locator('[data-testid^="usage-popover-row-"]')).toHaveCount(2)
    await expect(page.getByTestId('usage-popover-shared-claude')).toHaveText('Shared by Claude Code · Claude Two')
    await expect(row(page, 'claude')).toContainText('40% used')
    await expect(agent(page, 'claude')).toBeVisible()
    await expect(agent(page, 'claude-2')).toBeVisible()
    const box = await pop.boundingBox()
    const above = Math.max(0, Math.floor(box.y - 24))
    await keep(page, testInfo, 'usage-popover-shared-account', { x: 0, y: above, width: Math.ceil(box.x + box.width + 24), height: page.viewportSize().height - above })
    expect(errors).toEqual([])
  })
})

// ── 화면 크기 · 많은 계정 ─────────────────────────────────────────────────────────

const manyWindows = (n) => Array.from({ length: n }, (_, i) => win(`Window ${i + 1}`, 10 + i * 5, (i + 1) * DAY))
const crowded = () => snapshot({
  claude: { status: 'ok', plan: 'max', windows: manyWindows(4) },
  codex: { status: 'ok', plan: 'pro', windows: manyWindows(4) },
  kimi: { status: 'ok', windows: [], account: { status: 'ok', windows: manyWindows(4) } },
  grok: { status: 'ok', windows: manyWindows(4) },
  antigravity: { status: 'ok', windows: manyWindows(4) },
})

for (const [width, height] of [[1440, 900], [900, 700], [1024, 480], [390, 844]]) {
  test(`the usage window is centered and fits a ${width}x${height} viewport, with its header in reach while the body scrolls`, async ({ page }) => {
    const errors = collectErrors(page)
    await page.setViewportSize({ width, height })
    await stub(page, crowded())
    await page.goto('/')
    await loaded(page, /Claude/)
    const pop = await openWindow(page)
    const box = await pop.boundingBox()
    expect(Math.round(box.width)).toBe(Math.min(880, width - 32))
    expect(box.height).toBeLessThanOrEqual(height * 0.85 + 1)
    expect(Math.abs(box.x * 2 + box.width - width)).toBeLessThanOrEqual(1)
    expect(Math.abs(box.y * 2 + box.height - height)).toBeLessThanOrEqual(1)
    const list = page.getByTestId('usage-popover-list')
    expect(await list.evaluate((el) => el.scrollHeight > el.clientHeight && el.scrollWidth <= el.clientWidth)).toBe(true)
    await list.evaluate((el) => { el.scrollTop = el.scrollHeight })
    await expect(agent(page, 'agent-antigravity')).toBeInViewport()
    for (const name of ['Refresh usage', 'Usage details', 'Close']) await expect(pop.getByRole('button', { name, exact: true })).toBeInViewport({ ratio: 1 })
    expect(errors).toEqual([])
  })
}

// 묵은 값의 나이는 카운트다운이 깨울 때나 새 읽기가 올 때만 다시 계산되면, 리셋 시각을 가진 창이 없고 읽기가 계속 실패하는 동안
// 5분이 지나도 "묵음" 표시가 안 넘어간다. 보이는 동안 1분 틱이 다시 계산하고, 숨으면 멈춘다.
test('an old value is dimmed after five minutes even when every read fails and no window has a reset time', async ({ page }) => {
  let fail = false
  await stub(page, (route) => {
    if (!fail) return snapshot({ claude: { status: 'ok', windows: [{ id: 'weekly', label: 'Weekly (all)', percent: 34 }] } })
    route.fulfill({ status: 500, body: 'boom' })
    return undefined
  })
  await page.clock.install()
  await page.goto('/')
  await expect(ring(page)).toHaveAttribute('data-percent', '34')
  await expect(ring(page)).not.toHaveAttribute('data-tone', 'stale')
  fail = true
  const setHidden = (hidden) => page.evaluate((h) => {
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => (h ? 'hidden' : 'visible') })
    document.dispatchEvent(new Event('visibilitychange'))
  }, hidden)
  await page.clock.fastForward(4 * MIN)                      // 4분 - 아직 묵지 않았다(5분 문턱)
  await expect(ring(page)).not.toHaveAttribute('data-tone', 'stale')
  // 숨은 동안은 틱이 멈춘다 - 6분이 지나도 화면은 그대로이고, 다시 보이면 바로 다시 계산해 묵음이 된다
  await setHidden(true)
  await page.clock.fastForward(2 * MIN)
  await page.waitForTimeout(300)
  await expect(ring(page)).not.toHaveAttribute('data-tone', 'stale')
  await setHidden(false)
  await expect(ring(page)).toHaveAttribute('data-tone', 'stale')
  await expect(ring(page).locator('circle').nth(1)).toHaveClass(/text-dim/)
  await expect(trigger(page)).toHaveAccessibleDescription(/Updated [56]m ago/)
  await expect(ring(page)).toHaveAttribute('data-percent', '34')               // 값은 그대로다 - 묵음일 뿐 사라지지 않는다
  await openWindow(page)
  await expect(used(page, 'claude', 34)).toHaveClass(/text-dim/)
})

test('an old value turns dim from the minute tick alone while the page stays visible', async ({ page }) => {
  let fail = false
  await stub(page, (route) => {
    if (!fail) return snapshot({ claude: { status: 'ok', windows: [{ id: 'weekly', label: 'Weekly (all)', percent: 34 }] } })
    route.fulfill({ status: 500, body: 'boom' })
    return undefined
  })
  await page.clock.install()
  await page.goto('/')
  await expect(ring(page)).toHaveAttribute('data-percent', '34')
  fail = true
  await page.clock.fastForward(6 * MIN)
  await expect(ring(page)).toHaveAttribute('data-tone', 'stale')
  await expect(trigger(page)).toHaveAccessibleDescription(/Updated 6m ago/)
})

// ── 읽기가 실패하는 동안 지나간 시간 ─────────────────────────────────────────────────

// 리뷰가 잡은 경우 그대로 - 100% 막힌 한도를 1분 뒤 리셋으로 읽은 뒤 읽기가 계속 실패하고 6분이 지났다. 계정 · 에이전트 · 고리 어디에도 옛 100% 가 남지 않는다:
// 고리는 비고(`—`), 설명과 창은 `Unknown, last read 6m ago`, 퍼센트 자리는 `--` 다. 계정 줄은 `No account quota` 로 바꿔 말하지도 않는다.
function expiring() {
  const snap = snapshot({ claude: { status: 'ok', plan: 'max', windows: [win('Session (5h)', 100, MIN)] } }, [])
  snap.agents = [{
    id: 'claude-main', name: 'Claude Code', runtime: 'cli', model_id: 'claude-code', provider_id: 'claude',
    quota: { known: true, fresh: true, stale_seconds: 0, as_of: at(0), windows: [win('Session (5h)', 100, MIN)] },
    local: { today: unknown(), total: unknown() },
  }]
  return snap
}

/** 첫 읽기는 `body`, `state.fail` 이 켜진 뒤의 읽기는 전부 500 이다(앱이 스스로 다시 읽어도 늘 실패한다). */
async function failLater(page, body) {
  const state = { fail: false }
  await stub(page, (route) => {
    if (!state.fail) return body
    route.fulfill({ status: 500, body: 'boom' })
    return undefined
  })
  return state
}

test('a limit that resets while every read fails is shown as unknown with its last read, never as the old value', async ({ page }, testInfo) => {
  const errors = collectErrors(page)
  const state = await failLater(page, expiring())
  await page.clock.install()
  await page.goto('/')
  await loaded(page, /^Subscription usage: Claude 100% used$/)
  await expect(ring(page)).toHaveAttribute('data-percent', '100')
  await openWindow(page)
  await expect(page.getByTestId('usage-agent-limit-claude-main')).toHaveText('100% used')       // 리셋 전에는 막힌 100% 다
  await expect(row(page, 'claude')).toContainText('100% used')
  await page.keyboard.press('Escape')
  state.fail = true
  await page.clock.fastForward(6 * MIN)
  // 고리 · 이름 · 설명 - 옛 100 이 아니라 빈 고리와 모름
  await expect(ring(page)).toHaveAttribute('data-tone', 'empty')
  await expect(ring(page)).toHaveAttribute('data-percent', '')
  await expect(trigger(page)).toHaveAttribute('aria-label', 'Subscription usage: no usage data yet')
  await expect(trigger(page)).toHaveAccessibleDescription('Unknown, last read 6m ago')
  await openWindow(page)
  // 계정 줄
  const account = row(page, 'claude')
  await expect(page.getByTestId('usage-popover-unknown-claude')).toHaveText('--')
  await expect(account).toContainText('Unknown, last read 6m ago')
  await expect(account).not.toContainText('100%')
  await expect(account).not.toContainText('No account quota')
  // 에이전트 줄 - 리뷰의 독립 확인이 찾던 "만료된 한도 요소" 는 없고, 그 자리에 계정 줄과 같은 모름이 선다
  await expect(page.getByTestId('usage-agent-limit-claude-main')).toHaveCount(0)
  const unknownLimit = page.getByTestId('usage-agent-unknown-claude-main')
  await expect(unknownLimit).toHaveText('--')
  await expect(unknownLimit).toHaveClass(/text-dim/)
  await expect(unknownLimit).toHaveAttribute('title', 'The limit reset after the last read 6m ago; usage is unknown until the next read')
  await expect(page.getByTestId('usage-agent-note-claude-main')).toHaveText('Unknown, last read 6m ago')
  await expect(agent(page, 'claude-main')).not.toContainText('100%')
  await expect(usageWindow(page).getByText('100% used')).toHaveCount(0)
  const box = await usageWindow(page).boundingBox()
  const top = Math.max(0, Math.round(box.y - 24))
  await keep(page, testInfo, 'usage-window-expired-light', { x: 0, y: top, width: Math.round(box.x + box.width + 24), height: page.viewportSize().height - top })
  expect(errors).toEqual([])
})

// 리셋되지 않은 한도는 값을 지키되, 마지막 읽기가 5분을 넘으면 묵음이다 - 서버가 그때 "신선" 이라고 했어도 읽은 뒤 지난 시간이 쌓인다
test('a limit that has not reset keeps its value but turns dim with its age once the last read is over five minutes old', async ({ page }) => {
  const snap = snapshot({ claude: { status: 'ok', plan: 'max', windows: [win('Weekly (all)', 34, 3 * DAY)] } }, [])
  snap.agents = [{
    id: 'claude-main', name: 'Claude Code', runtime: 'cli', model_id: 'claude-code', provider_id: 'claude',
    quota: { known: true, fresh: true, stale_seconds: 0, as_of: at(0), windows: [win('Weekly (all)', 34, 3 * DAY)] },
    local: { today: unknown(), total: unknown() },
  }]
  const state = await failLater(page, snap)
  await page.clock.install()
  await page.goto('/')
  await loaded(page, /^Subscription usage: Claude 34% used$/)
  await openWindow(page)
  const limit = page.getByTestId('usage-agent-limit-claude-main')
  await expect(limit).toHaveText('34% used')
  await expect(limit).not.toHaveClass(/text-dim/)                                                // 막 읽은 값은 묵음이 아니다
  await page.keyboard.press('Escape')
  state.fail = true
  await page.clock.fastForward(6 * MIN)
  await expect(ring(page)).toHaveAttribute('data-tone', 'stale')
  await expect(ring(page)).toHaveAttribute('data-percent', '34')
  await openWindow(page)
  await expect(limit).toHaveText('34% used')
  await expect(limit).toHaveClass(/text-dim/)
  await expect(limit).toHaveAttribute('title', /· last read 6m ago$/)
  await expect(page.getByTestId('usage-agent-note-claude-main')).toHaveCount(0)               // 모름이 아니다 - 값이 있다
  await expect(page.getByTestId('usage-agent-unknown-claude-main')).toHaveCount(0)
  await expect(used(page, 'claude', 34)).toHaveClass(/text-dim/)
})

// D198 — 줄은 지금 쓸 수 있는 버킷이다. 범위 버킷(Cursor 의 API 풀)이 다 차도 남은 버킷의 퍼센트를 보이고 다 찬 것은 창에서
// 접힌다. 공통 창(Claude 의 5시간)이 차면 전부 막힌 것이라 100% 한 줄에 다시 쓸 수 있는 때를 보인다. Usage 탭은 그대로다.
const cursorFull = () => snapshot({
  cursor: { status: 'ok', plan: 'Pro', windows: [
    win('Included', 40, 3 * DAY + 30_000), win('Auto', 20, 3 * DAY + 30_000, { scope_families: ['auto'] }),
    win('API', 100, 3 * DAY + 30_000, { scope_families: ['cursor-api'] })] },
  claude: { status: 'ok', plan: 'max', windows: [win('Session (5h)', 100, 3 * HOUR + 30_000), win('Weekly (all)', 35, 3 * DAY + 30_000)] },
})

test('the account shows the bucket usable now and the window folds the exhausted one', async ({ page }) => {
  const errors = collectErrors(page)
  await stub(page, cursorFull())
  await page.goto('/')
  await loaded(page, /Cursor 40% used/)                                  // 이름에 오르는 것은 지금 쓸 수 있는 버킷의 퍼센트다
  await expect(trigger(page)).not.toHaveAttribute('aria-label', /Cursor 100%/)
  await openWindow(page)
  await expect(row(page, 'cursor').getByText('40% used')).toBeVisible()
  await expect(row(page, 'cursor').getByText('100% used')).toHaveCount(0)
  const exhausted = usageWindow(page).getByTestId('usage-popover-exhausted-cursor')
  await expect(exhausted).toBeVisible()
  await expect(exhausted.locator('summary')).toHaveText('1 used up')
  await expect(exhausted).not.toHaveAttribute('open', '')
  await expect(usageWindow(page).getByTestId('usage-popover-row-cursor')).toContainText('Included')
  await exhausted.locator('summary').click()
  await expect(exhausted).toContainText('API')
  expect(errors).toEqual([])
})

test('with one account used up and another low the ring is not red; the used-up account is a closed 100 in the strip and the window says when it frees up', async ({ page }) => {
  await stub(page, cursorFull())
  await page.goto('/')
  await loaded(page, /^Subscription usage: 70% used on average, Claude 100% used, Cursor 40% used$/)
  // 막힌 claude(100)와 남은 cursor(40)의 평균 70 - 경고 문턱이다. 빨강은 계정이 모두 위험일 때만이라 위험이 아니다
  await expect(ring(page)).toHaveAttribute('data-percent', '70')
  await expect(ring(page)).toHaveAttribute('data-tone', 'warning')
  await expect(ring(page).locator('circle').nth(1)).toHaveClass(/text-ink/)              // 경고 단계도 무채색 호다(D712)
  expect(await ring(page).locator('circle').count()).toBe(2)             // 평균은 호이지 닫힌 원이 아니다
  expect(await ring(page).locator('circle').nth(1).getAttribute('stroke-dasharray')).not.toBeNull()
  // 칸은 계정마다다 - 막힌 claude 는 위험에 닫힌 원(대시 없는 호), cursor 는 제 몫이라 평소 색이다
  await stripToggle(page).click()
  await expect(cell(page, 'claude')).toHaveAttribute('aria-label', 'Claude: All limits used · usable in 3h')
  await expect(cellRing(page, 'claude')).toHaveAttribute('data-tone', 'critical')
  // 칸의 SVG 는 트랙과 호뿐이다 - 로고 밑에 원판이 없다
  const arcs = cellRing(page, 'claude').locator('svg').first().locator('circle')
  expect(await arcs.count()).toBe(2)
  expect(await arcs.nth(1).getAttribute('stroke-dasharray')).toBeNull()
  await expect(cell(page, 'cursor')).toHaveAttribute('aria-label', 'Cursor: 40% used · resets in 3d')
  await expect(cellRing(page, 'cursor')).toHaveAttribute('data-tone', 'normal')
  expect(await cellIds(page)).toEqual(['usage-strip-claude', 'usage-strip-cursor'])
  await openWindow(page)
  await expect(usageWindow(page).getByTestId('usage-popover-blocked-claude')).toContainText('Usable in 3h')
  await expect(usageWindow(page).getByTestId('usage-popover-exhausted-claude').locator('summary')).toHaveText('Show 2 limits')
})

// ── 두 판의 그림 ─────────────────────────────────────────────────────────────────

// 판의 정본은 서버 설정의 `theme` 이다(localStorage 는 첫 그림의 사본) — 설정 응답의 판만 바꾼다
async function useTheme(page, theme) {
  await page.route('**/api/settings', async (r) => {
    if (r.request().method() !== 'GET') return r.continue()
    // 그림을 찍고 시험이 끝난 뒤에 늦게 온 읽기는 버린다 - 그때는 읽기 · 본문 · 답 어디서든 던질 수 있어(`route.fetch: Test ended` ·
    // `apiResponse.json: Response has been disposed`) 셋을 한 자리에서 받는다. 안 받으면 Playwright 가 실행 전체의 오류로 친다
    try {
      const res = await r.fetch()
      await r.fulfill({ response: res, json: { ...(await res.json()), theme } })
    } catch { /* 시험이 끝났다 */ }
    return undefined
  })
}

async function keep(page, testInfo, name, clip = null) {
  const body = await page.screenshot(clip ? { clip } : {})
  await testInfo.attach(name, { body, contentType: 'image/png' })
  const dir = process.env.NABLA_USAGE_SCREENSHOTS
  if (dir) {
    mkdirSync(dir, { recursive: true })
    writeFileSync(`${dir}/${name}.png`, body)
  }
}

for (const theme of ['light', 'dark']) {
  test(`the usage window looks right in the ${theme} theme`, async ({ page }, testInfo) => {
    const errors = collectErrors(page)
    await page.setViewportSize({ width: 1440, height: 900 })
    await useTheme(page, theme)
    await stub(page, agentsSnapshot())
    await page.goto('/')
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await loaded(page, /Claude 34% used/)
    const pop = await openWindow(page)
    await expect(page.getByTestId('usage-models-table')).toBeVisible()
    // 불투명한 면이다 - 뒤의 화면이 숫자 사이로 비치지 않는다
    expect(await pop.evaluate((el) => getComputedStyle(el).backgroundColor)).toMatch(/^rgb\(/)
    await page.mouse.move(1430, 880)
    await keep(page, testInfo, `usage-window-${theme}`)
    await page.getByTestId('usage-popover-list').evaluate((el) => { el.scrollTop = el.scrollHeight })
    await expect(agent(page, 'claude-session')).toBeInViewport()
    await keep(page, testInfo, `usage-window-${theme}-agents`)
    expect(errors).toEqual([])
  })
}

test('a background refresh that removes the focused strip account moves focus to a neighbor, or to the usage button when the tray empties', async ({ page }) => {
  const errors = collectErrors(page)
  let stage = 0
  await stub(page, () => {
    if (stage === 0) return standard()
    if (stage === 1) {
      return snapshot({
        claude: { status: 'ok', plan: 'max', windows: [win('Weekly (all)', 34, 3 * DAY)] },
        kimi: { status: 'ok', windows: [], account: { status: 'ok', windows: [win('Weekly', 71, 30 * HOUR)] } },
      })
    }
    return snapshot({})
  })
  await page.goto('/')
  await loaded(page, /Kimi 71% used/)
  await page.getByTestId('usage-strip-toggle').click()
  const claude = page.getByTestId('usage-strip-claude')
  const codex = page.getByTestId('usage-strip-codex')
  const kimi = page.getByTestId('usage-strip-kimi')
  await claude.focus()
  await page.keyboard.press('ArrowDown')
  await expect(codex).toBeFocused()
  // 백그라운드 갱신이 포커스된 두 번째 계정(codex)을 빼면 인접 계정(kimi)으로 포커스가 이어진다
  stage = 1
  await page.evaluate(() => import('/src/lib/liveData.js').then(({ refreshUsage }) => refreshUsage(true)))
  await expect(codex).toHaveCount(0)
  await expect(kimi).toBeFocused()
  // 쟁반이 완전히 비면 사용량 트리거 버튼으로 포커스를 돌린다
  stage = 2
  await page.evaluate(() => import('/src/lib/liveData.js').then(({ refreshUsage }) => refreshUsage(true)))
  await expect(page.getByTestId('usage-strip')).toHaveCount(0)
  await expect(trigger(page)).toBeFocused()
  expect(errors).toEqual([])
})
