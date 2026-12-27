// Agent Hub 홈의 카드(D769 - features/agent-hub/HubCards.jsx, 짓는 쪽은 tabs/Agents.jsx 의 rosterCard) - 72px 얼굴, 이름, 하네스 로고와 모델의 흐린 한 줄뿐이다.
// 붙인 스킬 · 도구 · 앱, 권한 상한, 사용량, 상태 낱말은 카드에 오르지 않는다(상세가 보인다). 기본 에이전트는 카드가 없고 Providers 에만 선다.
// 얼굴 뒤에는 판 · 테두리 · 그림자가 없다 - 포인터와 포커스에는 단추와 같은 덧칠이 카드 전체에 서고 얼굴이 2px 뜬다. ⋯ 는 그때만 보이고 키보드로도 같은 메뉴가 열린다.
// 로고 하나하나의 짝은 agent-logos.spec.js, 상태 낱말은 agent-status-dot.spec.js, 개인 에이전트의 줄은 personal-agents-section.spec.js 가 잰다. 모든 API 는 지어낸 표본의 스텁이다.
import { test, expect } from './nablaTest.js'
import { backToHub, openBaseAgent } from './agentHub.js'
import { openAgents, stubAgentsTab, usageRow } from './agentsTab.js'
import { engineRow, engineStatus, stubEngineAgents, stubEngineChat } from './engineFixture.js'
import { CLOUD, CONNECTIONS, HUB_ROSTER, HUB_STATUSES, JASON, PICTURES, ROSTER, SPECIALIZED, TEAMS, specialized, stubLibrary, stubPictures, stubTeams } from './agentHubFixtures.js'

// [id, 이름, 줄의 로고, 줄의 글, 카드의 툴팁] - 제 모델을 고르지 않은 편(Customer support)은 하네스의 이름이 줄이다
const CARDS = [
  ['code-reviewer', 'Code reviewer', 'claude', 'Claude Opus 4.8', 'Code reviewer · Claude · Claude Opus 4.8'],
  ['market-researcher', '시장 조사 담당', 'grok', 'Grok 4.5', '시장 조사 담당 · Grok Build · Grok 4.5'],
  ['data-analyst', 'Data analyst', 'openai', 'GPT-5.6 Codex', 'Data analyst · Codex · GPT-5.6 Codex'],
  ['blog-writer', '블로그 작가', 'claude', 'Claude Sonnet 5', '블로그 작가 · Claude · Claude Sonnet 5'],
  ['customer-support', 'Customer support', 'claude', 'Claude', 'Customer support · Claude'],
  ['translator', 'Translator', 'kimi', 'Kimi K3', 'Translator · Kimi · Kimi K3'],
]
const card = (page, id) => page.locator(`.agent-card[data-agent-id="${id}"]`)
const opener = (page, id) => page.getByTestId(`agent-open-${id}`)
const more = (page, id) => card(page, id).getByRole('button', { name: 'More actions', exact: true })
const menu = (page) => page.getByTestId('context-menu')

/** 홈을 연다 - 팀 셋과 개인 에이전트(클라우드 서비스와 Jason)가 함께 선다. `agents` 는 엔진 목록의 줄, `docs` 는 id → 로스터 문서에 더할 칸이다. 엔진 목록의 가짜를 돌려준다 */
async function openHome(page, { theme = 'light', roster = HUB_ROSTER, docs = {}, statuses = HUB_STATUSES, pictures = PICTURES, models = [], usage = [], agents = null } = {}) {
  await stubAgentsTab(page, { roster: roster.map((a) => ({ ...a, ...docs[a.id] })), statuses, personalAgents: [JASON], connections: CONNECTIONS, models, usageAgents: usage, theme })
  await stubPictures(page, pictures)
  await stubTeams(page, TEAMS)
  let engine = null
  if (agents) {
    await stubEngineChat(page, { statuses: [engineStatus()] })
    engine = await stubEngineAgents(page, { agents })
  }
  await openAgents(page)
  await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
  await expect(page.locator('.agent-card')).toHaveCount(roster.filter((a) => a.agent_class !== 'base').length)
  return engine
}

