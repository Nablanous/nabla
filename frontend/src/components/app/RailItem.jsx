// 레일 항목 하나(app-frame PRD §4.1 ~ §4.3) - 32px 단추 + 20px 아이콘 + 오른쪽 위의 표지 + 툴팁 붙이기. 표지는 둘뿐이다(D769): 기다리는 일은 수, 도는 일은 도는 호다.
//
// 글이 없는 단추라 이름은 aria-label 하나다(표지 숫자 · 상태 글은 이름에 섞지 않는다). 상태 줄은 툴팁 둘째 줄과 같은 글을 든 숨은 요소를
// aria-describedby 로 건다 - 툴팁 카드는 aria-hidden 이라 상태 줄은 이 요소만 말한다. 네이티브 툴팁과 겹치므로 title 속성은 어디에도 두지 않는다.
// 표지는 옛 사이드바 항목처럼 단추 안에 둔다(스펙이 getByRole('button', { name }) 아래에서 tab-badge 를 찾는다).
// 팝오버를 여는 항목(계정 · 사용률 · 상태 항목)은 expanded 를 주면 aria-expanded · aria-haspopup(+ 열렸을 때 aria-controls)가 붙는다.
import { useCallback, useId, useRef } from 'react'
import RunningArc from '../RunningArc.jsx'
import RailTooltip, { useRailTooltip } from './RailTooltip.jsx'

// 포커스 링은 :focus-visible 에만 - 마우스로 누른 단추에는 안 뜬다. 안쪽 -2px 는 레일 안쪽 스크롤 영역에 바깥선이 잘리지 않게 하는 것이다(§4.1).
// 오프셋 끝의 `!` 는 일부러다: index.css 의 전역 포커스 링(`:where(button …):focus-visible` - 층 밖 규칙, outline-offset 2px)이 층 안의 유틸을 이겨
// 이것이 없으면 링이 +2px 바깥에 그려진다(브라우저에서 잼)
const BASE = 'relative inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg transition focus-visible:outline-2 focus-visible:outline-blue focus-visible:outline-offset-[-2px]!'
// 쉼 · 고름 · 팝오버가 열림. 색 문자열을 따로 두고 삼항으로 고른다 - 같은 문자열에 text-dim 과 bg-* 가 함께 들면 대비 시험이 그 면 위의 dim 을 잰다.
// 포인터 면은 레일 면을 한 단 누른 옅은 덧칠이다(`.rail-hover`, D576 - 맥OS 사이드바처럼 절제된다)
const IDLE = 'text-dim rail-hover hover:text-ink'
// 고른 칸(D197) - 레일 면 위 테두리 없는 부드러운 알약(bg-sidebar-sel)과 제목색 아이콘이다
const ON = 'bg-sidebar-sel text-head'
const OPEN = 'bg-panel2 text-ink'

// 수 표지: 레일 면 색의 2px 테두리가 아이콘과 갈라 준다. 색 면이 16px(테두리는 그 바깥이라 상자는 20px)이고 폭이 높이보다 좁아지지 않는다.
// 알약이 아니라 둥근 네모다(D710) - 바깥 6px 모서리에서 테두리 2px 를 덜어 보이는 색 면의 모서리가 4px(`--radius-sm`)다. 도는 호는 판 없이 단추의 모서리에 선다
const PILL = 'absolute -top-1 inline-flex h-5 min-w-5 items-center justify-center rounded-md border-2 border-sidebar bg-warn text-[10px] font-semibold leading-none tabular-nums text-panel'
// 백이 넘는 수는 `99+` 로 적고 레일 끝까지 밀어 아이콘을 덮지 않는다(엔진 사이드바의 Inbox 수와 같은 상한). 정확한 수는 툴팁과 이름표가 말한다
const WIDE = '-right-2 px-0.5'
const LIVE = 'absolute top-0 right-0 inline-flex'

