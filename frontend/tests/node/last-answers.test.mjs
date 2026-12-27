// 닫힌 화면의 마지막 답(src/lib/lastAnswers.js) - 늦게 온 옛 답이 새 답을 덮지 않고, 세션이 바뀌면 앞 사람의 답이 남지 않는다.
import assert from 'node:assert/strict'
import test from 'node:test'
import { askAnswer, forgetAnswers, keepAnswer, lastAnswer } from '../../src/lib/lastAnswers.js'

test('the newest question wins, whichever answer lands last', () => {
  assert.equal(lastAnswer('table'), null)
  const older = askAnswer()
  const newer = askAnswer()
  keepAnswer('table', 'new', newer)
  keepAnswer('table', 'old', older)
  assert.equal(lastAnswer('table'), 'new')
  keepAnswer('table', 'corrected', newer)
  assert.equal(lastAnswer('table'), 'corrected')
  assert.equal(lastAnswer('other'), null)
  keepAnswer('table', null, askAnswer())
  assert.equal(lastAnswer('table'), null)
})

test('a changed session drops every answer, and those asked before it never come back', () => {
  keepAnswer('table', 'mine', askAnswer())
  const inFlight = askAnswer()
  forgetAnswers()
  assert.equal(lastAnswer('table'), null)
  keepAnswer('table', 'mine again', inFlight)
  keepAnswer('never seen before', 'mine', inFlight)
  assert.equal(lastAnswer('table'), null)
  assert.equal(lastAnswer('never seen before'), null)
  keepAnswer('table', 'yours', askAnswer())
  assert.equal(lastAnswer('table'), 'yours')
})
