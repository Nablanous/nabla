// Studio 캔버스의 툴바 · 키 · 선택 줄(UI3 - ui-overhaul §8.5 · §8.7 B1 ~ B5 · B14 ~ B22). 주 동작은 Run 하나, 툴바는 1024px 에서도 한 줄(좁으면 Add 와 되돌리기가 `⋯` 로
// 접힌다), 팀 고르기는 단추 + 팝오버, Save 는 바뀐 것이 있을 때만, Space + 끌기로 캔버스를 옮기고, 단축키 표기는 그 판의 것이며, 고른 노드 위에는 작은 줄이 서고,
// 인스펙터 폭은 320 ~ 560 사이에서 기억된다.
//
// 팀은 API 로 심고 afterEach 에서 지운다. Run 을 누르는 둘(실행 띠 · 한 줄 확인)은 격리 mock 인스턴스(NABLA_MOCK_E2E=1)에서만 돈다 - 승인 게이트에서 멈추는 팀라
// 모델 호출은 없다.
import { test, expect } from './nablaTest.js'
import { removeRun, removeTeam } from './cleanup.js'
import { openAgentTeams } from './agentHub.js'
import { UNTITLED_TEAM, expectStudioTeamId, openMoreMenu, openRunHistory, openStudioTeam, saveState, studioRoot, studioTeamId, teamSwitcher, teamName } from './studio.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const MOCK = process.env.NABLA_MOCK_E2E === '1'
const uid = () => Math.random().toString(36).slice(2, 8)
const studio = (page) => studioRoot(page)
const bar = (page) => studio(page).getByTestId('studio-toolbar')
const nodes = (page) => studio(page).locator('.react-flow__node')

const created = []   // 이 스펙이 만든 팀 · run - 실패해도 지운다
const runs = []
test.afterEach(async ({ request }) => {
  for (const id of runs.splice(0)) await removeRun(request, id)
  for (const id of created.splice(0)) await removeTeam(request, id)
})

// ── 팀 만들기 ────────────────────────────────────────────────────────────────────────────────
const edge = (from, to) => ({ from, to, transfer: { mode: 'relay', payload: 'full' } })
const member = (id, title, x, y = 120) => ({ id, agent_ref: id.startsWith('b') ? 'codex' : 'claude', role: { title }, role_prompt: 'Do the work.', output_contract: 'prose', position: { x, y } })
const team = (id, name, list, edges = [], final = list[list.length - 1].id) => ({
  meta: { id, name, version: 1, status: 'draft' },
  graph: { nodes: list, edges, parallel_groups: [], final_output: final },
  policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
})
// a - b 는 이어졌고 c 는 외톨이다 - 외톨이 노드는 지워도 묻지 않는다
const trio = (id, name = `Toolbar ${id}`) => team(id, name, [member('alpha', 'Researcher', 80), member('beta', 'Writer', 380), member('chief', 'Reviewer', 680)], [edge('alpha', 'beta')], 'beta')
// 승인 게이트에서 멈추는 팀 - 도는 상태가 계속 남는다(mock)
const gate = (id) => team(id, `Gate ${id}`, [
  { ...member('drafter', 'Drafter', 80), transport: 'headless' }, { ...member('shipper', 'Shipper', 380), transport: 'headless' },
], [{ ...edge('drafter', 'shipper'), approval: true, handoff: { goal: 'Ship only if good' } }], 'shipper')

async function seed(request, document) {
  const made = await request.post(`${API}/api/structures`, { data: document })
  expect(made.ok(), await made.text()).toBeTruthy()
  created.push(document.meta.id)
}
async function openTeam(page, request, document, viewport = { width: 1280, height: 800 }) {
  await seed(request, document)
  await page.setViewportSize(viewport)
  await page.goto('/')
  await openAgentTeams(page)
  await openStudioTeam(page, document.meta.id)
  await expect(nodes(page)).toHaveCount(document.graph.nodes.length, { timeout: 10000 })
}
// 노드 하나를 Add 메뉴로 놓는다 - 좁은 툴바에서는 Add 단추가 `⋯` 의 `Add node…` 로 접혀 있다
const addAgent = async (page) => {
  const add = studio(page).getByTestId('studio-add')
  if (await add.count()) await add.click()
  else await (await openMoreMenu(page)).getByRole('menuitem', { name: /^Add node/ }).click()
  await page.getByRole('dialog', { name: 'Add node' }).locator('[data-agent-id="claude"]').click()
}
async function startRun(page, request) {
  await page.addInitScript(() => { try { for (const k of ['nabla.workspace', 'nabla.chat.workspace', 'nabla.run.workspace']) localStorage.removeItem(k) } catch {} })
  await studio(page).getByTestId('studio-run').click()
  const sheet = page.getByTestId('run-sheet')
  await sheet.getByPlaceholder('Describe the task for this team').fill('toolbar: draft then ship')
  const posted = page.waitForResponse((r) => r.url().endsWith('/api/runs') && r.request().method() === 'POST')
  await sheet.getByRole('button', { name: 'Run', exact: true }).click()
  runs.push((await (await posted).json()).run_id)
  await expect(page.getByTestId('approvals-bar')).toBeVisible({ timeout: 30000 })
}

// 줄(툴바)의 폭은 창 폭에서 틀(레일 48px 등)을 뺀 값이다. 창 폭으로 못 박은 시험은 틀이 바뀌면 조용히 안 맞는다(옛 사이드바 224px 판의 1024px 창은 800px 줄이었고 레일 판에서는
// 976px 줄이다) - 지금 틀의 몫을 재서 원하는 줄 폭의 창을 구한다.
const COMPACT_BELOW = 856      // BuilderToolbar.jsx 의 같은 이름 - 이 폭 아래면 Add 와 되돌리기가 `⋯` 로 접힌다(문턱 양쪽에서 data-compact 가 뒤집히는 것으로 잰다)
async function setBarWidth(page, width, height = 768) {
  const frame = (page.viewportSize()?.width ?? 0) - await bar(page).evaluate((el) => el.clientWidth)
  expect(frame, 'the frame around the bar is not negative').toBeGreaterThanOrEqual(0)
  await page.setViewportSize({ width: width + frame, height })
  await expect.poll(() => bar(page).evaluate((el) => el.clientWidth), { message: `the bar is ${width}px wide` }).toBe(width)
  // 접힘은 줄 폭을 본 ResizeObserver 가 정한다 - 폭이 맞은 직후 한 프레임은 옛 모양이라(접히기 전의 넓은 묶음이 좁은 줄에 겹쳐 보인다) 접힘이 따라올 때까지 기다린 뒤에 잰다
  await expect(bar(page)).toHaveAttribute('data-compact', width < COMPACT_BELOW ? 'true' : 'false')
}

