// 인증되기 전에는 앱의 데이터 조회·WS 효과를 시작하지 않는다. 토큰은 브라우저 저장소에 남기지 않는다.
// 토큰을 붙여 넣는 입구는 없다(D507). 이 PC 의 화면은 자동 로그인(bootstrap - 한 사람 모드)이나 링크의 토큰(데스크톱 창 · `nabla token --url`)으로 열리고, 그 길이 없으면 Google 로그인이다 -
// 들어오는 Google 계정은 owner 가 허락한 계정뿐이다(서버가 판정한다). 이 PC 에서 Google 로 들어온 owner 는 owner 브라우저 세션(`via: "session"`)이라 앱이 열린다.
// 이 PC 에서 들어온 계정 세션(`via: "account"` - 초대 · 허용 목록의 사람)도 공유 모드든 아니든 앱을 본다(D508) - 앱의 라우트는 그 역할의 능력만큼만 열리고 밖은 서버가 403 으로 닫는다
// (Viewer 는 팀 정의 · Repository 를 읽는다). 공유 로비는 다른 기기의 계정 세션(`remote`)만 본다(`isLobbySession`).
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, holdRequests } from '../../api.js'
import { chatStoodHere } from '../../features/chat/chatMemory.js'
import NablaMark from '../brand/NablaMark.jsx'
import ErrorBoundary from '../ErrorBoundary.jsx'
import { IconSignIn } from '../icons.jsx'
import Modal from '../Modal.jsx'
import { AppLoading, SignInScreen } from './SignInScreen.jsx'
import { AccessStatusContext, canUseLinkToken, googleOpen, isAccountSession, isLobbySession, isSignedIn, signInReason } from '../../lib/access/accessStatus.js'
import { displayName } from '../../lib/access/personText.js'
import { NO_SIGN_IN, PRO_REFUSED, SIGN_IN_OFF, signInErrorMessage } from '../../lib/access/signInErrors.js'
import { readSignInFragment } from '../../lib/access/accessFragment.js'
import { desktopInfo } from '../../lib/desktopBridge.js'
import { reopenSignInPage, signInAttemptView, signInReopenLabel, signInToNablaAccount, useSignInAttemptExpiry } from '../../lib/connectAccount.js'
import { PrivateInline } from '../PrivateText.jsx'
import { extensionSlot } from '../../lib/extensions.js'
import { setRouteGate } from '../../lib/routeGate.js'

// 서버의 첫 답보다 먼저 앱을 그려도 되는 문서인가(D795) - 데스크톱 셸이 이 PC 주인의 링크 토큰을 실어 열었고, 지난번에 이 창에 그 사람의 Chat 이 섰다. 그때 보이는 것은 이 창이 기억하는
// 것뿐이고 요청은 로그인이 끝나야 떠난다. 서버가 다르게 답하면 덮개가 선다. 문서마다 한 번 정한다
const EARLY = { authenticated: true, via: 'session' }
const drawnFirst = (() => {
  const { linkToken, loginError, invite } = readSignInFragment(location.hash)
  return Boolean(desktopInfo() && linkToken && loginError === null && invite === null && chatStoodHere())
})()
const releaseRequests = drawnFirst ? holdRequests() : () => {}

