// Agent Hub 의 구독 · 개인 에이전트와 Settings 의 API 키를 나눠 확인한다.
// 설치 · 로그인은 해당 줄 안에서 열리고, 실행할 명령은 서버가 정한다.
// API 키는 보안 저장소로만 보내고 화면 · 브라우저 저장소에 남기지 않는다.
import { test, expect } from './nablaTest.js'
import { openConnectAdvanced, pickProvider } from './frame.js'
import { stubLoginTerminal } from './login-terminal.js'
import { CONNECTIONS, CONNECTION_KEYS, KEYS, REMOTE_SET, REMOTE_UNSET, STATUSES, openSettings, stubConnect } from './settingsConnectFixtures.js'

async function keyMenu(dialog, name) {
  await dialog.getByTestId(`connect-key-${name}`).getByRole('button', { name: /^More actions for / }).click()
}

const FAKE_KEY = 'sk-TEST-only-not-a-real-key-71c2'
const FAKE_CONNECTION_KEY = 'nck_TEST_only_not_a_real_connection_key_5f0a'

async function noSecretAnywhere(page, secret) {
  expect(await page.content()).not.toContain(secret)
  const stores = await page.evaluate(() => JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage }))
  expect(stores).not.toContain(secret)
}

test('connected providers are listed with one short status, the rest wait behind Add provider', async ({ page }) => {
  await stubConnect(page)
  // 구독 · 키 · 개인 에이전트는 Agent Hub › Providers 의 두 칸이고(D760), API 키는 Settings › API keys 에도 선다(D670)
  const section = await openSettings(page)
  const list = section.getByTestId('connect-list')
  await expect(section.getByTestId('connect-add')).toBeVisible()
  // 이어진 것만 왼쪽에 선다 - 묶음의 차례(들인 구독 · 깔려만 있는 구독 · 키 · 개인 에이전트) 그대로이고, 줄마다 이름과 짧은 상태 하나다
  const rows = await list.locator('[data-testid^="connect-pick-"]').evaluateAll((els) => els.map((el) => [
    el.dataset.testid.replace('connect-pick-', ''), el.querySelector('.list-row-title').textContent, el.querySelector('.list-row-meta').textContent]))
  expect(rows).toEqual([
    ['sub-claude', 'Claude', 'Signed in'], ['sub-chatgpt', 'ChatGPT', 'Signed out'], ['sub-grok', 'Grok Build', 'Installed'], ['sub-hermes', 'Hermes', 'Installed'],
    // DeepSeek 의 키는 제 줄이 없다 - 그 키로 도는 하네스의 줄이 남은 일을 말한다(D880)
    ['sub-kimi', 'Kimi Code', 'Installed'], ['sub-deepseek', 'DeepSeek', 'Not installed'], ['key-ANTHROPIC_API_KEY', 'Anthropic', 'API key'],
    ['bot-grok-bot', 'Grok Bot', 'Connection key'], ['bot-dot', 'Dots', 'Ready to sign in'],
  ])
  await expect(list).not.toContainText('demo@example.com')
  // 첫 줄이 골라진 채 열리고, 가린 메일은 상세에만 있다
  await expect(section.getByTestId('connect-pick-sub-claude')).toHaveAttribute('aria-current', 'true')
  await expect(section.getByTestId('connect-account-claude-switch')).toHaveAttribute('aria-checked', 'true')
  const signedIn = section.getByTestId('connect-account-claude-meta')
  await expect(signedIn).toContainText('Signed in as')
  await expect(signedIn).not.toContainText('demo@example.com')
  await pickProvider(section, 'sub-chatgpt')
  await expect(section.getByTestId('connect-account-codex-action')).toHaveText('Sign in')
  await expect(section.getByTestId('connect-sub-claude')).toHaveCount(0)            // 상세는 한 번에 하나다
  await pickProvider(section, 'bot-dot')
  await expect(section.getByTestId('connect-bot-dot-meta')).toHaveText('Sign-in is set up on this computer')

  // 아직 잇지 않은 것은 더하기 칸의 타일이다 - 목록에 선 것은 되풀이하지 않는다
  await section.getByTestId('connect-add').click()
  const add = section.getByTestId('connect-add-pane')
  await expect(add.getByRole('heading', { name: 'Add provider' })).toBeVisible()
  const tiles = (label) => add.getByRole('region', { name: label, exact: true }).getByRole('button')
  // 어디서 도는지가 이름 아래에 서고, 묶음이 모두 같으면 제목 아래에 한 번이다. Cursor 는 Grok Build 가 됐으므로 새로 이으라고 권하지 않는다(D862)
  await expect(tiles('Coding agents')).toHaveText(['GitHub CopilotTeams, in a terminal', 'AntigravityChat and teams', 'OpenCodeChat and teams', 'DevinTeams, in a terminal'])
  await expect(tiles('More coding agents')).toHaveText(['Aider', 'Goose', 'Rovo Dev'])
  await expect(add.getByRole('region', { name: 'More coding agents' }).getByText('Teams, in a terminal')).toHaveCount(1)
  await expect(tiles('Personal agents')).toHaveText(['Muse', 'Duet', 'Gemini', 'Another bot'])
  await expect(tiles('API keys')).toHaveText(['OpenAI', 'Google', 'xAI'])
  await expect(tiles('On this computer')).toHaveText(['Local models'])
  await expect(section.getByTestId('connect-tile-key-AA_API_KEY')).toHaveCount(0)
  const dialog = await openSettings(page, 'keys')
  await expect(dialog.getByTestId('connect-key-ANTHROPIC_API_KEY')).toContainText('Stored in Windows Credential Manager')
  await expect(dialog.getByTestId('connect-key-DEEPSEEK_API_KEY')).toContainText('Plain text in .env')
  await expect(dialog.getByTestId('connect-panes')).toHaveCount(0)
  // 옛 절의 글 · 변수 이름 · 마스킹 꼬리 · .env 경로가 없다
  await expect(dialog.getByText('Keys are never shown — overwrite only')).toHaveCount(0)
  await expect(dialog.getByText('ANTHROPIC_API_KEY', { exact: true })).toHaveCount(0)
  expect(await dialog.innerText()).not.toContain('••••')
  expect(await dialog.innerText()).not.toContain('Nabla\\.env')
})

test('a browser sign-in opens inline and updates the provider row', async ({ page }) => {
  const { state } = await stubConnect(page)
  const term = await stubLoginTerminal(page)
  const dialog = await openSettings(page)
  await pickProvider(dialog, 'sub-chatgpt')
  await dialog.getByTestId('connect-account-codex-action').click()
  const card = dialog.getByTestId('sign-in-card')
  await expect(card).toBeVisible()
  await expect(dialog.getByTestId('connect-pick-sub-chatgpt')).toContainText('Signing in')
  await expect.poll(() => term.opened.map((o) => o.id)).toEqual(['codex'])
  expect(Object.keys(term.opened[0].body).sort()).toEqual(['cols', 'rows'])
  await expect.poll(() => term.sockets).toBe(1)
  state.statuses.codex = { ...STATUSES.codex, logged_in: true, email: 'new@example.com' }
  term.exit(0)
  const status = dialog.getByTestId('connect-account-codex-meta')
  await expect(status).toContainText('Signed in as', { timeout: 10_000 })
  await status.getByRole('button', { name: 'Show email' }).click()
  await expect(status).toContainText('new@example.com')
  await expect(card).toHaveCount(0)
  await expect(dialog.getByTestId('connect-pick-sub-chatgpt').locator('.list-row-meta')).toHaveText('Signed in')
})

