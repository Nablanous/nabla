// 노드 패널의 Agent 탭(D765) - 누른 단계를 누가 맡았고 무엇을 갖췄으며 안에서 어떤 하위 에이전트를 불렀나. 스웜 지도의 옆 칸과 같은 카드(`GET /api/runs/{id}/nodes/{node}/card`)를
// 그린다. 카드의 값은 tests/engine/test_node_card.py 가 잰다 - 여기는 가짜 답으로 그리는 것과 읽는 때만 본다. 서버는 쓰지 않는다.
import { expect, test } from './nablaTest.js'

const agentStep = { id: 'builder', agent_ref: 'claude', model: { id: 'claude-code' }, role: { title: 'Builder' }, role_prompt: 'Make the tests pass.', transport: 'headless' }
const personStep = { id: 'check', kind: 'human', role: { title: 'Check' }, prompt: 'Is this ready?' }
const structure = { meta: { id: 'card-fixture', name: 'Card fixture' }, graph: { nodes: [agentStep, personStep], edges: [{ from: 'builder', to: 'check' }], final_output: 'check' } }
const events = [
  { event: 'run_start', structure },
  { event: 'node_start', node: 'builder', iteration: 1, transport: 'headless' },
  { event: 'node_state', node: 'builder', state: 'done', iteration: 1 },
]
const card = {
  run_id: 'fixture-card', node: 'builder', agent: { id: 'claude', name: 'Claude Code', description: 'Writes and repairs code.' },
  skills: [{ id: 'tdd', title: 'Test first', about: 'Write the failing test before the fix.', source: 'node' }],
  tools: [{ id: 'github', name: 'GitHub' }],
  used: [{ name: 'Bash', category: 'shell', count: 7, failed: 2 }, { name: 'Read', category: 'read', count: 3, failed: 0 }],
  subagents: {
    defined: [{ name: 'code-reviewer', description: 'Reads a change for mistakes.' }], total: 2,
    calls: [
      { id: '1:a', parent: null, name: 'Explore', task: 'Find where the tokens refresh', state: 'ok', seconds: 41, tools: 1,
        steps: [{ title: 'Grep', detail: 'refreshToken', category: 'search', status: 'ok', seconds: 1 }], result: 'src/auth/refresh.ts' },
      { id: '1:b', parent: '1:a', name: 'Reader', task: 'Read the refresh code', state: 'ok', seconds: 12, tools: 0, steps: [], result: '' },
    ],
  },
}

async function mount(page, nodeId) {
  let pulls = 0
  await page.route('**/api/runs/fixture-card/nodes/builder/card', (route) => { pulls += 1; return route.fulfill({ json: card }) })
  await page.goto('/')
  await page.evaluate(async (initial) => {
    const React = (await import('/node_modules/.vite/deps/react.js')).default
    const { createRoot } = (await import('/node_modules/.vite/deps/react-dom_client.js')).default
    const { default: NodePanel } = await import('/src/components/NodePanel.jsx')
    document.getElementById('root').style.display = 'none'
    const host = document.createElement('div')
    host.style.width = '340px'                    // Runs 의 옆 칸은 창의 34%다 - 좁은 창에서도 탭이 한 줄에 선다
    host.dataset.testid = 'panel-host'
    document.body.appendChild(host)
    createRoot(host).render(React.createElement('div', { style: { height: 900 } }, React.createElement(NodePanel, { ...initial, onClose: () => {} })))
  }, { runId: 'fixture-card', structure, roster: [], events, live: false, auditEnabled: true, nodeId })
  return { panel: page.getByTestId('node-panel'), pulls: () => pulls }
}

test('a step tells what its agent has and which subagents it called, and reads it only when asked', async ({ page }) => {
  const { panel, pulls } = await mount(page, 'builder')
  const tabs = panel.getByRole('radio')
  await expect(tabs).toHaveText(['Artifacts', 'Terminal', 'Agent', 'Activity'])
  const tops = await tabs.evaluateAll((all) => all.map((b) => b.getBoundingClientRect()).map((r) => [r.top, r.right]))
  const edge = await panel.evaluate((el) => el.getBoundingClientRect().right)
  expect(new Set(tops.map(([top]) => top)).size).toBe(1)
  expect(Math.max(...tops.map(([, right]) => right))).toBeLessThanOrEqual(edge)
  expect(pulls()).toBe(0)

  await panel.getByRole('radio', { name: 'Agent', exact: true }).click()
  await expect(panel).toContainText('Writes and repairs code.')
  await expect(panel.getByTestId('agent-kit-skill')).toContainText('Test first')
  await expect(panel.getByTestId('agent-kit-server')).toContainText('GitHub')
  await expect(panel.getByTestId('agent-kit-tool').first()).toContainText('2 failed')
  await expect(panel.getByTestId('subagent')).toHaveCount(2)
  // 하위 에이전트가 부른 하위 에이전트는 그 아래에 선다
  await expect(panel.getByTestId('subagent').first().getByTestId('subagent')).toContainText('Reader')
  await panel.getByTestId('subagent').first().getByRole('button').first().click()
  await expect(panel.getByTestId('subagent-step')).toContainText('refreshToken')
  await expect(panel).toContainText('code-reviewer')
  expect(pulls()).toBe(1)                           // 끝난 run 은 한 번만 읽는다
  await page.getByTestId('panel-host').screenshot({ path: test.info().outputPath('node-agent-card.png') })
})

test('a step that is a person has no agent to show', async ({ page }) => {
  const { panel } = await mount(page, 'check')
  await expect(panel.getByRole('radio', { name: 'Terminal', exact: true })).toBeVisible()
  await expect(panel.getByRole('radio', { name: 'Agent', exact: true })).toHaveCount(0)
})
