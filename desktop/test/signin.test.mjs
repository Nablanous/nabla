// 창의 Google 로그인(D506) - 셸이 시스템 브라우저로 여는 주소의 허용 목록과 그 브리지. electron 없이 돈다(브리지는 가짜 ipcMain 으로 잰다).
// 허용 목록은 백엔드 `account_login.Service.start_handoff` 가 짓는 꼴 하나만 받고, 호스트는 백엔드가 검증한 인증 출처(`/api/auth/status` 의 `auth_origin`) 하나다(D507) -
// 백엔드가 실제로 지은 주소를 받는지는 `tests/governance/test_desktop_unit.py` 가 두 언어로 잰다.
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { test } from 'node:test'

const require = createRequire(import.meta.url)
const {
  CHANNELS,
  signInTarget,
  connectSignInTarget,
  connectRelayOriginOf,
  handoffRef,
  authOriginOf,
  createSignInBridge,
} = require('../src/signin.js')

const APP = 'http://127.0.0.1:47217'
const REF = 'Ab3_-'.repeat(8) + 'xyz'          // 43자 - `secrets.token_urlsafe(32)` 의 꼴
const CHALLENGE = 'Cc9-_'.repeat(8) + 'abc'
const HOST = 'proj-test.supabase.co'
const AUTH = `https://${HOST}`                   // 백엔드가 검증한 인증 출처(`NABLA_SUPABASE_URL`)
const CUSTOM = 'https://auth.example.test'       // Supabase 의 사용자 지정 인증 도메인
const CALLBACK = `${APP}/api/auth/callback?handoff=${REF}`

function authorize({ host = HOST, path = '/auth/v1/authorize', pairs = null, origin = null } = {}) {
  const query = new URLSearchParams(pairs || [['provider', 'google'], ['redirect_to', CALLBACK], ['code_challenge', CHALLENGE], ['code_challenge_method', 's256']])
  return `${origin || `https://${host}`}${path}?${query}`
}

const target = (raw, authOrigin = AUTH) => signInTarget(raw, { appOrigin: APP, authOrigin })

test('the exact handoff address is accepted and rebuilt with the same four values', () => {
  const opened = target(authorize())
  assert.ok(opened)
  const url = new URL(opened)
  assert.equal(url.origin, AUTH)
  assert.equal(url.pathname, '/auth/v1/authorize')
  assert.deepEqual([...url.searchParams], [['provider', 'google'], ['redirect_to', CALLBACK], ['code_challenge', CHALLENGE], ['code_challenge_method', 's256']])
  // 질의의 순서와 대소문자(S256)가 달라도 같은 주소로 다시 짓는다
  const shuffled = authorize({ pairs: [['code_challenge_method', 'S256'], ['code_challenge', CHALLENGE], ['redirect_to', CALLBACK], ['provider', 'google']] })
  assert.equal(target(shuffled), opened)
})

test('a custom HTTPS auth domain that the backend validated opens, and only that host', () => {
  // D507: 백엔드가 받는 사용자 지정 인증 도메인을 셸도 받는다 - 백엔드가 검증한 출처 그대로일 때만
  const opened = target(authorize({ origin: CUSTOM }), CUSTOM)
  assert.ok(opened)
  assert.equal(new URL(opened).origin, CUSTOM)
  assert.equal(target(authorize({ origin: `${CUSTOM}:8443` }), `${CUSTOM}:8443`), `${CUSTOM}:8443/auth/v1/authorize?${new URL(opened).search.slice(1)}`)
  // 포트를 적은 설정(443)과 적지 않은 주소는 같은 출처다 - 다시 지은 주소에는 기본 포트가 없다
  assert.equal(target(authorize({ origin: `${CUSTOM}:443` }), `${CUSTOM}:443`), opened)
  // 백엔드가 검증한 출처가 아니면 Supabase 의 기본 도메인이라도 열지 않는다 - 프로젝트까지 못 박는다
  for (const [raw, configured] of [
    [authorize(), CUSTOM],                                                        // 설정은 사용자 지정 도메인인데 주소는 기본 도메인
    [authorize({ host: 'proj-other.supabase.co' }), AUTH],                        // 다른 프로젝트
    [authorize({ origin: CUSTOM }), AUTH],
    [authorize({ origin: 'https://auth.example.test.evil.example' }), CUSTOM],
    [authorize({ origin: 'https://evil.auth.example.test' }), CUSTOM],
    [authorize({ origin: `${CUSTOM}:8443` }), CUSTOM],                            // 포트가 다르다
    [authorize({ origin: CUSTOM }), `${CUSTOM}:8443`],
  ]) {
    assert.equal(target(raw, configured), null, `${raw} against ${configured}`)
  }
})

