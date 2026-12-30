import { test, expect } from './nablaTest.js'
import { openStudio } from './agentHub.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { engineViewsReady, runtimeOpensPlace, stubEngineAgents, stubEngineChat } from './engineFixture.js'

const openCode = { id: 'opencode', name: 'OpenCode', harness_id: 'opencode', runtime: 'cli', agent_class: 'base',
  engine: { command: 'opencode', model_id: 'opencode' } }
const idea = '회의록 정리\nReview the notes.'
async function start(page, roster = [openCode]) {
  await stubAgentsTab(page, { roster, statuses: Object.fromEntries(roster.map(({ id }) => [id, { installed: true, logged_in: true }])) })
  await page.route((url) => url.pathname === '/api/agent-catalog', (route) => route.fulfill({ json: {
    installed: roster.map(({ id, name }) => ({ id, name, agent_id: id, enabled: true })),
    available: ['claude', 'codex', 'antigravity', 'dsh'].map((id) => ({ id })),
  } }))
  await stubEngineChat(page)
  await stubEngineAgents(page, { agents: [] })
  await openAgents(page)
}

async function manual(page, button, words = '') {
  await page.getByTestId(button).click()
  await page.getByTestId('assisted-create-idea').fill(words)
  await page.getByTestId('assisted-create-manual').click()
}

test('a chat provider explains which providers support new agents and opens Add provider', async ({ page }) => {
  await start(page)
  await manual(page, 'agents-add')
  const why = page.getByTestId('specialized-no-base')
  await expect(why).toBeVisible()
  await expect(why).toContainText(/OpenCode.*chat.*Claude.*ChatGPT.*Antigravity.*DeepSeek/i)
  await why.getByTestId('specialized-connect').click()
  await expect(page.getByRole('heading', { name: 'Add provider' })).toBeVisible()
})

test('manual setup keeps the goal and protects it before the first edit', async ({ page }) => {
  await start(page)
  await manual(page, 'teams-group-add', idea)
  await expect(page.getByLabel(/Goal/)).toHaveValue(idea)
  await page.keyboard.press('Escape')
  await expect(page.getByTestId('ask-box')).toBeVisible()
})

test('Dynamic shows the minimum next to a single selection', async ({ page }) => {
  await start(page)
  await manual(page, 'teams-group-add')
  const form = page.getByTestId('team-form')
  await form.getByLabel('Name', { exact: true }).fill('Notes')
  await form.getByRole('checkbox', { name: 'OpenCode' }).check()
  await expect(form.getByRole('button', { name: 'Create team' })).toBeDisabled()
  await expect(form.getByText('Choose at least two agents')).toBeVisible()
})

test('Chat can open Providers directly without an agent', async ({ page }) => {
  await start(page, [])
  await page.getByRole('button', { name: 'Chat', exact: true }).first().click()
  await engineViewsReady(page)
  expect(await runtimeOpensPlace(page, { place: 'agents', providers: true, agentId: 'codex' })).toBe(false)
  expect(await runtimeOpensPlace(page, { place: 'agents', providers: false })).toBe(false)
  await runtimeOpensPlace(page, { place: 'agents', providers: true })
  await expect(page.getByTestId('connect-panes')).toBeVisible()
})

test('empty history never asks for a selection', async ({ page }) => {
  await page.route(/\/api\/runs(\?.*)?$/, (r) => r.fulfill({ json: [] }))
  await start(page, [])
  await page.getByTestId('rail-chat').click()
  await engineViewsReady(page)
  await runtimeOpensPlace(page, { place: 'runs' })
  await expect(page.getByTestId('runs-empty')).toHaveText('No runs yet')
  await expect(page.getByText('Select a run', { exact: true })).toHaveCount(0)
})

test('manual agent setup preserves instructions and asks before discarding', async ({ page }) => {
  await start(page)
  await manual(page, 'agents-add', idea)
  await expect(page.getByTestId('specialized-soul')).toHaveValue(idea)
  await page.setViewportSize({ width: 390, height: 844 })
  const label = page.getByTestId('specialized-base').getByText('Choose a provider')
  await expect(label).toBeVisible()
  expect(await label.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
  await page.keyboard.press('Escape')
  await expect(page.getByTestId('ask-box')).toBeVisible()
})

test('manual routine setup keeps the entire idea for correction when too long', async ({ page }) => {
  await start(page)
  await page.getByTestId('rail-chat').click()
  await engineViewsReady(page)
  await runtimeOpensPlace(page, { place: 'routines' })
  await page.getByRole('button', { name: 'New routine', exact: true }).first().click()
  const words = page.getByTestId('assisted-create-idea')
  await words.fill('가'.repeat(4001))
  await page.getByTestId('assisted-create-manual').click()
  await expect(page.getByTestId('assisted-create-error')).toContainText('4,000')
  await expect(words).toHaveValue('가'.repeat(4001))
  await words.fill(idea)
  await page.getByTestId('assisted-create-manual').click()
  await expect(page.getByLabel('Task instructions')).toHaveValue(idea)
  await page.keyboard.press('Escape')
  await expect(page.getByTestId('ask-box')).toBeVisible()
})

for (const [kind, field] of [['skill', 'Task'], ['eval', 'Eval description']]) {
  test('manual setup carries the idea into a new ' + kind, async ({ page }) => {
    await start(page)
    const studio = await openStudio(page)
    await studio.getByTestId('studio-view-skills').click()
    await page.getByTestId('repository-view-' + kind + 's').click()
    await page.getByRole('button', { name: 'New ' + kind, exact: true }).first().click()
    await page.getByTestId('assisted-create-idea').fill(idea)
    await page.getByTestId('assisted-create-manual').click()
    const editor = page.getByTestId(kind + '-editor')
    await expect(editor.getByRole('textbox', { name: field, exact: true })).toHaveValue(idea)
    await editor.getByRole('button', { name: 'Cancel', exact: true }).click()
    await expect(page.getByRole('button', { name: 'Discard', exact: true })).toBeVisible()
  })
}
