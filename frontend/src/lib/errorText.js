// 오류 한 줄 + 접힌 원문(ui-overhaul S74 · C6) — `api.js` 의 `J()` 가 만든 Error(`status` · `code` · `body`)와 브라우저의 네트워크 오류 · 취소를
// "무엇이 · 어떻게" 한 줄로 바꾼다. 서버 원문은 지우지 않고 `detail` 로 돌려줘 화면의 접힌 `Details` 에 둔다.
// 순수 함수다 - React · DOM · `api.js` 를 부르지 않아(그쪽이 이 모듈을 써도 순환이 없다) node 에서 그대로 돌고, 어떤 입력에도 던지지 않는다.
// node 시험: tests/surface/test_error_text_logic.py
//
//   errorText(e, { doing }) -> { line, detail, kind }
//   line    한 줄 · 100자 이하 · 개행 없음. `doing`('save the team')가 있으면 `Couldn't save the team — <까닭>`(까닭은 소문자로 시작하고 안쪽 ` — ` 는 쉼표),
//           없으면 까닭만(대문자로 시작). 까닭이 알려 주는 것이 없으면(서버 문제 · 알 수 없음) `Couldn't save the team` 로 끝난다 - 다음 동작은 화면의 단추가 말한다(D736).
//           100자를 넘으면 까닭을 줄이고 `doing` 은 줄이지 않는다(까닭을 다 줄여도 안 들어가는 긴 `doing` 만 예외로 잘린다).
//   detail  원문 - 상태가 있으면 `HTTP 409 · <원문>`, 없으면 원문 그대로(객체는 JSON). 2000자에서 `…` 로 자른다. 상태의 이름이나 네트워크 실패 문구뿐이면 줄이 이미 한 말이라 비운다.
//   kind    ERROR_KINDS 중 하나 - 화면이 보조 동작(다시 시도 · 로그인 · Inbox 열기)을 고르는 닫힌 어휘.
//
// 까닭을 고르는 차례: 취소 → 비용 문(`code` 가 상태보다 구체적이라 409 · 422 · 202 보다 먼저) → 네트워크 → 상태(401 · 403 · 404 · 409 · 413 · 400/422 · 429 · 5xx).
// 서버 문장은 사람이 읽을 만할 때만 쓴다(`looksHuman`: 두 낱말 이상의 한 줄 · 중괄호 · 경로 · 환경변수 · 키 · 스택 · 결정 번호 · 구현 낱말이 없을 것). 전부 쓰기 어려우면
// 첫 문장, 그다음 첫 절(` — ` · `; ` · `: ` 앞)을 보고, 그래도 안 되면 종류별 고정 문구다. 401 · 403 · 5xx · 네트워크 · 취소는 늘 고정 문구다 - 원문은 `detail` 에 있다.
//
// 이 판의 결정: (1) 400 도 invalid 다(백엔드가 검증 실패를 `HTTPException(400, str(e))` 로 낸다) - 처리하지 않는 다른 4xx 는 unknown. (2) 413 도 invalid 다
// (고칠 곳이 입력이다) - `limit` 은 429 의 몫. (3) 실패가 아닌 결과(취소 · 비용 승인 대기)는 `doing` 이 있어도 `Couldn't …` 를 붙이지 않는다.
// (4) 404 · 409 · 413 · 429 · 400/422 · 비용 거절은 서버 문장이 읽을 만하면 그것을 쓴다(`Agent not found` 가 `Not found` 보다 낫다).
// (5) `detail` 의 `[object Object]` 는 `(object)` 로 바꾼다 - 어딘가에서 객체를 문자열로 이은 흔적을 화면에 그대로 싣지 않는다.
// (6) 상태 숫자가 뜻하는 말은 여기서 짓지 않는다 - 화면 전체가 쓰는 `plainText.js` 의 것이다.
import { PLAIN_FALLBACK, isTechnicalText, plainErrorText } from './plainText.js'
import { isCostApprovalText } from './spend.js'

export const ERROR_KINDS = Object.freeze([
  'auth', 'denied', 'session', 'missing', 'conflict', 'invalid', 'limit', 'server', 'offline', 'cancelled', 'cost', 'unknown',
])

