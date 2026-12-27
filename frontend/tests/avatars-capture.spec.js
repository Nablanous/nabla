// 에이전트 얼굴 검수용 그림 - Agent Hub 의 특화 에이전트와 Personal Agents 카드 · 얼굴 고르기 판 · MCP 봇 창 · Providers 의 봇 줄 ·
// 에이전트 상세 › Apps 의 Custom MCP 창(그 에이전트의 줄)을 밝은 판 · 어두운 판으로 찍는다(얼굴을 바꾸기 전과 뒤를 같은 장면으로 맞대 보려는 것).
// 켤 때만 돈다: NABLA_AVATAR_SCREENSHOTS=<폴더> 와 격리 mock 인스턴스(NABLA_MOCK_E2E=1). 파일 이름 앞의 단계는 NABLA_AVATAR_PHASE(기본 `after`)다.
// 화면이 읽는 API 는 모두 스텁이다(agentsTab · settingsConnectFixtures · apps-fixtures) - 이 인스턴스의 데이터는 바뀌지 않는다.
import { test, expect } from './nablaTest.js'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { openAgentCard } from './agentHub.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { CLOUD, CONNECTIONS, HUB_ROSTER, HUB_STATUSES, SPECIALIZED, stubPictures } from './agentHubFixtures.js'
import { openSettings, stubConnect } from './settingsConnectFixtures.js'
import { AGENTS, ROSTER as APPS_ROSTER, pick, stubApps } from './apps-fixtures.js'
import { drawn } from './pictures.js'

const folder = process.env.NABLA_AVATAR_SCREENSHOTS
const phase = process.env.NABLA_AVATAR_PHASE || 'after'
test.skip(!folder || process.env.NABLA_MOCK_E2E !== '1', 'Only captures on the isolated mock preview')

const ago = (ms) => new Date(Date.now() - ms - 30_000).toISOString()
// 개요의 줄: Hermes 서비스의 Jason(벤더 마크), 등록된 Grok Bot(클라우드 줄이 받는다), 그림이 없는 서비스의 Scout(글자 표지 자리)
const PERSONAL = [
  { id: 'jason', name: 'Jason', service: 'hermes', connection: 'hermes-jason', status: 'active', max_permission: 'edits', last_report_at: ago(3 * 3_600_000) },
  { id: 'grok-bot-ops', name: 'Grok Bot', service: 'grok-bot', connection: 'grok-bot', status: 'active', max_permission: 'plan', last_report_at: ago(40 * 60_000) },
  { id: 'scout', name: 'Scout', service: 'other', connection: 'scout', status: 'active', max_permission: 'plan', last_report_at: null },
]

async function shot(page, name, theme, target = null) {
  await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
  await drawn(page)
  mkdirSync(folder, { recursive: true })
  const path = join(folder, `avatars-${phase}-${name}-${theme}.png`)
  if (target) await target.screenshot({ path, animations: 'disabled' })
  else await page.screenshot({ path, animations: 'disabled' })
}

const withTheme = (page, theme) => page.route('**/api/settings', async (route) => {
  if (route.request().method() !== 'GET') return route.fulfill({ json: { theme } })
  let base = {}
  try { base = await (await route.fetch()).json() } catch { base = {} }
  return route.fulfill({ json: { ...base, theme } })
})

for (const theme of ['light', 'dark']) {
  test(`capture Agent Hub faces ${theme}`, async ({ page }) => {
    await page.setViewportSize({ width: 1400, height: 1000 })
    await stubAgentsTab(page, { roster: HUB_ROSTER, statuses: HUB_STATUSES, personalAgents: PERSONAL, connections: CONNECTIONS })
    await withTheme(page, theme)
    await stubPictures(page)
    await openAgents(page)
    await expect(page.locator('.agent-card')).toHaveCount(SPECIALIZED.length)
    await shot(page, 'agent-grid', theme, page.getByTestId('agent-grid'))
    const section = page.getByTestId('personal-agents')
    await expect(section.getByTestId('personal-agent-card')).toHaveCount(CLOUD.length + 2)
    await section.scrollIntoViewIfNeeded()
    await shot(page, 'agent-hub', theme, section)

    // 상세의 얼굴을 누르면 선다 - 머리 열둘, 색 열, 얼굴 예순넷(D856)
    await openAgentCard(page, 'code-reviewer')
    await page.getByTestId('agent-picture').click()
    const panel = page.getByTestId('agent-picture-panel')
    await expect(panel).toBeVisible()
    await shot(page, 'face-picker', theme, panel)
    await page.keyboard.press('Escape')
    await page.getByTestId('agent-detail-back').click()

    await section.locator('[data-personal-agent="grok-bot"]').click()             // 카드 전체가 MCP 봇 창을 연다(D634)
    const dialog = page.getByTestId('personal-connect')
    await expect(dialog).toBeVisible()
    await expect(dialog.getByText('Checking', { exact: true })).toHaveCount(0)
    await shot(page, 'connect-dialog', theme, dialog)
  })

  test(`capture Providers bots ${theme}`, async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 1000 })
    await stubConnect(page, { theme })
    const dialog = await openSettings(page)
    await dialog.getByTestId('connect-add').click()                              // 이어진 봇은 왼쪽 줄, 나머지는 타일이다(D760)
    await expect(dialog.getByTestId('connect-tile-bot-muse')).toBeVisible()
    await shot(page, 'settings-bots', theme, dialog.getByTestId('connect-panes'))
  })

  test(`capture Custom MCP agent ${theme}`, async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 })
    await stubApps(page, { agents: AGENTS })
    await stubAgentsTab(page, { roster: APPS_ROSTER })
    await withTheme(page, theme)
    await openAgents(page)
    await openAgentCard(page, 'claude')
    await page.getByTestId('agent-apps-toggle').click()
    await pick(page, 'agent-apps-menu', 'agent-apps-custom')
    const form = page.getByTestId('custom-mcp-form')
    await expect(form.getByTestId('custom-agent')).toBeVisible()
    await shot(page, 'apps-custom-agent', theme, form.getByTestId('custom-agent'))
  })
}
