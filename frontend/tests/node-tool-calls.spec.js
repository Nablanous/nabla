// 노드 패널의 출력은 도구 호출을 한 줄로 접고, 누르면 run 기록이 싣는 칸(대상 · 설명 · 바뀐 줄 · 결과 · 출력의 앞부분)을 펼친다(lib/cliTranscript.js 의 callDetail).
// 사건은 러너가 내는 node_output 꼴 그대로다(설계 chat-cli-parity §3 — call_id 는 `<호출 번호>:<벤더 id>`). 서버는 쓰지 않는다.
import { test, expect } from '@playwright/test'

const builder = { id: 'builder', agent_ref: 'claude', model: { id: 'claude-code' }, role: { title: 'Builder' },
  role_prompt: 'Make the tests pass.', transport: 'headless' }
const structure = { meta: { id: 'tool-fixture', name: 'Tool fixture' }, graph: { nodes: [builder], edges: [], final_output: 'builder' } }
const out = (iteration, kind, extra) => ({ event: 'node_output', node: 'builder', iteration, kind, ...extra })
const HEAD = Array.from({ length: 12 }, (_, n) => `FAIL test ${n + 1}`).join('\n')
const events = (state) => [
  { event: 'run_start', structure },
  { event: 'node_start', node: 'builder', iteration: 1, transport: 'headless' },
  { event: 'node_state', node: 'builder', state: 'running', iteration: 1 },
  out(1, 'say', { text: 'I will run the tests first.\n\n' }),
  out(1, 'tool', { tool: 'Bash', target: "bash -lc 'npm test -- --watch=false'", desc: 'Run the unit tests', call_id: '1:toolu_a' }),
  out(1, 'result', { call_id: '1:toolu_a', ok: false, text: HEAD, lines: 40, exit_code: 1 }),
  out(1, 'write', { tool: 'Edit', target: 'src/app.js', call_id: '1:toolu_b', added: 3, removed: 1 }),
  out(1, 'result', { call_id: '1:toolu_b', ok: true, text: 'The file src/app.js has been updated.', lines: 1 }),
  { event: 'node_start', node: 'builder', iteration: 2, transport: 'headless' },
  out(2, 'say', { text: 'Round two checks again.\n\n' }),
  out(2, 'tool', { tool: 'Bash', target: 'npm test', call_id: '2:toolu_c' }),
  ...(state === 'done' ? [out(2, 'result', { call_id: '2:toolu_c', ok: true, text: '40 passed', lines: 1, exit_code: 0 }),
    { event: 'node_state', node: 'builder', state: 'done', iteration: 2 }] : []),
]

async function mount(page, props) {
  await page.goto('/')
  await page.evaluate(async (initial) => {
    const React = (await import('/node_modules/.vite/deps/react.js')).default
    const { createRoot } = (await import('/node_modules/.vite/deps/react-dom_client.js')).default
    const { default: NodePanel } = await import('/src/components/NodePanel.jsx')
    document.getElementById('root').style.display = 'none'
    const host = document.createElement('div')
    host.style.width = '640px'
    host.dataset.testid = 'panel-host'
    document.body.appendChild(host)
    createRoot(host).render(React.createElement('div', { style: { height: 900 } },
      React.createElement(NodePanel, { ...initial, nodeId: 'builder', onClose: () => {} })))
  }, { runId: 'fixture-tools', structure, roster: [], ...props })
}

const calls = (page) => page.getByTestId('node-panel').getByTestId('tool-call')

test('a tool call folds to one line and unfolds into its recorded input and result', async ({ page }) => {
  await mount(page, { events: events('done'), live: false })
  await expect(calls(page)).toHaveCount(3)
  const shell = calls(page).nth(0)
  await expect(shell).toHaveAttribute('data-state', 'failed')
  await expect(shell.getByRole('button')).toHaveAttribute('aria-expanded', 'false')
  await expect(shell.getByRole('button')).toContainText('Bash')
  await expect(shell.getByRole('button')).toContainText('npm test -- --watch=false')
  await expect(shell.getByRole('button')).toContainText('failed')
  await expect(shell.getByTestId('tool-call-detail')).toHaveCount(0)
  await shell.getByRole('button').click()
  const detail = shell.getByTestId('tool-call-detail')
  await expect(detail).toContainText('Command')
  await expect(detail).toContainText("bash -lc 'npm test -- --watch=false'")
  await expect(detail).toContainText('Run the unit tests')
  await expect(detail).toContainText('Failed')
  await expect(detail.getByTestId('tool-call-output')).toContainText('FAIL test 12')
  await expect(detail).toContainText('First 12 of 40 lines')
  const edit = calls(page).nth(1)
  await edit.getByRole('button').click()
  await expect(edit.getByTestId('tool-call-detail')).toContainText('+3 -1')
  await expect(edit.getByTestId('tool-call-detail')).toContainText('Succeeded')
  // 회차마다 머리를 둔다 - 두 회차의 글이 한 덩어리가 되지 않는다
  await expect(page.getByTestId('node-transcript-round')).toHaveCount(2)
  await expect(page.getByTestId('node-panel')).toContainText('Round 2')
  await page.getByTestId('panel-host').screenshot({ path: test.info().outputPath('node-tool-calls.png') })
})

