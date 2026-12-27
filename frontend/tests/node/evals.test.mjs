// 평가 화면의 순수 함수(D806) - 문제와 답을 읽는 글, 편집기의 줄, 시험 결과의 말.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { evalRules, sharedPoints, taskAnswer } from '../../src/lib/evalRules.js'
import { blankTask, regraded, taskDefs, taskRow } from '../../src/lib/evalTasks.js'
import { appliedLine, applyLabel, missedAnswers, testLines, testNote, testWords } from '../../src/lib/evalTests.js'

const TASKS = [
  { id: 'sum', task: 'What is 17 + 25?\nAnswer with one number', source: 'By hand', check: { kind: 'number', equals: 42 } },
  { id: 'root', task: 'The square root of 2', check: { kind: 'number', equals: 1.414, within: 0.001 } },
  { id: 'capital', task: 'The capital of France', check: { kind: 'text', equals: ['Paris', 'City of  Paris'] } },
  { id: 'primes', task: 'Give three primes', check: { kind: 'tool', tool: 'prime-check', answer_as: 'numbers', given: { least: 3 }, expect: true } },
  { id: 'reply', task: 'Answer this email', check: { kind: 'points', points: ['Names the refund date', 'Is polite'] } },
  { id: 'open', task: 'Explain the plan' },
]

test('every way to grade a task says what the answer has to be', () => {
  assert.deepEqual(TASKS.map((task) => taskAnswer(task)), [
    { name: 'Answer', text: '42' }, { name: 'Answer', text: '1.414 ± 0.001' }, { name: 'Answer', text: 'Paris or City of  Paris' },
    { name: 'Tool checks', text: 'prime-check gives true' }, { name: 'Model checks', text: 'Names the refund date\nIs polite' }, null,
  ])
  const criteria = [{ id: 'a', description: 'Every step has an owner' }, { id: 'b', description: '' }]
  assert.deepEqual(taskAnswer(TASKS[5], sharedPoints({ criteria })), { name: 'Model checks', text: 'Every step has an owner' })
})

test('the text a person approves leaves nothing out', () => {
  const { title, rows } = evalRules({ kind: 'tasks', tasks: TASKS.slice(0, 2) })
  assert.equal(title, 'Tasks')
  assert.deepEqual(rows.map((row) => row.text), ['What is 17 + 25?\nAnswer with one number\nAnswer: 42\nSource: By hand', 'The square root of 2\nAnswer: 1.414 ± 0.001'])
  assert.deepEqual(evalRules({ kind: 'tasks' }).rows, [])
})

test('tasks nobody touched are saved as they were', () => {
  assert.deepEqual(taskDefs(TASKS.map((task) => taskRow(task))), TASKS)
  assert.equal(taskRow(TASKS[5], true).way, 'shared')
  assert.deepEqual(taskDefs([taskRow(TASKS[5], true)]), [TASKS[5]])
  assert.equal(blankTask(true).way, 'shared')
})

test('a changed grading is written anew, and new tasks get free ids', () => {
  const [sum, , capital, primes] = TASKS.map((task) => taskRow(task))
  assert.equal(capital.answer, 'Paris\nCity of Paris')
  const rows = [
    regraded(sum, { answer: ' 43 ', within: '0.5' }), regraded(capital, { answer: 'Paris\n\n  Lutetia ' }), regraded(primes, { way: 'points', answer: 'All are prime' }),
    { ...blankTask(), id: 'task_1', task: 'Kept' }, { ...blankTask(), task: 'New', answer: 'yes' }, { ...blankTask(), task: 'Newer' },
  ]
  assert.deepEqual(taskDefs(rows).map(({ id, check }) => [id, check]), [
    ['sum', { kind: 'number', equals: 43, within: 0.5 }], ['capital', { kind: 'text', equals: ['Paris', 'Lutetia'] }], ['primes', { kind: 'points', points: ['All are prime'] }],
    ['task_1', undefined], ['task_2', { kind: 'text', equals: ['yes'] }], ['task_3', undefined],
  ])
})

test('a number that is not one, or that lost digits on the way, is not saved', () => {
  const number = (answer, within = '') => taskDefs([{ ...blankTask(), way: 'number', answer, within }])
  assert.throws(() => number('about 3'), /valid number/)
  assert.throws(() => number('3', 'a bit'), /valid number/)
  assert.throws(() => number('12345678901234567891'), /loses digits/)
  assert.deepEqual(number('9007199254740991')[0].check, { kind: 'number', equals: 9007199254740991 })
  assert.deepEqual(number('1e30', '1e27')[0].check, { kind: 'number', equals: 1e30, within: 1e27 })
  assert.throws(() => taskDefs([taskRow({ id: 'big', task: 'x', check: { kind: 'tool', tool: 't', answer_as: 'n', expect: [12345678901234567891] } })]), /loses digits/)       // eslint-disable-line no-loss-of-precision
})

