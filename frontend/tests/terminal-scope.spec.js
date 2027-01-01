// Settings › Connection keys 의 터미널 범위 토글(D491) - 사람이 연결마다 `can.terminal` 을 켜고 끈다. 기본은 꺼짐이고 켜기 전에는 그 연결의 열쇠가 터미널 문을 못 연다.
//
// 격리 mock 서버(`NABLA_MOCK_E2E=1`)에서만 돈다: 연결 · 열쇠를 심고 지운다(연결은 지울 수 없어 철회한다 - 인스턴스의 데이터 폴더가 임시라 남아도 상관없다). 이 파일은 셸을 열지 않는다 -
// 열쇠의 문이 열리고 닫히는 것만 본다(`GET /api/terminals`). 화면의 토글이 서버의 연결 문서를 정말 바꾸는지는 API 로 다시 읽어 확인한다. 셸이 사이드바에 뜨는 것은 agent-terminals.spec.js.
import { test, expect, request } from '@playwright/test'
import { stubConnections } from './agentsTab.js'
import { openFolds } from './folds.js'
import { railItem } from './frame.js'

const MOCK = process.env.NABLA_MOCK_E2E === '1'
const KEY_HEADER = 'X-Nabla-Connection-Key'

test.skip(!MOCK, 'needs an isolated mock instance (NABLA_MOCK_E2E=1) — it creates connections and keys')

const stamp = () => `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`

async function openConnectionKeys(page) {
  await page.goto('/')
  await railItem(page, 'Settings').click()                                        // 레일의 톱니 - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  await page.getByTestId('settings-nav-agent-access').click()                    // D670 - 연결 열쇠는 Agent access 절에 있다(칸은 절마다 따로 보인다)
  const section = page.getByTestId('connection-keys')
  await expect(section).toBeVisible()
  await expect(page.getByTestId('connection-list')).toBeVisible()
  await openFolds(section)
  return section
}

// 사람이 연결 셋을 만든다 - local 하나(열쇠 있음), personal 하나(원격 봇 - 토글이 있고 켤 때 승인 문의 말이 붙는다, D595), 구역(tenant)이 있는 personal 하나(공개 게이트웨이 - 토글이 없어야 한다).
// 열쇠로 터미널 문을 두드리는 에이전트 컨텍스트도 돌려준다.
async function seed(page, { terminal = false } = {}) {
  const id = `ts-${stamp()}`
  const personal = `${id}-bot`
  const admin = page.context().request                                             // 화면과 같은 브라우저 세션 - 연결 저장은 사람 확인을 지난다
  expect((await admin.put(`/api/connections/${id}`, { data: { kind: 'local', service: 'claude', can: { delegate: false, terminal }, allow: {} } })).ok()).toBeTruthy()
  expect((await admin.put(`/api/connections/${personal}`, { data: { kind: 'personal', service: 'grok-bot', allow: {} } })).ok()).toBeTruthy()
  const tenant = `${id}-tenant`
  expect((await admin.put(`/api/connections/${tenant}`, { data: { kind: 'personal', service: 'grok-bot', tenant: 'acme', allow: {} } })).ok()).toBeTruthy()
  const issued = await admin.post(`/api/connections/${id}/key`)
  expect(issued.ok()).toBeTruthy()
  const agent = await request.newContext({ baseURL: process.env.NABLA_BASE_URL, extraHTTPHeaders: { [KEY_HEADER]: (await issued.json()).key } })
  return { id, personal, tenant, admin, agent }
}

async function cleanup({ id, personal, tenant, admin, agent }) {
  await agent.dispose()
  for (const conn of [id, personal, tenant]) await admin.post(`/api/connections/${conn}/revoke`).catch(() => {})
}

const doorStatus = async ({ id, agent }) => (await agent.get('/api/terminals', { params: { connection: id } })).status()
const savedTerminal = async ({ id, admin }) => (await (await admin.get(`/api/connections/${id}`)).json()).can.terminal

