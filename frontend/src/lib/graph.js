// 구조 JSON → React Flow 노드/엣지 (레이어드 레이아웃)
// 루프(back) 엣지는 백엔드 graph_util 과 같은 DFS 정의로 판정.
// 엣지 경로는 lib/edgeRouting.js(노드를 피하는 직각 꺾은선)와 lib/edgePaths.js(그릴 모양 — 곡선 · 둘레 길)가 노드 사각형에서 유도한다 — 상대 import 는 그 둘과
// 함수 노드 판정(lib/functions.js), 자동 배치의 층 배열(lib/autoLayout.js)이다(npm import 는 없다).
import { layeredLayout } from './autoLayout.js'
import { routeAll } from './edgeRouting.js'
import { curveFits, edgePaths, keepCurves, loopLanes, pathsBounds } from './edgePaths.js'
import { isFunctionNode } from './functions.js'
import { eventBeatsLiveSnapshot, legacyToState } from './liveState.js'
import { mergeDocuments } from './repositoryMerge.js'

// 엣지 — 선은 한 색이고 종류는 모양이 말한다(S10 build-canvas → ui-overhaul §8.2 · §8.3 → D552). 색은 `--color-edge`(bg · panel · panel2 위 3:1 —
// 뜻을 실은 선의 최소, 옛 `mut` 은 8:1 남짓이라 굵고 짙어 보였다)이고 루프도 같은 회색이다 — 루프는 노드 무리 밖을 도는 점선 길과 이름 알약이 말한다(D552 이 D126 의 파랑을 걷었다).
// 파랑은 지금 일감이 흐르는 엣지(active)와 고른 엣지 둘의 뜻이다. 전부 토큰이라 index.css 의 "새 색 리터럴 금지" 가 여기서도 성립한다.
export const EDGE_COLOR = {
  relay: 'var(--color-edge)',
  loop: 'var(--color-edge)',
  spawn: 'var(--color-edge)',
  branch: 'var(--color-edge)',
}
export const EDGE_HOVER_COLOR = 'var(--color-mut)'
export const EDGE_SELECTED_COLOR = 'var(--color-blue)'
export const EDGE_ACTIVE_COLOR = 'var(--color-blue)'
// 점선은 두 뜻이다 — branch 는 "이 길은 돌지 않을 수도 있다"(조건이 있는 정방향)의 진주(길이 0 의 대시 + 둥근 끝 = 지름 BRANCH_WIDTH 의 점), loop 는
// 되돌림의 잔 점선(D552)이다. 둘은 굵기 · 간격 · 모양(정방향 곡선 대 무리 밖의 직각 길)이 다르다. 진주 간격 6 은 두 판의 그림으로 4 ~ 6 에서 골랐다 — 선 굵기는 줌과
// 무관하지만(vector-effect) 점 간격은 줌을 따라 준다(2026-10-22 Chromium 실측: 줌 0.77 에서 간격 5 가 화면 3.8px, 0.5 에서 2.5px).
// spawn 은 실선 + 끝의 부채 표지(FAN)이고, 쉴 때는 아무 엣지도 움직이지 않는다
export const EDGE_DASH = { branch: '0 6', loop: '2 3' }
// 일감이 흐르는 엣지의 겹선(D552) — 회색 선 위로 파란 파선이 흐른다(움직임 줄이기면 멈춘 파선)
export const ACTIVE_DASH = '6 6'
export const ACTIVE_WIDTH = 1.5
export const EDGE_WIDTH = 1
export const BRANCH_WIDTH = 1.5
export const EDGE_HOVER_WIDTH = 1.75
export const EDGE_SELECTED_WIDTH = 2
// 꺾임 반경 — 면의 반경 규칙과 별개인 선의 상수다. 반경의 두 배보다 짧은 Z 꼴은 S 곡선 하나가 된다(edgeRouting.sJoin)
export const EDGE_RADIUS = 16
// spawn 의 끝 표지 — 받는 쪽 손잡이 앞에서 세 갈래로 벌어지는 짧은 선 셋(가운데는 선 자체). "하나가 여럿으로" 를 모양이 말하므로 꺾쇠를 대신한다
export const FAN = { length: 5, half: 3.5 }
export const EDGE_MARKER = 'arrow'   // xyflow MarkerType.Arrow — 열린 꺾쇠
export const ARROW = 7                // 꺾쇠의 높이(px) — 획은 EDGE_WIDTH(1px) · 둥근 끝
// xyflow 의 arrow 기호는 viewBox 20 안의 5×8 꺾쇠다. 기본 markerUnits(strokeWidth)에 width 7 을 주면 선 굵기에 곱해져
// 화면에서 2.2×3.5px · 획 0.44px 로 줄었다(2026-10-02 mock 에서 잼) — 사용자가 고른 "열린 꺾쇠 7px" 이 되게 상자를 user 단위로 잡는다.
const ARROW_BOX = (ARROW * 20) / 8
export const ARROW_CHEVRON = { length: (ARROW * 5) / 8, half: ARROW / 2 }   // 범례가 같은 꺾쇠를 그릴 때(끝에서 뒤로 · 위아래)
export const arrowMarker = (color) => ({
  type: EDGE_MARKER, width: ARROW_BOX, height: ARROW_BOX, markerUnits: 'userSpaceOnUse', strokeWidth: (EDGE_WIDTH * 20) / ARROW_BOX, color,
})

/** 아직 에이전트가 안 붙은 노드 — 붙여넣기·번들 가져오기·손으로 쓴 팀 JSON 이 남기는 빈 슬롯(M3A).
 *  플래그를 따로 저장하지 않는다: agent_ref 도 model 도 없는 agent 노드가 곧 미배정이다.
 *  저장 형식에 클라이언트 표식이 섞이면 스키마(additionalProperties:false)가 반려하므로
 *  상태를 **유도**한다. 인스펙터·Run 버튼·캔버스 타일이 전부 이 한 함수를 본다. */
export const isUnassigned = (n) =>
  !!n && (!n.kind || n.kind === 'agent') && !n.agent_ref && !n.model?.id && !n.model?.tier

/** 이 블록이 그래프 '줄기'에 붙어 있는가 — 지웠을 때 **남는 그래프가 달라지는가**와 같은 뜻.
 *
 *  붙어 있는 경우: 들고나는 연결 · 다른 블록의 inputs 참조 · 최종 답변 지정 ·
 *  둘 이상짜리 병렬 그룹 소속. 하나도 아니면 고립 블록이라, 지워도 나머지 구조가
 *  글자 하나 안 바뀐다 — 그래서 확인창도 재검증도 걸지 않는다(캔버스에 놓기만 하고
 *  아직 안 이은 블록을 지우는 게 편집 중 가장 잦은 동작이다).
 *  자기 자신의 inputs 는 세지 않는다 — 자기 참조는 남는 그래프에 영향이 없다. */
/* 옛 패턴(기법) 블록 판정 — 옛 run.json·번들의 kind:'component'(D66 개명 전 이름)도 함께 받는다.
   읽기 전용 호환이다: 패턴 블록은 2026-10-11 에 걷혀 새 구조는 이 종류를 만들지 않고, 백엔드는 저장·실행을 거절한다.
   그래도 옛 저장 팀과 기록을 열면 그려야 한다 — 안 받으면 그 노드가 조용히 agent 노드로 그려진다. */
import { isMethodKind } from './nodeFamily.js'
export { isMethodKind }

export const isNodeLinked = (graph, id) => {
  const g = graph || {}
  return (g.edges || []).some((e) => e.from === id || e.to === id)
    || (g.nodes || []).some((n) => n.id !== id && (n.inputs || []).includes(id))
    || g.final_output === id
    || (g.final_outputs || []).includes(id)
    || (g.parallel_groups || []).some((p) => (p.nodes || []).includes(id) && (p.nodes || []).length > 1)
}

// 루프(back) 엣지 판정 — backend/graph_util.loop_edge_indices 의 사본이다(불변식 4). 두 단계다(2026-09-25, 감사 R-8):
// (1) `max_iterations` 표지도 `condition` 도 **없는** 엣지만으로 선언 순서 DFS — 그 안의 사이클은 옛 판정 그대로다.
// (2) **조건만 있는** 엣지, 그다음 표지가 **있는** 엣지를 각각 선언 순서로 본다 — 대상이 지금까지의 정방향 엣지로
//     출발지에 닿으면 루프, 아니면 정방향. 표지 엣지를 마지막에 보므로 한 사이클에 둘이 있으면 표지 엣지가 루프다.
// 예전엔 DFS 시작 순서만으로 정해서 검증자 → 세 번째 풀이자 재작업 엣지가 정방향으로, 풀이자 → 검증자가 루프로 뒤집혔다.
// 조건만 있는 루프(D15)를 (2) 에 넣은 것은 2차 감사 V2-E-17 — 실제 그래프 578개에서 판정이 바뀐 것은 0개였다.
// tests/governance/test_loop_classification_parity.py 가 둘을 맞춘다.
export function loopEdgeIndices(nodes, edges) {
  const ids = nodes.map((n) => n.id)
  // 프로토타입 없는 사전 — `{}` 이면 노드 id 가 `constructor`·`toString` 같은 Object 의 이름일 때 없는 노드를 가리키는
  // 엣지가 상속 속성을 잡아 `.push` 에서 터지거나(from) 있는 노드로 셈해졌다(to). 백엔드 graph_util 은 dict 라 그런 일이
  // 없다 — tests/governance/test_loop_classification_parity.py 가 두 판정을 같은 코퍼스로 맞춰 본다(D118).
  const known = Object.create(null)
  ids.forEach((id) => (known[id] = true))
  const valid = []
  edges.forEach((e, i) => {
    if (known[e.from] && e.to in known) valid.push(i)
  })
  const marked = valid.filter((i) => edges[i].max_iterations != null)
  const condOnly = valid.filter((i) => edges[i].max_iterations == null && edges[i].condition != null)
  const plain = new Set(valid.filter((i) => edges[i].max_iterations == null && edges[i].condition == null))
  const back = dfsBackEdges(ids, edges, plain)
  const fwd = Object.create(null)
  ids.forEach((id) => (fwd[id] = []))
  valid.forEach((i) => {
    if (plain.has(i) && !back.has(i)) fwd[edges[i].from].push(edges[i].to)
  })
  for (const i of [...condOnly, ...marked]) {
    const u = edges[i].from, v = edges[i].to
    if (u === v || reaches(fwd, v, u)) back.add(i)
    else fwd[u].push(v)
  }
  return back
}

function reaches(adj, src, dst) {
  const seen = new Set()
  const stack = [src]
  while (stack.length) {
    const n = stack.pop()
    if (n === dst) return true
    if (seen.has(n)) continue
    seen.add(n)
    for (const t of adj[n] || []) stack.push(t)
  }
  return false
}

function dfsBackEdges(ids, edges, allowed) {
  const adj = Object.create(null)
  ids.forEach((id) => (adj[id] = []))
  edges.forEach((e, i) => {
    if (allowed.has(i)) adj[e.from].push([e.to, i])
  })
  const WHITE = 0, GRAY = 1, BLACK = 2
  const color = Object.create(null)
  ids.forEach((id) => (color[id] = WHITE))
  const back = new Set()
  for (const start of ids) {
    if (color[start] !== WHITE) continue
    color[start] = GRAY
    const stack = [[start, 0]]
    while (stack.length) {
      const top = stack[stack.length - 1]
      const [node, ptr] = top
      const nbrs = adj[node]
      let pushed = false
      let p = ptr
      for (; p < nbrs.length; p++) {
        const [t, idx] = nbrs[p]
        if (color[t] === GRAY) back.add(idx)
        else if (color[t] === WHITE) {
          color[t] = GRAY
          top[1] = p + 1
          stack.push([t, 0])
          pushed = true
          break
        }
      }
      if (!pushed) {
        top[1] = nbrs.length
        color[node] = BLACK
        stack.pop()
      }
    }
  }
  return back
}

// orchestrator 노드(D194) — 노드 id → 'supervisor'(감독자 루프의 dispatch 노드, D137) · 'pool_leader'(풀이 있는 워커 템플릿으로
// 펼치는 spawn 엣지의 출발지, D138). backend/graph_util.orchestrator_roles 의 사본이다 — 둘 다면 감독자다.
// tests/governance/test_loop_classification_parity.py 가 두 판정을 같은 그래프로 맞춘다.
export function orchestratorRoles(nodes, edges) {
  const byId = new Map()
  for (const n of nodes || []) if (n && n.id) byId.set(n.id, n)
  const out = new Map()
  for (const [id, n] of byId) if (n.dispatch && !n.is_template) out.set(id, 'supervisor')
  for (const e of edges || []) {
    if (!e || !Object.prototype.hasOwnProperty.call(e, 'spawn')) continue
    const tmpl = byId.get(e.to)
    if (byId.has(e.from) && !out.has(e.from) && tmpl && tmpl.is_template && tmpl.pool && tmpl.pool.length) {
      out.set(e.from, 'pool_leader')
    }
  }
  return out
}

/** 스웜(D765)의 일꾼 → 그 스웜의 코디네이터(Map). backend/graph_util.swarm_workers 의 사본이다(parity 시험) — 일꾼은 코디네이터의 `swarm.workers` 에만 적히고
 *  엣지를 갖지 않는다. */
