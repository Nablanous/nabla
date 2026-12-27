'use strict'
// 웹 탭의 판정(D188 · D189) — 순수 모듈이다. electron 을 import 하지 않아 node 시험(`desktop/test/browser-policy.test.mjs`)이 잰다.
// 주소 해석 · 이동 판정 · 새 창 판정 · 권한 판정과 묻기(BT3) · 페이지의 키 표 · 사각형 변환과 보이는 칸들의 자리(구획, D196) · 탭 파일
// 검증 · 내려받기 표시 · 설정 파일 · 웹 내용의 UA(D214)가 여기 하나에 있다 — 화면은 사람이 친 글을 그대로 보내고 판정은 셸의 이 모듈 한 곳이다(PRD §4.2).
//
// 판정 값은 다섯이다 — `allow`(싣는다) · `app`(앱 출처 — 어느 프레임에서도 열지 않는다, D189 1) · `outside`(바깥 전용 호스트 —
// 탭에 싣지 않고 사람이 고른 Open in system browser 로만 연다, 목록은 Q1 (b) 로 비었다) · `scheme`(http(s) 밖의 웹 · 브라우저 내부 스킴) · `external`(연결 앱을 부르는
// 스킴 — 첫 판은 열지 않는다, D189 5).

const MAX_URL = 2048
const MAX_TITLE = 200
const MAX_TAB_FILE = 4 * 1024 * 1024
const TAB_ID = /^bt_[0-9a-f]{16}$/

// 바깥 전용 호스트 — 탭에 싣지 않고 사람이 고른 Open in system browser 로만 연다(그 하위 이름 · 대소문자 · 끝의 점까지). PRD 의 Q1 이 (b) 로
// 답해져(2026-10-16, D191) 비었다 — claude.ai · gemini.google.com 도 다른 사이트처럼 사람이 친 주소로 탭에 싣고, 계정 조치의 위험은 제품의
// 주인이 지기로 했다. 판정 · 덮개 · 화면의 길은 남겨 둔다 — 다시 막기로 정하면 이 목록 한 줄이다(node 시험이 목록을 넘겨 그 길을 잰다).
const OUTSIDE_ONLY = Object.freeze([])

// 웹이 아니지만 바깥 앱을 부르지도 않는 스킴 — 막되 "다른 앱을 열려 했다" 로 알리지 않는다
const INTERNAL_SCHEMES = new Set(['file:', 'javascript:', 'data:', 'blob:', 'about:', 'chrome:', 'chrome-untrusted:',
  'chrome-extension:', 'devtools:', 'view-source:', 'filesystem:', 'ws:', 'wss:', 'ftp:'])

// 하위 프레임이 늘 쓰는 문서 — about:blank · about:srcdoc · data: · blob: 프레임과 javascript: 는 페이지 안의 일이라 둔다
const SUBFRAME_DOCUMENTS = new Set(['about:', 'data:', 'blob:', 'javascript:'])

function parseUrl(text) {
  try {
    return new URL(String(text))
  } catch {
    return null
  }
}

// 호스트의 비교 꼴 — URL 파서가 이미 소문자 · punycode 로 바꾼다. 끝의 점(`claude.ai.`)은 같은 이름이라 떼어 낸다.
function bareHost(hostname) {
  return String(hostname || '').toLowerCase().replace(/\.+$/, '')
}

// 이 PC 로 돌아오는 이름인가 — localhost 와 그 하위 이름(Chromium 은 *.localhost 를 루프백으로 푼다), 127/8, 0.0.0.0, [::1] · [::] ·
// IPv4 를 품은 IPv6(::ffff:7f00:1). IPv4 의 여러 꼴(127.1 · 0x7f.0.0.1 · 2130706433 · 끝의 점)은 URL 파서가 점 넷으로 바꾼다.
// DNS 로 루프백을 가리키는 바깥 이름(…nip.io 따위)은 여기서 못 가린다 — 그 요청은 백엔드의 Host 허용목록(D117)이 거절한다.
function isLoopbackHost(hostname) {
  const h = bareHost(hostname)
  if (h === 'localhost' || h.endsWith('.localhost')) return true
  if (h === '0.0.0.0' || /^127\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(h)) return true
  if (h.startsWith('[') && h.endsWith(']')) {
    const v6 = h.slice(1, -1)
    if (v6 === '::1' || v6 === '::') return true
    const mapped = /^::(?:ffff:)?([0-9a-f]{1,4}):([0-9a-f]{1,4})$/.exec(v6)
    if (mapped) {
      const high = parseInt(mapped[1], 16)
      return high >> 8 === 127 || (high === 0 && parseInt(mapped[2], 16) === 0)
    }
  }
  return false
}

