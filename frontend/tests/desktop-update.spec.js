// 셸 창의 업데이트 표시(D148) — 셸의 preload 브리지(`window.nabla.desktop`)가 있을 때만 레일의 업데이트 항목 · 계정 메뉴의 Update 항목 · 계정 항목의 점 ·
// Settings 의 Version & updates 가 생긴다. 브리지는 가짜로 심고(addInitScript), 도는 일 · 설정 · 키 목록은 route 로 가짜 응답을 준다 —
// 어느 인스턴스로 돌려도 그 인스턴스의 데이터를 건드리지 않는다. 설치 순서(멈추기 · 취소 · 넘기기)는 셸이 정하므로 여기서는 화면이
// 셸에 무엇을 요청하는지만 본다(셸 쪽은 desktop/test/updater.test.mjs).
// 업데이트 카드(D489)는 레일의 업데이트 항목이 여는 오른쪽 팝오버 안에 있다(app-frame) - 항목은 받을 판이 있을 때만 서고 이름은 카드의 제목(`Update available` ·
// `Downloading Nabla x` · `Update ready` · `Restarting Nabla` · `Update failed`)이다. 계정 항목의 점은 title 이 아니라 표지이고 뜻은 숨은 설명(`Update waiting`)이 말한다.
import { test, expect } from './nablaTest.js'
import { accountItem, openAccountMenu, openRailPopover, railItem, signedIn } from './frame.js'

const status = (over) => ({ status: 'idle', current: '0.3.0', offered: null, progress: null, error: null, checkedAt: null,
  failedAt: null, disabled: false, restart: false, held: null, ...over })

// 가짜 브리지 — 부른 것을 window.__bridge.calls 에 적고, 셸이 미는 상태는 window.__bridge.push 로 흉내 낸다
// holdUpdate — `updateAndRestart` 의 답이 시험이 `window.__bridge.releaseUpdate()` 를 부를 때까지 오지 않는다(셸이 진행 중인 확인을 기다리는 때)
// holdInstall — `quitAndInstall` 의 답이 시험이 `window.__bridge.releaseInstall(result)` 를 부를 때까지 오지 않는다(셸이 대화가 쉬기를 기다리는 때)
async function fakeBridge(page, initial, { install = null, holdUpdate = false, holdInstall = false, oldShell = false } = {}) {
  await page.addInitScript(([start, installPlan, hold, deferInstall, legacy]) => {
    const listeners = new Set()
    const plan = installPlan ? [...installPlan] : null
    window.__bridge = {
      status: start,
      calls: [],
      push(next) { this.status = next; for (const listener of listeners) listener(next) },
    }
    const api = {
      version: '0.3.0',
      backendVersion: '0.3.0',
      getStatus: async () => window.__bridge.status,
      onStatus: (callback) => { listeners.add(callback); return () => listeners.delete(callback) },
      check: async () => { window.__bridge.calls.push(['check']); return window.__bridge.status },
      download: async () => { window.__bridge.calls.push(['download']); return window.__bridge.status },
      updateAndRestart: async () => {
        window.__bridge.calls.push(['updateAndRestart'])
        if (hold) await new Promise((resolve) => { window.__bridge.releaseUpdate = resolve })
        return window.__bridge.status
      },
      quitAndInstall: async (options) => {
        window.__bridge.calls.push(['quitAndInstall', options])
        if (deferInstall) return new Promise((resolve) => { window.__bridge.releaseInstall = resolve })
        return (plan && plan.length ? plan.shift() : null) || { ok: true }
      },
    }
    if (!legacy) {
      api.restartNow = async () => { window.__bridge.calls.push(['restartNow']); return window.__bridge.status }
      api.cancelRestart = async () => { window.__bridge.calls.push(['cancelRestart']); return window.__bridge.status }
    }
    window.nabla = { desktop: api }
  }, [initial, install, holdUpdate, holdInstall, oldShell])
}

