// WP49 - 화면이 셸에 보내는 값은 실제 활동 접기의 결과여야 한다. 열린 터미널이나 과거 run 은 작업 중의 증거가 아니다.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { hasWorkingSessions } from '../../frontend/src/lib/keepAwakeActivity.js'

const idle = () => ({ anyLive: false, busyAgents: new Set(), waitingAgents: new Set(), waitingRuns: [] })

test('empty activity and terminals do not request keep-awake', () => {
  assert.equal(hasWorkingSessions(undefined), false)
  assert.equal(hasWorkingSessions(idle(), []), false)
})

test('each Running or Waiting activity signal independently requests keep-awake', () => {
  for (const activity of [
    { anyLive: true },
    { busyAgents: new Set(['agent-a']) },
    { waitingAgents: new Set(['agent-a']) },
    { waitingRuns: [{ run_id: 'waiting-run', node: 'approval' }] },
  ]) assert.equal(hasWorkingSessions({ ...idle(), ...activity }), true)
})

test('a standalone live terminal requests keep-awake only during its working turn', () => {
  const terminal = { id: 'term-a', alive: true, turn: 'working' }
  assert.equal(hasWorkingSessions(idle(), [terminal]), true)
  for (const over of [{ turn: 'waiting' }, { turn: 'idle' }, { turn: null }, { turn: undefined }, { alive: false }, { alive: 1 }]) {
    assert.equal(hasWorkingSessions(idle(), [{ ...terminal, ...over }]), false)
  }
})

test('login and run-owned terminals cannot keep a completed run awake on their own', () => {
  for (const over of [{ login: true }, { run_id: 'finished-run' }]) {
    assert.equal(hasWorkingSessions(idle(), [{ id: 'term-a', alive: true, turn: 'working', ...over }]), false)
  }
})

test('one live session is sufficient while inactive neighbors and missing terminal rows are ignored', () => {
  const terminals = [null, {}, { alive: true, turn: 'waiting' }, { alive: true, turn: 'working', login: true }, { alive: true, turn: 'working' }]
  assert.equal(hasWorkingSessions(idle(), terminals), true)
  assert.equal(hasWorkingSessions(idle(), terminals.slice(0, -1)), false)
})
