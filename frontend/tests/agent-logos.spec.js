// D198 → D769 — 에이전트가 어느 하네스 · 프로바이더로 도는지는 로고가 말한다. 홈 카드의 로고는 이름 아래 흐린 줄의 맨 앞에 서고 얼굴은 봇 얼굴이나 사진이다 - 얼굴 목록에 없는 카드
// (목록을 못 읽은 판)만 같은 로고를 얼굴로 든다. DeepSeek 하네스(`dsh`)에 도는 카드는 DeepSeek 의 공식 고래, Hermes 에 도는 카드(조인이 빈 프로필 · WSL · `HERMES_HOME=` 인자 꼴 포함)는
// Nous Research 의 공식 Hermes 마크(판마다 검정 · 흰색 파일), Claude 에 도는 카드는 주황 별, 그 밖의 회사도 자기 마크이고, 모르는 에이전트는 중립 아이콘이다 — 어느 카드도 글자(H · D · R …)를
// 그림으로 그리지 않는다. 로고는 판 없이 바탕에 바로 서고 어느 것이나 눈에 보이는 크기가 같다(맨 아래의 시험이 파일을 하나씩 그려 잰다, D813). 카드의 나머지 해부(이름 · 줄 · ⋯ · 판 없음)는 hub-cards.spec.js 가 잰다.
// 로고 키(`data-logo`)는 중앙 지도 `assets/agent-logos/MANIFEST.json` 의 키다(Claude Code 는 `claude`, Grok 은 `grok`). 모든 로고를 한 화면에 올려 판마다 보이는지
// 재는 것은 agent-logos-surfaces.spec.js 다.
// 파일은 앱에 묶여 있다(외부 주소를 부르지 않는다). API 는 스텁이다.
import { readFileSync } from 'node:fs'
import { test, expect } from './nablaTest.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { stubTeams } from './agentHubFixtures.js'
import { openStudio } from './agentHub.js'

// [로스터 문서, 기대하는 로고(`data-logo`), 흐린 줄의 글] — 서버 조인(`harness_id` · `harness_name`)이 있는 편과 빈 편을 섞는다. 조인이 비면 하네스 이름도 비어, 고른 모델이 없는 편은 줄이 없다
const CASES = [
  [{ id: 'dsh', name: 'DeepSeek Harness', harness_id: 'dsh', harness_name: 'DeepSeek Harness', runtime: 'cli', engine: { command: 'dsh' } }, 'deepseek', 'DeepSeek Harness'],
  [{ id: 'dsh-cmd', name: 'DeepSeek via npm shim', harness_id: null, harness_name: null, runtime: 'cli',
     engine: { command: 'C:\\Users\\someone\\AppData\\Roaming\\npm\\dsh.cmd' } }, 'deepseek', ''],
  [{ id: 'my-dsh-agent', name: 'Builder dsh agent', harness_id: null, harness_name: null, runtime: 'dsh', engine: { model_id: 'my-dsh-agent', submodel: 'deepseek-pro' } }, 'deepseek', 'DeepSeek Pro'],
  [{ id: 'deepseek-v4-flash', name: 'DeepSeek Flash', runtime: 'openai_compat', engine: { model_id: 'deepseek-api', submodel: 'deepseek-flash' } }, 'deepseek', 'DeepSeek Flash'],
  [{ id: 'hermes', name: 'Hermes · personal', harness_id: 'hermes', harness_name: 'Hermes', runtime: 'cli', engine: { command: 'hermes' } }, 'hermes', 'Hermes'],
  [{ id: 'hermes-nabla-worker', name: 'Hermes · nabla-worker', harness_id: null, harness_name: null, runtime: 'cli',
     engine: { command: '/home/someone/.local/bin/hermes', wsl_distro: 'Ubuntu' } }, 'hermes', ''],
  [{ id: 'nabla-worker', name: 'Hermes · nabla-worker (args)', harness_id: null, harness_name: null, runtime: 'cli',
     engine: { command: 'wsl.exe', args: ['-d', 'Ubuntu', '--', 'env', 'HERMES_HOME=/home/someone/.hermes/profiles/nabla-worker', 'hermes', 'chat'], submodel: 'hermes-large' } },
   'hermes', 'Hermes Large'],
  [{ id: 'grok', name: 'Grok Build', harness_id: 'grok', harness_name: 'Grok Build', runtime: 'cli', engine: { command: 'grok' } }, 'grok', 'Grok Build'],
  [{ id: 'claude-second', name: 'Claude Code · second', harness_id: 'claude', harness_name: 'Claude Code', runtime: 'cli', engine: { command: 'claude' } }, 'claude', 'Claude Code'],
  [{ id: 'claude-teams', name: 'Claude agent teams', harness_id: 'claude-agent-teams', harness_name: 'Claude Agent Teams', runtime: 'cli', engine: { command: 'orca' } }, 'claude', 'Claude Agent Teams'],
  [{ id: 'aider', name: 'aider', harness_id: 'aider', harness_name: 'aider', runtime: 'cli', engine: { command: 'aider' } }, 'generic', 'aider'],
  // 명령 런타임은 모델 이름을 짐작하지 않는다 — `local-…` 가 Ollama 마크를 얻지 않는다
  [{ id: 'reviewer', name: 'Reviewer', harness_id: null, harness_name: null, runtime: 'cli', engine: { command: 'some-unknown-cli', model_id: 'local-reviewer' } }, 'generic', ''],
  [{ id: 'mystery-api', name: 'Mystery API', runtime: 'openai_compat', engine: { model_id: 'custom-endpoint', submodel: 'mystery-1' } }, 'generic', 'Mystery 1'],
]
const ROSTER = CASES.map(([doc]) => ({ ...doc, agent_class: 'custom' }))
// 이 셋만 봇 얼굴이다 - 나머지는 얼굴 목록에 없어 로고가 얼굴이다
const FACES = { dsh: { icon: 'code', color: 'gray' }, hermes: { icon: 'bot', color: 'white' }, 'claude-second': { icon: 'review', color: 'blue' } }

