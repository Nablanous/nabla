// BP1(D196): Chat 의 pane 배치 — ⌘K · `+` 로 여는 웹 칸, 분할선, 끌어 놓기, `views`(보이는 웹 칸의 자리), 초점, 배경 탭, 배치 저장, 웹 대체 동작.
// D660 부터 Chat pane(Nabla 칸)은 Nabla 하나만 들고 띠가 없다 - Chat 옆의 첫 웹 칸은 ⌘K 의 New browser tab 이 열고, Chat pane 을 겨누는 놓기는 Chat 옆 자리로 돈다.
// 셸 브리지는 addInitScript 의 가짜다(protocol: views · focused · opener · focusAddress(id) · reveal(id)). 바깥 사이트나 실제 셸에 접속하지 않는다.
// 앱이 StrictMode 라 효과가 두 번 돈다 — 호출 횟수를 세지 않고 `expect.poll` 로 "불렸다" 만 단언한다.
import { test, expect } from './nablaTest.js'
import { engineDraft, stubEngineChat } from './engineFixture.js'
import { fakeEngine } from './fake-engine.js'
import { chatPane, chatRegion, leaveRuntimeFocus, openWebTabFromPalette, railItem } from './frame.js'

const tid = (n) => `bt_${n.toString(16).padStart(16, '0')}`
const T1 = tid(1)
const T2 = tid(2)
const T3 = tid(3)
const ALPHA = tid(0xa1)
const BETA = tid(0xa2)
const CHILD1 = tid(0xc1)
const CHILD2 = tid(0xc2)
const CHILD3 = tid(0xc3)
const GHOST = tid(0xdead)

const row = (id, over = {}) => ({ id, url: '', title: '', state: 'restored', loading: false, canGoBack: false, canGoForward: false,
  secure: true, blocked: null, error: null, notice: null, opener: null, ...over })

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

// keep: 칸 목록을 sessionStorage 에 남겨 새로고침 뒤에도 셸이 같은 칸을 들고 있는 것처럼 한다(init script 가 다시 돈다)
async function fakeBrowser(page, rows = [], { keep = false } = {}) {
  await page.addInitScript(({ start, keepRows }) => {
    let tabs = start
    if (keepRows) {
      try {
        const kept = window.sessionStorage.getItem('fake.rows')
        if (kept) tabs = JSON.parse(kept)
      } catch { /* 첫 로드 */ }
    }
    const listeners = new Set()
    const focusListeners = new Set()
    const revealListeners = new Set()
    let sequence = 0
    for (const { id } of tabs) {
      const match = /^bt_0{8}([0-9a-f]{8})$/.exec(id)
      if (match) sequence = Math.max(sequence, parseInt(match[1], 16))
    }
    const make = (id, over = {}) => ({ id, url: '', title: '', state: 'empty', loading: false, canGoBack: false, canGoForward: false,
      secure: true, blocked: null, error: null, notice: null, opener: null, ...over })
    const browser = window.__browser = {
      calls: [], state: { tabs, focused: null, prompts: [], dialogs: [], downloads: [], settings: { restoreTabs: true } }, refuseClose: false,
      push(next) {
        this.state = { ...this.state, ...next }
        if (keepRows) { try { window.sessionStorage.setItem('fake.rows', JSON.stringify(this.state.tabs)) } catch { /* 저장소 없음 */ } }
        for (const fn of listeners) fn(this.state)
      },
      patch(id, over) { this.push({ tabs: this.state.tabs.map((webTab) => (webTab.id === id ? { ...webTab, ...over } : webTab)) }) },
      addRow(id, over) { this.push({ tabs: [...this.state.tabs, make(id, over)] }) },
      focusAddress(id) { for (const fn of focusListeners) fn(id) },
      reveal(id) { for (const fn of revealListeners) fn(id) },
    }
    const action = (name, fn) => async (...args) => { browser.calls.push([name, ...args]); return fn?.(...args) || { ok: true } }
    window.nabla = { desktop: { browser: {
      list: action('list', () => browser.state),
      onState: (fn) => { listeners.add(fn); return () => listeners.delete(fn) },
      onFocusAddress: (fn) => { focusListeners.add(fn); return () => focusListeners.delete(fn) },
      onReveal: (fn) => { revealListeners.add(fn); return () => revealListeners.delete(fn) },
      create: action('create', () => {
        sequence += 1
        const id = `bt_${sequence.toString(16).padStart(16, '0')}`
        browser.push({ tabs: [...browser.state.tabs, make(id)] })
        return { id }
      }),
      navigate: action('navigate', (id, text) => {
        if (text === 'app') return { error: 'app' }
        browser.patch(id, { url: 'https://example.com/', state: 'live', loading: false })
      }),
      close: action('close', (id) => {
        if (browser.refuseClose) return
        browser.push({ tabs: browser.state.tabs.filter((webTab) => webTab.id !== id) })
      }),
      move: action('move', (id, index) => {
        const rest = browser.state.tabs.filter((webTab) => webTab.id !== id)
        const moved = browser.state.tabs.find((webTab) => webTab.id === id)
        if (moved) rest.splice(index, 0, moved)
        browser.push({ tabs: rest })
      }),
      back: action('back'), forward: action('forward'), reload: action('reload'), stop: action('stop'),
      openOutside: action('openOutside'), views: action('views'), overlay: action('overlay'),
      permission: action('permission'), dialog: action('dialog'), download: action('download'), clearData: action('clearData'),
      settings: action('settings'),
    } } }
  }, { start: rows, keepRows: keep })
}

// ---- 도우미

const calls = (page, method) => page.evaluate((name) => window.__browser.calls.filter(([op]) => op === name), method)
const lastCall = async (page, method) => (await calls(page, method)).at(-1)
const lastViews = async (page) => (await lastCall(page, 'views'))?.[1] ?? null
const lastOverlay = async (page) => (await lastCall(page, 'overlay'))?.[1]
const pane = (page, name) => page.getByRole('group', { name, exact: true })
const tabs = (page, name) => page.getByRole('tablist', { name, exact: true })
const browserTabs = (page, n = 1) => tabs(page, n === 1 ? 'Browser tabs' : `Browser tabs ${n}`)
const live = (page, id, title) => page.evaluate(([tab, name]) => window.__browser.patch(tab, { state: 'live', title: name, url: `https://${name.toLowerCase()}.example/` }), [id, title])
const draftBox = (page) => engineDraft(page)                       // Chat 칸 런타임의 입력칸
const savedLayout = (page) => page.evaluate(() => window.localStorage.getItem('nabla.browser.layout'))
const dividers = (page) => page.getByRole('separator', { name: 'Resize panes' })
const vertical = (page) => page.locator('[role="separator"][aria-label="Resize panes"][aria-orientation="vertical"]')
const horizontal = (page) => page.locator('[role="separator"][aria-label="Resize panes"][aria-orientation="horizontal"]')
// Chat pane 에는 띠가 없다(D660) - 탭 줄 · `+` · 손잡이 · 닫기가 그 pane 에 하나도 없다
const expectBareChatPane = async (page) => {
  await expect(chatPane(page)).toHaveCount(1)
  await expect(chatPane(page).getByTestId('browser-strip')).toHaveCount(0)
  await expect(chatPane(page).getByRole('button')).toHaveCount(0)
  await expect(chatRegion(page)).toBeVisible()
}

// 웹 pane 의 `+` → New browser tab - 그 pane 에 칸을 더한다
async function newBrowserTab(from) {
  await from.getByRole('button', { name: 'New tab', exact: true }).click()
  await from.page().getByRole('menu', { name: 'New tab' }).getByRole('menuitem', { name: 'New browser tab' }).click()
}

