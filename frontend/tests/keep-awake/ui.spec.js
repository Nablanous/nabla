// WP49 - URL 은 라우팅용 이름뿐이다. 앱 산출물은 디스크에서, API 는 메모리에서 내주고 그 밖의 요청은 모두 거절한다.
// 실 백엔드 · 상주 포트 · 계정 파일 · 외부 웹 사이트를 읽지 않는다.
// 절전 방지 표시는 레일의 상태 항목이다(app-frame AF2) - 이름이 `Keeping PC awake` 인 단추이고 누르면 Settings(Power 스위치가 거기 있다)를 연다.
import { readFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { test, expect } from '@playwright/test'
import { railItem } from '../frame.js'

const DIST = fileURLToPath(new URL('../../dist/', import.meta.url))
const LABEL = 'Keep awake while agents work'
const indicator = (page) => page.getByTestId('keep-awake-indicator')
const running = () => ({ run_id: 'wp49-running', structure_name: 'Working team', busy_agents: ['test-agent'], nodes: { work: { state: 'running', agent_id: 'test-agent' } } })
const waiting = () => ({ run_id: 'wp49-waiting', structure_name: 'Waiting team', nodes: { gate: { state: 'waiting', agent_id: 'test-agent', reason: 'awaiting_gate' } } })

async function fixture(page, { bridge = true, supported = true, enabled = true, autoActivate = true, runs = [], terminals = [] } = {}) {
  await page.clock.install()
  const world = { runs, terminals, reads: [], writes: [], blocked: [], errors: [] }
  page.on('pageerror', (error) => world.errors.push(error.message))
  await page.routeWebSocket('**/*', (socket) => socket.close())
  await page.route('**/*', async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    if (url.origin !== 'http://wp49.test') { world.blocked.push(req.url()); return route.abort() }
    if (url.pathname.startsWith('/api/')) {
      const p = url.pathname
      world.reads.push(p)
      if (req.method() !== 'GET') world.writes.push({ path: p, body: req.postData() })
      let json = []
      if (p === '/api/auth/status') json = { authenticated: true, via: 'session' }
      else if (p === '/api/runs/active') json = { runs: world.runs }
      else if (p === '/api/terminals') json = { terminals: world.terminals }
      else if (p === '/api/settings') json = {}
      else if (p === '/api/settings/api-keys') json = { keys: [], env_path: 'mock settings' }
      else if (p === '/api/settings/ui') json = { theme: 'light' }
      else if (p === '/api/platform-agents/del/candidates') json = { platform: 'del', candidates: [], pinned: null }
      else if (p === '/api/platform-agents') json = { agents: [{ id: 'del', name: 'Del', available: true }] }
      else if (p === '/api/chat/sessions') json = { sessions: [] }
      else if (p === '/api/inbox/reports/unread-count' || p === '/api/tasks') json = { total: 0, tasks: [] }
      else if (p === '/api/automations') json = { routines: [], workflows: [] }
      return route.fulfill({ json })
    }
    const file = path.resolve(DIST, `.${url.pathname === '/' ? '/index.html' : decodeURIComponent(url.pathname)}`)
    if (!file.startsWith(path.resolve(DIST) + path.sep)) throw new Error('Fixture asset escaped dist')
    const contentType = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.woff2': 'font/woff2', '.ico': 'image/x-icon' }[path.extname(file)] || 'application/octet-stream'
    try { return route.fulfill({ contentType, body: await readFile(file) }) }
    catch { return route.fulfill({ status: 404, body: 'Not Found' }) }
  })
  if (bridge) await page.addInitScript(({ supported: canUse, enabled: on, autoActivate: auto }) => {
    const listeners = new Set()
    const native = {
      state: { supported: canUse, enabled: on, active: false }, working: false, calls: [],
      push(state) { this.state = { ...this.state, ...state }; for (const fn of listeners) fn({ ...this.state }) },
      reconcile() { this.push({ active: auto && this.state.supported && this.state.enabled && this.working }); return { ...this.state } },
    }
    window.__wp49 = native
    const status = { status: 'idle', current: '0.3.0', offered: null, disabled: true }
    window.nabla = { desktop: {
      version: '0.3.0', backendVersion: '0.3.0', getStatus: async () => status, onStatus: () => () => {},
      keepAwake: {
        getState: async () => { native.calls.push(['getState']); return { ...native.state } },
        setEnabled: async (value) => { native.calls.push(['setEnabled', value]); native.state.enabled = value; return native.reconcile() },
        setWorking: async (value) => { native.calls.push(['setWorking', value]); native.working = value; return native.reconcile() },
        onState: (fn) => { listeners.add(fn); return () => listeners.delete(fn) },
      },
    } }
  }, { supported, enabled, autoActivate })
  await page.goto('/')
  // 레일의 아래 묶음이 섰다 - 늘 있는 톱니로 잰다. 가짜 입구 상태에 사람이 없어 계정 얼굴은 서지 않는다(D710 - 누가 로그인했을 때만)
  await expect(railItem(page, 'Settings')).toBeVisible()
  await expect.poll(() => world.reads.filter((p) => p === '/api/runs/active').length).toBeGreaterThan(0)
  return world
}

