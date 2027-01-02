// 예약·요청·판정은 모두 이 시험의 응답으로만 채운다.
import { join } from 'node:path'
import { test, expect } from './nablaTest.js'
import { openStudio, routinesTab } from './agentHub.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { ROSTER, STATUSES, TEAMS, stubTeams } from './agentHubFixtures.js'
import { openInbox } from './frame.js'
import { serve, world } from './roomFixture.js'

test.use({ deviceScaleFactor: 2, viewport: { width: 1280, height: 900 } })
const folder = process.env.NABLA_ROUTINE_DECISION_SHOTS
const shot = async (page, name) => {
  if (!folder) return
  await page.evaluate(() => document.fonts.ready)
  await page.screenshot({ path: join(folder, name + '.png'), animations: 'disabled' })
  await page.screenshot({ path: join(folder, 'review', name + '.png'), scale: 'css', animations: 'disabled' })
}
const agent = { id: 'codex', name: 'Codex', harness_id: 'codex', runtime: 'cli' }
const tool = { id: 'bug', name: 'Bug report', operation: 'decision', version: 'a'.repeat(64), destination: 'OpenAI',
  decision: { provider: 'openai', type: 'predicate', question: 'Is this a bug report?' } }
const choice = { ...tool, id: 'priority', name: 'Issue priority', version: 'b'.repeat(64),
  decision: { type: 'choice', options: ['High', 'Normal'], question: 'How urgent is it?' } }
const base = { id: 'issues', kind: 'routine', runner: 'agent', name: 'New GitHub issue', owner: { agent_id: agent.id },
  enabled: false, consent: 'viewed', trigger: { kind: 'webhook', timezone: 'UTC' }, task: { template: 'Review {{body.issue.title}}' }, status: {} }
const condition = { tool: tool.id, version: tool.version, path: 'body.issue.title' }
const display = { name: tool.name, destination: tool.destination }
const ask = { id: 'd'.repeat(32), name: base.name, routine: base.id, owner: base.owner, tool: tool.name }
const text = 'Sign in fails after the latest update. 다시 로그인하면 창이 닫힙니다.'
async function prepare(page, theme = 'light', routines = [base], remote = false) {
  const state = { routines, questions: [], saved: [], answers: [], input: text }
  await serve(page, world({ theme, roster: [agent], access: { authenticated: true, via: 'session', remote } }))
  await page.route('**/api/hermes-import/status', route => route.fulfill({ json: { routines: [] } }))
  await page.route('**/api/studio/tools**', route => {
    const path = new URL(route.request().url()).pathname
    const tools = [tool, choice, { ...tool, id: 'score', name: 'Score tool', decision: { type: 'score' } }]
    return route.fulfill({ json: tools.find(t => path.endsWith('/' + t.id)) || { tools } })
  })
  await page.route('**/api/automations/routines**', route => {
    const req = route.request()
    const { pathname, searchParams } = new URL(req.url())
    const reply = (json, status = 200) => route.fulfill({ json, status })
    const wanted = searchParams.get('decisions')
    if (remote && wanted) return reply({ detail: 'Local owner only' }, 403)
    if (remote && pathname.endsWith('/run')) return reply({ status: 'failed', reason: 'decision_denied' })
    if (remote && pathname.endsWith('/enabled')) return reply({ detail: 'Turn on this routine on the computer where it runs.' }, 409)
    if (wanted === 'pending') return reply({ questions: state.questions })
    if (wanted) return reply({ input: state.input, question: tool.decision.question })
    if (pathname.endsWith('/decision')) {
      state.answers.push(req.postDataJSON())
      state.questions = []
      return state.late ? reply({ detail: 'No longer waiting' }, 409) : reply({ decision: { human: true } })
    }
    if (pathname.endsWith('/webhook')) {
      const decision = routines.find(row => pathname.endsWith('/' + row.id + '/webhook'))?.status.decision
      if (remote && !decision) return reply({ state: 'connecting', requests: [] })
      const outcome = { yes: 'started', no: 'skipped', failed: 'failed', waiting: 'waiting' }[decision?.status] || 'started'
      return reply({ state: 'connecting', requests: [{ id: 'one', kept: true, outcome, reason: decision?.reason }] })
    }
    if (pathname.endsWith('/requests/one')) return reply({ body: JSON.stringify({ issue: { title: text, note: 'Note' } }), headers: {} })
    if (req.method() === 'PUT') {
      const saved = { ...base, ...req.postDataJSON(), condition_display: display }
      state.saved.push(req.postDataJSON())
      state.routines = [saved]
      return reply(saved)
    }
    return reply({ routines: state.routines })
  })
  await page.goto('/')
  return state
}
async function edit(page) {
  await routinesTab(page).click()
  await page.getByTestId('routine-more').click()
  await page.getByTestId('routine-edit').click()
  return page.getByRole('dialog').last()
}

