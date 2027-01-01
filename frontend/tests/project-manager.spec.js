// 프로젝트를 맡은 개인 에이전트(D813)의 화면 - 맡기는 말 한 줄, 방의 칸(목표 · 말 남기기 · 멈추기 · 놓기), 방과 Inbox 에 서는 보고, 개인 에이전트의 상세에 서는 프로젝트.
// 서버는 없다 - managerFixture.js 의 가짜 서버가 맡은 것과 보고를 지어낸다. 서버 쪽 판정(누가 맡을 수 있나 · 허락 · 보고의 사실)은 tests/surface/test_project_managers.py 가,
// 말과 주기는 tests/node/project-manager.test.mjs 가, 상세의 나머지는 personal-agent-detail.spec.js 가 잰다.
import { test, expect } from './nablaTest.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { HUB_ROSTER, HUB_STATUSES, TEAMS, stubPictures, stubTeams } from './agentHubFixtures.js'
import { openInbox, railItem } from './frame.js'
import { DUET, GOAL, GROK, HERMES, managed, manager, reportDoc, reportRow, stubManagers } from './managerFixture.js'
import { API, DOCS, WEB, ago, openRoom, project } from './roomFixture.js'

const ASK = 'Manage web-app in Nabla'
const REPORT = 'rep_0000000000000001'
const report = (view) => view.locator('[data-testid="room-message"][data-source="report"]')

/** 방을 열고 머리의 단추로 칸을 편다 */
async function openPanel(page, world = {}) {
  const { state, view } = await openRoom(page, 'web-app', managed(world))
  await view.getByTestId('room-manager').click()
  const panel = view.getByTestId('manager-panel')
  await expect(panel).toBeVisible()
  return { state, view, panel }
}
/** 맡은 비서가 있는 방의 칸 */
const openManaged = (page, over = {}, world = {}) => openPanel(page, { managers: { [WEB]: manager(over) }, ...world })
/** 보고가 든 방 */
async function openReported(page, ...docs) {
  const { state, view } = await openRoom(page, 'web-app', managed({ managers: { [WEB]: manager() }, docs }))
  state.rooms[WEB].reports = docs.map(reportRow)
  state.change()
  await expect(report(view)).toHaveCount(docs.length)
  return { state, view }
}

// ── 맡기기 ──────────────────────────────────────────────────────────────────────

test('handing the project over is one sentence to an agent, and the agent then shows up by itself', async ({ page }) => {
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'])
  const { state, view, panel } = await openPanel(page)
  await expect(panel.getByRole('list', { name: 'Personal agents' }).getByRole('listitem')).toHaveText(['Grok Bot', 'Muse', 'Duet'])      // Agent Hub 의 차례다(D873)
  await expect(panel).toContainText('Tell any of them')
  await expect(panel.getByTestId('manager-ask')).toHaveText(ASK)
  await panel.getByTestId('manager-ask-copy').click()
  await expect(panel.getByRole('button', { name: 'Copied' })).toBeVisible()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(ASK)
  await expect(panel.getByRole('textbox')).toHaveCount(0)                                              // 채울 양식은 없다

  state.managers[WEB] = manager()                                                                     // 비서가 `project_manage` 로 맡았다고 적고 첫 보고를 보냈다
  state.rooms[WEB].reports = [reportRow(reportDoc(REPORT))]
  state.change()
  await expect(view.getByTestId('room-manager')).toHaveAccessibleName('Manager: Grok Bot')
  await expect(panel.getByTestId('manager-goal')).toContainText(GOAL)
})

test('a single agent is called by its name', async ({ page }) => {
  const { panel } = await openPanel(page, { callers: [GROK] })
  await expect(panel).toContainText('Tell Grok Bot')
})

test('an agent whose coding threads are off is one switch away, and the switch asks first', async ({ page }) => {
  const { state, panel } = await openPanel(page, { callers: [], connections: [HERMES({ can: { threads: false } })] })
  await expect(panel).toContainText('Turn on coding threads')
  await expect(panel.getByTestId('manager-ask')).toHaveCount(0)
  await panel.getByRole('switch', { name: 'Coding threads for Jason' }).click()
  const ask = page.getByRole('dialog', { name: 'Let Jason use your coding threads?' })
  await ask.getByRole('button', { name: 'Cancel' }).click()
  expect(state.asked.connections).toEqual([])
  await panel.getByRole('switch', { name: 'Coding threads for Jason' }).click()
  await ask.getByRole('button', { name: 'Allow threads' }).click()
  await expect(panel).toContainText('Tell Jason')
  expect(state.asked.connections.map((doc) => [doc.id, doc.can.threads])).toEqual([['jason', true]])
})

