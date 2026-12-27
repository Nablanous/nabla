// 창의 Nabla 계정 로그인(D664) - 셸이 시스템 브라우저로 여는 주소의 허용 목록과 그 브리지. electron 없이 돈다(브리지는 가짜 ipcMain 으로 잰다).
// 허용 목록은 백엔드 `tenancy_account._start` 가 짓는 꼴 하나만 받고, 호스트는 백엔드가 준 계정 인증 출처(`/api/plan/account` 의 `auth_origin`) 하나다.
// 창의 Google 로그인(`signin.js`)의 주소는 받지 않는다 - 콜백이 다르다.
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { test } from 'node:test'

const require = createRequire(import.meta.url)
const { CHANNELS, planSignInTarget, handoffRef, authOriginOf, createPlanSignInBridge } = require('../src/plan-signin.js')
const signin = require('../src/signin.js')

const APP = 'http://127.0.0.1:47217'
const REF = 'Ab3_-'.repeat(8) + 'xyz'
const CHALLENGE = 'Cc9-_'.repeat(8) + 'abc'
const AUTH = 'https://account-synthetic.supabase.co'
const CALLBACK = `${APP}/api/plan/callback?handoff=${REF}`

function authorize({ origin = AUTH, path = '/auth/v1/authorize', pairs = null } = {}) {
  const query = new URLSearchParams(pairs || [['provider', 'google'], ['redirect_to', CALLBACK], ['code_challenge', CHALLENGE], ['code_challenge_method', 's256']])
  return `${origin}${path}?${query}`
}

const target = (raw, authOrigin = AUTH, appOrigin = APP) => planSignInTarget(raw, { appOrigin, authOrigin })

test('the exact account sign-in address is accepted and rebuilt with the same four values', () => {
  const opened = target(authorize())
  assert.ok(opened)
  const url = new URL(opened)
  assert.equal(url.origin, AUTH)
  assert.equal(url.pathname, '/auth/v1/authorize')
  assert.deepEqual([...url.searchParams], [['provider', 'google'], ['redirect_to', CALLBACK], ['code_challenge', CHALLENGE], ['code_challenge_method', 's256']])
  const shuffled = authorize({ pairs: [['code_challenge_method', 'S256'], ['code_challenge', CHALLENGE], ['redirect_to', CALLBACK], ['provider', 'google']] })
  assert.equal(target(shuffled), opened)
})

test('only the account origin the backend gave opens, never another project or the BYO one', () => {
  for (const [raw, configured] of [
    [authorize({ origin: 'https://proj-test.supabase.co' }), AUTH],
    [authorize(), 'https://proj-test.supabase.co'],
    [authorize({ origin: `${AUTH}.evil.example` }), AUTH],
    [authorize({ origin: `${AUTH}:8443` }), AUTH],
    [authorize(), null],
    [authorize(), 'http://account-synthetic.supabase.co'],
    [authorize(), `${AUTH}/path`],
  ]) {
    assert.equal(target(raw, configured), null, `${raw} against ${configured}`)
  }
})

test('the redirect must be this window\'s account callback with one handoff mark', () => {
  const bad = [
    `${APP}/api/auth/callback?handoff=${REF}`,                              // 창의 Google 로그인(BYO)의 콜백 - 이 출구가 아니다
    `${APP}/api/plan/callback?handoff=${REF}&code=x`,
    `${APP}/api/plan/callback?handoff=short`,
    `${APP}/api/plan/callback`,
    `http://127.0.0.1:9999/api/plan/callback?handoff=${REF}`,               // 다른 포트
    `http://localhost:47217/api/plan/callback?handoff=${REF}`,
    `https://evil.example/api/plan/callback?handoff=${REF}`,
  ]
  for (const redirect of bad) {
    const raw = authorize({ pairs: [['provider', 'google'], ['redirect_to', redirect], ['code_challenge', CHALLENGE], ['code_challenge_method', 's256']] })
    assert.equal(target(raw), null, redirect)
  }
  assert.equal(handoffRef(CALLBACK, APP), REF)
  assert.equal(handoffRef(CALLBACK, 'http://localhost:47217'), null)
})

