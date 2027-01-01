import { test, expect } from './nablaTest.js'
import { stubAgentsTab } from './agentsTab.js'
import { agentHubTab, routinesTab } from './agentHub.js'
import { stubEngineChat } from './engineFixture.js'

test.skip(process.env.NABLA_MOCK_E2E !== '1', 'Requires an isolated mock instance')

const ROSTER = [
  { id: 'claude', name: 'Claude Code', harness_id: 'claude', runtime: 'cli', engine: { command: 'claude' } },
  { id: 'codex', name: 'Codex', harness_id: 'codex', runtime: 'cli', engine: { command: 'codex' } },
  { id: 'hermes', name: 'Hermes', harness_id: 'hermes', runtime: 'cli', engine: { command: 'hermes' } },
]
const routine = (id, name, overrides = {}) => ({
  id, name, kind: 'routine', runner: 'agent', enabled: false,
  owner: { agent_id: 'claude' }, description: 'Summarizes reports.',
  task: { template: 'Gather today’s reports.\n\nList the three most important blockers.' },
  trigger: { kind: 'schedule', cron: '0 9 * * 1-5', timezone: 'Asia/Seoul' },
  status: { next_run: '2099-01-03T00:00:00Z', completion: { result: 'completed', at: '2026-01-02T06:00:00Z', run_id: 'run_fixture' } },
  notify: { when: 'changed' }, ...overrides,
})
const DIGEST = routine('morning-digest', 'Morning digest')
const REVIEW = routine('release-review', 'Release review', { owner: { agent_id: 'codex' }, enabled: true })
const IMPORTED = routine('imported', 'Hermes daily', { runner: undefined, owner: { agent_id: 'hermes' },
  source: { job_id: 'daily', profile: 'work', paused_by_nabla: false }, run: { profile: 'work' } })
// Inbox 의 물음 조회는 같은 경로를 쓰지만 루틴 목록을 읽는 주기에 들지 않는다.
const listPath = (url) => url.pathname === '/api/automations/routines' && !url.searchParams.has('decisions')

async function fixtures(page, routines = [DIGEST], imported = [], agents = { roster: ROSTER }) {
  const state = { routines: structuredClone(routines), imported: structuredClone(imported) }
  await stubAgentsTab(page, agents)
  await page.route('**/api/automations/routines?decisions=pending', route => route.fulfill({ json: { questions: [] } }))
  await page.route(listPath, (route) => route.fulfill({ json: { routines: state.routines } }))
  await page.route('**/api/hermes-import/status', (route) => route.fulfill({ json: { routines: state.imported } }))
  return state
}
async function open(page) {
  await page.goto('/')
  await routinesTab(page).click()
}
const tab = (page) => page.getByTestId('automations-tab')
const row = (page, name = DIGEST.name) => tab(page).getByTestId('automation-row').filter({ hasText: name })
const toggle = (page) => tab(page).getByRole('switch', { name: 'Routine on' })
const action = (page, name) => page.getByTestId('context-menu').getByRole('menuitem', { name, exact: true })
const removeDialog = (page, name = DIGEST.name) => page.getByRole('dialog', { name: `Delete ${name}?` })

test('groups by schedule state, searches by owner and only shows registered routine definitions', async ({ page }) => {
  await fixtures(page, [DIGEST, REVIEW,
    routine('vendor-update', 'Vendor updater', { kind: 'service', source: 'windows_task_scheduler' }),
    routine('external', 'External job', { runner: undefined, source: 'wsl_crontab' }),
  ], [IMPORTED])
  await open(page)
  await expect(tab(page).getByRole('region', { name: 'On', exact: true }).getByTestId('automation-row')).toHaveCount(1)
  await expect(tab(page).getByRole('region', { name: 'Off', exact: true }).getByTestId('automation-row')).toHaveCount(2)
  await expect(row(page, REVIEW.name)).toHaveAttribute('aria-current', 'true')
  await page.getByRole('button', { name: 'Search routines', exact: true }).click()
  await page.getByRole('searchbox', { name: 'Search routines' }).fill('Hermes')
  await expect(tab(page).getByTestId('automation-row')).toHaveCount(1)
  // 둘째 줄은 일정뿐이다 - 에이전트 이름은 왼쪽 얼굴이 말하고 줄의 툴팁에 있다
  await expect(row(page, IMPORTED.name)).toContainText('Weekdays at 09:00')
  await expect(row(page, IMPORTED.name)).not.toContainText('· Hermes')
  await expect(row(page, IMPORTED.name).getByTestId('routine-open')).toHaveAttribute('title', 'Hermes')
  await row(page, IMPORTED.name).click({ button: 'right' })
  await expect(action(page, 'Edit')).toHaveAttribute('aria-disabled', 'true')
  await expect(action(page, 'Turn on')).toBeEnabled()
  await expect(action(page, 'Delete routine')).toBeEnabled()
})

