// Obsidian 스타일 지식 그래프 — 기억과 개념은 동그란 점, 링크는 가는 줄기로만 선다. 그림에는 글이 없다: 가리키면 그 점의 이름이 뜨고 이어진 것만 또렷이
// 남으며, 누르면 그 기억(또는 개념) 안으로 들어간다(GraphPage). 끌면 점이 따라오고, 바탕을 끌면 옮겨 보고, 휠은 커서 자리에서 확대한다.
// 배치는 graphPhysics.js, 그림은 graphDraw.js 가 맡고 여기서는 읽기 · 카메라 · 포인터를 다룬다.
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../api.js'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import IconButton from '../../components/IconButton.jsx'
import MoreButton from '../../components/layout/MoreButton.jsx'
import { IconMinus, IconPlus } from '../../components/icons.jsx'
import { errorText } from '../../lib/errorText.js'
import GraphPage from './GraphPage.jsx'
import { drawGraph } from './graphDraw.js'
import {
  createSimulation,
  fallbackOverview,
  filterGraph,
  fitCamera,
  hitTestNode,
  nodeName,
  settleSimulation,
  stepSimulation,
} from './graphPhysics.js'

const MIN_SCALE = 0.28
const MAX_SCALE = 3.2
const FADE_MS = 140               // 가리킨 것이 또렷해지고 나머지가 물러나는 시간
const FRAME_MS = 6                // 큰 그래프가 화면에서 자리를 잡을 때 한 장면에 쓰는 계산 시간

function readPalette(el) {
  const s = typeof window !== 'undefined' && el ? window.getComputedStyle(el) : null
  const get = (name, fb) => (s?.getPropertyValue(name) || '').trim() || fb
  return { bg: get('--color-panel2', '#f2f2f5'), mut: get('--color-mut', '#48484e'), acc: get('--color-acc', '#0064d1') }
}

// 캔버스를 담은 칸의 크기 - 아직 놓이지 않았거나 숨었으면 null
function boxSize(el) {
  const rect = el?.getBoundingClientRect()
  return rect && rect.width > 40 && rect.height > 40 ? { width: Math.round(rect.width), height: Math.round(rect.height) } : null
}

const calm = () => typeof window !== 'undefined' && Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches)

/** `openId` · `onOpen(node | null)` — 들어간 점. 부르는 쪽이 쥐고 있어 그동안 제 거름과 목록을 접고 창의 머리에 돌아가는 단추를 세운다.
 *  `renderMemory(node)` 는 기억 하나를 목록과 같은 카드로 그린다. */
