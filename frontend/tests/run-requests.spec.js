// 팀 실행 요청(D472, PRD #114 의 L3b) - Inbox 승인 카드. 주인이 비서에서 뺀 연결의 에이전트가 자기가 저장한 팀 초안의 실행을 청하면, 사람이 이 카드에서
// 승인해야만 run 이 생긴다. 비서는 제 대화에서 묻고 곧바로 시작한다(D763 - tests/surface/test_assistant_answers.py 가 잰다).
//
// 앞 절은 격리 mock 서버(`NABLA_MOCK_E2E=1`)에서 진짜 흐름을 돈다: 사람이 켠 연결 · 열쇠로 저장한 초안 · 열쇠로 청한 실행 요청을 API 로 심고, 화면에서
// 승인 · 반려 · 철회 · 팀이 바뀐 뒤를 누른다. 승인 문이 브라우저 세션을 요구하는 것은 pytest 가 잰다(격리 인스턴스의 브라우저는 직접 로컬 자동 세션을
// 가져 "세션 없음" 을 만들 수 없다) - 여기서는 세션 승인이 `approval.proof` 에 남는 것만 본다.
// 뒤 절은 API 를 스텁해 서버로는 만들기 어려운 상태(만료 · 읽기 실패 · 409 · 403 session · 사이드바 개수)를 본다. 둘 다 Run 을 누르는 것은 앞 절의 승인뿐이고 mock 이다.
import { test, expect, request } from '@playwright/test'
import { readToken } from './auth.js'
import { decideLater } from './approvalWindow.js'
import { inboxCount, openInbox as openInboxView, openRailPopover, pickTab, quietBotChats, quietDecisions, railItem } from './frame.js'

test.use({ storageState: { cookies: [], origins: [] } })

const MOCK = process.env.NABLA_MOCK_E2E === '1'
const KEY_HEADER = 'X-Nabla-Connection-Key'
const DUTY = { id: 'daily-leads', title: 'Daily leads', instructions: 'Find five new leads and report them.', cadence: 'P1D', expected_at: '09:00' }
const ROLE_PROMPT = 'Review the work and report.\n<img src=x onerror="window.runRequestInjected=true">'

const team = (prompt = ROLE_PROMPT, permission) => ({
  meta: { name: 'Run request reviewer' },
  graph: { nodes: [{ id: 'reviewer', agent_ref: 'codex', role: { title: 'Reviewer' }, role_prompt: prompt, ...(permission ? { permission } : {}) }], edges: [], final_output: 'reviewer' },
  policy: {},
})

// 기다리는 실행 요청이 있으면 앱이 열리자마자 시작 승인 창이 선다 - 이 파일은 Inbox 의 카드를 재므로 창을 `waiting` 번 미룬 뒤 Inbox 로 간다(approvalWindow.js)
async function openInbox(page, waiting = 0) {
  await page.goto('/')
  await decideLater(page, waiting)
  await openInboxView(page)
  await expect(page.getByTestId('inbox-tab')).toBeVisible()
}

// 레일 Needs you 의 줄들은 팝오버를 열어야 보인다(app-frame) - 열린 채로 두면 다음 동작(Inbox 화면)을 가리므로 확인하고 Esc 로 닫는다.
/** 줄 하나의 글을 확인한다. 팝오버를 열고 자동 재시도로 읽은 뒤 닫는다 */
async function expectNeedsYouRow(page, testId, text) {
  const popover = await openRailPopover(page, 'Needs you')
  await expect(popover.getByTestId(testId)).toHaveText(text)
  await page.keyboard.press('Escape')
  await expect(popover).toHaveCount(0)
}

/** 줄이 없다 - 다른 기다림이 없으면 항목 자체가 없고, 있으면 열어 보니 그 줄이 없다. 어느 쪽이든 맞으므로 다시 읽으며 기다린다 */
async function expectNoNeedsYouRow(page, testId) {
  await expect.poll(async () => {
    const item = railItem(page, 'Needs you')
    if ((await item.count()) === 0) return 0
    try { await item.click({ timeout: 2000 }) } catch { return 0 }
    const rows = await page.getByTestId(testId).count()
    await page.keyboard.press('Escape')
    return rows
  }, { timeout: 15000 }).toBe(0)
}

// ── 진짜 흐름 (격리 mock 서버) ─────────────────────────────────────────────────────────────────────
// `cap` 은 연결의 권한 상한, `nodePermission` 은 노드가 적은 권한, `permissions[n]` 은 n 번째 요청이 청한 권한(안 적으면 서버 기본 plan)이다.
async function seed(page, label, { requests = 1, cap = 'plan', nodePermission, permissions = [] } = {}) {
  const baseURL = process.env.NABLA_BASE_URL
  const admin = await request.newContext({ baseURL })
  const id = `rr-${label}-${Date.now()}`
  const conn = `${id}-bot`
  try {
    expect((await admin.post('/api/auth/login', { data: { token: readToken() } })).ok()).toBeTruthy()
    // 사람이 연결을 만들고 팀 초안을 켠다 - 에이전트는 열쇠로 스스로 켤 수 없다
    expect((await admin.put(`/api/connections/${conn}`, { data: {
      kind: 'personal', service: 'grok-bot', personal_assistant: false, can: { team_drafts: true }, allow: { agents: ['codex'], max_permission: cap } } })).ok()).toBeTruthy()
    expect((await admin.put(`/api/personal-agents/${id}`, { data: {
      name: 'Run request bot', service: 'grok-bot', connection: conn, duties: [DUTY] } })).ok()).toBeTruthy()
    const issued = await admin.post(`/api/connections/${conn}/key`)
    expect(issued.ok()).toBeTruthy()
    const key = (await issued.json()).key
    const agent = await request.newContext({ baseURL, extraHTTPHeaders: { [KEY_HEADER]: key } })     // 쿠키 없이 열쇠만
    const saved = await agent.post(`/api/connections/${conn}/teams`, { data: { request_id: 'save-1', team: team(ROLE_PROMPT, nodePermission) } })
    expect(saved.ok(), await saved.text()).toBeTruthy()
    const { team_id: teamId, base_version: baseVersion } = await saved.json()
    const asks = []
    for (let n = 1; n <= requests; n += 1) {
      const asked = await agent.post(`/api/connections/${conn}/teams/${teamId}/run-requests`, { data: {
        request_id: `run-${n}`, task: `Check the leads (${n})`, context: 'From the 9am routine', completion_criteria: ['List the duplicates'],
        ...(permissions[n - 1] ? { permission: permissions[n - 1] } : {}) } })
      expect(asked.ok(), await asked.text()).toBeTruthy()
      asks.push((await asked.json()).id)
    }
    expect((await page.request.post('/api/auth/login', { data: { token: readToken() } })).ok()).toBeTruthy()
    return { id, conn, teamId, baseVersion, taskIds: asks, admin, agent }
  } catch (e) { await admin.dispose(); throw e }
}

async function cleanup({ admin, agent, conn, teamId, taskIds }) {
  for (const taskId of taskIds) {
    const task = await (await admin.get(`/api/tasks/${taskId}`)).json().catch(() => ({}))
    if (['requested', 'running', 'waiting'].includes(task.status)) await admin.post(`/api/tasks/${taskId}/stop`)
  }
  await admin.post(`/api/connections/${conn}/revoke`)
  await admin.delete(`/api/structures/${teamId}`).catch(() => {})
  await agent.dispose()
  await admin.dispose()
}

const card = (page) => page.getByTestId('run-request-card')

// 다른 스펙이 같은 인스턴스에 남긴 봇 대화가 Inbox 의 Bot chats 구역과 레일의 수에 끼지 않게 한다(D654 - 그 수가 봇 대화의 기다림을 센다)
test.beforeEach(async ({ page }) => { await quietBotChats(page); await quietDecisions(page) })