// engineTurns — 채팅 엔진에서 도는 차례(`GET /api/engine/threads?active=1` 의 줄), engineDown — 엔진이 답하지 않는다(503),
// unchecked — 서버가 확인하지 못한 엔진의 차례 수(Chat 탭에서 직접 연 대화 등, D659 7)
async function fakeApi(page, { runs = [], terminals = [], failing = false, engineTurns = [], engineDown = false, unchecked = 0 } = {}) {
  const state = { runs, terminals, failing, engineTurns, engineDown, unchecked }
  await page.route('**/api/**', async (route) => {
    // 입구 · 승인은 서버의 것이다 - `fallback` 이라 먼저 건 처리기(`signedIn` 의 사람 얹기)도 거친다
    if (/^\/api\/(auth|approvals)\//.test(new URL(route.request().url()).pathname)) return route.fallback()
    const path = new URL(route.request().url()).pathname
    if (path === '/api/runs/active') {
      return state.failing ? route.fulfill({ status: 500, json: { detail: 'boom' } }) : route.fulfill({ json: { runs: state.runs } })
    }
    if (path === '/api/terminals') return route.fulfill({ json: { terminals: state.terminals } })
    if (path === '/api/engine/threads' && new URL(route.request().url()).searchParams.get('active') === '1') {
      return state.engineDown
        ? route.fulfill({ status: 503, json: { error: { code: 'engine_unreachable', message: 'The chat engine is not running' }, detail: 'The chat engine is not running' } })
        : route.fulfill({ json: { engine: 'on', threads: state.engineTurns, unchecked: state.unchecked } })
    }
    if (path === '/api/settings/api-keys') return route.fulfill({ json: { keys: [], env_path: '.env' } })
    if (path === '/api/platform-agents/del/candidates') return route.fulfill({ json: { platform: 'del', candidates: [], pinned: null } })
    if (path === '/api/platform-agents') return route.fulfill({ json: { agents: [{ id: 'del', name: 'Del', available: true }] } })
    if (path === '/api/chat/sessions') return route.fulfill({ json: { sessions: [] } })
    if (path === '/api/settings') return route.fulfill({ json: {} })
    return route.fulfill({ json: [] })
  })
  return state
}

const calls = (page) => page.evaluate(() => window.__bridge.calls)
const push = (page, over) => page.evaluate((next) => window.__bridge.push({ ...window.__bridge.status, ...next }), over)
const card = (page) => page.getByTestId('update-banner')
// 업데이트 항목의 그림 - 아이콘 하나이고, 실패만 붉다(D769 - 점을 얹지 않는다)
const updateIcon = (item) => item.getByTestId('update-icon')
/** 업데이트 항목(이름 = 카드의 제목)을 눌러 팝오버를 열고 그 안의 카드를 돌려준다 */
async function openCard(page, title) {
  const popover = await openRailPopover(page, title)
  return { popover, banner: popover.getByTestId('update-banner') }
}
// 계정 메뉴(Update 줄 · 얼굴로 돌아오는 포커스)를 재는 시험은 `signedIn(page)` 로 시작한다 - 얼굴과 메뉴는 누가 로그인했을 때만 있다(D710).
// 아무도 로그인하지 않은 판의 업데이트 길은 레일의 업데이트 항목(아래 D489 묶음)과 Settings › About 이다
const openMenu = (page) => openAccountMenu(page)
const statusLine = (page) => page.getByRole('dialog', { name: 'Settings' }).getByTestId('version-updates').getByRole('status')

async function openSettings(page) {
  await railItem(page, 'Settings').click()                // 레일의 톱니 - 로그인과 무관하게 늘 있다(D698 D7)
  await page.getByTestId('settings-nav-about').click()     // D670 - 판과 업데이트는 Settings › About 이다
}

async function openUpdate(page) {
  await openMenu(page)
  await page.getByRole('menuitem', { name: /^Update/ }).click()
  return page.getByRole('dialog', { name: 'Update' })
}

test('bridge absent hides the update entry', async ({ page }) => {
  await signedIn(page)
  await fakeApi(page)
  await page.goto('/')
  await openMenu(page)
  await expect(page.getByRole('menuitem', { name: 'Settings' })).toBeVisible()
  await expect(page.getByRole('menuitem', { name: /^Update/ })).toHaveCount(0)
  await expect(card(page)).toHaveCount(0)                                            // 웹에는 카드도 없다
  await expect(accountItem(page)).toHaveAccessibleName('Account')
  await page.getByRole('menuitem', { name: 'Settings' }).click()
  await page.getByTestId('settings-nav-about').click()
  const dialog = page.getByRole('dialog', { name: 'Settings' })
  await expect(dialog.getByTestId('settings-getting-started')).toHaveCount(0)          // 첫 실행 안내는 걷었다(D698 D12)
  await expect(dialog.getByTestId('version-updates')).toHaveCount(0)
})

test('Settings shows both versions and checks for updates on request', async ({ page }) => {
  await signedIn(page)
  await fakeBridge(page, status({ status: 'not-available', checkedAt: Date.now() }))
  await fakeApi(page)
  await page.goto('/')
  await openSettings(page)
  const section = page.getByRole('dialog', { name: 'Settings' }).getByTestId('version-updates')
  await expect(section.getByRole('status')).toContainText('Up to date')       // 상태가 도착했다
  await expect(section).toContainText('App 0.3.0')
  await expect(section).toContainText('Backend 0.3.0')
  await section.getByRole('button', { name: 'Check for updates' }).click()
  await expect.poll(() => calls(page)).toEqual([['check']])
  await page.keyboard.press('Escape')
  await openMenu(page)
  await expect(page.getByRole('menuitem', { name: 'Settings' })).toBeVisible()
  await expect(page.getByRole('menuitem', { name: /^Update/ })).toHaveCount(0)  // 할 일이 없으면 항목도 없다
})

test('a check that could not reach the server says so, also after an earlier successful check', async ({ page }) => {
  const earlier = Date.now() - 60_000
  await fakeBridge(page, status({ status: 'not-available', checkedAt: earlier, failedAt: Date.now() }))
  await fakeApi(page)
  await page.goto('/')
  await openSettings(page)
  await expect(statusLine(page)).toHaveText('Could not reach the update server. Nabla will try again later.')
  await page.evaluate(() => window.__bridge.push({ ...window.__bridge.status, status: 'idle', checkedAt: null }))
  await expect(statusLine(page)).toHaveText('Could not reach the update server. Nabla will try again later.')
  await page.evaluate(() => window.__bridge.push({ ...window.__bridge.status, status: 'not-available', checkedAt: Date.now() + 1000 }))
  await expect(statusLine(page)).toContainText('Up to date')                    // 성공한 확인이 더 새것이다
})

test('available says so in the description of the Account item and lists live runs before install', async ({ page }) => {
  await signedIn(page)
  await fakeBridge(page, status({ status: 'available', offered: '0.4.0', checkedAt: Date.now() }))
  await fakeApi(page, {
    runs: [{ run_id: 'r-server', structure_name: 'Smoke team' }, { run_id: 'r-cli', structure_name: 'CLI team', source: 'cli' }],
    terminals: [{ id: 't1', label: 'codex · node-a', alive: true }],
  })
  await page.goto('/')
  await expect(accountItem(page)).toHaveAccessibleName('Account')
  await expect(accountItem(page)).toHaveAccessibleDescription(/Update waiting/)    // 얼굴에는 표지가 없고 숨은 설명이 말한다
  await expect(accountItem(page).getByTestId('rail-dot')).toHaveCount(0)
  const row = (await openMenu(page)).getByRole('menuitem', { name: /^Update/ })
  await expect(row).toContainText('0.4.0')                                          // 계정 메뉴의 Update 줄은 판 꼬리를 단다
  await page.keyboard.press('Escape')
  await expect(railItem(page, 'Update available')).toBeVisible()
  const dialog = await openUpdate(page)
  await expect(dialog.getByRole('heading', { name: 'Nabla 0.4.0 is available' })).toBeVisible()
  await dialog.getByRole('button', { name: 'Download' }).click()
  await expect.poll(() => calls(page)).toEqual([['download']])

  await page.evaluate(() => window.__bridge.push({ ...window.__bridge.status, status: 'downloading', progress: 42 }))
  await expect(dialog.getByRole('progressbar', { name: 'Download progress' })).toHaveAttribute('aria-valuenow', '42')
  await expect(accountItem(page)).not.toHaveAccessibleDescription(/Update waiting/)

  await page.evaluate(() => window.__bridge.push({ ...window.__bridge.status, status: 'downloaded', progress: 100 }))
  await expect(dialog.getByRole('heading', { name: 'Nabla 0.4.0 is ready to install' })).toBeVisible()
  await expect(dialog.getByTestId('update-stop-runs')).toContainText('Smoke team')
  await expect(dialog.getByTestId('update-close-terminals')).toContainText('codex · node-a')
  await expect(dialog.getByTestId('update-cli-runs')).toContainText('CLI team')
  await expect(dialog).not.toContainText('r-server')                                 // 목록은 이름이다 - run id 는 없다(D736)
  await expect(dialog.getByRole('button', { name: 'Stop and update' })).toBeVisible()
  await dialog.getByRole('button', { name: 'Later' }).click()
  await expect(dialog).toHaveCount(0)
  expect(await calls(page)).toEqual([['download']])                                  // Later 는 아무것도 멈추지 않는다
  await expect(accountItem(page)).toHaveAccessibleDescription(/Update waiting/)      // 설치할 판이 있다
  await expect(railItem(page, 'Update ready')).toBeVisible()
})

test('downloaded and stop-and-update calls quitAndInstall once, with the list it showed', async ({ page }) => {
  await signedIn(page)
  await fakeBridge(page, status({ status: 'downloaded', offered: '0.4.0', progress: 100 }))
  await fakeApi(page, { runs: [{ run_id: 'r-server', structure_name: 'Smoke team' }], terminals: [{ id: 't9', label: 'shell' }] })
  await page.goto('/')
  await openMenu(page)
  await expect(page.getByRole('menuitem', { name: /^Update/ })).toContainText('ready')
  await page.getByRole('menuitem', { name: /^Update/ }).click()
  const dialog = page.getByRole('dialog', { name: 'Update' })
  await expect(dialog.getByTestId('update-stop-runs')).toContainText('Smoke team')
  await dialog.getByRole('button', { name: 'Stop and update' }).dblclick()             // 두 번 눌러도 한 번만 넘긴다
  await expect(dialog.getByRole('status')).toContainText('Closing Nabla to install the update')
  expect(await calls(page)).toEqual([['quitAndInstall', { confirmed: { runs: ['r-server'], terminals: ['t9'], engine: [], unchecked: 0 } }]])
  await expect(dialog.getByRole('button', { name: 'Close' })).toHaveCount(0)        // 넘긴 뒤에는 닫지 못한다
})

test('a list that changed, a held install and a cancelled install each say why and keep the update ready', async ({ page }) => {
  await signedIn(page)
  const reason = 'The running work did not stop within 15 seconds, so the update was cancelled. Try again.'
  await fakeBridge(page, status({ status: 'downloaded', offered: '0.4.0', progress: 100 }),
    { install: [{ held: true, work: { serverRuns: ['r-new', 'r-later'], cliRuns: 0, terminalIds: [] } }, { ok: false, reason }] })
  const api = await fakeApi(page)
  await page.goto('/')
  const dialog = await openUpdate(page)
  await expect(dialog.getByText('Nothing is running.')).toBeVisible()
  api.runs = [{ run_id: 'r-new', structure_name: 'Late team' }]                     // 목록을 본 뒤에 새 run 이 돌기 시작했다
  await dialog.getByRole('button', { name: 'Restart and update' }).click()
  await expect(dialog.getByRole('alert')).toContainText('What is running changed')  // 셸에 넘기기 전에 화면이 먼저 잡는다
  await expect(dialog.getByTestId('update-stop-runs')).toContainText('Late team')
  expect(await calls(page)).toEqual([])
  await dialog.getByRole('button', { name: 'Stop and update' }).click()             // 셸이 다시 세어 보지 못한 것을 찾았다(held)
  await expect(dialog.getByRole('alert')).toContainText('Something started running')
  await dialog.getByRole('button', { name: 'Stop and update' }).click()
  await expect(dialog.getByRole('alert')).toContainText(reason)
  await expect(dialog.getByRole('button', { name: 'Stop and update' })).toBeEnabled()
  const seen = { confirmed: { runs: ['r-new'], terminals: [], engine: [], unchecked: 0 } }
  expect(await calls(page)).toEqual([['quitAndInstall', seen], ['quitAndInstall', seen]])
})

test('running work that cannot be read blocks the install instead of reading as nothing', async ({ page }) => {
  await signedIn(page)
  await fakeBridge(page, status({ status: 'downloaded', offered: '0.4.0', progress: 100 }))
  const api = await fakeApi(page, { failing: true })
  await page.goto('/')
  const dialog = await openUpdate(page)
  await expect(dialog.getByTestId('update-work-unknown')).toContainText('Could not check what is running')
  await expect(dialog.getByText('Nothing is running.')).toHaveCount(0)
  await expect(dialog.getByRole('button', { name: 'Restart and update' })).toBeDisabled()
  api.failing = false
  await dialog.getByRole('button', { name: 'Check again' }).click()
  await expect(dialog.getByText('Nothing is running.')).toBeVisible()
  await expect(dialog.getByRole('button', { name: 'Restart and update' })).toBeEnabled()
  expect(await calls(page)).toEqual([])
})

// R2 P1 - 위임 Task · 터미널 대화가 엔진에서 돌면 run 목록에는 없다. 창은 그 차례를 끊길 일로 보이고 셸에 그 열쇠를 넘기며, 엔진이 답하지 않으면 설치를 막는다
const TURN = { threadId: 'e7a1c2d4-0000-4000-8000-000000000001', caller: { kind: 'task', key: 'task-1', label: '' }, target: { name: 'Claude Code' },
  engine: { status: 'running', activeRunId: 'run-5', latestRunId: 'run-5', pendingRequestCount: 0 } }

test('a chat engine turn alone is listed as interrupted work and its key goes to the shell', async ({ page }) => {
  await signedIn(page)
  await fakeBridge(page, status({ status: 'downloaded', offered: '0.4.0', progress: 100 }))
  await fakeApi(page, { engineTurns: [TURN] })
  await page.goto('/')
  const dialog = await openUpdate(page)
  await expect(dialog.getByTestId('update-engine-turns')).toContainText('Claude Code · task')
  await expect(dialog.getByText('Nothing is running.')).toHaveCount(0)
  await dialog.getByRole('button', { name: 'Stop and update' }).click()
  await expect(dialog.getByRole('status')).toContainText('Closing Nabla to install the update')
  expect(await calls(page)).toEqual([['quitAndInstall', { confirmed: { runs: [], terminals: [], engine: [`${TURN.threadId}#run-5`], unchecked: 0 } }]])
})

// D903 - 다시 뜬 뒤 스스로 이어지는 대화는 멈출 일이 아니다. 창은 그 수만 한 줄로 말하고 단추는 보통이며, 끊길 대화가 섞이면 그것만 목록에 든다
test('chats that go on after the update are one quiet line, and only a chat that would be cut makes the button stop work', async ({ page }) => {
  await signedIn(page)
  await fakeBridge(page, status({ status: 'downloaded', offered: '0.4.0', progress: 100 }))
  const goesOn = (id) => ({ ...TURN, threadId: id, engine: { ...TURN.engine, resumes: true } })
  const api = await fakeApi(page, { engineTurns: [goesOn('thread-a'), goesOn('thread-b')] })
  await page.goto('/')
  let dialog = await openUpdate(page)
  await expect(dialog.getByTestId('update-chats-pause')).toHaveText('2 chats pause and go on after the update.')
  await expect(dialog.getByTestId('update-engine-turns')).toHaveCount(0)
  await expect(dialog.getByText('Nothing is running.')).toHaveCount(0)
  await expect(dialog.getByRole('button', { name: 'Stop and update' })).toHaveCount(0)
  api.engineTurns = [goesOn('thread-a')]                                           // 하나가 그사이 끝났다 - 다시 물을 일이 아니다
  await dialog.getByRole('button', { name: 'Restart and update' }).click()
  await expect(dialog.getByRole('status')).toContainText('Closing Nabla to install the update')
  expect(await calls(page)).toEqual([['quitAndInstall', { confirmed: { runs: [], terminals: [], engine: [], unchecked: 0 } }]])
  api.engineTurns = [goesOn('thread-a'), TURN]
  await page.reload()
  dialog = await openUpdate(page)
  await expect(dialog.getByTestId('update-chats-pause')).toHaveText('1 chat pauses and goes on after the update.')
  await expect(dialog.getByTestId('update-engine-turns').getByRole('listitem')).toHaveText(['Claude Code · task'])
  await expect(dialog.getByRole('button', { name: 'Stop and update' })).toBeVisible()
})

// D659 7 - Chat 탭에서 직접 연 대화는 서버가 확인하지 못한다. 창은 "아무것도 돌지 않는다" 고 하지 않고 답이 끊길 수 있다고 말하며, 본 수를 셸에 넘긴다
test('chat conversations the server could not check are said, counted as interrupted, and their count goes to the shell', async ({ page }) => {
  await signedIn(page)
  await fakeBridge(page, status({ status: 'downloaded', offered: '0.4.0', progress: 100 }))
  await fakeApi(page, { unchecked: 1 })
  await page.goto('/')
  const dialog = await openUpdate(page)
  await expect(dialog.getByTestId('update-engine-unchecked')).toHaveText('Updating may interrupt a reply in Chat.')
  await expect(dialog.getByText('Nothing is running.')).toHaveCount(0)
  await dialog.getByRole('button', { name: 'Stop and update' }).click()
  await expect(dialog.getByRole('status')).toContainText('Closing Nabla to install the update')
  expect(await calls(page)).toEqual([['quitAndInstall', { confirmed: { runs: [], terminals: [], engine: [], unchecked: 1 } }]])
})

test('a chat engine that does not answer blocks the install instead of reading as nothing', async ({ page }) => {
  await signedIn(page)
  await fakeBridge(page, status({ status: 'downloaded', offered: '0.4.0', progress: 100 }))
  const api = await fakeApi(page, { engineDown: true })
  await page.goto('/')
  const dialog = await openUpdate(page)
  await expect(dialog.getByTestId('update-work-unknown')).toContainText('Could not check what is running')
  await expect(dialog.getByRole('button', { name: 'Restart and update' })).toBeDisabled()
  api.engineDown = false
  await dialog.getByRole('button', { name: 'Check again' }).click()
  await expect(dialog.getByText('Nothing is running.')).toBeVisible()
  expect(await calls(page)).toEqual([])
})

test('Update is reachable by keyboard, and closing the window opened from Settings returns focus to the Account item', async ({ page }) => {
  await signedIn(page)
  await fakeBridge(page, status({ status: 'available', offered: '0.4.0', checkedAt: Date.now() }))
  await fakeApi(page)
  await page.goto('/')
  await accountItem(page).focus()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('menuitem', { name: 'Runs' })).toBeFocused()
  await page.keyboard.press('End')
  await expect(page.getByRole('menuitem', { name: 'Sign in' })).toBeFocused()        // 이 PC 의 주인이 Nabla Account 를 아직 잇지 않은 판
  await page.keyboard.press('ArrowUp')                                                // 계정 줄 바로 위가 Update 다(D698 - Getting started 줄은 걷었다)
  await expect(page.getByRole('menuitem', { name: /^Update/ })).toBeFocused()
  await page.keyboard.press('Escape')

  await openSettings(page)
  const settings = page.getByRole('dialog', { name: 'Settings' })
  await settings.getByRole('button', { name: 'Open update' }).click()
  const dialog = page.getByRole('dialog', { name: 'Update' })
  await expect(dialog.getByRole('heading', { name: 'Nabla 0.4.0 is available' })).toBeVisible()
  await expect(settings).toHaveCount(0)
  await dialog.getByRole('button', { name: 'Later' }).click()
  await expect(accountItem(page)).toBeFocused()
})

