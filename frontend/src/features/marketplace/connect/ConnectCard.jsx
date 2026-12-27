// 연결 카드 - 에이전트가 앱 연결을 청한 요청 하나(agent-apps-gallery PRD §3.3)를 사람 앞에 둔다. Chat 의 턴 아래와 Inbox 에서 같은 카드다.
//
//   · 단계마다 글과 단추가 다르다: 결정 대기(`Connect` · `Deny`) · 로그인 중 · 로그인 실패(`Try again`) · 연결됨 · 거절 · 만료 · 취소. 단계는 서버의 요청 상태에서 정한다(connectModel.stageOf).
//   · `Connect` 가 곧 승인이다. 서버가 브라우저 세션을 확인한 뒤 로그인을 시작할 방법을 돌려주면(SignInFlow) 제공자의 창 또는 키 창이 열린다. 세션이 없으면 서버가 403
//     `needs: "session"` 을 내고 api.js 가 잠금 해제(Unlock)를 연다 - 카드는 그 사실을 한 줄로 말한다. 에이전트는 이 단추를 누를 수 없다(승인 라우트가 세션만 받는다).
//   · `Deny` 는 사유를 받는다(선택). 사유는 에이전트에게 돌아간다.
//   · 에이전트가 쓴 사유 · 앱 이름 · 에이전트 이름은 모두 바깥 글이다 - 글로만 그린다(마크다운 · 링크 · HTML 없음). 사유는 길면 접힌다.
//   · 사람의 동작 뒤 단계가 바뀌면 상태 줄로 초점을 옮긴다(누른 단추가 사라지므로 - 키보드 · 화면 낭독기 사용자가 자리를 잃지 않게).
// 시험용 id: `connect-card`(data-request · data-stage) · `-title` · `-expiry` · `-access` · `-from` · `-reason` · `-connect` · `-deny` · `-deny-reason` · `-deny-confirm` · `-waiting` · `-open` · `-restart` · `-signin` · `-failed` · `-status` · `-error`.
import { useEffect, useRef, useState } from 'react'
import ErrorNote from '../../../components/inbox/ErrorNote.jsx'
import { IconCheck } from '../../../components/icons.jsx'
import { errorText } from '../../../lib/errorText.js'
import { humanizeId } from '../../../lib/format.js'
import AppLogo from '../AppLogo.jsx'
import KeyDialog from './KeyDialog.jsx'
import { useSignIn } from './SignInFlow.jsx'
import { DENY_CHARS, expiryLine, failureLine, reasonView, scopeSummary, stageOf } from './connectModel.js'
import { approveRequest, denyRequest } from './useAppRequests.js'

const OPEN_TITLE = (app, agent) => `Connect ${app} to ${agent}?`
const TITLES = {
  connected: (app, agent) => `${app} connected to ${agent}`,
  denied: (app, agent) => `You denied ${app} for ${agent}`,
  expired: (app, agent) => `Request for ${app} on ${agent} expired`,
  cancelled: (app, agent) => `Connecting ${app} to ${agent} was cancelled`,
}

