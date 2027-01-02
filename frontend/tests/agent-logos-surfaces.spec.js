// 에이전트 · 봇 · 제공자의 실제 로고가 주요 화면에 정말 뜨는가 — `assets/agent-logos/MANIFEST.json` 의 모든 로고를 Agent Hub 한 화면에 올려 밝은 판 · 어두운 판에서
// (1) 그림이 로드되고 (2) 아바타 틀 위에서 보이며(틀 바탕과 다른 픽셀의 비율 - 어두운 판의 검정 마크처럼 사라지는 로고를 잡는다) (3) 접근성 규칙(장식은 숨기고 홀로 서면 이름이 있다)을
// 지키고 (4) 바깥 주소를 한 번도 부르지 않는 것을 잰다. 같은 잣대로 개인 에이전트 · 팀 카드 · Settings › Connections · 에이전트 카탈로그 · Studio 캔버스 · Chat 픽커를 훑는다.
// 그림 파일이 정말 그 로고의 것인지는 로고 키(`data-logo`)에 더해 **그려진 그림의 지문**을 매니페스트가 적은 파일과 맞대어 본다(Agent Hub 카드 · Chat 답의 화자). Chat 의 화자는 그 답의 머리줄
// (`assistant-turn` › `turn-header`) 안에서만 찾는다 — 문서 전체에서 찾으면 열린 Agent 픽커의 줄로도 통과한다(#237 리뷰).
// 로고 한 장 한 장의 해시 · 출처 · 지도는 tests/governance/test_agent_logos.py 와 tests/surface/test_agent_logo_map.py 가 잰다 — 여기는 "화면에 실제로 보이는가" 다.
//
// API 는 스텁이거나 격리 mock 인스턴스(Studio 한 시험)다 — 실제 CLI · 로그인 · 모델 호출은 없다. 그림은 `testInfo.attach` 로 남기고, `NABLA_LOGO_SCREENSHOTS=<폴더>` 를 주면 그 폴더에도
// 쓴다(레포에는 쓰지 않는다).
import { test, expect } from './nablaTest.js'
import { createHash } from 'node:crypto'
import { readFileSync, mkdirSync, writeFileSync } from 'node:fs'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { CONNECTIONS, JASON, ROSTER as HUB_ROSTER, TEAMS, stubTeams } from './agentHubFixtures.js'
import { openAgentTeams, showHubCard } from './agentHub.js'
import { CATALOG as CONNECT_CATALOG, CURSOR, openSettings, stubConnect } from './settingsConnectFixtures.js'
import { openStudioTeam } from './studio.js'
import { removeTeam } from './cleanup.js'
import { openConnectAdvanced, openConnectAgents } from './frame.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const read = (rel) => JSON.parse(readFileSync(new URL(rel, import.meta.url), 'utf8'))
const MANIFEST = read('../src/assets/agent-logos/MANIFEST.json')
const CATALOG = read('../../registry/harnesses.json').harnesses.filter((r) => r && r.id)
const THEMES = ['light', 'dark']
// 틀(40px) 가운데 60% 에서 틀 바탕과 다른 픽셀이 이만큼은 있어야 "보인다". 가장 옅은 마크도 이 위다 — 2026-10-25 에 잰 가장 낮은 값이 0.18(어두운 판의 omp), 사라진 마크는 0.002 였다.
const MIN_INK = 0.08

