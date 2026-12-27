// 셸이 없는 웹의 웹 칸(D554) - 서버가 띄운 진짜 Chromium 의 페이지를 칸에 그리고, 입력을 돌려보낸다. 이 파일은 격리 mock 인스턴스의 진짜 엔진으로 돈다.
// 페이지를 보는 눈은 시험 사이트의 서버다. 서버가 받은 요청과, 페이지가 제목으로 내보낸 값(칸 이름에 뜬다)으로 잰다 — 캔버스의 픽셀을 읽지 않는다.
// 이 PC 에 Chrome · Edge 가 없으면 건너뛴다.
import http from 'node:http'
import fs from 'node:fs'
import { test, expect } from '@playwright/test'
import { chatRegion, openWebTabFromPalette } from './frame.js'

const INSTALLED = ['C:/Program Files/Google/Chrome/Application/chrome.exe', 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  '/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/chromium-browser', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome']
test.skip(!INSTALLED.some((file) => fs.existsSync(file)), 'needs Chrome or Edge on this PC')

const LINK = 'position:fixed;left:20px;top:20px;width:260px;height:60px;display:block;background:#def'
const BOX = 'position:fixed;left:20px;top:100px;width:260px;height:40px'
const BUTTON = 'position:fixed;left:20px;top:160px;width:260px;height:40px'
const NEXT = 'position:fixed;left:20px;top:220px;width:260px;height:40px;display:block;background:#fed'
const CENTRE = { link: { x: 150, y: 50 }, box: { x: 150, y: 120 }, button: { x: 150, y: 180 }, next: { x: 150, y: 240 } }

function pageHtml(name, appPort) {
  return `<!doctype html><html><head><meta charset="utf-8"><title>${name}</title></head><body style="margin:0;height:3000px">
<a id="link" style="${LINK}" href="/two">to two</a>
<input id="box" style="${BOX}" oninput="document.title = 'typed:' + this.value">
<button id="button" style="${BUTTON}" onclick="${name === 'dialog' ? "alert('hello from the page')" : "window.open('/two')"}">action</button>
<a id="next" style="${NEXT}" href="http://127.0.0.1:${appPort}/">to the app</a>
<iframe title="app" src="http://localhost:${appPort}/" style="position:fixed;left:20px;top:280px;width:100px;height:40px"></iframe>
</body></html>`
}

test.describe.configure({ mode: 'serial' })

let site
let hits
let origin
let appPort

test.beforeAll(async ({ baseURL }) => {
  appPort = Number(new URL(baseURL).port)
  hits = []
  site = http.createServer((request, response) => {
    const { pathname } = new URL(request.url, 'http://site')
    hits.push({ path: pathname, referer: request.headers.referer || '', agent: request.headers['user-agent'] || '' })
    if (pathname === '/favicon.ico') { response.writeHead(404); response.end(); return }
    // 틀에 넣기를 거절하는 사이트 - iframe 판에서는 칸 안에 거절 화면만 섰다
    response.writeHead(200, { 'content-type': 'text/html; charset=utf-8', 'x-frame-options': 'DENY', 'content-security-policy': "frame-ancestors 'none'" })
    response.end(pageHtml(pathname === '/' ? 'home' : pathname.slice(1), appPort))
  })
  await new Promise((resolve) => { site.listen(0, '127.0.0.1', resolve) })
  origin = `http://127.0.0.1:${site.address().port}`
})

test.afterAll(async () => {
  site.closeAllConnections()
  await new Promise((resolve) => { site.close(resolve) })
})

const address = (page, nth = 0) => page.getByRole('textbox', { name: 'Web address' }).nth(nth)
const control = (page, name) => page.getByTestId('web-toolbar').first().getByRole('button', { name, exact: true })
const canvas = (page, nth = 0) => page.getByTestId('page-canvas').nth(nth)
const strip = (page) => page.getByRole('tablist', { name: 'Browser tabs', exact: true })
const framesDrawn = (page, nth = 0) => canvas(page, nth).evaluate((el) => Number(el.dataset.frames || 0))

// ⌘K 의 New browser tab 은 Chat 옆 pane 에 칸을 연다(D660 - Chat pane 에는 `+` 가 없다). 둘째 칸도 같은 pane 이다
async function openTab(page, url) {
  await openWebTabFromPalette(page)
  await expect(address(page)).toHaveValue('')      // 새 칸은 서버를 다녀온다 - 앞 칸의 주소 칸에 치지 않게 빈 칸이 뜨기를 기다린다
  await address(page).fill(url)
  await address(page).press('Enter')
  await expect(address(page)).toHaveValue(url)
  await expect.poll(() => framesDrawn(page).catch(() => 0), { timeout: 20_000 }).toBeGreaterThan(0)
}

async function clickPage(page, spot, nth = 0) {
  const box = await canvas(page, nth).boundingBox()
  await page.mouse.click(box.x + spot.x, box.y + spot.y)
}

// 칸은 서버의 엔진에 있어 시험 사이에 남는다 - 앞 시험의 칸을 닫고 시작한다. 칸 줄은 연결이 선 뒤에 오므로 잠깐 기다린다
async function closeAll(page) {
  await page.goto('/')
  await expect(chatRegion(page)).toBeVisible()
  await page.waitForTimeout(800)
  const close = page.getByRole('button', { name: /^Close / })
  for (let left = await close.count(); left > 0; left = await close.count()) {
    await close.first().click()
    await expect.poll(() => close.count()).toBeLessThan(left)      // 닫기는 서버를 다녀온다 - 답을 기다리지 않으면 같은 단추를 또 누르다 사라진 단추를 기다린다
  }
}

test.beforeEach(async ({ page }) => { hits.length = 0; await closeAll(page) })
// 칸은 서버의 엔진에 남고 웹 꼴은 그 칸을 부를 때마다 Chat 옆 pane 에 다시 놓는다(D660 1) - 이 파일의 마지막 칸이 뒤 파일의 화면에 띠를 세우지 않게 끝에서도 닫는다
test.afterAll(async ({ browser, baseURL }) => {
  const page = await browser.newPage({ baseURL })
  try { await closeAll(page) } finally { await page.close() }
})

test('a site that refuses to be framed opens in the pane as a real page, drawn on a canvas', async ({ page }) => {
  await page.goto('/')
  await openTab(page, `${origin}/`)
  await expect(strip(page).getByRole('tab', { name: 'home', exact: true })).toBeVisible()
  // 웹 칸은 iframe 이 아니고, Chat 칸에도 틀이 없다(D685 M3)
  await expect(page.locator('iframe, webview')).toHaveCount(0)
  const box = await canvas(page).boundingBox()
  const pane = await page.getByTestId('web-pane').boundingBox()
  expect([box.x, box.y, box.width, box.height]).toEqual([pane.x, pane.y, pane.width, pane.height])
  // 사이트가 보는 것은 평범한 브라우저다 - 헤드리스 표지가 없다
  const visit = hits.find((hit) => hit.path === '/')
  expect(visit.agent).not.toContain('Headless')
  await expect(control(page, 'Open in new browser tab')).toHaveCount(0)
})

test('a click in the picture follows the link, and the address, Back, Forward and Reload follow the real page', async ({ page }) => {
  await page.goto('/')
  await openTab(page, `${origin}/`)
  await expect(control(page, 'Back')).toBeDisabled()
  await clickPage(page, CENTRE.link)
  await expect(address(page)).toHaveValue(`${origin}/two`)
  await expect(strip(page).getByRole('tab', { name: 'two', exact: true })).toBeVisible()
  await expect(control(page, 'Back')).toBeEnabled()
  await expect(control(page, 'Forward')).toBeDisabled()
  await control(page, 'Back').click()
  await expect(address(page)).toHaveValue(`${origin}/`)
  await expect(control(page, 'Forward')).toBeEnabled()
  await control(page, 'Forward').click()
  await expect(address(page)).toHaveValue(`${origin}/two`)
  const before = hits.filter((hit) => hit.path === '/two').length
  await control(page, 'Reload').click()
  await expect.poll(() => hits.filter((hit) => hit.path === '/two').length).toBe(before + 1)
  // 앱 문서는 움직이지 않는다
  expect(new URL(page.url()).pathname).toBe('/')
})

test('keys, Korean text and a paste reach the page', async ({ page }) => {
  await page.goto('/')
  await openTab(page, `${origin}/`)
  await clickPage(page, CENTRE.box)
  await page.keyboard.type('abc')
  await expect(strip(page).getByRole('tab', { name: 'typed:abc', exact: true })).toBeVisible()
  await page.keyboard.press('Backspace')
  await expect(strip(page).getByRole('tab', { name: 'typed:ab', exact: true })).toBeVisible()
  // IME 는 브라우저가 내는 조합 사건으로 흉내 낸다 - 조합 중인 글이 페이지에 보이고, 끝난 글이 그 자리를 대신한다
  const client = await page.context().newCDPSession(page)
  await client.send('Input.imeSetComposition', { text: 'ㅎ', selectionStart: 1, selectionEnd: 1 })
  await expect(strip(page).getByRole('tab', { name: 'typed:abㅎ', exact: true })).toBeVisible()
  await client.send('Input.imeSetComposition', { text: '한', selectionStart: 1, selectionEnd: 1 })
  await client.send('Input.insertText', { text: '한' })
  await expect(strip(page).getByRole('tab', { name: 'typed:ab한', exact: true })).toBeVisible()
  await page.getByTestId('page-keys').evaluate((field) => {
    const data = new DataTransfer()
    data.setData('text', '글')
    field.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }))
  })
  await expect(strip(page).getByRole('tab', { name: 'typed:ab한글', exact: true })).toBeVisible()
})

