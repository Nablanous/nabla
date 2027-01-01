import { test } from 'node:test'
import assert from 'node:assert/strict'
import { bodyFields, canDecide, conditionProblem, decisionResult } from '../../src/lib/routineDecision.js'
import { buildFlow } from '../../src/lib/graph.js'
import { runNotice } from '../../src/lib/routineRows.js'

test('Run now only reports a confirmed start in Routines and Chat', () => {
  for (const name of ['New GitHub issue', '']) {
    for (const reply of [{ status: 'failed', reason: 'decision_denied' }, { status: 'waiting' },
      { status: 'failed', reason: 'unknown_reason' }, { status: 'unknown' }, null]) {
      const notice = runNotice(reply, name)
      assert.doesNotMatch(notice.text, /Started/)
      assert.equal(notice.tone, 'err')
      if (reply?.reason === 'decision_denied') assert.match(notice.text, /computer/)
    }
    assert.match(runNotice({ status: 'running', run_id: 'run1' }, name).text, /Started/)
  }
})

test('field names follow body paths and contain no header, query or body values', () => {
  const request = { body: JSON.stringify({ issue: { title: 'private', number: 3 }, labels: ['assigned'],
    'a.b': 'cannot select', 'x[]': 'also ambiguous', live: false, none: null }), headers: { note: 'not a field' }, query: 'x=1' }
  assert.deepEqual(bodyFields(request), ['body', 'body.issue.title', 'body.labels.0'])
  assert.deepEqual(bodyFields({ body: 'title=One&text=Two', headers: { 'content-type': 'application/x-www-form-urlencoded' } }), ['body', 'body.title', 'body.text'])
  assert.deepEqual(bodyFields({ body: 'Plain text' }), ['body'])
  assert.deepEqual(bodyFields({ body: JSON.stringify('Just a string') }), ['body'])
  assert.deepEqual(bodyFields(null), [])
})

test('only versioned predicate and choice tools can start a webhook routine', () => {
  const tool = { operation: 'decision', version: 'v', destination: 'Provider' }
  for (const type of ['predicate', 'choice', 'score']) assert.equal(Boolean(canDecide({ ...tool, decision: { type } })), type !== 'score')
  assert.ok(!canDecide({ ...tool, version: null, decision: { type: 'predicate' } }))
  const pick = { path: 'body.title', equals: 'High' }
  assert.equal(conditionProblem(pick, 'webhook'), '')
  assert.equal(conditionProblem({ text: 'Some text' }, 'daily'), '')
  assert.ok(conditionProblem(pick, 'daily'))
  assert.ok(conditionProblem(pick, 'webhook', true))
  assert.ok(conditionProblem({ ...pick, path: 'headers.title' }, 'webhook'))
  assert.ok(conditionProblem({ ...pick, equals: '' }, 'webhook'))
})

test('a failed decision stays distinct from No and suggests settings only for setup errors', () => {
  const result = (status, reason) => decisionResult({ condition: { tool: 'bug' }, status: { decision: { status, reason } } })
  assert.equal(decisionResult({ status: { decision: { status: 'waiting' } } }), null)
  assert.notEqual(result('no').label, result('waiting').label)
  assert.notEqual(result('no').tone, result('failed', 'timeout').tone)
  for (const code of ['decision_limit_required', 'key_required', 'decision_daily_limit_reached']) assert.ok(result('failed', code).settings)
  assert.equal(result('failed', 'timeout').settings, false)
})

test('only the three routes out of a decision carry answer labels', () => {
  const graph = { nodes: [{ id: 'check', kind: 'agent', agent_ref: 'worker', decision: { tool: 'sort' } },
    ...['a', 'b', 'c'].map(id => ({ id, kind: 'agent', agent_ref: 'worker' }))],
    edges: ['a', 'b', 'c'].map((to, i) => ({ from: 'check', to, condition: "output.route == '" + ['yes', 'no', 'unsure'][i] + "'" })) }
  assert.deepEqual(buildFlow({ graph }).rfEdges.map(edge => edge.data.label), ['Yes', 'No', 'Unsure'])
  delete graph.nodes[0].decision
  assert.deepEqual(buildFlow({ graph }).rfEdges.map(edge => edge.data.label), [null, null, null])
})
