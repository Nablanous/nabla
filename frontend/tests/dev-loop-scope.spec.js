// dev loop(D629) - Settings › Connection keys 의 `Projects` 스위치가 연결의 `can.dev_loop` 를 켜고, 켜기 전에는 연결 열쇠가 프로젝트 라우트에 닿지 못하고 켠 뒤에는 닿는가.
//
// 격리 mock 서버(`NABLA_MOCK_E2E=1` + `NABLA_ROOT`)에서 진짜 흐름을 돈다: 사람(이 브라우저 세션)이 personal 연결을 만들고 열쇠를 내면, 봇은 그 열쇠만 들고 연결 범위
// 라우트(`/api/connections/<id>/projects` - MCP 도구 `project_list` 가 다리로 부르는 바로 그 라우트)를 부른다. 스위치는 기본 꺼짐이고 켤 때 물음 상자를 지난다(Chats 스위치와 같은 길).
// 켜기가 브라우저 세션만 받는 것(토큰 · 열쇠는 403)과 도구 넷의 동작은 pytest(`tests/surface/test_dev_loop_api.py`)가 잰다.
import { test, expect, request } from '@playwright/test'
import { readToken } from './auth.js'
import { openFolds } from './folds.js'
import { railItem } from './frame.js'

test.use({ storageState: { cookies: [], origins: [] }, viewport: { width: 1440, height: 900 } })

const MOCK = process.env.NABLA_MOCK_E2E === '1'
const KEY_HEADER = 'X-Nabla-Connection-Key'

test.skip(!MOCK || !process.env.NABLA_ROOT, 'Needs an isolated mock instance (NABLA_MOCK_E2E=1 and its NABLA_ROOT) - it creates a connection and a key')

const stamp = () => `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`

test('the Projects switch is off, asks before it turns on, and opens the connection\'s project routes to its key', async ({ page }) => {
  const conn = `dl-${stamp()}-bot`
  expect((await page.request.post('/api/auth/login', { data: { token: readToken() } })).ok()).toBeTruthy()
  const admin = page.request
  const saved = await admin.put(`/api/connections/${conn}`, { data: {
    kind: 'personal', service: 'grok-bot', can: {}, allow: { agents: [], workspace_roots: [], max_permission: 'plan' } } })
  expect(saved.ok(), await saved.text()).toBeTruthy()
  expect((await saved.json()).can.dev_loop).toBe(false)                         // 새 연결은 꺼져 있다
  const issued = await admin.post(`/api/connections/${conn}/key`)
  expect(issued.ok()).toBeTruthy()
  const bot = await request.newContext({ baseURL: process.env.NABLA_BASE_URL, extraHTTPHeaders: { [KEY_HEADER]: (await issued.json()).key } })
  try {
    const before = await bot.get(`/api/connections/${conn}/projects`)
    expect(before.status()).toBe(403)                                             // 열쇠 문이 닫혀 있다

    await page.goto('/')
    await railItem(page, 'Settings').click()
    await page.getByTestId('settings-nav-agent-access').click()
    const row = page.getByTestId('connection-keys').locator(`[data-connection="${conn}"]`)
    await expect(row).toBeVisible({ timeout: 15000 })
    await openFolds(row)
    const toggle = row.getByTestId('dev-loop-scope-toggle')
    await expect(toggle).toHaveAttribute('aria-checked', 'false')
    await toggle.click()
    const ask = page.getByTestId('ask-box')
    await expect(ask).toContainText(`Let ${await row.getByTestId('connection-name').innerText()} work on your projects?`)
    await expect(ask).toContainText('setup commands')
    await ask.getByRole('button', { name: 'Allow projects' }).click()
    await expect(toggle).toHaveAttribute('aria-checked', 'true')
    expect((await (await admin.get(`/api/connections/${conn}`)).json()).can.dev_loop).toBe(true)

    const after = await bot.get(`/api/connections/${conn}/projects`)
    expect(after.status()).toBe(200)                                              // 켠 다음 요청부터 열린다
    const body = await after.json()
    expect(Array.isArray(body.projects)).toBe(true)

    await toggle.click()                                                          // 끄기는 묻지 않는다
    await expect(toggle).toHaveAttribute('aria-checked', 'false')
    expect((await bot.get(`/api/connections/${conn}/projects`)).status()).toBe(403)
  } finally {
    await bot.dispose()
    await admin.post(`/api/connections/${conn}/revoke`).catch(() => {})
  }
})
