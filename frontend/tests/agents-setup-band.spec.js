// Agent Hub 의 머리 ⋯ 메뉴와 Rescan(S15 · S19), Providers 의 Setup 띠, 에이전트 상세의 Test 결과 · 접힌 Technical details · 고치는 칸, 막 만든 에이전트의 강조(UI5).
// 로스터 · 상태 · 스캔 · Setup · 자동 등록 · Test 는 전부 route 로 가짜 응답을 준다 — 어느 인스턴스로 돌려도 그 인스턴스의 로스터를 바꾸지 않고(자동 등록 POST 도 가짜가 받는다),
// 이 기계에 git · node 가 있는지와 무관하다.
// 자동 등록은 앱이 열릴 때 한 번이다(auto-register.spec.js 가 잰다, D110 · D498). Rescan 은 사람이 누를 때만 adopt-all 을 한 번 더 부른다.
// dsh 의 설치 카드는 agent-setup.spec.js, 도는 시험 · 시험 중에 떠난 상세는 user-findings.spec.js, 상태를 fresh 로 읽는 때는 agent-cards-clean.spec.js 가 잰다.
import { test, expect } from './nablaTest.js'
import { openAddAgent } from './addAgent.js'
import { backToHub, openAgentCard } from './agentHub.js'
import { stubPictures } from './agentHubFixtures.js'
import { openAdvanced, openAgents, stubAgentsTab } from './agentsTab.js'
import { engineStatus, stubEngineAgents, stubEngineChat } from './engineFixture.js'
import { stubLoginTerminal } from './login-terminal.js'

// 홈에 카드로 서는 것은 특화 에이전트(`custom`)뿐이다(D769) - Rescan 이 들이는 CLI 는 서버처럼 기본 공급자(`base`)다
const agent = (id, name, extra = {}) => ({ id, name, runtime: 'cli', agent_class: 'custom', engine: { model_id: 'band-model' },
  effective_harness_mode: 'inherit', effective_transport: 'headless', ...extra })
const HEADLESS = agent('band-headless', 'Band Headless')
const PTY = agent('band-pty', 'Band PTY', { effective_transport: 'pty' })
const DSH = agent('band-dsh', 'Band Dsh', { runtime: 'dsh' })
const base = (id, name) => agent(id, name, { agent_class: 'base' })
const READY = { installed: true, logged_in: true, key: 'not_needed', readiness: { state: 'ready', reason: 'Signed in', source: 'login', at: null } }
const SETUP = {
  node: { ok: true, version: '22.11.0', path: 'C:\\Program Files\\nodejs\\node.exe' },
  dsh: { ok: true, path: 'C:\\Users\\someone\\.local\\bin\\dsh.exe', install: null },
  logins: { ok: true, count: 1, agents: ['band-headless'] },
  git: { ok: true, version: '2.47.1', path: 'C:\\Program Files\\Git\\cmd\\git.exe' },
  checked_at: '2026-10-02T00:00:00Z',
}
const { git: _git, ...WITHOUT_GIT } = SETUP
const GIT_MISSING = { ok: false, version: null, path: null }
const NODE_MISSING = { ok: false, version: null, path: null }
const DSH_MISSING = { ok: false, path: null, install: 'npm i -g deepseek-harness' }
// 들일 것이 없는 자동 등록 — dsh 의 행마다 되풀이되는 예상된 오류가 같이 온다(토스트에 띄우지 않는 것)
const NOTHING = { added: [], skipped: [], disabled_models: [],
  errors: [{ id: 'dsh', error: "'dsh' has neither a measured argv nor a launch command — Nabla cannot start it" }] }
const PROBED = { ok: true, headless: { args: ['-p', '{prompt}'] }, stream: null, resume: null, seconds: 0.5, answer: 'NABLA_PROBE_OK', warnings: [] }

// 돌려주는 world 는 요청마다 다시 읽으므로 테스트가 도중에 바꿔도 된다.
//   roster — 로스터 · setup — Setup 응답(null 이면 500) · probe — Test 의 답 · adopt — adopt-all 의 차례별 응답(본문 또는 {status, json}. 비면 NOTHING)
//   holdAdopt · holdScan — 약속을 두면 adopt-all · 스캔이 그 약속이 풀릴 때까지 답하지 않는다. 요청이 들어온 그 순간의 값을 보므로 약속을 걸기 전에 들어온 요청은 붙들지 않는다
// adopt-all 이 들인 편(added)은 서버처럼 로스터에 얹는다. 화면이 보낸 요청은 차례대로 world.log 에, adopt-all 의 본문은 world.adopts 에, 시험한 편은 world.probes 에 적는다.
// engine — 채팅 엔진이 구성된 판이다. 그 만들기 문의 답이 가질 id 가 `engine.agentId` 이고, 로스터에 얹는 일은 시험이 정한다
async function stubBand(page, { roster = [HEADLESS], setup = SETUP, statuses = {}, probe = PROBED, holdAdopt = null, engine = null } = {}) {
  const world = { roster, setup, probe, adopt: [], holdAdopt, holdScan: null, log: [], adopts: [], probes: [], engine: null }
  await stubAgentsTab(page, { roster, statuses, models: [{ id: 'claude-code', interface: 'cli', available: true, submodels: [], efforts: [], retiring: {} }] })
  await stubPictures(page, {})                                  // 로스터와 한 묶음으로 읽는다 - 진짜 서버가 바쁘면 로스터까지 늦는다
  if (engine) {
    await stubEngineChat(page, { statuses: [engineStatus()] })
    world.engine = await stubEngineAgents(page, { created: engine })
  }
  page.on('request', (request) => { world.log.push(`${request.method()} ${new URL(request.url()).pathname}`) })
  await page.route('**/api/registry/roster', (route) => route.fulfill({ json: world.roster }))
  await page.route('**/api/registry/roster/adopt-all', async (route) => {
    world.adopts.push(route.request().postDataJSON())
    if (world.holdAdopt) await world.holdAdopt
    const answer = world.adopt.shift() ?? NOTHING
    if (answer.status) return route.fulfill(answer)
    world.roster = [...world.roster, ...answer.added]
    return route.fulfill({ json: answer })
  })
  await page.route('**/api/registry/roster/scan*', async (route) => {
    if (world.holdScan) await world.holdScan
    return route.fulfill({ json: [] })
  })
  await page.route('**/api/registry/setup', (route) => (world.setup
    ? route.fulfill({ json: world.setup }) : route.fulfill({ status: 500, json: { detail: 'setup is down in this fixture' } })))
  await page.route('**/api/registry/roster/*/probe', (route) => {
    world.probes.push(new URL(route.request().url()).pathname.split('/').at(-2))
    return route.fulfill({ json: world.probe })
  })
  return world
}