test.describe('on an isolated mock server', () => {
  test.skip(!MOCK, 'Needs an isolated NABLA_MOCK=1 instance')

  test('a request waits as a card with the team, nodes, permissions, fingerprints and expiry, and nothing runs until Approve', async ({ page }) => {
    const seeded = await seed(page, 'card')
    try {
      const [taskId] = seeded.taskIds
      const stored = await (await seeded.admin.get(`/api/tasks/${taskId}`)).json()
      expect(stored).toMatchObject({ status: 'requested', source: { kind: 'run_request' }, runs: [] })
      await openInbox(page, 1)
      await expect(page.getByTestId('inbox-run-requests')).toContainText('Team runs to approve 1')
      await expect(card(page)).toBeVisible()
      await expect(card(page).getByRole('heading', { level: 3 })).toHaveText('Run request reviewer')      // 팀 이름 - id 와 다른, 사람이 읽는 이름
      await expect(card(page)).not.toContainText(seeded.teamId, { useInnerText: true })                            // 보이는 글(innerText)에는 팀 id 가 없다 - 접힌 Technical details 에 있다
      await expect(card(page).getByTestId('run-request-from')).toContainText('From Run request bot')                // 개인 에이전트의 이름 - 연결 id 가 아니다
      await expect(card(page).getByTestId('task-instructions')).toHaveText('Check the leads (1)')
      await expect(card(page)).toContainText('List the duplicates')
      // 승인이 이 요청 · 이 팀 판에 묶인다는 증거(지문 · 판 해시)는 지워지지 않고 접힌 Technical details 에 있다(D472)
      const technical = card(page).getByTestId('run-request-technical')
      await expect(technical.getByTestId('run-request-fingerprint')).toBeHidden()
      await technical.locator('summary').click()
      await expect(technical.getByTestId('run-request-fingerprint')).toHaveText(stored.fingerprint.slice(0, 12))
      await expect(technical.getByTestId('run-request-version')).toHaveText(seeded.baseVersion.slice(0, 12))
      await expect(technical).toContainText(seeded.teamId)
      await expect(technical).toContainText(seeded.conn)
      await expect(card(page).getByTestId('run-request-expiry')).toHaveText(/^Expires in 23 h \d+ min$/)
      const node = card(page).getByTestId('run-request-node')
      await expect(node).toHaveCount(1)
      await expect(node).toContainText('Reviewer')                                           // 역할 제목 - 노드 id(`reviewer`)가 아니다
      await expect(node).toContainText('Codex')                                              // 로스터의 이름 - id(`codex`)가 아니다
      await expect(node.getByTestId('run-request-permission')).toHaveText('Read-only')       // 권한을 안 적은 노드는 연결의 상한으로 채워져 보인다
      // 집행 표시는 서버가 계산한 값 그대로다
      const detail = await (await seeded.admin.get(`/api/tasks/${taskId}`)).json()
      const enforced = !detail.unenforced_nodes.includes('codex')
      await expect(node).toContainText(enforced ? 'Yes' : 'Not enforced')
      // 에이전트가 쓴 역할 지시는 글로만 보인다 - 마크업이 실행되지 않는다
      await card(page).getByText('Role instructions', { exact: false }).click()
      await expect(card(page).getByTestId('run-request-role-prompt')).toContainText('Review the work and report.')
      await expect(card(page).locator('img:not(.agent-face img)')).toHaveCount(0)        // 바깥 글이 그림이 되지 않는다 - 앱이 그린 보낸 이 얼굴만 있다
      expect(await page.evaluate(() => window.runRequestInjected)).toBeUndefined()
      await expectNeedsYouRow(page, 'needs-you-run-requests', '1 team run to approve')
      // 사람이 누르기 전에는 run 이 없다
      const again = await (await seeded.admin.get(`/api/tasks/${taskId}`)).json()
      expect(again.runs).toEqual([])
      expect(again.status).toBe('requested')
    } finally { await cleanup(seeded) }
  })

  test('Approve with sharing off starts the run from a browser session, records the choice and clears the card and the badge', async ({ page }) => {
    const seeded = await seed(page, 'approve')
    try {
      const [taskId] = seeded.taskIds
      await openInbox(page, 1)
      await expect(card(page)).toBeVisible()
      await expect(card(page).getByTestId('run-request-share')).toBeChecked()               // 기본 켬(Q-H)
      await card(page).getByTestId('run-request-share').uncheck()
      await card(page).getByRole('button', { name: 'Approve', exact: true }).click()
      await expect(page.getByTestId('inbox-run-requests')).toHaveCount(0)
      await expectNoNeedsYouRow(page, 'needs-you-run-requests')
      const task = await (await seeded.admin.get(`/api/tasks/${taskId}`)).json()
      expect(task.approval).toMatchObject({ state: 'approved', by: 'human', proof: 'session' })    // 토큰이 아니라 브라우저 세션
      expect(task.share_result).toBe(false)
      expect(task.runs).toHaveLength(1)
      // 시작된 Task 는 Inbox 에서 Handled 줄이고(D590) 출처와 공유 선택은 Tasks 의 상세가 보인다 - 격리 서버에는 앞 시험들의 닫힌 Task 가 남아 있어 줄을 Task id 로 찾는다
      const row = page.locator(`[data-testid="inbox-handled-row"][data-task-id="${taskId}"]`)
      await expect(row.getByTestId('inbox-handled-word')).toContainText('Approved')
      await row.getByRole('button', { name: 'Open in Tasks', exact: true }).click()
      const facts = page.getByTestId('task-detail-facts')
      await expect(facts).toContainText('From Run request bot')
      await expect(page.getByTestId('task-detail-status')).toHaveText(/Running|Done/)     // 날 상태(`running` · `completed`)가 아니라 낱말 - mock run 은 곧 끝날 수 있다
      await expect(facts).toContainText('Not shared with the agent')
    } finally { await cleanup(seeded) }
  })

  test('the node table shows the permission the run will really give and the declared one apart', async ({ page }) => {
    // 연결 상한 edits · 노드가 edits 를 적었다. plan 으로 청한 요청(기본)에서 그 노드는 plan 으로 돈다 - plan run 은 천장이다. edits 로 청하면 edits.
    const seeded = await seed(page, 'effective', { requests: 2, cap: 'edits', nodePermission: 'edits', permissions: ['plan', 'edits'] })
    try {
      await openInbox(page, 2)
      await expect(card(page)).toHaveCount(2)
      const planned = page.getByTestId('run-request-card').filter({ hasText: 'Check the leads (1)' })
      const edited = page.getByTestId('run-request-card').filter({ hasText: 'Check the leads (2)' })
      await expect(planned.getByTestId('run-request-permission')).toHaveText('Read-only')
      await expect(planned.getByTestId('run-request-declared')).toHaveText('Declared: Can edit files')
      await expect(edited.getByTestId('run-request-permission')).toHaveText('Can edit files')
      await expect(edited.getByTestId('run-request-declared')).toHaveCount(0)
    } finally { await cleanup(seeded) }
  })

  test('Open team shows the draft the agent saved in Studio', async ({ page }) => {
    const seeded = await seed(page, 'open')
    try {
      await openInbox(page, 1)
      await card(page).getByRole('button', { name: 'Open team', exact: true }).click()
      await expect(page.getByTestId('builder-studio')).toBeVisible()
      await expect(page.getByTestId('builder-studio')).toContainText('Reviewer')        // 역할 제목 - 그 팀의 노드가 캔버스에 열렸다
      await expect(page.getByTestId('inbox-tab')).toBeHidden()
    } finally { await cleanup(seeded) }
  })

  test('Approve with the default keeps result sharing on', async ({ page }) => {
    const seeded = await seed(page, 'shared')
    try {
      const [taskId] = seeded.taskIds
      await openInbox(page, 1)
      await card(page).getByRole('button', { name: 'Approve', exact: true }).click()
      await expect(card(page)).toHaveCount(0)
      const task = await (await seeded.admin.get(`/api/tasks/${taskId}`)).json()
      expect(task.share_result).toBe(true)
      expect(task.runs).toHaveLength(1)
    } finally { await cleanup(seeded) }
  })

  test('Reject sends the reason to the agent and Withdraw closes quietly, neither starts a run', async ({ page }) => {
    const seeded = await seed(page, 'decline', { requests: 2 })
    try {
      const [first, second] = seeded.taskIds
      await openInbox(page, 2)
      await expect(card(page)).toHaveCount(2)
      const rejected = page.getByTestId('run-request-card').filter({ hasText: 'Check the leads (1)' })
      await rejected.getByLabel('Reason for rejecting').fill('Not now, run it tomorrow')
      await rejected.getByRole('button', { name: 'Reject', exact: true }).click()
      await expect(card(page)).toHaveCount(1)
      const withdrawn = page.getByTestId('run-request-card').filter({ hasText: 'Check the leads (2)' })
      await withdrawn.getByRole('button', { name: 'Withdraw', exact: true }).click()
      await expect(card(page)).toHaveCount(0)
      const one = await (await seeded.admin.get(`/api/tasks/${first}`)).json()
      const two = await (await seeded.admin.get(`/api/tasks/${second}`)).json()
      expect(one).toMatchObject({ status: 'rejected', runs: [] })
      expect(one.approval.comment).toBe('Not now, run it tomorrow')
      expect(two).toMatchObject({ status: 'withdrawn', runs: [] })
    } finally { await cleanup(seeded) }
  })

  test('after the agent changes the team the card turns Approve off, the server refuses too, and Reject still works', async ({ page }) => {
    const seeded = await seed(page, 'changed')
    try {
      const [taskId] = seeded.taskIds
      await openInbox(page, 1)
      await expect(card(page).getByRole('button', { name: 'Approve', exact: true })).toBeEnabled()
      const resaved = await seeded.agent.post(`/api/connections/${seeded.conn}/teams`, { data: {
        request_id: 'save-2', team_id: seeded.teamId, base_version: seeded.baseVersion, team: team('A different instruction after the request.') } })
      expect(resaved.ok(), await resaved.text()).toBeTruthy()
      await page.reload()
      await decideLater(page, 1)                                                         // 새로 연 앱에서는 창이 다시 선다(미룸은 그 앱이 떠 있는 동안만이다)
      await openInboxView(page)
      await expect(card(page).getByTestId('run-request-stale')).toBeVisible()
      await expect(card(page).getByRole('button', { name: 'Approve', exact: true })).toBeDisabled()
      const late = await seeded.admin.post(`/api/tasks/${taskId}/approve`, { data: {} })
      expect(late.status()).toBe(409)                                                    // 화면과 서버가 같은 판정이다
      expect((await late.json()).detail).toContain('This team changed after the run was requested')
      expect((await (await seeded.admin.get(`/api/tasks/${taskId}`)).json()).runs).toEqual([])
    } finally { await cleanup(seeded) }
  })
})

