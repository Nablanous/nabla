// PR · 문서 그림 — 엣지가 많은 팀의 두 그림: Agent Hub 팀 상세의 모양(D769 - 멤버를 단계로 늘어놓은 `team-members`)과 Studio 의 캔버스(D570). 켤 때만 돈다:
//   python scripts/browser_tests.py team-graph-capture.spec.js --pictures <출력 폴더>
// 모든 API 가 스텁이다(아래 덮개 + teamDetailFixtures) — 서버에 아무것도 쓰지 않는다. 캔버스는 한 장 더 찍는다: 손이 올라간 강조(`*-hover` - 잇는 엣지는 진하고
// 나머지는 흐리다). 팀은 셋이다: 시험 코퍼스의 9노드 22엣지 gauntlet, 다섯 갈래가 모였다 흩어지는 hub, 그리고 참조 그림의 feature-delivery(엣지가 적은 팀은
// 모양이 그대로인지 본다).
import { test, expect } from './nablaTest.js'
import { join } from 'node:path'
import { mkdirSync, readFileSync } from 'node:fs'
import { agentHubTab, selectTeam } from './agentHub.js'
import { openTeam } from './teamDetailFixtures.js'
import { drawn } from './pictures.js'

test.use({ reducedMotion: 'reduce' })

const T = { mode: 'relay', payload: 'full' }
const VERDICT = { output_contract: 'structured_json', output_schema: { verdict: 'pass|fail' } }
const node = (id, agent, title, extra = {}) => ({ id, agent_ref: agent, role: { title }, role_prompt: `Act as ${title}`, ...extra })
const edge = (from, to, extra = {}) => ({ from, to, transfer: T, ...extra })
const team = (id, name, graph, policy = { max_parallel: 3, on_node_failure: 'abort', retry_per_node: 0 }) => ({
  meta: { id, name, version: 1, status: 'draft', description: name, stats: { runs: 0 } },
  graph: { parallel_groups: [], ...graph }, policy, base_version: 'fixture',
})

// 시험 코퍼스의 gauntlet_loop 위상 그대로 — 카드의 실행체만 로스터 픽스처의 에이전트로 단다
function gauntlet() {
  const doc = JSON.parse(readFileSync(new URL('../../tests/fixtures/graphs/gauntlet_loop.json', import.meta.url), 'utf8'))
  const g = doc.graph || doc
  const who = (id) => (id.startsWith('builder') ? 'codex' : id.startsWith('critic') ? 'kimi' : id === 'final_critic' ? 'antigravity' : 'claude-code')
  const title = (id) => id.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase())
  return team('gauntlet', 'Gauntlet', {
    ...g,
    nodes: g.nodes.map(({ model, soul, rubric, skills, agent_skills, role_file, ...n }) => ({ ...n, agent_ref: who(n.id), role: { title: title(n.id) } })),
    edges: g.edges.map((e) => ({ ...e, transfer: e.transfer || T })),
  })
}

// 계획 하나가 다섯 갈래로 나뉘고 검토로 모였다가 출시한다 — 건너뛰는 정방향 셋과 이름 있는 되돌림 · 조건 되돌림
const hub = () => team('hub', 'Release hub', {
  nodes: [node('plan', 'claude-code', 'Plan'), node('research', 'kimi', 'Research'), node('design', 'cursor', 'Design'),
    node('build', 'codex', 'Build'), node('test', 'grok', 'Test'), node('docs', 'antigravity', 'Docs'),
    node('review', 'claude-code', 'Review', VERDICT), node('ship', 'codex', 'Ship')],
  edges: [edge('plan', 'research'), edge('plan', 'design'), edge('plan', 'build'), edge('plan', 'test'), edge('plan', 'docs'),
    edge('research', 'review'), edge('design', 'review'), edge('build', 'review'), edge('test', 'review'), edge('docs', 'review'),
    edge('plan', 'review'), edge('review', 'ship'), edge('plan', 'ship'), edge('build', 'ship'),
    edge('review', 'plan', { condition: "output.verdict != 'pass'", max_iterations: 2, label: 'revise' }),
    edge('review', 'build', { condition: "output.verdict != 'pass'", max_iterations: 2 })],
  final_output: 'ship',
})

