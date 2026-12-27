import { test, expect } from './nablaTest.js'
import { readToken } from './auth.js'
import { openAgentTeams, chooseNewWorkflow } from './agentHub.js'
import { railItem } from './frame.js'
import { stubEngineChat } from './engineFixture.js'

// 기본 Bearer 와 세션을 모두 뺀다. 브라우저의 쿠키 인증만으로 HTTP·WS 를 여는 계약을 잰다. 토큰을 붙여 넣는 입구는 없다(D507) - 이 PC 의 화면은 자동 로그인 · 링크 토큰 · Google 로 열린다.
const NO_SIGN_IN = "Nabla can't sign you in at this address. Open it at this computer's own address or in the desktop app, or set up Google sign-in."
test.use({ storageState: { cookies: [], origins: [] }, extraHTTPHeaders: {}, viewport: { width: 1200, height: 800 } })

async function expectViewportSidebar(page, phase) {
  // 보이는지 판정하는 대신 실제 높이를 잰다. overflow 로 잘린 자식도 visible 로 판정될 수 있다.
  await expect.poll(() => page.locator('aside').evaluate((aside) =>
    Math.abs(aside.getBoundingClientRect().height - window.innerHeight))).toBeLessThanOrEqual(1)
  console.log('Access gate sidebar:', phase, await page.locator('aside').evaluate((aside) =>
    ({ viewport: window.innerHeight, sidebar: aside.getBoundingClientRect().height })))
}

async function expectBuildCanvas(page) {
  // 출하 팀(Templates 서랍)은 2026-10-11 에 없어졌다 — 캔버스는 새 팀을 만들어 연다(이름을 묻지 않는 빈 팀라 저장한 것도 지울 것도 없다, D532)
  await openAgentTeams(page)
  await chooseNewWorkflow(page)
  await expect(page.getByTestId('ask-box')).toHaveCount(0)
  await expect(page.locator('.react-flow')).toHaveCount(1, { timeout: 20_000 })   // 막 로그인한 뒤의 첫 레지스트리 읽기(모델 목록의 로그인 확인)를 기다린다
  await expect.poll(() => page.locator('.react-flow').evaluate((canvas) =>
    canvas.getBoundingClientRect().height)).toBeGreaterThan(0)
  console.log('Access gate Build canvas height:', await page.locator('.react-flow').evaluate((canvas) =>
    canvas.getBoundingClientRect().height))
}

test('the gate has no token form: a refused local sign-in says where to open Nabla and the next visit signs in by itself', async ({ page }) => {
  // 로컬 bootstrap 을 거절하는 환경에는 토큰 입구 대신 갈 곳을 말한다(D507 - 이 서버는 Google 로그인을 설정하지 않았다).
  await page.route('**/api/auth/bootstrap', (route) => route.fulfill({ status: 403, json: { detail: 'Local browser required' } }))
  await page.goto('/')
  await expect(page.getByRole('heading', { name: /^Sign in (to Nabla|again)$/ })).toBeVisible()
  await expect(page.getByText(NO_SIGN_IN)).toBeVisible()
  await expect(page.getByLabel('Access token')).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Unlock', exact: true })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Continue offline' })).toHaveCount(0)        // 서버가 방금 이 화면의 자동 로그인을 거절했다
  await page.unroute('**/api/auth/bootstrap')
  await page.reload()
  await expect(page.getByRole('heading', { name: /^Sign in (to Nabla|again)$/ })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Chat', exact: true }).first()).toBeVisible()
  expect(await (await page.request.get('/api/auth/status')).json()).toEqual({ authenticated: true, via: 'session' })
  await expectViewportSidebar(page, 'first sign-in')
  await expectBuildCanvas(page)
  await page.reload()
  await expect(page.getByRole('button', { name: 'Chat', exact: true }).first()).toBeVisible()
  await expectViewportSidebar(page, 'authenticated boot')
  await expectBuildCanvas(page)
})

