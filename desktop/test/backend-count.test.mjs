// 끝내기 · 업데이트 앞의 셈(`backend.js` 의 countWork, R2 P1) — 세 조회(서버 run · 터미널 · 채팅 엔진의 차례)의 `Promise.allSettled` 결과를 도는 일로 읽는다.
// 엔진의 차례는 위임 Task · 터미널 대화가 엔진에서 도는 것이라 run 목록에 없다. 엔진이 답하지 않은 503 · 504 는 "도는 차례 없음" 이 아니라 모름이다.
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { test } from 'node:test'

const require = createRequire(import.meta.url)
const { tailSince, countWork, engineTurnKey, runsLeft, endProcess } = require('../src/backend.js')

for (const phase of ['signal', 'probe']) {
  test(`ending an earlier backend only treats ESRCH during ${phase} as success`, async (t) => {
    let cause
    t.mock.method(process, 'kill', (pid, signal) => {
      assert.equal(pid, 42)
      if (phase === 'probe' && signal !== 0) return true
      throw cause
    })
    cause = Object.assign(new Error('gone'), { code: 'ESRCH' })
    assert.equal(await endProcess(42), true)
    for (const code of ['EPERM', 'EINVAL']) {
      cause = Object.assign(new Error('denied'), { code })
      await assert.rejects(endProcess(42), (err) => err.cause === cause && err.message.includes(code))
    }
  })
}

const ok = (json, status = 200) => ({ status: 'fulfilled', value: { status, json } })
const failed = (message = 'ECONNREFUSED') => ({ status: 'rejected', reason: new Error(message) })
const RUNS = ok({ runs: [{ run_id: 'r1', source: 'web' }, { run_id: 'c1', source: 'cli' }] })
const TERMINALS = ok({ terminals: [{ id: 't1' }] })

test('engine turns are counted next to runs and terminals, keyed by thread and run', () => {
  const turns = ok({ engine: 'on', threads: [
    { threadId: 'thread-a', engine: { status: 'running', activeRunId: 'run-1', latestRunId: 'run-1' } },
    { threadId: 'thread-b', engine: { status: 'waiting', activeRunId: null, latestRunId: 'run-7' } },
  ] })
  const work = countWork([RUNS, TERMINALS, turns])
  assert.deepEqual(work, { serverRuns: ['r1'], cliRuns: 1, terminals: 1, terminalIds: ['t1'], engineTurns: ['thread-a#run-1', 'thread-b#run-7'],
    enginePauses: [], engineUnchecked: 1, unknown: [] })  // 켜진 엔진이 확인하지 못한 수를 말하지 않으면 하나로 본다
  assert.equal(engineTurnKey({ threadId: 'x', engine: {} }), 'x#')
})

// D903 - 다시 뜬 뒤 스스로 이어진다고 엔진이 말한 대화는 끊길 차례가 아니다. 말하지 않거나 다른 값이면 끊길 차례로 센다
test('a chat the engine says goes on after a restart is counted apart from the turns that would be cut', () => {
  const row = (id, resumes) => ({ threadId: id, engine: { status: 'running', activeRunId: `run-${id}`, ...(resumes === undefined ? {} : { resumes }) } })
  const work = countWork([RUNS, TERMINALS, ok({ engine: 'on', unchecked: 0,
    threads: [row('a', true), row('b', false), row('c'), row('d', 'yes'), row('e', true)] })])
  assert.deepEqual(work.enginePauses, ['a#run-a', 'e#run-e'])
  assert.deepEqual(work.engineTurns, ['b#run-b', 'c#run-c', 'd#run-d'])
})

test('an engine that is off has no turns and is known', () => {
  const work = countWork([RUNS, TERMINALS, ok({ engine: 'off', threads: [] })])
  assert.deepEqual([work.engineTurns, work.unknown], [[], []])
})

