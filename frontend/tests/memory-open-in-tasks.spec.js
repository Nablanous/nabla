// Settings › Memory 카드의 `Open in Tasks` - 기억이 쓰인 일(Tasks 의 상세, D590)을 연다(Multiplayer A · D: 사람이 에이전트의 후보를 확정하기 전에 맥락을 본다).
// API 는 route 스텁이다 - 서버 · 모델 없음. 출처(`provenance`)는 저장소가 찍는 꼴 그대로다(`MemoryStore._entry`).
// 화면 사진은 `NABLA_MEMORY_SOURCE_SHOTS=<폴더>` 일 때만 찍는다(평소에는 아무것도 쓰지 않는다).
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { test, expect } from './nablaTest.js'
import { openSettingsMemoryBrowser } from './agentHub.js'
import { openAgentApps, stubApps } from './apps-fixtures.js'

const SHOTS = process.env.NABLA_MEMORY_SOURCE_SHOTS || ''
const TASK_ID = `task_${'b'.repeat(32)}`

// 목록의 출처는 저장소의 꼴이다 - `task_id` 는 과제 범위 기억의 과제(개인 범위면 빈칸), 세션 · run 은 첫 쓰기의 것이다. 에이전트의 쓰기는 `origin: agent_api`
function memory(id, body, prov, extra = {}) {
  return {
    id, scope: 'personal', task_id: null, kind: 'semantic', status: 'inferred', body, tags: [],
    provenance: { origin: prov.agent ? 'agent_api' : 'human', agent: null, person: null, connection: null, task_id: extra.task_id ?? null,
      session_id: null, run_id: null, created_at: '2026-11-07T00:15:00Z', ...prov },
    created_at: '2026-11-07T00:15:00Z', updated_at: '2026-11-07T00:15:00Z', ...extra,
  }
}

const MEMORIES = [
  memory('mem_chat', 'The release codename is AMBER-FALCON-3.',
    { agent: 'claude', session_id: 'chat:20261107-091500-ab12', run_id: '20261107-091500-r1' }),
  memory('mem_task', 'The review found two flaky login tests.',
    { agent: 'codex', session_id: 'run:20261107-092000-r2/review', run_id: '20261107-092000-r2' }, { scope: 'task', task_id: TASK_ID }),
  memory('mem_run', 'The changelog uses one bullet per fix.',
    { agent: 'claude', session_id: 'run:20261107-093000-r3/writer', run_id: '20261107-093000-r3' }, { scope: 'task', task_id: 'run:20261107-093000-r3' }),
  // Inbox Task 를 맡은 run 에서 개인 범위로 쓴 기억 - 목록만으로는 run 이지만 첫 쓰기의 과제(`sources[0].task_id`)는 그 Task 다
  memory('mem_task_run', 'The login fix must keep the old cookie name.',
    { agent: 'codex', session_id: 'run:20261107-095000-r5/fix', run_id: '20261107-095000-r5' }),
  memory('mem_del', 'Design chats keep teams under five nodes.',
    { agent: 'del', session_id: 'chat:20261107-094000-del1', run_id: '20261107-094000-r4' }),
  memory('mem_human', 'Prefer short pull requests.', { origin: 'human' }, { status: 'confirmed' }),
  // 사람이 Settings 에서 과제에 붙여 쓴 기억 - 과제가 있어도 그 일 안에서 쓴 것이 아니라 고리가 없다
  memory('mem_human_task', 'Ask before touching the billing tables.', { origin: 'human' }, { scope: 'task', task_id: TASK_ID, status: 'confirmed' }),
  // 바깥 연결이 쓴 개인 기억 - 목록에는 일이 없다(세션은 `connection:<id>`, run 없음). Task 하나에 묶인 연결이면 첫 쓰기의 과제가 그 Task 다
  memory('mem_conn', 'The weekly report goes out on Mondays.', { agent: 'morning', connection: 'conn-dot', session_id: 'connection:conn-dot' }),
  memory('mem_conn_none', 'The team prefers short answers.', { agent: 'morning', connection: 'conn-dot', session_id: 'connection:conn-dot' }),
]

// 기억 하나를 읽으면 쓴 차례의 `sources` 가 붙는다(저장소의 `read`) - 첫 쓰기의 과제는 `Caller.primary_task`(Task → 대화 → run)다
const FIRST_TASK = { mem_task_run: TASK_ID, mem_chat: 'chat:20261107-091500-ab12', mem_conn: TASK_ID }
function read(id) {
  const m = MEMORIES.find((row) => row.id === id)
  const p = m.provenance
  return { ...m, sources: [{ origin: p.origin, agent: p.agent, person: null, connection: null, task_id: FIRST_TASK[id] ?? m.task_id,
    session_id: p.session_id, run_id: p.run_id, created_at: p.created_at }] }
}

