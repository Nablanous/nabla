// Chat 옆 pane 의 터미널 칸 몸통(앱 칸 종류 `terminal` 의 `Body` — terminalPane.js 가 붙인다) — 이미 있는 세션에 붙어 보고 이어서 친다(TerminalView `sessionId`, Orca 의
// 터미널 pane 처럼). 호스트(xterm · WS)는 TerminalView 가 맡고 여기는 머리 줄(상태 · 에이전트 · 폴더 · 승인 방식 · Find · Stop)과 닫기 확인이다. 칸을 닫으면 세션이
// 멈추므로 살아 있으면 칸 안에서 한 번 묻는다(terminalTabs.js). 칸이 배치에 있는 동안 늘 마운트돼 있다(BrowserChat 의 앱 칸 층).
// 시험용 id: `terminal-tab`(data-session · data-state) · `-title` · `-state` · `-bypass` · `-stop` · `-confirm` · `-confirm-stop` · `-confirm-keep` ·
// `-close-error` · `-reconnect`.
import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import AgentAvatar, { HarnessMark } from '../../components/AgentAvatar.jsx'
import ErrorNote from '../../components/inbox/ErrorNote.jsx'
import TerminalFind from '../../components/TerminalFind.jsx'
import TerminalView from '../../components/TerminalView.jsx'
import { closeTerminalTab, keepTerminalTab, useTerminalTab } from './terminalTabs.js'
import Notice from '../../components/Notice.jsx'
import { folderName } from '../../components/FolderPicker.jsx'
import { findInTerminalLabel } from '../../lib/terminalKeys.js'
import { terminalStatus } from '../../lib/terminalState.js'

export default function TerminalTab({ tabId }) {
  const tab = useTerminalTab(tabId)
  const [state, setState] = useState('starting')   // starting | live | reconnecting | exited | disconnected | error
  const [info, setInfo] = useState(null)
  const [err, setErr] = useState('')
  const [term, setTerm] = useState(null)
  const [findOpen, setFindOpen] = useState(false)
  const [reconnectSignal, setReconnectSignal] = useState(0)
  const [attach, setAttach] = useState(0)            // 뷰를 새로 붙이는 번호(TerminalView 의 key) — 세션 정보부터 다시 읽는다
  const [stopping, setStopping] = useState(false)
  // 서버가 끝났다고 알린 세션(`exited`)만 끝난 것이다 — `error`(정보 읽기 · WS 실패) · `disconnected` 는 화면이 붙지 못했을 뿐 에이전트는 돌 수 있다
  const ended = state === 'exited'
  // 끝난 세션의 닫기는 묻지 않고 멈추기도 청하지 않는다. 그 밖에는 닫기가 늘 세션을 먼저 닫는다(closeTerminalTab)
  const closing = Boolean(tab?.closing)
  useEffect(() => { if (closing && ended) closeTerminalTab(tabId, { stop: false }) }, [closing, ended, tabId])

  if (!tab) return null
  const stop = async () => {
    setStopping(true); setErr('')
    try { await api.closeTerminal(tab.sessionId) } catch (e) { if (e.status !== 404) setErr(e.message) } finally { setStopping(false) }
  }
  // `disconnected` 는 붙은 세션이 있어 같은 세션에 다시 붙는다(reconnectSignal). `error` 는 첫 세션 정보 읽기나 WS 가 실패해 붙은 세션이 없다 —
  // 신호로는 할 일이 없으니 뷰를 새로 붙여 같은 세션 id 의 정보부터 다시 읽는다(남이 연 세션이라 뷰를 내려도 세션은 닫히지 않는다)
  const reconnect = () => {
    setErr('')
    if (state === 'error') { setReconnectSignal(0); setState('starting'); setAttach((n) => n + 1) }
    else setReconnectSignal((n) => n + 1)
  }
  const label = terminalStatus(state, info)[1]
  const lost = state === 'disconnected' || state === 'error'
  const problem = err || (lost && label)
  return (
    <div className="flex flex-col flex-1 min-h-0 min-w-0 bg-bg" data-testid="terminal-tab" data-session={tab.sessionId} data-state={state}>
      <div className="px-3 py-2 bg-panel flex items-center gap-2 min-w-0">
        <AgentAvatar agent={tab.agent} agentRef={tab.agentId} size={20} />
        <span className="shrink-0 text-sm font-medium text-ink truncate max-w-56" data-testid="terminal-tab-title">{tab.title}</span>
        <HarnessMark agent={tab.agent} agentRef={tab.agentId} />
        {!problem && (
          <span className="min-w-0 text-xs text-dim truncate" data-testid="terminal-tab-state">
            {state === 'live' ? folderName(info?.cwd || tab.cwd) : label}
          </span>
        )}
        <div className="flex-1" />
        {term && (
          <button type="button" className="btn-secondary btn-sm" onClick={() => setFindOpen(true)} title={findInTerminalLabel()}>Find</button>
        )}
        {/* 승인 우회로 돌고 있으면 그 사실이 보여야 한다 — 이 에이전트는 물어보지 않고 고친다 */}
        {tab.permissionMode === 'bypass' && (
          <span className="chip chip-warn" data-testid="terminal-tab-bypass"
            title="Running with this agent's approval-bypass setting — it edits files without asking">No approvals</span>
        )}
        {!ended && (
          <button type="button" className="btn-secondary btn-sm" disabled={stopping} aria-busy={stopping || undefined} onClick={stop}
            data-testid="terminal-tab-stop" title="Stop the agent. The tab stays so you can read what it did">Stop</button>
        )}
      </div>
      {tab.closing && !ended && (
        <div role="group" aria-label="Close this terminal tab" data-testid="terminal-tab-confirm"
          className="px-3 py-2 bg-panel2 flex items-center gap-2 flex-wrap text-sm">
          <span className="text-ink">Stop {tab.title} and close this tab?</span>
          <button type="button" className="btn-danger btn-sm" disabled={tab.stopping} aria-busy={tab.stopping || undefined}
            onClick={() => closeTerminalTab(tab.id)} data-testid="terminal-tab-confirm-stop">{tab.closeError ? 'Try again' : 'Stop and close'}</button>
          <button type="button" className="btn-ghost btn-sm" disabled={tab.stopping} onClick={() => keepTerminalTab(tab.id)}
            data-testid="terminal-tab-confirm-keep">Keep it running</button>
          {/* 서버가 멈췄다고 답하지 않았다 — 에이전트가 아직 돌 수 있으니 칸은 남고 다시 누를 수 있다 */}
          <ErrorNote error={tab.closeError} className="basis-full" testId="terminal-tab-close-error" />
        </div>
      )}
      {problem && <Notice surface="strip" tone="err" title={problem}
        action={lost && { label: 'Reconnect', onClick: reconnect, testId: 'terminal-tab-reconnect' }} />}
      {findOpen && term && <TerminalFind term={term} onClose={() => setFindOpen(false)} />}
      <TerminalView key={attach} className="flex-1" sessionId={tab.sessionId} syncSize reconnectSignal={reconnectSignal} onTerm={setTerm}
        onFindKey={() => setFindOpen(true)} onState={setState} onInfo={setInfo} onError={setErr} />
      <div className="px-3 py-1 border-t border-line bg-panel text-xs text-dim flex gap-3">
        <span>you can type here</span>
        <span>·</span>
        <span>closing this tab stops the agent</span>
      </div>
    </div>
  )
}
