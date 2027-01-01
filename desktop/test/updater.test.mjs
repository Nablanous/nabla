// 업데이트 코어(D148) — 상태 전이 · 확인 시점 · backoff · 두 단계 설치. electron 없이 가짜 의존성으로 잰다.
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { test } from 'node:test'

const require = createRequire(import.meta.url)
const core = require('../src/update-core.js')
const { transition, initialStatus, dueCheck, backoffMs, installUpdate } = core

const run = (events, start = initialStatus('1.0.0')) => events.reduce((s, ev) => transition(s, ev), start)

test('the seven states and the transitions between them', () => {
  assert.deepEqual(core.STATES, ['idle', 'checking', 'available', 'not-available', 'downloading', 'downloaded', 'error'])
  const seen = new Set()
  let s = initialStatus('1.0.0')
  const step = (ev) => { s = transition(s, ev); seen.add(s.status) }
  seen.add(s.status)
  step({ type: 'check' })
  step({ type: 'not-available', at: 1 })
  step({ type: 'check' })
  step({ type: 'available', version: '1.1.0', at: 2 })
  assert.equal(s.offered, '1.1.0')
  step({ type: 'download' })
  step({ type: 'progress', percent: 42.4 })
  assert.equal(s.progress, 42)
  step({ type: 'failure', phase: 'download', kind: 'benign', message: 'net::ERR_CONNECTION_RESET' })
  assert.equal(s.status, 'error')                         // 사람이 누른 다운로드의 실패는 늘 보인다
  step({ type: 'download' })                              // 받을 판이 있으면 오류에서 다시 받는다
  step({ type: 'downloaded', version: '1.1.0' })
  assert.deepEqual([...seen].sort(), [...core.STATES].sort())
})

test('a downloaded update stays put until it is installed', () => {
  const s = run([{ type: 'check' }, { type: 'available', version: '2.0.0' }, { type: 'download' }, { type: 'downloaded' }])
  assert.equal(s.status, 'downloaded')
  for (const ev of [{ type: 'check' }, { type: 'available', version: '9.9.9' }, { type: 'not-available' }]) {
    assert.equal(transition(s, ev), s)                    // 같은 객체 — 덮지 않았다
  }
  const cancelled = transition(s, { type: 'install-cancelled', message: 'stopped too slowly' })
  assert.equal(cancelled.status, 'downloaded')
  assert.equal(cancelled.error, 'stopped too slowly')
  const again = transition(cancelled, { type: 'install' })   // 다시 누르면 앞 사유를 지운다
  assert.equal(again.status, 'downloaded')
  assert.equal(again.error, null)
  assert.equal(transition(again, { type: 'install' }), again)
})

test('progress only changes the snapshot when the shown percent changes', () => {
  const s = run([{ type: 'check' }, { type: 'available', version: '1.1.0' }, { type: 'download' }, { type: 'progress', percent: 10.2 }])
  assert.equal(transition(s, { type: 'progress', percent: 10.4 }), s)
  assert.equal(transition(s, { type: 'progress', percent: 250 }).progress, 100)
  assert.equal(transition(s, { type: 'progress', percent: 'x' }).progress, 0)
})

test('a manual check that fails quietly still says why', () => {
  const manual = run([{ type: 'check' }, { type: 'failure', phase: 'check', kind: 'benign', manual: true, message: 'offline' }])
  assert.equal(manual.status, 'idle')
  assert.equal(manual.error, 'offline')
  assert.equal(transition(manual, { type: 'check' }).error, null)       // 다음 확인이 지운다
})

test('a benign check failure goes back to the state before the check; a fatal one shows', () => {
  const avail = run([{ type: 'check' }, { type: 'available', version: '1.1.0' }])
  const quiet = run([{ type: 'check' }, { type: 'failure', phase: 'check', kind: 'benign', message: '404' }], avail)
  assert.equal(quiet.status, 'available')
  assert.equal(quiet.offered, '1.1.0')
  const fromIdle = run([{ type: 'check' }, { type: 'failure', phase: 'check', kind: 'benign', at: 77 }])
  assert.equal(fromIdle.status, 'idle')
  assert.equal(fromIdle.error, null)                     // 자동 확인의 조용한 실패는 오류가 아니다
  assert.equal(fromIdle.failedAt, 77)                    // 다만 Settings 가 "못 닿았다" 고 말할 수 있게 시각은 남긴다
  assert.equal(run([{ type: 'check' }, { type: 'not-available', at: 80 }], fromIdle).failedAt, null)
  const loud = run([{ type: 'check' }, { type: 'failure', phase: 'check', kind: 'fatal', message: 'sha512 checksum mismatch' }])
  assert.equal(loud.status, 'error')
  assert.equal(loud.error, 'sha512 checksum mismatch')
})

test('focus and resume checks wait out the minimum interval; startup and the timer always check', () => {
  const t = 10_000_000
  for (const reason of ['startup', 'interval', 'manual']) assert.equal(dueCheck({ reason, now: t, lastCheckAt: t, status: 'idle' }), true)
  for (const reason of ['focus', 'resume']) {
    assert.equal(dueCheck({ reason, now: t, lastCheckAt: null, status: 'idle' }), true)
    assert.equal(dueCheck({ reason, now: t, lastCheckAt: t - core.MIN_FOCUS_INTERVAL_MS + 1, status: 'not-available' }), false)
    assert.equal(dueCheck({ reason, now: t, lastCheckAt: t - core.MIN_FOCUS_INTERVAL_MS, status: 'not-available' }), true)
  }
  for (const status of ['checking', 'downloading', 'downloaded']) assert.equal(dueCheck({ reason: 'manual', now: t, lastCheckAt: null, status }), false)
  assert.equal(core.CHECK_INTERVAL_MS, 4 * 60 * 60 * 1000)
})

test('retry backoff doubles from a minute and stops at thirty minutes', () => {
  assert.equal(backoffMs(0), 60_000)
  assert.equal(backoffMs(1), 120_000)
  assert.equal(backoffMs(4), 960_000)
  assert.equal(backoffMs(5), core.BACKOFF_CAP_MS)
  assert.equal(backoffMs(500), 30 * 60 * 1000)
  assert.equal(backoffMs(-3), 60_000)
})

// 두 단계 설치의 가짜 의존성 — 부른 순서를 적는다
const NONE = { serverRuns: [], cliRuns: 0, terminalIds: [], unknown: [] }
const work = (over) => ({ ...NONE, ...over })

function fakeDeps({ work: counted = NONE, countFails = false, alive = true, installer = true, runsStop = true, backendStops = true,
  portFreeAfter = 0 } = {}) {
  const calls = []
  let clock = 0
  let portChecks = 0
  const deps = {
    backendAlive: () => alive,
    busyWork: async () => {
      calls.push('busyWork')
      if (countFails) throw new Error('timed out')
      return counted
    },
    installerReady: () => installer,
    stopRuns: async (ids, waitMs) => { calls.push(`stopRuns:${ids.join(',')}:${waitMs}`); return runsStop },
    beginQuit: () => calls.push('beginQuit'),
    stopBackend: async (graceMs) => { calls.push(`stopBackend:${graceMs}`); return backendStops ? { code: 0 } : null },
    killTree: async () => { calls.push('killTree') },
    portFree: async () => { portChecks++; return portChecks > portFreeAfter },
    quitAndInstall: () => calls.push('quitAndInstall'),
    now: () => clock,
    sleep: async (ms) => { clock += ms },
  }
  return { deps, calls }
}

test('running work holds the install until the user has seen all of it', async () => {
  const busy = work({ serverRuns: ['r1'], cliRuns: 1, terminalIds: ['t1'] })
  let { deps, calls } = fakeDeps({ work: busy })
  let out = await installUpdate(deps)
  assert.equal(out.held, true)
  assert.deepEqual(out.work.serverRuns, ['r1'])
  assert.deepEqual(calls, ['busyWork'])                   // 아무것도 멈추지 않았다
  ;({ deps, calls } = fakeDeps({ work: busy }))
  out = await installUpdate(deps, { confirmed: { runs: ['r1'], terminals: [] } })
  assert.equal(out.held, true)                            // 본 목록에 없는 터미널이 열려 있다
  assert.deepEqual(calls, ['busyWork'])
  ;({ deps, calls } = fakeDeps({ work: busy }))
  out = await installUpdate(deps, { confirmed: { runs: ['r1'], terminals: ['t1'] } })
  assert.deepEqual(out, { ok: true })
  assert.ok(calls.includes('quitAndInstall'))
})

test('a count that fails or is partial cancels the install, unless the backend is already gone', async () => {
  let { deps, calls } = fakeDeps({ countFails: true })
  let out = await installUpdate(deps, { confirmed: { runs: [], terminals: [] } })
  assert.equal(out.ok, false)
  assert.match(out.reason, /could not check what is running/)
  assert.deepEqual(calls, ['busyWork'])                   // 멈추거나 끝내지 않았다
  ;({ deps, calls } = fakeDeps({ work: work({ unknown: ['terminals'] }) }))
  out = await installUpdate(deps, { confirmed: true })
  assert.equal(out.ok, false)
  assert.deepEqual(calls, ['busyWork'])
  ;({ deps, calls } = fakeDeps({ alive: false, countFails: true }))
  out = await installUpdate(deps)
  assert.deepEqual(out, { ok: true })                     // 멈출 백엔드가 없다(기동 실패 창의 설치)
  assert.ok(!calls.includes('busyWork'))
})

