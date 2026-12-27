// 문서 · PR 그림 - Agent Hub 의 홈(특화 에이전트의 카드 · Personal Agents · Agent Teams, D769) · 머리의 ⋯ 메뉴 · New agent 의 창 · MCP 봇 창 · 하네스 에이전트 상세와 Remove 확인 창(D634) ·
// 에이전트 상세(특화 · 기본)와 그 앱 창.
// 지어낸 표본 로스터 · 팀 · 연결 · 도서관(agentHubFixtures.js)이고 모든 API 가 스텁이다 - 실제 연결 · 열쇠 · 에이전트는 건드리지 않는다. 켜는 법:
//   python scripts/browser_tests.py agent-hub-capture.spec.js --pictures <출력 폴더>
// 판은 설정 응답의 `theme` 으로만 바꾼다(저장하지 않는다 - docs/assets/README.md). 열쇠 원문은 `nck_FAKE…` 꼴의 지어낸 값이다.
import { test, expect } from './nablaTest.js'
import { join } from 'node:path'
import { mkdirSync } from 'node:fs'
import { openAgentCard, openBaseAgent } from './agentHub.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { CLOUD, CONNECTIONS, HUB_ROSTER, HUB_STATUSES, JASON, SPECIALIZED, TEAMS, stubComputerName, stubLibrary, stubPictures, stubTeams } from './agentHubFixtures.js'
import { CHAT_DELIVERY, CLAUDE_DELIVERY, SHELL_WARNING, conn, stubApps } from './apps-fixtures.js'
import { engineRow, engineStatus, stubEngineAgents, stubEngineChat } from './engineFixture.js'
import { drawn } from './pictures.js'

test.use({ reducedMotion: 'reduce' })

/** 그림 폴더를 만들고 찍는 손잡이를 돌려준다 */
function camera(page, theme) {
  const output = process.env.NABLA_AGENT_HUB_SCREENSHOTS
  test.skip(!output, 'Opt-in screenshots - every API response is a stub')
  mkdirSync(output, { recursive: true })
  return (name, target = page, options = {}) => target.screenshot({ path: join(output, `${name}-${theme}.png`), animations: 'disabled', ...options })
}
/** 얼굴 · 이 컴퓨터의 이름과 판을 갈아 끼운다 - `stubAgentsTab` 도 설정 읽기를 답하므로 그 뒤에 건다(나중에 건 손잡이가 먼저 받는다) */
async function dress(page, theme) {
  await stubPictures(page)
  await stubComputerName(page)
  await page.route('**/api/settings', async (r) => {
    if (r.request().method() !== 'GET') return r.continue()
    const res = await r.fetch()
    return r.fulfill({ response: res, json: { ...(await res.json()), theme } })
  })
}
/** 얼굴 · 글꼴이 다 온 뒤의 정지 화면 */
async function settle(page) {
  await drawn(page)
  await page.mouse.move(0, page.viewportSize().height - 1)
}

