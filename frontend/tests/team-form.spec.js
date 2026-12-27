import { expect, test } from './nablaTest.js'
import { openAgentTeams, teamRow } from './agentHub.js'
import { stubAgentsTab } from './agentsTab.js'
import { openTeamSettings, studioRoot } from './studio.js'
import { NEW_DOCUMENT_VERSION } from '../src/lib/repositoryMerge.js'

const lead = (modal) => modal.getByRole('combobox', { name: 'Lead' })
const choose = (modal, name) => modal.getByRole('checkbox', { name, exact: true }).check()
const menu = (page, name) => page.getByTestId('context-menu').getByRole('menuitem', { name, exact: true })

async function openForm(page, agents, options = {}) {
  await stubAgentsTab(page, { roster: agents, ...options })
  await page.goto('/')
  await openAgentTeams(page)
  await page.getByRole('button', { name: 'New team', exact: true }).first().click()
  return page.getByRole('dialog', { name: 'New team', exact: true })
}

const agents = [
  { id: 'claude', name: 'Claude Code', runtime: 'cli', engine: { model_id: 'claude-code' } },
  { id: 'codex', name: 'Codex', runtime: 'cli', engine: { model_id: 'codex' } },
  { id: 'kimi', name: 'Kimi', runtime: 'cli', engine: { model_id: 'kimi' } },
]

test('validates the team and excludes terminal-only and WSL agents from the lead selector', async ({ page }) => {
  const form = await openForm(page, [
    ...agents,
    { id: 'terminal', name: 'Terminal editor', runtime: 'cli', surface: 'pty', engine: {} },
    { id: 'linux', name: 'Linux reviewer', runtime: 'cli', engine: { wsl_distro: 'Ubuntu' } },
    { id: 'del', name: 'Del', platform_agent: true },
  ])
  const save = form.getByRole('button', { name: 'Create team', exact: true })
  await expect(save).toHaveAttribute('title', 'Enter a name')
  await form.getByRole('textbox', { name: 'Name', exact: true }).fill('Mixed team')
  await expect(save).toHaveAttribute('title', 'Choose at least two agents')
  await expect(form.getByRole('checkbox', { name: 'Del', exact: true })).toHaveCount(0)
  await choose(form, 'Terminal editor')
  await expect(lead(form)).toHaveCount(0)
  await choose(form, 'Linux reviewer')
  await expect(form.getByText('Add an agent that runs in the background to lead')).toBeVisible()
  await expect(save).toBeDisabled()
  await form.getByRole('searchbox', { name: 'Search agents' }).fill('codex')
  await expect(form.getByRole('checkbox')).toHaveCount(1)
  await choose(form, 'Codex')
  await expect(lead(form).locator('option')).toHaveText(['Codex'])
  await expect(save).toBeEnabled()
  await form.getByRole('button', { name: 'Cancel', exact: true }).click()
  await page.getByRole('dialog', { name: 'Discard unsaved changes?' }).getByRole('button', { name: 'Discard' }).click()
  await expect(form).toHaveCount(0)
})

// 폼이 화면에 없는 값(`registry`)을 읽어 모델 줄이 늘 비어 있었다(D758)
test('shows the model each agent runs under its name', async ({ page }) => {
  const form = await openForm(page, agents, { models: [
    { id: 'codex', name: 'Codex', cli_model: 'gpt-test-1', submodels: ['gpt-test-1'], submodel_labels: { 'gpt-test-1': 'Test model one' } },
  ] })
  const row = (name) => form.locator('label').filter({ has: page.getByRole('checkbox', { name, exact: true }) })
  await expect(row('Codex').locator('.settings-row-desc')).toHaveText('Test model one')
  await expect(row('Kimi').locator('.settings-row-desc')).toHaveCount(0)
})

test('says when the agents did not load, and Retry loads them', async ({ page }) => {
  await stubAgentsTab(page, { roster: agents })
  let down = true
  await page.route('**/api/registry/roster', (route) => (down ? route.fulfill({ status: 500, json: { detail: 'boom' } }) : route.fallback()))
  await page.goto('/')
  await openAgentTeams(page)
  await page.getByRole('button', { name: 'New team', exact: true }).first().click()
  const form = page.getByRole('dialog', { name: 'New team', exact: true })
  await expect(form.locator('.notice-title')).toHaveText("Couldn't load the agents")
  await expect(form.getByText('Loading agents…')).toHaveCount(0)
  down = false
  await form.getByRole('button', { name: 'Retry' }).click()
  await expect(form.getByRole('checkbox', { name: 'Codex', exact: true })).toBeVisible()
  await expect(form.locator('.notice-title')).toHaveCount(0)
})

