// 이 PC 주인의 Nabla Account(Nabla Connect 의 relay 계정) - 계정 메뉴 · 로그인 덮개 · Settings › Account 가 같은 상태 · 같은 길이다(lib/connectAccount.js).
// 로그아웃해도 돌아올 문(멤버 · 공유 모드 · 다른 기기 · Google)이 없는 한 사람 모드에서는 계정 줄이 Nabla Account 의 Sign in · Sign out 이고 이 브라우저를 잠그지 않는다.
// 모든 API 는 스텁이다 - 로그인 주소는 열지 않고 `window.open` 이 받은 주소만 센다.
import { test, expect } from '@playwright/test'
import { json, openApp, stubApi } from './people.js'
import { SIGNED_IN_PERSON, openAccountMenu, railItem } from './frame.js'

const SOLO = { authenticated: true, via: 'session' }
// 계정 메뉴의 Nabla Account 줄을 재는 시험의 한 사람 모드 주인 - 얼굴과 메뉴는 누가 로그인했을 때만 선다(D710). 사람이 없는 SOLO 의 로그인 길은
// Settings › Account 다(아래 `Settings › Account shows the Nabla Account …`)
const SOLO_NAMED = { ...SOLO, person: SIGNED_IN_PERSON }
const EMAIL = 'owner@example.com'
const PAGE = 'https://relay.example.invalid/v1/auth/authorize?login_id=synthetic'

async function world(page, { status = SOLO, signedIn = false } = {}) {
  const state = { signedIn, authed: true, polls: 0, logouts: 0, connectLogouts: 0, bootstraps: 0 }
  // 실제 브라우저처럼 `noopener` 의 window.open 은 열었어도 null 을 돌려준다
  await page.addInitScript(() => {
    window.__opened = []
    window.open = (url) => { window.__opened.push(String(url)); return null }
  })
  const api = await stubApi(page, {
    'GET /api/auth/status': () => json(state.authed ? status : { authenticated: false, via: null }),
    'POST /api/auth/bootstrap': () => { state.bootstraps += 1; state.authed = true; return json({ ok: true }) },
    'POST /api/auth/logout': () => { state.logouts += 1; state.authed = false; return json({ ok: true }) },
    'GET /api/registry/roster': json([]),
    'GET /api/registry/models': json([]),
    'GET /api/platform-agents': json({ agents: [{ id: 'del', name: 'Del', available: true }] }),
    'GET /api/projects': json([]),
    'GET /api/connect/status': () => json({ signed_in: state.signedIn, relay_url: 'https://relay.example.invalid',
      account: state.signedIn ? { user_id: 'usr_1', email: EMAIL, tier: 'pro' } : null }),
    'POST /api/connect/auth/start': json({ login_id: 'login-1', authorize_url: PAGE, expires_in: 60 }),
    'POST /api/connect/auth/poll': () => {
      state.polls += 1
      if (state.polls < 2) return json({ status: 'pending' })
      state.signedIn = true
      return json({ status: 'authenticated' })
    },
    'POST /api/connect/auth/logout': () => { state.connectLogouts += 1; state.signedIn = false; return json({ ok: true }) },
  })
  await openApp(page)
  return { state, api }
}

const opened = (page) => page.evaluate(() => window.__opened)

test('desktop requests focus once on Connect success even if the shell cannot switch windows', async ({ page }) => {
  const errors = []
  page.on('pageerror', (error) => errors.push(error.message))
  const { state, api } = await world(page, { status: SOLO_NAMED })
  await page.evaluate(() => {
    window.__focusRequests = 0
    window.nabla = { desktop: { signIn: {
      openBrowser: async (url) => { window.__opened.push(url); return { ok: true } },
      focusWindow: async () => { window.__focusRequests += 1; throw new Error('Shell unavailable') },
    } } }
  })
  const focusRequests = () => page.evaluate(() => window.__focusRequests)
  const beforeEachReply = []
  const poll = api.table['POST /api/connect/auth/poll']
  api.table['POST /api/connect/auth/poll'] = async () => {
    beforeEachReply.push(await focusRequests())
    return poll()
  }
  const menu = await openAccountMenu(page)
  await menu.getByTestId('account-sign-in').click()
  await expect(menu.getByTestId('account-sign-out')).toBeVisible({ timeout: 10_000 })
  expect(beforeEachReply).toEqual([0, 0])
  expect(await focusRequests()).toBe(1)
  await menu.getByTestId('account-sign-out').click()
  await expect.poll(() => state.connectLogouts).toBe(1)
  expect(await focusRequests()).toBe(1)
  expect(errors).toEqual([])
})

