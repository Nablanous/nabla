// D600 - Tasks 의 팀 줄 얼굴(그 팀에 등록된 멤버의 공식 얼굴 + 바로 아래의 팀 이름), 연 보고의 자동 읽음. Chats 아래의 Inbox · Tasks 탭 줄은 Nabla 의 Chat
// 화면과 함께 걷었고 Inbox · Tasks 는 레일의 주 탭이다(D654) - 보고 목록은 Inbox 본문에 선다.
// `/api/**` 는 chatFixture.js 의 가짜 서버와 이 파일의 route 가 답하고(로그인 상태 읽기만 서버로 간다) 아무것도 쓰지 않는다. 보고 · 팀 · 일은 지어낸 값이다.
// 그림은 켤 때만 찍는다(밝은 · 어두운 판, 데스크톱 1440 · 좁은 창 700):
//   python scripts/browser_tests.py tasks-inbox-ui.spec.js --pictures <출력 폴더>
import { test, expect } from './nablaTest.js'
import { join } from 'node:path'
import { mkdirSync } from 'node:fs'
import { fixture, stubOwnerName } from './chatFixture.js'
import { accountItem, inboxCount, openInbox, openRailPopover, openTasks, railItem } from './frame.js'

const SHOTS = process.env.NABLA_TASKS_INBOX_UI_SHOTS || ''

const ROSTER = [
  { id: 'claude', name: 'Claude Code', harness_id: 'claude', runtime: 'cli', engine: { command: 'claude' } },
  { id: 'codex', name: 'Codex', harness_id: 'codex', runtime: 'cli', engine: { command: 'codex' } },
  { id: 'kimi', name: 'Kimi', harness_id: 'kimi', runtime: 'cli', engine: { command: 'kimi' } },
]
const SESSIONS = [
  { title: 'Fix the login redirect loop', agent: 'claude', preview: 'The loop came from the session cookie path.' },
  { title: 'Review the billing migration', agent: 'codex', preview: 'Two findings: the backfill has no batch limit.' },
].map((row, i) => ({ id: `ui-${i}`, updated_at: `2026-11-0${3 - i}T10:00:00`, turns: 2, ...row }))
const BOTS = [{ id: 'jason', name: 'Jason', service: 'hermes', connection: 'conn-hermes', duties: [{ id: 'coding', title: 'Coding requests' }] }]

// 팀 - 그래프는 씨앗(`seed_files.py`)과 같은 꼴이다
const edge = (from, to) => ({ from, to, transfer: { mode: 'relay', payload: 'full' } })
const agentNode = (id, agent, title) => ({ id, agent_ref: agent, role: { title }, role_prompt: `${title}: do your part.`, output_contract: 'prose' })
const team = (id, name, nodes, edges = []) => ({ meta: { id, name, version: 1, status: 'verified' }, graph: { nodes, edges, parallel_groups: [] } })
const LONG = 'Quarterly marketing localization review board'
const TEAMS = [
  team('review-crew', 'Review crew', [agentNode('builder', 'codex', 'Builder'), agentNode('tester', 'kimi', 'Tester'), agentNode('checker', 'claude', 'Checker')],
    [edge('builder', 'tester'), edge('tester', 'checker')]),
  team('launch-check', 'Launch check', [{ id: 'prepare', role: { title: 'Prepare' }, model: { id: 'claude-code' }, role_prompt: 'Prepare.', output_contract: 'prose' },
    { id: 'owner', kind: 'human', role: { title: 'Owner review' } }], [edge('prepare', 'owner')]),
  team('owner-signoff', 'Owner sign-off', [{ id: 'owner', kind: 'human', role: { title: 'Owner' } }]),
  team('localization', LONG, [agentNode('writer', 'codex', 'Writer')]),
]

const ago = (minutes) => new Date(Date.now() - minutes * 60000).toISOString()
const task = (ref, title, assignee, status, extra = {}) => ({ ref, source: 'run', kind: assignee.kind === 'team' ? 'team' : 'personal', title, assignee,
  requester: { kind: 'you', name: 'You' }, status, updated_at: ago(5), started_at: ago(30), project: null, folder: { name: 'Scratch folder' },
  result: { available: false }, scope: { kind: 'personal' }, ...extra })
const TASKS = [
  task('run-1', 'Fix the login race', { kind: 'team', id: 'review-crew', name: 'Review crew' }, 'running'),
  task('run-2', 'Launch the beta on Friday', { kind: 'team', id: 'launch-check', name: 'Launch check' }, 'waiting', { waiting_on: 'review' }),
  task('run-3', 'Approve the pricing page', { kind: 'team', id: 'owner-signoff', name: 'Owner sign-off' }, 'done'),
  task('run-4', 'Rename the env helper', { kind: 'team', id: 'gone-team', name: 'Archived team' }, 'failed'),
  task('run-5', 'Localize the pricing copy', { kind: 'team', id: 'localization', name: LONG }, 'done'),
  task('run-6', 'Refactor the settings page', { kind: 'agent', id: 'codex', name: 'Codex' }, 'done'),
  task('run-7', 'Explain the cache layer', { kind: 'agent', id: 'claude', name: 'Claude Code' }, 'running'),
]

const report = (i, title, body, state) => ({ id: `rpt_${i}`, personal_agent: 'jason', duty: 'coding', title, body_preview: body, body_truncated: false,
  state, received_at: `2026-11-04T0${i}:30:00Z`, connection: 'conn-hermes' })
const REPORTS = [
  report(1, 'Nightly build failed', 'The login test timed out twice.', 'unread'),
  report(2, 'Your morning digest', 'Three customer calls today.', 'unread'),
  report(3, 'Weekly summary', 'Five fixes merged this week.', 'read'),
]
// 아주 긴 보고 - 대기 카드를 화면 밖으로 밀어낸다(면적 비율로는 맨 위가 보여도 몇 % 가 안 된다)
const LONG_REPORT = report(9, 'Long incident write-up', Array.from({ length: 240 }, (_, i) => `Paragraph ${i + 1} of the incident timeline.`).join('\n\n'), 'unread')
// 사람의 승인을 기다리는 일 - Inbox 본문에서 고른 보고의 아래에 선다
const requestedTask = (i) => ({ id: `task_${String(i + 1).padStart(32, '0')}`, status: 'requested', source: 'connection', connection: 'conn-hermes',
  brief: { task: `Look into flaky test ${i + 1} and report back.`, context: 'From the nightly run.', completion_criteria: ['A short report.'] },
  assignee: { kind: 'agent', agent_id: 'codex' }, permission: 'plan', workspace_ref: 'Scratch folder', runs: [], created_at: '2026-11-04T09:00:00Z' })

