// D519 → D699 1 — 설치 · 갱신 카드. 공식 고정 문장은 접힌 Command 에 있고 `Run install` · `Run update` 를 누를 때만 서버가 고정 표로 실행하고, 끝의 종료 코드와 전후의 판(`--version`)으로
// 한 줄을 말한다 - 바뀐 것을 확인했을 때만 됐다고 한다. 창이 아니라 에이전트 상세의 띠 아래 · Providers 의 줄 안이다(InstallCard). 고정 표 밖의 dsh 는 셸에 쳐 두고 Enter 는 사람이다.
// 모든 API 를 스텁한다 — 실제 설치 · CLI · 모델을 건드리지 않는다(`agentsTab.js` 의 공용 스텁 위에 설치 · 판 · 터미널 스트림만 이 스펙이 덮는다).
import { test, expect } from './nablaTest.js'
import { openAdvanced, stubAgentsTab, openAgents } from './agentsTab.js'
import { stubSetup } from './setup-terminal.js'

const OFFER = { harness_id: 'codex', name: 'Codex', install: 'npm install -g @openai/codex', update: 'codex update', guide: 'https://example.invalid/codex' }
const CODEX = { id: 'codex', name: 'Codex', runtime: 'cli', enabled: true, engine: { model_id: 'codex' } }

async function openCodexPage(page) {
  await openAgents(page)
  await page.getByTestId('agent-open-codex').click()
  await expect(page.getByRole('heading', { level: 1, name: 'Codex', exact: true })).toBeVisible()
}

async function openUpdate(page) {
  await page.getByTestId('agent-detail-more').click()
  await page.getByTestId('agent-detail-update').click()
  const card = page.getByTestId('agent-fix').getByTestId('install-card')
  await expect(card).toBeVisible()
  return card
}

/** 문장은 접힌 Command 안에 있다 - 처음에는 안 보이고 한 번 누르면 전문이 보인다 */
async function expectCommandFolded(card, command) {
  const field = card.getByTestId('install-command')
  await expect(card.getByText('Command', { exact: true })).toBeVisible()
  await expect(field).toBeHidden()
  await card.getByText('Command', { exact: true }).click()
  await expect(field).toBeVisible()
  await expect(field).toContainText(command)
}

test('Install update on an agent page keeps the official command one click away, runs it only on Run update and says what changed', async ({ page }) => {
  await stubAgentsTab(page, { roster: [CODEX], statuses: { codex: { installed: true, logged_in: true, login_available: true, setup: OFFER } } })
  const setup = await stubSetup(page, { offers: { codex: OFFER }, versions: { codex: '0.165.0' } })
  await openCodexPage(page)
  const card = await openUpdate(page)
  await expect(card.getByTestId('install-title')).toHaveText('Update Codex')
  await expectCommandFolded(card, 'codex update')
  await expect(card.getByTestId('install-guide')).toHaveAttribute('href', OFFER.guide)
  await expect(page.getByRole('dialog')).toHaveCount(0)                    // 창이 아니다(D699 1)
  expect(setup.opened).toEqual([])                                        // 누르기 전에는 아무것도 실행하지 않는다
  await card.getByTestId('install-run').click()
  await expect.poll(() => setup.opened.length).toBe(1)
  expect(setup.opened[0].id).toBe('codex')
  expect(setup.opened[0].body).toMatchObject({ action: 'update' })
  expect(Object.keys(setup.opened[0].body).sort()).toEqual(['action', 'cols', 'rows'])   // 명령은 보내지 않는다 - 서버의 고정 표가 정한다
  await expect(card.getByTestId('install-title')).toHaveText('Updating Codex…')
  await expect(card.getByTestId('install-terminal')).toHaveAttribute('data-open', 'false')   // 출력은 한 번 누르면 보인다
  await expect.poll(() => setup.ws !== null, { timeout: 20000 }).toBe(true)
  setup.versions.codex = '0.170.0'
  setup.exit(0)
  await expect(card).toHaveAttribute('data-phase', 'done')
  await expect(card.getByTestId('install-title')).toHaveText('Updated Codex: 0.165.0 → 0.170.0')
  await expect(card.getByTestId('install-check')).toHaveCount(0)           // 확인했으니 다시 볼 것이 없다
  await card.getByTestId('install-done').click()
  await expect(card).toHaveCount(0)
})

