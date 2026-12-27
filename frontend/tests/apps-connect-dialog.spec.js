// 잇기 창(features/marketplace/ConnectAppDialog.jsx, D517) - 에이전트의 앱 창에서 `Connect` 와 앱 이름이 연다. 옛 Apps 탭의 앱 상세와 `+ Add` 고르기 창이 하던 일을
// 에이전트 하나에 대해 한다: 공식 문서 · 확인한 날 · 전송 · 필요한 자격 · 접근 · 로컬 앱의 공식 설치 명령(복사만) · 알아 둘 것, 잇기 전의 경고와 범위 고르기, 거절된 쓰기의 한 줄.
// 창의 `Connect` 는 목록의 쓰기 잠금 하나를 따른다: 다른 줄의 쓰기가 나가 있으면 이름으로 연 창에서도 꺼지고, 보낸 뒤 창을 닫아도 목록이 잠긴 채이며, 늦게 끝난 결과는
// 그것을 보낸 창에만 닿는다(다음 창을 닫지 않고, 실패는 그 앱의 줄에 선다). 다시 연 창은 지금의 기록을 따르고(그새 더해졌으면 정보 창), 쓰기가 끝나며 옮기는 초점은
// 그사이 열린 창의 초점을 빼지 않는다.
// `/api/apps/**` 는 apps-fixtures 의 스텁이 답한다(MK1 의 응답 모양과 오류 문구). 키링 · 실제 앱은 부르지 않는다.
import { test, expect } from '@playwright/test'
import { AGENTS, availableRow, conn, connectedRow, openAgentApps, stubApps, writes } from './apps-fixtures.js'

const dialogOf = (page) => page.getByTestId('connect-app')
async function openConnect(page, app) {
  await page.getByTestId(`agent-app-connect-${app}`).click()
  await expect(dialogOf(page)).toBeVisible()
  return dialogOf(page)
}

test('the dialog shows the docs, type and credentials, and a local app shows its official install command with Copy', async ({ page }) => {
  const state = await stubApps(page)
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'])
  await openAgentApps(page, 'claude')

  // 이름을 눌러도 같은 창이다
  await availableRow(page, 'github').getByTestId('agent-app-open-github').click()
  const dialog = dialogOf(page)
  await expect(dialog.getByRole('heading', { name: 'Connect GitHub' })).toBeVisible()
  await expect(dialog.getByTestId('connect-app-docs').getByRole('link')).toHaveAttribute('href', 'https://github.com/github/github-mcp-server')
  await expect(dialog.getByTestId('connect-app-docs')).toHaveText('github.com')
  await expect(dialog.getByTestId('connect-app-checked')).toHaveText('2026-10-23')
  await expect(dialog.getByTestId('connect-app-type')).toHaveText('Remote server')
  await expect(dialog.getByTestId('connect-app-needs')).toContainText('fine-grained personal access token')
  await expect(dialog.getByTestId('connect-app-access-chips')).toHaveText('Read-only')
  await expect(dialog.getByTestId('connect-app-notes')).toContainText('not OAuth scopes')
  await expect(dialog.getByTestId('connect-app-install')).toHaveCount(0)
  // 로그인이 필요한 앱은 잇고 나서 그 줄에서 로그인한다고 미리 말한다
  await expect(dialog.getByTestId('connect-app-next')).toHaveText("After connecting, sign in from this app's row")
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await expect(dialog).toHaveCount(0)

  await openConnect(page, 'filesystem')
  await expect(dialog.getByTestId('connect-app-type')).toHaveText('Program on this computer')
  await expect(dialog.getByTestId('connect-app-needs')).toHaveText('None')
  const install = dialog.getByTestId('connect-app-install')
  await expect(install).toContainText('Run this in your terminal')
  await expect(dialog.getByTestId('connect-app-install-command')).toHaveText('npx -y @modelcontextprotocol/server-filesystem <dirs>')
  await dialog.getByRole('button', { name: 'Copy command' }).click()
  await expect(dialog.getByRole('button', { name: 'Copied' })).toBeVisible()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe('npx -y @modelcontextprotocol/server-filesystem <dirs>')
  // 설치는 사람이 한다 - 설치 줄의 단추는 복사 하나뿐이고 이 창은 `Connect` 전에는 어떤 쓰기 요청도 보내지 않는다
  await expect(install.getByRole('button')).toHaveCount(1)
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  expect(writes(state)).toEqual([])
})

