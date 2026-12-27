// 줄 안의 로그인 카드(D640 · D699 1 - 명세 3.4) - 공식 로그인 명령의 승인 페이지 · 코드 · 지금 단계를 줄 안의 `.inline-panel` 로 보인다. Providers 의 구독 줄 ·
// 에이전트 상세의 로그인 띠 · Add another account 창이 같은 카드를 쓴다.
// 터미널은 늘 마운트해 두고(세션 · 스트림 · 붙여넣기가 그것을 쓴다) 접힌 동안은 화면 밖에 제 크기로 둔다 - 숨긴 채 연 xterm 은 글자 크기를 0 으로 재고 다시 맞추지
// 못한다. 접힌 동안은 inert 라 손이 닿지 않는다. `Show terminal output` 을 누르면 카드 안에 220px 로 펴진다(창으로는 열지 않는다). 어느 단계도 처음부터 펴지 않고
// (`detailsOpenByDefault`), 터미널에서 답해야 하는 단계(메뉴 · 승인 주소를 모르는 CLI)는 그 단추가 카드의 주 동작이 된다.
// 이번 시도의 서버 fresh 조회가 로그인을 확인하면 1.5초 `Signed in` 을
// 보이고 `onDone` 으로 접힌다(부모가 카드를 내리면 TerminalView 가 남은 로그인 프로세스를 거둔다). Cancel · 카드 밖 Esc 도 같은 길이다.
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { api } from '../../../api.js'
import TerminalView, { FoldedTerminal } from '../../../components/TerminalView.jsx'
import TerminalFind from '../../../components/TerminalFind.jsx'
import ActivityIndicator from '../../../components/ActivityIndicator.jsx'
import { allowedPage, cardStage, detailsOpenByDefault, duplicateSignInNotice, mergePrompt, needsTerminal, pageHost, signInKind, stageCopy } from '../../../lib/signInCard.js'
import { statusRequestMark } from '../../../lib/useAgentStatus.js'
import { useSignInConfirmation } from '../../../lib/useLoginPane.js'
import { desktopAgentSignIn } from '../../../lib/desktopBridge.js'

// 확인된 로그인을 보인 뒤 카드가 접히기까지
const SIGNED_IN_COLLAPSE_MS = 1500
// 붙여 넣은 코드를 보낸 뒤 Enter 를 보내기까지 - 붙여넣기와 Enter 가 한 덩어리로 가지 않게
const PASTE_ENTER_MS = 120
// 버튼 크기는 클래스가 정한다(ui foundation) - 카드 안의 단추는 모두 작은 판이다
const SM = 'btn-secondary btn-sm'

/**
 * `agentId` - 로그인할 등록(서버가 고정 표의 공식 명령을 띄운다) · `name` - 카드 글의 이름 · `status` - 그 등록의 상태 한 줄(로그인 확인의 근거) ·
 * `onStarted(info)` - 세션이 만들어졌다(부모가 그 등록을 3초마다 fresh 로 읽기 시작한다) · `onExited(info)` - 프로세스가 끝났다 ·
 * `onSignedIn()` - 로그인이 확인됐다(토스트) · `onDone()` - 카드를 내린다(확인된 뒤 · Cancel · Esc)
 */
