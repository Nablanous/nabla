// Agent Hub 의 Chat 에 쓸 엔진(D672 · D699 → D705 → D708 → D769, 포크 계약 4.8 · 6c) - 홈의 Agents 는 Del 과 특화 에이전트뿐이고, 기본 공급자와 Chat 만 아는 엔진은
// Providers 한 곳에 있다. 그 Chat 설정 · 계정 · 상세로 가는 길도 거기가 맡는다.
//   · Agents 묶음: 특화 에이전트의 카드만 선다 - 기반(`agent_class: 'base'`) 카드도 엔진 전용 카드도 없다. 특화 에이전트가 없으면 낱말 한 줄이다(만들기 · 잇기는 머리의 단추다).
//   · Providers: 구독 줄의 ⋯ 에 Chat settings…(엔진의 설정 화면과 Use in Chat 스위치)와 Open agent page(그 상세 - Back 이 홈으로 돌아온다).
//     상태 칩이 없다 - 들인 공급자는 줄의 스위치가 켜짐을 말한다. 이 Chat 판에 엔진이 없는 CLI 의 이어진 줄은 `Runs in teams, not in Chat` 이라고 말하고, 검토 전이라 꺼진
//     공급자는 상세로 가는 Review 단추다. 스위치로 끈 등록은 로그인된 채여도 연결이 아니고 다시 켜면 Nabla 와 Chat 에서 다시 켜진다 - WSL 배포판이 둘이면 그 등록의 배포판으로.
//     마지막 공급자를 끄면 Agents 묶음의 줄은 No providers connected 다. 같은 CLI 의 둘째 계정은 구독 줄 아래의 계정 줄이다(저마다의 스위치 · 메뉴).
//     Other providers 는 구독 줄이 대표하지 않는 기반 에이전트와 엔진 전용 에이전트(Chat 의 켜기 스위치)다 - 설치 표를 못 읽으면 기반 에이전트 전부다.
//     줄에서 연 상세는 그 제목이 초점을 받는다(줄과 메뉴가 캔버스에서 빠진다).
//   · 특화 에이전트의 상세는 Engine 구역 그대로이고, ⋯ › Add from agent registry… 는 스위치 없는 추가 화면이다.
// 로스터 · 상태는 agentsTab.js, 엔진 상태 · 한 번 쓰는 주소 · Chat 의 런타임은 engineFixture.js, 설치 표는 settingsConnectFixtures.js 의 CATALOG, `/api/engine/engines` 는
// 이 파일이 메모리 목록으로 답한다 - 실제 엔진 · CLI · 모델 호출은 없다. 엔진의 설정 화면은 가짜 런타임이 그린 그 페이지(`/nabla/engines/<id>`)다. 격리 인스턴스에서 돌린다:
//   python scripts/browser_tests.py agent-hub-chat-engines.spec.js
// 화면 사진은 NABLA_SHOTS 폴더가 있을 때만 그 폴더에 남긴다(밝은 판 · 어두운 판).
import { test, expect } from './nablaTest.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { backToHub, openBaseAgent } from './agentHub.js'
import { openAccountActions, pickProvider } from './frame.js'
import { engineDraft, engineRow, engineStatus, engineViewsReady, stubEngineAgents, stubEngineChat } from './engineFixture.js'
import { CATALOG } from './settingsConnectFixtures.js'
import { stubLoginTerminal } from './login-terminal.js'
import { stubSetup } from './setup-terminal.js'

const SHOTS = process.env.NABLA_SHOTS || ''
const BASE = { runtime: 'cli', effective_harness_mode: 'inherit', agent_class: 'base' }
const CLAUDE = { ...BASE, id: 'claude', name: 'Claude Code', harness_id: 'claude', engine: { command: 'claude', model_id: 'claude-code' },
  provenance: { source: 'harness-catalog', made_as: 'base' } }
const CLAUDE_WORK = { ...BASE, id: 'claude-work', name: 'Claude Code · Work', harness_id: 'claude', engine: { command: 'claude', model_id: 'claude-code' },
  account: { vendor: 'claude', label: 'Work' }, provenance: { source: 'harness-catalog', made_as: 'base' } }
const KIMI = { ...BASE, id: 'kimi', name: 'Kimi', harness_id: 'kimi', engine: { command: 'kimi', model_id: 'kimi-code' },
  provenance: { source: 'harness-catalog', made_as: 'base' } }
const REVIEWER = { id: 'code_reviewer', name: 'Code reviewer', harness_id: 'claude', runtime: 'cli', engine: { model_id: 'claude-code' },
  harness: { soul: 'code_reviewer.md' }, effective_harness_mode: 'inherit', source: 'user', provenance: { source: 'form', made_as: 'custom' }, agent_class: 'custom' }
const ROSTER = [CLAUDE, CLAUDE_WORK, KIMI, REVIEWER]
const SIGNED_IN = { installed: true, logged_in: true, login_available: true, readiness: { state: 'ready', reason: 'Signed in' } }
const STATUSES = { claude: { ...SIGNED_IN, email: 'demo@example.com' }, 'claude-work': { ...SIGNED_IN, email: 'work@example.com' }, kimi: SIGNED_IN, code_reviewer: SIGNED_IN }
const TEAMS_WHY = "Chat has no engine for this agent's CLI, so it works in teams."

const instance = (over = {}) => ({ installed: true, version: '2.1.300', status: 'ready', message: null, auth: 'authenticated', authLabel: 'Claude Max',
  signInInChat: false, running: false, listed: true, pendingEnabled: null, ...over })

function listing() {
  return {
    engine: { state: 'ready', code: null, message: null }, runningKnown: true, keepAwake: null, appliedRevision: 'r1',
    engines: [
      { instanceId: 'claudeAgent', driver: 'claudeAgent', account: 'default', name: 'Claude', useInChat: true, enabled: true, agents: ['claude'], engineOnly: false,
        instance: instance() },
      { instanceId: 'hub-claude-work', driver: 'claudeAgent', account: 'second', name: 'Claude Code (Work)', useInChat: true, enabled: true, agents: ['claude-work'],
        engineOnly: false, instance: instance({ authLabel: 'Claude Team' }) },
      { instanceId: 'muse', driver: 'muse', account: 'default', name: 'Muse Code', useInChat: false, enabled: false, agents: [], engineOnly: true,
        instance: instance({ installed: false, status: 'disabled', auth: 'unknown', authLabel: null }) },
      { instanceId: 'gemini_cli', driver: 'acpRegistry', account: 'added', name: 'Gemini CLI', useInChat: false, enabled: false, agents: [], engineOnly: true,
        instance: instance({ signInInChat: true, auth: 'unauthenticated', authLabel: null }) },
    ],
    agents: {
      claude: { instanceId: 'claudeAgent', driver: 'claudeAgent', account: 'default', refusal: null, live: true, useInChat: true },
      'claude-work': { instanceId: 'hub-claude-work', driver: 'claudeAgent', account: 'second', refusal: null, live: true, useInChat: true },
      kimi: { instanceId: null, driver: null, account: null, refusal: { code: 'unsupported_base', message: TEAMS_WHY }, live: false, useInChat: false },
    },
  }
}

// 둘째 계정의 엔진이 Chat 에서 로그아웃된 판
function signedOutInChat() {
  const doc = listing()
  const work = doc.engines.find((e) => e.instanceId === 'hub-claude-work')
  work.instance = instance({ status: 'error', auth: 'unauthenticated', authLabel: null, message: 'Sign in again.' })
  return doc
}

