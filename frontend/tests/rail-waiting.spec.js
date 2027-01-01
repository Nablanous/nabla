// 사람의 답을 기다리는 것의 수(D900) - 레일의 Chat 항목이 센다. 이 미리보기에는 엔진이 없어 Chat 의 사이드바도 없으므로 늘 이 자리가 센다(사이드바의 Inbox 줄과
// 나누는 규칙은 engine-chat-views.spec.js 가 잰다). 읽지 않은 소식은 답할 것이 아니라서 세지 않는다. Agent Hub 의 설명과 Runs 줄의 수도 여기서 잰다.
//
// 공용 활동 응답을 스텁한다. 승인 목록은 각 시험이 명시한 것만 세며 숫자·이름은 지어낸 값이다. Run을 누르지 않는다.
import { test, expect } from './nablaTest.js'
import { agentHubTab } from './agentHub.js'
import { expectRosterLoaded, expectWaiting, inboxCount, inboxUnread, needRows, openAccountMenu, openInbox, quietBotChats, quietDecisions, railItem, signedIn, waitingMark } from './frame.js'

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

/** 읽지 않은 소식 `unread` 건과 시작 전 Task `tasks` 건 - 둘 다 총수만 있다. `reads` 에 읽은 횟수를 남긴다 */
async function stubInbox(page, { unread = 0, tasks = 0, reads = {} } = {}) {
  await page.route('**/api/inbox/reports?*', (route) => {
    const counted = new URL(route.request().url()).searchParams.get('state') === 'unread'
    if (counted) reads.unread = (reads.unread || 0) + 1
    return route.fulfill({ json: { reports: [], total: counted ? unread : 0 } })
  })
  await page.route('**/api/tasks?*', (route) => {
    const params = new URL(route.request().url()).searchParams
    const counted = params.get('status') === 'requested' && !params.get('source')       // 시작 전 Task 목록 - 그 총수가 개수다
    if (counted) reads.requested = (reads.requested || 0) + 1
    return route.fulfill({ json: { tasks: [], total: counted ? tasks : 0 } })
  })
}

function watchErrors(page) {
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  return errors
}

const chat = (page) => railItem(page, 'Chat')

// 다른 스펙이 같은 인스턴스에 남긴 봇 대화와 결정이 수에 끼지 않게 한다
test.beforeEach(async ({ page }) => { await quietBotChats(page); await quietDecisions(page) })