/** 글자색과 그 뒤에 실제로 깔린 바탕의 대비(WCAG 2) */
const contrast = (locator) => locator.evaluate((el) => {
  const rgb = (value) => value.match(/[\d.]+/g).map(Number)
  const light = ([r, g, b]) => [r, g, b].reduce((sum, c, i) => { const v = c / 255; return sum + [0.2126, 0.7152, 0.0722][i] * (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4) }, 0)
  let back = el
  while (back && (rgb(getComputedStyle(back).backgroundColor)[3] ?? 1) === 0) back = back.parentElement
  const [a, b] = [light(rgb(getComputedStyle(el).color)), light(rgb(getComputedStyle(back).backgroundColor))].sort((x, y) => y - x)
  return (a + 0.05) / (b + 0.05)
})

for (const theme of ['light', 'dark']) {
  test(`a card is a face with the harness logo at its lower right, a name and one line with the model, and nothing else (${theme} theme)`, async ({ page }) => {
    // Code reviewer 는 가질 수 있는 것을 모두 가졌다 - 설명 · 스킬 · MCP 서버 · Studio 도구 · 읽기 전용 상한 · 반쯤 찬 사용량. 그래도 카드는 이웃과 같다
    await stubLibrary(page)
    await openHome(page, { theme,
      docs: { 'code-reviewer': { description: 'Reviews every pull request', harness: { skills: ['review_checklist.md'], mcp: ['sentry'] }, permission: 'plan' } },
      usage: [usageRow('code-reviewer', [{ id: 'five_hour', label: '5h', percent: 88, resets_at: new Date(Date.now() + 3 * 3600e3).toISOString() }])],
      agents: SPECIALIZED.map((a) => engineRow(a.id, a.name, { enabled: true, delegatable: true, permissionCeiling: 'plan', mcpServers: ['sentry'] })) })
    expect(await page.locator('.agent-card').evaluateAll((els) => els.map((el) => el.dataset.agentId)), 'the cards keep the order of the roster').toEqual(CARDS.map(([id]) => id))
    for (const [id, name, logo, text, tip] of CARDS) {
      const at = card(page, id)
      const line = at.getByTestId('hub-card-subtitle')
      await expect(at.locator('.hub-card-face [data-face]'), id).toHaveAttribute('data-face', `${PICTURES[id].icon} ${PICTURES[id].color}`)
      await expect(at.locator('.hub-card-face [data-face]'), id).toHaveAttribute('data-head', PICTURES[id].head)
      await expect(at.locator('.hub-card-label'), id).toHaveText(name)
      await expect(line, id).toHaveText(text)
      await expect(at.locator('.hub-card-face .agent-harness [data-logo]'), id).toHaveAttribute('data-logo', logo)
      // 카드의 글은 이름과 그 줄뿐이고, 로고는 얼굴의 오른쪽 아래 하나뿐이다(줄에는 없다). 표지 · 점 · 상태 낱말 · 도구 줄 · 앱 아이콘은 하나도 없다
      await expect(at, id).toHaveText(`${name}${text}`)
      await expect(at.locator('[data-logo]'), id).toHaveCount(1)
      await expect(at.locator('.chip, .chip-button, .running-arc, .status-text, .app-icon, .tool-icon'), id).toHaveCount(0)
      // 누르는 것은 여는 단추와 ⋯ 둘이고, 카드가 말하지 않는 하네스는 툴팁에 있다. 보이는 글은 단추의 이름과 겹치므로 보조기기에서는 빠진다
      await expect(at.getByRole('button'), id).toHaveCount(2)
      await expect(at.getByRole('button', { name, exact: true }), id).toHaveAttribute('title', tip)
      await expect(at.locator('.hub-card-face, .hub-card-label, .hub-card-sub').and(page.locator(':not([aria-hidden="true"])')), id).toHaveCount(0)
      expect(await contrast(at.locator('.hub-card-label')), `${id} name`).toBeGreaterThanOrEqual(4.5)
      expect(await contrast(line), `${id} line`).toBeGreaterThanOrEqual(4.5)
    }
  })

  test(`nothing stands behind a face, at rest or under the pointer (${theme} theme)`, async ({ page }) => {
    await openHome(page, { theme })
    await expect(page.getByTestId('team-row')).toHaveCount(TEAMS.length)
    await expect(page.getByTestId('personal-agent-card')).toHaveCount(CLOUD.length + 1)
    // 카드에서 얼굴까지의 칸마다 면 · 테두리 · 그림자를 읽는다 - 에이전트 · 팀 · 개인 에이전트 모두 같은 카드다. 그림 자체(봇의 몸 · 로고의 획)는 세지 않는다.
    // 어두운 판의 캐릭터 사진이 두르는 1px 윤곽 빛(`img[data-logo-photo]`)도 그림의 것이다 - 검은 베레모가 바탕에 묻히지 않게 하는 선이지 뒤에 깔린 그림자가 아니다
    const drawn = () => page.locator('.hub-card').evaluateAll((cards) => cards.flatMap((el) => {
      const face = el.querySelector('.hub-card-face')
      const boxes = [el, el.querySelector('.hub-card-open'), el.querySelector('.hub-card-stage'), face, ...face.querySelectorAll('span, div, img')]
      return boxes.flatMap((box) => {
        const css = getComputedStyle(box)
        return [css.backgroundColor !== 'rgba(0, 0, 0, 0)' && 'background', css.borderTopWidth !== '0px' && 'border', css.boxShadow !== 'none' && 'shadow', box.tagName !== 'IMG' && css.filter.includes('shadow') && 'filter']
          .filter(Boolean).map((what) => `${el.dataset.hubItem} · ${box.className} · ${what}`)
      })
    }))
    await expect(page.locator('.hub-card')).toHaveCount(SPECIALIZED.length + TEAMS.length + CLOUD.length + 1)
    expect(await drawn()).toEqual([])
    // 포인터를 올리면 덧칠이 그 카드 하나의 면에만 선다 - 얼굴 뒤의 판이 아니라 단추와 같은 카드 전체의 면이고, 테두리 · 그림자는 여전히 없다
    const overlay = await page.evaluate(() => { const probe = document.body.appendChild(document.createElement('i')); probe.style.background = 'var(--btn-hover)'; const color = getComputedStyle(probe).backgroundColor; probe.remove(); return color })
    for (const [item, at] of [['agent:code-reviewer', card(page, 'code-reviewer')], [`team:${TEAMS[1].meta.id}`, page.locator(`[data-team-id="${TEAMS[1].meta.id}"]`)], ['personal:dot', page.locator('[data-personal-agent="dot"]')]]) {
      await at.hover()
      await expect(at, item).toHaveCSS('background-color', overlay)
      const seen = await drawn()
      expect(seen, item).toHaveLength(1)
      expect(seen[0]).toContain(' · background')
      await page.mouse.move(0, 0)
      await expect(at, item).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)')
    }
  })
}

