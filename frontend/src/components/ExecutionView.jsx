import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import '@xyflow/react/dist/style.css'
import { ReactFlow, Background, Controls, ControlButton, Panel, applyNodeChanges, ConnectionLineType } from '@xyflow/react'
import { activeEdges, applyLive, buildLayout, edgeLayout, isMethodKind, keepShownPositions, liveMoves, positionSig, runningNodes, splitNodeChanges, dragEndChanges, liveDrags, EDGE_HOVER_COLOR, EDGE_SELECTED_COLOR, EDGE_SELECTED_WIDTH } from '../lib/graph.js'
import { IconTrash, IconCopy, IconDuplicate, IconPlus, IconInfo } from './icons.jsx'
import { aggregateInnerStatus, canInheritEventReason, canInheritEventUsageLimit, eventBeatsLiveSnapshot, innerNodeStatus, isTerminalState, legacyToState, resolveNodeSnapshot, sameSnapshotIteration, stateToStatus, outputTail } from '../lib/liveState.js'
import { extractUsageLimit } from '../lib/format.js'
import { useEscape } from '../lib/useEscape.js'
import { shortcutLabel } from '../lib/shortcuts.js'
import { nodeTypes } from './canvas/BlockTile.jsx'
import { edgeTypes } from './canvas/edges.jsx'
import EdgeLegend from './canvas/EdgeLegend.jsx'
import SelectionBar from './canvas/SelectionBar.jsx'
import CanvasHeader from './canvas/CanvasHeader.jsx'

// 캔버스(ReactFlow) — 구조를 노드·엣지로 그리고 실행 이벤트를 카드 상태로 얹는다. 카드(canvas/BlockTile)·엣지 모양
// (canvas/edges)·범례(canvas/EdgeLegend — Controls 의 Key 단추가 연다)는 D118 R5 에서 따로 떼었다.

// 기본 events 는 모듈 상수로 — 인라인 [] 이면 렌더마다 새 identity 가 되어
// live→computed→setRfNodes 재계산이 연쇄되는 무한 갱신 루프가 된다 (Runs 탭 크래시 원인).
const EMPTY_EVENTS = []
// 기본 issues 도 모듈 상수로 — 인라인이면 매 렌더 새 identity 라 병합 effect 가 헛돈다.
const EMPTY_ISSUES = { errs: new Set(), warns: new Set() }
// 기본 orgInfo 도 모듈 상수(identity 규약 동일)
const EMPTY_ORGINFO = {}
// 기본 선택 id 목록도 모듈 상수 — 인라인 [] 이면 매 렌더 새 identity 라 병합 effect 무한 루프.
const EMPTY_IDS = []
// 기본 로스터도 모듈 상수(같은 규약). 안 넘기는 호출부(Runs·Chat·OrgDrilldown)는 이것을 받아 agentBy 가 헛돌지 않는다.
// export 인 이유: 로스터가 아직 없을 때 넘길 값도 이 하나여야 한다 — 호출부마다 [] 를 선언하면 규약이 두 벌이 된다.
export const EMPTY_ROSTER = []
// 구조가 없을 때의 빈 배치 — 기록에 구조가 없는 run(옛 시대의 run.json · run_start 전의 핸들)도 캔버스가 터지지 않게 한다.
// 모듈 상수라 identity 가 고정이다(병합 effect 가 헛돌지 않는다). posSig 는 positionSig([]) 와 같은 '' 다.
const EMPTY_LAYOUT = Object.freeze({
  rfNodes: [], rfEdges: [], pathPad: { top: 0, right: 0, bottom: 0, left: 0 }, routes: {}, paths: {}, routeEdges: [], posSig: '',
})
// 캔버스 머리(CanvasHeader)가 서면 fitView 가 그만큼 위를 비운다 — 머리 줄 높이(28) + 위 여백(12) + 틈
const HEADER_ROOM = 48

// 드래그 격자 — Background 의 점 간격과 같은 값이라 '점 = 붙는 자리'가 된다.
// 카드가 전부 같은 크기(232×64)라 격자에 붙이면 별도 정렬 없이도 줄이 맞는다.
const GRID = 20
const ARROW_KEYS = new Set(['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'])   // xyflow 가 고른 카드를 옮기는 키(arrowKeyDiffs)
// 끌어 잇는 동안의 선 — 베지에 · 파랑 1.5px 실선 60%(ui-overhaul §8.3 — 파선은 Branch 하나의 뜻이다). 놓으면 엣지가 생기고 그때 라우팅된다
const CONNECTION_LINE = Object.freeze({ stroke: 'var(--color-blue)', strokeWidth: 1.5, opacity: 0.6 })

// 글을 치는 자리인가 - 입력칸 · 선택 상자 · 편집 영역에서는 Space 가 글자다
const isTyping = (t) => t instanceof Element && (/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || t.isContentEditable)
// 누르는 것 자체가 Space 로 눌려야 하는 자리 - 단추 · 링크 따위. 여기서는 Space 의 기본 동작(누르기)을 막지 않는다
const isPressable = (t) => t instanceof Element && !!t.closest('button, a[href], summary, [role="button"], [role="menuitem"], [role="radio"], [role="option"]')

// Space 를 누르고 있는 동안(B17) - 이 동안 왼쪽 끌기는 상자 고르기가 아니라 캔버스 옮기기다. ReactFlow 가 panActivationKeyCode 로 끌기를 바꾸고(상자 고르기는 같이 꺼진다),
// 여기서는 그것이 못 하는 둘을 더한다: 노드 위에서도 옮겨지게 노드 끌기를 끄고, 커서를 손 모양(canvas-panning)으로 바꾼다. 안 보이는 캔버스(다른 탭에 가려진 Studio ·
// Runs)는 건드리지 않는다. 창이 포커스를 잃으면(keyup 을 못 받는다) 푼다.
function useSpaceHeld(wrapRef) {
  const [held, setHeld] = useState(false)
  useEffect(() => {
    const visible = () => !!wrapRef.current && wrapRef.current.offsetParent !== null
    const down = (e) => {
      if (e.code !== 'Space' || isTyping(e.target) || !visible()) return
      // 스크롤 같은 Space 의 기본 동작은 캔버스 안에서만 막는다(밖의 스크롤 영역은 그대로 둔다) - 단추 · 링크처럼 Space 로 눌려야 하는 자리도 막지 않는다
      if (!isPressable(e.target) && wrapRef.current.contains(e.target)) e.preventDefault()
      setHeld(true)
    }
    const up = (e) => { if (e.code === 'Space') setHeld(false) }
    const reset = () => setHeld(false)
    window.addEventListener('keydown', down)
    window.addEventListener('keyup', up)
    window.addEventListener('blur', reset)
    return () => {
      window.removeEventListener('keydown', down)
      window.removeEventListener('keyup', up)
      window.removeEventListener('blur', reset)
    }
  }, [wrapRef])
  return held
}

