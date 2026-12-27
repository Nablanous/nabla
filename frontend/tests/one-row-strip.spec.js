// Chat 의 띠(D660 - app-frame AF4 · PRD §6.1 의 다음 판). Chat pane(Nabla 칸 하나만 드는 home pane)에는 띠가 없다 - 엔진을 담은 층(`role="region"` ·
// `Chat`)이 그 pane 의 맨 위부터 채우고, 그 위에 서던 탭 줄 `Chat tabs` · Nabla 칸 · `+` · `Move pane` · 초점 막대가 없다. 띠는 웹 pane 에만 서고 그 줄은
// 탭 목록 · `+` · 토스트 자리 · 내려받기 · 손잡이 · 닫기다. 토스트 자리와 내려받기 표시는 DOM 순서로 첫 웹 pane 의 띠에만 서고, 웹 pane 이 없으면 내려받기
// 표시는 창 아래 가운데에 떠서 목록을 위로 연다. 그 띠의 토스트는 줄 안에 서고 자리는 탭 목록이 내준다 - 칸 하나의 폭을 남기고도 줄에 다 들지 않으면(좁은 pane)
// Chat 쪽 빈자리에 뜨고, 띠 · 주소 줄 · 셸이 웹 뷰를 놓는 자리에는 닿지 않는다. 초점 막대는 웹 pane 의 띠 위에만 겹치고 띠의 높이를 바꾸지 않는다. 걷은 앞 · 뒤 자리(`strip-lead` ·
// `strip-trail`, AF3 · AF4)는 다시 서지 않는다(이어 붙던 기록 판 머리는 D654 에서 걷었다).
// 모델은 부르지 않는다: `/api/**` 는 chatFixture.js 의 가짜 서버가, 데스크톱 셸은 frame.js 의 가짜 브리지가 답한다.
import { test, expect } from '@playwright/test'
import { fixture } from './chatFixture.js'
import { chatPane, chatRegion, fakeShell, leaveRuntimeFocus, openWebTabFromPalette, railItem, shellCalls, shellRow } from './frame.js'

// 가짜 셸의 create 가 `bt_0000000000000001` 부터 새 칸 id 를 주므로 처음 칸은 다른 id 다
const WEB = 'bt_00000000000000a1'
const WEB_TITLE = 'Docs page'
const MORE = 'bt_00000000000000a2'
const MORE_TITLE = 'More docs'
const HOME = 'p_000000000001'
const OTHER = 'p_000000000002'
const THIRD = 'p_000000000003'

// 배치 심기 - 앱은 데스크톱 셸이 있을 때만 저장된 배치를 읽는다(fakeShell 과 같이 쓴다). 웹 칸은 셸의 칸 목록에도 있어야 남는다
const leaf = (id, tabs, active = tabs[0]) => ({ kind: 'pane', id, tabs, active })
const twoPanes = (first, second, focused = HOME) => ({ v: 1, root: { kind: 'split', id: 's_000000000001', dir: 'row', ratio: 0.5, first, second }, focused })
const HOME_LEFT = twoPanes(leaf(HOME, ['nabla']), leaf(OTHER, [WEB]))
const HOME_RIGHT = twoPanes(leaf(OTHER, [WEB]), leaf(HOME, ['nabla']))
// Chat | 웹 pane 둘(위 · 아래) - 띠가 둘이다
const STACKED = { v: 1, focused: HOME, root: { kind: 'split', id: 's_000000000001', dir: 'row', ratio: 0.5, first: leaf(HOME, ['nabla']),
  second: { kind: 'split', id: 's_000000000002', dir: 'column', ratio: 0.5, first: leaf(OTHER, [WEB]), second: leaf(THIRD, [MORE]) } } }
const ROWS = [shellRow(WEB, { title: WEB_TITLE })]
const seedLayout = (page, layout) => page.addInitScript((value) => {
  try { localStorage.setItem('nabla.browser.layout', JSON.stringify(value)) } catch { /* 막힌 저장소 */ }
}, layout)

