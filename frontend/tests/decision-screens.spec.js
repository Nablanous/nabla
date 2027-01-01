// Decision 도구의 세 입구. 외부 회사와 지출 장부는 가짜 응답만 쓴다.
import { join } from 'node:path'
import { test, expect } from './nablaTest.js'
import { openAgentHub, openStudio } from './agentHub.js'
import { openSettings, stubConnect } from './settingsConnectFixtures.js'
import { provider, stubChatEngine, thread } from './chatEngineFixture.js'
import { serve, world } from './roomFixture.js'

const folder = process.env.NABLA_DECISION_SHOTS
const button = (root, name) => root.getByRole('button', { name, exact: true })
const shot = async (page, name) => {
  if (!folder) return
  await page.evaluate(() => document.fonts.ready)
  await page.screenshot({ path: join(folder, name + '.png'), animations: 'disabled' })
}
async function studio(page) {
  await page.goto('/')
  await openAgentHub(page)
  await openStudio(page)
  await page.getByTestId('studio-view-tools').click()
  await page.getByTestId('studio-tools-new').click()
  return page.getByTestId('tool-editor')
}
async function chat(page, tool, theme, ready) {
  await serve(page, world({ theme, access: { authenticated: true, via: 'session' } }))
  await ready()
  const model = { instanceId: 'codex', model: 'gpt-6.3-astra' }
  const threads = [thread('t-decision', 'Sort issues', { model, minutes: 1, turns: [{
    ask: '새 이슈 중에 버그 신고만 가려 주는 도구 만들어 줘',
    steps: [{ type: 'dynamic_tool', toolName: 'mcp__nabla-engine__nabla_build_tools',
      input: { question: 'Create this tool?', tools: [tool] }, output: { shown: true } }], seconds: 40,
  }] })]
  await stubChatEngine(page, { threads, providers: [provider('codex', 'codex', 'Codex', [[model.model, 'Astra']])] })
  await page.goto('/')
  await page.getByText('Sort issues', { exact: true }).first().click()
  return page.locator('[data-nabla-build]')
}

const providers = [
  ['openai', 'OpenAI'], ['perplexity', 'Perplexity'], ['typesafe', 'TypeSafe'], ['liquid', 'Liquid AI'], ['google', 'Google'],
].map(([provider, destination], index) => ({
  env: index ? 'SAMPLE_' + index : 'OPENAI_API_KEY', label: destination, provider: [0, 4].includes(index) ? destination.toLowerCase() : null,
  decision: { provider, model: 'model' + index, destination }, configured: index === 0,
  decisionConfigured: index === 0, source: index ? null : 'keyring',
}))
const otherKeys = [
  ['anthropic', 'Anthropic'], ['xai', 'xAI'], ['deepseek', 'DeepSeek'], ['moonshot', 'Moonshot'],
  ['sakana', 'Sakana AI'], ['openrouter', 'OpenRouter'], ['mistral', 'Mistral'], ['cursor', 'Cursor'], ['ollama', 'Ollama'],
].map(([provider, label]) => ({ provider, label, env: 'SAMPLE_' + provider }))
const keys = { secure_storage: { available: true, backend: 'windows' }, keys: [
  ...providers, ...otherKeys, { env: 'AA_API_KEY', label: 'Artificial Analysis' }, { env: 'OTHER_SAMPLE', label: 'Other service' },
] }
const decisions = { limit_usd: 1, spent_usd: 0.02, reserved_usd: 0 }
const examples = [
  ['앱을 켜면 바로 꺼져요', true], ['글자를 더 크게 볼 수 있으면 좋겠어요', false],
  ['Saving fails', true], ['Where are exports?', false], ['Add a shortcut', false],
  ['The date is wrong', true], ['Missing icons', true], ['Thank you!', false],
].map(([input, expect]) => ({ input, expect }))
const decision = { provider: 'openai', model: 'model0', type: 'predicate', question: 'Is this a bug report?', threshold: 0.8, examples }
const tool = { id: 'bug_report', name: 'Bug report', description: 'Find bug reports in new issues', decision }
const wide = { width: 1280, height: 1024 }
const narrow = { width: 390, height: 1050 }
test.use({ viewport: wide })

