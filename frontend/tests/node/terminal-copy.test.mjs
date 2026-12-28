// 터미널 속 프로그램이 찍는 복사 열(OSC 52)에서 글을 꺼내는 규칙
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { programCopy } from '../../src/lib/terminalCopy.js'

const encoded = (text) => Buffer.from(text).toString('base64')

test('a program copies any text to any of the places it may name', () => {
  assert.equal(programCopy(`c;${encoded('hello')}`), 'hello')
  assert.equal(programCopy(`;${encoded('한글 👋\n둘째 줄')}`), '한글 👋\n둘째 줄')
  assert.equal(programCopy(`pc;${encoded('both')}`), 'both')
})

test('a question is no copy, and neither is what cannot be read', () => {
  for (const data of ['c;?', 'c;', 'c', '', `0;${encoded('a cut buffer')}`, `x;${encoded('no such place')}`, 'c;not base64!', 'c;/w=='])
    assert.equal(programCopy(data), null, data)
})

test('a long row of place letters is read once', () => {
  const started = performance.now()
  assert.equal(programCopy(`${'c'.repeat(300_000)}x;${encoded('no such place')}`), null)
  assert.equal(programCopy(`${'0'.repeat(300_000)};${encoded('no place')}`), null)
  assert.equal(programCopy(`${'c'.repeat(300_000)};${encoded('hello')}`), 'hello')
  assert.ok(performance.now() - started < 2_000)
})
