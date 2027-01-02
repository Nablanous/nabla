// Inbox 의 `Needs you` 한 줄(lib/needsYou.js, D900) - 무엇을 묻는가, 누가 묻는가, 무엇으로 답하는가
import assert from 'node:assert/strict'
import test from 'node:test'
import { connectRow } from '../../src/features/marketplace/connect/connectModel.js'
import { handoffRow } from '../../src/features/agent-handoff/handoffModel.js'
import { waitingRows } from '../../src/lib/agentsWaiting.js'
import { NEEDS, needRows } from '../../src/lib/needsYou.js'

const ROSTER = [{ id: 'codex', name: 'Codex' }, { id: 'claude', name: 'Claude' }]
const HERMES = { id: 'hermes', connection: 'hermes-pc', name: 'Hermes', service: 'hermes' }
const by = {
  agent: (id) => ROSTER.find((one) => one.id === id)?.name || id,
  app: (id) => ({ notion: 'Notion' })[id] || id,
  person: (connection) => (connection === HERMES.connection ? HERMES : null),
  avatars: {},
  lists: { personalAgents: [HERMES], roster: ROSTER },
}
const FAR = '2999-01-01T00:00:00+00:00'
const rows = (kind, ...items) => needRows([[kind, items]], NEEDS, by)
const line = ({ key, title, who, act }) => [key, title, who, act]

test('every kind of request says what it asks, who asks and what the person does', () => {
  const run = { id: 'task_run', connection: 'hermes-pc', assignee: { team_id: 'release-team' }, source: { kind: 'run_request' } }
  const start = { id: 'task_start', connection: 'hermes-pc', service: 'hermes', assignee: { agent_id: 'codex' }, brief: { task: 'Fix the login form' } }
  const cases = [
    ['cost', { approval_id: 'spa_1', scope: 'chat_session' }, ['cost:spa_1', 'Paid API cost', 'Chat', 'Approve']],
    ['cost', { approval_id: 'spa_2', scope: 'task', task: { task: 'Translate the guide' } }, ['cost:spa_2', 'Paid API cost', 'Translate the guide', 'Approve']],
    ['hardStop', { id: 'hsa_1', subject: { kind: 'pr', number: 12, repository: 'acme/site' } }, ['hardStop:hsa_1', 'Pull request #12', 'acme/site', 'Approve']],
    ['wake', { kind: 'host', connection: 'hermes-pc', host: 'hooks.example.com', name: 'Hermes' }, ['wake:host:hermes-pc:hooks.example.com', 'Allow wake deliveries to hooks.example.com', 'Hermes', 'Allow']],
    ['wake', { kind: 'suspended', connection: 'hermes-pc' }, ['wake:suspended:hermes-pc:', 'Wakes are suspended', 'hermes-pc', 'Resume']],
    ['question', { id: 'q1', text: 'Which release?', from: { name: 'Codex', agent_id: 'codex' } }, ['question:q1', 'Which release?', 'Codex', 'Answer']],
    ['run', run, ['run:task_run', 'Run Release Team', 'Hermes', 'Approve']],
    ['run', { ...run, connection: 'gone' }, ['run:task_run', 'Run Release Team', 'gone', 'Approve']],
    ['run', { ...run, requester: { kind: 'engine', agent_name: 'Codex' } }, ['run:task_run', 'Run Release Team', 'Codex in Chat', 'Approve']],
    ['start', start, ['start:task_start', 'Fix the login form', 'Hermes', 'Approve']],
    ['start', { ...start, brief: null, service: 'other' }, ['start:task_start', 'Untitled task', 'hermes-pc', 'Approve']],
    ['task', { id: 'task_1', assignee: { agent_id: 'codex' }, brief: { task: 'Write the notes' } }, ['task:task_1', 'Write the notes', 'Codex', 'Open']],
  ]
  for (const [kind, item, expected] of cases) assert.deepEqual(line(rows(kind, item)[0]), expected)
})

