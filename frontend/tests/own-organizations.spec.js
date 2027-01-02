// 본인의 다른 컴퓨터에 있는 조직(D885) - 같은 Nabla 계정으로 로그인해 이어 둔 컴퓨터의 조직이 이 PC 의 Workspace 에 그대로 선다. 방 · 세션 · 할 일은 모두 그 컴퓨터의 것이고 어느 컴퓨터의
// 것인지 늘 이름이 함께 선다. 서버는 없다(ownComputersFixture.js). 조직 줄의 판정은 tests/surface/test_team_workspace_logic.py, 그 컴퓨터가 누구에게 무엇을 여는지는
// tests/surface/test_people_own_organizations.py 와 tests/test_connect_own.py 가 잰다. 격리 인스턴스에서 돌린다:
//   python scripts/browser_tests.py own-organizations.spec.js
import { test, expect } from './nablaTest.js'
import { engineStatus, engineViewsReady, runtimeCalls, stubEngineChat } from './engineFixture.js'
import { openAccountMenu, railItem } from './frame.js'
import { ACME, DOCS, MEMBER, ORG, OWNER, PAUL, TARGETS, WEB, ago, message, project, roomRow, said, sharedDetail, thread } from './roomFixture.js'
import { LAB, LAST, NIGHT, STORE, computer, night, openWith, remembered } from './ownComputersFixture.js'

const switcher = (page) => page.getByTestId('workspace-switcher')
const places = (page) => page.getByTestId('workspace-place-item')
const gate = (page) => page.getByTestId('place-gate')
const room = (page) => page.getByTestId('project-view')
const rows = (page) => page.getByTestId('workspace-nav-shared-row')
const elsewhere = (page) => page.getByTestId('workspace-computer')
const dialog = (page) => page.getByTestId('computer-dialog')
const line = (page) => page.getByTestId('room-offline')
const running = (page) => page.getByTestId('workspace-nav-state')
/** 글이 제 자리에서 잘렸는가 - 줄어드는 이름이 아니라 그 이름을 담은 칸에 묻는다 */
const spills = (locator) => locator.evaluate((el) => el.scrollWidth > el.clientWidth)
const stored = (page, key) => page.evaluate((name) => localStorage.getItem(name), key)
/** 보이는 창으로 돌아왔다 */
const back = (page) => page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
/** 창으로 돌아와 컴퓨터의 목록을 새로 읽기 시작했다. 앞의 읽기가 끝나기 전에 돌아오면 앱은 그 답으로 지내다 30초 뒤에 다시 읽는다 - 방금 바꾼 것을 담을 읽기가 나갈 때까지 돌아온다 */
const look = (page) => expect(() => Promise.all([
  page.waitForRequest((request) => new URL(request.url()).pathname === '/api/connect/status', { timeout: 500 }), back(page),
])).toPass({ timeout: 20_000 })
/** 메시지에 포인터를 올려 그 동작을 누른다 */
async function act(page, id, name) {
  await message(page, id).hover()
  await message(page, id).getByTestId(`room-message-${name}`).click()
}
/** 이 PC 에 `Acme` 가 있는 사람 */
const withAcme = (over = {}) => ({ organizations: { personal: { id: 'org_home', name: 'Personal', workspace: { id: 'ws_home', name: 'Personal' } }, organizations: [ACME([WEB])] }, ...over })
const OPENED = { storage: remembered() }
/** 이 PC 하나만 쓰는 사람 - 계정 메뉴의 Sign out 이 이 브라우저가 아니라 Nabla 계정에서 나간다 */
const ALONE = { ...OWNER, sign_in: [] }
/** 다른 컴퓨터를 두고 이 브라우저에 남은 것의 이름들 */
const kept = (page) => page.evaluate(() => Object.entries(localStorage).filter(([key, value]) => /own:|dev_laptop|Laptop|Night Shift/.test(`${key} ${value}`)).map(([key]) => key).sort())
/** 부탁을 저 컴퓨터가 받기도 전에 끝난 실패(backend/connect_own.py) */
const OFF = { status: 503, json: { detail: 'That computer is off or not connected', code: 'computer_offline' } }
/** 보드의 카드 하나(backend/people_board.py) */
const card = (ref, title, over = {}) => ({ ref, kind: 'task', title, person: null, agent: null, state: 'not_started', waiting_for: null, claim: null, last_activity_at: ago(4), address: null, actions: ['claim'], ...over })
const board = (columns) => ({ columns: ['todo', 'working', 'waiting', 'done'].map((id) => ({ id, cards: columns[id] || [] })), done_older: 0 })
const taskCard = (page, ref) => page.locator(`[data-testid="board-card"][data-card-ref="${ref}"]`)

test('an approved computer returns without a click after startup', async ({ page }) => {
  const laptop = computer('dev_laptop', 'Laptop', { connected: false, autoConnect: true })
  await openWith(page, [laptop], withAcme())
  await switcher(page).click()
  await expect(places(page)).toHaveCount(3)
  await expect(places(page).last()).toHaveText(/^Night Shift\s*Laptop\s*$/)
  if (process.env.NABLA_ORG_SHOTS) await page.screenshot({ path: process.env.NABLA_ORG_SHOTS + '/after.png' })
  await places(page).last().click()
  await page.getByTestId('workspace-view-now').click()
  await expect(page.getByTestId('org-now-view')).toBeVisible()
  await page.getByTestId('workspace-view-activity').click()
  await expect(page.getByTestId('org-activity')).toBeVisible()
  await expect(page.getByTestId('workspace-view-settings')).toHaveCount(0)
  await expect(page.getByTestId('workspace-view-members')).toHaveCount(0)
  await expect(page.getByTestId('org-activity-export')).toHaveCount(0)
  expect(laptop.asked).toContain(`GET /api/organizations/${NIGHT}/now`)
  expect(laptop.asked).toContain(`GET /api/organizations/${NIGHT}/activity`)
  expect(laptop.refused).toEqual([])
})

test('a computer that refused is asked again after five minutes, not every half minute', async ({ page }) => {
  await page.clock.install()
  const laptop = computer('dev_laptop', 'Laptop', { connected: false, autoConnect: true, down: 'cut' })
  const { net } = await openWith(page, [laptop], withAcme())
  await expect.poll(() => net.resumes).toEqual(['dev_laptop'])
  await page.clock.runFor(270_000)
  expect(net.resumes).toEqual(['dev_laptop'])
  await page.clock.runFor(61_000)
  await expect.poll(() => net.resumes).toEqual(['dev_laptop', 'dev_laptop'])
})