/** 가짜 서버 - 보고의 상태 바꾸기(`POST …/state`)를 적고 그 보고의 상태를 바꿔 다음 읽기에 보인다.
 *  `hold: { id, state, apply }` - 그 보고 · 그 상태의 첫 POST 를 `release()` 까지 붙잡는다. `apply` 가 `arrival` 이면 서버가 도착할 때 상태를 바꾸고(답만 늦다),
 *  `release` 면 놓을 때 바꾼다(그사이의 읽기는 옛 상태다). `fail` 이면 놓을 때 500 으로 답하고 상태를 바꾸지 않는다. `requested` - 승인을 기다리는 일의 수(보고 위의 카드).
 *  메모(`POST …/notes`)도 `posted` 에 `{ id, note }` 로 적는다 */
async function stub(page, { theme = 'light', tasks = TASKS, reports: given = REPORTS, requested = 0, hold = null } = {}) {
  const posted = []
  const reads = []                                                                            // 보고 한 건 조회(GET)의 id 차례
  const reports = given.map((r) => ({ ...r }))
  let release = () => {}
  const held = hold ? new Promise((resolve) => { release = resolve }) : null
  let holding = !!hold
  const waiting = Array.from({ length: requested }, (_, i) => requestedTask(i))
  const full = (r) => ({ ...r, body: r.body_preview, actions: [], links: [], notes: r.notes || [], suggested_tasks: [] })
  await stubOwnerName(page)                                                             // fixture 보다 먼저 건다(chatFixture.js)
  await fixture(page, { sessions: SESSIONS, roster: ROSTER, settings: { theme } })
  await page.route('**/api/session-state', (route) => route.fulfill({ json: { sessions: {}, worktrees: {}, projects: {} } }))
  await page.route('**/api/personal-agents', (route) => route.fulfill({ json: { personal_agents: BOTS } }))
  await page.route('**/api/structures', (route) => route.fulfill({ json: TEAMS }))
  await page.route(/\/api\/task-board(\?.*)?$/, (route) => route.fulfill({ json: { items: tasks, total: tasks.length, truncated: false,
    facets: { projects: [], teams: [], kinds: {} } } }))
  await page.route('**/api/inbox/overdue', (route) => route.fulfill({ json: { overdue: [] } }))
  await page.route(/\/api\/inbox\/reports\?/, (route) => {
    const state = new URL(route.request().url()).searchParams.get('state')
    const rows = reports.filter((r) => !state || r.state === state)
    return route.fulfill({ json: { reports: rows, total: rows.length } })
  })
  await page.route(/\/api\/inbox\/reports\/[^/?]+$/, (route) => {
    const id = decodeURIComponent(new URL(route.request().url()).pathname.split('/').at(-1))
    reads.push(id)
    const row = reports.find((r) => r.id === id)
    return row ? route.fulfill({ json: full(row) }) : route.fulfill({ status: 404, json: { detail: 'No such report' } })
  })
  await page.route(/\/api\/inbox\/reports\/[^/?]+\/state$/, async (route) => {
    const id = decodeURIComponent(new URL(route.request().url()).pathname.split('/').at(-2))
    const body = route.request().postDataJSON() || {}
    const state = body.state
    const ifState = body.if_state
    posted.push({ method: route.request().method(), id, state, ...(ifState ? { if_state: ifState } : {}) })
    const row = reports.find((r) => r.id === id)
    if (!row) return route.fulfill({ status: 404, json: { detail: 'No such report' } })
    const applyState = () => {
      if (ifState && row.state !== ifState) return
      row.state = state
    }
    if (holding && hold.id === id && hold.state === state) {
      holding = false
      if (hold.apply === 'arrival') applyState()
      const answer = full({ ...row })
      await held
      if (hold.fail) return route.fulfill({ status: 500, json: { detail: 'Could not save the state' } })
      if (hold.apply !== 'arrival') applyState()
      return route.fulfill({ json: hold.apply === 'arrival' ? answer : full(row) })
    }
    applyState()
    return route.fulfill({ json: full(row) })
  })
  await page.route(/\/api\/inbox\/reports\/[^/?]+\/notes$/, (route) => {
    const id = decodeURIComponent(new URL(route.request().url()).pathname.split('/').at(-2))
    const text = route.request().postDataJSON()?.text
    posted.push({ method: route.request().method(), id, note: text })
    const row = reports.find((r) => r.id === id)
    if (!row) return route.fulfill({ status: 404, json: { detail: 'No such report' } })
    row.notes = [...(row.notes || []), { text, at: '2026-11-08T00:00:00Z' }]
    return route.fulfill({ json: full(row) })
  })
  await page.route(/\/api\/tasks\?/, (route) => {
    const url = new URL(route.request().url())
    if (url.searchParams.get('source') === 'run_request') return route.fulfill({ json: { tasks: [], total: 0 } })
    return route.fulfill({ json: { tasks: waiting, total: waiting.length, run_requests: 0 } })
  })
  return { posted, reads, reports, release: () => release() }
}

test.use({ reducedMotion: 'reduce' })

// 보고 목록은 Inbox 본문에 선다(D654 - 옛 자리는 대화 기록 판). Inbox · Tasks 는 레일에 없다(D660 - 엔진 사이드바의 줄) - 엔진이 없는 판은 팔레트가 전체 화면을 연다
const panel = (page) => page.getByTestId('inbox-tab')
const openView = (page, name) => (name === 'Inbox' ? openInbox(page) : openTasks(page))
const board = (page) => page.getByTestId('tasks-tab')
const taskRow = (page, title) => board(page).locator('[data-testid="task-row"]').filter({ hasText: title })
async function boot(page, opts = {}) {
  const seen = await stub(page, opts)
  await page.goto('/')
  await expect(page.getByTestId('rail-chat')).toBeVisible()
  return seen
}

// Chats 아래의 얇은 Inbox · Tasks 탭 줄의 꼴 · 키를 재던 묶음은 그 줄과 함께 걷었다(D654 - 레일 항목은 rail.spec.js 가 잰다)

