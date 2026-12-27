// 실제 useRun을 실행하되 요청 순서와 언마운트 시점은 시험에서 정한다.
import assert from 'node:assert/strict'
import { registerHooks } from 'node:module'
import test from 'node:test'

const react = `
  export const useCallback = fn => fn
  export const useRef = current => ({ current })
  export const useEffect = fn => { globalThis.unmountRun = fn() }
  export const useState = initial => [initial, value => globalThis.updates.push(value)]
`
const api = `
  export const api = {
    createRun: () => new Promise((resolve, reject) => globalThis.requests.push({ resolve, reject })),
    streamUrl: id => id,
    run: async (id, since) => { globalThis.reads.push([id, since]); return globalThis.finishedRun },
    stopRun: () => { throw Error('Unexpected server stop') },
  }
  export const checkStreamAuth = async () => {}
`
const hooks = registerHooks({
  resolve(id, context, next) {
    const source = id === 'react' ? react : id === '../api.js' ? api : null
    return source ? { shortCircuit: true, url: 'data:text/javascript,' + encodeURIComponent(source) } : next(id, context)
  },
})
const { batchPace, useRun } = await import('../../src/lib/useRun.js')
hooks.deregister()

function mount(t) {
  const sockets = []
  const previous = globalThis.WebSocket
  globalThis.requests = []
  globalThis.updates = []
  globalThis.WebSocket = class {
    constructor(id) { this.id = id; sockets.push(this) }
    close() { this.closed = true }
  }
  t.after(() => {
    globalThis.WebSocket = previous
    delete globalThis.requests
    delete globalThis.updates
    delete globalThis.unmountRun
  })
  return { run: useRun(), sockets, requests: globalThis.requests, updates: globalThis.updates, unmount: globalThis.unmountRun }
}

for (const leave of ['reset', 'unmount']) {
  test(`a late createRun after ${leave} opens no socket and makes no state updates`, async (t) => {
    const { run, sockets, requests, updates, unmount } = mount(t)
    const pending = run.start({})
    if (leave === 'reset') run.reset()
    else unmount()
    updates.length = 0
    requests[0].resolve({ run_id: 'still-on-server', warnings: ['old'] })
    assert.equal(await pending, null)
    assert.deepEqual(sockets, [])
    assert.deepEqual(updates, [])
  })
}

test('the latest start owns the stream even when responses arrive in reverse order', async (t) => {
  const { run, sockets, requests, updates, unmount } = mount(t)
  const first = run.start({})
  const second = run.start({})
  requests[1].resolve({ run_id: 'second', warnings: ['current'] })
  assert.equal(await second, 'second')
  requests[0].resolve({ run_id: 'first', warnings: ['old'] })
  assert.equal(await first, null)
  assert.deepEqual(updates.at(-1), ['current'])
  assert.deepEqual(sockets.map(s => s.id), ['second'])
  unmount()
  assert.ok(sockets[0].closed)
})

test('explicit attachment supersedes pending starts and stale errors stay off the current screen', async (t) => {
  const { run, sockets, requests } = mount(t)
  const pending = run.start({})
  run.attach('resumed')
  requests[0].resolve({ run_id: 'superseded' })
  assert.equal(await pending, null)
  assert.deepEqual(sockets.map(s => s.id), ['resumed'])
  const stale = run.start({})
  run.reset()
  requests[1].reject(Error('stale'))
  assert.equal(await stale, null)
  assert.ok(sockets[0].closed)
  const current = run.start({})
  requests[2].reject(Error('current'))
  await assert.rejects(current, /current/)
})

test('events that come together keep their order, and the result of a very large run is read instead of sent', async (t) => {
  const { run, sockets, updates } = mount(t)
  Object.assign(globalThis, { reads: [], finishedRun: { run_id: 'big', status: 'completed', totals: { calls: 9000 } } })
  t.after(() => { delete globalThis.reads; delete globalThis.finishedRun })
  run.attach('big')
  const [ws] = sockets
  const says = (frame) => ws.onmessage({ data: JSON.stringify(frame) })
  says({ event: 'batch', events: [{ event: 'node_start', n: 1 }, { event: 'node_end', n: 2 }] })
  says({ event: 'node_start', n: 3 })
  updates.length = 0
  says({ event: 'result', run_id: 'big' })
  assert.equal(updates.length, 1, 'the waiting events are shown, and the run is not over before its record is here')
  assert.deepEqual(updates[0]([]).map((ev) => [ev.event, ev.n, typeof ev._t]), [['node_start', 1, 'number'], ['node_end', 2, 'number'], ['node_start', 3, 'number']])
  await ws.onclose()
  assert.deepEqual(globalThis.reads, [['big', 3]])
  assert.deepEqual(updates.slice(1), [globalThis.finishedRun, 'done'])
})

test('a result that carries the run ends it at once', (t) => {
  const { run, sockets, updates } = mount(t)
  run.attach('small')
  updates.length = 0
  sockets[0].onmessage({ data: JSON.stringify({ event: 'result', run: { run_id: 'small', status: 'stopped' } }) })
  assert.deepEqual(updates, [{ run_id: 'small', status: 'stopped' }, 'stopped'])
})

test('a screen that draws slowly takes the events less often', () => {
  assert.deepEqual([0, 10, 60, 200, 5000].map(batchPace), [50, 50, 180, 600, 1000])
})
