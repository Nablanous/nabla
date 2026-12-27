// Apps 를 스텁 없이 - 격리 mock 인스턴스의 실제 백엔드(MK1 기록 · D513 의 러너 표)로 에이전트 상세 › Apps 에서 Connect → Connected → Remove 를 한 번 돌며 그림을 남긴다(검수용).
// 켤 때만 돈다: NABLA_APPS_SCREENSHOTS=<폴더> 와 격리 mock 인스턴스(NABLA_MOCK_E2E=1). 특화 에이전트 하나를 심어 그 상세에서 잇고, 끝에 연결과 에이전트를 지워 데이터를 되돌린다 -
// 기본 에이전트의 Filesystem 은 그 CLI 자신의 설정에 쓰는 `Add` 라(D583) 여기서 쓰지 않는다. 잇기 창의 경고는 서버가 정한 그대로다.
import { test, expect } from './nablaTest.js'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { authHeaders } from './auth.js'
import { agentHubTab, openAgentCard } from './agentHub.js'
import { pick } from './apps-fixtures.js'
import { removeAgent } from './cleanup.js'
import { stubEngineChat } from './engineFixture.js'
import { drawn } from './pictures.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const folder = process.env.NABLA_APPS_SCREENSHOTS
test.skip(!folder || process.env.NABLA_MOCK_E2E !== '1', 'Only captures on the isolated mock preview')

async function shot(page, name, target = null) {
  await drawn(page)
  mkdirSync(folder, { recursive: true })
  const path = join(folder, `apps-real-${name}-light.png`)
  if (target) await target.screenshot({ path, animations: 'disabled' })
  else await page.screenshot({ path, animations: 'disabled' })
}

async function addAgent(request, id, name) {
  const claude = await (await request.get(`${API}/api/registry/roster/claude`, { headers: authHeaders() })).json()      // 앱이 닿는 러너의 엔진 문서 그대로다
  const made = await request.post(`${API}/api/registry/roster`, { headers: authHeaders(), data: { id, name, runtime: 'cli', engine: claude.engine, harness: {} } })
  expect(made.ok()).toBe(true)
}

test('capture the real Connect, Connected and Remove flow in an agent detail against the instance backend', async ({ page, request }) => {
  test.setTimeout(120_000)
  const id = `apps-capture-${Date.now().toString(36)}`
  try {
    await addAgent(request, id, 'File keeper')
    await page.setViewportSize({ width: 1280, height: 900 })
    await page.goto('/')
    await agentHubTab(page).click()
    await openAgentCard(page, id)
    await page.getByTestId('agent-apps-toggle').click()
    await page.getByTestId('agent-apps-browse').click()
    await expect(page.getByTestId(`installed-agent-${id}`)).toBeVisible({ timeout: 30_000 })
    await pick(page, 'agent-apps-menu', 'agent-apps-all')                            // 달린 앱이 없는 창 - 모든 앱을 편다
    await expect(page.getByTestId('agent-app-connect-filesystem')).toBeVisible()
    await shot(page, 'agent-apps')

    await page.getByTestId('agent-app-connect-filesystem').click()
    const dialog = page.getByTestId('connect-app')
    await expect(dialog.getByTestId('connect-app-confirm')).toBeEnabled({ timeout: 30_000 })
    await shot(page, 'connect-dialog', dialog)
    await dialog.getByTestId('connect-app-confirm').click()
    await expect(dialog).toHaveCount(0)
    const row = page.getByTestId(`installed-row-${id}-filesystem`)
    await expect(row).toBeVisible()
    await shot(page, 'connected-row', row)

    await page.getByRole('button', { name: 'Remove Filesystem', exact: true }).click()
    await page.getByTestId('ask-box').getByRole('button', { name: 'Remove', exact: true }).click()
    await expect(row).toHaveCount(0)
  } finally { await removeAgent(request, id) }
})

test('capture Connect Apps in Settings against the instance backend', async ({ page, request }) => {
  const id = `apps-capture-${Date.now().toString(36)}`
  try {
    await addAgent(request, id, 'Release helper')          // 직접 만든 에이전트만 쓰는 앱(GitHub)의 줄이 흐려지지 않는다
    await stubEngineChat(page)                              // 깔린 앱처럼 Chat 이 켜져 있어야 설정 목록에 Chat 묶음이 선다
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto('/')
    await expect(agentHubTab(page)).toBeVisible()
    await page.keyboard.press('Control+,')
    await page.getByRole('button', { name: 'Connect Apps', exact: true }).click()
    await expect(page.getByRole('button', { name: 'Connect GitHub', exact: true })).toBeVisible({ timeout: 30_000 })
    await shot(page, 'settings')
  } finally { await removeAgent(request, id) }
})
