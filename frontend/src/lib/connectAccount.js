// Nabla Account - Nabla Connect 의 relay 계정(`/api/connect/*`)이다. 계정 메뉴 · 로그인 덮개 · Settings › Account 가 같은 상태를 읽고 같은 로그인 · 로그아웃을 부른다.
// 한 자리에서 로그인 · 로그아웃하면 `nabla:connect-auth-changed` 를 쏘아 다른 자리가 다시 읽는다(Settings › Computers 도 쏜다). 이 PC 주인의 길이다(라우트 능력 HOST) -
// 멤버 · 다른 기기의 계정 세션에서는 부르지 않는다(부르는 쪽이 거른다). 로그인은 시스템 브라우저에서 끝나고 화면은 흐름 id 로 끝을 묻기만 한다.
import { useEffect, useState } from 'react'
import { connectApi } from '../api.js'
import { desktopSignIn, focusAfterSignIn } from './desktopBridge.js'
import { canReuseSignInAttempt, createSignInAttempt, DEFAULT_RELAY_URL, isPendingSignInAttempt, safeSignInUrl, signInAttemptView, signInReopenLabel, watchConnectAccount } from './connectAccountState.js'

export { canReuseSignInAttempt, createSignInAttempt, signInAttemptView, signInReopenLabel }

export const CONNECT_AUTH_CHANGED = 'nabla:connect-auth-changed'
const POLL_MS = 1_500
const WAIT_S = 600                       // 서버가 흐름 수명(`expires_in`)을 말하지 않을 때

export function announceConnectAuth() {
  if (typeof window !== 'undefined') window.dispatchEvent(new Event(CONNECT_AUTH_CHANGED))
}

// 한 페이지에 값 하나(D710) - 레일의 얼굴과 Settings › Account 가 같은 값을 본다. 어느 자리의 읽기든 답이 오면 모두에게 간다(Settings 가 방금 읽은 로그인을
// 레일이 놓치지 않는다). 겹친 읽기는 마지막에 시작한 것의 답만 받는다(`watchConnectAccount` 하나를 같이 쓴다). 레일의 얼굴은 이 값이 세우므로(D710 - 얼굴이 없으면
// 열어서 다시 읽을 메뉴도 없다) 못 읽은 답(null)은 쓰는 자리가 있는 동안 5초 · 30초 · 2분 뒤에 다시 묻고(앱을 막 켜 엔진이 서는 동안의 실패), 창이 포커스를 다시
// 얻으면 30초에 한 번까지 다시 읽는다(다른 창 · relay 쪽에서 바뀐 로그인)
const RETRY_MS = [5_000, 30_000, 120_000]
const FOCUS_READ_MS = 30_000
const shared = { value: undefined, subs: new Set(), told: new Set(), watch: null, retry: null, tries: 0, lastRead: 0 }

function publish(value) {
  shared.value = value
  clearTimeout(shared.retry)
  shared.retry = null
  if (value === null && shared.subs.size > 0 && shared.tries < RETRY_MS.length) {
    shared.retry = setTimeout(readShared, RETRY_MS[shared.tries])
    shared.tries += 1
  } else if (value !== null) {
    shared.tries = 0
  }
  for (const take of shared.subs) take(value)
  for (const take of shared.told) take(value)
}

/** 어느 자리의 읽기로든 그 계정을 알게 될 때마다 부른다(못 읽었으면 null) - 스스로 읽지는 않는다. 그 계정의 것을 이 브라우저에 남긴 기능이 지울 때를 안다(D885) */
export function onConnectAccount(fn) {
  shared.told.add(fn)
  return () => shared.told.delete(fn)
}

function readShared() {
  shared.watch ??= watchConnectAccount(() => connectApi.getStatus(), publish)
  shared.lastRead = Date.now()
  shared.watch.read()
}

function onFocus() {
  if (Date.now() - shared.lastRead >= FOCUS_READ_MS) readShared()
}

function subscribe(take) {
  if (shared.subs.size === 0 && typeof window !== 'undefined') {
    window.addEventListener(CONNECT_AUTH_CHANGED, readShared)
    window.addEventListener('focus', onFocus)
  }
  shared.subs.add(take)
  return () => {
    shared.subs.delete(take)
    if (shared.subs.size > 0 || typeof window === 'undefined') return
    window.removeEventListener(CONNECT_AUTH_CHANGED, readShared)
    window.removeEventListener('focus', onFocus)
    clearTimeout(shared.retry)
    shared.retry = null
    shared.tries = 0
  }
}

/** 그 계정 줄을 읽는다(`enabled` 일 때만) - undefined(아직) · null(없음 · 못 읽음) · `{ signedIn, id, email, tier, picture }`. 처음 그릴 때는 이 페이지가 마지막으로 읽은 값이고,
 *  붙을 때 · 로그인 · 로그아웃 알림 · `readAgain` 이 바뀔 때(계정 메뉴를 열 때) 다시 읽는다 - 다시 읽는 동안은 앞의 값을 그대로 둔다(위 `shared`) */
export function useConnectAccount(enabled, readAgain = null) {
  const [account, setAccount] = useState(() => (enabled ? shared.value : undefined))
  useEffect(() => {
    if (!enabled) { setAccount(undefined); return undefined }
    setAccount(shared.value)
    const leave = subscribe(setAccount)
    readShared()
    return leave
  }, [enabled, readAgain])
  return account
}

