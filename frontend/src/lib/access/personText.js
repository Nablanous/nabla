// 사람에 관한 글을 화면에 올리는 규칙(LP2 · D482). 표시 이름은 믿지 않는 글이다 - Google 프로필이나 초대에서 온 값이라 누가 무엇을 넣었는지 모른다.
// 그래서 글자로만 그리고(React 가 이스케이프한다 - innerHTML 은 어디에도 쓰지 않는다), 제어 문자와 방향 제어 문자(글 순서를 뒤집어 속이는 것)를 걷고, 80자로 자른다.
export const NAME_MAX = 80

// 보이지 않는 글자 - C0 · C1 제어 문자, 글 순서를 뒤집는 방향 문자(ALM 061C · LRM · RLM · 덮어쓰기 202A-202E · 격리 2066-2069), 폭이 없는 글자(200B · 2060 · 180E),
// 글을 숨기는 태그 문자(E0000-E007F). 이 글자들은 화면 글에 실려 가지 않는다 - 복사 · 툴팁 · 접근성 이름에 숨은 글이 딸려 가거나 글 순서가 뒤집히지 않게. 글 안쪽의 것은
// 공백이 되어 글자가 이어 붙지 않고, 앞뒤의 것은 공백째 걷힌다. 이름만으로 사람을 가를 수는 없다 - 같은 이름을 쓴 두 사람은 역할 표지와 서버가 정한 id 로 갈린다.
// ZWJ · ZWNJ(200C · 200D)는 이모지 · 일부 문자에 쓰여 남긴다. 소스에는 날 글자가 아니라 이스케이프로 적는다 - 방향 문자가 소스에 날로 있으면 코드 보기가 속는다(Trojan Source).
const HIDDEN = /[\u0000-\u001f\u007f-\u009f\u061c\u180e\u200b\u200e\u200f\u2060\u202a-\u202e\u2066-\u2069\u{e0000}-\u{e007f}]/gu

/** 믿지 않는 글을 한 줄 80자로(`max` 로 다른 상한). 서로게이트 쌍을 자르지 않으려고 글자 단위(코드 포인트)로 센다. */
export function displayName(value, fallback = '', max = NAME_MAX) {
  const clean = String(value ?? '').replace(HIDDEN, ' ').replace(/\s+/g, ' ').trim()
  return Array.from(clean).slice(0, max).join('') || fallback
}

/** 사용자가 친 메일 주소를 화면에 올리는 길 - 숨은 글자(방향 제어 문자 따위)를 걷고 서버의 메일 길이(254)까지만 둔다. */
export const addressText = (address) => displayName(address, '', 254)

export const ROLE_LABELS = { owner: 'Owner', editor: 'Editor', viewer: 'Viewer' }

/** 역할 코드(`access_role`)의 화면 이름. 모르는 값은 글로 정리해서 그대로 보인다. */
export const roleLabel = (role) => (Object.hasOwn(ROLE_LABELS, role) ? ROLE_LABELS[role] : displayName(role, 'Unknown'))

/** 다른 사람이 이 PC 의 에이전트를 부르게 켤 때 묻는다. 켜는 자리 셋(조직의 Members · 프로젝트의 Share 창 · Settings 의 사람 목록)이 같은 말을 한다 -
 *  그 에이전트가 프로젝트 밖의 파일도 읽는다는 것은 켜기 전에 알아야 한다(D582 · D676). */
export const askToRunAgents = (askConfirm, name) => askConfirm(`Let ${name} run agents?`, {
  hint: 'Their agents run on this computer, use your accounts, and can read files outside the project.', confirmLabel: 'Allow',
})

/** 서버가 준 시각(ISO 문자열 · 에포크 초/밀리초) → Date. 읽을 수 없으면 null. */
export function toDate(value) {
  if (value == null || value === '') return null
  const date = typeof value === 'number' ? new Date(value < 1e12 ? value * 1000 : value) : new Date(value)
  return Number.isNaN(date.getTime()) ? null : date
}

/** 짧은 시각 글 - 오늘이면 시:분, 아니면 날짜. 읽을 수 없으면 빈 글. */
export function shortTime(value) {
  const date = toDate(value)
  if (!date) return ''
  const sameDay = date.toDateString() === new Date().toDateString()
  return sameDay
    ? `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`
    : date.toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
}

/** 툴팁용 전체 시각. 읽을 수 없으면 빈 글. */
export function fullTime(value) {
  const date = toDate(value)
  return date ? date.toLocaleString() : ''
}