// ── 업데이트 항목과 카드(D489 · app-frame) - 새 판이 있으면 계정 메뉴를 열지 않아도 항목이 서고, 눌러 연 카드에서 한 번 눌러 받고 이어서 설치한다 ──────────────

test('a found update shows the rail item on every tab, and Update and restart only asks the shell', async ({ page }) => {
  await fakeBridge(page, status({ status: 'available', offered: '0.4.0', checkedAt: Date.now() }))
  await fakeApi(page)
  await page.goto('/')
  const trigger = railItem(page, 'Update available')
  await expect(trigger).toBeVisible()                                               // 계정 메뉴를 열지 않아도 보인다
  await expect(trigger).toHaveAttribute('data-testid', 'update-banner-trigger')
  await expect(updateIcon(trigger)).toHaveAttribute('data-tone', 'info')
  await expect(trigger.getByTestId('rail-dot')).toHaveCount(0)
  await expect(trigger).toHaveAccessibleDescription('Nabla 0.4.0 · you have 0.3.0.')
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  await expect(trigger).toBeVisible()                                               // 탭을 옮겨도 그대로다
  const { popover, banner } = await openCard(page, 'Update available')
  await expect(banner).toBeVisible()
  await expect(banner).toHaveAccessibleName('Update available')
  await banner.getByRole('button', { name: 'Update and restart' }).click()
  await expect.poll(() => calls(page)).toEqual([['updateAndRestart']])
  // 셸이 받기를 시작하고 진행률을 민다 - 카드와 항목의 고리가 따라간다. 다시 누를 단추는 없다(한 번 눌렀다)
  await push(page, { status: 'downloading', progress: 37, restart: true })
  await expect(banner).toContainText('Downloading Nabla 0.4.0')
  await expect(banner.getByRole('progressbar', { name: 'Download progress' })).toHaveAttribute('aria-valuenow', '37')
  await expect(banner.getByRole('button')).toHaveCount(0)
  const downloading = railItem(page, 'Downloading Nabla 0.4.0')
  await expect(downloading.getByTestId('update-ring')).toHaveAttribute('data-progress', '37')      // 아이콘의 원 자체가 진행 고리다
  await expect(updateIcon(downloading)).toHaveCount(0)
  await expect(downloading).toHaveAccessibleDescription('37% · Nabla restarts when the download finishes.')
  // 받기가 끝나면 이어서 설치하는 것은 셸이다 - 화면은 상태만 보이고 download · quitAndInstall 을 따로 부르지 않는다
  await push(page, { status: 'downloaded', progress: 100, restart: true })
  await expect(banner).toContainText('Restarting Nabla')
  await expect(railItem(page, 'Restarting Nabla').getByTestId('update-ring')).toHaveAttribute('data-mode', 'restarting')    // 닫힌 고리
  await expect(updateIcon(railItem(page, 'Restarting Nabla'))).toHaveCount(0)
  expect(await calls(page)).toEqual([['updateAndRestart']])
  await expect(popover).toBeVisible()
})

