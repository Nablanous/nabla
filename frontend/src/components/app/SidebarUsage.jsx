// 상류 고지 — Orca (https://github.com/stablyai/orca), MIT License, Copyright (c) 2026 Lovecast Inc.
// 가져온 상류 파일(아래 `useResetClock`) · 커밋 · 라이선스 전문은 THIRD_PARTY_LICENSES.md 의 Orca 절에 있고, 이 파일은 NOTICE 에도 적혀 있다.
//
// 레일의 사용률 항목(ux08-sidebar-usage · app-frame · D576) — 구독 한도를 어느 탭에서나 레일 아래에 고리 하나(줄이 있는 계정 전부의 used % 평균)로 보이고, 누르면 큰 사용량 창(`features/usage/UsageDialog.jsx`, D724)을 연다.
// 고리 바로 위의 작은 화살표는 계정 줄을 여닫는다(처음은 접힘): 펼치면 구독 계정마다 칸 하나가 고리 위로 세로로 서고, 칸은 가운데의 서비스 로고를 그 계정의 used % 고리가
// 두른다. 칸은 누르는 단추가 아니라 그림이다 - 포인터를 올리면 툴팁이 계정 이름 · 사용량 · 리셋까지 남은 시간을 말하고, 화면 읽기 프로그램은 칸의 이름으로 듣는다.
// 쟁반에는 글자가 하나도 없다(D703 - 옛 고리 밑 메일 · 이름표 줄, D576 9 의 예외를 걷었다). 메일은 레일 · 툴팁 · 사용량 창 어디에도 없다 - 바깥 표면이다.
// 계정이 여섯(`STRIP_VISIBLE`)을 넘으면 쟁반은 여섯째 칸의 아래 끝에서 서고 나머지 칸은 쟁반 안에서만 스크롤한다(owner 요청, 2026-11-06 - D576 보강) -
// 계정이 늘어도 아래 묶음이 그만큼 자라 주 탭 영역을 밀어내지 않는다. 칸 · 창의 계정 줄 · 고리 평균은 에이전트(자격 폴더)가 아니라 구독 계정마다 하나다
// (`usageBar.subscriptionRows` - 같은 벤더 · 같은 메일의 폴더를 한 행으로 묶고, 함께 쓰는 에이전트가 둘 이상이면 툴팁과 창이 `Shared by …` 로 말한다).
//
// 계정 하나의 퍼센트는 지금 쓸 수 있는 버킷의 것이다(`usageBar.usableNow`, D198: 다 찬 범위 버킷(Cursor 의 API 풀 같은)은 접고 남은 버킷 중 가장 빡빡한 것을 보인다.
// 전부 막혔으면 100 이고 다시 쓸 수 있는 때는 창이 말한다). 레일 고리는 그 평균이고 빨강은 계정이 모두 위험일 때만이다(`railStatus.usageRing` - 한 계정만 차면 빨갛지 않다).
// 계정마다의 퍼센트는 툴팁 둘째 줄(`Average 24% · Claude 34% · Codex 13%` - 퍼센트가 있는 것만 최악순 최대 넷 + `+N more`)과 펼친 계정 줄에 있다. 마지막 읽기 뒤에 한도가 리셋된 계정은 줄이 아니다 - 옛 퍼센트는 지금 값이 아니라서 고리에 오르지 않고 창에는 `--` 와 마지막 읽기의 나이가 선다.
// 읽기는 서버 캐시만 거친다(`?cached=1` — lib/liveData.js 의 `useLiveUsage`) — 원격 조회의 주체는 서버 warm_usage 라 화면은 호출을 늘리지 않는다. 퍼센트와 막대는 항상 사용량("used %")을 보이고 색도 사용량 기준이다.
//
// ⚠️ 판 줄 · 업데이트 자리는 없다 — 레일의 업데이트 항목과 Settings 의 `Version & updates` 는 별도 데스크탑 작업의 것이다.
//
// 아래 `useResetClock` 은 Orca(MIT)의 `src/renderer/src/hooks/useResetCountdownClock.ts` 를 다시 쓴 것이다 — 출처 · 커밋 · 전문은
// 레포 루트 THIRD_PARTY_LICENSES.md 의 새 커밋 소절. 초 단위 인터벌 없이 다음 라벨 경계 바로 뒤에 한 번만 깨어난다.
import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react'
import HarnessLogo from '../HarnessLogo.jsx'
import { IconChevronDown } from '../icons.jsx'
import { occludesWebView } from '../../features/browser/browserBridge.js'
import UsageDialog from '../../features/usage/UsageDialog.jsx'
import { useLiveUsage } from '../../lib/liveData.js'
import {
  accountRing, accountStrip, accountTip, ringArc, ringDash, ringLength, usageLabel, usageNote, usageRing, usageTip, USAGE_RING_GAP, USAGE_RING_R,
} from '../../lib/railStatus.js'
import { usePopoverItem } from '../../lib/usePopoverItem.js'
import { accountRows, accountsOf, resetCountdownNextTickDelay, resetMs, subscriptionRows, windowsOf } from '../../lib/usageBar.js'
import RailItem from './RailItem.jsx'
import RailTooltip, { useRailTooltip, useRailTooltipBlock } from './RailTooltip.jsx'

