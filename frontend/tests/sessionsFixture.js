// 실행의 대화 보기(D790) 스펙이 쓰는 팀 실행 하나 - 조사 → 만들기 → 검토(되돌린다) → 사람의 승인. 스펙 파일이 아니다(testMatch 는 *.spec.js 만 본다).
// 사건은 러너가 내는 꼴 그대로이고(docs/contracts/progress-pieces.md), 시각은 지금에서 거꾸로 센다 - 도는 단계의 경과 시간이 말이 되게. 실모델은 부르지 않는다.
import { HUB_ROSTER, HUB_STATUSES, specialized, PICTURES, stubPictures } from './agentHubFixtures.js'
import { stubAgentsTab } from './agentsTab.js'
import { listRuns, runRow, serveRuns } from './runsFixture.js'

export const RUN = 'sessions-fixture'
export const QUERY = 'Add a search box to the billing page. It should filter invoices by customer name and number while I type.'
const BUILDER = specialized('page-builder', 'Page builder', 'codex')
export const ROSTER = [...HUB_ROSTER, BUILDER]

const step = (id, title, agent, over = {}) => ({ id, kind: 'agent', agent_ref: agent, role: { title }, role_prompt: `Act as ${title}`, ...over })
export const TEAM = {
  meta: { id: 'feature-crew', name: 'Feature crew' }, policy: { max_parallel: 2 },
  graph: {
    nodes: [step('research', 'Research', 'market-researcher'), step('build', 'Build', 'page-builder'), step('review', 'Review', 'code-reviewer'), { id: 'ship', kind: 'human', role: { title: 'Approve the release' } }],
    edges: [{ from: 'research', to: 'build' }, { from: 'build', to: 'review' }, { from: 'review', to: 'build', condition: "output.verdict != 'pass'", max_iterations: 2 }, { from: 'review', to: 'ship' }],
    parallel_groups: [], final_output: 'review',
  },
}

const FOUND = `The invoice list lives in \`src/billing/InvoiceList.tsx\` and already receives every invoice, so the filter can run in the browser.

**What to build**

1. A search box above the table, with the placeholder "Search invoices".
2. Match the customer name and the invoice number, ignoring case and spaces.
3. Keep the text in the address bar, so a filtered list can be shared.

\`useDebounced\` in \`src/lib\` already waits 150 ms. The table on the orders page does the same thing and reads well.`
const BUILT = `The billing page now has a search box that filters while you type.

- \`InvoiceList.tsx\` filters by customer name and invoice number.
- \`useInvoiceSearch.ts\` keeps the text in the address bar.
- 6 new tests cover empty results, spaces and mixed case.`
const TASK = 'Find every place that lists invoices or orders in src. For each one, name the component, the file and how it filters today. Answer in at most ten lines and give file paths.'
const EXPLORED = `Three places list money documents:

- \`src/billing/InvoiceList.tsx\`: no filter
- \`src/orders/OrderTable.tsx\`: filters by text with \`useDebounced\`
- \`src/reports/PayoutList.tsx\`: filters by month only`

/** `ago` 초 전에 시작한 실행의 사건 만들기 - 시계 하나를 앞으로 민다 */
export function story(ago, { run = RUN, structure = TEAM } = {}) {
  const start = Date.now() - ago * 1000
  const events = [{ event: 'run_start', run_id: run, structure, ts: new Date(start).toISOString() }]
  let at = 0
  const put = (ev) => events.push({ ts: new Date(start + at * 1000).toISOString(), ...ev })
  const tell = {
    events,
    wait: (s) => { at += s; return tell },
    begin: (node, iteration = 1, more = {}) => { put({ event: 'node_start', node, iteration, transport: 'headless', ...more }); put({ event: 'node_state', node, state: 'running', iteration }); return tell },
    say: (node, text, more = {}) => { put({ event: 'node_output', node, iteration: 1, kind: 'say', text, ...more }); return tell },
    think: (node, text, more = {}) => { put({ event: 'node_output', node, iteration: 1, kind: 'think', text, ...more }); return tell },
    /** 도구 한 번 - `took` 이 null 이면 아직 도는 호출이다 */
    tool: (node, id, tool, target, took = 1, more = {}) => {
      const { result = {}, kind = 'tool', parent_id, iteration = 1, ...rest } = more
      const own = { node, iteration, ...(parent_id && { parent_id }) }
      put({ event: 'node_output', ...own, kind, tool, target, call_id: id, ...rest })
      if (took != null) { at += took; put({ event: 'node_output', ...own, kind: 'result', call_id: id, ok: true, text: '', lines: 0, ...result }) }
      return tell
    },
    end: (node, output, { iteration = 1, status = 'ok', error = null, state = status === 'ok' ? 'done' : 'failed' } = {}) => {
      put({ event: 'node_end', node, iteration, status, error, output_preview: output }); put({ event: 'node_state', node, state, iteration, ...(error && { reason: error }) }); return tell
    },
    put: (ev) => { put(ev); return tell },
  }
  return tell
}

