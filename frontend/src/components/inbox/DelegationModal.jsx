import { useState } from 'react'
import Modal, { ModalHeader } from '../Modal.jsx'
import ErrorNote from './ErrorNote.jsx'
import TaskFacts from './TaskFacts.jsx'
import { api } from '../../api.js'
import { errorText } from '../../lib/errorText.js'

// `write(fn, kind)` - 그 보고의 쓰기 사슬(Inbox 가 쥔다, D600) - 위임도 자동 읽음 · 사람의 쓰기와 같은 차례로 서버에 닿고 답이 같은 차례로 온다
const direct = (fn) => fn()

export default function DelegationModal({ preview, reportId, suggestion, onClose, onDelegated, write = direct }) {
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState(null)       // 오류 한 줄과 원문 `{ line, detail }`
  const delegate = async () => {
    if (busy) return
    setBusy(true); setProblem(null)
    try {
      const { report, task } = await write(async () => {
        const result = await api.delegateReport(reportId, suggestion, preview.request_id)
        // 종량 대상이면 Task 는 만들어졌고 비용 승인을 기다린다(Nebula N1b-1) - 접수증 모양(`{status: "needs_cost_approval", task}`)이면 보고를 따로 읽는다
        return { report: result.report || await api.inboxReport(reportId), task: result.task }
      }, 'delegate')
      onDelegated({ report, task })
    } catch (e) { setProblem(errorText(e, { doing: 'delegate this' })) }
    finally { setBusy(false) }
  }
  return <Modal label="Delegate report suggestion" onClose={() => { if (!busy) onClose() }}
    className="w-full max-w-xl max-h-[85vh] overflow-y-auto p-5 space-y-4" testId="delegation-backdrop" boxTestId="delegation-preview">
    <ModalHeader title="Delegate report suggestion" onClose={onClose} closeLabel="Close delegation preview" closeDisabled={busy} className="mb-0" />
    <TaskFacts task={preview} />
    <ErrorNote error={problem} testId="delegation-error" />
    <div className="flex justify-end gap-2">
      <button type="button" className="btn-secondary" disabled={busy} onClick={onClose}>Cancel</button>
      <button type="button" className="btn-primary" disabled={busy} onClick={delegate}>{busy ? 'Delegating…' : 'Delegate'}</button>
    </div>
  </Modal>
}