// 툴바가 한 줄인가 - 보이는 단추 · 글의 세로 가운데가 같고(3px 안), 가로로 넘치지도 서로 포개지지도 않으며, 높이가 한 줄이다.
// 쉬는 `Saved` 는 화면 읽기 프로그램에만 있는 1px 칸(sr-only)이라 보이는 것에서 뺀다
async function expectOneLine(page, label) {
  const m = await bar(page).evaluate((el) => {
    const items = [...el.querySelectorAll('button, [data-testid="save-state"]')].filter((b) => b.offsetParent !== null && b.getBoundingClientRect().width > 1)
    const rects = items.map((b) => b.getBoundingClientRect()).sort((a, b) => a.left - b.left)
    const mid = rects.map((r) => r.top + r.height / 2)
    let overlap = 0
    for (let i = 1; i < rects.length; i++) overlap = Math.max(overlap, rects[i - 1].right - rects[i].left)
    return { n: items.length, spread: Math.max(...mid) - Math.min(...mid), over: el.scrollWidth - el.clientWidth, overlap, height: el.getBoundingClientRect().height }
  })
  expect(m.n, `${label}: something is on the bar`).toBeGreaterThan(2)
  expect(m.over, `${label}: the bar overflows sideways`).toBeLessThanOrEqual(0)
  expect(m.overlap, `${label}: two items sit on top of each other`).toBeLessThanOrEqual(1.5)      // 묶음 단추의 맞닿은 테두리 1px 는 겹침이 아니다
  expect(m.spread, `${label}: the items are not on one line`).toBeLessThan(3)
  expect(m.height, `${label}: the bar is taller than one line`).toBeLessThan(60)
}

// ── 1 주 동작은 하나 ─────────────────────────────────────────────────────────────────────────
test('the toolbar has exactly one primary button, Run - also while the team has unsaved changes', async ({ page, request }) => {
  await openTeam(page, request, trio('tb1_' + uid()))
  const primary = bar(page).locator('.btn-primary')
  await expect(primary).toHaveCount(1)
  await expect(primary).toHaveAttribute('data-testid', 'studio-run')
  await expect(primary).toHaveText('Run')
  await addAgent(page)                                                   // 바꾼다 - Save 가 서지만 보조 모양이다
  const save = studio(page).getByTestId('studio-save')
  await expect(save).toBeVisible()
  await expect(save).toHaveClass(/btn-secondary/)
  await expect(primary).toHaveCount(1)
  await expect(primary).toHaveAttribute('data-testid', 'studio-run')
})

// ── 2 한 줄 ──────────────────────────────────────────────────────────────────────────────────
test('the toolbar stays on one line at 1024x768: a new team, unsaved changes, 12 warnings with a long name', async ({ page, request }) => {
  const id = 'tb2_' + uid()
  const loose = Array.from({ length: 13 }, (_, i) => member(`n${i + 1}`, `Worker ${i + 1}`, 80 + (i % 4) * 300, 120 + Math.floor(i / 4) * 100))
  await openTeam(page, request, team(id, 'A team with a very long name that keeps going and going, past any sensible width', loose, [], 'n2'), { width: 1024, height: 768 })
  await expect(studio(page).getByTestId('issues-button')).toHaveAccessibleName('12 warnings', { timeout: 15000 })
  await expect(teamSwitcher(page)).toHaveAttribute('title', /A team with a very long name/)             // 잘린 이름은 툴팁에 온전히 있다
  expect((await teamSwitcher(page).boundingBox()).width).toBeLessThanOrEqual(260)                       // 이름 단추는 16rem 에서 멈춘다
  await expectOneLine(page, '12 warnings and a long name')
  await addAgent(page)
  await expect(studio(page).getByTestId('studio-save')).toBeVisible()
  await expectOneLine(page, 'unsaved changes on top of the warnings')
  // 가장 좁은 줄 둘 - 접히기 직전(접지 않은 툴바가 가장 붐비는 때)과 접힌 뒤. 옛 사이드바 판의 1024px 창이 만들던 800px 줄이 후자다
  for (const width of [COMPACT_BELOW, 800]) {
    await setBarWidth(page, width)
    await expectOneLine(page, `unsaved changes on top of the warnings in a ${width}px bar`)
  }
  await page.setViewportSize({ width: 1024, height: 768 })
  // 새 팀 - 노드가 없으면 저장 상태 자리가 비고(툴바에 안내 글이 없다) 빈 캔버스가 Add node 를 말한다
  await teamSwitcher(page).click()
  await studio(page).getByTestId('team-switcher-new').click()
  await page.getByTestId('ask-box').getByRole('button', { name: 'Discard', exact: true }).click()      // 바뀐 것이 있어 먼저 묻는다(이름은 묻지 않는다, D532)
  await expect(page.getByTestId('ask-box')).toHaveCount(0)
  await expect(studio(page).getByTestId('empty-canvas')).toBeVisible()
  await expect(bar(page)).not.toContainText('Add a node to start')
  await expect(saveState(page)).toHaveCount(0)
  await expectOneLine(page, 'a new empty team')
})

test('the toolbar stays on one line at 1024x768 while a run is in progress', async ({ page, request }) => {
  test.skip(!MOCK, 'Presses Run - needs the isolated mock instance (NABLA_MOCK_E2E=1).')
  await openTeam(page, request, gate('tb2r_' + uid()), { width: 1024, height: 768 })
  await startRun(page, request)
  await expect(studio(page).getByTestId('studio-stop')).toBeVisible()
  await expect(bar(page).locator('.btn-primary')).toHaveCount(0)         // 도는 동안 Run 자리는 Stop(보조)이다
  await expectOneLine(page, 'a run in progress')
})

