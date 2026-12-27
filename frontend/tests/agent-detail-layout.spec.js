// 에이전트 상세의 배치(D724 → D769) - 가운데 한 열에 장착판(Apps · Skills · Tools · Built in)이 먼저 서고 쉬운 설정(Model · Instructions · Status)이 따르며, 경로 · 명령 · 연결
// 사실은 접힌 Advanced 안에 있다. 고치는 길은 맨 위 안내 하나다(로그인은 agent-hub-providers, 설치는 agent-setup 스펙이 잰다). 지우기는 확인 창을 거치고 그 편을 받는
// 문으로 간다. 로스터 · 상태 · 사용량 · 지우기 API 를 전부 스텁한다 - 실제 CLI · 계정 · 모델을 건드리지 않는다.
import { test, expect } from './nablaTest.js'
import { backToHub, openAgentPage } from './agentHub.js'
import { openAdvanced, openAgents, stubAgentsTab, usageRow } from './agentsTab.js'

// 이 PC 에서 찾아 들인 CLI - 기본 공급자라 상세는 Providers 가 연다(D769)
const CLAUDE = { id: 'claude', name: 'Claude Code', harness_id: 'claude', runtime: 'cli', source: 'user', engine: { command: 'claude', model_id: 'claude-code' },
  effective_harness_mode: 'inherit', provenance: { source: 'harness-catalog', origin: 'claude' }, agent_class: 'base' }
const READY = { installed: true, logged_in: true, login_available: true, key: 'not_needed', email: 'work@example.test',
  readiness: { state: 'ready', reason: 'Signed in as work@example.test · checked just now', source: 'login', at: null } }
const MODELS = [{ id: 'claude-code', interface: 'cli', available: true, submodels: ['model-a', 'model-b'], efforts: ['low', 'high'], retiring: {} }]

// 상세가 읽는 것들 - 알림 채널은 비어 있고(Alerts 묶음이 선다) 저장소는 빈 목록이다
async function stubOverview(page) {
  await page.route('**/api/notifications', (r) => r.fulfill({ json: {
    channels: [], subscriptions: { agent: {}, routine: {} }, events: { agent: ['run_finished', 'run_failed', 'approval_needed'] },
    defaults: { agent: ['run_failed', 'approval_needed'] }, kinds: ['slack', 'buzz'] } }))
  await page.route('**/api/skills?*', (r) => r.fulfill({ json: { skills: [], tags: [] } }))
  await page.route('**/api/evals', (r) => r.fulfill({ json: { evals: [] } }))
  await page.route('**/api/repository-bundles', (r) => r.fulfill({ json: { bundles: [] } }))
}

async function openDetail(page, agent) {
  await openAgents(page)
  await openAgentPage(page, agent)
  await expect(page.getByRole('heading', { level: 1, name: agent.name, exact: true })).toBeVisible()
}

const header = (page) => page.getByTestId('agent-detail-header')
const statusCard = (page) => page.getByTestId('agent-status-card')