test('an organization on my other computer opens here with everything in it, and what I do in its room happens on that computer', async ({ page }) => {
  const laptop = computer('dev_laptop', 'Laptop', { said: { [LAB]: [said('hi', PAUL, 'The deck is in the shared folder', { mine: false })] } })
  const here = await openWith(page, [laptop])
  await expect(switcher(page)).toHaveText('Personal')
  await switcher(page).click()
  await expect(places(page)).toHaveText(['Personal', /^Night Shift\s*Laptop\s*$/])
  await expect(elsewhere(page)).toHaveCount(0)
  await places(page).nth(1).click()
  await expect(switcher(page)).toHaveText(/^Night Shift\s*Laptop\s*$/)
  await railItem(page, 'Workspace').hover()
  await expect(page.getByTestId('rail-tooltip')).toContainText('Night Shift on Laptop')
  await expect(rows(page)).toHaveText(['lab-notes'])
  await expect(room(page).getByRole('heading', { level: 1 })).toHaveText('lab-notes')
  await expect(room(page)).toHaveAttribute('data-computer', 'dev_laptop')
  await expect(room(page).getByTestId('room-said')).toContainText('The deck is in the shared folder')
  await expect(message(page, 'l-fix').getByTestId('room-state')).toHaveText('Working')
  await expect(message(page, 'l-fix').getByTestId('room-message-person')).toHaveCount(0)
  await expect(message(page, 'l-fix')).not.toContainText('You')
  await expect(room(page).getByTestId('room-faces')).toHaveAttribute('aria-label', /Paul Kim \(here now\)/)

  // 사람들에게 말하고, 그 컴퓨터의 에이전트에게 새 일을 맡긴다
  const input = room(page).getByTestId('room-composer-input')
  await room(page).getByTestId('room-agent').click()
  await page.getByTestId('room-people-item').click()
  await input.fill('Picking this up from the desktop')
  await input.press('Enter')
  await expect(room(page).getByTestId('room-said').last()).toContainText('Picking this up from the desktop')
  await expect.poll(() => laptop.calls.says.map(({ pid, text }) => [pid, text])).toEqual([[LAB, 'Picking this up from the desktop']])
  await room(page).getByTestId('room-agent').click()
  await page.getByTestId('room-agent-item').filter({ hasText: 'Claude' }).click()
  await input.fill('Write the changelog')
  await input.press('Enter')
  await expect(message(page, 't-new-1').getByTestId('room-state')).toHaveText('Working')
  expect(laptop.calls.starts).toMatchObject([{ pid: LAB, body: { agent: { id: 'claude' }, text: 'Write the changelog' } }])

  // 멈추고, 이어서 말하고, 보관하고 되돌린다
  await act(page, 'l-fix', 'stop')
  await expect(message(page, 'l-fix').getByTestId('room-state')).toHaveText('Stopped')
  await act(page, 'l-notes', 'reply')
  const panel = room(page).getByTestId('session-panel')
  await panel.getByTestId('session-reply-input').fill('Add the dates')
  await panel.getByTestId('session-reply-input').press('Enter')
  await expect(panel.getByTestId('session-asked').last()).toHaveText('Add the dates')
  await act(page, 'l-notes', 'more')
  await page.getByRole('menuitem', { name: 'Archive', exact: true }).click()
  await expect(message(page, 'l-notes')).toHaveCount(0)
  await page.getByTestId('toast').getByRole('button', { name: 'Undo', exact: true }).click()
  await expect(message(page, 'l-notes')).toHaveCount(1)
  expect(laptop.calls.stops).toEqual(['l-fix'])
  expect(laptop.calls.replies).toMatchObject([{ tid: 'l-notes', body: { text: 'Add the dates' } }])
  expect(laptop.calls.archives).toEqual([{ tid: 'l-notes', archived: true }, { tid: 'l-notes', archived: false }])

  // 그 컴퓨터 앞에서 하는 일은 서지 않는다
  await room(page).getByTestId('project-more').click()
  await expect(page.getByRole('menuitem')).toHaveText(['Activity', 'Archived sessions'])
  await page.getByTestId('project-open-archived').click()
  await expect(room(page).getByTestId('archived-row')).toContainText(['Old spike on the laptop'])
  for (const id of ['project-share', 'room-invite', 'workspace-nav-add']) await expect(page.getByTestId(id)).toHaveCount(0)
  await expect(page.getByTestId('workspace-host-selector-trigger')).toHaveText('Laptop')
  const views = await page.locator('[data-testid^="workspace-view-"]').evaluateAll((items) => items.map((item) => item.dataset.testid))
  expect(views).toEqual(['workspace-view-now', 'workspace-view-activity'])

  // 이 PC 에는 아무것도 가지 않았고, 그 컴퓨터가 열지 않은 길을 부르지 않았다
  expect(laptop.refused).toEqual([])
  for (const kind of ['says', 'starts', 'stops', 'replies', 'archives']) expect(here.calls[kind]).toEqual([])
})

test('tasks and shared sessions of that room are the ones on that computer', async ({ page }) => {
  const laptop = computer('dev_laptop', 'Laptop', { board: board({ todo: [card('task_7', 'Print the badges')] }) })
  await openWith(page, [laptop], OPENED)
  await expect(message(page, 'l-fix')).toBeVisible()
  await room(page).getByTestId('room-view-tasks').click()
  await expect(taskCard(page, 'task_7')).toContainText('Print the badges')
  await room(page).getByTestId('room-view-channel').click()
  await room(page).getByTestId('room-audience').click()
  await page.getByTestId('room-audience-item').filter({ hasText: 'Everyone here' }).click()
  await room(page).getByTestId('room-composer-input').fill('Plan the release')
  await room(page).getByTestId('room-composer-send').click()
  await expect(message(page, 's-new-1')).toContainText('Plan the release')
  expect(laptop.calls.shares).toMatchObject([{ project_id: LAB, text: 'Plan the release' }])
  expect(laptop.refused).toEqual([])
})

test('Open in Chat opens that very conversation on that computer', async ({ page }) => {
  await stubEngineChat(page)
  const laptop = computer()
  await openWith(page, [laptop], { ...OPENED, on: { 'GET /api/engine/status': () => ({ json: engineStatus() }), 'POST /api/engine/embed': () => ({ json: { url: '/api/runtime/#token=ticket-1' } }) } })
  await act(page, 'l-notes', 'open')
  await expect(railItem(page, 'Chat')).toHaveAttribute('aria-current', 'page')
  await engineViewsReady(page)
  await expect.poll(() => runtimeCalls(page, 'openEnvironment')).toEqual([{ environmentId: 'env-dev_laptop', label: 'Laptop', threadId: 'l-notes' }])
  expect(await runtimeCalls(page, 'openThread')).toEqual([])                                          // 이 PC 의 같은 이름의 대화를 열지 않는다
})

test('two organizations with one name, and one repository on both computers, stay apart', async ({ page }) => {
  const twin = night([WEB], { id: ORG, name: 'Acme', workspace: { id: `ws_${'a'.repeat(32)}`, name: 'Acme' } })
  const claimed = (id, address) => ({ id, holder: { person: { id: PAUL.id, name: PAUL.name, initials: 'PK' }, address, agent: 'Codex', you: false }, task_ref: null, paths: ['src/**'], summary: 'src/**', state: 'active' })
  const laptop = computer('dev_laptop', 'Laptop', {
    projects: [project(WEB, 'web-app')], organizations: { organizations: [twin] }, rooms: { [WEB]: { threads: [thread('l-web', 'Only on the laptop', { status: 'running' })] } },
    said: { [WEB]: [said('there', PAUL, 'Said on the laptop', { mine: false })] }, claims: [claimed('cl_there', 'thread:l-web')],
  })
  const here = await openWith(page, [laptop], withAcme({ storage: { [LAST]: ORG }, said: { [WEB]: [said('here', PAUL, 'Said on this one', { mine: false })] }, claims: [claimed('cl_here', 'thread:t-fix')] }))
  const words = room(page).getByTestId('room-said')
  const claim = room(page).getByTestId('session-panel').getByTestId('claim-chip')
  const openClaim = async (id) => {
    await message(page, id).locator('[data-room-title]').click()
    await expect(room(page).getByTestId('session-panel')).toHaveAttribute('data-session-id', id)
    await expect(room(page).getByTestId('room-list').getByTestId('claim-chip')).toHaveCount(0)
  }
  await expect(message(page, 't-fix')).toBeVisible()
  await expect(words).toContainText(['Said on this one'])
  await openClaim('t-fix')
  await expect(claim).toHaveCount(1)
  await expect(claim).toHaveAttribute('data-claim-id', 'cl_here')
  await expect(switcher(page)).toHaveText('Acme')
  const input = room(page).getByTestId('room-composer-input')
  await input.fill('For this computer')
  await switcher(page).click()
  await expect(places(page)).toHaveText(['Personal', 'Acme', /^Acme\s*Laptop\s*$/])
  await expect(places(page).nth(2)).toHaveAttribute('title', 'Acme on Laptop')
  // 저 컴퓨터가 아직 답하지 않은 동안 이 PC 에서 읽은 말이 그 방에 서지 않는다
  const there = `GET /api/organizations/${ORG}/projects/${WEB}/room`
  let answer = null
  laptop.on[there] = () => new Promise((done) => { answer = done })
  await places(page).nth(2).click()
  await expect(message(page, 'l-web')).toBeVisible()
  await expect.poll(() => !!answer).toBe(true)
  await expect(words).toHaveCount(0)
  delete laptop.on[there]
  answer()
  await expect(message(page, 't-fix')).toHaveCount(0)
  await expect(words).toContainText(['Said on the laptop'])
  await expect(words).toHaveCount(1)
  await openClaim('l-web')
  await expect(claim).toHaveAttribute('data-claim-id', 'cl_there', { timeout: 2_000 })                 // 방금 이 PC 에서 읽은 것으로 답하지 않는다
  await expect(input).toHaveValue('')                                                                  // 쓰던 글은 그 컴퓨터의 방으로 따라가지 않는다
  await input.fill('For the laptop')

  await switcher(page).click()
  await places(page).nth(1).click()
  await expect(message(page, 't-fix')).toBeVisible()
  await expect(message(page, 'l-web')).toHaveCount(0)
  await expect(words).toHaveCount(1)
  await expect(words).toContainText(['Said on this one'])
  await openClaim('t-fix')
  await expect(claim).toHaveAttribute('data-claim-id', 'cl_here')
  await expect(input).toHaveValue('For this computer')
  await switcher(page).click()
  await places(page).nth(2).click()
  await expect(input).toHaveValue('For the laptop')
  expect(here.calls.log.filter((key) => key.includes('/api/computers/'))).toEqual([])
  expect(laptop.refused).toEqual([])
})

