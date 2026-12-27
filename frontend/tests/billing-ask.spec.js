// D863 - 과금을 모르는 앱은 사람에게 한 번만 묻는다. 묻는 자리 셋: 새 스웜 창, 거절된 팀 실행의 시트, Providers 의 그 앱.
//
// 재는 것
//   · 새 스웜 창: 과금을 모르는 에이전트는 접힌 까닭 줄이 아니라 묻는 줄로 선다. 구독이라고 답하면 바로 끼고, 종량이라고 답하면 못 쓰는 쪽으로 간다. 사람이 이미 뺀 것은 그대로다.
//   · 팀 실행의 시트: 오류 줄 대신 앱마다 묻고, 마지막 답과 함께 다시 시작한다. 저장하지 못하면 그 줄이 까닭을 말하고 시작하지 않는다.
//   · Providers: 모르는 앱에만 줄이 있고, 답한 뒤에도 남아 바꿀 수 있다. 벤더가 요금제라고 말해 준 앱에는 없다.
// 답은 모두 `PUT /api/spend/billing/{등록}` 으로 간다. 서버의 판정은 tests/model/test_plan_billing.py · tests/engine/test_swarm_launch.py · tests/surface/test_spend_api.py 가 잰다.
// 모든 응답은 스텁이다 - 모델 · CLI · 계정을 건드리지 않는다: python scripts/browser_tests.py billing-ask.spec.js
import { expect, test } from './nablaTest.js'
import { openAgentTeams, selectTeam } from './agentHub.js'
import { pickProvider, pickTab } from './frame.js'
import { ROSTER, STATUSES, openSettings, stubConnect } from './settingsConnectFixtures.js'
import { serveSuggestions, unbilled } from './swarmFixture.js'

const ask = (root, id) => root.locator(`[data-testid="billing-ask"][data-agent="${id}"]`)

/** 저장된 답 `{ 등록: 답 }` - `broken()` 인 동안은 저장하지 못한다 */
async function takeAnswers(page, broken = () => false) {
  const said = {}
  await page.route('**/api/spend/billing/*', (route) => {
    if (broken()) return route.fulfill({ status: 500, json: { detail: 'The disk is full' } })
    const id = decodeURIComponent(new URL(route.request().url()).pathname.split('/').at(-1))
    said[id] = route.request().postDataJSON().billing
    return route.fulfill({ json: { agent_id: id, declared: said[id] } })
  })
  return said
}

test('New swarm asks how an unknown app is paid for, and the answer lets it join or keeps it out', async ({ page }) => {
  const said = await takeAnswers(page)
  const expert = { ...unbilled('tester', 'Page Tester', 'subscription'), specialist: true, default: false }
  await serveSuggestions(page, () => [expert, unbilled('agy', 'Antigravity', said.agy), unbilled('opencode', 'OpenCode', said.opencode)])
  await page.goto('/')
  await pickTab(page, 'Runs', 'runs')
  await page.getByTestId('runs-new-swarm').click()
  const form = page.getByTestId('new-swarm')
  const box = (id) => form.locator(`[data-testid="swarm-worker"][data-agent="${id}"]`).getByRole('checkbox')
  await expect(ask(form, 'agy')).toContainText('How do you pay for it?', { timeout: 15000 })
  await expect(ask(form, 'agy').getByRole('button')).toHaveText(['Subscription or free', 'Pay per use'])
  // 앱들 다음, 전문가들 앞이다 - 전문가가 많아도 물음이 목록 아래로 밀려 숨지 않는다
  expect(await form.getByTestId('swarm-workers').locator('> [data-agent]').evaluateAll((rows) => rows.map((r) => r.dataset.agent))).toEqual(['codex', 'claude', 'agy', 'opencode', 'tester'])
  await expect(form.getByTestId('swarm-picked')).toHaveText('2 picked')
  await box('claude').uncheck()

  await ask(form, 'agy').getByTestId('billing-subscription').click()
  await expect(box('agy')).toBeChecked()
  await expect(ask(form, 'agy')).toHaveCount(0)
  await expect(box('claude')).not.toBeChecked()

  await ask(form, 'opencode').getByTestId('billing-metered').click()
  await expect(ask(form, 'opencode')).toHaveCount(0)
  await expect(box('opencode')).toHaveCount(0)
  await expect(form.getByText('It is pay-per-use, and Nabla cannot cap what it spends')).toHaveCount(1)
  await expect(form.getByTestId('swarm-picked')).toHaveText('2 picked')
  expect(said).toEqual({ agy: 'subscription', opencode: 'metered' })
})

