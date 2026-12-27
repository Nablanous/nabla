'use strict'
// 창의 Nabla 계정 로그인(D664) - Settings › Plan 의 `Sign in to Nabla` 가 Pro 를 계정 라이선스로 연다. 창은 앱 문서 밖으로 이동하지 않으므로(D189 · D193) 이 브리지가 로그인 주소를
// 시스템 브라우저에 연다(RFC 8252). 결과는 셸을 거치지 않는다: 시스템 브라우저가 이 PC 의 백엔드 콜백(`/api/plan/callback?handoff=<표지>`)으로 돌아오면 백엔드가 계정 라이선스를 받아 들이고,
// 창은 백엔드에 결과를 묻는다(`POST /api/plan/sign-in/status`). 셸은 쿠키도 앱 문서의 내용도 만지지 않는다(D189 4).
//
// 창의 Google 로그인(`signin.js`, D506)과는 따로다 - 그쪽은 주인 자신의 Supabase(BYO, `/api/auth/status` 의 `auth_origin`), 이쪽은 Nabla 계정 프로젝트(`/api/plan/account` 의
// `auth_origin`, 백엔드의 `tenancy_account`)다. 한 출구가 두 인증 출처를 받으면 어느 쪽 로그인인지 셸이 가를 수 없어 채널 · 콜백 · 출처를 모두 나눴다.
//
// 이 출구는 좁다. 부를 수 있는 것은 앱 창의 최상위 앱 문서(`isAppSender`)뿐이고, 주소는 정확한 모양의 Supabase authorize 주소여야 한다: https, 사용자 정보 없음, **출처가 백엔드가
// 준 계정 인증 출처와 정확히 같음**(셸이 토큰으로 `/api/plan/account` 에서 읽는다 - 앱 문서가 주는 값이 아니다), 경로 `/auth/v1/authorize`, 질의는 정확히 넷 - provider=google ·
// redirect_to=<앱 출처>/api/plan/callback?handoff=<표지> · code_challenge(S256 의 43자) · code_challenge_method=s256. 모양은 백엔드 `tenancy_account._start` 가 짓는 꼴이다.
// 여는 주소는 받은 글자가 아니라 검증한 값으로 다시 지은 것이고, 로그에 싣지 않는다. electron 을 import 하지 않는 순수 모듈이라 node 시험(`desktop/test/plan-signin.test.mjs`)이 잰다.

const CHANNELS = Object.freeze({ open: 'plan:openSignIn' })

const CALLBACK_PATH = '/api/plan/callback'
const AUTHORIZE_PATH = '/auth/v1/authorize'
const HANDOFF_PARAM = 'handoff'
const QUERY_NAMES = Object.freeze(['provider', 'redirect_to', 'code_challenge', 'code_challenge_method'])
const AUTH_ORIGIN = /^https:\/\/[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*(?::[0-9]{1,5})?$/
const TOKEN = /^[A-Za-z0-9_-]{43}$/
const APP_ORIGIN = /^http:\/\/127\.0\.0\.1:[0-9]{1,5}$/

function isAppOrigin(origin) {
  return typeof origin === 'string' && APP_ORIGIN.test(origin)
}

// 백엔드가 준 계정 인증 출처를 셸이 비교할 꼴로 - 모양이 맞으면 정규 출처, 아니면 null.
function authOriginOf(value) {
  if (typeof value !== 'string' || value.length > 300 || !AUTH_ORIGIN.test(value)) return null
  try {
    const url = new URL(value)
    return url.protocol === 'https:' && !url.username && !url.password && url.pathname === '/' && !url.search && !url.hash ? url.origin : null
  } catch {
    return null
  }
}

// 되돌림 주소 - 앱 출처의 계정 로그인 콜백에 `?handoff=<43자 표지>` 하나. 맞으면 표지를, 아니면 null.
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

// 앱 문서가 넘긴 주소가 시스템 브라우저로 열어도 되는 계정 로그인 주소면 다시 지은 주소를, 아니면 null. `authOrigin` 은 백엔드가 준 계정 인증 출처다(없으면 아무것도 열지 않는다).
function planSignInTarget(raw, { appOrigin = null, authOrigin = null } = {}) {
  const auth = authOriginOf(authOrigin)
  if (!isAppOrigin(appOrigin) || !auth || typeof raw !== 'string' || raw.length > 4096) return null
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

// 앱의 최상위 문서만 이 IPC 를 쓴다. 답은 `{ ok }` 이고 실패면 `error` 가 닫힌 이름 하나다(`payload` · `address` · `open`). 주소는 어디에도 남기지 않는다.
// `getAuthOrigin` 은 백엔드가 준 계정 인증 출처를 읽는다(약속 · 값 모두 받는다 - 실패하면 `address`).
function createPlanSignInBridge({ ipcMain, isAppSender, getAppOrigin, getAuthOrigin, openExternal, log = null }) {
  const guard = (fn) => (event, payload) => {
    if (!isAppSender(event)) throw new Error('not allowed')
    return fn(payload)
  }
  ipcMain.handle(CHANNELS.open, guard(async (payload) => {
    const keys = payload && typeof payload === 'object' && !Array.isArray(payload) ? Object.keys(payload) : null
    if (!keys || keys.length !== 1 || keys[0] !== 'url') return { ok: false, error: 'payload' }
    const authOrigin = await Promise.resolve().then(() => getAuthOrigin()).catch(() => null)
    const target = planSignInTarget(payload.url, { appOrigin: getAppOrigin(), authOrigin })
    if (!target) return { ok: false, error: 'address' }
    try {
      await openExternal(target)
      return { ok: true }
    } catch (err) {
      if (log) log.warn('could not open the Nabla account sign-in page in the system browser', (err && err.name) || 'Error')
      return { ok: false, error: 'open' }
    }
  }))
}

module.exports = { CHANNELS, CALLBACK_PATH, HANDOFF_PARAM, planSignInTarget, handoffRef, authOriginOf, createPlanSignInBridge }
