// Workspace 의 방(D766) - 프로젝트 하나가 방 하나다. 여기서 재는 것은 주인의 방이다: 흐름의 차례와 상태 · 세션 칸과 답장 · 새 세션 · 멈추기 · 보관과 되돌리기 · 붙잡은 차례 ·
// 안 본 일 · 다시 보내기의 열쇠 · 활동 칸 · 엔진이 없는 때 · 좁은 창. 목록과 설정은 workspace.spec.js, 공유 세션과 멤버의 방은 workspace-room-shared.spec.js 다.
//
// 서버는 없다 - `roomFixture.js` 의 가짜 서버가 `/api/*` 를 모두 지어낸다. 방의 읽기는 서버처럼 바뀔 때까지 기다리므로 `state.change()` 가 그 바뀜이다.
// 서버 쪽 판정(폴더 글자 · 커서 · 멈춘 뒤 보관)은 tests/surface/test_project_room.py 와 test_project_sessions_api.py 가 잰다.
import { test, expect } from './nablaTest.js'
import { railItem } from './frame.js'
import { API, DOCS, HOME, TARGETS, WEB, ago, message, openRoom, openWorkspace, roomRow, thread } from './roomFixture.js'

const order = (view) => view.getByTestId('room-message').evaluateAll((els) => els.map((el) => el.dataset.sessionId))
const titleOf = (page, id) => message(page, id).locator('[data-room-title]')
const FLOW = ['t-ping', 't-hero', 't-deps', 't-tests', 't-review', 't-fix']          // 늦은 것이 아래다
const KEY = expect.stringMatching(/^ws-/)

/** ⋯ 에서 옆 칸을 연다 */
async function openPanel(view, id) {
  await view.getByTestId('project-more').click()
  await view.page().getByTestId(`project-open-${id}`).click()
  const panel = view.getByTestId(`${id}-panel`)
  await expect(panel).toBeVisible()
  return panel
}
/** 메시지에 포인터를 올려 그 동작을 누른다 */
async function act(page, id, name) {
  await message(page, id).hover()
  await message(page, id).getByTestId(`room-message-${name}`).click()
}

// ── 흐름 ────────────────────────────────────────────────────────────────────────

test('a room reads from old to new: who works, on what, the last reply, and a state only when it matters', async ({ page }) => {
  const { view } = await openRoom(page)
  await expect(view.getByTestId('room-message')).toHaveCount(6)
  expect(await order(view)).toEqual(FLOW)
  await expect(message(page, 't-fix')).toContainText('Claude')
  await expect(titleOf(page, 't-fix')).toHaveText('Fix login redirect')
  await expect(message(page, 't-fix').getByTestId('room-reply')).toHaveText('I read the redirect handler. The bug is in the return URL check.')
  await expect(message(page, 't-fix').getByTestId('room-state')).toHaveText('Working')
  await expect(message(page, 't-review').getByTestId('room-state')).toHaveText('Waiting for you')
  await expect(message(page, 't-review').getByTestId('room-answer')).toHaveText('Answer in Chat')
  await expect(message(page, 't-deps').getByTestId('room-state')).toHaveText('Failed')
  await expect(message(page, 't-ping').getByTestId('room-state')).toHaveText('Stopped')
  await expect(message(page, 't-tests').getByTestId('room-state')).toHaveCount(0)                     // 끝난 세션은 상태를 말하지 않는다
  await expect(view.locator('.status-dot')).toHaveCount(0)                                            // 상태는 시각 앞의 낱말이다(D786) - 점이 없다
  const look = (id) => message(page, id).getByTestId('room-state').getAttribute('data-look')
  expect([await look('t-fix'), await look('t-review'), await look('t-deps'), await look('t-ping')]).toEqual(['live', 'attention', 'err', null])
  await expect(message(page, 't-tests')).toContainText('web-app-vitest')
  await expect(message(page, 't-tests').getByTestId('room-reply')).toHaveText('All 42 tests pass on Vitest. • Moved the setup file • Replaced jest.fn with vi.fn • Deleted the old config')
  await expect(view.getByTestId('room-day').last()).toHaveText('Today')

  await expect(view.getByTestId('room-topic')).toHaveText('The customer web app. Ships every Tuesday.')
  await expect(view.getByTestId('room-faces')).toHaveCount(0)                                        // 한 사람 설치의 방에는 사람 얼굴이 없다
  expect(await view.innerText()).not.toMatch(/t-fix|[A-Z]:\\|aaaaaaaa|eeeeeeee/)                       // id 와 경로는 화면에 서지 않는다
})

// 엔진은 팀의 세션을 `team--<팀>` 으로 부르고 worktree 의 폴더를 기계의 이름으로 짓는다 - 방에는 저장한 팀의 이름과 얼굴(D739), 사람이 지은 가지의 이름만 선다
test('a saved team stands under its own name with its agents\' faces, and a worktree under the name of its branch', async ({ page }) => {
  const mark = 'daa96c85ad0b8a32'
  const team = { agentId: 'team--shop_check', instanceId: 'nabla-team--shop_check', agentName: 'Shop Check', teamId: 'shop_check' }
  const agent = (id, name) => ({ id, name, harness_id: 'claude', runtime: 'cli' })
  const node = (id, agent_ref) => ({ id, agent_ref, role: { title: id } })
  const { view } = await openRoom(page, 'docs', {
    roster: [agent('shop_lead', 'Shop Lead'), agent('shop_reader', 'Shop Reader')],
    rooms: { [DOCS]: { threads: [
      thread('t-team', 'Check the help pages', { ...team, lastActivityAt: ago(5), worktree: `nabla-engine-7cd53ef7-${mark}` }),
      thread('t-branch', 'Shorten the intro', { lastActivityAt: ago(9), worktree: `docs-shorter-intro-${mark}-2` }),
    ] } },
    on: { 'GET /api/structures': () => ({ json: [{ meta: { id: 'shop_check', name: 'Shop Check' }, source: 'user', graph: { nodes: [node('lead', 'shop_lead'), node('reader', 'shop_reader')], edges: [] } }] }) },
  })
  const row = message(page, 't-team')
  await expect(row.locator('.room-message-name')).toHaveText('Shop Check')
  await expect(row.locator('.room-message-face .team-icon .team-seat')).toHaveCount(2)
  await expect(row.getByTestId('room-message-worktree')).toHaveText('Worktree')
  await expect(row.getByTestId('room-message-worktree')).toHaveAttribute('title', `Worktree nabla-engine-7cd53ef7-${mark}`)
  await expect(message(page, 't-branch').getByTestId('room-message-worktree')).toHaveText('docs-shorter-intro')

  await titleOf(page, 't-team').click()
  const panel = view.getByTestId('session-panel')
  await expect(panel).toContainText('Shop Check')
  await expect(panel.locator('.room-panel-who .team-icon .team-seat')).toHaveCount(2)
  await expect(panel.getByTestId('session-panel-worktree')).toHaveText('Worktree')
  await expect(view).not.toContainText(mark)
})

