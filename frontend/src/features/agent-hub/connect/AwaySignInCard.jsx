// 본인의 다른 컴퓨터에 하는 로그인의 카드(D883). 로그인은 그 컴퓨터에서 돌고 여기에는 승인 페이지의 주소 · 일회용 코드 · 지금 단계만 온다 - 어느 컴퓨터에 하는 것인지가 늘 카드에 선다.
// 번호(`attempt`)는 사람이 누를 때 부모가 짓는다(Try again 도 새 번호다): 답을 잃어 같은 번호로 되묻든 카드가 다시 서든, 그 컴퓨터는 하던 것을 보여 줄 뿐 다시 시작하지 않는다.
// 카드가 내려가거나 되묻기를 그만두면 그 로그인도 끝낸다. 말 없이 닫힌 화면(창을 껐다 · 연결이 끊겼다)의 것은 그 컴퓨터가 스스로 거둔다.
import { useEffect, useRef, useState } from 'react'
import SignInSteps, { SIGNED_IN_COLLAPSE_MS, SM } from './SignInSteps.jsx'
import { SUBSCRIPTIONS } from './connectModel.js'
import { passing } from './otherComputer.js'
import { AWAY_PAGES, awayStage, mergePrompt, pageText, stageCopy } from '../../../lib/signInCard.js'
import { LOGIN_SETTLE_MS } from '../../../lib/useLoginPane.js'

const POLL_MS = 1000
const RETRY_MS = 3000
// 이만큼 잇달아 못 물으면 연결이 끊겼다고 말한다. 되묻기는 멈추지 않는다
const MISSES = 3
const OVER = new Set(['signed_in', 'duplicate', 'failed', 'unconfirmed', 'ended'])

/** `calls` - 그 컴퓨터의 `computerApi` · `computer` - 그 이름 · `attempt` - 이 로그인의 번호(`newAttempt`). 바뀌면 다른 로그인이라 `key` 로도 준다 ·
 *  `onOver(단계)` - 끝났다(목록을 다시 읽는다) · `onRetry()` - 사람이 Try again 을 눌렀다 · `onDone()` - 카드를 내린다 */
export default function AwaySignInCard({ calls, computer, attempt, agentId, harness, name, onOver, onRetry, onDone }) {
  const [seen, setSeen] = useState({ stage: 'starting', detail: '' })
  const [prompt, setPrompt] = useState(null)
  const [codeSent, setCodeSent] = useState(false)
  const [timedOut, setTimedOut] = useState(false)
  const [lost, setLost] = useState(false)
  const [refused, setRefused] = useState('')           // 보낸 코드를 그 컴퓨터가 받지 않은 까닭
  const over = useRef(null)
  over.current = onOver
  const pages = AWAY_PAGES[harness] || []

  useEffect(() => {
    const left = new AbortController()
    let started = null
    let misses = 0
    let open = true                                    // 그 컴퓨터에 아직 도는 로그인이 있을 수 있다
    const end = () => {
      if (!started || !open) return
      open = false
      // 시작이 아직 가는 중이면 닿은 뒤에 끝낸다 - 끝내라는 말이 먼저 닿으면 보는 사람 없는 로그인이 남는다
      started.catch(() => {}).then(() => calls.endSignIn(attempt)).catch(() => {})
    }
    const take = (next) => {
      setLost(false); setSeen(next); setPrompt((cur) => mergePrompt(cur, next, AWAY_PAGES[harness] || []))
      if (OVER.has(next.stage)) over.current(next.stage)
    }
    const ask = async (run) => {
      let again = POLL_MS
      try {
        const next = await run()
        if (left.signal.aborted) return
        misses = 0
        run = () => calls.signIn(attempt, left.signal)
        open = !OVER.has(next.stage)
        take(next)
        if (!open) return
      } catch (error) {
        if (left.signal.aborted) return
        if (!passing(error)) {
          if (error.status === 404) open = false
          take(open ? { stage: 'failed', detail: error.message } : { stage: 'ended', detail: '' })
          end()
          return
        }
        misses += 1
        if (misses >= MISSES) setLost(true)
        again = RETRY_MS
      }
      timer = setTimeout(() => ask(run), again)
    }
    // 서자마자 내려가는 카드(React 의 StrictMode)는 아무것도 시작하지 않는다
    let timer = setTimeout(() => ask(() => { started = calls.startSignIn(agentId, attempt); return started }), 0)
    return () => { left.abort(); clearTimeout(timer); end() }
  }, [attempt])  // eslint-disable-line react-hooks/exhaustive-deps

  const stage = awayStage({ stage: seen.stage, prompt, codeSent, timedOut, lost })
  useEffect(() => {
    if (stage !== 'signed-in') return undefined
    const timer = setTimeout(onDone, SIGNED_IN_COLLAPSE_MS)
    return () => clearTimeout(timer)
  }, [stage])  // eslint-disable-line react-hooks/exhaustive-deps
  // 코드를 받고도 끝나지 않는 CLI 가 있다
  useEffect(() => {
    if (!codeSent) return undefined
    const timer = setTimeout(() => setTimedOut(true), LOGIN_SETTLE_MS)
    return () => clearTimeout(timer)
  }, [codeSent])

  const sendCode = (code) => {
    setCodeSent(true); setRefused('')
    calls.sendSignInCode(attempt, code).catch((error) => { setCodeSent(false); setRefused(error.message) })
    return true
  }

  const copy = stageCopy(stage, { name, computer, code: Boolean(prompt?.code), paste: Boolean(prompt?.paste), codeSent: codeSent || Boolean(prompt?.rejected), reason: seen.detail })
  const again = stage === 'failed' || stage === 'check-sign-in' || stage === 'ended'
  return (
    <SignInSteps stage={stage} copy={copy} warning={refused} prompt={prompt} pages={pages} pageNote={prompt ? pageText(prompt.url) : ''}
      note={(prompt?.code && SUBSCRIPTIONS.find((s) => s.harness === harness)?.deviceNote) || ''}
      openFailed="Couldn't open your browser" onPaste={sendCode} onDone={onDone} testId="away-sign-in"
      actions={(
        <>
          {again && <button type="button" onClick={onRetry} className={SM} data-testid="sign-in-retry">Try again</button>}
          {stage !== 'signed-in' && (
            <button type="button" onClick={onDone} className="btn-ghost btn-sm" data-testid="sign-in-cancel">{again || stage === 'duplicate' || stage === 'new-page' ? 'Close' : 'Cancel'}</button>
          )}
        </>
      )} />
  )
}
