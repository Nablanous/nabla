// Tasks 본문의 줄 하나(D597) - 얼굴 · 제목 · 맡은 쪽(에이전트 이름 · `Team · <이름>`) · 맡긴 쪽 · 프로젝트(여러 조직을 함께 볼 때는 조직 이름도) · 상태(점 + 낱말) ·
// 마지막 갱신 · (결과가 있으면) `Open result`. 상태 낱말은 결말 그대로다 - Done 묶음 안의 실패 · 멈춤 · 거절 · 철회 · 만료가 `Done` 으로 보이지 않는다(`statusWord`).
// 줄을 누르면 상세다. 결과 단추는 줄의 단추와 따로인 형제다(단추 안에 단추를 넣지 않는다). 글은 서버가 준 그대로 글로만 그린다(바깥 에이전트가 쓴 글이 섞인다).
// 얼굴 칸은 TaskFace 다(D600) - 저장한 팀이 맡은 줄은 멤버의 얼굴과 바로 아래의 팀 이름, 스웜 · Routine 의 줄은 일한 에이전트들의 얼굴, 에이전트 줄은 얼굴 하나 그대로.
// 줄은 캔버스의 목록 줄(`.list-row`, D701)이다 - 13px 제목(`.list-row-title`), 그 아래 상태와 12px 메타(`.list-row-meta`), 오른쪽 칸(프로젝트 · 시각)이 꼬리로 선다.
// 프로젝트가 없는 줄의 프로젝트 칸은 비어 있다 - 모든 줄에 같은 `No project` 가 서면 읽을 것이 없는 글이 된다. 보이는 줄에 프로젝트가 하나도 없으면(`showWhere`) 칸도 없다.
import { useId } from 'react'
import { relTime } from '../../lib/format.js'
import { assigneeLine, faceInput, phaseOf, requesterLine, statusTone, statusWord, whereLine } from '../../lib/taskBoard.js'
import { sessionFace } from '../../lib/sessionFace.js'
import StateWord from '../StateWord.jsx'
import TaskFace from './TaskFace.jsx'

export default function TaskRow({ item, agentOf = null, teamOf = null, onOpen, onOpenResult = null, showScope = false, showWhere = true, wideFace = false, member = false }) {
  const face = sessionFace(faceInput(item), { agentOf, teamOf })
  const teamNameId = useId()
  const byTeam = face.kind === 'team'
  const status = statusWord(item, { member })
  const tone = statusTone(item.status)
  const updated = item.updated_at ? relTime(item.updated_at) : ''
  const hasResult = !!(item.result && item.result.available)
  const where = whereLine(item, showScope)
  return (
    <li data-testid="task-row" data-ref={item.ref} data-status={item.status} data-phase={phaseOf(item)} data-outcome={item.outcome || ''}
      data-scope={item.scope?.kind || ''} data-assignee={item.assignee?.kind || ''}
      className="list-row group @container min-w-0">
      <button type="button" onClick={() => onOpen(item.ref)} aria-label={`${item.title} — ${status}`} aria-describedby={byTeam ? teamNameId : undefined}
        className={`flex min-w-0 flex-1 items-center ${wideFace ? 'gap-2' : 'gap-3'} text-left after:absolute after:inset-0 after:rounded-[inherit] after:content-['']`}>
        <TaskFace face={face} teamName={item.assignee?.name || ''} nameId={byTeam ? teamNameId : undefined} wide={wideFace || byTeam} />
        <span className="list-row-text">
          <span className="list-row-title" data-testid="task-row-title">{item.title}</span>
          <span className="flex min-w-0 items-center gap-2">
            <StateWord tone={tone} title={status} data-testid="task-row-status">{status}</StateWord>
            <span className="list-row-meta min-w-0 flex-1" data-testid="task-row-assignee">{assigneeLine(item)} · {requesterLine(item)}</span>
          </span>
        </span>
        {showWhere && <span className="list-row-trail w-32 truncate @max-2xl:hidden" data-testid="task-row-where" title={where || undefined}>{where}</span>}
        <span className="list-row-trail w-16 text-right @max-md:hidden" title={item.updated_at || undefined}>{updated}</span>
      </button>
      {/* 넓은 줄에서는 결과 단추의 자리가 늘 같은 폭이다 - 단추가 없는 줄도 칸(프로젝트 · 시각)이 위아래 줄과 맞는다 */}
      {onOpenResult && (
        <span className="flex shrink-0 justify-end @2xl:w-24">
          {hasResult && (
            <button type="button" data-testid="task-row-result" onClick={() => onOpenResult(item)}
              className="btn-ghost btn-sm relative z-[1]">Open result</button>
          )}
        </span>
      )}
    </li>
  )
}