test('the update popover opened from the keyboard puts the focus on the card, so one Enter cannot start the update', async ({ page }) => {
  await fakeBridge(page, status({ status: 'available', offered: '0.4.0', checkedAt: Date.now() }))
  await fakeApi(page)
  await page.goto('/')
  const trigger = railItem(page, 'Update available')
  await trigger.focus()
  await page.keyboard.press('Enter')
  const banner = card(page)
  await expect(banner).toBeFocused()                                                // 첫 포커스는 카드다 - `Update and restart` 단추가 아니다
  await page.keyboard.press('Enter')
  await page.waitForTimeout(200)
  expect(await calls(page)).toEqual([])                                             // 카드에서 누른 Enter 는 아무것도 요청하지 않는다
  await page.keyboard.press('Tab')
  await expect(banner.getByRole('button', { name: 'Update and restart' })).toBeFocused()
  await page.keyboard.press('Escape')                                               // Esc 는 팝오버를 닫고 포커스는 트리거로 돌아온다
  await expect(banner).toHaveCount(0)
  await expect(trigger).toBeFocused()
})

test('a held install turns the card into Review and restart, which opens the update window without installing anything', async ({ page }) => {
  await fakeBridge(page, status({ status: 'downloaded', offered: '0.4.0', progress: 100, held: { runs: 1, terminals: 1 } }))
  await fakeApi(page, { runs: [{ run_id: 'r-server', structure_name: 'Smoke team' }], terminals: [{ id: 't9', label: 'shell' }] })
  await page.goto('/')
  await expect(updateIcon(railItem(page, 'Update ready'))).toHaveAttribute('data-tone', 'warn')     // 보류된 설치
  const { popover, banner } = await openCard(page, 'Update ready')
  await expect(banner).toContainText('Update ready')
  await expect(banner).toContainText('1 run in progress and 1 terminal open. Review what will stop before restarting.')
  await expect(banner.getByRole('button', { name: 'Update and restart' })).toHaveCount(0)    // 멈출 일이 있는데 한 번 더 누르게 하지 않는다
  await banner.getByRole('button', { name: 'Review and restart' }).click()
  await expect(popover).toHaveCount(0)                                               // 창을 열기 전에 팝오버를 닫는다 - 두 대화상자가 함께 서지 않는다
  const dialog = page.getByRole('dialog', { name: 'Update' })
  await expect(dialog.getByTestId('update-stop-runs')).toContainText('Smoke team')
  await expect(dialog.getByTestId('update-close-terminals')).toContainText('shell')
  expect(await calls(page)).toEqual([])                                              // 열었을 뿐 아무것도 멈추거나 설치하지 않았다
  await dialog.getByRole('button', { name: 'Later' }).click()
  await expect(railItem(page, 'Update ready')).toBeFocused()                         // 창은 연 순간의 자리(트리거)로 포커스를 돌려준다
  await push(page, { held: null })                                                   // 사람이 일을 끝내 셸이 보류 표시를 비웠다
  const again = await openCard(page, 'Update ready')
  await expect(again.banner.getByRole('button', { name: 'Update and restart' })).toBeVisible()
  expect(await calls(page)).toEqual([])
})

