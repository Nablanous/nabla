// Inbox 의 보고 목록 - 거름(All reports · 상태) · 보고 줄 · 빈 목록 · 최근 몇 건만 보인다는 안내. Inbox 본문의 왼쪽 칸이다(D571 · D654 - 대화 기록 판의 Inbox 탭은
// 그 판과 함께 걷었다). 고른 보고는 부르는 쪽(App)이 쥔다. 보고가 하나도 없으면 Inbox 가 이 칸을 세우지 않으므로 빈 목록은 거른 결과가 없을 때뿐이다.
import { useLayoutEffect, useRef } from 'react'
import { createFocusHold } from '../../lib/focusHold.js'
import { REPORT_STATES, reportStateWord } from '../../lib/inboxCopy.js'
import { filterInboxReports, useLiveInbox } from '../../lib/liveData.js'
import EmptyState from '../EmptyState.jsx'
import { SkeletonLines } from '../Skeleton.jsx'
import { IconInbox } from '../icons.jsx'
import ReportRow from './ReportRow.jsx'

// 목록이 자리를 옮길 때(Ctrl+B 로 판을 펴고 접을 때) 키보드 포커스를 잇는다. 포커스를 쥔 쪽이 사라지면 브라우저는 포커스를 body 로 떨어뜨린다 - 그래서 사라지는 쪽이
// 쥐고 있던 자리(거름 · 그 보고 줄 · 빈 목록의 단추)를 적고, 새로 선 쪽이 같은 자리에 포커스를 준다. 보통은 두 자리가 같은 커밋에서 바뀐다 - React 는 사라지는 쪽의
// 레이아웃 정리를 DOM 이 붙어 있는 동안 먼저 부르고 새 쪽의 레이아웃 효과를 그 뒤에 부른다. 받을 쪽이 늦게 서면(첫 Inbox 방문에 본문 모듈을 아직 읽는 중) 그 목록이
// 설 때까지 적은 자리를 쥐되(`lib/focusHold.js`), 사람이 다음 키를 누르거나 화면을 누르면(새로 고른 포커스다) 또는 10초가 지나면 버린다 - Ctrl/⌘ N 으로 Chat 에
// 갔다가 Inbox 탭을 누를 때 앞 자리가 그 탭의 포커스를 뺏지 않게(#400 Codex P2 둘). 꾹 누른 Ctrl/⌘ B 의 자동 반복은 버리지 않는다(#402 Codex P2)
const ROW_AT = '[data-report-id]'
const held = createFocusHold()
const takers = new Set()

function spotOf(root, el) {
  if (!root || !(el instanceof Element) || !root.contains(el)) return null
  if (el.matches('select')) return { kind: 'filter' }
  const row = el.closest(ROW_AT)
  return row ? { kind: 'row', id: row.getAttribute('data-report-id') } : { kind: 'other' }
}

function focusSpot(root, spot) {
  if (!root || !root.isConnected) return
  const rows = [...root.querySelectorAll(ROW_AT)]
  const same = spot.kind === 'row' && rows.find((r) => r.getAttribute('data-report-id') === spot.id)
  const target = spot.kind === 'filter' ? root.querySelector('select')
    : same || rows.find((r) => r.getAttribute('aria-pressed') === 'true') || rows[0]
      || root.querySelector('[data-testid="inbox-empty-reports"] button') || root.querySelector('select')
  target?.focus()
}

export default function InboxReportList({ active = true, selected = null, onSelect, className = '', testId }) {
  const live = useLiveInbox(active)
  // 거름을 바꾸면 고른 보고를 놓는다 - 걸러진 목록에 없을 수 있다
  const filter = (state) => { filterInboxReports(state); onSelect(null) }
  const rootRef = useRef(null)
  useLayoutEffect(() => {
    const root = rootRef.current
    const take = (spot) => focusSpot(root, spot)
    const waiting = held.claim()
    if (waiting) take(waiting)
    takers.add(take)
    return () => {
      takers.delete(take)
      const spot = spotOf(root, document.activeElement)
      if (!spot) return
      const [other] = takers
      if (other) other(spot)
      else held.hold(spot)
    }
  }, [])
  return (
    <section ref={rootRef} aria-label="Reports" data-testid={testId} className={`flex min-h-0 flex-col ${className}`}>
      <label className="flex items-center px-3 pb-2">
        <span className="sr-only">Filter reports</span>
        <select className="input min-w-0 flex-1" value={live.state} onChange={(e) => filter(e.target.value)}>
          <option value="">All reports</option>{REPORT_STATES.map((s) => <option key={s} value={s}>{reportStateWord(s)}</option>)}
        </select>
      </label>
      <div className="flex-1 space-y-0.5 overflow-y-auto px-2 pb-2">
        {!live.loaded ? <SkeletonLines rows={4} className="p-3" label="Loading reports" testId="inbox-reports-loading" /> :
          !live.reports.length ? <EmptyState title={`No ${reportStateWord(live.state).toLowerCase()} reports`} icon={IconInbox} testId="inbox-empty-reports"
            action={<button type="button" className="btn-secondary" onClick={() => filter('')}>Show all reports</button>} /> :
            live.reports.map((row) => <ReportRow key={row.id} row={row} person={live.agents.find((a) => a.id === row.personal_agent) || null}
              selected={selected === row.id} onSelect={() => onSelect(row.id)} />)}
        {live.total > live.reports.length && <p className="p-3 text-xs text-mut">Showing the latest {live.reports.length} of {live.total} reports.</p>}
      </div>
    </section>
  )
}