test('the window can only confirm the lists it showed, never everything at once', () => {
  assert.equal(core.seenList(true), false)
  assert.equal(core.seenList(null), false)
  assert.deepEqual(core.seenList({ runs: ['r1', 7, 'x'.repeat(201)], terminals: 't1' }), { runs: ['r1'], terminals: [], engine: [], unchecked: 0 })
  assert.deepEqual(core.seenList({}), { runs: [], terminals: [], engine: [], unchecked: 0 })
  // 사람이 본 "확인하지 못한 채팅 엔진의 차례" 수(D659 7) - 0 이상의 정수만, 상한 안으로
  assert.equal(core.seenList({ unchecked: 2 }).unchecked, 2)
  for (const odd of [-1, 1.5, '2', true, null]) assert.equal(core.seenList({ unchecked: odd }).unchecked, 0)
  assert.equal(core.seenList({ unchecked: 1e9 }).unchecked, 10_000)
  // 엔진의 차례 열쇠는 `<스레드>#<run>` 이고 run id 가 길 수 있다 - 그 칸만 600자까지
  const turn = `t#${'r'.repeat(500)}`
  assert.deepEqual(core.seenList({ engine: [turn, 'x'.repeat(601), 3] }), { runs: [], terminals: [], engine: [turn], unchecked: 0 })
})

// R2 P1 - 채팅 엔진에서 도는 차례(위임 Task · 터미널 대화)는 RunManager 핸들이 없어 run 목록에 없다. 셸은 그 차례를 멈추지 않으므로 본 목록에 든 차례만 끊는다.
test('a chat engine turn alone holds the install, and only a list that named it lets it go', async () => {
  const busy = work({ engineTurns: ['thread-a#run-1'] })
  let { deps, calls } = fakeDeps({ work: busy })
  let out = await installUpdate(deps)
  assert.equal(out.held, true)
  assert.deepEqual(calls, ['busyWork'])                   // 아무것도 끝내지 않았다
  ;({ deps, calls } = fakeDeps({ work: busy }))
  out = await installUpdate(deps, { confirmed: { runs: [], terminals: [], engine: ['thread-a#run-0'] } })
  assert.equal(out.held, true)                            // 같은 스레드의 앞 차례를 봤어도 지금 차례는 새 일이다
  ;({ deps, calls } = fakeDeps({ work: busy }))
  out = await installUpdate(deps, { confirmed: { runs: [], terminals: [], engine: ['thread-a#run-1'] } })
  assert.deepEqual(out, { ok: true })
  assert.equal(calls.filter((c) => c === 'busyWork').length, 2)
})

// D903 - 다시 뜬 뒤 스스로 이어지는 대화는 설치를 붙잡지 않는다. 묻지 않고 그대로 간다
test('chats that go on by themselves after the update never hold the install', async () => {
  const { deps, calls } = fakeDeps({ work: work({ enginePauses: ['thread-a#run-1', 'thread-b#run-2'] }) })
  assert.deepEqual(await installUpdate(deps), { ok: true })
  assert.ok(calls.includes('quitAndInstall'))
  const mixed = fakeDeps({ work: work({ enginePauses: ['thread-a#run-1'], engineTurns: ['thread-c#run-3'] }) })
  const out = await installUpdate(mixed.deps)
  assert.equal(out.held, true)
  assert.deepEqual(core.transition({ ...core.initialStatus('0.3.0'), status: 'downloaded' }, { type: 'install-held', work: out.work }).held,
    { runs: 0, terminals: 0, engine: 1, unchecked: 0 })   // 카드가 말하는 수도 끊길 대화만이다
})

// D659 7 - Chat 탭에서 직접 연 대화는 Nabla 의 기록이 없어 백엔드가 그 상태를 확인하지 못한다(계약에 길이 없다). 그 수가 있으면 "아무것도 돌지 않는다" 가 아니다
test('engine turns the backend could not check hold the install until a person saw at least that many', async () => {
  const busy = work({ engineUnchecked: 2 })
  let { deps, calls } = fakeDeps({ work: busy })
  let out = await installUpdate(deps)
  assert.equal(out.held, true)
  assert.deepEqual(calls, ['busyWork'])                   // 아무것도 끝내지 않았다
  ;({ deps, calls } = fakeDeps({ work: busy }))
  out = await installUpdate(deps, { confirmed: { runs: [], terminals: [], engine: [], unchecked: 1 } })
  assert.equal(out.held, true)                            // 하나를 봤는데 지금은 둘이다
  ;({ deps, calls } = fakeDeps({ work: busy }))
  out = await installUpdate(deps, { confirmed: core.seenList({ runs: [], terminals: [], engine: [], unchecked: 2 }) })
  assert.deepEqual(out, { ok: true })
})

// R6-C 5 - 이 앱이 끝내지 않는 엔진(상주판)이 꺼져 있으면 백엔드의 답은 `unowned` 다. 셸의 셈(countWork)이 그것을 모름으로 세지 않으므로 업데이트가 설치된다 -
// 예전에는 그 엔진이 꺼져 있는 동안 모든 업데이트가 COUNT_FAILED 였고 사람이 풀 길이 없었다. 감독하는 엔진의 503 은 그대로 취소다
test('a stopped resident engine the app does not own does not block the install, and a managed engine that does not answer still does', async () => {
  const { countWork } = require('../src/backend.js')
  const ok = (json, status = 200) => ({ status: 'fulfilled', value: { status, json } })
  const counted = (engine) => countWork([ok({ runs: [] }), ok({ terminals: [] }), engine])
  let { deps, calls } = fakeDeps({ work: counted(ok({ engine: 'unowned', threads: [], unchecked: 0 })) })
  assert.deepEqual(await installUpdate(deps), { ok: true })
  assert.ok(calls.includes('quitAndInstall'))
  ;({ deps, calls } = fakeDeps({ work: counted(ok({ error: { code: 'engine_unreachable' } }, 503)) }))
  const out = await installUpdate(deps)
  assert.equal(out.ok, false)
  assert.deepEqual(calls, ['busyWork'])
})

test('an engine that does not answer is not idle: the install is cancelled before anything ends', async () => {
  const { deps, calls } = fakeDeps({ work: work({ unknown: ['engine'] }) })
  const out = await installUpdate(deps, { confirmed: { runs: [], terminals: [], engine: [] } })
  assert.equal(out.ok, false)
  assert.match(out.reason, /could not check what is running/)
  assert.deepEqual(calls, ['busyWork'])
})

test('work that started after the first count is counted again right before the irreversible step', async () => {
  // 사람은 r1 만 봤다. 저장 물음 · run 정지 사이에 엔진의 새 차례가 시작됐다 - 아무것도 끝내지 않고 그 목록으로 보류한다
  const counts = [work({ serverRuns: ['r1'] }), work({ engineTurns: ['thread-b#run-9'] })]
  let { deps, calls } = fakeDeps()
  deps.busyWork = async () => { calls.push('busyWork'); return counts.shift() }
  let out = await installUpdate(deps, { confirmed: { runs: ['r1'], terminals: [] } })
  assert.equal(out.held, true)
  assert.deepEqual(out.work.engineTurns, ['thread-b#run-9'])
  assert.deepEqual(calls, ['busyWork', `stopRuns:r1:${core.STOP_RUNS_WAIT_MS}`, 'busyWork'])
  // 다시 세기가 답하지 않으면 취소한다(설치하지 않는다)
  const again = [work({ serverRuns: ['r1'] }), work({ unknown: ['engine'] })]
  ;({ deps, calls } = fakeDeps())
  deps.busyWork = async () => { calls.push('busyWork'); return again.shift() }
  out = await installUpdate(deps, { confirmed: { runs: ['r1'], terminals: [] } })
  assert.equal(out.ok, false)
  assert.match(out.reason, /could not check what is running/)
  assert.ok(!calls.includes('beginQuit') && !calls.includes('quitAndInstall'))
  const thrown = [work(), null]
  ;({ deps, calls } = fakeDeps())
  deps.busyWork = async () => { calls.push('busyWork'); const next = thrown.shift(); if (!next) throw new Error('timed out'); return next }
  out = await installUpdate(deps)
  assert.equal(out.ok, false)
  assert.ok(!calls.includes('beginQuit'))
})

