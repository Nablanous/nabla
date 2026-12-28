// BT2: 웹 대체 동작과 BT1 메타데이터 브리지 계약. BT3: 마이크 · 카메라 묻기 띠, 페이지 대화상자(출처 · 숨은 칸 미룸), 내려받기 표시,
// Settings › Browser. D196: 브리지는 `select` · `bounds` 대신 보이는 칸들의 자리 `views` 를 받고, 상태에는 `selected` 대신 키가 든 칸
// `focused` 와 칸마다 연 칸 `opener` 가 실린다 — pane 배치 자체는 chat-browser-panes.spec.js 가 잰다. D660: 웹 칸은 Chat pane 이 아니라 그 옆의
// 웹 pane(`Browser tabs`)에 서고, Chat 옆의 새 칸은 ⌘K 의 New browser tab 이 연다. 바깥 사이트나 실제 셸 프로필에
// 접속하지 않는다 — 셸 쪽은 desktop/scripts/browser-smoke.mjs 가 시험판으로 잰다.
import { test, expect } from './nablaTest.js'
import { engineDraft, stubEngineChat } from './engineFixture.js'
import { deniedEngine, fakeEngine } from './fake-engine.js'
import { chatRegion, openAccountMenu, openWebTabFromPalette, railItem, signedIn } from './frame.js'

const row = (id, over = {}) => ({ id, url: `https://${id}.example/`, title: id, state: 'restored',
  loading: false, canGoBack: false, canGoForward: false, secure: true, blocked: null, error: null, notice: null, opener: null, ...over })

