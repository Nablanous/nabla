import { test, expect } from './nablaTest.js'
import { stubAgentsTab } from './agentsTab.js'
import { routinesTab } from './agentHub.js'
import { engineStatus, engineViewsReady, runtimeCalls, stubEngineChat } from './engineFixture.js'
import { openInbox, quietBotChats, quietDecisions, railItem } from './frame.js'
import { quietRoom } from './people.js'

test.skip(process.env.NABLA_MOCK_E2E !== '1', 'Requires an isolated mock instance')

const ROSTER = [
  { id: 'claude', name: 'Claude Code', harness_id: 'claude', runtime: 'cli', engine: { command: 'claude' } },
  { id: 'codex', name: 'Codex', harness_id: 'codex', runtime: 'cli', engine: { command: 'codex' } },
]

const TEAMS = [
  {
    meta: { id: 'nightly-team', name: 'Nightly Team', status: 'active' },
    graph: {
      nodes: [
        { id: 'plan', kind: 'agent', agent_ref: 'claude', transport: 'headless' },
        { id: 'review', kind: 'agent', agent_ref: 'codex', transport: 'headless' },
      ],
      edges: [{ id: 'e1', source: 'plan', target: 'review' }],
      final_output: 'review',
    },
    policy: { orchestration: { mode: 'dynamic', conductor: 'plan' } },
  },
]

const PROJECT = {
  project_id: 'aaaaaaaaaaaaaaaa',
  project_key: 'github.com/octo/demo',
  name: 'Demo App',
  remote: 'https://github.com/octo/demo.git',
  clones: [{ path: 'C:\\Users\\fixture\\src\\demo', repo_id: 'eeeeeeeeeeeeeeee' }],
  default_branch: 'main',
  hidden: false,
  github_status: true,
  autonomy: { stage: 'N2', paused: false },
}

const TEAM_ROUTINE = {
  id: 'nightly-maint',
  name: 'Nightly maintenance',
  kind: 'routine',
  runner: 'team',
  mode: 'maintain',
  project_id: PROJECT.project_id,
  enabled: true,
  owner: { team_id: 'nightly-team' },
  description: 'Audit and open draft PRs for safe fixes.',
  task: { template: 'Run tests and fix flaky edge cases in an isolated worktree.' },
  trigger: { kind: 'schedule', cron: '0 3 * * *', timezone: 'UTC' },
  events: { types: ['ci_failed'], cooldown_seconds: 300 },
  guards: { max_open_prs: 3, quota_reserve_pct: 25, scout: { kind: 'git_changed' }, backoff_max_failures: 3, create_draft_pr: true },
  pending_proposals: 1,
  status: {
    next_run: '2099-01-03T03:00:00Z',
    completion: { result: 'completed', at: '2026-11-24T03:00:00Z', run_id: 'run_sq1' },
    last_worktree: { outcome: 'pr_opened', pr_url: 'https://github.com/octo/demo/pull/99', branch: 'routine/nightly-maint/20261124' },
  },
  notify: { when: 'changed' },
}

// The only kind of routine that builds what a person approved
const BUILDER = { id: 'feature-builder', name: 'Feature builder', project_id: PROJECT.project_id, project_name: 'Demo App' }