/**
 * `icon` 아이콘 컴포넌트 · `label` 항목 이름(= aria-label) · `current` 고른 보기(알약 + aria-current) · `marked` 알약만 켠다(aria-current 없이 - 설정 창이 열린 톱니처럼
 * 이 단추가 페이지가 아닌 때) · `badge` `{ count }` 또는 `{ live: true }`(둘 다 오면 수가 이긴다) · `status` 툴팁 둘째 줄이자 `aria-describedby` 의 글 ·
 * `tipStatus` 툴팁에만 있는 둘째 줄(이름이 이미 말하는 글 - 사용률의 `Claude 34% · Codex 13%` 처럼 두 번 읽히면 안 되는 것. 툴팁은 `tipStatus · status` 로 이어 쓴다) ·
 * `tipLabel` 툴팁 첫 줄(없으면 label - 이름은 길고 툴팁은 짧아야 하는 사용률처럼 둘이 갈릴 때) · `children` 아이콘 대신 그리는 칸(사용률 고리 ·
 * 진행 고리를 두른 아이콘 · 계정 항목의 얼굴 - 크기는 단추 32px 안이면 된다) · `expanded` `controls` `hasPopup` 팝오버를 여는 항목의 aria · `buttonRef` ref 객체나 콜백 · `testId` ·
 * `onIntent()` 포인터나 초점이 이 단추에 왔다 ·
 * `occludes(rect)` 놓인 툴팁 사각형이 네이티브 웹 뷰와 겹치는가(주지 않으면 늘 거짓 - 참이면 툴팁이 떠 있는 동안 덮개를 건다, RailTooltip).
 * 단추마다 `data-rail-item` 이 붙는다 - 레일의 ↑ ↓ Home End 이동이 항목을 모으는 표지다. `tab` 은 이 항목이 주 탭이라는 표지(`data-rail-tab`)를 단다 -
 * 스펙이 주 탭 이름을 문서 순서대로 읽는 표지다. `avatar` 는 메뉴를 열어도 배경 없이 얼굴만 보이고 포인터를 올릴 때만 레일의 덧칠을 쓴다.
 */
export default function RailItem({ icon: Icon, label, current = false, marked = false, badge = null, status = '', tipStatus = '', tipLabel = '', onClick, testId, buttonRef,
  expanded, controls, hasPopup = 'dialog', occludes, onIntent = null, tab = false, avatar = false, children }) {
  const id = useId()
  const ref = useRef(null)
  const { open, bind, tipBind } = useRailTooltip(id)
  // 앵커용 ref 와 바깥에서 받은 ref(객체 · 콜백)를 같이 단다
  const setRef = useCallback((el) => {
    ref.current = el
    if (typeof buttonRef === 'function') buttonRef(el)
    else if (buttonRef) buttonRef.current = el
  }, [buttonRef])

  const note = typeof status === 'string' ? status.trim() : ''
  const tipNote = typeof tipStatus === 'string' ? tipStatus.trim() : ''
  const tipLine = [tipNote, note].filter(Boolean).join(' · ')           // 툴팁 둘째 줄 - 이름에 이미 있는 글이 앞, 이름에 없는 상태가 뒤
  const popup = expanded !== undefined && expanded !== null
  const count = badge && typeof badge.count === 'number' && Number.isFinite(badge.count) && badge.count >= 1 ? badge.count : 0
  const live = !count && badge?.live === true
  const tone = avatar ? 'rail-avatar rail-hover' : current || marked ? ON : expanded ? OPEN : IDLE

  return (
    <>
      <button ref={setRef} type="button" aria-label={label} data-testid={testId} data-rail-item="" data-rail-tab={tab ? '' : undefined}
        aria-current={current ? 'page' : undefined}
        aria-describedby={note ? id : undefined}
        aria-expanded={popup ? !!expanded : undefined}
        aria-haspopup={popup ? hasPopup : undefined}
        aria-controls={popup && expanded && controls ? controls : undefined}
        onPointerEnter={(e) => { bind.onPointerEnter(e); onIntent?.() }} onPointerLeave={bind.onPointerLeave}
        onFocus={(e) => { bind.onFocus(e); onIntent?.() }} onBlur={bind.onBlur} onPointerDown={bind.onPointerDown}
        onClick={(e) => { bind.onClick(e); if (onClick) onClick(e) }}
        className={`${BASE} ${tone}`}>
        {children != null ? children : Icon ? <Icon size={20} /> : null}
        {count ? <span aria-hidden="true" data-testid="tab-badge" data-count={count} className={`${PILL} ${count > 99 ? WIDE : '-right-1 px-1'}`}>{count > 99 ? '99+' : count}</span> : null}
        {live ? <span aria-hidden="true" data-testid="rail-dot" data-dot="live" className={LIVE}><RunningArc size={10} /></span> : null}
      </button>
      {note ? <span id={id} hidden>{note}</span> : null}
      {open && !expanded ? <RailTooltip anchor={ref} label={tipLabel || label} status={tipLine} occludes={occludes} {...tipBind} /> : null}
    </>
  )
}
