// D919 - 본인의 다른 컴퓨터의 Routines 와 Inbox 를 그 자리에서 보고 다루는 화면 시험.
// 실제 두 앱과 릴레이는 tests/surface/test_away_lists.py 가 잰다.
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { test, expect } from './nablaTest.js'
import { routinesTab } from './agentHub.js'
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
