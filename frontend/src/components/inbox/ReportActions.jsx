// 소식의 본문 아래에 서는 동작(D868 · D900) - 그 일이 돈 자리로 간다. 대화에서 한 일은 그 대화를 열어 바로 답하고, 대화가 없는 팀 실행은 보고를 들고 새 대화를 연다.
import { useState } from 'react'
import { askInChat, openInChat } from '../../features/engine-chat/engineStatus.js'
import { openProjectRoom, openRoutine } from '../../lib/projectNav.js'
import { projectSource } from '../../lib/projectReport.js'
import { askAbout, routineSource, troubleWords } from '../../lib/routineReport.js'
import { Button } from '../ui/index.js'
import ErrorNote from './ErrorNote.jsx'

export default function ReportActions({ report, onOpenRun }) {
  const [asking, setAsking] = useState(false)
  const [failed, setFailed] = useState(false)
  const routine = routineSource(report)
  const project = projectSource(report)
  const thread = report.source?.thread_id
  const run = routine?.run_id
  const answered = run && !troubleWords(routine)
  const ask = async () => {
    setAsking(true); setFailed(false)
    const { ok } = await askInChat(askAbout(report), routine.folder)
    setAsking(false); setFailed(!ok)
  }
  if (!thread && !routine && !project) return null
  return (
    <div className="space-y-2">
      <div className="-ml-3 flex flex-wrap items-center gap-2" data-testid="report-actions">
        {thread && <Button variant="primary" onClick={() => openInChat(thread)} data-testid="report-open-chat">Open chat</Button>}
        {answered && <Button variant="primary" busy={asking} onClick={ask} data-testid="report-ask">Ask in Chat</Button>}
        {run && <Button variant={answered ? 'secondary' : 'primary'} onClick={() => onOpenRun(run)} data-testid="report-open-run">Open run</Button>}
        {routine && <Button variant={thread || run ? 'secondary' : 'primary'} onClick={() => openRoutine(routine.routine_id)} data-testid="report-open-routine">Open routine</Button>}
        {project && <Button onClick={() => openProjectRoom(project.project_id)} data-testid="report-open-project">Open project</Button>}
      </div>
      {failed && <ErrorNote error={{ line: "Couldn't open Chat" }} />}
    </div>
  )
}
