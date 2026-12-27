// Studio 의 켜고 끄는 칸은 공용 Switch 다 - 인스펙터의 토글 · 에이전트 풀 · 도구 목록 · 팀 묶음에 체크박스가 없고, 누름 · 키보드 · 저장은 체크박스 때와 같다.
// 스위치는 <button> 이라 캔버스 단축키가 입력칸으로 보지 않는다 - 포커스가 스위치에 있을 때 Backspace 가 고른 엣지를 지우지 않는 것까지 여기서 잰다.
// 팀은 API 로 심고 afterEach 에서 걷는다. 실모델은 부르지 않는다(Run 을 안 누른다).
import { test, expect } from './nablaTest.js'
import { removeTeam } from './cleanup.js'
import { INSPECTOR } from './selectors.js'
import { openAgentTeams } from './agentHub.js'
import { expectStudioSaved, openTeamSettings, openStudioTeam } from './studio.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const T = { mode: 'relay', payload: 'full' }
const created = []

function seed(prefix, nodes, edges, final, groups = []) {
  const id = prefix + Math.random().toString(36).slice(2, 8)
  return {
    meta: { id, name: `Switches ${id}`, version: 1, status: 'draft' },
    graph: { nodes, edges, parallel_groups: groups, final_output: final },
    policy: { max_parallel: 2, on_node_failure: 'abort', retry_per_node: 0 },
  }
}

const agent = (id, extra = {}) => ({ id, agent_ref: 'claude', role_prompt: `be ${id}`, role: { title: id }, ...extra })

async function open(page, request, team) {
  const mk = await request.post(`${API}/api/structures`, { data: team })
  expect(mk.ok()).toBeTruthy()
  created.push(team.meta.id)
  await page.goto('/')
  await openAgentTeams(page)
  await openStudioTeam(page, { label: team.meta.name })
  await expect(page.locator('.react-flow__node').first()).toBeVisible({ timeout: 10000 })
  return page.locator(INSPECTOR)
}

async function save(page, request, id) {
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expectStudioSaved(page, { timeout: 8000 })
  return (await request.get(`${API}/api/structures/${id}`)).json()
}

const pickEdge = (page, i) => page.getByTestId(`rf__edge-e${i}`).dispatchEvent('click')
const node = (page, title) => page.locator('.react-flow__node').filter({ hasText: title }).first()

