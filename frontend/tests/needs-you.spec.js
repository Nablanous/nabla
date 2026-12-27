// Needs you(ux12-traycer-extras) - 레일의 `Needs you` 항목(수 알약)과 그 팝오버의 이름 목록, 그리고 Agent Hub · Runs 항목의 개수 표지(app-frame AF2 - 옛 사이드바 칸이 항목 +
// 오른쪽 팝오버가 됐다). 목록은 팝오버를 열어야 보이고, 보일 것이 없으면 항목도 없다.
//
// 공용 활동 응답을 스텁한다. 승인 목록은 각 시험이 명시한 것만 세며 숫자·이름은 지어낸 값이다. Run을 누르지 않는다.
import { test, expect } from './nablaTest.js'
import { agentHubTab } from './agentHub.js'
import { accountItem, expectRosterLoaded, inboxCount, openAccountMenu, openRailPopover, quietBotChats, quietDecisions, railItem, signedIn } from './frame.js'

const run = (id, name, nodes) => ({
  run_id: id, structure_id: id, structure_name: name, mode: 'org', query: `query of ${name}`, calls: 1, elapsed: 4,
  active_nodes: [], busy_agents: [], agents: [], done_nodes: 0, total_nodes: Object.keys(nodes).length, says: [],
  nodes: Object.fromEntries(Object.entries(nodes).map(([n, state]) => [n, { state }])),
  waiting: Object.entries(nodes).filter(([, state]) => state === 'waiting').map(([n]) => n),
})

/** `/api/runs/active` 를 스텁하고 요청 시각을 기록한다. `body` 는 함수여도 된다. */
async function stubActive(page, body, times = []) {
  await page.route('**/api/approvals?state=pending', (route) => route.fulfill({ json: [] }))
  await page.route('**/api/runs/active', (route) => {
    times.push(Date.now())
    return route.fulfill({ json: { runs: typeof body === 'function' ? body() : body } })
  })
  return times
}

function watchErrors(page) {
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  return errors
}

const needsYou = (page) => railItem(page, 'Needs you')
/** 계정 항목의 숨은 설명 - 보조 탭(Runs)이 열려 있으면 `Runs is open` (옛 Menu 트리거의 이름 칩을 대신한다) */
const menuSays = (page) => accountItem(page)

// 다른 스펙이 같은 인스턴스에 남긴 봇 대화가 Inbox 의 Bot chats 구역과 레일의 수에 끼지 않게 한다(D654 - 그 수가 봇 대화의 기다림을 센다)
test.beforeEach(async ({ page }) => { await quietBotChats(page); await quietDecisions(page) })