async function moreItem(from, name) {
  await from.getByTestId('web-toolbar').getByRole('button', { name: 'More', exact: true }).click()
  await from.page().getByRole('menuitem', { name }).click()
}

const rectOf = (page, id) => page.locator(`#browser-panel-${id}`).getByTestId('web-pane').boundingBox()

// 마지막 views 가 정확히 ids 의 칸이고 각 자리가 그 칸의 web-pane 상자와 같다(±1px)
async function viewsMatch(page, ids) {
  const sent = await lastViews(page)
  if (!sent || sent.map((entry) => entry.id).sort().join() !== [...ids].sort().join()) return false
  for (const entry of sent) {
    const box = await rectOf(page, entry.id)
    if (!box || ['x', 'y', 'width', 'height'].some((key) => Math.abs(entry[key] - box[key]) > 1)) return false
  }
  return true
}

// 대화 층(이름 붙은 구역 `Chat`)이 Nabla pane 몸통의 자리에 겹쳐 있다
async function layerOverAnchor(page) {
  const layer = await chatRegion(page).boundingBox()
  const anchor = await page.getByTestId('nabla-pane-body').boundingBox()
  return Boolean(layer && anchor) && ['x', 'y', 'width', 'height'].every((key) => Math.abs(layer[key] - anchor[key]) <= 1)
}

const at = (box, fx, fy) => ({ x: box.x + box.width * fx, y: box.y + box.height * fy })

// HTML5 끌어 놓기 — Playwright 는 마우스 down · move · up 으로 Chromium 의 끌기를 흉내 낸다. hold 에서 끄는 도중의 상태를 본다
async function drag(page, source, to, hold) {
  const from = await source.boundingBox()
  const sx = from.x + from.width / 2
  const sy = from.y + from.height / 2
  await page.mouse.move(sx, sy)
  await page.mouse.down()
  await page.mouse.move(sx + 12, sy + 12, { steps: 4 })
  await page.mouse.move(to.x, to.y, { steps: 12 })
  if (hold) await hold()
  await page.mouse.up()
}

// 시작 배치: Chat | 웹 pane [One, Two] — 첫 칸은 ⌘K 로 Chat 옆에, 둘째 칸은 웹 pane 의 `+` 로 같은 pane 에 쌓는다. 둘 다 live 로 만들어 이름을 준다
async function twoTabs(page) {
  await fakeBrowser(page)
  await page.goto('/')
  await openWebTabFromPalette(page)
  await expect(browserTabs(page).getByRole('tab')).toHaveCount(1)
  await live(page, T1, 'One')
  await newBrowserTab(pane(page, 'Browser pane'))
  await expect(browserTabs(page).getByRole('tab')).toHaveCount(2)
  await live(page, T2, 'Two')
  await expect(browserTabs(page).getByRole('tab')).toHaveText(['One', 'Two'])
}

test.beforeEach(async ({ page }) => { await fakeApi(page) })

// ---- 1-2. 새 칸의 자리 - ⌘K 는 Chat 옆, 웹 pane 의 `+` 는 그 pane

test('New browser tab from the palette opens a pane to the right of Chat; the chat draft and layer survive', async ({ page }) => {
  await fakeBrowser(page)
  await page.goto('/')
  await expect(page.getByTestId('browser-pane')).toHaveCount(1)
  await expect(dividers(page)).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Move pane' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Close pane' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'New tab', exact: true })).toHaveCount(0)
  await expectBareChatPane(page)
  const draft = draftBox(page)
  await draft.fill('Keep this conversation draft')
  // 팔레트는 HTML 창이라 여는 동안 뷰를 덮고, 닫히면 걷는다
  await leaveRuntimeFocus(page)
  await page.keyboard.press('Control+k')
  await expect(page.getByTestId('palette')).toBeVisible()
  await expect.poll(() => lastOverlay(page)).toBe(true)
  await page.keyboard.press('Escape')
  await expect(page.getByTestId('palette')).toHaveCount(0)
  await expect.poll(() => lastOverlay(page)).toBe(false)
  expect(await calls(page, 'create')).toEqual([])
  await openWebTabFromPalette(page)
  await expect.poll(() => lastOverlay(page)).toBe(false)
  const web = pane(page, 'Browser pane')
  await expect(web).toBeVisible()
  await expect(page.getByTestId('browser-pane')).toHaveCount(2)
  // 새 칸은 비어 있어 그 pane 의 주소 칸이 초점을 받는다
  await expect(web.getByRole('textbox', { name: 'Web address' })).toBeFocused()
  await expect.poll(() => calls(page, 'create')).toContainEqual(['create', {}])
  const [chatBox, webBox] = [await chatPane(page).boundingBox(), await web.boundingBox()]
  expect(webBox.x).toBeGreaterThanOrEqual(chatBox.x + chatBox.width - 1)
  await expect(vertical(page)).toHaveCount(1)
  await expect(browserTabs(page).getByRole('tab')).toHaveText(['New browser tab'])
  await expect(browserTabs(page).getByRole('tab')).toHaveAttribute('aria-selected', 'true')
  await expect(web.getByRole('button', { name: 'Close pane' })).toBeVisible()
  await expectBareChatPane(page)
  // 대화는 다시 마운트되지 않는다 — 쓰던 글이 그대로고 층은 Nabla pane 몸통 위에 겹친다
  await expect(draft).toHaveValue('Keep this conversation draft')
  await expect(draft).toBeVisible()
  await expect.poll(() => layerOverAnchor(page)).toBe(true)
  // 셸이 live 로 밀면 그 칸이 views 에 오른다
  await live(page, T1, 'One')
  await expect.poll(() => viewsMatch(page, [T1])).toBe(true)
})

test('a second New browser tab from the palette joins the same pane beside Chat; the + of a web pane adds there', async ({ page }) => {
  await fakeBrowser(page)
  await page.goto('/')
  await openWebTabFromPalette(page)
  await expect(browserTabs(page).getByRole('tab')).toHaveCount(1)
  await live(page, T1, 'One')
  await openWebTabFromPalette(page)
  await expect(page.getByTestId('browser-pane')).toHaveCount(2)
  await expect(browserTabs(page).getByRole('tab')).toHaveText(['One', 'New browser tab'])
  await expect(browserTabs(page).getByRole('tab', { name: 'New browser tab' })).toHaveAttribute('aria-selected', 'true')
  await expect(browserTabs(page).getByRole('tab', { name: 'One', exact: true })).toHaveAttribute('aria-selected', 'false')
  await live(page, T2, 'Two')
  await newBrowserTab(pane(page, 'Browser pane'))
  await expect(page.getByTestId('browser-pane')).toHaveCount(2)
  await expect(browserTabs(page).getByRole('tab')).toHaveText(['One', 'Two', 'New browser tab'])
  await expect(browserTabs(page, 2)).toHaveCount(0)
  await expectBareChatPane(page)
  await expect.poll(async () => (await calls(page, 'create')).length).toBeGreaterThanOrEqual(3)
  await live(page, T3, 'Three')
  // 한 pane 에는 고른 칸 하나만 뷰가 된다
  await expect.poll(() => viewsMatch(page, [T3])).toBe(true)
})

// ---- 3. views

