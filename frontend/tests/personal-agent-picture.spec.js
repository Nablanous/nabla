// 봇의 사진과 자리(D873) - 원격 비서의 봇이 올린 사진은 Personal Agents 의 카드와 상세에 그대로 선다. 사진은 둥글고, 앱이 그려 준 캐릭터는 바탕이 투명해서 깎지 않는다. 상세의 얼굴을 누르면
// 주인이 사진을 고르거나 붙여 넣는다: 고르면 바로 저장되고, 봇의 것으로 되돌리거나 뺄 수 있다. 사진을 아직 보내지 않은 봇의 상세는 봇에게 할 말을 적는다.
// 붙은 앱과 그 쓰기는 스텁이다 - 실제 연결은 건드리지 않는다. 자리의 규칙 하나하나는 tests/surface/test_personal_agent_card_logic.py 가, 서버는 tests/surface/test_bot_pictures.py 가 잰다.
import { test, expect } from './nablaTest.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { caller } from './managerFixture.js'
import { ago } from './roomFixture.js'

const CHARACTER = `data:image/svg+xml;base64,${Buffer.from('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><circle cx="50" cy="50" r="40" fill="#c33"/></svg>').toString('base64')}`
const HOME = { id: 'pc-home', exists: true, limits: null, workspace_roots: [], max_permission: 'plan' }
const bot = (id, name, picture = null, over = {}) => ({ id, name, last_seen_at: new Date().toISOString(), picture, has_own_picture: Boolean(picture), has_picture_override: false, ...over })
const cardOf = (page, name) => page.getByTestId('personal-agents').getByTestId('personal-agent-card').filter({ hasText: name })

/** 한 빛깔의 사진(PNG) - 화면이 그려서 만든다 */
const photo = (page, color) => page.evaluate((fill) => {
  const canvas = Object.assign(document.createElement('canvas'), { width: 64, height: 64 })
  const context = canvas.getContext('2d')
  context.fillStyle = fill
  context.fillRect(0, 0, 64, 64)
  return canvas.toDataURL('image/png')
}, color)
const bytes = (url) => Buffer.from(url.split(',')[1], 'base64')

/** 붙은 앱의 가짜 서버 - 서버처럼 주인의 사진이 봇의 것을 이기고, `none` 은 뺀 것이다. 받은 쓰기는 `writes` 에 남는다 */
async function open(page, callers) {
  const writes = []
  const sent = new Map(callers.flatMap((app) => app.bots.map((item) => [item.id, item.picture])))
  await page.setViewportSize({ width: 1400, height: 900 })
  await page.route('**/api/connect/pc-home/callers', (route) => route.fulfill({ json: { callers, local_connection: HOME } }))
  await page.route('**/api/connect/pc-home/callers/*', (route) => {
    const body = route.request().postDataJSON()
    writes.push(body)
    const target = callers.flatMap((app) => app.bots).find((item) => item.id === body.bot)
    Object.assign(target, { picture: body.picture === 'none' ? null : body.picture || sent.get(target.id), has_picture_override: Boolean(body.picture) })
    return route.fulfill({ json: callers[0] })
  })
  await stubAgentsTab(page, { roster: [], personalAgents: [], connections: {} })
  await openAgents(page)
  await expect(page.getByTestId('personal-agents')).toBeVisible()
  return writes
}

test('each bot stands with its own picture and name in the place of its app, and what is not connected is quiet', async ({ page }) => {
  await page.goto('about:blank')
  const face = await photo(page, '#2b7')
  await open(page, [
    caller('usr-dot', 'Mina', 'dot', { last_seen_at: ago(60) }),
    caller('usr-grok', 'Grok Bot', 'grok-bot', { bots: [
      bot('pm', 'Nablanous PM', face, { last_seen_at: ago(120) }),
      bot('class', '수업 PM', CHARACTER, { last_seen_at: ago(180) }),
      bot('new', 'New bot', null, { last_seen_at: ago(240) }),
    ] }),
  ])
  const section = page.getByTestId('personal-agents')
  await expect(section.locator('.hub-card-label')).toHaveText(['Nablanous PM', '수업 PM', 'New bot', 'Mina', 'Muse', 'Duet', 'Gemini'])
  await expect(section.getByTestId('personal-agent-state')).toHaveText([
    'Last contact 2h ago', 'Last contact 3h ago', 'Last contact 4h ago', 'Last contact 1h ago',
    'Connect', 'Connect', 'Connect',
  ])
  await expect(section.getByTestId('hub-card-subtitle')).toHaveCount(0)
  expect(await section.getByTestId('personal-agent-card').evaluateAll((cards) => cards.map((el) => el.dataset.quiet === 'true'))).toEqual([false, false, false, false, true, true, true])

  const own = (name, kind) => cardOf(page, name).locator(`[data-picture="${kind}"] img`)
  await expect(own('Nablanous PM', 'photo')).toHaveAttribute('src', face)
  await expect(own('수업 PM', 'character')).toHaveAttribute('src', CHARACTER)
  const shape = (at) => at.evaluate((el) => [parseFloat(getComputedStyle(el).borderTopLeftRadius) >= el.getBoundingClientRect().width / 2, el.getBoundingClientRect().width, el.getBoundingClientRect().height])
  expect(await shape(own('Nablanous PM', 'photo')), 'a photo is round').toEqual([true, 48, 48])
  expect(await shape(own('수업 PM', 'character')), 'a character is not cut').toEqual([false, 48, 48])
  await expect(cardOf(page, 'New bot').locator('img[data-logo="grok-bot-avatar"]')).toBeVisible()      // 보내지 않은 봇은 앱의 얼굴이다
})