test('while the node runs the open call reads as running and the others keep their result', async ({ page }) => {
  await mount(page, { events: events('running'), live: true })
  await expect(calls(page)).toHaveCount(3)
  await expect(calls(page).nth(2)).toHaveAttribute('data-state', 'running')
  await calls(page).nth(2).getByRole('button').click()
  await expect(calls(page).nth(2).getByTestId('tool-call-detail')).toContainText('Running')
  await expect(calls(page).nth(0)).toHaveAttribute('data-state', 'failed')
})

test('a call left open in an earlier round does not read as running once the next round starts', async ({ page }) => {
  const evs = [
    { event: 'run_start', structure },
    { event: 'node_start', node: 'builder', iteration: 1, transport: 'headless' },
    { event: 'node_state', node: 'builder', state: 'running', iteration: 1 },
    out(1, 'tool', { tool: 'Bash', target: 'npm test', call_id: '1:toolu_open' }),
    { event: 'node_start', node: 'builder', iteration: 2, transport: 'headless' },
    { event: 'node_state', node: 'builder', state: 'running', iteration: 2 },
  ]
  await mount(page, { events: evs, live: true })
  await expect(calls(page)).toHaveCount(1)
  await expect(calls(page).first()).toHaveAttribute('data-state', 'none')
})

test('spawned instances of an agent without call ids mark only the latest call as running', async ({ page }) => {
  // API 에이전트는 call_id 도 결과도 내지 않는다. 인스턴스 둘이 번갈아 부르면 가장 최근 호출(worker#1 의 둘째)만 도는 중이다
  const call = (node, tool) => ({ event: 'node_output', node, iteration: 1, kind: 'tool', tool, text: `${tool} {"path": "${node}.md"}` })
  const evs = [
    { event: 'run_start', structure },
    { event: 'node_state', node: 'builder', state: 'running', iteration: 1 },
    call('builder#1', 'read_file'), call('builder#2', 'web_fetch'), call('builder#1', 'write_file'),
  ]
  await mount(page, { events: evs, live: true })
  await expect(calls(page)).toHaveCount(3)
  await expect(calls(page).nth(0)).toHaveAttribute('data-state', 'none')
  await expect(calls(page).nth(1)).toHaveAttribute('data-state', 'running')
  await expect(calls(page).nth(2)).toHaveAttribute('data-state', 'none')
  await expect(page.getByTestId('node-panel')).toContainText('builder#1 · Round 1')
  await calls(page).nth(1).getByRole('button').click()
  await expect(calls(page).nth(1).getByTestId('tool-call-detail')).toContainText('{"path": "builder#1.md"}')
})

test('instances count their own rounds, so a call left open in an earlier round stays finished', async ({ page }) => {
  // builder#2 는 2회차로 넘어갔으니 1회차에 결과 없이 남은 호출은 끝난 것이다. 뒤늦게 1회차를 시작한 builder#1 이 그 번호를 되살리지 않는다
  const life = (event, node, iteration, extra = {}) => ({ event, node, iteration, transport: 'headless', ...extra })
  const call = (node, iteration, tool, callId) => ({ event: 'node_output', node, iteration, kind: 'tool', tool, target: `${node}.md`, call_id: callId })
  const evs = [
    { event: 'run_start', structure },
    life('node_start', 'builder#2', 1), call('builder#2', 1, 'Read', '1:toolu_left'), life('node_end', 'builder#2', 1, { status: 'ok' }),
    life('node_start', 'builder#2', 2), call('builder#2', 2, 'Read', '2:toolu_open'),
    life('node_start', 'builder#1', 1), call('builder#1', 1, 'Read', '1:toolu_now'),
  ]
  await mount(page, { events: evs, live: true })
  await expect(calls(page)).toHaveCount(3)
  await expect(page.getByTestId('node-panel')).toContainText('builder#2 · Round 2')
  await expect(calls(page).nth(0)).toHaveAttribute('data-state', 'none')
  await expect(calls(page).nth(1)).toHaveAttribute('data-state', 'running')
  await expect(calls(page).nth(2)).toHaveAttribute('data-state', 'running')
})