test('a running sign-in survives a look at another provider, and a half-typed key asks before it is dropped', async ({ page }) => {
  await stubConnect(page)
  const term = await stubLoginTerminal(page)
  const dialog = await openSettings(page)
  await pickProvider(dialog, 'sub-chatgpt')
  await dialog.getByTestId('connect-account-codex-action').click()
  await expect.poll(() => term.sockets).toBe(1)
  await pickProvider(dialog, 'sub-claude')
  await expect(dialog.getByTestId('sign-in-card')).toBeHidden()
  await expect(dialog.getByTestId('connect-sub-claude')).toBeVisible()
  await pickProvider(dialog, 'sub-chatgpt')
  await expect(dialog.getByTestId('sign-in-card')).toBeVisible()
  expect(term.sockets).toBe(1)                                              // 숨은 동안 끊기거나 다시 시작하지 않았다
  await dialog.getByTestId('sign-in-cancel').click()
  // 타일을 고르면 키 칸이 곧바로 열린다. 쓰던 키를 두고 다른 키로 가면 묻고, 그만두면 쓰던 자리로 돌아온다
  await pickProvider(dialog, 'key-OPENAI_API_KEY')
  await dialog.getByTestId('key-input').fill('half-typed')
  await dialog.getByTestId('connect-add-back').filter({ visible: true }).click()
  await dialog.getByTestId('connect-tile-key-XAI_API_KEY').click()
  const ask = page.getByTestId('ask-box')
  await expect(ask).toContainText('Discard unsaved changes?')
  await ask.getByRole('button', { name: 'Cancel' }).click()
  await expect(dialog.getByTestId('connect-key-OPENAI_API_KEY').getByTestId('key-input')).toHaveValue('half-typed')
})

test('a narrow window shows the list first and one provider at a time', async ({ page }) => {
  await page.setViewportSize({ width: 760, height: 900 })
  await stubConnect(page)
  const setup = await openSettings(page)
  const list = setup.getByTestId('connect-list')
  await expect(setup.getByTestId('connect-add')).toBeVisible()
  await expect(setup.getByTestId('connect-detail')).toBeHidden()
  await setup.getByTestId('connect-pick-sub-chatgpt').locator('[data-list-row-trigger]').click()
  await expect(list).toBeHidden()
  await expect(setup.getByRole('heading', { name: 'ChatGPT' })).toBeFocused()
  await setup.getByTestId('connect-list-back').filter({ visible: true }).click()
  await expect(list).toBeVisible()
  await expect(setup.getByTestId('connect-pick-sub-chatgpt').locator('[data-list-row-trigger]')).toBeFocused()
  // 더하기 칸 → 타일 → 뒤로는 타일로, 한 번 더 뒤로는 목록으로 간다
  await setup.getByTestId('connect-add').click()
  await setup.getByTestId('connect-tile-bot-muse').click()
  await expect(setup.getByRole('heading', { name: 'Muse' })).toBeFocused()
  await setup.getByTestId('connect-add-back').filter({ visible: true }).click()
  await expect(setup.getByRole('heading', { name: 'Add provider' })).toBeFocused()
  await setup.getByTestId('connect-list-back').filter({ visible: true }).click()
  await expect(list).toBeVisible()
})

test('a tool that is not installed starts at the install step with the official command', async ({ page }) => {
  const { writes } = await stubConnect(page, {
    onWrite: ({ method, path }) => (method === 'POST' && path === '/api/agent-catalog/copilot/setup'
      ? { json: { id: 'term_test_install', label: 'shell', shell: true, typed: true } } : null),
  })
  await page.route('**/api/agent-catalog/copilot/version', (route) => route.fulfill({ json: {
    harness_id: 'copilot', installed: false, offer: { harness_id: 'copilot', name: 'Copilot CLI', install: 'npm install -g @github/copilot' },
  } }))
  const dialog = await openSettings(page)
  await pickProvider(dialog, 'sub-copilot')                                      // 타일 한 번이 곧 설치 단계다
  const card = dialog.getByTestId('install-card')
  await card.getByText('Command', { exact: true }).click()
  await expect(card.getByTestId('install-command')).toContainText('npm install -g @github/copilot')
  await card.getByTestId('install-run').click()
  const request = () => writes.find((w) => w.path === '/api/agent-catalog/copilot/setup')
  await expect.poll(() => request()?.body).toMatchObject({ action: 'install' })
  const sent = request().body
  expect(JSON.stringify(sent)).not.toContain('npm install')                      // 명령 글은 서버의 고정 표에서 온다
})

test('Add account on a tool installed but not yet in Nabla uses the existing catalog switch', async ({ page }) => {
  const { writes } = await stubConnect(page, {
    onWrite: ({ method, path }) => (method === 'PUT' && path === '/api/agent-catalog/kimi/enabled' ? { json: { installed: [], available: [] } } : null),
  })
  const dialog = await openSettings(page)
  await pickProvider(dialog, 'sub-kimi')
  await dialog.getByTestId('connect-sub-kimi-add-account').click()
  await expect.poll(() => writes.find((w) => w.path === '/api/agent-catalog/kimi/enabled')?.body).toEqual({ distro: null, enabled: true })
})

test('a WSL-only agent shows the official command to run there instead of an in-app window', async ({ page }) => {
  await stubConnect(page, { statuses: { ...STATUSES, hermes: { ...STATUSES.hermes, logged_in: false } } })
  const dialog = await openSettings(page)
  await pickProvider(dialog, 'sub-hermes')
  await dialog.getByTestId('connect-sub-hermes-action').click()
  const modal = page.getByTestId('sign-in-command-panel')
  await expect(page.getByTestId('sign-in-card')).toHaveCount(0)
  await expect(modal.getByTestId('sign-in-command')).toContainText('hermes auth')
  await expect(modal).toContainText('Use a terminal in WSL')
  await expect(dialog.getByTestId('connect-sub-hermes-meta')).not.toContainText('Signed in as')
})

