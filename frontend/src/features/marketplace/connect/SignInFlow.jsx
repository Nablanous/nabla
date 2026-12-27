// 로그인 흐름 - 사람이 `Connect`(카드) 또는 `Sign in`(Installed · 앱 상세)을 누른 뒤의 일을 맡는다(agent-apps-gallery PRD §3.3 · §6.2).
//
//   1. 시작 - 카드는 승인(`POST /api/apps/requests/{id}/approve`), Installed 의 줄은 `POST .../connections/{app}/sign-in`(요청 만들기와 승인이 한 동작)을 부른다. 둘 다 서버가 브라우저 세션을
//      확인한 뒤 `{ request, sign_in }` 로 답하고 `sign_in` 이 로그인을 시작할 방법이다(connectModel.signInStart):
//        · `oauth`  제공자의 창을 연다(웹은 `window.open`, 데스크톱 창은 셸이 시스템 브라우저로 - D861). 로그인은 그 창에서 끝나고 서버가 콜백을 받아 키링에 쓴다.
//        · `key`    키 창(KeyDialog)이 열리고, 붙여 넣은 키가 키 라우트의 본문으로만 간다(요청 id 를 실어 서버가 그 요청을 닫게 한다).
//        · `client` Slack · Google 처럼 사람이 만든 OAuth 앱의 client ID · secret 이 먼저다 - 같은 창 꼴로 받아 저장하고 곧바로 로그인을 다시 시작한다.
//        · `values` Custom 이 키링의 값을 잃었다 - 값을 다시 넣는 창은 이 꾸러미에 없어서 한 줄로 알린다.  · `null` 로그인할 것이 없어 이미 연결됐다.
//   2. 끝나는 것을 본다 - 콜백은 쿠키 없는 다른 창(제공자 창 · 시스템 브라우저)에서 끝나므로 이 화면은 그 사실을 직접 들을 수 없다. 대신 요청의 상태를 짧은 주기로 다시 읽고
//      (돌아왔을 때도 바로 한 번) `connected` · `failed` · `cancelled` 가 되면 카드가 바뀐다. 제공자의 창을 기다리는 시간은 OAuth `state` 의 수명(10 분)까지다.
// 로그인 주소는 메모리에만 두고(상태) 저장소 · 화면의 속성 · 주소 줄에 쓰지 않는다. 팝업이 막혀 창이 안 열렸어도 `Open sign-in page` 가 새 눌림으로 같은 주소를 연다.
//
// 이 파일은 둘을 낸다: 훅 `useSignIn`(카드가 쓴다)과 기본 내보내기 `SignInFlow`(Installed 의 줄과 앱 상세의 `Sign in` 단추 - MK4 의 `SignInButton` 이 이것을 그린다).
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { desktopAppSignIn, focusAfterSignIn } from '../../../lib/desktopBridge.js'
import { errorText } from '../../../lib/errorText.js'
import { refreshAppRequests } from '../../../lib/liveData.js'
import { connectionTitle } from '../catalogView.js'
import { refreshAgents, useAppsById } from '../useApps.js'
import KeyDialog from './KeyDialog.jsx'
import { SIGN_IN_WAIT_MS, signInStart } from './connectModel.js'
import { approveRequest, signInFor, submitClient, submitKey, useConnectRequests } from './useAppRequests.js'

const POLL_MS = 1500
const VALUES_LOST = "This app's saved values are missing. Remove it and add it again."
const NOT_OPENED = { line: "Couldn't open your browser. Try again.", detail: '' }

// 새 눌림에서만 부른다(팝업 차단기는 눌림이 없는 열기를 막는다) - `noopener` 라 제공자의 페이지가 이 창을 건드리지 못한다. 데스크톱 창에서는 셸의 출구로 시스템 브라우저에 연다:
// `window.open` 은 웹 칸이 되고, 웹 칸은 로그인이 끝나고 돌아오는 이 앱의 콜백을 거절한다(D861). 답은 열었는가다(웹의 창은 막혀도 알 수 없어 열었다고 친다).
async function openSignInPage(url) {
  const shell = desktopAppSignIn()
  if (!shell) { window.open(url, '_blank', 'noopener,noreferrer'); return true }
  try { return (await shell.openPage(url))?.ok === true } catch { return false }
}