test('a download that failed shows its reason on the card, and Try again asks for the same one-click update', async ({ page }) => {
  await fakeBridge(page, status({ status: 'error', offered: '0.4.0', error: 'The download stalled. Try again.' }))
  await fakeApi(page)
  await page.goto('/')
  await expect(updateIcon(railItem(page, 'Update failed'))).toHaveAttribute('data-tone', 'err')
  await expect(updateIcon(railItem(page, 'Update failed'))).toHaveClass(/text-err/)
  const { banner } = await openCard(page, 'Update failed')
  await expect(banner).toContainText('Update failed')
  await expect(banner).toContainText('The download stalled. Try again.')
  await banner.getByRole('button', { name: 'Try again' }).click()
  await expect.poll(() => calls(page)).toEqual([['updateAndRestart']])
})

test('the item stays while a background check runs, and is gone with its popover when the update is gone or updates are off', async ({ page }) => {
  await fakeBridge(page, status({ status: 'available', offered: '0.4.0' }))
  await fakeApi(page)
  await page.goto('/')
  const trigger = railItem(page, 'Update available')
  await expect(trigger).toBeVisible()
  await push(page, { status: 'checking' })                                           // 4시간마다 · 포커스마다 도는 확인 - 깜박이지 않는다
  await expect(trigger).toBeVisible()
  const { popover, banner } = await openCard(page, 'Update available')
  await expect(banner).toContainText('Update available')
  await push(page, { status: 'not-available', offered: null, checkedAt: Date.now() })
  await expect(trigger).toHaveCount(0)                                               // 판이 없어졌다 - 항목도, 열려 있던 팝오버도
  await expect(popover).toHaveCount(0)
  await push(page, { status: 'available', offered: '0.4.0', disabled: true })        // 개발 실행의 셸 - 업데이터가 꺼져 있다
  await expect(trigger).toHaveCount(0)
  await push(page, { status: 'available', offered: '0.4.0', disabled: false })       // 다시 서도 팝오버가 저절로 열리지 않는다
  await expect(trigger).toBeVisible()
  await expect(trigger).toHaveAttribute('aria-expanded', 'false')
  await expect(card(page)).toHaveCount(0)
})

