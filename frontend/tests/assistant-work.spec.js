// 엔진은 가짜 소켓으로, 비서와 주인이 누른 전달은 가짜 API 로 답한다. 실제 앱은 열지 않는다.
import { join } from 'node:path'
import { test, expect } from './nablaTest.js'
import { provider, stubChatEngine, thread } from './chatEngineFixture.js'
import { needRows, openInbox, railItem } from './frame.js'
import { ACME, serve, world } from './roomFixture.js'

const folder = process.env.NABLA_WORK_SHOTS
const model = { instanceId: 'codex', model: 'gpt-6.3-astra' }
const request = '새 모델과 API 소식을 찾아 주세요.'
const paste = request + '\nIn Nabla, read work:nm_1 with thread_get and answer there with thread_send.'
const tid = 'release'
const button = (target, name) => target.getByRole('button', { name, exact: true })
test.use({ viewport: { width: 1500, height: 900 }, deviceScaleFactor: 2, reducedMotion: 'reduce' })

async function setup(page, theme, chat = null) {
  const state = world({ theme, roster: [{ id: 'lead', name: 'Nabla Lead', harness_id: 'codex' }] })
  state.organizations.organizations.push(ACME())
  await serve(page, state)
  const writes = []
  const at = new Date().toISOString()
  const assistants = [
    ['Nabla Research', 'grok-bot', 'Finds news on X'],
    ['Dots', 'dot', 'Mail and calendar'],
    ['Muse', 'muse', 'Release posts'],
  ].map(([name, service, strengths], i) => ({
    name, address: 'pa:home-' + String(i).repeat(24), service, strengths, waiting: i === 2 ? 0 : 1,
    last_contact_at: at, checks_every_seconds: i === 1 ? 10800 : null,
    next_check_at: i === 1 ? new Date(Date.now() + 3600000).toISOString() : null,
  }))
  const items = assistants.map(({ address, name, service }, i) => ({
    assistant: address, name, service, id: 'nm_' + (i + 1), thread_id: tid, from_agent: 'lead', from_name: 'News check',
    state: i === 2 ? 'answered' : 'waiting', message: [request, '이번 주 메일 정리', 'Release notes'][i], sent_at: at,
    needs_paste: i === 0, paste_text: i === 0 ? paste : null, answer: i === 2 ? 'The draft is ready.' : null,
  }))
  if (chat?.lastRead) {
    Object.assign(items[0], { state: 'withdrawn', needs_paste: false, paste_text: null })
    items[1].state = 'read'
  } else if (chat && !chat.agents) {
    items.push({ ...items[1], id: 'nm_4', state: 'read', message: 'Read request' })
  }
  const data = { assistants, items }
  await page.route('**/api/assistant-work**', async (route) => {
    const req = route.request()
    const path = decodeURIComponent(new URL(req.url()).pathname).split('/')
    if (req.method() === 'GET') return route.fulfill({ json: data })
    writes.push([path.at(-2), path.at(-1), req.postDataJSON()])
    if (req.method() === 'PUT') {
      assistants.find((a) => a.address === path.at(-1)).strengths = req.postDataJSON().strengths
      return route.fulfill({ json: data })
    }
    const item = items.find((row) => row.id === path.at(-2))
    item.needs_paste = false
    if (path.at(-1) === 'withdraw') item.state = 'withdrawn'
    else item.forwarded_at = at
    return route.fulfill({ json: item })
  })
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: async (value) => { window.copied = value } } })
    document.addEventListener('click', (e) => {
      const a = e.target.closest('a')
      if (a && a.textContent === 'Open') { e.preventDefault(); window.opened = a.href }
    }, true)
  })
  if (chat) {
    const turns = [{ ask: '새 모델이 나오면 알려 줘.', answer: 'Nabla Research에게 맡길게요. 준비한 글을 전달해 주세요.' }]
    const child = thread('review', 'Review the sources', { model, over: {
      lineage: { rootThreadId: tid, parentThreadId: tid, relationshipToParent: 'subagent' },
    } })
    const parent = thread(tid, 'News check', { model, turns })
    if (chat.agents) parent.subagents = [{
      id: 'review-sources', threadId: tid, runId: parent.runs[0].id, parentNodeId: 'root', origin: 'app_owned',
      createdBy: 'agent', driver: 'codex', providerInstanceId: 'codex', providerThreadId: null, childThreadId: 'review',
      nativeTaskRef: null, prompt: 'Review the sources', title: 'Review the sources', model: model.model,
      status: 'running', result: null, startedAt: at, completedAt: null, updatedAt: at,
    }]
    await stubChatEngine(page, { threads: [parent, ...(chat.agents ? [child] : []), thread('empty', 'Another chat', { model, turns })],
      providers: [provider('codex', 'codex', 'Codex', [[model.model, 'GPT-6.3 Astra']])] })
  }
  const loaded = chat && workResponse(page)
  await page.goto('/')
  if (loaded) await loaded
  return { writes, data }
}

async function workResponse(page) {
  const response = await page.waitForResponse((r) => r.request().method() === 'GET' &&
    new URL(r.url()).pathname === '/api/assistant-work' && r.ok())
  return (await response.json()).items
}

