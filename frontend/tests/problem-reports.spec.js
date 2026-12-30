import { join } from 'node:path'
import { test, expect } from './nablaTest.js'
import { provider, stubChatEngine, thread } from './chatEngineFixture.js'
import { serve, world } from './roomFixture.js'

const folder = process.env.NABLA_CHAT_SCREENSHOTS
const model = { instanceId: 'codex', model: 'gpt-6.3-astra' }
const id = 'rep_' + '0'.repeat(26)
const chatId = 'report-chat'
const ask = 'Save this routine with a limit of five.'

async function openChat(page, theme, remote = false) {
  await page.setViewportSize({ width: 1440, height: 900 })
  await serve(page, world({ theme, access: { authenticated: true, via: 'session', remote } }))
  const steps = [{ type: 'dynamic_tool', toolName: 'mcp__nabla-engine__nabla_report_problem', input: {},
    output: { report: { id, status: 'waiting', title: 'Untrusted tool title' } } }]
  const chat = thread(chatId, 'Routine limit', { model, turns: [{ ask, steps, reply: 'The limit could not be saved.' }] })
  await stubChatEngine(page, { threads: [chat], providers: [provider('codex', 'codex', 'Codex', [[model.model, 'GPT-6.3 Astra']])] })
}

async function visit(page) {
  await page.goto('/')
  await expect(page.getByTestId('runtime-chat')).toHaveAttribute('data-view', 'ready')
  await page.getByText('Routine limit', { exact: true }).first().click()
  await expect(page.getByText(ask, { exact: true }).first()).toBeVisible()
}

async function shot(page, name) {
  if (!folder) return
  await page.evaluate(() => document.fonts.ready)
  await page.screenshot({ path: join(folder, name + '.png'), animations: 'disabled' })
}

const path = '/api/share'
const cli = 'rep_' + '1'.repeat(26)
const title = "Routine won't save a limit"
const preview = 'You: Check my mail every morning.\nAgent: The limit is five.'
const app = { version: '0.7.9', os: 'windows' }
const card = (page) => page.getByRole('group', { name: 'Problem report' })
const settings = (page) => page.getByTestId('settings')

async function reports(page, { long = false, empty = false, missing = false, fail = false, offered = false } = {}) {
  const calls = []
  const body = { schema: 1, id, title, happened: long ? '저장할수없습니다'.repeat(60) : 'Saving a routine with a limit of 5 shows an error.',
    expected: 'The routine should be saved.', steps: ['Open Routines.', 'Set Limit to 5.', 'Select Save.'],
    workaround: 'Save the routine without a limit.', app, agent: { model: 'gpt-6.3-astra' } }
  const share = { reports: 'ask', account: 'reviewer@example.invalid', usage: { offered, on: false } }
  const detail = { id, thread_id: chatId, status: 'waiting', with_account: true,
    excerpt: { available: true, on: false }, digest: 'first', outgoing: JSON.stringify(body, null, 2) }
  const other = { id: cli, title: 'Chat stops after sleep', thread_id: null, status: 'waiting', with_account: false,
    excerpt: { available: false, on: false }, digest: 'second' }
  let rows = empty ? [] : [other, { ...detail, title },
    { id: 'fixed', title: 'Usage ring stays at 0', status: 'sent', state: 'fixed', fixed_in: '0.7.13' },
    { id: 'planned', title: 'Search misses older chats', status: 'sent', state: 'planned' },
    { id: 'closed', title: 'Missing browser preview', status: 'sent', state: 'closed' }]
  await page.route((url) => url.pathname.startsWith(path), async (route) => {
    const request = route.request()
    const method = request.method()
    const part = new URL(request.url()).pathname.slice(path.length)
    const data = request.postDataJSON()
    const ok = (json) => route.fulfill({ json })
    if (method !== 'GET') calls.push([method, part, data])
    if (part === '') {
      if (method === 'DELETE') { rows = []; return ok({ ok: true }) }
      if (method === 'PUT') { share.reports = data.reports; rows = rows.filter((r) => r.status === 'sent') }
      return ok(share)
    }
    if (part === '/reports') {
      if (method === 'POST') {
        other.title = data.title
        other.outgoing = JSON.stringify({ ...data, schema: 1, id: cli, app, steps: [] }, null, 2)
        return ok({ id: cli, status: 'waiting' })
      }
      if (fail) return route.fulfill({ status: 503, json: { detail: 'unavailable' } })
      return ok(rows)
    }
    if (missing) return route.fulfill({ status: 404, json: { detail: 'Not found' } })
    const current = part.includes(cli) ? other : detail
    if (part.endsWith('/send') || part.endsWith('/dismiss')) {
      current.status = part.endsWith('/send') ? 'sent' : 'not_sent'
      const row = rows.find((r) => r.id === current.id)
      if (row) row.status = current.status
      return ok({ id: current.id, status: current.status })
    }
    if (method === 'PATCH') {
      if ('with_account' in data) detail.with_account = data.with_account
      if ('excerpt' in data) detail.excerpt.on = data.excerpt
      detail.outgoing = JSON.stringify({ ...body, excerpt: detail.excerpt.on ? preview : undefined }, null, 2)
      detail.digest = 'change-' + calls.length
    }
    if (current === other && !other.outgoing) other.outgoing = JSON.stringify({
      ...body, id: cli, title: other.title, happened: 'Chat stops responding when the computer wakes up.',
      expected: 'The next message should go through.', steps: ['Put the computer to sleep.', 'Wake it and send a message.'],
      workaround: 'Restart Nabla.',
    })
    return ok({ ...current, account: current.with_account ? share.account : null })
  })
  return { calls, detail }
}