test('Install update chosen from the top bar of a scrolled page comes into view', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 600 })
  await stubAgentsTab(page, { roster: [CODEX], statuses: { codex: { installed: true, logged_in: true, login_available: true, setup: OFFER } } })
  await stubSetup(page, { offers: { codex: OFFER }, versions: { codex: '0.165.0' } })
  await openCodexPage(page)
  await openAdvanced(page)
  await expect.poll(() => page.getByTestId('agent-detail').evaluate((el) => { el.scrollTop = el.scrollHeight; return el.scrollTop })).toBeGreaterThan(300)
  await page.getByTestId('agent-detail-more').click()
  await page.getByTestId('agent-detail-update').dispatchEvent('click')           // click() 은 누르기 전에 화면을 스스로 끌어올려 이 결함을 가린다
  await expect(page.getByTestId('agent-fix').getByTestId('install-card')).toBeInViewport({ ratio: 1 })
})

test('an update that ends without a new version says so and offers Check again instead of claiming success', async ({ page }) => {
  await stubAgentsTab(page, { roster: [CODEX], statuses: { codex: { installed: true, logged_in: true, login_available: true, setup: OFFER } } })
  const setup = await stubSetup(page, { offers: { codex: OFFER }, versions: { codex: '0.165.0' } })
  await openCodexPage(page)
  const card = await openUpdate(page)
  await card.getByTestId('install-run').click()
  await expect.poll(() => setup.ws !== null, { timeout: 20000 }).toBe(true)
  setup.exit(0)                                                           // 0 으로 끝났지만 판은 그대로다
  await expect(card.getByTestId('install-title')).toHaveText('Codex is still 0.165.0')
  await expect(card).not.toContainText(/updated/i, { useInnerText: true })
  setup.versionError = 'Codex did not answer --version'
  await card.getByTestId('install-check').click()
  await expect(card.getByTestId('install-title')).toHaveText("Couldn't confirm the update")
  setup.versionError = null
  setup.versions.codex = '0.170.0'
  await card.getByTestId('install-check').click()
  await expect(card.getByTestId('install-title')).toHaveText('Updated Codex: 0.165.0 → 0.170.0')
  await expect(card.getByTestId('install-check')).toHaveCount(0)
  expect(setup.opened.length).toBe(1)                                     // 판만 다시 읽었다 — 명령을 또 돌리지 않는다
})

test('a dropped stream offers Reconnect, which follows the same command instead of starting another', async ({ page }) => {
  await stubAgentsTab(page, { roster: [CODEX], statuses: { codex: { installed: true, logged_in: true, login_available: true, setup: OFFER } } })
  const setup = await stubSetup(page, { offers: { codex: OFFER }, versions: { codex: '0.165.0' } })
  await openCodexPage(page)
  const card = await openUpdate(page)
  await card.getByTestId('install-run').click()
  await expect.poll(() => setup.streams, { timeout: 20000 }).toBe(1)
  setup.drop()
  await expect(card.getByTestId('install-reconnect')).toBeVisible()
  await expect(card.getByTestId('install-error')).toContainText('Lost the connection')
  await expect(card.getByText('The terminal stream dropped', { exact: false })).toBeHidden()   // 원문은 접힌 Details 안이다
  await expect(card.getByTestId('install-title')).toHaveCount(0)           // 도는 중이라는 제목 · 막대와 함께 서지 않는다
  await expect(card.locator('.progress')).toHaveCount(0)
  expect(setup.closed).toEqual([])
  await card.getByTestId('install-reconnect').click()
  await expect.poll(() => setup.streams).toBe(2)
  expect(setup.opened.length).toBe(1)                                     // 같은 세션에 다시 붙었다 — 설치를 다시 실행하지 않는다
  setup.versions.codex = '0.170.0'
  setup.exit(0)
  await expect(card.getByTestId('install-title')).toHaveText('Updated Codex: 0.165.0 → 0.170.0')
})

test('a session the server no longer has keeps its output readable, and the installed version decides the line', async ({ page }) => {
  await stubAgentsTab(page, { roster: [CODEX], statuses: { codex: { installed: true, logged_in: true, login_available: true, setup: OFFER } } })
  const setup = await stubSetup(page, { offers: { codex: OFFER }, versions: { codex: '0.165.0' } })
  await openCodexPage(page)
  const card = await openUpdate(page)
  await card.getByTestId('install-run').click()
  await expect.poll(() => setup.streams, { timeout: 20000 }).toBe(1)
  setup.gone = true
  setup.drop()
  await card.getByTestId('install-reconnect').click()                      // 다시 붙으니 서버가 `Terminal not found` 로 답한다
  await expect(card.getByTestId('install-title')).toHaveText('Codex is still 0.165.0')
  await card.getByTestId('install-details').click()
  await expect(card.getByTestId('install-terminal')).toHaveAttribute('data-open', 'true')
  await expect(card.getByTestId('install-terminal')).toContainText('Running the official command')
  setup.versions.codex = '0.170.0'
  await card.getByTestId('install-check').click()
  await expect(card.getByTestId('install-title')).toHaveText('Updated Codex: 0.165.0 → 0.170.0')
})

