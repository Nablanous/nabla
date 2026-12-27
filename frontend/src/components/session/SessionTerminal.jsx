// 터미널로 도는 단계의 터미널(D790) - 도는 동안은 러너가 연 세션에 붙기만 하고(열지 않는다, D107), 끝나면 세션이 닫힐 때 남은 기록이다.
import TerminalView from '../TerminalView.jsx'
import ActivityIndicator from '../ActivityIndicator.jsx'
import ConnectionOverlay from '../console/ConnectionOverlay.jsx'
import { NodeTerminalLog } from '../console/TerminalLog.jsx'
import { useNodeTerminalSession, useTerminalAttachment } from '../console/useTerminalSessions.js'

const COVER = { disconnected: 'lost', error: 'lost', exited: 'ended' }

function LiveTerminal({ runId, nodeId }) {
  const { sessionId, error } = useNodeTerminalSession({ runId, nodeId })
  const { termState, setTermState, attachNonce, reconnect } = useTerminalAttachment()
  if (error) return <p role="alert" className="text-sm text-err">{error}</p>
  if (!sessionId) return <ActivityIndicator label="Opening the terminal" className="text-sm text-dim" />
  return (
    <div className="session-screen">
      <TerminalView key={`${sessionId}:${attachNonce}`} sessionId={sessionId} onState={setTermState} className="h-full" />
      {COVER[termState] && <ConnectionOverlay state={COVER[termState]} testId="session-terminal-overlay" onReconnect={reconnect} />}
    </div>
  )
}

export default function SessionTerminal({ runId, nodeId, running, live, justEnded = false }) {
  return (
    <div className="session-terminal" data-testid="session-terminal">
      {running ? <LiveTerminal runId={runId} nodeId={nodeId} /> : <NodeTerminalLog runId={runId} nodeId={nodeId} live={live} justEnded={justEnded} />}
    </div>
  )
}
