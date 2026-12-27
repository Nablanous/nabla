// 계정 메일의 경계(D703) - 바깥 표면(Agent Hub 사이드바 줄 · 레일의 쟁반과 툴팁 · 레일이 여는 사용량 창)에는 메일 글자가 한 번도 없고,
// 안쪽 표면(에이전트 상세 · Usage 탭)은 가린 글로 서서 눈 단추를 눌러야 메일이 선다. 가린 동안에는 DOM 에도 없으므로 `page.content()` 전체로 잰다.
// 실제 로그인 · 파일 · 모델 호출 없이 로스터 · 상태 · 사용량 응답을 흉내 낸다. 메일은 지어낸 값이다.
import { test, expect } from './nablaTest.js'
import { leaveConnectAdvanced, openConnectAdvanced, openConnectAgents, openSettingsSection, pickProvider, pickTab, railItem } from './frame.js'
import { engineRow, engineStatus, stubEngineAgents, stubEngineChat } from './engineFixture.js'
import { openAddAgent } from './addAgent.js'
import { backToHub, openAgentCard } from './agentHub.js'
import { openAdvanced, stubAgentsTab } from './agentsTab.js'

const EMAIL = 'cursor.owner@example.com'
const EMAIL_B = 'kqm@rvnzhp.xsb'
const LABELED_EMAIL = 'label.leak@example.com'
const ENGINE_EMAIL = 'engine.seat@example.com'
const IDN_EMAIL = 'owner@例子.公司'
const QUOTED_EMAIL = '"o connor"@example.com'
const HYPHEN_EMAIL = 'owner@1.2.3-mail.example.com'
const ATEXT_EMAIL = '=@example.test'                  // 로컬 부분이 atext 한 글자뿐인 주소
const ATEXT_LOCAL_EMAIL = 'support=eu@example.test'
const NOTE_EMAIL = 'status.note@example.com'
const CONNECT_EMAIL = 'relay.owner@example.com'
const MODEL_EMAIL = 'model.name@example.com'          // 엔진이 모델 이름으로 보고한 주소
const at = (ms) => new Date(Date.now() + ms).toISOString()
const unknown = () => ({ calls: 0, tokens_total: null, measured_tokens: 0, estimated_tokens: 0, measured_calls: 0, estimated_calls: 0, unknown_calls: 0 })
const agents = [
  { id: 'cursor', name: 'Cursor', runtime: 'cli', provider_id: 'cursor', engine: { command: 'cursor-agent' } },
  { id: 'cursor-labeled', name: `Cursor · ${LABELED_EMAIL}`, runtime: 'cli', provider_id: 'cursor', engine: { command: 'cursor-agent' } },
  { id: 'kimi', name: 'Kimi', runtime: 'cli', provider_id: 'kimi', engine: { command: 'kimi' } },
  { id: 'hermes', name: 'Hermes', runtime: 'cli', engine: { command: 'hermes' } },
  { id: 'api-test', name: 'API Agent', runtime: 'openai_compat', engine: { model_id: 'api-test' } },
]
const weekly = (percent) => [{ id: 'weekly', label: 'Weekly', percent, resets_at: at(26 * 3_600_000 + 30_000) }]

async function stub(page) {
  await page.route('**/api/registry/roster', (route) => route.fulfill({ json: agents }))
  await page.route('**/api/registry/roster/adopt-all', (route) => route.fulfill({ json: { added: [], errors: [] } }))
  await page.route('**/api/registry/roster/*/status*', (route) => {
    const id = new URL(route.request().url()).pathname.split('/').at(-2)
    const email = id === 'cursor' ? EMAIL : id === 'cursor-labeled' ? EMAIL_B : null
    return route.fulfill({ json: { id, installed: true, logged_in: true, key: 'not_needed',
      email, identity_kind: id === 'hermes' ? 'api_key' : 'unknown',
      readiness: { state: 'ready', reason: email ? `Signed in as ${email}` : 'Signed in' } } })
  })
  await page.route('**/api/usage*', (route) => route.fulfill({ json: {
    as_of: new Date().toISOString(), providers: {}, local: { by_model: {}, by_agent: {}, days: [] },
    accounts: [
      { id: 'cursor', vendor: 'cursor', default: true, label: null, email: EMAIL, plan: 'Pro', status: 'ok', as_of: at(0), windows: weekly(34) },
      { id: 'cursor:work', vendor: 'cursor', default: false, label: null, email: 'second.seat@example.com', plan: 'Pro', status: 'ok', as_of: at(0), windows: weekly(12) },
      { id: 'kimi', vendor: 'kimi', default: true, label: null, email: null, plan: null, status: 'ok', as_of: at(0), windows: weekly(20) },
    ],
    agents: agents.map((a) => ({ ...a, email: a.id === 'cursor' ? EMAIL : null, account_id: a.provider_id || null,
      quota: { known: false, fresh: false, windows: [] }, local: { today: unknown(), total: unknown() } })),
  } }))
  const used = { turns: 1, tokens: 10, cost_usd: null, cost_reason: 'subscription' }
  await page.route('**/api/usage/summary*', (route) => route.fulfill({ json: {
    engine: { reporting: true, configured: true }, totals: used, days: [], breakdown: { model: [{ ...used, id: MODEL_EMAIL, name: MODEL_EMAIL }] },
  } }))
}

const noEmail = async (page) => {
  const html = await page.content()
  expect(html).not.toContain(EMAIL)
  expect(html).not.toContain(EMAIL_B)
  expect(html).not.toContain(LABELED_EMAIL)
  expect(html).not.toContain('second.seat@example.com')
  for (const email of [ENGINE_EMAIL, IDN_EMAIL, NOTE_EMAIL, CONNECT_EMAIL, MODEL_EMAIL, HYPHEN_EMAIL, ATEXT_EMAIL, ATEXT_LOCAL_EMAIL]) expect(html).not.toContain(email)
  // 따옴표 로컬 부분은 글 마디에는 그대로, 속성 값에는 `&quot;` 로 직렬화된다 - 두 꼴 다 없어야 한다
  expect(html).not.toContain('connor"@example.com')
  expect(html).not.toContain('connor&quot;@example.com')
}

// Chat 엔진만 아는 에이전트(engineOnly) 하나 - 엔진이 알린 이름(`name`)과 상태 문장(`message`)에 계정 메일이 실릴 수 있다
async function stubEngineOnly(page, { name = ENGINE_EMAIL, message = null } = {}) {
  await stubEngineChat(page, { statuses: [engineStatus()] })
  await stubEngineAgents(page)
  await page.route((url) => url.pathname === '/api/engine/engines', (route) => route.fulfill({ json: {
    engine: { state: 'ready', code: null, message: null }, runningKnown: true, keepAwake: null,
    engines: [{ instanceId: 'codex_seat', driver: 'codex', account: 'added', name, useInChat: true, enabled: true, agents: [], engineOnly: true,
      instance: { installed: true, version: '1.0.0', status: 'ready', message, auth: 'authenticated', authLabel: 'ChatGPT Plus',
        signInInChat: false, running: false, listed: true, pendingEnabled: null } }],
    agents: {},
  } }))
}

test('Agent Hub rows, the rail tray, its tooltips and the Usage window never carry an account email', async ({ page }) => {
  await stub(page)
  await page.goto('/')
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  await expect(page.getByTestId('agent-row-cursor')).toBeVisible()
  await expect(page.getByTestId('agent-row-kimi')).toBeVisible()
  await noEmail(page)
  // 레일 - 쟁반을 펼치면 칸마다 고리 하나이고 글자가 없다. 같은 벤더의 두 계정은 메일이 아니라 default · 순번으로 갈린다
  await page.getByTestId('usage-strip-toggle').click()
  await expect(page.getByTestId('usage-strip-cursor')).toHaveAttribute('aria-label', /^Cursor \(default\): 34% used · resets in /)
  await expect(page.getByTestId('usage-strip-cursor:work')).toHaveAttribute('aria-label', /^Cursor \(2\): 12% used · resets in /)
  await expect(page.getByTestId('usage-account-caption')).toHaveCount(0)
  await page.getByTestId('usage-strip-cursor').hover()
  await expect(page.getByTestId('rail-tooltip')).toContainText('Cursor (default)')
  await noEmail(page)
  // 사용량 창 - 계정 줄도 에이전트 줄의 툴팁도 모델 줄도 메일이 아니다
  await page.mouse.move(800, 200)
  await page.getByTestId('sidebar-usage-trigger').click()
  await expect(page.getByTestId('usage-popover-row-cursor')).toContainText('Cursor (default)')
  await expect(page.getByTestId('usage-agent-row-cursor')).toBeVisible()
  await expect(page.getByTestId('usage-models-table')).toContainText('Unknown model')
  await noEmail(page)
})