for (const theme of ['light', 'dark']) {
  test(`capture the Agent Hub (${theme} theme)`, async ({ page }) => {
    const shot = camera(page, theme)
    await page.setViewportSize({ width: 1440, height: 900 })
    await stubAgentsTab(page, { roster: HUB_ROSTER, statuses: HUB_STATUSES, personalAgents: [JASON], connections: CONNECTIONS })
    await dress(page, theme)
    await stubTeams(page, TEAMS)
    await stubEngineChat(page, { statuses: [engineStatus()] })                       // New agent 단추는 엔진이 구성된 판에만 선다
    await stubEngineAgents(page, { agents: [] })
    await openAgents(page)
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await expect(page.locator('.agent-card')).toHaveCount(SPECIALIZED.length)
    await expect(page.getByTestId('personal-agent-card')).toHaveCount(CLOUD.length + 1)
    await expect(page.getByTestId('team-row')).toHaveCount(TEAMS.length)
    await settle(page)

    // 허브 전체 - 머리줄 · 에이전트 · Agent Teams · Personal Agents
    await shot('agent-hub-overview')

    // 머리줄의 ⋯ - 팀 만들기 · 가져오기, 계정 더하기, Advanced agent setup, Rescan
    await page.getByTestId('agents-more').click()
    await expect(page.getByTestId('agents-team-import')).toBeVisible()
    await shot('agent-hub-more-menu', page, { clip: { x: 0, y: 0, width: 1440, height: 420 } })
    await page.keyboard.press('Escape')

    // New agent - 무엇을 맡길지 적는 첫 창과 손으로 채우는 폼
    await page.getByTestId('agents-add').click()
    const idea = page.getByTestId('assisted-create-dialog')
    await expect(idea.getByTestId('assisted-create-idea')).toBeVisible()
    await shot('agent-hub-new-agent', idea)
    await idea.getByTestId('assisted-create-manual').click()
    const form = page.getByTestId('specialized-agent-form')
    await expect(form.getByTestId('specialized-name')).toBeVisible()
    await settle(page)
    await shot('agent-hub-new-agent-form', form)
    await page.keyboard.press('Escape')
    await expect(form).toHaveCount(0)

    // 구역 셋 - 에이전트 · Personal Agents · Agent Teams 의 카드
    await shot('agent-hub-agents', page.getByTestId('agent-grid'))
    await shot('agent-hub-personal-agents', page.getByTestId('personal-agents'))
    await shot('agent-hub-team-cards', page.getByTestId('team-list'))

    // MCP 봇 창 - Grok Bot · dot · Muse 는 열쇠 없이 OAuth 원클릭으로 잇는다
    await page.setViewportSize({ width: 1440, height: 1500 })                       // 창이 스크롤 없이 통째로 보이는 높이
    const cardOf = (connection) => page.locator(`[data-testid="personal-agent-card"][data-personal-agent="${connection}"]`)
    await cardOf('muse').click()
    const dialog = page.getByTestId('personal-connect')
    await expect(dialog).toBeVisible()
    await expect(dialog.getByTestId('connect-primary-action')).toBeVisible()
    await drawn(page)
    await shot('agent-hub-connect', dialog)
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)

    // dot - OAuth 원클릭(URL 복사 + ChatGPT 열기)
    await cardOf('dot').click()
    await expect(dialog.getByTestId('connect-primary-action')).toBeVisible()
    await shot('agent-hub-connect-dot', dialog)
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)

    // Grok Bot - OAuth 원클릭(메시지 복사 + grokbot:// 앱 열기)
    await cardOf('grok-bot').click()
    await expect(dialog.getByTestId('connect-primary-action')).toBeVisible()
    await drawn(page)
    await shot('agent-hub-connect-grok', dialog)
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)

    // 하네스로 만든 에이전트(Jason)의 상세와 그 Remove 확인 창(D634)
    await page.setViewportSize({ width: 1440, height: 900 })
    await cardOf('hermes-jason').click()
    const detail = page.getByTestId('personal-agent-detail')
    await expect(detail).toBeVisible()
    await expect(page.getByTestId('agent-teams-section')).toBeHidden()              // 허브가 상세 신호를 받아 팀 구역을 숨긴 뒤에 찍는다
    await drawn(page)
    await shot('agent-hub-personal-detail')
    await detail.getByTestId('agent-detail-more').click()
    await page.getByRole('menuitem', { name: 'Remove personal agent…' }).click()
    await expect(page.getByTestId('personal-agent-remove-confirm')).toBeVisible()
    await shot('agent-hub-personal-remove')
  })
}

// 에이전트 상세와 앱 창(D662 4 → D769). 앱 · 엔진 목록 · 도서관도 지어낸 표본이다: Claude Code 에 GitHub · Filesystem · Supabase 가 더해져 있고(Supabase 는 서버가
// `needs_setting` 을 싣는 앱이다), 특화 에이전트 Code reviewer 는 앱 · 서버 · 스킬 · 도구를 하나 이상 달고 엔진 목록에 실려 Chat 에서 돈다. 실제 앱 · 엔진 · 키링은 부르지 않는다.
const EQUIPPED = HUB_ROSTER.map((a) => (a.id === 'code-reviewer'
  ? { ...a, harness: { soul: 'code-reviewer.md', skills: ['review_checklist.md', 'code_review.md'], mcp: ['sentry'] }, effective_harness_mode: 'inherit', provenance: { source: 'form', made_as: 'custom' } } : a))
