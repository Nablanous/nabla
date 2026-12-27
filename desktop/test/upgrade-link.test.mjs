// Pro 업그레이드 페이지(`upgrade-link.js`) - 셸이 시스템 브라우저로 여는 주소는 고정값 하나이고, 앱 문서만 부를 수 있으며, 인자는 하나도 받지 않는다.
// electron 없이 돈다(브리지는 가짜 ipcMain 으로 잰다 - ipcMain.handle 처럼 처리기에 (event, ...args) 를 그대로 넘긴다).
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { test } from 'node:test'

const require = createRequire(import.meta.url)
const { CHANNELS, UPGRADE_URL, createUpgradeLinkBridge } = require('../src/upgrade-link.js')

function bridge({ sender = true, open = async () => {} } = {}) {
  const handlers = new Map()
  const opened = []
  const warned = []
  createUpgradeLinkBridge({
    ipcMain: { handle: (name, fn) => handlers.set(name, fn) },
    isAppSender: () => sender,
    openExternal: async (url) => { opened.push(url); return open(url) },
    log: { warn: (...args) => warned.push(args) },
  })
  return { call: (...args) => handlers.get(CHANNELS.open)({}, ...args), handlers, opened, warned }
}

test('the bridge has one channel and opens the fixed upgrade page when called with no arguments', async () => {
  assert.equal(CHANNELS.open, 'plan:openUpgrade')
  assert.equal(UPGRADE_URL, 'https://nablanous.com/?upgrade=1')
  const ok = bridge()
  assert.deepEqual([...ok.handlers.keys()], ['plan:openUpgrade'])
  assert.deepEqual(await ok.call(), { ok: true })
  assert.deepEqual(ok.opened, [UPGRADE_URL])
})

test('any argument is refused and nothing opens - plain values, structured-clone objects and a second argument alike', async () => {
  const values = [undefined, null, {}, [], 'https://evil.example', { url: UPGRADE_URL }, 1, true,
    new Date(0), new Map([['url', UPGRADE_URL]]), new Set([UPGRADE_URL]), new ArrayBuffer(8), /nablanous/]
  const calls = [...values.map((value) => [value]), [undefined, undefined], [{}, {}], [undefined, { url: 'https://evil.example' }]]
  for (const args of calls) {
    const b = bridge()
    assert.deepEqual(await b.call(...args), { ok: false, error: 'payload' }, String(args.map((a) => Object.prototype.toString.call(a))))
    assert.deepEqual(b.opened, [])
  }
})

test('only the app document may call it', () => {
  const b = bridge({ sender: false })
  assert.throws(() => b.call(), /not allowed/)              // 문은 열기 전에 선다(동기로 던진다 - ipcMain 이 거절로 돌려준다)
  assert.deepEqual(b.opened, [])
})

test('a failing open answers open and logs only the error name', async () => {
  const failing = bridge({ open: async () => { throw new TypeError(`cannot open ${UPGRADE_URL}`) } })
  assert.deepEqual(await failing.call(), { ok: false, error: 'open' })
  assert.equal(failing.warned.length, 1)
  assert.ok(!JSON.stringify(failing.warned).includes('nablanous'))
})