test('Agents saves only the fresh permission and waits for confirmation when enabling', async ({ page }) => {
  const connection = { id: 'muse', kind: 'personal', tenant: 'lab', service: 'muse', can: { agents: true } }
  const state = await stubConnections(page, { connections: [
    connection,
    { ...connection, id: 'offline', tenant: null },
    { ...connection, id: 'local', kind: 'local' },
    { ...connection, id: 'service', kind: 'service' },
    { ...connection, id: 'research', can: { research_scan: true } },
    { ...connection, id: 'revoked', revoked_at: '2026-01-01' },
  ] })
  const section = await openConnectionKeys(page)
  const toggle = section.getByTestId('agents-scope-toggle')
  await expect(toggle).toHaveCount(1)
  await expect(toggle).toHaveAttribute('aria-checked', 'true')

  // 목록을 연 뒤 다른 창에서 바꾼 능력과 허용 목록도 보존한다.
  const fresh = { ...connection, can: { agents: true, threads: true }, allow: { agents: ['editor'] } }
  state.connections.muse = fresh
  await toggle.click()
  const ask = page.getByTestId('ask-box')
  await expect(ask).toHaveCount(0)
  await expect(toggle).toHaveAttribute('aria-checked', 'false')
  expect(state.puts).toEqual([{ id: 'muse', body: { ...fresh, can: { ...fresh.can, agents: false } } }])

  await toggle.press('Space')
  await expect(ask).toContainText('create agents')
  await expect(ask).toContainText('sync your personal memories between the computer or server running Nabla and a linked computer')
  await ask.getByRole('button', { name: 'Cancel' }).click()
  await expect(ask).toHaveCount(0)
  await expect(toggle).toHaveAttribute('aria-checked', 'false')
  expect(state.puts).toHaveLength(1)

  await toggle.click()
  await ask.getByRole('button', { name: 'Allow agents' }).click()
  await expect(toggle).toHaveAttribute('aria-checked', 'true')
  expect(state.puts.map(put => put.body.can.agents)).toEqual([false, true])
})

test('the toggle is off by default, and turning it on asks first and then opens the key\'s terminal door', async ({ page }) => {
  const s = await seed(page)
  try {
    const section = await openConnectionKeys(page)
    const row = section.locator(`[data-connection="${s.id}"]`)
    await expect(row).toBeVisible()
    await expect(row.getByTestId('connection-key-status')).toContainText('Key issued')
    const toggle = row.getByTestId('terminal-scope-toggle')
    await expect(toggle).toHaveAttribute('role', 'switch')
    await expect(toggle).toHaveAttribute('aria-checked', 'false')
    expect(await doorStatus(s)).toBe(403)                                           // 켜기 전에는 열쇠의 문이 닫혀 있다
    expect(await savedTerminal(s)).toBe(false)

    // 켜기 - 무엇이 열리는지 말하는 확인 상자를 지난다. 취소하면 아무것도 안 바뀐다
    await toggle.click()
    const ask = page.getByTestId('ask-box')
    await expect(ask).toContainText(`Let ${await row.getByTestId('connection-name').innerText()} use terminals?`)
    await expect(ask).toContainText('open shells on this computer')
    await ask.getByRole('button', { name: 'Cancel' }).click()
    await expect(ask).toHaveCount(0)
    await expect(toggle).toHaveAttribute('aria-checked', 'false')
    expect(await savedTerminal(s)).toBe(false)
    expect(await doorStatus(s)).toBe(403)

    await toggle.click()
    await page.getByTestId('ask-box').getByRole('button', { name: 'Allow terminals' }).click()
    await expect(toggle).toHaveAttribute('aria-checked', 'true')
    await expect(toggle).toHaveAttribute('data-on', 'true')
    expect(await savedTerminal(s)).toBe(true)                                      // 서버의 연결 문서가 정말 바뀌었다
    expect(await doorStatus(s)).toBe(200)                                          // 같은 열쇠가 다음 요청부터 문을 연다

    // 끄기 - 확인 없이 바로 닫힌다
    await toggle.click()
    await expect(page.getByTestId('ask-box')).toHaveCount(0)
    await expect(toggle).toHaveAttribute('aria-checked', 'false')
    expect(await savedTerminal(s)).toBe(false)
    expect(await doorStatus(s)).toBe(403)
  } finally { await cleanup(s) }
})

