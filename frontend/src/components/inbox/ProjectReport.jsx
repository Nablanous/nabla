// 프로젝트 보고(D813)의 몸 - 비서의 글, 다음 할 일, 그리고 Nabla 가 적은 사실이다. 사실은 비서의 말이 아니라 엔진의 스레드에서 읽은 것이라 따로 서고, 누르면 그 스레드가 Chat 에 열린다.
// 방의 보고 칸(ReportPanel)과 Inbox 의 보고(ReportDetail)가 함께 쓴다.
import { openInChat } from '../../features/engine-chat/engineStatus.js'
import { relTime } from '../../lib/format.js'
import { factGroups } from '../../lib/projectReport.js'
import Markdown from '../Markdown.jsx'

/** 보고의 글 - 받은 글이라 HTML 을 그리지 않는다 */
export const ReportText = ({ children }) => <div className="break-words"><Markdown skipHtml>{children}</Markdown></div>

function Section({ label, count = null, children, ...rest }) {
  return (
    <section {...rest}>
      <h3 className="mb-1 text-sm font-medium text-ink">{label}{count != null && <span className="ml-1.5 font-normal tabular-nums text-dim">{count}</span>}</h3>
      {children}
    </section>
  )
}

/** `source` 는 `projectSource` 의 답이다 */
export default function ProjectReport({ source }) {
  const next = source.next || []
  const unread = source.facts?.state !== 'ok'
  return (
    <div className="space-y-5" data-testid="project-report">
      {next.length > 0 && (
        <Section label="Next" data-testid="report-next">
          <div className="markdown text-base leading-relaxed"><ul>{next.map((step, i) => <li key={i} className="break-words">{step}</li>)}</ul></div>
        </Section>
      )}
      {unread && <p className="text-xs text-dim" data-testid="report-unchecked">Nabla couldn't check this report because Chat wasn't running</p>}
      {factGroups(source.facts).map(({ id, label, count, rows }) => (
        <Section key={id} label={label} count={count} data-testid={`report-${id}`}>
          <ul className="-mx-2.5">
            {rows.map((row) => (
              <li key={row.thread_id}>
                <button type="button" className="list-row" onClick={() => openInChat(row.thread_id)} title={`Open ${row.title || 'this thread'} in Chat`} data-testid="report-thread">
                  <span className="list-row-text">
                    <span className="list-row-title">{row.title || 'New conversation'}</span>
                    <span className="list-row-meta">{row.agent}</span>
                  </span>
                  {row.at && <span className="list-row-trail">{relTime(row.at)}</span>}
                </button>
              </li>
            ))}
          </ul>
        </Section>
      ))}
    </div>
  )
}
