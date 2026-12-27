'use strict'
// 창의 Google 로그인(D506) - 데스크톱 창은 앱 문서 밖으로 이동하지 않는다(D189 · D193). 그래서 앱의 Google 단추는 창 안에서 Supabase 로 가지 않고, 이 브리지로 로그인 주소를
// 시스템 브라우저에 연다(RFC 8252 - 내장 창이 아니라 사용자의 브라우저). 결과는 셸을 거치지 않는다: 시스템 브라우저가 이 PC 의 백엔드 콜백(`/api/auth/callback?handoff=<표지>`)으로
// 돌아오면 백엔드가 판정을 마치고, 창은 백엔드에 결과를 묻는다(`POST /api/auth/google/handoff` - 창의 쿠키 저장소의 넘겨받기 쿠키 + 창의 문서가 쥔 일회용 값). 셸은 쿠키도 앱 문서의
// 내용도 만지지 않는다(D189 4).
//
// 이 출구는 좁다. 부를 수 있는 것은 앱 창의 최상위 앱 문서(`isAppSender`)뿐이고(Chat 의 링크 · 웹 칸 · 하위 프레임은 닿지 못한다), 주소는 정확한 모양의 Supabase authorize 주소여야
// 한다: https, 사용자 정보 없음, **출처가 백엔드가 검증한 인증 출처와 정확히 같음**(D507 - `<프로젝트>.supabase.co` 든 사용자 지정 인증 도메인이든 백엔드의 `NABLA_SUPABASE_URL` 하나다.
// 셸은 그 값을 토큰으로 `/api/auth/status` 의 `auth_origin` 에서 읽는다 - 앱 문서가 주는 값이 아니다), 경로 `/auth/v1/authorize`, 질의는 정확히 넷 - provider=google ·
// redirect_to=<앱 출처>/api/auth/callback?handoff=<표지> · code_challenge(S256 의 43자) · code_challenge_method=s256. 모양은 백엔드 `account_login.Service.start_handoff` 가 짓는 꼴이다.
// 여는 주소는 받은 글자가 아니라 검증한 값으로 다시 지은 것이고, 로그에 싣지 않는다(로그인 요청의 값이 든다). electron 을 import 하지 않는 순수 모듈이라 node 시험(`desktop/test/signin.test.mjs`)이 잰다.

const CHANNELS = Object.freeze({ open: 'signin:openBrowser', focus: 'signin:focusWindow' })