test('a team run that stops on unknown apps asks about each one in place, and starts with the last answer', async ({ page }) => {
  let broken = true
  const said = await takeAnswers(page, () => broken)
  let starts = 0
  await page.route((url) => url.pathname === '/api/runs', (route) => {
    if (route.request().method() !== 'POST') return route.fallback()
    starts += 1
    const unknown = [['agy', 'Antigravity'], ['opencode', 'OpenCode']].filter(([id]) => !said[id]).map(([id, name]) => ({ agent_id: id, name }))
    return unknown.length
      ? route.fulfill({ status: 422, json: { detail: 'Nabla does not know how Antigravity and OpenCode are billed, so nothing was started.', code: 'cost_bound_unavailable', reason: 'transport', ask: unknown } })
      : route.fulfill({ status: 429, json: { detail: 'This computer has 0.9 GB of memory free, and an agent needs 1.3 GB. Close something or wait for running work to finish, then try again.' } })
  })
  await page.goto('/')
  await openAgentTeams(page)
  await selectTeam(page, 'smoke_team')
  await page.getByRole('button', { name: 'Run with team', exact: true }).click()
  const sheet = page.getByTestId('run-sheet')
  await sheet.getByRole('textbox', { name: 'Task', exact: true }).fill('Check the release')
  await sheet.getByRole('button', { name: 'Run', exact: true }).click()
  await expect(sheet.getByTestId('billing-ask')).toHaveCount(2)
  await expect(sheet.getByTestId('run-error')).toHaveCount(0)

  await ask(sheet, 'agy').getByTestId('billing-subscription').click()
  await expect(ask(sheet, 'agy')).toContainText("Couldn't save it")
  broken = false
  await ask(sheet, 'agy').getByTestId('billing-subscription').click()
  await expect(ask(sheet, 'agy')).toHaveCount(0)
  await expect(ask(sheet, 'opencode')).toBeVisible()
  expect(starts).toBe(1)

  await ask(sheet, 'opencode').getByTestId('billing-subscription').click()
  await expect(sheet.getByTestId('run-error')).toContainText("Couldn't start the run — this computer has 0.9 GB of memory free, and an agent needs 1.3 GB")
  await expect(sheet.getByTestId('billing-ask')).toHaveCount(0)
  expect(starts).toBe(2)
  expect(said).toEqual({ agy: 'subscription', opencode: 'subscription' })
})

test('Providers asks on the page of an app whose billing is unknown, and keeps the answer there to change', async ({ page }) => {
  await stubConnect(page, { roster: [...ROSTER, { id: 'agy', name: 'Antigravity', harness_id: 'antigravity', runtime: 'cli', enabled: true }],
    statuses: { ...STATUSES, agy: { id: 'agy', installed: true, logged_in: true } } })
  const said = await takeAnswers(page)
  const asked = []
  await page.route((url) => url.pathname === '/api/spend/agents', (route) => {
    const id = new URL(route.request().url()).searchParams.get('agent')
    asked.push(id)
    const billing = id !== 'agy' ? { class: 'subscription', basis: 'plan' } : said.agy ? { class: said.agy, basis: 'declared' } : { class: 'metered', basis: 'unknown' }
    return route.fulfill({ json: { agents: [{ agent_id: id, billing }] } })
  })
  const setup = await openSettings(page, 'connect')
  await pickProvider(setup, 'sub-claude')
  await expect.poll(() => asked).toContain('claude')
  await expect(setup.getByTestId('billing-row')).toHaveCount(0)

  await pickProvider(setup, 'sub-antigravity')
  const choices = setup.getByRole('radiogroup', { name: 'How do you pay for it?' }).getByRole('radio')
  await expect(choices).toHaveText(['Subscription or free', 'Pay per use'])
  for (const choice of await choices.all()) await expect(choice).toHaveAttribute('aria-checked', 'false')
  await choices.first().click()
  await expect(choices.first()).toHaveAttribute('aria-checked', 'true')
  expect(said).toEqual({ agy: 'subscription' })
  await choices.last().click()
  await expect(choices.last()).toHaveAttribute('aria-checked', 'true')
  expect(said).toEqual({ agy: 'metered' })
})