test('creates a saved team, edits a role and keeps the remaining member IDs and role on roster changes', async ({ page, request }) => {
  test.skip(process.env.NABLA_MOCK_E2E !== '1', 'Writes a team to the isolated mock instance')
  const tag = Date.now().toString(36)
  const name = `Release team ${tag}`
  const id = `release_team_${tag}`
  const form = await openForm(page, agents)
  try {
    await form.getByRole('textbox', { name: 'Name', exact: true }).fill(name)
    await form.getByRole('textbox', { name: /Goal/ }).fill('Ship each release.')
    await choose(form, 'Codex')
    await choose(form, 'Claude Code')
    await expect(lead(form)).toHaveValue('new:codex')
    await lead(form).selectOption({ label: 'Claude Code' })
    const post = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/structures' && response.request().method() === 'POST')
    await form.getByRole('button', { name: 'Create team' }).click()
    const response = await post
    expect(response.ok(), await response.text()).toBeTruthy()
    const sent = response.request().postDataJSON()
    expect(sent.base_version).toBe(NEW_DOCUMENT_VERSION)
    expect(sent.policy.orchestration).toEqual({ mode: 'dynamic', conductor: 'claude' })
    expect(sent.policy).not.toHaveProperty('on_node_failure')
    expect(sent.graph.edges).toEqual([])
    const detail = page.getByTestId('team-detail')
    await expect(detail.getByRole('heading', { name })).toBeVisible()
    await expect(detail.getByTestId('team-member')).toHaveCount(2)                     // 제목 아래 메타 줄(`2 agents · Dynamic`)은 걷었다 - 멤버 목록이 말한다
    await expect(detail).not.toContainText('2 agents · Dynamic')
    await expect(detail).toContainText('Ship each release.')
    const codex = detail.getByTestId('team-member').filter({ hasText: 'Codex' })
    await codex.getByRole('button', { name: 'Actions for Codex' }).click()
    await expect(menu(page, 'Remove from team')).toHaveAttribute('aria-disabled', 'true')
    await menu(page, 'Edit role…').click()
    const role = page.getByRole('dialog', { name: 'Edit role' })
    await role.getByRole('textbox', { name: 'Title' }).fill('Reviewer')
    await role.getByRole('textbox', { name: 'Instructions' }).fill('Review the release notes.')
    await role.getByRole('button', { name: 'Save', exact: true }).click()
    await expect(codex).toContainText('Reviewer')

    await detail.getByRole('button', { name: 'Add agents' }).click()
    const edit = page.getByRole('dialog', { name: 'Edit team' })
    await expect(edit.getByRole('searchbox', { name: 'Search agents' })).toBeFocused()
    await choose(edit, 'Kimi')
    await edit.getByRole('checkbox', { name: 'Claude Code' }).uncheck()
    await expect(lead(edit)).toHaveValue('codex')
    await edit.getByRole('button', { name: 'Save', exact: true }).click()
    await expect(edit).toHaveCount(0)
    await expect(codex).toContainText('Lead')
    const saved = await (await request.get(`/api/structures/${id}`)).json()
    expect(saved.graph.nodes.map(({ id: nodeId }) => nodeId)).toEqual(['codex', 'kimi'])
    expect(saved.graph.nodes[0]).toMatchObject({ role: { title: 'Reviewer' }, role_prompt: 'Review the release notes.' })
    expect(saved.policy.orchestration.conductor).toBe('codex')
    await page.getByRole('button', { name: 'Back to Agent Hub', exact: true }).click()
    await expect(teamRow(page, id).getByTestId('team-open')).toHaveAttribute('title', /· Dynamic/)   // 팀의 모양은 카드의 툴팁이 말한다
    await expect(teamRow(page, id).getByRole('button', { name, exact: true })).toBeVisible()
  } finally { await request.delete(`/api/structures/${id}`) }
})

test('Studio confirms the first save that turns a Dynamic team into a workflow', async ({ page, request }) => {
  test.skip(process.env.NABLA_MOCK_E2E !== '1', 'Writes a team to the isolated mock instance')
  const id = `workflow_transition_${Date.now().toString(36)}`
  const name = 'Workflow confirmation'
  const seed = {
    meta: { id, name, version: 1, status: 'draft', description: '' },
    graph: { nodes: [{ id: 'lead', kind: 'agent', agent_ref: 'codex', role_prompt: 'Lead the work' },
      { id: 'worker', kind: 'agent', agent_ref: 'claude', role_prompt: 'Review it' }],
    edges: [{ from: 'lead', to: 'worker', transfer: { mode: 'relay' } }], final_output: 'worker' },
    policy: { orchestration: { mode: 'dynamic', conductor: 'lead' } },
  }
  const created = await request.post('/api/structures', { data: seed })
  expect(created.ok(), await created.text()).toBeTruthy()
  try {
    await stubAgentsTab(page, { roster: agents })
    await page.goto('/')
    await openAgentTeams(page)
    await teamRow(page, id).getByTestId('team-open').click()
    await page.getByRole('button', { name: 'Customize workflow in Studio →' }).click()
    await openTeamSettings(page)
    await page.getByLabel('How it runs', { exact: true }).selectOption('workflow')
    const save = studioRoot(page).getByRole('button', { name: 'Save', exact: true })
    await save.click()
    const confirm = page.getByRole('dialog', { name: 'Use a custom workflow?' })
    await expect(confirm).toContainText('The team follows your workflow instead of letting the lead decide.')
    await confirm.getByRole('button', { name: 'Cancel' }).click()
    await expect(confirm).toHaveCount(0)
    expect((await (await request.get(`/api/structures/${id}`)).json()).policy.orchestration.mode).toBe('dynamic')
    await save.click()
    await confirm.getByRole('button', { name: 'Use workflow' }).click()
    await expect.poll(async () => (await (await request.get(`/api/structures/${id}`)).json()).policy.orchestration).toBeUndefined()
  } finally { await request.delete(`/api/structures/${id}`) }
})
