// Settings › Memory 의 링크 그래프(D716) · 자동 기억(D717 · D718) 화면을 가짜 API 로 잰다 - 읽기 · 거름 · 잇기 · 끊기 · 설정 저장 · 정제 다시 하기.
import { test, expect as baseExpect } from '@playwright/test'
import { iso, json, openApp, ownerStatus, stubApi } from './people.js'
import { openAccountMenu } from './frame.js'
import { createSimulation, filterGraph, fitCamera, settleSimulation } from '../src/features/memory/graphPhysics.js'

const expect = baseExpect.configure({ timeout: 15_000 })

test.use({ storageState: { cookies: [], origins: [] }, extraHTTPHeaders: {}, viewport: { width: 1280, height: 1000 } })

const mid = (c) => `mem_${c.repeat(32)}`
const memory = (c, body, extra = {}) => ({
  id: mid(c), scope: 'personal', kind: 'semantic', status: 'confirmed', body, tags: [], importance: 0.5, support: 1,
  provenance: { origin: 'human' }, version: 1, created_at: iso(-600), updated_at: iso(-60), ...extra,
})
const A = memory('a', 'Deploys go out on Friday.')
const B = memory('b', 'Release notes are written by the on-call.')
const C = memory('c', 'Deploys used to go out on Thursday.')
const E = memory('e', 'The staging server restarts at noon.')
const TOPIC = 'concept:release'
const node = (m, hop) => ({ id: m.id, hop, scope: m.scope, kind: m.kind, status: m.status, tags: [], task_id: null, importance: 0.5, body: m.body })
const cap = (c, state, extra = {}) => ({ id: `cap_${c.repeat(32)}`, run_id: `run_${c}`, memory_id: mid(c), task_id: null, state, reason: null, attempts: 1,
  curator: 'claude', curator_run_id: null, written: 0, linked: 0, created_at: iso(-30), updated_at: iso(-5), ...extra })

// 지식 그래프의 답 - 기억 넷과 A · B 가 나누는 개념 하나. E 는 아무것에도 이어지지 않았다
function overview(links, includeConcepts = true) {
  const memNodes = [A, B, C, E].map((m) => ({
    id: m.id, node_type: 'memory', label: m.body.slice(0, 32), body: m.body, scope: m.scope, kind: m.kind,
    status: m.status, tags: m.id === A.id || m.id === B.id ? ['release'] : [], concepts: m.id === A.id || m.id === B.id ? ['release'] : [],
    task_id: null, importance: 0.5, support: 1, provenance: m.provenance, degree: 1,
  }))
  const conceptNodes = includeConcepts ? [{ id: TOPIC, node_type: 'concept', label: 'release', kind: 'tag', scope: 'concept', degree: 2 }] : []
  const mentions = includeConcepts ? [A, B].map((m) => ({ id: `mention:${m.id}`, source: m.id, target: TOPIC, relation: 'mentions', origin: 'auto', edge_type: 'concept' })) : []
  return {
    nodes: [...memNodes, ...conceptNodes],
    links: [...links.map((l) => ({ ...l, edge_type: 'memory' })), ...mentions],
    matched_ids: [],
    stats: { memories: 4, concepts: conceptNodes.length, memory_links: links.length, concept_links: mentions.length, orphans: 1, truncated: false },
  }
}

