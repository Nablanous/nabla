import { answerTeamName, openStudioTeam, teamSwitcher } from './studio.js'
// 2차 감사(V2-F-*) — 화면이 백엔드의 새 계약을 읽는지, 부작용을 고친 것이 다시 깨지지 않는지.
// 실모델은 부르지 않는다. Run 을 실제로 누르는 두 건은 NABLA_MOCK=1 인스턴스에서만 돈다(NABLA_MOCK_E2E=1 — 없으면 skip).
// 나머지는 route 로 가짜 응답을 주거나 부품을 페이지에 단독으로 띄운다(console-output.spec 과 같은 방식). 팀은 finally 에서 지운다.
import { test, expect } from './nablaTest.js'
import { removeTeam } from './cleanup.js'
import { openAgentTeams, chooseNewWorkflow } from './agentHub.js'
import { pickTab } from './frame.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const MOCK = process.env.NABLA_MOCK_E2E === '1'
const WS_KEYS = ['nabla.workspace', 'nabla.chat.workspace', 'nabla.run.workspace']

async function clearWorkspaces(page) {
  await page.addInitScript((keys) => {
    try { for (const k of keys) localStorage.removeItem(k) } catch {}
  }, WS_KEYS)
}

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

// ── V2-F-2 · V2-F-5 — Runs 의 미해결 칩과 종류별 표제, 토큰 하한 ─────────────────────────────
test('Runs shows the Unresolved chip with kind headings, and a partial token total reads as a lower bound', async ({ page }) => {
  const id = 'v2-unresolved'
  const row = { run_id: id, timestamp: new Date().toISOString(), mode: 'team', structure_name: 'V2 fixture',
    structure_id: 'v2_fixture', status: 'completed', query: 'Check the unresolved chip', calls: 3, seconds: 4.2,
    tokens: 12345, cost_usd: 0, rating: null, workspace: null, unresolved: 2, tokens_unknown_calls: 1 }
  const detail = { run_id: id, status: 'completed', query: 'Check the unresolved chip', final_output: 'Done.',
    structure: { meta: { id: 'v2_fixture', name: 'V2 fixture' }, graph: { nodes: [{ id: 'a', role: { title: 'A' } }], edges: [], final_output: 'a' } },
    totals: { calls: 3, seconds: 4.2, tokens: { total: 12345 }, tokens_unknown_calls: 1, tokens_complete: false },
    outcome: { unresolved: [
      { kind: 'gate', checker: 'reviewer', target: 'shipper', gap: 'still unsafe' },
      { kind: 'branch', checker: 'router', gap: '' },
    ] }, node_states: { a: { state: 'done' } }, node_executions: [] }
  await page.route((url) => url.pathname === '/api/runs', (route) => route.fulfill({ json: { total: 1, runs: [row] } }))
  await page.route((url) => url.pathname === `/api/runs/${id}`, (route) => route.fulfill({ json: detail }))
  await page.route((url) => url.pathname === `/api/runs/${id}/events`,
    (route) => route.fulfill({ json: { run_id: id, events: [], next: 0, done: true } }))
  await clearWorkspaces(page)
  await page.goto('/')
  await pickTab(page, 'Runs', 'runs')                               // 팔레트의 Go to - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  const tr = page.locator('[data-testid="run-row"]').filter({ hasText: 'Check the unresolved chip' })
  await expect(tr.getByTestId('unresolved-chip')).toHaveText('Unresolved 2')
  await expect(tr.getByTestId('run-row-when')).toHaveAttribute('title', /≥12\.3k tokens.*so the real total is higher/)      // 토큰은 시각의 툴팁이다(D769)
  await tr.click()
  await expect(page.getByText('≥12.3k tokens · 1 call unknown')).toBeVisible()
  const list = page.getByTestId('unresolved-list')
  await expect(list).toContainText('Unresolved — the run ended with 2 unresolved checks')
  await expect(list).toContainText("Handoff rejected — 'shipper' was not run")
  await expect(list).toContainText("Branch not taken — 'router' verdict could not be read")
})