const MAX_LINE = 100
const MAX_DETAIL = 2000

const unstop = (s) => s.replace(/\.$/, '')
const named = (status) => unstop(plainErrorText(`HTTP ${status}`))
// 종류별 고정 까닭 - 서버 문장을 못 쓸 때의 글이다
const REASON = {
  cancelled: 'Cancelled',
  offline: "Can't reach Nabla",
  session: 'Sign in to Nabla in the browser to do this',
  conflict: 'That changed or already exists',
  tooLarge: 'That is too large',
  invalid: 'Check what you entered',
  waiting: 'Waiting for your approval in Inbox',
  unknown: unstop(PLAIN_FALLBACK),
}

// 비용 문(서버 `spend_gate`)의 닫힌 `code` -> 서버 문장을 못 쓸 때의 까닭. `needs_cost_approval` 은 거절이 아니라 승인 대기라 따로다(REASON.waiting).
const COST_REASON = new Map([
  ['cost_bound_unavailable', "Can't cap what this would cost"],
  ['daily_cap_reached', "Today's spend cap has no room for this"],
  ['estimate_grew', 'Approve the new estimate in Inbox'],
  ['reservation_differs', 'Check the amount in Inbox'],
  ['approval_replaced', 'Approve the new request in Inbox'],
  ['spend_limit_reached', 'The approved spend limit was reached'],
])
const COST_CODE_HEAD = /^(needs_cost_approval|cost_bound_unavailable|daily_cap_reached|estimate_grew|reservation_differs|approval_replaced)\b/

// `statusText`(HTTP/1.1 의 이유 구절)와 `api.js` 의 401 문구 - 서버가 한 말이 아니라 상태의 이름이다. 상태 없는 문자열에서는 상태도 알려 준다.
const PHRASES = new Map([
  ['bad request', 400], ['unauthorized', 401], ['authentication required', 401], ['forbidden', 403], ['not found', 404],
  ['method not allowed', 405], ['request timeout', 408], ['conflict', 409], ['gone', 410], ['payload too large', 413],
  ['request entity too large', 413], ['unprocessable entity', 422], ['unprocessable content', 422], ['too many requests', 429],
  ['internal server error', 500], ['not implemented', 501], ['bad gateway', 502], ['service unavailable', 503], ['gateway timeout', 504],
])

const ABORT = /^\s*(?:AbortError|Aborted\b|The (?:operation|user) (?:was )?abort|signal is aborted)/i
// 브라우저마다 다른 `fetch` 네트워크 실패 문구 - Chromium · WebKit · Firefox · undici · React Native. 뒤에 다른 말이 붙으면(`Load failed: …`) 네트워크 실패가 아니다.
const NETWORK = new RegExp('^\\s*(?:TypeError:\\s*)?(?:' + [
  'failed to fetch', 'load failed', 'networkerror when attempting to fetch resource', 'fetch failed', 'network request failed', 'the network connection was lost', 'network error',
].join('|') + ')[.\\s]*$', 'i')
const NOISE = /^(?:unknown error|something went wrong|an error occurred|request failed)$/i                // 말은 했지만 알려 주는 것이 없다