function effectivePort(u) {
  if (u.port) return u.port
  if (u.protocol === 'https:' || u.protocol === 'wss:') return '443'
  if (u.protocol === 'http:' || u.protocol === 'ws:') return '80'
  return ''
}

// 이 PC 의 그 서버인가 — `origin` 의 포트로 가는 루프백이면 이름의 꼴(127.0.0.1 · localhost · [::1]) · 대소문자 · 포트 표기(앞의 0) · 스킴 ·
// 경로와 상관없이 그 서버다. 서버가 없으면(origin 이 null) 아무것도 아니다. 앱 출처와 채팅 엔진의 출처(D659)가 같은 규칙으로 잰다.
function sameLoopbackServer(url, origin) {
  const server = origin ? parseUrl(origin) : null
  const u = url instanceof URL ? url : parseUrl(url)
  if (!server || !u || !isLoopbackHost(u.hostname)) return false
  return effectivePort(u) === effectivePort(server)
}

// 앱 출처인가 — 백엔드가 뜨기 전(appOrigin 이 null)에는 앱이 없다.
function isAppUrl(url, appOrigin) {
  return sameLoopbackServer(url, appOrigin)
}

// Nabla 의 출처인가 — 앱 문서의 출처와 채팅 엔진의 출처(D659, 셸이 감독의 `engine.json` 에서 읽는다 — 모르면 null). 웹 칸은 둘을 어느 프레임에서도
// 열지 않는다(D189 1): 웹 칸은 다른 세션이라 엔진 출처를 열면 짝짓기 화면만 보이고, 엔진의 한 번 쓰는 주소가 탭 파일에 남는다.
function isNablaUrl(url, { appOrigin = null, engineOrigin = null } = {}) {
  return isAppUrl(url, appOrigin) || sameLoopbackServer(url, engineOrigin)
}

// 판정 함수들은 `outsideOnly` 로 목록을 받는다 — 셸은 넘기지 않아 OUTSIDE_ONLY(지금은 빈 목록)를 쓰고, node 시험이 목록을 넘겨 그 길을 잰다
function isOutsideOnlyHost(hostname, outsideOnly = OUTSIDE_ONLY) {
  const h = bareHost(hostname)
  return outsideOnly.some((domain) => h === domain || h.endsWith(`.${domain}`))
}

function schemeVerdict(protocol) {
  return INTERNAL_SCHEMES.has(protocol) ? 'scheme' : 'external'
}

// 최상위 이동(주 프레임 · 새 칸 · 자식 창 · 리다이렉트)의 판정. 최상위는 https: · http: 만이다(D189 5). 엔진 출처(D659)는 앱 출처와 같은 'app' 이다.
function topLevelVerdict(url, { appOrigin = null, engineOrigin = null, outsideOnly = OUTSIDE_ONLY } = {}) {
  const u = parseUrl(url)
  if (!u) return 'scheme'
  if (u.protocol !== 'https:' && u.protocol !== 'http:') return schemeVerdict(u.protocol)
  if (isNablaUrl(u, { appOrigin, engineOrigin })) return 'app'
  if (isOutsideOnlyHost(u.hostname, outsideOnly)) return 'outside'
  return 'allow'
}