const ENGINE_AGENTS = [engineRow('code-reviewer', 'Code reviewer', {
  enabled: true, model: 'claude-opus-4-8', runtimeModeCeiling: 'approval-required', permissionCeiling: 'plan',
  eligibility: { eligible: true, inChat: true, reasons: [], notes: ['Some skills do not fit the skill budget and are left out: release_notes'] } })]
const APP_AGENTS = [
  { id: 'claude-code', name: 'Claude Code', reachable: true, warnings: [SHELL_WARNING], delivery: CLAUDE_DELIVERY, chat_delivery: null,
    connections: [conn('github', { credential: 'bearer' }), conn('filesystem'), conn('supabase', { credential: 'oauth_dcr', state: 'sign_in_needed' })] },
  { id: 'code-reviewer', name: 'Code reviewer', reachable: true, warnings: [SHELL_WARNING], delivery: CLAUDE_DELIVERY, chat_delivery: CHAT_DELIVERY,
    surfaces: { runs: { reachable: true, reason: null }, chat: { reachable: true, reason: null, measured: false } },
    connections: [conn('github', { credential: 'bearer' }), conn('filesystem')] },
]

for (const theme of ['light', 'dark']) {
  test(`capture the agent detail and its Apps window (${theme} theme)`, async ({ page }) => {
    const shot = camera(page, theme)
    await page.setViewportSize({ width: 1440, height: 1000 })                        // 상세가 구르지 않고 통째로 보이는 높이
    await stubAgentsTab(page, { roster: EQUIPPED, statuses: HUB_STATUSES })
    await dress(page, theme)
    await stubTeams(page, TEAMS)
    await stubLibrary(page)
    await stubEngineChat(page, { statuses: [engineStatus()] })
    await stubEngineAgents(page, { agents: ENGINE_AGENTS })
    await stubApps(page, { agents: APP_AGENTS })
    await openAgents(page)
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)

    // 특화 에이전트 - 장착판(Apps · Skills · Tools)이 먼저 서고 모델 · 지시문 · Chat 이 따른다
    await openAgentCard(page, 'code-reviewer')
    const equipment = page.getByTestId('agent-equipment')
    await expect(equipment.locator('[data-app="github"]')).toBeVisible()
    await expect(equipment.locator('[data-server="sentry"]')).toBeVisible()
    await expect(equipment.getByTestId('attached-skill')).toHaveCount(2)
    await expect(equipment.locator('[data-tool="diff_summary"]')).toBeVisible()
    await settle(page)
    await shot('agent-detail-specialized')

    // 그 앱 창 - 고칠 수 있는 특화 에이전트의 Add 는 메뉴다(Browse apps · Custom MCP)
    await page.getByTestId('agent-apps-toggle').click()
    await expect(page.getByTestId('agent-apps-mcp')).toBeVisible()
    await shot('agent-detail-add-menu', page, { clip: { x: 0, y: 0, width: 1440, height: 520 } })
    await page.getByTestId('agent-apps-browse').click()
    const apps = page.getByTestId('agent-apps-view')
    await expect(apps.getByTestId('installed-row-code-reviewer-filesystem')).toBeVisible()
    await settle(page)
    await shot('agent-detail-specialized-apps', apps)
    await page.keyboard.press('Escape')
    await expect(apps).toBeHidden()

    // 기본 에이전트(Claude Code) - 홈에 카드가 없고 Providers 가 연다. 달린 앱마다 상태가 갈린다(Supabase 는 로그인을 기다린다)
    await openBaseAgent(page, 'claude-code')
    await expect(equipment.locator('[data-app="supabase"]')).toBeVisible()
    await settle(page)
    await shot('agent-detail-base')
    await page.getByTestId('agent-apps-toggle').click()
    await expect(apps.getByTestId('installed-row-claude-code-github')).toBeVisible()
    await settle(page)
    await shot('agent-detail-base-apps', apps)
  })
}