test('when that computer goes off the last view stays under one line, and it comes back by itself', async ({ page }) => {
  const laptop = computer()
  await openWith(page, [laptop], OPENED)
  await message(page, 'l-fix').click()
  const panel = room(page).getByTestId('session-panel')
  await expect(panel.getByTestId('session-panel-state')).toHaveText('Working')
  await expect(panel.getByTestId('session-turns')).toContainText('Working')
  await expect(running(page)).toHaveCount(1)
  Object.assign(laptop, { down: 'offline', online: false, reason: 'host_offline' })
  laptop.change(LAB)
  await expect(line(page)).toHaveText('Laptop is offline')
  await expect(message(page, 'l-fix')).toBeVisible()
  await expect(page.locator('.error-state, [data-testid$="-error"]')).toHaveCount(0)                   // 까닭은 그 한 줄뿐이다
  // 꺼진 컴퓨터에서 무엇이 돈다고 말하지 않는다 - 목록의 도는 호, 메시지와 칸의 낱말
  await look(page)
  await expect(running(page)).toHaveCount(0)
  await expect(message(page, 'l-fix').getByTestId('room-state')).toHaveCount(0)
  await expect(panel.getByTestId('session-panel-state')).toHaveCount(0)
  await expect(panel.getByTestId('session-turns')).not.toContainText('Working')
  await expect.poll(() => laptop.missed.some((key) => key.endsWith('/messages')), { timeout: 20_000 }).toBe(true)
  await expect(page.locator('.error-state, [data-testid$="-error"]')).toHaveCount(0)                   // 열어 둔 칸도 따로 말하지 않는다
  await expect(page.getByTestId('workspace-lost')).toHaveCount(0)                                      // 넓은 창에서는 방의 한 줄이면 된다
  await room(page).getByTestId('room-composer-input').fill('Are you there?')
  await expect(room(page).getByTestId('room-composer-send')).toBeDisabled()
  await switcher(page).click()
  await expect(places(page).nth(1)).toHaveText(/^Night Shift\s*Laptop · offline\s*$/)
  await page.keyboard.press('Escape')

  Object.assign(laptop, { down: '', online: true, reason: null })
  laptop.rooms[LAB].threads.push(thread('l-late', 'Written while it was away', { lastActivityAt: ago(0) }))
  laptop.change(LAB)
  await look(page)
  await expect(message(page, 'l-late')).toBeVisible({ timeout: 20_000 })
  await expect(line(page)).toHaveCount(0)
  await expect(message(page, 'l-fix').getByTestId('room-state')).toHaveText('Working')
  await expect(running(page)).toHaveCount(1, { timeout: 20_000 })
  await expect(room(page).getByTestId('room-composer-send')).toBeEnabled()
  await expect(room(page).getByTestId('room-composer-input')).toHaveValue('Are you there?')
})

test('a shared session that was open when that computer went off is not said to be running', async ({ page }) => {
  const asked = { id: 'q_9', author: { id: PAUL.id, name: PAUL.name }, text: 'Look at the invoice list too', at: ago(1), started_at: ago(1), run_id: 'run_9' }
  const laptop = computer('dev_laptop', 'Laptop', { shared: { 's-bill': sharedDetail('s-bill', 'Check the billing endpoints', { project_id: LAB, status: 'running', running: asked }) } })
  await openWith(page, [laptop], OPENED)
  await message(page, 's-bill').click()
  const shared = room(page).getByTestId('shared-session')
  await expect(shared.getByTestId('shared-running')).toContainText('Running')
  Object.assign(laptop, { down: 'offline', online: false, reason: 'host_offline' })
  laptop.change(LAB)
  await expect(line(page)).toHaveText('Laptop is offline')
  await expect(message(page, 's-bill').getByTestId('room-state')).toHaveCount(0)
  await expect(shared.getByTestId('shared-running')).toContainText('Look at the invoice list too')      // 부탁한 글은 그대로 읽힌다
  await expect(shared.getByTestId('shared-running')).not.toContainText('Running')
  await expect(page.locator('.error-state, [data-testid$="-error"]')).toHaveCount(0)
})

// 방의 읽기는 저 컴퓨터가 바뀔 때까지 붙들고 있다가, 꺼지면 한참 답이 없다(`mute`) - 꺼진 것은 목록(`GET /api/connect/devices`)이 먼저 안다
test('the board and the faces of a computer that went off say nothing about now, and nothing there can be pressed', async ({ page }) => {
  const mine = { id: 'usr_owner', name: 'Pat Owner', initials: 'PO', you: true }
  const laptop = computer('dev_laptop', 'Laptop', { board: board({
    todo: [card('task_7', 'Print the badges')],
    working: [card('thread:l-fix', 'Fix the release script', { kind: 'session', person: mine, agent: 'Claude', state: 'working', address: 'thread:l-fix', actions: ['open', 'message'] })],
  }) })
  await openWith(page, [laptop], OPENED)
  await room(page).getByTestId('room-view-tasks').click()
  const columns = page.getByTestId('board-column')
  const faces = room(page).getByTestId('room-faces')
  await expect(columns.nth(1)).toContainText(/^Working 1/)
  await expect(page.getByTestId('board-card-actions')).toHaveCount(2)
  await expect(faces).toHaveAttribute('aria-label', /Paul Kim \(here now\)/)
  Object.assign(laptop, { down: 'offline', online: false, reason: 'host_offline', mute: true })
  await look(page)
  await expect(line(page)).toHaveText('Laptop is offline')
  expect(laptop.missed.filter((key) => key.endsWith('/room'))).toEqual([])
  await expect(columns.nth(1)).toContainText(/^Last seen working 1/)
  await expect(taskCard(page, 'task_7')).toBeVisible()
  await expect(page.getByTestId('board-card-actions')).toHaveCount(0)
  await expect(faces).toHaveAttribute('aria-label', /Paul Kim/)
  await expect(faces).not.toHaveAttribute('aria-label', /here now/)
  await expect(page.locator('.error-state, [data-testid$="-error"]')).toHaveCount(0)

  Object.assign(laptop, { down: '', online: true, reason: null })
  laptop.change(LAB)
  await look(page)
  await expect(line(page)).toHaveCount(0, { timeout: 20_000 })
  await expect(columns.nth(1)).toContainText(/^Working 1/)
  await expect(page.getByTestId('board-card-actions')).toHaveCount(2)
  await expect(faces).toHaveAttribute('aria-label', /Paul Kim \(here now\)/)
})

test('a computer that was disconnected while it was out of reach asks to be connected again', async ({ page }) => {
  const laptop = computer()
  await openWith(page, [laptop], OPENED)
  await expect(message(page, 'l-fix')).toBeVisible()
  laptop.down = 'unreachable'
  await look(page)
  await expect(line(page)).toHaveText("Can't reach Laptop")
  await expect.poll(() => laptop.missed).toContain(`GET /api/organizations/${NIGHT}/projects`)
  laptop.connected = false
  await look(page)
  await expect(gate(page)).toHaveAttribute('data-state', 'connect')                                    // 앞서 들은 `닿지 못한다` 가 지금을 가리지 않는다
  await expect(line(page)).toHaveCount(0)
})

test('a session whose answer was lost on the way is asked for again under the same name, and there is one', async ({ page }) => {
  const early = []
  const laptop = computer('dev_laptop', 'Laptop', {
    shared: { 's-bill': sharedDetail('s-bill', 'Check the billing endpoints', { project_id: LAB }) }, on: { 'POST /api/shared-sessions': () => early.shift() },
  })
  await openWith(page, [laptop], OPENED)
  await expect(message(page, 's-bill')).toBeVisible()
  await room(page).getByTestId('room-audience').click()
  await page.getByTestId('room-audience-item').filter({ hasText: 'Everyone here' }).click()
  const box = room(page).getByTestId('room-composer')
  const input = box.getByTestId('room-composer-input')
  laptop.lose.push('POST /api/shared-sessions')
  await input.fill('Plan the release')
  await input.press('Enter')
  await expect(box.getByRole('alert')).toContainText("Couldn't confirm the session started")
  await expect(input).toHaveValue('Plan the release')
  early.push(OFF)                                                                                       // 다시 누른 것은 닿지도 않았다 - 앞의 것은 여전히 모른다
  await input.press('Enter')
  await expect.poll(() => early.length).toBe(0)
  await expect(input).not.toHaveAttribute('readonly', '')
  await expect(box.getByRole('alert')).toContainText("Couldn't confirm the session started")
  await input.press('Enter')
  await expect(input).toHaveValue('')
  await expect(box.getByRole('alert')).toHaveCount(0)
  expect(laptop.calls.shares).toHaveLength(2)
  expect(laptop.calls.shares[1]).toEqual(laptop.calls.shares[0])
  await expect(message(page, 's-new-1')).toHaveCount(1)
  await expect(message(page, 's-new-2')).toHaveCount(0)

  // 그 세션에 이어 보내는 말도 같다. 사람이 고르면 새 말이다
  await message(page, 's-bill').click()
  const panel = room(page).getByTestId('shared-session')
  const reply = panel.getByTestId('shared-composer-input')
  const path = 'POST /api/shared-sessions/s-bill/messages'
  laptop.lose.push(path, path)
  await reply.fill('Add the invoices')
  await reply.press('Enter')
  await expect(panel.getByRole('alert')).toContainText("Couldn't confirm it was sent")
  await reply.press('Enter')
  await expect.poll(() => laptop.calls.sends.length).toBe(2)
  await expect(reply).not.toHaveAttribute('readonly', '')
  await panel.getByRole('button', { name: 'Send as new message', exact: true }).click()
  await expect(reply).toHaveValue('')
  const names = laptop.calls.sends.map((sent) => sent.request_id)
  expect(names[1]).toBe(names[0])
  expect(names[2]).not.toBe(names[0])
  await expect(panel.getByTestId('shared-queued')).toHaveCount(2)
})

