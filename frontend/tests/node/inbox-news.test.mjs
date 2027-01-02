// Inbox 의 `News` 의 글(lib/inboxNews.js, D900) - 줄은 한 문장이고, 연 보고에는 같은 말이 두 번 서지 않는다
import assert from 'node:assert/strict'
import test from 'node:test'
import { earlierReports, newsLine, newsText, senderName } from '../../src/lib/inboxNews.js'

const routine = (more = {}) => ({ kind: 'routine', routine_id: 'nabla_app_round', routine: 'App round', ...more })

test('a row says what is new in one sentence', () => {
  assert.equal(newsLine({ title: '**#12** fixes the [login form](https://example.com)', body_preview: 'More' }), '#12 fixes the login form')
  // 앞선 판의 회차는 제목이 Routine 의 이름이다 - 답의 앞부분이 소식이다
  assert.equal(newsLine({ title: 'App round', body_preview: '## Merged\n\nThe new list is in `dev`.', source: routine() }), 'Merged The new list is in dev.')
  assert.equal(newsLine({ title: 'App round', body_preview: '', source: routine() }), 'App round')
  assert.equal(newsLine({ title: 'App round', body_preview: 'Nothing', source: null }), 'App round')
  // 결과를 내지 못한 회차는 그 까닭이 소식이다
  assert.equal(newsLine({ title: 'App round', body_preview: 'Half of a report', source: routine({ result: 'parse_error' }) }), "Its report couldn't be read")
})

test('an open report says its first sentence once', () => {
  const body = 'The new list is in `dev`.\n\nTests pass.'
  assert.deepEqual(newsText({ title: 'The new list is in dev.', body }), { title: 'The new list is in dev.', body: 'Tests pass.' })
  // 긴 첫 줄에서 잘라 낸 제목은 본문이 이미 온전히 말한다
  assert.deepEqual(newsText({ title: 'The new list is in…', body }), { title: '', body })
  assert.deepEqual(newsText({ title: 'App round', body, source: routine() }), { title: '', body })
  assert.deepEqual(newsText({ title: 'Morning summary', body }), { title: 'Morning summary', body })
  assert.deepEqual(newsText({ title: 'Only a title', body: null }), { title: 'Only a title', body: '' })
})

const codeLead = '`Promise<T>` now returns `Array<string>` from `__init__.py`'
const codeTitle = 'Promise<T> now returns Array<string> from __init__.py'
const codeBody = codeLead + '\n\nMore.'

for (const [kind, title, source] of [['routine', codeTitle, routine()], ['agent', codeLead, null]]) {
  test(`${kind} rows keep the code in the first line`, () => {
    assert.equal(newsLine({ title, source, body_preview: codeBody.slice(0, 300) }), codeTitle)
  })

  test(`an open ${kind} report shows the intact code once`, () => {
    assert.deepEqual(newsText({ title, source, body: codeBody }), { title: codeTitle, body: 'More.' })
  })
}

test('a shortened title leaves the whole line of code in the report', () => {
  const title = 'Renamed __init__.py and…'
  const body = 'Renamed `__init__.py` and `a_b_c` in three places.'
  assert.deepEqual(newsText({ title, body }), { title: '', body })
  assert.ok(newsLine({ title, body_preview: body }).startsWith('Renamed __init__.py and'))
})

test('a row keeps to the sentence that was sent, not the whole first line', () => {
  const body = 'Renamed `__init__.py`. The old name still works for one more version, and the guide says how to change it.'
  assert.equal(newsLine({ title: 'Renamed __init__.py.', body_preview: body, source: routine() }), 'Renamed __init__.py.')
  assert.equal(newsLine({ title: 'Renamed __init__.py and…', body_preview: 'Renamed `__init__.py` and `a_b_c` in three places.' }), 'Renamed __init__.py and…')
})

test('a different headline stays above the original code', () => {
  const title = 'Changed return types'
  assert.equal(newsLine({ title, body_preview: codeBody }), title)
  assert.deepEqual(newsText({ title, body: codeBody }), { title, body: codeBody })
})

test('a sender that is gone keeps the name in its reports', () => {
  assert.equal(senderName({ sender: { id: 'agent:codex', name: 'Codex' } }), 'Codex')
  assert.equal(senderName({ sender: { id: 'personal:', name: '' } }), 'Unknown sender')
})

const open = { id: 'rpt_b', received_at: '2026-10-12T00:00:00Z' }
const newer = { id: 'rpt_a', received_at: '2026-10-13T00:00:00Z' }
const older = { id: 'rpt_c', received_at: '2026-10-11T00:00:00Z' }

test('the rows after the open report stay in sender order', () => {
  assert.deepEqual(earlierReports([newer, open, older], open), [older])
})

test('a missing open report excludes newer rows', () => {
  assert.deepEqual(earlierReports([newer, older], open), [older])
})

test('a report older than the latest fifty has no earlier rows on that page', () => {
  const latest = Array.from({ length: 50 }, (_, i) => ({ ...newer, id: 'rpt_' + (99 - i) }))
  assert.deepEqual(earlierReports(latest, open), [])
})

test('the smaller id comes earlier within the same second', () => {
  const first = { ...open, id: 'rpt_a' }
  const last = { ...open, id: 'rpt_c' }
  assert.deepEqual(earlierReports([last, first], open), [first])
})
