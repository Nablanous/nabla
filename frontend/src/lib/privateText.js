// 가린 글의 순수 판정(D703) - `components/PrivateText.jsx` 가 그리는 가림 글과 서버 문장 속 메일 찾기. React 를 부르지 않는다(node 시험: tests/surface/test_private_text_logic.py).
// 채팅 엔진의 설정 화면이 계정을 가리는 동작만 참고했다 - 그쪽은 값의 해시로 씨앗을 잡은 글자를 쓰지만 여기서는 값과 무관한 채움 글자를 자리로 돌린다(THIRD_PARTY_LICENSES.md 의 t3code `Studied for behavior only` 줄).

// 구분 글자는 제자리에 두고 나머지는 자리마다 정해진 채움 글자로 바꾼다 - 가림 글이 말하는 것은 길이와 구분 글자의 자리뿐이다.
// 우연히 원문이 채움 패턴 자체와 같아도(`kqm@rvnzhp.xsb`) 숨김 상태에서 원문이 DOM 에 남지 않도록 1칸 밀어 놓은 다른 채움 줄로 바꾼다.
const KEEP = new Set(['@', '.', '-', '_', '+'])
const FILL = 'kqmtrvnzhpwxsbjdgcfy'
const ALT_FILL = 'qmtrvnzhpwxsbjdgcfyk'

export function maskLike(value) {
  const raw = String(value ?? '')
  const maskWith = (pool) => Array.from(raw, (ch, i) => (KEEP.has(ch) ? ch : pool[i % pool.length])).join('')
  const first = maskWith(FILL)
  return raw && first.toLowerCase() === raw.toLowerCase() ? maskWith(ALT_FILL) : first
}