export default function ConnectCard({ row, app = null, agentName, from = '', now = Date.now(), where = 'chat' }) {
  const appName = app ? app.name : humanizeId(row.app)       // 카탈로그를 아직 못 읽었거나 카탈로그에 없는 앱은 id 를 사람 말로
  const stage = stageOf(row, now)
  const signIn = useSignIn({ agentId: row.target, appId: row.app, requestId: row.id, start: () => approveRequest(row.id) })
  const [denying, setDenying] = useState(false)
  const [denyReason, setDenyReason] = useState('')
  const [moreReason, setMoreReason] = useState(false)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState(null)
  const statusRef = useRef(null)
  const denyRef = useRef(null)
  const denyButton = useRef(null)
  const wasDenying = useRef(false)
  const acted = useRef(false)
  const owesFocus = useRef(false)
  const lastStage = useRef(stage)

  // 사람의 동작 뒤에 단계가 바뀌었으면 새 상태 줄이 초점을 받는다(다른 곳에서 바뀐 것은 초점을 가져가지 않는다). 키 창이 열려 있으면 초점은 그 창의 것이다 -
  // 승인이 `approved` 로 바뀌는 순간이 창이 열리는 순간과 겹치고, 키를 저장하면 `connected` 로 바뀐 뒤에야 창이 닫힌다. 그래서 옮길 초점은 창이 닫힐 때까지 미뤄 둔다
  const dialog = signIn.flow && (signIn.flow.kind === 'key' || signIn.flow.kind === 'client') ? signIn.flow.kind : ''
  const keyOpen = dialog !== ''
  useEffect(() => {
    if (lastStage.current !== stage) {
      lastStage.current = stage
      if (acted.current) owesFocus.current = true
    }
    if (owesFocus.current && !keyOpen && statusRef.current) {
      owesFocus.current = false
      statusRef.current.focus({ preventScroll: true })
    }
  }, [stage, keyOpen])
  useEffect(() => {
    if (denying && denyRef.current) denyRef.current.focus()
    // 입력을 접었을 뿐 요청이 그대로면(취소) 단추가 돌아온 자리로 초점이 간다 - 거절이 끝나 단계가 바뀐 경우는 상태 줄이 받는다
    else if (!denying && wasDenying.current && denyButton.current) denyButton.current.focus()
    wasDenying.current = denying
  }, [denying])

  const connect = async () => { acted.current = true; setError(null); await signIn.begin() }
  const deny = async () => {
    if (sending) return
    acted.current = true
    setSending(true); setError(null)
    try {
      await denyRequest(row.id, denyReason)
      setDenying(false)
    } catch (e) {
      setError(errorText(e, { doing: 'deny the request' }))
    } finally {
      setSending(false)
    }
  }

  const open = stage === 'pending' || stage === 'signing-in' || stage === 'failed'
  const title = (open ? OPEN_TITLE : TITLES[stage] || OPEN_TITLE)(appName, agentName)
  const expiry = stage === 'pending' ? expiryLine(row.expiresAt, now) : null
  const reason = reasonView(row.reason, moreReason)
  const flowKind = signIn.flow ? signIn.flow.kind : ''
  const waitingText = flowKind === 'key' ? `Paste the key for ${appName} to finish.`
    : flowKind === 'client' ? `Paste the sign-in client for ${appName} to continue.`
      : flowKind === 'oauth' ? (signIn.tired ? `Still waiting for ${appName}. Start over to try again.` : `Finish signing in to ${appName} in the window that opened.`)
        : `Signing in to ${appName} is not finished.`

  return (
    <article className={`card p-4 text-sm space-y-3${open ? " card-raised" : ""}`} data-testid="connect-card" data-request={row.id} data-stage={stage} data-where={where}
      aria-label={`Connect ${appName} to ${agentName}`}>
      <header className="flex items-start gap-3">
        <AppLogo id={row.app} name={appName} size={28} />
        <div className="min-w-0 flex-1">
          <h3 className="font-medium text-ink break-words" data-testid="connect-card-title">{title}</h3>
          {expiry && <p className="mt-0.5 text-xs text-mut" data-testid="connect-card-expiry">{expiry}</p>}
        </div>
      </header>

      {open && (
        <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs">
          <dt className="text-mut">Access</dt>
          <dd className="text-ink break-words" data-testid="connect-card-access">{scopeSummary(row, app)}</dd>
          {from && <><dt className="text-mut">From</dt><dd className="text-ink break-words" data-testid="connect-card-from">{from}</dd></>}
        </dl>
      )}

      {open && reason.text && (
        <div>
          <p className="text-xs text-mut">Reason</p>
          <p className="mt-0.5 whitespace-pre-wrap break-words border-l-2 border-line pl-3 text-ink" data-testid="connect-card-reason">{reason.text}</p>
          {reason.long && (
            <button type="button" className="mt-1 text-xs text-mut hover:text-ink" aria-expanded={moreReason} onClick={() => setMoreReason((o) => !o)}
              data-testid="connect-card-reason-toggle">{moreReason ? 'Show less' : 'Show more'}</button>
          )}
        </div>
      )}

      {stage === 'pending' && !denying && (
        <div className="flex items-center gap-2">
          <button type="button" className="btn-primary" disabled={signIn.busy} aria-busy={signIn.busy || undefined} onClick={connect} data-testid="connect-card-connect">Connect</button>
          <button ref={denyButton} type="button" className="btn-secondary" disabled={signIn.busy} onClick={() => setDenying(true)} data-testid="connect-card-deny">Deny</button>
        </div>
      )}
      {stage === 'pending' && denying && (
        <div className="space-y-2">
          <input ref={denyRef} className="input w-full" aria-label="Reason for denying" placeholder="Reason for denying, sent to the agent (optional)" maxLength={DENY_CHARS}
            value={denyReason} disabled={sending} onChange={(e) => setDenyReason(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); deny() } }} data-testid="connect-card-deny-reason" />
          <div className="flex items-center gap-2">
            <button type="button" className="btn-secondary" disabled={sending} aria-busy={sending || undefined} onClick={deny} data-testid="connect-card-deny-confirm">Deny request</button>
            <button type="button" className="btn-ghost" disabled={sending} onClick={() => { setDenying(false); setDenyReason('') }}>Cancel</button>
          </div>
        </div>
      )}

      {stage === 'signing-in' && (
        <div className="space-y-2">
          <p ref={statusRef} tabIndex={-1} role="status" className="text-ink outline-none" data-testid="connect-card-waiting">{waitingText}</p>
          <div className="flex items-center gap-2">
            {flowKind === 'oauth' ? (
              <>
                <button type="button" className="btn-secondary" onClick={signIn.openPage} data-testid="connect-card-open">Open sign-in page</button>
                <button type="button" className="btn-ghost" disabled={signIn.busy} onClick={connect} data-testid="connect-card-restart">Start over</button>
              </>
            ) : (
              <button type="button" className="btn-primary" disabled={signIn.busy} aria-busy={signIn.busy || undefined} onClick={connect} data-testid="connect-card-signin">Sign in</button>
            )}
          </div>
        </div>
      )}

      {stage === 'failed' && (
        <div className="space-y-2">
          <p ref={statusRef} tabIndex={-1} role="status" className="text-err outline-none" data-testid="connect-card-failed">{failureLine(row.failure, appName)}</p>
          <button type="button" className="btn-primary" disabled={signIn.busy} aria-busy={signIn.busy || undefined} onClick={connect} data-testid="connect-card-retry">Try again</button>
        </div>
      )}

      {stage === 'connected' && (
        <p ref={statusRef} tabIndex={-1} role="status" className="flex items-center gap-1.5 text-ink outline-none" data-testid="connect-card-status">
          <IconCheck size={14} className="shrink-0 text-ok" />{appName} is on for {agentName}.
        </p>
      )}
      {stage === 'denied' && <p ref={statusRef} tabIndex={-1} role="status" className="text-mut outline-none" data-testid="connect-card-status">The request is closed.</p>}
      {stage === 'expired' && <p ref={statusRef} tabIndex={-1} role="status" className="text-mut outline-none" data-testid="connect-card-status">Ask {agentName} again if you still want it.</p>}
      {stage === 'cancelled' && <p ref={statusRef} tabIndex={-1} role="status" className="text-mut outline-none" data-testid="connect-card-status">This connection was removed before sign-in finished.</p>}
      {stage === 'unknown' && <p ref={statusRef} tabIndex={-1} role="status" className="text-mut outline-none" data-testid="connect-card-status">{row.label || 'Unknown'}</p>}

      <ErrorNote error={error || signIn.error} testId="connect-card-error" textTestId="connect-card-error-text" />

      {dialog && (
        <KeyDialog kind={dialog} appName={appName} agentName={agentName} hint={app ? app.needs : ''}
          onSubmit={dialog === 'client' ? signIn.saveClient : signIn.saveKey} onClose={signIn.closeDialog} />
      )}
    </article>
  )
}