// 머리의 ⋯ — 항목은 메뉴가 열려 있는 동안에만 DOM 에 있다(UI5). 열린 채 바쁨이 바뀌면 항목도 따라 바뀐다
const more = (page) => page.getByTestId('agents-more')
async function rescanItem(page) {
  if ((await more(page).getAttribute('aria-expanded')) !== 'true') await more(page).click()
  return page.getByTestId('setup-rescan')
}
async function expectRescanReady(page) {
  const rescan = await rescanItem(page)
  await expect(rescan).toHaveText('Rescan this computer', { timeout: 20_000 })
  await expect(rescan).toBeEnabled()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('menu')).toHaveCount(0)
}

// Agent Hub 에 들어가 앱이 열릴 때의 자동 등록(D498)이 끝날 때까지 — Rescan 은 그동안 같은 바쁨 상태라 그 뒤에야 누를 수 있다.
// 그 호출은 page.goto('/') 의 앱 마운트에서 이미 떠났으므로(탭을 열 때가 아니다) 응답을 기다리지 않고 항목이 풀리기를 본다
async function openHome(page, options) {
  const world = await stubBand(page, options)
  await openAgents(page)
  await expectRescanReady(page)
  return world
}

// 화면이 이미 보낸 요청이 모두 스텁에 닿았다 - 같은 화면이 뒤에 보낸 요청이 돌아왔으면 앞의 것도 닿았다. "보내지 않았다" 를 기다림 없이 잰다
const flushed = (page) => page.evaluate(() => fetch('/api/runs/active').then((res) => res.text()))

// Rescan 뒤의 요청 차례(설계 §5.2) — 등록 → 로스터 → 스캔 → Setup(두 스윕이 겹치지 않게 스캔 뒤에). 차례마다 앞 요청 뒤에서 찾으므로 그 사이에 끼어든 다른 읽기는 건너뛴다.
// 못 찾은 차례와 그 뒤 차례는 -1 이다
function rescanSteps(log) {
  const at = (entry, after) => (after < 0 ? -1 : log.findIndex((e, i) => i > after && e === entry))
  const adopt = log.indexOf('POST /api/registry/roster/adopt-all')
  const roster = at('GET /api/registry/roster', adopt)
  const scan = at('GET /api/registry/roster/scan', roster)
  const setup = at('GET /api/registry/setup', scan)
  return { adopt, roster, scan, setup }
}
// 넷이 차례대로 있으면 'ok', 아니면 본 차례
const rescanOrder = (log) => (rescanSteps(log).setup >= 0 ? 'ok' : log.join(' · '))

// ── 머리의 ⋯ ─────────────────────────────────────────────────────────────

test('the header ⋯ holds the seven ways that have no button of their own; the keyboard walks it, and Esc or an outside click closes it', async ({ page }) => {
  await openHome(page, { engine: {} })
  const dots = more(page)
  await expect(dots).toHaveAccessibleName('More actions')
  await expect(dots).toHaveAttribute('aria-haspopup', 'menu')
  await expect(dots).toHaveAttribute('aria-expanded', 'false')
  await expect(page.getByTestId('setup-rescan')).toHaveCount(0)            // 메뉴를 열기 전에는 항목이 없다
  // New agent · Providers · Studio 는 머리의 단추다 - 메뉴가 되풀이하지 않는다
  await expect(page.getByTestId('agents-add')).toHaveText('New agent')
  await expect(page.getByTestId('agents-add')).not.toHaveAttribute('aria-haspopup')

  await dots.focus()
  await page.keyboard.press('Enter')
  const menu = page.getByRole('menu')
  const items = menu.getByRole('menuitem')
  await expect(dots).toHaveAttribute('aria-expanded', 'true')
  await expect(items).toHaveText(['New team', 'Import team…', 'Add another account…', 'Import from Hermes…', 'Add from agent registry…', 'Advanced agent setup…',
    'Rescan this computer'])
  await expect(items.first()).toBeFocused()                               // 열리면 첫 항목에 포커스
  await page.keyboard.press('ArrowDown')
  await expect(items.nth(1)).toBeFocused()
  await page.keyboard.press('End')
  await expect(items.last()).toBeFocused()
  await page.keyboard.press('ArrowDown')                                  // 끝에서 한 칸 더 가면 처음으로 돈다
  await expect(items.first()).toBeFocused()
  await page.keyboard.press('ArrowUp')
  await expect(items.last()).toBeFocused()
  await page.keyboard.press('Home')
  await expect(items.first()).toBeFocused()

  await page.keyboard.press('Escape')
  await expect(menu).toHaveCount(0)
  await expect(dots).toBeFocused()                                         // 닫으면 포커스는 연 단추로
  await expect(dots).toHaveAttribute('aria-expanded', 'false')

  await dots.click()
  await expect(menu).toBeVisible()
  await page.getByTestId('agents-heading').click()                        // 바깥을 누르면 닫는다
  await expect(menu).toHaveCount(0)
  await expect(dots).toHaveAttribute('aria-expanded', 'false')

  // 다른 메뉴(카드의 ⋯)를 열면 이쪽이 닫힌다 - 열린 메뉴는 늘 하나다
  await dots.click()
  await expect(menu).toBeVisible()
  await page.locator('.agent-card[data-agent-id="band-headless"]').getByRole('button', { name: 'More actions' }).click()
  await expect(menu).toHaveCount(1)
  await expect(items.filter({ hasText: 'Test connection' })).toHaveCount(1)
  await expect(page.getByTestId('setup-rescan')).toHaveCount(0)
  await expect(dots).toHaveAttribute('aria-expanded', 'false')
})