test('an API key goes to the OS keyring only and never stays on the page', async ({ page }) => {
  const { writes, state } = await stubConnect(page, {
    onWrite: ({ method, path, body, state: s }) => {
      if (method !== 'PUT' || path !== '/api/settings/api-keys') return null
      const [[name, value]] = Object.entries(body.keys)
      s.keys.keys = s.keys.keys.map((k) => (k.env === name ? { ...k, configured: Boolean(value), source: value ? 'keyring' : null } : k))
      return { json: { ok: true, changed: [name], keys: s.keys.keys, secure_storage: s.keys.secure_storage } }
    },
  })
  const dialog = await openSettings(page, 'keys')
  await dialog.getByTestId('connect-key-OPENAI_API_KEY-pill').click()
  const modal = page.getByTestId('connect-api-key')
  await expect(modal).toHaveAttribute('data-mode', 'edit')
  await expect(modal.getByTestId('key-input')).toHaveAttribute('type', 'password')
  await expect(modal.getByTestId('key-console')).toHaveAttribute('href', 'https://platform.openai.com/api-keys')
  await modal.getByTestId('key-input').fill('two words')
  await expect(modal.getByTestId('key-error')).toHaveText('Paste the key on one line, without spaces')
  await expect(modal.getByTestId('key-save')).toBeDisabled()
  await modal.getByTestId('key-input').fill(FAKE_KEY)
  await modal.getByTestId('key-save').click()
  const openai = dialog.getByTestId('connect-key-OPENAI_API_KEY')
  await expect(openai).toContainText('Stored in Windows Credential Manager')
  const put = writes.find((w) => w.method === 'PUT' && w.path === '/api/settings/api-keys')
  expect(put.body).toEqual({ keys: { OPENAI_API_KEY: FAKE_KEY }, store: 'keyring' })
  await expect(modal.getByTestId('key-input')).toHaveCount(0)
  await noSecretAnywhere(page, FAKE_KEY)
  await openai.getByTestId('key-done').click()
  await expect(openai.getByTestId('connect-api-key-next')).toHaveCount(0)
  expect(state.keys.keys.find((k) => k.env === 'OPENAI_API_KEY').source).toBe('keyring')
  await noSecretAnywhere(page, FAKE_KEY)
})

test('disconnecting a key asks inside the window, then sends an empty keyring write', async ({ page }) => {
  const { writes } = await stubConnect(page)
  const dialog = await openSettings(page, 'keys')
  await expect(dialog.getByTestId('connect-key-ANTHROPIC_API_KEY')).toContainText('Stored in Windows Credential Manager')
  await keyMenu(dialog, 'ANTHROPIC_API_KEY')
  await page.getByTestId('key-disconnect').click()
  const modal = page.getByTestId('connect-api-key')
  await expect(modal).toContainText('Remove the Anthropic key?')
  await modal.getByTestId('key-disconnect-confirm').click()
  await expect(page.getByTestId('connect-api-key')).toHaveCount(0)
  expect(writes.find((w) => w.method === 'PUT').body).toEqual({ keys: { ANTHROPIC_API_KEY: '' }, store: 'keyring' })
})

test('without secure storage the key field is off and says why', async ({ page }) => {
  const keys = (await import('./settingsConnectFixtures.js')).KEYS
  await stubConnect(page, { keys: { ...keys, secure_storage: { available: false, backend: null,
    reason: "Secure storage for API keys isn't available in this version of Nabla yet" } } })
  const dialog = await openSettings(page, 'keys')
  await dialog.getByTestId('connect-key-XAI_API_KEY-pill').click()
  const modal = page.getByTestId('connect-api-key')
  await expect(modal.getByTestId('key-input')).toBeDisabled()
  await expect(modal).toContainText("Secure storage for API keys isn't available in this version of Nabla yet")
})

test('a save whose old .env line could not be removed is shown as saved, with the line to delete', async ({ page }) => {
  const OLD_COPY_LEFT = "Saved in secure storage, but the old line in the .env file couldn't be removed. Delete it by hand."
  const { state } = await stubConnect(page, {
    onWrite: ({ method, path, body, state: s }) => {
      if (method !== 'PUT' || path !== '/api/settings/api-keys') return null
      const [[name]] = Object.entries(body.keys)
      // 서버처럼: 키링에는 들어갔고 옛 줄은 남았다 — 목록은 그 줄(file)을 말한다
      s.keys.keys = s.keys.keys.map((k) => (k.env === name ? { ...k, configured: true, source: 'file' } : k))
      return { status: 409, json: { detail: OLD_COPY_LEFT, code: 'old_copy_left' } }
    },
  })
  const dialog = await openSettings(page, 'keys')
  await keyMenu(dialog, 'DEEPSEEK_API_KEY')
  const modal = page.getByTestId('connect-api-key')
  await page.getByTestId('key-replace').click()
  await modal.getByTestId('key-input').fill(FAKE_KEY)
  await modal.getByTestId('key-save').click()
  const row = dialog.getByTestId('connect-key-DEEPSEEK_API_KEY')
  await expect(row.getByTestId('key-error')).toContainText(OLD_COPY_LEFT)
  await expect(row.getByTestId('key-input')).toHaveCount(0)
  await expect(row).toContainText('Plain text in .env')
  expect(state.keys.keys.find((k) => k.env === 'DEEPSEEK_API_KEY').source).toBe('file')
  await noSecretAnywhere(page, FAKE_KEY)
})

test('a plain-text .env key offers to move it to secure storage', async ({ page }) => {
  await stubConnect(page)
  const dialog = await openSettings(page, 'keys')
  await expect(dialog.getByTestId('connect-key-DEEPSEEK_API_KEY')).toContainText('Plain text in .env')
  await keyMenu(dialog, 'DEEPSEEK_API_KEY')
  const modal = page.getByTestId('connect-api-key')
  await page.getByTestId('key-replace').click()
  await expect(modal).toContainText('Saving here also removes the plain-text copy from the .env file.')
})

test('a cloud bot connects right in its pane: 1-click handoff, MCP URL and no key', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  const { writes } = await stubConnect(page)
  const dialog = await openSettings(page)
  const muse = await pickProvider(dialog, 'bot-muse')
  await expect(muse.getByTestId('bot-address')).toContainText(REMOTE_SET.url)
  await expect(muse.getByTestId('bot-oauth-note')).toContainText('OAuth is not set up for this bot on this host')
  await expect(muse.getByTestId('bot-primary-action')).toHaveText('Copy message and open Muse')
  await expect(muse.getByTestId('bot-message')).toHaveText(`Create a custom connector for the MCP server ${REMOTE_SET.url}, then call workspace_overview in Nabla once to confirm the connection.`)
  await expect(muse.getByTestId('connect-this-computer')).toHaveCount(0)          // 이 PC 가 게이트웨이면 봇이 이 PC 로 바로 온다
  await expect(muse.getByTestId('connect-bot-muse-pill')).toHaveCount(0)
  await expect(page.getByTestId('connect-bot')).toHaveCount(0)
  expect(writes).toEqual([])
})