// 켜졌지만 엔진이 아직 확인하지 않은 CLI - 엔진은 그것을 "안 깔림" 에 경고로 싣는다
const UNCHECKED = { installed: false, version: null, status: 'warning', auth: 'unknown', authLabel: null, message: 'Claude provider status has not been checked in this session yet.' }
const workEngine = (doc) => doc.engines.find((e) => e.instanceId === 'hub-claude-work')

async function openWorkPage(page) {
  const setup = await openProviders(page)
  await pickProvider(setup, 'sub-claude')
  await (await rowMenu(page, setup.getByTestId('connect-account-claude-work'), 'Claude Code · Work')).getByRole('menuitem', { name: 'Open agent page' }).click()
  await expect(page.getByRole('heading', { level: 1, name: 'Claude Code · Work' })).toBeVisible()
}

async function stubEngines(page, doc = listing()) {
  const state = { doc, puts: [], reads: 0 }
  await page.route((url) => url.pathname === '/api/engine/engines' || url.pathname.startsWith('/api/engine/engines/'), (route) => {
    const request = route.request()
    if (request.method() === 'GET') {
      state.reads += 1
      return route.fulfill({ json: state.doc })
    }
    const id = decodeURIComponent(new URL(request.url()).pathname.split('/').at(-1))
    const body = request.postDataJSON()
    state.puts.push({ id, body })
    state.doc = { ...state.doc, engines: state.doc.engines.map((e) => (e.instanceId === id ? { ...e, useInChat: body.enabled, enabled: body.enabled } : e)) }
    return route.fulfill({ json: state.doc })
  })
  await page.route((url) => url.pathname === '/api/engine/keep-awake', (route) => route.fulfill({ json: { keepAwake: null } }))
  return state
}

// `catalog: null` 은 설치 표를 읽지 못한 판(503)이다. `rosterHeld` · `catalogHeld` 는 로스터 · 설치 표 응답을 그 약속이 풀릴 때까지 붙든다 - 읽는 중에 사람이 움직이는 판
async function openHub(page, { roster = ROSTER, statuses = STATUSES, models = [], catalog = CATALOG, engines: doc = listing(), rosterHeld = null,
  catalogHeld = null, loginTerminal = false } = {}) {
  await stubAgentsTab(page, { roster, statuses, models })
  const term = loginTerminal ? await stubLoginTerminal(page) : null
  if (rosterHeld) await page.route('**/api/registry/roster', async (route) => { await rosterHeld; await route.fallback() })
  await page.route((url) => url.pathname === '/api/agent-catalog', async (route) => {
    await catalogHeld
    return catalog ? route.fulfill({ json: catalog }) : route.fulfill({ status: 503, json: { detail: 'The agent catalog is not available' } })
  })
  const chat = await stubEngineChat(page, { statuses: [engineStatus()] })
  await stubEngineAgents(page, { agents: [engineRow('code_reviewer', 'Code reviewer')] })
  const engines = await stubEngines(page, doc)
  await openAgents(page)
  return { chat, engines, term }
}

async function openProviders(page) {
  await backToHub(page)                                                 // Providers 는 홈의 머리 단추다(D708)
  await page.getByTestId('agent-hub-connect-open').click()
  const setup = page.getByTestId('agent-hub-setup')
  await expect(setup.getByTestId('connect-list')).toBeVisible()
  return setup
}

async function rowMenu(page, row, name) {
  await row.getByRole('button', { name: `More actions for ${name}`, exact: true }).click()          // 계정 줄의 ⋯ 도 같은 상세 안이다(`… Claude Code · Work`)
  return page.getByRole('menu')
}

async function shot(page, name, target = page) {
  if (!SHOTS) return
  await target.screenshot({ path: `${SHOTS}/${name}.png` })
}

