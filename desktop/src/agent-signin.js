'use strict'
// 앱 안 로그인 카드의 `Open sign-in page`(D640) - 벤더 CLI 가 찍은 승인 페이지를 시스템 브라우저로 연다. 데스크톱 창에서 앱 문서의 `window.open` 은 웹 칸이 되고(D193)
// 셸은 그 칸의 주소를 탭 파일(`tabs.json`)에 적으며 칸을 보이려고 화면의 덮개(Settings)를 닫는다. 승인 주소에는 `state` · `code_challenge` 가 들어 있어 디스크에
// 남으면 안 되고, Settings 에서 연 로그인 창은 덮개와 함께 닫혀 그 CLI 가 끝난다. 그래서 카드는 이 출구로만 연다 - 웹 칸 · 탭 파일 · 칸 보이기 알림 · 방문 기록
// 어디에도 들어가지 않는다.
//
// 앱 문서가 넘긴 주소를 믿지 않는다. 부를 수 있는 것은 앱 창의 최상위 앱 문서(`isAppSender`)뿐이고, 주소는 벤더 승인 페이지 허용 목록(`SIGN_IN_PAGES`)을
// 글자 그대로 지나야 한다: `https://<호스트>[:443]<경로>[?<질의>]`, 인쇄되는 ASCII 만(공백 · 제어 문자 · 역슬래시 · `#` 없음), (호스트, 경로)가 목록의 한 쌍과 같음.
// URL 파서에 맡기지 않는다(파서는 인코딩된 호스트 · 점 조각을 풀어 읽는다). 표는 백엔드 `agent_installers` 의 `LOGIN_FLOWS` 와 `AWAY_LOGINS`(D883) 의 `pages` 를 모두 모은 사본이고(셸은
// 설치본의 asar 안에서 백엔드 파일을 읽지 않는다), 같은 규칙이 백엔드 `agent_login.page_on_list` 와 화면 `signInCard.allowedPage` 에 있다 - 표와 답은
// `tests/surface/test_sign_in_card_logic.py` 가 한 입력 표로 맞춘다. 셸은 어느 벤더의 창인지 모르므로 모든 벤더의 표를 받는다(화면 · 서버는 그 세션의 벤더 표만 받는다).
// 주소는 로그에 싣지 않는다. electron 을 import 하지 않는 순수 모듈이라 node 시험(`desktop/test/agent-signin.test.mjs`)이 잰다.

const CHANNELS = Object.freeze({ open: 'agent-login:openPage' })

const SIGN_IN_URL_MAX = 4096
// (정확한 호스트, 정확한 경로) - 백엔드 `agent_installers` 의 `LOGIN_FLOWS` 와 `AWAY_LOGINS` 의 `pages` 를 모두 모은 것(claude · codex · kimi · copilot · cursor · grok · antigravity)
const SIGN_IN_PAGES = Object.freeze([
  Object.freeze(['claude.com', '/cai/oauth/authorize']),
  Object.freeze(['claude.ai', '/oauth/authorize']),
  Object.freeze(['auth.openai.com', '/oauth/authorize']),
  Object.freeze(['auth.openai.com', '/codex/device']),
  Object.freeze(['www.kimi.ai', '/code/authorize_device']),
  Object.freeze(['www.kimi.com', '/code/authorize_device']),
  Object.freeze(['github.com', '/login/device']),
  Object.freeze(['cursor.com', '/loginDeepControl']),
  Object.freeze(['accounts.x.ai', '/oauth2/device']),
  Object.freeze(['auth.x.ai', '/oauth2/authorize']),
  Object.freeze(['accounts.google.com', '/o/oauth2/auth']),
])

// 목록을 지난 승인 페이지 주소면 그 주소(받은 글자 그대로), 아니면 null
function signInPage(url, pages = SIGN_IN_PAGES) {
  if (!Array.isArray(pages) || !pages.length || typeof url !== 'string' || !url || url.length > SIGN_IN_URL_MAX) return null
  for (let i = 0; i < url.length; i++) {
    const c = url.charCodeAt(i)
    if (c < 0x21 || c > 0x7e || c === 0x5c || c === 0x23) return null
  }
  if (url.slice(0, 8).toLowerCase() !== 'https://') return null
  const rest = url.slice(8)
  let cut = rest.length
  for (const sep of ['/', '?']) {
    const at = rest.indexOf(sep)
    if (at >= 0 && at < cut) cut = at
  }
  const authority = rest.slice(0, cut).toLowerCase()
  const host = authority.endsWith(':443') ? authority.slice(0, -4) : authority
  const path = rest.slice(cut).split('?', 1)[0]
  return pages.some((p) => Array.isArray(p) && p.length === 2 && p[0] === host && p[1] === path) ? url : null
}

// 앱의 최상위 문서만 이 IPC 를 쓴다(웹 칸 · 하위 프레임 · 앱 문서가 아닌 페이지는 거절). 답은 `{ ok }` 이고 실패면 `error` 가 닫힌 이름 하나다(`payload` · `address` · `open`) -
// 화면은 그것으로 "브라우저를 열지 못했다" 를 말한다. 주소는 어디에도 남기지 않는다.
function createAgentSignInBridge({ ipcMain, isAppSender, openExternal, log = null }) {
  const guard = (fn) => (event, payload) => {
    if (!isAppSender(event)) throw new Error('not allowed')
    return fn(payload)
  }
  ipcMain.handle(CHANNELS.open, guard(async (payload) => {
    const keys = payload && typeof payload === 'object' && !Array.isArray(payload) ? Object.keys(payload) : null
    if (!keys || keys.length !== 1 || keys[0] !== 'url') return { ok: false, error: 'payload' }
    const target = signInPage(payload.url)
    if (!target) return { ok: false, error: 'address' }
    try {
      await openExternal(target)
      return { ok: true }
    } catch (err) {
      // 오류의 종류 이름만 남긴다 - 문장에 주소가 섞이지 않는다고 장담할 수 없다
      if (log) log.warn('could not open the agent sign-in page in the system browser', (err && err.name) || 'Error')
      return { ok: false, error: 'open' }
    }
  }))
}

module.exports = { CHANNELS, SIGN_IN_PAGES, SIGN_IN_URL_MAX, signInPage, createAgentSignInBridge }