test('the token link creates a session and clears the URL fragment', async ({ page }) => {
  await page.goto('/#nabla-token=' + encodeURIComponent(readToken()))
  await expect(page.getByRole('button', { name: 'Chat', exact: true }).first()).toBeVisible()
  expect(new URL(page.url()).hash).toBe('')
  const cookies = await page.context().cookies()
  expect(cookies.some((c) => c.name.startsWith('nabla_session_') && c.httpOnly && c.sameSite === 'Strict')).toBeTruthy()
  // 이미 인증된 브라우저에서는 링크의 틀린 토큰도 무시하고 주소만 지운다.
  await page.goto('/#nabla-token=wrong-token')
  await page.reload()
  await expect(page.getByRole('button', { name: 'Chat', exact: true }).first()).toBeVisible()
  expect(new URL(page.url()).hash).toBe('')
})

test('a tailnet-trusted browser still exchanges a token link for a session', async ({ page }) => {
  // 서버의 tailnet 신원(D180)은 응답으로 흉내 낸다. 그 신원은 켜진 승인을 통과하지 못하므로 링크의 토큰을 세션으로 바꾼다.
  let logins = 0
  await page.route('**/api/auth/status', async (route) => {
    const real = await (await route.fetch()).json()
    await route.fulfill({ json: real.via === 'session' ? real : { authenticated: true, via: 'tailnet' } })
  })
  await page.route('**/api/auth/login', async (route) => { logins++; await route.continue() })
  await page.route('**/api/auth/bootstrap', (route) => route.fulfill({ status: 403, json: { detail: 'Direct local browser required' } }))
  await page.goto('/#nabla-token=' + encodeURIComponent(readToken()))
  await expect(page.getByRole('button', { name: 'Chat', exact: true }).first()).toBeVisible()
  expect(logins).toBe(1)
  expect(new URL(page.url()).hash).toBe('')
  const cookies = await page.context().cookies()
  expect(cookies.some((c) => c.name.startsWith('nabla_session_') && c.httpOnly && c.sameSite === 'Strict')).toBeTruthy()
})

// 서버의 tailnet 신원(D180)을 응답으로 흉내 낸다 - bootstrap 이 세션을 열기 전까지 상태는 tailnet 이다. 세션은 시험 브라우저의 로컬 bootstrap 이 실제로 연다.
async function fakeTailnetIdentity(page) {
  const calls = { logins: 0, bootstraps: 0 }
  await page.route('**/api/auth/status', async (route) => {
    const real = await (await route.fetch()).json()
    await route.fulfill({ json: real.via === 'session' ? real : { authenticated: true, via: 'tailnet' } })
  })
  await page.route('**/api/auth/login', async (route) => { calls.logins++; await route.continue() })
  await page.route('**/api/auth/bootstrap', async (route) => { calls.bootstraps++; await route.continue() })
  return calls
}

test('a tailnet-trusted browser opens a browser session once without a token', async ({ page }) => {
  const calls = await fakeTailnetIdentity(page)
  await page.goto('/')
  await expect(page.getByRole('button', { name: 'Chat', exact: true }).first()).toBeVisible()
  await expect(page.getByRole('heading', { name: /^Sign in (to Nabla|again)$/ })).toHaveCount(0)
  expect(calls).toEqual({ logins: 0, bootstraps: 1 })
  expect(await (await page.request.get('/api/auth/status')).json()).toEqual({ authenticated: true, via: 'session' })
  // 다시 열면 세션이 이미 있다 - 페이지마다 새 쿠키를 받지 않는다
  await page.reload()
  await expect(page.getByRole('button', { name: 'Chat', exact: true }).first()).toBeVisible()
  expect(calls).toEqual({ logins: 0, bootstraps: 1 })
})

test('a tailnet-trusted browser with a stale token link falls through to bootstrap', async ({ page }) => {
  // 링크의 토큰이 401 이어도 링크가 없을 때와 같은 자동 로그인으로 간다(리뷰 P3). Chat 이 서 있어야 아래의 알림 0 이 로그인만 잰다.
  await stubEngineChat(page)
  const calls = await fakeTailnetIdentity(page)
  await page.goto('/#nabla-token=stale-rotated-token')
  await expect(page.getByRole('button', { name: 'Chat', exact: true }).first()).toBeVisible()
  expect(new URL(page.url()).hash).toBe('')
  await expect(page.getByRole('heading', { name: /^Sign in (to Nabla|again)$/ })).toHaveCount(0)
  await expect(page.getByRole('alert')).toHaveCount(0)
  expect(calls).toEqual({ logins: 1, bootstraps: 1 })
  expect(await (await page.request.get('/api/auth/status')).json()).toEqual({ authenticated: true, via: 'session' })
})