// ── 스텁 (서버로 만들기 어려운 상태) ─────────────────────────────────────────────────────────────────
const TEAM = 'grok-leads-reviewer'
const SHA = (n) => String(n).repeat(64).slice(0, 64)

function runRequest(over = {}) {
  return {
    id: 'task_' + '1'.repeat(32), connection: 'grok-bot-test', service: 'grok-bot', status: 'requested', source: { kind: 'run_request' },
    assignee: { team_id: TEAM }, permission: 'plan', workspace_ref: null, workspace: null,
    brief: { task: 'Check the leads', context: 'From the 9am routine', completion_criteria: ['List the duplicates'] },
    approval: { state: 'pending' }, runs: [], fingerprint: 'abcdef012345' + SHA(7).slice(12), team_version: '0123456789ab' + SHA(8).slice(12),
    expires_at: new Date(Date.now() + 90.5 * 60_000).toISOString(), share_result: true,
    created_at: new Date().toISOString(), updated_at: new Date().toISOString(), ...over,
  }
}

function detailOf(task, view = {}, extra = {}) {
  return {
    ...task, unenforced_nodes: [],
    run_request_view: { team_id: TEAM, team_version: task.team_version, team_version_now: task.team_version, team_changed: false,
      expires_at: task.expires_at, share_result: task.share_result, team_name: 'Grok leads reviewer',
      nodes: [{ id: 'reviewer', kind: 'agent', agent: 'codex', pool: [], permission: 'plan', declared: 'plan', role: 'Reviewer', role_prompt: ROLE_PROMPT, role_prompt_truncated: false }],
      ...view },
    // 노드마다 돌 모델 · 강도(시작 승인과 같은 꼴) - 모델은 넘기지 않아 그 CLI 의 기본으로 돈다
    start_view: { target: { kind: 'team', id: TEAM, name: 'Grok leads reviewer' },
      nodes: [{ id: 'reviewer', agent_id: 'codex', agent_name: 'Codex', specialized: false, base_name: null, model: null, effort: 'high', permission: 'plan' }],
      requested: { model: null, effort: null }, workspace: null, requester: { connection: task.connection, service: task.service, kind: 'personal' },
      expires_at: task.expires_at },
    ...extra,
  }
}

/** 목록 · 개수 · 상세를 스텁한다. `state.tasks` 와 `state.details` 를 시험이 바꿀 수 있다. `state.onDetail` 은 상세 응답 앞에서 기다리게 하고(읽기를 붙잡는다),
 *  `state.requestedTotal` · `state.runRequestsTotal` 은 시작 전 목록 응답의 전체 개수를 고쳐 쓴다(목록이 최근 200건에서 잘린 서버를 흉내 낸다).
 *  `state.unauthorized` 는 상세를 401 로 답하고, `state.stallAuth` 가 함께 서 있으면 그 뒤의 로그인 확인은 끝내 안 끝난다(`holdAuthStatus` 가 붙잡는다). */
async function stubTasks(page, state) {
  await page.request.post('/api/auth/login', { data: { token: readToken() } })
  await page.route('**/api/inbox/reports?*', (route) => route.fulfill({ json: { reports: [], total: 0 } }))
  await page.route('**/api/personal-agents', (route) => route.fulfill({ json: { personal_agents: state.agents ?? [] } }))
  await page.route('**/api/tasks?*', (route) => {
    const params = new URL(route.request().url()).searchParams
    const want = params.get('status')
    const from = params.get('source')                                                    // 서버의 출처 거름(chat 이 기본 출처다)
    const rows = state.tasks.filter((t) => (!want || t.status === want) && (!from || (t.source?.kind ?? 'chat') === from))
    const waiting = want === 'requested'
    const runs = rows.filter((t) => t.source?.kind === 'run_request').length
    return route.fulfill({ json: { tasks: rows.slice(0, Number(params.get('limit')) || 50),
      total: waiting ? state.requestedTotal ?? rows.length : rows.length,
      run_requests: waiting ? state.runRequestsTotal ?? runs : runs } })
  })
  await page.route(/\/api\/tasks\/task_[0-9a-f]+$/, async (route) => {
    const id = new URL(route.request().url()).pathname.split('/').pop()
    if (state.onDetail) await state.onDetail()
    const doc = state.details?.[id]
    try {
      if (state.unauthorized) {                                                         // 401: 화면이 로그인 확인(`/api/auth/status`)을 거친다
        if (state.stallAuth) state.holdAuth = true                                      // 그 확인이 멈춘 서버를 흉내 낸다(`holdAuthStatus`)
        return await route.fulfill({ status: 401, json: { detail: 'Authentication required' } })
      }
      if (state.detailError) return await route.fulfill({ status: 500, json: { detail: state.detailError } })
      return await route.fulfill(doc ? { json: doc } : { status: 404, json: { detail: 'Task not found' } })
    } catch { /* 페이지가 이 읽기를 끊었다(시간 제한 · 정리) */ }
  })
}

/** 공유된 로그인 확인(`/api/auth/status`)을 붙잡는다: `state.holdAuth` 가 서면 그 응답이 끝내 안 온다(멈춘 서버). 앱이 처음 뜰 때의 확인은 지나가게 두려고 `holdAuth` 는 상세가 401 을
 *  받을 때(`state.stallAuth`)만 선다. 돌려주는 함수가 붙잡은 응답을 `authenticated: true` 로 풀어 준다. */
async function holdAuthStatus(page, state) {
  state.held = []
  await page.route('**/api/auth/status', (route) => {
    if (!state.holdAuth) return route.fallback()
    state.held.push(route)
  })
  return () => Promise.all(state.held.splice(0).map((route) => route.fulfill({ json: { authenticated: true } }).catch(() => {})))
}