test('views lists exactly the visible web tabs with rects equal to their web-pane boxes; Split down shows two', async ({ page }) => {
  await twoTabs(page)
  await expect.poll(() => viewsMatch(page, [T2])).toBe(true)
  await browserTabs(page).getByRole('tab', { name: 'One', exact: true }).click()
  await expect.poll(() => viewsMatch(page, [T1])).toBe(true)
  // 칸이 하나뿐인 pane 에서는 쪼갤 수 없다 — 둘일 때만
  await moreItem(pane(page, 'Browser pane'), 'Split down')
  await expect(page.getByTestId('browser-pane')).toHaveCount(3)
  await expect(browserTabs(page, 2).getByRole('tab')).toHaveText(['One'])
  await expect(browserTabs(page).getByRole('tab')).toHaveText(['Two'])
  await expect(page.getByTestId('web-pane')).toHaveCount(2)
  await expect.poll(() => viewsMatch(page, [T1, T2])).toBe(true)
  expect((await lastViews(page)).length).toBe(2)
  const [upper, lower] = [await rectOf(page, T2), await rectOf(page, T1)]
  expect(upper.y).toBeLessThan(lower.y)
  expect(Math.abs(upper.x - lower.x)).toBeLessThanOrEqual(1)
})

test('Split right and Split down are disabled for a tab alone in its pane; Split right adds a pane beside it', async ({ page }) => {
  await fakeBrowser(page)
  await page.goto('/')
  await openWebTabFromPalette(page)
  await live(page, T1, 'One')
  const web = pane(page, 'Browser pane')
  await web.getByTestId('web-toolbar').getByRole('button', { name: 'More', exact: true }).click()
  await expect(page.getByRole('menuitem', { name: 'Split right' })).toBeDisabled()
  await expect(page.getByRole('menuitem', { name: 'Split down' })).toBeDisabled()
  await expect(page.getByRole('menuitem', { name: 'Open in system browser' })).toBeEnabled()
  await page.keyboard.press('Escape')
  await newBrowserTab(web)
  await live(page, T2, 'Two')
  await moreItem(web, 'Split right')
  await expect(page.getByTestId('browser-pane')).toHaveCount(3)
  const [first, second] = [await pane(page, 'Browser pane').boundingBox(), await pane(page, 'Browser pane 2').boundingBox()]
  expect(second.x).toBeGreaterThanOrEqual(first.x + first.width - 1)
  await expect(browserTabs(page).getByRole('tab')).toHaveText(['One'])
  await expect(browserTabs(page, 2).getByRole('tab')).toHaveText(['Two'])
  await expect.poll(() => viewsMatch(page, [T1, T2])).toBe(true)
})

// ---- 4. 분할선

test('the divider resizes with the keyboard; widths, the chat layer and the next views rect follow', async ({ page }) => {
  await fakeBrowser(page)
  await page.goto('/')
  const chat = chatPane(page)
  await openWebTabFromPalette(page)
  await live(page, T1, 'One')
  const web = pane(page, 'Browser pane')
  const divider = dividers(page)
  await expect(divider).toHaveAttribute('aria-orientation', 'vertical')
  await expect(divider).toHaveAttribute('aria-valuenow', '50')
  await expect.poll(() => viewsMatch(page, [T1])).toBe(true)
  const before = { chat: (await chat.boundingBox()).width, web: (await web.boundingBox()).width }
  await divider.press('ArrowRight')
  await expect(divider).toHaveAttribute('aria-valuenow', '55')
  await expect.poll(async () => (await chat.boundingBox()).width).toBeGreaterThan(before.chat + 20)
  await expect.poll(async () => (await web.boundingBox()).width).toBeLessThan(before.web - 20)
  await expect.poll(() => viewsMatch(page, [T1])).toBe(true)
  await expect.poll(() => layerOverAnchor(page)).toBe(true)
  const widths = { chat: (await chat.boundingBox()).width, web: (await web.boundingBox()).width }
  expect((await rectOf(page, T1)).width).toBeLessThan(before.web)
  await divider.press('ArrowLeft')
  await divider.press('ArrowLeft')
  await expect(divider).toHaveAttribute('aria-valuenow', '45')
  await expect.poll(async () => (await chat.boundingBox()).width).toBeLessThan(widths.chat - 20)
  // Home · End 는 두 쪽의 최소 너비(240px)를 지키는 한계까지만 간다
  await divider.press('Home')
  const low = Number(await divider.getAttribute('aria-valuenow'))
  expect(low).toBeGreaterThanOrEqual(10)
  expect(low).toBeLessThan(45)
  await expect.poll(async () => (await chat.boundingBox()).width).toBeGreaterThanOrEqual(239)
  await divider.press('End')
  const high = Number(await divider.getAttribute('aria-valuenow'))
  expect(high).toBeGreaterThan(55)
  expect(high).toBeLessThanOrEqual(90)
  await expect.poll(async () => (await web.boundingBox()).width).toBeGreaterThanOrEqual(239)
  await divider.dblclick()
  await expect(divider).toHaveAttribute('aria-valuenow', '50')
  await expect.poll(() => viewsMatch(page, [T1])).toBe(true)
  // 배치는 id 와 비율만 남는다(주소 · 제목은 셸의 것)
  await expect.poll(() => savedLayout(page)).toContain('"dir":"row"')
  const saved = await savedLayout(page)
  expect(JSON.parse(saved).root.ratio).toBeCloseTo(0.5, 2)
  expect(saved).not.toContain('example')
  expect(saved).not.toContain('One')
})

test('a column divider uses Up and Down; dragging a divider hides the views until the pointer is released', async ({ page }) => {
  await twoTabs(page)
  // 고른 칸(Two)이 아래 새 pane 으로 쪼개져 나간다 — 위 pane 에는 One 이 남는다
  await moreItem(pane(page, 'Browser pane'), 'Split down')
  await expect(page.getByTestId('web-pane')).toHaveCount(2)
  const bar = horizontal(page)
  await expect(bar).toHaveCount(1)
  await expect(bar).toHaveAttribute('aria-valuenow', '50')
  await expect.poll(() => viewsMatch(page, [T1, T2])).toBe(true)
  const upperHeight = (await rectOf(page, T1)).height
  const lowerHeight = (await rectOf(page, T2)).height
  await bar.press('ArrowDown')
  await expect(bar).toHaveAttribute('aria-valuenow', '55')
  await expect.poll(async () => (await rectOf(page, T1)).height).toBeGreaterThan(upperHeight)
  await expect.poll(async () => (await rectOf(page, T2)).height).toBeLessThan(lowerHeight)
  await expect.poll(() => viewsMatch(page, [T1, T2])).toBe(true)
  await bar.press('ArrowUp')
  await bar.press('ArrowUp')
  await expect(bar).toHaveAttribute('aria-valuenow', '45')
  // 포인터로 끄는 동안 뷰를 덮고 놓으면 걷는다 — 새 비율은 놓을 때 저장된다
  const box = await vertical(page).boundingBox()
  const start = { x: box.x + box.width / 2, y: box.y + box.height / 2 }
  await page.mouse.move(start.x, start.y)
  await page.mouse.down()
  await page.mouse.move(start.x + 60, start.y, { steps: 6 })
  await expect.poll(() => lastOverlay(page)).toBe(true)
  await page.mouse.up()
  await expect.poll(() => lastOverlay(page)).toBe(false)
  await expect.poll(() => viewsMatch(page, [T1, T2])).toBe(true)
  await expect.poll(async () => Number(await vertical(page).getAttribute('aria-valuenow'))).toBeGreaterThan(50)
})

