// 스웜 화면 스펙(swarm.spec.js)의 장부 하나와 그것을 답하는 가짜 서버 - 스펙 파일이 아니다(testMatch 는 *.spec.js 만 본다).
// 문서의 모양은 `backend/swarm_view.public`, 카드는 `backend/node_card.card` 의 것이다(tests/engine/test_swarm_view.py · test_node_card.py 가 잰다). 실모델은 부르지 않는다.
import { listRuns, runRow, serveRuns } from './runsFixture.js'
import { story } from './sessionsFixture.js'

export const RUN = 'swarm-fixture'
export const QUERY = 'Audit the billing service'
export const NODE = 'coordinator'
const now = () => Date.now() / 1000

/** 조각을 한 번 맡긴 것 — 끝난 것은 12초 걸렸다. */
export const attempt = (n, worker, item, state, over = {}) => ({ n, kind: 'work', worker, instance: `${worker}#${item}`, lane: worker === 'reviewer' ? 'claude' : worker, started_at: now() - 90 + n * 13,
  iteration: 1, state, reason: null, ended_at: state === 'running' ? null : now() - 78 + n * 13, seconds: state === 'running' ? null : 12, ...over })
export const piece = (id, order, title, state, attempts = [], over = {}) => ({ id, order, round: 1, origin: 'plan', worker: null, needs: [], weight: 2, kind: null, state, reason: null, attempts,
  tries: attempts.filter((a) => a.kind === 'work').length, done_by: null, checked: null, merged: null, commit: null, chars: 0, started_at: null, ended_at: null, reused: false,
  title, task: `${title}.\n\nName the file and the line.`, task_chars: 40, preview: '', files: [], file_count: 0, ...over })

const lane = (id, label, remaining) => ({ id, label, plan: 'pro', remaining, metered: false, windows: [{ label: '5-hour', used_percent: 100 - remaining, resets_at: null }, { label: 'Weekly', used_percent: 20, resets_at: null }],
  width: 4, most: 64, most_chosen: false, active: 1, done: 1, failed: 0, limited: 0, state: 'open', reopens_at: null, reason: null, resets_at: null, aside: false })
const seat = (id, agent, name, over = {}) => ({ id, key: id, title: name, scope: null, lane: agent, agent, agent_name: name, specialist: false, model: '', effort: null, transport: 'headless', permission: 'edits',
  writes: true, skills: [], tools: [], closed: null, reopens_at: null, active: 0, given: 1, done: 0, failed: 0, ...over })

export function countsOf(items) {
  const out = { waiting: 0, ready: 0, running: 0, done: 0, failed: 0, blocked: 0, cancelled: 0, total: items.length }
  for (const i of items) out[i.state] += 1
  return out
}