// E P3 · 감사 67 - 마지막 셈은 run 이 멈추고 셸이 상태를 적은(FLUSH_STATE_WAIT_MS 까지) 뒤다. 그 사이에 시작된 일은 본 목록 밖이라 아무것도 끝내지 않고 보류한다 -
// 옛 순서는 그 기다림 앞에서 세어 그 사이에 시작된 차례를 목록 없이 끊었다. 재검토 P2 - Discard 의 정리는 그 셈 뒤라, 보류되면 저장하지 않은 작업은 그대로다(D492 5).
// 정리하는 동안(같은 상한) 시작된 차례는 다시 세지 않는다 - D659 7 의 남는 틈이다
test('work that starts while the shell saves its state is held before anything is discarded or stopped for good', async () => {
  const counts = [work({ serverRuns: ['r1'] })]
  let late = work({ serverRuns: ['r1'] })
  let { deps, calls } = fakeDeps()
  deps.busyWork = async () => { calls.push('busyWork'); return counts.shift() || late }
  deps.flushState = async () => { calls.push('flushState'); late = work({ engineTurns: ['thread-n#run-1'] }) }
  deps.confirmUnsaved = async () => (calls.push('confirmUnsaved'), { proceed: true, outcome: 'discarded', finish: async () => { calls.push('finish') } })
  let out = await installUpdate(deps, { confirmed: { runs: ['r1'], terminals: [] } })
  assert.equal(out.held, true)
  assert.deepEqual(out.work.engineTurns, ['thread-n#run-1'])
  assert.deepEqual(calls, ['busyWork', 'confirmUnsaved', `stopRuns:r1:${core.STOP_RUNS_WAIT_MS}`, 'flushState', 'busyWork'])
  assert.ok(!calls.includes('finish'), 'a held install discards nothing')
  assert.ok(!calls.includes('beginQuit') && !calls.includes('quitAndInstall'))
  // 정리 동안 시작된 차례 - 정리는 마지막 셈 뒤라 설치는 간다(정리 뒤의 보류는 버린 작업을 되돌리지 못한다)
  ;({ deps, calls } = fakeDeps())
  let after = work()
  deps.busyWork = async () => { calls.push('busyWork'); return after }
  deps.confirmUnsaved = async () => (calls.push('confirmUnsaved'), { proceed: true, outcome: 'discarded', finish: async () => { calls.push('finish'); after = work({ engineTurns: ['thread-o#run-2'] }) } })
  out = await installUpdate(deps)
  assert.deepEqual(out, { ok: true })
  assert.deepEqual(calls.slice(0, 5), ['busyWork', 'confirmUnsaved', 'busyWork', 'finish', 'beginQuit'])
})

test('a missing installer cancels before anything stops', async () => {
  const { deps, calls } = fakeDeps({ installer: false, work: work({ serverRuns: ['r1'] }) })
  const out = await installUpdate(deps, { confirmed: { runs: ['r1'], terminals: [] } })
  assert.equal(out.ok, false)
  assert.equal(out.missing, true)
  assert.deepEqual(calls, ['busyWork'])
})

test('runs that do not stop in time cancel the update and leave the window and backend alone', async () => {
  const { deps, calls } = fakeDeps({ work: work({ serverRuns: ['r1', 'r2'] }), runsStop: false })
  const out = await installUpdate(deps, { confirmed: { runs: ['r1', 'r2'], terminals: [] } })
  assert.equal(out.ok, false)
  assert.match(out.reason, /did not stop within 15 seconds/)
  assert.deepEqual(calls, ['busyWork', `stopRuns:r1,r2:${core.STOP_RUNS_WAIT_MS}`])
})

test('a backend that does not stop within twenty seconds has its tree ended, then the update installs', async () => {
  const { deps, calls } = fakeDeps({ work: work({ serverRuns: ['r1'], terminalIds: ['t1', 't2'] }), backendStops: false,
    portFreeAfter: 3 })
  const out = await installUpdate(deps, { confirmed: { runs: ['r1'], terminals: ['t1', 't2'] } })
  assert.deepEqual(out, { ok: true })
  assert.deepEqual(calls, ['busyWork', `stopRuns:r1:${core.STOP_RUNS_WAIT_MS}`, 'busyWork', 'beginQuit', `stopBackend:${core.BACKEND_GRACE_MS}`,
    'killTree', 'quitAndInstall'])
  assert.equal(core.BACKEND_GRACE_MS, 20_000)
})

test('with nothing running the update installs at once, and a busy port does not block it forever', async () => {
  const { deps, calls } = fakeDeps({ portFreeAfter: 1_000_000 })
  const out = await installUpdate(deps)
  assert.deepEqual(out, { ok: true })
  assert.deepEqual(calls, ['busyWork', 'busyWork', 'beginQuit', `stopBackend:${core.BACKEND_GRACE_MS}`, 'quitAndInstall'])
})

test('the shell state is saved right before the irreversible step, and a stuck or failing save does not block the update', async () => {
  // 웹 탭의 탭 파일 · 쿠키(D188) — 서버 run 을 멈춘 뒤, 되돌리지 않는 단계 바로 앞
  let { deps, calls } = fakeDeps({ work: work({ serverRuns: ['r1'] }) })
  deps.flushState = async () => { calls.push('flushState') }
  let out = await installUpdate(deps, { confirmed: { runs: ['r1'], terminals: [] } })
  assert.deepEqual(out, { ok: true })
  assert.deepEqual(calls, ['busyWork', `stopRuns:r1:${core.STOP_RUNS_WAIT_MS}`, 'flushState', 'busyWork', 'beginQuit',
    `stopBackend:${core.BACKEND_GRACE_MS}`, 'quitAndInstall'])
  for (const save of [() => new Promise(() => {}), async () => { throw new Error('disk full') }]) {
    ;({ deps, calls } = fakeDeps())
    deps.flushState = () => { calls.push('flushState'); return save() }
    out = await installUpdate(deps)
    assert.deepEqual(out, { ok: true })                   // 끝나지 않는 저장은 상한(FLUSH_STATE_WAIT_MS)에서 놓는다
    assert.deepEqual(calls, ['busyWork', 'flushState', 'busyWork', 'beginQuit', `stopBackend:${core.BACKEND_GRACE_MS}`, 'quitAndInstall'])
  }
  ;({ deps, calls } = fakeDeps({ work: work({ serverRuns: ['r1'] }), runsStop: false }))
  deps.flushState = async () => { calls.push('flushState') }
  out = await installUpdate(deps, { confirmed: { runs: ['r1'], terminals: [] } })
  assert.equal(out.ok, false)
  assert.ok(!calls.includes('flushState'))                // 되돌릴 수 있는 단계에서 멈추면 셸은 계속 돈다 — 적지 않는다
  assert.ok(core.FLUSH_STATE_WAIT_MS > 0 && core.FLUSH_STATE_WAIT_MS <= 5_000)
})

// 채팅 엔진(D659) — 백엔드의 Job 이 엔진을 거둔다. 설치 프로그램에 넘기기 전에 엔진의 PID 가 사라졌는지 상한(5초)까지 더 기다린다.
test('the installer waits for the chat engine to exit after the backend, and an engine that is already gone costs no wait', async () => {
  assert.equal(core.ENGINE_GONE_WAIT_MS, 5_000)
  let { deps, calls } = fakeDeps({ work: work({ serverRuns: ['r1'] }) })
  let checks = 0
  deps.engineGone = async () => { calls.push('engineGone'); return ++checks > 2 }
  deps.endEngine = async () => { calls.push('endEngine'); return { ended: [7] } }
  let out = await installUpdate(deps, { confirmed: { runs: ['r1'], terminals: [] } })
  assert.deepEqual(out, { ok: true })
  // 상한 안에 스스로 끝난 엔진은 끝내지 않는다
  assert.deepEqual(calls, ['busyWork', `stopRuns:r1:${core.STOP_RUNS_WAIT_MS}`, 'busyWork', 'beginQuit', `stopBackend:${core.BACKEND_GRACE_MS}`,
    'engineGone', 'engineGone', 'engineGone', 'quitAndInstall'])
  // 엔진이 이미 없으면 기다리지도 끝내지도 않는다
  ;({ deps, calls } = fakeDeps())
  deps.engineGone = async () => true
  deps.endEngine = async () => { calls.push('endEngine'); return { ended: [7] } }
  const before = deps.now()
  out = await installUpdate(deps)
  assert.deepEqual(out, { ok: true })
  assert.equal(deps.now(), before)
  assert.ok(!calls.includes('endEngine'))
})

// B08 — 상한을 넘겨도 살아 있는 엔진은 층의 파일을 쥔 채 설치 프로그램에 넘어간다. 예전에는 `installing anyway` 한 줄만 남기고 넘겼다. 이제 셸이 끝내고
// (`engine-end.js` 는 실행 파일이 엔진 층인 PID 만 끝낸다) 사라졌는지 짧게 다시 본 뒤 넘긴다. 가짜 sleep 은 진짜 타이머처럼 이벤트 루프에 한 번
// 양보한다 — 끝내기가 곧 돌아오면 그 답이 상한보다 먼저다.
function stuckEngine({ gone = () => false } = {}) {
  const { deps, calls } = fakeDeps()
  const warned = []
  const told = []
  let clock = 0
  deps.now = () => clock
  deps.sleep = async (ms) => { clock += ms; await new Promise((resolve) => setImmediate(resolve)) }
  deps.log = { info: (message, detail) => told.push([message, detail]), warn: (message, detail) => warned.push([message, detail]) }
  deps.engineGone = (...args) => { calls.push('engineGone'); return gone(...args) }
  return { deps, calls, warned, told, asked: () => calls.filter((c) => c === 'engineGone').length }
}
const STILL_RUNNING = 'the chat engine is still running; ending it'
const NOT_SEEN_TO_EXIT = 'the chat engine was not seen to exit; the installer stops rather than install over files that are in use'