test('one person on this computer signs in to the Nabla Account from the account menu, and Sign out leaves Nabla open', async ({ page }) => {
  const { state } = await world(page, { status: SOLO_NAMED })
  let menu = await openAccountMenu(page)
  await expect(menu.getByTestId('account-sign-out')).toHaveCount(0)                 // 잠가도 Continue offline 하나뿐이던 길이다
  await expect(menu.getByTestId('account-email')).toHaveCount(0)
  await menu.getByTestId('account-sign-in').click()
  await expect(menu.getByTestId('account-sign-in-waiting')).toBeVisible()
  await expect(menu.getByTestId('account-sign-in')).toHaveText('Cancel sign-in')
  await expect.poll(() => opened(page)).toEqual([PAGE])
  await expect(menu.getByTestId('account-sign-out')).toBeVisible({ timeout: 10_000 })
  await expect(menu.getByTestId('account-plan')).toHaveText('Pro')
  await expect(menu.getByTestId('account-email')).toBeVisible()
  await expect(menu.getByTestId('account-email')).not.toContainText(EMAIL)             // 메일은 가린 글이다(D703)

  await menu.getByTestId('account-sign-out').click()
  await expect.poll(() => state.connectLogouts).toBe(1)
  expect(state.logouts).toBe(0)
  await expect(page.getByRole('dialog', { name: 'Sign in to Nabla', exact: true })).toHaveCount(0)
  menu = await openAccountMenu(page)
  await expect(menu.getByTestId('account-sign-in')).toHaveText('Sign in')
  await expect(menu.getByTestId('account-email')).toHaveCount(0)
})

test('a waiting Nabla Account sign-in can be cancelled from the same row', async ({ page }) => {
  const { state } = await world(page, { status: SOLO_NAMED })
  const menu = await openAccountMenu(page)
  await menu.getByTestId('account-sign-in').click()
  await expect(menu.getByTestId('account-sign-in')).toHaveText('Cancel sign-in')
  await menu.getByTestId('account-sign-in').click()
  await expect(menu.getByTestId('account-sign-in')).toHaveText('Sign in')
  await expect(menu.getByTestId('account-sign-in-waiting')).toHaveCount(0)
  const polls = state.polls
  await page.waitForTimeout(2_000)
  expect(state.polls).toBe(polls)                                                         // 멈춘 기다림은 다시 묻지 않는다
  expect(state.signedIn).toBe(false)
})

test('the signed-out cover offers the Nabla Account next to Continue offline and opens the app once it is done', async ({ page }) => {
  const { state } = await world(page)
  await page.evaluate(async () => { const { api } = await import('/src/api.js'); await api.logout() })
  const cover = page.getByRole('dialog', { name: 'Sign in to Nabla', exact: true })
  await expect(cover.getByRole('button', { name: 'Continue offline' })).toBeVisible()
  await cover.getByTestId('signin-nabla-account').click()
  await expect(cover.getByTestId('signin-nabla-account-waiting')).toBeVisible()
  await expect.poll(() => opened(page)).toEqual([PAGE])
  await expect(cover).toHaveCount(0, { timeout: 10_000 })
  expect(state.bootstraps).toBe(1)                                                        // 이 PC 의 세션은 자동 로그인이 연다
  const menu = await openAccountMenu(page)
  await expect(menu.getByTestId('account-sign-out')).toBeVisible()
})

