// 로그인보다 먼저 그린 화면의 요청(D795) - 입구가 로그인을 마칠 때까지 떠나지 않고, 떠날 때는 온 차례 그대로다. 입구의 길만 지나가고, 그만둔 요청은 기다리지 않는다.
import assert from 'node:assert/strict'
import { test } from 'node:test'

globalThis.window ??= { location: { origin: 'http://127.0.0.1', search: '' }, addEventListener() {}, dispatchEvent() {} }
globalThis.location ??= globalThis.window.location
const { apiFetch, holdRequests, requestsOpen } = await import('../../src/api.js')

const turn = () => new Promise((resolve) => { setTimeout(resolve, 0) })

test('requests wait for the sign-in, the sign-in itself does not', async (t) => {
  const sent = []
  t.mock.method(globalThis, 'fetch', async (url) => { sent.push(url); return new Response('{}', { status: 200 }) })
  await requestsOpen()                                                    // 붙잡지 않은 판은 기다리지 않는다
  const release = holdRequests()
  let open = false
  requestsOpen().then(() => { open = true })
  const waiting = ['/api/tasks', '/api/runs/active'].map((url) => apiFetch(url))
  await apiFetch('/api/auth/status')
  await turn()
  assert.deepEqual(sent, ['/api/auth/status'])
  assert.equal(open, false)

  release()
  await Promise.all(waiting)
  assert.deepEqual(sent, ['/api/auth/status', '/api/tasks', '/api/runs/active'])
  assert.equal(open, true)
  await apiFetch('/api/tasks')
  assert.equal(sent.length, 4)
})

test('a request given up while it waits never leaves', async (t) => {
  const sent = []
  t.mock.method(globalThis, 'fetch', async (url) => { sent.push(url); return new Response('{}', { status: 200 }) })
  const release = holdRequests()
  const leaving = new AbortController()
  const gone = apiFetch('/api/tasks', { signal: leaving.signal })
  leaving.abort()
  await assert.rejects(gone, { name: 'AbortError' })
  release()
  await turn()
  assert.deepEqual(sent, [])
})