const POPOVER_ID = 'usage-popover'
const STRIP_ID = 'usage-strip'
// 펼친 계정 줄이 스크롤 없이 보이는 칸 수 - 이보다 많으면 쟁반이 이 칸의 아래 끝에서 서고 나머지는 쟁반 안에서 스크롤한다(높이는 `.rail-tray-scroll` 의 상수)
const STRIP_VISIBLE = 6
const RING_C = ringLength(USAGE_RING_R)
// 계정 칸 고리의 호 색 - 계정 자신의 단계다. 평소의 호는 레일의 고리처럼 무채색이다(D769)
const ARC_TONE = { normal: 'text-ink', warning: 'text-warn', critical: 'text-err', stale: 'text-dim' }
// 레일 사용률 고리의 호 색(D712) - 무채색 진행 고리다(밝은 판은 짙은 회색 호, 어두운 판은 밝은 호가 옅은 트랙 위에 선다). 경고 단계도 같은 색이고
// 계정이 모두 위험일 때만 빨갛다 - 가운데 숫자가 없어 그것이 한눈에 보이는 유일한 위험 신호다. 묵은 값은 dim
const RAIL_ARC_TONE = { normal: 'text-ink', warning: 'text-ink', critical: 'text-err', stale: 'text-dim' }

/** 다음 카운트다운 라벨이 바뀔 때만 깨어나는 시계 — 값은 `now`(ms). 리셋 시각 집합이 바뀌면 바로 한 번 갱신한다. */
function useResetClock(resetTimes) {
  const [now, setNow] = useState(() => Date.now())
  const key = useMemo(() => resetTimes.filter((t) => typeof t === 'number' && Number.isFinite(t)).sort((a, b) => a - b).join('|'), [resetTimes])
  const times = useMemo(() => (key ? key.split('|').map(Number) : []), [key])
  const prevKey = useRef(key)
  useLayoutEffect(() => {
    if (prevKey.current === key) return
    prevKey.current = key
    setNow(Date.now())
  }, [key])
  useEffect(() => {
    const delay = resetCountdownNextTickDelay(now, times)
    if (delay === null) return undefined
    const t = setTimeout(() => setNow(Date.now()), delay)
    return () => clearTimeout(t)
  }, [now, times])
  return now
}

/** 보이는 동안 1분마다 `now` 를 다시 읽는 거친 시계 — 묵은 값의 나이("묵음" 표시)는 카운트다운이 깨울 때나 새 읽기가 올 때만 다시
 *  계산되면 `resets_at` 가진 창이 없고 읽기가 계속 실패하는 동안 5분이 지나도 안 넘어간다. 숨으면 멈추고 다시 보이면 바로 한 번 읽는다.
 *  초 단위 인터벌은 두지 않는다. */