test('the auth origin must be the backend\'s plain https origin', () => {
  assert.equal(authOriginOf(AUTH), AUTH)
  assert.equal(authOriginOf(`${CUSTOM}:443`), CUSTOM)
  for (const bad of [null, undefined, '', 5, 'http://proj-test.supabase.co', `${AUTH}/`, `${AUTH}/auth/v1`, 'https://user@auth.example.test',
    'https://AUTH.EXAMPLE.TEST', 'https://auth.example.test?x=1', 'https://[::1]', `https://${'a'.repeat(300)}.test`, 'https://auth.example.test#x']) {
    assert.equal(authOriginOf(bad), null, String(bad))
    assert.equal(signInTarget(authorize(), { appOrigin: APP, authOrigin: bad }), null, String(bad))
  }
})

test('the handoff mark must be the only query of this app\'s own callback', () => {
  assert.equal(handoffRef(CALLBACK, APP), REF)
  for (const redirect of [
    `${APP}/api/auth/callback`,                                    // 보통 흐름의 콜백 - 창은 넘겨받기만 연다
    `${APP}/api/auth/callback?handoff=short`,
    `${APP}/api/auth/callback?handoff=${REF}&next=https://evil.example`,
    `${APP}/api/auth/callback?handoff=${REF}&handoff=${REF}`,
    `${APP}/api/auth/callback?code=${REF}`,
    `${APP}/api/auth/callback/?handoff=${REF}`,
    `${APP}/api/auth/callbackx?handoff=${REF}`,
    `http://127.0.0.1:47218/api/auth/callback?handoff=${REF}`,     // 다른 포트 - 이 창의 출처가 아니다
    `http://localhost:47217/api/auth/callback?handoff=${REF}`,
    `https://127.0.0.1:47217/api/auth/callback?handoff=${REF}`,
    `http://user@127.0.0.1:47217/api/auth/callback?handoff=${REF}`,
    `${APP}/api/auth/callback?handoff=${REF}#x`,
    `${APP}/api/../api/auth/callback?handoff=${REF}`,
  ]) {
    assert.equal(handoffRef(redirect, APP), null, redirect)
    assert.equal(target(authorize({ pairs: [['provider', 'google'], ['redirect_to', redirect], ['code_challenge', CHALLENGE], ['code_challenge_method', 's256']] })),
      null, redirect)
  }
})

test('anything but the exact Supabase authorize shape is refused', () => {
  const good = [['provider', 'google'], ['redirect_to', CALLBACK], ['code_challenge', CHALLENGE], ['code_challenge_method', 's256']]
  const cases = [
    authorize({ host: 'evil.example' }),
    authorize({ host: 'a.b.supabase.co' }),                        // 하위 도메인 중첩
    authorize({ host: 'supabase.co' }),
    authorize({ host: 'proj-test.supabase.co.evil.example' }),
    authorize({ path: '/auth/v1/token' }),
    authorize({ path: '/auth/v1/authorize/' }),
    authorize().replace('https://', 'http://'),
    authorize().replace(`https://${HOST}`, `https://${HOST}:8443`),
    authorize().replace(`https://${HOST}`, `https://user:pw@${HOST}`),
    authorize() + '#frag',
    authorize().replace('https://', 'https:\\\\'),
    authorize() + ' ',
    authorize({ pairs: [...good, ['scopes', 'https://www.googleapis.com/auth/drive']] }),      // 덧붙은 이름 - 범위를 넓히는 길
    authorize({ pairs: good.slice(0, 3) }),
    authorize({ pairs: [...good.slice(0, 3), ['code_challenge_method', 'plain']] }),
    authorize({ pairs: [['provider', 'github'], ...good.slice(1)] }),
    authorize({ pairs: [good[0], good[1], ['code_challenge', 'short'], good[3]] }),
    authorize({ pairs: [good[0], good[0], good[1], good[2]] }),                                 // 중복
  ]
  for (const raw of cases) assert.equal(target(raw), null, raw)
  // 비 ASCII · 제어 문자 · 너무 긴 글 · 글이 아닌 것 · 앱이 아직 안 떴을 때(출처 없음)
  assert.equal(target(authorize().replace('proj-test', 'proj-tést')), null)
  assert.equal(target(authorize() + '\n'), null)
  assert.equal(target(authorize() + '&x=' + 'a'.repeat(5000)), null)
  assert.equal(target(null), null)
  assert.equal(signInTarget(authorize(), { appOrigin: null, authOrigin: AUTH }), null)
  assert.equal(signInTarget(authorize(), { appOrigin: 'http://localhost:47217', authOrigin: AUTH }), null)      // 창의 출처는 127.0.0.1 하나다
  assert.equal(signInTarget(authorize(), { appOrigin: APP }), null)                                            // 백엔드의 인증 출처를 모르면 아무것도 열지 않는다
})