// ── 3 접힘 ───────────────────────────────────────────────────────────────────────────────────
test('a wide window shows Add and Undo / Redo on the bar; a narrow one folds them into the more menu', async ({ page, request }) => {
  await openTeam(page, request, trio('tb3_' + uid()), { width: 1440, height: 900 })
  await expect(bar(page)).toHaveAttribute('data-compact', 'false')
  for (const id of ['studio-add', 'studio-undo', 'studio-redo']) await expect(studio(page).getByTestId(id)).toBeVisible()
  const wide = await openMoreMenu(page)
  await expect(wide.getByRole('menuitem', { name: /^Add node/ })).toHaveCount(0)
  await page.keyboard.press('Escape')

  // 접힘은 줄의 폭에 걸려 있다 - 문턱 양쪽 40px 의 줄에서 뒤집힌다(1024px 창이 접히는지는 틀이 정한다: 레일 판에서는 976px 줄이라 접히지 않는다)
  await setBarWidth(page, COMPACT_BELOW + 40)
  await expect(bar(page)).toHaveAttribute('data-compact', 'false')
  await setBarWidth(page, COMPACT_BELOW - 40)
  await expect(bar(page)).toHaveAttribute('data-compact', 'true')
  for (const id of ['studio-add', 'studio-undo', 'studio-redo']) await expect(studio(page).getByTestId(id)).toHaveCount(0)
  const narrow = await openMoreMenu(page)
  await expect(narrow.getByRole('menuitem', { name: /^Add node/ })).toBeVisible()
  await expect(narrow.getByRole('menuitem', { name: /^Undo/ })).toHaveAttribute('aria-disabled', 'true')      // 되돌릴 것이 없다
  await expect(narrow.getByRole('menuitem', { name: /^Redo/ })).toHaveAttribute('aria-disabled', 'true')
  // `Add node…` 가 Add 메뉴를 연다 - 노드를 놓으면 Undo 가 켜지고, 메뉴에서 되돌린다
  await narrow.getByRole('menuitem', { name: /^Add node/ }).click()
  await page.getByRole('dialog', { name: 'Add node' }).locator('[data-agent-id="claude"]').click()
  await expect(nodes(page)).toHaveCount(4)
  const again = await openMoreMenu(page)
  await expect(again.getByRole('menuitem', { name: /^Undo/ })).not.toHaveAttribute('aria-disabled', 'true')
  await again.getByRole('menuitem', { name: /^Undo/ }).click()
  await expect(nodes(page)).toHaveCount(3)
})

// ── 4 팀 고르기 ──────────────────────────────────────────────────────────────────────────────
test('the team switcher opens, filters a long list, picks a team and starts a new one', async ({ page, request }) => {
  const token = uid()
  const ids = Array.from({ length: 9 }, (_, i) => `tb4_${token}_${i}`)
  for (const [i, id] of ids.entries()) await seed(request, team(id, `Switcher ${token} ${String.fromCharCode(65 + i)}`, [member('solo', 'Solo', 80)]))
  await openTeam(page, request, trio('tb4_' + token + '_main', `Switcher ${token} main`))
  await expect(teamName(page)).toHaveText(`Switcher ${token} main`)
  await expect(teamSwitcher(page)).toHaveAttribute('aria-haspopup', 'listbox')
  await teamSwitcher(page).click()
  const list = page.getByRole('listbox', { name: 'Teams' })
  await expect(list).toBeVisible()
  await expect(list.getByRole('option').first()).toBeVisible()
  expect(await list.getByRole('option').count()).toBeGreaterThanOrEqual(10)
  await expect(list.locator('[aria-selected="true"]')).toHaveAttribute('data-team-id', 'tb4_' + token + '_main')
  // 길면 찾기 칸이 선다 - 글자를 치면 줄고 Enter 가 첫 항목을 고른다
  const search = page.getByRole('textbox', { name: 'Search teams' })
  await expect(search).toBeFocused()
  await search.fill(`${token} C`)
  await expect(list.getByRole('option')).toHaveCount(1)
  await search.press('Enter')
  await expectStudioTeamId(page, ids[2])
  await expect(list).toHaveCount(0)
  await expect(teamSwitcher(page)).toBeFocused()                         // 고르면 닫히고 포커스는 단추로 돌아온다
  // 방향키 - 다시 열어 하나 아래의 팀을 고른다
  await teamSwitcher(page).click()
  await page.getByRole('textbox', { name: 'Search teams' }).press('ArrowDown')
  await expect(list.getByRole('option').first()).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(list).toHaveCount(0)
  // New team - 이름을 묻지 않고 빈 새 팀이 열린다(D532). 목록에서는 저장 전이라 `Unsaved` 가 붙는다
  await teamSwitcher(page).click()
  await studio(page).getByTestId('team-switcher-new').click()
  await expect(page.getByTestId('ask-box')).toHaveCount(0)
  await expect(teamName(page)).toHaveText(UNTITLED_TEAM)
  await expect(studio(page).getByTestId('empty-canvas')).toBeVisible()
  await teamSwitcher(page).click()
  await expect(list.locator('[aria-selected="true"]')).toContainText(UNTITLED_TEAM)
  await expect(list.locator('[aria-selected="true"]')).toContainText('Unsaved')
  await page.keyboard.press('Escape')
  expect(await studioTeamId(page)).toMatch(/^draft_/)                    // 자리표 id - 저장된 팀과 겹치지 않는다
})

