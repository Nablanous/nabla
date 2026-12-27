// 에이전트 상세의 장착판(D769) - 특화 에이전트에 스킬 · Studio 도구 · Custom MCP 를 붙이고 떼는 일, 고르기 창이 막는 줄과 그 까닭, 기본 에이전트와 고칠 수 없는 에이전트에 서지 않는 단추.
// 앞 묶음은 격리 mock 인스턴스의 실제 서버로 돈다 - 화면에 선 것이 로스터 · 도구 · 스킬 문서에 정말 적혔는지까지 잰다. 등록하는 MCP 서버의 명령은 지어낸 것이고 아무것도 띄우지 않는다.
// 뒤 묶음은 로스터 · 도서관 · 엔진 목록을 스텁한다. 무엇이 장착된 것인지의 판정 표는 tests/surface/test_equipment_logic.py, Studio 쪽에서 붙이는 길은 studio-library.spec.js 에 있다.
import { test, expect } from './nablaTest.js'
import { HUB_ROSTER, HUB_STATUSES, SERVERS, SKILLS, specialized, stubLibrary, stubPictures } from './agentHubFixtures.js'
import { openAgentCard, openAgentHub, openBaseAgent } from './agentHub.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { conn, stubApps } from './apps-fixtures.js'
import { engineRow, engineStatus, stubEngineAgents, stubEngineChat } from './engineFixture.js'
import { API, MOCK, librarySeeds, uid } from './librarySeeds.js'
import { MAX_AGENT_SKILLS } from '../src/lib/skills.js'

const board = (page) => page.getByTestId('agent-equipment')
const group = (page, title) => board(page).getByRole('region', { name: title, exact: true })
const held = (page, title) => group(page, title).locator('[data-equipment]')
const picker = (page) => page.getByTestId('equip-picker')
const item = (page, name) => page.getByTestId('context-menu').getByRole('menuitem', { name, exact: true })
const addButton = (page, name) => board(page).getByRole('button', { name, exact: true })

/** 앱 묶음의 Add → Custom MCP → 고르기 창 */
async function openServerPicker(page) {
  await addButton(page, 'Add app').click()
  await item(page, 'Custom MCP').click()
  await expect(picker(page)).toBeVisible()
}