async function stubTeamEnv(page, initialRoutines = [TEAM_ROUTINE]) {
  const state = {
    builders: [],
    routines: structuredClone(initialRoutines),
    projects: [structuredClone(PROJECT)],
    proposals: [
      {
        id: 'prop_0123456789abcdef',
        routine_id: 'nightly-maint',
        project_id: PROJECT.project_id,
        title: 'Add health endpoint',
        summary: 'Expose a deterministic health check route.',
        spec: 'Create GET /api/health returning {"ok": true} with a unit test.',
        spec_hash: 'abcdef0123456789',
        effective_target_routine_id: 'nightly-maint',
        scope: 'small',
        kind: 'proposal',
        status: 'pending',
      },
    ],
    decisions: [],
    created: [],
    patches: [],
  }

  await stubAgentsTab(page, { roster: ROSTER })
  await page.route((url) => url.pathname === '/api/structures', (route) => route.fulfill({ json: TEAMS }))
  await page.route('**/api/projects', (route) => {
    if (route.request().method() === 'GET') return route.fulfill({ json: state.projects })
    return route.fallback()
  })
  await page.route(`**/api/projects/${PROJECT.project_id}`, (route) => {
    if (route.request().method() === 'PATCH') {
      const body = route.request().postDataJSON()
      state.patches.push(body)
      state.projects[0] = { ...state.projects[0], ...body }
      return route.fulfill({ json: state.projects[0] })
    }
    return route.fallback()
  })
  // 가짜 프로젝트라 이 인스턴스의 서버는 모른다 - 방의 읽기에 여기서 답한다
  await page.route((url) => url.pathname === `/api/projects/${PROJECT.project_id}/room`, async (route) => route.fulfill(await quietRoom([], { state: 'off' })(route.request())))
  await page.route(`**/api/projects/${PROJECT.project_id}/overview`, (route) => route.fulfill({
    json: { sessions: null, sessionsState: 'off', spend: { tokens: null, usd: null }, lastActivityAt: null },
  }))
  await page.route(`**/api/projects/${PROJECT.project_id}/worktrees`, (route) => route.fulfill({ json: { worktrees: [] } }))
  await page.route(`**/api/projects/${PROJECT.project_id}/activity`, (route) => route.fulfill({ json: { rows: [], sessions: 'off' } }))
  await page.route('**/api/projects/session-counts', (route) => route.fulfill({ json: { state: 'off', projects: {} } }))
  await page.route('**/api/hermes-import/status', (route) => route.fulfill({ json: { routines: [] } }))
  await page.route((url) => url.pathname === '/api/automations/routines', (route) => {
    const req = route.request()
    if (req.method() === 'POST') {
      const body = req.postDataJSON()
      const saved = { ...body, kind: 'routine', runner: body.owner?.team_id ? 'team' : 'agent', enabled: false, pending_proposals: 0, status: {} }
      state.created.push(body)
      state.routines.push(saved)
      return route.fulfill({ status: 201, json: saved })
    }
    const pid = new URL(req.url()).searchParams.get('project_id')
    const list = pid ? state.routines.filter((r) => r.project_id === pid) : state.routines
    return route.fulfill({ json: { routines: list } })
  })
  await page.route('**/api/automations/routines/*/proposals', (route) => route.fulfill({ json: {
    proposals: state.proposals, builders: state.builders, project: { id: PROJECT.project_id, name: PROJECT.name, folder: PROJECT.clones[0].path },
  } }))
  await page.route('**/api/automations/routines/*/proposals/*/decide', (route) => {
    const body = route.request().postDataJSON()
    state.decisions.push(body)
    state.proposals[0] = { ...state.proposals[0], status: body.decision === 'approve' ? 'approved' : 'rejected' }
    state.routines[0].pending_proposals = 0
    return route.fulfill({ json: { proposal: state.proposals[0], forwarded: null, dispatch: null } })
  })
  return state
}