function server() {
  const state = {
    links: [
      { id: 'lnk_1', source: A.id, target: B.id, relation: 'supports', origin: 'human' },
      { id: 'lnk_2', source: A.id, target: C.id, relation: 'supersedes', origin: 'agent' },
    ],
    graphQueries: [],
    linked: [],
    unlinked: [],
    settings: { schema: 2, generation: 3, temporal: true, core: true, capture: true, curator: false, extraction: false, curator_agent: null,
      budget: { daily_usd: 1, job_usd: 0.05 }, prices: {} },
    puts: [],
    captures: [cap('1', 'failed', { reason: 'timeout' }), cap('2', 'done', { written: 2, linked: 1 }), cap('3', 'queued')],
    retried: [],
  }
  const nodes = { [A.id]: A, [B.id]: B, [C.id]: C, [E.id]: E }
  const table = {
    'GET /api/auth/status': () => json(ownerStatus()),
    'GET /api/team-memory/scopes': () => json({ enabled: false, reason: 'Pro', workspaces: [], organizations: [] }),
    'GET /api/memory/status': () => json({ available: true, scopes: { personal: 'enabled', task: 'enabled', workspace: 'Pro', org: 'Pro' }, entries: 4,
      storage: { backend: 'sqlite', path: 'x', exists: true }, tiers: { temporal: true, core: true, extraction: false }, queue: { pending: 0, paused: 0, failed: 0 } }),
    'GET /api/memory/search': (request) => {
      const q = new URL(request.url()).searchParams.get('q') || ''
      return json({ mode: q ? 'keyword' : 'recent', results: q ? [A, E].filter((m) => m.body.toLowerCase().includes(q.toLowerCase())) : [A] })
    },
    'GET /api/memory/core': () => json({ blocks: [] }),
    'GET /api/memory/graph/overview': (request) => json(overview(state.links, new URL(request.url()).searchParams.get('include_concepts') !== 'false')),
    'GET /api/memory/graph': (request) => {
      const p = new URL(request.url()).searchParams
      state.graphQueries.push(Object.fromEntries(p))
      const root = p.get('id')
      const wanted = (p.get('relation') || '').split(',').filter(Boolean)
      const links = state.links.filter((l) => !wanted.length || wanted.includes(l.relation))
      const touching = links.filter((l) => l.source === root || l.target === root)
      const ids = new Set([root, ...touching.flatMap((l) => [l.source, l.target])])
      return json({ root, depth: Number(p.get('depth')), truncated: false, nodes: [...ids].map((id) => node(nodes[id], id === root ? 0 : 1)),
        links: links.filter((l) => ids.has(l.source) && ids.has(l.target)) })
    },
    'POST /api/memory/graph/links': (request) => {
      const body = request.postDataJSON()
      state.linked.push(body)
      if (body.auto) return json({ id: body.source, links: [] })
      const link = { id: `lnk_${state.links.length + 1}`, origin: 'human', ...body }
      state.links.push(link)
      return json({ ...link, created: true })
    },
    'DELETE /api/memory/graph/links/:id': (_request, { id }) => {
      state.unlinked.push(id)
      state.links = state.links.filter((l) => l.id !== id)
      return json({ id, removed: true })
    },
    'GET /api/registry/roster': () => json([{ id: 'claude', name: 'Claude', kind: 'agent' }, { id: 'codex', name: 'Codex', kind: 'agent' }]),
    'GET /api/registry/models': () => json([]),
    'GET /api/settings/memory': () => json(state.settings),
    'PUT /api/settings/memory': (request) => {
      const patch = request.postDataJSON()
      state.puts.push(patch)
      state.settings = { ...state.settings, ...patch }
      if (patch.curator_agent === null) state.settings.curator = false
      return json({ ok: true, ...state.settings })
    },
    'GET /api/memory/captures': () => {
      const counts = Object.fromEntries(['queued', 'running', 'done', 'failed', 'skipped', 'refused'].map((s) => [s, state.captures.filter((c) => c.state === s).length]))
      return json({ captures: state.captures, counts, curator: state.settings.curator ? state.settings.curator_agent : null })
    },
    'POST /api/memory/captures/:id/retry': (_request, { id }) => {
      state.retried.push(id)
      state.captures = state.captures.map((c) => (c.id === id ? { ...c, state: 'queued', reason: null } : c))
      return json(state.captures.find((c) => c.id === id))
    },
    // 그래프는 긴 글을 잘라 싣는다 - 온전한 글은 그 기억의 것이다
    'GET /api/memory/:id': (_request, { id }) => (nodes[id] ? json({ ...nodes[id], body: `${nodes[id].body} That is the whole text.` }) : json({ detail: 'Not found' }, 404)),
  }
  return { state, table }
}

async function openMemory(page) {
  await openApp(page)
  await openAccountMenu(page)
  await page.getByRole('menuitem', { name: 'Settings' }).click()
  await page.getByTestId('settings-nav-memory').click()
  await expect(page.getByTestId('settings-memory')).toBeVisible()
}

async function openLinks(page) {
  await page.getByTestId('memory-open-search').click()
  await expect(page.getByTestId('memory-browser-modal')).toBeVisible()
  await page.getByTestId('memory-actions').click()
  await page.getByTestId('memory-graph-toggle').click()
  await expect(page.getByTestId('memory-graph')).toBeVisible()
}

