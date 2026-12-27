// 자동 배치(D641) — Studio 는 사람이 놓은 자리를 Tidy up 전에는 한 픽셀도 옮기지 않고, 팀을 여는 것만으로 저장 안 된 변경을 세우거나 저장 요청을 보내지
// 않는다. 좌표가 없는 팀(Del 이 지은 것)는 layerPositions 로 그려지고, 일부만 좌표가 있으면 있는 것은 그대로 · 없는 것만 놓인다. Tidy up 은 전체를 새 배치로 옮긴다.
// 팀은 API 로 심고 afterEach 에서 걷는다. 좌표는 흐름 좌표(`.react-flow__node` 의 translate)다.
import { test, expect } from './nablaTest.js'
import { removeTeam } from './cleanup.js'
import { agentHubTab, openAgentTeams, routinesTab, teamAction } from './agentHub.js'
import { openStudioTeam, openMoreMenu, openTeamSettings, saveState, studioRoot } from './studio.js'
import { layerPositions, NODE_W, NODE_H } from '../src/lib/graph.js'
import { SHAPE, flowShape, teamFlow } from '../src/features/agent-hub/teamShape.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const T = { mode: 'relay', payload: 'full' }
const created = []

const agent = (id, extra = {}) => ({ id, agent_ref: 'claude', role_prompt: `be ${id}`, role: { title: id }, ...extra })
const edge = (from, to, extra = {}) => ({ from, to, transfer: T, ...extra })

function seed(prefix, nodes, edges, final) {
  const id = prefix + Math.random().toString(36).slice(2, 8)
  return {
    meta: { id, name: `Layout ${id}`, version: 1, status: 'draft' },
    graph: { nodes, edges, parallel_groups: [], final_output: final },
    policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
  }
}

// 여섯 단계 사슬에 앞 노드의 원문을 다시 받는 엣지 둘 — 자동 배치가 건너뛰는 엣지에 빈 칸을 남긴다
const CHAIN = ['brief', 'search', 'read', 'draft', 'check', 'final']
const chainEdges = () => [...CHAIN.slice(1).map((id, i) => edge(CHAIN[i], id)), edge('brief', 'draft'), edge('read', 'check'),
  edge('check', 'draft', { condition: "output.verdict != 'pass'", max_iterations: 2 })]

// 팀에 대한 쓰기 요청(POST · PUT · PATCH · DELETE /api/structures…) — 여는 것만으로는 하나도 없어야 한다. 검증(`POST /api/structures/validate`)은 아무것도
// 쓰지 않는 읽기라 세지 않는다(편집기가 열 때 · 고칠 때 부른다)
function watchWrites(page) {
  const writes = []
  page.on('request', (r) => {
    const path = new URL(r.url()).pathname
    if (/\/api\/structures/.test(path) && r.method() !== 'GET' && path !== '/api/structures/validate') writes.push(`${r.method()} ${path}`)
  })
  return writes
}

async function open(page, request, team) {
  const mk = await request.post(`${API}/api/structures`, { data: team })
  expect(mk.ok(), await mk.text()).toBeTruthy()
  created.push(team.meta.id)
  const writes = watchWrites(page)
  await page.goto('/')
  await openAgentTeams(page)
  await openStudioTeam(page, { label: team.meta.name })
  await expect(page.locator('.react-flow__node').filter({ visible: true })).toHaveCount(team.graph.nodes.length, { timeout: 10000 })
  return writes
}

// 보이는 캔버스의 노드 자리
const drawn = (page) => page.evaluate(() => {
  const flow = [...document.querySelectorAll('.react-flow')].find((el) => el.offsetParent !== null && el.getBoundingClientRect().width > 0)
  return Object.fromEntries([...flow.querySelectorAll('.react-flow__node')].map((el) => {
    const m = /translate\(\s*([-\d.]+)px,\s*([-\d.]+)px\)/.exec(el.style.transform)
    return [el.getAttribute('data-id'), { x: Number(m[1]), y: Number(m[2]) }]
  }))
})

const savedPositions = async (request, id) => {
  const res = await request.get(`${API}/api/structures/${id}`)
  expect(res.ok()).toBeTruthy()
  return Object.fromEntries((await res.json()).graph.nodes.map((n) => [n.id, n.position ?? null]))
}

// Done 으로 Studio 를 닫는다 — 저장 안 된 변경이 있으면 버릴지 묻는 상자가 뜬다(useDirtyGuard). 뜨지 않아야 한다
async function closeStudio(page) {
  await studioRoot(page).getByTestId('studio-close').click()
  await expect(page.getByRole('alertdialog')).toHaveCount(0)
  await expect(studioRoot(page)).toBeHidden()
}

