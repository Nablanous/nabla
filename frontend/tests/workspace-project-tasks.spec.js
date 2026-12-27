// 방의 Tasks 보기(D612 · D766, owner t2067u 5번) - 그 프로젝트의 공동 Task 를 공통 Tasks 계약(`GET /api/task-board?project=<id>`)으로 읽기만 한다.
// 공유 세션을 맡길 에이전트의 과금 묶음(t2067u 4번) - 개인 구독 에이전트와 회사 API 에이전트를 가른다(`GET /api/spend/agents`).
// 서버는 없다: `/api/*` 를 route 하나가 지어낸다. 보드의 답은 `backend/task_board.py` 의 `nabla.task_board/1` 꼴이고,
// 멤버의 판은 서버처럼 결과 미리보기를 걷는다(D601). 그림은 NABLA_WORKSPACE_TASKS_SHOTS=<폴더> 일 때만 찍는다(커밋하지 않는다).
import { test, expect } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { railItem } from './frame.js'
import { quietRoom } from './people.js'

const SHOTS = process.env.NABLA_WORKSPACE_TASKS_SHOTS || ''
const HOME = 'C:\\Users\\fixture\\src'
const ID = 'aaaaaaaaaaaaaaaa'
const PAT = { id: 'usr_owner', name: 'Pat Owner' }
const BOB = { id: 'usr_bob', name: 'Bob' }
const OWNER = { authenticated: true, via: 'session', sign_in: ['google'], person: { ...PAT, access_role: 'owner' } }
const VIEWER = { authenticated: true, via: 'account', sign_in: ['google'], person: { ...BOB, access_role: 'viewer' } }
const SUMMARY = { tenancy: 'ready', organization: { id: `org_${'a'.repeat(32)}`, name: 'Personal' }, team_space: { id: `ws_${'b'.repeat(32)}`, name: 'Default' }, data_classes: [] }
const PROJECT = {
  project_id: ID, project_key: 'github.com/octo/alpha', name: 'alpha', remote: 'https://github.com/octo/alpha.git',
  clones: [{ path: `${HOME}\\alpha`, repo_id: 'eeeeeeeeeeeeeeee' }], default_branch: null, hidden: false, github_status: true, autonomy: { stage: 'N1', paused: false },
}
const ROSTER = [{ id: 'codex', name: 'Codex', enabled: true }, { id: 'api-writer', name: 'Writer API', enabled: true }, { id: 'llama', name: 'Llama', enabled: true }]
const SPEND = { agents: [
  { agent_id: 'codex', name: 'Codex', billing: { class: 'subscription', basis: 'official_status' } },
  { agent_id: 'api-writer', name: 'Writer API', billing: { class: 'metered', basis: 'api_row' } },
  { agent_id: 'llama', name: 'Llama', billing: { class: 'local', basis: 'catalog' } },
] }

// 보드의 줄(`nabla.task_board/1`) - 기다림(막힘) · 시작 못 함(막힘) · 도는 중(지금 단계) · 끝남(결과)
const row = (ref, status, extra = {}) => ({
  ref, kind: 'personal', title: `Task ${ref}`, status, phase: ['waiting', 'running', 'not_started'].includes(status) ? 'in_progress' : 'done',
  outcome: status === 'done' ? 'done' : null, assignee: { kind: 'agent', id: 'codex', name: 'Codex' }, requester: { kind: 'you', name: 'You' },
  waiting_on: null, blocked: null, step: null, updated_at: '2026-11-10T09:00:00Z', project: { id: ID, name: 'alpha' },
  folder: { name: 'alpha' }, result: null, runs: [], live: false, links: {}, revision: `r_${ref}`, scope: { kind: 'personal' }, ...extra,
})
const ITEMS = [
  row('t_wait', 'waiting', { title: 'Review the release notes', waiting_on: 'approval', blocked: { reason: 'approval', needs: 'person' },
    step: { node: 'n2', role: 'Reviewer', state: 'waiting' }, live: true }),
  row('t_stuck', 'not_started', { title: 'Port the parser', blocked: { reason: 'start_error', needs: 'person' } }),
  row('t_run', 'running', { title: 'Write the migration test', assignee: { kind: 'agent', id: 'api-writer', name: 'Writer API' }, step: { node: 'builder', role: 'Builder', state: 'running' }, live: true }),
  row('t_done', 'done', { title: 'Fix the login loop', result: { available: true, kind: 'output', preview: 'Moved the redirect check into one place.\nTwo files changed.' } }),
]
const board = (items) => ({ schema: 'nabla.task_board/1', items, total: items.length, truncated: false, facets: { projects: [], teams: [], kinds: {}, phases: {}, scopes: {} } })
// 멤버의 판 - 서버가 결과 미리보기를 걷는다(D601)
const memberItems = (items) => items.map((it) => (it.result ? { ...it, result: { available: it.result.available, kind: it.result.kind } } : it))

