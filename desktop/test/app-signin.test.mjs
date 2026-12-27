// 앱 연결의 로그인 페이지(D861) - 셸이 시스템 브라우저로 여는 주소의 꼴과 그 브리지. electron 없이 돈다(브리지는 가짜 ipcMain 으로 잰다).
// 이 출구가 있는 까닭: 데스크톱 창의 `window.open` 은 웹 칸이 되고(D193), 웹 칸은 로그인이 끝나고 돌아오는 이 앱의 콜백을 거절한다 - 첫 시험이 그것을 잰다.
import assert from 'node:assert/strict'
import { createHash, randomBytes } from 'node:crypto'
import { createRequire } from 'node:module'
import { test } from 'node:test'

const require = createRequire(import.meta.url)
const { CALLBACK_PATH, CHANNELS, SIGN_IN_URL_MAX, appSignInPage, createAppSignInBridge } = require('../src/app-signin.js')
const { appLinkAction, topLevelVerdict } = require('../src/browser/policy.js')

const APP = 'http://127.0.0.1:47218'
const STATE = randomBytes(32).toString('base64url')
const CHALLENGE = createHash('sha256').update('synthetic verifier').digest('base64url')
// 백엔드 `app_oauth.authorization_url` 이 짓는 순서와 인코딩(`urlencode(quote_via=quote)`)
const params = (over = {}) => ({ response_type: 'code', client_id: 'synthetic client/1', redirect_uri: `${APP}${CALLBACK_PATH}`, state: STATE,
  code_challenge: CHALLENGE, code_challenge_method: 'S256', scope: 'boards:read offline_access', resource: 'https://mcp.example.com/mcp', ...over })
const page = (over = {}, base = 'https://auth.example.com/oauth/authorize') => {
  const query = Object.entries(params(over)).filter(([, value]) => value !== null).map(([name, value]) => `${name}=${encodeURIComponent(value)}`).join('&')
  return `${base}${base.includes('?') ? '&' : '?'}${query}`
}
const ask = (url, appOrigin = APP) => appSignInPage(url, { appOrigin })

function bridge({ sender = true, open = async () => {}, appOrigin = APP } = {}) {
  const handlers = new Map()
  const opened = []
  const warned = []
  createAppSignInBridge({
    ipcMain: { handle: (name, fn) => handlers.set(name, fn) },
    isAppSender: () => sender,
    getAppOrigin: () => appOrigin,
    openExternal: async (url) => { opened.push(url); return open(url) },
    log: { warn: (...args) => warned.push(args) },
  })
  return { call: (payload) => handlers.get(CHANNELS.open)({}, payload), handlers, opened, warned }
}

test('a web tab cannot finish the sign-in: it opens the provider and then refuses the callback', () => {
  assert.equal(appLinkAction(page(), { appOrigin: APP }), 'tab')
  assert.equal(topLevelVerdict(page(), { appOrigin: APP }), 'allow')
  assert.equal(topLevelVerdict(`${APP}${CALLBACK_PATH}?code=synthetic&state=${STATE}`, { appOrigin: APP }), 'app')
})

test('the shell takes a sign-in address that comes back to this app, letter for letter', () => {
  for (const url of [page(), page({ scope: null, resource: null }), page({}, 'https://auth.example.com/authorize?tenant=a'), page({}, 'https://auth.example.com:8443/authorize'),
    page({ access_type: 'offline', prompt: 'consent' }), page({ scope: Array.from({ length: 64 }, (_, i) => `scope.number.${i}:read`).join(' ') })]) {
    assert.equal(ask(url), url, url)
  }
})

test('the shell refuses every other address', () => {
  const good = page()
  for (const url of [
    good.replace('https://', 'http://'), good.replace('https://', 'HTTPS://'), good.replace('https://', 'javascript:'), good.replace('https://', 'https://user:pw@'),
    good.replace('https://', 'https://@'), good.replace('auth.example.com', '127.0.0.1:9000'), good.replace('auth.example.com', 'localhost'), good.replace('auth.example.com', '[::1]'),
    `${good}#frag`, `${good}#`, good.replace('/oauth/', '\\oauth\\'), good.replace('scope=', 'sc ope='), good.replace('scope=', 'sc\tope='), good.replace('scope=', 'sc\u00e9ope='),
    page({ redirect_uri: 'https://evil.example/api/apps/oauth/callback' }), page({ redirect_uri: `${APP}/api/apps/oauth/callback/x` }), page({ redirect_uri: `${APP}/api/auth/callback` }),
    page({ redirect_uri: 'http://127.0.0.1:1/api/apps/oauth/callback' }), page({ redirect_uri: `http://localhost:47218${CALLBACK_PATH}` }), page({ redirect_uri: null }),
    page({ response_type: 'token' }), page({ response_type: null }), page({ client_id: null }), page({ client_id: '' }),
    page({ state: 'short' }), page({ state: null }), page({ code_challenge: 'short' }), page({ code_challenge: null }),
    page({ code_challenge_method: 'plain' }), page({ code_challenge_method: null }),
    `${good}&state=${STATE}`, `${good}&redirect_uri=https%3A%2F%2Fevil.example`, `${good}&code_challenge_method=S256`,
    page({ scope: 'a'.repeat(SIGN_IN_URL_MAX) }), 'https://auth.example.com/', 'https://', '', null, undefined, 42, { url: good },
  ]) {
    assert.equal(ask(url), null, String(url))
  }
  // 앱의 출처를 모르거나 꼴이 다르면 아무것도 열지 않는다
  for (const origin of [null, undefined, '', 'http://127.0.0.1', 'https://127.0.0.1:47218', 'http://localhost:47218', 'http://127.0.0.1:47219', `${APP}/`]) {
    assert.equal(appSignInPage(good, { appOrigin: origin }), null, String(origin))
  }
  assert.equal(appSignInPage(good), null)
})

test('the bridge opens the exact page once and answers ok', async () => {
  const b = bridge()
  assert.deepEqual([...b.handlers.keys()], ['app-signin:openPage'])
  assert.deepEqual(await b.call({ url: page() }), { ok: true })
  assert.deepEqual(b.opened, [page()])
})

test('the bridge refuses other senders, other shapes and other addresses without opening anything', async () => {
  assert.throws(() => bridge({ sender: false }).call({ url: page() }), /not allowed/)
  const b = bridge()
  for (const payload of [null, 'x', [page()], {}, { url: page(), extra: 1 }, { href: page() }]) {
    assert.deepEqual(await b.call(payload), { ok: false, error: 'payload' }, JSON.stringify(payload))
  }
  for (const url of ['https://example.com/', page({ redirect_uri: 'https://evil.example/' }), 'file:///C:/Windows/System32/calc.exe', 42]) {
    assert.deepEqual(await b.call({ url }), { ok: false, error: 'address' }, String(url))
  }
  const early = bridge({ appOrigin: null })
  assert.deepEqual(await early.call({ url: page() }), { ok: false, error: 'address' })
  assert.deepEqual([...b.opened, ...early.opened], [])
})

test('a failure to open says so and logs only the error name, never the address', async () => {
  const b = bridge({ open: async () => { throw new TypeError(`could not open ${page()}`) } })
  assert.deepEqual(await b.call({ url: page() }), { ok: false, error: 'open' })
  assert.deepEqual(b.warned, [['could not open the app sign-in page in the system browser', 'TypeError']])
})