export function swarmWorkers(nodes) {
  const rows = (nodes || []).filter((n) => n && typeof n === 'object')
  const ids = new Set(rows.map((n) => n.id))
  const out = new Map()
  for (const n of rows) {
    for (const w of Array.isArray(n.swarm?.workers) ? n.swarm.workers : []) {
      if (typeof w === 'string' && ids.has(w) && w !== n.id && !out.has(w)) out.set(w, n.id)
    }
  }
  return out
}

// 코디네이터에서 일꾼으로 가는 선 — 문서에는 없고 그림에만 있다. 고르거나 지울 수 없으며 id 가 `e<번호>` 가 아니다
const fanId = (worker) => `swarm:${worker}`

// 정방향 엣지(edgeIndex: A→B)를 '반복'으로 — 역방향 루프 엣지(B→A)를 만들어 붙인다.
// 루프는 위상(back 엣지)으로 정의되고 DFS 분류가 노드 배열 순서에 의존하므로(적대리뷰
// 2026-07-11), 새 엣지가 실제로 back 으로 분류되는지 + 기존 엣지 분류가 안 바뀌는지
// 검증한다. 실패 시 반복 대상(A)을 노드 배열 앞으로 옮겨 1회 복구 시도.
// graph 는 호출자가 이미 clone 한 것을 넘긴다(제자리 변형).
// 반환: {selectIndex}(기존 역방향 선택) | {graph 변형됨, selectIndex} | {error}
export function convertEdgeToLoop(graph, edgeIndex) {
  const edges = graph.edges || []
  const e = edges[edgeIndex]
  if (!e) return { error: 'No such connection' }
  const prevBack = loopEdgeIndices(graph.nodes, edges)

  // 역방향 연결이 이미 있으면 새로 만들지 않고 그 엣지를 선택(중복 방지) —
  // back 분류 여부와 무관하게 실제 상태를 보여주는 쪽이 진실하다
  const rev = edges.findIndex((x) => x.from === e.to && x.to === e.from)
  if (rev >= 0) return { selectIndex: rev }

  const b = graph.nodes.find((n) => n.id === e.to)
  const schemaObj = b?.output_schema && typeof b.output_schema === 'object' ? b.output_schema : null
  const hasVerdict = b?.output_contract === 'structured_json' && schemaObj && 'verdict' in schemaObj
  edges.push({
    from: e.to, to: e.from,
    transfer: { mode: 'relay', payload: 'full' },
    // 스폰 워커(템플릿)의 되돌림 = 취합(엔진이 조건 무시, 횟수만큼 통합) — 재시도 기본값 금지.
    // 아니면: verdict 스키마 → '실패 시 반복'(D15 해결까지), 그 외 → 2회 반복(검증기 요구 충족)
    ...(b?.is_template ? { max_iterations: 1 }
      // fail-closed: 판정이 없거나 문구가 흔들려도(FAIL·reject·키 누락) 되돌아야 한다.
      // `== 'fail'` 은 그런 경우 거짓이 되어 재작업 0회로 조용히 통과한다(D71·D72).
      : hasVerdict ? { condition: "output.verdict != 'pass'" } : { max_iterations: 2 }),
  })
  const newIdx = edges.length - 1

  const classifiesOk = (nodesArr) => {
    const back = loopEdgeIndices(nodesArr, edges)
    if (!back.has(newIdx)) return false
    for (let i = 0; i < newIdx; i++) if (back.has(i) !== prevBack.has(i)) return false
    return true
  }
  if (!classifiesOk(graph.nodes)) {
    // 복구: 반복 대상(A=e.from)을 앞으로 — DFS 가 A 부터 방문하면 새 엣지가 back 이 된다
    const ai = graph.nodes.findIndex((n) => n.id === e.from)
    const reordered = ai > 0
      ? [graph.nodes[ai], ...graph.nodes.slice(0, ai), ...graph.nodes.slice(ai + 1)]
      : null
    if (reordered && classifiesOk(reordered)) {
      graph.nodes = reordered
    } else {
      edges.pop() // 원상 복구
      return { error: 'This direction is not classified as a loop (back edge) in the current graph — converting it would change how existing connections are classified, so the change was cancelled.' }
    }
  }
  return { selectIndex: newIdx }
}

// 정방향(비루프) 엣지 기준 longest-path 레이어링 — 배치·건너뛰기(skip) 엣지 판정 공용.
export function computeLayers(nodes, edges = []) {
  const loops = loopEdgeIndices(nodes, edges)
  const layer = Object.create(null)
  nodes.forEach((n) => (layer[n.id] = 0))
  const fwd = edges.map((e, i) => ({ e, i })).filter((x) => !loops.has(x.i)).map((x) => x.e)
  for (let it = 0; it < nodes.length + 1; it++) {
    fwd.forEach((e) => {
      if (layer[e.to] <= layer[e.from]) layer[e.to] = layer[e.from] + 1
    })
  }
  return { layer, loops, fwd }
}

// 렌더 시 노드 크기 — 가로 에이전트 카드(ui-overhaul §8.1, AgentCard compact). 폭은 Agent Hub 카드와 같은 232 이고 높이 64 는 늘
// 그대로다 — 이름 · 부제 · 상태 알약 · 칩이 전부 카드 **안**이라 출력이 생겨도 노드 사각형이 변하지 않고 경로도 다시 짓지 않는다(옛 112px 타일은
// 바깥 아래 캡션이 칩 줄 · 출력 꼬리만큼 자랐다). ⚠️ canvas/BlockTile 의 카드 틀이 이 크기이고, 손잡이는 그 틀의 바깥 변 가운데에 선다 —
// 라우터의 핸들 자리(edgeRouting.portsOf 의 handleOut 4 = 8px 점의 반)와 같아야 엣지가 손잡이에서 나간다.
export const NODE_W = 232
export const NODE_H = 64
// 자동 배치(§8.4 → D552) — 층 사이 가로 간격 · 같은 층 세로 간격 · 원점. 층 사이는 곡선 엣지가 완만하게 휘는 폭(카드 폭의 0.7 남짓)이다.
// 세로 걸음은 가장 붐비는 층이 정한다: 그 층의 줄들이 ROW_BAND 폭에 고르게 벌어지되(갈래 둘이면 300 — 참조 그림의 갈래) 격자(20)에 맞추고 ROW_STEP 아래로는
// 좁히지 않는다. ROW_GAP 36(걸음 100)은 232×64 카드 코퍼스(추적 그래프 · 흐름형 200 · 패리티형 300, 엣지 4,140)를 다시 배치해 잰 최소다(2026-10-22):
// 세로 걸음 80 ~ 140 모두 폴백 0 · 상자 침범 0 이었고 걸음 80 만 꺾임과 레일 우회가 크게 늘었다.
export const LAYER_GAP = 168
export const ROW_GAP = 36
export const ROW_BAND = 300
export const LAYOUT_ORIGIN = 40
export const LAYOUT_GRID = 20
export const LAYER_STEP = NODE_W + LAYER_GAP   // 400
export const ROW_STEP = NODE_H + ROW_GAP       // 100 — 가장 좁은 세로 걸음
/** 가장 붐비는 층의 줄 수 → 세로 걸음 */
export const rowStepFor = (count) =>
  Math.max(ROW_STEP, Math.ceil(ROW_BAND / Math.max(1, count - 1) / LAYOUT_GRID) * LAYOUT_GRID)
// 붙여넣기 · 복제의 자리 — 원본에서 격자 두 칸 오른쪽, 한 줄 아래(세로 틈 16). 원본 카드 위에 겹치지 않는다
export const PASTE_OFFSET = Object.freeze({ x: 40, y: NODE_H + 16 })
// 카드 사이 최소 틈 — 이보다 붙거나 겹친 저장 좌표는 112px 타일 시절의 좌표로 보고 그릴 때 자동 배치로 바꾼다(shownPositions).
// 격자(20)에 끌어 붙인 이웃이 가로 8 · 세로 16 이라 그보다 큰 문턱은 새 카드로 촘촘하게 지은 배치를 매번 버린다. 라우터는 틈 8 을 잰다
export const MIN_NODE_GAP = 8

// 접힌 줄(D641) — 층이 FOLD_LAYERS 보다 많으면 몇 층씩 끊어 줄을 아래로 내린다. 줄 사이 BAND_GAP 은 앞 줄 끝에서 다음 줄 처음으로 돌아가는 엣지와 두 줄의
// 둘레 길(루프)이 지나는 띠다. 한 줄은 BAND_LAYERS 층 이상이고(되돌아가는 엣지가 한 줄에 하나 꼴을 넘지 않게), 줄 수는 노드 무리의 가로세로 비가 LAYOUT_ASPECT 에
// 가장 가까운 것이다. 줄을 뒤집지 않는다 — 손잡이가 왼쪽 입력 · 오른쪽 출력이라 모든 줄이 왼쪽 → 오른쪽이다.
export const FOLD_LAYERS = 6
export const BAND_LAYERS = 3
export const FOLD_CUT = 1
export const BAND_GAP = 160
export const LAYOUT_ASPECT = 2
const LAYOUT_GEOMETRY = Object.freeze({
  layerStep: LAYER_STEP, layerGap: LAYER_GAP, rowStepFor, rowStepLoose: ROW_STEP, cardH: NODE_H, grid: LAYOUT_GRID, origin: LAYOUT_ORIGIN,
  bandGap: BAND_GAP, foldMin: FOLD_LAYERS, bandMin: BAND_LAYERS, foldCut: FOLD_CUT, aspect: LAYOUT_ASPECT,
})

/** 자동 배치의 전부(D641) — `{ pos, bands, perBand, stats }`. 층은 computeLayers(루프는 loopEdgeIndices 그대로 — 불변식 4)이고, 층을 건너뛰는 엣지의 더미 점 ·
 *  교차 수를 세는 순서 매김 · 이웃 중앙값 맞춤 · 줄 접기는 lib/autoLayout.js 가 한다. stats 는 반복 상한이 걸렸는지(capped)와 남은 교차 수다. */
export function layerLayout(nodes, edges = []) {
  const list = nodes || []
  const { layer, loops } = computeLayers(list, edges || [])
  const ids = []
  const seen = new Set()
  for (const n of list) if (!seen.has(n.id)) { seen.add(n.id); ids.push(n.id) }
  const fwd = [], back = []
  ;(edges || []).forEach((e, i) => { if (e) (loops.has(i) ? back : fwd).push([e.from, e.to]) })
  const { pos: at, bands, perBand, stats } = layeredLayout(ids, layer, fwd, LAYOUT_GEOMETRY, back)
  const pos = Object.create(null)
  for (const id of ids) pos[id] = at.get(id)
  return { pos, bands, perBand, stats }
}

// 레이어링 → 자동 배치 좌표 맵(id → 카드 왼쪽 위). 저장된 position 이 없을 때의 폴백이자 Studio `Tidy up` 이 재배치에 쓰는 좌표이고, 조직도(orgChart.orgOrder)는
// 이 좌표의 세로 순서를 층 안의 순서로 읽는다. 같은 자리의 갈래(이웃 점수가 같은 노드)는 적힌 순서대로 위에서 아래로 선다(D552 §7 → D641).
export function layerPositions(nodes, edges = []) {
  return layerLayout(nodes, edges).pos
}

const hasPosition = (n) => !!n.position && typeof n.position.x === 'number' && typeof n.position.y === 'number'

/** 카드 둘이 겹치거나 MIN_NODE_GAP 보다 붙었나 — 두 축 모두에서 틈이 문턱보다 작을 때(대각선으로 거의 닿는 것도 붙은 것이다). */
function cramped(pos) {
  const ps = Object.values(pos)
  for (let i = 0; i < ps.length; i++) {
    for (let j = i + 1; j < ps.length; j++) {
      const a = ps[i], b = ps[j]
      const gx = Math.max(b.x - (a.x + NODE_W), a.x - (b.x + NODE_W))
      const gy = Math.max(b.y - (a.y + NODE_H), a.y - (b.y + NODE_H))
      if (Math.max(gx, gy) < MIN_NODE_GAP) return true
    }
  }
  return false
}

// 닻으로 쓸 수 있는 좌표의 한계(D641) — 유한하고 절댓값이 이 안인 좌표만 새 노드의 이웃 자리 · 겹침 검사에 쓴다. 실제 캔버스는 수만 px 안이고, 이 안에서는
// 층 걸음(400) · 줄 걸음(100)을 더한 값이 정확하다(1e20 같은 좌표에 400 을 더해도 수가 나아가지 않아 새 노드가 닻과 같은 자리를 받았다 — 교차 검토 1차 P2).
// 그 밖의 저장 좌표(NaN · Infinity · 이보다 큰 수)는 사람이 놓은 그대로 두되 닻으로 쓰지 않는다
export const COORD_LIMIT = 1e6
const usable = (p) => !!p && Number.isFinite(p.x) && Number.isFinite(p.y) && Math.abs(p.x) <= COORD_LIMIT && Math.abs(p.y) <= COORD_LIMIT
// 카드 둘이 가로로 이만큼 떨어지면 겹치지 않는다(카드 폭 + 최소 틈). 세로는 한 줄 걸음(ROW_STEP)
const SLOT_W = NODE_W + MIN_NODE_GAP
const intoLimit = (v, fallback) => (Number.isFinite(v) ? Math.min(COORD_LIMIT, Math.max(-COORD_LIMIT, v)) : fallback)

