// Chat 의 런타임 보기(D660 2 ~ 6 · D685 M3) - Inbox · Tasks 는 레일을 떠나 런타임 사이드바의 줄과 런타임의 `/nabla/inbox` · `/nabla/tasks` 페이지가 됐고, 그 페이지가
// Nabla 의 화면을 같은 React 트리 안에 그린다(포크 계약 6절 「Native host API」의 `views`). 런타임은 engineFixture.js 의 가짜(tests/fakes/nativeRuntime.jsx)다 -
// 실제 엔진 · 모델 호출은 없다. 그 페이지 안의 Nabla 화면은 이 인스턴스의 진짜 화면이다.
//
// 재는 것
//   · 옛 `/?surface=` 문서는 없다 - 그 주소는 여느 앱이다.
//   · 팔레트의 Inbox 는 Chat 에 머물며 런타임에 그 보기를 맡기고, 런타임의 페이지 안에 머리 없는 Nabla 의 Inbox 가 선다(틀이 없다). 런타임이 다른 곳으로 가도 화면은
//     남고, 보이는 동안만 돈다(Chat 을 떠나도 쉰다).
//   · Chat 을 떠나면(다른 탭 · Settings) 런타임에 듣기를 그치라고 한다(D840) - 런타임은 그 뒤에서도 살아 있다.
//   · 키 - 런타임 안의 Nabla 화면에 초점이 있으면 ⌘K / Ctrl+K 와 ⌘, / Ctrl+, 는 Nabla 의 것이고 한 번씩 간다. 런타임 자신의 입력칸에서 ⌘K 는 런타임의 것이다.
//   · 칸이 뜨는 중에 청한 Inbox · Tasks 는 기다리지 않고 독립 화면으로 바로 서고, 런타임이 선 뒤 Chat 으로 들어가면 같은 보기가 선택과 입력을 지킨 채 옮겨 간다.
//   · 선 런타임의 Open in Tasks 는 Chat 의 Tasks 페이지에서 그 일을 연다.
//   · 시작 승인 창은 런타임이 Inbox 페이지를 보이는 동안 기다리고, 런타임이 떠나면 선다. 엔진이 서기 전에 먼저 그린 Chat(D783)의 Inbox 도 같다.
//   · Inbox 에서 승인한 handoff 의 터미널은 Chat 옆 칸에 선다(Nabla 의 같은 문서다).
//   · 런타임이 서지 못한 판(엔진이 구성되지 않음)은 옛 전체 화면이고 머리가 52px 다. 레일은 주 탭 넷이고 전체 화면의 Inbox · Tasks 는 레일 항목이 아니다.
// 격리 인스턴스에서 돌린다:
//   python scripts/browser_tests.py engine-chat-views.spec.js
import { test, expect } from '@playwright/test'
import { stubAdoptAll } from './adoptAll.js'
import { engineDraft, engineStatus, engineSurface, engineViewsReady, hostValue, managedStatus, runtimeCalls, runtimeGo, runtimeRows, runtimeShows, runtimeWaits, stubEngineChat } from './engineFixture.js'
import { openInbox, openTasks, pickTab, quietBotChats, quietInbox, rail } from './frame.js'

const HOUR = 3_600_000
const urlOf = (route) => new URL(route.request().url())
// 머리(제목 · Refresh)는 런타임 페이지의 머리 줄이 그 자리다 - 화면의 바로 아래 `header` 와 머리의 아이콘 단추(이름표 `Refresh inbox`)가 없다.
// 빈 Inbox 의 본문 단추도 이름이 `Refresh inbox` 라서 이름으로 찾지 않는다
const inboxHeader = (scope) => scope.getByTestId('inbox-tab').locator(':scope > header')
const inboxHeaderRefresh = (scope) => scope.getByTitle('Refresh inbox', { exact: true })

/** 런타임이 선 Chat 으로 연다 */
async function openEngine(page, options) {
  await stubAdoptAll(page)
  const calls = await stubEngineChat(page, options)
  await page.goto('/')
  await engineViewsReady(page)
  return calls
}