// ── Add another account 창 ───────────────────────────────────────────────

test('Add another account opens its window; while it is open the only Rescan is the window\'s own, and Esc gives the focus back to the ⋯', async ({ page }) => {
  await openHome(page)
  const panel = await openAddAgent(page, 'account')
  await expect(panel.getByRole('button', { name: 'Rescan', exact: true })).toBeVisible()
  await expect(page.getByTestId('setup-rescan')).toHaveCount(0)             // 메뉴는 닫혀 있다 - 같은 이름이 둘이 아니다
  await expect(page.getByRole('button', { name: 'Rescan' })).toHaveCount(1)
  await page.keyboard.press('Escape')
  await expect(panel).toHaveCount(0)
  await expect(more(page)).toBeFocused()                                    // 창이 닫히면 연 단추로 돌아온다
  await expectRescanReady(page)
})

// ── Setup 띠: 막힌 것만 ──────────────────────────────────────────────────
// 띠는 Providers 의 머리 아래에 선다(D699). 홈의 단추는 이름뿐이다 - 점도 띠도 없다(D769)

const providersButton = (page) => page.getByTestId('agent-hub-connect-open')
async function openProviders(page) {
  await providersButton(page).click()
  await expect(page.getByTestId('agent-hub-setup')).toBeVisible()
  await expect(page.getByTestId('connect-list')).toBeVisible({ timeout: 20_000 })
}

// 정상이거나 서버가 못 답하면 감싸는 요소도 없다 - Node · Git · dsh · Signed in 칩은 더 이상 늘 서지 않는다
for (const [what, setup] of [
  ['everything is fine', SETUP],
  ['the server reports no git', WITHOUT_GIT],
  ['the Setup read fails', null],
  ['the answer has no usable fields', {}],
]) {
  test(`while ${what} there is no setup banner, and nothing on the home asks for attention`, async ({ page }) => {
    const world = await openHome(page, { roster: [HEADLESS, DSH], setup, statuses: { 'band-headless': READY, 'band-dsh': READY } })
    await expect(page.locator('.agent-card')).toHaveCount(2)
    await expect.poll(() => world.log).toContain('GET /api/registry/setup')
    await flushed(page)
    await expect(providersButton(page)).toHaveAccessibleName('Providers')
    await openProviders(page)
    await expect(page.getByTestId('setup-band')).toHaveCount(0)
    for (const id of ['setup-node', 'setup-git', 'setup-dsh', 'setup-logins', 'setup-install-dsh']) await expect(page.getByTestId(id)).toHaveCount(0)
  })
}

test('a blocked computer gets one plain line for each thing that is missing, with the way to fix it, under the header and above the list, and nothing on the home', async ({ page }) => {
  await openHome(page, { roster: [HEADLESS, DSH], setup: { ...SETUP, git: GIT_MISSING, node: NODE_MISSING, dsh: DSH_MISSING },
    statuses: { 'band-headless': READY, 'band-dsh': READY } })
  await expect(providersButton(page)).toHaveAccessibleName('Providers')
  await expect(page.getByTestId('setup-band')).toHaveCount(0)                // 홈에는 띠가 없다
  await openProviders(page)
  const band = page.getByTestId('setup-band')
  await expect(band).toBeVisible()
  const order = await band.locator('[data-testid^="setup-"]').evaluateAll((els) => els.map((el) => el.dataset.testid))
  expect(order).toEqual(['setup-git', 'setup-node', 'setup-dsh', 'setup-install-dsh'])
  await expect(band.getByTestId('setup-git').locator('.notice-title')).toHaveText("Git isn't installed. Agents that work in a folder need it. Get Git ↗")
  await expect(band.getByTestId('setup-node').locator('.notice-title')).toHaveText("Node.js isn't installed. Some agents need it. Get Node.js ↗")
  await expect(band.getByTestId('setup-dsh').locator('.notice-title')).toHaveText("dsh isn't installed. Agents built on it need it.")
  for (const [name, href] of [['Get Git ↗', 'https://git-scm.com/downloads'], ['Get Node.js ↗', 'https://nodejs.org']]) {
    const link = band.getByRole('link', { name, exact: true })
    await expect(link).toHaveAttribute('href', href)
    await expect(link).toHaveAttribute('target', '_blank')
    await expect(link).toHaveAttribute('rel', /noreferrer/)
  }
  await expect(band.getByTestId('setup-install-dsh')).toHaveText('Install')
  // 칩 · 툴팁 · 상자가 아니다 - 글 한 줄이고 서버가 말한 경로 · 명령줄은 어디에도 없다(툴팁에도)
  await expect(band.locator('.chip')).toHaveCount(0)
  await expect(band.locator('[title]')).toHaveCount(0)
  for (const id of ['setup-git', 'setup-node', 'setup-dsh']) await expect(band.getByTestId(id)).toHaveAttribute('data-surface', 'strip')
  const text = await band.innerText()
  for (const leak of ['--version', 'PATH', 'deepseek-harness', 'npm i -g']) expect(text).not.toContain(leak)
  // 자리 — 머리줄 바로 아래, 공급자 목록 위
  const headBox = await page.getByTestId('agent-hub-setup-back').locator('xpath=ancestor::*[contains(@class,"pane-header")][1]').boundingBox()
  const bandBox = await band.boundingBox()
  const listBox = await page.getByTestId('connect-list').boundingBox()
  expect(bandBox.y).toBeGreaterThan(headBox.y + headBox.height - 1)
  expect(listBox.y).toBeGreaterThan(bandBox.y + bandBox.height - 1)
})