test.describe('a team task row shows its own agents with the team name right below (D600)', () => {
  test('member faces come from the team, the name sits under them, and a team without one shows its initials - never an empty face', async ({ page }) => {
    await boot(page)
    await openView(page, 'Tasks')
    await expect(taskRow(page, 'Fix the login race')).toBeVisible()
    // 등록된 에이전트 셋 - 24px 팀 아이콘에 셋이 앉고(D855 - 작은 상자는 셋까지, `+n` 칩이 없다) 바로 아래 이름. 얼굴은 Agent Hub 팀 타일과 같은 아이콘이고
    // 툴팁은 앉은 멤버의 역할 이름이다
    const crew = taskRow(page, 'Fix the login race').getByTestId('task-row-team')
    await expect(crew).toHaveAttribute('data-faces', '3')
    await expect(crew.locator('.agent-face')).toHaveCount(3)
    await expect(crew.locator('.chip')).toHaveCount(0)
    await expect(crew).not.toContainText('+')
    await expect(crew.locator('[role="img"]')).toHaveAttribute('title', 'Builder, Tester and Checker')
    // 아이콘은 얼굴 칸 안에 든다 - 넘쳐 옆 칸(제목)에 닿지 않는다
    const [stack, column] = [await crew.locator('[role="img"]').boundingBox(), await crew.boundingBox()]
    expect(stack.x).toBeGreaterThanOrEqual(column.x - 0.5)
    expect(stack.x + stack.width).toBeLessThanOrEqual(column.x + column.width + 0.5)
    await expect(crew.getByTestId('task-row-team-name')).toHaveText('Review crew')
    const [face, name] = [await crew.locator('[role="img"]').boundingBox(), await crew.getByTestId('task-row-team-name').boundingBox()]
    expect(name.y).toBeGreaterThanOrEqual(face.y + face.height - 1)                             // 이름은 얼굴 바로 아래다
    expect(Math.abs((name.x + name.width / 2) - (face.x + face.width / 2))).toBeLessThanOrEqual(4)
    // 짧은 이름은 잘리지 않는다
    expect(await crew.getByTestId('task-row-team-name').evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
    // 모델 노드와 사람 노드 - 실제 얼굴이 서는 것은 모델 하나다(사람의 중립 얼굴을 세우지 않는다)
    const launch = taskRow(page, 'Launch the beta on Friday').getByTestId('task-row-team')
    await expect(launch).toHaveAttribute('data-faces', '1')
    await expect(launch.locator('.agent-face')).toHaveCount(1)
    await expect(launch.locator('[role="img"]')).toHaveAttribute('title', 'Prepare')
    // 사람 노드뿐인 팀 · 목록에 없는 팀 - 빈 얼굴 대신 이름의 머리글자
    await expect(taskRow(page, 'Approve the pricing page').getByTestId('task-row-team-initials')).toHaveText('OS')
    await expect(taskRow(page, 'Rename the env helper').getByTestId('task-row-team-initials')).toHaveText('AT')
    await expect(taskRow(page, 'Rename the env helper').getByTestId('task-row-team-name')).toHaveText('Archived team')
    // 긴 이름은 말줄임이고 온 이름은 툴팁이다 - 이름 칸은 줄의 누름 덮개 위라 그 자리의 맨 위 요소다(툴팁에 손이 닿는다)
    const long = taskRow(page, 'Localize the pricing copy').getByTestId('task-row-team-name')
    await expect(long).toHaveAttribute('title', LONG)
    const lb = await long.boundingBox()
    expect(await page.evaluate(({ x, y }) => document.elementFromPoint(x, y)?.closest('[data-testid=task-row-team-name]') != null,
      { x: lb.x + lb.width / 2, y: lb.y + lb.height / 2 })).toBe(true)
    expect(await long.evaluate((el) => [getComputedStyle(el).textOverflow, el.scrollWidth > el.clientWidth])).toEqual(['ellipsis', true])
    // 줄 단추의 설명이 팀 이름이다(얼굴은 장식이다) - 이름은 그대로 일의 제목과 상태다
    const button = taskRow(page, 'Fix the login race').getByRole('button').first()
    await expect(button).toHaveAccessibleName('Fix the login race — Running')
    await expect(button).toHaveAccessibleDescription('Review crew')
    // 에이전트 줄은 얼굴 하나 그대로이고 이름 줄이 없다
    const agent = taskRow(page, 'Refactor the settings page')
    await expect(agent.getByTestId('task-row-team')).toHaveCount(0)
    await expect(agent.getByTestId('task-row-face').locator('.agent-face')).toHaveCount(1)
    await expect(agent.getByRole('button').first()).not.toHaveAttribute('aria-describedby', /.+/)
    // 제목은 모든 줄이 같은 자리에서 선다
    const lefts = await board(page).getByTestId('task-row-title').evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().left)))
    expect(lefts).toHaveLength(TASKS.length)
    expect(new Set(lefts).size).toBe(1)
    // 이름 칸을 눌러도 그 줄이 열린다(줄 단추의 자식이다)
    await long.click()
    await expect(board(page)).toHaveCount(0)
  })

  test('work without a saved team shows who did it, without a second name and without a way to a team that is not there', async ({ page }) => {
    // 스웜과 에이전트 하나짜리 Routine - 서버는 팀의 꼴로 적고 `links.team_id` 를 비운다
    const adhoc = (ref, title, name, agents, extra = {}) => task(ref, title, { kind: 'team', id: ref, name }, 'done', { links: { team_id: null, run_id: ref },
      executor: agents && { kind: 'team', id: ref, name, runner: 'nabla', agents: agents.map((id) => ({ id, name: id })) }, ...extra })
    const work = [
      adhoc('run-8', 'Write three help pages', 'Help pages for the shop', ['codex', 'kimi']),
      adhoc('run-9', 'Read the shop as a first buyer', 'Shop words', ['claude'], { requester: { kind: 'routine', name: 'Routine' } }),
      adhoc('run-10', 'Rename this PC everywhere', 'Plain words', null),
    ]
    await boot(page, { tasks: [...TASKS, ...work] })
    await openView(page, 'Tasks')
    const faces = async (title) => {
      const row = taskRow(page, title)
      await expect(row.getByTestId('task-row-face')).toBeVisible()
      await expect(row.getByTestId('task-row-team-name')).toHaveCount(0)                          // 이름은 둘째 줄에 한 번이다
      return [await row.getByTestId('task-row-face').locator('.agent-face').count(), await row.getByTestId('task-row-team-initials').count()]
    }
    expect(await faces('Write three help pages')).toEqual([2, 0])
    expect(await faces('Read the shop as a first buyer')).toEqual([1, 0])
    await expect(taskRow(page, 'Read the shop as a first buyer').getByTestId('task-row-assignee')).toHaveText('Shop words · Routine')
    await expect(taskRow(page, 'Rename this PC everywhere').getByTestId('task-row-team-initials')).toHaveText('PW')     // 아직 아무도 일하지 않았다
    const lefts = await board(page).getByTestId('task-row-title').evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().left)))
    expect(new Set(lefts).size).toBe(1)
    // 상세에는 열 팀이 없으므로 `Open team` 도 없다
    const detail = (item) => ({ ...item, steps: [], code: null, next_step: null, history: [], waiting: null, retry: { available: false, run_id: null, reason: null } })
    await page.route(/\/api\/task-board\/run-(8|1)$/, (route) => route.fulfill({ json: detail(route.request().url().endsWith('run-8') ? work[0]
      : { ...TASKS[0], links: { team_id: 'review-crew' } }) }))
    await taskRow(page, 'Write three help pages').getByRole('button').first().click()
    await expect(page.getByTestId('task-detail-title')).toHaveText('Write three help pages')
    await expect(page.getByTestId('task-detail').getByRole('button', { name: 'Open team' })).toHaveCount(0)
    await page.getByTestId('task-detail-back').click()
    await taskRow(page, 'Fix the login race').getByRole('button').first().click()
    await expect(page.getByTestId('task-detail').getByRole('button', { name: 'Open team' })).toBeVisible()
  })

  test('without a saved team or a project in the list, neither column takes room', async ({ page }) => {
    const swarm = task('run-8', 'Write three help pages', { kind: 'team', id: 'swarm_adhoc', name: 'Help pages' }, 'done',
      { links: { team_id: null }, executor: { kind: 'team', agents: [{ id: 'codex' }, { id: 'kimi' }] } })
    await boot(page, { tasks: [swarm, ...TASKS.filter((t) => t.assignee.kind !== 'team')] })
    await openView(page, 'Tasks')
    await expect(board(page).getByTestId('task-row')).toHaveCount(3)
    await expect(board(page).getByTestId('task-row-face')).toHaveCount(0)
    await expect(board(page).getByTestId('task-row-where')).toHaveCount(0)
    expect((await taskRow(page, 'Write three help pages').locator('.team-icon').boundingBox()).width).toBe(24)
  })

  test('a list with no team rows keeps every agent row exactly as it was', async ({ page }) => {
    await boot(page, { tasks: TASKS.filter((t) => t.assignee.kind !== 'team') })
    await openView(page, 'Tasks')
    await expect(board(page).getByTestId('task-row')).toHaveCount(2)
    await expect(board(page).getByTestId('task-row-face')).toHaveCount(0)
    const row = taskRow(page, 'Refactor the settings page')
    const [face, title] = [await row.locator('.agent-face').first().boundingBox(), await row.getByTestId('task-row-title').boundingBox()]
    expect(face.width).toBe(24)
    expect(Math.round(title.x - (face.x + face.width))).toBe(12)                                // 얼굴과 제목 사이는 그대로 12px
  })

  test('when an agent picture cannot load, the team face shows the neutral mark instead of a broken picture', async ({ page }) => {
    await boot(page)
    await openView(page, 'Tasks')
    const crew = taskRow(page, 'Fix the login race').getByTestId('task-row-team')
    await expect(crew.locator('.agent-face')).toHaveCount(3)
    // 첫 얼굴(Codex)은 공식 키트의 그림 파일 둘(판마다 하나, `<img>`)이다. 그 주소를 없는 주소로 바꿔 진짜 error 사건을 일으킨다
    // (그림 요청을 막는 길은 이 판에서 얼굴을 깨뜨리지 못했다 - 까닭은 재지 않았다)
    await expect(crew.locator('img').first()).toBeAttached()
    await crew.evaluate((el) => { for (const img of el.querySelectorAll('img')) img.src = '/__missing-agent-logo__.png' })
    await expect.poll(() => crew.evaluate((el) => [...el.querySelectorAll('img')]
      .filter((img) => getComputedStyle(img).display !== 'none' && img.complete && img.naturalWidth === 0).length)).toBe(0)
    await expect(crew.locator('[data-logo="generic"]').first()).toBeVisible()
  })
})