test('the agents that come with a provider have no card: each stands in Providers with its page', async ({ page }) => {
  await openHome(page)
  const home = page.getByTestId('agent-hub-overview')
  for (const { id, name } of ROSTER) {
    await expect(home.locator(`[data-agent-id="${id}"]`), name).toHaveCount(0)
    await expect(home.getByRole('button', { name, exact: true }), name).toHaveCount(0)
  }
  // 찾기도 기본 에이전트를 홈으로 불러오지 않는다 - 이름이 같은 카드가 없으면 없다고 말한다
  await page.getByTestId('agent-hub-search').click()
  await page.getByTestId('agent-hub-search-input').fill('Antigravity')
  await expect(page.getByTestId('agent-hub-no-matches')).toBeVisible()
  await expect(page.locator('.agent-card')).toHaveCount(0)
  await page.getByTestId('agent-hub-search-input').fill('')
  await openBaseAgent(page, 'claude-code')
  await expect(page.getByTestId('agent-detail').getByRole('heading', { level: 1, name: 'Claude Code', exact: true })).toBeVisible()
})

test('every card has one anatomy: a 48px face, the name and its line centered below it, and a ⋯ in the corner that only shows when it is needed', async ({ page }) => {
  await openHome(page)
  const look = (id) => card(page, id).evaluate((el) => {
    const at = (selector) => el.querySelector(selector).getBoundingClientRect()
    const [box, face, name, line, dots] = [el.getBoundingClientRect(), at('.hub-card-face'), at('.hub-card-label'), at('.hub-card-sub'), at('.hub-card-more')]
    const css = (selector) => { const s = getComputedStyle(el.querySelector(selector)); return [s.fontSize, s.fontWeight] }
    const middle = (r) => Math.abs(Math.round(r.x + r.width / 2 - (box.x + box.width / 2)))
    return { face: [face.width, face.height], middle: [middle(face), middle(name), middle(line)], order: face.bottom <= name.top && name.bottom <= line.top && line.bottom <= box.bottom,
      name: css('.hub-card-label'), line: css('.hub-card-sub'), dots: [Math.round(box.right - dots.right), Math.round(dots.top - box.top)] }
  })
  for (const [id] of CARDS) expect(await look(id), id).toEqual({ face: [48, 48], middle: [0, 0, 0], order: true, name: ['14px', '500'], line: ['12px', '400'], dots: [6, 6] })
  const sizes = await page.locator('.agent-card').evaluateAll((els) => els.map((el) => { const box = el.getBoundingClientRect(); return `${Math.round(box.width)}x${Math.round(box.height)}` }))
  expect(new Set(sizes).size, `one size for all: ${sizes}`).toBe(1)
  // 여는 단추가 카드 전체를 덮는다 - 얼굴 · 이름 · 빈 자리 어디를 눌러도 같은 단추다
  const [box, hit] = [await card(page, 'code-reviewer').boundingBox(), await opener(page, 'code-reviewer').boundingBox()]
  expect(hit).toEqual(box)

  // ⋯ 는 쉴 때 숨는다 - 포인터를 올리거나 카드에 포커스가 들면 서고, 얼굴이 2px 뜬다. 움직임을 줄인 판에서는 얼굴이 제자리다
  const dots = card(page, 'code-reviewer').locator('.hub-card-more')
  const stage = card(page, 'code-reviewer').locator('.hub-card-stage')
  await expect(dots).toHaveCSS('opacity', '0')
  await card(page, 'code-reviewer').hover()
  await expect(dots).toHaveCSS('opacity', '1')
  await expect(stage).toHaveCSS('transform', 'matrix(1, 0, 0, 1, 0, -2)')
  await expect(card(page, 'translator').locator('.hub-card-more')).toHaveCSS('opacity', '0')
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await expect(stage).toHaveCSS('transform', 'none')
  await page.mouse.move(0, 0)
  await expect(dots).toHaveCSS('opacity', '0')
  await opener(page, 'code-reviewer').focus()
  await expect(dots).toHaveCSS('opacity', '1')
})

