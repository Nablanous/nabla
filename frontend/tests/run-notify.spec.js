// 완료 · 실패 알림(ux12-traycer-extras) — 창이 포커스를 잃은 사이에 끝나거나 막힌 run 을 브라우저 알림으로 알린다.
//
// 실제 OS 알림과 소리는 띄우지 않는다: `Notification` · `AudioContext` · `document.hasFocus` · `visibilityState` 를 `addInitScript` 로 가짜로
// 바꾸고 `/api/runs/active` 와 끝난 run 의 읽기만 스텁한다. 활동은 3초에 한 번 읽히므로 사건은 한 주기 뒤에 온다.
// "활동의 첫 읽기(기준선)가 끝났다" 는 기다림은 도는 run 이 있을 때 레일 Agent Hub 항목의 설명에 서는 글이다.
import { test, expect } from './nablaTest.js'
import { expectRosterLoaded, railItem, waitingMark } from './frame.js'

const activityRead = (page) => expect(railItem(page, 'Agent Hub')).toHaveAccessibleDescription(/A run is /)

const run = (id, name, nodes = { n: 'running' }) => ({
  run_id: id, structure_id: id, structure_name: name, mode: 'org', query: `query of ${name}`, calls: 1, elapsed: 5,
  active_nodes: [], busy_agents: [], agents: [], done_nodes: 0, total_nodes: Object.keys(nodes).length, says: [],
  nodes: Object.fromEntries(Object.entries(nodes).map(([n, state]) => [n, { state, agent_id: `agent-${n}` }])),
  waiting: Object.entries(nodes).filter(([, state]) => state === 'waiting').map(([n]) => n),
})

/** 가짜 환경 + 스텁. `state.runs` 와 `state.statuses` 를 테스트가 바꾼다. */
async function setup(page, { perm = 'granted', grant = true, focused = false, visible = true, storage = {} } = {}) {
  await page.clock.install()
  const state = { runs: [], statuses: {}, polls: [] }   // polls — `/api/runs/active` 요청 시각(숨은 창 읽기 검사가 센다)
  await page.addInitScript((cfg) => {
    for (const [k, v] of Object.entries(cfg.storage)) localStorage.setItem(k, v)
    window.__notices = []
    window.__asked = 0
    window.__chimes = 0
    window.__perm = cfg.perm
    window.__focused = cfg.focused
    window.__visible = cfg.visible
    window.Notification = class {
      constructor(title, opts) { window.__notices.push({ title, body: opts && opts.body, tag: opts && opts.tag }); this.onclick = null }
      close() {}
      static get permission() { return window.__perm }
      static async requestPermission() { window.__asked += 1; window.__perm = cfg.grant ? 'granted' : 'denied'; return window.__perm }
    }
    window.AudioContext = class {
      constructor() { this.state = 'running'; this.currentTime = 0; this.destination = {} }
      resume() {}
      createOscillator() { window.__chimes += 1; return { frequency: {}, connect() {}, start() {}, stop() {} } }
      createGain() { return { gain: { setValueAtTime() {}, linearRampToValueAtTime() {}, exponentialRampToValueAtTime() {} }, connect() {} } }
    }
    document.hasFocus = () => window.__focused
    Object.defineProperty(document, 'visibilityState', { get: () => (window.__visible ? 'visible' : 'hidden'), configurable: true })
  }, { perm, grant, focused, visible, storage })
  await page.route('**/api/runs/active', (route) => { state.polls.push(Date.now()); return route.fulfill({ json: { runs: state.runs } }) })
  await page.route(/\/api\/runs\/rn-[\w-]+$/, (route) => {
    const id = route.request().url().split('/').pop()
    return route.fulfill({ json: { run_id: id, status: state.statuses[id] || 'completed' } })
  })
  return state
}

const notices = (page) => page.evaluate(() => window.__notices.map((n) => ({ title: n.title, body: n.body })))
const count = (page) => page.evaluate(() => window.__notices.length)
const POLL = 3600   // 한 주기(3초) + 여유
const nextPoll = (page) => page.waitForResponse('**/api/runs/active')
const afterPaint = (target) => target.evaluate(() => new Promise((resolve) => {
  requestAnimationFrame(() => requestAnimationFrame(resolve))
}))
async function pollConsumed(response) {
  await response.finished()
  // 브라우저가 응답을 읽고 다음 화면을 그릴 기회를 준다.
  await afterPaint(response.frame())
}

function watchErrors(page) {
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  return errors
}

