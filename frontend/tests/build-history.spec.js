import { expectStudioTeamId, openRunHistory, openStudioTeam } from './studio.js'
// 실행 파일이나 모델을 건드리지 않고 저장 기록 응답으로 Build 이력 탐색을 검증한다.
import { test, expect } from './nablaTest.js'
import { INSPECTOR } from './selectors.js'
import { openAgentTeams } from './agentHub.js'

const team = {
  meta: { id: 'history_fixture', name: 'Public documentation research', version: 1, status: 'draft' },
  graph: { nodes: [{ id: 'research', agent_ref: 'claude', role: { title: 'Research sources' },
    role_prompt: '공개 문서의 출처를 확인하라.', transport: 'headless', position: { x: 80, y: 80 } }],
  edges: [], parallel_groups: [], final_output: 'research' },
  policy: { max_parallel: 1, max_total_calls: 1 },
}
const other = { ...team, meta: { ...team.meta, id: 'other_history_fixture', name: 'Other team' } }
const timestamp = '2026-01-15T12:00:00Z'
const record = (id, query, structure = team) => ({
  run_id: id, timestamp, status: 'completed', structure, query, final_output: `Checked sources for ${query}.`,
  totals: { calls: 1, seconds: 4, tokens: { total: 40 } },
  node_executions: [{ node: 'research', agent_id: 'claude', status: 'ok', iteration: 1,
    seconds: 4, output_raw: `Recorded research: ${query}.`, transport: 'headless' }],
})
const summary = (run) => ({ run_id: run.run_id, timestamp: run.timestamp, structure_id: run.structure.meta.id,
  structure_name: run.structure.meta.name, status: run.status, query: run.query, calls: 1, tokens: 40, rating: run.rating })
const events = (run) => [
  { event: 'node_state', node: 'research', agent_id: 'claude', state: 'running', iteration: 1, ts: timestamp },
  { event: 'node_state', node: 'research', agent_id: 'claude', state: 'done', iteration: 1, ts: '2026-01-15T12:00:04Z' },
]

async function fixture(page, { records, structure = team, liveRuns = [], onList, onDetail, onRate } = {}) {
  await page.addInitScript(() => {
    localStorage.clear()
  })
  await page.route('**/api/chat/sessions**', (route) => route.fulfill({ json: { sessions: [] } }))
  await page.route('**/api/structures**', (route) => {
    const path = new URL(route.request().url()).pathname
    if (path.endsWith('/validate')) return route.fulfill({ json: { valid: true, errors: [], warnings: [] } })
    if (path === '/api/structures') return route.fulfill({ json: [structure, other] })
    const found = [structure, other].find((item) => path === `/api/structures/${item.meta.id}`)
    return route.fulfill({ status: found ? 200 : 404, json: found || {} })
  })
  await page.route('**/api/runs**', async (route) => {
    const req = route.request(), url = new URL(req.url())
    if (url.pathname === '/api/runs/active') return route.fulfill({ json: liveRuns })
    if (url.pathname === '/api/runs/summary') return route.fulfill({ json: {
      total: { runs: records.length, tokens: records.length * 40 }, today: { runs: 0 } } })
    if (url.pathname === '/api/runs') {
      const offset = Number(url.searchParams.get('offset') || 0)
      const selected = url.searchParams.get('structure_id')
      const rows = records.filter((run) => !selected || run.structure.meta.id === selected).map(summary)
      onList?.(url)
      return route.fulfill({ json: { total: rows.length, runs: rows.slice(offset, offset + 500) } })
    }
    const run = records.find((item) => url.pathname.split('/')[3] === item.run_id)
    if (run && url.pathname.endsWith('/rating')) {
      const body = req.postDataJSON()
      onRate?.(run.run_id, body)
      run.rating = body.rating
      run.rating_comment = body.comment
      return route.fulfill({ json: { ok: true } })
    }
    if (run && url.pathname.endsWith('/events')) return route.fulfill({ json: { events: events(run), next: 2, done: true } })
    if (run && url.pathname === `/api/runs/${run.run_id}`) {
      await onDetail?.(run.run_id)
      return route.fulfill({ json: run })
    }
    return route.fulfill({ status: 404, json: { detail: 'No run in test fixture' } })
  })
  await page.goto('/')
  await openAgentTeams(page)
  await openStudioTeam(page, structure.meta.id)
  await openRunHistory(page)
  return page.getByTestId('build-run-history')
}