async function settings(page) {
  await railItem(page, 'Settings').click()                          // 레일의 톱니 - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  const dialog = page.getByRole('dialog', { name: 'Settings', exact: true })
  await expect(dialog).toBeVisible()
  return dialog
}

const calls = (page) => page.evaluate(() => window.__wp49.calls)
const workCalls = async (page) => (await calls(page)).filter(([method]) => method === 'setWorking')
const poll = (page) => page.clock.runFor(3100)

test('installed setting starts on; Running and Waiting hold the indicator until all work ends', async ({ page }) => {
  const world = await fixture(page)
  const dialog = await settings(page)
  await expect(dialog.getByTestId('keep-awake-settings')).toContainText('Power')
  await expect(dialog.getByRole('switch', { name: LABEL })).toBeChecked()
  await expect(indicator(page)).toHaveCount(0)
  expect((await calls(page)).filter(([name]) => name === 'setEnabled')).toEqual([])
  await dialog.getByTestId('keep-awake-settings').scrollIntoViewIfNeeded()
  await page.screenshot({ path: 'test-results/wp49-keep-awake-settings.png', fullPage: true })
  await page.keyboard.press('Escape')

  world.runs = [running()]
  await poll(page)
  await expect(indicator(page)).toHaveAccessibleName('Keeping PC awake')                  // 레일 항목 - 글자 없이 이름이 `aria-label` 이다
  await expect(indicator(page)).toHaveAttribute('data-testid', 'keep-awake-indicator')
  await expect(indicator(page).getByTestId('rail-dot')).toHaveCount(0)                     // 서 있는 것이 곧 할 말이라 표지를 얹지 않는다(D769)
  await expect(indicator(page)).toHaveAccessibleDescription('While agents work')
  await expect(page.getByTestId('rail-live')).toHaveText('Keeping PC awake')               // 옛 `role="status"` 는 레일 밖의 숨은 알림 한 곳으로 이사했다
  await page.screenshot({ path: 'test-results/wp49-keep-awake-active.png', fullPage: true })
  expect((await workCalls(page)).at(-1)).toEqual(['setWorking', true])
  world.runs = [waiting()]
  await poll(page)
  await expect(railItem(page, 'Needs you')).toBeVisible()                                  // 열지 않은 팝오버 - 항목만 보인다
  await expect(indicator(page)).toBeVisible()
  await expect(page.getByTestId('rail-live')).toHaveText('1 waiting for you. Keeping PC awake')
  world.runs = []
  await poll(page)
  await expect(indicator(page)).toHaveCount(0)
  expect((await workCalls(page)).at(-1)).toEqual(['setWorking', false])
  expect(world.writes).toEqual([])
  expect(world.blocked).toEqual([])
  expect(world.errors).toEqual([])
})

test('the indicator is a rail item that opens Settings, where the Power switch is', async ({ page }) => {
  const world = await fixture(page, { runs: [running()] })
  await expect(indicator(page)).toBeVisible()
  await indicator(page).click()
  const dialog = page.getByRole('dialog', { name: 'Settings', exact: true })
  await expect(dialog).toBeVisible()
  await expect(dialog.getByRole('switch', { name: LABEL })).toBeChecked()
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  await expect(indicator(page)).toBeFocused()                                              // 창을 연 단추로 포커스가 돌아온다
  expect(world.writes).toEqual([])
  expect(world.errors).toEqual([])
})