test('a divider drag whose split goes away mid-drag still uncovers the pages', async ({ page }) => {
  await fakeBrowser(page)
  await page.goto('/')
  await openWebTabFromPalette(page)
  await live(page, T1, 'One')
  await expect(vertical(page)).toHaveCount(1)
  await expect.poll(() => lastOverlay(page)).toBe(false)
  const box = await vertical(page).boundingBox()
  const start = { x: box.x + box.width / 2, y: box.y + box.height / 2 }
  await page.mouse.move(start.x, start.y)
  await page.mouse.down()
  await page.mouse.move(start.x - 40, start.y, { steps: 4 })
  await expect.poll(() => lastOverlay(page)).toBe(true)
  // 셸이 그 칸을 거뒀다(페이지가 스스로 닫혔다 · 무너졌다) — 분할이 접혀 잡고 있던 손잡이가 사라진다
  await page.evaluate(() => window.__browser.push({ tabs: [] }))
  await expect(dividers(page)).toHaveCount(0)
  await expect.poll(() => lastOverlay(page)).toBe(false)
  await page.mouse.move(start.x - 80, start.y, { steps: 2 })
  await page.mouse.up()
  // 다음 칸은 덮이지 않은 채 보인다
  await openWebTabFromPalette(page)
  await live(page, T2, 'Two')
  await expect.poll(() => viewsMatch(page, [T2])).toBe(true)
  await expect.poll(() => lastOverlay(page)).toBe(false)
  await expect(pane(page, 'Browser pane').getByTestId('web-pane')).not.toContainText('Two')
})

// ---- 5. 끌어 놓기

test('dragging a tab to a pane edge splits it out, to a pane centre merges it, and the views are covered meanwhile', async ({ page }) => {
  await twoTabs(page)
  const draft = draftBox(page)
  await draft.fill('Draft across drags')
  const nabla = await page.getByTestId('nabla-pane-body').boundingBox()
  // One 을 Nabla pane 의 오른쪽 가장자리로 — 그 pane 이 둘로 쪼개지고 One 이 새 pane 이 된다(Nabla 는 제 pane 에 혼자 남는다)
  await drag(page, browserTabs(page).getByRole('tab', { name: 'One', exact: true }), at(nabla, 0.95, 0.5), async () => {
    await expect.poll(() => lastOverlay(page)).toBe(true)
    await expect(page.getByTestId('pane-drop-indicator')).toHaveAttribute('data-zone', 'right')
  })
  await expect(page.getByTestId('browser-pane')).toHaveCount(3)
  await expect.poll(() => lastOverlay(page)).toBe(false)
  await expect(page.getByTestId('pane-drop-indicator')).toHaveCount(0)
  await expect(browserTabs(page).getByRole('tab')).toHaveText(['One'])
  await expect(browserTabs(page, 2).getByRole('tab')).toHaveText(['Two'])
  const boxes = [await chatPane(page).boundingBox(), await pane(page, 'Browser pane').boundingBox(), await pane(page, 'Browser pane 2').boundingBox()]
  expect(boxes[1].x).toBeGreaterThanOrEqual(boxes[0].x + boxes[0].width - 1)
  expect(boxes[2].x).toBeGreaterThanOrEqual(boxes[1].x + boxes[1].width - 1)
  await expectBareChatPane(page)
  await expect.poll(() => viewsMatch(page, [T1, T2])).toBe(true)
  await expect(draft).toHaveValue('Draft across drags')
  await expect.poll(() => layerOverAnchor(page)).toBe(true)
  // One 을 둘째 웹 pane 의 가운데로 — 합쳐져 pane 이 하나 줄고 One 이 Two 뒤에 붙어 고른 칸이 된다
  const target = await page.locator(`#browser-panel-${T2}`).boundingBox()
  await drag(page, browserTabs(page).getByRole('tab', { name: 'One', exact: true }), at(target, 0.5, 0.55), async () => {
    await expect(page.getByTestId('pane-drop-indicator')).toHaveAttribute('data-zone', 'center')
    await expect.poll(() => lastOverlay(page)).toBe(true)
  })
  await expect(page.getByTestId('browser-pane')).toHaveCount(2)
  await expect(browserTabs(page).getByRole('tab')).toHaveText(['Two', 'One'])
  await expect(browserTabs(page).getByRole('tab', { name: 'One', exact: true })).toHaveAttribute('aria-selected', 'true')
  await expect(browserTabs(page, 2)).toHaveCount(0)
  await expect.poll(() => lastOverlay(page)).toBe(false)
  await expect.poll(() => viewsMatch(page, [T1])).toBe(true)
  await expect(draft).toHaveValue('Draft across drags')
  // 셸의 칸 순서도 화면과 같다 — 옮길 때마다 move 로 알린다
  await expect.poll(() => calls(page, 'move')).not.toEqual([])
})

test('dropping a tab on a strip reorders it and shows the insertion marker meanwhile', async ({ page }) => {
  await twoTabs(page)
  const one = await browserTabs(page).getByRole('tab', { name: 'One', exact: true }).boundingBox()
  await drag(page, browserTabs(page).getByRole('tab', { name: 'Two', exact: true }), at(one, 0.15, 0.5), async () => {
    await expect(page.getByTestId('strip-drop-marker')).toBeVisible()
    await expect.poll(() => lastOverlay(page)).toBe(true)
  })
  await expect(browserTabs(page).getByRole('tab')).toHaveText(['Two', 'One'])
  await expect.poll(() => calls(page, 'move')).toContainEqual(['move', T2, 0])
  await expect(page.getByTestId('strip-drop-marker')).toHaveCount(0)
  await expect.poll(() => lastOverlay(page)).toBe(false)
  // 키보드로도 옮긴다 — Ctrl+Shift+PageDown 은 한 칸 오른쪽
  await browserTabs(page).getByRole('tab', { name: 'Two', exact: true }).press('Control+Shift+PageDown')
  await expect(browserTabs(page).getByRole('tab')).toHaveText(['One', 'Two'])
})

test('the Move pane grip moves a whole web pane beside Chat, and a pane dropped on the Chat centre goes back beside it', async ({ page }) => {
  await fakeBrowser(page)
  await page.goto('/')
  const draft = draftBox(page)
  await draft.fill('Draft while panes move')
  await openWebTabFromPalette(page)
  await live(page, T1, 'One')
  // 손잡이는 웹 pane 에만 있다 - Chat pane 은 띠가 없어 끌 수 없다
  await expect(page.getByRole('button', { name: 'Move pane' })).toHaveCount(1)
  const nabla = await page.getByTestId('nabla-pane-body').boundingBox()
  await drag(page, pane(page, 'Browser pane').getByRole('button', { name: 'Move pane' }), at(nabla, 0.05, 0.5), async () => {
    await expect(page.getByTestId('pane-drop-indicator')).toHaveAttribute('data-zone', 'left')
    await expect.poll(() => lastOverlay(page)).toBe(true)
  })
  await expect.poll(async () => (await pane(page, 'Browser pane').boundingBox()).x).toBeLessThan((await chatPane(page).boundingBox()).x)
  await expect.poll(() => lastOverlay(page)).toBe(false)
  await expect.poll(() => viewsMatch(page, [T1])).toBe(true)
  await expect.poll(() => layerOverAnchor(page)).toBe(true)
  await expect(draft).toHaveValue('Draft while panes move')
  await expect(draft).toBeVisible()
  // 가운데에 놓아도 Chat pane 에 합쳐지지 않는다 - 그 pane 이 통째로 Chat 오른쪽으로 간다(표시는 오른쪽 반, D660)
  const moved = await page.getByTestId('nabla-pane-body').boundingBox()
  await drag(page, pane(page, 'Browser pane').getByRole('button', { name: 'Move pane' }), at(moved, 0.5, 0.5), async () => {
    await expect(page.getByTestId('pane-drop-indicator')).toHaveAttribute('data-zone', 'right')
  })
  await expect.poll(async () => (await pane(page, 'Browser pane').boundingBox()).x).toBeGreaterThan((await chatPane(page).boundingBox()).x)
  await expect(page.getByTestId('browser-pane')).toHaveCount(2)
  await expect(browserTabs(page).getByRole('tab')).toHaveText(['One'])
  await expectBareChatPane(page)
  await expect.poll(() => viewsMatch(page, [T1])).toBe(true)
  await expect.poll(() => layerOverAnchor(page)).toBe(true)
  await expect(draft).toHaveValue('Draft while panes move')
})

