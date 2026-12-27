// 얼굴이 되는 그림(D549 → D746 → D769) - 개인 에이전트의 캐릭터(dot · Grok Bot · Muse · Duet, D514)와 특화 에이전트의 봇 얼굴은 바탕을 투명하게 지운 그림이라 원으로 깎지 않고, 판 · 테 없이
// 얼굴 칸을 채워 같은 크기로 선다(투명한 여백이 남은 캐릭터는 봇 옆에서 작아 보였다). 둥근 틀은 초점 고리 · 배지 자리만 정한다. 브랜드 마크 · 머리글자의 틀은 둥글지 않다.
// 봇의 눈은 어두운 얼굴판 위에 얹는 벡터라 어느 몸 색 · 역할에서도 읽혀야 한다. 파일의 크기만 재는 것은 tests/governance/test_agent_logos.py 이고, 봇의 몸은 WebP 라 여기서 그려 맞대 본다.
// 그림이 있는 서비스는 연결 id 와 상관없이 그 캐릭터를 쓰고, 그림(<img>)을 못 불러오면 깨진 그림 대신 중립 얼굴이 선다.
// 로스터 · 개요 · 연결은 스텁이다(`agentsTab.js` · `settingsConnectFixtures.js`) - 실제 연결 · 열쇠 · 에이전트는 건드리지 않는다.
import { test, expect } from './nablaTest.js'
import { CLOUD } from './agentHubFixtures.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { openSettings, stubConnect } from './settingsConnectFixtures.js'
import { readFileSync } from 'node:fs'
import { FACES, FACE_COLORS, FACE_HEADS, FACE_ROLES, eyeFit, eyeSeat } from '../src/lib/agentFaces.js'

const ROSTER = [{ id: 'claude-code', name: 'Claude Code', agent_class: 'custom', harness_id: 'claude', runtime: 'cli', engine: { command: 'claude' } }]
const READY = { installed: true, logged_in: true, key: 'not_needed', login_available: true, readiness: { state: 'ready', reason: 'Signed in' } }
// 개요의 줄: Hermes 의 Jason(벤더 마크), 관례와 다른 연결 id 로 붙은 dot(사진), 그림이 없는 서비스의 Scout(머리글자)
const PERSONAL = [
  { id: 'jason', name: 'Jason', service: 'hermes', connection: 'hermes-jason', status: 'active', max_permission: 'edits', last_report_at: null },
  { id: 'work-dot', name: 'Work dot', service: 'dot', connection: 'dot-work', status: 'active', max_permission: 'plan', last_report_at: null },
  { id: 'scout', name: 'Scout', service: 'other', connection: 'scout', status: 'active', max_permission: 'plan', last_report_at: null },
]
const CHARACTERS = [['dot', 'dot-avatar'], ['grok-bot', 'grok-bot-avatar'], ['muse', 'muse-avatar'], ['claude-duet', 'claude-duet']]
const CARDS = CHARACTERS.map(([service, key]) => [service === 'dot' ? 'dot-work' : service, key])          // 홈의 카드 - Work dot 이 dot 의 자리에 선다(D873)
const card = (page, connection) => page.locator(`[data-testid="personal-agent-card"][data-personal-agent="${connection}"]`)
// 모서리 반경을 한 변에 견준 값 - 0.5 이상이면 원이다(`rounded-full` 은 아주 큰 반경, 둥근 사각은 0.2 안팎)
const roundness = (locator) => locator.evaluate((el) => parseFloat(getComputedStyle(el).borderTopLeftRadius) / el.getBoundingClientRect().width)
const plate = (locator) => locator.evaluate((el) => { const css = getComputedStyle(el); return [css.backgroundColor, css.backgroundImage, css.borderTopWidth, css.boxShadow] })
const BARE = ['rgba(0, 0, 0, 0)', 'none', '0px', 'none']
const width = async (locator) => (await locator.boundingBox()).width
const FACE = 48                                                                             // 홈 카드의 그림 칸 한 변(HubCards.jsx)