function detail(ref) {
  return {
    ref, source: 'chat', kind: 'personal', title: 'Draft the release notes',
    assignee: { kind: 'agent', id: 'claude', name: 'Claude Code' }, requester: { kind: 'you', name: 'You' },
    status: 'done', waiting_on: null, updated_at: '2026-11-07T00:20:00Z', started_at: '2026-11-07T00:15:00Z',
    project: null, folder: { name: 'Scratch folder' }, result: { available: false }, runs: 1, live: false, steps: [], history: [],
  }
}

// 기억 · Tasks 의 길만 답한다 - 다른 픽스처의 뒤에 걸어도 그 픽스처의 나머지 길을 덮지 않는다(나중 route 가 이긴다).
// `slow` - 기억 하나를 읽는 답을 그만큼 늦춘다(ms). `failOnce` - 그 기억의 첫 읽기를 503 으로 답한다
async function memoryRoutes(page, asked, { slow = {}, failOnce = new Set() } = {}) {
  await page.route(/\/api\/memory\/status(\?.*)?$/, (route) => route.fulfill({ json: { available: true, semantic: 'semantic search is off',
    entries: MEMORIES.length, embeddings: { provider: 'none', enabled: false } } }))
  await page.route(/\/api\/memory\/search(\?.*)?$/, (route) => route.fulfill({ json: { mode: 'recent', results: MEMORIES } }))
  await page.route(/\/api\/memory\/mem_[a-z_]+$/, async (route) => {
    const id = new URL(route.request().url()).pathname.slice('/api/memory/'.length)
    asked.push(`memory:${id}`)
    if (slow[id]) await new Promise((done) => setTimeout(done, slow[id]))
    if (failOnce.has(id)) {
      failOnce.delete(id)
      return route.fulfill({ status: 503, json: { detail: 'Memory is busy or cannot be opened' } })
    }
    return route.fulfill({ json: read(id) })
  })
  await page.route(/\/api\/task-board(\/[^?]*)?(\?.*)?$/, (route) => {
    const path = new URL(route.request().url()).pathname
    if (path === '/api/task-board') return route.fulfill({ json: { items: [], total: 0, truncated: false, facets: { projects: [], teams: [], kinds: {} } } })
    const ref = decodeURIComponent(path.slice('/api/task-board/'.length))
    asked.push(ref)
    return route.fulfill({ json: detail(ref) })
  })
}

// Settings › Memory 의 시험 - 앱이 부르는 나머지 길도 답하는 판 위에 기억 · Tasks 의 길을 얹는다
async function stub(page, options = {}) {
  const asked = []
  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url())
    const path = url.pathname
    if (/^\/api\/(auth|approvals)\//.test(path)) return route.continue()
    if (path === '/api/settings/memory-embeddings') {
      return route.fulfill({ json: { provider: 'none', base_url: '', model: '', api_key_configured: false, api_key_source: null,
        api_key_env: 'MEMORY_EMBEDDINGS_API_KEY', defaults: {}, status: { provider: 'none', enabled: false } } })
    }
    if (path === '/api/settings') return route.fulfill({ json: {} })
    if (path === '/api/settings/api-keys') return route.fulfill({ json: { keys: [], env_path: '.env' } })
    if (path === '/api/platform-agents/del/candidates') return route.fulfill({ json: { platform: 'del', candidates: [], pinned: null } })
    if (path === '/api/platform-agents') return route.fulfill({ json: { agents: [{ id: 'del', name: 'Del', available: true }] } })
    if (path === '/api/registry/roster') {
      return route.fulfill({ json: [{ id: 'claude', name: 'Claude Code', harness_id: 'claude', runtime: 'cli' }, { id: 'codex', name: 'Codex', harness_id: 'codex', runtime: 'cli' }] })
    }
    if (path === '/api/chat/sessions') return route.fulfill({ json: { sessions: [] } })
    if (path === '/api/runs/active') return route.fulfill({ json: { runs: [] } })
    if (path === '/api/terminals') return route.fulfill({ json: { terminals: [] } })
    return route.fulfill({ json: [] })
  })
  await memoryRoutes(page, asked, options)
  return asked
}

const card = (section, id) => section.locator(`[data-testid="memory-card"][data-memory-id="${id}"]`)