for (const theme of ['light', 'dark']) test('Studio shows the saved decision and its three routes in ' + theme, async ({ page }) => {
  // Chat 의 workflowDocument 가 저장한 꼴이다. 세 갈래 모두 에이전트 단계로 이어진다.
  const actions = [['fix', 'claude-code', 'Fix the bug', 'yes'], ['triage', 'codex', 'Triage the request', 'no'],
    ['ask', 'antigravity', 'Ask for more details', 'unsure']]
  const team = { ...TEAMS[0], meta: { ...TEAMS[0].meta, name: 'Sort new issues' }, graph: {
    nodes: [
      { id: 'check', agent_ref: 'codex', kind: 'agent', role: { title: 'Bug report' }, role_prompt: 'Check the issue',
        decision: { tool: tool.id, version: tool.version, input: 'query' }, output_contract: 'structured_json' },
      ...actions.map(([id, agent_ref, title]) => ({ id, agent_ref, kind: 'agent', role: { title }, role_prompt: title })),
    ],
    edges: actions.map(([to, , , when]) => ({ from: 'check', to, transfer: { mode: 'relay', payload: 'full' },
      condition: `output.route == '${when}'` })),
    parallel_groups: [], final_output: 'ask', final_outputs: ['ask', 'triage', 'fix', 'check'],
  } }
  await stubAgentsTab(page, { roster: ROSTER, statuses: STATUSES, theme })
  await page.route('**/api/studio/tools/bug', route => route.fulfill({ json: { ...tool, name: 'Report classifier' } }))
  await stubTeams(page, [team])
  await page.route('**/api/structures/' + team.meta.id, route => route.fulfill({ json: team }))
  await page.route('**/api/structures/validate', route => route.fulfill({ json: { valid: true, warnings: [], errors: [] } }))
  await openAgents(page)
  await openStudio(page)
  await page.getByTestId('workflow-row-' + team.meta.id).click()
  const studio = page.getByTestId('builder-studio')
  await expect(studio.locator('.react-flow__node')).toHaveCount(4)
  await expect(studio.locator('.react-flow__edge')).toHaveCount(3)
  await expect(studio.getByTestId('node-runner').filter({ hasText: 'Bug report' })).toBeVisible()
  for (const answer of ['Yes', 'No', 'Unsure']) await expect(studio.locator('.react-flow__edge').getByText(answer, { exact: true })).toBeVisible()
  if (theme === 'light') await shot(page, 'studio')
  await studio.getByTestId('node-runner').filter({ hasText: 'Bug report' }).click()
  const panel = studio.getByTestId('inspector')
  await expect(panel).toBeVisible()
  await expect(panel.locator('input,textarea,select,[contenteditable=true]')).toHaveCount(0)
  for (const fact of ['Report classifier', 'OpenAI', 'Workflow input']) await expect(panel).toContainText(fact)
  await shot(page, 'inspector-' + theme)
  if (theme === 'light') {
    await page.setViewportSize(mobile)
    await expect(panel).toBeInViewport({ ratio: 0.98 })
    await fit(panel)
    await shot(page, 'inspector-phone')
  }
})