/** 조각(piece — 카드 하나, 또는 붙여넣은 조각의 카드들)을 한 줄 걸음(ROW_STEP)씩 내리는 걸음의 표(D641, 교차 검토 3차). add(q) 는 카드 q 가 막는 걸음 — 조각의
 *  어느 카드가 q 와 가로 SLOT_W · 세로 reach 안에 드는 걸음 — 을 적고(reach ≤ ROW_STEP 이라 쌍마다 둘까지), first() 는 조각의 모든 카드가 한계 안이고 적힌 어느
 *  카드에도 막히지 않는 가장 작은 걸음 수다(한계 안에 없으면 -1 — 조각이 처음부터 한계 밖이어도). 카드마다 한 번 적고 막힌 걸음은 늘기만 하므로, 카드를 더해
 *  가며 다시 물어도 first() 는 지난 답에서 이어 찾는다.
 *  옛 판은 걸음마다 모든 카드를 다시 훑어 같은 열에 새 카드가 쌓일수록 세제곱 일이 됐고(좌표 없는 노드 5,000 의 부채꼴이 33.8 초), 걸음 수를 다른 카드 수로
 *  끊어 조각의 카드 여럿이 차례로 막는 걸음을 다 보기 전에 찾기를 멈췄다. */
function stepTable(piece, reach) {
  let top = -1   // 가장 아래 카드가 한계에 닿는 걸음
  if (piece.length && piece.every(usable)) {
    top = Infinity
    for (const p of piece) top = Math.min(top, Math.floor((COORD_LIMIT - p.y) / ROW_STEP))
  }
  const blocked = new Set()
  let at = 0   // 지금까지의 첫 빈 걸음 — 그 앞은 모두 막혔다
  return {
    add(q) {
      for (const p of piece) {
        if (!(Math.abs(q.x - p.x) < SLOT_W)) continue
        // q 가 막을 수 있는 걸음은 그 높이 언저리(d, d + 1)다 — 0 ~ top 밖이면(위로 먼 카드 · 한계 아래로 먼 카드 · NaN · Infinity) 고를 걸음이 없다
        const d = Math.floor((q.y - p.y) / ROW_STEP)
        for (let k = Math.max(at, d - 1); k <= Math.min(top, d + 2); k++) if (Math.abs(q.y - (p.y + k * ROW_STEP)) < reach) blocked.add(k)
      }
    },
    first() {
      while (at <= top && blocked.has(at)) at++
      return at <= top ? at : -1
    },
  }
}

const firstFreeStep = (piece, cards, reach) => {
  const table = stepTable(piece, reach)
  for (const q of cards) table.add(q)
  return table.first()
}

/** 새로 놓는 카드 하나의 빈 자리(D641) — 바라는 자리(want)에 가깝고, 한계(COORD_LIMIT) 안이며, cards 의 어느 카드와도 겹치지 않는 자리. cards 는 이미 자리를
 *  가진 **모든** 카드다(사람이 놓은 것 · 이 판에서 앞서 놓인 것, 한계 밖이어도). 겹침은 두 카드의 거리로 재므로 먼 카드는 저절로 빠지고, NaN · Infinity 카드는
 *  어디에도 겹치지 않는다. 한 번 부를 때 카드를 열마다 한 번만 훑는다(교차 검토 3차 P2).
 *  · 먼저 want 에서 한 줄 걸음씩 내린다(stepTable) — 보통의 좌표에서는 이것으로 끝난다. memo(Map)를 주면 바라는 자리마다 걸음의 표를 남겨, 같은 자리를 다시
 *    바랄 때 그 뒤에 더해진 카드만 적는다 — 한 노드에서 갈라진 좌표 없는 노드 여럿이 모두 같은 자리를 바라는 부채꼴이 노드 수에 비례하는 일이 된다. cards 가
 *    덧붙이기만 하는 같은 배열일 때만 맞다(placeMissing).
 *  · 내리다 한계에 막히면 want 에 가까운 열부터 한계 안을 끝까지 찾는다. 한 열의 빈 구간은 한계 끝이거나 그 열을 막는 카드의 위아래 끝(q.y ± ROW_STEP)에서
 *    시작하므로 그 값들만 보면 빈 곳을 놓치지 않는다. 후보 하나가 비었는지는 그 열의 카드를 한 줄 걸음 칸으로 나눠 둔 표(rows)의 이웃 세 칸만 본다 — 두 높이가
 *    한 줄 걸음보다 가까우면 칸 번호가 하나 넘게 다르지 않다. 한 열을 다 덮으려면 그 열에 카드가 COORD_LIMIT / ROW_STEP(1만) 장 넘게 있어야 한다.
 *  옛 판은 한계에 막히면 무리 아래로 물러나 한계를 넘은 자리를 그대로 받아들였고, 다음 노드의 겹침 검사가 한계 밖 카드를 빼고 재어 둘이 같은 자리를 받았다
 *  (교차 검토 2차 P2). */
function freeSpot(want, cards, memo = null) {
  if (usable(want)) {
    let k
    if (memo) {
      const key = `${want.x},${want.y}`
      let m = memo.get(key)
      if (!m) memo.set(key, (m = { table: stepTable([want], ROW_STEP), seen: 0 }))
      for (; m.seen < cards.length; m.seen++) m.table.add(cards[m.seen])
      k = m.table.first()
    } else k = firstFreeStep([want], cards, ROW_STEP)
    const p = k >= 0 ? { x: want.x, y: want.y + k * ROW_STEP } : null
    if (usable(p)) return p
  }
  const x0 = intoLimit(want.x, LAYOUT_ORIGIN), y0 = intoLimit(want.y, LAYOUT_ORIGIN)
  const columns = 2 * Math.ceil((2 * COORD_LIMIT) / SLOT_W) + 1
  for (let k = 0; k < columns; k++) {
    const x = x0 + (k % 2 ? -1 : 1) * Math.ceil(k / 2) * SLOT_W   // x0, 왼쪽 한 열, 오른쪽 한 열, …
    if (Math.abs(x) > COORD_LIMIT) continue
    const ys = []
    const rows = new Map()
    for (const q of cards) {
      if (!(Math.abs(q.x - x) < SLOT_W && Math.abs(q.y) < COORD_LIMIT + 2 * ROW_STEP)) continue
      ys.push(q.y)
      const r = Math.floor(q.y / ROW_STEP)
      if (rows.has(r)) rows.get(r).push(q.y)
      else rows.set(r, [q.y])
    }
    const taken = (y) => {
      const r = Math.floor(y / ROW_STEP)
      for (let i = r - 1; i <= r + 1; i++) for (const qy of rows.get(i) || []) if (Math.abs(qy - y) < ROW_STEP) return true
      return false
    }
    let best = null
    const consider = (y) => {
      if (!(Math.abs(y) <= COORD_LIMIT) || taken(y)) return
      const d = Math.abs(y - y0), bd = best == null ? Infinity : Math.abs(best - y0)
      if (d < bd || (d === bd && y > best)) best = y   // 거리가 같으면 아래
    }
    consider(y0); consider(-COORD_LIMIT); consider(COORD_LIMIT)
    for (const qy of ys) { consider(qy - ROW_STEP); consider(qy + ROW_STEP) }
    if (best != null) return { x, y: best }
  }
  return { x: x0, y: y0 }   // 닿지 않는다 — 한계 안의 모든 열을 덮으려면 카드가 수천만 장이어야 한다
}

const finiteSpot = (p) => !!p && Number.isFinite(p.x) && Number.isFinite(p.y)
// 두 카드가 붙거나 겹친다 — 사이 틈이 두 축 모두 MIN_NODE_GAP 보다 좁다(cramped 와 같은 정의)
const touching = (p, q) => Math.abs(q.x - p.x) < SLOT_W && Math.abs(q.y - p.y) < NODE_H + MIN_NODE_GAP

/** 새 카드의 마지막 관문(D641, 교차 검토 2차) — 캔버스에 넘기기 직전의 자리(spots: 노드 id → 좌표)에서 fresh 의 카드(이번에 코드가 자리를 정한 카드)를 다른
 *  어떤 카드와도 붙거나 겹치지 않는, 한계(COORD_LIMIT) 안의 유한한 자리에 세운다. fresh 가 아닌 카드(사람이 놓거나 끈 자리 · 이미 그려 둔 자리)는 그대로이고,
 *  그 카드끼리 겹쳐 있어도 건드리지 않는다. 이미 비어 있는 자리의 새 카드도 그대로다 — 겹친 새 카드만 freeSpot 이 옮긴다(fresh 차례로, 앞서 선 새 카드도 장애물).
 *  together — 붙여넣은 조각처럼 새 카드가 한 무리면 무리째 한 줄 걸음씩 내려 모양을 지킨다(무리 안의 겹침은 원본 그대로라 재지 않는다). 내릴 걸음은
 *  firstFreeStep 이 한계 안에서 끝까지 찾는다 — 옛 판은 걸음 수를 다른 카드 수로 끊어, 카드 하나가 조각의 카드 넷을 차례로 막으면 찾기를 멈추고 한 장만 옮겨
 *  조각의 모양을 쓸데없이 바꿨다(교차 검토 3차 P2). 한계 안에 그런 걸음이 없을 때(조각이 처음부터 한계 밖일 때 포함)만 한 장씩 옮긴다.
 *  새 노드의 자리를 정하는 길이 모두 이것을 지난다: 좌표 없는 노드(shownPositions → 캔버스 · 편집기의 adoptLayout · reloadExternal), 읽기 캔버스의 새로 읽기
 *  (keepShownPositions — 끌어 둔 자리 위), 편집기에서 더하는 노드(spotForNew) · 붙여넣기와 복제(settleNewNodes). 바깥 변경을 합칠 때 좌표 없이 온 노드는 첫 길이고,
 *  바깥 판이 저장 좌표를 준 노드는 사람이 놓은 자리라 지나지 않는다(교차 검토 3차). 길마다 따로 막던 옛 판은 회차마다 다른 길에서 새 카드가
 *  기존 카드 위에 섰다(교차 검토 1차 P1 · 2차 P1 · P2). 되돌리기 · 다시 하기는 그때의 판을 그대로 되살리고, Tidy up 은 모두를 자동 배치로 다시 놓아 새로 놓이는
 *  카드가 따로 없다. */
export function clearNewCards(spots, fresh, { together = false } = {}) {
  const isNew = new Set(fresh)
  const out = Object.create(null)
  const cards = []
  for (const id of Object.keys(spots)) {
    out[id] = spots[id]
    if (!isNew.has(id) && finiteSpot(spots[id])) cards.push(spots[id])
  }
  const clear = (p) => usable(p) && !cards.some((q) => touching(p, q))
  const ids = [...isNew]
  if (together && ids.length && ids.every((id) => finiteSpot(spots[id]))) {
    const k = firstFreeStep(ids.map((id) => spots[id]), cards, NODE_H + MIN_NODE_GAP)
    if (k === 0) return out
    const moved = k > 0 ? ids.map((id) => ({ x: spots[id].x, y: spots[id].y + k * ROW_STEP })) : []
    if (k > 0 && moved.every(usable)) {
      ids.forEach((id, i) => { out[id] = moved[i] })
      return out
    }
  }
  for (const id of ids) {
    const p = spots[id]
    const spot = clear(p) ? p : freeSpot(p || {}, cards)
    out[id] = spot
    cards.push(spot)
  }
  return out
}

/** 좌표가 없는 노드의 자리(D641) — 캔버스의 shownPositions(편집기의 adoptLayout · reloadExternal 도 이것을 지난다)가 부르고, 결과는 clearNewCards 를 지난다.
 *  자리가 있는 노드(kept)는 그대로 두고, 없는 노드만 층(computeLayers) 차례 · 적힌 차례로 하나씩 놓는다. 바라는 자리는 자리를 받은 정방향 앞 노드가 있으면 그
 *  오른쪽 한 층(가장 오른쪽 앞 노드 + LAYER_STEP, 높이는 앞 노드들의 가운데), 없고 뒤 노드가 있으면 그 왼쪽 한 층, 둘 다 없으면 놓인 카드 무리 아래 BAND_GAP 이고,
 *  닻은 쓸 수 있는 좌표(usable)만이다. 실제 자리는 freeSpot 이 그 판의 모든 카드(앞서 놓은 새 카드까지)를 보고 고른다. 루프 판정은 computeLayers 의
 *  loops(= loopEdgeIndices) 그대로다(불변식 4). */
function placeMissing(nodes, edges, kept) {
  const { layer, loops } = computeLayers(nodes, edges)
  const pos = Object.create(null)
  // 자리를 가진 모든 카드와 쓸 수 있는 카드 무리의 왼쪽 끝 · 아래 끝 — 놓을 때마다 더한다(노드마다 다시 모으면 그것만으로 노드 수의 제곱이다)
  const cards = []
  let left = Infinity, bottom = -Infinity
  const take = (id, p) => {
    pos[id] = p
    cards.push(p)
    if (usable(p)) { left = Math.min(left, p.x); bottom = Math.max(bottom, p.y) }
  }
  for (const id of Object.keys(kept)) take(id, kept[id])
  const steps = new Map()   // 바라는 자리마다의 걸음 표(freeSpot) — cards 는 take 가 덧붙이기만 한다
  const preds = Object.create(null), succs = Object.create(null)
  for (const n of nodes) { preds[n.id] = []; succs[n.id] = [] }
  edges.forEach((e, i) => {
    if (!e || loops.has(i) || !(e.from in preds) || !(e.to in preds) || e.from === e.to) return
    succs[e.from].push(e.to); preds[e.to].push(e.from)
  })
  const order = nodes.map((n, i) => ({ n, i })).filter(({ n }) => !(n.id in pos))
    .sort((a, b) => (layer[a.n.id] || 0) - (layer[b.n.id] || 0) || a.i - b.i)
  const middle = (ys) => { const s = [...ys].sort((a, b) => a - b); return s[(s.length - 1) >> 1] }
  const anchors = (ids) => ids.filter((id) => id in pos && usable(pos[id])).map((id) => pos[id])
  for (const { n } of order) {
    if (n.id in pos) continue
    const before = anchors(preds[n.id])
    const after = anchors(succs[n.id])
    let want
    if (before.length) want = { x: Math.max(...before.map((p) => p.x)) + LAYER_STEP, y: middle(before.map((p) => p.y)) }
    else if (after.length) want = { x: Math.min(...after.map((p) => p.x)) - LAYER_STEP, y: middle(after.map((p) => p.y)) }
    else want = left < Infinity ? { x: left, y: bottom + NODE_H + BAND_GAP } : { x: LAYOUT_ORIGIN, y: LAYOUT_ORIGIN }
    take(n.id, freeSpot(want, cards, steps))
  }
  return pos
}