// ── 5 Save ───────────────────────────────────────────────────────────────────────────────────
test('Save appears only while there are unsaved changes; Ctrl+S saves and the status text follows', async ({ page, request }) => {
  const id = 'tb5_' + uid()
  await openTeam(page, request, trio(id))
  // 쉬는 `Saved` 는 화면 읽기 프로그램에만 있다 - 툴바에 보이는 글은 바뀐 것이 있을 때의 `Unsaved changes` 뿐이다
  const shownWidth = async () => (await saveState(page).boundingBox())?.width ?? 0
  await expect(saveState(page)).toHaveText('Saved')
  await expect(saveState(page)).toHaveAttribute('data-dirty', 'false')
  expect(await shownWidth()).toBeLessThanOrEqual(1)
  await expect(studio(page).getByTestId('studio-save')).toHaveCount(0)
  await addAgent(page)
  await expect(saveState(page)).toHaveText('Unsaved changes')
  await expect(saveState(page)).toHaveAttribute('data-dirty', 'true')
  expect(await shownWidth()).toBeGreaterThan(1)
  const save = studio(page).getByTestId('studio-save')
  await expect(save).toBeVisible()
  await expect(save).toHaveAttribute('title', 'Save (Ctrl+S)')
  const saved = page.waitForResponse((r) => new URL(r.url()).pathname === '/api/structures' && r.request().method() === 'POST')
  await page.keyboard.press('Control+s')
  expect((await saved).ok()).toBeTruthy()
  await expect(saveState(page)).toHaveText('Saved')
  expect(await shownWidth()).toBeLessThanOrEqual(1)
  await expect(save).toHaveCount(0)
  await expect(page.getByTestId('toast')).toContainText('Saved')         // 알림은 아래 가운데의 Toast 다
  expect((await (await request.get(`${API}/api/structures/${id}`)).json()).graph.nodes).toHaveLength(4)
})

// ── 6 Space + 끌기 ───────────────────────────────────────────────────────────────────────────
const matrix = async (page) => {
  const t = await studio(page).locator('.react-flow__viewport').evaluate((el) => getComputedStyle(el).transform)
  const [, , , , x, y] = t.match(/matrix\(([^)]+)\)/)[1].split(',').map(Number)
  return { x, y }
}
async function settled(page) {
  let last = JSON.stringify(await matrix(page))
  for (let i = 0; i < 20; i++) {
    await page.waitForTimeout(150)
    const now = JSON.stringify(await matrix(page))
    if (now === last) return
    last = now
  }
}
// 노드의 흐름 좌표(화면 좌표가 아니다) - 노드를 고르면 인스펙터가 열려 캔버스 폭이 바뀌고 화면이 다시 맞춰지는 동안에도 값이 그대로다. id 로 키를 잡는다
const flowBoxes = (page) => nodes(page).evaluateAll((els) => Object.fromEntries(els.map((el) => {
  const at = el.style.transform.match(/translate\((-?[\d.]+)px,\s*(-?[\d.]+)px\)/)
  return [el.getAttribute('data-id'), { x: Number(at[1]), y: Number(at[2]), h: el.offsetHeight }]
})))
test('Space + a left drag moves the canvas, a plain drag draws a selection box', async ({ page, request }) => {
  await openTeam(page, request, trio('tb6_' + uid()))
  await settled(page)
  const pane = await studio(page).locator('.react-flow__pane').boundingBox()
  const from = { x: pane.x + pane.width / 2, y: pane.y + 50 }
  const before = await matrix(page)
  // 평범한 끌기 - 상자가 그려지고 캔버스는 그대로다
  await page.mouse.move(from.x, from.y)
  await page.mouse.down()
  await page.mouse.move(from.x + 90, from.y + 40, { steps: 5 })
  await expect(studio(page).locator('.react-flow__selection')).toHaveCount(1)
  await page.mouse.up()
  expect(await matrix(page)).toEqual(before)
  // Space 를 누르고 끌기 - 상자는 없고 캔버스가 끌린 만큼 움직인다. 커서는 손 모양이다
  await studio(page).locator('.react-flow__pane').click({ position: { x: 20, y: 20 } })       // 상자가 만든 선택을 비운다
  await page.keyboard.down('Space')
  await expect(studio(page).locator('.canvas-panning')).toHaveCount(1)
  await expect(studio(page).locator('.react-flow__pane')).toHaveCSS('cursor', 'grab')
  await page.mouse.move(from.x, from.y)
  await page.mouse.down()
  await page.mouse.move(from.x + 90, from.y + 40, { steps: 5 })
  await expect(studio(page).locator('.react-flow__selection')).toHaveCount(0)
  await page.mouse.up()
  await page.keyboard.up('Space')
  const panned = await matrix(page)
  expect(Math.round(panned.x - before.x)).toBe(90)
  expect(Math.round(panned.y - before.y)).toBe(40)
  await expect(studio(page).locator('.canvas-panning')).toHaveCount(0)
  // 놓으면 상자 고르기로 돌아온다
  await page.mouse.move(from.x, from.y)
  await page.mouse.down()
  await page.mouse.move(from.x + 90, from.y + 40, { steps: 5 })
  await expect(studio(page).locator('.react-flow__selection')).toHaveCount(1)
  await page.mouse.up()
  expect(await matrix(page)).toEqual(panned)
})

const expectNoEdit = (page) => expect(saveState(page)).toHaveAttribute('data-dirty', 'false')       // 노드를 끌었다면 좌표가 바뀌어 저장 상태가 달라졌을 것이다
test('Space + drag that starts on a node moves the canvas, not the node; Space inside a text field stays a space', async ({ page, request }) => {
  await openTeam(page, request, trio('tb6n_' + uid()))
  await settled(page)
  const node = nodes(page).first()
  const first = await node.boundingBox()
  const other = await nodes(page).nth(1).boundingBox()
  const before = await matrix(page)
  await page.keyboard.down('Space')
  await page.mouse.move(first.x + first.width / 2, first.y + first.height / 2)
  await page.mouse.down()
  await page.mouse.move(first.x + first.width / 2 + 70, first.y + first.height / 2 + 30, { steps: 5 })
  await page.mouse.up()
  await page.keyboard.up('Space')
  const after = await matrix(page)
  expect(Math.round(after.x - before.x)).toBe(70)
  expect(Math.round(after.y - before.y)).toBe(30)
  const moved = await node.boundingBox()
  const otherMoved = await nodes(page).nth(1).boundingBox()
  expect(Math.round(moved.x - first.x)).toBe(70)                        // 두 노드가 같이 움직였다 - 캔버스가 움직인 것이다
  expect(Math.round(otherMoved.x - other.x)).toBe(70)
  await expectNoEdit(page)
  // 글을 치는 칸에서는 Space 가 글자다 - 캔버스는 손 모양이 되지 않는다
  await studio(page).getByTestId('studio-add').click()
  const search = page.getByRole('textbox', { name: 'Search agents' })
  if (await search.count()) {
    await expect(search).toBeFocused()
    await page.keyboard.press('Space')
    await expect(studio(page).locator('.canvas-panning')).toHaveCount(0)
    await expect(search).toHaveValue(' ')
  }
})