// ---- 6. pane 닫기

test('Close pane closes its tabs, collapses to one pane and keeps the chat draft', async ({ page }) => {
  await twoTabs(page)
  const draft = draftBox(page)
  await draft.fill('Draft survives the close')
  await pane(page, 'Browser pane').getByRole('button', { name: 'Close pane' }).click()
  await expect.poll(() => calls(page, 'close')).toEqual(expect.arrayContaining([['close', T1], ['close', T2]]))
  await expect(page.getByTestId('browser-pane')).toHaveCount(1)
  await expect(dividers(page)).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Move pane' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Close pane' })).toHaveCount(0)
  await expect(page.getByTestId('browser-strip')).toHaveCount(0)
  await expectBareChatPane(page)
  await expect(draft).toHaveValue('Draft survives the close')
  await expect(draft).toBeVisible()
  await expect.poll(() => layerOverAnchor(page)).toBe(true)
  await expect.poll(async () => (await chatPane(page).boundingBox()).width).toBeGreaterThan(900)
  await expect.poll(async () => (await lastViews(page))).toEqual([])
})

test('closing the last tab of a pane removes the pane; closing a tab of a busy pane keeps it', async ({ page }) => {
  await twoTabs(page)
  await page.getByRole('button', { name: 'Close Two', exact: true }).click()
  await expect(browserTabs(page).getByRole('tab')).toHaveText(['One'])
  await expect(browserTabs(page).getByRole('tab', { name: 'One', exact: true })).toHaveAttribute('aria-selected', 'true')
  await expect.poll(() => viewsMatch(page, [T1])).toBe(true)
  await browserTabs(page).getByRole('tab', { name: 'One', exact: true }).click({ button: 'middle' })
  await expect(page.getByTestId('browser-pane')).toHaveCount(1)
  await expect(page.getByTestId('web-pane')).toHaveCount(0)
})

// ---- 7. 초점 - 막대는 웹 pane 의 띠에만 선다. Chat pane 이 초점이면 막대가 없다(D660)

test('the focus bar marks a focused web pane; a pushed focused tab brings it back, and a click into the chat or the Chat item takes it away', async ({ page }) => {
  await fakeBrowser(page)
  await page.goto('/')
  const bar = page.getByTestId('pane-focus-bar')
  await expect(bar).toHaveCount(0)
  await openWebTabFromPalette(page)
  await live(page, T1, 'One')
  const web = pane(page, 'Browser pane')
  await expect(web.getByTestId('pane-focus-bar')).toHaveCount(1)
  await expect(bar).toHaveCount(1)
  // Chat 칸의 런타임을 누르면 Chat pane 이 초점 pane 이 된다
  await draftBox(page).click()
  await expect(bar).toHaveCount(0)
  await page.evaluate((id) => window.__browser.push({ focused: id }), T1)
  await expect(web.getByTestId('pane-focus-bar')).toHaveCount(1)
  // 앱 문서로 돌아오는 null 은 초점을 지우지 않는다
  await page.evaluate(() => window.__browser.push({ focused: null }))
  await expect(web.getByTestId('pane-focus-bar')).toHaveCount(1)
  // 레일의 Chat 다시 누르기도 Chat pane 을 초점 pane 으로 한다(D660)
  await railItem(page, 'Chat').click()
  await expect(bar).toHaveCount(0)
  await page.evaluate((id) => window.__browser.push({ focused: id }), T1)
  await expect(web.getByTestId('pane-focus-bar')).toHaveCount(1)
  await expect(bar).toHaveCount(1)
})

// ---- 7b. 페이지의 대화상자는 사람이 쓰는 pane 의 것만 키를 가져간다(리뷰 P1 — 쓰던 글이 다른 사이트의 prompt 로 가면 안 된다)

const DIALOG_A = 'bg_00000000000000a1'
const DIALOG_B = 'bg_00000000000000a2'
const DIALOG_C = 'bg_00000000000000a3'
const DIALOG_D = 'bg_00000000000000a4'
const dialogOf = (id, tab, over = {}) => ({ id, tab, host: 'one.example', page: 'one.example', type: 'prompt', message: 'Password?',
  defaultText: '', blockable: false, ...over })
const pushDialogs = (page, rows) => page.evaluate((list) => window.__browser.push({ dialogs: list }), rows)

test('a dialog from the page beside the chat shows its band but leaves the keyboard in the chat; once used, its pane takes it', async ({ page }) => {
  await fakeBrowser(page)
  await page.goto('/')
  await openWebTabFromPalette(page)
  await live(page, T1, 'One')
  const web = pane(page, 'Browser pane')
  const draft = draftBox(page)
  await draft.click()
  await draft.fill('my secret')
  await expect(page.getByTestId('pane-focus-bar')).toHaveCount(0)                 // 초점은 Chat pane 이다
  await pushDialogs(page, [dialogOf(DIALOG_A, T1)])
  const box = web.getByTestId('page-dialog')
  await expect(box).toBeVisible()
  const answer = box.getByRole('textbox', { name: 'Answer to one.example says' })
  await expect(draft).toBeFocused()
  await page.keyboard.type(' words')
  await expect(draft).toHaveValue('my secret words')
  await expect(answer).toHaveValue('')
  await expect(page.getByTestId('pane-focus-bar')).toHaveCount(0)
  expect(await calls(page, 'dialog')).toEqual([])
  // 사람이 띠를 눌러 답한다
  await answer.click()
  await expect(web.getByTestId('pane-focus-bar')).toHaveCount(1)
  await answer.fill('pw')
  await answer.press('Enter')
  await expect.poll(() => calls(page, 'dialog')).toEqual([['dialog', DIALOG_A, { ok: true, text: 'pw', block: false }]])
  await pushDialogs(page, [])
  await expect(box).toHaveCount(0)
  // 키가 그 페이지에 있으면(셸의 focused) 그 pane 의 띠가 키를 받는다 — 페이지는 답을 기다리며 멈춰 있다
  await draft.click()
  await page.evaluate((id) => window.__browser.push({ focused: id }), T1)
  await expect(web.getByTestId('pane-focus-bar')).toHaveCount(1)
  await pushDialogs(page, [dialogOf(DIALOG_B, T1, { type: 'alert', message: 'Saved' })])
  await expect(box.getByRole('button', { name: 'OK', exact: true })).toBeFocused()
})