const button = (root, name) => root.getByRole('button', { name, exact: true })
const mobile = { width: 390, height: 844 }
const fit = async locator => {
  expect(await locator.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBeTruthy()
}
for (const theme of ['light', 'dark']) {
  test('choose a saved condition and confirm the recipient in ' + theme, async ({ page }) => {
    const state = await prepare(page, theme)
    const dialog = await edit(page)
    await button(dialog, 'Add decision').click()
    const panel = dialog.getByTestId('routine-condition')
    await expect(panel.getByRole('option', { name: tool.name })).toHaveCount(1)
    await expect(panel.getByRole('option', { name: 'Score tool' })).toHaveCount(0)
    await panel.getByLabel('Tool').selectOption('bug')
    await panel.getByLabel('Body field').selectOption('body.issue.title')
    await expect(panel).toContainText(tool.destination)
    await panel.evaluate(el => el.scrollIntoView({ block: 'center' }))
    await fit(panel)
    await shot(page, 'condition-' + theme)
    if (theme === 'light') {
      await page.setViewportSize(mobile)
      await panel.evaluate(el => el.scrollIntoView({ block: 'center' }))
      await fit(panel)
      await shot(page, 'condition-phone')
      await page.setViewportSize({ width: 1280, height: 900 })
    }
    await button(dialog, 'Save').click()
    await expect(dialog).toHaveCount(0)
    expect(state.saved[0].condition).toEqual(condition)
    await page.getByTestId('routine-toggle').click()
    const review = page.getByRole('dialog', { name: 'Turn on routine' })
    for (const value of [tool.name, tool.destination, condition.path]) await expect(review).toContainText(value)
    await shot(page, 'turn-on-' + theme)
    await button(review, 'Cancel').click()
    expect(state.saved).toHaveLength(1)
  })

  test('review the actual text and answer from Inbox in ' + theme, async ({ page }) => {
    const state = await prepare(page, theme)
    state.questions = [ask]
    await openInbox(page)
    const row = page.getByTestId('need-row').filter({ hasText: base.name })
    await row.click()
    const card = page.getByTestId('routine-question')
    await expect(card).toContainText(text)
    await expect(card).toContainText(tool.decision.question)
    await shot(page, 'inbox-' + theme)
    if (theme === 'light') {
      await page.setViewportSize(mobile)
      await expect(card).toBeVisible()
      await fit(card)
      await shot(page, 'inbox-phone')
    }
    const run = theme === 'light'
    await button(card, run ? 'Run' : 'Skip').press('Enter')
    await expect(row).toHaveCount(0)
    expect(state.answers).toEqual([{ id: ask.id, run }])
  })
}

test('list and detail distinguish routing outcomes and link to API keys', async ({ page }) => {
  const routines = [['yes', 'Bug reports'], ['no', 'Feature requests'], ['waiting', 'New issues'], ['failed', 'Service alerts']].map(([status, name]) => ({
    ...base, id: status, name, enabled: true, condition, condition_display: display,
    status: { decision: { status, ...(status === 'failed' && { reason: 'key_required' }) },
      ...(['no', 'failed'].includes(status) && { completion: { result: status === 'no' ? 'skipped' : 'failed',
        reason: status === 'no' ? 'decision_no' : 'key_required' } }) },
  }))
  await prepare(page, 'light', routines)
  await routinesTab(page).click()
  const rows = page.getByTestId('automation-row')
  for (const [i, label] of ['Yes', 'No · Skipped', 'Unsure · Inbox', 'API key required'].entries()) {
    const row = rows.filter({ hasText: routines[i].name })
    await expect(row).toContainText(label)
    await row.click()
    await expect(page.getByTestId('routine-details')).toContainText(label)
  }
  await page.getByTestId('routine-details').hover()
  await shot(page, 'outcomes')
  await button(page.getByTestId('routine-details'), 'API keys').click()
  // 앱은 주소의 해시로 절을 열고 곧 지운다(D670) - 주소가 아니라 열린 절을 본다
  await expect(page.getByTestId('settings')).toHaveAttribute('data-section', 'api-keys')
})

const gated = { ...base, condition, condition_display: display }
test('Run now on another device explains why it did not start', async ({ page }) => {
  await prepare(page, 'light', [{ ...gated, enabled: true }], true)
  await routinesTab(page).click()
  await page.getByTestId('routine-run').click()
  await expect(page.getByTestId('routine-notice')).toContainText(/computer/)
  await shot(page, 'remote-run')
  await expect(page.getByText(/Started New GitHub issue/)).toHaveCount(0)
})

test('a rejected Turn on leaves the remote switch off', async ({ page }) => {
  await prepare(page, 'light', [gated], true)
  await routinesTab(page).click()
  const toggle = page.getByTestId('routine-toggle')
  await toggle.click()
  await button(page.getByRole('dialog', { name: 'Turn on routine' }), 'Turn on').click()
  await expect(page.getByTestId('routine-notice')).toContainText(/computer/)
  await expect(toggle).not.toBeChecked()
  await shot(page, 'remote-enable')
})

test('failed runs and pending proposals take priority over a completed decision', async ({ page }) => {
  await prepare(page, 'light', [
    { ...gated, enabled: true, status: { decision: { status: 'yes' }, completion: { result: 'failed' } } },
    { ...gated, enabled: true, name: 'Follow up', id: 'review', pending_proposals: 2,
      status: { decision: { status: 'no' }, completion: { result: 'skipped' } } },
  ])
  await routinesTab(page).click()
  const rows = page.getByTestId('automation-row')
  await expect(rows).toHaveCount(2)
  await rows.filter({ hasText: base.name }).click()
  await page.getByTestId('routine-details').hover()
  await shot(page, 'failed-run')
  await expect(rows.filter({ hasText: base.name })).toContainText('Failed')
  await expect(rows.filter({ hasText: 'Follow up' })).toContainText('2 pending')
  await expect(page.getByTestId('routine-details')).toContainText('Yes')
})

test('a remote waiting decision points to the host, not Inbox', async ({ page }) => {
  await prepare(page, 'light', [{ ...gated, enabled: true, status: { decision: { status: 'waiting' } } }], true)
  await routinesTab(page).click()
  const row = page.getByTestId('automation-row')
  await expect(row).toContainText('Unsure')
  await shot(page, 'remote-waiting')
  await expect(row).not.toContainText('Inbox')
  const details = page.getByTestId('routine-details')
  await expect(details).not.toContainText('Inbox')
  await expect(details).toContainText(/computer/)
})

test('choose an answer and enter a body field without a delivery', async ({ page }) => {
  const state = await prepare(page)
  await page.route('**/api/automations/routines/*/webhook', route => route.fulfill({ json: { requests: [] } }))
  const dialog = await edit(page)
  await button(dialog, 'Add decision').click()
  const panel = dialog.getByTestId('routine-condition')
  await panel.getByLabel('Tool').selectOption('priority')
  await panel.getByLabel('Body field').fill('body.issue.title')
  await expect(button(dialog, 'Save')).toBeDisabled()
  await panel.getByLabel('Run on').selectOption('High')
  await panel.evaluate(el => el.scrollIntoView({ block: 'center' }))
  await shot(page, 'condition-choice')
  await button(dialog, 'Save').click()
  await expect(dialog).toHaveCount(0)
  expect(state.saved[0].condition).toEqual({ ...condition, tool: choice.id, version: choice.version, equals: 'High' })
})

test('a schedule can remove an existing decision without offering another', async ({ page }) => {
  const state = await prepare(page, 'light', [{ ...base, trigger: { kind: 'schedule', cron: '0 9 * * *', timezone: 'UTC' },
    condition: { tool: tool.id, version: tool.version, text: 'Saved text' }, condition_display: display }])
  const dialog = await edit(page)
  await expect(dialog).toContainText('Saved text')
  await button(dialog, 'Remove decision').click()
  await expect(button(dialog, 'Add decision')).toHaveCount(0)
  await button(dialog, 'Save').click()
  await expect(dialog).toHaveCount(0)
  expect(state.saved[0].condition).toBeNull()
})

test('a late answer closes the request and shows why', async ({ page }) => {
  const state = await prepare(page)
  state.questions = [ask]
  state.late = true
  state.input = '아주긴문장'.repeat(300)
  await openInbox(page)
  const card = page.getByTestId('routine-question')
  await expect(card).toContainText(state.input)
  await fit(card)
  await shot(page, 'inbox-long')
  await button(card, 'Run').click()
  await expect(page.getByText(/No longer waiting/)).toBeVisible()
  await expect(card).toHaveCount(0)
  await shot(page, 'inbox-late')
  expect(state.answers).toHaveLength(1)
})

test('tool loading, retry and an empty catalog leave an unconditioned webhook unchanged', async ({ page }) => {
  const state = await prepare(page)
  let finish
  const pending = new Promise(resolve => { finish = resolve })
  await page.route('**/api/studio/tools**', route => route.fulfill({ json: { tools: [] } }))
  await page.route('**/api/studio/tools**', async route => {
    await pending
    await route.fulfill({ status: 503, json: { detail: 'Unavailable' } })
  }, { times: 1 })
  const dialog = await edit(page)
  await button(dialog, 'Add decision').click()
  const panel = dialog.getByTestId('routine-condition')
  await expect(panel).toBeVisible()
  await panel.evaluate(el => el.scrollIntoView({ block: 'center' }))
  await shot(page, 'tools-loading')
  finish()
  await expect(panel).toContainText('load tools')
  await shot(page, 'tools-error')
  await button(panel, 'Retry').click()
  await expect(panel).toContainText('No compatible')
  await shot(page, 'tools-empty')
  await button(panel, 'Cancel').click()
  await button(dialog, 'Save').click()
  await expect(dialog).toHaveCount(0)
  expect(state.saved[0]).not.toHaveProperty('condition')
})

test('no action is available before the selected request loads', async ({ page }) => {
  const state = await prepare(page)
  state.questions = [ask]
  await page.route('**/api/automations/routines?decisions=' + ask.id, route => route.fulfill({
    status: 503, json: { detail: 'Temporary failure' },
  }), { times: 1 })
  await openInbox(page)
  const card = page.getByTestId('routine-question')
  await expect(card).toContainText('load request')
  await expect(button(card, 'Run')).toHaveCount(0)
  await shot(page, 'inbox-error')
  await button(card, 'Retry').click()
  await expect(card).toContainText(text)
  expect(state.answers).toHaveLength(0)
})