test.beforeEach(async ({ page }) => { await quietBotChats(page) })

test('the old framed surface address is just the app', async ({ page }) => {
  await stubAdoptAll(page)
  await page.goto('/?surface=inbox')
  await expect(rail(page)).toBeVisible({ timeout: 20_000 })
  await expect(page.getByTestId('surface-notice')).toHaveCount(0)
  await expect(page.locator('iframe')).toHaveCount(0)
})

test('from the palette the Inbox opens in Chat on the runtime\'s page, with no header, and runs only while it shows', async ({ page }) => {
  const calls = await openEngine(page)
  await pickTab(page, 'Inbox')
  await expect(page.getByTestId('rail-chat')).toHaveAttribute('aria-current', 'page')
  await expect.poll(() => runtimeCalls(page, 'openView')).toEqual(['inbox'])
  const inbox = engineSurface(page, 'inbox')
  const tab = inbox.getByTestId('inbox-tab')
  await expect(tab).toBeVisible()
  await expect(tab).toHaveAttribute('data-embedded', 'true')
  await expect(tab).toHaveAttribute('data-active', 'true')
  await expect(inboxHeader(inbox)).toHaveCount(0)
  await expect(inboxHeaderRefresh(inbox)).toHaveCount(0)
  await expect(page.locator('iframe')).toHaveCount(0)                                               // Nabla 의 화면은 Nabla 의 문서 안에 있다
  await expect(page.getByTestId('inbox-tab')).toHaveCount(1)                                        // 옛 전체 화면이 아니다

  // 런타임이 스레드로 가면 그 화면은 숨고 쉬며, 남는다(다시 와도 다시 그리지 않는다)
  await tab.evaluate((el) => { el.dataset.kept = 'yes' })
  await runtimeGo(page, null)
  await expect(tab).toHaveAttribute('data-active', 'false')
  await expect(tab).toBeHidden()
  await pickTab(page, 'Tasks')
  await expect.poll(() => runtimeCalls(page, 'openView')).toEqual(['inbox', 'tasks'])
  const tasks = engineSurface(page, 'tasks').getByTestId('tasks-tab')
  await expect(tasks).toHaveAttribute('data-embedded', 'true')
  await expect(tasks).toHaveAttribute('data-active', 'true')
  await pickTab(page, 'Inbox')
  await expect(tab).toHaveAttribute('data-active', 'true')
  await expect(tasks).toHaveAttribute('data-active', 'false')
  await expect(tab).toHaveAttribute('data-kept', 'yes')
  // Chat 을 떠나면 쉬고 돌아오면 다시 돈다 - Chat 칸은 다시 로그인하지 않는다
  await page.getByTestId('rail-project').click()
  await expect(tab).toHaveAttribute('data-active', 'false')
  await page.getByTestId('rail-chat').click()
  await expect(tab).toHaveAttribute('data-active', 'true')
  expect(calls.embed).toBe(1)
})

test('an assistant that writes into a chat wears its own face there', async ({ page }) => {
  await page.route('**/api/personal-agents*', (route) => route.fulfill({ json: { personal_agents: [{ id: 'mine', name: 'My helper', service: 'muse', connection: 'bot-7', status: 'active' }] } }))
  await openEngine(page)
  const drawn = page.getByTestId('fake-runtime-drawn')
  const face = async (address, name) => {
    await page.evaluate((props) => window.__fakeRuntime.draw('assistantIcon', props), { address, name, size: 20 })
    return drawn.locator('[data-logo]')
  }
  // 이름을 아는 비서는 연결 id 로, 사람이 이름을 붙인 연결은 비서의 목록으로 안다. 모르는 비서와 비서가 아닌 앱은 이름의 머리글자다
  await expect(await face('pa:claude-duet', 'Claude Duet')).not.toHaveAttribute('data-logo', 'monogram')
  await expect(await face('pa:bot-7', 'My helper')).not.toHaveAttribute('data-logo', 'monogram')
  await expect(await face('pa:bot-8', 'Night owl')).toHaveText('NO')
  await expect(await face('chat:phone', 'Phone')).toHaveText('P')
})