// 셸이 없는 웹 꼴은 서버 엔진의 칸을 읽어 Chat 옆에 놓는다(D660 1) - 같은 mock 서버에 앞 파일의 칸이 남아 있어도 이 파일은 빈 엔진에서 시작한다
const EMPTY_ENGINE = { tabs: [], focused: null, prompts: [], dialogs: [], downloads: [], settings: null }
const noServerTabs = (page) => page.routeWebSocket(/\/api\/web-tabs\/stream$/, (ws) => {
  ws.onMessage((data) => { if (typeof data === 'string' && JSON.parse(data).op === 'hello') ws.send(JSON.stringify({ event: 'state', state: EMPTY_ENGINE })) })
})

async function boot(page, { layout = null, shell = true, rows = ROWS, ...opts } = {}) {
  await fixture(page, opts)
  if (layout) await seedLayout(page, layout)
  if (shell) await fakeShell(page, rows)
  else await noServerTabs(page)
  await page.goto('/')
  await expect(page.getByTestId('runtime-chat')).toBeVisible()                  // Nabla 칸은 엔진 칸이다(D654)
}

const strips = (page) => page.getByTestId('browser-strip')
const webPane = (page, name = 'Browser pane') => page.getByRole('group', { name, exact: true })
const webTab = (page, title = WEB_TITLE) => page.getByRole('tab', { name: title, exact: true })
// 줄 - 탭 목록의 부모다(띠의 첫 자식)
const rowOf = (locator) => locator.locator('xpath=..')
const stripRow = (strip) => rowOf(strip.getByRole('tablist'))
// 걷은 앞 · 뒤 자리 - 어느 띠에도 없어야 한다
const slots = (page) => page.locator('[data-testid="strip-lead"], [data-testid="strip-trail"]')
const box = async (locator) => { const b = await locator.boundingBox(); expect(b, 'element has no box').toBeTruthy(); return b }
const expectBox = (actual, expected) => { for (const key of ['x', 'y', 'width', 'height']) expect(actual[key], key).toBeCloseTo(expected[key], 1) }

// 줄의 직계 자식을 화면 순서대로 이름으로 - 탭 목록 · `+` · 토스트 자리 · 내려받기 · 손잡이 · 닫기. 이름이 없는 칸은 태그다
const kindsOf = (row) => row.evaluate((el) => [...el.children].map((c) => c.getAttribute('data-testid') || c.getAttribute('role')
  || c.getAttribute('aria-label') || c.querySelector(':scope > button[aria-label]')?.getAttribute('aria-label') || c.tagName.toLowerCase()))
// 띠마다 자리와 크기 - 초점이 옮겨도 이 값이 그대로여야 한다
const geometry = (page) => page.evaluate(() => [...document.querySelectorAll('[data-testid="browser-strip"]')].map((s) => {
  const b = s.getBoundingClientRect()
  return { x: b.x, y: b.y, width: b.width, height: b.height }
}))
const pushDownload = (page) => page.evaluate(() => window.__browser.push({ downloads: [
  { id: 'bd_0000000000000001', name: 'report.pdf', state: 'completed', received: 10, total: 10 },
] }))
// 팔레트의 Run notifications - 알림 권한이 막힌 브라우저에서 토스트 하나를 낸다(모델도 서버도 부르지 않는다). 토스트는 6초 뒤에 닫힌다
const BLOCKED = 'Notifications are blocked in this browser'
const blockNotifications = (page) => page.addInitScript(() => {
  window.Notification = class { static permission = 'denied'; static requestPermission() { return Promise.resolve('denied') } }
})
async function showToast(page) {
  await expect(page.locator('nav[aria-label="Main"]')).toBeVisible()
  await leaveRuntimeFocus(page)
  await page.keyboard.press('Control+k')
  await page.getByTestId('palette-input').fill('Run notifications')
  await page.getByTestId('palette-item').filter({ hasText: 'Run notifications' }).first().click()
  const toast = page.getByTestId('toast')
  await expect(toast).toHaveText(BLOCKED)
  await toast.evaluate((el) => Promise.all(el.getAnimations().map((motion) => motion.finished)))    // 들어오는 동안은 4px 아래에 있다(enter-fade)
  return toast
}
// 토스트의 글 - 다 보이는가(잘린 글은 scrollWidth 나 scrollHeight 가 더 크다)와 title
const toastText = (toast) => toast.locator('.notice-title > span')
  .evaluate((el) => ({ whole: el.scrollWidth <= el.clientWidth && el.scrollHeight <= el.clientHeight, title: el.title }))