test('the dsh line only appears while an agent built on dsh is registered', async ({ page }) => {
  const world = await openHome(page, { setup: { ...SETUP, dsh: DSH_MISSING }, statuses: { 'band-headless': READY } })
  await expect.poll(() => world.log).toContain('GET /api/registry/setup')
  await flushed(page)
  await expect(providersButton(page)).toHaveAccessibleName('Providers')
  await openProviders(page)
  await expect(page.getByTestId('setup-band')).toHaveCount(0)               // dsh 에이전트가 없으니 막힌 것이 아니다
})

test('without the catalog\'s install command the dsh line has no Install button', async ({ page }) => {
  await openHome(page, { roster: [DSH], setup: { ...SETUP, dsh: { ok: false, path: null, install: null } } })
  await openProviders(page)
  await expect(page.getByTestId('setup-dsh')).toBeVisible()
  await expect(page.getByTestId('setup-install-dsh')).toHaveCount(0)        // 설치 명령을 모르면 단추가 없다
  await expect(page.getByTestId('setup-dsh').getByRole('button')).toHaveCount(0)
})

// ── Test(옛 Probe) ───────────────────────────────────────────────────────

const title = (page, name) => page.getByTestId('agent-detail').getByRole('heading', { level: 1, name, exact: true })
async function runTest(page) {
  await page.getByTestId('agent-detail-more').click()
  await expect(page.getByTestId('agent-detail-test')).toHaveText('Test connection')
  await page.getByTestId('agent-detail-test').click()
}
/** 접힌 Details 를 편다 - 펴기 전에는 그 안의 글이 보이지 않는다 */
async function unfoldProbe(page, inside) {
  const details = page.getByTestId('probe-details')
  await expect(details.locator('summary')).toHaveText('Details')
  await expect(details.getByText(inside, { exact: false }).first()).toBeHidden()
  await details.locator('summary').click()
  await expect(details.getByText(inside, { exact: false }).first()).toBeVisible()
  return details
}

test('Test connection sends one test, says in one line that it works, and keeps the measured line in Details', async ({ page }) => {
  const world = await openHome(page)
  await openAgentCard(page, 'band-headless')
  await runTest(page)
  await expect(page.getByTestId('probe-headline')).toHaveText('Works · 0.5s')
  // 옛 한 줄은 접힌 Details 안이다 - 지우지 않았다
  const details = await unfoldProbe(page, 'streaming not checked')
  await expect(details).toContainText('measured · -p {prompt} · streaming not checked · resume not checked · 0.5s · "NABLA_PROBE_OK"')
  expect(world.probes).toEqual(['band-headless'])
  // 닫으면 걷히고 초점은 상세의 제목이다
  await page.getByTestId('probe-result').getByRole('button', { name: 'Dismiss', exact: true }).click()
  await expect(page.getByTestId('probe-result')).toHaveCount(0)
  await expect(title(page, 'Band Headless')).toBeFocused()
})

test('Test connection started from the top bar of a scrolled page shows that it runs, and its result', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 600 })
  await openHome(page)
  await openAgentCard(page, 'band-headless')
  await openAdvanced(page)
  await expect.poll(() => page.getByTestId('agent-detail').evaluate((el) => { el.scrollTop = el.scrollHeight; return el.scrollTop })).toBeGreaterThan(150)
  await page.getByTestId('agent-detail-more').click()
  await page.getByTestId('agent-detail-test').dispatchEvent('click')             // click() 은 누르기 전에 화면을 스스로 끌어올려 이 결함을 가린다
  await expect(page.getByTestId('probe-headline')).toBeInViewport({ ratio: 1 })
})

// ACP 프로브의 재개는 프로토콜의 능력 선언을 읽은 값이다 — null 은 "안 쟀다" 가 아니라 "안 된다" 이고, 같은 결과의 경고와 같은 말을 해야 한다
test('An ACP test without session reopen says no resume, not unchecked', async ({ page }) => {
  await openHome(page, { probe: {
    ok: true, transport: 'acp', headless: { args: ['--acp'] }, stream: { format: 'acp', args: [] }, resume: null,
    seconds: 0.5, answer: 'NABLA_PROBE_OK',
    warnings: ['resume: the agent cannot reopen a session — sessions will restart each turn'],
  } })
  await openAgentCard(page, 'band-headless')
  await runTest(page)
  await expect(page.getByTestId('probe-headline')).toHaveText('Works · 0.5s')
  const details = await unfoldProbe(page, 'measured · --acp · stream acp · no resume')
  await expect(details).not.toContainText('resume not checked')
  await expect(details).toContainText('the agent cannot reopen a session — sessions will restart each turn')
})

test('A failed test says Didn\'t work, keeps the whole reason in Details, and Test again runs another one', async ({ page }) => {
  const reason = `the CLI exited with code 2 ${'x'.repeat(120)}\nsecond line that only Details shows`
  const world = await openHome(page, { probe: { ok: false, reason, seconds: 1.2 } })
  await openAgentCard(page, 'band-headless')
  await runTest(page)
  const result = page.getByTestId('probe-result')
  await expect(page.getByTestId('probe-headline')).toHaveText("Didn't work")
  await expect(result).toHaveAttribute('role', 'alert')
  const details = await unfoldProbe(page, 'second line that only Details shows')
  await expect(details).toContainText('probe failed')
  await expect(details).toContainText('x'.repeat(120))
  expect(await result.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0)       // 이어진 긴 글도 상자 안에서 줄이 바뀐다

  world.probe = PROBED
  await result.getByRole('button', { name: 'Test again', exact: true }).click()
  await expect(page.getByTestId('probe-headline')).toHaveText('Works · 0.5s')
  await expect(result.getByRole('button', { name: 'Test again', exact: true })).toHaveCount(0)
  await expect(title(page, 'Band Headless')).toBeFocused()                   // 누른 단추가 사라졌다 - 초점은 상세의 제목이다
  expect(world.probes).toEqual(['band-headless', 'band-headless'])
})