test('an action that needs a browser session opens the sign-in gate and continuing on this computer lets it through', async ({ page }) => {
  // 켜진 승인에서 tailnet 신원이 받는 403(needs: session)은 로그인 덮개로 이어지고, 이 PC 에서 계속하면(자동 로그인) 같은 동작이 통과한다 - 토큰 입구는 없다(D507).
  await page.goto('/')
  await expect(page.getByRole('button', { name: 'Chat', exact: true }).first()).toBeVisible()
  await page.route('**/api/approvals/policy', (route) => route.request().method() === 'PUT'
    ? route.fulfill({ status: 403, json: { detail: 'Approvals are enabled — allow this action in the Nabla web app using a browser session', needs: 'session' } })
    : route.continue())
  await railItem(page, 'Settings').click()                    // 레일의 톱니 - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  await page.getByTestId('settings-nav-approvals').click()   // D670 - 절마다 따로 보인다
  const section = page.getByTestId('approvals-settings')
  await section.getByRole('button', { name: 'Save approvals' }).click()
  const gate = page.getByRole('dialog', { name: 'Sign in to Nabla', exact: true })
  await expect(gate).toBeVisible()
  await expect(gate.getByLabel('Access token')).toHaveCount(0)
  await page.unroute('**/api/approvals/policy')
  await gate.getByRole('button', { name: 'Continue offline' }).click()
  await expect(gate).toHaveCount(0)
  await section.getByRole('button', { name: 'Save approvals' }).click()
  await expect(section.getByRole('status')).toContainText('Approval policy saved')
})

test('a fresh local browser opens without a token and uses approvals without a PIN', async ({ page }) => {
  let bootstraps = 0
  await page.route('**/api/auth/bootstrap', async (route) => { bootstraps++; await route.continue() })
  await page.goto('/')
  await expect(page.getByRole('button', { name: 'Chat', exact: true }).first()).toBeVisible()
  await expect(page.getByRole('heading', { name: /^Sign in (to Nabla|again)$/ })).toHaveCount(0)
  await expect(page.getByLabel('Access token')).toHaveCount(0)
  expect(bootstraps).toBe(1)
  const status = await (await page.request.get('/api/auth/status')).json()
  expect(status).toEqual({ authenticated: true, via: 'session' })
  const cookies = await page.context().cookies()
  const session = cookies.find((cookie) => cookie.name.startsWith('nabla_session_'))
  expect(session).toMatchObject({ httpOnly: true, sameSite: 'Strict' })
  const browserState = await page.evaluate(() => ({ cookie: document.cookie,
    local: { ...localStorage }, session: { ...sessionStorage }, html: document.documentElement.outerHTML }))
  expect(JSON.stringify(browserState)).not.toContain(readToken())
  expect(browserState.cookie).not.toContain(session.name)
  const policy = await (await page.request.get('/api/approvals/policy')).json()
  const response = await page.request.put('/api/approvals/policy', {
    headers: { Origin: new URL(page.url()).origin }, data: policy,
  })
  expect(response.status()).toBe(200)
  expect((await response.json()).mode).toBe(policy.mode)
  await page.reload()
  await expect(page.getByRole('button', { name: 'Chat', exact: true }).first()).toBeVisible()
  expect(bootstraps).toBe(1)
  await expectViewportSidebar(page, 'automatic local session')
  await expectBuildCanvas(page)
})

test('a stale token link falls through to local bootstrap and clears the token', async ({ page }) => {
  await stubEngineChat(page)                                  // Chat 이 서 있어야 아래의 알림 0 이 로그인만 잰다
  let bootstraps = 0
  await page.route('**/api/auth/bootstrap', async (route) => { bootstraps++; await route.continue() })
  await page.goto('/#nabla-token=stale-rotated-token')
  await expect(page.getByRole('button', { name: 'Chat', exact: true }).first()).toBeVisible()
  expect(new URL(page.url()).hash).toBe('')
  expect(bootstraps).toBe(1)
  await expect(page.getByRole('alert')).toHaveCount(0)
  expect((await (await page.request.get('/api/auth/status')).json()).authenticated).toBe(true)
})