test('leaving Chat for another tab or for Settings turns off a microphone that still listens', async ({ page }) => {
  await openEngine(page)
  const hushed = () => runtimeCalls(page, 'hush').then((asked) => asked.length)
  const chat = page.getByTestId('rail-chat')
  const first = await hushed()
  await page.getByTestId('rail-agents').click()
  await expect.poll(hushed).toBe(first + 1)
  await chat.click()
  await expect(chat).toHaveAttribute('aria-current', 'page')
  expect(await hushed()).toBe(first + 1)                                                            // 돌아올 때는 묻지 않는다
  await page.keyboard.press('ControlOrMeta+,')
  await expect(page.getByTestId('settings')).toBeVisible()
  await expect.poll(hushed).toBe(first + 2)
})

test('the Chat rail item counts what waits for an answer while the sidebar with the Inbox row is out of sight, and each thing once', async ({ page }) => {
  await quietInbox(page)
  await page.route('**/api/engine/requests', (route) => route.fulfill({ json: { requests: [
    { threadId: 'thread-task', requestId: 'req-1', kind: 'permission', title: 'Run a command', detail: 'git status', answer: 'approve', agent: { name: 'Codex' }, caller: { kind: 'task', key: 'task-1', label: 'Tidy up' } },
  ] } }))
  await openEngine(page)
  const chat = page.getByTestId('rail-chat')
  const count = chat.getByTestId('tab-badge')
  await runtimeWaits(page, ['thread-mine', 'thread-task'])
  await expect.poll(async () => (await hostValue(page, 'badges')).inbox).toEqual({ count: 1, unread: false })
  await expect(count).toHaveCount(0)                                                                // 사이드바의 Inbox 줄과 대화의 줄이 말한다
  await runtimeRows(page, false)
  await expect(count).toHaveAttribute('data-count', '2')                                            // 접으면 이 자리가 유일하다
  await runtimeShows(page, 'thread-mine')
  await expect(count).toHaveAttribute('data-count', '1')                                            // 지금 보는 대화의 물음은 화면에 있다
  await runtimeRows(page, true)
  await expect(count).toHaveCount(0)
  await page.getByTestId('rail-agents').click()
  await expect(count).toHaveAttribute('data-count', '2')
  await expect(chat).toHaveAccessibleDescription('2 waiting for you')
  await runtimeWaits(page, ['thread-task'])
  await expect(count).toHaveAttribute('data-count', '1')                                            // Inbox 가 이미 세는 대화다
})

test('with focus in a Nabla view the palette and Settings keys are Nabla\'s, once per press; in the runtime\'s own field the palette key is the runtime\'s', async ({ page }) => {
  await openEngine(page)
  const palette = page.getByTestId('palette')
  const settings = page.getByTestId('settings')
  for (const [label, view] of [['Inbox', 'inbox'], ['Tasks', 'tasks']]) {
    await pickTab(page, label)
    const surface = engineSurface(page, view)
    await expect(surface.getByTestId(`${view}-tab`)).toBeVisible()
    await surface.evaluate((el) => {
      if (el.querySelector('#probe-field')) return
      const field = document.createElement('input')
      field.id = 'probe-field'
      field.setAttribute('aria-label', 'Probe field')
      el.prepend(field)
    })
    const field = surface.getByLabel('Probe field')
    await field.click()
    await expect(field).toBeFocused()
    await page.keyboard.press('ControlOrMeta+k')
    await expect(palette).toBeVisible()
    await page.waitForTimeout(300) // 중복 단축키 전달로 열린 팔레트가 다시 닫히는지 본다.
    await expect(palette).toBeVisible()                                                            // 한 번 누름은 한 번만 갔다(두 번이면 닫힌다)
    await page.keyboard.press('Escape')
    await expect(palette).toHaveCount(0)
    await field.click()
    await page.keyboard.press('ControlOrMeta+,')
    await expect(settings).toBeVisible()
    await page.getByTestId('settings-done').click()
    await expect(settings).toHaveCount(0)
  }
  // 런타임 자신의 입력칸 - ⌘K 는 런타임이 받는다(Nabla 의 팔레트가 서지 않는다)
  await runtimeGo(page, null)
  await engineDraft(page).click()
  await expect(engineDraft(page)).toBeFocused()
  await page.keyboard.press('ControlOrMeta+k')
  await page.waitForTimeout(300) // 런타임 단축키가 뒤늦게 Nabla 팔레트까지 열지 않아야 한다.
  await expect(palette).toHaveCount(0)
})

