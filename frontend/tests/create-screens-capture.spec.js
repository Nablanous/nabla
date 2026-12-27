// PR 그림 - 만들기 화면(Agent Hub 의 ⋯ 메뉴 · 계정 추가 창, Advanced agent setup 의 API · 제공 끝점 폼과 Studio 의 dsh 폼)을 라이트 · 다크로 찍는다. 켤 때만 돈다:
//   python scripts/browser_tests.py create-screens-capture.spec.js --pictures <출력 폴더>
// 길 고르기 · 명령줄 폼 · 빈 캔버스는 polish-studio-capture.spec.js, 이 PC 의 Add agent 창은 add-agent-capture.spec.js 가 찍는다.
// 로스터 · 팀 목록은 지어낸 표본의 스텁이고(agentsTab · agentHubFixtures) 저장하는 것은 없다. 고르는 것은 testid 와 역할 이름뿐이라 바꾸기 전 화면에서도 같은 그림을 찍는다.
import { test, expect } from './nablaTest.js'
import { join } from 'node:path'
import { mkdirSync } from 'node:fs'
import { stubOwnerName } from './chatFixture.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { ROSTER, TEAMS, STATUSES, stubTeams } from './agentHubFixtures.js'
import { chooseWay, openAddAgent, openCreateAgent } from './addAgent.js'
import { CATALOG as HARNESSES, DSH } from './studioAgentSeeds.js'

const output = process.env.NABLA_CREATE_SHOTS
// 제공 끝점 폼이 읽는 모델 카탈로그(`model_catalog.flat_view` 의 부분집합, provider-endpoint.spec.js 와 같은 꼴)
const CATALOG = {
  schema: 1, updated: '2026-10-20', efforts: ['none', 'low', 'medium', 'high'], problems: [],
  key_name_rules: { prefixes: ['ANTHROPIC_', 'CLAUDE_', 'AWS_', 'GITHUB_', 'NABLA_', 'NOTIFY_'], names: ['PATH', 'HOME', 'KUBECONFIG'], python: true },
  key_hosts: { DEEPSEEK_API_KEY: ['api.deepseek.com'] },
  harnesses: [{ id: 'claude-code', label: 'Claude Code', command: 'claude', endpoints: ['anthropic-subscription', 'deepseek-anthropic'],
    custom_endpoints: true, protocols: ['anthropic'], permissions: null,
    rows: { 'claude-code': 'anthropic-subscription', 'claude-code-deepseek-anthropic': 'deepseek-anthropic' } }],
  endpoints: [
    { id: 'anthropic-subscription', label: 'Anthropic (subscription)', vendor: 'anthropic', protocol: 'native', base_url: null, api_key_env: null,
      key_set: null, auth_type: 'subscription', metered: false, unattended_ok: false, origin: 'builtin', unverified: [], sources: [], verified: '2026-10-20' },
    { id: 'deepseek-anthropic', label: 'DeepSeek API (Anthropic format)', vendor: 'deepseek', protocol: 'anthropic', base_url: 'https://api.deepseek.com/anthropic',
      api_key_env: 'DEEPSEEK_API_KEY', key_set: false, auth_type: 'api_key', metered: true, unattended_ok: true, origin: 'builtin', unverified: [], sources: [], verified: '2026-10-20' },
  ],
  combos: [{ harness: 'claude-code', endpoint: 'deepseek-anthropic', model: 'deepseek-flash' }],
}

async function open(page, theme) {
  test.skip(!output, 'Opt-in screenshots - the roster and the team list are stubs')
  mkdirSync(output, { recursive: true })
  await page.route('**/api/**', (route) => (new URL(route.request().url()).pathname.startsWith('/api/auth/') ? route.continue() : route.fulfill({ json: [] })))
  await page.route('**/api/registry/model-catalog', (route) => route.fulfill({ json: CATALOG }))
  await page.route('**/api/registry/studio-harnesses/catalog', (route) => route.fulfill({ json: HARNESSES }))
  await page.route('**/api/registry/harness/catalog', (route) => route.fulfill({ json: DSH }))
  await stubOwnerName(page)
  await stubAgentsTab(page, { roster: ROSTER, statuses: STATUSES })
  await stubTeams(page, TEAMS)
  await page.route('**/api/settings', (route) => (route.request().method() === 'GET' ? route.fulfill({ json: { theme } }) : route.fulfill({ json: {} })))
  await openAgents(page)
  await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
}

const shot = async (page, theme, name, target = page) => {
  await page.evaluate(() => document.fonts.ready)
  await page.mouse.move(1439, 899)
  await target.screenshot({ path: join(output, `${name}-${theme}.png`), animations: 'disabled' })
}

test.use({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' })

for (const theme of ['light', 'dark']) {
  test(`capture the More menu and the account window (${theme} theme)`, async ({ page }) => {
    await open(page, theme)
    await page.getByTestId('agents-more').click()
    await expect(page.getByTestId('agents-create')).toBeVisible()
    await shot(page, theme, 'create-more-menu')
    await page.keyboard.press('Escape')

    const dialog = await openAddAgent(page, 'account')
    await shot(page, theme, 'create-add-account', dialog)
  })

  test(`capture the Create agent forms (${theme} theme)`, async ({ page }) => {
    await open(page, theme)
    const surface = await openCreateAgent(page)
    await chooseWay(surface, 'http')
    await shot(page, theme, 'create-api-form')

    await surface.getByTestId('create-back').click()
    await chooseWay(surface, 'endpoint')
    await shot(page, theme, 'create-endpoint-form')

    await surface.getByTestId('create-back').click()
    await chooseWay(surface, 'dsh')                       // Studio › Agents 의 그 하네스 폼으로 간다(D769)
    await expect(page.getByTestId('agent-editor')).toBeVisible({ timeout: 20_000 })
    await shot(page, theme, 'create-dsh-form')
  })
}