test('a lead replaces a repeated title without losing the keyboard or click target', async ({ page }) => {
  const team = { agentId: 'team--app', teamId: 'app', agentName: 'Nabla App', lead: { id: 'app_lead', name: 'Nabla App Lead' } }
  const { view } = await openRoom(page, 'docs', {
    roster: [{ ...team.lead, harness_id: 'codex', runtime: 'cli' }],
    on: { 'GET /api/registry/agent-pictures': () => ({ json: { app_lead: { icon: 'review', color: 'blue' } } }) },
    rooms: { [DOCS]: { threads: [
      thread('lead', '  nabla APP ', { ...team, lastActivityAt: ago(3) }),
      thread('other', 'Check links', { ...team, lead: { id: 'claude', name: 'Claude Code' }, lastActivityAt: ago(2) }),
      thread('plain', 'Claude', { lastActivityAt: ago(1) }),
    ] } },
  })
  const lead = message(page, 'lead')
  const button = titleOf(page, 'lead')
  await expect(button).toHaveAccessibleName('Nabla App Lead')
  await expect(lead.locator('.room-message-face [data-face]')).toHaveAttribute('data-face', 'review blue')
  await expect(lead.locator('.room-message-title, .room-message-meta')).toHaveCount(0)
  await expect(message(page, 'other').locator('.room-message-name')).toHaveText('Claude Code')
  await expect(message(page, 'other').locator('.room-message-meta')).toHaveText('Nabla App')
  await expect(titleOf(page, 'other')).toHaveText('Check links')
  await titleOf(page, 'other').focus()
  await page.keyboard.press('ArrowUp')
  await expect(button).toBeFocused()
  await page.keyboard.press('Enter')
  const panel = view.getByTestId('session-panel')
  await expect(panel).toHaveAttribute('data-session-id', 'lead')
  await expect(panel.getByRole('heading')).toHaveText('Nabla App Lead')
  const [name, close] = await Promise.all([panel.getByRole('heading').locator('.room-panel-who'), panel.getByTestId('session-panel-close')].map((part) => part.boundingBox()))
  expect(Math.abs(name.y + name.height / 2 - close.y - close.height / 2)).toBeLessThanOrEqual(1)      // 이름과 Close 가 한 줄에 선다
  await expect(panel.locator('.room-panel-sub')).not.toContainText('Nabla App')
  await page.keyboard.press('ArrowDown')
  await expect(titleOf(page, 'other')).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(panel.getByRole('heading')).toHaveText('Check links')
  await expect(panel.locator('.room-panel-who')).toHaveText('Claude Code')
  await expect(panel.locator('.room-panel-sub')).toContainText('Nabla App')
  await message(page, 'plain').getByRole('button', { name: 'Claude', exact: true }).click()
  await expect(panel).toHaveAttribute('data-session-id', 'plain')
  await expect(panel.locator('.room-panel-sub')).not.toContainText('Claude')
})

// 연결 하나를 여러 봇이 나눠 쓴다(D593) - 봇이 말한 이름과 그림이 먼저이고 없으면 그 연결의 이름과 기본 얼굴이다. 이름에 꼬리표를 달지 않는다(D596)
test('a chat a bot opened stands under the bot\'s own name and face, and opens in its own window', async ({ page }) => {
  const picture = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=='
  const operator = (caller) => ({ kind: 'connection', id: 'grok-1', name: 'Grok Bot', service: 'grok', ...(caller ? { caller } : {}) })
  const chat = (id, title, minutes, caller) => ({ id, title, agent: 'codex', workspace: `${HOME}\\docs`, updated_at: ago(minutes), agent_service: 'grok-bot', operator: operator(caller) })
  const { state, view } = await openRoom(page, 'docs', {
    roster: [{ id: 'codex', name: 'Codex', harness_id: 'codex', runtime: 'cli' }],
    chats: [chat('c-plan', 'Weekly plan', 5, { id: 'pm', name: 'Release PM', avatar: 'sha-1', avatar_url: picture }), chat('c-check', 'Folder check', 9)],
    chatDocs: { 'c-plan': { ...chat('c-plan', 'Weekly plan', 5), messages: [{ role: 'user', id: 'm1', author: 'conn:grok-1', text: 'Draft the plan', timestamp: ago(6) }], queue: [], operated: { status: 'idle', agent_name: 'Codex' } } },
  })
  await expect(view.getByTestId('room-message')).toHaveCount(2)
  const plan = message(page, 'c-plan')
  await expect(plan).toHaveAttribute('data-source', 'bot')
  await expect(plan.locator('[data-bot-face="caller"] img')).toHaveAttribute('src', picture)
  await expect(plan.getByText('Release PM', { exact: true })).toHaveAttribute('title', 'Release PM, through your Grok Bot connection')
  await expect(plan.getByTestId('room-message-agent')).toHaveText('Codex')
  const check = message(page, 'c-check')
  await expect(check.locator('[data-bot-face="service"] [data-logo="grok-bot-avatar"]')).toHaveCount(1)      // 다른 봇의 그림을 빌리지 않는다
  await expect(check.getByText('Grok Bot', { exact: true })).toBeVisible()
  await expect(view).not.toContainText('MCP')

  await plan.click()
  const dialog = page.getByTestId('bot-chat-dialog')
  await expect(dialog.getByTestId('operated-message')).toContainText('Draft the plan')
  await dialog.getByTestId('operated-dialog-close').click()
  await expect(dialog).toHaveCount(0)
  expect(state.calls.replies).toEqual([])
})

test('the room hears a change at once and asks nothing while nothing happens', async ({ page }) => {
  const { state, view } = await openRoom(page)
  await expect(view.getByTestId('room-message')).toHaveCount(6)
  await expect.poll(() => state.calls.rooms.filter((r) => r.after && r.wait > 0).length).toBe(1)      // 커서를 들고 기다린다
  const asked = state.calls.rooms.length
  await page.waitForTimeout(1500)
  expect(state.calls.rooms).toHaveLength(asked)
  expect(state.calls.log.filter((line) => line === `GET /api/projects/${WEB}/sessions`)).toEqual([])  // 옛 표의 5초 읽기는 없다

  Object.assign(state.thread('t-fix'), { status: 'completed', reply: { text: 'Fixed. All tests pass.', at: ago(0) } })
  state.change()
  await expect(message(page, 't-fix').getByTestId('room-reply')).toHaveText('Fixed. All tests pass.')
  await expect(message(page, 't-fix').getByTestId('room-state')).toHaveCount(0)
})

