// 고른 줄의 대화(D790) - 단계의 대화이거나, 그가 띄운 하위 에이전트를 열었으면 그 대화다. 실행의 대화 보기와 스웜 지도의 옆 칸이 같이 쓴다.
import { useMemo } from 'react'
import { useOwnWords, useWholeCalls } from '../../lib/callTexts.js'
import { sessionWork, subagentAt } from '../../lib/stepSessions.js'
import { useSwarmPiece } from '../../lib/useSwarm.js'
import SessionThread, { SubagentThread } from './SessionThread.jsx'

// 스웜의 장부는 맡긴 글의 앞부분만 든다 - 잘렸으면 그 조각의 전문을 읽어 바꿔 끼운다
function useWholeTask(row, runId) {
  const cut = row.item && row.item.task_chars > (row.item.task || '').length
  const { piece } = useSwarmPiece(cut ? runId : null, row.doc, row.item?.id)
  const whole = cut && row.asks?.[0] === row.item.task ? piece?.task : ''
  return useMemo(() => (whole ? { ...row, asks: [whole, ...row.asks.slice(1)] } : row), [row, whole])
}

/** `path` 는 연 하위 에이전트의 열쇠(바깥부터)이고 `onPath` 가 바꾼다. `work` 는 이 실행의 기록이다(sessionWork). 나머지는 SessionThread 로 간다 */
export default function SessionView({ row: given, path, onPath, work: known, events, runDetail: kept, runId, live, roster, ...thread }) {
  const row = useWholeTask(given, runId)
  const runDetail = useWholeCalls(kept, row.id, runId)
  const words = useOwnWords(events, row.id, runId)
  const work = useMemo(() => (words ? sessionWork(words) : known), [words, known])
  const agents = path.length ? work.subagentsOf(row.id, live && row.info.state === 'running') : []
  const sub = subagentAt(agents, path)
  if (!sub) return <SessionThread key={`${runId}:${row.id}`} row={row} events={events} work={work} runDetail={runDetail} runId={runId} live={live} roster={roster} onOpen={onPath} {...thread} />
  const agent = roster.find((a) => a.id === (row.info.agent_id || row.node.agent_ref)) || null
  return <SubagentThread key={path.join('/')} row={sub} agent={agent} parent={path.length > 1 ? subagentAt(agents, path.slice(0, -1)).verb : row.title} onBack={() => onPath(path.slice(0, -1))} onOpen={(key) => onPath([...path, key])} />
}
