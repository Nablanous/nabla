// 서버보다 먼저 선 창(D795) - 데스크톱 셸이 이 PC 주인의 링크 토큰으로 연 창은 서버의 첫 답을 기다리지 않고 지난번의 Chat 을 그린다. 셸의 브리지 · 엔진 상태 · 런타임은 가짜이고
// 로그인은 격리 인스턴스가 답한다.
//
// 재는 것
//   · 서버가 답하기 전에 앱과 기억하는 Chat 이 서고, 그 동안 떠나는 요청은 로그인의 것(`/api/auth/`)뿐이다. 답이 오면 같은 화면이 이어지고 쓰던 글이 남는다.
//   · 서버가 이 창을 받지 않거나 답하지 못하면 덮개가 서고 앱은 눌리지 않는다.
//   · 셸의 창이 아니거나, 링크 토큰이 없거나, Chat 이 선 적이 없으면 예전처럼 서버의 답을 먼저 기다린다.
// 격리 인스턴스에서 돌린다:
//   python scripts/browser_tests.py early-window.spec.js
import { test, expect } from '@playwright/test'
import { stubAdoptAll } from './adoptAll.js'
import { readToken } from './auth.js'
import { engineDraft, managedStatus, stubEngineChat } from './engineFixture.js'
import { railItem } from './frame.js'

test.use({ storageState: { cookies: [], origins: [] }, extraHTTPHeaders: {} })

const COVER = /^Sign in (to Nabla|again)$/
const cover = (page) => page.getByRole('heading', { name: COVER })
const remembered = (page) => page.getByTestId('fake-runtime')

// 셸의 창 흉내 - 서버의 첫 답(`/api/auth/status`)은 `answer()` 까지 오지 않는다. `asked` 는 페이지가 보낸 API 경로다
async function openWindow(page, { bridge = true, token = readToken(), stood = true, status = null } = {}) {
  let answer = null
  const answered = new Promise((resolve) => { answer = resolve })
  const asked = []
  page.on('request', (request) => {
    const { pathname } = new URL(request.url())
    if (pathname.startsWith('/api/')) asked.push(pathname)
  })
  if (bridge) await page.addInitScript(() => { window.nabla = { desktop: { version: '0.0.0-test', backendVersion: '0.0.0-test' } } })
  await stubAdoptAll(page)
  await stubEngineChat(page, { stood, runtime: { remembered: true }, statuses: [managedStatus('starting')] })
  await page.route((url) => url.pathname === '/api/auth/status', async (route) => {
    await answered
    return status ? route.fulfill(status) : route.continue()
  })
  await page.goto('/' + (token ? '#nabla-token=' + encodeURIComponent(token) : ''))
  return { answer, asked }
}

test("the owner's desktop window draws the remembered Chat before the server answers and asks only for the sign-in until then", async ({ page }) => {
  const { answer, asked } = await openWindow(page)
  await expect(remembered(page)).toBeVisible()
  await expect(cover(page)).toHaveCount(0)
  expect(new URL(page.url()).hash).toBe('')                                     // 토큰은 주소에 남지 않는다
  await engineDraft(page).fill('half a thought')
  await page.waitForTimeout(600)                                                // 첫 화면 문의 350ms 도 요청이 떠날 수 있을 때부터 잰다
  expect([...new Set(asked)]).toEqual(['/api/auth/status'])

  answer()
  await expect.poll(() => asked.filter((path) => !path.startsWith('/api/auth/')).length).toBeGreaterThan(0)
  expect(asked.filter((path) => path === '/api/auth/login')).toHaveLength(1)
  const first = asked.findIndex((path) => !path.startsWith('/api/auth/'))
  expect(asked.indexOf('/api/auth/login')).toBeLessThan(first)
  await expect(engineDraft(page)).toHaveValue('half a thought')                 // 같은 화면이 이어진다
  await expect(cover(page)).toHaveCount(0)
})

test('a server that does not take this window covers what was drawn', async ({ page }) => {
  await page.route('**/api/auth/login', (route) => route.fulfill({ status: 401, json: { detail: 'Wrong token' } }))
  await page.route('**/api/auth/bootstrap', (route) => route.fulfill({ status: 403, json: { detail: 'Local browser required' } }))
  const { answer } = await openWindow(page, { status: { json: { authenticated: false, via: null } } })
  await expect(remembered(page)).toBeVisible()
  answer()
  await expect(cover(page)).toBeVisible()
  await expect(railItem(page, 'Workspace')).toHaveCount(0)                      // 덮개 아래의 앱은 보조 기술에도 없다
})

test('a server that cannot answer covers what was drawn and offers another try', async ({ page }) => {
  const { answer } = await openWindow(page, { status: { status: 503, json: { detail: 'Not ready' } } })
  await expect(remembered(page)).toBeVisible()
  answer()
  await expect(cover(page)).toBeVisible()
  await expect(page.getByRole('dialog').getByRole('alert')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Continue offline' })).toBeVisible()
  await expect(railItem(page, 'Workspace')).toHaveCount(0)
})

for (const [name, options] of [
  ['a browser', { bridge: false }],
  ['a window opened without the link token', { token: null }],
  ['a window whose Chat never stood', { stood: false }],
]) {
  test(`${name} waits for the server before it draws the app`, async ({ page }) => {
    const { answer, asked } = await openWindow(page, options)
    await expect.poll(() => asked).toContain('/api/auth/status')
    await page.waitForTimeout(300)                                              // 늦게 그려지지도 않는다
    await expect(railItem(page, 'Workspace')).toHaveCount(0)
    await expect(remembered(page)).toHaveCount(0)
    answer()
    await expect(railItem(page, 'Workspace')).toBeVisible({ timeout: 20_000 })
  })
}