async function capture(page, name, root) {
  await shot(page, name)
  await page.setViewportSize(name.startsWith('chat') ? narrow : { ...narrow, height: 1660 })
  await expect(root).toBeVisible()
  await shot(page, name + '-phone')
  expect(await root.evaluate((node) => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(1)
  await page.setViewportSize(wide)
}

async function fakeApi(page, state) {
  const writes = []
  await page.route('**/api/settings/api-keys', (route) => route.fulfill({ json: keys }))
  await page.route('**/api/spend/today', async (route) => {
    if (state.wait) await state.wait
    if (state.error) return route.fulfill({ status: 500, json: {} })
    return route.fulfill({ json: state.old ? {} : { decisions: { ...decisions, ...state.budget } } })
  })
  await page.route('**/api/spend/policy', (route) => {
    const policy = route.request().postDataJSON()
    writes.push(policy)
    state.budget = { limit_usd: policy.decision_daily_cap_usd }
    return route.fulfill({ json: { policy } })
  })
  let saved
  await page.route(/\/api\/studio\/tools(\?|\/|$)/, (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (request.method() === 'GET') return route.fulfill({ json: path.endsWith('/tools') ? { tools: saved ? [saved] : [] } : saved })
    const body = request.postDataJSON()
    writes.push(body)
    if (path.endsWith('/try')) {
      const results = body.decision.examples.map(({ expect }, i) => ({
        matched: !state.mismatch || i !== 0, output: { value: state.mismatch && i === 0 ? false : expect, confidence: 0.97 },
      }))
      return route.fulfill({ json: { results, matched: results.filter((row) => row.matched).length, total: results.length } })
    }
    if (path.endsWith('/call')) return route.fulfill({ json: { output: { value: false, confidence: 0.95 } } })
    saved = { ...saved, ...body, parameters: ['input'], attachedAgentIds: [], destination: 'OpenAI', version: (saved ? 'b' : 'a').repeat(64) }
    return route.fulfill({ json: saved })
  })
  return writes
}

for (const theme of ['light', 'dark']) {
  test('Settings shares the saved slot and changes only the decision limit · ' + theme, async ({ page }) => {
    await page.setViewportSize({ ...wide, height: 1340 })
    await stubConnect(page, { theme, keys })
    const writes = await fakeApi(page, { budget: { limit_usd: 0 } })
    const pane = await openSettings(page, 'keys')
    const group = pane.getByTestId('decision-apis')
    await expect(pane.getByText('OpenAI', { exact: true })).toHaveCount(1)
    await expect(group.getByText('Key saved')).toBeVisible()
    await expect(button(group, 'Add key')).toHaveCount(4)
    await expect(group.getByText('Off')).toBeVisible()
    for (const row of keys.keys.slice(0, -1)) {
      const logo = pane.getByTestId('connect-key-' + row.env).locator('[data-logo]')
      await expect(logo).toBeVisible()
      await expect(logo).not.toHaveAttribute('data-logo', 'generic')
    }
    await expect(pane.getByTestId('connect-key-OTHER_SAMPLE').locator('[data-logo]')).toHaveCount(0)
    await expect(group.locator('[data-logo]')).toHaveCount(providers.length)
    await expect(group.locator('[data-logo="liquid"]')).toBeVisible()
    await expect(pane.getByTestId('connect-key-OTHER_SAMPLE')).toBeInViewport()
    await shot(page, 'settings-off-' + theme)
    await expect(group.getByText('$0.02 used today')).toBeVisible()
    const cap = group.getByLabel('Daily limit in dollars')
    await cap.fill('0.001')
    await cap.press('Enter')
    await expect(button(group, 'Save')).toHaveCount(0)
    expect(writes).toEqual([{ decision_daily_cap_usd: 0.001 }])
    await cap.fill('1')
    await button(group, 'Save').click()
    await expect(group.getByText('Off')).toHaveCount(0)
    await expect(button(group, 'Save')).toHaveCount(0)
    await capture(page, 'settings-' + theme, group)
    await button(group, 'Add key').last().click()
    await expect(group.getByTestId('key-input')).toHaveAttribute('type', 'password')
  })

  test('Studio runs only on request and reopens the saved definition · ' + theme, async ({ page }) => {
    const state = {}
    await page.route('**/api/settings', (route) => route.fulfill({ json: { theme } }))
    const writes = await fakeApi(page, state)
    const root = await studio(page)
    const radio = (name) => root.getByRole('radio', { name, exact: true })
    await root.getByLabel('Tool name').fill(tool.name)
    await root.getByLabel('Description').fill(tool.description)
    await radio('Text').press('End')
    await expect(radio('Decision')).toBeChecked()
    await root.getByRole('textbox', { name: 'Question', exact: true }).fill(decision.question)
    await root.getByRole('combobox', { name: 'Sends to' }).selectOption('openai')
    await expect(root.locator('[data-logo="openai"]')).toBeVisible()
    await root.getByLabel('Example 1', { exact: true }).fill(examples[0].input)
    await radio('One of a list').click()
    await root.getByRole('textbox', { name: 'Options', exact: true }).fill('Bug\nFeature\nQuestion')
    await root.getByLabel('Expected answer 1').selectOption({ label: 'Bug' })
    await capture(page, 'studio-choice-' + theme, root)
    await radio('Score').click()
    await root.getByRole('textbox', { name: 'Options', exact: true }).fill('Unrelated\nPossible\nConfirmed')
    await root.getByLabel('Expected answer 1').fill('1.5')
    await capture(page, 'studio-score-' + theme, root)
    await radio('Yes or no').click()
    for (const [index, row] of examples.entries()) {
      if (index) await button(root, 'Add example').click()
      await root.getByLabel('Example ' + (index + 1), { exact: true }).fill(row.input)
      await root.getByLabel('Expected answer ' + (index + 1)).selectOption({ label: row.expect ? 'Yes' : 'No' })
    }
    expect(writes).toHaveLength(0)
    await button(root, 'Run examples (paid)').press('Enter')
    await expect(root.getByText('8 of 8 match')).toBeVisible()
    await expect(root.getByText('Match', { exact: true })).toHaveCount(8)
    expect(writes).toEqual([{ operation: 'decision', arguments: {}, decision: { ...decision, options: [] }, runExamples: true }])
    await capture(page, 'studio-results-' + theme, root)
    await root.getByLabel('Confidence threshold in percent').fill('75')
    await expect(root.getByText('8 of 8 match')).toHaveCount(0)
    state.mismatch = true
    await button(root, 'Run examples (paid)').click()
    await expect(root.getByText('7 of 8 match')).toBeVisible()
    await expect(root.getByText('Got No')).toBeVisible()
    await root.getByTestId('tool-save').click()
    await page.getByTestId('tool-edit').click()
    await expect(root.getByLabel('Confidence threshold in percent')).toHaveValue('75')
    await expect(root.getByLabel('Expected answer 2')).toHaveValue('1')
    await root.getByRole('textbox', { name: 'Question', exact: true }).fill('Is it a defect?')
    await root.getByTestId('tool-save').click()
    await expect(page.getByTestId('studio-tool').getByText('Is it a defect?')).toBeVisible()
    expect(writes).toHaveLength(4)
    expect(writes[3]).toMatchObject({ baseVersion: 'a'.repeat(64), decision: { ...decision, question: 'Is it a defect?', threshold: 0.75 } })
    await page.getByTestId('tool-try').getByRole('textbox').fill('New feature')
    await button(page, 'Run (paid)').click()
    await expect(page.getByTestId('tool-output')).toContainText('No · 95% sure')
    expect(writes[4]).toEqual({ baseVersion: 'b'.repeat(64), arguments: { input: 'New feature' } })
  })

  test('Chat waits for Create and never runs examples · ' + theme, async ({ page }) => {
    let writes
    const card = await chat(page, tool, theme, async () => { writes = await fakeApi(page, {}) })
    await expect(button(card, 'Create')).toBeEnabled()
    await expect(card.getByText('Sends to OpenAI', { exact: false })).toBeVisible()
    await expect(card.locator('[data-logo="openai"]')).toBeVisible()
    await expect(card.getByText(decision.question)).toBeVisible()
    await expect(card.getByText('No', { exact: true })).toHaveCount(4)
    await capture(page, 'chat-' + theme, card)
    expect(writes).toHaveLength(0)
    await button(card, theme === 'dark' ? 'Skip' : 'Create').press('Enter')
    await expect(button(card, 'Create')).toHaveCount(0)
    await expect.poll(() => writes).toEqual(theme === 'dark' ? [] : [{ ...tool, operation: 'decision', source: 'builder' }])
  })
}

test('Studio links to the shared slot and limit without losing the draft', async ({ page }) => {
  const state = { budget: { limit_usd: 0 } }
  const writes = await fakeApi(page, state)
  const root = await studio(page)
  await root.getByRole('radio', { name: 'Decision' }).click()
  const choose = root.getByRole('combobox', { name: 'Sends to' })
  const question = root.getByRole('textbox', { name: 'Question' })
  await expect(choose).toBeVisible()
  await shot(page, 'studio-empty')
  const long = '이슈를 읽고 실제로 문제가 생긴 경우인지 알려 주세요. '.repeat(25)
  await question.fill(long)
  await choose.selectOption('google')
  await expect(root.locator('[data-logo="gemini"]')).toBeVisible()
  await button(root, 'Add key').click()
  const group = page.getByTestId('decision-apis')
  await expect(group.getByText('Google')).toBeVisible()
  await button(page, 'Done').click()
  await expect(question).toHaveValue(long)
  await choose.selectOption('openai')
  await button(root, 'Set daily limit').click()
  await group.getByLabel('Daily limit in dollars').fill('1')
  await button(group, 'Save').click()
  await expect(group.getByText('Off')).toHaveCount(0)
  await button(page, 'Done').click()
  await expect(button(root, 'Run examples (paid)')).toBeVisible()
  await page.setViewportSize(narrow)
  await shot(page, 'studio-long')
  expect(writes).toEqual([{ decision_daily_cap_usd: 1 }])
})

test('The decision budget on another computer is read only', async ({ page }) => {
  await stubConnect(page, { keys })
  await page.route('**/api/auth/status', (route) => route.fulfill({ json: { authenticated: true, via: 'session', remote: true } }))
  const writes = await fakeApi(page, {})
  const group = (await openSettings(page, 'keys')).getByTestId('decision-apis')
  await expect(group.getByText('Only editable on this computer')).toBeVisible()
  await expect(group.getByRole('spinbutton')).toHaveCount(0)
  await expect(button(group, 'Add key')).toHaveCount(0)
  expect(writes).toHaveLength(0)
  await shot(page, 'settings-remote')
})

for (const surface of ['settings', 'studio', 'chat']) {
  test(surface + ' waits, retries a read and handles an older server', async ({ page }) => {
    let ready
    const state = { error: true, wait: new Promise((resolve) => { ready = resolve }) }
    let writes
    const setup = async () => { writes = await fakeApi(page, state) }
    let root
    if (surface === 'chat') {
      root = await chat(page, tool, 'light', setup)
    } else if (surface === 'settings') {
      await stubConnect(page, { keys })
      await setup()
      root = (await openSettings(page, 'keys')).getByTestId('decision-apis')
    } else {
      await setup()
      root = await studio(page)
      await root.getByRole('radio', { name: 'Decision' }).click()
    }
    await expect(root.getByText(/^Loading/).first()).toBeAttached()
    await shot(page, surface + '-loading')
    ready()
    const retry = button(root, 'Retry')
    await expect(retry).toBeVisible()
    await shot(page, surface + '-error')
    state.error = false
    state.old = true
    await retry.click()
    await expect(root.getByText('Unavailable on this server')).toBeVisible()
    await shot(page, surface + '-old')
    if (surface === 'chat') await expect(button(root, 'Create')).toBeDisabled()
    if (surface === 'studio') await expect(root.getByTestId('tool-save')).toBeDisabled()
    if (surface === 'settings') await expect(root.getByRole('spinbutton')).toHaveCount(0)
    expect(writes).toHaveLength(0)
  })
}