test('with two web panes, a dialog from the pane you are not using leaves your typing where it is', async ({ page }) => {
  await twoTabs(page)
  // Two 가 오른쪽 새 pane 으로 — 왼쪽 Browser pane 에 One, 오른쪽 Browser pane 2 에 Two
  await moreItem(pane(page, 'Browser pane'), 'Split right')
  const left = pane(page, 'Browser pane')
  const right = pane(page, 'Browser pane 2')
  await expect(left.getByRole('tab', { name: 'One', exact: true })).toHaveAttribute('aria-selected', 'true')
  await expect(right.getByRole('tab', { name: 'Two', exact: true })).toHaveAttribute('aria-selected', 'true')
  // 오른쪽 pane 의 주소 칸에 쓰는 중 — 왼쪽 페이지의 confirm 이 와도 글은 그 칸으로 계속 간다
  const address = right.getByRole('textbox', { name: 'Web address' })
  await address.click()
  await page.keyboard.type('typing here')
  await pushDialogs(page, [dialogOf(DIALOG_C, T1, { type: 'confirm', message: 'Leave?' })])
  const band = left.getByTestId('page-dialog')
  await expect(band).toBeVisible()
  await expect(address).toBeFocused()
  await page.keyboard.type(' still')
  await expect(address).toHaveValue('typing here still')
  await expect(right.getByTestId('pane-focus-bar')).toHaveCount(1)
  await expect(left.getByTestId('pane-focus-bar')).toHaveCount(0)
  // 키가 오른쪽 페이지에 있다(셸의 focused) — 왼쪽의 새 띠는 단추에 포커스를 두지 않고 초점도 옮기지 않는다
  await pushDialogs(page, [])
  await page.evaluate((id) => window.__browser.push({ focused: id }), T2)
  await pushDialogs(page, [dialogOf(DIALOG_D, T1, { type: 'alert', message: 'Hi' })])
  await expect(band).toBeVisible()
  await expect(band.getByRole('button', { name: 'OK', exact: true })).not.toBeFocused()
  await expect(right.getByTestId('pane-focus-bar')).toHaveCount(1)
  expect(await calls(page, 'dialog')).toEqual([])
})

// ---- 8-9. 셸이 만든 칸

test('a background page tab lands right after its opener unselected; a foreground one is selected', async ({ page }) => {
  await twoTabs(page)
  await browserTabs(page).getByRole('tab', { name: 'One', exact: true }).click()
  await expect(browserTabs(page).getByRole('tab', { name: 'One', exact: true })).toHaveAttribute('aria-selected', 'true')
  await page.evaluate(([id, opener]) => window.__browser.addRow(id, { opener, state: 'live', title: 'Child one', url: 'https://child1.example/' }), [CHILD1, T1])
  await expect(browserTabs(page).getByRole('tab')).toHaveText(['One', 'Child one', 'Two'])
  await expect(browserTabs(page).getByRole('tab', { name: 'Child one', exact: true })).toHaveAttribute('aria-selected', 'false')
  await expect(browserTabs(page).getByRole('tab', { name: 'One', exact: true })).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByTestId('browser-pane')).toHaveCount(2)
  // 셸이 앞으로 보이라고 한 칸(Ctrl+클릭이 아닌 링크 · window.open)은 고른 칸이 된다
  await page.evaluate(([id, opener]) => {
    window.__browser.addRow(id, { opener, state: 'live', title: 'Child two', url: 'https://child2.example/' })
    window.__browser.reveal(id)
  }, [CHILD2, T2])
  await expect(browserTabs(page).getByRole('tab')).toHaveText(['One', 'Child one', 'Two', 'Child two'])
  await expect(browserTabs(page).getByRole('tab', { name: 'Child two', exact: true })).toHaveAttribute('aria-selected', 'true')
  await expect(browserTabs(page).getByRole('tab', { name: 'One', exact: true })).toHaveAttribute('aria-selected', 'false')
  await expect.poll(() => viewsMatch(page, [CHILD2])).toBe(true)
})

test('Ctrl+T: a new empty tab with an opener, revealed and address-focused, focuses its own pane address box', async ({ page }) => {
  await twoTabs(page)
  await draftBox(page).click()
  await page.evaluate(([id, opener]) => {
    window.__browser.addRow(id, { opener, state: 'empty' })
    window.__browser.reveal(id)
    window.__browser.focusAddress(id)
  }, [CHILD3, T2])
  const web = pane(page, 'Browser pane')
  await expect(browserTabs(page).getByRole('tab')).toHaveText(['One', 'Two', 'New browser tab'])
  await expect(browserTabs(page).getByRole('tab', { name: 'New browser tab', exact: true })).toHaveAttribute('aria-selected', 'true')
  await expect(web.getByRole('textbox', { name: 'Web address' })).toBeFocused()
  await expect(web.getByText('Enter a web address', { exact: true })).toBeVisible()
})

test('focusAddress(id) focuses the address box of the pane that shows that tab, even with two web panes', async ({ page }) => {
  await twoTabs(page)
  // 고른 칸(Two)이 아래 새 pane 으로 쪼개져 나간다 — 위 pane 에는 One 이 남는다
  await moreItem(pane(page, 'Browser pane'), 'Split down')
  await expect(page.getByTestId('web-toolbar')).toHaveCount(2)
  const upper = pane(page, 'Browser pane').getByRole('textbox', { name: 'Web address' })
  const lower = pane(page, 'Browser pane 2').getByRole('textbox', { name: 'Web address' })
  await draftBox(page).click()
  await expect(upper).toHaveValue('https://one.example/')
  await expect(lower).toHaveValue('https://two.example/')
  await page.evaluate((id) => window.__browser.focusAddress(id), T2)
  await expect(lower).toBeFocused()
  await draftBox(page).click()
  await expect(lower).not.toBeFocused()
  await page.evaluate((id) => window.__browser.focusAddress(id), T1)
  await expect(upper).toBeFocused()
  await expect(lower).not.toBeFocused()
})

// ---- 10. 배치 저장

test('the layout persists across a reload, only ids and ratios are saved, and Chat stays bare on start', async ({ page }) => {
  await fakeBrowser(page, [], { keep: true })
  await page.goto('/')
  await openWebTabFromPalette(page)
  await live(page, T1, 'One')
  await newBrowserTab(pane(page, 'Browser pane'))
  await live(page, T2, 'Two')
  await moreItem(pane(page, 'Browser pane'), 'Split down')
  await expect(page.getByTestId('browser-pane')).toHaveCount(3)
  await expect.poll(() => savedLayout(page)).toContain('"dir":"column"')
  const saved = await savedLayout(page)
  for (const word of ['example', 'One', 'Two', 'http']) expect(saved).not.toContain(word)
  await page.reload()
  await expect(page.getByTestId('browser-pane')).toHaveCount(3)
  await expect(vertical(page)).toHaveCount(1)
  await expect(horizontal(page)).toHaveCount(1)
  await expectBareChatPane(page)
  await expect(browserTabs(page).getByRole('tab')).toHaveText(['One'])
  await expect(browserTabs(page, 2).getByRole('tab')).toHaveText(['Two'])
  await expect(browserTabs(page).getByRole('tab', { name: 'One', exact: true })).toHaveAttribute('aria-selected', 'true')
  await expect(browserTabs(page, 2).getByRole('tab', { name: 'Two', exact: true })).toHaveAttribute('aria-selected', 'true')
  await expect.poll(() => viewsMatch(page, [T1, T2])).toBe(true)
  await expect(draftBox(page)).toBeVisible()
})