test.describe('What waits for you', () => {
  test('is counted on the Chat item, which says it in words and not in its name', async ({ page }) => {
    const errors = watchErrors(page)
    await stubActive(page, [run('rw-1', 'Pipeline', { reviewer: 'waiting', writer: 'running' })])
    await stubInbox(page)
    await page.goto('/')
    await expectWaiting(page, 1)
    await expect(chat(page)).toHaveAccessibleName('Chat')                               // 숫자는 이름에 섞이지 않는다
    await expect(chat(page)).toHaveAccessibleDescription('1 waiting for you')
    await expect(page.getByTestId('rail-live')).toHaveText('1 waiting for you')         // 화면 읽기 프로그램이 듣는 한 줄도 같은 말이다
    expect(errors).toEqual([])
  })

  // 가려진 창에는 프레임이 오지 않는다 - 곁 읽기의 문(D927)이 프레임을 기다리면 그 창을 볼 때까지 아무것도 세지 않고 알리지도 않는다
  test('is counted in a window that gets no frames', async ({ page }) => {
    await page.addInitScript(() => { window.requestAnimationFrame = () => 0 })
    await stubActive(page, [run('rw-0', 'Pipeline', { reviewer: 'waiting' })])
    await stubInbox(page)
    await page.goto('/')
    await expectWaiting(page, 1)
  })

  test('over 99 it reads 99+, and the exact number is in the description', async ({ page }) => {
    await stubActive(page, [])
    await stubInbox(page, { tasks: 510 })
    await page.goto('/')
    const badge = waitingMark(page)
    await expect(badge).toHaveText('99+')
    await expect(badge).toHaveAttribute('data-count', '510')
    await expect(chat(page)).toHaveAccessibleDescription('510 waiting for you')
    const [button, pill] = [await chat(page).boundingBox(), await badge.boundingBox()]
    expect(pill.x).toBeGreaterThan(button.x + 10)                                       // 세 글자도 아이콘(단추 가운데 20px)의 왼쪽 위를 남긴다
  })

  // 읽지 않은 소식만 있을 때 레일에 아무것도 서지 않는다 - 경고처럼 보이는 단추도, 수도 없다(D900)
  test('unread news and running work put no number and no extra button on the rail', async ({ page }) => {
    const errors = watchErrors(page)
    await stubActive(page, [run('rw-2', 'Pipeline', { writer: 'running' })])             // 도는 run 은 있지만 기다리는 노드는 없다
    await stubInbox(page, { unread: 41 })
    await page.goto('/')
    await expectRosterLoaded(page)
    await expect.poll(() => inboxUnread(page)).toBe(true)                               // Chat 의 Inbox 줄은 굵은 글씨로 알린다
    expect(await inboxCount(page)).toBe(0)
    await expect(page.getByTestId('tab-badge')).toHaveCount(0)
    await expect(railItem(page, /needs you/i)).toHaveCount(0)
    await expect(page.getByTestId('rail-live')).toHaveText('')
    expect(errors).toEqual([])
  })

  // 기다림의 수는 Chat 항목과 Inbox 가 센다(TB4, D617) - Agent Hub 에는 표지가 없고(D769) 그 설명이 말한다. Runs 줄의 수는 그대로다
  test('two waiting runs put a count on Runs and no mark on Agent Hub, whose description says it, without changing their names', async ({ page }) => {
    const errors = watchErrors(page)
    await stubActive(page, [
      run('rw-3', 'Pipeline', { reviewer: 'waiting' }),
      run('rw-4', 'Research', { verify: 'waiting' }),
    ])
    await stubInbox(page)
    await signedIn(page)                                               // 끝에서 계정 메뉴의 Runs 줄을 잰다 - 메뉴는 누가 로그인했을 때만 있다(D710)
    await page.goto('/')
    await expectWaiting(page, 2)
    const hub = agentHubTab(page)
    await expect(hub).toBeVisible()                                    // 이름은 숫자가 섞이지 않은 그대로
    await expect(hub.getByTestId('tab-badge')).toHaveCount(0)
    await expect(hub.getByTestId('rail-dot')).toHaveCount(0)
    await expect(hub).toHaveAccessibleDescription(/A run is waiting for your approval/)
    await openAccountMenu(page)
    const runs = page.getByRole('menuitem', { name: 'Runs', exact: true })
    await expect(runs).toBeVisible()
    await expect(runs.getByTestId('tab-badge')).toHaveAttribute('data-count', '2')
    expect(errors).toEqual([])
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
    const times = await stubActive(page, [run('rw-5', 'Pipeline', { reviewer: 'waiting' })])
    const waitCycle = (n) => expect.poll(() => page.evaluate(() => Math.min(window.__settled.runs, window.__settled.approvals))).toBe(n)
    await page.goto('/')
    // 응답 JSON 파싱과 `scheduleActivity()` 의 다음 3초 타이머 등록이 끝난 것을 확인한 뒤 가상 시계를 돌린다
    await waitCycle(1)
    await expect(waitingMark(page)).toBeVisible()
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

  // 권한 요청 하나 · 게이트 하나 · 시작 전 Task 셋 · 시작 승인을 기다리는 봇 대화 하나 - 같은 기다림을 두 번 세지 않고, 세는 일이 읽기를 늘리지 않는다
  test('every kind of request is counted once and the shared poll is not duplicated', async ({ page }) => {
    const errors = watchErrors(page)
    await page.clock.install()
    await page.clock.pauseAt(new Date())
    const reads = { runs: 0, approvals: 0, unread: 0, requested: 0 }
    const permissionRun = run('rw-action', 'Action team', { worker: 'waiting' })
    permissionRun.nodes.worker.reason = 'awaiting_permission'
    await stubActive(page, () => {
      reads.runs += 1
      return [permissionRun, run('rw-gate', 'Review team', { reviewer: 'waiting' })]
    })
    await page.route('**/api/approvals?state=pending', (route) => {
      reads.approvals += 1
      return route.fulfill({ json: [{ id: 'rw-approval', run_id: 'rw-action', node: 'worker', agent: 'codex',
        state: 'pending', categories: ['delete'], action: { tool: 'delete_file' } }] })
    })
    await stubInbox(page, { unread: 2, tasks: 3, reads })
    // beforeEach 의 quietBotChats 뒤에 걸어 이 세션 상태가 먼저 답한다
    await page.route((url) => url.pathname === '/api/session-state', (route) => (route.request().method() === 'GET'
      ? route.fulfill({ json: { sessions: { 'chat:rw-bot': { state: 'Waiting', reason: 'start_approval' } }, worktrees: {}, projects: {} } })
      : route.fallback()))
    await page.goto('/')
    await expectWaiting(page, 6)
    await expect.poll(() => inboxCount(page)).toBe(6)                                   // Chat 사이드바의 Inbox 줄이 읽는 수와 같다
    expect(await inboxUnread(page)).toBe(true)
    expect(reads).toEqual({ runs: 1, approvals: 1, unread: 1, requested: 1 })
    await page.clock.runFor(3100)
    await expect.poll(() => ({ ...reads })).toEqual({ runs: 2, approvals: 2, unread: 2, requested: 2 })
    await openInbox(page)
    await expect(needRows(page, 'agent')).toHaveCount(2)
    const waiting = page.getByTestId('inbox-agents-waiting')
    await needRows(page, 'agent').filter({ hasNotText: 'Delete file' }).click()
    await expect(waiting.getByTestId('agent-waiting-card')).toHaveCount(1)
    await needRows(page, 'agent').filter({ hasText: 'Delete file' }).click()
    await expect(waiting.getByTestId('permission-card')).toContainText('Delete file')   // 날 도구 이름(`delete_file`)이 아니라 사람 말
    await expect(waiting.getByTestId('agent-waiting-card')).toHaveCount(0)              // 오른쪽에는 고른 것 하나만 선다
    expect(errors).toEqual([])
  })

  // 하드 스톱 · 검증 기준선 · 비용 승인 · 깨우기 · 이어받기의 카드는 Inbox 안에만 선다 - Inbox 를 열지 않은 사람도 기다리는 결정이 있는 것을 안다
  test('decisions whose cards live only in the Inbox are counted before anyone opens it', async ({ page }) => {
    const errors = watchErrors(page)
    await stubActive(page, [])
    await stubInbox(page)
    const later = Date.now() / 1000 + 3600
    const hash = (c) => c.repeat(64)
    // beforeEach 의 quietDecisions 뒤에 건다 - 이 목록들이 먼저 답한다
    const lists = {
      '/api/hard-stop-approvals': [{ schema: 1, id: `hsa_${hash('5')}`, kind: 'hard_stop', binding: hash('5'), state: 'pending', created_at: later - 3660, expires_at: later,
        subject: { kind: 'pr', repository: 'example/project', number: 9001, head: '3'.repeat(40) }, reasons_hash: hash('7'),
        reasons: [{ area: 'auth', code: 'protected_path', path: 'backend/example.py', ranges: [] }] }],
      '/api/verification-baseline-approvals': [{ schema: 1, id: `vba_${hash('a')}`, kind: 'verification_baseline', binding: hash('a'), state: 'pending', created_at: later - 3660,
        expires_at: later, subject: { kind: 'verification_baseline', root_run_id: 'rw-root', run_id: 'rw-root', team_id: 'verify_team' }, old_baseline_hash: hash('1'),
        old_baseline_version: 1, new_baseline_hash: hash('2'), changes: [], changes_hash: hash('9') }],
      '/api/pa-wake': { connections: [], events: [], warning: null, alerts: [{ kind: 'host', connection: 'rw-wake', name: 'Hermes', host: 'hooks.example.com' }] },
    }
    await page.route((url) => Object.hasOwn(lists, url.pathname), (route) => route.fulfill({ json: lists[new URL(route.request().url()).pathname] }))
    await page.goto('/')
    await expectWaiting(page, 3)
    await expect.poll(() => inboxCount(page)).toBe(3)
    // Chat 자리의 단추가 곧바로 그리로 간다 - 엔진이 없는 동안 사이드바의 Inbox 줄 대신이다
    const door = page.getByTestId('runtime-chat-inbox')
    await expect(door).toHaveText('Open Inbox3', { timeout: 20_000 })
    await door.click()
    await expect(page.getByTestId('inbox-tab')).toBeVisible()
    await expect(needRows(page)).toHaveCount(3)
    for (const [kind, id] of [['hardStop', 'hard-stop-card'], ['baseline', 'verification-baseline-card'], ['wake', 'wake-card']]) {
      await needRows(page, kind).click()
      await expect(page.getByTestId('inbox-tab').getByTestId(id)).toHaveCount(1)
    }
    expect(errors).toEqual([])
  })
})