// D651 3단계 - 엔진 스레드에서 도는 위임 Task 의 기다림은 엔진의 승인 · 질문이다. 서버의 `waiting.where: engine` 은 Inbox 의 Agents waiting for you(엔진 줄)로 보낸다
test.describe('a task waiting in a Chat thread sends you to the Inbox (D651 3단계)', () => {
  test('Needs you on a delegated task that runs in the chat engine opens the Inbox, and the run history has no Runs link', async ({ page }) => {
    const ref = 'task_' + 'e'.repeat(32)
    const thread = '0d6c2a8e-1b2c-4d3e-8f4a-5b6c7d8e9f01'
    const links = { task_id: ref, chat_id: null, team_id: null, run_id: null, thread_id: thread }
    const waiting = task(ref, 'Fix the flaky login test', { kind: 'agent', id: 'claude', name: 'Claude Code' }, 'waiting',
      { source: 'delegated', waiting_on: 'permission', blocked: { reason: 'permission', needs: 'person' }, runs: 1, live: true, links })
    await boot(page, { tasks: [...TASKS, waiting] })
    await page.route(new RegExp(`/api/task-board/${ref}$`), (route) => route.fulfill({ json: { ...waiting, steps: [], code: null, next_step: null,
      history: [{ run_id: `run:thread:${thread}:ordinal:1`, kind: 'initial', status: 'waiting', raw_status: null, at: ago(20), title: null, live: true,
        thread_id: thread }],
      waiting: { on: 'permission', nodes: [], actions: [], where: 'engine', summary: 'The agent is waiting for you. Answer it in Inbox, or open the conversation in Chat.' },
      result: { available: false, text: '', truncated: false, artifacts: [], run_id: null, verified: null }, retry: { available: false, run_id: null, reason: null },
      task: { id: ref, permission: 'edits', connection: 'conn-hermes', service: 'hermes', source: 'chat', conversation_ref: null, share_result: null,
        start_error: null, approval: { state: 'approved', by: 'human', at: ago(30), reason: null }, runner: { kind: 'engine', reason: null } } } }))
    await openView(page, 'Tasks')
    await expect(taskRow(page, 'Fix the flaky login test')).toContainText('Waiting for you')
    await taskRow(page, 'Fix the flaky login test').getByRole('button').first().click()
    const needs = page.getByTestId('task-needs-you')
    await expect(needs.getByTestId('task-needs-you-summary')).toHaveText('The agent is waiting for you. Answer it in Inbox, or open the conversation in Chat.')
    await expect(page.getByTestId('task-history-row').getByRole('button', { name: 'Open run' })).toHaveCount(0)
    await expect(needs.getByTestId('task-needs-you-go')).toHaveText('Open in Inbox')
    await needs.getByTestId('task-needs-you-go').click()
    await expect(panel(page)).toBeVisible()
  })
})