test('claiming and messaging from the board go again under the same name when the answer is lost', async ({ page }) => {
  const claims = `POST /api/organizations/${NIGHT}/projects/${LAB}/claims`
  const notes = `POST /api/organizations/${NIGHT}/messages`
  const held = { ref: '', by: { id: 'cl_paul', holder: { person: { id: PAUL.id, name: PAUL.name, initials: 'PK' }, address: 'thread:t-paul', agent: 'Codex', session_title: 'Badges', you: false }, task_ref: 'task_7', task_title: 'Print the badges', paths: [] } }
  const laptop = computer('dev_laptop', 'Laptop', {
    board: board({ todo: [card('task_7', 'Print the badges'), card('task_8', 'Book the room')], working: [card('thread:l-fix', 'Fix the release script', { kind: 'session', state: 'working', address: 'thread:l-fix', actions: ['message'] })] }),
    on: { [claims]: (request) => { const sent = request.postDataJSON(); return sent.task_ref === held.ref && !sent.overlap ? { status: 409, json: { detail: 'Already claimed', code: 'claimed', held_by: [held.by] } } : undefined } },
  })
  await openWith(page, [laptop], OPENED)
  await room(page).getByTestId('room-view-tasks').click()
  const failed = page.getByTestId('board-action-error')
  const press = (ref) => taskCard(page, ref).getByTestId('board-card-claim-btn').click()
  const names = () => laptop.calls.claims.map((sent) => sent.request_id)
  laptop.lose.push(claims)
  await press('task_7')
  await expect(failed).toContainText('The connection was lost')
  await press('task_7')
  await expect.poll(() => names().length).toBe(2)
  await expect(failed).toHaveCount(0)
  expect(names()[1]).toBe(names()[0])
  await press('task_8')
  await expect.poll(() => names().length).toBe(3)
  expect(names()[2]).not.toBe(names()[0])

  // 누가 먼저 맡은 일을 그래도 맡겠다고 한 것의 답이 사라졌다
  held.ref = 'task_7'
  const anyway = page.getByTestId('claim-collision-confirm')
  await press('task_7')
  await expect(anyway).toBeVisible()
  laptop.lose.push(claims)
  await anyway.click()
  await expect(failed).toContainText('The connection was lost')
  await press('task_7')
  await anyway.click()
  await expect.poll(() => names().length).toBe(5)
  expect(laptop.calls.claims.slice(3).map((sent) => sent.overlap)).toEqual([true, true])
  expect(names()[4]).toBe(names()[3])
  expect(new Set(names()).size).toBe(3)

  await taskCard(page, 'thread:l-fix').getByTestId('board-card-message-btn').click()
  const input = page.getByTestId('board-message-input')
  const send = page.getByTestId('board-message-send')
  laptop.lose.push(notes, notes)
  await input.fill('Please pause')
  await send.click()
  await expect(page.getByTestId('board-message-error')).toContainText('The connection was lost')
  await send.click()
  await expect.poll(() => laptop.calls.notes.length).toBe(2)
  await expect(send).toBeEnabled()
  await input.fill('Please pause after this file')
  await send.click()
  await expect(page.getByTestId('board-notice')).toHaveText('Message sent.')
  const sent = laptop.calls.notes
  expect(sent[1]).toEqual(sent[0])
  expect(sent[2].request_id).not.toBe(sent[0].request_id)                                              // 고친 글은 새 글이다
  expect(laptop.refused).toEqual([])
})

for (const at of ['Agent Hub', 'Workspace']) {
  test(`signing out of Nabla from ${at} takes away everything this browser kept about my other computers`, async ({ page }) => {
    const laptop = computer()
    await openWith(page, [laptop], { ...OPENED, access: ALONE })
    await expect(message(page, 'l-fix')).toBeVisible()
    const input = room(page).getByTestId('room-composer-input')
    await room(page).getByTestId('room-agent').click()
    await page.getByTestId('room-agent-item').filter({ hasText: 'Claude' }).click()
    await input.fill('Write the changelog')
    await input.press('Enter')
    await expect(message(page, 't-new-1')).toBeVisible()
    await expect.poll(() => kept(page)).toEqual([
      'nabla.workspace.agent.own:dev_laptop', STORE, LAST, `nabla.workspace.room.usr_owner.own:dev_laptop/${NIGHT}`, 'nabla.workspace.seen.usr_owner', `nabla.workspace.to.${LAB}.own:dev_laptop`,
    ])
    // 이름과 고른 것뿐이다 - 프로젝트 · 세션 · 글은 남기지 않는다
    expect(JSON.parse(await stored(page, 'nabla.workspace.agent.own:dev_laptop'))).toEqual({ id: 'claude' })
    const all = await page.evaluate(() => JSON.stringify(Object.entries(localStorage)))
    for (const words of ['lab-notes', 'Fix the release script', 'Write the changelog', 'Paul Kim']) expect(all).not.toContain(words)

    if (at !== 'Workspace') await railItem(page, at).click()
    await (await openAccountMenu(page)).getByTestId('account-sign-out').click()
    await expect.poll(() => kept(page)).toEqual([])
    if (at !== 'Workspace') { await page.keyboard.press('Escape'); await railItem(page, 'Workspace').click() }
    await expect(roomRow(page, 'web-app')).toBeVisible()
    await expect(message(page, 't-fix')).toBeVisible()
    await expect(message(page, 'l-fix')).toHaveCount(0)
    await expect(switcher(page)).toHaveCount(0)
    await back(page)
    await railItem(page, 'Chat').click()                                                                // 방을 떠나는 것도 되살리지 않는다
    await expect(railItem(page, 'Chat')).toHaveAttribute('aria-current', 'page')
    expect(await kept(page)).toEqual([])
  })
}

test('a window that was left open does not bring back what signing out in another window took away', async ({ page }) => {
  await openWith(page, [computer()], OPENED)
  await expect(message(page, 'l-fix')).toBeVisible()
  await expect.poll(() => stored(page, 'nabla.workspace.seen.usr_owner')).toContain('own:dev_laptop')
  await page.evaluate(() => { for (const key of Object.keys(localStorage)) if (key.startsWith('nabla.workspace.')) localStorage.removeItem(key) })
  await railItem(page, 'Chat').click()
  await expect(railItem(page, 'Chat')).toHaveAttribute('aria-current', 'page')
  await expect.poll(() => stored(page, 'nabla.workspace.seen.usr_owner')).not.toBeNull()                 // 방을 떠난 때는 적었다
  expect(await kept(page)).toEqual([])
})

test('a teammate who comes in on this browser leaves nothing of the other computers of its owner', async ({ page }) => {
  const laptop = computer()
  const here = await openWith(page, [laptop], {
    access: MEMBER, projectsStatus: 403, organizations: { organizations: [{ id: ORG, name: 'Acme', workspace: { id: `ws_${'a'.repeat(32)}`, name: 'Acme' }, workspace_member: true }] },
    orgProjects: { [ORG]: [{ project_id: WEB, name: 'web-app', default_branch: null }] },
    storage: { ...remembered(), 'nabla.workspace.chatOrgs': JSON.stringify({ type: 'nabla:orgs', version: 1, organizations: [{ id: 'org_private', name: 'Private plan' }], threads: [], sessions: [] }),
      [`nabla.workspace.room.usr_owner.own:dev_laptop/${NIGHT}`]: LAB, 'nabla.workspace.agent.own:dev_laptop': '{"id":"claude"}', 'nabla.workspace.seen.usr_owner': JSON.stringify({ _since: ago(9), [`${LAB}.own:dev_laptop`]: ago(1) }) },
  })
  await expect(page.getByTestId('shared-project-view')).toBeVisible()
  await expect.poll(() => kept(page)).toEqual([])
  await expect.poll(() => stored(page, 'nabla.workspace.chatOrgs')).toBeNull()                          // Chat 이 첫 그림에 쓰는 이 PC 의 조직 목록도 잊는다
  await expect(page.locator('body')).not.toContainText('Night Shift')
  expect(here.calls.log.filter((key) => key.includes('/api/connect/'))).toEqual([])
  expect(laptop.asked).toEqual([])
})

