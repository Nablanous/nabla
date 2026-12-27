// 보고 칸(D813) - 방에서 맡은 개인 에이전트의 보고를 누르면 오른쪽에 선다. 그 에이전트의 글 · 다음 할 일 · Nabla 가 적은 사실 · 주인의 답이 차례로 서고, 바닥의 입력칸이 답을 남긴다.
//   · 보고는 바뀌지 않는다 - 연 때와 답을 남긴 뒤에만 읽는다. 연 보고는 읽은 것이다(Inbox 의 수가 함께 준다).
//   · Nabla 는 그 에이전트를 깨우지 않는다 - 답은 다음 점검에서 읽힌다. 그래서 보낸 뒤에 그 말을 한 줄로 한다.
import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import ProjectReport, { ReportText } from '../../components/inbox/ProjectReport.jsx'
import SenderFace from '../../components/inbox/SenderFace.jsx'
import { SkeletonLines } from '../../components/Skeleton.jsx'
import ErrorState from '../../components/ui/ErrorState.jsx'
import { errorText } from '../../lib/errorText.js'
import { relTime } from '../../lib/format.js'
import { refreshInbox } from '../../lib/liveData.js'
import { projectSource } from '../../lib/projectReport.js'
import MessageBox from './MessageBox.jsx'
import RoomPanel from './RoomPanel.jsx'
import { useDraft } from './drafts.js'

const NOTE_MAX = 2000

/** `row` 는 방의 보고 줄(`reportRow`), `replyKey` 가 참이면 답 칸이 포커스를 받는다(누를 때마다 새 값) */
export default function ReportPanel({ row, face, active = true, replyKey = null, onClose }) {
  const [doc, setDoc] = useState(null)
  const [problem, setProblem] = useState(null)          // 읽기의 실패 `{line, detail}`
  const [attempt, setAttempt] = useState(0)
  const [text, setText] = useDraft(`note:${row.id}`)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const [sent, setSent] = useState(false)
  useEffect(() => {
    let stale = false
    api.inboxReport(row.id).then((found) => {
      if (stale) return
      setDoc(found); setProblem(null)
      if (found.state === 'unread') api.reportState(row.id, 'read', { ifState: 'unread' }).then(() => refreshInbox(true)).catch(() => {})
    }, (e) => { if (!stale) setProblem(errorText(e, { doing: 'load this report' })) })
    return () => { stale = true }
  }, [row.id, attempt])

  const send = async () => {
    setSending(true); setError('')
    try {
      setDoc(await api.reportNote(row.id, text.trim()))
      setText(''); setSent(true)
    } catch (e) {
      setError(errorText(e, { doing: 'send this' }).line)
    } finally {
      setSending(false)
    }
  }
  const source = projectSource(doc)
  const name = row.agent.name
  return (
    <RoomPanel label={`Report ${row.title}`} title={row.title} active={active} focusHead={false} onClose={onClose} testId="report-panel" data-report-id={row.id}
      sub={(
        <>
          <span className="room-panel-who"><SenderFace {...face.sender} size={20} />{name}</span>
          <span title={new Date(row.lastActivityAt).toLocaleString()}>{relTime(row.lastActivityAt)}</span>
        </>
      )}
      foot={(
        <MessageBox label="Reply" placeholder={`Reply to ${name}`} value={text} busy={sending} ready={text.length <= NOTE_MAX} focusKey={replyKey} testId="report-reply"
          onChange={(value) => { setText(value); setError(''); setSent(false) }} onSend={send}
          note={error ? <span role="alert" className="text-xs text-err" data-testid="report-reply-error">{error}</span>
            : text.length > NOTE_MAX ? <span role="alert" className="text-xs text-err">Keep it under {NOTE_MAX.toLocaleString('en-US')} characters</span>
              : sent ? <span role="status" className="text-xs text-mut" data-testid="report-reply-sent">{name} reads it at its next check</span> : null} />
      )}>
      {problem ? <ErrorState title={problem.line} detail={problem.detail} onRetry={() => setAttempt((n) => n + 1)} testId="report-panel-error" />
        : !doc ? <SkeletonLines rows={4} label="Loading the report" />
          : (
            <div className="space-y-5">
              <div className="room-answered"><ReportText>{doc.body}</ReportText></div>
              {source && <ProjectReport source={source} />}
              {doc.notes?.length > 0 && (
                <ul className="room-turns" aria-label="Your replies" data-testid="report-notes">
                  {doc.notes.map((note, i) => (
                    <li key={i} className="room-turn">
                      <p className="room-asked">{note.text}</p>
                      <time className="room-turn-meta self-end" dateTime={note.at} title={new Date(note.at).toLocaleString()}>{relTime(note.at)}</time>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
    </RoomPanel>
  )
}
