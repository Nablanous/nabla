// 버튼의 겉(다듬기) - 재서 잠근다. 에이전트 상세의 위 띠와 지우기 창, 더하기 단추의 아이콘 크기. 소스로 재는 짝은 tests/governance/test_ui_foundation.py 다.
// 로스터 · 상태는 스텁이다(agentsTab). 실제 CLI · 계정 · 모델을 건드리지 않는다.
import { test, expect } from './nablaTest.js'
import { openAdvanced, openAgents, stubAgentsTab } from './agentsTab.js'
import { engineRow, engineStatus, stubEngineAgents, stubEngineChat } from './engineFixture.js'

// 특화 에이전트다 - 홈의 카드로 열리고(D769), 앱 · 스킬 · 도구를 다 붙일 수 있다
const REVIEWER = { id: 'reviewer', name: 'Code reviewer', harness_id: 'claude', harness_name: 'Claude Code', agent_class: 'custom', specialized: true, runtime: 'cli', source: 'user',
  engine: { command: 'claude' } }
const READY = { installed: true, logged_in: true, login_available: true, key: 'not_needed',
  readiness: { state: 'ready', reason: 'Signed in', source: 'login', at: null } }

async function openDetail(page) {
  await page.route('**/api/skills?*', (r) => r.fulfill({ json: { skills: [{ name: 'code-review', description: 'Review a change', tags: [] }], tags: [] } }))
  await page.route('**/api/evals', (r) => r.fulfill({ json: { evals: [] } }))
  await page.route('**/api/repository-bundles', (r) => r.fulfill({ json: { bundles: [] } }))
  await stubAgentsTab(page, { roster: [REVIEWER], statuses: { reviewer: READY } })
  // 머리의 Chat 은 채팅 엔진이 그 에이전트를 지금 돌릴 때만 선다 - 머리의 단추를 다 재려고 엔진 목록에 이 에이전트를 Agent 선택기에 선 채로 싣는다
  await stubEngineChat(page, { statuses: [engineStatus()] })
  await stubEngineAgents(page, { agents: [engineRow('reviewer', 'Code reviewer', { enabled: true, eligibility: { eligible: true, inChat: true, reasons: [], notes: [] } })] })
  await openAgents(page)
  const home = { studio: await page.getByTestId('agent-hub-studio').boundingBox(), more: await page.getByTestId('agents-more').boundingBox() }
  await page.getByTestId('agent-open-reviewer').click()
  await expect(page.getByRole('heading', { level: 1, name: 'Code reviewer', exact: true })).toBeVisible()
  return home
}

test('the agent detail header buttons are the size of the ones on the home, and its face lines up with the body', async ({ page }) => {
  const home = await openDetail(page)
  const header = page.getByTestId('agent-detail-header')
  const height = async (name) => (await header.getByRole('button', { name, exact: true }).boundingBox()).height
  // 아이콘만 든 단추는 28px, 글자 단추는 32px 이다(D742) - 화면마다 같다
  for (const name of ['Back to Agent Hub', 'More actions for this agent']) expect([await height(name), home.more.height], name).toEqual([28, 28])
  expect([await height('Chat'), home.studio.height]).toEqual([32, 32])
  // 머리의 얼굴과 몸통의 묶음들이 한 선에 서고, 묶음은 모두 한 너비다
  const face = await header.locator('.detail-hero > *').first().boundingBox()
  const [first, ...rest] = await Promise.all(['agent-equipment', 'agent-system-prompt', 'agent-advanced'].map((id) => page.getByTestId(id).boundingBox()))
  expect(Math.abs(face.x - first.x)).toBeLessThanOrEqual(1)
  for (const card of rest) expect([card.x, card.width]).toEqual([first.x, first.width])
})

test('the add buttons of one card carry the same plus icon, and those in Advanced the size their button class sets', async ({ page }) => {
  await openDetail(page)
  const plus = async (scope, name) => {
    const icon = await scope.getByRole('button', { name, exact: true }).locator('svg').boundingBox()
    return [icon.width, icon.height]
  }
  const equipment = page.getByTestId('agent-equipment')
  for (const name of ['Add app', 'Add skill', 'Add tool']) expect(await plus(equipment, name), name).toEqual([16, 16])
  const attachments = await openAdvanced(page, 'agent-attachments')
  for (const name of ['Add bundle', 'Add eval']) expect(await plus(attachments, name), name).toEqual([12, 12])
})

test('the buttons on a window bottom row are one height', async ({ page }) => {
  await openDetail(page)
  await page.getByRole('button', { name: 'More actions for this agent' }).click()
  await page.getByRole('menuitem', { name: /Remove agent/ }).click()
  const keep = await page.getByRole('button', { name: 'Keep', exact: true }).boundingBox()
  const remove = await page.getByTestId('agent-remove-confirm-button').boundingBox()
  expect(keep.height).toBe(32)
  expect(remove.height).toBe(32)
})

test('a press changes the face of a button, and an open menu keeps its trigger highlighted', async ({ page }) => {
  await openDetail(page)
  const face = (locator) => locator.evaluate((el) => getComputedStyle(el).backgroundColor)
  const chat = page.getByTestId('agent-detail-chat')
  const rest = await face(chat)
  await chat.hover()
  await expect.poll(() => face(chat)).not.toBe(rest)
  await chat.evaluate((el) => Promise.all(el.getAnimations().map((a) => a.finished)))       // 덧칠이 다 선 뒤의 색과 견준다
  const hovered = await face(chat)
  // 눌린 채로 잰다 - 누름은 끝까지 가지 않으므로 Chat 으로 넘어가지 않는다
  await page.mouse.down()
  await expect.poll(() => face(chat)).not.toBe(hovered)
  await page.mouse.move(0, 0)
  await page.mouse.up()
  await expect(page.getByTestId('agent-detail')).toBeVisible()
  const more = page.getByRole('button', { name: 'More actions for this agent' })
  await page.mouse.move(0, 0)
  const resting = await face(more)
  await more.click()
  await page.mouse.move(0, 0)
  await expect.poll(() => face(more)).not.toBe(resting)
})