test('the place I was in waits for a first read that failed', async ({ page }) => {
  let broken = true
  const laptop = computer()
  const here = await openWith(page, [laptop], { ...OPENED, on: { 'GET /api/connect/status': () => (broken ? { status: 500, json: { detail: 'Not ready yet' } } : undefined) } })
  const reads = () => here.calls.log.filter((key) => key === 'GET /api/connect/status').length
  await expect.poll(reads).toBeGreaterThan(0)
  const first = reads()
  await expect.poll(reads, { timeout: 12_000 }).toBeGreaterThan(first)                                  // 저절로 다시 묻는다
  await expect(room(page)).toHaveCount(0)                                                               // 그동안 이 PC 의 방을 먼저 열지 않는다
  expect(await stored(page, LAST)).toBe(`own:dev_laptop/${NIGHT}`)
  broken = false
  await expect(message(page, 'l-fix')).toBeVisible({ timeout: 12_000 })
  await expect(switcher(page)).toHaveText(/^Night Shift\s*Laptop\s*$/)
})

test('a project of this computer that is asked for elsewhere in the app opens here, not on the computer I was looking at', async ({ page }) => {
  const laptop = computer('dev_laptop', 'Laptop', { projects: [project(WEB, 'web-app')], organizations: { organizations: [night([WEB])] }, rooms: { [WEB]: { threads: [thread('l-web', 'Only on the laptop')] } } })
  const rows = [project(WEB, 'web-app'), project(DOCS, 'docs', { hidden: true })]
  const here = await openWith(page, [laptop], { ...OPENED, projects: rows })
  const ask = (id) => page.evaluate((one) => window.dispatchEvent(new window.CustomEvent('nabla:open-project-room', { detail: { id: one } })), id)
  await expect(message(page, 'l-web')).toBeVisible()
  await ask(WEB)
  await expect(message(page, 't-fix')).toBeVisible()                                                    // 두 컴퓨터에서 id 가 같은 저장소다
  await expect(message(page, 'l-web')).toHaveCount(0)
  await expect(switcher(page)).toHaveText('Personal')

  await switcher(page).click()
  await places(page).nth(1).click()
  await expect(message(page, 'l-web')).toBeVisible()
  await ask(DOCS)
  await expect(page.getByTestId('toast')).toContainText('docs is hidden')
  await expect(switcher(page)).toHaveText('Personal')
  await expect(message(page, 'l-web')).toHaveCount(0)
  expect(laptop.asked.some((key) => key.includes(DOCS))).toBe(false)                                    // 저 컴퓨터에 이 PC 의 프로젝트를 묻지 않는다
  expect(here.calls.patches).toEqual([])
})

test('a computer that is off when the app starts still shows whose organization it is, and opens as soon as it is on', async ({ page }) => {
  const laptop = computer('dev_laptop', 'Laptop', { connected: true, online: false, reason: 'host_offline', down: 'offline' })
  await openWith(page, [laptop], OPENED)
  await expect(gate(page)).toHaveAttribute('data-state', 'offline')
  await expect(gate(page)).toHaveText('Laptop is offline')
  await expect(gate(page).getByRole('button')).toHaveCount(0)
  await expect(switcher(page)).toHaveText(/^Night Shift\s*Laptop\s*$/)
  Object.assign(laptop, { online: true, reason: null, down: '' })
  await look(page)
  await expect(message(page, 'l-fix')).toBeVisible({ timeout: 20_000 })
  await expect(gate(page)).toHaveCount(0)
})