// 하위 프레임의 판정 — 앱 출처와 엔진 출처는 어느 프레임에서도 열지 않는다(D189 1 · D659). 바깥 전용 호스트도 싣지 않는다. 파일 · 브라우저 내부
// 스킴은 막고, 페이지가 늘 쓰는 about: · data: · blob: · javascript: 프레임은 둔다.
function subframeVerdict(url, { appOrigin = null, engineOrigin = null, outsideOnly = OUTSIDE_ONLY } = {}) {
  const u = parseUrl(url)
  if (!u) return 'scheme'
  if (u.protocol === 'https:' || u.protocol === 'http:') {
    if (isNablaUrl(u, { appOrigin, engineOrigin })) return 'app'
    if (isOutsideOnlyHost(u.hostname, outsideOnly)) return 'outside'
    return 'allow'
  }
  if (SUBFRAME_DOCUMENTS.has(u.protocol)) return 'allow'
  return schemeVerdict(u.protocol)
}

// 주소 칸의 글(PRD §4.2) → {url} | {error: 'empty' | 'address' | 'scheme'}. 앞뒤 공백을 지우고, 스킴이 있으면 https: · http: 만
// 받고, 스킴이 없으면 띄어쓰기가 없고 호스트에 점이 있거나 localhost · IP 일 때만 https:// 를 붙인다(루프백은 http://). 검색은 없다(Q3)
// — 그 밖은 거절하고 친 글을 어디로도 보내지 않는다. 앱 출처 · 바깥 전용은 여기서 가리지 않는다(`topLevelVerdict` 가 따로 본다).
function parseAddress(text) {
  const t = String(text ?? '').trim()
  if (!t) return { error: 'empty' }
  if (t.length > MAX_URL) return { error: 'address' }
  // `scheme:` 뒤가 `//` 이거나 숫자(포트)가 아니면 스킴이다 — `localhost:3000` · `example.com:8080/x` 는 호스트와 포트다
  const scheme = /^([a-z][a-z0-9+.-]*):/i.exec(t)
  if (scheme) {
    const rest = t.slice(scheme[0].length)
    if (rest.startsWith('//') || !/^\d/.test(rest)) {
      const protocol = `${scheme[1].toLowerCase()}:`
      if (protocol !== 'https:' && protocol !== 'http:') return { error: 'scheme' }
      const u = parseUrl(t)
      return u && u.hostname && u.href.length <= MAX_URL ? { url: u.href } : { error: 'address' }
    }
  }
  if (/\s/.test(t)) return { error: 'address' }
  // 호스트 · 포트 · 사람 칸의 경계는 URL 파서에 맡긴다(IPv6 · 포트 · 여러 IPv4 꼴). 사람 칸(`user@host`)은 주소로 받지 않는다.
  const probe = parseUrl(`http://${t}`)
  if (!probe || !probe.hostname || probe.username || probe.password) return { error: 'address' }
  const host = bareHost(probe.hostname)
  if (!host.startsWith('[') && !(host.includes('.') || host === 'localhost' || host.endsWith('.localhost'))) return { error: 'address' }
  const u = isLoopbackHost(probe.hostname) ? probe : parseUrl(`https://${t}`)
  return u && u.hostname && u.href.length <= MAX_URL ? { url: u.href } : { error: 'address' }
}

// 새 창(setWindowOpenHandler)의 판정(D189 6 · PRD §6.5) → {action: 'tab', background} | {action: 'popup'} | {action: 'deny', reason}.
//   foreground-tab · background-tab · default · other → 같은 세션의 새 웹 칸, new-window(크기를 정한 window.open — 로그인) → 작은 자식 창.
//   자식 창에서 연 것은 모두 새 웹 칸이다(같은 칸의 자식 창은 하나다). 첫 문서의 about:blank 는 받는다(빈 창을 연 뒤 주소를 넣는 로그인).
//   보이고 포커스된 칸(또는 자식 창)에서 온 것만 받는다 — Electron 에는 Chrome 의 팝업 차단이 없다. 그 밖은 reason 'popup' 으로 거절한다.
function windowOpenVerdict({ url, disposition, appOrigin = null, engineOrigin = null, active = false, fromPopup = false, outsideOnly = OUTSIDE_ONLY } = {}) {
  const blank = url === '' || url === 'about:blank'
  const verdict = blank ? 'allow' : topLevelVerdict(url, { appOrigin, engineOrigin, outsideOnly })
  if (verdict !== 'allow') return { action: 'deny', reason: verdict }
  if (!active) return { action: 'deny', reason: 'popup' }
  if (disposition === 'new-window' && !fromPopup) return { action: 'popup' }
  return { action: 'tab', background: disposition === 'background-tab' }
}

