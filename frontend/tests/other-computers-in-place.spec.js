// D919 - 본인의 다른 컴퓨터의 Routines 와 Inbox 를 그 자리에서 보고 다루는 화면 시험.
// 실제 두 앱과 릴레이는 tests/surface/test_away_lists.py 가 잰다.
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { test, expect } from './nablaTest.js'
import { agentHubTab, routinesTab } from './agentHub.js'
import { stubPictures, stubTeams } from './agentHubFixtures.js'
import { stubAdoptAll } from './adoptAll.js'
import { engineSurface, engineViewsReady, hostValue, runtimeCalls, stubEngineChat, stubEngineRequests } from './engineFixture.js'
import { needRows, openNeed, pickTab, quietInbox } from './frame.js'
import { LAPTOP, twoComputers } from './otherComputerFixture.js'
import { drawn } from './pictures.js'

const OLD_PC = { device_id: 'dev_old', name: 'Old PC', engine_environment_id: 'env-old', connected: true, online: true }
const REQUEST_ID = 'sur_' + 'a'.repeat(32)

const LOCAL_ROUTINE = {
  id: 'local-digest',
  name: 'Local morning digest',
  kind: 'routine',
  runner: 'agent',
  enabled: true,
  owner: { agent_id: 'codex' },
  task: { template: 'Summarize local work.' },
  trigger: { kind: 'schedule', cron: '0 8 * * 1-5', timezone: 'Asia/Seoul' },
  notify: { when: 'changed' },
  status: { active: false, next_run: '2099-01-03T08:00:00Z', completion: { result: 'completed', at: '2026-12-31T08:00:00Z' } },
}

const awayRoutinesPayload = (overrides = {}) => ({
  routines: [
    {
      id: 'team-ops',
      name: 'Ops check',
      kind: 'routine',
      runner: 'team',
      enabled: true,
      mode: 'research',
      project_id: 'proj_w',
      consent: 'mark-ops',
      imported: false,
      pending_requests: 2,
      owner: { team_id: 'ops-team' },
      task: { template: 'Check build status and open failures.' },
      trigger: { kind: 'schedule', cron: '0 9 * * 1-5', timezone: 'Asia/Seoul' },
      notify: { when: 'changed' },
      status: { active: false, next_run: '2099-01-03T09:00:00Z', completion: { result: 'completed', at: '2026-12-31T09:00:00Z' } },
    },
    {
      id: 'hand-made',
      name: 'Manual review',
      kind: 'routine',
      runner: 'agent',
      enabled: false,
      consent: 'mark-manual',
      imported: false,
      pending_requests: 0,
      owner: { agent_id: 'claude' },
      turned_off: { by: 'basic:codex', name: 'Codex', reason: 'Waiting on key', at: '2026-12-31T10:00:00Z' },
      task: { template: 'Review open pull requests.' },
      trigger: { kind: 'schedule', cron: '0 10 * * 1-5', timezone: 'Asia/Seoul' },
      notify: { when: 'changed' },
      chat: { permission: 'edits', conversation: 'same', model: 'claude-opus-5-6', effort: 'high' },
      status: { active: false, last_thread: 'thread:review:1', completion: { result: 'failed', at: '2026-12-31T08:00:00Z', reason: 'runtime_exceeded' } },
    },
    {
      id: 'hermes-0123456789abcdef01234567',
      name: 'Imported Hermes job',
      kind: 'routine',
      enabled: true,
      imported: true,
      pending_requests: 0,
      owner: { agent_id: 'claude' },
      task: { template: 'Check Hermes daily report.' },
      trigger: { kind: 'schedule', cron: '0 7 * * *', timezone: 'UTC' },
      notify: { when: 'changed' },
      status: { active: false, next_run: '2099-01-03T07:00:00Z', completion: { result: 'completed', at: '2026-12-31T07:00:00Z' } },
    },
  ],
  agents: [{ id: 'claude', name: 'Claude Code', harness_id: 'claude', engine: { model_id: 'claude-code' } }],
  teams: [{ meta: { id: 'ops-team', name: 'Ops Team' } }],
  projects: [{ project_id: 'proj_w', name: 'Widget App' }],
  models: [{ id: 'claude-code', interface: 'cli', provider: 'anthropic', cli_model: 'claude-opus-5-6', submodels: ['claude-opus-5-6'] }],
  ...overrides,
})

const awayWaitingPayload = () => ({
  cards: [
    {
      itemId: 'card:1',
      threadId: 'thread:p:1',
      tool: 'nabla_build_agent',
      threadTitle: 'Build helper agent',
      names: ['Helper Bot'],
      count: 1,
      question: null,
      sender: { name: 'Editor', agent_id: 'editor' },
      shownAt: '2027-01-01T09:00:00Z',
    },
  ],
  requests: [
    {
      threadId: 'thread:cmd:1',
      requestId: 'req:cmd:1',
      kind: 'command',
      title: 'Run this?',
      agent: { name: 'Claude Code', rosterAgent: 'claude' },
      createdAt: '2027-01-01T09:10:00Z',
    },
  ],
  routines: [
    {
      id: REQUEST_ID,
      kind: 'routine',
      state: 'pending',
      change: 'create',
      turns_on: true,
      name: 'Nightly scan',
      by: 'basic:claudeAgent',
      by_name: 'Claude Code',
      created_at: '2027-01-01T09:15:00Z',
      after: { id: 'nightly-scan', name: 'Nightly scan', enabled: true, owner: { agent_id: 'claude' } },
    },
  ],
  others: { cost: 2, run: 1 },
})