test.describe('on the real library', () => {
  test.skip(!MOCK, 'Writes agents, skills, tools and MCP servers into the data root — needs the isolated NABLA_MOCK=1 instance.')

  // 화면이 바뀌려면 서버의 파일 쓰기와 로스터 다시 읽기가 끝나야 한다 - 바쁜 PC 에서는 5초를 넘긴다
  test.describe.configure({ timeout: 90_000 })
  const saved = expect.configure({ timeout: 20_000 })

  const seed = librarySeeds(test)

  // 문서에 적힌 것 - 스킬 파일 · MCP 서버는 에이전트의 문서에, Studio 도구는 도구의 문서에 산다
  const written = async (agent, tool) => {
    const { harness = {} } = await seed.get(`/api/registry/roster/${agent}`)
    return { skills: harness.skills ?? [], servers: harness.mcp ?? [], ...(tool && { tool: (await seed.get(`/api/studio/tools/${tool}`)).attachedAgentIds }) }
  }
  async function openAgent(page, id) {
    await page.goto('/')
    await openAgentHub(page)
    await openAgentCard(page, id)
    await saved(board(page)).toBeVisible()
  }

  test('a skill, a Studio tool and a custom MCP server go on an agent, survive a reload and come off again', async ({ page }) => {
    const id = uid()
    const [agent, skill, tool, server] = [`e2e-kit-${id}`, `e2e_kit_${id}`, `e2e_tool_${id}`, `e2e-srv-${id}`]
    await seed.agent(agent, `Kit agent ${id}`)
    await seed.skill(skill, `Kit skill ${id}`)
    await seed.tool(tool, `Kit tool ${id}`)
    await seed.server(server, `Kit server ${id}`)
    await openAgent(page, agent)
    for (const title of ['Apps', 'Skills', 'Tools']) await saved(held(page, title)).toHaveCount(0)

    await addButton(page, 'Add skill').click()
    const skills = page.getByTestId('skill-picker')
    await expect(skills.getByRole('heading', { name: `Attach a skill to Kit agent ${id}` })).toBeVisible()
    await skills.getByTestId(`pick-skill-${skill}`).click()
    await expect(skills).toHaveCount(0)
    await saved(held(page, 'Skills')).toHaveText([`Kit skill ${id}`])

    await addButton(page, 'Add tool').click()
    await expect(picker(page).getByRole('heading', { name: 'Add tool' })).toBeVisible()
    await picker(page).getByTestId(`pick-tool-${tool}`).click()
    await expect(picker(page)).toHaveCount(0)
    await saved(held(page, 'Tools')).toHaveText([`Kit tool ${id}`])

    await openServerPicker(page)
    await expect(picker(page).getByRole('heading', { name: 'Add custom MCP' })).toBeVisible()
    await picker(page).getByTestId(`pick-mcp-${server}`).click()
    await expect(picker(page)).toHaveCount(0)
    await saved(held(page, 'Apps')).toHaveText([`Kit server ${id}`])
    expect(await written(agent, tool)).toEqual({ skills: [`${skill}.md`], servers: [server], tool: [agent] })

    // 화면이 기억하는 것이 아니라 문서가 말하는 것이다. 고르기 창은 이미 붙은 줄에 체크를 세우고 다시 붙이지 않는다
    await page.reload()
    await openAgentHub(page)
    await openAgentCard(page, agent)
    await saved(held(page, 'Apps')).toHaveText([`Kit server ${id}`])
    await saved(held(page, 'Skills')).toHaveText([`Kit skill ${id}`])
    await saved(held(page, 'Tools')).toHaveText([`Kit tool ${id}`])
    await addButton(page, 'Add tool').click()
    await expect(picker(page).getByTestId(`pick-tool-${tool}`)).toHaveAttribute('aria-pressed', 'true')
    await expect(picker(page).getByTestId(`pick-tool-${tool}`)).toBeDisabled()
    await picker(page).getByRole('button', { name: 'Close', exact: true }).click()

    await held(page, 'Skills').hover()
    await group(page, 'Skills').getByRole('button', { name: `Detach Kit skill ${id}` }).click()
    await saved(held(page, 'Skills')).toHaveCount(0)
    await held(page, 'Tools').hover()
    await group(page, 'Tools').getByRole('button', { name: `Remove Kit tool ${id}` }).click()
    await saved(held(page, 'Tools')).toHaveCount(0)
    await held(page, 'Apps').hover()
    await group(page, 'Apps').getByRole('button', { name: `Remove Kit server ${id}` }).click()
    await saved(held(page, 'Apps')).toHaveCount(0)
    expect(await written(agent, tool)).toEqual({ skills: [], servers: [], tool: [] })
  })

  test('a tool that runs on an MCP server brings the server along, and leaves with it', async ({ page }) => {
    const id = uid()
    const [agent, tool, server] = [`e2e-kit-${id}`, `e2e_tool_${id}`, `e2e-srv-${id}`]
    await seed.agent(agent, `Kit agent ${id}`)
    await seed.server(server, `Kit server ${id}`)
    await seed.tool(tool, `Kit lookup ${id}`, { operation: 'mcp', expression: '', serverId: server, toolName: 'lookup' })
    await openAgent(page, agent)

    await addButton(page, 'Add tool').click()
    await picker(page).getByTestId(`pick-tool-${tool}`).click()
    await saved(held(page, 'Tools')).toHaveText([`Kit lookup ${id}`])
    await saved(held(page, 'Apps')).toHaveText([`Kit server ${id}`])          // 서버 없이는 부를 수 없는 도구다
    expect(await written(agent, tool)).toEqual({ skills: [], servers: [server], tool: [agent] })

    await held(page, 'Apps').hover()
    await group(page, 'Apps').getByRole('button', { name: `Remove Kit server ${id}` }).click()
    await saved(held(page, 'Apps')).toHaveCount(0)
    await saved(held(page, 'Tools')).toHaveCount(0)
    expect(await written(agent, tool)).toEqual({ skills: [], servers: [], tool: [] })
  })

  test('the picker greys out a server an agent cannot run, says why, and the server refuses the same ones', async ({ page, request }) => {
    const id = uid()
    const agent = `e2e-kit-${id}`
    await seed.agent(agent, `Kit agent ${id}`)
    const cases = [
      ['fine', {}, null],
      ['secret', { secret_env: ['E2E_KIT_TOKEN'] }, 'Needs a secret. Works in teams'],
      ['off', { enabled: false }, 'Turned off'],
      ['vars', { env: { E2E_KIT_REGION: 'eu' } }, 'Uses variables. Works in teams'],
      ['remote', { transport: 'http', command: undefined, args: undefined, url: 'http://127.0.0.1:9/mcp' }, 'Remote server. Works in teams'],
    ]
    for (const [name, extra] of cases) await seed.server(`e2e-${name}-${id}`, `Kit ${name} ${id}`, { notes: `Notes of ${name}`, ...extra })
    await openAgent(page, agent)
    await openServerPicker(page)
    for (const [name, , why] of cases) {
      const row = picker(page).getByTestId(`pick-mcp-e2e-${name}-${id}`)
      await expect(row).toHaveAccessibleName(`Kit ${name} ${id}`)
      await expect(row.locator('.pick-name + span')).toHaveText(why ?? `Notes of ${name}`)       // 막힌 줄은 설명 대신 까닭이 선다
      if (why) await expect(row).toBeDisabled()
      else await expect(row).toBeEnabled()
      const answer = await request.post(`${API}/api/studio/attachments`, { data: { kind: 'mcp', id: `e2e-${name}-${id}`, agentId: agent, attached: true } })
      expect(answer.status(), name).toBe(why ? 400 : 200)
    }
    expect((await written(agent)).servers).toEqual([`e2e-fine-${id}`])
  })

  test('an agent holds six Studio tools - the seventh is refused in one line under the group and the six stay', async ({ page }) => {
    const id = uid()
    const agent = `e2e-kit-${id}`
    await seed.agent(agent, `Kit agent ${id}`)
    for (let n = 1; n <= 7; n += 1) {
      await seed.tool(`e2e_tool${n}_${id}`, `Kit tool ${n}`)
      if (n < 7) await seed.equip('tool', `e2e_tool${n}_${id}`, agent)
    }
    await openAgent(page, agent)
    const six = [1, 2, 3, 4, 5, 6].map((n) => `Kit tool ${n}`)
    await saved(held(page, 'Tools')).toHaveText(six)
    await addButton(page, 'Add tool').click()
    await picker(page).getByTestId(`pick-tool-e2e_tool7_${id}`).click()
    const refusal = group(page, 'Tools').getByRole('alert')
    await saved(refusal).toHaveText("Couldn't add this — an agent holds up to 6 Studio tools")
    await saved(held(page, 'Tools')).toHaveText(six)
    // 자리가 나면 붙고, 앞의 까닭은 걷힌다
    await held(page, 'Tools').first().hover()
    await group(page, 'Tools').getByRole('button', { name: 'Remove Kit tool 1' }).click()
    await saved(refusal).toHaveCount(0)
    await addButton(page, 'Add tool').click()
    await picker(page).getByTestId(`pick-tool-e2e_tool7_${id}`).click()
    await saved(held(page, 'Tools')).toHaveText(['Kit tool 2', 'Kit tool 3', 'Kit tool 4', 'Kit tool 5', 'Kit tool 6', 'Kit tool 7'])
  })

  test('a name on the board opens that thing in Studio, and a group title opens its library', async ({ page }) => {
    const id = uid()
    const [agent, tool, server] = [`e2e-kit-${id}`, `e2e_tool_${id}`, `e2e-srv-${id}`]
    await seed.agent(agent, `Kit agent ${id}`)
    await seed.tool(tool, `Kit tool ${id}`)
    await seed.server(server, `Kit server ${id}`)
    for (const [kind, one] of [['tool', tool], ['mcp', server]]) await seed.equip(kind, one, agent)
    await openAgent(page, agent)
    const studio = page.getByTestId('builder-studio')
    const back = async () => {
      await page.getByTestId('studio-close').click()
      await saved(studio).toHaveCount(0)
      await saved(board(page)).toBeVisible()                                  // Studio 를 닫으면 열려 있던 에이전트의 상세다
    }

    await held(page, 'Tools').getByRole('button', { name: `Kit tool ${id}`, exact: true }).click()
    await saved(studio.getByTestId('studio-tool')).toHaveAttribute('data-tool', tool)
    await back()
    await held(page, 'Apps').getByRole('button', { name: `Kit server ${id}`, exact: true }).click()
    await saved(studio.getByTestId('studio-server')).toHaveAttribute('data-server', server)
    await back()
    for (const [title, view] of [['apps', 'studio-apps'], ['skills', 'skills-tab'], ['tools', 'studio-tools']]) {
      const open = page.getByTestId(`agent-manage-${title}`)
      await expect(open).toHaveAttribute('title', `Manage ${title} in Studio`)
      await open.click()
      await saved(studio.getByTestId(view)).toBeVisible()
      await back()
    }
  })

  test('a base agent takes no tool and no server, not even when asked directly', async ({ request }) => {
    const id = uid()
    await seed.tool(`e2e_tool_${id}`, `Kit tool ${id}`)
    await seed.server(`e2e-srv-${id}`, `Kit server ${id}`)
    for (const [kind, target] of [['tool', `e2e_tool_${id}`], ['mcp', `e2e-srv-${id}`]]) {
      const answer = await request.post(`${API}/api/studio/attachments`, { data: { kind, id: target, agentId: 'claude', attached: true } })
      expect([answer.status(), (await answer.json()).detail]).toEqual([400, 'Choose an existing, editable specialized agent'])
    }
  })
})

