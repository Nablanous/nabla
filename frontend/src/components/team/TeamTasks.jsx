// 팀 상세의 Tasks 보기(D590) - 이 팀에 맡긴 일을 `In progress`(기다림 · 도는 중 · 시작 전)와 `Done` 두 묶음의 카드로 보인다(Tasks 본문과 같은 낱말 · 같은 묶음, D597 -
// 실패 · 멈춤도 Done 묶음이고 카드의 상태 낱말이 그 결말을 말한다). 범위는 걸지 않는다 - 이 팀의 일 전부다. 카드는 Tasks 본문과 같은 `TaskCard` 이고,
// 누르면 Chat › Tasks 의 그 상세가 열린다(세 입구가 같은 상세 - `lib/taskBoardNav.js`). 읽기는 같은 보드 API 에 팀 거름을 건 것이다(`GET /api/task-board?kind=team&team=<id>`).
// 보이는 동안만 4초마다 다시 읽는다. Workflow 보기(구성 · 흐름 · 고치기)는 그대로이고 이 보기는 그것을 대신하지 않는다.
import { useEffect, useRef, useState } from 'react'
import { IconTasks } from '../icons.jsx'
import { api } from '../../api.js'
import { errorText } from '../../lib/errorText.js'
import { splitByProgress } from '../../lib/taskBoard.js'
import { openTaskDetail } from '../../lib/taskBoardNav.js'
import EmptyState from '../EmptyState.jsx'
import ErrorLine from '../ErrorLine.jsx'
import { SkeletonLines } from '../Skeleton.jsx'
import TaskCard from '../tasks/TaskCard.jsx'
import { useTaskFaces } from '../tasks/useTaskFaces.js'

const POLL_MS = 4000

export default function TeamTasks({ teamId, active = true }) {
  const [items, setItems] = useState(null)
  const [problem, setProblem] = useState(null)
  const seq = useRef(0)
  useEffect(() => {
    if (!active) return undefined
    const load = () => {
      const my = ++seq.current
      api.taskBoard({ kind: 'team', team: teamId }).then((doc) => { if (my === seq.current) { setItems(Array.isArray(doc?.items) ? doc.items : []); setProblem(null) } })
        .catch((e) => { if (my === seq.current) setProblem(errorText(e, { doing: 'load this team\'s tasks' })) })
    }
    load()
    const t = setInterval(() => { if (document.visibilityState !== 'hidden') load() }, POLL_MS)
    return () => { clearInterval(t); seq.current += 1 }
  }, [teamId, active])
  const { agentOf, teamOf } = useTaskFaces(active, items)                 // Tasks 본문과 같은 얼굴
  const { active: running, past } = splitByProgress(items || [])
  const group = (title, rows, testId) => rows.length > 0 && (
    <section className="space-y-2" data-testid={testId} aria-label={title}>
      <h3 className="text-sm font-medium text-ink">{title}</h3>
      <div className="grid gap-2 [grid-template-columns:repeat(auto-fill,minmax(16rem,1fr))]">
        {rows.map((item) => <TaskCard key={item.ref} item={item} agentOf={agentOf} teamOf={teamOf} onOpen={openTaskDetail} />)}
      </div>
    </section>
  )
  return (
    <div className="flex-1 min-h-0 overflow-y-auto p-6" data-testid="team-tasks">
      <div className="max-w-[960px] space-y-6">
        {problem && <ErrorLine text={problem.line} raw={problem.detail} textTestId="team-tasks-error" />}
        {items === null && !problem && <SkeletonLines rows={3} className="max-w-xl" label="Loading this team's tasks" testId="team-tasks-loading" />}
        {items !== null && !items.length && (
          <EmptyState icon={IconTasks} title="No tasks for this team yet" testId="team-tasks-empty" />
        )}
        {group('In progress', running, 'team-tasks-active')}
        {group('Done', past, 'team-tasks-past')}
      </div>
    </div>
  )
}