test('an old version without the update command is refused in one line whose next step is the official guide, not Retry', async ({ page }) => {
  const detail = 'This version of Codex has no `update` command — install the latest version from its official guide'
  await stubAgentsTab(page, { roster: [CODEX], statuses: { codex: { installed: true, logged_in: true, login_available: true, setup: OFFER } } })
  const setup = await stubSetup(page, { offers: { codex: OFFER }, versions: { codex: '0.100.0' }, refusal: { status: 400, detail } })
  await openCodexPage(page)
  const card = await openUpdate(page)
  await card.getByTestId('install-run').click()
  const error = card.getByTestId('install-error')
  await expect(error.locator('.notice-title')).toHaveText("Couldn't update Codex", { timeout: 20000 })
  await expect(error.getByText(detail)).toBeHidden()
  await error.getByText('Details', { exact: true }).click()
  await expect(error.getByText(detail)).toBeVisible()
  await expect(card.getByTestId('install-guide')).toHaveAttribute('href', OFFER.guide)
  await expect(card.getByRole('button', { name: 'Retry' })).toHaveCount(0)   // 다시 보내도 같은 답이다
  await expect(card.getByTestId('install-details')).toHaveCount(0)        // 열리지 않았으니 볼 출력이 없다
  expect(setup.streams).toBe(0)                                           // 열리지 않았다 — 터미널 스트림도 없다
})

test('a terminal that could not open offers Retry, which starts the update', async ({ page }) => {
  await stubAgentsTab(page, { roster: [CODEX], statuses: { codex: { installed: true, logged_in: true, login_available: true, setup: OFFER } } })
  const setup = await stubSetup(page, { offers: { codex: OFFER }, versions: { codex: '0.165.0' }, refusal: { status: 503, detail: 'Could not open the local setup terminal' } })
  await openCodexPage(page)
  const card = await openUpdate(page)
  await card.getByTestId('install-run').click()
  await expect(card.getByTestId('install-error')).toContainText("Couldn't update Codex", { timeout: 20000 })
  await expect(card.getByTestId('install-guide')).toHaveCount(0)
  setup.refusal = null
  await card.getByRole('button', { name: 'Retry' }).click()
  await expect(card.getByTestId('install-title')).toHaveText('Updating Codex…')
  await expect.poll(() => setup.streams, { timeout: 20000 }).toBe(1)
})

test('a failed command lookup is one line with Retry, and a computer without a command gets the official guide', async ({ page }) => {
  await stubAgentsTab(page, { roster: [CODEX], statuses: { codex: { installed: true, logged_in: true, login_available: true, setup: OFFER } } })
  const setup = await stubSetup(page, { offers: { codex: { ...OFFER, update: null } }, versions: { codex: '0.165.0' } })
  setup.versionError = 'The catalog could not be read'
  await openCodexPage(page)
  const card = await openUpdate(page)
  const error = card.getByTestId('install-error')
  await expect(error).toContainText("Couldn't find the update command")
  await expect(card.getByTestId('install-title')).toHaveCount(0)           // `Update Codex` 제목 아래에 서지 않는다
  await expect(card.getByText('The catalog could not be read')).toBeHidden()
  await expect(card.getByTestId('install-run')).toHaveCount(0)
  setup.versionError = null
  await card.getByRole('button', { name: 'Retry' }).click()
  await expect(card.getByTestId('install-title')).toHaveText('No update command for this computer')
  await expect(card.getByTestId('install-guide')).toHaveAttribute('href', OFFER.guide)
  await expect(card.getByTestId('install-run')).toHaveCount(0)
})