test('a saved layout with an unknown tab id reconciles away; shell tabs it does not know land beside Chat, unselected', async ({ page }) => {
  const saved = { v: 1, root: { kind: 'split', id: 's_000000000001', dir: 'row', ratio: 0.4,
    first: { kind: 'pane', id: 'p_000000000001', tabs: ['nabla'], active: 'nabla' },
    second: { kind: 'split', id: 's_000000000002', dir: 'column', ratio: 0.5,
      first: { kind: 'pane', id: 'p_000000000002', tabs: [ALPHA], active: ALPHA },
      second: { kind: 'pane', id: 'p_000000000003', tabs: [GHOST], active: GHOST } } }, focused: 'p_000000000003' }
  await page.addInitScript((value) => { window.localStorage.setItem('nabla.browser.layout', JSON.stringify(value)) }, saved)
  await fakeBrowser(page, [row(ALPHA, { title: 'Alpha', url: 'https://alpha.example/' }), row(BETA, { title: 'Beta', url: 'https://beta.example/' })])
  await page.goto('/')
  await expect(page.getByTestId('browser-pane')).toHaveCount(2)
  await expect(dividers(page)).toHaveCount(1)
  await expect(dividers(page)).toHaveAttribute('aria-valuenow', '40')
  await expect(browserTabs(page).getByRole('tab')).toHaveText(['Alpha', 'Beta'])
  await expect(browserTabs(page).getByRole('tab', { name: 'Alpha', exact: true })).toHaveAttribute('aria-selected', 'true')
  await expect(browserTabs(page).getByRole('tab', { name: 'Beta', exact: true })).toHaveAttribute('aria-selected', 'false')
  await expectBareChatPane(page)
  await expect(page.locator(`#browser-tab-${GHOST}`)).toHaveCount(0)
  await expect.poll(() => viewsMatch(page, [ALPHA])).toBe(true)
  await expect.poll(async () => (await savedLayout(page)) ?? '').not.toContain(GHOST)
})

test('a saved layout from before D660 with web tabs in the Nabla pane moves them beside Chat on start', async ({ page }) => {
  const saved = { v: 1, root: { kind: 'pane', id: 'p_000000000001', tabs: ['nabla', ALPHA, BETA], active: BETA }, focused: 'p_000000000001' }
  await page.addInitScript((value) => { window.localStorage.setItem('nabla.browser.layout', JSON.stringify(value)) }, saved)
  await fakeBrowser(page, [row(ALPHA, { title: 'Alpha', url: 'https://alpha.example/' }), row(BETA, { title: 'Beta', url: 'https://beta.example/' })])
  await page.goto('/')
  await expect(page.getByTestId('browser-pane')).toHaveCount(2)
  await expectBareChatPane(page)
  await expect(browserTabs(page).getByRole('tab')).toHaveText(['Alpha', 'Beta'])
  const [chatBox, webBox] = [await chatPane(page).boundingBox(), await pane(page, 'Browser pane').boundingBox()]
  expect(webBox.x).toBeGreaterThanOrEqual(chatBox.x + chatBox.width - 1)
  // 다음 저장본은 새 꼴이다 - Nabla pane 에는 Nabla 하나
  await expect.poll(async () => JSON.parse((await savedLayout(page)) || '{}').root?.first?.tabs).toEqual(['nabla'])
})

test('a broken saved layout falls back to the Chat pane with every shell tab beside it', async ({ page }) => {
  await page.addInitScript(() => { window.localStorage.setItem('nabla.browser.layout', '{"v":1,"root":{"kind":"pane","id":"oops"}}') })
  await fakeBrowser(page, [row(ALPHA, { title: 'Alpha', url: 'https://alpha.example/' })])
  await page.goto('/')
  await expect(page.getByTestId('browser-pane')).toHaveCount(2)
  await expectBareChatPane(page)
  await expect(browserTabs(page).getByRole('tab')).toHaveText(['Alpha'])
  // 초점은 Chat pane 에 남는다 - 앱은 Chat 으로 시작한다
  await expect(page.getByTestId('pane-focus-bar')).toHaveCount(0)
})

// ---- 11. 웹 모드