test('a cloud bot pane says first whether this computer is reachable, and names the bots already working here', async ({ page }) => {
  await stubConnect(page, { remote: REMOTE_UNSET, connections: [], connectionKeys: {} })
  const pc = { device_id: 'dev_1', name: 'Studio PC', platform: 'windows', host_enabled: false, allow_remote_mcp: true, tunnel_connected: false, relay_online: null, pc_home: { paired: false } }
  let status = { signed_in: false, account: null, this_device: pc }
  let callers = []
  await page.route('**/api/connect/status', (route) => route.fulfill({ json: status }))
  await page.route('**/api/connect/pc-home/callers', (route) => route.fulfill({ json: { callers, local_connection: callers.length ? 'pc-home' : null } }))
  await page.clock.install()
  const dialog = await openSettings(page)
  await expect(dialog.getByTestId('connect-list').locator('[data-testid^="connect-pick-bot-"]')).toHaveCount(0)
  await pickProvider(dialog, 'bot-claude-duet')
  const here = dialog.getByTestId('connect-this-computer')
  await expect(here).toHaveAttribute('data-reach', 'off')
  await expect(here).toContainText('Turn this on first')
  await expect(here.getByRole('button', { name: 'Set up' })).toBeVisible()
  await expect(dialog.getByTestId('bot-primary-action')).toHaveText('Open in Claude Duet')
  // 켜는 동안과 켠 뒤를 누르지 않아도 따라간다
  status = { ...status, signed_in: true, this_device: { ...pc, host_enabled: true } }
  await page.clock.fastForward(11_000)
  await expect(here).toHaveAttribute('data-reach', 'waiting')
  await expect(here).toContainText('Not online yet')
  status = { ...status, this_device: { ...pc, host_enabled: true, tunnel_connected: true, relay_online: true } }
  await page.clock.fastForward(11_000)
  await expect(here).toHaveAttribute('data-reach', 'ready')
  await expect(here.getByRole('button')).toHaveCount(0)
  // 봇이 로그인을 마치고 이 PC 를 쓰면 돌아온 사람의 목록에 그 봇이 선다
  status = { ...status, this_device: { ...status.this_device, pc_home: { paired: true } } }
  callers = [{ id: 'c1', name: 'Claude Duet', service: 'claude-duet', account_label: null, permission_tier: 'supervised_strict', last_seen_at: null }]
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  const duet = dialog.getByTestId('connect-pick-caller-c1')
  await expect(duet).toContainText('Claude Duet')
  await page.clock.fastForward(11_000)
  await expect(here).toHaveAttribute('data-reach', 'linked')
  await duet.locator('[data-list-row-trigger]').click()
  await expect(dialog.getByTestId('connect-caller-c1-meta')).toContainText('Works on this computer')
  await expect(dialog.getByTestId('connect-caller-c1-meta')).toContainText('No contact yet')
  await expect(dialog.getByTestId('connect-caller-c1-meta')).not.toContainText('Connected')
  await expect(dialog.getByTestId('connect-caller-c1-open')).toBeVisible()
  // `Set up` 은 여는 자리로 보낸다
  status = { ...status, this_device: pc }
  await pickProvider(dialog, 'bot-muse')
  await page.clock.fastForward(11_000)
  await dialog.getByTestId('connect-this-computer-setup').click()
  await expect(page.getByTestId('settings')).toHaveAttribute('data-section', 'connect')       // 주소의 해시는 연 뒤 지워진다
})

test('without a local gateway address, cloud bots show the hosted OAuth URL while static key creation stays blocked', async ({ page }) => {
  await stubConnect(page, {
    remote: REMOTE_UNSET,
    connections: [{ id: 'my-bot', kind: 'personal', service: 'other', created_at: '2026-10-21T01:00:00Z', revoked_at: null }],
    connectionKeys: { 'my-bot': { issued_at: '2026-10-22T09:00:00Z', rotated_at: null } },
  })
  const dialog = await openSettings(page)
  const grok = await pickProvider(dialog, 'bot-grok-bot')
  await expect(grok.getByTestId('bot-address')).toHaveText('https://mcp.nablanous.com/mcp')
  await expect(grok.getByTestId('bot-address-field')).toContainText('Hosted URL')
  // 호스팅 주소의 봇에는 덧말 · 데이터 출처 줄이 없다
  await expect(grok.getByTestId('bot-oauth-note')).toHaveCount(0)
  await expect(grok).not.toContainText('Data source')
  await expect(grok.getByTestId('bot-primary-action')).toHaveText('Copy message and open Grok Bot')
  await expect(grok.getByTestId('connect-bot-grok-bot-pill')).toHaveCount(0)      // 예전 열쇠가 없으면 열쇠 줄도 없다
  // dot 도 열쇠 없이 호스팅 OAuth URL 로 곧바로 연결한다
  const dot = await pickProvider(dialog, 'bot-dot')
  await expect(dot.getByTestId('bot-address')).toHaveText('https://mcp.nablanous.com/mcp')
  await expect(dot.getByTestId('bot-primary-action')).toHaveText('Copy URL and open ChatGPT / Dots')
  // 정적 키는 이 PC 가 게이트웨이일 때만 만들 수 있다 - 그 밖의 PC 에는 만드는 줄이 없다
  const other = await pickProvider(dialog, 'bot-other')
  await expect(other.getByTestId('bot-primary-action')).toHaveText('Copy MCP URL')
  await expect(other.getByTestId('bot-oauth-note')).toHaveCount(0)
  await expect(other.getByTestId('connect-bot-other-pill')).toHaveCount(0)
  // 이미 만든 연결은 목록에 서고, 창은 호스팅 주소를 안내하지 않는다
  await expect(dialog.getByTestId('connect-pick-bot-conn:my-bot')).toContainText('Connection key')
  await pickProvider(dialog, 'bot-conn:my-bot')
  await dialog.getByTestId('connect-bot-conn:my-bot-pill').click()
  const custom = page.getByTestId('connect-bot')
  await expect(custom.getByTestId('bot-address-missing')).toContainText('Remote address not set up on this computer')
  await expect(custom.getByTestId('bot-address')).toHaveCount(0)
})

test('disconnecting a bot with a legacy key keeps rotate available and warns accurately when OAuth is not set up', async ({ page }) => {
  const { writes } = await stubConnect(page, {
    onWrite: ({ method, path }) => (method === 'DELETE' && path === '/api/connections/grok-bot/key'
      ? { json: { connection: 'grok-bot', revoked: true } } : null),
  })
  const dialog = await openSettings(page)
  const detail = await pickProvider(dialog, 'bot-grok-bot')
  await expect(detail).toContainText('Send the connect message to your Grok Bot.')
  await expect(detail).toContainText('Do not add it to a shared Team Bot.')
  await expect(detail.getByTestId('connect-bot-grok-bot-pill')).toHaveText('Manage')
  await detail.getByTestId('connect-bot-grok-bot-pill').click()
  const modal = page.getByTestId('connect-bot')
  await expect(modal.getByTestId('bot-rotate')).toBeVisible()
  await expect(modal.getByTestId('bot-disconnect')).toHaveText('Disconnect legacy key')
  await modal.getByTestId('bot-disconnect').click()
  await expect(modal.getByTestId('bot-disconnect-confirm')).toContainText('Reconnect with OAuth afterward.')
  await expect(modal.getByTestId('bot-disconnect-confirm')).not.toContainText('OAuth sign-in keeps working')
  await modal.getByTestId('bot-disconnect-go').click()
  await expect(page.getByTestId('connect-bot')).toHaveCount(0)
  expect(writes.map((w) => `${w.method} ${w.path}`)).toEqual(['DELETE /api/connections/grok-bot/key'])
})