async function fakeApi(page) {
  await page.route('**/api/**', (route) => {
    const path = new URL(route.request().url()).pathname
    if (/^\/api\/(auth|approvals)\//.test(path)) return route.continue()
    if (path === '/api/platform-agents') return route.fulfill({ json: { agents: [{ id: 'del', name: 'Del', available: true }] } })
    if (path === '/api/platform-agents/del/candidates') return route.fulfill({ json: { candidates: [], pinned: null } })
    if (path === '/api/chat/sessions') return route.fulfill({ json: { sessions: [] } })
    if (path === '/api/settings') return route.fulfill({ json: {} })
    if (path === '/api/settings/api-keys') return route.fulfill({ json: { keys: [] } })
    if (path === '/api/runs/active') return route.fulfill({ json: { runs: [] } })
    return route.fulfill({ json: [] })
  })
  // Chat 칸은 엔진 칸이다(D654) - 입력칸 하나가 든 가짜 런타임을 띄워, 옛 Nabla 입력창이 하던 "층이 다시 마운트되지 않았다 · 키보드가 Chat 에 남는다" 를 잰다
  await stubEngineChat(page)
}

async function fakeBrowser(page, rows = []) {
  await page.addInitScript((start) => {
    const listeners = new Set()
    const focusListeners = new Set()
    const revealListeners = new Set()
    let sequence = 0
    const browser = window.__browser = {
      calls: [], state: { tabs: start, focused: null, prompts: [], dialogs: [], downloads: [], settings: { restoreTabs: true } }, refuseClose: false,
      push(next) { this.state = { ...this.state, ...next }; for (const fn of listeners) fn(this.state) },
      patch(id, over) { this.push({ tabs: this.state.tabs.map((webTab) => webTab.id === id ? { ...webTab, ...over } : webTab) }) },
      focusAddress(id = null) { for (const fn of focusListeners) fn(id) },
      // 셸이 앱 문서의 링크를 웹 칸으로 연 것처럼(D193) — 칸을 더해 밀고, 그 칸을 보이라고 알린다
      reveal(id, url, opener = null) {
        this.push({ tabs: [...this.state.tabs, { id, url, title: '', state: 'restored', loading: false, canGoBack: false, canGoForward: false,
          secure: true, blocked: null, error: null, notice: null, opener }] })
        for (const fn of revealListeners) fn(id)
      },
      // 마지막 views 에 든 칸 id 들(보이는 웹 칸)
      shown() { const last = this.calls.filter(([op]) => op === 'views').at(-1); return last ? last[1].map((r) => r.id) : null },
    }
    const action = (name, fn) => async (...args) => { browser.calls.push([name, ...args]); return fn?.(...args) || { ok: true } }
    window.nabla = { desktop: { browser: {
      list: action('list', () => browser.state),
      onState: (fn) => { listeners.add(fn); return () => listeners.delete(fn) },
      onFocusAddress: (fn) => { focusListeners.add(fn); return () => focusListeners.delete(fn) },
      onReveal: (fn) => { revealListeners.add(fn); return () => revealListeners.delete(fn) },
      create: action('create', (options) => {
        const id = `bt_${String(++sequence).padStart(16, '0')}`
        // 셸처럼 답을 먼저 돌려주고 상태는 그 뒤에 민다
        setTimeout(() => browser.push({ tabs: [...browser.state.tabs, { id, url: '', title: '', state: 'empty', opener: null }] }), 0)
        return { id }
      }),
      // 보이는 칸들의 자리 — 셸처럼 되살린 칸이 보이게 되면 싣는다(프로필을 못 열면 칸의 한 줄)
      views: action('views', (rows) => {
        for (const { id } of rows) {
          const tab = browser.state.tabs.find((webTab) => webTab.id === id)
          if (tab?.state !== 'restored') continue
          if (browser.profileError) setTimeout(() => browser.patch(id, { notice: { kind: 'profile' } }), 0)
        }
      }),
      navigate: action('navigate', (id, text) => {
        if (text === 'app') return { error: 'app' }
        if (/^\s*javascript:/i.test(text)) return { error: 'scheme' }
        if (text === 'search words') return { error: 'address' }
        // 셸처럼 프로필을 못 열면 친 주소를 칸에 남기고(되살린 칸과 같은 상태) 알림 줄을 단다
        if (browser.profileError) {
          browser.patch(id, { url: new URL(/^https?:/i.test(text) ? text : `https://${text.trim()}`).href, state: 'restored', notice: { kind: 'profile' } })
          return { error: 'profile' }
        }
        browser.patch(id, { url: 'https://example.com/', state: 'live', loading: true, notice: null })
      }),
      close: action('close', (id) => {
        if (browser.refuseClose) return
        browser.push({ tabs: browser.state.tabs.filter((webTab) => webTab.id !== id) })
      }),
      move: action('move', (id, index) => {
        const rows = [...browser.state.tabs]
        const [webTab] = rows.splice(rows.findIndex((item) => item.id === id), 1)
        rows.splice(index, 0, webTab)
        browser.push({ tabs: rows })
      }),
      back: action('back'), forward: action('forward'), reload: action('reload'), stop: action('stop'),
      openOutside: action('openOutside', (id) => (browser.state.tabs.find((webTab) => webTab.id === id)?.url === 'http://nabla.test/' ? { error: 'app' } : null)),
      overlay: action('overlay'),
      // BT3 — 답한 묻기 · 대화상자는 셸처럼 목록에서 빠진다
      permission: action('permission', (id) => { browser.push({ prompts: browser.state.prompts.filter((row) => row.id !== id) }) }),
      dialog: action('dialog', (id) => { browser.push({ dialogs: browser.state.dialogs.filter((row) => row.id !== id) }) }),
      download: action('download', (id, what) => {
        if (what === 'dismiss') browser.push({ downloads: browser.state.downloads.filter((row) => row.id !== id) })
      }),
      clearData: action('clearData', () => { browser.push({ tabs: [], focused: null, prompts: [], dialogs: [] }) }),
      settings: action('settings', (patch) => { browser.push({ settings: { ...browser.state.settings, ...patch } }) }),
    } } }
  }, rows)
}

// 웹 칸은 Chat 옆 웹 pane 의 줄(`Browser tabs`)에 선다 - Chat pane 에는 줄이 없다(D660)
const browserStrip = (page) => page.getByRole('tablist', { name: 'Browser tabs', exact: true })
const webAddress = (page) => page.getByRole('textbox', { name: 'Web address' })
const calls = (page, method) => page.evaluate((name) => window.__browser.calls.filter(([op]) => op === name), method)
const shown = (page) => page.evaluate(() => window.__browser.shown())
const focusBar = (page) => page.getByTestId('pane-focus-bar')
// ⌘K → New browser tab(D660) — Chat 옆 pane 에 빈 칸을 연다(옛 Nabla pane 의 `+` 자리)
const newBrowserTab = (page) => openWebTabFromPalette(page)

test.beforeEach(async ({ page }) => { await fakeApi(page) })

test('web mode opens the address in the pane, never a window, and goes outside only from More › Open in system browser', async ({ page, context }) => {
  await fakeEngine(page)
  await page.route('https://example.com/**', (route) => route.fulfill({ body: 'Example' }))
  await page.goto('/')
  await expect(page.getByTestId('browser-strip')).toHaveCount(0)                   // Chat pane 에는 띠가 없다
  await expect(chatRegion(page)).toBeVisible()
  const draft = engineDraft(page)
  await draft.fill('Keep this conversation draft')
  let opened = 0
  context.on('page', () => { opened += 1 })
  await newBrowserTab(page)
  await expect(browserStrip(page).getByRole('tab', { name: 'New browser tab', exact: true })).toHaveAttribute('aria-selected', 'true')
  await expect(webAddress(page)).toBeFocused()
  await webAddress(page).fill('search words')
  await webAddress(page).press('Enter')
  await expect(page.getByRole('alert')).toHaveText('Enter a web address')
  await webAddress(page).fill('javascript:alert(1)')
  await webAddress(page).press('Enter')
  await expect(page.getByRole('alert')).toHaveText('Only web addresses open here')
  await webAddress(page).fill('example.com/path')
  await webAddress(page).press('Enter')
  await expect(page.getByTestId('page-canvas')).toBeVisible()
  // 웹 칸은 iframe 이 아니고, Chat 칸에도 틀이 없다(D685 M3)
  await expect(page.locator('iframe, webview')).toHaveCount(0)
  await expect(page.getByRole('alert')).toHaveCount(0)
  expect(opened).toBe(0)
  // noopener가 opener 연결을 끊어도 context의 새 페이지 사건으로 주소를 확인한다.
  const popup = context.waitForEvent('page')
  await page.getByTestId('web-toolbar').getByRole('button', { name: 'More', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Open in system browser' }).click()
  const outside = await popup
  await expect(outside).toHaveURL('https://example.com/path')
  await expect.poll(() => outside.evaluate(() => window.opener)).toBeNull()
  expect(opened).toBe(1)
  await expect(browserStrip(page).getByRole('tab')).toHaveCount(1)
  await expect(draft).toHaveValue('Keep this conversation draft')
  await expect(page.locator('iframe, webview')).toHaveCount(0)
})

test('restores ordered tabs beside Chat, loads only the one each pane shows, and keeps Chat mounted and in view', async ({ page }) => {
  await fakeBrowser(page, [row('a'), row('b')])
  await page.goto('/')
  await expect(browserStrip(page).getByRole('tab')).toHaveText(['a', 'b'])
  await expect(browserStrip(page).getByRole('tab', { name: 'a', exact: true })).toHaveAttribute('aria-selected', 'true')
  await expect(browserStrip(page).getByRole('tab', { name: 'b', exact: true })).toHaveAttribute('aria-selected', 'false')
  await expect(page.getByRole('button', { name: 'Close Nabla' })).toHaveCount(0)
  // 고르지 않은 칸은 싣지 않는다 - 셸에 보이는 것은 그 pane 이 보이는 칸 하나다. 되살린 칸은 앱이 다시 열지 않는다
  await expect.poll(() => shown(page)).toEqual(['a'])
  expect((await calls(page, 'views')).every(([, rows]) => rows.every((r) => r.id === 'a'))).toBeTruthy()
  expect(await calls(page, 'navigate')).toEqual([])
  const draft = engineDraft(page)
  await draft.fill('Still here')
  await browserStrip(page).getByRole('tab', { name: 'b', exact: true }).click()
  await expect.poll(() => shown(page)).toEqual(['b'])
  await expect(webAddress(page)).toHaveValue('https://b.example/')
  // 웹 칸을 골라도 대화는 옆에 그대로 보인다(D660 - 옛 판은 같은 pane 의 대화를 가렸다)
  await expect(draft).toBeVisible()
  await expect(draft).toHaveValue('Still here')
  await expect(page.locator('iframe, webview')).toHaveCount(0)
})

test('creates a blank tab, sends address text unchanged, and renders pushed metadata', async ({ page }) => {
  await fakeBrowser(page)
  await page.goto('/')
  await newBrowserTab(page)
  await expect(webAddress(page)).toBeFocused()
  await expect(page.getByText('Enter a web address', { exact: true })).toBeVisible()
  const id = 'bt_0000000000000001'
  await webAddress(page).fill('  EXAMPLE.com/path  ')
  await webAddress(page).press('Enter')
  await expect.poll(() => calls(page, 'navigate')).toContainEqual(['navigate', id, '  EXAMPLE.com/path  '])
  await page.evaluate((id) => window.__browser.patch(id, { title: 'Example title', loading: true }), id)
  await expect(browserStrip(page).getByRole('tab', { name: 'Example title' })).toBeVisible()
  await expect(page.getByRole('status', { name: 'Loading Example title' })).toBeVisible()
  await page.getByRole('button', { name: 'Stop loading' }).click()
  await expect.poll(() => calls(page, 'stop')).toContainEqual(['stop', id])
  await page.evaluate((id) => window.__browser.patch(id, { loading: false, canGoBack: true, canGoForward: true, secure: false }), id)
  await expect(page.getByText('Not secure', { exact: true })).toBeVisible()
  for (const [name, method] of [['Back', 'back'], ['Forward', 'forward'], ['Reload', 'reload']]) {
    await page.getByRole('button', { name, exact: true }).click()
    await expect.poll(() => calls(page, method)).toContainEqual([method, id])
  }
  await page.getByRole('button', { name: 'More', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Open in system browser' }).click()
  await expect.poll(() => calls(page, 'openOutside')).toContainEqual(['openOutside', id])
  await webAddress(page).click()
  await expect.poll(() => webAddress(page).evaluate((node) => node.selectionEnd - node.selectionStart)).toBe('https://example.com/'.length)
  await webAddress(page).fill('discard this')
  await webAddress(page).press('Escape')
  await expect(webAddress(page)).toHaveValue('https://example.com/')
  await page.evaluate((id) => window.__browser.focusAddress(id), id)
  await expect(webAddress(page)).toBeFocused()
})

test('rejects addresses inline and hands the focus back to Chat when the shell reports the app origin', async ({ page }) => {
  await fakeBrowser(page, [row('a')])
  await page.goto('/')
  await browserStrip(page).getByRole('tab', { name: 'a', exact: true }).click()
  for (const [text, error] of [['javascript:alert(1)', 'Only web addresses open here'], ['search words', 'Enter a web address']]) {
    await webAddress(page).fill(text)
    await webAddress(page).press('Enter')
    await expect(page.getByRole('alert')).toHaveText(error)
  }
  await expect(focusBar(page)).toHaveCount(1)                                      // 초점은 그 웹 pane 이다
  await webAddress(page).fill('app')
  await webAddress(page).press('Enter')
  // 앱 자기 주소는 웹 칸에 열지 않는다 - Chat pane 이 초점 pane 이 된다(그 pane 에는 막대가 없다)
  await expect(focusBar(page)).toHaveCount(0)
  await expect(chatRegion(page)).toBeVisible()
  // 막힌 앱 주소가 칸에 남아 있을 때의 바깥 열기도 같다 - 틀린 주소라고 말하지 않는다
  await page.evaluate(() => { for (const { id } of window.__browser.state.tabs) window.__browser.patch(id, { url: 'http://nabla.test/', state: 'failed', error: { code: -20 } }) })
  await expect(webAddress(page)).toHaveValue('http://nabla.test/')
  await page.getByTestId('web-toolbar').getByRole('button', { name: 'More', exact: true }).click()
  await expect(focusBar(page)).toHaveCount(1)
  await page.getByRole('menuitem', { name: 'Open in system browser' }).click()
  await expect(focusBar(page)).toHaveCount(0)
  await expect(page.getByRole('alert')).toHaveCount(0)
})

test('close waits for the shell and selects right, then left, and the last close takes the pane away', async ({ page }) => {
  await fakeBrowser(page, [row('a'), row('b'), row('c')])
  await page.goto('/')
  await browserStrip(page).getByRole('tab', { name: 'b', exact: true }).click()
  await page.evaluate(() => { window.__browser.refuseClose = true })
  await page.getByRole('button', { name: 'Close b', exact: true }).click()
  await expect(browserStrip(page).getByRole('tab', { name: 'b', exact: true })).toHaveAttribute('aria-selected', 'true')
  await page.evaluate(() => { window.__browser.refuseClose = false })
  await page.getByRole('button', { name: 'Close b', exact: true }).click()
  await expect(browserStrip(page).getByRole('tab', { name: 'c', exact: true })).toHaveAttribute('aria-selected', 'true')
  await browserStrip(page).getByRole('tab', { name: 'c', exact: true }).click({ button: 'middle' })
  await expect(browserStrip(page).getByRole('tab', { name: 'a', exact: true })).toHaveAttribute('aria-selected', 'true')
  await page.getByRole('button', { name: 'Close a', exact: true }).click()
  await expect(page.getByTestId('browser-strip')).toHaveCount(0)
  await expect(page.getByTestId('browser-pane')).toHaveCount(1)
  await expect(chatRegion(page)).toBeVisible()
})

test('reorders web tabs by keyboard and drag; tablist navigation follows order', async ({ page }) => {
  await fakeBrowser(page, [row('a'), row('b'), row('c')])
  await page.goto('/')
  const b = browserStrip(page).getByRole('tab', { name: 'b', exact: true })
  await b.click()
  await b.press('Control+Shift+PageUp')
  await expect.poll(() => calls(page, 'move')).toContainEqual(['move', 'b', 0])
  await expect(browserStrip(page).getByRole('tab')).toHaveText(['b', 'a', 'c'])
  await b.press('Home')
  await expect(b).toBeFocused()
  await page.keyboard.press('End')
  await expect(browserStrip(page).getByRole('tab', { name: 'c', exact: true })).toBeFocused()
  await page.keyboard.press('ArrowRight')
  await expect(b).toBeFocused()
  // 줄 위의 자리는 칸의 가운데로 갈린다 — c 의 오른쪽 끝(닫기 단추)에 놓으면 c 뒤다
  await b.dragTo(page.getByRole('button', { name: 'Close c', exact: true }))
  await expect(browserStrip(page).getByRole('tab')).toHaveText(['a', 'c', 'b'])
  await expect.poll(() => calls(page, 'move')).toContainEqual(['move', 'b', 2])
  // 첫 칸의 왼쪽 끝에 놓으면 맨 앞이다
  await b.dragTo(browserStrip(page).getByRole('tab', { name: 'a', exact: true }), { targetPosition: { x: 4, y: 8 } })
  await expect(browserStrip(page).getByRole('tab')).toHaveText(['b', 'a', 'c'])
  await expect(page.getByTestId('browser-pane')).toHaveCount(2)
})

test('Settings and palette hide the page; sidebar and Studio hide it without forgetting selection', async ({ page }) => {
  await fakeBrowser(page, [row('a', { state: 'live' })])
  await page.goto('/')
  await browserStrip(page).getByRole('tab', { name: 'a', exact: true }).click()
  await railItem(page, 'Settings').click()                          // 레일의 톱니 - 아무도 로그인하지 않은 판에도 있다(계정 메뉴는 누가 로그인했을 때만, D710)
  await expect.poll(() => calls(page, 'overlay')).toContainEqual(['overlay', true])
  await expect(page.getByRole('dialog', { name: 'Settings', exact: true })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect.poll(async () => (await calls(page, 'overlay')).at(-1)).toEqual(['overlay', false])
  await page.keyboard.press('Control+k')
  await expect(page.getByTestId('palette')).toBeVisible()
  await expect.poll(async () => (await calls(page, 'overlay')).at(-1)).toEqual(['overlay', true])
  await page.keyboard.press('Escape')
  await expect.poll(async () => (await calls(page, 'overlay')).at(-1)).toEqual(['overlay', false])
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  await expect.poll(() => shown(page)).toEqual([])
  await page.getByRole('button', { name: /^Chat\b/ }).first().click()
  await expect(browserStrip(page).getByRole('tab', { name: 'a', exact: true })).toHaveAttribute('aria-selected', 'true')
  await expect.poll(() => shown(page)).toEqual(['a'])
  await page.keyboard.press('Control+k')
  await page.getByTestId('palette-input').fill('New team')
  await page.getByTestId('palette-item').first().click()
  await expect.poll(() => shown(page)).toEqual([])
})

test('the palette Chat item keeps the page beside Chat in view; the views rectangle follows the pane', async ({ page }) => {
  await fakeBrowser(page, [row('a', { state: 'live' })])
  await page.goto('/')
  await browserStrip(page).getByRole('tab', { name: 'a', exact: true }).click()
  await expect.poll(() => shown(page)).toEqual(['a'])
  const [{ id, ...bounds }] = (await calls(page, 'views')).at(-1)[1]
  const pane = await page.getByTestId('web-pane').boundingBox()
  expect(id).toBe('a')
  expect(bounds).toEqual(pane)
  await page.setViewportSize({ width: 1000, height: 720 })
  await expect.poll(async () => (await calls(page, 'views')).at(-1)[1][0]?.width).not.toEqual(bounds.width)
  await page.keyboard.press('Control+k')
  await page.getByTestId('palette-input').fill('Chat')
  await page.getByTestId('palette-item').filter({ hasText: 'Talk to your agents' }).click()
  // 대화는 늘 보인다 - 옛 판처럼 웹 칸을 내리고 Nabla 칸을 고를 일이 없고, 웹 칸은 옆에 그대로다
  await expect(chatRegion(page)).toBeVisible()
  await expect(railItem(page, 'Chat')).toHaveAttribute('aria-current', 'page')
  await expect(browserStrip(page).getByRole('tab', { name: 'a', exact: true })).toHaveAttribute('aria-selected', 'true')
  await expect.poll(() => shown(page)).toEqual(['a'])
})

test('outside, failed, crashed and blocked states stay in trusted chrome', async ({ page }) => {
  await fakeBrowser(page, [row('a')])
  await page.goto('/')
  await browserStrip(page).getByRole('tab', { name: 'a', exact: true }).click()
  await page.evaluate(() => window.__browser.patch('a', { title: '', state: 'outside', url: 'https://outside.example/' }))
  await expect(page.getByTestId('web-toolbar')).toContainText('outside.example opens only in your system browser')
  await page.getByTestId('web-toolbar').getByRole('button', { name: 'More', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Open in system browser' }).click()
  await expect.poll(() => calls(page, 'openOutside')).toContainEqual(['openOutside', 'a'])
  await page.evaluate(() => window.__browser.patch('a', { state: 'failed', error: { code: -105 } }))
  await expect(page.getByTestId('web-toolbar')).toContainText("This site can't be reached")
  await expect(page.getByTestId('web-toolbar')).not.toContainText('-105')
  await expect(page.getByTestId('web-toolbar').getByTitle(/-105/)).toHaveCount(0)            // 코드는 툴팁에도 없다(D736)
  await page.evaluate(() => window.__browser.patch('a', { state: 'crashed', error: null }))
  await expect(page.getByTestId('web-toolbar')).toContainText('This page stopped')
  await page.evaluate(() => window.__browser.patch('a', { state: 'blocked', blocked: 'scheme' }))
  await expect(page.getByTestId('web-toolbar')).toContainText('Only web addresses open here')
  await expect(page.getByTestId('web-pane')).toHaveText('')
})

test('nested confirmation stays covered until Settings closes, with no gap on menu handoff', async ({ page }) => {
  await signedIn(page)                                              // 계정 메뉴 → Settings 의 넘김을 잰다 - 메뉴는 누가 로그인했을 때만 있다(D710)
  await fakeBrowser(page, [row('a', { state: 'live' })])
  await page.goto('/')
  await browserStrip(page).getByRole('tab', { name: 'a', exact: true }).click()
  await openAccountMenu(page)
  await page.getByRole('menuitem', { name: 'Settings', exact: true }).click()
  const settings = page.getByRole('dialog', { name: 'Settings', exact: true })
  await settings.getByTestId('settings-nav-browser').click()   // D670 - 절마다 따로 보인다
  // Settings 안에서 확인 상자를 여는 것 — 옛 API keys 절의 Delete 가 사라져(Settings › Connections 는 창 안에서 묻는다) Browser 의 것을 쓴다
  await settings.getByRole('button', { name: 'Clear browsing data', exact: true }).click()
  await expect(page.getByRole('dialog')).toHaveCount(2)
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toHaveCount(1)
  expect(await calls(page, 'overlay')).toEqual([['overlay', true]])
  await page.keyboard.press('Escape')
  await expect.poll(() => calls(page, 'overlay')).toEqual([['overlay', true], ['overlay', false]])
})

// 대화 안 찾기 막대(Ctrl+F)가 웹 칸을 덮지 않던 단언은 그 막대와 함께 걷었다(D654 - Nabla 의 Chat 화면)
test('a page new-tab event focuses the new address', async ({ page }) => {
  await fakeBrowser(page, [row('a', { state: 'live' })])
  await page.goto('/')
  await engineDraft(page).click()
  await browserStrip(page).getByRole('tab', { name: 'a', exact: true }).click()
  expect(await calls(page, 'overlay')).toEqual([])
  // 셸의 Ctrl+T(D196) — 누른 칸 곁에 빈 칸을 밀고, 보이라고 알린 뒤, 그 칸의 주소 칸으로 포커스를 옮기라고 한다
  await page.evaluate(() => {
    window.__browser.reveal('new', '', 'a')
    window.__browser.focusAddress('new')
  })
  await expect(webAddress(page)).toBeFocused()
  await expect(browserStrip(page).getByRole('tab')).toHaveText(['a', 'New browser tab'])
  await expect(browserStrip(page).getByRole('tab', { name: 'New browser tab', exact: true })).toHaveAttribute('aria-selected', 'true')
})

test('the toast sits in the first web pane strip while a page shows, and floats again once no web pane is left', async ({ page }) => {
  await fakeBrowser(page, [row('a', { state: 'live' })])
  await page.addInitScript(() => {
    window.Notification = class {
      static permission = 'denied'
      static requestPermission() { return Promise.resolve('denied') }
    }
  })
  await page.goto('/')
  await browserStrip(page).getByRole('tab', { name: 'a', exact: true }).click()
  await page.keyboard.press('Control+k')
  await page.getByTestId('palette-input').fill('Run notifications')
  await page.getByTestId('palette-item').first().click()
  await expect(page.getByTestId('browser-strip').getByTestId('browser-toast-host').getByTestId('toast')).toHaveText(/Notifications are blocked/)
  // 웹 pane 이 걷히면 토스트는 원래 자리(창 아래 가운데)로 간다 - 가릴 웹 뷰가 없다
  await page.getByRole('button', { name: 'Close a', exact: true }).click()
  await expect(page.getByTestId('browser-toast-host')).toHaveCount(0)
  await expect(page.getByTestId('toast')).toBeVisible()
  await expect(page.getByTestId('toast')).toHaveCSS('position', 'fixed')
})

test('page pushes never change what a pane shows — selection is the screen\'s', async ({ page }) => {
  await fakeBrowser(page, [row('a', { state: 'live' }), row('b', { state: 'live' })])
  await page.goto('/')
  const a = browserStrip(page).getByRole('tab', { name: 'a', exact: true })
  const b = browserStrip(page).getByRole('tab', { name: 'b', exact: true })
  await b.click()
  await expect.poll(() => shown(page)).toEqual(['b'])
  // Chat 으로 키를 옮긴 뒤 - 옛 셸의 selected 는 더 읽지 않고, 키가 든 칸(focused)은 pane 의 초점만 옮긴다
  await engineDraft(page).click()
  await expect(focusBar(page)).toHaveCount(0)
  await page.evaluate(() => window.__browser.push({ selected: 'a', focused: 'a' }))
  await expect(focusBar(page)).toHaveCount(1)
  await expect(b).toHaveAttribute('aria-selected', 'true')
  await expect(a).toHaveAttribute('aria-selected', 'false')
  await page.evaluate(() => window.__browser.push({ selected: null, focused: null }))
  await expect(b).toHaveAttribute('aria-selected', 'true')
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  await page.getByRole('button', { name: /^Chat\b/ }).first().click()
  await page.evaluate(() => window.__browser.push({ focused: null }))
  await expect(b).toHaveAttribute('aria-selected', 'true')
  await expect.poll(() => shown(page)).toEqual(['b'])
})

test('a restored tab reports an unusable profile without touching the conversation', async ({ page }) => {
  await fakeBrowser(page, [row('a'), row('b')])
  await page.goto('/')
  const draft = engineDraft(page)
  await draft.fill('Typed before the notice')
  await page.evaluate(() => { window.__browser.profileError = true })
  // 처음 보인 a 는 이미 실렸다 - 고르지 않았던 b 가 보일 때 셸이 프로필을 열지 못한다
  await browserStrip(page).getByRole('tab', { name: 'b', exact: true }).click()
  await expect(page.getByTestId('web-toolbar')).toContainText('Could not open the browser profile')
  await expect(draft).toBeVisible()
  await expect(draft).toHaveValue('Typed before the notice')
  await expect(chatRegion(page)).toBeVisible()
})

// 친 주소가 프로필에서 막혀도 칸은 그 주소를 쥐고 다시 시도와 시스템 브라우저 두 길을 준다. Try again 은 친 주소와 같은 navigate 로 그
// 주소를 다시 연다 — 셸은 그것을 사람이 연 주소로 쳐 내려받기 주소도 받고, reload 로는 받지 않는다(desktop/test/browser-tabs.test.mjs 가
// 진짜 tabs.js 로 잰다)
test('an address the profile refused stays in the tab, and Try again opens it again as typed', async ({ page }) => {
  await fakeBrowser(page)
  await page.goto('/')
  await page.evaluate(() => { window.__browser.profileError = true })
  await newBrowserTab(page)
  const id = 'bt_0000000000000001'
  await webAddress(page).fill('download.example/file.zip')
  await webAddress(page).press('Enter')
  const toolbar = page.getByTestId('web-toolbar')
  await expect(toolbar).toContainText('Could not open the browser profile')
  await expect(webAddress(page)).toHaveValue('https://download.example/file.zip')
  await expect(page.getByRole('alert')).toHaveCount(0)
  await toolbar.getByRole('button', { name: 'Open in system browser' }).click()
  await expect.poll(() => calls(page, 'openOutside')).toEqual([['openOutside', id]])
  await page.evaluate(() => { window.__browser.profileError = false })
  await toolbar.getByRole('button', { name: 'Try again' }).click()
  await expect(toolbar).not.toContainText('Could not open the browser profile')
  expect(await calls(page, 'navigate')).toEqual([['navigate', id, 'download.example/file.zip'], ['navigate', id, 'https://download.example/file.zip']])
  expect(await calls(page, 'reload')).toEqual([])
  await expect(page.getByRole('alert')).toHaveCount(0)
})

// 서버가 칸을 주지 않는 호출자(동료 · LAN) - 칸 줄과 주소는 남고 바깥으로 여는 길이 그 칸의 페이지를 대신한다
test('web mode without the engine keeps the tab, says so and still opens the address outside', async ({ page, context }) => {
  await deniedEngine(page)
  await page.route('https://example.com/**', (route) => route.fulfill({ body: 'Example' }))
  await page.goto('/')
  await newBrowserTab(page)
  await webAddress(page).fill('example.com/from-button')
  await webAddress(page).press('Enter')
  await expect(page.getByTestId('web-toolbar').getByText(/opens only in your system browser/)).toBeVisible()
  await expect(page.getByTestId('page-canvas')).toHaveCount(0)
  const popup = context.waitForEvent('page')
  await page.getByTestId('web-toolbar').getByRole('button', { name: 'More', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Open in system browser' }).click()
  await expect(await popup).toHaveURL('https://example.com/from-button')
})

const PROMPT_1 = 'bp_0000000000000001'
const PROMPT_2 = 'bp_0000000000000002'

test('the permission bar names the site and devices on its own tab and answers once', async ({ page }) => {
  await fakeBrowser(page, [row('a', { state: 'live' }), row('b', { state: 'live' })])
  await page.goto('/')
  await browserStrip(page).getByRole('tab', { name: 'a', exact: true }).click()
  await page.evaluate((id) => window.__browser.push({ prompts: [{ id, tab: 'a', host: 'chatgpt.com', page: 'chatgpt.com', devices: ['microphone'] }] }), PROMPT_1)
  const bar = page.getByTestId('permission-bar')
  await expect(bar).toContainText('chatgpt.com wants to use your microphone')
  await bar.getByRole('button', { name: 'Allow', exact: true }).click()
  await expect.poll(() => calls(page, 'permission')).toEqual([['permission', PROMPT_1, true]])
  await expect(bar).toHaveCount(0)
  // 다른 칸의 묻기는 그 칸을 고를 때 보인다 — 끼워 넣은 프레임이 물으면 페이지의 호스트도 말한다
  await page.evaluate((id) => window.__browser.push({ prompts: [{ id, tab: 'b', host: 'meet.example', page: 'b.example', devices: ['camera', 'microphone'] }] }), PROMPT_2)
  await expect(bar).toHaveCount(0)
  await browserStrip(page).getByRole('tab', { name: 'b', exact: true }).click()
  await expect(bar).toContainText('meet.example (in a frame on b.example) wants to use your camera and microphone')
  await bar.getByRole('button', { name: 'Block', exact: true }).click()
  await expect.poll(() => calls(page, 'permission')).toContainEqual(['permission', PROMPT_2, false])
  await page.evaluate(() => window.__browser.patch('b', { notice: { kind: 'media', devices: ['microphone'] } }))
  await expect(page.getByTestId('web-toolbar')).toContainText('Microphone access was blocked')
})

const DIALOG_1 = 'bg_0000000000000001'
const DIALOG_2 = 'bg_0000000000000002'
const DIALOG_3 = 'bg_0000000000000003'
const dialogRow = (id, over) => ({ id, tab: 'b', host: 'b.example', page: 'b.example', type: 'alert', message: '', defaultText: '', blockable: false, ...over })

test('page dialogs carry the site origin, never the app name, and wait until their tab is shown', async ({ page }) => {
  await fakeBrowser(page, [row('a', { state: 'live' }), row('b', { state: 'live' })])
  await page.goto('/')
  await browserStrip(page).getByRole('tab', { name: 'a', exact: true }).click()
  const box = page.getByTestId('page-dialog')
  // 숨은 칸(b)이 띄운 confirm — 고른 칸(a)에는 그리지 않고, b 칸에 기다리는 수만 선다
  await page.evaluate((d) => window.__browser.push({ dialogs: [d] }), dialogRow(DIALOG_1, { type: 'confirm', message: 'Delete this chat?' }))
  await expect(box).toHaveCount(0)
  await expect(browserStrip(page).getByTestId('browser-tab-waiting')).toHaveText('1')
  expect(await calls(page, 'dialog')).toEqual([])
  await browserStrip(page).getByRole('tab', { name: 'b', exact: true }).click()
  await expect(box).toBeVisible()
  await expect(box).toHaveAttribute('aria-label', 'b.example says')
  await expect(box.getByText('b.example says', { exact: true })).toBeVisible()
  await expect(box).toContainText('Delete this chat?')
  await expect(box).not.toContainText('Nabla')
  await expect(browserStrip(page).getByTestId('browser-tab-waiting')).toHaveCount(0)
  await box.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect.poll(() => calls(page, 'dialog')).toEqual([['dialog', DIALOG_1, { ok: false, text: '', block: false }]])
  await expect(box).toHaveCount(0)
  // 끼워 넣은 프레임의 prompt — 출처를 프레임의 호스트로 말하고, 둘째부터는 더 띄우지 않기를 고를 수 있다
  await page.evaluate((d) => window.__browser.push({ dialogs: [d] }),
    dialogRow(DIALOG_2, { type: 'prompt', host: 'frame.example', message: 'Your name?', defaultText: 'Ann', blockable: true }))
  await expect(box).toHaveAttribute('aria-label', 'An embedded page at frame.example says')
  const answer = box.getByRole('textbox', { name: 'Answer to An embedded page at frame.example says' })
  await expect(answer).toHaveValue('Ann')
  await expect(answer).toBeFocused()
  await answer.fill('Bo')
  await box.getByRole('checkbox', { name: "Don't let this site show more dialogs" }).check()
  await answer.press('Enter')
  await expect.poll(() => calls(page, 'dialog')).toContainEqual(['dialog', DIALOG_2, { ok: true, text: 'Bo', block: true }])
  // alert 은 Esc 로도 닫힌다(확인으로 답한다)
  await page.evaluate((d) => window.__browser.push({ dialogs: [d] }), dialogRow(DIALOG_3, { message: 'Saved' }))
  await expect(box.getByRole('button', { name: 'Cancel', exact: true })).toHaveCount(0)
  await expect(box.getByRole('button', { name: 'OK', exact: true })).toBeFocused()
  await page.keyboard.press('Escape')
  await expect.poll(() => calls(page, 'dialog')).toContainEqual(['dialog', DIALOG_3, { ok: true, text: '', block: false }])
})

test('the download indicator appears with a download, hides the page while open, and only cancels, shows or removes', async ({ page }) => {
  await fakeBrowser(page, [row('a', { state: 'live' })])
  await page.goto('/')
  await browserStrip(page).getByRole('tab', { name: 'a', exact: true }).click()
  await expect(page.getByTestId('download-indicator')).toHaveCount(0)
  await page.evaluate(() => window.__browser.push({ downloads: [
    { id: 'bd_0000000000000001', name: 'report.pdf', state: 'progressing', received: 512 * 1024, total: 1024 * 1024 },
    { id: 'bd_0000000000000002', name: 'photo.png', state: 'completed', received: 2048, total: 2048 },
    { id: 'bd_0000000000000003', name: 'big.zip', state: 'failed', received: 10, total: 0 },
  ] }))
  // 표시는 첫 웹 pane 의 띠에 선다(D660)
  const trigger = page.getByTestId('browser-strip').getByRole('button', { name: 'Downloads, 1 in progress' })
  await expect(trigger).toBeVisible()
  await trigger.click()
  await expect.poll(async () => (await calls(page, 'overlay')).at(-1)).toEqual(['overlay', true])
  const list = page.getByRole('dialog', { name: 'Downloads' })
  await expect(list.getByTestId('download-row')).toHaveCount(3)
  await expect(list.getByTestId('download-row').nth(0)).toContainText('50% · 512 KB of 1.0 MB')
  await expect(list.getByTestId('download-row').nth(2)).toContainText('Failed')
  await list.getByRole('button', { name: 'Cancel report.pdf', exact: true }).click()
  await list.getByRole('button', { name: 'Show photo.png in folder', exact: true }).click()
  await list.getByRole('button', { name: 'Remove photo.png from the list', exact: true }).click()
  await expect.poll(() => calls(page, 'download')).toEqual([
    ['download', 'bd_0000000000000001', 'cancel'], ['download', 'bd_0000000000000002', 'show'], ['download', 'bd_0000000000000002', 'dismiss'],
  ])
  await expect(list.getByTestId('download-row')).toHaveCount(2)
  // 끝나지 않은 것 · 실패한 것은 폴더에서 보이지 않는다
  await expect(list.getByRole('button', { name: /^Show .* in folder$/ })).toHaveCount(0)
  await page.keyboard.press('Escape')
  await expect(list).toHaveCount(0)
  await expect.poll(async () => (await calls(page, 'overlay')).at(-1)).toEqual(['overlay', false])
})

test('Settings › Browser is desktop-only, saves Restore web tabs on start and clears only after confirmation', async ({ page }) => {
  const openSettings = async () => {
    await railItem(page, 'Settings').click()                        // 레일의 톱니 - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
    const pane = page.getByRole('dialog', { name: 'Settings', exact: true })
    await pane.getByTestId('settings-nav-browser').click()     // D670 - Settings › Browser 절
    return pane
  }
  await page.goto('/')
  let settings = await openSettings()
  await expect(settings).toHaveAttribute('data-section', 'browser')
  // 브라우저로 연 웹의 칸은 되살리기가 없고 지우기만 있다
  await expect(settings.getByTestId('browser-settings').getByRole('button', { name: 'Clear browsing data', exact: true })).toBeVisible()
  await expect(settings.getByRole('switch', { name: 'Restore web tabs on start' })).toHaveCount(0)
  await page.keyboard.press('Escape')

  await fakeBrowser(page, [row('a', { state: 'live' })])
  await page.goto('/')
  settings = await openSettings()
  const section = settings.getByTestId('browser-settings')
  const restore = section.getByRole('switch', { name: 'Restore web tabs on start' })   // 켜고 끄는 설정은 스위치 줄이다(D713 - 옛 체크 칸)
  await expect(restore).toBeChecked()
  await restore.click()
  await expect.poll(() => calls(page, 'settings')).toEqual([['settings', { restoreTabs: false }]])
  await expect(restore).not.toBeChecked()
  await section.getByRole('button', { name: 'Clear browsing data', exact: true }).click()
  await page.getByRole('dialog', { name: 'Clear browsing data?' }).getByRole('button', { name: 'Cancel', exact: true }).click()
  expect(await calls(page, 'clearData')).toEqual([])
  await section.getByRole('button', { name: 'Clear browsing data', exact: true }).click()
  await page.getByRole('dialog', { name: 'Clear browsing data?' }).getByRole('button', { name: 'Clear', exact: true }).click()
  await expect.poll(() => calls(page, 'clearData')).toEqual([['clearData']])
  await expect(section.getByRole('status')).toHaveText('Browsing data cleared')
  await page.keyboard.press('Escape')
  // 칸이 모두 닫혀 웹 pane 이 걷힌다 - Chat pane 하나가 남는다
  await expect(page.getByTestId('browser-strip')).toHaveCount(0)
  await expect(page.getByTestId('browser-pane')).toHaveCount(1)
})

test('a link the shell opened from a Nabla screen shows up as a selected web tab beside Chat', async ({ page }) => {
  await fakeBrowser(page, [row('a', { state: 'live' })])
  await page.goto('/')
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  await expect(chatRegion(page)).toBeHidden()
  await railItem(page, 'Settings').click()                          // 레일의 톱니 - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  await expect(page.getByRole('dialog', { name: 'Settings', exact: true })).toBeVisible()
  // 셸은 앱 화면의 target=_blank · window.open · 같은 창 링크를 시스템 브라우저가 아니라 웹 칸으로 연다(D193)
  await page.evaluate(() => window.__browser.reveal('bt_00000000000000aa', 'https://docs.example/install'))
  await expect(page.getByRole('dialog', { name: 'Settings', exact: true })).toHaveCount(0)
  await expect(chatRegion(page)).toBeVisible()
  await expect(railItem(page, 'Chat')).toHaveAttribute('aria-current', 'page')
  const opened = browserStrip(page).getByRole('tab', { name: 'docs.example', exact: true })
  await expect(opened).toHaveAttribute('aria-selected', 'true')
  await expect.poll(() => shown(page)).toEqual(['bt_00000000000000aa'])
  await expect(webAddress(page)).toHaveValue('https://docs.example/install')
})

test('the only way to the system browser is More › Open in system browser', async ({ page }) => {
  // 칸이 둘이어야 Split right · Split down 이 선다 - 웹 칸은 Chat pane 이 아니라 제 pane 에 함께 든다(D660)
  await fakeBrowser(page, [row('a', { state: 'live' }), row('b')])
  await page.goto('/')
  await browserStrip(page).getByRole('tab', { name: 'a', exact: true }).click()
  const toolbar = page.getByTestId('web-toolbar')
  await expect(toolbar.getByRole('button', { name: /Open in (system )?browser/ })).toHaveCount(0)
  await toolbar.getByRole('button', { name: 'More', exact: true }).click()
  await expect.poll(async () => (await calls(page, 'overlay')).at(-1)).toEqual(['overlay', true])
  await expect(page.getByRole('menu', { name: 'Web tab' }).getByRole('menuitem')).toHaveText(['Split right', 'Split down', 'Open in system browser'])
  await expect(page.getByRole('menuitem', { name: 'Split right' })).toBeFocused()
  const item = page.getByRole('menuitem', { name: 'Open in system browser' })
  await page.keyboard.press('End')
  await expect(item).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(item).toHaveCount(0)
  await expect.poll(async () => (await calls(page, 'overlay')).at(-1)).toEqual(['overlay', false])
  expect(await calls(page, 'openOutside')).toEqual([])
  await toolbar.getByRole('button', { name: 'More', exact: true }).click()
  await item.click()
  await expect.poll(() => calls(page, 'openOutside')).toEqual([['openOutside', 'a']])
})
