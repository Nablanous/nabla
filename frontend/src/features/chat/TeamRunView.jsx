// Chat 의 오른쪽 칸에 서는 팀 실행(D790) - Runs 의 Sessions 와 같은 보기다. 대화의 카드(런타임의 nabla/agents/TeamRunCard.tsx)가 열고 카드와 같은 기록을 읽는다(teamRuns.js).
import { useContext, useEffect, useState, useSyncExternalStore } from 'react'
import { api } from '../../api.js'
import EmptyState from '../../components/EmptyState.jsx'
import { IconChevronRight } from '../../components/icons.jsx'
import RunSessions from '../../components/session/RunSessions.jsx'
import { Button } from '../../components/ui/index.js'
import { useLiveRegistry } from '../../lib/liveData.js'
import { pullEventsBatch } from '../../lib/runEvents.js'
import { RunNavigation } from '../../lib/runNavigation.js'
import { runRecord } from './teamRuns.js'

const NONE = []

// 끝난 뒤에 처음 연 실행의 사건 - 카드는 쓰지 않으므로 이 보기가 설 때 읽는다. 못 읽어도 맡은 일과 답은 기록에서 보인다
function useRunLog(runId, wanted) {
  const [log, setLog] = useState(NONE)
  useEffect(() => {
    if (!wanted) return undefined
    let alive = true
    pullEventsBatch({ fetchPage: (since) => api.runEvents(runId, since), burstLimit: Infinity, isAlive: () => alive })
      .then(({ aborted, chunks }) => { if (!aborted) setLog(chunks.flat()) }, () => {})
    return () => { alive = false }
  }, [runId, wanted])
  return wanted ? log : NONE
}

/** `asked` 는 카드가 고른 단계 `{step}` 다 - null 이면 지금 일하는 에이전트를 따라간다 */
export default function TeamRunView({ runId, asked }) {
  const { roster } = useLiveRegistry()
  const openRun = useContext(RunNavigation)
  const { subscribe, current } = runRecord(runId)
  const record = useSyncExternalStore(subscribe, current)
  const log = useRunLog(runId, !!record && !record.live && !record.events.length)
  if (record === null) return <EmptyState className="h-full" title="This run was deleted" testId="team-run-gone" />
  if (!record) return null
  return (
    <RunSessions structure={null} events={record.live || record.events.length ? record.events : log} runDetail={record.detail} runId={runId} live={record.live} roster={roster || NONE} asked={asked}
      action={openRun && <Button variant="ghost" size="sm" onClick={() => openRun(runId)}>Open in Runs <IconChevronRight size={14} /></Button>} />
  )
}
