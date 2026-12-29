// 앱에 든 실제 Chat 화면과 사람 세션으로 누른다. 엔진 소켓만 가짜다. 격리된 서버의 에이전트만 바꾼다.
import { join } from 'node:path'
import { test, expect } from './nablaTest.js'
import { provider, stubChatEngine, thread } from './chatEngineFixture.js'
import { serve, world } from './roomFixture.js'

const folder = process.env.NABLA_CHAT_SCREENSHOTS
const registry = '/api/registry/roster'
const decision = '/api/engine/capability-suggestions'
const model = { instanceId: 'codex', model: 'gpt-6.3-astra' }
const names = ['Copy editor', 'Proofreader', 'Researcher', 'Designer', 'Illustrator', 'Translator', 'Producer', 'Analyst', 'Reviewer', 'Writer', 'Publisher']
test.use({ viewport: { width: 1440, height: 960 }, reducedMotion: 'reduce' })
test.skip(process.env.NABLA_MOCK_E2E !== '1', 'Only on an isolated mock server')

async function openCard(page, changes, ask) {
  await serve(page, world({ theme: 'light', access: { authenticated: true, via: 'session' } }))
  const presses = []
  await page.route((url) => url.pathname === decision, (route) => {
    const { action } = route.request().postDataJSON()
    if (action !== 'preview') presses.push(action)
    return route.continue()
  })
  // 카드는 에이전트를 만든 뒤에 제안된다. 여기 시계(Date.now)는 파일에 찍히는 시각보다 십몇 밀리초까지 늦을 수 있다
  await page.waitForTimeout(50)
  const changesThread = thread('t-' + changes[0].id, 'Update the roster', { model, minutes: 0, turns: [{
    ask, seconds: 0, steps: [{ type: 'dynamic_tool', toolName: 'mcp__nabla-engine__nabla_change_agents', input: { changes }, output: { shown: true } }],
  }] })
  await stubChatEngine(page, { threads: [changesThread], providers: [provider('codex', 'codex', 'Codex', [[model.model, 'GPT-6.3 Astra']])] })
  await page.goto('/')
  await expect(page.getByTestId('runtime-chat')).toHaveAttribute('data-view', 'ready', { timeout: 20_000 })
  await page.getByText('Update the roster', { exact: true }).first().click()
  const card = page.locator('[data-nabla-build="nabla_change_agents"]')
  await expect(card).toBeVisible()
  await expect(card.getByRole('listitem')).toHaveCount(changes.length)
  const shot = async (state) => {
    if (folder) await page.screenshot({ path: join(folder, 'card-' + state + '.png') })
  }
  return { card, presses, shot }
}

async function create(page, list) {
  const prefix = 'fixture_' + Math.random().toString(36).slice(2, 9)
  const agents = list.map((name, n) => ({ id: prefix + '_' + n, name, runtime: 'cli', harness_mode: 'inherit', engine: { model_id: 'claude-code' } }))
  for (const agent of agents) expect((await page.request.post(registry, { data: agent })).ok()).toBeTruthy()
  return agents
}

test('one press removes all eleven named agents', async ({ page }) => {
  const agents = await create(page, names)
  const { card, presses, shot } = await openCard(page, agents.map(({ id }) => ({ id, action: 'remove' })), 'Remove the eleven agents from the old publishing team.')
  for (const name of names) await expect(card.getByText(name, { exact: true })).toBeVisible()
  const remove = card.getByRole('button', { name: 'Remove 11 agents' })
  await expect(remove).toBeVisible()
  await shot('before')
  expect(presses).toEqual([])
  await remove.click()
  await expect(card.getByText('Removed', { exact: true })).toHaveCount(11, { timeout: 20000 })
  await shot('after')
  expect(presses).toEqual(['accept'])
  for (const { id } of agents) expect((await page.request.get(registry + '/' + id)).status()).toBe(404)
})

test('review mixed changes side by side and cancel without writing', async ({ page }) => {
  const agents = await create(page, names.slice(0, 2))
  try {
    const { card, presses, shot } = await openCard(page, [{ id: agents[0].id, action: 'edit', name: 'News editor', description: 'Reviews daily stories' },
      { id: agents[1].id, action: 'remove' }], 'Rename the editor and remove the proofreader.')
    await expect(card.getByText('News editor', { exact: false })).toBeVisible()
    await expect(card.getByRole('button', { name: 'Save and remove 1 agent' })).toBeVisible()
    await shot('mixed')
    await card.getByRole('button', { name: 'Cancel' }).click()
    await expect(card.getByText('Cancelled', { exact: true })).toBeVisible()
    expect(presses).toEqual(['dismiss'])
    for (const { id, name } of agents) expect((await (await page.request.get(registry + '/' + id)).json()).name).toBe(name)
  } finally {
    for (const { id } of agents) await page.request.delete(registry + '/' + id)
  }
})

test('review web instructions and retry a busy save without approving hidden text', async ({ page }) => {
  const agents = await create(page, names.slice(0, 4))
  const instructions = 'Read https://example.org/guide'
  try {
    const prompt = registry + '/' + agents[2].id + '/system-prompt'
    const { version } = await (await page.request.get(prompt)).json()
    expect((await page.request.put(prompt, { data: { text: 'Review every page.', base_version: version } })).ok()).toBeTruthy()
    const { card } = await openCard(page, [
      { id: agents[0].id, action: 'edit', instructions },
      { id: agents[1].id, action: 'edit', instructions: '{"password": "example"}' },
      { id: agents[2].id, action: 'remove' },
      { id: agents[3].id, action: 'edit', instructions: 'Read /home/private-folder' },
    ], 'Review changes to the publishing team.')
    await expect(card).toContainText(instructions)
    await expect(card).toContainText('Instructions will also be removed.')
    await expect(card).not.toContainText('password')
    await expect(card).not.toContainText('private-folder')
    await expect(card).toContainText('folder on this computer')
    await expect(card.getByRole('button', { name: 'Cancel' })).toBeVisible()
    const save = card.getByRole('button', { name: 'Save and remove 1 agent' })
    await page.route((url) => url.pathname === decision, async (route) => {
      const { versions } = route.request().postDataJSON()
      expect(Object.keys(versions)).toEqual([agents[0].id, agents[2].id])
      await route.fulfill({ json: { status: 'failed', retryable: true, rows: [] } })
    }, { times: 1 })
    await save.click()
    await expect(card).toContainText('Try again')
    await save.click()
    await expect(card.getByText('Saved', { exact: true })).toBeVisible()
    await expect(card.getByText('Removed', { exact: true })).toBeVisible()
    expect((await (await page.request.get(registry + '/' + agents[0].id + '/system-prompt')).json()).text).toBe(instructions)
    expect((await (await page.request.get(registry + '/' + agents[1].id + '/system-prompt')).json()).text).toBe('')
  } finally {
    for (const { id } of agents) await page.request.delete(registry + '/' + id)
  }
})