function useMinuteClock() {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    let id = null
    const stop = () => { if (id !== null) { clearInterval(id); id = null } }
    const apply = () => {
      if (document.visibilityState === 'visible') {
        setNow(Date.now())
        if (id === null) id = setInterval(() => setNow(Date.now()), 60_000)
      } else stop()
    }
    apply()
    document.addEventListener('visibilitychange', apply)
    return () => { document.removeEventListener('visibilitychange', apply); stop() }
  }, [])
  return now
}

/** 고리의 원 둘 - 트랙과 `stroke-dasharray` 호(26px 칸, 선 2px - D703). 0 은 호를 안 그리고 100 은 대시 없는 닫힌 원이다(호 길이는 lib/railStatus.js 의 `ringArc`),
 *  값이 없으면 트랙만 둔다. 레일 고리와 계정 칸이 같이 쓰고 호 색 표(`tones`)만 다르다. */
function RingArcs({ ring, tones = ARC_TONE }) {
  const arc = ring.tone === 'empty' ? { kind: 'none', length: 0 } : ringArc(ring.percent, RING_C, USAGE_RING_GAP)
  return (
    <>
      <circle cx="13" cy="13" r={USAGE_RING_R} stroke="currentColor" strokeWidth="2" className="text-line2" />
      {arc.kind === 'full' ? <circle cx="13" cy="13" r={USAGE_RING_R} stroke="currentColor" strokeWidth="2" className={tones[ring.tone]} /> : null}
      {arc.kind === 'arc' ? (
        <circle cx="13" cy="13" r={USAGE_RING_R} stroke="currentColor" strokeWidth="2" transform="rotate(-90 13 13)"
          strokeDasharray={ringDash(arc.length, RING_C)} className={tones[ring.tone]} />
      ) : null}
    </>
  )
}

/** 사용률 고리(D1 · D576 · D712) - 트랙과 호뿐이고 가운데에는 숫자도 도형도 없다. 호는 줄이 있는 계정 전부의 used % 평균이고(`usageRing`), 그 숫자는
 *  단추 이름 · 툴팁이 말한다. `data-percent` 는 그린 값이다(값이 없으면 비어 있다). */
function UsageRing({ ring }) {
  return (
    <svg width="26" height="26" viewBox="0 0 26 26" fill="none" aria-hidden="true" data-testid="usage-ring" data-tone={ring.tone} data-percent={ring.percent ?? ''}>
      <RingArcs ring={ring} tones={RAIL_ARC_TONE} />
    </svg>
  )
}

/** 계정 칸의 고리(D576) - 가운데에 그 계정의 서비스 로고(14px)를 배경 없이 두고 그 계정의 used % 호가 두른다. 색은 계정 자신의 단계다(`accountRing`). */
function AccountRing({ row }) {
  const ring = accountRing(row)
  return (
    <span data-testid="usage-account-ring" data-tone={ring.tone} className="relative inline-flex h-[26px] w-[26px] items-center justify-center">
      <svg width="26" height="26" viewBox="0 0 26 26" fill="none" aria-hidden="true" className="absolute inset-0">
        <RingArcs ring={ring} />
      </svg>
      <HarnessLogo agentRef={row.vendor || row.id} size={14} />
    </span>
  )
}

/** 펼친 계정 줄의 칸 하나 - 고리는 누르는 단추가 아니라 이름 있는 그림(`role="img"`)이다. 포인터를 올리거나 키보드 포커스를 두면 레일 툴팁이
 *  계정 이름(`Claude (work)`)과 사용량 · 리셋까지 남은 시간(`accountTip`)을 말하고, 화면 읽기 프로그램은 같은 글을 칸의 이름으로 듣는다. 칸 밑에 글자는 없다(D703).
 *  로빙 `tabIndex` 로 쟁반 전체가 Tab 한 자리만 차지하며 ↑ ↓ Home End 로 고리 사이를 오가며 각 툴팁과 스크롤을 연다.
 *  칸은 32px 정사각이고 줄지 않는다(`shrink-0`) - 높이를 묶은 쟁반 안에서 칸이 눌려 겹치지 않고 넘친 만큼 스크롤된다. */
