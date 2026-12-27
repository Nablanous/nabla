// 첫 실행 경험(D512) - 로그인 화면 · 로그인 직후 스스로 열리는 환영 창과 그 기록 · 둘러보기 · 레일의 계정 메뉴 · 빈 화면과 첫 읽기의 뼈대.
// 서버 없이 `/api/*` 를 people.js 의 page.route 로 지어낸다(온보딩 기록의 쓰기는 `writes` 에 쌓인다). 바깥 주소(Google 사진)도 page.route 로 받아 밖으로 나가지 않는다.
// `NABLA_FIRST_RUN_SHOTS=<폴더>` 를 주면 화면을 그 폴더에 PNG 로 남긴다(추적하지 않는 `artifacts/first-run-ux/` 에 둔다).
import { mkdirSync } from 'node:fs'
import path from 'node:path'
import { test, expect as baseExpect } from './nablaTest.js'
import { SERVER, json, loopbackTeamStatus, openApp, ownerStatus, remoteTeamStatus, soloGoogleStatus, stubApi } from './people.js'
import { openInbox, rail, railItem } from './frame.js'

const expect = baseExpect.configure({ timeout: 15_000 })
test.use({ storageState: { cookies: [], origins: [] }, extraHTTPHeaders: {}, viewport: { width: 1280, height: 860 } })

const SHOTS = process.env.NABLA_FIRST_RUN_SHOTS || ''
async function shot(page, name, options = {}) {
  if (!SHOTS) return
  mkdirSync(SHOTS, { recursive: true })
  await page.screenshot({ path: path.join(SHOTS, `${name}.png`), animations: 'disabled', ...options })
}

const SOLO = { authenticated: true, via: 'session' }
const AGENTS = [
  { id: 'claude', name: 'Claude Code', runtime: 'cli' },
  { id: 'codex', name: 'Codex', runtime: 'cli' },
  { id: 'gemini', name: 'Gemini CLI', runtime: 'cli' },
]
const STATUS = {
  claude: { installed: true, logged_in: true, readiness: { state: 'ready' } },
  codex: { installed: true, logged_in: false, readiness: { state: 'unknown' } },
  gemini: { installed: true, logged_in: true, readiness: { state: 'ready' } },
}
const FIRST = { state: 'new', at: null, auto_open: true }
const account = (page) => page.getByRole('dialog', { name: 'Account' })
const PICTURE = 'https://lh3.googleusercontent.com/a/first-run-ux-test=s96-c'
// 1x1 의 파란 PNG - 사진 자리를 채운다
const PIXEL = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk4P9fDwAEhAGAGqk3sQAAAABJRU5ErkJggg==', 'base64')

/** 앱을 여는 데 필요한 것과 온보딩 기록을 지어낸다. `onboarding` 은 서버의 첫 답이고 쓰기는 `state.writes` 에 쌓이며 답을 바꾼다. */
function world({ status = SOLO, roster = AGENTS, projects = [], onboarding = FIRST, me = null } = {}) {
  const state = { answer: onboarding, writes: [], logouts: 0, signedIn: true }
  const table = {
    'GET /api/auth/status': () => json(state.signedIn ? status : { authenticated: false, via: null }),
    'POST /api/auth/logout': () => { state.logouts += 1; state.signedIn = false; return json({ ok: true }) },
    'POST /api/auth/bootstrap': json({ detail: 'Not from this browser' }, 403),
    'GET /api/registry/roster': json(roster),
    'GET /api/registry/models': json([]),
    'GET /api/registry/roster/:id/status': (_request, { id }) => json(STATUS[id] || null),
    'GET /api/platform-agents': json({ agents: [{ id: 'del', name: 'Del', available: true }] }),
    'GET /api/presence': json({ server: SERVER, people: [
      { id: 'usr_owner', name: 'Pat Owner', access_role: 'owner', where: 'this_pc', since: new Date(Date.now() - 600_000).toISOString() },
      { id: 'usr_ada', name: 'Ada Lovelace', access_role: 'editor', where: 'shared', since: new Date(Date.now() - 120_000).toISOString() },
    ] }),
    'GET /api/projects': () => (projects === null ? json({ detail: 'Not Found' }, 404) : json(projects)),
    'GET /api/onboarding': () => (state.answer === 404 ? json({ detail: 'Not Found' }, 404) : json(state.answer)),
    'PUT /api/onboarding': (request) => {
      const next = request.postDataJSON()?.state
      state.writes.push(next)
      state.answer = { state: next, at: '2026-10-28T01:00:00Z', auto_open: next === 'new' }
      return json(state.answer)
    },
  }
  if (me) table['GET /api/auth/me'] = json(me)
  return { state, table }
}

