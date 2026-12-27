// PR 그림 - Add another account 창(D534 → D699: 둘째 계정을 들이는 CLI 셋)과 그 계정 폼, Claude 의 별 로고(D769)를 라이트 · 다크로 찍는다. 켤 때만 돈다:
//   python scripts/browser_tests.py add-agent-capture.spec.js --pictures <출력 폴더>
// API 는 agentsTab.js 의 스텁이고 스캔 · 상태 · 설정만 이 파일이 덮는다. 판은 설정 응답의 `theme` 으로만 바꾼다(저장하지 않는다).
import { test, expect } from './nablaTest.js'
import { join } from 'node:path'
import { mkdirSync } from 'node:fs'
import { stubAgentsTab, openAgents } from './agentsTab.js'
import { openAddAgent } from './addAgent.js'
import { drawn } from './pictures.js'

const output = process.env.NABLA_ADD_AGENT_SCREENSHOTS
const prefix = process.env.NABLA_ADD_AGENT_SHOT_PREFIX || 'add-agent'
const row = (id, name, status, extra = {}) => ({ id, name, command: id, path: null, status, logged_in: null, launchable: true, default_missing: false, ...extra })
const account = (env, folder) => ({ env, dir_prefix: `C:\\Users\\demo\\${folder}-`, login: true })
const SCAN = [
  row('claude', 'Claude Code', 'in_roster', { login: 'claude auth login', logged_in: true, agent_id: 'claude', account_setup: account('CLAUDE_CONFIG_DIR', '.claude') }),
  row('codex', 'Codex', 'in_roster', { login: 'codex login', logged_in: true, agent_id: 'codex', account_setup: account('CODEX_HOME', '.codex') }),
  row('kimi', 'Kimi Code', 'in_roster', { login: 'kimi login', logged_in: true, agent_id: 'kimi', account_setup: account('KIMI_CODE_HOME', '.kimi') }),
]
const agent = (id, name, model) => ({ id, name, harness_id: id, runtime: 'cli', enabled: true, agent_class: 'base', engine: { command: id, model_id: model } })
const ROSTER = [agent('claude', 'Claude Code', 'claude-code'), agent('codex', 'Codex', 'codex'), agent('kimi', 'Kimi', 'kimi')]

async function open(page, theme) {
  test.skip(!output, 'Opt-in screenshots - every API response but the sign-in state is a stub')
  mkdirSync(output, { recursive: true })
  await stubAgentsTab(page, { roster: ROSTER, statuses: () => ({ installed: true, logged_in: true, login_available: true }) })
  await page.route('**/api/registry/roster/scan*', (r) => r.fulfill({ json: SCAN }))
  await page.route('**/api/settings', (route) => (route.request().method() === 'GET' ? route.fulfill({ json: { theme } }) : route.fulfill({ json: {} })))
  await openAgents(page)
  await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
  const dialog = await openAddAgent(page, 'account')
  for (const id of ['claude', 'codex', 'kimi']) await expect(dialog.getByTestId(`catalog-row-${id}`)).toBeVisible()
  await drawn(page)
  await page.mouse.move(0, 0)
  return dialog
}

test.use({ viewport: { width: 1280, height: 960 } })

for (const theme of ['light', 'dark']) {
  test(`capture the Add another account window (${theme} theme)`, async ({ page }) => {
    const dialog = await open(page, theme)
    await dialog.screenshot({ path: join(output, `${prefix}-window-${theme}.png`), animations: 'disabled' })
    // 이름표와 폴더를 손으로 고르는 폼
    await dialog.getByTestId('catalog-add-account-claude').click()
    await expect(dialog.getByTestId('catalog-account-form-claude').getByLabel('Account label', { exact: true })).toBeVisible()
    await dialog.screenshot({ path: join(output, `${prefix}-form-${theme}.png`), animations: 'disabled' })
  })

  test.describe(`Claude Code logo close-up (${theme} theme)`, () => {
    test.use({ deviceScaleFactor: 4 })

    test(`capture the Claude Code logo (${theme} theme)`, async ({ page }) => {
      const dialog = await open(page, theme)
      const logo = dialog.getByTestId('catalog-row-claude').locator('[data-logo="claude"]')
      await logo.screenshot({ path: join(output, `${prefix}-claude-face-${theme}.png`), animations: 'disabled' })
    })
  })
}
