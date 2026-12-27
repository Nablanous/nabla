// 웹 pane 하나의 탭 줄(D196). Nabla pane 에는 띠가 없다(D660 - 그 pane 은 Nabla 칸 하나만 든다). 웹 칸은 끌어서 이 줄의 다른 자리 · 다른 pane 의
// 줄 · 다른 pane 의 몸통(가장자리는 쪼개기, 가운데는 옮기기 - Nabla pane 의 가운데는 Chat 옆 자리)으로 옮긴다. pane 이 둘 이상이면 Move pane 손잡이로 pane 통째로 옮긴다.
// 앱 칸(appTabs.js — 지금은 에이전트 handoff 의 터미널 칸)도 같은 칸이다 — 이름 · 표지는 그 종류의 이름표이고, 닫기는 셸이 아니라 그 종류에 넘긴다(터미널 칸은 에이전트를
// 멈출지 먼저 묻는다). 토스트 자리와 내려받기 표시는 첫 웹 pane 의 띠(`hosts`)에만 선다.
import { useCallback, useLayoutEffect, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import IconButton from '../../components/IconButton.jsx'
import RunningArc from '../../components/RunningArc.jsx'
import { IconGrip, IconX } from '../../components/icons.jsx'
import { titlebarRightOverlap, useDesktopTitlebar } from '../../lib/desktopTitlebar.js'
import { keepClear } from '../../lib/toastSpot.js'
import { appTabKind, closeAppTab, useAppTabs } from './appTabs.js'
import { activateTab, closePane, closeWebTab, mergePane, moveWebTab, setBrowserToastHost } from './browserBridge.js'
import DownloadIndicator from './DownloadIndicator.jsx'
import NewTabMenu from './NewTabMenu.jsx'
import { currentDrag, endDrag, isPaneDrag, setDropHover, startDrag, usePaneDrag } from './paneDrag.js'
import { isAppTab, mergePane as mergedLayout, moveTab, webTabTitle } from './paneLayout.js'

const closeTab = (id) => (isAppTab(id) ? closeAppTab(id) : closeWebTab(id))
// pane 닫기 — 웹 칸은 셸이 닫고, 앱 칸은 **모두** 그 종류에 넘긴다. 터미널 칸은 저마다 살아 있는 에이전트를 멈출지 묻고(끝난 세션은 바로 닫힌다),
// 묻는 동안 남은 칸이 pane 을 붙잡는다 — 하나를 닫으면 다음 칸이 앞으로 와 그 물음이 보이고, 마지막 칸이 닫히면 pane 이 접힌다
function closeWholePane(pane) {
  const apps = pane.tabs.filter(isAppTab)
  closePane(pane.id)
  for (const id of apps) closeAppTab(id)
}

const rowOf = (webTabs, id) => webTabs.find((webTab) => webTab.id === id) || { id, url: '', title: '', state: 'empty' }

// 탭 목록이 overflow-x 를 잘라 첫 칸의 바깥 링(전역 outline +2px · ring-2)이 보이지 않는다 - outline 을 안쪽 -2px 로 당긴다. 끝의 `!` 는 일부러다:
// index.css 의 전역 포커스 링은 층 밖 규칙이라 층 안의 유틸을 이긴다(RailItem 과 같다)
const TAB_RING = 'focus-visible:outline-offset-[-2px]!'

// 토스트가 줄 안에 설 때 탭 목록에 남기는 폭 - 칸 하나의 가장 작은 폭(`min-w-24`)이다
const TAB_ROOM = 96

// 토스트가 줄 안에 드는가. 줄에서 탭 목록과 이 자리를 뺀 칸(`+` · 내려받기 · 손잡이 · 닫기)과 창 단추의 자리(오른쪽 여백)는 폭이 정해져 있다.
// 토스트의 폭은 어느 꼴에서나 제 글의 한 줄 폭으로 잰다(떠 있을 때의 폭 제한은 재는 동안 푼다) - 그래서 꼴이 오가지 않는다
function fitsRow(row, slot, list, box) {
  const { maxWidth } = box.style
  box.style.maxWidth = 'none'
  const wanted = box.getBoundingClientRect().width
  box.style.maxWidth = maxWidth
  const line = getComputedStyle(row)
  let taken = TAB_ROOM + parseFloat(line.paddingLeft) + parseFloat(line.paddingRight)
  for (const child of row.children) {
    if (child === slot || child === list) continue
    const style = getComputedStyle(child)
    taken += child.getBoundingClientRect().width + (parseFloat(style.marginLeft) || 0) + (parseFloat(style.marginRight) || 0)
  }
  return !wanted || wanted <= row.getBoundingClientRect().width - taken
}

// 토스트 자리(D660 - 첫 웹 pane 의 띠). 토스트는 줄 안 탭 목록 뒤에 서고 그 폭은 탭 목록이 내준다(목록은 가로로 흐른다). 탭 칸 하나의 폭을 남기고도 줄에
// 다 들지 않으면(좁은 pane) 다른 토스트처럼 빈자리에 뜬다 - `keepClear` 가 주소 줄도 네이티브 웹 뷰가 덮는 자리도 피한다. 바깥 칸(`slot`)은 늘 줄에 남아 뒤의 단추들을 오른쪽 끝으로 민다
function ToastSlot({ on, list }) {
  const slot = useRef(null)
  const box = useRef(null)
  const [floating, setFloating] = useState(false)
  // 자리를 알리는 ref 는 렌더마다 같아야 한다 - 새 함수면 React 가 null → 요소로 다시 불러 토스트가 자리를 잃었다 다시 찾는다
  const attach = useCallback((el) => {
    box.current = el
    if (on) setBrowserToastHost(el)
  }, [on])
  useLayoutEffect(() => {
    const row = slot.current?.parentElement
    const el = box.current
    if (!on || !row || !el) { setFloating(false); return undefined }
    const measure = () => setFloating(!fitsRow(row, slot.current, list.current, el))
    measure()
    // 줄의 폭(pane 크기) · 줄의 칸(내려받기 표시가 서고 걷힘) · 토스트의 글이 바뀌면 다시 잰다. 그리기 전에 맞춘다 - 한 박자 늦으면 넘친 줄이 한 번 보인다.
    // 토스트 쪽은 크기가 아니라 DOM 의 바뀜을 본다 - 꼴을 바꾸면 그 크기가 바뀌어 크기 관찰이 같은 프레임에 되돌아온다
    const sync = () => flushSync(measure)
    const resized = new ResizeObserver(sync)
    resized.observe(row)
    const changed = new MutationObserver(sync)
    changed.observe(el, { childList: true, subtree: true, characterData: true })
    changed.observe(row, { childList: true })
    return () => { resized.disconnect(); changed.disconnect() }
  }, [on, list])
  useLayoutEffect(() => (floating ? keepClear(box.current) : undefined), [floating])
  return (
    <div ref={slot} className="ml-auto shrink-0" data-testid="browser-toast-host">
      <div ref={attach}
        className={floating ? 'fixed right-5 bottom-5 z-toast w-max max-w-[min(25rem,calc(100vw-2.5rem))] [&>*]:shadow-popover [&_.line-clamp-1]:line-clamp-3' : undefined} />
    </div>
  )
}

// hosts — 이 띠가 토스트 자리와 내려받기 표시를 든다(첫 웹 pane). toastHost — 웹 뷰가 보여 토스트가 창 아래 가운데에 서면 가려질 수 있다.
export default function BrowserStrip({ pane, model, label, multi, focused, hosts, toastHost }) {
  const stripRef = useRef(null)
  const buttons = useRef(new Map())
  const wraps = useRef(new Map())
  const list = useRef(null)
  const titlebar = useDesktopTitlebar()
  const [titlebarPad, setTitlebarPad] = useState(0)
  const { hover } = usePaneDrag()
  const appInfo = useAppTabs()
  useLayoutEffect(() => {
    if (!titlebar.mode) { setTitlebarPad(0); return undefined }
    const measure = () => {
      const el = stripRef.current
      if (!el) return
      const { insetRight } = titlebarRightOverlap(el.getBoundingClientRect(), window.innerWidth, titlebar)
      setTitlebarPad((cur) => (cur === insetRight ? cur : insetRight))
    }
    measure()
    const ro = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure)
    if (ro && stripRef.current) ro.observe(stripRef.current)
    window.addEventListener('resize', measure)
    return () => { ro?.disconnect(); window.removeEventListener('resize', measure) }
  }, [titlebar, model.layout])
  const ids = pane.tabs
  const keyDown = (event, id) => {
    const at = ids.indexOf(id)
    if (event.ctrlKey && event.shiftKey && ['PageUp', 'PageDown'].includes(event.key)) {
      event.preventDefault()
      // 끼움 자리는 옮기기 전 목록 기준이다 — 한 칸 왼쪽은 at - 1, 한 칸 오른쪽은 at + 2(paneLayout 의 place)
      moveWebTab(id, pane.id, event.key === 'PageUp' ? at - 1 : at + 2)
      return
    }
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? ids.length - 1
      : event.key === 'ArrowLeft' ? (at - 1 + ids.length) % ids.length
        : event.key === 'ArrowRight' ? (at + 1) % ids.length : null
    if (next === null) return
    event.preventDefault()
    activateTab(ids[next])
    buttons.current.get(ids[next])?.focus()
  }

  // 줄 위에 놓을 자리 — 칸들의 가운데 점과 견준다. 이 pane 의 칸 목록 기준의 끼움 자리(옮기기 전)를 돌려준다
  const slotAt = (clientX) => {
    for (let at = 0; at < ids.length; at += 1) {
      const box = wraps.current.get(ids[at])?.getBoundingClientRect()
      if (box && clientX < box.left + box.width / 2) return at
    }
    return ids.length
  }
  const onDragOver = (event) => {
    const item = currentDrag()
    if (!item || !isPaneDrag(event)) return
    const slot = slotAt(event.clientX)
    const next = item.kind === 'tab' ? moveTab(model.layout, item.id, pane.id, slot) : mergedLayout(model.layout, item.id, pane.id)
    if (next === model.layout) { setDropHover(null); return }
    event.preventDefault()
    event.dataTransfer.dropEffect = 'move'
    const strip = list.current.getBoundingClientRect()
    const edge = slot < ids.length ? wraps.current.get(ids[slot])?.getBoundingClientRect().left
      : wraps.current.get(ids[ids.length - 1])?.getBoundingClientRect().right
    setDropHover({ kind: 'strip', paneId: pane.id, slot, x: Math.round((edge ?? strip.left) - strip.left), top: 0, height: strip.height })
  }
  const onDrop = (event) => {
    const item = currentDrag()
    if (!item || !isPaneDrag(event)) return
    event.preventDefault()
    if (item.kind === 'tab') moveWebTab(item.id, pane.id, slotAt(event.clientX))
    else mergePane(item.id, pane.id)
    endDrag()
  }
  const onDragLeave = (event) => {
    if (hover?.kind === 'strip' && hover.paneId === pane.id && !list.current?.contains(event.relatedTarget)) setDropHover(null)
  }

  // 페이지가 띄운 대화상자를 기다리는 칸 — 그 pane 에서 고르기 전에는 띠가 보이지 않으므로 칸의 끝에 기다리는 수가 선다(페이지는 답을 기다리며 멈춰 있다)
  const waiting = new Map()
  for (const row of model.dialogs || []) waiting.set(row.tab, (waiting.get(row.tab) || 0) + 1)
  const marker = hover?.kind === 'strip' && hover.paneId === pane.id ? hover : null
  return (
    <div ref={stripRef} className="relative shrink-0 min-w-0" data-testid="browser-strip">
      <div className="flex items-center min-w-0 h-11 bg-bg desktop-drag" style={titlebarPad ? { paddingRight: titlebarPad } : undefined}>
        <div ref={list} role="tablist" aria-label={label} className="relative flex items-center gap-0.5 min-w-0 overflow-x-auto h-full"
          onDragOver={onDragOver} onDrop={onDrop} onDragLeave={onDragLeave}>
          {ids.map((id) => {
            const app = isAppTab(id)
            const webTab = app ? null : rowOf(model.webTabs, id)
            const title = app ? (appInfo.get(id)?.title || 'Agent tab') : webTabTitle(webTab)
            const AppIcon = app ? appTabKind(id)?.Icon : null
            const selected = pane.active === id
            return (
              <div key={id} ref={(node) => { if (node) wraps.current.set(id, node); else wraps.current.delete(id) }}
                className={`flex items-center shrink min-w-24 max-w-52 h-7 rounded-md transition ${selected ? 'bg-hover' : 'hover:bg-hover'}`}
                draggable onDragStart={(event) => startDrag(event, { kind: 'tab', id })}
                onAuxClick={(event) => { if (event.button === 1) { event.preventDefault(); closeTab(id) } }}>
                <button type="button" role="tab" id={`browser-tab-${id}`} aria-label={title} aria-selected={selected}
                  aria-controls={`browser-panel-${id}`} tabIndex={selected ? 0 : -1}
                  ref={(node) => { if (node) buttons.current.set(id, node); else buttons.current.delete(id) }}
                  onClick={() => activateTab(id)} onKeyDown={(event) => keyDown(event, id)}
                  className={`flex items-center gap-2 min-w-0 flex-1 px-2.5 h-full rounded-md text-sm outline-none focus-visible:ring-2 focus-visible:ring-acc ${TAB_RING} ${selected ? 'text-ink' : 'text-mut'}`}>
                  {AppIcon && <AppIcon size={14} className="shrink-0" />}
                  {webTab?.loading && <span role="status" aria-label={`Loading ${title}`} className="inline-flex shrink-0"><RunningArc /></span>}
                  <span className="truncate">{title}</span>
                  {!selected && waiting.has(id) && <span data-testid="browser-tab-waiting" title="This page is waiting for your answer"
                    className="shrink-0 text-xs font-semibold text-head tabular-nums">{waiting.get(id)}</span>}
                </button>
                <IconButton label={`Close ${title}`} icon={IconX} size={12} onClick={() => closeTab(id)} className="mr-1 shrink-0" />
              </div>
            )
          })}
          {marker && <div aria-hidden="true" data-testid="strip-drop-marker" className="absolute w-0.5 bg-blue pointer-events-none"
            style={{ left: Math.max(0, marker.x - 1), top: marker.top, height: marker.height }} />}
        </div>
        <NewTabMenu paneId={pane.id} />
        {hosts ? <ToastSlot on={Boolean(toastHost)} list={list} /> : <div className="ml-auto" />}
        {hosts && <DownloadIndicator downloads={model.downloads || []} />}
        {multi && <IconButton label="Move pane" icon={IconGrip} className="shrink-0 cursor-grab" draggable
          onDragStart={(event) => startDrag(event, { kind: 'pane', id: pane.id })} />}
        <IconButton label="Close pane" icon={IconX} className="mr-1 shrink-0" onClick={() => closeWholePane(pane)} />
      </div>
      {/* 초점 pane 의 2px 막대 — 띠 위에 **겹쳐** 그린다(자리를 잡지 않는다). 막대가 띠 위에 자리를 잡으면 pane 이 여럿일 때 초점 pane 의 띠만 2px 높아져
          띠마다 아래 선이 어긋난다(PRD §6.1). 줄이 DOM 의 첫 자식으로 남아 탭 목록이 띠의 첫 칸이다 */}
      {multi && focused && <div aria-hidden="true" data-testid="pane-focus-bar" className="pointer-events-none absolute inset-x-0 top-0 h-0.5 bg-blue" />}
    </div>
  )
}