test('with no personal agent the panel leads to Providers', async ({ page }) => {
  const { panel } = await openPanel(page, { callers: [] })
  await expect(panel.getByTestId('manager-nobody')).toContainText('No personal agents yet')
  await panel.getByTestId('manager-providers').click()
  await expect(page.getByTestId('agent-hub-setup').getByRole('heading', { name: 'Providers' })).toBeVisible({ timeout: 15_000 })
})

test('agents that could not be read are not called missing', async ({ page }) => {
  let down = true
  const fail = () => (down ? { status: 500, json: { detail: 'Down' } } : undefined)
  const { panel } = await openPanel(page, { on: { 'GET /api/connections': fail, 'GET /api/connect/pc-home/callers': fail } })
  await expect(panel.getByTestId('manager-panel-error')).toContainText("Couldn't load your personal agents")
  down = false
  await panel.getByRole('button', { name: 'Retry' }).click()
  await expect(panel.getByTestId('manager-ask')).toHaveText(ASK)
})

// ── 방의 칸 ─────────────────────────────────────────────────────────────────────

test('the panel says the goal, the cadence and when the agent last came by', async ({ page }) => {
  const { view, panel } = await openManaged(page)
  await expect(panel.getByTestId('manager-checked')).toHaveText('Checked 12m ago')
  await expect(panel.getByTestId('manager-goal')).toContainText(GOAL)
  await expect(panel).toContainText('Every hour')
  await expect(panel.getByTestId('manager-reports')).toContainText('Every day at 18:00 · next in 21h')
  for (const quiet of ['manager-state', 'manager-again', 'manager-files', 'manager-notes']) await expect(panel.getByTestId(quiet)).toHaveCount(0)      // 잘 돌면 말하지 않는다
  await expect(view.getByTestId('room-manager-state')).toHaveCount(0)
  await view.getByTestId('room-manager').click()
  await expect(panel).toHaveCount(0)
})

test('what you write there waits for its next check', async ({ page }) => {
  const { state, panel } = await openManaged(page, { notes: [{ at: ago(26 * 60), text: 'Use the shared error format.', read: true }] })
  const box = panel.getByTestId('manager-note-input')
  await box.fill('x'.repeat(2001))
  await expect(panel.getByRole('alert')).toHaveText('Keep it under 2,000 characters')
  await expect(panel.getByTestId('manager-note-send')).toBeDisabled()
  await box.fill('Do the login redirect first.')
  await box.press('Enter')
  await expect(panel.getByTestId('manager-note-sent')).toHaveText('Grok Bot reads it at its next check')
  await expect(box).toHaveValue('')
  await expect(panel.getByTestId('manager-notes').getByRole('listitem')).toHaveText([/Use the shared error format\./, /Do the login redirect first\..*Not read yet/])
  expect(state.asked.told).toEqual([{ pid: WEB, text: 'Do the login redirect first.' }])
})

test('pausing stops the work of the project, and removing the manager asks first', async ({ page }) => {
  const { state, view, panel } = await openManaged(page)
  await panel.getByTestId('manager-pause').click()
  await expect(panel.getByTestId('manager-state')).toHaveText('Paused')
  await expect(panel.getByTestId('manager-reports')).not.toContainText('next')
  expect(state.calls.patches).toEqual([{ pid: WEB, changes: { autonomy: { paused: true } } }])
  await expect(view.getByTestId('room-manager-state')).toHaveCount(0)                                 // 멈춤은 머리의 제목 곁이 말한다
  await expect(view.getByTitle("Agents don't start on their own in this project")).toHaveText('Paused')
  await panel.getByTestId('manager-pause').click()
  await expect(panel.getByTestId('manager-pause')).toHaveText('Pause')
  await expect(panel.getByTestId('manager-state')).toHaveCount(0)

  await panel.getByTestId('manager-remove').click()
  const ask = page.getByRole('dialog', { name: 'Remove Grok Bot as manager?' })
  await ask.getByRole('button', { name: 'Cancel' }).click()
  expect(state.asked.removed).toEqual([])
  await panel.getByTestId('manager-remove').click()
  await ask.getByRole('button', { name: 'Remove' }).click()
  await expect(panel.getByTestId('manager-ask')).toHaveText(ASK)                                     // 다시 맡길 말이 그 자리에 선다
  expect(state.asked.removed).toEqual([WEB])
})

test('a lost connection and a late report are said in words, with the sentence that brings the agent back', async ({ page }) => {
  const { state, view, panel } = await openManaged(page, { assistant: { connected: false } })
  await expect(view.getByTestId('room-manager-state')).toHaveText('Not connected')
  await expect(panel.getByTestId('manager-state')).toHaveText('Not connected')
  await expect(panel.getByTestId('manager-again')).toContainText(ASK)
  state.managers[WEB] = manager({ last_check_at: null, report: { late: true } })
  state.rooms[WEB].reports = [reportRow(reportDoc(REPORT))]                                           // 새 보고가 오면 맡은 것을 곧바로 다시 읽는다
  state.change()
  await expect(view.getByTestId('room-manager-state')).toHaveText('Report late')
  await expect(panel.getByTestId('manager-checked')).toHaveText('Not checked yet')
  await expect(panel.getByTestId('manager-reports')).not.toContainText('next')
  await expect(panel.getByTestId('manager-again')).toContainText('Tell Grok Bot again')
  await expect(view.getByTestId('room-manager')).toHaveAccessibleName('Manager: Grok Bot, Report late')
})