// 앱 문서(Nabla 화면)가 연 새 창 · 앱 문서를 떠나는 이동의 판정(D193) → 'tab'(같은 세션의 새 웹 칸) | 'ignore'(어디로도 열지 않는다).
// http(s) 의 앱 밖 주소는 웹 칸이다 — 시스템 브라우저로 보내지 않는다(바깥 열기는 웹 칸 도구 줄 메뉴의 Open in system browser 하나). 바깥 전용
// 호스트도 칸을 만들고 그 칸이 덮개를 쓴다. 앱 출처 · 엔진 출처(D659 — 엔진 iframe 의 window.open · 엔진 프레임을 떠나는 이동도 여기로 온다) · http(s)
// 밖 스킴(`mailto:` 등) · 너무 긴 주소는 열지 않는다.
function appLinkAction(url, { appOrigin = null, engineOrigin = null, outsideOnly = OUTSIDE_ONLY } = {}) {
  if (typeof url !== 'string' || url.length > MAX_URL) return 'ignore'
  const verdict = topLevelVerdict(url, { appOrigin, engineOrigin, outsideOnly })
  return verdict === 'allow' || verdict === 'outside' ? 'tab' : 'ignore'
}

// 자식 창의 크기 — window.open 의 features(`width=500,height=600`)를 받되 작은 창 범위로 자른다. 위치(left · top)는 받지 않고 부르는 쪽이
// 앱 창 가운데에 놓는다(화면 밖에 뜨는 창을 막는다).
const POPUP_MIN = { width: 320, height: 240 }
const POPUP_MAX = { width: 1200, height: 900 }
const POPUP_DEFAULT = { width: 520, height: 640 }

function popupSize(features) {
  const out = { ...POPUP_DEFAULT }
  for (const part of String(features || '').split(',')) {
    const m = /^\s*(width|height)\s*=\s*(\d+)\s*$/i.exec(part)
    if (m) out[m[1].toLowerCase()] = Number(m[2])
  }
  for (const k of ['width', 'height']) out[k] = Math.min(POPUP_MAX[k], Math.max(POPUP_MIN[k], out[k]))
  return out
}

// 권한(D189 7) — 처리기 넷이 같은 판정을 쓴다. 저절로 주는 허락은 보이고 포커스된 칸의 클립보드 쓰기 하나다. 확인 처리기(동기)는
// 이것만 보므로 마이크 · 카메라(`media`)는 늘 거짓이다 — 사람이 고른 허락은 그 요청 한 번뿐이라 남겨 둘 허락이 없다(Q5 (a)).
// 알림 · 위치 · 화면 공유 · 장치 · 로컬 네트워크 접근과 이름을 모르는 것 전부는 거절한다.
function permissionVerdict(permission, { active = false } = {}) {
  return permission === 'clipboard-sanitized-write' && Boolean(active)
}

// 요청 처리기의 판정(BT3, PRD §6.6) → 'allow' | 'ask' | 'deny'. `media` 는 보이고 포커스된 웹 칸에서 온 것만 사람에게 묻는다 — 자식 창
// (로그인 팝업)에는 Nabla 의 도구 줄이 없어 물을 자리가 없으므로 거절한다. 나머지는 확인 처리기와 같은 판정이다.
function permissionRequestAction(permission, { active = false, child = false } = {}) {
  if (permission === 'media') return active && !child ? 'ask' : 'deny'
  return permissionVerdict(permission, { active }) ? 'allow' : 'deny'
}

// 묻기의 상한 — 60초 안에 답이 없으면 거절이고(PRD §6.6), 한 칸이 쌓아 둘 수 있는 묻기는 셋이다(넘는 요청은 묻지 않고 거절한다 —
// 페이지가 물음을 줄줄이 쌓지 못하게).
const PROMPT_TIMEOUT_MS = 60_000
const MAX_PROMPTS_PER_TAB = 3
const PROMPT_ID = /^bp_[0-9a-f]{16}$/

