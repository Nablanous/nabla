// Human Escalation Gate Inbox card & Studio Edge Inspector policy toggle E2E tests.
import { test, expect } from './nablaTest.js'
import { openInbox as openInboxView, quietBotChats } from './frame.js'
import { openAgentTeams } from './agentHub.js'

const RUN = 'run_esc_live'
const ESCALATION_ASK = {
  node: 'verifier',
  ask_id: 'e1f2a3b4c5d6',
  iteration: 3,
  kind: 'escalation',
  edge: 'verifier->fixer',
  role: 'Code Verifier',
  question: 'Failed verification 3 times in a row. Choose how to proceed.',
  handoff: 'Loop: verifier->fixer\nAttempts: 3',
  handoff_chars: 33,
  handoff_truncated: false,
  escalation: {
    edge: 'verifier->fixer',
    checker: 'verifier',
    target: 'fixer',
    attempts: 3,
    consecutive_failures: 3,
    threshold: 3,
    last_verdict: 'fail',
    last_evaluation: 'Worker retry handler still times out when queue depth exceeds 32.',
    unresolved_issues: [
      'test_worker_pool_timeout fails after 5s',
      'Backoff jitter is not capped at max_delay',
    ],
  },
}

const LIVE = {
  run_id: RUN,
  structure_id: 'fix-verify-team',
  structure_name: 'Fix & Verify Team',
  query: 'Fix worker timeout',
  elapsed: 28,
  busy_agents: [],
  agents: ['claude'],
  nodes: {
    fixer: { state: 'done', iteration: 4 },
    verifier: { state: 'waiting', reason: 'awaiting_input', iteration: 4 },
  },
  waiting: ['verifier'],
  permissions: [],
  asks: [ESCALATION_ASK],
  task_id: null,
  chat_session_id: null,
}

async function stubEscalation(page, state) {
  await page.route((url) => url.pathname === '/api/runs/active', (route) => route.fulfill({ json: { runs: state.runs } }))
  await page.route((url) => url.pathname === '/api/approvals', (route) => route.fulfill({ json: [] }))
  await page.route((url) => url.pathname === '/api/inbox/reports' && url.searchParams.get('state') === 'unread',
    (route) => route.fulfill({ json: { reports: [], total: 0 } }))
  await page.route((url) => url.pathname === '/api/tasks' && url.searchParams.get('status') === 'requested',
    (route) => route.fulfill({ json: { tasks: [], total: 0, run_requests: 0 } }))
  await page.route((url) => url.pathname === '/api/terminals', (route) => route.fulfill({ json: { terminals: [] } }))
}

async function openInbox(page) {
  await page.goto('/')
  await openInboxView(page)
}

test.beforeEach(async ({ page }) => { await quietBotChats(page) })

test('escalation card renders evaluation, attempt count, remaining issues, borderless buttons, and handles Resume', async ({ page }) => {
  const state = { runs: [LIVE] }
  await stubEscalation(page, state)
  const sent = []
  await page.route(new RegExp(`/api/runs/${RUN}/nodes/verifier/(approve|reject)$`), async (route) => {
    sent.push({ kind: route.request().url().split('/').at(-1), body: route.request().postDataJSON() })
    await route.fulfill({ json: { ok: true, node: 'verifier', approved: true, action: 'resume' } })
  })
  await openInbox(page)
  const card = page.getByTestId('inbox-agents-waiting').getByTestId('agent-waiting-card')
  await expect(card).toHaveCount(1)
  await expect(card).toHaveAttribute('data-kind', 'escalation')
  await expect(card).toContainText('Code Verifier')
  await expect(card).toContainText('Fix & Verify Team')
  await expect(card.locator('.chip')).toHaveCount(0)
  await expect(card.getByTestId('escalation-summary')).toHaveText('Failed 3 times in a row')
  await expect(card.getByTestId('escalation-evaluation')).toContainText('Last check · fail')
  await expect(card.getByTestId('escalation-evaluation')).toContainText('Worker retry handler still times out')
  await expect(card.getByTestId('escalation-issues').locator('li')).toHaveCount(2)
  await expect(card.getByTestId('escalation-issues')).toContainText('test_worker_pool_timeout fails after 5s')

  await card.getByTestId('escalation-resume').click()
  await expect(card.getByTestId('agent-waiting-sent')).toHaveText('Resumed. The run continues.')
  expect(sent).toEqual([{ kind: 'approve', body: { text: '', ask_id: ESCALATION_ASK.ask_id, action: 'resume' } }])

  state.runs = []
  await expect(page.getByTestId('inbox-agents-waiting')).toHaveCount(0, { timeout: 10000 })
})