test('inside the runtime\'s page an empty Inbox offers one neutral button, the news it finds has its row, and Tasks starts below the bar', async ({ page }) => {
  let reports = []
  await page.route('**/api/inbox/reports**', (route) => route.fulfill({ json: { reports, total: reports.length } }))
  await openEngine(page)
  await pickTab(page, 'Inbox')
  const inbox = engineSurface(page, 'inbox')
  const refresh = inbox.getByTestId('inbox-empty-detail').getByRole('button')
  await expect(refresh).toHaveText('Refresh inbox')
  await expect(refresh).toHaveClass(/(^|\s)btn-secondary(\s|$)/)
  await expect(refresh).not.toHaveClass(/btn-primary/)
  await expect(inbox.getByTestId('inbox-list')).toHaveCount(0)
  reports = [{ id: 'rpt_1', sender: { id: 'personal:jason', name: 'Jason' }, personal_agent: 'jason', duty: 'brief', title: 'Morning brief', body_preview: 'Three calls today.',
    body_truncated: false, state: 'read', received_at: '2026-11-04T01:30:00Z', connection: 'conn-1' }]
  await refresh.click()
  await expect(inbox.getByTestId('news-row')).toContainText('JasonMorning brief')
  // Inbox 의 목록은 막대에 붙어 서고, Tasks 의 머리는 막대 아래 12px 에서 시작한다
  const below = async (scope, tab, target) => (await target.boundingBox()).y - (await scope.getByTestId(tab).boundingBox()).y
  expect(await below(inbox, 'inbox-tab', inbox.getByTestId('inbox-list'))).toBe(0)
  await pickTab(page, 'Tasks')
  const tasks = engineSurface(page, 'tasks')
  await expect(tasks.getByTestId('tasks-open-runs')).toBeVisible()
  expect(await below(tasks, 'tasks-tab', tasks.getByTestId('tasks-open-runs'))).toBe(12)
})

/** 로그인 청을 붙들어 칸이 뜨는 중인 채로 연다 - `release()` 가 풀면 런타임이 선다 */
async function openBootingEngine(page, options = {}) {
  await stubAdoptAll(page)
  let release
  const embedHold = new Promise((resolve) => { release = resolve })
  await stubEngineChat(page, { embedHold, ...options })
  await page.goto('/')
  await expect(page.getByTestId('runtime-chat')).toHaveAttribute('data-view', 'loading')
  return release
}

