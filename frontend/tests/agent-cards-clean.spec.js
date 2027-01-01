// Agent Hub 가 에이전트의 상태를 언제 다시 읽는가(S7 · D198), 카드에 오르지 않는 것(D703 · D769), 그리고 에이전트의 상세 안에서 하는 로그인(D699 1).
// 서버 fresh(`?fresh=1`)는 벤더의 CLI 를 띄워 로그인을 다시 확인하는 비싼 읽기다 - 사람이 누른 Rescan 과 로그인 중인 한 편만 청하고, 포커스 · 60초 폴링 · 시험 뒤의 읽기는 서버의 캐시를 지난다.
// 카드의 모양은 hub-cards.spec.js, 상태 낱말은 agent-status-dot.spec.js, 로그인 카드의 승인 단계는 settings-account-signin.spec.js 가 잰다.
// 로스터 · 상태 · 로그인 API 와 로그인 터미널(스트림)이 모두 스텁이다. 실제 터미널 · 계정 · 모델을 건드리지 않는다(`login-terminal.js`, D474).
import { test, expect } from './nablaTest.js'
import { backToHub, openAgentCard, routinesTab } from './agentHub.js'
import { specialized } from './agentHubFixtures.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { stubLoginTerminal } from './login-terminal.js'

// 특화 에이전트 넷은 로그인의 네 형편이다. 기본 공급자는 홈에 카드가 없어도(D769) 상태는 함께 읽는다 - 빈 줄이 그것을 본다
const ROSTER = [
  { id: 'claude-code', name: 'Claude Code', harness_id: 'claude', runtime: 'cli', engine: { command: 'claude', model_id: 'claude-code' }, agent_class: 'base' },
  specialized('signed-in', 'Release notes', 'claude'), specialized('signed-out', 'Bug triage', 'codex'),
  specialized('unknown-login', 'Trend scout', 'grok'), specialized('no-login', 'Local helper', 'kimi'),
]
const CARDS = ROSTER.slice(1)
const LINES = { 'signed-in': 'Claude Opus 4.8', 'signed-out': 'GPT-5.6 Codex', 'unknown-login': 'Grok 4.5', 'no-login': 'Kimi K3' }
const PAGE = [['auth.example.test', '/device']]

/** 서버의 상태 한 줄 - `signedIn` 은 사람이 signed-out 의 로그인을 마쳤는가다. 어느 편이나 마지막 시험은 오래전에 실패한 채다 */
function statusOf(id, signedIn) {
  const ready = id === 'claude-code' || id === 'signed-in' || (id === 'signed-out' && signedIn)
  const email = { 'signed-in': 'demo@example.test', 'signed-out': signedIn ? 'work@example.test' : null }[id] || null
  return { installed: true, key: 'not_needed', email, login_available: id !== 'no-login', logged_in: ready ? true : id === 'signed-out' ? false : null,
    last_probe: { at: '2020-01-01T00:00:00Z', ok: false, reason: 'hidden failure' },
    readiness: ready ? { state: 'ready', reason: `Signed in as ${email}`, source: 'login', at: null } : id === 'signed-out' ? { state: 'offline', reason: 'Not signed in', source: 'login', at: null } : null }
}

/** 홈을 연다 - 상태 읽기는 `world.reads()` 에 `[id, fresh]` 로 온 차례대로 남는다. 처음의 읽기(편마다 하나)가 모두 끝난 뒤 돌려준다.
 *  한가한 시간 읽어두기(D927)의 읽기(`cached_only`)는 세지 않는다 - 서버가 쥔 답만 가져가고 로그인을 확인하지 않으며, 시계를 밀면 아무 때나 한 번 온다 */
async function openHome(page, { fail = null } = {}) {
  const world = { signedIn: false, terminals: 0 }
  const calls = await stubAgentsTab(page, { roster: ROSTER, statuses: (id) => statusOf(id, world.signedIn) })
  world.reads = (from = 0) => calls.statusUrls.flatMap((url) => {
    const [path, query] = url.split('?')
    const params = new URLSearchParams(query)
    if (params.has('cached_only')) return []
    if (path.endsWith('/statuses')) return (params.get('ids') || '').split(',').filter(Boolean).map((id) => [id, null])
    return [[path.split('/').at(-2), params.get('fresh')]]
  }).slice(from)
  world.term = await stubLoginTerminal(page, { signIn: { kind: 'page', pages: PAGE, code: true, paste: false }, ...(fail && { fail }) })
  // 로그인은 `/api/registry/roster/<id>/login` 이다 - 엉뚱한 셸 경로(`POST /api/terminals`)로 바뀌면 실행 대신 시험에서 잡는다
  await page.route((url) => url.pathname === '/api/terminals', (route) => {
    if (route.request().method() !== 'POST') return route.fulfill({ json: { terminals: [] } })
    world.terminals += 1
    return route.fulfill({ status: 500, json: {} })
  })
  await openAgents(page)
  await expect(page.locator('.agent-card')).toHaveCount(CARDS.length)
  await expect(page.getByTestId('agent-state-signed-out')).toHaveText('Signed out')
  await expect.poll(() => world.reads().length).toBe(ROSTER.length)
  return world
}

