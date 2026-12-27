// Chat 탭의 작업 영역(D196) — pane 의 이진 분할 트리. 웹 pane 마다 탭 줄과 몸통이 있고 몸통은 그 pane 의 고른 칸을 보인다(웹 칸 · 앱 칸).
// Nabla pane 은 Nabla 칸 하나만 들고 띠가 없다(D660 - paneLayout 이 그 pane 에 다른 칸을 두지 않는다). Nabla 칸은 채팅 엔진이다(D654 - tabs/Chat.jsx 가
// `children` 으로 준다). 웹 칸의 몸통은 페이지가 놓일 자리일 뿐이다 — 자리를 `views` 로 보내면 셸이 그 위에 뷰를 놓고, 셸이 없는 웹에서는 그 크기로 엔진의 페이지를 그려 이 자리에 보인다(D554).
//
// Nabla 칸은 트리 밖의 층 하나(`role="region"` · `Chat`)에 한 번만 그린다. pane 을 쪼개거나 옮기면 React 가 트리의 잎을 새 부모 밑에 다시 만들므로, 칸을 잎 안에
// 두면 런타임의 화면이 매번 다시 마운트된다(쓰던 글 · 스크롤 · 열린 층을 잃는다). 층은 Nabla pane 몸통의 빈 자리를 재어 그 위에 겹친다.
// 토스트 자리와 내려받기 표시는 DOM 순서로 첫 웹 pane 의 띠에 서고, 웹 pane 이 없으면 내려받기 표시는 창 아래 가운데에 뜬다(토스트는 자리가 없으면 원래 그곳이다).
// 그 띠의 줄에 다 들지 않는 토스트는 빈자리에 뜬다(BrowserStrip 의 ToastSlot).
// 앱 칸(appTabs.js — 지금은 에이전트 handoff 의 터미널 칸)도 같은 방식이다: 칸마다 층 하나가 칸이 배치에 있는 동안 늘 마운트돼 있어 pane 을 옮기거나 다른 칸을
// 골라도 몸통을 다시 만들지 않는다(터미널이면 WS 가 붙어 있어 뷰어 없는 세션의 유휴 회수에 걸리지 않는다). 고른 칸일 때만 그 pane 몸통의 자리에 보인다.
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { IconGlobe } from '../../components/icons.jsx'
import EmptyState from '../../components/EmptyState.jsx'
import { Shown } from '../../lib/paneShown.js'
import { appTabKind, useAppTabs } from './appTabs.js'
import BrowserStrip from './BrowserStrip.jsx'
import DownloadIndicator from './DownloadIndicator.jsx'
import PageDialog from './PageDialog.jsx'
import PageSurface from './PageSurface.jsx'
import PermissionBar from './PermissionBar.jsx'
import WebToolbar, { browserError } from './WebToolbar.jsx'
import {
  focusPane, hasBrowserBridge, mergePane, movePane, moveWebTab, registerViewport, scheduleViews, setBrowserToastHost, setBrowserVisible, setSplitRatio,
  showNabla, SHOW_NABLA, splitWebTab, useBrowserStrip,
} from './browserBridge.js'
import { dropZoneAt } from './dropZones.js'
import { useBrowserCovered, setBrowserCover } from './overlay.js'
import { currentDrag, endDrag, isPaneDrag, setDropHover, usePaneDrag } from './paneDrag.js'
import {
  activeWebTabs, appTabs, clampRatio, DIVIDER, isAppTab, MAX_PANES, mergePane as mergedLayout, movePane as movedLayout, moveTab, NABLA, nablaPane,
  panes, splitWithTab, webTabTitle,
} from './paneLayout.js'

const KEY_STEP = 0.05
const rowOf = (webTabs, id) => webTabs.find((webTab) => webTab.id === id) || { id, url: '', title: '', state: 'empty' }

// 탭 줄의 이름 — 웹 pane 에만 있다(Nabla pane 은 띠가 없다, D660). 앱 칸만 든 pane 은 Agent tabs, 나머지는 DOM 순서대로 Browser tabs · Browser tabs 2 …
function tablistNames(layout) {
  const names = new Map()
  let n = 0
  let t = 0
  for (const pane of panes(layout)) {
    if (pane.tabs.includes(NABLA)) continue
    if (pane.tabs.every(isAppTab)) { t += 1; names.set(pane.id, t === 1 ? 'Agent tabs' : `Agent tabs ${t}`) }
    else { n += 1; names.set(pane.id, n === 1 ? 'Browser tabs' : `Browser tabs ${n}`) }
  }
  return names
}