test('an engine that outlives the wait is ended first, checked again, and only then handed to the installer', async () => {
  assert.ok(core.ENGINE_END_WAIT_MS >= 10_000 && core.ENGINE_END_WAIT_MS <= 15_000)
  assert.ok(core.ENGINE_END_GONE_WAIT_MS > 0 && core.ENGINE_END_GONE_WAIT_MS <= 5_000)
  // 판정이 동기든 비동기든 던지든 같은 길이다 - 던지는 판정은 아직 도는 것으로 본다
  for (const answer of [async () => false, () => false, async () => { throw new Error('boom') }]) {
    let ended = false
    const s = stuckEngine({ gone: (...args) => (ended ? true : answer(...args)) })
    let endedAt = null
    s.deps.endEngine = async () => { s.calls.push('endEngine'); endedAt = s.deps.now(); ended = true; return { ended: [41], foreign: [] } }
    assert.deepEqual(await installUpdate(s.deps), { ok: true })
    const at = s.calls.indexOf('endEngine')
    assert.ok(at > 0 && s.calls.indexOf('endEngine', at + 1) === -1, 'the engine is ended exactly once')
    assert.ok(endedAt >= core.ENGINE_GONE_WAIT_MS && endedAt < core.ENGINE_GONE_WAIT_MS + 1_000, 'only after the whole wait')
    // 끝낸 뒤 한 번 더 묻고(사라졌다) 곧바로 넘긴다
    assert.deepEqual(s.calls.slice(at), ['endEngine', 'engineGone', 'quitAndInstall'])
    assert.ok(s.warned.some(([m]) => m === STILL_RUNNING), JSON.stringify(s.warned))
    assert.ok(!s.warned.some(([m]) => m === NOT_SEEN_TO_EXIT), JSON.stringify(s.warned))
    assert.deepEqual(s.told, [['the chat engine was ended before the update', { ended: [41], foreign: [] }]])
  }
})

test('an engine that is still there after it was ended is waited for a little longer, then the installer is told to take over', async () => {
  const s = stuckEngine()
  let endedAt = null
  s.deps.endEngine = async () => { s.calls.push('endEngine'); endedAt = s.deps.now(); return { ended: [41] } }
  assert.deepEqual(await installUpdate(s.deps), { ok: true })
  const after = s.calls.slice(s.calls.indexOf('endEngine') + 1)
  assert.equal(after.at(-1), 'quitAndInstall')
  assert.ok(after.length > 2 && after.slice(0, -1).every((c) => c === 'engineGone'), 'the second wait only asks whether it is gone')
  // 끝내기의 상한(가짜 시계는 부른 순간에 더한다) 뒤로 다시 보는 상한만큼만 더 기다린다
  const waited = s.deps.now() - endedAt - core.ENGINE_END_WAIT_MS
  assert.ok(waited >= core.ENGINE_END_GONE_WAIT_MS && waited < core.ENGINE_END_GONE_WAIT_MS + 1_000, String(waited))
  assert.deepEqual(s.warned.at(-1), [NOT_SEEN_TO_EXIT, { ended: [41] }])
  assert.deepEqual(s.told, [])
})

test('nothing ended means no second wait: a pid that is not the engine, a failing end and a missing end all go straight to the installer', async () => {
  const cases = [
    { name: 'foreign', end: async () => ({ ended: [], foreign: [41] }), detail: { ended: [], foreign: [41] } },   // 그 번호를 남이 다시 받았다
    { name: 'tool', end: async () => ({ ended: [], error: 'timed out' }), detail: { ended: [], error: 'timed out' } },
    { name: 'nothing', end: async () => null, detail: null },                                                    // 끝낼 것이 없는 판(엔진 층이 없다)
    { name: 'throws', end: async () => { throw new Error('spawn failed') }, detail: null, also: 'could not end the chat engine before the update' },
    { name: 'sync throw', end: () => { throw new Error('spawn failed') }, detail: null, also: 'could not end the chat engine before the update' },
    { name: 'hangs', end: () => new Promise(() => {}), detail: null, also: 'ending the chat engine took too long' },
  ]
  for (const { name, end, detail, also } of cases) {
    const s = stuckEngine()
    s.deps.endEngine = (...args) => { s.calls.push('endEngine'); return end(...args) }
    assert.deepEqual(await installUpdate(s.deps), { ok: true }, name)
    assert.deepEqual(s.calls.slice(s.calls.indexOf('endEngine')), ['endEngine', 'quitAndInstall'], name)
    assert.deepEqual(s.warned.at(-1), [NOT_SEEN_TO_EXIT, detail], name)
    if (also) assert.ok(s.warned.some(([m]) => m === also), `${name}: ${JSON.stringify(s.warned)}`)
  }
  // 끝내는 손이 없는 접착(옛 호출부)도 상한 뒤에 넘긴다 - 조용히가 아니라 그 줄을 남기고
  const s = stuckEngine()
  const started = s.deps.now()
  assert.deepEqual(await installUpdate(s.deps), { ok: true })
  assert.equal(s.calls.at(-1), 'quitAndInstall')
  assert.ok(s.deps.now() - started >= core.ENGINE_GONE_WAIT_MS && s.deps.now() - started < core.ENGINE_GONE_WAIT_MS + 1_000)
  assert.deepEqual(s.warned, [[NOT_SEEN_TO_EXIT, null]])
})

test('the engine wait comes after the backend port is free and before the installer, and not at all when the install is held', async () => {
  let { deps, calls } = fakeDeps({ portFreeAfter: 2 })
  deps.portFree = (() => { let n = 0; return async () => { calls.push('portFree'); return ++n > 1 } })()
  deps.engineGone = async () => { calls.push('engineGone'); return true }
  await installUpdate(deps)
  assert.deepEqual(calls.slice(-4), ['portFree', 'portFree', 'engineGone', 'quitAndInstall'])
  ;({ deps, calls } = fakeDeps({ work: work({ serverRuns: ['r1'] }) }))
  deps.engineGone = async () => { calls.push('engineGone'); return true }
  deps.endEngine = async () => { calls.push('endEngine'); return { ended: [7] } }
  assert.equal((await installUpdate(deps)).held, true)
  assert.deepEqual(calls, ['busyWork'])                   // 보류된 설치는 엔진을 묻지도 끝내지도 않는다
})

test('a CLI run alone does not hold the install — it cannot be stopped and is not affected', async () => {
  const { deps, calls } = fakeDeps({ work: work({ cliRuns: 2 }) })
  const out = await installUpdate(deps)
  assert.deepEqual(out, { ok: true })
  assert.ok(!calls.some((c) => c.startsWith('stopRuns')))
})

test('a downloaded update survives a late download failure; a lost installer goes back to download', () => {
  const s = run([{ type: 'check' }, { type: 'available', version: '2.0.0' }, { type: 'download' }, { type: 'downloaded' }])
  assert.equal(transition(s, { type: 'failure', phase: 'download', kind: 'fatal', message: 'EBUSY copying the blockmap' }), s)
  const lost = transition(s, { type: 'lost', message: 'gone' })
  assert.equal(lost.status, 'error')
  assert.equal(lost.offered, '2.0.0')                     // 다시 받을 수 있다
  assert.equal(transition(lost, { type: 'download' }).status, 'downloading')
})

test('a failed check forgets the version it saw before; a quiet failure keeps the earlier reason', () => {
  const avail = run([{ type: 'check' }, { type: 'available', version: '1.1.0' }])
  const fatal = run([{ type: 'check' }, { type: 'failure', phase: 'check', kind: 'fatal', message: 'net::ERR_CERT_DATE_INVALID' }], avail)
  assert.equal(fatal.status, 'error')
  assert.equal(fatal.offered, null)                       // 피드가 더는 내지 않는 판일 수 있다
  const dlFailed = run([{ type: 'download' }, { type: 'failure', phase: 'download', kind: 'benign', message: 'interrupted' }], avail)
  const quiet = run([{ type: 'check' }, { type: 'failure', phase: 'check', kind: 'benign', at: 9 }], dlFailed)
  assert.equal(quiet.status, 'error')
  assert.equal(quiet.error, 'interrupted')                // 앞의 사유가 지워지지 않는다
  assert.equal(quiet.offered, '1.1.0')
})

// ── Update and restart(D489) — 한 번 눌러 받고 이어서 설치하는 요청 ────────────────────────────────────────────────────────────────

const { installAfterDownload } = core
const offer = () => run([{ type: 'check' }, { type: 'available', version: '2.0.0', at: 1 }])
const downloading = (restart) => transition(offer(), { type: 'download', restart })
const downloaded = (restart) => transition(downloading(restart), { type: 'downloaded', version: '2.0.0' })

