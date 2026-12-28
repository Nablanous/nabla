// 로그인 카드의 보이는 부분(D640 · D883) - 지금 단계의 제목과 한 줄, 코드와 복사, 붙여넣기 칸, 승인 페이지를 여는 단추다. 이 PC 의 카드(SignInCard)와 본인의 다른 컴퓨터에
// 하는 로그인(AwaySignInCard)이 같은 것을 그린다. 지금이 어느 단계인지와 코드를 어디로 보내는지는 부르는 쪽의 일이다.
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import ActivityIndicator from '../../../components/ActivityIndicator.jsx'
import { allowedPage, pageHost } from '../../../lib/signInCard.js'
import { desktopAgentSignIn } from '../../../lib/desktopBridge.js'

// 버튼 크기는 클래스가 정한다(ui foundation) - 카드 안의 단추는 모두 작은 판이다
export const SM = 'btn-secondary btn-sm'
// 확인된 로그인을 보인 뒤 카드가 접히기까지
export const SIGNED_IN_COLLAPSE_MS = 1500
const BUSY = new Set(['starting', 'waiting', 'checking-sign-in'])
const BAD = new Set(['failed', 'error', 'disconnected', 'new-page'])

/**
 * `copy` - `stageCopy` 의 두 줄 · `warning` - 그 아래의 한 줄 더 · `prompt` - `{url, code, paste}`(허용 목록을 지난 것) 또는 null · `pages` - 여는 순간 한 번 더 대는 목록 ·
 * `pageNote` - 여는 단추 옆의 주소 · `note` - 코드 아래의 한 줄 · `openFailed` - 브라우저를 열지 못했을 때의 글 · `onPaste(코드)` - false 면 지금은 보낼 수 없다(칸의 글을 둔다) ·
 * `actions` - 여는 단추 뒤의 단추들 · `onDone()` - 카드를 내린다(Esc)
 */
export default function SignInSteps({ stage, copy, warning = '', prompt = null, pages = [], pageNote = '', note = '', openFailed, onPaste, actions, onDone, testId, children = null }) {
  const [copied, setCopied] = useState(false)
  const [notOpened, setNotOpened] = useState(false)
  const pasteRef = useRef(null)
  const openRef = useRef(null)
  const boxRef = useRef(null)
  // Sign in 단추가 카드로 바뀌며 잃은 초점을 카드에 잇는다. Hub 의 상태 감시 렌더가
  // 제목으로 초점을 되돌리기 전에 자리를 잡아야 승인 입력칸으로 자연스럽게 옮길 수 있다.
  useLayoutEffect(() => {
    const at = document.activeElement
    if (!at || at === document.body || at === document.documentElement) boxRef.current?.focus({ preventScroll: true })
  }, [])
  // 다시 하기로 앞의 주소와 코드가 걷혔다
  useEffect(() => { if (!prompt) { setCopied(false); setNotOpened(false) } }, [prompt])
  // 승인 단계가 처음 서면 손을 코드 칸(없으면 승인 단추)에 둔다 - 사람이 칸 · 터미널에서 치는 중이면 뺏지 않는다
  useEffect(() => {
    const next = pasteRef.current || openRef.current
    if (stage !== 'approve' || !next) return
    const at = document.activeElement
    if (!at || at === document.body || (boxRef.current?.contains(at) && !at.closest('input, textarea, .xterm'))) next.focus()
  }, [stage])

  const openPage = () => {
    const url = prompt && allowedPage(prompt.url, pages)
    if (!url) return
    setNotOpened(false)
    const shell = desktopAgentSignIn()
    if (!shell) { window.open(url, '_blank', 'noopener,noreferrer'); return }
    Promise.resolve().then(() => shell.openPage(url))
      .then((answer) => { if (!answer || answer.ok !== true) setNotOpened(true) }, () => setNotOpened(true))
  }
  const copyCode = () => {
    if (!prompt?.code) return
    try { navigator.clipboard?.writeText(prompt.code)?.then?.(() => setCopied(true), () => {}) } catch { /* 코드는 화면에 그대로 있다 */ }
  }
  // 칸의 글은 React 상태에 두지 않는다(보낸 뒤 바로 비운다)
  const sendCode = () => {
    const el = pasteRef.current
    const value = el ? el.value.trim() : ''
    if (value && onPaste(value) !== false) el.value = ''
  }
  // Esc 는 터미널 안(TUI)에서는 그 TUI 의 키다 - 포커스가 xterm 밖일 때만 로그인을 끝낸다
  const onKeyDown = (e) => {
    if (e.key !== 'Escape' || e.defaultPrevented || e.target.closest?.('.xterm')) return
    e.preventDefault()
    onDone()
  }

  const approving = stage === 'approve' && Boolean(prompt)
  return (
    <div ref={boxRef} className="inline-panel outline-none" tabIndex={-1} data-testid={testId} data-stage={stage} onKeyDown={onKeyDown}>
      <div className="flex items-start gap-2 min-w-0">
        {BUSY.has(stage) && <ActivityIndicator className="text-dim mt-0.5" live label="" />}
        <div className="min-w-0">
          <div className={`text-sm font-medium ${BAD.has(stage) ? 'text-err' : 'text-ink'}`} data-testid="sign-in-step" role="status">{copy.title}</div>
          {copy.detail && <div className="text-xs text-dim mt-0.5" data-testid="sign-in-detail">{copy.detail}</div>}
          {warning && (
            <div className="text-xs text-dim mt-0.5">{warning}</div>
          )}
        </div>
      </div>
      {approving && prompt.code && (
        <div className="flex items-center gap-2" data-testid="sign-in-code">
          <span className="font-mono text-base text-ink tracking-wider select-all" data-testid="sign-in-code-value">{prompt.code}</span>
          <button type="button" onClick={copyCode} className={SM} data-testid="sign-in-copy">{copied ? 'Copied' : 'Copy code'}</button>
        </div>
      )}
      {approving && note && <div className="text-xs text-mut" data-testid="sign-in-note">{note}</div>}
      {approving && prompt.paste && (
        <div className="flex items-center gap-2" data-testid="sign-in-paste">
          <input ref={pasteRef} className="input text-sm font-mono flex-1 min-w-0" aria-label="Code from the sign-in page"
            placeholder="Paste the code" autoComplete="off" spellCheck={false}
            onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); sendCode() } }} />
          <button type="button" onClick={sendCode} className={SM} data-testid="sign-in-paste-send">Submit</button>
        </div>
      )}
      <div className="flex items-center gap-2 flex-wrap">
        {approving && (
          <button type="button" ref={openRef} onClick={openPage} className={prompt.code ? SM : 'btn-primary btn-sm'} data-testid="sign-in-open"
            title={`Opens ${pageHost(prompt.url)} in your browser`}>Open browser</button>
        )}
        {approving && pageNote && <span className="min-w-0 truncate text-xs text-dim select-all" data-testid="sign-in-page">{pageNote}</span>}
        {actions}
      </div>
      {approving && notOpened && (
        <div role="alert" className="text-xs text-err" data-testid="sign-in-open-failed">{openFailed}</div>
      )}
      {children}
    </div>
  )
}
