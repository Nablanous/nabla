// 위임 미리보기와 Task 추적에서 같은 지시 · 대상 · 권한 · 폴더를 보여 준다.
// 팀 실행 요청(D472)이면 출처 줄 · 만료 · 결과 공유 · (사람이 아닌 이유로) 닫힌 이유도 같은 자리에서 보인다. 전부 바깥 에이전트가 쓴 글이라 글로만 그린다.
// UI8 - 에이전트 · 팀은 이름으로, 권한은 사람 말로, 폴더는 이름(전체 경로는 툴팁)으로 보인다. id 는 부르는 쪽의 접힌 Technical details 몫이다(`assigneeLabel().id`).
import { errorText } from '../../lib/errorText.js'
import { fmtWhen } from '../../lib/format.js'
import { CLOSED_REASON, assigneeLabel, connectionLabel, engineSource, folderLabel, permissionWord, plainPermissionNote } from '../../lib/inboxCopy.js'
import { useLiveRegistry } from '../../lib/liveData.js'
import ErrorNote from './ErrorNote.jsx'

// `from` - 실행 요청을 보낸 개인 에이전트의 이름(아는 자리만 넘긴다). 없으면 채팅 엔진의 요청자와 그 스레드의 제목(D655, `engineSource`), 그것도 아니면 연결 이름을 그대로 쓴다.
// `titled` - 부르는 카드의 머리가 보낸 쪽 · 맡은 쪽 · 만료를 이미 말한다(RunRequestCard). 같은 사실을 여기서 되풀이하지 않는다.
export default function TaskFacts({ task, from = '', titled = false }) {
  const { roster } = useLiveRegistry()
  const runRequest = task.source?.kind === 'run_request'
  const closedReason = runRequest ? CLOSED_REASON[task.approval?.reason_code || task.approval?.reason] : null
  const teamName = runRequest ? task.run_request_view?.team_name : null     // 서버가 상세에 얹는 팀 이름 - 바깥 에이전트가 지은 글이라 글로만 그린다
  const assignee = assigneeLabel(task, roster, teamName)
  const folder = folderLabel(task.workspace_ref, task.workspace)
  const startError = task.start_error ? errorText(task.start_error, { doing: 'start this task' }) : null
  const note = plainPermissionNote(task.permission_note)
  return <div className="space-y-3 text-sm">
    <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
      {!titled && (runRequest
        ? <><dt className="text-mut">Source</dt><dd className="text-ink break-all" data-testid="task-source-line">Run request from {from || engineSource(task) || task.connection}</dd></>
        : <><dt className="text-mut">Connection</dt><dd className="text-ink break-all">{connectionLabel(task)}</dd></>)}
      {!titled && <><dt className="text-mut">Assignee</dt><dd className="text-ink break-all">{assignee.text}</dd></>}
      <dt className="text-mut">Folder</dt><dd className="text-ink break-all" title={folder.title || undefined}>{folder.name}</dd>
      <dt className="text-mut">Permission</dt><dd className="text-ink">{permissionWord(task.permission) || '—'}</dd>
      {!titled && runRequest && task.expires_at && <><dt className="text-mut">Expires</dt><dd className="text-ink">{fmtWhen(task.expires_at)}</dd></>}
      {runRequest && task.runs?.length > 0 && <><dt className="text-mut">Result summary</dt>
        <dd className="text-ink">{task.share_result === false ? 'Not shared with the agent' : 'Shared with the agent when the run ends'}</dd></>}
    </dl>
    <div><h4 className="text-sm font-medium text-ink mb-1">Instructions</h4>
      <div className="whitespace-pre-wrap break-words text-ink" data-testid="task-instructions">{task.brief?.task}</div></div>
    {task.brief?.context && <div><h4 className="text-sm font-medium text-ink mb-1">Source and context</h4>
      <div className="whitespace-pre-wrap break-words text-mut" data-testid="task-source">{task.brief.context}</div></div>}
    {!!task.brief?.completion_criteria?.length && <ul className="list-disc pl-5 text-mut">
      {task.brief.completion_criteria.map((c, i) => <li key={i}>{c}</li>)}</ul>}
    {note && <p className="text-warn" data-testid="task-permission-note">{note}</p>}
    {closedReason && <p className="text-mut" data-testid="closed-reason">{closedReason}</p>}
    <ErrorNote error={startError} textTestId="task-start-error" />
  </div>
}