test('links open as a graph around the memory, filter by relation and recenter', async ({ page }) => {
  const { state, table } = server()
  await stubApi(page, table)
  await openMemory(page)
  await openLinks(page)
  const graph = page.getByTestId('memory-graph')
  await expect(graph.getByTestId('memory-graph-node')).toHaveCount(3)
  await expect(graph.locator(`[data-testid="memory-graph-node"][data-root="true"]`)).toHaveAttribute('data-memory-id', A.id)
  await expect(graph).not.toContainText(/\d+ memories · \d+ links/)               // 개수 글은 없다 - 캔버스와 링크 줄이 말한다
  await expect(graph.getByTestId('memory-graph-link')).toHaveCount(2)
  await expect(graph.locator('[data-testid="memory-graph-link"][data-relation="supports"]')).toContainText('Supports →')
  expect(state.graphQueries[0]).toMatchObject({ id: A.id, depth: '1', direction: 'both', limit: '50' })

  // 거름은 접혀 있다 - 펼쳐 쓰고, 접어도 걸러져 있다는 것이 단추의 말로 남는다
  const filter = graph.getByTestId('memory-graph-filter')
  await expect(filter).toHaveText('Filter')
  await expect(graph.getByTestId('memory-graph-relations')).toHaveCount(0)
  await filter.click()
  await graph.getByTestId('memory-graph-relations').getByRole('button', { name: 'Supports' }).click()
  await expect(graph.getByTestId('memory-graph-node')).toHaveCount(2)
  expect(state.graphQueries.at(-1).relation).toBe('supports')
  await filter.click()
  await expect(filter).toHaveText('Filtered')
  await filter.click()
  await graph.getByTestId('memory-graph-relations').getByRole('button', { name: 'All' }).click()
  await expect(graph.getByTestId('memory-graph-node')).toHaveCount(3)
  expect(state.graphQueries.at(-1).relation).toBeUndefined()

  await graph.getByTestId('memory-graph-depth').getByRole('radio', { name: '2' }).click()
  await expect.poll(() => state.graphQueries.at(-1).depth).toBe('2')

  // 링크 줄의 다른 끝을 고르고 그 자리로 옮긴다 - 키보드만으로도 그래프를 걷는다
  await graph.getByTestId('memory-graph-links').getByRole('button', { name: /Release notes/ }).click()
  await expect(graph.getByTestId('memory-graph-detail')).toHaveAttribute('data-memory-id', B.id)
  await graph.getByTestId('memory-graph-recenter').click()
  await expect(graph).toHaveAttribute('data-root', B.id)
  await expect.poll(() => state.graphQueries.at(-1).id).toBe(B.id)
  await expect(graph.getByTestId('memory-graph-link')).toContainText('← Supports')

  await graph.getByTestId('memory-graph-close').click()
  await expect(page.getByTestId('memory-graph')).toHaveCount(0)
})

test('a link is added from search and removed from its row', async ({ page }) => {
  const { state, table } = server()
  await stubApi(page, table)
  await openMemory(page)
  await openLinks(page)
  const graph = page.getByTestId('memory-graph')
  await expect(graph.getByTestId('memory-graph-link')).toHaveCount(2)

  await expect(graph.getByTestId('memory-link-submit')).toHaveCount(0)               // 이을 기억을 고른 뒤에 관계와 `Link` 가 선다
  await expect(graph.getByTestId('memory-link-relation')).toHaveCount(0)
  await graph.getByTestId('memory-link-search').fill('staging')
  await graph.getByTestId('memory-link-result').filter({ hasText: 'staging server' }).click()
  await graph.getByTestId('memory-link-relation').selectOption('derived_from')
  await graph.getByTestId('memory-link-submit').click()
  await expect(graph.getByTestId('memory-link-note')).toHaveText('Linked.')
  expect(state.linked).toContainEqual({ source: A.id, target: E.id, relation: 'derived_from' })
  await expect(graph.getByTestId('memory-graph-link')).toHaveCount(3)
  await expect(graph.getByTestId('memory-graph-node')).toHaveCount(4)

  await graph.getByTestId('memory-link-similar').click()
  await expect(graph.getByTestId('memory-link-note')).toHaveText('No similar memories to link.')
  expect(state.linked.at(-1)).toEqual({ source: A.id, auto: true })

  await graph.locator('[data-testid="memory-graph-link"][data-link-id="lnk_2"]').getByTestId('memory-graph-unlink').click()
  await expect(graph.getByTestId('memory-graph-link')).toHaveCount(2)
  expect(state.unlinked).toEqual(['lnk_2'])
})