/** 그릴 좌표(D641 이 D552 의 규칙을 고쳤다) — 사람이 놓은 자리는 Tidy up 전에는 움직이지 않는다.
 *  · 저장 좌표가 하나도 없으면(Del 이 지은 팀 전부) 자동 배치(layerPositions).
 *  · 저장 좌표끼리 232×64 카드로 겹치거나 붙으면(112px 정사각 타일 시절의 저장 팀 · 옛 run 의 스냅샷) 그래프 전체를 자동 배치로 그린다(ui-overhaul §8.4 — ux06
 *    의 옛 좌표 규칙). 이 판정은 **저장 좌표끼리만** 본다 — 옛 판은 좌표 없는 노드의 자동 자리까지 섞어 재서, 자동 배치가 바뀌면 사람이 놓은 노드까지 통째로 다시
 *    흘렀다. fitLegacy=false 면 이 판정을 하지 않는다 — 편집기는 팀을 열 때 한 번 판정하고(adoptLayout) 그 뒤로는 사람이 겹쳐 놓은 배치를 그대로 그린다.
 *  · 일부만 좌표가 있으면 그 좌표는 그대로, 없는 노드만 placeMissing 이 이웃 곁에 놓는다.
 *  그릴 때만이다 — 저장 파일과 `runs/` 는 고치지 않는다(불변식 5). 좌표가 다 있으면 자동 배치를 계산하지 않는다(편집 중 매 렌더에 불린다). */
export function shownPositions(nodes, edges = [], { fitLegacy = true } = {}) {
  const kept = Object.create(null)
  for (const n of nodes) if (hasPosition(n) && !(n.id in kept)) kept[n.id] = { x: n.position.x, y: n.position.y }
  const stored = Object.keys(kept).length
  if (!stored) return { pos: layerPositions(nodes, edges), legacy: false }
  if (fitLegacy && cramped(kept)) return { pos: layerPositions(nodes, edges), legacy: true }
  if (nodes.every(hasPosition)) return { pos: kept, legacy: false }
  return { pos: clearNewCards(placeMissing(nodes, edges, kept), nodes.filter((n) => !(n.id in kept)).map((n) => n.id)), legacy: false }
}

/** 캔버스의 끌기 기억(ExecutionView 의 posRef — 노드 id → 끌어 놓은 자리) 가운데 지금 그릴 노드의 것만 남긴 사본(D641, 교차 검토 4차 P2). 노드가 판에서
 *  사라지면 그 기억도 버린다 — 옛 캔버스는 지운 노드의 기억을 남겨, 같은 id 로 다시 더한 노드(freeId · 붙여넣기의 `<id>_copy` 가 같은 id 를 준다)를 낡은 자리에
 *  그렸고, 그 카드는 끌어 둔 카드로 처리돼 관문(clearNewCards)도 건너뛰었다(그 자리의 다른 카드와 겹쳤다). 버릴 것이 없으면 같은 객체다. */
export function liveMoves(moved, nodes) {
  const ids = new Set((nodes || []).map((n) => n.id))
  const keys = Object.keys(moved || {})
  if (keys.every((k) => ids.has(k))) return moved
  const out = Object.create(null)
  for (const k of keys) if (ids.has(k)) out[k] = moved[k]
  return out
}

/** 캔버스가 받은 노드 변경을 가른다(D641, 독립 검토 5 · 6차) — `{ apply, moves }`. apply 는 캔버스(applyNodeChanges)에 적용할 변경, moves 는 판에 적을 굳은 이동
 *  ([노드 id, 자리] 목록)이다.
 *  · xyflow 12.11 은 끌기를 놓을 때 옮긴 카드 전부를, 화살표 키를 누를 때마다 고른 카드 전부를 dragging: false 인 position 변경으로 알린다. onNodeDragStop 은 잡은
 *    카드 하나만 넘겨, 옛 캔버스는 여럿을 고른 채 끈 나머지 카드와 화살표 키로 민 카드를 캔버스에서만 옮겼다 — 판의 옛 자리를 본 관문이 새 카드를 그 카드 위에
 *    세웠고 Save 는 그 이동을 버렸다(5차 P2, dev 에도 있던 결함).
 *  · 같은 변경이 낡은 채로도 온다. XYDrag 는 끌던 카드 목록(dragItems)을 제스처마다 비우지 않아, 끌기가 시작되기 전에 중단되면(두 손가락 터치 · 누르고 있던 카드를
 *    지움) 지난 끌기의 자리를 dragging: false 로 다시 낸다 — 그대로 받으면 되돌린 이동 · 다시 읽은 판이 사람의 끌기 없이 그 자리로 돌아갔다(6차 P2).
 *  그래서 굳은 변경은 둘만 받는다: 이번 끌기에서 dragging: true 변경을 받은 카드(xyflow 는 끌기에서 자리가 바뀌면 끄는 카드 전부를 dragging: true 로 먼저 알린다 —
 *  live 에 적어 두고 굳으면 지운다), 화살표 키를 처리하는 동안(byKey) 온 것. 나머지 굳은 변경은 캔버스에도 판에도 적지 않는다. live 는 캔버스가 쥔 Set 이고 이
 *  함수가 고친다. */
export function splitNodeChanges(changes, live, { byKey = false } = {}) {
  const apply = []
  const moves = []
  for (const c of changes || []) {
    const pos = c?.type === 'position' && c.position ? c.position : null
    if (pos && c.dragging === true) live.add(c.id)
    else if (pos && c.dragging === false) {
      if (!(live.delete(c.id) || byKey)) continue   // 낡은 변경 — 지난 끌기의 자리
      moves.push([c.id, { x: pos.x, y: pos.y }])
    }
    apply.push(c)
  }
  return { apply, moves }
}

/** 끌기의 끝(xyflow onNodeDragStop 의 nodes — 끈 카드들의 마지막 자리)을 굳은 변경으로 옮긴다(D641, 독립 검토 7차). 보통은 굳은 변경이 먼저 와 splitNodeChanges 의
 *  끌던 카드 표시가 비어 있어 이것은 아무것도 받지 않는다. 터치로 끄는 도중 같은 카드에 둘째 손가락이 닿았다 떨어지면 xyflow 는 그 제스처의 시작이 되돌린
 *  nodePositionsChanged 때문에 굳은 변경 없이 이것만 부른다 — 그때 화면의 마지막 자리가 판에 가는 길이다. */
export function dragEndChanges(nodes) {
  return (nodes || []).filter((n) => n && n.position).map((n) => ({ id: n.id, type: 'position', position: n.position, dragging: false }))
}

/** 끌던 카드 표시(splitNodeChanges 의 live) 가운데 지금 그릴 노드의 것만 남긴 사본(D641, 독립 검토 7차) — 끄는 도중 지운 카드는 끝이 오지 않는다(XYDrag 가 그
 *  노드의 수신기를 걷는다). 남겨 두면 그 id 의 낡은 변경을 뒤에 다시 받았다. 버릴 것이 없으면 같은 Set 이다. */
export function liveDrags(live, nodes) {
  if (!live.size) return live
  const ids = new Set((nodes || []).map((n) => n.id))
  if ([...live].every((id) => ids.has(id))) return live
  return new Set([...live].filter((id) => ids.has(id)))
}

/** 캔버스가 그릴 자리(ExecutionView 의 노드 병합, D641) — computed 는 새로 계산한 rfNodes, prev 는 지금 그린 rfNodes, moved 는 이 캔버스에서 끌어 놓은 자리
 *  (드래그가 끝난 노드), base 는 지난번에 계산한 자리. 돌려주는 값은 노드 id → 좌표다. 노드마다:
 *  · 끌어 놓은 자리가 있으면 그것.
 *  · 계산한 자리가 지난번과 같으면 지금 그린 자리 — 드래그 도중에 라이브 사건 · 편집이 다시 계산해도 손에 든 카드가 튀지 않는다.
 *  · 계산한 자리가 바뀌었거나 새 노드면 새 자리. 옛 판은 지금 그린 자리를 늘 남겨, 그래프가 자라 자동 배치의 접힘이 바뀌면(사슬 n0 → … → n6 에 n7 을
 *    더하면 둘째 줄이 생긴다) 남은 n6 과 새 n7 이 같은 자리에 섰다(교차 검토 1차 P1). 끌어 놓은 자리가 없는 읽기 캔버스는 늘 새 배치 그대로다.
 *  마지막으로 새 자리를 받은 카드 가운데 코드가 정한 자리(저장 좌표가 아닌 자리)를 clearNewCards 에 넘긴다 — 끌어 놓은 카드 위에 새 계산 자리가 서면 새 카드만
 *  비킨다(교차 검토 2차). 저장 좌표를 그대로 그리는 카드(편집 캔버스의 모든 카드)는 사람이 놓은 자리라 옮기지 않는다. */
export function keepShownPositions(computed, prev, { moved = {}, base = {} } = {}) {
  const prevBy = Object.create(null)
  for (const p of prev || []) prevBy[p.id] = p
  const out = Object.create(null)
  const fresh = []
  // 자기 속성만 본다 — 노드 id 가 `constructor` 같은 Object 의 이름이면 보통 객체(posRef 의 `{}`)에서 상속 속성을 집는다
  const own = (o, k) => (o && Object.prototype.hasOwnProperty.call(o, k) ? o[k] : undefined)
  for (const n of computed) {
    const p = prevBy[n.id], b = own(base, n.id), hand = own(moved, n.id)
    const steady = !!p && !!b && b.x === n.position.x && b.y === n.position.y
    out[n.id] = hand || (steady ? p.position : n.position)
    const spec = n.data?.spec?.position
    if (!hand && !steady && !(spec && Object.is(spec.x, n.position.x) && Object.is(spec.y, n.position.y))) fresh.push(n.id)
  }
  return fresh.length ? clearNewCards(out, fresh) : out
}

/** 편집기에 넘기는 판의 자리 — 첫 걸음(D641): 이미 자리가 정해진 노드만 자리를 갖는다. 저장 좌표는 그대로 두되, 저장 좌표끼리 겹치거나 붙으면(112px 타일 시절의
 *  옛 좌표) 사람이 놓은 자리로 보지 않고 걷는다. 저장 좌표가 없는(걷힌) 노드가 prior(앞서 연 판 — 불러온 판)에서 자리를 받았으면 그 자리를 쓴다 — 아는 노드는
 *  움직이지 않는다. 나머지(새 노드)는 자리가 없는 채로 둔다. 자리는 둘째 걸음(fillPositions)이 판이 다 정해진 뒤에 놓는다. 바뀐 것이 없으면 같은 문서다. */
export function keepKnownSpots(doc, prior = null) {
  const g = doc?.graph
  if (!g?.nodes?.length) return doc
  const stored = Object.create(null)
  for (const n of g.nodes) if (hasPosition(n) && !(n.id in stored)) stored[n.id] = n.position
  const legacy = cramped(stored)
  const before = Object.create(null)
  for (const n of prior?.graph?.nodes || []) if (n && hasPosition(n) && !(n.id in before)) before[n.id] = n.position
  const nodes = g.nodes.map((n) => {
    if (hasPosition(n) && !legacy) return n
    const { position, ...rest } = n
    if (before[n.id]) return { ...rest, position: { x: before[n.id].x, y: before[n.id].y } }
    return 'position' in n ? rest : n
  })
  if (nodes.every((n, i) => n === g.nodes[i])) return doc
  return { ...doc, graph: { ...g, nodes } }
}

/** 편집기에 넘기는 판의 자리 — 둘째 걸음(D641): 자리가 없는 노드를 그 판의 다른 모든 카드를 보고 놓는다(placeMissing). 자리가 있는 노드는 같은 객체 그대로이고,
 *  옛 좌표 판정은 하지 않는다(첫 걸음이 했다 — 편집 중 사람이 붙여 놓은 카드를 옛 좌표로 보지 않는다). 다 있으면 같은 문서다.
 *  편집기는 이것을 캔버스에 넘기기 **직전**, 판이 다 정해진 뒤에 한 번 부른다 — 바깥 변경을 합칠 때는 합친 뒤다(reloadExternal). */
export function fillPositions(doc) {
  const g = doc?.graph
  if (!g?.nodes?.length || g.nodes.every(hasPosition)) return doc
  const { pos } = shownPositions(g.nodes, g.edges || [], { fitLegacy: false })
  return { ...doc, graph: { ...g, nodes: g.nodes.map((n) => (hasPosition(n) ? n : { ...n, position: { x: pos[n.id].x, y: pos[n.id].y } })) } }
}