// Hermes 원본 cron(인벤토리 `GET /api/automations?source=hermes`)은 Routines 에 서지 않는다(D745). 그 길이 켜진 잡 · 멈춘 잡 · 끝난
// 한 번 실행을 30개 내줘도 목록 · On/Off 수 · 검색은 Nabla 의 Routine 만 세고, 탭은 그 길을 부르지도 않는다.
const hermesJob = (n) => ({
  id: `hermes:profile-1:job-${n}`, name: n % 2 ? 'Unnamed job' : `Once on Nov ${16 + (n % 3)}`, kind: 'routine', source: 'hermes',
  source_ref: `profile-1:job-${n}`, schedule: n % 2 ? '0 * * * *' : '2026-11-16T09:00:00+09:00', enabled: n % 5 === 0,
  owner: { id: 'hermes', kind: 'agent', name: 'Hermes', confidence: 'exact' },
  details: { profile: 'profile-1', schedule_raw: n % 2 ? '0 * * * *' : '2026-11-16T09:00:00+09:00' },
})
async function hermesInventory(page) {
  const reads = []
  await page.route((url) => url.pathname === '/api/automations', (route) => {
    reads.push(route.request().url())
    return route.fulfill({ json: { items: Array.from({ length: 30 }, (_, n) => hermesJob(n)),
      sources: [{ source: 'hermes', status: 'ok', count: 30, errors: [] }] } })
  })
  return reads
}

test('Hermes cron jobs stay out of the list, the On and Off counts and search', async ({ page }) => {
  await fixtures(page, [DIGEST, REVIEW], [IMPORTED])
  const inventory = await hermesInventory(page)
  await open(page)
  await expect(tab(page).getByRole('region', { name: 'On', exact: true }).getByTestId('automation-row')).toHaveCount(1)
  await expect(tab(page).getByRole('region', { name: 'Off', exact: true }).getByTestId('automation-row')).toHaveCount(2)
  await expect(tab(page).getByTestId('automation-row')).toHaveCount(3)
  await expect(tab(page).getByText(/Unnamed job|Once on Nov/)).toHaveCount(0)
  await page.getByRole('button', { name: 'Search routines', exact: true }).click()
  await page.getByRole('searchbox', { name: 'Search routines' }).fill('Hermes')
  await expect(tab(page).getByTestId('automation-row')).toHaveCount(1)
  await expect(row(page, IMPORTED.name)).toBeVisible()
  expect(inventory).toEqual([])
})

test('with no Nabla routines the tab shows one empty state, even when Hermes has cron jobs', async ({ page }) => {
  await fixtures(page, [])
  const inventory = await hermesInventory(page)
  await open(page)
  const empty = page.getByTestId('automations-empty')
  await expect(empty).toBeVisible()
  await expect(empty).toHaveText(/^No routines yet\s*New routine$/)
  await expect(empty.getByRole('button', { name: 'New routine', exact: true })).toBeVisible()
  await expect(tab(page).getByTestId('automation-row')).toHaveCount(0)
  await expect(tab(page).getByRole('region', { name: 'On', exact: true })).toHaveCount(0)
  await expect(tab(page).getByRole('region', { name: 'Off', exact: true })).toHaveCount(0)
  expect(inventory).toEqual([])
})

test('shows four facts and keeps the schedule audit data in a quiet modal', async ({ page }) => {
  const task = Array.from({ length: 9 }, (_, n) => `Task line ${n + 1}`).join('\n')
  await fixtures(page, [{ ...DIGEST, task: { template: task } }])
  await open(page)
  const detail = page.getByTestId('routine-details')
  await expect(detail.locator('dt')).toHaveText(['Agent', 'Task', 'Schedule', 'Last run'])
  await expect(detail.getByTestId('routine-facts-agent')).toHaveText('Claude Code')
  // 상세의 Schedule 은 줄과 같은 말에 시간대를 붙인다(D572 2 - #910 부터 화면이 그렇게 그린다)
  await expect(detail.getByTestId('routine-facts-schedule')).toHaveText('Weekdays at 09:00 · Asia/Seoul')
  await expect(detail.getByTestId('routine-facts-next-run')).toHaveCount(0)
  await expect(detail.getByTestId('routine-facts-last-result')).toHaveText('Succeeded')
  await detail.getByRole('button', { name: 'Show more' }).click()
  await expect(detail.getByRole('button', { name: 'Show less' })).toBeVisible()
  await expect(page.getByTestId('routine-technical')).toHaveCount(0)
  // 몸통은 사실 표뿐이다 - 머리에 Run now 와 ⋯ 이 서고, 나머지 동작은 ⋯ 안에 있다
  await expect(detail.getByRole('button', { name: 'Technical details' })).toHaveCount(0)
  await expect(page.getByTestId('routine-run')).toHaveText('Run now')
  await page.getByTestId('routine-more').click()
  await expect(page.getByTestId('context-menu').getByRole('menuitem')).toHaveText(['Edit', 'History', 'Technical details', 'Delete routine'])
  await action(page, 'Technical details').click()
  const technical = page.getByRole('dialog', { name: 'Technical details' })
  await expect(technical.getByTestId('routine-technical-detail-schedule_raw')).toHaveText('0 9 * * 1-5')
  await expect(technical.getByTestId('routine-technical-timezone')).toHaveText('Asia/Seoul')
  await technical.getByRole('button', { name: 'Close' }).click()
  await expect(page.getByTestId('routine-more')).toBeFocused()
})

