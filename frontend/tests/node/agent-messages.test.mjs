// Nabla network 의 활동 한 줄(D741, src/lib/agentMessages.js) - `Sent message to Dots and Duet` 의 조각 · 이음말 · 이름 없는 사람의 수를 순수 함수로 잰다.
import assert from 'node:assert/strict'
import test from 'node:test'
import { SHOWN_MAX, lineSegments, lineText, messageLine, messageLines, person } from '../../src/lib/agentMessages.js'

const who = (id, name, service = id) => ({ address: `pa:${id}`, kind: 'agent', connection: id, name, service })
const DOT = who('dot', 'Dots', 'chatgpt')
const DUET = who('claude-duet', 'Claude Duet')
const MUSE = who('muse', 'Muse')
const HERMES = who('hermes', 'Hermes')
const GROK = who('grok-bot', 'Grok Bot')

test('a send to two agents reads as one line with both names', () => {
  const line = messageLine({ kind: 'sent', id: 'g1', at: '2026-12-12T09:00:00Z', to: [{ ...DOT, state: 'queued' }, { ...DUET, state: 'read' }] })
  assert.equal(line.lead, 'Sent message to')
  assert.deepEqual(line.people.map((p) => p.name), ['Dots', 'Claude Duet'])
  assert.deepEqual(line.people[0].agent, { service: 'chatgpt', connection: 'dot' })
  assert.equal(lineText(line), 'Sent message to Dots and Claude Duet')
  assert.equal(line.key, 'sent:g1')
})

test('names join with commas and a final and, and the rest is counted', () => {
  const three = messageLine({ kind: 'sent', id: 'g2', to: [DOT, DUET, MUSE] })
  assert.equal(lineText(three), 'Sent message to Dots, Claude Duet and Muse')
  const five = messageLine({ kind: 'sent', id: 'g3', to: [DOT, DUET, MUSE, HERMES, GROK] })
  assert.equal(SHOWN_MAX, 3)
  assert.equal(five.people.length, 3)
  assert.equal(lineText(five), 'Sent message to Dots, Claude Duet, Muse and 2 more')
  const segments = lineSegments(five)
  assert.deepEqual(segments.filter((s) => s.text).map((s) => s.text), [',', ',', 'and 2 more'])
})

test('a person without a name is never drawn as an address or an id', () => {
  const line = messageLine({ kind: 'sent', id: 'g4', to: [DOT, { address: 'pa:gone', kind: 'agent', connection: 'gone', name: '' }] })
  assert.equal(lineText(line), 'Sent message to Dots and 1 more')
  assert.ok(!lineText(line).includes('pa:') && !lineText(line).includes('gone'))
  const nobody = messageLine({ kind: 'sent', id: 'g5', to: [{ address: 'pa:x', name: '' }, { address: 'chat:y', kind: 'chat', name: '  ' }] })
  assert.equal(lineText(nobody), 'Sent message to 2 other agents')
  const unknownSender = messageLine({ kind: 'received', id: 'm1', from: { address: 'pa:x', name: '' } })
  assert.equal(lineText(unknownSender), 'Message from another agent')
})

test('a received message reads as Message from with the sender face', () => {
  const line = messageLine({ kind: 'received', id: 'nm_1', at: '2026-12-12T09:01:00Z', from: GROK, text: 'Ping', state: 'queued' })
  assert.equal(lineText(line), 'Message from Grok Bot')
  assert.equal(line.key, 'received:nm_1')
  assert.equal(line.at, '2026-12-12T09:01:00Z')
})

test('repeated recipients show once and malformed items are dropped', () => {
  const line = messageLine({ kind: 'sent', id: 'g6', to: [DOT, { ...DOT, state: 'read' }, DUET] })
  assert.deepEqual(line.people.map((p) => p.key), ['pa:dot', 'pa:claude-duet'])
  assert.equal(messageLine(null), null)
  assert.equal(messageLine({ kind: 'other', id: 'x' }), null)
  assert.equal(messageLine({ kind: 'sent', to: [DOT] }), null)               // id 가 없다
  assert.equal(messageLine({ kind: 'sent', id: 'g7', to: [] }), null)        // 받는 이가 없다
  assert.equal(person({ name: 'Solo' }).key, 'Solo')
  const lines = messageLines({ items: [{ kind: 'sent', id: 'a', to: [DOT] }, { kind: 'nope' }, { kind: 'received', id: 'b', from: MUSE }] })
  assert.deepEqual(lines.map((l) => l.key), ['sent:a', 'received:b'])
  assert.deepEqual(messageLines(null), [])
})