const details = (page) => page.locator('[data-thread-details-panel="inline"]')
async function expectPasteOnly(page) {
  const pane = page.getByTestId('thread-assistants')
  await expect(details(page)).toHaveCount(0)
  await expect(pane.getByTestId('assistant-work-item')).toHaveCount(1)
  await expect(pane).toContainText(paste)
  await expect(pane).not.toContainText(/Dots|Muse|Read request/)
}

async function shots(page, theme, name, target) {
  if (!folder) return
  await page.evaluate(() => document.fonts.ready)
  for (const width of [1500, 820, 390]) {
    await page.setViewportSize({ width, height: 900 })
    await expect(target).toBeInViewport()
    await page.mouse.move(1, 1)
    await page.screenshot({ path: join(folder, name + '-' + width + '-' + theme + '.png'), animations: 'disabled' })
    expect(await target.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true)
  }
  await page.setViewportSize({ width: 1500, height: 900 })
}

async function chatPage(page) {
  await expect(page.getByTestId('runtime-chat')).toHaveAttribute('data-view', 'ready')
  await page.getByText('News check', { exact: true }).first().click()
  await expect(page.getByText('새 모델이 나오면 알려 줘.', { exact: true }).first()).toBeVisible()
}
async function orgPage(page) {
  await railItem(page, 'Workspace').click()
  await page.getByTestId('workspace-switcher').click()
  await page.getByRole('menuitemradio', { name: 'Acme', exact: true }).click()
  await expect(page.getByTestId('workspace-view-members')).toBeVisible()
}

for (const theme of ['light', 'dark']) {
  test('Chat shows work only for this conversation in ' + theme, async ({ page }) => {
    const { writes } = await setup(page, theme, { agents: true })
    await chatPage(page)
    const pane = page.getByTestId('thread-assistants')
    await expect(page.locator('[data-thread-details-panel="inline"]').getByTestId('thread-assistants')).toBeVisible()
    const agents = page.locator('[data-nabla-agents-card]')
    await expect(agents).toBeVisible()
    await expect(button(details(page), 'Close')).toHaveCount(1)
    await expect(button(agents, 'Close')).toBeVisible()
    const heading = (name) => details(page).getByRole('heading', { name, exact: true })
      .evaluate((el) => ({ left: el.getBoundingClientRect().left, size: getComputedStyle(el).fontSize }))
    expect(await heading('Assistants')).toEqual(await heading('Agents'))
    expect((await agents.boundingBox()).y).toBeLessThan((await pane.boundingBox()).y)
    await expect(pane).toContainText('Nabla Research')
    await expect(pane).toContainText('Paste in Grok Bot')
    await expect(pane).toContainText('Takes it at')
    await expect(pane).toContainText('Answered')
    await shots(page, theme, 'chat', pane)
    await button(pane, 'Copy').focus()
    await page.keyboard.press('Enter')
    await expect.poll(() => page.evaluate(() => window.copied)).toBe(paste)
    await expect(pane).toContainText('Forwarded')
    await button(pane, 'Withdraw').first().click()
    await expect(pane).not.toContainText('Nabla Research')
    expect(writes).toEqual([['nm_1', 'forwarded', {}], ['nm_1', 'withdraw', {}]])
    await page.getByText('Another chat', { exact: true }).first().click()
    await expect(pane).toHaveCount(0)
  })

  test('closing an assistants-only card leaves just the paste until Copy in ' + theme, async ({ page }) => {
    const { writes } = await setup(page, theme, { agents: false })
    await chatPage(page)
    const card = details(page)
    await expect(card.getByTestId('thread-assistants')).toContainText('Answered')
    await expect(card.locator('[data-nabla-agents-card]')).toHaveCount(0)
    await expect(button(card, 'Close')).toHaveCount(1)
    await shots(page, theme, 'assistants-only', page.getByTestId('thread-assistants'))
    await button(card, 'Close').press('Enter')
    await expectPasteOnly(page)
    await shots(page, theme, 'paste-only', page.getByTestId('thread-assistants'))
    await button(page.getByTestId('thread-assistants'), 'Copy').press('Enter')
    await expect(page.getByTestId('thread-assistants')).toHaveCount(0)
    expect(await page.evaluate(() => window.copied)).toBe(paste)
    expect(writes).toEqual([['nm_1', 'forwarded', {}]])
  })

  test('mobile shows only the paste until Open, then closing the card leaves no list in ' + theme, async ({ page }) => {
    const { writes } = await setup(page, theme, { agents: false })
    await chatPage(page)
    await expect(details(page).getByTestId('thread-assistants')).toBeVisible()
    await page.setViewportSize({ width: 390, height: 900 })
    await expectPasteOnly(page)
    const pane = page.getByTestId('thread-assistants')
    await pane.getByRole('link', { name: 'Open' }).click()
    await expect(pane).toHaveCount(0)
    expect(writes).toEqual([['nm_1', 'forwarded', {}]])
    await page.setViewportSize({ width: 1500, height: 900 })
    await expect(details(page)).toContainText('Forwarded')
    await button(details(page), 'Close').click()
    await expect(details(page)).toHaveCount(0)
    await expect(pane).toHaveCount(0)
  })

  test('the last open request leaves Chat at both widths in ' + theme, async ({ page }) => {
    await setup(page, theme, { agents: false, lastRead: true })
    await chatPage(page)
    const pane = page.getByTestId('thread-assistants')
    await expect(pane).toContainText('Answered')
    await pane.getByRole('button', { name: /Dots/ }).click()
    const refreshed = workResponse(page)
    await button(pane, 'Withdraw').click()
    expect((await refreshed).map((item) => item.state)).toEqual(['withdrawn', 'withdrawn', 'answered'])
    for (const width of [1500, 390]) {
      await page.setViewportSize({ width, height: 900 })
      await expect(page.getByText('새 모델이 나오면 알려 줘.', { exact: true }).first()).toBeVisible()
      await expect(details(page)).toHaveCount(0)
      await expect(pane).toHaveCount(0)
      await expect(page.getByRole('heading', { name: 'Assistants', exact: true })).toHaveCount(0)
      if (folder) await page.screenshot({ path: join(folder, 'finished-' + width + '-' + theme + '.png'), animations: 'disabled' })
    }
  })

  test('Inbox shows only work that needs a paste in ' + theme, async ({ page }) => {
    const { writes } = await setup(page, theme)
    await openInbox(page)
    const rows = needRows(page, 'assistant')
    await expect(rows).toHaveCount(1)
    await expect(rows).toContainText('Nabla Lead')
    await rows.click()
    // 부탁한 사람은 머리에, 전달할 글은 본문에 있다. 같은 카드에서 두 가지를 함께 확인한다.
    const card = page.getByTestId('inbox-request').locator('section').filter({ has: page.getByTestId('assistant-work-item') })
    await expect(card).toContainText('Nabla Lead')
    await expect(card).toContainText(request)
    await shots(page, theme, 'inbox', card)
    await card.getByRole('link', { name: 'Open' }).click()
    await expect(rows).toHaveCount(0)
    expect(new URL(await page.evaluate(() => window.opened)).searchParams.get('text')).toBe(paste)
    expect(writes).toEqual([['nm_1', 'forwarded', {}]])
  })

  test('Organization shows checks, history and editable strengths in ' + theme, async ({ page }) => {
    const { writes, data } = await setup(page, theme)
    await orgPage(page)
    await page.getByTestId('workspace-view-assistants').click()
    const panel = page.getByTestId('workspace-place')
    await expect(panel).toContainText('Every 3 hours')
    await expect(panel).toContainText('1 waiting')
    await shots(page, theme, 'organization', panel)
    await panel.getByRole('button', { name: /Muse/ }).focus()
    await page.keyboard.press('Enter')
    await expect(panel).toContainText('The draft is ready.')
    await shots(page, theme, 'history', panel)
    const strengths = panel.getByRole('textbox', { name: 'Strengths' })
    await strengths.fill('공식 릴리스와 새 제품 소식')
    await strengths.press('Enter')
    await expect(panel).toContainText('공식 릴리스와 새 제품 소식')
    expect(writes).toEqual([['assistants', data.assistants[2].address, { strengths: '공식 릴리스와 새 제품 소식' }]])
  })
}