test.describe('on a touch screen', () => {
  test.use({ hasTouch: true, isMobile: true, viewport: { width: 820, height: 1180 } })
  test('the ⋯ of every card stands all the time, since nothing can hover there', async ({ page }) => {
    await openHome(page, { agents: SPECIALIZED.map((a) => engineRow(a.id, a.name, { enabled: true })) })
    await expect(page.locator('.agent-card .hub-card-more')).toHaveCount(SPECIALIZED.length)
    for (const [id] of CARDS) await expect(card(page, id).locator('.hub-card-more'), id).toHaveCSS('opacity', '1')
    await more(page, 'translator').tap()
    await expect(menu(page).getByRole('menuitem', { name: 'Turn off in Chat', exact: true })).toBeVisible()
  })
})

// 이름은 두 줄까지다 - 넘치면 말줄임이고 온 이름은 툴팁과 접근 이름에 있다
const NAMES = {
  long: 'Quarterly revenue forecast and board report writer for the finance team',
  korean: '고객 문의 자동 분류 담당 에이전트',
  word: 'internationalization_localization_reviewer_agent',
  dotted: 'Release notes writer · North America support',
  hebrew: 'עוזר מחקר ראשי',
}
test('a long name stays inside its card: two lines, whole words, and the whole name in the tooltip and to a screen reader', async ({ page }) => {
  const roster = [...Object.entries(NAMES).map(([id, name]) => specialized(id, name, 'claude', 'claude-opus-4-8')), specialized('plain', 'Plain', 'claude')]
  await openHome(page, { roster, statuses: Object.fromEntries(roster.map((a) => [a.id, HUB_STATUSES['code-reviewer']])), pictures: Object.fromEntries(roster.map((a) => [a.id, { icon: 'bot', color: 'white' }])) })
  // 이름의 낱말마다 몇 줄에 걸쳤는지, 보이는 줄이 몇인지, 글이 칸 밖으로 나갔는지를 글자의 자리에서 읽는다
  const read = (id) => card(page, id).locator('.hub-card-label').evaluate((el) => {
    const node = el.firstChild
    const lines = (from, to) => { const range = document.createRange(); range.setStart(node, from); range.setEnd(node, to); return new Set([...range.getClientRects()].map((r) => Math.round(r.top))) }
    const split = [...node.data.matchAll(/[^\s\u00a0]+/g)].filter((m) => lines(m.index, m.index + m[0].length).size > 1).map((m) => m[0])
    const box = el.getBoundingClientRect()
    return { split, shown: Math.round((box.height - 2) / parseFloat(getComputedStyle(el).lineHeight)), cut: el.scrollHeight > el.clientHeight + 1, inside: el.scrollWidth <= el.clientWidth }
  })
  expect(await read('plain')).toEqual({ split: [], shown: 1, cut: false, inside: true })
  expect(await read('long')).toEqual({ split: [], shown: 2, cut: true, inside: true })
  expect(await read('korean'), 'Korean words are kept whole').toEqual({ split: [], shown: 2, cut: false, inside: true })
  // 한 줄에 들지 않는 낱말 하나만 가운데서 갈린다 - 카드 밖으로 나가지 않는다
  expect(await read('word')).toEqual({ split: [NAMES.word], shown: 2, cut: expect.any(Boolean), inside: true })
  for (const [id, name] of Object.entries(NAMES)) {
    await expect(card(page, id).getByRole('button', { name, exact: true }), id).toHaveAttribute('title', `${name} · Claude · Claude Opus 4.8`)
    const [box, label] = [await card(page, id).boundingBox(), await card(page, id).locator('.hub-card-label').boundingBox()]
    expect(label.x >= box.x && label.x + label.width <= box.x + box.width, `${id} stays inside the card`).toBe(true)
  }
  // ` · ` 에서 꺾이면 점이 앞줄 끝에 매달리지 않고 다음 줄을 연다
  const dot = await card(page, 'dotted').locator('.hub-card-label').evaluate((el) => {
    const node = el.firstChild
    const top = (i) => { const range = document.createRange(); range.setStart(node, i); range.setEnd(node, i + 1); return Math.round(range.getBoundingClientRect().top) }
    const at = node.data.indexOf('·')
    return { before: top(at - 2), dot: top(at), after: top(at + 2) }
  })
  expect(dot.dot, 'the dot opens the line of the word after it').toBe(dot.after)
  // 오른쪽에서 쓰는 이름은 제 방향으로 선다
  expect(await card(page, 'hebrew').locator('.hub-card-label').evaluate((el) => getComputedStyle(el).direction)).toBe('rtl')
  expect(await card(page, 'long').locator('.hub-card-label').evaluate((el) => getComputedStyle(el).direction)).toBe('ltr')
  // 두 줄 이름의 카드와 한 줄 이름의 카드는 같은 줄에서 높이가 같다
  const [tall, short] = [await card(page, 'long').boundingBox(), await card(page, 'plain').boundingBox()]
  expect(short.height).toBe(tall.height)
})