// ── 스텁으로 재는 것 ─────────────────────────────────────────────────────────────────────────────────────────────────

const EDITABLE = specialized('code-reviewer', 'Code reviewer', 'claude', undefined, { harness: { skills: ['review_checklist.md', 'code_review.md'], mcp: ['sentry', 'warehouse'] }, provenance: { source: 'form', made_as: 'custom' } })
const rosterWith = (...agents) => HUB_ROSTER.map((a) => agents.find((one) => one.id === a.id) ?? a)
const WITH_APPS = { id: 'code-reviewer', name: 'Code reviewer', reachable: true, warnings: [], connections: [conn('github', { credential: 'bearer' }), conn('filesystem')] }

/** 로스터 · 도서관 · 앱 · 엔진 목록이 지어낸 표본인 Agent Hub. 붙이고 떼는 요청은 `writes` 에 남고, `answer(번째)` 가 그 답을 정한다(없으면 받아들인다) */
async function openHub(page, { roster = rosterWith(EDITABLE), library = {}, apps = [WITH_APPS], native = null, engine = null, inventory = {}, alone = {}, answer = null } = {}) {
  await stubAgentsTab(page, { roster, statuses: { ...HUB_STATUSES, ...Object.fromEntries(roster.map((a) => [a.id, HUB_STATUSES['code-reviewer']])) } })
  await stubPictures(page)
  await stubLibrary(page, library)
  await stubApps(page, { agents: apps })
  if (native) await page.route((url) => url.pathname.startsWith('/api/apps/native/'), (route) => route.fulfill({ json: native }))   // 에이전트의 제 설정에 든 앱 - 없으면 라우트가 없는 판(404)이다
  if (engine) {
    await stubEngineChat(page, { statuses: [engineStatus()] })
    await stubEngineAgents(page, { agents: engine })
  }
  await page.route('**/api/registry/roster/*/inventory', (route) => {
    const id = decodeURIComponent(new URL(route.request().url()).pathname.split('/').at(-2))
    return route.fulfill({ json: { agent_id: id, harness: 'claude', supported: Boolean(inventory[id]), isolated: Boolean(alone[id]), attached: alone[id] ?? [],
      mcp: inventory[id] ? { error: null, items: inventory[id] } : null, plugins: null, live: null } })
  })
  const writes = []
  await page.route((url) => url.pathname === '/api/studio/attachments', async (route) => {
    writes.push(route.request().postDataJSON())
    const reply = await answer?.(writes.length)
    return reply === 'abort' ? route.abort('connectionrefused') : route.fulfill(reply ?? { json: writes.at(-1) })
  })
  await openAgents(page)
  return { writes }
}