const research = (s) => s.wait(1).begin('research')
  .wait(2).think('research', 'The request names the billing page, so I start with the code that draws it and look for a filter the app already has.')
  .wait(2).say('research', "I'll look at how the billing page lists invoices today.\n\n")
  .wait(1).tool('research', 'r1', 'Grep', 'InvoiceList', 1, { result: { text: 'src/billing/InvoiceList.tsx\nsrc/billing/Page.tsx', lines: 2 } })
  .tool('research', 'r2', 'Read', 'src/billing/InvoiceList.tsx', 1, { result: { text: 'export function InvoiceList({ invoices }) {', lines: 88 } })
  .tool('research', 'r3', 'Read', 'src/billing/Page.tsx', 1)
  .put({ event: 'node_output', node: 'research', iteration: 1, kind: 'tool', tool: 'Task', target: '', agent: 'Explore', desc: 'Find other lists with a filter', task: TASK, call_id: 'a1' })
  .wait(1).tool('research', 'a1-1', 'Grep', 'useDebounced', 1, { parent_id: 'a1' })
  .tool('research', 'a1-2', 'Read', 'src/orders/OrderTable.tsx', 1, { parent_id: 'a1' }).tool('research', 'a1-3', 'Read', 'src/reports/PayoutList.tsx', 1, { parent_id: 'a1' })
  .say('research', EXPLORED, { parent_id: 'a1' })
  .put({ event: 'node_output', node: 'research', iteration: 1, kind: 'result', call_id: 'a1', ok: true, text: EXPLORED, lines: 5 })
  .wait(2).tool('research', 'r4', 'WebSearch', 'accessible search input patterns', 4)
  .tool('research', 'r5', 'WebFetch', 'https://www.w3.org/WAI/ARIA/apg/patterns/', 3)
  .wait(6).say('research', FOUND).wait(1).end('research', FOUND)

const building = (s) => s.wait(1).begin('build', 1, { model: 'codex' })
  .wait(3).say('build', 'The orders page already does this, so I reuse its hook and add a small one for the address bar.\n\n')
  .wait(1).tool('build', 'b1', 'Read', 'src/orders/OrderTable.tsx', 1).tool('build', 'b2', 'Read', 'src/lib/useDebounced.ts', 1).tool('build', 'b3', 'Grep', 'InvoiceList', 1)
  .tool('build', 'b4', 'update_plan', '', 1, { result: { text: '✔ Read the list\n✔ Write the hook\n□ Filter the table\n□ Add tests', lines: 4 } })
  .tool('build', 'b5', 'Write', 'src/billing/useInvoiceSearch.ts', 2, { kind: 'write', added: 34, removed: 0 })
  .tool('build', 'b6', 'Edit', 'src/billing/InvoiceList.tsx', 2, { kind: 'write', added: 21, removed: 6 })
  .tool('build', 'b7', 'Bash', 'npx vitest run src/billing', 12, { desc: 'Run the billing tests', result: { ok: false, exit_code: 1, text: 'FAIL src/billing/InvoiceList.test.tsx\n  × ignores spaces in the invoice number\n    expected 1 row, got 0', lines: 24 } })
  .tool('build', 'b8', 'Edit', 'src/billing/useInvoiceSearch.ts', 2, { kind: 'write', added: 3, removed: 1 })

const REJECTED = { verdict: 'changes', summary: 'Typing is fast, but the filter is lost when a page is reloaded.', issues: ['The address bar is written, but never read on load.', 'The empty state has no text.'] }
const PASSED = { verdict: 'pass', summary: 'The filter survives a reload and the empty state reads well.', issues: [] }

/** 만드는 중 - 조사는 끝났고, 만드는 에이전트가 하위 에이전트 둘을 띄운 채 시험을 돌린다 */
export const working = () => {
  const s = building(research(story(96)))
  s.put({ event: 'node_output', node: 'build', iteration: 1, kind: 'tool', tool: 'Task', target: '', agent: 'test-writer', desc: 'Write tests for the filter', task: 'Write tests for useInvoiceSearch: empty text, spaces, mixed case, an invoice number.', call_id: 't1' })
    .put({ event: 'node_output', node: 'build', iteration: 1, kind: 'tool', tool: 'Task', target: '', agent: 'Explore', desc: 'Check the empty state on other pages', task: 'How do other lists say that nothing matched?', call_id: 't2' })
    .wait(2).tool('build', 't1-1', 'Read', 'src/billing/useInvoiceSearch.ts', 1, { parent_id: 't1' })
    .tool('build', 't2-1', 'Grep', 'No results', 1, { parent_id: 't2' }).tool('build', 't2-2', 'Read', 'src/orders/OrderTable.tsx', 1, { parent_id: 't2' })
    .put({ event: 'node_output', node: 'build', iteration: 1, kind: 'result', call_id: 't2', ok: true, text: 'Every list says "No results" and offers to clear the search.', lines: 1 })
    .tool('build', 't1-2', 'Write', 'src/billing/useInvoiceSearch.test.ts', null, { kind: 'write', added: 58, removed: 0, parent_id: 't1' })
    .wait(1).tool('build', 'b9', 'Bash', 'npx vitest run src/billing --reporter=dot', null, { desc: 'Run the billing tests again' })
  return s.events
}