test('a long model name is cut on one line, and an address in a model name reaches neither the card nor its tooltip', async ({ page }) => {
  const models = [{ id: 'claude-code', interface: 'cli', submodels: ['nightly', 'gateway'], default_submodel: 'nightly',
    submodel_labels: { nightly: 'Claude Opus 4.8 nightly build with the long context window', gateway: 'Gateway · owner@example.test' } }]
  const roster = [specialized('nightly-agent', 'Nightly agent', 'claude', 'nightly'), specialized('gateway-agent', 'Gateway agent', 'claude', 'gateway')]
  await openHome(page, { roster, models, statuses: {}, pictures: {} })
  const line = card(page, 'nightly-agent').getByTestId('hub-card-subtitle')
  await expect(line).toHaveText('Claude Opus 4.8 nightly build with the long context window')
  const seen = await line.evaluate((el) => {
    const text = el.querySelector('.truncate')
    const [box, at] = [el.closest('.hub-card').getBoundingClientRect(), el.getBoundingClientRect()]
    return { cut: text.scrollWidth > text.clientWidth, height: Math.round(at.height), inside: at.left >= box.left && at.right <= box.right }
  })
  expect(seen).toEqual({ cut: true, height: 18, inside: true })
  await expect(opener(page, 'nightly-agent')).toHaveAttribute('title', /Claude Opus 4\.8 nightly build with the long context window/)
  await expect(card(page, 'gateway-agent')).toHaveText('Gateway agentGateway')
  expect(await page.getByTestId('agent-hub').evaluate((el) => el.outerHTML)).not.toContain('example.test')
})