test('a waiting agent is asked about in its own words', () => {
  const asked = waitingRows({
    waitingRuns: [
      { run_id: 'r1', node: 'editor', name: 'Write the post', ask: { ask_id: 'a1', question: 'Which title?' } },
      { run_id: 'r2', node: 'code_review', name: 'Ship it', ask: { ask_id: 'a2', kind: 'review' } },
      { run_id: 'r3', node: 'verify', name: 'Fix the tests', ask: { ask_id: 'a3', kind: 'escalation', role: 'Verifier' } },
      { run_id: 'r4', node: 'draft', name: 'Read the paper' },
    ],
    approvals: [{ id: 'p1', agent: 'claude', action: { kind: 'exec', tool: 'Bash' } }],
    engineRequests: [
      { threadId: 't1', requestId: 'q1', agent: { name: 'Codex', rosterAgent: 'codex' }, kind: 'command', answer: 'approve', detail: 'npm test' },
      { threadId: 't2', requestId: 'q2', agent: { name: 'Codex' }, kind: 'user_input', title: 'Which branch?', answer: 'questions' },
      { threadId: 't3', requestId: 'q3', agent: { name: 'Codex' }, kind: 'auth_refresh', answer: 'none' },
    ],
  })
  const got = rows('agent', ...asked)
  assert.deepEqual(got.map(({ title, who, act }) => [title, who, act]), [
    ['Which title?', 'Write the post', 'Answer'],
    ['Code Review', 'Ship it', 'Review'],
    ['Verifier keeps failing its check', 'Fix the tests', 'Decide'],
    ['Run a command?', 'Claude', 'Allow'],
    ['Run this?', 'Codex', 'Allow'],
    ['Which branch?', 'Codex', 'Answer'],
    ['Sign-in', 'Codex', 'Open'],
    ['Draft', 'Read the paper', 'Open'],
  ])
  assert.deepEqual(got.map(({ key }) => key), asked.map(({ key }) => `agent:${key}`))
})

test('a request that is answered but not finished is no longer open', () => {
  const app = (state) => connectRow({ id: 'con_1', app: 'notion', agent_id: 'codex', requested_by: 'agent:codex', state, expires_at: FAR })
  const handoff = (state) => handoffRow({ id: 'ahr_1', target: 'codex', requested_by: 'agent:claude', state, expires_at: FAR })
  assert.deepEqual(rows('app', app('pending')).map((row) => [...line(row), row.open]), [['app:con_1', 'Connect Notion to Codex?', 'Codex', 'Connect', true]])
  assert.deepEqual(['approved', 'failed', 'connected', 'denied'].map((state) => rows('app', app(state))[0].open), [true, true, false, false])
  assert.deepEqual(rows('handoff', handoff('pending')).map((row) => [...line(row), row.open]), [['handoff:ahr_1', 'Continue this task with Codex?', 'Claude', 'Approve', true]])
  assert.deepEqual(['failed', 'started', 'cancelled'].map((state) => rows('handoff', handoff(state))[0].open), [true, false, false])
  assert.equal(rows('hardStop', { id: 'h', subject: { kind: 'task' } })[0].open, true)
})

test('a routine setup request names whether it turns on, creates or changes, who asked, and whose face runs it', () => {
  const base = {
    id: 'sur_1', kind: 'routine', state: 'pending', by: 'reviewer',
    after: { id: 'weekly', name: 'Weekly code review', enabled: true, owner: { agent_id: 'reviewer' } },
  }
  const byWithReviewer = { ...by, agent: (id) => ({ codex: 'Codex', claude: 'Claude', reviewer: 'Code Reviewer' })[id] || id }
  const routineRows = (...items) => needRows([['routine', items]], NEEDS, byWithReviewer)
  assert.deepEqual(line(routineRows({ ...base, change: 'create', before: null, turns_on: true })[0]),
    ['routine:sur_1', 'Turn on Weekly code review?', 'Code Reviewer', 'Review'])
  assert.deepEqual(routineRows({ ...base, change: 'create', before: null, turns_on: true })[0].face, { agent_id: 'reviewer' })
  assert.deepEqual(line(routineRows({ ...base, id: 'sur_2', change: 'create', by: 'basic:claudeAgent', before: null, turns_on: false,
    after: { ...base.after, name: 'Nightly audit', enabled: false } })[0]),
    ['routine:sur_2', 'Create Nightly audit?', 'Claude', 'Review'])
  assert.deepEqual(line(routineRows({ ...base, id: 'sur_3', change: 'update', by: 'basic:codex', before: { ...base.after, enabled: false }, turns_on: true })[0]),
    ['routine:sur_3', 'Turn on Weekly code review?', 'Codex', 'Review'])
  assert.deepEqual(line(routineRows({ ...base, id: 'sur_4', change: 'update', before: { ...base.after, enabled: true }, turns_on: true })[0]),
    ['routine:sur_4', 'Change Weekly code review?', 'Code Reviewer', 'Review'])
  assert.deepEqual(line(routineRows({ ...base, id: 'sur_5', change: 'update', before: { ...base.after, enabled: false }, turns_on: false,
    after: { id: 'release', name: 'Release check', enabled: false, owner: { team_id: 'release-team' } } })[0]),
    ['routine:sur_5', 'Change Release check?', 'Code Reviewer', 'Review'])
  assert.deepEqual(routineRows({ ...base, id: 'sur_5', change: 'update', before: { ...base.after, enabled: false },
    after: { id: 'release', name: 'Release check', enabled: false, owner: { team_id: 'release-team' } } })[0].face, { team_id: 'release-team' })
  assert.equal(routineRows({ ...base, id: 'sur_a' }, { ...base, id: 'sur_b' }).length, 2)
})

