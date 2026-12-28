import assert from 'node:assert/strict'
import test from 'node:test'
import { createEngineBrowser } from '../../src/features/browser/engineBrowser.js'

test('the engine opens web addresses outside, never the app or a non-web scheme', async (t) => {
  const opened = []
  let socket
  const originalWindow = globalThis.window
  const originalSocket = globalThis.WebSocket
  t.after(() => {
    if (originalWindow === undefined) delete globalThis.window
    else globalThis.window = originalWindow
    globalThis.WebSocket = originalSocket
  })
  globalThis.window = { location: new URL('http://localhost:4100/'), open: (...args) => opened.push(args) }
  globalThis.WebSocket = class {
    static OPEN = 1
    readyState = 1
    constructor() { socket = this }
    send(payload) { this.sent = JSON.parse(payload) }
  }
  const browser = createEngineBrowser()
  const off = browser.onState(() => {})
  const send = (message) => socket.onmessage({ data: JSON.stringify(message) })
  send({ event: 'state', state: { tabs: [
    { id: 'web', url: 'https://example.org/page' },
    { id: 'app', url: 'http://127.0.0.1:4100/' },
    { id: 'other', url: 'data:text/plain,example' },
    { id: 'bad', url: 'https://[' },
  ] } })
  assert.deepEqual(await browser.openOutside('web'), { ok: true })
  assert.deepEqual(await browser.openOutside('app'), { error: 'app' })
  for (const id of ['other', 'bad', 'missing']) assert.deepEqual(await browser.openOutside(id), { error: 'scheme' })
  assert.deepEqual(opened, [['https://example.org/page', '_blank', 'noopener,noreferrer']])
  const answer = browser.back('web')
  await Promise.resolve()
  const { id } = socket.sent
  send({ event: 'reply', id: String(id), result: 'wrong' })
  send({ event: 'reply', id, result: 'ok' })
  assert.equal(await answer, 'ok')
  off()
})