test('a retired or expired memory explains why its graph is empty instead of offering a link box', async ({ page }) => {
  const { state, table } = server()
  await stubApi(page, {
    ...table,
    'GET /api/memory/graph': (request) => {
      const p = new URL(request.url()).searchParams
      state.graphQueries.push(Object.fromEntries(p))
      return json({ root: p.get('id'), depth: 1, truncated: false, nodes: [], links: [] })
    },
  })
  await openMemory(page)
  await openLinks(page)
  const graph = page.getByTestId('memory-graph')
  await expect(graph.getByTestId('memory-graph-hidden-root')).toContainText('This memory is retired or expired.')
  await expect(graph.getByTestId('memory-graph-empty')).toHaveCount(0)
  await expect(graph.getByTestId('memory-link-form')).toHaveCount(0)
  await graph.getByTestId('memory-graph-hidden-root').getByRole('button', { name: 'Show its links' }).click()
  await expect.poll(() => state.graphQueries.at(-1).include_retired).toBe('true')
  await expect(graph.getByTestId('memory-graph-hidden-root')).toHaveText('This memory has expired, so its links are hidden.')
})

test('automatic memory saves each choice, and an agent picks out key facts only after a yes', async ({ page }) => {
  const { state, table } = server()
  await stubApi(page, table)
  await openMemory(page)
  const section = page.getByTestId('memory-automation')
  await expect(section.getByTestId('memory-capture-switch')).toHaveAttribute('aria-checked', 'true')
  const agent = section.getByLabel('Pick out key facts', { exact: true })
  await expect(agent).toHaveValue('')
  await expect(section.getByRole('switch')).toHaveCount(1)                    // 켜는 스위치가 따로 없다 - 에이전트를 고르면 켜지고 Off 면 꺼진다
  expect(state.puts).toEqual([])                                              // 여는 것은 쓰지 않는다

  await section.getByTestId('memory-capture-switch').click()
  await expect(section.getByTestId('memory-capture-switch')).toHaveAttribute('aria-checked', 'false')
  expect(state.puts.at(-1)).toEqual({ capture: false })

  // 그만두면 아무것도 저장하지 않고 고르기도 제자리다
  await agent.selectOption('claude')
  const dialog = page.getByRole('dialog', { name: /Let Claude.* pick out key facts/ })
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await expect(agent).toHaveValue('')
  expect(state.puts).toHaveLength(1)

  await agent.selectOption('claude')
  await dialog.getByRole('button', { name: 'Turn on' }).click()
  await expect(agent).toHaveValue('claude')
  expect(state.puts.at(-1)).toEqual({ curator_agent: 'claude', curator: true })

  await agent.selectOption('')
  await expect(agent).toHaveValue('')
  await expect(dialog).toHaveCount(0)                                         // 끄는 것은 묻지 않는다
  expect(state.puts.at(-1)).toEqual({ curator: false })
})

test('the runs the agent read stay folded behind their counts, and a failed one can be tried again', async ({ page }) => {
  const { state, table } = server()
  await stubApi(page, table)
  await openMemory(page)
  const runs = page.getByTestId('memory-capture-queue')                       // 지난 기록이 있으면 꺼져 있어도 보인다
  await expect(runs.getByTestId('memory-capture-counts')).toHaveText('1 waiting · 1 done · 1 failed')
  await expect(runs.getByTestId('memory-capture-row').first()).toBeHidden()
  await runs.getByText('Latest runs').click()
  await expect(runs.getByTestId('memory-capture-row')).toHaveCount(3)
  const failed = runs.locator('[data-testid="memory-capture-row"][data-state="failed"]')
  await expect(failed).toContainText('The agent took too long.')
  await expect(runs.locator('[data-testid="memory-capture-row"][data-state="done"]')).toContainText('Kept 2 memories, 1 link.')
  await expect(runs.locator('[data-testid="memory-capture-row"][data-state="queued"]').getByTestId('memory-capture-retry')).toHaveCount(0)

  await failed.getByTestId('memory-capture-retry').click()
  await expect(runs.getByTestId('memory-capture-counts')).toHaveText('2 waiting · 1 done')
  expect(state.retried).toEqual([`cap_${'1'.repeat(32)}`])
})