test('an unavailable app says why and cannot be connected', async ({ page }) => {
  const state = await stubApps(page)
  await openAgentApps(page, 'claude')
  const row = availableRow(page, 'vercel')
  await expect(page.getByTestId('agent-app-connect-vercel')).toBeDisabled()
  await expect(page.getByTestId('agent-app-connect-vercel')).toHaveAttribute('title', /approved MCP clients/)
  // 이름은 여전히 창을 연다 - 이유가 맨 위에 있고 `Connect` 가 꺼져 있다
  await row.getByTestId('agent-app-open-vercel').click()
  const dialog = dialogOf(page)
  await expect(dialog.getByTestId('connect-app-unavailable')).toContainText('Nabla is not approved')
  await expect(dialog.getByTestId('connect-app-confirm')).toBeDisabled()
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  expect(writes(state)).toEqual([])
})

test('an app with scopes starts from its default access and the person can change it', async ({ page }) => {
  const state = await stubApps(page)
  await openAgentApps(page, 'claude')
  const dialog = await openConnect(page, 'linear')
  const access = dialog.getByTestId('connect-app-access')
  await expect(dialog.getByTestId('connect-app-access-count')).toHaveText('1 of 2')
  await expect(access.locator('.chip')).toHaveText(['read'])
  await expect(dialog.getByTestId('connect-app-access-chips')).toHaveCount(0)        // 고르는 앱은 고르기 칸이 접근 칩을 대신한다

  await access.getByRole('button', { name: 'Change' }).click()
  const scopes = dialog.getByTestId('connect-app-scopes')
  await expect(scopes.getByRole('switch')).toHaveCount(2)
  await scopes.getByLabel('write').check()
  await expect(dialog.getByTestId('connect-app-access-count')).toHaveText('2 of 2')
  // 범위를 다 끄면 보낼 수 없다
  await scopes.getByLabel('read', { exact: true }).uncheck()
  await scopes.getByLabel('write').uncheck()
  await expect(access).toContainText('Choose at least one')
  await expect(dialog.getByTestId('connect-app-confirm')).toBeDisabled()
  await scopes.getByLabel('write').check()
  await dialog.getByTestId('connect-app-confirm').click()
  await expect(dialog).toHaveCount(0)
  expect(writes(state).map((c) => c.body)).toEqual([{ app: 'linear', agents: ['claude'], scopes: ['write'] }])
  await expect(connectedRow(page, 'claude', 'linear').getByTestId('installed-state')).toHaveText('Sign-in needed')
})

test('an address-shaped scope shows only its last part', async ({ page }) => {
  await stubApps(page)
  await openAgentApps(page, 'claude')
  const dialog = await openConnect(page, 'google-drive')
  await expect(dialog).toContainText('Developer preview')
  const access = dialog.getByTestId('connect-app-access')
  await expect(access.locator('.chip')).toHaveText(['drive.readonly'])
  await access.getByRole('button', { name: 'Change' }).click()
  await expect(dialog.getByTestId('connect-app-scopes').getByRole('switch')).toHaveCount(2)
  await expect(dialog.getByTestId('connect-app-scopes').getByLabel('drive.file')).toBeVisible()
})

test('a refused connect keeps the dialog open with one line, and the next try works', async ({ page }) => {
  const state = await stubApps(page)
  state.fail('POST', '^/api/apps/connections$', 409, 'Apps changed. Reload and try again')
  await openAgentApps(page, 'claude')
  const dialog = await openConnect(page, 'github')
  await dialog.getByTestId('connect-app-confirm').click()
  await expect(dialog.getByTestId('connect-app-error')).toContainText("Couldn't connect GitHub")
  await expect(dialog.getByTestId('connect-app-error')).toContainText(/apps changed/i)
  await expect(dialog).toBeVisible()
  await expect(dialog.getByTestId('connect-app-confirm')).toBeEnabled()
  await dialog.getByTestId('connect-app-confirm').click()
  await expect(dialog).toHaveCount(0)
  expect(writes(state)).toHaveLength(2)
  await expect(connectedRow(page, 'claude', 'github').getByTestId('installed-state')).toHaveText('Sign-in needed')
})

