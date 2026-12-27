// 레일의 `Needs you` 상태 항목(ux12-traycer-extras · app-frame) - 지금 사람을 기다리는 일의 수 알약이 선 항목이고, 누르면 오른쪽 팝오버에 이름 목록이 열린다.
// 기다리는 것이 없으면 **아무것도 그리지 않는다** - 단, 자기 팝오버가 열려 있는 동안과 `Pending actions` 창이 열려 있는 동안에는 보일 것이 없어도 남는다
// (승인 도중 목록이 비어도 몸통과 창이 갑자기 사라지지 않게. 닫히면 사라진다).
// 재료는 공용 저장소의 waitingRuns·approvals와 Inbox 개수다(셈은 lib/railStatus.js 의 `needsYou`). 게이트는 run, 도구 요청은 목록 창, 보고·Task·팀 실행 요청은 Inbox를 연다.
// 팀 실행 요청(D472)은 시작 전 Task 개수 안에 들어 있지만 승인을 기다리는 사람의 일이라 `N team runs to approve` 로 따로 센다 - 나머지만 `tasks not started`.
// 채팅 엔진의 Del 이 승인을 청한 계획(D652)은 `N design plans to approve` 이고 Inbox 의 Design plans 구역을 연다.
// Nabla 가 만든 엔진 스레드에서 사람의 답을 기다리는 요청(D651 3단계)은 `N chat requests to answer` 이고 Inbox 의 Agents waiting for you 를 연다(엔진 줄의 답 · Open in Chat 이 거기 있다).
// 지시가 사람의 시작 승인을 기다리는 봇 대화(D587)는 `N bot chats to approve` 이고 Inbox 의 Bot chats 를 연다 - 레일의 Inbox 항목이 걷혀(D660 6) 엔진이 꺼진 동안 이 승인을 세는 자리다.
// 잠근 기억을 읽게 해 달라는 요청(D785)은 `N memory requests to answer` 이고 Inbox 의 Locked memory 를 연다. 다른 사람의 세션이 보낸 메시지(D676)는 `N messages to allow` 다.
// Inbox 의 나머지 결정 카드(하드 스톱 · 검증 기준선 · 비용 승인 · 깨우기 · 이어받기)는 `N decisions waiting` 한 줄이다.
// 줄은 최대 MAX_ROWS 개, 넘치면 `+N more`로 목록을 연다.
import { useEffect, useRef, useState } from 'react'
import { agentNameOf } from '../../lib/chatStatus.js'
import { humanizeId } from '../../lib/format.js'
import { useLiveRegistry } from '../../lib/liveData.js'
import Modal, { ModalHeader } from '../Modal.jsx'
import EmptyState from '../EmptyState.jsx'
import PermissionCard from '../PermissionCard.jsx'
import { IconAlertCircle } from '../icons.jsx'
import { occludesWebView } from '../../features/browser/browserBridge.js'
import { needsYouStatus, unreadText } from '../../lib/railStatus.js'
import { usePopoverItem } from '../../lib/usePopoverItem.js'
import RailItem from './RailItem.jsx'
import RailPopover, { FOCUS_RING } from './RailPopover.jsx'

const MAX_ROWS = 4
const POPOVER_ID = 'needs-you-popover'
const ROW = `rail-menu-row w-full flex h-7 items-center gap-2 px-2 rounded-md text-left text-xs text-mut hover:text-ink ${FOCUS_RING}`