// ── 7 단축키 표기는 그 판의 것 ───────────────────────────────────────────────────────────────
test('shortcut hints read Ctrl on Windows and Linux', async ({ page, request }) => {
  await openTeam(page, request, trio('tb7w_' + uid()), { width: 1440, height: 900 })
  await addAgent(page)
  await expect(studio(page).getByTestId('studio-undo')).toHaveAttribute('title', 'Undo (Ctrl+Z)')
  await expect(studio(page).getByTestId('studio-redo')).toHaveAttribute('title', 'Redo (Ctrl+Shift+Z)')
  await expect(studio(page).getByTestId('studio-save')).toHaveAttribute('title', 'Save (Ctrl+S)')
  await page.getByTestId('studio-more').click()
  await page.getByRole('menuitem', { name: /^Keyboard shortcuts/ }).click()
  const keys = page.getByTestId('shortcuts-keys')
  await expect(keys).toContainText('Ctrl+S')
  await expect(keys).toContainText('Ctrl+Shift+Z')
  await expect(keys).not.toContainText('⌘')
})

test('shortcut hints read ⌘ on a Mac', async ({ page, request }) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'platform', { get: () => 'MacIntel' })
    Object.defineProperty(navigator, 'userAgentData', { get: () => ({ platform: 'macOS' }) })
  })
  await openTeam(page, request, trio('tb7m_' + uid()), { width: 1440, height: 900 })
  await addAgent(page)
  await expect(studio(page).getByTestId('studio-undo')).toHaveAttribute('title', 'Undo (⌘Z)')
  await expect(studio(page).getByTestId('studio-redo')).toHaveAttribute('title', 'Redo (⇧⌘Z)')
  await expect(studio(page).getByTestId('studio-save')).toHaveAttribute('title', 'Save (⌘S)')
  await nodes(page).first().click({ button: 'right' })                  // 오른쪽 클릭 메뉴의 Copy · Duplicate 도 같은 표기다
  const menu = page.getByRole('menu', { name: 'Node actions' })
  await expect(menu.getByRole('menuitem', { name: /^Copy/ })).toContainText('⌘C')
  await expect(menu.getByRole('menuitem', { name: /^Duplicate/ })).toContainText('⌘D')
  await page.keyboard.press('Escape')
  await page.getByTestId('studio-more').click()
  await page.getByRole('menuitem', { name: /^Keyboard shortcuts/ }).click()
  await expect(page.getByTestId('shortcuts-keys')).toContainText('⌘S')
  await expect(page.getByTestId('shortcuts-keys')).toContainText('⇧⌘Z')
})

// ── 8 고른 노드 위의 줄 ──────────────────────────────────────────────────────────────────────
test('picking a node raises a bar with Duplicate, Delete and a menu; Duplicate adds a copy, Delete removes it', async ({ page, request }) => {
  await openTeam(page, request, trio('tb8_' + uid()))
  await settled(page)
  const lone = nodes(page).filter({ hasText: 'Reviewer' })
  await lone.click()
  const selection = studio(page).getByTestId('selection-bar')
  await expect(selection).toBeVisible()
  for (const name of ['Duplicate', 'Delete', 'Node actions']) await expect(selection.getByRole('button', { name })).toBeVisible()
  await settled(page)                                                   // 인스펙터가 열리며 캔버스가 다시 맞춰진다 - 멈춘 뒤에 잰다
  const bb = await selection.boundingBox()
  const nb = await lone.boundingBox()
  expect(bb.y + bb.height).toBeLessThanOrEqual(nb.y + 1)               // 노드 위에 선다
  expect(Math.abs(bb.x + bb.width / 2 - (nb.x + nb.width / 2))).toBeLessThan(6)
  // Duplicate - 사본이 생기고 그 사본이 골라진다
  await selection.getByRole('button', { name: 'Duplicate' }).click()
  await expect(nodes(page)).toHaveCount(4)
  await expect(saveState(page)).toHaveAttribute('data-dirty', 'true')
  await expect(selection).toBeVisible()
  // `⋯` 는 오른쪽 클릭 메뉴를 연다 - 항목은 모두 menuitem 이다
  await selection.getByRole('button', { name: 'Node actions' }).click()
  const menu = page.getByRole('menu', { name: 'Node actions' })
  await expect(menu).toBeVisible()
  for (const name of ['Add skill', 'Add eval', 'Duplicate', 'Copy', 'Delete']) await expect(menu.getByRole('menuitem', { name: new RegExp(`^${name}`) })).toBeVisible()
  expect(await menu.getByRole('menuitem').count()).toBe(await menu.locator('button').count())
  await page.keyboard.press('Escape')
  await expect(menu).toHaveCount(0)
  // Delete - 외톨이 사본은 묻지 않고 지워진다
  await selection.getByRole('button', { name: 'Delete' }).click()
  await expect(nodes(page)).toHaveCount(3)
  await expect(selection).toHaveCount(0)                                // 고른 것이 없으니 줄도 없다
  // 이어진 노드는 지우기 전에 묻는다 - 취소하면 그대로다
  await nodes(page).filter({ hasText: 'Researcher' }).click()
  await studio(page).getByTestId('selection-bar').getByRole('button', { name: 'Delete' }).click()
  await expect(page.getByTestId('ask-box')).toContainText('Delete')
  await expect(page.getByTestId('ask-box').getByRole('button', { name: 'Cancel', exact: true })).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(nodes(page)).toHaveCount(3)
})

