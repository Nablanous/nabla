// 로그인 카드(D640)의 순수 판정 - 터미널보다 먼저 보이는 줄 안의 카드(features/agent-hub/connect/SignInCard.jsx)다. 서버가 화면 조각에서 찾은 승인 페이지 · 장치 코드 · 붙여넣기 물음
// (`auth_prompt` 사건)과 세션 상태로 지금 단계와 글을 정한다. React import 없음 - 노드 시험이 부른다(tests/surface/test_sign_in_card_logic.py).
//
// 서버가 이미 벤더별 허용 목록으로 거른 주소만 보내지만, 단추를 켜기 전에 세션 정보(`info.sign_in.pages`)의 목록으로 한 번 더 댄다(`allowedPage`) -
// 그 목록 밖이거나 https 가 아니거나 사용자 정보 · 다른 포트가 붙은 주소는 열지 않는다. 데스크톱 창에서는 셸이 같은 규칙으로 세 번째로 댄다.

const own = (table, key) => (typeof key === 'string' && Object.prototype.hasOwnProperty.call(table, key) ? table[key] : undefined)

/** 카드의 모양 - 서버가 세션 정보에 싣는 `sign_in.kind`. 옛 서버 · 스텁(칸 없음)은 `terminal`(터미널을 편다)이다. */
export function signInKind(info) {
  const kind = info && info.sign_in && info.sign_in.kind
  return kind === 'page' || kind === 'menu' ? kind : 'terminal'
}

/**
 * 허용 목록(`[[host, path], ...]`)을 지난 https 승인 주소면 그 주소, 아니면 null. `https://<호스트>[:443]<경로>[?<질의>]` 가 목록의 한 쌍과 글자 그대로 맞아야 한다.
 * URL 파서(`new URL`)에 맡기지 않는다 - 파서는 인코딩된 호스트 · 점 조각 · 빈 포트를 풀어 읽어 글자로는 목록 밖인 주소를 받는다. 서버(`agent_login.page_on_list`)와
 * 데스크톱 셸(`desktop/src/agent-signin.js` 의 `signInPage`)이 같은 규칙이고, 한 입력 표로 셋의 답을 맞춘다(tests/surface/test_sign_in_card_logic.py).
 * 받는 글자는 인쇄되는 ASCII(공백 없음)뿐이고 역슬래시 · `#` 은 없다. 스킴과 호스트는 대소문자를 가리지 않고 경로는 가린다.
 */