// 문장 속의 메일 - 따옴표 · 괄호 · 꺾쇠 · 쉼표는 주소에 들지 않는다(`Signed in as <a@b.com>,` 에서 주소만 집는다). 끝의 마침표는 주소가 아니다.
// 로컬 부분은 따옴표로 감싼 꼴(RFC 5321 - `"o connor"@example.com`)도 받고 그때는 따옴표째 주소다. 따옴표 밖의 로컬 부분은 글자 · 숫자와 RFC 5322 의 atext 전부
// (`! # $ % & ' * + - / = ? ^ _ \` { | } ~`)와 마침표다 - 하나라도 빠지면 그 앞이 가림 밖에 남는다(`support=eu@…` 의 `support=`, `=@…` 는 통째로). 아포스트로피 ·
// 마침표는 첫 글자가 아닐 때만 든다 - `o'connor@…` 는 주소째, `'owner@…'` 의 따옴표와 `...owner@…` 의 말줄임은 밖이다. 앞에 붙은 다른 atext(`**owner@…` 의 `**`)는
// 주소째 가린다 - 넓게 가리는 쪽이 새지 않는다. 역슬래시 · 콜론은 atext 가 아니라 `C:\Profiles\work@example.test` 에서는 주소만 집는다.
// 도메인은 DNS 이름의 글자(글자 · 숫자 · 결합 문자 · 하이픈)로 된 라벨을 마침표로 이은 것이라 경로 · 질의 · 조각 · 포트(`/ \ ? # :`)를 삼키지 않는다. 끝자리는
// 2~63자이고 숫자로 시작해도 된다(서버 `backend/usage.py` 의 `_EMAIL` 처럼). 국제화 도메인(`owner@例子.公司` · `a@bücher.de`)의 유니코드 글자와 그 표기가 쓰는
// 마침표(`。` `．` `｡`)도 잡고, 대괄호 주소(RFC 5321 - `owner@[192.0.2.1]` · `owner@[IPv6:2001:db8::1]`, `IPv6:` 표지는 대소문자를 가리지 않는다)도 받는다.
// 계정 메일 칸에 받을 값을 고르는 서버 판정보다 넓다 - 바깥 표면을 거르는 쪽이라 넓게 잡아야 새지 않는다.
// 주소는 `@` 에서 찾는다 - 글자마다 주소가 시작하는지 보면 `@` 가 없는 긴 낱말(base64 · 자릿수)에서 길이의 제곱으로 느려져 화면이 멈춘다.
// `BEFORE_AT` 은 `@` 와 그 앞에 이어진 로컬 부분의 글자, `DOMAIN` 은 `@` 바로 뒤에서 읽는 도메인이다
const BEFORE_AT = /(?<![\p{L}\p{N}\p{M}!#$%&'*+\/=?^_`{|}~.-])[\p{L}\p{N}\p{M}!#$%&'*+\/=?^_`{|}~.-]*@/gu
const DOMAIN = /\[(?:[Ii][Pp][Vv]6:[0-9A-Fa-f:.]+|\d{1,3}(?:\.\d{1,3}){3})\]|(?:[\p{L}\p{N}\p{M}-]+[.\u3002\uFF0E\uFF61])+[\p{L}\p{N}][\p{L}\p{N}\p{M}-]{1,62}(?![\p{L}\p{N}\p{M}-])/uy

// `at` 의 글자가 이스케이프되었는가 - 바로 앞에 이어진 역슬래시가 홀수 개다
const escaped = (source, at) => {
  let first = at
  while (first && source[first - 1] === '\\') first -= 1
  return (at - first) % 2 === 1
}

// 닫는 따옴표 `close` 의 짝 - 같은 줄에서 사이의 따옴표가 모두 이스케이프된 것 가운데 가장 앞의 것이다. 빈 따옴표(`""@…`)와 앞 주소가 이미 가져간
// 따옴표는 짝이 아니다. 없으면 -1
const openingQuote = (source, close, found) => {
  let opening = -1
  let before = found.length - 1
  for (let at = close; escaped(source, at) === (at !== close);) {
    const left = at ? source.lastIndexOf('"', at - 1) : -1
    if (left < 0 || /[\r\n]/.test(source.slice(left, at))) break
    while (before >= 0 && found[before][0] >= left) before -= 1
    if (left < close - 1 && !(before >= 0 && found[before][1] > left)) opening = left
    at = left
  }
  return opening
}

// 주소마다 `[시작, 끝)` - 왼쪽부터 겹치지 않게. 따옴표 로컬 부분(`"o connor"@…`) 안에 든 주소는 바깥 주소의 일부다
const addresses = (source) => {
  const found = []
  for (const run of source.matchAll(BEFORE_AT)) {
    const at = run.index + run[0].length - 1
    DOMAIN.lastIndex = at + 1
    const domain = DOMAIN.exec(source)
    if (!domain) continue
    let from = Math.max(run.index, found.length ? found[found.length - 1][1] : 0)
    if (source[at - 1] === '"') {
      from = openingQuote(source, at - 1, found)
      if (from < 0) continue
      while (found.length && found[found.length - 1][0] > from) found.pop()
    } else {
      while (source[from] === "'" || source[from] === '.') from += 1
      if (from === at) continue
    }
    found.push([from, DOMAIN.lastIndex])
  }
  return found
}

// 판 번호는 주소가 아니다. `@` 바로 뒤에서 판 번호 · 도메인에 드는 글자(글자 · 숫자 · `.` · `-` · `+`)를 끝까지 읽은 낱말(끝의 마침표는 뺀다)로 가른다 - 맞은 도메인
// 꼴보다 길 수 있다(`codex@0.120.0-beta.1` 은 `0.120.0-beta` 까지만 도메인 꼴이다). 닫는 괄호 · 문장 부호 앞에서 멈춘다(`[codex@0.120.0]`).
// 빌드 꼬리(`+…`)가 있는 SemVer 2.0 은 프리릴리스 마디가 무엇이든(`codex@0.120.0-beta.preview+build.4`) 판 번호다 - `+` 는 DNS 이름에 없다. 빌드 꼬리가 없으면
// 프리릴리스 뒤에는 숫자 마디만 판 번호로 받는다 - 글자 라벨이 이어지는 `owner@1.2.3-mail.example.com` 은 도메인이다. 숫자 라벨뿐인 낱말(`node@18.20.4`)도
// 판 번호다. 글자 라벨이 있는 도메인(`a@host.123`)과 대괄호 주소는 주소다
const VERSION_TOKEN = /[\p{L}\p{N}\p{M}.+\u3002\uFF0E\uFF61-]*/uy
const TRAILING = /(?<![.\u3002\uFF0E\uFF61])[.\u3002\uFF0E\uFF61]+$/u
const SEMVER_BUILD = /^\d+\.\d+(?:\.\d+)?(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*$/
const SEMVER = /^\d+\.\d+(?:\.\d+)?(?:-[0-9A-Za-z-]+(?:\.\d+)*)?$/
const LABEL_DOT = /[.\u3002\uFF0E\uFF61]/u
const isVersion = (source, at) => {
  VERSION_TOKEN.lastIndex = at
  const token = VERSION_TOKEN.exec(source)[0].replace(TRAILING, '')
  return SEMVER_BUILD.test(token) || SEMVER.test(token) || token.split(LABEL_DOT).every((label) => /^\d+$/.test(label))
}

// 경로 속 주소 - 따옴표 밖 로컬 부분이 `/` 로 시작하거나 `/` 를 둘 이상 들면 그것은 경로(`/Users/demo/profiles/owner@…` · `https://user@…`)라 마지막 `/`
// 뒤만 주소다. `/` 하나가 안에 든 `a/b@example.com` 은 RFC 5322 의 주소째다. 마지막 `/` 뒤가 비면(`/x/@…`) 자르지 않고 통째로 가린다
const pathCut = (email) => {
  if (email.startsWith('"')) return 0
  const local = email.slice(0, email.lastIndexOf('@'))
  const last = local.lastIndexOf('/')
  if (last < 0 || last === local.length - 1) return 0
  return local.startsWith('/') || local.indexOf('/') !== last ? last + 1 : 0
}

// 코드 구간을 여는 백틱 - 주소 머리의 백틱은 글 뒤쪽에 백틱이 또 있으면 마크다운 코드 표시(`` `owner@example.test` (user scope) ``)라 주소 밖이다.
// 뒤에 백틱이 없으면 atext 라 주소째 가린다(`` `owner@example.test ``). 백틱만으로 된 로컬 부분은 벗기지 않는다
const codeTicks = (source, m) => {
  const ticks = /^`*/.exec(m[0])[0].length
  return ticks && m[0][ticks] !== '@' && source.includes('`', m.index + m[0].length) ? ticks : 0
}

// 역슬래시가 바로 앞선 여는 따옴표는 앞 따옴표 글 안의 이스케이프다 - 역슬래시를 겹쳐 쓴 글(Python `!r` 의 `"review-owner\\"workspace! test"@…`)에서는
// 정규식이 뒤쪽 `"workspace! test"@…` 만 맞힌다. 같은 줄의 이스케이프되지 않은 앞 따옴표까지 주소로 넓혀 앞머리(`review-owner`)가 가림 밖에 남지 않게 한다
const quotedStart = (source, m) => {
  if (m[0][0] !== '"' || source[m.index - 1] !== '\\') return m.index
  for (let i = m.index - 2; i >= 0; i--) {
    if (source[i] === '\n' || source[i] === '\r') break
    if (source[i] === '"' && source[i - 1] !== '\\') return i
  }
  return m.index
}

/** 문장을 글 조각 `{ text }` 과 메일 조각 `{ email }` 의 차례로 나눈다 - 메일이 없으면 글 조각 하나, 빈 글이면 [] */
export function splitEmails(text) {
  const source = String(text ?? '')
  const spans = []
  for (const [index, end] of addresses(source)) {
    const m = { 0: source.slice(index, end), index }
    if (isVersion(source, index + m[0].lastIndexOf('@') + 1)) continue
    const ticks = codeTicks(source, m)
    let from = quotedStart(source, m) + ticks + pathCut(m[0].slice(ticks))
    // 넓힌 따옴표 주소가 앞서 맞힌 주소를 품으면(`"hint@inside.test review-owner\\"…"@…` 의 `hint@inside.test`) 바깥 주소 하나로 합친다
    while (spans.length && spans[spans.length - 1][1] > from) from = Math.min(from, spans.pop()[0])
    spans.push([from, m.index + m[0].length])
  }
  const out = []
  let at = 0
  for (const [from, to] of spans) {
    if (from > at) out.push({ text: source.slice(at, from) })
    out.push({ email: source.slice(from, to) })
    at = to
  }
  if (at < source.length) out.push({ text: source.slice(at) })
  return out
}

/** 글 속 주소마다 `[시작, 끝)` 자리 - 자를 자리가 주소 안인지 잰다. 주소 가운데서 자르면 잘린 조각이 메일 판정을 빠져나가 가림 밖에 남는다 */
export function emailSpans(text) {
  const spans = []
  let at = 0
  for (const part of splitEmails(text)) {
    const end = at + (part.email ?? part.text).length
    if (part.email) spans.push([at, end])
    at = end
  }
  return spans
}

/** 앞머리 장식(`lead` - `^` 로 시작하는 정규식이 맞힌 앞부분)을 벗기되 주소에 든 글자는 남긴다 - `#@example.test` 의 `#` 은 로컬 부분이라 벗기면
 *  `@example.test` 만 남아 메일 판정을 빠져나간다 */
export function stripLeadOutsideEmails(text, lead) {
  const source = String(text ?? '')
  const decoration = lead.exec(source)?.[0] || ''
  if (!decoration) return source
  const parts = splitEmails(source)
  const emailAt = parts[0]?.email != null ? 0 : parts[1]?.email != null ? parts[0].text.length : -1
  return source.slice(emailAt >= 0 && emailAt < decoration.length ? emailAt : decoration.length)
}

/** 바깥 표면(토스트 · 툴팁)에 실을 문장 - 주소마다 `…` 로 바꾼다. 주소가 없으면 그대로다 */
export const redactEmails = (text) => splitEmails(text).map((part) => (part.email ? '…' : part.text)).join('')

/** `max` 자로 자르되 주소 가운데서는 자르지 않는다(주소는 통째로 남긴다) - 잘린 주소(`work@example.t`)는 메일 판정을 빠져나가 가림 밖에 남는다 */
export function clipOutsideEmails(text, max) {
  let out = ''
  for (const part of splitEmails(text)) {
    if (out.length >= max) break
    out += part.email ?? part.text.slice(0, max - out.length)
  }
  return out
}

/** 글에 메일이 하나라도 드는가 - 바깥 표면(목록 줄 · 툴팁)이 서버가 준 꼬리표를 싣기 전에 거른다 */
export const hasEmail = (text) => typeof text === 'string' && splitEmails(text).some((part) => part.email)

/** 바깥 표면(목록 줄 · 툴팁 · 사용량 창)에 올릴 이름에서 메일 주소를 걷어 낸다(D703).
 *  `Claude Code · a@b.com` 처럼 `·` 로 이어진 계정 이름표가 메일이면 그 조각만 빼고, 문장 안의 주소는 주소만 비운다. 남는 글이 없으면 안전한 `fallback` 을 돌려준다.
 *  주소를 먼저 떼어 두고 주소 밖 글에서만 `·` 를 가르고 다듬는다 - 따옴표 로컬 부분 안의 `·` · 문장 부호(`"review-owner·workspace"@…`)가 주소를 쪼개
 *  조각마다 주소가 아닌 글로 보여 툴팁에 실리지 않는다. */
export function outerLabel(text, fallback = '') {
  const safeFallback = typeof fallback === 'string' && !hasEmail(fallback) ? fallback : ''
  const raw = String(text ?? '').trim()
  if (!raw) return safeFallback
  const parts = splitEmails(raw)
  if (!parts.some((part) => part.email)) return raw
  const labels = [[]]
  for (const part of parts) {
    if (part.email) labels[labels.length - 1].push(part)
    else part.text.split('·').forEach((piece, i) => {
      if (i) labels.push([])
      labels[labels.length - 1].push({ text: piece })
    })
  }
  const kept = labels.filter((label) => !label.some((part) => part.email)).map((label) => label.map((part) => part.text).join('').trim())
    .filter(Boolean).join(' · ')
  if (kept && !hasEmail(kept)) return kept
  const cleaned = parts.filter((part) => !part.email).map((part) => part.text).join('')
    .replace(/\(\s*\)|\[\s*\]|<\s*>|`\s*`/g, '')
    .replace(/^[\s·,:;–—-]+|[\s·,:;–—-]+$/g, '')
    .replace(/\s{2,}/g, ' ')
    .trim()
  return cleaned && !hasEmail(cleaned) ? cleaned : safeFallback
}
