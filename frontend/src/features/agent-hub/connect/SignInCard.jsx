// 줄 안의 로그인 카드(D640 · D699 1 - 명세 3.4) - 공식 로그인 명령의 승인 페이지 · 코드 · 지금 단계를 줄 안의 `.inline-panel` 로 보인다. Providers 의 구독 줄 ·
// 에이전트 상세의 로그인 띠가 같은 카드를 쓴다.
// 터미널은 늘 마운트해 두고(세션 · 스트림 · 붙여넣기가 그것을 쓴다) 접힌 동안은 화면 밖에 제 크기로 둔다 - 숨긴 채 연 xterm 은 글자 크기를 0 으로 재고 다시 맞추지
// 못한다. 접힌 동안은 inert 라 손이 닿지 않는다. `Show terminal output` 을 누르면 카드 안에 220px 로 펴진다(창으로는 열지 않는다). 어느 단계도 처음부터 펴지 않고
// (`detailsOpenByDefault`), 터미널에서 답해야 하는 단계(메뉴 · 승인 주소를 모르는 CLI)는 그 단추가 카드의 주 동작이 된다.
// 이번 시도의 서버 fresh 조회가 로그인을 확인하면 1.5초 `Signed in` 을
// 보이고 `onDone` 으로 접힌다(부모가 카드를 내리면 TerminalView 가 남은 로그인 프로세스를 거둔다). Cancel · 카드 밖 Esc 도 같은 길이다. 보이는 부분은 SignInSteps 다.
import { useEffect, useRef, useState } from 'react'
import { api } from '../../../api.js'
import TerminalView, { FoldedTerminal } from '../../../components/TerminalView.jsx'
import TerminalFind from '../../../components/TerminalFind.jsx'
import SignInSteps, { SIGNED_IN_COLLAPSE_MS, SM } from './SignInSteps.jsx'
import { cardStage, detailsOpenByDefault, duplicateSignInNotice, mergePrompt, needsTerminal, pageHost, signInKind, stageCopy } from '../../../lib/signInCard.js'
import { statusRequestMark } from '../../../lib/useAgentStatus.js'
import { useSignInConfirmation } from '../../../lib/useLoginPane.js'

// 붙여 넣은 코드를 보낸 뒤 Enter 를 보내기까지 - 붙여넣기와 Enter 가 한 덩어리로 가지 않게
const PASTE_ENTER_MS = 120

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
  const [codeSent, setCodeSent] = useState(false)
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

  const reconnect = () => { setErr(''); setReconnectSignal((n) => n + 1) }
  const retry = () => {
    setAuthPrompt(null); setErr(''); setInfo(null); setOpen(null); setSignIn(null); setCodeSent(false)
    pagesRef.current = []
    markRef.current = null
    startedRef.current = false; exitedRef.current = false; doneRef.current = false; dupRef.current = false
    setState('starting'); setAttempt((n) => n + 1)
  }
  // 받은 코드는 터미널의 붙여넣기 규칙으로 보내고 Enter 를 따로 친다
  const sendCode = (value) => {
    if (!term || state !== 'live') return false
    term.paste(value)
    setCodeSent(true)
    setTimeout(() => { try { term.input('\r', false) } catch { /* 카드가 내려갔다 */ } }, PASTE_ENTER_MS)
    return true
  }

  const copy = stageCopy(stage, { name: name || info?.label || agentId, host: pageHost(authPrompt?.url),
    code: Boolean(authPrompt?.code), paste: Boolean(authPrompt?.paste),
    codeSent: codeSent || Boolean(authPrompt?.rejected), reason: err })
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
    <SignInSteps stage={stage} copy={copy} warning={duplicate ? duplicateSignInNotice(duplicateOutcome).detail : ''} prompt={authPrompt} pages={signIn?.pages}
      openFailed="Couldn't open your browser - the address is in the terminal output." onPaste={sendCode} onDone={onDone} testId={testId}
      actions={(
        <>
          {answer && toggle}
          {(stage === 'failed' || stage === 'error' || stage === 'check-sign-in') && (
            <button type="button" onClick={retry} className={SM} data-testid="sign-in-retry">Try again</button>
          )}
          {stage === 'disconnected' && (
            <button type="button" onClick={reconnect} className={SM} data-testid="terminal-reconnect">Reconnect</button>
          )}
          {cancel}
        </>
      )}>
      {!answer && toggle}
      {findOpen && term && showTerminal && <TerminalFind term={term} onClose={() => setFindOpen(false)} />}
      <FoldedTerminal open={showTerminal} data-testid="sign-in-terminal">
        <TerminalView key={`attempt:${attempt}`} className="flex-1" reconnectSignal={reconnectSignal} onTerm={setTerm}
          onFindKey={() => setFindOpen(true)} open={{ loginAgentId: agentId, label: name || null, attempt }}
          onState={setState} onInfo={takeInfo} onError={setErr}
          onAuthPrompt={(ev) => { const pages = pagesRef.current; setAuthPrompt((cur) => mergePrompt(cur, ev, pages)) }} />
      </FoldedTerminal>
    </SignInSteps>
  )
}
