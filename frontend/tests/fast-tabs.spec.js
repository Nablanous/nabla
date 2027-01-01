// D927 빠른 탭 2단계 통합 스펙:
//   · Agent Hub 첫 진입이 20명 상태를 묶음 요청 1번으로 읽고 누를 때만 여는 화면 코드를 첫 묶음에 싣지 않는다
//   · 손댄 모든 탭(Runs · Activity · Tasks · Settings Memory/Notifications/Privacy · Studio · 원격 Agent Hub/Routines/Organization)이
//     두 번째 진입에서 새 답을 붙잡아 두어도 뼈대 없이 기억한 내용을 곧바로 보인다
//   · Activity 는 50줄 먼저 보이고 Show more 로 이어 읽으며, 3초 폴링은 since 로 새 줄만 읽는다
//   · 로컬 Tasks · Settings Memory · Workspace 는 원격/부수 응답을 기다리지 않고, Memory 행 높이가 뛰지 않는다
//   · 로그아웃 뒤에는 기억해 둔 내용이 보이지 않고, 다른 컴퓨터의 글은 localStorage · sessionStorage 에 남지 않는다
import { test, expect } from './nablaTest.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { openSettingsSection, openSkills, openTasks as openTasksView, pickTab, railItem } from './frame.js'
import { LAB, NIGHT, computer, openWith } from './ownComputersFixture.js'
import { ACME, ORG, WEB } from './roomFixture.js'

function gate() {
  let release
  const promise = new Promise((resolve) => { release = resolve })
  return { promise, release }
}

const makeRoster20 = () => [
  { id: 'claude', name: 'Claude Code', harness_id: 'claude', runtime: 'cli', enabled: true, agent_class: 'base', engine: { model_id: 'claude-code' } },
  { id: 'codex', name: 'Codex', harness_id: 'codex', runtime: 'cli', enabled: true, agent_class: 'base', engine: { model_id: 'codex' } },
  { id: 'kimi', name: 'Kimi', harness_id: 'kimi', runtime: 'cli', enabled: true, agent_class: 'base', engine: { model_id: 'kimi' } },
  { id: 'grok', name: 'Grok', harness_id: 'grok', runtime: 'cli', enabled: true, agent_class: 'base', engine: { model_id: 'grok' } },
  ...Array.from({ length: 16 }, (_, i) => ({
    id: `spec-${i + 1}`,
    name: `Specialist ${i + 1}`,
    harness_id: 'claude',
    runtime: 'cli',
    enabled: true,
    specialized: true,
    agent_class: 'custom',
    engine: { model_id: 'claude-code' },
  })),
]

test('Agent Hub first open batches 20 statuses into one request and keeps click-only views lazy', async ({ page }) => {
  const roster = makeRoster20()
  const statuses = Object.fromEntries(roster.map((a) => [a.id, { installed: true, logged_in: true, readiness: { state: 'ready', source: 'login' } }]))
  const calls = await stubAgentsTab(page, { roster, statuses })
  const jsAssets = []
  page.on('request', (req) => {
    const p = new URL(req.url()).pathname
    if (p.endsWith('.js') || p.endsWith('.jsx')) jsAssets.push(p)
  })
  const singleStatusCalls = []
  page.on('request', (req) => {
    const p = new URL(req.url()).pathname
    if (/\/api\/registry\/roster\/[^/]+\/status$/.test(p)) singleStatusCalls.push(p)
  })

  await openAgents(page)
  await expect(page.locator('.agent-card').first()).toBeVisible()
  // 20명 상태를 묶음 라우트 1번으로만 읽고 단건 /status 는 0번이다
  expect(calls.bulkStatusUrls.length).toBe(1)
  expect(singleStatusCalls.length).toBe(0)
  // 누를 때만 여는 Providers · 팀 편집기 · 만들기 창 코드는 첫 진입에 불러오지 않는다
  for (const lazyName of ['AgentHubSetup', 'TeamDetail', 'TeamForm', 'NewAgentDialog', 'AgentHubDetail', 'OtherAgent', 'ReadyTeamDialog']) {
    expect(jsAssets.some((p) => p.includes(lazyName)), `${lazyName} should stay lazy on Agent Hub first open`).toBe(false)
  }
})