async function open(page, { roster = ROSTER, faces = {}, theme = null } = {}) {
  await page.setViewportSize({ width: 1400, height: 900 })
  await stubAgentsTab(page, { roster, statuses: Object.fromEntries(roster.map((a) => [a.id, READY])), personalAgents: PERSONAL })
  if (theme) await page.route('**/api/settings', (r) => (r.request().method() === 'GET' ? r.fulfill({ json: { theme, features: { mcp: true } } }) : r.continue()))
  await page.route('**/api/registry/agent-pictures', (r) => r.fulfill({ json: faces }))
  await openAgents(page)
  await expect(page.getByTestId('personal-agents').getByTestId('personal-agent-card')).toHaveCount(PERSONAL.length + CLOUD.length - 1)
}

// 봇 얼굴 하나씩 - 열여섯 역할이 열 가지 몸 색과 열두 가지 머리(D856)를 돌려 쓴다
const COLORS = [...FACE_COLORS.keys()]
const HEADS = [...FACE_HEADS.keys()]
const BOTS = [...FACE_ROLES.keys()].map((icon, i) => ({ id: `bot-${icon}`, name: `Bot ${icon}`, icon, color: COLORS[i % COLORS.length], head: HEADS[i % HEADS.length] }))
const BOT_ROSTER = BOTS.map(({ id, name }) => ({ id, name, agent_class: 'custom', source: 'user', harness_id: 'claude', harness_name: 'Claude Code', runtime: 'cli', engine: { command: 'claude' } }))
const BOT_FACES = Object.fromEntries(BOTS.map(({ id, icon, color, head }) => [id, { icon, color, head }]))
const headUrl = (head, color) => `data:image/webp;base64,${readFileSync(new URL(`../src/assets/agent-heads/${head}-${color}.webp`, import.meta.url)).toString('base64')}`

/** 눈에 보이는 크기 - 거의 투명한 가장자리(알파 40 아래)를 뺀 부분을 감싼 네모의 √(너비 × 높이)를 칸의 한 변에 견준 값이다 */
const filled = (page, urls) => page.evaluate(async (all) => {
  const side = 400
  const out = []
  for (const url of all) {
    const img = Object.assign(new Image(), { src: url })
    await img.decode()
    const ctx = Object.assign(document.createElement('canvas'), { width: side, height: side }).getContext('2d', { willReadFrequently: true })
    ctx.drawImage(img, 0, 0, side, side)
    const { data } = ctx.getImageData(0, 0, side, side)
    let [left, top, right, bottom] = [side, side, -1, -1]
    for (let y = 0; y < side; y += 1) {
      for (let x = 0; x < side; x += 1) {
        if (data[(y * side + x) * 4 + 3] < 40) continue
        left = Math.min(left, x); right = Math.max(right, x); top = Math.min(top, y); bottom = Math.max(bottom, y)
      }
    }
    out.push(Math.sqrt((right - left + 1) * (bottom - top + 1)) / side)
  }
  return out
}, urls)

test('characters stand bare in Agent Hub and fill the face: no plate, no circle cut, a round frame only for the focus ring', async ({ page }) => {
  await open(page)
  for (const [connection, key] of CARDS) {
    const face = card(page, connection).locator('.personal-face')
    const photo = face.locator(`img[data-logo="${key}"]`)
    await expect(photo).toBeVisible()
    expect(await roundness(face), `${connection} frame`).toBeGreaterThanOrEqual(0.5)
    expect(await roundness(photo), `${connection} photo`).toBe(0)                        // 투명 바탕이라 깎지 않는다 - 캐릭터의 윤곽이 그대로 선다
    expect(await plate(face), `${connection} plate`).toEqual(BARE)
    expect(await plate(photo), `${connection} picture`).toEqual(BARE)
    expect([await width(face), await width(photo)], `${connection} fills its face`).toEqual([FACE, FACE])
  }
  for (const connection of ['hermes-jason', 'scout']) {
    const face = card(page, connection).locator('.personal-face')
    expect(await roundness(face), `${connection} frame`).toBeLessThan(0.5)
    expect(await plate(face), `${connection} plate`).toEqual(BARE)
    expect(await width(face), `${connection} face`).toBe(FACE)
  }
  // 옛 Add agent 메뉴의 개인 에이전트 줄(`agents-add-personal-*`)을 재던 부분은 그 메뉴가 New agent 단추 하나로 바뀌면서(D699) 잴 곳이 없어 걷었다
})