const awaySetupDetail = () => ({
  request: {
    id: REQUEST_ID,
    kind: 'routine',
    state: 'pending',
    change: 'create',
    thread_id: 'thread:setup:1',
    before: null,
    after: {
      id: 'nightly-scan',
      name: 'Nightly scan',
      kind: 'routine',
      runner: 'agent',
      enabled: true,
      owner: { agent_id: 'claude' },
      task: { template: 'Run nightly security checks.' },
      trigger: { kind: 'schedule', cron: '0 2 * * *', timezone: 'UTC' },
      notify: { when: 'changed' },
      chat: { permission: 'edits', conversation: 'new', model: 'claude-opus-5-6', effort: 'high' },
      limits: { runtime_seconds: 3600 },
    },
    by: 'basic:claudeAgent',
    by_name: 'Claude Code',
    mark: 'mark-setup-1',
    asked_mark: 'mark-setup-1',
    raises: ['permission'],
    warnings: [],
    choices: { permission: ['plan', 'ask', 'edits', 'auto'], runtime_seconds: [1800, 3600, 7200] },
    problem: null,
  },
  agents: [{ id: 'claude', name: 'Claude Code', harness_id: 'claude', engine: { model_id: 'claude-code' } }],
  teams: [],
  projects: [],
  models: [{ id: 'claude-code', interface: 'cli', provider: 'anthropic', cli_model: 'claude-opus-5-6', submodels: ['claude-opus-5-6'] }],
})

async function stubTheme(page, theme) {
  if (!theme) return
  await page.route('**/api/settings', async (route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    const response = await route.fetch()
    return route.fulfill({ response, json: { ...await response.json(), theme } })
  })
}

async function shot(page, name) {
  const dir = process.env.NABLA_D919_SHOTS
  if (!dir) return
  mkdirSync(dir, { recursive: true })
  await page.screenshot({ path: join(dir, `${name}.png`), animations: 'disabled' })
}

