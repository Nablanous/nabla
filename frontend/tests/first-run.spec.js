// 돌리는 법: `python scripts/browser_tests.py first-run.spec.js` - 커밋된 HEAD 로 씨앗을 굽고, 빈 데이터 폴더와 새 홈 폴더의 서버를 띄우고, 표지
// `NABLA_E2E_EMPTY_ROOT=1` 을 준다(표지가 없으면 건너뛴다). global-setup.js 가 씨앗 · 빈 로스터 · Del 고정 없음을 먼저 잰다. 앱을 열면 자동 등록이 그 서버의
// 로스터를 바꾸므로 한 데이터 폴더에서 한 번만 돈다.
import { test, expect } from './nablaTest.js'

const EMPTY_ROOT = process.env.NABLA_E2E_EMPTY_ROOT === '1'
const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const rows = (doc) => (Array.isArray(doc) ? doc : doc?.agents || [])
const isAdoptAll = (r) => r.method() === 'POST' && new URL(r.url()).pathname === '/api/registry/roster/adopt-all'
const savedRoster = async (request) => rows(await (await request.get(`${API}/api/registry/roster`)).json())
const onboarding = async (request) => (await request.get(`${API}/api/onboarding`)).json()
const CHANGES_THIS_PC = ['**/api/registry/roster/*/login', '**/api/agent-catalog/*/setup', '**/api/hermes/connect']

test.describe('first run on an empty data root', () => {
  test.describe.configure({ mode: 'serial', timeout: 90_000 })
  test.skip(!EMPTY_ROOT, 'Needs a new data folder: python scripts/browser_tests.py first-run.spec.js')

  let blocked = []
  test.beforeEach(async ({ page }) => {
    blocked = []
    for (const pattern of CHANGES_THIS_PC) {
      await page.route(pattern, (route) => { blocked.push(new URL(route.request().url()).pathname); return route.abort() })
    }
  })
  test.afterEach(() => { expect(blocked, 'the spec pressed a button that changes this PC').toEqual([]) })

  test('an empty data root opens the welcome over Chat, and leaving without a choice records nothing', async ({ page, request }) => {
    expect(await savedRoster(request), 'needs a fresh data root: the next test registers agents and finishes the welcome').toEqual([])
    // 씨앗을 깐 새 뿌리는 Del 이 꺼진 채다(D581, `bootstrap.FRESH_SETTINGS`) — 등록된 설계 어시스턴트가 없다
    expect((await (await request.get(`${API}/api/platform-agents`)).json()).agents).toEqual([])
    expect(await onboarding(request)).toEqual({ state: 'new', at: null, auto_open: true })
    // 찾을 것이 없는 PC 를 흉내 낸다 — 요청은 여기서 끝나므로 서버의 뿌리는 빈 채로 다음 시험의 전제가 된다
    const adopts = []
    await page.route('**/api/registry/roster/adopt-all', (route) => {
      adopts.push(route.request().postDataJSON())
      return route.fulfill({ json: { added: [], skipped: [], errors: [], disabled_models: [] } })
    })
    await page.goto('/')
    await expect(page.getByTestId('runtime-chat')).toBeVisible()
    await expect(page.getByTestId('home-splash')).toHaveCount(0)
    const welcome = page.getByTestId('first-run-window')
    await expect(welcome.getByTestId('first-run-title')).toBeVisible()
    await expect(page.getByTestId('toast')).toHaveCount(0)
    await expect(welcome.getByTestId('first-run-agents')).toBeVisible({ timeout: 30_000 })
    await expect(welcome.getByTestId('first-run-devices')).toBeVisible({ timeout: 30_000 })

    expect(adopts).toEqual([{}])
    expect(await savedRoster(request)).toEqual([])
    expect(await onboarding(request)).toEqual({ state: 'new', at: null, auto_open: true })
  })

  test("opening the app registers this machine's CLIs once, the welcome lists each of them, and leaving is remembered", async ({ page, request }) => {
    const adopts = []
    page.on('request', (r) => { if (isAdoptAll(r)) adopts.push(r.url()) })
    // 새 뿌리의 첫 자동 등록은 인증 프로브(수 초)를 기다린다 - 앱이 열릴 때 떠나므로 goto 전에 기다림을 건다
    const adopted = page.waitForResponse((r) => isAdoptAll(r.request()), { timeout: 60_000 })
    await page.goto('/')
    const welcome = page.getByTestId('first-run-window')
    await expect(welcome.getByTestId('first-run-title')).toBeVisible()
    const res = await adopted
    expect(res.status()).toBe(200)
    const added = ((await res.json()).added || []).map((a) => a.id)
    // 들인 것이 곧 로스터다 — 빈 뿌리였으므로 서버의 로스터와 응답의 added 가 같은 편들이다
    expect((await savedRoster(request)).map((a) => a.id).sort()).toEqual([...added].sort())
    await expect(page.getByTestId('toast')).toHaveCount(0)

    const list = welcome.getByTestId('first-run-agents')
    await expect(list).toBeVisible({ timeout: 30_000 })
    for (const id of added) await expect(list.locator(`[data-agent-id="${id}"]`).first()).toBeVisible({ timeout: 30_000 })
    const hermes = await (await request.get(`${API}/api/hermes/connect/status`)).json()
    if (hermes.installed === true) {
      const row = list.getByTestId('connect-sub-hermes')
      await expect(row).toBeVisible()
      if (hermes.connected === true) await expect(row.getByTestId('connect-sub-hermes-meta')).toContainText('Connected as personal agent')
      else await expect(row.getByTestId('connect-sub-hermes-action')).toHaveText('Connect')
    }
    // 찾은 것이 없는 PC 에는 네 공급자의 설치를 권한다(D740)
    if (!added.length && hermes.installed !== true) {
      for (const id of ['claude', 'chatgpt', 'antigravity', 'opencode']) await expect(list.getByTestId('connect-subscriptions').getByTestId(`connect-sub-${id}-action`)).toHaveText('Install')
    }
    expect(await welcome.innerText()).not.toMatch(/[A-Za-z]:\\|\/Users\/|\/home\/|https?:\/\//)

    // 로그인된 에이전트가 있으면 Start, 없으면 Skip for now - mock 뿌리는 로그인을 단정하지 않으므로 어느 쪽이든 그 선택이 남아야 한다
    const start = welcome.getByTestId('first-run-done')
    const ready = await start.count() > 0
    await (ready ? start : welcome.getByTestId('first-run-skip')).click()
    await expect(page.getByTestId('first-run')).toHaveCount(0)
    await expect.poll(() => onboarding(request)).toMatchObject({ state: ready ? 'completed' : 'skipped', auto_open: false })
    expect(adopts).toHaveLength(1)

    await page.reload()
    await expect(page.getByTestId('runtime-chat')).toBeVisible()
    await page.waitForTimeout(1_500)
    await expect(page.getByTestId('first-run')).toHaveCount(0)
  })
})