test('the board says what an agent carries: apps as faces, skills and tools as lines, and a × only where the pointer or the focus is', async ({ page }) => {
  await openHub(page)
  await openAgentCard(page, 'code-reviewer')
  await expect(board(page).getByRole('heading', { level: 2 })).toHaveText(['Apps', 'Skills', 'Tools', 'Built in'])
  await expect(held(page, 'Apps')).toHaveText(['GitHub', 'Filesystem', 'Sentry', 'Data warehouse'])       // 이은 앱이 먼저, MCP 서버가 뒤다. 아는 앱의 서버는 그 앱의 이름이다
  await expect(held(page, 'Skills')).toHaveText(['Review checklist', 'Code review'])
  await expect(held(page, 'Tools')).toHaveText(['Diff summary'])
  await expect(held(page, 'Built in')).toHaveText(['Read files', 'Search files', 'Edit files', 'Terminal', 'Web', 'Subagents', 'Workflows'])
  await expect(group(page, 'Built in').getByRole('button')).toHaveCount(0)                                 // 하네스가 처음부터 가진 것은 누르는 것이 아니다
  const sizes = (title, face) => held(page, title).evaluateAll((els, pick) => els.map((el) => { const box = el.querySelector(pick).getBoundingClientRect(); return `${box.width}x${box.height}` }), face)
  expect(new Set(await sizes('Apps', '.app-icon'))).toEqual(new Set(['40x40']))
  for (const title of ['Skills', 'Tools', 'Built in']) expect(new Set(await sizes(title, 'svg')), title).toEqual(new Set(['16x16']))
  for (const title of ['Skills', 'Tools', 'Built in']) expect(new Set(await held(page, title).evaluateAll((els) => els.map((el) => el.getBoundingClientRect().height))), title).toEqual(new Set([32]))

  // × 는 쉴 때 숨고 포인터나 키보드가 그 줄에 들면 선다. 앱은 앱 창에서 빼므로 타일에 × 가 없다
  for (const name of ['GitHub', 'Filesystem']) await expect(group(page, 'Apps').getByRole('button', { name: `Remove ${name}` })).toHaveCount(0)
  for (const [title, name] of [['Apps', 'Remove Sentry'], ['Skills', 'Detach Code review'], ['Tools', 'Remove Diff summary']]) {
    const cross = group(page, title).getByRole('button', { name, exact: true })
    const shade = cross.locator('xpath=..')
    await page.mouse.move(0, 0)
    await expect(shade, name).toHaveCSS('opacity', '0')
    await cross.locator('xpath=../..').hover()
    await expect(shade, name).toHaveCSS('opacity', '1')
    await page.mouse.move(0, 0)
    await expect(shade, name).toHaveCSS('opacity', '0')
    await cross.focus()
    await expect(shade, name).toHaveCSS('opacity', '1')
    await cross.blur()
  }
})