test('everyday settings stand in one centered column and everything technical stays folded under Advanced', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await stubOverview(page)
  await page.route('**/api/registry/roster/claude/settings', (r) => r.fulfill({ json: { agent_id: 'claude', exists: true, source: '~/.example/settings.json', items: [
    { key: 'model', label: 'Model', value: 'model-a', mono: true }, { key: 'hooks', label: 'Hook events', value: '3' },
    { key: 'permissions.defaultMode', label: 'Permission mode', value: 'acceptEdits', mono: true }] } }))
  await stubAgentsTab(page, { roster: [CLAUDE], models: MODELS, statuses: { claude: READY },
    usageAgents: [usageRow('claude', [{ id: 'five_hour', label: '5h', percent: 42, resets_at: new Date(Date.now() + 3 * 3600e3).toISOString() }])] })
  await openDetail(page, CLAUDE)

  const advanced = page.getByTestId('agent-advanced')
  await expect(advanced).toBeVisible()
  await expect(statusCard(page)).toBeVisible()
  const detail = page.getByTestId('agent-detail')
  const cards = detail.locator('.canvas-column > .settings-group:visible')
  await expect.poll(() => cards.evaluateAll((els) => els.map((el) => el.dataset.testid)))
    .toEqual(['agent-equipment', 'agent-model-card', 'agent-system-prompt', 'agent-status-card', 'agent-advanced'])
  // 장착판의 묶음은 왼쪽에 이름, 오른쪽에 내용이다 - 사람이 도구를 더할 수 없는 기본 공급자에는 Tools 묶음이 서지 않는다
  await expect(page.getByTestId('agent-equipment').getByRole('heading', { level: 2 })).toHaveText(['Apps', 'Skills', 'Built in'])
  // 화면 전체가 구르고(D769) 몸통은 그 가운데 한 열이다 - 머리의 얼굴(기본 공급자는 고를 수 없는 제 로고다)도 그 열의 왼쪽 끝에 선다
  const column = await detail.locator('.canvas-column').boundingBox()
  const pane = await detail.boundingBox()
  expect(Math.abs((column.x - pane.x) - (pane.x + pane.width - column.x - column.width))).toBeLessThanOrEqual(16)     // 스크롤바 폭
  const board = await page.getByTestId('agent-equipment').boundingBox()
  const face = await header(page).locator('.detail-hero > *').first().boundingBox()
  expect([face.width, face.height]).toEqual([64, 64])
  expect(Math.abs(face.x - board.x)).toBeLessThanOrEqual(1)

  await expect(statusCard(page).locator('.settings-row')).toHaveText(['Hook events3', 'Permission modeAccept edits'])
  await expect(page.getByTestId('agent-default-model')).toHaveValue('model-a')

  await expect(advanced).not.toHaveAttribute('open', '')
  for (const id of ['agent-connection', 'agent-technical-details', 'agent-mcp']) await expect(page.getByTestId(id)).toHaveCount(0)
  await openAdvanced(page)
  for (const id of ['agent-attachments', 'agent-cli-settings', 'agent-connection', 'agent-alerts', 'agent-identity-card', 'agent-technical-details']) {
    await expect(page.getByTestId(id)).not.toHaveAttribute('open', '')
  }
  const connection = await openAdvanced(page, 'agent-connection')
  await expect(connection.getByTestId('agent-installed')).toContainText('Yes')
  await expect(connection.getByTestId('agent-logged-in')).not.toContainText('work@example.test')      // 메일은 가린 글이다(D703)
  await expect(connection.getByTestId('agent-usage')).toContainText('42%')
  await expect(connection.getByTestId('agent-last-test')).toContainText('Not tested yet')
  await expect(await openAdvanced(page, 'agent-cli-settings')).toContainText('~/.example/settings.json')
})

test('Status keeps the agent-wide permission warning and no longer offers to start chats with Full access', async ({ page }) => {
  // 옛 `Start chats with Full access` 스위치는 걷었다 - 그 값을 읽던 Nabla 의 Chat 입력창 · 옆 칸이 D654 에서 사라졌다. 경고 한 줄은 team · Task 에도 맞는 사실이라 남는다
  const warning = "Plan mode isn't enforced on Antigravity. It runs with --dangerously-skip-permissions, so it can write files and run commands in every mode."
  const agy = { id: 'agy', name: 'Antigravity', harness_id: 'agy', runtime: 'cli', source: 'user', engine: { command: 'agy' },
    provenance: { source: 'harness-catalog', origin: 'agy' }, agent_class: 'base',
    chat_permissions: { default: 'full', default_mode: 'full', yolo: false, warning, modes: { full: { available: true, enforcement: 'enforced', note: null } } } }
  await stubOverview(page)
  await stubAgentsTab(page, { roster: [agy], statuses: { agy: READY } })
  await openDetail(page, agy)
  await expect(statusCard(page).getByTestId('agent-permission-warning')).toHaveText(warning)
  await expect(statusCard(page)).not.toContainText('Start chats with Full access')
  await expect(statusCard(page).getByRole('switch')).toHaveCount(0)
})