test('a stale token link with blocked bootstrap shows the sign-in gate without a token form, and a fresh link opens the app', async ({ page }) => {
  await page.route('**/api/auth/bootstrap', (route) => route.fulfill({ status: 403, json: { detail: 'Direct local browser required' } }))
  await page.goto('/#nabla-token=stale-rotated-token')
  await expect(page.getByRole('heading', { name: /^Sign in (to Nabla|again)$/ })).toBeVisible()
  expect(new URL(page.url()).hash).toBe('')
  await expect(page.getByLabel('Access token')).toHaveCount(0)
  await expect(page.getByRole('alert')).toHaveCount(0)
  await page.goto('about:blank')                                                                    // 같은 경로의 조각만 바꾸면 문서 안의 이동이라 화면이 다시 읽지 않는다
  await page.goto('/#nabla-token=' + encodeURIComponent(readToken()))                              // `nabla token --url` 의 링크는 그대로 세션이 된다
  await expect(page.getByRole('button', { name: 'Chat', exact: true }).first()).toBeVisible()
  await expect(page.getByRole('heading', { name: /^Sign in (to Nabla|again)$/ })).toHaveCount(0)
})

for (const status of [429, 503]) {
  test(`a token link HTTP ${status} keeps the error and does not bootstrap`, async ({ page }) => {
    let bootstraps = 0
    await page.route('**/api/auth/login', (route) => route.fulfill({ status, json: { detail: 'Login unavailable' } }))
    await page.route('**/api/auth/bootstrap', async (route) => { bootstraps++; await route.continue() })
    await page.goto('/#nabla-token=stale-rotated-token')
    await expect(page.getByRole('alert')).toHaveText(status === 429 ? 'Too many tries. Wait a minute.' : 'Login unavailable')
    expect(bootstraps).toBe(0)
    expect(new URL(page.url()).hash).toBe('')
  })
}

test('sign out returns to the gate and a fresh visit logs in locally again', async ({ page }) => {
  await page.goto('/#nabla-token=' + encodeURIComponent(readToken()))
  await railItem(page, 'Settings').click()                    // 톱니가 Settings › Account 를 연다 - 아무도 로그인하지 않은 판의 Sign out 자리다(D710)
  await page.getByRole('button', { name: 'Sign out of this browser' }).click()
  await expect(page.getByRole('heading', { name: 'Sign in again' })).toBeVisible()             // 앱 위의 덮개는 Sign in again 이다(D698)
  await expect(page.getByLabel('Access token')).toHaveCount(0)
  expect((await (await page.request.get('/api/auth/status')).json()).authenticated).toBe(false)
  await page.reload()
  await expect(page.getByRole('button', { name: 'Chat', exact: true }).first()).toBeVisible()
  await expect(page.getByRole('heading', { name: /^Sign in (to Nabla|again)$/ })).toHaveCount(0)
})

// 앱이 덮개 아래에서 그대로 사는지는 Chat 칸에 단 표지로 잰다 - 다시 읽히거나 다시 그려지면 사라진다. 예전에는 Chat 입력칸의 쓰던 글로 쟀다
// (그 입력칸은 Nabla 의 Chat 화면과 함께 걷었다, D654)
async function markPane(page) {
  const pane = page.getByTestId('runtime-chat')
  await expect(pane).toBeVisible()
  await pane.evaluate((el) => { el.dataset.kept = '1' })
  return pane
}