function StripAccount({ row, now, tabIndex, itemRef, onFocusItem, onBlurItem, onKeyDown }) {
  const id = useId()
  const ref = useRef(null)
  const { open, bind, tipBind } = useRailTooltip(id)
  const name = row.title || row.name
  const status = accountTip(row, now)
  const setRef = (el) => {
    ref.current = el
    itemRef?.(el)
  }
  return (
    <li className="flex shrink-0 justify-center">
      <span ref={setRef} role="img" tabIndex={tabIndex} aria-label={`${name}: ${status}`} data-testid={`usage-strip-${row.id}`}
        onPointerEnter={bind.onPointerEnter} onPointerLeave={bind.onPointerLeave}
        onFocus={(e) => { onFocusItem?.(); bind.onFocus(e) }}
        onBlur={(e) => { onBlurItem?.(e); bind.onBlur(e) }} onKeyDown={onKeyDown}
        className="rail-hover inline-flex h-8 w-8 items-center justify-center rounded-lg transition-colors focus-visible:outline-2 focus-visible:outline-blue focus-visible:outline-offset-[-2px]!">
        <AccountRing row={row} />
      </span>
      {open ? <RailTooltip anchor={ref} label={name} status={status} occludes={occludesWebView} {...tipBind} /> : null}
    </li>
  )
}

/** 계정 줄을 여닫는 작은 화살표(D576) - 접혔으면 위를, 펼쳤으면 아래를 가리키며 돌아가는 동안 200ms 로 돈다(움직임을 줄이라는 설정이면 바로 바뀐다). 레일 항목이라 ↑ ↓ 이동에 들고(`data-rail-item`) 툴팁이 이름을 말한다.
 *  팝오버가 아니라 펼침이라 `aria-expanded` 만 달고 `aria-haspopup` 은 달지 않는다. 높이 20px · 폭 32px 이고 위아래 4px 틈과 함께 24px 표적의 간격 예외를 지킨다. */
function StripToggle({ expanded, onToggle }) {
  const id = useId()
  const ref = useRef(null)
  const { open, bind, tipBind } = useRailTooltip(id)
  const label = expanded ? 'Hide subscription accounts' : 'Show subscription accounts'
  return (
    <>
      <button ref={ref} type="button" aria-label={label} aria-expanded={expanded} aria-controls={expanded ? STRIP_ID : undefined}
        data-testid="usage-strip-toggle" data-rail-item=""
        onPointerEnter={bind.onPointerEnter} onPointerLeave={bind.onPointerLeave} onFocus={bind.onFocus} onBlur={bind.onBlur} onPointerDown={bind.onPointerDown}
        onClick={(e) => { bind.onClick(e); onToggle() }}
        className="rail-hover relative inline-flex h-5 w-8 shrink-0 items-center justify-center rounded-md text-dim transition-colors hover:text-ink focus-visible:outline-2 focus-visible:outline-blue focus-visible:outline-offset-[-2px]!">
        <IconChevronDown size={12} className={`transition-transform duration-200 ease-out motion-reduce:transition-none ${expanded ? '' : 'rotate-180'}`} />
      </button>
      {open ? <RailTooltip anchor={ref} label={label} occludes={occludesWebView} {...tipBind} /> : null}
    </>
  )
}

/** 레일의 사용률 항목 - 늘 있는 고리(계정 전부의 평균)와 그 위의 계정 줄 화살표이고, 고리를 누르면 사용량 창이 열린다.
 *  `popover` / `onPopover` 는 App 의 팝오버 값 하나, `onOpenUsage` 는 `Usage details` 가 가는 Usage 탭이다. 계정마다의 퍼센트는 툴팁 둘째 줄 · 계정 줄 · 창이 말한다. */