test('a base agent shows the servers its own CLI reads, and nothing there can be attached or taken off', async ({ page }) => {
  const claude = { ...HUB_ROSTER[0], source: 'user' }
  const cli = (name, extra = {}) => ({ name, transport: 'stdio', target: 'npx', source: 'user', status: 'configured', toggle: { available: true, reason: null }, ...extra })
  await openHub(page, { roster: rosterWith(claude), apps: [{ id: 'claude-code', name: 'Claude Code', reachable: true, warnings: [], connections: [conn('github', { credential: 'bearer' })] }],
    inventory: { 'claude-code': [cli('figma', { transport: 'http', status: 'needs_auth' }), cli('team-wiki', { status: 'failed' }), cli('house-notes'), cli('old-one', { status: 'disabled' }), cli('mail someone@example.test')] } })
  await openBaseAgent(page, 'claude-code')
  await expect(board(page).getByRole('heading', { level: 2 })).toHaveText(['Apps', 'Skills', 'Built in'])       // 사람이 도구를 더할 수 없으므로 Tools 묶음도 없다
  // 꺼 둔 서버는 닿지 않으므로 서지 않고, 이름에 든 메일은 그리지 않는다(D703). 고칠 것이 있는 서버만 이름 아래에 낱말이 서고(D769) 툴팁도 같은 말이다
  await expect(held(page, 'Apps')).toHaveText(['GitHub', 'FigmaSign-in needed', "team-wikiCan't connect", 'house-notes', 'mail'])
  const tile = (id) => group(page, 'Apps').locator(`[data-cli-server="${id}"]`)
  await expect(tile('figma')).toHaveAttribute('title', 'Figma, Sign-in needed')
  await expect(tile('team-wiki')).toHaveAttribute('title', "team-wiki, Can't connect")
  await expect(tile('house-notes')).toHaveAttribute('title', 'house-notes - npx')
  await expect(group(page, 'Apps').getByRole('button', { name: /^Remove / })).toHaveCount(0)
  for (const id of ['figma', 'team-wiki', 'house-notes']) expect(await tile(id).evaluate((el) => el.tagName), id).not.toBe('BUTTON')
  // Add 는 고를 길이 하나라 메뉴 없이 앱 창을 바로 연다
  await expect(addButton(page, 'Add app')).toHaveAttribute('aria-haspopup', 'dialog')
  await addButton(page, 'Add app').click()
  await expect(page.getByTestId('agent-apps-view')).toBeVisible()
  await expect(page.getByTestId('context-menu')).toHaveCount(0)
})

test('an agent whose runs leave the CLI’s own servers out shows only the ones set in its Studio form', async ({ page }) => {
  const form = { ...HUB_ROSTER.find((a) => a.id === 'code-reviewer'), agent_class: 'base', specialized: true, provenance: { source: 'form', origin: 'studio opencode · primary' } }
  const cli = (name) => ({ name, transport: 'stdio', target: 'npx', source: 'user', status: 'configured', toggle: { available: true, reason: null } })
  const own = { 'code-reviewer': [cli('house-notes'), cli('warehouse')] }
  await openHub(page, { roster: rosterWith(form), inventory: own, alone: { 'code-reviewer': ['warehouse'] } })
  await openAgentCard(page, 'code-reviewer')
  await expect(held(page, 'Apps')).toHaveText(['GitHub', 'Filesystem', 'Data warehouse'])
  await expect(group(page, 'Apps').locator('[data-cli-server]')).toHaveCount(0)
  await expect(group(page, 'Apps').getByRole('button', { name: /^Remove / })).toHaveCount(0)      // 붙이고 떼는 곳은 그 폼이다
})

