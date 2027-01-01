// D900. 보이는 일에서 고르고 이 창에서만 기억한다.
import { setTaskProject } from '../../lib/taskBoardStore.js'

export default function TaskProjectIndex({ projects, selected }) {
  if (projects.length < 2) return null
  return (
    <select aria-label="Project" value={selected} data-testid="tasks-project-filter" className="input min-w-0 max-w-52 truncate"
      onChange={e => setTaskProject(e.target.value)}>
      <option value="">All projects</option>
      {projects.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
    </select>
  )
}
