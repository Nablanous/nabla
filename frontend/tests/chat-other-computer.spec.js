// 본인의 다른 컴퓨터에서 도는 대화가 청한 로그인(D883) - Chat 의 `Sign in` 은 그 컴퓨터의 Providers 에서 그 계정을 열 뿐이고, 시작은 사람이 거기서 컴퓨터의 이름을 보고 누른다.
// 그 대화에 선 에이전트 카드(D886)는 그 컴퓨터에 묻고 그 컴퓨터에 저장한다.
// 런타임은 가짜다(tests/fakes/nativeRuntime.jsx). 엔진이 무엇을 청하는지는 runtime 의 nablaRecoveryAway.browser.test.tsx 와 awayCards.browser.test.tsx 가 잰다. 격리 인스턴스에서 돌린다:
//   python scripts/browser_tests.py chat-other-computer.spec.js
import { test, expect } from './nablaTest.js'
import { openAgents } from './agentsTab.js'
import { engineDraft, engineViewsReady, hostValue, stubEngineChat } from './engineFixture.js'
import { ACCOUNTS, LAPTOP, account, newAgents, pick, starts, twoComputers } from './otherComputerFixture.js'

const asks = (page, place) => page.evaluate((asked) => {
  window.rechecks ??= 0
  return window.__fakeRuntime.host().openPlace(asked, () => { window.rechecks += 1 })
}, { place: 'agents', agentId: 'codex', signIn: true, environmentId: LAPTOP.engine_environment_id, ...place })

test('Sign in in a chat on another computer opens that account there, and the person starts it', async ({ page }) => {
  const away = await twoComputers(page)
  await stubEngineChat(page)
  await openAgents(page)
  await page.getByTestId('rail-chat').click()
  await engineViewsReady(page)
  // 이 앱이 닿는 컴퓨터만 런타임이 안다 - 이름과 엔진의 id 뿐이다
  await expect.poll(() => hostValue(page, 'computers')).toEqual([{ environmentId: 'env-laptop', name: 'Laptop' }])
  await engineDraft(page).fill('Keep this draft')
  expect(await asks(page, { environmentId: 'env-stranger' })).toBe(false)
  await expect(engineDraft(page)).toBeVisible()

  expect(await asks(page)).toBe(true)
  await expect(page.getByTestId('providers-computer-trigger')).toHaveText('Laptop')
  const other = page.getByTestId('other-computer')
  await expect(other.getByTestId('other-provider-computer')).toHaveText('On Laptop')
  const signIn = other.getByTestId('other-account-codex-sign-in')
  await expect(signIn).toBeFocused()
  expect(starts(away)).toEqual([])                                                // 여는 것만으로 시작하지 않는다

  // 다른 제공자를 보다가 Chat 에서 다시 눌러도 그 계정이다
  await pick(other, 'claude')
  await expect(signIn).toHaveCount(0)
  await page.getByTestId('rail-chat').click()
  await expect(engineDraft(page)).toHaveValue('Keep this draft')
  expect(await asks(page)).toBe(true)
  await expect(signIn).toBeFocused()

  // 끝나면 Chat 이 그 계정을 다시 확인한다
  await page.evaluate(() => { window.rechecks = 0 })
  away.next = { stage: 'signed_in' }
  away.accounts = ACCOUNTS.map((row) => (row.id === 'codex' ? account('codex', 'codex') : row))
  await signIn.press('Enter')
  await expect.poll(() => starts(away).map((body) => body.agent_id)).toEqual(['codex'])
  await expect.poll(() => page.evaluate(() => window.rechecks)).toBe(1)
})

test('an agent card in a chat on another computer asks and saves on that computer', async ({ page }) => {
  const away = await twoComputers(page)
  const here = []
  page.on('request', (request) => { if (request.method() === 'POST' && /^\/api\/(engine\/agents|roster)/.test(new URL(request.url()).pathname)) here.push(request.url()) })
  await stubEngineChat(page)
  await openAgents(page)
  await page.getByTestId('rail-chat').click()
  await engineViewsReady(page)
  await expect.poll(() => hostValue(page, 'computers')).toHaveLength(1)
  const card = (environmentId, press) => page.evaluate(async ([asked, plan, model]) => {
    const builder = window.__fakeRuntime.host().builderFor(asked)
    if (builder === null) return null
    const bases = await new Promise((resolve) => {
      const seen = () => { const now = builder.bases.current(); if (now.phase === 'ready' || now.phase === 'failed') resolve(now) }
      builder.bases.subscribe(seen)
      seen()
    })
    if (plan === null) return bases.error ? bases.error.cause : bases.data.map(({ id, ready }) => [id, ready])
    return builder.saveAgent(plan, model).then(({ agentId, chatAvailable }) => ({ agentId, chatAvailable }), ({ cause, unreached }) => ({ cause, unreached }))
  }, [environmentId, press ? { id: 'cad_designer', name: 'CAD Designer', description: 'Models parts.', instructions: 'You design parts.', items: [] } : null,
    { base: 'claude', kind: 'engine', provider: 'claude', model: 'claude-opus-5-5', effort: null, runtimeMode: 'auto-accept-edits' }])

  expect(await card('env-self')).toBe(null)                                       // 이 PC 의 카드는 이 길로 가지 않는다
  expect(await card('env-laptop')).toEqual([['claude', true]])
  expect(newAgents(away)).toEqual([])                                             // 보는 것만으로 만들지 않는다
  expect(await card('env-laptop', true)).toEqual({ agentId: 'cad_designer', chatAvailable: true })
  expect(newAgents(away).map(({ kind, agent }) => [kind, agent.id, agent.baseAgent])).toEqual([['engine', 'cad_designer', 'claude']])

  away.refuse = { status: 503, detail: 'That computer is off or not connected', code: 'computer_offline' }
  expect(await card('env-laptop', true)).toEqual({ cause: 'That computer is off or not connected', unreached: true })
  expect(here).toEqual([])
})

test('an agent and a team on another computer wear the faces that computer sent, also where an agent here has the same id', async ({ page }) => {
  await twoComputers(page)
  await page.route('**/api/registry/agent-pictures', (route) => route.fulfill({ json: { reviewer: { icon: 'code', color: 'amber', head: 'cat' } } }))
  await stubEngineChat(page)
  await openAgents(page)
  await page.getByTestId('rail-chat').click()
  await engineViewsReady(page)
  const drawn = page.getByTestId('fake-runtime-drawn')
  const draw = (view, props) => page.evaluate(([v, p]) => window.__fakeRuntime.draw(v, p), [view, props])
  const reviewer = { agentId: 'reviewer', driver: 'codex', profileIcon: 'review', profileColor: 'teal', profileHead: 'twin' }

  await draw('agentIcon', { ...reviewer, size: 32 })
  await expect(drawn.locator('[data-face]')).toHaveAttribute('data-face', 'code amber')     // 이 PC 의 에이전트는 이 PC 가 아는 얼굴이다
  await draw('agentIcon', { ...reviewer, size: 32, away: true })
  await expect(drawn.locator('[data-face]')).toHaveAttribute('data-face', 'review teal')

  await draw('teamIcon', { faces: [reviewer, { agentId: 'codex', driver: 'codex', profileIcon: null, profileColor: null, profileHead: null }], size: 36 })
  await expect(drawn.locator('.team-seat')).toHaveCount(2)
  await expect(drawn.locator('[data-face]')).toHaveAttribute('data-face', 'review teal')
  await expect(drawn.locator('.team-seat').nth(1).locator('[data-logo="openai"]')).toHaveCount(1)      // 얼굴이 없는 에이전트는 그 하네스의 로고다
})
