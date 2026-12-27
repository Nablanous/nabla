// 스웜 지도(D765) — 스웜 하나를 노드와 선으로. 코디네이터 → 에이전트 → 세션 → 합치기가 왼쪽에서 오른쪽으로 선다(자리는 lib/swarmLayout.js).
//
// 읽는 화면이라 노드를 옮기지 못하고, 왼쪽 끌기는 캔버스를 옮긴다(팀 캔버스의 상자 고르기가 여기에는 없다). 스웜이 자라면 화면에 맞춰 따라가되,
// 사람이 한 번 옮기거나 확대하면 멈춘다 — 화면 맞춤 단추를 누르면 다시 따라간다. 옆 칸을 읽는 동안에도 따라가지 않는다(돌기 전의 설계도는 작아서 늘 다 보인다).
// 한 줄에 몇 칸을 세울지도 지도가 놓인 칸의 크기로 고른다(`shapeOf`). 옆 칸이 열려 좁아진 동안에는 다시 고르지 않는다 — 읽는 사이에 타일이 옮겨 서면 안 된다.
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import '@xyflow/react/dist/style.css'
import { Background, Controls, getViewportForBounds, Panel, ReactFlow, useStore, ViewportPortal } from '@xyflow/react'
import { swarmNodeTypes } from './SwarmNodes.jsx'
import SwarmWires from './SwarmWires.jsx'
import { deskOf, isOver, laneById, mergeOf, PLAN, seatById, seatName, sessionsBySeat, sessionTime } from '../../lib/swarm.js'
import { layoutSwarm, relationEdges, shapeOf } from '../../lib/swarmLayout.js'
import { ranBy, swarmModelLabel } from '../../lib/swarmLabels.js'

const ZOOM = [0.08, 1.5]
const PAD = 0.05
const HEADED = { top: '72px', right: '5%', bottom: '5%', left: '5%' }      // 왼쪽 위의 머리(`header`)가 카드를 덮지 않게
const EDGE_ROOM = 28                                        // 고른 카드가 화면 가장자리에서 이만큼은 떨어지게 옮긴다(px)
const LEFT_ROOM = 60                                        // 왼쪽 아래에는 확대 단추가 있다
const CLICKABLE = { pointerEvents: 'all' }                  // 고를 수도 끌 수도 없는 노드는 xyflow 가 누름을 막는다 — 안의 단추가 눌리게 연다
const BACKDROP = { pointerEvents: 'none' }                  // 판은 바탕이다 — 그 위를 끌면 캔버스가 옮겨진다

// 고른 것이 선 노드 — 줄 선 조각은 코디네이터 카드 안에 있다
const pickedNode = (pick) => (!pick ? null : pick.type === 'seat' ? `seat:${pick.id}` : pick.type === 'piece' ? 'desk' : pick.type === 'session' ? pick.id : pick.type)

// 멀리서 볼수록 글이 커지고 말은 준다 — 크기는 index.css 의 `.swarm-map[data-zoom]` 이 정한다. 단이 바뀔 때만 다시 그린다
const zoomStep = (state) => { const z = state.transform[2]; return z >= 0.85 ? 'near' : z >= 0.7 ? 'mid' : 'far' }
function ZoomStep({ wrap }) {
  const step = useStore(zoomStep)
  useLayoutEffect(() => { if (wrap.current) wrap.current.dataset.zoom = step }, [step, wrap])
  return null
}