const nav = (page, name) => railItem(page, name)          // 주 탭은 nav 에도 아래 묶음에도 선다(D669 - Workspace 는 계정 얼굴 바로 위)

async function open(page, over = {}) {
  const state = {
    access: OWNER, projects: [PROJECT], projectsStatus: 200, roster: ROSTER, spend: SPEND, spendStatus: 200, items: ITEMS, boardStatus: 200,
    organizations: { organizations: [] }, shared: {}, choices: { agents: ROSTER.map((a) => ({ id: a.id, name: a.name, permissions: { plan: null, edits: null } })) },
    reads: [], ...over,
  }
  await page.addInitScript(() => { try { localStorage.setItem('nabla.theme', 'light') } catch { /* 막힌 저장소 */ } })
  await page.route('**/api/**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const { pathname } = url
    const reply = (json, status = 200) => route.fulfill({ status, json })
    if (request.method() !== 'GET') return reply({}, 405)
    if (pathname === '/api/task-board') {
      state.reads.push(`board ${url.searchParams.toString()}`)
      if (state.boardStatus !== 200) return reply({ detail: 'The task board is not available' }, state.boardStatus)
      return reply(board(state.access === OWNER ? state.items : memberItems(state.items)))
    }
    const one = /^\/api\/task-board\/([^/]+)$/.exec(pathname)
    if (one) {
      const it = state.items.find((x) => x.ref === decodeURIComponent(one[1]))
      return it ? reply({ ...it, result: { ...it.result, text: it.result?.preview || '' } }) : reply({ detail: 'Not found' }, 404)
    }
    if (pathname === '/api/spend/agents') { state.reads.push('spend'); return state.spendStatus === 200 ? reply(state.spend) : reply({ detail: 'Owner only' }, state.spendStatus) }
    if (pathname === '/api/shared-sessions') return reply({ sessions: [], can_share: state.access === OWNER })
    if (pathname === '/api/shared-sessions/agents') return reply(state.choices)
    if (pathname === '/api/auth/status') return reply(state.access)
    if (pathname === '/api/settings') return reply({ theme: 'light' })
    if (pathname === '/api/onboarding') return reply({ state: 'completed', at: '2026-10-28T00:00:00Z', auto_open: false })
    if (pathname === '/api/tenancy') return reply(SUMMARY)
    if (pathname === '/api/chat/sessions') return reply({ sessions: [] })
    if (pathname === '/api/tasks') return reply({ tasks: [], run_requests: 0 })
    if (pathname === '/api/usage') return reply({})
    if (pathname === '/api/session-state') return reply({ sessions: {}, worktrees: {}, projects: {} })
    if (pathname === '/api/registry/roster') { state.reads.push('roster'); return reply(state.access === OWNER ? state.roster : []) }
    if (pathname === '/api/registry/models') return reply([])
    if (pathname === '/api/projects') return state.projectsStatus === 200 ? reply(state.projects) : reply({ detail: 'This session cannot read the registry' }, state.projectsStatus)
    if (pathname === `/api/projects/${ID}/room`) return Promise.resolve(quietRoom()(request)).then((answer) => route.fulfill(answer))
    if (pathname === `/api/projects/${ID}/worktrees`) return reply({ worktrees: [] })
    if (pathname === '/api/organizations') return reply(state.organizations)
    const orgProjects = /^\/api\/organizations\/([^/]+)\/projects$/.exec(pathname)
    if (orgProjects) return reply({ projects: state.shared[decodeURIComponent(orgProjects[1])] || [] })
    return reply([])
  })
  await page.goto('/')
  await expect(nav(page, 'Workspace')).toBeVisible({ timeout: 20_000 })
  return state
}

// 하나뿐인 프로젝트의 방은 저절로 열린다
async function openRoom(page) {
  await nav(page, 'Workspace').click()
  const view = page.getByTestId('project-view')
  await expect(view.getByRole('heading', { name: 'alpha', exact: true })).toBeVisible()
  return view
}
async function openTasks(page) {
  const view = await openRoom(page)
  await view.getByTestId('room-view-tasks').click()
  return view
}
// 공유 세션을 고르고 에이전트 고르기를 편다
async function openShared(page, view) {
  await view.getByTestId('room-audience').click()
  await page.getByTestId('room-audience-item').filter({ hasText: 'Everyone here' }).click()
  await view.getByTestId('room-agent').click()
  await expect(page.getByTestId('room-agent-item')).toHaveCount(3)
}
const taskRow = (view, ref) => view.locator(`[data-testid="project-task-row"][data-ref="${ref}"]`)