test('a long request stays readable when copying fails, with no false handoff', async ({ page }) => {
  const { writes, data } = await setup(page, 'light')
  const long = '업데이트를확인하고원문을그대로전달해주세요'.repeat(40)
  data.items[0].paste_text = long
  await page.evaluate(() => { navigator.clipboard.writeText = async () => { throw new Error('Denied') } })
  await openInbox(page)
  await needRows(page, 'assistant').click()
  const card = page.getByTestId('assistant-work-item')
  await expect(card).toContainText(long)
  await button(card, 'Copy').click()
  await expect(card).toContainText('Couldn’t copy')
  expect(writes).toEqual([])
  await shots(page, 'light', 'copy-error', card)
})

test('the owner can retry an unavailable directory and see an empty result', async ({ page }) => {
  const { data } = await setup(page, 'dark')
  await orgPage(page)
  let failing = true
  const retry = Promise.withResolvers()
  await page.route('**/api/assistant-work**', async (route) => {
    if (failing) return route.fulfill({ status: 503, json: { detail: 'Please try again.' } })
    await retry.promise
    return route.fulfill({ json: data })
  })
  await page.getByTestId('workspace-view-assistants').click()
  const panel = page.getByTestId('workspace-place')
  await expect(panel).toContainText('Couldn’t load assistants')
  if (folder) await page.screenshot({ path: join(folder, 'directory-error.png') })
  failing = false
  data.assistants = []
  data.items = []
  await button(panel, 'Retry').click()
  await expect(panel.getByRole('status')).toContainText('Loading assistants')
  if (folder) await page.screenshot({ path: join(folder, 'directory-loading.png') })
  retry.resolve()
  await expect(panel).toContainText('No assistants')
  if (folder) await page.screenshot({ path: join(folder, 'directory-empty.png') })
})
