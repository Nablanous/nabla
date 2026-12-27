// 시험 문제들(D806) - 접힌 줄은 문제의 첫 줄과 답이고, 펼치면 문제 전체와 답 · 출처다. 정답이 맞는지는 사람만 볼 수 있어 답을 접어 감추지 않는다.
import { firstLine, sharedPoints, taskAnswer } from '../../lib/evalRules.js'
import { BoardRow } from '../agent-hub/Equipment.jsx'
import Fact from '../studio/Fact.jsx'
import EvalFold from './EvalFold.jsx'

const shortAnswer = (answer) => (!answer ? 'No answer yet' : answer.name === 'Answer' ? answer.text : answer.name)

export default function EvalTasks({ doc }) {
  const shared = sharedPoints(doc)
  return (
    <BoardRow title="Tasks" data-lines testId="eval-tasks">
      {doc.tasks?.length ? doc.tasks.map((task) => {
        const answer = taskAnswer(task, shared)
        return (
          <EvalFold key={task.id} title={firstLine(task.task) || 'Not written yet'} note={shortAnswer(answer)} data-task={task.id}>
            <p className="board-text">{task.task}</p>
            <dl>
              {answer && <Fact name={answer.name} plain>{answer.text}</Fact>}
              {task.source && <Fact name="Source" plain>{task.source}</Fact>}
            </dl>
          </EvalFold>
        )
      }) : <p className="px-2 py-1.5 text-sm text-dim">No tasks yet</p>}
    </BoardRow>
  )
}