/** 편집기가 팀을 열 때 — 그릴 좌표를 저장 좌표 자리에 담은 사본(D641). 옛 좌표면 전체 자동 배치, 좌표 없는 노드는 그려질 자리를 받는다. 저장 좌표가 있는 노드는
 *  같은 객체 그대로고, 좌표가 다 있고 옛 좌표가 아니면 같은 문서다.
 *  메모리 안의 일이다: 새 좌표는 사람이 Save 나 Tidy up 을 누를 때만 저장된다. 여는 쪽은 이 사본을 '불러온 판'(dirty 비교의 기준)으로도 쓴다 — 여는 것만으로
 *  저장 안 된 변경이 서지 않는다. 좌표를 채워 두면 편집 중 노드 · 엣지를 더하고 지워도 다른 카드가 다시 흐르지 않는다. */
export function adoptLayout(doc) {
  return fillPositions(keepKnownSpots(doc))
}

/** 바깥에서 바뀐 팀을 편집기에 다시 읽기(D641) — Reload(local 없음)와 Merge(local = 지금 작업본) 둘 다 이 길이다. base 는 불러온 판(그릴 좌표가 다 담겨
 *  있다), fetched 는 서버에서 새로 읽은 문서다. 돌려주는 값은 `{ loaded, document, conflicts }` — 새 불러온 판, 편집기에 넘길 판, 합치기 충돌.
 *  · 아는 노드는 불러온 판의 자리를 쓴다(keepKnownSpots) — 세 판이 같은 좌표를 봐 그 자리가 합치기 충돌이 되지 않는다.
 *  · 좌표 없이 온 새 노드는 자리가 없는 채로 합치고, 자리는 합친 **뒤에** 그 판의 모든 카드(지켜 둔 내 끌기 · 내가 더한 노드까지)를 보고 정한다
 *    (fillPositions → shownPositions → clearNewCards). 옛 판은 합치기 전의 판으로 자리를 정해, 저장하지 않고 끌어 둔 카드와 새 카드가 같은 자리에 섰다(교차
 *    검토 2차 P1).
 *  · 바깥 판이 **저장한 좌표**는 그쪽 사람이 놓은 자리다 — 내 카드와 겹쳐도 고쳐 쓰지 않는다(사람이 놓은 카드끼리의 겹침은 관문이 건드리지 않는다). 한때 그 노드도
 *    관문에 넘겨 비키게 했더니, 협업자가 일부러 놓은 자리를 Merge 가 알림 없이 바꾸고 다음 Save 가 그 자리를 저장했다(교차 검토 3차 P2). 겹친 두 카드는 화면에
 *    그대로 보이고 어느 쪽이든 사람이 옮긴다.
 *  새 불러온 판은 서버 판에 새 노드의 자리를 채운 것이다 — Reload 면 편집기에 넘길 판과 같아 저장 안 된 변경이 서지 않는다. Reload 가 끌기의 자리 기억을 버리는
 *  것은 편집기의 일이다(StructureEditor 의 resetHist 가 캔버스의 좌표 캐시를 비운다). */
export function reloadExternal(base, fetched, local = null) {
  const remote = keepKnownSpots(fetched, base)
  const loaded = fillPositions(remote)
  if (!local) return { loaded, document: loaded, conflicts: [] }
  const { document, conflicts } = mergeDocuments(base, local, remote)
  if (conflicts.length) return { loaded, document, conflicts }
  return { loaded, document: fillPositions(document), conflicts }
}

/** 판(doc)의 ids 노드를 새로 놓이는 카드로 보고 clearNewCards 에 넘긴 사본(D641) — 옮긴 노드만 새 객체다. 편집기의 붙여넣기 · 복제(together: 조각째)가
 *  부른다. 자리가 없는 노드가 남아 있으면 먼저 그려질 자리를 받는다(fillPositions). 바뀐 것이 없으면 같은 문서다. */
export function settleNewNodes(doc, ids, { together = false } = {}) {
  const g = doc?.graph
  if (!g?.nodes?.length || !ids.length) return doc
  const filled = fillPositions(doc)
  const spots = Object.create(null)
  for (const n of filled.graph.nodes) if (!(n.id in spots)) spots[n.id] = n.position
  const fresh = new Set(ids.filter((id) => id in spots))
  const placed = clearNewCards(spots, [...fresh], { together })
  // 같은 id 가 둘이면 첫 노드만 본다(spots 가 첫 노드의 자리다)
  const nodes = filled.graph.nodes.map((n) => (fresh.has(n.id) && spots[n.id] === n.position && placed[n.id] !== n.position
    ? { ...n, position: { x: placed[n.id].x, y: placed[n.id].y } } : n))
  if (nodes.every((n, i) => n === filled.graph.nodes[i])) return filled
  return { ...filled, graph: { ...filled.graph, nodes } }
}

/** 편집기에서 더하는 노드 하나의 자리(D641 — StructureEditor 의 옛 freeSlot · placeRightOf 를 옮겼다). `+` 로 누른 노드(fromId)가 있으면 그 오른쪽 한 층(같은
 *  높이), 그 자리가 다른 카드와 붙으면 · 누른 노드가 없으면 모든 카드의 오른쪽 새 열(가장 위 카드의 높이). 카드는 지금 그려진 자리(저장 안 한 끌기까지)이고
 *  닻은 쓸 수 있는 좌표(usable)만이다. 바라는 자리는 clearNewCards 를 지나 어떤 카드와도 겹치지 않는 한계 안의 자리가 된다. */
export function spotForNew(graph, fromId = null) {
  const drawn = shownPositions(graph?.nodes || [], graph?.edges || [], { fitLegacy: false }).pos
  const cards = Object.values(drawn).filter(usable)
  let want = cards.length
    ? { x: Math.max(...cards.map((p) => p.x)) + LAYER_STEP, y: Math.min(...cards.map((p) => p.y)) }
    : { x: LAYOUT_ORIGIN, y: LAYOUT_ORIGIN }
  const from = fromId != null && Object.prototype.hasOwnProperty.call(drawn, fromId) ? drawn[fromId] : null
  if (usable(from)) {
    const right = { x: from.x + LAYER_STEP, y: from.y }
    if (!Object.values(drawn).some((q) => finiteSpot(q) && touching(right, q))) want = right
  }
  let key = '\u0000new'
  while (key in drawn) key += '\u0000'
  return clearNewCards(Object.assign(Object.create(null), drawn, { [key]: want }), [key])[key]
}

// 사건의 노드 이름 → 그래프의 노드 id. spawn 인스턴스(`t#i`)는 템플릿으로, 펼친 중첩 팀의 안쪽(`blk.inner`)은 블록으로 접는다(ExecutionView 의 live 집계와 같은 규약)
function eventBase(graph) {
  const ids = new Set((graph?.nodes || []).map((n) => n.id))
  return (name) => {
    const b = String(name).split('#')[0]
    return ids.has(b) ? b : b.split('.')[0]
  }
}

/** 지금 도는 노드(D552) — 흐르는 엣지(activeEdges)의 기준인 노드 id 집합. 사건을 **원래 이름**(spawn 인스턴스 `t#i` · 중첩 팀의 안쪽 `blk.x`)마다 따라가
 *  마지막 상태가 running 인 이름을 템플릿 · 블록으로 접는다. 카드의 접힌 상태(ExecutionView 의 live)는 인스턴스 하나가 끝나면 템플릿을 done 으로 덮어서,
 *  다른 인스턴스가 아직 도는데도 멈춘 것으로 읽는다. 사람을 기다리는 동안(permission_required)은 도는 것으로 세지 않는다 — 카드가 Needs you 다.
 *  사후 기록(runDetail.node_states)이 있으면 그것이 이긴다. 단, 진행 중 응답(`status === 'running'`)의 초기 스냅샷은
 *  라이브 이벤트가 이미 상태를 갱신한 노드를 덮어쓰지 않는다. */
const RUNNING_RAW = Symbol('runningRaw')

function rawRunningNames(events = [], runDetail = null) {
  const st = Object.create(null)
  const evMeta = Object.create(null)
  const note = (n, state, idx, ev) => {
    st[n] = state
    evMeta[n] = {
      idx,
      ts: ev.ts || null,
      iteration: Number.isFinite(ev.iteration) ? ev.iteration : null,
      state,
    }
  }
  for (let idx = 0; idx < events.length; idx += 1) {
    const ev = events[idx]
    const n = ev.node
    if (!n) continue
    if (ev.event === 'node_start') note(n, 'running', idx, ev)
    else if (ev.event === 'node_end') note(n, legacyToState(ev.status) || 'done', idx, ev)
    else if (ev.event === 'node_skipped') note(n, 'skipped', idx, ev)
    else if (ev.event === 'node_state' && ev.state) note(n, ev.state, idx, ev)
    else if (ev.event === 'permission_required') note(n, 'waiting', idx, ev)
    else if (ev.event === 'permission_resolved' && st[n] === 'waiting') note(n, 'running', idx, ev)
  }
  const liveSnapshot = runDetail?.status === 'running'
  const snapshotNext = Number.isInteger(runDetail?.next) ? runDetail.next : null
  if (runDetail && !liveSnapshot) {
    for (const ex of runDetail.node_executions || []) {
      if (ex?.node) st[ex.node] = legacyToState(ex.status) || 'done'
    }
    for (const id of runDetail.skipped_nodes || []) {
      if (id && (!st[id] || st[id] === 'running')) st[id] = 'skipped'
    }
  }
  for (const [n, rec] of Object.entries(runDetail?.node_states || {})) {
    if (!rec?.state) continue
    if (liveSnapshot && eventBeatsLiveSnapshot(evMeta[n], rec, snapshotNext)) continue
    st[n] = rec.state
  }
  return new Set(Object.keys(st).filter((n) => st[n] === 'running'))
}

export function runningNodes(graph, events = [], runDetail = null) {
  const base = eventBase(graph)
  const raw = rawRunningNames(events, runDetail)
  const res = new Set([...raw].map(base))
  Object.defineProperty(res, RUNNING_RAW, { value: raw })
  return res
}

/** 지금 일감이 흐르는 엣지(D552) — 엣지 id(`e<i>`) 집합. 캔버스가 이 엣지 위로 파란 파선을 흘린다(쉬는 캔버스에는 하나도 없다).
 *  노드가 시작할 때(node_start) 그때 인계한 엣지가 그 노드의 '들어온 길' 이 된다: 출발지가 마지막 인계 뒤에 다시 끝난 정방향 엣지, 그 노드로 오는 loop 사건
 *  (edge `from->to`) 뒤의 그 되돌림 엣지, spawn 사건 뒤의 리더 → 템플릿 엣지. 재개가 되살린 출력(node_skipped reason resume)도 끝난 것으로 센다 — 러너가
 *  그 출력을 다음 노드에 넘긴다. 출발지의 마지막 branch 사건이 닫은 조건 엣지는 빠진다 — 러너(`_forward_inputs`)도 그 입력을 넘기지 않는다.
 *  새 인계 없이 다시 시작하면(재시도 · 인스턴스 · 중첩 팀의 안쪽 노드) 앞의 길을 두되, 그 사이 닫힌 조건 엣지는 뺀다. 길은 그 노드가 running(runningNodes)
 *  인 동안만 켜진다.
 *  루프 판정은 loopEdgeIndices 그대로다(불변식 4). */
