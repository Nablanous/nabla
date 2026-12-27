// 카드의 `Open result`(D590) - 일의 결과를 곧바로 연다. 최종 출력(Markdown) · 산출물 이름 · `Open in Runs`(대화면 `Open chat`, 엔진 스레드에서 돈 위임 Task 는 `Open in Chat` - D651 3단계).
// 결과는 상세와 같은 읽기(`GET /api/task-board/{ref}`)다.
// 바깥 에이전트가 쓴 글이 섞이므로 Markdown 은 HTML 을 그리지 않는다(`skipHtml`). 위임 Task 의 요약은 "검증되지 않았다" 를 같이 말한다(Inbox 와 같다).
import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import { errorText } from '../../lib/errorText.js'
import Markdown from '../Markdown.jsx'
import Modal, { ModalActions, ModalHeader } from '../Modal.jsx'
import ErrorLine from '../ErrorLine.jsx'
import ActivityIndicator from '../ActivityIndicator.jsx'
import { canOpenThread, openTaskThread } from './openTaskThread.js'

export default function TaskResultDialog({ item, onClose, onOpenRun = null, onOpenChat = null }) {
  const [doc, setDoc] = useState(null)
  const [problem, setProblem] = useState(null)
  useEffect(() => {
    let live = true
    api.taskBoardItem(item.ref).then((d) => { if (live) setDoc(d) }).catch((e) => { if (live) setProblem(errorText(e, { doing: 'open the result' })) })
    return () => { live = false }
  }, [item.ref])
  const result = doc?.result || null
  return (
    <Modal onClose={onClose} label={`Result · ${item.title}`} size="lg" padded testId="task-result-dialog">
      <ModalHeader title="Result" onClose={onClose} />
      <p className="mb-3 truncate text-sm text-mut" title={item.title}>{item.title}</p>
      {problem && <ErrorLine text={problem.line} raw={problem.detail} textTestId="task-result-error" />}
      {!doc && !problem && <ActivityIndicator label="Loading the result" live className="text-sm text-mut" />}
      {result && (
        <div className="space-y-3">
          {result.verified === false && <p className="text-xs text-mut">Not independently verified</p>}
          <div data-testid="task-result-text" className="max-h-[55vh] overflow-y-auto rounded-lg border border-line bg-panel p-3 text-sm">
            {result.text ? <Markdown skipHtml>{result.text}</Markdown> : <span className="text-mut">No text result</span>}
            {result.truncated && <p className="mt-2 text-xs text-dim">{result.thread_id ? 'The rest is in Chat.' : 'The rest is in Runs.'}</p>}
          </div>
          {result.artifacts?.length > 0 && (
            <div className="text-xs text-mut" data-testid="task-result-files">Files: {result.artifacts.join(', ')}</div>
          )}
        </div>
      )}
      <ModalActions>
        {result?.chat_id && onOpenChat && <button type="button" className="btn-secondary" onClick={() => { onClose(); onOpenChat(result.chat_id) }}>Open chat</button>}
        {result?.run_id && onOpenRun && <button type="button" className="btn-secondary" onClick={() => { onClose(); onOpenRun(result.run_id) }}>Open in Runs</button>}
        {result?.thread_id && canOpenThread() && <button type="button" className="btn-secondary" data-testid="task-result-dialog-open-in-chat"
          onClick={() => { onClose(); openTaskThread(result.thread_id) }}>Open in Chat</button>}
        <button type="button" className="btn-primary btn-lg" onClick={onClose}>Close</button>
      </ModalActions>
    </Modal>
  )
}