/** `header` 는 캔버스 왼쪽 위에 뜨는 한 줄이다(Studio 의 팀 이름). */
export default function SwarmMap({ doc, roster = [], models = [], pick = null, onPick, runDone = false, header = null }) {
  const [expanded, setExpanded] = useState(false)
  const [flow, setFlow] = useState(null)
  const [room, setRoom] = useState(null)                    // 지도가 놓인 칸 `{ w, h }` — 재기 전에는 그리지 않는다(칸 수가 바뀌며 타일이 옮겨 서는 것이 보인다)
  const [asked, setAsked] = useState(0)                     // 화면 맞춤 단추를 누른 횟수
  const wrap = useRef(null)
  const shape = useRef(null)
  const held = useRef(false)                                // 사람이 옮겼다 — 자라도 따라가지 않는다. `onMove` 로만 센다(`onMoveStart` 는 카드를 누르기만 해도 온다)
  const still = doc?.phase === PLAN
  const agents = useMemo(() => new Map((roster || []).map((a) => [a.id, a])), [roster])
  const plan = useMemo(() => {
    shape.current = shapeOf(doc, room, shape.current, held.current)
    return layoutSwarm(doc, { expanded, cols: shape.current.cols })
  }, [doc, expanded, room])
  const measure = useCallback(() => {
    const { clientWidth: w, clientHeight: h } = wrap.current || {}
    if (w && h) setRoom((was) => (was && was.w === w && was.h === h ? was : { w, h }))
  }, [])
  useLayoutEffect(measure, [measure])
  const expand = useCallback(() => setExpanded(true), [])
  const more = useCallback(() => onPick({ type: 'desk', tab: 'pieces' }), [onPick])
  const id = pickedNode(pick)

  const nodes = useMemo(() => {
    const desk = deskOf(doc, { runDone })
    const merge = mergeOf(doc, { runDone })
    const kin = pick?.type === 'session' ? pick.item : pick?.type === 'piece' ? pick.id : null
    return plan.nodes.map((n) => {
      const picked = n.id === id && pick.type !== 'piece'
      let data
      if (n.type === 'session') {
        const s = n.data.session
        const mine = !!kin && s.item.id === kin
        data = { ...n.data, name: seatName(seatById(doc, s.seat)), picked, kin: mine, onPick,
          sig: [s.state, s.seconds ?? '', s.mark, s.item.title, n.data.density, picked, mine, sessionTime({ ...s, start: 0 })].join('|') }
      } else if (n.type === 'field') data = { ...n.data, name: seatName(n.data.seat), picked: pick?.type === 'session' ? pick.id : null, kin, onPick }
      else if (n.type === 'seat') {
        const { seat } = n.data
        const lane = laneById(doc, seat.lane)
        const ran = runDone || isOver(doc) ? ranBy(seat, sessionsBySeat(doc).get(seat.id), models) : ''
        data = { seat, lane, ran, agent: agents.get(seat.agent) || null, modelLabel: swarmModelLabel(seat, models), picked, onPick,
          sig: [ran, seatName(seat), seat.specialist, seat.error, seat.active, seat.done, seat.closed || '', lane?.state, lane?.remaining, lane?.reopens_at, lane?.reason, lane?.aside && lane.active, swarmModelLabel(seat, models), agents.has(seat.agent), picked].join('|') }
      } else if (n.type === 'desk') data = { ...n.data, desk: doc.desk, agent: agents.get(doc.desk?.agent) || null, ...desk, plan: still, over: runDone || isOver(doc), picked, piece: pick?.type === 'piece' ? pick.id : null, onPick, onMore: more }
      else if (n.type === 'merge') data = { ...merge, collect: doc.spec?.merge === 'collect', plan: still, picked, onPick }
      else data = { ...n.data, onPick, onExpand: expand }
      const lane = n.type === 'lane'
      return { id: n.id, type: n.type, position: { x: n.x, y: n.y }, width: n.w, height: n.h, measured: { width: n.w, height: n.h },
        style: lane ? BACKDROP : CLICKABLE, data, zIndex: lane ? -1 : picked ? 2 : 1 }
    })
  }, [plan, doc, still, agents, models, id, pick, onPick, runDone, expand, more])

  const kin = useMemo(() => (pick?.type === 'session' ? relationEdges(doc, pick.id, plan) : []), [doc, plan, pick])

  const fit = useCallback((ms = 0) => {
    const box = wrap.current?.getBoundingClientRect()
    if (!flow || !box?.width || !box.height || !plan.width) return
    flow.setViewport(getViewportForBounds({ x: 0, y: 0, width: plan.width, height: plan.height }, box.width, box.height, ZOOM[0], 1, header ? HEADED : PAD), { duration: ms })
  }, [flow, plan.width, plan.height, !!header])  // eslint-disable-line react-hooks/exhaustive-deps
  const fitRef = useRef(fit)
  fitRef.current = fit

  // 자라면 따라간다 — 처음 한 번은 바로, 그 뒤는 부드럽게. 화면 맞춤 단추를 누르면(`asked` 가 는다) 옆 칸이 열려 있어도 지금 칸에 맞춘다
  const started = useRef(false)
  const answered = useRef(0)
  useEffect(() => {
    if (!flow || held.current || (started.current && pick && !still && asked === answered.current)) return
    fit(started.current ? 260 : 0)
    started.current = true
    answered.current = asked
  }, [fit, asked])  // eslint-disable-line react-hooks/exhaustive-deps

  // 옆 칸이 열려 좁아져도 고른 카드는 보여야 한다 — 가려졌으면 그만큼만 민다. 닫히면 원래 맞춤으로 돌아간다
  const reveal = useCallback(() => {
    const at = id && plan.at(id)
    const box = wrap.current?.getBoundingClientRect()
    if (!flow || !at || !box) return
    const v = flow.getViewport()
    const [l, t, r, b] = [at.x * v.zoom + v.x, at.y * v.zoom + v.y, (at.x + at.w) * v.zoom + v.x, (at.y + at.h) * v.zoom + v.y]
    const dx = r > box.width - EDGE_ROOM ? box.width - EDGE_ROOM - r : l < LEFT_ROOM ? LEFT_ROOM - l : 0
    const dy = b > box.height - EDGE_ROOM ? box.height - EDGE_ROOM - b : t < EDGE_ROOM ? EDGE_ROOM - t : 0
    if (dx || dy) flow.setViewport({ x: v.x + dx, y: v.y + dy, zoom: v.zoom }, { duration: 200 })
  }, [flow, plan, id])
  const revealRef = useRef(reveal)
  revealRef.current = reveal
  const pickRef = useRef(id)
  pickRef.current = id
  useEffect(() => { if (id) revealRef.current() }, [id])
  useEffect(() => {
    const el = wrap.current
    if (!el || typeof ResizeObserver === 'undefined') return undefined
    let tall = 0                                            // 높이가 바뀌면(끝나서 결과 칸이 섰다) 옆 칸이 열려 있어도 다시 맞춘다
    const watch = new ResizeObserver(([box]) => {
      const { height } = box.contentRect
      const grew = tall && Math.abs(height - tall) > 1
      tall = height
      if (still || !pickRef.current) measure()
      if (!held.current && (still || !pickRef.current || grew)) fitRef.current(0)
      else if (pickRef.current) revealRef.current()
    })
    watch.observe(el)
    return () => watch.disconnect()
  }, [still, measure])

  return (
    <div ref={wrap} className="swarm-map relative h-full w-full" data-testid="swarm-map" data-density={plan.density}>
      {room && <ReactFlow nodes={nodes} nodeTypes={swarmNodeTypes} onInit={setFlow}
        nodesDraggable={false} nodesConnectable={false} connectOnClick={false} elementsSelectable={false} nodesFocusable={false} edgesFocusable={false}
        panOnDrag minZoom={ZOOM[0]} maxZoom={ZOOM[1]} zoomOnDoubleClick={false} deleteKeyCode={null} selectionKeyCode={null} multiSelectionKeyCode={null}
        proOptions={{ hideAttribution: true }}
        onMove={(event) => { if (event) held.current = true }}
        onPaneClick={() => onPick(null)}>
        <ZoomStep wrap={wrap} />
        <ViewportPortal><SwarmWires edges={plan.edges} kin={kin} still={runDone} /></ViewportPortal>
        <Background gap={24} size={1.5} />
        {header && <Panel position="top-left" className="canvas-header-panel">{header}</Panel>}
        <Controls showInteractive={false} onZoomIn={() => { held.current = true }} onZoomOut={() => { held.current = true }} onFitView={() => { held.current = false; measure(); setAsked((n) => n + 1) }} />
      </ReactFlow>}
    </div>
  )
}