test.describe('opening a report saves it as read once its content shows (D600)', () => {
  test('entering the Inbox saves nothing; opening an unread report saves read once, the count follows, and a read report is left alone', async ({ page }) => {
    const { posted } = await boot(page)
    await expect.poll(() => inboxCount(page)).toBe(2)
    await openView(page, 'Inbox')
    await expect(page.getByTestId('inbox-tab')).toBeVisible()
    const rows = panel(page).getByTestId('report-row')
    await expect(rows).toHaveCount(REPORTS.length)
    await page.waitForTimeout(800) // 목록만 볼 때 지연된 읽음 쓰기도 없어야 한다.
    expect(posted).toEqual([])
    await rows.filter({ hasText: 'Nightly build failed' }).click()
    const detail = page.getByTestId('report-detail')
    await expect(detail).toContainText('The login test timed out twice.')
    await expect.poll(() => posted).toEqual([{ method: 'POST', id: 'rpt_1', state: 'read', if_state: 'unread' }])
    await expect(detail.getByLabel('Report state')).toHaveValue('read')
    await expect.poll(() => inboxCount(page)).toBe(1)                  // 수가 따라온다
    await expect(rows.filter({ hasText: 'Nightly build failed' })).not.toContainText('Unread')
    await expect(rows.filter({ hasText: 'Your morning digest' })).toContainText('Unread')      // 열지 않은 보고는 그대로다
    // 이미 읽은 보고를 열면 아무것도 저장하지 않고, 읽은 보고로 돌아와도 다시 저장하지 않는다
    await rows.filter({ hasText: 'Weekly summary' }).click()
    await expect(detail).toContainText('Five fixes merged this week.')
    await rows.filter({ hasText: 'Nightly build failed' }).click()
    await expect(detail).toContainText('The login test timed out twice.')
    await page.waitForTimeout(800) // 다시 열어도 읽음 쓰기가 중복되지 않아야 한다.
    expect(posted).toHaveLength(1)
  })
})