function bridgeRig({ sender = true, open = async () => {}, focusWindow, origin = APP, auth = async () => AUTH } = {}) {
  const handlers = new Map()
  const opened = []
  const warnings = []
  const asked = []
  createSignInBridge({
    ipcMain: { handle: (channel, fn) => handlers.set(channel, fn) },
    isAppSender: () => sender,
    getAppOrigin: () => origin,
    getAuthOrigin: () => { asked.push(1); return auth() },
    openExternal: async (url) => { opened.push(url); await open(url) },
    focusWindow,
    log: { warn: (...args) => warnings.push(args) },
  })
  return { call: (payload) => handlers.get(CHANNELS.open)({ sender: {} }, payload), handlers, opened, warnings, asked }
}

test('only the app can request focus and the request carries no sign-in data', () => {
  let requests = 0
  const focusWindow = () => { requests += 1 }
  const rig = bridgeRig({ focusWindow })
  const focus = rig.handlers.get(CHANNELS.focus)
  assert.throws(() => bridgeRig({ sender: false, focusWindow }).handlers.get(CHANNELS.focus)({}), /not allowed/)
  assert.deepEqual(focus({}, {}), { ok: false, error: 'payload' })
  assert.deepEqual(focus({}, undefined), { ok: false, error: 'payload' })
  assert.equal(requests, 0)
  assert.deepEqual(focus({}), { ok: true })
  assert.equal(requests, 1)
  assert.deepEqual(rig.opened, [])
  assert.deepEqual(rig.asked, [])
})

test('the bridge opens only for the app document and only the rebuilt address', async () => {
  const rig = bridgeRig()
  assert.deepEqual([...rig.handlers.keys()], ['signin:openBrowser', 'signin:focusWindow'])
  assert.deepEqual(await rig.call({ url: authorize() }), { ok: true })
  assert.deepEqual(rig.opened, [target(authorize())])
  assert.deepEqual(await rig.call({ url: authorize({ host: 'evil.example' }) }), { ok: false, error: 'address' })
  for (const payload of [undefined, null, 'x', [], {}, { url: authorize(), extra: 1 }, { href: authorize() }]) {
    assert.deepEqual(await rig.call(payload), { ok: false, error: 'payload' }, JSON.stringify(payload))
  }
  assert.equal(rig.opened.length, 1)
  const stranger = bridgeRig({ sender: false })
  await assert.rejects(async () => stranger.call({ url: authorize() }), /not allowed/)       // 웹 칸 · 하위 프레임 · 앱 문서가 아닌 페이지
  assert.deepEqual(stranger.opened, [])
  assert.deepEqual(stranger.asked, [])                                                         // 보낸 쪽이 틀리면 백엔드에 묻지도 않는다
  const early = bridgeRig({ origin: null })
  assert.deepEqual(await early.call({ url: authorize() }), { ok: false, error: 'address' })     // 백엔드가 뜨기 전에는 아무것도 열지 않는다
})

test('the bridge pins the host to the auth origin the backend reports, custom domains included', async () => {
  // D507: 백엔드가 사용자 지정 도메인을 검증했으면 셸도 그 주소를 연다
  const custom = bridgeRig({ auth: async () => CUSTOM })
  assert.deepEqual(await custom.call({ url: authorize({ origin: CUSTOM }) }), { ok: true })
  assert.deepEqual(custom.opened, [target(authorize({ origin: CUSTOM }), CUSTOM)])
  assert.deepEqual(await custom.call({ url: authorize() }), { ok: false, error: 'address' })      // 백엔드가 말하지 않은 Supabase 기본 도메인은 열지 않는다
  assert.equal(custom.opened.length, 1)
  // 백엔드가 인증 출처를 말하지 못하면(꺼짐 · 못 읽음 · 오류) 아무것도 열지 않는다 - 값으로 돌려주든 약속으로 돌려주든 같다
  for (const auth of [async () => null, async () => { throw new Error('backend is busy') }, () => null, () => { throw new Error('no backend') }]) {
    const rig = bridgeRig({ auth })
    assert.deepEqual(await rig.call({ url: authorize() }), { ok: false, error: 'address' })
    assert.deepEqual(rig.opened, [])
  }
})