export default function ObsidianMemoryGraph({
  scope = '',
  place = '',
  q = '',
  tagFilter = '',
  agent = '',
  fallbackMemories = [],
  refreshKey = 0,
  height = 380,
  openId = null,
  onOpen,
  renderMemory,
}) {
  const [served, setServed] = useState(null)               // 서버의 답 - 그 라우트가 없는 옛 서버면 'none' 이고, 그때는 목록의 줄로 그린다
  const [loading, setLoading] = useState(true)
  const [err, setErr] = useState(null)
  const [showConcepts, setShowConcepts] = useState(true)
  const [showOrphans, setShowOrphans] = useState(true)
  const [hoveredId, setHoveredId] = useState(null)
  const [localVersion, setLocalVersion] = useState(0)

  const wrapRef = useRef(null)
  const canvasRef = useRef(null)
  const nameRef = useRef(null)
  const simRef = useRef(null)
  const cameraRef = useRef({ tx: 320, ty: 190, scale: 1 })
  const sizeRef = useRef({ width: 640, height })
  const pixelsRef = useRef(null)         // 캔버스가 덮는 화면 픽셀의 수 - 브라우저가 알려 줄 때만
  const positionsRef = useRef(new Map())
  const layoutKeyRef = useRef('')        // 마지막으로 자리를 잡은 보기 - 같은 보기에서 자료만 바뀌면 점들이 제자리에 남는다
  const paletteRef = useRef(null)
  const rafRef = useRef(0)
  const dragRef = useRef(null)
  const pressedRef = useRef(null)        // 끌지 않고 누른 점 - 바로 뒤의 `click` 이 그 안으로 들어간다
  const hoverRef = useRef(null)
  const focusRef = useRef({ id: null, lit: 0, at: 0 })      // 그림이 비추는 점과 거기까지 온 만큼(0..1)
  const autoFitRef = useRef(true)        // 사람이 옮기거나 확대하기 전까지 카메라가 그래프 전체를 따라간다
  const filteredRef = useRef(null)
  const seqRef = useRef(0)

  hoverRef.current = hoveredId

  // 서버에서 전체 지식 그래프 개요를 읽는다. 찾는 말은 치는 동안 묻지 않고 잠깐 멈추면 묻는다(목록의 검색과 같은 시간)
  const words = q.trim()
  useEffect(() => {
    const mine = ++seqRef.current
    setLoading(true)
    setErr(null)
    const t = setTimeout(() => {
      api.memoryGraphOverview({ scope, place, q: words, tags: tagFilter, agent, includeConcepts: true, limit: 240 })
        .then((doc) => {
          if (mine !== seqRef.current) return
          setServed(doc && typeof doc === 'object' && Array.isArray(doc.nodes) && Array.isArray(doc.links) ? doc : 'none')
        })
        .catch((e) => {
          if (mine !== seqRef.current) return
          if (!e?.status || e.status === 404 || e.status === 405) setServed('none')
          else setErr(errorText(e, { doing: 'load the knowledge graph' }))
        })
        .finally(() => {
          if (mine === seqRef.current) setLoading(false)
        })
    }, words ? 120 : 0)
    return () => clearTimeout(t)
  }, [scope, place, words, tagFilter, agent, refreshKey, localVersion])
  const rawGraph = useMemo(() => (served === 'none' ? fallbackOverview(fallbackMemories) : served), [served, served === 'none' ? fallbackMemories : null]) // eslint-disable-line react-hooks/exhaustive-deps

  const filtered = useMemo(
    () => filterGraph(rawGraph, { showConcepts, showOrphans, query: q }),
    [rawGraph, showConcepts, showOrphans, q],
  )
  filteredRef.current = filtered

  // 들어간 점이 지워졌으면 그래프로 돌아간다
  const open = useMemo(() => (openId && rawGraph?.nodes.find((n) => n.id === openId)) || null, [openId, rawGraph])
  useEffect(() => {
    if (openId && rawGraph && !open) onOpen(null)
  }, [openId, rawGraph, open, onOpen])

  // 이름표 - 가리킨 점의 바로 아래(자리가 없으면 위)에 서고 캔버스 밖으로 나가지 않는다
  const placeName = () => {
    const el = nameRef.current
    const node = simRef.current?.byId.get(hoverRef.current)
    if (!el || !node) return
    const { width, height: h } = sizeRef.current
    const cam = cameraRef.current
    const x = node.x * cam.scale + cam.tx
    const y = node.y * cam.scale + cam.ty
    const off = node.r * cam.scale + 8
    const left = Math.min(Math.max(6, x - el.offsetWidth / 2), width - el.offsetWidth - 6)
    const top = y + off + el.offsetHeight + 6 <= h ? y + off : y - off - el.offsetHeight
    el.style.transform = `translate(${Math.round(left)}px, ${Math.round(Math.max(6, top))}px)`
  }

  const draw = useCallback(() => {
    const canvas = canvasRef.current
    const sim = simRef.current
    const cur = filteredRef.current
    const ctx = sim && cur ? canvas?.getContext('2d') : null
    if (!ctx) return
    const { width, height: h } = sizeRef.current
    // 화면의 픽셀에 꼭 맞춘다 - 한 픽셀만 어긋나도 브라우저가 그림을 늘려 가는 줄기가 군데군데 번진다
    const dpr = window.devicePixelRatio || 1
    const exact = dpr <= 2 ? pixelsRef.current : null
    const targetW = exact?.width || Math.round(width * Math.min(2, dpr))
    const targetH = exact?.height || Math.round(h * Math.min(2, dpr))
    if (canvas.width !== targetW || canvas.height !== targetH) {
      canvas.width = targetW
      canvas.height = targetH
    }
    paletteRef.current ||= readPalette(wrapRef.current)
    const { id, lit } = focusRef.current
    drawGraph(ctx, {
      nodes: sim.nodes,
      links: sim.links,
      camera: cameraRef.current,
      palette: paletteRef.current,
      width,
      height: h,
      dpr: targetW / width,
      focus: sim.byId.has(id) ? id : null,
      lit,
      neighbors: cur.neighbors.get(id),
      matched: cur.hasQuery && cur.matched.size > 0 ? cur.matched : null,
    })
    placeName()
  }, [])

  // 화면의 한 장면 - 남은 배치를 밟고, 가리킨 것을 조금씩 비춘다. 둘 다 끝나면 쉰다(유휴 CPU 0%)
  const startLoop = useCallback(() => {
    if (rafRef.current) return
    const tick = (now) => {
      rafRef.current = 0
      const sim = simRef.current
      if (!sim) return
      const until = performance.now() + FRAME_MS
      let moving = stepSimulation(sim)
      if (!dragRef.current) while (moving && performance.now() < until) moving = stepSimulation(sim)
      for (const n of sim.nodes) positionsRef.current.set(n.id, { x: n.x, y: n.y })
      if (moving && autoFitRef.current) cameraRef.current = fitCamera(sim.nodes, sizeRef.current.width, sizeRef.current.height)

      const focus = focusRef.current
      const want = hoverRef.current ? 1 : 0
      if (hoverRef.current) focus.id = hoverRef.current
      const step = calm() ? 1 : Math.min(1, (now - (focus.at || now - 16)) / FADE_MS)
      focus.at = now
      focus.lit = want ? Math.min(1, focus.lit + step) : Math.max(0, focus.lit - step)
      const fading = focus.lit !== want
      if (!fading) focus.at = 0
      if (!want && !fading) focus.id = null

      draw()
      if (moving || fading) rafRef.current = requestAnimationFrame(tick)
    }
    rafRef.current = requestAnimationFrame(tick)
  }, [draw])

  // 보기(거름 · Split · Graph)가 바뀌면 배치를 새로 잡고, 같은 보기에서 자료만 바뀌면(찾기 · 고치기 · 잇기) 있던 점은 제자리에 둔다.
  // 웬만한 그래프는 그리기 전에 다 잡혀 움직이지 않고, 큰 것만 남은 걸음을 화면에서 밟는다
  useEffect(() => {
    cancelAnimationFrame(rafRef.current)
    rafRef.current = 0
    sizeRef.current = boxSize(wrapRef.current) || sizeRef.current
    const { width, height: h } = sizeRef.current
    const key = JSON.stringify([scope, place, tagFilter, agent, showConcepts, showOrphans, width, h])
    const same = key === layoutKeyRef.current
    layoutKeyRef.current = key
    const sim = createSimulation(filtered.nodes, filtered.links, { prevPositions: same ? positionsRef.current : null, width, height: h })
    if (same && simRef.current) sim.alpha = Math.max(sim.alpha, simRef.current.alpha)      // 아직 자리를 잡던 중이면 이어서 잡는다
    const settled = settleSimulation(sim)
    positionsRef.current = new Map(sim.nodes.map((n) => [n.id, { x: n.x, y: n.y }]))
    simRef.current = sim
    if (!same) autoFitRef.current = true
    if (autoFitRef.current) cameraRef.current = fitCamera(sim.nodes, width, h)
    draw()
    if (!settled) startLoop()
    return () => {
      cancelAnimationFrame(rafRef.current)
      rafRef.current = 0
    }
  }, [filtered, height, draw, startLoop]) // eslint-disable-line react-hooks/exhaustive-deps

  // 가리킨 점이 바뀌면 이름표를 그 자리에 두고 나머지를 물린다
  useLayoutEffect(() => {
    placeName()
    startLoop()
  }, [hoveredId, startLoop])

  // 테마(라이트/다크) 전환 시 색을 다시 읽는다
  useEffect(() => {
    if (typeof MutationObserver === 'undefined' || typeof document === 'undefined') return undefined
    const obs = new MutationObserver(() => {
      paletteRef.current = null
      draw()
    })
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'class'] })
    return () => obs.disconnect()
  }, [draw])

  // 컨테이너 크기 변화 감지
  useEffect(() => {
    const el = canvasRef.current
    if (!el) return undefined
    const updateSize = (entries) => {
      const size = boxSize(el)
      if (!size) return
      sizeRef.current = size
      const px = entries?.[0].devicePixelContentBoxSize?.[0]
      pixelsRef.current = px ? { width: px.inlineSize, height: px.blockSize } : null
      if (autoFitRef.current && simRef.current) cameraRef.current = fitCamera(simRef.current.nodes, size.width, size.height)
      draw()
    }
    updateSize()
    if (typeof ResizeObserver === 'undefined') return undefined
    const ro = new ResizeObserver(updateSize)
    try {
      ro.observe(el, { box: 'device-pixel-content-box' })
    } catch {
      ro.observe(el)                    // 화면 픽셀을 알려 주지 않는 브라우저
    }
    return () => ro.disconnect()
  }, [draw])

  const fitView = useCallback(() => {
    const sim = simRef.current
    if (!sim) return
    const { width, height: h } = sizeRef.current
    autoFitRef.current = true
    cameraRef.current = fitCamera(sim.nodes, width, h)
    draw()
  }, [draw])

  const zoomBy = useCallback((factor, center = null) => {
    autoFitRef.current = false
    const cam = cameraRef.current
    const { width, height: h } = sizeRef.current
    const cx = center ? center.x : width / 2
    const cy = center ? center.y : h / 2
    const nextScale = Math.max(MIN_SCALE, Math.min(MAX_SCALE, cam.scale * factor))
    const ratio = nextScale / cam.scale
    cameraRef.current = {
      tx: cx - (cx - cam.tx) * ratio,
      ty: cy - (cy - cam.ty) * ratio,
      scale: nextScale,
    }
    draw()
  }, [draw])

  const enter = (node) => {
    setHoveredId(null)
    onOpen(node)
  }
  // 나오면 포커스가 창 밖으로 떨어지지 않게 그래프로 옮긴다
  const wasOpen = useRef(false)
  useEffect(() => {
    if (!openId && wasOpen.current) wrapRef.current?.focus({ preventScroll: true })
    wasOpen.current = Boolean(openId)
  }, [openId])

  const canvasCoords = (e) => {
    const rect = canvasRef.current?.getBoundingClientRect()
    if (!rect) return { x: 0, y: 0 }
    return { x: e.clientX - rect.left, y: e.clientY - rect.top }
  }
  // 손가락은 점보다 크다 - 둘레를 넉넉히 본다
  const nodeAt = (e, pt) => hitTestNode(simRef.current?.nodes || [], cameraRef.current, pt.x, pt.y, { slop: e.pointerType === 'touch' ? 18 : 8 })

  const onPointerDown = (e) => {
    if (e.button !== 0 || !simRef.current) return
    if (dragRef.current && dragRef.current.pointer !== e.pointerId) return      // 끄는 동안 닿은 둘째 손가락은 보지 않는다
    pressedRef.current = null
    const pt = canvasCoords(e)
    const hit = nodeAt(e, pt)
    canvasRef.current?.setPointerCapture?.(e.pointerId)
    const slack = e.pointerType === 'touch' ? 8 : 3          // 이만큼은 움직여도 누른 것이다
    if (hit) {
      setHoveredId(hit.id)
      dragRef.current = { kind: 'node', pointer: e.pointerId, node: hit, startX: pt.x, startY: pt.y, moved: false, slack }
    } else {
      dragRef.current = { kind: 'pan', pointer: e.pointerId, startX: pt.x, startY: pt.y, origTx: cameraRef.current.tx, origTy: cameraRef.current.ty, moved: false, slack }
    }
  }

  const onPointerMove = (e) => {
    const sim = simRef.current
    if (!sim) return
    const pt = canvasCoords(e)
    const drag = dragRef.current
    if (!drag) {
      const hit = nodeAt(e, pt)
      if ((hit?.id || null) !== hoverRef.current) setHoveredId(hit?.id || null)
      return
    }
    if (drag.pointer !== e.pointerId) return
    if (Math.hypot(pt.x - drag.startX, pt.y - drag.startY) > drag.slack) drag.moved = true
    if (!drag.moved) return
    autoFitRef.current = false
    if (drag.kind === 'node') {
      const cam = cameraRef.current
      drag.node.fx = (pt.x - cam.tx) / cam.scale
      drag.node.fy = (pt.y - cam.ty) / cam.scale
      sim.alpha = Math.max(sim.alpha, 0.25)
      startLoop()
      return
    }
    cameraRef.current = { ...cameraRef.current, tx: drag.origTx + (pt.x - drag.startX), ty: drag.origTy + (pt.y - drag.startY) }
    draw()
  }

  const onPointerUp = (e) => {
    const drag = dragRef.current
    if (drag?.pointer !== e.pointerId) return
    dragRef.current = null
    canvasRef.current?.releasePointerCapture?.(e.pointerId)
    if (drag.kind !== 'node') return
    drag.node.fx = null
    drag.node.fy = null
    if (!drag.moved && e.type === 'pointerup') pressedRef.current = drag.node
    if (e.pointerType === 'touch') setHoveredId(null)
  }
  // 들어가는 것은 손을 뗄 때가 아니라 그 뒤의 `click` 이다 - 먼저 들어가면 손가락 밑에 새로 선 줄이 그 `click` 을 받는다
  const onClick = () => {
    const node = pressedRef.current
    pressedRef.current = null
    if (node) enter(node)
  }

  const onWheel = useCallback((e) => {
    e.preventDefault()
    zoomBy(e.deltaY < 0 ? 1.14 : 0.88, canvasCoords(e))
  }, [zoomBy])

  // passive: false 로 휠 줌이 페이지 스크롤과 충돌하지 않게 연결
  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return undefined
    canvas.addEventListener('wheel', onWheel, { passive: false })
    return () => canvas.removeEventListener('wheel', onWheel)
  }, [onWheel])

  const memoryCount = filtered.nodes.filter((n) => n.node_type !== 'concept').length
  const conceptCount = filtered.nodes.length - memoryCount
  const total = rawGraph?.stats?.memories ?? memoryCount
  const hovered = hoveredId ? filtered.nodes.find((n) => n.id === hoveredId) : null

  return (
    <>
      {open && (
        <GraphPage graph={rawGraph} node={open} onOpen={enter} onBack={() => onOpen(null)} onChanged={() => setLocalVersion((v) => v + 1)} renderMemory={renderMemory} />
      )}
      {/* 들어가 있는 동안에는 숨기기만 한다 - 돌아오면 보던 자리와 확대가 그대로다 */}
      <div className="settings-group overflow-hidden bg-panel2!" hidden={Boolean(open)} data-testid="memory-knowledge-graph">
        <div className="flex items-center gap-1 py-1.5 pl-3 pr-1.5">
          <span className="mr-auto text-xs tabular-nums text-dim" data-testid="memory-kg-stats">
            {memoryCount} {memoryCount === 1 ? 'memory' : 'memories'}
            {showConcepts && conceptCount > 0 ? ` · ${conceptCount} ${conceptCount === 1 ? 'topic' : 'topics'}` : ''}
          </span>
          <IconButton label="Zoom out" icon={IconMinus} size="md" onClick={() => zoomBy(0.84)} data-testid="memory-kg-zoom-out" />
          <IconButton label="Zoom in" icon={IconPlus} size="md" onClick={() => zoomBy(1.18)} data-testid="memory-kg-zoom-in" />
          <MoreButton label="Graph options" testId="memory-kg-options" items={[
            { id: 'topics', label: 'Topics', title: 'Topics and tags that memories share', checked: showConcepts, testId: 'memory-kg-toggle-topics', onSelect: () => setShowConcepts((v) => !v) },
            { id: 'unlinked', label: 'Unlinked memories', title: 'Memories with no links yet', checked: showOrphans, testId: 'memory-kg-toggle-orphans', onSelect: () => setShowOrphans((v) => !v) },
            { type: 'sep' },
            { id: 'fit', label: 'Fit to window', testId: 'memory-kg-fit', onSelect: fitView },
          ]} />
        </div>

        <div
          ref={wrapRef}
          tabIndex={-1}
          className="relative max-h-[58vh] w-full select-none overflow-hidden border-t-0! outline-none! max-md:max-h-[46vh]"
          style={{ height: `${height}px` }}
          data-testid="memory-kg-canvas-wrap"
        >
          <canvas
            ref={canvasRef}
            className="block h-full w-full touch-none"
            style={{ cursor: hoveredId ? 'pointer' : 'grab' }}
            role="img"
            aria-label="Interactive memory knowledge graph"
            data-testid="memory-kg-canvas"
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={onPointerUp}
            onClick={onClick}
            onPointerLeave={() => { if (!dragRef.current) setHoveredId(null) }}
            onDoubleClick={fitView}
          />
          {hovered && (
            <div ref={nameRef} className="menu pointer-events-none absolute left-0 top-0 max-w-[min(20rem,80%)] px-2 py-1 text-xs text-ink" data-testid="memory-kg-name">
              <span className="line-clamp-2 break-words">{nodeName(hovered)}</span>
            </div>
          )}

          {loading && !rawGraph && (
            <div className="absolute inset-0 grid place-items-center bg-panel2/70">
              <ActivityIndicator label="Building knowledge graph" className="text-xs text-dim" />
            </div>
          )}
          {!loading && err && (
            <div className="absolute inset-0 grid place-items-center px-4 text-center">
              <p role="alert" className="text-xs text-err" data-testid="memory-kg-error">{err.line}</p>
            </div>
          )}
          {!loading && !err && filtered.nodes.length === 0 && (
            <div className="pointer-events-none absolute inset-0 grid place-items-center px-4 text-center">
              <p className="text-xs text-dim" data-testid="memory-kg-empty">
                {total > 0 ? 'None of these memories are linked yet' : 'No memories in this view yet'}
              </p>
            </div>
          )}
        </div>
      </div>
    </>
  )
}