test('a store that is not available is said in one line, with the server answer folded under it', async ({ page }) => {
  const state = await stubApps(page)
  state.fail('POST', '^/api/apps/connections$', 503, 'Secure storage is not available on this computer')
  await openAgentApps(page, 'claude')
  const dialog = await openConnect(page, 'github')
  await dialog.getByTestId('connect-app-confirm').click()
  const error = dialog.getByTestId('connect-app-error')
  await expect(error.getByText("Couldn't connect GitHub — secure storage is not available on this computer", { exact: true })).toBeVisible()
  await expect(error.getByText('HTTP 503')).toBeHidden()
  await expect(availableRow(page, 'github')).toBeAttached()
})

// claude 에 GitHub 이 켜져 있다 - 그 스위치가 "다른 줄의 쓰기" 를 낸다
const withGithub = () => [{ ...AGENTS[0], connections: [conn('github')] }, AGENTS[1], AGENTS[2], AGENTS[3]].map((a) => structuredClone(a))
// `POST /api/apps/connections` 를 붙든다 - 풀면 `then` 이 답을 정한다(기본은 stubApps 로 넘김). 몇 번째 POST 를 붙들지 `nth` 로 고른다(0 부터)
async function holdConnect(page, { nth = 0, then = (route) => route.fallback() } = {}) {
  let release
  const held = new Promise((resolve) => { release = resolve })
  let seen = -1
  await page.route('**/api/apps/connections', async (route) => {
    if (route.request().method() !== 'POST') return route.fallback()
    seen += 1
    if (seen !== nth) return route.fallback()
    await held
    return then(route)
  })
  return () => release()
}

test('while another change on this agent is saved, an app name still opens its window but Connect waits: no second write goes out until the first ends', async ({ page }) => {
  const state = await stubApps(page, { agents: withGithub() })
  await openAgentApps(page, 'claude')
  let release
  state.holdWrite = new Promise((resolve) => { release = resolve })
  await page.getByTestId('installed-switch-claude-github').click()
  // 줄의 `Connect` 는 잠겼지만 이름은 창을 연다 - 공식 문서를 읽는 데에는 잠금이 없다. 그 창의 `Connect` 는 같은 잠금을 따른다
  await expect(page.getByTestId('agent-app-connect-filesystem')).toBeDisabled()
  await page.getByTestId('agent-app-open-filesystem').click()
  const dialog = dialogOf(page)
  await expect(dialog).toBeVisible()
  const confirm = dialog.getByTestId('connect-app-confirm')
  await expect(confirm).toBeDisabled()
  await expect(confirm).toHaveAttribute('title', 'Wait until the change on this agent is saved')
  expect(writes(state).map((c) => c.method)).toEqual(['PATCH'])
  release()
  await expect(confirm).toBeEnabled()
  await expect(confirm).not.toHaveAttribute('title')
  await confirm.click()
  await expect(dialog).toHaveCount(0)
  expect(writes(state).map((c) => [c.method, c.path])).toEqual([['PATCH', '/api/apps/agents/claude/connections/github'], ['POST', '/api/apps/connections']])
  await expect(connectedRow(page, 'claude', 'filesystem')).toBeVisible()
})

test('Connect is a write of the list: closing its window before it ends keeps the other rows locked, and a late failure lands on that app row', async ({ page }) => {
  const state = await stubApps(page, { agents: withGithub() })
  await openAgentApps(page, 'claude')
  const release = await holdConnect(page, { then: (route) => route.fulfill({ status: 409, json: { detail: 'Apps changed. Reload and try again' } }) })
  const dialog = await openConnect(page, 'filesystem')
  await dialog.getByTestId('connect-app-confirm').click()
  await expect(dialog.getByTestId('connect-app-confirm')).toBeDisabled()
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await expect(dialog).toHaveCount(0)
  // 창은 닫혔지만 그 쓰기는 아직 나가 있다 - 목록이 잠긴 채라 다른 줄의 쓰기가 같은 판으로 겹쳐 나가지 않는다
  await expect(page.getByTestId('installed-switch-claude-github')).toBeDisabled()
  await expect(page.getByTestId('agent-app-connect-linear')).toBeDisabled()
  release()
  // 늦은 실패는 버려지지 않고 그 앱의 줄에 선다(창이 열려 있었다면 창이 말했다)
  await expect(availableRow(page, 'filesystem').getByTestId('agent-app-error')).toContainText("Couldn't connect Filesystem")
  await expect(availableRow(page, 'filesystem').getByTestId('agent-app-error')).toContainText(/apps changed/i)
  await expect(page.getByTestId('installed-switch-claude-github')).toBeEnabled()
  expect(writes(state)).toEqual([])
  // `Try again` 은 같은 잇기를 다시 보내고 그 줄의 오류는 걷힌다
  await availableRow(page, 'filesystem').getByRole('button', { name: 'Try again' }).click()
  await expect(connectedRow(page, 'claude', 'filesystem')).toBeVisible()
  await expect(page.getByTestId('agent-app-error')).toHaveCount(0)
})