async function openSection(page, name) {
  await page.keyboard.press('ControlOrMeta+,')
  await page.getByTestId('settings-nav-' + name).click()
  await expect(settings(page)).toHaveAttribute('data-section', name)
}

for (const theme of ['light', 'dark']) {
  test('the user sends the reviewed text, turns reports off and deletes them · ' + theme, async ({ page }) => {
    await openChat(page, theme)
    const { calls, detail } = await reports(page)
    await visit(page)
    const report = card(page)
    await expect(report.getByText(title)).toBeVisible()
    await expect(page.getByText('Untrusted tool title')).toHaveCount(0)
    await expect(report.getByText('Save the routine without a limit.', { exact: true })).toBeVisible()
    const excerpt = report.getByRole('switch', { name: 'Include recent messages' })
    await expect(excerpt).not.toBeChecked()
    await shot(page, 'card-' + theme)
    await report.getByRole('switch', { name: 'From' }).press('Space')
    await expect(report.getByRole('switch', { name: 'From' })).not.toBeChecked()
    await excerpt.press('Space')
    await expect(report.getByText(preview)).toBeVisible()
    await page.setViewportSize({ width: 1440, height: 1200 })
    await report.getByRole('button', { name: 'Details' }).press('Enter')
    await expect(report.locator('pre')).toHaveJSProperty('textContent', detail.outgoing)
    await shot(page, 'details-' + theme)
    await report.getByRole('button', { name: 'Details' }).press('Enter')
    await page.setViewportSize({ width: 1440, height: 900 })
    expect(calls).toEqual([['PATCH', '/reports/' + id, { with_account: false }], ['PATCH', '/reports/' + id, { excerpt: true }]])
    await report.getByRole('button', { name: 'Send', exact: true }).press('Enter')
    await expect(page.getByText('Sent', { exact: true })).toBeVisible()
    expect(calls.filter(([, url]) => url.endsWith('/send'))).toEqual([['POST', '/reports/' + id + '/send', { digest: 'change-2' }]])
    await shot(page, 'sent-' + theme)
    await openSection(page, 'privacy')
    const pane = settings(page)
    await expect(pane.getByText('Fixed in 0.7.13')).toBeVisible()
    await expect(pane.getByText('Send automatically')).toHaveCount(0)
    await expect(pane.getByText('Usage data')).toHaveCount(0)
    await shot(page, 'privacy-' + theme)
    await page.setViewportSize({ width: 390, height: 844 })
    await shot(page, 'privacy-390-' + theme)
    await pane.getByRole('button', { name: 'Review' }).press('Enter')
    const dialog = page.getByRole('dialog', { name: 'Report this to Nabla?' })
    await expect(dialog.getByText('Chat stops after sleep', { exact: true })).toBeVisible()
    await expect(dialog.getByText('Restart Nabla.', { exact: true })).toBeVisible()
    await expect(dialog.getByRole('switch', { name: 'Include recent messages' })).toHaveCount(0)
    await shot(page, 'review-390-' + theme)
    await page.keyboard.press('Escape')
    await page.setViewportSize({ width: 1440, height: 900 })
    await pane.getByRole('radio', { name: 'Ask first' }).press('ArrowRight')
    await expect(pane.getByRole('radio', { name: 'Off' })).toBeChecked()
    expect(calls.at(-1)).toEqual(['PUT', '', { reports: 'off' }])
    await pane.getByRole('button', { name: 'Delete all' }).click()
    await page.getByRole('button', { name: 'Cancel' }).click()
    expect(calls.some(([method]) => method === 'DELETE')).toBe(false)
    await pane.getByRole('button', { name: 'Delete all' }).click()
    await page.getByRole('dialog', { name: 'Delete all problem reports?' }).getByRole('button', { name: 'Delete all' }).click()
    await expect(pane.getByText('No reports')).toBeVisible()
    expect(calls.filter(([method]) => method === 'DELETE')).toHaveLength(1)
    await shot(page, 'empty-' + theme)
  })

  test('remote review at phone width and failed history · ' + theme, async ({ page }) => {
    await openChat(page, theme, true)
    const { calls } = await reports(page, { fail: true })
    await visit(page)
    await expect(card(page).getByText(title)).toBeVisible()
    await page.setViewportSize({ width: 390, height: 844 })
    await expect(card(page).getByRole('button', { name: 'Send' })).toHaveCount(0)
    await expect(card(page).getByText(/Send from/)).toBeVisible()
    await shot(page, 'card-390-' + theme)
    await page.setViewportSize({ width: 1440, height: 900 })
    await openSection(page, 'privacy')
    await expect(settings(page).getByText("Couldn't load reports")).toBeVisible()
    await shot(page, 'error-' + theme)
    expect(calls).toEqual([])
  })

  test('About creates a draft and lets the user decline it by keyboard · ' + theme, async ({ page }) => {
    await openChat(page, theme)
    const { calls } = await reports(page)
    await visit(page)
    await openSection(page, 'about')
    await shot(page, 'about-' + theme)
    await page.setViewportSize({ width: 390, height: 844 })
    await shot(page, 'about-390-' + theme)
    await page.setViewportSize({ width: 1440, height: 900 })
    await settings(page).getByRole('button', { name: 'Report a problem' }).press('Enter')
    const dialog = page.getByRole('dialog', { name: /Report (a problem|this to Nabla)/ })
    await dialog.getByRole('textbox').fill('After sleep the chat stops.')
    await dialog.getByRole('combobox').selectOption('chat')
    await shot(page, 'draft-' + theme)
    await page.setViewportSize({ width: 390, height: 844 })
    await shot(page, 'draft-390-' + theme)
    await dialog.getByRole('button', { name: 'Review' }).press('Enter')
    await expect(dialog.getByRole('button', { name: "Don't send" })).toBeVisible()
    await expect(dialog.getByText('After sleep the chat stops.', { exact: true })).toBeVisible()
    expect(calls).toEqual([['POST', '/reports', expect.objectContaining({ area: 'chat', happened: 'After sleep the chat stops.' })]])
    await dialog.getByRole('button', { name: "Don't send" }).press('Enter')
    await expect(dialog.getByText('Not sent')).toBeVisible()
    expect(calls.at(-1)).toEqual(['POST', '/reports/' + cli + '/dismiss', null])
  })
}