test('a press while the shell is still re-checking keeps the card busy until the shell answers, and sends one request', async ({ page }) => {
  await fakeBridge(page, status({ status: 'checking', offered: '0.4.0' }), { holdUpdate: true })    // 확인이 도는 중에도 카드는 보인다
  await fakeApi(page)
  await page.goto('/')
  await openCard(page, 'Update available')
  const button = card(page).getByRole('button', { name: 'Update and restart' })
  await expect(card(page)).toContainText('Update available')
  await button.click()
  await expect.poll(() => calls(page)).toEqual([['updateAndRestart']])
  await expect(button).toBeDisabled()                                                 // 셸이 확인의 결과를 기다리는 동안 다시 누르지 못한다
  await push(page, { status: 'downloading', progress: 5, restart: true })              // 확인이 끝나 새 판을 받기 시작했다
  await page.evaluate(() => window.__bridge.releaseUpdate())
  await expect(card(page)).toContainText('Downloading Nabla 0.4.0')
  await expect(card(page).getByRole('button')).toHaveCount(0)
  expect(await calls(page)).toEqual([['updateAndRestart']])
})

test('the update window follows a pending request: it says Nabla restarts, and it cannot start a second install', async ({ page }) => {
  await signedIn(page)
  await fakeBridge(page, status({ status: 'downloading', offered: '0.4.0', progress: 20, restart: true }))
  await fakeApi(page)
  await page.goto('/')
  const dialog = await openUpdate(page)
  await expect(dialog.getByRole('progressbar', { name: 'Download progress' })).toHaveAttribute('aria-valuenow', '20')
  await expect(dialog).toContainText('Nabla restarts when the download finishes')
  await push(page, { status: 'downloaded', progress: 100 })                          // 받았다 - 셸이 지금 설치를 시도한다
  await expect(dialog.getByRole('status')).toContainText('Closing Nabla to install the update')
  await expect(dialog.getByRole('button', { name: 'Restart and update' })).toBeDisabled()
  await push(page, { restart: false, held: { runs: 1, terminals: 0 } })              // 도는 일이 있어 보류됐다 - 창이 다시 확인을 받는다
  await expect(dialog.getByRole('button', { name: 'Restart and update' })).toBeEnabled()
  expect(await calls(page)).toEqual([])
})