test('the query must be exactly the four names with the right values', () => {
  const base = [['provider', 'google'], ['redirect_to', CALLBACK], ['code_challenge', CHALLENGE], ['code_challenge_method', 's256']]
  const cases = [
    base.slice(0, 3),
    [...base, ['extra', '1']],
    [...base, ['provider', 'google']],
    base.map(([k, v]) => (k === 'provider' ? [k, 'github'] : [k, v])),
    base.map(([k, v]) => (k === 'code_challenge' ? [k, 'short'] : [k, v])),
    base.map(([k, v]) => (k === 'code_challenge_method' ? [k, 'plain'] : [k, v])),
  ]
  for (const pairs of cases) assert.equal(target(authorize({ pairs })), null, JSON.stringify(pairs))
  assert.equal(target(authorize({ path: '/auth/v1/token' })), null)
  assert.equal(target(authorize() + '#x'), null)
  assert.equal(target(authorize().replace('https://', 'https:\\\\')), null)
  assert.equal(target(authorize() + ' '), null)
  assert.equal(target(authorize(), AUTH, 'http://localhost:47217'), null)
  assert.equal(target('x'.repeat(5000)), null)
  assert.equal(authOriginOf(`${AUTH}:443`), AUTH)
})

test('the Google sign-in bridge and this bridge do not open each other\'s addresses', () => {
  const byo = `https://proj-test.supabase.co/auth/v1/authorize?${new URLSearchParams([['provider', 'google'], ['redirect_to', `${APP}/api/auth/callback?handoff=${REF}`], ['code_challenge', CHALLENGE], ['code_challenge_method', 's256']])}`
  assert.ok(signin.signInTarget(byo, { appOrigin: APP, authOrigin: 'https://proj-test.supabase.co' }))
  assert.equal(target(byo, 'https://proj-test.supabase.co'), null)
  assert.equal(signin.signInTarget(authorize(), { appOrigin: APP, authOrigin: AUTH }), null)
  assert.notEqual(CHANNELS.open, signin.CHANNELS.open)
})

function bridge({ sender = true, authOrigin = AUTH, open = async () => {} } = {}) {
  const handlers = new Map()
  const opened = []
  const warned = []
  createPlanSignInBridge({
    ipcMain: { handle: (name, fn) => handlers.set(name, fn) },
    isAppSender: () => sender,
    getAppOrigin: () => APP,
    getAuthOrigin: () => (typeof authOrigin === 'function' ? authOrigin() : authOrigin),
    openExternal: async (url) => { opened.push(url); return open(url) },
    log: { warn: (...args) => warned.push(args) },
  })
  return { call: (payload) => handlers.get(CHANNELS.open)({}, payload), handlers, opened, warned }
}

test('the bridge opens only a checked address, from the app document only', async () => {
  assert.equal(CHANNELS.open, 'plan:openSignIn')
  const ok = bridge()
  assert.deepEqual([...ok.handlers.keys()], ['plan:openSignIn'])
  assert.deepEqual(await ok.call({ url: authorize() }), { ok: true })
  assert.equal(ok.opened.length, 1)
  assert.equal(ok.opened[0], target(authorize()))
  for (const payload of [null, 'x', [], { url: authorize(), more: 1 }, {}]) {
    assert.deepEqual(await bridge().call(payload), { ok: false, error: 'payload' })
  }
  assert.deepEqual(await bridge().call({ url: authorize({ origin: 'https://evil.example' }) }), { ok: false, error: 'address' })
  assert.deepEqual(await bridge({ authOrigin: null }).call({ url: authorize() }), { ok: false, error: 'address' })
  assert.deepEqual(await bridge({ authOrigin: () => Promise.reject(new Error('down')) }).call({ url: authorize() }), { ok: false, error: 'address' })
  assert.deepEqual(await bridge({ authOrigin: async () => AUTH }).call({ url: authorize() }), { ok: true })
  assert.throws(() => bridge({ sender: false }).call({ url: authorize() }), /not allowed/)         // 문은 열기 전에 선다(동기로 던진다 - ipcMain 이 거절로 돌려준다)
})

test('a failing open answers open and logs no address', async () => {
  const failing = bridge({ open: async () => { throw new TypeError(`cannot open ${authorize()}`) } })
  assert.deepEqual(await failing.call({ url: authorize() }), { ok: false, error: 'open' })
  assert.equal(failing.warned.length, 1)
  assert.ok(!JSON.stringify(failing.warned).includes('supabase'))
})
