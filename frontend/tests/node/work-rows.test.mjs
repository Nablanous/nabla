// 한 일의 줄(lib/workRows.js, D790) - 도구 호출이 사람 말로 어떻게 서는가, 둘러본 일이 어떻게 모이는가, 하위 에이전트의 일이 어디에 서는가를 잰다.
import assert from 'node:assert/strict'
import test, { describe } from 'node:test'
import { transcriptOf } from '../../src/lib/cliTranscript.js'
import { nowText, rowText, workBlocks, workRows } from '../../src/lib/workRows.js'

const T0 = Date.parse('2026-12-23T01:00:00Z')
const at = (s) => new Date(T0 + s * 1000).toISOString()
const out = (s, kind, extra) => ({ event: 'node_output', node: 'n', iteration: 1, ts: at(s), kind, ...extra })
const call = (id, tool, extra = {}, s = 1) => out(s, extra.kind || 'tool', { tool, call_id: id, target: '', ...extra })
const done = (id, extra = {}, s = 2) => out(s, 'result', { call_id: id, ok: true, text: '', ...extra })
const rows = (events, live = false) => workRows(transcriptOf(events), { live })
const said = (row) => [row.verb, row.target, row.code, row.result].filter(Boolean).join(' | ')

describe('one row for each thing done', () => {
  const table = [
    ['a file is named without its folder', [call('1', 'Read', { target: 'src/lib/api.js' }), done('1')], 'Read | api.js'],
    ['a name many folders have keeps its folder', [call('1', 'Read', { target: 'C:\\app\\billing\\index.ts' }), done('1')], 'Read | billing/index.ts'],
    ['several files are counted', [call('1', 'patch', { kind: 'write', target: 'a.py, b.py' }), done('1')], 'Edited | 2 files'],
    ['a search says what for', [call('1', 'Grep', { target: 'TODO' }), done('1')], 'Searched for | TODO'],
    ['a page loses its protocol', [call('1', 'WebFetch', { target: 'https://www.example.com/a/' }), done('1')], 'Opened | example.com/a'],
    ['a command shows itself without its shell', [call('1', 'shell', { target: 'bash -lc "npm test"' }), done('1')], 'Ran | npm test'],
    ['a described command leads with the description', [call('1', 'Bash', { target: 'npm test', desc: 'Run the tests' }), done('1')], 'Run the tests | npm test'],
    ['an edit counts its lines', [call('1', 'Edit', { kind: 'write', target: 'a.md', added: 18, removed: 6 }), done('1')], 'Edited | a.md | +18 −6'],
    ['only what changed is counted', [call('1', 'Write', { kind: 'write', target: 'a.md', added: 3, removed: 0 }), done('1')], 'Wrote | a.md | +3'],
    ['a plan says how far it is', [call('1', 'update_plan'), done('1', { text: '✔ One\n✔ Two\n□ Three' })], 'Updated the plan | 2 of 3'],
    ['an app’s tool goes by its own name', [call('1', 'mcp__cad__create_new_sketch', { target: 'top plane' }), done('1')], 'Create new sketch | top plane'],
    ['a failure says so', [call('1', 'Bash', { target: 'npm test' }), done('1', { ok: false })], 'Ran | npm test | Failed'],
    ['a subagent goes by its name and task', [call('1', 'Task', { agent: 'code-reviewer', desc: 'Check the merge', target: 'Read the…' }), done('1')], 'Code reviewer | Check the merge'],
  ]
  for (const [name, events, want] of table) test(name, () => assert.deepEqual(rows(events).map(said), [want]))

  test('what runs now is said as it happens, and only while the round is live', () => {
    const events = [call('1', 'Read', { target: 'a.md' }), done('1'), call('2', 'Bash', { target: 'npm test' }, 3)]
    assert.deepEqual(rows(events, true).map((r) => [said(r), r.live]), [['Read | a.md', false], ['Running | npm test', true]])
    assert.deepEqual(rows(events).map((r) => [said(r), r.live, r.state]), [['Read | a.md', false, 'ok'], ['Ran | npm test', false, 'none']])
    assert.equal(rows(events, true)[1].startedAt, T0 + 3000)
  })

  test('without call ids only the last call can be running', () => {
    const events = [out(1, 'tool', { tool: 'Read', target: 'a' }), out(2, 'tool', { tool: 'Read', target: 'b' })]
    assert.deepEqual(rows(events, true).map((r) => r.live), [false, true])
  })

  test('empty thoughts are no row, and the time of a command is kept', () => {
    assert.deepEqual(rows([out(1, 'think', { text: '' })]), [])
    const [row] = rows([call('1', 'Bash', { target: 'x' }, 1), done('1', {}, 49)])
    assert.equal(row.seconds, 48)
    assert.equal(rows([call('1', 'Read', { target: 'x' }, 1), done('1', {}, 9)])[0].seconds, null, 'reading a file has no time worth telling')
  })
})