test('the bar waits while a selection box is being drawn and stands over the group afterwards', async ({ page, request }) => {
  await openTeam(page, request, trio('tb8b_' + uid()))
  await settled(page)
  const pane = await studio(page).locator('.react-flow__pane').boundingBox()
  const all = await Promise.all([0, 1, 2].map((i) => nodes(page).nth(i).boundingBox()))
  const left = Math.min(...all.map((b) => b.x)) - 30
  const right = Math.max(...all.map((b) => b.x + b.width)) + 30
  const top = Math.min(...all.map((b) => b.y)) - 30
  const bottom = Math.max(...all.map((b) => b.y + b.height)) + 30
  expect(top).toBeGreaterThan(pane.y + 60)
  await page.mouse.move(left, top)
  await page.mouse.down()
  await page.mouse.move(right, bottom, { steps: 8 })
  await expect(studio(page).getByTestId('selection-bar')).toHaveCount(0)        // 그리는 동안은 깜빡이지 않는다
  await page.mouse.up()
  await expect(studio(page).getByTestId('selection-bar')).toBeVisible()
  await expect(studio(page).getByTestId('multi-select')).toContainText('3 nodes selected')
})

// ── 9 단축키 창 ──────────────────────────────────────────────────────────────────────────────
test('Keyboard shortcuts opens from the more menu, lists what the canvas does, and Esc closes it back to the menu button', async ({ page, request }) => {
  await openTeam(page, request, trio('tb9_' + uid()))
  const menu = await openMoreMenu(page)
  await menu.getByRole('menuitem', { name: /^Keyboard shortcuts/ }).click()
  const dialog = page.getByRole('dialog', { name: 'Keyboard shortcuts' })
  await expect(dialog).toBeVisible()
  for (const row of ['Undo', 'Redo', 'Copy', 'Paste', 'Duplicate', 'Select all', 'Save', 'Delete the selection', 'Clear the selection',
    'Move the canvas', 'Zoom', 'Select several nodes', 'Add or remove one node', 'Node actions']) await expect(dialog).toContainText(row)
  await expect(dialog.getByTestId('shortcuts-mouse')).toContainText('Space')
  await expect(dialog).not.toContainText('An edge that points backwards becomes a loop.')     // 키가 아닌 설명 줄은 걷었다
  await expect(page.getByRole('dialog', { name: 'Canvas controls' })).toHaveCount(0)    // 마우스가 떠나면 닫히던 옛 팝오버는 없다
  await page.mouse.move(5, 5)
  await expect(dialog).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  await expect(studio(page).getByTestId('studio-more')).toBeFocused()
  // `?` - 글을 치는 중이 아니면 같은 창이 열린다
  await studio(page).locator('.react-flow__pane').click({ position: { x: 30, y: 30 } })
  await page.keyboard.press('Shift+Slash')
  await expect(dialog).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
})

// ── 10 인스펙터 폭 ───────────────────────────────────────────────────────────────────────────
const INSPECTOR_KEY = 'nabla.build.inspectorWidth'
test('the inspector is 360px, resizes between 320 and 560 by dragging its left edge, and remembers the width', async ({ page, request }) => {
  const id = 'tb10_' + uid()
  await page.addInitScript((key) => { try { if (!sessionStorage.getItem('tb10-seeded')) { localStorage.removeItem(key); sessionStorage.setItem('tb10-seeded', '1') } } catch {} }, INSPECTOR_KEY)
  await openTeam(page, request, trio(id))
  await nodes(page).first().click()
  const inspector = studio(page).getByTestId('inspector')
  const handle = studio(page).getByTestId('inspector-resize')
  const width = async () => Math.round((await inspector.boundingBox()).width)
  await expect(handle).toHaveAttribute('role', 'separator')
  await expect(handle).toHaveAttribute('aria-orientation', 'vertical')
  expect(await width()).toBe(360)
  await expect(handle).toHaveAttribute('aria-valuenow', '360')
  await expect(handle).toHaveAttribute('aria-valuemin', '320')
  await expect(handle).toHaveAttribute('aria-valuemax', '560')
  const drag = async (dx) => {
    const box = await handle.boundingBox()
    const x = box.x + box.width / 2
    await page.mouse.move(x, box.y + 300)
    await page.mouse.down()
    await page.mouse.move(x + dx, box.y + 300, { steps: 6 })
    await page.mouse.up()
  }
  await drag(-100)                                                     // 왼쪽으로 끌면 넓어진다
  expect(await width()).toBe(460)
  await drag(-600)
  expect(await width()).toBe(560)                                      // 560 에서 멈춘다
  await drag(600)
  expect(await width()).toBe(320)                                      // 320 에서 멈춘다
  expect(await page.evaluate((key) => localStorage.getItem(key), INSPECTOR_KEY)).toBe('320')
  // 키보드 - ← 는 넓히고 → 는 좁힌다
  await handle.focus()
  await page.keyboard.press('ArrowLeft')
  expect(await width()).toBe(336)
  await page.keyboard.press('ArrowRight')
  expect(await width()).toBe(320)
  // 새로 고쳐도 기억한다
  await page.reload()
  await openAgentTeams(page)
  await openStudioTeam(page, id)
  await nodes(page).first().click()
  expect(await width()).toBe(320)
  // 두 번 누르면 처음 폭으로 돌아간다
  await handle.dblclick()
  expect(await width()).toBe(360)
  expect(await page.evaluate((key) => localStorage.getItem(key), INSPECTOR_KEY)).toBe('360')
})

