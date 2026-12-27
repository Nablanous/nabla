// 노드의 터미널은 그 run 에서 그 노드가 턴을 보낸 세션뿐이다(lib/terminalMatch.js). 같은 에이전트를 쓰는 두 노드와 사람이 연 같은 에이전트의
// 셸을 한 대장에 두고, 노드 패널의 Terminal 탭과 대화 보기의 터미널이 어느 스트림에 붙는지 센다. 서버는 `/api/terminals` 와 스트림만 가짜로 답한다.
import { test, expect } from '@playwright/test'

const node = (id, title) => ({ id, agent_ref: 'claude', model: { id: 'claude-code' }, role: { title },
  role_prompt: `${title} the change.`, transport: 'pty', session_scope: 'run' })
const structure = { meta: { id: 'binding-fixture', name: 'Binding fixture' },
  graph: { nodes: [node('writer', 'Writer'), node('reviewer', 'Reviewer')], edges: [{ from: 'writer', to: 'reviewer' }], final_output: 'reviewer' } }
const events = [
  { event: 'run_start', structure },
  { event: 'node_start', node: 'writer', iteration: 1, transport: 'pty' },
  { event: 'node_state', node: 'writer', state: 'done', iteration: 1 },
  { event: 'node_start', node: 'reviewer', iteration: 1, transport: 'pty' },
  { event: 'node_state', node: 'reviewer', state: 'running', iteration: 1 },
]
const PERSON = { id: 'person-shell', label: 'Claude', agent_id: 'claude', run_id: null, node_id: null, node_ids: [], alive: true }
const SHARED = { id: 'shared-turns', label: 'writer · Claude', agent_id: 'claude', run_id: 'fixture-binding', node_id: 'writer',
  node_ids: ['writer', 'reviewer'], alive: true }
const SCREENS = { 'person-shell': 'PERSON SHELL PROMPT', 'shared-turns': 'REVIEWER TURN IN THE SHARED TERMINAL' }

async function stubTerminals(page, terminals) {
  const attached = []
  await page.route((url) => url.pathname === '/api/terminals', (route) => route.fulfill({ json: { terminals: terminals() } }))
  // TerminalView 는 스트림에 붙기 전에 그 세션을 한 번 읽는다(`GET /api/terminals/{sid}`) — 없는 세션은 서버처럼 404 다
  await page.route((url) => /^\/api\/terminals\/[^/]+$/.test(url.pathname), (route) => {
    const sid = decodeURIComponent(new URL(route.request().url()).pathname.split('/')[3])
    const row = terminals().find((t) => t.id === sid)
    return row ? route.fulfill({ json: { ...row, cols: 120, rows: 32 } }) : route.fulfill({ status: 404, json: { detail: 'Terminal not found' } })
  })
  await page.routeWebSocket(/\/api\/terminals\/[^/]+\/stream$/, (ws) => {
    const sid = decodeURIComponent(new URL(ws.url()).pathname.split('/')[3])
    attached.push(sid)
    ws.send(JSON.stringify({ event: 'backlog', data: `${SCREENS[sid] || sid}\r\n`, info: { id: sid, alive: true } }))
  })
  return attached
}

async function mount(page) {
  await page.goto('/')
  await page.evaluate(async ({ initial }) => {
    const React = (await import('/node_modules/.vite/deps/react.js')).default
    const { createRoot } = (await import('/node_modules/.vite/deps/react-dom_client.js')).default
    const { default: RunSessions } = await import('/src/components/session/RunSessions.jsx')
    const { default: NodePanel } = await import('/src/components/NodePanel.jsx')
    document.getElementById('root').style.display = 'none'
    const host = document.createElement('div')
    document.body.appendChild(host)
    createRoot(host).render(React.createElement(React.Fragment, null,
      React.createElement('div', { style: { height: 420 } }, React.createElement(RunSessions, initial)),
      React.createElement('div', { style: { height: 520 }, 'data-testid': 'panel-host' },
        React.createElement(NodePanel, { ...initial, nodeId: 'reviewer', onClose: () => {} }))))
  }, { initial: { runId: 'fixture-binding', structure, events, live: true, roster: [] } })
}

const panel = (page) => page.getByTestId('node-panel')
const openTerminalTab = (page) => panel(page).getByRole('radio', { name: 'Terminal', exact: true }).click()
const screen = (page) => page.getByTestId('session').getByTestId('session-terminal')          // 도는 단계(reviewer)의 대화가 저절로 열려 있다
const openSessionTerminal = (page) => page.getByTestId('session').getByRole('button', { name: 'Show the terminal', exact: true }).click()

test('a running node never attaches to a person shell of the same agent', async ({ page }) => {
  const attached = await stubTerminals(page, () => [PERSON])
  await mount(page)
  await openTerminalTab(page)
  await openSessionTerminal(page)
  await expect(panel(page)).toContainText('No live terminal for this node yet')
  await expect(screen(page)).toContainText('Opening the terminal')
  await page.waitForTimeout(2500)                     // 대장을 한 번 더 읽은 뒤에도(2초 폴링) 사람의 셸에 붙지 않는다
  expect(attached).toEqual([])
})

test('the next node of a run-scoped session attaches to the terminal it shares', async ({ page }) => {
  const attached = await stubTerminals(page, () => [PERSON, SHARED])
  await mount(page)
  await openTerminalTab(page)
  await openSessionTerminal(page)
  await expect(panel(page).locator('.xterm-rows').first()).toContainText('REVIEWER TURN IN THE SHARED TERMINAL')
  await expect(screen(page).locator('.xterm-rows').first()).toContainText('REVIEWER TURN IN THE SHARED TERMINAL')
  expect(attached).not.toContain('person-shell')
  expect(new Set(attached)).toEqual(new Set(['shared-turns']))
  await page.getByTestId('panel-host').screenshot({ path: test.info().outputPath('node-session-binding.png') })
})
