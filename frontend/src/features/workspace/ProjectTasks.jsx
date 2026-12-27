// 방의 Tasks 보기(D612 · D766, owner t2067u 5번 "공동 Task: 담당 · 진행 · 막힘 · 결과") - 머리의 `Tasks` 를 고르면 흐름 자리에 선다.
// 이 프로젝트의 일을 공통 Tasks 계약(`GET /api/task-board?project=<id>` - `nabla.task_board/1`, D597)으로 읽기만 한다. 줄 하나가 담당(얼굴 · 이름 · 맡긴 쪽) · 진행
// (상태 낱말 · 지금 단계) · 막힘(`Blocked` 표지, 상태 낱말이 다 말하지 않는 것만 한 줄 더) · 결과(첫 줄 · `Open result`)다. 쓰기(승인 · 거절 · 후속 · 인계)는 여기 없다 -
// 주인은 제목을 눌러 Tasks 탭의 상세로 간다(`openTaskDetail`, 거기서 정본 길로 쓴다). 멤버(계정 세션)는 서버가 그 사람이 속한 조직의 일만 주고 상세 · 결과 본문은
// 걷힌다(D601) - 줄은 읽기뿐이고 주인의 등록부(로스터 · 팀)를 읽지 않는다. 보이는 동안 5초마다 다시 읽고(브라우저 탭이 숨으면 쉰다), 실패하면 마지막 목록을 둔다.
import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../api.js'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import EmptyState from '../../components/EmptyState.jsx'
import StateWord from '../../components/StateWord.jsx'
import { IconTasks } from '../../components/icons.jsx'
import TaskFace from '../../components/tasks/TaskFace.jsx'
import TaskResultDialog from '../../components/tasks/TaskResultDialog.jsx'
import { useTaskFaces } from '../../components/tasks/useTaskFaces.js'
import ErrorState from '../../components/ui/ErrorState.jsx'
import { errorText } from '../../lib/errorText.js'
import { relTime } from '../../lib/format.js'
import { blockedNote, isBlocked, projectTaskGroups, resultLine, stepLine } from '../../lib/projectTasks.js'
import { sessionFace } from '../../lib/sessionFace.js'
import { assigneeLine, bySavedTeam, faceInput, requesterLine, statusTone, statusWord } from '../../lib/taskBoard.js'
import { openTaskDetail } from '../../lib/taskBoardNav.js'

const POLL_MS = 5000
const LIMIT = 100

function useProjectTasks(projectId, active) {
  const [state, setState] = useState({ items: null, truncated: false, error: '' })
  const [attempt, setAttempt] = useState(0)
  const generation = useRef(0)
  useEffect(() => { setState({ items: null, truncated: false, error: '' }) }, [projectId])
  useEffect(() => {
    if (!active || !projectId) return undefined
    const id = ++generation.current
    let timer
    const read = async () => {
      try {
        if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
        const doc = await api.taskBoard({ project: projectId, limit: LIMIT })
        if (id === generation.current) setState({ items: Array.isArray(doc?.items) ? doc.items : [], truncated: !!doc?.truncated, error: '' })
      } catch (e) {
        if (id === generation.current) setState((s) => ({ ...s, error: errorText(e, { doing: 'load the tasks' }).line }))
      } finally {
        if (id === generation.current) timer = setTimeout(read, POLL_MS)
      }
    }
    read()
    return () => { generation.current++; clearTimeout(timer) }
  }, [projectId, active, attempt])
  return { ...state, retry: () => setAttempt((n) => n + 1) }
}