// ── 상세: 사람 말 위, 선언은 접힌 Technical details ───────────────────────

// 보존된 실측과 미측정을 가른다 — `resume: null` 은 예전 프로브가 "재개 안 됨" 으로 잰 값이고, 키가 없을 때만 not measured 다
const valueOf = (scope, key) => scope.getByText(key, { exact: true }).locator('xpath=following-sibling::div[1]')
for (const [label, engine, streaming, resume] of [
  ['a measured no-resume stays "no"', { stream: { format: 'text', args: [] }, resume: null }, 'text · previous measurement, not checked by Test', 'no'],
  ['capabilities never measured read "not measured"', {}, 'not measured', 'not measured'],
]) {
  test(`Agent detail: ${label}`, async ({ page }) => {
    await openHome(page, { roster: [{ ...HEADLESS, engine: { model_id: 'band-model', headless: { args: ['-p', '{prompt}'] }, ...engine } }] })
    await openAgentCard(page, 'band-headless')
    const tech = await openAdvanced(page, 'agent-technical-details')
    await expect(valueOf(tech, 'Streaming')).toHaveText(streaming)
    await expect(valueOf(tech, 'Resume')).toHaveText(resume)
  })
}

test('Agent detail speaks plainly and keeps the declaration - paths, commands, ids - in one folded Technical details', async ({ page }) => {
  await openHome(page, {
    roster: [{ ...HEADLESS, engine: { model_id: 'band-model', command: 'band-cli', args: ['--flag'], headless: { args: ['-p', '{prompt}'] } } }],
    statuses: { 'band-headless': { installed: true, path: 'C:\\tools\\band-cli.exe', logged_in: true, key: 'not_needed', email: 'band@example.test',
      readiness: { state: 'ready', reason: 'Signed in as band@example.test · checked just now' } } },
  })
  await openAgentCard(page, 'band-headless')
  const detail = page.getByTestId('agent-detail')
  await expect(title(page, 'Band Headless')).toBeVisible()
  // 머리 — 이름 · 상태 낱말 · 계정. `{id} · {runtime}` 줄은 없다
  await expect(page.getByTestId('agent-detail-status')).toHaveText('Ready')
  await expect(page.getByTestId('agent-detail-account')).toHaveAttribute('data-shown', 'false')   // 메일은 가린 글이다(D703)
  expect(await page.content()).not.toContain('band@example.test')
  await page.getByTestId('agent-detail-account-toggle').click()
  await expect(page.getByTestId('agent-detail-account')).toContainText('band@example.test')
  // 펴기 전 — 막힌 것이 없으니 띠도 상태 묶음도 없고, 선언의 낱말과 값은 한 글자도 없다
  for (const id of ['agent-problem', 'agent-status-card', 'agent-key-row']) await expect(page.getByTestId(id)).toHaveCount(0)
  const declared = ['Headless argv', 'Command', 'Runtime', 'Agent ID', 'Status detail', 'Installed path']
  for (const key of declared) await expect(detail.getByText(key, { exact: true })).toHaveCount(0)
  for (const value of ['band-cli', 'band-headless', '{prompt}']) await expect(detail).not.toContainText(value)

  // Connection — 사람 말 값(경로 없음). 구독형은 키 줄이 없다
  const connection = await openAdvanced(page, 'agent-connection')
  await expect(page.getByTestId('agent-installed')).toContainText('Yes')
  await expect(page.getByTestId('agent-logged-in')).toContainText('Signed in as')
  await expect(page.getByTestId('agent-logged-in').getByRole('button', { name: 'Show email' })).toBeVisible()
  await expect(connection).not.toContainText('band@example.test')
  await expect(connection).not.toContainText('band-cli.exe')
  await expect(page.getByTestId('agent-key-state')).toHaveCount(0)

  // 선언은 접혀 있다
  const tech = page.getByTestId('agent-technical-details')
  await expect(tech.locator('summary').first()).toHaveText('Technical details')
  await expect(tech).not.toHaveAttribute('open')
  for (const key of declared) await expect(tech.getByText(key, { exact: true })).toBeHidden()
  await openAdvanced(page, 'agent-technical-details')
  await expect(valueOf(tech, 'Command')).toHaveText('band-cli --flag')
  await expect(valueOf(tech, 'Headless argv')).toHaveText('-p {prompt}')
  await expect(valueOf(tech, 'Runtime')).toHaveText('cli')
  await expect(valueOf(tech, 'Agent ID')).toHaveText('band-headless')
  await expect(valueOf(tech, 'Installed path')).toHaveText('C:\\tools\\band-cli.exe')      // 설치 경로는 접힌 안에 그대로 있다
  // 서버 문장은 그대로 서되 그 속의 메일만 가린 글이다(D703 - PrivateInline)
  const reason = page.getByTestId('agent-status-detail')
  await expect(reason).toContainText('· checked just now')
  await expect(reason).not.toContainText('band@example.test')
  await reason.getByRole('button', { name: 'Show email' }).click()
  await expect(reason).toContainText('Signed in as band@example.test · checked just now')
})

const API = agent('band-api', 'Band API', { runtime: 'openai_compat', engine: { model_id: 'band-model', api_key_env: 'BAND_API_KEY' }, capabilities: { permission: 'unenforced' } })
const KEY_MISSING = { installed: true, logged_in: null, key: 'missing' }