// 끄는 것을 이 pane 몸통의 zone 에 놓으면 생길 배치 — 바뀌는 게 없으면 null. 가장자리에서 쪼갤 수 없으면(pane 수 상한 · 자기 혼자뿐인
// 칸) 가운데(옮기기)로 물러난다. Nabla pane 의 가운데는 칸을 받지 않는다 — 모델이 Chat 옆 자리로 돌리므로(D660) 놓을 자리 표시(`shown`)는 오른쪽 반이다
function dropOutcome(layout, item, paneId, zone) {
  const center = () => (item.kind === 'tab' ? moveTab(layout, item.id, paneId) : mergedLayout(layout, item.id, paneId))
  let next = zone === 'center' ? center()
    : item.kind === 'tab' ? splitWithTab(layout, paneId, item.id, zone) : movedLayout(layout, item.id, paneId, zone)
  let at = zone
  if (next === layout && zone !== 'center') { next = center(); at = 'center' }
  if (next === layout) return null
  return { zone: at, shown: at === 'center' && nablaPane(layout)?.id === paneId ? 'right' : at }
}

function applyDrop(item, paneId, zone) {
  if (zone === 'center') {
    if (item.kind === 'tab') moveWebTab(item.id, paneId)
    else mergePane(item.id, paneId)
  } else if (item.kind === 'tab') splitWebTab(paneId, item.id, zone)
  else movePane(item.id, paneId, zone)
}

// 분할선 — 끌거나(포인터 잡기) 화살표 키로 비율을 바꾼다. 끄는 동안은 웹 뷰를 숨긴다(네이티브 뷰는 따라 움직이는 데 한 박자 늦고, 그
// 위를 지나는 포인터를 페이지가 받는다). 끄는 동안의 비율은 부모 분할의 상태로만 쥐고 놓을 때 저장한다.
// 끝은 문서에서 듣는다(캡처) — 손잡이가 끄는 도중에 사라지면(한쪽 pane 의 칸이 닫히거나 무너져 분할이 접혔다) 잡기를 잃은 사건이 문서로
// 가기 때문이다. 사라질 때도 걷는다 — 덮개(`divider:<id>`)가 남으면 다시 실을 때까지 모든 뷰가 숨는다.
function PaneDivider({ split, box, ratio, onDrag }) {
  const row = split.dir === 'row'
  const stop = useRef(null)
  useEffect(() => () => stop.current?.(false), [])
  const span = () => {
    const rect = box.current?.getBoundingClientRect()
    return rect ? (row ? rect.width : rect.height) : 0
  }
  const commit = (value) => setSplitRatio(split.id, clampRatio(split, span(), value))
  const onPointerDown = (event) => {
    if (event.button !== 0 || !box.current) return
    event.preventDefault()
    stop.current?.(false)
    const handle = event.currentTarget
    const pointer = event.pointerId
    const rect = box.current.getBoundingClientRect()
    const total = row ? rect.width : rect.height
    const cover = `divider:${split.id}`
    let last = null
    let done = false
    handle.setPointerCapture?.(pointer)
    setBrowserCover(cover, true)
    const move = (moved) => {
      const offset = row ? moved.clientX - rect.left : moved.clientY - rect.top
      last = clampRatio(split, total, (offset - DIVIDER / 2) / Math.max(1, total - DIVIDER))
      onDrag(last)
    }
    // keep — 놓아서 끝났다(비율을 저장한다). 손잡이가 사라져 끝나면 저장할 분할도 그릴 상태도 없다
    const end = (keep = true) => {
      if (done) return
      done = true
      stop.current = null
      handle.removeEventListener('pointermove', move)
      for (const type of ['pointerup', 'pointercancel', 'lostpointercapture']) document.removeEventListener(type, ended, true)
      if (keep && last !== null) setSplitRatio(split.id, last)
      if (keep) onDrag(null)
      setBrowserCover(cover, false)
    }
    const ended = (finished) => { if (finished.pointerId === pointer) end() }
    stop.current = end
    handle.addEventListener('pointermove', move)
    for (const type of ['pointerup', 'pointercancel', 'lostpointercapture']) document.addEventListener(type, ended, true)
  }
  const onKeyDown = (event) => {
    const [less, more] = row ? ['ArrowLeft', 'ArrowRight'] : ['ArrowUp', 'ArrowDown']
    const next = event.key === less ? ratio - KEY_STEP : event.key === more ? ratio + KEY_STEP
      : event.key === 'Home' ? 0 : event.key === 'End' ? 1 : null
    if (next === null) return
    event.preventDefault()
    commit(next)
  }
  return (
    <div role="separator" aria-orientation={row ? 'vertical' : 'horizontal'} aria-label="Resize panes" tabIndex={0}
      aria-valuenow={Math.round(ratio * 100)} aria-valuemin={10} aria-valuemax={90}
      onPointerDown={onPointerDown} onKeyDown={onKeyDown} onDoubleClick={() => commit(0.5)}
      className={`group shrink-0 flex items-stretch justify-center outline-none ${row ? 'w-1.5 cursor-col-resize' : 'h-1.5 flex-col cursor-row-resize'}`}>
      <div className={`bg-line group-hover:bg-blue group-focus-visible:bg-blue ${row ? 'w-px' : 'h-px'}`} />
    </div>
  )
}