test('a bot window stays open while its static key is being made, and a refused copy can be pressed again', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  let release
  const held = new Promise((resolve) => { release = resolve })
  let asked = false
  await stubConnect(page, {
    connections: CONNECTIONS,
    onWrite: async ({ method, path }) => {
      if (method === 'PUT' && path === '/api/connections/my-bot') return { json: { id: 'my-bot', kind: 'personal' } }
      if (method === 'POST' && path === '/api/connections/my-bot/key') {
        asked = true
        await held
        return { json: { connection: 'my-bot', key: FAKE_CONNECTION_KEY } }
      }
      return null
    },
  })
  const dialog = await openSettings(page)
  await pickProvider(dialog, 'bot-other')
  await dialog.getByTestId('connect-bot-other-pill').click()
  const modal = page.getByTestId('connect-bot')
  await modal.getByTestId('bot-name').fill('My Bot')
  await modal.getByTestId('bot-key-create').click()
  await expect.poll(() => asked).toBe(true)
  // 서버가 열쇠를 만드는 동안은 닫히지 않는다 - 닫으면 그 열쇠를 받지 못한다. 이름도 바꿀 수 없다(다른 연결의 Open 으로 창을 갈 수 없다)
  await expect(modal.getByRole('button', { name: 'Done' })).toBeDisabled()
  await expect(modal.getByTestId('bot-name')).toBeDisabled()
  await page.keyboard.press('Escape')
  await modal.getByRole('button', { name: 'Close' }).click()
  await expect(modal).toBeVisible()
  release()
  await expect(modal.getByTestId('bot-key-copy')).toBeVisible()
  await expect(modal.getByTestId('bot-name')).toBeDisabled()            // 만든 열쇠는 그 이름의 연결 것이다
  await expect(modal.getByTestId('bot-name')).toHaveValue('My Bot')

  await page.evaluate(() => {
    const write = navigator.clipboard.writeText.bind(navigator.clipboard)
    let refuse = true
    navigator.clipboard.writeText = (text) => (refuse ? ((refuse = false), Promise.reject(new Error('denied'))) : write(text))
  })
  await modal.getByTestId('bot-key-copy').click()
  await expect(modal.getByTestId('bot-error')).toHaveText('Could not copy the key. Try Copy key again.')
  await modal.getByTestId('bot-key-copy').click()
  await expect(modal.getByTestId('bot-key-copy')).toContainText('Copied')
  await expect(modal.getByTestId('bot-error')).toHaveCount(0)
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(FAKE_CONNECTION_KEY)
  await noSecretAnywhere(page, FAKE_CONNECTION_KEY)
})

test('another bot defaults to OAuth, and Create key makes a named connection with a clipboard-only key', async ({ page }) => {
  const { writes } = await stubConnect(page, {
    connections: CONNECTIONS,
    onWrite: ({ method, path }) => {
      if (method === 'PUT' && path === '/api/connections/my-bot') return { json: { id: 'my-bot', kind: 'personal' } }
      if (method === 'POST' && path === '/api/connections/my-bot/key') return { json: { connection: 'my-bot', key: FAKE_CONNECTION_KEY } }
      return null
    },
  })
  const dialog = await openSettings(page)
  const other = await pickProvider(dialog, 'bot-other')
  await expect(other.getByTestId('bot-primary-action')).toHaveText('Copy MCP URL')
  await expect(other.getByTestId('bot-address')).toHaveText(REMOTE_SET.url)
  await dialog.getByTestId('connect-bot-other-pill').click()
  const modal = page.getByTestId('connect-bot')
  await modal.getByTestId('bot-name').fill('Muse')
  await expect(modal).toContainText('Pick Muse under Personal agents instead')
  await expect(modal.getByTestId('bot-key-create')).toBeDisabled()
  await modal.getByTestId('bot-name').fill('My Bot')
  await expect(modal).toContainText('Connection name my-bot')
  await expect(modal.getByTestId('bot-gateway-note')).toContainText('--connection my-bot:read-only')
  await modal.getByTestId('bot-key-create').click()
  await expect(modal.getByTestId('bot-key-copy')).toBeVisible()
  await expect(modal.getByTestId('bot-gateway-note')).toContainText('--connection my-bot:read-only')
  expect(writes.find((w) => w.path === '/api/connections/my-bot').body).toEqual({ kind: 'personal', service: 'other', tenant: 'my-bot', create_only: true })
  await noSecretAnywhere(page, FAKE_CONNECTION_KEY)
})

// ── #219 검토: 이미 있는 연결을 갈아 끼우지 않는다 · MCP 토큰은 쓰기만 하고 있다 · 없다만 보인다 · 끊기가 남긴 .env 줄을 알린다 ──

test('another bot named like a live connection opens that connection instead of replacing it', async ({ page }) => {
  const mine = { id: 'my-bot', kind: 'personal', service: 'other', transport: 'relay', can: { report: true, memory: true },
    allow: { max_permission: 'edits' }, created_at: '2026-10-21T01:00:00Z', revoked_at: null }
  const { writes } = await stubConnect(page, {
    connections: [...CONNECTIONS, mine],
    connectionKeys: { ...CONNECTION_KEYS, 'my-bot': { issued_at: '2026-10-22T09:00:00Z', rotated_at: null } },
  })
  const dialog = await openSettings(page)
  await pickProvider(dialog, 'bot-other')
  await dialog.getByTestId('connect-bot-other-pill').click()
  const modal = page.getByTestId('connect-bot')
  await modal.getByTestId('bot-name').fill('My Bot')
  await expect(modal.getByTestId('bot-name-taken')).toContainText('my-bot is already connected. Open it to manage its key.')
  await expect(modal.getByTestId('bot-key-create')).toBeDisabled()
  await modal.getByTestId('bot-open-existing').click()
  const existing = page.getByTestId('connect-bot')
  await expect(existing.getByRole('heading')).toHaveText('my-bot')
  await expect(existing.getByTestId('bot-rotate')).toBeVisible()
  expect(writes).toEqual([])                                              // 문서를 갈아 끼우는 PUT 이 없다
})

test('a connection made elsewhere after the list loaded is read again and not replaced', async ({ page }) => {
  const { writes } = await stubConnect(page, {
    elsewhere: [{ id: 'my-bot', kind: 'personal', service: 'other', created_at: '2026-10-23T00:00:00Z', revoked_at: null }],
  })
  const dialog = await openSettings(page)
  await pickProvider(dialog, 'bot-other')
  await dialog.getByTestId('connect-bot-other-pill').click()
  const modal = page.getByTestId('connect-bot')
  await modal.getByTestId('bot-name').fill('My Bot')
  await expect(modal).toContainText('Connection name my-bot')
  await modal.getByTestId('bot-key-create').click()
  await expect(modal.getByTestId('bot-error')).toHaveText('my-bot is already connected. Open it to manage its key.')
  expect(writes).toEqual([])
})