export default function ExecutionView({
  structure, events = EMPTY_EVENTS, runDetail = null,
  onAddRepository = null,
  onSelectNode, selectedIds = EMPTY_IDS, onToggleNode, onSelectEdge, selectedEdge, onPaneClick,
  onConnect,
  onMove,                 // ([[nodeId, {x, y}], …]) => void — 자리가 굳은 이동(끌기를 놓음 · 화살표 키)의 옮긴 카드 전부. 편집 모드의 부모만 준다(없으면 끌 수 없다)
  onDeleteNodes, onCopyNodes, onDuplicateNodes = null, onBoxSelect = null,
  legend = false,         // Controls 에 범례 Key 단추를 세운다(Studio · Runs)
  layoutNonce = 0, posNonce = 0, issues = EMPTY_ISSUES, fitOnResize = false,
  orgInfo = EMPTY_ORGINFO, onDrill = null,
  roster = EMPTY_ROSTER,  // 로스터 문서 목록 — 카드 얼굴(HarnessLogo)·부제(로스터 name)의 원천(S1 node-edge-diet)
  onAddFrom = null,       // (nodeId) => void — 빈 출력 핸들의 `+`(S10). 편집 모드의 부모만 준다
  onAddNode = null,       // () => void — 빈 캔버스의 주 동작 'Add node'(Node 메뉴를 연다). 편집 모드의 부모만 준다
  header = null,          // { status } — 캔버스 왼쪽 위 머리(겹친 얼굴 · 이름 · 에이전트 수 · 상태 표지, D552). status 는 lib/canvasHeader.js teamStatus 의 값(null 이면 표지 없음). Studio 만 준다 — 그 화면에서는 이름과 run 상태가 이 머리에만 있다
}) {
  // 우클릭 컨텍스트 메뉴 — 편집 모드(onDeleteNodes 존재)에서만. {top,left,ids,below}
  const [menu, setMenu] = useState(null)
  const [keyOpen, setKeyOpen] = useState(false)
  const [flowApi, setFlowApi] = useState(null)
  const wrapRef = useRef(null)
  const menuRef = useRef(null)
  const spaceHeld = useSpaceHeld(wrapRef)
  const [boxActive, setBoxActive] = useState(false)   // 상자로 고르는 중 - 고른 노드 위의 줄을 감춘다
  // 손이 올라간 노드 · 엣지(D570) — { node } 면 그 노드에 닿은 엣지, { edge } 면 그 엣지를 진하게 하고 나머지 엣지는 흐린다. 닿은 엣지가 없는 노드는 아무것도 흐리지 않는다
  const [hover, setHover] = useState(null)
  const editable = !!onDeleteNodes
  // agent_ref → 로스터 문서. 병합 effect 가 노드 data 에 심는다 — BlockTile 이 새 prop 없이 얼굴·부제를 그린다.
  const agentBy = useMemo(() => Object.fromEntries(roster.map((a) => [a.id, a])), [roster])
  // 조직 블록 id 집합 — 평탄화된 내부 노드 이벤트('블록id.내부id')를 블록으로 흡수(D26).
  // 옛 패턴 블록(isMethodKind)도 같이 센다 — 옛 저장 팀·기록을 읽기 전용으로 그릴 때 그 내부 이벤트가 블록에 모이게.
  const compIds = useMemo(
    () => new Set((structure?.graph?.nodes || [])
      .filter((n) => n.kind === 'org' || isMethodKind(n.kind))
      .map((n) => n.id)),
    [structure],
  )
  const live = useMemo(() => {
    // 노드 id 가 constructor, __proto__ 같은 이름이어도 자기 상태만 쓴다.
    const m = Object.create(null)
    const bump = (k) => (m[k] ??= {})
    // '#'=스포너 인스턴스 절단(기존) → '.'=조직 prefix 흡수(신규). 조직 블록이 있는 구조는
    // 노드 id 에 '.' 이 금지되므로(validator 예약) prefix 매칭이 안전하다.
    const base = (n) => {
      const b0 = n.split('#')[0]
      const top = b0.split('.')[0]
      return top !== b0 && compIds.has(top) ? { b: top, inner: b0 } : { b: b0, inner: null }
    }
    // settled=false(라이브 이벤트): 순차 실행 gap 에서 조기 'done' 플리커 방지 —
    // 실패는 즉시 전파하되, 완료 확정은 runDetail(사후 집계)에서만.
    // inner 키는 인스턴스(#i) 포함 원본 id — 스폰 워커들이 한 키로 뭉개지지 않게(적대리뷰).
    const innerMark = (b, innerKey, st, settled) => {
      const c = bump(b)
      c.inner ??= Object.create(null)
      c.inner[innerKey] = st
      c.status = aggregateInnerStatus(c.inner, settled)
    }
    const lastEv = Object.create(null)
    const evRecords = Object.create(null)
    const ensureEvRec = (key) => (evRecords[key] = evRecords[key] || {})
    const noteEv = (key, idx, ev, state) => {
      lastEv[key] = {
        idx,
        ts: ev.ts || null,
        iteration: Number.isFinite(ev.iteration) ? ev.iteration : null,
        state,
      }
    }
    // node_output 이 있는 run 에서는 복제된 node_progress 를 무시한다(검토 3 — 출력 2~3배 중복)
    const hasV2Output = events.some((e) => e.event === 'node_output')
    for (let idx = 0; idx < events.length; idx += 1) {
      const ev = events[idx]
      if (ev.event === 'node_chat') continue   // 노드 대화(S11) — 타일의 상태·출력 꼬리와 무관하다(노드 패널이 그린다). 소비자 넷의 하나
      const n = ev.node
      if (ev.event === 'node_start' && n) {
        const { b, inner } = base(n)
        if (inner) { innerMark(b, n, 'running', false); noteEv(n, idx, ev, 'running') }
        else {
          bump(b); m[b].model = ev.model
          const er = ensureEvRec(n); er.state = 'running'; er.status = 'running'; er.usage_limit = null; er._ul_iteration = null; er.reason = null; er._reason_iteration = null; er.started_at = ev.ts || er.started_at || null
          if (ev.iteration != null) er.iteration = ev.iteration
          noteEv(n, idx, ev, 'running')
        }
      } else if (ev.event === 'node_end' && n) {
        const { b, inner } = base(n)
        const evUl = extractUsageLimit(ev)
        const st = ev.status === 'ok' ? 'done' : evUl ? 'usage_limited' : ev.status
        const stateTok = st === 'done' || st === 'skipped' || st === 'stopped' || st === 'usage_limited' ? st : 'failed'
        if (inner) { innerMark(b, n, st, false); noteEv(n, idx, ev, stateTok) }
        else {
          bump(b); m[b].calls = ev.calls; m[b].model = ev.model
          const er = ensureEvRec(n); er.state = stateTok; er.status = st
          const evIter = Number.isFinite(ev.iteration) ? ev.iteration : null
          if (ev.iteration != null) er.iteration = ev.iteration
          if (evUl) { er.usage_limit = evUl; er._ul_iteration = evIter; er.reason = 'usage_limited'; er._reason_iteration = evIter }
          else {
            er.usage_limit = null; er._ul_iteration = null
            if (er.reason === 'usage_limited') { er.reason = null; er._reason_iteration = null }
          }
          noteEv(n, idx, ev, stateTok)
        }
      } else if (ev.event === 'node_skipped' && n) {
        // 라우터 분기에서 선택 안 된 가지 — 실행 없이 건너뜀 표시
        const { b, inner } = base(n)
        if (inner) { innerMark(b, n, 'skipped', false); noteEv(n, idx, ev, 'skipped') }
        else {
          bump(b)
          const er = ensureEvRec(n)
          const evIter = Number.isFinite(ev.iteration) ? ev.iteration : null
          er.state = 'skipped'; er.status = 'skipped'; er.usage_limit = null; er._ul_iteration = null
          er.reason = ev.reason ?? null; er._reason_iteration = evIter
          if (ev.iteration != null) er.iteration = ev.iteration
          noteEv(n, idx, ev, 'skipped')
        }
      } else if (ev.event === 'spawn' && ev.template) {
        const { b, inner } = base(ev.template)
        if (!inner) {
          bump(b)
          const key = ev.spawn_tag || ev.source || ''
          if (!m[b]._spawnCounts) m[b]._spawnCounts = new Map()
          m[b]._spawnCounts.set(key, Number(ev.instances) || 0)
          if (m[b]._resumedInsts) {
            const prefix = ev.spawn_tag ? `${b}#${ev.spawn_tag}#` : `${b}#`
            for (const rid of [...m[b]._resumedInsts]) {
              if (rid.startsWith(prefix)) m[b]._resumedInsts.delete(rid)
            }
          }
          let spawnSum = 0
          for (const cnt of m[b]._spawnCounts.values()) spawnSum += cnt
          m[b].instances = spawnSum + (m[b]._resumedInsts ? m[b]._resumedInsts.size : 0)
        }
      } else if (ev.event === 'node_state' && n) {
        // 이벤트 v2(D108) — 상태 8종이 정본. 옛 status 어휘도 같이 유지해 옛 소비자(graph.js)를 살린다.
        const { b, inner } = base(n)
        if (inner) {
          const innerSt = innerNodeStatus(ev.state, ev)
          if (innerSt) { innerMark(b, n, innerSt, false); noteEv(n, idx, ev, ev.state) }
        } else {
          bump(b)
          if (n.includes('#') && ev.state === 'skipped' && ev.reason === 'resume') {
            if (!m[b]._resumedInsts) m[b]._resumedInsts = new Set()
            m[b]._resumedInsts.add(n)
            let spawnSum = 0
            if (m[b]._spawnCounts) {
              for (const cnt of m[b]._spawnCounts.values()) spawnSum += cnt
            }
            m[b].instances = spawnSum + m[b]._resumedInsts.size
          }
          const er = ensureEvRec(n)
          const prevIter = Number.isFinite(er.iteration) ? er.iteration : null
          const evIter = Number.isFinite(ev.iteration) ? ev.iteration : null
          const newIter = evIter !== null && prevIter !== null && evIter !== prevIter
          er.state = ev.state
          er.reason = ev.reason ?? null
          er._reason_iteration = evIter
          if (ev.agent_id) er.agent_id = ev.agent_id
          if (ev.iteration != null) er.iteration = ev.iteration
          if (
            ev.state === 'running' || ev.state === 'queued' || ev.state === 'idle'
            || newIter
            || (isTerminalState(ev.state) && ev.reason !== 'usage_limited' && !ev.usage_limit)
          ) {
            er.usage_limit = null
            er._ul_iteration = null
            if (er.status === 'usage_limited') er.status = null
          }
          if (ev.state === 'running') er.started_at = ev.ts || null
          if (ev.reason === 'usage_limited' || ev.usage_limit) {
            er.usage_limit = extractUsageLimit(ev) || er.usage_limit
            er._ul_iteration = evIter
          }
          const s = stateToStatus(ev.state)
          // failed 는 node_end 가 준 정밀 토큰(timeout/parse_error)을 덮지 않는다
          if (s && (ev.state !== 'failed' || !er.status)) er.status = s
          else if (!s) er.status = null
          noteEv(n, idx, ev, ev.state)
        }
      } else if ((ev.event === 'node_output' || (ev.event === 'node_progress' && !hasV2Output)) && n) {
        const { b } = base(n)
        bump(b).tail = outputTail(ev)
      } else if (ev.event === 'permission_required' && n) {
        const { b, inner } = base(n)
        if (inner) { innerMark(b, n, 'waiting', false); noteEv(n, idx, ev, 'waiting') }
        else {
          bump(b)
          const er = ensureEvRec(n); er.state = 'waiting'; er.reason = 'awaiting_permission'; er.status = null
          noteEv(n, idx, ev, 'waiting')
        }
      } else if (ev.event === 'permission_resolved' && n) {
        const { b, inner } = base(n)
        if (inner) {
          if (m[b]?.inner?.[n] === 'waiting') { innerMark(b, n, 'running', false); noteEv(n, idx, ev, 'running') }
        } else {
          bump(b)
          const er = ensureEvRec(n)
          if (er.reason === 'awaiting_permission' || er.state === 'waiting') {
            er.state = 'running'; er.reason = null; er.status = 'running'; noteEv(n, idx, ev, 'running')
          }
        }
      } else if (ev.event === 'approval_required' && n) {
        const { b, inner } = base(n)
        if (!inner) {
          const c = bump(b); c.prompt = ev.prompt
          const er = ensureEvRec(n)
          if (!er.state || er.state === 'running' || er.state === 'queued') { er.state = 'waiting'; er.status = null }
          noteEv(n, idx, ev, er.state || 'waiting')
        }
      } else if (ev.event === 'artifact' && n) {
        const { b } = base(n)
        const c = bump(b); c.artifacts = (c.artifacts || 0) + 1
      }
    }
    // 사후 기록(schema 2)의 노드 상태가 있으면 그것이 정본.
    // 진행 중 응답(`status === 'running'`)의 `node_states` 는 워커(`template#N`)별로 최신 이벤트를 먼저 반영한 뒤 집계한다.
    const liveSnapshot = !runDetail || runDetail.status === 'running'
    const snapshotNext = Number.isInteger(runDetail?.next) ? runDetail.next : null
    const topIds = new Set()
    const settledInner = Object.create(null)
    for (const nid of Object.keys(evRecords)) {
      const { b, inner } = base(nid)
      if (!inner) topIds.add(b)
    }
    for (const [nid, rawRec] of Object.entries(runDetail?.node_states || {})) {
      const { b, inner } = base(nid)
      if (inner) {
        if (liveSnapshot && eventBeatsLiveSnapshot(lastEv[nid], rawRec, snapshotNext)) continue
        const innerSt = innerNodeStatus(rawRec.state, rawRec)
        if (innerSt) {
          innerMark(b, nid, innerSt, !liveSnapshot)
          if (!liveSnapshot) settledInner[nid] = rawRec
        }
        continue
      }
      topIds.add(b)
    }
    const resolvedTop = Object.create(null)
    for (const b of topIds) {
      const rec = resolveNodeSnapshot(runDetail?.node_states, evRecords, lastEv, b, liveSnapshot, snapshotNext)
      if (!rec) continue
      resolvedTop[b] = rec
      const c = bump(b)
      const activeState = rec.state === 'running' || rec.state === 'idle' || rec.state === 'queued'
      const sameEv = rec._key ? evRecords[rec._key] : null
      if (rec.state) c.state = rec.state
      c.reason = rec.reason ?? (canInheritEventReason(rec, sameEv) ? (sameEv?.reason ?? null) : null)
      if (rec.agent_id) c.agent_id = rec.agent_id
      if (rec.iteration != null) c.iteration = rec.iteration
      if (rec.started_at) c.since = rec.started_at
      c.usage_limit = activeState ? null : (extractUsageLimit(rec) || (canInheritEventUsageLimit(rec, sameEv) ? extractUsageLimit(sameEv) : null) || null)
      if (rec.status) c.status = rec.status
      else if (rec.state) {
        const s = stateToStatus(rec.state)
        c.status = s || undefined
      }
    }
    if (runDetail?.node_executions) {
      for (const ex of runDetail.node_executions) {
        const { b, inner } = base(ex.node)
        const exUl = extractUsageLimit(ex)
        const st = ex.status === 'ok' ? 'done' : exUl ? 'usage_limited' : ex.status
        if (inner) {
          const winInner = settledInner[ex.node]
          if (!winInner) {
            innerMark(b, ex.node, st, true)
          } else if (
            (winInner.state === 'failed' || winInner.state === 'usage_limited')
            && sameSnapshotIteration(winInner, ex)
            && innerNodeStatus(winInner.state, winInner) !== 'usage_limited'
          ) {
            const allowUl = canInheritEventUsageLimit({ ...winInner, _fromSnapshot: true }, ex)
            const nextSt = st === 'usage_limited' && !allowUl ? 'failed' : st
            if (nextSt !== 'done' && nextSt !== 'ok') innerMark(b, ex.node, nextSt, true)
          }
        } else {
          bump(b)
          m[b].model = ex.model
          const win = resolvedTop[b]
          const settledSnap = !liveSnapshot && Boolean(win?._fromSnapshot)
          if (!settledSnap) {
            m[b].status = st
            m[b].state = legacyToState(ex.status) || 'done'
            m[b].usage_limit = exUl || null
            m[b].reason = exUl ? 'usage_limited' : null
          } else if (
            (win.state === 'failed' || win.state === 'usage_limited')
            && (!win._key || ex.node === win._key)
            && sameSnapshotIteration(win, ex)
          ) {
            const winUl = extractUsageLimit(win)
            const winIsUl = win.state === 'usage_limited' || win.reason === 'usage_limited' || Boolean(winUl)
            if (winIsUl) {
              m[b].status = 'usage_limited'
              m[b].usage_limit = winUl || exUl || m[b].usage_limit || null
              m[b].reason = win.reason || 'usage_limited'
            } else {
              const allowUl = canInheritEventUsageLimit(win, ex)
              const nextSt = st === 'usage_limited' && !allowUl ? 'failed' : st
              if (nextSt !== 'done') {
                m[b].status = nextSt
                m[b].usage_limit = allowUl && exUl ? exUl : null
                m[b].reason = allowUl && exUl ? (m[b].reason || 'usage_limited') : (win.reason ?? null)
              }
            }
          }
        }
        bump(b)
        m[b].seconds = (m[b].seconds || 0) + (ex.seconds || 0)
        if (!inner) m[b].calls = (m[b].calls || 0) + 1
      }
      for (const k of Object.keys(m)) if (m[k].seconds) m[k].seconds = Math.round(m[k].seconds * 10) / 10
    }
    // 사후 집계의 건너뜀 목록 — 실행 기록이 없는 노드라 별도 반영(기존 상태는 안 덮음)
    for (const id of runDetail?.skipped_nodes || []) {
      const { b, inner } = base(id)
      if (inner) { if (!m[b]?.inner?.[id]) innerMark(b, id, 'skipped', true) }
      else { const c = bump(b); if (!c.status) c.status = 'skipped' }
    }
    return m
  }, [events, runDetail, compIds])

  const structKey = structure?.meta?.id || '_'
  // 배치·엣지 종류·경로는 구조가 바뀔 때만, 실행 상태는 그 위에 얹기만(D118 감사 F-6 — 옛 판은 이벤트마다 다시 배치했다).
  // 구조가 없으면 빈 배치다 — Runs 는 구조 없는 기록도 연다(그때 한 줄 안내는 Runs 가 그린다).
  // 옛 좌표(112px 타일 시절의 겹치는 저장 좌표)는 읽기 캔버스만 자동 배치로 그린다 — 끌어 옮기는 편집 캔버스는 팀을 열 때 한 번 정했고
  // (StructureEditor 의 adoptLayout), 그 뒤로 사람이 겹쳐 놓은 배치를 다시 흐르게 하지 않는다
  const fitLegacy = !onMove
  const layout = useMemo(() => (structure?.graph ? buildLayout(structure, { fitLegacy }) : EMPTY_LAYOUT), [structure, fitLegacy])
  const computed = useMemo(() => applyLive(layout, live), [layout, live])
  // 지금 일감이 흐르는 엣지 — 도는 노드에 일감을 건넨 엣지 위로 파란 파선이 흐른다(canvas/edges.jsx). 쉴 때는 아무것도 움직이지 않는다.
  // 도는 노드는 위의 접힌 live 가 아니라 사건의 원래 이름(인스턴스 · 중첩 팀의 안쪽)마다 센다(runningNodes) — 접힌 상태는 spawn 인스턴스 하나가 끝나면
  // 템플릿을 done 으로 덮고, 블록은 사후 기록이 오기 전까지 running 으로 남는다(위 innerMark 의 settled)
  const active = useMemo(() => (structure?.graph
    ? activeEdges(structure.graph, events, runningNodes(structure.graph, events, runDetail), runDetail)
    : new Set()), [structure, events, runDetail])
  // 머리는 노드가 없어도 선다 — Studio 에서 팀 이름이 보이는 자리는 이 머리 하나다(툴바는 이름 대신 `Teams`, D552)
  const showHeader = !!header && !!structure?.graph

  // 경로(레일 · 스텁)가 노드 밴드 밖으로 나가 fitView 가 노드만 보고 맞추면 잘림 — 네 변의 돌출량만큼 px 패딩.
  // maxZoom: 블록이 정사각 타일이 되면서 그래프 bbox 가 작아졌다 — 상한을 안 두면 블록 두세 개짜리
  // 구조에서 ReactFlow 기본 상한(2배)까지 확대돼 타일이 화면을 가득 채운다.
  const fitPad = useMemo(() => {
    const p = computed.pathPad || { top: 0, right: 0, bottom: 0, left: 0 }
    return {
      maxZoom: 1.1,
      padding: {
        top: `${p.top + 24 + (showHeader ? HEADER_ROOM : 0)}px`, bottom: `${p.bottom + 24}px`,
        left: `${p.left + (fitOnResize ? 56 : 24)}px`, right: `${p.right + (fitOnResize ? 40 : 24)}px`,
      },
    }
  }, [computed, fitOnResize, showHeader])
  const fitPadRef = useRef(fitPad)
  fitPadRef.current = fitPad
  useEffect(() => {
    if (!fitOnResize || !flowApi || !wrapRef.current) return undefined
    let previous = null
    let frame = null
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect
      // 숨은 탭의 0 크기는 무시한다. 출력 이벤트나 fit 자체는 다시 맞출 이유가 아니다.
      if (width <= 0 || height <= 0) return
      const size = `${Math.round(width)}:${Math.round(height)}`
      if (size === previous) return
      // 첫 크기에도 맞춘다 - ReactFlow 가 처음 맞춘 뒤 이 관찰이 서기 전에 곁의 칸이 서면(Runs 의 답) 상자는 이미 낮아져 있다
      previous = size
      if (frame !== null) cancelAnimationFrame(frame)
      // ReactFlow도 같은 치수 변경을 반영한 뒤 기존 노드 좌표에 화면만 맞춘다.
      frame = requestAnimationFrame(() => {
        frame = null
        if (flowApi.getNodes().length) flowApi.fitView(fitPadRef.current).catch(() => {})
      })
    })
    observer.observe(wrapRef.current)
    return () => { observer.disconnect(); if (frame !== null) cancelAnimationFrame(frame) }
  }, [fitOnResize, flowApi])

  // 드래그한 배치를 라이브 이벤트/편집 재계산에도 유지
  const [rfNodes, setRfNodes] = useState(computed.rfNodes)
  const keyRef = useRef(structKey)
  const nonceRef = useRef(layoutNonce)
  const posNonceRef = useRef(posNonce)
  const posRef = useRef({})
  const baseRef = useRef({})   // 지난번에 계산한 자리(노드 id → 좌표) — 계산 자리가 바뀐 노드는 새 자리를 받는다
  // 이번 끌기에서 dragging: true 변경을 받은 카드 · 화살표 키를 처리하는 중인지 — 굳은 변경 가운데 이 둘만 판에 적는다(lib/graph.js splitNodeChanges, D641)
  const liveDragRef = useRef(new Set())
  const [dragPaths, setDragPaths] = useState(null)
  const keyMoveRef = useRef(false)

  useEffect(() => {
    const fresh = keyRef.current !== structKey
    // 'Arrange'(layoutNonce 증가): 드래그로 굳은 좌표를 버리고 새 레이어 배치를 채택.
    const relayout = nonceRef.current !== layoutNonce
    // 되돌리기·정렬/분배(posNonce 증가): 좌표만 구조 쪽 값으로 되돌린다.
    // layoutNonce 와 달리 ReactFlow key 를 안 건드리므로 리마운트·fitView 가 안 일어난다 —
    // ⌘Z 한 번에 화면이 튀면 되돌리기가 아니라 순간이동으로 느껴진다.
    const posreset = posNonceRef.current !== posNonce
    if (fresh) { keyRef.current = structKey; posRef.current = {} }
    if (relayout) { nonceRef.current = layoutNonce; posRef.current = {} }
    if (posreset) { posNonceRef.current = posNonce; posRef.current = {} }
    const reset = fresh || relayout || posreset
    // 캔버스가 자리를 판으로 되돌리면 끌던 카드 표시도 버린다 — 끌기가 이어지면 xyflow 가 다음 걸음에서 끄는 카드 전부를 다시 dragging: true 로 알린다(이어지지
    // 않고 놓으면 그 끌기는 화면에서도 판에서도 버려진다 — 둘이 같다)
    if (reset) liveDragRef.current = new Set()
    // 끌기 기억 · 끌던 카드 표시는 지금 그릴 노드의 것만 남긴다 — 지운 노드의 기억이 같은 id 로 다시 더한 노드를 낡은 자리에 그리지 않게, 끄는 도중 지운 카드의
    // 표시가 그 id 의 낡은 변경을 뒤에 받지 않게(lib/graph.js liveMoves · liveDrags, D641)
    posRef.current = liveMoves(posRef.current, computed.rfNodes)
    liveDragRef.current = liveDrags(liveDragRef.current, computed.rfNodes)
    if (!liveDragRef.current.size) setDragPaths(null)
    // ref 는 갱신 함수 밖에서 읽고 쓴다 — StrictMode 가 갱신 함수를 두 번 부르면 첫 호출이 고친 baseRef 를 둘째 호출이 읽어 모든 노드를 그대로 둘 자리로 봤다
    const moved = posRef.current
    const base = reset ? {} : baseRef.current
    baseRef.current = Object.fromEntries(computed.rfNodes.map((n) => [n.id, n.position]))
    setRfNodes((prev) => {
      const prevBy = reset ? {} : Object.fromEntries(prev.map((n) => [n.id, n]))
      // 그릴 자리 — 끌어 놓은 자리 · 지금 그린 자리 · 새로 계산한 자리를 lib/graph.js keepShownPositions 가 합친다(D641)
      const shown = keepShownPositions(computed.rfNodes, reset ? [] : prev, { moved, base })
      // 이전 노드 객체(measured 포함)를 보존하며 병합 — measured 를 버리면 ReactFlow 가
      // 전 노드를 재측정하고, 그 치수 이벤트가 identity 연쇄와 맞물려 무한 갱신 루프가 된다.
      return computed.rfNodes.map((n) => {
        const p = prevBy[n.id]
        const spec = n.data?.spec
        return {
          ...(p || {}),
          ...n,
          position: shown[n.id],
          selected: selectedIds.includes(n.id),
          // 검증 결과를 노드에 주입 — 어느 블록이 문제인지 캔버스에서 바로 보이게.
          // 조직 블록에는 참조 조직 정보(orgInfo)와 드릴다운 콜백도 주입(D26).
          data: {
            ...n.data,
            issue: issues.errs.has(n.id) ? 'error' : issues.warns.has(n.id) ? 'warn' : null,
            agent: spec?.agent_ref ? (agentBy[spec.agent_ref] || null) : null,
            onAddFrom: onAddFrom ? () => onAddFrom(n.id) : null,
            ...(spec?.kind === 'org' ? {
              orgInfo: orgInfo[spec.org_ref] || null,
              onDrill: onDrill ? () => onDrill(n.id, spec.org_ref) : null,
            } : {}),
            // 옛 패턴 블록에는 드릴다운을 붙이지 않는다 — 들여다볼 저장 구조가 없고 패턴 빌더는 걷혔다(2026-10-11)
          },
        }
      })
    })
  }, [computed, selectedIds, structKey, layoutNonce, posNonce, issues, orgInfo, onDrill, agentBy, onAddFrom])

  // 경로 재계산은 좌표가 실제로 변한 때만 — 치수 측정(dimensions) 이벤트마다 rfNodes 배열 identity 가 바뀌므로
  // 배열 자체를 deps 로 쓰면 mount 시 setState 연쇄(무한 루프)가 된다. 끄는 동안은 직전 경로를 고정한다.
  // 끝점이 옮겨진 선만 FlowEdge의 기존 베지어 폴백으로 따라가고 마지막 카드를 놓으면 원래 라우터를 쓴다.
  const posSig = dragPaths ? null : positionSig(rfNodes)
  const rfNodesRef = useRef(rfNodes)
  rfNodesRef.current = rfNodes
  const paths = useMemo(() => {
    if (dragPaths) return dragPaths
    // 배치 그대로면 buildLayout 이 낸 모양을 다시 쓴다(첫 렌더 · 라이브 이벤트). 옮긴 배치는 둘레 길 · 라우터 길부터 다시 낸 뒤 모양과 배지 자리를 고른다
    if (posSig === layout.posSig) return layout.paths
    return edgeLayout(rfNodesRef.current, layout.routeEdges).paths
  }, [layout, posSig, dragPaths])  // eslint-disable-line react-hooks/exhaustive-deps
  // 라이브 겹(흐린 엣지) · 흐르는 엣지 · 손이 올라간 강조 · 선택 강조는 모양을 다시 계산하지 않고 여기서만 섞인다
  const related = useMemo(() => {
    if (!hover) return null
    const ids = computed.rfEdges.filter((e) => (hover.edge ? e.id === hover.edge : e.source === hover.node || e.target === hover.node)).map((e) => e.id)
    return ids.length ? new Set(ids) : null
  }, [computed, hover])
  const rfEdges = useMemo(() => computed.rfEdges.map((e) => {
    let out = { ...e, data: { ...e.data, geom: paths[e.id] || null, active: active.has(e.id) } }
    // 진한 엣지는 엣지 hover 와 같은 1.75 · mut(index.css 의 edge-related), 꺾쇠도 같은 색이다. 나머지는 흐리다(edge-muted). 고른 엣지는 그대로 파랗다
    if (related && e.id !== selectedEdge) {
      out = related.has(e.id)
        ? { ...out, className: 'edge-related', ...(out.markerEnd ? { markerEnd: { ...out.markerEnd, color: EDGE_HOVER_COLOR } } : {}) }
        : { ...out, className: 'edge-muted' }
    }
    if (e.id === selectedEdge) {
      // 고른 엣지는 2px 파랑(§8.2) — `is-selected` 는 index.css 의 hover 굵기 · 색이 이 엣지를 건드리지 않게 하는 표지다
      out = {
        ...out,
        className: 'is-selected',
        style: { ...out.style, stroke: EDGE_SELECTED_COLOR, strokeWidth: EDGE_SELECTED_WIDTH },
        ...(out.markerEnd ? { markerEnd: { ...out.markerEnd, color: EDGE_SELECTED_COLOR } } : {}),
      }
    }
    return out
  }), [computed, paths, selectedEdge, active, related])

  // 노드 클릭 — Shift/Ctrl/Cmd = 선택 토글(다중), 그냥 클릭 = 단일 선택
  const clickNode = (e, node) => {
    setMenu(null)
    if ((e.shiftKey || e.metaKey || e.ctrlKey) && onToggleNode) onToggleNode(node.id)
    else onSelectNode && onSelectNode(node.id)
  }

  // ── 드래그 박스 선택 ────────────────────────────────────────────────
  // 선택의 진실은 부모의 selectedIds 다(위 병합 effect 가 매번 selected 를 다시 심는다).
  // 그래서 ReactFlow 쪽 선택 이벤트는 **박스 드래그 중일 때만** 위로 올린다 —
  // 상시로 올리면 우리가 심은 selected 가 그대로 되돌아와 렌더 왕복이 생긴다.
  const boxingRef = useRef(false)
  const boxEndAtRef = useRef(0)
  const boxBaseRef = useRef(null)   // Shift 로 시작했으면 드래그 직전 선택(여기에 더한다)
  const boxSelRef = useRef(onBoxSelect)
  boxSelRef.current = onBoxSelect
  const selIdsRef = useRef(selectedIds)
  selIdsRef.current = selectedIds
  // ReactFlow 는 박스 선택이 시작될 때 무조건 기존 선택을 지운다(Pane.onPointerMove →
  // resetSelectedElements). 그래서 'Shift+드래그 = 선택에 추가'는 여기서 직접 합집합을 만든다.
  const handleSelectionChange = useCallback(({ nodes }) => {
    if (!boxingRef.current) return
    const ids = nodes.map((n) => n.id)
    const base = boxBaseRef.current
    boxSelRef.current?.(base ? [...new Set([...base, ...ids])] : ids)
  }, [])

  // 우클릭 — 편집 모드에서만 컨텍스트 메뉴. 메뉴는 블록 위(공간 부족 시 아래)에 뜬다.
  const contextNode = (e, node) => {
    if (!editable) return
    e.preventDefault()
    const within = selectedIds.includes(node.id)
    // 선택 안 된 블록을 우클릭하면 그 블록을 단일 선택으로 잡고, 이미 다중 선택 중 하나면 전체 대상
    const ids = within && selectedIds.length > 1 ? selectedIds : [node.id]
    if (!within) onSelectNode && onSelectNode(node.id)
    const wrap = wrapRef.current
    const nodeEl = e.target?.closest?.('.react-flow__node')
    if (!wrap) return
    const wr = wrap.getBoundingClientRect()
    let left, top, below = false
    if (nodeEl) {
      const r = nodeEl.getBoundingClientRect()
      left = r.left - wr.left + r.width / 2
      top = r.top - wr.top
      if (top < 46) { top = r.bottom - wr.top; below = true } // 위 공간 부족 → 아래로
    } else {
      left = e.clientX - wr.left
      top = e.clientY - wr.top
    }
    setMenu({ left, top, below, ids })
  }

  // 고른 노드 위 줄의 `⋯` - 오른쪽 클릭 메뉴를 그 단추 아래에 연다. 대상은 지금 고른 노드 전부다
  const openMenuFrom = (e) => {
    const wrap = wrapRef.current
    if (!wrap) return
    const wr = wrap.getBoundingClientRect()
    const r = e.currentTarget.getBoundingClientRect()
    setMenu({ left: r.left + r.width / 2 - wr.left, top: r.bottom - wr.top, below: true, ids: selectedIds })
  }
  // 메뉴가 열리면 첫 항목에 포커스 - 위 · 아래 · Home · End 로 오간다(role=menu 의 약속). 닫히면 포커스는 놓아 둔다(캔버스 단축키는 window 가 받는다)
  useEffect(() => { if (menu) menuRef.current?.querySelector('[role="menuitem"]')?.focus() }, [menu])
  const onMenuKeyDown = (e) => {
    const items = [...(menuRef.current?.querySelectorAll('[role="menuitem"]') || [])]
    const i = items.indexOf(document.activeElement)
    const to = { ArrowDown: (i + 1) % items.length, ArrowUp: (i - 1 + items.length) % items.length, Home: 0, End: items.length - 1 }[e.key]
    if (to != null && items.length) { e.preventDefault(); items[to].focus() }
  }

  // 메뉴 열려 있을 때 Esc 로 닫기(모달 스택 — 맨 위 한 겹만, 선택 해제·Chat 중지까지 흐르지 않는다) · 구조/레이아웃 바뀌면 닫기
  useEscape(() => setMenu(null), { enabled: !!menu })
  // 범례(Key) 팝오버도 같다 — Esc · 빈 캔버스 누름 · Key 단추를 다시 누름으로 닫힌다
  useEscape(() => setKeyOpen(false), { enabled: keyOpen && !menu })
  // 구조가 메뉴 밑에서 바뀌면(추가/삭제 등) 닫아 낡은 대상·개수 방지
  useEffect(() => { setMenu(null) }, [structKey, layoutNonce, structure])

  // 키보드로 노드 고르기(D118 감사 F-9) — ReactFlow 는 Tab 으로 노드에 닿고 Enter·Space 로 **내부** 선택만 바꾼다.
  // 이 앱의 선택은 부모 selectedIds 가 진실이라(onNodeClick 이 올린다) 키보드 선택도 같은 길(clickNode)로 올린다.
  // 노드 안의 버튼(`+`·들여다보기)에서 누른 키는 그 버튼의 몫이다.
  // Space 는 캔버스를 옮기는 키이기도 하다(B17) - 이미 고른 노드에서 누른 Space 는 선택을 그대로 둔다. 여럿을 고른 채 Space 로 옮기려는데 선택이 그 노드 하나로
  // 줄어들면 안 된다.
  // 노드 변경 — 캔버스에 적용할 변경과 판에 적을 굳은 이동을 가른다(lib/graph.js splitNodeChanges, D641). 자리가 굳은 이동(끌기를 놓음 · 화살표 키)은 옮긴
  // 카드 전부를 끌기 기억과 판에 적고(onNodeDragStop 의 잡은 카드 하나가 아니다), 지난 끌기의 낡은 변경(끌기 전에 중단된 제스처)은 어디에도 적지 않는다
  const takeNodeChanges = (changes, byKey) => {
    const wasDragging = liveDragRef.current.size > 0
    const { apply, moves } = splitNodeChanges(changes, liveDragRef.current, { byKey })
    const dragging = liveDragRef.current.size > 0
    if (dragging !== wasDragging) setDragPaths(dragging ? paths : null)
    if (apply.length) setRfNodes((nds) => applyNodeChanges(apply, nds))
    if (!moves.length) return
    posRef.current = { ...posRef.current, ...Object.fromEntries(moves) }
    onMove && onMove(moves)
  }
  // 화살표 키 — xyflow 는 노드 · 선택 상자의 keydown 에서 고른 카드를 옮기고 그 자리에서 굳은 변경을 낸다. 그 키 사건을 처리하는 동안만 표시를 세운다:
  // 캡처 단계(이 래퍼가 먼저)에서 세우고 같은 사건의 버블 단계(onWrapKeyDown, 노드 다음)에서 내린다. 사건이 래퍼까지 올라오지 않아도 다음 틱에는 내린다
  const onWrapKeyCapture = (e) => {
    keyMoveRef.current = ARROW_KEYS.has(e.key)
    if (keyMoveRef.current) setTimeout(() => { keyMoveRef.current = false }, 0)
  }
  const onWrapKeyDown = (e) => {
    keyMoveRef.current = false
    if (e.key !== 'Enter' && e.key !== ' ') return
    const el = e.target instanceof Element ? e.target.closest('.react-flow__node') : null
    if (!el || e.target !== el) return
    const id = el.getAttribute('data-id')
    if (!id) return
    e.preventDefault()
    if (e.key === ' ' && selectedIds.includes(id)) return
    clickNode(e, { id })
  }

  return (
    <div ref={wrapRef} className={`relative h-full w-full bg-bg ${spaceHeld ? 'canvas-panning' : ''}`} onKeyDownCapture={onWrapKeyCapture} onKeyDown={onWrapKeyDown}>
      <ReactFlow
        key={structKey + '#' + layoutNonce}
        nodes={rfNodes}
        edges={rfEdges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        fitView
        fitViewOptions={fitPad}
        onInit={setFlowApi}
        // 끌어 옮기기는 좌표를 받아 적는 부모(Build)만 — 읽기 전용 캔버스(Runs · 드릴다운)에서 끌면 화면만 어긋났다.
        // Space 를 누른 동안은 노드도 끌지 않는다 - 그래야 노드 위에서 시작한 끌기도 캔버스를 옮긴다(노드를 끌 수 있으면 ReactFlow 가 그 끌기를 노드에 준다)
        nodesDraggable={!!onMove && !spaceHeld}
        nodesConnectable={!!onConnect}
        connectOnClick={!!onConnect}
        connectionRadius={36}
        connectionLineType={ConnectionLineType.Bezier}
        connectionLineStyle={CONNECTION_LINE}
        elementsSelectable
        // 격자 스냅 — 블록이 전부 같은 크기라 격자에 붙는 것만으로 줄이 맞는다
        snapToGrid
        snapGrid={[GRID, GRID]}
        panOnDrag={[1, 2]}
        // 빈 곳 왼쪽 드래그 = 박스 선택(편집 모드만). 화면 이동은 휠클릭/우클릭 드래그가 담당하므로
        // 왼쪽 버튼이 비어 있었다 — 그 자리를 박스 선택이 가져간다.
        selectionOnDrag={editable}
        selectNodesOnDrag={false}
        deleteKeyCode={null}
        selectionKeyCode={null}
        // Shift+클릭 다중 선택은 onNodeClick 에서 직접 처리한다 — ReactFlow 내부 선택까지
        // 같이 돌면 토글이 두 번 일어나 서로 상쇄된다(선택의 진실은 부모 selectedIds 하나)
        multiSelectionKeyCode={null}
        proOptions={{ hideAttribution: true }}
        onNodesChange={(changes) => takeNodeChanges(changes, keyMoveRef.current)}
        onNodeDragStart={() => setMenu(null)}
        // 끌기의 끝 — 끈 카드들의 마지막 자리를 같은 길로 받는다. 보통은 굳은 변경이 먼저 와 받을 것이 없고, 터치 끌기에 둘째 손가락이 닿았다 떨어진 끝만
        // 굳은 변경 없이 이것으로 온다(lib/graph.js dragEndChanges)
        onNodeDragStop={(_, __, nodes) => takeNodeChanges(dragEndChanges(nodes), false)}
        onMoveStart={() => setMenu(null)}
        onConnect={onConnect ? (p) => p.source && p.target && onConnect(p.source, p.target) : undefined}
        onNodeClick={clickNode}
        onNodeContextMenu={contextNode}
        onEdgeClick={(_, edge) => { setMenu(null); if (edge.selectable !== false) onSelectEdge && onSelectEdge(edge.id) }}
        onNodeMouseEnter={(_, node) => setHover({ node: node.id })}
        onNodeMouseLeave={() => setHover(null)}
        onEdgeMouseEnter={(_, edge) => setHover({ edge: edge.id })}
        onEdgeMouseLeave={() => setHover(null)}
        onSelectionStart={(e) => {
          boxingRef.current = true
          setBoxActive(true)
          // Shift 로 시작한 박스는 '추가', 아니면 '교체'. 이 콜백은 ReactFlow 가 내부 선택을
          // 비운 **뒤에** 불리지만 selectedIds 는 우리 상태라 아직 드래그 직전 값이다.
          boxBaseRef.current = e?.shiftKey ? selIdsRef.current : null
          setMenu(null)
        }}
        onSelectionEnd={() => {
          boxEndAtRef.current = Date.now()
          setBoxActive(false)
          // 마지막 onSelectionChange 가 이 뒤에 올 수 있어 한 틱 뒤에 내린다
          setTimeout(() => { boxingRef.current = false }, 0)
        }}
        onSelectionChange={onBoxSelect ? handleSelectionChange : undefined}
        onPaneClick={() => {
          setMenu(null)
          setKeyOpen(false)
          // 박스 드래그 끝에 따라오는 click 이 방금 만든 선택을 지우지 않게
          if (Date.now() - boxEndAtRef.current < 250) return
          onPaneClick && onPaneClick()
        }}
      >
        {/* 점 색은 index.css 가 판마다 정한다(--xy-background-pattern-color). 지름 1.5 — 흰 바탕에서도 격자가 읽힌다(D552) */}
        <Background gap={GRID} size={1.5} />
        {showHeader && (
          <Panel position="top-left" className="canvas-header-panel">
            <CanvasHeader structure={structure} roster={roster} status={header.status || null} />
          </Panel>
        )}
        <Controls showInteractive={false} fitViewOptions={fitPad}>
          {legend && (
            <ControlButton className="canvas-key-button" onClick={() => setKeyOpen((o) => !o)}
              title="Key" aria-label="Key" aria-expanded={keyOpen} data-testid="canvas-key">
              <IconInfo size={14} />
            </ControlButton>
          )}
        </Controls>
        {/* 범례 — Controls 묶음(28px) 바로 오른쪽. Panel 의 바깥 여백(15px)은 두 패널이 같다 */}
        {legend && keyOpen && <Panel position="bottom-left" style={{ left: 36 }}><EdgeLegend /></Panel>}
        {/* 고른 노드 위의 줄 - 편집 캔버스에서만(읽기 전용 캔버스에는 지울 것도 복제할 것도 없다). 상자로 고르는 동안은 감춘다 */}
        {editable && selectedIds.length > 0 && !boxActive && (
          <SelectionBar ids={selectedIds} onDuplicate={onDuplicateNodes} onDelete={onDeleteNodes} onMore={openMenuFrom} />
        )}
        {/* 빈 캔버스 표지 — 편집 모드(onConnect)에서 블록이 하나도 없을 때만. 제목과 주 동작(Add node — Node 메뉴를 연다)만 둔다 */}
        {onConnect && (structure?.graph?.nodes?.length || 0) === 0 && (
          <Panel position="top-center">
            <div className="mt-20 card px-4 py-3 text-center text-sm text-ink font-medium shadow-popover flex flex-col items-center gap-2"
              data-testid="empty-canvas">
              <div>Empty canvas</div>
              {onAddNode && (
                <button type="button" onClick={onAddNode} className="btn-primary btn-sm">
                  <IconPlus size={12} /> Add node
                </button>
              )}
            </div>
          </Panel>
        )}
      </ReactFlow>

      {/* 우클릭 컨텍스트 메뉴 — 복제/복사/삭제. 투명 레이어 클릭 시 닫힘. 고른 노드 위 줄의 `⋯` 도 이 메뉴를 연다. 항목은 모두 menuitem 이다(B16) */}
      {menu && (
        <>
          <div className="absolute inset-0 z-overlay" onClick={() => setMenu(null)} onContextMenu={(e) => { e.preventDefault(); setMenu(null) }} />
          <div ref={menuRef} role="menu" aria-label="Node actions" onKeyDown={onMenuKeyDown}
            className="menu absolute z-popover flex flex-col min-w-[180px]"
            style={{
              left: menu.left, top: menu.top,
              transform: menu.below ? 'translate(-50%, 8px)' : 'translate(-50%, calc(-100% - 8px))',
            }}
            onClick={(e) => e.stopPropagation()}
          >
            {menu.ids.length > 1 && (
              <div className="menu-label tabular-nums">{menu.ids.length} nodes</div>
            )}
            {menu.ids.length === 1 && onAddRepository && (structure.graph.nodes.find((n) => n.id === menu.ids[0])?.kind || 'agent') === 'agent' && <>
              <button role="menuitem" className="menu-item" onClick={() => { const id = menu.ids[0]; setMenu(null); onAddRepository(id, 'skill') }}>Add skill</button>
              <button role="menuitem" className="menu-item" onClick={() => { const id = menu.ids[0]; setMenu(null); onAddRepository(id, 'eval') }}>Add eval</button>
            </>}
            {onDuplicateNodes && (
              <button role="menuitem"
                onClick={() => { const ids = menu.ids; setMenu(null); onDuplicateNodes(ids) }}
                className="menu-item">
                <IconDuplicate size={14} className="shrink-0 text-dim" /> Duplicate <span className="ml-auto text-xs text-dim">{shortcutLabel('mod+d')}</span>
              </button>
            )}
            <button role="menuitem"
              onClick={() => { const ids = menu.ids; setMenu(null); onCopyNodes && onCopyNodes(ids) }}
              className="menu-item">
              <IconCopy size={14} className="shrink-0 text-dim" /> Copy <span className="ml-auto text-xs text-dim">{shortcutLabel('mod+c')}</span>
            </button>
            <button role="menuitem"
              onClick={() => { const ids = menu.ids; setMenu(null); onDeleteNodes && onDeleteNodes(ids) }}
              className="menu-item danger">
              <IconTrash size={14} className="shrink-0" /> Delete{menu.ids.length > 1 ? ` ${menu.ids.length} nodes` : ''}
            </button>
          </div>
        </>
      )}
    </div>
  )
}