// 참조 그림(D552) — Plan → 병렬 그룹(Build UI · Build API) → Verify → Review, 검증 실패면 Build API 로 `retry`, Review 에서 Plan 으로 한 번
const reference = () => team('feature-delivery', 'Feature delivery', {
  nodes: [node('plan', 'claude-code', 'Plan'), node('build_ui', 'cursor', 'Build UI'), node('build_api', 'codex', 'Build API'),
    node('verify', 'kimi', 'Verify', VERDICT), node('review', 'antigravity', 'Review')],
  edges: [edge('plan', 'build_ui'), edge('plan', 'build_api'), edge('build_ui', 'verify'), edge('build_api', 'verify'), edge('verify', 'review'),
    edge('verify', 'build_api', { condition: "output.verdict != 'pass'", max_iterations: 2 }), edge('review', 'plan', { max_iterations: 1 })],
  parallel_groups: [{ id: 'build', nodes: ['build_ui', 'build_api'] }], final_output: 'review',
}, { max_parallel: 4, on_node_failure: 'abort', retry_per_node: 0 })

const TEAMS = [gauntlet(), hub(), reference()]

// 앱이 열릴 때 읽는 나머지 — 로그인된 한 사람, 첫 실행을 끝낸 설치, 빈 목록. 뒤에 건 route 가 먼저 받으므로 이 덮개는 맨 먼저 건다
async function stubShell(page, theme) {
  await page.route('**/api/**', (route) => {
    const path = new URL(route.request().url()).pathname
    const json = path === '/api/auth/status' ? { authenticated: true, via: 'session' }
      : path === '/api/settings' ? { theme }
        : path === '/api/onboarding' ? { state: 'completed', at: '2026-11-01T00:00:00Z', auto_open: false }
          : path === '/api/chat/sessions' ? { sessions: [] }
            : path === '/api/tasks' ? { tasks: [], run_requests: 0 }
              : path === '/api/usage' ? {} : []
    return route.fulfill({ json })
  })
}

for (const theme of ['light', 'dark']) {
  test(`capture dense teams (${theme} theme)`, async ({ page }) => {
    const output = process.env.NABLA_TEAM_GRAPH_SCREENSHOTS
    test.skip(!output, 'Opt-in screenshots - every API response is a stub')
    mkdirSync(output, { recursive: true })
    await stubShell(page, theme)
    const cases = theme === 'light' ? TEAMS : TEAMS.slice(0, 1)
    for (const [k, doc] of cases.entries()) {
      if (k === 0) await openTeam(page, doc.meta.name, { viewport: { width: 1600, height: 1000 }, teams: TEAMS, runs: [] })
      else {
        await agentHubTab(page).click()
        await selectTeam(page, doc.meta.id)
      }
      const detail = page.getByTestId('team-detail')
      await expect(detail.getByRole('heading', { name: doc.meta.name, exact: true })).toBeVisible()
      const shape = detail.getByTestId('team-members')
      await expect(shape.getByTestId('team-member')).toHaveCount(doc.graph.nodes.length)
      await drawn(page)
      await page.mouse.move(1, 999)
      await shape.screenshot({ path: join(output, `${doc.meta.id}-shape-${theme}.png`), animations: 'disabled' })

      await detail.getByRole('button', { name: 'Customize workflow in Studio →', exact: true }).click()
      const flow = page.getByTestId('builder-studio').locator('.react-flow')
      await expect(flow.locator('.react-flow__node')).toHaveCount(doc.graph.nodes.length)
      await expect(flow.locator('.react-flow__edge')).toHaveCount(doc.graph.edges.length)
      await drawn(page)
      await page.mouse.move(1, 999)
      await flow.screenshot({ path: join(output, `${doc.meta.id}-${theme}.png`), animations: 'disabled' })
      // 손이 올라간 강조 — 가장 붐비는 카드에
      const busiest = doc.meta.id === 'gauntlet' ? 'assembler' : doc.meta.id === 'hub' ? 'review' : 'verify'
      await flow.locator(`.react-flow__node[data-id="${busiest}"]`).hover()
      await expect(flow.locator('.react-flow__edge.edge-related').first()).toBeAttached()
      await expect(flow.locator('.react-flow__edge.edge-muted').first()).toBeAttached()
      await flow.screenshot({ path: join(output, `${doc.meta.id}-hover-${theme}.png`), animations: 'disabled' })
      await page.mouse.move(1, 999)
    }
  })
}