// ── 11 실행 띠 · 승인 막대 ───────────────────────────────────────────────────────────────────
test('the run status sits in the canvas header, or in the strip while Sessions covers the canvas, and the question moves into its conversation', async ({ page, request }) => {
  test.skip(!MOCK, 'Presses Run - needs the isolated mock instance (NABLA_MOCK_E2E=1).')
  await openTeam(page, request, gate('tb11_' + uid()))
  await expect(studio(page).getByTestId('build-progress')).toHaveCount(0)
  await startRun(page, request)
  const strip = studio(page).getByTestId('build-progress')
  // 상태 글은 캔버스 머리의 글 하나다(D552) — 띠에는 없다. 사람을 기다리는 동안 그 글은 Needs you 다
  const head = studio(page).getByTestId('canvas-header')
  await expect(head.getByTestId('run-status')).toHaveText(/Running|Needs you/)
  await expect(strip.getByTestId('run-status')).toHaveCount(0)
  await expect(strip.getByTestId('run-elapsed')).toBeVisible()
  await expect(strip).toContainText('1/2 steps finished')
  await expect(bar(page).getByTestId('run-status')).toHaveCount(0)      // 툴바에는 상태 글이 없다
  await expect(bar(page).getByTestId('run-view')).toHaveCount(0)
  await expect(strip.getByRole('button', { name: /^Open in Runs/ })).toBeVisible()
  // 승인 막대의 머리는 id 가 아니라 역할 제목이다
  const approvals = page.getByTestId('approvals-bar')
  await expect(approvals).toContainText('Shipper needs your approval')
  await expect(head.getByTestId('run-status')).toHaveText('Needs you')
  await expect(approvals.getByRole('button', { name: 'Review', exact: true })).toBeVisible()
  // Sessions - 기다리는 단계의 대화가 열리고 물음은 그 안에 선다(막대는 같은 물음을 되풀이하지 않는다)
  await strip.getByTestId('run-view-sessions').click()
  await expect(strip.getByTestId('run-view-sessions')).toBeChecked()
  const sessions = studio(page).getByTestId('run-sessions')
  await expect(sessions.getByTestId('session').getByTestId('approve-box')).toBeVisible()
  await expect(approvals).toHaveCount(0)
  // 대화가 머리까지 덮는 동안 상태 글은 띠에 있다 — 상태는 보이는 자리 한 곳에만 선다(D552)
  await expect(strip.getByTestId('run-status')).toHaveText('Needs you')
  await expect(strip.getByTestId('run-status')).toBeVisible()
  await expect(head.getByTestId('run-status')).toHaveCount(0)
  // Canvas 로 돌아오면 막대와 머리의 글이 다시 선다
  await strip.getByTestId('run-view-canvas').click()
  await expect(sessions).toHaveCount(0)
  await expect(strip.getByTestId('run-status')).toHaveCount(0)
  await expect(head.getByTestId('run-status')).toHaveText('Needs you')
  await approvals.getByRole('button', { name: 'Reject', exact: true }).click()
  await expect(head.getByTestId('run-status')).toHaveText(/Stopped/, { timeout: 30000 })
})

// ── 12 여러 노드 ─────────────────────────────────────────────────────────────────────────────
test('several nodes: a face row without ids, axis icons that really align, and Delete 3 nodes', async ({ page, request }) => {
  await openTeam(page, request, team('tb12_' + uid(), 'Toolbar multi', [
    member('node_alpha', 'Researcher', 80, 120), member('node_beta', 'Writer', 380, 260), member('node_gamma', 'Reviewer', 680, 190),
  ], [edge('node_alpha', 'node_beta')], 'node_beta'))
  await settled(page)
  await studio(page).locator('.react-flow__pane').click({ position: { x: 30, y: 30 } })
  await page.keyboard.press('Control+a')
  const panel = studio(page).getByTestId('multi-select')
  await expect(panel).toContainText('3 nodes selected')
  const faces = panel.getByTestId('multi-select-faces').getByRole('listitem')
  await expect(faces).toHaveCount(3)
  await expect(faces.nth(0)).toHaveAttribute('title', 'Researcher')
  for (const raw of ['node_alpha', 'node_beta', 'node_gamma']) await expect(panel).not.toContainText(raw)     // 날 id 는 어디에도 없다
  // 복사 키는 단추 글이 아니라 툴팁이다
  const copy = panel.getByRole('button', { name: 'Copy', exact: true })
  await expect(copy).toHaveText('Copy')
  await expect(copy).toHaveAttribute('title', 'Copy (Ctrl+C)')
  // 정렬 단추는 이름이 있는 아이콘이다 - 둘째 묶음(고르게 놓기)은 노드가 셋 이상일 때만 선다
  for (const name of ['Align left edges', 'Align vertical centers', 'Align right edges', 'Align top edges', 'Align horizontal centers', 'Align bottom edges',
    'Even horizontal spacing', 'Even vertical spacing']) await expect(panel.getByRole('button', { name })).toBeVisible()
  const lefts = async () => Object.fromEntries(Object.entries(await flowBoxes(page)).map(([id, b]) => [id, Math.round(b.x)]))
  const bottoms = async () => Object.values(await flowBoxes(page)).map((b) => Math.round(b.y + b.h))
  const before = await lefts()
  await panel.getByRole('button', { name: 'Align left edges' }).click()
  await expect.poll(async () => new Set(Object.values(await lefts())).size).toBe(1)
  expect(Object.values(await lefts())[0]).toBe(Math.min(...Object.values(before)))     // 가장 왼쪽 노드의 변에 모인다(오른쪽이 아니다)
  await page.keyboard.press('Control+z')                                // 되돌리면 자리가 돌아온다 - 두 축을 다 맞추면 노드가 한 자리에 포개진다
  await expect.poll(lefts).toEqual(before)
  await page.keyboard.press('Control+a')                                // 되돌리기는 선택을 비운다 - 다시 고른다
  await panel.getByRole('button', { name: 'Align bottom edges' }).click()
  await expect.poll(async () => new Set(await bottoms()).size).toBe(1)
  // 둘만 고르면 고르게 놓기가 없다
  await nodes(page).nth(0).click()
  await nodes(page).nth(1).click({ modifiers: ['Shift'] })
  await expect(panel).toContainText('2 nodes selected')
  await expect(panel.getByRole('button', { name: 'Even horizontal spacing' })).toHaveCount(0)
  await expect(panel.getByRole('button', { name: 'Align left edges' })).toBeVisible()
  // 셋을 다시 골라 지운다 - 이어진 노드가 있어 먼저 묻는다
  await page.keyboard.press('Control+a')
  await panel.getByRole('button', { name: 'Delete 3 nodes' }).click()
  await page.getByTestId('ask-box').getByRole('button', { name: 'Delete', exact: true }).click()
  await expect(nodes(page)).toHaveCount(0)
})