// 묻는 장치 — Electron 이 준 mediaTypes(`audio` · `video`) → ['camera', 'microphone'] 의 부분(이 순서) | null(비었거나 모르는 꼴이면
// 묻지 않고 거절한다)
function mediaDevices(mediaTypes) {
  if (!Array.isArray(mediaTypes) || !mediaTypes.length || !mediaTypes.every((t) => t === 'audio' || t === 'video')) return null
  const out = []
  if (mediaTypes.includes('video')) out.push('camera')
  if (mediaTypes.includes('audio')) out.push('microphone')
  return out
}

// 묻는 띠에 보일 호스트 — 요청한 프레임의 출처(`securityOrigin`, 없으면 `requestingUrl`)의 호스트를 주소 칸처럼 punycode 그대로.
// http(s) 가 아니면(빈 출처 · data: 프레임) null — 누가 묻는지 말할 수 없으면 묻지 않고 거절한다.
function promptHost(url) {
  const u = parseUrl(url)
  if (!u || (u.protocol !== 'https:' && u.protocol !== 'http:') || !u.hostname) return null
  return bareHost(u.hostname)
}

function isPromptId(id) {
  return typeof id === 'string' && PROMPT_ID.test(id)
}

// 페이지의 대화상자(alert · confirm · prompt, D192) — 셸이 받아 칸의 도구 줄 아래에 출처를 붙여 보인다. 글은 사이트가 사람에게 보인 말이라
// 화면에 가되 상한에서 자르고(로그에는 싣지 않는다), 한 칸에 쌓아 둘 수 있는 대화상자는 셋이다(넘는 것은 바로 닫는다 — 아니오로).
const DIALOG_TYPES = Object.freeze(['alert', 'confirm', 'prompt'])
const MAX_DIALOG_TEXT = 4000
const MAX_PROMPT_TEXT = 2000
const MAX_DIALOGS_PER_TAB = 3
const DIALOG_ID = /^bg_[0-9a-f]{16}$/

function isDialogId(id) {
  return typeof id === 'string' && DIALOG_ID.test(id)
}

// 대화상자 · 입력 글을 상한에서 자른다(글이 아니면 빈 글)
function dialogText(text, max = MAX_DIALOG_TEXT) {
  return typeof text === 'string' ? text.slice(0, max) : ''
}

// 같은 출처에서 둘째 대화상자부터 "더 띄우지 않기" 를 준다(Electron 의 safeDialogs 와 같은 규칙). counts 의 값이 -1 이면 사람이 막았다.
//   → {show: false} | {show: true, blockable}
function dialogGate(counts, origin) {
  const seen = counts.get(origin) || 0
  if (seen < 0) return { show: false }
  counts.set(origin, seen + 1)
  return { show: true, blockable: seen + 1 > 1 }
}

// 내려받기(BT3, PRD §6.7) — 표시는 이름 · 상태 · 받은 양만 싣는다(저장한 경로는 셸이 쥐고 화면에 보내지 않는다). 상태는 'progressing' ·
// 'completed' · 'cancelled' · 'failed'(되살릴 수 없게 끊김)이다.
const MAX_DOWNLOADS = 20
const MAX_NAME = 200
const DOWNLOAD_ID = /^bd_[0-9a-f]{16}$/

function isDownloadId(id) {
  return typeof id === 'string' && DOWNLOAD_ID.test(id)
}

