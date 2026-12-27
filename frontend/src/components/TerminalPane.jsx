// 터미널 창 — 에이전트가 도는 유사 터미널을 모달로 보여 주고, 타이핑을 그대로 넘긴다 (D107).
//
// 이 창이 있는 이유는 둘이다. **도는 중에 보는 것**과 **사람이 끼어드는 것.**
// 호스트(xterm·WS·회수)는 TerminalView 가 맡고, 여기는 껍데기다 — 제목·상태점·닫기.
// 노드 패널(M3B)은 같은 TerminalView 를 껍데기 없이 끼우고, 로그인과 설치는 줄 안의 카드(features/agent-hub/connect 의 SignInCard · InstallCard)가 끼운다.
import { useState } from 'react'
import TerminalView from './TerminalView.jsx'
import TerminalFind from './TerminalFind.jsx'
import { IconX } from './icons.jsx'
import Modal from './Modal.jsx'
import IconButton from './IconButton.jsx'
import { findInTerminalLabel } from '../lib/terminalKeys.js'
import Notice from './Notice.jsx'
import { folderName } from './FolderPicker.jsx'
import { terminalStatus } from '../lib/terminalState.js'

export default function TerminalPane({ harnessId, agentId = null, title = '', portal = false, onClose }) {
  const [info, setInfo] = useState(null)
  const [err, setErr] = useState('')
  const [state, setState] = useState('starting')   // starting | live | reconnecting | exited | disconnected | error
  const [reconnectSignal, setReconnectSignal] = useState(0)
  const [term, setTerm] = useState(null)         // xterm — 안 찾기 막대가 버퍼를 읽는다(ux12-traycer-extras)
  const [findOpen, setFindOpen] = useState(false)

  // Esc 는 터미널 안(TUI)에서는 그 TUI 의 키다 — 포커스가 xterm 밖에 있을 때만 창을 닫는다(Modal 의 escapeWhen)
  const escapeWhen = () => !document.activeElement?.closest?.('.xterm')

  // 바깥 클릭으로 닫는 것은 세션이 끝난 뒤에만이다(D118 감사 F-12) — 닫으면 이 창이 연 프로세스를 회수한다.
  // 끊겼거나 다시 붙는 중(disconnected·reconnecting)도 살아 있는 것으로 친다 — 프로세스는 아직 돌 수 있다(V2-F-3).
  // 살아 있는 동안은 닫기 버튼과 Esc(포커스가 터미널 밖일 때)로만 닫는다.
  const alive = state !== 'exited' && state !== 'error'
  const reconnect = () => { setErr(''); setReconnectSignal((n) => n + 1) }
  const heading = title || info?.label || harnessId || agentId
  return (
    <Modal onClose={onClose} label={`Terminal — ${heading}`}
      closeOnBackdrop={!alive} escapeWhen={escapeWhen} backdropClassName="bg-scrim/70" portal={portal} inertBackground={portal}
      className="w-[min(1180px,95vw)] h-[min(760px,90vh)] overflow-hidden flex flex-col">
      <div className="px-4 py-2.5 bg-panel flex items-center gap-2.5">
        <h2 className="font-medium text-ink text-base">{heading}</h2>
        {!err && <span className="text-xs text-dim truncate">{state !== 'live' ? terminalStatus(state, info)[1] : folderName(info?.cwd)}</span>}
        <div className="flex-1" />
        {term && (
          <button type="button" onClick={() => setFindOpen(true)} data-testid="terminal-find-button" title={findInTerminalLabel()}
            className="btn-secondary btn-sm">Find</button>
        )}
        <IconButton label="Close and reap" icon={IconX} size={16} onClick={onClose} />
      </div>
      {err && <Notice surface="strip" tone="err" title={err}
        action={state === 'disconnected' && { label: 'Reconnect', onClick: reconnect, testId: 'terminal-reconnect' }} />}
      {findOpen && term && <TerminalFind term={term} onClose={() => setFindOpen(false)} />}
      <TerminalView className="flex-1" reconnectSignal={reconnectSignal} onTerm={setTerm} onFindKey={() => setFindOpen(true)}
        open={{ harnessId, agentId, label: title || null }} onState={setState} onInfo={setInfo} onError={setErr} />
      <div className="px-4 py-1.5 border-t border-line bg-panel text-xs text-dim flex gap-3">
        <span>you can type here</span>
        <span>·</span>
        <span>closing this window stops the agent</span>
      </div>
    </Modal>
  )
}