test('an older server without the automatic memory settings shows no section', async ({ page }) => {
  const { table } = server()
  delete table['GET /api/settings/memory']
  await stubApi(page, table)
  await openMemory(page)
  await expect(page.getByTestId('memory-automation')).toHaveCount(0)
  await page.getByTestId('memory-open-search').click()
  await expect(page.getByTestId('memory-card')).toHaveCount(1)
})

async function openGraph(page) {
  await openMemory(page)
  await page.getByTestId('memory-open-graph').click()
  const modal = page.getByTestId('memory-browser-modal')
  await expect(modal.getByTestId('memory-kg-stats')).toContainText('memor')
  return modal
}

// 그림에는 이름이 없으니 점의 자리는 앱의 배치로 잰다 - 같은 크기의 캔버스에서 같은 그래프는 늘 같은 자리에 선다
async function spot(page, doc, id) {
  const box = await page.getByTestId('memory-kg-canvas').boundingBox()
  const [width, height] = [Math.round(box.width), Math.round(box.height)]
  const shown = filterGraph(doc)
  const sim = createSimulation(shown.nodes, shown.links, { width, height })
  settleSimulation(sim, { budgetMs: 10_000 })
  const cam = fitCamera(sim.nodes, width, height)
  const at = sim.byId.get(id)
  return { x: box.x + at.x * cam.scale + cam.tx, y: box.y + at.y * cam.scale + cam.ty, box }
}

test('Settings › Memory opens the knowledge graph on demand, filters it and switches views', async ({ page }) => {
  const { table } = server()
  await stubApi(page, table)
  await openMemory(page)

  // 기본 Settings › Memory 화면에는 그래프와 전체 목록을 펼치지 않는다
  await expect(page.getByTestId('memory-knowledge-graph')).toHaveCount(0)
  await expect(page.getByTestId('memory-card')).toHaveCount(0)

  await page.getByTestId('memory-open-graph').click()
  const modal = page.getByTestId('memory-browser-modal')
  await expect(modal).toBeVisible()

  const kgPanel = modal.getByTestId('memory-knowledge-graph')
  await expect(kgPanel).toBeVisible()
  await expect(kgPanel.getByTestId('memory-kg-canvas')).toBeVisible()
  await expect(kgPanel.getByTestId('memory-kg-stats')).toContainText('4 memories · 1 topic')
  await expect(modal.getByTestId('memory-card')).toHaveCount(0)

  // 그래프의 ⋯ 에서 끈 것(개념 · 이어지지 않은 기억)은 그림과 셈에서 바로 빠진다
  const toggle = async (id) => {
    await kgPanel.getByTestId('memory-kg-options').click()
    await page.getByTestId(id).click()
  }
  await toggle('memory-kg-toggle-topics')
  await expect(kgPanel.getByTestId('memory-kg-stats')).not.toContainText('topic')
  await toggle('memory-kg-toggle-orphans')
  await expect(kgPanel.getByTestId('memory-kg-stats')).toContainText('3 memories')

  // Graph -> Split -> List 뷰 모드 전환
  const viewSwitch = modal.getByTestId('memory-view-mode')
  await viewSwitch.getByRole('radio', { name: 'Split', exact: true }).click()
  await expect(kgPanel).toBeVisible()
  await expect(modal.getByTestId('memory-card')).toHaveCount(1)
  await viewSwitch.getByRole('radio', { name: 'List', exact: true }).click()
  await expect(modal.getByTestId('memory-knowledge-graph')).toHaveCount(0)
  await expect(modal.getByTestId('memory-card')).toHaveCount(1)
})