test('escalation card Change direction sends redirect guidance', async ({ page }) => {
  const state = { runs: [LIVE] }
  await stubEscalation(page, state)
  const sent = []
  await page.route(new RegExp(`/api/runs/${RUN}/nodes/verifier/(approve|reject)$`), async (route) => {
    sent.push({ kind: route.request().url().split('/').at(-1), body: route.request().postDataJSON() })
    await route.fulfill({ json: { ok: true, node: 'verifier', approved: true, action: 'redirect' } })
  })
  await openInbox(page)
  const card = page.getByTestId('inbox-agents-waiting').getByTestId('agent-waiting-card')
  await card.getByTestId('escalation-redirect').click()
  const sendBtn = card.getByTestId('escalation-send-direction')
  await expect(sendBtn).toBeDisabled()
  await card.getByTestId('escalation-direction-input').fill('Cap retry jitter at 2s and fail fast above 32 queued items')
  await expect(sendBtn).toBeEnabled()
  await sendBtn.click()
  await expect(card.getByTestId('agent-waiting-sent')).toHaveText('Direction sent. The run continues.')
  expect(sent).toEqual([{
    kind: 'approve',
    body: {
      text: 'Cap retry jitter at 2s and fail fast above 32 queued items',
      ask_id: ESCALATION_ASK.ask_id,
      action: 'redirect',
    },
  }])
})

test('escalation card Stop sends stop action to reject endpoint', async ({ page }) => {
  const state = { runs: [LIVE] }
  await stubEscalation(page, state)
  const sent = []
  await page.route(new RegExp(`/api/runs/${RUN}/nodes/verifier/(approve|reject)$`), async (route) => {
    sent.push({ kind: route.request().url().split('/').at(-1), body: route.request().postDataJSON() })
    await route.fulfill({ json: { ok: true, node: 'verifier', approved: false, action: 'stop' } })
  })
  await openInbox(page)
  const card = page.getByTestId('inbox-agents-waiting').getByTestId('agent-waiting-card')
  await card.getByTestId('escalation-stop').click()
  await expect(card.getByTestId('agent-waiting-sent')).toHaveText('Stopped. The run is closing.')
  expect(sent).toEqual([{ kind: 'reject', body: { text: '', ask_id: ESCALATION_ASK.ask_id, action: 'stop' } }])
})

test('Studio loop edge inspector toggles escalation policy and failure threshold', async ({ page }) => {
  const team = {
    meta: { id: 'esc-studio-team', name: 'Escalation Studio Team', version: 1, status: 'draft' },
    graph: {
      nodes: [
        { id: 'fixer', role: { title: 'Fixer' }, model: { id: 'claude-code' }, role_prompt: 'Fix issues', position: { x: 100, y: 120 } },
        {
          id: 'verifier', role: { title: 'Verifier' }, model: { id: 'claude-code' }, role_prompt: 'Verify issues',
          output_contract: 'structured_json', output_schema: { verdict: 'pass|fail', feedback: 'str' },
          position: { x: 420, y: 120 },
        },
      ],
      edges: [
        { from: 'fixer', to: 'verifier', transfer: { mode: 'relay' } },
        { from: 'verifier', to: 'fixer', condition: "output.verdict != 'pass'", transfer: { mode: 'relay' } },
      ],
      parallel_groups: [],
      final_output: 'fixer',
    },
    policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
  }
  await page.route('**/api/structures', (route) => (route.request().method() === 'GET' ? route.fulfill({ json: [team] }) : route.continue()))
  await page.route('**/api/structures/esc-studio-team', (route) => route.fulfill({ json: team }))
  await page.goto('/')
  await openAgentTeams(page)
  const row = page.locator('[data-testid="team-row"][data-team-id="esc-studio-team"] [data-list-row-trigger]')
  await expect(row).toBeVisible({ timeout: 15000 })
  await row.click({ button: 'right' })
  await page.getByTestId('context-menu').getByRole('menuitem', { name: 'Customize workflow in Studio', exact: true }).click()
  await expect(page.getByTestId('rf__edge-e1')).toBeAttached({ timeout: 15000 })
  await page.getByTestId('rf__edge-e1').dispatchEvent('click')
  const toggle = page.getByRole('switch', { name: 'Ask in Inbox after repeated failures' })
  await expect(toggle).toBeVisible()
  await expect(toggle).toHaveAttribute('aria-checked', 'false')
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-checked', 'true')
  const threshold = page.getByRole('spinbutton', { name: 'Failures before asking' })
  await expect(threshold).toHaveValue('3')
  await threshold.fill('5')
  await expect(threshold).toHaveValue('5')
})