test('opening Inbox while Chat starts shows the page at once, and entering Chat later keeps what was chosen and typed', async ({ page }) => {
  const report = {
    id: 'rpt_1',
    sender: { id: 'personal:jason', name: 'Jason' },
    personal_agent: 'jason',
    duty: 'brief',
    title: 'Morning brief',
    body: 'Three calls today.',
    body_preview: 'Three calls today.',
    body_truncated: false,
    state: 'read',
    notes: [],
    received_at: '2026-11-04T01:30:00Z',
    connection: 'conn-1',
  }
  await page.route('**/api/inbox/reports**', (route) => {
    const path = urlOf(route).pathname
    if (path === '/api/inbox/reports/rpt_1') return route.fulfill({ json: report })
    return route.fulfill({ json: { reports: [report], total: 1 } })
  })
  const release = await openBootingEngine(page)
  await pickTab(page, 'Inbox')
  await expect(page.getByTestId('rail-chat')).not.toHaveAttribute('aria-current', 'page')
  const standaloneInbox = page.getByTestId('inbox-tab')
  await expect(standaloneInbox).toBeVisible()
  await expect(standaloneInbox).not.toHaveAttribute('data-embedded', 'true')
  await standaloneInbox.evaluate((el) => { el.dataset.kept = 'yes' })
  await standaloneInbox.getByTestId('news-row').click()
  const noteField = standaloneInbox.getByLabel('Add a note')
  await expect(noteField).toBeVisible()
  await noteField.fill('draft note before chat')

  release()
  await engineViewsReady(page)
  // Chat 이 서도 열려 있는 독립 Inbox 를 강제로 빼앗지 않는다
  await expect(standaloneInbox).toBeVisible()
  await expect(standaloneInbox).not.toHaveAttribute('data-embedded', 'true')

  await pickTab(page, 'Inbox')
  await expect(page.getByTestId('rail-chat')).toHaveAttribute('aria-current', 'page')
  expect(await runtimeCalls(page, 'openView')).toEqual(['inbox'])
  const chatInbox = engineSurface(page, 'inbox').getByTestId('inbox-tab')
  await expect(chatInbox).toBeVisible()
  await expect(chatInbox).toHaveAttribute('data-embedded', 'true')
  await expect(chatInbox).toHaveAttribute('data-kept', 'yes')
  await expect(chatInbox.getByLabel('Add a note')).toHaveValue('draft note before chat')
  await expect(page.getByTestId('inbox-tab')).toHaveCount(1)
})

test('opening Inbox while Chat starts shows the page at once and keeps it when the runtime never shows views', async ({ page }) => {
  const release = await openBootingEngine(page, { runtime: { ignoreViews: true } })
  await pickTab(page, 'Inbox')
  await expect(page.getByTestId('rail-chat')).not.toHaveAttribute('aria-current', 'page')
  await expect(page.getByTestId('inbox-tab')).toBeVisible()
  await expect(page.getByTestId('inbox-tab')).not.toHaveAttribute('data-embedded', 'true')
  release()
  await engineViewsReady(page)
  await expect(page.getByTestId('inbox-tab')).toBeVisible()
  await expect(page.getByTestId('inbox-tab')).not.toHaveAttribute('data-embedded', 'true')
  await expect(page.getByTestId('rail-chat')).not.toHaveAttribute('aria-current', 'page')
})

test('opening Inbox while Chat starts shows the page at once and keeps it when Chat cannot sign in', async ({ page }) => {
  const release = await openBootingEngine(page, { embed: () => ({ status: 500, json: { detail: 'The engine refused this request' } }) })
  await pickTab(page, 'Inbox')
  await expect(page.getByTestId('rail-chat')).not.toHaveAttribute('aria-current', 'page')
  await expect(page.getByTestId('inbox-tab')).toBeVisible()
  await expect(page.getByTestId('inbox-tab')).not.toHaveAttribute('data-embedded', 'true')
  release()
  await expect(page.getByTestId('runtime-chat')).toHaveAttribute('data-view', 'failed')
  await expect(page.getByTestId('inbox-tab')).toBeVisible()
  await expect(page.getByTestId('inbox-tab')).not.toHaveAttribute('data-embedded', 'true')
  await expect(page.getByTestId('rail-chat')).not.toHaveAttribute('aria-current', 'page')
})

test('a thread asked for after opening Inbox while Chat starts keeps Chat without reopening Inbox inside Chat', async ({ page }) => {
  const release = await openBootingEngine(page)
  await pickTab(page, 'Inbox')
  await expect(page.getByTestId('inbox-tab')).toBeVisible()
  await page.evaluate(async () => (await import('/src/features/engine-chat/engineStatus.js')).openInChat('thread-later'))
  release()
  await engineViewsReady(page)
  await expect.poll(() => runtimeCalls(page, 'openThread')).toEqual(['thread-later'])
  await expect(page.getByTestId('rail-chat')).toHaveAttribute('aria-current', 'page')
  await expect(page.getByTestId('inbox-tab')).toBeHidden()
  expect(await runtimeCalls(page, 'openView')).toEqual([])
})

