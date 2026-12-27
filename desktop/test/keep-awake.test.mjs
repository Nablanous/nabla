// WP49 - 실제 전원 API 대신 핸들 집합을 써서 조건부 획득과 회수를 잰다. 반복 보고가 핸들을 새로 만들거나,
// 끈 뒤 늦게 온 작업 보고가 종료된 컨트롤러를 되살리지 못해야 한다.
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { test } from 'node:test'

const require = createRequire(import.meta.url)
const { createKeepAwake, createKeepAwakeBridge } = require('../src/keep-awake.js')

function rig({ supported = true, saved, ...over } = {}) {
  const calls = { start: [], stop: [], write: [], states: [] }
  const live = new Set()
  let next = 0 // Electron 의 유효한 첫 핸들 0을 falsy 라고 놓치지 않아야 한다.
  const deps = {
    supported,
    powerSaveBlocker: {
      start(kind) { const id = next++; calls.start.push({ kind, id }); live.add(id); return id },
      stop(id) { calls.stop.push(id); assert.ok(live.delete(id), 'only a live blocker may be stopped') },
      isStarted(id) { return live.has(id) },
    },
    readEnabled: () => saved,
    writeEnabled: (enabled) => calls.write.push(enabled),
    onState: (state) => calls.states.push(state),
    ...over,
  }
  return { deps, calls, live }
}

test('a packaged installation defaults on, but acquires only while work is active', () => {
  const r = rig()
  const awake = createKeepAwake(r.deps)
  assert.deepEqual(awake.getState(), { supported: true, enabled: true, active: false })
  assert.deepEqual(r.calls.start, [])
  assert.deepEqual(r.calls.write, [])

  awake.setWorking(true)
  assert.deepEqual(awake.getState(), { supported: true, enabled: true, active: true })
  assert.deepEqual(r.calls.start, [{ kind: 'prevent-app-suspension', id: 0 }])
  assert.equal(r.live.size, 1)
  awake.setWorking(false)
  assert.deepEqual(awake.getState(), { supported: true, enabled: true, active: false })
  assert.deepEqual(r.calls.stop, [0])
  assert.equal(r.live.size, 0)
})

test('repeated activity reports reuse one blocker and idle or reset releases it once', () => {
  const r = rig()
  const awake = createKeepAwake(r.deps)
  for (let i = 0; i < 10; i += 1) awake.setWorking(true)
  assert.equal(r.calls.start.length, 1)
  awake.setWorking(false)
  awake.setWorking(false)
  awake.reset()
  assert.deepEqual(r.calls.stop, [0])

  awake.setWorking(true)
  awake.reset()
  awake.reset()
  assert.deepEqual(r.calls.start.map(({ id }) => id), [0, 1])
  assert.deepEqual(r.calls.stop, [0, 1])
  assert.equal(r.live.size, 0)
  assert.equal(awake.getState().enabled, true)
})

test('off is persisted and releases immediately; enabling during work reacquires exactly once', () => {
  const r = rig()
  const awake = createKeepAwake(r.deps)
  awake.setWorking(true)
  awake.setEnabled(false)
  awake.setEnabled(false)
  assert.deepEqual(awake.getState(), { supported: true, enabled: false, active: false })
  assert.deepEqual(r.calls.stop, [0])
  assert.deepEqual(r.calls.write, [false])
  awake.setWorking(true)
  assert.equal(r.live.size, 0)

  awake.setEnabled(true)
  awake.setEnabled(true)
  assert.deepEqual(awake.getState(), { supported: true, enabled: true, active: true })
  assert.deepEqual(r.calls.write, [false, true])
  assert.equal(r.calls.start.length, 2)
  awake.dispose()
  assert.equal(r.live.size, 0)
})

test('an explicitly saved opt-out survives a new controller', () => {
  const r = rig({ saved: false })
  const awake = createKeepAwake(r.deps)
  awake.setWorking(true)
  assert.deepEqual(awake.getState(), { supported: true, enabled: false, active: false })
  assert.deepEqual(r.calls.start, [])
  awake.setEnabled(true)
  assert.equal(awake.getState().active, true)
  assert.deepEqual(r.calls.write, [true])
  awake.dispose()
})

test('a browser or development shell never starts a blocker or writes the installation setting', () => {
  const r = rig({ supported: false })
  const awake = createKeepAwake(r.deps)
  awake.setWorking(true)
  awake.setEnabled(false)
  awake.setEnabled(true)
  awake.reset()
  awake.dispose()
  assert.equal(awake.getState().supported, false)
  assert.equal(awake.getState().active, false)
  assert.deepEqual(r.calls.start, [])
  assert.deepEqual(r.calls.stop, [])
  assert.deepEqual(r.calls.write, [])
})