// 상태를 읽고 이 화면이 스스로 열 수 있으면 연다: 링크 토큰 -> 로컬 bootstrap(한 사람 모드). `{status, refused}` 를 준다 - `refused` 는 서버가 이 화면의 자동 로그인을 거절했다는
// 뜻이다(그러면 화면이 "이 PC 에서 계속" 을 다시 내밀지 않는다). 사람 여럿 모드와 다른 기기에는 자동 로그인이 없다.
async function readAccess(linkToken) {
  let status = await api.authStatus()
  if (status.team) return { status: await readTeamAccess(status, linkToken), refused: true }
  // LAN 에서는 링크 토큰도 bootstrap 도 쓰지 않는다 - 서버가 403 으로 닫으므로 시도하지 않고 안내로 간다. 이미 인증된 LAN 세션이면 안내가 아니라 앱이다.
  if (status.remote && !status.authenticated) return { status, refused: true }
  // 이 PC 의 링크 토큰(데스크톱 창 · `nabla token --url`)은 기존 자동 로그인(`local_ui`) · tailnet · 계정 세션을
  // 소유자 토큰 세션으로 올려 조직 · 사람 관리 문(`is_local_owner`)이 바로 열리게 한다.
  if (!status.remote && linkToken && status.person?.access_role !== 'owner') {
    try {
      await api.login(linkToken)
      const next = await api.authStatus()
      status = next?.authenticated ? next : { ...status, authenticated: true, via: 'session' }
    } catch (err) {
      // 회전된 링크 토큰은 버리고 기존 세션 또는 bootstrap 으로 간다. 통신·제한 오류는 표시한다.
      if (err.status !== 401) throw err
    }
  }
  // tailnet 신원만 있으면 bootstrap 이 그 로그인에 묶인 브라우저 세션을 연다 - 링크 토큰이 401 이었어도 같은 길이다.
  let refused = false
  if (!status.authenticated || status.via === 'tailnet') {
    try {
      await api.bootstrap()
      status = { ...status, authenticated: true, via: 'session' }
    } catch (err) {
      // 원격 접속·브라우저 신호 없음은 로그인 화면으로 간다(Google 이 열려 있으면 그것). 서버 오류는 숨기지 않는다.
      if (err.status !== 403) throw err
      refused = true
    }
  }
  return { status, refused }
}

// 사람 여럿 모드 - 자동 로그인(bootstrap)이 없다. 이 PC 앞(링크 토큰을 쓸 수 있는 요청)에서만 `nabla token --url` 링크 · 데스크톱 창의 토큰이 세션이 된다. 다른 기기에서는 토큰을 시도하지 않는다.
async function readTeamAccess(status, linkToken) {
  if (linkToken && canUseLinkToken(status) && (!isSignedIn(status) || isAccountSession(status))) {
    try {
      await api.login(linkToken)
      return await api.authStatus()
    } catch (err) {
      // 회전된 링크 토큰은 버리고 로그인 화면으로 간다. 통신·제한 오류는 표시한다.
      if (err.status !== 401) throw err
    }
  }
  return status
}

// 화면의 틀(첫 읽기 뼈대 · 가운데 한 열)은 SignInScreen.jsx 가 그린다(D636 · D698). 이 파일은 상태를 읽고 상태마다 그 열에 설 것을 고른다.

