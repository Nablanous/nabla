// 아이콘 레일(app-frame PRD §4) - 224px 사이드바를 대신하는 48px 틀. 위에서 아래로 머리 띠(∇ 마크) · 주 탭 항목들(nav) · 아래 묶음(children = RailFooter).
//
// 보이는 이름 글자가 없다 - 항목의 이름은 RailItem 의 aria-label 과 툴팁이 말한다. 탭 목록은 App.jsx 의 배열(`TABS_NABLA`)을 prop 으로 받는다.
// `end: true` 인 탭(Workspace)은 주 탭 nav 의 맨 끝(Routines 바로 아래)에 선다 - 배열 순서와 팔레트 차례는 그대로 두고 nav 안에서 그리는 차례만 끝으로 둔다.
// 탭 항목은 모두 `data-rail-tab` 을 단다(스펙이 주 탭 이름을 문서 순서로 읽는 표지).
// 레일은 탭 id 를 하나도 적지 않는다 - 탭 정의가 두 벌이 되면 갈라진다. 탭마다 달라지는 표지(수 · 도는 호)와
// 툴팁 둘째 줄은 App 이 id 로 골라 `itemProps` 로 넘기고(Chat 의 수는 `useChatRailMark` 가 준다), Chat 항목의 다시 누름은 `chatVisible` 로 가른다.
import { useLayoutEffect, useRef, useState } from 'react'
import NablaMark from '../brand/NablaMark.jsx'
import { occludesWebView, showNablaChat } from '../../features/browser/browserBridge.js'
import { useChatRailMark } from '../../features/chat/chatWaiting.js'
import RailItem from './RailItem.jsx'

// 레일 안에서 포커스를 옮기는 키(PRD §4.7)
const MOVE_KEYS = new Set(['ArrowDown', 'ArrowUp', 'Home', 'End'])
const ITEM = '[data-rail-item]'

/**
 * `tabs` 주 탭 배열(`{ id, label, icon, end? }`) · `current` 지금 탭 id(Settings 등 덮개 칸이 열린 동안은 null) · `chatVisible` Chat 보기가 보이는가(Studio 나 Settings 가 덮고 있으면 거짓 -
 * 참이면 지금 탭이 곧 Chat 이다) · `onSelect(id, { restore: true })` 다른 보기로 간다 · `itemProps` 탭 id -> `{ badge, status }`(RailItem 의 표지와 툴팁 둘째 줄,
 * 없으면 표지 없음) · `onIntent(id)` 주 탭 항목에 포인터나 초점이 왔다(App 이 그 화면을 미리 읽는다) · `onHome()` 머리 띠의 ∇ 마크를 누르면 Chat 으로 간다(D531 - Chat 이 어느 탭인지는 App 이 안다) · `homeLabel` 그 단추의 이름(Chat 이 없는 멤버의 앱은
 * 첫 화면 Workspace 로 가므로 App 이 그 이름을 준다) · `inboxWaiting` Inbox 에서 사람의 답을 기다리는 것의 수(Chat 항목이 센다) · `children` 아래 묶음(RailFooter).
 *
 * 누름의 뜻(PRD §4.2): 다른 보기에서 누르면 그 보기로 가며 마지막 상태를 살린다. 이미 Chat 이 보이는 채 Chat 을 다시 누르면 Nabla 칸을 보인다
 * (home pane 의 고른 칸이 웹 칸이었으면 Nabla 칸이 골라지고, 이미 Nabla 칸이면 아무 일도 없다).
 */