test('session loss overlays the app and continuing on this computer keeps the app as it was', async ({ page }) => {
  await page.goto('/#nabla-token=' + encodeURIComponent(readToken()))
  const pane = await markPane(page)
  expect((await page.request.post('/api/auth/logout')).ok()).toBeTruthy()
  const status = await page.evaluate(async () => {
    const { api } = await import('/src/api.js')
    try { await api.structures() } catch (error) { return error.status }
  })
  expect(status).toBe(401)
  const gate = page.getByRole('dialog', { name: 'Sign in to Nabla', exact: true })
  await expect(gate).toBeVisible()
  await expect(gate).toContainText('Pick up where you left off.')   // 덮개 아래의 앱이 그대로라는 한 줄(D636)
  await expectViewportSidebar(page, 'locked overlay')
  await expect(page.getByRole('button', { name: 'Chat', exact: true })).toHaveCount(0)
  await expect(pane).toHaveAttribute('data-kept', '1')
  await expect(gate.getByLabel('Access token')).toHaveCount(0)
  await page.keyboard.press('Escape')
  await page.mouse.click(4, 4)
  await expect(gate).toBeVisible()
  const resume = gate.getByRole('button', { name: 'Continue offline' })
  await resume.focus()
  await page.keyboard.press('Tab')
  expect(await gate.evaluate((dialog) => dialog.contains(document.activeElement))).toBe(true)    // 초점은 덮개 밖(앱)으로 나가지 않는다
  await resume.click()
  await expect(gate).toHaveCount(0)
  await expect(pane).toHaveAttribute('data-kept', '1')
  await expect(page.getByRole('button', { name: 'Chat', exact: true }).first()).toBeVisible()
  await expectViewportSidebar(page, 'relogin')
  await expectBuildCanvas(page)
})

test('concurrent HTTP 401s share a status check and a live session keeps the app open', async ({ page }) => {
  await page.goto('/#nabla-token=' + encodeURIComponent(readToken()))
  const pane = await markPane(page)
  let failed = 0
  let checks = 0
  let release
  const held = new Promise((resolve) => { release = resolve })
  await page.route('**/api/structures', async (route) => {
    failed++
    await route.fulfill({ status: 401, json: { detail: 'Temporary authentication failure' } })
  })
  await page.route('**/api/auth/status', async (route) => {
    checks++
    await held
    await route.continue()
  })
  const requests = page.evaluate(async () => {
    const { api } = await import('/src/api.js')
    const results = await Promise.allSettled([api.structures(), api.structures(), api.structures()])
    return results.map((result) => result.reason?.status)
  })
  await expect.poll(() => failed).toBe(3)
  await expect.poll(() => checks).toBe(1)
  release()
  expect(await requests).toEqual([401, 401, 401])
  expect(checks).toBe(1)
  await expect(page.getByRole('heading', { name: /^Sign in (to Nabla|again)$/ })).toHaveCount(0)
  await expect(pane).toHaveAttribute('data-kept', '1')
})

test('behind the office LAN listener the gate says sign-in from other devices is off and never tries the token paths', async ({ page }) => {
  // 사무실 LAN 리스너 뒤의 서버는 상태에 `remote: true` 를 싣는다(LP1) - 이 PC 의 토큰 입구도 자동 로그인도 없다. 응답은 흉내 내고, 시도했는지만 센다.
  // 사람 여럿 모드(`team`)가 없는 서버라 Google 로그인도 없다(LP2 · D482 - 문장이 "coming" 에서 "off" 로 바뀌었다). 사람 여럿 모드의 원격 화면은 sign-in-screen.spec.js 가 잰다.
  let bootstraps = 0
  let logins = 0
  await page.route('**/api/auth/status', (route) => route.fulfill({ json: { authenticated: false, via: null, remote: true } }))
  await page.route('**/api/auth/bootstrap', async (route) => {
    bootstraps++
    await route.fulfill({ status: 403, json: { detail: 'Sign in with your Nabla account on this network' } })
  })
  await page.route('**/api/auth/login', async (route) => {
    logins++
    await route.fulfill({ status: 403, json: { detail: 'Sign in with your Nabla account on this network' } })
  })
  await page.goto('/#nabla-token=' + encodeURIComponent('a-link-token-that-must-not-be-used'))
  await expect(page.getByRole('heading', { name: 'Sign-in from other devices is off on this computer.' })).toBeVisible()
  await expect(page.getByText('Open Nabla on the computer it runs on.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Continue offline' })).toHaveCount(0)
  await expect(page.getByLabel('Access token')).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Continue with Google' })).toHaveCount(0)
  expect({ bootstraps, logins }).toEqual({ bootstraps: 0, logins: 0 })
})