// 띠의 Close pane 단추의 가로 자리를 그리는 프레임마다 적는다 - 토스트가 들어오는 사이 한 프레임이라도 줄이 넘쳐 단추가 밀리면 남는다
const sampleClose = (page) => page.evaluate(() => {
  const button = document.querySelector('[data-testid="browser-strip"] button[aria-label="Close pane"]')
  const seen = window.__closeAt = []
  const tick = () => { seen.push(Math.round(button.getBoundingClientRect().x)); if (window.__closeAt === seen) requestAnimationFrame(tick) }
  requestAnimationFrame(tick)
})
const closeSamples = (page) => page.evaluate(() => { const seen = window.__closeAt; window.__closeAt = null; return seen })
// 칸 셋 · 하나의 웹 pane - 제목이 길어 칸마다 가장 넓은 폭(max-w-52)이다
const LONG = [WEB, MORE, 'bt_00000000000000a3'].map((id, i) => shellRow(id, { title: `A page with a fairly long title ${i + 1}`, state: 'live' }))
const sideBySide = (ratio, tabs, chatFirst = true) => ({ v: 1, focused: HOME, root: { kind: 'split', id: 's_000000000001', dir: 'row', ratio,
  first: chatFirst ? leaf(HOME, ['nabla']) : leaf(OTHER, tabs), second: chatFirst ? leaf(OTHER, tabs) : leaf(HOME, ['nabla']) } })

// 왼쪽에서 오른쪽으로 겹치지 않고 늘어선다(0.5px 는 반 픽셀 반올림의 몫)
const expectLeftToRight = (boxes) => {
  for (let i = 1; i < boxes.length; i += 1) expect(boxes[i].x, `box ${i} starts before box ${i - 1} ends`).toBeGreaterThanOrEqual(boxes[i - 1].x + boxes[i - 1].width - 0.5)
}
// 탭 목록 안의 단추는 탭과 칸 닫기뿐이다
const strayButtons = (page) => page.getByRole('tablist').getByRole('button')
  .evaluateAll((els) => els.map((el) => el.getAttribute('aria-label')).filter((label) => !/^Close /.test(label)))