test('leaving an early Inbox for another tab and returning to Chat does not open Inbox inside Chat', async ({ page }) => {
  const release = await openBootingEngine(page)
  await pickTab(page, 'Inbox')
  await expect(page.getByTestId('inbox-tab')).toBeVisible()
  await page.getByTestId('rail-project').click()
  await page.getByTestId('rail-chat').click()
  release()
  await engineViewsReady(page)
  await expect(page.getByTestId('rail-chat')).toHaveAttribute('aria-current', 'page')
  await expect(page.getByTestId('inbox-tab')).toBeHidden()
  expect(await runtimeCalls(page, 'openView')).toEqual([])
})

test('opening Tasks while Chat starts shows the chosen task at once, and entering Chat later keeps what was chosen and typed', async ({ page }) => {
  const release = await openBootingEngine(page)
  const ref = 'task_' + '8'.repeat(32)
  await page.evaluate(async (taskRef) => (await import('/src/lib/taskBoardNav.js')).openTaskDetail(taskRef), ref)
  await expect(page.getByTestId('rail-chat')).not.toHaveAttribute('aria-current', 'page')
  const standaloneDetail = page.getByTestId('task-detail')
  await expect(standaloneDetail).toBeVisible()
  await expect(standaloneDetail).toHaveAttribute('data-ref', ref)
  await expect(engineSurface(page, 'tasks').getByTestId('task-detail')).toHaveCount(0)
  await standaloneDetail.evaluate((el) => {
    el.dataset.kept = 'yes'
    const field = document.createElement('input')
    field.setAttribute('aria-label', 'Tasks draft probe')
    el.prepend(field)
  })
  await standaloneDetail.getByLabel('Tasks draft probe').fill('typed while booting')

  release()
  await engineViewsReady(page)
  await pickTab(page, 'Tasks')
  await expect(page.getByTestId('rail-chat')).toHaveAttribute('aria-current', 'page')
  expect(await runtimeCalls(page, 'openView')).toEqual(['tasks'])
  const chatDetail = engineSurface(page, 'tasks').getByTestId('task-detail')
  await expect(chatDetail).toBeVisible()
  await expect(chatDetail).toHaveAttribute('data-ref', ref)
  await expect(chatDetail).toHaveAttribute('data-kept', 'yes')
  await expect(chatDetail.getByLabel('Tasks draft probe')).toHaveValue('typed while booting')
  await expect(page.getByTestId('task-detail')).toHaveCount(1)
})

test('Open in Tasks on a standing runtime opens the task on Chat\'s Tasks page', async ({ page }) => {
  await openEngine(page)
  const ref = 'task_' + '9'.repeat(32)
  await page.getByTestId('rail-project').click()
  await page.evaluate(async (taskRef) => (await import('/src/lib/taskBoardNav.js')).openTaskDetail(taskRef), ref)
  await expect(page.getByTestId('rail-chat')).toHaveAttribute('aria-current', 'page')
  await expect.poll(() => runtimeCalls(page, 'openView')).toEqual(['tasks'])
  await expect(engineSurface(page, 'tasks').getByTestId('task-detail')).toHaveAttribute('data-ref', ref)
  await expect(page.getByTestId('task-detail')).toHaveCount(1)                                       // 전체 화면의 Tasks 가 아니다
})

// 시작 승인(start-approval.spec.js 와 같은 꼴을 줄인 것) - 바깥에서 시작한 일 하나
const START_ID = 'task_' + '7'.repeat(32)
const startTask = () => ({
  id: START_ID, connection: 'codex-desk', service: 'chatgpt', status: 'requested', start_approval: true, source: { kind: 'chat' },
  assignee: { agent_id: 'claude' }, permission: 'edits', workspace_ref: 'nabla', workspace: null,
  brief: { task: 'Add a dark-mode toggle to the settings page', context: '', completion_criteria: [] },
  approval: { state: 'pending' }, runs: [], expires_at: new Date(Date.now() + 23 * HOUR).toISOString(),
  created_at: new Date().toISOString(), updated_at: new Date().toISOString(),
})
const startDetail = (task) => ({ ...task, permission_enforced: true, start_view: {
  target: { kind: 'agent', id: 'claude', name: 'Claude Code' },
  nodes: [{ id: 'solo', agent_id: 'claude', agent_name: 'Claude Code', specialized: false, base_name: null, model: null, effort: null, permission: 'edits' }],
  requested: { model: null, effort: null }, workspace: 'nabla', requester: { connection: 'codex-desk', service: 'chatgpt', kind: 'local' },
  expires_at: task.expires_at,
} })