test('a connection made after the window read the name is refused by the server and not replaced', async ({ page }) => {
  // 창이 이름을 다시 읽은(404) 뒤 · 보내기 전에 다른 곳(CLI · 다른 창)이 같은 이름을 만들었다 — 서버가 `create_only` 를 잠금 안에서 재어 409 로 답하고,
  // 창은 목록을 다시 읽어 그 연결을 열 길(`Open my-bot`)을 보인다. 열쇠는 내지 않는다(#219 리뷰 d P2)
  const theirs = { id: 'my-bot', kind: 'personal', service: 'other', transport: 'relay', created_at: '2026-10-23T00:00:00Z', revoked_at: null }
  const { writes } = await stubConnect(page, {
    onWrite: ({ method, path, body, state: s }) => {
      if (method !== 'PUT' || path !== '/api/connections/my-bot') return null
      s.connections.push(theirs)
      return body?.create_only === true
        ? { status: 409, json: { detail: 'A connection with this ID already exists' } }
        : { json: { ...theirs, ...body, transport: 'stdio' } }
    },
  })
  const dialog = await openSettings(page)
  await pickProvider(dialog, 'bot-other')
  await dialog.getByTestId('connect-bot-other-pill').click()
  const modal = page.getByTestId('connect-bot')
  await modal.getByTestId('bot-name').fill('My Bot')
  await modal.getByTestId('bot-key-create').click()
  await expect(modal.getByTestId('bot-name-taken')).toContainText('my-bot is already connected. Open it to manage its key.')
  await expect(modal.getByTestId('bot-key-create')).toBeDisabled()
  await expect(modal.getByTestId('bot-open-existing')).toBeVisible()
  expect(writes.map((w) => `${w.method} ${w.path}`)).toEqual(['PUT /api/connections/my-bot'])   // 열쇠를 내지 않았다
  expect(writes[0].body).toEqual({ kind: 'personal', service: 'other', tenant: 'my-bot', create_only: true })
})

test('another bot named like a non-bot connection gets no key', async ({ page }) => {
  const { writes } = await stubConnect(page, {
    connections: [...CONNECTIONS, { id: 'ci-runner', kind: 'local', service: 'other', can: { delegate: true }, created_at: '2026-10-20T00:00:00Z', revoked_at: null }],
  })
  const dialog = await openSettings(page)
  await pickProvider(dialog, 'bot-other')
  await dialog.getByTestId('connect-bot-other-pill').click()
  const modal = page.getByTestId('connect-bot')
  await modal.getByTestId('bot-name').fill('ci-runner')
  await expect(modal.getByTestId('bot-name-taken')).toHaveText("A connection that isn't a bot uses the name ci-runner. Use another name.")
  await expect(modal.getByTestId('bot-key-create')).toBeDisabled()
  expect(writes).toEqual([])                                              // 그 연결에 열쇠를 내주지 않는다
})

test('an MCP token is entered write-only, kept in secure storage and shown only as set or not set', async ({ page }) => {
  const SYNTH = 'SYNTH-TOKEN-7f3a-DO-NOT-USE'
  const mcp = { provider: null, purpose: 'MCP server auth token', docs_url: null, models: [], shadowed: false, mcp: true, mcp_only: true, masked: null }
  const { writes, state } = await stubConnect(page, {
    keys: { ...KEYS, keys: [...KEYS.keys, { ...mcp, env: 'TRACKER_TOKEN', label: 'MCP · tracker', configured: false, source: null }] },
    onWrite: ({ method, path, body, state: s }) => {
      if (method !== 'PUT' || path !== '/api/settings/api-keys') return null
      const [[name, value]] = Object.entries(body.keys)
      // 서버처럼: 값은 돌려주지 않고 "있다 · 없다" 만 바꾼다
      s.keys.keys = s.keys.keys.map((k) => (k.env === name ? { ...k, configured: Boolean(value), source: value ? 'keyring' : null } : k))
      return { json: { ok: true, changed: [name], keys: s.keys.keys, secure_storage: s.keys.secure_storage } }
    },
  })
  const dialog = await openSettings(page, 'keys')
  const pill = dialog.getByTestId('connect-key-TRACKER_TOKEN-pill')
  await expect(pill).toHaveText('Add key')                                   // 없음(not set)
  await pill.click()
  const modal = page.getByTestId('connect-api-key')
  const input = modal.getByTestId('key-input')
  await expect(input).toHaveAttribute('type', 'password')
  await expect(input).toHaveValue('')                                       // 미리 채우지 않는다
  await expect(modal.getByTestId('key-mcp-note')).toContainText('Only the MCP server gets this token')
  await expect(modal.getByTestId('key-mcp-note')).toContainText("Grok Build, Hermes, Kimi and OpenCode can't use it yet.")
  await expect(modal).not.toContainText('Billed per use')                  // MCP 토큰은 모델 과금이 아니다
  await input.fill('short7c')                                               // 7자 — 출력에서 가릴 수 없는 길이는 보내지 않는다(서버도 거절한다)
  await expect(modal.getByTestId('key-error')).toHaveText('MCP tokens need at least 8 characters')
  await expect(modal.getByTestId('key-save')).toBeDisabled()
  expect(writes.filter((w) => w.method === 'PUT')).toEqual([])
  await input.fill(SYNTH)
  await expect(modal.getByTestId('key-error')).toHaveCount(0)
  await modal.getByTestId('key-save').click()
  const tracker = dialog.getByTestId('connect-key-TRACKER_TOKEN')
  await expect(tracker).toContainText('Stored in Windows Credential Manager')
  expect(writes.find((w) => w.method === 'PUT').body).toEqual({ keys: { TRACKER_TOKEN: SYNTH }, store: 'keyring' })
  await expect(modal.getByTestId('key-input')).toHaveCount(0)
  await noSecretAnywhere(page, SYNTH)
  // 바꾸기를 다시 열어도 직전에 보낸 값을 채우지 않는다.
  await keyMenu(dialog, 'TRACKER_TOKEN')
  await page.getByTestId('key-replace').click()
  await expect(input).toHaveValue('')
  await modal.getByRole('button', { name: 'Cancel' }).click()
  await expect(pill).toHaveCount(0)
  await keyMenu(dialog, 'TRACKER_TOKEN')
  await expect(page.getByTestId('key-disconnect')).toBeVisible()
  await page.getByTestId('key-replace').click()
  await expect(input).toHaveValue('')
  await noSecretAnywhere(page, SYNTH)
  expect(state.keys.keys.find((k) => k.env === 'TRACKER_TOKEN').source).toBe('keyring')
})