test('switching off releases activity and stops extra terminal reads until it is enabled again', async ({ page }) => {
  const world = await fixture(page, { runs: [running()] })
  await expect(indicator(page)).toBeVisible()
  const dialog = await settings(page)
  const toggle = dialog.getByRole('switch', { name: LABEL })
  await toggle.click()
  await expect(toggle).not.toBeChecked()
  await expect(indicator(page)).toHaveCount(0)
  await poll(page)
  const terminalReads = world.reads.filter((p) => p === '/api/terminals').length
  await poll(page)
  expect(world.reads.filter((p) => p === '/api/terminals')).toHaveLength(terminalReads)
  await toggle.click()
  await expect(toggle).toBeChecked()
  await expect(indicator(page)).toBeVisible()
  expect((await calls(page)).filter(([name]) => name === 'setEnabled')).toEqual([['setEnabled', false], ['setEnabled', true]])
  expect(world.writes).toEqual([])
  expect(world.errors).toEqual([])
})

test('a saved opt-out remains off while sessions are active', async ({ page }) => {
  const world = await fixture(page, { enabled: false, runs: [waiting()] })
  const dialog = await settings(page)
  await expect(dialog.getByRole('switch', { name: LABEL })).not.toBeChecked()
  await poll(page)
  await expect(indicator(page)).toHaveCount(0)
  expect(await workCalls(page)).not.toContainEqual(['setWorking', true])
  expect(world.reads).not.toContain('/api/terminals')
  expect(world.errors).toEqual([])
})

test('a live standalone working terminal holds awake; an idle prompt, login or finished run terminal does not', async ({ page }) => {
  const world = await fixture(page, { terminals: [{ id: 'standalone', alive: true, turn: 'working' }] })
  await poll(page)
  await expect(indicator(page)).toBeVisible()
  world.terminals = [
    { id: 'prompt', alive: true, turn: 'waiting' },
    { id: 'login', alive: true, turn: 'working', login: true },
    { id: 'ended', alive: true, turn: 'working', run_id: 'finished-run' },
  ]
  await poll(page)
  await expect(indicator(page)).toHaveCount(0)
  expect((await workCalls(page)).at(-1)).toEqual(['setWorking', false])
  expect(world.errors).toEqual([])
})

test('the sidebar follows actual native state rather than merely enabled or working', async ({ page }) => {
  await fixture(page, { runs: [running()], autoActivate: false })
  await expect.poll(() => workCalls(page)).toContainEqual(['setWorking', true])
  await expect(indicator(page)).toHaveCount(0)
  await page.evaluate(() => window.__wp49.push({ active: true }))
  await expect(indicator(page)).toBeVisible()
  await page.evaluate(() => window.__wp49.push({ active: false }))
  await expect(indicator(page)).toHaveCount(0)
})

test('an installed hidden document keeps polling and releases the blocker when the work ends', async ({ page }) => {
  const world = await fixture(page, { runs: [running()] })
  await expect(indicator(page)).toBeVisible()
  await page.evaluate(() => {
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' })
    document.dispatchEvent(new Event('visibilitychange'))
  })
  const before = world.reads.filter((p) => p === '/api/runs/active').length
  world.runs = []
  await poll(page)
  await expect.poll(() => world.reads.filter((p) => p === '/api/runs/active').length).toBeGreaterThan(before)
  await expect(indicator(page)).toHaveCount(0)
  expect((await workCalls(page)).at(-1)).toEqual(['setWorking', false])
  expect(world.errors).toEqual([])
})

for (const bridge of [false, true]) {
  test(`${bridge ? 'development shell' : 'web browser'} has no power setting, indicator or extra terminal polling`, async ({ page }) => {
    const world = await fixture(page, { bridge, supported: false, runs: [running()] })
    const dialog = await settings(page)
    await expect(dialog.getByRole('switch', { name: LABEL })).toHaveCount(0)
    await expect(dialog.getByTestId('keep-awake-settings')).toHaveCount(0)
    await expect(indicator(page)).toHaveCount(0)
    await poll(page)
    expect(world.reads).not.toContain('/api/terminals')
    if (bridge) expect(await workCalls(page)).toEqual([])
    expect(world.writes).toEqual([])
    expect(world.blocked).toEqual([])
    expect(world.errors).toEqual([])
  })
}
