// 이 컴퓨터를 AI 앱에 한 번 눌러 연결하고 기본으로 고르는 화면(D870) - Settings › Computers 의 줄과, 연결되지 않은 컴퓨터에서 한 번 뜨는 알림. 모든 API 는 스텁이고 이름은 지어낸 것이다.
// 단추 뒤의 일은 tests/surface/test_use_this_computer.py 가, 누가 누를 수 있는지는 test_use_this_computer_routes.py 가 잰다.
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { test, expect } from '@playwright/test'
import { openSettingsSection } from './frame.js'
import { json, openApp, stubApi } from './people.js'
import { drawn } from './pictures.js'

test.use({ reducedMotion: 'reduce' })

const ON = { device_id: 'dev_1', name: 'Field Laptop', platform: 'darwin', host_enabled: true, allow_remote_mcp: true, tunnel_connected: true, relay_online: true, pc_home: { paired: false } }
const STUDIO = { name: 'Studio PC', os: 'Windows', main: true, this: false }
const LAPTOP = { name: 'Field Laptop', os: 'macOS', main: false, this: true }
const seen = (status, computers = [], more = {}) => ({ status, computers, main: computers.find((row) => row.main) || null, asked_by: null, here: true, ...more })
const APART = seen('not_linked', [STUDIO])
const refusal = (status, code, message) => json({ error: { code, message } }, status)

/** 연결되지 않은 둘째 컴퓨터의 Nabla. `view` 는 서버가 화면에 하는 답이고, 누르면 진짜 서버처럼 바뀐다 */
async function open(page, { view = APART, device = {}, signedIn = true, theme = 'light', table = {} } = {}) {
  const state = { view, notice: null, device: { ...ON, ...device }, closed: [], asks: 0 }
  const link = (computers) => {
    state.view = seen('linked', computers)
    state.device = { ...state.device, pc_home: { paired: true, issuer: 'https://mcp.nablanous.com', connection: 'pc-home' } }
    return json(state.view)
  }
  const api = await stubApi(page, {
    'GET /api/auth/status': json({ authenticated: true, via: 'session' }),
    'GET /api/settings': json({ theme }),
    'GET /api/registry/roster': json([]),
    'GET /api/registry/models': json([]),
    'GET /api/projects': json([]),
    'GET /api/connect/status': () => json({ signed_in: signedIn, account: signedIn ? { user_id: 'u1', email: 'owner@example.com', tier: 'free' } : null, relay_url: 'https://connect.nablanous.com',
      auth_mode: 'supabase', this_device: state.device, pending_approvals_count: 0 }),
    'GET /api/connect/devices': json({ devices: [] }),
    'GET /api/connect/approvals': json({ approvals: [] }),
    'GET /api/connect/clients': json({ clients: [] }),
    'GET /api/connect/peer-links': json({ links: [] }),
    'GET /api/connect/pc-home': (request) => {
      if (new URL(request.url()).searchParams.get('notice')) return json({ ...state.view, notice: state.notice })
      state.asks += 1
      return typeof state.view === 'function' ? state.view() : json(state.view)
    },
    'POST /api/connect/pc-home': () => link([STUDIO, LAPTOP]),
    'PUT /api/connect/pc-home/main': () => link([{ ...LAPTOP, main: true }, { ...STUDIO, main: false }]),
    'PUT /api/connect/pc-home/notice': (request) => { state.closed.push(request.postDataJSON().kind); state.notice = null; return json({ notice: null }) },
    'DELETE /api/connect/pc-home': () => {
      state.view = APART
      state.device = { ...state.device, pc_home: { paired: false } }
      return json({ signed_in: true, account: null, this_device: state.device, revoked_count: 1 })
    },
    ...table,
  })
  await openApp(page)
  return { state, api }
}

const card = (page) => page.getByTestId('connect-host-card')
const offer = (page) => page.getByTestId('connect-use-this-computer')
const mainLine = (page) => page.getByTestId('connect-main-computer')
const press = (page) => card(page).getByRole('button', { name: 'Use this computer' })

test('one press connects this computer, and one more makes it the main one', async ({ page }) => {
  const { state, api } = await open(page)
  await openSettingsSection(page, 'connect')
  await expect(offer(page)).toContainText('Let your AI apps work on this computer')
  await expect(offer(page)).toContainText('Main computer: Studio PC')
  await expect(page.getByTestId('connect-pc-home-ready')).toHaveCount(0)
  await press(page).click()
  await expect(page.getByTestId('connect-pc-home-status')).toContainText('Remote MCP connected')
  await expect(offer(page)).toHaveCount(0)
  await expect(mainLine(page)).toContainText('Main computer: Studio PC')                    // 연결해도 기본은 그대로다 - 두 컴퓨터가 같은 줄을 본다
  await mainLine(page).getByRole('button', { name: 'Make this the main computer' }).click()
  await expect(mainLine(page)).toContainText('Main computer: Field Laptop')
  await expect(mainLine(page).getByRole('button')).toHaveCount(0)
  await card(page).getByRole('button', { name: 'Disconnect' }).click()
  await expect(offer(page)).toBeVisible()                                                    // 끊은 컴퓨터도 같은 자리에서 다시 연결한다
  expect(api.calls.filter((call) => /^(POST|PUT|DELETE) \/api\/connect\/pc-home/.test(call))).toEqual(
    ['POST /api/connect/pc-home', 'PUT /api/connect/pc-home/main', 'DELETE /api/connect/pc-home'])
  expect(state.closed).toEqual([])
})

