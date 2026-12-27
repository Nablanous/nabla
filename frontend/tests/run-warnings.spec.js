// 건너뛴 기억 단계(D470)가 끝난 run 의 화면에 보인다 — run.json 의 `warnings`(`{kind: 'memory_skipped', node, reason}`)를 Runs 상세와 실행 요약이 읽는다.
// 응답은 전부 route 로 주고 실모델은 부르지 않는다. 부품(`RunSummary`)은 앱과 따로 띄운다(v2-ui.spec.js 와 같은 방식).
import { test, expect } from '@playwright/test'
import { pickTab } from './frame.js'

const SKIPS = [
  { kind: 'memory_skipped', node: 'researcher', reason: 'the memory store did not answer in time' },
  { kind: 'memory_skipped', node: 'writer', reason: 'memory workers are busy' },
]

// 부품을 앱과 따로 띄운다 — `build(React, mods)` 가 돌려준 엘리먼트를 새 루트에 그린다(앱의 #root 는 숨긴다)
async function mountFixture(page, modules, build) {
  await page.goto('/')
  await page.evaluate(async ({ modules, build }) => {
    const React = (await import('/node_modules/.vite/deps/react.js')).default
    const { createRoot } = (await import('/node_modules/.vite/deps/react-dom_client.js')).default
    const mods = {}
    for (const [name, path] of Object.entries(modules)) mods[name] = await import(path)
    document.getElementById('root').style.display = 'none'
    const host = document.createElement('div')
    host.id = 'fixture-root'
    document.body.appendChild(host)
    // eslint-disable-next-line no-new-func
    const make = new Function('React', 'mods', `return (${build})(React, mods)`)
    createRoot(host).render(make(React, mods))
  }, { modules, build: build.toString() })
}

async function openRun(page, id, query, warnings, status = 'completed') {
  const row = { run_id: id, timestamp: new Date().toISOString(), mode: 'team', structure_name: 'Warn fixture', structure_id: 'warn_fixture',
    status, query, calls: 2, seconds: 1.5, tokens: 100, cost_usd: 0, rating: null, workspace: null, unresolved: 0, tokens_unknown_calls: 0 }
  const detail = { run_id: id, status, query, final_output: 'Done.',
    structure: { meta: { id: 'warn_fixture', name: 'Warn fixture' }, graph: { nodes: [{ id: 'researcher', role: { title: 'R' } }], edges: [], final_output: 'researcher' } },
    totals: { calls: 2, seconds: 1.5, tokens: { total: 100 }, tokens_unknown_calls: 0, tokens_complete: true },
    outcome: { unresolved: [] }, node_states: { researcher: { state: 'done' } }, node_executions: [],
    ...(warnings ? { warnings } : {}) }
  await page.route((url) => url.pathname === '/api/runs', (route) => route.fulfill({ json: { total: 1, runs: [row] } }))
  await page.route((url) => url.pathname === `/api/runs/${id}`, (route) => route.fulfill({ json: detail }))
  await page.route((url) => url.pathname === `/api/runs/${id}/events`,
    (route) => route.fulfill({ json: { run_id: id, events: [], next: 0, done: true } }))
  await page.goto('/')
  await pickTab(page, 'Runs', 'runs')                               // 팔레트의 Go to - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  await page.locator('[data-testid="run-row"]').filter({ hasText: query }).click()
}

test('Runs says which nodes ran without memory and why', async ({ page }) => {
  await openRun(page, 'warn-memory', 'Check the memory warning', SKIPS)
  const box = page.getByTestId('run-warnings')
  await expect(box).toContainText('Memory skipped on 2 nodes')
  await expect(box).toContainText('Researcher')
  await expect(box).toContainText('the memory store did not answer in time')
  await expect(box).toContainText('Writer')
  await expect(box).toContainText('memory workers are busy')
})

// 병렬 + 집계(D563) — 빠진 작업자와 하나씩 돈 그룹도 같은 상자에 뜬다. 모르는 kind 는 그리지 않는다
test('Runs says which worker was left out and which group ran one at a time', async ({ page }) => {
  await openRun(page, 'warn-aggregate', 'Check the aggregate warnings', [
    { kind: 'aggregate_candidate_failed', node: 'beta', reason: 'this candidate ended failed; the aggregate goes on without it' },
    { kind: 'parallel_serialized', node: 'workers', reason: 'these members shared the run folder, so they ran one at a time' },
    { kind: 'a_later_kind', node: 'x', reason: 'a kind this screen does not know' },
  ])
  const box = page.getByTestId('run-warnings')
  await expect(box).toContainText('1 worker left out of the comparison')
  await expect(box).toContainText('the aggregate goes on without it')
  await expect(box).toContainText('1 parallel group ran one at a time')
  await expect(box).not.toContainText('a kind this screen does not know')
  await expect(box).not.toContainText('Memory skipped')
})

