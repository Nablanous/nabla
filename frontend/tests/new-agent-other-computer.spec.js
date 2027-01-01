// 본인의 다른 컴퓨터에 에이전트를 만든다(D886) - Agent Hub 의 New agent 창에서 컴퓨터를 고르면 고를 수 있는 것과 만드는 자리가 그 컴퓨터가 된다.
//
// 재는 것
//   · 컴퓨터가 하나면 아무것도 늘지 않는다(주소로만 이은 컴퓨터는 이 길로 물을 수 없어 세지 않는다). 둘이면 제목 옆에 이 PC 의 이름으로 서고, 고르기 전에는 다른 컴퓨터에 묻지 않는다.
//   · 고른 뒤의 공급자 · 모델은 그 컴퓨터의 것이고 적은 글은 남는다. 이 PC 에만 있는 것(스킬 · 사진)의 칸은 서지 않는다. 만드는 것은 누른 때 한 번, 그 컴퓨터에만이다.
//   · 로그인이 풀린 공급자는 그 컴퓨터의 Providers 로 이어진다. 꺼진 컴퓨터 · 연결하지 않은 컴퓨터는 한 줄로 말한다.
//   · 답을 놓치면 있는지부터 보고, 볼 수 없으면 다시 만들지 않고 확인만 한다.
// 다른 컴퓨터의 답은 모두 스텁이다(그 컴퓨터가 하는 일은 tests/surface/test_away_agents.py, 보내는 차례는 tests/node/new-agent-there.test.mjs 가 잰다). 격리 인스턴스에서 돌린다:
//   python scripts/browser_tests.py new-agent-other-computer.spec.js
import { test, expect } from './nablaTest.js'
import { openAgents } from './agentsTab.js'
import { engineViewsReady, runtimeCalls, stubEngineAgents, stubEngineChat } from './engineFixture.js'
import { LAPTOP, OFFERED, newAgents, twoComputers } from './otherComputerFixture.js'

const OFF = { status: 503, code: 'computer_offline', detail: 'That computer is off or not connected' }

async function openWindow(page, options) {
  const away = await twoComputers(page, options)
  await stubEngineChat(page)
  const here = await stubEngineAgents(page)
  await openAgents(page)
  const again = async () => {
    await page.getByTestId('agents-add').click()
    await page.getByTestId('assisted-create-dialog').getByTestId('assisted-create-manual').click()
    return page.getByTestId('specialized-agent-form')
  }
  return { away, here, again, form: await again() }
}
async function pickComputer(page, id) {
  await page.getByTestId('new-agent-computer-trigger').click()
  await page.getByTestId(`new-agent-computer-option-${id}`).click()
}

test('with one computer nothing is added, and with two the window starts on this one', async ({ page }) => {
  const { away, form } = await openWindow(page, { devices: [] })
  await expect(form.getByTestId('specialized-base')).toContainText('Codex')
  await expect(page.getByTestId('new-agent-computer')).toHaveCount(0)

  let devices = [{ ...LAPTOP, device_id: 'direct_laptop' }]
  await page.unroute('**/api/connect/devices')
  await page.route('**/api/connect/devices', (route) => route.fulfill({ json: { devices } }))
  const listed = page.waitForResponse('**/api/connect/devices')
  await page.reload()
  await (await listed).finished()                                                  // 목록은 왔고, 어느 자리에도 서지 않는다
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  await expect(page.getByTestId('agent-hub-host-selector')).toHaveCount(0)
  await page.getByTestId('agents-add').click()
  await page.getByTestId('assisted-create-manual').click()
  await expect(form.getByTestId('specialized-base')).toContainText('Codex')
  await expect(page.getByTestId('new-agent-computer')).toHaveCount(0)

  devices = [LAPTOP]
  await page.reload()
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  await page.getByTestId('agents-add').click()
  await page.getByTestId('assisted-create-manual').click()
  await expect(page.getByTestId('new-agent-computer-trigger')).toHaveText('Office PC')
  await expect(form.getByTestId('specialized-base')).toContainText('Codex')
  expect(away.asked).toEqual([])                                                  // 고르기 전에는 다른 컴퓨터에 아무것도 묻지 않는다
})

