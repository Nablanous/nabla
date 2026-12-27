import assert from 'node:assert/strict'
import test from 'node:test'
import { proposalEffect } from '../../src/lib/handoffTakeover.js'
import { uncertainDelivery } from '../../src/lib/projectSessions.js'

const task = { status: 'proposed', root_task_id: 'task_' + '1'.repeat(32) }
const agent = { kind: 'agent', id: 'analysis', name: 'Research' }
const share = { ...task, handoff_type: 'share_context', target_agent: agent, access: 'read' }

test('only a server-resolved task recipient with explicit access gets a grant preview', () => {
  assert.match(proposalEffect(share), /Research.*read-only/)
  assert.match(proposalEffect({ ...share, access: 'write' }), /read and write/)
  const viaConnection = { ...share, target_agent: null, to: 'inbox' }
  assert.equal(proposalEffect(viaConnection), '')
  assert.match(proposalEffect({ ...viaConnection, share_target: agent }), /Research.*read-only/)
  for (const change of [
    { root_task_id: undefined }, { root_task_id: 'chat_123' }, { access: null }, { access: 'other' },
    { target_agent: { name: 'Research' } }, { target_agent: { kind: 'connection', id: 'inbox' } },
    { handoff_type: 'unknown' }, { status: 'accepted' }, { status: 'declined' }, { status: 'superseded' },
  ]) assert.equal(proposalEffect({ ...share, ...change }), '')
})

test('manager identity comes from the task, including namesakes, vacancies and stale revisions', () => {
  const transfer = { ...task, handoff_type: 'transfer_manager', from_connection: 'sender', target_manager: agent,
    current_manager: { ...agent, id: 'review' }, current_manager_revision: 'v1', expected_manager_revision: 'v1' }
  assert.equal(proposalEffect(transfer), 'Research (analysis) will replace Research (review) as manager. Research (review) will lose participant access.')
  assert.equal(proposalEffect({ ...transfer, current_manager: null }), 'Research will manage this task.')
  assert.doesNotMatch(proposalEffect({ ...transfer, current_manager_revision: 'v2' }), /replace|Research/)
  assert.match(proposalEffect({ ...task, handoff_type: 'hand_off_execution', target_executor: agent }), /child task.*Research.*separate approval/)
})

test('a definite refusal does not offer a retry of the original operation', () => {
  for (const status of [202, 400, 401, 403, 404, 409, 422, 429]) assert.equal(uncertainDelivery({ status }), false)
  for (const status of [undefined, 0, 408, 500, 502, 503, 504]) assert.equal(uncertainDelivery({ status }), true)
})
