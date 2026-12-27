// 대화 속의 답 하나(D790) - 글이면 Markdown, 구조화된 답이면 이름과 값이다. JSON 글은 보이지 않는다.
import Markdown from '../Markdown.jsx'
import { OutputCell } from '../ExecRecord.jsx'
import { outputRows } from '../../lib/chatStatus.js'

const Value = ({ cell }) => (cell.kind === 'text' ? <Markdown>{cell.text}</Markdown> : <OutputCell cell={cell} />)

/** `answer` 는 lib/stepSessions.js 의 답 `{text, data, clipped}` 이다 */
export default function SessionAnswer({ answer }) {
  const rows = answer.data ? outputRows(answer.data) : []
  return (
    <>
      {rows.length ? <dl className="session-fields">{rows.map((row) => <div key={row.label}><dt>{row.label}</dt><dd><Value cell={row.cell} /></dd></div>)}</dl> : <Markdown>{answer.text}</Markdown>}
      {answer.clipped && <p className="session-line">Only the beginning was kept</p>}
    </>
  )
}