function TaskLine({ item, member, agentOf, teamOf, wide, onOpenResult }) {
  const face = sessionFace(faceInput(item), { agentOf, teamOf })
  const status = statusWord(item, { member })
  const step = stepLine(item)
  const note = blockedNote(item, { member })
  const result = resultLine(item)
  const blocked = isBlocked(item)
  const updated = item.updated_at ? relTime(item.updated_at) : ''
  return (
    <li data-testid="project-task-row" data-ref={item.ref} data-status={item.status} data-blocked={blocked ? 'true' : 'false'}
      className="flex min-w-0 items-start gap-3 px-4 py-2.5">
      <span className="pt-0.5"><TaskFace face={face} teamName={item.assignee?.name || ''} wide={wide || face.kind === 'team'} /></span>
      <div className="min-w-0 flex-1 space-y-0.5">
        <div className="flex min-w-0 items-center gap-2">
          {member ? (
            <span className="min-w-0 truncate text-sm font-medium text-ink" data-testid="project-task-title">{item.title}</span>
          ) : (
            <button type="button" onClick={() => openTaskDetail(item.ref)} title={`Open ${item.title} in Tasks`} data-testid="project-task-title"
              className="min-w-0 truncate rounded-sm text-left text-sm font-medium text-ink hover:underline">{item.title}</button>
          )}
          {blocked && <span className="chip chip-warn shrink-0" data-testid="project-task-blocked" title="It needs a person before it can move">Blocked</span>}
        </div>
        <div className="truncate text-xs text-mut" data-testid="project-task-who">
          {assigneeLine(item)}<span className="text-dim"> · {requesterLine(item)}</span>{step && <span className="text-dim"> · {step}</span>}
        </div>
        {note && <div className="text-xs text-warn" data-testid="project-task-note">{note}</div>}
        {result && <div className="truncate text-xs text-dim" data-testid="project-task-result" title={result}>{result}</div>}
      </div>
      <div className="flex shrink-0 flex-col items-end gap-1">
        <StateWord tone={statusTone(item.status)} data-testid="project-task-status">{status}</StateWord>
        {updated && <span className="text-xs text-dim" title={item.updated_at}>{updated}</span>}
        {onOpenResult && item.result?.available && (
          <button type="button" className="btn-ghost btn-sm" onClick={() => onOpenResult(item)} data-testid="project-task-open-result">Open result</button>
        )}
      </div>
    </li>
  )
}

export default function ProjectTasks({ projectId, active = true, member = false }) {
  const tasks = useProjectTasks(projectId, active)
  const { agentOf, teamOf } = useTaskFaces(active && !member, tasks.items)
  const [resultFor, setResultFor] = useState(null)
  const groups = useMemo(() => projectTaskGroups(tasks.items), [tasks.items])
  const wide = (tasks.items || []).some(bySavedTeam)
  const section = (title, items, testId) => items.length > 0 && (
    <section className="space-y-1.5" data-testid={testId}>
      <h3 className="text-xs font-medium text-dim">{title} <span className="tabular-nums">{items.length}</span></h3>
      <ul className="card divide-y divide-line overflow-hidden">
        {items.map((item) => <TaskLine key={item.ref} item={item} member={member} agentOf={agentOf} teamOf={teamOf} wide={wide}
          onOpenResult={member ? null : setResultFor} />)}
      </ul>
    </section>
  )
  return (
    <div className="canvas-column" data-testid="project-tasks">
      <div className="space-y-4">
        {tasks.error && <ErrorState title={tasks.error} onRetry={tasks.retry} testId="project-tasks-error" />}
        {tasks.items === null ? (
          !tasks.error && <ActivityIndicator label="Loading tasks" className="text-sm text-dim" live />
        ) : groups.total === 0 ? (
          <EmptyState className="py-16" icon={IconTasks} title="No tasks yet" testId="project-tasks-empty" />
        ) : (
          <>
            {section('In progress', groups.active, 'project-tasks-active')}
            {section('Done', groups.past, 'project-tasks-done')}
            {tasks.truncated && <p className="text-xs text-dim" data-testid="project-tasks-more">Showing the latest {LIMIT}.{member ? '' : ' Tasks has all of them.'}</p>}
          </>
        )}
      </div>
      {resultFor && <TaskResultDialog item={resultFor} onClose={() => setResultFor(null)} />}
    </div>
  )
}