test('A missing key is asked for in the page and reads Missing, never the variable name, and the unenforced permission warning stays on screen', async ({ page }) => {
  await openHome(page, { roster: [API], statuses: { 'band-api': KEY_MISSING } })
  await openAgentCard(page, 'band-api')
  const detail = page.getByTestId('agent-detail')
  await expect(page.getByTestId('agent-problem').locator('.notice-title')).toHaveText('Add an API key to use this agent.')
  await expect(page.getByTestId('agent-permission-note')).toBeVisible()      // 권한 다이얼이 닿지 않는다는 말은 접지 않는다
  await expect(page.getByTestId('agent-permission-note')).toContainText('Set by the agent itself')
  await page.getByTestId('agent-key-add').click()
  const field = page.getByTestId('agent-key-row').getByLabel('API key value')
  await expect(field).toBeFocused()
  await expect(field).toHaveAttribute('type', 'password')
  await expect(field).toHaveAttribute('placeholder', 'Paste the key value')
  await expect(page.getByTestId('agent-key-row').getByRole('button', { name: 'Save', exact: true })).toBeDisabled()     // 빈 값은 저장하지 않는다

  await openAdvanced(page, 'agent-connection')
  await expect(page.getByTestId('agent-key-state')).toContainText('Missing')
  await expect(detail).not.toContainText('BAND_API_KEY', { useInnerText: true })
  await openAdvanced(page, 'agent-technical-details')
  await expect(page.getByTestId('agent-technical-details')).toContainText('BAND_API_KEY · missing')   // 변수 이름은 접힌 안에 있다
})

// 고치는 칸은 창이 아니라 띠 아래에서 열린다(D699 1) - 연 단추 · 닫은 단추가 사라지는 전환이라, 초점이 body 로 떨어지면 키보드는 화면 맨 위에서 다시 시작한다
const NOT_INSTALLED = { installed: false, logged_in: null, key: 'not_needed',
  setup: { harness_id: 'claude', name: 'Claude Code', install: 'npm install -g example-cli', update: null, guide: 'https://example.test/setup' } }
const SIGNED_OUT = { installed: true, logged_in: false, login_available: true, key: 'not_needed', readiness: { state: 'offline', reason: 'Not signed in', source: 'login', at: null } }
for (const [what, one, status, open, card, close] of [
  ['the key field', API, KEY_MISSING, 'agent-key-add', 'agent-key-row', 'Cancel'],
  ['the install card', HEADLESS, NOT_INSTALLED, 'setup-detail-band-headless', 'install-card', 'Cancel'],
  ['a sign-in that could not start', HEADLESS, SIGNED_OUT, 'login-detail-band-headless', 'sign-in-card', 'Close'],     // 시작하지 못한 카드의 단추만 Close 다
]) {
  test(`opening and closing ${what} by keyboard keeps the focus on the page of the agent`, async ({ page }) => {
    await openHome(page, { roster: [one], statuses: { [one.id]: status } })
    await stubLoginTerminal(page, { fail: { status: 500, detail: 'the terminal is down in this fixture' } })
    await openAgentCard(page, one.id)
    const inPage = page.getByTestId('agent-detail').locator(':focus')
    await page.getByTestId(open).focus()
    await page.keyboard.press('Enter')
    const box = page.getByTestId(card)
    const leave = box.getByRole('button', { name: close, exact: true })
    await expect(leave).toBeVisible()
    await expect(inPage, 'opened').toHaveCount(1)
    await leave.focus()
    await page.keyboard.press('Enter')
    await expect(box).toHaveCount(0)
    await expect(inPage, 'closed').toHaveCount(1)
  })
}

// ── Rescan ───────────────────────────────────────────────────────────────

// Setup 을 못 읽어도(500) Rescan 은 누를 수 있는 자리에 있다 — 같은 시험을 두 경우로
for (const [what, setup] of [['the Setup read working', SETUP], ['the Setup read failing', null]]) {
  test(`Rescan sends one adopt-all and says Nothing new on this computer, with ${what}`, async ({ page }) => {
    const world = await openHome(page, { setup })
    expect(world.adopts).toEqual([{}])                         // 앱이 열릴 때의 한 번뿐 — Rescan 은 저절로 돌지 않는다
    const from = world.log.length
    await (await rescanItem(page)).click()
    await expect(page.getByRole('menu')).toHaveCount(0)        // 고르면 메뉴가 닫히고 초점은 ⋯ 에 남는다
    await expect(more(page)).toBeFocused()
    // 들인 것이 없다 — dsh 의 예상된 오류는 띄우지 않는다
    await expect(page.getByTestId('toast').locator('.notice-title')).toHaveText('Nothing new on this computer')
    await expectRescanReady(page)
    expect(world.adopts).toEqual([{}, {}])                     // 확인(confirm)은 보내지 않는다 — 사람 없이 도는 길과 같은 신뢰 규칙
    await expect.poll(() => rescanOrder(world.log.slice(from))).toBe('ok')
  })
}