test.describe('the person decides over the automatic read (D600, cross review 1 - 4)', () => {
  const detail = (page) => page.getByTestId('report-detail')
  const reportRow = (page, title) => panel(page).getByTestId('report-row').filter({ hasText: title })
  const stateAnswer = (page, id, state) => page.waitForResponse((r) => r.request().method() === 'POST'
    && r.url().endsWith(`/api/inbox/reports/${id}/state`) && r.request().postDataJSON()?.state === state)

  test('setting a report back to Unread on the same opening is kept and not saved as read again', async ({ page }) => {
    const { posted } = await boot(page)
    await openView(page, 'Inbox')
    await reportRow(page, 'Nightly build failed').click()
    await expect(detail(page).getByLabel('Report state')).toHaveValue('read')
    await detail(page).getByLabel('Report state').selectOption('unread')
    await expect.poll(() => posted.map((x) => x.state)).toEqual(['read', 'unread'])
    await expect(detail(page).getByLabel('Report state')).toHaveValue('unread')
    await expect.poll(() => inboxCount(page)).toBe(2)
    await page.waitForTimeout(800) // D600: IO → GET → POST 의 자동 읽음이 늦게 다시 나오는지 확인한다.
    expect(posted.map((x) => x.state)).toEqual(['read', 'unread'])
  })

  test('a state the person picks while the automatic read is in flight goes after it and wins, on the server too', async ({ page }) => {
    const seen = await boot(page, { hold: { id: 'rpt_1', state: 'read', apply: 'release' } })
    await openView(page, 'Inbox')
    await reportRow(page, 'Nightly build failed').click()
    await expect.poll(() => seen.posted.length).toBe(1)                                      // 읽음이 붙잡혔다
    await detail(page).getByLabel('Report state').selectOption('archived')
    await page.waitForTimeout(400) // 읽음 응답을 쥔 동안 보관 요청이 먼저 나가지 않아야 한다.
    expect(seen.posted.map((x) => x.state)).toEqual(['read'])                                // 사람의 쓰기는 읽음의 답을 기다린다(서버에 같은 차례로 닿는다)
    const chosen = stateAnswer(page, 'rpt_1', 'archived')
    seen.release()
    await chosen
    expect(seen.posted.map((x) => x.state)).toEqual(['read', 'archived'])
    expect(seen.reports.find((r) => r.id === 'rpt_1').state).toBe('archived')               // 서버의 마지막 값도 사람의 것이다
    await expect(detail(page).getByLabel('Report state')).toHaveValue('archived')
  })

  test('a report that was already read and set back to Unread stays unread', async ({ page }) => {
    const seen = await boot(page)
    await openView(page, 'Inbox')
    await reportRow(page, 'Weekly summary').click()
    await expect(detail(page)).toContainText('Five fixes merged this week.')
    await detail(page).getByLabel('Report state').selectOption('unread')
    await expect.poll(() => seen.posted.map((x) => x.state)).toEqual(['unread'])
    await page.waitForTimeout(800) // D600: IO → GET → POST 의 자동 읽음이 새 Unread 를 뒤늦게 덮는지 확인한다.
    expect(seen.posted.map((x) => x.state)).toEqual(['unread'])
    await expect(detail(page).getByLabel('Report state')).toHaveValue('unread')
  })

  test('a note added while the automatic read is in flight goes after it and does not set the report back to unread', async ({ page }) => {
    const seen = await boot(page, { hold: { id: 'rpt_1', state: 'read', apply: 'release' } })
    await openView(page, 'Inbox')
    await reportRow(page, 'Nightly build failed').click()
    await expect.poll(() => seen.posted.length).toBe(1)
    await detail(page).getByLabel('Add a note').fill('Follow up tomorrow.')
    await detail(page).getByRole('button', { name: 'Add note' }).click()
    await page.waitForTimeout(400) // 읽음 응답을 쥔 동안 메모 요청이 먼저 나가지 않아야 한다.
    expect(seen.posted).toHaveLength(1)                                                       // 메모는 읽음의 답을 기다린다
    seen.release()
    await expect.poll(() => seen.posted.map((x) => x.state || x.note)).toEqual(['read', 'Follow up tomorrow.'])
    await expect(detail(page)).toContainText('Follow up tomorrow.')
    await expect(detail(page).getByLabel('Report state')).toHaveValue('read')
  })

  test('when the read from an earlier opening fails, reopening the report reads it again', async ({ page }) => {
    const seen = await boot(page, { hold: { id: 'rpt_1', state: 'read', fail: true } })
    await openView(page, 'Inbox')
    await reportRow(page, 'Nightly build failed').click()
    await expect.poll(() => seen.posted.length).toBe(1)
    await reportRow(page, 'Weekly summary').click()
    await expect(detail(page)).toContainText('Five fixes merged this week.')
    await reportRow(page, 'Nightly build failed').click()
    await expect(page.getByText('Loading report…')).toBeVisible()
    expect(seen.posted.filter((x) => x.id === 'rpt_1')).toHaveLength(1)
    seen.release()                                                                            // 앞 열기의 읽음이 실패한다 - 다시 연 조회가 안 읽음을 받는다
    await expect.poll(() => seen.posted.filter((x) => x.id === 'rpt_1').length).toBe(2)
    await expect(detail(page).getByLabel('Report state')).toHaveValue('read')
  })

  test('reopening a report while its read is in flight waits for it and shows the saved state without a second send', async ({ page }) => {
    const seen = await boot(page, { hold: { id: 'rpt_1', state: 'read', apply: 'release' } })
    await openView(page, 'Inbox')
    await reportRow(page, 'Nightly build failed').click()
    await expect.poll(() => seen.posted.filter((x) => x.id === 'rpt_1').length).toBe(1)
    await reportRow(page, 'Your morning digest').click()
    await expect(detail(page)).toContainText('Three customer calls today.')
    await reportRow(page, 'Nightly build failed').click()
    await expect(page.getByText('Loading report…')).toBeVisible()                             // 조회가 붙잡힌 읽음 뒤에 선다 - 옛 상태를 앞질러 받지 않는다
    seen.release()
    await expect(detail(page)).toContainText('The login test timed out twice.')
    await expect(detail(page).getByLabel('Report state')).toHaveValue('read')                 // 본문과 목록이 같은 말을 한다
    await expect(reportRow(page, 'Nightly build failed')).not.toContainText('Unread')
    expect(seen.posted.filter((x) => x.id === 'rpt_1')).toHaveLength(1)                      // 두 번 보내지 않았다
  })

  test('after a failed read the reopened report is read again, and a state the person then picks still wins on the server', async ({ page }) => {
    const seen = await boot(page, { hold: { id: 'rpt_1', state: 'read', fail: true } })
    await openView(page, 'Inbox')
    await reportRow(page, 'Nightly build failed').click()
    await expect.poll(() => seen.posted.length).toBe(1)
    await reportRow(page, 'Weekly summary').click()
    await expect(detail(page)).toContainText('Five fixes merged this week.')
    await reportRow(page, 'Nightly build failed').click()
    seen.release()
    await expect.poll(() => seen.posted.filter((x) => x.id === 'rpt_1').length).toBe(2)
    await expect(detail(page).getByLabel('Report state')).toHaveValue('read')
    const picked = stateAnswer(page, 'rpt_1', 'archived')
    await detail(page).getByLabel('Report state').selectOption('archived')
    await picked
    expect(seen.posted.filter((x) => x.id === 'rpt_1').map((x) => x.state)).toEqual(['read', 'read', 'archived'])
    expect(seen.reports.find((r) => r.id === 'rpt_1').state).toBe('archived')
    await expect(detail(page).getByLabel('Report state')).toHaveValue('archived')
  })

  test('reopening a report while a state choice by the person is in flight shows that choice and never reads it on top', async ({ page }) => {
    const seen = await boot(page, { hold: { id: 'rpt_3', state: 'archived', apply: 'release' } })
    await openView(page, 'Inbox')
    await reportRow(page, 'Weekly summary').click()
    await expect(detail(page)).toContainText('Five fixes merged this week.')
    const back = stateAnswer(page, 'rpt_3', 'unread')
    await detail(page).getByLabel('Report state').selectOption('unread')
    await back
    await expect(detail(page).getByLabel('Report state')).toHaveValue('unread')
    await detail(page).getByLabel('Report state').selectOption('archived')                   // 서버가 아직 저장하지 않았다(붙잡힘)
    await expect.poll(() => seen.posted.filter((x) => x.id === 'rpt_3').length).toBe(2)
    await reportRow(page, 'Nightly build failed').click()
    await expect(detail(page)).toContainText('The login test timed out twice.')
    await reportRow(page, 'Weekly summary').click()
    await expect(page.getByText('Loading report…')).toBeVisible()                             // 조회가 보관 쓰기 뒤에 선다
    seen.release()
    await expect(detail(page).getByLabel('Report state')).toHaveValue('archived')
    expect(seen.posted.filter((x) => x.id === 'rpt_3').map((x) => x.state)).toEqual(['unread', 'archived'])   // 읽음을 얹지 않았다
    expect(seen.reports.find((r) => r.id === 'rpt_3').state).toBe('archived')
  })

  test('when another window archives the report while this window is hidden, the automatic read leaves it archived and shows that', async ({ page }) => {
    const seen = await boot(page)
    await openView(page, 'Inbox')
    const show = (state) => page.evaluate((value) => {
      Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => value })
      document.dispatchEvent(new Event('visibilitychange'))
    }, state)
    await show('hidden')
    await reportRow(page, 'Nightly build failed').click()
    await expect(detail(page)).toContainText('The login test timed out twice.')
    await page.waitForTimeout(800)
    expect(seen.posted).toEqual([])
    seen.reports.find((r) => r.id === 'rpt_1').state = 'archived'                             // 다른 창이 보관했다
    await show('visible')
    await expect(detail(page).getByLabel('Report state')).toHaveValue('archived')              // 조건부 쓰기(`if_state: unread`)라 보관이 덮이지 않고 그대로 돌아온다
    expect(seen.posted).toEqual([{ method: 'POST', id: 'rpt_1', state: 'read', if_state: 'unread' }])
    expect(seen.reports.find((r) => r.id === 'rpt_1').state).toBe('archived')
  })

  test('when another window archives the report while auto-mark-as-read is in flight, archived is never reverted to read (UI-3)', async ({ page }) => {
    const seen = await boot(page, { hold: { id: 'rpt_1', state: 'read', apply: 'release' } })
    await openView(page, 'Inbox')
    await reportRow(page, 'Nightly build failed').click()
    await expect.poll(() => seen.posted.length).toBe(1)
    expect(seen.posted[0]).toEqual({ method: 'POST', id: 'rpt_1', state: 'read', if_state: 'unread' })
    seen.reports.find((r) => r.id === 'rpt_1').state = 'archived'                             // 다른 창이 저장 직전에 보관했다
    seen.release()
    await expect(detail(page).getByLabel('Report state')).toHaveValue('archived')
    expect(seen.reports.find((r) => r.id === 'rpt_1').state).toBe('archived')
  })

  test('openings left while a write is in flight are skipped, so only the last one reads the report', async ({ page }) => {
    const seen = await boot(page, { hold: { id: 'rpt_1', state: 'read', apply: 'release' } })
    await openView(page, 'Inbox')
    await reportRow(page, 'Nightly build failed').click()
    await expect.poll(() => seen.posted.length).toBe(1)                                      // 읽음이 붙잡혔다
    const before = seen.reads.filter((id) => id === 'rpt_1').length
    for (let i = 0; i < 3; i += 1) {
      await reportRow(page, 'Weekly summary').click()
      await expect(detail(page)).toContainText('Five fixes merged this week.')
      await reportRow(page, 'Nightly build failed').click()
      await expect(page.getByText('Loading report…')).toBeVisible()
    }
    seen.release()
    await expect(detail(page).getByLabel('Report state')).toHaveValue('read')
    expect(seen.reads.filter((id) => id === 'rpt_1').length - before).toBe(1)                 // 지난 열기 셋 가운데 마지막 하나만 읽었다
  })

  test('a late write keeps its report from opening for at most about 15 seconds, and later writes still wait their turn', async ({ page }) => {
    test.setTimeout(60_000)
    const seen = await boot(page, { hold: { id: 'rpt_1', state: 'read', apply: 'arrival' } })  // 서버는 읽음을 저장했고 답만 늦다
    try {
      await openView(page, 'Inbox')
      await reportRow(page, 'Nightly build failed').click()
      await expect.poll(() => seen.posted.length).toBe(1)
      await reportRow(page, 'Weekly summary').click()
      await expect(detail(page)).toContainText('Five fixes merged this week.')
      const reopened = Date.now()
      await reportRow(page, 'Nightly build failed').click()
      await expect(page.getByText('Loading report…')).toBeVisible()
      await expect(detail(page)).toContainText('The login test timed out twice.', { timeout: 25_000 })
      const waited = Date.now() - reopened
      expect(waited).toBeGreaterThanOrEqual(14_000)                                           // 상한까지는 앞선 쓰기를 기다렸다
      expect(waited).toBeLessThan(25_000)
      await expect(detail(page).getByLabel('Report state')).toHaveValue('read')
      await detail(page).getByLabel('Report state').selectOption('unread')
      await page.waitForTimeout(600) // 열기 마감이 지나도 보류 중인 읽음 쓰기 뒤에 서야 한다.
      expect(seen.posted.map((x) => x.state)).toEqual(['read'])                              // 사람의 쓰기는 늦은 답을 기다린다 - 상한은 열기에만 있다
      const picked = stateAnswer(page, 'rpt_1', 'unread')
      seen.release()
      await picked
      expect(seen.posted.map((x) => x.state)).toEqual(['read', 'unread'])
      expect(seen.reports.find((r) => r.id === 'rpt_1').state).toBe('unread')
      await expect(detail(page).getByLabel('Report state')).toHaveValue('unread')            // 늦게 온 읽음의 답이 사람의 값을 덮지 않았다
    } finally { seen.release() }
  })

  test('a selected report opens above the waiting requests and is saved as read, and Back to requests brings them up again', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 640 })
    const seen = await boot(page, { reports: [...REPORTS, LONG_REPORT], requested: 10 })
    await openView(page, 'Inbox')
    const requests = page.getByTestId('inbox-tasks')
    await requests.getByTestId('inbox-task').last().scrollIntoViewIfNeeded()
    await reportRow(page, 'Long incident write-up').click()
    await expect(detail(page)).toContainText('Paragraph 1 of the incident timeline.')
    await expect(detail(page).getByRole('heading', { name: 'Long incident write-up' })).toBeInViewport()
    await expect(requests).not.toBeInViewport()
    await expect.poll(() => seen.posted).toEqual([{ method: 'POST', id: 'rpt_9', state: 'read', if_state: 'unread' }])
    await page.getByRole('button', { name: 'Back to requests' }).click()
    await expect(detail(page)).toHaveCount(0)
    await expect(requests.getByRole('heading', { name: /^Tasks/ })).toBeInViewport()
  })

  test('entering Inbox from a Needs you approval notice clears a previously opened report, while normal re-entry keeps it', async ({ page }) => {
    const runReq = {
      ...requestedTask(0),
      source: { kind: 'run_request', connection: 'conn-hermes' },
      assignee: { kind: 'team', structure_id: 'review-crew', name: 'Review crew' },
      revision: 1,
      run_request_view: { team_name: 'Review crew', structure_id: 'review-crew', stale: false, version_hash: 'abc123456789', nodes: [] },
    }
    await boot(page, { reports: [LONG_REPORT], requested: 0 })
    await page.route(/\/api\/tasks\?/, (route) => {
      const src = new URL(route.request().url()).searchParams.get('source')
      return route.fulfill({ json: src === 'run_request' ? { tasks: [runReq], total: 1 } : { tasks: [runReq], total: 1, run_requests: 1 } })
    })
    await page.route(new RegExp(`/api/tasks/${runReq.id}$`), (route) => route.fulfill({ json: runReq }))
    await openView(page, 'Inbox')
    await reportRow(page, 'Long incident write-up').click()
    await expect(detail(page)).toContainText('Paragraph 1 of the incident timeline.')
    // Normal re-entry (leave to Workspace, then re-open Inbox via palette) keeps the selected report.
    await railItem(page, 'Workspace').click()
    await openView(page, 'Inbox')
    await expect(detail(page)).toContainText('Paragraph 1 of the incident timeline.')
    // Entering from a Needs you approval notice clears the report so the approval card is right at the top.
    await railItem(page, 'Workspace').click()
    const popover = await openRailPopover(page, 'Needs you')
    await popover.getByTestId('needs-you-run-requests').click()
    await expect(panel(page)).toBeVisible()
    await expect(detail(page)).toHaveCount(0)
    await expect(panel(page).getByTestId('inbox-run-requests')).toBeInViewport()
  })
})