test.describe('the Chat pane has no strip', () => {
  test('a single pane draws no strip, no Nabla tab and no +, and the Chat region fills the pane from the top', async ({ page }) => {
    await boot(page, { shell: false })                                             // 브라우저로 연 웹 꼴 - 셸이 있어도 Chat pane 은 같다
    await expect(strips(page)).toHaveCount(0)
    await expect(page.getByRole('tablist')).toHaveCount(0)
    await expect(page.getByRole('tab', { name: 'Nabla', exact: true })).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'New tab', exact: true })).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Move pane' })).toHaveCount(0)
    await expect(page.getByTestId('pane-focus-bar')).toHaveCount(0)
    await expect(slots(page)).toHaveCount(0)
    // 층은 이름 붙은 구역이다 - 가리킬 Nabla 칸 단추가 없으므로 tabpanel 이 아니고, pane 틀은 이름 없는 자리다
    await expect(chatRegion(page)).toBeVisible()
    await expect(chatRegion(page).getByTestId('runtime-chat')).toBeVisible()
    await expect(page.locator('#browser-tab-nabla, #browser-panel-nabla, [aria-labelledby="browser-tab-nabla"]')).toHaveCount(0)
    await expect(chatPane(page)).not.toHaveAttribute('role', /.+/)
    await expect(chatPane(page)).not.toHaveAttribute('aria-label', /.+/)
    // pane 의 맨 위부터 채운다 - 층 · Nabla pane 몸통 · pane 틀의 사각형이 같다
    await expect.poll(async () => {
      const [layer, body, frame] = [await box(chatRegion(page)), await box(page.getByTestId('nabla-pane-body')), await box(chatPane(page))]
      return ['x', 'y', 'width', 'height'].every((k) => Math.abs(layer[k] - body[k]) <= 1 && Math.abs(layer[k] - frame[k]) <= 1)
    }).toBe(true)
    expect((await box(chatRegion(page))).y).toBeCloseTo((await box(page.getByTestId('browser-workspace'))).y, 0)
  })

  test('a restored web tab stands in a pane beside Chat, and only that pane has a strip', async ({ page }) => {
    await boot(page)
    await expect(strips(page)).toHaveCount(1)
    await expect(chatPane(page).getByTestId('browser-strip')).toHaveCount(0)
    await expect(webPane(page).getByTestId('browser-strip')).toHaveCount(1)
    await expect(page.getByRole('tablist', { name: 'Browser tabs', exact: true }).getByRole('tab')).toHaveText([WEB_TITLE])
    const [chat, web] = [await box(chatPane(page)), await box(webPane(page))]
    expect(web.x).toBeGreaterThanOrEqual(chat.x + chat.width - 1)
    // 줄의 순서 - 탭 목록 | `+` | 토스트 자리 | 손잡이 | 닫기. 토스트 자리는 이 띠(첫 웹 pane)의 것이다
    expect(await kindsOf(stripRow(strips(page)))).toEqual(['tablist', 'New tab', 'browser-toast-host', 'Move pane', 'Close pane'])
    await expect(slots(page)).toHaveCount(0)
    expect(await strayButtons(page)).toEqual([])
    // 웹 칸을 골라도 대화를 가리지 않는다 - 두 pane 이 나란히 보인다
    await webTab(page).click()
    await expect(webTab(page)).toHaveAttribute('aria-selected', 'true')
    await expect(page.getByTestId('runtime-chat')).toBeVisible()
    await expect(chatRegion(page)).toBeVisible()
  })
})

