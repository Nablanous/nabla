// Chat 의 연결 카드가 여는 창(D880) - 카드가 보인 걸음이 곧바로 시작되고, 남은 걸음을 이어 묻고, 서버가 이어졌다고 하고 엔진도 시작해 봤으면 스스로 닫힌다.
// 설치 · 키 · 켜기의 부품은 Providers 화면의 것 그대로다(deepseek-harness.spec.js). 카드의 누름은 엔진의 시험(builderCards)이 재고, 여기서는 런타임의 가짜(engineFixture.js)가 그 자리에서 부른다.
import { test, expect } from './nablaTest.js'
import { FAKE_KEY, INSTALL, computer, inChat, saveKey } from './deepseekFixture.js'
import { engineViewsReady, stubEngineChat } from './engineFixture.js'
import { railItem } from './frame.js'
import { CATALOG, ROSTER, stubConnect } from './settingsConnectFixtures.js'
import { stubSetup } from './setup-terminal.js'

const FOUND = { id: 'dsh', name: 'DeepSeek', also: ['DeepSeek Harness'], worksIn: 'chat', personOnly: true, agentId: null, connected: false }

/** Chat 을 연 그 PC - 켜지면 서버가 이어졌다고 답하고 엔진이 그것을 시작한다. `refusal` 이 있으면 켜져도 그 까닭으로 아직 아니라고 하고, `start` 는 엔진이 시작해 본 결과다 */
async function chat(page, facts) {
  const world = await computer(page, facts)
  world.refusal = null
  world.start = {}
  world.fresh = 0
  await page.route('**/api/registry/roster/deepseek/status*', (route) => {
    if (route.request().url().includes('fresh=1')) world.fresh += 1
    return route.fallback()
  })
  await page.route((url) => url.pathname === '/api/engine/engines', (route) => route.fulfill({ json: inChat(world.start) }))
  world.keyInDom = async () => (await page.content()).includes(FAKE_KEY)
  await openChat(page, () => {
    const { added } = world.pc
    const connected = added && !world.refusal
    return { connectable: [{ ...FOUND, agentId: added ? 'deepseek' : null, connected }], agents: added && !connected ? [{ agentId: 'deepseek', refusal: world.refusal }] : [] }
  })
  return world
}

/** Chat 을 연다 - `agents()` 가 그때그때 `GET /api/engine/agents` 의 답을 짓는다 */
async function openChat(page, agents) {
  await stubEngineChat(page)
  await page.route((url) => url.pathname === '/api/engine/agents', (route) => route.fulfill({ json: { revision: 'r1', installed: [], ...agents() } }))
  await page.goto('/')
  await railItem(page, 'Chat').click()
  await engineViewsReady(page)
}

/** 카드가 읽고(`look`) 사람이 누른(`run`) 것과 같다 - 창이 닫히면 `answer` 가 그 답이다 */
async function press(page, name = 'DeepSeek') {
  const step = await page.evaluate(async (provider) => {
    const { connect } = window.__fakeRuntime.host().builder
    const source = connect.look(provider)
    await source.refresh()
    window.connectAnswer = undefined
    const { step, command } = source.current().data
    void connect.run(provider, command).then((id) => { window.connectAnswer = { id } })
    return step
  }, name)
  return { step, box: page.getByTestId('connect-provider'), answer: () => page.evaluate(() => window.connectAnswer) }
}

/** 창이 설치를 스스로 시작했다 - 명령을 끝낸다 */
async function installed({ pc, setup }) {
  await expect.poll(() => setup.opened.map((o) => [o.id, o.body.action])).toEqual([['dsh', 'install']])
  await expect.poll(() => Boolean(setup.ws)).toBe(true)
  pc.installed = true
  setup.versions.dsh = '0.3.0'
  setup.exit(0)
}

test('one press on the card installs, takes the key and turns DeepSeek on', async ({ page }) => {
  const world = await chat(page)
  const { step, box, answer } = await press(page)
  expect(step).toBe('install')
  await expect(box.getByRole('heading', { name: 'Connect DeepSeek' })).toBeVisible()
  await installed(world)                                                              // `Run install` 을 다시 누르지 않는다 - 카드의 누름이 그것이었다
  await saveKey(box)
  await expect.poll(answer).toEqual({ id: 'deepseek' })
  await expect(box).toHaveCount(0)
  expect(world.turnedOn()).toEqual([{ distro: null, enabled: true }])
  expect(await world.keyInDom()).toBe(false)
})