/** 도는 스웜 하나 — 끝난 것(한 번 되돌려졌다) · 도는 것 · 실패한 것 · 줄 선 것 · 기다리는 것이 하나씩이고, 상한을 넘은 둘은 받지 않았다. */
export function workingSwarm(over = {}) {
  const items = [
    piece('routes', 1, 'Check the sign-in routes', 'done', [
      attempt(1, 'reviewer', 'routes', 'failed', { reason: 'did not pass the check', submodel: 'claude-sonnet-5-6', effort: 'low' }),
      attempt(2, 'codex', 'routes', 'ok', { kind: 'check', instance: 'codex#routes#check', reason: 'no line numbers' }),
      attempt(3, 'reviewer', 'routes', 'ok', { submodel: 'claude-opus-5-5', effort: 'max' }),
    ], { done_by: 'reviewer#routes', checked: 'pass', worker: 'reviewer', chars: 60, files: ['src/auth/session.py'], file_count: 1 }),
    piece('totals', 2, 'Recount the invoice totals', 'running', [attempt(1, 'codex', 'totals', 'running')]),
    piece('retries', 3, 'Find retries without a limit', 'failed', [
      attempt(1, 'claude', 'retries', 'failed', { reason: 'The tests never passed: 3 failed' }),
      attempt(2, 'codex', 'retries', 'failed', { reason: 'The tests never passed: 3 failed' }),
    ], { reason: 'The tests never passed: 3 failed' }),
    piece('exports', 4, 'Check the CSV exports', 'ready'),
    piece('ranking', 5, 'Rank the findings', 'waiting', [], { needs: ['routes', 'totals'] }),
  ]
  return {
    node: NODE, iteration: 1, title: 'Swarm', phase: 'working', paused: false, finishing: false, round: 1, started_at: now() - 90, ended_at: null, error: null, resumed_from: null,
    spec: { workers: ['codex', 'claude', 'reviewer'], specialists: ['reviewer'], items: 0, max_workers: 8, max_items: 5, rounds: 2, attempts: 2, check: 'peer', merge: 'synthesize', hedge: true },
    limits: { max_workers: 8, active: 1, held_by: null, lane: null, account: null, account_most: null, computer: null, line: '1 running' },
    plan: { approach: 'One piece per risk area.', shared: '', merge: 'Worst finding first.' },
    counts: countsOf(items), usage: { calls: 6, tokens: 20400, cost_usd: null },
    desk: { agent: 'codex', agent_name: 'Codex', model: '', lane: 'codex', effort: null, skills: [], tools: [], closed: null },
    lanes: [lane('codex', 'Codex', 88), lane('claude', 'Claude', 64)],
    seats: [seat('codex', 'codex', 'Codex', { active: 1 }), seat('claude', 'claude', 'Claude Code'), seat('reviewer', 'claude', 'Security Reviewer', { specialist: true, scope: 'Finds unsafe sign-in code.', done: 1, model: 'claude-code:claude-sonnet-5-6', effort: 'low', why: ['Good enough for this work'] })],
    overflow: [{ title: 'Check the refund mails', reason: 'over the limit of 5 pieces' }, { title: 'Check the tax table', reason: 'over the limit of 5 pieces' }],
    notes: [], proposals: [], items, code: null, live: true,
    calls: [{ kind: 'plan', instance: `${NODE}#plan`, round: 1, state: 'ok', reason: null, started_at: now() - 95, ended_at: now() - 90, agent: 'codex', model: '', lane: 'codex', iteration: 1 }],
    ...over,
  }
}

/** 조각 하나를 나눈 도는 스웜(D852) — `book` 의 부분 하나는 끝났고 하나는 도는 중이다. */
export function splitSwarm(over = {}) {
  const items = [
    piece('book', 1, 'Translate the handbook', 'waiting', [attempt(1, 'codex', 'book', 'ok', { kind: 'split' })], { found: 'Both chapters use the same **terms**.' }),
    piece('notes', 2, 'Write the release notes', 'ready'),
    piece('book-1', 3, 'Chapter one', 'done', [attempt(2, 'claude', 'book-1', 'ok')], { parent: 'book', origin: 'split', done_by: 'claude#book-1' }),
    piece('book-2', 4, 'Chapter two', 'running', [attempt(3, 'codex', 'book-2', 'running')], { parent: 'book', origin: 'split' }),
  ]
  return workingSwarm({ items, overflow: [], ...over })
}

/** 조각이 수백인 도는 스웜(D851) — 앞의 `done` 은 끝났고(서른에 하나는 실패) 그다음 `running` 은 도는 중, 나머지는 줄을 섰다. */
export function crowdedSwarm(total, done, running, over = {}) {
  const items = Array.from({ length: total }, (_, i) => {
    const [id, who, failed] = [`piece-${i + 1}`, ['codex', 'claude', 'reviewer'][i % 3], i < done && i % 30 === 7]
    const state = failed ? 'failed' : i < done ? 'done' : i < done + running ? 'running' : 'ready'
    const reason = failed ? 'The tests never passed' : null
    const at = now() - total * 2 + i
    const tries = state === 'ready' ? [] : [attempt(1, who, id, state === 'done' ? 'ok' : state, { started_at: at, ended_at: state === 'running' ? null : at + 12, reason })]
    return piece(id, i + 1, `Check module ${i + 1}`, state, tries, { done_by: state === 'done' ? `${who}#${id}` : null, reason })
  })
  return workingSwarm({ items, overflow: [], ...over })
}

