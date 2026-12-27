// 끝난 PTY 노드의 Terminal 탭은 세션이 닫힐 때 남긴 기록(WL1)을 읽기 전용 터미널에 다시 그린다. 서버는 그 노드의 기록 라우트만 가짜로 답한다.
import { test, expect } from '@playwright/test'

const writer = { id: 'writer', agent_ref: 'claude', model: { id: 'claude-code' }, role: { title: 'Writer' },
  role_prompt: 'Write the change.', transport: 'pty' }
const structure = { meta: { id: 'log-fixture', name: 'Log fixture' }, graph: { nodes: [writer], edges: [], final_output: 'writer' } }
const events = (state) => [
  { event: 'run_start', structure },
  { event: 'node_start', node: 'writer', iteration: 1, transport: 'pty' },
  { event: 'node_state', node: 'writer', state, iteration: 1 },
]
const log = (id, text, extra = {}) => ({ terminal_id: id, started_at: 1, exited_at: 2, exit_code: 0, cols: 100, rows: 12,
  truncated: false, clipped: false, bytes: text.length, text, ...extra })

async function stubLogs(page, runId, answers) {
  const calls = []
  await page.route((url) => url.pathname === `/api/runs/${runId}/nodes/writer/terminals`, (route) => {
    calls.push(route.request().url())
    const terminals = answers[Math.min(calls.length, answers.length) - 1]
    return route.fulfill({ json: { run_id: runId, node: 'writer', terminals } })
  })
  return calls
}

async function mount(page, props) {
  await page.goto('/')
  await page.evaluate(async (initial) => {
    const React = (await import('/node_modules/.vite/deps/react.js')).default
    const { createRoot } = (await import('/node_modules/.vite/deps/react-dom_client.js')).default
    const { default: NodePanel } = await import('/src/components/NodePanel.jsx')
    document.getElementById('root').style.display = 'none'
    const host = document.createElement('div')
    host.style.width = '760px'
    host.dataset.testid = 'panel-host'
    document.body.appendChild(host)
    const root = createRoot(host)
    // 같은 패널을 새 props 로 다시 그린다 — 열린 패널 앞에서 run 이 끝나는 순간
    window.renderPanel = (next) => root.render(React.createElement('div', { style: { height: 760 } },
      React.createElement(NodePanel, { ...initial, ...next, nodeId: 'writer', onClose: () => {} })))
    window.renderPanel({})
  }, { structure, roster: [], ...props })
  await page.getByTestId('node-panel').getByRole('radio', { name: 'Terminal', exact: true }).click()
}

const rerender = (page, props) => page.evaluate((next) => window.renderPanel(next), props)
const noTerminals = (page) => page.route((url) => url.pathname === '/api/terminals', (route) => route.fulfill({ json: { terminals: [] } }))

const screen = (page) => page.getByTestId('terminal-log').locator('.xterm-rows').first()

test('a finished node replays each saved terminal at its recorded size, latest first', async ({ page }) => {
  await stubLogs(page, 'fixture-log', [[
    log('t-first', '\x1b[1mFIRST SESSION\x1b[0m\r\nfirst output line\r\n', { exit_code: 1 }),
    log('t-second', '\x1b[2J\x1b[1;1H\x1b[32mSECOND SESSION\x1b[0m\r\n\x1b[3;5Hpainted at row three\r\n', { truncated: true }),
  ]])
  await mount(page, { runId: 'fixture-log', events: events('done'), live: false })
  await expect(page.getByTestId('node-terminal-log')).toBeVisible()
  await expect(screen(page)).toContainText('SECOND SESSION')
  await expect(screen(page)).toContainText('painted at row three')
  await expect(screen(page).locator(':scope > div')).toHaveCount(12)          // 기록된 rows 그대로 — 칸에 맞춰 줄이지 않는다
  await expect(page.getByTestId('terminal-log-notes')).toHaveText('Finished · Only the last part of this session was kept')
  await page.getByTestId('panel-host').screenshot({ path: test.info().outputPath('node-terminal-log.png') })
  await page.getByTestId('terminal-log-sessions').getByRole('radio', { name: 'Session 1' }).click()
  await expect(screen(page)).toContainText('FIRST SESSION')
  await expect(screen(page)).not.toContainText('SECOND SESSION')
  await expect(page.getByTestId('terminal-log-notes')).toHaveText('Stopped')
})

test('while the run is live a newer terminal of the node shows up once it closes, after an older log', async ({ page }) => {
  // 새 대화로 다시 연 노드 — 앞 세션의 기록은 이미 있고 새 세션(t-new)은 아직 열려 있다. 그것이 대장에서 사라지면 다시 읽는다
  const open = { now: true }
  await page.route((url) => url.pathname === '/api/terminals', (route) => route.fulfill({ json: { terminals: open.now
    ? [{ id: 't-new', agent_id: 'claude', run_id: 'fixture-live', node_id: 'writer', node_ids: ['writer'], alive: true }] : [] } }))
  const older = log('t-old', 'OLDER SESSION\r\n')
  const calls = await stubLogs(page, 'fixture-live', [[older], [older, log('t-new', 'NEWER SESSION AFTER THE GRACE\r\n')]])
  await mount(page, { runId: 'fixture-live', events: events('done'), live: true })
  await expect(screen(page)).toContainText('OLDER SESSION')
  await expect(page.getByTestId('terminal-log-open')).toHaveText("The terminal log appears here when this node's terminal closes")
  expect(calls.length).toBe(1)
  open.now = false
  await expect(screen(page)).toContainText('NEWER SESSION AFTER THE GRACE', { timeout: 15_000 })
  await expect(page.getByTestId('terminal-log-open')).toHaveCount(0)
  await expect(page.getByTestId('terminal-log-sessions').getByRole('radio', { name: 'Session 2' })).toBeChecked()
  expect(calls.length).toBe(2)
})