test('the owner picks or pastes a picture on the face, goes back to the one of the bot, or takes it away', async ({ page }) => {
  await page.goto('about:blank')
  const [face, chosen, pasted] = [await photo(page, '#2b7'), await photo(page, '#27b'), await photo(page, '#b72')]
  const writes = await open(page, [caller('usr-grok', 'Grok Bot', 'grok-bot', { bots: [bot('pm', 'Nablanous PM', face)] })])
  await cardOf(page, 'Nablanous PM').click()
  const detail = page.getByTestId('personal-agent-detail')
  const drawn = detail.getByTestId('personal-picture').locator('[data-picture] img')
  const panel = page.getByTestId('personal-picture-panel')
  await expect(drawn).toHaveAttribute('src', face)
  await expect(detail.getByTestId('personal-picture-ask')).toHaveCount(0)              // 이미 보냈으니 할 말이 없다

  await detail.getByRole('button', { name: 'Change picture', exact: true }).click()
  await expect(panel.getByRole('button')).toHaveText(['Choose picture', 'Remove picture'])
  await panel.getByTestId('personal-picture-file').setInputFiles({ name: 'me.png', mimeType: 'image/png', buffer: bytes(chosen) })
  await expect(panel).toHaveCount(0)                                                   // 고르면 저장하고 닫힌다
  expect(writes).toEqual([{ picture: expect.stringMatching(/^data:image\/webp;base64,/), bot: 'pm' }])
  await expect(drawn).toHaveAttribute('src', writes[0].picture)

  await detail.getByTestId('personal-picture').click()
  await expect(panel.getByRole('button')).toHaveText(['Choose picture', "Use the bot's own picture", 'Remove picture'])
  await page.evaluate((url) => {
    const file = new File([Uint8Array.from(atob(url.split(',')[1]), (c) => c.charCodeAt(0))], 'image.png', { type: 'image/png' })
    const clipboardData = new DataTransfer()
    clipboardData.items.add(file)
    document.body.dispatchEvent(new ClipboardEvent('paste', { clipboardData, bubbles: true, cancelable: true }))
  }, pasted)
  await expect(panel).toHaveCount(0)
  expect(writes[1]).toEqual({ picture: expect.stringMatching(/^data:image\/webp;base64,/), bot: 'pm' })
  expect(writes[1].picture).not.toBe(writes[0].picture)

  await detail.getByTestId('personal-picture').click()
  await panel.getByTestId('personal-picture-own').click()
  await expect(drawn).toHaveAttribute('src', face)
  await detail.getByTestId('personal-picture').click()
  await panel.getByTestId('personal-picture-remove').click()
  await expect(drawn).toHaveCount(0)
  await expect(detail.getByTestId('personal-picture').locator('img[data-logo="grok-bot-avatar"]')).toBeVisible()
  expect(writes.slice(2)).toEqual([{ picture: null, bot: 'pm' }, { picture: 'none', bot: 'pm' }])
})

test('a file that is not a picture is not sent, and the face says so', async ({ page }) => {
  const writes = await open(page, [caller('usr-grok', 'Grok Bot', 'grok-bot', { bots: [bot('pm', 'Nablanous PM')] })])
  await cardOf(page, 'Nablanous PM').click()
  await page.getByTestId('personal-picture').click()
  const panel = page.getByTestId('personal-picture-panel')
  await panel.getByTestId('personal-picture-file').setInputFiles({ name: 'me.png', mimeType: 'image/png', buffer: Buffer.from('not a picture') })
  await expect(panel.getByRole('alert')).toHaveText("Can't read that picture. Try a PNG or JPEG.")
  await page.keyboard.press('Escape')
  await expect(panel).toHaveCount(0)
  await expect(page.getByTestId('personal-picture')).toBeFocused()
  expect(writes).toEqual([])
})

test('a bot that sent no picture yet says what to tell it, ready to copy', async ({ page }) => {
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'])
  await open(page, [caller('usr-grok', 'Grok Bot', 'grok-bot', { bots: [bot('new', 'New bot')] }), caller('usr-dot', 'Mina', 'dot')])
  await cardOf(page, 'New bot').click()
  const ask = page.getByTestId('personal-picture-ask')
  await expect(ask).toContainText('Say “Send your profile picture to Nabla”')
  await ask.getByRole('button', { name: 'Copy', exact: true }).click()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe('Send your profile picture to Nabla')
  await page.getByTestId('personal-agent-back').click()
  await cardOf(page, 'Mina').click()
  await expect(page.getByTestId('personal-agent-detail')).toBeVisible()
  await expect(ask).toHaveCount(0)                                                      // 사진을 보낼 수 있는지 모르는 앱에는 시키지 않는다
})