/**
 * 한 (에이전트, 앱)의 로그인 흐름. `start()` 는 로그인을 시작하는 약속이다 - 서버가 `{ request, sign_in }` 으로 답한다(카드는 승인, Installed 는 `signInFor`).
 * `requestId` 는 카드가 이미 아는 요청 id 이고 아니면 시작 응답의 `request.id` 를 쓴다.
 *   flow   null | { kind: 'oauth', url, since, requestId } | { kind: 'key' | 'client', requestId } - 지금 이 화면이 쥔 흐름
 *   begin  시작을 부르고 흐름을 연다 -> { ok } 또는 { ok: false, error: { line, detail } }(같은 오류가 `error` 에도 선다)
 *   saveKey / saveClient  키 · client 자격을 저장한다(client 는 저장하면 로그인을 다시 시작한다)   closeDialog  키 창을 닫는다   openPage  제공자의 창을 다시 연다
 *   tired  제공자의 창을 너무 오래 기다렸다 - 다시 시작해야 한다   request  따라가는 요청의 줄(아직 못 읽었으면 null)
 * 끝나는 것은 그 요청의 상태(공용 저장소)로 안다 - `approved`(로그인 중)인 동안만 다시 읽는다.
 */
export function useSignIn({ agentId, appId, requestId = '', start, resume = null }) {
  const requests = useConnectRequests(true)
  const [flow, setFlow] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [tired, setTired] = useState(false)
  const [trackedRequestId, setTrackedRequestId] = useState(requestId)
  const startRef = useRef(start)
  startRef.current = start
  const resumeRef = useRef(resume)
  resumeRef.current = resume
  const resumeId = useRef('')
  const inflight = useRef(false)
  const alive = useRef(true)
  const started = useRef(false)          // 이 화면이 로그인을 시작했다 - 끝났을 때 Installed 가 새 모습을 보게 한 번 더 읽는다
  useEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])

  const tracked = (flow && flow.requestId) || trackedRequestId || requestId
  const request = useMemo(() => (tracked && requests.rows.find((r) => r.id === tracked)) || null, [tracked, requests.rows])
  const requestState = request ? request.state : ''
  // Installed에서 이 화면이 연 요청을 이어 간다. 아직 목록에 없더라도 같은 ID로 묻고, 끝난 요청만 새로 시작한다.
  resumeId.current = (!requestState || ['pending', 'approved', 'failed'].includes(requestState)) ? tracked : ''

  const begin = useCallback(async () => {
    if (inflight.current) return { ok: false }
    inflight.current = true
    setBusy(true); setError(null); setTired(false)
    let failure = null
    try {
      const response = await (resumeRef.current && resumeId.current ? resumeRef.current(resumeId.current) : startRef.current())
      if (!alive.current) return { ok: false }
      if (typeof response?.request?.id === 'string') setTrackedRequestId(response.request.id)
      const next = signInStart(response)
      if (!next) {
        failure = { line: "Couldn't start the sign-in — the server did not say how", detail: '' }
      } else if (next.kind === 'values') {
        failure = { line: VALUES_LOST, detail: '' }
      } else if (next.kind === 'oauth') {
        started.current = true
        setFlow({ kind: 'oauth', url: next.url, since: Date.now(), requestId: next.requestId })
        if (!await openSignInPage(next.url)) failure = NOT_OPENED
      } else if (next.kind === 'key' || next.kind === 'client') {
        started.current = true
        setFlow({ kind: next.kind, requestId: next.requestId })
      }
      // `connected`: 로그인할 것이 없어 이미 연결됐다 - 시작 응답 뒤의 다시 읽기가 카드 · 줄을 새 모습으로 바꾼다
    } catch (e) {
      failure = errorText(e, { doing: 'start the sign-in' })
    } finally {
      inflight.current = false
      if (alive.current) setBusy(false)
    }
    if (failure) {
      if (alive.current) setError(failure)
      return { ok: false, error: failure }
    }
    return { ok: true }
  }, [])

  const closeDialog = useCallback(() => setFlow((cur) => (cur && cur.kind !== 'oauth' ? null : cur)), [])
  const openPage = useCallback(async () => {
    if (!flow || flow.kind !== 'oauth') return
    setError(null)
    const opened = await openSignInPage(flow.url)
    if (!opened && alive.current) setError(NOT_OPENED)
  }, [flow])

  const saveKey = useCallback(async (value) => {
    try {
      await submitKey(agentId, appId, value, tracked)
    } catch (e) {
      return { error: errorText(e, { doing: 'save the key' }) }
    }
    if (alive.current) setFlow(null)
    return { ok: true }
  }, [agentId, appId, tracked])

  const saveClient = useCallback(async ({ clientId, clientSecret }) => {
    try {
      await submitClient(agentId, appId, clientId, clientSecret)
    } catch (e) {
      return { error: errorText(e, { doing: 'save the sign-in client' }) }
    }
    if (alive.current) setFlow(null)
    // 앱이 client 자격을 갖췄으니 같은 요청으로 로그인을 다시 시작한다 - 이제 제공자의 창이 열린다. 실패는 `error` 에 선다
    await begin()
    return { ok: true }
  }, [agentId, appId, begin])

  // 제공자의 창에서 로그인이 끝나는 것은 이 화면이 볼 수 없다(다른 출처 · 쿠키 없는 창) - 요청의 상태가 바뀌는 것을 짧은 주기로, 돌아왔을 때는 바로 다시 읽는다
  useEffect(() => {
    if (!flow || flow.kind !== 'oauth' || requestState !== 'approved') return undefined
    const poll = () => { refreshAppRequests(true) }
    const timer = setInterval(() => {
      if (Date.now() - flow.since > SIGN_IN_WAIT_MS) { clearInterval(timer); setTired(true); return }
      poll()
    }, POLL_MS)
    const wake = () => { if (document.visibilityState !== 'hidden') poll() }
    window.addEventListener('focus', wake)
    document.addEventListener('visibilitychange', wake)
    return () => {
      clearInterval(timer)
      window.removeEventListener('focus', wake)
      document.removeEventListener('visibilitychange', wake)
    }
  }, [flow, requestState])

  // 요청이 로그인 중을 벗어났다(연결됨 · 실패 · 취소 …) - 쥔 주소를 버린다. 이 화면이 시작한 로그인이 연결로 끝났으면 에이전트별 기록(Installed)도 새로 읽는다
  useEffect(() => {
    if (!requestState || requestState === 'approved' || requestState === 'pending') return
    setFlow((cur) => (cur && cur.kind === 'oauth' ? null : cur))
    setTired(false)
    if (requestState === 'connected' && started.current) { started.current = false; refreshAgents(true); focusAfterSignIn() }
  }, [requestState])

  return { flow, busy, error, tired, request, begin, closeDialog, saveKey, saveClient, openPage }
}