test('a Chat plan or question card uses tool-specific titles, singular fallbacks, counts, and Answer vs Review', () => {
  const base = {
    itemId: 'item:1', threadId: 't:1', threadTitle: 'Setup', instanceId: 'nabla-codex',
    names: [], count: 0, question: null, shownAt: '2026-12-31T10:00:00.000Z', wroteAfter: false,
    sender: { id: 'agent:codex', name: 'Codex', agent_id: 'codex' },
  }
  const cases = [
    [{ ...base, itemId: 'c1', tool: 'nabla_build_agent', names: ['CAD Designer'], count: 1 }, ['card:c1', 'Create CAD Designer?', 'Codex', 'Review']],
    [{ ...base, itemId: 'c2', tool: 'nabla_build_agent', names: ['A', 'B', 'C'], count: 3 }, ['card:c2', 'Create 3 agents?', 'Codex', 'Review']],
    [{ ...base, itemId: 'c3', tool: 'nabla_build_agent', names: [], count: 0 }, ['card:c3', 'Create an agent?', 'Codex', 'Review']],
    [{ ...base, itemId: 'c4', tool: 'nabla_change_agents', names: ['Reviewer'], count: 1 }, ['card:c4', 'Change Reviewer?', 'Codex', 'Review']],
    [{ ...base, itemId: 'c5', tool: 'nabla_change_agents', names: ['A', 'B'], count: 5 }, ['card:c5', 'Change 5 agents?', 'Codex', 'Review']],
    [{ ...base, itemId: 'c6', tool: 'nabla_change_agents', names: [], count: 0 }, ['card:c6', 'Change an agent?', 'Codex', 'Review']],
    [{ ...base, itemId: 'c7', tool: 'nabla_build_team', names: ['Release crew'], count: 1 }, ['card:c7', 'Create Release crew?', 'Codex', 'Review']],
    [{ ...base, itemId: 'c8', tool: 'nabla_build_team', names: [], count: 0 }, ['card:c8', 'Create a team?', 'Codex', 'Review']],
    [{ ...base, itemId: 'c9', tool: 'nabla_build_workflow', names: ['Nightly check'], count: 1 }, ['card:c9', 'Create Nightly check?', 'Codex', 'Review']],
    [{ ...base, itemId: 'c10', tool: 'nabla_build_workflow', names: [], count: 0 }, ['card:c10', 'Create a workflow?', 'Codex', 'Review']],
    [{ ...base, itemId: 'c11', tool: 'nabla_build_tools', names: ['Deduplicate'], count: 1 }, ['card:c11', 'Make Deduplicate?', 'Codex', 'Review']],
    [{ ...base, itemId: 'c12', tool: 'nabla_build_tools', names: ['A', 'B', 'C'], count: 3 }, ['card:c12', 'Make 3 tools?', 'Codex', 'Review']],
    [{ ...base, itemId: 'c13', tool: 'nabla_build_tools', names: [], count: 0 }, ['card:c13', 'Make a tool?', 'Codex', 'Review']],
    [{ ...base, itemId: 'c14', tool: 'nabla_build_evals', names: ['Login check'], count: 1 }, ['card:c14', 'Add Login check?', 'Codex', 'Review']],
    [{ ...base, itemId: 'c15', tool: 'nabla_build_evals', names: ['A', 'B', 'C'], count: 3 }, ['card:c15', 'Add 3 evals?', 'Codex', 'Review']],
    [{ ...base, itemId: 'c16', tool: 'nabla_build_evals', names: [], count: 0 }, ['card:c16', 'Add an eval?', 'Codex', 'Review']],
    [{ ...base, itemId: 'c17', tool: 'nabla_build_swarm', names: ['Fix flaky tests'], count: 1 }, ['card:c17', 'Start Fix flaky tests?', 'Codex', 'Review']],
    [{ ...base, itemId: 'c18', tool: 'nabla_build_swarm', names: [], count: 0 }, ['card:c18', 'Start a swarm?', 'Codex', 'Review']],
    [{ ...base, itemId: 'c19', tool: 'nabla_build_test', names: ['Reviewer compare'], count: 1 }, ['card:c19', 'Test Reviewer compare?', 'Codex', 'Review']],
    [{ ...base, itemId: 'c20', tool: 'nabla_build_test', names: [], count: 0 }, ['card:c20', 'Test an agent?', 'Codex', 'Review']],
    [{ ...base, itemId: 'c21', tool: 'nabla_build_provider', names: ['DeepSeek'], count: 1 }, ['card:c21', 'Connect DeepSeek?', 'Codex', 'Review']],
    [{ ...base, itemId: 'c22', tool: 'nabla_build_provider', names: [], count: 0 }, ['card:c22', 'Connect a provider?', 'Codex', 'Review']],
    [{ ...base, itemId: 'c23', tool: 'nabla_build_ask', question: 'Which branch should I use?' }, ['card:c23', 'Which branch should I use?', 'Codex', 'Answer']],
    [{ ...base, itemId: 'c24', tool: 'nabla_build_ask', question: '' }, ['card:c24', 'Question', 'Codex', 'Answer']],
  ]
  for (const [item, expected] of cases) assert.deepEqual(line(rows('card', item)[0]), expected)
  assert.deepEqual(rows('card', { ...base, sender: { id: 'agent:squad--rel', name: 'Release', team_id: 'rel' } })[0].face, { team_id: 'rel' })
  assert.deepEqual(rows('card', base)[0].face, { agent_id: 'codex' })
})