test('Update and restart is a request that rides along the download', () => {
  assert.equal(initialStatus('1.0.0').restart, false)
  assert.equal(initialStatus('1.0.0').held, null)
  assert.equal(downloading(false).restart, false)         // 받기만 시킨 것(창의 Download)은 요청이 아니다
  assert.equal(downloading(true).restart, true)
  assert.equal(transition(offer(), { type: 'download', restart: 'yes' }).restart, false)    // 참(true)만 요청으로 읽는다
  // 이미 받는 중이면 요청만 얹는다 — 두 번 누르면 같은 객체(창에 다시 알리지 않는다)
  const late = transition(downloading(false), { type: 'restart' })
  assert.equal(late.status, 'downloading')
  assert.equal(late.restart, true)
  assert.equal(transition(late, { type: 'restart' }), late)
  // 진행률과 받기 완료를 지나도 요청은 남는다 — 셸이 받은 직후 그것을 읽는다
  const progressed = transition(late, { type: 'progress', percent: 61 })
  assert.equal(progressed.restart, true)
  assert.equal(transition(progressed, { type: 'downloaded', version: '2.0.0' }).restart, true)
})

test('a request has nowhere to stand unless there is something to download or install', () => {
  for (const s of [initialStatus('1.0.0'), run([{ type: 'check' }]), offer(), run([{ type: 'check' }, { type: 'not-available' }]),
    run([{ type: 'check' }, { type: 'failure', phase: 'check', kind: 'fatal', message: 'bad' }])]) {
    assert.equal(transition(s, { type: 'restart' }), s, s.status)       // 같은 객체 — 몰래 남았다가 다음 판에 걸리지 않는다
  }
  // 받을 판이 없는 download 는 요청도 싣지 않는다
  assert.equal(transition(initialStatus('1.0.0'), { type: 'download', restart: true }).status, 'idle')
})

test('only a request or the test knob continues a finished download into an install', () => {
  assert.equal(installAfterDownload(downloaded(false)), null)                           // 사람이 받기만 시켰다 — 받아 둔 판은 머문다
  assert.deepEqual(installAfterDownload(downloaded(true)), { confirmed: false })        // 본 적 없는 사람으로 — 도는 일이 있으면 보류된다
  assert.deepEqual(installAfterDownload(downloaded(false), { unattended: true }), { confirmed: true })
  for (const s of [offer(), downloading(true), initialStatus('1.0.0')]) {
    assert.equal(installAfterDownload(s), null)                                         // 받아 두지 않은 판은 설치로 이어지지 않는다
    assert.equal(installAfterDownload(s, { unattended: true }), null)
  }
  assert.equal(installAfterDownload(null), null)
})

test('a held install keeps the update, counts what is running and drops the request', () => {
  const work = { serverRuns: ['r1', 'r2'], cliRuns: 3, terminalIds: ['t1'], unknown: [] }
  const held = transition(downloaded(true), { type: 'install-held', work })
  assert.equal(held.status, 'downloaded')
  assert.equal(held.restart, false)                                                      // 다시 시도하는 일 없이 사람의 확인을 기다린다
  assert.deepEqual(held.held, { runs: 2, terminals: 1, engine: 0, unchecked: 0 })        // CLI run 은 멈추지 않으므로 세지 않는다
  assert.equal(held.error, null)
  assert.equal(installAfterDownload(held), null)
  assert.equal(transition(initialStatus('1.0.0'), { type: 'install-held', work }).held, null)  // 받아 둔 판이 없으면 받지 않는다
  assert.deepEqual(transition(downloaded(true), { type: 'install-held' }).held, { runs: 0, terminals: 0, engine: 0, unchecked: 0 })
  // 채팅 엔진의 차례도 센다(R2 P1)
  assert.deepEqual(transition(downloaded(true), { type: 'install-held', work: { ...work, engineTurns: ['a#1', 'b#2'] } }).held,
    { runs: 2, terminals: 1, engine: 2, unchecked: 0 })
  assert.deepEqual(transition(downloaded(true), { type: 'install-held', work: { ...work, engineUnchecked: 3 } }).held,
    { runs: 2, terminals: 1, engine: 0, unchecked: 3 })
  // 사람이 다시 시도하면(창의 확인이든 다시 누름이든) 보류 표시가 비고, 다시 누름은 새 시도다
  assert.equal(transition(held, { type: 'install' }).held, null)
  const again = transition(held, { type: 'restart' })
  assert.equal(again.restart, true)
  assert.equal(again.held, null)
  assert.equal(transition(again, { type: 'restart' }), again)
})

test('a cancelled, failed or lost install drops the request and its hold', () => {
  const held = transition(downloaded(true), { type: 'install-held', work: { serverRuns: ['r1'], terminalIds: [] } })
  const cancelled = transition(downloaded(true), { type: 'install-cancelled', message: 'did not stop' })
  assert.deepEqual([cancelled.status, cancelled.restart, cancelled.error], ['downloaded', false, 'did not stop'])
  assert.equal(transition(held, { type: 'install-cancelled' }).held, null)
  const failed = transition(downloaded(true), { type: 'failure', phase: 'install', kind: 'fatal', message: 'spawn EACCES' })
  assert.deepEqual([failed.status, failed.restart, failed.error], ['downloaded', false, 'spawn EACCES'])
  const lost = transition(downloaded(true), { type: 'lost', message: 'gone' })
  assert.deepEqual([lost.status, lost.restart, lost.offered], ['error', false, '2.0.0'])   // 받을 판은 남아 다시 받는다
  // 받기가 실패하면 요청도 거둔다 — 다시 눌러야 한다. 사람이 다시 누르면 새 요청이다.
  const cut = transition(downloading(true), { type: 'failure', phase: 'download', kind: 'benign', message: 'reset' })
  assert.deepEqual([cut.status, cut.restart], ['error', false])
  assert.equal(transition(cut, { type: 'download', restart: true }).restart, true)
  assert.equal(transition(cut, { type: 'download' }).restart, false)
  // 받은 뒤의 정리 실패는 받아 둔 판을 그대로 둔다 — 요청도 그대로(설치 파일이 있으면 이어서 시도한다)
  assert.equal(transition(downloaded(true), { type: 'failure', phase: 'download', kind: 'fatal', message: 'EBUSY' }).restart, true)
})

test('every state the machine can reach keeps its invariants, and no path installs without a request', () => {
  const work = { serverRuns: ['r1'], terminalIds: ['t1'] }
  const events = [
    { type: 'check' }, { type: 'available', version: '2.0.0', at: 1 }, { type: 'not-available', at: 2 },
    { type: 'download' }, { type: 'download', restart: true }, { type: 'restart' }, { type: 'progress', percent: 50 },
    { type: 'downloaded', version: '2.0.0' },
    { type: 'failure', phase: 'check', kind: 'benign', manual: true, message: 'offline', at: 3 },
    { type: 'failure', phase: 'check', kind: 'fatal', message: 'bad' },
    { type: 'failure', phase: 'download', kind: 'benign', message: 'cut' },
    { type: 'failure', phase: 'install', kind: 'fatal', message: 'spawn' },
    { type: 'lost' }, { type: 'install' }, { type: 'install-held', work }, { type: 'install-cancelled', message: 'slow' },
    { type: 'install-cancelled', quiet: true },
    { type: 'resting', waiting: 2 }, { type: 'resting', waiting: 0 },
  ]
  const start = initialStatus('1.0.0')
  const seen = new Map([[JSON.stringify(start), start]])
  const queue = [start]
  while (queue.length) {
    const s = queue.pop()
    for (const ev of events) {
      const next = transition(s, ev)
      const key = JSON.stringify(next)
      if (!seen.has(key)) {
        seen.set(key, next)
        queue.push(next)
      }
    }
  }
  assert.ok(seen.size > 50 && seen.size < 200_000, `the reachable states are finite and non-trivial (${seen.size})`)
  for (const s of seen.values()) {
    const shown = `${s.status} restart=${s.restart} held=${JSON.stringify(s.held)} resting=${JSON.stringify(s.resting)}`
    assert.ok(core.STATES.includes(s.status), shown)
    if (s.restart) assert.ok(['downloading', 'downloaded'].includes(s.status), `a request outside download/downloaded: ${shown}`)
    if (s.held) assert.ok(s.status === 'downloaded' && !s.restart && !s.resting, `a hold without a downloaded update, or together with a request: ${shown}`)
    if (s.resting) {
      assert.ok(s.status === 'downloaded' && !s.held && Number.isInteger(s.resting.waiting) && s.resting.waiting >= 1,
        `resting outside downloaded or with a hold: ${shown}`)
    }
    // 요청도 시험 손잡이도 없으면 어느 상태에서도 받기가 설치로 이어지지 않는다
    if (!s.restart) assert.equal(installAfterDownload(s), null, shown)
    if (installAfterDownload(s)) assert.equal(s.status, 'downloaded', shown)
  }
})

// ── 저장하지 않은 작업(D492) — 설치 순서 안의 자리 ────────────────────────────────────────────────────────────────────────────────

test('unsaved work is asked after the person confirmed what stops, and before anything stops', async () => {
  const busy = work({ serverRuns: ['r1'], terminalIds: ['t1'] })
  const { deps, calls } = fakeDeps({ work: busy })
  deps.flushState = async () => { calls.push('flushState') }
  deps.confirmUnsaved = async () => {
    calls.push('confirmUnsaved')
    return { proceed: true, outcome: 'discarded', finish: async () => { calls.push('finish') } }
  }
  const out = await installUpdate(deps, { confirmed: { runs: ['r1'], terminals: ['t1'] } })
  assert.deepEqual(out, { ok: true })
  assert.deepEqual(calls, ['busyWork', 'confirmUnsaved', `stopRuns:r1:${core.STOP_RUNS_WAIT_MS}`, 'flushState', 'busyWork', 'finish', 'beginQuit',
    `stopBackend:${core.BACKEND_GRACE_MS}`, 'quitAndInstall'])           // Discard 의 정리는 run 정지와 마지막 셈 뒤, 되돌리지 않는 단계 바로 앞이다
})