// ── 로그인 화면 ───────────────────────────────────────────────────────────────────────────────────
test.describe('sign-in screen', () => {
  test('a wide window shows one centered column with one heading and the same buttons, and no product panel', async ({ page }) => {
    const api = await stubApi(page, { 'GET /api/auth/status': json(soloGoogleStatus()), 'POST /api/auth/bootstrap': json({ detail: 'No' }, 403) })
    await page.goto('/')
    await expect(page.getByRole('heading', { name: /^Sign in (to Nabla|again)$/ })).toBeVisible()
    await expect(page.getByRole('heading')).toHaveCount(1)
    await expect(page.getByTestId('sign-in-brand')).toHaveCount(0)                       // 옛 소개 면은 걷었다(D698)
    await expect(page.getByTestId('sign-in-card')).toContainText('Your coding agents, in one place.')
    await expect(page.getByRole('button', { name: 'Continue with Google' })).toBeVisible()
    // 서버가 이 화면의 자동 로그인을 거절했으니(403) `Continue on this computer` 는 내밀지 않는다 - 로그아웃 뒤의 덮개가 그 단추를 보인다
    await expect(page.getByRole('button', { name: 'Continue offline' })).toHaveCount(0)
    for (const tag of ['img', 'b', 'i', 'aside']) await expect(page.locator(tag)).toHaveCount(0)
    await expect(page.getByRole('status')).toHaveCount(0)
    await expect(page.getByRole('alert')).toHaveCount(0)
    expect(api.unexpected).toEqual([])
    await shot(page, '01-sign-in-wide-light')
    await page.emulateMedia({ colorScheme: 'dark' })
    await page.evaluate(() => document.documentElement.setAttribute('data-theme', 'dark'))
    await shot(page, '02-sign-in-wide-dark')
  })

  test('a phone-sized window keeps one column and the address shown once', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 780 })
    await stubApi(page, { 'GET /api/auth/status': json(remoteTeamStatus()) })
    await page.goto('/')
    await expect(page.getByRole('heading', { name: /^Sign in (to Nabla|again)$/ })).toBeVisible()
    await expect(page.getByTestId('sign-in-brand')).toHaveCount(0)
    await expect(page.getByText(new URL(page.url()).host, { exact: false })).toHaveCount(1)
    const card = await page.getByTestId('sign-in-screen').boundingBox()
    expect(card.width).toBeLessThanOrEqual(390)
    await shot(page, '03-sign-in-phone-shared-address')
  })

  test('while the first status read is in flight the app frame is drawn as a skeleton, not a sign-in card', async ({ page }) => {
    let release
    const gate = new Promise((resolve) => { release = resolve })
    const { table } = world({ onboarding: { state: 'completed', at: 'x', auto_open: false } })
    table['GET /api/auth/status'] = async () => { await gate; return json(SOLO) }
    await stubApi(page, table)
    await page.goto('/')
    await expect(page.getByTestId('app-loading')).toBeVisible()
    await expect(page.getByRole('status').filter({ hasText: 'Connecting to Nabla…' })).toHaveCount(1)
    await expect(page.getByRole('heading', { name: /^Sign in (to Nabla|again)$/ })).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Chat', exact: true })).toHaveCount(0)
    await shot(page, '04-connecting-skeleton')
    release()
    await expect(railItem(page, 'Chat')).toBeVisible()
    await expect(page.getByTestId('app-loading')).toHaveCount(0)
  })

  test('this computer without Google sign-in still explains itself in the new layout', async ({ page }) => {
    await stubApi(page, { 'GET /api/auth/status': json(loopbackTeamStatus({ sign_in: [], reason: 'Google sign-in needs its settings' })) })
    await page.goto('/')
    await expect(page.getByRole('heading', { name: /^Sign in (to Nabla|again)$/ })).toBeVisible()
    await expect(page.getByText('Google sign-in needs its settings')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Continue with Google' })).toHaveCount(0)
  })
})