// ── 13 Add 메뉴 ──────────────────────────────────────────────────────────────────────────────
test('the Add menu has face, name and model per agent, a name-only row per function, and Show all for long team lists', async ({ page, request }) => {
  const token = uid()
  for (let i = 0; i < 13; i++) await seed(request, team(`tb13_${token}_${i}`, `Nest ${token} ${String(i).padStart(2, '0')}`, [member('solo', 'Solo', 80)]))
  await openTeam(page, request, trio('tb13_' + token + '_main'))
  await studio(page).getByTestId('studio-add').click()
  const menu = page.getByRole('dialog', { name: 'Add node' })
  await expect(menu).toBeVisible()
  await expect(menu.getByText('Agents', { exact: true })).toBeVisible()
  // 머리 글의 설명 툴팁과 모노스페이스 id 줄이 없다
  await expect(menu.getByTitle(/One node = one agent/)).toHaveCount(0)
  await expect(menu.getByTitle(/Code, not a model/)).toHaveCount(0)
  await expect(menu.locator('.font-mono')).toHaveCount(0)
  const claude = menu.locator('[data-agent-id="claude"]')
  await expect(claude.locator('.agent-face')).toHaveCount(1)
  await expect(claude).toContainText('Claude Code')
  await expect(claude).not.toContainText('claude-code')
  // 에이전트가 많으면 찾기 칸이 서고 이름이 있다
  const agents = await menu.locator('[data-agent-id]').count()
  if (agents > 8) await expect(menu.getByRole('textbox', { name: 'Search agents' })).toBeVisible()
  // 함수 - 줄은 이름 하나이고 한 문장 요약은 역할 프리셋처럼 줄의 툴팁이다(D749). 긴 설명은 넣은 뒤 인스펙터의 Function 칸 ⓘ 에 있어 여기 ⓘ 는 없다(D750)
  const vote = menu.getByRole('button', { name: /^Vote/ })
  await expect(vote).toHaveText('Vote')
  await expect(vote).toHaveAttribute('title', 'Counts votes and picks a winner')
  await expect(menu.getByRole('button', { name: 'About Vote' })).toHaveCount(0)
  await expect(menu.locator('button button')).toHaveCount(0)
  await expect(vote.locator('button')).toHaveCount(0)
  // 역할 프리셋 - 이름만 보이고 한 줄 설명은 툴팁이다
  const reviewer = menu.getByRole('button', { name: 'Reviewer', exact: true })
  await expect(reviewer).toHaveText('Reviewer')
  await expect(reviewer).toHaveAttribute('title', /pass or fail/)
  // 중첩 팀 목록 - 줄은 이름 하나(노드 수는 툴팁)이고, 12 에서 말없이 자르지 않고 Show all 이 선다
  await expect(menu.getByText('Team (nested)', { exact: true })).toBeVisible()
  const teamRows = () => menu.locator('button[data-org-id]')
  await expect(teamRows()).toHaveCount(12)
  await expect(teamRows().filter({ hasText: /\d+ nodes?$/ })).toHaveCount(0)
  const showAll = menu.getByRole('button', { name: /^Show all \d+ teams$/ })
  await expect(showAll).toBeVisible()
  await showAll.click()
  expect(await teamRows().count()).toBeGreaterThan(12)
  await expect(showAll).toHaveCount(0)
  const nested = menu.locator(`button[data-org-id="tb13_${token}_0"]`)
  await expect(nested).toHaveText(`Nest ${token} 00`)
  await expect(nested).toHaveAttribute('title', `Nest ${token} 00 · 1 node`)
  await expect(menu.getByRole('textbox', { name: 'Search teams' })).toBeVisible()
})

// ── 14 Export team… ──────────────────────────────────────────────────────────────────────────
test('Export team… downloads the saved version and says so when there are unsaved changes', async ({ page, request }) => {
  const id = 'tb14_' + uid()
  await openTeam(page, request, trio(id))
  const exportItem = async () => (await openMoreMenu(page)).getByRole('menuitem', { name: /^Export team/ })
  const item = await exportItem()
  await expect(item).not.toHaveAttribute('aria-disabled', 'true')
  const [first] = await Promise.all([page.waitForEvent('download'), item.click()])
  expect(first.suggestedFilename()).toBe(`${id}.nabla.zip`)
  await expect(page.getByTestId('toast')).toHaveText('Exported')
  await addAgent(page)                                                   // 바꿨다 - 내려가는 것은 여전히 저장본이다
  const [second] = await Promise.all([page.waitForEvent('download'), (await exportItem()).click()])
  expect(second.suggestedFilename()).toBe(`${id}.nabla.zip`)
  await expect(page.getByTestId('toast')).toHaveText('Exported the saved version')
})

test('a team that was never saved has nothing to export', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  await page.goto('/')
  await openStudioTeam(page, '__new__')                                  // 허브의 New agent team - 이름 없는 빈 캔버스
  await expect(studio(page).getByTestId('empty-canvas')).toBeVisible()
  const item = (await openMoreMenu(page)).getByRole('menuitem', { name: /^Export team/ })
  await expect(item).toHaveAttribute('aria-disabled', 'true')
  await expect(item).toHaveAttribute('title', 'Save the team first to export it')
  await item.click({ force: true })                                      // 꺼진 항목은 눌러도 아무 일이 없다 - 메뉴도 그대로다(force: Playwright 는 aria-disabled 를 기다린다)
  await expect(page.getByRole('menu', { name: 'More actions' })).toBeVisible()
  await expect(page.getByTestId('toast')).toHaveCount(0)
})

// ── 15 팝오버는 본문의 덮개 위에 선다 ────────────────────────────────────────────────────────
test('the team switcher and the more menu open above the Run history overlay', async ({ page, request }) => {
  const other = trio('tb15o_' + uid(), 'Overlay other ' + uid())
  await seed(request, other)
  await openTeam(page, request, trio('tb15_' + uid()))
  await openRunHistory(page)
  const history = page.getByTestId('build-run-history')
  await expect(history).toBeVisible()
  // `⋯` 의 같은 항목으로 이력을 닫는다 - 메뉴가 덮개에 가려 있으면 클릭이 덮개에 걸린다
  await openRunHistory(page)
  await expect(history).toHaveCount(0)
  await openRunHistory(page)
  await expect(history).toBeVisible()
  // 팀 고르기 - 목록이 덮개 위에 떠서 눌린다. 다른 팀으로 가면 이력은 닫힌다
  await teamSwitcher(page).click()
  await studio(page).locator(`[role="option"][data-team-id="${other.meta.id}"]`).click()
  await expectStudioTeamId(page, other.meta.id)
  await expect(history).toHaveCount(0)
})
