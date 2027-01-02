import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { api } from '../api.js'
import { openEnvironmentInChat } from '../features/engine-chat/engineStatus.js'
import { errorText } from '../lib/errorText.js'
import { humanizeId } from '../lib/format.js'
import { refreshInbox, useLiveInbox } from '../lib/liveData.js'
import { Shown } from '../lib/paneShown.js'
import { routeOpen } from '../lib/routeGate.js'
import EmptyState from '../components/EmptyState.jsx'
import IconButton from '../components/IconButton.jsx'
import Notice from '../components/Notice.jsx'
import { SkeletonLines } from '../components/Skeleton.jsx'
import { IconInbox, IconRefresh } from '../components/icons.jsx'
import DelegationModal from '../components/inbox/DelegationModal.jsx'
import ErrorNote, { KeepCard } from '../components/inbox/ErrorNote.jsx'
import InboxList from '../components/inbox/InboxList.jsx'
import ReportDetail from '../components/inbox/ReportDetail.jsx'
import { RequestCard, useRequests } from '../components/inbox/Requests.jsx'
import { Button } from '../components/ui/index.js'

// Inbox(D900) - 왼쪽은 사람의 답을 기다리는 것과 보낸 이마다 한 줄인 소식, 오른쪽은 고른 것 하나다. 답할 것이 있으면 그 첫 카드가 먼저 선다.
// selected · onSelect(id | null) - 고른 보고(App 이 쥔다, D571). 고른 요청은 이 화면이 쥔다
// embedded - 런타임의 `/nabla/inbox` 페이지 안의 보기다(D660 5, features/chat/ChatViews.jsx): 머리(제목 · Refresh)가 없다 - 런타임 페이지의 머리 줄이 그 자리다.
// 나머지는 같다. 전체 화면(런타임이 서지 않은 판)의 머리는 런타임의 머리 줄과 같은 52px 다(D662 3)
// 열기의 조회가 그 보고의 앞선 쓰기를 기다리는 상한(D600) - 멈춘 쓰기가 그 보고를 계속 막지 않는다
const OPEN_WAIT_MS = 15000
// 답한 카드의 자리에 다음 카드가 저절로 올라온 동안 - 한 자리를 두 번 누른 사람이 다음 것까지 승인하지 않는다
const NEXT_CARD_MS = 700
const NO_IDS = Object.freeze([])