test('Remove asks first, goes through the door that accepts the agent and shows a refusal inside the dialog', async ({ page }) => {
  const spec = { id: 'writer', name: 'Writer', harness_id: 'claude', runtime: 'cli', source: 'user', schema: 2, revision: 3, engine: { command: 'claude' }, agent_class: 'custom' }
  const shipped = { id: 'shipped', name: 'Shipped', harness_id: 'codex', runtime: 'cli', source: 'builtin', engine: { command: 'codex' }, agent_class: 'custom' }
  const roster = [CLAUDE, spec, shipped]
  const deletes = []
  let refuse = true
  let release = null            // 거절을 붙들어 두는 문 - 답이 오기 전에 창을 닫으려 해 본다
  await stubOverview(page)
  await stubAgentsTab(page, { roster, statuses: { claude: READY, writer: READY, shipped: READY } })
  // 이 계정을 쓰는 팀 · 루틴은 없다 - 있는 판은 account-dependency-rebinding.spec.js 가 잰다
  await page.route((url) => url.pathname === '/api/account-dependencies/claude', (r) => r.fulfill({ json: { dependencies: [], indirect_dependencies: [], replacement_accounts: [] } }))
  await page.route('**/api/registry/roster/claude*', async (r) => {
    if (r.request().method() !== 'DELETE') return r.fulfill({ json: CLAUDE })
    deletes.push(new URL(r.request().url()).pathname)
    if (refuse) {
      await new Promise((resolve) => { release = resolve })
      return r.fulfill({ status: 409, json: { detail: 'The roster file is busy — try again' } })
    }
    roster.splice(roster.indexOf(CLAUDE), 1)
    return r.fulfill({ json: { deleted: true, id: 'claude' } })
  })
  await page.route('**/api/registry/agent-specs/writer*', (r) => {
    const url = new URL(r.request().url())
    deletes.push(url.pathname + url.search)
    roster.splice(roster.indexOf(spec), 1)
    return r.fulfill({ json: { deleted: true, id: 'writer' } })
  })

  // 내장 편은 메뉴 항목이 꺼져 있고 까닭을 말한다
  await openDetail(page, shipped)
  await header(page).getByRole('button', { name: 'More actions for this agent' }).click()
  await expect(page.getByTestId('agent-detail-remove')).toBeDisabled()
  await expect(page.getByTestId('agent-detail-remove')).toHaveAttribute('title', 'Built-in agent — it cannot be removed')
  await page.keyboard.press('Escape')
  await backToHub(page)

  // 이 PC 에서 찾은 CLI - 확인 창이 무엇이 남는지 말하고, 거절은 창 안에 보인다
  await openAgentPage(page, CLAUDE)
  await header(page).getByRole('button', { name: 'More actions for this agent' }).click()
  await page.getByTestId('agent-detail-remove').click()
  const dialog = page.getByTestId('agent-remove-confirm')
  await expect(dialog).toBeVisible()
  await expect(dialog.getByRole('heading', { level: 2 })).toHaveText('Remove Claude Code?')
  await expect(dialog).toContainText('Your sign-in files stay on this computer.')
  await dialog.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(dialog).toHaveCount(0)
  expect(deletes).toEqual([])
  await header(page).getByRole('button', { name: 'More actions for this agent' }).click()
  await page.getByTestId('agent-detail-remove').click()
  await dialog.getByTestId('agent-remove-confirm-button').click()
  // 지우는 동안은 창이 닫히지 않는다 - 닫히면 그 뒤에 온 거절이 다시 아무 데도 안 보인다
  await expect.poll(() => release !== null).toBe(true)
  await expect(dialog.getByTestId('agent-remove-confirm-button')).toBeDisabled()
  await expect(dialog.getByTestId('agent-remove-confirm-button')).toHaveAttribute('aria-busy', 'true')
  await expect(dialog.getByRole('button', { name: 'Cancel', exact: true })).toBeDisabled()
  await page.keyboard.press('Escape')
  await expect(dialog).toBeVisible()
  release()
  await expect(dialog.getByTestId('account-dependency-error')).toContainText("Couldn't remove Claude Code")
  await expect(page.getByRole('heading', { level: 1, name: 'Claude Code', exact: true })).toBeVisible()
  refuse = false
  await dialog.getByTestId('agent-remove-confirm-button').click()
  await expect(dialog).toHaveCount(0)
  await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
  expect(deletes).toEqual(['/api/registry/roster/claude', '/api/registry/roster/claude'])

  // Studio 가 지은 편(schema 2)은 로스터 문이 아니라 agent-specs 문으로, 그 판을 대조해 지운다
  await openAgentPage(page, spec)
  await header(page).getByRole('button', { name: 'More actions for this agent' }).click()
  await page.getByTestId('agent-detail-remove').click()
  await expect(dialog).toContainText('Writer and its instructions are removed.')
  await dialog.getByTestId('agent-remove-confirm-button').click()
  await expect(dialog).toHaveCount(0)
  expect(deletes.at(-1)).toBe('/api/registry/agent-specs/writer?base_revision=3')
  await expect(page.getByTestId('agent-open-shipped')).toBeVisible()
  await expect(page.getByTestId('agent-open-writer')).toHaveCount(0)
})