/**
 * Installed 의 줄과 앱 상세의 `Sign in` 단추. 처음에는 `POST .../sign-in`으로 열고, client 저장 · 키 창 닫기 · 시간 초과 뒤에는 그 요청 ID로 승인 라우트를 다시 부른다.
 * 이 화면이 열지 않은 과거 요청이나 이미 끝난 요청은 이어 가지 않는다.
 * 요청 라우트가 없는 판에서는 단추가 꺼져 있고 까닭이 툴팁에 있다. 시작의 실패는 `onFailure` 로 알린다(`ErrorState` 의 속성, 풀리면 null). `failed` - 줄이 오류를 보이는 중이다.
 */
export default function SignInFlow({ agent, conn, failed, onFailure }) {
  const requests = useConnectRequests(true)           // 이 판에 요청 라우트가 있는지 알려 준다
  const byId = useAppsById()
  const signIn = useSignIn({ agentId: agent.id, appId: conn.app, start: () => signInFor(agent.id, conn.app), resume: approveRequest })

  const routes = requests.loaded && !requests.missing
  // 제공자의 창을 기다리는 중 - 주소의 수명이 끝났으면 같은 요청의 로그인을 다시 여는 `Sign in`으로 돌아간다
  const waiting = !!signIn.flow && signIn.flow.kind === 'oauth' && !signIn.tired
  let why
  if (!routes) why = 'Sign-in is not available on this version yet'
  else if (waiting) why = 'Open the sign-in page again'

  const click = () => (waiting ? signIn.openPage() : signIn.begin())
  const title = connectionTitle(conn, byId)
  const { error, begin } = signIn
  useEffect(() => {
    onFailure(error && (error.line === VALUES_LOST ? { title: VALUES_LOST } : { title: `Couldn't sign in to ${title}`, detail: error.line, onRetry: begin }))
  }, [error])  // eslint-disable-line react-hooks/exhaustive-deps
  const dialog = signIn.flow && (signIn.flow.kind === 'key' || signIn.flow.kind === 'client') ? signIn.flow.kind : ''
  return (
    <>
      <button type="button" className="btn-secondary btn-sm" hidden={failed && !!error} disabled={!routes || signIn.busy} aria-busy={signIn.busy || undefined}
        title={why} onClick={click} data-testid={`sign-in-${agent.id}-${conn.app}`}>
        {waiting ? 'Open sign-in page' : 'Sign in'}
      </button>
      {dialog && (
        <KeyDialog kind={dialog} appName={title} agentName={agent.name} hint={byId.get(conn.app)?.needs || ''}
          onSubmit={dialog === 'client' ? signIn.saveClient : signIn.saveKey} onClose={signIn.closeDialog} />
      )}
    </>
  )
}