const LABELS = { 'codex:gpt-6.3-astra': 'GPT-6.3 Astra', 'codex:gpt-5.6-sol': 'GPT-5.6 Sol', 'claude-code:claude-opus-5-5': 'Claude Opus 5.5', 'claude-code:claude-sonnet-5-6': 'Claude Sonnet 5.6' }
/** 모델의 이름을 시험이 정한다 — 서버의 카탈로그는 이 PC 의 CLI 가 알려 준 이름을 섞는다. */
export async function nameModels(page) {
  await page.route((url) => url.pathname === '/api/registry/models', async (route) => {
    const res = await route.fetch()
    const body = await res.json()
    for (const row of Array.isArray(body) ? body : body.models || []) {
      const mine = Object.entries(LABELS).filter(([k]) => k.startsWith(`${row.id}:`)).map(([k, v]) => [k.slice(row.id.length + 1), v])
      if (mine.length) row.submodel_labels = { ...row.submodel_labels, ...Object.fromEntries(mine) }
    }
    return route.fulfill({ response: res, json: body })
  })
}
const joiner = (id, name, model, remaining, over = {}) => ({ id, name, description: '', specialist: false, harness: null, harness_name: name, model, account: id, account_label: name, plan: 'pro', remaining, windows: [],
  metered: false, usable: true, why: null, ask: null, held: null, default: true, coordinator: true, skills: [], tools: [], ...over })
/** 요금제인지 모르는 에이전트의 줄(D863) - 사람의 답(`billing`)을 들은 뒤의 것까지 */
export const unbilled = (id, name, billing = null) => (billing === 'subscription' ? joiner(id, name, '', 90)
  : joiner(id, name, '', 90, { metered: true, usable: false, default: false, coordinator: false,
    ...(billing ? { why: 'It is pay-per-use, and Nabla cannot cap what it spends' } : { why: 'Nabla does not know how it is billed', ask: id }) }))
const pick = (agent, model, effort, why, good_enough = true) => ({ agent, model, effort, good_enough, why })
/** 새 스웜 창이 읽는 둘 — 누가 낄 수 있나(`GET /api/swarm/workers`)와 그 일이면 누가 무엇으로 도나(`POST /api/swarm/suggest`). 과제에 `proof` 가 들면 Claude 가 이끈다. `asked` 는 화면이 물은 것들이다. `more` 는 줄을 더한다(읽을 때마다 부른다) */
export async function serveSuggestions(page, more = () => []) {
  const asked = []
  await nameModels(page)
  await page.route('**/api/swarm/workers', (route) => route.fulfill({ json: { workers: [joiner('codex', 'Codex', 'codex:gpt-5.6-sol', 80), joiner('claude', 'Claude Code', 'claude-code:claude-sonnet-5-6', 60), ...more()],
    coordinator: 'codex', defaults: { max_workers: null, max_items: null, rounds: 2, attempts: 2, depth: 3, check: 'none', hedge: true },
    limits: { max_workers: [1, 1000], max_items: [1, 10000], rounds: [1, 5], attempts: [1, 5], depth: [0, 5] }, checks: ['none', 'peer'], merges: ['synthesize', 'collect'], models: ['fit', 'own'] } }))
  await page.route('**/api/swarm/suggest', (route) => {
    const body = route.request().postDataJSON()
    asked.push(body)
    const proof = body.task.includes('proof')
    const coordinator = body.coordinator || (proof && body.agents.includes('claude') ? 'claude' : 'codex')
    const workers = [pick('codex', 'gpt-6.3-astra', proof ? 'low' : 'medium', ['Good enough for this work', 'Costs less than the strongest'], !proof), pick('claude', 'claude-opus-5-5', 'xhigh', ['The strongest here'])]
    const models = { fields: ['general'], trust: 'strong', as_of: '2026-12-21', workers: workers.filter((w) => body.agents.includes(w.agent)),
      coordinator: coordinator === 'claude' ? pick('claude', 'claude-opus-5-5', 'max', ['The strongest planner']) : pick('codex', 'gpt-6.3-astra', 'max', ['Plans well']), stronger_if_connected: null }
    const programs = proof ? ['SymPy', 'Z3'] : []
    const missing = proof ? [{ name: 'Lean 4', does: 'Checks a proof line by line', cost: 'Free', get: 'winget install LeanProver.elan', link: 'https://lean-lang.org/install/' }] : []
    return route.fulfill({ json: { agents: body.agents, specialists: [], coordinator, models: body.models === 'own' ? null : models, programs, missing, warnings: [] } })
  })
  return asked
}