test('a held install never asks about unsaved work: the first attempt of a person who has seen nothing stays silent', async () => {
  const { deps, calls } = fakeDeps({ work: work({ serverRuns: ['r1'] }) })
  deps.confirmUnsaved = async () => { calls.push('confirmUnsaved'); return { proceed: true } }
  const held = await installUpdate(deps)
  assert.equal(held.held, true)
  assert.deepEqual(calls, ['busyWork'])
  const partial = await installUpdate(deps, { confirmed: { runs: [], terminals: [] } })
  assert.equal(partial.held, true)
  assert.deepEqual(calls, ['busyWork', 'busyWork'])
})

test('an update the person defers over unsaved work stops nothing and keeps the window, the backend and the runs', async () => {
  const busy = work({ serverRuns: ['r1', 'r2'], terminalIds: ['t1'] })
  const reason = 'The update was not installed because you chose to keep your unsaved work open. Save it, then try again.'
  const { deps, calls } = fakeDeps({ work: busy })
  deps.flushState = async () => { calls.push('flushState') }
  deps.confirmUnsaved = async () => { calls.push('confirmUnsaved'); return { proceed: false, outcome: 'cancelled', reason, finish: async () => { calls.push('finish') } } }
  const out = await installUpdate(deps, { confirmed: { runs: ['r1', 'r2'], terminals: ['t1'] } })
  assert.deepEqual([out.ok, out.deferred, out.reason], [false, true, reason])
  assert.deepEqual(out.work, busy)
  assert.deepEqual(calls, ['busyWork', 'confirmUnsaved'])                 // run 도 백엔드도 정리도 건드리지 않았다
})

test('a failed or unreadable unsaved-work check defers the update instead of restarting over work it could not see', async () => {
  for (const confirm of [async () => { throw new Error('window gone') }, async () => null, async () => ({ proceed: 'yes' }), async () => ({})]) {
    const { deps, calls } = fakeDeps()
    deps.confirmUnsaved = async () => { calls.push('confirmUnsaved'); return confirm() }
    const out = await installUpdate(deps)
    assert.deepEqual([out.ok, out.deferred, out.reason], [false, true, core.UNSAVED_UNKNOWN])
    assert.deepEqual(calls, ['busyWork', 'confirmUnsaved'])
  }
})

test('a missing installer is reported before anything is asked, and a stuck or failing discard cannot block the install', async () => {
  let { deps, calls } = fakeDeps({ installer: false })
  deps.confirmUnsaved = async () => { calls.push('confirmUnsaved'); return { proceed: true } }
  const missing = await installUpdate(deps)
  assert.equal(missing.missing, true)
  assert.deepEqual(calls, ['busyWork'])
  for (const finish of [() => new Promise(() => {}), async () => { throw new Error('window gone') }]) {
    ;({ deps, calls } = fakeDeps())
    deps.confirmUnsaved = async () => ({ proceed: true, finish: () => { calls.push('finish'); return finish() } })
    const out = await installUpdate(deps)
    assert.deepEqual(out, { ok: true })                                    // 끝나지 않는 정리는 상한(FLUSH_STATE_WAIT_MS)에서 놓는다
    assert.deepEqual(calls, ['busyWork', 'busyWork', 'finish', 'beginQuit', `stopBackend:${core.BACKEND_GRACE_MS}`, 'quitAndInstall'])
  }
})

test('with no backend (the start-up failure window) the unsaved-work check is still asked and an install goes through', async () => {
  const { deps, calls } = fakeDeps({ alive: false })
  deps.confirmUnsaved = async () => { calls.push('confirmUnsaved'); return { proceed: true, outcome: 'clean' } }
  const out = await installUpdate(deps)
  assert.deepEqual(out, { ok: true })
  assert.ok(calls.includes('confirmUnsaved') && !calls.includes('busyWork'))
})

// ── 릴리스 노트 · 방금 설치된 판 안내 ───────────────────────────────────────────────────────────────────────────────────────────────

test('parseReleaseNotes strips HTML, scripts, comments and release trailers into plain bullets', () => {
  const raw = [
    '<!-- nabla-source: 0123456789abcdef0123456789abcdef01234567 -->',
    '<script>alert(1)</script><style>body{color:red}</style >',
    '<h2>[0.4.0] - 2026-11-22</h2>',
    '<h3>Changes</h3>',
    '<h3>Added</h3>',
    '<ul>',
    '  <li><strong>What&#39;s new</strong> in <a href="https://nablanous.com">Nabla</a> &amp; updater</li>',
    '  <li>Fixed &lt;tag&gt; escaping &amp;lt;once&amp;gt;</li>',
    '  <li>First line<br class="break">Second line</li>',
    '  <li>Duplicate line</li>',
    '  <li>Duplicate line</li>',
    '</ul>',
    "<p>The chat engine's PDF viewer ships Liberation Sans 1.07.4, licensed under the GNU GPL v2 with the Liberation font exception. Its corresponding source is attached to this release as <code>fonts-liberation_1.07.4.orig.tar.gz</code>.</p>",
    '<p><em>(Additional v0.4.0 release notes were truncated to fit GitHub&#39;s 125,000-character release body limit.)</em></p>',
  ].join('\n')
  assert.deepEqual(core.parseReleaseNotes(raw), [
    "What's new in Nabla & updater",
    'Fixed <tag> escaping &lt;once&gt;',
    'First line',
    'Second line',
    'Duplicate line',
  ])
  // 유니코드 길이 변화('İ') 앞의 <style> · 속성 따옴표 안의 '>' · 일반 아포스트로피 · 닫히지 않은 <style> · 이차 탐색 유도 입력 모두 O(n) 으로 처리한다
  assert.deepEqual(core.parseReleaseNotes('<p>İstanbul</p><style>body{color:red}</style ><p><a title = "a > b" data-x=\'c > d\'>Open link</a></p>'),
    ['İstanbul', 'Open link'])
  assert.deepEqual(
    core.parseReleaseNotes("Time out if retries are <max and there's no response.\n<strong>Keep exported fields</strong>"),
    ["Time out if retries are <max and there's no response.", 'Keep exported fields'],
  )
  assert.deepEqual(
    core.parseReleaseNotes("Time out if retries are <max and there's a wait > 0."),
    ["Time out if retries are <max and there's a wait > 0."],
  )
  assert.deepEqual(
    core.parseReleaseNotes("Time out if retries are <max and there\u2019s a wait > 0.\nWait <time when there\u2019s a delay > 0.\nWait <time when label=it's pending > 0."),
    [
      "Time out if retries are <max and there\u2019s a wait > 0.",
      "Wait <time when there\u2019s a delay > 0.",
      "Wait <time when label=it's pending > 0.",
    ],
  )
  assert.deepEqual(
    core.parseReleaseNotes(
      '<p>Clean icon <svg viewBox="0 0 10 10"><ellipse cx="5" cy="5" rx="4" ry="2" /><text>ignore</text></svg> kept</p>' +
      '<p>Before<svg><svg><circle r="4"/></svg><text>Icon label</text></svg>after</p>' +
      '<p>Self<svg><style/></svg>closed</p>' +
      '<p>Cdata<svg><text><![CDATA[<svg>]]></text><style><![CDATA[</style>]]></style></svg>kept</p>' +
      '<p>Comment<svg><style><!-- Discuss <![CDATA[ here --></style></svg>safe</p>' +
      '<p>Abrupt<svg><style><!--></style><script><!-- note --!></script></svg>end</p>' +
      '<p>Foreign<svg><foreignObject><style>.x::before{content:"<!--"}</style></foreignObject></svg>html</p>' +
      '<p>Left<svg/>right</p>' +
      '<p><ellipse cx="1" cy="1" rx="1" ry="1" />Standalone</p>',
    ),
    ['Clean icon kept', 'Before after', 'Self closed', 'Cdata kept', 'Comment safe', 'Abrupt end', 'Foreign html', 'Left right', 'Standalone'],
  )
  assert.deepEqual(
    core.parseReleaseNotes(
      '<p>DescCdata<svg><desc><![CDATA[</svg>hidden]]></desc></svg>after</p>' +
      '<p>TitleCdata<svg><title><![CDATA[</svg>hidden]]></title></svg>after</p>' +
      '<p>FoCdata<svg><foreignObject><![CDATA[</svg>hidden]]></foreignObject></svg>after</p>' +
      '<p>FoHtml<svg><foreignObject><p><![CDATA[comment></p></foreignObject></svg>after</p>' +
      '<p>FoCustom<svg><foreignObject><my-widget><![CDATA[comment></my-widget></foreignObject></svg>after</p>' +
      '<p>FoNumAttr<svg><foreignObject><my-widget 1=x><![CDATA[comment></my-widget></foreignObject></svg>after</p>' +
      '<p>FoKelvin<svg><foreignObject><p><bloc\u212aquote></bloc\u212aquote><![CDATA[comment></p></foreignObject></svg>after</p>' +
      '<p>FoStyleAttr<svg><foreignObject><style 1=x>.x{color:red}</style 1=x></foreignObject></svg>after</p>' +
      '<p>SvgTextCdata<svg><text><![CDATA[comment></svg>hidden]]></text></svg>after</p>' +
      '<p>FoReconstruct<svg><foreignObject><p><em><li></li>x<![CDATA[comment></em></foreignObject></svg>after<!--]]--></p>' +
      '<p>FoCustomClosed<svg><foreignObject><my-widget>hi</my-widget><![CDATA[</svg>hidden]]></foreignObject></svg>after</p>',
    ),
    ['DescCdata after', 'TitleCdata after', 'FoCdata after', 'FoHtml after', 'FoCustom after', 'FoNumAttr after', 'FoKelvin after', 'FoStyleAttr after', 'SvgTextCdata after', 'FoReconstruct after', 'FoCustomClosed after'],
  )
  assert.deepEqual(
    core.parseReleaseNotes(
      "Wait if attempts are <max\nBefore <draft <span <span <span <strong>Keep</strong>\nBefore <span>Start <draft </span>Keep\nBefore <span>Start <max </br>Keep</span>",
    ),
    ['Wait if attempts are <max', 'Before <draft <span <span <span Keep', 'Before Start <draft Keep', 'Before Start <max </br>Keep'],
  )
  assert.deepEqual(core.parseReleaseNotes('Hi <body>there <max'), ['Hi there <max'])
  assert.deepEqual(core.parseReleaseNotes('Wait if attempts are <max'), ['Wait if attempts are <max'])
  assert.deepEqual(core.parseReleaseNotes('<p>Safe item</p><style>.x{color:red}'), ['Safe item'])
  // electron-updater 다중 판 배열 입력 + 마크다운 + 개수 · 길이 상한
  const many = Array.from({ length: 20 }, (_, i) => `- **Item ${i + 1}** with [link](https://example.com) and \`code\``).join('\n')
  const parsed = core.parseReleaseNotes([{ version: '0.4.0', note: many }, { version: '0.4.1', note: `- ${'x'.repeat(300)}` }])
  assert.equal(parsed.length, core.MAX_RELEASE_NOTES)
  assert.equal(parsed[0], 'Item 1 with link and code')
  const longOne = core.parseReleaseNotes(`- ${'a'.repeat(300)}`)
  assert.equal(longOne.length, 1)
  assert.equal(longOne[0].length, core.MAX_RELEASE_NOTE_CHARS)
  assert.ok(longOne[0].endsWith('…'))
  assert.deepEqual(core.parseReleaseNotes(null), [])
})