test('picking a computer offers what it has, and one press makes the agent there', async ({ page }) => {
  const { away, here, form } = await openWindow(page)
  await form.getByTestId('specialized-name').fill('Release notes')
  await form.getByTestId('specialized-soul').fill('You write release notes.')
  await expect(form.getByTestId('specialized-skills')).toBeVisible()
  const trigger = page.getByTestId('new-agent-computer-trigger')
  await trigger.click()
  await page.keyboard.press('Escape')                                             // 목록만 닫힌다
  await expect(page.getByTestId('new-agent-computer-popover')).toHaveCount(0)
  await expect(trigger).toBeFocused()

  await pickComputer(page, 'dev_laptop')
  await expect(trigger).toHaveText('Laptop')
  await expect(trigger).toBeFocused()
  await expect(form.getByTestId('specialized-base')).toHaveText('Claude Code')
  await form.getByTestId('specialized-base').click()
  await expect(page.locator('[data-testid^="specialized-base-"]')).toHaveText(['Claude Code'])
  await page.keyboard.press('Escape')
  await expect(form.getByTestId('specialized-model').locator('option')).toHaveCount(2)
  await expect(form.getByTestId('specialized-name')).toHaveValue('Release notes')
  await expect(form.getByTestId('specialized-soul')).toHaveValue('You write release notes.')
  await expect(form.getByTestId('specialized-skills')).toHaveCount(0)
  await form.getByTestId('agent-picture').click()
  await expect(page.getByTestId('agent-picture-panel').getByRole('button', { name: 'Shuffle' })).toBeVisible()
  await expect(page.getByTestId('agent-picture-panel').getByRole('button', { name: 'Upload photo' })).toHaveCount(0)
  await page.keyboard.press('Escape')
  expect(newAgents(away)).toEqual([])                                             // 고르고 적는 것만으로 만들지 않는다

  await form.getByTestId('specialized-model').selectOption('claude-opus-5-5')
  await form.getByTestId('specialized-create').click()
  await expect(form).toHaveCount(0)
  expect(newAgents(away)).toEqual([{ kind: 'engine', agent: expect.objectContaining({ id: 'release_notes', name: 'Release notes', instructions: 'You write release notes.',
    baseAgent: 'claude', model: 'claude-opus-5-5', skills: [], profileIcon: expect.any(String), profileColor: expect.any(String), profileHead: expect.any(String) }) }])
  expect(here.posts).toEqual([])

  // 어디에 생겼는지 말하고, 그 컴퓨터의 대화로 간다
  await expect(page.getByTestId('toast')).toContainText('Created Release notes on Laptop')
  await page.getByTestId('created-there-chat').click()
  await engineViewsReady(page)
  await expect.poll(() => runtimeCalls(page, 'openAgent')).toEqual([{ agentId: 'release_notes', environmentId: 'env-laptop' }])
})

test('coming back to this computer keeps the words and makes the agent here', async ({ page }) => {
  const { away, here, form } = await openWindow(page)
  await form.getByTestId('specialized-name').fill('Release notes')
  await pickComputer(page, 'dev_laptop')
  await expect(form.getByTestId('specialized-base')).toHaveText('Claude Code')
  await form.getByTestId('specialized-model').selectOption('claude-opus-5-5')
  await pickComputer(page, 'dev_self')
  await expect(form.getByTestId('specialized-base')).toContainText('Codex')
  await expect(form.getByTestId('specialized-model')).toHaveValue('')
  await expect(form.getByTestId('specialized-skills')).toBeVisible()
  await form.getByTestId('specialized-create').click()
  await expect(form).toHaveCount(0)
  expect(here.posts).toEqual([expect.objectContaining({ name: 'Release notes', baseAgent: 'codex', model: null })])
  expect(here.posts[0]).not.toHaveProperty('id')
  expect(newAgents(away)).toEqual([])
})