export default function Inbox({ active, selected = null, onSelect, onOpenRun, onOpenTeam, onOpenChat, onApprovalsShown = null, embedded = false }) {
  const live = useLiveInbox(active)
  const requests = useRequests(active, live)
  const [chosen, setChosen] = useState('')           // 고른 요청의 열쇠
  const [settling, setSettling] = useState(false)    // 다음 카드가 방금 올라왔다
  const [refused, setRefused] = useState(null)       // 답이 받아들여지지 않은 요청의 줄 - 목록에서 빠져도 까닭과 함께 선다
  const [from, setFrom] = useState('')               // 연 소식을 보낸 이 - 앞선 소식을 열어도 그 이의 줄이 고른 줄이다
  const [report, setReport] = useState(null)
  const [actionTasks, setActionTasks] = useState([])
  const [preview, setPreview] = useState(null)
  const [problem, setProblem] = useState(null)       // 이 화면이 낸 오류 `{ error, doing }` - 보고 열기 · 위임 미리보기
  const [loading, setLoading] = useState(false)
  const sequence = useRef(0)
  // 다른 보고를 고르면 앞 보고의 위임 미리보기는 닫힌다
  useEffect(() => { setPreview(null) }, [selected])
  // 고른 요청 - 답해서 목록에서 빠지면 맨 앞의 것이 그 자리에 선다. 이미 서 있는 카드는 새것이 와도 밀려나지 않는다
  const current = [...requests.rows, ...requests.quiet, ...(refused ? [refused] : [])].find(({ key }) => key === chosen)
    || (live.loaded && requests.rows.find((row) => row.open)) || null
  if ((current?.key || '') !== chosen) {
    setChosen(current?.key || '')
    setSettling(Boolean(chosen && current))
  }
  useEffect(() => {
    if (!settling) return undefined
    const timer = setTimeout(() => setSettling(false), NEXT_CARD_MS)
    return () => clearTimeout(timer)
  }, [settling, chosen])
  const standing = useRef(null)
  useLayoutEffect(() => { standing.current = current })
  const keep = useCallback(() => { setRefused(standing.current); return () => setRefused(null) }, [])
  useEffect(() => { if (!active) setRefused(null) }, [active])
  // 연 보고의 내용이 실제로 보이면 곧바로 읽음으로 둔다(D600). Inbox 에 들어온 것만으로는 아무것도 바꾸지 않는다 - 고른 보고의 맨 위(48px 띠, `topRef`)가 절반 넘게 화면에
  // 들어와 창이 보일 때만이다(보고가 아무리 길어도 맨 위만 잰다). 그 길이 이 세션에 닫혀 있으면 부르지 않는다(보고는 이 PC 주인의 것이다).
  // 사슬(`write`) - 보고마다 읽음 · 메모 · 위임을 하나씩 차례대로 보낸다. 서버가 받는 차례와 답의 차례가 같아 답 문서를 그대로 얹어도 늘 최신이고, 한 보고의 긴 쓰기(PIN 을
  // 기다리는 위임 같은)가 다른 보고를 막지 않는다. 끝난 사슬은 지운다.
  // 자격(`eligible`) - 그 열기(`sequence`)에서 받은 문서가 안 읽음이었다. 자동 읽음은 그 열기에 한 번이고, 앞 열기의 읽음이 실패했으면 다시 연 조회가 안 읽음을 받아 다시 자격이 된다.
  // 자동 읽음은 조건부 저장(`{state: 'read', if_state: 'unread'}`)이라 그사이 다른 창이 상태를 바꿨으면 서버가 덮어쓰지 않고 지금 상태를 돌려준다(UI-3).
  // 열기의 조회(`settled`)는 그 보고의 앞선 쓰기가 끝나기를 기다리되 상한(`OPEN_WAIT_MS`)이 있고 쓰기 사슬에 들지 않는다 - 멈춘 쓰기가 그 보고를 계속 `Loading report…` 에 묶지
  // 않으면서도, 뒤의 쓰기는 늘 앞의 쓰기를 기다려 차례가 깨지지 않는다. 답은 그 보고가 열려 있을 때만 본문에 얹는다. 읽음의 실패는 조용히 둔다
  const topRef = useRef(null)
  const columnRef = useRef(null)
  const openKey = selected || current?.key
  const toTop = () => { columnRef.current?.scrollTo(0, 0) }      // scrollTo 의 값(새 Chromium 은 Promise)이 효과의 정리로 새지 않게
  useLayoutEffect(toTop, [openKey])
  const [lateOpen, setLateOpen] = useState(false)
  const writes = useRef(new Map())       // 보고 id → 그 보고 사슬의 끝
  const eligible = useRef(0)
  const write = (id, fn) => {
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
    setReport((cur) => (cur && doc && cur.id === doc.id ? { ...doc, sender: cur.sender } : cur))     // 쓰기의 답에는 보낸 이가 없다
    refreshInbox(true)
  }
  useEffect(() => {
    const my = ++sequence.current
    if (!selected) { setReport(null); setLoading(false); return }
    if (!active) return
    setLoading(true); setReport(null); setProblem(null)
    settled(selected).then(() => (my === sequence.current ? api.inboxReport(selected) : null)).then(async (doc) => {
      if (!doc || my !== sequence.current) return                       // 차례가 왔을 때 이미 지난 열기다
      const results = await Promise.allSettled((doc.actions || []).map((a) => api.taskDetail(a.task_id)))
      if (my !== sequence.current) return
      eligible.current = doc.state === 'unread' ? my : 0
      setReport(doc)
      setFrom(doc.sender.id)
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
  const shownReport = selected ? report : null
  const latest = live.reports[0]
  const late = live.overdue.map((d) => `${d.name || humanizeId(d.personal_agent)} · ${d.title || humanizeId(d.duty)}`)
  const shownProblem = problem || (live.error || requests.workError ? { error: live.error || requests.workError, doing: 'load the inbox' } : null)
  // 지금 이 화면의 목록에 승인할 줄이 선 Task 의 id - 앱의 시작 승인 창은 이 일들에 대해서만 물러선다. 코드를 읽는 중 · 목록을 읽는 중 · 화면이 넘어진 판(사라진다)에는 줄이 없고,
  // 승인 창의 차례에는 들었지만 이 화면의 목록이 아직 못 읽은 일도 여기에 없다. 목록 읽기가 실패한 동안(`live.error` - 남은 줄이 낡았을 수 있다)은 하나도 알리지 않는다.
  // 그리기 전에 알린다(layout 효과) - 줄과 창이 한 번 겹쳐 보이지 않게
  const cardIds = active && live.loaded && !live.error ? requests.approvals.join(' ') : ''
  useLayoutEffect(() => {
    if (!cardIds || !onApprovalsShown) return undefined
    onApprovalsShown(cardIds.split(' '))
    return () => onApprovalsShown(NO_IDS)
  }, [cardIds, onApprovalsShown])
  const refresh = () => { refreshInbox(true); requests.reload() }
  const openReport = (id) => { onSelect(id); toTop() }
  const openRequest = (key) => {
    const picked = requests.rows.find((row) => row.key === key)
    if ((picked?.kind === 'awayCard' || picked?.kind === 'awayRequest') && picked.item?.environmentId && picked.item?.threadId) {
      openEnvironmentInChat(picked.item.environmentId, { label: picked.item.computer, threadId: picked.item.threadId })
    }
    setChosen(key); setSettling(false); setProblem(null); onSelect(null); toTop()
  }
  return <div className="canvas h-full" data-testid="inbox-tab" data-embedded={embedded ? 'true' : undefined}
    data-active={embedded ? String(active === true) : undefined}>
    {!embedded && <header className="pane-header">
      <h1 className="pane-title flex-1">Inbox</h1>
      <IconButton label="Refresh inbox" title="Refresh inbox" icon={IconRefresh} onClick={refresh} />
    </header>}
    {late.length > 0 && <Notice surface="strip" tone="warn" testId="overdue-reports"
      title={late.length === 1 ? `Overdue report: ${late[0]}` : `${late.length} overdue reports`}
      action={late.length > 1 ? { label: lateOpen ? 'Hide' : 'Show', onClick: () => setLateOpen((on) => !on) } : null}>
      {late.length > 1 && lateOpen && late.join(', ')}
    </Notice>}
    {shownProblem && <ErrorNote className="px-5 py-2" error={errorText(shownProblem.error, { doing: shownProblem.doing })} testId="inbox-error" />}
    {!live.loaded ? <SkeletonLines rows={4} className="p-5 max-w-xl" label="Loading inbox" testId="inbox-loading" /> :
      <div className="flex-1 min-h-0 flex flex-col sm:flex-row">
        {(latest || current || requests.runs.total > 0 || requests.quiet.some(({ count }) => count > 0) || requests.awayNotes?.length > 0) && <InboxList requests={requests} news={live.reports} agents={live.agents}
          current={selected ? '' : current?.key} sender={selected ? from : ''} onRequest={openRequest} onNews={(row) => { setFrom(row.sender.id); openReport(row.id) }} active={active}
          className="w-full max-h-[38%] shrink-0 border-b border-line sm:w-80 sm:max-w-[40%] sm:max-h-none sm:border-b-0 sm:border-r" />}
        <div ref={columnRef} className="flex-1 min-w-0 overflow-y-auto p-3 sm:p-5 *:mx-auto *:max-w-[var(--content-w)]">
          {selected && loading && <p role="status" className="text-sm text-mut">Loading report…</p>}
          {shownReport && !loading && <div className="relative">
            <span ref={topRef} aria-hidden="true" data-testid="report-read-mark" className="pointer-events-none absolute inset-x-0 top-0 h-12" />
            <ReportDetail key={shownReport.id} report={shownReport} agent={agent} tasks={tasks} onChanged={changed} onPreview={showPreview} onOpenRun={onOpenRun}
              onOpenReport={openReport} write={(fn) => write(shownReport.id, fn)} />
          </div>}
          {/* 소식을 읽는 동안에도 카드는 숨기만 한다 - 열어 둔 창과 답한 뒤의 한 줄이 사라지지 않는다 */}
          <div hidden={!!selected} inert={settling} className="space-y-6" data-testid="inbox-request">
            <Shown when={!selected}><KeepCard value={keep}>
              <RequestCard requests={requests} current={current} active={active && !selected} agents={live.agents} onOpenRun={onOpenRun} onOpenTeam={onOpenTeam} onOpenChat={onOpenChat} />
            </KeepCard></Shown>
          </div>
          {!selected && !current && requests.settled && <EmptyState className="h-full" title="Nothing needs you" icon={IconInbox} testId="inbox-empty-detail"
            action={latest ? <Button onClick={() => { setFrom(latest.sender.id); openReport(latest.id) }}>Open latest</Button> : <Button onClick={refresh}>Refresh inbox</Button>} />}
        </div>
      </div>}
    {active && preview && <DelegationModal preview={preview.draft} reportId={preview.id} suggestion={preview.suggestion}
      write={(fn) => write(preview.id, fn)}
      onClose={() => setPreview(null)} onDelegated={({ report: doc, task }) => {
        changed(doc); setActionTasks((prev) => [...prev.filter((t) => t.id !== task.id), task]); setPreview(null)
      }} />}
  </div>
}
