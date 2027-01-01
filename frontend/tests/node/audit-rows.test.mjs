// Activity 목록을 이어 붙이는 규칙(D927) - 새 줄 · 빠진 사이 · 늦게 적힌 줄 · 기억할 줄 수 · 더 오래된 줄.
import test from 'node:test'
import assert from 'node:assert/strict'
import { missesRows, sinceOf, withNewRows, withOlderRows } from '../../src/lib/auditRows.js'

const at = (second) => new Date(Date.UTC(2027, 0, 1, 0, 0, second)).toISOString()
/** `from` 초부터 아래로 `count` 줄 - 새 줄이 앞이다 */
const rows = (from, count) => Array.from({ length: count }, (_, i) => ({ event_id: `e${from - i}`, ts: at(from - i) }))
const ids = (list) => list.map((row) => row.event_id)

test('new rows join the front once, and nothing new keeps the same state', () => {
  const state = { items: rows(10, 3), hasMore: true }
  const next = withNewRows(state, rows(12, 5), { asked: 51, page: 50 })
  assert.deepEqual(ids(next.items), ['e12', 'e11', 'e10', 'e9', 'e8'])
  assert.equal(next.hasMore, true)
  assert.equal(withNewRows(state, rows(10, 2), { asked: 51, page: 50 }), state)
})

test('an answer that does not reach the known rows replaces the list instead of hiding a gap', () => {
  const state = { items: rows(10, 3), hasMore: false }
  const fresh = rows(100, 51)
  assert.equal(missesRows(state.items, fresh, 51), true)
  const next = withNewRows(state, fresh, { asked: 51, page: 50 })
  assert.equal(next.items.length, 50)
  assert.equal(next.items[0].event_id, 'e100')
  assert.equal(next.hasMore, true)
  // 한도를 채웠어도 아는 줄에 닿으면 사이가 비지 않았다
  assert.equal(missesRows(state.items, rows(60, 51), 51), false)
  assert.equal(withNewRows(state, rows(60, 51), { asked: 51, page: 50 }).items.length, 53)
  // 한도를 채우지 않은 답에는 빠진 줄이 없다
  assert.equal(missesRows(state.items, rows(100, 4), 51), false)
})

test('a row written late stands at its own time, and the question overlaps to find it', () => {
  const state = { items: [{ event_id: 'b', ts: at(20) }, { event_id: 'a', ts: at(10) }], hasMore: false }
  assert.equal(sinceOf(state.items), at(15))
  assert.equal(sinceOf([{ ts: 'not a time' }]), 'not a time')
  const next = withNewRows(state, [{ event_id: 'b', ts: at(20) }, { event_id: 'late', ts: at(18) }], { asked: 51 })
  assert.deepEqual(ids(next.items), ['b', 'late', 'a'])
})

test('the list keeps a limited number of rows and offers the rest again', () => {
  const next = withNewRows({ items: rows(10, 10), hasMore: false }, rows(12, 4), { asked: 51, keep: 10 })
  assert.equal(next.items.length, 10)
  assert.deepEqual([next.items[0].event_id, next.items.at(-1).event_id], ['e12', 'e3'])
  assert.equal(next.hasMore, true)
})

test('older rows follow the last one, also when several rows share its time', () => {
  const items = rows(100, 50)
  const first = withOlderRows(items, rows(51, 51), { asked: 51, page: 50 })
  assert.equal(first.items.length, 100)
  assert.equal(first.hasMore, true)
  // 마지막 시각의 줄이 둘이면 새로 얻는 줄은 49 개다 - 답이 한도를 채웠으니 아직 끝이 아니다
  const twins = [{ event_id: 'twin', ts: at(51) }]
  const shared = withOlderRows([...items, ...twins], [...twins, ...rows(51, 50)], { asked: 51, page: 50 })
  assert.equal(shared.items.length, 100)
  assert.equal(shared.hasMore, true)
  assert.equal(shared.stuck, false)
  const end = withOlderRows(items, rows(51, 8), { asked: 51, page: 50 })
  assert.equal(end.items.length, 57)
  assert.equal(end.hasMore, false)
  const stuck = withOlderRows(items, items, { asked: 50, page: 50 })
  assert.deepEqual([stuck.stuck, stuck.hasMore, stuck.items === items], [true, false, true])
})