// 빈 로스터(첫 실행)의 Rescan — 위 시험은 카드가 하나 있어 카드 상태가 들어온 뒤의 다시 읽기([statuses] 효과)가 Setup 을 따로 읽으므로, rescan() 이 Setup 을 안 읽거나
// 스캔보다 먼저 읽어도 차례가 맞아 보인다. 카드가 없으면 막힌 것을 새로 고치는 것은 rescan() 의 loadSetup() 하나다(설계 §5.2 "로스터가 비어도 명시적으로" — 앱을 켠 채 깐 git 이
// 보이는 길). 스캔과 Setup 을 한꺼번에 내보내면 들어온 차례만 보는 rescanOrder 가 놓치므로, Rescan 의 스캔을 붙들어 둔 동안 Setup 읽기가 나가지 않는지 따로 본다.
// 사람이 이 일을 보는 자리는 Providers 의 띠다(그 머리의 다시 찾기)
test('Rescan with an empty roster reads the setup again after the scan, so git installed meanwhile clears its warning', async ({ page }) => {
  const world = await openHome(page, { roster: [], setup: { ...SETUP, git: GIT_MISSING } })
  await openProviders(page)
  const [rescan, blocked] = [page.getByTestId('setup-rescan'), page.getByTestId('setup-git')]
  await expect(blocked).toBeVisible()                          // 진입의 Setup 읽기가 들어왔다
  let releaseScan
  world.holdScan = new Promise((resolve) => { releaseScan = resolve })
  const from = world.log.length
  await rescan.click()
  // Rescan 의 스캔(등록 · 로스터 뒤의 것)이 들어와 붙들렸다
  await expect.poll(() => rescanSteps(world.log.slice(from)).scan).toBeGreaterThanOrEqual(0)
  world.setup = SETUP                                          // 그사이 git 을 깔았다 — 여기까지 나간 Setup 읽기는 모두 옛 값을 받았다
  await flushed(page)                                          // 스캔과 함께(또는 먼저) 떠난 Setup 읽기가 있었다면 이미 닿았다
  const sinceRescan = world.log.slice(from)
  expect(sinceRescan.slice(rescanSteps(sinceRescan).adopt)).not.toContain('GET /api/registry/setup')
  await expect(page.getByTestId('setup-checked')).toHaveText('Checking…')
  await expect(rescan).toBeDisabled()
  await expect(blocked).toBeVisible()

  releaseScan()
  await expect(blocked).toHaveCount(0)
  await expect(page.getByTestId('setup-band')).toHaveCount(0)
  await expect(page.getByTestId('toast').locator('.notice-title')).toHaveText('Nothing new on this computer')
  await expect(rescan).toBeEnabled({ timeout: 20_000 })
  expect(world.adopts).toEqual([{}, {}])
  expect(rescanOrder(world.log.slice(from))).toBe('ok')
})

// 앱이 열릴 때의 자동 등록이 도는 동안(설계 §5.3 · §5.2, D498) — Rescan 은 같은 바쁨이라 두 번째 adopt-all 을 내보내지 않는다.
// 새 뿌리의 첫 adopt-all 은 인증 프로브(수 초)를 기다리므로 첫 실행에 사람이 실제로 만나는 때다
test('while the adopt-all from opening the app runs, Rescan waits for it and sends no second one', async ({ page }) => {
  let releaseAdopt
  const world = await stubBand(page, { roster: [], holdAdopt: new Promise((resolve) => { releaseAdopt = resolve }) })
  await openAgents(page)                                       // adopt-all 은 앱이 열릴 때 이미 떠서 붙들려 있다(탭을 여는 것이 부르지 않는다)
  await expect.poll(() => world.adopts.length, { timeout: 20_000 }).toBe(1)
  const rescan = await rescanItem(page)
  await expect(rescan).toHaveText('Rescanning…')
  await expect(rescan).toBeDisabled()
  // 막힌 항목에도 키보드는 닿지만(보조기기가 읽는다) 고를 수는 없다 - 눌러도 메뉴가 열린 채고 두 번째 등록이 떠나지 않는다
  await page.keyboard.press('End')
  await expect(rescan).toBeFocused()
  await page.keyboard.press('Enter')
  await flushed(page)
  await expect(rescan).toBeVisible()
  expect(world.adopts).toHaveLength(1)

  releaseAdopt()
  await expect(rescan).toHaveText('Rescan this computer')      // 열린 메뉴의 항목이 그대로 풀린다
  await expect(rescan).toBeEnabled()
  await expect(page.getByTestId('agents-empty')).toHaveText('No providers connected')
  expect(world.adopts).toHaveLength(1)
})

test('a Rescan that registers agents says Added with a name or a count, and a failed one says so in one line', async ({ page }) => {
  const world = await openHome(page, { roster: [], statuses: { 'band-new': READY }, engine: {} })
  const toast = page.getByTestId('toast').locator('.notice-title')
  const empty = page.getByTestId('agents-empty')
  await expect(empty).toHaveText('No providers connected')
  world.adopt = [{ added: [base('band-new', 'Band New')], skipped: [], errors: [], disabled_models: ['band-model'] }]
  await (await rescanItem(page)).click()
  await expect(toast).toHaveText('Added Band New · 1 needs review')
  // 로스터를 다시 읽었다 — 들어온 것은 공급자라 홈에 카드가 서지 않고(D769), 이제 이어진 공급자가 있다고 빈 줄이 바뀐다
  await expect(empty).toHaveText('No custom agents yet')
  await expect(page.locator('.agent-card')).toHaveCount(0)
  await expectRescanReady(page)

  world.adopt = [{ added: [base('band-two', 'Band Two'), base('band-three', 'Band Three')], skipped: [], errors: [], disabled_models: [] }]
  await (await rescanItem(page)).click()
  await expect(toast).toHaveText('Added 2 agents')             // 이름 목록은 싣지 않는다
  await expectRescanReady(page)

  world.adopt = [{ status: 500, json: { detail: 'the harness catalog could not be read' } }]
  await (await rescanItem(page)).click()
  await expect(toast).toHaveText("Couldn't rescan")
  await expect(page.getByTestId('toast')).toHaveAttribute('role', 'alert')
  await expectRescanReady(page)
  expect(world.adopts).toHaveLength(4)
})

// ── 홈의 Agents 묶음 ─────────────────────────────────────────────────────

test('the list heading is Agents with no count and no subtitle', async ({ page }) => {
  await openHome(page, { roster: [HEADLESS, PTY] })
  const heading = page.getByTestId('agents-heading')
  await expect(heading).toHaveText('Agents')
  await expect(page.getByTestId('agent-grid').locator('.agent-card')).toHaveCount(2)      // 개수는 걷었다 - 카드 둘이 그대로 보인다
  await expect(page.getByText('Registered here, used in teams.')).toHaveCount(0)
  await expect(page.getByTestId('agents-view')).toHaveCount(0)              // 보기 전환은 없다 - 카드뿐이다(D631)
  await expect(page.getByTestId('agents-first-note')).toHaveCount(0)        // 폴더 신뢰 안내도 없다 - PTY 로 도는 에이전트가 있어도
})