test('picking another computer in Routines stays in the tab, toggles, runs, handles imported/turned_off/refusal/older', async ({ page }) => {
  await stubAdoptAll(page)
  await quietInbox(page)
  await twoComputers(page)
  await stubEngineChat(page)
  await page.route((url) => url.pathname === '/api/automations/routines', (route) => route.fulfill({ json: { routines: [LOCAL_ROUTINE] } }))
  await page.route('**/api/hermes-import/status', (route) => route.fulfill({ json: { routines: [] } }))

  const state = awayRoutinesPayload()
  const calls = []
  let refuseNext = null
  let listError = null
  await page.route('**/api/computers/dev_laptop/api/chat-cards/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname.split('/api/chat-cards/').at(-1)
    const body = req.method() === 'POST' ? req.postDataJSON() : null
    calls.push([req.method(), path, body])
    if (path === 'waiting') return route.fulfill({ json: { cards: [], requests: [], routines: [], others: {} } })
    if (path === 'routines' && req.method() === 'GET') {
      if (listError) return route.fulfill(listError)
      return route.fulfill({ json: state })
    }
    if (refuseNext) {
      const reply = refuseNext
      refuseNext = null
      return route.fulfill(reply)
    }
    const turn = path.match(/^routines\/([^/]+)\/(on|off)$/)
    if (turn) {
      const [, id, verb] = turn
      const target = state.routines.find((r) => r.id === id)
      if (target) {
        target.enabled = verb === 'on'
        if (verb === 'on') delete target.turned_off
      }
      return route.fulfill({ json: { id } })
    }
    const runMatch = path.match(/^routines\/([^/]+)\/run$/)
    if (runMatch) {
      const target = state.routines.find((r) => r.id === runMatch[1])
      if (target) target.status = { ...target.status, active: true }
      return route.fulfill({ json: { status: 'running', reason: null } })
    }
    return route.fallback()
  })

  await page.goto('/')
  await routinesTab(page).click()
  const tab = page.getByTestId('automations-tab')
  await expect(tab).toBeVisible()
  await expect(tab.getByTestId('routine-host-selector')).toHaveCount(0)               // 상세 머리의 둘째 고르기는 사라졌다
  await expect(tab.getByTestId('automation-row')).toContainText(['Local morning digest'])

  // 다른 컴퓨터(Laptop)를 고른다 - Chat 으로 튀지 않고 Routines 에 머문다
  const trigger = page.getByTestId('routines-host-selector-trigger')
  await expect(trigger).toHaveText('Office PC')
  await trigger.press('Enter')
  await page.getByTestId('routines-host-selector-option-dev_laptop').getByRole('option').press('Enter')
  await expect(trigger).toBeFocused()
  await expect(trigger).toHaveText('Laptop')
  await expect(tab).toBeVisible()
  expect(await runtimeCalls(page, 'openEnvironment')).toEqual([])
  await expect(tab.getByRole('button', { name: 'New routine', exact: true })).toHaveCount(0)

  // Laptop 의 목록과 대기 수(`2 pending`)가 보인다
  await expect(tab.getByTestId('automation-row').filter({ hasText: 'Ops check' })).toContainText('2 pending')
  await expect(tab.getByTestId('automation-row').filter({ hasText: 'Manual review' })).toBeVisible()
  await expect(tab.getByTestId('automation-row').filter({ hasText: 'Imported Hermes job' })).toBeVisible()

  // 줄 메뉴에는 되는 동작(Run now · Turn off)만 있다
  await tab.getByTestId('automation-row').filter({ hasText: 'Ops check' }).click({ button: 'right' })
  await expect(page.getByTestId('context-menu').getByRole('menuitem')).toHaveText(['Run now', 'Turn off'])
  await page.keyboard.press('Escape')

  // 가져온 Hermes 루틴은 스위치와 Run now 와 메뉴가 없다
  const importedRow = tab.getByTestId('automation-row').filter({ hasText: 'Imported Hermes job' })
  await importedRow.getByTestId('routine-open').click()
  await expect(tab.getByTestId('routine-toggle')).toHaveCount(0)
  await expect(tab.getByTestId('routine-run')).toHaveCount(0)
  await expect(importedRow.getByRole('button', { name: /Actions for/ })).toHaveCount(0)

  // 에이전트가 꺼 둔 루틴은 까닭을 보이고 스위치로 다시 켤 수 있다
  await tab.getByTestId('automation-row').filter({ hasText: 'Manual review' }).getByTestId('routine-open').click()
  await expect(tab.getByTestId('routine-facts-turned-off')).toContainText('Turned off by Codex')
  await expect(tab.getByTestId('routine-facts-turned-off')).toContainText('Waiting on key')
  await tab.getByTestId('routine-toggle').click()
  await expect.poll(() => calls.filter(([m, p]) => m === 'POST' && p === 'routines/hand-made/on')).toEqual([
    ['POST', 'routines/hand-made/on', { seen: 'mark-manual' }],
  ])
  await expect(tab.getByTestId('routine-toggle')).toBeChecked()

  // 끄기와 Run now 가 알맞은 주소와 본문으로 간다
  await tab.getByTestId('automation-row').filter({ hasText: 'Ops check' }).getByTestId('routine-open').click()
  await tab.getByTestId('routine-toggle').click()
  await expect.poll(() => calls.filter(([m, p]) => m === 'POST' && p === 'routines/team-ops/off')).toEqual([
    ['POST', 'routines/team-ops/off', { seen: 'mark-ops' }],
  ])
  await expect(tab.getByTestId('routine-toggle')).not.toBeChecked()

  await tab.getByTestId('routine-run').click()
  await expect.poll(() => calls.filter(([m, p]) => m === 'POST' && p === 'routines/team-ops/run')).toEqual([
    ['POST', 'routines/team-ops/run', { seen: 'mark-ops' }],
  ])
  await expect(tab.getByTestId('routine-facts-last-result')).toHaveText('Running')

  // 거절(409)은 스위치를 되돌리고 서버의 말을 보인다
  refuseNext = { status: 409, json: { detail: 'Routine settings changed. Review it again' } }
  await tab.getByTestId('routine-toggle').click()
  await expect(tab.getByTestId('routine-notice')).toContainText('routine settings changed')
  await expect(tab.getByTestId('routine-toggle')).not.toBeChecked()

  // 옛 판(403 code 없음)은 조용한 한 줄을 보이고 이 PC 로 돌아갈 수 있다
  listError = { status: 403, json: { detail: 'Not open' } }
  await trigger.click()
  await page.getByTestId('routines-host-selector-option-dev_self').getByRole('option').click()
  await expect(tab.getByTestId('automation-row')).toContainText(['Local morning digest'])
  await trigger.click()
  await page.getByTestId('routines-host-selector-option-dev_laptop').getByRole('option').click()
  await expect(tab.getByTestId('other-routines-error')).toContainText('Update Nabla on Laptop')
})