test('a character looks as large as the bot faces beside it, whatever the head and the colour of the bot', async ({ page }) => {
  await open(page, { roster: BOT_ROSTER, faces: BOT_FACES })
  await expect(page.locator('.agent-card')).toHaveCount(BOTS.length)
  const drawn = (locator) => locator.evaluate(async (img) => { await img.decode(); return [img.naturalWidth === img.naturalHeight, img.getBoundingClientRect().width] })
  for (const { id, head, color } of BOTS) expect(await drawn(page.locator(`.agent-card[data-agent-id="${id}"] .bot-face > img`)), `${head} ${color}`).toEqual([true, FACE])
  // 처음의 머리(classic)가 자다. 다른 머리는 뿔 · 안테나 · 낮은 상자라 꼴이 달라도 그 앞뒤로만 다르고, 색은 크기를 바꾸지 않는다
  const [usual] = await filled(page, [headUrl('classic', 'white')])
  for (const head of HEADS) {
    const fills = await filled(page, COLORS.map((color) => headUrl(head, color)))
    expect(Math.max(...fills) - Math.min(...fills), `${head}: the ten colours are one size`).toBeLessThan(0.01)
    expect(fills[0] / usual, `${head} beside classic`).toBeGreaterThan(0.87)
    expect(fills[0] / usual, `${head} beside classic`).toBeLessThan(1.05)
  }
  for (const [connection, key] of CARDS) {
    const photo = card(page, connection).locator(`img[data-logo="${key}"]`)
    expect(await drawn(photo), connection).toEqual([true, FACE])
    const [fill] = await filled(page, [await photo.evaluate((img) => img.src)])
    expect(Math.abs(fill / usual - 1), `${connection}: ${fill.toFixed(3)} beside ${usual.toFixed(3)}`).toBeLessThanOrEqual(0.05)
  }
})

