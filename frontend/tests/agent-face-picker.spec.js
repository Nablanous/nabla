// 특화 에이전트의 얼굴 고르기(D856) - 머리 열둘, 색 열, 얼굴 예순넷을 따로 고른다. 고르면 바로 저장되고 판은 열린 채라 이어서 바꾼다.
// 로스터와 얼굴 목록은 지어낸 표본이고, 저장은 이 파일의 가짜 서버가 받아 기억한다.
import { test, expect } from './nablaTest.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { openAgentCard } from './agentHub.js'
import { HUB_ROSTER, HUB_STATUSES, PICTURES } from './agentHubFixtures.js'
import { FACES, FACE_COLORS, FACE_HEADS } from '../src/lib/agentFaces.js'

const ID = 'code-reviewer'
const MINE = PICTURES[ID]                                                       // 두 안테나 · 파랑 · 검토자의 얼굴
const PIXEL = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=='

/** 에이전트 하나의 상세를 열고 얼굴을 누른다. `server.saves` 에 받은 저장이 차례로 남고, `server.hold` 는 저장을 붙잡고, `server.refuse` 는 거절한다 */
async function openPicker(page, { face = MINE } = {}) {
  const server = { faces: { ...PICTURES, [ID]: face }, saves: [], hold: null, refuse: null }
  await stubAgentsTab(page, { roster: HUB_ROSTER, statuses: HUB_STATUSES })
  await page.route((url) => url.pathname === '/api/registry/agent-pictures', (route) => route.fulfill({ json: server.faces }))
  await page.route((url) => url.pathname === `/api/registry/roster/${ID}/picture`, async (route) => {
    const { picture } = route.request().postDataJSON()
    server.saves.push(picture)
    await server.hold
    if (server.refuse) return route.fulfill(server.refuse)
    server.faces = { ...server.faces, [ID]: picture }
    return route.fulfill({ json: { id: ID, picture } })
  })
  await openAgents(page)
  await openAgentCard(page, ID)
  await page.getByTestId('agent-picture').click()
  const panel = page.getByTestId('agent-picture-panel')
  await expect(panel).toBeVisible()
  return { server, panel, shown: page.getByTestId('agent-picture').locator('.bot-face') }
}

const group = (panel, name) => panel.getByRole('group', { name, exact: true })
const choice = (panel, name, label) => group(panel, name).getByRole('button', { name: label, exact: true })

test('the head, the colour and the face are picked on their own, and each pick is saved at once', async ({ page }) => {
  const { server, panel, shown } = await openPicker(page)
  await expect(group(panel, 'Head').getByRole('button')).toHaveCount(FACE_HEADS.size)
  await expect(group(panel, 'Color').getByRole('button')).toHaveCount(FACE_COLORS.size)
  await expect(group(panel, 'Face').getByRole('button')).toHaveCount(FACES.size)
  for (const [name, label] of [['Head', 'Two antennas'], ['Color', 'Blue'], ['Face', 'Reviewer']]) {
    await expect(group(panel, name).locator('[aria-pressed="true"]')).toHaveCount(1)
    await expect(choice(panel, name, label)).toHaveAttribute('aria-pressed', 'true')
  }

  await choice(panel, 'Head', 'Cat').click()
  await expect(shown).toHaveAttribute('data-head', 'cat')
  await choice(panel, 'Color', 'Teal').click()
  await expect(shown).toHaveAttribute('data-face', 'review teal')
  await choice(panel, 'Face', 'Hearts').click()
  await expect(shown).toHaveAttribute('data-face', 'hearts teal')
  await expect.poll(() => server.saves).toEqual([{ ...MINE, head: 'cat' }, { ...MINE, head: 'cat', color: 'teal' }, { icon: 'hearts', color: 'teal', head: 'cat' }])
  // 칸마다 고르면 될 모습 그대로다 - 얼굴의 칸은 고른 머리와 색을, 머리의 칸은 고른 얼굴과 색을 입는다
  await expect(choice(panel, 'Face', 'Dot').locator('.bot-face')).toHaveAttribute('data-head', 'cat')
  await expect(choice(panel, 'Head', 'Egg').locator('.bot-face')).toHaveAttribute('data-face', 'hearts teal')

  await page.keyboard.press('Escape')
  await expect(panel).toHaveCount(0)
  await expect(page.getByTestId('agent-picture')).toBeFocused()
  await page.reload()
  await openAgents(page)
  await expect(page.locator(`.agent-card[data-agent-id="${ID}"] .bot-face`)).toHaveAttribute('data-head', 'cat')
})