test('a Connect that ends after its window was closed leaves the next window alone: it stays open with its access choice and keeps the focus, then connects', async ({ page }) => {
  const state = await stubApps(page)
  await openAgentApps(page, 'claude')
  const release = await holdConnect(page)
  // A(Filesystem) 를 보내고 끝나기 전에 창을 닫는다
  const a = await openConnect(page, 'filesystem')
  await a.getByTestId('connect-app-confirm').click()
  await a.getByRole('button', { name: 'Cancel' }).click()
  await expect(a).toHaveCount(0)
  // B(Linear) 는 이름으로 연다 - 목록이 잠겨 `Connect` 는 꺼져 있지만 접근은 고를 수 있다
  await page.getByTestId('agent-app-open-linear').click()
  const b = dialogOf(page)
  await expect(b).toBeVisible()
  await b.getByTestId('connect-app-access').getByRole('button', { name: 'Change' }).click()
  await b.getByTestId('connect-app-scopes').getByLabel('write').check()
  await expect(b.getByTestId('connect-app-access-count')).toHaveText('2 of 2')
  await expect(b.getByTestId('connect-app-confirm')).toBeDisabled()
  release()
  // A 의 성공은 B 를 닫지 않는다 - B 의 고른 접근도, B 안의 초점도 그대로다
  await expect(connectedRow(page, 'claude', 'filesystem')).toBeVisible()
  await expect(b).toBeVisible()
  await expect(b.getByTestId('connect-app-access-count')).toHaveText('2 of 2')
  await expect(b.getByTestId('connect-app-confirm')).toBeEnabled()
  expect(await page.evaluate(() => !!document.activeElement && !!document.activeElement.closest('[data-testid="connect-app"]'))).toBe(true)
  await b.getByTestId('connect-app-confirm').click()
  await expect(b).toHaveCount(0)
  expect(writes(state).map((c) => c.body)).toEqual([{ app: 'filesystem', agents: ['claude'] }, { app: 'linear', agents: ['claude'], scopes: ['read', 'write'] }])
  await expect(connectedRow(page, 'claude', 'linear').getByTestId('installed-state')).toHaveText('Sign-in needed')
})

test('a Connect whose window was closed early ends on its row without dropping the focus to the page', async ({ page }) => {
  await stubApps(page)
  await openAgentApps(page, 'claude')
  const release = await holdConnect(page)
  const dialog = await openConnect(page, 'filesystem')
  await dialog.getByTestId('connect-app-confirm').click()
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  release()
  await expect(connectedRow(page, 'claude', 'filesystem')).toBeVisible()
  // 누른 `Connect` 는 줄이 바뀌며 사라진다 - 초점은 BODY 로 떨어지지 않고 앱 창이 받는다(AgentApps 의 초점 안전망)
  await expect(page.getByTestId('agent-apps-view')).toBeFocused()
})