/** 시작 승인을 기다리는 일의 목록 - `state.tasks` 를 바꾸면 다음 공용 읽기(3초)가 본다 */
async function stubStartTasks(page) {
  const state = { tasks: [] }
  await page.route((url) => url.pathname === '/api/tasks' && url.searchParams.get('status') === 'requested', (route) => {
    const rows = urlOf(route).searchParams.get('source') === 'run_request' ? [] : state.tasks
    return route.fulfill({ json: { tasks: rows, total: rows.length, run_requests: 0 } })
  })
  await page.route(new RegExp(`/api/tasks/${START_ID}$`), (route) => route.fulfill({ json: startDetail(state.tasks[0] || startTask()) }))
  return state
}

test('the start approval window waits while the runtime shows the Inbox and stands up when the runtime leaves it', async ({ page }) => {
  const state = await stubStartTasks(page)
  await openEngine(page)
  await pickTab(page, 'Inbox')
  await expect(engineSurface(page, 'inbox').getByTestId('inbox-tab')).toHaveAttribute('data-active', 'true')
  state.tasks.push(startTask())
  await expect(engineSurface(page, 'inbox').getByTestId('start-approval-card')).toBeVisible()      // 다음 공용 읽기(3초)가 새 요청을 가져온다
  await expect(page.getByTestId('start-approval-window')).toHaveCount(0)                            // 같은 카드가 있는 Inbox 를 창이 가리지 않는다
  await runtimeGo(page, null)
  await expect(page.getByTestId('start-approval-window')).toBeVisible()
})

test('an Inbox opened in a Chat drawn before the engine answers counts as on screen, then and once it answers', async ({ page }) => {
  const state = await stubStartTasks(page)
  const statuses = [managedStatus('starting')]
  await stubAdoptAll(page)
  await stubEngineChat(page, { stood: true, runtime: { remembered: true }, statuses })
  await page.goto('/')
  await expect(engineDraft(page)).toBeVisible()
  await runtimeGo(page, 'inbox')
  state.tasks.push(startTask())
  const card = engineSurface(page, 'inbox').getByTestId('start-approval-card')
  const approval = page.getByTestId('start-approval-window')
  await expect(card).toBeVisible()
  await expect(approval).toHaveCount(0)
  statuses.push(managedStatus('running'))
  await engineViewsReady(page)
  await expect(card).toBeVisible()
  await expect(approval).toHaveCount(0)
  await runtimeGo(page, null)
  await expect(approval).toBeVisible()
})

// handoff 와 그 터미널(inbox-run-handoff.spec.js 와 같은 꼴을 줄인 것) - 실제 CLI · PTY 는 없다
const HANDOFF = {
  schema: 1, id: 'hof_' + 'e'.repeat(32), requested_by: 'agent:claude', origin: { kind: 'run', run_id: 'run-88', node: 'lead' }, target: 'claude',
  task: 'Pair with the person on the flaky upload test', task_kind: 'coding', reason: 'It needs someone watching the rerun', cwd: null,
  permission_mode: 'default', route: null, surface: 'terminal', state: 'pending', created_at: '2026-11-18T07:40:00Z', expires_at: '2099-01-01T00:00:00Z',
  updated_at: '2026-11-18T07:40:00Z',
}