// ── 방금 만든 에이전트 ───────────────────────────────────────────────────

// 만들면 그 상세가 열리고 토스트가 알린다. 홈의 그 카드는 만든 때부터 2초 동안 파랗다(lib/justAdded.js) - 시계를 멈추고 재어 PC 의 빠르기에 흔들리지 않는다
const CLAUDE = { ...base('claude-code', 'Claude Code'), harness_id: 'claude', harness_name: 'Claude', engine: { command: 'claude', model_id: 'claude-code' },
  provenance: { source: 'harness-catalog', made_as: 'base' } }
const made = (id, name) => agent(id, name, { harness_id: 'claude', source: 'user', engine: { model_id: 'claude-code' }, provenance: { source: 'form', made_as: 'custom' } })
const ringed = (page) => page.locator('[data-just-added="true"]')
const cardOf = (page, id) => page.locator(`.agent-card[data-agent-id="${id}"]`)
async function pauseClock(page) {
  const now = Date.now()
  await page.clock.install({ time: now })
  await page.clock.pauseAt(now + 60_000)                       // 깐 시계는 이미 가고 있어 지금으로는 멈추지 못한다
}
/** 홈 머리의 New agent → 직접 만들기 → 이름만 적고 Create */
async function createAgent(page, name) {
  await page.getByTestId('agents-add').click()
  await page.getByTestId('assisted-create-dialog').getByTestId('assisted-create-manual').click()
  const form = page.getByTestId('specialized-agent-form')
  await form.getByTestId('specialized-name').fill(name)
  await form.getByTestId('specialized-create').click()
  await expect(form).toHaveCount(0)
}

test('a freshly created agent opens its page, is announced once, and its card on the home is rung blue for two seconds', async ({ page }) => {
  const engine = { agentId: 'release-notes' }
  const world = await openHome(page, { roster: [CLAUDE, HEADLESS], statuses: { 'claude-code': READY, 'band-headless': READY, 'release-notes': READY, 'bug-triage': READY }, engine })
  const toast = page.getByTestId('toast')
  await pauseClock(page)
  await expect(ringed(page)).toHaveCount(0)
  world.roster = [...world.roster, made('release-notes', 'Release notes')]   // 만들기 뒤의 다시 읽기가 그 편을 본다
  await createAgent(page, 'Release notes')
  await expect(title(page, 'Release notes')).toBeVisible()
  await expect(toast.locator('.notice-title')).toHaveText('Added Release notes')

  await backToHub(page)
  await expect(cardOf(page, 'release-notes')).toHaveAttribute('data-just-added', 'true')
  await expect(cardOf(page, 'release-notes')).toHaveCSS('outline-width', '2px')
  await expect(ringed(page)).toHaveCount(1)
  await page.clock.runFor(1_900)
  await flushed(page)
  await expect(ringed(page)).toHaveCount(1)
  await page.clock.runFor(200)                                 // 2초 뒤 거둔다
  await expect(ringed(page)).toHaveCount(0)
  await page.clock.runFor(6_000)
  await expect(toast).toHaveCount(0)
  // 홈과 상세를 오가도 다시 알리지 않는다
  await openAgentCard(page, 'release-notes')
  await backToHub(page)
  await flushed(page)
  await expect(ringed(page)).toHaveCount(0)
  await expect(toast).toHaveCount(0)

  // 다음에 만든 것도 그 카드 하나만 두른다
  engine.agentId = 'bug-triage'
  world.roster = [...world.roster, made('bug-triage', 'Bug triage')]
  await createAgent(page, 'Bug triage')
  await expect(title(page, 'Bug triage')).toBeVisible()
  await expect(toast.locator('.notice-title')).toHaveText('Added Bug triage')
  await backToHub(page)
  await expect(ringed(page)).toHaveCount(1)
  await expect(cardOf(page, 'bug-triage')).toHaveAttribute('data-just-added', 'true')
})

// 만들기는 됐는데 로스터가 아직 그 편을 모르는 판(다른 창이 지웠다 · 서버가 늦다) - 없는 카드를 알리지 않고, 한참 뒤에 나타나도 지난 일을 새 일처럼 말하지 않는다
test('a created agent the roster does not list rings nothing, and is not announced when it turns up much later', async ({ page }) => {
  const world = await openHome(page, { roster: [CLAUDE, HEADLESS], statuses: { 'claude-code': READY, 'band-headless': READY, 'release-notes': READY }, engine: { agentId: 'release-notes' } })
  await pauseClock(page)
  const from = world.log.length
  await createAgent(page, 'Release notes')
  // 만들기의 끝맺음은 목록을 다 읽은 뒤에 온다 - 스캔을 보내고 같은 자리에서 알린다. 그때부터 15초가 새 일이다
  await expect.poll(() => { const log = world.log.slice(from); return log.lastIndexOf('GET /api/registry/roster/scan') - log.indexOf('POST /api/engine/agents') },
    { timeout: 20_000 }).toBeGreaterThan(0)
  await flushed(page)
  await expect(page.getByTestId('agent-hub-overview')).toBeVisible()          // 열 상세가 없다 - 홈에 남는다
  await expect(ringed(page)).toHaveCount(0)
  await expect(page.getByTestId('toast')).toHaveCount(0)

  await page.clock.runFor(15_000)
  world.roster = [...world.roster, made('release-notes', 'Release notes')]
  await (await rescanItem(page)).click()
  await expect(cardOf(page, 'release-notes')).toBeVisible()
  await expect(page.getByTestId('toast').locator('.notice-title')).toHaveText('Nothing new on this computer')
  await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
  await expect(ringed(page)).toHaveCount(0)
})
