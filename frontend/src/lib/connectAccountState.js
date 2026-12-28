// Nabla Account 의 순수 판정 - 상태 응답의 꼴(`connectAccountOf`), 겹친 읽기의 순서(`watchConnectAccount`), 계정 메뉴의 로그인 줄(`accountRow`)과 그 Sign out(`runSignOut`),
// 로그인 시도의 재사용 · 만료 판정(`createSignInAttempt` · `canReuseSignInAttempt` · `signInReopenLabel`).
// import 가 없다 - `connectAccount.js` 의 훅과 계정 메뉴가 쓰고, `tests/surface/test_first_run_ux_logic.py` 가 node 로 부른다.
const EMAIL_MAX = 254
const SIGN_IN_WAIT_FALLBACK_S = 300
export const DEFAULT_RELAY_URL = 'https://connect.nablanous.com'

/** 설정된 Relay 의 HTTPS 로그인 시작 주소만 허용한다. */
export function safeSignInUrl(raw, relayUrl = DEFAULT_RELAY_URL) {
  if (typeof raw !== 'string' || !/^https:\/\/[^/?#@\\]+\/v1\/auth\/(?:go|authorize)(?:\?[^#]*)?$/.test(raw) || /[\s\\]/.test(raw)) return null
  try {
    const url = new URL(raw)
    const relay = new URL(relayUrl)
    if (relay.protocol !== 'https:' || url.protocol !== 'https:' || url.origin !== relay.origin || url.username || url.password || url.hash) return null
    if (!['/v1/auth/go', '/v1/auth/authorize'].includes(url.pathname)) return null
    const expectedKey = url.pathname === '/v1/auth/go' ? 's' : 'login_id'
    if ([...url.searchParams.keys()].some((key) => key !== expectedKey) || url.searchParams.getAll(expectedKey).length !== 1 || !url.searchParams.get(expectedKey)) return null
    return url.href
  } catch { return null }
}

/** Relay 의 1회용 브라우저 시작 주소(`/v1/auth/go`)인가 - 브라우저가 한 번 열면 소비되어 다시 열면 만료/사용됨 페이지가 난다 */
export function isSingleUseSignInUrl(raw, relayUrl = DEFAULT_RELAY_URL) {
  const url = safeSignInUrl(raw, relayUrl)
  if (!url) return false
  try {
    return new URL(url).pathname.replace(/\/+$/, '') === '/v1/auth/go'
  } catch { return false }
}

/**
 * `/api/connect/auth/start` 응답에서 로그인 시도를 만든다.
 * `opened` 가 참이고 주소가 1회용(`/v1/auth/go` 또는 `single_use: true`)이면 이미 소비된 시도로 표시한다.
 */
export function createSignInAttempt(started, { now = Date.now(), opened = false, fallbackWaitS = SIGN_IN_WAIT_FALLBACK_S, relayUrl = DEFAULT_RELAY_URL } = {}) {
  const url = safeSignInUrl(started?.authorize_url, relayUrl)
  const loginId = typeof started?.login_id === 'string' && started.login_id ? started.login_id : ''
  if (!loginId || !url) return null
  const rawWait = Number(started?.expires_in)
  const waitS = Number.isFinite(rawWait) && rawWait > 0 ? rawWait : fallbackWaitS
  const singleUse = Boolean(started?.single_use) || isSingleUseSignInUrl(url, relayUrl)
  return {
    loginId,
    url,
    relayUrl,
    expiresAt: now + waitS * 1000,
    status: 'pending',
    singleUse,
    consumed: Boolean(opened && singleUse),
  }
}

/**
 * 기존 로그인 주소를 다시 열어도 되는가 - 시도가 아직 대기 중(`pending`)이고 소비되지 않았으며 만료 전(`now < expiresAt`)일 때만 참이다.
 * 만료 · 소비됨 · 실패 · 취소 · 완료된 시도는 거짓을 돌려줘 새 로그인 시도를 시작하게 한다.
 */
export function canReuseSignInAttempt(attempt, now = Date.now()) {
  return isPendingSignInAttempt(attempt, now) && Boolean(safeSignInUrl(attempt.url, attempt.relayUrl))
}

/** 화면 상태에는 로그인 주소나 흐름 ID 를 넣지 않는다. */
export function signInAttemptView(attempt) {
  const { expiresAt, status, consumed } = attempt
  return { expiresAt, status, consumed }
}

export function isPendingSignInAttempt(attempt, now = Date.now()) {
  if (!attempt || typeof attempt !== 'object') return false
  if (attempt.status !== 'pending') return false
  if (attempt.consumed) return false
  return Number.isFinite(attempt.expiresAt) && now < attempt.expiresAt
}

/** 대기 중 단추의 짧은 문구 - 기존 주소를 재사용할 수 있으면 `Open sign-in page`, 아니면 `Start new sign-in` */
export function signInReopenLabel(attempt, now = Date.now()) {
  return isPendingSignInAttempt(attempt, now) ? 'Open sign-in page' : 'Start new sign-in'
}

/** 상태 응답 → `{ signedIn, id, email, tier, picture }`. 사진은 그리기 전에 profileOf 가 Google 주소인지 검사한다. */
export function connectAccountOf(status) {
  if (!status || typeof status !== 'object' || Array.isArray(status) || typeof status.signed_in !== 'boolean') return null
  const account = status.signed_in && status.account && typeof status.account === 'object' ? status.account : {}
  const email = typeof account.email === 'string' && account.email.length <= EMAIL_MAX && account.email.includes('@') ? account.email : ''
  const picture = typeof account.picture === 'string' ? account.picture : ''
  return { signedIn: status.signed_in, id: typeof account.user_id === 'string' ? account.user_id : '', email, tier: typeof account.tier === 'string' ? account.tier : '', picture }
}

/**
 * 계정 줄 읽기 - `read()` 마다 `getStatus()` 를 한 번 묻고 그 답의 꼴을 `apply` 에 넘긴다(못 읽으면 null). 겹친 읽기는 마지막에 시작한 것의 답만 넘긴다 -
 * 메뉴를 열 때 시작한 읽기가 로그아웃 알림의 읽기보다 늦게 끝나도 방금 로그아웃한 계정을 다시 로그인으로 그리지 않는다. `stop()` 뒤의 답은 버린다.
 */
export function watchConnectAccount(getStatus, apply) {
  let latest = 0
  let live = true
  const read = () => {
    const mine = ++latest
    const take = (value) => { if (live && mine === latest) apply(value) }
    new Promise((resolve) => { resolve(getStatus()) }).then((status) => take(connectAccountOf(status)), () => take(null))
  }
  return { read, stop: () => { live = false } }
}

/**
 * 계정 메뉴의 로그인 줄 - `connect` 는 주인의 Nabla Account(undefined 아직 · null 못 읽음 · `{ signedIn }`), `lockable` 은 로그아웃해도 돌아올 문(멤버 · 공유 모드 ·
 * 다른 기기 · 열린 Google 문)이 있는 세션인가. → `{ kind: 'sign-out' | 'sign-in' | 'checking', connect, browser }` - `connect` · `browser` 는 Sign out 이 나갈 곳이다.
 * 돌아올 문이 있으면 늘 Sign out 이고 이 브라우저 세션에서 나간다(Nabla Account 에 로그인했으면 그 계정에서도 - 둘은 따로 시도한다).
 * 그런 문이 없는 한 사람 모드는 Nabla Account 만 다룬다 - 이 브라우저를 잠그면 `Continue offline` 하나만 남아 곧바로 같은 자리로 돌아온다.
 * 그 계정 상태를 아직 모르면 누를 수 없는 `checking`, 못 읽었으면 `sign-in` 이다(누르면 그 까닭을 말한다).
 */
export function accountRow(connect, lockable) {
  const linked = connect?.signedIn === true
  if (lockable) return { kind: 'sign-out', connect: linked, browser: true }
  if (linked) return { kind: 'sign-out', connect: true, browser: false }
  return { kind: connect === undefined ? 'checking' : 'sign-in', connect: false, browser: false }
}

/**
 * `accountRow` 의 Sign out 을 돌린다 - `steps` 는 `{ connect, browser }` 두 로그아웃 함수다. 두 곳은 따로 시도한다: relay 가 실패해도 이 브라우저 세션은 거둔다.
 * 그 계정이 먼저다 - 브라우저 세션을 거둔 뒤에는 `/api/connect/*` 가 인증을 잃는다. 못 나간 곳의 이름(`your Nabla Account` · `this browser`) 목록을 돌려준다.
 */
export async function runSignOut(row, steps) {
  const failed = []
  if (row.connect) {
    try { await steps.connect() } catch { failed.push('your Nabla Account') }
  }
  if (row.browser) {
    try { await steps.browser() } catch { failed.push('this browser') }
  }
  return failed
}