test('an extension adds its own kind, and rows keep the order of what was read', () => {
  const plan = { id: (doc) => doc.plan_id, row: (doc) => ({ title: doc.goal, who: 'Del', act: 'Review' }) }
  const got = needRows([['question', [{ id: 'q1', text: 'Which release?', from: { name: 'Codex' } }]], ['plan', [{ plan_id: 'p1', goal: 'A review team' }]], ['task', []]], { ...NEEDS, plan }, by)
  assert.deepEqual(got.map(({ key, kind, title }) => [key, kind, title]), [['question:q1', 'question', 'Which release?'], ['plan:p1', 'plan', 'A review team']])
  assert.deepEqual(got[1].item, { plan_id: 'p1', goal: 'A review team' })
})

test('remote computer rows show the computer name as a fact and isolate keys by device id', () => {
  const card = { itemId: 'c1', threadId: 't1', tool: 'nabla_build_agent', names: ['Helper'], count: 1, sender: { name: 'Editor', agent_id: 'editor' } }
  const req = { threadId: 't1', requestId: 'r1', kind: 'command', title: 'Run this?', agent: { name: 'Codex', rosterAgent: 'codex' } }
  const routine = { id: 'sur_1', kind: 'routine', state: 'pending', change: 'create', turns_on: true, by: 'basic:claudeAgent', by_name: 'Claude',
    after: { id: 'nightly', name: 'Nightly check', enabled: true, owner: { agent_id: 'claude' } } }
  const got = needRows([
    ['awayCard', [{ deviceId: 'dev_a', computer: 'Laptop', card }, { deviceId: 'dev_b', computer: 'Studio', card: { ...card, sender: {} } }]],
    ['awayRequest', [{ deviceId: 'dev_a', computer: 'Laptop', request: req }]],
    ['awayRoutine', [{ deviceId: 'dev_a', computer: 'Laptop', doc: routine }]],
  ], NEEDS, by)
  assert.deepEqual(got.map(line), [
    ['awayCard:dev_a:c1', 'Create Helper?', 'Editor · Laptop', 'Open'],
    ['awayCard:dev_b:c1', 'Create Helper?', 'Studio', 'Open'],
    ['awayRequest:dev_a:t1:r1', 'Run this?', 'Codex · Laptop', 'Open'],
    ['awayRoutine:dev_a:sur_1', 'Turn on Nightly check?', 'Claude · Laptop', 'Review'],
  ])
  assert.equal(got[0].face.remote, true)
  assert.equal(got[0].face.deviceId, 'dev_a')
  assert.equal(got[0].face.agent_id, 'editor')
  assert.equal(got[2].face.deviceId, 'dev_a')
  assert.equal(got[3].face.deviceId, 'dev_a')
  assert.equal(got[3].face.team_name, undefined)

  const teamCard = { ...card, itemId: 'c_team', sender: { name: 'Ops Team', team_id: 'ops-team' } }
  const teamReq = { ...req, requestId: 'r_team', agent: { name: 'Ops Team', rosterAgent: null } }
  const teamGot = needRows([
    ['awayCard', [{ deviceId: 'dev_a', computer: 'Laptop', card: teamCard }]],
    ['awayRequest', [{ deviceId: 'dev_a', computer: 'Laptop', request: teamReq }]],
  ], NEEDS, by)
  assert.equal(teamGot[0].face.team_id, 'ops-team')
  assert.equal(teamGot[0].face.team_name, 'Ops Team')
  assert.equal(teamGot[0].face.deviceId, 'dev_a')
  assert.equal(teamGot[1].face.team_name, 'Ops Team')
  assert.equal(teamGot[1].face.agent_id, null)
})