test('a disconnect that leaves a .env line says so and shows the key still in that file', async ({ page }) => {
  const REMOVED_COPY_LEFT = 'Disconnected, but a line for this key is still in the .env file. Delete it by hand, or it comes back when Nabla restarts.'
  await stubConnect(page, {
    onWrite: ({ method, path, body, state: s }) => {
      if (method !== 'PUT' || path !== '/api/settings/api-keys') return null
      const [[name]] = Object.entries(body.keys)
      // 서버처럼: 키링 · 서버에서는 끊겼고 `.env` 의 줄이 남았다 — 목록은 그 줄(file)을 말한다
      s.keys.keys = s.keys.keys.map((k) => (k.env === name ? { ...k, configured: true, source: 'file' } : k))
      return { status: 409, json: { detail: REMOVED_COPY_LEFT, code: 'old_copy_left' } }
    },
  })
  const dialog = await openSettings(page, 'keys')
  await keyMenu(dialog, 'ANTHROPIC_API_KEY')
  const modal = page.getByTestId('connect-api-key')
  await page.getByTestId('key-disconnect').click()
  await modal.getByTestId('key-disconnect-confirm').click()
  await expect(modal.getByTestId('key-error')).toHaveText(REMOVED_COPY_LEFT)
  await expect(dialog.getByTestId('connect-key-ANTHROPIC_API_KEY')).toContainText('Plain text in .env')
})


test('a pending account is not connected and committed removal with incomplete cleanup is reported accurately', async ({ page }) => {
  const { CATALOG, ROSTER } = await import('./settingsConnectFixtures.js')
  const { ownerStatus, ONBOARDING_DONE } = await import('./people.js')
  const { join } = await import('node:path')
  const { mkdirSync } = await import('node:fs')
  const output = process.env.NABLA_ACCOUNT_DEDUPE_SCREENSHOTS
  if (output) mkdirSync(output, { recursive: true })
  const pending = { id: 'claude-pending', name: 'Claude Code · Pending', harness_id: 'claude',
    runtime: 'cli', enabled: true, account: { label: 'Pending' } }
  const roster = [...ROSTER, pending]
  const catalog = structuredClone(CATALOG)
  catalog.installed[0].accounts_supported = true
  const { writes } = await stubConnect(page, {
    roster, catalog,
    statuses: { ...STATUSES, [pending.id]: { installed: true, logged_in: true,
      uniqueness_verified: false, email: 'pending@example.test', login_available: true } },
    onWrite: ({ method, path }) => {
      if (method === 'DELETE' && path === '/api/registry/roster/claude-pending') {
        roster.splice(roster.findIndex((a) => a.id === pending.id), 1)
        return { json: { deleted: true, id: pending.id, cleanup_pending: true } }
      }
      return null
    },
  })
  // 이 스펙은 실제 인증 · 승인 서버 없이도 돈다.
  await page.route('**/api/auth/**', (route) => route.fulfill({ json: ownerStatus() }))
  await page.route('**/api/approvals/**', (route) => route.fulfill({ json: { mode: 'none' } }))
  await page.route('**/api/onboarding', (route) => route.fulfill({ json: ONBOARDING_DONE }))
  await page.setViewportSize({ width: 1440, height: 900 })
  const section = await openSettings(page)
  const row = section.getByTestId('connect-account-claude-pending')
  await expect(row.getByTestId('connect-account-claude-pending-meta')).toHaveText('Checking sign-in')
  await expect(row).not.toContainText('Signed in')
  await row.getByRole('button', { name: /More actions for/ }).click()
  const item = page.getByRole('menuitem', { name: 'Remove account' })
  await expect(item).toBeVisible()
  if (output) await page.screenshot({ path: join(output, 'delete-pending-menu.png'), animations: 'disabled' })
  await item.click()
  const confirm = page.getByTestId('ask-box')
  await expect(confirm).toContainText('Your sign-in files stay on this computer.')
  if (output) await page.screenshot({ path: join(output, 'delete-pending-confirm.png'), animations: 'disabled' })
  await confirm.getByRole('button', { name: 'Remove', exact: true }).click()
  await expect(row).toHaveCount(0)
  await expect(page.getByText('Account removed. Some settings could not be cleared.', { exact: true })).toBeVisible()
  expect(writes.filter((w) => w.method === 'DELETE').map((w) => w.path)).toEqual(['/api/registry/roster/claude-pending'])
  if (output) await page.screenshot({ path: join(output, 'delete-cleanup-warning.png'), animations: 'disabled' })
})

for (const { closeEarly, leaveProviders } of [
  { closeEarly: false, leaveProviders: false },
  { closeEarly: true, leaveProviders: false },
  { closeEarly: true, leaveProviders: true },
]) test(`advanced account sign-in shows the duplicate receipt and incomplete cleanup together (card ${closeEarly ? 'closed' : 'open'}, ${leaveProviders ? 'leave providers' : 'stay'})`, async ({ page }) => {
  const { CATALOG, ROSTER } = await import('./settingsConnectFixtures.js')
  const { ownerStatus, ONBOARDING_DONE } = await import('./people.js')
  const { join } = await import('node:path')
  const { mkdirSync } = await import('node:fs')
  const output = process.env.NABLA_ACCOUNT_DEDUPE_SCREENSHOTS
  if (output) mkdirSync(output, { recursive: true })
  const pending = { id: 'claude-pending', name: 'Claude Code · Pending', harness_id: 'claude',
    runtime: 'cli', enabled: true, account: { vendor: 'claude', label: 'Pending' } }
  const roster = [...structuredClone(ROSTER), pending]
  const catalog = structuredClone(CATALOG)
  const claude = catalog.installed.find((r) => r.id === 'claude')
  claude.accounts_supported = true
  claude.agents = [{ id: 'claude', name: 'Claude Code', enabled: true, default: true, account_explicit: false }, pending]
  const { state, writes } = await stubConnect(page, { roster, catalog,
    statuses: { ...STATUSES, [pending.id]: { installed: true, logged_in: false, login_available: true } } })
  const login = await stubLoginTerminal(page, { signIn: { kind: 'page', pages: [['claude.com', '/cai/oauth/authorize']], code: false, paste: true } })
  await page.route('**/api/auth/**', (route) => route.fulfill({ json: ownerStatus() }))
  await page.route('**/api/approvals/**', (route) => route.fulfill({ json: { mode: 'none' } }))
  await page.route('**/api/onboarding', (route) => route.fulfill({ json: ONBOARDING_DONE }))
  await page.setViewportSize({ width: 1440, height: 900 })
  if (closeEarly) await page.clock.install()
  const setup = await openSettings(page)
  await openConnectAdvanced(setup)
  const accounts = setup.getByTestId('accounts-claude')
  await accounts.getByTestId(`account-login-${pending.id}`).click()
  await expect.poll(() => login.sockets, { timeout: 20000 }).toBe(1)
  const card = accounts.getByTestId('sign-in-card')
  login.prompt({ url: 'https://claude.com/cai/oauth/authorize?code=true&state=SYNTH', paste: true })
  await card.getByLabel('Code from the sign-in page').fill('SYNTH-CODE')
  await card.getByTestId('sign-in-paste-send').click()
  await expect.poll(() => login.typed.includes('\r')).toBe(true)
  if (closeEarly) {
    await card.getByTestId('sign-in-cancel').click()
    await expect(card).toHaveCount(0)
    await expect(accounts.getByTestId('accounts-duplicate-claude')).toHaveCount(0)
  }
  // 서버가 새 슬롯을 제거했지만 뒤의 정리를 끝내지 못했다. 화면은 다시 삭제하지 않고 그 결과를 알린다.
  roster.splice(roster.indexOf(pending), 1)
  claude.agents = claude.agents.filter((a) => a.id !== pending.id)
  if (closeEarly) {
    // 목록이 먼저 갱신되어 슬롯이 사라져도 그 ID 의 결과 폴링은 계속되어야 한다.
    await setup.getByTestId('setup-rescan').click()
    await expect(accounts.getByTestId(`account-${pending.id}`)).toHaveCount(0)
    if (leaveProviders) {
      await setup.getByTestId('agent-hub-setup-back').click()
      await expect(setup).toHaveCount(0)
    }
    await page.clock.fastForward(31_000)
  }
  state.statuses[pending.id] = { installed: true, logged_in: false, duplicate_of: { id: 'claude', name: 'Claude Code' },
    duplicate_removed: true, cleanup_pending: true }
  if (!closeEarly) login.exit(0)
  else if (leaveProviders) {
    let received = false
    const record = async (res) => {
      if (res.url().includes(`/roster/${pending.id}/status?fresh=1`) && (await res.json().catch(() => null))?.cleanup_pending) received = true
    }
    page.on('response', record)
    await expect(async () => {
      await page.clock.fastForward(16_000)
      await expect.poll(() => received, { timeout: 2000 }).toBe(true)
    }).toPass({ timeout: 10000 })
    page.off('response', record)
    delete state.statuses[pending.id]
    await page.getByTestId('agent-hub-connect-open').click()
    await openConnectAdvanced(setup)
  } else await page.clock.fastForward(16_000)
  const notice = accounts.getByTestId('accounts-duplicate-claude')
  await expect(notice).toContainText('This account is already connected.')
  const cleanup = notice.getByText('Account removed. Some settings could not be cleared.', { exact: true })
  await expect(cleanup).toBeAttached()
  await expect(cleanup).toBeHidden()
  await notice.getByText('Details', { exact: true }).click()
  await expect(cleanup).toBeVisible()
  await expect(accounts.getByTestId(`account-${pending.id}`)).toHaveCount(0)
  await expect(accounts.getByTestId('account-claude')).toBeVisible()
  expect(writes.filter((w) => w.method === 'DELETE')).toHaveLength(0)
  await notice.scrollIntoViewIfNeeded()
  if (output && closeEarly && !leaveProviders) await page.screenshot({ path: join(output, 'duplicate-cleanup-warning-advanced.png'), animations: 'disabled' })
  await notice.getByRole('button', { name: 'Dismiss' }).click()
  await expect(notice).toHaveCount(0)
})