test('an agent that ships with Nabla shows what it holds, and every way to change it is gone or says why', async ({ page }) => {
  const shipped = { ...EDITABLE, source: 'builtin', provenance: {} }
  await openHub(page, { roster: rosterWith(shipped) })
  await openAgentCard(page, 'code-reviewer')
  await expect(held(page, 'Apps')).toHaveText(['GitHub', 'Filesystem', 'Sentry', 'Data warehouse'])
  await expect(held(page, 'Skills')).toHaveText(['Review checklist', 'Code review'])
  await expect(held(page, 'Tools')).toHaveText(['Diff summary'])
  await expect(board(page).getByRole('button', { name: /^(Remove|Detach) / })).toHaveCount(0)
  await expect(addButton(page, 'Add tool')).toHaveCount(0)
  await expect(addButton(page, 'Add skill')).toBeDisabled()
  await expect(addButton(page, 'Add skill')).toHaveAttribute('title', 'Built-in agent — not editable here')
  await addButton(page, 'Add app').click()                                     // 앱은 이 PC 의 연결이라 남는다 - Custom MCP 를 고르는 길만 없다
  await expect(page.getByTestId('agent-apps-view')).toBeVisible()
  await expect(page.getByTestId('context-menu')).toHaveCount(0)
})

test('a second account of a provider takes skills but no tools and no servers of its own', async ({ page }) => {
  const second = { ...EDITABLE, account: 'work', harness: { skills: ['code_review.md'] } }
  await openHub(page, { roster: rosterWith(second), library: { tools: [] } })
  await openAgentCard(page, 'code-reviewer')
  await expect(board(page).getByRole('heading', { level: 2 })).toHaveText(['Apps', 'Skills', 'Built in'])
  await expect(addButton(page, 'Add skill')).toBeEnabled()
  await expect(group(page, 'Skills').getByRole('button', { name: 'Detach Code review' })).toHaveCount(1)
  await expect(addButton(page, 'Add app')).toHaveAttribute('aria-haspopup', 'dialog')
})

test('where no app can reach the agent, Add goes straight to the custom MCP list', async ({ page }) => {
  const reason = "Not available for this agent's runner"
  await openHub(page, { apps: [{ ...WITH_APPS, reachable: false, reason, connections: [] }], native: { supported: false, reason, apps: [] } })
  await openAgentCard(page, 'code-reviewer')
  await expect(held(page, 'Apps')).toHaveText(['Sentry', 'Data warehouse'])
  await addButton(page, 'Add app').click()
  await expect(picker(page).getByRole('heading', { name: 'Add custom MCP' })).toBeVisible()
  await expect(page.getByTestId('context-menu')).toHaveCount(0)
})

test('a server that Chat does not load says it runs in teams only, and a read-only agent greys out the tools it lost', async ({ page }) => {
  await openHub(page, { engine: [engineRow('code-reviewer', 'Code reviewer', { enabled: true, mcpServers: ['sentry'], permissionCeiling: 'plan' })] })
  await openAgentCard(page, 'code-reviewer')
  const tile = (id) => group(page, 'Apps').locator(`button[data-server="${id}"]`)
  await expect(tile('warehouse')).toHaveAttribute('title', 'Data warehouse, runs in teams only')
  await expect(tile('warehouse').locator('.app-tile-word')).toHaveText('Teams only')
  await expect(tile('sentry')).toHaveAttribute('title', 'Sentry (mcp-server-sentry) - MCP server')
  await expect(tile('sentry').locator('.app-tile-word')).toHaveCount(0)
  const lost = group(page, 'Built in').locator('[data-blocked]')
  await expect(lost).toHaveText(['Edit files', 'Terminal'])
  await expect(lost.first()).toHaveAttribute('title', 'Edit files - blocked by this agent’s permission limit')
  await expect(lost.first()).toHaveCSS('opacity', '0.4')
})