test('a provider signed out there leads to signing in there', async ({ page }) => {
  const codex = { id: 'codex', name: 'Codex', runtime: 'cli', harness_id: 'codex', engine: { model_id: 'codex' } }
  const deepseek = { id: 'deepseek', name: 'DeepSeek', runtime: 'cli', harness_id: 'dsh', engine: { model_id: 'deepseek' } }
  const out = { installed: true, logged_in: false }
  const { away, again, form } = await openWindow(page, { offered: { ...OFFERED, bases: [...OFFERED.bases, codex, deepseek], statuses: { ...OFFERED.statuses, codex: out, deepseek: out } } })
  await pickComputer(page, 'dev_laptop')
  await form.getByTestId('specialized-base').click()
  await expect(page.getByTestId('specialized-base-claude')).toHaveText('Claude Code')
  await expect(page.getByTestId('specialized-base-codex')).toHaveText('Codex · Signed out')
  await expect(page.getByTestId('specialized-base-deepseek')).toHaveText('DeepSeek · Key missing')
  await expect(page.getByTestId('specialized-base-deepseek')).toHaveAttribute('title', 'Add its key on Laptop first')
  await page.getByTestId('specialized-sign-in').click()
  await expect(form).toHaveCount(0)
  await expect(page.getByTestId('providers-computer-trigger')).toHaveText('Laptop')
  await expect(page.getByTestId('other-account-codex-sign-in')).toBeFocused()

  // 쓸 수 있는 것이 하나도 없으면 그 말과 갈 곳 하나뿐이고, 다른 컴퓨터를 다시 고를 수 있다
  await page.getByTestId('agent-hub-setup-back').click()
  away.offered = { ...OFFERED, bases: [codex, deepseek], statuses: { codex: out, deepseek: out } }
  await again()
  await pickComputer(page, 'dev_laptop')
  await expect(form.getByTestId('specialized-no-base')).toContainText('Connect a provider on Laptop first')
  await pickComputer(page, 'dev_self')
  await expect(form.getByTestId('specialized-base')).toContainText('Codex')
  await pickComputer(page, 'dev_laptop')
  await form.getByTestId('specialized-connect').click()
  await expect(page.getByTestId('other-account-codex-sign-in')).toBeFocused()

  // 키는 그 앞에서만 넣는다 - 여기서 할 일이 없으면 단추도 없다
  await page.getByTestId('agent-hub-setup-back').click()
  away.offered = { ...OFFERED, bases: [deepseek], statuses: { deepseek: out } }
  await again()
  await pickComputer(page, 'dev_laptop')
  await expect(form.getByTestId('specialized-no-base')).toContainText('Connect a provider on Laptop first')
  await expect(form.getByTestId('specialized-connect')).toHaveCount(0)
})