test('the order holds while the pointer is in the channel, new messages still arrive at the bottom, and leaving settles it', async ({ page }) => {
  const { state, view } = await openRoom(page)
  await message(page, 't-review').hover()
  Object.assign(state.thread('t-hero'), { status: 'running', lastActivityAt: ago(-1) })
  Object.assign(state.thread('t-review'), { status: 'completed', pendingRequest: false })
  state.rooms[WEB].threads.push(thread('t-late', 'Write the changelog', { status: 'running', lastActivityAt: ago(0) }))
  state.rooms[WEB].threads = state.rooms[WEB].threads.filter((t) => t.threadId !== 't-deps')
  state.change()
  await expect(message(page, 't-review')).toHaveAttribute('data-state', 'done')                       // 내용은 바로 바뀐다
  expect(await order(view)).toEqual([...FLOW, 't-late'])
  await expect(message(page, 't-deps')).toHaveAttribute('data-gone', 'true')                          // 사라진 것은 자리를 지키되 누를 수 없다
  await expect(titleOf(page, 't-deps')).toBeDisabled()
  await expect(message(page, 't-deps').getByRole('button')).toHaveCount(1)

  await page.mouse.move(1, 1)
  await expect.poll(() => order(view)).toEqual(['t-ping', 't-tests', 't-review', 't-fix', 't-late', 't-hero'])
})

test('typing in the composer lets the order go even while the pointer rests on the channel', async ({ page }) => {
  const { state, view } = await openRoom(page)
  await message(page, 't-review').hover()
  Object.assign(state.thread('t-hero'), { status: 'running', lastActivityAt: ago(-1) })
  state.change()
  await expect(message(page, 't-hero')).toHaveAttribute('data-state', 'working')
  expect(await order(view)).toEqual(FLOW)
  await view.getByTestId('room-composer-input').press('a')
  await expect.poll(async () => (await order(view)).at(-1)).toBe('t-hero')
})

test('the order holds while the keyboard or a menu is in the channel', async ({ page }) => {
  const { state, view } = await openRoom(page)
  await view.getByTestId('room-composer-input').press('Shift+Tab')                                    // 흐름의 마지막 단추로 간다
  await expect.poll(() => view.getByTestId('room-list').evaluate((el) => el.contains(document.activeElement))).toBe(true)
  Object.assign(state.thread('t-hero'), { status: 'running', lastActivityAt: ago(-1) })
  state.change()
  await expect(message(page, 't-hero')).toHaveAttribute('data-state', 'working')
  expect(await order(view)).toEqual(FLOW)
  await titleOf(page, 't-tests').focus()
  await page.keyboard.press('Shift+F10')                                                              // 오른쪽 누름과 같은 메뉴다
  await expect(page.getByRole('menuitem')).toHaveText(['Reply', 'Open in Chat', 'Archive'])
  Object.assign(state.thread('t-ping'), { status: 'running', lastActivityAt: ago(-2) })
  state.change()
  await expect(message(page, 't-ping')).toHaveAttribute('data-state', 'working')
  expect(await order(view)).toEqual(FLOW)
  await page.keyboard.press('Escape')
  await expect(titleOf(page, 't-tests')).toBeFocused()
  await view.getByTestId('room-composer-input').focus()
  await expect.poll(async () => (await order(view)).slice(-2)).toEqual(['t-hero', 't-ping'])
})

test('reading older messages is not interrupted, and Jump to latest goes back down', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 560 })
  const { state, view } = await openRoom(page)
  const scroller = view.getByTestId('room-scroll')
  const below = () => scroller.evaluate((el) => Math.round(el.scrollHeight - el.scrollTop - el.clientHeight))
  await expect.poll(below).toBeLessThanOrEqual(1)                                                     // 들어오면 맨 아래다
  await expect(view.getByTestId('room-jump')).toHaveCount(0)
  await scroller.evaluate((el) => { el.scrollTop = 0 })
  await expect(view.getByTestId('room-jump')).toBeVisible()
  state.rooms[WEB].threads.push(thread('t-late', 'Write the changelog', { status: 'running', lastActivityAt: ago(0) }))
  state.change()
  await expect(message(page, 't-late')).toHaveCount(1)
  expect(await scroller.evaluate((el) => el.scrollTop)).toBe(0)
  await view.getByTestId('room-jump').click()
  await expect.poll(below).toBeLessThanOrEqual(1)
  await expect(view.getByTestId('room-jump')).toHaveCount(0)
  state.rooms[WEB].threads.push(thread('t-later', 'Tag the release', { status: 'running', lastActivityAt: ago(-1) }))
  state.change()
  await expect(message(page, 't-later')).toBeInViewport()                                             // 맨 아래를 보고 있으면 따라 내려간다
})

test('a long room draws the latest forty and Show earlier keeps the place being read', async ({ page }) => {
  const threads = Array.from({ length: 65 }, (_, i) => thread(`n-${i}`, `Task number ${i}`, { lastActivityAt: ago(i + 1) }))
  const { view } = await openRoom(page, 'web-app', { rooms: { [WEB]: { threads } } })
  await expect(view.getByTestId('room-message')).toHaveCount(40)
  await expect(view.getByTestId('room-earlier')).toHaveText('Show earlier (25)')
  await view.getByTestId('room-scroll').evaluate((el) => { el.scrollTop = 0 })
  const top = (id) => message(page, id).evaluate((el) => Math.round(el.getBoundingClientRect().top))
  const before = await top('n-39')
  await view.getByTestId('room-earlier').click()
  await expect(view.getByTestId('room-message')).toHaveCount(65)
  await expect(view.getByTestId('room-earlier')).toHaveCount(0)
  expect(Math.abs((await top('n-39')) - before)).toBeLessThanOrEqual(80)                              // 읽던 메시지가 그 자리에 남는다(날짜 줄 · 단추의 높이만큼만)
  await expect(titleOf(page, 'n-64')).toBeFocused()
})

// ── 세션 칸 ─────────────────────────────────────────────────────────────────────