// 줄에 어떤 사정으로도 남으면 안 되는 것(`doing` 도 이것만은 거른다) - 중괄호 · 대괄호 · 코드 · 태그 · 제어 문자, 빈 값이 문장에 새는 것
const HARD = /[{}[\]`<\u0000-\u001f\u007f]|undefined|null|\bnan\b/i
// 사람이 읽을 문장이 아닌 것의 표지 - 환경변수 · 키 · 파일 · 스택 · 상태 숫자 · 결정 번호(C10) · 구현 낱말(C11) · 느낌표 · 이모지(C7)
const STYLE = [
  /\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b/,                         // 환경변수 NABLA_API_TOKEN
  /\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b/,                     // snake_case 키 task_ids
  /\b[a-z][a-z0-9]*\.[a-z_][\w.]*/,                        // 점 경로 · 파일 이름 · 주소 policy.workspace · settings.json
  /\b[a-z]+[A-Z]\w*/,                                      // camelCase 키 agentRef
  /\b[A-Za-z]+(?:Error|Exception)\b/,                      // TypeError · ValueError
  /\b(?:traceback|exception|stack ?trace|errno)\b/i,
  /:\d+:\d+|\bline \d+\b|\bat\s+[\w$.]+\s*\(/i,            // 스택 프레임 · 위치
  /\b[DS]\d{1,4}\b|#\d+/,                                  // 결정 · 스프린트 · PR 번호
  /\bE[A-Z]{4,}\b/,                                        // errno 이름 ECONNREFUSED
  /\b\d{1,3}(?:\.\d{1,3}){3}\b|\b[a-z][\w-]*:\d{2,5}\b/i,  // IP · host:port
  /\b(?:harness|headless|roster|argv|ACP|pty)\b/i,
  /!|\p{Extended_Pictographic}/u,
]
const hasPath = (s) => /[\\/]/.test(s.replace(/\d+\/\d+/g, ''))        // `2/2` 같은 분수는 경로가 아니다
const looksHuman = (s) => s.length > 0 && s.length <= MAX_LINE && /[A-Za-z]{3}/.test(s) && /\S\s\S/.test(s) && !NOISE.test(s) && !isTechnicalText(s)
  && !HARD.test(s) && !hasPath(s) && !STYLE.some((re) => re.test(s))

// 어떤 값에서도 던지지 않게 읽는다(getter · Proxy 가 던질 수 있다)
const read = (o, key) => { try { return o[key] } catch { return undefined } }
const isArray = (v) => { try { return Array.isArray(v) } catch { return false } }
const firstText = (...vals) => vals.find((v) => typeof v === 'string' && v) || ''
const oneLine = (s) => { const t = s.trim(); return /[\r\n]/.test(t) ? '' : t.replace(/\s+/g, ' ') }
const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1)

function clip(s, n) {
  if (s.length <= n) return s
  let cut = n - 1
  const c = s.charCodeAt(cut - 1)
  if (c >= 0xd800 && c <= 0xdbff) cut -= 1                  // 서로게이트 쌍을 가르지 않는다
  return s.slice(0, cut).trimEnd() + '…'
}

function asStatus(v) {
  const n = typeof v === 'number' ? v : typeof v === 'string' && /^\d{3}$/.test(v) ? Number(v) : NaN
  return Number.isInteger(n) && n >= 100 && n <= 599 ? n : null
}

// 객체 -> JSON(순환은 `[circular]`, 이미 `HTTP n` 으로 보이는 `skip` 키는 뺀다). 비었거나 못 만들면 ''.
function dump(v, skip = '') {
  const seen = new WeakSet()
  try {
    const s = JSON.stringify(v, function replacer(k, x) {
      if (skip && k === skip && this === v) return undefined
      if (typeof x === 'bigint') return String(x)
      if (x !== null && typeof x === 'object') { if (seen.has(x)) return '[circular]'; seen.add(x) }
      return x
    })
    return typeof s === 'string' && s !== '{}' && s !== '[]' ? s : ''
  } catch { return '' }
}

// `detail` 값(문자열 · 배열 · 객체)을 글로 - `api.js` 의 `detailText` 와 같은 꼴(`field.path: msg; …`)이다.
function textOf(v, depth = 0) {
  try {
    if (v == null || depth > 3) return ''
    if (typeof v === 'string') return v
    if (typeof v === 'number' || typeof v === 'boolean') return String(v)
    if (isArray(v)) {
      return v.map((x) => {
        const msg = x !== null && typeof x === 'object' ? read(x, 'msg') : undefined
        if (typeof msg !== 'string') return textOf(x, depth + 1)
        const loc = read(x, 'loc')
        const at = isArray(loc) ? loc.filter((p) => p !== 'body').join('.') : ''
        return at ? `${at}: ${msg}` : msg
      }).filter(Boolean).join('; ')
    }
    if (typeof v === 'object') return textOf(read(v, 'message') ?? read(v, 'error') ?? read(v, 'detail'), depth + 1) || dump(v)
    return ''
  } catch { return '' }
}

// 입력 한 개를 읽는다: Error(`status` · `code` · `body`, 문장이 바뀌었으면 원문 `raw`) · 문자열 · 객체 · 배열 · 숫자 · 아무것도 아님. `message` 는 한 줄 판정에 쓰는 글, `raw` 는 원문이다.
function facts(e) {
  const d = { status: null, code: '', needs: '', name: '', message: '', raw: '' }
  if (e == null || typeof e === 'function') return d
  if (typeof e !== 'object') {
    d.raw = String(e)
    if (typeof e === 'string') d.message = e
    return d
  }
  if (isArray(e)) { d.message = d.raw = textOf(e); return d }
  const body = read(e, 'body')
  const sub = body !== null && typeof body === 'object' ? body : null
  const message = firstText(read(e, 'raw')) || read(e, 'message')
  d.status = asStatus(read(e, 'status'))
  d.code = firstText(read(e, 'code'), sub && read(sub, 'code'))
  d.needs = firstText(sub && read(sub, 'needs'), read(e, 'needs'))
  d.name = firstText(read(e, 'name'))
  d.message = typeof message === 'string' ? message
    : textOf(message ?? read(e, 'detail') ?? read(e, 'error') ?? read(e, 'msg') ?? read(e, 'statusText') ?? (sub && read(sub, 'detail')))
  d.raw = d.message || (d.name !== 'Error' ? d.name : '') || dump(e, d.status ? 'status' : '')
  return d
}

function statusFromText(message) {
  const t = message.trim().replace(/\.$/, '')
  const m = /^HTTP (\d{3})\b/.exec(t)
  return m ? asStatus(m[1]) : PHRASES.get(t.toLowerCase()) ?? null
}

// `field.path: msg; other: msg`(422 의 배열을 이은 꼴) -> 메시지 조각들. 한 조각이라도 이 꼴이 아니면 null.
function pairs(t) {
  const out = []
  for (const piece of t.split('; ')) {
    const m = /^[a-z_][\w.[\]-]*: (.+)$/.exec(piece)
    if (!m) return null
    out.push(m[1])
  }
  return out
}

// 실행 전 검사의 머리 - 무엇이 막혔는지는 그 뒤의 첫 까닭이 말한다. 둘이다: 모델(`Unavailable models in structure — blocked before run: Node 'read' → <모델 행>: <까닭>; Node …`)과
// 팀의 모양(`Flattened structure invalid: Node 'read': <까닭>; Node …`, 앞말은 없을 수도 있다)
const PREFLIGHT = new RegExp('^(?:' + [
  "(?:Unavailable models in structure|Model '[^']*' is unavailable) — blocked before run: (?:Node '[^']*' → )?(?:[\\w./-]+: )?",
  "(?:Flattened structure invalid: )?Node '[^']*': ",
].join('|') + ')')
// 은퇴한 모델의 까닭(`availability._retired_reason`) - `model retired (<이름>, <날> — 157d ago)` 를 문장으로 읽는다
const RETIRED = /^(?:Default )?model retired \((.+), (\d{4}-\d\d-\d\d) — \d+d ago\)/

// 서버가 한 말에서 한 줄로 쓸 만한 것 - 전부 · 첫 문장 · 첫 절 차례(긴 것이 먼저). 읽을 만한 것이 없으면 [].
function sayings(message) {
  const t = oneLine(message.slice(0, 1000)).replace(/^Error:\s+/, '')
  if (!t) return []
  const out = []
  const why = PREFLIGHT.test(t) ? t.replace(PREFLIGHT, '').split("; Node '", 1)[0].replace(RETIRED, '$1 ended on $2') : t
  for (const part of [...(why === t ? [] : [why, why.replace(/ \(.*$/, '')]), ...(pairs(t) || [t])]) {
    const p = part.replace(/^Value error,\s*/i, '')
    const sentence = /^(.+?[.!?])(?=\s|$)/.exec(p)
    for (const piece of [p, sentence && sentence[1], p.split(/ — |; |: /, 1)[0]]) {
      const s = (piece || '').replace(/[\s.:;,]+$/, '')
      if (looksHuman(s) && !out.includes(s)) out.push(s)
    }
  }
  return out
}

function costOf(d, status) {
  if (d.code === 'needs_cost_approval' || status === 202 || isCostApprovalText(d.message)) return 'needs_cost_approval'
  if (COST_REASON.has(d.code)) return d.code
  const m = COST_CODE_HEAD.exec(d.message)
  if (m) return m[1]
  return /^api: spend limit reached/i.test(d.message) ? 'spend_limit_reached' : ''
}

// 종류와 까닭을 정한다. texts 는 쓸 만한 서버 문장(선호 순), reason 은 고정 문구, quiet 는 실패가 아닌 결과다.
function judge(d) {
  const status = d.status ?? statusFromText(d.message)
  const said = (kind, reason) => ({ kind, texts: sayings(d.message), reason, quiet: false })
  const fixed = (kind, reason, quiet = false) => ({ kind, texts: [], reason, quiet })
  if (d.name === 'AbortError' || (status == null && ABORT.test(d.message))) return fixed('cancelled', REASON.cancelled, true)
  const cost = costOf(d, status)
  if (cost === 'needs_cost_approval') return fixed('cost', REASON.waiting, true)
  if (cost) return said('cost', COST_REASON.get(cost))
  if (status == null && NETWORK.test(d.message)) return fixed('offline', REASON.offline)
  if (d.needs === 'session' && (status == null || status === 403)) return fixed('session', REASON.session)
  if (status === 401) return fixed('auth', named(401))
  if (status === 403) return fixed('denied', named(403))
  if (status === 404 || status === 410) return said('missing', named(404))
  if (status === 409 || status === 423) return said('conflict', REASON.conflict)
  if (status === 413) return said('invalid', REASON.tooLarge)
  if (status === 400 || status === 422 || (status == null && pairs(oneLine(d.message.slice(0, 1000))))) return said('invalid', REASON.invalid)
  if (status === 429) return said('limit', named(429))
  if (status === 408 || (status != null && status >= 500)) return fixed('server', named(status))
  return said('unknown', REASON.unknown)
}

// `Couldn't <doing> — ` 뒤에 붙일 꼴: 안쪽 ` — ` 는 쉼표로, 첫 낱말이 평범한 대문자 낱말이면 소문자로(약어 · 고유명사는 둔다)
const PROPER = new Set(['Nabla', 'Inbox', 'Claude', 'Codex', 'Gemini', 'Grok', 'Hermes', 'Kimi', 'Slack', 'Buzz', 'Windows', 'Git'])
function embed(s) {
  const t = s.replace(/ — /g, ', ')
  const m = /^(?:A\b|[A-Z][a-z]+\b)/.exec(t)
  return m && !PROPER.has(m[0]) ? t.charAt(0).toLowerCase() + t.slice(1) : t
}

function compose(doing, j) {
  const bare = j.quiet || !doing
  const telling = bare || (j.kind !== 'server' && j.kind !== 'unknown')
  for (const t of telling ? [...j.texts, j.reason] : j.texts) {
    const line = bare ? cap(t) : `Couldn't ${doing} — ${embed(t)}`
    if (line.length <= MAX_LINE) return line
  }
  return clip(bare ? cap(j.reason) : `Couldn't ${doing}`, MAX_LINE)
}

// 원문: 상태가 있으면 `HTTP 409 · <원문>`(원문이 이미 `HTTP 409` 로 시작하면 그대로). 어딘가에서 객체를 문자열로 이은 흔적 `[object Object]` 만은 `(object)` 로 바꾼다.
function detailOf(d) {
  const raw = d.raw.trim().replace(/\[object Object\]/g, '(object)')
  if (!raw || /^HTTP \d{3}$/.test(raw) || PHRASES.has(unstop(raw).toLowerCase()) || NETWORK.test(raw)) return ''
  const head = d.status ? `HTTP ${d.status}` : ''
  return clip(!head || raw.startsWith(head) ? raw : `${head} · ${raw}`, MAX_DETAIL)
}

function tidyDoing(v) {
  const t = typeof v === 'string' ? oneLine(v).replace(/[\s.!?:;,]+$/, '') : ''
  return t && !HARD.test(t) ? t : ''
}

export function errorText(e, options) {
  try {
    const d = facts(e)
    const j = judge(d)
    return { line: compose(tidyDoing(read(options, 'doing')), j), detail: detailOf(d), kind: j.kind }
  } catch {
    return { line: REASON.unknown, detail: '', kind: 'unknown' }
  }
}