test('a browser that does not open is an error and the address never reaches the log', async () => {
  const rig = bridgeRig({ open: async () => { throw new Error(`could not open ${authorize()}`) } })
  assert.deepEqual(await rig.call({ url: authorize() }), { ok: false, error: 'open' })
  assert.equal(rig.warnings.length, 1)
  const logged = JSON.stringify(rig.warnings)
  assert.ok(!logged.includes(HOST) && !logged.includes(REF) && !logged.includes(CHALLENGE), logged)
})

test('connectSignInTarget strictly allowlists only the configured Relay /v1/auth/go?s=<token>', async () => {
  const relay = 'https://connect.nablanous.com'
  const goToken = 't'.repeat(32)
  const valid = `${relay}/v1/auth/go?s=${goToken}`
  assert.equal(connectSignInTarget(valid, { relayOrigin: relay }), valid)
  assert.equal(connectSignInTarget(`http://127.0.0.1:8787/v1/auth/go?s=${goToken}`, { relayOrigin: 'http://127.0.0.1:8787' }),
    `http://127.0.0.1:8787/v1/auth/go?s=${goToken}`)
  assert.equal(connectRelayOriginOf('http://evil.example'), null)

  for (const bad of [
    `https://evil.example/v1/auth/go?s=${goToken}`,
    `${relay}/v1/auth/callback?s=${goToken}`,
    `${relay}/v1/auth/go?s=${goToken}&extra=1`,
    `${relay}/v1/auth/go?s=short`,
    `${relay}/v1/auth/go?s=${goToken}#frag`,
    `https://user:pass@connect.nablanous.com/v1/auth/go?s=${goToken}`,
    'javascript:alert(1)',
    'file:///etc/passwd',
  ]) {
    assert.equal(connectSignInTarget(bad, { relayOrigin: relay }), null, bad)
  }

  const handlers = new Map()
  const opened = []
  createSignInBridge({
    ipcMain: { handle: (channel, fn) => handlers.set(channel, fn) },
    isAppSender: () => true,
    getAppOrigin: () => APP,
    getAuthOrigin: async () => AUTH,
    getConnectRelayOrigin: async () => relay,
    openExternal: async (url) => { opened.push(url) },
  })
  const call = (payload) => handlers.get(CHANNELS.open)({ sender: {} }, payload)
  assert.deepEqual(await call({ url: valid }), { ok: true })
  assert.deepEqual(opened, [valid])
  assert.deepEqual(await call({ url: `https://evil.example/v1/auth/go?s=${goToken}` }), { ok: false, error: 'address' })
  assert.deepEqual(opened, [valid])
})

test('self-hosted OIDC Relay /v1/auth/go?s=<token> opens in Electron while direct external IdP URLs are rejected (v2 P2-4)', async () => {
  const selfHostedRelay = 'https://relay.selfhost.example'
  const goToken = 'o'.repeat(40)
  const oidcRelayGo = `${selfHostedRelay}/v1/auth/go?s=${goToken}`
  const directExternalIdp = 'https://idp.example.org/oauth/authorize?client_id=nabla&state=abc'

  assert.equal(connectSignInTarget(oidcRelayGo, { relayOrigin: selfHostedRelay }), oidcRelayGo)
  assert.equal(connectSignInTarget(directExternalIdp, { relayOrigin: selfHostedRelay }), null)

  const handlers = new Map()
  const opened = []
  createSignInBridge({
    ipcMain: { handle: (channel, fn) => handlers.set(channel, fn) },
    isAppSender: () => true,
    getAppOrigin: () => APP,
    getAuthOrigin: async () => AUTH,
    getConnectRelayOrigin: async () => selfHostedRelay,
    openExternal: async (url) => { opened.push(url) },
  })
  const call = (payload) => handlers.get(CHANNELS.open)({ sender: {} }, payload)
  assert.deepEqual(await call({ url: oidcRelayGo }), { ok: true })
  assert.deepEqual(await call({ url: directExternalIdp }), { ok: false, error: 'address' })
  assert.deepEqual(opened, [oidcRelayGo])
})