test('a message opens its session beside the channel, and the arrows and Escape keep the hands on the keyboard', async ({ page }) => {
  const { view } = await openRoom(page)
  await titleOf(page, 't-tests').click()
  const panel = view.getByTestId('session-panel')
  await expect(panel).toHaveAttribute('data-session-id', 't-tests')
  await expect(message(page, 't-tests')).toHaveAttribute('aria-current', 'true')
  await expect(panel.getByRole('heading', { level: 2 })).toHaveText('Migrate the test suite to Vitest')
  await expect(panel).toContainText('Codex')
  await expect(panel.getByTestId('session-panel-state')).toHaveText('Done')
  await expect(panel.getByTestId('session-turn')).toHaveCount(1)
  await expect(panel.getByTestId('session-asked')).toHaveText('Migrate the test suite to Vitest')
  await expect(panel.getByRole('listitem').filter({ hasText: 'Moved the setup file' }).last()).toBeVisible()      // 답은 Markdown 으로 선다
  await expect(panel.getByTestId('session-panel-stop')).toHaveCount(0)                                // 멈출 것이 없다

  await expect(titleOf(page, 't-tests')).toBeFocused()                                                // 포커스는 누른 메시지에 남는다
  await page.keyboard.press('ArrowDown')
  await expect(titleOf(page, 't-review')).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(panel).toHaveAttribute('data-session-id', 't-review')
  await expect(panel.getByTestId('session-panel-open')).toHaveText('Answer in Chat')
  await page.keyboard.press('Escape')
  await expect(panel).toHaveCount(0)
  await expect(titleOf(page, 't-review')).toBeFocused()
})

test('Stop and Archive work from the message, Undo brings it back at once, and Archived sessions restores it later', async ({ page }) => {
  const { state, view } = await openRoom(page)
  await act(page, 't-fix', 'stop')
  await expect.poll(() => state.calls.stops).toEqual(['t-fix'])
  await expect(message(page, 't-fix').getByTestId('room-state')).toHaveText('Stopped')
  await expect(message(page, 't-fix').getByTestId('room-message-stop')).toHaveCount(0)

  // 보관한 메시지는 포인터가 흐름 위에 있어도 곧바로 빠진다
  await act(page, 't-tests', 'more')
  await page.getByRole('menuitem', { name: 'Archive', exact: true }).click()
  await expect(message(page, 't-tests')).toHaveCount(0)
  const toast = page.getByTestId('toast')
  await expect(toast).toContainText('Archived Migrate the test suite to Vitest')
  await toast.getByRole('button', { name: 'Undo', exact: true }).click()
  await expect(message(page, 't-tests')).toHaveCount(1)
  await expect(toast).toHaveCount(0)
  expect(state.calls.archives).toEqual([{ tid: 't-tests', archived: true }, { tid: 't-tests', archived: false }])

  // 세션 칸에서 보관하면 칸도 닫힌다. 나중에는 ⋯ › Archived sessions 가 되살린다
  await titleOf(page, 't-tests').click()
  await view.getByTestId('session-panel-archive').click()
  await expect(view.getByTestId('session-panel')).toHaveCount(0)
  await expect(message(page, 't-tests')).toHaveCount(0)
  const archived = await openPanel(view, 'archived')
  await expect(archived.getByTestId('archived-row')).toHaveCount(2)
  await expect(archived.getByTestId('archived-row').nth(1)).toContainText('Old spike')
  const row = archived.locator('[data-testid="archived-row"][data-session-id="t-tests"]')
  await row.hover()
  await row.getByRole('button', { name: /More/ }).click()
  await page.getByRole('menuitem', { name: 'Restore', exact: true }).click()
  await expect(message(page, 't-tests')).toHaveCount(1)
  await expect(archived.getByTestId('archived-row')).toHaveCount(1)
})

test('a failed stop says so under the header and leaves the session as it is', async ({ page }) => {
  const { state, view } = await openRoom(page)
  state.on[`POST /api/projects/${WEB}/sessions/t-fix/stop`] = () => ({ status: 403, json: { detail: 'Start, message, stop and archive project sessions from this computer' } })
  await act(page, 't-fix', 'stop')
  await expect(view.getByTestId('project-error')).toContainText("Couldn't stop this session")
  await expect(message(page, 't-fix').getByTestId('room-state')).toHaveText('Working')
  await expect(message(page, 't-fix')).not.toHaveAttribute('aria-busy', 'true')
})

test('Open in Chat and Answer in Chat go to the Chat tab', async ({ page }) => {
  const { view } = await openRoom(page)
  await message(page, 't-review').getByTestId('room-answer').click()
  await expect(railItem(page, 'Chat')).toHaveAttribute('aria-current', 'page')
  await railItem(page, 'Workspace').click()
  await expect(view.getByTestId('session-panel')).toHaveCount(0)                                      // 단추만 눌렀지 메시지를 고른 것이 아니다
  await act(page, 't-tests', 'open')
  await expect(railItem(page, 'Chat')).toHaveAttribute('aria-current', 'page')
})

test('a task keeps its session in Chat: no reply, no archive', async ({ page }) => {
  const { view } = await openRoom(page, 'web-app', { rooms: { [WEB]: { threads: [thread('t-job', 'Nightly checks', { madeBy: 'task', status: 'running' })] } } })
  await expect(message(page, 't-job')).toContainText('Task')
  await message(page, 't-job').hover()
  await expect(message(page, 't-job').getByTestId('room-message-stop')).toBeVisible()
  for (const id of ['room-message-reply', 'room-message-more']) await expect(message(page, 't-job').getByTestId(id)).toHaveCount(0)
  await titleOf(page, 't-job').click()
  await expect(view.getByTestId('session-panel-open')).toBeVisible()
  for (const id of ['session-reply', 'session-panel-archive']) await expect(view.getByTestId(id)).toHaveCount(0)
})

// ── 답장 ────────────────────────────────────────────────────────────────────────

test('Reply goes to the same session and says how it was taken', async ({ page }) => {
  const { state, view } = await openRoom(page)
  await act(page, 't-tests', 'reply')
  const panel = view.getByTestId('session-panel')
  const box = panel.getByTestId('session-reply-input')
  await expect(box).toBeFocused()
  await box.fill('Run them again.')
  await box.press('Enter')
  await expect(panel.getByTestId('session-reply-sent')).toHaveText('Turn started.')
  await expect(box).toHaveValue('')
  await expect(panel.getByTestId('session-asked').last()).toHaveText('Run them again.')
  await expect(message(page, 't-tests').getByTestId('room-state')).toHaveText('Working')

  await act(page, 't-fix', 'reply')
  await expect(panel).toHaveAttribute('data-session-id', 't-fix')
  await expect(box).toBeFocused()
  await box.fill('Also check the 404 page.')
  await panel.getByTestId('session-reply-send').click()
  await expect(panel.getByTestId('session-reply-sent')).toHaveText('Queued for the next turn.')
  expect(state.calls.replies).toEqual([{ tid: 't-tests', body: { text: 'Run them again.', requestKey: KEY } }, { tid: 't-fix', body: { text: 'Also check the 404 page.', requestKey: KEY } }])
  await expect(railItem(page, 'Workspace')).toHaveAttribute('aria-current', 'page')
})

