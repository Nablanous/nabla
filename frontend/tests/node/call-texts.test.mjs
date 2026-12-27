// 호출이 많은 실행의 기록은 답의 앞부분만 들고 흐르는 말은 사건으로 보내지 않는다(lib/callTexts.js, D851) - 사람이 연 호출의 전문과 말만 읽어 끼우는가를 잰다. 서버의 몫은 tests/engine/test_run_record.py 와
// test_call_words.py 가 잰다(이은 줄을 읽은 것이 낱낱의 조각을 읽은 것과 같은가도 거기서 잰다).
import assert from 'node:assert/strict'
import { registerHooks } from 'node:module'
import test from 'node:test'

// 화면 없이 훅을 부른다 - 효과는 바로 돌고, 상태는 `settle()` 뒤에 다시 부르면 보인다
const react = `
  const cells = globalThis.cells
  const cell = make => { const at = cells.at++; if (!(at in cells)) cells[at] = make(); return cells[at] }
  export const useState = initial => { const c = cell(() => ({ value: initial })); return [c.value, value => { c.value = typeof value === 'function' ? value(c.value) : value }] }
  export const useRef = current => cell(() => ({ current }))
  export const useMemo = make => make()
  export const useCallback = fn => fn
  export const useSyncExternalStore = (subscribe, read) => read()
  export const useEffect = (run, deps) => { const c = cell(() => ({})); if (!c.deps || deps.some((d, i) => !Object.is(d, c.deps[i]))) { c.stop?.(); c.deps = deps; c.stop = run() } }
`
const api = 'export const api = { callTexts: (...asked) => globalThis.callTexts(...asked), callStream: (...asked) => globalThis.callTexts(...asked) }'
globalThis.cells = Object.assign([], { at: 0 })
const hooks = registerHooks({
  resolve(id, context, next) {
    const source = id === 'react' ? react : id.endsWith('/api.js') ? api : null
    return source ? { shortCircuit: true, url: 'data:text/javascript,' + encodeURIComponent(source) } : next(id, context)
  },
})
const { moreOf, useOwnWords, useWholeCall, useWholeCalls, withTexts } = await import('../../src/lib/callTexts.js')
hooks.deregister()

const cut = (node, folder) => ({ node, iteration: 1, prompt_composed: '', output_raw: 'The begin', texts: { folder, cut: ['prompt', 'output'] } })
const settle = () => new Promise((wake) => setTimeout(wake, 0))
function mount(hook, answer) {
  const asked = []
  globalThis.cells.length = 0
  globalThis.callTexts = async (...args) => { asked.push(args); return answer(...args) }
  return { asked, draw: (...args) => { globalThis.cells.at = 0; return hook(...args) } }
}

test('a record that kept only the beginning takes the texts it left out', () => {
  const record = cut('w#1', '0001_w_1')
  assert.equal(withTexts(record, null), record)
  assert.equal(withTexts(record, new Map([['other', { prompt: 'p', output: 'o' }]])), record)
  assert.deepEqual(withTexts(record, new Map([['0001_w_1', { prompt: 'Do it', output: 'The beginning and the end' }]])),
    { node: 'w#1', iteration: 1, prompt_composed: 'Do it', output_raw: 'The beginning and the end', texts: { folder: '0001_w_1' } })
  const whole = { node: 'w#1', output_raw: 'All of it', texts: { folder: '0001_w_1' } }
  assert.equal(withTexts(whole, new Map([['0001_w_1', { prompt: '', output: '' }]])), whole)
})

test('the open call is read once, and its beginning stands until then', async () => {
  const { asked, draw } = mount(useWholeCall, async () => ({ prompt: 'Do it', output: 'All of it' }))
  const record = cut('w#1', '0001_w_1')
  assert.equal(draw(record, 'run').output_raw, 'The begin')
  await settle()
  assert.equal(draw(record, 'run').output_raw, 'All of it')
  await settle()
  draw(record, 'run')
  assert.deepEqual(asked, [['run', '0001_w_1']])
})

test('nothing is asked for a record that is whole, and a refusal leaves the beginning', async () => {
  const quiet = mount(useWholeCall, async () => { throw Error('gone') })
  for (const record of [undefined, { node: 'w', output_raw: 'x' }, { node: 'w', output_raw: 'x', texts: { folder: 'f' } }]) assert.equal(quiet.draw(record, 'run'), record)
  assert.equal(quiet.draw(cut('w#1', 'f'), null).output_raw, 'The begin')
  await settle()
  assert.deepEqual(quiet.asked, [])
  const refused = mount(useWholeCall, async () => { throw Error('gone') })
  refused.draw(cut('w#1', 'f'), 'run')
  await settle()
  assert.equal(refused.draw(cut('w#1', 'f'), 'run').output_raw, 'The begin')
  assert.equal(refused.asked.length, 1)
})