test('a narrow Tasks list truncates long status text without spilling into neighbouring columns', async ({ page }) => {
  await page.setViewportSize({ width: 410, height: 560 })
  const longStatus = task('run-narrow', 'Deploy billing migration to staging', { kind: 'team', id: 'review-crew', name: 'Review crew' },
    'waiting', { waiting_on: 'cost_approval', result: { available: true } })
  await boot(page, { tasks: [longStatus] })
  await openView(page, 'Tasks')
  const row = taskRow(page, 'Deploy billing migration to staging')
  const statusBox = await row.getByTestId('task-row-status').boundingBox()
  const resultBox = await row.getByTestId('task-row-result').boundingBox()
  expect(statusBox).toBeTruthy()
  expect(resultBox).toBeTruthy()
  expect(statusBox.x + statusBox.width).toBeLessThanOrEqual(resultBox.x)
})

// 아무도 로그인하지 않은 앱(`Continue offline`)에는 계정 메뉴가 없다(D710) - Runs 를 여는 보이는 길은 Tasks 의 머리 줄이다
test('with nobody signed in there is no account menu, and Tasks opens Runs', async ({ page }) => {
  await fixture(page, { sessions: SESSIONS, roster: ROSTER })
  await page.route(/\/api\/task-board(\?.*)?$/, (route) => route.fulfill({ json: { items: TASKS, total: TASKS.length, truncated: false, facets: { projects: [], teams: [], kinds: {} } } }))
  await page.goto('/')
  await openView(page, 'Tasks')
  await expect(accountItem(page)).toHaveCount(0)
  await page.getByRole('button', { name: 'Open Runs', exact: true }).click()
  await expect(page.getByTestId('runs-list')).toBeVisible({ timeout: 15_000 })
})

