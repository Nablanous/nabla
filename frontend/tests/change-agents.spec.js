// 앱에 든 실제 Chat 화면과 사람 세션으로 누른다. 엔진 소켓만 가짜다. 격리된 서버의 에이전트만 바꾼다.
import { join } from 'node:path'
import { test, expect } from './nablaTest.js'
import { poolTeam } from '../src/lib/teamDoc.js'
import { engineAgent, provider, stubChatEngine, thread } from './chatEngineFixture.js'
import { serve, world } from './roomFixture.js'

const folder = process.env.NABLA_CHAT_SCREENSHOTS
const registry = '/api/registry/roster'
const decision = '/api/engine/capability-suggestions'
const model = { instanceId: 'codex', model: 'gpt-6.3-astra' }
const names = ['Copy editor', 'Proofreader', 'Researcher', 'Designer', 'Illustrator', 'Translator', 'Producer', 'Analyst', 'Reviewer', 'Writer', 'Publisher']
test.use({ viewport: { width: 1440, height: 960 }, reducedMotion: 'reduce' })
test.skip(process.env.NABLA_MOCK_E2E !== '1', 'Only on an isolated mock server')

async function openCard(page, changes, ask, theme = 'light', { teams, agents = [] } = {}) {
  await serve(page, world({ theme, access: { authenticated: true, via: 'session' } }))
  if (teams) await page.route((url) => url.pathname === '/api/structures' || url.pathname.startsWith('/api/structures/'), (route) => route.continue())
  const presses = []
  await page.route((url) => url.pathname === decision, (route) => {
    const { action } = route.request().postDataJSON()
    if (action !== 'preview') presses.push(action)
    return route.continue()
  })
  // 카드는 에이전트를 만든 뒤에 제안된다. 여기 시계(Date.now)는 파일에 찍히는 시각보다 십몇 밀리초까지 늦을 수 있다
  await page.waitForTimeout(50)
  const changesThread = thread('t-' + (changes[0] ?? teams[0]).id, 'Update the roster', { model, minutes: 0, turns: [{
    ask, seconds: 0, steps: [{ type: 'dynamic_tool', toolName: 'mcp__nabla-engine__nabla_change_agents', input: { changes, teams }, output: { shown: true } }],
  }] })
  await stubChatEngine(page, { threads: [changesThread], agents: agents.map(({ id, name, picture }) => engineAgent(id, name, { profile_icon: picture.icon, profile_color: picture.color, profile_head: picture.head })), providers: [provider('codex', 'codex', 'Codex', [[model.model, 'GPT-6.3 Astra']])] })
  await page.goto('/')
  await expect(page.getByTestId('runtime-chat')).toHaveAttribute('data-view', 'ready', { timeout: 20_000 })
  await page.getByText('Update the roster', { exact: true }).first().click()
  const card = page.locator('[data-nabla-build="nabla_change_agents"]')
  await expect(card).toBeVisible()
  if (teams && !changes.length) await expect(card.locator('ul').first().locator(':scope > li')).toHaveCount(teams.length)
  else if (teams) await expect(card.locator(':scope ul > li')).toHaveCount(changes.length + teams.length)
  else await expect(card.getByRole('listitem')).toHaveCount(changes.length)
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

for (const theme of folder ? ['light', 'dark'] : ['light']) {
  test('faces survive removal and reopening in ' + theme, async ({ page }) => {
    const [editor, writer, artist] = await create(page, ['Copy editor', 'Writer', 'Illustrator'])
    const image = await page.evaluate(() => {
      const canvas = Object.assign(document.createElement('canvas'), { width: 160, height: 160 })
      const ctx = canvas.getContext('2d')
      ctx.fillStyle = 'skyblue'
      ctx.fillRect(0, 0, 160, 160)
      ctx.fillStyle = 'gold'
      ctx.beginPath()
      ctx.arc(100, 60, 32, 0, Math.PI * 2)
      ctx.fill()
      ctx.fillStyle = 'teal'
      ctx.fillRect(0, 86, 160, 74)
      return canvas.toDataURL('image/webp')
    })
    const set = async (id, picture) => expect((await page.request.put(registry + '/' + id + '/picture', { data: { picture } })).ok()).toBeTruthy()
    await set(writer.id, { icon: 'bot', color: 'pink', head: 'antenna' })
    await set(artist.id, { image })
    const { card, shot } = await openCard(page, [
      { id: editor.id, action: 'edit', name: 'News editor', description: 'Reviews daily stories' },
      { id: writer.id, action: 'remove' },
      { id: artist.id, action: 'remove' },
    ], 'Rename the editor and remove the writer and illustrator.', theme)
    const faces = async () => {
      await expect(card.locator('[data-face="bot pink"]')).toHaveAttribute('data-head', 'antenna')
      await expect(card.locator('.agent-photo')).toHaveJSProperty('naturalWidth', 160)
    }
    await faces()
    await shot('wide-' + theme)
    if (folder) {
      await page.setViewportSize({ width: 390, height: 844 })
      await expect(card).toBeInViewport()
      await expect.poll(() => card.evaluate((node) => node.getBoundingClientRect().right)).toBeLessThanOrEqual(390)
      await shot('phone-' + theme)
      await page.setViewportSize({ width: 1440, height: 960 })
    }
    await card.getByRole('button', { name: 'Save and remove 2 agents' }).press('Enter')
    await expect(card.getByText('Removed', { exact: true })).toHaveCount(2)
    await faces()
    await page.reload()
    await page.getByText('Update the roster', { exact: true }).first().click()
    await expect(card.getByText('Removed', { exact: true })).toHaveCount(2)
    await faces()
    await shot('removed-' + theme)
  })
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

for (const theme of folder ? ['light', 'dark'] : ['light']) {
  test('one approval saves two teams around a name conflict in ' + theme, async ({ page }) => reviewTeams(page, false))
  test('reload team progress in ' + theme, async ({ page }) => reviewTeams(page, true))

  async function reviewTeams(page, teamsOnly) {
    const agents = await create(page, ['Editor', 'Writer', 'Researcher'])
    const [editor, writer, researcher] = agents
    const teams = ['Story desk', 'Fact check', 'Morning edition'].map((name, index) => ({
      id: editor.id + '_team_' + index, name, lead: agents[index].id,
      goal: ['Prepare the week’s feature stories.', 'Check the sources.', 'Publish the morning briefing.'][index],
      members: [
        { agent: editor.id, role: 'Editor', task: 'Review the final draft.' },
        { agent: writer.id, role: 'Reporter', task: 'Write the story.' },
        { agent: researcher.id, role: 'Fact checker', task: 'Check each source.' },
      ],
    }))
    const url = (team) => '/api/structures/' + team.id
    try {
      const pictures = [
        { icon: 'bot', color: 'teal', head: 'antenna' },
        { icon: 'pen', color: 'pink', head: 'cat' },
        { icon: 'flask', color: 'blue', head: 'port' },
      ]
      for (const [index, agent] of agents.entries()) {
        agent.picture = pictures[index]
        expect((await page.request.put(registry + '/' + agent.id + '/picture', { data: { picture: agent.picture } })).ok()).toBeTruthy()
      }
      // 제안한 뒤 같은 아이디로 다른 팀이 생긴 상황도 실제 서버에서 만든다.
      const existing = poolTeam({ name: 'Archive', lead: editor.id, members: agents.map(({ id }) => ({ agent_ref: id })) })
      existing.meta.id = teams[1].id
      expect((await page.request.post('/api/structures', { data: existing })).ok()).toBeTruthy()
      const { card, presses, shot } = await openCard(page,
        teamsOnly ? [] : [{ id: editor.id, action: 'edit', name: 'News editor' }],
        teamsOnly ? 'Create three newsroom teams.' : 'Rename the editor and create three newsroom teams.', theme, { teams, agents })
      const expand = card.getByRole('button', { name: 'Show Story desk' })
      if (!teamsOnly) await expand.press('Enter')
      await expect(expand).toHaveAttribute('aria-expanded', 'true')
      await expect(card.getByText(teams[0].goal)).toBeVisible()
      const capture = async (state) => {
        if (!folder) return
        for (const width of [1440, 390]) {
          await page.setViewportSize({ width, height: width === 390 ? 1000 : 960 })
          await card.scrollIntoViewIfNeeded()
          await expect(card).toBeInViewport()
          await expect.poll(() => card.evaluate((node) => node.getBoundingClientRect().right)).toBeLessThanOrEqual(width)
          await shot([state, width, theme].join('-'))
        }
        await page.setViewportSize({ width: 1440, height: 960 })
      }
      if (!teamsOnly) {
        await expect(card.locator('[data-face="bot teal"]')).toHaveCount(3)
        await capture('review')
      }
      await card.getByRole('button', { name: teamsOnly ? 'Create 3 teams' : 'Save 4 changes' }).press('Enter')
      await expect(card.getByText('Created', { exact: true })).toHaveCount(2)
      await expect(card.getByRole('button', { name: 'Retry' })).toBeVisible()
      expect(presses).toEqual(teamsOnly ? [] : ['accept'])
      if (teamsOnly) {
        await page.reload()
        await page.getByText('Update the roster', { exact: true }).first().click()
        await expect(card).toBeVisible()
        await capture('reload')
        await expect(card.getByText('Created', { exact: true })).toHaveCount(2)
        await card.getByRole('button', { name: 'Create 1 team' }).press('Enter')
        await expect(card.getByText('A team with this ID already exists')).toBeVisible()
      } else await capture('partial')
      for (const team of [teams[0], teams[2]]) {
        const saved = await page.request.get(url(team))
        expect(saved.ok()).toBeTruthy()
        const { meta, graph, policy } = await saved.json()
        expect(meta).toMatchObject({ id: team.id, name: team.name, description: team.goal })
        expect(graph.nodes.map((node) => node.agent_ref)).toEqual(team.members.map((member) => member.agent))
        expect(graph.nodes.find((node) => node.id === policy.orchestration.conductor).agent_ref).toBe(team.lead)
      }
      expect((await (await page.request.get(url(teams[1]))).json()).meta.name).toBe('Archive')
      expect((await (await page.request.get(registry + '/' + editor.id)).json()).name).toBe(teamsOnly ? 'Editor' : 'News editor')
    } finally {
      for (const team of teams) await page.request.delete(url(team))
      for (const { id } of agents) await page.request.delete(registry + '/' + id)
    }
  }
}