// 시간만 진행시켜 경로를 가른다 - 포커스를 재는 시험이 60초 · 3초 폴링 덕에 우연히 통과하지 않게 한다. 멈출 때는 1분 뒤다(깐 시계는 이미 가고 있어 지금으로는 멈추지 못한다)
async function pauseClock(page) {
  const now = Date.now()
  await page.clock.install({ time: now })
  await page.clock.pauseAt(now + 60_000)
}
// 화면이 이미 보낸 요청이 모두 스텁에 닿았다 - 같은 화면이 뒤에 보낸 요청이 돌아왔으면 앞의 것도 닿았다. "보내지 않았다" 를 기다림 없이 잰다
const flushed = (page) => page.evaluate(() => fetch('/api/registry/setup').then((res) => res.text()))
const focusWindow = (page) => page.evaluate(() => window.dispatchEvent(new Event('focus')))
const everyone = (fresh) => ROSTER.map((a) => [a.id, fresh]).sort()
const card = (page, id) => page.locator(`.agent-card[data-agent-id="${id}"]`)
const problem = (page) => page.getByTestId('agent-problem')

/** signed-out 의 상세를 열고 맨 위 안내의 Sign in 을 누른다. 줄 안의 로그인 카드를 돌려준다 */
async function startSignIn(page) {
  await openAgentCard(page, 'signed-out')
  await expect(problem(page).locator('.notice-title')).toHaveText('Sign in to use this agent.')
  await problem(page).getByRole('button', { name: 'Sign in', exact: true }).click()
  const signIn = page.getByTestId('agent-fix').getByTestId('sign-in-card')
  await expect(signIn).toBeVisible()
  await expect(problem(page).getByRole('button')).toHaveCount(0)                    // 카드가 할 일을 쥐었다 - 같은 단추를 둘 세우지 않는다
  return signIn
}
/** 로그인 터미널의 스트림이 열릴 때까지 시계를 조금씩 돌린다 - 멈춘 시계에서는 xterm 부팅의 setTimeout(0) 이 돌지 않아 로그인 POST 가 가지 않는다. 20ms 씩이라 3초 폴링에는 닿지 않는다 */
const sessionOpen = (page, world) => expect.poll(async () => { await page.clock.runFor(20); return world.term.sockets }, { timeout: 10_000 }).toBe(1)

for (const refresh of ['focus', 'poll', 'rescan']) {
  const wantFresh = refresh === 'rescan' ? '1' : null
  test(`normal ${refresh} re-fetches roster status ${wantFresh ? 'with' : 'without'} server fresh`, async ({ page }) => {
    await pauseClock(page)
    const world = await openHome(page)
    expect(world.reads().sort()).toEqual(everyone(null))                            // 처음 여는 것도 서버의 캐시를 지난다
    if (refresh === 'focus') await focusWindow(page)
    else if (refresh === 'poll') await page.clock.fastForward(60_000)
    else {
      await page.getByTestId('agents-more').click()
      await page.getByTestId('setup-rescan').click()
    }
    await expect.poll(() => world.reads().length).toBe(2 * ROSTER.length)
    await flushed(page)
    expect(world.reads(ROSTER.length).sort()).toEqual(everyone(wantFresh))          // 편마다 꼭 한 번이다

    // 탭을 떠났다 돌아와도 1분 안의 답을 그대로 쓴다 - Rescan 이 청한 fresh 가 다음 읽기까지 새지 않는다
    await routinesTab(page).click()
    await expect(page.getByTestId('agent-hub-overview')).toBeHidden()
    await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
    await expect(page.getByTestId('agent-state-signed-out')).toBeVisible()
    await flushed(page)
    expect(world.reads()).toHaveLength(2 * ROSTER.length)
  })
}