test('creates a team routine with mode, project, event trigger and approves a proposal', async ({ page }) => {
  const state = await stubTeamEnv(page)
  state.builders.push(BUILDER)
  Object.assign(state.proposals[0], { effective_target_routine_id: BUILDER.id, target_routine_id: BUILDER.id })
  await page.goto('/')
  await routinesTab(page).click()

  // A team shows the faces of its members, as in Chat and in the Agent Hub
  await expect(page.getByTestId('automation-row').locator('.team-seat:not([data-empty])')).toHaveCount(2)

  // Existing team routine detail shows Mode, Guardrails, Events, PR link, and Proposals card
  const detail = page.getByTestId('routine-details')
  await expect(detail.getByTestId('routine-facts-mode')).toContainText('Maintain (worktree and Draft PR)')
  await expect(detail.getByTestId('routine-facts-mode')).toContainText('Demo App (N2)')
  await expect(detail.getByTestId('routine-facts-guardrails')).toContainText('Max 3 open PRs')
  await expect(detail.getByTestId('routine-facts-events')).toContainText('CI failure')

  // Approve pending proposal (full spec and target routine/project visible before approving)
  const proposalCard = detail.getByTestId('routine-proposal-card')
  await expect(proposalCard).toContainText('Add health endpoint')
  await expect(proposalCard.getByTestId('proposal-spec')).toContainText('Create GET /api/health returning {"ok": true}')
  await expect(proposalCard.getByTestId('proposal-target')).toContainText('Target: Feature builder · Demo App')
  await expect(proposalCard.getByTestId('proposal-chat')).toHaveCount(0)
  await proposalCard.getByTestId('proposal-approve').click()
  await expect.poll(() => state.decisions.length).toBe(1)
  expect(state.decisions[0]).toEqual({
    decision: 'approve',
    expected_spec_hash: 'abcdef0123456789',
    target_routine_id: BUILDER.id,
    expected_target_routine_id: BUILDER.id,
    expected_target_project_id: PROJECT.project_id,
  })

  // Create a new team routine from the editor
  await page.getByRole('region', { name: 'Routine list', exact: true }).getByRole('button', { name: 'New routine' }).click()
  const dialog = page.getByRole('dialog', { name: 'New routine' })
  await dialog.getByTestId('routine-owner-kind-team').click()
  await dialog.getByLabel('Name', { exact: true }).fill('CI healer')
  await dialog.getByLabel('Short description').fill('Fixes failed CI checks safely.')
  await dialog.getByTestId('routine-team-menu').click()
  await expect(dialog.getByRole('menuitemradio', { name: 'Nightly Team' }).locator('.team-seat:not([data-empty])')).toHaveCount(2)
  await dialog.getByRole('menuitemradio', { name: 'Nightly Team' }).click()
  await dialog.getByTestId('routine-mode').selectOption('maintain')
  await dialog.getByTestId('routine-project').selectOption(PROJECT.project_id)
  await dialog.getByLabel('Task instructions').fill('Investigate failed checks and propose a minimal fix.')
  await dialog.getByRole('combobox', { name: 'Schedule', exact: true }).selectOption('on_event')
  await dialog.getByText('Event triggers and 24/7 guardrails').click()
  await dialog.getByRole('checkbox', { name: 'CI failure' }).check()
  await dialog.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(dialog).toHaveCount(0)

  expect(state.created).toHaveLength(1)
  expect(state.created[0].owner).toEqual({ team_id: 'nightly-team' })
  expect(state.created[0].mode).toBe('maintain')
  expect(state.created[0].project_id).toBe(PROJECT.project_id)
  expect(state.created[0].trigger.kind).toBe('on_event')
  expect(state.created[0].events.types).toEqual(['ci_failed'])
})

test('a team works in Chat with a permission, and nothing of the team runner is saved', async ({ page }) => {
  const state = await stubTeamEnv(page)
  await page.goto('/')
  await routinesTab(page).click()
  await page.getByRole('region', { name: 'Routine list', exact: true }).getByRole('button', { name: 'New routine' }).click()
  const dialog = page.getByRole('dialog', { name: 'New routine' })
  const schedule = dialog.getByRole('combobox', { name: 'Schedule', exact: true })
  await dialog.getByTestId('routine-owner-kind-team').click()
  await dialog.getByLabel('Name', { exact: true }).fill('Morning care')
  await dialog.getByLabel('Short description').fill('Fixes one small thing.')
  await dialog.getByTestId('routine-team-menu').click()
  await dialog.getByRole('menuitemradio', { name: 'Nightly Team' }).click()
  await schedule.selectOption('on_event')
  await dialog.getByTestId('routine-mode').selectOption('chat')
  await expect(schedule).toHaveValue('daily')                               // 프로젝트의 사건은 팀 실행기만 듣는다
  await expect(dialog.getByTestId('routine-team-guardrails')).toHaveCount(0)
  await dialog.getByTestId('routine-project').selectOption(PROJECT.project_id)
  await dialog.getByTestId('routine-permission').selectOption('ask')
  await dialog.getByLabel('Work in a new worktree').check()
  await dialog.getByLabel('Task instructions').fill('Fix one small thing and say what changed.')
  await dialog.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(dialog).toHaveCount(0)

  const [saved] = state.created
  expect([saved.owner, saved.chat]).toEqual([{ team_id: 'nightly-team' }, { permission: 'ask', conversation: 'new', worktree: true }])
  for (const key of ['mode', 'events', 'guards']) expect(saved).not.toHaveProperty(key)
  const detail = page.getByTestId('routine-details')
  await expect(detail.getByTestId('routine-facts-permission')).toHaveText('Supervised')
  await expect(detail.getByTestId('routine-facts-mode')).toHaveCount(0)
})

