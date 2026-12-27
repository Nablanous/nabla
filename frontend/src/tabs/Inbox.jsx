import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { api } from '../api.js'
import { errorText } from '../lib/errorText.js'
import { humanizeId } from '../lib/format.js'
import { refreshInbox, useLiveActivity, useLiveEngineRequests, useLiveHandoffTakeovers, useLiveHardStops, useLiveInbox, useLiveSpend, useLiveVerificationBaselines, useStartApprovals, useWakeAlerts } from '../lib/liveData.js'
import { waitingRows } from '../lib/agentsWaiting.js'
import { routeOpen } from '../lib/routeGate.js'
import { isStartApproval } from '../lib/startApproval.js'
import EmptyState from '../components/EmptyState.jsx'
import { SkeletonLines } from '../components/Skeleton.jsx'
import IconButton from '../components/IconButton.jsx'
import { IconArrowLeft, IconInbox, IconRefresh } from '../components/icons.jsx'
import AgentsWaiting from '../components/inbox/AgentsWaiting.jsx'
import CostApprovals from '../components/inbox/CostApprovals.jsx'
import DelegationModal from '../components/inbox/DelegationModal.jsx'
import ErrorNote from '../components/inbox/ErrorNote.jsx'
import HardStopApprovals from '../components/inbox/HardStopApprovals.jsx'
import VerificationBaselineApprovals from '../components/inbox/VerificationBaselineApprovals.jsx'
import { verificationBaselineRows } from '../lib/verificationBaseline.js'
import { takeoverCounts } from '../lib/handoffTakeover.js'
import { costBuckets, hardStopRows, wakeCardRows } from '../lib/waitingDecisions.js'
import InboxReportList from '../components/inbox/InboxReportList.jsx'
import ReportDetail from '../components/inbox/ReportDetail.jsx'
import RequestedTasks from '../components/inbox/RequestedTasks.jsx'
import HandledTasks from '../components/inbox/HandledTasks.jsx'
import HandoffTakeoverCards from '../components/inbox/HandoffTakeoverCards.jsx'
import WakeCards from '../components/inbox/WakeCards.jsx'
import { RunRequestList, isRunRequest } from '../components/inbox/RunRequestCard.jsx'
import { StartApprovalList } from '../components/inbox/StartApproval.jsx'
import { InboxConnectCards, useInboxConnectRows } from '../features/marketplace/connect/ConnectCards.jsx'
import InboxHandoffCards, { useInboxHandoffRows } from '../features/agent-handoff/InboxHandoffCards.jsx'
import BotChats from '../features/bot-chats/BotChats.jsx'
import { needsApproval } from '../features/bot-chats/botChats.js'
import { useBotChats } from '../features/bot-chats/useBotChats.js'
import { extensionSlot } from '../lib/extensions.js'
import Notice from '../components/Notice.jsx'

// 설계 어시스턴트 확장의 Design plan 구역(채팅 엔진의 Del 이 올린 계획, D652) - 슬롯이 없는 판(Del 없는 공개판)에는 구역도 읽기도 없다.
// 슬롯은 앱 수명 동안 그대로라 훅의 수가 바뀌지 않는다
const NO_PLANS = Object.freeze({ rows: Object.freeze([]), loaded: true, error: null })
const noPlanRows = () => NO_PLANS
// 조직 메시지의 Messages to allow 구역(D676 - `team` 슬롯의 `inbox`, M2) - 슬롯이 없는 판(공개판 · 그 단위 전)에는 구역도 읽기도 없다. 같은 꼴의 빈 값이다
const noOrgMessageRows = () => NO_PLANS
// 잠근 기억을 읽게 해 달라는 요청의 Locked memory 구역(D785 - `people` 슬롯의 `inbox`)도 같다
const noMemoryRequestRows = () => NO_PLANS

// selected · onSelect(id | null) - 고른 보고(App 이 쥔다, D571). 보고 목록은 늘 본문의 왼쪽 칸이다(D654 - 대화 기록 판의 Inbox 탭 목록은 그 판과 함께 걷었다)
// embedded - 런타임의 `/nabla/inbox` 페이지 안의 보기다(D660 5, features/chat/ChatViews.jsx): 머리(제목 · Refresh)가 없다 - 런타임 페이지의 머리 줄이 그 자리다.
// 나머지는 같다. 전체 화면(런타임이 서지 않은 판)의 머리는 런타임의 머리 줄과 같은 52px 다(D662 3)
// 열기의 조회가 그 보고의 앞선 쓰기를 기다리는 상한(D600) - 멈춘 쓰기가 그 보고를 계속 막지 않는다
const OPEN_WAIT_MS = 15000
const NO_IDS = Object.freeze([])