for (const [kind, name] of [['an email', ENGINE_EMAIL], ['an internationalized email', IDN_EMAIL], ['a quoted-local-part email', QUOTED_EMAIL],
  ['an email on a numbered hyphen domain', HYPHEN_EMAIL], ['an email whose local part is one atext character', ATEXT_EMAIL],
  ['an email with atext inside its local part', ATEXT_LOCAL_EMAIL]]) {
  test(`an engine-only agent that the engine names with ${kind} gets a safe name in its Providers row, its pane and their controls`, async ({ page }) => {
    await stub(page)
    await stubEngineOnly(page, { name })
    await page.goto('/')
    // D705 - 엔진 전용 에이전트는 Agent Hub › Providers 의 한 줄이다
    const setup = await openConnectAgents(page)
    const row = setup.getByTestId('connect-pick-other-engine-codex_seat')
    await expect(row).toBeVisible()
    await expect(row.locator('.list-row-title')).toHaveText('codex_seat')      // 메일뿐인 이름은 instance id 로 선다
    const pane = await pickProvider(setup, 'other-engine-codex_seat')
    await expect(pane.getByRole('heading', { level: 2 })).toHaveText('codex_seat')
    await expect(pane.getByRole('switch')).toHaveAccessibleName('Turn off codex_seat in Chat')
    await expect(pane.getByTestId('connect-other-engine-codex_seat-open')).toHaveAccessibleName('Open agent page for codex_seat')
    await noEmail(page)
  })
}

// Codex 재확인 #4 P2 - 설치 표(`/api/agent-catalog`)가 늦어도 이미 들인 공급자까지 기다리게 하지 않는다. 줄은 아래로만 늘어(D740) 나머지는 표를 읽은 뒤 그 아래에 선다
test('a slow install table never holds back the providers Nabla already has, and names stay safe before and after it', async ({ page }) => {
  await stub(page)
  const known = [...agents, { id: 'claude', name: 'Claude Code', harness_id: 'claude', runtime: 'cli', enabled: true, agent_class: 'base', engine: { command: 'claude' } }]
  await page.route('**/api/registry/roster', (route) => route.fulfill({ json: known }))
  await stubEngineOnly(page)
  let release
  const held = new Promise((resolve) => { release = resolve })
  let served = false
  await page.route('**/api/agent-catalog**', async (route) => {
    await held
    served = true
    await route.fulfill({ json: { installed: [], available: [], logins: {}, distros: [] } })
  })
  await page.goto('/')
  const setup = await openConnectAgents(page)
  const claude = setup.getByTestId('connect-pick-sub-claude')
  const row = setup.getByTestId('connect-pick-other-engine-codex_seat')
  await expect(claude).toContainText('Signed in')
  await expect(setup.getByTestId('connect-checking')).toBeVisible()
  await expect(row).toHaveCount(0)
  expect(served).toBe(false)
  await noEmail(page)
  release()
  await expect(row.locator('.list-row-title')).toHaveText('codex_seat')
  await expect(claude).toBeVisible()
  await expect(setup.getByTestId('connect-checking')).toHaveCount(0)
  await noEmail(page)
})

for (const name of ['codex@0.120.0', 'codex@0.120.0-beta', 'codex@0.120.0-beta.1', 'codex@0.120.0-rc.1', 'pkg@1.2.3-rc.1+build.4',
  'codex@0.120.0+build.1', 'codex@0.120.0-beta.preview+build.4', 'Codex [codex@0.120.0]', '(codex@0.120.0-beta.1)']) {
  test(`an engine-only agent named ${name} keeps its whole name in Providers`, async ({ page }) => {
    await stub(page)
    await stubEngineOnly(page, { name })
    await page.goto('/')
    const setup = await openConnectAgents(page)
    await expect(setup.getByTestId('connect-pick-other-engine-codex_seat').locator('.list-row-title')).toHaveText(name)   // 판 번호는 주소가 아니다 - 앞 라벨만 떼어 `.0` · `.1` 을 남기지 않는다
    const pane = await pickProvider(setup, 'other-engine-codex_seat')
    await expect(pane.getByTestId('connect-other-engine-codex_seat-open')).toHaveAccessibleName(`Open agent page for ${name}`)
  })
}