export function activeEdges(graph, events = [], running = new Set(), runDetail = null) {
  const nodes = graph?.nodes || []
  const edges = graph?.edges || []
  const out = new Set()
  if (!events.length || !running.size) return out
  for (const worker of swarmWorkers(nodes).keys()) if (running.has(worker)) out.add(fanId(worker))
  if (!edges.length) return out
  const loops = loopEdgeIndices(nodes, edges)
  const base = eventBase(graph)
  const rawRunning = runDetail ? rawRunningNames(events, runDetail) : (running?.[RUNNING_RAW] || null)
  const ends = Object.create(null)           // 노드 → 끝난 횟수
  const sent = Object.create(null)           // 엣지 번호 → 인계할 때 출발지의 끝난 횟수
  const queued = Object.create(null)         // 노드 → 다음 시작에 건넬 엣지 번호(loop · 비-인스턴스 spawn 사건)
  const queuedSpawn = Object.create(null)    // 템플릿 → 아직 시작 전인 spawn 사건 큐
  const spawnByTag = Object.create(null)     // `${tmpl}#${tag}` → 팬아웃 태그별 스폰 엣지 번호
  const lastSpawn = Object.create(null)      // 템플릿 → 마지막 스폰 엣지 번호(단일 팬아웃 폴백)
  const sharedNonSpawn = Object.create(null) // 템플릿 → 마지막으로 인계된 비-스폰 정방향 엣지
  const via = Object.create(null)            // 노드 → 지금 실행의 들어온 길
  const instVia = Object.create(null)        // 템플릿 인스턴스(`tmpl#...`) → 이 인스턴스의 들어온 길
  const instRunning = new Set()              // 현재 실행 중인 템플릿 인스턴스 id
  const closed = Object.create(null)         // 출발지 → 그 출발지의 마지막 branch 사건이 닫은 타깃
  const hold = (node, i) => { (queued[node] ||= []).push(i) }
  // 정방향 엣지가 지금 입력을 넘기는가 — 조건 엣지는 출발지의 마지막 branch 사건이 그 타깃을 닫지 않았을 때만(루프 · spawn 엣지는 사건이 정한다)
  const open = (i) => {
    const e = edges[i]
    return loops.has(i) || e.spawn || e.condition == null || !closed[e.from]?.has(e.to)
  }
  const cleanTag = (v) => String(v || '').replace(/[^A-Za-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '')
  const segOf = (nid) => String(nid || '').replaceAll('#', '_').toLowerCase()
  const sha1Hex4 = (str) => {
    const bytes = new TextEncoder().encode(String(str || ''))
    const bitLen = bytes.length * 8
    const paddedLen = (((bytes.length + 9) + 63) >> 6) << 6
    const buf = new Uint8Array(paddedLen)
    buf.set(bytes)
    buf[bytes.length] = 0x80
    const dv = new DataView(buf.buffer)
    dv.setUint32(paddedLen - 8, Math.floor(bitLen / 0x100000000), false)
    dv.setUint32(paddedLen - 4, bitLen >>> 0, false)
    let h0 = 0x67452301, h1 = 0xefcdab89, h2 = 0x98badcfe, h3 = 0x10325476, h4 = 0xc3d2e1f0
    const w = new Uint32Array(80)
    for (let off = 0; off < paddedLen; off += 64) {
      for (let i = 0; i < 16; i += 1) w[i] = dv.getUint32(off + i * 4, false)
      for (let i = 16; i < 80; i += 1) {
        const v = w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16]
        w[i] = ((v << 1) | (v >>> 31)) >>> 0
      }
      let a = h0, b = h1, c = h2, d = h3, e = h4
      for (let i = 0; i < 80; i += 1) {
        let f, k
        if (i < 20) { f = (b & c) | ((~b) & d); k = 0x5a827999 }
        else if (i < 40) { f = b ^ c ^ d; k = 0x6ed9eba1 }
        else if (i < 60) { f = (b & c) | (b & d) | (c & d); k = 0x8f1bbcdc }
        else { f = b ^ c ^ d; k = 0xca62c1d6 }
        const tmp = ((((a << 5) | (a >>> 27)) >>> 0) + f + e + k + w[i]) >>> 0
        e = d; d = c; c = ((b << 30) | (b >>> 2)) >>> 0; b = a; a = tmp
      }
      h0 = (h0 + a) >>> 0; h1 = (h1 + b) >>> 0; h2 = (h2 + c) >>> 0; h3 = (h3 + d) >>> 0; h4 = (h4 + e) >>> 0
    }
    return ((h0 >>> 16) & 0xffff).toString(16).padStart(4, '0')
  }
  const knownRawByBase = Object.create(null)
  const flatStruct = runDetail?.structure
    || events.find((ev) => ev.event === 'run_start' && ev.structure)?.structure
    || null
  const expansionComposites = flatStruct?.meta?.expansion?.composites || graph?.meta?.expansion?.composites || null
  if (expansionComposites && typeof expansionComposites === 'object') {
    for (const [cid, info] of Object.entries(expansionComposites)) {
      if (typeof info?.exit === 'string' && info.exit) knownRawByBase[cid] = info.exit
    }
  }
  if (Array.isArray(flatStruct?.graph?.edges)) {
    for (const fe of flatStruct.graph.edges) {
      if (fe?.spawn && typeof fe.from === 'string' && fe.from) {
        const sb = base(fe.from)
        if (!knownRawByBase[sb]) knownRawByBase[sb] = fe.from
      }
    }
  }
  const allNodesByBase = Object.create(null)
  const lastNodeByBase = Object.create(null)
  for (const ev of events) {
    if (ev.event === 'spawn' && typeof ev.source === 'string' && ev.source) {
      const sb = base(ev.source)
      const rawS = typeof ev.raw_source === 'string' && ev.raw_source ? ev.raw_source : ev.source
      if (!knownRawByBase[sb]) knownRawByBase[sb] = rawS
    } else if (
      (ev.event === 'node_skipped' || ev.event === 'node_state' || ev.event === 'node_start' || ev.event === 'node_end')
      && typeof ev.node === 'string' && ev.node.includes('.') && !ev.node.includes('#')
    ) {
      const sb = base(ev.node)
      ;(allNodesByBase[sb] ||= new Set()).add(ev.node)
      lastNodeByBase[sb] = ev.node
    }
  }
  const flatNodeSegs = Array.isArray(flatStruct?.graph?.nodes)
    ? flatStruct.graph.nodes.map((n) => segOf(n?.id)).filter(Boolean)
    : []
  const baseNodeSegs = nodes.map((n) => segOf(n.id))
  // 백엔드 `TeamRunner._build_spawn_tags` 를 그대로 재현해 템플릿 전체 스폰 엣지(다른 리더 · 정규화 충돌 · 노드명 충돌 ·
  // 조직 드릴다운의 `block_prefix` 포함)의 정확한 태그 매핑을 계산한다.
  const buildSpawnTags = (rawSrcMap, prefixStr = '') => {
    const segs = prefixStr
      ? [...new Set([...baseNodeSegs, ...nodes.map((n) => segOf(`${prefixStr}${n.id}`)), ...flatNodeSegs])]
      : [...new Set([...baseNodeSegs, ...flatNodeSegs])]
    const byTmpl = new Map()
    edges.forEach((e, i) => {
      if (!e.spawn || !e.to || loops.has(i)) return
      if (!byTmpl.has(e.to)) byTmpl.set(e.to, [])
      byTmpl.get(e.to).push([i, e])
    })
    const usedPrefixes = new Set()
    for (const [tid, sp] of byTmpl.entries()) {
      if (sp.length === 1) usedPrefixes.add(`${segOf(`${prefixStr}${tid}`)}_`)
    }
    const tags = Object.create(null)
    for (const [tid, sp] of byTmpl.entries()) {
      if (sp.length <= 1) continue
      const rawTid = `${prefixStr}${tid}`
      const tmplSeg = segOf(rawTid)
      const fromCounts = Object.create(null)
      for (const [, e] of sp) {
        const src = rawSrcMap[e.from] || `${prefixStr}${String(e.from || '')}`
        fromCounts[src] = (fromCounts[src] || 0) + 1
      }
      const maxTag = Math.max(6, Math.min(20, 44 - rawTid.length))
      const usedLower = new Set()
      for (let slot = 0; slot < sp.length; slot += 1) {
        const [edgeIdx, e] = sp[slot]
        const src = rawSrcMap[e.from] || `${prefixStr}${String(e.from || '')}`
        const cleanSrc = cleanTag(src)
        const cleanFld = cleanTag(e.spawn?.from_field)
        let cand
        if (cleanSrc && fromCounts[src] === 1) cand = cleanSrc
        else if (cleanSrc && cleanFld) cand = `${cleanSrc}-${cleanFld}`
        else if (cleanSrc) cand = `${cleanSrc}-s${slot}`
        else cand = `s${slot}`
        let baseTag
        if (cand.length > maxTag) {
          const digest = sha1Hex4(cand)
          const prefixLen = Math.max(1, maxTag - 5)
          baseTag = `${cand.slice(0, prefixLen)}-${digest}`
        } else {
          baseTag = cand || `s${slot}`
        }
        let tag = baseTag
        let suffix = 1
        while (
          usedLower.has(tag.toLowerCase())
          || usedPrefixes.has(`${tmplSeg}_${tag.toLowerCase()}_`)
          || segs.some((seg) => seg.startsWith(`${tmplSeg}_${tag.toLowerCase()}_`))
        ) {
          tag = `${baseTag}-${suffix}`
          suffix += 1
        }
        usedLower.add(tag.toLowerCase())
        usedPrefixes.add(`${tmplSeg}_${tag.toLowerCase()}_`)
        tags[edgeIdx] = tag
      }
    }
    return tags
  }
  const matchSpawnEdges = (s, t, ev) => {
    const cands = []
    edges.forEach((e, i) => { if (e.spawn && e.from === s && e.to === t) cands.push(i) })
    if (cands.length <= 1) return cands
    let fieldPool = cands
    if (typeof ev.from_field === 'string' && ev.from_field) {
      const byField = cands.filter((i) => edges[i].spawn?.from_field === ev.from_field)
      if (byField.length === 1) return byField
      if (byField.length > 1) fieldPool = byField
    }
    const prefixStr = typeof ev.block_prefix === 'string' ? ev.block_prefix : ''
    if (typeof ev.spawn_tag === 'string' && ev.spawn_tag) {
      const tag = ev.spawn_tag
      const tagLow = tag.toLowerCase()
      const rawMap = { ...knownRawByBase }
      const selfRaw = (typeof ev.raw_source === 'string' && ev.raw_source) || ev.source
      if (selfRaw) rawMap[s] = selfRaw
      // 평탄화 구조 없이 `node_skipped` 만 남은 분기 제외 복합 블록은 드릴다운 접두사를 복원한 뒤
      // 1) 해시 축약·완전 후보(`cand`)와 SHA-1 이 일치하는 내부 노드 ID 를 먼저 찾고,
      // 2) 그다음 경계(`tag === c` 또는 `c-` 접두)가 맞는 가장 긴 내부 노드 ID 를 잡으며,
      // 후보가 여럿이면 조합 탐색(`prunedChoices`)도 항상 열어 둔다.
      /** @type {Array<[string, string[], boolean]>} */
      const prunedChoices = []
      const rawTidForHash = `${prefixStr}${t}`
      const maxTagForHash = Math.max(6, Math.min(20, 44 - rawTidForHash.length))
      const matchesBase = (baseLow) => (
        tagLow === baseLow
        || (tagLow.startsWith(`${baseLow}-`) && /^\d+$/.test(tagLow.slice(baseLow.length + 1)))
      )
      const tmplEdges = []
      edges.forEach((e, i) => {
        if (e.spawn && !loops.has(i) && e.to === t) tmplEdges.push(e)
      })
      for (const [sb, nodeSet] of Object.entries(allNodesByBase)) {
        if (rawMap[sb]) continue
        const fullCandidates = [...nodeSet].map((nid) => (
          prefixStr && !nid.startsWith(prefixStr) ? `${prefixStr}${nid}` : nid
        ))
        const sbIndexed = []
        tmplEdges.forEach((e, slot) => {
          if (e.from === sb) sbIndexed.push([slot, e])
        })
        const scoredExact = []
        for (const nid of fullCandidates) {
          const cleanSrc = cleanTag(nid)
          if (!cleanSrc) continue
          let bestRank = 0
          for (const [slot, e] of sbIndexed) {
            const cleanFld = cleanTag(e.spawn?.from_field)
            const cand = sbIndexed.length === 1
              ? cleanSrc
              : (cleanFld ? `${cleanSrc}-${cleanFld}` : `${cleanSrc}-s${slot}`)
            const baseLow = cand.length <= maxTagForHash
              ? cand.toLowerCase()
              : `${cand.slice(0, Math.max(1, maxTagForHash - 5))}-${sha1Hex4(cand)}`.toLowerCase()
            if (tagLow === baseLow) bestRank = Math.max(bestRank, 2)
            else if (matchesBase(baseLow)) bestRank = Math.max(bestRank, 1)
          }
          if (bestRank > 0) scoredExact.push({ nid, rank: bestRank, len: cleanSrc.length })
        }
        scoredExact.sort((a, b) => b.rank - a.rank || b.len - a.len)
        const exactMatch = scoredExact.length === 1 || (
          scoredExact.length > 1 && (
            scoredExact[0].rank > scoredExact[1].rank || scoredExact[0].len > scoredExact[1].len
          )
        ) ? scoredExact[0].nid : null
        const prefixMatch = exactMatch ? null : (
          fullCandidates
            .map((nid) => ({ nid, clean: cleanTag(nid).toLowerCase() }))
            .filter(({ clean }) => clean && (tagLow === clean || tagLow.startsWith(`${clean}-`)))
            .sort((a, b) => b.clean.length - a.clean.length)[0]?.nid || null
        )
        const fallbackLast = lastNodeByBase[sb]
        const defaultPick = exactMatch || prefixMatch || (
          prefixStr && fallbackLast && !fallbackLast.startsWith(prefixStr)
            ? `${prefixStr}${fallbackLast}`
            : fallbackLast
        )
        rawMap[sb] = defaultPick
        if (fullCandidates.length > 1) {
          prunedChoices.push([sb, fullCandidates, !!exactMatch])
        }
      }
      const hasUncertainPruned = prunedChoices.some(([, , isExact]) => !isExact)
      if (!hasUncertainPruned) {
        const candidatesToTry = prefixStr
          ? [[rawMap, prefixStr], [Object.create(null), prefixStr], [rawMap, '']]
          : [[rawMap, ''], [Object.create(null), '']]
        for (const [mapCand, pfx] of candidatesToTry) {
          const computed = buildSpawnTags(mapCand, pfx)
          const hit = fieldPool.filter((i) => computed[i] === tag)
          if (hit.length === 1) return hit
        }
      }
      // 깊은 드릴다운(`outer.inner.`) 등으로 출구 이름이 잘리거나 불확실한 분기 제외 복합 블록이 있으면
      // 내부 후보 조합을 대입해 SHA-1 태그가 유일하게 일치하는 엣지를 찾는다.
      if (prunedChoices.length) {
        let maps = [{ ...rawMap }]
        for (const [sb, fullCandidates] of prunedChoices) {
          const nextMaps = []
          for (const m of maps) {
            for (const candNid of fullCandidates) {
              nextMaps.push({ ...m, [sb]: candNid })
              if (nextMaps.length >= 64) break
            }
            if (nextMaps.length >= 64) break
          }
          maps = nextMaps
        }
        const uniqueHits = new Set()
        for (const mapCand of maps) {
          const computed = buildSpawnTags(mapCand, prefixStr)
          const hit = fieldPool.filter((i) => computed[i] === tag)
          if (hit.length === 1) uniqueHits.add(hit[0])
        }
        if (uniqueHits.size === 1) return [[...uniqueHits][0]]
      }
    }
    // 중첩 팀 평탄화·드릴다운이 엣지 인덱스를 밀 수 있으므로 `block_prefix` 가 없을 때만 `spawn_edge` 폴백을 쓴다.
    if (!prefixStr && Number.isInteger(ev.spawn_edge) && fieldPool.includes(ev.spawn_edge)) return [ev.spawn_edge]
    return fieldPool
  }
  const pickSpawnForInstance = (b, tag) => {
    const q = queuedSpawn[b] || []
    if (tag) {
      const k = `${b}#${tag}`
      if (spawnByTag[k]?.length) {
        const idx = q.findIndex((item) => item.tag === tag)
        if (idx >= 0) q.splice(idx, 1)
        return spawnByTag[k]
      }
      const matchIdx = q.findIndex((item) =>
        item.tag === tag || (item.source && cleanTag(item.source) === tag)
      )
      if (matchIdx >= 0) {
        const [item] = q.splice(matchIdx, 1)
        spawnByTag[k] = item.edges
        return item.edges
      }
      const byTag = []
      for (const item of q) {
        const m = matchSpawnEdges(item.source, b, {
          source: item.rawSource || item.source,
          raw_source: item.rawSource,
          block_prefix: item.blockPrefix,
          spawn_tag: tag,
        })
        if (m.length === 1 && item.edges.includes(m[0])) byTag.push(item)
      }
      if (byTag.length === 1) {
        const idx = q.indexOf(byTag[0])
        if (idx >= 0) q.splice(idx, 1)
        spawnByTag[k] = byTag[0].edges
        return byTag[0].edges
      }
      if (q.length) {
        const item = q.shift()
        spawnByTag[k] = item.edges
        return item.edges
      }
    } else if (q.length) {
      const item = q.shift()
      return item.edges
    }
    return lastSpawn[b] || []
  }
  for (const ev of events) {
    if ((ev.event === 'node_end' || (ev.event === 'node_skipped' && ev.reason === 'resume')) && ev.node) {
      const b = base(ev.node)
      ends[b] = (ends[b] || 0) + 1
      instRunning.delete(ev.node)
    } else if (ev.event === 'node_skipped' && ev.node) {
      instRunning.delete(ev.node)
    } else if (ev.event === 'node_state' && ev.node && ev.state) {
      if (ev.state === 'running') {
        if (instVia[ev.node]) instRunning.add(ev.node)
      } else {
        instRunning.delete(ev.node)
      }
    } else if (ev.event === 'permission_required' && ev.node) {
      instRunning.delete(ev.node)
    } else if (ev.event === 'permission_resolved' && ev.node) {
      if (instVia[ev.node]) instRunning.add(ev.node)
    } else if (ev.event === 'branch' && ev.node) {
      // 사건은 타깃 이름만 싣는다(러너의 `_emit_branch`) — 같은 두 노드 사이의 조건 엣지 둘 가운데 하나만 열리면 어느 쪽인지 알 수 없어, 하나라도 열린
      // 타깃은 닫지 않는다(그때는 둘 다 흐른다 — 일감이 그 노드로 간 것은 맞다)
      const taken = new Set((ev.taken || []).map(base))
      closed[base(ev.node)] = new Set((ev.pruned || []).map(base).filter((t) => !taken.has(t)))
    } else if (ev.event === 'node_start' && ev.node) {
      const b = base(ev.node)
      const fwdFresh = []
      edges.forEach((e, i) => {
        if (loops.has(i) || e.spawn || e.to !== b) return
        const n = ends[e.from] || 0
        if (n <= (sent[i] || 0)) return
        sent[i] = n
        if (open(i)) fwdFresh.push(i)
      })
      const isTemplateInst = typeof ev.node === 'string' && ev.node.includes('#') && ev.node.split('#')[0] === b
      if (isTemplateInst) {
        if (fwdFresh.length) sharedNonSpawn[b] = fwdFresh
        const parts = ev.node.split('#')
        const tag = parts.length >= 3 ? parts[1] : null
        const spawnEdges = pickSpawnForInstance(b, tag)
        const loopQueued = (queued[b] || []).filter((i) => !edges[i]?.spawn)
        delete queued[b]
        const nonSpawn = (sharedNonSpawn[b] || []).filter(open)
        const combined = [...new Set([...spawnEdges, ...loopQueued, ...nonSpawn])]
        const resolved = combined.length ? combined : (via[b] || []).filter(open)
        instVia[ev.node] = resolved
        instRunning.add(ev.node)
        via[b] = resolved
      } else {
        const fresh = [...(queued[b] || []), ...fwdFresh]
        delete queued[b]
        // 새 인계 없이 다시 시작하면 앞의 길을 두되, 그 사이 다음 회차의 branch 사건이 닫은 엣지는 뺀다 — 그 입력은 이번에 넘어가지 않는다
        via[b] = fresh.length ? fresh : (via[b] || []).filter(open)
      }
    } else if (ev.event === 'loop' && typeof ev.edge === 'string' && ev.edge.includes('->')) {
      // 러너는 중첩 팀을 펼쳐 돌린다 — 블록으로 드나드는 루프의 끝은 `블록.안쪽` 이라 블록으로 접는다(backend/composite.py 의 펼침)
      const cut = ev.edge.indexOf('->')
      const from = base(ev.edge.slice(0, cut)), to = base(ev.edge.slice(cut + 2))
      edges.forEach((e, i) => { if (loops.has(i) && e.from === from && e.to === to) hold(to, i) })
    } else if (ev.event === 'spawn' && ev.source && ev.template) {
      if (Number(ev.instances) === 0) continue
      const s = base(ev.source), t = base(ev.template)
      const matched = matchSpawnEdges(s, t, ev)
      if (matched.length) {
        lastSpawn[t] = matched
        const tag = typeof ev.spawn_tag === 'string' && ev.spawn_tag ? ev.spawn_tag : null
        if (tag) spawnByTag[`${t}#${tag}`] = matched
        ;(queuedSpawn[t] ||= []).push({
          edges: matched,
          tag,
          source: s,
          rawSource: ev.raw_source || ev.source,
          blockPrefix: ev.block_prefix || '',
        })
        for (const i of matched) hold(t, i)
      }
    }
  }
  const instActiveByBase = Object.create(null)
  const instCandidates = rawRunning ? new Set([...instRunning, ...rawRunning]) : instRunning
  for (const inst of instCandidates) {
    if (typeof inst !== 'string' || !inst.includes('#')) continue
    const b = base(inst)
    if (inst.split('#')[0] !== b || !running.has(b)) continue
    if (rawRunning && !rawRunning.has(inst)) continue
    let edgesForInst = instVia[inst]
    if (!edgesForInst) {
      const parts = inst.split('#')
      const tag = parts.length >= 3 ? parts[1] : null
      const spawnEdges = pickSpawnForInstance(b, tag)
      const nonSpawn = (sharedNonSpawn[b] || []).filter(open)
      const combined = [...new Set([...spawnEdges, ...nonSpawn])]
      if (combined.length) edgesForInst = combined
    }
    if (!edgesForInst) continue
    instActiveByBase[b] = true
    for (const i of edgesForInst) out.add(`e${i}`)
  }
  for (const node of Object.keys(via)) {
    if (running.has(node) && !instActiveByBase[node]) {
      for (const i of via[node]) out.add(`e${i}`)
    }
  }
  return out
}