test('a definite refusal shows the reason, keeps the text and offers no Retry', async ({ page }) => {
  const { state, view } = await openRoom(page)
  const refusal = 'Start, message, stop and archive project sessions from this computer'
  state.on[`POST /api/projects/${WEB}/sessions/t-tests/messages`] = () => ({ status: 403, json: { detail: refusal } })
  await act(page, 't-tests', 'reply')
  const panel = view.getByTestId('session-panel')
  await panel.getByTestId('session-reply-input').fill('Once more.')
  await panel.getByTestId('session-reply-send').click()
  await expect(panel.getByTestId('session-reply-error')).toHaveText(refusal)
  await expect(panel.getByTestId('session-reply-input')).toHaveValue('Once more.')
  await expect(panel.getByTestId('session-reply-send')).toHaveAccessibleName('Send')
  await expect(panel.getByTestId('session-reply-sent')).toHaveCount(0)
})

test('a reply being written survives closing the session and changing rooms', async ({ page }) => {
  const { view } = await openRoom(page)
  await act(page, 't-tests', 'reply')
  await view.getByTestId('session-reply-input').fill('Half a thought')
  await view.getByTestId('session-panel-close').click()
  await view.getByTestId('room-composer-input').fill('A task for later')
  await roomRow(page, 'docs').click()
  await expect(view.getByTestId('room-composer-input')).toHaveValue('')
  await roomRow(page, 'web-app').click()
  await expect(view.getByTestId('room-composer-input')).toHaveValue('A task for later')
  await act(page, 't-tests', 'reply')
  await expect(view.getByTestId('session-reply-input')).toHaveValue('Half a thought')
})

// ── 새 세션 ─────────────────────────────────────────────────────────────────────

test('a prompt starts a session with the chosen agent and place, and it lands at the bottom of the same room', async ({ page }) => {
  const { state, view } = await openRoom(page)
  const input = view.getByTestId('room-composer-input')
  await expect(input).toBeFocused()                                                                   // 방을 누르면 바로 쓸 수 있다
  await expect(view.getByTestId('room-agent')).toHaveAccessibleName('Agent: Claude')
  await view.getByTestId('room-agent').click()
  const agents = page.getByTestId('room-agent-item')
  await expect(agents).toHaveText(['Claude', 'Codex', 'Code Reviewer'])
  await expect(agents.nth(2)).toBeDisabled()
  await expect(agents.nth(2)).toHaveAttribute('title', 'Turn on Use in Chat for this agent in Agent Hub.')
  await agents.nth(1).click()
  await expect(view.getByTestId('room-agent')).toHaveAccessibleName('Agent: Codex')
  await view.getByTestId('room-where').click()
  await page.getByTestId('room-where-item').filter({ hasText: 'New worktree' }).click()
  await expect(view.getByTestId('room-where')).toHaveAccessibleName('Where: New worktree')
  await input.fill('Look at the failing login test')
  await input.press('Shift+Enter')
  await input.pressSequentially('and fix it')
  await input.press('Enter')

  await expect(view.getByTestId('room-message').last()).toHaveAttribute('data-session-id', 't-new-1')
  await expect(message(page, 't-new-1').getByTestId('room-state')).toHaveText('Working')
  await expect(message(page, 't-new-1')).toBeInViewport()
  await expect(input).toHaveValue('')
  await expect(input).toBeFocused()
  await expect(railItem(page, 'Workspace')).toHaveAttribute('aria-current', 'page')
  expect(state.calls.starts).toEqual([{ pid: WEB, body: { agent: { id: 'codex', accountVersion: 'v2' }, where: 'worktree', text: 'Look at the failing login test\nand fix it', requestKey: KEY } }])

  // 고른 에이전트는 다른 방에서도, 다시 열어도 남는다
  await roomRow(page, 'docs').click()
  await expect(view.getByTestId('room-agent')).toHaveAccessibleName('Agent: Codex')
})

// 서버는 저장한 에이전트를 맨 앞에 준다 - 고른 적이 없는 방이 그 첫 줄로 시작하면, 부탁이 엉뚱한 전문가에게 간다
test('a room nobody picked an agent for starts with Claude, never with a saved agent', async ({ page }) => {
  const [claude, codex, reviewer] = TARGETS
  const saved = { ...reviewer, accountVersion: 'v3', available: true, refusal: null }
  const { state, view } = await openRoom(page, 'docs', { targets: [saved, codex, claude] })
  const agent = view.getByTestId('room-agent')
  await expect(agent).toHaveAccessibleName('Agent: Claude')
  // 고르기 둘은 한 줄에 선다 - 앞에 얼굴이 있고 없고에 글자가 오르내리지 않는다
  const [left, right] = await Promise.all([agent.boundingBox(), view.getByTestId('room-where').boundingBox()])
  expect(Math.abs((left.y + left.height / 2) - (right.y + right.height / 2))).toBeLessThan(0.6)

  const comeBackTo = async (targets) => {
    state.targets = targets
    await page.reload()
    await railItem(page, 'Workspace').click()                                                          // 앱은 Chat 에서 다시 시작하고, 열어 둔 방이 그대로 열린다
  }
  await comeBackTo([saved, { ...claude, available: false }, codex])
  await expect(agent).toHaveAccessibleName('Agent: Codex')
  await comeBackTo([saved])
  await expect(agent).toHaveAccessibleName('Agent: Code Reviewer')
})

test('going to Tasks and back changes nothing: the picks, the text, and the place being read in both', async ({ page }) => {
  const day = 24 * 60
  const { view } = await openRoom(page, 'docs', {
    rooms: { [DOCS]: { threads: Array.from({ length: 30 }, (_, i) => thread(`t-${i}`, `Session number ${i}`, { lastActivityAt: ago(day + i * 30) })) } },
    tasks: Array.from({ length: 30 }, (_, i) => ({ ref: `task:${i}`, title: `Tidy page ${i}`, status: 'running', phase: 'in_progress', created_at: ago(200), updated_at: ago(20 + i), assignee: { name: 'Claude' } })),
  })
  await view.getByTestId('room-agent').click()
  await page.getByTestId('room-agent-item').nth(1).click()
  await view.getByTestId('room-where').click()
  await page.getByTestId('room-where-item').filter({ hasText: 'New worktree' }).click()
  await view.getByTestId('room-composer-input').fill('Not sent yet')
  const channel = view.getByTestId('room-scroll')
  await channel.evaluate((el) => { el.scrollTop = 300 })
  await expect(view.getByTestId('room-jump')).toBeVisible()

  await view.getByTestId('room-view-tasks').click()
  await expect(channel).toBeHidden()
  await expect(view.getByTestId('project-task-row')).toHaveCount(30)
  const tasks = view.locator('.room-tasks')
  await tasks.evaluate((el) => { el.scrollTop = 200 })

  await view.getByTestId('room-view-channel').click()
  await expect(view.getByTestId('room-agent')).toHaveAccessibleName('Agent: Codex')
  await expect(view.getByTestId('room-where')).toHaveAccessibleName('Where: New worktree')
  await expect(view.getByTestId('room-composer-input')).toHaveValue('Not sent yet')
  expect(await channel.evaluate((el) => el.scrollTop)).toBe(300)
  await view.getByTestId('room-view-tasks').click()
  await expect(view.getByTestId('project-task-row')).toHaveCount(30)
  expect(await tasks.evaluate((el) => el.scrollTop)).toBe(200)
})