const call = (id, name, over = {}) => ({ id, parent: null, name, task: '', state: 'ok', started_at: null, seconds: 8, tools: 0, steps: [], result: '', ...over })
/** 노드 카드 — 스킬 하나 · 도구 서버 하나 · 쓴 도구 둘 · 하위 에이전트 둘(하나가 다른 하나를 불렀다). */
export const cardOf = (node, agent = 'codex') => ({
  run_id: RUN, node, title: node, kind: 'agent', live: true, state: { state: 'running' }, agent: { id: agent, name: agent, transport: 'headless', description: 'Reads code and reports.' }, account: null,
  skills: [{ id: 'billing-rules', title: 'Billing rules', about: 'How invoices are rounded.' }], tools: [{ id: 'github', name: 'GitHub' }],
  used: [{ name: 'Read', category: 'read', count: 4, failed: 0 }, { name: 'Bash', category: 'shell', count: 2, failed: 1 }],
  subagents: { defined: [], counts: null, total: 2, calls: [
    call('s1', 'Explore', { task: 'Map the billing folder', tools: 1, steps: [{ title: 'Read', detail: 'invoice.py', category: 'read', status: 'ok', seconds: 1 }] }),
    call('s2', 'Checker', { parent: 's1', task: 'Recount one invoice', state: 'running', seconds: null, started_at: new Date().toISOString() }),
  ] },
  session: { mode: 'busy', reason: 'This agent is still working' }, executions: [], instances: [], swarm: null,
})

// backend/swarm.py 가 펴는 모양 - 코디네이터 하나와 엣지 없는 일꾼들이다
const structureOf = (doc) => ({ meta: { id: 'swarm_adhoc', name: 'Swarm' }, graph: { nodes: [{ id: NODE, agent_ref: 'codex', role: { title: 'Orchestrator' }, swarm: { workers: doc.spec.workers } },
  ...doc.seats.map((s) => ({ id: s.id, agent_ref: s.agent, role: { title: s.title }, is_template: true }))], edges: [], final_output: NODE }, policy: {} })

