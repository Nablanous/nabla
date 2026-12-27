// 레일 맨 아래 계정 항목이 그리는 프로필(D512) - 입구의 `GET /api/auth/status` 와 멤버의 `GET /api/auth/me` 또는 이 PC 주인의 `GET /api/connect/status` 로 만든다
// (신원 이음매 `owner_identity` 를 둔 뒤에도 모양은 그대로이고, D537 이 `person` 에 owner 메일과 사진을 더했다). 이름 · 메일은 믿지 않는 글이라 `cleanText` 를 지난 글자로만 쓴다.
//
// 사진(`picture`)은 서버가 그 사람의 Google 사진을 알 때만 싣고(D537 - 그 로그인의 사진, 세션에 없으면 그 Google 계정이 마지막 로그인에서 남긴 사진 - D539. 여기서도 Google 사진 호스트의
// https 만 그린다) 없으면 머리글자다. owner 의 메일은 owner 세션의
// 상태가 싣는다(D537). 이름도 모르면(한 사람 모드의 자동 로그인 - 서버가 사람을 싣지 않는다) 머리글자 대신 사람 모양 아이콘이다.
// 가져오는 모듈이 하나도 없다 - 계정 항목은 코어라 사람 여럿 모드의 폴더(공개판에서 빠진다)를 부르지 않고, node 시험이 그대로 부른다(tests/surface/test_first_run_ux_logic.py).

// 화면 글에서 걷는 글자 - 제어 문자(Cc)와 서식 문자(Cf: 방향 제어 · 폭 없는 글자 · 태그 문자). 글 안쪽의 것은 공백이 되어 글자가 이어 붙지 않는다.
// 이모지 · 일부 문자에 쓰이는 ZWJ · ZWNJ 만 남긴다. 소스에 날 글자를 두지 않으려고 코드 포인트로 짓는다(Trojan Source)
const HIDDEN = /[\p{Cc}\p{Cf}]/gu
const JOINERS = new Set([String.fromCodePoint(0x200c), String.fromCodePoint(0x200d)])
const NAME_MAX = 80

/** 믿지 않는 글을 한 줄로 - 숨은 글자를 걷고 공백을 한 칸으로 접어 `max` 글자(코드 포인트)로 자른다. 비면 `fallback`. */
export function cleanText(value, fallback = '', max = NAME_MAX) {
  const clean = String(value ?? '').replace(HIDDEN, (ch) => (JOINERS.has(ch) ? ch : ' ')).replace(/\s+/g, ' ').trim()
  return Array.from(clean).slice(0, max).join('') || fallback
}

export const ROLE_LABELS = Object.freeze({ owner: 'Owner', editor: 'Editor', viewer: 'Viewer' })

const PICTURE_HOST = 'googleusercontent.com'
const EMAIL_MAX = 254
// 머리글자로 쓰는 글자 - 글자 · 숫자만(괄호 · 이모지 · 기호로 시작하는 이름은 그 다음 글자를 본다)
const LETTER = /[\p{L}\p{N}]/u

const graphemes = (text) => {
  if (typeof Intl !== 'undefined' && typeof Intl.Segmenter === 'function') {
    return Array.from(new Intl.Segmenter(undefined, { granularity: 'grapheme' }).segment(text), (part) => part.segment)
  }
  return Array.from(text)
}

const firstLetter = (word) => graphemes(word).find((g) => LETTER.test(g)) || ''

/** 머리글자 - 이름의 첫 낱말과 마지막 낱말의 첫 글자(최대 둘), 이름이 없으면 메일 앞부분의 첫 글자. 라틴 글자는 대문자로. 없으면 빈 글. */
export function initialsOf(name, email = '') {
  const words = cleanText(name).split(' ').filter((word) => firstLetter(word))
  const picked = words.length > 1 ? [words[0], words[words.length - 1]] : words
  const letters = picked.map(firstLetter).join('')
  const fallback = letters || firstLetter(cleanText(email).split('@')[0] || '')
  return fallback.toLocaleUpperCase()
}

/** 믿을 수 있는 사진 주소만 - Google 사진 호스트의 https, 사용자 정보 · 다른 포트 없음. 아니면 빈 글(머리글자로 그린다). */
export function safePicture(value) {
  if (typeof value !== 'string' || !value || value.length > 2048 || /[\s\u0000-\u001f\u007f]/.test(value)) return ''
  let url
  try { url = new URL(value) } catch { return '' }
  const host = url.hostname.toLowerCase()
  if (url.protocol !== 'https:' || url.username || url.password || (url.port && url.port !== '443')) return ''
  return host === PICTURE_HOST || host.endsWith(`.${PICTURE_HOST}`) ? url.href : ''
}