test('Inbox shows remote waiting items, counts them, approves a routine request via D918, and opens remote chats', async ({ page }) => {
  await stubAdoptAll(page)
  await quietInbox(page)
  await twoComputers(page, { devices: [LAPTOP, OLD_PC] })
  await stubEngineChat(page)
  await stubEngineRequests(page, { requests: [] })

  const waiting = awayWaitingPayload()
  const setup = awaySetupDetail()
  const sent = []
  await page.route('**/api/computers/dev_laptop/api/chat-cards/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname.split('/api/chat-cards/').at(-1)
    if (path === 'waiting') return route.fulfill({ json: waiting })
    if (path === `setup-requests/${REQUEST_ID}` && req.method() === 'GET') return route.fulfill({ json: setup })
    if (path === `setup-requests/${REQUEST_ID}/approve` && req.method() === 'POST') {
      sent.push(['approve', req.postDataJSON()])
      waiting.routines = []
      return route.fulfill({ json: { state: 'applied' } })
    }
    return route.fallback()
  })
  await page.route('**/api/computers/dev_old/api/chat-cards/waiting', (route) =>
    route.fulfill({ status: 403, json: { detail: 'Not open' } }))

  await page.goto('/')
  await engineViewsReady(page)
  // 레일/사이드바의 Inbox 수가 Laptop 의 3건을 센다(others 와 Old PC 오류 줄은 세지 않는다)
  await expect.poll(async () => (await hostValue(page, 'badges'))?.inbox?.count).toBe(3)

  await pickTab(page, 'Inbox')
  const inbox = engineSurface(page, 'inbox')
  await expect(inbox.getByTestId('inbox-tab')).toBeVisible()
  await expect(needRows(page)).toHaveText([
    'Run this?Claude Code · LaptopOpen',
    'Turn on Nightly scan?Claude Code · LaptopReview',
    'Create Helper Bot?Editor · LaptopOpen',
  ])
  await expect(inbox.getByTestId('away-others-row')).toHaveText('3 more on Laptop')
  await expect(inbox.getByTestId('away-status-row')).toHaveText('Update Nabla on Old PC')
  await expect(inbox.getByTestId('away-others-row').locator('button')).toHaveCount(0)

  // 루틴 설정 요청 카드를 열고 D918 길로 승인하면 수가 곧바로 2로 줄어든다
  await openNeed(page, `awayRoutine:dev_laptop:${REQUEST_ID}`)
  const card = inbox.getByTestId('routine-request-card')
  await expect(card.getByTestId('routine-request-name')).toHaveText('Nightly scan')
  await expect(card.getByTestId('routine-request-by')).toHaveText('Requested by Claude Code · Laptop')
  await expect(card.getByTestId('routine-request-approve')).toHaveText('Approve and turn on')
  await card.getByTestId('routine-request-approve').click()
  await expect.poll(() => sent).toEqual([['approve', { seen: 'mark-setup-1' }]])
  await expect.poll(async () => (await hostValue(page, 'badges'))?.inbox?.count).toBe(2)

  // 다른 컴퓨터의 카드를 누르면 그 컴퓨터의 대화를 연다
  await openNeed(page, 'awayCard:dev_laptop:card:1')
  await expect.poll(() => runtimeCalls(page, 'openEnvironment')).toContainEqual({
    environmentId: 'env-laptop',
    label: 'Laptop',
    threadId: 'thread:p:1',
  })
})

for (const theme of ['light', 'dark']) {
  test(`captures Routines and Inbox with another computer in ${theme} at 1280 and 390`, async ({ page }) => {
    await stubAdoptAll(page)
    await quietInbox(page)
    await twoComputers(page, { devices: [LAPTOP, OLD_PC] })
    await stubTheme(page, theme)
    await stubEngineChat(page)
    await stubEngineRequests(page, { requests: [] })
    await page.route((url) => url.pathname === '/api/automations/routines', (route) => route.fulfill({ json: { routines: [LOCAL_ROUTINE] } }))
    await page.route('**/api/hermes-import/status', (route) => route.fulfill({ json: { routines: [] } }))
    await page.route('**/api/computers/dev_laptop/api/chat-cards/**', async (route) => {
      const path = new URL(route.request().url()).pathname.split('/api/chat-cards/').at(-1)
      if (path === 'routines') return route.fulfill({ json: awayRoutinesPayload() })
      if (path === 'waiting') return route.fulfill({ json: awayWaitingPayload() })
      if (path === `setup-requests/${REQUEST_ID}`) return route.fulfill({ json: awaySetupDetail() })
      return route.fallback()
    })
    await page.route('**/api/computers/dev_old/api/chat-cards/waiting', (route) =>
      route.fulfill({ status: 403, json: { detail: 'Not open' } }))

    await page.setViewportSize({ width: 1280, height: 844 })
    await page.goto('/')
    await engineViewsReady(page)
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)

    // 1. Routines - Laptop 선택
    await routinesTab(page).click()
    await page.getByTestId('routines-host-selector-trigger').click()
    await page.getByTestId('routines-host-selector-option-dev_laptop').getByRole('option').click()
    await expect(page.getByTestId('automations-tab').getByTestId('automation-row')).toHaveCount(3)
    await page.getByTestId('automations-tab').getByTestId('automation-row').filter({ hasText: 'Manual review' }).getByTestId('routine-open').click()
    await expect(page.getByTestId('routine-facts-turned-off')).toBeVisible()
    for (const width of [1280, 390]) {
      await page.setViewportSize({ width, height: 844 })
      await drawn(page)
      await page.mouse.move(0, 0)
      await shot(page, `routines-${width}-${theme}`)
    }

    // 2. Inbox - Laptop 기다림 + 루틴 요청 카드
    await page.setViewportSize({ width: 1280, height: 844 })
    await pickTab(page, 'Inbox')
    const inbox = engineSurface(page, 'inbox')
    await expect(inbox.getByTestId('inbox-tab')).toBeVisible()
    await expect(needRows(page)).toHaveCount(3)
    await openNeed(page, `awayRoutine:dev_laptop:${REQUEST_ID}`)
    await expect(inbox.getByTestId('routine-request-card').getByTestId('routine-request-approve')).toBeEnabled()
    for (const width of [1280, 390]) {
      await page.setViewportSize({ width, height: 844 })
      await drawn(page)
      await page.mouse.move(0, 0)
      await shot(page, `inbox-${width}-${theme}`)
    }
  })
}