test('a changed account keeps the draft and waits for a fresh pick', async ({ page }) => {
  const { state, view } = await openRoom(page)
  const input = view.getByTestId('room-composer-input')
  const agent = view.getByTestId('room-agent')
  await expect(agent).toHaveAccessibleName('Agent: Claude')
  await input.fill('Keep this draft')
  state.targets = [{ ...TARGETS[0], accountName: 'Work', accountVersion: 'changed' }]
  state.on[`POST /api/projects/${WEB}/sessions`] = (request) => (request.postDataJSON().agent.accountVersion === 'changed' ? undefined
    : { status: 409, json: { error: { code: 'account_changed', message: 'The account changed.' } } })
  await input.press('Enter')
  await expect(view.getByTestId('room-composer-error')).toHaveText('The account changed. Select an agent again to continue.')
  await expect(input).toHaveValue('Keep this draft')
  await expect(agent).toHaveAccessibleName('Agent: Select an agent')
  await expect(view.getByTestId('room-composer-send')).toBeDisabled()
  expect(state.calls.starts).toEqual([])

  await agent.click()
  await page.getByTestId('room-agent-item').first().click()
  await expect(view.getByTestId('room-composer-error')).toHaveCount(0)
  await view.getByTestId('room-composer-send').click()
  await expect(message(page, 't-new-1')).toContainText('Keep this draft')
  expect(state.calls.starts).toMatchObject([{ body: { agent: { id: 'claude', accountVersion: 'changed' }, text: 'Keep this draft' } }])
})

test('without an agent to run the composer says what to do and keeps the text', async ({ page }) => {
  const { state, view } = await openRoom(page, 'docs', { targets: [] })
  await view.getByTestId('room-composer-input').fill('Start something')
  await expect(view.getByTestId('room-no-agents')).toHaveText('Connect an agent in Agent Hub to start a session.')
  await expect(view.getByTestId('room-composer-send')).toBeDisabled()
  state.targets = TARGETS
  await view.getByRole('button', { name: 'Retry', exact: true }).click()
  await expect(view.getByTestId('room-no-agents')).toHaveCount(0)
  await expect(view.getByTestId('room-composer-send')).toBeEnabled()
  await expect(view.getByTestId('room-composer-input')).toHaveValue('Start something')
})

// ── 답을 잃은 보내기 - 쓰기는 요청 열쇠마다 한 번 저장된다. 첫 답은 저장 직후 끊고, 같은 열쇠의 다시 보내기에만 영수증을 되풀이한다 ──

async function loseReceipt(page, path, receipt) {
  const calls = []
  const saved = new Map()
  await page.route((url) => url.pathname === path, async (route) => {
    if (route.request().method() !== 'POST') return route.fallback()
    const body = route.request().postDataJSON()
    calls.push(body)
    const replayed = saved.has(body.requestKey)
    if (!replayed) saved.set(body.requestKey, body)
    if (calls.length === 1) return route.abort('connectionreset')
    return route.fulfill({ json: { ...receipt(saved.size), replayed } })
  })
  return { calls, saved }
}

test('a send with no answer is repeated only on request, and never twice', async ({ page }) => {
  const { view } = await openRoom(page)
  const base = `/api/projects/${WEB}/sessions`
  const replies = await loseReceipt(page, `${base}/t-tests/messages`, (n) => ({ messageId: `m-${n}`, delivery: 'started' }))
  const starts = await loseReceipt(page, base, () => ({ threadId: 't-made' }))

  await act(page, 't-tests', 'reply')
  const panel = view.getByTestId('session-panel')
  const box = panel.getByTestId('session-reply-input')
  await box.fill('Check the redirect after signing in.')
  await panel.getByTestId('session-reply-send').click()
  await expect(panel.getByRole('alert')).toContainText("Couldn't confirm it was sent")
  await expect(panel.getByTestId('session-reply-send')).toHaveText('Retry')                           // 화살표가 아니라 글자로 선다
  await expect(box).toBeFocused()                                                                     // 누른 단추가 바뀌어도 포커스는 글칸에 남는다
  await expect(panel.getByRole('button', { name: 'Send as new message' })).toBeVisible()
  expect(replies.calls).toHaveLength(1)
  await panel.getByTestId('session-reply-send').click()
  await expect(panel.getByTestId('session-reply-sent')).toHaveText('Already sent. No duplicate message.')
  expect(replies.calls[1]).toEqual(replies.calls[0])
  expect(replies.saved.size).toBe(1)
  await box.fill('Check the redirect after signing in.')                                              // 같은 글이라도 새로 쓴 것은 새 말이다
  await expect(panel.getByTestId('session-reply-send')).toHaveAccessibleName('Send')
  await panel.getByTestId('session-reply-send').click()
  await expect(panel.getByTestId('session-reply-sent')).toHaveText('Turn started.')
  await expect(box).toBeFocused()
  expect(replies.saved.size).toBe(2)

  const input = view.getByTestId('room-composer-input')
  await input.fill('Review the sign-in changes.')
  await input.press('Enter')
  const composer = view.getByTestId('room-composer')
  await expect(composer.getByRole('alert')).toContainText("Couldn't confirm the session started")
  await expect(composer.getByRole('button', { name: 'Create another session' })).toBeVisible()
  await expect(input).toHaveValue('Review the sign-in changes.')
  expect(starts.calls).toHaveLength(1)
  await composer.getByTestId('room-composer-send').click()
  await expect(input).toHaveValue('')
  expect(starts.calls[1]).toEqual(starts.calls[0])
  expect(starts.saved.size).toBe(1)
})