export function allowedPage(url, pages) {
  if (!Array.isArray(pages) || !pages.length || typeof url !== 'string' || !url || url.length > 4096) return null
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

/**
 * 실제 상태 조회가 이번 로그인 시도를 확인했는가(D640). `read` 는 지금 보이는 상태 한 줄이 어느 요청의 답인지(`{seq, fresh}` - lib/useAgentStatus.js 의 `statusRead`)와
 * 그 줄의 `loggedIn`, `mark` 는 이 시도의 세션이 만들어진 순간까지 나간 상태 요청의 번호(`statusRequestMark`)다. 그 뒤에 보낸 **서버 fresh** 조회의 답만 인정한다 -
 * 시도 전에 나가 늦게 온 답 · 캐시 값 · fresh 가 아닌 읽기는 "로그인됐다" 의 근거가 아니다(그 답이 로그인을 말해도 창을 닫아 CLI 를 끊지 않는다).
 */
export function confirmsSignIn(read, mark) {
  if (!read || typeof mark !== 'number' || !Number.isFinite(mark)) return false
  return read.fresh === true && typeof read.seq === 'number' && read.seq > mark && read.loggedIn === true && read.duplicate !== true && read.unverified !== true
}

/** 이번 로그인 시도의 fresh 조회가 이미 연결된 같은 계정의 중복 로그인을 알렸는가(백엔드가 새 슬롯을 이미 정리한 경우도 포함). */
export function confirmsDuplicateSignIn(read, mark) {
  if (!read || typeof mark !== 'number' || !Number.isFinite(mark)) return false
  return read.fresh === true && typeof read.seq === 'number' && read.seq > mark && read.duplicate === true
}

export const ACCOUNT_CLEANUP_WARNING = 'Account removed. Some settings could not be cleared.'

/** 중복 확인을 받은 상태의 정리 결과도 함께 보존한다. 제거되지 않고 비활성화된 경우에는 제거됐다고 말하지 않는다. */
export function duplicateSignInOutcome(status) {
  if (!status?.duplicate_of) return null
  return { duplicateOf: status.duplicate_of, removed: status.duplicate_removed === true,
    disabled: status.duplicate_disabled === true, cleanupPending: status.cleanup_pending === true,
    removalFailed: status.duplicate_removal_failed === true }
}

export function duplicateSignInNotice(outcome) {
  const detail = [
    outcome?.removalFailed ? 'New account could not be removed.' : '',
    outcome?.cleanupPending ? (outcome.removed ? ACCOUNT_CLEANUP_WARNING : 'Some settings could not be restored.') : '',
  ].filter(Boolean).join(' ')
  return { title: 'This account is already connected.', detail }
}

/**
 * 이번 시도에서 받아들인 확인을 붙잡는다(D640, 2차 교차 검토). `held` 는 받아들인 확인 `{seq, attempt}` 또는 null, `read` 는 지금 보이는 줄(`statusRead` - `{seq, fresh, loggedIn, loggedOut}`),
 * `mark` 는 이 시도의 번호 경계, `attempt` 는 지금 시도의 번호(Try again 이 는다). 돌려주는 값이 다음 `held` 다(바뀌지 않으면 같은 객체).
 * - 아직 붙잡지 않았으면 `confirmsSignIn` 을 지난 줄만 붙잡는다(시도 뒤에 보낸 fresh 답 - 처음 받아들이는 규칙은 그대로다).
 * - 붙잡은 뒤에는 뒤따른 보통 읽기(포커스 · 60초 폴링 · 캐시)가 무엇을 말해도 풀지 않는다 - 그 답이 닫기를 취소하면 CLI 가 산 채 창이 남고, 기다림은 이미 끝나 되살릴 폴링이 없다.
 * - 푸는 것은 **붙잡은 답보다 뒤에 보낸 fresh 조회가 로그아웃 · 중복 · 미확정 고유성을 말할 때**다 - 로그아웃된 계정을 Signed in 으로 닫지 않되, 낡은 답 · fresh 가 아닌 답 ·
 *   모름(null)은 방금의 성공을 무르지 못한다. 다른 시도(`attempt` 가 다름)의 붙잡음은 없는 것으로 친다.
 */
export function signInLatch(held, read, mark, attempt) {
  const mine = held && held.attempt === attempt ? held : null
  if (!mine) return confirmsSignIn(read, mark) ? { seq: read.seq, attempt } : null
  if (read && read.fresh === true && typeof read.seq === 'number' && read.seq > mine.seq && (read.loggedOut === true || read.unverified === true || read.duplicate === true)) return null
  return mine
}

/** 주소의 호스트만 - 단추 옆에 "어디가 열리는가" 를 보인다(질의 문자열은 보이지 않는다) */
export function pageHost(url) {
  try { return new URL(url).hostname } catch { return '' }
}

/** 손으로 옮겨 칠 수 있는 짧은 주소면 그 글(`github.com/login/device`), 질의가 붙은 것은 호스트만 - 코드를 넣는 페이지를 휴대폰에서 여는 사람이 본다 */
export function pageText(url) {
  const [address, query] = String(url || '').split('?')
  return query === undefined ? address.replace(/^https:\/\//i, '') : pageHost(url)
}

/**
 * 본인의 다른 컴퓨터에 하는 로그인(D883)의 승인 페이지. 그 컴퓨터가 알려 준 주소를 이 화면이 제 표로 다시 댄 뒤에만 연다 - 서버 `agent_installers.AWAY_LOGINS` 의
 * `pages` 의 사본이고 `tests/surface/test_sign_in_card_logic.py` 가 둘을 맞춘다.
 */
export const AWAY_PAGES = Object.freeze({
  claude: [['claude.com', '/cai/oauth/authorize'], ['claude.ai', '/oauth/authorize']],
  codex: [['auth.openai.com', '/codex/device']],
  cursor: [['cursor.com', '/loginDeepControl']],
  antigravity: [['accounts.google.com', '/o/oauth2/auth']],
  kimi: [['www.kimi.ai', '/code/authorize_device'], ['www.kimi.com', '/code/authorize_device']],
  grok: [['accounts.x.ai', '/oauth2/device'], ['auth.x.ai', '/oauth2/authorize'], ['cursor.com', '/loginDeepControl']],
  copilot: [['github.com', '/login/device']],
})

/**
 * 지금 단계. 입력:
 *   state    - 세션의 상태(TerminalView 의 onState: starting · live · reconnecting · exited · disconnected · error)
 *   kind     - `signInKind(info)`
 *   prompt   - 받은 `{url, code, paste, rejected}`(허용 목록을 지난 것) 또는 null
 *   exitCode - 끝났을 때의 종료 코드(모르면 null)
 *   signedIn - 부모가 실제 상태 조회로 읽은 로그인 여부가 카드를 연 뒤에 참으로 바뀌었는가
 *   codeSent - 승인 페이지의 코드를 CLI 에 보냈는가(받고도 끝나지 않는 CLI 가 있다)
 * 단계: starting · waiting(주소를 아직 못 받았다) · approve(승인 페이지를 연다) · menu(터미널의 메뉴에 답한다) · terminal(터미널에서 마친다) ·
 *       signed-in · failed(끝났는데 0 이 아니다 · 코드를 거절당했다) · error(못 열었다) · disconnected(스트림이 끊겼다 - 프로세스는 살아 있을 수 있다)
 * 로그인 완료는 실제 상태 조회(signedIn)로 확인한다. 정상 종료 뒤에는 조회를 기다리고, 기한이 지나면 사용자가 확인할 수 있게 한다.
 */
export function cardStage({ state, kind = 'terminal', prompt = null, exitCode = null, signedIn = false, duplicate = false, timedOut = false, codeSent = false } = {}) {
  if (duplicate) return 'duplicate'
  if (signedIn) return 'signed-in'
  if (state === 'error') return 'error'
  if (state === 'exited') {
    if (exitCode !== 0) return 'failed'
    return timedOut ? 'check-sign-in' : 'checking-sign-in'
  }
  if (state === 'disconnected') return 'disconnected'
  if (state === 'starting' || !state) return 'starting'
  if (prompt && prompt.rejected) return 'failed'
  if (codeSent) return timedOut ? 'check-sign-in' : 'checking-sign-in'
  if (prompt && prompt.url) return 'approve'
  if (kind === 'menu') return 'menu'
  if (kind === 'page') return 'waiting'
  return 'terminal'
}

const AWAY_ENDS = Object.freeze({ signed_in: 'signed-in', duplicate: 'duplicate', failed: 'failed', unconfirmed: 'check-sign-in', ended: 'ended' })
/**
 * 본인의 다른 컴퓨터에서 도는 로그인(D883)의 단계 - 그 컴퓨터의 답(`stage`)을 이 PC 의 카드와 같은 단계로 읽는다. 끝났다는 말은 그 컴퓨터가 확인한 것만 옮긴다.
 *   prompt - `AWAY_PAGES` 를 지난 재료(`mergePrompt`). 승인 단계인데 없으면 이 앱이 모르는 페이지다(`new-page`)
 *   lost   - 그 컴퓨터에 되묻지 못한다. 이미 끝난 것은 연결이 끊겨도 끝난 것이다
 * 이 PC 의 카드에 없는 단계는 `ended`(그 컴퓨터에서 닫혔다)와 `new-page` 다.
 */
export function awayStage({ stage, prompt = null, codeSent = false, timedOut = false, lost = false } = {}) {
  const end = own(AWAY_ENDS, stage)
  if (end) return end
  if (lost) return 'disconnected'
  if (stage === 'checking') return 'checking-sign-in'
  if (stage !== 'approve') return 'starting'
  return prompt ? cardStage({ state: 'live', kind: 'page', prompt, codeSent, timedOut }) : 'new-page'
}

/** 터미널 출력을 처음부터 펴 둘 단계 - 없다(D699 1). 카드는 늘 접힌 채 서고, 사람이 `Show terminal output` 을 누를 때만 편다.
 *  터미널에서 답해야 하는 단계(menu · terminal)는 그 단추가 카드의 주 동작이 된다(`needsTerminal`). */
export function detailsOpenByDefault() {
  return false
}

/** 사람이 터미널에서 답해야 하는 단계 - 메뉴로 로그인하는 CLI 와 승인 페이지를 아직 모르는 CLI 다. 카드는 `Show terminal output` 을 주 동작으로 세운다 */
export const needsTerminal = (stage) => stage === 'menu' || stage === 'terminal'

/**
 * 단계마다 카드의 제목 한 줄과 풀이 한 줄(D699 1 - 명세 3.4 의 표). 승인 단계는 받은 재료가 글을 고른다: 코드가 있으면 그 코드를 넣으라고, 붙여넣기를 기다리면
 * 붙여 넣으라고, 아니면 페이지의 호스트다. `reason` 은 못 열었을 때의 까닭이다. `computer` 를 주면 본인의 다른 컴퓨터에 하는 로그인이고 어느 컴퓨터인지가 글에 선다. 끝난 명령의 종료 코드 · 서버의 끝 표지(`exited with code 1`)는 글에 싣지 않는다(D736) -
 * 사람에게는 로그인이 끝나지 않았다는 말과 다시 하기면 된다.
 */
export function stageCopy(stage, { name = '', host = '', code = false, paste = false, codeSent = false, reason = '', computer = '' } = {}) {
  const who = name || 'this agent'
  const there = computer && `${who} on ${computer}`
  switch (stage) {
    case 'starting': return { title: there ? `Starting the sign-in to ${there}…` : `Starting ${who} sign-in…`, detail: '' }
    case 'waiting': return { title: 'Waiting for browser sign-in…', detail: 'Finish in your browser, then come back here.' }
    case 'approve':
      if (code) return { title: 'Enter this code in your browser', detail: there ? `Signs in to ${there}` : 'Check that the page shows the same code.' }
      if (paste) return { title: 'Paste the code from the sign-in page', detail: there ? `Signs in to ${there}` : host }
      return { title: 'Approve the sign-in in your browser', detail: there ? `Signs in to ${there}` : host }
    case 'menu':
    case 'terminal': return { title: 'Answer a question in the terminal', detail: `${who} asks a question before it signs in.` }
    case 'signed-in': return { title: 'Signed in', detail: there }
    case 'duplicate': return { title: 'This account is already connected', detail: 'Your existing account was kept.' }
    case 'checking-sign-in': return { title: 'Checking sign-in…', detail: '' }
    case 'check-sign-in': return { title: "Couldn't confirm sign-in", detail: `Nabla couldn't confirm that you're signed in. Check your account in ${who} or try again.` }
    case 'failed': return codeSent ? { title: "That code didn't work", detail: 'Try again to get a new one.' } : {
      title: "Sign-in didn't finish",
      detail: (there && reason) || 'The sign-in stopped before it finished.',
    }
    case 'disconnected': return { title: there ? `Lost the connection to ${computer}` : 'Lost the connection to the sign-in', detail: '' }
    case 'ended': return { title: `The sign-in was closed on ${computer}`, detail: '' }
    case 'new-page': return { title: 'This version of Nabla does not know the sign-in page', detail: `Update Nabla here, or sign in on ${computer}.` }
    case 'error': return { title: reason ? `Couldn't start the sign-in - ${reason}` : "Couldn't start the sign-in", detail: '' }
    default: return { title: '', detail: '' }
  }
}

/** 한 세션의 `auth_prompt` 를 받아 카드의 재료로 바꾼다 - 허용 목록 밖의 주소는 버리고, 앞에서 받은 주소는 바뀌지 않는다(서버와 같은 규칙). */
export function mergePrompt(current, event, pages) {
  if (!event || typeof event !== 'object') return current
  const url = (current && current.url) || allowedPage(event.url, pages)
  if (!url) return current
  const code = (current && current.code) || (typeof event.code === 'string' && /^[A-Z0-9]{4}-[A-Z0-9]{4,5}$/.test(event.code) ? event.code : null)
  const paste = Boolean((current && current.paste) || event.paste === true)
  const rejected = Boolean((current && current.rejected) || event.rejected === true)
  return { url, code, paste, rejected }
}