async function stubHandoff(page) {
  const state = { row: { ...HANDOFF }, approved: [] }
  await page.route(/\/api\/agent-handoffs(?:[/?]|$)/, (route) => {
    const req = route.request()
    const path = urlOf(route).pathname
    if (req.method() === 'GET' && path === '/api/agent-handoffs') return route.fulfill({ json: { handoffs: [state.row] } })
    if (req.method() === 'POST' && path === `/api/agent-handoffs/${HANDOFF.id}/approve`) {
      state.approved.push(req.postDataJSON())
      state.row = { ...state.row, state: 'started', terminal_id: 'term-9', terminal: { id: 'term-9', alive: true } }
      return route.fulfill({ json: { handoff: state.row, terminal: { id: 'term-9', label: 'Claude', agent_id: 'claude', cwd: 'C:/scratch/term-9', alive: true,
        cols: 120, rows: 32 } } })
    }
    return route.fulfill({ status: 404, json: { detail: 'not in this fixture' } })
  })
  await page.route(/\/api\/terminals\/term-9$/, (route) => route.fulfill({
    json: { id: 'term-9', label: 'Claude', agent_id: 'claude', cwd: 'C:/scratch/term-9', alive: true, cols: 120, rows: 32 },
  }))
  await page.routeWebSocket(/\/api\/terminals\/term-9\/stream$/, (ws) => {
    ws.onMessage(() => {})
    ws.send(JSON.stringify({ event: 'backlog', data: 'Fixture agent ready\r\n> ', info: { id: 'term-9', alive: true } }))
  })
  return state
}

test('an approved handoff in Chat\'s Inbox opens its terminal beside Chat, and the card knows it runs there', async ({ page }) => {
  const handoff = await stubHandoff(page)
  await openEngine(page)
  await pickTab(page, 'Inbox')
  const card = engineSurface(page, 'inbox').getByTestId('handoff-card')
  await expect(card).toHaveAttribute('data-stage', 'pending')
  await card.getByTestId('handoff-card-approve').click()
  await expect.poll(() => handoff.approved).toEqual([{ cwd: null }])
  const tab = page.getByTestId('terminal-tab')
  await expect(tab).toBeVisible()
  await expect(tab.locator('.xterm-rows').first()).toContainText('Fixture agent ready')
  await expect(engineSurface(page, 'inbox').getByTestId('terminal-tab')).toHaveCount(0)
  await expect(page.getByTestId('rail-chat')).toHaveAttribute('aria-current', 'page')
  await expect(card).toHaveAttribute('data-stage', 'running')
  await expect(card.getByTestId('handoff-card-status')).toHaveText('It is running in a terminal in Chat.')
  await page.unrouteAll({ behavior: 'ignoreErrors' })
})

test('with Chat not able to start, Inbox and Tasks open as full panes with the 52px header and ask the runtime nothing', async ({ page }) => {
  await stubAdoptAll(page)
  const calls = await stubEngineChat(page, { statuses: [engineStatus({ configured: false, reachable: false })] })
  await page.goto('/')
  await expect(page.getByTestId('runtime-chat-failed')).toBeVisible()
  // 레일의 주 탭은 넷이고(D660 6) Inbox · Tasks 는 그 가운데 없다
  const order = await rail(page).locator('[data-rail-tab]').evaluateAll((els) => els.map((el) => el.getAttribute('data-testid')))
  expect(order).toEqual(['rail-chat', 'rail-agents', 'rail-automations', 'rail-project'])
  await openInbox(page)
  await expect(page.getByTestId('inbox-tab')).not.toHaveAttribute('data-embedded', 'true')
  expect((await page.getByTestId('inbox-tab').locator('header').boundingBox()).height).toBe(52)
  await expect(rail(page).locator('[data-rail-tab][aria-current="page"]')).toHaveCount(0)                    // 전체 화면의 Inbox 는 레일 항목이 아니다
  await openTasks(page)
  expect((await page.getByTestId('tasks-tab').locator('header').boundingBox()).height).toBe(52)
  await expect(rail(page).locator('[data-rail-tab][aria-current="page"]')).toHaveCount(0)                    // 전체 화면의 Tasks 도
  await expect(page.getByTestId('tasks-project-index')).toHaveCount(0)
  await expect(page.getByTestId('tasks-board')).toBeVisible()
  expect(calls.embed).toBe(0)
  expect(await runtimeCalls(page)).toEqual([])
})