test('parseReleaseNotes stays O(n) on adversarial unclosed tags and deep nesting', () => {
  // 실제 작업량(스택 원소 읽기/쓰기 · treeAdapter 호출 · 스코프 루프 반복 · AST/문자 스캔)만 합산한다.
  // tokens · attrs · scopeLookups 는 입력/호출 단위 카운트로 별도 확인하며, parse5 토크나이저 내부 문자 전이는 패치하지 않아 간접(느림 상한)으로만 본다.
  const totalWork = (s) => (
    s.stackItemReads + s.stackItemWrites + s.treeAdapterOps + s.scopeLoopIters
    + s.astNodes + s.innerScans + s.tagScanChars + s.walkNodes
  )
  const MAX_WORK_PER_CHAR = 24
  const SLOW_GUARD_MS = 10_000
  const cases = [
    {
      name: 'unclosed-tags',
      // 원래 100ms 벽시계 단언이 쓰던 적대 입력(2n = 약 6만 자, MAX_RELEASE_NOTES_INPUT_CHARS 미만)
      make: (k) => '<p>Bounded note</p>' + '<a '.repeat(k) + '<'.repeat(k) + '>',
      n: 7500,
      checkStats: (s) => {
        assert.ok(s.tokens > 0, 'token input-unit counter must observe work')
        assert.ok(s.innerScans > 0, 'inner tag scan hook must observe work')
        assert.ok(s.tagScanChars > 0, 'tag scan char hook must observe work')
        assert.ok(s.treeAdapterOps > 0, 'treeAdapter work hook must observe work')
      },
    },
    {
      name: 'deep-nesting',
      // 깊은 중첩에서 FastOpenElementStack 이 실제 스택 원소 선형 스캔 없이 O(1) 스코프 조회를 유지하는지 잰다
      make: (k) => '<p>Bounded note</p>' + '<div>'.repeat(k),
      n: 5000,
      checkStats: (s) => {
        assert.ok(s.scopeLookups > 0, 'scope lookup call counter must observe lookups')
        assert.ok(s.stackItemReads > 0, 'stack Proxy must observe real item reads')
        assert.ok(s.treeAdapterOps > 0, 'treeAdapter work hook must observe real ops')
        assert.equal(s.scopeRebuilds, 0, 'deeply nested open tags should not rebuild scopes')
      },
    },
  ]

  for (const { name, make, n, checkStats } of cases) {
    const inputN = make(n)
    const input2N = make(n * 2)
    assert.ok(input2N.length < core.MAX_RELEASE_NOTES_INPUT_CHARS, `${name}: 2n input must not be truncated`)

    const statsN = core._createReleaseNotesStats()
    const stats2N = core._createReleaseNotesStats()
    const startedAt = Date.now()
    const outN = core.parseReleaseNotes(inputN, { stats: statsN })
    const out2N = core.parseReleaseNotes(input2N, { stats: stats2N })
    const elapsedMs = Date.now() - startedAt

    assert.equal(outN[0], 'Bounded note', `${name}(n): expected plain text bullet`)
    assert.equal(out2N[0], 'Bounded note', `${name}(2n): expected plain text bullet`)

    // 단일 문자열(단일 청크) 입력 기준 재파싱 상한(passes<=4, parseCalls<=5; 배열 입력은 청크별로 누적된다)
    for (const [label, input, stats] of [['n', inputN, statsN], ['2n', input2N, stats2N]]) {
      assert.ok(stats.passes <= 4, `${name}(${label}): passes ${stats.passes} exceeded cap 4`)
      assert.ok(stats.reparsePasses <= 4, `${name}(${label}): reparsePasses ${stats.reparsePasses} exceeded cap 4`)
      assert.ok(stats.parseCalls <= 5, `${name}(${label}): parseCalls ${stats.parseCalls} exceeded cap 5`)
      checkStats(stats)
      const work = totalWork(stats)
      assert.ok(
        work <= MAX_WORK_PER_CHAR * input.length,
        `${name}(${label}): work=${work} exceeded ${MAX_WORK_PER_CHAR}*len (${MAX_WORK_PER_CHAR * input.length})`,
      )
    }

    const workN = totalWork(statsN)
    const work2N = totalWork(stats2N)
    const ratio = work2N / workN
    assert.ok(
      ratio >= 1.5 && ratio <= 2.5,
      `${name}: expected linear scaling work(2n)/work(n) near 2, got ${ratio.toFixed(3)} (workN=${workN}, work2N=${work2N})`,
    )
    // 종료 후 느림 감지용 상한이다(동기 무한 행 자체는 끊지 못하며, 실제 프로세스 차단은 거버넌스 러너 타임아웃이 맡는다).
    // O(n) 선형성 증명은 위의 실작업 카운터와 2n/n 비율 단언이 맡는다.
    assert.ok(elapsedMs < SLOW_GUARD_MS, `${name}: slow parse took ${elapsedMs}ms`)
  }
})

test('release notes flow through available and downloaded and clear on not-available or fatal check failure', () => {
  const avail = run([
    { type: 'check' },
    { type: 'available', version: '0.4.1', releaseNotes: '<ul><li>Faster startup</li></ul>', at: 1 },
  ])
  assert.deepEqual(avail.releaseNotes, ['Faster startup'])
  // update-downloaded 에 노트가 비어 와도 앞의 노트를 지우지 않는다
  const dl = run([{ type: 'download' }, { type: 'downloaded', version: '0.4.1' }], avail)
  assert.deepEqual(dl.releaseNotes, ['Faster startup'])
  const replaced = run([{ type: 'download' }, { type: 'downloaded', version: '0.4.1', releaseNotes: '<li>Updated note</li>' }], avail)
  assert.deepEqual(replaced.releaseNotes, ['Updated note'])
  // 조용한 확인 실패는 앞의 판과 노트를 유지하고, 치명적 확인 실패 · 최신 판은 지운다
  const quiet = run([{ type: 'check' }, { type: 'failure', phase: 'check', kind: 'benign', at: 2 }], avail)
  assert.deepEqual(quiet.releaseNotes, ['Faster startup'])
  const fatal = run([{ type: 'check' }, { type: 'failure', phase: 'check', kind: 'fatal', message: 'bad cert' }], avail)
  assert.deepEqual(fatal.releaseNotes, [])
  const none = run([{ type: 'check' }, { type: 'not-available', at: 3 }], avail)
  assert.deepEqual(none.releaseNotes, [])
})