test('the model list is read once more when a sign-in that was still being checked becomes known', async ({ page }) => {
  const roster = makeRoster20().slice(0, 6)
  let models = 0
  page.on('request', (req) => { if (new URL(req.url()).pathname === '/api/registry/models') models += 1 })
  let answered = false
  const known = { installed: true, logged_in: true, readiness: { state: 'ready', source: 'login' } }
  const calls = await stubAgentsTab(page, {
    roster,
    statuses: (id) => (id === 'spec-1' && !answered ? { installed: true, logged_in: null, checking: true } : known),
  })
  await openAgents(page)
  await expect(page.locator('.agent-card').first()).toBeVisible()
  await expect.poll(() => calls.bulkStatusUrls.length, { timeout: 10_000 }).toBeGreaterThanOrEqual(2)      // 모르는 동안은 상태만 다시 묻는다
  const before = models
  answered = true
  await expect.poll(() => models, { timeout: 10_000 }).toBe(before + 1)
  const asked = calls.bulkStatusUrls.length
  await page.waitForTimeout(2_600)                                                                        // 알게 된 뒤에는 둘 다 쉰다
  expect(calls.bulkStatusUrls.length).toBe(asked)
  expect(models).toBe(before + 1)
})

test('local touched tabs show remembered content without skeletons while second answers are held, and Activity paginates 50 rows with incremental polling', async ({ page }) => {
  const now = Date.now()
  const auditItems = Array.from({ length: 65 }, (_, i) => ({
    event_id: `ev-${i + 1}`,
    ts: new Date(now - i * 60_000).toISOString(),
    kind: 'tool',
    summary: `audit_tool_${i + 1}`,
    run_id: `run-${i + 1}`,
    actor: { type: 'agent', id: 'claude' },
  }))
  const runRows = [{
    run_id: 'run-alpha-1',
    structure_id: 'review-team',
    structure_name: 'Review Team',
    query: 'Release readiness check',
    status: 'completed',
    timestamp: new Date(now - 120_000).toISOString(),
    totals: { seconds: 12, calls: 2, tokens: { total: 400 }, cost_usd: 0.01 },
  }]
  const personalTasks = [{
    ref: 'run-task-local',
    title: 'Local build verification',
    status: 'running',
    source: 'run',
    started_at: new Date(now - 600_000).toISOString(),
    updated_at: new Date(now - 60_000).toISOString(),
    assignee: { kind: 'agent', id: 'codex', name: 'Codex' },
  }]

  let holdRuns = null
  let holdAudit = null
  let holdTasks = null
  let holdSettings = null
  let holdStudio = null
  const discoverGate = gate()
  const awayTasksGate = gate()
  const auditRequests = []

  const laptop = computer('dev_laptop', 'Laptop', {
    on: {
      'GET /api/organizations/task-boards': async () => {
        await awayTasksGate.promise
        return { json: { projects: [{ id: LAB, name: 'Lab', org: NIGHT, columns: [{ id: 'todo', cards: [{ kind: 'todo', ref: 'away-1', title: 'Remote laptop task', state: 'idle', agent: 'Codex', agent_id: 'codex', todo: {}, last_activity_at: new Date(now).toISOString() }] }] }] } }
      },
    },
  })

  await openWith(page, [laptop], {
    organizations: { organizations: [ACME()] },
    tasks: personalTasks,
    on: {
      'GET /api/organizations/task-boards': async () => {
        if (holdTasks) await holdTasks.promise
        return { json: { projects: [{ id: WEB, name: 'Web app', org: ORG, columns: [] }] } }
      },
      'GET /api/task-board': async () => {
        if (holdTasks) await holdTasks.promise
        return { json: { items: personalTasks } }
      },
    },
  })

  // Runs · Activity · Settings · Studio 라우트를 스텁한다
  await page.route('**/api/runs/summary*', async (route) => {
    if (holdRuns) await holdRuns.promise
    return route.fulfill({ json: { total_runs: 1, today_runs: 1, total_tokens: 400, total_cost_usd: 0.01 } })
  })
  await page.route(/\/api\/runs(\?|$)/, async (route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    if (holdRuns) await holdRuns.promise
    return route.fulfill({ json: runRows })
  })
  await page.route(/\/api\/audit(\?|$)/, async (route) => {
    const url = new URL(route.request().url())
    auditRequests.push({ since: url.searchParams.get('since'), until: url.searchParams.get('until'), limit: Number(url.searchParams.get('limit') || 0) })
    if (holdAudit) await holdAudit.promise
    const since = url.searchParams.get('since')
    const until = url.searchParams.get('until')
    const limit = Number(url.searchParams.get('limit') || 50)
    let list = auditItems
    if (since) list = list.filter((it) => it.ts >= since)
    if (until) list = list.filter((it) => it.ts <= until)
    return route.fulfill({ json: { items: list.slice(0, limit) } })
  })
  await page.route('**/api/memory/status*', async (route) => {
    if (holdSettings) await holdSettings.promise
    return route.fulfill({ json: { available: true, entries: 42, storage: { backend: 'sqlite', exists: true }, tiers: { temporal: false } } })
  })
  await page.route('**/api/settings/memory*', async (route) => {
    if (holdSettings) await holdSettings.promise
    return route.fulfill({ json: { capture: true, curator: false, curator_agent: '', notes_folder: null, notes: null } })
  })
  await page.route('**/api/memory/embeddings*', async (route) => {
    if (holdSettings) await holdSettings.promise
    return route.fulfill({ json: { provider: 'none', base_url: '', model: '', api_key_configured: false, status: { provider: 'none', enabled: false } } })
  })
  await page.route('**/api/memory/core*', async (route) => {
    if (holdSettings) await holdSettings.promise
    return route.fulfill({ json: { blocks: [] } })
  })
  await page.route('**/api/memory/captures*', async (route) => {
    if (holdSettings) await holdSettings.promise
    return route.fulfill({ json: { captures: [], counts: { running: 0, done: 0, failed: 0 } } })
  })
  await page.route('**/api/team-memory/scopes*', async (route) => {
    if (holdSettings) await holdSettings.promise
    return route.fulfill({ json: { enabled: false } })
  })
  await page.route('**/api/registry/local-models/discover*', async (route) => {
    await discoverGate.promise
    return route.fulfill({
      json: {
        servers: [{ kind: 'ollama', base_url: 'http://127.0.0.1:11434' }],
        agent_models: [],
        non_agent_models: [{ ref: 'ollama:nomic-embed-text', id: 'nomic-embed-text', name: 'nomic-embed-text', server_kind: 'ollama', base_url: 'http://127.0.0.1:11434', role: 'embedding' }],
        labs_endpoints: [],
        labs_error: null,
      },
    })
  })
  await page.route('**/api/notifications*', async (route) => {
    if (holdSettings) await holdSettings.promise
    return route.fulfill({ json: { channels: [{ id: 'ch-1', kind: 'slack', name: 'Release Alerts', enabled: true, url: { masked: 'hooks.slack.com/…1234' }, used_by: {} }] } })
  })
  await page.route('**/api/share*', async (route) => {
    if (holdSettings) await holdSettings.promise
    return route.fulfill({ json: { reports: 'ask', usage: { offered: false } } })
  })
  await page.route('**/api/reports*', async (route) => {
    if (holdSettings) await holdSettings.promise
    return route.fulfill({ json: [] })
  })
  await page.route(/\/api\/studio\/tools(\?|$)/, async (route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    return route.fulfill({ json: { tools: [{ id: 'word-count', name: 'Word Counter', description: 'Counts words', version: 1, attachedAgentIds: [] }] } })
  })
  await page.route('**/api/studio/tools/word-count', async (route) => {
    if (holdStudio) await holdStudio.promise
    return route.fulfill({ json: { id: 'word-count', name: 'Word Counter', description: 'Counts words', operation: 'template', expression: 'Count {{text}}', parameters: ['text'], version: 1, attachedAgentIds: [] } })
  })
  await page.route(/\/api\/skills(\?|$)/, async (route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    return route.fulfill({ json: { skills: [{ name: 'release-guide', file: 'release-guide.md', title: 'Release Guide', description: 'Check release steps' }], tags: [] } })
  })
  await page.route('**/api/skills/release-guide', async (route) => {
    if (holdStudio) await holdStudio.promise
    return route.fulfill({ json: { name: 'release-guide', file: 'release-guide.md', title: 'Release Guide', description: 'Check release steps', content: 'Always tag releases.', used_by: { agents: [], teams: [] } } })
  })
  await page.route('**/api/skill-proposals*', async (route) => route.fulfill({ json: { proposals: [] } }))

  try {
    // 1) Tasks: 원격 컴퓨터 task-boards 가 붙잡혀 있어도 이 컴퓨터 할 일이 뼈대 없이 곧바로 선다(Point 3)
    await openTasksView(page)
    await expect(page.getByText('Local build verification')).toBeVisible()
    await expect(page.getByTestId('tasks-loading')).toHaveCount(0)
    awayTasksGate.release()
    await expect(page.getByText('Remote laptop task')).toBeVisible()

    // Tasks 두 번째 열기: 모든 응답을 붙잡아도 기억한 목록이 뼈대 없이 선다
    await railItem(page, 'Workspace').click()
    holdTasks = gate()
    await openTasksView(page)
    await expect(page.getByText('Local build verification')).toBeVisible()
    await expect(page.getByTestId('tasks-loading')).toHaveCount(0)
    holdTasks.release()
    holdTasks = null

    // 2) Runs + Activity: 50줄 먼저 + Show more -> 65줄 + 3초 증분 폴링(since) + 재방문 시 즉시 표시
    await pickTab(page, 'Runs', 'runs')
    await expect(page.getByText('Release readiness check')).toBeVisible()
    await page.getByTestId('runs-view-activity').click()
    const activity = page.getByTestId('audit-activity')
    await expect(activity.getByTestId('audit-row')).toHaveCount(50)
    await expect(activity.getByTestId('audit-show-more')).toBeVisible()
    await activity.getByTestId('audit-show-more').click()
    await expect(activity.getByTestId('audit-row')).toHaveCount(65)
    await expect(activity.getByTestId('audit-show-more')).toHaveCount(0)
    // 다음 3초 폴링은 since 로 새 줄만 묻는다
    await expect.poll(() => auditRequests.some((r) => Boolean(r.since)), { timeout: 6_000 }).toBe(true)

    // Activity 와 Runs 에서 나갔다 돌아올 때 응답을 붙잡아도 뼈대 없이 바로 선다
    await railItem(page, 'Workspace').click()
    holdRuns = gate()
    holdAudit = gate()
    await pickTab(page, 'Runs', 'runs')
    await expect(page.getByText('Release readiness check')).toBeVisible()
    await expect(page.getByTestId('runs-loading')).toHaveCount(0)
    await expect(activity.getByTestId('audit-row')).toHaveCount(65)
    await expect(activity.getByText('Loading activity')).toHaveCount(0)
    holdRuns.release(); holdRuns = null
    holdAudit.release(); holdAudit = null

    // 3) Settings › Memory: local-models/discover 가 붙잡혀 있어도 바로 서고, 발견 뒤 행 높이가 뛰지 않는다(Point 3)
    await openSettingsSection(page, 'memory')
    await expect(page.getByTestId('memory-launcher-summary')).toHaveText('42 memories stored')
    const embedRow = page.getByTestId('memory-embeddings-settings').locator('.settings-row').first()
    await expect(embedRow).toBeVisible()
    const heightBefore = (await embedRow.boundingBox()).height
    discoverGate.release()
    await expect(page.getByTestId('memory-embeddings-quick-enable')).toBeVisible()
    const heightAfter = (await embedRow.boundingBox()).height
    expect(Math.abs(heightAfter - heightBefore)).toBeLessThanOrEqual(1)

    // Notifications & Privacy 도 첫 열기
    await page.getByTestId('settings-nav-notifications').click()
    await expect(page.getByText('Release Alerts')).toBeVisible()
    await page.getByTestId('settings-nav-privacy').click()
    await expect(page.getByText('Problem reports')).toBeVisible()

    // Settings 닫고 모든 응답을 붙잡은 채 다시 열기 -> 뼈대 0, 기억한 내용 즉시 표시
    await page.getByTestId('settings-done').click()
    holdSettings = gate()
    await openSettingsSection(page, 'memory')
    await expect(page.getByTestId('memory-launcher-summary')).toHaveText('42 memories stored')
    await expect(page.getByTestId('settings-section-loading')).toHaveCount(0)
    await page.getByTestId('settings-nav-notifications').click()
    await expect(page.getByText('Release Alerts')).toBeVisible()
    await expect(page.getByTestId('settings-section-loading')).toHaveCount(0)
    await page.getByTestId('settings-nav-privacy').click()
    await expect(page.getByText('Problem reports')).toBeVisible()
    await expect(page.getByTestId('loading-reports')).toHaveCount(0)
    await page.getByTestId('settings-done').click()
    holdSettings.release(); holdSettings = null

    // 4) Studio › Skills & Tools 두 번째 열기: 응답을 붙잡아도 상세가 곧바로 선다
    await openSkills(page)
    await expect(page.getByText('Always tag releases.')).toBeVisible()
    await page.getByTestId('studio-view-tools').click()
    await expect(page.getByTestId('tool-source')).toContainText('Count')
    await page.getByTestId('studio-close').click()

    holdStudio = gate()
    await openSkills(page)
    await expect(page.getByText('Always tag releases.')).toBeVisible()
    await page.getByTestId('studio-view-tools').click()
    await expect(page.getByTestId('tool-source')).toContainText('Count')
    await page.getByTestId('studio-close').click()
    holdStudio.release(); holdStudio = null

    // 5) 로그아웃(nabla:auth-required) 뒤 다시 들어가면 로컬 기억도 비어 있다
    await railItem(page, 'Workspace').click()
    holdRuns = gate()
    holdAudit = gate()
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('nabla:auth-required', { detail: 401 })))
    await page.getByRole('button', { name: 'Continue offline' }).click()
    await pickTab(page, 'Runs', 'runs')
    await expect(page.getByText('Release readiness check')).toHaveCount(0)
    await expect(activity.getByTestId('audit-row')).toHaveCount(0)
  } finally {
    discoverGate.release()
    awayTasksGate.release()
    holdRuns?.release()
    holdAudit?.release()
    holdTasks?.release()
    holdSettings?.release()
    holdStudio?.release()
  }
})