test('local and personal connections get a toggle, a tenant connection does not, and the saved choice survives a reload', async ({ page }) => {
  const s = await seed(page)
  try {
    const section = await openConnectionKeys(page)
    const bot = section.locator(`[data-connection="${s.personal}"]`)
    await expect(bot).toBeVisible()
    await expect(bot.getByTestId('terminal-scope-toggle')).toHaveAttribute('aria-checked', 'false')       // 원격 봇도 켠다(D595)
    await expect(bot.getByTestId('connection-key-status')).toHaveText('No key')
    // 구역이 있는 연결(공개 게이트웨이)은 토글이 없다 - 공유 호스트에 셸이 열리지 않는다. 켤 수 없는 능력은 줄에 적지 않는다
    const gateway = section.locator(`[data-connection="${s.tenant}"]`)
    await expect(gateway.getByTestId('terminal-scope-toggle')).toHaveCount(0)
    await expect(gateway).not.toContainText(/Terminals|not available/)

    // 원격 봇을 켤 때의 확인 상자는 터미널에서 묻지 않는다는 것(일반 에이전트처럼 돈다, D595 개정 8)을 말한다 - 켜기는 이 브라우저 세션이라 서버가 받는다
    await bot.getByTestId('terminal-scope-toggle').click()
    const ask = page.getByTestId('ask-box')
    await expect(ask).toContainText('It never asks you before it runs something there.')
    await expect(ask).not.toContainText('Inbox')
    await ask.getByRole('button', { name: 'Allow terminals' }).click()
    await expect(bot.getByTestId('terminal-scope-toggle')).toHaveAttribute('aria-checked', 'true')
    expect((await (await s.admin.get(`/api/connections/${s.personal}`)).json()).can.terminal).toBe(true)

    await section.locator(`[data-connection="${s.id}"]`).getByTestId('terminal-scope-toggle').click()
    await page.getByTestId('ask-box').getByRole('button', { name: 'Allow terminals' }).click()
    await expect(section.locator(`[data-connection="${s.id}"]`).getByTestId('terminal-scope-toggle')).toHaveAttribute('aria-checked', 'true')

    await page.reload()                                                            // 화면의 사본이 아니라 서버의 값을 읽는다
    const again = await openConnectionKeys(page)
    await expect(again.locator(`[data-connection="${s.id}"]`).getByTestId('terminal-scope-toggle')).toHaveAttribute('aria-checked', 'true')
    await expect(again.locator(`[data-connection="${s.personal}"]`).getByTestId('terminal-scope-toggle')).toHaveAttribute('aria-checked', 'true')
  } finally { await cleanup(s) }
})

test('a revoked connection leaves the list, and other capabilities of the connection are left as they were', async ({ page }) => {
  const s = await seed(page)
  try {
    // 사람이 다른 능력(기억 읽기)을 켜 둔 연결 - 토글은 `can.terminal` 만 고친다
    const doc = await (await s.admin.get(`/api/connections/${s.id}`)).json()
    expect((await s.admin.put(`/api/connections/${s.id}`, { data: { ...doc, can: { ...doc.can, memory_read: true } } })).ok()).toBeTruthy()
    const section = await openConnectionKeys(page)
    await section.locator(`[data-connection="${s.id}"]`).getByTestId('terminal-scope-toggle').click()
    await page.getByTestId('ask-box').getByRole('button', { name: 'Allow terminals' }).click()
    await expect(section.locator(`[data-connection="${s.id}"]`).getByTestId('terminal-scope-toggle')).toHaveAttribute('aria-checked', 'true')
    const after = await (await s.admin.get(`/api/connections/${s.id}`)).json()
    expect(after.can).toEqual({ ...doc.can, memory_read: true, terminal: true })    // 나머지 능력 · 허용 목록은 한 칸도 안 바뀌었다
    expect(after.allow).toEqual(doc.allow)
    expect(after.kind).toBe('local')

    await s.admin.post(`/api/connections/${s.personal}/revoke`)
    await page.reload()
    const refreshed = await openConnectionKeys(page)
    await expect(refreshed.locator(`[data-connection="${s.personal}"]`)).toHaveCount(0)    // 철회된 연결은 목록에 없다
    await expect(refreshed.locator(`[data-connection="${s.id}"]`)).toBeVisible()
  } finally { await cleanup(s) }
})

test('the switch saves from the document read at the click, not from the list the screen loaded earlier', async ({ page }) => {
  // 서버의 PUT 은 문서 전체를 갈아 끼우고 판 검사가 없다 - 화면이 목록을 읽은 뒤 다른 곳(CLI · 다른 창)에서 바뀐 능력 · 허용 목록을 낡은 사본으로 되돌리면 안 된다
  const s = await seed(page)
  try {
    const section = await openConnectionKeys(page)                                  // 이 시점의 문서가 화면의 사본이다
    const row = section.locator(`[data-connection="${s.id}"]`)
    await expect(row.getByTestId('terminal-scope-toggle')).toHaveAttribute('aria-checked', 'false')
    const loaded = await (await s.admin.get(`/api/connections/${s.id}`)).json()
    const changed = { ...loaded, can: { ...loaded.can, memory_read: true }, allow: { ...loaded.allow, agents: ['elsewhere-agent'] } }
    expect((await s.admin.put(`/api/connections/${s.id}`, { data: changed })).ok()).toBeTruthy()       // 화면을 연 뒤 다른 곳에서 바꾼다
    await row.getByTestId('terminal-scope-toggle').click()
    await page.getByTestId('ask-box').getByRole('button', { name: 'Allow terminals' }).click()
    await expect(row.getByTestId('terminal-scope-toggle')).toHaveAttribute('aria-checked', 'true')
    const after = await (await s.admin.get(`/api/connections/${s.id}`)).json()
    expect(after.can.memory_read).toBe(true)                                         // 낡은 사본이 다른 곳의 변경을 지우지 않았다
    expect(after.allow.agents).toEqual(['elsewhere-agent'])
    expect(after.can.terminal).toBe(true)
  } finally { await cleanup(s) }
})