const touching = (pos) => {
  const ps = Object.values(pos)
  return ps.some((a, i) => ps.slice(i + 1).some((b) => Math.abs(a.x - b.x) < NODE_W + 8 && Math.abs(a.y - b.y) < NODE_H + 8))
}

// 바깥에서 팀을 바꾼다(다른 탭 · CLI · Del 의 저장처럼) — 지금 저장본 위에 바꾼 것을 얹어 기준 판과 함께 다시 저장한다
async function changeOutside(request, id, change) {
  const res = await request.get(`${API}/api/structures/${id}`)
  expect(res.ok()).toBeTruthy()
  const doc = await res.json()
  change(doc)
  const put = await request.post(`${API}/api/structures`, { data: doc })
  expect(put.ok(), await put.text()).toBeTruthy()
}
const grow = (doc) => { doc.graph.nodes.push(agent('n7')); doc.graph.edges.push(edge('n6', 'n7')); doc.graph.final_output = 'n7' }
const SEVEN = Array.from({ length: 7 }, (_, i) => `n${i}`)
const sevenEdges = () => SEVEN.slice(1).map((id, i) => edge(SEVEN[i], id))

// 카드의 화면 상자가 멈출 때까지 기다린다 — 선택이 바뀌어 인스펙터가 열리거나 닫히면 캔버스 폭이 바뀌고 한 프레임 뒤 fitView 가 화면을 다시 맞춘다.
// 그 전에 잰 자리를 누르면 빈 곳을 눌러 끌기 대신 선택 해제가 된다(붙여넣기는 붙인 카드를 고른다)
async function steadyBox(card) {
  let last = null
  await expect.poll(async () => {
    const box = await card.boundingBox()
    const still = !!last && !!box && ['x', 'y', 'width', 'height'].every((k) => Math.abs(box[k] - last[k]) < 0.5)
    last = box
    return still
  }, { intervals: [150] }).toBe(true)
  return last
}

// 보이는 캔버스에서 카드 하나를 흐름 좌표로 (dx, dy) 만큼 끈다(저장하지 않는다). 고른 카드를 잡으면 고른 카드가 모두 함께 옮겨진다
async function dragBy(page, id, dx, dy) {
  const card = page.locator(`.react-flow__node[data-id="${id}"]`).filter({ visible: true })
  const box = await steadyBox(card)
  // 확대율 — 카드의 화면 폭 / 흐름 폭(캔버스의 viewport 를 고르지 않아도 그 카드가 놓인 캔버스의 값이다)
  const zoom = await card.evaluate((el) => el.getBoundingClientRect().width / el.offsetWidth)
  const from = { x: box.x + box.width / 2, y: box.y + box.height / 2 }
  await page.mouse.move(from.x, from.y)
  await page.mouse.down()
  // 끌기는 문턱(1px)을 넘은 첫 움직임에서 시작하고 그 움직임만큼은 카드를 옮기지 않는다 — 몇 px 로 먼저 시작하게 한 뒤 목표로 간다(격자 20 이 그 몇 px 를 지운다)
  await page.mouse.move(from.x + 4, from.y)
  await page.mouse.move(from.x + dx * zoom, from.y + dy * zoom, { steps: 12 })
  await page.mouse.up()
}
const dragRight = (page, id, dx) => dragBy(page, id, dx, 0)

// 카드의 `+` 로 노드를 더한다 — `+` 는 카드에 손이 올 때 선다(D552). 고른 에이전트가 relay 로 이어 붙는다
async function addAfter(page, fromId, agentId) {
  await page.locator(`.react-flow__node[data-id="${fromId}"]`).filter({ visible: true }).hover()
  await page.locator(`.react-flow__node[data-id="${fromId}"] [data-testid="add-from-handle"]`).filter({ visible: true }).click()
  await page.getByRole('dialog', { name: 'Add node' }).locator(`[data-agent-id="${agentId}"]`).click()
}

// 화면의 두 카드 상자가 겹치지 않는다
async function boxesApart(page, a, b) {
  const [ra, rb] = await Promise.all([a, b].map((id) => page.locator(`.react-flow__node[data-id="${id}"]`).filter({ visible: true }).boundingBox()))
  return ra.x + ra.width <= rb.x || rb.x + rb.width <= ra.x || ra.y + ra.height <= rb.y || rb.y + rb.height <= ra.y
}