const card = (page, id) => page.locator(`.agent-card[data-agent-id="${id}"]`)
const face = (page, id) => page.locator(`[data-agent-id="${id}"] .agent-face`)
const line = (page, id) => card(page, id).getByTestId('hub-card-subtitle')
// 하네스 로고는 봇 얼굴의 오른쪽 아래에 하나 걸친다(D769) - 줄에는 글뿐이고, 로고가 얼굴인 카드에는 걸친 것이 없다
const harness = (page, id) => face(page, id).locator('.agent-harness [data-logo]')

// 판의 정본은 서버 설정의 `theme` 이다(localStorage 는 첫 그림의 사본) — 설정 응답의 판과 Del 표지를 함께 바꾼다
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

/** 홈을 연다 - `faces` 는 얼굴 목록(`GET /api/registry/agent-pictures`)이고 Del 은 플랫폼 에이전트 목록에 있는 판이다(이용권이 없는 격리 인스턴스는 빈 목록이다) */
async function openHome(page, { theme = 'light', faces = {} } = {}) {
  await stubAgentsTab(page, { roster: ROSTER })
  await useTheme(page, theme)
  await page.route('**/api/platform-agents', (r) => r.fulfill({ json: { agents: [{ id: 'del', name: 'Del', available: true }] } }))
  await page.route('**/api/registry/agent-pictures', (r) => r.fulfill({ json: faces }))
  await openAgents(page)
  await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
  await expect(page.locator('.agent-card')).toHaveCount(ROSTER.length)
}

async function loaded(locator) {
  await expect.poll(() => locator.evaluate((img) => img.complete && img.naturalWidth > 0)).toBe(true)
}