const setups = [
  { key: 's1', title: 'Its own setup', harness: 'Claude Code', entry: 'claude-code', model: null, effort: 'medium' },
  { key: 's2', title: 'On Codex', harness: 'Codex', entry: 'codex', model: 'gpt-6.3-astra', effort: 'high' },
]
const models = [{ id: 'codex', submodel_labels: { 'gpt-6.3-astra': 'GPT-6.3 Astra' } }]
const result = (pick, more = {}) => ({ setups: [{ key: 's1', right: 1, graded: 2 }, { key: 's2', right: 2, graded: 2 }], pick, notes: [{ kind: 'few', text: 'Only 2 tasks' }], ...more })

test('a row says how the agent did as it was, or that the test still runs', () => {
  const run = { created_at: new Date().toISOString(), setups: [{ right: 7, graded: 10 }, { right: 9, graded: 10 }] }
  assert.equal(testNote({ ...run, done: true }), '7 of 10 right · just now')
  assert.equal(testNote({ ...run, done: true, setups: [{ right: 0, graded: 0 }] }), 'Nothing graded · just now')
  assert.equal(testNote({ ...run, done: false, running: true, setups: [{}] }), 'Working · just now')
  assert.equal(testNote({ ...run, done: false, running: false, setups: [{}] }), 'Not finished · just now')
})

test('a setup is recommended only when the difference is not chance', () => {
  const better = { setups, result: result({ key: 's2', because: 'better', why: ['Right on 2 of 2 answers', 'A clear difference'] }) }
  assert.deepEqual(testLines(better, models).map(({ title, runsOn, share, best }) => [title, runsOn, share, best]),
    [['Its own setup', 'Claude Code · Medium', '1 of 2 right', false], ['On Codex', 'GPT-6.3 Astra · High', '2 of 2 right', true]])
  assert.deepEqual(testWords(better), ['A clear difference', 'Only 2 tasks'])
  const chance = { setups, result: result({ key: 's1', because: 'chance', why: ['Right on 1 of 2 answers', 'May be chance'] }) }
  assert.ok(testLines(chance).every(({ best }) => !best))
  const open = { setups, result: { setups: [{ key: 's1', right: 0, graded: 0 }, { key: 's2', right: 1, graded: 1 }], pick: null, notes: [] } }
  assert.deepEqual([testLines(open).map(({ share }) => share), testWords(open)], [['Nothing graded', '1 of 1 right'], []])
})

test('missed answers stand under their task', () => {
  const rows = [
    { piece: 'p1', case: 'sum', setup: 's1', state: 'wrong', got: '41', reason: 'expected 42' }, { piece: 'p2', case: 'sum', setup: 's2', state: 'right', got: '42', reason: '' },
    { piece: 'p3', case: 'root', setup: 's1', state: 'right', got: '1.414', reason: '' }, { piece: 'p4', case: 'root', setup: 's2', state: 'lost', got: '', reason: 'usage limit' },
  ]
  assert.deepEqual(missedAnswers({ tasks: TASKS.slice(0, 3), setups, rows }), [
    { id: 'sum', task: 'What is 17 + 25?', lines: [{ key: 'p1', setup: 'Its own setup', word: 'Wrong', notes: ['Answered 41', 'Expected 42'] }] },
    { id: 'root', task: 'The square root of 2', lines: [{ key: 'p4', setup: 'On Codex', word: 'No answer', notes: ['Usage limit'] }] },
  ])
})

test('the button names what it does, and the line after it what it did', () => {
  assert.equal(applyLabel({ setups, use: null }), null)
  assert.equal(applyLabel({ setups, use: { setup: 's2', how: 'change' } }), 'Use this setup')
  assert.equal(applyLabel({ setups, use: { setup: 's2', how: 'copy' } }), 'New agent on Codex')
  assert.equal(appliedLine({ setups, used: null }), null)
  assert.equal(appliedLine({ setups, used: { setup: 's2', how: 'change', name: 'Tutor', left_out: [] } }, models), 'Changed to GPT-6.3 Astra · High')
  assert.equal(appliedLine({ setups, used: { setup: 's2', how: 'copy', name: 'Tutor (Codex)', left_out: ['notes', 'files'] } }), 'Created Tutor (Codex) without notes, files')
})