test('remote Routines show team member faces and agent pictures matching Agent Hub once per computer, without leaking local faces', async ({ page }) => {
  await stubAdoptAll(page)
  await quietInbox(page)
  await twoComputers(page, { devices: [LAPTOP, OLD_PC] })
  await stubEngineChat(page)
  // 이 PC 에 같은 id 의 에이전트와 팀이 있지만 얼굴과 구성원이 다르다
  await stubPictures(page, {
    ops_lead: { icon: 'review', color: 'pink', head: 'twin' },
    solo_agent: { icon: 'chat', color: 'violet', head: 'phones' },
  })
  await stubTeams(page, [{
    meta: { id: 'ops-team', name: 'Ops Team', version: 1, status: 'draft' },
    graph: { nodes: [{ id: 'n1', kind: 'agent', agent_ref: 'codex', role: { title: 'Local Codex' } }], edges: [], parallel_groups: [], final_output: 'n1' },
    policy: { max_parallel: 1, retry_per_node: 0 },
  }])
  const localTeamRoutine = {
    ...LOCAL_ROUTINE,
    id: 'local-ops',
    name: 'Local Ops',
    runner: 'team',
    owner: { team_id: 'ops-team' },
  }
  await page.route((url) => url.pathname === '/api/automations/routines', (route) =>
    route.fulfill({ json: { routines: [localTeamRoutine, LOCAL_ROUTINE] } }))
  await page.route('**/api/hermes-import/status', (route) => route.fulfill({ json: { routines: [] } }))

  const remoteHub = {
    agents: [
      { id: 'ops_lead', name: 'Ops Lead', description: '', model: 'gpt-5.4', effort: 'high', enabled: true, inChat: true, harness_id: 'codex', picture: { icon: 'compass', color: 'blue', head: 'helmet' } },
      { id: 'writer', name: 'Writer', description: '', model: 'claude-opus-5-6', effort: 'high', enabled: true, inChat: true, harness_id: 'claude', picture: { icon: 'pen', color: 'teal', head: 'antenna' } },
      { id: 'solo_agent', name: 'Solo Agent', description: '', model: 'claude-opus-5-6', effort: 'medium', enabled: true, inChat: true, harness_id: 'claude', picture: { icon: 'globe', color: 'amber', head: 'cat' } },
    ],
    teams: [
      { name: 'Ops Team', members: [{ agent: 'ops_lead' }, { agent: 'writer' }, { name: 'Claude Code', harness_id: 'claude' }] },
      { name: 'Design Crew', members: [{ agent: 'writer' }, { agent: 'ops_lead' }] },
    ],
  }
  const remoteRoutines = awayRoutinesPayload({
    routines: [
      awayRoutinesPayload().routines[0],
      {
        ...awayRoutinesPayload().routines[0],
        id: 'team-ops-2',
        name: 'Ops release check',
        owner: { team_id: 'ops-team' },
      },
      {
        ...awayRoutinesPayload().routines[0],
        id: 'team-design',
        name: 'Design sweep',
        owner: { team_id: 'design-crew' },
      },
      {
        ...awayRoutinesPayload().routines[1],
        id: 'solo-check',
        name: 'Solo check',
        enabled: true,
        owner: { agent_id: 'solo_agent' },
        status: { active: false, next_run: '2099-01-03T10:00:00Z' },
      },
      awayRoutinesPayload().routines[1],
    ],
    agents: [
      { id: 'claude', name: 'Claude Code', harness_id: 'claude', engine: { model_id: 'claude-code' } },
      { id: 'solo_agent', name: 'Solo Agent', harness_id: 'claude', engine: { model_id: 'claude-code' } },
    ],
    teams: [
      { meta: { id: 'ops-team', name: 'Ops Team' } },
      { meta: { id: 'design-crew', name: 'Design Crew' } },
    ],
  })

  let laptopHubReads = 0
  let oldHubReads = 0
  await page.route('**/api/computers/dev_laptop/api/agent-hub', (route) => {
    laptopHubReads += 1
    return route.fulfill({ json: remoteHub })
  })
  await page.route('**/api/computers/dev_laptop/api/chat-cards/**', (route) => {
    const path = new URL(route.request().url()).pathname.split('/api/chat-cards/').at(-1)
    if (path === 'routines') return route.fulfill({ json: remoteRoutines })
    if (path === 'waiting') return route.fulfill({ json: { cards: [], requests: [], routines: [], others: {} } })
    return route.fallback()
  })
  await page.route('**/api/computers/dev_old/api/agent-hub', (route) => {
    oldHubReads += 1
    return route.fulfill({ status: 403, json: { detail: 'Not open' } })
  })
  await page.route('**/api/computers/dev_old/api/chat-cards/**', (route) => {
    const path = new URL(route.request().url()).pathname.split('/api/chat-cards/').at(-1)
    if (path === 'routines') return route.fulfill({ json: awayRoutinesPayload() })
    if (path === 'waiting') return route.fulfill({ json: { cards: [], requests: [], routines: [], others: {} } })
    return route.fallback()
  })

  await page.goto('/')
  await routinesTab(page).click()
  const tab = page.getByTestId('automations-tab')

  // 이 PC 의 팀 루틴은 로컬 팀의 멤버 얼굴을 보이고 다른 컴퓨터의 얼굴이 섞이지 않는다
  const localRow = tab.getByTestId('automation-row').filter({ hasText: 'Local Ops' })
  await expect(localRow.locator('.team-seat:not([data-empty])')).toHaveCount(1)
  await expect(localRow.locator('.bot-face')).toHaveCount(0)

  // Laptop 선택: 팀 줄과 상세에 멤버 얼굴이 Agent Hub 와 같은 차례로 선다
  const trigger = page.getByTestId('routines-host-selector-trigger')
  await trigger.click()
  await page.getByTestId('routines-host-selector-option-dev_laptop').getByRole('option').click()

  const opsRow = tab.getByTestId('automation-row').filter({ hasText: 'Ops check' })
  await expect(opsRow.locator('.team-seat:not([data-empty])')).toHaveCount(3)
  await expect(opsRow.locator('.team-seat .bot-face')).toHaveCount(2)
  await expect(opsRow.locator('.team-seat .bot-face').nth(0)).toHaveAttribute('data-face', 'compass blue')
  await expect(opsRow.locator('.team-seat .bot-face').nth(1)).toHaveAttribute('data-face', 'pen teal')

  const designRow = tab.getByTestId('automation-row').filter({ hasText: 'Design sweep' })
  await expect(designRow.locator('.team-seat .bot-face').nth(0)).toHaveAttribute('data-face', 'pen teal')
  await expect(designRow.locator('.team-seat .bot-face').nth(1)).toHaveAttribute('data-face', 'compass blue')

  // 특화 에이전트 줄과 상세는 그 컴퓨터의 그림이고, 이 PC 의 같은 id 그림이 아니다
  const soloRow = tab.getByTestId('automation-row').filter({ hasText: 'Solo check' })
  await expect(soloRow.locator('.bot-face')).toHaveAttribute('data-face', 'globe amber')
  const baseRow = tab.getByTestId('automation-row').filter({ hasText: 'Manual review' })
  await expect(baseRow.locator('.agent-face')).toHaveCount(1)
  await expect(baseRow.locator('.bot-face')).toHaveCount(0)

  // 상세의 Agent team 줄에도 같은 멤버 얼굴이 선다
  await opsRow.getByTestId('routine-open').click()
  const detailAgent = tab.getByTestId('routine-facts-agent')
  await expect(detailAgent.locator('.team-seat:not([data-empty])')).toHaveCount(2)
  await expect(detailAgent.locator('.team-seat .bot-face').nth(0)).toHaveAttribute('data-face', 'compass blue')
  await expect(detailAgent.locator('.team-seat .bot-face').nth(1)).toHaveAttribute('data-face', 'pen teal')

  await soloRow.getByTestId('routine-open').click()
  await expect(detailAgent.locator('.bot-face')).toHaveAttribute('data-face', 'globe amber')

  // 줄이 다섯이고 상세를 오가도 얼굴은 컴퓨터마다 한 번만 읽는다(D927)
  expect(laptopHubReads).toBe(1)

  // 키보드 포커스 링은 안쪽 단추가 아니라 바깥 줄에 서고, 오른쪽 ⋯ 덮개가 둘째 줄 아래까지 가린다
  const firstRow = tab.getByTestId('automation-row').nth(0)
  const firstTrigger = firstRow.getByTestId('routine-open')
  await firstTrigger.focus()
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('ArrowUp')
  await expect(firstTrigger).toBeFocused()
  const focusGeometry = await firstRow.evaluate((row) => {
    const trigger = row.querySelector('[data-list-row-trigger]')
    const actions = row.querySelector('.list-row-actions')
    const meta = row.querySelector('.list-row-meta')
    const rowStyle = getComputedStyle(row)
    const triggerStyle = getComputedStyle(trigger)
    const aRect = actions.getBoundingClientRect()
    const mRect = meta.getBoundingClientRect()
    return {
      rowOutlineStyle: rowStyle.outlineStyle,
      rowOutlineOffset: rowStyle.outlineOffset,
      triggerOutlineStyle: triggerStyle.outlineStyle,
      actionsCoversMetaTop: aRect.top <= mRect.top,
      actionsCoversMetaBottom: aRect.bottom >= mRect.bottom,
    }
  })
  expect(focusGeometry).toEqual({
    rowOutlineStyle: 'solid',
    rowOutlineOffset: '-2px',
    triggerOutlineStyle: 'none',
    actionsCoversMetaTop: true,
    actionsCoversMetaBottom: true,
  })

  // Agent Hub 의 같은 팀 카드와 그림 · 차례가 같다
  await agentHubTab(page).click()
  await page.getByTestId('agent-hub-host-selector-trigger').click()
  await page.getByTestId('agent-hub-host-selector-option-dev_laptop').getByRole('option').click()
  const hubTeam = page.getByTestId('team-row').filter({ hasText: 'Ops Team' })
  await expect(hubTeam.locator('.team-seat .bot-face').nth(0)).toHaveAttribute('data-face', 'compass blue')
  await expect(hubTeam.locator('.team-seat .bot-face').nth(1)).toHaveAttribute('data-face', 'pen teal')

  // 옛 판 컴퓨터(agent-hub 403)는 조용한 표지로 서고 오류나 깜빡임이 없다
  await routinesTab(page).click()
  await trigger.click()
  await page.getByTestId('routines-host-selector-option-dev_old').getByRole('option').click()
  const oldOpsRow = tab.getByTestId('automation-row').filter({ hasText: 'Ops check' })
  await expect(oldOpsRow.locator('.team-seat[data-empty]')).toHaveCount(1)
  await expect(tab.getByTestId('other-routines-error')).toHaveCount(0)
  await expect(tab.getByTestId('other-routines-nav-error')).toHaveCount(0)
  expect(oldHubReads).toBe(1)
})

