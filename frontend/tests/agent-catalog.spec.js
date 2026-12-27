// 화면 계약은 가짜 목록으로 검사한다. 설치 명령을 실행하거나 실 사용자 등록을 바꾸지 않는다.
import { test, expect } from './nablaTest.js'
import { stubAdoptAll } from './adoptAll.js'
import { openConnectAdvanced, openConnectAgents, pickTab } from './frame.js'
import { drawn } from './pictures.js'

test.beforeEach(async ({ page }) => { await stubAdoptAll(page) })   // 가짜 목록으로 재는 시험이 이 PC 를 훑지 않게(앱이 열릴 때의 자동 등록, D498)

function fixtures() {
  return { installed: [
    { id: 'claude', name: 'Claude Code', location: 'Windows', distro: null, path: 'C:\\Tools\\claude.exe',
      agent_id: 'claude', enabled: true, default: true, website: 'https://code.claude.com/docs/en/setup' },
    { id: 'codex', name: 'Codex', location: 'WSL Ubuntu', distro: 'Ubuntu', path: '/home/demo/.local/bin/codex',
      agent_id: 'codex-ubuntu', enabled: false, default: false, website: 'https://github.com/openai/codex' },
  ], available: [
    { id: 'goose', name: 'Goose', install: null, wsl_install: 'synthetic unix installer', website: 'https://goose-docs.ai/' },
    { id: 'claude-agent-teams', name: 'Claude Agent Teams', install: null, wsl_install: null,
      website: 'https://code.claude.com/docs/en/agent-teams', note: 'A Claude Code feature; follow the official setup guide.' },
    { id: 'cline', name: 'Cline', install: 'npm i -g cline', wsl_install: null, website: 'https://cline.bot/cli' },
  ], distros: ['Ubuntu'], errors: [] }
}

async function settings(page) {
  await page.goto('/')
  // D670 - 옛 Settings 의 Connections · Agents · Usage accounts · Design assistant 는 Agent Hub › Connect agents 다(계정 메뉴를 거치지 않는다 - D710)
  await openConnectAdvanced(await openConnectAgents(page))
  const catalog = page.getByTestId('agent-catalog')
  await expect(catalog.getByRole('heading', { name: 'Installed', exact: true })).toBeVisible()
  return catalog
}

test('installed locations, toggles, default and link-only entries', async ({ page }) => {
  const data = fixtures(), puts = [], errors = []
  page.on('pageerror', e => errors.push(e.message))
  await page.route('**/api/agent-catalog**', async route => {
    const req = route.request()
    if (req.method() === 'PUT') {
      const body = req.postDataJSON(); puts.push(body)
      if (req.url().endsWith('/default')) data.installed.forEach(r => { r.default = r.agent_id === body.agent_id })
      else data.installed[1].enabled = body.enabled
    }
    await route.fulfill({ json: data })
  })
  const catalog = await settings(page)
  const rows = catalog.getByTestId('installed-agent')
  await expect(rows).toHaveCount(2)
  await expect(rows.nth(1)).toContainText('WSL Ubuntu')
  await rows.nth(1).getByRole('switch').click()
  await expect(rows.nth(1).getByRole('switch')).toBeChecked()
  // 기본으로 정하기와 공식 사이트는 줄 끝의 ⋯ 다(D769)
  await rows.nth(1).getByRole('button', { name: 'More actions for Codex WSL Ubuntu' }).click()
  await page.getByRole('menuitem', { name: 'Set default' }).click()
  await expect(rows.nth(1)).toContainText('Default')
  expect(puts).toEqual([{ distro: 'Ubuntu', enabled: true }, { agent_id: 'codex-ubuntu' }])
  const teams = catalog.getByTestId('available-agent').filter({ hasText: 'Claude Agent Teams' })
  await expect(teams.getByRole('button', { name: 'Install', exact: true })).toHaveCount(0)
  await page.evaluate(() => { window.__sites = []; window.open = (url) => { window.__sites.push(url); return null } })
  await teams.getByRole('button', { name: 'More actions for Claude Agent Teams' }).click()
  await page.getByRole('menuitem', { name: 'Official site ↗' }).click()
  expect(await page.evaluate(() => window.__sites)).toEqual(['https://code.claude.com/docs/en/agent-teams'])
  await catalog.getByRole('searchbox', { name: 'Search agents' }).fill('Goose')
  await expect(catalog.getByTestId('available-agent')).toHaveCount(1)
  await catalog.getByRole('searchbox', { name: 'Search agents' }).fill('')
  expect(errors).toEqual([])
  if (process.env.NABLA_CATALOG_SCREENSHOTS) {
    await catalog.getByRole('searchbox', { name: 'Search agents' }).blur()
    await expect(catalog.getByRole('button', { name: 'Install', exact: true }).first()).toBeEnabled()
    await drawn(page)
    await page.getByTestId('agent-hub-setup').screenshot({ path: process.env.NABLA_CATALOG_SCREENSHOTS + '/agent-catalog.png', animations: 'disabled' })
  }
})