test('a computer that is off or not linked says so and keeps the words', async ({ page }) => {
  const { away, form } = await openWindow(page)
  await form.getByTestId('specialized-name').fill('Release notes')
  away.refuse = OFF
  await pickComputer(page, 'dev_laptop')
  const problem = form.getByTestId('new-agent-error')
  await expect(problem).toHaveText(/^That computer is off or not connected\s*Retry$/)
  await expect(form.getByTestId('specialized-base')).toHaveCount(0)               // 이 PC 의 목록이 대신 서지 않는다
  await expect(form.getByTestId('specialized-create')).toBeDisabled()
  await expect(form.getByTestId('specialized-create')).toHaveAttribute('title', 'That computer is off or not connected')
  await expect(form.getByTestId('specialized-name')).toHaveValue('Release notes')
  away.refuse = { status: 409, code: 'not_connected', detail: 'Connect to that computer first' }
  await problem.getByRole('button', { name: 'Retry' }).click()
  await problem.getByRole('button', { name: 'Connect' }).click()
  await expect(problem).toContainText('Approve 4821 on Laptop, then connect again')
  away.refuse = null
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect(form.getByTestId('specialized-base')).toHaveText('Claude Code')
  await expect(problem).toHaveCount(0)

  // 목록을 본 뒤에 승인을 거두었거나 꺼졌으면 아무것도 만들지 않았고, 다시 이어지면 그대로 이어 만든다
  away.refuse = { status: 403, code: 'client_not_approved', detail: 'This device is not approved on the other computer' }
  await form.getByTestId('specialized-create').click()
  await expect(problem).toHaveText(/^Couldn't create the agent — this device is not approved on the other computer\s*Connect$/)
  await problem.getByRole('button', { name: 'Connect' }).click()
  await expect(problem).toHaveText(/^Approve 4821 on Laptop, then connect again\s*Connect$/)
  away.refuse = OFF
  await form.getByTestId('specialized-create').click()
  await expect(problem).toHaveText(/^Couldn't create the agent — that computer is off or not connected\s*Retry$/)
  await expect(form.getByTestId('specialized-base')).toHaveText('Claude Code')
  await expect(form.getByTestId('specialized-create')).toHaveText('Create')
  away.refuse = null
  await problem.getByRole('button', { name: 'Retry' }).click()
  await expect(problem).toHaveCount(0)
  await form.getByTestId('specialized-create').click()
  await expect(page.getByTestId('toast')).toContainText('Created Release notes on Laptop')
})

test('a lost answer is looked for, and nothing is made twice', async ({ page }) => {
  const { away, form } = await openWindow(page)
  await pickComputer(page, 'dev_laptop')
  await form.getByTestId('specialized-name').fill('Release notes')
  const create = form.getByTestId('specialized-create')
  const problem = form.getByTestId('new-agent-error')
  // 거기 없는 것을 보았으면 다시 만들 수 있다
  const lost = (method, path) => method === 'POST' && path === 'new-agents' && { status: 502, code: 'connection_lost', detail: 'The connection was lost, so check that computer before you try again' }
  away.refuse = lost
  await create.click()
  await expect(problem).toContainText("Couldn't create the agent — nothing was made on that computer")
  await expect(create).toHaveText('Create')
  // 볼 수 없으면 확인만 할 수 있다
  away.refuse = (method, path) => lost(method, path) || (path === 'new-agents/check' && OFF)
  await create.click()
  await expect(problem).toContainText("Couldn't check the agent — that computer is off or not connected")
  await expect(create).toHaveText('Check again')
  await expect(form.getByTestId('specialized-name')).toBeDisabled()
  await expect(page.getByTestId('new-agent-computer-trigger')).toBeDisabled()
  const sent = newAgents(away)
  await create.click()
  await expect(problem).toContainText("Couldn't check the agent — that computer is off or not connected")
  away.refuse = null
  away.saved = { agent: { id: 'release_notes', runtime: 'cli', agent_class: 'custom', studioToolIds: [], engine: { model_id: 'claude-code' }, harness: {}, auth: {} },
    row: { agentId: 'release_notes', instanceId: 'nabla-release_notes', enabled: true, refusal: null, baseAgentId: 'claude', baseDriver: 'claudeAgent', model: null, permissionCeiling: 'plan',
      runtimeModeCeiling: 'approval-required', delegatable: false },
    same: { agent: true, skills: {}, tools: {} } }
  await create.click()
  await expect(page.getByTestId('toast')).toContainText('Created Release notes on Laptop')
  expect(newAgents(away)).toEqual(sent)                                           // 확인하는 동안 다시 보내지 않았다
  expect(sent).toHaveLength(2)
})

test('a chat-only provider on the chosen computer names the bases and keeps sign-in there', async ({ page }) => {
  const bases = [{ id: 'opencode', name: 'OpenCode', runtime: 'cli', harness_id: 'opencode' },
    { id: 'codex', name: 'Codex', runtime: 'cli', harness_id: 'codex' }]
  const statuses = { opencode: { installed: true, logged_in: true }, codex: { installed: true, logged_in: false } }
  const { form } = await openWindow(page, { offered: { ...OFFERED, bases, statuses } })
  await pickComputer(page, 'dev_laptop')
  await expect(form.getByTestId('specialized-no-base')).toContainText(/OpenCode.*chat.*ChatGPT/i)
  await form.getByTestId('specialized-connect').click()
  await expect(page.getByTestId('other-account-codex-sign-in')).toBeFocused()
})