test('an agent that may only read says so, and one click lets it edit', async ({ page }) => {
  const { state, panel } = await openManaged(page, { assistant: { edits: false } })
  await expect(panel.getByTestId('manager-files')).toContainText('Read only')
  state.managers[WEB].assistant.edits = true
  await panel.getByTestId('manager-allow-edits').click()
  await expect(panel.getByTestId('manager-files')).toHaveCount(0)
  expect(state.asked.callers).toEqual([{ id: GROK.id, max_permission: 'edits' }])
})

test('a server without managers shows no place for one', async ({ page }) => {
  const missing = () => ({ status: 404, json: { detail: 'Not Found' } })
  const { view } = await openRoom(page, 'web-app', managed({ on: { [`GET /api/projects/${WEB}/manager`]: missing } }))
  await expect(view.getByTestId('room-message')).toHaveCount(6)
  await expect(view.getByTestId('room-manager')).toHaveCount(0)
  await view.getByTestId('project-more').click()
  await expect(page.getByTestId('project-open-activity')).toBeVisible()
  await expect(page.getByTestId('project-open-manager')).toHaveCount(0)
})

test('in a narrow window the panel fills the room and its message box stays in reach', async ({ page }) => {
  const { view, panel } = await openManaged(page)
  await page.setViewportSize({ width: 390, height: 640 })
  await expect(panel.getByTestId('manager-note-input')).toBeInViewport({ ratio: 1 })
  const box = await panel.boundingBox()
  expect(box.x).toBeGreaterThanOrEqual(0)
  expect(box.x + box.width).toBeLessThanOrEqual(390)
  await expect(view.getByTestId('room-manager')).toHaveAccessibleName('Manager: Grok Bot')            // 머리에는 얼굴만 남는다
})

// ── 보고 ────────────────────────────────────────────────────────────────────────

test('a report stands in the channel among the sessions and opens beside it with the facts Nabla checked', async ({ page }) => {
  const { state, view } = await openReported(page, reportDoc(REPORT))
  await expect(report(view)).toContainText('Grok Bot')
  await expect(report(view).locator('[data-room-title]')).toHaveText('2 done, 1 needs you')
  await expect(report(view)).toContainText('The checkout form is done and its tests pass.')           // 방의 줄은 꾸밈을 벗긴 글이다
  await report(view).locator('[data-room-title]').click()
  const panel = view.getByTestId('report-panel')
  await expect(panel.getByText('done', { exact: true })).toHaveJSProperty('tagName', 'STRONG')      // 칸은 글의 꾸밈을 그린다
  await expect(panel.getByTestId('report-next').getByRole('listitem')).toHaveText(['Fix the login redirect', 'Update the dependencies after the release'])
  await expect(panel.getByTestId('report-needs_you')).toContainText('Review API errors')
  await expect(panel.getByTestId('report-done').getByTestId('report-thread')).toHaveCount(2)
  await expect(panel.getByTestId('report-in_progress')).toContainText('Bug Fix')
  await expect(panel.getByTestId('report-failed')).toHaveCount(0)
  await expect.poll(() => state.asked.read).toEqual([REPORT])                                         // 연 보고는 읽은 것이다

  await panel.getByTestId('report-needs_you').getByTestId('report-thread').click()
  await expect(railItem(page, 'Chat')).toHaveAttribute('aria-current', 'page')
})

test('a reply waits for the next check and stays under the report', async ({ page }) => {
  const { state, view } = await openReported(page, reportDoc(REPORT))
  await report(view).hover()
  await report(view).getByTestId('room-message-reply').click()
  const panel = view.getByTestId('report-panel')
  const box = panel.getByTestId('report-reply-input')
  await expect(box).toBeFocused()
  await box.fill('Use the shared error format.')
  await box.press('Enter')
  await expect(panel.getByTestId('report-reply-sent')).toHaveText('Grok Bot reads it at its next check')
  await expect(panel.getByTestId('report-notes')).toContainText('Use the shared error format.')
  await expect(box).toHaveValue('')
  expect(state.asked.notes).toEqual([{ id: REPORT, text: 'Use the shared error format.' }])
})

