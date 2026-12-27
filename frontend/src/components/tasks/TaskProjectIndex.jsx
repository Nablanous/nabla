// Tasks 의 사이드바 - 프로젝트 목록(D590 · D654 · D701). `All tasks` · 프로젝트마다 한 줄(이름 · 수) · `No project`. 나를 기다리는 일이 있는 프로젝트는 이름이 굵고(D786), 도는 일이 있으면 수 앞에 도는 호가 선다.
// 고르면 캔버스가 그 프로젝트만 보인다(고른 값은 `taskBoardStore` 의 project - 캔버스와 같이 본다). 멤버의 판(D601)에는 이 칸이 없다.
// 목록은 캔버스의 지금 범위(Personal · Organization, D597)의 프로젝트다 - 서버가 범위를 건 뒤에 센 `facets.projects` 다.
// 줄은 사이드바의 32px 보기 줄(`.nav-row` - 고른 줄은 `aria-current="page"` 의 한 단 짙은 면, 수는 `.nav-row-count`)이다. 읽기는 캔버스와 같은 응답 한 벌이다.
import { projectIndexRows } from '../../lib/taskBoard.js'
import { setTaskProject, useTaskBoard, useTaskProject } from '../../lib/taskBoardStore.js'
import RunningArc from '../RunningArc.jsx'

export default function TaskProjectIndex({ active = true, onPicked = null, className = '', testId = 'tasks-project-index' }) {
  const board = useTaskBoard(active)
  const project = useTaskProject()
  // 범위를 바꾼 직후에는 앞 범위의 응답이다 - 그 줄을 누르면 새 범위에 없는 프로젝트를 고르게 되므로 지금 거름의 응답이 올 때까지 줄을 세우지 않는다
  const rows = board.current ? projectIndexRows(board.facets, board.total) : []
  return (
    <nav aria-label="Task projects" data-testid={testId} className={`split-nav-body ${className}`}>
      <ul className="flex flex-col gap-0.5">
        {rows.map((row) => {
          const on = project === row.id
          const waiting = row.state === 'waiting'
          return (
            <li key={row.id}>
              <button type="button" data-testid="tasks-project-row" data-project={row.id} aria-current={on ? 'page' : undefined}
                onClick={() => { setTaskProject(row.id); onPicked?.(row.id) }} data-unseen={waiting || undefined} aria-description={waiting ? 'Waiting for you' : undefined}
                className="nav-row focus-visible:outline-offset-[-2px]!">
                <span className="min-w-0 flex-1 truncate">{row.name}</span>
                {row.state === 'running' && <RunningArc label="Working" />}
                <span className="nav-row-count">{row.count}</span>
              </button>
            </li>
          )
        })}
      </ul>
    </nav>
  )
}