// 내려받기를 받는가(D189 8 · D196) — 둘만 받는다. (1) 보이고 포커스된 칸 · 자식 창의 것(active — 페이지 안의 링크 · 단추). (2) 사람이 막 연
// 주소의 것(asked — Nabla 의 주소 칸 · Open · 링크로 연 주소는 키가 앱 문서에 있고, 쓰는 페이지가 `target=_blank` 로 연 새 칸은 키가 연
// 페이지에 있다) — 그 칸이 보이고 다른 페이지(연 페이지는 빼고 — 부르는 쪽이 가른다)가 키를 쥐지 않았을 때만. 보이기만 하는 pane 의
// 페이지가 스스로 시작한 내려받기는 받지 않는다 — 다른 곳에 쓰는 사람 앞에 저장 창이 떠 Enter 하나로 파일이 저장된다. 숨은 칸의 것은
// 어느 쪽으로도 받지 않는다.
function downloadVerdict({ active = false, asked = false, shown = false, otherPageFocused = false } = {}) {
  return active === true || (asked === true && shown === true && otherPageFocused !== true)
}

// 표시할 파일 이름 — 경로의 마지막 조각만, 제어 문자를 빼고, 상한에서 자른다. 비면 'download'.
function downloadName(name) {
  // eslint-disable-next-line no-control-regex
  const last = String(name ?? '').split(/[\\/]/).pop().replace(/[\u0000-\u001f\u007f]/g, '').trim()
  return (last || 'download').slice(0, MAX_NAME)
}

// 목록을 상한 안으로 — 새것이 앞이고, 넘치면 끝난 것 가운데 오래된 것부터 버린다(받는 중인 것은 버리지 않는다)
function capDownloads(rows, max = MAX_DOWNLOADS) {
  const out = [...rows]
  for (let i = out.length - 1; i >= 0 && out.length > max; i--) {
    if (out[i].state !== 'progressing') out.splice(i, 1)
  }
  return out
}

// 셸이 쥐는 웹 탭 설정(프로필의 `settings.json`) — {"schema": 1, "restoreTabs": true}. 없거나 깨졌으면 기본값이다(Q4 (a) — 되살린다).
const DEFAULT_SETTINGS = Object.freeze({ restoreTabs: true })

function parseSettings(text) {
  let doc
  try {
    doc = JSON.parse(String(text))
  } catch {
    return { ...DEFAULT_SETTINGS }
  }
  if (!doc || typeof doc !== 'object' || Array.isArray(doc) || doc.schema !== 1) return { ...DEFAULT_SETTINGS }
  return { restoreTabs: typeof doc.restoreTabs === 'boolean' ? doc.restoreTabs : DEFAULT_SETTINGS.restoreTabs }
}

function serializeSettings({ restoreTabs = DEFAULT_SETTINGS.restoreTabs } = {}) {
  return JSON.stringify({ schema: 1, restoreTabs: Boolean(restoreTabs) }) + '\n'
}

// 페이지에 포커스가 있을 때 셸이 보는 키(PRD §4.6 · D148 9) — 표 밖의 키는 페이지로 가고 셸은 그 키를 적거나 넘기지 않는다.
// 'focus-address' · 'reload' · 'reload-hard' · 'back' · 'forward' · 'close' · 'new-tab' · 'zoom-in' · 'zoom-out' · 'zoom-reset' ·
// 'fullscreen' · 'devtools'(개발 실행만) | null. 눌린 채 되풀이되는 닫기 · 새 칸은 받지 않는다(칸이 줄줄이 닫히지 않게).
function pageKeyAction(input, { platform = process.platform, dev = false } = {}) {
  if (!input || input.type !== 'keyDown') return null
  const mac = platform === 'darwin'
  const mod = mac ? Boolean(input.meta) : Boolean(input.control)
  if (mac ? input.control : input.meta) return null
  const key = String(input.key || '')
  const lower = key.length === 1 ? key.toLowerCase() : key
  const repeat = Boolean(input.isAutoRepeat)
  if (!mod && !input.alt) {
    if (key === 'F5') return input.shift ? 'reload-hard' : 'reload'
    if (key === 'F11' && !mac && !input.shift) return 'fullscreen'
    if (key === 'F12' && dev && !input.shift) return 'devtools'
    return null
  }
  if (input.alt && !mod) {
    if (input.shift) return null
    if (key === 'ArrowLeft') return 'back'
    if (key === 'ArrowRight') return 'forward'
    return null
  }
  if (input.alt) return null
  // 확대 · 축소는 앱 창의 키(`keys.js`)와 같은 글자 — Shift 를 같이 눌러야 나오는 `+` · `_` 도 받는다
  if (key === '=' || key === '+') return 'zoom-in'
  if (key === '-' || key === '_') return 'zoom-out'
  if (key === '0') return 'zoom-reset'
  if (key === 'F5') return 'reload-hard'
  if (lower === 'r') return input.shift ? 'reload-hard' : 'reload'
  if (input.shift) return null
  if (lower === 'l') return 'focus-address'
  if (lower === 'w') return repeat ? null : 'close'
  if (lower === 't') return repeat ? null : 'new-tab'
  return null
}