test('remote Inbox list, routine setup card and question/plan cards show remote faces once per computer and degrade quietly', async ({ page }) => {
  await stubAdoptAll(page)
  await quietInbox(page)
  await twoComputers(page, { devices: [LAPTOP, OLD_PC] })
  await stubEngineChat(page)
  await stubEngineRequests(page, { requests: [] })
  await stubPictures(page, { editor: { icon: 'review', color: 'pink', head: 'twin' } })
  await stubTeams(page, [{
    meta: { id: 'ops-team', name: 'Ops Team', version: 1, status: 'draft' },
    graph: { nodes: [{ id: 'n1', kind: 'agent', agent_ref: 'codex', role: { title: 'Local' } }], edges: [], parallel_groups: [], final_output: 'n1' },
    policy: { max_parallel: 1, retry_per_node: 0 },
  }])

  const remoteHub = {
    agents: [
      { id: 'editor', name: 'Editor', description: '', model: 'gpt-5.4', effort: 'high', enabled: true, inChat: true, harness_id: 'codex', picture: { icon: 'compass', color: 'blue', head: 'helmet' } },
      { id: 'writer', name: 'Writer', description: '', model: 'claude-opus-5-6', effort: 'high', enabled: true, inChat: true, harness_id: 'claude', picture: { icon: 'pen', color: 'teal', head: 'antenna' } },
    ],
    teams: [
      { name: 'Ops Team', members: [{ agent: 'editor' }, { agent: 'writer' }] },
    ],
  }
  const TEAM_REQ_ID = 'sur_' + 'b'.repeat(32)
  const AGENT_REQ_ID = 'sur_' + 'c'.repeat(32)
  const waiting = {
    cards: [
      {
        itemId: 'card:team',
        threadId: 'thread:team:1',
        tool: 'nabla_build_agent',
        threadTitle: 'Team plan',
        names: ['QA Bot'],
        count: 1,
        question: null,
        sender: { name: 'Ops Team', team_id: 'ops-team' },
        shownAt: '2027-01-01T09:00:00Z',
      },
      {
        itemId: 'card:ask',
        threadId: 'thread:ask:1',
        tool: 'nabla_build_ask',
        threadTitle: 'Need a choice',
        names: [],
        count: 0,
        question: 'Which branch should I check?',
        sender: { name: 'Editor', agent_id: 'editor' },
        shownAt: '2027-01-01T09:05:00Z',
      },
    ],
    requests: [
      {
        threadId: 'thread:req:1',
        requestId: 'req:1',
        kind: 'command',
        title: 'Run this?',
        agent: { name: 'Editor', rosterAgent: 'editor' },
        createdAt: '2027-01-01T09:10:00Z',
      },
    ],
    routines: [
      {
        id: TEAM_REQ_ID,
        kind: 'routine',
        state: 'pending',
        change: 'create',
        turns_on: true,
        name: 'Team nightly',
        by: 'editor',
        by_name: 'Editor',
        created_at: '2027-01-01T09:15:00Z',
        after: { id: 'team-nightly', name: 'Team nightly', enabled: true, owner: { team_id: 'ops-team' } },
      },
      {
        id: AGENT_REQ_ID,
        kind: 'routine',
        state: 'pending',
        change: 'create',
        turns_on: true,
        name: 'Editor nightly',
        by: 'editor',
        by_name: 'Editor',
        created_at: '2027-01-01T09:16:00Z',
        after: { id: 'editor-nightly', name: 'Editor nightly', enabled: true, owner: { agent_id: 'editor' } },
      },
    ],
    others: {},
  }
  const oldWaiting = {
    cards: [
      {
        itemId: 'card:old',
        threadId: 'thread:old:1',
        tool: 'nabla_build_ask',
        threadTitle: 'Old PC question',
        names: [],
        count: 0,
        question: 'Proceed on Old PC?',
        sender: { name: 'Ops Team', team_id: 'ops-team' },
        shownAt: '2027-01-01T09:20:00Z',
      },
    ],
    requests: [],
    routines: [],
    others: {},
  }
  const teamSetupDetail = {
    ...awaySetupDetail(),
    request: {
      ...awaySetupDetail().request,
      id: TEAM_REQ_ID,
      after: {
        ...awaySetupDetail().request.after,
        id: 'team-nightly',
        name: 'Team nightly',
        runner: 'team',
        owner: { team_id: 'ops-team' },
      },
    },
    teams: [{ meta: { id: 'ops-team', name: 'Ops Team' } }],
  }
  const agentSetupDetail = {
    ...awaySetupDetail(),
    request: {
      ...awaySetupDetail().request,
      id: AGENT_REQ_ID,
      after: {
        ...awaySetupDetail().request.after,
        id: 'editor-nightly',
        name: 'Editor nightly',
        runner: 'agent',
        owner: { agent_id: 'editor' },
      },
    },
    agents: [{ id: 'editor', name: 'Editor', harness_id: 'codex', engine: { model_id: 'codex' } }],
  }

  let laptopHubReads = 0
  let oldHubReads = 0
  await page.route('**/api/computers/dev_laptop/api/agent-hub', (route) => {
    laptopHubReads += 1
    return route.fulfill({ json: remoteHub })
  })
  await page.route('**/api/computers/dev_laptop/api/chat-cards/**', (route) => {
    const path = new URL(route.request().url()).pathname.split('/api/chat-cards/').at(-1)
    if (path === 'waiting') return route.fulfill({ json: waiting })
    if (path === `setup-requests/${TEAM_REQ_ID}`) return route.fulfill({ json: teamSetupDetail })
    if (path === `setup-requests/${AGENT_REQ_ID}`) return route.fulfill({ json: agentSetupDetail })
    return route.fallback()
  })
  await page.route('**/api/computers/dev_old/api/agent-hub', (route) => {
    oldHubReads += 1
    return route.fulfill({ status: 503, json: { code: 'computer_offline', detail: 'Offline' } })
  })
  await page.route('**/api/computers/dev_old/api/chat-cards/waiting', (route) => route.fulfill({ json: oldWaiting }))

  await page.goto('/')
  await engineViewsReady(page)
  await pickTab(page, 'Inbox')
  const inbox = engineSurface(page, 'inbox')
  await expect(inbox.getByTestId('inbox-tab')).toBeVisible()

  const row = (key) => inbox.locator(`[data-testid="need-row"][data-key="${key}"]`)
  // 목록의 팀 카드 · 질문 카드 · 엔진 요청 · 에이전트 루틴 요청이 그 컴퓨터의 얼굴로 선다
  await expect(row('awayCard:dev_laptop:card:team').locator('.team-seat .bot-face').nth(0)).toHaveAttribute('data-face', 'compass blue')
  await expect(row('awayCard:dev_laptop:card:team').locator('.team-seat .bot-face').nth(1)).toHaveAttribute('data-face', 'pen teal')
  await expect(row('awayCard:dev_laptop:card:ask').locator('.bot-face')).toHaveAttribute('data-face', 'compass blue')
  await expect(row('awayRequest:dev_laptop:thread:req:1:req:1').locator('.bot-face')).toHaveAttribute('data-face', 'compass blue')
  await expect(row(`awayRoutine:dev_laptop:${AGENT_REQ_ID}`).locator('.bot-face')).toHaveAttribute('data-face', 'compass blue')

  // 팀 루틴 설정 요청 카드를 열면 카드와 목록 줄 모두 팀 멤버 얼굴이 선다
  await openNeed(page, `awayRoutine:dev_laptop:${TEAM_REQ_ID}`)
  const routineCard = inbox.getByTestId('routine-request-card')
  await expect(routineCard.locator('.team-seat .bot-face').nth(0)).toHaveAttribute('data-face', 'compass blue')
  await expect(routineCard.locator('.team-seat .bot-face').nth(1)).toHaveAttribute('data-face', 'pen teal')
  await expect(row(`awayRoutine:dev_laptop:${TEAM_REQ_ID}`).locator('.team-seat .bot-face').nth(0)).toHaveAttribute('data-face', 'compass blue')

  // 에이전트 루틴 설정 요청 카드에는 32px 얼굴과 하네스 로고가 함께 선다
  await openNeed(page, `awayRoutine:dev_laptop:${AGENT_REQ_ID}`)
  await expect(routineCard.locator('.bot-face')).toHaveAttribute('data-face', 'compass blue')
  await expect(routineCard.locator('.agent-harness')).toHaveCount(1)

  // 팀 카드 · 질문 카드의 상세(`AwayChatCard`)에도 같은 얼굴이 선다
  await openNeed(page, 'awayCard:dev_laptop:card:team')
  await pickTab(page, 'Inbox')
  const chatCard = inbox.getByTestId('away-chat-card')
  await expect(chatCard.locator('.team-seat .bot-face').nth(0)).toHaveAttribute('data-face', 'compass blue')
  await expect(chatCard.locator('.team-seat .bot-face').nth(1)).toHaveAttribute('data-face', 'pen teal')

  await openNeed(page, 'awayCard:dev_laptop:card:ask')
  await pickTab(page, 'Inbox')
  await expect(chatCard.locator('.bot-face')).toHaveAttribute('data-face', 'compass blue')
  await expect(chatCard.locator('.agent-harness')).toHaveCount(1)

  // 꺼진/옛 판 컴퓨터의 팀 줄은 조용한 표지다
  await expect(row('awayCard:dev_old:card:old').locator('.team-seat[data-empty]')).toHaveCount(1)
  await expect(inbox.getByTestId('inbox-error')).toHaveCount(0)

  // 여러 줄과 카드를 열어도 얼굴은 컴퓨터마다 한 번만 읽는다
  expect(laptopHubReads).toBe(1)
  expect(oldHubReads).toBe(1)
})