for (const scheme of ['light', 'dark']) {
  test.describe(`${scheme} theme`, () => {
    test.use({ colorScheme: scheme, viewport: { width: 1440, height: 900 } })
    test.beforeEach(async ({ page }) => {
      await page.addInitScript((t) => { try { localStorage.setItem('nabla.theme', t) } catch { /* 막힌 저장소 */ } }, scheme)
      // 설정 파일의 판이 사본을 덮는다(lib/theme.js 의 `syncThemeFromSettings`) - 그 답의 theme 만 이 판으로 바꾼다
      await page.route('**/api/settings', async (route) => {
        if (route.request().method() !== 'GET') return route.fallback()
        const response = await route.fetch()
        let json = {}
        try { json = await response.json() } catch { json = {} }
        return route.fulfill({ response, json: { ...json, theme: scheme } })
      })
    })

    test('Chat recovery opens the second Claude account and preserves the draft on return', async ({ page }) => {
      const signedOut = { installed: true, logged_in: false, login_available: true, readiness: { state: 'signed_out', reason: 'Sign in required' } }
      await openHub(page, { statuses: { ...STATUSES, 'claude-work': signedOut } })
      await page.locator('.agent-card[data-agent-id="code_reviewer"]').waitFor()            // 로스터를 읽었다 - 둘째 계정은 기본 공급자라 홈에 카드가 없다(D769)
      await page.getByTestId('rail-chat').click()
      await engineViewsReady(page)
      await engineDraft(page).fill('Keep this draft')
      await page.evaluate(() => {
        window.rechecks = 0
        window.__fakeRuntime.host().openPlace({ place: 'agents', agentId: 'claude-work' }, () => { window.rechecks += 1 })
      })
      await expect(page.getByTestId('login-detail-claude-work')).toBeVisible()
      await expect(page.getByTestId('login-detail-claude')).toHaveCount(0)
      await shot(page, `recovery-detail-${scheme}`)
      await page.getByTestId('rail-chat').click()
      await expect(engineDraft(page)).toHaveValue('Keep this draft')
      await expect.poll(() => page.evaluate(() => window.rechecks)).toBe(1)
    })

    test('Sign in in Chat opens the sign-in of that account, and only once', async ({ page }) => {
      const signedOut = { installed: true, logged_in: false, login_available: true, readiness: { state: 'signed_out', reason: 'Sign in required' } }
      await openHub(page, { statuses: { ...STATUSES, 'claude-work': signedOut }, engines: signedOutInChat(), loginTerminal: true })
      await page.locator('.agent-card[data-agent-id="code_reviewer"]').waitFor()
      await page.getByTestId('rail-chat').click()
      await engineViewsReady(page)
      const signIn = () => page.evaluate(() => window.__fakeRuntime.host().openPlace({ place: 'agents', agentId: 'claude-work', signIn: true }, () => {}))
      await signIn()
      const card = page.getByTestId('sign-in-card')
      await expect(card).toBeVisible()
      await shot(page, `recovery-sign-in-${scheme}`)
      await card.getByRole('button', { name: 'Cancel', exact: true }).click()
      await expect(card).toHaveCount(0)
      await expect(page.getByTestId('login-detail-claude-work')).toBeVisible()
      // Chat 이 막힌 까닭도 같은 로그인이다 - 안내는 하나뿐이고 머리에도 Chat 의 단추나 글이 없다
      for (const id of ['agent-chat-problem', 'agent-detail-chat-connect', 'agent-detail-chat-note']) await expect(page.getByTestId(id)).toHaveCount(0)
      await shot(page, `signed-out-page-${scheme}`)
      // 닫은 카드는 상태를 다시 읽어도 저절로 열리지 않는다. 다시 누르면 다시 열린다
      await page.evaluate(() => window.dispatchEvent(new Event('focus')))
      await expect(card).toHaveCount(0)
      await page.getByTestId('rail-chat').click()
      await signIn()
      await expect(card).toBeVisible()
    })

    test('a sign-in that Chat asked for ends in the chat it came from', async ({ page }) => {
      const signedOut = { installed: true, logged_in: false, login_available: true, readiness: { state: 'signed_out', reason: 'Sign in required' } }
      const doc = listing()
      Object.assign(workEngine(doc), { enabled: false, refusal: { code: 'signed_out', message: 'Sign in to this agent before using it in Chat.' },
        instance: instance({ ...UNCHECKED, status: 'disabled' }) })
      await openHub(page, { statuses: { ...STATUSES, 'claude-work': signedOut }, engines: doc, loginTerminal: true })
      await page.locator('.agent-card[data-agent-id="code_reviewer"]').waitFor()
      await page.getByTestId('rail-chat').click()
      await engineViewsReady(page)
      await engineDraft(page).fill('Keep this draft')
      await page.evaluate(() => window.__fakeRuntime.host().openPlace({ place: 'agents', agentId: 'claude-work', signIn: true }, () => {}))
      const card = page.getByTestId('sign-in-card')
      await expect(card).toBeVisible()
      await expect(engineDraft(page)).toBeHidden()
      // 브라우저에서 승인했다 - 서버의 다음 확인부터 로그인이고, 엔진은 그 CLI 를 이제 확인하기 시작한다
      Object.assign(workEngine(doc), { enabled: true, refusal: undefined, instance: instance(UNCHECKED) })
      await page.route('**/api/registry/roster/claude-work/status*', (route) => route.fulfill({ json: { id: 'claude-work', ...SIGNED_IN } }))
      await expect(card).toHaveAttribute('data-stage', 'signed-in', { timeout: 15_000 })
      await expect(page.getByTestId('agent-chat-problem')).toHaveCount(0)
      await expect(engineDraft(page)).toBeVisible({ timeout: 10_000 })
      await expect(engineDraft(page)).toHaveValue('Keep this draft')
    })

    test('Update in Chat opens the update of that program and leads back to the chat, only once', async ({ page }) => {
      const offer = { harness_id: 'claude', name: 'Claude Code', install: 'install claude', update: 'claude update', guide: 'https://example.invalid/claude' }
      const setup = await stubSetup(page, { offers: { claude: offer }, versions: { claude: '1.0.30' } })
      await openHub(page, { statuses: { ...STATUSES, claude: { ...STATUSES.claude, setup: offer } } })
      await page.locator('.agent-card[data-agent-id="code_reviewer"]').waitFor()
      await page.getByTestId('rail-chat').click()
      await engineViewsReady(page)
      await engineDraft(page).fill('Keep this draft')
      const open = (place) => page.evaluate((asked) => {
        window.rechecks = 0
        window.__fakeRuntime.host().openPlace({ place: 'agents', agentId: 'claude', ...asked }, () => { window.rechecks += 1 })
      }, place)
      await open({ update: true })
      const card = page.getByTestId('install-card')
      await expect(card.getByTestId('install-title')).toHaveText('Update Claude Code')
      expect(setup.opened).toEqual([])                                       // 누르기 전에는 아무것도 실행하지 않는다
      await card.getByTestId('install-run').click()
      await expect.poll(() => setup.ws !== null, { timeout: 20_000 }).toBe(true)
      setup.versions.claude = '2.1.310'
      setup.exit(0)
      await expect(card.getByTestId('install-title')).toHaveText('Updated Claude Code: 1.0.30 → 2.1.310')
      await shot(page, `update-from-chat-${scheme}`)
      await card.getByTestId('install-back-to-chat').click()
      await expect(engineDraft(page)).toHaveValue('Keep this draft')
      await expect.poll(() => page.evaluate(() => window.rechecks)).toBe(1)
      await open({})
      await expect(page.getByRole('heading', { level: 1, name: 'Claude Code' })).toBeVisible()
      await expect(card).toHaveCount(0)
    })

    test('an account that is signed in here but not in Chat says so on its page', async ({ page }) => {
      await openHub(page, { engines: signedOutInChat() })
      await openWorkPage(page)
      await expect(page.getByTestId('agent-chat-problem')).toContainText('Not connected in Chat')
      await expect(page.getByTestId('agent-problem')).toHaveCount(0)
    })

    test('an account that Chat still checks is not called disconnected until Chat had its time', async ({ page }) => {
      await page.clock.install()
      const doc = listing()
      workEngine(doc).instance = instance(UNCHECKED)
      const { engines } = await openHub(page, { engines: doc })
      await openWorkPage(page)
      const problem = page.getByTestId('agent-chat-problem')
      await expect(problem).toHaveCount(0)
      const next = async () => {
        const before = engines.reads
        await page.clock.runFor(1500)
        await expect.poll(() => engines.reads).toBeGreaterThan(before)
      }
      await next()
      await expect(problem).toHaveCount(0)
      for (let n = 1; n < 20; n += 1) await next()
      await expect(problem).toContainText('Not connected in Chat')
    })

    test('a provider Chat still checks is not asked to connect, and the list reads again until Chat knows', async ({ page }) => {
      await page.clock.install()
      const doc = listing()
      const claude = doc.engines.find((e) => e.instanceId === 'claudeAgent')
      claude.instance = instance({ ...UNCHECKED, signInInChat: true })
      const { engines } = await openHub(page, { engines: doc })
      const setup = await openProviders(page)
      await pickProvider(setup, 'sub-claude')
      const connect = setup.getByTestId('connect-account-claude-chat-action')
      const next = async () => {
        const before = engines.reads
        await page.clock.runFor(1500)
        await expect.poll(() => engines.reads).toBeGreaterThan(before)
      }
      await next()
      await expect(setup.getByTestId('connect-sub-claude')).toBeVisible()
      await expect(connect).toHaveCount(0)
      // 확인이 끝났고 Chat 의 로그인이 정말 따로 필요하다 - 화면을 다시 열지 않아도 그 단추가 선다
      claude.instance = instance({ signInInChat: true, auth: 'unauthenticated', authLabel: null })
      await next()
      await expect(connect).toHaveText('Sign in to Chat')
    })

    test('a sign-in the server is still checking is asked again until the answer is here', async ({ page }) => {
      let answered = false
      await openHub(page, { roster: [KIMI, REVIEWER], statuses: { ...STATUSES, kimi: { installed: true, logged_in: null, checking: true, login_available: true } } })
      await page.route('**/api/registry/roster/kimi/status*', (route) => (answered ? route.fulfill({ json: { id: 'kimi', ...SIGNED_IN } }) : route.fallback()))
      const setup = await openProviders(page)
      const row = setup.getByTestId('connect-pick-sub-kimi').locator('.list-row-meta')
      await expect(row).toHaveText('Checking')
      answered = true
      await expect(row).toHaveText('Signed in', { timeout: 15_000 })
    })

    test('the home holds only the custom agents, and Providers holds every provider and Chat-only engine with where it runs', async ({ page }) => {
      const { engines } = await openHub(page)
      const home = page.getByTestId('agent-hub-overview')
      const grid = page.getByTestId('agent-grid')
      await expect(grid.locator('.agent-card[data-agent-id="code_reviewer"]')).toBeVisible()
      await expect.poll(() => engines.reads).toBeGreaterThan(0)                             // 엔진 목록을 읽은 뒤에도 Chat 만 아는 엔진(Muse Code · Gemini CLI)은 홈에 서지 않는다
      await expect(grid.locator('.agent-card')).toHaveCount(1)
      for (const name of ['Claude Code', 'Claude Code · Work', 'Kimi', 'Muse Code', 'Gemini CLI']) await expect(home.getByRole('button', { name, exact: true })).toHaveCount(0)
      await expect(home.getByRole('heading', { level: 2 })).toHaveText(['Agents', 'Agent Teams', 'Personal Agents'])   // Default · Specialized 로 나누던 제목이 없다
      await expect(grid.getByTestId('agents-empty')).toHaveCount(0)
      await shot(page, `01-agent-hub-home-${scheme}`)

      const setup = await openProviders(page)
      const list = setup.getByTestId('connect-list')
      for (const id of ['claude', 'kimi']) await expect(list.locator(`[data-agent-id="${id}"]`)).toHaveCount(1)
      await pickProvider(setup, 'sub-claude')
      // 연결된 상세의 메일은 가린 글이다(D703) - 둘째 글은 `Signed in as` 와 가림 글이고 메일 글자는 DOM 에 없다. 목록은 메일 없이 짧은 상태만 싣는다
      await expect(setup.getByTestId('connect-pick-sub-claude').locator('.list-row-meta')).toHaveText('Signed in')
      await expect(setup.getByTestId('connect-account-claude-meta')).toContainText('Signed in as')
      await expect(setup.getByTestId('connect-account-claude-meta')).not.toContainText('demo@example.com')
      // 둘째 계정은 같은 목록의 다음 줄이다 - 저마다의 스위치이고 메일은 가린 글이다
      const work = setup.getByTestId('connect-account-claude-work')
      await expect(setup.getByTestId('connect-sub-claude').getByRole('region', { name: 'Accounts' }).locator('.settings-row-title')).toHaveText(['Claude Code', 'Work'])   // Claude 안이라 계정 이름만 선다 - 읽기 이름은 `Claude Code · Work` 그대로다
      await expect(work.getByRole('switch', { name: /Claude Code · Work/ })).toBeVisible()
      await expect(setup.getByTestId('connect-account-claude-work-meta')).toContainText('Signed in as')
      await expect(setup.getByTestId('connect-account-claude-work-meta')).not.toContainText('work@example.com')
      await expect(work.getByTestId('connect-account-claude-work-switch')).toHaveAttribute('aria-checked', 'true')
      await shot(page, `02-connect-providers-claude-${scheme}`)
      await pickProvider(setup, 'sub-kimi')
      await expect(setup.getByTestId('connect-account-kimi-meta').getByText('Signed in', { exact: true })).toBeVisible()
      await expect(setup.getByTestId('connect-sub-kimi-meta').getByText('Runs in teams, not in Chat', { exact: true })).toBeVisible()
      // 엔진 전용 공급자는 Chat 의 켜기 스위치를 갖는다 - 칩이 없다
      await pickProvider(setup, 'other-engine-muse')
      await expect(setup.getByTestId('connect-other-engine-muse-switch')).toHaveAttribute('aria-checked', 'false')
      await expect(setup.getByTestId('connect-other-engine-muse-pill')).toHaveCount(0)
      await pickProvider(setup, 'other-engine-gemini_cli')
      const gemini = setup.getByTestId('connect-other-engine-gemini_cli-meta')
      await expect(gemini.getByText('Off', { exact: true })).toBeVisible()
      await expect(gemini.getByText('Runs in Chat only', { exact: true })).toBeVisible()
      // 구독 줄이 대표하는 등록(계정 포함)과 특화 에이전트는 따로 서지 않는다
      for (const id of ['claude', 'claude-work', 'kimi', 'code_reviewer']) await expect(setup.getByTestId(`connect-pick-other-agent-${id}`)).toHaveCount(0)
      await shot(page, `02-connect-providers-others-${scheme}`)
    })

    test("an account's Chat settings switches its engine on the engine page, and its agent page opens with a way back home", async ({ page }) => {
      const { chat, engines } = await openHub(page)
      const setup = await openProviders(page)
      await pickProvider(setup, 'sub-claude')
      // 첫 계정도 더한 계정도 ⋯ 이 같다(D884). 켜고 끄기는 그 줄의 스위치다(옛 Remove from Nabla)
      for (const id of ['claude', 'claude-work']) {
        await expect((await openAccountActions(setup, id)).getByRole('menuitem')).toHaveText(['Sign in again', 'Rename…', 'Chat settings…', 'Open agent page', 'Replace account…', 'Sign-out help ↗', 'Remove account'])
        await page.keyboard.press('Escape')
      }
      // 더하기는 설치 표가 계정을 받는다고 말한 것(`accounts_supported`)에만 있다
      await expect(setup.getByTestId('connect-sub-claude-add-account')).toHaveCount(0)
      await (await openAccountActions(setup, 'claude')).getByRole('menuitem', { name: 'Chat settings…' }).click()
      const dialog = page.getByTestId('engine-setup')
      await expect(dialog.getByRole('heading', { name: 'Claude Code' })).toBeVisible()
      await expect(dialog.getByTestId('chat-engine-use')).toHaveAttribute('aria-checked', 'true')
      // 창은 런타임의 그 엔진 페이지를 Nabla 의 문서 안에 그린다 - 로그인은 Chat 과 같은 하나다(엔진 페이지만의 주소를 청하지 않는다)
      await expect(dialog.getByTestId('fake-runtime-page')).toHaveAttribute('data-path', '/nabla/engines/claudeAgent')
      expect(chat.embedBodies).toEqual([{}])
      await shot(page, `03-subscription-chat-settings-${scheme}`)
      await dialog.getByTestId('chat-engine-use').click()
      await expect(dialog.getByTestId('chat-engine-use')).toHaveAttribute('aria-checked', 'false')
      expect(engines.puts).toEqual([{ id: 'claudeAgent', body: { enabled: false } }])
      const reads = engines.reads
      await dialog.getByRole('button', { name: 'Close' }).click()
      await expect(dialog).toHaveCount(0)
      await expect.poll(() => engines.reads).toBeGreaterThan(reads)                    // 닫으면 엔진 목록을 다시 읽는다

      await (await openAccountActions(setup, 'claude')).getByRole('menuitem', { name: 'Open agent page' }).click()
      await expect(page.getByRole('heading', { level: 1, name: 'Claude Code', exact: true })).toBeVisible()
      await expect(page.getByTestId('agent-hub-setup')).toHaveCount(0)
      await expect(page.getByTestId('agent-detail-back')).toHaveAccessibleName('Back to Agent Hub')
      await page.getByTestId('agent-detail-more').click()
      await expect(page.getByTestId('agent-detail-chat-settings')).toBeVisible()          // 그 상세의 Chat settings… 도 그대로다
    })

    test('the second account and the Chat-only engines open their pages, and an engine turns on in Chat from its switch', async ({ page }) => {
      // 줄 메뉴는 어느 스크롤에도 닫힌다(ContextMenu) - 아래쪽 줄까지 스크롤 없이 보이게 창을 키운다(위 줄이 읽히며 높이가 바뀌면 스크롤 고정이 캔버스를 움직인다)
      await page.setViewportSize({ width: 1440, height: 1800 })
      const { engines } = await openHub(page)
      let setup = await openProviders(page)
      await pickProvider(setup, 'sub-claude')
      await (await rowMenu(page, setup.getByTestId('connect-account-claude-work'), 'Claude Code · Work')).getByRole('menuitem', { name: 'Open agent page' }).click()
      await expect(page.getByRole('heading', { level: 1, name: 'Claude Code · Work', exact: true })).toBeVisible()

      setup = await openProviders(page)
      await pickProvider(setup, 'other-engine-gemini_cli')
      await setup.getByTestId('connect-other-engine-gemini_cli-open').click()
      await expect(page.getByTestId('engine-agent-detail')).toHaveAttribute('data-instance-id', 'gemini_cli')
      await expect(page.getByTestId('engine-agent-back')).toHaveAccessibleName('Back to Agent Hub')

      setup = await openProviders(page)
      const gemini = await pickProvider(setup, 'other-engine-gemini_cli')
      await expect(gemini.getByRole('button', { name: /for Gemini CLI$/ })).toHaveCount(2)                 // Chat settings · Agent page
      const toggle = gemini.getByTestId('connect-other-engine-gemini_cli-switch')
      await expect(toggle).toHaveAccessibleName('Turn on Gemini CLI in Chat')
      await toggle.click()
      await expect.poll(() => engines.puts).toEqual([{ id: 'gemini_cli', body: { enabled: true } }])
      await expect(toggle).toHaveAttribute('aria-checked', 'true')
      const meta = gemini.getByTestId('connect-other-engine-gemini_cli-meta')
      await expect(meta.getByText('Signed out', { exact: true })).toBeVisible()                                                // 켜진 뒤의 낱말은 엔진이 알린 로그인이다
      await expect(meta.getByText('Runs in Chat only', { exact: true })).toBeVisible()
      await expect(setup.getByTestId('connect-pick-other-engine-gemini_cli').locator('.list-row-meta')).toHaveText('Signed out')
    })

    test('a provider whose command awaits review says Review in Providers, and Review opens its page', async ({ page }) => {
      // 카탈로그로 들어와 검토 전이라 꺼진 실행 선언(lib/models.js 의 `isCatalogDisabled`) - Agents 묶음의 `Review` 꼬리가 하던 말을 이 줄이 한다
      await openHub(page, { models: [{ id: 'kimi-code', interface: 'cli', command: 'kimi', available: false,
        unavailable_reason: 'Added from the harness catalog; review what it runs' }] })
      const setup = await openProviders(page)
      await expect(setup.getByTestId('connect-pick-sub-kimi').locator('.list-row-meta')).toHaveText('Needs review')
      await pickProvider(setup, 'sub-kimi')
      const review = setup.getByTestId('connect-account-kimi-review')
      await expect(review).toHaveText('Review')
      await expect(review).toHaveAttribute('title', 'Turned off until you review what it runs')
      await expect(setup.getByTestId('connect-account-kimi-pill')).toHaveCount(0)
      await review.click()
      await expect(page.getByRole('heading', { level: 1, name: 'Kimi', exact: true })).toBeVisible()
      await expect(page.getByRole('button', { name: 'Review and enable' })).toBeVisible()
    })

    test('a custom agent keeps its Engine section', async ({ page }) => {
      await openHub(page)
      await page.locator('.agent-card[data-agent-id="code_reviewer"]').getByRole('button', { name: 'Code reviewer' }).click()
      await expect(page.getByRole('heading', { level: 1, name: 'Code reviewer', exact: true })).toBeVisible()
      await expect(page.getByTestId('agent-engine')).toBeVisible()
    })

    test('Add from agent registry… opens the add page without a switch', async ({ page }) => {
      const { chat } = await openHub(page)
      await page.getByTestId('agents-more').click()
      await page.getByRole('menuitem', { name: 'Add from agent registry…' }).click()
      const dialog = page.getByTestId('engine-setup')
      await expect(dialog.getByRole('heading', { name: 'Add an agent' })).toBeVisible()
      await expect(dialog.getByTestId('chat-engine-use')).toHaveCount(0)                 // 추가 화면에는 스위치가 없다 - 만든 agent 는 꺼진 채다
      await expect(dialog.getByTestId('fake-runtime-page')).toHaveAttribute('data-path', '/nabla/engines/add')
      expect(chat.embedBodies).toEqual([{}])
    })

    test('with no custom agent the Agents group is one line, and New agent · Providers stay in the header', async ({ page }) => {
      await openHub(page, { roster: [CLAUDE, KIMI] })
      const empty = page.getByTestId('agent-grid').getByTestId('agents-empty')
      await expect(empty).toContainText('No custom agents yet')
      await expect(page.locator('.agent-card')).toHaveCount(0)
      await expect(empty.locator('span').first()).toHaveAttribute('title', /ready in Chat/)
      await expect(empty.getByRole('button')).toHaveCount(0)                              // 빈 줄은 낱말 한 줄이다 - 머리의 New agent 와 겹치는 단추를 걷었다
      await expect(page.getByTestId('agent-hub-overview')).toBeVisible()                  // 처음 화면은 늘 홈이다(D708 - 기본 고르기가 없다)
      await expect(page.getByTestId('agent-hub-setup')).toHaveCount(0)
      await shot(page, `04-agents-empty-${scheme}`)
      await page.getByTestId('agents-add').click()
      // Chat 에 맡기는 창이 먼저 서고, 손으로 채우는 폼은 그 아래 단추가 연다
      await page.getByTestId('assisted-create-dialog').getByTestId('assisted-create-manual').click()
      await expect(page.getByTestId('specialized-agent-form')).toBeVisible()

      await page.unrouteAll({ behavior: 'ignoreErrors' })
      await openHub(page, { roster: [CLAUDE], statuses: { claude: { installed: true, logged_in: false, login_available: true } } })
      const none = page.getByTestId('agents-empty')
      await expect(none).toContainText('No providers connected')
      await expect(none.getByRole('button')).toHaveCount(0)
      await expect(page.getByTestId('agent-hub-connect-open')).toHaveText(/Providers/)
    })
  })
}

