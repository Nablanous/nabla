// 실제 대화 화면에 연결의 주소와 이름만 보낸다. 글 속의 다른 봇 이름은 얼굴을 고르지 않는다.
import { join } from 'node:path'
import { test, expect } from './nablaTest.js'
import { provider, stubChatEngine, thread } from './chatEngineFixture.js'
import { serve, world } from './roomFixture.js'

const folder = process.env.NABLA_CHAT_SCREENSHOTS
const model = { instanceId: 'codex', model: 'gpt-6.3-astra' }
const address = 'pa:home-' + 'a'.repeat(24)
const photo = 'data:image/svg+xml;base64,' + Buffer.from(
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="12" fill="teal"/><path d="M5 12h14M12 5v14" stroke="white" stroke-width="3"/></svg>',
).toString('base64')

test.use({ viewport: { width: 1360, height: 900 }, deviceScaleFactor: 2, reducedMotion: 'reduce' })

test('assistant names identify apps away from the connected computer', async ({ page }) => {
  const senders = [
    ['Meta Muse 1', 'muse-avatar', 'The reminder is set.'],
    ['Claude Duet 1', 'claude-duet', 'I checked the release notes.'],
    ['Grok Bot', 'grok-bot-avatar', 'No new mentions today.'],
    ['ChatGPT 1', 'openai', 'The draft is ready.'],
    ['ChatGPT dot 1', 'dot-avatar', 'I scheduled the next check.'],
    ['Gemini 1', 'gemini', 'The calendar is clear.'],
    ['Gemini Spark', 'gemini', 'I updated the checklist.'],
    ['Cursor', 'cursor', 'The build passed.'],
    ['Claude 1', 'claude', 'I reviewed the changes.'],
    ['Nablanous PM', 'monogram', '오늘 작업을 정리했습니다.'],
  ]
  await serve(page, world({ theme: 'light', access: { authenticated: true, via: 'session' } }))
  await page.route('**/api/connect/pc-home/callers', (route) => route.fulfill({ json: { callers: [] } }))
  await page.route('**/api/assistant-work*', (route) => route.fulfill({ json: { assistants: [], items: [] } }))
  const chat = thread('away', 'Daily updates', { model, turns: senders.map(([, , ask]) => ({ ask })) })
  chat.items.forEach((item, i) => Object.assign(item, {
    createdBy: 'agent', creationSource: 'mcp',
    linkedSender: { environmentId: 'nabla-network', threadId: 'pa:home-' + String(i).repeat(24), title: senders[i][0] },
  }))
  await stubChatEngine(page, { threads: [chat], providers: [provider('codex', 'codex', 'Codex', [[model.model, 'GPT-6.3 Astra']])] })
  await page.goto('/')
  await expect(page.getByTestId('runtime-chat')).toHaveAttribute('data-view', 'ready')
  await page.getByText('Daily updates', { exact: true }).first().click()
  const rows = page.locator('[data-nabla-org-message]')
  await expect(rows).toHaveCount(senders.length)
  const shots = process.env.NABLA_ASSISTANT_FACE_SHOTS
  if (shots) {
    await page.evaluate(() => document.fonts.ready)
    await page.mouse.move(0, 0)
    for (const width of [1360, 390]) {
      await page.setViewportSize({ width, height: 900 })
      for (const theme of ['light', 'dark']) {
        await page.evaluate((value) => { document.documentElement.dataset.theme = value }, theme)
        await page.screenshot({ path: join(shots, `chat-away-${width}-${theme}.png`), animations: 'disabled' })
      }
    }
  }
  for (const [i, [name, logo]] of senders.entries()) {
    await expect(rows.nth(i)).toContainText(name)
    await expect(rows.nth(i).locator('[data-logo]')).toHaveAttribute('data-logo', logo)
    await expect(rows.nth(i).locator('[data-logo]')).toBeVisible()
  }
  await expect(rows.last().locator('[data-logo]')).toHaveText('NP')
})

for (const theme of ['light', 'dark']) {
  test('assistant faces on both sides of a message in ' + theme, async ({ page }) => {
    await serve(page, world({ theme, access: { authenticated: true, via: 'session' } }))
    const bot = { id: 'news', name: 'News Desk', picture: photo }
    const app = { id: 'shared-app', name: 'Grok Bot', service: 'grok-bot', bots: [bot, { id: 'pm', name: 'Nablanous PM' }] }
    await page.route('**/api/connect/pc-home/callers', (route) => route.fulfill({ json: { callers: [app] } }))
    await page.route('**/api/assistant-work*', (route) => route.fulfill({ json: { assistants: [{ ...bot, address, service: app.service }], items: [] } }))
    const send = {
      type: 'dynamic_tool', toolName: 'mcp__nabla-engine__nabla_network_send',
      input: { to: address, message: 'Check the release notes.' },
      output: { id: 'nm_01MB5DW9R4XR8W6DNR25JC19XQ', to: address, to_name: bot.name, state: 'queued', note: 'Queued.' },
    }
    const chat = thread('release', 'Release notes', { model, turns: [
      { ask: 'Ask News Desk to check the release notes.', steps: [send], answer: 'I asked News Desk.' },
    ] })
    Object.assign(chat.items[0], { createdBy: 'agent', creationSource: 'mcp',
      linkedSender: { environmentId: 'nabla-network', threadId: 'pa:shared-app', title: 'Nablanous PM' } })
    await stubChatEngine(page, { threads: [chat], providers: [provider('codex', 'codex', 'Codex', [[model.model, 'GPT-6.3 Astra']])] })
    await page.goto('/')
    await expect(page.getByTestId('runtime-chat')).toHaveAttribute('data-view', 'ready')
    await page.getByText('Release notes', { exact: true }).first().click()
    const rows = page.locator('[data-nabla-org-message]')
    await expect(rows).toHaveCount(2)
    await expect(rows.first()).toContainText('Nablanous PM')
    await expect(rows.last()).toContainText('News Desk')
    if (folder) {
      await page.evaluate(() => document.fonts.ready)
      for (const width of [1360, 820, 390]) {
        await page.setViewportSize({ width, height: 844 })
        await expect(rows.first()).toBeInViewport()
        await page.screenshot({ path: join(folder, 'face-' + width + '-' + theme + '.png'), animations: 'disabled' })
      }
    }
    await expect(rows.first().locator('[data-logo="grok-bot-avatar"]')).toBeVisible()
    await expect(rows.last().locator('.personal-face img')).toHaveAttribute('src', photo)
  })
}