function SplitNode({ split, ctx }) {
  const box = useRef(null)
  const [dragRatio, setDragRatio] = useState(null)
  const ratio = dragRatio ?? split.ratio
  const row = split.dir === 'row'
  return (
    <div ref={box} data-testid="pane-split" data-dir={split.dir} className={`flex ${row ? 'flex-row' : 'flex-col'} flex-1 min-w-0 min-h-0`}>
      <div className="flex min-w-0 min-h-0" style={{ flex: `${ratio} 1 0%` }}><PaneNode node={split.first} ctx={ctx} /></div>
      <PaneDivider split={split} box={box} ratio={ratio} onDrag={setDragRatio} />
      <div className="flex min-w-0 min-h-0" style={{ flex: `${1 - ratio} 1 0%` }}><PaneNode node={split.second} ctx={ctx} /></div>
    </div>
  )
}

function PaneNode({ node, ctx }) {
  return node.kind === 'split' ? <SplitNode key={node.id} split={node} ctx={ctx} /> : <PaneFrame key={node.id} pane={node} ctx={ctx} />
}

// 웹 칸 뷰의 자리 — Chat 이 보이는 동안 자리를 셸에 알린다(셸은 이 사각형에 뷰를 놓는다). 네이티브 뷰는 HTML 위에 그려져 덮인 동안 숨으므로 칸의 제목만 그린다.
// 셸이 없는 웹의 칸은 HTML 안의 그림이라 메뉴 · 창이 그 위에 그대로 뜨고 덮개가 필요 없다(D554)
const ENGINE_STATES = new Set(['live', 'failed', 'crashed', 'restored'])

function WebViewport({ webTab, enabled, covered }) {
  const ref = useRef(null)
  const native = hasBrowserBridge()
  const hidden = native && covered
  useLayoutEffect(() => (enabled && ref.current ? registerViewport(webTab.id, ref.current) : undefined), [enabled, webTab.id])
  return (
    <div ref={ref} data-testid="web-pane" data-page-view="" className="flex-1 min-h-0 relative bg-bg">
      {webTab.state === 'empty' && !hidden && <EmptyState icon={IconGlobe} title="Enter a web address" />}
      {hidden && <div className="p-8 text-center text-sm text-mut">{webTabTitle(webTab)}</div>}
      {!native && ENGINE_STATES.has(webTab.state) && <PageSurface tabId={webTab.id} label={webTabTitle(webTab)} />}
    </div>
  )
}

