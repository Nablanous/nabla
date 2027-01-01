// 채널의 글에서 `@` 로 부른 비서를 읽는다(D911 - src/features/workspace/callNames.js)와, 그 말과 답이 흐름에 서는 모습(projectSessions.js 의 `saidRow` · roomModel.js 의 `withDays`)
import test from 'node:test'
import assert from 'node:assert/strict'
import { callAt, callParts, calledIn, namesFor, pickedWith, writeName } from '../../src/features/workspace/callNames.js'
import { flowSlots, withDays } from '../../src/features/workspace/roomModel.js'
import { saidRow } from '../../src/lib/projectSessions.js'

const named = (id, name) => ({ id, name, service: 'claude' })
const CLAUDE = named('as_1', 'Claude')
const DUET = named('as_2', 'Claude Duet')
const GROK = named('as_3', 'Grok Bot')
const ALL = [GROK, CLAUDE, DUET]
const names = (rows) => rows.map((one) => one.name)

test('a name is being written after an @ that starts a word', () => {
  const typed = (text) => callAt(text, text.length)
  assert.deepEqual(typed('@'), { at: 0, query: '' })
  assert.deepEqual(typed('Can you look, @gr'), { at: 14, query: 'gr' })
  assert.deepEqual(typed('확인해줘@Cl'), { at: 4, query: 'Cl' })       // 한글 뒤에 띄지 않고 적어도 부르는 것이다
  assert.deepEqual(callAt('@Cl and more', 3), { at: 0, query: 'Cl' })  // 커서 앞만 읽는다
  for (const text of ['', 'no name', 'pat@example.test', 'https://example.test/@pat', '@@', 'a_@x', '@Claude\nnext line', '@' + 'x'.repeat(41)]) {
    assert.equal(typed(text), null, text)
  }
})

test('the list starts with names that begin like the typed text, then words inside a name', () => {
  assert.deepEqual(names(namesFor(ALL, '')), ['Grok Bot', 'Claude', 'Claude Duet'])
  assert.deepEqual(names(namesFor(ALL, 'cl')), ['Claude', 'Claude Duet'])
  assert.deepEqual(names(namesFor(ALL, 'claude d')), ['Claude Duet'])
  assert.deepEqual(names(namesFor(ALL, 'DU')), ['Claude Duet'])
  assert.deepEqual(names(namesFor([named('a', 'My Bot'), named('b', 'Bot One')], 'bot')), ['Bot One', 'My Bot'])
  assert.deepEqual(namesFor(ALL, 'claude, please'), [])
})

test('a picked name replaces the typed one and leaves the caret behind it', () => {
  const pick = (text, caret, name) => { const next = writeName(text, callAt(text, caret), name); return [next.text, next.text.slice(0, next.caret)] }
  assert.deepEqual(pick('Ask @cl', 7, 'Claude Duet'), ['Ask @Claude Duet ', 'Ask @Claude Duet '])
  assert.deepEqual(pick('Ask @cl to check', 7, 'Claude'), ['Ask @Claude to check', 'Ask @Claude '])
  assert.deepEqual(pick('Ask @, then go', 5, 'Claude'), ['Ask @Claude , then go', 'Ask @Claude '])
})

test('the written name is the call: the longest name, whatever follows in Korean, never inside an address', () => {
  const called = (text, picked) => calledIn(text, ALL, picked)
  assert.deepEqual(called('@Claude Duet and @grok bot, look'), ['as_2', 'as_3'])
  assert.deepEqual(called('@Claude야 확인해줘. @Claude, 하나 더'), ['as_1'])
  assert.deepEqual(called('(@Claude) or "@Grok Bot"'), ['as_1', 'as_3'])
  for (const text of ['Claude, look', '@Claudette', '@Claude2', 'me@Claude', 'https://example.test/@Claude', '@Clau']) assert.deepEqual(called(text), [], text)
  assert.deepEqual(callParts('Hi @claude.', names(ALL)), [{ text: 'Hi ', name: '' }, { text: '@claude', name: 'Claude' }, { text: '.', name: '' }])
  assert.deepEqual(callParts('No one here', []), [{ text: 'No one here', name: '' }])
})

test('two assistants of one name: the one picked from the list is called', () => {
  const twins = [named('as_1', 'Claude'), named('as_9', 'claude')]
  assert.deepEqual(calledIn('@Claude look', twins), ['as_1'])
  assert.deepEqual(calledIn('@Claude look', twins, pickedWith({}, twins[1])), ['as_9'])
})

const at = (minute) => new Date(Date.UTC(2027, 0, 4, 9, minute)).toISOString()
const PAT = { id: 'pat', name: 'Pat Kim' }
const answer = (id, minute, replyTo) => saidRow({ id, at: at(minute), author: { id: 'as_1', name: 'Claude', service: 'claude' }, text: '**Done.**', reply_to: replyTo })
const words = (id, minute, more = {}) => saidRow({ id, at: at(minute), author: PAT, text: 'Words', ...more }, 'pat')
const quotes = (...rows) => withDays(flowSlots(rows), Date.parse(at(59))).filter((item) => item.type === 'message').map((item) => item.quote?.id || null)

test('a call keeps who was called and when it was read; an answer keeps whom it answers', () => {
  const row = words('m1', 1, { mine: true, calls: [{ id: 'as_1', name: 'Claude', service: 'claude', state: 'read', read_at: at(2) }, { id: 'as_x' }, null] })
  assert.deepEqual(row.calls, [{ id: 'as_1', name: 'Claude', service: 'claude', state: 'read', readAt: at(2) }])
  assert.deepEqual([row.service, row.replyTo, row.person.isYou], ['', '', true])
  assert.deepEqual([answer('m2', 3, 'm1').service, answer('m2', 3, 'm1').replyTo], ['claude', 'm1'])
  assert.deepEqual(words('m3', 4).calls, [])
})

test('an answer names the words it answers only when they do not stand right above it', () => {
  assert.deepEqual(quotes(words('m1', 1), answer('m2', 20, 'm1')), [null, null])
  assert.deepEqual(quotes(words('m1', 1), words('m2', 10), answer('m3', 20, 'm1')), [null, null, 'm1'])
  // 같은 말의 답이 이어지면 다시 적지 않는다
  assert.deepEqual(quotes(words('m1', 1), words('m2', 10), answer('m3', 20, 'm1'), answer('m4', 40, 'm1')), [null, null, 'm1', null])
  // 지워졌거나 더 오래되어 실려 오지 않은 말은 적을 것이 없다
  assert.deepEqual(quotes(words('m2', 10), answer('m3', 20, 'gone')), [null, null])
})