const CALLBACK_PATH = '/api/auth/callback'
const AUTHORIZE_PATH = '/auth/v1/authorize'
const CONNECT_GO_PATH = '/v1/auth/go'
const HANDOFF_PARAM = 'handoff'
const QUERY_NAMES = Object.freeze(['provider', 'redirect_to', 'code_challenge', 'code_challenge_method'])
// 백엔드가 검증한 인증 출처의 꼴 - `https://<DNS 이름>[:<포트>]`(소문자 라벨, 경로 · 사용자 정보 없음). 백엔드 `account_login._supabase_url` 이 받는 꼴의 https 이름 쪽이다.
const AUTH_ORIGIN = /^https:\/\/[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*(?::[0-9]{1,5})?$/
// `secrets.token_urlsafe(32)` 의 꼴 - PKCE 도전과 공개 표지
const TOKEN = /^[A-Za-z0-9_-]{43}$/
const CONNECT_GO_TOKEN = /^[A-Za-z0-9_-]{16,128}$/
const LOOPBACK_HOSTS = Object.freeze(['127.0.0.1', 'localhost', '[::1]'])
// 창이 여는 앱의 출처 - 셸이 백엔드를 묶은 루프백 주소 하나(`http://127.0.0.1:<포트>`)
const APP_ORIGIN = /^http:\/\/127\.0\.0\.1:[0-9]{1,5}$/

function isAppOrigin(origin) {
  return typeof origin === 'string' && APP_ORIGIN.test(origin)
}

// 백엔드가 준 인증 출처를 셸이 비교할 꼴로 - 모양이 맞으면 정규 출처(`new URL().origin` - 443 같은 기본 포트는 빠진다), 아니면 null.
function authOriginOf(value) {
  if (typeof value !== 'string' || value.length > 300 || !AUTH_ORIGIN.test(value)) return null
  try {
    const url = new URL(value)
    return url.protocol === 'https:' && !url.username && !url.password && url.pathname === '/' && !url.search && !url.hash ? url.origin : null
  } catch {
    return null
  }
}

// 넘겨받기 흐름의 되돌림 주소 - 앱 출처의 콜백에 `?handoff=<43자 표지>` 하나. 맞으면 표지를, 아니면 null 을 준다.
function handoffRef(redirect, appOrigin) {
  if (!isAppOrigin(appOrigin) || typeof redirect !== 'string' || !redirect.startsWith(`${appOrigin}${CALLBACK_PATH}?`)) return null
  let url
  try {
    url = new URL(redirect)
  } catch {
    return null
  }
  if (url.origin !== appOrigin || url.pathname !== CALLBACK_PATH || url.hash || url.username || url.password) return null
  const pairs = [...url.searchParams]
  if (pairs.length !== 1 || pairs[0][0] !== HANDOFF_PARAM || !TOKEN.test(pairs[0][1])) return null
  return pairs[0][1]
}

// 앱 문서가 넘긴 주소가 시스템 브라우저로 열어도 되는 Google 로그인 주소면 다시 지은 주소를, 아니면 null 을 준다. `authOrigin` 은 백엔드가 검증한 인증 출처다(없으면 아무것도 열지 않는다).
function signInTarget(raw, { appOrigin = null, authOrigin = null } = {}) {
  const auth = authOriginOf(authOrigin)
  if (!isAppOrigin(appOrigin) || !auth || typeof raw !== 'string' || raw.length > 4096) return null
  // 정상 주소는 퍼센트 인코딩된 ASCII 한 줄이다 - 공백 · 제어 문자 · 비 ASCII 는 파서와 운영체제가 다르게 읽을 여지다. 조각(#)도 없고, 역슬래시도
  // 없다(WHATWG 파서는 `https:\\호스트` 를 `https://호스트` 로 읽는다).
  for (let i = 0; i < raw.length; i++) {
    const code = raw.charCodeAt(i)
    if (code <= 0x20 || code >= 0x7f || code === 0x23 || code === 0x5c) return null
  }
  let url
  try {
    url = new URL(raw)
  } catch {
    return null
  }
  if (url.protocol !== 'https:' || url.username || url.password || url.origin !== auth || url.pathname !== AUTHORIZE_PATH) return null
  const pairs = [...url.searchParams]
  const query = new Map(pairs)
  // 쌍이 정확히 넷이고 필수 이름 넷이 다 있으면 중복 · 덧붙은 이름이 들어설 자리가 없다
  if (pairs.length !== QUERY_NAMES.length || !QUERY_NAMES.every((name) => query.has(name))) return null
  if (query.get('provider') !== 'google') return null
  const ref = handoffRef(query.get('redirect_to'), appOrigin)
  if (!ref) return null
  if (!TOKEN.test(query.get('code_challenge'))) return null
  if (query.get('code_challenge_method').toLowerCase() !== 's256') return null
  const target = new URL(`${auth}${AUTHORIZE_PATH}`)
  target.search = new URLSearchParams([
    ['provider', 'google'],
    ['redirect_to', `${appOrigin}${CALLBACK_PATH}?${HANDOFF_PARAM}=${ref}`],
    ['code_challenge', query.get('code_challenge')],
    ['code_challenge_method', 's256'],
  ]).toString()
  return target.href
}

// Nabla Connect Relay 출처(D684) - 백엔드가 `/api/connect/status` 로 검증한 relay_url(https 또는 루프백 http, 자격/쿼리/조각 없음).
function connectRelayOriginOf(value) {
  if (typeof value !== 'string' || !value.trim() || value.length > 300) return null
  const trimmed = value.trim().replace(/\/+$/, '')
  for (let i = 0; i < trimmed.length; i++) {
    const code = trimmed.charCodeAt(i)
    if (code <= 0x20 || code >= 0x7f || code === 0x23 || code === 0x5c) return null
  }
  let url
  try {
    url = new URL(trimmed)
  } catch {
    return null
  }
  if (url.username || url.password || url.search || url.hash) return null
  const isHttps = url.protocol === 'https:'
  const isLoopbackHttp = url.protocol === 'http:' && LOOPBACK_HOSTS.includes(url.hostname.toLowerCase())
  if (!isHttps && !isLoopbackHttp) return null
  const basePath = url.pathname.replace(/\/+$/, '')
  return { origin: url.origin, basePath }
}

// Nabla Connect PKCE 로그인 주소 검증 - 백엔드가 구성한 Relay 의 `/v1/auth/go?s=<one-time-token>` 만 연다.
function connectSignInTarget(raw, { relayOrigin = null } = {}) {
  const relay = connectRelayOriginOf(relayOrigin)
  if (!relay || typeof raw !== 'string' || raw.length > 4096) return null
  for (let i = 0; i < raw.length; i++) {
    const code = raw.charCodeAt(i)
    if (code <= 0x20 || code >= 0x7f || code === 0x23 || code === 0x5c) return null
  }
  let url
  try {
    url = new URL(raw)
  } catch {
    return null
  }
  if (url.username || url.password || url.hash || url.origin !== relay.origin) return null
  const expectedPath = `${relay.basePath}${CONNECT_GO_PATH}`
  if (url.pathname !== expectedPath) return null
  const pairs = [...url.searchParams]
  if (pairs.length !== 1 || pairs[0][0] !== 's' || !CONNECT_GO_TOKEN.test(pairs[0][1])) return null
  const target = new URL(`${relay.origin}${expectedPath}`)
  target.search = new URLSearchParams([['s', pairs[0][1]]]).toString()
  return target.href
}

// 앱의 최상위 문서만 이 IPC 를 쓴다(웹 칸 · 하위 프레임 · 앱 문서가 아닌 페이지는 거절). 답은 `{ ok }` 이고 실패면 `error` 가 닫힌 이름 하나다(`payload` · `address` · `open`) -
// 화면은 그것으로 "브라우저를 열지 못했다" 를 말하고, 주소는 어디에도 남기지 않는다. `getAuthOrigin` 은 백엔드가 검증한 인증 출처를 읽는다(약속 · 값 모두 받는다 - 실패하면 `address`).
function createSignInBridge({ ipcMain, isAppSender, getAppOrigin, getAuthOrigin, getConnectRelayOrigin = null, openExternal, focusWindow, log = null }) {
  const guard = (fn) => (event, ...args) => {
    if (!isAppSender(event)) throw new Error('not allowed')
    return fn(...args)
  }
  ipcMain.handle(CHANNELS.open, guard(async (payload) => {
    const keys = payload && typeof payload === 'object' && !Array.isArray(payload) ? Object.keys(payload) : null
    if (!keys || keys.length !== 1 || keys[0] !== 'url') return { ok: false, error: 'payload' }
    const authOrigin = await Promise.resolve().then(() => getAuthOrigin()).catch(() => null)
    const target = signInTarget(payload.url, { appOrigin: getAppOrigin(), authOrigin })
      || (typeof getConnectRelayOrigin === 'function'
        ? connectSignInTarget(payload.url, { relayOrigin: await Promise.resolve().then(() => getConnectRelayOrigin()).catch(() => null) })
        : null)
    if (!target) return { ok: false, error: 'address' }
    try {
      await openExternal(target)
      return { ok: true }
    } catch (err) {
      // 오류의 종류 이름만 남긴다 - 문장에 주소가 섞이지 않는다고 장담할 수 없다
      if (log) log.warn('could not open the sign-in page in the system browser', (err && err.name) || 'Error')
      return { ok: false, error: 'open' }
    }
  }))
  ipcMain.handle(CHANNELS.focus, guard((...args) => {
    if (args.length > 0) return { ok: false, error: 'payload' }
    focusWindow()
    return { ok: true }
  }))
}

module.exports = {
  CHANNELS,
  CALLBACK_PATH,
  CONNECT_GO_PATH,
  HANDOFF_PARAM,
  signInTarget,
  connectSignInTarget,
  connectRelayOriginOf,
  handoffRef,
  authOriginOf,
  createSignInBridge,
}