/**
 * 입구의 상태(`status`)와 계정 세션의 내 정보(`me`, 없으면 null), 이 PC 주인의 Nabla Account(`connect` - `{ signedIn, email, picture }`, 없으면 null) → 그릴 프로필.
 * `{ name, named, email, picture, role, roleLabel, initials, member, where }` - `named` 는 서버가 이름을 말했는가(아니면 `name` 은 기본 글이다),
 * `member` 는 계정 세션(초대한 사람)인가, `where` 는 이 PC 앞(`this_pc`)인가 공유 주소(`shared`)인가.
 * 메일은 사람 정보의 것이 먼저고, 없으면 주인이 로그인한 Nabla Account 의 메일이다(계정 세션에는 쓰지 않는다).
 */
export function profileOf(status, me = null, connect = null) {
  // 계정 세션(초대한 사람)인가 - `accessStatus.isAccountSession` 과 같은 판정이다(로그인했고 `via` 가 account)
  const member = !!status?.authenticated && status.via === 'account'
  const person = status && typeof status.person === 'object' && status.person ? status.person : {}
  const mine = member && me && typeof me === 'object' && !Array.isArray(me) ? me : {}
  const source = { ...person, ...mine }
  const shownName = cleanText(source.name)
  const own = cleanText(source.email, '', EMAIL_MAX)
  const localAccount = status?.authenticated && !member && !status.remote && connect?.signedIn === true
  const linked = localAccount ? cleanText(connect.email, '', EMAIL_MAX) : ''
  const mail = !own.includes('@') && linked.includes('@') ? linked : own
  // 사람 정보가 우선이다. 다른 메일로 연결한 Nabla Account 의 사진을 이 사람 옆에 붙이지 않는다.
  const sameOwner = localAccount && (!own.includes('@') || own.toLowerCase() === linked.toLowerCase())
  const role = Object.hasOwn(ROLE_LABELS, source.access_role) ? source.access_role : (member ? '' : 'owner')
  return {
    name: shownName || (member ? 'Signed in' : 'Owner'),
    named: !!shownName,
    email: mail.includes('@') ? mail : '',
    picture: safePicture(source.picture) || (sameOwner ? safePicture(connect.picture) : ''),
    role,
    roleLabel: role ? ROLE_LABELS[role] : '',
    initials: shownName ? initialsOf(shownName) : initialsOf('', mail),
    member,
    where: status?.remote ? 'shared' : 'this_pc',
  }
}

/**
 * 레일에 계정 항목(얼굴)을 세우는가(D710 - owner 요청: 아무도 로그인하지 않았으면 얼굴 원을 그리지 않고, 로그인했으면 Google 사진을 원으로 그린다).
 * 그 사람의 계정 신원이 하나라도 있으면 선다: 계정 세션(`member` - 초대한 사람이 Google 로 들어왔다), 서버가 말한 이름(`named` - 입구 상태의 `person`. 이 PC 의
 * Google 로그인 · Google 로그인을 둔 설치의 주인 세션 · 사람 여럿 모드의 세션에 실리고, 이름을 모르는 주인에게 서버는 기본 이름 `Owner` 를 싣는다), 그 로그인의
 * Google 사진, 메일(사람 정보의 것, 또는 주인이 로그인한 Nabla Account 의 것 - 메일이 있으면 머리글자가 선다). 넷 다 없으면 옛 사람 모양 아이콘의 자리이고
 * 항목을 그리지 않는다 - 한 사람 모드의 자동 로그인, Google 로그인을 두지 않은 설치의 주인 세션(서버가 `person` 을 싣지 않는다), 아직 읽지 못한 Nabla Account 가 그렇다.
 * 요금제 화면의 Nabla 계정 로그인(라이선스)은 프로필에 들지 않는다 - 그 줄은 메일만 알고 사진이 없으며 이 판정은 그것을 읽지 않는다.
 */
export const accountShown = (profile) => !!profile && (profile.member === true || profile.named === true || !!profile.picture || !!profile.email)

const TIER_LABELS = { free: 'Free', pro: 'Pro', team: 'Team', enterprise: 'Enterprise' }

/** Nabla Account 의 등급 글(`pro` → `Pro`) - relay 가 준 믿지 않는 글이라 아는 등급만 이름으로 바꾸고 나머지는 빈 글이다(메일 같은 글을 머리에 싣지 않는다) */
export function tierLabel(tier) {
  const key = typeof tier === 'string' ? tier.trim().toLowerCase() : ''
  return Object.hasOwn(TIER_LABELS, key) ? TIER_LABELS[key] : ''
}

/** 레일 툴팁 둘째 줄 - 어디서 들어왔는가. 메일은 싣지 않는다(D703 - 레일 툴팁은 바깥 표면이다. 메일은 메뉴 머리의 가린 글이다). */
export const accountLine = (profile) => (profile.where === 'shared' ? 'Signed in at the shared address' : 'Signed in on this computer')