test.describe('the toast host and the download indicator', () => {
  test('with two web panes they stand on the first web pane strip only, and the next web pane takes them over', async ({ page }) => {
    await boot(page, { layout: STACKED, rows: [shellRow(WEB, { title: WEB_TITLE }), shellRow(MORE, { title: MORE_TITLE })] })
    await pushDownload(page)
    await expect(strips(page)).toHaveCount(2)
    const [first, second] = [webPane(page, 'Browser pane'), webPane(page, 'Browser pane 2')]
    expect(await kindsOf(stripRow(first.getByTestId('browser-strip')))).toEqual(['tablist', 'New tab', 'browser-toast-host', 'download-indicator', 'Move pane', 'Close pane'])
    expect(await kindsOf(stripRow(second.getByTestId('browser-strip')))).toEqual(['tablist', 'New tab', 'div', 'Move pane', 'Close pane'])
    await expect(page.getByTestId('browser-toast-host')).toHaveCount(1)
    await expect(page.getByTestId('download-indicator')).toHaveCount(1)
    // 화면에서도 같은 순서다
    const strip = first.getByTestId('browser-strip')
    expectLeftToRight([await box(strip.getByRole('tablist')), await box(strip.getByRole('button', { name: 'New tab', exact: true })),
      await box(page.getByTestId('download-indicator')), await box(strip.getByRole('button', { name: 'Move pane' })),
      await box(strip.getByRole('button', { name: 'Close pane' }))])
    expect(await strayButtons(page)).toEqual([])
    // 첫 웹 pane 을 닫으면 남은 웹 pane 이 첫 웹 pane 이 되어 두 자리를 이어받는다
    await first.getByRole('button', { name: 'Close pane' }).click()
    await expect(strips(page)).toHaveCount(1)
    await expect(webPane(page).getByRole('tab')).toHaveText([MORE_TITLE])
    expect(await kindsOf(stripRow(strips(page)))).toEqual(['tablist', 'New tab', 'browser-toast-host', 'download-indicator', 'Move pane', 'Close pane'])
  })

  test('with Chat on the right, the web pane on the left still holds them', async ({ page }) => {
    await boot(page, { layout: HOME_RIGHT })
    await pushDownload(page)
    expect(await kindsOf(stripRow(strips(page)))).toEqual(['tablist', 'New tab', 'browser-toast-host', 'download-indicator', 'Move pane', 'Close pane'])
    const [web, chat] = [await box(webPane(page)), await box(chatPane(page))]
    expect(chat.x).toBeGreaterThanOrEqual(web.x + web.width - 1)
    await expect(chatPane(page).getByTestId('browser-strip')).toHaveCount(0)
  })

  test('with no web pane the download indicator floats at the bottom centre and opens its list upward, until a web pane takes it back', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 800 })
    await boot(page, { rows: [] })
    await expect(strips(page)).toHaveCount(0)
    await expect(page.getByTestId('download-indicator')).toHaveCount(0)        // 내려받기가 없으면 그리지 않는다
    await pushDownload(page)
    const indicator = page.getByTestId('download-indicator')
    await expect(indicator).toBeVisible()
    await expect(indicator).toHaveCSS('position', 'fixed')
    await expect(page.getByTestId('browser-toast-host')).toHaveCount(0)
    // 창의 가로 가운데, 아래에서 20px - 토스트가 자리 없이 서는 곳이다
    const at = await box(indicator)
    expect(Math.abs(at.x + at.width / 2 - 640)).toBeLessThanOrEqual(1)
    expect(800 - (at.y + at.height)).toBeCloseTo(20, 0)
    await indicator.getByRole('button', { name: 'Downloads', exact: true }).click()
    const list = page.getByRole('dialog', { name: 'Downloads' })
    await expect(list.getByTestId('download-row')).toHaveCount(1)
    const shown = await box(list)
    expect(shown.y + shown.height).toBeLessThanOrEqual(at.y)                    // 목록은 위로 연다
    expect(shown.y).toBeGreaterThanOrEqual(0)
    await page.keyboard.press('Escape')
    await expect(list).toHaveCount(0)
    // ⌘K 의 New browser tab 으로 Chat 옆에 웹 pane 이 서면 그 띠가 받는다
    await openWebTabFromPalette(page)
    await expect(strips(page).getByTestId('download-indicator')).toBeVisible()
    await expect(page.getByTestId('download-indicator')).toHaveCount(1)
    await expect(page.getByTestId('download-indicator')).not.toHaveCSS('position', 'fixed')
    expect(await kindsOf(stripRow(strips(page)))).toEqual(['tablist', 'New tab', 'browser-toast-host', 'download-indicator', 'Move pane', 'Close pane'])
  })
})

