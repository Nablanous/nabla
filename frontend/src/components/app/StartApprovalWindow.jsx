// 시작 승인 창 - 앱 어디서나 뜬다. 바깥(봇 · ChatGPT · Claude 의 Nabla MCP)에서 시작한 코딩 일이나 personal 봇의 팀 실행 요청이 기다리면
// "이 설정으로 시작할까요?" 를 묻고, 사람이 Approve 를 누르기 전에는 아무것도 돌지 않는다. Reject 는 취소, Decide later 는 이 Task 가 바뀔 때(`updated_at`)까지
// 이 창에서만 미룬다 - Task 는 Inbox 에 그대로 남는다.
//
// 차례는 두 종류를 섞어 오래된 것이 먼저다(`approvalQueue`). 목록은 앱의 공용 주기(3초 · 숨은 창에서는 쉰다)가 읽는 시작 전 Task 한 벌에서 오고 따로 읽지 않는다.
// 같은 결정이 카드로 화면에 선 일은 묻지 않는다 - 창이 그 카드를 가릴 뿐이다(전체 화면 Inbox 는 카드가 선 일의 id 를, 엔진 안의 Inbox 는 보이는가를 알린다). 배경을 눌러
// 닫지 않는다(사람이 셋 중 하나를 고른다). 미룬 일은 채팅의 팀 실행 카드가 다시 열 수 있다(`reviewStart` - 그 일을 먼저 묻는다).
// 결정의 판정 · 본문은 Inbox 카드와 한 벌이다(components/inbox/StartApproval.jsx).
import { useEffect, useState } from 'react'
import Modal, { ModalActions, ModalHeader } from '../Modal.jsx'
import { useStartApprovals } from '../../lib/liveData.js'
import { onReviewStart } from '../../lib/taskBoardNav.js'
import { START_TITLE, StartDecisionBody, useStartDecision } from '../inbox/StartApproval.jsx'

const stamp = (task) => String(task.updated_at || '')

function ApprovalWindow({ task, count, onLater }) {
  const d = useStartDecision(task)
  const later = () => { if (d.busy === null) onLater() }
  return (
    <Modal label={START_TITLE} onClose={later} closeOnBackdrop={false} size="md" padded className="max-h-[85vh] overflow-y-auto"
      boxTestId="start-approval-window">
      <ModalHeader title={START_TITLE} onClose={later} />
      <StartDecisionBody d={d} position={count > 1 ? `1 of ${count}` : ''} />
      <ModalActions>
        <button type="button" className="btn-ghost" disabled={d.busy !== null} onClick={later}>Decide later</button>
        <button type="button" className="btn-secondary" disabled={d.decided || d.closed || d.detailPending} onClick={() => d.decide('reject')}>
          {d.busy === 'reject' ? 'Rejecting…' : 'Reject'}</button>
        <button type="button" className="btn-primary btn-lg" disabled={!d.canApprove} onClick={() => d.decide('approve')}>
          {d.busy === 'approve' ? 'Approving…' : 'Approve'}</button>
      </ModalActions>
    </Modal>
  )
}

const NO_IDS = []

export default function StartApprovalWindow({ inboxShown = false, shownIds = NO_IDS }) {
  const queue = useStartApprovals()
  const [later, setLater] = useState(() => new Map())       // Task id → 미룬 때의 `updated_at`
  const [asked, setAsked] = useState(null)                   // 사람이 다시 연 Task 의 id
  useEffect(() => onReviewStart((ref) => {
    setAsked(ref)
    setLater((prev) => new Map([...prev].filter(([id]) => id !== ref)))
  }), [])
  const waiting = inboxShown ? NO_IDS : queue.filter((task) => later.get(task.id) !== stamp(task) && !shownIds.includes(task.id))
  const task = waiting.find((one) => one.id === asked) || waiting[0] || null
  const next = task?.id || null
  // 물을 일이 바뀌면 효과 한 번 뒤에 선다 - 새 요청의 카드가 같은 그림에서 Inbox 에 서면 창은 서지 않는다(초점을 가져갔다 놓지 않게)
  const [settled, setSettled] = useState(null)
  useEffect(() => { setSettled(next) }, [next])
  if (!task || settled !== next) return null
  const putOff = () => setLater((prev) => {
    const open = new Set(queue.map((t) => t.id))             // 더 기다리지 않는 Task 의 표지는 버린다
    return new Map([...[...prev].filter(([id]) => open.has(id)), [task.id, stamp(task)]])
  })
  return <ApprovalWindow key={task.id} task={task} count={waiting.length} onLater={putOff} />
}