/** 얼굴마다 — 글자가 하나도 없고(HTML 글 · SVG `<text>` · `<title>` 전부 textContent 에 잡힌다) 그림(svg · img)이 있다. */
async function faceReport(page) {
  return page.locator('.agent-face').evaluateAll((els) => els.map((el) => ({
    id: el.closest('[data-agent-id]')?.getAttribute('data-agent-id') || '(sidebar)',
    text: el.textContent.trim(),
    svgText: el.querySelectorAll('text').length,
    marks: el.querySelectorAll('svg, img').length,
  })))
}

test('every card names its harness or provider with the right mark: at the lower right of its face, or as its face when it has no picture', async ({ page }) => {
  const external = []
  page.on('request', (r) => { const u = new URL(r.url()); if (!['localhost', '127.0.0.1'].includes(u.hostname)) external.push(r.url()) })
  await openHome(page, { faces: FACES })
  for (const [doc, logo, text] of CASES) {
    const name = `${doc.name} → ${logo}`
    const mark = face(page, doc.id).locator('[data-logo]')
    // 카드마다 로고는 얼굴 칸에 하나뿐이다 - 봇 얼굴이면 오른쪽 아래에 걸친 하네스의 것, 얼굴이 없으면 그 자체가 얼굴이다
    await expect(mark, name).toHaveCount(1)
    await expect(mark, name).toHaveAttribute('data-logo', logo)
    await expect(harness(page, doc.id), name).toHaveCount(FACES[doc.id] ? 1 : 0)
    if (FACES[doc.id]) await expect(face(page, doc.id).locator('[data-face]'), name).toHaveAttribute('data-face', `${FACES[doc.id].icon} ${FACES[doc.id].color}`)
    if (!text) {
      await expect(line(page, doc.id), `${name}: nothing is known about how it runs`).toHaveCount(0)
      continue
    }
    await expect(line(page, doc.id), name).toHaveText(text)
    await expect(line(page, doc.id).locator('[data-logo]'), `${name}: the line is text only`).toHaveCount(0)
  }
  await loaded(harness(page, 'dsh').and(page.locator('img[data-logo="deepseek"]')))
  await loaded(face(page, 'deepseek-v4-flash').locator('img[data-logo="deepseek"]'))
  await loaded(face(page, 'hermes-nabla-worker').locator('img.logo-light'))
  // Del 은 플랫폼 마크(∇)다 — 벤더 로고도 글자도 아니다
  await expect(page.locator('[data-testid="del-card"] .agent-face')).toHaveAttribute('data-mark', 'del')
  await expect(page.locator('[data-testid="del-card"] [data-logo]')).toHaveCount(0)
  expect(external).toEqual([])
})

for (const theme of ['light', 'dark']) {
  test(`no card renders a letter avatar (${theme} theme)`, async ({ page }) => {
    await openHome(page, { theme, faces: FACES })
    await expect(face(page, 'dsh').locator('[data-face] img')).toBeVisible()   // 얼굴 목록이 온 뒤에 잰다 - 봇 얼굴과 로고 얼굴이 함께 있다
    const report = await faceReport(page)
    // 카드 전부 + Del 카드(사이드바의 얼굴도 같이 잰다)
    const ids = new Set(report.map((r) => r.id))
    for (const id of ['del', ...ROSTER.map((a) => a.id)]) expect(ids.has(id), id).toBe(true)
    for (const r of report) {
      expect(r.text, `${r.id}: a letter in the face`).toBe('')
      expect(r.svgText, `${r.id}: SVG <text> in the face`).toBe(0)
      expect(r.marks, `${r.id}: no picture in the face`).toBeGreaterThan(0)
    }
    // Hermes 는 판에 맞는 파일 하나만 보인다 — 밝은 판은 검정, 어두운 판은 흰색. 봇 얼굴을 쓴 편은 얼굴에 걸친 로고가 그렇다
    for (const mark of ['hermes', 'hermes-nabla-worker', 'nabla-worker'].map((id) => face(page, id).locator('[data-logo="hermes"]'))) {
      const shown = mark.locator(theme === 'dark' ? 'img.logo-dark' : 'img.logo-light')
      await expect(shown).toBeVisible()
      await expect(mark.locator(theme === 'dark' ? 'img.logo-light' : 'img.logo-dark')).toBeHidden()
      await loaded(shown)
    }
    await expect(harness(page, 'dsh').and(page.locator('img[data-logo="deepseek"]'))).toBeVisible()
  })
}