test('the ⋯ menu works from the keyboard: it opens from the button and from the card, walks with the arrows and gives the focus back', async ({ page }) => {
  const engine = await openHome(page, { agents: SPECIALIZED.map((a) => engineRow(a.id, a.name, { enabled: true })) })
  const focused = (name) => expect(menu(page).getByRole('menuitem', { name, exact: true })).toBeFocused()
  const items = ['Chat', 'Test connection', 'Sign in again', 'Turn off in Chat', 'Remove agent']
  await opener(page, 'code-reviewer').focus()
  await page.keyboard.press('Tab')
  await expect(more(page, 'code-reviewer')).toBeFocused()
  await expect(more(page, 'code-reviewer')).toHaveAttribute('aria-expanded', 'false')
  await page.keyboard.press('Enter')
  await expect(more(page, 'code-reviewer')).toHaveAttribute('aria-expanded', 'true')
  await expect(menu(page).getByRole('menuitem')).toHaveText(items)
  await focused('Chat')
  await page.keyboard.press('ArrowDown')
  await focused('Test connection')
  await page.keyboard.press('End')
  await focused('Remove agent')
  await page.keyboard.press('ArrowDown')                        // 끝에서 처음으로 돈다
  await focused('Chat')
  await page.keyboard.press('ArrowUp')
  await focused('Remove agent')
  await page.keyboard.press('Home')
  await page.keyboard.press('t')                                // 글자는 그 글자로 시작하는 다음 줄로 간다
  await focused('Test connection')
  await page.keyboard.press('t')
  await focused('Turn off in Chat')
  await page.keyboard.press('Escape')
  await expect(menu(page)).toHaveCount(0)
  await expect(more(page, 'code-reviewer')).toBeFocused()       // Esc 는 연 단추로 돌려보낸다

  // 카드에 선 채로 Shift+F10 - 같은 메뉴이고 닫으면 카드로 돌아온다
  await opener(page, 'data-analyst').focus()
  await page.keyboard.press('Shift+F10')
  await expect(menu(page).getByRole('menuitem')).toHaveText(items)
  await focused('Chat')
  await page.keyboard.press('Tab')
  await expect(menu(page)).toHaveCount(0)
  await expect(opener(page, 'data-analyst')).toBeFocused()

  // 고르면 그 에이전트에만 닿는다 - 상태를 바꾼 카드의 메뉴는 되돌리는 항목으로 바뀌고 툴팁이 꺼졌다고 말한다. 카드의 글은 그대로다
  await page.keyboard.press('Shift+F10')
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('ArrowDown')
  await focused('Turn off in Chat')
  await page.keyboard.press('Enter')
  await expect.poll(() => engine.puts).toEqual([{ id: 'data-analyst', body: { enabled: false } }])
  await expect(opener(page, 'data-analyst')).toHaveAttribute('title', 'Data analyst · Codex · GPT-5.6 Codex · Off in Chat')
  await expect(card(page, 'data-analyst')).toHaveText('Data analystGPT-5.6 Codex')
  await expect(opener(page, 'data-analyst')).toBeFocused()
  await page.keyboard.press('Shift+F10')
  await expect(menu(page).getByRole('menuitem', { name: 'Turn on in Chat', exact: true })).toBeVisible()
  await page.keyboard.press('Escape')

  // Enter 는 상세를 열고, 돌아오면 초점이 그 카드로 돌아온다
  await page.keyboard.press('Enter')
  await expect(page.getByTestId('agent-detail').getByRole('heading', { level: 1, name: 'Data analyst', exact: true })).toBeVisible()
  await backToHub(page)
  await expect(opener(page, 'data-analyst')).toBeFocused()
})