test('just-updated preserves already-plain notes verbatim and dismiss-just-updated clears it idempotently', () => {
  const start = initialStatus('0.4.1')
  assert.equal(start.justUpdated, null)
  assert.equal(transition(start, { type: 'dismiss-just-updated' }), start)
  assert.equal(transition(start, { type: 'just-updated', from: '0.4.0', to: '' }), start)
  const noted = transition(start, {
    type: 'just-updated',
    from: '0.4.0',
    to: '0.4.1',
    notes: ['Keep <example> and &amp; verbatim', 42, '', 'Keep <example> and &amp; verbatim'],
  })
  assert.deepEqual(noted.justUpdated, { from: '0.4.0', to: '0.4.1', notes: ['Keep <example> and &amp; verbatim'] })
  const cleared = transition(noted, { type: 'dismiss-just-updated' })
  assert.equal(cleared.justUpdated, null)
  assert.equal(transition(cleared, { type: 'dismiss-just-updated' }), cleared)
})

// ── 설치 앞에 도는 대화가 걸음을 마치기를 기다린다(D903 결정 4) ─────────────────────────────────────────────────────────────────────────

const said = (state, waiting = 0) => ({ status: 200, json: { state, waiting, paused: 1, until: null } })

// start 와 polls 의 한 답은 값이거나, 답을 내거나 던지는 함수다. polls 의 마지막 답은 되풀이된다
function restRig({ work: counted = NONE, start = said('rested'), polls = [] } = {}) {
  const { deps, calls } = fakeDeps({ work: counted })
  const warned = []
  const shown = []
  const answer = async (item) => (typeof item === 'function' ? item() : item)
  let asked = 0
  Object.assign(deps, {
    log: { info: () => {}, warn: (message) => warned.push(message), error: () => {} },
    flushState: async () => { calls.push('flushState') },
    restStart: (seconds) => { calls.push(`restStart:${seconds}`); return answer(start) },
    restStatus: () => { calls.push('restStatus'); return answer(polls[Math.min(asked++, polls.length - 1)]) },
    restCancel: async () => { calls.push('restCancel'); return said('off') },
    onResting: (waiting) => shown.push(waiting),
  })
  return { deps, calls, warned, shown, count: (what) => calls.filter((call) => call === what).length }
}

test('the chats finish their steps after everything else is saved and before the work is counted again', async () => {
  const r = restRig({ work: work({ serverRuns: ['r1'] }), start: said('resting', 2), polls: [said('resting', 2), said('resting', 1), said('rested')] })
  r.deps.confirmUnsaved = async () => (r.calls.push('confirmUnsaved'), { proceed: true, finish: async () => { r.calls.push('finish') } })
  assert.deepEqual(await installUpdate(r.deps, { confirmed: { runs: ['r1'], terminals: [] } }), { ok: true })
  assert.deepEqual(r.calls, [
    'busyWork', 'confirmUnsaved', `stopRuns:r1:${core.STOP_RUNS_WAIT_MS}`, 'flushState',
    'restStart:90', 'restStatus', 'restStatus', 'restStatus',
    'busyWork', 'finish', 'beginQuit', `stopBackend:${core.BACKEND_GRACE_MS}`, 'quitAndInstall',
  ])
  assert.deepEqual(r.shown, [2, 2, 1, 0])
  assert.deepEqual(r.warned, [])
})

test('chats that rest at once are not waited for, and nothing is shown', async () => {
  for (const start of [said('rested'), said('off')]) {
    const r = restRig({ start })
    assert.deepEqual(await installUpdate(r.deps), { ok: true })
    assert.deepEqual([r.count('restStatus'), r.count('restCancel'), r.shown], [0, 0, [0]])
  }
})

test('an engine that does not say whether the chats rest never blocks the update', async () => {
  const fails = () => { throw new Error('ECONNREFUSED') }
  for (const start of [{ status: 404, json: { detail: 'Not Found' } }, { status: 503, json: null }, said('odd'), fails]) {
    const r = restRig({ start })
    assert.deepEqual(await installUpdate(r.deps), { ok: true })
    assert.deepEqual([r.count('restStatus'), r.count('restCancel'), r.warned.length], [0, 0, 1])
  }
  // 두 번 놓쳐도 다시 읽히면 계속 기다리고, 세 번 이어서 놓치면 그만 기다린다
  const r = restRig({ start: said('resting', 2), polls: [fails, { status: 503, json: null }, said('resting', 1), fails] })
  assert.deepEqual(await installUpdate(r.deps), { ok: true })
  assert.deepEqual([r.count('restStatus'), r.count('restCancel'), r.shown.at(-2), r.shown.at(-1)], [6, 0, 1, 0])
})

test('the update goes on ten seconds after the time it gave the chats', async () => {
  const r = restRig({ start: said('resting', 2), polls: [said('resting', 2)] })
  assert.deepEqual(await installUpdate(r.deps), { ok: true })
  assert.equal(r.count('restStatus'), (core.REST_SECONDS * 1000 + core.REST_OVERTIME_MS) / core.REST_POLL_MS)
  assert.match(r.warned.at(-1), /too long/)
  assert.deepEqual([r.count('restCancel'), r.shown.at(-1)], [0, 0])
})

test('Restart now ends the waiting, and Cancel puts the update off without an error', async () => {
  for (const [pressed, then] of [['now', 'cancel'], ['cancel', 'now']]) {
    const r = restRig({ start: said('resting', 2) })
    const choice = core.createRestChoice()
    r.deps.sleep = () => new Promise(() => {})                  // 사람이 누르기 전에는 끝나지 않는다
    r.deps.confirmUnsaved = async () => ({ proceed: true, finish: async () => { r.calls.push('finish') } })
    const installing = installUpdate(r.deps, { choice })
    await new Promise((resolve) => setImmediate(resolve))
    choice.choose(pressed)
    choice.choose(then)                                          // 먼저 누른 것만 듣는다
    const out = await installing
    assert.equal(r.shown.at(-1), 0)
    if (pressed === 'now') {
      assert.deepEqual(out, { ok: true })
      assert.deepEqual([r.count('restStatus'), r.count('restCancel'), r.count('quitAndInstall')], [0, 0, 1])
    } else {
      assert.deepEqual(out, { ok: false, cancelled: true, work: NONE })
      assert.deepEqual(r.calls, ['busyWork', 'flushState', 'restStart:90', 'restCancel'])
    }
  }
})

test('every way back lets the chats go on once, and nothing does after the point of no return', async () => {
  const lost = () => { throw new Error('the answer never came') }
  const second = (r, answer) => {
    let counted = 0
    r.deps.busyWork = async () => (counted++ ? answer() : work())
  }
  const back = [
    ['new work', (r) => second(r, () => work({ engineTurns: ['thread-new#run-1'] })), (out) => out.held === true],
    ['no count', (r) => second(r, () => work({ unknown: ['engine'] })), (out) => out.ok === false],
    ['a failed count', (r) => second(r, lost), (out) => out.ok === false],
  ]
  // 쉬게 하라는 말의 답을 받지 못했어도 엔진은 받았을 수 있다
  for (const start of [said('rested'), lost]) for (const [label, prepare, right] of back) {
    const r = restRig({ start })
    prepare(r)
    assert.ok(right(await installUpdate(r.deps)), label)
    assert.deepEqual([r.count('restCancel'), r.count('beginQuit')], [1, 0], label)
  }

  const thrown = restRig({ start: said('resting', 1) })
  thrown.deps.onResting = lost
  await assert.rejects(() => installUpdate(thrown.deps), /never came/)
  assert.deepEqual([thrown.count('restCancel'), thrown.count('beginQuit')], [1, 0])

  const late = restRig()
  late.deps.quitAndInstall = lost
  await assert.rejects(() => installUpdate(late.deps), /never came/)
  assert.deepEqual([late.count('restCancel'), late.count('beginQuit')], [0, 1])

  // 다시 잇지 못해도 까닭은 그대로 돌려준다
  const stuck = restRig()
  second(stuck, () => work({ unknown: ['engine'] }))
  stuck.deps.restCancel = lost
  assert.equal((await installUpdate(stuck.deps)).ok, false)
  assert.match(stuck.warned.at(-1), /could not let the chats go on/)
})

test('the window hears how many chats are left only while an update is ready, and a cancelled one is no error', () => {
  const ready = downloaded(true)
  assert.equal(ready.resting, null)
  const waits = transition(ready, { type: 'resting', waiting: 2 })
  assert.deepEqual(waits.resting, { waiting: 2 })
  assert.equal(transition(waits, { type: 'resting', waiting: 2 }), waits)                      // 같은 수는 창에 다시 알리지 않는다
  assert.equal(transition(waits, { type: 'resting', waiting: 0 }).resting, null)
  assert.equal(transition(ready, { type: 'resting', waiting: 0 }), ready)
  const off = transition(waits, { type: 'install-cancelled', quiet: true })
  assert.deepEqual([off.status, off.restart, off.held, off.resting, off.error], ['downloaded', false, null, null, null])
  const available = offer()
  assert.equal(transition(available, { type: 'resting', waiting: 1 }), available)
})