test('Settings › Account shows the Nabla Account with its own Sign in and Sign out, and This browser stays', async ({ page }) => {
  const { state } = await world(page)
  await railItem(page, 'Settings').click()                          // 아무도 로그인하지 않은 판의 Sign in 자리다 - 얼굴이 없어 톱니로 연다(D710)
  const settings = page.getByTestId('settings')
  await settings.getByTestId('settings-nav-account').click()
  const card = settings.getByTestId('settings-nabla-account')
  await expect(card.getByRole('heading', { name: 'Nabla Connect', exact: true })).toBeVisible()   // Pro 의 요금제 카드(`Nabla account`)와 이름이 갈린다
  await expect(card.getByTestId('settings-nabla-account-line')).toHaveText('Sign in to connect devices through Nabla Connect.')
  await card.getByTestId('settings-nabla-account-sign-in').click()
  await expect(card.getByTestId('settings-nabla-account-sign-out')).toBeVisible({ timeout: 10_000 })
  await expect(card.getByTestId('settings-nabla-account-line')).toContainText('Signed in as')
  await expect(card).not.toContainText(EMAIL)
  await card.getByTestId('settings-nabla-account-sign-out').click()
  await expect(card.getByTestId('settings-nabla-account-sign-in')).toHaveText('Sign in')
  expect(state.connectLogouts).toBe(1)
  expect(state.logouts).toBe(0)
  await expect(settings.getByRole('button', { name: 'Sign out of this browser' })).toBeVisible()
})

test('an owner with a Google sign-in still signs out of this browser, after leaving the Nabla Account too', async ({ page }) => {
  const { state } = await world(page, { status: { ...SOLO, sign_in: ['google'] }, signedIn: true })
  const menu = await openAccountMenu(page)
  await menu.getByTestId('account-sign-out').click()
  await expect.poll(() => state.connectLogouts).toBe(1)
  await expect.poll(() => state.logouts).toBe(1)
  await expect(page.getByRole('dialog', { name: 'Sign in to Nabla', exact: true })).toBeVisible()
})

test('a Nabla Account sign-out the relay refuses still signs a Google owner out of this browser', async ({ page }) => {
  const { state, api } = await world(page, { status: { ...SOLO, sign_in: ['google'] }, signedIn: true })
  api.table['POST /api/connect/auth/logout'] = () => { state.connectLogouts += 1; return json({ detail: 'Relay is unreachable' }, 502) }
  const menu = await openAccountMenu(page)
  await menu.getByTestId('account-sign-out').click()
  await expect.poll(() => state.connectLogouts).toBe(1)
  await expect.poll(() => state.logouts).toBe(1)
  await expect(page.getByRole('dialog', { name: 'Sign in to Nabla', exact: true })).toBeVisible()
})

test('one person on this computer never locks Nabla while the Nabla Account cannot be read', async ({ page }) => {
  const { state, api } = await world(page, { status: SOLO_NAMED })
  api.table['GET /api/connect/status'] = json({ detail: 'Relay is unreachable' }, 502)
  await page.reload()
  const menu = await openAccountMenu(page)
  await expect(menu.getByTestId('account-sign-in')).toBeEnabled()
  await expect(menu.getByTestId('account-sign-out')).toHaveCount(0)
  expect(state.logouts).toBe(0)
})

test('reopening a still-pending unexpired sign-in page reuses the URL without starting a new attempt', async ({ page }) => {
  const { api } = await world(page)
  let starts = 0
  api.table['POST /api/connect/auth/start'] = () => {
    starts += 1
    return json({ login_id: `login-${starts}`, authorize_url: `https://relay.example.invalid/v1/auth/authorize?login_id=${starts}`, expires_in: 120 })
  }
  api.table['POST /api/connect/auth/poll'] = () => json({ status: 'pending' }, 202)
  await page.evaluate(async () => { const { api: a } = await import('/src/api.js'); await a.logout() })
  const cover = page.getByRole('dialog', { name: 'Sign in to Nabla', exact: true })
  await cover.getByTestId('signin-nabla-account').click()
  const reopen = cover.getByTestId('signin-nabla-account-reopen')
  await expect(reopen).toHaveText('Open sign-in page')
  await reopen.click()
  await expect.poll(() => opened(page)).toEqual([
    'https://relay.example.invalid/v1/auth/authorize?login_id=1',
    'https://relay.example.invalid/v1/auth/authorize?login_id=1',
  ])
  expect(starts).toBe(1)
  await cover.getByRole('button', { name: 'Cancel' }).click()
})