const MEMBER = {
  access: VIEWER, projectsStatus: 403,
  organizations: { organizations: [{ id: 'org_acme', name: 'Acme Engineering', workspace: { id: 'ws_acme', name: 'Acme Workspace' }, workspace_member: true }] },
  shared: { org_acme: [{ project_id: ID, name: 'alpha', default_branch: 'main' }] },
}

test.describe('Workspace project tasks (t2067)', () => {
  test("the owner reads the project's tasks with assignee, progress, blockers and results, and opens one in Tasks", async ({ page }) => {
    const state = await open(page)
    const view = await openTasks(page)
    await expect(view.getByTestId('room-view-tasks')).toHaveAttribute('aria-checked', 'true')
    const tasks = view.getByTestId('project-tasks')
    await expect(tasks.getByRole('heading', { level: 3 })).toHaveText(['In progress 3', 'Done 1'])
    expect(state.reads.some((r) => r.startsWith('board ') && r.includes(`project=${ID}`))).toBe(true)   // 이 프로젝트만 서버가 거른다

    const active = tasks.getByTestId('project-tasks-active')
    await expect(active.getByTestId('project-task-row')).toHaveCount(3)
    await expect(taskRow(view, 't_wait').getByTestId('project-task-status')).toHaveText('Waiting for you · Approval')
    await expect(taskRow(view, 't_wait').getByTestId('project-task-blocked')).toHaveText('Blocked')
    await expect(taskRow(view, 't_wait').getByTestId('project-task-who')).toHaveText('Codex · From you · Waiting at: Reviewer')
    await expect(taskRow(view, 't_wait').getByTestId('project-task-note')).toHaveCount(0)              // 기다림의 종류는 상태 낱말이 말한다
    await expect(taskRow(view, 't_stuck').getByTestId('project-task-note')).toHaveText("Couldn't start. Open it in Tasks to try again.")
    await expect(taskRow(view, 't_run').getByTestId('project-task-who')).toHaveText('Writer API · From you · Now: Builder')
    await expect(taskRow(view, 't_run').getByTestId('project-task-blocked')).toHaveCount(0)
    const done = taskRow(view, 't_done')
    await expect(tasks.getByTestId('project-tasks-done').getByTestId('project-task-row')).toHaveCount(1)
    await expect(done.getByTestId('project-task-result')).toHaveText('Result: Moved the redirect check into one place.')

    await done.getByTestId('project-task-open-result').click()
    await expect(page.getByRole('dialog')).toBeVisible()
    await page.keyboard.press('Escape')

    // 제목은 Tasks 탭의 상세를 연다(`openTaskDetail` - 거기서 정본 길로 쓴다)
    await page.evaluate(() => { window.__opened = []; window.addEventListener('nabla:open-task', (e) => window.__opened.push(e.detail.ref)) })
    await taskRow(view, 't_run').getByTestId('project-task-title').click()
    await expect.poll(() => page.evaluate(() => window.__opened)).toEqual(['t_run'])
  })

  test('a slow task board read postpones the next poll', async ({ page }) => {
    await page.clock.install()
    const state = await open(page)
    const view = await openTasks(page)
    await expect(taskRow(view, 't_run')).toBeVisible()
    let finish
    const pending = new Promise((resolve) => { finish = resolve })
    let reads = 0
    await page.route('**/api/task-board?*', async (route) => {
      if (new URL(route.request().url()).searchParams.get('project') !== ID) return route.fallback()
      reads++
      await pending
      return route.fallback()
    })
    try {
      await page.clock.fastForward(5100)
      await expect.poll(() => reads).toBe(1)
      await page.clock.fastForward(11000)
      state.items = []
    } finally {
      finish()
    }
    await expect(taskRow(view, 't_run')).toHaveCount(0)
    expect(reads).toBe(1)
    await page.clock.fastForward(5100)
    await expect.poll(() => reads).toBe(2)
  })

  test('the Tasks view says when a project has no tasks, and retries after an error', async ({ page }) => {
    const state = await open(page, { items: [] })
    let view = await openTasks(page)
    await expect(view.getByTestId('project-tasks-empty')).toHaveText('No tasks yet')
    state.boardStatus = 500
    await page.reload()
    view = await openRoom(page)
    await expect(view.getByTestId('room-view-channel')).toHaveAttribute('aria-checked', 'true')            // 방은 늘 Channel 로 열린다
    await view.getByTestId('room-view-tasks').click()
    await expect(view.getByTestId('project-tasks-error')).toBeVisible()
    state.boardStatus = 200
    state.items = ITEMS
    await view.getByTestId('project-tasks-error').getByRole('button', { name: 'Retry' }).click()
    await expect(view.getByTestId('project-task-row')).toHaveCount(4)
    await expect(view.getByTestId('project-tasks-error')).toHaveCount(0)
  })

  test("a viewer reads the shared project board without actions or the owner's registry", async ({ page }) => {
    const state = await open(page, MEMBER)
    await nav(page, 'Workspace').click()
    const view = page.getByTestId('shared-project-view')
    await expect(view).toBeVisible()
    // 공유 프로젝트 줄에 조직 ID가 있으므로 멤버의 방은 조직별 보드를 읽는다.
    await page.route(`**/api/organizations/org_acme/projects/${ID}/board*`, (route) => route.fulfill({ json: {
      columns: ['todo', 'working', 'waiting', 'done'].map((id) => ({
        id,
        cards: state.items.filter((it) => ({ not_started: 'todo', running: 'working' }[it.status] || it.status) === id)
          .map((it) => ({ ref: it.ref, kind: 'task', title: it.title, state: it.status, actions: [], agent: it.assignee.name,
            waiting_for: it.waiting_on ? 'Pat Owner' : null, last_activity_at: it.updated_at })),
      })),
      done_older: 0,
    } }))
    const rosterReads = state.reads.filter((r) => r === 'roster').length
    await view.getByTestId('room-view-tasks').click()
    const cards = view.getByTestId('board-card')
    await expect(cards).toHaveCount(4)
    await expect(view.locator('[data-card-ref="t_wait"]')).toContainText('Pat Owner')
    await expect(view.locator('[data-card-ref="t_stuck"]')).toHaveAttribute('data-card-state', 'not_started')
    await expect(view.locator('[data-card-ref="t_done"]')).toContainText('Fix the login loop')
    await expect(view).not.toContainText('Moved the redirect check')
    await expect(cards.getByRole('button')).toHaveCount(0)
    expect(state.reads.filter((r) => r.startsWith('board ') && r.includes(`project=${ID}`))).toEqual([])
    expect(state.reads.filter((r) => r === 'roster').length).toBe(rosterReads)                             // 주인의 등록부를 읽지 않는다
    expect(state.reads.filter((r) => r === 'spend')).toEqual([])
  })

  test('a shared session groups agents into API agents, personal subscriptions and local models, and says what a subscription means', async ({ page }) => {
    await open(page)
    const view = await openRoom(page)
    await openShared(page, view)
    const menu = page.getByRole('menu', { name: 'Agent' })
    await expect(menu.getByRole('group')).toHaveCount(3)
    await expect(menu.getByRole('group', { name: 'API agents (billed per use)' }).getByRole('menuitemradio')).toHaveText(['Writer API'])
    await expect(menu.getByRole('group', { name: 'Personal subscriptions' }).getByRole('menuitemradio')).toHaveText(['Codex'])
    await expect(menu.getByRole('group', { name: 'Local models' }).getByRole('menuitemradio')).toHaveText(['Llama'])
    await menu.getByRole('menuitemradio', { name: 'Codex' }).click()
    await expect(view.getByTestId('room-billing')).toHaveText('Signs in with your subscription, so your team can read the session but only you can send to it.')
    await view.getByTestId('room-agent').click()
    await menu.getByRole('menuitemradio', { name: 'Writer API' }).click()
    await expect(view.getByTestId('room-billing')).toHaveText('Uses an API key and is billed per use.')
  })

  test('without the billing read, the agents are one list', async ({ page }) => {
    await open(page, { spendStatus: 403 })
    const view = await openRoom(page)
    await openShared(page, view)
    await expect(page.getByRole('menu', { name: 'Agent' }).getByRole('group')).toHaveCount(0)
    await page.getByTestId('room-agent-item').first().click()
    await expect(view.getByTestId('room-billing')).toHaveCount(0)
  })

  test('capture the project tasks (light, dark, narrow)', async ({ page }) => {
    test.skip(!SHOTS, 'Opt-in pictures - NABLA_WORKSPACE_TASKS_SHOTS=<folder>')
    mkdirSync(SHOTS, { recursive: true })
    await open(page)
    await page.setViewportSize({ width: 1360, height: 820 })
    const view = await openTasks(page)
    await expect(view.getByTestId('project-task-row')).toHaveCount(4)
    for (const theme of ['light', 'dark']) {
      await page.evaluate((value) => document.documentElement.setAttribute('data-theme', value), theme)
      await page.mouse.move(5, 810)
      await page.screenshot({ path: join(SHOTS, `workspace-project-tasks-${theme}.png`), animations: 'disabled' })
    }
    await page.evaluate(() => document.documentElement.setAttribute('data-theme', 'light'))
    await view.getByTestId('room-view-channel').click()
    await openShared(page, view)
    await page.screenshot({ path: join(SHOTS, 'workspace-shared-session-billing.png'), animations: 'disabled' })
    await page.keyboard.press('Escape')
    await page.setViewportSize({ width: 820, height: 760 })
    await view.getByTestId('room-view-tasks').click()
    await page.screenshot({ path: join(SHOTS, 'workspace-project-tasks-narrow.png'), animations: 'disabled' })
  })
})