test('a failed update says so in one line with its output folded, and Retry opens a new session', async ({ page }) => {
  await stubAgentsTab(page, { roster: [CODEX], statuses: { codex: { installed: true, logged_in: true, login_available: true, setup: OFFER } } })
  const setup = await stubSetup(page, { offers: { codex: OFFER }, versions: { codex: '0.165.0' } })
  await openCodexPage(page)
  const card = await openUpdate(page)
  await card.getByTestId('install-run').click()
  await expect.poll(() => setup.ws !== null, { timeout: 20000 }).toBe(true)
  setup.exit(3)
  await expect(card).toHaveAttribute('data-phase', 'failed')
  const error = card.getByTestId('install-error')
  await expect(error.locator('.notice-title')).toHaveText("Couldn't update Codex")
  await expect(error.locator('details')).toHaveCount(0)
  await expect(card.getByTestId('install-exit-note')).toHaveCount(0)
  await expect(card).not.toContainText(/exited|exit code/i)
  await card.getByTestId('install-details').click()
  await expect(card.getByTestId('install-exit-note')).toHaveText('exited with code 3')
  setup.ws = null
  await error.getByRole('button', { name: 'Retry' }).click()
  await expect.poll(() => setup.opened.length).toBe(2)
  await expect.poll(() => setup.ws !== null, { timeout: 20000 }).toBe(true)
  setup.exit(0)
  await expect(card.getByTestId('install-title')).toHaveText('Codex is still 0.165.0')
})

test('a missing CLI shows one banner whose Install opens the official command in place, and Sign in again opens the sign-in card', async ({ page }) => {
  const calls = await stubAgentsTab(page, { roster: [CODEX],
    statuses: { codex: { installed: false, logged_in: null, login_available: true, setup: OFFER } } })
  await stubSetup(page, { offers: { codex: OFFER } })
  await openCodexPage(page)
  await expect(page.getByTestId('agent-problem')).toContainText("Codex isn't installed on this computer.")
  await expect(page.getByTestId('setup-detail-codex')).toHaveText('Install')
  await page.getByTestId('setup-detail-codex').click()
  const card = page.getByTestId('agent-fix').getByTestId('install-card')
  await expectCommandFolded(card, 'npm install -g @openai/codex')
  await card.getByTestId('install-cancel').click()
  await expect(card).toHaveCount(0)
  // 로그인 상태를 모를 때(null)도 공식 로그인 명령이 있으면 ⋯ 에 Sign in again 이 선다 - 누르면 줄 안의 로그인 카드다(D474 → D699)
  await page.getByTestId('agent-detail-more').click()
  await page.getByTestId('agent-detail-signin').click()
  await expect(page.getByTestId('sign-in-card')).toBeVisible()
  await expect.poll(() => calls.logins, { timeout: 20000 }).toEqual(['codex'])
})

test('the dsh banner types the install command into a terminal in place, and the person presses Enter', async ({ page }) => {
  const DSH = { id: 'dsh-agent', name: 'DeepSeek Harness', runtime: 'dsh', enabled: true, engine: { model_id: 'dsh' } }
  await stubAgentsTab(page, { roster: [DSH] })
  await page.route('**/api/registry/setup', (r) => r.fulfill({ json: { git: { ok: true }, node: { ok: true }, dsh: { ok: false, install: 'npm i -g @deepseek-ai/dsh' } } }))
  const opened = []
  await page.route('**/api/terminals', (r) => {
    if (r.request().method() !== 'POST') return r.fulfill({ json: { terminals: [] } })
    opened.push(r.request().postDataJSON())
    return r.fulfill({ json: { id: 'shell-1', alive: true, shell: true, typed: true, label: 'shell', argv: ['powershell'], cwd: 'C:/x', exit_note: null } })
  })
  await page.routeWebSocket('**/api/terminals/shell-1/stream', (ws) => {
    ws.send(JSON.stringify({ event: 'backlog', data: 'PS C:\\x> npm i -g @deepseek-ai/dsh', info: { id: 'shell-1', alive: true } }))
  })
  await page.route('**/api/terminals/shell-1', (r) => r.fulfill({ json: { closed: true, id: 'shell-1' } }))
  await openAgents(page)
  await page.getByTestId('agent-hub-connect-open').click()
  await expect(page.getByTestId('setup-dsh')).toContainText("dsh isn't installed.")
  await page.getByTestId('setup-install-dsh').click()
  const card = page.getByTestId('setup-dsh-install')
  await expectCommandFolded(card, 'npm i -g @deepseek-ai/dsh')
  expect(opened).toEqual([])
  await card.getByTestId('install-run').click()
  await expect.poll(() => opened.map((b) => [b.shell, b.type]), { timeout: 20000 }).toEqual([[true, 'npm i -g @deepseek-ai/dsh']])   // 타이핑만 한다 - Enter 는 사람이다
  await expect(card.getByTestId('install-terminal')).toHaveAttribute('data-open', 'true')
  await expect(page.getByRole('dialog')).toHaveCount(0)
})