// PR #132 의 새 상태(`verification_failed`)와 겹치는 자리 — 두 표시는 서로 모르고 따로 그려지지만, 겹침을 한 번은 못 박아 둔다(교차 검토가 권했다)
test('a run that ended in Verification failed still lists its memory warnings', async ({ page }) => {
  await openRun(page, 'warn-vf', 'Check verification plus memory', SKIPS, 'verification_failed')
  await expect(page.locator('[data-testid="run-row"]').filter({ hasText: 'Check verification plus memory' })).toContainText('Verification failed')
  const box = page.getByTestId('run-warnings')
  await expect(box).toContainText('Memory skipped on 2 nodes')
  await expect(box).toContainText('memory workers are busy')
})

test('a run recorded before warnings existed shows no warning box', async ({ page }) => {
  await openRun(page, 'warn-old', 'An older run without the field', undefined)
  await expect(page.getByTestId('run-final-output')).toBeVisible()
  await expect(page.getByTestId('run-warnings')).toHaveCount(0)
})

test('a long list of skipped nodes is cut with a count', async ({ page }) => {
  const many = Array.from({ length: 6 }, (_, i) => ({ kind: 'memory_skipped', node: `node-${i}`, reason: 'memory workers are busy' }))
  await openRun(page, 'warn-many', 'Check the long warning list', many)
  const box = page.getByTestId('run-warnings')
  await expect(box).toContainText('Memory skipped on 6 nodes')
  await expect(box).toContainText('Node 0')
  await expect(box).toContainText('and 2 more')
  await expect(box).not.toContainText('Node 5')
})

test('unknown warning kinds are ignored, not drawn as memory problems', async ({ page }) => {
  await openRun(page, 'warn-other', 'Check an unknown kind', [{ kind: 'something_else', node: 'x', reason: 'not ours' }])
  await expect(page.getByTestId('run-final-output')).toBeVisible()
  await expect(page.getByTestId('run-warnings')).toHaveCount(0)
})

// Studio 에서 끝난 run 의 상태는 캔버스 머리가 말한다(요약은 상태를 되풀이하지 않는다) - 머리와 요약을 같은 run 으로 함께 띄운다
test('a run that ended in Verification failed says so in the canvas header and the summary still carries the warning box', async ({ page }) => {
  await mountFixture(page, { panels: '/src/components/build/RunPanels.jsx', head: '/src/components/canvas/CanvasHeader.jsx', lib: '/src/lib/canvasHeader.js' },
    (React, { panels, head, lib }) => React.createElement('div', null,
      React.createElement(head.default, { structure: { meta: { id: 'warn-vf-sum', name: 'Warn fixture' }, graph: { nodes: [{ id: 'a' }], edges: [] } },
        status: lib.teamStatus({ run: 'verification_failed' }) }),
      React.createElement(panels.RunSummary, { run: {
        status: 'verification_failed', totals: { calls: 2, seconds: 3, tokens: { total: 900 }, tokens_unknown_calls: 0 },
        node_states: { a: { state: 'done' } }, outcome: { unresolved: [] },
        warnings: [{ kind: 'memory_skipped', node: 'a', reason: 'memory workers are busy' }],
      } })))
  await expect(page.getByTestId('canvas-header').getByTestId('run-status')).toHaveText('Verification failed')
  await expect(page.getByTestId('run-summary')).toHaveCount(0)
  await expect(page.getByTestId('run-warnings')).toContainText('Memory skipped on 1 node')
})

test('the run summary in Studio carries the warning box without repeating the run strip', async ({ page }) => {
  await mountFixture(page, { panels: '/src/components/build/RunPanels.jsx' }, (React, { panels }) =>
    React.createElement(panels.RunSummary, { run: {
      status: 'completed', totals: { calls: 2, seconds: 3, tokens: { total: 900 }, tokens_unknown_calls: 0 },
      node_states: { a: { state: 'done' } }, outcome: { unresolved: [] },
      warnings: [{ kind: 'memory_skipped', node: 'a', reason: 'The Nabla database is not reachable right now' }],
    } }))
  await expect(page.getByTestId('run-summary')).toHaveCount(0)                  // 단계 수 · 소요는 실행 띠가 말한다
  await expect(page.locator('#fixture-root')).not.toContainText('step')
  const box = page.getByTestId('run-warnings')
  await expect(box).toContainText('Memory skipped on 1 node')
  await expect(box).not.toContainText('1 nodes')
  await expect(box).toContainText('The Nabla database is not reachable right now')
})