for (const [kind, email] of [['a quoted local part', QUOTED_EMAIL], ['an IPv4 address literal', 'owner@[192.0.2.1]'],
  ['an IPv6 address literal', 'owner@[IPv6:2001:db8::1]'], ['a lowercase ipv6 address literal', 'owner@[ipv6:2001:db8::1]'],
  ['an address on a numbered hyphen domain', HYPHEN_EMAIL]]) {
  test(`${kind} in a server sentence is hidden like any other address until the eye button`, async ({ page }) => {
    await stub(page)
    await stubEngineOnly(page, { name: 'Codex Work', message: `Signed in as ${email}` })
    await page.goto('/')
    await (await pickProvider(await openConnectAgents(page), 'other-engine-codex_seat')).getByTestId('connect-other-engine-codex_seat-open').click()
    const advanced = page.getByTestId('engine-agent-advanced')
    await advanced.locator('summary').click()
    await expect(advanced).toHaveJSProperty('open', true)
    const note = advanced.locator('.private-text')
    await expect(note).toHaveAttribute('data-shown', 'false')
    await expect(advanced).toContainText('Signed in as')
    const html = await page.content()                                          // 글 마디에는 그대로, 속성 값에는 `&quot;` 로 직렬화된다
    expect(html).not.toContain(email)
    expect(html).not.toContain(email.replace(/"/g, '&quot;'))
    await note.getByRole('button', { name: 'Show email' }).click()
    await expect(note).toContainText(email)
  })
}

test('a revealed email inside a folded group leaves the DOM when the group folds, and is hidden again when it unfolds', async ({ page }) => {
  await stub(page)
  await stubEngineOnly(page, { name: 'Codex Work', message: `Signed in as ${NOTE_EMAIL}` })
  await page.goto('/')
  await (await pickProvider(await openConnectAgents(page), 'other-engine-codex_seat')).getByTestId('connect-other-engine-codex_seat-open').click()
  const advanced = page.getByTestId('engine-agent-advanced')
  await advanced.locator('summary').click()
  await expect(advanced).toHaveJSProperty('open', true)
  const note = advanced.locator('.private-text')
  await expect(note).toHaveAttribute('data-shown', 'false')
  await note.getByRole('button', { name: 'Show email' }).click()
  await expect(note).toContainText(NOTE_EMAIL)
  // 접은 `<details>` 는 안을 DOM 에 남긴다 - 드러낸 메일은 접는 그 자리에서 거둔다
  await advanced.locator('summary').click()
  await expect(advanced).toHaveJSProperty('open', false)
  await noEmail(page)
  await advanced.locator('summary').click()
  await expect(note).toHaveAttribute('data-shown', 'false')
  await noEmail(page)
})

test('the agent page shows the email blurred until the eye button, and hides it again after another agent is picked', async ({ page }) => {
  await stub(page)
  await page.goto('/')
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  await page.getByTestId('agent-open-cursor').click()
  const account = page.getByTestId('agent-detail-account')
  await expect(account).toHaveAttribute('data-shown', 'false')
  await expect(account).toContainText('Hidden email')
  await noEmail(page)                                                   // 머리의 가림 글 · Advanced 의 서버 문장 모두
  const toggle = page.getByTestId('agent-detail-account-toggle')
  await expect(toggle).toHaveAccessibleName('Show email')
  await expect(toggle).toHaveAttribute('aria-pressed', 'false')
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-pressed', 'true')
  await expect(toggle).toHaveAccessibleName('Show email')               // 토글 단추의 이름은 상태와 상관없다 - 상태는 aria-pressed 가 말한다
  await expect(account).toContainText(EMAIL)
  await expect(account).toHaveAttribute('data-shown', 'true')
  expect(await account.getAttribute('title')).toBeNull()
  // 홈을 거쳐 다른 에이전트(B — 채움 패턴과 겹치는 주소)로 갔다가 돌아와도(A -> B -> A) 드러냄은 되살아나지 않는다
  await openAgentCard(page, 'cursor-labeled')
  await expect(page.getByTestId('agent-detail-account')).toHaveAttribute('data-shown', 'false')
  await noEmail(page)
  // View memory 모달 제목·접근 이름에도 이메일 라벨이 새지 않는다
  await page.getByTestId('agent-detail-more').click()
  await page.getByTestId('agent-detail-memory').click()
  await expect(page.getByTestId('agent-memory')).toBeVisible()
  await noEmail(page)
  await page.keyboard.press('Escape')
  await expect(page.getByTestId('agent-memory')).toHaveCount(0)
  await openAgentCard(page, 'cursor')
  await expect(page.getByTestId('agent-detail-account')).toHaveAttribute('data-shown', 'false')
  await noEmail(page)
  // 메일이 없는 에이전트를 거쳐 돌아와도 같다
  await openAgentCard(page, 'kimi')
  await expect(page.getByTestId('agent-detail-account')).toHaveCount(0)
  await openAgentCard(page, 'cursor')
  await expect(page.getByTestId('agent-detail-account')).toHaveAttribute('data-shown', 'false')
  await noEmail(page)
})

test('a revealed email leaves the DOM as soon as its tab is left or Settings covers it, and is hidden again when the detail opens again', async ({ page }) => {
  await stub(page)
  await page.goto('/')
  await railItem(page, 'Agent Hub').click()
  await page.getByTestId('agent-open-cursor').click()
  const account = page.getByTestId('agent-detail-account')
  const toggle = page.getByTestId('agent-detail-account-toggle')
  await toggle.click()
  await expect(account).toContainText(EMAIL)
  // 다른 탭 - 한 번 연 Agent Hub 는 숨긴 채 마운트로 남지만 드러낸 메일은 그 자리에서 거둔다
  await railItem(page, 'Routines').click()
  await expect(page.getByTestId('automations-tab')).toBeVisible()
  await noEmail(page)
  // 레일로 돌아오면 Agent Hub 는 홈이다(D746) - 상세는 닫혔고, 다시 연 상세의 메일은 가린 채다
  await railItem(page, 'Agent Hub').click()
  await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
  await expect(account).toHaveCount(0)
  await noEmail(page)
  await page.getByTestId('agent-open-cursor').click()
  await expect(account).toBeVisible()
  await expect(account).toHaveAttribute('data-shown', 'false')
  await expect(toggle).toHaveAttribute('aria-pressed', 'false')
  await noEmail(page)
  // Settings 칸이 덮어도 같다 - 덮인 탭은 보이는 채 남고, Done 으로 닫으면 연 상세 그대로다(레일로 온 것이 아니다)
  await toggle.click()
  await expect(account).toContainText(EMAIL)
  const settings = page.getByTestId('settings')
  await page.keyboard.press('ControlOrMeta+,')
  await expect(settings).toBeVisible()
  await noEmail(page)
  await settings.getByRole('button', { name: 'Done', exact: true }).click()
  await expect(settings).toHaveCount(0)
  await expect(account).toHaveAttribute('data-shown', 'false')
  await noEmail(page)
})

test('a revealed email in a Settings section leaves the DOM when another section is chosen, and is hidden again on return', async ({ page }) => {
  await stub(page)
  await page.route('**/api/connect/status', (route) => route.fulfill({ json: { signed_in: true, account: { email: CONNECT_EMAIL, tier: 'Pro' },
    relay_url: 'https://relay.example.test', auth_mode: 'supabase', this_device: { name: 'This PC' } } }))
  await page.goto('/')
  const pane = await openSettingsSection(page, 'connect')
  const line = pane.getByTestId('connect-account-email')
  await expect(line.locator('.private-text')).toHaveAttribute('data-shown', 'false')
  await line.getByRole('button', { name: 'Show email' }).click()
  await expect(line).toContainText(CONNECT_EMAIL)
  // 지나간 절은 숨긴 채 남는다 - 드러낸 메일은 다른 절을 고르는 그 자리에서 거둔다
  await pane.getByTestId('settings-nav-appearance').click()
  await expect(pane).toHaveAttribute('data-section', 'appearance')
  await noEmail(page)
  await pane.getByTestId('settings-nav-connect').click()
  await expect(pane).toHaveAttribute('data-section', 'connect')
  await expect(line.locator('.private-text')).toHaveAttribute('data-shown', 'false')
  await expect(line.getByRole('button', { name: 'Show email' })).toHaveAttribute('aria-pressed', 'false')
  await noEmail(page)
})

test.describe('narrow window', () => {
  test.use({ viewport: { width: 720, height: 800 } })

  test('a revealed email on the agent page leaves the DOM when Back returns to the Agent Hub home, and is hidden again on return', async ({ page }) => {
    await stub(page)
    await page.goto('/')
    await railItem(page, 'Agent Hub').click()
    await page.getByTestId('agent-open-cursor').click()
    const account = page.getByTestId('agent-detail-account')
    await page.getByTestId('agent-detail-account-toggle').click()
    await expect(account).toContainText(EMAIL)
    // 홈과 상세는 한 번에 하나다(D708) - Back 으로 홈에 돌아가면 상세가 빠지고 드러낸 메일도 DOM 에 없다
    await backToHub(page)
    await expect(page.getByTestId('agent-detail')).toHaveCount(0)
    await expect(page.getByTestId('agent-open-cursor')).toBeVisible()
    await noEmail(page)
    await page.getByTestId('agent-open-cursor').click()
    await expect(account).toHaveAttribute('data-shown', 'false')
    await noEmail(page)
  })
})

test('a Google profile whose display name is an email stays hidden in the rail tooltip and account menu', async ({ page }) => {
  const OWNER_EMAIL = 'owner.display@example.com'
  await stub(page)
  await page.route('**/api/auth/status', (route) => route.fulfill({
    json: { authenticated: true, via: 'session', person: { id: 'usr_owner', name: OWNER_EMAIL, email: OWNER_EMAIL, access_role: 'owner' } },
  }))
  await page.goto('/')
  await page.getByTestId('account-trigger').hover()
  await expect(page.getByTestId('rail-tooltip')).toBeVisible()
  expect(await page.content()).not.toContain(OWNER_EMAIL)
  await page.getByTestId('account-trigger').click()
  await expect(page.getByTestId('account-menu')).toBeVisible()
  expect(await page.content()).not.toContain(OWNER_EMAIL)
  await page.getByTestId('account-email-toggle').click()
  await expect(page.getByTestId('account-email')).toContainText(OWNER_EMAIL)
})

test('the account menu with a hidden email still opens on its first entry from the keyboard, walks with the arrows, and Tab moves between the eye button and the menu', async ({ page }) => {
  await stub(page)
  await page.route('**/api/auth/status', (route) => route.fulfill({
    json: { authenticated: true, via: 'session', person: { id: 'usr_owner', name: 'Pat Owner', email: 'pat.owner@example.com', access_role: 'owner' } },
  }))
  await page.goto('/')
  const trigger = page.getByTestId('account-trigger')
  await trigger.focus()
  await page.keyboard.press('Enter')
  const menu = page.getByTestId('account-menu')
  await expect(menu).toBeVisible()
  const entry = (name) => menu.getByRole('menuitem', { name, exact: true })
  const eye = menu.getByTestId('account-email-toggle')
  await expect(eye).toBeVisible()
  await expect(entry('Runs')).toBeFocused()                                     // 머리의 눈 단추가 아니라 첫 줄이다(D746 - Benchmarks 줄은 걷었다)
  await expect(entry('Sign in')).toBeEnabled()                                  // 계정을 확인하는 동안은 꺼져 있어 화살표가 닿지 않는다
  for (const name of ['Usage', 'Settings', 'Sign in']) {                         // 문이 없는 한 사람 모드의 끝 줄은 Nabla Account 의 것이다(RailFooter 의 lockable)
    await page.keyboard.press('ArrowDown')
    await expect(entry(name)).toBeFocused()
  }
  await page.keyboard.press('Home')
  await page.keyboard.press('ArrowDown')
  await expect(entry('Usage')).toBeFocused()
  // 묶음은 Tab 자리 하나다 - 눈 단추에서 Tab 이 마지막으로 머문 줄로 들고, 묶음 밖 아래에는 닿을 것이 없다(D746 - 접힌 Details 는 걷었다)
  await page.keyboard.press('Shift+Tab')
  await expect(eye).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(entry('Usage')).toBeFocused()
  await page.keyboard.press('End')
  await expect(entry('Sign in')).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(menu).toHaveCount(0)
  await expect(trigger).toBeFocused()
  // 다시 열면 첫 줄부터다
  await page.keyboard.press('Enter')
  await expect(menu).toBeVisible()
  await expect(entry('Runs')).toBeFocused()
})

test('the Usage tab names each account and hides its email until the eye button; an account without one has no email line', async ({ page }) => {
  await stub(page)
  await page.goto('/')
  await pickTab(page, 'Usage', 'stats')                             // 팔레트의 Go to - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  const card = page.getByTestId('usage-account-cursor')
  await expect(card.getByTestId('account-heading-name')).toHaveText('Cursor')
  await expect(card.getByTestId('account-email')).toHaveAttribute('data-shown', 'false')
  await noEmail(page)
  await card.getByTestId('account-email-toggle').click()
  await expect(card.getByTestId('account-email')).toContainText(EMAIL)
  const kimi = page.getByTestId('usage-account-kimi')
  await expect(kimi.getByTestId('account-email')).toHaveCount(0)
  await expect(kimi).not.toContainText('Email unknown')
})

test('paths and notes on the agent page that carry an email are hidden like any other address until the eye button', async ({ page }) => {
  const WORKSPACE_EMAIL = 'workspace.owner@example.test'
  const NOTES_EMAIL = 'notes.owner@example.test'
  await stub(page)
  await page.route('**/api/registry/roster', (route) => route.fulfill({ json: agents.map((a) => (a.id === 'kimi'
    ? { ...a, capabilities: { workspace: `C:\\Profiles\\${WORKSPACE_EMAIL}\\work` }, notes: `Ask ${NOTES_EMAIL} before changing this agent.` } : a)) }))
  await page.goto('/')
  await railItem(page, 'Agent Hub').click()
  await page.getByTestId('agent-open-kimi').click()
  const tech = await openAdvanced(page, 'agent-technical-details')
  await expect(tech).toHaveJSProperty('open', true)
  await expect(tech).toContainText('C:\\Profiles\\')
  await expect(tech).toContainText('before changing this agent.')
  const html = await page.content()
  expect(html).not.toContain(WORKSPACE_EMAIL)
  expect(html).not.toContain(NOTES_EMAIL)
  await expect(tech.locator('.private-text[data-shown="false"]')).toHaveCount(2)
})

// Agent Hub › Providers › Advanced 의 Installed tools - CLI 계정 하나(claude-work)의 폴더 · 로그인 조직은 서버가 준다.
// 사용량이 만료면 Change folder 가 선다. 등록 · 다시 잇기는 보낸 본문만 모은다(로그인 카드는 열지 않는다 - `login: false`)
const CLI_ACCOUNT = 'claude:agent-claude-work'
async function stubCliAccount(page, { dir = 'C:\\Profiles\\work', org = null, expired = false } = {}) {
  const sent = { registered: [], relinked: [] }
  const catalog = () => ({ installed: [{
    id: 'claude', name: 'Claude Code', location: 'Windows', distro: null, path: 'C:\\Tools\\claude.exe', agent_id: 'claude',
    enabled: true, default: true, website: 'https://code.claude.com/docs/en/setup', accounts_supported: true,
    account_setup: { env: 'CLAUDE_CONFIG_DIR', dir_prefix: 'C:\\Users\\demo\\.claude-', login: false },
    agents: [{ id: 'claude-work', name: 'Claude Code · Work', enabled: true, default: false, account_explicit: true, relinkable: true,
      account: { vendor: 'claude', label: 'Work', config_dir: dir, credentials_ref: `${dir}\\.credentials.json` } }],
  }], available: [], distros: [], errors: [] })
  await page.route('**/api/agent-catalog**', (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    if (req.method() === 'POST' && path.endsWith('/accounts')) sent.registered.push(req.postDataJSON())
    if (req.method() === 'PUT' && path.endsWith('/config_dir')) sent.relinked.push(req.postDataJSON())
    return route.fulfill({ json: catalog() })
  })
  await page.route('**/api/registry/roster/*/status*', (route) => route.fulfill({ json: {
    installed: true, logged_in: true, email: null, org, login_available: true } }))
  const asOf = new Date().toISOString()
  await page.route('**/api/usage*', (route) => route.fulfill({ json: {
    as_of: asOf, providers: {}, local: { by_model: {}, by_agent: {}, days: [] },
    accounts: [{ id: CLI_ACCOUNT, vendor: 'claude', label: 'Work', default: false, email: null, plan: null, as_of: asOf, windows: [],
      ...(expired ? { status: 'auth_expired', failure_kind: 'stale-token', error: 'HTTP 401 - re-login required' } : { status: 'ok' }) }],
    agents: [{ id: 'claude-work', name: 'Claude Code · Work', runtime: 'cli', provider_id: 'claude', account_id: CLI_ACCOUNT,
      quota: { known: false, fresh: false, windows: [], remaining_percent: null } }],
  } }))
  return sent
}

// Providers › Advanced(D769 - 왼쪽 목록 아래의 줄). `leave` 는 다른 것을 보러 가고 `back` 은 돌아온다 - Advanced 의 내용은 그동안 숨은 채 남는다
async function openInstalledTools(page) {
  await page.goto('/')
  const setup = await openConnectAgents(page)
  const advanced = await openConnectAdvanced(setup)
  return { leave: () => leaveConnectAdvanced(setup), back: () => openConnectAdvanced(setup), accounts: advanced.getByTestId('accounts-claude') }
}

const leaksOf = (page, emails) => async () => { const html = await page.content(); return emails.filter((m) => html.includes(m)) }

test('a CLI account whose folder or sign-in organization carries an email shows them hidden, and leaving Advanced or the tab takes a revealed one back out of the DOM', async ({ page }) => {
  const FOLDER_EMAIL = 'folder.owner@example.test'
  const ORG_EMAIL = 'org.owner@example.test'
  await stubCliAccount(page, { dir: `C:\\Profiles\\${FOLDER_EMAIL}`, org: `${ORG_EMAIL}'s Organization` })
  const leaks = leaksOf(page, [FOLDER_EMAIL, ORG_EMAIL])
  const { leave, back, accounts } = await openInstalledTools(page)
  const row = accounts.getByTestId('account-claude-work')
  await expect(row.getByTestId('account-signin-claude-work')).toContainText("'s Organization")
  await expect(row).toContainText('CLAUDE_CONFIG_DIR=C:\\Profiles\\')
  expect(await leaks()).toEqual([])
  const folder = row.getByTestId('account-folder-claude-work')
  await expect(folder.locator('.private-text')).toHaveAttribute('data-shown', 'false')
  await expect(row.getByTestId('account-signin-claude-work').locator('.private-text')).toHaveAttribute('data-shown', 'false')
  // 눈 단추는 사람이 고른 드러냄이다 - Advanced 를 떠나는 그 자리에서 거두고, 돌아오면 가린 채다
  await folder.getByRole('button', { name: 'Show email' }).click()
  await expect(folder).toContainText(FOLDER_EMAIL)
  await leave()
  expect(await leaks()).toEqual([])
  await back()
  await expect(folder.locator('.private-text')).toHaveAttribute('data-shown', 'false')
  // 다른 탭으로 가도 같다
  await folder.getByRole('button', { name: 'Show email' }).click()
  await expect(folder).toContainText(FOLDER_EMAIL)
  await railItem(page, 'Routines').click()
  await expect(page.getByTestId('automations-tab')).toBeVisible()
  expect(await leaks()).toEqual([])
  // 레일로 돌아오면 Agent Hub 는 홈이다(D746) - Providers 를 다시 열고 Advanced 를 열어도 가린 채다
  await railItem(page, 'Agent Hub').click()
  await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
  expect(await leaks()).toEqual([])
  await openConnectAgents(page)
  await back()
  await expect(folder.locator('.private-text')).toHaveAttribute('data-shown', 'false')
  expect(await leaks()).toEqual([])
})

test('an Add account draft whose label or folder holds an email leaves the DOM when Advanced or the tab is left, and Register sends the draft', async ({ page }) => {
  const DRAFT_EMAIL = 'draft-owner@example.test'
  const DIR_EMAIL = 'draft.folder@example.test'
  const draftDir = `C:\\Profiles\\${DIR_EMAIL}`
  const sent = await stubCliAccount(page)
  const leaks = leaksOf(page, [DRAFT_EMAIL, DIR_EMAIL])
  const { leave, back, accounts } = await openInstalledTools(page)
  const label = accounts.getByRole('textbox', { name: 'Account label', exact: true })
  const folder = accounts.getByRole('textbox', { name: 'Config directory', exact: true })
  await accounts.getByRole('button', { name: 'Add account' }).click()
  await label.fill(DRAFT_EMAIL)
  await accounts.getByTestId('account-form-advanced').locator('summary').click()
  await folder.fill(draftDir)
  // Advanced 를 떠나면 메일이 든 칸이 그 자리에서 닫혀 가린 글로 선다 - 고친 글은 남는다
  await leave()
  expect(await leaks()).toEqual([])
  await back()
  await expect(label).toHaveCount(0)
  await expect(folder).toHaveCount(0)
  await expect(accounts.getByTestId('account-form-advanced').locator('.private-text[data-shown="false"]').first()).toBeVisible()
  // 다른 탭으로 가도 같다 - 다시 연 칸에는 고친 글이 그대로 있다
  await accounts.getByRole('button', { name: 'Edit the label' }).click()
  await expect(label).toBeFocused()
  await expect(label).toHaveValue(DRAFT_EMAIL)
  await accounts.getByRole('button', { name: 'Edit the folder' }).click()
  await expect(folder).toHaveValue(draftDir)
  await railItem(page, 'Routines').click()
  await expect(page.getByTestId('automations-tab')).toBeVisible()
  expect(await leaks()).toEqual([])
  // 레일로 돌아오면 Agent Hub 는 홈으로 간다(D746) - 보내지 않은 계정 초안은 미저장 변경이라 먼저 묻고, Cancel 은 그 화면에 남는다
  await railItem(page, 'Agent Hub').click()
  const ask = page.getByTestId('ask-box')
  await expect(ask).toContainText('Discard unsaved changes?')
  expect(await leaks()).toEqual([])
  await ask.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(ask).toHaveCount(0)
  await expect(label).toHaveCount(0)
  await expect(folder).toHaveCount(0)
  // 등록은 가린 채인 초안을 그대로 보낸다
  await accounts.getByRole('button', { name: 'Register account' }).click()
  await expect.poll(() => sent.registered.at(-1)).toMatchObject({ label: DRAFT_EMAIL, config_dir: draftDir })
  expect(await leaks()).toEqual([])
})

test('a Change folder draft that holds an email leaves the DOM when Advanced or the tab is left, and Save folder sends the hidden draft', async ({ page }) => {
  const RELINK_EMAIL = 'relink.owner@example.test'
  const draft = `C:\\Profiles\\${RELINK_EMAIL}`
  const sent = await stubCliAccount(page, { expired: true })
  const leaks = leaksOf(page, [RELINK_EMAIL])
  const { leave, back, accounts } = await openInstalledTools(page)
  const row = accounts.getByTestId('account-claude-work')
  await row.getByTestId('account-change-folder-claude-work').click()
  const form = row.getByTestId('account-relink-claude-work')
  const input = form.getByRole('textbox', { name: 'New folder for Claude Code · Work', exact: true })
  await input.fill(draft)
  await leave()
  expect(await leaks()).toEqual([])
  await back()
  await expect(input).toHaveCount(0)
  await expect(form.locator('.private-text[data-shown="false"]').first()).toBeVisible()
  await form.getByRole('button', { name: 'Edit the new folder' }).click()
  await expect(input).toHaveValue(draft)
  // 저장은 가린 채인 초안을 그대로 보낸다
  await leave()
  await back()
  await expect(input).toHaveCount(0)
  await form.getByRole('button', { name: 'Save folder' }).click()
  await expect.poll(() => sent.relinked.at(-1)).toEqual({ config_dir: draft, existing: true })
  expect(await leaks()).toEqual([])
  // 다른 탭으로 가도 메일이 든 칸은 그 자리에서 닫힌다. 레일로 돌아오면 Agent Hub 는 홈으로 간다(D746) - 보내지 않은 폴더 초안은 미저장 변경이라 먼저 묻고, Discard 면 홈이다
  await row.getByTestId('account-change-folder-claude-work').click()
  await input.fill(draft)
  await railItem(page, 'Routines').click()
  await expect(page.getByTestId('automations-tab')).toBeVisible()
  expect(await leaks()).toEqual([])
  await railItem(page, 'Agent Hub').click()
  const ask = page.getByTestId('ask-box')
  await expect(ask).toContainText('Discard unsaved changes?')
  expect(await leaks()).toEqual([])
  await ask.getByRole('button', { name: 'Discard', exact: true }).click()
  await expect(ask).toHaveCount(0)
  await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
  expect(await leaks()).toEqual([])
})

test('an Add account folder whose address is a single atext character leaves the DOM when Advanced or the tab is left', async ({ page }) => {
  const draftDir = `C:\\Profiles\\${ATEXT_EMAIL}`
  await stubCliAccount(page)
  const leaks = leaksOf(page, [ATEXT_EMAIL])
  const { leave, back, accounts } = await openInstalledTools(page)
  const folder = accounts.getByRole('textbox', { name: 'Config directory', exact: true })
  await accounts.getByRole('button', { name: 'Add account' }).click()
  await accounts.getByRole('textbox', { name: 'Account label', exact: true }).fill('Work')
  await accounts.getByTestId('account-form-advanced').locator('summary').click()
  await folder.fill(draftDir)
  await leave()
  expect(await leaks()).toEqual([])
  await back()
  await expect(folder).toHaveCount(0)
  await accounts.getByRole('button', { name: 'Edit the folder' }).click()
  await expect(folder).toHaveValue(draftDir)
  await railItem(page, 'Routines').click()
  await expect(page.getByTestId('automations-tab')).toBeVisible()
  expect(await leaks()).toEqual([])
})

// Add another account 로 이미 로그인된 폴더를 더한다 - 새 에이전트의 상태(점검 줄이 읽는 것)는 `status` 다
async function addSignedInAccount(page, status) {
  const sent = await stubCliAccount(page)
  await page.route('**/api/registry/roster/scan*', (route) => route.fulfill({ json: [{ id: 'claude', name: 'Claude Code', status: 'in_roster',
    account_setup: { env: 'CLAUDE_CONFIG_DIR', dir_prefix: 'C:\\Users\\demo\\.claude-', login: false } }] }))
  await page.route('**/api/registry/roster', (route) => route.fulfill({ json: [
    { id: 'claude', name: 'Claude Code', runtime: 'cli', provider_id: 'claude', engine: { command: 'claude' } },
    ...(sent.registered.length ? [{ id: 'claude-work', name: 'Claude Code · Work', runtime: 'cli', provider_id: 'claude', engine: { command: 'claude' } }] : []),
  ] }))
  await page.route('**/api/registry/roster/adopt-all', (route) => route.fulfill({ json: { added: [], errors: [] } }))
  await page.route('**/api/registry/roster/*/status*', (route) => route.fulfill({ json: { installed: true, logged_in: true, key: 'not_needed', ...status } }))
  await page.goto('/')
  await railItem(page, 'Agent Hub').click()
  const dialog = await openAddAgent(page, 'account')
  await dialog.getByTestId('catalog-add-account-claude').click()
  const form = dialog.getByTestId('catalog-account-form-claude')
  await form.getByRole('textbox', { name: 'Account label', exact: true }).fill('Work')
  await form.getByTestId('account-form-advanced').locator('summary').click()
  await form.getByRole('checkbox', { name: 'Use an existing folder that is already signed in' }).check()
  await form.getByRole('textbox', { name: 'Config directory', exact: true }).fill('C:\\Profiles\\work')
  await form.getByRole('button', { name: 'Register account' }).click()
  await expect.poll(() => sent.registered.length).toBe(1)
  return dialog
}

test('Add another account: after registering, the sign-in line and the health check hide the email and an organization named after it', async ({ page }) => {
  const PANEL_EMAIL = 'panel.owner@example.test'
  const dialog = await addSignedInAccount(page, { email: PANEL_EMAIL, org: `${PANEL_EMAIL}'s Organization`,
    readiness: { state: 'ready', reason: `Signed in as ${PANEL_EMAIL}` } })
  // 이미 로그인된 폴더의 상태 줄 - 메일도, 메일로 지은 조직 이름도 가린 글이다. 바로 아래 점검 줄에는 서버 문장이 없다
  const signedIn = dialog.getByTestId('catalog-account-signed-in-claude')
  await expect(signedIn).toContainText("'s Organization")
  await expect(dialog.getByTestId('agent-health')).toHaveText('ReadyCheck again')
  expect(await page.content()).not.toContain(PANEL_EMAIL)
  await expect(signedIn.locator('.private-text[data-shown="false"]')).toHaveCount(2)
})

test('Add another account: a failed chat names itself, keeps the reason in Details and opens the agent', async ({ page }) => {
  const dialog = await addSignedInAccount(page, { readiness: { state: 'failing', source: 'turn', reason: 'Last chat turn failed: exit code 1' } })
  const health = dialog.getByTestId('agent-health')
  await expect(health.getByTestId('agent-health-title')).toHaveText('Its last chat failed')
  const reason = health.getByText('Last chat turn failed: exit code 1')
  await expect(reason).toBeHidden()
  await health.getByText('Details').click()
  await expect(reason).toBeVisible()
  await health.getByRole('button', { name: 'Open agent' }).click()
  await expect(dialog).toHaveCount(0)
  await expect(page.getByTestId('agent-detail-header')).toContainText('Claude Code · Work')
})

test('Add another account: a tool that is missing can be installed in the same place', async ({ page }) => {
  const dialog = await addSignedInAccount(page, { installed: false, setup: { harness_id: 'claude', install: 'npm install -g claude' } })
  await expect(dialog.getByTestId('agent-health-title')).toHaveText('Not installed on this computer')
  await dialog.getByTestId('agent-health').getByRole('button', { name: 'Install' }).click()
  await expect(dialog.getByTestId('install-card')).toBeVisible()
})

test('a Test connection answer and command line that carry an email stay hidden in its collapsed Details, and leaving the tab takes a revealed one out of the DOM', async ({ page }) => {
  const PROBE_EMAIL = 'probe.owner@example.test'
  await stub(page)
  await page.route('**/api/registry/roster/kimi/probe', (route) => route.fulfill({ json: {
    ok: true, seconds: 1.5, version: '1.0.0', answer: `Signed in as ${PROBE_EMAIL}`,
    headless: { args: ['kimi', '--work-dir', `C:\\Profiles\\${PROBE_EMAIL}`] } } }))
  const leaks = leaksOf(page, [PROBE_EMAIL])
  await page.goto('/')
  await railItem(page, 'Agent Hub').click()
  await page.getByTestId('agent-open-kimi').click()
  await page.getByTestId('agent-detail-more').click()
  await page.getByTestId('agent-detail-test').click()
  const details = page.getByTestId('probe-details')
  await expect(details).toContainText('Signed in as')
  expect(await leaks()).toEqual([])
  // 접힌 Details 를 펴도 가린 글이다 - 눈 단추로 드러낸 것은 다른 탭으로 가는 그 자리에서 거둔다
  await details.locator('summary').click()
  await expect(details.locator('.private-text[data-shown="false"]')).toHaveCount(2)
  await details.locator('.private-text').first().getByRole('button', { name: 'Show email' }).click()
  await expect(details).toContainText(PROBE_EMAIL)
  await railItem(page, 'Routines').click()
  await expect(page.getByTestId('automations-tab')).toBeVisible()
  expect(await leaks()).toEqual([])
})

// 한 에이전트(kimi)의 Test connection 을 그 답으로 돌린다
async function runTest(page, answer) {
  await page.route('**/api/registry/roster/kimi/probe', (route) => route.fulfill({ json: answer }))
  await page.goto('/')
  await railItem(page, 'Agent Hub').click()
  await page.getByTestId('agent-open-kimi').click()
  await page.getByTestId('agent-detail-more').click()
  await page.getByTestId('agent-detail-test').click()
}

test('a failed Test connection whose reason runs past the headline cut keeps the address whole, so no part of it shows', async ({ page }) => {
  await stub(page)
  await runTest(page, { ok: false, reason: `${'x'.repeat(90)} owner.private@example.test tail` })
  await expect(page.getByTestId('probe-headline')).toContainText("Didn't work")
  const html = await page.content()
  expect(html).not.toContain('owner.pr')                                     // 잘린 주소의 앞머리도 남지 않는다
  await expect(page.getByTestId('probe-headline').locator('.private-text')).toHaveCount(0)
})

test('a failed Test connection headline never breaks a quoted address at the punctuation inside it', async ({ page }) => {
  await stub(page)
  await runTest(page, { ok: false,
    reason: 'Signed in as "review-owner! workspace"@example.test but the workspace could not be opened for this agent at all today' })
  await expect(page.getByTestId('probe-headline')).toContainText("Didn't work")
  expect(await page.content()).not.toContain('review-owner')                 // 따옴표 안의 `! ` 에서 끊으면 로컬 부분이 날 글로 남는다
  await expect(page.getByTestId('probe-headline').locator('.private-text')).toHaveCount(0)
})

test('a failed Test connection whose reason quotes an address with escaped quotes keeps every part of it hidden', async ({ page }) => {
  const BS = String.fromCharCode(92)
  await stub(page)
  // 옛 백엔드의 `!r` 꼴(역슬래시를 겹쳐 쓴다)과 지금 백엔드가 내는 꼴(이스케이프를 그대로 둔다) - 어느 쪽도 로컬 부분의 앞머리가 날 글로 남지 않는다
  for (const reason of [`answered without the token: '"review-owner${BS}${BS}"workspace! test"@example.test'`,
    `answered without the token: ""review-owner${BS}"workspace! test"@example.test"`]) {
    await runTest(page, { ok: false, reason })
    await expect(page.getByTestId('probe-headline')).toContainText("Didn't work")
    await expect(page.getByTestId('probe-headline').locator('.private-text')).toHaveCount(0)
    expect(await page.content()).not.toContain('review-owner')
  }
})

test('a failed Test connection whose quoted address holds an inner address keeps the whole outer address hidden', async ({ page }) => {
  const BS = String.fromCharCode(92)
  const outer = (escape) => `"hint@inside.test review-owner${escape}workspace! test"@example.test`
  await stub(page)
  // 지금 백엔드가 내는 꼴(`_quoted` - 이스케이프 그대로)과 옛 `!r` 꼴(겹친 이스케이프) - 안쪽 주소를 먼저 맞혀도 바깥 주소 하나로 가린다
  for (const reason of [`answered without the token: "${outer(`${BS}"`)}"`, `answered without the token: '${outer(`${BS}${BS}"`)}'`]) {
    await runTest(page, { ok: false, reason })
    await expect(page.getByTestId('probe-headline')).toContainText("Didn't work")
    await expect(page.getByTestId('probe-headline').locator('.private-text')).toHaveCount(0)
    const html = await page.content()
    expect(html).not.toContain('review-owner')
    expect(html).not.toContain('hint@inside.test')
  }
})

test('a long failure reason that ends in an address, as the backend now keeps it whole, leaves no part of it in the collapsed Details', async ({ page }) => {
  await stub(page)
  await runTest(page, { ok: false, reason: `${'x'.repeat(287)} review-owner@example.test`,
    attempts: [{ step: 'acp', ok: false, why: `${'x'.repeat(175)} review-owner@example.test` }] })
  await expect(page.getByTestId('probe-details')).toContainText('probe failed')
  expect(await page.content()).not.toContain('review-owner')
})

test('a Test connection answer that is an address made of a decoration character stays hidden', async ({ page }) => {
  await stub(page)
  await runTest(page, { ok: true, seconds: 1, answer: '#@example.test' })
  await expect(page.getByTestId('probe-details')).toContainText('measured')
  expect(await page.content()).not.toContain('@example.test')               // 앞 장식을 벗겨 `@example.test` 만 남지 않는다
})

test('an address inside a POSIX path hides and reveals only the address, not the folders before it', async ({ page }) => {
  const POSIX_EMAIL = 'workspace.owner@example.test'
  await stub(page)
  await page.route('**/api/registry/roster', (route) => route.fulfill({ json: agents.map((a) => (a.id === 'kimi'
    ? { ...a, capabilities: { workspace: `/Users/demo/profiles/${POSIX_EMAIL}/work` } } : a)) }))
  await page.goto('/')
  await railItem(page, 'Agent Hub').click()
  await page.getByTestId('agent-open-kimi').click()
  const tech = await openAdvanced(page, 'agent-technical-details')
  const folder = tech.locator('.settings-row').filter({ hasText: 'Folder' })
  await expect(folder).toContainText('/Users/demo/profiles/')
  await folder.getByRole('button', { name: 'Show email' }).click()
  await expect(folder.locator('.private-text-value')).toHaveText(POSIX_EMAIL)
})

// kimi 의 MCP & plugins 보기 - 서버 줄 하나와 방법 줄 하나. 스위치는 쓰지 않는다
const inventory = (target, label = 'Read the Kimi config (user scope)') => ({
  agent_id: 'kimi', harness: 'kimi', harness_name: 'Kimi', supported: true, reason: null, isolated: false, scope: 'user',
  checked_at: new Date().toISOString(),
  mcp: { method: { label, live: false }, error: null, change: { available: false, label: '', reason: 'Nabla cannot switch this here' },
    items: [{ name: 'files', transport: 'stdio', target, source: 'user', status: 'configured', detail: null, tools: null,
      toggle: { available: false, reason: 'Nabla cannot switch this here' } }] },
  plugins: null, live: null,
})

test('collapsing the MCP servers group takes a revealed address in a server line out of the DOM, and expanding shows it hidden again', async ({ page }) => {
  const MCP_EMAIL = 'mcp.owner@example.test'
  await stub(page)
  await page.route('**/api/registry/roster/kimi/inventory', (route) => route.fulfill({ json: inventory(`C:\\Profiles\\${MCP_EMAIL}`) }))
  await page.goto('/')
  await railItem(page, 'Agent Hub').click()
  await page.getByTestId('agent-open-kimi').click()
  await openAdvanced(page, 'agent-mcp')
  const group = page.getByTestId('inventory-mcp')
  const server = group.getByTestId('inventory-server')
  await server.getByRole('button', { name: 'Show email' }).click()
  await expect(server).toContainText(MCP_EMAIL)
  // 접은 묶음은 몸을 DOM 에 남긴다 - 드러낸 메일은 접는 그 자리에서 거둔다
  await group.getByRole('button', { name: 'MCP servers', exact: true }).click()
  expect(await page.content()).not.toContain(MCP_EMAIL)
  await group.getByRole('button', { name: 'MCP servers', exact: true }).click()
  await expect(server.locator('.private-text')).toHaveAttribute('data-shown', 'false')
})

// 어떻게 읽었는가(`mcp.method.label`)는 화면에 싣지 않는다 - 그 글의 폴더 경로에 든 주소(백틱 · 따옴표 · 사설 글자가 섞여도)가 화면 글 · HTML 어디에도 닿지 않는다
for (const [kind, label, address] of [
  ['an address with a backtick', 'Read C:\\Profiles\\work`@example.test\\config.toml', 'work`@example.test'],
  ['a backtick-wrapped address', 'Read `owner.tick@example.test` (user scope)', 'owner.tick@example.test'],
  ['a private-use character', `Read C:\\Users\\demo.owner@example.test\\.kimi${String.fromCharCode(0xe000)}\\config.toml (user scope)`, 'demo.owner@example.test'],
]) {
  test(`a method label with ${kind} never reaches the agent page`, async ({ page }) => {
    await stub(page)
    await page.route('**/api/registry/roster/kimi/inventory', (route) => route.fulfill({ json: inventory('kimi', label) }))
    await page.goto('/')
    await railItem(page, 'Agent Hub').click()
    await page.getByTestId('agent-open-kimi').click()
    await openAdvanced(page, 'agent-mcp')
    await expect(page.getByTestId('inventory-server')).toHaveCount(1)
    await expect(page.getByTestId('inventory-mcp-method')).toHaveCount(0)
    const shown = await page.evaluate(() => document.body.textContent)
    expect(shown).not.toContain(address)
    expect(shown).not.toContain(address.replace('`', ''))
    expect(await page.content()).not.toContain(address)
  })
}

test('an MCP server whose detail holds a quoted address with a middle dot keeps the whole address out of the row tooltip', async ({ page }) => {
  await stub(page)
  const body = inventory('kimi')
  body.mcp.items = [{ ...body.mcp.items[0], status: 'failed', detail: 'Signed in as "review-owner·workspace"@example.test' }]
  await page.route('**/api/registry/roster/kimi/inventory', (route) => route.fulfill({ json: body }))
  await page.goto('/')
  await railItem(page, 'Agent Hub').click()
  await page.getByTestId('agent-open-kimi').click()
  await openAdvanced(page, 'agent-mcp')
  const server = page.getByTestId('inventory-server')
  await expect(server.locator('.private-text[data-shown="false"]')).toHaveCount(1)
  // 툴팁은 주소를 뺀 글이다 - 따옴표 안의 `·` 로 가르면 조각마다 주소가 아닌 글로 보여 통째로 실렸다. 고칠 것이 있는 줄의 자세한 말은 접힌 상태 낱말 안에 있어(D764)
  // 툴팁에는 상태 · 서버의 대상(`kimi`) · 바꿀 수 없는 까닭만 선다
  await expect(server).toHaveAttribute('title', 'Failed to connect · kimi · Nabla cannot switch this here')
  expect(await page.content()).not.toContain('review-owner')
})

test('MCP server tooltips carry no part of an address, whether the backend masked it or a line holds it whole', async ({ page }) => {
  await stub(page)
  const body = inventory('kimi')
  const row = body.mcp.items[0]
  // 지금 백엔드가 내는 꼴(`sanitize_field` 가 주소 전체를 `***` 로) - 예전에는 `review-owner!***` 로 앞머리가 남아 title 에 `review-owner!…` 가 섰다.
  // 백엔드를 거치지 않고 주소가 통째로 온 줄(atext · 따옴표 로컬 부분)도 title 에는 주소를 뺀 글만 선다
  body.mcp.items = [
    { ...row, name: 'masked', status: 'failed', detail: `${'x'.repeat(145)} ***` },
    { ...row, name: 'atext', status: 'failed', detail: `${'x'.repeat(145)} review-owner!private@example.test` },
    { ...row, name: 'quoted', status: 'failed', detail: `${'x'.repeat(130)} signed in as "review-owner·workspace"@example.test…` },
  ]
  await page.route('**/api/registry/roster/kimi/inventory', (route) => route.fulfill({ json: body }))
  await page.goto('/')
  await railItem(page, 'Agent Hub').click()
  await page.getByTestId('agent-open-kimi').click()
  await openAdvanced(page, 'agent-mcp')
  const servers = page.getByTestId('inventory-server')
  await expect(servers).toHaveCount(3)
  for (const i of [0, 1, 2]) await expect(servers.nth(i)).toHaveAttribute('title', 'Failed to connect · kimi · Nabla cannot switch this here')
  expect(await page.content()).not.toContain('review-owner')
})

test('a Rescan failure toast never carries the address in the server sentence', async ({ page }) => {
  const SCAN_EMAIL = 'scan.owner@example.test'
  await stub(page)
  let failScan = false
  let scans = 0
  await page.route('**/api/registry/roster/adopt-all', (route) => {
    scans += 1
    return failScan
      ? route.fulfill({ status: 500, json: { detail: `Couldn't read C:\\Profiles\\${SCAN_EMAIL}\\settings.json` } })
      : route.fulfill({ json: { added: [], errors: [] } })
  })
  await page.goto('/')
  await railItem(page, 'Agent Hub').click()
  await expect(page.getByTestId('agent-row-kimi')).toBeVisible()
  // 앱이 열릴 때의 스캔(D498)이 끝나 Rescan 이 다시 눌릴 때 실패로 바꾼다 - 그 스캔이 늦으면 실패를 그것이 받는다
  await expect.poll(() => scans).toBeGreaterThan(0)
  await page.getByTestId('agents-more').click()
  await expect(page.getByTestId('setup-rescan')).toContainText('Rescan this computer')
  failScan = true
  await page.getByTestId('setup-rescan').click()
  const toast = page.getByTestId('toast')
  // 토스트는 Rescan 뒤 로스터 · 스캔 · 설정을 다시 읽고 나서 선다(Agents.jsx 의 rescan) - 읽기가 진짜 서버로 가서 부하에서는 5초를 넘는다
  await expect(toast).toContainText("Couldn't rescan", { timeout: 20_000 })
  expect(await page.content()).not.toContain(SCAN_EMAIL)                     // 토스트 글에도 그 title 에도 없다
})

test('a Chat switch failure never carries the address in the server sentence', async ({ page }) => {
  const SWITCH_EMAIL = 'switch.owner@example.test'
  await stub(page)
  await stubEngineOnly(page, { name: 'Codex Work' })
  await page.route('**/api/engine/engines/codex_seat', (route) => route.fulfill({ status: 500, json: { detail: `${SWITCH_EMAIL} may not change Chat` } }))
  await page.goto('/')
  // D705 - 엔진 전용 에이전트는 Providers 의 줄이고 Chat 의 켜고 끄기는 그 상세의 스위치(와 줄의 메뉴)다. 실패하면 그 공급자의 상세가 열려 까닭을 말한다(D760)
  const setup = await openConnectAgents(page)
  await setup.getByTestId('connect-pick-other-engine-codex_seat').click({ button: 'right' })
  await page.getByRole('menuitem', { name: 'Turn off' }).click()
  await expect(setup.getByTestId('connect-other-engine-codex_seat').getByRole('alert')).toContainText('may not change Chat')
  expect(await page.content()).not.toContain(SWITCH_EMAIL)
})

// 특화 에이전트의 상속 표시와 지시 파일 줄 - 기반 계정의 이름과 그 홈 폴더의 경로에 메일이 들 수 있다(D703)
test('an inherited account name and an instruction file path carry no email in text, tooltips or button names', async ({ page }) => {
  const PATH_EMAIL = 'profile.owner@example.test'
  const INHERIT_EMAIL = 'work.account@example.test'
  await stub(page)
  await page.route('**/api/registry/roster/kimi/instructions', (route) => route.fulfill({ json: {
    agent_id: 'kimi', name: 'Kimi', family: 'kimi', isolation: null,
    inherited_from: { id: 'claude-work', name: INHERIT_EMAIL },
    notShown: [{ path: `C:\\Profiles\\${PATH_EMAIL}\\.kimi\\rules`, count: 2, exact: true }],
    note: `Read from C:\\Profiles\\${PATH_EMAIL}\\.kimi`,
    files: [
      { label: 'AGENTS.md', path: `C:\\Profiles\\${PATH_EMAIL}\\.kimi\\AGENTS.md`, exists: true, text: 'Be brief.', bytes: 9,
        sharedWith: [{ id: 'claude-work', name: INHERIT_EMAIL }] },
      { label: 'CLAUDE.md', path: `C:\\Profiles\\${PATH_EMAIL}\\.kimi\\CLAUDE.md`, exists: false },
      { label: 'AGENT.md', path: `C:\\Profiles\\${PATH_EMAIL}\\AGENT.md`, exists: true, skippedFor: `C:\\Profiles\\${PATH_EMAIL}\\.kimi\\AGENTS.md` },
    ],
  } }))
  await page.route('**/api/registry/roster/kimi/inventory', (route) => route.fulfill({ json: {
    ...inventory('kimi'), inherited_from: { id: 'claude-work', name: INHERIT_EMAIL } } }))
  await page.route('**/api/registry/roster/kimi/settings', (route) => route.fulfill({ json: {
    agent_id: 'kimi', source: `C:\\Profiles\\${PATH_EMAIL}\\.kimi\\config.toml`, exists: true, note: null,
    inherited_from: { id: 'claude-work', name: INHERIT_EMAIL },
    items: [{ key: 'account', label: 'Account', value: PATH_EMAIL, mono: true }],
  } }))
  await page.goto('/')
  await railItem(page, 'Agent Hub').click()
  await page.getByTestId('agent-open-kimi').click()
  await openAdvanced(page, 'agent-cli-settings')
  await expect(page.getByTestId('cli-settings-source')).toContainText('C:\\Profiles\\')
  await expect(page.getByTestId('agent-instruction-path')).toContainText('C:\\Profiles\\')
  await expect(page.getByRole('region', { name: /^Text of / })).toHaveCount(1)
  // 상속한 계정 · 같이 읽는 에이전트 · 없는 후보 · 밀린 파일 · 덜 보인 수 · 서버 안내는 그리지 않는다 - 그 줄들의 주소도 화면에 없다
  for (const id of ['cli-settings-inherited', 'agent-instruction-shared', 'agent-instructions-inherited', 'agent-instructions-missing',
    'agent-instructions-skipped', 'agent-instructions-not-shown', 'agent-instructions-note']) await expect(page.getByTestId(id)).toHaveCount(0)
  await expect(page.getByTestId('agent-instruction-file')).toHaveCount(1)
  const html = await page.content()
  expect(html).not.toContain(PATH_EMAIL)
  expect(html).not.toContain(INHERIT_EMAIL)
  // CLI settings 에도 이름이 그냥 "Copy path" 인 단추가 있다 - 파일 이름을 단 단추는 지시 파일 줄의 것이다
  const copy = page.getByTestId('agent-instruction-file').getByRole('button', { name: /^Copy path/ })
  await expect(copy).toHaveCount(1)
  expect(await copy.getAttribute('aria-label')).not.toContain('@')
})

test('Built on names the base account without its email in the button or its tooltip', async ({ page }) => {
  const BASE_EMAIL = 'base.seat@example.test'
  await stub(page)
  await page.route('**/api/registry/roster', (route) => route.fulfill({ json: [
    ...agents, { id: 'spec', name: 'Spec', runtime: 'cli', provenance: { made_as: 'custom' }, engine: { command: 'claude' } }] }))
  await stubEngineChat(page, { statuses: [engineStatus()] })
  await stubEngineAgents(page, { agents: [engineRow('spec', 'Spec', { baseAgentId: 'claude-work', baseAgentName: BASE_EMAIL })] })
  await page.goto('/')
  await railItem(page, 'Agent Hub').click()
  await page.getByTestId('agent-open-spec').click()
  const base = (await openAdvanced(page, 'agent-connection')).getByTestId('agent-engine-base')
  await expect(base.getByRole('button')).toHaveText('claude-work')
  expect(await page.content()).not.toContain(BASE_EMAIL)
})

// 홈 카드 격자(D708)의 나머지 바깥 표면(PR #771 교차 검토 P1) - 개인 에이전트 카드의 이름 · 접근 이름 · 툴팁, 사람이 지은 모델 이름이 실리는 에이전트 카드의 툴팁에는 주소가 없다.
// 팀 타일의 아이콘은 장식이라(D739) 역할 이름이 서지 않고 툴팁은 팀 이름과 수뿐이다. 개인 에이전트 상세의 머리(안쪽 표면)는 가린 글로 서고 눈 단추를 눌러야 주소가 선다
test('Agent Hub cards keep an address out of a personal agent name, a custom model label and a team role, and the personal agent page hides it until the eye button', async ({ page }) => {
  const PERSONAL_EMAIL = 'personal.owner@example.com'
  const MODEL_EMAIL = 'model.owner@example.com'
  const ROLE_EMAIL = 'role.owner@example.com'
  await stubAgentsTab(page, {
    roster: [{ id: 'team-claude', name: 'Team Claude', runtime: 'cli', harness_id: 'claude', engine: { command: 'claude', model_id: 'team-model', submodel: 'team-sonnet' } }],
    statuses: { 'team-claude': { installed: true, logged_in: true, key: 'not_needed', readiness: { state: 'ready', reason: 'Signed in' } } },
    models: [{ id: 'team-model', runtime: 'cli', harness_id: 'claude', submodels: ['team-sonnet'], submodel_labels: { 'team-sonnet': `Team model · ${MODEL_EMAIL}` } }],
    personalAgents: [{ id: 'hermes-ops', name: `Hermes · ${PERSONAL_EMAIL}`, service: 'hermes', connection: 'hermes-ops', status: 'active', max_permission: 'edits' }],
  })
  const team = {
    meta: { id: 'role-team', name: 'Role team', version: 1, status: 'draft' }, base_version: 'stub',
    graph: { nodes: [{ id: 'one', agent_ref: 'team-claude', role: { title: `Reviewer · ${ROLE_EMAIL}` }, role_prompt: 'review' }], edges: [], parallel_groups: [], final_output: 'one' },
    policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
  }
  await page.route((url) => url.pathname === '/api/structures', (route) => (route.request().method() === 'GET' ? route.fulfill({ json: [team] }) : route.continue()))
  const leaks = async () => { const html = await page.content(); return [PERSONAL_EMAIL, MODEL_EMAIL, ROLE_EMAIL].filter((m) => html.includes(m)) }
  await page.goto('/')
  await railItem(page, 'Agent Hub').click()

  const personal = page.locator('[data-testid="personal-agent-card"][data-personal-agent="hermes-ops"]')
  await expect(personal.getByRole('button', { name: 'Hermes', exact: true })).toBeVisible()
  await expect(personal.locator('[data-list-row-trigger]')).toHaveAttribute('title', /^Hermes · Bot\b/)
  await expect(page.getByTestId('agent-open-team-claude')).toHaveAttribute('title', 'Team Claude · Team model')
  const teamTile = page.locator('[data-testid="team-row"][data-team-id="role-team"]')
  await expect(teamTile.locator('.team-icon')).toHaveAttribute('aria-hidden', 'true')
  await expect(teamTile.locator('.team-seat')).toHaveCount(1)
  await expect(teamTile.getByTestId('team-open')).toHaveAttribute('title', 'Role team · 1 agent · Workflow')
  expect(await leaks()).toEqual([])

  await personal.getByRole('button', { name: 'Hermes', exact: true }).click()
  const heading = page.getByTestId('personal-agent-detail').locator('h1')
  await expect(heading).toContainText('Hermes')
  expect(await leaks()).toEqual([])
  await heading.getByRole('button', { name: 'Show email' }).click()
  await expect(heading).toContainText(PERSONAL_EMAIL)
})