async function shot(page, locator, name) {
  if (!SHOTS) return
  mkdirSync(SHOTS, { recursive: true })
  await page.mouse.move(0, 0)
  await page.waitForTimeout(250)
  await locator.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' })
}

test.use({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' })

test('only memories an agent saved in a task, a chat or a run get Open in Tasks, each pointing at that work', async ({ page }) => {
  await stub(page)
  await page.goto('/')
  const section = await openSettingsMemoryBrowser(page)
  await expect(section.getByTestId('memory-card')).toHaveCount(MEMORIES.length)
  // 목록만으로 아는 쓰인 일 - 누를 때 첫 쓰기의 과제로 다시 정할 수 있으므로 툴팁은 종류를 말하지 않는다
  const listed = { mem_chat: 'chat-20261107-091500-ab12', mem_task: TASK_ID, mem_run: 'run-20261107-093000-r3', mem_task_run: 'run-20261107-095000-r5' }
  for (const [id, ref] of Object.entries(listed)) {
    const button = card(section, id).getByTestId('memory-open-source')
    await expect(button).toHaveText('Open in Tasks')
    await expect(button).toHaveAttribute('data-ref', ref)
    await expect(button).toHaveAttribute('title', 'Open the work this memory was saved in')
  }
  // Del 의 설계 대화 · run 은 Tasks 에 서지 않고(D590), 사람이 쓴 기억에는 쓰인 일이 없다 - 과제 범위로 과제에 붙여 썼어도 그렇다
  for (const id of ['mem_del', 'mem_human', 'mem_human_task']) {
    await expect(card(section, id).getByTestId('memory-open-source'), id).toHaveCount(0)
  }
  // 연결이 쓴 기억은 목록만으로는 일을 모른다 - 단추는 서고 ref 는 누를 때 첫 쓰기로 정한다
  for (const id of ['mem_conn', 'mem_conn_none']) {
    const button = card(section, id).getByTestId('memory-open-source')
    await expect(button, id).toHaveText('Open in Tasks')
    await expect(button, id).not.toHaveAttribute('data-ref', /./)
  }
  await shot(page, card(section, 'mem_chat'), 'memory-card-open-in-tasks')
})

test('Open in Tasks closes Settings and shows the work the memory came from in Tasks', async ({ page }) => {
  const asked = await stub(page)
  await page.goto('/')
  const section = await openSettingsMemoryBrowser(page)
  await card(section, 'mem_chat').getByTestId('memory-open-source').click()
  await expect(page.getByRole('dialog', { name: 'Settings' })).toHaveCount(0)
  const opened = page.getByTestId('task-detail')
  await expect(opened).toBeVisible()
  await expect(opened).toHaveAttribute('data-ref', 'chat-20261107-091500-ab12')
  await expect(opened.getByTestId('task-detail-title')).toHaveText('Draft the release notes')
  await expect.poll(() => asked).toEqual(expect.arrayContaining(['memory:mem_chat', 'chat-20261107-091500-ab12']))
  await shot(page, opened, 'tasks-detail-from-memory')
})

test('a memory saved in a delegated task run opens that task, from its first write, not the bare run', async ({ page }) => {
  const asked = await stub(page)
  await page.goto('/')
  const section = await openSettingsMemoryBrowser(page)
  await card(section, 'mem_task_run').getByTestId('memory-open-source').click()
  await expect(page.getByTestId('task-detail')).toHaveAttribute('data-ref', TASK_ID)
  await expect.poll(() => asked).toEqual(expect.arrayContaining(['memory:mem_task_run', TASK_ID]))
  expect(asked).not.toContain('run-20261107-095000-r5')
})

test('closing Settings while the memory is still being read cancels the trip to Tasks', async ({ page }) => {
  const asked = await stub(page, { slow: { mem_task_run: 1500 } })
  await page.goto('/')
  const section = await openSettingsMemoryBrowser(page)
  await card(section, 'mem_task_run').getByTestId('memory-open-source').click()
  await page.keyboard.press('Escape')
  await expect(page.getByTestId('memory-browser-modal')).toHaveCount(0)
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog', { name: 'Settings' })).toHaveCount(0)
  await expect.poll(() => asked.includes('memory:mem_task_run')).toBe(true)
  await page.waitForTimeout(2000)                                                // 늦은 답이 온 뒤에도
  await expect(page.getByTestId('task-detail')).toHaveCount(0)                   // Tasks 로 가지 않았다
  expect(asked).not.toContain(TASK_ID)
})

test('a newer click wins over a slower one that is still reading', async ({ page }) => {
  const asked = await stub(page, { slow: { mem_task_run: 1500 } })
  await page.goto('/')
  const section = await openSettingsMemoryBrowser(page)
  await card(section, 'mem_task_run').getByTestId('memory-open-source').click()  // 느린 읽기 - 답이 오면 그 Task 로 갈 누름
  await card(section, 'mem_chat').getByTestId('memory-open-source').click()      // 빠른 읽기 - 대화로 가는 새 누름
  const opened = page.getByTestId('task-detail')
  await expect(opened).toHaveAttribute('data-ref', 'chat-20261107-091500-ab12')
  await page.waitForTimeout(2000)                                                // 늦은 답이 온 뒤에도
  await expect(page.getByTestId('task-detail')).toHaveAttribute('data-ref', 'chat-20261107-091500-ab12')
  expect(asked).not.toContain(TASK_ID)                                           // 앞의 누름은 Tasks 를 바꾸지 않았다
})

test('when the memory cannot be read, Settings stays open with a reason and the same button tries again', async ({ page }) => {
  const asked = await stub(page, { failOnce: new Set(['mem_task_run']) })
  await page.goto('/')
  const section = await openSettingsMemoryBrowser(page)
  const button = card(section, 'mem_task_run').getByTestId('memory-open-source')
  await button.click()
  await expect(card(section, 'mem_task_run').getByTestId('memory-open-source-error')).toHaveText(
    "Couldn't find the work this memory came from")
  await expect(page.getByRole('dialog', { name: 'Settings' })).toBeVisible()
  expect(asked).not.toContain('run-20261107-095000-r5')                         // 목록의 run 으로 대신 가지 않는다
  await button.click()
  await expect(page.getByTestId('task-detail')).toHaveAttribute('data-ref', TASK_ID)
})

test('a memory a connection saved opens the task of its first write, or says honestly that it was saved in no work', async ({ page }) => {
  const asked = await stub(page)
  await page.goto('/')
  const section = await openSettingsMemoryBrowser(page)
  await card(section, 'mem_conn_none').getByTestId('memory-open-source').click()
  await expect(card(section, 'mem_conn_none').getByTestId('memory-open-source-none')).toHaveText("This memory wasn't saved in a task, a chat or a run.")
  await expect(page.getByRole('dialog', { name: 'Settings' })).toBeVisible()      // 갈 곳이 없으면 창을 닫지 않는다
  await card(section, 'mem_conn').getByTestId('memory-open-source').click()
  await expect(page.getByTestId('task-detail')).toHaveAttribute('data-ref', TASK_ID)
  await expect.poll(() => asked).toEqual(expect.arrayContaining(['memory:mem_conn_none', 'memory:mem_conn', TASK_ID]))
})

test('closing an agent\'s memory window while the memory is still being read cancels the trip to Tasks', async ({ page }) => {
  await stubApps(page)
  const asked = []
  await memoryRoutes(page, asked, { slow: { mem_task_run: 1500 } })               // 픽스처의 뒤에 기억 · Tasks 의 길만 얹는다
  await openAgentApps(page, 'claude', { shown: false })
  const view = page.getByTestId('agent-memory')
  const button = view.locator('[data-testid="memory-card"][data-memory-id="mem_task_run"]').getByTestId('memory-open-source')
  const open = async () => {
    await page.getByRole('button', { name: 'More actions for this agent' }).click()
    await page.getByRole('menuitem', { name: 'View memory' }).click()
  }
  await open()
  await button.click()
  await expect(button).toHaveAttribute('aria-busy', 'true')
  await page.keyboard.press('Escape')
  await expect(view).toHaveCount(0)
  await page.waitForTimeout(2000)                                                // 늦은 답이 온 뒤
  await open()
  await expect(button).toBeVisible()
  await expect(button).not.toHaveAttribute('aria-busy', /.*/)
  await expect(page.getByTestId('task-detail')).toHaveCount(0)                   // 닫은 뒤에 온 답은 Tasks 로 가지 않았다
  expect(asked).not.toContain(TASK_ID)
})

test('a task memory of a delegated task opens that task without reading the memory again', async ({ page }) => {
  const asked = await stub(page)
  await page.goto('/')
  const section = await openSettingsMemoryBrowser(page)
  await card(section, 'mem_task').getByTestId('memory-open-source').click()
  await expect(page.getByTestId('task-detail')).toHaveAttribute('data-ref', TASK_ID)
  await expect.poll(() => asked).toContain(TASK_ID)
  expect(asked).not.toContain('memory:mem_task')                              // 과제 범위의 Inbox Task 는 목록의 과제가 곧 일이다
})