test('a Remove that ends while another app window is open leaves the focus in that window, and closing it returns the focus to the name that opened it', async ({ page }) => {
  const state = await stubApps(page, { agents: withGithub() })
  await openAgentApps(page, 'claude')
  let release
  state.holdWrite = new Promise((resolve) => { release = resolve })
  await page.getByTestId('installed-remove-claude-github').click()
  await page.getByTestId('ask-box').getByRole('button', { name: 'Remove', exact: true }).click()
  // Remove 가 나가 있는 동안 Linear 를 이름으로 연다
  await page.getByTestId('agent-app-open-linear').click()
  const dialog = dialogOf(page)
  await expect(dialog).toContainText('Connect Linear')
  release()
  // Remove 가 끝나 GitHub 줄은 `Connect` 로 돌아왔지만 초점은 열린 창 안에 그대로다 - 뒤의 GitHub `Connect` 로 빠지지 않는다
  await expect(availableRow(page, 'github')).toBeVisible()
  await expect(page.getByTestId('agent-app-connect-github')).not.toBeFocused()
  expect(await page.evaluate(() => !!document.activeElement && !!document.activeElement.closest('[data-testid="connect-app"]'))).toBe(true)
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await expect(dialog).toHaveCount(0)
  await expect(page.getByTestId('agent-app-open-linear')).toBeFocused()
})

test('an app reopened while its Connect is out follows the real state: once that Connect ends the window shows the connection and offers no second Connect', async ({ page }) => {
  const state = await stubApps(page)
  await openAgentApps(page, 'claude')
  const release = await holdConnect(page)
  const first = await openConnect(page, 'linear')
  await first.getByTestId('connect-app-confirm').click()
  await first.getByRole('button', { name: 'Cancel' }).click()
  await expect(first).toHaveCount(0)
  // 같은 앱을 이름으로 다시 연다 - 앞의 잇기가 도는 동안은 잇기 창이고 `Connect` 는 잠겨 있다
  await page.getByTestId('agent-app-open-linear').click()
  const again = dialogOf(page)
  await expect(again).toContainText('Connect Linear')
  await expect(again.getByTestId('connect-app-confirm')).toBeDisabled()
  // `Change` 는 누르면 `Hide` 가 된다 - 그 단추에 초점을 둔 채 앞의 잇기를 끝낸다
  await again.getByTestId('connect-app-access').getByRole('button', { name: 'Change' }).click()
  await expect(again.getByTestId('connect-app-access').getByRole('button', { name: 'Hide' })).toBeFocused()
  release()
  // 앞의 잇기가 끝나면 이 창은 지금의 기록을 따른다 - 그 연결의 상태와 `Close` 뿐이고 다시 잇는 단추가 없다
  await expect(again.getByTestId('connect-app-state')).toHaveText('Sign-in needed on Claude Code')
  await expect(again.getByTestId('connect-app-confirm')).toHaveCount(0)
  await expect(again.getByTestId('connect-app-access')).toHaveCount(0)
  // 사라진 `Hide` 에 있던 초점은 창 안의 `Close` 가 받는다
  await expect(again.getByTestId('connect-app-close')).toBeFocused()
  expect(writes(state).filter((c) => c.method === 'POST')).toHaveLength(1)
  await again.getByTestId('connect-app-close').click()
  await expect(again).toHaveCount(0)
  await expect(connectedRow(page, 'claude', 'linear').getByTestId('installed-state')).toHaveText('Sign-in needed')
})

test('an app already on the agent opens with its state and what it needs, with nothing to connect again', async ({ page }) => {
  await stubApps(page, { agents: [{ ...AGENTS[0], connections: [conn('filesystem', { state: 'not_installed' })] }, AGENTS[1], AGENTS[2], AGENTS[3]].map((a) => structuredClone(a)) })
  await openAgentApps(page, 'claude')
  const row = connectedRow(page, 'claude', 'filesystem')
  await expect(row.getByTestId('installed-state')).toHaveText('Not installed')
  await row.getByTestId('agent-app-open-filesystem').click()
  const dialog = dialogOf(page)
  await expect(dialog.getByRole('heading', { name: 'Filesystem' })).toBeVisible()
  await expect(dialog.getByTestId('connect-app-state')).toHaveText('Not installed on Claude Code')
  // 설치하지 않은 로컬 앱을 고칠 길 - 공식 설치 명령이 같은 창에 있다
  await expect(dialog.getByTestId('connect-app-install-command')).toHaveText('npx -y @modelcontextprotocol/server-filesystem <dirs>')
  await expect(dialog.getByTestId('connect-app-confirm')).toHaveCount(0)
  await expect(dialog.getByTestId('connect-app-access')).toHaveCount(0)
  await dialog.getByTestId('connect-app-close').click()
  await expect(dialog).toHaveCount(0)
})