test('install sends only a catalog id and WSL choice, never a client command', async ({ page }) => {
  await page.route('**/api/agent-catalog**', route => route.fulfill({ json: fixtures() }))
  const requests = []
  await page.route('**/api/terminals', async route => {                       // WSL 의 문장은 셸에 쳐 두고 Enter 는 사람이다 - 서버는 카탈로그 id 로 그 문장을 찾는다
    if (route.request().method() === 'POST') {
      requests.push(route.request().postDataJSON())
      return route.fulfill({ status: 400, json: { detail: 'Preview: installer left unexecuted' } })
    }
    return route.continue()
  })
  const catalog = await settings(page)
  await catalog.getByTestId('available-agent').filter({ hasText: 'Goose' }).getByRole('button', { name: 'Install', exact: true }).click()
  const card = catalog.getByTestId('install-card')                            // 창이 아니라 줄 안의 설치 카드다(D699)
  expect(requests).toEqual([])
  await card.getByRole('button', { name: 'Install in WSL Ubuntu' }).click()
  await expect.poll(() => requests.length).toBe(1)
  expect(requests[0]).toMatchObject({ shell: true, installer_id: 'goose', wsl_distro: 'Ubuntu' })
  expect(requests[0].type).toBeFalsy()
})

test('an installed Cursor CLI says what it became and is never offered as a new install', async ({ page }) => {
  const data = fixtures()
  data.installed.push({ id: 'cursor', name: 'Cursor', location: 'Windows', distro: null, path: 'C:\\Tools\\cursor-agent.cmd', agent_id: 'cursor', enabled: true, default: false,
    website: 'https://docs.grok.com/build/whats-new' })
  data.successors = { cursor: { id: 'grok', name: 'Grok Build', docs: 'https://docs.grok.com/build/whats-new', ready: false, agent_id: null } }
  await page.route('**/api/agent-catalog**', route => route.fulfill({ json: data }))
  const catalog = await settings(page)
  await expect(catalog.getByTestId('installed-agent').filter({ hasText: 'Cursor' })).toContainText('Windows · Now Grok Build')
  await expect(catalog.getByTestId('available-agent').filter({ hasText: 'Cursor' })).toHaveCount(0)
})

// Chat 의 새 대화 기본값 · 꺼진 에이전트 · 지운 에이전트의 대화를 재던 시험 셋은 Nabla 의 Chat 화면과 함께 걷었다(D654)
test('Agent Hub renders disabled PTY agents without a model', async ({ page }) => {
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  await page.route('**/api/registry/roster', route => route.fulfill({ json: [
    { id: 'cursor', name: 'Cursor', runtime: 'cli', enabled: false, engine: { command: 'cursor-agent' } },
    { id: 'claude-ubuntu', name: 'WSL Claude', runtime: 'cli', enabled: false },
  ] }))
  await page.goto('/')
  // 사이드바 `Agents` 의 목록은 레일과 함께 걷혔다 - 모델 없는 꺼진 PTY 에이전트의 이름과 얼굴은 같은 사실을 보이는 Agent Hub 카드가 보인다
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  const cards = page.getByTestId('agent-grid').locator('.agent-card')
  await expect(cards).toHaveCount(2)
  await expect(cards.filter({ hasText: 'Cursor' }).locator('.agent-face')).toHaveCount(1)
  await expect(cards.filter({ hasText: 'WSL Claude' }).locator('.agent-face')).toHaveCount(1)
  expect(errors).toEqual([])
})

test('Cursor quota card keeps Included, Auto, API and on-demand distinct', async ({ page }) => {
  const reset = new Date(Date.now() + 10 * 86400000).toISOString()
  await page.route('**/api/usage*', route => route.fulfill({ json: {
    as_of: new Date().toISOString(), providers: {}, agents: [], local: { days: [], by_model: {} }, accounts: [
      { id: 'cursor', vendor: 'cursor', default: true, status: 'ok', plan: 'Sample plan', email: null,
        as_of: new Date().toISOString(), quality: 'measured', on_demand: { enabled: false, spent_usd: 3.75 },
        windows: [['Included', 23], ['Auto', 6], ['API', 91]].map(([label, percent]) => ({ id: label, label, percent, resets_at: reset })) },
      { id: 'gemini', vendor: 'gemini', default: true, status: 'no_auth', windows: [], email: null },
    ],
  } }))
  await page.goto('/')
  await pickTab(page, 'Usage', 'stats')                              // Usage 탭은 팔레트의 Go to 로 연다 - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  const card = page.getByTestId('usage-account-cursor')
  await expect(card).toContainText('Included')
  await expect(card).toContainText('Auto')
  await expect(card).toContainText('API')
  await expect(card.getByTestId('on-demand')).toHaveText('On-demand $3.75 spent · Off')
  await expect(page.getByTestId('usage-account-gemini')).toContainText('Not connected')
  if (process.env.NABLA_CATALOG_SCREENSHOTS) await card.screenshot({ path: process.env.NABLA_CATALOG_SCREENSHOTS + '/cursor-usage.png' })
})