export default function SidebarUsage({ popover, onPopover, onOpenUsage }) {
  const snap = useLiveUsage({ full: false })
  const btn = useRef(null)
  const { open, toggle, close } = usePopoverItem('usage', popover, onPopover)
  useRailTooltipBlock(open)

  // 카운트다운 시계가 깨울 리셋 시각 — 계정마다 지금 창과 마지막 성공값의 창 전부(필터 전 원본이라 `rows` 와 순환하지 않는다)
  const resetTimes = useMemo(() => {
    const out = []
    for (const a of accountsOf(snap.data)) {
      const lists = [windowsOf(a), windowsOf({ windows: a.last_ok && a.last_ok.windows })]
      for (const list of lists) for (const w of list) { const at = resetMs(w); if (at !== null) out.push(at) }
    }
    return out
  }, [snap.data])
  const clock = useResetClock(resetTimes)
  const minute = useMinuteClock()
  const now = Math.max(clock, minute, snap.at || 0)
  // 레일의 행은 구독 계정마다 하나다 - 응답의 계정 칸은 자격 폴더마다라 같은 구독에 로그인한 폴더(에이전트) 둘이 두 칸이 된다. 띠 · 창 · 고리 평균 · 툴팁이 모두 이 행을 읽는다
  const rows = useMemo(() => subscriptionRows(accountRows(snap.data, { now, at: snap.at || null }), snap.data, { now }), [snap.data, snap.at, now])
  const ring = useMemo(() => usageRing(rows), [rows])
  const strip = useMemo(() => accountStrip(rows), [rows])
  // 계정 줄 - 앱을 열 때마다 접힌 채로 시작한다(D576). 계정이 없으면 화살표도 없다
  const [expanded, setExpanded] = useState(false)
  const [stripActive, setStripActive] = useState(0)
  const stripRefs = useRef([])
  const stripFocusRef = useRef(null)
  const stripIds = useMemo(() => strip.map((r) => r.id), [strip])
  const stripKey = stripIds.join('\0')
  const activeStripIdx = strip.length ? Math.min(stripActive, strip.length - 1) : 0
  // 펼친 줄이 `STRIP_VISIBLE` 칸을 넘으면 쟁반이 그 칸에서 서고 안쪽만 스크롤한다(`.rail-tray-scroll` 의 높이 상한)
  const stripScrolls = expanded && strip.length > STRIP_VISIBLE
  // 백그라운드 갱신으로 포커스된 계정이 빠지거나 위치가 바뀌면 인접 계정으로 포커스를 옮기고, 쟁반이 비면 사용량 버튼으로 돌려 포커스가 body 로 떨어지지 않게 한다
  useLayoutEffect(() => {
    stripRefs.current.length = strip.length
    const focused = stripFocusRef.current
    if (!focused) return
    if (!expanded) {
      stripFocusRef.current = null
      return
    }
    const keptIdx = stripIds.indexOf(focused.id)
    if (keptIdx >= 0) {
      stripFocusRef.current = { id: focused.id, index: keptIdx }
      setStripActive(keptIdx)
      return
    }
    const at = typeof document !== 'undefined' ? document.activeElement : null
    if (at && at !== document.body && at !== document.documentElement) {
      stripFocusRef.current = null
      return
    }
    if (strip.length > 0) {
      const nextIdx = Math.min(focused.index, strip.length - 1)
      stripFocusRef.current = { id: strip[nextIdx].id, index: nextIdx }
      setStripActive(nextIdx)
      const target = stripRefs.current[nextIdx]
      if (target) {
        target.focus()
        target.scrollIntoView?.({ block: 'nearest' })
      }
      return
    }
    stripFocusRef.current = null
    btn.current?.focus()
  }, [expanded, stripKey, stripIds, strip])
  const onStripKeyDown = (index) => (event) => {
    if (!strip.length) return
    let next = null
    if (event.key === 'ArrowDown') next = Math.min(strip.length - 1, index + 1)
    else if (event.key === 'ArrowUp') next = Math.max(0, index - 1)
    else if (event.key === 'Home') next = 0
    else if (event.key === 'End') next = strip.length - 1
    else return
    event.preventDefault()
    setStripActive(next)
    const target = stripRefs.current[next]
    if (target) {
      target.focus()
      target.scrollIntoView?.({ block: 'nearest' })
    }
  }

  // Usage 탭으로 가는 이동 - 창을 닫고 트리거로 포커스를 돌린 뒤 간다
  const openUsage = () => {
    onPopover(null)
    if (btn.current) btn.current.focus()
    onOpenUsage()
  }

  const emptyText = !snap.loaded ? 'Loading usage…' : snap.error && !snap.data ? 'Usage unavailable' : 'No usage data yet'

  // 툴팁 첫 줄은 짧게(`Subscription usage`), 계정 목록은 이름이 이미 말하므로
  // 툴팁 전용 둘째 줄(`tipStatus`)에 두고, 설명(`status`)에는 이름에 없는 것(줄이 없는 사유 · 묵은 값의 나이)만 둔다.
  // 고리 단추는 유리 판 없이 레일 면에 바로 선다(D712 - 쉴 때 투명하고 포인터 · 열림만 칸의 옅은 면이다). 계정 줄 화살표와 칸도 같다
  return (
    <div data-testid="sidebar-usage" className="flex flex-col items-center gap-1">
      {expanded && strip.length > 0 ? (
        // 쟁반은 40px 다(D703) - 32px 칸보다 양옆 4px 씩 넓고 레일 바닥 줄의 안쪽 여백(8px)을 양옆으로 4px 씩 넘어 가운데에 선다. 스크롤 홈(양옆 4px)이 생겨도
        // 안쪽이 칸 폭 그대로라 칸이 밀리지 않는다. 계정이 `STRIP_VISIBLE` 을 넘으면 여섯째 칸의 아래 끝(`.rail-tray-scroll` 의 높이 상한)에서 서고 칸은 그 안에서만
        // 스크롤한다(손잡이는 그 규칙의 얇은 알약). 칸은 포커스를 받지 않는 그림이라 그때는 쟁반 자신이 Tab 에 들어 키보드로도 굴린다 - 레일 항목(`data-rail-item`)이
        // 아니라 레일의 ↑ ↓ 이동이 가로채지 않고 브라우저의 스크롤 키(↑ ↓ · Page Up/Down · Home · End)가 그대로 듣는다
        <ul id={STRIP_ID} aria-label="Subscription accounts" data-testid="usage-strip"
          className={`rail-tray flex w-10 flex-col items-center gap-1 py-1${stripScrolls ? ' rail-tray-scroll' : ''}`}>
          {strip.map((row, idx) => (
            <StripAccount key={row.id} row={row} now={now} tabIndex={idx === activeStripIdx ? 0 : -1}
              itemRef={(el) => { stripRefs.current[idx] = el }}
              onFocusItem={() => { stripFocusRef.current = { id: row.id, index: idx }; setStripActive(idx) }}
              onBlurItem={(e) => { if (e.currentTarget.isConnected && stripFocusRef.current?.id === row.id) stripFocusRef.current = null }}
              onKeyDown={onStripKeyDown(idx)} />
          ))}
        </ul>
      ) : null}
      {strip.length > 0 ? <StripToggle expanded={expanded} onToggle={() => setExpanded((v) => !v)} /> : null}
      <RailItem label={usageLabel(rows)} tipLabel="Subscription usage" tipStatus={usageTip(rows)} status={usageNote(rows, emptyText)}
        testId="sidebar-usage-trigger" expanded={open} controls={POPOVER_ID} buttonRef={btn} onClick={toggle} occludes={occludesWebView}>
        <UsageRing ring={ring} />
      </RailItem>
      {open ? <UsageDialog id={POPOVER_ID} rows={rows} snap={snap} now={now} onClose={close} onOpenUsage={openUsage} /> : null}
    </div>
  )
}