// ── 도는 대화가 걸음을 마치기를 기다리는 화면(D903 결정 4) ───────────────────────────────────────────────────────────────────────────

test('while resting, the rail item and card show Finishing up and call restartNow and cancelRestart once each', async ({ page }) => {
  await fakeBridge(page, status({ status: 'downloaded', offered: '0.4.0', progress: 100, restart: true,
    resting: { waiting: 2 } }))
  await fakeApi(page)
  await page.goto('/')

  // 카드가 닫혀 있어도 레일 항목의 이름과 상태 글과 진행 고리가 Finishing up 을 말한다
  const trigger = railItem(page, 'Finishing up')
  await expect(trigger).toBeVisible()
  await expect(trigger).toHaveAccessibleDescription('2 chats are finishing a step. Nabla restarts after that, in 90 seconds at most.')
  await expect(trigger.getByTestId('update-ring')).toHaveAttribute('data-mode', 'restarting')

  const { banner } = await openCard(page, 'Finishing up')
  await expect(banner).toContainText('Finishing up')
  await expect(banner).toContainText('2 chats are finishing a step. Nabla restarts after that, in 90 seconds at most.')
  await expect(banner.locator('.notice-icon')).toHaveCount(0)                        // 경고 그림 · 느낌표 없음
  await banner.getByRole('button', { name: 'Restart now' }).click()
  await expect.poll(() => calls(page)).toEqual([['restartNow']])

  await push(page, { resting: { waiting: 1 } })
  await expect(banner).toContainText('1 chat is finishing a step. Nabla restarts after that, in 90 seconds at most.')
  await banner.getByRole('button', { name: 'Cancel' }).click()
  await expect.poll(() => calls(page)).toEqual([['restartNow'], ['cancelRestart']])

  // 취소 뒤에는 오류가 아니라 Update ready 로 돌아간다(붉은 글 없음)
  await push(page, { resting: null, restart: false, error: null })
  await expect(banner).toContainText('Update ready')
  await expect(banner.getByRole('alert')).toHaveCount(0)
  await expect(banner.getByRole('button', { name: 'Update and restart' })).toBeVisible()
})

