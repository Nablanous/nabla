// 문서 그림 — Agent Hub 의 홈(D198 → D769). 지어낸 표본 로스터 · 상태의 실제 제품 화면이고, 격리 mock 인스턴스에서만 켠다:
// NABLA_AGENTS_SCREENSHOTS=<출력 폴더> NABLA_MOCK_E2E=1. 홈은 사람이 만든 특화 에이전트의 자리다 - 얼굴(하는 일이 눈을 정한다)과 이름, 그 아래 하네스의 로고와 모델이 선다.
// 하네스가 넷으로 갈리고 막힌 상태(로그인 · 마지막 턴 실패)의 낱말이 하나씩 보이게 골랐다. 기본 에이전트는 Providers 에만 있어 여기 없다.
import { test, expect } from './nablaTest.js'
import { join } from 'node:path'
import { mkdirSync } from 'node:fs'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { CONNECTIONS, HUB_ROSTER, HUB_STATUSES, JASON, SPECIALIZED, TEAMS, stubComputerName, stubPictures, stubTeams } from './agentHubFixtures.js'
import { engineStatus, stubEngineAgents, stubEngineChat } from './engineFixture.js'
import { drawn } from './pictures.js'

test.use({ reducedMotion: 'reduce' })

const NAMES = { 'market-researcher': 'Market researcher', 'blog-writer': 'Blog writer' }      // 표본의 한글 이름 둘 - 영어 설명서의 그림이다
const MODELS = { 'code-reviewer': 'claude-opus-5-6', 'market-researcher': 'grok-4.7', 'data-analyst': 'gpt-6.3-astra', 'blog-writer': 'claude-sonnet-5-6' }   // 설명서에는 지금의 모델이 선다
const ROSTER = HUB_ROSTER.map((agent) => ({ ...agent, name: NAMES[agent.id] || agent.name,
  ...(MODELS[agent.id] && { engine: { ...agent.engine, submodel: MODELS[agent.id] } }) }))
// 새로 이을 수 있는 제품만 그림에 선다 - Cursor 는 Grok Build 가 되었다(D862)
const SHOWN_TEAMS = TEAMS.map((team) => ({ ...team, graph: { ...team.graph,
  nodes: team.graph.nodes.map((n) => (n.agent_ref === 'cursor' ? { ...n, agent_ref: 'codex' } : n)) } }))
const HELPER = { ...JASON, name: 'Home helper' }                                              // 그림에는 지어낸 이름만 선다
const STATUSES = {
  ...HUB_STATUSES,
  'data-analyst': { installed: true, logged_in: false, login_available: true,
                    readiness: { state: 'offline', reason: 'Not signed in — use Login', source: 'login', at: null } },
  translator: { installed: true, logged_in: true,
                readiness: { state: 'failing', reason: 'Last chat turn failed: sign-in rejected or expired · 3 h ago', source: 'turn', at: null } },
}

for (const [theme, files] of [['light', ['web-agents.png', 'web-agents-light.png']], ['dark', ['web-agents-dark.png']]]) {
  test(`capture the Agents guide screen (${theme} theme)`, async ({ page }) => {
    const output = process.env.NABLA_AGENTS_SCREENSHOTS
    test.skip(!output || process.env.NABLA_MOCK_E2E !== '1', 'Opt-in screenshots on an isolated mock instance')
    mkdirSync(output, { recursive: true })
    await page.setViewportSize({ width: 1440, height: 900 })
    await stubAgentsTab(page, { roster: ROSTER, statuses: STATUSES, personalAgents: [HELPER], connections: CONNECTIONS })
    await stubTeams(page, SHOWN_TEAMS)
    await stubPictures(page)
    await stubComputerName(page)
    await stubEngineChat(page, { statuses: [engineStatus()] })
    await stubEngineAgents(page, { agents: [] })
    // 판은 설정 응답의 `theme` 으로만 바꾼다(저장하지 않는다 — docs/assets/README.md). `stubAgentsTab` 도 그 읽기를 답하므로 뒤에 건다
    await page.route('**/api/settings', async (r) => {
      if (r.request().method() !== 'GET') return r.continue()
      const res = await r.fetch()
      return r.fulfill({ response: res, json: { ...(await res.json()), theme } })
    })
    await openAgents(page)
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await expect(page.locator('.agent-card')).toHaveCount(SPECIALIZED.length)
    await expect(page.getByTestId('agent-state-data-analyst')).toBeVisible()
    await expect(page.getByTestId('agent-state-translator')).toBeVisible()
    await expect(page.getByTestId('team-row')).toHaveCount(TEAMS.length)
    await drawn(page)
    await page.mouse.move(0, 899)
    for (const file of files) await page.screenshot({ path: join(output, file), animations: 'disabled' })
  })
}