// ── 레일의 계정 메뉴 ──────────────────────────────────────────────────────────────────────────────
test.describe('account menu', () => {
  const done = { onboarding: { state: 'completed', at: 'x', auto_open: false } }

  test('the owner in shared mode sees their face, profile, who is here, Settings and Sign out', async ({ page }) => {
    const { table } = world({ status: ownerStatus(), ...done })
    await stubApi(page, table)
    await openApp(page)
    const trigger = railItem(page, 'Account')
    await expect(trigger).toBeVisible()
    await expect(trigger.getByTestId('avatar')).toHaveAttribute('data-initials', 'PO')
    // 레일에는 보이는 낱말이 없다 - 얼굴 밑 이름 줄은 걷었다(D576, 머리글자는 그림이다)
    expect(await rail(page).evaluate((el) => el.innerText.match(/\p{L}+/gu) || [])).toEqual([])
    await expect(page.getByTestId('sidebar-footer').locator('[data-rail-item]').last()).toHaveAccessibleName('Account')   // 계정은 왼쪽 아래 구석이다(D531)
    await trigger.click()
    const menu = account(page)
    await expect(menu).toBeVisible()
    await expect(menu.getByTestId('account-name')).toHaveText('Pat Owner')
    await expect(menu.getByTestId('account-role')).toHaveText('Owner')
    await expect(menu.getByRole('menuitem', { name: 'Runs' })).toBeFocused()                  // 첫 포커스는 묶음의 첫 줄이다(D746 - Benchmarks 줄은 걷었다)
    // 서버 · 사람 표시는 Sign out 아래 접지 않고 선다(D746 - 접힌 Details 와 그 안의 Signed in from 은 걷었다)
    await expect(menu.getByRole('button', { name: 'Details' })).toHaveCount(0)
    await expect(menu.getByTestId('account-where')).toHaveCount(0)
    await expect(menu.getByTestId('server-badge')).toContainText(SERVER.host)
    await expect(menu.getByTestId('sidebar-presence')).toHaveText('2 people here')
    await expect(menu.getByTestId('sidebar-whos-here').getByTestId('presence-row')).toHaveCount(2)
    await expect(menu.getByTestId('sidebar-whos-here')).toContainText('Pat Owner (you)')
    await shot(page, '13-account-menu-shared-owner')
    await menu.getByRole('menuitem', { name: 'Usage' }).focus()
    await page.keyboard.press('ArrowDown')
    // D674 - Organization 줄은 걷었다(조직은 Workspace 에 있다). Usage 다음은 Settings 이고, 이 PC 의 사람은 Settings › Account 에 바로 선다
    await expect(menu.getByRole('menuitem', { name: 'Organization' })).toHaveCount(0)
    await expect(menu.getByRole('menuitem', { name: 'Settings', exact: true })).toBeFocused()
    await page.keyboard.press('Enter')
    const settings = page.getByTestId('settings')
    await expect(settings).toBeVisible()
    await settings.getByTestId('settings-nav-account').click()
    await expect(settings.getByTestId('settings-people').getByTestId('members-settings')).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(settings).toHaveCount(0)
  })

  // D710 - 아무도 로그인하지 않았으면(한 사람 모드의 자동 로그인 - 상태에 사람이 없고 Nabla Account 도 로그인하지 않았다) 옛 사람 모양 아이콘의 얼굴 원을 그리지 않는다.
  // 묶음은 Settings 톱니로 끝나고, 메뉴의 Sign out 이 하던 일(이 브라우저에서 나가기)은 Settings › Account 의 This browser 가 한다
  test('one person on this computer and nobody signed in: no face in the rail, the footer ends with Settings, and Sign out of this browser covers the app', async ({ page }) => {
    const { state, table } = world(done)
    table['GET /api/connect/status'] = json({ signed_in: false, account: null })
    const api = await stubApi(page, table)
    await openApp(page)
    await expect(railItem(page, 'Settings')).toBeVisible()
    await expect(railItem(page, 'Account')).toHaveCount(0)
    await expect(rail(page).getByTestId('avatar')).toHaveCount(0)
    await expect(page.getByTestId('sidebar-footer').locator('[data-rail-item]').last()).toHaveAccessibleName('Settings')
    expect(await rail(page).evaluate((el) => el.innerText.match(/\p{L}+/gu) || [])).toEqual([])
    await shot(page, '14-rail-solo-signed-out')
    expect(api.calls).not.toContain('GET /api/presence')
    await railItem(page, 'Settings').click()
    const settings = page.getByTestId('settings')
    await settings.getByTestId('settings-nav-account').click()
    await expect(settings.getByTestId('settings-nabla-account-sign-in')).toBeVisible()          // 로그인(Nabla Account)도 여기다
    await settings.getByRole('button', { name: 'Sign out of this browser', exact: true }).click()
    await expect.poll(() => state.logouts).toBe(1)
    await expect(page.getByRole('dialog', { name: 'Sign in to Nabla', exact: true })).toBeVisible()
    await expect(account(page)).toHaveCount(0)
    await shot(page, '15-signed-out-cover')
  })

  test('the owner signed in to the Nabla Account on this computer gets the face back, with initials from that account', async ({ page }) => {
    const { table } = world(done)
    table['GET /api/connect/status'] = json({ signed_in: true, account: { user_id: 'u1', email: 'pat@example.com', tier: 'pro' } })
    const api = await stubApi(page, table)
    await openApp(page)
    const trigger = railItem(page, 'Account')
    await expect(trigger.getByTestId('avatar')).toHaveAttribute('data-initials', 'P')
    await expect(page.getByTestId('sidebar-footer').locator('[data-rail-item]').last()).toHaveAccessibleName('Account')
    await trigger.click()
    const menu = account(page)
    await expect(menu.getByTestId('account-name')).toHaveText('Owner')
    await expect(menu.getByTestId('account-role')).toHaveCount(0)                  // 이름이 곧 역할 이름이라 칩이 같은 낱말을 되풀이하지 않는다(D537)
    await expect(menu.getByTestId('account-email')).toHaveAttribute('data-shown', 'false')   // 그 계정의 메일은 가린 글이다(D703)
    await expect(menu.getByRole('menuitem', { name: 'Sign out' })).toBeVisible()           // 그 계정에서 나간다
    await shot(page, '14b-account-menu-solo-nabla-account')
    // 한 사람 모드의 주인 - 조직 줄이 없고(D674), Sign out 아래에는 아무것도 없다(D746 - 접힌 Details 를 걷었다). 공유 구역(Who's here)도 접속 표시 읽기도 없다
    await expect(menu.getByRole('menuitem', { name: 'Organization' })).toHaveCount(0)
    await expect(menu.getByRole('button', { name: 'Details', exact: true })).toHaveCount(0)
    await expect(menu.getByTestId('account-where')).toHaveCount(0)
    await expect(menu.getByTestId('account-sharing')).toHaveCount(0)
    await expect(menu.getByTestId('sidebar-whos-here')).toHaveCount(0)
    expect(api.calls).not.toContain('GET /api/presence')
  })

  test('the Connect photo loads on the rail and menu without a referrer and falls back on error', async ({ page }) => {
    const { table } = world(done)
    let picture = PICTURE
    table['GET /api/connect/status'] = () => json({ signed_in: true, account: { email: 'pat@example.com', picture } })
    await stubApi(page, table)
    const referrers = []
    await page.route('https://lh3.googleusercontent.com/**', (route) => {
      referrers.push(route.request().headers().referer ?? '')
      return route.request().url() === PICTURE
        ? route.fulfill({ contentType: 'image/png', body: PIXEL })
        : route.fulfill({ status: 404, body: '' })
    })
    await openApp(page)
    const trigger = railItem(page, 'Account')
    await trigger.click()
    const faces = [trigger.getByTestId('avatar'), account(page).getByTestId('account-header').getByTestId('avatar')]
    for (const face of faces) {
      await expect(face.locator('img')).toHaveAttribute('src', PICTURE)
      await expect(face.locator('img')).toHaveJSProperty('naturalWidth', 1)
    }
    expect(referrers.length).toBeGreaterThan(0)
    expect(referrers.every((value) => !value)).toBe(true)
    picture = PICTURE + '-missing'
    await page.evaluate(() => window.dispatchEvent(new Event('nabla:connect-auth-changed')))
    for (const face of faces) await expect(face).toHaveAttribute('data-initials', 'P')
  })

  test('a member on this computer sees their own email from /api/auth/me and no Members entry', async ({ page }) => {
    const member = { authenticated: true, via: 'account', sign_in: ['google'], person: { id: 'usr_ada', name: 'Ada Lovelace', access_role: 'editor' } }
    const { table } = world({ status: member, ...done, me: { id: 'usr_ada', name: 'Ada Lovelace', email: 'ada@example.com', access_role: 'editor', via: 'google', remote: false, expires: '2026-11-04T00:00:00Z' } })
    await stubApi(page, table)
    await openApp(page)
    await railItem(page, 'Account').click()
    const menu = account(page)
    await expect(menu.getByTestId('account-email')).toHaveAttribute('data-shown', 'false')     // 자기 메일도 가린 글이다(D703)
    await menu.getByTestId('account-email-toggle').click()
    await expect(menu.getByTestId('account-email')).toContainText('ada@example.com')
    await expect(menu.getByTestId('account-role')).toHaveText('Editor')
    await expect(menu.getByRole('menuitem', { name: 'Organization' })).toHaveCount(0)
    await expect(railItem(page, 'Account').getByTestId('avatar')).toHaveAttribute('data-initials', 'AL')
  })

  test('a Google picture from the server is drawn without a referrer, and a broken one falls back to initials', async ({ page }) => {
    const status = { ...ownerStatus(), person: { ...ownerStatus().person, picture: PICTURE } }
    const { table } = world({ status, ...done })
    await stubApi(page, table)
    let referrer = null
    let broken = false
    await page.route('https://lh3.googleusercontent.com/**', (route) => {
      referrer = route.request().headers().referer ?? ''
      return broken ? route.fulfill({ status: 404, body: '' }) : route.fulfill({ status: 200, contentType: 'image/png', body: PIXEL })
    })
    await openApp(page)
    const face = railItem(page, 'Account').getByTestId('avatar')
    await expect(face.locator('img')).toHaveAttribute('src', PICTURE)
    await expect.poll(() => referrer).toBe('')
    await expect(face).not.toHaveAttribute('data-initials', /.+/)
    broken = true
    await page.reload()
    await expect(railItem(page, 'Account').getByTestId('avatar')).toHaveAttribute('data-initials', 'PO')
  })

  test('an unsafe picture address is never requested', async ({ page }) => {
    const status = { ...ownerStatus(), person: { ...ownerStatus().person, picture: 'http://192.168.0.1/admin.png' } }
    const { table } = world({ status, ...done })
    await stubApi(page, table)
    const outside = []
    page.on('request', (request) => { if (!request.url().startsWith(new URL(page.url() || 'http://127.0.0.1').origin) && !request.url().startsWith('data:')) outside.push(request.url()) })
    await openApp(page)
    await expect(railItem(page, 'Account').getByTestId('avatar')).toHaveAttribute('data-initials', 'PO')
    expect(outside.filter((url) => url.includes('192.168.0.1'))).toEqual([])
  })
})