test.describe('Studio switches', () => {
  test.afterEach(async ({ request }) => {
    for (const id of created.splice(0)) await removeTeam(request, id)
  })

  test('an inspector toggle is a switch: the switch, its words, the empty row, Space and Enter flip it, the info button does not, and Save keeps it', async ({ page, request }) => {
    const team = seed('sw_edge_', [agent('writer'), agent('judge')], [{ from: 'writer', to: 'judge', transfer: T }], 'judge')
    const inspector = await open(page, request, team)
    await pickEdge(page, 0)
    const approval = inspector.getByRole('switch', { name: 'Requires human approval', exact: true })
    await expect(approval).toHaveAttribute('aria-checked', 'false')
    await expect(inspector.locator('input[type="checkbox"]')).toHaveCount(0)

    await approval.click()
    await expect(approval).toHaveAttribute('aria-checked', 'true')
    await inspector.getByText('Requires human approval', { exact: true }).click()
    await expect(approval).toHaveAttribute('aria-checked', 'false')

    const row = await approval.locator('xpath=..').boundingBox()
    const track = await approval.boundingBox()
    await page.mouse.click(track.x - 16, row.y + row.height / 2)
    await expect(approval).toHaveAttribute('aria-checked', 'true')

    await approval.focus()
    await page.keyboard.press('Space')
    await expect(approval).toHaveAttribute('aria-checked', 'false')
    await page.keyboard.press('Enter')
    await expect(approval).toHaveAttribute('aria-checked', 'true')

    const about = inspector.getByRole('button', { name: 'About Human approval', exact: true })
    await about.click()
    await expect(page.getByTestId('info-tip-card')).toBeVisible()
    await expect(approval).toHaveAttribute('aria-checked', 'true')
    await page.keyboard.press('Escape')

    await about.focus()
    await page.keyboard.press('Tab')
    await expect(approval).toBeFocused()

    const got = await save(page, request, team.meta.id)
    expect(got.graph.edges[0].approval).toBe(true)
  })

  test('a long label wraps beside a full-size switch at the narrowest inspector', async ({ page, request }) => {
    await page.addInitScript(() => localStorage.setItem('nabla.build.inspectorWidth', '1'))
    const team = seed('sw_wide_', [agent('writer'), agent('judge')], [{ from: 'writer', to: 'judge', transfer: T }], 'judge')
    const inspector = await open(page, request, team)
    await pickEdge(page, 0)
    await inspector.getByRole('button', { name: /^Advanced/ }).click()
    const reply = inspector.getByRole('switch', { name: 'Expects a reply (this loop edge is an answer thread)', exact: true })
    await reply.scrollIntoViewIfNeeded()
    const track = await reply.boundingBox()
    const words = await inspector.getByText('Expects a reply (this loop edge is an answer thread)', { exact: true }).boundingBox()
    const panel = await inspector.boundingBox()
    expect(panel.width).toBe(320)
    // 스위치의 제 크기 30×18(D748 - 채팅 엔진의 기본 Switch 와 같은 수; index.css 의 `.switch` · ui-foundation.spec.js 와 같은 수) - 줄에 눌리지도 늘지도 않는다
    expect(track.width).toBe(30)
    expect(track.height).toBe(18)
    expect(track.x + track.width).toBeLessThanOrEqual(panel.x + panel.width)
    expect(words.height).toBeGreaterThan(30)                                     // 글이 두 줄이고 스위치는 그 옆에 안 눌린 채 선다
    expect(words.x + words.width).toBeLessThanOrEqual(track.x)
    expect(track.y).toBeGreaterThanOrEqual(words.y)
    expect(track.y + track.height).toBeLessThanOrEqual(words.y + words.height)
  })

  test('Backspace on a focused switch keeps the selected edge, and the same key on the canvas still deletes it', async ({ page, request }) => {
    const team = seed('sw_keys_', [agent('writer'), agent('judge')], [{ from: 'writer', to: 'judge', transfer: T }], 'judge')
    const inspector = await open(page, request, team)
    await pickEdge(page, 0)
    const edge = page.getByTestId('rf__edge-e0')
    const approval = inspector.getByRole('switch', { name: 'Requires human approval', exact: true })
    await approval.focus()
    await page.keyboard.press('Backspace')
    await page.keyboard.press('Delete')
    await expect(approval).toBeFocused()
    await expect(edge).toHaveCount(1)

    await page.evaluate(() => document.activeElement.blur())
    await page.keyboard.press('Backspace')
    await expect(edge).toHaveCount(0)
  })

  test('the agent pool lists agents with switches: an agent that is off cannot join, and a saved id outside the roster can only be turned off', async ({ page, request }) => {
    await page.route('**/api/registry/roster', async (route) => {
      if (route.request().method() !== 'GET') return route.continue()
      const res = await route.fetch()
      const shown = (await res.json()).filter((a) => a.id !== 'codex')
      await route.fulfill({ response: res, json: [...shown, { id: 'off-agent', name: 'Off agent', enabled: false }] })
    })
    const team = seed('sw_pool_',
      [agent('lead', { output_contract: 'structured_json', output_schema: { subtasks: 'list', final_answer: 'str' } }),
        agent('worker', { is_template: true, pool: ['codex'] })],
      [{ from: 'lead', to: 'worker', spawn: { from_field: 'subtasks', max_instances: 3 }, transfer: T },
        { from: 'worker', to: 'lead', max_iterations: 1, transfer: T }],
      'lead')
    const inspector = await open(page, request, team)
    await node(page, 'worker').click()
    await inspector.getByRole('button', { name: /^Advanced/ }).click()      // 에이전트 풀은 Advanced › Execution 안이다
    const pool = inspector.getByTestId('agent-pool')
    await expect(pool).toBeVisible()
    await expect(pool.locator('input[type="checkbox"]')).toHaveCount(0)
    await expect(pool.getByRole('switch', { name: 'Off agent' })).toBeDisabled()
    const outside = pool.getByRole('switch', { name: 'codex' })
    await expect(outside).toBeChecked()

    await pool.locator('[data-agent-id="claude"]').getByRole('switch').click()
    await outside.click()
    await expect(outside).toHaveCount(0)
    const got = await save(page, request, team.meta.id)
    expect(got.graph.nodes.find((n) => n.id === 'worker').pool).toEqual(['claude'])
  })

  test('the tools list of an API node uses switches', async ({ page, request }) => {
    await page.route('**/api/mcp/servers', (route) => route.fulfill({ json: { servers: [
      { id: 'drive', name: 'Drive', transport: 'http' }, { id: 'files', name: 'Files', transport: 'stdio' }] } }))
    const mid = 'e2e-api-' + Math.random().toString(36).slice(2, 8)
    const mk = await request.post(`${API}/api/registry/models`, { data: {
      id: mid, interface: 'api', provider: 'external', tier: 'mid', agentic: false, supports_session: false,
      api: { format: 'openai_compat', base_url: 'http://127.0.0.1:9/v1', api_key_env: null, model: 'e2e-model' },
      submodels: ['e2e-model'], notes: 'studio-switches e2e - deleted by the spec' } })
    expect(mk.ok()).toBeTruthy()
    try {
      const team = seed('sw_tools_', [agent('thinker', { agent_ref: mid })], [], 'thinker')
      const inspector = await open(page, request, team)
      await node(page, 'thinker').click()
      await inspector.getByRole('button', { name: /^Advanced/ }).click()
      const tools = inspector.getByTestId('api-tools')
      await expect(tools).toBeVisible({ timeout: 8000 })
      await expect(tools.locator('input[type="checkbox"]')).toHaveCount(0)
      // 줄에는 이름과 스위치뿐이다 - 닿는 길(Web · Local)은 줄의 툴팁이다
      await expect(tools.locator('label').filter({ hasText: 'Drive' })).toHaveAttribute('title', 'Web')
      await tools.getByRole('switch', { name: 'Drive', exact: true }).click()
      await tools.getByText('Files', { exact: true }).click()
      const got = await save(page, request, team.meta.id)
      expect([...got.graph.nodes[0].mcp].sort()).toEqual(['drive', 'files'])
    } finally {
      await request.delete(`${API}/api/registry/models/${mid}`).catch(() => {})
    }
  })

  test('a parallel group picks its nodes with switches in Team settings', async ({ page, request }) => {
    const team = seed('sw_group_', [agent('one'), agent('two')], [], 'one', [{ id: 'pair', nodes: ['one'], rounds: 1 }])
    const inspector = await open(page, request, team)
    await openTeamSettings(page)
    await expect(inspector.getByLabel('Group name')).toBeVisible()
    await expect(inspector.locator('input[type="checkbox"]')).toHaveCount(0)
    await expect(inspector.getByRole('switch', { name: 'one', exact: true })).toBeChecked()
    await inspector.getByRole('switch', { name: 'two', exact: true }).click()
    const got = await save(page, request, team.meta.id)
    expect(got.graph.parallel_groups[0].nodes.sort()).toEqual(['one', 'two'])
  })
})