test('Project settings show the project\'s autonomous routines and update the autonomy stage and pause', async ({ page }) => {
  const state = await stubTeamEnv(page)
  await page.goto('/')
  await railItem(page, 'Workspace').click()
  await page.getByTestId('workspace-nav').getByRole('button', { name: 'Demo App', exact: true }).click()
  await page.getByTestId('project-more').click()
  await page.getByTestId('project-open-settings').click()
  const panel = page.getByTestId('settings-panel')

  // The project's team routines stand under its settings
  const section = panel.getByTestId('project-routines')
  await expect(section.getByTestId('project-routine-row')).toContainText('Nightly maintenance')
  await expect(section.getByTestId('project-routine-row')).toContainText('1 pending')

  // A person can raise autonomy and pause autonomous routines
  const form = panel.getByTestId('project-settings')
  await form.getByTestId('project-settings-autonomy').selectOption('N3')
  await form.getByTestId('project-settings-paused').click()
  await form.getByTestId('project-settings-save').click()

  await expect.poll(() => state.patches.length).toBe(1)
  expect(state.patches[0]).toEqual({ autonomy: { stage: 'N3', paused: true } })
})

test('a proposal that no routine builds starts in Chat', async ({ page }) => {
  const state = await stubTeamEnv(page)
  await stubEngineChat(page, { statuses: [engineStatus()] })
  Object.assign(state.proposals[0], { spec: '**src/health.js**\n\n1. Add the route.\n2. Add a test.' })
  await page.goto('/')
  await routinesTab(page).click()

  // Approving it here would start nothing, so the card does not offer that. The specification reads as text, not as its marks
  const card = page.getByTestId('routine-details').getByTestId('routine-proposal-card')
  await expect(card.getByTestId('proposal-spec').getByRole('listitem')).toHaveText(['Add the route.', 'Add a test.'])
  await expect(card.getByTestId('proposal-approve')).toHaveCount(0)
  await expect(card.getByTestId('proposal-target')).toHaveCount(0)
  await card.getByTestId('proposal-chat').click()

  // The draft opens in the project the team read, and the proposal no longer waits
  await engineViewsReady(page)
  await expect.poll(() => runtimeCalls(page, 'openPromptDraft')).toEqual([{
    prompt: 'Do this proposal from Nightly maintenance:\n\n**Add health endpoint**\n\nExpose a deterministic health check route.\n\n**src/health.js**\n\n1. Add the route.\n2. Add a test.',
    folder: PROJECT.clones[0].path,
  }])
  await expect.poll(() => state.decisions).toEqual([{
    decision: 'approve',
    expected_spec_hash: 'abcdef0123456789',
    target_routine_id: 'nightly-maint',
    expected_target_routine_id: 'nightly-maint',
    expected_target_project_id: PROJECT.project_id,
  }])
})

const sentBy = ({ team_id, agent_id, sender: name }) => (team_id ? { id: `agent:team:${team_id}`, name, team_id } : { id: `agent:${agent_id}`, name, agent_id })
const news = (id, title, body, source) => ({
  id, sender: sentBy(source), title, body, body_preview: body, received_at: '2026-12-24T23:30:00Z', state: 'read', personal_agent: `routine:${source.routine_id}`,
  duty: null, links: [], notes: [], suggested_tasks: [], source: { kind: 'routine', ...source },
})

