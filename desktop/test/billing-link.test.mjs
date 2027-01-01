// 공급자 결제 페이지(`billing-link.js`) - 셸이 시스템 브라우저로 여는 주소는 고정 표의 값뿐이고, 앱 문서만 부를 수 있으며,
// 공급자 이름(`vendor`) 하나만 받는다.
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { test } from 'node:test'

const require = createRequire(import.meta.url)
const { CHANNELS, BILLING_URLS, billingUrl, createBillingLinkBridge } = require('../src/billing-link.js')

function bridge({ sender = true, open = async () => {} } = {}) {
  const handlers = new Map()
  const opened = []
  const warned = []
  createBillingLinkBridge({
    ipcMain: { handle: (name, fn) => handlers.set(name, fn) },
    isAppSender: () => sender,
    openExternal: async (url) => { opened.push(url); return open(url) },
    log: { warn: (...args) => warned.push(args) },
  })
  return { call: (payload) => handlers.get(CHANNELS.open)({}, payload), handlers, opened, warned }
}

test('the bridge has one channel and opens the fixed Claude billing page for vendor claude', async () => {
  assert.equal(CHANNELS.open, 'account:openBilling')
  assert.equal(BILLING_URLS.claude, 'https://claude.ai/settings/billing')
  assert.equal(billingUrl('claude'), 'https://claude.ai/settings/billing')
  assert.equal(billingUrl('kimi'), null)
  assert.equal(billingUrl('__proto__'), null)
  const ok = bridge()
  assert.deepEqual([...ok.handlers.keys()], ['account:openBilling'])
  assert.deepEqual(await ok.call({ vendor: 'claude' }), { ok: true })
  assert.deepEqual(ok.opened, [BILLING_URLS.claude])
})

test('bad payloads and unknown vendors are refused and nothing opens', async () => {
  for (const bad of [undefined, null, 'claude', [], {}, { url: BILLING_URLS.claude }, { vendor: 'claude', extra: 1 }, { vendor: 1 }]) {
    const b = bridge()
    assert.deepEqual(await b.call(bad), { ok: false, error: 'payload' })
    assert.deepEqual(b.opened, [])
  }
  for (const vendor of ['', 'kimi', 'codex', 'toString', '__proto__', 'https://claude.ai/settings/billing']) {
    const b = bridge()
    assert.deepEqual(await b.call({ vendor }), { ok: false, error: 'vendor' })
    assert.deepEqual(b.opened, [])
  }
})

test('only the app document may call it', () => {
  const b = bridge({ sender: false })
  assert.throws(() => b.call({ vendor: 'claude' }), /not allowed/)
  assert.deepEqual(b.opened, [])
})

test('the bridge table matches frontend usageBar BILLING_URL', async () => {
  const { BILLING_URL } = await import('../../frontend/src/lib/usageBar.js')
  assert.deepEqual(BILLING_URLS, BILLING_URL)
})

test('a failing open answers open and logs only the error name', async () => {
  const failing = bridge({ open: async () => { throw new TypeError(`cannot open ${BILLING_URLS.claude}`) } })
  assert.deepEqual(await failing.call({ vendor: 'claude' }), { ok: false, error: 'open' })
  assert.equal(failing.warned.length, 1)
  assert.ok(!JSON.stringify(failing.warned).includes('claude.ai'))
})