// 에이전트와 팀은 두 줄까지다 - 셋째 줄부터는 화살표 뒤에 있어, 많이 만들어도 Personal Agents 가 첫 화면에 남는다(HubCards.jsx 의 HubGrid)
const MAKERS = Array.from({ length: 40 }, (_, i) => specialized(`maker-${i + 1}`, `Maker ${i + 1}`))
const CREWS = Array.from({ length: 24 }, (_, i) => ({ ...TEAMS[0], meta: { ...TEAMS[0].meta, id: `crew-${i + 1}`, name: `Crew ${i + 1}` } }))
test.describe('with many agents and teams', () => {
  test.use({ viewport: { width: 1920, height: 1080 } })
  const cards = (page, list) => page.getByTestId(list).locator('.hub-card')
  const arrow = (page, list) => page.getByTestId(`${list}-more`)
  const rows = (page, list) => cards(page, list).evaluateAll((els) => new Set(els.map((el) => Math.round(el.getBoundingClientRect().top))).size)
  test.beforeEach(async ({ page }) => {
    await stubAgentsTab(page, { roster: MAKERS, statuses: Object.fromEntries(MAKERS.map((a) => [a.id, HUB_STATUSES['code-reviewer']])), personalAgents: [JASON], connections: CONNECTIONS })
    await stubPictures(page, {})
    await stubTeams(page, CREWS)
    await openAgents(page)
    await expect(arrow(page, 'agent-list')).toBeVisible()
    await expect(arrow(page, 'team-list')).toBeVisible()
  })

  test('two rows show and an arrow opens the rest below, so Personal Agents stays on the first screen', async ({ page }) => {
    for (const [list, all, what] of [['agent-list', MAKERS.length, 'agents'], ['team-list', CREWS.length, 'teams']]) {
      expect(await rows(page, list), list).toBe(2)
      const left = all - await cards(page, list).count()
      await expect(arrow(page, list), list).toHaveText(`${left} more`)
      await expect(page.getByRole('button', { name: `${left} more ${what}`, exact: true }), list).toHaveAttribute('aria-expanded', 'false')
    }
    await expect(cards(page, 'personal-agents').first()).toBeInViewport({ ratio: 1 })

    // 화살표는 제 묶음만 편다. 키보드로도 같고 초점은 화살표에 남는다
    const crews = await cards(page, 'team-list').count()
    await arrow(page, 'agent-list').focus()
    await page.keyboard.press('Enter')
    await expect(cards(page, 'agent-list')).toHaveCount(MAKERS.length)
    await expect(cards(page, 'team-list')).toHaveCount(crews)
    await expect(arrow(page, 'agent-list')).toHaveText('Show less')
    await expect(arrow(page, 'agent-list')).toHaveAttribute('aria-expanded', 'true')
    await expect(arrow(page, 'agent-list')).toBeFocused()

    // 긴 묶음의 끝에서 접으면 접힌 묶음의 머리로 돌아온다
    await arrow(page, 'agent-list').scrollIntoViewIfNeeded()
    await page.keyboard.press('Enter')
    expect(await rows(page, 'agent-list')).toBe(2)
    await expect(page.getByTestId('agents-heading')).toBeInViewport({ ratio: 1 })
    await arrow(page, 'team-list').click()
    await expect(cards(page, 'team-list')).toHaveCount(CREWS.length)
    expect(await rows(page, 'agent-list')).toBe(2)
  })

  test('a narrower window keeps two rows, and a list that fits in two has no arrow', async ({ page }) => {
    const wide = await cards(page, 'agent-list').count()
    await page.setViewportSize({ width: 900, height: 1080 })
    await expect.poll(() => cards(page, 'agent-list').count()).toBeLessThan(wide)
    expect(await rows(page, 'agent-list')).toBe(2)
    await expect(arrow(page, 'agent-list')).toHaveText(`${MAKERS.length - await cards(page, 'agent-list').count()} more`)
    await expect(page.getByTestId('personal-agents-more')).toHaveCount(0)
  })

  test('a search shows every match, and the card of a page just closed is not left behind the arrow', async ({ page }) => {
    await page.getByTestId('agent-hub-search').click()
    await page.getByTestId('agent-hub-search-input').fill('maker')
    await expect(cards(page, 'agent-list')).toHaveCount(MAKERS.length)
    await expect(arrow(page, 'agent-list')).toHaveCount(0)
    await page.getByTestId('agent-hub-search-input').fill('Maker 40')
    await opener(page, 'maker-40').click()
    await expect(page.getByTestId('agent-detail').getByRole('heading', { level: 1, name: 'Maker 40', exact: true })).toBeVisible()
    await backToHub(page)
    await expect(opener(page, 'maker-40')).toBeFocused()
    await page.getByRole('button', { name: 'Close search', exact: true }).click()
    await expect(cards(page, 'agent-list')).toHaveCount(MAKERS.length)
    await arrow(page, 'agent-list').click()
    expect(await rows(page, 'agent-list')).toBe(2)
    // 편 묶음은 상세에 다녀와도 펴져 있다
    await arrow(page, 'agent-list').click()
    await opener(page, 'maker-1').click()
    await backToHub(page)
    await expect(opener(page, 'maker-1')).toBeFocused()
    await expect(cards(page, 'agent-list')).toHaveCount(MAKERS.length)
  })
})