test.describe('Needs you', () => {
  test('a waiting run is listed by name and opens in Runs', async ({ page }) => {
    const errors = watchErrors(page)
    await stubActive(page, [run('ny-1', 'Pipeline', { reviewer: 'waiting', writer: 'running' })])
    await signedIn(page)                                               // 끝에서 계정 항목의 설명을 잰다 - 얼굴은 누가 로그인했을 때만 선다(D710)
    await page.goto('/')
    const popover = await openRailPopover(page, 'Needs you')
    const block = popover.getByTestId('needs-you')
    await expect(block).toBeVisible()
    const item = block.getByTestId('needs-you-item')
    await expect(item).toHaveCount(1)
    await expect(item).toContainText('Pipeline · Reviewer')
    await expect(item).toHaveAttribute('data-run-id', 'ny-1')
    await item.click()
    // 고르면 팝오버는 닫히고 Runs 로 간다 - Runs 는 보조 탭이라 계정 항목의 알약 · 설명이 열려 있는 탭 이름을 말한다
    await expect(popover).toHaveCount(0)
    await expect(menuSays(page)).toHaveAccessibleDescription('Runs is open')
    await expect(menuSays(page)).toHaveAccessibleName('Account')
    expect(errors).toEqual([])
  })

  test('the item carries the count and says it in words, not in its name', async ({ page }) => {
    await stubActive(page, [run('ny-c', 'Pipeline', { reviewer: 'waiting' })])
    await page.goto('/')
    await expect(needsYou(page)).toBeVisible()
    await expect(needsYou(page).getByTestId('tab-badge')).toHaveAttribute('data-count', '1')
    await expect(needsYou(page)).toHaveAccessibleName('Needs you')                      // 숫자는 이름에 섞이지 않는다
    await expect(needsYou(page)).toHaveAccessibleDescription('1 waiting for you')
    await expect(needsYou(page)).toHaveAttribute('data-testid', 'needs-you-trigger')
    await expect(needsYou(page)).toHaveAttribute('aria-haspopup', 'dialog')
    await expect(needsYou(page)).toHaveAttribute('aria-expanded', 'false')
  })

  test('a number over 99 reads 99+, and the exact one is in the description', async ({ page }) => {
    await stubActive(page, [])
    await page.route('**/api/tasks?*', (route) => route.fulfill({ json: { tasks: [], total: 0 } }))
    await page.route('**/api/inbox/reports?*', (route) => route.fulfill({
      json: { reports: [], total: new URL(route.request().url()).searchParams.get('state') === 'unread' ? 510 : 0 } }))
    await page.goto('/')
    const badge = needsYou(page).getByTestId('tab-badge')
    await expect(badge).toHaveText('99+')
    await expect(badge).toHaveAttribute('data-count', '510')
    await expect(needsYou(page)).toHaveAccessibleDescription('510 unread reports')
    const [button, pill] = [await needsYou(page).boundingBox(), await badge.boundingBox()]
    expect(pill.x).toBeGreaterThan(button.x + 10)                                       // 세 글자도 아이콘(단추 가운데 20px)의 왼쪽 위를 남긴다
  })

  test('nothing waiting renders nothing', async ({ page }) => {
    const errors = watchErrors(page)
    await stubActive(page, [run('ny-2', 'Pipeline', { writer: 'running' })])   // 도는 run 은 있지만 기다리는 노드는 없다
    const read = page.waitForResponse('**/api/runs/active')
    await page.goto('/')
    await read
    await expectRosterLoaded(page)
    await expect(needsYou(page)).toHaveCount(0)
    await expect(page.getByTestId('needs-you-trigger')).toHaveCount(0)
    await expect(page.getByTestId('needs-you')).toHaveCount(0)
    await expect(page.getByTestId('tab-badge')).toHaveCount(0)
    expect(errors).toEqual([])
  })

  // 기다림의 수는 Needs you 와 Inbox 가 센다(TB4, D617) - Agent Hub 에는 표지가 없고(D769) 그 설명이 말한다. Runs 줄의 수는 그대로다
  test('two waiting runs put a count on Runs and no mark on Agent Hub, whose description says it, without changing their names', async ({ page }) => {
    const errors = watchErrors(page)
    await stubActive(page, [
      run('ny-3', 'Pipeline', { reviewer: 'waiting' }),
      run('ny-4', 'Research', { verify: 'waiting' }),
    ])
    await signedIn(page)                                               // 끝에서 계정 메뉴의 Runs 줄을 잰다 - 메뉴는 누가 로그인했을 때만 있다(D710)
    await page.goto('/')
    const popover = await openRailPopover(page, 'Needs you')
    await expect(popover.getByTestId('needs-you-item')).toHaveCount(2)
    await expect(needsYou(page).getByTestId('tab-badge')).toHaveAttribute('data-count', '2')
    await page.keyboard.press('Escape')
    await expect(popover).toHaveCount(0)
    const build = agentHubTab(page)
    await expect(build).toBeVisible()                                  // 이름은 숫자가 섞이지 않은 그대로
    await expect(build.getByTestId('tab-badge')).toHaveCount(0)
    await expect(build.getByTestId('rail-dot')).toHaveCount(0)
    await expect(build).toHaveAccessibleDescription(/A run is waiting for your approval/)
    await openAccountMenu(page)
    const runs = page.getByRole('menuitem', { name: 'Runs', exact: true })
    await expect(runs).toBeVisible()
    await expect(runs.getByTestId('tab-badge')).toHaveAttribute('data-count', '2')
    expect(errors).toEqual([])
  })

  test('more than four waiting runs show four rows and a more line that opens Runs', async ({ page }) => {
    await stubActive(page, Array.from({ length: 6 }, (_, i) => run(`ny-m${i}`, `Team ${i}`, { n: 'waiting' })))
    await signedIn(page)                                               // 끝에서 계정 항목의 설명을 잰다 - 얼굴은 누가 로그인했을 때만 선다(D710)
    await page.goto('/')
    const popover = await openRailPopover(page, 'Needs you')
    await expect(popover.getByTestId('needs-you-item')).toHaveCount(4)
    const more = popover.getByTestId('needs-you-more')
    await expect(more).toHaveText('+2 more')
    await more.click()
    await expect(menuSays(page)).toHaveAccessibleDescription('Runs is open')
    await expect(popover).toHaveCount(0)
  })

  test('activity is still read once per interval', async ({ page }) => {
    await page.clock.install()
    await page.clock.pauseAt(new Date())
    await page.addInitScript(() => {
      const origFetch = window.fetch
      window.__settled = { runs: 0, approvals: 0 }
      window.fetch = function patchedFetch(input, init) {
        const url = typeof input === 'string' ? input : input?.url || ''
        const key = url.includes('/api/runs/active') ? 'runs'
          : url.includes('/api/approvals') ? 'approvals' : null
        const promise = origFetch.call(this, input, init)
        if (!key) return promise
        return promise.then((res) => {
          for (const method of ['json', 'text']) {
            const orig = res[method]
            res[method] = function patchedBody(...args) {
              return orig.apply(this, args).finally(() => {
                // 본문 파싱 완료 뒤 후속 마이크로태스크(`Promise.allSettled` · `scheduleActivity`)가 끝난 다음 턴에 센다
                const ch = new MessageChannel()
                ch.port1.onmessage = () => { ch.port1.close(); ch.port2.close(); window.__settled[key] += 1 }
                ch.port2.postMessage(null)
              })
            }
          }
          return res
        })
      }
    })
    const times = await stubActive(page, [run('ny-5', 'Pipeline', { reviewer: 'waiting' })])
    const waitCycle = (n) => expect.poll(() => page.evaluate(() => Math.min(window.__settled.runs, window.__settled.approvals))).toBe(n)
    await page.goto('/')
    // 응답 JSON 파싱과 `scheduleActivity()` 의 다음 3초 타이머 등록이 끝난 것을 확인한 뒤 가상 시계를 돌린다
    await waitCycle(1)
    await expect(needsYou(page)).toBeVisible()
    // 3초 주기 - 처음 한 번 뒤 2.5초 안에는 다시 부르지 않고, 3초마다 정확히 한 번씩(총 7.5초에 3번) 읽는다
    expect(times.length).toBe(1)
    await page.clock.runFor(2500)
    expect(times.length).toBe(1)
    await page.clock.runFor(600)
    await waitCycle(2)
    expect(times.length).toBe(2)
    await page.clock.runFor(2500)
    expect(times.length).toBe(2)
    await page.clock.runFor(1900)
    await waitCycle(3)
    expect(times.length).toBe(3)
  })

  test('pending actions and Inbox counts coexist without duplicating the shared poll', async ({ page }) => {
    const errors = watchErrors(page)
    await page.clock.install()
    await page.clock.pauseAt(new Date())
    const reads = { runs: 0, approvals: 0, unread: 0, requested: 0 }
    const permissionRun = run('ny-action', 'Action team', { worker: 'waiting' })
    permissionRun.nodes.worker.reason = 'awaiting_permission'
    await stubActive(page, () => {
      reads.runs += 1
      return [permissionRun, run('ny-gate', 'Review team', { reviewer: 'waiting' })]
    })
    await page.route('**/api/approvals?state=pending', (route) => {
      reads.approvals += 1
      return route.fulfill({ json: [{ id: 'ny-approval', run_id: 'ny-action', node: 'worker', agent: 'codex',
        state: 'pending', categories: ['delete'], action: { tool: 'delete_file' } }] })
    })
    await page.route('**/api/inbox/reports?*', (route) => {
      const unread = new URL(route.request().url()).searchParams.get('state') === 'unread'
      if (unread) reads.unread += 1
      return route.fulfill({ json: { reports: [], total: unread ? 2 : 0 } })
    })
    await page.route('**/api/tasks?*', (route) => {
      const params = new URL(route.request().url()).searchParams
      const count = params.get('status') === 'requested' && !params.get('source')        // 시작 전 Task 목록 - 그 총수가 개수다
      if (count) reads.requested += 1
      return route.fulfill({ json: { tasks: [], total: count ? 3 : 0 } })
    })
    await page.goto('/')
    const popover = await openRailPopover(page, 'Needs you')
    const block = popover.getByTestId('needs-you')
    await expect(block.getByTestId('needs-you-item')).toHaveCount(2)
    await expect(block.locator('[aria-live="polite"]')).toHaveText('7')
    await expect(needsYou(page).getByTestId('tab-badge')).toHaveAttribute('data-count', '7')
    await expect(block.getByTestId('needs-you-inbox')).toHaveText('2 unread reports · 3 tasks not started')
    // Inbox 의 수(D660 - 엔진 사이드바의 Inbox 줄)는 기다리는 에이전트(권한 요청 하나 · 게이트 하나)까지 센다(TB4, D617) - Needs you 와 같은 7 이고, 같은 기다림을 그 수 안에서 두 번 세지 않는다
    await expect.poll(() => inboxCount(page)).toBe(7)
    expect(reads).toEqual({ runs: 1, approvals: 1, unread: 1, requested: 1 })           // 팝오버를 여는 것은 읽기를 늘리지 않는다
    await expect(block.getByTestId('needs-you-item').filter({ hasText: 'Worker' })).toHaveText('Codex · Worker')      // 카드와 같은 이름이다(id 가 아니다)
    await block.getByTestId('needs-you-item').filter({ hasText: 'Worker' }).click()
    const pending = page.getByRole('dialog', { name: 'Pending actions' })
    await expect(pending.getByTestId('permission-card')).toContainText('Delete file')       // 날 도구 이름(`delete_file`)이 아니라 사람 말
    await expect(block.getByTestId('needs-you-inbox')).toBeVisible()
    await page.clock.runFor(3100)
    await expect.poll(() => ({ ...reads })).toEqual({ runs: 2, approvals: 2, unread: 2, requested: 2 })
    await pending.getByRole('button', { name: 'Close pending actions' }).click()
    await block.getByTestId('needs-you-inbox').click()
    await expect(page.getByTestId('inbox-tab')).toBeVisible()
    await expect(popover).toHaveCount(0)
    expect(errors).toEqual([])
  })

  // 레일의 Inbox 항목이 걷힌 뒤(D660 6) 엔진이 꺼진 동안 시작 승인을 기다리는 봇 대화(D587)를 셸에서 세는 자리는 Needs you 뿐이다 - 세션 상태(WP22)의 기다림을
  // 제 줄로 세고, 그 수는 엔진 줄의 Inbox 수(옛 레일 알약)와 같다. 줄을 누르면 Inbox 로 간다(엔진이 틀에 서지 않은 미리보기라 전체 화면의 Inbox 다)
  test('a bot chat waiting for start approval is counted with its own row, and the row opens the Inbox', async ({ page }) => {
    const errors = watchErrors(page)
    await stubActive(page, [])
    await page.route('**/api/inbox/reports?*', (route) => {
      const unread = new URL(route.request().url()).searchParams.get('state') === 'unread'
      return route.fulfill({ json: { reports: [], total: unread ? 2 : 0 } })
    })
    await page.route('**/api/tasks?*', (route) => {
      const params = new URL(route.request().url()).searchParams
      return route.fulfill({ json: { tasks: [], total: params.get('status') === 'requested' && !params.get('source') ? 3 : 0 } })
    })
    // beforeEach 의 quietBotChats 뒤에 걸어 이 세션 상태가 먼저 답한다 - 봇 대화 하나가 지시의 시작 승인을 기다린다
    await page.route((url) => url.pathname === '/api/session-state', (route) => (route.request().method() === 'GET'
      ? route.fulfill({ json: { sessions: { 'chat:ny-bot': { state: 'Waiting', reason: 'start_approval' } }, worktrees: {}, projects: {} } })
      : route.fallback()))
    await page.goto('/')
    const popover = await openRailPopover(page, 'Needs you')
    const block = popover.getByTestId('needs-you')
    await expect(block.getByTestId('needs-you-bot-chats')).toHaveText('1 bot chat to approve')
    await expect(block.getByTestId('needs-you-inbox')).toHaveText('2 unread reports · 3 tasks not started')
    await expect(block.locator('[aria-live="polite"]')).toHaveText('6')                   // 보고 2 + Task 3 + 봇 대화 1
    await expect(needsYou(page).getByTestId('tab-badge')).toHaveAttribute('data-count', '6')
    await expect.poll(() => inboxCount(page)).toBe(6)                                     // 엔진 줄의 Inbox 수와 같다
    await block.getByTestId('needs-you-bot-chats').click()
    await expect(page.getByTestId('inbox-tab')).toBeVisible()
    await expect(popover).toHaveCount(0)
    expect(errors).toEqual([])
  })

  // 하드 스톱 · 검증 기준선 · 비용 승인 · 깨우기 · 이어받기의 카드는 Inbox 안에만 선다 - Inbox 를 열지 않은 사람도 기다리는 결정이 있는 것을 안다
  test('decisions whose cards live only in the Inbox are counted before anyone opens it', async ({ page }) => {
    const errors = watchErrors(page)
    await stubActive(page, [])
    await page.route('**/api/inbox/reports?*', (route) => route.fulfill({ json: { reports: [], total: 0 } }))
    await page.route('**/api/tasks?*', (route) => route.fulfill({ json: { tasks: [], total: 0 } }))
    const later = Date.now() / 1000 + 3600
    const hash = (c) => c.repeat(64)
    // beforeEach 의 quietDecisions 뒤에 건다 - 이 목록들이 먼저 답한다
    const lists = {
      '/api/hard-stop-approvals': [{ schema: 1, id: `hsa_${hash('5')}`, kind: 'hard_stop', binding: hash('5'), state: 'pending', created_at: later - 3660, expires_at: later,
        subject: { kind: 'pr', repository: 'example/project', number: 9001, head: '3'.repeat(40) }, reasons_hash: hash('7'),
        reasons: [{ area: 'auth', code: 'protected_path', path: 'backend/example.py', ranges: [] }] }],
      '/api/verification-baseline-approvals': [{ schema: 1, id: `vba_${hash('a')}`, kind: 'verification_baseline', binding: hash('a'), state: 'pending', created_at: later - 3660,
        expires_at: later, subject: { kind: 'verification_baseline', root_run_id: 'ny-root', run_id: 'ny-root', team_id: 'verify_team' }, old_baseline_hash: hash('1'),
        old_baseline_version: 1, new_baseline_hash: hash('2'), changes: [], changes_hash: hash('9') }],
      '/api/pa-wake': { connections: [], events: [], warning: null, alerts: [{ kind: 'host', connection: 'ny-wake', name: 'Hermes', host: 'hooks.example.com' }] },
    }
    await page.route((url) => Object.hasOwn(lists, url.pathname), (route) => route.fulfill({ json: lists[new URL(route.request().url()).pathname] }))
    await page.goto('/')
    await expect(needsYou(page).getByTestId('tab-badge')).toHaveAttribute('data-count', '3')
    await expect.poll(() => inboxCount(page)).toBe(3)                                     // 엔진 줄의 Inbox 수와 같다
    const popover = await openRailPopover(page, 'Needs you')
    const block = popover.getByTestId('needs-you')
    await expect(block.getByTestId('needs-you-decisions')).toHaveText('3 decisions waiting')
    await block.getByTestId('needs-you-decisions').click()
    await expect(page.getByTestId('inbox-tab')).toBeVisible()
    await expect(popover).toHaveCount(0)
    for (const id of ['hard-stop-card', 'verification-baseline-card', 'wake-card']) await expect(page.getByTestId('inbox-tab').getByTestId(id)).toHaveCount(1)
    expect(errors).toEqual([])
  })

  // 팝오버 몸통이 portal 로 연 `Pending actions` 창은 DOM 으로는 팝오버 밖이다. 창을 팝오버의 안쪽으로 세지 않으면 창 안의 첫 누름이 팝오버를 닫고 몸통과 함께 창도 사라진다.
  test('the Pending actions window belongs to the popover: a press in it keeps the list, and Esc closes the window first and the popover second', async ({ page }) => {
    const permissionRun = run('ny-win', 'Window team', { worker: 'waiting' })
    permissionRun.nodes.worker.reason = 'awaiting_permission'
    await stubActive(page, [permissionRun])
    await page.route('**/api/approvals?state=pending', (route) => route.fulfill({ json: [{ id: 'ny-win-approval', run_id: 'ny-win', node: 'worker', agent: 'codex',
      state: 'pending', categories: ['delete'], action: { tool: 'delete_file' } }] }))
    await page.goto('/')
    const popover = await openRailPopover(page, 'Needs you')
    const block = popover.getByTestId('needs-you')
    await block.getByTestId('needs-you-item').click()
    const pending = page.getByRole('dialog', { name: 'Pending actions' })
    await expect(pending).toBeVisible()
    await pending.getByRole('heading', { name: 'Pending actions' }).click()             // 창 안을 눌러도
    await expect(pending).toBeVisible()
    await expect(block).toBeVisible()                                                   // 팝오버 몸통은 그대로다
    await page.keyboard.press('Escape')                                                 // 첫 Esc 는 맨 위 한 겹 - 창만 닫는다
    await expect(pending).toHaveCount(0)
    await expect(block).toBeVisible()
    await page.keyboard.press('Escape')                                                 // 둘째가 팝오버를 닫는다
    await expect(popover).toHaveCount(0)
    await expect(needsYou(page)).toBeFocused()                                          // 포커스는 트리거로 돌아온다
  })

  // 항목은 자기 팝오버가 열려 있는 동안에는 보일 것이 없어도 남고(몸통은 머리와 0), 닫히면 사라진다. 다시 서도 팝오버가 저절로 열리지 않고, 포커스를 쥔 항목이 사라져도
  // 포커스가 문서로 떨어지지 않는다.
  test('an emptied list stays while it is open, goes when it is closed and does not reopen by itself', async ({ page }) => {
    let runs = [run('ny-v', 'Vanish', { reviewer: 'waiting' })]
    await stubActive(page, () => runs)
    await page.goto('/')
    const popover = await openRailPopover(page, 'Needs you')
    await expect(popover.getByTestId('needs-you-item')).toHaveCount(1)
    runs = []
    await expect(popover.locator('[aria-live="polite"]')).toHaveText('0', { timeout: 9000 })       // 다음 읽기에서 비었다
    await expect(popover.getByTestId('needs-you-item')).toHaveCount(0)
    await expect(needsYou(page)).toBeVisible()                                          // 열려 있는 동안은 남는다
    await expect(needsYou(page)).toHaveAttribute('aria-expanded', 'true')
    await page.keyboard.press('Escape')
    await expect(needsYou(page)).toHaveCount(0)                                         // 닫히면 사라진다
    await expect(popover).toHaveCount(0)
    // 같은 순번의 항목이 포커스를 받는다 - 계정이 있으면 고리 위의 계정 줄 화살표, 없으면 고리다
    await expect.poll(() => page.evaluate(() => document.activeElement?.getAttribute('data-testid') ?? '')).toMatch(/^(usage-strip-toggle|sidebar-usage-trigger)$/)
    runs = [run('ny-v2', 'Back', { reviewer: 'waiting' })]
    await expect(needsYou(page)).toBeVisible({ timeout: 9000 })
    await expect(needsYou(page)).toHaveAttribute('aria-expanded', 'false')              // 다시 서도 저절로 열리지 않는다
    await expect(page.getByTestId('needs-you')).toHaveCount(0)
  })
})