// 화면이 보낸 사각형(CSS px)을 뷰의 자리(DIP)로 — 앱 문서의 확대 비율을 곱한다. 가장자리를 반올림해 이웃 요소와 틈이 생기지 않게 하고,
// 음수는 0 으로 자른다. 숫자가 아닌 칸이 있으면 null.
const MAX_EDGE = 100_000

function toViewBounds(rect, zoomFactor) {
  if (!rect || typeof rect !== 'object') return null
  const z = Number.isFinite(zoomFactor) && zoomFactor > 0 ? zoomFactor : 1
  const v = {}
  for (const k of ['x', 'y', 'width', 'height']) {
    const n = Number(rect[k])
    if (typeof rect[k] !== 'number' || !Number.isFinite(n)) return null
    v[k] = n
  }
  const edge = (n) => Math.min(MAX_EDGE, Math.max(0, Math.round(n * z)))
  const left = edge(v.x)
  const top = edge(v.y)
  return { x: left, y: top, width: Math.max(0, edge(v.x + Math.max(0, v.width)) - left), height: Math.max(0, edge(v.y + Math.max(0, v.height)) - top) }
}

// 화면이 보낸 보이는 칸들의 자리(D196) — 화면은 Chat 영역을 구획으로 나눠 구획마다 고른 웹 칸을 보이므로 칸 여럿이 한꺼번에 보인다.
// [{id, x, y, width, height}](CSS px) → Map(칸 id → 뷰의 자리(DIP)) | null. 배열이 아니거나 상한(MAX_VIEWS)을 넘거나, 줄이 객체가 아니거나,
// id 가 칸 id 가 아니거나, 자리를 못 읽거나(`toViewBounds`), 같은 id 가 되풀이되면 통째로 null 이다 — 반쪽만 받아 일부 칸이 옛 자리에
// 남지 않게 한다. 빈 배열은 빈 Map(보이는 칸이 없다 — 모든 뷰가 숨는다).
const MAX_VIEWS = 16

function parseViews(rows, zoomFactor) {
  if (!Array.isArray(rows) || rows.length > MAX_VIEWS) return null
  const out = new Map()
  for (const row of rows) {
    if (!row || typeof row !== 'object' || Array.isArray(row) || !isTabId(row.id) || out.has(row.id)) return null
    const rect = toViewBounds(row, zoomFactor)
    if (!rect) return null
    out.set(row.id, rect)
  }
  return out
}

function isTabId(id) {
  return typeof id === 'string' && TAB_ID.test(id)
}

function capTitle(title) {
  return typeof title === 'string' ? title.slice(0, MAX_TITLE) : ''
}

// 탭 파일(PRD §5.5) — {"schema": 1, "tabs": [{"id", "url", "title"}]}. 주소 · 제목 · 순서만 싣는다(고른 칸 · 기록 스택 · 페이지 상태 ·
// 파비콘은 싣지 않는다 — 기록 항목은 폼 값까지 품을 수 있다).
function serializeTabFile(tabs) {
  const rows = []
  for (const tab of tabs || []) {
    if (!tab || !isTabId(tab.id) || typeof tab.url !== 'string' || tab.url.length > MAX_URL) continue
    rows.push({ id: tab.id, url: tab.url, title: capTitle(tab.title) })
  }
  return JSON.stringify({ schema: 1, tabs: rows }) + '\n'
}