test('a conflict shows the changed report and requires another press', async ({ page }) => {
  await openChat(page, 'light')
  const { calls, detail } = await reports(page)
  const url = '/reports/' + id + '/send'
  await page.route((target) => target.pathname === path + url, (route) => {
    calls.push(['POST', url, route.request().postDataJSON()])
    detail.digest = 'revised'
    detail.outgoing = JSON.stringify({ ...JSON.parse(detail.outgoing), title: 'Updated report' })
    return route.fulfill({ status: 409, json: { detail: 'changed' } })
  }, { times: 1 })
  await visit(page)
  const send = card(page).getByRole('button', { name: 'Send', exact: true })
  await send.click()
  await expect(card(page).getByText('Updated report')).toBeVisible()
  await expect(card(page).getByText('Report changed')).toBeVisible()
  expect(calls).toEqual([['POST', url, { digest: 'first' }]])
  await shot(page, 'changed-light')
  await send.click()
  await expect(page.getByText('Sent', { exact: true })).toBeVisible()
  expect(calls).toEqual([['POST', url, { digest: 'first' }], ['POST', url, { digest: 'revised' }]])
})

test('automatic sending is offered only with the server flag', async ({ page }) => {
  await openChat(page, 'dark')
  const { calls } = await reports(page, { offered: true })
  const gate = Promise.withResolvers()
  await page.route((target) => target.pathname === path + '/reports', async (route) => {
    await gate.promise
    return route.fallback()
  })
  await visit(page)
  await openSection(page, 'privacy')
  try {
    await expect(page.getByTestId('loading-reports')).toBeVisible()
    await shot(page, 'loading-dark')
  } finally {
    gate.resolve()
  }
  await settings(page).getByRole('radio', { name: 'Send automatically' }).click()
  await expect(settings(page).getByRole('radio', { name: 'Send automatically' })).toBeChecked()
  expect(calls).toEqual([['PUT', '', { reports: 'auto' }]])
})

test('a missing report leaves the tool line alone', async ({ page }) => {
  await openChat(page, 'light')
  const { calls } = await reports(page, { missing: true })
  await visit(page)
  await expect(page.getByText('Reported a Nabla problem')).toBeVisible()
  await expect(card(page)).toHaveCount(0)
  expect(calls).toEqual([])
})

test('a long Korean line wraps inside a narrow card', async ({ page }) => {
  await openChat(page, 'dark')
  await reports(page, { long: true })
  await visit(page)
  await expect(card(page)).toBeVisible()
  await page.setViewportSize({ width: 390, height: 1550 })
  await expect(card(page).getByText(/저장할수/)).toBeVisible()
  expect(await card(page).evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
  await shot(page, 'long-390-dark')
})