test('Build opens only the selected team history, node details, and preserves saved comments without an input', async ({ page }) => {
  const saved = { ...record('fixture-saved', 'Public format reference'), rating: 4, rating_comment: 'Useful source comparison.' }
  const foreign = record('fixture-foreign', 'Unrelated project result', other)
  const rates = [], filters = []
  const history = await fixture(page, { records: [saved, foreign],
    liveRuns: [{ run_id: 'foreign-live', structure_id: other.meta.id, query: 'Unrelated active work' }],
    onList: (url) => filters.push(url.searchParams.get('structure_id')),
    onRate: (id, body) => rates.push({ id, ...body }),
  })
  await expect(history.locator('[data-testid="run-row"]')).toHaveCount(1)
  await expect(history).not.toContainText('Unrelated')
  await history.locator('[data-testid="run-row"]').first().click()
  await expect(history.getByText(saved.final_output, { exact: true })).toBeVisible()
  await expect(history.getByText(saved.rating_comment, { exact: true })).toBeVisible()
  await expect(page.getByPlaceholder('One-line comment')).toHaveCount(0)
  await history.getByTitle('5 / 5', { exact: true }).click()
  await expect.poll(() => rates).toEqual([{ id: saved.run_id, rating: 5, comment: saved.rating_comment }])
  await expect(history.getByText('Saved', { exact: true })).toBeVisible()
  await page.screenshot({ path: test.info().outputPath('team-run-history.png') })
  await history.getByTestId('run-timeline').locator('[title*="research" i]').first().click()
  await expect(history.getByTestId('node-panel')).toContainText('Recorded research: Public format reference.')
  expect(filters).toContain(team.meta.id)
  await history.getByRole('button', { name: 'Back to canvas' }).click()
  await expect(history).toBeHidden()
  await expectStudioTeamId(page, team.meta.id)
  await expect(page.locator('.react-flow__node').filter({ hasText: 'Research sources' })).toBeVisible()
})

test('selected team history reaches records after the first API page', async ({ page }) => {
  const records = Array.from({ length: 502 }, (_, index) => record(`fixture-page-${index}`, `Documentation review ${index}`))
  const offsets = []
  const history = await fixture(page, { records, onList: (url) => {
    if (url.searchParams.get('structure_id') === team.meta.id) offsets.push(Number(url.searchParams.get('offset') || 0))
  } })
  await history.getByPlaceholder('Search runs').fill('Documentation review 501')
  await expect(history.locator('[data-testid="run-row"]')).toHaveCount(1)
  await history.locator('[data-testid="run-row"]').first().click()
  await expect(history.getByText(records[501].final_output, { exact: true })).toBeVisible()
  // 개발 서버의 StrictMode 재마운트는 같은 읽기를 두 번 수행할 수 있다.
  expect([...new Set(offsets)]).toEqual([0, 500])
})