export default function SignInCard({ agentId, name = '', status = undefined, onStarted = null, onExited = null, onSignedIn = null, onDuplicate = null, onDone,
  testId = 'sign-in-card' }) {
  const [info, setInfo] = useState(null)
  const [err, setErr] = useState('')
  const [state, setState] = useState('starting')
  const [reconnectSignal, setReconnectSignal] = useState(0)
  const [term, setTerm] = useState(null)
  const [findOpen, setFindOpen] = useState(false)
  const [authPrompt, setAuthPrompt] = useState(null)
  const [attempt, setAttempt] = useState(0)
  const [open, setOpen] = useState(null)          // 사람이 고른 펼침 - null 이면 단계가 정한다(늘 접힘)
  const [copied, setCopied] = useState(false)
  const [openFailed, setOpenFailed] = useState(false)
  const [codeSent, setCodeSent] = useState(false)
  const pasteRef = useRef(null)
  const openRef = useRef(null)
  const boxRef = useRef(null)
  // Sign in 단추가 카드로 바뀌며 잃은 초점을 카드에 잇는다. Hub 의 상태 감시 렌더가
  // 제목으로 초점을 되돌리기 전에 자리를 잡아야 승인 입력칸으로 자연스럽게 옮길 수 있다.
  useLayoutEffect(() => {
    const at = document.activeElement
    if (!at || at === document.body || at === document.documentElement) boxRef.current?.focus({ preventScroll: true })
  }, [])
  const pagesRef = useRef([])
  const [signIn, setSignIn] = useState(null)
  const markRef = useRef(null)
  const startedRef = useRef(false)
  const takeInfo = (next) => {
    if (next && next.id && markRef.current == null) markRef.current = statusRequestMark()
    // 세션을 받은 순간 부모에 넘긴다. 렌더 효과를 기다리면 그사이 카드를 닫았을 때 영수증 감시가 시작되지 않을 수 있다.
    if (next?.id && !startedRef.current) {
      startedRef.current = true
      onStarted?.(next)
    }
    if (next && next.sign_in) {
      pagesRef.current = Array.isArray(next.sign_in.pages) ? next.sign_in.pages : []
      setSignIn((cur) => cur || next.sign_in)
    }
    setInfo(next)
  }
  const exitCode = info?.exit_code ?? null
  const { signedIn, duplicate, duplicateOutcome, timedOut } = useSignInConfirmation({ status, mark: markRef.current, attempt,
    tracking: Boolean(info?.id), exited: state === 'exited' && exitCode === 0, codeSent })
  const exitedRef = useRef(false)
  const dupRef = useRef(false)
  useEffect(() => {
    if (state !== 'exited' || exitedRef.current) return
    exitedRef.current = true
    // 로그인은 끝난 세션을 서버에 남기지 않는다 - 끝 표지를 받았으니 서버의 화면 조각을 바로 비운다(D474)
    if (info?.id) api.closeTerminal(info.id).catch(() => {})
    onExited?.(info)
  }, [state])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!duplicate || dupRef.current) return
    dupRef.current = true
    if (info?.id) api.closeTerminal(info.id).catch(() => {})
    onDuplicate?.(duplicateOutcome)
  }, [duplicate])  // eslint-disable-line react-hooks/exhaustive-deps

  const kind = signInKind({ sign_in: signIn })
  const stage = cardStage({ state, kind, prompt: authPrompt, exitCode, signedIn, duplicate, timedOut, codeSent })
  const showTerminal = open ?? detailsOpenByDefault(stage)
  const doneRef = useRef(false)
  useEffect(() => {
    if (!signedIn) return undefined
    if (!doneRef.current) { doneRef.current = true; onSignedIn?.() }
    const timer = setTimeout(() => onDone(), SIGNED_IN_COLLAPSE_MS)
    return () => clearTimeout(timer)
  }, [signedIn])  // eslint-disable-line react-hooks/exhaustive-deps
  // 승인 단계가 처음 서면 손을 코드 칸(없으면 승인 단추)에 둔다 - 사람이 칸 · 터미널에서 치는 중이면 뺏지 않는다
  useEffect(() => {
    const next = pasteRef.current || openRef.current
    if (stage !== 'approve' || !next) return
    const at = document.activeElement
    if (!at || at === document.body || (boxRef.current?.contains(at) && !at.closest('input, textarea, .xterm'))) next.focus()
  }, [stage])

  const reconnect = () => { setErr(''); setReconnectSignal((n) => n + 1) }
  const retry = () => {
    setAuthPrompt(null); setErr(''); setInfo(null); setCopied(false); setOpen(null); setSignIn(null); setOpenFailed(false)
    setCodeSent(false)
    pagesRef.current = []
    markRef.current = null
    startedRef.current = false; exitedRef.current = false; doneRef.current = false; dupRef.current = false
    setState('starting'); setAttempt((n) => n + 1)
  }
  const openPage = () => {
    const url = authPrompt && allowedPage(authPrompt.url, pagesRef.current)
    if (!url) return
    setOpenFailed(false)
    const shell = desktopAgentSignIn()
    if (!shell) { window.open(url, '_blank', 'noopener,noreferrer'); return }
    Promise.resolve().then(() => shell.openPage(url))
      .then((answer) => { if (!answer || answer.ok !== true) setOpenFailed(true) }, () => setOpenFailed(true))
  }
  const copyCode = () => {
    if (!authPrompt?.code) return
    try { navigator.clipboard?.writeText(authPrompt.code)?.then?.(() => setCopied(true), () => {}) } catch { /* 코드는 화면에 그대로 있다 */ }
  }
  // 칸의 글은 React 상태에 두지 않는다(보낸 뒤 바로 비운다) - 터미널의 붙여넣기 규칙으로 보내고 Enter 를 따로 친다
  const sendCode = () => {
    const el = pasteRef.current
    const value = el ? el.value.trim() : ''
    if (!value || !term || state !== 'live') return
    el.value = ''
    term.paste(value)
    setCodeSent(true)
    setTimeout(() => { try { term.input('\r', false) } catch { /* 카드가 내려갔다 */ } }, PASTE_ENTER_MS)
  }
  // Esc 는 터미널 안(TUI)에서는 그 TUI 의 키다 - 포커스가 xterm 밖일 때만 로그인을 끝낸다
  const onKeyDown = (e) => {
    if (e.key !== 'Escape' || e.defaultPrevented || e.target.closest?.('.xterm')) return
    e.preventDefault()
    onDone()
  }

  const copy = stageCopy(stage, { name: name || info?.label || agentId, host: pageHost(authPrompt?.url),
    code: Boolean(authPrompt?.code), paste: Boolean(authPrompt?.paste),
    codeSent: codeSent || Boolean(authPrompt?.rejected), reason: err })
  const duplicateWarning = duplicate ? duplicateSignInNotice(duplicateOutcome).detail : ''
  const failed = stage === 'failed' || stage === 'error' || stage === 'disconnected'
  const answer = needsTerminal(stage)
  const toggle = (
    <button type="button" onClick={() => setOpen(!showTerminal)} aria-expanded={showTerminal} data-testid="sign-in-details"
      className={answer && !showTerminal ? SM : 'self-start text-xs text-mut hover:text-ink'}>
      {showTerminal ? 'Hide terminal output' : 'Show terminal output'}
    </button>
  )
  const cancel = !signedIn && (
    <button type="button" onClick={onDone} className="btn-ghost btn-sm" data-testid="sign-in-cancel">
      {state === 'exited' || stage === 'error' || stage === 'duplicate' ? 'Close' : 'Cancel'}
    </button>
  )
  return (
    <div ref={boxRef} className="inline-panel outline-none" tabIndex={-1} data-testid={testId} data-stage={stage} onKeyDown={onKeyDown}>
      <div className="flex items-start gap-2 min-w-0">
        {(stage === 'starting' || stage === 'waiting' || stage === 'checking-sign-in') && <ActivityIndicator className="text-dim mt-0.5" live label="" />}
        <div className="min-w-0">
          <div className={`text-sm font-medium ${failed ? 'text-err' : 'text-ink'}`} data-testid="sign-in-step" role="status">{copy.title}</div>
          {copy.detail && <div className="text-xs text-dim mt-0.5" data-testid="sign-in-detail">{copy.detail}</div>}
          {duplicateWarning && (
            <div className="text-xs text-dim mt-0.5">{duplicateWarning}</div>
          )}
        </div>
      </div>
      {stage === 'approve' && authPrompt.code && (
        <div className="flex items-center gap-2" data-testid="sign-in-code">
          <span className="font-mono text-base text-ink tracking-wider select-all" data-testid="sign-in-code-value">{authPrompt.code}</span>
          <button type="button" onClick={copyCode} className={SM} data-testid="sign-in-copy">{copied ? 'Copied' : 'Copy code'}</button>
        </div>
      )}
      {stage === 'approve' && authPrompt.paste && (
        <div className="flex items-center gap-2" data-testid="sign-in-paste">
          <input ref={pasteRef} className="input text-sm font-mono flex-1 min-w-0" aria-label="Code from the sign-in page"
            placeholder="Paste the code" autoComplete="off" spellCheck={false}
            onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); sendCode() } }} />
          <button type="button" onClick={sendCode} className={SM} data-testid="sign-in-paste-send">Submit</button>
        </div>
      )}
      <div className="flex items-center gap-2 flex-wrap">
        {stage === 'approve' && (
          <button type="button" ref={openRef} onClick={openPage} className={authPrompt.code ? SM : 'btn-primary btn-sm'} data-testid="sign-in-open"
            title={`Opens ${pageHost(authPrompt.url)} in your browser`}>Open browser</button>
        )}
        {answer && toggle}
        {(stage === 'failed' || stage === 'error' || stage === 'check-sign-in') && (
          <button type="button" onClick={retry} className={SM} data-testid="sign-in-retry">Try again</button>
        )}
        {stage === 'disconnected' && (
          <button type="button" onClick={reconnect} className={SM} data-testid="terminal-reconnect">Reconnect</button>
        )}
        {cancel}
      </div>
      {stage === 'approve' && openFailed && (
        <div role="alert" className="text-xs text-err" data-testid="sign-in-open-failed">Couldn&apos;t open your browser - the address is in the terminal output.</div>
      )}
      {!answer && toggle}
      {findOpen && term && showTerminal && <TerminalFind term={term} onClose={() => setFindOpen(false)} />}
      <FoldedTerminal open={showTerminal} data-testid="sign-in-terminal">
        <TerminalView key={`attempt:${attempt}`} className="flex-1" reconnectSignal={reconnectSignal} onTerm={setTerm}
          onFindKey={() => setFindOpen(true)} open={{ loginAgentId: agentId, label: name || null, attempt }}
          onState={setState} onInfo={takeInfo} onError={setErr}
          onAuthPrompt={(ev) => { const pages = pagesRef.current; setAuthPrompt((cur) => mergePrompt(cur, ev, pages)) }} />
      </FoldedTerminal>
    </div>
  )
}