test('a routine made in Nabla chooses where its results are sent, under Alerts', async ({ page }) => {
  await fixtures(page)
  const body = (subscribed) => ({
    channels: [{ id: 'ops', name: 'Ops alerts', kind: 'slack', enabled: true }],
    subscriptions: { agent: {}, routine: subscribed ? { [DIGEST.id]: subscribed } : {} },
    events: { agent: [], routine: ['routine_result', 'routine_failed', 'approval_needed'] },
    defaults: { agent: [], routine: ['routine_result', 'routine_failed'] }, kinds: ['slack', 'buzz'],
  })
  await page.route('**/api/notifications', (route) => route.fulfill({ json: body(null) }))
  let saved = null
  await page.route(`**/api/notifications/subscriptions/routine/${DIGEST.id}`, (route) => {
    saved = route.request().postDataJSON()
    return route.fulfill({ json: body(saved) })
  })
  await open(page)
  const alerts = page.getByTestId('routine-details').getByTestId('routine-alerts')
  await expect(alerts.getByRole('switch', { name: 'Ops alerts' })).toBeHidden()                // 접힌 채로 선다
  await alerts.getByText('Alerts', { exact: true }).click()
  await expect(alerts.getByRole('switch', { name: 'Result' })).toBeChecked()
  await expect(alerts.getByRole('switch', { name: 'Needs approval' })).not.toBeChecked()
  await expect(alerts.getByRole('switch', { name: 'Chat replies too' })).toHaveCount(0)         // 에이전트에만 있는 칸이다
  await alerts.getByRole('switch', { name: 'Ops alerts' }).click()
  await alerts.getByRole('button', { name: 'Save', exact: true }).click()
  await expect.poll(() => saved).toEqual({ channels: ['ops'], events: ['routine_result', 'routine_failed'], chat: false, excerpt: false })
  await expect(alerts.getByRole('status')).toHaveText('Alerts saved')
})

test('the agent link and the owner filter chip round-trip through Agent Hub', async ({ page }) => {
  await fixtures(page, [DIGEST, REVIEW])
  await open(page)
  await row(page).getByTestId('routine-open').click()
  await page.getByTestId('routine-facts-agent').getByRole('button', { name: 'Claude Code' }).click()
  await expect(agentHubTab(page)).toBeVisible()
  await page.getByTestId('agent-detail-more').click()
  await page.getByRole('menuitem', { name: 'Routines', exact: true }).click()
  const chip = page.getByRole('button', { name: 'Clear Claude Code filter' })
  await expect(chip).toBeVisible()
  await expect(tab(page).getByTestId('automation-row')).toHaveCount(1)
  await chip.click()
  await expect(tab(page).getByTestId('automation-row')).toHaveCount(2)
})

test('a poll in flight cannot restore a toggled value', async ({ page }) => {
  await fixtures(page)
  let reads = 0
  let enabled = false
  let release
  const staleRead = new Promise((resolve) => { release = resolve })
  await page.route(listPath, async (route) => {
    const snapshot = { ...DIGEST, enabled }
    if (++reads === 2) await staleRead
    return route.fulfill({ json: { routines: [snapshot] } })
  })
  await page.route('**/morning-digest/enabled', (route) => {
    enabled = route.request().postDataJSON().enabled
    return route.fulfill({ json: { ...DIGEST, enabled } })
  })
  try {
    await open(page)
    await expect(toggle(page)).not.toBeChecked()
    await expect.poll(() => reads).toBeGreaterThanOrEqual(2)
    await toggle(page).press('Space')
    await expect(toggle(page)).toBeChecked()
    const stale = page.waitForResponse((response) => listPath(new URL(response.url())))
    release()
    await stale
    await expect(toggle(page)).toBeChecked()
  } finally { release() }
})