/** 병렬 그룹으로 들어가는 엣지(D552) — 표지(`||`)를 받을 엣지 번호 집합. 러너는 준비된 단독 노드를 적힌 순서로 하나씩 돌리고, 함께 도는 것은 병렬 그룹
 *  (`parallel_groups`)의 멤버뿐이다(backend/executor/team_runner.py `_schedule` · `_run_group`). 그래서 표지는 갈라짐이 아니라 그룹이 정한다: 한 번에 둘
 *  이상 돌 수 있는 그룹마다, 그룹 밖에서 멤버로 들어오는 정방향(spawn 아님) 엣지 가운데 맨 위(pos 의 y 가 가장 작은) 멤버로 가는 엣지 하나에 선다.
 *  한 번에 도는 수는 러너의 슬롯(`_slot` · `_sem_for`)대로 센다: 사람 · 함수 노드는 슬롯을 잡지 않는다. 공유 작업 폴더가 늘 있는 팀
 *  (`workspace: required`)에서 폴더를 나눠 쓰는 노드는 슬롯 하나(self.sem=1)를, 자기 worktree 를 가진 노드(`workspace.mode: worktree`)는 따로
 *  `max_parallel` 슬롯(_wt_sem)을 나눈다. 폴더가 없으면 모두 `max_parallel` 슬롯을 나눈다(없으면 4). */
export function parallelEdges(nodes, edges, loops, groups, pos, policy = null) {
  const out = new Set()
  const byId = new Map(nodes.map((n) => [n.id, n]))
  const known = new Set(byId.keys())
  const slots = Number(policy?.max_parallel) || 4
  const folder = policy?.workspace === 'required'
  for (const g of groups || []) {
    const members = new Set((g?.nodes || []).filter((id) => known.has(id)))
    let free = 0, own = 0, rest = 0
    for (const id of members) {
      const n = byId.get(id)
      if (n.kind === 'human' || isFunctionNode(n)) free += 1
      else if (folder && n.workspace?.mode === 'worktree') own += 1
      else rest += 1
    }
    if (free + Math.min(own, slots) + Math.min(rest, folder ? 1 : slots) < 2) continue
    const into = []
    edges.forEach((e, i) => {
      if (!loops.has(i) && !e.spawn && members.has(e.to) && !members.has(e.from) && known.has(e.from)) into.push(i)
    })
    const top = (i) => pos[edges[i].to]?.y ?? 0
    into.sort((a, b) => top(a) - top(b) || a - b)
    if (into.length) out.add(into[0])
  }
  return out
}

// 루프 알약의 글(D552) — 엣지에 적은 라벨, 없으면 조건이 있는 되돌림(판정이 통과할 때까지 다시)은 `retry`. 횟수만 정한 되돌림은 알약이 없다(세부는 인스펙터)
export const loopLabel = (e) => (e?.label ? String(e.label) : e?.condition ? 'retry' : null)

// 레이아웃(구조만으로 정해지는 것)과 라이브 겹(실행 상태)을 나눈다(D118 감사 F-6). 레이어링·자동 배치·루프 레일 계산은
// 구조가 바뀔 때만 하면 되는데, 옛 판은 run 이벤트가 올 때마다 전부 다시 했다. ExecutionView 는 buildLayout 을 구조에,
// applyLive 를 이벤트에 걸어 쓴다. buildFlow 는 둘을 이은 옛 이름 그대로다.
export function buildFlow(structure, live = {}) {
  return applyLive(buildLayout(structure), live)
}

// 건너뛴(skipped) 블록에 닿는 엣지의 흐린 화살표 — markerEnd 는 별도 SVG marker 라 엣지 opacity 가 안 먹는다. 선과 같은 토큰의 30%
const skippedMarker = (stroke) => `color-mix(in srgb, ${stroke} 30%, transparent)`

/** 라이브 겹 — 노드 data.live 와 건너뛴 가지의 흐린 엣지만 바꾼다. 상태가 없는 노드·엣지는 같은 객체 그대로다. */
export function applyLive(flow, live) {
  if (!live || !Object.keys(live).length) return flow
  const rfNodes = flow.rfNodes.map((n) => (live[n.id] ? { ...n, data: { ...n.data, live: live[n.id] } } : n))
  const rfEdges = flow.rfEdges.map((e) => {
    const skipped = live[e.source]?.status === 'skipped' || live[e.target]?.status === 'skipped'
    if (!skipped) return e
    // spawn 은 꺾쇠가 없다(부채 표지는 선과 같은 style 이라 opacity 를 따른다)
    return { ...e, style: { ...e.style, opacity: 0.3 },
      ...(e.markerEnd ? { markerEnd: { ...e.markerEnd, color: skippedMarker(EDGE_COLOR[e.data?.kind] || EDGE_COLOR.relay) } } : {}) }
  })
  return { ...flow, rfNodes, rfEdges }
}

const NO_LIVE = Object.freeze({})

/** 구조만으로 정해지는 캔버스 — 노드 배치·엣지 종류·경로. 라이브 상태는 applyLive 가 얹는다.
 *  routes · routeEdges · posSig 는 ExecutionView 가 드래그 중 경로를 다시 계산할 때 쓴다(같은 좌표면 routes 를 그대로).
 *  fitLegacy — 옛 좌표(겹치거나 붙은 저장 좌표)를 자동 배치로 그린다(shownPositions). 편집 캔버스는 끈다(열 때 adoptLayout 이 한 번 정했다). */