test('only the calls of the open step are read', async () => {
  const { asked, draw } = mount(useWholeCalls, async (run, folder) => ({ prompt: '', output: `All of ${folder}` }))
  const runDetail = { run_id: 'run', node_executions: [cut('w#1', 'a'), cut('w#2', 'b'), { ...cut('w#1', 'c'), iteration: 2 }] }
  assert.equal(draw(runDetail, 'w#1', 'run'), runDetail)
  await settle()
  assert.deepEqual(draw(runDetail, 'w#1', 'run').node_executions.map((record) => record.output_raw), ['All of a', 'The begin', 'All of c'])
  assert.deepEqual(asked, [['run', 'a'], ['run', 'c']])
})

// ── 말을 따로 둔 호출 ──
const say = (text) => ({ kind: 'say', text })
/** 도는 호출 하나의 서버 - `rows` 를 시험이 키우고, 물은 자리(`since`)를 `asked` 에 남긴다. 끝난 호출은 물은 자리와 상관없이 전부를 준다 */
const speaker = (rows = [], done = false) => {
  const at = { rows, done, asked: [] }
  at.read = async (folder, since) => { at.asked.push(since); return { stream: structuredClone(at.done ? at.rows : at.rows.slice(since)), done: at.done } }
  return at
}

test('the words of a running call are read from the last row on, for that row still grows', async () => {
  const call = { folder: '0001_w_1', node: 'w#1', iteration: 2 }
  const kept = new Map()
  const texts = () => kept.get(call.folder).rows.map((row) => row.text)
  const server = speaker([say('I look')])
  await moreOf(server.read, call, kept)
  assert.deepEqual(kept.get(call.folder), { rows: [{ event: 'node_output', node: 'w#1', iteration: 2, kind: 'say', text: 'I look' }], done: false })
  server.rows.push(say(' fir'))
  await moreOf(server.read, call, kept)
  server.rows[1].text = ' first. Then'
  server.rows.push({ kind: 'tool', tool: 'Read', call_id: 'c1' })
  await moreOf(server.read, call, kept)
  assert.deepEqual(texts(), ['I look', ' first. Then', undefined])
  // 끝난 호출은 파일에서 전부를 준다 - 답만 말한 호출은 그 답 한 줄이라 앞서 받은 것보다 짧을 수 있다
  Object.assign(server, { rows: [say('All of it')], done: true })
  await moreOf(server.read, call, kept)
  assert.deepEqual([texts(), kept.get(call.folder).done], [['All of it'], true])
  await moreOf(server.read, call, kept)
  assert.deepEqual(server.asked, [0, 0, 1, 2])                       // 끝난 뒤에는 더 묻지 않는다
})

test('only the opened session reads its words, and a session whose words are in the events reads nothing', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const turn = () => new Promise((wake) => setImmediate(wake))
  const servers = { a1: speaker([say('Again. ')]), a2: speaker([say('Now ')]), b: speaker([say('Not opened')]) }
  const start = (node, stream, iteration = 1) => ({ event: 'node_start', node, iteration, stream })
  const events = [start('w#1', 'a1'), { event: 'node_end', node: 'w#1', iteration: 1 }, start('w#2', 'b'), start('w#1', 'a2', 2)]
  const { asked, draw } = mount(useOwnWords, (run, folder, since) => servers[folder].read(folder, since))
  servers.a1.done = true
  assert.deepEqual(draw(events, 'w#1', 'run').map((ev) => ev.event), ['node_start', 'node_end', 'node_start'])       // 받기 전에도 그 단계의 사건은 선다
  await turn()
  const said = (list) => list.filter((ev) => ev.event === 'node_output').map(({ node, iteration, text }) => [node, iteration, text])
  assert.deepEqual(said(draw(events, 'w#1', 'run')), [['w#1', 1, 'Again. '], ['w#1', 2, 'Now ']])
  servers.a2.rows.push(say('and then'))
  t.mock.timers.tick(1000)
  await turn()
  assert.deepEqual(said(draw(events, 'w#1', 'run')), [['w#1', 1, 'Again. '], ['w#1', 2, 'Now '], ['w#1', 2, 'and then']])
  servers.a2.done = true
  for (let again = 0; again < 4; again += 1) { t.mock.timers.tick(1000); await turn(); draw(events, 'w#1', 'run') }
  const settled = asked.length
  for (let again = 0; again < 3; again += 1) { t.mock.timers.tick(1000); await turn(); draw(events, 'w#1', 'run') }
  assert.equal(asked.length, settled)                                // 모두 끝났으면 더 묻지 않는다
  assert.ok(asked.every(([run, folder]) => run === 'run' && folder !== 'b') && asked.filter(([, folder]) => folder === 'a1').length === 1)
  // 작은 실행의 단계 - 말이 사건에 있다
  const usual = mount(useOwnWords, async () => { throw Error('nothing to ask') })
  assert.equal(usual.draw([{ event: 'node_start', node: 'w', iteration: 1 }, { event: 'node_output', node: 'w', iteration: 1, ...say('Hi') }], 'w', 'run'), null)
  assert.equal(usual.draw(events, 'w#1', null), null)
  assert.deepEqual(usual.asked, [])
})