/** 그 스웜의 세션들이 남긴 사건(workingSwarm 의 장부와 짝) - 일을 나눈 호출, 되돌려받아 이어서 한 조각과 그것을 확인한 호출, 하위 에이전트를 띄운 채 도는 조각 */
export const sessionEvents = (doc = workingSwarm()) => story(95, { run: RUN, structure: structureOf(doc) })
  .put({ event: 'node_start', node: NODE, iteration: 1, model: 'swarm', agent_id: 'codex', transport: 'swarm' }).put({ event: 'swarm', node: NODE })
  .begin('coordinator#plan').wait(1).tool('coordinator#plan', 'p1', 'Glob', 'src/**/*.py', 1).tool('coordinator#plan', 'p2', 'Read', 'README.md', 1).wait(2).end('coordinator#plan', '{"approach": "One piece per risk area."}')
  .begin('reviewer#routes').wait(2).tool('reviewer#routes', 'r1', 'Read', 'src/auth/session.py', 1).tool('reviewer#routes', 'r2', 'Grep', 'set_cookie', 1).wait(6).end('reviewer#routes', 'The session cookie is set without `Secure`.')
  .begin('codex#routes#check').wait(8).end('codex#routes#check', '{"pass": false, "missing": "no line numbers"}')
  .begin('reviewer#routes', 2).wait(2).tool('reviewer#routes', 'r3', 'Read', 'src/auth/session.py', 1, { iteration: 2 }).wait(7).end('reviewer#routes', 'One finding in **session.py**: line 48 sets the cookie without `Secure`.', { iteration: 2 })
  .begin('codex#totals').wait(2).say('codex#totals', 'I recount one month by hand first, then every invoice.\n\n').tool('codex#totals', 't1', 'Read', 'src/billing/invoice.py', 1)
  .put({ event: 'node_output', node: 'codex#totals', iteration: 1, kind: 'tool', tool: 'Task', target: '', agent: 'Explore', desc: 'Find every place that rounds', task: 'Find every call that rounds an amount.', call_id: 's1' })
  .wait(1).tool('codex#totals', 's1-1', 'Grep', 'round(', null, { parent_id: 's1' })
  .wait(1).tool('codex#totals', 't2', 'Bash', 'python scripts/recount.py --month 2026-11', null, { desc: 'Recount November' }).events

/** 호출이 많은 스웜의 사건(D851) - 시작과 끝만 있고 말은 없다. 시작이 그 호출의 폴더(`stream`)를 말하고, 말은 `/texts/{폴더}?since=` 가 준다 */
export const folderOf = (node) => node.replace('#', '_')
export const quietEvents = (doc) => doc.items.flatMap((item) => item.attempts.map((a) => a.instance)).reduce((tell, node, at) => {
  tell.put({ event: 'node_start', node, iteration: 1, transport: 'headless', stream: folderOf(node) })
  return doc.items[at].state === 'running' ? tell : tell.put({ event: 'node_end', node, iteration: 1, status: 'ok' })
}, story(95, { run: RUN, structure: structureOf(doc) }).put({ event: 'node_start', node: NODE, iteration: 1, model: 'swarm', agent_id: 'codex', transport: 'swarm' })).events

/**
 * 이 장부 하나를 든 run 을 답한다. 돌려주는 것의 `doc` 을 시험이 고치면 다음 읽기에 보이고, `asked` 는 화면이 보낸 조작들, `refuse` 에 글을 두면 다음 조작을 그 글로 거절하고 `hold` 에 약속을 두면
 * 계정의 답은 그것이 풀린 뒤에 간다.
 * 조작은 서버처럼 문서를 고친다(멈춤 · 이어 하기 · 동시 수 · 더하기 · 다시 하기 · 계정 빼기와 다시 쓰기 · 끝내기, 그리고 계정의 천장 - `asked` 에 `{ account, at_once }` 로 남는다). `events` 는 세션들이 남긴 사건이다(sessionEvents). `done` 이면 끝난 run 이고 Runs 목록에 선다.
 */