test('editing what would be sent retires the uncertain key', async ({ page }) => {
  const { view } = await openRoom(page)
  const starts = []
  const replies = []
  await page.route('**/api/projects/*/sessions', (route) => {
    if (route.request().method() !== 'POST') return route.fallback()
    starts.push(route.request().postDataJSON())
    return route.fulfill({ status: 504, json: { detail: 'Timed out' } })
  })
  await page.route('**/api/projects/*/sessions/*/messages', (route) => {
    replies.push(route.request().postDataJSON())
    return route.fulfill({ status: 502, json: { detail: 'No receipt' } })
  })
  const composer = view.getByTestId('room-composer')
  const input = view.getByTestId('room-composer-input')
  const send = composer.getByTestId('room-composer-send')
  const start = async () => {
    const count = starts.length
    await expect(send).toHaveAccessibleName('Send')
    await send.click()
    await expect.poll(() => starts.length).toBe(count + 1)
    await expect(send).toHaveAccessibleName('Retry')
  }
  await input.fill('Review')
  await start()
  await composer.getByRole('button', { name: 'Create another session' }).click()
  await expect.poll(() => starts.length).toBe(2)
  await expect(send).toBeEnabled()
  await input.fill('Review changes')
  await start()
  await view.getByTestId('room-agent').click()
  await page.getByTestId('room-agent-item').nth(1).click()
  await start()
  await view.getByTestId('room-where').click()
  await page.getByTestId('room-where-item').nth(1).click()
  await start()
  expect(new Set(starts.map((c) => c.requestKey)).size).toBe(5)

  await act(page, 't-tests', 'reply')
  const panel = view.getByTestId('session-panel')
  const box = panel.getByTestId('session-reply-input')
  const reply = async (name) => {
    const count = replies.length
    await panel.getByRole('button', { name, exact: true }).click()
    await expect.poll(() => replies.length).toBe(count + 1)
    await expect(panel.getByTestId('session-reply-send')).toBeEnabled()
    await expect(panel.getByTestId('session-reply-send')).toHaveAccessibleName('Retry')
  }
  await box.fill('Check the release')
  await reply('Send')
  await reply('Retry')
  await reply('Retry')
  await reply('Send as new message')
  await box.fill('Check the release again')
  await reply('Send')
  expect(replies[1]).toEqual(replies[0])
  expect(replies[2]).toEqual(replies[0])
  expect(new Set(replies.map((c) => c.requestKey)).size).toBe(3)
})

// ── 안 본 일 ────────────────────────────────────────────────────────────────────

test('a room with news stands out in the list, and a New line marks where the news starts', async ({ page }) => {
  const { view } = await openRoom(page, 'web-app', {
    rooms: { [WEB]: { threads: [thread('t-1', 'Quiet work', { lastActivityAt: ago(300) })] }, [DOCS]: { threads: [] },
      [API]: { threads: [thread('a-2', 'Add tests', { lastActivityAt: ago(10) }), thread('a-1', 'Add rate limits', { lastActivityAt: ago(300) })] } },
    storage: { 'nabla.workspace.room.usr_owner.personal': WEB, 'nabla.workspace.seen.usr_owner': JSON.stringify({ _since: ago(24 * 60), [WEB]: ago(200), [API]: ago(120) }) },
  })
  await expect(roomRow(page, 'api-server')).toHaveAttribute('data-unseen', 'true')
  await expect(roomRow(page, 'api-server')).toHaveAccessibleDescription('New activity')
  await expect(roomRow(page, 'web-app')).not.toHaveAttribute('data-unseen', 'true')
  await expect(view.getByTestId('room-new')).toHaveCount(0)
  await roomRow(page, 'api-server').click()
  await expect(view.getByRole('heading', { level: 1 })).toHaveText('api-server')
  await expect(view.getByTestId('room-new')).toHaveText('New')
  expect(await view.getByTestId('room-list').locator('> li').evaluateAll((els) => els.map((el) => el.dataset.sessionId || el.dataset.testid).filter((id) => id !== 'room-day'))).toEqual(['a-1', 'room-new', 'a-2'])
  await roomRow(page, 'web-app').click()
  await expect(roomRow(page, 'api-server')).not.toHaveAttribute('data-unseen', 'true')                 // 보고 나온 방은 다시 조용하다
  await roomRow(page, 'api-server').click()
  await expect(view.getByTestId('room-message')).toHaveCount(2)
  await expect(view.getByTestId('room-new')).toHaveCount(0)
})

test('coming back opens the room that was open last', async ({ page }) => {
  await openRoom(page, 'docs')
  await page.reload()
  await railItem(page, 'Workspace').click()
  await expect(page.getByTestId('project-view').getByRole('heading', { level: 1 })).toHaveText('docs')
  await expect(roomRow(page, 'docs')).toHaveAttribute('aria-current', 'page')
})

// ── ⋯ 의 칸 ─────────────────────────────────────────────────────────────────────

test('Activity lists the project record newest first and filters by kind and agent', async ({ page }) => {
  const { view } = await openRoom(page, 'web-app', {
    activity: { [WEB]: [
      { id: 'e1', at: ago(1), kind: 'session', text: 'Session stopped from Workspace', agent: 'Claude', person: { name: 'You' }, threadId: 't-ping' },
      { id: 'e2', at: ago(5), kind: 'message', text: 'Message sent from Workspace', agent: 'Code Reviewer', person: { name: 'You' }, threadId: 't-review' },
      { id: 'e3', at: ago(300), kind: 'other', text: 'memory saved', agent: null, person: null },
    ] },
    tasks: [
      { ref: 'task:1', title: 'Ship the login fix', status: 'running', phase: 'in_progress', created_at: ago(120), updated_at: ago(20), assignee: { name: 'Claude' } },
      { ref: 'task:2', title: 'Write the API changelog', status: 'completed', phase: 'done', created_at: ago(600), updated_at: ago(400) },
    ],
  })
  const panel = await openPanel(view, 'activity')
  const rows = panel.getByTestId('activity-row')
  await expect(rows).toHaveCount(7)                                                                   // 서버의 셋 + Task 둘의 만듦 · 바뀜
  await expect(rows.first()).toContainText('Session stopped from Workspace')
  await expect(panel.getByTestId('activity-person')).toHaveCount(0)                                   // 사람이 한 명뿐이라 사람 거름이 없다
  await panel.getByTestId('activity-kind').selectOption('task')
  await expect(rows).toHaveCount(4)
  await expect(rows.first()).toContainText('Task running: Ship the login fix')
  await panel.getByTestId('activity-kind').selectOption('any')
  await panel.getByTestId('activity-agent').selectOption('Code Reviewer')
  await expect(rows).toHaveCount(1)
  await expect(rows).toContainText('Message sent from Workspace')
  await view.getByTestId('project-more').click()                                                      // 같은 것을 다시 고르면 닫힌다
  await page.getByTestId('project-open-activity').click()
  await expect(panel).toHaveCount(0)
})