export default function Inbox({ active, selected = null, onSelect, onOpenRun, onOpenTeam, onOpenChat, onApprovalsShown = null, embedded = false }) {
  const live = useLiveInbox(active)
  const spend = useLiveSpend(active)       // 종량 API 비용 승인(Nebula N1b-1) - 보이는 Inbox 일 때만 읽는다
  const hardStops = useLiveHardStops(active)   // 하드 스톱 승인(WP17) - 이 PC 주인만 읽고(닫힌 사람은 빈 목록) 보이는 Inbox 일 때만 읽는다
  const verificationBaselines = useLiveVerificationBaselines(active)   // 팀 검증 기준선 승인 - 호스트 전용, 보이는 Inbox 일 때만 읽는다
  const appRequests = useInboxConnectRows(active)   // 에이전트가 청한 앱 연결(Apps) - 사람이 아직 할 일이 있는 것
  // 연결이 MCP 로 연 봇 대화(D587) 가운데 사람의 승인(D551)을 기다리는 것만 - 비서는 제 대화에서 묻고 곧바로 시작하므로(D763) 비서가 아닌 이 PC 의 앱만 여기에 선다
  const botChats = useBotChats(active)
  const chatWaits = botChats.rows.some(needsApproval)
  const wake = useWakeAlerts(active)                // 개인 에이전트 깨우기(D499) - 처음 보는 호스트의 허락 카드와 멈춘 webhook. 이 PC 주인만 30초마다 읽는다
  const runHandoffs = useInboxHandoffRows(active)   // handoff 요청 - run 이 청한 것(D568)과 대화가 청한 것. 여기가 유일한 자리다(D654)
  const takeovers = useLiveHandoffTakeovers(active)  // 침묵 감지 이어받기 카드 · 구조화 인수인계 제안(Persistent Agent v2 Phase 4)
  const { useRows: useDesignPlans = noPlanRows, Plans: DesignPlans = null } = extensionSlot('assistant')?.inbox || {}
  const designPlans = useDesignPlans(active)          // 채팅 엔진의 Del 이 승인을 청한 계획(D652) - 엔진에는 계획 카드가 없어 여기가 그 자리다
  const { useRows: useOrgMessages = noOrgMessageRows, Section: OrgMessages = null } = extensionSlot('team').inbox || {}
  const orgMessages = useOrgMessages(active)          // 다른 세션이 보낸, 받는 주인의 허락을 기다리는 조직 메시지(D676 - M2)
  const { useRows: useMemoryRequests = noMemoryRequestRows, Section: MemoryRequests = null } = extensionSlot('people').inbox || {}
  const memoryRequests = useMemoryRequests(active)    // 에이전트가 잠근 기억을 읽으려고 사람의 허락을 기다린다(D785)
  const startTasks = useStartApprovals(active).filter(isStartApproval)   // 바깥에서 시작해 시작 승인을 기다리는 일 - 앱의 승인 창과 같은 한 벌
  // 도는 run 이 사람을 기다리는 자리(TB4, D617) - 사람 노드의 질문 · 엣지 게이트의 검토 · 권한 요청. 레일 · 알림과 같은 공용 활동 저장소라 요청을 더 보내지 않는다.
  // Nabla 가 만든 채팅 엔진 스레드의 기다리는 요청(D651 3단계)도 같은 구역의 엔진 줄이다 - 레일의 수와 같은 저장소다
  const activity = useLiveActivity(active)
  const engineRequests = useLiveEngineRequests(active)
  const agentRows = waitingRows({ waitingRuns: activity.waitingRuns, approvals: activity.approvals, engineRequests: engineRequests.rows })
  const [report, setReport] = useState(null)
  const [actionTasks, setActionTasks] = useState([])
  const [preview, setPreview] = useState(null)
  const [problem, setProblem] = useState(null)       // 이 화면이 낸 오류 `{ error, doing }` - 보고 열기 · 위임 미리보기
  const [loading, setLoading] = useState(false)
  const sequence = useRef(0)
  // 다른 보고를 고르면(판의 목록에서 골라도) 앞 보고의 위임 미리보기는 닫힌다
  useEffect(() => { setPreview(null) }, [selected])
  // 연 보고의 내용이 실제로 보이면 곧바로 읽음으로 둔다(D600) - 기존 상태 길(`POST /api/inbox/reports/{id}/state`)이다. Inbox 에 들어온 것만으로는 아무것도 바꾸지
  // 않는다 - 고른 보고의 맨 위(48px 띠, `topRef`)가 절반 넘게 화면에 들어와 창이 보일 때만이다(보고가 아무리 길어도
  // 맨 위만 잰다). 그 길이 이 세션에 닫혀 있으면 부르지 않는다(보고는 이 PC 주인의 것이다 - 다른 사람의 상태를 바꾸는 길이 아니다).
  // 사슬(`write`) - 보고마다 그 보고의 조회(열 때의 GET) · 상태 · 메모 · 위임(자동 읽음 포함)을 하나씩 차례대로 보낸다. 서버가 받는 차례와 답의 차례가 같아 답 문서를
  // 그대로 얹어도 늘 최신이고, 새로 연 보고는 앞선 쓰기가 끝난 뒤의 상태를 받는다(사람이 고른 상태가 늦은 자동 읽음에 덮이지 않고, 늦은 메모 · 위임의 답이 읽음을
  // 되돌리지 않으며, 조회가 진행 중인 쓰기를 앞질러 옛 상태를 받지 않는다). 사슬은 보고마다라 한 보고의 긴 쓰기(PIN 을 기다리는 위임 같은)가 다른 보고를 막지 않고,
  // 끝난 사슬은 지운다.
  // 자격(`eligible`) - 그 열기(`sequence`)에서 받은 문서가 안 읽음이었고 사람이 그 열기에서 아직 상태를 고르지 않았다. 자동 읽음은 그 열기에 한 번이고, 사람이 나중에
  // 고른 상태는 사슬에서 늘 그 뒤에 서서 이긴다. 앞 열기의 읽음이 실패했으면 다시 연 조회가 안 읽음을 받아 다시 자격이 된다(따로 다시 보내는 판정이 없다).
  // 자동 읽음은 조건부 저장(`{state: 'read', if_state: 'unread'}`)으로 서버가 보고 잠금 아래 현재 상태가 아직 안 읽음일 때만 바꾼다 - 그사이 다른 창 · 다른 길이
  // 상태를 바꿨으면(보관 같은) 서버가 덮어쓰지 않고 지금 상태를 그대로 돌려줘 화면도 그 상태를 보인다(UI-3). 열기의 조회(`settled`)는 그 보고의 앞선 쓰기가 끝나기를 기다리되 상한
  // (`OPEN_WAIT_MS`)이 있고 쓰기 사슬에 들지 않는다 - 멈춘 쓰기가 그 보고를 계속 `Loading report…` 에 묶지 않으면서도, 뒤의 쓰기는 늘 앞의 쓰기(멈춘 것까지)를
  // 기다려 차례가 깨지지 않는다. 차례가 왔을 때 이미 지난 열기의 조회는 건너뛴다.
  // 답은 그 보고가 열려 있을 때만 본문에 얹는다. 실패는 조용히 둔다
  const topRef = useRef(null)
  const columnRef = useRef(null)
  const toTop = () => { columnRef.current?.scrollTo(0, 0) }      // scrollTo 의 값(새 Chromium 은 Promise)이 효과의 정리로 새지 않게
  useLayoutEffect(toTop, [selected])
  const [lateOpen, setLateOpen] = useState(false)
  const writes = useRef(new Map())       // 보고 id → 그 보고 사슬의 끝
  const eligible = useRef(0)
  const write = (id, fn, kind = '') => {
    if (kind === 'state') eligible.current = 0
    const next = (writes.current.get(id) || Promise.resolve()).then(() => fn())
    const tail = next.then(() => undefined, () => undefined)
    writes.current.set(id, tail)
    tail.then(() => { if (writes.current.get(id) === tail) writes.current.delete(id) })
    return next
  }
  const settled = (id) => new Promise((resolve) => {
    const timer = setTimeout(resolve, OPEN_WAIT_MS)
    ;(writes.current.get(id) || Promise.resolve()).then(() => { clearTimeout(timer); resolve() })
  })
  const changed = (doc) => {
    setReport((cur) => (cur && doc && cur.id === doc.id ? doc : cur))
    refreshInbox(true)
  }
  useEffect(() => {
    const my = ++sequence.current
    if (!selected) { setReport(null); setLoading(false); return }     // 거름 · Refresh 가 고른 것을 놓았다 - 본문의 보고도 걷는다
    if (!active) return
    setLoading(true); setReport(null); setProblem(null)
    settled(selected).then(() => (my === sequence.current ? api.inboxReport(selected) : null)).then(async (doc) => {
      if (!doc || my !== sequence.current) return                       // 차례가 왔을 때 이미 지난 열기다 - 조회하지 않았다
      const results = await Promise.allSettled((doc.actions || []).map((a) => api.taskDetail(a.task_id)))
      if (my !== sequence.current) return
      eligible.current = doc?.state === 'unread' ? my : 0
      setReport(doc)
      setActionTasks(results.map((r, i) => r.status === 'fulfilled' ? r.value : { id: doc.actions[i].task_id, status: 'Unavailable' }))
    }).catch((e) => { if (my === sequence.current) setProblem({ error: e, doing: 'open the report' }) })
      .finally(() => { if (my === sequence.current) setLoading(false) })
    return () => { sequence.current += 1 }
  }, [active, selected])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const el = topRef.current
    if (!active || !report || report.state !== 'unread' || !el) return undefined
    const id = report.id
    const opening = sequence.current
    if (eligible.current !== opening) return undefined
    let shown = false
    const mark = () => {
      if (eligible.current !== opening || !shown || document.visibilityState !== 'visible') return
      if (!routeOpen('POST', `/api/inbox/reports/${encodeURIComponent(id)}/state`)) return
      eligible.current = 0
      write(id, () => api.reportState(id, 'read', { ifState: 'unread' }))
        .then(changed, () => { /* 읽음 표시는 덤이다 - 실패해도 보고는 그대로 보인다 */ })
    }
    const io = typeof IntersectionObserver === 'function'
      ? new IntersectionObserver((entries) => { shown = entries.some((e) => e.isIntersecting && e.intersectionRect.height >= 24); mark() },
        { threshold: [0, 0.25, 0.5, 0.75, 1] })
      : null
    if (io) io.observe(el)
    else { shown = true; mark() }
    document.addEventListener('visibilitychange', mark)
    return () => { io?.disconnect(); document.removeEventListener('visibilitychange', mark) }
  }, [active, report])  // eslint-disable-line react-hooks/exhaustive-deps
  const showPreview = async (suggestion) => {
    setProblem(null)
    const id = report.id
    const my = sequence.current
    try {
      const draft = await api.delegationPreview(id, suggestion)
      if (my === sequence.current) setPreview({ draft, suggestion, id })
    } catch (e) { if (my === sequence.current) setProblem({ error: e, doing: 'prepare the delegation' }) }
  }
  const tasks = actionTasks.map((t) => live.tasks.find((row) => row.id === t.id) || t)
  const agent = live.agents.find((a) => a.id === report?.personal_agent)
  // 승인을 기다리는 팀 실행 요청(D472)은 접힌 Task 목록이 아니라 위쪽 카드로 둔다. 시작 전 목록에서 가져오므로 최근 200건 상한에 걸리지 않고, 같은 Task 가 두 번 그려지지 않게 일반 목록에서 뺀다.
  // 일반 목록의 총수에서는 **전체** 대기 요청 수(시작 전 목록 응답의 `run_requests`)를 뺀다 - 오래된 요청이 일반 목록의 최근 200건 밖에 있어도 겹쳐 세지 않는다.
  // 시작 승인을 기다리는 바깥 일(`Tasks to approve`)도 같은 까닭으로 카드로 두고 일반 목록 · 총수에서 뺀다 - 일반 목록이 그 Task 를 늦게 읽었어도 다시 그리지 않는다.
  const runRequests = live.requested.filter(isRunRequest)
  const waitingIds = new Set([...runRequests, ...startTasks].map((t) => t.id))
  const otherTasks = live.tasks.filter((t) => !waitingIds.has(t.id) && !isStartApproval(t))
  const runRequestTotal = Math.max(live.runRequestTotal, runRequests.length)
  // Inbox 는 사람이 할 일만 든다(D590) - 아직 시작하지 않은 Task(시작이 거절됐거나 옛 대기)만 `Tasks` 목록에 그리고, 처리한 Task 는 `Handled` 줄로 줄인다.
  // 그 뒤의 진행 · 결과는 Tasks 의 상세에서 이어진다(`Open in Tasks`)
  // 이미 허락했고 바쁜 PC 에 자리가 나기를 기다리는 일(`requested` 인데 승인은 `approved`)도 사람이 할 일이 없으므로 처리한 쪽이다
  const undecided = (t) => t.status === 'requested' && t.approval?.state !== 'approved'
  const pendingTasks = otherTasks.filter(undecided)
  const handledTasks = otherTasks.filter((t) => !undecided(t))
  const otherTotal = pendingTasks.length
  // 비용 승인(대기 · 시작 전 · 대화 예산)이 하나라도 있으면 빈 화면이 아니다 - 구역은 맨 위에 선다
  const cost = costBuckets(spend.approvals)
  const costShown = cost.pending.length + cost.waiting.length + cost.budgets.length > 0
  const hardStopShown = hardStopRows(hardStops.rows).length > 0
  const verificationBaselineShown = verificationBaselineRows(verificationBaselines.rows).length > 0
  const wakeShown = wakeCardRows(wake.alerts).length > 0
  const takeoverShown = takeoverCounts(takeovers) > 0
  const waiting = Boolean(agentRows.length || pendingTasks.length || runRequests.length || runRequestTotal || startTasks.length || costShown || hardStopShown || verificationBaselineShown || wakeShown || chatWaits || appRequests.length || runHandoffs.length || takeoverShown || designPlans.rows.length || designPlans.changes?.length || orgMessages.rows.length || memoryRequests.rows.length)
  const shownReport = selected ? report : null
  const loadingReport = !!selected && loading
  const detailEmpty = !loadingReport && !shownReport && !waiting && !handledTasks.length
  const latest = live.reports[0]
  const late = live.overdue.map((d) => `${d.name || humanizeId(d.personal_agent)} · ${d.title || humanizeId(d.duty)}`)
  const shownProblem = problem || (live.error ? { error: live.error, doing: 'load the inbox' } : null)
  // 지금 화면에 승인 카드가 선 Task 의 id - 앱의 시작 승인 창은 이 일들에 대해서만 물러선다. 코드를 읽는 중 · 목록을 읽는 중 · 화면이 넘어진 판(사라진다)에는 카드가 없고,
  // 승인 창의 차례에는 들었지만 이 화면의 목록이 아직 못 읽은 일도 여기에 없다. 목록 읽기가 실패한 동안(`live.error` - 남은 카드가 낡았을 수 있다)은 하나도 알리지 않는다.
  // 그리기 전에 알린다(layout 효과) - 카드와 창이 한 번 겹쳐 보이지 않게
  const cardIds = active && live.loaded && !live.error ? [...runRequests, ...startTasks].map((t) => t.id).join(' ') : ''
  useLayoutEffect(() => {
    if (!cardIds || !onApprovalsShown) return undefined
    onApprovalsShown(cardIds.split(' '))
    return () => onApprovalsShown(NO_IDS)
  }, [cardIds, onApprovalsShown])
  return <div className="canvas h-full" data-testid="inbox-tab" data-embedded={embedded ? 'true' : undefined}
    data-active={embedded ? String(active === true) : undefined}>
    {!embedded && <header className="pane-header">
      <h1 className="pane-title flex-1">Inbox</h1>
      <IconButton label="Refresh inbox" title="Refresh inbox" icon={IconRefresh} onClick={() => { refreshInbox(true); wake.reload(true); onSelect(null); setReport(null) }} />
    </header>}
    {late.length > 0 && <Notice surface="strip" tone="warn" testId="overdue-reports"
      title={late.length === 1 ? `Overdue report: ${late[0]}` : `${late.length} overdue reports`}
      action={late.length > 1 ? { label: lateOpen ? 'Hide' : 'Show', onClick: () => setLateOpen((on) => !on) } : null}>
      {late.length > 1 && lateOpen && late.join(', ')}
    </Notice>}
    {shownProblem && <ErrorNote className="px-5 py-2" error={errorText(shownProblem.error, { doing: shownProblem.doing })} testId="inbox-error" />}
    {!live.loaded ? <SkeletonLines rows={4} className="p-5 max-w-xl" label="Loading inbox" testId="inbox-loading" /> :
      <div className="flex-1 min-h-0 flex">
        {/* 엔진 페이지 안(embedded)에는 머리가 없다 - 거름 줄이 엔진의 머리 줄에 붙지 않게 Tasks 의 첫 줄과 같은 여백(pt-3)을 둔다 */}
        {(latest || live.state) && <InboxReportList active={active} selected={selected} onSelect={(id) => { onSelect(id); toTop() }} className={`w-80 max-w-[40%] shrink-0 border-r border-line${embedded ? ' pt-3' : ''}`} />}
        <div ref={columnRef} className="flex-1 min-w-0 overflow-y-auto p-5 space-y-6 *:mx-auto *:max-w-[var(--content-w)]">
          {(loadingReport || shownReport) && <div className={waiting ? 'space-y-4 border-b border-line pb-6' : undefined}>
            {waiting && <button type="button" className="link-btn inline-flex items-center gap-1 text-sm" onClick={() => onSelect(null)} data-testid="inbox-back">
              <IconArrowLeft size={14} />Back to requests</button>}
            {loadingReport ? <p role="status" className="text-sm text-mut">Loading report…</p> :
              <div className="relative">
                <span ref={topRef} aria-hidden="true" data-testid="report-read-mark" className="pointer-events-none absolute inset-x-0 top-0 h-12" />
                <ReportDetail key={shownReport.id} report={shownReport} agent={agent} tasks={tasks} onChanged={changed} onPreview={showPreview} onOpenRun={onOpenRun}
                  onOpenReport={(id) => { onSelect(id); toTop() }} write={(fn, kind) => write(shownReport.id, fn, kind)} />
              </div>}
          </div>}
          <CostApprovals approvals={spend.approvals} daily={spend.daily} error={spend.error} agents={live.agents} active={active} />
          <HardStopApprovals rows={hardStops.rows} error={hardStops.error} active={active} />
          <VerificationBaselineApprovals rows={verificationBaselines.rows} error={verificationBaselines.error} />
          <BotChats rows={botChats.rows} error={botChats.error} onChanged={botChats.reload} />
          <WakeCards alerts={wake.alerts} error={wake.error} onChanged={wake.reload} />
          <AgentsWaiting rows={agentRows} onOpenRun={onOpenRun} engineError={engineRequests.error} />
          <HandoffTakeoverCards alerts={takeovers.alerts} proposals={takeovers.proposals} agents={live.agents} error={takeovers.error} />
          {MemoryRequests && <MemoryRequests rows={memoryRequests.rows} error={memoryRequests.error} onOpenRun={onOpenRun} />}
          {OrgMessages && <OrgMessages rows={orgMessages.rows} error={orgMessages.error} onOpenChat={onOpenChat} />}
          {(runRequests.length > 0 || runRequestTotal > 0) && <RunRequestList tasks={runRequests} total={runRequestTotal} agents={live.agents} active={active} onOpenTeam={onOpenTeam} />}
          {startTasks.length > 0 && <StartApprovalList tasks={startTasks} active={active} />}
          {appRequests.length > 0 && <InboxConnectCards rows={appRequests} agents={live.agents} />}
          {runHandoffs.length > 0 && <InboxHandoffCards rows={runHandoffs} onOpenRun={onOpenRun} onOpenChat={onOpenChat} />}
          {DesignPlans && <DesignPlans rows={designPlans.rows} error={designPlans.error} />}
          {!!pendingTasks.length && <RequestedTasks tasks={pendingTasks} total={otherTotal} agents={live.agents} onOpenRun={onOpenRun} />}
          {!!handledTasks.length && <HandledTasks tasks={handledTasks} agents={live.agents} />}
          {detailEmpty && (latest || !live.state) && <EmptyState className="h-full" title={latest ? 'Select a report' : 'No reports yet'} icon={IconInbox} testId="inbox-empty-detail"
            action={latest ? <button type="button" className="btn-secondary" onClick={() => onSelect(latest.id)}>Open latest</button>
              : <button type="button" className="btn-secondary" onClick={() => { refreshInbox(true); wake.reload(true) }}>Refresh inbox</button>} />}
        </div>
      </div>}
    {active && preview && <DelegationModal preview={preview.draft} reportId={preview.id} suggestion={preview.suggestion}
      write={(fn, kind) => write(preview.id, fn, kind)}
      onClose={() => setPreview(null)} onDelegated={({ report: doc, task }) => {
        changed(doc); setActionTasks((prev) => [...prev.filter((t) => t.id !== task.id), task]); setPreview(null)
      }} />}
  </div>
}