test.describe('a toast in the first web pane strip', () => {
  test('in a 613px web pane with three tabs the toast stands whole in the row, and the tablist gives up the room and scrolls', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 800 })
    await blockNotifications(page)
    await boot(page, { layout: sideBySide(0.5, LONG.map((row) => row.id)), rows: LONG })
    const strip = strips(page)
    await expect(strip.getByRole('tab')).toHaveCount(3)
    const pane = await box(webPane(page))
    expect(pane.width).toBeGreaterThan(600)
    await sampleClose(page)
    const toast = await showToast(page)
    await expect(strip.getByTestId('browser-toast-host').getByTestId('toast')).toHaveCount(1)
    expect((await toastText(toast)).whole).toBe(true)
    expect(new Set(await closeSamples(page)).size).toBe(1)                          // 어느 프레임에서도 줄이 넘치지 않았다
    // 줄 안이다 - 띠의 위아래 안에 서고, 줄이 넘치지 않아 닫기 단추가 띠 안에 남는다
    const [line, card, close] = [await box(strip), await box(toast), await box(strip.getByRole('button', { name: 'Close pane' }))]
    expect(card.y).toBeGreaterThanOrEqual(line.y)
    expect(card.y + card.height).toBeLessThanOrEqual(line.y + line.height)
    expect(close.x + close.width).toBeLessThanOrEqual(line.x + line.width)
    expect(await kindsOf(stripRow(strip))).toEqual(['tablist', 'New tab', 'browser-toast-host', 'Move pane', 'Close pane'])
    // 자리를 내준 것은 탭 목록이다 - 칸 하나의 폭은 남기고 나머지는 가로로 흐른다
    const list = await strip.getByRole('tablist').evaluate((el) => ({ shown: el.clientWidth, needed: el.scrollWidth }))
    expect(list.shown).toBeGreaterThanOrEqual(96)
    expect(list.needed).toBeGreaterThan(list.shown)
  })

  test('beside a 240px Chat pane with two web panes the toast folds its text and stands in the Chat pane', async ({ page }) => {
    await page.setViewportSize({ width: 960, height: 600 })
    await blockNotifications(page)
    const layout = sideBySide(0.265, [WEB])
    layout.root.second = { kind: 'split', id: 's_000000000002', dir: 'row', ratio: 0.5, first: layout.root.second, second: leaf('p_000000000009', [MORE]) }
    await boot(page, { layout, rows: LONG.slice(0, 2) })
    await expect(strips(page)).toHaveCount(2)
    const [card, chat] = [await box(await showToast(page)), await box(chatRegion(page))]
    expect(chat.width).toBeLessThan(250)
    expect(card.x).toBeGreaterThanOrEqual(chat.x)
    expect(card.x + card.width).toBeLessThanOrEqual(chat.x + chat.width)
  })

  // 줄에 다 들지 않으면 주소 줄 · 웹 페이지가 아니라 Chat 쪽 빈자리에 뜬다 - 데스크톱의 가장 작은 창(960x600)을 반으로 나눈 판이 앞이다
  for (const [name, size, ratio, chatFirst, windowButtons = 0] of [
    ['half of the smallest desktop window', { width: 960, height: 600 }, 0.5, true],
    ['a 245px web pane', { width: 1280, height: 800 }, 0.8, true],
    ['a narrow web pane left of Chat', { width: 1280, height: 800 }, 0.2, false],
    ['a 613px web pane under the window buttons', { width: 1280, height: 800 }, 0.5, true, 138],
  ]) {
    test(`in ${name} the toast leaves the strip, the address bar and the page uncovered, and a wider window takes it back into the row`, async ({ page }) => {
      await page.setViewportSize(size)
      // 다시 재기는 그리기 전에 맞춘다 - 크기 관찰의 되돌림 경고나 React 의 그리는 중 flushSync 경고가 없어야 한다
      const warnings = []
      page.on('pageerror', (error) => warnings.push(String(error)))
      page.on('console', (message) => { if (/ResizeObserver|flushSync/.test(message.text())) warnings.push(message.text()) })
      await blockNotifications(page)
      await boot(page, { layout: sideBySide(ratio, [WEB], chatFirst), rows: [LONG[0]] })
      await page.addStyleTag({ content: `[data-testid="browser-strip"] > :first-child { padding-right: ${windowButtons}px }` })
      const strip = strips(page)
      const before = [await box(strip.getByRole('tablist')), await box(strip.getByRole('button', { name: 'Close pane' }))]
      await sampleClose(page)
      const toast = await showToast(page)
      await expect(strip.getByTestId('browser-toast-host').getByTestId('toast')).toHaveCount(1)  // 자리는 그대로 첫 웹 pane 의 띠다(D660)
      expect((await toastText(toast)).whole).toBe(true)
      expect(new Set(await closeSamples(page)).size).toBe(1)                          // 줄 안에 한 프레임도 서지 않고 바로 떴다
      const [card, pane, work] = [await box(toast), await box(webPane(page)), await box(page.getByTestId('browser-workspace'))]
      expect(card.x + card.width <= pane.x || card.x >= pane.x + pane.width).toBe(true)
      expect(card.x).toBeGreaterThanOrEqual(work.x)                                   // 레일 위로 넘지 않는다
      // 띠의 줄은 토스트에 자리를 내주지 않았다 - 탭과 닫기 단추가 제자리다
      expectBox(await box(strip.getByRole('tablist')), before[0])
      expectBox(await box(strip.getByRole('button', { name: 'Close pane' })), before[1])
      await page.setViewportSize({ width: 2800, height: 800 })
      await expect.poll(async () => {
        const [now, row] = [await toast.boundingBox(), await strip.boundingBox()]
        return Boolean(now && row) && now.y >= row.y && now.y + now.height <= row.y + row.height
      }).toBe(true)
      expect((await toastText(toast)).whole).toBe(true)
      expect(warnings.filter((text) => /ResizeObserver|flushSync/.test(text))).toEqual([])
    })
  }
})