function PaneFrame({ pane, ctx }) {
  const { model, names, multi, active, covered, setAnchor, appAnchor, toastHost, toastPane } = ctx
  const body = useRef(null)
  const home = pane.tabs.includes(NABLA)
  const app = isAppTab(pane.active)
  const webTab = !home && !app ? rowOf(model.webTabs, pane.active) : null
  const dialog = webTab ? model.dialogs.find((row) => row.tab === webTab.id) : null
  const prompt = webTab ? model.prompts.find((row) => row.tab === webTab.id) : null
  const label = names.get(pane.id) || 'Browser tabs'
  const onDragOver = (event) => {
    const item = currentDrag()
    if (!item || !isPaneDrag(event) || !body.current) return
    const rect = body.current.getBoundingClientRect()
    const outcome = dropOutcome(model.layout, item, pane.id, dropZoneAt(rect, { x: event.clientX, y: event.clientY }))
    if (!outcome) { setDropHover(null); return }
    event.preventDefault()
    event.dataTransfer.dropEffect = 'move'
    setDropHover({ kind: 'body', paneId: pane.id, zone: outcome.shown,
      rect: { x: Math.round(rect.left), y: Math.round(rect.top), width: Math.round(rect.width), height: Math.round(rect.height) } })
  }
  const onDrop = (event) => {
    const item = currentDrag()
    if (!item || !isPaneDrag(event) || !body.current) return
    event.preventDefault()
    const outcome = dropOutcome(model.layout, item, pane.id, dropZoneAt(body.current.getBoundingClientRect(), { x: event.clientX, y: event.clientY }))
    if (outcome) applyDrop(item, pane.id, outcome.zone)
    endDrag()
  }
  const onDragLeave = (event) => {
    if (!body.current?.contains(event.relatedTarget)) setDropHover(null)
  }
  const canSplit = Boolean(webTab) && pane.tabs.length > 1 && panes(model.layout).length < MAX_PANES
  // Nabla pane 은 띠도 이름도 없는 자리다 — 그 위에 겹치는 대화 층이 `Chat` 이라는 이름의 구역이다(D660)
  return (
    <div data-testid="browser-pane" data-pane-id={pane.id} role={home ? undefined : 'group'} aria-label={home ? undefined : label.replace(' tabs', ' pane')}
      className="flex flex-col flex-1 min-w-0 min-h-0"
      onPointerDownCapture={() => focusPane(pane.id)} onFocusCapture={() => focusPane(pane.id)}>
      {!home && <BrowserStrip pane={pane} model={model} label={label} multi={multi} focused={model.layout.focused === pane.id}
        hosts={pane.id === toastPane} toastHost={toastHost} />}
      {webTab ? (
        <div ref={body} role="tabpanel" id={`browser-panel-${webTab.id}`} aria-labelledby={`browser-tab-${webTab.id}`}
          className="flex flex-col flex-1 min-h-0 min-w-0" onDragOver={onDragOver} onDrop={onDrop} onDragLeave={onDragLeave}>
          <WebToolbar key={webTab.id} webTab={webTab} paneId={pane.id} canSplit={canSplit} />
          {/* 페이지의 대화상자 · 마이크와 카메라 묻기 — 이 pane 의 고른 칸의 것만, 웹 자리(뷰) 밖의 도구 줄 아래에 하나씩.
              대화상자는 사람이 쓰는 pane(초점 pane)일 때만 키를 가져간다 */}
          {dialog && <PageDialog key={dialog.id} dialog={dialog} takeFocus={model.layout.focused === pane.id} />}
          {!dialog && prompt && <PermissionBar key={prompt.id} prompt={prompt} />}
          <WebViewport webTab={webTab} enabled={active} covered={covered} />
        </div>
      ) : app ? (
        // 앱 칸은 자리만 둔다 — 몸통은 트리 밖의 그 칸의 층(AppTabLayer)이 이 자리에 겹친다
        <div ref={body} className="flex flex-1 min-h-0 min-w-0" onDragOver={onDragOver} onDrop={onDrop} onDragLeave={onDragLeave}>
          <div ref={appAnchor(pane.active)} data-testid="app-pane-body" className="flex-1 min-h-0 min-w-0" />
        </div>
      ) : (
        <div ref={body} className="flex flex-1 min-h-0 min-w-0" onDragOver={onDragOver} onDrop={onDrop} onDragLeave={onDragLeave}>
          <div ref={setAnchor} data-testid="nabla-pane-body" className="flex-1 min-h-0 min-w-0" />
        </div>
      )}
    </div>
  )
}

