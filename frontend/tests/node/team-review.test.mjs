import assert from 'node:assert/strict'
import test from 'node:test'
import { addPoolMember } from '../../src/lib/teamDoc.js'
import { beforeTip, changeAction, formatHours, formatRounds, periodTitle, reviewFacts, workShares } from '../../src/lib/teamReview.js'

test('periodTitle, beforeTip, formatHours and formatRounds format review facts cleanly', () => {
  assert.equal(periodTitle('7d'), 'Last 7 days')
  assert.equal(periodTitle('30d'), 'Last 30 days')
  assert.equal(beforeTip('11', '7d'), '11 in the 7 days before')
  assert.equal(beforeTip('30', '30d'), '30 in the 30 days before')
  assert.equal(beforeTip(null, '7d'), '')

  assert.equal(formatHours(27.4), '27 h')
  assert.equal(formatHours(10.0), '10 h')
  assert.equal(formatHours(2.4), '2.4 h')
  assert.equal(formatHours(3.0), '3 h')
  assert.equal(formatHours(0), '0 h')
  assert.equal(formatHours(null), null)

  assert.equal(formatRounds({ started: 90, quiet: 45 }), '90, 45 found nothing')
  assert.equal(formatRounds({ started: 90, quiet: null }), '90')
  assert.equal(formatRounds(null), null)
})

test('reviewFacts omits unknown rows and never includes tokens', () => {
  const full = reviewFacts({
    period: { id: '7d' },
    now: { pull_requests: 14, hours: 27.4, tokens: 1400000000, rounds: { started: 90, quiet: 45 } },
    before: { pull_requests: 11, hours: 31.0, rounds: { started: 72, quiet: 30 } },
  })
  assert.deepEqual(full, [
    { key: 'pull_requests', label: 'Pull requests merged', value: '14', tip: '11 in the 7 days before' },
    { key: 'hours', label: 'Time worked', value: '27 h', tip: '31 h in the 7 days before' },
    { key: 'rounds', label: 'Rounds', value: '90, 45 found nothing', tip: '72 in the 7 days before' },
  ])

  const partial = reviewFacts({
    period: { id: '7d' },
    now: { pull_requests: null, hours: 4.5, tokens: 1000, rounds: null },
    before: null,
  })
  assert.deepEqual(partial, [
    { key: 'hours', label: 'Time worked', value: '4.5 h', tip: '' },
  ])
})

test('workShares filters inactive members, caps at five, and falls back to turns when tokens are zero', () => {
  const people = Array.from({ length: 7 }, (_, i) => ({
    agent_id: `a${i}`,
    name: `Agent ${i}`,
    turns: i === 6 ? 0 : 10 - i,
    share: 0.15,
  }))
  const top = workShares({ tokens: 1000, people })
  assert.equal(top.length, 5)
  assert.equal(top[0].shareText, '15%')

  const zeroTokens = workShares({ tokens: 0, people: [{ agent_id: 'a1', name: 'Lead', turns: 8, share: 0 }] })
  assert.equal(zeroTokens[0].shareText, '8')
})

test('changeAction maps buttons for pool and workflow teams', () => {
  const unused = { kind: 'unused', target: { type: 'member', id: 'copy' } }
  const helper = { kind: 'helper', target: { type: 'agent', id: 'sec' } }
  const lead = { kind: 'lead_alone', target: { type: 'member', id: 'lead' } }
  const stronger = { kind: 'stronger', target: { type: 'agent', id: 'ui' } }
  const quiet = { kind: 'quiet', target: { type: 'routine', id: 'rt_1' } }

  assert.deepEqual(changeAction(unused, { pool: true }), { kind: 'remove', label: 'Remove', variant: 'danger', disabled: false, title: '' })
  assert.deepEqual(changeAction(unused, { pool: true, removeReason: 'Keep at least two agents in the team' }), {
    kind: 'remove', label: 'Remove', variant: 'danger', disabled: true, title: 'Keep at least two agents in the team',
  })
  assert.equal(changeAction(helper, { pool: true }).label, 'Add')
  assert.equal(changeAction(lead, { pool: true }).label, 'Edit role')
  assert.equal(changeAction(stronger, { pool: true }).kind, 'open-agent')
  assert.equal(changeAction(quiet, { pool: true }).kind, 'open-routine')

  // 흐름 팀에서는 Remove · Add · Edit role 대신 Open in Studio 다
  assert.equal(changeAction(unused, { pool: false }).label, 'Open in Studio')
  assert.equal(changeAction(helper, { pool: false }).label, 'Open in Studio')
  assert.equal(changeAction(lead, { pool: false }).label, 'Open in Studio')
  assert.equal(changeAction(stronger, { pool: false }).label, 'Open')
  assert.equal(changeAction(quiet, { pool: false }).label, 'Open')
})

test('addPoolMember appends a pool member with the same node shape as TeamForm', () => {
  const doc = {
    meta: { id: 'app', name: 'Nabla App', description: 'Build app' },
    graph: {
      nodes: [
        { id: 'lead-app', kind: 'agent', agent_ref: 'lead_app', role: { title: 'Lead' }, role_prompt: 'Lead team' },
        { id: 'ui-dev', kind: 'agent', agent_ref: 'ui_dev', role: { title: 'UI' }, role_prompt: 'Build UI' },
      ],
      edges: [],
      parallel_groups: [],
    },
    policy: { orchestration: { mode: 'dynamic', conductor: 'lead-app' } },
  }
  const next = addPoolMember(doc, 'sec_rev', [])
  assert.equal(next.graph.nodes.length, 3)
  assert.equal(next.graph.nodes[2].agent_ref, 'sec_rev')
  assert.equal(next.graph.nodes[2].kind, 'agent')
  assert.equal(next.policy.orchestration.conductor, 'lead-app')
  // 이미 멤버이면 그대로다
  assert.equal(addPoolMember(next, 'sec_rev', []).graph.nodes.length, 3)
})