test.describe('the web strip baseline', () => {
  test('a web strip is 44px tall at the top, and the Chat region starts at the top of the window with no strip over it', async ({ page }) => {
    await boot(page, { layout: HOME_LEFT })
    await expect(strips(page)).toHaveCount(1)
    const [geo] = await geometry(page)
    expect(geo.y).toBeCloseTo(0, 0)
    expect(geo.height).toBeCloseTo(44, 0)
    // Chat 의 첫 줄은 엔진 자기의 머리 줄이다 - 층이 창 맨 위부터 바닥까지다
    const layer = await box(chatRegion(page))
    expect(layer.y).toBeCloseTo(0, 0)
    expect(layer.height).toBeCloseTo(page.viewportSize().height, 0)
    await expect(page.getByTestId('chat-history-head')).toHaveCount(0)               // 이어 붙던 기록 판 머리는 D654 에서 걷었다
    // 웹 pane 의 주소 줄은 띠 바로 아래다 - 막대 자리 2px 가 없다
    const toolbar = await box(page.getByTestId('web-toolbar'))
    expect(toolbar.y).toBeCloseTo(44, 0)
    // 웹 뷰는 그 자리를 따른다 - 셸이 받은 마지막 자리가 그 칸의 web-pane 과 같다(±1px)
    await expect.poll(async () => {
      const sent = (await shellCalls(page, 'views')).at(-1)?.[1] ?? []
      const entry = sent.find((r) => r.id === WEB)
      const area = await page.locator(`#browser-panel-${WEB}`).getByTestId('web-pane').boundingBox()
      return !!entry && !!area && ['x', 'y', 'width', 'height'].every((k) => Math.abs(entry[k] - area[k]) <= 1)
    }).toBe(true)
  })

  test('the focus bar is drawn over a web strip while its pane has the focus, and focusing Chat clears it without moving any strip', async ({ page }) => {
    await boot(page, { layout: HOME_LEFT })
    const bar = page.getByTestId('pane-focus-bar')
    await expect(bar).toHaveCount(0)                                                 // 초점은 Chat pane 이다 - 그 pane 에는 띠도 막대도 없다
    const placed = await geometry(page)
    const toolbarTop = (await box(page.getByTestId('web-toolbar'))).y
    await webTab(page).click()
    await expect(strips(page).getByTestId('pane-focus-bar')).toHaveCount(1)
    // 막대는 띠 위에 겹친다 - 자리를 잡지 않는 2px 줄이고, 줄이 띠의 첫 자식으로 남는다
    await expect(bar).toHaveCSS('position', 'absolute')
    await expect(bar).toHaveCSS('height', '2px')
    await expect(bar).toHaveCSS('pointer-events', 'none')
    await expect(bar).toHaveAttribute('aria-hidden', 'true')
    const [strip, line] = [await box(strips(page)), await box(bar)]
    expectBox(line, { x: strip.x, y: strip.y, width: strip.width, height: 2 })
    expect(await strips(page).evaluate((el) => el.firstElementChild.contains(el.querySelector('[role="tablist"]'))
      && el.lastElementChild.getAttribute('data-testid') === 'pane-focus-bar' && el.children.length === 2)).toBe(true)
    expect(await geometry(page)).toEqual(placed)
    expect((await box(page.getByTestId('web-toolbar'))).y).toBe(toolbarTop)
    // 레일의 Chat 을 다시 누르면 Chat pane 이 초점을 받는다 - 막대가 걷히고 띠의 자리 · 크기는 그대로다
    await railItem(page, 'Chat').click()
    await expect(bar).toHaveCount(0)
    expect(await geometry(page)).toEqual(placed)
    await expect(chatRegion(page)).toBeVisible()
  })

  test('the web strip row starts with its tablist and the strip starts with that row, so a web tab is the first control', async ({ page }) => {
    await boot(page, { layout: HOME_LEFT })
    const list = strips(page).getByRole('tablist')
    expect(await list.evaluate((el) => el === el.parentElement.firstElementChild)).toBe(true)
    expect(await rowOf(list).evaluate((row) => row === row.parentElement.firstElementChild
      && row.parentElement.getAttribute('data-testid') === 'browser-strip')).toBe(true)
    expect(await stripRow(strips(page)).evaluate((row) => row.querySelector('button')?.getAttribute('aria-label'))).toBe(WEB_TITLE)
    await expect(slots(page)).toHaveCount(0)
  })
})