// ── 빈 화면과 첫 읽기 ─────────────────────────────────────────────────────────────────────────────
test.describe('empty states and first loads', () => {
  const done = { onboarding: { state: 'completed', at: 'x', auto_open: false } }

  test('Agent Teams shows card skeletons while the list loads, then the empty state', async ({ page }) => {
    let release
    const gate = new Promise((resolve) => { release = resolve })
    const { table } = world({ ...done, roster: [] })
    table['GET /api/structures'] = async () => { await gate; return json([]) }
    await stubApi(page, table)
    await openApp(page)
    await railItem(page, 'Agent Hub').click()
    await expect(page.getByTestId('team-list-loading')).toBeVisible()
    await expect(page.getByTestId('agent-teams-section')).not.toContainText('No teams yet')
    await shot(page, '16-agent-hub-loading')
    release()
    await expect(page.getByTestId('team-list')).toHaveText('No teams yet')
    await expect(page.getByTestId('team-list-loading')).toHaveCount(0)
    await shot(page, '17-agent-hub-empty')
  })

  test('Inbox draws a skeleton on its first read, then one primary action when empty', async ({ page }) => {
    let release
    const gate = new Promise((resolve) => { release = resolve })
    const { table } = world(done)
    table['GET /api/inbox/reports'] = async () => { await gate; return json({ reports: [], total: 0 }) }
    table['GET /api/tasks'] = json({ tasks: [], total: 0 })
    table['GET /api/inbox/overdue'] = json({ overdue: [] })
    table['GET /api/personal-agents'] = json({ personal_agents: [] })
    await stubApi(page, table)
    await openApp(page)
    await openInbox(page)
    await expect(page.getByTestId('inbox-loading')).toBeVisible()
    release()
    await expect(page.getByTestId('inbox-loading')).toHaveCount(0)
    const detail = page.getByTestId('inbox-empty-detail')
    await expect(detail).toBeVisible()
    await expect(detail.getByRole('button', { name: 'Refresh inbox' })).toHaveClass(/btn-secondary/)
    await shot(page, '18-inbox-empty')
  })

  test('Workspace without projects shows one clear action', async ({ page }) => {
    const { table } = world(done)
    await stubApi(page, table)
    await openApp(page)
    await railItem(page, 'Workspace').click()
    await expect(page.getByTestId('workspace-empty')).toContainText('No projects')
    await expect(page.getByTestId('workspace-empty').getByRole('button', { name: 'Create project' })).toBeVisible()
    await shot(page, '19-workspace-empty')
  })
})