test('a refused change stands as one line under its own group, the kit stays as it was, and the next change that works clears it', async ({ page }) => {
  const answers = [{ status: 400, json: { detail: 'Specialized agents use local MCP servers that are on and need no secrets' } }, { status: 500, json: { detail: 'down' } }, 'abort']
  const { writes } = await openHub(page, { roster: rosterWith({ ...EDITABLE, harness: { mcp: ['sentry'] } }), answer: (n) => answers[n - 1] })
  await openAgentCard(page, 'code-reviewer')
  const said = (title) => group(page, title).getByRole('alert').locator('.notice-title')
  await openServerPicker(page)
  await picker(page).getByTestId('pick-mcp-warehouse').click()
  await expect(said('Apps')).toHaveText("Couldn't add this — specialized agents use local MCP servers that are on and need no secrets")
  await expect(said('Tools')).toHaveCount(0)
  await expect(held(page, 'Apps')).toHaveText(['GitHub', 'Filesystem', 'Sentry'])
  await held(page, 'Apps').nth(2).hover()
  await group(page, 'Apps').getByRole('button', { name: 'Remove Sentry' }).click()
  await expect(said('Apps')).toHaveText("Couldn't remove this")
  await expect(held(page, 'Apps')).toHaveText(['GitHub', 'Filesystem', 'Sentry'])
  // 도구의 실패는 도구 묶음의 것이다 - 앱 묶음의 앞 까닭은 제자리에 남는다
  await addButton(page, 'Add tool').click()
  await picker(page).getByTestId('pick-tool-json_pick').click()
  await expect(said('Tools')).toBeVisible()
  await expect(said('Apps')).toHaveText("Couldn't remove this")
  await addButton(page, 'Add tool').click()
  await picker(page).getByTestId('pick-tool-json_pick').click()
  await expect(said('Tools')).toHaveCount(0)
  expect(writes).toEqual([
    { kind: 'mcp', id: 'warehouse', agentId: 'code-reviewer', attached: true }, { kind: 'mcp', id: 'sentry', agentId: 'code-reviewer', attached: false },
    { kind: 'tool', id: 'json_pick', agentId: 'code-reviewer', attached: true }, { kind: 'tool', id: 'json_pick', agentId: 'code-reviewer', attached: true }])
})

test('while a change is on its way the group takes no second one', async ({ page }) => {
  let settle
  const later = new Promise((resolve) => { settle = resolve })
  const { writes } = await openHub(page, { answer: () => later })
  await openAgentCard(page, 'code-reviewer')
  await held(page, 'Tools').hover()
  const cross = group(page, 'Tools').getByRole('button', { name: 'Remove Diff summary' })
  await cross.click()
  await expect(cross).toBeDisabled()
  await expect(addButton(page, 'Add tool')).toBeDisabled()
  await expect(addButton(page, 'Add skill')).toBeEnabled()                     // 다른 묶음은 막지 않는다
  settle()
  await expect(cross).toBeEnabled()
  await expect(addButton(page, 'Add tool')).toBeEnabled()
  expect(writes).toHaveLength(1)
})

test('a skill that left the library says missing, a draft says draft, and at the limit Add is off with the reason', async ({ page }) => {
  const draft = { ...SKILLS[1], draft: true, reasons: ['no_body'] }
  const files = ['gone_away.md', 'code_review.md', 'review_checklist.md', ...Array.from({ length: MAX_AGENT_SKILLS - 3 }, (_, n) => `extra_${n}.md`)]
  const extras = files.slice(3).map((file) => ({ ...SKILLS[0], file, name: file.slice(0, -3), title: file.slice(0, -3) }))
  await openHub(page, { roster: rosterWith({ ...EDITABLE, harness: { skills: files } }), library: { skills: [SKILLS[0], draft, SKILLS[2], ...extras] } })
  await openAgentCard(page, 'code-reviewer')
  await expect(held(page, 'Skills')).toHaveCount(MAX_AGENT_SKILLS)
  const row = (file) => group(page, 'Skills').locator(`[data-testid="attached-skill"][data-file="${file}"]`)
  // 도서관에 없는 스킬은 열 것이 없어 단추가 아니지만 뗄 수는 있다
  await expect(row('gone_away.md').locator('.equip-line')).toHaveText('gone_awaymissing')
  await expect(row('gone_away.md').locator('.equip-line')).toHaveAttribute('title', 'Not in the skill library — it is left out of the prompt')
  await expect(row('gone_away.md').getByRole('button')).toHaveCount(1)
  await expect(row('gone_away.md').getByRole('button')).toHaveAccessibleName('Detach gone_away')
  await expect(row('code_review.md').getByTestId('agent-skill-toggle')).toHaveText('Code reviewdraft')
  await expect(row('review_checklist.md').locator('.equip-word')).toHaveCount(0)
  await expect(addButton(page, 'Add skill')).toBeDisabled()
  await expect(addButton(page, 'Add skill')).toHaveAttribute('title', `At most ${MAX_AGENT_SKILLS} skills`)
})

test.describe('on a touch screen', () => {
  test.use({ hasTouch: true, isMobile: true, viewport: { width: 820, height: 1180 } })
  test('every × stands all the time, since nothing can hover there', async ({ page }) => {
    const { writes } = await openHub(page)
    await openAgentCard(page, 'code-reviewer')
    await expect(board(page).locator('.equip-remove')).toHaveCount(5)
    expect(await board(page).locator('.equip-remove').evaluateAll((els) => els.map((el) => getComputedStyle(el).opacity))).toEqual(['1', '1', '1', '1', '1'])
    await group(page, 'Tools').getByRole('button', { name: 'Remove Diff summary' }).tap()
    await expect.poll(() => writes).toEqual([{ kind: 'tool', id: 'diff_summary', agentId: 'code-reviewer', attached: false }])
  })
})