test('quick picks never lose one another: one save at a time, and the last choice is what stays', async ({ page }) => {
  const { server, panel, shown } = await openPicker(page)
  let release
  server.hold = new Promise((resolve) => { release = resolve })
  await choice(panel, 'Head', 'Egg').click()
  await choice(panel, 'Color', 'Rose').click()
  await choice(panel, 'Color', 'Teal').click()
  await choice(panel, 'Face', 'Smile').click()
  await expect(shown).toHaveAttribute('data-face', 'smile teal')                 // 저장을 기다리지 않고 바로 선다
  await expect(shown).toHaveAttribute('data-head', 'egg')
  expect(server.saves).toEqual([{ ...MINE, head: 'egg' }])
  release()
  await expect.poll(() => server.saves).toEqual([{ ...MINE, head: 'egg' }, { icon: 'smile', color: 'teal', head: 'egg' }])
  await expect(shown).toHaveAttribute('data-face', 'smile teal')
})

test('a refused save puts the old face back and says why', async ({ page }) => {
  const { server, panel, shown } = await openPicker(page)
  server.refuse = { status: 500, json: { detail: 'The disk is full' } }
  await choice(panel, 'Head', 'Helmet').click()
  await expect(panel.getByRole('alert')).toBeVisible()
  await expect(shown).toHaveAttribute('data-head', MINE.head)
  await expect(choice(panel, 'Head', 'Two antennas')).toHaveAttribute('aria-pressed', 'true')
  server.refuse = null
  await choice(panel, 'Head', 'Helmet').click()
  await expect(panel.getByRole('alert')).toHaveCount(0)
  await expect(shown).toHaveAttribute('data-head', 'helmet')
})

test('the keyboard stops once per group, and the arrows walk its rows', async ({ page }) => {
  const { server, panel } = await openPicker(page)
  await expect(choice(panel, 'Head', 'Two antennas')).toBeFocused()              // 판을 열면 지금 고른 머리에 선다
  await page.keyboard.press('ArrowRight')
  await expect(choice(panel, 'Head', 'Headphones')).toBeFocused()
  await page.keyboard.press('ArrowDown')                                         // 여섯 칸짜리 줄의 바로 아래다
  await expect(choice(panel, 'Head', 'Round')).toBeFocused()
  expect(server.saves).toEqual([])                                               // 옮기기만 해서는 바뀌지 않는다
  await page.keyboard.press('Enter')
  await expect.poll(() => server.saves).toEqual([{ ...MINE, head: 'port' }])
  await page.keyboard.press('Tab')
  await expect(choice(panel, 'Color', 'Blue')).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(choice(panel, 'Face', 'Reviewer')).toBeFocused()
  await page.keyboard.press('Shift+Tab')
  await page.keyboard.press('Shift+Tab')
  await expect(choice(panel, 'Head', 'Round')).toBeFocused()
})

test('Shuffle saves a whole face, and a photo takes its place until a face is picked again', async ({ page }) => {
  const { server, panel, shown } = await openPicker(page)
  await panel.getByRole('button', { name: 'Shuffle' }).click()
  await expect.poll(() => server.saves.length).toBe(1)
  const [mixed] = server.saves
  expect([FACES.has(mixed.icon), FACE_COLORS.has(mixed.color), FACE_HEADS.has(mixed.head)]).toEqual([true, true, true])

  await panel.getByTestId('agent-picture-file').setInputFiles({ name: 'me.png', mimeType: 'image/png', buffer: Buffer.from(PIXEL, 'base64') })
  await expect.poll(() => server.saves.length).toBe(2)
  expect(server.saves[1].image).toMatch(/^data:image\//)
  await expect(panel).toHaveCount(0)
  await expect(page.getByTestId('agent-picture').locator('img.agent-photo')).toBeVisible()

  // 사진 위에서 고른 머리는 얼굴을 고를 때까지 기다린다 - 얼굴 없는 머리만으로는 사진을 걷지 않는다
  await page.getByTestId('agent-picture').click()
  await choice(panel, 'Head', 'Cube').click()
  await expect(choice(panel, 'Head', 'Cube')).toHaveAttribute('aria-pressed', 'true')
  expect(server.saves).toHaveLength(2)
  await choice(panel, 'Face', 'Planner').click()
  await expect.poll(() => server.saves[2]).toEqual({ icon: 'calendar', color: 'white', head: 'cube' })
  await expect(shown).toHaveAttribute('data-head', 'cube')
})