test('the row names the app that asked for this computer', async ({ page }) => {
  await open(page, { view: { ...APART, asked_by: 'Grok Bot' } })
  await openSettingsSection(page, 'connect')
  await expect(offer(page)).toContainText('Grok Bot asked to use this computer')
})

test('the first computer can be connected here too', async ({ page }) => {
  await open(page, { view: seen('not_linked') })
  await openSettingsSection(page, 'connect')
  await expect(offer(page)).toContainText('Not connected yet')
  await expect(press(page)).toBeEnabled()
})

test('a refusal says why, and the button stays', async ({ page }) => {
  let refuse = true
  await open(page, { table: { 'POST /api/connect/pc-home': () => (refuse ? refusal(409, 'not_reachable', "Nabla's server could not reach this computer. Wait until it says Relay connected and try again.") : json(seen('linked', [STUDIO, LAPTOP]))) } })
  await openSettingsSection(page, 'connect')
  await press(page).click()
  await expect(page.getByTestId('connect-pc-home-error')).toContainText('could not reach this computer')
  await expect(press(page)).toBeEnabled()
  refuse = false
  await press(page).click()
  await expect(page.getByTestId('connect-pc-home-error')).toHaveCount(0)
})

test('on another device the page says where to do it, without a button', async ({ page }) => {
  await open(page, { view: { ...APART, here: false } })
  await openSettingsSection(page, 'connect')
  await expect(offer(page)).toContainText('Open Nabla on this computer to connect it')
  await expect(offer(page).getByRole('button')).toHaveCount(0)
})

for (const [name, view] of [
  ['nobody signed in to Nabla from an app', { status: 'unknown_account', message: 'No AI app has signed in', here: true }],
  ["the server is an older one", { status: 'server_too_old', message: 'cannot connect a computer from here yet', here: true }],
  ['the server does not answer', { status: 'server_unreachable', message: 'Could not reach', here: true }],
  ['the answer never comes', () => json({ detail: 'Bad gateway' }, 502)],
]) {
  test(`the page is as before when ${name}`, async ({ page }) => {
    const { state } = await open(page, { view })
    await openSettingsSection(page, 'connect')
    await expect.poll(() => state.asks).toBeGreaterThan(0)
    await expect(page.getByTestId('connect-pc-home-ready')).toContainText('Ready for Remote MCP')
    await expect(offer(page)).toHaveCount(0)
    await expect(mainLine(page)).toHaveCount(0)
    await expect(card(page).getByRole('alert')).toHaveCount(0)
  })
}

test('one connected computer looks as before', async ({ page }) => {
  const { state } = await open(page, { view: seen('linked', [{ ...LAPTOP, main: true }]), device: { pc_home: { paired: true, issuer: 'https://mcp.nablanous.com', connection: 'pc-home' } } })
  await openSettingsSection(page, 'connect')
  await expect.poll(() => state.asks).toBeGreaterThan(0)
  await expect(page.getByTestId('connect-pc-home-status')).toContainText('Remote MCP connected')
  await expect(mainLine(page)).toHaveCount(0)
  await expect(offer(page)).toHaveCount(0)
})

test('a main computer that was disconnected is said so, and one press chooses this one', async ({ page }) => {
  const gone = { name: '', os: null, main: true, this: false, left: true }                    // 끊긴 컴퓨터의 이름은 서버에도 남지 않는다
  await open(page, { view: seen('linked', [gone, LAPTOP]), device: { pc_home: { paired: true, issuer: 'https://mcp.nablanous.com', connection: 'pc-home' } },
    table: { 'PUT /api/connect/pc-home/main': () => json(seen('linked', [{ ...LAPTOP, main: true }])) } })
  await openSettingsSection(page, 'connect')
  await expect(mainLine(page)).toContainText('Your main computer was disconnected')
  await mainLine(page).getByRole('button', { name: 'Make this the main computer' }).click()
  await expect(mainLine(page)).toHaveCount(0)                                                // 이제 한 대뿐이다
})

for (const device of [{ host_enabled: false }, { allow_remote_mcp: false }]) {
  test(`a computer with ${Object.keys(device)[0]} off does not ask`, async ({ page }) => {
    const { state } = await open(page, { device })
    await openSettingsSection(page, 'connect')
    await expect(page.getByTestId('connect-host-enabled')).toBeVisible()
    await expect(offer(page)).toHaveCount(0)
    expect(state.asks).toBe(0)
  })
}

// ── 알림 ──
const notice = (page) => page.getByTestId('toast')
async function told(page, kind, view = APART) {
  const world = await open(page, { view })
  world.state.notice = kind
  await page.reload()
  await expect(notice(page)).toBeVisible({ timeout: 15_000 })
  return world
}