test('reads that fail together share one line whose Retry reads them all again', async ({ page }) => {
  await stubConnect(page)
  let down = true
  const reads = []
  await page.route((url) => ['/api/agent-catalog', '/api/settings/api-keys', '/api/connections'].includes(url.pathname), (route) => {
    reads.push(new URL(route.request().url()).pathname)
    return down ? route.fulfill({ status: 503, json: { detail: 'Synthetic outage' } }) : route.fallback()
  })
  const setup = await openSettings(page)
  const error = setup.getByTestId('connect-load-error')
  await expect(error).toContainText("Some providers couldn't be loaded")
  for (const id of ['catalog', 'keys', 'bots']) await expect(setup.getByTestId(`connect-${id}-error`)).toHaveCount(0)
  // 읽은 것은 그대로 서고, 더할 자리도 있다
  await expect(setup.getByTestId('connect-pick-sub-claude')).toContainText('Signed in')
  await expect(setup.getByTestId('connect-add')).toBeVisible()
  await expect(setup.getByTestId('connect-pick-key-ANTHROPIC_API_KEY')).toHaveCount(0)
  await error.getByText('Details', { exact: true }).click()
  for (const line of ["Couldn't check the installed tools", "Couldn't read the API keys", "Couldn't read the bot connections"]) await expect(error.getByText(line)).toBeVisible()
  down = false
  reads.length = 0
  await error.getByRole('button', { name: 'Retry' }).click()
  await expect(error).toHaveCount(0)
  await expect(setup.getByTestId('connect-pick-key-ANTHROPIC_API_KEY')).toBeVisible()
  await expect(setup.getByTestId('connect-pick-bot-grok-bot')).toBeVisible()
  expect([...new Set(reads)].sort()).toEqual(['/api/agent-catalog', '/api/connections', '/api/settings/api-keys'])
})

test('a cloud bot says first whether this computer is open to it, and leads to the switch', async ({ page }) => {
  await stubConnect(page, { remote: REMOTE_UNSET, connections: [] })
  const device = { device_id: 'dev_test', host_enabled: false, allow_remote_mcp: true, pc_home: { paired: false }, tunnel_connected: false, relay_online: false }
  let answer = { signed_in: false, account: null, this_device: device }
  await page.route((url) => url.pathname === '/api/connect/status', (route) => (answer ? route.fulfill({ json: answer })
    : route.fulfill({ status: 502, json: { detail: 'Synthetic outage' } })))
  const setup = await openSettings(page)
  const row = setup.getByTestId('connect-this-computer')
  // 다른 것을 보고 돌아오면 다시 읽는다
  const look = async () => { await setup.getByTestId('connect-add').click(); await expect(row).toHaveCount(0); await pickProvider(setup, 'bot-muse') }
  await look()
  await expect(row).toHaveAttribute('data-reach', 'off')
  await expect(row).toContainText('Turn this on first, so your bot can work on this computer.')
  // 연결 단추보다 위에 선다
  const above = await row.evaluate((el) => Boolean(el.compareDocumentPosition(document.querySelector('.provider-steps')) & Node.DOCUMENT_POSITION_FOLLOWING))
  expect(above).toBe(true)
  const on = { ...device, host_enabled: true }
  for (const [next, reach, text] of [
    [on, 'waiting', 'Your bot can only pick a computer that is online.'],
    [{ ...on, tunnel_connected: true, relay_online: true }, 'ready', 'Sign in with the same Google account and leave this computer ticked.'],
    [{ ...on, tunnel_connected: true, relay_online: true, pc_home: { paired: true } }, 'linked', 'Bots that use the same Google account can work here.'],
  ]) {
    answer = { signed_in: true, account: null, this_device: next }
    await look()
    await expect(row).toHaveAttribute('data-reach', reach)
    await expect(row).toContainText(text)
    await expect(row.getByTestId('connect-this-computer-setup')).toHaveCount(reach === 'waiting' ? 1 : 0)
  }
  // 못 읽으면 앞 답을 붙들지 않고 모른다고 한다
  answer = null
  await look()
  await expect(row).toContainText('Status unavailable')
  await row.getByTestId('connect-this-computer-setup').click()
  await expect(page.getByTestId('connect-section')).toBeVisible()
})