test.describe('D641 Studio auto layout', () => {
  test.afterEach(async ({ request }) => {
    for (const id of created.splice(0)) await removeTeam(request, id)
  })

  test('a team with saved positions opens and closes without moving a card or saving', async ({ page, request }) => {
    // 사람이 놓은 자리 — 자동 배치와 전혀 다른 꼴(위아래로 엇갈린 사슬)
    const at = (i) => ({ position: { x: 40 + 320 * i, y: i % 2 ? 260 : 40 } })
    const team = seed('lay_saved_', CHAIN.map((id, i) => agent(id, at(i))), chainEdges(), 'final')
    const writes = await open(page, request, team)
    const stored = Object.fromEntries(team.graph.nodes.map((n) => [n.id, n.position]))
    expect(await drawn(page)).toEqual(stored)
    await expect(saveState(page)).toHaveAttribute('data-dirty', 'false')
    await closeStudio(page)
    expect(writes).toEqual([])
    expect(await savedPositions(request, team.meta.id)).toEqual(stored)
  })

  test('a team without positions is drawn with the auto layout, opens clean and stays unsaved', async ({ page, request }) => {
    const team = seed('lay_auto_', CHAIN.map((id) => agent(id)), chainEdges(), 'final')
    const writes = await open(page, request, team)
    const want = layerPositions(team.graph.nodes, team.graph.edges)
    expect(await drawn(page)).toEqual(want)
    // 사슬은 한 줄로 곧고, 건너뛰는 엣지(brief → draft · read → check)는 그 위의 빈 줄(더미 칸)을 받아 카드 무리가 맨 윗줄에서 내려와 있다
    expect(new Set(CHAIN.map((id) => want[id].y)).size).toBe(1)
    expect(want.brief.y).toBeGreaterThan(40)
    await expect(saveState(page)).toHaveAttribute('data-dirty', 'false')
    await closeStudio(page)
    expect(writes).toEqual([])
    expect(Object.values(await savedPositions(request, team.meta.id))).toEqual(CHAIN.map(() => null))
  })

  test('only the nodes without positions are placed; the placed ones stay put', async ({ page, request }) => {
    // search 만 사람이 놓았다 — 자동 배치라면 brief 가 설 자리다. 옛 규칙은 그 겹침을 옛 좌표로 보고 그래프 전체를 다시 흘렸다(search 가 움직였다)
    const spot = layerPositions(CHAIN.map((id) => ({ id })), chainEdges()).brief
    const nodes = CHAIN.map((id) => agent(id, id === 'search' ? { position: { ...spot } } : {}))
    const team = seed('lay_mixed_', nodes, chainEdges(), 'final')
    const writes = await open(page, request, team)
    const pos = await drawn(page)
    expect(pos.search).toEqual(spot)
    expect(touching(pos), JSON.stringify(pos)).toBe(false)
    expect(pos.brief.x).toBeLessThan(pos.search.x)
    expect(pos.read.x).toBeGreaterThan(pos.search.x)
    await expect(saveState(page)).toHaveAttribute('data-dirty', 'false')
    await closeStudio(page)
    expect(writes).toEqual([])
  })

  test('Tidy up moves every card to the auto layout and marks the team changed', async ({ page, request }) => {
    const at = (i) => ({ position: { x: 40 + 320 * i, y: i % 2 ? 260 : 40 } })
    const team = seed('lay_tidy_', CHAIN.map((id, i) => agent(id, at(i))), chainEdges(), 'final')
    const writes = await open(page, request, team)
    const menu = await openMoreMenu(page)
    await menu.getByRole('menuitem', { name: 'Tidy up' }).click()
    const want = layerPositions(team.graph.nodes.map(({ position, ...n }) => n), team.graph.edges)
    await expect.poll(() => drawn(page)).toEqual(want)
    await expect(saveState(page)).toHaveAttribute('data-dirty', 'true')
    expect(writes).toEqual([])
  })

  test('reopening, and saving then reopening, draws the same spots without asking to save', async ({ page, request }) => {
    const team = seed('lay_reopen_', CHAIN.map((id) => agent(id)), chainEdges(), 'final')
    const writes = await open(page, request, team)
    const first = await drawn(page)
    await closeStudio(page)
    await openStudioTeam(page, { label: team.meta.name })
    await expect(page.locator('.react-flow__node').filter({ visible: true })).toHaveCount(CHAIN.length)
    expect(await drawn(page)).toEqual(first)
    await expect(saveState(page)).toHaveAttribute('data-dirty', 'false')
    expect(writes).toEqual([])
    // 고친 것이 있어 저장하면 그린 좌표가 그대로 저장되고, 다시 열어도 같은 자리 · 저장 안 된 변경 없음
    await openTeamSettings(page)
    await studioRoot(page).getByLabel('Team description', { exact: true }).fill('saved once')
    await openTeamSettings(page)
    await studioRoot(page).getByRole('button', { name: 'Save', exact: true }).click()
    await expect(saveState(page)).toHaveAttribute('data-dirty', 'false')
    expect(await savedPositions(request, team.meta.id)).toEqual(first)
    await closeStudio(page)
    const before = writes.length
    await openStudioTeam(page, { label: team.meta.name })
    await expect(page.locator('.react-flow__node').filter({ visible: true })).toHaveCount(CHAIN.length)
    expect(await drawn(page)).toEqual(first)
    await expect(saveState(page)).toHaveAttribute('data-dirty', 'false')
    expect(writes.slice(before)).toEqual([])
  })

  test('an outside change that grows the team places only the new node, and the merge stays clean', async ({ page, request }) => {
    // 일곱 단계 사슬(자동 배치가 두 줄로 접는다)을 열어 둔 채 바깥에서 n6 → n7 을 더한다 — 접힘이 바뀌어도 아는 카드는 제자리, 새 카드만 빈 자리
    const team = seed('lay_merge_', SEVEN.map((id) => agent(id)), sevenEdges(), 'n6')
    await open(page, request, team)
    const first = await drawn(page)
    await changeOutside(request, team.meta.id, grow)
    const banner = page.getByTestId('build-external-change')
    await expect(banner).toBeVisible({ timeout: 20000 })
    await banner.getByRole('button', { name: 'Merge', exact: true }).click()
    await expect(page.locator('.react-flow__node').filter({ visible: true })).toHaveCount(8)
    const pos = await drawn(page)
    for (const id of SEVEN) expect(pos[id], id).toEqual(first[id])
    expect(touching(pos), JSON.stringify(pos)).toBe(false)
    await expect(saveState(page)).toHaveAttribute('data-dirty', 'false')
  })

  test('a card dragged before an outside change keeps its spot, and the merged new card never lands on it', async ({ page, request }) => {
    // 교차 검토 2차 P1 의 재현 — 좌표 없는 a(그려진 자리 (40, 40))를 저장하지 않고 오른쪽 한 층 (440, 40) 으로 끈 뒤, 바깥에서 좌표 없는 b 와 a → b 를 더하고
    // Merge. 옛 판은 b 를 합치기 전의 판(a 가 (40, 40))으로 놓아 끌어 둔 a 와 같은 (440, 40) 에 세웠다(합치기 충돌도 없이)
    const team = seed('lay_dragmerge_', [agent('a')], [], 'a')
    await open(page, request, team)
    expect((await drawn(page)).a).toEqual({ x: 40, y: 40 })
    await dragRight(page, 'a', 400)
    await expect.poll(async () => (await drawn(page)).a).toEqual({ x: 440, y: 40 })
    await expect(saveState(page)).toHaveAttribute('data-dirty', 'true')
    await changeOutside(request, team.meta.id, (doc) => { doc.graph.nodes.push(agent('b')); doc.graph.edges.push(edge('a', 'b')); doc.graph.final_output = 'b' })
    const banner = page.getByTestId('build-external-change')
    await expect(banner).toBeVisible({ timeout: 20000 })
    await banner.getByRole('button', { name: 'Merge', exact: true }).click()
    await expect(page.locator('.react-flow__node').filter({ visible: true })).toHaveCount(2)
    const pos = await drawn(page)
    expect(pos.a).toEqual({ x: 440, y: 40 })
    expect(touching(pos), JSON.stringify(pos)).toBe(false)
    // 화면의 두 카드 상자도 겹치지 않는다(두 상자를 따로 읽으므로 화면이 맞춰지는 동안이면 어긋난다 - 멎을 때까지 기다린다)
    await expect.poll(() => boxesApart(page, 'a', 'b')).toBe(true)
  })

  test('Reload drops an unsaved drag, so the reloaded cards stand where the saved team puts them', async ({ page, request }) => {
    // 교차 검토 3차 P1 의 재현 — 좌표 없는 a 를 (440, 40) 으로 끌고(저장 안 함), 바깥에서 좌표 없는 b 와 a → b 를 더한 뒤 Reload → Discard. 문서는 a=(40, 40) ·
    // b=(440, 40) 인데, 캔버스가 버린 끌기의 자리 기억(같은 팀라 비지 않았다)으로 a 를 (440, 40) 에 그려 두 카드가 겹쳤다
    const team = seed('lay_reload_', [agent('a')], [], 'a')
    const writes = await open(page, request, team)
    await dragRight(page, 'a', 400)
    await expect.poll(async () => (await drawn(page)).a).toEqual({ x: 440, y: 40 })
    await changeOutside(request, team.meta.id, (doc) => { doc.graph.nodes.push(agent('b')); doc.graph.edges.push(edge('a', 'b')); doc.graph.final_output = 'b' })
    const banner = page.getByTestId('build-external-change')
    await expect(banner).toBeVisible({ timeout: 20000 })
    await banner.getByRole('button', { name: 'Reload', exact: true }).click()
    const ask = page.getByRole('dialog', { name: 'You have unsaved changes.' })
    await expect(ask).toContainText('Discard them and reload?')
    await ask.getByRole('button', { name: 'Discard', exact: true }).click()
    await expect(page.locator('.react-flow__node').filter({ visible: true })).toHaveCount(2)
    await expect.poll(() => drawn(page)).toEqual({ a: { x: 40, y: 40 }, b: { x: 440, y: 40 } })
    await expect.poll(() => boxesApart(page, 'a', 'b')).toBe(true)
    await expect(saveState(page)).toHaveAttribute('data-dirty', 'false')
    expect(writes).toEqual([])
  })

  test('Merge keeps a spot someone else saved on purpose, even over a card I moved', async ({ page, request }) => {
    // 교차 검토 3차 P2 의 재현 — 저장된 a=(40, 40) 을 (440, 40) 으로 끌고(저장 안 함), 바깥에서 일부러 (440, 40) 에 놓은 b 와 a → b 를 더한 뒤 Merge. 2차 반영은 b 를
    // (440, 140) 으로 옮기고 다음 Save 가 그 자리를 알림 없이 저장했다. 사람이 놓은 두 자리는 둘 다 그대로다(겹친 두 카드는 화면에 보이고 사람이 옮긴다)
    const team = seed('lay_theirs_', [agent('a', { position: { x: 40, y: 40 } })], [], 'a')
    await open(page, request, team)
    await dragRight(page, 'a', 400)
    await expect.poll(async () => (await drawn(page)).a).toEqual({ x: 440, y: 40 })
    await changeOutside(request, team.meta.id, (doc) => {
      doc.graph.nodes.push(agent('b', { position: { x: 440, y: 40 } })); doc.graph.edges.push(edge('a', 'b')); doc.graph.final_output = 'b'
    })
    const banner = page.getByTestId('build-external-change')
    await expect(banner).toBeVisible({ timeout: 20000 })
    await banner.getByRole('button', { name: 'Merge', exact: true }).click()
    await expect(page.locator('.react-flow__node').filter({ visible: true })).toHaveCount(2)
    await expect.poll(() => drawn(page)).toEqual({ a: { x: 440, y: 40 }, b: { x: 440, y: 40 } })
    await expect(saveState(page)).toHaveAttribute('data-dirty', 'true')
    await studioRoot(page).getByRole('button', { name: 'Save', exact: true }).click()
    await expect(saveState(page)).toHaveAttribute('data-dirty', 'false')
    expect(await savedPositions(request, team.meta.id)).toEqual({ a: { x: 440, y: 40 }, b: { x: 440, y: 40 } })
  })

  test('a piece pasted onto a card moves down as one piece and keeps its shape', async ({ page, request }) => {
    // 교차 검토 3차 P2 의 재현 — 다른 팀에서 복사한 사슬 A → B → C → D(x 40, y 40 ~ 340)를 e=(80, 420) 만 있는 팀에 붙인다. 사본은 원본 + (40, 80) 인
    // x 80, y 120 ~ 420 이라 e 하나가 조각을 네 걸음 내내 차례로 막는다. 옛 판은 찾기를 넷째 걸음 전에 멈추고 D 사본만 y 520 으로 옮겼다
    const team = seed('lay_paste_', [agent('e', { position: { x: 80, y: 420 } })], [], 'e')
    await open(page, request, team)
    const ids = ['A', 'B', 'C', 'D']
    const clip = { nodes: ids.map((id, i) => agent(id, { position: { x: 40, y: 40 + 100 * i } })), edges: ids.slice(1).map((id, i) => edge(ids[i], id)), parallel_groups: [] }
    await page.evaluate((v) => localStorage.setItem('nabla.block_clip', JSON.stringify(v)), clip)
    await page.locator('.react-flow__pane').filter({ visible: true }).click({ position: { x: 5, y: 5 } })
    await page.keyboard.press('ControlOrMeta+v')
    await expect(page.locator('.react-flow__node').filter({ visible: true })).toHaveCount(5)
    await expect.poll(() => drawn(page)).toEqual({
      e: { x: 80, y: 420 }, A_copy: { x: 80, y: 520 }, B_copy: { x: 80, y: 620 }, C_copy: { x: 80, y: 720 }, D_copy: { x: 80, y: 820 },
    })
    for (const id of ids) await expect.poll(() => boxesApart(page, 'e', `${id}_copy`), id).toBe(true)
    await expect(saveState(page)).toHaveAttribute('data-dirty', 'true')
  })

  test('a node added back under a deleted node\'s id is drawn where the team puts it, not where the deleted one was dragged', async ({ page, request }) => {
    // 교차 검토 4차 P2 의 재현 — 붙인 사본 a_copy 를 (480, 120) 으로 끌고 지운 뒤 다시 붙인다. 다시 붙인 사본도 id 가 a_copy 이고 판의 자리는 원본 + (40, 80) 인
    // (80, 120) 이다. 옛 캔버스는 지운 a_copy 의 끌기 기억으로 새 a_copy 를 (480, 120) 에 그렸다(판과 화면이 다르다)
    const team = seed('lay_reuse_', [agent('a', { position: { x: 40, y: 40 } }), agent('b', { position: { x: 480, y: 320 } })], [], 'b')
    await open(page, request, team)
    const clip = { nodes: [agent('a', { position: { x: 40, y: 40 } })], edges: [], parallel_groups: [] }
    await page.evaluate((v) => localStorage.setItem('nabla.block_clip', JSON.stringify(v)), clip)
    await page.locator('.react-flow__pane').filter({ visible: true }).click({ position: { x: 5, y: 5 } })
    await page.keyboard.press('ControlOrMeta+v')
    await expect.poll(async () => (await drawn(page)).a_copy).toEqual({ x: 80, y: 120 })
    // 붙인 카드가 골라져 인스펙터가 열린다 — dragRight 는 캔버스가 화면을 다시 맞춘 뒤에 누른다
    await expect(page.getByTestId('inspector')).toBeVisible()
    await dragRight(page, 'a_copy', 400)
    await expect.poll(async () => (await drawn(page)).a_copy).toEqual({ x: 480, y: 120 })
    await page.locator('.react-flow__node[data-id="a_copy"]').filter({ visible: true }).click()
    await page.keyboard.press('Delete')
    await expect.poll(async () => Object.keys(await drawn(page)).sort()).toEqual(['a', 'b'])
    await page.locator('.react-flow__pane').filter({ visible: true }).click({ position: { x: 5, y: 5 } })
    await page.keyboard.press('ControlOrMeta+v')
    await expect(page.locator('.react-flow__node').filter({ visible: true })).toHaveCount(3)
    await expect.poll(() => drawn(page)).toEqual({ a: { x: 40, y: 40 }, b: { x: 480, y: 320 }, a_copy: { x: 80, y: 120 } })
    await expect.poll(() => boxesApart(page, 'a_copy', 'b')).toBe(true)
  })

  test('cards dragged together are all written to the team, so a new card never lands on the one not grabbed', async ({ page, request }) => {
    // 독립 검토 5차 P2 의 재현 — a=(40, 40) · b=(440, 40) 를 함께 고르고 a 를 잡아 200 아래로 끈 뒤 a 의 `+` 로 노드를 더한다. 옛 캔버스는 잡은 a 만 판에 적어
    // 판의 b 는 (440, 40) 에 남았고, 새 카드는 판에서 비어 보이는 a 의 오른쪽 (440, 240) — 화면의 b 위 — 에 섰다. Save 는 b 의 이동을 버렸다
    const team = seed('lay_multi_', [agent('a', { position: { x: 40, y: 40 } }), agent('b', { position: { x: 440, y: 40 } })], [], 'b')
    await open(page, request, team)
    await page.locator('.react-flow__node[data-id="a"]').filter({ visible: true }).click()
    // a 를 고르면 인스펙터가 열려 캔버스가 화면을 다시 맞춘다 — b 는 멈춘 뒤에 누른다
    const b = page.locator('.react-flow__node[data-id="b"]').filter({ visible: true })
    await steadyBox(b)
    await b.click({ modifiers: ['Shift'] })
    await expect(page.locator('.react-flow__node.selected').filter({ visible: true })).toHaveCount(2)
    await dragBy(page, 'a', 0, 200)
    await expect.poll(() => drawn(page)).toEqual({ a: { x: 40, y: 240 }, b: { x: 440, y: 240 } })
    await expect(saveState(page)).toHaveAttribute('data-dirty', 'true')
    await addAfter(page, 'a', 'codex')
    await expect(page.locator('.react-flow__node').filter({ visible: true })).toHaveCount(3)
    const pos = await drawn(page)
    expect(pos.a).toEqual({ x: 40, y: 240 })
    expect(pos.b).toEqual({ x: 440, y: 240 })
    expect(touching(pos), JSON.stringify(pos)).toBe(false)
    await studioRoot(page).getByRole('button', { name: 'Save', exact: true }).click()
    await expect(saveState(page)).toHaveAttribute('data-dirty', 'false')
    expect(await savedPositions(request, team.meta.id)).toEqual(pos)
  })

  test('a drag cancelled before it starts never brings a card back to where an earlier drag left it', async ({ page, request }) => {
    // 독립 검토 6차 P2 의 재현(마우스의 길) — a · b 를 함께 끌어 (40, 240) · (440, 240) 에 두고, b 만 처음 자리 (440, 40) 로 다시 끈다(화면 안쪽 — 가장자리 너머로
    // 끌면 캔버스가 따라 움직여 끈 거리가 늘어난다). 그 뒤 a 를 누른 채 Delete 로 지우고 움직이면 xyflow 는 a 의 제스처를 끌기 전에 중단하면서 a 가 지난번 끈
    // 카드들의 자리(b 는 (440, 240))를 dragging: false 로 다시 낸다. 5차의 첫 수정은 그것을 굳은 이동으로 받아 b 를 (440, 240) 으로 되돌려 판에 적었다. b 는 사람이
    // 마지막에 놓은 (440, 40) 그대로다
    const team = seed('lay_abort_', [agent('a', { position: { x: 40, y: 40 } }), agent('b', { position: { x: 440, y: 40 } })], [], 'b')
    await open(page, request, team)
    const card = (id) => page.locator(`.react-flow__node[data-id="${id}"]`).filter({ visible: true })
    const picked = page.locator('.react-flow__node.selected').filter({ visible: true })
    await card('a').click()
    await steadyBox(card('b'))
    await card('b').click({ modifiers: ['Shift'] })
    await expect(picked).toHaveCount(2)
    await dragBy(page, 'a', 0, 200)
    await expect.poll(() => drawn(page)).toEqual({ a: { x: 40, y: 240 }, b: { x: 440, y: 240 } })
    await steadyBox(card('b'))
    await card('b').click()
    await expect(picked).toHaveCount(1)
    await dragBy(page, 'b', 0, -200)
    await expect.poll(() => drawn(page)).toEqual({ a: { x: 40, y: 240 }, b: { x: 440, y: 40 } })
    await steadyBox(card('a'))
    await card('a').click()
    const box = await steadyBox(card('a'))
    const at = { x: box.x + box.width / 2, y: box.y + box.height / 2 }
    await page.mouse.move(at.x, at.y)
    await page.mouse.down()
    await page.keyboard.press('Delete')
    await expect.poll(async () => Object.keys(await drawn(page))).toEqual(['b'])
    await page.mouse.move(at.x + 30, at.y + 30, { steps: 4 })
    await page.mouse.up()
    // 저장해 판을 잰다 — 옛 판은 놓는 순간 b 를 (440, 240) 으로 적었다
    await studioRoot(page).getByRole('button', { name: 'Save', exact: true }).click()
    await expect(saveState(page)).toHaveAttribute('data-dirty', 'false')
    expect(await savedPositions(request, team.meta.id)).toEqual({ b: { x: 440, y: 40 } })
    expect(await drawn(page)).toEqual({ b: { x: 440, y: 40 } })
  })

  test.describe('on a touch screen', () => {
    test.use({ hasTouch: true })

    test('a touch drag that a second finger ends is still written to the team', async ({ page, request }) => {
      // 독립 검토 7차 P2 의 재현 — 손가락 하나로 a 를 (80, 80) 만큼 끄는 도중 둘째 손가락이 a 를 짧게 친다. xyflow 는 둘째 손가락의 제스처 시작이
      // nodePositionsChanged 를 되돌려 굳은 변경 없이 onNodeDragStop 만 부르고 끌기를 끝낸다. 6차의 판은 그 끝을 받지 않아 화면의 이동이 판에 없었다(저장 안 된
      // 변경도 서지 않고 Save 가 옛 자리를 썼다)
      const team = seed('lay_touch_', [agent('a', { position: { x: 40, y: 40 } })], [], 'a')
      await open(page, request, team)
      const card = page.locator('.react-flow__node[data-id="a"]').filter({ visible: true })
      const box = await steadyBox(card)
      const zoom = await card.evaluate((el) => el.getBoundingClientRect().width / el.offsetWidth)
      const from = { x: box.x + box.width / 2, y: box.y + box.height / 2 }
      const to = { x: from.x + 80 * zoom, y: from.y + 80 * zoom }
      const cdp = await page.context().newCDPSession(page)
      const touchAt = (type, points) => cdp.send('Input.dispatchTouchEvent', { type, touchPoints: points.map(([x, y], id) => ({ x, y, id: id + 1 })) })
      await touchAt('touchStart', [[from.x, from.y]])
      for (let k = 1; k <= 8; k++) await touchAt('touchMove', [[from.x + ((to.x - from.x) * k) / 8, from.y + ((to.y - from.y) * k) / 8]])
      // 끈 거리는 정확히 재지 않는다 — 브라우저의 터치 문턱이 첫 움직임 몇 px 를 삼킨다. 그려진 자리가 그대로 판에 가는지만 잰다
      await expect.poll(async () => (await drawn(page)).a.y).toBeGreaterThan(40)
      const moved = (await drawn(page)).a
      // 둘째 손가락이 a 를 짧게 친다(둘째 손가락은 움직이지 않는다) — 그 뒤 둘째, 첫째 순으로 뗀다
      await touchAt('touchStart', [[to.x, to.y], [to.x + 20, to.y + 10]])
      await touchAt('touchEnd', [[to.x, to.y]])
      await touchAt('touchEnd', [])
      await expect(saveState(page)).toHaveAttribute('data-dirty', 'true')
      await studioRoot(page).getByRole('button', { name: 'Save', exact: true }).click()
      await expect(saveState(page)).toHaveAttribute('data-dirty', 'false')
      expect(await savedPositions(request, team.meta.id)).toEqual({ a: moved })
      expect(await drawn(page)).toEqual({ a: moved })
    })
  })

  test('a card nudged with the arrow keys is written to the team', async ({ page, request }) => {
    // 독립 검토 5차 P2 의 둘째 길 — 고른 카드에서 화살표 키를 누르면 캔버스가 격자 한 칸(20, Shift 면 넷)씩 옮긴다. 옛 캔버스는 판에 적지 않아 저장 안 된 변경도
    // 서지 않았고, Save 는 옛 자리를 썼다
    const team = seed('lay_nudge_', [agent('a', { position: { x: 40, y: 40 } })], [], 'a')
    await open(page, request, team)
    const card = page.locator('.react-flow__node[data-id="a"]').filter({ visible: true })
    await card.click()
    await expect(card).toHaveClass(/\bselected\b/)
    await card.focus()
    await page.keyboard.press('ArrowRight')
    await page.keyboard.press('Shift+ArrowDown')
    await expect.poll(async () => (await drawn(page)).a).toEqual({ x: 60, y: 120 })
    await expect(saveState(page)).toHaveAttribute('data-dirty', 'true')
    await studioRoot(page).getByRole('button', { name: 'Save', exact: true }).click()
    await expect(saveState(page)).toHaveAttribute('data-dirty', 'false')
    expect(await savedPositions(request, team.meta.id)).toEqual({ a: { x: 60, y: 120 } })
  })

  test("a team page that refreshes after the team grows draws the new shape and never stacks two steps", async ({ page, request }) => {
    // 교차 검토 1차 P1 의 재현 — Agent Hub 의 팀 상세를 열어 둔 채 바깥에서 n7 을 더하고 상세를 다시 읽는다. 옛 읽기 캔버스의 병합 규칙은 보이던 n6 을 그 자리에
    // 두고 새 n7 에 같은 자리를 주었다. 캔버스 대신 선 팀 그림(D769)도 다시 읽은 팀의 새 배치 그대로여야 한다
    const team = seed('lay_refresh_', SEVEN.map((id) => agent(id)), sevenEdges(), 'n6')
    const mk = await request.post(`${API}/api/structures`, { data: team })
    expect(mk.ok(), await mk.text()).toBeTruthy()
    created.push(team.meta.id)
    await page.goto('/')
    await openAgentTeams(page)
    await teamAction(page, team.meta.name, 'Open')
    const steps = page.getByTestId('team-detail').getByTestId('team-member')
    const places = () => steps.evaluateAll((els) => Object.fromEntries(els.map((el) => [el.dataset.nodeId, { x: parseFloat(el.style.left), y: parseFloat(el.style.top) }])))
    const stacked = () => steps.evaluateAll((els) => {
      const boxes = els.map((el) => el.getBoundingClientRect())
      return boxes.some((a, i) => boxes.slice(i + 1).some((b) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom))
    })
    const shapeOf = (graph) => {
      const flow = teamFlow(graph)
      return Object.fromEntries(flowShape(flow.places, flow.links, { cell: SHAPE.cell }).cells.map(({ id, x, y }) => [id, { x, y }]))
    }
    await expect(steps).toHaveCount(7, { timeout: 10000 })
    expect(await places()).toEqual(shapeOf(team.graph))
    expect(await stacked()).toBe(false)
    await changeOutside(request, team.meta.id, grow)
    // 다른 탭에 갔다 오면 Agent Hub 는 홈이고(D746) 연 팀 화면은 숨긴 채 붙어 있다. 같은 팀을 다시 열면 상세가 팀을 다시 읽는다
    await routinesTab(page).click()
    await agentHubTab(page).click()
    await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
    await teamAction(page, team.meta.name, 'Open')
    await expect(steps).toHaveCount(8, { timeout: 15000 })
    const grown = { ...team.graph, nodes: [...team.graph.nodes, agent('n7')], edges: [...team.graph.edges, edge('n6', 'n7')] }
    expect(await places()).toEqual(shapeOf(grown))
    expect(await stacked()).toBe(false)
  })
})