// 앱 칸 하나의 층 — 칸이 배치에 있는 동안 늘 마운트돼 있고, 그 칸이 제 pane 의 고른 칸일 때만(`anchor` 가 있을 때) 그 자리에 겹쳐 보인다. 자리를 재는 방식은
// 위 Nabla 대화 층과 같다. 끄는 동안은 포인터를 받지 않아 놓기가 아래 몸통에 닿는다
function AppTabLayer({ tabId, Body, anchor, root, layout, drag, onFocus }) {
  const layer = useRef(null)
  useLayoutEffect(() => {
    const box = root.current
    const el = layer.current
    if (!box || !el || !anchor) return undefined
    const place = () => {
      const a = anchor.getBoundingClientRect()
      const r = box.getBoundingClientRect()
      el.style.left = `${a.left - r.left}px`
      el.style.top = `${a.top - r.top}px`
      el.style.width = `${a.width}px`
      el.style.height = `${a.height}px`
    }
    place()
    const observer = new ResizeObserver(place)
    observer.observe(anchor)
    observer.observe(box)
    return () => observer.disconnect()
  }, [anchor, root, layout])
  return (
    <div ref={layer} role="tabpanel" id={`browser-panel-${tabId}`} aria-labelledby={`browser-tab-${tabId}`} data-testid="app-tab-layer"
      className={`absolute z-sticky flex flex-col min-h-0 min-w-0 ${anchor ? '' : 'hidden'} ${drag ? 'pointer-events-none' : ''}`}
      onPointerDownCapture={onFocus} onFocusCapture={onFocus}>
      <Shown when={!!anchor}><Body tabId={tabId} /></Shown>
    </div>
  )
}

// 놓을 자리 표시 — 가장자리면 그 반쪽, 가운데면 몸통 전체. 작업 영역 위의 층 하나다(대화 층보다 위)
function DropIndicator({ hover, origin }) {
  if (hover?.kind !== 'body' || !origin) return null
  const { x, y, width, height } = hover.rect
  const half = { left: { x, y, width: width / 2, height }, right: { x: x + width / 2, y, width: width / 2, height },
    top: { x, y, width, height: height / 2 }, bottom: { x, y: y + height / 2, width, height: height / 2 } }[hover.zone] || { x, y, width, height }
  return (
    <div aria-hidden="true" data-testid="pane-drop-indicator" data-zone={hover.zone}
      className="absolute z-overlay pointer-events-none rounded-md border-2 border-blue bg-blue/10"
      style={{ left: half.x - origin.left, top: half.y - origin.top, width: half.width, height: half.height }} />
  )
}

