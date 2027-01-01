// lastSeen 메모리 SWR 저장소 순수 동작 시험(D927).
import test from 'node:test'
import assert from 'node:assert/strict'
import { bindLastSeenEvents, createLastSeenStore } from '../../src/lib/lastSeen.js'

function deferred() {
  let resolve, reject
  const promise = new Promise((res, rej) => { resolve = res; reject = rej })
  return { promise, resolve, reject }
}

test('keeps bounded LRU entries and promotes recently accessed keys', () => {
  let t = 100
  const store = createLastSeenStore({ maxEntries: 3, now: () => ++t })
  store.set('a', 1)
  store.set('b', 2)
  store.set('c', 3)
  assert.equal(store.get('a'), 1)
  store.set('d', 4)
  assert.equal(store.size(), 3)
  assert.equal(store.has('b'), false)
  assert.deepEqual(store.keys(), ['c', 'a', 'd'])
})

test('deduplicates concurrent reads for the same key and notifies subscribers', async () => {
  const store = createLastSeenStore()
  const gate = deferred()
  let calls = 0
  let notifications = 0
  const unsub = store.subscribe('hub:local', () => { notifications += 1 })

  const p1 = store.read('hub:local', () => { calls += 1; return gate.promise }, { scopes: ['local'] })
  const p2 = store.read('hub:local', () => { calls += 1; return Promise.resolve('never') })

  assert.equal(calls, 1)
  assert.equal(p1, p2)
  assert.equal(store.snapshot('hub:local').loading, true)
  assert.equal(store.snapshot('hub:local').has, false)

  gate.resolve({ count: 7 })
  const res = await p1
  assert.deepEqual(res, { count: 7 })
  assert.equal(store.snapshot('hub:local').has, true)
  assert.equal(store.snapshot('hub:local').loading, false)
  assert.deepEqual(store.snapshot('hub:local').value, { count: 7 })
  assert.ok(notifications >= 2)
  unsub()
})

test('respects maxAgeMs unless force is true', async () => {
  let now = 1_000
  const store = createLastSeenStore({ now: () => now })
  let calls = 0
  const read = () => store.read('k', () => { calls += 1; return Promise.resolve(`v${calls}`) }, { maxAgeMs: 5_000 })

  assert.equal(await read(), 'v1')
  now += 2_000
  assert.equal(await read(), 'v1')
  assert.equal(calls, 1)

  const forced = await store.read('k', () => { calls += 1; return Promise.resolve(`v${calls}`) }, { maxAgeMs: 5_000, force: true })
  assert.equal(forced, 'v2')
  assert.equal(calls, 2)

  now += 6_000
  assert.equal(await read(), 'v3')
  assert.equal(calls, 3)
})

test('ignores late answers after forgetAll, forgetScope, or forgetKey', async () => {
  const store = createLastSeenStore()
  const g1 = deferred()
  const g2 = deferred()
  const g3 = deferred()

  const p1 = store.read('local:runs', () => g1.promise, { scopes: ['local'] })
  const p2 = store.read('computer:dev-1:hub', () => g2.promise, { scopes: ['remote', 'computer:dev-1'] })
  const p3 = store.read('computer:dev-2:hub', () => g3.promise, { scopes: ['remote', 'computer:dev-2'] })

  store.forgetScope('computer:dev-1')
  g2.resolve({ agents: ['secret'] })
  await p2
  assert.equal(store.has('computer:dev-1:hub'), false)

  g3.resolve({ agents: ['ok'] })
  await p3
  assert.deepEqual(store.peek('computer:dev-2:hub'), { agents: ['ok'] })

  store.forgetKey('local:runs')
  g1.resolve({ runs: [1] })
  await p1
  assert.equal(store.has('local:runs'), false)

  const g4 = deferred()
  const p4 = store.read('computer:dev-2:hub', () => g4.promise, { scopes: ['remote', 'computer:dev-2'], force: true })
  store.forgetAll()
  assert.equal(store.size(), 0)
  g4.resolve({ agents: ['stale'] })
  await p4
  assert.equal(store.has('computer:dev-2:hub'), false)
})

test('drops remembered value when shouldDrop flags access loss, keeps it on transient errors', async () => {
  const store = createLastSeenStore()
  store.set('computer:dev-1:hub', { agents: ['a'] }, { scopes: ['remote', 'computer:dev-1'] })
  store.set('computer:dev-1:routines', { routines: ['r'] }, { scopes: ['remote', 'computer:dev-1'] })

  await assert.rejects(
    store.read('computer:dev-1:hub', () => Promise.reject(new Error('offline')), {
      scopes: ['remote', 'computer:dev-1'],
      shouldDrop: (err) => err?.code === 'client_not_approved',
    }),
  )
  assert.deepEqual(store.peek('computer:dev-1:hub'), { agents: ['a'] })

  const revoked = Object.assign(new Error('revoked'), { code: 'client_not_approved' })
  await assert.rejects(
    store.read('computer:dev-1:hub', () => Promise.reject(revoked), {
      scopes: ['remote', 'computer:dev-1'],
      shouldDrop: (err) => (err?.code === 'client_not_approved' ? 'computer:dev-1' : false),
    }),
  )
  assert.equal(store.has('computer:dev-1:hub'), false)
  assert.equal(store.has('computer:dev-1:routines'), false)
})

test('prevents an older forced read from overwriting a newer read', async () => {
  const store = createLastSeenStore()
  const slow = deferred()
  const fast = deferred()

  const pSlow = store.read('k', () => slow.promise)
  const pFast = store.read('k', () => fast.promise, { force: true })

  fast.resolve('newer')
  await pFast
  assert.equal(store.peek('k'), 'newer')

  slow.resolve('older')
  await pSlow
  assert.equal(store.peek('k'), 'newer')
})

test('bindLastSeenEvents clears matching scopes on auth, connect, and access events', () => {
  const store = createLastSeenStore()
  const listeners = new Map()
  const fakeWindow = {
    addEventListener(name, fn) { listeners.set(name, fn) },
    removeEventListener(name) { listeners.delete(name) },
  }
  const unbind = bindLastSeenEvents(store, fakeWindow)

  const seed = () => {
    store.set('local:runs', [1], { scopes: ['local'] })
    store.set('org:o1:sub', [2], { scopes: ['org', 'org:o1'] })
    store.set('org:o2:sub', [3], { scopes: ['org', 'org:o2'] })
    store.set('computer:d1:hub', [4], { scopes: ['remote', 'computer:d1'] })
    store.set('computer:d2:hub', [5], { scopes: ['remote', 'computer:d2'] })
  }

  seed()
  listeners.get('nabla:access-lost')({ detail: { deviceId: 'd1' } })
  assert.equal(store.has('computer:d1:hub'), false)
  assert.equal(store.has('computer:d2:hub'), true)

  listeners.get('nabla:access-lost')({ detail: { orgId: 'o1' } })
  assert.equal(store.has('org:o1:sub'), false)
  assert.equal(store.has('org:o2:sub'), true)

  listeners.get('nabla:access-version')({})
  assert.equal(store.has('org:o2:sub'), false)
  assert.equal(store.has('local:runs'), true)

  listeners.get('nabla:connect-auth-changed')({})
  assert.equal(store.has('computer:d2:hub'), false)
  assert.equal(store.has('local:runs'), true)

  seed()
  const events = []
  const off = store.onForget((ev) => events.push(ev))
  listeners.get('nabla:auth-required')({})
  assert.equal(store.size(), 0)
  assert.equal(events.at(-1)?.type, 'all')

  off()
  unbind()
  assert.equal(listeners.size, 0)
})