/** `signIn` 은 로그인을 다른 창이 맡는 문서(데스크톱의 작은 창, D841)가 로그인의 길 대신 세우는 것이다 */
export default function AccessGate({ children, signIn = null }) {
  // 사람 여럿 모듈은 등록부의 `people` 슬롯으로 읽는다(C2-27) — 그 폴더가 없는 판에서는 Google 로그인 단추가 없어 Google 문이 닫힌 것으로 보이고,
  // 공유 로비 · 멤버 앱의 라우트 거름도 없다(한 사람 설치). 슬롯은 앱 수명 동안 그대로라 아래 콜백의 빈 의존 목록이 맞다
  const { GoogleSignIn, SharedLobby, isMemberApp, memberGate } = extensionSlot('people')
  const [status, setStatus] = useState(drawnFirst ? EARLY : null)   // 마지막으로 읽은 /api/auth/status - null 이면 아직 읽는 중이다
  const [mounted, setMounted] = useState(drawnFirst)
  const [checking, setChecking] = useState(true)
  const [error, setError] = useState('')               // 상태 · 링크 토큰 · 자동 로그인의 통신 · 제한 오류
  const [signInError, setSignInError] = useState('')   // Google 에서 돌아오며 주소 조각에 달린 오류 표지(#login-error)의 문장
  const [inviteToken, setInviteToken] = useState(null) // 주소에서 지운 초대는 메모리에만 두고 Google 시작 본문으로 보낸다
  const [autoRefused, setAutoRefused] = useState(false) // 서버가 이 화면의 자동 로그인(bootstrap)을 거절했다
  const [retrying, setRetrying] = useState(false)
  const [signingOut, setSigningOut] = useState(false)   // 거절된 멤버 세션의 쿠키를 거두는 중이다(D548)
  const [accountWaiting, setAccountWaiting] = useState(false)   // 덮개가 Nabla Account 로그인을 기다린다
  const [accountAttempt, setAccountAttempt] = useState(null)    // 현재 Nabla Account 로그인 시도(만료 · 소비 여부로 다시 열기/새 시작을 고른다)
  const accountFlow = useRef(null)                      // 도는 그 로그인 `{ cancelled }` - Cancel · Continue offline 이 멈춘다
  useSignInAttemptExpiry(accountAttempt)
  const bootRef = useRef(null)
  // 첫 읽기 뒤에 열린 탭이 받은 초대 조각의 수(아래 hashchange) - 0 이 아니면 첫 읽기의 결과가 늦게 와도 그 초대 · 오류 문장을 덮지 않는다. 첫 응답을 기다리는 사이
  // 붙여 넣은 초대가 첫 조각의 `invite: null` 에 지워져 일반 로그인으로 갔다(#406 Codex 교차 리뷰 P2)
  const fragmentSeq = useRef(0)

  // 상태를 받아들인다. 앱을 열어도 되는 세션이면 앱을 올리고, 공유 로비를 보는 세션(다른 기기의 계정 세션)이면 앱을 내린다.
  // 이 PC 에서 앱을 연 멤버면 앱이 그 사람에게 닫힌 길을 보내지 않게 거름을 꽂는다(`memberAccess.js`) - 앱이 첫 읽기를 시작하기 전이다. 다른 사람이 들어오면 그 사람의 것으로
  // 바꾸고, 잠금(로그아웃 · 만료)에는 그대로 둔다 - 덮개 아래의 앱이 그 사이에 주인의 길을 두드리지 않는다.
  const accept = useCallback((next) => {
    setStatus(next)
    if (isSignedIn(next)) {
      setRouteGate(isMemberApp(next) ? memberGate(next.person?.access_role) : null)
      setMounted(!isLobbySession(next))
    }
  }, [])
  // 안쪽이 상태를 다시 읽게 한다(공유 끝내기 · 데스크톱 창의 Google 로그인 뒤). 서버가 잠깐 없으면 앞의 상태를 그대로 둔다.
  const refresh = useCallback(async () => {
    try { accept(await api.authStatus()) } catch { /* 다음 요청에서 다시 확인한다 */ }
  }, [accept])

  useEffect(() => {
    let active = true
    // 앱은 덮개 아래에 그대로 둔다. 로그인한 사람 · 서버 칸만 비우고 사람 여럿 모드 여부(team · remote)와 로그인 방식(sign_in)은 남겨 어느 길을 보일지 안다.
    // 상태를 읽고 잠근 쪽(`checkStreamAuth`)이 실어 보낸 상태의 `refused`(Free 가 닫은 멤버 세션, D548)는 받는다 - 그래야 열린 화면이 그 문장과 Sign out 으로 바뀐다. 로그아웃의 잠금에는 없다.
    const lock = (event) => {
      setStatus((s) => ({ ...(s || {}), authenticated: false, via: null, person: undefined, server: undefined, refused: event.detail?.refused }))
      setAutoRefused(false)
      setChecking(false)
    }
    window.addEventListener('nabla:auth-required', lock)
    // StrictMode 가 효과를 두 번 시작해도 조각을 한 번 읽고 같은 로그인 약속을 기다린다.
    if (!bootRef.current) {
      // 과거 메일 확인의 성공·실패 조각도 통신 전에 지운다. 공급자 세션은 쓰지 않는다.
      const { linkToken, loginError, invite, clear } = readSignInFragment(location.hash)
      // 통신 전에 지운다 — 실패하거나 창을 닫아도 주소·현재 기록에 비밀(링크 토큰)이나 오류 표지가 남지 않는다.
      if (clear) history.replaceState(history.state, '', location.pathname + location.search)
      bootRef.current = readAccess(invite === null ? linkToken : null).then((first) => ({ ...first, loginError, invite }))
    }
    bootRef.current.then(({ status: first, refused, loginError, invite }) => {
      if (!active) return
      accept(first)
      setAutoRefused(refused)
      if (fragmentSeq.current) return              // 그 사이 더 새 초대를 받았다 - 첫 조각의 초대 · 오류 문장은 낡았다
      setInviteToken(invite)
      if (loginError !== null && (invite === '' || !isSignedIn(first))) setSignInError(signInErrorMessage(loginError))
    })
      .catch((err) => {
        if (!active) return
        setStatus((s) => (s === EARLY ? null : s))
        setError(message(err))
      })
      .finally(() => {
        releaseRequests()
        if (active) setChecking(false)
      })
    return () => { active = false; window.removeEventListener('nabla:auth-required', lock) }
  }, [accept])

  // 이미 열린 탭에 초대 주소를 붙여 넣으면 문서가 다시 뜨지 않고 조각만 바뀐다(같은 문서 이동) - 위의 첫 읽기는 다시 돌지 않으므로 초대는 여기서 받는다.
  // 받는 것은 초대뿐이다(링크 토큰 · 다른 조각은 첫 읽기의 몫). 조각은 첫 읽기처럼 바로 지우고, 새 초대는 앞의 오류 문장(예: not_invited)을 걷는다 -
  // 문장을 다는 것은 메일 확인 실패 조각(초대가 빈 문자열)뿐이다.
  useEffect(() => {
    const onHash = () => {
      const { loginError, invite, clear } = readSignInFragment(location.hash)
      if (invite === null) return
      if (clear) history.replaceState(history.state, '', location.pathname + location.search)
      fragmentSeq.current += 1
      setInviteToken(invite)
      setSignInError(invite === '' && loginError !== null ? signInErrorMessage(loginError) : '')
    }
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  // "이 PC 에서 계속" - 한 사람 모드의 이 PC 화면이 자동 로그인을 다시 한다(로그아웃 · 세션 만료 뒤). 앱은 덮개 아래에 그대로라 쓰던 글이 남는다.
  const retry = async () => {
    stopAccountFlow()
    setRetrying(true); setError(''); setSignInError('')
    try {
      const { status: next, refused } = await readAccess(null)
      accept(next)
      setAutoRefused(refused)
    } catch (err) { setError(message(err)) }
    finally { setRetrying(false) }
  }

  // 한 사람 모드의 이 PC 화면에서 Nabla Account 로 들어온다(lib/connectAccount.js) - 먼저 자동 로그인으로 이 PC 의 세션을 연다(Continue offline 과 같은 길, 그 계정의
  // 라우트가 세션을 받는다). 로그인이 시스템 브라우저에서 끝날 때까지 덮개가 기다리고, 끝나면 지금의 세션을 다시 읽어 앱을 연다(기다리는 사이 세션이 바뀌었을 수 있다).
  // 기다림마다 멈췄는지 본다 - Cancel · Continue offline 뒤의 늦은 답이 상태를 바꾸거나 다음 로그인을 시작하지 않게. 멈추거나 실패해도 Continue offline 이 그대로다
  useEffect(() => () => { if (accountFlow.current) accountFlow.current.cancelled = true }, [])
  const stopAccountFlow = () => {
    if (accountFlow.current) accountFlow.current.cancelled = true
    accountFlow.current = null
    setAccountWaiting(false); setAccountAttempt(null)
  }
  const signInWithAccount = async () => {
    if (accountFlow.current && !accountFlow.current.attempt) return
    if (accountFlow.current) accountFlow.current.cancelled = true
    const flow = { cancelled: false }
    accountFlow.current = flow
    setAccountWaiting(true); setAccountAttempt(null); setError(''); setSignInError('')
    try {
      const { status: next, refused } = await readAccess(null)
      if (flow.cancelled) return
      setAutoRefused(refused)
      if (!isSignedIn(next)) { accept(next); return }
      if (await signInToNablaAccount({
        cancelled: () => flow.cancelled,
        onWaiting: (attempt) => { if (!flow.cancelled) { flow.attempt = attempt; setAccountAttempt(signInAttemptView(attempt)) } },
      }) && !flow.cancelled) {
        try {
          const latest = await api.authStatus()
          if (!flow.cancelled) accept(latest)
        } catch { /* 다음 요청에서 다시 확인한다 */ }
      }
    } catch (err) {
      if (!flow.cancelled) setError(message(err))
    } finally {
      if (accountFlow.current === flow) stopAccountFlow()
    }
  }
  const reopenAccountSignIn = () => {
    const attempt = accountFlow.current?.attempt
    if (attempt) return reopenSignInPage(attempt, { startFresh: signInWithAccount })
  }

  // Free 설치가 이 브라우저의 멤버 세션을 거절한다(상태의 `refused`, D548) - 로그인 입구만 열려 있으므로 쿠키를 거두는 단추를 보이고, owner 는 같은 화면의 Google 로 다시 들어온다.
  // 로그아웃 뒤 상태를 다시 읽어야 거절 표지가 걷힌다(`lock` 은 앞의 상태를 그대로 둔다).
  const signOut = async () => {
    setSigningOut(true); setError('')
    try { await api.logout(); await refresh() } catch (err) { setError(message(err)) }
    finally { setSigningOut(false) }
  }
  const refusedSession = status?.refused === 'needs_pro' && (
    <div className="space-y-3" data-testid="refused-session">
      <p role="alert" className="signin-alert">{PRO_REFUSED}</p>
      <button type="button" onClick={signOut} disabled={signingOut} aria-busy={signingOut || undefined} className="btn-secondary btn-lg btn-solo w-full">Sign out</button>
    </div>
  )

  const context = useMemo(() => ({ status, refresh }), [status, refresh])
  const acceptingInvite = inviteToken !== null
  const lobby = isLobbySession(status) && !acceptingInvite
  const open = isSignedIn(status) && !lobby && !acceptingInvite
  // 데스크톱 셸의 창도 같은 단추다 - 창은 앱 문서 밖으로 이동하지 못하므로 단추가 로그인 주소를 시스템 브라우저로 열고 결과를 서버에서 넘겨받는다(D506, `GoogleSignIn`).
  const googleDoor = Boolean(GoogleSignIn) && googleOpen(status)
  const remote = !!status?.remote
  // 한 사람 모드의 이 PC 화면은 자동 로그인을 다시 할 수 있다 - 서버가 이 화면의 자동 로그인을 거절했으면 내밀지 않는다.
  const canContinue = !remote && !status?.team && !autoRefused
  const reason = signInReason(status)
  const errorLine = error && <p role="alert" className="signin-alert"><PrivateInline text={error} /></p>
  // 앱 위의 덮개(로그아웃 · 만료 뒤)는 제목과 한 줄이 다르다(D698) - 앱은 덮개 아래에 그대로라 쓰던 글이 남는다. 초대를 받는 덮개는 초대의 글 그대로다
  const again = mounted && !acceptingInvite
  const title = again ? 'Sign in again' : 'Sign in to Nabla'
  const lead = again ? 'Pick up where you left off.' : 'Your coding agents, in one place.'
  const header = (heading, line) => (
    <div className="space-y-1.5">
      <h1 className="text-lg font-medium tracking-tight text-ink">{heading}</h1>
      {line && <p className="text-sm text-mut">{line}</p>}
    </div>
  )
  const ownerNote = <p className="text-xs text-dim">Only the owner and people they invite can sign in.</p>

  // 상태마다 열에 서는 것(D636 · D698) - 제목 하나, 그 아래 한 줄, 동작, 맨 아래 작은 글의 차례다. 첫 화면과 앱 위의 덮개가 같은 내용을 쓴다.
  // 주 동작은 하나다: Google 이 열려 있으면 `Continue with Google`, 아니면 `Continue offline`(이 PC 의 자동 로그인 - 계정 없이 이 컴퓨터에서 쓴다, D698 D10)
  let view
  if (checking) {
    view = <p role="status" className="text-sm text-mut">Connecting to Nabla…</p>
  } else if (signIn) {
    view = signIn
  } else if (acceptingInvite) {
    view = (
      <div className="flex w-full flex-col gap-4">
        {header('Join this Nabla', 'Sign in with Google to accept the invite.')}
        {googleDoor && inviteToken
          ? <GoogleSignIn inviteToken={inviteToken} message={signInError} onStart={() => setSignInError('')} onSignedIn={() => { setInviteToken(null); return refresh() }} />
          : <p role="alert" className="signin-alert">{inviteToken ? SIGN_IN_OFF : signInError || 'This invite link is invalid'}</p>}
      </div>
    )
  } else if (remote && googleDoor) {
    // 다른 기기 - 서버의 것은 로그인 전에 하나도 내지 않는다. 보이는 것은 브라우저 주소의 호스트뿐이다.
    view = (
      <div className="flex w-full flex-col gap-4">
        {header(title, again ? lead : <>Shared Nabla at <span className="signin-host">{displayName(location.host)}</span></>)}
        {refusedSession}
        <GoogleSignIn message={signInError} onStart={() => setSignInError('')} onSignedIn={refresh} />
        {errorLine}
        {ownerNote}
      </div>
    )
  } else if (remote) {
    // 한 사람 모드의 다른 기기, 또는 다른 기기의 로그인이 닫힌 사람 여럿 모드 - 이 PC 의 자동 로그인도 링크 토큰도 없다.
    view = (
      <div className="flex w-full flex-col gap-4">
        {header(SIGN_IN_OFF, 'Open Nabla on the computer it runs on.')}
        {refusedSession}
        {errorLine}
      </div>
    )
  } else {
    // 이 PC 의 화면 - Google 로그인(열려 있으면)과, 한 사람 모드면 자동 로그인 다시 하기. 둘 다 없으면 왜 없는지 말한다.
    view = (
      <div className="flex w-full flex-col gap-4">
        {header(title, lead)}
        {refusedSession}
        {(googleDoor || canContinue) && (
          <div className="flex flex-col gap-2">
            {googleDoor && <GoogleSignIn message={signInError} onStart={() => setSignInError('')} onSignedIn={refresh} />}
            {canContinue && (
              <button type="button" onClick={retry} disabled={retrying} aria-busy={retrying || undefined}
                title="Use Nabla on this computer without a Google account"
                className={`${googleDoor ? 'btn-ghost' : 'btn-primary btn-solo'} btn-lg w-full`}>
                {!googleDoor && <IconSignIn />}
                Continue offline
              </button>
            )}
            {canContinue && !googleDoor && (accountWaiting ? (
              <div className="flex flex-col gap-2" data-testid="signin-nabla-account-waiting">
                <p role="status" className="text-sm text-mut">Finish signing in to your Nabla Account in your browser.</p>
                <div className="flex gap-2">
                  {accountAttempt && (
                    <button type="button" onClick={reopenAccountSignIn} className="btn-secondary btn-sm flex-1"
                      data-testid="signin-nabla-account-reopen">{signInReopenLabel(accountAttempt)}</button>
                  )}
                  <button type="button" onClick={stopAccountFlow} className="btn-ghost btn-sm flex-1">Cancel</button>
                </div>
              </div>
            ) : (
              <button type="button" onClick={signInWithAccount} disabled={retrying} className="btn-secondary btn-lg btn-solo w-full"
                data-testid="signin-nabla-account" title="Sign in to your Nabla Account in your browser">Sign in with Nabla Account</button>
            ))}
          </div>
        )}
        {!googleDoor && signInError && <p role="alert" className="signin-alert"><PrivateInline text={signInError} /></p>}
        {!googleDoor && !canContinue && <p className="text-sm text-mut">{NO_SIGN_IN}</p>}
        {!googleDoor && reason && <p className="text-xs text-dim">{displayName(reason, '', 200)}</p>}
        {errorLine}
        {googleDoor && ownerNote}
      </div>
    )
  }

  // 앱 위의 덮개 - 같은 내용 위에 24px 마크를 더한다. 첫 화면은 SignInScreen 이 28px 마크를 세운다
  const content = (
    <div className="flex flex-col items-center gap-4 text-center">
      <NablaMark size={24} title="Nabla" className="block text-head" />
      {view}
    </div>
  )
  return (
    <AccessStatusContext.Provider value={context}>
      {/* 한 번 열린 앱은 인증 만료에도 유지한다. 입력과 스트림의 수명은 덮개와 별개다. */}
      {mounted && <div className="h-full" inert={!open} aria-hidden={!open || undefined}>{children}</div>}
      {lobby ? (SharedLobby && (
        <ErrorBoundary label="Shared workspace">
          <SharedLobby person={status.person} server={status.server} />
        </ErrorBoundary>
      )) : !open && (mounted ? (
        <Modal label="Sign in to Nabla" onClose={() => {}} closeOnBackdrop={false} portal inertBackground z="z-dialog" size="sm" padded className="text-ink">
          {content}
        </Modal>
      ) : checking ? <AppLoading /> : <SignInScreen>{view}</SignInScreen>)}
    </AccessStatusContext.Provider>
  )
}

function message(error) {
  if (error.status === 429) return 'Too many tries. Wait a minute.'
  if (error.message === 'Use the shared address') {                  // 사람 여럿 모드: 옛 tailscale serve → 5173 같은 전달 주소. 공유 HTTPS 주소로 안내한다
    const shared = typeof window !== 'undefined' && window.location.protocol === 'http:' ? `https://${window.location.hostname}/` : ''
    return shared ? `This address can't sign in. Open ${shared} instead.` : "This address can't sign in. Open this computer's shared https:// address instead."
  }
  return error.message || 'Could not connect to Nabla. Try again.'
}