test('a computer that cannot be reached is not called off', async ({ page }) => {
  await openWith(page, [computer('dev_laptop', 'Laptop', { down: 'unreachable' })], OPENED)
  await expect(gate(page)).toHaveText("Can't reach Laptop")
  await switcher(page).click()
  await expect(places(page).nth(1)).toHaveText(/^Night Shift\s*Laptop · can't reach it\s*$/)
})

test('a computer that is no longer connected is connected from the empty room, after it is approved there', async ({ page }) => {
  const laptop = computer('dev_laptop', 'Laptop', { connected: false, approve: '4821' })
  const { net } = await openWith(page, [laptop], OPENED)
  await expect(gate(page)).toHaveAttribute('data-state', 'connect')
  await expect(gate(page)).toContainText('Connect to Laptop to open Night Shift')
  expect(laptop.asked).toEqual([])                                                                     // 이어지지 않은 컴퓨터에는 묻지 않는다
  expect(net.connects).toEqual([])                                                                     // 사람이 누르기 전에는 잇지 않는다
  await gate(page).getByTestId('place-gate-connect').click()
  await expect(gate(page).getByTestId('place-gate-said')).toHaveText('Approve 4821 on Laptop, then connect again')
  laptop.approve = ''
  await gate(page).getByTestId('place-gate-connect').click()
  await expect(message(page, 'l-fix')).toBeVisible({ timeout: 20_000 })
  expect(net.connects).toEqual(['dev_laptop', 'dev_laptop'])
  expect(laptop.refused).toEqual([])
})

const teamTarget = (teamId, name) => ({ id: `squad--${teamId}`, kind: 'team', teamId, name, leadName: 'App Lead', driver: 'codex', available: true, accountVersion: 'v1', refusal: null })

test('the agents and teams of my other computer have their own faces in its room', async ({ page }) => {
  // 이 PC 에도 같은 id 의 에이전트가 있고 얼굴이 다르다
  await page.route((url) => url.pathname === '/api/registry/agent-pictures', (route) => route.fulfill({ json: { app_lead: { icon: 'review', color: 'pink', head: 'twin' } } }))
  const card = { name: 'App Lead', description: '', model: 'GPT', effort: 'high', enabled: true, inChat: true, harness_id: 'codex', status: {} }
  const hub = { agents: [{ ...card, id: 'app_lead', picture: { icon: 'compass', color: 'blue', head: 'helmet' } }], teams: [{ name: 'Nabla App', members: [{ agent: 'app_lead' }, { name: 'Claude Code', harness_id: 'claude-code' }] }] }
  const todo = { ref: 'todo_' + '1'.repeat(32), kind: 'todo', title: 'Try it on a second PC', person: null, state: 'idle', address: null, actions: ['edit'],
    todo: { revision: 'r1', team: { id: 'app', name: 'Nabla App' }, done_when: [], links: [], started: null, done: null, stopped: false } }
  const laptop = computer('dev_laptop', 'Laptop', {
    targets: [...TARGETS, teamTarget('app', 'Nabla App'), teamTarget('new', 'Made just now')],
    board: board({ todo: [todo] }),
    rooms: { [LAB]: { threads: [
      thread('l-lead', 'Fix the list', { agentId: 'app_lead', agentName: 'App Lead', driver: 'codex' }),
      thread('l-team', 'Plan the week', { agentId: 'team--app', teamId: 'app', agentName: 'Nabla App', driver: 'codex' }),
      thread('l-base', 'Sort the notes'),
    ], archived: [] } },
    more: ({ key, reply }) => (key === 'GET /api/agent-hub' ? reply(hub).then(() => true) : false),
  })
  await openWith(page, [laptop], OPENED)
  const face = (id) => message(page, id).locator('.room-message-face')
  await expect(face('l-lead').locator('.bot-face')).toHaveAttribute('data-face', 'compass blue')
  await expect(face('l-lead').locator('.agent-harness')).toHaveCount(1)
  await expect(face('l-team').locator('.team-icon .agent-face')).toHaveCount(2)
  await expect(face('l-team').locator('.bot-face')).toHaveAttribute('data-face', 'compass blue')
  await expect(face('l-base').locator('.agent-face')).toHaveCount(1)
  await expect(face('l-base').locator('.bot-face')).toHaveCount(0)
  if (process.env.NABLA_ORG_SHOTS) await page.screenshot({ path: process.env.NABLA_ORG_SHOTS + '/room-faces.png' })

  // 맡길 상대를 고를 때와 할 일에서도 같은 얼굴이다. 그 컴퓨터의 목록에 아직 없는 팀은 사람들 표지다
  await room(page).getByTestId('room-agent').click()
  const target = (name) => page.getByTestId('room-agent-item').filter({ hasText: name })
  await expect(target('Nabla App').locator('.team-seat .bot-face')).toHaveAttribute('data-face', 'compass blue')
  await expect(target('Made just now').locator('.team-seat')).toHaveAttribute('data-empty', '')
  if (process.env.NABLA_ORG_SHOTS) await page.screenshot({ path: process.env.NABLA_ORG_SHOTS + '/room-targets.png' })
  await page.keyboard.press('Escape')
  await room(page).getByTestId('room-view-tasks').click()
  await expect(taskCard(page, todo.ref).locator('.team-seat .bot-face')).toHaveAttribute('data-face', 'compass blue')
  await taskCard(page, todo.ref).getByTestId('board-card-title').click()
  await expect(page.getByRole('dialog').locator('.team-seat .bot-face')).toHaveAttribute('data-face', 'compass blue')
  if (process.env.NABLA_ORG_SHOTS) await page.screenshot({ path: process.env.NABLA_ORG_SHOTS + '/room-todo.png' })
  await expect(page.getByTestId('todo-team')).toHaveText('Nabla App')
  expect(laptop.asked.filter((key) => key === 'GET /api/agent-hub')).toHaveLength(1)
})

test('a to-do on my other computer saves, clears and starts with its own team', async ({ page }) => {
  const app = teamTarget('app', 'Nabla App')
  const hub = {
    agents: [{ id: 'app_lead', name: 'App Lead', harness_id: 'codex', picture: { icon: 'compass', color: 'blue', head: 'helmet' } }],
    teams: [{ name: app.name, members: [{ agent: 'app_lead' }] }],
  }
  const row = { ref: 'todo_' + '2'.repeat(32), kind: 'todo', title: 'Check the release notes', state: 'idle', actions: ['edit', 'start', 'finish', 'remove'],
    todo: { revision: 'r1', team: null, done_when: [], links: [], started: null, done: null, stopped: false } }
  const path = `/api/organizations/${NIGHT}/projects/${LAB}/todos/${row.ref}`
  const patches = []
  const starts = []
  let release
  const laptop = computer('dev_laptop', 'Laptop', {
    targets: [...TARGETS, teamTarget('docs', 'Docs'), app],
    board: board({ todo: [row] }),
    async more({ key, body, reply }) {
      if (key === 'GET /api/agent-hub') await reply(hub)
      else if (key === `PATCH ${path}`) {
        patches.push(body())
        if (patches.length === 3) await new Promise((resolve) => { release = resolve })
        row.todo.team = body().team === app.teamId ? { id: app.teamId, name: app.name, agent_id: app.id } : null
        row.todo.revision = 'r' + (patches.length + 1)
        await reply({ todo: { ...row.todo, id: row.ref, title: row.title } })
      } else if (key === `POST ${path}/start`) {
        starts.push(body())
        await reply({ threadId: 'started' })
      } else return false
      return true
    },
  })
  // 이 PC 에서 같은 id 의 다른 팀을 먼저 읽어 둔다.
  const local = { meta: { id: app.teamId, name: 'Office App' }, graph: { nodes: [{ id: 'lead', kind: 'agent', agent_ref: 'office' }], edges: [] } }
  await openWith(page, [laptop], { ...OPENED, on: { 'GET /api/structures': () => ({ json: [local] }) } })
  await railItem(page, 'Agent Hub').click()
  await expect(page.getByText(local.meta.name, { exact: true }).first()).toBeVisible()
  await railItem(page, 'Workspace').click()
  const open = async () => {
    await room(page).getByTestId('room-view-tasks').click()
    await taskCard(page, row.ref).getByTestId('board-card-title').click()
  }
  await open()
  const dialog = page.getByTestId('todo-dialog')
  const team = dialog.getByTestId('todo-team')
  await expect(team).toHaveText('No team')
  await team.press('ArrowDown')
  const option = dialog.getByRole('menuitemradio', { name: app.name })
  await expect(dialog.getByRole('menuitemradio')).toHaveCount(3)
  await expect(option.locator('.bot-face')).toHaveAttribute('data-face', 'compass blue')
  await page.keyboard.press('End')
  await expect(option).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(team).toHaveText(app.name)
  await expect(team.locator('.bot-face')).toHaveAttribute('data-face', 'compass blue')
  await dialog.getByRole('button', { name: 'Close' }).click()
  await expect(dialog).toHaveCount(0)
  await page.reload()
  await railItem(page, 'Workspace').click()
  await open()
  await expect(team).toHaveText(app.name)
  await team.click()
  await dialog.getByRole('menuitemradio', { name: 'No team' }).click()
  await expect(team).toHaveText('No team')
  await expect.poll(() => row.todo.team).toBeNull()
  await team.click()
  await option.click()
  await dialog.getByRole('button', { name: 'Start now' }).click()
  await expect.poll(() => !!release).toBe(true)
  expect(starts).toEqual([])
  release()
  await expect(dialog).toHaveCount(0)
  expect(patches).toEqual([{ base_revision: 'r1', team: 'app' }, { base_revision: 'r2', team: null }, { base_revision: 'r3', team: 'app' }])
  expect(starts).toEqual([{ base_revision: 'r4', agent: { id: app.id, accountVersion: app.accountVersion }, request_id: expect.any(String) }])
})

for (const width of [1440, 390]) {
  for (const result of ['teams', 'empty', '503']) {
    test(`Start now stays in place while my other computer loads teams (${result}, ${width}px)`, async ({ page }) => {
      const row = { ref: 'todo_' + '1'.repeat(32), kind: 'todo', title: 'Check the release notes', state: 'idle', actions: ['edit', 'start', 'finish', 'remove'],
        todo: { revision: 'r1', team: null, done_when: [], links: [], started: null, done: null, stopped: false } }
      const gate = Promise.withResolvers()
      const laptop = computer('dev_laptop', 'Laptop', {
        board: board({ todo: [row] }),
        targets: result === 'teams' ? [...TARGETS, teamTarget('app', 'Nabla App')] : TARGETS,
        targetsStatus: result === '503' ? 503 : 200,
        async more({ key }) {
          if (key === 'GET /api/engine/targets') await gate.promise
          return false
        },
      })
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 })
      await openWith(page, [laptop], { ...OPENED, theme: result === 'teams' ? 'light' : 'dark' })
      if (width === 390) await rows(page).first().click()
      await room(page).getByTestId('room-view-tasks').click()
      await taskCard(page, row.ref).getByTestId('board-card-title').click()
      const dialog = page.getByTestId('todo-dialog')
      const start = dialog.getByRole('button', { name: 'Start now' })
      await expect(start).toBeVisible()
      const before = await start.boundingBox()
      const heights = await dialog.locator('.skeleton').evaluateAll((els) => els.map((el) => el.getBoundingClientRect().height))
      gate.resolve()
      await expect(dialog.getByText('No team', { exact: true })).toBeVisible()
      await expect(dialog.getByTestId('todo-team')).toHaveCount(result === 'teams' ? 1 : 0)
      expect(Math.abs((await start.boundingBox()).y - before.y)).toBeLessThan(1)
      expect(heights).toEqual([32])
    })
  }
}

for (const targetsStatus of [200, 503]) {
  test(`a to-do on my other computer keeps its team read-only when the team list is ${targetsStatus === 200 ? 'empty' : 'unavailable'}`, async ({ page }) => {
    const rows = [null, { id: 'app', name: 'Nabla App' }].map((team, i) => ({
      ref: 'todo_' + String(i + 1).repeat(32), kind: 'todo', title: 'Release ' + i, state: 'idle', actions: ['edit'],
      todo: { revision: 'r1', team, done_when: [], links: [], started: null, done: null, stopped: false },
    }))
    // 입력칸이 읽은 목록이 낡았다. 시작할 수 없는 할 일도 다시 읽고, 실패하면 지난 팀을 고르게 하지 않는다.
    const laptop = computer('dev_laptop', 'Laptop', { targets: [...TARGETS, teamTarget('app', 'Old name')], board: board({ todo: rows }) })
    await page.clock.install()
    await openWith(page, [laptop], OPENED)
    await room(page).getByTestId('room-agent').click()
    await expect(page.getByTestId('room-agent-item').filter({ hasText: 'Old name' })).toBeVisible()
    await page.keyboard.press('Escape')
    await room(page).getByTestId('room-view-tasks').click()
    Object.assign(laptop, { targets: TARGETS, targetsStatus })
    await page.clock.fastForward(61_000)
    const reads = laptop.calls.targets
    const dialog = page.getByTestId('todo-dialog')
    for (const row of rows) {
      await taskCard(page, row.ref).getByTestId('board-card-title').click()
      await expect(dialog.getByLabel('Title')).toBeEditable()
      await expect.poll(() => laptop.calls.targets).toBeGreaterThan(reads)
      await expect(dialog.getByTestId('todo-team')).toHaveCount(0)
      if (row.todo.team) await expect(dialog).toContainText(row.todo.team.name)
      else await expect(dialog.getByText('No team', { exact: true })).toBeVisible()
      await dialog.getByRole('button', { name: 'Close' }).click()
    }
  })
}