const built = (s) => building(s).tool('build', 'b9', 'Bash', 'npx vitest run src/billing', 9, { desc: 'Run the billing tests again', result: { text: 'Test Files  2 passed (2)\n     Tests  14 passed (14)', lines: 2, exit_code: 0 } })
  .wait(4).say('build', BUILT).wait(1).end('build', BUILT)
const reviewed = (s) => built(s).wait(1).begin('review', 1)
  .wait(2).tool('review', 'v1', 'Bash', 'git diff --stat', 1, { desc: 'See what changed' }).tool('review', 'v2', 'Read', 'src/billing/useInvoiceSearch.ts', 1).tool('review', 'v3', 'mcp__playwright__browser_snapshot', 'billing page', 3)
  .wait(5).say('review', JSON.stringify(REJECTED)).end('review', JSON.stringify(REJECTED))
  .wait(1).begin('build', 2, { model: 'codex' }).wait(2)
  .tool('build', 'c1', 'Edit', 'src/billing/useInvoiceSearch.ts', 2, { kind: 'write', added: 9, removed: 2, iteration: 2 })
  .tool('build', 'c2', 'Bash', 'npx vitest run src/billing', 8, { desc: 'Run the billing tests', iteration: 2 })
  .wait(2).say('build', 'The text is read from the address bar on load, and an empty list now says "No results".', { iteration: 2 })
  .end('build', 'The text is read from the address bar on load, and an empty list now says "No results".', { iteration: 2 })
  .wait(1).begin('review', 2).wait(3).tool('review', 'w1', 'mcp__playwright__browser_snapshot', 'billing page', 2, { iteration: 2 })
  .wait(4).say('review', JSON.stringify(PASSED), { iteration: 2 }).end('review', JSON.stringify(PASSED), { iteration: 2 })

/** 검토가 끝나고 사람의 승인을 기다리는 중 */
export const waiting = () => reviewed(research(story(148))).wait(1)
  .put({ event: 'node_start', node: 'ship', iteration: 1 }).put({ event: 'approval_required', node: 'ship', iteration: 1, prompt: 'The billing search is ready. Put it live?' })
  .put({ event: 'node_state', node: 'ship', state: 'waiting', iteration: 1 }).events
/** 다 끝난 실행 */
export const finished = () => reviewed(research(story(900))).wait(1).put({ event: 'node_start', node: 'ship', iteration: 1 }).wait(20).end('ship', 'approved: Looks good on my phone too').put({ event: 'run_end', status: 'completed' }).events
/** 만드는 단계에서 멈춘 실행 */
export const broken = () => building(research(story(900))).wait(5).end('build', '', { status: 'failed', error: 'The agent stopped before it answered' }).put({ event: 'run_end', status: 'failed' }).events

const execution = (node, iteration, more) => ({ node, iteration, status: 'ok', output_raw: '', output_parsed: null, prompt_composed: '', seconds: null, ...more })
export const RECORDS = [
  execution('research', 1, { output_raw: FOUND, seconds: 28.2, prompt_composed: `# Role\nAct as Research\n\n# Task\n${QUERY}` }), execution('build', 1, { output_raw: BUILT, seconds: 41 }),
  execution('review', 1, { output_raw: JSON.stringify(REJECTED), output_parsed: REJECTED, seconds: 12 }),
  execution('build', 2, { output_raw: 'The text is read from the address bar on load, and an empty list now says "No results".', seconds: 14 }),
  execution('review', 2, { output_raw: JSON.stringify(PASSED), output_parsed: PASSED, seconds: 9 }), execution('ship', 1, { output_raw: 'approved: Looks good on my phone too', output_parsed: { decision: 'approved', comment: 'Looks good on my phone too' } }),
]

/** 이 실행 하나를 든 서버를 흉내 낸다. 돌려주는 `run` 을 시험이 고치면 다음 읽기에 보인다 */
export async function serveSessions(page, { events = working(), done = false, detail = {}, theme = null } = {}) {
  await stubAgentsTab(page, { roster: ROSTER, statuses: { ...HUB_STATUSES, 'page-builder': HUB_STATUSES['code-reviewer'] }, theme })
  await stubPictures(page, { ...PICTURES, 'page-builder': { icon: 'code', color: 'gray' } })
  const run = { done, events, detail: { run_id: RUN, status: done ? 'completed' : 'running', query: QUERY, structure: TEAM, final_output: '', node_executions: [], totals: {}, ...detail } }
  await serveRuns(page, { [RUN]: run })
  await listRuns(page, done ? [runRow(RUN, { query: QUERY, structure_name: 'Feature crew', status: run.detail.status })] : [])
  await page.route('**/api/runs/active', (route) => route.fulfill({ json: { runs: done ? [] : [{ run_id: RUN, structure_name: 'Feature crew', query: QUERY, elapsed: 96 }] } }))
  return run
}
