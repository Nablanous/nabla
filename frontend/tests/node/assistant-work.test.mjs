import { test } from 'node:test'
import assert from 'node:assert/strict'
import { canWithdraw, contactFact, needsPaste, openAssistantThreads, workFact, workGroups } from '../../src/lib/assistantWork.js'

const item = { id: 'question', name: 'Research', service: 'grok-bot', assistant: 'bot', thread_id: 'chat',
  state: 'waiting', paste_text: 'Ask me', needs_paste: true }
test('only conversations with waiting or read work stay in Chat, once each', () => {
  const done = [{ ...item, state: 'answered' }, { ...item, state: 'withdrawn' }]
  assert.deepEqual(openAssistantThreads(done), [])
  assert.deepEqual(openAssistantThreads([
    ...done, item, { ...item, state: 'read' },
    { ...item, thread_id: 'reading', state: 'read' },
    { ...item, thread_id: 'waiting', needs_paste: false },
    ...done.map((row) => ({ ...row, thread_id: 'finished' })),
  ]), ['chat', 'reading', 'waiting'])
})

test('one group for each assistant in this conversation, with the paste request first', () => {
  const done = { ...item, id: 'done', state: 'answered' }
  const next = { ...item, id: 'next', assistant: 'another' }
  const items = [done, { ...item, state: 'withdrawn' }, next, item, { ...item, thread_id: 'another' }]
  assert.deepEqual(workGroups(items, 'chat'), [[item, done], [next]])
  assert.deepEqual(workGroups(items, 'empty'), [])
  assert.deepEqual(items.filter(needsPaste), [next, item, items[4]])
  assert.equal(canWithdraw(done), false)
  assert.equal(canWithdraw({ state: 'read' }), true)
})

test('a handoff is still waiting for a check, until a read or reply arrives', () => {
  const now = Date.parse('2027-01-01T09:00:00Z')
  const forwarded = { ...item, needs_paste: false, forwarded_at: '2027-01-01T08:59:00Z' }
  const app = { next_check_at: '2027-01-01T10:00:00Z', checks_every_seconds: 10800 }
  assert.equal(workFact(item, {}, now), 'Paste in Grok Bot')
  assert.equal(workFact(forwarded, {}, now), 'Forwarded')
  assert.match(workFact(forwarded, app, now), /^Takes it at /)
  assert.equal(workFact(forwarded, app, now + 3600000), 'Forwarded')
  assert.equal(workFact({ ...forwarded, state: 'read' }, app, now), 'Read')
  assert.equal(workFact({ ...forwarded, state: 'answered' }, app, now), 'Answered')
  assert.equal(contactFact(app), 'Every 3 hours')
})
