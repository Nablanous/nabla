// 한가한 시간 읽어두기(D927)의 차례 · 사람의 손에 물러남 · 숨은 창 · 멈췄다 잇기 · 다시 도는 때 · 이어지지 않은 컴퓨터를 빼는 규칙.
import test from 'node:test'
import assert from 'node:assert/strict'
import { buildReadAheadSteps, createReadAheadController } from '../../src/lib/readAheadPlan.js'

function createFakeScheduler() {
  let idleQueue = []
  let timers = []
  let nextId = 1
  return {
    scheduleIdle(cb) {
      const id = nextId++
      idleQueue.push({ id, cb })
      return id
    },
    cancelIdle(id) {
      idleQueue = idleQueue.filter((item) => item.id !== id)
    },
    setTimer(cb, ms) {
      const id = nextId++
      timers.push({ id, cb, ms })
      return id
    },
    clearTimer(id) {
      timers = timers.filter((item) => item.id !== id)
    },
    flushTimer() {
      const item = timers.shift()
      if (item) item.cb()
      return Boolean(item)
    },
    flushOneIdle() {
      const item = idleQueue.shift()
      if (item) item.cb()
      return Boolean(item)
    },
    idleCount: () => idleQueue.length,
    timerCount: () => timers.length,
    waits: () => timers.map((item) => item.ms),
  }
}

const settle = async () => { for (let i = 0; i < 6; i += 1) await Promise.resolve() }

test('orders code first, then local answers, then connected own computers only', async () => {
  const ran = []
  const hosts = [
    { deviceId: 'self-1', isSelf: true, connected: true },
    { deviceId: 'off-1', isSelf: false, connected: false },
    { deviceId: 'studio-1', isSelf: false, connected: true },
  ]
  const steps = buildReadAheadSteps({
    codeSteps: [
      { name: 'code:workspace', run: async () => { ran.push('code:workspace') } },
      { name: 'code:agent-hub', run: async () => { ran.push('code:agent-hub') } },
    ],
    localSteps: [
      { name: 'local:registry', run: async () => { ran.push('local:registry') } },
      { name: 'local:tasks', run: async () => { ran.push('local:tasks') } },
    ],
    remoteHosts: hosts,
    remoteStepsForHost: (host) => [
      { name: `remote:${host.deviceId}:orgs`, run: async () => { ran.push(`remote:${host.deviceId}:orgs`) } },
      { name: `remote:${host.deviceId}:last-room`, run: async () => { ran.push(`remote:${host.deviceId}:last-room`) } },
      { name: `remote:${host.deviceId}:agent-hub`, run: async () => { ran.push(`remote:${host.deviceId}:agent-hub`) } },
      { name: `remote:${host.deviceId}:routines`, run: async () => { ran.push(`remote:${host.deviceId}:routines`) } },
    ],
  })

  assert.deepEqual(steps.map((s) => s.name), [
    'code:workspace',
    'code:agent-hub',
    'local:registry',
    'local:tasks',
    'remote:studio-1:orgs',
    'remote:studio-1:last-room',
    'remote:studio-1:agent-hub',
    'remote:studio-1:routines',
  ])
  assert.equal(steps.some((s) => s.deviceId === 'off-1' || s.deviceId === 'self-1'), false)
})

test('runs one step at a time per idle turn, yields to the person and goes on once they are quiet', async () => {
  const sched = createFakeScheduler()
  let fireClick = null
  let inFlight = 0
  let maxConcurrency = 0
  const ran = []
  let releaseStep1 = null

  const ctrl = createReadAheadController({
    resolveSteps: () => [
      {
        name: 'step-1',
        run: () => new Promise((resolve) => {
          inFlight += 1
          maxConcurrency = Math.max(maxConcurrency, inFlight)
          ran.push('step-1')
          releaseStep1 = () => { inFlight -= 1; resolve() }
        }),
      },
      { name: 'step-2', run: async () => { ran.push('step-2') } },
      { name: 'step-3', run: async () => { ran.push('step-3') } },
    ],
    scheduleIdle: sched.scheduleIdle,
    cancelIdle: sched.cancelIdle,
    setTimer: sched.setTimer,
    clearTimer: sched.clearTimer,
    onUserAction: (fn) => { fireClick = fn; return () => { fireClick = null } },
    initialDelayMs: 2_500,
  })

  ctrl.start()
  assert.equal(sched.timerCount(), 1)
  assert.equal(sched.idleCount(), 0)
  sched.flushTimer()
  assert.equal(sched.idleCount(), 1)

  sched.flushOneIdle()
  assert.deepEqual(ran, ['step-1'])
  assert.equal(sched.idleCount(), 0)
  assert.equal(maxConcurrency, 1)

  // 도는 단계는 끝까지 가지만 그 뒤 단계는 손이 멎을 때까지 시작하지 않는다
  fireClick()
  assert.deepEqual(sched.waits(), [4_000])
  releaseStep1()
  await settle()
  assert.equal(ctrl.isActive(), true)
  assert.equal(sched.idleCount(), 0)
  assert.deepEqual(ran, ['step-1'])

  // 그사이 또 눌렀으면 그때부터 다시 센다 - 기다림은 늘 하나다
  fireClick()
  fireClick()
  assert.deepEqual(sched.waits(), [4_000])
  sched.flushTimer()
  sched.flushOneIdle()
  await settle()
  assert.deepEqual(ran, ['step-1', 'step-2'])

  // 쉬는 틈에 잡아 둔 단계도 누르면 물린다
  assert.equal(sched.idleCount(), 1)
  fireClick()
  assert.equal(sched.idleCount(), 0)
  sched.flushTimer()
  sched.flushOneIdle()
  await settle()
  assert.deepEqual(ran, ['step-1', 'step-2', 'step-3'])
  assert.equal(ctrl.isActive(), false)
})