test('a notice on a computer that is not connected offers it once', async ({ page }) => {
  const { state } = await told(page, 'connect')
  await expect(notice(page)).toContainText('Your AI apps work on Studio PC. Let them use this computer too?')
  await expect.poll(() => state.closed).toEqual(['connect'])                                 // 뜬 것만으로 다 말한 것이다 - 새로고침에도 되살아나지 않는다
  await notice(page).getByRole('button', { name: 'Dismiss' }).click()
  await expect(notice(page)).toHaveCount(0)
})

test('the notice names the app that asked, and its button connects this computer', async ({ page }) => {
  const { state, api } = await told(page, 'asked', { ...APART, asked_by: 'Grok Bot' })
  await expect(notice(page)).toContainText('Grok Bot asked to use this computer')
  expect(state.closed).toEqual([])                                                           // 청한 것은 사람이 답할 때까지 남는다
  await notice(page).getByRole('button', { name: 'Use this computer' }).click()
  await expect(notice(page)).toContainText('Your AI apps can use this computer now')
  expect(api.calls.filter((call) => call === 'POST /api/connect/pc-home')).toHaveLength(1)
  await expect.poll(() => state.closed).toEqual(['asked'])
})

test('the notice steps aside while the same button is on the page', async ({ page }) => {
  await told(page, 'asked', { ...APART, asked_by: 'Grok Bot' })
  await openSettingsSection(page, 'connect')
  await expect(press(page)).toBeVisible()
  await expect(notice(page)).toHaveCount(0)
})

test('a connected computer says once that another one joined or took over, and shows where to undo it', async ({ page }) => {
  const paired = { pc_home: { paired: true, issuer: 'https://mcp.nablanous.com', connection: 'pc-home' } }
  const { state } = await open(page, { view: { ...seen('linked', [{ ...STUDIO, main: false }, { ...LAPTOP, main: true }]), computer: 'Studio PC' }, device: paired })
  state.notice = 'joined'
  await page.reload()
  await expect(notice(page)).toContainText('Your AI apps can use Studio PC now. If you did not do this, remove it in Settings.', { timeout: 15_000 })
  expect(state.closed).toEqual([])                                                           // 사람이 볼 때까지 남는다
  await notice(page).getByRole('button', { name: 'Dismiss' }).click()
  await expect.poll(() => state.closed).toEqual(['joined'])

  state.view = { ...seen('linked', [STUDIO, LAPTOP]), computer: 'Studio PC' }
  state.notice = 'moved'
  await page.reload()
  await expect(notice(page)).toContainText('Your AI apps now work on Studio PC. If you did not do this, change it in Settings.', { timeout: 15_000 })
  await notice(page).getByRole('button', { name: 'Open Settings' }).click()
  await expect(mainLine(page).getByRole('button', { name: 'Make this the main computer' })).toBeVisible()
  await expect(notice(page)).toHaveCount(0)
  await expect.poll(() => state.closed).toEqual(['joined', 'moved'])
})

test('nothing pops up when there is nothing to say', async ({ page }) => {
  const { api } = await open(page)
  await expect.poll(() => api.calls.includes('GET /api/connect/pc-home'), { timeout: 15_000 }).toBe(true)
  await expect(notice(page)).toHaveCount(0)
})

// ── 그림 - NABLA_COMPUTERS_SCREENSHOTS=<출력 폴더> 일 때만 ──
const output = process.env.NABLA_COMPUTERS_SCREENSHOTS
for (const [theme, width] of [['light', 1280], ['dark', 1280], ['light', 420]]) {
  test(`capture this computer (${theme}, ${width})`, async ({ page }) => {
    test.skip(!output, 'Opt-in screenshots')
    mkdirSync(output, { recursive: true })
    const shot = async (name, options = {}) => { await drawn(page); await page.screenshot({ path: join(output, `${name}-${theme}-${width}.png`), animations: 'disabled', ...options }) }
    const { state } = await open(page, { theme, view: { ...APART, asked_by: 'Grok Bot', computer: 'Studio PC' } })
    for (const kind of ['joined', 'moved', 'asked']) {
      state.notice = kind
      await page.setViewportSize({ width: 1280, height: 860 })
      await page.reload()
      await expect(notice(page)).toBeVisible({ timeout: 15_000 })
      await page.setViewportSize({ width, height: 860 })
      await shot(`notice-${kind}`, { clip: { x: Math.max(0, width - 480), y: 680, width: Math.min(480, width), height: 180 } })   // 뒤의 화면은 지어낸 응답이라 알림만 담는다
    }
    await page.setViewportSize({ width: 1280, height: 860 })
    await openSettingsSection(page, 'connect')
    await expect(press(page)).toBeVisible()
    await page.setViewportSize({ width, height: 860 })
    await offer(page).scrollIntoViewIfNeeded()
    await shot('settings-not-connected')
    await press(page).click()
    await expect(mainLine(page)).toBeVisible()
    await mainLine(page).scrollIntoViewIfNeeded()
    await shot('settings-connected')
    await mainLine(page).getByRole('button').click()
    await expect(mainLine(page)).toContainText('Main computer: Field Laptop')
    await shot('settings-main')
  })
}