test('web mode: the palette opens a pane on the right, an address never opens a window, More opens exactly one popup', async ({ page, context }) => {
  await fakeEngine(page)
  await page.route('https://example.com/**', (route) => route.fulfill({ body: 'Example' }))
  const opened = []
  context.on('page', (popup) => { opened.push(popup) })
  await page.goto('/')
  const draft = draftBox(page)
  await draft.fill('Keep this conversation draft')
  await openWebTabFromPalette(page)
  const web = pane(page, 'Browser pane')
  await expect(web).toBeVisible()
  await expect(page.getByTestId('browser-pane')).toHaveCount(2)
  const [chatBox, webBox] = [await chatPane(page).boundingBox(), await web.boundingBox()]
  expect(webBox.x).toBeGreaterThanOrEqual(chatBox.x + chatBox.width - 1)
  const address = web.getByRole('textbox', { name: 'Web address' })
  await expect(address).toBeFocused()
  await address.fill('search words')
  await address.press('Enter')
  await expect(page.getByRole('alert')).toHaveText('Enter a web address')
  await address.fill('javascript:alert(1)')
  await address.press('Enter')
  await expect(page.getByRole('alert')).toHaveText('Only web addresses open here')
  await address.fill('example.com/path')
  await address.press('Enter')
  await expect(page.getByRole('alert')).toHaveCount(0)
  await expect(page.getByTestId('page-canvas')).toBeVisible()
  await expect(browserTabs(page).getByRole('tab', { name: 'example.com', exact: true })).toBeVisible()
  expect(opened).toHaveLength(0)
  const popup = context.waitForEvent('page')
  await web.getByTestId('web-toolbar').getByRole('button', { name: 'More', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Open in system browser' }).click()
  const outside = await popup
  await expect(outside).toHaveURL('https://example.com/path')
  await expect.poll(() => outside.evaluate(() => window.opener)).toBeNull()
  expect(opened).toHaveLength(1)
  await expect(draft).toHaveValue('Keep this conversation draft')
  // 배치는 저장하지 않는다 - 칸은 서버의 엔진에 있고(`chat-browser-web-mode.spec.js`) 새로고침이면 그 칸들로 다시 놓는다
  await page.waitForTimeout(500)
  expect(await savedLayout(page)).toBeNull()
})

test('web mode: the second New browser tab joins the pane, Split down works and the pane closes with Close pane', async ({ page }) => {
  await fakeEngine(page)
  await page.goto('/')
  await openWebTabFromPalette(page)
  const web = pane(page, 'Browser pane')
  const first = web.getByRole('textbox', { name: 'Web address' })
  await first.fill('example.com/one')
  await first.press('Enter')
  await expect(browserTabs(page).getByRole('tab', { name: 'example.com', exact: true })).toBeVisible()
  await newBrowserTab(web)
  await expect(browserTabs(page).getByRole('tab')).toHaveCount(2)
  await expect(page.getByTestId('browser-pane')).toHaveCount(2)
  await moreItem(web, 'Split down')
  await expect(page.getByTestId('browser-pane')).toHaveCount(3)
  await expect(horizontal(page)).toHaveCount(1)
  await pane(page, 'Browser pane 2').getByRole('button', { name: 'Close pane' }).click()
  await expect(page.getByTestId('browser-pane')).toHaveCount(2)
  await web.getByRole('button', { name: 'Close pane' }).click()
  await expect(page.getByTestId('browser-pane')).toHaveCount(1)
  await expectBareChatPane(page)
  // 웹 칸은 iframe 이 아니고, Chat 칸에도 틀이 없다(D685 M3)
  await expect(page.locator('iframe, webview')).toHaveCount(0)
})

// ---- 12. 다른 사이드바 탭

test('another sidebar tab sends views([]); returning to Chat sends the rows again', async ({ page }) => {
  await twoTabs(page)
  await moreItem(pane(page, 'Browser pane'), 'Split down')
  await expect.poll(() => viewsMatch(page, [T1, T2])).toBe(true)
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  await expect.poll(() => lastViews(page)).toEqual([])
  await expect(chatRegion(page)).toBeHidden()
  await page.getByRole('button', { name: /^Chat\b/ }).first().click()
  await expect.poll(() => viewsMatch(page, [T1, T2])).toBe(true)
  await expectBareChatPane(page)
})

// ---- 13. 칸 조작의 나머지

test('arrow keys, Home and End move between the tabs of one pane only', async ({ page }) => {
  await twoTabs(page)
  const web = browserTabs(page)
  const one = web.getByRole('tab', { name: 'One', exact: true })
  const two = web.getByRole('tab', { name: 'Two', exact: true })
  await expect(two).toHaveAttribute('tabindex', '0')
  await expect(one).toHaveAttribute('tabindex', '-1')
  await two.focus()
  await two.press('Home')
  await expect(one).toBeFocused()
  await expect(one).toHaveAttribute('aria-selected', 'true')
  await expect(one).toHaveAttribute('tabindex', '0')
  await expect.poll(() => viewsMatch(page, [T1])).toBe(true)
  await one.press('ArrowLeft')
  await expect(two).toBeFocused()
  await expect(two).toHaveAttribute('aria-selected', 'true')
  await two.press('ArrowRight')
  await expect(one).toBeFocused()
  await one.press('End')
  await expect(two).toBeFocused()
  // 줄은 그 pane 의 것 하나뿐이다 - Chat pane 에는 줄이 없다
  await expect(page.getByRole('tablist')).toHaveCount(1)
  await expectBareChatPane(page)
})

test('the + menu of a web pane closes on Escape with focus back on + and on an outside click, without opening anything', async ({ page }) => {
  await fakeBrowser(page)
  await page.goto('/')
  await openWebTabFromPalette(page)
  await live(page, T1, 'One')
  await expect.poll(async () => (await calls(page, 'create')).length).toBe(1)
  const plus = pane(page, 'Browser pane').getByRole('button', { name: 'New tab', exact: true })
  const menu = page.getByRole('menu', { name: 'New tab' })
  await plus.click()
  await expect(menu).toBeVisible()
  await expect(plus).toHaveAttribute('aria-expanded', 'true')
  await expect(menu.getByRole('menuitem', { name: 'New browser tab' })).toBeFocused()
  await expect.poll(() => lastOverlay(page)).toBe(true)
  await page.keyboard.press('Escape')
  await expect(menu).toHaveCount(0)
  await expect(plus).toBeFocused()
  await expect.poll(() => lastOverlay(page)).toBe(false)
  await plus.click()
  await expect(menu).toBeVisible()
  await draftBox(page).click()
  await expect(menu).toHaveCount(0)
  await expect.poll(() => lastOverlay(page)).toBe(false)
  expect((await calls(page, 'create')).length).toBe(1)
  await expect(page.getByTestId('browser-pane')).toHaveCount(2)
  await expect(browserTabs(page).getByRole('tab')).toHaveText(['One'])
})

test('a blocked-popup notice offers Open, which opens a new tab right after the tab that raised it', async ({ page }) => {
  await twoTabs(page)
  await browserTabs(page).getByRole('tab', { name: 'One', exact: true }).click()
  await page.evaluate((id) => window.__browser.patch(id, { notice: { kind: 'popup', url: 'https://popup.example/' } }), T1)
  const web = pane(page, 'Browser pane')
  await expect(web.getByText('A popup was blocked')).toBeVisible()
  await web.getByRole('button', { name: 'Open', exact: true }).click()
  await expect.poll(() => calls(page, 'create')).toContainEqual(['create', { text: 'https://popup.example/' }])
  await expect(browserTabs(page).getByRole('tab')).toHaveText(['One', 'New browser tab', 'Two'])
  await expect(browserTabs(page).getByRole('tab', { name: 'New browser tab', exact: true })).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByTestId('browser-pane')).toHaveCount(2)
})

test('a tab dropped on the Chat pane centre lands in the pane beside Chat, and the chat never hides', async ({ page }) => {
  await twoTabs(page)
  // 고른 칸(Two)이 아래 새 pane 으로 - 위 pane(Chat 바로 오른쪽)에 One, 아래 pane 에 Two
  await moreItem(pane(page, 'Browser pane'), 'Split down')
  await expect(page.getByTestId('browser-pane')).toHaveCount(3)
  const draft = draftBox(page)
  await draft.fill('Draft beside the pages')
  const nabla = await page.getByTestId('nabla-pane-body').boundingBox()
  // 가운데에 놓으면 Chat pane 에 들지 않는다 - 놓을 자리 표시는 Chat 오른쪽 반이다(D660)
  await drag(page, browserTabs(page, 2).getByRole('tab', { name: 'Two', exact: true }), at(nabla, 0.5, 0.5), async () => {
    await expect(page.getByTestId('pane-drop-indicator')).toHaveAttribute('data-zone', 'right')
  })
  await expect(page.getByTestId('browser-pane')).toHaveCount(2)
  await expect(browserTabs(page).getByRole('tab')).toHaveText(['One', 'Two'])
  await expect(browserTabs(page).getByRole('tab', { name: 'Two', exact: true })).toHaveAttribute('aria-selected', 'true')
  await expect(browserTabs(page, 2)).toHaveCount(0)
  await expectBareChatPane(page)
  await expect(draft).toBeVisible()
  await expect(draft).toHaveValue('Draft beside the pages')
  await expect.poll(() => layerOverAnchor(page)).toBe(true)
  await expect.poll(() => viewsMatch(page, [T2])).toBe(true)
})

test('closing a tab waits for the shell, then selects the right neighbour, then the left one', async ({ page }) => {
  await twoTabs(page)
  await newBrowserTab(pane(page, 'Browser pane'))
  await live(page, T3, 'Three')
  const list = browserTabs(page).getByRole('tab')
  const [one, two, three] = ['One', 'Two', 'Three'].map((name) => browserTabs(page).getByRole('tab', { name, exact: true }))
  await expect(list).toHaveText(['One', 'Two', 'Three'])
  await two.click()
  await page.evaluate(() => { window.__browser.refuseClose = true })
  await page.getByRole('button', { name: 'Close Two', exact: true }).click()
  await expect.poll(() => calls(page, 'close')).toContainEqual(['close', T2])
  await expect(list).toHaveText(['One', 'Two', 'Three'])
  await expect(two).toHaveAttribute('aria-selected', 'true')
  await page.evaluate(() => { window.__browser.refuseClose = false })
  await page.getByRole('button', { name: 'Close Two', exact: true }).click()
  await expect(list).toHaveText(['One', 'Three'])
  await expect(three).toHaveAttribute('aria-selected', 'true')
  await three.click({ button: 'middle' })
  await expect(list).toHaveText(['One'])
  await expect(one).toHaveAttribute('aria-selected', 'true')
  await expect.poll(() => viewsMatch(page, [T1])).toBe(true)
})

test('a reveal that arrives before its row is applied once the shell pushes the row', async ({ page }) => {
  await twoTabs(page)
  await page.evaluate((id) => window.__browser.reveal(id), CHILD1)
  await page.evaluate(([id, opener]) => window.__browser.addRow(id, { opener, state: 'live', title: 'Late child', url: 'https://late.example/' }), [CHILD1, T1])
  await expect(browserTabs(page).getByRole('tab')).toHaveText(['One', 'Late child', 'Two'])
  await expect(browserTabs(page).getByRole('tab', { name: 'Late child', exact: true })).toHaveAttribute('aria-selected', 'true')
  await expect.poll(() => viewsMatch(page, [CHILD1])).toBe(true)
})

test('views and the chat layer follow a window resize', async ({ page }) => {
  await twoTabs(page)
  await expect.poll(() => viewsMatch(page, [T2])).toBe(true)
  const before = Math.round((await rectOf(page, T2)).width)
  await page.setViewportSize({ width: 1000, height: 640 })
  await expect.poll(async () => Math.round((await rectOf(page, T2)).width)).not.toBe(before)
  await expect.poll(() => viewsMatch(page, [T2])).toBe(true)
  await expect.poll(() => layerOverAnchor(page)).toBe(true)
})