// ── V2-F-2 — Build 실행 띠는 stopped 를 failed 로 세지 않는다. 끝난 run 의 요약은 띠가 말한 것을 되풀이하지 않는다 ───────────
test('the Build run strip counts stopped nodes apart from failed ones and flags unresolved checks; the summary does not repeat it', async ({ page }) => {
  await mountFixture(page, { panels: '/src/components/build/RunPanels.jsx', progress: '/src/components/BuildProgress.jsx' }, (React, { panels, progress }) => {
    const run = {
      status: 'stopped', totals: { calls: 2, seconds: 3, tokens: { total: 900 }, tokens_unknown_calls: 2 },
      node_states: { a: { state: 'done' }, b: { state: 'stopped', reason: 'rejected' }, c: { state: 'failed' } },
      outcome: { unresolved: [{ kind: 'gate', checker: 'a', target: 'b' }] },
    }
    const structure = { meta: { id: 'v2-sum', name: 'V2 summary' }, graph: { nodes: [{ id: 'a' }, { id: 'b' }, { id: 'c' }], edges: [], final_output: 'c' } }
    return React.createElement('div', null,
      React.createElement(progress.default, { structure, events: [], runDetail: run, runId: 'v2-sum', live: false, roster: [],
        selectedNode: null, onSelect: () => {}, onOpenRuns: () => {} }),
      React.createElement(panels.RunSummary, { run }))
  })
  const strip = page.getByTestId('build-progress')
  await expect(strip).toContainText('3/3 steps finished')
  await expect(strip).toContainText('1 failed')
  await expect(strip).not.toContainText('2 failed')
  await expect(strip.locator('[data-node="b"]')).toHaveAttribute('data-state', 'stopped')
  await expect(strip).toContainText('Verification is unresolved')
  await expect(strip).toContainText('3s')
  await expect(strip).not.toContainText('calls')
  await expect(strip).not.toContainText('tokens')
  // 요약 줄(상태 · 단계 수 · 소요 · Unresolved · Open in Runs)은 띠와 같은 사실이라 걷었다 - 한도 초과도 경고도 없는 run 이면 요약은 아무것도 그리지 않는다
  await expect(page.getByTestId('run-summary')).toHaveCount(0)
  await expect(page.getByTestId('unresolved-chip')).toHaveCount(0)
  await expect(page.getByRole('button', { name: /^Open in Runs/ })).toHaveCount(1)
})

// ── V2-F-1 — 대화 속 승인의 게이트 미리보기가 잘렸으면 전문 보기 ─────────────────────────────
test('a waiting conversation says the gate preview is cut and opens the full handoff on demand', async ({ page }) => {
  const full = 'Z'.repeat(1990) + ' — the middle — ' + 'Y'.repeat(3000) + ' END-OF-FULL-HANDOFF'
  let fetched = 0
  await page.route((url) => url.pathname === '/api/runs/v2-pane/gates/review%231/2', (route) => {
    fetched += 1
    return route.fulfill({ json: { node: 'review#1', iteration: 2, chars: full.length, bytes: full.length, truncated: false, text: full } })
  })
  await mountFixture(page, { sessions: '/src/components/session/RunSessions.jsx' }, (React, { sessions }) => {
    const node = { id: 'review#1', kind: 'human', role: { title: 'Review' } }
    const preview = 'Z'.repeat(2000)
    return React.createElement('div', { style: { height: 480 } }, React.createElement(sessions.default, {
      structure: { meta: { id: 'v2', name: 'V2' }, graph: { nodes: [node], edges: [], final_output: 'review#1' } },
      runId: 'v2-pane', live: true, roster: [],
      events: [
        { event: 'node_state', node: 'review#1', state: 'waiting', reason: 'awaiting_input', iteration: 2 },
        { event: 'approval_required', node: 'review#1', iteration: 2, prompt: 'Approve?', context_preview: preview,
          context_chars: 5026, context_path: 'C:/should/not/show.md' },
      ] }))
  })
  const note = page.getByTestId('gate-context-note')
  await expect(note).toContainText('Showing the first 2,000 of 5,026 characters')
  expect(fetched).toBe(0)                                           // 열기 전에는 받지 않는다
  await note.getByRole('button', { name: 'View full context' }).click()
  const dialog = page.getByRole('dialog', { name: 'Full handoff for review#1' })
  await expect(dialog.getByTestId('gate-context-text')).toContainText('END-OF-FULL-HANDOFF')
  expect(fetched).toBe(1)
  await expect(page.getByText('C:/should/not/show.md')).toHaveCount(0)   // 서버 경로는 화면에 없다
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
})

