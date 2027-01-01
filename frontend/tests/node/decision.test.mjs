import { test } from 'node:test'
import assert from 'node:assert/strict'
import { decisionBody, decisionDraft, decisionProblems } from '../../src/features/studio/decision.js'

for (const [type, options, expect] of [
  ['predicate', [], false],
  ['choice', ['false', 'null'], 'false'],
  ['score', ['Low', 'High'], 0],
  ['score', ['Low', 'High'], 0.55],
  ['score', ['Low', 'High'], null],
]) {
  test(`editing a ${type} preserves ${JSON.stringify(expect)}`, () => {
    const saved = { type, provider: 'sample', model: 'selected', question: 'Is it a bug?', options,
      threshold: 0.875, examples: [{ input: 'Feature request', expect }] }
    const draft = decisionDraft(saved)
    assert.deepEqual(decisionProblems(draft), {})
    assert.deepEqual(decisionBody(draft), saved)
    assert.ok(decisionProblems({ ...draft, percent: '' }).percent)
    assert.ok(decisionProblems({ ...draft, examples: [{ input: 'Feature request' }] }).examples)
  })
}

test('rejects invalid lists and scores outside the zero-based range', () => {
  const draft = { ...decisionDraft(), type: 'score', options: 'Low\nHigh', examples: [{ input: 'Issue', expect: 2 }] }
  assert.ok(decisionProblems(draft).examples)
  assert.ok(decisionProblems({ ...draft, options: 'Low\n Low ' }).options)
  assert.ok(decisionProblems({ ...draft, type: 'choice', options: 'Low' }).options)
})