test('a dot in the graph says its name when pointed at, and a click goes inside it', async ({ page }) => {
  const { state, table } = server()
  await stubApi(page, table)
  const modal = await openGraph(page)
  const doc = overview(state.links)
  const inside = modal.getByTestId('memory-kg-page')
  const name = modal.getByTestId('memory-kg-name')
  const graph = modal.getByTestId('memory-knowledge-graph')

  // 가리킨 점의 이름만 뜬다
  await expect(name).toHaveCount(0)
  const c = await spot(page, doc, C.id)
  await page.mouse.move(c.x, c.y)
  await expect(name).toHaveText('Deploys used to go out on Thursday.')
  const [tag, box] = [await name.boundingBox(), c.box]
  expect(tag.x).toBeGreaterThanOrEqual(box.x)
  expect(tag.x + tag.width).toBeLessThanOrEqual(box.x + box.width)
  expect(tag.y + tag.height).toBeLessThanOrEqual(box.y + box.height)
  const topic = await spot(page, doc, TOPIC)
  await page.mouse.move(topic.x, topic.y)
  await expect(name).toHaveText('#release')
  await page.mouse.move(box.x + 4, box.y + 4)
  await expect(name).toHaveCount(0)

  // 누르면 그 기억 안이다 - 목록에 없는 기억도 온전한 글을 읽고, 찾기 · 거름은 접힌다
  await page.mouse.click(c.x, c.y)
  await expect(inside).toHaveAttribute('data-node-id', C.id)
  await expect(inside.getByTestId('memory-card')).toContainText('Deploys used to go out on Thursday. That is the whole text.')
  await expect(modal.getByRole('heading', { name: 'Memory', exact: true })).toBeVisible()
  await expect(modal.getByTestId('memory-search-input')).toHaveCount(0)
  await expect(graph).toBeHidden()

  // 이어진 기억과 개념을 따라 걷는다 - 두 번 눌러도 한 걸음이다(두 번째 누름이 새로 선 줄을 누르지 않는다)
  await expect(inside.getByTestId('memory-kg-neighbor')).toHaveText(['Deploys go out on Friday.← Supersedes'])
  await inside.getByTestId('memory-kg-neighbor').dblclick()
  await expect(inside).toHaveAttribute('data-node-id', A.id)
  await expect(inside.getByTestId('memory-kg-neighbor')).toHaveCount(2)
  await inside.getByTestId('memory-kg-topics').getByRole('button', { name: '#release' }).click()
  await expect(inside).toHaveAttribute('data-node-id', TOPIC)
  await expect(modal.getByRole('heading', { name: '#release', exact: true })).toBeVisible()
  await expect(inside.getByTestId('memory-kg-neighbor')).toHaveText(['Deploys go out on Friday.', 'Release notes are written by the on-call.'])

  // 돌아가는 단추와 Esc 는 보던 그래프로 되돌리고, 그래프에서 누른 Esc 가 창을 닫는다
  await modal.getByTestId('modal-back').click()
  await expect(inside).toHaveCount(0)
  await expect(graph).toBeVisible()
  await page.mouse.click(topic.x, topic.y)
  await expect(inside).toHaveAttribute('data-node-id', TOPIC)
  await page.keyboard.press('Escape')
  await expect(inside).toHaveCount(0)
  await expect(modal).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(modal).toHaveCount(0)
})

test('dragging a dot moves it without opening it', async ({ page }) => {
  const { state, table } = server()
  await stubApi(page, table)
  const modal = await openGraph(page)
  const a = await spot(page, overview(state.links), A.id)
  await page.mouse.move(a.x, a.y)
  await page.mouse.down()
  await page.mouse.move(a.x + 60, a.y + 24, { steps: 6 })
  await expect(modal.getByTestId('memory-kg-name')).toHaveText('Deploys go out on Friday.')
  await page.mouse.up()
  await expect(modal.getByTestId('memory-kg-page')).toHaveCount(0)
  await expect(modal.getByTestId('memory-kg-canvas')).toBeVisible()
})

test('links are added and removed inside a memory of the graph', async ({ page }) => {
  const { state, table } = server()
  await stubApi(page, table)
  const modal = await openGraph(page)
  const a = await spot(page, overview(state.links), A.id)
  await page.mouse.click(a.x, a.y)
  const inside = modal.getByTestId('memory-kg-page')
  await expect(inside).toHaveAttribute('data-node-id', A.id)
  await expect(inside.getByTestId('memory-kg-unlink')).toHaveCount(0)

  await inside.getByTestId('memory-kg-edit-links').click()
  await expect(inside.getByTestId('memory-kg-unlink')).toHaveCount(2)
  await inside.getByTestId('memory-kg-unlink').first().click()
  await expect(inside.getByTestId('memory-kg-unlink')).toHaveCount(1)
  expect(state.unlinked).toEqual(['lnk_1'])

  await inside.getByTestId('memory-link-search').fill('staging')
  await inside.getByTestId('memory-link-result').click()
  await inside.getByTestId('memory-link-submit').click()
  await expect(inside.getByTestId('memory-kg-unlink')).toHaveCount(2)
  expect(state.linked).toEqual([{ source: A.id, target: E.id, relation: 'related' }])

  await inside.getByTestId('memory-kg-edit-links').click()
  await expect(inside.getByTestId('memory-kg-neighbor')).toHaveText(['Deploys used to go out on Thursday.Supersedes →', 'The staging server restarts at noon.'])
})