// ── V2-F-1 (e2e) — 대기 중 게이트의 전문이 실제 라우트로 온다 · V2-F-2 거절은 stopped 로 따로 센다 ─────
test.describe('gate handoff beyond the preview (mock backend)', () => {
  test.skip(!MOCK, 'Presses Run — needs the NABLA_MOCK=1 backend (NABLA_MOCK_E2E=1).')

  test('the conversation that waits opens the whole handoff; rejecting stops the run and the strip says stopped, not failed', async ({ page, request }) => {
    const id = 'v2gate_' + Math.random().toString(36).slice(2, 8)
    // 상류가 키 100개짜리 JSON 을 낸다(mock 이 키마다 값을 채운다) — 게이트 문맥이 2,000자를 넘고 전달 상한 4,000 안이다
    const schema = Object.fromEntries(Array.from({ length: 100 }, (_, i) => [`k${String(i + 1).padStart(3, '0')}`, 'string']))
    const node = (nid, title, extra) => ({ id: nid, model: { id: 'claude-code' }, agent_ref: 'claude', role: { title },
      role_prompt: `You are the ${title}.`, ...extra })
    const team = {
      meta: { id, name: `V2 gate ${id}`, version: 1, status: 'draft' },
      graph: {
        nodes: [node('drafter', 'Drafter', { output_contract: 'structured_json', output_schema: schema }),
                node('shipper', 'Shipper', { output_contract: 'prose' })],
        edges: [{ from: 'drafter', to: 'shipper', approval: true, handoff: { goal: 'Ship only if every item is filled' },
                  transfer: { mode: 'relay', payload: 'full' } }],
        parallel_groups: [], final_output: 'shipper',
      },
      policy: { workspace: 'none', max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
    }
    await clearWorkspaces(page)
    try {
      expect((await request.post(`${API}/api/structures`, { data: team })).ok()).toBeTruthy()
      await page.goto('/')
      await openAgentTeams(page)
      await openStudioTeam(page, id)
      await page.getByTestId('studio-run').click()
      const sheet = page.getByTestId('run-sheet')
      await sheet.getByPlaceholder('Describe the task for this team').fill('v2: fill the checklist then ship')
      await sheet.getByRole('button', { name: 'Run', exact: true }).click()
      // 도는 실행은 대화 보기로 선다(D790) - 사람을 기다리는 단계의 대화가 열리고, 승인은 그 대화 안에 있다(캔버스의 승인 띠는 없다)
      const talk = page.getByTestId('session')
      await expect(talk.getByRole('button', { name: 'Reject', exact: true })).toBeVisible({ timeout: 30000 })
      await expect(page.getByTestId('approvals-bar')).toHaveCount(0)
      const note = talk.getByTestId('gate-context-note')
      await expect(note).toContainText(/Showing the first 2,000 of [\d,]+ characters/)
      await note.getByRole('button', { name: 'View full context' }).click()
      const dialog = page.getByRole('dialog', { name: 'Full handoff for shipper' })
      await expect(dialog.getByTestId('gate-context-text')).toContainText('drafter:k100')   // 앞 2,000자 밖의 키
      await page.keyboard.press('Escape')
      await expect(dialog).toHaveCount(0)
      // 업무 상세(ProgressDetail)도 같은 표시를 붙인다
      await page.getByTestId('build-progress').getByRole('button', { name: /^Review 1 request/ }).click()
      await expect(page.getByTestId('progress-detail').getByTestId('gate-context-note').first()).toBeVisible()
      await page.keyboard.press('Escape')
      await talk.getByRole('button', { name: 'Reject', exact: true }).click()
      await expect(page.getByTestId('run-status')).toHaveText(/Stopped/, { timeout: 60000 })
      // 거절된 인계의 타깃은 실패가 아니라 멈춤이다 - 띠의 줄이 그렇게 말하고, 끝난 요약은 띠의 사실을 되풀이하지 않는다
      const strip = page.getByTestId('build-progress')
      // 대화 보기는 왼쪽 목록이 단계마다의 이름과 상태를 말하므로 단계 줄을 접어 둔다(D790) - 단계 수가 그 줄을 편다
      await expect(strip.getByTestId('progress-tasks')).toHaveCount(0)
      await strip.getByRole('button', { name: /steps finished$/ }).click()
      await expect(strip.locator('[data-node="shipper"]')).toHaveAttribute('data-state', 'stopped')
      await expect(strip.locator('[data-state="failed"]')).toHaveCount(0)        // 띠의 `N failed` 는 이 줄들을 센다
      await expect(page.getByTestId('run-summary')).toHaveCount(0)
    } finally {
      await removeTeam(request, id)
    }
  })
})

// ── V2-F-8 — 빈 새 팀에 붙여 넣고 저장하면 최종 노드가 서 있다 ─────────────────────────────
test('pasting into an empty new team sets the final node, so Save succeeds', async ({ page, request }) => {
  const clip = { nodes: [{ id: 'writer', agent_ref: 'claude', model: { id: 'claude-code' }, role: { title: 'Writer' },
    role_prompt: 'Write the answer.', position: { x: 40, y: 40 } }], edges: [], parallel_groups: [] }
  await page.addInitScript((c) => { try { localStorage.setItem('nabla.block_clip', JSON.stringify(c)) } catch {} }, clip)
  await clearWorkspaces(page)
  const name = 'V2 Paste ' + Math.random().toString(36).slice(2, 7)
  let id = null
  try {
    await page.goto('/')
    await openAgentTeams(page)
    await chooseNewWorkflow(page)
    await expect(page.getByText('Empty canvas')).toBeVisible()
    await page.locator('.react-flow__pane').click({ position: { x: 200, y: 200 } })
    await page.keyboard.press('ControlOrMeta+v')
    await expect(page.locator('.react-flow__node')).toHaveCount(1)
    // 검증 POST도 /api/structures 아래다. 실제 저장 응답이 끝난 뒤 정본을 읽는다.
    const saved = page.waitForResponse((r) => new URL(r.url()).pathname === '/api/structures' && r.request().method() === 'POST')
    await page.getByRole('button', { name: 'Save', exact: true }).click()
    await answerTeamName(page, name)                    // 이름 없이 연 팀의 첫 Save 가 이름을 묻는다(D532) - id 는 그 이름에서 나온다
    const res = await saved
    expect(res.status()).toBeLessThan(300)
    id = (await res.json()).meta.id
    const got = await (await request.get(`${API}/api/structures/${id}`)).json()
    expect(got.graph.final_output).toBe('writer_copy')
  } finally {
    await removeTeam(request, id)
  }
})

// ── V2-F-3 — 끊긴 스트림은 종료가 아니다: Reconnect 가 같은 세션에 다시 붙고, exited 는 exit 뒤에만 ─────────────
test('a lost stream reattaches to the same terminal and replays the backlog; only an exit event ends it', async ({ page }) => {
  const sockets = []
  await page.route((url) => url.pathname === '/api/terminals/v2-term', (route) => route.fulfill({ json: { id: 'v2-term', label: 'fixture' } }))
  await page.routeWebSocket('**/api/terminals/v2-term/stream', (ws) => {
    sockets.push(ws)
    if (sockets.length === 1) {
      ws.send(JSON.stringify({ event: 'backlog', data: 'FIRST-SCREEN\r\n' }))
      setTimeout(() => ws.close({ code: 1012, reason: 'service restart' }), 100)
    } else {
      ws.send(JSON.stringify({ event: 'backlog', data: 'SECOND-SCREEN\r\n' }))
    }
  })
  await mountFixture(page, { tv: '/src/components/TerminalView.jsx' }, (React, { tv }) => {
    window.v2States = []
    function Host() {
      const [signal, setSignal] = React.useState(0)
      window.v2Reconnect = () => setSignal((n) => n + 1)
      return React.createElement('div', { style: { height: 300 } }, React.createElement(tv.default, {
        sessionId: 'v2-term', className: 'h-full', reconnectSignal: signal, onState: (s) => window.v2States.push(s) }))
    }
    return React.createElement(Host)
  })
  const states = () => page.evaluate(() => window.v2States)
  const screen = page.locator('#fixture-root .xterm-rows')
  await expect.poll(async () => (await states()).slice(-1)[0]).toBe('disconnected')
  await expect(screen).toContainText('FIRST-SCREEN')
  expect(sockets).toHaveLength(1)                                    // 저절로 다시 붙지 않는다 - 부모의 Reconnect 가 붙인다
  await page.evaluate(() => window.v2Reconnect())
  await expect(screen).toContainText('SECOND-SCREEN')
  await expect(screen).not.toContainText('FIRST-SCREEN')             // 다시 붙을 때 화면을 비우고 되감았다
  expect(sockets).toHaveLength(2)
  expect((await states()).slice(-2)).toEqual(['reconnecting', 'live'])
  expect(await states()).not.toContain('exited')
  sockets[1].send(JSON.stringify({ event: 'exit', info: { exit_note: 'exited 0' } }))
  await sockets[1].close()
  await expect.poll(async () => (await states()).slice(-1)[0]).toBe('exited')
  expect((await states()).filter((s) => s === 'disconnected')).toHaveLength(1)     // exit 뒤의 닫힘은 끊김이 아니다
})

// ── D451 — 느린 뷰어는 연결을 유지한 채 snapshot 으로 따라잡는다: 비우기도 쓰기 큐 안에서 해야 옛 출력이 되살아나지 않는다 ──
test('a snapshot replaces the screen in write order and the connection stays open', async ({ page }) => {
  const sockets = []
  await page.route((url) => url.pathname === '/api/terminals/v2-snap', (route) => route.fulfill({ json: { id: 'v2-snap', label: 'fixture' } }))
  await page.routeWebSocket('**/api/terminals/v2-snap/stream', (ws) => {
    sockets.push(ws)
    ws.send(JSON.stringify({ event: 'backlog', data: 'FIRST-SCREEN\r\n' }))
  })
  await mountFixture(page, { tv: '/src/components/TerminalView.jsx' }, (React, { tv }) => {
    window.v2States = []
    return React.createElement('div', { style: { height: 300 } }, React.createElement(tv.default, {
      sessionId: 'v2-snap', className: 'h-full', onState: (s) => window.v2States.push(s) }))
  })
  await expect.poll(() => sockets.length).toBe(1)
  const screen = page.locator('#fixture-root .xterm-rows')
  await expect(screen).toContainText('FIRST-SCREEN')
  // 못 따라가는 뷰어 — xterm 의 쓰기 큐에 옛 출력이 쌓인 채로 스냅샷이 온다. 동기 `term.reset()` 은 그 옛 출력보다 먼저 실행돼 스냅샷 뒤에 되살린다.
  for (let i = 0; i < 20; i++) sockets[0].send(JSON.stringify({ event: 'data', data: 'OUTDATED-OUTPUT\r\n'.repeat(500) }))
  sockets[0].send(JSON.stringify({ event: 'snapshot', data: 'LATEST-SCREEN\r\n', info: { exit_note: null } }))
  sockets[0].send(JSON.stringify({ event: 'data', data: 'AFTER-SNAPSHOT\r\n' }))
  await expect(screen).toContainText('AFTER-SNAPSHOT')
  await expect(screen).toContainText('LATEST-SCREEN')
  await expect(screen).not.toContainText('OUTDATED-OUTPUT')
  await expect(screen).not.toContainText('FIRST-SCREEN')             // 스냅샷은 화면을 바꾼 것이지 이어 쓴 것이 아니다
  const states = await page.evaluate(() => window.v2States)
  expect(sockets).toHaveLength(1)                                    // 연결을 닫고 다시 붙지 않았다
  expect(states).not.toContain('reconnecting')
  expect(states[states.length - 1]).toBe('live')
})

// ── V2-F-6 — run 이 도는 동안에도 구성원이 같으면 같은 객체 ─────────────────────────────
test('the activity members stay the same object while a run ticks; only the runs list changes', async ({ page }) => {
  let tick = 0
  await page.route((url) => url.pathname === '/api/runs/active', (route) => {
    tick += 1
    return route.fulfill({ json: { runs: [{ run_id: 'v2-live', elapsed: tick * 3, calls: tick, busy_agents: ['claude'],
      nodes: { a: { state: 'running', agent_id: 'claude' } }, says: [{ node: 'a', text: `tick ${tick}` }] }] } })
  })
  await mountFixture(page, { live: '/src/lib/liveData.js' }, (React, { live }) => {
    window.v2Members = []
    window.v2Runs = []
    function Members() { const m = live.useLiveActivity(true); window.v2Members.push(m); return null }
    function Runs() { const r = live.useLiveRuns(true); window.v2Runs.push(r); return null }
    window.v2Refresh = live.refreshActivity
    return React.createElement(React.Fragment, null, React.createElement(Members), React.createElement(Runs))
  })
  await expect.poll(() => page.evaluate(() => window.v2Runs.filter((r) => r.length).length)).toBeGreaterThan(0)
  for (let i = 0; i < 3; i++) {
    const before = tick
    await page.evaluate(() => window.v2Refresh())
    await expect.poll(() => tick).toBeGreaterThan(before)
  }
  await expect.poll(() => page.evaluate(() => new Set(window.v2Runs.filter((r) => r.length)).size)).toBeGreaterThanOrEqual(3)
  const result = await page.evaluate(() => {
    const filled = window.v2Members.filter((m) => m.anyLive)
    return { distinct: new Set(filled).size, busy: [...filled[0].busyAgents] }
  })
  expect(result).toEqual({ distinct: 1, busy: ['claude'] })          // elapsed·says 가 바뀌어도 구성원 객체는 하나
})

// ── V2-F-4 — 옛 채팅 세션을 열어도 Build 의 실행 폴더가 그대로인지 재던 시험은 Nabla 의 Chat 화면(과 그 작업 폴더 키)과 함께 걷었다(D654)

// ── V2-F-12 — Build 툴바 팝오버는 Esc 로 닫히고 연 버튼으로 포커스가 돌아간다 ─────────────────────────────
test('toolbar popovers close on Escape and hand focus back to their button', async ({ page }) => {
  await clearWorkspaces(page)
  await page.goto('/')
  await openAgentTeams(page)
  await openStudioTeam(page, '__new__')                 // 이름 없는 빈 캔버스(D532)
  await expect(page.getByText('Empty canvas')).toBeVisible()
  const more = page.getByTestId('studio-more')
  await more.click()
  await expect(page.getByRole('menu', { name: 'More actions' })).toBeVisible()
  await expect(page.getByRole('menuitem', { name: 'Team settings…' })).toBeFocused()
  await page.keyboard.press('ArrowDown')
  await expect(page.getByRole('menuitem', { name: 'Run history' })).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('menu', { name: 'More actions' })).toHaveCount(0)
  await expect(more).toBeFocused()
  const add = page.getByTestId('studio-add')
  await add.click()
  await expect(page.getByRole('dialog', { name: 'Add node' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog', { name: 'Add node' })).toHaveCount(0)
  await expect(add).toBeFocused()
  // 팀 고르기도 같다 - Esc 로 닫히고 포커스는 단추로 돌아온다
  await teamSwitcher(page).click()
  await expect(page.getByRole('listbox', { name: 'Teams' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('listbox', { name: 'Teams' })).toHaveCount(0)
  await expect(teamSwitcher(page)).toBeFocused()
})