export async function serveSwarm(page, { doc = workingSwarm(), done = false, detail = {}, events = [{ event: 'run_start' }, { event: 'swarm', node: NODE }] } = {}) {
  const state = { doc, done, asked: [], refuse: null, hold: null }
  await nameModels(page)
  const summary = () => ({ node: state.doc.node, phase: state.doc.phase, counts: state.doc.counts })
  // 서버처럼 화면이 앞서 받은 뒤로(`since`) 바뀐 조각만 보낸다(backend/swarm_api.py) — `state.told` 는 답마다 몇 조각을 보냈나
  const editions = new Map()
  let rev = 0
  state.told = []
  const sheet = (since) => {
    for (const i of state.doc.items) {
      const body = JSON.stringify(i)
      if (editions.get(i.id)?.body !== body) editions.set(i.id, { body, rev: (rev += 1) })
    }
    const items = since ? state.doc.items.filter((i) => editions.get(i.id).rev > since) : state.doc.items
    state.told.push(items.length)
    return { run_id: RUN, done: state.done, rev, swarms: [{ ...state.doc, counts: countsOf(state.doc.items), partial: since > 0, items }] }
  }
  const act = {
    scale: (b) => { state.doc.limits.max_workers = b.max_workers === 'auto' ? null : b.max_workers },
    pause: () => { state.doc.paused = true },
    resume: () => { state.doc.paused = false },
    finish: () => { Object.assign(state.doc, { finishing: true, phase: 'merging' }) },
    retry: (b) => { Object.assign(state.doc.items.find((i) => i.id === b.item), { state: 'ready', reason: null }) },
    leave_out: (b) => { Object.assign(state.doc.lanes.find((l) => l.id === b.account), { aside: true, state: 'closed', reason: 'left out' }) },
    use: (b) => { Object.assign(state.doc.lanes.find((l) => l.id === b.account), { aside: false, state: 'open', reason: null }) },
    add: (b) => { for (const title of b.items) state.doc.items.push(piece(`added-${state.doc.items.length + 1}`, state.doc.items.length + 1, title, 'ready')) },
  }
  await serveRuns(page, { [RUN]: { done, events,
    detail: { status: done ? 'completed' : 'running', query: QUERY, structure: structureOf(state.doc), final_output: done ? 'Three findings, worst first.' : '', swarms: [summary()], ...detail } } })
  await listRuns(page, done ? [runRow(RUN, { query: QUERY, structure_name: 'Swarm', swarms: [summary()] })] : [])
  await page.route('**/api/runs/active', (route) => route.fulfill({ json: { runs: done ? [] : [{ run_id: RUN, structure_name: 'Swarm', query: QUERY, elapsed: 90, swarms: [summary()] }] } }))
  await page.route((url) => url.pathname === `/api/runs/${RUN}/swarm`, (route) => {
    if (route.request().method() !== 'POST') return route.fulfill({ json: sheet(Number(new URL(route.request().url()).searchParams.get('since') || 0)) })
    const body = route.request().postDataJSON()
    state.asked.push(body)
    if (state.refuse) return route.fulfill({ status: 409, json: { detail: state.refuse } })
    act[body.action]?.(body)
    return route.fulfill({ json: { action: body.action, node: NODE, counts: countsOf(state.doc.items) } })
  })
  await page.route((url) => url.pathname.startsWith('/api/swarm/accounts/'), async (route) => {
    const account = decodeURIComponent(new URL(route.request().url()).pathname.split('/').pop())
    const { at_once } = route.request().postDataJSON()
    state.asked.push({ account, at_once })
    await state.hold
    if (state.refuse) return route.fulfill({ status: 403, json: { detail: state.refuse } })
    Object.assign(state.doc.lanes.find((l) => l.id === account), { most: at_once ?? 64, most_chosen: at_once !== null })
    return route.fulfill({ json: { account, label: account, at_once: at_once ?? 64, chosen: at_once !== null } })
  })
  await page.route((url) => url.pathname === `/api/runs/${RUN}/swarm/piece`, (route) => {
    const item = state.doc.items.find((i) => i.id === new URL(route.request().url()).searchParams.get('item'))
    const named = (i) => ({ id: i.id, title: i.title, state: i.state })
    return route.fulfill({ json: { piece: { found: '', result: item.done_by ? 'One finding in **session.py**.' : null, ...item, accept: 'Each finding names a line.', feedback: null, truncated: false,
      part_of: item.parent ? named(state.doc.items.find((i) => i.id === item.parent)) : null, parts: state.doc.items.filter((i) => i.parent === item.id).map(named) } } })
  })
  await page.route((url) => /^\/api\/runs\/[^/]+\/nodes\/[^/]+\/card$/.test(url.pathname), (route) =>
    route.fulfill({ json: cardOf(decodeURIComponent(new URL(route.request().url()).pathname.split('/')[5])) }))
  return state
}