test('a slow prior run response cannot replace the last selected run or leak into another team', async ({ page }) => {
  let releaseFirst
  const firstResponse = new Promise((resolve) => { releaseFirst = resolve })
  let firstRequested = false
  const first = record('fixture-first', 'Older documentation review')
  const second = record('fixture-second', 'Recent documentation review')
  const history = await fixture(page, { records: [first, second], onDetail: async (id) => {
    if (id === first.run_id) { firstRequested = true; await firstResponse }
  } })
  await history.locator('[data-testid="run-row"]').filter({ hasText: first.query }).click()
  await expect.poll(() => firstRequested).toBe(true)
  await history.locator('[data-testid="run-row"]').filter({ hasText: second.query }).click()
  await expect(history.getByText(second.final_output, { exact: true })).toBeVisible()
  const firstReturned = page.waitForResponse((response) => new URL(response.url()).pathname === `/api/runs/${first.run_id}`)
  releaseFirst()
  await firstReturned
  await expect(history.getByText(second.final_output, { exact: true })).toBeVisible()
  await expect(history.getByText(first.final_output, { exact: true })).toHaveCount(0)
  await openStudioTeam(page, other.meta.id)
  await expect(history).toBeHidden()
  await openRunHistory(page)
  await expect(history).toContainText('No runs for this team yet')
  await expect(history.getByText(second.final_output, { exact: true })).toHaveCount(0)
})

test('browsing a previous run preserves the current workflow subscription and its completed output', async ({ page }) => {
  let socket
  const current = record('fixture-current', 'Current reference check')
  const previous = record('fixture-previous', 'Previous reference check')
  await page.routeWebSocket('**/api/runs/fixture-current/stream*', (ws) => {
    socket = ws
    ws.send(JSON.stringify({ event: 'run_start', run_id: current.run_id, structure: team }))
    ws.send(JSON.stringify({ event: 'node_state', node: 'research', state: 'running', iteration: 1 }))
  })
  const history = await fixture(page, { records: [previous],
    liveRuns: [{ run_id: current.run_id, structure_id: team.meta.id, structure_name: team.meta.name,
      query: current.query, status: 'running' }],
  })
  await expect.poll(() => !!socket).toBe(true)
  await history.locator('[data-testid="run-row"]').first().click()
  await expect(history.getByText(previous.final_output, { exact: true })).toBeVisible()
  await expect(page.getByPlaceholder('One-line comment')).toHaveCount(0)
  socket.send(JSON.stringify({ event: 'node_state', node: 'research', state: 'done', iteration: 1 }))
  socket.send(JSON.stringify({ event: 'result', run: current }))
  await history.getByRole('button', { name: 'Back to canvas' }).click()
  await expect(page.getByTestId('run-status')).toContainText('Completed')
  await expect(page.getByText(current.final_output, { exact: true })).toBeVisible()
  await expect(page.getByPlaceholder('One-line comment')).toHaveCount(0)
})

test('canvas resizing fits every node without controls covering it or changing its stored position', async ({ page }) => {
  const wide = { ...team, graph: { ...team.graph,
    nodes: ['First source', 'Second source', 'Verify sources'].map((title, index) => ({ ...team.graph.nodes[0],
      id: `source${index}`, role: { title }, position: { x: 80 + index * 320, y: 120 } })), final_output: 'source2',
  } }
  const history = await fixture(page, { records: [], structure: wide })
  await history.getByRole('button', { name: 'Back to canvas' }).click()
  const nodePositions = () => page.locator('.react-flow__node').evaluateAll((nodes) => nodes.map((node) => node.style.transform))
  const positions = await nodePositions()
  await page.setViewportSize({ width: 960, height: 640 })
  await expect.poll(async () => page.locator('.react-flow__node').evaluateAll((nodes) => nodes.every((node) => {
    const box = node.getBoundingClientRect(), canvas = node.closest('.react-flow').getBoundingClientRect()
    const x = box.x + box.width / 2, y = box.y + box.height / 2
    return box.left >= canvas.left && box.right <= canvas.right && box.top >= canvas.top && box.bottom <= canvas.bottom
      && document.elementFromPoint(x, y)?.closest('.react-flow__node') === node
  }))).toBe(true)
  expect(await nodePositions()).toEqual(positions)
  await page.screenshot({ path: test.info().outputPath('resized-build-canvas.png') })
  await page.locator('.react-flow__node').filter({ hasText: 'First source' }).click()
  await expect(page.locator(INSPECTOR)).toBeVisible()
})