// ── 그려진 그림이 매니페스트의 그 파일인가 ─────────────────────────────────────────
// Vite 는 4KB 보다 작은 그림을 `data:` 주소로 인라인한다(개발 서버도 — `"` 를 `'` 로 바꾸고 `<` 를 `%3c` 로 적는다). 그래서 화면이 쥔 바이트는 파일의 바이트와 다를 수 있다.
// SVG 는 공백을 걷고 따옴표를 맞춘 글자의 SHA-256 으로, PNG 는 바이트의 SHA-256 으로 맞댄다 — 다른 파일이면 다르다는 것만 잰다.
const sha256 = (text) => createHash('sha256').update(text).digest('hex')
const canonSvg = (text) => text.replace(/\s+/g, '').replace(/"/g, "'")
const LOGO_DIR = new URL('../src/assets/agent-logos/', import.meta.url)
/** 매니페스트가 한 로고에 적은 파일들이 화면에서 보여야 하는 모습 — 정렬한 지문 목록 */
const expectedPictures = (key) => Object.entries(MANIFEST.logos[key].sha256)
  .map(([rel, hash]) => (rel.endsWith('.svg') ? sha256(canonSvg(readFileSync(new URL(rel, LOGO_DIR), 'utf8'))) : hash))
  .sort()
/** `[data-logo]` 칸 안의 `<img>`(하나이거나 판마다 하나씩인 짝)가 실제로 쥔 그림의 지문 목록 — 위와 같은 규칙으로 센다 */
const drawnPictures = (mark) => mark.evaluate(async (el) => {
  const hex = (buf) => [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, '0')).join('')
  const out = []
  for (const img of el.tagName === 'IMG' ? [el] : el.querySelectorAll('img')) {
    await img.decode()                                         // 그림이 뜨기 전에는 `currentSrc` 가 비어 그림 대신 이 페이지를 읽는다
    const res = await fetch(img.currentSrc)
    out.push((res.headers.get('content-type') || '').includes('svg')
      ? hex(await crypto.subtle.digest('SHA-256', new TextEncoder().encode((await res.text()).replace(/\s+/g, '').replace(/"/g, "'"))))
      : hex(await crypto.subtle.digest('SHA-256', await res.arrayBuffer())))
  }
  return out.sort()
})

// 판의 정본은 서버 설정의 `theme` 이다(localStorage 는 첫 그림의 사본) — 설정 응답의 판을 바꾼다. 나중에 건 route 가 먼저 받으므로 `stubAgentsTab`(그것도 설정을
// 가짜로 답한다) 뒤에 건다 - 앞에 걸면 그 스텁이 판 없는 설정으로 답해 어두운 판 시험이 밝은 판을 잰다. 그 스텁이 켜던 기능(mcp · Del)은 여기서도 켠다(agent-logos.spec.js 와 같다)
async function useTheme(page, theme) {
  await page.route('**/api/settings', async (r) => {
    if (r.request().method() !== 'GET') return r.continue()
    const res = await r.fetch()
    const body = await res.json()
    return r.fulfill({
      response: res,
      json: { ...body, theme, features: { ...(body.features || {}), mcp: true, del: true }, design_assistant: { ...(body.design_assistant || {}), enabled: true } },
    })
  })
}

// 앱의 주소(localhost · 127.0.0.1)와 data: · blob: 밖으로 나가는 요청은 외부다 — 로고는 번들의 파일이라 하나도 없어야 한다
function watchExternal(page) {
  const external = []
  page.on('request', (r) => {
    const u = new URL(r.url())
    if (/^https?:$/.test(u.protocol) && !['localhost', '127.0.0.1'].includes(u.hostname)) external.push(r.url())
  })
  return external
}

/** 그림이 다 로드될 때까지(최대 10초) — 인라인 data: 그림도 DOM 에 들어간 직후에는 `complete` 가 거짓일 수 있다 */
const settle = (page) => page.waitForFunction(() => [...document.querySelectorAll('[data-logo] img, img[data-logo]')].every((i) => i.complete), null, { timeout: 10_000 })

/** 문서의 `[data-logo]` 하나하나 — 보이는가 · 보조기기에서 숨었는가(자기나 조상이 aria-hidden) · 이름이 있는가(자기 role=img · alt, 또는 이름 붙은 조상 role=img) · 그림이 로드됐는가 */
async function auditLogos(page, scope = null) {
  await settle(page)
  return page.evaluate((selector) => {
    const root = selector ? document.querySelector(selector) : document
    const named = (n) => n.getAttribute('role') === 'img' && (n.getAttribute('aria-label') || '').trim() !== ''
    return [...root.querySelectorAll('[data-logo]')].map((el) => {
      const r = el.getBoundingClientRect()
      const shown = r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== 'hidden'
      let hidden = false
      for (let n = el; n && !hidden; n = n.parentElement) hidden = n.getAttribute('aria-hidden') === 'true'
      let ancestorNamed = false
      for (let n = el.parentElement; n && !ancestorNamed; n = n.parentElement) ancestorNamed = named(n)
      const imgs = [...(el.tagName === 'IMG' ? [el] : el.querySelectorAll('img'))].filter((i) => i.getBoundingClientRect().width > 0)
      return {
        logo: el.getAttribute('data-logo'), shown, hidden, ancestorNamed,
        named: named(el) || (el.tagName === 'IMG' && (el.getAttribute('alt') || '').trim() !== ''),
        imgs: imgs.length, loaded: imgs.every((i) => i.complete && i.naturalWidth > 0), size: [Math.round(r.width), Math.round(r.height)],
        owner: el.closest('[data-agent-id]')?.getAttribute('data-agent-id') || el.closest('[data-personal-agent]')?.getAttribute('data-personal-agent') || null,
      }
    })
  }, scope)
}

/** 모든 보이는 로고가 장식이거나 이름이 있고, 그림이 전부 로드됐다 */
function expectAccessibleAndLoaded(audit, where) {
  const shown = audit.filter((l) => l.shown)
  expect(shown.length, `${where}: no logo on the screen`).toBeGreaterThan(0)
  expect(shown.filter((l) => !(l.hidden || l.named || l.ancestorNamed)), `${where}: logos that are neither decorative nor named`).toEqual([])
  expect(shown.filter((l) => l.imgs > 0 && !l.loaded), `${where}: pictures that did not load`).toEqual([])
}

/** 아바타 틀(대략 40px) 한 장을 찍어 가운데 60% 에서 틀 바탕(왼쪽 가장자리 안쪽)과 다른 픽셀의 비율을 잰다 — 브라우저의 canvas 로 센다(PNG 해독기를 들이지 않는다).
 *  `back` 을 주면 그 색을 바탕으로 잰다 - 판 없이 페이지 면에 바로 선 얼굴(D746)은 왼쪽 안쪽에도 그림이 닿을 수 있다 */
const inkRatio = async (page, frame, back = null) => (await inkStats(page, frame, back)).ratio

/** `inkRatio` 의 셈 - 잉크(바탕과 다른 픽셀)의 비율 `ratio` 와 그 잉크의 평균 밝기 `tone`(세 채널 평균, 0 ~ 255 - 잉크가 없으면 null). `tone` 은 얼굴이 밝은
 *  그림인지 어두운 그림인지 잰다(D746 7 - 어두운 판의 Grok Bot 은 흰 얼굴이다) */
async function inkStats(page, frame, back = null) {
  const png = await frame.screenshot()
  return page.evaluate(async ([b64, given]) => {
    const img = new Image()
    img.src = `data:image/png;base64,${b64}`
    await img.decode()
    const c = document.createElement('canvas')
    c.width = img.width
    c.height = img.height
    const ctx = c.getContext('2d', { willReadFrequently: true })
    ctx.drawImage(img, 0, 0)
    const { data, width, height } = ctx.getImageData(0, 0, img.width, img.height)
    const at = (x, y) => { const i = (y * width + x) * 4; return [data[i], data[i + 1], data[i + 2]] }
    const bg = given || at(Math.round(width * 0.09), Math.round(height / 2))
    let ink = 0
    let total = 0
    let tone = 0
    for (let y = Math.round(height * 0.2); y < Math.round(height * 0.8); y++) {
      for (let x = Math.round(width * 0.2); x < Math.round(width * 0.8); x++) {
        const p = at(x, y)
        total += 1
        if (Math.abs(p[0] - bg[0]) + Math.abs(p[1] - bg[1]) + Math.abs(p[2] - bg[2]) > 60) {
          ink += 1
          tone += (p[0] + p[1] + p[2]) / 3
        }
      }
    }
    return { ratio: ink / total, tone: ink ? tone / ink : null }
  }, [png.toString('base64'), back])
}

/** 얼굴 한 장의 왼쪽 위 모서리 바로 안(1px, 1px)에 실제로 그려진 색 — 얼굴 뒤에 판이나 그림의 흰 바탕이 남지 않았는지 잰다(D746) */
async function cornerColor(page, frame) {
  const png = await frame.screenshot()
  return page.evaluate(async (b64) => {
    const img = new Image()
    img.src = `data:image/png;base64,${b64}`
    await img.decode()
    const c = document.createElement('canvas')
    c.width = img.width
    c.height = img.height
    const ctx = c.getContext('2d', { willReadFrequently: true })
    ctx.drawImage(img, 0, 0)
    return [...ctx.getImageData(1, 1, 1, 1).data.slice(0, 3)]
  }, png.toString('base64'))
}

async function keep(page, testInfo, name, extra = null) {
  const body = await page.screenshot()
  await testInfo.attach(name, { body, contentType: 'image/png' })
  const dir = process.env.NABLA_LOGO_SCREENSHOTS
  if (dir) {
    mkdirSync(dir, { recursive: true })
    writeFileSync(`${dir}/${name}.png`, body)
    if (extra) writeFileSync(`${dir}/${name}.json`, JSON.stringify(extra, null, 1))        // 틀 위의 잉크 비율표 같은 숫자
  }
}

// ── 1. 매니페스트의 모든 로고 — Agent Hub 카드 ─────────────────────────────────────
const NAME = (key) => MANIFEST.logos[key].name
const harnessFor = (key) => CATALOG.find((r) => MANIFEST.ids.harness[r.id] === key)?.id
// 하네스로 닿을 수 없는 로고는 API 에이전트의 엔진 모델로 닿는다(제공자 마크)
const VIA_MODEL = { claude: ['anthropic', 'claude-opus-4'], ollama: ['openai_compat', 'llama3.2'], openrouter: ['openai_compat', 'openrouter/auto'], sakana: ['openai_compat', 'sakana-fugu'] }
// 이 PC 의 모델로 도는 에이전트 - 서버가 `on_local_model` 와 그 모델의 이름(`local_model`)으로 알린다. 갈래를 아는 이름이면 그 모델의 로고이고(D810), 모르면 서버 그림이다(D768)
const LOCAL_MODEL = { 'local-models': 'my-own-model', cohere: 'command-r:35b', bytedance: 'seed-oss-36b', upstage: 'solar-pro' }
const localModelFor = (key) => LOCAL_MODEL[key] || Object.keys(MANIFEST.ids.model).find((family) => MANIFEST.ids.model[family] === key)
// 에이전트 카드로는 닿지 않는 로고 — 클라우드 개인 에이전트의 얼굴(소유자가 고른 아바타 셋 · Claude Duet 의 앱 아이콘)과 Apps 카탈로그 앱의 마크는 아래 시험과 apps 스펙이, 전문 도구의 마크(D843)는
// tests/governance/test_agent_logos.py 와 agent-logos.spec.js 가 잰다
// API 키에만 쓰는 마크 중 Perplexity 와 TypeSafe 는 decision-screens.spec.js 가, Artificial Analysis 는 아래 Settings › API keys 시험이 잰다.
const PERSONAL_ONLY = new Set(['dot-avatar', 'grok-bot-avatar', 'muse-avatar', 'claude-duet',
  'perplexity', 'typesafe', 'artificial-analysis',
  ...[...Object.values(MANIFEST.ids.app), ...Object.values(MANIFEST.ids.tool)].filter((key) => !harnessFor(key) && !localModelFor(key))])

function galleryRoster() {
  const agents = []
  for (const key of Object.keys(MANIFEST.logos)) {
    if (PERSONAL_ONLY.has(key)) continue
    const hid = harnessFor(key)
    if (hid) agents.push({ id: `gal-${key}`, name: NAME(key), harness_id: hid, runtime: 'cli', engine: { command: hid } })
    else if (VIA_MODEL[key]) {
      agents.push({ id: `gal-${key}`, name: NAME(key), harness_id: null, runtime: VIA_MODEL[key][0], engine: { model_id: 'custom-endpoint', model: VIA_MODEL[key][1] } })
    } else if (localModelFor(key)) {
      agents.push({ id: `gal-${key}`, name: NAME(key), harness_id: null, runtime: 'openai_compat', on_local_model: true, local_model: localModelFor(key), engine: { model_id: 'custom-endpoint' } })
    } else throw new Error(`logo '${key}' has no harness, provider or local model path in this spec — add one to VIA_MODEL`)
  }
  return agents
}

for (const theme of THEMES) {
  test(`every logo in the manifest shows on an Agent Hub card, loaded, named and legible (${theme} theme)`, async ({ page }, testInfo) => {
    test.setTimeout(180_000)
    const external = watchExternal(page)
    const roster = galleryRoster()
    expect(roster.length).toBeGreaterThanOrEqual(52)
    await page.setViewportSize({ width: 1500, height: 2800 })
    await stubAgentsTab(page, { roster })
    await useTheme(page, theme)
    await openAgents(page)
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await expect(page.locator('.agent-card').first()).toBeVisible({ timeout: 30_000 })             // 서버를 갓 띄운 첫 읽기는 느리다
    await showHubCard(page, 'agent-list', page.locator(`.agent-card[data-agent-id="${roster.at(-1).id}"]`))
    await expect(page.locator('.agent-card')).toHaveCount(roster.length)

    for (const a of roster) {
      const key = a.id.slice(4)
      const mark = page.locator(`.agent-card[data-agent-id="${a.id}"] .agent-face [data-logo]`)
      await expect(mark, `${a.name} should show its own logo`).toHaveCount(1)
      await expect(mark, `${a.name} should show its own logo`).toHaveAttribute('data-logo', key)
      // 그림이 로드된 것만으로는 옛 파일이 남아도 통과한다 — 그려진 그림이 매니페스트가 적은 바로 그 파일(짝이면 둘 다)인지 잰다
      if (['pair', 'color', 'png'].includes(MANIFEST.logos[key].tone)) {
        expect(await drawnPictures(mark), `${a.name}: the pictures drawn for ${key}`).toEqual(expectedPictures(key))
      }
    }
    expectAccessibleAndLoaded(await auditLogos(page), 'Agent Hub cards')

    const ink = {}
    // D524 - 카드의 로고는 틀 없이 카드 면에 놓인다. 잉크는 그 얼굴 칸(`.agent-face`)에서 잰다 - 판마다 카드 면 위에서 보여야 한다
    for (const a of roster) ink[a.id.slice(4)] = Number((await inkRatio(page, page.locator(`.agent-card[data-agent-id="${a.id}"] .agent-face`))).toFixed(3))
    await testInfo.attach(`ink-${theme}.json`, { body: JSON.stringify(ink, null, 1), contentType: 'application/json' })
    expect(Object.entries(ink).filter(([, v]) => v < MIN_INK), `logos that vanish on the ${theme} card (ink ratio < ${MIN_INK})`).toEqual([])

    await keep(page, testInfo, `agent-hub-all-logos-${theme}`, ink)
    expect(external, 'no logo may be fetched from the network').toEqual([])
  })
}

// ── 2. 개인 에이전트 — Grok Bot · dot · Muse · Claude Duet · Jason ─────────────────────────
const PERSONAL_FACES = { 'hermes-jason': 'hermes', 'grok-bot': 'grok-bot-avatar', dot: 'dot-avatar', muse: 'muse-avatar', 'claude-duet': 'claude-duet' }
// 얼굴(D746 - D524 의 얼굴 판을 걷었다) - 다섯 얼굴이 모두 판 · 테 없이 페이지 면에 바로 놓인다. 소유자 그림(dot · Grok Bot · Muse)은 흰 바탕을 투명하게 지운 PNG 이고
// Claude Duet 의 앱 아이콘은 제 흰 둥근 사각이 그림이라 모서리 밖은 비었다 - 그래서 얼굴 칸의 왼쪽 위 모서리에 그려진 색이 다섯 얼굴 모두 페이지 면이다.
// 잉크는 페이지 면을 바탕으로 잰다. 어두운 판에서 사진은 윤곽의 옅은 빛을 두르고(index.css 의 `img[data-logo-photo]`), 몸통이 검은 Grok Bot(매니페스트 `flip: dark`)은
// 색을 뒤집어 흰 얼굴로 선다(D746 7, 2026-12-14 소유자 결정). 밝은 판의 사진에는 어떤 필터도 없다 - 전과 같은 그림이다
const rgbOf = (css) => css.match(/\d+/g).slice(0, 3).map(Number)
// 이어진 모습을 잰다 - 잇지 않은 비서의 얼굴은 흐리다(D873)
const LINKED = Object.keys(PERSONAL_FACES).filter((id) => id !== JASON.connection)
const LINKED_ROWS = LINKED.map((id) => ({ ...JASON, id, name: id, service: id, connection: id, registered: true }))
const LINKS = {
  connections: LINKED.map((id) => ({ ...CONNECTIONS.connections[0], id, service: id, tenant: id })),
  remote: { configured: true, url: 'https://mcp.nablanous.com/mcp', source: 'oauth', oauth_connections: LINKED },
}

for (const theme of THEMES) {
  test(`personal agents carry their own faces bare on the page, with no plate, edge or white square: Grok Bot, dot, Muse, Claude Duet and Jason (${theme} theme)`, async ({ page }, testInfo) => {
    const external = watchExternal(page)
    await page.setViewportSize({ width: 1400, height: 1000 })
    await stubAgentsTab(page, { roster: HUB_ROSTER.slice(0, 2), personalAgents: [JASON, ...LINKED_ROWS], connections: LINKS })
    await useTheme(page, theme)
    await openAgents(page)
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    const section = page.getByTestId('personal-agents')
    await expect(section).toBeVisible()
    await page.mouse.move(0, 0)                                                            // 포인터가 카드 위에 머물지 않게
    const pageBg = rgbOf(await page.getByTestId('agent-hub').evaluate((el) => getComputedStyle(el).backgroundColor))
    const ink = {}
    for (const [connection, logo] of Object.entries(PERSONAL_FACES)) {
      const card = page.locator(`[data-testid="personal-agent-card"][data-personal-agent="${connection}"]`)
      const face = card.locator('.agent-face')
      await expect(face.locator('[data-logo]'), `${connection} face`).toHaveAttribute('data-logo', logo)
      await expect(face, `${connection} is a personal face`).toHaveClass(/\bpersonal-face\b/)
      await expect(card.locator('.agent-avatar'), `${connection} keeps no old frame`).toHaveCount(0)
      expect(await face.evaluate((el) => [getComputedStyle(el).boxShadow, getComputedStyle(el).borderTopWidth, getComputedStyle(el).backgroundColor]), `${connection} has no plate or edge`)
        .toEqual(['none', '0px', 'rgba(0, 0, 0, 0)'])
      const tile = card.locator('.hub-card-face')
      expect(await tile.evaluate((el) => [getComputedStyle(el).backgroundColor, getComputedStyle(el).borderTopWidth, getComputedStyle(el).boxShadow]), `${connection} tile`)
        .toEqual(['rgba(0, 0, 0, 0)', '0px', 'none'])
      const corner = await cornerColor(page, face)
      expect(corner.every((v, i) => Math.abs(v - pageBg[i]) <= 3), `${connection} corner ${corner} is the ${theme} page ${pageBg}, not a plate or a white square`).toBe(true)
      const stats = await inkStats(page, face, pageBg)
      ink[connection] = Number(stats.ratio.toFixed(3))
      expect(ink[connection], `${connection} is visible on the ${theme} page`).toBeGreaterThanOrEqual(MIN_INK)
      const entry = MANIFEST.logos[logo]
      if (entry.fill) {
        const filter = await face.locator('img[data-logo-photo]').evaluate((el) => getComputedStyle(el).filter)
        if (theme === 'light') expect(filter, `${connection} is drawn as is on the light page`).toBe('none')
        else if (entry.flip === 'dark') expect(filter, `${connection} is drawn inverted on the dark page`).toMatch(/^invert\((1|100%)?\) hue-rotate\(180deg\)$/)     // 빌드의 CSS 압축은 `invert()` 로 줄인다
        else expect(filter, `${connection} keeps only its outline glow on the dark page`).toMatch(/^drop-shadow\(/)
      }
      // 검은 몸통의 사진(`flip: dark` - Grok Bot)은 어두운 판에서 밝은 얼굴이고(잉크의 평균 밝기), 밝은 판에서는 전처럼 검은 구체다
      if (entry.flip === 'dark') {
        if (theme === 'dark') expect(stats.tone, `${connection} is a light face on the dark page`).toBeGreaterThanOrEqual(200)
        else expect(stats.tone, `${connection} stays a black orb on the light page`).toBeLessThanOrEqual(60)
      }
    }
    await testInfo.attach(`personal-ink-${theme}.json`, { body: JSON.stringify(ink, null, 1), contentType: 'application/json' })
    expectAccessibleAndLoaded(await auditLogos(page, '[data-testid="personal-agents"]'), 'personal agents')
    await section.scrollIntoViewIfNeeded()
    await keep(page, testInfo, `personal-agents-${theme}`)
    expect(external).toEqual([])
  })
}

// ── 3. 팀 카드 — 멤버 얼굴을 원 자리에 앉힌 팀 아이콘(D739) ──────────────────────────
test('the team card seats up to four member faces in its icon, with no count chip', async ({ page }, testInfo) => {
  const external = watchExternal(page)
  await page.setViewportSize({ width: 1400, height: 1000 })
  await stubAgentsTab(page, { roster: HUB_ROSTER })
  await stubTeams(page, TEAMS)
  await page.goto('/')
  await openAgentTeams(page)
  const faces = (id) => page.locator(`[data-testid="team-row"][data-team-id="${id}"] [data-logo]`)
  // 연구 팀: antigravity → claude-code → codex / 팬아웃 팀: grok → claude-code · kimi → cursor (60px 아이콘은 넷까지 리드부터 앉히고 `+n` 칩이 없다 - D739).
  // Claude Code 의 얼굴은 Claude 마크다(D769). 로스터가 도착하기 전의 첫 그림은 agent_ref 를 카탈로그 id 로 시도한 얼굴이라 도착한 뒤의 얼굴을 기다린다
  const logos = (id) => faces(id).evaluateAll((els) => els.map((e) => e.getAttribute('data-logo')))
  await expect(faces('research-scan')).toHaveCount(3)
  await expect.poll(() => logos('research-scan')).toEqual(['antigravity', 'claude', 'openai'])     // Codex 의 얼굴은 OpenAI 마크다
  await expect.poll(async () => await logos('daily-digest')).toEqual(['grok', 'claude', 'kimi', 'cursor'])
  await expect(page.locator('[data-testid="team-row"][data-team-id="daily-digest"] .chip')).toHaveCount(0)
  expectAccessibleAndLoaded(await auditLogos(page, '[data-testid="agent-teams-section"]'), 'team cards')
  await keep(page, testInfo, 'agent-teams-light')
  expect(external).toEqual([])
})

// ── 4. Providers · Settings › API keys — 구독 · API 키 · 봇 ─────────────────────────────────
const SUBS = { claude: 'claude', chatgpt: 'openai', grok: 'grok', copilot: 'copilot', kimi: 'kimi', cursor: 'cursor', deepseek: 'deepseek', antigravity: 'antigravity', opencode: 'opencode', hermes: 'hermes' }
const MORE = ['aider', 'goose', 'rovo']                     // 구독 표에 없는 코딩 에이전트의 작은 타일(D862)
const KEYS = { ANTHROPIC_API_KEY: 'claude', OPENAI_API_KEY: 'openai', GEMINI_API_KEY: 'gemini', XAI_API_KEY: 'grok', DEEPSEEK_API_KEY: 'deepseek' }
const BOTS = { 'grok-bot': 'grok-bot-avatar', muse: 'muse-avatar', 'claude-duet': 'claude-duet', dot: 'dot-avatar', gemini: 'gemini' }

for (const theme of THEMES) {
  test(`Providers and API keys show the real mark on every subscription, API key and bot (${theme} theme)`, async ({ page }, testInfo) => {
    const external = watchExternal(page)
    await page.setViewportSize({ width: 1300, height: 1500 })
    // Cursor 의 줄은 옛 Cursor CLI 가 있는 PC 에만 선다(D862) - 그 PC 로 재서 줄이 제 마크를 단 것까지 본다
    await stubConnect(page, { theme, catalog: { ...CONNECT_CATALOG, installed: [...CONNECT_CATALOG.installed, CURSOR] } })
    // 구독 · 개인 에이전트 · API 키는 Agent Hub › Providers, API 키는 Settings › API keys 에도 있다(D670)
    const section = await openSettings(page)
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    // 이어진 것은 왼쪽 목록의 줄, 아직인 것은 더하기 칸의 타일이다(D760) - 더하기 칸을 열면 둘이 한 화면에 선다
    await section.getByTestId('connect-add').click()
    const entry = (id) => section.getByTestId(`connect-pick-${id}`).or(section.getByTestId(`connect-tile-${id}`))
    const one = (id) => entry(id).locator('[data-logo]')
    for (const [id, logo] of Object.entries(SUBS)) await expect(one(`sub-${id}`), `subscription ${id}`).toHaveAttribute('data-logo', logo)
    for (const id of MORE) await expect(one(`more-${id}`), `coding agent ${id}`).toHaveAttribute('data-logo', MANIFEST.ids.harness[id])
    for (const [id, logo] of Object.entries(BOTS)) await expect(one(`bot-${id}`), `bot ${id}`).toHaveAttribute('data-logo', logo)
    // DeepSeek 의 키는 Providers 에 제 줄이 없다 - 그 키로 도는 하네스의 줄(`sub-deepseek`)이 선다(D880)
    for (const [env, logo] of Object.entries(KEYS).filter(([name]) => name !== 'DEEPSEEK_API_KEY')) await expect(one(`key-${env}`), `API key ${env}`).toHaveAttribute('data-logo', logo)
    // 마크가 없는 범용 봇은 사람들 아이콘이다
    await expect(one('bot-other')).toHaveCount(0)
    await expect(entry('bot-other').locator('svg').first()).toBeVisible()
    expectAccessibleAndLoaded(await auditLogos(page, '[data-testid="agent-hub-connect"]'), 'Agent Hub › Providers')
    await keep(page, testInfo, `settings-connections-${theme}`)
    const keys = await openSettings(page, 'keys')
    const key = (testId) => keys.getByTestId(testId).locator('[data-logo]')
    for (const [env, logo] of Object.entries(KEYS)) await expect(key(`connect-key-${env}`), `API key ${env}`).toHaveAttribute('data-logo', logo)
    await expect(key('connect-key-AA_API_KEY')).toHaveAttribute('data-logo', 'artificial-analysis')
    expectAccessibleAndLoaded(await auditLogos(page, '[data-testid="settings-api-keys"]'), 'Settings › API keys')
    expect(external).toEqual([])
  })
}

// ── 5. 에이전트 카탈로그 — 하네스 카탈로그의 모든 행 ───────────────────────────────
test('the agent catalog shows a logo for every harness in the catalog', async ({ page }, testInfo) => {
  const external = watchExternal(page)
  await page.setViewportSize({ width: 1300, height: 3600 })
  const available = CATALOG.map((r) => ({ id: r.id, name: r.name, install: null, wsl_install: null, website: `https://docs.example.test/${r.id}`, note: null }))
  await page.route('**/api/agent-catalog**', (route) => route.fulfill({ json: { installed: [], available, distros: [], errors: [] } }))
  await page.goto('/')
  await openConnectAdvanced(await openConnectAgents(page))          // D670 - 설치된 도구는 Agent Hub › Providers › Advanced 다
  const catalog = page.getByTestId('agent-catalog')
  await expect(catalog.getByTestId('available-agent')).toHaveCount(CATALOG.length)
  const rows = catalog.getByTestId('available-agent')
  for (let i = 0; i < CATALOG.length; i += 1) {
    const mark = rows.nth(i).locator('[data-logo]')
    await expect(mark, CATALOG[i].id).toHaveCount(1)
    await expect(mark, CATALOG[i].id).toHaveAttribute('data-logo', MANIFEST.ids.harness[CATALOG[i].id])
  }
  expectAccessibleAndLoaded(await auditLogos(page, '[data-testid="agent-catalog"]'), 'agent catalog')
  await keep(page, testInfo, 'agent-catalog-light')
  expect(external).toEqual([])
})

// ── 6. Studio 캔버스 — 로스터 에이전트마다 노드 하나 ───────────────────────────────
// 격리 mock 인스턴스의 로스터(레포의 `registry/roster/*.json`)로 팀을 만든다 — 서버 조인(`harness_id`)이 실제로 붙은 얼굴이다.
const ROSTER_FACES = { agy: 'antigravity', claude: 'claude', codex: 'openai', cursor: 'cursor', 'deepseek-v4-flash': 'deepseek', grok: 'grok', hermes: 'hermes', kimi: 'kimi', opencode: 'opencode' }

test('Studio canvas nodes wear the real face of the agent they run', async ({ page, request }, testInfo) => {
  test.setTimeout(120_000)
  const external = watchExternal(page)
  const id = `logos_${Math.random().toString(36).slice(2, 8)}`
  const refs = Object.keys(ROSTER_FACES)
  const team = {
    meta: { id, name: `Logos ${id}`, version: 1, status: 'draft' },
    graph: {
      nodes: refs.map((ref) => ({ id: `n-${ref}`, agent_ref: ref, role_prompt: `Act as ${ref}`, role: { title: ref } })),
      edges: refs.slice(1).map((ref, i) => ({ from: `n-${refs[i]}`, to: `n-${ref}`, transfer: { mode: 'relay', payload: 'full' } })),
      parallel_groups: [], final_output: `n-${refs[refs.length - 1]}`,
    },
    policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
  }
  const made = await request.post(`${API}/api/structures`, { data: team })
  expect(made.ok(), `could not create the fixture team: ${made.status()}`).toBeTruthy()
  try {
    await page.setViewportSize({ width: 1500, height: 1100 })
    await page.goto('/')
    await openAgentTeams(page)
    await openStudioTeam(page, { label: `Logos ${id}` })
    await expect(page.locator('.react-flow__node').first()).toBeVisible({ timeout: 15_000 })
    for (const [ref, logo] of Object.entries(ROSTER_FACES)) {
      const mark = page.locator(`.react-flow__node[data-id="n-${ref}"] .agent-face [data-logo]`)
      await expect(mark, `${ref} node`).toHaveCount(1, { timeout: 15_000 })
      await expect(mark, `${ref} node`).toHaveAttribute('data-logo', logo)
    }
    expectAccessibleAndLoaded(await auditLogos(page, '.react-flow'), 'Studio canvas')
    await keep(page, testInfo, 'studio-canvas-light')
    expect(external).toEqual([])
  } finally {
    await removeTeam(request, id)
  }
})

// ── 7. Chat ── 에이전트 고르기 · 답의 화자 얼굴을 재던 절은 Nabla 의 Chat 화면과 함께 걷었다(D654)
