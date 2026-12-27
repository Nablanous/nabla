// Inbox 의 보고 한 줄 - 캔버스의 목록 줄(`.list-row`, D701)이다: 왼쪽에 보낸 이의 24px 얼굴, 13px 제목(보고 제목), 그 아래 12px 메타(보낸 이 · 본문 미리보기), 오른쪽 끝에 시각.
// 담당 업무 · 상태 · 정확한 시각은 툴팁이 말하고, 안 읽음은 굵은 글과 숨은 상태 낱말이 말한다(색 하나로 말하지 않는다).
// 고른 줄은 `aria-current` 의 캔버스 고른 면이다 - 목록의 포커스 잇기(InboxReportList)는 `aria-pressed` 를 읽으므로 둘 다 단다
import { fmtWhen, humanizeId, relTime } from '../../lib/format.js'
import { reportStateWord } from '../../lib/inboxCopy.js'
import { plainPreview } from '../../lib/plainPreview.js'
import { projectSource } from '../../lib/projectReport.js'
import { routineSource, troubleWords } from '../../lib/routineReport.js'
import SenderFace from './SenderFace.jsx'

export default function ReportRow({ row, person = null, selected = false, onSelect }) {
  const project = projectSource(row)                   // 맡은 프로젝트의 보고(D813) - 원격 앱이면 이 PC 에 문서가 없어 보고가 적은 이름과 서비스로 그린다
  const routine = routineSource(row)                   // Routine 의 소식(D868) - 누구인지는 얼굴이, 어느 Routine 인지는 툴팁이 말하고 둘째 줄은 답의 첫머리나 끝나지 못한 까닭 하나다
  const name = project?.sender.name || routine?.sender || person?.name || (row.personal_agent ? humanizeId(row.personal_agent) : '')
  const duty = person?.duties?.find((d) => d.id === row.duty)
  const dutyTitle = project?.project || routine?.routine || duty?.title || (row.duty ? humanizeId(row.duty) : 'No duty')
  const state = reportStateWord(row.state)
  const unread = row.state === 'unread'
  const preview = troubleWords(routine) || plainPreview(row.body_preview)
  return (
    <button type="button" data-testid="report-row" data-report-id={row.id} aria-pressed={selected} aria-current={selected ? 'true' : undefined} onClick={onSelect}
      title={[name, dutyTitle, fmtWhen(row.received_at), state].filter(Boolean).join(' · ')}
      className="list-row focus-visible:outline-offset-[-2px]!">
      <span className="list-row-face">{routine
        ? <SenderFace assignee={routine} rosterAgentId={routine.agent_id} size={24} />
        : <SenderFace agent={project ? project.sender : person} name={name} rosterAgentId={row.source?.agent_id} size={24} />}</span>
      <span className="list-row-text">
        <span className={`list-row-title${unread ? ' font-semibold' : ''}`}>{row.title}</span>
        <span className="list-row-meta">
          {routine ? <span data-testid="report-preview">{preview || name}</span> : <>
            <span data-testid="report-sender">{name || 'Unknown sender'}</span>
            {project && <span data-testid="report-project"> · {project.project}</span>}
            {preview && <span data-testid="report-preview"> · {preview}</span>}
          </>}
        </span>
        <span className="sr-only">{routine ? `${name}, ${dutyTitle}` : dutyTitle} · {state}</span>
      </span>
      <span className="list-row-trail self-start pt-0.5">{relTime(row.received_at)}</span>
    </button>
  )
}