test.describe('Run notifications', () => {
  test('a finished run notifies only when the window has lost focus', async ({ page }) => {
    const errors = watchErrors(page)
    const state = await setup(page, { focused: true })
    state.runs = [run('rn-a', 'Alpha')]
    await page.goto('/')
    await activityRead(page)          // 첫 읽기(기준선)가 끝났다
    const nextRun = page.waitForResponse('**/api/runs/rn-a')
    state.runs = []                                                      // 포커스가 있는 동안 끝났다 → 알리지 않는다
    await pollConsumed(await nextRun)
    expect(await count(page)).toBe(0)
    await page.evaluate(() => { window.__focused = false })
    state.runs = [run('rn-b', 'Beta')]
    await activityRead(page)
    state.runs = []                                                      // 포커스를 잃은 사이에 끝났다 → 알린다
    await expect.poll(() => count(page), { timeout: 9000 }).toBe(1)
    expect(await notices(page)).toEqual([{ title: 'Run finished', body: 'Beta' }])
    expect(errors).toEqual([])
  })

  test('a failed run says Run failed and a stopped run says nothing', async ({ page }) => {
    const state = await setup(page)
    state.statuses = { 'rn-f': 'failed', 'rn-s': 'stopped' }
    state.runs = [run('rn-f', 'Broken'), run('rn-s', 'Stopped by hand')]
    await page.goto('/')
    await activityRead(page)
    const stopped = page.waitForResponse('**/api/runs/rn-s')
    state.runs = []
    await expect.poll(() => count(page), { timeout: 9000 }).toBe(1)
    await pollConsumed(await stopped)
    expect(await notices(page)).toEqual([{ title: 'Run failed', body: 'Broken' }])
  })

  test('a node that starts waiting notifies once and keeps waiting without another one', async ({ page }) => {
    const state = await setup(page)
    state.runs = [run('rn-w', 'Gate team', { reviewer: 'running' })]
    await page.goto('/')
    await activityRead(page)
    state.runs = [run('rn-w', 'Gate team', { reviewer: 'waiting' })]
    await expect.poll(() => count(page), { timeout: 9000 }).toBe(1)
    expect(await notices(page)).toEqual([{ title: 'Needs you', body: 'Gate team · Reviewer' }])
    // 같은 노드가 기다리는 상태를 두 번 더 읽어도 새 알림은 없다.
    await pollConsumed(await nextPoll(page))
    await pollConsumed(await nextPoll(page))
    expect(await count(page)).toBe(1)
  })

  test('a run already running or waiting at page load is not a notification', async ({ page }) => {
    const state = await setup(page)
    state.runs = [run('rn-p', 'Already there', { reviewer: 'waiting' })]
    await page.goto('/')
    await expect(waitingMark(page)).toBeVisible()
    await pollConsumed(await nextPoll(page))
    expect(await count(page)).toBe(0)
  })

  // 숨은 창 읽기는 **권한 granted 이고 알림이 켜졌을 때만** 이어진다 — 아니면 숨은 동안 폴링은 쉰다(AGENTS.md 의 "숨은 탭에서 쉰다"). 조건을 넓히는 변이
  // (권한이나 설정을 안 보고 깨움)에 빨개져야 한다.
  for (const [name, opts] of [
    ['permission default', { perm: 'default' }],
    ['permission denied', { perm: 'denied' }],
    ['notifications switched off', { storage: { 'nabla.notify': 'off' } }],
  ]) {
    test(`a hidden window does not read activity while ${name}`, async ({ page }) => {
      const state = await setup(page, { visible: false, ...opts })
      await page.goto('/')
      await expectRosterLoaded(page)
      // 숨은 상태에서 실제 폴링 타이머 두 주기를 넘긴다.
      await page.clock.runFor(POLL * 2 + 500)
      await afterPaint(page)
      expect(state.polls).toEqual([])
    })
  }

  test('a hidden window reads activity every interval while permission is granted and notifications are on', async ({ page }) => {
    const state = await setup(page, { visible: false })
    await page.goto('/')
    await expect.poll(() => state.polls.length, { timeout: 9000 }).toBeGreaterThanOrEqual(2)
    const gaps = state.polls.slice(1).map((t, i) => t - state.polls[i])
    expect(Math.min(...gaps)).toBeGreaterThan(2000)                      // 3초 주기 — 새 읽기 종류도 더 잦은 읽기도 아니다
    // 끄면 다시 쉰다 — 팔레트 동작으로 알림을 끈 뒤에는 더 읽지 않는다
    await page.keyboard.press('Control+k')
    await page.getByTestId('palette-input').fill('run notifications')
    await page.getByTestId('palette-item').first().click()
    await expect.poll(() => page.evaluate(() => localStorage.getItem('nabla.notify'))).toBe('off')
    const after = state.polls.length
    await page.waitForTimeout(POLL * 2) // 실제 응답과 후속 타이머 등록까지 두 주기를 관찰한다.
    expect(state.polls.length - after).toBeLessThanOrEqual(1)             // 진행 중이던 읽기 하나까지만
  })

  test('a hidden window keeps reading activity so a run that ends meanwhile is announced', async ({ page }) => {
    const state = await setup(page, { visible: false })
    state.runs = [run('rn-h', 'Behind windows')]
    await page.goto('/')
    await activityRead(page)          // 숨은 창에서도 첫 읽기가 끝났다(기준선)
    state.runs = []
    await expect.poll(() => count(page), { timeout: 9000 }).toBe(1)
    expect(await notices(page)).toEqual([{ title: 'Run finished', body: 'Behind windows' }])
  })

  test('the sound follows its own switch', async ({ page }) => {
    const state = await setup(page)
    state.runs = [run('rn-1', 'Loud')]
    await page.goto('/')
    await activityRead(page)
    state.runs = []
    await expect.poll(() => count(page), { timeout: 9000 }).toBe(1)
    expect(await page.evaluate(() => window.__chimes)).toBe(2)           // 두 음
  })

  test('with the sound off the notification still arrives and nothing plays', async ({ page }) => {
    const state = await setup(page, { storage: { 'nabla.notify.sound': 'off' } })
    state.runs = [run('rn-2', 'Quiet')]
    await page.goto('/')
    await activityRead(page)
    state.runs = []
    await expect.poll(() => count(page), { timeout: 9000 }).toBe(1)
    expect(await page.evaluate(() => window.__chimes)).toBe(0)
  })

  test('notifications switched off say nothing', async ({ page }) => {
    const state = await setup(page, { storage: { 'nabla.notify': 'off' } })
    state.runs = [run('rn-3', 'Silent')]
    await page.goto('/')
    await activityRead(page)
    state.runs = []
    await pollConsumed(await nextPoll(page))
    expect(await count(page)).toBe(0)
    await expect(page.getByTestId('notify-allow')).toHaveCount(0)        // 꺼져 있으면 권한도 묻지 않는다
  })

  test('permission is asked only from the rail item and a refusal says so and is not asked again', async ({ page }) => {
    await setup(page, { perm: 'default', grant: false })
    await page.goto('/')
    const allow = page.getByTestId('notify-allow')
    await expect(allow).toBeVisible()
    await expect(allow).toHaveAccessibleName('Allow run notifications')   // 레일 항목 - 글자 없이 이름이 `aria-label` 이다
    await expect(allow.getByTestId('rail-dot')).toHaveCount(0)            // 서 있는 것이 곧 할 말이라 표지를 얹지 않는다(D769)
    await expect(allow).toHaveAccessibleDescription(/Get a notification when a run finishes, fails or needs you/)
    expect(await page.evaluate(() => window.__asked)).toBe(0)            // 클릭 전에는 묻지 않았다
    await allow.click()
    await expect(page.getByTestId('toast')).toHaveText(/Notifications are blocked in this browser/)
    await expect(allow).toHaveCount(0)
    expect(await page.evaluate(() => window.__asked)).toBe(1)
    await page.reload()
    await expectRosterLoaded(page)
    await expect(page.getByTestId('notify-allow')).toHaveCount(0)        // 다시 묻지 않는다(asked 가 남는다)
  })

  test('granting from the item removes it and starts announcing', async ({ page }) => {
    const state = await setup(page, { perm: 'default', grant: true })
    state.runs = [run('rn-4', 'After consent')]
    await page.goto('/')
    await page.getByTestId('notify-allow').click()
    await expect(page.getByTestId('notify-allow')).toHaveCount(0)
    await expect(page.getByTestId('toast')).toHaveCount(0)
    await activityRead(page)
    state.runs = []
    await expect.poll(() => count(page), { timeout: 9000 }).toBe(1)
  })

  test('denied permission shows no item and sends nothing', async ({ page }) => {
    const state = await setup(page, { perm: 'denied' })
    state.runs = [run('rn-5', 'Nobody asked')]
    await page.goto('/')
    await activityRead(page)
    state.runs = []
    await pollConsumed(await nextPoll(page))
    expect(await count(page)).toBe(0)
    await expect(page.getByTestId('notify-allow')).toHaveCount(0)
  })
})