test('the news of a routine opens its chat, its run or its details from the Inbox, and a proposal is decided there (D868)', async ({ page }) => {
  const state = await stubTeamEnv(page)
  state.builders.push({ ...BUILDER })
  Object.assign(state.proposals[0], { source_run_id: 'run_sq1', effective_target_routine_id: BUILDER.id, target_routine_id: BUILDER.id })
  state.proposals.push({ ...state.proposals[0], id: 'prop_fedcba9876543210', title: 'From another night', source_run_id: 'run_sq0' })
  const past = news('rpt_4444444444444444', 'Nothing to fix', 'Every route answers.', { routine_id: 'nightly-maint', routine: 'Nightly maintenance', team_id: 'nightly-team', sender: 'Nightly Team', run_id: 'run_sq0' })
  const reports = [
    news('rpt_1111111111111111', 'One safe fix', 'The health route is missing.', { routine_id: 'nightly-maint', routine: 'Nightly maintenance', team_id: 'nightly-team', sender: 'Nightly Team', run_id: 'run_sq1' }),
    news('rpt_2222222222222222', 'Shop tests', 'All 12 tests pass.', { routine_id: 'shop-tests', routine: 'Shop tests', agent_id: 'claude', sender: 'Claude Code', thread_id: 'thread-shop-1' }),
    news('rpt_3333333333333333', 'Buyer clarity', '', { routine_id: 'nightly-maint', routine: 'Buyer clarity', agent_id: 'codex', sender: 'Codex', result: 'skipped', reason: 'project_missing' }),
  ]
  await quietBotChats(page)
  await quietDecisions(page)
  await page.route('**/api/inbox/reports?*', (route) => {
    const asked = new URL(route.request().url()).searchParams
    if (asked.get('sender')) return route.fulfill({ json: { reports: [...reports, past].filter((row) => row.sender.id === asked.get('sender')), total: 2 } })
    return route.fulfill({ json: { reports, total: asked.get('state') ? 0 : reports.length } })
  })
  await page.route('**/api/inbox/reports/rpt_*', (route) => route.fulfill({ json: [...reports, past].find((row) => route.request().url().endsWith(row.id)) }))
  await page.goto('/')
  await openInbox(page)

  // A row is the sender: its face, its name once and what it said last, or why it said nothing
  const row = (sender) => page.getByTestId('news-row').filter({ hasText: sender })
  await expect(page.getByTestId('news-row')).toHaveCount(3)
  await expect(row('Nightly Team').locator('.team-seat:not([data-empty])')).toHaveCount(2)
  await expect(row('Nightly Team')).toContainText('One safe fix')
  await expect(row('Claude Code')).toContainText('All 12 tests pass.')                      // its title is only the name of the routine
  await expect(row('Codex')).toContainText('Its project is missing')

  // A team's round: the report, its proposal (of this round only) and the run
  await row('Nightly Team').click()
  const detail = page.getByTestId('report-detail')
  await expect(detail.getByTestId('report-sender')).toHaveText('Nightly Team')
  await expect(detail.getByRole('heading', { name: 'Notes' })).toHaveCount(0)
  const card = detail.getByTestId('routine-proposal-card')
  await expect(card).toHaveCount(1)
  await expect(card.getByTestId('proposal-target')).toContainText('Feature builder · Demo App')

  // Only what the person saw is approved: when it changed meanwhile, the server refuses and the card shows the new one
  await page.route('**/api/automations/routines/*/proposals/*/decide', (route) => {
    Object.assign(state.builders[0], { project_id: 'bbbbbbbbbbbbbbbb', project_name: 'Other App' })
    return route.fulfill({ status: 409, json: { detail: 'Approval target project does not match the target routine project' } })
  }, { times: 1 })
  await card.getByTestId('proposal-approve').click()
  await expect(card.getByTestId('proposal-target')).toContainText('Feature builder · Other App (different project)')
  await expect(detail.getByTestId('routine-proposals')).toContainText("Couldn't approve this proposal")
  expect(state.decisions).toEqual([])
  await card.getByTestId('proposal-approve').click()
  await expect.poll(() => state.decisions.length).toBe(1)
  expect(state.decisions[0]).toEqual({
    decision: 'approve',
    expected_spec_hash: 'abcdef0123456789',
    target_routine_id: BUILDER.id,
    expected_target_routine_id: BUILDER.id,
    expected_target_project_id: 'bbbbbbbbbbbbbbbb',
  })

  // The list has one line for a sender. What it said before stands under its last report
  await expect(detail.getByTestId('earlier-report')).toHaveCount(1)
  await detail.getByTestId('earlier-report').click()
  await expect(detail.getByRole('heading', { name: 'Nothing to fix' })).toBeVisible()
  await expect(detail.getByTestId('earlier-report')).toHaveCount(0)
  await expect(row('Nightly Team')).toHaveAttribute('aria-current', 'true')
  await row('Nightly Team').click()

  // A round that worked in a chat goes on there. A report without a chat is quoted into a new one
  await page.evaluate(() => { window.openedChat = 0; window.addEventListener('nabla:open-in-chat', () => { window.openedChat += 1 }) })
  await expect(detail.getByTestId('report-ask')).toBeVisible()
  await expect(detail.getByTestId('report-open-chat')).toHaveCount(0)
  await row('Claude Code').click()
  await expect(detail.getByTestId('report-ask')).toHaveCount(0)
  await detail.getByTestId('report-open-chat').click()
  await expect.poll(() => page.evaluate(() => window.openedChat)).toBe(1)

  // A round that could not start says why, and leads to the routine
  await openInbox(page)
  await row('Codex').click()
  await expect(detail.getByTestId('report-trouble')).toHaveText('Its project is missing')
  await expect(detail.getByTestId('report-open-run')).toHaveCount(0)
  await detail.getByTestId('report-open-routine').click()
  await expect(page.getByTestId('routine-details')).toContainText('Nightly Team')
})