// Codex 리뷰 #1(PR #730)의 회귀 - 기본 공급자는 Agents 묶음에 서지 않으므로 Providers 가 그 상태 · Chat 의 범위 · 상세로 가는 길을 늘 지킨다
test.describe('Providers keeps every provider reachable and its state true', () => {
  // 줄 메뉴는 어느 스크롤에도 닫힌다(ContextMenu) - 줄이 읽히며 높이가 바뀌어도 스크롤이 생기지 않게 창을 키운다
  test.use({ viewport: { width: 1440, height: 1800 } })

  for (const [code, label, word] of [['not_installed', 'Install', 'Not installed'], ['signed_out', 'Sign in', 'Signed out']]) {
    test(`a saved Chat preference stays on when the work account is blocked by ${code}`, async ({ page }) => {
      const doc = listing()
      const refusal = { code }
      doc.engines[1] = { ...doc.engines[1], enabled: false, refusal }
      doc.agents['claude-work'].refusal = refusal
      const statuses = { ...STATUSES, 'claude-work': { installed: code !== 'not_installed', logged_in: false, login_available: true,
        readiness: { state: 'offline', reason_code: 'model_disabled' } } }
      const { term } = await openHub(page, { engines: doc, statuses, loginTerminal: true })
      const setup = await openProviders(page)
      await pickProvider(setup, 'sub-claude')
      const work = setup.getByTestId('connect-account-claude-work')
      await expect(work.getByTestId('connect-account-claude-work-meta')).toContainText('Model disabled')
      await (await rowMenu(page, work, 'Claude Code · Work')).getByRole('menuitem', { name: 'Chat settings…' }).click()
      const dialog = page.getByTestId('engine-setup')
      await expect(dialog.getByRole('switch', { name: 'Use in Chat' })).toBeChecked()
      await expect(dialog.getByTestId('chat-engine-state')).toHaveAttribute('data-word', word)
      await dialog.getByRole('button', { name: label, exact: true }).click()
      await expect(dialog).toHaveCount(0)
      if (code === 'not_installed') {
        await expect(setup.getByTestId('connect-sub-claude').getByTestId('install-card')).toBeVisible()     // 설치는 계정이 아니라 공급자의 일이다
        await expect(work.getByTestId('install-card')).toHaveCount(0)
        expect(term.opened).toEqual([])
        return
      }
      const card = work.getByTestId('sign-in-card')
      await expect(card).toBeVisible()
      await expect.poll(() => term.sockets).toBe(1)
      expect(term.opened.map((entry) => entry.id)).toEqual(['claude-work'])
      await page.clock.install()
      term.exit(0)
      await expect(card.getByTestId('sign-in-step')).toHaveText('Checking sign-in…')
      await page.clock.runFor(30_001)
      await expect(card.getByTestId('sign-in-step')).toHaveText("Couldn't confirm sign-in")
      await expect(card.getByRole('button', { name: 'Try again' })).toBeVisible()
      await card.getByRole('button', { name: 'Try again' }).click()
      await expect.poll(() => term.sockets).toBe(2)
      term.exit(0)
      await expect(card.getByTestId('sign-in-step')).toHaveText('Checking sign-in…')
      statuses['claude-work'] = SIGNED_IN
      await page.clock.runFor(3500)
      await expect(card.getByTestId('sign-in-step')).toHaveText('Signed in')
      await page.clock.runFor(1600)
      await expect(card).toHaveCount(0)
    })
  }

  test('a provider without in-app login shows the official terminal command', async ({ page }) => {
    const statuses = { ...STATUSES, claude: { installed: true, logged_in: false, login_available: false } }
    const { term } = await openHub(page, { statuses, loginTerminal: true })
    const setup = await openProviders(page)
    await pickProvider(setup, 'sub-claude')
    await setup.getByTestId('connect-account-claude-action').click()
    const panel = setup.getByTestId('sign-in-command-panel')
    await expect(panel).toContainText('Use a terminal on this computer.')
    await expect(panel.getByTestId('sign-in-command')).toContainText('claude auth login')
    expect(term.opened).toEqual([])
  })

  test("without in-app login an added account's command names its own folder, so it never replaces the first account", async ({ page, context }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write'])
    const signedOut = { installed: true, logged_in: false, login_available: false }
    const work = { ...CLAUDE_WORK, account: { ...CLAUDE_WORK.account, config_dir: '/home/sam@example.com/.claude-work' } }
    const { term } = await openHub(page, { roster: [CLAUDE, work, KIMI, REVIEWER], statuses: { ...STATUSES, claude: signedOut, 'claude-work': signedOut }, loginTerminal: true })
    const setup = await openProviders(page)
    await pickProvider(setup, 'sub-claude')
    await setup.getByTestId('connect-account-claude-work-action').click()
    const panel = setup.getByTestId('sign-in-command-panel')
    const command = panel.getByTestId('sign-in-command')
    await expect(panel).toContainText('Use a terminal on this computer.')
    await expect(command).toContainText('CLAUDE_CONFIG_DIR=')
    await expect(command).toContainText('claude auth login')
    await expect(command).not.toContainText('sam@example.com')                              // 폴더에 든 메일은 가린 채고, Copy 는 온전한 명령을 담는다
    await command.getByRole('button', { name: 'Copy sign-in command' }).click()
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe("CLAUDE_CONFIG_DIR='/home/sam@example.com/.claude-work' claude auth login")
    await setup.getByTestId('connect-account-claude-action').click()
    await expect(command).not.toContainText('CLAUDE_CONFIG_DIR')
    expect(term.opened).toEqual([])
  })

  test('switching Claude off leaves its CLI signed in but not connected, and switching it on brings it back in Nabla and in Chat', async ({ page }) => {
    const claude = { ...CLAUDE }
    const { engines } = await openHub(page, { roster: [claude, CLAUDE_WORK, KIMI, REVIEWER] })
    const writes = []
    // 서버의 `chat_engines._rows` 처럼 - 기본 instance 는 그 로스터 에이전트가 켜졌을 때만 Chat 에서 켜진다(스위치는 그대로다).
    // Claude Code 의 이 PC 등록은 계정 라우트로 그 등록 하나만 켜고 끈다(둘째 계정은 저마다의 스위치다)
    await page.route('**/api/agent-catalog/accounts/*/enabled', (route) => {
      const body = route.request().postDataJSON()
      writes.push({ id: decodeURIComponent(new URL(route.request().url()).pathname.split('/').at(-2)), body })
      claude.enabled = body.enabled
      engines.doc = {
        ...engines.doc,
        engines: engines.doc.engines.map((e) => (e.instanceId === 'claudeAgent' ? { ...e, enabled: body.enabled && e.useInChat } : e)),
        agents: { ...engines.doc.agents, claude: { ...engines.doc.agents.claude, live: body.enabled } },
      }
      return route.fulfill({ json: { ok: true } })
    })
    const setup = await openProviders(page)
    await pickProvider(setup, 'sub-claude')
    const toggle = setup.getByTestId('connect-account-claude-switch')
    const dialog = page.getByTestId('engine-setup')
    const chatWord = async (word) => {
      await (await openAccountActions(setup, 'claude')).getByRole('menuitem', { name: 'Chat settings…' }).click()
      await expect(dialog.getByTestId('chat-engine-state')).toHaveAttribute('data-word', word)
      await dialog.getByRole('button', { name: 'Close' }).click()
      await expect(dialog).toHaveCount(0)
    }
    await expect(toggle).toHaveAttribute('aria-checked', 'true')
    await toggle.click()
    await expect.poll(() => writes).toEqual([{ id: 'claude', body: { enabled: false } }])
    await expect(toggle).toHaveAttribute('aria-checked', 'false')                      // CLI 는 로그인된 채다 - 상태 명령은 그대로 logged_in 이다
    await expect(setup.getByTestId('connect-account-claude-meta')).not.toContainText('Signed in')
    await expect(page.getByRole('dialog')).toHaveCount(0)                               // 스위치는 확인 창 없이 바뀐다(다시 켜면 된다)
    await expect(setup.getByTestId('connect-account-claude-work-switch')).toHaveAttribute('aria-checked', 'true')   // 둘째 계정은 그대로다
    await chatWord('Unavailable in Chat')                                             // 저장된 Chat 스위치는 켜져 있지만 등록이 꺼져 있다

    await toggle.click()
    await expect.poll(() => writes).toEqual([{ id: 'claude', body: { enabled: false } }, { id: 'claude', body: { enabled: true } }])
    await expect(toggle).toHaveAttribute('aria-checked', 'true')
    await expect(setup.getByTestId('connect-account-claude-meta')).toContainText('Signed in as')
    await chatWord('Ready')                                                           // 다시 켠 뒤의 엔진 목록을 읽었다
  })

  test('with two WSL distros, the switch names the distro of the registration the row shows', async ({ page }) => {
    const wslRow = (distro, agentId) => ({ id: 'claude', name: 'Claude Code', location: `WSL ${distro}`, distro, binary: 'claude', path: '/usr/bin/claude',
      agent_id: agentId, website: 'https://code.claude.com/docs/en/setup', enabled: false, default: false, agents: [] })
    const catalog = { ...CATALOG, distros: ['Ubuntu', 'Debian'],
      installed: [...CATALOG.installed.filter((r) => r.id !== 'claude'), wslRow('Ubuntu', null), wslRow('Debian', 'claude-debian')] }
    const debian = { ...BASE, id: 'claude-debian', name: 'Claude Code · Debian', harness_id: 'claude', enabled: false,
      engine: { command: 'claude', model_id: 'claude-code', wsl_distro: 'Debian' }, provenance: { source: 'harness-catalog', made_as: 'base' } }
    await openHub(page, { roster: [debian, KIMI, REVIEWER], statuses: { ...STATUSES, 'claude-debian': SIGNED_IN }, catalog })
    const writes = []
    await page.route('**/api/agent-catalog/*/enabled', (route) => {
      const body = route.request().postDataJSON()
      writes.push(body)
      debian.enabled = body.enabled
      return route.fulfill({ json: catalog })
    })
    const setup = await openProviders(page)
    await pickProvider(setup, 'sub-claude')
    await expect(setup.getByTestId('connect-sub-claude').getByRole('switch')).toHaveCount(1)      // 등록이 있는 배포판의 계정 하나뿐이다
    const toggle = setup.getByTestId('connect-account-claude-debian-switch')
    await expect(toggle).toHaveAttribute('aria-checked', 'false')
    // WSL 등록은 계정 라우트가 받지 않는다 - 그 CLI 의 등록 켜기(설치 표의 길)에 그 등록의 배포판을 싣는다
    await toggle.click()
    await expect.poll(() => writes).toEqual([{ distro: 'Debian', enabled: true }])                // 첫 배포판(Ubuntu)이 아니다 - 그쪽에는 등록이 없다
    await expect(toggle).toHaveAttribute('aria-checked', 'true')
    await toggle.click()
    await expect.poll(() => writes).toEqual([{ distro: 'Debian', enabled: true }, { distro: 'Debian', enabled: false }])
  })

  test('when the install table cannot be read, a provider switched off still reads Off and keeps its switch', async ({ page }) => {
    await openHub(page, { roster: [{ ...CLAUDE, enabled: false }, REVIEWER], catalog: null })
    const setup = await openProviders(page)
    await expect(setup.getByTestId('connect-pick-sub-claude').locator('.list-row-meta')).toHaveText('Off')
    await expect(setup.getByTestId('connect-account-claude-switch')).toHaveAttribute('aria-checked', 'false')
    await pickProvider(setup, 'sub-claude')
    await expect(setup.getByTestId('connect-account-claude-meta')).not.toContainText('Signed in')    // CLI 는 로그인된 채지만 끈 공급자는 이어진 것이 아니다
    await expect(setup.getByTestId('connect-account-claude-action')).toHaveCount(0)
  })

  test('removing the last connected provider turns the Agents group line into No providers connected', async ({ page }) => {
    const claude = { ...CLAUDE }
    await openHub(page, { roster: [claude] })
    await page.route('**/api/agent-catalog/accounts/*/enabled', (route) => {
      claude.enabled = route.request().postDataJSON().enabled
      return route.fulfill({ json: { ok: true } })
    })
    const empty = page.getByTestId('agents-empty')
    await expect(empty).toContainText('No custom agents yet')
    const setup = await openProviders(page)
    await setup.getByTestId('connect-account-claude-switch').click()
    await expect(setup.getByTestId('connect-account-claude-switch')).toHaveAttribute('aria-checked', 'false')
    await backToHub(page)
    await expect(empty).toContainText('No providers connected')                                    // CLI 는 로그인된 채지만 Nabla 에서 끈 공급자는 이어진 것이 아니다
    await expect(empty.getByRole('button')).toHaveCount(0)                                         // Providers 는 머리의 단추 하나다
  })

  test('when the install table cannot be read, the list still holds every registered provider and opens its page', async ({ page }) => {
    const openrouter = { ...BASE, id: 'openrouter', name: 'OpenRouter', runtime: 'openai_compat', engine: { model_id: 'openrouter-auto' },
      provenance: { source: 'form', made_as: 'base' } }
    await openHub(page, { roster: [CLAUDE, openrouter, REVIEWER], statuses: { ...STATUSES, openrouter: { installed: true, key: 'set' } }, catalog: null })
    const setup = await openProviders(page)
    await expect(setup.getByTestId('connect-catalog-error').getByRole('button', { name: 'Retry' })).toBeVisible()
    await expect(setup.getByTestId('connect-pick-other-agent-openrouter')).toContainText('OpenRouter')
    await expect(setup.getByTestId('connect-pick-sub-claude')).toContainText('Signed in')              // 이미 들인 구독은 로스터와 제 상태로 선다
    await expect(setup.getByTestId('connect-pick-other-agent-claude')).toHaveCount(0)
    await expect(setup.getByTestId('connect-pick-other-agent-code_reviewer')).toHaveCount(0)
    await pickProvider(setup, 'other-agent-openrouter')
    await setup.getByTestId('connect-other-agent-openrouter-open').click()
    await expect(page.getByRole('heading', { level: 1, name: 'OpenRouter', exact: true })).toBeVisible()
  })

  test('a connected CLI this Chat build has no engine for says it runs in teams, not in Chat', async ({ page }) => {
    const cursor = { ...BASE, id: 'cursor', name: 'Cursor', harness_id: 'cursor', engine: { command: 'cursor-agent', model_id: 'cursor-cli' },
      provenance: { source: 'harness-catalog', made_as: 'base' } }
    const doc = listing()
    // 드라이버 표에는 있지만 이 Chat 판의 엔진에 없다(D685 뒤의 Cursor) - 서버가 거절을 싣지 않은 꼴(`refusal: null`)이어도 화면이 그 까닭을 말한다
    doc.agents.cursor = { instanceId: null, driver: 'cursor', account: 'default', refusal: null, live: true, useInChat: true }
    await openHub(page, { roster: [...ROSTER, cursor], statuses: { ...STATUSES, cursor: SIGNED_IN }, engines: doc })
    const setup = await openProviders(page)
    await pickProvider(setup, 'sub-cursor')
    await expect(setup.getByTestId('connect-account-cursor-switch')).toHaveAttribute('aria-checked', 'true')
    await expect(setup.getByTestId('connect-account-cursor-meta').getByText('Signed in', { exact: true })).toBeVisible()
    await expect(setup.getByTestId('connect-sub-cursor-meta').getByText('Runs in teams, not in Chat', { exact: true })).toBeVisible()
  })

  // 마우스 없이 계정의 ⋯ 을 열고 `Open agent page` 까지 내려가 누른다
  const openAgentPageFromTheKeyboard = async (page, setup, id) => {
    await setup.getByTestId(`connect-account-${id}`).getByRole('button', { name: /^More actions for / }).focus()
    await page.keyboard.press('Enter')
    const item = page.getByRole('menuitem', { name: 'Open agent page' })
    await expect(item).toBeVisible()
    await expect(async () => {
      await page.keyboard.press('ArrowDown')
      await expect(item).toBeFocused({ timeout: 200 })
    }).toPass()
    await page.keyboard.press('Enter')
  }

  test('opening a provider page from the keyboard moves focus to that page, never to the page body', async ({ page }) => {
    await openHub(page)
    let setup = await openProviders(page)
    // 계정이 하나인 줄에서 Shift+F10 은 켜고 끄기와 그 계정의 ⋯ 를 합친 메뉴이고 첫 켜진 줄이 초점을 받는다. 위 · 아래 화살표는 줄 사이를 옮긴다
    await setup.getByTestId('connect-pick-sub-kimi').locator('[data-list-row-trigger]').focus()
    await page.keyboard.press('Shift+F10')
    await expect(page.getByRole('menuitem', { name: 'Turn off' })).toBeFocused()
    await expect(page.getByRole('menuitem', { name: 'Sign in again' })).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(setup.getByTestId('connect-pick-sub-kimi').locator('[data-list-row-trigger]')).toBeFocused()
    // 계정이 여럿이면 어느 것을 끄는지 알 수 없다 - 메뉴는 저마다의 줄에만 있다
    await setup.getByTestId('connect-pick-sub-claude').locator('[data-list-row-trigger]').focus()
    await page.keyboard.press('Shift+F10')
    await expect(page.getByRole('menuitem', { name: 'Turn off' })).toHaveCount(0)
    await page.keyboard.press('ArrowDown')
    await page.keyboard.press('Enter')
    await expect(setup.getByTestId('connect-pick-sub-chatgpt')).toHaveAttribute('aria-current', 'true')
    await page.keyboard.press('ArrowUp')
    await page.keyboard.press('Enter')
    await openAgentPageFromTheKeyboard(page, setup, 'claude')
    await expect(page.getByTestId('agent-detail').getByRole('heading', { level: 1, name: 'Claude Code', exact: true })).toBeFocused()

    // 엔진 전용 에이전트의 Open 도 같다 - 그 상세 제목이 받는다
    setup = await openProviders(page)
    await pickProvider(setup, 'other-engine-gemini_cli')
    await setup.getByTestId('connect-other-engine-gemini_cli-open').focus()
    await page.keyboard.press('Enter')
    await expect(page.getByTestId('engine-agent-detail').getByRole('heading', { level: 1, name: 'Gemini CLI', exact: true })).toBeFocused()
    expect(await page.evaluate(() => document.activeElement?.tagName)).not.toBe('BODY')
  })

  // Codex 재확인 #4 · #5 P2 - 로스터를 읽는 중에 Agent page 의 Open 을 누르면 상세가 로스터 뒤에 선다. 그사이 캔버스가 비어 초점이 BODY 로 떨어졌고(#4 - production 빌드
  // 40번 중 14번 제목을 놓쳤다), 그때 누른 Tab 은 레일의 첫 단추로 가 도착지를 버리게 했다(#5). 이제 읽는 자리(`agent-hub-detail-loading`)의 제목이 초점을 받는다
  const loadingTitle = (page) => page.getByTestId('agent-hub-detail-loading').getByRole('heading', { level: 1 })
  const openClaudePageFromTheKeyboard = async (page) => {
    let release
    await openHub(page, { rosterHeld: new Promise((resolve) => { release = resolve }) })
    await expect(page.getByTestId('agent-grid').getByTestId('agents-loading')).toBeVisible()   // 홈이 로스터를 읽는 중이다
    const setup = await openProviders(page)
    await openAgentPageFromTheKeyboard(page, setup, 'claude')
    await expect(page.getByTestId('agent-detail')).toHaveCount(0)
    await expect(loadingTitle(page)).toBeFocused()
    return release
  }

  test('an agent page that renders only after the roster arrives takes the focus from its loading title, and Tab meanwhile stays there', async ({ page }) => {
    const release = await openClaudePageFromTheKeyboard(page)
    await page.keyboard.press('Tab')
    await expect(loadingTitle(page)).toBeFocused()
    release()
    await expect(page.getByTestId('agent-detail').getByRole('heading', { level: 1, name: 'Claude Code', exact: true })).toBeFocused()
  })

  test('a late agent page never takes the focus back from where Shift+Tab moved it meanwhile', async ({ page }) => {
    const release = await openClaudePageFromTheKeyboard(page)
    await page.keyboard.press('Shift+Tab')
    const moved = await page.evaluate(() => {
      const el = document.activeElement
      if (!el || el === document.body) return 'BODY'
      el.setAttribute('data-moved-here', '')
      return el.closest('[data-testid="agent-hub-detail-loading"]') ? 'loading' : 'elsewhere'
    })
    expect(moved).toBe('elsewhere')
    release()
    await expect(page.getByTestId('agent-detail')).toBeVisible()
    await expect(page.locator('[data-moved-here]')).toBeFocused()
  })

  // Codex 재확인 #5 P2 - 그 CLI 의 등록이 계정(`claude-work`) 하나뿐이면 설치 표가 그 계정을 Claude 의 대표로 고른다. 설치 표보다 먼저 그 줄이 다른 공급자로 섰다가
  // 설치 표가 오면 구독으로 옮겨 가, 그 줄이 쥔 초점이 BODY 로 떨어졌다. 두 칸 화면의 목록은 앞 묶음을 읽기 전에는 뒤 묶음을 세우지 않는다 - 줄은 늘 아래로만 는다(D760)
  test('rows only ever grow downwards while the screen reads, so a focused row keeps its focus and an account never stands as its own provider', async ({ page }) => {
    let releaseCatalog
    let releaseRoster
    const catalog = { ...CATALOG, installed: CATALOG.installed.map((r) => (r.id === 'claude' ? { ...r, agent_id: 'claude-work' } : r)) }
    await openHub(page, { roster: [CLAUDE_WORK, KIMI, REVIEWER], catalog, catalogHeld: new Promise((resolve) => { releaseCatalog = resolve }),
      rosterHeld: new Promise((resolve) => { releaseRoster = resolve }) })
    const setup = await openProviders(page)
    const rows = setup.getByTestId('connect-list').locator('[data-testid^="connect-pick-"]')
    await expect(setup.getByTestId('connect-checking')).toBeVisible()
    await expect(rows).toHaveCount(0)
    releaseCatalog()
    const first = rows.first()
    await expect(first).toHaveAttribute('data-testid', 'connect-pick-sub-claude')
    await expect(setup.getByTestId('connect-pick-other-engine-gemini_cli')).toHaveCount(0)
    await first.locator('[data-list-row-trigger]').focus()
    releaseRoster()
    await expect(setup.getByTestId('connect-pick-other-engine-gemini_cli')).toBeVisible()
    await expect(first).toHaveAttribute('data-testid', 'connect-pick-sub-claude')
    await expect(first.locator('[data-list-row-trigger]')).toBeFocused()
    // 계정은 구독의 대표가 되지 않고 그 상세 안 제 계정 줄에 선다(켜고 끌 때 줄 사이를 옮기지 않는다)
    await expect(setup.getByTestId('connect-account-claude-work')).toContainText('Signed in as')
    await expect(setup).not.toContainText('work@example.com')
    await expect(setup.getByTestId('connect-pick-other-agent-claude-work')).toHaveCount(0)
  })
})