test('an engine that did not answer is unknown, not idle', () => {
  for (const engine of [ok({ error: { code: 'engine_unreachable' } }, 503), ok({ error: { code: 'engine_timeout' } }, 504), failed('aborted'),
    ok({ engine: 'on' })]) {
    const work = countWork([RUNS, TERMINALS, engine])
    assert.deepEqual(work.unknown, ['engine'])
    assert.deepEqual(work.engineTurns, [])
  }
})

// D659 7 - 백엔드가 확인하지 못한 엔진의 차례(Chat 탭에서 직접 연 대화 · 묶음 밖)는 그 수 그대로 싣는다. 0 은 "물었고 남은 것이 없다" 일 때만이다
test('the turns the backend could not check are carried as a count, and only an engine that is off has none', () => {
  const said = (json) => countWork([RUNS, TERMINALS, ok(json)]).engineUnchecked
  assert.equal(said({ engine: 'on', threads: [], unchecked: 2 }), 2)
  assert.equal(said({ engine: 'on', threads: [], unchecked: 0 }), 0)
  for (const odd of [undefined, -1, 1.5, '3', null]) assert.equal(said({ engine: 'on', threads: [], unchecked: odd }), 1)
  assert.equal(said({ engine: 'off', threads: [] }), 0)
  assert.equal(countWork([RUNS, TERMINALS, failed()]).engineUnchecked, 0)   // 묻지 못한 엔진은 수가 아니라 `unknown` 이다
})

// R6-C 5 - 이 앱이 끝내지 않는 엔진(상주판)이 꺼져 있으면 백엔드는 `unowned` 로 답한다: 끊길 차례가 없고 모름도 아니다(업데이트를 막지 않는다).
// 감독하는 엔진이 답하지 않은 것(503 · 504)은 그대로 모름이다
test('a stopped resident engine the app does not own is known and carries no turns', () => {
  const work = countWork([RUNS, TERMINALS, ok({ engine: 'unowned', threads: [{ threadId: 'stray', engine: { activeRunId: 'run-9' } }], unchecked: 3 })])
  assert.deepEqual([work.engineTurns, work.engineUnchecked, work.unknown], [[], 0, []])
  assert.deepEqual(countWork([RUNS, TERMINALS, ok({ error: { code: 'engine_unreachable' } }, 503)]).unknown, ['engine'])
})

test('only when every query fails does the count throw', () => {
  assert.throws(() => countWork([failed('runs down'), failed(), failed()]), /runs down/)
  assert.deepEqual(countWork([failed(), failed(), ok({ engine: 'on', threads: [] })]).unknown, ['runs', 'terminals'])
})

// R7-A F7 - 멈춤의 확인은 200 과 진짜 runs 목록뿐이다. 목록 없는 HTTP 오류를 빈 목록으로 읽으면 멈추지 않은 run 을 멈췄다고 말했다
test('a stop is confirmed only by a successful reply with a real runs list', () => {
  assert.equal(runsLeft({ status: 200, json: { runs: [] } }, ['r1']), 0)
  assert.equal(runsLeft({ status: 200, json: { runs: [{ run_id: 'r1' }, { run_id: 'x' }] } }, ['r1']), 1)
  assert.equal(runsLeft({ status: 503, json: { error: { code: 'unavailable' } } }, ['r1']), null)
  assert.equal(runsLeft({ status: 500, json: null }, ['r1']), null)
  assert.equal(runsLeft({ status: 200, json: { runs: 'none' } }, ['r1']), null)
  assert.equal(runsLeft({ status: 200, json: {} }, ['r1']), null)
  assert.equal(runsLeft(undefined, ['r1']), null)
})

test('tailSince reads only the requested window after the launch offset', (t) => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'backend-tail-'))
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }))
  const file = path.join(dir, 'backend.log')
  fs.writeFileSync(file, 'x'.repeat(2_000_000) + 'abcdef')
  const read = t.mock.method(fs, 'readSync')
  assert.equal(tailSince(file, 2_000_002), 'cdef')
  assert.equal(tailSince(file, 0, 3), 'def')
  assert.equal(tailSince(file, 2_000_008), '')
  assert.deepEqual(read.mock.calls.map(c => c.arguments[3]), [4, 3, 0])
})