test('a key saved before is not asked for again', async ({ page }) => {
  const world = await chat(page, { keySaved: true })
  const { box, answer } = await press(page)
  await installed(world)
  await expect.poll(answer).toEqual({ id: 'deepseek' })
  await expect(box).toHaveCount(0)
  expect(world.writes.filter((w) => w.path === '/api/settings/api-keys')).toEqual([])
})

test('DeepSeek whose program is gone is installed again and needs nothing else', async ({ page }) => {
  const world = await chat(page, { added: true, keySaved: true })
  const program = (here) => {
    world.pc.installed = here
    world.state.statuses.deepseek.installed = here
    world.refusal = here ? null : { code: 'not_installed', message: "Install this agent's CLI before using it in Chat." }
  }
  program(false)
  const { step, box, answer } = await press(page)
  expect(step).toBe('install')
  await expect(box.getByTestId('install-card')).toBeVisible()
  program(true)
  await installed(world)
  await expect.poll(answer).toEqual({ id: 'deepseek' })
  await expect(box).toHaveCount(0)
  expect(world.writes).toEqual([])
})

test('a command that is not the one the person saw waits for them', async ({ page }) => {
  const world = await chat(page)
  await page.evaluate(() => { void window.__fakeRuntime.host().builder.connect.look('DeepSeek').refresh() })
  let command = INSTALL
  await page.route('**/api/agent-catalog/dsh/version', (route) => route.fulfill({ json: { harness_id: 'dsh', installed: false, path: null, version: null,
    offer: { harness_id: 'dsh', name: 'DeepSeek', install: command } } }))
  await expect.poll(() => page.evaluate(() => window.__fakeRuntime.host().builder.connect.look('DeepSeek').current().data?.command)).toBe(INSTALL)
  command = 'npm install -g @deepseek-ai/dsh@next'
  await page.evaluate((seen) => { void window.__fakeRuntime.host().builder.connect.run('DeepSeek', seen) }, INSTALL)
  const card = page.getByTestId('connect-provider').getByTestId('install-card')
  await expect(card.getByTestId('install-command')).toContainText(command)
  await expect(card.getByTestId('install-command')).toBeVisible()
  await expect(card.getByTestId('install-run')).toBeVisible()
  expect(world.setup.opened).toEqual([])
})

test('a card that did not show the command opens the window on it, and the install waits for the person', async ({ page }) => {
  const world = await chat(page)
  await page.evaluate(() => { void window.__fakeRuntime.host().builder.connect.run('dsh').then((id) => { window.connectAnswer = { id } }) })      // 새 에이전트의 카드(`Connect DeepSeek first`)
  const box = page.getByTestId('connect-provider')
  await expect(box.getByTestId('install-command')).toContainText(INSTALL)
  await expect(box.getByTestId('install-command')).toBeVisible()                      // 접혀 있으면 사람이 읽지 않고 누른다
  expect(world.setup.opened).toEqual([])
  await box.getByTestId('install-run').click()
  await installed(world)
  await saveKey(box)
  await expect.poll(() => page.evaluate(() => window.connectAnswer)).toEqual({ id: 'deepseek' })
})

test('closing the window keeps what was done, and the next press goes on from there', async ({ page }) => {
  const world = await chat(page)
  const first = await press(page)
  await installed(world)
  await expect(first.box.getByTestId('key-input')).toBeVisible()
  await first.box.getByRole('button', { name: 'Close' }).click()
  await expect.poll(first.answer).toEqual({ id: null })
  expect(world.turnedOn()).toEqual([])
  const next = await press(page)
  expect(next.step).toBe('key')
  await saveKey(next.box)
  await expect.poll(next.answer).toEqual({ id: 'deepseek' })
})

test('the window waits for the server to say that it works, and says what stands in the way', async ({ page }) => {
  const world = await chat(page, { installed: true, keySaved: true })
  world.refusal = { code: 'account_unverified', message: 'Checking sign-in' }
  const { step, box, answer } = await press(page)
  expect(step).toBe('turn-on')
  await expect.poll(world.turnedOn).toEqual([{ distro: null, enabled: true }])         // 켜기는 한 번만 스스로 한다
  const line = box.getByTestId('connect-provider-checking')
  await expect(line).toHaveText('Checking that it works')
  world.refusal = { code: 'cannot_start', message: 'DeepSeek needs a newer Node.js' }
  await expect(line).toContainText('DeepSeek needs a newer Node.js')
  expect(await answer()).toBeUndefined()
  world.refusal = null
  await expect.poll(answer, { timeout: 15_000 }).toEqual({ id: 'deepseek' })
  await expect(box).toHaveCount(0)
  expect(world.turnedOn()).toHaveLength(1)
})