test('a double click selects a word, so the next key replaces it', async ({ page }) => {
  await page.goto('/')
  await openTab(page, `${origin}/`)
  await clickPage(page, CENTRE.box)
  await page.keyboard.type('word')
  await expect(page.getByRole('tab', { name: 'typed:word', exact: true })).toBeVisible()
  const box = await canvas(page).boundingBox()
  await page.mouse.dblclick(box.x + 30, box.y + CENTRE.box.y)
  await page.keyboard.type('x')
  await expect(page.getByRole('tab', { name: 'typed:x', exact: true })).toBeVisible()
})

test('Ctrl+L goes to the address field and a key in the page does not reach the app', async ({ page }) => {
  await page.goto('/')
  await openTab(page, `${origin}/`)
  await clickPage(page, CENTRE.box)
  await expect(page.getByTestId('page-keys')).toBeFocused()
  await page.keyboard.press('Control+l')
  await expect(address(page)).toBeFocused()
})

// 앱 서버가 받은 요청이 없다는 것은 `tests/surface/test_web_engine_real.py` 가 잰다 - 여기서는 사람이 보는 것을 잰다
test('a link to the app stays on the page and the app address hands the focus back to Chat', async ({ page, baseURL }) => {
  await page.goto('/')
  await openTab(page, `${origin}/`)
  await clickPage(page, CENTRE.next)
  await expect(page.getByTestId('web-toolbar').getByText('Only web addresses open here')).toBeVisible()
  await expect(address(page)).toHaveValue(`${origin}/`)
  await expect(page.getByTestId('pane-focus-bar')).toHaveCount(1)                 // 초점은 그 웹 pane 이다
  await address(page).fill(baseURL)
  await address(page).press('Enter')
  // 앱 자기 주소는 칸에 열지 않고 Chat pane 이 초점 pane 이 된다 - 그 pane 에는 막대가 없다(D660)
  await expect(page.getByTestId('pane-focus-bar')).toHaveCount(0)
  await expect(chatRegion(page)).toBeVisible()
})