test('remote Agent Hub, Routines, and Organization stand immediately on second open with zero remote text in storage, and sign-out clears all remembered data', async ({ page }) => {
  const CANARY_AGENT = 'Studio Sentinel Canary'
  const CANARY_ROUTINE = 'Nightly Backup Canary'
  const CANARY_SUB = 'Alpha Subproject Canary'
  const SUB_ID = 'e'.repeat(16)

  let holdRemote = null
  let holdSubprojects = gate()
  const remoteHub = {
    agents: [{ id: 'sentinel', name: CANARY_AGENT, description: 'Remote canary agent', model: 'claude-opus-5-5', enabled: true, inChat: true, status: { installed: true, logged_in: true, readiness: { state: 'ready' } } }],
    teams: [],
  }
  const remoteRoutines = {
    routines: [{
      id: 'nightly_backup',
      kind: 'routine',
      name: CANARY_ROUTINE,
      runner: 'agent',
      enabled: true,
      owner: { agent_id: 'sentinel' },
      trigger: { kind: 'cron', cron: '0 9 * * *', timezone: 'UTC' },
      prompt: 'Run canary backup',
      status: { active: false, next_run: new Date(Date.now() + 3600_000).toISOString() },
    }],
    agents: remoteHub.agents,
    teams: [],
    projects: [],
    models: [],
  }

  const laptop = computer('dev_laptop', 'Laptop', {
    on: {
      [`GET /api/organizations/${NIGHT}/projects`]: async (_, url) => {
        if (url.searchParams.has('children')) {
          if (holdSubprojects) await holdSubprojects.promise
          if (holdRemote) await holdRemote.promise
          return { json: { projects: [{ id: LAB, name: 'lab-notes', parent_id: null }, { id: SUB_ID, name: CANARY_SUB, parent_id: LAB }], projects_version: 'v1' } }
        }
        if (holdRemote) await holdRemote.promise
        return undefined
      },
    },
    more: async ({ key, reply }) => {
      if (holdRemote) await holdRemote.promise
      if (key === 'GET /api/agent-hub') { await reply(remoteHub); return true }
      if (key === 'GET /api/chat-cards/routines') { await reply(remoteRoutines); return true }
      return false
    },
  })

  await openWith(page, [laptop], { organizations: { organizations: [ACME()] } })

  try {
    // 1) Remote Organization: 하위 프로젝트(tree.loading)가 붙잡혀 있어도 기억한 방(Fix the release script)이 곧바로 선다(Point 3)
    await page.getByTestId('workspace-switcher').click()
    await page.getByTestId('workspace-place-item').filter({ hasText: 'Night Shift' }).click()
    await expect(page.getByTestId('room-list').getByRole('button', { name: 'Fix the release script' })).toBeVisible()
    holdSubprojects.release()
    holdSubprojects = null
    await expect(page.getByText(CANARY_SUB)).toBeVisible()

    // 2) Remote Agent Hub 첫 열기
    await railItem(page, 'Agent Hub').click()
    await page.getByTestId('agent-hub-host-selector-trigger').click()
    await page.getByTestId('agent-hub-host-selector-option-dev_laptop').getByRole('option').click()
    await expect(page.getByTestId('agent-row-sentinel')).toBeVisible()

    // 3) Remote Routines 첫 열기
    await railItem(page, 'Routines').click()
    await page.getByTestId('routines-host-selector-trigger').click()
    await page.getByTestId('routines-host-selector-option-dev_laptop').getByRole('option').click()
    await expect(page.getByRole('heading', { name: CANARY_ROUTINE })).toBeVisible()

    // 4) 원격 응답을 전부 붙잡고 각 화면을 내렸다 다시 열기 -> Agent Hub · Routines · Workspace 모두 뼈대 없이 곧바로 선다
    await page.getByTestId('routines-host-selector-trigger').click()
    await page.getByTestId('routines-host-selector-option-dev_here').getByRole('option').click()
    await railItem(page, 'Agent Hub').click()
    await page.getByTestId('agent-hub-host-selector-trigger').click()
    await page.getByTestId('agent-hub-host-selector-option-dev_here').getByRole('option').click()
    await railItem(page, 'Workspace').click()
    await page.getByTestId('workspace-switcher').click()
    await page.getByTestId('workspace-place-item').filter({ hasText: 'Acme' }).click()
    holdRemote = gate()

    await page.getByTestId('workspace-switcher').click()
    await page.getByTestId('workspace-place-item').filter({ hasText: 'Night Shift' }).click()
    await expect(page.getByTestId('room-list').getByRole('button', { name: 'Fix the release script' })).toBeVisible()
    await expect(page.getByText(CANARY_SUB)).toBeVisible()

    await railItem(page, 'Agent Hub').click()
    await page.getByTestId('agent-hub-host-selector-trigger').click()
    await page.getByTestId('agent-hub-host-selector-option-dev_laptop').getByRole('option').click()
    await expect(page.getByTestId('agent-row-sentinel')).toBeVisible()
    await expect(page.getByTestId('other-hub-loading')).toHaveCount(0)

    await railItem(page, 'Routines').click()
    await page.getByTestId('routines-host-selector-trigger').click()
    await page.getByTestId('routines-host-selector-option-dev_laptop').getByRole('option').click()
    await expect(page.getByRole('heading', { name: CANARY_ROUTINE })).toBeVisible()

    // 5) 다른 컴퓨터의 글이 localStorage · sessionStorage 어디에도 없다
    const storageDump = await page.evaluate(() => ({
      local: Object.entries(localStorage),
      session: Object.entries(sessionStorage),
    }))
    const flat = JSON.stringify(storageDump)
    for (const canary of [CANARY_AGENT, CANARY_ROUTINE, CANARY_SUB, 'Fix the release script', 'Run canary backup']) {
      expect(flat, `remote text "${canary}" must not be in browser storage`).not.toContain(canary)
    }

    // 6) 로그아웃(nabla:auth-required) 뒤 다시 들어가면 기억해 둔 원격 내용이 보이지 않는다
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('nabla:auth-required', { detail: 401 })))
    await page.getByRole('button', { name: 'Continue offline' }).click()
    await railItem(page, 'Agent Hub').click()
    await expect(page.getByText(CANARY_AGENT)).toHaveCount(0)
    await railItem(page, 'Routines').click()
    await expect(page.getByText(CANARY_ROUTINE)).toHaveCount(0)
  } finally {
    holdSubprojects?.release()
    holdRemote?.release()
  }
})