test('an older run without a saved log says so and does not keep asking', async ({ page }) => {
  const calls = await stubLogs(page, 'fixture-old', [[]])
  await mount(page, { runId: 'fixture-old', events: events('done'), live: false })
  await expect(page.getByTestId('terminal-log-empty')).toHaveText('No terminal log was saved for this node')
  await page.waitForTimeout(6000)
  expect(calls.length).toBe(1)
})

test('a node whose run ends while its panel is open asks again until the saved log arrives', async ({ page }) => {
  // 마지막 PTY 노드 — 노드 끝과 run 끝이 한 번에 와서 기록 칸은 대장을 보지 못한 채 열린다. 닫는 스레드가 아직 쓰는 중이면 첫 읽기는 비어 있다
  await noTerminals(page)
  const calls = await stubLogs(page, 'fixture-end', [[], [log('t-last', 'SAVED RIGHT AFTER THE RUN ENDED\r\n')]])
  await mount(page, { runId: 'fixture-end', events: events('running'), live: true })
  await rerender(page, { events: events('done'), live: false })
  await expect.poll(() => calls.length).toBe(1)
  await page.waitForTimeout(500)
  // 다시 묻는 2초 사이의 한 순간을 센다 — 기다리는 단언(toHaveCount)은 기록이 그려져 빈 줄이 사라질 때도 통과한다
  expect(await page.getByTestId('terminal-log-empty').count()).toBe(0)
  await expect(page.getByText('Loading the terminal log')).toBeVisible()
  await expect(screen(page)).toContainText('SAVED RIGHT AFTER THE RUN ENDED', { timeout: 15_000 })
  await expect.poll(() => calls.length, { timeout: 10_000 }).toBe(3)
  await page.waitForTimeout(3000)
  expect(calls.length).toBe(3)
})

test('a node with an older log still picks up the session that closed with the run', async ({ page }) => {
  // 앞 세션의 기록은 이미 있고 마지막 세션은 run 끝에 닫혔다 — 첫 읽기에 앞 기록만 있어도 더 늘지 않을 때까지 다시 묻는다
  await noTerminals(page)
  const older = log('t-old', 'OLDER SESSION\r\n')
  const calls = await stubLogs(page, 'fixture-end-two', [[older], [older, log('t-last', 'LAST SESSION CLOSED WITH THE RUN\r\n')]])
  await mount(page, { runId: 'fixture-end-two', events: events('running'), live: true })
  await rerender(page, { events: events('done'), live: false })
  await expect(screen(page)).toContainText('LAST SESSION CLOSED WITH THE RUN', { timeout: 15_000 })
  await expect(page.getByTestId('terminal-log-sessions').getByRole('radio', { name: 'Session 2' })).toBeChecked()
  await expect.poll(() => calls.length, { timeout: 10_000 }).toBe(3)
})

test('a log that was waiting for its terminal keeps loading while it asks again after the run ends', async ({ page }) => {
  // 노드는 먼저 끝났고 그 세션은 유예로 열려 있다. run 이 끝나 세션이 닫혔는데 기록이 아직 없으면 "기록 없음" 이 아니라 읽는 중이다
  const listed = { now: true }
  await page.route((url) => url.pathname === '/api/terminals', (route) => route.fulfill({ json: { terminals: listed.now
    ? [{ id: 't-grace', agent_id: 'claude', run_id: 'fixture-grace', node_id: 'writer', node_ids: ['writer'], alive: true }] : [] } }))
  const calls = await stubLogs(page, 'fixture-grace', [[], [], [], [log('t-grace', 'WRITTEN WHEN THE RUN CLOSED IT\r\n')]])
  await mount(page, { runId: 'fixture-grace', events: events('done'), live: true })
  await expect(page.getByTestId('terminal-log-empty')).toHaveText("The terminal log appears here when this node's terminal closes")
  listed.now = false
  await rerender(page, { live: false })
  await expect.poll(() => calls.length).toBeGreaterThanOrEqual(3)
  await page.waitForTimeout(500)
  expect(await page.getByTestId('terminal-log-empty').count()).toBe(0)
  await expect(page.getByText('Loading the terminal log')).toBeVisible()
  await expect(screen(page)).toContainText('WRITTEN WHEN THE RUN CLOSED IT', { timeout: 15_000 })
})

test('a terminal that exited on its own is waited for until the run closes it', async ({ page }) => {
  // TUI 가 스스로 끝나면 러너가 유예 뒤 닫을 때까지 대장에 alive: false 로 남는다. 기록은 그 닫힘에 쓰인다
  const listed = { now: true }
  await page.route((url) => url.pathname === '/api/terminals', (route) => route.fulfill({ json: { terminals: listed.now
    ? [{ id: 't-exited', agent_id: 'claude', run_id: 'fixture-exit', node_id: 'writer', node_ids: ['writer'], alive: false }] : [] } }))
  const calls = await stubLogs(page, 'fixture-exit', [[], [log('t-exited', 'SAVED WHEN THE RUN CLOSED IT\r\n')]])
  await mount(page, { runId: 'fixture-exit', events: events('done'), live: true })
  await expect(page.getByTestId('terminal-log-empty')).toHaveText("The terminal log appears here when this node's terminal closes")
  listed.now = false
  await expect(screen(page)).toContainText('SAVED WHEN THE RUN CLOSED IT', { timeout: 15_000 })
  expect(calls.length).toBe(2)
})