// D769 - Claude 는 어느 하네스로 돌든 주황 별 하나다(D534 의 검은 눈을 단 픽셀 캐릭터를 걷었다). 그린 SVG 를 그 카드의 바탕 위 캔버스에 옮겨 가운데와 두 귀퉁이의 픽셀을 읽는다 -
// 가운데는 마크의 제 색 그대로이고, 귀퉁이는 카드의 바탕이라 뒤에 판이 없다. 좌표는 24 칸 viewBox 의 것이다
for (const theme of ['light', 'dark']) {
  test(`Claude is the starburst in its own orange on the card in the ${theme} theme`, async ({ page }) => {
    await openHome(page, { theme, faces: FACES })
    await expect(page.locator('.agent-card [data-logo="claude-code"], .agent-card [data-logo-inlay]')).toHaveCount(0)
    for (const mark of ['claude-second', 'claude-teams'].map((id) => face(page, id).locator('svg[data-logo="claude"]'))) {
      await expect(mark).toBeVisible()
      const px = await mark.evaluate(async (svg) => {
        let el = svg
        let ground = 'rgba(0, 0, 0, 0)'
        while (el && /^rgba\(\d+, \d+, \d+, 0\)$|^transparent$/.test(ground)) { ground = getComputedStyle(el).backgroundColor; el = el.parentElement }
        const size = 96
        const canvas = Object.assign(document.createElement('canvas'), { width: size, height: size })
        const ctx = canvas.getContext('2d')
        ctx.fillStyle = ground
        ctx.fillRect(0, 0, size, size)
        const at = (x, y) => [...ctx.getImageData(Math.floor((x / 24) * size), Math.floor((y / 24) * size), 1, 1).data.slice(0, 3)]
        const bare = at(1, 1)
        const img = new Image()
        img.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(new XMLSerializer().serializeToString(svg))}`
        await img.decode()
        ctx.drawImage(img, 0, 0, size, size)
        return { ground, bare, corners: [at(1, 1), at(23, 23)], body: at(12, 12) }
      })
      for (const [i, want] of [0xd9, 0x77, 0x57].entries()) expect(Math.abs(px.body[i] - want), `body ${px.body} on ${px.ground}`).toBeLessThan(4)
      for (const corner of px.corners) expect(corner, `nothing stands behind the mark on ${px.ground}`).toEqual(px.bare)
    }
  })
}

// D769 - 얼굴에 판이 없다(D710 · D739 의 60px 판과 그 위의 24px 로고를 걷었다). 로고가 얼굴인 카드는 48px 칸에 바로 서고, 봇 얼굴에 걸친 하네스 로고의 칸은 16px 이다(그린 크기는 매니페스트의 `scale` 을 곱한다)
test('a logo stands bare on its card, as the face or at the corner of a bot face, with no plate, edge or shadow behind either', async ({ page }) => {
  await openHome(page, { faces: FACES })
  const look = (id) => card(page, id).evaluate((el) => {
    const mark = el.querySelector('.agent-face [data-logo]')
    const size = (node) => { const box = node.getBoundingClientRect(); return [box.width, box.height] }
    // 로고에서 카드까지의 칸들 - 하나라도 면 · 테두리 · 그림자 · 그림을 그리면 판이다
    const drawn = (node) => {
      const out = []
      for (let at = node; at !== el.parentElement; at = at.parentElement) {
        const css = getComputedStyle(at)
        if (css.backgroundColor !== 'rgba(0, 0, 0, 0)' || css.backgroundImage !== 'none' || css.borderTopWidth !== '0px' || css.boxShadow !== 'none') out.push(at.className?.baseVal ?? at.className)
      }
      return out
    }
    return { face: size(el.querySelector('.agent-face')), logo: size(mark).map((side) => Math.round(side)), plates: drawn(mark) }
  })
  expect(await look('grok')).toEqual({ face: [48, 48], logo: [48, 48], plates: [] })
  expect(await look('claude-second')).toEqual({ face: [48, 48], logo: [15, 15], plates: [] })
  await expect(page.locator('.hub-card-icon')).toHaveCount(0)
})

test('the DeepSeek and Hermes marks sit on the card at the same size as the Grok card icon, without a frame', async ({ page }) => {
  await openHome(page)
  const box = async (id) => {
    // D524 - 카드의 얼굴은 틀(`.agent-avatar`) 없이 카드 면에 놓인다. 칸(`.agent-face`)과 마크의 크기는 에이전트마다 같아야 한다
    const frame = face(page, id)
    await expect(frame).not.toHaveClass(/agent-avatar/)
    const mark = frame.locator('[data-logo]')
    // Hermes 는 판마다 <img> 둘을 담은 칸이다 — 칸의 크기를 잰다
    return { frame: await frame.boundingBox(), mark: await mark.boundingBox() }
  }
  const grok = await box('grok')
  for (const id of ['dsh', 'hermes', 'hermes-nabla-worker', 'deepseek-v4-flash', 'aider']) {
    const b = await box(id)
    for (const k of ['width', 'height']) {
      expect(Math.abs(b.frame[k] - grok.frame[k]), `${id} frame ${k}`).toBeLessThan(0.5)
      expect(Math.abs(b.mark[k] - grok.mark[k]), `${id} mark ${k}`).toBeLessThan(0.5)
    }
  }
})

// 팀 아이콘(D739 → D769 → D813) - 자리는 lib/teamIcon.js 가 정하고 로고는 그 자리를 채운다(매니페스트의 `scale` 만큼 크거나 작게 그려 눈에 보이는 크기를 맞춘다). 혼자인 팀은 작은
// 상자를 가득 채우므로 같은 줄의 에이전트와 로고의 크기도 같다 - 자리의 수는 tests/surface/test_agent_hub_logic.py 가 재고, 그려진 픽셀은 여기서 잰다
const LOGO_DIR = new URL('../src/assets/agent-logos/', import.meta.url)
const T = { mode: 'relay', payload: 'full' }
const teamOf = (id, agents) => ({
  meta: { id, name: `Team of ${agents.length}`, version: 1, status: 'draft', description: 'Members without a picture', stats: { runs: 0 } },
  graph: { nodes: agents.map((agent) => ({ id: `n-${agent}`, agent_ref: agent, role: { title: agent }, role_prompt: `Act as ${agent}` })),
    edges: agents.slice(1).map((agent, i) => ({ from: `n-${agents[i]}`, to: `n-${agent}`, transfer: T })), parallel_groups: [], final_output: `n-${agents[agents.length - 1]}` },
  policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 }, base_version: 'fixture',
})
test('a logo in a team icon fills its seat, so a team of one wears a logo as large as the agent itself', async ({ page }) => {
  const { logos } = JSON.parse(readFileSync(new URL('MANIFEST.json', LOGO_DIR), 'utf8'))
  const members = ['grok', 'claude-second', 'aider', 'deepseek-v4-flash']
  await stubTeams(page, members.map((_, i) => teamOf(`team-${i + 1}`, members.slice(0, i + 1))))
  await openHome(page)
  const seats = (icon) => icon.locator('.team-seat').evaluateAll((els) => els.map((el) => {
    const seat = el.getBoundingClientRect()
    const mark = el.querySelector('[data-logo]')
    return { key: mark.dataset.logo, seat: Math.round(seat.width * 10) / 10, logo: Math.round(mark.getBoundingClientRect().width * 10) / 10 }
  }))
  await expect(page.getByTestId('team-row')).toHaveCount(members.length)
  for (const [i] of members.entries()) {
    const found = await seats(page.locator(`[data-testid="team-row"][data-team-id="team-${i + 1}"] .team-icon`))
    expect(found).toHaveLength(i + 1)
    for (const s of found) expect(Math.abs(s.logo - s.seat * (logos[s.key].scale || 1)), `a card of ${i + 1}: a ${s.logo}px ${s.key} logo on a ${s.seat}px seat`).toBeLessThanOrEqual(1)
  }
  // Studio › Workflows 의 28px 얼굴
  const studio = await openStudio(page)
  const icon = studio.locator('.list-row', { hasText: 'Team of 1' }).locator('.team-icon')
  await expect(icon).toBeVisible()
  expect(await seats(icon)).toEqual([{ key: 'grok', seat: 28, logo: 28 }])
})

// 파일마다 여백과 생김새가 달라 같은 칸에서도 로고의 크기가 달라 보였다(소유자 지적, 2026-12-24) - 매니페스트의 `scale` 이 그 차이를 메운다(D813). 파일을 하나씩 칸에 그려 잰다: 눈에 보이는
// 크기는 그림의 긴 변과 볼록 껍질만 한 원의 지름의 평균이고, 칸의 0.92 가 된다. 긴 로고는 칸의 끝에서 멈춘다
const VISIBLE = 0.92
test('every agent logo and tool mark takes the same share of its square to the eye', async ({ page }) => {
  const { ids, logos } = JSON.parse(readFileSync(new URL('MANIFEST.json', LOGO_DIR), 'utf8'))
  const keys = [...new Set(['harness', 'provider', 'model', 'service', 'tool'].flatMap((space) => Object.values(ids[space])))].filter((key) => logos[key].files && !logos[key].fill).sort()
  const files = keys.map((key) => {
    const rel = logos[key].files.mark || logos[key].files.light
    return { key, scale: logos[key].scale || 1, src: `data:image/${rel.endsWith('.png') ? 'png' : 'svg+xml'};base64,${readFileSync(new URL(rel, LOGO_DIR)).toString('base64')}` }
  })
  expect(files.length).toBeGreaterThan(40)
  await page.setContent('<!doctype html>')
  const wrong = await page.evaluate(async ([list, visible]) => {
    const side = 240
    const cross = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    const chain = (points) => points.reduce((hull, p) => { while (hull.length > 1 && cross(hull.at(-2), hull.at(-1), p) <= 0) hull.pop(); hull.push(p); return hull }, [])
    const out = []
    for (const { key, scale, src } of list) {
      const img = new Image()
      img.src = src
      await img.decode()
      const ctx = Object.assign(document.createElement('canvas'), { width: side, height: side }).getContext('2d')
      const fit = side / Math.max(img.naturalWidth, img.naturalHeight)
      const [w, h] = [img.naturalWidth * fit, img.naturalHeight * fit]
      ctx.drawImage(img, (side - w) / 2, (side - h) / 2, w, h)
      const { data } = ctx.getImageData(0, 0, side, side)
      const points = []
      for (let y = 0; y < side; y++) {
        const row = []
        for (let x = 0; x < side; x++) if (data[(y * side + x) * 4 + 3] > 40) row.push(x)
        if (row.length) points.push([row[0], y], [row.at(-1) + 1, y], [row[0], y + 1], [row.at(-1) + 1, y + 1])
      }
      points.sort((a, b) => a[0] - b[0] || a[1] - b[1])
      const hull = [...chain(points).slice(0, -1), ...chain([...points].reverse()).slice(0, -1)]
      const area = Math.abs(hull.reduce((sum, p, i) => { const q = hull[(i + 1) % hull.length]; return sum + p[0] * q[1] - q[0] * p[1] }, 0)) / 2
      const spread = (axis) => Math.max(...points.map((p) => p[axis])) - Math.min(...points.map((p) => p[axis]))
      const long = Math.max(spread(0), spread(1)) / side
      const needs = Math.min(visible / ((long + (2 * Math.sqrt(area / Math.PI)) / side) / 2), 1 / long)
      if (Math.abs(scale - needs) > 0.035) out.push(`${key}: scale ${needs.toFixed(2)}, not ${scale}`)
    }
    return out
  }, [files, VISIBLE])
  expect(wrong).toEqual([])
})
