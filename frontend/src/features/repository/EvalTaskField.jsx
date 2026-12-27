// 시험 문제 하나를 고치는 칸(D806) - 문제, 채점, 답이 어디서 왔는가. 채점은 답이 정해진 글과 수가 먼저이고, 그것으로 못 재는 것만 다른 모델이 조건으로 본다.
// 만든 도구(D805)로 채점하는 문제는 대화에서 만든다 - 여기서는 보이기만 하고, 다른 채점으로 바꿀 수 있다.
import { IconX } from '../../components/icons.jsx'
import { IconButton } from '../../components/ui/index.js'
import { taskAnswer } from '../../lib/evalRules.js'
import { regraded } from '../../lib/evalTasks.js'

const WAYS = [['text', 'Answer'], ['number', 'Number'], ['points', 'Model checks']]
const HINT = { text: 'The right answer', points: 'What a right answer has, one per line' }

function Grading({ task, shared, onChange }) {
  const { way, answer, within } = task
  if (way === 'tool' || way === 'shared') return <span className="board-text min-w-0 flex-1 text-mut">{taskAnswer(task, shared).text}</span>
  if (way === 'number') {
    return (
      <span className="flex min-w-0 flex-1 items-center gap-1.5 text-xs text-dim">
        <input className="input" inputMode="decimal" placeholder="The right number" aria-label="Right number" value={answer} onChange={(e) => onChange({ answer: e.target.value })} />
        ±
        <input className="input w-20 shrink-0 text-center" inputMode="decimal" placeholder="0" aria-label="How far off is still right" value={within} onChange={(e) => onChange({ within: e.target.value })} />
      </span>
    )
  }
  return (
    <textarea className="input board-line" rows={1} placeholder={HINT[way]} title={way === 'text' ? 'Put other right answers on new lines' : undefined} aria-label={way === 'text' ? 'Right answer' : 'Points to check'}
      value={answer} onChange={(e) => onChange({ answer: e.target.value })} />
  )
}

export default function EvalTaskField({ task, shared, onChange, onRemove }) {
  const ways = [...WAYS, ...(task.check?.kind === 'tool' ? [['tool', 'Tool checks']] : []), ...(shared.length ? [['shared', 'Shared points']] : [])]
  return (
    <div className="flex items-start gap-2" data-testid="eval-task-field">
      <div className="flex min-w-0 flex-1 flex-col gap-2 pb-2">
        <textarea className="input board-line" rows={1} placeholder="What the agent should do" aria-label="Task" value={task.task} onChange={(e) => onChange({ ...task, task: e.target.value })} />
        <div className="flex items-start gap-2">
          <select className="input w-36 shrink-0" aria-label="How the answer is checked" value={task.way} onChange={(e) => onChange(regraded(task, { way: e.target.value }))}>
            {ways.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
          <Grading task={task} shared={shared} onChange={(patch) => onChange(regraded(task, patch))} />
        </div>
        <input className="input" maxLength={500} placeholder="Where the answer comes from" aria-label="Source of the answer" value={task.source} onChange={(e) => onChange({ ...task, source: e.target.value })} />
      </div>
      <IconButton label="Remove task" icon={IconX} onClick={onRemove} className="mt-0.5" />
    </div>
  )
}