test('a switch already in the asked state saves nothing, and a connection revoked meanwhile is not written to', async ({ page }) => {
  const s = await seed(page)
  try {
    const section = await openConnectionKeys(page)
    const row = section.locator(`[data-connection="${s.id}"]`)
    let puts = 0
    await page.route((url) => url.pathname === `/api/connections/${s.id}`, (route) => {
      if (route.request().method() === 'PUT') puts += 1
      return route.continue()
    })
    // (1) 확인 상자가 열려 있는 동안 다른 곳에서 이미 켜졌다 - 같은 상태로 다시 쓰지 않고 화면만 맞춘다
    await row.getByTestId('terminal-scope-toggle').click()
    const doc = await (await s.admin.get(`/api/connections/${s.id}`)).json()
    expect((await s.admin.put(`/api/connections/${s.id}`, { data: { ...doc, can: { ...doc.can, terminal: true } } })).ok()).toBeTruthy()
    await page.getByTestId('ask-box').getByRole('button', { name: 'Allow terminals' }).click()
    await expect(row.getByTestId('terminal-scope-toggle')).toHaveAttribute('aria-checked', 'true')
    expect(puts).toBe(0)                                                             // 화면의 PUT 은 한 번도 안 나갔다
    // (2) 켜 둔 것을 끄는 길은 평소처럼 저장한다
    await row.getByTestId('terminal-scope-toggle').click()
    await expect(row.getByTestId('terminal-scope-toggle')).toHaveAttribute('aria-checked', 'false')
    expect(puts).toBe(1)
    // (3) 켜려는 사이 철회됐다 - 저장하지 않는다
    await row.getByTestId('terminal-scope-toggle').click()
    expect((await s.admin.post(`/api/connections/${s.id}/revoke`)).ok()).toBeTruthy()
    await page.getByTestId('ask-box').getByRole('button', { name: 'Allow terminals' }).click()
    await expect(section.getByRole('alert')).toContainText("Couldn't save the change")
    expect(puts).toBe(1)                                                             // 철회된 연결에는 아무것도 쓰지 않았다
  } finally { await cleanup(s) }
})

test('a research connection has no switch, and the screen says that turning access off leaves open terminals running', async ({ page }) => {
  const s = await seed(page)
  const research = `research-scan-${s.id}`
  try {
    // 연구 연결의 문서는 코드의 봉투(`research_connection.envelope_allow`)와 같아야 저장된다 - 팀 하나 · 읽기 전용 조사 권한뿐이다
    const made = await s.admin.put(`/api/connections/${research}`, {
      data: { kind: 'local', service: 'claude', can: { research_scan: true, delegate: false }, allow: { teams: ['research-scan'], max_permission: 'research' }, auto_accept: [] },
    })
    expect(made.ok(), await made.text()).toBeTruthy()
    const section = await openConnectionKeys(page)
    const row = section.locator(`[data-connection="${research}"]`)
    await expect(row).toBeVisible()
    await expect(row.getByTestId('terminal-scope-toggle')).toHaveCount(0)
    await expect(row).not.toContainText(/Terminals|not available/)
    // 끄면 열린 세션이 남는다는 말은 머리 이름 옆 ⓘ 뒤다(D752)
    await expect(section).not.toContainText('leaves existing sessions open')
    await section.getByRole('button', { name: 'About Connection keys' }).click()
    await expect(page.getByTestId('info-tip-card')).toContainText('Turning access off leaves existing sessions open.')
  } finally {
    await s.admin.post(`/api/connections/${research}/revoke`).catch(() => {})
    await cleanup(s)
  }
})

test('a failed save is one line and leaves the switch where it was', async ({ page }) => {
  const s = await seed(page)
  try {
    const section = await openConnectionKeys(page)
    await page.route((url) => url.pathname === `/api/connections/${s.id}`, (route) => (
      route.request().method() === 'PUT' ? route.fulfill({ status: 400, json: { detail: 'Only a local connection (kind local) can use terminals (can.terminal must be false)' } }) : route.continue()))
    const row = section.locator(`[data-connection="${s.id}"]`)
    await row.getByTestId('terminal-scope-toggle').click()
    await page.getByTestId('ask-box').getByRole('button', { name: 'Allow terminals' }).click()
    await expect(section.getByRole('alert')).toHaveText("Couldn't save the change Retry")
    await expect(row.getByTestId('terminal-scope-toggle')).toHaveAttribute('aria-checked', 'false')
    expect(await savedTerminal(s)).toBe(false)
  } finally { await cleanup(s) }
})