test('shows a resting routine in the list and details and lets Run now end the rest', async ({ page }) => {
  const wake = '2099-01-03T06:00:00Z'
  const restingRoutine = {
    id: 'quiet-lead',
    name: 'Lead check-in',
    kind: 'routine',
    runner: 'team',
    project_id: PROJECT.project_id,
    enabled: true,
    owner: { team_id: 'nightly-team' },
    chat: { permission: 'edits', conversation: 'same', worktree: false },
    task: { template: 'Check open work and coordinate the team.' },
    trigger: { kind: 'schedule', every_minutes: 30, timezone: 'UTC' },
    pending_proposals: 0,
    status: {
      next_run: wake,
      rest: { until: wake, reason: 'Waiting for quota reset at 06:00', by: 'basic:claudeAgent', at: '2099-01-03T02:00:00Z' },
      completion: { result: 'completed', at: '2099-01-03T02:00:00Z', thread_id: 't-lead-1' },
    },
    notify: { when: 'changed' },
  }
  const state = await stubTeamEnv(page, [restingRoutine])
  let ran = 0
  await page.route('**/api/automations/routines/quiet-lead/run', (route) => {
    ran += 1
    delete state.routines[0].status.rest
    state.routines[0].status.next_run = '2099-01-03T02:30:00Z'
    return route.fulfill({ json: { status: 'running', round: 'r1', thread_id: 't-lead-1' } })
  })

  await page.goto('/')
  await routinesTab(page).click()
  const row = page.getByTestId('automation-row').filter({ hasText: 'Lead check-in' })
  await expect(row.getByTestId('routine-resting')).toHaveText('Resting')
  await row.getByTestId('routine-open').click()
  await expect(page.getByTestId('routine-facts-next-run')).toContainText('Resting until')
  await expect(page.getByTestId('routine-facts-rest-reason')).toHaveText('Waiting for quota reset at 06:00')

  await page.getByTestId('routine-run').click()
  await expect.poll(() => ran).toBe(1)
  await expect(row.getByTestId('routine-resting')).toHaveCount(0)
  await expect(page.getByTestId('routine-facts-next-run')).toContainText('Next run')
  await expect(page.getByTestId('routine-facts-rest-reason')).toHaveCount(0)
})