test('every face fits the glass of every head, also in the smallest picture', async ({ page }) => {
  // 작은 얼굴일수록 눈을 굵고 크게 그린다 - 가장 큰 배율에서 재면 나머지는 저절로 든다. 몸이 가장 밝은 흰 머리에서 유리를 벗어난 픽셀은 대비가 1.5 아래다
  const [bold, larger] = eyeFit(0)
  const jobs = HEADS.map((head) => ({ head, body: headUrl(head, 'white'), faces: [...FACES].map(([icon, { eyes }]) => ({ icon, eyes, ...eyeSeat({ icon, head }, larger) })) }))
  const seen = await page.evaluate(async ({ jobs, bold }) => {
    const side = 200
    const pixels = async (src) => {
      const img = Object.assign(new Image(), { src })
      await img.decode()
      const ctx = Object.assign(document.createElement('canvas'), { width: side, height: side }).getContext('2d', { willReadFrequently: true })
      ctx.drawImage(img, 0, 0, side, side)
      return ctx.getImageData(0, 0, side, side).data
    }
    const light = (rgb) => [...rgb].map((v) => v / 255).map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)).reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0)
    const rows = []
    for (const { head, body, faces } of jobs) {
      const under = await pixels(body)
      for (const { icon, eyes, at: [x, y], zoom } of faces) {
        const line = eyes.line ? `<path d="${eyes.line}" fill="none" stroke-width="${eyes.weight * bold}"/>` : ''
        const fill = eyes.fill ? `<path d="${eyes.fill}" stroke-width="${(bold - 1) * 6}"/>` : ''
        const ink = await pixels(`data:image/svg+xml;charset=utf-8,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" width="${side}" height="${side}" fill="#000" stroke="#000"
          stroke-linecap="round" stroke-linejoin="round"><g transform="translate(${x} ${y}) scale(${zoom}) translate(-50 -50)">${line}${fill}</g></svg>`)}`)
        let [worst, count] = [Infinity, 0]
        for (let i = 0; i < ink.length; i += 4) {
          if (ink[i + 3] < 200) continue
          count += 1
          worst = Math.min(worst, 1.05 / ((under[i + 3] < 250 ? 1 : light(under.slice(i, i + 3))) + 0.05))
        }
        rows.push({ face: `${icon} in ${head}`, worst, count })
      }
    }
    return rows
  }, { jobs, bold })
  expect(seen).toHaveLength(HEADS.length * FACES.size)
  expect(seen.filter(({ count }) => count < 400), 'faces that are hardly drawn').toEqual([])
  expect(seen.filter(({ worst }) => worst < 2.5), 'faces that leave the glass').toEqual([])
})

for (const theme of ['light', 'dark']) {
  test(`the eyes of every bot face read against the dark screen they sit on (${theme} theme)`, async ({ page }) => {
    await open(page, { roster: BOT_ROSTER, faces: BOT_FACES, theme })
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await expect(page.locator('.agent-card')).toHaveCount(BOTS.length)
    for (const { id, icon, color, head } of BOTS) {
      const bot = page.locator(`.agent-card[data-agent-id="${id}"] .bot-face`)
      await expect(bot).toHaveAttribute('data-face', `${icon} ${color}`)
      await expect(bot).toHaveAttribute('data-head', head)
      // 눈의 모양이 덮는 자리마다 몸 그림의 그 픽셀과 눈의 색을 견준다 - 눈이 얼굴판 밖의 밝은 몸으로 나가도 잡힌다
      const eye = await bot.evaluate(async (el) => {
        const side = 200
        const pixels = async (src) => {
          const img = new Image()
          img.src = src
          await img.decode()
          const ctx = Object.assign(document.createElement('canvas'), { width: side, height: side }).getContext('2d', { willReadFrequently: true })
          ctx.drawImage(img, 0, 0, side, side)
          return ctx.getImageData(0, 0, side, side).data
        }
        const svg = el.querySelector('svg')
        const ink = getComputedStyle(svg).fill
        const shape = svg.cloneNode(true)
        shape.setAttribute('width', side)
        shape.setAttribute('height', side)
        shape.setAttribute('style', 'fill:#000;stroke:#000;stroke-linecap:round;stroke-linejoin:round')
        const [body, eyes] = [await pixels(el.querySelector('img').src), await pixels(`data:image/svg+xml;charset=utf-8,${encodeURIComponent(new XMLSerializer().serializeToString(shape))}`)]
        const light = ([r, g, b]) => [r, g, b].map((v) => v / 255).map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)).reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0)
        const mine = light(ink.match(/[\d.]+/g).map(Number))
        let [worst, count] = [Infinity, 0]
        for (let i = 0; i < eyes.length; i += 4) {
          if (eyes[i + 3] < 200) continue
          count += 1
          if (body[i + 3] < 250) return { ink, worst: 0, count }                         // 눈 밑의 몸이 뚫려 있다
          const under = light(body.slice(i, i + 3))
          worst = Math.min(worst, (Math.max(mine, under) + 0.05) / (Math.min(mine, under) + 0.05))
        }
        return { ink, worst, count }
      })
      expect(eye.count, `${icon}: the eyes are drawn`).toBeGreaterThan(200)
      expect(eye.worst, `${icon} on ${color} ${head}: ${eye.ink} reads ${eye.worst.toFixed(1)}:1`).toBeGreaterThanOrEqual(3)
    }
  })
}

test('an agent on a service with a photo wears that photo on any connection; a service without one shows initials', async ({ page }) => {
  await open(page)
  await expect(card(page, 'dot-work').locator('.personal-face img[data-logo="dot-avatar"]')).toBeVisible()
  await expect(card(page, 'dot-work').locator('[data-logo="monogram"]')).toHaveCount(0)
  await expect(card(page, 'scout').locator('.personal-face [data-logo="monogram"]')).toHaveText('S')
  await expect(card(page, 'hermes-jason').locator('[data-logo="hermes"]')).toHaveCount(1)
})

test('a picture that cannot load leaves the neutral face instead of a broken image, for a photo and for a brand file', async ({ page }) => {
  // 그림 요청만 끊는다 - 개발 서버에서는 자산 주소를 내는 `?url` 모듈도 같은 이름이라, 그것까지 끊으면 앱이 뜨지 않는다
  const lose = (route) => (route.request().resourceType() === 'image' ? route.abort() : route.fallback())
  await page.route('**/*dot-avatar*', lose)
  await page.route('**/*hermes-nous-girl*', lose)
  await open(page)
  await expect(card(page, 'dot-work').locator('[data-logo-lost="dot-avatar"]')).toBeVisible()
  await expect(card(page, 'dot-work').locator('img[data-logo="dot-avatar"]')).toHaveCount(0)
  await expect(card(page, 'hermes-jason').locator('[data-logo-lost="hermes"]')).toBeVisible()
  await expect(card(page, 'hermes-jason').locator('img')).toHaveCount(0)
  await expect(card(page, 'grok-bot').locator('img[data-logo="grok-bot-avatar"]')).toBeVisible()        // 다른 사진은 그대로다
})

// 그림을 못 불러온 자리가 다른 키로 갔다 돌아오면 다시 시도하는 시험(Codex #331 1회차 P2)은 Chat 의 에이전트 고르기 단추로 쟀다 - 그 단추는 Nabla 의 Chat 화면과 함께 걷었다(D654)

test('Providers draws a bot as its bare character and a brand as its bare mark at the same size, neither in a frame', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 1000 })
  await stubConnect(page)
  const dialog = await openSettings(page)
  await dialog.getByTestId('connect-add').click()
  const entry = (id) => dialog.getByTestId(`connect-pick-bot-${id}`).or(dialog.getByTestId(`connect-tile-bot-${id}`))   // 이어진 봇은 목록의 줄, 아니면 더하기 칸의 타일이다
  // 그림의 칸 - 둥근 칸이 자르던 틀을 걷었다(D769). 판 · 테 · 깎인 모서리가 없고 넘친 것을 감추지도 않는다
  const frameOf = (mark) => mark.locator('xpath=..')
  const unframed = async (frame, name) => {
    expect(await plate(frame), `${name} plate`).toEqual(BARE)
    expect(await roundness(frame), `${name} frame`).toBe(0)
    expect(await frame.evaluate((el) => getComputedStyle(el).overflow), `${name} is not clipped`).toBe('visible')
  }
  for (const [id, key] of CHARACTERS) {
    const photo = entry(id).locator(`img[data-logo="${key}"]`)
    await expect(photo).toBeVisible()
    await unframed(frameOf(photo), id)
    expect(await roundness(photo), `${id} keeps its own outline`).toBe(0)
    expect(await width(photo), `${id} fills its face`).toBe(await width(frameOf(photo)))
  }
  await expect(entry('cue')).toHaveCount(0)
  const other = entry('other').locator('svg').first()
  await expect(other).toBeVisible()
  await unframed(frameOf(other), 'other')
  // 회사의 마크도 캐릭터와 같은 칸에서 눈에 보이는 크기가 같다(D813) - 별처럼 칸을 꽉 채우는 파일은 매니페스트의 `scale`(Claude 는 0.93)만큼 작게 선다
  const brand = dialog.getByTestId('connect-tile-key-ANTHROPIC_API_KEY').or(dialog.getByTestId('connect-pick-key-ANTHROPIC_API_KEY')).locator('[data-logo="claude"]')
  await expect(brand).toBeVisible()
  await unframed(frameOf(brand), 'Claude')
  expect(await width(brand)).toBeCloseTo((await width(frameOf(brand))) * 0.93, 0)
})
