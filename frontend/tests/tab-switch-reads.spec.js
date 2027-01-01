// 탭 전환의 읽기 - Chat 은 네이티브 런타임이다(D654 · D685 M3). 숨은 Chat 은 다른 탭을 오갈 때 엔진의 한 번 쓰는 주소를 다시 청하지 않고, Chat 으로 돌아와도
// 런타임을 다시 세우지 않는다(칸이 다시 마운트되지 않는다). 첫 화면 밖의 화면은 필요할 때 읽는다.
// 모델은 부르지 않는다: `/api/**` 는 chatFixture 가, 엔진 라우트와 런타임은 engineFixture 가 가짜로 답한다. 개발 서버는 StrictMode 라 마운트 효과가 두 번 돈다.
import { test, expect } from './nablaTest.js'
import { fixture } from './chatFixture.js'
import { stubAdoptAll } from './adoptAll.js'
import { engineViewsReady, runtimeCalls, stubEngineChat } from './engineFixture.js'
import { pickTab, openSkills, signedIn } from './frame.js'

// Del 의 실행체 후보는 Chat 이 읽지 않는다(D577 - 후보는 Settings › Design assistant 가 읽는다)
const CANDIDATES = '/api/platform-agents/del/candidates'

function countReads(page) {
  const seen = {}
  page.on('request', (req) => {
    if (req.method() !== 'GET') return
    const path = new URL(req.url()).pathname
    seen[path] = (seen[path] || 0) + 1
  })
  return (paths) => paths.reduce((sum, path) => sum + (seen[path] || 0), 0)
}

// 엔진이 구성된 판으로 연다 - Chat 칸의 런타임이 설 때까지 기다린다. `engine` 은 엔진 라우트의 부른 횟수다
async function openApp(page) {
  await stubAdoptAll(page)
  await fixture(page)
  const engine = await stubEngineChat(page)
  const reads = countReads(page)
  await page.goto('/')
  await engineViewsReady(page)
  await page.waitForLoadState('networkidle').catch(() => {})
  reads.engine = engine
  return reads
}

const rail = (page, name) => page.getByRole('button', { name, exact: true })
// 엔진이 서 있는 판에서 Inbox · Tasks 는 Chat 안의 엔진 페이지다(D660) - 숨은 Chat 은 Chat 을 떠나는 다른 탭으로 잰다. 처음 읽는 화면은 넉넉히 기다린다
const SCREEN = { timeout: 15_000 }

test('Chat reads no Del candidates, neither when it opens nor after leaving it', async ({ page }) => {
  const reads = await openApp(page)
  expect(reads([CANDIDATES])).toBe(0)
  await rail(page, 'Workspace').click()
  await expect(page.getByTestId('workspace-tab')).toBeVisible(SCREEN)
  await page.waitForTimeout(500)
  expect(reads([CANDIDATES])).toBe(0)
})

test('moving between other tabs leaves the hidden Chat quiet', async ({ page }) => {
  const reads = await openApp(page)
  await rail(page, 'Workspace').click()
  await expect(page.getByTestId('workspace-tab')).toBeVisible(SCREEN)
  const left = reads.engine.embed
  await pickTab(page, 'Routines', 'automations')
  await expect(page.getByTestId('automations-tab')).toBeVisible(SCREEN)
  await openSkills(page)
  await rail(page, 'Workspace').click()
  await expect(page.getByTestId('workspace-tab')).toBeVisible()
  await page.waitForTimeout(300)
  expect(reads.engine.embed).toBe(left)                                          // 숨은 엔진 칸은 새 주소를 청하지 않는다
})

test('coming back to Chat keeps the runtime: no new one-time address and no new start', async ({ page }) => {
  const reads = await openApp(page)
  await rail(page, 'Workspace').click()
  await expect(page.getByTestId('workspace-tab')).toBeVisible(SCREEN)
  await rail(page, 'Chat').click()
  await expect(page.getByTestId('fake-runtime')).toBeVisible()
  await page.waitForTimeout(300)
  expect(reads.engine.embed).toBe(1)
  expect(await runtimeCalls(page, 'start')).toHaveLength(1)                       // 런타임은 문서마다 한 번 선다
  expect(reads([CANDIDATES])).toBe(0)
})

// 계정 메뉴는 누가 로그인했을 때만 있다(D710) - 그 메뉴로 여는 시험은 `signedIn` 으로 시작하고, 보조 탭에 가기만 하는 시험은 팔레트(`pickTab`)로 간다
const openFromMenu = async (page, name) => {
  await rail(page, 'Account').click()
  await page.getByRole('menuitem', { name }).click()
}