test('someone without an organization here opens the ones on another computer from the foot of the list', async ({ page }) => {
  const laptop = computer('dev_laptop', 'Laptop', { connected: false, approve: '4821' })
  await openWith(page, [laptop])
  await expect(switcher(page)).toHaveCount(0)
  await expect(elsewhere(page)).toHaveText(['Organizations on Laptop…'])
  await elsewhere(page).click()
  await expect(dialog(page).getByRole('heading')).toHaveText('Organizations on Laptop')
  await expect(dialog(page).getByTestId('computer-dialog-line')).toHaveText('Connect to Laptop to open them here')
  await dialog(page).getByTestId('computer-dialog-connect').click()
  await expect(dialog(page).getByTestId('computer-dialog-line')).toHaveText('Approve 4821 on Laptop, then connect again')
  laptop.approve = ''
  await dialog(page).getByTestId('computer-dialog-connect').click()
  await expect(dialog(page)).toHaveCount(0)
  await expect(switcher(page)).toHaveText(/^Night Shift\s*Laptop\s*$/)
  await expect(message(page, 'l-fix')).toBeVisible()
  await expect(elsewhere(page)).toHaveCount(0)
})

test('a connected computer without an organization adds nothing, and connecting to one says there is none', async ({ page }) => {
  const none = { organizations: { organizations: [] } }
  const studio = computer('dev_studio', 'Studio', { connected: false, ...none })
  await openWith(page, [computer('dev_laptop', 'Laptop', none), studio])
  await expect(elsewhere(page)).toHaveText(['Organizations on Studio…'])
  await elsewhere(page).click()
  await dialog(page).getByTestId('computer-dialog-connect').click()
  await expect(dialog(page).getByTestId('computer-dialog-line')).toHaveText('No organizations on Studio yet')
  await expect(elsewhere(page)).toHaveCount(0)
  await expect(switcher(page)).toHaveCount(0)
})

test('a computer with rooms but no organization Chat has no Now or Activity tabs', async ({ page }) => {
  const laptop = computer('dev_laptop', 'Laptop', { on: {
    'GET /api/organizations/chat': () => ({ status: 403, json: { detail: 'Do this on that computer' } }),
  } })
  await openWith(page, [laptop], OPENED)
  await expect(message(page, 'l-fix')).toBeVisible()
  await expect(page.getByTestId('workspace-view-now')).toHaveCount(0)
  await expect(page.getByTestId('workspace-view-activity')).toHaveCount(0)
  expect(laptop.refused).toEqual([])
})

test('an older Nabla on that computer is one line that says what to do', async ({ page }) => {
  const laptop = computer('dev_laptop', 'Laptop', { down: 'old' })
  await openWith(page, [laptop])
  await elsewhere(page).click()
  await expect(dialog(page).getByTestId('computer-dialog-line')).toHaveText('Update Nabla on Laptop to open them here')
  await expect(dialog(page).getByTestId('computer-dialog-connect')).toHaveCount(0)
  await dialog(page).getByRole('button', { name: 'Close', exact: true }).last().click()
  await expect(dialog(page)).toHaveCount(0)
})

test('an organization that was deleted there leaves the list, and the app goes back to this computer and says so', async ({ page }) => {
  const laptop = computer()
  await openWith(page, [laptop], OPENED)
  await expect(message(page, 'l-fix')).toBeVisible()
  laptop.organizations.organizations = []
  await look(page)
  await expect(page.getByTestId('toast')).toContainText('Night Shift is no longer available', { timeout: 20_000 })
  await expect(roomRow(page, 'web-app')).toBeVisible()
  await expect(switcher(page)).toHaveCount(0)
  await expect.poll(() => stored(page, STORE)).toBeNull()
})

test('a computer that took back its approval keeps no names here', async ({ page }) => {
  const laptop = computer('dev_laptop', 'Laptop', { down: 'cut' })
  await openWith(page, [laptop], OPENED)
  await expect(roomRow(page, 'web-app')).toBeVisible()
  await expect(elsewhere(page)).toHaveText(['Organizations on Laptop…'])
  await expect.poll(() => stored(page, STORE)).toBeNull()
  await expect(page.locator('body')).not.toContainText('Night Shift is')
})

test('one computer, or no Nabla sign-in, shows and asks nothing new', async ({ page }) => {
  const laptop = computer()
  const here = await openWith(page, [laptop], OPENED, { signedIn: false })
  await expect(roomRow(page, 'web-app')).toBeVisible()
  await expect(switcher(page)).toHaveCount(0)
  await expect(elsewhere(page)).toHaveCount(0)
  await expect.poll(() => stored(page, STORE)).toBeNull()                                              // 앞서 안 이름도 로그아웃하면 지운다
  await expect(page.locator('body')).not.toContainText('Laptop')
  expect(laptop.asked).toEqual([])
  expect(here.calls.log).not.toContain('GET /api/connect/devices')
})

test('another Nabla account sees none of the names the last one left', async ({ page }) => {
  const studio = computer('dev_studio', 'Studio', { connected: false })
  await openWith(page, [studio], { storage: remembered('dev_studio', { id: NIGHT, name: 'Secret plan' }, 'user_before') })
  await expect(elsewhere(page)).toHaveText(['Organizations on Studio…'])
  await expect(page.locator('body')).not.toContainText('Secret plan')
  await expect.poll(() => stored(page, STORE)).toBeNull()
})

const LONG = night([LAB], { name: 'The Very Long Night Shift Organization Name', workspace: { id: 'ws_long', name: 'The Very Long Night Shift Organization Name' } })
const longNames = (over = {}) => computer('dev_laptop', "Pat's sixteen inch travel laptop", { organizations: { organizations: [LONG] }, ...over })
const LONG_OPENED = { storage: remembered('dev_laptop', { id: NIGHT, name: LONG.name }) }

test('long names give way to each other inside the list, and what state that computer is in is never cut off', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  const laptop = longNames()
  await openWith(page, [laptop], LONG_OPENED)
  await expect(message(page, 'l-fix')).toBeVisible()
  const seen = async (name) => expect((await name.boundingBox()).width).toBeGreaterThan(40)
  const list = await page.getByTestId('workspace-nav').boundingBox()
  const box = await switcher(page).boundingBox()
  expect(box.x + box.width).toBeLessThanOrEqual(list.x + list.width)
  await seen(switcher(page).locator('span').first())
  await seen(page.getByTestId('workspace-switcher-computer'))
  Object.assign(laptop, { down: 'unreachable' })
  laptop.change(LAB)
  await expect(line(page)).toHaveText("Can't reach Pat's sixteen inch travel laptop")
  await look(page)
  await switcher(page).click()
  const item = places(page).nth(1)
  await expect(item).toContainText("· can't reach it")
  expect(await spills(item)).toBe(false)
  expect(await spills(item.getByTestId('workspace-place-computer'))).toBe(false)
  await seen(item.locator('span.truncate').first())
  await seen(item.getByTestId('workspace-place-computer').locator('span').first())
})

test('on a narrow window the name and the computer fit the list, the room opens over it, and the list itself says when that computer is off', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 })
  const laptop = longNames()
  await openWith(page, [laptop], LONG_OPENED)
  await expect(rows(page)).toHaveText(['lab-notes'])
  const wide = () => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
  expect(await wide()).toBeLessThanOrEqual(0)
  const box = await switcher(page).boundingBox()
  expect(box.x + box.width).toBeLessThanOrEqual(390)
  await switcher(page).click()
  await expect(places(page).nth(1)).toBeVisible()
  expect(await wide()).toBeLessThanOrEqual(0)
  await page.keyboard.press('Escape')
  await rows(page).first().click()
  await expect(message(page, 'l-fix')).toBeVisible()
  expect(await wide()).toBeLessThanOrEqual(0)
  await room(page).getByTestId('room-back').click()
  await expect(running(page)).toBeVisible()
  Object.assign(laptop, { down: 'offline', online: false, reason: 'host_offline' })
  await look(page)
  await expect(page.getByTestId('workspace-lost')).toHaveText("Pat's sixteen inch travel laptop is offline")
  await expect(rows(page)).toHaveText(['lab-notes'])
  await expect(running(page)).toHaveCount(0)
})

const hostTrigger = (page) => page.getByTestId('workspace-host-selector-trigger')
const hostPopover = (page) => page.getByTestId('workspace-host-selector-popover')
const hostOption = (page, id) => page.getByTestId(`workspace-host-selector-option-${id}`).getByRole('option')
const hostNotice = (page) => page.getByTestId('workspace-host-selector-notice')