test.describe('web tabs in a narrow window', () => {
  test('at 639px a web tab keeps its title and its width, and no Nabla tab is drawn', async ({ page }) => {
    await page.setViewportSize({ width: 639, height: 800 })
    await boot(page)
    await expect(webTab(page)).toBeVisible()
    await expect(webTab(page).getByText(WEB_TITLE, { exact: true })).toBeVisible()
    await expect.poll(async () => (await box(rowOf(webTab(page)))).width).toBeGreaterThanOrEqual(96)
    await expect(page.getByRole('button', { name: `Close ${WEB_TITLE}`, exact: true })).toBeVisible()
    await expect(page.getByRole('tab', { name: 'Nabla', exact: true })).toHaveCount(0)
  })

  for (const width of [639, 1280]) {
    test(`keyboard focus on the first web tab draws the outline inside the tab, where the tablist cannot clip it (${width}px)`, async ({ page }) => {
      await page.setViewportSize({ width, height: 800 })
      await boot(page)
      await page.getByTestId('rail-chat').focus()
      for (let i = 0; i < 40; i += 1) {                                             // 레일의 Chat 에서 Tab 으로 웹 칸까지 - 키보드로 들어가야 :focus-visible 이 선다
        if (await webTab(page).evaluate((el) => el === document.activeElement)) break
        await page.keyboard.press('Tab')
      }
      await expect(webTab(page)).toBeFocused()
      // 첫 칸은 탭 목록의 왼쪽 끝이라 바깥 링(+2px)은 잘려 안 보인다 - 안쪽 -2px 의 파란 선이다
      const outline = await webTab(page).evaluate((el) => { const c = getComputedStyle(el); return { style: c.outlineStyle, width: c.outlineWidth, offset: c.outlineOffset } })
      expect(outline).toEqual({ style: 'solid', width: '2px', offset: '-2px' })
      const [tab, list] = [await box(webTab(page)), await box(page.getByRole('tablist', { name: 'Browser tabs', exact: true }))]
      expect(tab.x).toBeGreaterThanOrEqual(list.x)                                  // 선은 탭 안쪽이라 목록의 가장자리 안이다
      expect(tab.y).toBeGreaterThanOrEqual(list.y)
      expect(tab.y + tab.height).toBeLessThanOrEqual(list.y + list.height)
    })
  }
})