/** `needs` 는 `needsYou(...)` 의 값 · `approvals` 는 승인 목록 · `popover` / `onPopover` 는 App 의 팝오버 값 하나. */
export default function SidebarNeedsYou({ needs, approvals = [], popover, onPopover, onOpenRun, onOpenRuns, onOpenInbox }) {
  const [showPermissions, setShowPermissions] = useState(false)
  const { roster } = useLiveRegistry()
  const btn = useRef(null)
  const { rows, inboxCount, unreadReports, teamRuns, plainTasks, designPlans = 0, engineRequests = 0, botChats = 0, memoryRequests = 0, orgMessages = 0, decisions = 0, count } = needs
  const { open, shown, toggle, close } = usePopoverItem('needs', popover, onPopover, { has: count > 0 || showPermissions, sticky: true })
  // 팝오버가 닫히면 몸통과 함께 그 창도 사라진다 - 열림 상태가 남아 다음 열림에 창이 저절로 뜨지 않게 같이 닫는다
  useEffect(() => { if (!open && showPermissions) setShowPermissions(false) }, [open, showPermissions])
  if (!shown) return null

  // 이동(run · Inbox)은 팝오버를 닫고 트리거로 포커스를 돌린 뒤 간다 - 계정 메뉴와 같다
  const go = (fn) => () => {
    onPopover(null)
    if (btn.current) btn.current.focus()
    if (fn) fn()
  }
  const list = rows.slice(0, MAX_ROWS)
  const more = rows.length - list.length
  const note = needsYouStatus(count, unreadReports)
  return (
    <>
      <RailItem label="Needs you" testId="needs-you-trigger" badge={count > 0 ? { count } : null} status={note}
        expanded={open} controls={POPOVER_ID} buttonRef={btn} onClick={toggle} occludes={occludesWebView}>
        <IconAlertCircle size={20} className="text-warn" />
      </RailItem>
      <RailPopover open={open} anchor={btn} label="Needs you" id={POPOVER_ID} onClose={close}>
        <section data-testid="needs-you" className="w-72 max-w-full p-1">
          <div className="px-2 pt-1.5 pb-1 flex items-center gap-2 text-sm font-medium text-ink">
            Needs you
            <span aria-live="polite" className="ml-auto text-xs tabular-nums text-warn">{count}</span>
          </div>
          <ul>
            {list.map((w) => (
              <li key={w.approval?.id || `${w.run_id}:${w.node}`}>
                <button type="button" data-testid="needs-you-item" data-run-id={w.run_id} data-node={w.node}
                  onClick={w.approval ? () => setShowPermissions(true) : go(() => onOpenRun && onOpenRun(w.run_id))}
                  title={w.approval ? 'Waiting for your approval — open pending actions' : 'Waiting for your approval — open the run'}
                  className={ROW}>
                  <span className="min-w-0 flex-1 truncate">{(w.approval ? agentNameOf(roster, w.name) : w.name) || 'Team run'} · {humanizeId(w.node)}</span>
                </button>
              </li>
            ))}
          </ul>
          {teamRuns > 0 && <button type="button" data-testid="needs-you-run-requests" onClick={go(onOpenInbox)}
            title="Waiting for your approval — open the Inbox" className={ROW}>
            <span>{teamRuns} team {teamRuns === 1 ? 'run' : 'runs'} to approve</span>
          </button>}
          {designPlans > 0 && <button type="button" data-testid="needs-you-design-plans" onClick={go(onOpenInbox)}
            title="Waiting for your approval — open the Inbox" className={ROW}>
            <span>{designPlans} design {designPlans === 1 ? 'plan' : 'plans'} to approve</span>
          </button>}
          {engineRequests > 0 && <button type="button" data-testid="needs-you-engine-requests" onClick={go(onOpenInbox)}
            title="Waiting for your answer — open the Inbox" className={ROW}>
            <span>{engineRequests} chat {engineRequests === 1 ? 'request' : 'requests'} to answer</span>
          </button>}
          {botChats > 0 && <button type="button" data-testid="needs-you-bot-chats" onClick={go(onOpenInbox)}
            title="Waiting for your approval — open the Inbox" className={ROW}>
            <span>{botChats} bot {botChats === 1 ? 'chat' : 'chats'} to approve</span>
          </button>}
          {memoryRequests > 0 && <button type="button" data-testid="needs-you-memory-requests" onClick={go(onOpenInbox)}
            title="Waiting for your approval — open the Inbox" className={ROW}>
            <span>{memoryRequests} memory {memoryRequests === 1 ? 'request' : 'requests'} to answer</span>
          </button>}
          {orgMessages > 0 && <button type="button" data-testid="needs-you-org-messages" onClick={go(onOpenInbox)}
            title="Waiting for your approval — open the Inbox" className={ROW}>
            <span>{orgMessages} {orgMessages === 1 ? 'message' : 'messages'} to allow</span>
          </button>}
          {decisions > 0 && <button type="button" data-testid="needs-you-decisions" onClick={go(onOpenInbox)}
            title="Waiting for your decision — open the Inbox" className={ROW}>
            <span>{decisions} {decisions === 1 ? 'decision' : 'decisions'} waiting</span>
          </button>}
          {unreadReports + plainTasks > 0 && <button type="button" data-testid="needs-you-inbox" onClick={go(onOpenInbox)} className={ROW}>
            <span>{[unreadText(unreadReports), plainTasks > 0 && `${plainTasks} ${plainTasks === 1 ? 'task' : 'tasks'} not started`].filter(Boolean).join(' · ')}</span>
          </button>}
          {more > 0 && (
            <button type="button" data-testid="needs-you-more" onClick={approvals.length ? () => setShowPermissions(true) : go(onOpenRuns)}
              className={`rail-menu-row w-full h-7 px-2 rounded-md text-left text-xs text-dim hover:text-ink ${FOCUS_RING}`}>
              +{more} more
            </button>
          )}
          {showPermissions && (
            <Modal label="Pending actions" onClose={() => setShowPermissions(false)} portal className="w-full max-w-lg max-h-[80vh] overflow-y-auto p-5">
              <ModalHeader title="Pending actions" onClose={() => setShowPermissions(false)} closeLabel="Close pending actions" />
              <div className="space-y-3">{approvals.map((a) => <PermissionCard key={a.id} approval={a} />)}</div>
              {!approvals.length && <EmptyState title="No pending actions" action={<button className="btn-secondary btn-sm" onClick={() => setShowPermissions(false)}>Close</button>} />}
            </Modal>
          )}
        </section>
      </RailPopover>
    </>
  )
}