test('testing one agent re-reads that agent alone, and the others keep what they had', async ({ page }) => {
  await pauseClock(page)
  const world = await openHome(page)
  await page.route('**/api/registry/roster/signed-out/probe', (r) => r.fulfill({ json: { ok: true, seconds: 2 } }))
  await card(page, 'signed-out').getByRole('button', { name: 'More actions', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Test connection', exact: true }).click()
  await expect(page.getByTestId('probe-headline')).toHaveText('Works · 2s')         // 카드의 ⋯ 는 결과가 설 상세를 함께 연다
  await expect.poll(() => world.reads(ROSTER.length)).toEqual([['signed-out', null]])
  await backToHub(page)
  await expect(page.locator('.agent-card')).toHaveCount(CARDS.length)
  await flushed(page)
  expect(world.reads(ROSTER.length)).toEqual([['signed-out', null]])
})

test('cards say who an agent is, and nothing about its account or its tests', async ({ page }) => {
  await openHome(page)
  for (const { id, name } of CARDS) {
    // 한 줄은 모델이고, 로그아웃된 카드만 그 낱말이다 - 아직 모르는 로그인은 카드의 툴팁에만 있다
    await expect(card(page, id), id).toHaveText(`${name}${id === 'signed-out' ? 'Signed out' : LINES[id]}`)
    await expect(card(page, id).getByRole('button'), id).toHaveCount(2)             // 여는 단추와 ⋯ - Test · Chat · Login 단추가 없다
  }
  await expect(page.getByTestId('agent-open-unknown-login')).toHaveAttribute('title', /Not checked yet$/)
  // 메일(D703)도, 오래전에 실패한 시험도 홈의 어디에도 없다
  const home = await page.getByTestId('agent-hub').innerHTML()
  for (const noise of ['demo@example.test', 'hidden failure', 'Tested', 'Test failed', 'Not tested yet', 'Email unknown', 'probe-']) expect(home).not.toContain(noise)
  // 시험과 로그인은 ⋯ 에 있다 - 로그인 명령이 없는 하네스에는 로그인이 서지 않는다
  for (const [id, items] of [['signed-out', ['Test connection', 'Sign in', 'Remove agent']], ['no-login', ['Test connection', 'Remove agent']]]) {
    await card(page, id).getByRole('button', { name: 'More actions', exact: true }).click()
    await expect(page.getByTestId('context-menu').getByRole('menuitem'), id).toHaveText(items)
    await page.keyboard.press('Escape')
    await expect(page.getByTestId('context-menu')).toHaveCount(0)
  }
})

for (const refresh of ['focus', 'poll']) {
  test(`signing in happens on the agent's page, and it reads as ready after a ${refresh}`, async ({ page }) => {
    await pauseClock(page)
    const world = await openHome(page)
    const signIn = await startSignIn(page)
    await sessionOpen(page, world)
    // 별도 콘솔도 창도 아니라 상세 안의 카드다 - 로그인 요청은 하나이고 본문은 터미널 크기뿐이다
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await expect(signIn.getByTestId('sign-in-step')).toHaveText('Waiting for browser sign-in…')
    expect(world.term.opened).toEqual([{ id: 'signed-out', body: { cols: expect.any(Number), rows: expect.any(Number) } }])
    expect(world.terminals).toBe(0)

    const before = world.reads().length
    world.signedIn = true
    if (refresh === 'focus') {
      // 브라우저에서 마치고 창으로 돌아왔다 - 보통 읽기 한 번에 상세가 바뀐다. 카드는 제 fresh 읽기가 확인해 줄 때까지 남는다(캐시의 답으로 CLI 를 끊지 않는다)
      await focusWindow(page)
      await expect(problem(page)).toHaveCount(0)
      await expect(page.getByTestId('agent-detail-status')).toHaveText('Ready')
      expect(world.reads(before).sort()).toEqual(everyone(null))
      await expect(signIn.getByTestId('sign-in-step')).toHaveText('Waiting for browser sign-in…')
    }
    const asked = world.reads().length
    await page.clock.runFor(3000)
    await expect(signIn.getByTestId('sign-in-step')).toHaveText('Signed in')
    expect(world.reads(asked)).toEqual([['signed-out', '1']])                       // 로그인 중인 그 편만 서버 fresh 로 읽는다
    await expect(problem(page)).toHaveCount(0)
    await expect(page.getByTestId('toast').locator('.notice-title')).toHaveText('Signed in to Bug triage')
    await page.clock.runFor(1500)
    await expect(signIn).toHaveCount(0)                                             // 확인을 보인 뒤 스스로 접힌다

    // 지켜보기는 끝났다 - 다시 1분마다 모두를, fresh 없이 읽는다
    const after = world.reads().length
    await page.clock.fastForward(60_000)
    await expect.poll(() => world.reads().length).toBe(after + ROSTER.length)
    await flushed(page)
    expect(world.reads(after).sort()).toEqual(everyone(null))
    await backToHub(page)
    await expect(card(page, 'signed-out')).toHaveText(`Bug triage${LINES['signed-out']}`)
    await expect(page.getByTestId('agent-state-signed-out')).toHaveCount(0)
    expect(await page.getByTestId('agent-hub').innerHTML()).not.toContain('work@example.test')       // 로그인한 뒤에도 카드에는 메일이 없다(D703)
  })
}

test('an unfinished sign-in is watched on its own: every 3 seconds until half a minute after its card closes, then slowly, until a read confirms it', async ({ page }) => {
  await pauseClock(page)
  const world = await openHome(page)
  const signIn = await startSignIn(page)
  await sessionOpen(page, world)
  const one = ['signed-out', '1']
  const start = world.reads().length
  const watched = () => world.reads(start)
  await page.clock.runFor(3000)
  await expect.poll(watched).toEqual([one])                                         // 다른 에이전트는 읽지 않는다

  // 그만두면 세션을 거두고 곧바로 한 번 더 본다. 그 뒤 30초는 그대로 자주 본다 - 서버의 로그인 확인에는 10초 바닥이 있어 막 마친 로그인이 늦게 보인다
  await signIn.getByTestId('sign-in-cancel').click()
  await expect(signIn).toHaveCount(0)
  await expect.poll(watched).toEqual([one, one])
  await expect.poll(() => world.term.closed.length).toBeGreaterThanOrEqual(1)
  await expect(problem(page).getByRole('button', { name: 'Sign in', exact: true })).toBeVisible()
  for (let seen = 3; seen <= 11; seen += 1) {
    await flushed(page)                                                             // 앞 읽기의 답까지 받은 뒤에 시계를 민다 - 도는 읽기가 있으면 다음 것은 거기에 합쳐진다
    await page.clock.runFor(3000)
    await expect.poll(() => watched().length).toBe(seen)
  }
  // 30초가 지났다(3초 × 10 가운데 마지막은 그 마감과 겹친다) - 이제 15초에 한 번이다
  await page.clock.runFor(3000)
  await flushed(page)
  const settled = watched().length
  await page.clock.runFor(12_000)
  await flushed(page)
  expect(watched()).toHaveLength(settled)

  // 탭을 떠나면 나머지는 읽지 않는다 - 이 로그인의 결과만 계속 기다린다
  await routinesTab(page).click()
  await expect(page.getByTestId('agent-hub')).toBeHidden()
  await focusWindow(page)
  await page.clock.runFor(3000)
  await expect.poll(() => watched().length).toBe(settled + 1)
  world.signedIn = true
  await page.clock.runFor(15_000)
  await expect.poll(() => watched().length).toBe(settled + 2)
  expect(watched().every(([id, fresh]) => id === 'signed-out' && fresh === '1')).toBe(true)
  await flushed(page)
  await page.clock.runFor(60_000)                                                   // 확인됐다 - 더는 읽지 않는다
  await flushed(page)
  expect(watched()).toHaveLength(settled + 2)
})

test('a sign-in that cannot start says so in its card, reads nothing and leaves the page as it was', async ({ page }) => {
  await pauseClock(page)
  const world = await openHome(page, { fail: { status: 503, detail: 'Could not open the local login terminal' } })
  const signIn = await startSignIn(page)
  await expect.poll(async () => { await page.clock.runFor(20); return world.term.opened.length }, { timeout: 10_000 }).toBe(1)
  await expect(signIn.getByTestId('sign-in-step')).toContainText("Couldn't start the sign-in")
  await expect(signIn.getByTestId('sign-in-step')).toContainText('the local login terminal')
  await expect(signIn.getByRole('button', { name: 'Try again', exact: true })).toBeVisible()
  expect(world.term.sockets).toBe(0)
  // 세션이 없으니 지켜볼 것도 없다 - 카드가 서 있는 동안도, 닫은 뒤에도
  const before = world.reads().length
  await page.clock.runFor(7000)
  await signIn.getByRole('button', { name: 'Close', exact: true }).click()
  await expect(signIn).toHaveCount(0)
  await page.clock.runFor(7000)
  await flushed(page)
  expect(world.reads()).toHaveLength(before)
  expect(world.term.closed).toEqual([])
  await expect(problem(page).getByRole('button', { name: 'Sign in', exact: true })).toBeEnabled()
})

// 앞 로그인을 그만두면 그 30초 동안 자주 지켜본다. 그 사이에 다른 에이전트의 로그인을 열었는데 시작하지 못하거나 시작하기 전에 닫혀도, 앞 기다림은 제 마감대로 늦춰지고
// 세션이 없는 쪽은 지켜보지 않는다 - 여는 것만으로 앞의 마감이 취소되면 3초마다 읽기가 끝나지 않는다.
async function leaveOneAndOpenAnother(page, world) {
  const first = await startSignIn(page)
  await sessionOpen(page, world)
  await first.getByTestId('sign-in-cancel').click()
  await expect(first).toHaveCount(0)
  await expect.poll(() => world.reads(ROSTER.length)).toEqual([['signed-out', '1']])     // 닫을 때의 한 번 - 앞 로그인의 기다림이 시작됐다
  await backToHub(page)
  await card(page, 'unknown-login').getByRole('button', { name: 'More actions', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Sign in again', exact: true }).click()          // 로그인을 모르는 에이전트다 - 할 수 있는 말은 "다시" 뿐이다
  const second = page.getByTestId('agent-fix').getByTestId('sign-in-card')
  await expect(second).toBeVisible()
  return second
}
/** 앞 로그인의 30초가 지났고, 그 뒤로는 앞 에이전트만 15초에 한 번 읽는다 */
async function expectOnlyTheFirstSlowly(page, world) {
  await page.clock.runFor(33_000)
  await flushed(page)
  const settled = world.reads(ROSTER.length)
  expect(new Set(settled.map(([id, fresh]) => `${id} ${fresh}`))).toEqual(new Set(['signed-out 1']))
  await page.clock.runFor(9000)                                                     // 아직 자주 보고 있다면 이 사이에 세 번 읽는다
  await flushed(page)
  expect(world.reads(ROSTER.length)).toHaveLength(settled.length)
  await page.clock.runFor(6000)
  await expect.poll(() => world.reads(ROSTER.length)).toEqual([...settled, ['signed-out', '1']])
}

test('a sign-in that cannot start leaves the one closed just before it to slow down on time, and is not watched itself', async ({ page }) => {
  await pauseClock(page)
  const world = await openHome(page)
  let asked = 0
  await page.route('**/api/registry/roster/unknown-login/login', (r) => { asked += 1; return r.fulfill({ status: 400, json: { detail: 'Synthetic launch failure' } }) })
  const second = await leaveOneAndOpenAnother(page, world)
  await expect.poll(async () => { await page.clock.runFor(20); return asked }, { timeout: 10_000 }).toBe(1)
  await expect(second.getByTestId('sign-in-step')).toContainText('Synthetic launch failure')
  await second.getByTestId('sign-in-cancel').click()
  await expect(second).toHaveCount(0)
  await expectOnlyTheFirstSlowly(page, world)
})

test('closing a sign-in before its session exists reaps the late session and never starts watching it', async ({ page }) => {
  await pauseClock(page)
  const world = await openHome(page)
  let release
  const held = new Promise((resolve) => { release = resolve })
  let asked = 0
  const reaped = []
  await page.route('**/api/registry/roster/unknown-login/login', async (r) => {
    asked += 1
    await held                                                                      // 카드가 닫힌 뒤에야 세션이 만들어진다
    await r.fulfill({ json: { id: 'late-1', opened: true, alive: true, login: 'unknown-login', label: 'Sign in · unknown-login', agent_id: null,
      argv: ['fake-cli', 'login'], cwd: 'C:/Users/fake', cols: 100, rows: 28, exit_note: null } })
  })
  await page.route('**/api/terminals/late-1', (r) => {
    if (r.request().method() === 'DELETE') reaped.push('late-1')
    return r.fulfill({ json: { closed: true, id: 'late-1' } })
  })
  const second = await leaveOneAndOpenAnother(page, world)
  await expect.poll(async () => { await page.clock.runFor(20); return asked }, { timeout: 10_000 }).toBe(1)
  await expect(second).toHaveAttribute('data-stage', 'starting')
  await second.getByTestId('sign-in-cancel').click()
  await expect(second).toHaveCount(0)
  release()                                                                         // 이제 늦은 POST 가 끝난다
  await expect.poll(() => reaped.length).toBeGreaterThanOrEqual(1)                  // 아무도 보지 않는 늦은 세션은 곧바로 거둔다
  await expectOnlyTheFirstSlowly(page, world)
})