describe('looking around is one line', () => {
  const read = (id) => [call(id, 'Read', { target: `${id}.md` }), done(id)]
  const blocks = (events, live) => workBlocks(rows(events, live)).map((b) => (b.kind === 'looks' ? `${b.verb} (${b.rows.length})` : said(b)))
  test('reads and searches in a row are counted together', () => {
    assert.deepEqual(blocks([...read('a'), ...read('b'), call('s', 'Grep', { target: 'x' }), done('s'), call('w', 'WebSearch', { target: 'q' }), done('w')]),
      ['Read 2 files, searched 1 time, searched the web (4)'])
  })
  test('one read stays itself; work in between and failures stay apart', () => {
    assert.deepEqual(blocks([...read('a'), call('b', 'Bash', { target: 'ls' }), done('b'), ...read('c'), ...read('d'), call('e', 'Read', { target: 'gone.md' }), done('e', { ok: false })]),
      ['Read | a.md', 'Ran | ls', 'Read 2 files (2)', 'Read | gone.md | Failed'])
  })
  test('what is being read now is not folded away', () => {
    assert.deepEqual(blocks([...read('a'), ...read('b'), call('c', 'Read', { target: 'c.md' })], true), ['Read 2 files (2)', 'Reading | c.md'])
  })
})

describe('a subagent keeps its own record', () => {
  const task = call('t', 'Task', { agent: 'Explore', desc: 'Find the config', task: 'Look through src and name the file.' })
  const inside = (id, tool, extra, s = 2) => ({ ...call(id, tool, extra, s), parent_id: 't' })
  test('its tools stand inside the call that started it', () => {
    const [row, after, ...rest] = rows([task, inside('g', 'Grep', { target: 'config' }), { ...done('g', {}, 3), parent_id: 't' }, { ...out(4, 'say', { text: 'It is app.toml.' }), parent_id: 't' },
      done('t', { text: 'It is app.toml.' }, 5), call('r', 'Read', { target: 'app.toml' }, 6)])
    assert.deepEqual([said(row), said(after), rest], ['Explore | Find the config', 'Read | app.toml', []])
    assert.deepEqual([row.entry.task, row.seconds], ['Look through src and name the file.', 4])
    assert.deepEqual(workRows(row.entry.inner).map(rowText), ['Searched for config', 'It is app.toml.'])
  })
  test('a subagent of a subagent stands one level deeper, and the last thing done moves every level', () => {
    const events = [task, inside('t2', 'Task', { agent: 'helper', desc: 'Read one file' }), { ...call('x', 'Read', { target: 'deep.md' }, 3), parent_id: 't2' }]
    const before = rows(events, true)
    assert.deepEqual(workRows(before[0].entry.inner[0].inner, { live: true }).map(rowText), ['Reading deep.md'])
    const after = rows([...events, { ...done('x', {}, 4), parent_id: 't2' }], true)
    assert.deepEqual(workRows(after[0].entry.inner[0].inner, { live: true }).map(rowText), ['Read deep.md'])
  })
  test('the end of something left running in the background finds its call without saying whose it is', () => {
    const [row, ...rest] = rows([task, inside('b', 'Bash', { target: 'npm run build' }), done('b', { text: 'Build finished' }, 9)])
    assert.equal(rest.length, 0)
    assert.equal(row.entry.inner[0].result.text, 'Build finished')
  })
  test('a line of an unknown subagent is still shown', () => {
    assert.deepEqual(rows([{ ...call('x', 'Read', { target: 'a.md' }), parent_id: 'gone' }, { ...done('x'), parent_id: 'gone' }]).map(said), ['Read | a.md'])
  })
})

test('the line about now is the running call, else the last thing said', () => {
  assert.equal(nowText(rows([call('1', 'Read', { target: 'a.md' }), out(2, 'think', { text: 'Two sources\nare enough.' })], true)), 'Reading a.md')
  assert.equal(nowText(rows([call('1', 'Read', { target: 'a.md' }), done('1'), out(3, 'think', { text: 'Two sources\nare enough.' })], true)), 'Two sources')
  assert.equal(nowText([]), '')
})