// 읽을 때 검증한다 → {tabs, corrupt}. http(s) 가 아니거나 앱 출처 · 엔진 출처 · 바깥 전용 호스트인 줄, 틀린 id · 겹친 id · 너무 긴 주소의 줄은
// 버리고(잘린 주소는 다른 주소다), 제목은 상한에서 자른다. JSON 이 아니거나 꼴이 다르거나 너무 큰 파일은 깨진 것이다 — 부르는 쪽이 빈
// 목록으로 시작하고 그 파일을 `.corrupt` 로 옆에 남긴다.
function parseTabFile(text, { appOrigin = null, engineOrigin = null, outsideOnly = OUTSIDE_ONLY } = {}) {
  const broken = { tabs: [], corrupt: true }
  if (typeof text !== 'string' || text.length > MAX_TAB_FILE) return broken
  let doc
  try {
    doc = JSON.parse(text)
  } catch {
    return broken
  }
  if (!doc || typeof doc !== 'object' || Array.isArray(doc) || doc.schema !== 1 || !Array.isArray(doc.tabs)) return broken
  const seen = new Set()
  const tabs = []
  for (const row of doc.tabs) {
    if (!row || typeof row !== 'object' || !isTabId(row.id) || seen.has(row.id)) continue
    if (typeof row.url !== 'string' || row.url.length > MAX_URL || topLevelVerdict(row.url, { appOrigin, engineOrigin, outsideOnly }) !== 'allow') continue
    seen.add(row.id)
    tabs.push({ id: row.id, url: row.url, title: capTitle(row.title) })
  }
  return { tabs, corrupt: false }
}

// 웹 내용의 UA(D214) — 가운데 토큰(앱 이름 · `Electron/…` 따위)을 걷고 Chrome 판은 Chrome 이 줄여 내는 꼴(`<major>.0.0.0`)로 맞춘다.
// 바깥 틀이 다르거나 Chrome 토큰이 하나가 아니면 짐작하지 않고 입력을 그대로 돌려준다. 이미 맞춘 UA 는 제자리다(멱등).
const UA_SHAPE = /^Mozilla\/5\.0 \(([^()]+)\) AppleWebKit\/([\d.]+) \(KHTML, like Gecko\) (\S+(?: \S+)*) Safari\/([\d.]+)$/
const UA_CHROME = /^Chrome\/(\d+)(?:\.\d+)*$/

function webUserAgent(ua) {
  const text = String(ua ?? '')
  const shape = UA_SHAPE.exec(text)
  if (!shape) return text
  const chrome = shape[3].split(' ').map((token) => UA_CHROME.exec(token)).filter(Boolean)
  if (chrome.length !== 1) return text
  return `Mozilla/5.0 (${shape[1]}) AppleWebKit/${shape[2]} (KHTML, like Gecko) Chrome/${chrome[0][1]}.0.0.0 Safari/${shape[4]}`
}

module.exports = {
  MAX_URL,
  MAX_TITLE,
  OUTSIDE_ONLY,
  POPUP_MIN,
  POPUP_MAX,
  isLoopbackHost,
  sameLoopbackServer,
  isAppUrl,
  isNablaUrl,
  isOutsideOnlyHost,
  topLevelVerdict,
  subframeVerdict,
  parseAddress,
  windowOpenVerdict,
  appLinkAction,
  popupSize,
  permissionVerdict,
  permissionRequestAction,
  PROMPT_TIMEOUT_MS,
  MAX_PROMPTS_PER_TAB,
  mediaDevices,
  promptHost,
  isPromptId,
  DIALOG_TYPES,
  MAX_DIALOG_TEXT,
  MAX_PROMPT_TEXT,
  MAX_DIALOGS_PER_TAB,
  isDialogId,
  dialogText,
  dialogGate,
  MAX_DOWNLOADS,
  isDownloadId,
  downloadVerdict,
  downloadName,
  capDownloads,
  DEFAULT_SETTINGS,
  parseSettings,
  serializeSettings,
  pageKeyAction,
  toViewBounds,
  MAX_VIEWS,
  parseViews,
  isTabId,
  capTitle,
  serializeTabFile,
  parseTabFile,
  webUserAgent,
}