test('a spend that is only partly counted is never shown as the whole amount', async ({ page }) => {
  const { state, view } = await openRoom(page, 'web-app', { activity: { [WEB]: [{ id: 'e1', at: ago(1), kind: 'session', text: 'Session stopped from Workspace', agent: 'Claude', person: null }] } })
  const spend = { sessions: null, sessionsState: 'ok', spend: { tokens: 83_200, usd: 0.32 }, lastActivityAt: null }
  state.on[`GET /api/projects/${WEB}/overview`] = () => ({ json: { ...spend, spendIncomplete: true } })
  const panel = await openPanel(view, 'activity')
  await expect(panel.getByTestId('activity-row')).toHaveCount(1)
  await expect(panel.getByTestId('activity-spend')).toHaveCount(0)
  await panel.getByTestId('activity-panel-close').click()
  state.on[`GET /api/projects/${WEB}/overview`] = () => ({ json: { ...spend, spendIncomplete: false } })
  await openPanel(view, 'activity')
  await expect(panel.getByTestId('activity-spend')).toHaveText('Last 7 days: $0.32 · 83k tokens')
})

test('the description is written in Project settings and shows in the header, and Open folder opens it on this computer', async ({ page }) => {
  const { state, view } = await openRoom(page)
  const panel = await openPanel(view, 'settings')
  await panel.getByTestId('project-settings-brief').fill('The customer web app. Ships every Friday.')
  await panel.getByTestId('project-settings-save').click()
  await expect(view.getByTestId('room-topic')).toHaveText('The customer web app. Ships every Friday.')
  expect(state.calls.patches).toEqual([{ pid: WEB, changes: { brief: 'The customer web app. Ships every Friday.' } }])
  await view.getByTestId('project-more').click()
  await page.getByTestId('project-open-folder').click()
  await expect.poll(() => state.calls.folders).toBe(1)
})

// ── 엔진이 없거나 읽지 못하는 때 ─────────────────────────────────────────────────

test('without Chat on this computer an empty room says that one thing and leads to Chat', async ({ page }) => {
  const { view } = await openRoom(page, 'web-app', { engine: { state: 'off', message: null, truncated: false } })
  await expect(view.getByTestId('room-empty')).toContainText('Chat is not set up on this computer')
  await expect(view.getByTestId('room-composer')).toHaveCount(0)
  await expect(page.getByTestId('workspace-nav-state')).toHaveCount(0)
  await view.getByTestId('room-open-chat').click()
  await expect(railItem(page, 'Chat')).toHaveAttribute('aria-current', 'page')
})

test('a room that cannot be read keeps what it had, and one the person lost is cleared', async ({ page }) => {
  const { state, view } = await openRoom(page)
  await expect(view.getByTestId('room-message')).toHaveCount(6)
  state.roomStatus = 500
  state.change()
  await expect(view.getByTestId('room-sessions-error')).toContainText("Couldn't load sessions")
  await expect(view.getByTestId('room-message')).toHaveCount(6)
  state.roomStatus = null
  state.rooms[WEB].threads.push(thread('t-late', 'Write the changelog', { lastActivityAt: ago(0) }))
  state.change()
  await view.getByTestId('room-sessions-error').getByRole('button', { name: 'Retry', exact: true }).click()
  await expect(view.getByTestId('room-sessions-error')).toHaveCount(0)
  await expect(message(page, 't-late')).toHaveCount(1)

  await titleOf(page, 't-fix').click()
  await expect(view.getByTestId('session-panel')).toBeVisible()
  state.roomStatus = 403
  state.change()
  await expect(view.getByTestId('room-lost')).toContainText("You can't open this project anymore")
  for (const id of ['room-message', 'session-panel', 'room-composer']) await expect(view.getByTestId(id)).toHaveCount(0)
})

test('an engine error is one line with Retry, and an engine that is down still shows the way to Chat', async ({ page }) => {
  const { state, view } = await openRoom(page, 'web-app', { engine: { state: 'error', message: 'The engine answered 500', truncated: false } })
  await expect(view.getByTestId('room-engine-error')).toContainText("Couldn't load Chat sessions")
  await expect(view.getByText('The engine answered 500')).toBeHidden()
  state.engine = { state: 'unreachable', message: null, truncated: false }
  state.change()
  await expect(view.getByTestId('room-engine-error')).toHaveCount(0)
  await expect(view.getByTestId('room-empty')).toContainText("Chat isn't running")
  await expect(view.getByTestId('room-open-chat')).toBeVisible()
})

// ── 좁은 창 ─────────────────────────────────────────────────────────────────────

test('a phone-sized window shows one thing at a time: the list, the room, the session', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const { view } = await openRoom(page)
  const fits = () => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
  await expect(page.getByTestId('workspace-nav')).toBeHidden()
  await expect(view.getByTestId('room-message')).toHaveCount(6)
  await expect(view.getByTestId('room-composer')).toBeInViewport({ ratio: 1 })
  expect(await fits()).toBeLessThanOrEqual(0)

  await titleOf(page, 't-fix').click()
  const panel = view.getByTestId('session-panel')
  await expect(panel).toBeInViewport({ ratio: 1 })
  await expect(panel.getByRole('heading', { level: 2 })).toBeFocused()                                // 흐름을 덮었으니 포커스가 칸으로 온다
  await expect.poll(async () => (await panel.boundingBox()).width).toBeGreaterThan(330)
  expect(await fits()).toBeLessThanOrEqual(0)
  await panel.getByTestId('session-panel-close').click()
  await expect(panel).toHaveCount(0)
  await expect(titleOf(page, 't-fix')).toBeFocused()

  await view.getByTestId('room-back').click()
  await expect(view).toBeHidden()
  await expect(roomRow(page, 'web-app')).toBeFocused()
  await roomRow(page, 'docs').click()
  await expect(view.getByRole('heading', { level: 1 })).toHaveText('docs')
})

// 컴퓨터 고르기(D725)는 구르는 목록 안에 서므로, 그 메뉴가 목록의 폭을 넘으면 잘린다
test('the computer menu in the list stays inside it, however long the names are', async ({ page }) => {
  await openWorkspace(page, { on: {
    'GET /api/connect/status': () => ({ json: { signed_in: true, this_device: { device_id: 'dev_self', name: 'DESKTOP-OFFICE-SECOND-FLOOR-01', relay_online: true, host_enabled: true } } }),
    'GET /api/connect/devices': () => ({ json: { devices: [{ device_id: 'dev_mac', name: "Paul's MacBook Pro 16-inch in the living room", connected: true, online: true }] } }),
  } })
  const nav = page.getByTestId('workspace-nav')
  await nav.getByTestId('workspace-host-selector-trigger').click()
  const menu = nav.getByTestId('workspace-host-selector-popover')
  await expect(menu.getByRole('option')).toHaveCount(2)
  const [inner, outer] = [await menu.boundingBox(), await nav.boundingBox()]
  expect(inner.x).toBeGreaterThanOrEqual(outer.x)
  expect(inner.x + inner.width).toBeLessThanOrEqual(outer.x + outer.width)
  expect(await nav.evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0)
})