test('a click before the first step moves the start, and the steps are gathered only then', async () => {
  const sched = createFakeScheduler()
  let fireClick = null
  let gathered = 0
  const ctrl = createReadAheadController({
    resolveSteps: () => { gathered += 1; return [{ name: 'one', run: async () => {} }] },
    ...sched,
    onUserAction: (fn) => { fireClick = fn; return () => { fireClick = null } },
  })
  ctrl.start()
  assert.deepEqual(sched.waits(), [2_500])
  fireClick()
  assert.deepEqual(sched.waits(), [4_000])
  assert.equal(gathered, 0)
  sched.flushTimer()
  assert.equal(gathered, 1)
  ctrl.stop()
  assert.equal(fireClick, null)
  assert.equal(sched.idleCount(), 0)
})

test('stopping keeps the place, and starting again goes on from there', async () => {
  const sched = createFakeScheduler()
  const ran = []
  let gathered = 0
  let release = null
  const ctrl = createReadAheadController({
    resolveSteps: () => {
      gathered += 1
      return [
        { name: 'a', run: () => new Promise((resolve) => { ran.push('a'); release = resolve }) },
        { name: 'b', run: async () => { ran.push('b') } },
      ]
    },
    ...sched,
    initialDelayMs: 0,
  })
  ctrl.start()
  sched.flushOneIdle()
  ctrl.stop()                                  // 설정 창이 덮었다
  const stillRunning = ctrl.start()            // 도는 단계가 있는 동안 다시 시작해도 둘이 함께 돌지 않는다
  assert.equal(sched.idleCount(), 0)
  release([{ name: 'a-more', run: async () => { ran.push('a-more') } }])
  await settle()
  for (let i = 0; i < 2; i += 1) { sched.flushOneIdle(); await settle() }
  assert.deepEqual(ran, ['a', 'a-more', 'b'])
  assert.equal(gathered, 1)
  stillRunning()
})

test('pauses while window is hidden and resumes when visible again', async () => {
  const sched = createFakeScheduler()
  let hidden = true
  let fireVis = null
  const ran = []

  const ctrl = createReadAheadController({
    resolveSteps: () => [
      { name: 's1', run: async () => { ran.push('s1') } },
      { name: 's2', run: async () => { ran.push('s2') } },
    ],
    scheduleIdle: sched.scheduleIdle,
    cancelIdle: sched.cancelIdle,
    setTimer: sched.setTimer,
    clearTimer: sched.clearTimer,
    isHidden: () => hidden,
    onVisibilityChange: (fn) => { fireVis = fn; return () => { fireVis = null } },
    initialDelayMs: 0,
  })

  ctrl.start()
  assert.equal(sched.idleCount(), 0)
  assert.deepEqual(ran, [])

  hidden = false
  fireVis()
  assert.equal(sched.idleCount(), 1)
  sched.flushOneIdle()
  await settle()
  assert.deepEqual(ran, ['s1'])
  assert.equal(sched.idleCount(), 1)

  hidden = true
  fireVis()
  assert.equal(sched.idleCount(), 0)

  hidden = false
  fireVis()
  assert.equal(sched.idleCount(), 1)
  sched.flushOneIdle()
  await settle()
  assert.deepEqual(ran, ['s1', 's2'])
})

test('respects cooldown so read-ahead does not run again within a few minutes until reset', async () => {
  const sched = createFakeScheduler()
  let now = 10_000
  const ran = []

  const ctrl = createReadAheadController({
    resolveSteps: () => [{ name: 'once', run: async () => { ran.push(now) } }],
    scheduleIdle: sched.scheduleIdle,
    cancelIdle: sched.cancelIdle,
    setTimer: sched.setTimer,
    clearTimer: sched.clearTimer,
    now: () => now,
    cooldownMs: 300_000,
    initialDelayMs: 0,
  })

  ctrl.start()
  sched.flushOneIdle()
  await settle()
  assert.equal(ran.length, 1)

  // 1분 뒤에는 쿨다운 안이라 다시 돌지 않는다
  now += 60_000
  ctrl.start()
  assert.equal(sched.idleCount(), 0)

  // 끝난 지 5분이 지나면 처음부터 다시 돈다
  now += 300_000
  ctrl.start()
  assert.equal(sched.idleCount(), 1)
  sched.flushOneIdle()
  await settle()
  assert.equal(ran.length, 2)

  // reset(로그아웃) 후에는 바로 다시 시작할 수 있다
  ctrl.reset()
  ctrl.start()
  assert.equal(sched.idleCount(), 1)
})