for (const theme of ['light', 'dark']) {
  test(`picking another computer in Workspace opens its organization here instead of Chat (${theme})`, async ({ page }) => {
    const betaId = `org_${'c'.repeat(32)}`
    const betaProj = 'e'.repeat(16)
    const beta = night([betaProj], { id: betaId, name: 'Beta Ops', workspace: { id: `ws_${'c'.repeat(32)}`, name: 'Beta Ops' } })
    const laptop = computer('dev_laptop', 'Laptop', {
      projects: [project(LAB, 'lab-notes'), project(betaProj, 'ops-runbook')],
      organizations: { organizations: [night([LAB]), beta] },
      rooms: {
        [LAB]: { threads: [thread('l-fix', 'Fix the release script', { status: 'running', lastActivityAt: ago(0) })] },
        [betaProj]: { threads: [thread('b-fix', 'Rotate deploy keys', { lastActivityAt: ago(2) })] },
      },
    })
    await stubEngineChat(page)
    await openWith(page, [laptop], withAcme({ theme, storage: { [LAST]: ORG, 'nabla.connect.selectedHostId': 'dev_laptop' } }))
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await expect(switcher(page)).toHaveText('Acme')
    await expect(hostTrigger(page)).toHaveText('Office PC')

    // 고르개에서 다른 컴퓨터를 고르면 Chat 으로 튀지 않고 그 컴퓨터의 organization 이 열린다
    await hostTrigger(page).click()
    await expect(hostPopover(page)).toContainText('Computer')
    await expect(page.getByTestId('workspace-host-selector-pin-dev_laptop')).toHaveCount(0)
    await hostOption(page, 'dev_laptop').click()
    await expect(railItem(page, 'Workspace')).toHaveAttribute('aria-current', 'page')
    await expect(railItem(page, 'Chat')).not.toHaveAttribute('aria-current', 'page')
    await expect(hostTrigger(page)).toHaveText('Laptop')
    await expect(hostTrigger(page)).toBeFocused()
    await expect(switcher(page)).toHaveText(/^Night Shift\s*Laptop\s*$/)
    await expect(room(page)).toHaveAttribute('data-computer', 'dev_laptop')
    await expect(message(page, 'l-fix')).toBeVisible()
    expect(await runtimeCalls(page, 'openEnvironment')).toEqual([])

    if (process.env.NABLA_WORKSPACE_COMPUTER_SHOTS) {
      await hostTrigger(page).click()
      await expect(hostPopover(page)).toBeVisible()
      await page.screenshot({ path: `${process.env.NABLA_WORKSPACE_COMPUTER_SHOTS}/workspace-other-computer-${theme}.png`, animations: 'disabled' })
      await page.keyboard.press('Escape')
    }

    // 그 컴퓨터에서 둘째 조직을 본 뒤 이 컴퓨터로 돌아오면 이 컴퓨터의 마지막 자리(Acme)로 간다
    await switcher(page).click()
    await places(page).filter({ hasText: 'Beta Ops' }).click()
    await expect(switcher(page)).toHaveText(/^Beta Ops\s*Laptop\s*$/)
    await expect(message(page, 'b-fix')).toBeVisible()

    await hostTrigger(page).click()
    await hostOption(page, 'dev_here').click()
    await expect(railItem(page, 'Workspace')).toHaveAttribute('aria-current', 'page')
    await expect(hostTrigger(page)).toHaveText('Office PC')
    await expect(switcher(page)).toHaveText('Acme')
    await expect(message(page, 't-fix')).toBeVisible()

    // 다시 그 컴퓨터를 고르면 마지막에 본 조직(Beta Ops)으로 바로 돌아간다
    await hostTrigger(page).click()
    await hostOption(page, 'dev_laptop').click()
    await expect(switcher(page)).toHaveText(/^Beta Ops\s*Laptop\s*$/)
    await expect(message(page, 'b-fix')).toBeVisible()
    expect(await runtimeCalls(page, 'openEnvironment')).toEqual([])
  })
}

test('picking this computer with no prior local place returns to Personal', async ({ page }) => {
  const laptop = computer('dev_laptop', 'Laptop')
  await openWith(page, [laptop], withAcme(OPENED))
  await expect(switcher(page)).toHaveText(/^Night Shift\s*Laptop\s*$/)
  await expect(hostTrigger(page)).toHaveText('Laptop')
  await hostTrigger(page).click()
  await hostOption(page, 'dev_here').click()
  await expect(hostTrigger(page)).toHaveText('Office PC')
  await expect(switcher(page)).toHaveText('Personal')
  await expect(roomRow(page, 'docs')).toBeVisible()
})

test('picking an unconnected computer opens the Connect dialog without connecting or approving on its own', async ({ page }) => {
  const laptop = computer('dev_laptop', 'Laptop', { connected: false, online: true, approve: '4821' })
  await stubEngineChat(page)
  const { net } = await openWith(page, [laptop])
  await expect(hostTrigger(page)).toHaveText('Office PC')

  await hostTrigger(page).click()
  await hostOption(page, 'dev_laptop').click()
  await expect(railItem(page, 'Workspace')).toHaveAttribute('aria-current', 'page')
  await expect(dialog(page).getByRole('heading')).toHaveText('Organizations on Laptop')
  await expect(dialog(page).getByTestId('computer-dialog-line')).toHaveText('Connect to Laptop to open them here')
  await expect(dialog(page).getByTestId('computer-dialog-connect')).toBeVisible()
  expect(net.connects).toEqual([])
  expect(net.resumes).toEqual([])
  expect(laptop.asked).toEqual([])
  expect(await runtimeCalls(page, 'openEnvironment')).toEqual([])

  // 사람이 직접 Connect 를 눌러야만 연결이 시작된다
  await dialog(page).getByTestId('computer-dialog-connect').click()
  await expect(dialog(page).getByTestId('computer-dialog-line')).toHaveText('Approve 4821 on Laptop, then connect again')
  expect(net.connects).toEqual(['dev_laptop'])
  laptop.approve = ''
  await dialog(page).getByTestId('computer-dialog-connect').click()
  await expect(dialog(page)).toHaveCount(0)
  await expect(hostTrigger(page)).toHaveText('Laptop')
  await expect(switcher(page)).toHaveText(/^Night Shift\s*Laptop\s*$/)
  await expect(message(page, 'l-fix')).toBeVisible()
})

test('picking an offline computer, one without organizations, or an older Nabla stays in Workspace and says why', async ({ page }) => {
  const offline = computer('dev_dark', 'Home PC', { connected: false, online: false, reason: 'host_offline', down: 'offline' })
  const empty = computer('dev_empty', 'Studio', { connected: true, online: true, organizations: { organizations: [] } })
  const older = computer('dev_old', 'Old PC', { connected: true, online: true, down: 'old' })
  await stubEngineChat(page)
  const { net } = await openWith(page, [offline, empty, older])
  await expect(hostTrigger(page)).toHaveText('Office PC')

  // 꺼진 컴퓨터는 그 자리에 머물고 지금 있는 문구를 보인다
  await hostTrigger(page).click()
  await hostOption(page, 'dev_dark').click()
  await expect(hostNotice(page)).toHaveText('Home PC is offline.')
  await expect(hostPopover(page)).toBeVisible()
  await expect(hostTrigger(page)).toHaveText('Office PC')
  await expect(railItem(page, 'Workspace')).toHaveAttribute('aria-current', 'page')

  // 연결됐지만 organization 이 없는 컴퓨터
  await hostOption(page, 'dev_empty').click()
  await expect(hostNotice(page)).toHaveText('No organizations on Studio yet')
  await expect(hostPopover(page)).toBeVisible()
  await expect(hostTrigger(page)).toHaveText('Office PC')
  await expect(railItem(page, 'Workspace')).toHaveAttribute('aria-current', 'page')

  // 옛 판 Nabla 는 업데이트 안내 창을 연다
  await hostOption(page, 'dev_old').click()
  await expect(dialog(page).getByTestId('computer-dialog-line')).toHaveText('Update Nabla on Old PC to open them here')
  await expect(dialog(page).getByTestId('computer-dialog-connect')).toHaveCount(0)
  await dialog(page).getByRole('button', { name: 'Close', exact: true }).last().click()
  await expect(dialog(page)).toHaveCount(0)

  expect(net.connects).toEqual([])
  expect(await runtimeCalls(page, 'openEnvironment')).toEqual([])
})

test('a joined organization of someone else hides the computer selector', async ({ page }) => {
  const laptop = computer('dev_laptop', 'Laptop')
  const joinedOrg = `org_${'f'.repeat(32)}`
  const joinedId = 'jn_1'
  await openWith(page, [laptop], {
    more: async ({ key, pathname, reply }) => {
      if (key === 'GET /api/joined') { await reply({ places: [{ id: joinedId, name: "Jin's team", organization_id: joinedOrg, inviter: 'Jin Park', role: 'editor', state: 'ok' }] }); return true }
      if (pathname === `/api/joined/${joinedId}/api/organizations/${joinedOrg}/projects`) { await reply({ projects: [{ project_id: WEB, name: 'web-app', default_branch: null }] }); return true }
      return false
    },
  })
  await expect(hostTrigger(page)).toHaveText('Office PC')
  await switcher(page).click()
  await places(page).filter({ hasText: "Jin's team" }).click()
  await expect(page.getByTestId('workspace-host-selector')).toHaveCount(0)
})
