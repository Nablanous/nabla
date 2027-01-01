// 앱보다 먼저 여는 문(D795)을 셸이 두드리는 법 - 포트가 열리는 순간을 곧바로 알고, 이 실행의 표지가 돌아올 때만 창에 주소를 준다.
import assert from 'node:assert/strict'
import http from 'node:http'
import { createRequire } from 'node:module'
import { test } from 'node:test'

const { holdsPort, request } = createRequire(import.meta.url)('../src/backend.js')

const listen = (server, port = 0) => new Promise((resolve) => server.listen(port, '127.0.0.1', () => resolve(server.address().port)))
const answering = (instance, asked = []) => http.createServer((request, response) => {
  asked.push(request.url)
  response.setHeader('connection', 'close')
  response.end(JSON.stringify({ starting: true, instance }))
})
async function freePort() {
  const server = http.createServer()
  const port = await listen(server)
  await new Promise((resolve) => server.close(resolve))
  return port
}

test('a port that opens a moment later is noticed at once', async () => {
  const port = await freePort()
  const asked = []
  const server = answering('mine', asked)
  let opened = 0
  setTimeout(() => { opened = Date.now(); server.listen(port, '127.0.0.1') }, 120)
  const health = await holdsPort(port, 'mine', () => true)
  // Windows 가 거절된 연결을 다시 두드리는 0.5초를 기다리지 않는다
  assert.ok(Date.now() - opened < 350, `${Date.now() - opened}ms`)
  assert.deepEqual(health, { starting: true, instance: 'mine' })
  assert.deepEqual(asked, ['/health?starting=1'])
  server.close()
})

test('an answer of another server never counts, and the asking ends with the backend', async () => {
  const asked = []
  const server = answering('someone else', asked)
  const port = await listen(server)
  assert.equal(await holdsPort(port, 'mine', () => asked.length < 3), null)
  assert.equal(asked.length, 3)
  server.close()
})

test('request sends JSON bodies with Authorization for /api/ routes and reads JSON replies', async () => {
  const seen = []
  const server = http.createServer((req, res) => {
    let raw = ''
    req.setEncoding('utf8')
    req.on('data', (chunk) => { raw += chunk })
    req.on('end', () => {
      seen.push({ method: req.method, url: req.url, auth: req.headers.authorization, type: req.headers['content-type'], body: raw ? JSON.parse(raw) : null })
      res.setHeader('content-type', 'application/json')
      res.end(JSON.stringify({ state: req.method === 'DELETE' ? 'off' : 'resting', waiting: req.method === 'DELETE' ? 0 : 2, paused: 1, until: '2026-12-31T03:00:00.000Z' }))
    })
  })
  const port = await listen(server)
  try {
    const token = 'x'.repeat(24)
    const started = await request(port, '/api/engine/rest', { method: 'POST', token, body: { seconds: 90 } })
    const polled = await request(port, '/api/engine/rest', { method: 'GET', token })
    const cancelled = await request(port, '/api/engine/rest', { method: 'DELETE', token })
    assert.equal(started.status, 200)
    assert.equal(polled.json.waiting, 2)
    assert.equal(cancelled.json.state, 'off')
    assert.deepEqual(seen, [
      { method: 'POST', url: '/api/engine/rest', auth: `Bearer ${token}`, type: 'application/json', body: { seconds: 90 } },
      { method: 'GET', url: '/api/engine/rest', auth: `Bearer ${token}`, type: undefined, body: null },
      { method: 'DELETE', url: '/api/engine/rest', auth: `Bearer ${token}`, type: undefined, body: null },
    ])
  } finally {
    server.close()
  }
})