test('Refresh models says only whether it worked, and the server text stays in the details', async ({ page }) => {
  const reason = 'the CLI lists these, but the file was left alone: models.json is read-only'
  let written = false
  await stubOverview(page)
  await stubAgentsTab(page, { roster: [CLAUDE], models: MODELS, statuses: { claude: { ...READY, models_source: 'command' } } })
  await page.route('**/api/registry/roster/claude/models', (r) => r.fulfill({ json: {
    ok: true, source: 'command', listed: ['model-a', 'model-b'], written, reason: written ? null : reason } }))      // 목록은 읽었지만 파일에 못 쓴 답이다
  await openDetail(page, CLAUDE)
  const technical = await openAdvanced(page, 'agent-technical-details')
  await technical.getByTestId('refresh-models').click()
  const error = technical.locator('.notice-title')
  await expect(error).toHaveText("Couldn't refresh the models")
  await expect(technical.getByText(reason)).toBeHidden()
  await technical.getByText('Details', { exact: true }).click()
  await expect(technical.getByText(reason)).toBeVisible()
  written = true
  await technical.getByTestId('refresh-models').click()
  await expect(technical.getByText('Refreshed', { exact: true })).toBeVisible()
  await expect(error).toHaveCount(0)
})

test('agent alerts choose channels, events and options with switches, and Save sends what they show', async ({ page }) => {
  await stubOverview(page)
  await page.route('**/api/notifications', (r) => r.fulfill({ json: {
    channels: [{ id: 'ops', name: 'Ops alerts', kind: 'slack', enabled: true }], subscriptions: { agent: {}, routine: {} },
    events: { agent: ['run_finished', 'run_failed', 'approval_needed'] }, defaults: { agent: ['run_failed', 'approval_needed'] }, kinds: ['slack', 'buzz'] } }))
  let saved
  let answer
  const held = new Promise((resolve) => { answer = resolve })
  await page.route('**/api/notifications/subscriptions/agent/claude', async (r) => {
    saved = r.request().postDataJSON()
    await held
    return r.fulfill({ json: { channels: [], subscriptions: { agent: {}, routine: {} } } })
  })
  await stubAgentsTab(page, { roster: [CLAUDE], statuses: { claude: READY } })
  await openDetail(page, CLAUDE)

  const alerts = await openAdvanced(page, 'agent-alerts')
  await expect(alerts.locator('input[type="checkbox"]')).toHaveCount(0)
  await expect(alerts.getByRole('switch', { name: 'Run failed' })).toBeChecked()
  await alerts.getByRole('switch', { name: 'Ops alerts' }).click()
  await alerts.getByRole('switch', { name: 'Run finished' }).press('Space')
  await alerts.getByRole('switch', { name: 'Needs approval' }).press('Enter')
  await alerts.getByText('Chat replies too', { exact: true }).click()                   // 글을 눌러도 켜진다
  await alerts.getByRole('switch', { name: 'Include a short excerpt' }).click()
  await alerts.getByRole('button', { name: 'Save', exact: true }).click()
  await expect.poll(() => saved).toEqual({ channels: ['ops'], events: ['run_failed', 'run_finished'], chat: true, excerpt: true })
  await expect(alerts.getByRole('switch', { name: 'Ops alerts' })).toBeDisabled()       // 저장하는 동안은 fieldset 이 스위치까지 끈다
  answer()
  await expect(alerts.getByRole('status')).toHaveText('Alerts saved')
})
