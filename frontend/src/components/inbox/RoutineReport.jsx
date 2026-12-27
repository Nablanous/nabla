// Routine 의 소식(D868)이 보고 아래에 세우는 것 - 이어 갈 자리, 그 회차에 팀이 낸 제안, 그 Routine 의 앞선 소식이다. 대화에서 일한 회차는 그 대화를 열어 바로 답하고, 읽고 보고만 한
// 회차에는 대화가 없으니 보고를 들고 새 대화를 연다. 제안은 여기서 승인하거나 거절한다 - Routine 의 상세와 같은 카드(RoutineProposals)다.
import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import { askInChat, openInChat } from '../../features/engine-chat/engineStatus.js'
import { openRoutine } from '../../lib/projectNav.js'
import { askAbout, routineSource, troubleWords } from '../../lib/routineReport.js'
import RoutineProposals from '../automations/RoutineProposals.jsx'
import ErrorNote from './ErrorNote.jsx'
import ReportRow from './ReportRow.jsx'

const EARLIER_SHOWN = 5

/** 그 Routine 의 앞선 소식 - Inbox 의 목록에는 마지막 하나만 서므로 며칠 비운 사람은 나머지를 여기서 읽는다. 못 읽으면 조용히 비운다(보고는 그대로 선다) */
function EarlierReports({ report, routineId, onOpenReport }) {
  const [rows, setRows] = useState([])
  const [all, setAll] = useState(false)
  useEffect(() => {
    let stale = false
    api.routineReports(routineId).then(({ reports }) => {
      if (!stale) setRows(reports.slice(reports.findIndex((row) => row.id === report.id) + 1))
    }, () => {})
    return () => { stale = true }
  }, [report.id, routineId])
  if (!rows.length) return null
  const hidden = all ? 0 : rows.length - EARLIER_SHOWN
  return (
    <section className="space-y-1" data-testid="routine-report-earlier">
      <h3 className="text-sm font-medium text-ink">Earlier reports</h3>
      <div className="-mx-2">{rows.slice(0, all ? rows.length : EARLIER_SHOWN).map((row) => <ReportRow key={row.id} row={row} onSelect={() => onOpenReport(row.id)} />)}</div>
      {hidden > 0 && <button type="button" className="link-btn text-xs" onClick={() => setAll(true)}>Show {hidden} more</button>}
    </section>
  )
}

export default function RoutineReport({ report, onOpenRun, onOpenReport }) {
  const [asking, setAsking] = useState(false)
  const [problem, setProblem] = useState(false)
  const source = routineSource(report)
  const trouble = troubleWords(source)
  const ask = async () => {
    setAsking(true); setProblem(false)
    const { ok } = await askInChat(askAbout(report), source.folder)
    setAsking(false); setProblem(!ok)
  }
  return (
    <div className="space-y-5" data-testid="routine-report">
      <div className="-ml-3 flex flex-wrap items-center gap-2">
        {source.thread_id && <button type="button" className="btn-primary" onClick={() => openInChat(source.thread_id)} data-testid="routine-report-chat">Open chat</button>}
        {source.run_id && !trouble && <button type="button" className="btn-primary" disabled={asking} onClick={ask} data-testid="routine-report-ask">Ask in Chat</button>}
        {source.run_id && <button type="button" className={trouble ? 'btn-primary' : 'btn-secondary'} onClick={() => onOpenRun(source.run_id)} data-testid="routine-report-run">Open run</button>}
        {trouble && <button type="button" className={source.thread_id || source.run_id ? 'btn-secondary' : 'btn-primary'} onClick={() => openRoutine(source.routine_id)} data-testid="routine-report-routine">Open routine</button>}
      </div>
      {problem && <ErrorNote error={{ line: "Couldn't open Chat" }} />}
      {source.team_id && <RoutineProposals routineId={source.routine_id} routineName={source.routine} runId={source.run_id} />}
      <EarlierReports report={report} routineId={source.routine_id} onOpenReport={onOpenReport} />
    </div>
  )
}