export default function Rail({ tabs, extraTab = null, current, chatVisible = false, inboxWaiting = 0, onSelect, itemProps = null, onIntent = null, onHome = null, homeLabel = 'Go to Chat', children }) {
  const chatMark = useChatRailMark(chatVisible, inboxWaiting)
  const rootRef = useRef(null)
  const navRef = useRef(null)
  // 레일 단추 가운데 포커스를 마지막으로 쥔 것 - 아래 묶음의 상태 항목이 사라질 때(터미널이 닫혀 그 항목이 빠진다) 포커스를 이웃으로 넘기는 데 쓴다
  const heldRef = useRef(null)
  // nav 가 어느 가장자리에서 잘려 있는가 - null | 'top' | 'bottom' | 'both'. 잘린 가장자리에만 12px 흐림을 건다(index.css 의 `.rail-scroll[data-fade]`)
  const [fade, setFade] = useState(null)

  // 낮은 창 - 머리 띠 · 아래 묶음은 고정이고 nav 만 세로로 스크롤한다. 흐림은 스크롤 · nav 크기(창 높이 · 아래 묶음의 상태 항목 수)가 바뀔 때 다시 잰다
  useLayoutEffect(() => {
    const nav = navRef.current
    if (!nav) return undefined
    const measure = () => {
      const top = nav.scrollTop > 0
      const bottom = nav.scrollTop + nav.clientHeight < nav.scrollHeight - 1
      setFade(top && bottom ? 'both' : top ? 'top' : bottom ? 'bottom' : null)
    }
    measure()
    nav.addEventListener('scroll', measure, { passive: true })
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure)
    if (observer) observer.observe(nav)
    return () => {
      nav.removeEventListener('scroll', measure)
      if (observer) observer.disconnect()
    }
  }, [tabs, extraTab])

  // 포커스를 쥔 항목이 DOM 에서 사라지면 브라우저는 포커스를 body 로 떨어뜨린다(키보드 사용자는 처음부터 다시 Tab 해야 한다). 항목 목록이 바뀐 뒤 그 항목이
  // 더는 연결돼 있지 않고 포커스가 body 에 있으면, 사라진 항목이 있던 자리(바뀌기 전 목록의 순번)의 항목으로 - 끝이었으면 바로 위 항목으로 - 포커스를 넘긴다.
  // 아래 묶음에는 늘 있는 Settings 톱니가 있어 받을 항목이 늘 있다(계정 얼굴은 누가 로그인했을 때만 선다, D710 - 로그아웃으로 얼굴이 사라지면 톱니가 받는다).
  // 레일을 떠난 포커스(다른 요소로 옮겨 감)는 따라가지 않는다 - onBlur 가 held 를 비운다
  useLayoutEffect(() => {
    const root = rootRef.current
    if (!root || typeof MutationObserver === 'undefined') return undefined
    const list = () => Array.from(root.querySelectorAll(ITEM))
    let known = list()
    const observer = new MutationObserver(() => {
      const now = list()
      const held = heldRef.current
      if (held && !held.isConnected && (!document.activeElement || document.activeElement === document.body)) {
        const at = known.indexOf(held)
        heldRef.current = null
        const next = now[Math.min(Math.max(at, 0), now.length - 1)]
        if (next) next.focus()
      }
      known = now
    })
    observer.observe(root, { childList: true, subtree: true })
    return () => observer.disconnect()
  }, [])

  const isRailItem = (el) => el instanceof Element && el.matches(ITEM) && !!rootRef.current && rootRef.current.contains(el)
  const onFocus = (e) => { if (isRailItem(e.target)) heldRef.current = e.target }
  const onBlur = (e) => {
    const el = e.target
    if (heldRef.current !== el) return
    // 다른 요소로 옮겨 갔으면 레일을 떠난 것이다. 아무 데도 아닌 때는 항목이 사라지는 중일 수 있어 사건이 지난 뒤에 가른다 -
    // 항목이 아직 붙어 있는데 포커스가 그것이 아니면(빈 곳을 눌렀다) 떠난 것이고, 창이 포커스를 잃은 것이면 포커스는 그 항목에 그대로 있다
    if (e.relatedTarget) { heldRef.current = null; return }
    queueMicrotask(() => { if (heldRef.current === el && el.isConnected && document.activeElement !== el) heldRef.current = null })
  }

  // ↑ ↓ Home End - 레일 단추(`[data-rail-item]`)에서 난 키에만 반응한다. 항목은 주 탭과 아래 묶음을 문서 순서 한 줄로 센다(끝에서 돌아간다).
  // 아래 묶음의 팝오버는 body 로 portal 해도 React 사건이 이 aside 까지 올라오므로(그 안의 ↑ ↓ 가 레일 이동을 일으키지 않게) DOM 으로도 이 aside 안의
  // 단추인지 한 번 더 잰다. 팝오버는 이동 키로 열리지 않는다 - Enter · Space 뿐이다
  const onKeyDown = (e) => {
    if (!MOVE_KEYS.has(e.key) || e.defaultPrevented || e.ctrlKey || e.altKey || e.metaKey || e.shiftKey) return
    if (!isRailItem(e.target)) return
    const items = Array.from(rootRef.current.querySelectorAll(`${ITEM}:not([disabled])`))
    const at = items.indexOf(e.target)
    if (at < 0) return
    const next = e.key === 'Home' ? 0 : e.key === 'End' ? items.length - 1
      : (at + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length
    e.preventDefault()
    items[next].focus()
  }

  const list = Array.isArray(tabs) ? tabs : []
  const tabItem = (t) => {
    const here = t.id === current
    const extra = chatMark?.[t.id] ?? itemProps?.[t.id]
    return (
      <RailItem key={t.id} icon={t.icon} label={t.label} testId={`rail-${t.id}`} current={here} tab
        badge={extra ? extra.badge : null} status={extra ? extra.status : ''} occludes={occludesWebView}
        onIntent={onIntent ? () => onIntent(t.id) : null}
        onClick={() => (chatVisible && here ? showNablaChat() : onSelect(t.id, { restore: true }))} />
    )
  }

  return (
    <aside ref={rootRef} onKeyDown={onKeyDown} onFocus={onFocus} onBlur={onBlur}
      className="w-12 shrink-0 flex flex-col overflow-x-hidden overflow-y-auto rail-scroll sidebar-material">
      {/* 공식 ∇ 마크(D197)의 머리 띠. 52px 라(D669 - 44px 에서 올렸다) 엔진의 위 띠(52px) · `.pane-header`(52px, D662)와 마크가 한 높이에 선다. 스펙은 `sidebar-logo` 와 접근 이름 `Nabla` 를 읽는다.
          마크는 Chat 으로 가는 단추다(D531) - 레일의 Chat 항목과 같은 누름이다: 이미 Chat 이 보이면 Nabla 칸을 보이고, 아니면 Chat 으로 가며 마지막 상태를 살린다.
          포인터의 지름길이라 Tab 에도 레일 항목(↑ ↓ 이동 · 툴팁)에도 걸리지 않는다 - 키보드는 바로 아래 Chat 항목이 같은 일을 하고 Tab 순서는 주 탭부터다(앱 틀 PRD §4.7).
          이름은 Chat 항목과 겹치지 않는 `Go to Chat` 이다 */}
      <div className="h-13 shrink-0 flex items-center justify-center desktop-drag">
        <button type="button" tabIndex={-1} aria-label={homeLabel} data-testid="sidebar-logo-button"
          onClick={() => (chatVisible ? showNablaChat() : onHome?.())}
          className="inline-flex h-8 w-8 items-center justify-center rounded-lg transition rail-hover focus-visible:outline-2 focus-visible:outline-blue focus-visible:outline-offset-[-2px]!">
          <NablaMark size={20} title="Nabla" className="text-head" data-testid="sidebar-logo" />
        </button>
      </div>
      {/* 낮은 창에서는 이 영역만 스크롤한다 - 스크롤바는 48px 안에서 10px 를 먹어 항목을 옆으로 밀어내므로 숨기고(`.rail-scroll`) 휠 · 터치패드 · 키보드 포커스 이동으로 스크롤한다.
          포커스를 받은 항목은 브라우저의 포커스 스크롤이 `scroll-padding`(`.rail-scroll`)을 지켜 12px 흐림 밑에 붙지 않는 곳까지 올라온다(rail.spec.js 가 결과를 잰다). aside 의 스크롤은 창이
          머리 띠 + 아래 묶음보다 낮을 때의 마지막 수단이다 */}
      <nav ref={navRef} aria-label="Main" data-fade={fade || undefined}
        className="flex-1 min-h-0 overflow-y-auto overflow-x-hidden rail-scroll flex flex-col items-center gap-1 px-2 py-1">
        {list.filter((t) => !t.end).map(tabItem)}
        {list.filter((t) => t.end).map(tabItem)}
        {extraTab && tabItem(extraTab)}
      </nav>
      {children}
    </aside>
  )
}
