// 팀 상세 스펙과 그림 스펙이 같이 쓰는 표본 · 스텁(스펙이 아니다 - testMatch 는 *.spec.js 만 본다). 팀 · run 은 지어낸 표본이고
// 로스터는 agentHubFixtures 의 것이다. 서버에 저장하지 않으므로 격리 인스턴스가 없어도 돈다.
import { expect } from '@playwright/test'
import { stubAgentsTab } from './agentsTab.js'
import { ROSTER } from './agentHubFixtures.js'
import { openAgentTeams, teamAction } from './agentHub.js'

const T = { mode: 'relay', payload: 'full' }
const node = (id, agent, title, extra = {}) => ({ id, ...(agent ? { agent_ref: agent } : {}), role: { title }, role_prompt: `Act as ${title}`, ...extra })
const edge = (from, to) => ({ from, to, transfer: T })
const team = (id, name, description, nodes, edges) => ({
  meta: { id, name, version: 1, status: 'draft', description, stats: { runs: 0 } },
  graph: { nodes, edges, parallel_groups: [], final_output: nodes[nodes.length - 1].id },
  policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 }, base_version: 'fixture',
})

/** 기획 → 설계 · 해석이 나란히 → 검토. 같은 에이전트(Claude Code)가 두 역할을 맡는다 */
export const UAV = team('uav-design', 'UAV design', 'Plan the airframe, model and simulate it side by side, then review it',
  [node('planner', 'claude-code', 'Planner'), node('cad', 'claude-code', 'CAD Agent'), node('cfd', 'codex', 'CFD Agent'), node('reviewer', 'kimi', 'Reviewer')],
  [edge('planner', 'cad'), edge('planner', 'cfd'), edge('cad', 'reviewer'), edge('cfd', 'reviewer')])

/** 에이전트가 아닌 노드 - 중첩 팀 · 함수 · 사람 승인 - 는 종류마다 한 묶음이다 */
export const GATED = team('release-gate', 'Release gate', 'A draft, a nested team and a tally, then a person signs off',
  [node('draft', 'claude-code', 'Draft'), node('research', null, 'Research', { kind: 'org', org_ref: 'uav-design' }),
    node('tally', null, 'Tally', { kind: 'function', function: { name: 'vote', args: { field: 'verdict' } } }),
    node('signoff', null, 'Sign-off', { kind: 'human' })],
  [edge('draft', 'research'), edge('research', 'tally'), edge('tally', 'signoff')])

export const TEAMS = [UAV, GATED]

const ago = (minutes) => new Date(Date.now() - minutes * 60_000).toISOString()
export const RUNS = [
  { run_id: 'run_uav_3', structure_id: 'uav-design', structure_name: 'UAV design', status: 'completed', timestamp: ago(5), query: 'Size the wing for a 2 kg payload', rating: 4 },
  { run_id: 'run_gate_1', structure_id: 'release-gate', structure_name: 'Release gate', status: 'completed', timestamp: ago(7), query: 'Ship 0.4.1' },
  { run_id: 'run_uav_2', structure_id: 'uav-design', structure_name: 'UAV design', status: 'failed', timestamp: ago(30), query: 'Check the tail volume' },
  { run_id: 'run_uav_1', structure_id: 'uav-design', structure_name: 'UAV design', status: 'stopped', timestamp: ago(90) },
]

/** 팀 목록 · 문서 한 편 · run 목록(`structure_id` · `limit` 을 따른다)을 스텁한다. 요청한 run 쪽은 `calls.runPages`(`<팀 | *>:<limit>`),
 *  연 run 문서는 `calls.runDetails` 에 남는다. active - 지금 도는 run(`GET /api/runs/active`) - 상세가 그 팀의 것에 붙는다 */
export async function stubTeamData(page, { teams = TEAMS, runs = RUNS, active = [] } = {}) {
  const calls = { runPages: [], runDetails: [] }
  await page.route('**/api/runs/active', (route) => route.fulfill({ json: active }))
  await page.route((url) => url.pathname === '/api/structures', (route) => (route.request().method() === 'GET' ? route.fulfill({ json: teams }) : route.continue()))
  await page.route((url) => url.pathname.startsWith('/api/structures/'), (route) => {
    const id = decodeURIComponent(new URL(route.request().url()).pathname.split('/')[3] || '')
    const doc = teams.find((s) => s.meta.id === id)
    return doc ? route.fulfill({ json: doc }) : route.fulfill({ status: 404, json: { detail: 'not found' } })
  })
  await page.route((url) => url.pathname === '/api/runs', (route) => {
    const url = new URL(route.request().url())
    const sid = url.searchParams.get('structure_id')
    const limit = Number(url.searchParams.get('limit') || 100)
    calls.runPages.push(`${sid || '*'}:${limit}`)
    const rows = runs.filter((r) => !sid || r.structure_id === sid)
    return route.fulfill({ json: { total: rows.length, runs: rows.slice(0, limit) } })
  })
  await page.route((url) => /^\/api\/runs\/run_/.test(url.pathname), (route) => {
    calls.runDetails.push(new URL(route.request().url()).pathname)
    return route.fulfill({ status: 404, json: { detail: 'not in this spec' } })
  })
  await page.route('**/api/automations', (route) => route.fulfill({ json: { items: [] } }))
  return calls
}

/** Agent Hub › Agent Teams 에서 팀을 연다(목록에서 선택). agentsTab 은 stubAgentsTab 에 넘길 값, 나머지는 stubTeamData 의 값이다 */
export async function openTeam(page, name, { agentsTab = {}, viewport = { width: 1400, height: 900 }, ...data } = {}) {
  await page.setViewportSize(viewport)
  await stubAgentsTab(page, { roster: ROSTER, ...agentsTab })
  const calls = await stubTeamData(page, data)
  await page.goto('/')
  await openAgentTeams(page)
  await teamAction(page, name, 'Open')
  const detail = page.getByTestId('team-detail')
  await expect(detail.getByRole('heading', { name, exact: true })).toBeVisible()
  return { detail, calls }
}