test('in the update dialog, Stop and update shows Finishing up while resting and calls restartNow and cancelRestart once each', async ({ page }) => {
  await signedIn(page)
  await fakeBridge(page, status({ status: 'downloaded', offered: '0.4.0', progress: 100 }), { holdInstall: true })
  await fakeApi(page, { runs: [{ run_id: 'r-server', structure_name: 'Smoke team' }] })
  await page.goto('/')
  const dialog = await openUpdate(page)
  await expect(dialog.getByTestId('update-stop-runs')).toContainText('Smoke team')
  await dialog.getByRole('button', { name: 'Stop and update' }).click()
  await expect.poll(() => calls(page)).toEqual([['quitAndInstall', { confirmed: { runs: ['r-server'], terminals: [], engine: [], unchecked: 0 } }]])

  await push(page, { resting: { waiting: 2 } })
  await expect(dialog.getByRole('heading', { name: 'Finishing up' })).toBeVisible()
  await expect(dialog).toContainText('2 chats are finishing a step. Nabla restarts after that, in 90 seconds at most.')
  await dialog.getByRole('button', { name: 'Restart now' }).click()
  await expect.poll(() => calls(page)).toEqual([
    ['quitAndInstall', { confirmed: { runs: ['r-server'], terminals: [], engine: [], unchecked: 0 } }],
    ['restartNow'],
  ])

  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await expect.poll(() => calls(page)).toEqual([
    ['quitAndInstall', { confirmed: { runs: ['r-server'], terminals: [], engine: [], unchecked: 0 } }],
    ['restartNow'],
    ['cancelRestart'],
  ])

  await push(page, { resting: null, restart: false, error: null })
  await page.evaluate(() => window.__bridge.releaseInstall({ ok: false, cancelled: true }))
  await expect(dialog.getByRole('heading', { name: 'Nabla 0.4.0 is ready to install' })).toBeVisible()
  await expect(dialog.getByRole('alert')).toHaveCount(0)                            // 취소는 오류가 아니다
  await expect(dialog.getByRole('button', { name: 'Stop and update' })).toBeEnabled()
})

test('an older shell snapshot without resting still works normally in card and dialog', async ({ page }) => {
  await signedIn(page)
  const legacy = { status: 'downloaded', current: '0.3.0', offered: '0.4.0', progress: 100, error: null, checkedAt: null,
    failedAt: null, disabled: false, restart: false, held: null }
  await fakeBridge(page, legacy, { oldShell: true })
  await fakeApi(page)
  await page.goto('/')
  const { banner } = await openCard(page, 'Update ready')
  await expect(banner).toContainText('Update ready')
  await expect(banner.getByRole('button', { name: 'Update and restart' })).toBeVisible()
  await page.keyboard.press('Escape')
  const dialog = await openUpdate(page)
  await expect(dialog.getByRole('heading', { name: 'Nabla 0.4.0 is ready to install' })).toBeVisible()
  await expect(dialog.getByRole('button', { name: 'Restart and update' })).toBeEnabled()
})
