'use strict'
// 앱 연결(Connect Apps)의 로그인 페이지(D861) - 특화 에이전트의 앱 로그인을 시스템 브라우저로 연다(RFC 8252 - 내장 창이 아니라 사용자의 브라우저). 데스크톱 창에서 앱 문서의
// `window.open` 은 웹 칸이 되는데(D193), 로그인이 끝나면 제공자가 돌려보내는 곳이 이 PC 의 백엔드 콜백(`/api/apps/oauth/callback`)이다 - 앱 출처라 웹 칸은 그리로 가는 이동을
// 거절하고(D189 1) 로그인이 끝나지 않았다. 게다가 그 길은 `state` · `code_challenge` 가 든 주소를 탭 파일에 적는다. 이 출구는 웹 칸 · 탭 파일 어디에도 들어가지 않는다.
// 결과는 셸을 거치지 않는다: 시스템 브라우저가 콜백으로 돌아오면 백엔드가 토큰을 키링에 쓰고, 화면은 요청의 상태를 다시 읽어 안다.
//
// 앱 문서가 넘긴 주소를 믿지 않는다. 부를 수 있는 것은 앱 창의 최상위 앱 문서(`isAppSender`)뿐이고, 제공자는 앱마다 달라 호스트의 표가 없는 대신 주소의 꼴을 본다:
// https, 인쇄되는 ASCII 만(공백 · 제어 문자 · 역슬래시 · `#` 없음), 사용자 정보 없음, 이 PC 로 돌아오는 호스트가 아님, 그리고 백엔드 `app_oauth.authorization_url` 이 짓는 질의가
// 정확히 하나씩 - response_type=code · client_id · redirect_uri=<앱 출처>/api/apps/oauth/callback · state(43자) · code_challenge(S256 의 43자) · code_challenge_method=S256.
// 되돌림 주소가 이 앱의 콜백인 PKCE 로그인 주소만 지나므로, 이 출구로 아무 웹 페이지나 열 수는 없다. 주소는 로그에 싣지 않는다.
// electron 을 import 하지 않는 순수 모듈이라 node 시험(`desktop/test/app-signin.test.mjs`)이 잰다.
const { isLoopbackHost } = require('./browser/policy')

const CHANNELS = Object.freeze({ open: 'app-signin:openPage' })

const CALLBACK_PATH = '/api/apps/oauth/callback'
const SIGN_IN_URL_MAX = 8192
// `secrets.token_urlsafe(32)` 와 SHA-256 의 base64url 은 둘 다 43자다
const TOKEN = /^[A-Za-z0-9_-]{43}$/
// 창이 여는 앱의 출처 - 셸이 백엔드를 묶은 루프백 주소 하나(`http://127.0.0.1:<포트>`)
const APP_ORIGIN = /^http:\/\/127\.0\.0\.1:[0-9]{1,5}$/

// 이 앱의 콜백으로 돌아오는 로그인 주소면 그 주소(받은 글자 그대로), 아니면 null
function appSignInPage(raw, { appOrigin = null } = {}) {
  if (typeof appOrigin !== 'string' || !APP_ORIGIN.test(appOrigin) || typeof raw !== 'string' || !raw || raw.length > SIGN_IN_URL_MAX) return null
  for (let i = 0; i < raw.length; i++) {
    const code = raw.charCodeAt(i)
    if (code <= 0x20 || code >= 0x7f || code === 0x23 || code === 0x5c) return null
  }
  if (!raw.startsWith('https://')) return null
  let url
  try {
    url = new URL(raw)
  } catch {
    return null
  }
  if (url.protocol !== 'https:' || url.username || url.password || raw.slice(8).split(/[/?]/, 1)[0].includes('@') || isLoopbackHost(url.hostname)) return null
  const one = (name) => {
    const values = url.searchParams.getAll(name)
    return values.length === 1 ? values[0] : null
  }
  if (one('response_type') !== 'code' || !one('client_id') || one('redirect_uri') !== `${appOrigin}${CALLBACK_PATH}`) return null
  if (!TOKEN.test(one('state') || '') || !TOKEN.test(one('code_challenge') || '') || one('code_challenge_method') !== 'S256') return null
  return raw
}

// 앱의 최상위 문서만 이 IPC 를 쓴다. 답은 `{ ok }` 이고 실패면 `error` 가 닫힌 이름 하나다(`payload` · `address` · `open`) - 화면은 그것으로 "브라우저를 열지 못했다" 를 말한다.
function createAppSignInBridge({ ipcMain, isAppSender, getAppOrigin, openExternal, log = null }) {
  const guard = (fn) => (event, payload) => {
    if (!isAppSender(event)) throw new Error('not allowed')
    return fn(payload)
  }
  ipcMain.handle(CHANNELS.open, guard(async (payload) => {
    const keys = payload && typeof payload === 'object' && !Array.isArray(payload) ? Object.keys(payload) : null
    if (!keys || keys.length !== 1 || keys[0] !== 'url') return { ok: false, error: 'payload' }
    const target = appSignInPage(payload.url, { appOrigin: getAppOrigin() })
    if (!target) return { ok: false, error: 'address' }
    try {
      await openExternal(target)
      return { ok: true }
    } catch (err) {
      // 오류의 종류 이름만 남긴다 - 문장에 주소가 섞이지 않는다고 장담할 수 없다
      if (log) log.warn('could not open the app sign-in page in the system browser', (err && err.name) || 'Error')
      return { ok: false, error: 'open' }
    }
  }))
}

module.exports = { CHANNELS, CALLBACK_PATH, SIGN_IN_URL_MAX, appSignInPage, createAppSignInBridge }
