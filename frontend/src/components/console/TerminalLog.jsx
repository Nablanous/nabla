// 끝난 PTY 노드의 터미널 기록(WL1) — 세션이 닫힐 때 run 폴더에 남은 화면 바이트를 읽기 전용 xterm 에 다시 그린다.
//
// TUI 는 절대 커서 위치로 칠하므로(TerminalView 머리) 기록을 그 세션의 cols × rows 그대로 재생한다 — 칸에 맞춰 줄이면 칠한 자리가 어긋난다.
// 그래서 크기 맞춤(fit)을 하지 않고, 칸보다 넓으면 가로로 민다. 키 입력을 받을 세션이 없으므로 쓰기만 한다.
import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../api.js'
import { errorText } from '../../lib/errorText.js'
import { matchNodeTerminalSession } from '../../lib/terminalMatch.js'
import { terminalStatus } from '../../lib/terminalState.js'
import { bootXterm } from '../TerminalView.jsx'
import ActivityIndicator from '../ActivityIndicator.jsx'
import ErrorLine from '../ErrorLine.jsx'
import SegTabs from '../SegTabs.jsx'
import { useTerminalSessions } from './useTerminalSessions.js'

// 닫힌 터미널의 기록은 닫는 스레드가 곧바로 쓴다 — 대장에서 사라진 것을 보았거나 run 이 끝나는 것을 지켜본 뒤 그 기록이 아직 없으면 이만큼 더 묻는다
const SAVED_RETRY_MS = 2000
const SAVED_RETRY_MAX = 5
const HIDE_CURSOR = '\x1b[?25l'

export function TerminalLog({ text, cols = 120, rows = 32, className = '' }) {
  const hostRef = useRef(null)
  useEffect(() => {
    let killed = false
    let term = null
    bootXterm(hostRef.current, { convertEol: false, cursorBlink: false, cancelled: () => killed }).then((booted) => {
      if (!booted) return
      if (killed) { booted.term.dispose(); return }
      term = booted.term
      term.resize(cols, rows)
      term.write(text + HIDE_CURSOR, () => { try { term?.scrollToBottom() } catch { /* 그 사이 정리됨 */ } })
    })
    return () => {
      killed = true
      try { term?.dispose() } catch { /* 이미 정리됨 */ }
    }
  }, [text, cols, rows])
  return (
    <div className={`overflow-x-auto rounded-md bg-term ${className}`} data-testid="terminal-log">
      <div ref={hostRef} className="inline-block p-2" />
    </div>
  )
}

// 그 노드의 기록들 — 새 대화로 세션을 여러 번 연 노드는 세션마다 하나다. 기본은 마지막 세션이다.
// 그 노드의 터미널이 아직 열려 있으면(노드가 끝난 뒤의 유예 · run 범위 공유 세션 · 다시 도는 노드) 그 기록은 닫힐 때 생긴다. run 이 도는 동안은
// 대장에서 그 노드가 쓴 터미널(lib/terminalMatch.js)을 보다가 그것이 사라지면 다시 읽는다 — 이미 있는 앞 세션의 기록 때문에 새 기록을 놓치지 않게.
// justEnded — 이 패널이 지켜보는 동안 run 이 끝났다(NodePanel). run 끝에 닫힌 세션은 대장에서 사라지는 것을 보지 못했을 수 있으므로(노드 끝과 run 끝이
// 한 번에 온 경우) 기록이 생기고 더 늘지 않을 때까지 같은 상한으로 다시 묻는다.
export function NodeTerminalLog({ runId, nodeId, live = false, justEnded = false }) {
  const [logs, setLogs] = useState(null)
  const [error, setError] = useState(null)
  const [picked, setPicked] = useState(null)
  // 스스로 끝난 TUI 도 러너가 닫기 전(유예)까지는 대장에 남고 기록도 아직 없다 — 끝난 세션까지 세어 닫히는 순간을 본다
  const { terminals } = useTerminalSessions({ runId, enabled: live, poll: live, resetKey: `${runId}:${nodeId}` })
  const session = useMemo(() => matchNodeTerminalSession(terminals, { runId, nodeId, includeExited: true }), [terminals, runId, nodeId])
  const openId = live && session ? session.id : null
  const [closedId, setClosedId] = useState(null)
  const lastOpen = useRef(null)
  useEffect(() => {
    if (lastOpen.current && lastOpen.current !== openId) setClosedId(lastOpen.current)
    lastOpen.current = openId
  }, [openId])
  useEffect(() => { setLogs(null); setError(null); setPicked(null); setClosedId(null); lastOpen.current = null }, [runId, nodeId])
  useEffect(() => {
    let alive = true
    let timer = null
    let tries = 0
    let seen = null
    const pull = () => api.nodeTerminals(runId, nodeId).then((doc) => {
      if (!alive) return
      const found = Array.isArray(doc?.terminals) ? doc.terminals : []
      const ids = found.map((log) => log.terminal_id).join('\n')
      const waiting = closedId ? !found.some((log) => log.terminal_id === closedId) : justEnded && (!found.length || ids !== seen)
      seen = ids
      const again = waiting && ++tries < SAVED_RETRY_MAX
      // 다시 물을 빈 읽기는 "기록 없음" 으로 그리지 않고 읽는 중으로 둔다 — 기록이 아직 쓰이는 중일 수 있다(앞 읽기가 빈 목록이었어도)
      setLogs(found.length || !again ? found : null)
      setError(null)
      if (again) timer = setTimeout(pull, SAVED_RETRY_MS)
    }).catch((e) => {
      if (alive) setError(errorText(e, { doing: 'load the terminal log' }))
    })
    pull()
    return () => { alive = false; clearTimeout(timer) }
  }, [runId, nodeId, live, closedId, justEnded])

  const stillOpen = openId ? "The terminal log appears here when this node's terminal closes" : ''
  if (error) return <ErrorLine text={error.line} raw={error.detail} textTestId="terminal-log-error" />
  if (!logs) return <ActivityIndicator label="Loading the terminal log" className="text-dim" />
  if (!logs.length) {
    return <div className="text-dim" data-testid="terminal-log-empty">{stillOpen || 'No terminal log was saved for this node'}</div>
  }
  const index = picked ?? logs.length - 1
  const log = logs[index] || logs[logs.length - 1]
  const notes = [
    log.exit_code != null ? terminalStatus('exited', log)[1] : '',
    log.truncated || log.clipped ? 'Only the last part of this session was kept' : '',
  ].filter(Boolean)
  return (
    <div className="space-y-1.5" data-testid="node-terminal-log">
      {stillOpen && <div className="text-xs text-dim" data-testid="terminal-log-open">{stillOpen}</div>}
      {logs.length > 1 && (
        <SegTabs size="sm" label="Terminal sessions" testId="terminal-log-sessions" value={String(index)}
          onChange={(value) => setPicked(Number(value))}
          options={logs.map((_, i) => ({ value: String(i), label: `Session ${i + 1}` }))} />
      )}
      {notes.length > 0 && <div className="text-xs text-dim" data-testid="terminal-log-notes">{notes.join(' · ')}</div>}
      <TerminalLog key={log.terminal_id} text={log.text} cols={log.cols} rows={log.rows} />
    </div>
  )
}