test('the picker tells loading, unread and empty apart, and empty leads to where one is made', async ({ page }) => {
  await openHub(page, { roster: rosterWith({ ...EDITABLE, harness: {} }) })
  let settle
  const answer = { hold: new Promise((resolve) => { settle = resolve }), status: 500 }
  await page.route((url) => url.pathname === '/api/studio/tools', async (route) => {
    await answer.hold
    return answer.status === 200 ? route.fulfill({ json: { tools: [] } }) : route.fulfill({ status: 500, json: { detail: 'down' } })
  })
  await openAgentCard(page, 'code-reviewer')
  await addButton(page, 'Add tool').click()
  await expect(picker(page).getByText('Loading tools')).toBeVisible()
  await expect(picker(page).getByText('No tools yet')).toHaveCount(0)
  settle()
  await expect(picker(page).getByRole('alert')).toContainText("Couldn't load the tools")
  await expect(picker(page).getByText('No tools yet')).toHaveCount(0)
  answer.status = 200
  await picker(page).getByRole('button', { name: 'Retry' }).click()
  await expect(picker(page).getByText('No tools yet')).toBeVisible()
  await expect(picker(page).getByRole('alert')).toHaveCount(0)
  await picker(page).getByRole('button', { name: 'Make one in Studio' }).click()
  await expect(picker(page)).toHaveCount(0)
  await expect(page.getByTestId('builder-studio').getByTestId('studio-tools-empty')).toBeVisible()
})

test('the picker by keyboard: it opens in the search field, narrows as one types, and Esc gives the focus back to Add', async ({ page }) => {
  const { writes } = await openHub(page)
  await openAgentCard(page, 'code-reviewer')
  await addButton(page, 'Add tool').press('Enter')
  const search = picker(page).getByRole('searchbox', { name: 'Search tools' })
  await expect(search).toBeFocused()
  await page.keyboard.type('zebra')
  await expect(picker(page).getByText('No tool matches “zebra”')).toBeVisible()
  await search.fill('lengths')                                                  // 이름에 없는 말도 설명에서 찾는다
  await expect(picker(page).locator('.pick-row')).toHaveCount(1)
  await expect(picker(page).getByTestId('pick-tool-unit_convert')).toBeVisible()
  await page.keyboard.press('Escape')                                           // 찾는 글이 있어도 한 번에 닫힌다
  await expect(picker(page)).toHaveCount(0)
  await expect(addButton(page, 'Add tool')).toBeFocused()

  await page.keyboard.press('Enter')
  await expect(search).toBeFocused()
  await page.keyboard.type('unit')
  await page.keyboard.press('Tab')
  await expect(picker(page).getByTestId('pick-tool-unit_convert')).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(picker(page)).toHaveCount(0)
  expect(writes).toEqual([{ kind: 'tool', id: 'unit_convert', agentId: 'code-reviewer', attached: true }])
})

for (const width of [1440, 700, 420]) {
  test(`the board keeps every tile and line inside its card at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const servers = [...SERVERS, { ...SERVERS[1], id: 'long_one', name: 'Quarterly revenue warehouse for the finance team' }, { ...SERVERS[1], id: 'korean', name: '고객 문의 자동 분류 저장소' }]
    await openHub(page, { roster: rosterWith({ ...EDITABLE, harness: { ...EDITABLE.harness, mcp: ['sentry', 'warehouse', 'long_one', 'korean'] } }), library: { servers } })
    await openAgentCard(page, 'code-reviewer')
    await expect(held(page, 'Apps')).toHaveCount(6)
    const out = await board(page).evaluate((el) => {
      const box = el.getBoundingClientRect()
      return [...el.querySelectorAll('.equip-tile, .equip-item, .equip-title')].filter((part) => { const at = part.getBoundingClientRect(); return at.left < box.left - 0.5 || at.right > box.right + 0.5 }).map((part) => part.textContent)
    })
    expect(out).toEqual([])
    const pane = page.getByTestId('agent-detail')
    expect(await pane.evaluate((el) => el.scrollWidth - el.clientWidth), 'nothing scrolls sideways').toBeLessThanOrEqual(0)
    // 이름은 두 줄까지고 온 이름은 툴팁에 있다
    const long = group(page, 'Apps').locator('button[data-server="long_one"]')
    await expect(long).toHaveAttribute('title', 'Quarterly revenue warehouse for the finance team - MCP server')
    expect(await long.locator('.app-tile-name').evaluate((el) => Math.round(el.getBoundingClientRect().height / parseFloat(getComputedStyle(el).lineHeight)))).toBe(2)
  })
}