// 설정된 Relay 의 HTTPS 로그인 시작 주소만 연다.
const pageUrl = safeSignInUrl

async function openInBrowser(url) {
  const shell = desktopSignIn()
  if (shell) {
    try { return (await shell.openBrowser(url))?.ok === true } catch { return false }
  }
  if (typeof window === 'undefined' || typeof window.open !== 'function') return false
  // `noopener` 의 window.open 은 열었어도 늘 null 이라 열렸는지 알 수 없다 - 막힌 팝업은 기다리는 동안의 다시 열기 · Cancel 로 사람이 고친다(PlanAccount 와 같다)
  try { window.open(url, '_blank', 'noopener,noreferrer'); return true } catch { return false }
}

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

/** 대기 중인 재사용 가능 시도가 만료 시각에 닿으면 한 번 다시 그려 단추 문구가 `Start new sign-in` 으로 바뀌게 한다 */
export function useSignInAttemptExpiry(attempt) {
  const [, setTick] = useState(0)
  useEffect(() => {
    if (!isPendingSignInAttempt(attempt)) return undefined
    const delay = Math.max(0, attempt.expiresAt - Date.now()) + 20
    const timer = setTimeout(() => setTick((n) => n + 1), Math.min(delay, 2_147_483_647))
    return () => clearTimeout(timer)
  }, [attempt])
}

/**
 * Nabla Account 로그인 한 번 - 서버가 준 주소를 시스템 브라우저로 열고 끝날 때까지 묻는다. 끝나면 알림을 쏘고 true, 멈추면(`cancelled()`) false, 실패는 던진다.
 * `onWaiting(attempt)` 은 브라우저를 연 뒤(그리고 소비 상태가 바뀔 때) 호출된다 - 기다리는 동안의 글과 다시 열기 / 새 로그인 단추가 쓴다.
 */
export async function signInToNablaAccount({ cancelled = () => false, onWaiting = null, pollMs = POLL_MS } = {}) {
  let status, started
  try {
    status = await connectApi.getStatus()
    if (cancelled()) return false
    started = await connectApi.startAuth({})
  } catch {
    if (cancelled()) return false
    throw new Error('Could not start Nabla Account sign-in')
  }
  const attempt = createSignInAttempt(started, { fallbackWaitS: WAIT_S, relayUrl: status?.relay_url || DEFAULT_RELAY_URL })
  if (!attempt) throw new Error('Nabla Account sign-in could not start. Try again from Settings › Computers.')
  if (cancelled()) { attempt.status = 'cancelled'; return false }
  const opened = await openInBrowser(attempt.url)
  if (cancelled()) { attempt.status = 'cancelled'; return false }
  if (!opened) {
    attempt.status = 'failed'
    throw new Error('Could not open the sign-in page in your browser')
  }
  if (attempt.singleUse) attempt.consumed = true
  onWaiting?.({ ...attempt })
  while (!cancelled()) {
    await pause(pollMs)
    if (cancelled()) { attempt.status = 'cancelled'; return false }
    let answer = null
    try {
      answer = await connectApi.pollAuth(attempt.loginId)
    } catch (err) {
      if (cancelled()) return false
      if (err?.status && err.status !== 202) {
        attempt.status = err.status === 404 ? 'expired' : 'failed'
        throw new Error('Sign-in failed. Start a new sign-in.')
      }
    }
    if (cancelled()) { attempt.status = 'cancelled'; return false }
    if (answer?.status === 'authenticated') {
      attempt.status = 'authenticated'
      void focusAfterSignIn()
      announceConnectAuth()
      return true
    }
    if ((answer?.consumed || answer?.go_used || answer?.used) && !attempt.consumed) {
      attempt.consumed = true
      onWaiting?.({ ...attempt })
    }
    if (answer?.status && answer.status !== 'pending') {
      attempt.status = answer.status === 'expired' || answer.status === 'used' || answer.status === 'cancelled'
        ? answer.status
        : 'failed'
      throw new Error('Sign-in did not complete')
    }
    if (Date.now() >= attempt.expiresAt) {
      attempt.status = 'expired'
      throw new Error('Sign-in timed out before completion')
    }
  }
  attempt.status = 'cancelled'
  return false
}

/**
 * 다시 열기 - 시도가 아직 대기 중이고 소비되지 않았으며 만료 전일 때만 기존 주소를 연다.
 * 만료 · 소비됨 · 실패 · 취소된 시도라면 `startFresh` 로 새 로그인 시도를 시작한다.
 */
export async function reopenSignInPage(attempt, { startFresh = null, open = openInBrowser, now = Date.now() } = {}) {
  if (attempt?.reopening) return 'none'
  if (canReuseSignInAttempt(attempt, now)) {
    const url = pageUrl(attempt.url, attempt.relayUrl)
    if (url) {
      attempt.reopening = true
      try {
        return (await Promise.resolve(open(url))) === false ? 'none' : 'reused'
      } catch {
        return 'none'
      } finally {
        attempt.reopening = false
      }
    }
  }
  if (typeof startFresh === 'function') {
    await startFresh()
    return 'fresh'
  }
  return 'none'
}

/** Nabla Account 로그아웃 - 끝나면(실패해도) 알림을 쏘아 다른 자리가 다시 읽는다 */
export async function signOutOfNablaAccount() {
  try { await connectApi.logout() } finally { announceConnectAuth() }
}