test.describe('on a phone', () => {
  test.use({ hasTouch: true })

  test('the graph fits the screen and a tap goes inside a memory', async ({ page }) => {
    const { table } = server()
    const only = { ...overview([]).nodes.find((n) => n.id === E.id), degree: 0 }
    table['GET /api/memory/graph/overview'] = () => json({ nodes: [only], links: [], matched_ids: [], stats: { memories: 1, concepts: 0, memory_links: 0, concept_links: 0, orphans: 1, truncated: false } })
    await stubApi(page, table)
    await openMemory(page)
    await page.setViewportSize({ width: 390, height: 844 })
    await page.getByTestId('memory-open-graph').click()
    const modal = page.getByTestId('memory-browser-modal')
    await expect(modal.getByTestId('memory-kg-stats')).toContainText('1 memory')

    // 자리 거름 다섯 개가 한 줄에 다 들고, 그래프는 굴리지 않아도 끝까지 보인다
    const filters = modal.getByTestId('memory-scope-filter')
    expect(await filters.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0)
    const canvas = modal.getByTestId('memory-kg-canvas')
    const [graph, frame] = [await canvas.boundingBox(), await modal.boundingBox()]
    expect(graph.y + graph.height).toBeLessThan(frame.y + frame.height)
    expect(frame.y + frame.height).toBeLessThanOrEqual(844)

    // 하나뿐인 기억은 가운데에 선다 - 손가락은 점보다 크니 조금 벗어나도 그 기억이 열린다
    await page.touchscreen.tap(graph.x + graph.width / 2 + 14, graph.y + graph.height / 2 + 8)
    const inside = modal.getByTestId('memory-kg-page')
    await expect(inside).toHaveAttribute('data-node-id', E.id)
    await expect(inside).toContainText('The staging server restarts at noon. That is the whole text.')
    await expect(inside.getByTestId('memory-kg-no-links')).toBeVisible()
    await modal.getByTestId('modal-back').tap()
    await expect(inside).toHaveCount(0)
    await page.touchscreen.tap(graph.x + 20, graph.y + 20)
    await expect(inside).toHaveCount(0)
    await expect(modal.getByTestId('memory-kg-name')).toHaveCount(0)
  })

  test('a tap on a dot does not press the row that appears under the finger', async ({ page }) => {
    const { state, table } = server()
    await stubApi(page, table)
    await openMemory(page)
    await page.setViewportSize({ width: 390, height: 844 })
    await page.getByTestId('memory-open-graph').click()
    const modal = page.getByTestId('memory-browser-modal')
    const inside = modal.getByTestId('memory-kg-page')
    await expect(modal.getByTestId('memory-kg-stats')).toContainText('4 memories')
    const a = await spot(page, overview(state.links), A.id)
    await page.touchscreen.tap(a.x, a.y)
    await expect(inside).toHaveAttribute('data-node-id', A.id)
    const row = await inside.getByTestId('memory-kg-neighbor').last().boundingBox()
    await modal.getByTestId('modal-back').tap()
    await expect(inside).toHaveCount(0)

    // 바탕을 끌어 그 점을 방금 줄이 섰던 자리로 옮기고 다시 누른다
    const to = { x: row.x + row.width / 2, y: row.y + row.height / 2 }
    expect(to.y).toBeGreaterThan(a.box.y)
    const grab = { x: a.box.x + 8, y: a.box.y + a.box.height - 8 }
    await page.mouse.move(grab.x, grab.y)
    await page.mouse.down()
    await page.mouse.move(grab.x + to.x - a.x, grab.y + to.y - a.y, { steps: 4 })
    await page.mouse.up()
    await page.touchscreen.tap(to.x, to.y)
    await expect(inside).toHaveAttribute('data-node-id', A.id)
    await expect(inside.getByTestId('memory-kg-neighbor')).toHaveCount(2)
    await page.waitForTimeout(300)                      // 늦게 오는 누름이 없다
    await expect(inside).toHaveAttribute('data-node-id', A.id)
  })
})