export function buildLayout(structure, { fitLegacy = true } = {}) {
  const live = NO_LIVE
  const g = structure.graph
  const nodes = g.nodes
  const edges = g.edges || []
  const groups = g.parallel_groups || []
  // 스웜의 일꾼은 코디네이터 오른쪽에 부채로 선다 — 그 선들은 배치와 그림에만 끼고, 루프 · 진입 · 병렬의 판정은 문서의 엣지만 본다
  const workers = swarmWorkers(nodes)
  const drawn = workers.size ? [...edges, ...[...workers].map(([to, from]) => ({ from, to, spawn: {} }))] : edges
  const { layer } = computeLayers(nodes, drawn)
  const loops = loopEdgeIndices(nodes, edges)

  const { pos: shown } = shownPositions(nodes, drawn, { fitLegacy })
  const groupOf = Object.create(null)
  groups.forEach((gr) => gr.nodes.forEach((n) => (groupOf[n] = gr.id)))

  // 진입 블록(= 질문이 처음 들어가는 자리) — 들어오는 **정방향** 연결이 없는 노드.
  // 루프 back 엣지는 제외해야 한다: A→B, B→A(루프) 에서 진짜 진입은 A 다(실행기 스케줄과 동일 규약).
  const hasIncoming = new Set()
  edges.forEach((e, i) => { if (!loops.has(i)) hasIncoming.add(e.to) })
  // 출력 블록 — final_output(대표) + final_outputs(D33 분기 종착 후보) 전부
  const finals = new Set([g.final_output, ...(g.final_outputs || [])].filter(Boolean))
  // orchestrator 노드(D194) — 카드 제목 줄 오른쪽 끝의 `Orchestrator` 표지. 판정은 orchestratorRoles 한 곳(백엔드 사본과 parity)
  const roles = orchestratorRoles(nodes, edges)

  const rfNodes = nodes.map((n) => {
    const st = live[n.id] || {}
    return {
      id: n.id,
      // 스크린리더 이름 — 노드는 Tab 으로 닿는다(ReactFlow role=group). 역할 제목 · 에이전트(없으면 id)
      ariaLabel: [n.role?.title || n.id, n.agent_ref || (n.kind === 'org' ? n.org_ref : isMethodKind(n.kind) ? n.method_id : null)]
        .filter(Boolean).join(' · '),
      // 저장된 배치(position)가 있으면 우선, 없으면 자동 레이어 배치 — 옛 좌표면 전체를 자동 배치로(shownPositions)
      position: shown[n.id],
      data: {
        spec: n, group: groupOf[n.id], live: st,
        isFinal: finals.has(n.id), isEntry: !hasIncoming.has(n.id) && !workers.has(n.id),
        // 빈 슬롯 — 카드 부제가 `Choose an agent` 다(BlockTile)
        unassigned: isUnassigned(n),
        orchestrator: roles.get(n.id) || null,
      },
      // 라우터·오케스트레이터 노드 타입은 M0(2026-09-03) 에서 걷어냈다 — 옛 구조의 그 플래그는
      // 보통 에이전트 노드로 그려진다(실행기 쪽 의미는 백엔드가 정한다).
      type: n.kind === 'org' ? 'orgNode'
        : isMethodKind(n.kind) ? 'methodNode'
          : 'agentNode',
    }
  })

  // 경로 — 루프의 둘레 길을 먼저 놓고, 라우터가 그 밖의 엣지에 노드 사각형을 피하는 직각 꺾은선을 낸 뒤(손잡이는 엣지마다, D570), 그 위에서 그릴 모양(곡선 ·
  // 둘레 길 · 라우터 길)과 배지 자리를 고른다(edgeLayout). 루프 여부는 위의 loops(= loopEdgeIndices)를 넘길 뿐 좌표로 다시 판정하지 않는다(불변식 4).
  // 끝점이 없는 엣지는 건너뛴다. toEntry — 타깃이 진입 노드인가(위의 hasIncoming 판정 그대로). 그리는 쪽은 진입으로 돌아가는 루프를 위로 돌린다 — 진입을
  // 다시 판정하지 않는다(불변식 4). badges — 그 엣지에 설 배지(루프 알약의 글 · 승인 · 병렬). 자리는 edgePaths 가 서로 · 카드 · 남의 선을 피해 고른다
  const parallel = parallelEdges(nodes, edges, loops, groups, shown, structure.policy)
  // Chat 에서 만든 판정의 세 갈래만 이름을 단다. 일반 조건식은 인스펙터에만 남긴다.
  const decisions = new Set(nodes.filter(n => n.decision).map(n => n.id))
  const answerOf = (edge) => {
    if (!decisions.has(edge.from) || edge.spawn) return null
    const answer = /^output\.route\s*==\s*(['"])(yes|no|unsure)\1$/.exec(edge.condition)?.[2]
    return answer ? answer[0].toUpperCase() + answer.slice(1) : null
  }
  const idOf = (e, i) => (i < edges.length ? `e${i}` : fanId(e.to))
  const routeEdges = drawn.map((e, i) => {
    const isLoop = loops.has(i)
    const approval = !!(e.approval && !isLoop && !e.spawn)
    const label = isLoop ? loopLabel(e) : answerOf(e)
    return {
      id: idOf(e, i), source: e.from, target: e.to, loop: isLoop, toEntry: !hasIncoming.has(e.to),
      ...(label || approval || parallel.has(i) ? { badges: { label, approval, parallel: parallel.has(i) } } : {}),
    }
  })
  const { routes, paths } = edgeLayout(rfNodes, routeEdges)
  const pathPad = pathPadding(rfNodes, paths)

  // 루프와 판정의 답만 선에 이름을 단다(D552, D921). 반복 횟수·분기 조건은 오른쪽 인스펙터가 보인다. 선은 점선 · 끝 표지 ·
  // 병렬 표지(`||`) · 승인 알약으로 종류를 말한다(범례 Key 참조). 층을 건너뛰는 엣지는 곡선이 사이 카드를 지나므로 라우터의 길로 돈다.
  const rfEdges = drawn.map((e, i) => {
    const id = idOf(e, i)
    const isLoop = loops.has(i)
    const isSpawn = !!e.spawn
    // 분기 엣지(라우터): 정방향 + 라벨/조건 보유 — 조건이 참인 가지만 실행된다
    const isBranch = !isLoop && !isSpawn && !!(e.label || e.condition)
    // 종류는 넷(우선순위 loop > spawn > branch > relay). 그리는 쪽(canvas/edges.jsx)·applyLive·MiniPreview·범례가 읽는다
    const kind = isLoop ? 'loop' : isSpawn ? 'spawn' : isBranch ? 'branch' : 'relay'
    const route = routes[id]
    const stroke = EDGE_COLOR[kind]
    // 분기에서 건너뛴(skipped) 블록에 닿는 엣지는 흐리게 — 실행 안 된 가지임을 표시
    const skipped = live[e.from]?.status === 'skipped' || live[e.to]?.status === 'skipped'
    return {
      id,
      source: e.from,
      target: e.to,
      ...(i < edges.length ? {} : { selectable: false, focusable: false, deletable: false }),
      // 접근 이름은 앱이 정한다 — 라이브러리 기본값과 같은 말이지만 계약이 라이브러리 판에 기대지 않게(스펙이 이 이름으로 엣지를 고른다).
      // id(e<i>)는 지우면 밀리는 자리 번호라 이름으로 고른다.
      ariaLabel: [`Edge from ${e.from} to ${e.to}`, !isLoop && routeEdges[i].badges?.label].filter(Boolean).join(' · '),
      type: 'flow',
      interactionWidth: 24, // 화살표 클릭 히트박스 확대 — 선이 얇아 종류 설정 진입이 어려웠음
      // zIndex 는 주지 않는다(0) — 엣지 층이 노드 아래라 노드 위 클릭은 늘 노드가 받는다
      data: {
        kind,
        span: (layer[e.to] ?? 0) - (layer[e.from] ?? 0),
        points: route ? route.points : null,
        labelAt: route ? route.label : null,
        radii: route?.radii || null,
        routed: route ? route.ok : false,
        // 사람 승인 게이트(D109) — 선 가운데의 알약(canvas/edges.jsx). spawn·루프 엣지에는 게이트가 서지 않는다(validator WARNING)
        approval: !!(e.approval && !isLoop && !isSpawn),
        parallel: parallel.has(i),
        label: routeEdges[i].badges?.label || null,
        // 그릴 모양(edgePaths) — ExecutionView 가 드래그 뒤에 새 배치로 다시 얹는다
        geom: paths[id] || null,
      },
      style: {
        stroke,
        strokeWidth: isBranch ? BRANCH_WIDTH : EDGE_WIDTH,
        strokeLinecap: 'round',
        strokeDasharray: EDGE_DASH[kind],
        ...(skipped ? { opacity: 0.3 } : {}),
      },
      // markerEnd 는 별도 SVG marker 라 엣지 opacity 가 안 먹음 — 토큰을 섞어 따로 흐린다(색은 전부 토큰). spawn 은 꺾쇠 대신 부채 표지다
      ...(isSpawn ? {} : { markerEnd: arrowMarker(!skipped ? stroke : skippedMarker(stroke)) }),
    }
  })

  return { rfNodes, rfEdges, pathPad, routes, paths, routeEdges, posSig: positionSig(rfNodes) }
}

/** 카드 기하가 라우터로 들어가는 유일한 문 — 노드 크기가 바뀌면 여기만 고친다. 카드 바깥에 붙는 것이 없어(글 · 칩 · 상태 알약이 전부 카드 안)
 *  상자는 노드마다 늘 NODE_W × NODE_H 다. 옛 캡션 띠(footW · foot)는 없다 — 라우터는 몸통 상자 하나만 피한다. */
export const nodeRect = (n) => ({ id: n.id, x: n.position.x, y: n.position.y, w: NODE_W, h: NODE_H })

/** 좌표 서명 — 경로를 다시 계산할지의 열쇠. ExecutionView 의 드래그 재계산과 buildLayout 이 같은 식을 쓴다.
 *  카드 크기가 늘 같아 좌표만 본다 — 실행 출력이 생겨도 경로를 다시 짓지 않는다(ui-overhaul §8.1). */
export const positionSig = (nodes) => nodes.map((n) => `${n.id}:${Math.round(n.position.x)},${Math.round(n.position.y)}`).join('|')

/** 캔버스의 엣지 길(D570) — 세 걸음이다. (1) 루프의 둘레 길을 먼저 놓는다(edgePaths.loopLanes) — 둘레 길로 그릴 루프는 라우터에 가지 않아 카드 좌우 변의
 *  손잡이를 쓰지 않는다. (2) 나머지 엣지를 라우터가 찾는다 — 손잡이를 변마다 나누고 레인도 엣지마다 내며(perEdge), 둘레 길과 나란히 붙어 달리지 않는다(reserved).
 *  (3) 나눈 손잡이에서 곡선이 남의 카드를 안 지나는 정방향을 곡선 후보로 두고(curveFits), 그려질 직각 길 · 둘레 길을 건너는 후보는 직각 길로 남긴다(keepCurves).
 *  곡선 후보의 라우터 길도 레인 나누기에 든다 — 그 길이 곡선이 지나갈 자리를 대신 차지해 다른 길이 곡선 곁에 붙지 않는다.
 *  예외를 잡지 않는다 — 잡는 쪽은 edgeLayout 이고, tests/governance/test_edge_routing.py 는 이것을 바로 불러 라우터 예외를 드러낸다.
 *  돌려주는 값은 { lanes, routes, curves(곡선으로 그릴 엣지 id) } */
export function routeCanvas(rects, routeEdges) {
  const lanes = loopLanes(rects, routeEdges)
  const rest = routeEdges.filter((e) => !lanes[e.id])
  const routes = routeAll(rects, rest, { radius: EDGE_RADIUS, perEdge: true, reserved: Object.values(lanes) })
  const ends = new Map(Object.entries(routes).map(([id, r]) => [id, [r.points[0][1], r.points[r.points.length - 1][1]]]))
  return { lanes, routes, curves: keepCurves(rects, rest, routes, curveFits(rects, rest, ends), {}, Object.values(lanes).map((g) => g.points)) }
}

/** 노드 배치에서 엣지의 길(routes)과 그릴 모양(paths) — 예외는 여기서 삼킨다. 라우터가 던지면 길 없이(곡선 · 둘레 길만, 나머지는 xyflow 의 손잡이 좌표로
 *  그린다), 모양을 고르다 던지면 모양 없이 그린다. buildLayout 과 ExecutionView(끈 뒤의 새 배치)가 같은 이것을 부른다. */
export function edgeLayout(rfNodes, routeEdges) {
  const rects = rfNodes.map(nodeRect)
  let lanes = null
  let curves = null
  let routes = Object.create(null)
  try {
    ({ lanes, routes, curves } = routeCanvas(rects, routeEdges))
  } catch { /* 라우터 예외 — 아래가 곡선과 둘레 길로 그린다 */ }
  try {
    return { routes, paths: edgePaths(rects, routeEdges, routes, lanes, curves) }
  } catch {
    return { routes, paths: Object.create(null) }
  }
}

// 그린 모양이 노드 밴드(카드 상자) 밖으로 나간 양(px) — fitView 패딩 보정용(둘레 길 · 라우터 레일이 밴드 위 · 아래로 나간다)
function pathPadding(rfNodes, paths) {
  const b = pathsBounds(paths)
  if (!b || !rfNodes.length) return { top: 0, right: 0, bottom: 0, left: 0 }
  let left = Infinity, top = Infinity, right = -Infinity, bottom = -Infinity
  for (const n of rfNodes) {
    const r = nodeRect(n)
    left = Math.min(left, r.x)
    right = Math.max(right, r.x + r.w)
    top = Math.min(top, r.y)
    bottom = Math.max(bottom, r.y + r.h)
  }
  const over = (d) => (d > 0 ? Math.ceil(d + 8) : 0)
  return { top: over(top - b.minY), right: over(b.maxX - right), bottom: over(b.maxY - bottom), left: over(left - b.minX) }
}