test('reopening a single-use Relay /v1/auth/go link starts a fresh sign-in attempt instead of reopening a dead link', async ({ page }) => {
  const { state, api } = await world(page)
  let starts = 0
  const polled = []
  api.table['POST /api/connect/auth/start'] = () => {
    starts += 1
    return json({ login_id: `login-go-${starts}`, authorize_url: `https://relay.example.invalid/v1/auth/go?s=token-${starts}`, expires_in: 300 })
  }
  api.table['POST /api/connect/auth/poll'] = (req) => {
    const body = req.postDataJSON()
    polled.push(body?.login_id)
    if (body?.login_id === 'login-go-2') {
      state.signedIn = true
      return json({ status: 'authenticated' })
    }
    return json({ status: 'pending' }, 202)
  }
  await page.evaluate(async () => { const { api: a } = await import('/src/api.js'); await a.logout() })
  const cover = page.getByRole('dialog', { name: 'Sign in to Nabla', exact: true })
  await cover.getByTestId('signin-nabla-account').click()
  const reopen = cover.getByTestId('signin-nabla-account-reopen')
  await expect(reopen).toHaveText('Start new sign-in')
  await reopen.click()
  await expect.poll(() => opened(page)).toEqual([
    'https://relay.example.invalid/v1/auth/go?s=token-1',
    'https://relay.example.invalid/v1/auth/go?s=token-2',
  ])
  await expect(cover).toHaveCount(0, { timeout: 10_000 })
  expect(starts).toBe(2)
  expect(polled).toContain('login-go-2')
})

test('Settings › Account starts a fresh sign-in attempt when the current attempt has expired', async ({ page }) => {
  const { state, api } = await world(page)
  let starts = 0
  const polled = []
  api.table['POST /api/connect/auth/start'] = () => {
    starts += 1
    return json({
      login_id: `login-exp-${starts}`,
      authorize_url: `https://relay.example.invalid/v1/auth/authorize?login_id=${starts}`,
      expires_in: starts === 1 ? 0.35 : 120,
    })
  }
  api.table['POST /api/connect/auth/poll'] = (req) => {
    const body = req.postDataJSON()
    polled.push(body?.login_id)
    if (body?.login_id === 'login-exp-2') {
      state.signedIn = true
      return json({ status: 'authenticated' })
    }
    return json({ status: 'pending' }, 202)
  }
  await railItem(page, 'Settings').click()
  const settings = page.getByTestId('settings')
  await settings.getByTestId('settings-nav-account').click()
  const card = settings.getByTestId('settings-nabla-account')
  await card.getByTestId('settings-nabla-account-sign-in').click()
  const reopen = card.getByTestId('settings-nabla-account-reopen')
  await expect(reopen).toBeVisible()
  // 만료 시각이 지나면 단추가 `Start new sign-in` 으로 바뀌고 누르면 새 시도를 시작한다
  await expect(reopen).toHaveText('Start new sign-in', { timeout: 5_000 })
  await reopen.click()
  await expect(card.getByTestId('settings-nabla-account-sign-out')).toBeVisible({ timeout: 10_000 })
  expect(starts).toBe(2)
  expect(await opened(page)).toEqual([
    'https://relay.example.invalid/v1/auth/authorize?login_id=1',
    'https://relay.example.invalid/v1/auth/authorize?login_id=2',
  ])
  expect(polled).toContain('login-exp-2')
})