test('a window the page opens becomes a web tab beside it', async ({ page }) => {
  await page.goto('/')
  await openTab(page, `${origin}/`)
  await clickPage(page, CENTRE.button)
  await expect(page.getByRole('tab', { name: 'two', exact: true })).toBeVisible()
  await expect(page.getByRole('tab', { name: 'home', exact: true })).toBeVisible()
})

test('a page dialog waits on the bar under the toolbar and the answer frees the page', async ({ page }) => {
  await page.goto('/')
  await openTab(page, `${origin}/dialog`)
  await clickPage(page, CENTRE.button)
  const bar = page.getByTestId('page-dialog')
  await expect(bar).toContainText('hello from the page')
  await bar.getByRole('button', { name: 'OK', exact: true }).click()
  await expect(bar).toHaveCount(0)
  await clickPage(page, CENTRE.link)
  await expect(address(page)).toHaveValue(`${origin}/two`)
})

test('splitting a pane keeps the page loaded, both panes stream, and a reload of the app finds the tabs again', async ({ page }) => {
  await page.goto('/')
  await openTab(page, `${origin}/`)
  await openTab(page, `${origin}/two`)
  await expect(strip(page).getByRole('tab')).toHaveCount(2)
  const fetched = hits.filter((hit) => hit.path === '/two').length
  await page.getByTestId('web-toolbar').first().getByRole('button', { name: 'More', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Split right' }).click()
  await expect(page.getByTestId('page-canvas')).toHaveCount(2)
  await expect.poll(() => framesDrawn(page, 0)).toBeGreaterThan(0)
  await expect.poll(() => framesDrawn(page, 1)).toBeGreaterThan(0)
  expect(hits.filter((hit) => hit.path === '/two').length).toBe(fetched)
  await page.reload()
  await expect(page.getByRole('tab', { name: 'home', exact: true })).toBeVisible()
  await expect(page.getByRole('tab', { name: 'two', exact: true })).toBeVisible()
  expect(hits.filter((hit) => hit.path === '/two').length).toBe(fetched)
})