export default function BrowserChat({ active = true, children }) {
  const model = useBrowserStrip()
  const covered = useBrowserCovered()
  const { drag, hover } = usePaneDrag()
  const root = useRef(null)
  const layer = useRef(null)
  const [anchor, setAnchor] = useState(null)
  const layout = model.layout
  const home = nablaPane(layout)
  const webVisible = active && activeWebTabs(layout).length > 0
  const multi = panes(layout).length > 1
  // 토스트 자리 · 내려받기 표시를 드는 띠 — DOM 순서로 첫 웹 pane(D660). 없으면 내려받기 표시는 창 아래 가운데에 뜬다
  const toastPane = panes(layout).find((pane) => !pane.tabs.includes(NABLA))?.id || null
  // 앱 칸 — 이름표와 종류는 appTabs.js 의 대장, 자리(고른 칸의 pane 몸통)는 칸마다 하나인 안정된 콜백 ref 가 채운다(렌더마다 새 함수면 React 가 ref 를
  // null → 요소로 다시 불러 자리 지도를 끝없이 바꾼다)
  const appInfo = useAppTabs()
  const placedApps = appTabs(layout)
  const [anchors, setAnchors] = useState(() => new Map())
  const anchorRefs = useRef(new Map())
  const appAnchor = useCallback((tabId) => {
    let ref = anchorRefs.current.get(tabId)
    if (!ref) {
      ref = (el) => setAnchors((current) => {
        if ((current.get(tabId) || null) === el) return current
        const next = new Map(current)
        if (el) next.set(tabId, el)
        else next.delete(tabId)
        return next
      })
      anchorRefs.current.set(tabId, ref)
    }
    return ref
  }, [])
  const placedKey = placedApps.join(' ')
  useEffect(() => {
    for (const id of [...anchorRefs.current.keys()]) if (!placedApps.includes(id)) anchorRefs.current.delete(id)
  }, [placedKey])  // eslint-disable-line react-hooks/exhaustive-deps

  useLayoutEffect(() => {
    setBrowserVisible(active)
    return () => { setBrowserVisible(false); setBrowserToastHost(null) }
  }, [active])
  useEffect(() => {
    const show = () => showNabla()
    window.addEventListener(SHOW_NABLA, show)
    return () => window.removeEventListener(SHOW_NABLA, show)
  }, [])
  // 런타임이 남의 내용을 가두는 상자(HTML · PDF 미리보기 따위의 iframe)를 누르면 이 문서에는 pointerdown 이 오지 않는다. 대신 창이 초점을 잃으므로 그때 초점이
  // 층 안의 iframe 으로 갔으면 home pane 을 초점 pane 으로 삼는다 - 그래야 옆 웹 칸의 대화상자가 Chat 에서 쓰던 키보드를 빼앗지 않는다
  const homeId = home?.id || null
  useEffect(() => {
    if (!homeId) return undefined
    let timer = null
    const inLayer = () => {
      const el = document.activeElement
      return Boolean(el && el.tagName === 'IFRAME' && layer.current?.contains(el))
    }
    const onBlur = () => {
      clearTimeout(timer)
      // 크로미움은 blur 때 이미 iframe 을 activeElement 로 둔다 - 그 자리에서 바로 고른다. 미뤄 고르면 그 사이 셸이 알린 다른 칸의 초점을 덮는다.
      // 아직 옮겨 가지 않은 판(다른 엔진)만 한 틱 뒤에 다시 본다
      if (inLayer()) { focusPane(homeId); return }
      timer = setTimeout(() => { if (inLayer()) focusPane(homeId) }, 0)
    }
    window.addEventListener('blur', onBlur)
    return () => { clearTimeout(timer); window.removeEventListener('blur', onBlur) }
  }, [homeId])
  // pane 이 크기는 그대로인 채 자리만 바뀔 수 있다(두 pane 을 맞바꿀 때) — 그리기마다 셸에 보낼 자리를 다시 잰다(같으면 보내지 않는다)
  useLayoutEffect(() => { scheduleViews() })

  // 대화 층을 Nabla pane 몸통의 자리에 겹친다 — 크기가 바뀌면 다시 잰다. Nabla pane 은 Nabla 하나만 들어(D660) 층은 Chat 이 보이는 동안 늘 보인다
  useLayoutEffect(() => {
    const box = root.current
    const el = layer.current
    if (!box || !el || !anchor) return undefined
    const place = () => {
      const a = anchor.getBoundingClientRect()
      const r = box.getBoundingClientRect()
      el.style.left = `${a.left - r.left}px`
      el.style.top = `${a.top - r.top}px`
      el.style.width = `${a.width}px`
      el.style.height = `${a.height}px`
    }
    place()
    const observer = new ResizeObserver(place)
    observer.observe(anchor)
    observer.observe(box)
    return () => observer.disconnect()
  }, [anchor, layout])

  const ctx = { model, names: tablistNames(layout), multi, active, covered, setAnchor, appAnchor, toastHost: webVisible, toastPane }
  const origin = hover ? root.current?.getBoundingClientRect() : null
  return (
    <div ref={root} className="relative flex flex-col h-full min-h-0 min-w-0" data-testid="browser-workspace">
      {model.error && <div role="alert" className="shrink-0 px-4 py-2 text-sm text-err">{browserError(model.error)}</div>}
      <div className="flex flex-1 min-h-0 min-w-0">
        <PaneNode node={layout.root} ctx={ctx} />
      </div>
      <div ref={layer} role="region" aria-label="Chat"
        className={`absolute z-sticky flex flex-col min-h-0 min-w-0 ${drag ? 'pointer-events-none' : ''}`}
        onPointerDownCapture={() => home && focusPane(home.id)} onFocusCapture={() => home && focusPane(home.id)}>
        {children()}
      </div>
      {!toastPane && <DownloadIndicator downloads={model.downloads || []} floating />}
      {placedApps.map((id) => {
        const kind = appInfo.has(id) ? appTabKind(id) : null
        return kind ? (
          <AppTabLayer key={id} tabId={id} Body={kind.Body} anchor={anchors.get(id) || null} root={root} layout={layout} drag={drag}
            onFocus={() => { const pane = panes(layout).find((p) => p.tabs.includes(id)); if (pane) focusPane(pane.id) }} />
        ) : null
      })}
      <DropIndicator hover={hover} origin={origin} />
    </div>
  )
}