test('dispose is terminal and idempotent, including late work reports and setting changes', () => {
  const r = rig()
  const awake = createKeepAwake(r.deps)
  awake.setWorking(true)
  awake.dispose()
  awake.dispose()
  awake.setWorking(true)
  awake.setEnabled(false)
  awake.setEnabled(true)
  awake.reset()
  assert.equal(awake.getState().active, false)
  assert.equal(r.calls.start.length, 1)
  assert.deepEqual(r.calls.stop, [0])
  assert.equal(r.live.size, 0)
})

test('invalid controller inputs throw before changing a blocker or the stored choice', () => {
  const r = rig()
  const awake = createKeepAwake(r.deps)
  for (const value of [undefined, null, 0, 1, '', 'false', [], {}, { enabled: true }]) {
    assert.throws(() => awake.setEnabled(value), TypeError)
    assert.throws(() => awake.setWorking(value), TypeError)
  }
  assert.deepEqual(awake.getState(), { supported: true, enabled: true, active: false })
  assert.deepEqual(r.calls.start, [])
  assert.deepEqual(r.calls.write, [])
})

function bridgeRig(over = {}) {
  const r = rig(over)
  const handlers = new Map()
  const pushes = []
  const awake = createKeepAwakeBridge({
    ...r.deps,
    ipcMain: { handle: (channel, fn) => { assert.ok(!handlers.has(channel)); handlers.set(channel, fn) } },
    isAppSender: (event) => event?.trusted === true,
    pushState: (channel, state) => pushes.push({ channel, state }),
    ...over,
  })
  const invoke = (channel, payload, trusted = true) => handlers.get(channel)({ trusted }, payload)
  return { ...r, awake, handlers, pushes, invoke }
}

test('the bridge exposes only get, enabled and working requests and publishes actual active state', async () => {
  const r = bridgeRig()
  assert.deepEqual([...r.handlers.keys()].sort(), ['keep-awake:enabled', 'keep-awake:get', 'keep-awake:working'])
  assert.deepEqual(await r.invoke('keep-awake:get'), { supported: true, enabled: true, active: false })
  assert.deepEqual(await r.invoke('keep-awake:working', { working: true }), { supported: true, enabled: true, active: true })
  assert.deepEqual(r.pushes.at(-1), { channel: 'keep-awake:state', state: { supported: true, enabled: true, active: true } })
  assert.deepEqual(await r.invoke('keep-awake:enabled', { enabled: false }), { supported: true, enabled: false, active: false })
  assert.deepEqual(r.pushes.at(-1), { channel: 'keep-awake:state', state: { supported: true, enabled: false, active: false } })
  assert.equal(r.live.size, 0)
})

test('untrusted frames cannot read or change the choice or work state', async () => {
  const r = bridgeRig()
  const badCalls = [
    ['keep-awake:get', undefined],
    ['keep-awake:enabled', { enabled: false }],
    ['keep-awake:working', { working: true }],
  ]
  for (const [channel, payload] of badCalls) {
    await assert.rejects(async () => r.invoke(channel, payload, false), /not allowed|not permitted|denied/i)
  }
  assert.deepEqual(r.awake.getState(), { supported: true, enabled: true, active: false })
  assert.deepEqual(r.calls.start, [])
  assert.deepEqual(r.calls.write, [])
})

test('malformed IPC payloads cannot become truthy work or a persisted opt-in', async () => {
  const r = bridgeRig()
  for (const field of ['enabled', 'working']) {
    for (const payload of [undefined, null, true, false, 1, 'true', [], {}, { [field]: null }, { [field]: 1 },
      { [field]: 'false' }, { [field]: true, extra: true }, { other: true }]) {
      await assert.rejects(async () => r.invoke(`keep-awake:${field}`, payload), TypeError)
    }
  }
  for (const payload of [null, {}, [], true, { working: true }]) {
    await assert.rejects(async () => r.invoke('keep-awake:get', payload), TypeError)
  }
  assert.deepEqual(r.awake.getState(), { supported: true, enabled: true, active: false })
  assert.deepEqual(r.calls.start, [])
  assert.deepEqual(r.calls.write, [])
})

test('a backend that is no longer alive refuses late activity and releases an existing blocker', async () => {
  let canWork = true
  const r = bridgeRig({ canWork: () => canWork })
  await r.invoke('keep-awake:working', { working: true })
  assert.equal(r.live.size, 1)
  canWork = false
  await r.invoke('keep-awake:working', { working: true })
  assert.equal(r.live.size, 0)
  assert.equal(r.awake.getState().active, false)
  assert.deepEqual(r.calls.stop, [0])
})
