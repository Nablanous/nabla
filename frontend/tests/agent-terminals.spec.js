// 에이전트(연결 열쇠)가 연 터미널이 사람 화면에 **실시간으로** 뜬다(D491) - 새로 고침 없이 사이드바 `Terminals` 에 줄이 늘고, 줄을 누르면 그 터미널의 창이 열려 에이전트가 HTTP 로 친 글이 보이고
// 사람이 같은 창에서 이어 친 글을 에이전트가 화면 읽기로 본다. 창을 닫아도 터미널은 살고, `End terminal` 만 프로세스를 끝낸다.
//
// 격리 mock 서버(`NABLA_MOCK_E2E=1`)에서만 돈다: 진짜 셸(Windows 는 PowerShell)이 이 서버 프로세스의 자식으로 뜬다 - 해로운 일은 하지 않고(`echo` 한 줄) 스펙이 끝나면 닫는다. 모델 호출은 없다.
// 상주 서버(:8000)에서는 돌지 않는다(사용자의 연결 · 터미널이 섞인다). 에이전트는 열쇠 머리만 든 별도 컨텍스트 - 쿠키 없이 열쇠로만 서버를 부른다.
import { test, expect, request } from '@playwright/test'

const MOCK = process.env.NABLA_MOCK_E2E === '1'
const KEY_HEADER = 'X-Nabla-Connection-Key'

test.skip(!MOCK, 'needs an isolated mock instance (NABLA_MOCK_E2E=1) — it opens real shells')
test.describe.configure({ mode: 'serial' })

const stamp = () => `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`
const section = (page) => page.getByTestId('agent-terminals')
const rows = (page) => page.getByTestId('agent-terminal-row')
const viewer = (page) => page.getByTestId('agent-terminal-viewer')
const trigger = (page) => page.getByRole('button', { name: 'Terminals', exact: true })

async function openTerminals(page) {
  await trigger(page).click({ timeout: 15_000 })
  await expect(section(page)).toBeVisible()
}

let state = null

test.beforeEach(async ({ page }) => {
  const admin = page.context().request
  const id = `at-${stamp()}`
  expect((await admin.put(`/api/connections/${id}`, { data: { kind: 'local', service: 'claude', can: { delegate: false, terminal: true }, allow: {} } })).ok()).toBeTruthy()
  const issued = await admin.post(`/api/connections/${id}/key`)
  expect(issued.ok()).toBeTruthy()
  const agent = await request.newContext({ baseURL: process.env.NABLA_BASE_URL, extraHTTPHeaders: { [KEY_HEADER]: (await issued.json()).key } })
  state = { id, admin, agent, opened: [] }
})

test.afterEach(async () => {
  if (!state) return
  for (const sid of state.opened) await state.admin.delete(`/api/terminals/${sid}`).catch(() => {})       // 사람의 권한으로 남은 터미널을 거둔다
  await state.agent.dispose()
  await state.admin.post(`/api/connections/${state.id}/revoke`).catch(() => {})
  state = null
})

async function agentOpens(label) {
  const res = await state.agent.post('/api/terminals', { data: { connection: state.id, shell: true, label } })
  expect(res.ok(), await res.text()).toBeTruthy()
  const info = await res.json()
  state.opened.push(info.id)
  return info
}

const agentTypes = (sid, data) => state.agent.post(`/api/terminals/${sid}/input`, { params: { connection: state.id }, data })
const agentScreen = async (sid) => {
  const res = await state.agent.get(`/api/terminals/${sid}`, { params: { connection: state.id, screen: 'true' } })
  return res.ok() ? ((await res.json()).lines || []).join('\n') : ''
}

test('a terminal an agent opens appears in the sidebar without a reload, and disappears when the agent closes it', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByTestId('sidebar-logo')).toBeVisible()
  await expect(trigger(page)).toHaveCount(0)                                           // 열린 것이 없으면 아무것도 그리지 않는다

  const first = await agentOpens('Agent shell')
  await expect(trigger(page)).toBeVisible({ timeout: 15_000 })                         // 새로 고침 없이 - 폴링이 읽는다
  await expect(trigger(page).getByTestId('tab-badge')).toHaveText('1')
  await openTerminals(page)
  await expect(rows(page)).toHaveCount(1)
  const row = rows(page).first()
  await expect(row).toHaveAttribute('data-terminal-id', first.id)
  await expect(row).toHaveAttribute('data-opened-by', state.id)
  await expect(row).toContainText('Agent shell')
  await expect(row).toContainText(state.id)
  await expect(page.getByTestId('agent-terminals-count')).toHaveText('1')

  const second = await agentOpens('Second shell')
  await expect(rows(page)).toHaveCount(2, { timeout: 15_000 })
  await expect(page.getByTestId('agent-terminals-count')).toHaveText('2')

  // 사람이 연 터미널은 이 목록에 없다 - 에이전트의 것만 모은다
  const mine = await (await state.admin.post('/api/terminals', { data: { shell: true, label: 'Person shell' } })).json()
  state.opened.push(mine.id)
  await page.waitForTimeout(3500)                                                      // 폴링이 한 바퀴 돌 시간
  await expect(rows(page)).toHaveCount(2)
  await expect(section(page)).not.toContainText('Person shell')

  // 에이전트가 닫으면 줄이 사라지고, 다 닫히면 구역이 사라진다
  expect((await state.agent.delete(`/api/terminals/${first.id}`, { params: { connection: state.id } })).ok()).toBeTruthy()
  await expect(rows(page)).toHaveCount(1, { timeout: 15_000 })
  expect((await state.agent.delete(`/api/terminals/${second.id}`, { params: { connection: state.id } })).ok()).toBeTruthy()
  await expect(section(page)).toHaveCount(0, { timeout: 15_000 })
  await expect(trigger(page)).toHaveCount(0)
})