// 채팅 엔진의 실행 요청(D655)의 맡긴 쪽 - 엔진 연결이 아니라 요청한 엔진 에이전트와 그 스레드의 제목이다(D657). Inbox 카드 · 승인 창과 같은 글이고 스레드 id 는 없다
test.describe('a chat engine run request names the engine agent and its thread in Tasks (D657)', () => {
  const ENGINE = { kind: 'engine', id: 'chat-engine', name: 'Code reviewer', agent: 'reviewer', agent_name: 'Code reviewer', thread_title: 'Ship the billing fix' }
  const crew = { kind: 'team', id: 'review-crew', name: 'Review crew' }
  const asked = task(`task_${'e'.repeat(32)}`, 'Run the billing checks', crew, 'waiting', { source: 'delegated', waiting_on: 'run_request', requester: ENGINE })
  const untitled = task(`task_${'f'.repeat(32)}`, 'Run the release checks', crew, 'done', { source: 'delegated', requester: { ...ENGINE, thread_title: null } })

  test('the row and the Requested fact say which agent asked and in which thread, never the engine connection', async ({ page }) => {
    await boot(page, { tasks: [asked, untitled] })
    await page.route(new RegExp(`/api/task-board/${asked.ref}$`), (route) => route.fulfill({ json: {
      ...asked, schema: 'nabla.task_board/1', steps: [], history: [], code: null, waiting: null, result: { available: false, text: '' },
      retry: { available: false, run_id: null, reason: null }, links: { task_id: asked.ref, chat_id: null, team_id: 'review-crew', run_id: null },
      task: { id: asked.ref, permission: 'plan', connection: 'chat-engine', service: 'other', source: 'run_request', share_result: null,
        conversation_ref: null, start_error: null, approval: { state: 'pending', by: null, at: null, reason: null } } } }))
    await openView(page, 'Tasks')
    await expect(taskRow(page, 'Run the billing checks').getByTestId('task-row-assignee'))
      .toContainText('Review crew · From Code reviewer in Chat, in “Ship the billing fix”')
    await expect(taskRow(page, 'Run the release checks').getByTestId('task-row-assignee')).toContainText('From Code reviewer in Chat, in an engine thread')
    await expect(board(page)).not.toContainText('chat-engine')
    await taskRow(page, 'Run the billing checks').getByRole('button').first().click()
    const facts = page.getByTestId('task-detail-facts')
    await expect(facts).toContainText('From Code reviewer in Chat, in “Ship the billing fix”')
    await expect(facts).not.toContainText('chat-engine')
  })
})

// ── PR 그림(켤 때만) ───────────────────────────────────────────────────────
for (const theme of ['light', 'dark']) {
  for (const [label, viewport] of [['desktop', { width: 1440, height: 900 }], ['narrow', { width: 700, height: 800 }]]) {
    test(`capture the team faces and an opened report (${label}, ${theme})`, async ({ page }) => {
      test.skip(!SHOTS, 'Opt-in screenshots')
      mkdirSync(SHOTS, { recursive: true })
      await page.setViewportSize(viewport)
      await stub(page, { theme })
      await page.goto('/')
      await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
      const shot = async (name) => {
        await page.evaluate(() => document.fonts.ready)
        await page.mouse.move(viewport.width - 1, viewport.height - 1)
        await page.screenshot({ path: join(SHOTS, `${name}-${label}-${theme}.png`), animations: 'disabled' })
      }
      await openView(page, 'Tasks')
      await expect(taskRow(page, 'Fix the login race').getByTestId('task-row-team')).toBeVisible()
      await page.waitForFunction(() => [...document.images].every((img) => img.complete))
      await shot('tasks')
      await openView(page, 'Inbox')
      await expect(page.getByTestId('inbox-tab')).toBeVisible()
      await page.getByTestId('inbox-tab').getByTestId('report-row').filter({ hasText: 'Nightly build failed' }).first().click()
      await expect(page.getByTestId('report-detail')).toContainText('The login test timed out twice.')
      await expect(page.getByTestId('report-detail').getByLabel('Report state')).toHaveValue('read')
      await shot('inbox-report')
    })
  }
}
