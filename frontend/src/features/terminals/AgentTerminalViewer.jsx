// 에이전트 터미널 창(D491) - 연결(열쇠 · MCP)이 연 터미널에 붙어 사람이 보고 이어서 친다.
//
// 호스트(xterm · WS)는 `TerminalView` 가 맡고 여기는 껍데기다. `sessionId` 로 **붙기만** 한다(대화 보기의 터미널과 같다): 이 창을 닫아도 터미널은 산다 - 세션의 주인은 연 연결이고
// 회수도 그쪽 몫이다(D107). 사람이 끝내려면 `End terminal` 이 서버에 닫기를 보낸다. 에이전트가 먼저 닫았으면 목록에서 사라지고 창이 다음 터미널로 옮겨 가며 하나도 안 남으면 안내만 보인다.
// 에이전트가 HTTP 로 친 글(`POST /api/terminals/{sid}/input`)도 사람이 이 창에서 치는 글도 같은 PTY 로 가므로 같은 화면에 실시간으로 보인다.
import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import { IconTerminal } from '../../components/icons.jsx'
import TerminalView from '../../components/TerminalView.jsx'
import Modal, { ModalHeader } from '../../components/Modal.jsx'
import RunningArc from '../../components/RunningArc.jsx'
import StateWord from '../../components/StateWord.jsx'
import EmptyState from '../../components/EmptyState.jsx'
import { refreshAgentTerminals, terminalTurn } from './useAgentTerminals.js'
import Notice from '../../components/Notice.jsx'
import { terminalStatus } from '../../lib/terminalState.js'

export default function AgentTerminalViewer({ rows, selectedId, onSelect, onClose }) {
  const list = Array.isArray(rows) ? rows : []
  const selected = list.find((t) => t.id === selectedId) || null
  const [state, setState] = useState('starting')   // starting | live | reconnecting | exited | disconnected | error
  const [info, setInfo] = useState(null)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const [reconnectSignal, setReconnectSignal] = useState(0)

  // 고른 터미널이 목록에서 사라졌다(에이전트가 닫았다) - 다음 것으로 옮긴다
  useEffect(() => { if (!selected && list.length) onSelect(list[0].id) }, [selected, list.length])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { setState('starting'); setInfo(null); setErr('') }, [selectedId])

  const end = async () => {
    if (!selected) return
    setBusy(true); setErr('')
    try { await api.closeTerminal(selected.id); await refreshAgentTerminals() }
    catch (e) { setErr(e.message) }
    finally { setBusy(false) }
  }
  const [tone, label] = terminalStatus(state, info)
  const reconnect = () => { setErr(''); setReconnectSignal((n) => n + 1) }
  // Esc 는 터미널 안(TUI)에서는 그 TUI 의 키다 - 포커스가 xterm 밖에 있을 때만 창을 닫는다
  const escapeWhen = () => !document.activeElement?.closest?.('.xterm')

  return (
    <Modal onClose={onClose} label="Agent terminals" escapeWhen={escapeWhen} backdropClassName="bg-scrim/70" testId="agent-terminal-viewer"
      className="w-[min(1180px,95vw)] h-[min(760px,90vh)] overflow-hidden flex flex-col">
      <ModalHeader flush title="Agent terminals" onClose={onClose} closeLabel="Close window">
        {selected && (
          <button type="button" onClick={end} disabled={busy} className="btn-danger btn-sm" data-testid="agent-terminal-end"
            title="Closing this window leaves it running">End terminal</button>
        )}
      </ModalHeader>
      {list.length > 0 && (
        <div role="tablist" aria-label="Agent terminals" className="px-3 pb-1 flex items-center gap-1 overflow-x-auto">
          {list.map((t) => {
            const on = t.id === selectedId
            return (
              <button key={t.id} type="button" role="tab" aria-selected={on} data-testid="agent-terminal-tab" data-terminal-id={t.id}
                onClick={() => onSelect(t.id)}
                className={`shrink-0 h-7 px-2.5 rounded-md text-xs flex items-center gap-1.5 ${on ? 'bg-(--btn-on) text-ink' : 'text-mut hover:bg-(--btn-hover) hover:text-ink'}`}>
                {terminalTurn(t) === 'working' && <RunningArc label="Working" />}
                <span className="max-w-[16rem] truncate">{t.label || 'shell'}</span>
              </button>
            )
          })}
        </div>
      )}
      {selected && (
        <div className="px-4 py-1.5 flex items-center gap-2 text-xs">
          {!err && <StateWord tone={tone} data-testid="agent-terminal-state">{label}</StateWord>}
          <span className="chip" data-testid="agent-terminal-opened-by" title="The connection that opened this terminal">opened by {selected.opened_by}</span>
        </div>
      )}
      {err && <Notice surface="strip" tone="err" title={err}
        action={state === 'disconnected' && { label: 'Reconnect', onClick: reconnect, testId: 'agent-terminal-reconnect' }} />}
      {selected
        ? <TerminalView key={selected.id} className="flex-1" sessionId={selected.id} reconnectSignal={reconnectSignal}
            onState={setState} onInfo={setInfo} onError={setErr} />
        : <EmptyState icon={IconTerminal} title="No agent terminals" testId="agent-terminal-empty"
            action={<button type="button" className="btn-secondary btn-sm" onClick={onClose}>Close</button>} />}
      <div className="px-4 py-1.5 border-t border-line bg-panel text-xs text-dim flex gap-3">
        <span>you can type here — the connection sees what you type</span>
        <span>·</span>
        <span>closing this window leaves the terminal running</span>
      </div>
    </Modal>
  )
}