// 채팅에서 저장한 기억의 쓴 쪽은 `basic:<엔진 계정>` 이다(D770) - 한 에이전트의 기억 창이 팀 · 루틴에서 쓴 것과 함께 모은다. Chat 에 엔진이 없는 에이전트는 제 id 만이다
test('View memory gathers what an agent saved in teams and in Chat', async ({ page }) => {
  const asked = []
  await openHub(page)
  await page.route((url) => url.pathname.startsWith('/api/memory/'), (route) => {
    const url = new URL(route.request().url())
    if (url.pathname !== '/api/memory/search') return route.fulfill({ json: { available: true, entries: 1 } })
    asked.push(url.searchParams.get('agent'))
    return route.fulfill({ json: { mode: 'recent', results: [{ id: 'mem_chat', scope: 'personal', task_id: null, kind: 'semantic', status: 'inferred', version: 1, tags: [],
      body: 'Prefers short replies.', provenance: { origin: 'agent_api', agent: 'basic:claudeAgent' }, agent_name: 'Claude', updated_at: '2026-12-20T01:00:00Z' }] } })
  })
  const open = async (id) => {
    await openBaseAgent(page, id)
    await page.getByRole('button', { name: 'More actions for this agent' }).click()
    await page.getByRole('menuitem', { name: 'View memory' }).click()
    await expect(page.getByTestId('agent-memory').getByTestId('memory-card')).toHaveCount(1)
  }
  await open('claude')
  expect(asked.at(-1)).toBe('claude,basic:claudeAgent')
  await expect(page.getByTestId('agent-memory').getByTestId('memory-saved-by')).toHaveText('Saved by Claude')
  await expect(page.getByTestId('agent-memory').getByRole('radio', { name: 'Private' })).toBeVisible()
  await page.keyboard.press('Escape')
  await open('kimi')
  expect(asked.at(-1)).toBe('kimi')
})