test('a report made while Chat was off says that nobody checked it', async ({ page }) => {
  const { view } = await openReported(page, reportDoc(REPORT, { source: { next: [], facts: { since: ago(60), state: 'off', counts: {}, needs_you: [], failed: [], done: [], in_progress: [] } } }))
  await report(view).locator('[data-room-title]').click()
  await expect(view.getByTestId('report-unchecked')).toHaveText("Nabla couldn't check this report because Chat wasn't running")
  await expect(view.getByTestId('report-next')).toHaveCount(0)
})

test('a bot that manages a project stands with its own picture in the room, on its panel and in the Inbox', async ({ page }) => {
  const picture = `data:image/svg+xml;base64,${Buffer.from('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><circle cx="50" cy="50" r="40" fill="#c33"/></svg>').toString('base64')}`
  const who = { name: 'Nablanous PM', service: GROK.service }
  const bots = [{ id: 'pm', name: who.name, last_seen_at: ago(2), picture, has_own_picture: true, has_picture_override: false }]
  const doc = reportDoc(REPORT, { source: { sender: who } })
  const { state, view } = await openRoom(page, 'web-app', managed({ callers: [{ ...GROK, bots }], managers: { [WEB]: manager({ assistant: who }) }, docs: [doc] }))
  state.rooms[WEB].reports = [reportRow(doc)]
  state.change()
  const drawn = (at) => at.locator('[data-picture="character"] img').first()
  await expect(drawn(report(view))).toHaveAttribute('src', picture)
  await view.getByTestId('room-manager').click()
  await expect(drawn(view.getByTestId('manager-panel'))).toHaveAttribute('src', picture)
  await openInbox(page)
  await expect(page.getByTestId('news-row')).toContainText(who.name)
  await expect(drawn(page.getByTestId('news-row'))).toHaveAttribute('src', picture)
})

test('the Inbox names the project of a report and opens its room', async ({ page }) => {
  await openReported(page, reportDoc(REPORT))
  await openInbox(page)
  const row = page.getByTestId('news-row')
  await expect(row).toContainText('Grok Bot')
  await row.click()
  const detail = page.getByTestId('report-detail')
  await expect(detail.getByTestId('report-about')).toHaveText('web-app')
  await expect(detail.getByTestId('report-done').getByTestId('report-thread')).toHaveCount(2)
  await detail.getByTestId('report-open-project').click()
  await expect(railItem(page, 'Workspace')).toHaveAttribute('aria-current', 'page')
  await expect(page.getByTestId('project-view')).toHaveAttribute('data-project-id', WEB)
})

// ── 개인 에이전트의 상세 ────────────────────────────────────────────────────────

/** Agent Hub 에서 그 개인 에이전트의 상세를 연다 */
async function openPersonal(page, over = {}) {
  await stubAgentsTab(page, { roster: HUB_ROSTER, statuses: HUB_STATUSES, connections: {} })
  await stubPictures(page)
  await stubTeams(page, TEAMS)
  const state = await stubManagers(page, { projects: [project(WEB, 'web-app'), project(API, 'api-server'), project(DOCS, 'docs')], ...over })
  await openAgents(page)
  await page.getByRole('button', { name: GROK.name, exact: true }).click()
  await expect(page.getByTestId('personal-agent-detail')).toBeVisible()
  return state
}

test('the page of a personal agent lists the projects it manages and opens their rooms', async ({ page }) => {
  const other = { id: DUET.id, name: DUET.name, service: DUET.service }
  await openPersonal(page, { managers: { [WEB]: manager(), [API]: manager({ project_id: API, project: 'api-server', report: { late: true } }), [DOCS]: manager({ project_id: DOCS, project: 'docs', assistant: other }) } })
  const rows = page.getByTestId('personal-agent-projects').getByTestId('personal-project')
  await expect(rows).toHaveText(['web-appChecked 12m ago', 'api-serverReport late'])                    // 다른 에이전트가 맡은 docs 는 여기 없다
  await expect(rows.first()).toHaveAccessibleName('web-app Checked 12m ago')
  await rows.first().click()
  await expect(railItem(page, 'Workspace')).toHaveAttribute('aria-current', 'page')
})

test('an agent that manages nothing yet shows what to tell it', async ({ page }) => {
  await openPersonal(page)
  await expect(page.getByTestId('personal-project-ask')).toHaveText(`Say “${ASK}”`)
  await expect(page.getByTestId('personal-project-ask').getByTestId('manager-ask-copy')).toBeVisible()
})

test('when another assistant already watches Nabla, other assistants do not suggest managing a project', async ({ page }) => {
  const duet = { id: DUET.id, name: DUET.name, service: DUET.service }
  await openPersonal(page, { managers: { [WEB]: manager({ project_id: WEB, project: 'web-app', assistant: duet }) } })
  await expect(page.getByTestId('personal-agent-projects')).toHaveCount(0)
  await expect(page.getByTestId('personal-project-ask')).toHaveCount(0)
})