test('the window shows what the agent types over HTTP, takes what the person types, and closing it leaves the terminal running', async ({ page }) => {
  const info = await agentOpens('Live shell')
  await page.goto('/')
  await openTerminals(page)
  await rows(page).first().click({ timeout: 15_000 })
  await expect(viewer(page)).toBeVisible()
  await expect(viewer(page).getByTestId('agent-terminal-opened-by')).toHaveText(`opened by ${state.id}`)
  await expect(viewer(page).getByTestId('agent-terminal-state')).toHaveText('Running', { timeout: 20_000 })
  const xterm = viewer(page).locator('.xterm-rows')

  // 에이전트가 HTTP 로 친다 -> 사람의 창에 실시간으로 흐른다
  const typed = await agentTypes(info.id, { text: 'echo agent-typed-marker', keys: ['enter'] })
  expect(typed.ok(), await typed.text()).toBeTruthy()
  await expect(xterm).toContainText('agent-typed-marker', { timeout: 20_000 })

  // 사람이 같은 창에서 이어 친다 -> 에이전트의 화면 읽기에 보인다
  await viewer(page).locator('.xterm').click()
  await page.keyboard.type('echo person-typed-marker')
  await page.keyboard.press('Enter')
  await expect(xterm).toContainText('person-typed-marker', { timeout: 20_000 })
  await expect.poll(() => agentScreen(info.id), { timeout: 20_000 }).toContain('person-typed-marker')

  // 창을 닫아도 터미널은 산다 - 사이드바 줄도 그대로다
  await viewer(page).getByRole('button', { name: 'Close window' }).click()
  await expect(viewer(page)).toHaveCount(0)
  await openTerminals(page)
  await expect(rows(page)).toHaveCount(1)
  expect((await agentTypes(info.id, { keys: ['enter'] })).ok()).toBeTruthy()           // 에이전트는 계속 칠 수 있다
})

test('End terminal stops the process and the agent\'s next call finds nothing', async ({ page }) => {
  const info = await agentOpens('To end')
  const other = await agentOpens('To keep')
  await page.goto('/')
  await openTerminals(page)
  await rows(page).first().click({ timeout: 15_000 })
  await expect(viewer(page)).toBeVisible()
  await expect(viewer(page).getByTestId('agent-terminal-tab')).toHaveCount(2, { timeout: 15_000 })
  await viewer(page).locator(`[data-testid="agent-terminal-tab"][data-terminal-id="${info.id}"]`).click()
  await expect(viewer(page).getByTestId('agent-terminal-tab').filter({ hasText: 'To end' })).toHaveAttribute('aria-selected', 'true')

  await viewer(page).getByTestId('agent-terminal-end').click()
  await expect(viewer(page).getByTestId('agent-terminal-tab')).toHaveCount(1, { timeout: 15_000 })
  await expect(viewer(page).getByTestId('agent-terminal-tab').first()).toHaveAttribute('data-terminal-id', other.id)     // 다음 터미널로 옮겨 간다
  const gone = await state.agent.get(`/api/terminals/${info.id}`, { params: { connection: state.id } })
  expect(gone.status()).toBe(404)                                                       // 에이전트의 다음 호출은 '없다' 를 만난다
  const kept = await state.agent.get(`/api/terminals/${other.id}`, { params: { connection: state.id } })
  expect(kept.ok()).toBeTruthy()

  await viewer(page).getByTestId('agent-terminal-end').click()                         // 마지막 것을 끝내면 안내만 남는다
  await expect(viewer(page).getByTestId('agent-terminal-empty')).toBeVisible({ timeout: 15_000 })
  await viewer(page).getByRole('button', { name: 'Close', exact: true }).first().click()
  await expect(section(page)).toHaveCount(0, { timeout: 15_000 })
})

test('turning the scope off closes the agent\'s door but leaves its terminal in the sidebar for the person to close', async ({ page }) => {
  const info = await agentOpens('Orphan check')
  await page.goto('/')
  await openTerminals(page)
  await expect(rows(page)).toHaveCount(1, { timeout: 15_000 })
  const doc = await (await state.admin.get(`/api/connections/${state.id}`)).json()
  expect((await state.admin.put(`/api/connections/${state.id}`, { data: { ...doc, can: { ...doc.can, terminal: false } } })).ok()).toBeTruthy()
  expect((await state.agent.get('/api/terminals', { params: { connection: state.id } })).status()).toBe(403)
  expect((await agentTypes(info.id, { keys: ['enter'] })).status()).toBe(403)
  await page.waitForTimeout(3500)
  await expect(rows(page)).toHaveCount(1)                                              // 사람은 여전히 본다 - 껐다고 숨기지 않는다
  await rows(page).first().click()
  await viewer(page).getByTestId('agent-terminal-end').click()
  await expect(trigger(page)).toHaveCount(0, { timeout: 15_000 })
})