test('each screen opens from the rail and the account menu', async ({ page }) => {
  await signedIn(page)
  await openApp(page)
  await rail(page, 'Agent Hub').click()
  await expect(page.getByTestId('agent-hub')).toBeVisible()
  await rail(page, 'Routines').click()
  await expect(page.getByTestId('automations-tab')).toBeVisible()
  await expect(page.getByTestId('agent-hub')).toBeHidden()
  const marks = {
    Runs: page.locator('[aria-label="Runs views"]'),
    Usage: page.getByRole('heading', { name: 'Usage', exact: true }),
  }
  for (const [name, mark] of Object.entries(marks)) {
    await openFromMenu(page, name)
    await expect(mark).toBeVisible()
    await expect(page.getByTestId('automations-tab')).toBeHidden()
    await expect(page.getByTestId('screen-loading')).toHaveCount(0)
    await expect(page.getByTestId('error-boundary')).toHaveCount(0)
  }
  await rail(page, 'Agent Hub').click()
  await expect(page.getByTestId('agent-hub')).toBeVisible()
})

test('a screen keeps what was chosen in it across a trip', async ({ page }) => {
  await openApp(page)
  await pickTab(page, 'Runs', 'runs')
  const activity = page.getByRole('button', { name: 'Activity', exact: true })
  await activity.click()
  await expect(activity).toHaveAttribute('aria-current', 'page')
  await pickTab(page, 'Usage', 'stats')
  await expect(page.getByRole('heading', { name: 'Usage', exact: true })).toBeVisible()
  await pickTab(page, 'Runs', 'runs')
  await expect(activity).toHaveAttribute('aria-current', 'page')
})

// 덮개는 첫 묶음에 있어 이 읽기를 부르지 않는다 - 늦게 읽는 판이면 여기서 멈춰 스펙이 실패한다
const neverLoad = (page, file) => page.route(`**/src/components/${file}*`, () => {})

// 덮개 키는 앱 문서의 것이다 - 키보드가 런타임 자신의 화면 안에 있으면 그 키는 런타임의 것이다(D685 M3). 그래서 레일에 초점을 두고 누른다
test('keys pressed right after the palette shortcut land in the palette', async ({ page }) => {
  await openApp(page)
  await neverLoad(page, 'app/CommandPalette.jsx')
  await rail(page, 'Chat').focus()
  await page.keyboard.press('Control+k')
  await page.keyboard.type('Usage')
  await expect(page.getByTestId('palette-input')).toHaveValue('Usage')
})

test('Settings opens from the palette at once, with keys typed right after it staying in the app', async ({ page }) => {
  await openApp(page)
  await neverLoad(page, 'settings/SettingsPane.jsx')
  await rail(page, 'Chat').focus()
  await page.keyboard.press('Control+k')
  await page.keyboard.type('Open Settings')
  await page.keyboard.press('Enter')
  await page.keyboard.type('x')
  await expect(page.getByTestId('settings')).toBeVisible()
  await expect(page.getByTestId('palette')).toHaveCount(0)
})

test('a screen whose code failed to load offers a reload that brings it back', async ({ page }) => {
  let down = true
  await page.route('**/src/tabs/Automations.jsx*', (route) => (down ? route.abort('failed') : route.fallback()))
  await openApp(page)
  await rail(page, 'Routines').click()
  await expect(page.getByText("Couldn't show Routines")).toBeVisible()
  await expect(page.getByRole('button', { name: 'Try again', exact: true })).toHaveCount(0)
  await rail(page, 'Workspace').click()                         // 다른 화면은 그대로 열린다
  await expect(page.getByTestId('workspace-tab')).toBeVisible(SCREEN)
  await pickTab(page, 'Routines', 'automations')
  down = false
  await page.getByRole('button', { name: 'Reload', exact: true }).click()
  await expect(page.getByTestId('runtime-chat')).toBeVisible()
  await rail(page, 'Routines').click()
  await expect(page.getByTestId('automations-tab')).toBeVisible(SCREEN)
})

test('first load leaves other screens out, pointing or focusing reads immediately, and idle read-ahead loads screens one by one', async ({ page }) => {
  await stubAdoptAll(page)
  await fixture(page)
  const modules = []
  page.on('request', (req) => { modules.push(new URL(req.url()).pathname) })
  const asked = (file) => modules.some((m) => m.endsWith(`/${file}`))
  const screens = /\/(Inbox|Tasks|AgentHub|Workspace|BuilderStudio|Automations|Runs|Stats|Repository)\.jsx$/
  await page.goto('/')
  await expect(page.getByTestId('runtime-chat')).toBeVisible()
  // 첫 화면이 막 섰을 때는 다른 탭 코드가 아직 불리지 않았다
  expect(modules.filter((m) => screens.test(m))).toEqual([])
  await rail(page, 'Routines').hover()
  await expect.poll(() => asked('Automations.jsx')).toBe(true)
  await rail(page, 'Workspace').focus()
  await expect.poll(() => asked('Workspace.jsx')).toBe(true)
  // 유휴 시간이 지나면 읽어두기(D927)가 다른 탭의 코드도 미리 읽어 둔다
  await expect.poll(() => asked('AgentHub.jsx'), { timeout: 10_000 }).toBe(true)
})