test.describe('with a stubbed API', () => {
  test('the card renders the stubbed request, shows the agent and expiry, and the share box starts on', async ({ page }) => {
    const task = runRequest()
    const state = { tasks: [task], details: { [task.id]: detailOf(task, {}, { unenforced_nodes: ['codex'], permission_note: 'On the nodes in unenforced_nodes the task\'s permission is not enforced' }) },
      agents: [{ id: 'grok', name: 'Grok Bot', connection: task.connection, duties: [] }] }
    await stubTasks(page, state)
    await openInbox(page, 1)
    await expect(card(page)).toBeVisible()
    await expect(card(page)).toContainText('From Grok Bot')
    await expect(card(page).getByRole('heading', { level: 3 })).toHaveText('Grok leads reviewer')
    for (const said of ['Source', 'Assignee']) await expect(card(page).getByText(said, { exact: true })).toHaveCount(0)   // 머리가 이미 말한다 - 되풀이하지 않는다
    await expect(card(page).getByTestId('run-request-expiry')).toHaveText(/^Expires in 1 h (29|30) min$/)
    await card(page).getByTestId('run-request-technical').locator('summary').click()               // 지문 · 판 해시 · 팀 id 는 접힌 Technical details 에 있다
    await expect(card(page).getByTestId('run-request-fingerprint')).toHaveText('abcdef012345')
    await expect(card(page).getByTestId('run-request-version')).toHaveText('0123456789ab')
    await expect(card(page).getByTestId('run-request-technical')).toContainText(TEAM)
    await expect(card(page).getByTestId('run-request-node')).toContainText('Not enforced')
    await expect(card(page).getByTestId('run-request-model')).toHaveText('CLI default')                          // 노드마다 돌 모델 · 강도
    await expect(card(page).getByTestId('run-request-effort')).toHaveText('High')
    await expect(card(page).getByTestId('task-permission-note')).toContainText('permission is not enforced')
    await expect(card(page).getByTestId('task-permission-note')).not.toContainText('unenforced_nodes')       // 날 이름(`unenforced_nodes`)은 화면에 없다
    await expect(card(page).getByTestId('run-request-share')).toBeChecked()
    await expect(card(page)).toContainText('Share the result summary with Grok Bot')
    // 같은 Task 는 접힌 Tasks 목록에 두 번 그려지지 않는다
    await expect(page.getByTestId('inbox-task')).toHaveCount(0)
    await expect(page.getByTestId('inbox-tab')).not.toContainText('Showing the latest')
  })

  test('the exact expiry and what the approval covers stay folded until the person opens Technical details', async ({ page }) => {
    const task = runRequest({ expires_at: new Date(Date.now() + 23.5 * 3600_000).toISOString() })                 // 내일 만료 - 날짜만으로는 언제인지 모른다
    await stubTasks(page, { tasks: [task], details: { [task.id]: detailOf(task) } })
    await openInbox(page, 1)
    await expect(card(page).getByTestId('run-request-expiry')).toHaveText(/^Expires in 23 h (29|30) min$/)
    const folded = [card(page).getByTestId('run-request-expires-at'), card(page).getByText('Approval covers this team version only.')]
    for (const line of folded) await expect(line).toBeHidden()
    await card(page).getByTestId('run-request-technical').locator('summary').press('Enter')                       // 포인터 없이도 열린다
    for (const line of folded) await expect(line).toBeVisible()
    const at = new Date(task.expires_at)
    await expect(folded[0]).toHaveText(new RegExp(`^${at.getMonth() + 1}/${at.getDate()}, \\d{2}:${String(at.getMinutes()).padStart(2, '0')}$`))
  })

  test('a run request from the chat engine names the engine agent and its thread title, and the window says who asked', async ({ page }) => {
    // 채팅 엔진의 팀 실행 요청(D655) - 엔진 연결에는 개인 에이전트가 없다. 카드와 승인 창은 요청자 칸(`requester`)으로 요청한 엔진 에이전트(사람 말 이름 `agent_name`)와
    // 그 스레드의 제목(백엔드가 요청자 칸에 적는 `thread_title`, D657)을 말한다. 스레드 id(UUID)는 접힌 Technical details 에만 있다
    const thread = '6f1c2a9e-1b2c-4d3e-8f90-a1b2c3d4e5f6'
    const task = runRequest({ connection: 'chat-engine', service: 'other',
      requester: { kind: 'engine', agent: 'reviewer', agent_name: 'Code reviewer', thread, thread_title: 'Ship the billing fix', instance: 'nabla-reviewer' } })
    await stubTasks(page, { tasks: [task], details: { [task.id]: detailOf(task) } })
    await page.goto('/')
    const window = page.getByTestId('start-approval-window')
    await expect(window.getByTestId('start-requester')).toHaveText('Code reviewer in Chat, in “Ship the billing fix”')
    await expect(window).not.toContainText(thread)
    await decideLater(page, 1)
    // Inbox 는 레일 밖이다(D660) - 엔진이 없는 이 인스턴스에서는 팔레트가 전체 화면의 Inbox 를 연다
    await openInboxView(page)
    await expect(page.getByTestId('inbox-tab')).toBeVisible()
    await expect(card(page).getByTestId('run-request-from')).toContainText('From Code reviewer in Chat, in “Ship the billing fix”')
    await expect(card(page)).toContainText('Share the result summary with Code reviewer in Chat')
    await expect(card(page).getByTestId('run-request-thread')).toBeHidden()                         // id 는 접힌 칸 안이다
    await card(page).getByTestId('run-request-technical').locator('summary').click()
    await expect(card(page).getByTestId('run-request-thread')).toHaveText(thread)
  })

  test('an engine run request without a thread title names an engine thread instead of its id', async ({ page }) => {
    const thread = '0d2b9a4c-7e11-4c52-9a0f-5b6c7d8e9f01'
    const task = runRequest({ connection: 'chat-engine', service: 'other',
      requester: { kind: 'engine', agent: 'basic:claudeAgent', agent_name: 'Claude', thread, thread_title: null, instance: 'claudeAgent' } })
    await stubTasks(page, { tasks: [task], details: { [task.id]: detailOf(task) } })
    await page.goto('/')
    await expect(page.getByTestId('start-approval-window').getByTestId('start-requester')).toHaveText('Claude in Chat, in an engine thread')
    await decideLater(page, 1)
    await openInboxView(page)
    await expect(card(page).getByTestId('run-request-from')).toContainText('From Claude in Chat, in an engine thread')
    await expect(card(page).locator('header')).not.toContainText(thread)
  })

  test('Approve sends share_result true by default and false when unchecked, and Reject sends the reason', async ({ page }) => {
    const first = runRequest({ id: 'task_' + '2'.repeat(32) })
    const second = runRequest({ id: 'task_' + '3'.repeat(32), brief: { task: 'Second request', context: '', completion_criteria: [] } })
    const state = { tasks: [first, second], details: { [first.id]: detailOf(first), [second.id]: detailOf(second) } }
    await stubTasks(page, state)
    const posts = []
    for (const [task, verb] of [[first, 'approve'], [second, 'approve'], [first, 'reject'], [second, 'reject']]) {
      await page.route(`**/api/tasks/${task.id}/${verb}`, (route) => {
        posts.push({ id: task.id, verb, body: route.request().postDataJSON() })
        task.status = verb === 'approve' ? 'running' : 'rejected'
        task.approval = { state: verb === 'approve' ? 'approved' : 'rejected', by: 'human' }
        return route.fulfill({ json: task })
      })
    }
    await openInbox(page, 2)
    const one = page.getByTestId('run-request-card').filter({ hasText: 'Check the leads' })
    await one.getByRole('button', { name: 'Approve', exact: true }).click()
    await expect(page.getByTestId('run-request-card')).toHaveCount(1)
    const two = page.getByTestId('run-request-card').filter({ hasText: 'Second request' })
    await two.getByTestId('run-request-share').uncheck()
    await two.getByRole('button', { name: 'Approve', exact: true }).click()
    await expect(page.getByTestId('run-request-card')).toHaveCount(0)
    expect(posts).toEqual([
      { id: first.id, verb: 'approve', body: { share_result: true } },
      { id: second.id, verb: 'approve', body: { share_result: false } },
    ])
  })

  // 보드 줄의 revision(D609 A안) - 카드도 상세가 실은 값을 승인 · 거절에 싣는다. 409 + `revision` 이면 상세를 다시 읽고 말한다. 멈춤은 싣지 않는다
  test('the card carries the detail revision, and a stale answer reloads the detail and says so', async ({ page }) => {
    const task = runRequest({ id: 'task_' + '5'.repeat(32) })
    let reads = 0
    const state = { tasks: [task], details: { [task.id]: { ...detailOf(task), board: { revision: 'a'.repeat(16) } } }, onDetail: () => { reads += 1 } }
    await stubTasks(page, state)
    const posts = []
    let stale = true
    await page.route(`**/api/tasks/${task.id}/approve`, (route) => {
      posts.push(route.request().postDataJSON())
      if (stale) return route.fulfill({ status: 409, json: { detail: 'This task changed since you opened it. Reload it and try again.', revision: 'd'.repeat(16) } })
      task.status = 'running'
      return route.fulfill({ json: task })
    })
    await openInbox(page, 1)
    const approve = card(page).getByRole('button', { name: 'Approve', exact: true })
    await expect(approve).toBeEnabled()
    const before = reads
    state.details[task.id] = { ...detailOf(task), board: { revision: 'd'.repeat(16) } }
    await approve.click()
    await expect(card(page)).toContainText("This request changed since you opened it. It has been reloaded, so check it and try again.")
    await expect.poll(() => reads).toBeGreaterThan(before)
    stale = false
    await expect(approve).toBeEnabled()
    await approve.click()
    await expect(page.getByTestId('run-request-card')).toHaveCount(0)
    expect(posts).toEqual([{ share_result: true, base_revision: 'a'.repeat(16) }, { share_result: true, base_revision: 'd'.repeat(16) }])
  })

  test('Reject sends the typed reason and nothing when it is empty', async ({ page }) => {
    const task = runRequest({ id: 'task_' + '4'.repeat(32) })
    const state = { tasks: [task], details: { [task.id]: detailOf(task) } }
    await stubTasks(page, state)
    const bodies = []
    await page.route(`**/api/tasks/${task.id}/reject`, (route) => {
      bodies.push(route.request().postDataJSON())
      task.status = 'rejected'
      return route.fulfill({ json: task })
    })
    await openInbox(page, 1)
    await card(page).getByLabel('Reason for rejecting').fill('  Too broad for the plan permission  ')
    await card(page).getByRole('button', { name: 'Reject', exact: true }).click()
    await expect(card(page)).toHaveCount(0)
    expect(bodies).toEqual([{ comment: 'Too broad for the plan permission' }])
  })

  test('a changed team or an expired request turns Approve off but keeps Reject and Withdraw', async ({ page }) => {
    const changed = runRequest({ id: 'task_' + '5'.repeat(32), brief: { task: 'Changed team', context: '', completion_criteria: [] } })
    const expired = runRequest({ id: 'task_' + '6'.repeat(32), brief: { task: 'Expired request', context: '', completion_criteria: [] },
      expires_at: new Date(Date.now() - 60_000).toISOString() })
    const state = { tasks: [changed, expired], details: {
      [changed.id]: detailOf(changed, { team_changed: true, team_version_now: SHA(9) }), [expired.id]: detailOf(expired, {}, { start_view: undefined }) } }
    await stubTasks(page, state)
    await openInbox(page, 2)
    const stale = page.getByTestId('run-request-card').filter({ hasText: 'Changed team' })
    await expect(stale.getByTestId('run-request-stale')).toHaveText("The team changed after this request, so it can't be approved.")
    await expect(stale.getByRole('button', { name: 'Approve', exact: true })).toBeDisabled()
    await expect(stale.getByRole('button', { name: 'Reject', exact: true })).toBeEnabled()
    await expect(stale.getByRole('button', { name: 'Withdraw', exact: true })).toBeEnabled()
    const late = page.getByTestId('run-request-card').filter({ hasText: 'Expired request' })
    await expect(late.getByTestId('run-request-expiry')).toHaveText('Expired')
    await expect(late.getByRole('button', { name: 'Approve', exact: true })).toBeDisabled()
    await expect(late.getByRole('button', { name: 'Withdraw', exact: true })).toBeEnabled()
    await expect(late.getByTestId('run-request-model')).toHaveText('—')                 // 모델 · 강도를 말하지 않는 옛 서버 - 모른다고 그린다(기본이라고 지어내지 않는다)
    await expect(late.getByTestId('run-request-effort')).toHaveText('—')
  })

  test('a team that cannot be read or a failed detail read keeps Approve off and says why', async ({ page }) => {
    const unreadable = runRequest({ id: 'task_' + '7'.repeat(32), brief: { task: 'Unreadable team', context: '', completion_criteria: [] } })
    const state = { tasks: [unreadable], details: { [unreadable.id]: detailOf(unreadable, { nodes: null }) } }       // 판은 그대로인데 노드를 못 읽는다 - 이 조건만으로 막혀야 한다
    await stubTasks(page, state)
    await openInbox(page, 1)
    await expect(card(page)).toContainText('The team could not be read')
    await expect(card(page).getByTestId('run-request-stale')).toHaveCount(0)
    await expect(card(page).getByRole('button', { name: 'Approve', exact: true })).toBeDisabled()
    state.detailError = 'Could not read the task'
    state.details = {}
    await page.reload()
    await decideLater(page, 1)
    await openInboxView(page)
    await expect(card(page).getByTestId('run-request-load-error')).toHaveText("Couldn't load this request")
    await expect(card(page)).toContainText('Could not read the task')                      // 서버 원문은 접힌 Details 안에 그대로 있다
    await expect(card(page).getByRole('button', { name: 'Approve', exact: true })).toBeDisabled()
    await expect(card(page).getByRole('button', { name: 'Reject', exact: true })).toBeEnabled()
  })

  test('a request the server closed while the card is open says so and offers no decision', async ({ page }) => {
    const task = runRequest({ id: 'task_' + 'd'.repeat(32) })
    const closed = { ...task, status: 'withdrawn', approval: { state: 'withdrawn', by: 'system', reason: 'expired' } }
    const state = { tasks: [task], details: { [task.id]: detailOf(closed) } }              // 목록은 아직 열린 모양이고 상세가 먼저 닫힌 것을 본다
    await stubTasks(page, state)
    await openInbox(page, 1)
    await expect(card(page).getByTestId('run-request-closed')).toContainText('no longer waiting (expired)')     // 상태는 낱말이다 - 승인 없이 기한이 지난 요청은 Expired
    await expect(card(page).getByTestId('closed-reason')).toHaveText('This request expired before anyone approved it.')
    for (const name of ['Approve', 'Reject', 'Withdraw']) await expect(card(page).getByRole('button', { name, exact: true })).toBeDisabled()
  })

  test('a details read that fails after a good one turns Approve off until a read succeeds again', async ({ page }) => {
    await page.clock.install()
    const task = runRequest({ id: 'task_' + '0'.repeat(32) })
    const state = { tasks: [task], details: { [task.id]: detailOf(task) } }
    await stubTasks(page, state)
    await openInbox(page, 1)
    const approve = card(page).getByRole('button', { name: 'Approve', exact: true })
    await expect(approve).toBeEnabled()
    state.detailError = 'Could not read the task'
    await page.clock.runFor(10_500)                                                      // 다음 상세 읽기 - 실패한다
    await expect(card(page).getByTestId('run-request-load-error')).toHaveText("Couldn't load this request")
    await expect(approve).toBeDisabled()                                                 // 낡았을 수 있는 화면으로는 승인하지 못한다
    await expect(card(page).getByRole('button', { name: 'Reject', exact: true })).toBeEnabled()
    state.detailError = null
    await page.clock.runFor(10_500)
    await expect(card(page).getByTestId('run-request-load-error')).toHaveCount(0)
    await expect(approve).toBeEnabled()
  })

  test('once a decision is accepted the card locks even if the list has not changed yet', async ({ page }) => {
    await page.clock.install()
    await page.clock.pauseAt(new Date())                                                 // 폴링이 목록을 먼저 고쳐 주지 못하게
    const task = runRequest({ id: 'task_' + 'a1'.repeat(16) })
    const state = { tasks: [task], details: { [task.id]: detailOf(task) } }
    await stubTasks(page, state)
    let posts = 0
    await page.route(`**/api/tasks/${task.id}/reject`, (route) => {
      posts += 1
      return route.fulfill({ json: { ...task, status: 'rejected' } })                    // 목록 스텁은 그대로 requested 를 돌려준다
    })
    await openInbox(page, 1)
    await card(page).getByRole('button', { name: 'Reject', exact: true }).click()
    await expect(card(page).getByTestId('run-request-sent')).toBeVisible()
    // 단추 이름이 `Rejecting…` 에서 `Reject` 로 돌아왔다 = 목록 다시 읽기까지 끝나 진행 중 표시(busy)가 풀렸다. 그 뒤에도 잠겨 있어야 한다.
    await expect(card(page).getByRole('button', { name: 'Reject', exact: true })).toBeDisabled()
    for (const name of ['Approve', 'Withdraw']) await expect(card(page).getByRole('button', { name, exact: true })).toBeDisabled()
    await expect(card(page).getByTestId('run-request-share')).toBeDisabled()
    expect(posts).toBe(1)
  })

  test('returning to the Inbox does not enable Approve from cached details before the fresh read finishes', async ({ page }) => {
    const task = runRequest({ id: 'task_' + 'c3'.repeat(16) })
    const state = { tasks: [task], details: { [task.id]: detailOf(task) } }
    await stubTasks(page, state)
    await openInbox(page, 1)
    const approve = card(page).getByRole('button', { name: 'Approve', exact: true })
    await expect(approve).toBeEnabled()
    await page.getByRole('button', { name: 'Chat', exact: true }).click()                // Inbox 가 숨는다 - 카드는 들고 있던 상세와 함께 남는다
    state.details[task.id] = detailOf(task, { team_changed: true })                      // 그 사이 에이전트가 팀을 바꿨다
    let release
    const held = new Promise((resolve) => { release = resolve })
    state.onDetail = () => held                                                          // 다시 보일 때의 첫 읽기를 붙잡아 둔다
    await openInboxView(page)
    await expect(approve).toBeDisabled()                                                 // 낡은 상세로 승인을 켜 두지 않는다
    release()
    await expect(card(page).getByTestId('run-request-stale')).toBeVisible()
    await expect(approve).toBeDisabled()
  })

  test('a details read slower than the refresh interval is still shown and reads never overlap', async ({ page }) => {
    await page.clock.install()
    const task = runRequest({ id: 'task_' + 'd4'.repeat(16) })
    const state = { tasks: [task], details: { [task.id]: detailOf(task) } }
    const gates = []
    await stubTasks(page, state)
    await page.goto('/')
    await decideLater(page, 1)
    state.onDetail = () => new Promise((resolve) => gates.push(resolve))                 // 이제부터 모든 상세 응답을 붙잡는다 - 미룬 승인 창의 읽기는 세지 않고 카드의 읽기만 잰다
    await openInboxView(page)
    await expect.poll(() => gates.length).toBeGreaterThan(0)
    const started = gates.length                                                         // 개발 서버의 StrictMode 는 첫 효과의 읽기를 하나 더 띄울 수 있다
    await page.clock.runFor(12_000)                                                      // 읽기 주기(10초)는 넘기고 읽기 시간 제한(15초)은 안 넘긴다 - 응답은 아직 안 왔다
    expect(gates.length).toBe(started)                                                   // 끝나지 않은 읽기 위에 새 읽기를 겹치지 않는다
    for (const release of gates.splice(0, started)) release()                            // 처음 읽기들의 응답이 이제 도착한다
    await expect(card(page).getByTestId('run-request-nodes')).toBeVisible()              // 주기보다 늦게 와도 버려지지 않는다
  })

  test('an approval card beyond the latest 200 tasks is counted once and the finished tasks stay out of the to-do list', async ({ page }) => {
    const pending = runRequest({ id: 'task_' + 'e5'.repeat(16), brief: { task: 'Old pending request', context: '', completion_criteria: [] } })
    const done = Array.from({ length: 200 }, (_, i) => ({ id: 'task_' + i.toString(16).padStart(32, '0'), connection: 'desktop-test', service: 'claude',
      status: 'completed', assignee: { agent_id: 'codex' }, permission: 'plan', brief: { task: `Finished ${i}` }, runs: [], approval: { state: 'auto' } }))
    // 일반 목록은 최근 200건뿐이고 오래된 대기 요청은 그 밖이다(총수는 201). 카드는 시작 전 목록에서 온다
    const state = { tasks: [...done, pending], details: { [pending.id]: detailOf(pending) } }
    await stubTasks(page, state)
    await openInbox(page, 1)
    await expect(page.getByTestId('inbox-run-requests')).toContainText('Team runs to approve 1')
    // 끝난 Task 는 사람이 할 일이 아니다 - `Tasks` 목록에 없고 Handled 줄(최근 다섯)이다. 진행 · 결과는 Tasks 에서 이어진다(D590)
    await expect(page.getByTestId('inbox-tasks')).toHaveCount(0)
    await expect(page.getByTestId('inbox-task')).toHaveCount(0)
    await expect(page.getByTestId('inbox-handled-row')).toHaveCount(5)
  })

  test('a truncated approval list says so and shows the full count', async ({ page }) => {
    const rows = [runRequest({ id: 'task_' + 'f6'.repeat(16) }),
      runRequest({ id: 'task_' + 'a7'.repeat(16), brief: { task: 'Second request', context: '', completion_criteria: [] } })]
    const state = { tasks: rows, requestedTotal: 7, runRequestsTotal: 7, details: Object.fromEntries(rows.map((r) => [r.id, detailOf(r)])) }
    await stubTasks(page, state)
    await openInbox(page, 2)
    await expect(page.getByTestId('inbox-run-requests')).toContainText('Team runs to approve 7')
    await expect(page.getByTestId('run-requests-truncated')).toHaveText('Showing the latest 2 of 7')
    await expect(card(page)).toHaveCount(2)
    await expectNeedsYouRow(page, 'needs-you-run-requests', '7 team runs to approve')
  })

  test('a details read that never finishes is cut off, says so and recovers on the next read', async ({ page }) => {
    await page.clock.install()
    const task = runRequest({ id: 'task_' + 'b8'.repeat(16) })
    const stalled = []
    const state = { tasks: [task], details: { [task.id]: detailOf(task) }, stall: true }
    state.onDetail = () => (state.stall ? new Promise((resolve) => stalled.push(resolve)) : undefined)    // 읽기가 끝내 안 끝난다
    const cut = []
    page.on('requestfailed', (req) => { if (req.url().endsWith(`/api/tasks/${task.id}`)) cut.push(req.failure()?.errorText) })
    await stubTasks(page, state)
    await openInbox(page, 1)
    await expect(card(page).getByText('Loading team…')).toBeVisible()
    await expect(card(page).getByRole('button', { name: 'Approve', exact: true })).toBeDisabled()
    const before = cut.length                                                            // 미룬 승인 창이 닫히며 끊은 제 읽기는 세지 않는다
    await page.clock.runFor(16_000)                                                      // 읽기 시간 제한(15초)을 넘긴다
    await expect(card(page).getByTestId('run-request-load-error')).toHaveText('Loading this request took too long. Trying again…')
    await expect.poll(() => cut.length).toBeGreaterThan(before)                          // 응답을 무시한 것이 아니라 요청을 끊었다(ERR_ABORTED)
    state.stall = false
    await page.clock.runFor(10_500)                                                      // 끊긴 뒤 쉬는 시간(10초)이 지나면 다시 읽는다
    await expect(card(page).getByTestId('run-request-nodes')).toBeVisible()
    await expect(card(page).getByRole('button', { name: 'Approve', exact: true })).toBeEnabled()
    stalled.forEach((release) => release())                                              // 붙잡힌 핸들러를 풀어 준다(이미 끊긴 요청이다)
  })

  test('a refresh that never finishes turns Approve off once it is cut off and the next read restores it', async ({ page }) => {
    await page.clock.install()
    const task = runRequest({ id: 'task_' + 'b9'.repeat(16) })
    const stalled = []
    const state = { tasks: [task], details: { [task.id]: detailOf(task) }, stall: false }
    state.onDetail = () => (state.stall ? new Promise((resolve) => stalled.push(resolve)) : undefined)
    await stubTasks(page, state)
    await openInbox(page, 1)
    const approve = card(page).getByRole('button', { name: 'Approve', exact: true })
    await expect(approve).toBeEnabled()
    state.stall = true
    await page.clock.runFor(10_500)                                                      // 다음 읽기가 시작되고 끝나지 않는다
    await page.clock.runFor(16_000)                                                      // 읽기 시간 제한을 넘긴다
    await expect(card(page).getByTestId('run-request-load-error')).toBeVisible()
    await expect(approve).toBeDisabled()                                                 // 낡았을 수 있는 화면으로는 승인하지 못한다
    await expect(card(page).getByRole('button', { name: 'Reject', exact: true })).toBeEnabled()
    state.stall = false
    await page.clock.runFor(10_500)
    await expect(card(page).getByTestId('run-request-load-error')).toHaveCount(0)
    await expect(approve).toBeEnabled()
    stalled.forEach((release) => release())
  })

  test('a read that got a 401 and then waits on a sign-in check that never answers is cut off too, and the check itself is left running', async ({ page }) => {
    await page.clock.install()
    const task = runRequest({ id: 'task_' + 'bb'.repeat(16) })
    const state = { tasks: [task], details: { [task.id]: detailOf(task) }, unauthorized: true, stallAuth: true }
    const releaseAuth = await holdAuthStatus(page, state)
    const failed = []
    page.on('requestfailed', (req) => { if (req.url().includes('/api/auth/status')) failed.push(req.failure()?.errorText) })
    await stubTasks(page, state)
    await openInbox(page, 1)
    await expect(card(page).getByText('Loading team…')).toBeVisible()
    await expect.poll(() => state.held.length).toBeGreaterThan(0)                        // 읽기는 401 로 끝났고 로그인 확인이 시작됐지만 응답이 안 온다
    await page.clock.runFor(16_000)                                                      // 읽기 시간 제한(15초) - 끊을 `fetch` 가 이미 없는데도 읽기가 풀려야 한다
    await expect(card(page).getByTestId('run-request-load-error')).toHaveText('Loading this request took too long. Trying again…')
    await expect(card(page).getByRole('button', { name: 'Approve', exact: true })).toBeDisabled()
    expect(failed).toEqual([])                                                           // 공유된 확인은 취소되지 않았다 - 이 호출만 기다리기를 그만뒀다
    state.unauthorized = false
    state.holdAuth = false
    await page.clock.runFor(10_500)                                                      // 끊긴 뒤 쉬는 시간이 지나면 다시 읽는다
    await expect(card(page).getByTestId('run-request-nodes')).toBeVisible()
    await expect(card(page).getByRole('button', { name: 'Approve', exact: true })).toBeEnabled()
    await releaseAuth()
  })

  test('a refresh that got a 401 and waits on a sign-in check that never answers turns Approve off once it is cut off', async ({ page }) => {
    await page.clock.install()
    const task = runRequest({ id: 'task_' + 'bc'.repeat(16) })
    const state = { tasks: [task], details: { [task.id]: detailOf(task) }, stallAuth: true }
    const releaseAuth = await holdAuthStatus(page, state)
    await stubTasks(page, state)
    await openInbox(page, 1)
    const approve = card(page).getByRole('button', { name: 'Approve', exact: true })
    await expect(approve).toBeEnabled()
    state.unauthorized = true                                                            // 다음 읽기는 401 을 받고 로그인 확인이 멈춘다
    await page.clock.runFor(10_500)
    await expect.poll(() => state.held.length).toBeGreaterThan(0)
    await page.clock.runFor(16_000)                                                      // 읽기 시간 제한을 넘긴다
    await expect(card(page).getByTestId('run-request-load-error')).toBeVisible()
    await expect(approve).toBeDisabled()                                                 // 낡았을 수 있는 화면으로는 승인하지 못한다
    await expect(card(page).getByRole('button', { name: 'Reject', exact: true })).toBeEnabled()
    state.unauthorized = false
    state.holdAuth = false
    await page.clock.runFor(10_500)
    await expect(card(page).getByTestId('run-request-load-error')).toHaveCount(0)
    await expect(approve).toBeEnabled()
    await releaseAuth()
  })

  test('leaving the Inbox stops waiting for a sign-in check that never answers, leaves the check running and reads nothing again', async ({ page }) => {
    await page.clock.install()
    const task = runRequest({ id: 'task_' + 'bd'.repeat(16) })
    const state = { tasks: [task], details: { [task.id]: detailOf(task) }, unauthorized: true, stallAuth: true }
    const releaseAuth = await holdAuthStatus(page, state)
    const failed = []
    const errors = []
    let reads = 0
    page.on('requestfailed', (req) => { if (req.url().includes('/api/auth/status')) failed.push(req.failure()?.errorText) })
    page.on('pageerror', (err) => errors.push(err.message))
    page.on('request', (req) => { if (req.method() === 'GET' && new URL(req.url()).pathname === `/api/tasks/${task.id}`) reads += 1 })
    await stubTasks(page, state)
    await openInbox(page, 1)
    await expect.poll(() => state.held.length).toBeGreaterThan(0)
    await page.getByRole('button', { name: 'Chat', exact: true }).click()               // Inbox 가 숨는다 - 효과가 정리된다
    const hidden = reads
    await page.clock.runFor(25_000)                                                      // 읽기 주기(10초)를 두 번 넘긴다
    expect(reads).toBe(hidden)
    expect(failed).toEqual([])                                                           // 정리가 공유된 확인을 취소하지 않았다
    state.unauthorized = false
    state.holdAuth = false
    await releaseAuth()                                                                  // 멈췄던 확인이 늦게 끝나도
    await page.clock.runFor(25_000)
    expect(reads).toBe(hidden)                                                           // 아무것도 다시 읽지 않고
    expect(errors).toEqual([])                                                           // 늦은 응답이 오류를 내지도 않는다
  })

  test('a 401 whose sign-in check answers shows the error and the next read restores the card', async ({ page }) => {
    await page.clock.install()
    const task = runRequest({ id: 'task_' + 'be'.repeat(16) })
    const state = { tasks: [task], details: { [task.id]: detailOf(task) }, unauthorized: true }   // 로그인 확인은 막지 않는다(세션이 살아 있다)
    await stubTasks(page, state)
    await openInbox(page, 1)
    await expect(card(page).getByTestId('run-request-load-error')).toHaveText("Couldn't load this request — sign in again")      // 401 은 고정 문구 - 서버 글(`Authentication required`)은 접힌 Details 안에 있다
    await expect(card(page).getByRole('button', { name: 'Approve', exact: true })).toBeDisabled()
    state.unauthorized = false
    await page.clock.runFor(10_500)
    await expect(card(page).getByTestId('run-request-load-error')).toHaveCount(0)
    await expect(card(page).getByRole('button', { name: 'Approve', exact: true })).toBeEnabled()
  })

  test('a waiting run request older than 200 other waiting tasks still gets its card', async ({ page }) => {
    const pending = runRequest({ id: 'task_' + 'c9'.repeat(16), brief: { task: 'Oldest waiting request', context: '', completion_criteria: [] } })
    const others = Array.from({ length: 200 }, (_, i) => ({ id: 'task_' + (i + 1).toString(16).padStart(32, '0'), connection: 'desktop-test', service: 'claude',
      status: 'requested', assignee: { agent_id: 'codex' }, permission: 'plan', brief: { task: `Refused start ${i}` }, runs: [], approval: { state: 'pending' } }))
    // 같은 requested 상태의 다른 Task 200건이 더 새롭다 - 목록이 `requested` 만 거르면 오래된 요청은 최근 200건 밖이다. 카드는 출처로 거른 목록에서 온다
    const state = { tasks: [...others, pending], details: { [pending.id]: detailOf(pending) } }
    await stubTasks(page, state)
    await openInbox(page)
    await expect(card(page)).toHaveCount(1)
    await expect(page.getByTestId('inbox-run-requests')).toContainText('Team runs to approve 1')
    await expect(page.getByTestId('run-requests-truncated')).toHaveCount(0)
    await expectNeedsYouRow(page, 'needs-you-run-requests', '1 team run to approve')
    await expect(page.getByTestId('inbox-tasks')).toContainText('Tasks 200')
  })

  test('waiting run requests that could not be listed are announced instead of hidden', async ({ page }) => {
    const state = { tasks: [], requestedTotal: 3, runRequestsTotal: 3 }                  // 서버는 셋이 기다린다고 말하지만 목록에는 한 건도 없다
    await stubTasks(page, state)
    await openInbox(page)
    await expect(page.getByTestId('inbox-run-requests')).toContainText('Team runs to approve 3')
    await expect(page.getByTestId('run-requests-truncated')).toHaveText('Refresh to load them')
    await expect(card(page)).toHaveCount(0)
    await expectNeedsYouRow(page, 'needs-you-run-requests', '3 team runs to approve')
    await expect(page.getByTestId('inbox-empty-detail')).toHaveCount(0)                  // 기다리는 요청이 있는데 "No reports yet" 빈 안내가 같이 뜨지 않는다
  })

  test('leaving the Inbox cuts off a read that is still waiting', async ({ page }) => {
    await page.clock.install()
    const task = runRequest({ id: 'task_' + 'ba'.repeat(16) })
    const stalled = []
    const state = { tasks: [task], details: { [task.id]: detailOf(task) } }
    const cut = []
    page.on('requestfailed', (req) => { if (req.url().endsWith(`/api/tasks/${task.id}`)) cut.push(req.failure()?.errorText) })
    await stubTasks(page, state)
    await page.goto('/')
    await decideLater(page, 1)
    state.onDetail = () => new Promise((resolve) => stalled.push(resolve))              // 이제부터 읽기가 끝나지 않는다 - 미룬 승인 창이 아니라 카드의 읽기를 잰다
    await openInboxView(page)
    await expect.poll(() => stalled.length).toBeGreaterThan(0)
    const before = cut.length                                                            // 개발 서버 StrictMode 가 첫 효과의 읽기를 이미 끊었을 수 있다
    await page.getByRole('button', { name: 'Chat', exact: true }).click()               // Inbox 가 숨는다 - 효과가 정리된다
    await expect.poll(() => cut.length).toBeGreaterThan(before)                          // 기다리던 읽기가 끊긴다(그냥 잊히지 않는다)
    stalled.forEach((release) => release())
  })

  test('a hidden Inbox stops reading the request details and reads again when it is shown', async ({ page }) => {
    await page.clock.install()
    const task = runRequest({ id: 'task_' + 'e'.repeat(32) })
    const state = { tasks: [task], details: { [task.id]: detailOf(task) } }
    await stubTasks(page, state)
    let reads = 0
    page.on('request', (req) => { if (req.method() === 'GET' && new URL(req.url()).pathname === `/api/tasks/${task.id}`) reads += 1 })
    await openInbox(page, 1)
    await expect(card(page).getByRole('button', { name: 'Approve', exact: true })).toBeEnabled()
    const shown = reads
    expect(shown).toBeGreaterThan(0)
    await page.getByRole('button', { name: 'Chat', exact: true }).click()
    await page.clock.runFor(25_000)                                                       // 읽기 주기(10초)를 두 번 넘긴다
    expect(reads).toBe(shown)
    await openInboxView(page)
    await expect.poll(() => reads).toBeGreaterThan(shown)
  })

  test('an Approve that needs a session shows the reason, opens the sign-in gate and starts nothing', async ({ page }) => {
    const task = runRequest({ id: 'task_' + '8'.repeat(32) })
    const state = { tasks: [task], details: { [task.id]: detailOf(task) } }
    await stubTasks(page, state)
    let posts = 0
    await page.route(`**/api/tasks/${task.id}/approve`, (route) => {
      posts += 1
      return route.fulfill({ status: 403, json: { detail: 'A team run request from a personal connection can be approved only from a browser session in the Nabla web app',
        needs: 'session' } })
    })
    await openInbox(page, 1)
    await card(page).getByRole('button', { name: 'Approve', exact: true }).click()
    await expect(page.getByRole('heading', { name: /^Sign in (to Nabla|again)$/ })).toBeVisible()
    await expect(card(page).getByTestId('run-request-error')).toHaveText('Sign in to Nabla in the browser to do this')     // 사유는 카드에도 한 줄로 남고
    await expect(card(page)).toContainText('can be approved only from a browser session')                              // 서버 원문은 접힌 Details 안에 있다
    expect(posts).toBe(1)
    expect(task.status).toBe('requested')
    expect(task.runs).toEqual([])
  })

  test('a refused start shows the server message, keeps the request and lets the person try again', async ({ page }) => {
    const task = runRequest({ id: 'task_' + 'f'.repeat(32) })
    const state = { tasks: [task], details: { [task.id]: detailOf(task) } }
    await stubTasks(page, state)
    let tries = 0
    await page.route(`**/api/tasks/${task.id}/approve`, (route) => {
      tries += 1
      if (tries === 1) return route.fulfill({ status: 409, json: { detail: 'This workspace is in use by another run' } })
      task.status = 'running'
      task.approval = { state: 'approved', by: 'human' }
      return route.fulfill({ json: task })
    })
    await openInbox(page, 1)
    await card(page).getByRole('button', { name: 'Approve', exact: true }).click()
    await expect(card(page).getByTestId('run-request-error')).toHaveText('This workspace is in use by another run')
    await expect(card(page).getByRole('button', { name: 'Approve', exact: true })).toBeEnabled()
    await card(page).getByRole('button', { name: 'Approve', exact: true }).click()
    await expect(card(page)).toHaveCount(0)
    await expect(page.getByTestId('run-request-error')).toHaveCount(0)
    expect(tries).toBe(2)
  })

  test('a 409 because the request was closed meanwhile re-reads the list and drops the card at once', async ({ page }) => {
    // 주기 읽기가 끼어들어 카드를 치우지 못하게 시계를 멈춘다 - 카드가 빠지는 것은 결정이 실패한 바로 뒤의 다시 읽기 때문이어야 한다
    await page.clock.install()
    await page.clock.pauseAt(new Date())
    const task = runRequest({ id: 'task_' + '9'.repeat(32) })
    const state = { tasks: [task], details: { [task.id]: detailOf(task) } }
    await stubTasks(page, state)
    await page.route(`**/api/tasks/${task.id}/approve`, (route) => {
      task.status = 'withdrawn'
      task.approval = { state: 'withdrawn', by: 'system', reason: 'team_changed' }
      return route.fulfill({ status: 409, json: { detail: 'This team changed after the run was requested. Ask the agent to request it again' } })
    })
    await openInbox(page, 1)
    await card(page).getByRole('button', { name: 'Approve', exact: true }).click()
    await expect(page.getByTestId('inbox-run-requests')).toHaveCount(0)                  // 목록을 다시 읽어 닫힌 요청이 카드에서 빠진다
    // 닫힌 요청은 Handled 줄이고 닫힌 이유를 그 줄이 말한다(D590 - 사람이 할 일의 목록에는 없다)
    await expect(page.getByTestId('inbox-task')).toHaveCount(0)
    const row = page.locator(`[data-testid="inbox-handled-row"][data-task-id="${task.id}"]`)
    await expect(row.getByTestId('inbox-handled-word')).toContainText('Withdrawn')
    await expect(row.getByTestId('closed-reason')).toHaveText('The team changed after this was requested, so the request was closed.')
  })

  test('Needs you counts team runs apart from other tasks and the badge counts both', async ({ page }) => {
    const rr = [runRequest({ id: 'task_' + 'a'.repeat(32) }), runRequest({ id: 'task_' + 'b'.repeat(32) })]
    const plain = { id: 'task_' + 'c'.repeat(32), connection: 'desktop-test', service: 'claude', status: 'requested', assignee: { agent_id: 'codex' },
      permission: 'plan', brief: { task: 'A not-started task' }, runs: [], approval: { state: 'pending' } }
    const state = { tasks: [...rr, plain], details: Object.fromEntries(rr.map((t) => [t.id, detailOf(t)])) }
    await stubTasks(page, state)
    await openInbox(page, 2)
    await expectNeedsYouRow(page, 'needs-you-run-requests', '2 team runs to approve')
    await expectNeedsYouRow(page, 'needs-you-inbox', '1 task not started')
    await expect.poll(() => inboxCount(page)).toBe(3)                                     // Inbox 의 수(D660 - 엔진 사이드바의 Inbox 줄)
    await expect(page.getByTestId('inbox-run-requests')).toContainText('Team runs to approve 2')
    await expect(page.getByTestId('inbox-tasks')).toContainText('Tasks 1')              // 일반 목록에는 실행 요청이 다시 세어지지 않는다
    state.tasks = state.tasks.filter((t) => t !== plain)
    state.tasks = [rr[0]]
    await page.getByRole('button', { name: 'Refresh inbox' }).click()
    await expectNeedsYouRow(page, 'needs-you-run-requests', '1 team run to approve')
    await expectNoNeedsYouRow(page, 'needs-you-inbox')                     // 읽지 않은 보고도 다른 Task 도 없으면 줄이 없다
  })

  test('the Activity kind filter lists the two new closing kinds', async ({ page }) => {
    await page.request.post('/api/auth/login', { data: { token: readToken() } })
    await page.route('**/api/audit?*', (route) => route.fulfill({ json: [] }))
    await page.goto('/')
    await pickTab(page, 'Runs', 'runs')                             // 팔레트의 Go to - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
    await page.getByRole('button', { name: 'Activity', exact: true }).click()
    // 거르기 값은 서버가 거르는 열쇠 그대로이고(예전 그대로), 보이는 글만 사람 말이다(UI8 · S67)
    const kinds = page.getByLabel('Activity kind').locator('option')
    expect(await kinds.evaluateAll((els) => els.map((el) => el.value))).toEqual(expect.arrayContaining(['task_expired', 'task_request_stale']))
    expect(await kinds.allTextContents()).toEqual(expect.arrayContaining(['Task request expired', 'Task request out of date']))
  })
})