test('a provider that does not start is not called connected, and is tried again when the person asks', async ({ page }) => {
  const world = await chat(page, { added: true, keySaved: true })
  const why = 'DeepSeek needs Node.js 26.13.1 or later.'
  world.start = { status: 'warning', message: why }
  const { step, box, answer } = await press(page)
  expect(step).toBeNull()
  const look = await page.evaluate(() => { const { connected, why: said } = window.__fakeRuntime.host().builder.connect.look('DeepSeek').current().data; return { connected, said } })
  expect(look).toEqual({ connected: false, said: why })
  const line = box.getByTestId('connect-provider-checking')
  await expect(line).toContainText(why)
  expect(world.fresh).toBe(1)                                                          // 연 때 한 번 다시 해 보게 했다 - 묻는 것마다 하지 않는다
  expect(await answer()).toBeUndefined()

  world.start = { status: 'unknown', message: 'Checking ACP authentication, models, and commands in the background...' }
  await line.getByRole('button', { name: 'Check again' }).click()
  await expect(line).toHaveText('Checking that it works')
  await expect.poll(() => world.fresh).toBe(2)
  expect(await answer()).toBeUndefined()
  world.start = {}
  await expect.poll(answer).toEqual({ id: 'deepseek' })
  await expect(box).toHaveCount(0)
  expect(world.turnedOn()).toEqual([])
})

test('an agent for teams takes the same way: installed, then added', async ({ page }) => {
  const command = 'python -m pip install aider-install'
  const pc = { installed: false, added: false }
  const AIDER = CATALOG.available.find((row) => row.id === 'aider')
  const catalog = () => ({ ...CATALOG, available: pc.installed ? CATALOG.available.filter((row) => row !== AIDER) : CATALOG.available,
    installed: pc.installed ? [...CATALOG.installed, { id: 'aider', name: 'Aider', location: 'Windows', distro: null, path: 'C:/tools/aider.exe', agent_id: pc.added ? 'aider' : null, enabled: pc.added,
      works_in: 'terminal', agents: [] }] : CATALOG.installed })
  const { writes } = await stubConnect(page, { onWrite: ({ method, path }) => {
    if (method !== 'PUT' || path !== '/api/agent-catalog/aider/enabled') return null
    pc.added = true
    return { json: catalog() }
  } })
  await page.route(/\/api\/agent-catalog(\?.*)?$/, (route) => route.fulfill({ json: catalog() }))
  await page.route(/\/api\/registry\/roster(\?.*)?$/, (route) => route.fulfill({ json: pc.added ? [...ROSTER, { id: 'aider', name: 'Aider', harness_id: 'aider', runtime: 'cli', enabled: true, agent_class: 'base', surface: 'pty', engine: { command: 'aider' } }] : ROSTER }))
  const setup = await stubSetup(page, { offers: { aider: { harness_id: 'aider', name: 'Aider', install: command } } })
  await openChat(page, () => ({ connectable: [{ id: 'aider', name: 'Aider', also: [], worksIn: 'terminal', agentId: pc.added ? 'aider' : null, connected: pc.added }], agents: [] }))

  const { step, answer } = await press(page, 'aider')
  expect(step).toBe('install')
  await expect.poll(() => setup.opened.map((o) => o.id)).toEqual(['aider'])
  await expect.poll(() => Boolean(setup.ws)).toBe(true)
  pc.installed = true
  setup.versions.aider = '1.0.0'
  setup.exit(0)
  await expect.poll(answer).toEqual({ id: 'aider' })
  expect(writes.filter((w) => w.path.endsWith('/enabled')).map((w) => w.body)).toEqual([{ distro: null, enabled: true }])
})

test('closing while it installs asks first', async ({ page }) => {
  const world = await chat(page)
  const { box, answer } = await press(page)
  await expect.poll(() => world.setup.opened.length).toBe(1)
  await expect(box.getByText('Installing DeepSeek')).toBeVisible()
  await page.keyboard.press('Escape')
  const ask = page.getByRole('dialog', { name: 'Stop installing DeepSeek?' })
  await ask.getByRole('button', { name: 'Keep installing' }).click()
  await expect(ask).toHaveCount(0)
  expect(world.setup.closed).toEqual([])
  await box.getByRole('button', { name: 'Close' }).click()
  await ask.getByRole('button', { name: 'Stop' }).click()
  await expect.poll(answer).toEqual({ id: null })
  await expect.poll(() => world.setup.closed.length).toBe(1)                           // 도는 명령도 끝난다
})