test('right-click, keyboard and the action button share the same enabled-routine delete flow', async ({ page }) => {
  const state = await fixtures(page, [{ ...DIGEST, enabled: true }, REVIEW])
  const requests = []
  await page.route('**/morning-digest/enabled', (route) => {
    requests.push(['enable', route.request().postDataJSON().enabled])
    state.routines[0].enabled = false
    return route.fulfill({ json: state.routines[0] })
  })
  await page.route('**/api/automations/routines/morning-digest', (route) => {
    requests.push([route.request().method()])
    state.routines.shift()
    return route.fulfill({ json: { deleted: true } })
  })
  await open(page)
  const entry = row(page)
  const button = entry.getByTestId('routine-open')
  await button.click({ button: 'right' })
  await expect(action(page, 'Delete routine')).toBeEnabled()
  await page.keyboard.press('Escape')
  await button.press('Shift+F10')
  await expect(action(page, 'Turn off')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(button).toBeFocused()
  await button.press('ContextMenu')
  await expect(action(page, 'Delete routine')).toBeEnabled()
  await page.keyboard.press('Escape')
  await entry.hover()
  await entry.getByRole('button', { name: 'Actions for Morning digest' }).click()
  await action(page, 'Delete routine').click()
  await expect(removeDialog(page)).toContainText("It's on. Nabla turns it off, then deletes it. Its run history is kept.")
  await removeDialog(page).getByRole('button', { name: 'Delete routine' }).click()
  await expect(entry).toHaveCount(0)
  await expect(row(page, REVIEW.name)).toHaveAttribute('aria-current', 'true')
  expect(requests).toEqual([['enable', false], ['DELETE']])
})

test('a failed delete leaves the routine off and retries only deletion', async ({ page }) => {
  const state = await fixtures(page, [{ ...DIGEST, enabled: true }])
  let turnedOff = 0
  let deletes = 0
  await page.route('**/morning-digest/enabled', (route) => {
    turnedOff += 1
    state.routines[0].enabled = false
    return route.fulfill({ json: state.routines[0] })
  })
  await page.route('**/api/automations/routines/morning-digest', (route) => {
    if (++deletes === 1) return route.fulfill({ status: 409, json: { detail: 'Could not lock this routine' } })
    state.routines = []
    return route.fulfill({ json: { deleted: true } })
  })
  await open(page)
  await page.getByTestId('routine-more').click()
  await page.getByTestId('routine-delete').click()
  await removeDialog(page).getByRole('button', { name: 'Delete routine' }).click()
  await expect(removeDialog(page)).toHaveCount(0)
  await expect(toggle(page)).not.toBeChecked()
  await expect(page.getByTestId('routine-notice').getByRole('alert')).toContainText("Turned it off, but couldn't delete it")
  await page.getByRole('button', { name: 'Try again' }).click()
  await expect(removeDialog(page)).toContainText('Its run history is kept.')
  await removeDialog(page).getByRole('button', { name: 'Delete routine' }).click()
  await expect(row(page)).toHaveCount(0)
  expect([turnedOff, deletes]).toEqual([1, 2])
})

test('running and busy rows keep History available with a duration and an Open run action', async ({ page }) => {
  const state = await fixtures(page, [{ ...DIGEST, enabled: true }])
  await page.route('**/morning-digest/run', (route) => {
    state.routines[0].status.active = 'run_active'
    return route.fulfill({ json: { status: 'running', run_id: 'run_active' } })
  })
  await page.route('**/morning-digest/events', (route) => route.fulfill({ json: { events: [
    { event: 'automation.fired', at: '2026-01-01T00:00:00Z', run_id: 'run_fixture' },
    { event: 'automation.completed', at: '2026-01-01T00:01:15Z', result: 'completed', run_id: 'run_fixture' },
  ] } }))
  await open(page)
  await page.getByTestId('routine-run').click()
  await expect(page.getByTestId('toast')).toContainText('Started Morning digest')
  await expect(page.getByTestId('toast').getByRole('button', { name: 'Open run' })).toBeVisible()
  await expect(row(page)).toContainText('Running')
  await row(page).click({ button: 'right' })
  await expect(action(page, 'Run now')).toHaveAttribute('title', "It's running now")
  await expect(action(page, 'Edit')).toHaveAttribute('aria-disabled', 'true')
  await expect(action(page, 'Delete routine')).toHaveAttribute('aria-disabled', 'true')
  await action(page, 'History').click()
  const history = page.getByTestId('routine-history-dialog')
  await expect(history).toContainText('Succeeded')
  await expect(history).toContainText('1m 15s')
  await expect(history.getByRole('button', { name: 'Open run' })).toBeVisible()
})

// Chat 에서 일하는 Routine(D823) - 에이전트 하나는 계정의 모델을 고르고, 특화 에이전트는 제 상한까지의 권한만 고른다
const CHAT_AGENTS = {
  roster: [{ ...ROSTER[0], agent_class: 'base', engine: { command: 'claude', model_id: 'claude-sub' } },
    { id: 'reviewer', name: 'Release reviewer', harness_id: 'claude', agent_class: 'custom', runtime: 'cli', engine: { command: 'claude', model_id: 'claude-sub' } }],
  models: [{ id: 'claude-sub', name: 'Claude Code', provider: 'anthropic', interface: 'cli', cli_model: 'claude-opus-5-6',
    submodels: ['claude-opus-5-6', 'claude-haiku-5-5'], submodel_labels: { 'claude-opus-5-6': 'Claude Opus 5.6', 'claude-haiku-5-5': 'Claude Haiku 5.5' },
    submodel_efforts: { 'claude-opus-5-6': ['low', 'high'], 'claude-haiku-5-5': [] } }],
}
const inChat = (id, name, chat, overrides) => routine(id, name, { schema: 2, enabled: true,
  chat: { permission: 'edits', conversation: 'new', worktree: false, ...chat }, ...overrides })
async function chatFixtures(page, routines) {
  await page.route((url) => url.pathname === '/api/projects', (route) => route.fulfill({ json: { projects: [{ project_id: 'p1', project_key: 'k1', name: 'nabla-dev' }] } }))
  await page.route((url) => url.pathname === '/api/engine/agents', (route) => route.fulfill({ json: { revision: 'r1',
    agents: [{ agentId: 'reviewer', enabled: true, runtimeModeCeiling: 'approval-required' }] } }))
  return fixtures(page, routines, [], CHAT_AGENTS)
}

test('a round skipped for a model that ended says which one and when', async ({ page }) => {
  await stubEngineChat(page)
  const why = "Node 'lead' → openai-deep-research: model retired (o3-deep-research, 2026-07-23 — 157d ago). Choose another model"
  const skipped = (reason, detail) => ({ completion: { result: 'skipped', at: '2026-12-23T06:00:00Z', reason, detail } })
  await chatFixtures(page, [
    inChat('team', 'Team round', {}, { status: skipped('team_unavailable', `This team can't start. ${why}`) }),
    inChat('report', 'Report round', {}, { status: skipped('model_ended', why) }),
    inChat('bare', 'Older round', {}, { status: skipped('model_ended', null) }),
  ])
  await open(page)
  const result = page.getByTestId('routine-details').getByTestId('routine-facts-last-result')
  for (const [name, said] of [['Team round', `This team can't start. ${why}`], ['Report round', why], ['Older round', 'Its model has ended']]) {
    await row(page, name).getByTestId('routine-open').click()
    await expect(result).toHaveText(`Skipped · ${said}`)
  }
})

test('a routine that works in Chat says what it may do, opens its threads and stays editable while it works', async ({ page }) => {
  await stubEngineChat(page)
  await chatFixtures(page, [
    inChat('fix-checks', 'Fix failing checks', { conversation: 'same', worktree: true, model: 'claude-opus-5-6', effort: 'high' }, { project_id: 'p1',
      status: { active: 'r3', active_chat: { thread_id: 'nabla-three' }, last_thread: 'nabla-one' } }),
    inChat('weekly', 'Weekly review', { permission: 'plan', conversation: 'fresh' }, { owner: { agent_id: 'reviewer' }, status: { last_thread: 'nabla-weekly',
      completion: { result: 'skipped', at: '2026-12-23T06:00:00Z', reason: 'agent_unavailable', detail: 'Release reviewer may not run with edits access.' } } }),
  ])
  await page.route('**/fix-checks/events', (route) => route.fulfill({ json: { events: [
    { event: 'automation.fired', at: '2026-12-21T00:00:00Z', round: 'r1', thread_id: 'nabla-one' },
    { event: 'automation.completed', at: '2026-12-21T00:01:15Z', result: 'completed', round: 'r1', thread_id: 'nabla-one' },
    { event: 'automation.skipped', at: '2026-12-22T00:00:00Z', reason: 'engine_off' },
    { event: 'automation.fired', at: '2026-12-23T00:00:00Z', round: 'r3', thread_id: 'nabla-three' },
  ] } }))
  await open(page)
  const detail = page.getByTestId('routine-details')
  const fact = (key) => detail.getByTestId(`routine-facts-${key}`)
  await row(page, 'Weekly review').getByTestId('routine-open').click()
  await expect(detail.locator('dt')).toHaveText(['Agent', 'Permission', 'Thread', 'Task', 'Schedule', 'Last run'])
  await expect(fact('permission')).toHaveText('Plan')
  await expect(fact('last-result')).toHaveText('Skipped · Release reviewer may not run with edits access')

  await row(page, 'Fix failing checks').getByTestId('routine-open').click()
  await expect(detail.locator('dt')).toHaveText(['Agent', 'Model', 'Permission', 'Project', 'Thread', 'Task', 'Schedule', 'Last run'])
  await expect(fact('model')).toHaveText('Claude Opus 5.6 · High')
  await expect(fact('permission')).toHaveText('Auto-accept edits')
  await expect(fact('project')).toHaveText('nabla-dev · New worktree')
  await expect(fact('thread')).toHaveText('Same thread')
  await expect(fact('last-result')).toHaveText('Running')
  await row(page, 'Fix failing checks').click({ button: 'right' })
  await expect(action(page, 'Run now')).toHaveAttribute('title', "It's running now")
  await expect(action(page, 'Edit')).not.toHaveAttribute('aria-disabled', 'true')
  await action(page, 'Delete routine').click()
  await expect(removeDialog(page, 'Fix failing checks')).toContainText('Its run history and threads are kept.')
  await removeDialog(page, 'Fix failing checks').getByRole('button', { name: 'Cancel' }).click()

  await page.getByTestId('routine-more').click()
  await page.getByTestId('routine-history').click()
  const lines = page.getByTestId('routine-history-dialog').getByTestId('routine-history-line')
  await expect(lines).toHaveCount(3)
  await expect(lines.nth(1)).toContainText("Skipped · Chat isn't running")
  await expect(lines.nth(1).getByRole('button')).toHaveCount(0)
  await expect(lines.last()).toContainText('1m 15s')
  await lines.last().getByRole('button', { name: 'Open in Chat' }).click()
  await expect.poll(() => page.evaluate(() => window.__fakeRuntime?.calls('openThread'))).toEqual(['nabla-one'])
  await routinesTab(page).click()
  await detail.getByRole('button', { name: 'Open in Chat' }).click()
  await expect.poll(() => page.evaluate(() => window.__fakeRuntime.calls('openThread'))).toEqual(['nabla-one', 'nabla-three'])
})

test('a routine set to work in Chat is saved with its permission, thread, place and model', async ({ page }) => {
  const state = await chatFixtures(page, [DIGEST])
  const sent = []
  await page.route('**/api/automations/routines/morning-digest', (route) => {
    sent.push(route.request().postDataJSON())
    state.routines = [{ ...DIGEST, ...sent.at(-1) }]
    return route.fulfill({ json: state.routines[0] })
  })
  await open(page)
  const edit = page.getByRole('dialog', { name: 'Edit routine' })
  const field = (key) => edit.getByTestId(`routine-${key}`)
  const reopen = async () => {
    await page.getByTestId('routine-more').click()
    await page.getByTestId('routine-edit').click()
  }
  const save = async () => {
    await edit.getByRole('button', { name: 'Save', exact: true }).click()
    await expect(edit).toHaveCount(0)
    return sent.at(-1)
  }
  await reopen()
  await expect(field('runs-in')).toHaveValue('report')
  await expect(field('permission')).toHaveCount(0)
  await field('runs-in').selectOption('chat')
  await expect(field('permission').locator('option')).toHaveText(['Plan', 'Supervised', 'Auto-accept edits', 'Auto', 'Full access'])
  await expect(field('permission')).toHaveValue('edits')
  await field('permission').selectOption('full')
  await field('thread').selectOption('same')
  await expect(edit.getByLabel('Work in a new worktree')).toHaveCount(0)
  await field('project').selectOption('p1')
  await edit.getByLabel('Work in a new worktree').check()
  await edit.getByText('Run options').click()
  await expect(edit.getByLabel('Allow web access')).toHaveCount(0)
  await field('model').selectOption('claude-opus-5-6')
  await field('effort').selectOption('high')
  await field('model').selectOption('claude-haiku-5-5')
  await expect(field('effort')).toHaveCount(0)
  await field('model').selectOption('claude-opus-5-6')
  await expect(field('effort')).toHaveValue('')
  await field('effort').selectOption('low')
  await expect(field('time-limit').locator('option:checked')).toHaveText('1 hour')
  await field('time-limit').selectOption({ label: '4 hours' })
  expect(await save()).toMatchObject({ project_id: 'p1', network: false, limits: { runtime_seconds: 14400 },
    chat: { permission: 'full', conversation: 'same', worktree: true, model: 'claude-opus-5-6', effort: 'low' } })

  // 특화 에이전트로 바꾸면 앞 에이전트의 모델은 떨어지고 권한은 그 에이전트의 상한까지다
  await reopen()
  await field('agent-menu').click()
  await edit.getByRole('menuitemradio', { name: 'Release reviewer' }).click()
  await expect(field('permission').locator('option')).toHaveText(['Plan', 'Supervised'])
  await expect(field('permission')).toHaveValue('ask')
  await edit.getByText('Run options').click()
  await expect(field('model')).toHaveCount(0)
  expect((await save()).chat).toEqual({ permission: 'ask', conversation: 'same', worktree: true })

  // 읽고 보고만 하는 것도 그 프로젝트의 폴더에서 돈다
  await reopen()
  await field('runs-in').selectOption('report')
  await expect(field('project')).toHaveValue('p1')
  const report = await save()
  expect([report.chat, report.project_id, report.owner]).toEqual([undefined, 'p1', { agent_id: 'reviewer' }])
  const detail = page.getByTestId('routine-details')
  await expect(detail.locator('dt')).toHaveText(['Agent', 'Project', 'Task', 'Schedule', 'Last run'])
  await expect(detail.getByTestId('routine-facts-project')).toHaveText('nabla-dev')
})

const TRIAGE = routine('triage', 'Triage', {
  enabled: true, limits: { daily_runs: 20, runtime_seconds: 300, max_calls: 1 }, trigger: { kind: 'webhook', timezone: 'UTC', hook: 'a1b2c3d4e5f60718',
    filters: [{ path: 'body.action', op: 'in', values: ['opened', 'reopened'] }], signature: { header: 'x-hub-signature-256', encoding: 'hex', prefix: 'sha256=' } },
  status: { completion: { result: 'completed', at: '2026-01-02T06:00:00Z', run_id: 'run_fixture' } },
})

test('a routine on a webhook shows its address, what stops requests, its rules and what came', async ({ page }) => {
  await fixtures(page, [TRIAGE])
  const address = (token) => `https://connect.example.com/v1/devices/dev_here/hooks/${token}`
  let view = { state: 'sign_in', url: address('nhk_one'), has_secret: true, requests: [] }
  const link = { signed_in: false, account: null, this_device: { device_id: 'dev_here', name: 'Office PC', host_enabled: false } }
  await page.route('**/api/connect/status', (route) => route.fulfill({ json: link }))
  await page.route('**/api/connect/settings', (route) => {
    link.this_device.host_enabled = route.request().postDataJSON().host_enabled
    view = { ...view, state: 'ready' }
    return route.fulfill({ json: link })
  })
  await page.route('**/api/automations/routines/triage/webhook', (route) => route.fulfill({ json: view }))
  await page.route('**/api/automations/routines/triage/webhook/address', (route) => {
    view = { ...view, url: address('nhk_two') }
    return route.fulfill({ json: view })
  })
  await page.route('**/api/automations/routines/triage/webhook/requests/*', (route) => route.fulfill({ json: {
    method: 'POST', query: '', headers: { 'x-github-event': 'issues' }, body: '{"action":"labeled"}' } }))
  await open(page)
  const detail = page.getByTestId('routine-details')
  const connect = detail.getByTestId('routine-webhook-connect')
  await expect(row(page, 'Triage')).toContainText('On a webhook')
  await expect(detail.locator('dt')).toHaveText(['Agent', 'Task', 'Schedule', 'Address', 'Rules', 'Last run'])
  await expect(detail.getByTestId('routine-webhook-rules').locator('li')).toHaveText(['body.action is one of opened, reopened', 'Signed in x-hub-signature-256'])
  await expect(connect).toHaveText('Sign in to receive requests')

  // 로그인은 됐고 이 컴퓨터가 닫혀 있다 - 켜면 주소가 산다
  Object.assign(link, { signed_in: true, account: { email: 'pat@example.com' } })
  view = { ...view, state: 'off' }
  await expect(connect).toHaveText('Allow connections to receive requests')
  await connect.click()
  await expect(detail.getByText('Works while this computer is on')).toBeVisible()
  expect(link.this_device.host_enabled).toBe(true)

  await expect(detail.getByLabel('Webhook address')).toHaveValue(address('nhk_one'))
  await detail.getByRole('button', { name: 'New address' }).click()
  await page.getByRole('dialog', { name: /Make a new address/ }).getByRole('button', { name: 'New address' }).click()
  await expect(detail.getByLabel('Webhook address')).toHaveValue(address('nhk_two'))

  view = { ...view, requests: [
    { id: 'a'.repeat(12), at: '2026-01-02T06:10:00Z', outcome: 'filtered', detail: 'body.action', count: 3, kept: true },
    { id: 'b'.repeat(12), at: '2026-01-02T06:00:00Z', outcome: 'started', run_id: 'run_fixture', kept: false },
  ] }
  await expect(detail.getByTestId('routine-webhook-last')).toContainText('Filtered out · body.action')
  await detail.getByRole('button', { name: 'All requests' }).click()
  const [filtered, started] = await page.getByTestId('routine-requests-dialog').getByTestId('routine-request').all()
  await expect(filtered).toContainText('3 requests')
  await filtered.getByRole('button', { name: 'Show' }).click()
  await expect(filtered.locator('pre')).toHaveText(/^POST\s+x-github-event: issues\s+\{\s+"action": "labeled"\s+\}$/)
  await expect(started.getByRole('button', { name: 'Show' })).toHaveCount(0)
  await expect(started.getByRole('button', { name: 'Open run' })).toBeVisible()
})

test('creates, selects, edits and deletes a stored routine', async ({ page }) => {
  await stubAgentsTab(page, { roster: ROSTER })
  await open(page)
  await page.getByRole('region', { name: 'Routine list', exact: true }).getByRole('button', { name: 'New routine' }).click()
  const create = page.getByRole('dialog', { name: 'New routine' })
  const name = `Inbox triage ${Date.now()}`
  await create.getByLabel('Name', { exact: true }).fill(name)
  await create.getByLabel('Short description').fill('Reviews incoming items for blockers.')
  await create.getByTestId('routine-agent-menu').click()
  await create.getByRole('menuitemradio', { name: 'Claude Code' }).click()
  await create.getByLabel('Task instructions').fill('Group incoming items by severity.')
  await create.getByRole('combobox', { name: 'Schedule', exact: true }).selectOption('once')
  await create.getByRole('combobox', { name: 'Time zone', exact: true }).fill('Asia/Seoul')
  await create.getByLabel('Run date and time').fill('2099-01-03T09:30')
  await create.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(create).toHaveCount(0)

  const entry = row(page, name)
  await expect(entry).toHaveAttribute('aria-current', 'true')
  await entry.getByTestId('routine-open').press('Shift+F10')
  await action(page, 'Edit').click()
  const edit = page.getByRole('dialog', { name: 'Edit routine' })
  await expect(edit.getByLabel('Run date and time')).toHaveValue('2099-01-03T09:30')
  await edit.getByLabel('Task instructions').fill('Summarize urgent items by severity.')
  await edit.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByTestId('routine-facts-task')).toHaveText('Summarize urgent items by severity.')

  // 고른 요일은 cron 으로, 간격은 분으로 저장되고 다시 열면 고른 그대로다
  const reopen = async () => {
    await page.getByTestId('routine-more').click()
    await page.getByTestId('routine-edit').click()
  }
  const schedule = edit.getByRole('combobox', { name: 'Schedule', exact: true })
  const day = (name) => edit.getByRole('group', { name: 'Days' }).getByRole('button', { name })
  const save = edit.getByRole('button', { name: 'Save', exact: true })
  await reopen()
  await schedule.selectOption('days')
  await expect(save).toBeDisabled()
  await day('Thu').click()
  await day('Mon').click()
  await save.click()
  await expect(page.getByTestId('routine-facts-schedule')).toHaveText('Mon and Thu at 09:00 · Asia/Seoul')
  await reopen()
  await expect(day('Mon')).toHaveAttribute('aria-pressed', 'true')
  await expect(day('Tue')).toHaveAttribute('aria-pressed', 'false')
  await schedule.selectOption('interval')
  await expect(edit.getByRole('combobox', { name: 'Time zone' })).toHaveCount(0)
  await edit.getByLabel('Minutes between runs').fill('90')
  await save.click()
  await expect(page.getByTestId('routine-facts-schedule')).toHaveText('Every 90 minutes')
  await expect(entry).toContainText('Every 90 minutes')
  await expect(page.getByTestId('routine-run')).toBeEnabled()

  // 바깥의 요청으로 돌게 한다 - 비밀 없는 서명은 서버가 받지 않고, 고른 조건은 다시 열면 그대로다
  await reopen()
  await schedule.selectOption('webhook')
  await expect(edit.getByRole('combobox', { name: 'Time zone' })).toHaveCount(0)
  await edit.getByLabel('Runs per day').fill('12')
  await edit.getByText('Webhook options').click()
  await edit.getByRole('button', { name: 'Add filter' }).click()
  await edit.getByLabel('Filter 1 path').fill('body.action')
  await edit.getByLabel('Filter 1 test').selectOption('in')
  await edit.getByLabel('Filter 1 value').fill('opened, reopened')
  await edit.getByLabel('Signature header').fill('X-Hub-Signature-256')
  await save.click()
  await expect(edit.getByText('Enter the signing secret of the service that sends the webhook')).toBeVisible()
  await edit.getByLabel('Signature header').fill('')
  await edit.getByLabel('Skip repeats of').fill('{{headers.x-github-delivery}}')
  await save.click()
  await expect(page.getByTestId('routine-facts-schedule')).toHaveText('On a webhook')
  await expect(page.getByTestId('routine-webhook-rules').locator('li')).toHaveText(
    ['body.action is one of opened, reopened', 'Skips repeats of {{headers.x-github-delivery}}'])
  await reopen()
  await expect(edit.getByLabel('Runs per day')).toHaveValue('12')
  await expect(edit.getByLabel('Filter 1 value')).toHaveValue('opened, reopened')
  await edit.getByRole('button', { name: 'Remove filter 1' }).click()
  await schedule.selectOption('interval')
  await save.click()
  await expect(page.getByTestId('routine-facts-schedule')).toHaveText('Every hour')
  await expect(page.getByTestId('routine-webhook-address')).toHaveCount(0)

  // Chat 에서 일하게 하고 다시 보고서로 돌린다 - 서버가 저장한 그대로 선다
  await reopen()
  await edit.getByTestId('routine-runs-in').selectOption('chat')
  await edit.getByTestId('routine-permission').selectOption('ask')
  await edit.getByTestId('routine-thread').selectOption('fresh')
  await save.click()
  await expect(page.getByTestId('routine-facts-permission')).toHaveText('Supervised')
  await expect(page.getByTestId('routine-facts-thread')).toHaveText('Same thread, fresh session')
  await reopen()
  await expect(edit.getByTestId('routine-thread')).toHaveValue('fresh')
  await edit.getByTestId('routine-runs-in').selectOption('report')
  await save.click()
  await expect(page.getByTestId('routine-facts-permission')).toHaveCount(0)

  await toggle(page).click()
  await expect(toggle(page)).toBeChecked()
  await page.getByTestId('routine-more').click()
  await page.getByTestId('routine-delete').click()
  await removeDialog(page, name).getByRole('button', { name: 'Delete routine' }).click()
  await expect(entry).toHaveCount(0)
})
