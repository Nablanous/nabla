// 앱을 넣고 · 로그인하고 · 빼는 공식 명령 하나 - 앱 목록(AgentAppList)에서 그 앱의 이름 자리에 한 줄로 선다. 터미널은 사람이 열 때만 보인다.
import { useLayoutEffect, useRef, useState } from 'react'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import TerminalView, { FoldedTerminal } from '../../components/TerminalView.jsx'
import { IconTerminal, IconX } from '../../components/icons.jsx'
import { IconButton } from '../../components/ui/index.js'
import { readBufferLines } from '../../lib/termFind.js'

/** `terminal` - 명령이 도는 세션(아직 열리지 않았으면 글만 선다) · `onEnd(end)` - 끝난 명령은 `{ ok, output }`, 사람이 멈췄으면 null */
export default function AppCommand({ label, terminal = null, onEnd }) {
  const [open, setOpen] = useState(false)
  const boxRef = useRef(null)
  const term = useRef(null)
  const info = useRef(null)
  const lost = useRef('')
  // 누른 단추가 이 줄로 바뀌며 사라졌다
  useLayoutEffect(() => { if (document.activeElement === document.body) boxRef.current.focus() }, [])

  const follow = (state) => {
    if (state === 'error' || state === 'disconnected') onEnd({ ok: false, output: lost.current })
    if (state !== 'exited') return
    const { exit_code: code, exit_note: note } = info.current
    const screen = term.current
    // xterm 은 받은 글을 늦게 그린다 - 다 그린 뒤에 읽는다
    screen.write('', () => onEnd({ ok: code === 0, output: readBufferLines(screen.buffer.active).map((line) => line.text).join('\n').trim() || note }))
  }

  return (
    <div ref={boxRef} tabIndex={-1} className="flex flex-col gap-2 outline-none" data-testid="agent-login-pane">
      <div className="flex items-center gap-2">
        <ActivityIndicator live label={label} className="min-w-0 flex-1" />
        {terminal && (
          <>
            <IconButton label={open ? 'Hide terminal' : 'Show terminal'} icon={IconTerminal} onClick={() => setOpen(!open)} aria-expanded={open} data-testid="sign-in-details" />
            <IconButton label="Cancel" icon={IconX} onClick={() => onEnd(null)} data-testid="sign-in-cancel" />
          </>
        )}
      </div>
      {terminal && (
        <FoldedTerminal open={open} data-testid="sign-in-terminal">
          <TerminalView className="flex-1" syncSize sessionId={terminal.id} onState={follow}
            onInfo={(next) => { info.current = next }} onError={(reason) => { lost.current = reason }} onTerm={(next) => { term.current = next }} />
        </FoldedTerminal>
      )}
    </div>
  )
}
