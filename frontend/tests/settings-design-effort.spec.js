// Agent Hub › Del — Del 의 모델 · 강도는 고정이다(D673 - 채팅 엔진의 Codex 위에서 Nabla 의 모델 중계로 OpenRouter 의 고정 모델에 돈다).
// 고르는 칸(옛 Claude 모델 · 강도)은 없고, 설정은 PUT 에 `platform_agents` 를 싣지 않는다. 엔진이 구성되면 엔진 목록의 Del 줄이 그 모델의 이름(`modelLabel`)과
// 거절(열쇠 없음)을 말한다. 켜기 스위치와 그 거절은 그대로다. Codex 폴백 · 월간 한도의 칸은 없다.
// 모델 행 · 설정 · 엔진 상태는 route 로 가짜 응답을 준다 — 인스턴스의 registry/settings.json 을 건드리지 않는다.
import { test, expect } from './nablaTest.js'
import { stubConnect } from './settingsConnectFixtures.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'

const EMPTY = { agent_id: null, model_id: null, submodel: null, effort: null }
const DEL_ROW = {
  agentId: 'del', instanceId: 'nabla-del', name: 'Del', builtIn: true, baseDriver: 'codex', model: 'openrouter-luna', allowedModels: ['openrouter-luna'],
  effort: null, enabled: true, delegatable: false, refusal: null, modelLabel: 'GPT-6 Luna (OpenRouter)',
  eligibility: { eligible: true, inChat: true, reasons: [], notes: [] },
}

async function openSettings(page, { enabled = true, refuseSwitch = null, engine = null } = {}) {
  const puts = []
  await stubConnect(page)
  await stubAgentsTab(page, { roster: [] })
  await page.route('**/api/platform-agents', (route) => route.fulfill({ json: { agents: [{ id: 'del', name: 'Del', available: true }] } }))
  await page.route('**/api/engine/status', (route) => route.fulfill({ json: { configured: !!engine, reachable: !!engine } }))
  await page.route('**/api/engine/agents', (route) => route.fulfill({ json: { revision: 'r1', agents: engine ? [engine] : [] } }))
  await page.route('**/api/settings', (route) => {
    const req = route.request()
    if (req.method() === 'PUT') {
      const body = req.postDataJSON()
      puts.push(body)
      if (refuseSwitch && body.design_assistant) return route.fulfill({ status: 409, json: { detail: refuseSwitch } })
      enabled = body.design_assistant.enabled
    }
    return route.fulfill({ json: { features: { mcp: true, del: true }, design_assistant: { enabled }, platform_agents: { del: EMPTY } } })
  })
  await openAgents(page)
  await page.getByTestId('del-card').getByRole('button', { name: /Del/ }).first().click()
  const dialog = page.getByTestId('del-detail')
  await expect(dialog.getByTestId('del-enabled')).toBeVisible({ timeout: 15000 })
  return { puts, dialog }
}

test("nobody picks Del's model or effort: Agent Hub has no model or effort select and says Del runs through OpenRouter", async ({ page }) => {
  const { dialog } = await openSettings(page)
  const block = dialog.getByTestId('del-pin-control')
  await expect(block.locator('select')).toHaveCount(0)
  for (const gone of ['platform-pin-del', 'platform-effort-del', 'del-model', 'platform-pin-ignored', 'del-model-unavailable', 'del-codex-fallback', 'del-quota']) {
    await expect(dialog.getByTestId(gone)).toHaveCount(0)
  }
  await expect(block).not.toContainText('Claude Code')
  await expect(dialog.getByTestId('del-engine-missing-detail')).toHaveText('Open Chat once to set up Del')
})

test("with the chat engine set up, Agent Hub names Del's fixed model and says why Del is out of Chat when the key is missing", async ({ page }) => {
  const { dialog } = await openSettings(page, { engine: DEL_ROW })
  await expect(dialog.getByTestId('del-engine-detail-model')).toHaveText('In Chat, Del runs on GPT-6 Luna (OpenRouter) through your OpenRouter API key.')
  await expect(dialog.getByTestId('del-engine-detail-fixed')).toHaveText("Del's model and effort are fixed.")
  await expect(dialog.getByTestId('del-engine-refusal')).toHaveCount(0)
})

test('a missing OpenRouter key is said plainly on the Del row', async ({ page }) => {
  const message = 'Add your OpenRouter API key in Settings › API keys to use Del in Chat.'
  const row = { ...DEL_ROW, refusal: { code: 'key_missing', message }, eligibility: { eligible: true, inChat: false, reasons: [message], notes: [] } }
  const { dialog } = await openSettings(page, { engine: row })
  await expect(dialog.getByTestId('del-engine-refusal')).toHaveText(message)
  await expect(dialog.getByTestId('del-engine-refusal')).toHaveAttribute('data-code', 'key_missing')
  await expect(dialog.getByTestId('del-engine-detail-model')).toHaveText('In Chat, Del runs on GPT-6 Luna (OpenRouter).')   // 없는 열쇠를 쓴다고 말하지 않는다
})

test('turning Del on sends only the switch, never a model', async ({ page }) => {
  const { dialog, puts } = await openSettings(page, { enabled: false })
  await dialog.getByTestId('del-enabled').click()
  await expect.poll(() => puts.length).toBe(1)
  expect(puts[0]).toEqual({ design_assistant: { enabled: true } })
})

test('with Del off, Agent Hub shows only the switch that turns it on', async ({ page }) => {
  const { dialog } = await openSettings(page, { enabled: false })
  await expect(dialog.getByTestId('del-enabled')).not.toBeChecked()
  await expect(dialog).toContainText('Turn it on to design agents and teams with Del in Chat.')
  await expect(dialog.getByTestId('del-engine-missing-detail')).toHaveCount(0)
})

test('a switch the server refuses goes back and says why', async ({ page }) => {
  const why = "Del can't run on this computer yet. Fix it in Agent Hub, then turn Del on again"
  const { dialog, puts } = await openSettings(page, { enabled: false, refuseSwitch: why })
  const enabled = dialog.getByTestId('del-enabled')
  await enabled.click()                                                        // check() 는 되돌아간 칸을 실패로 본다 - 누르기만 한다
  await expect.poll(() => puts.length).toBe(1)
  await expect(enabled).not.toBeChecked()
  await expect(dialog.getByTestId('del-access-error')).toContainText(why)
})
