// 캔버스 엣지 — 하나로 모두 그린다(relay · branch · spawn · loop 는 data.kind). 모양은 lib/edgePaths.js 가 노드 상자에서 고른 data.geom 이다(D552):
// 정방향은 카드 변에서 변으로 가는 베지어(사이 카드를 지나면 라우터의 직각 길), 루프는 카드 위 · 아래 변 가운데에서 노드 무리 밖을 도는 점선 길이다.
// 모양이 실어 온 손잡이 좌표가 xyflow 가 준 좌표와 어긋나면(첫 프레임 · 낡은 배치) xyflow 좌표의 베지어로 그린다(data-routed="0" · data-shape="fallback").
// 선 위의 것: 사람 승인 표지(edge-approval) · 병렬 표지 `||`(edge-parallel) · 루프 이름 표지(edge-loop-label). 셋 다 둥근 네모다(승인 · 루프는 `rx` 4 - 알약이
// 아니다, D710). 자리는 모양이 실어 온 data.geom.badges 다 —
// edgePaths 가 서로 · 카드 · 남의 선을 피해 고른다(D570). 모양을 버린 첫 프레임에는 곡선 가운데다. 지금 일감이 흐르는 엣지(data.active)는
// 회색 선 위로 파란 파선이 흐른다(edge-active — 쉴 때는 아무것도 움직이지 않는다).
import { BaseEdge, Position, getBezierPath } from '@xyflow/react'
import { BADGE, geometryPath, loopPillWidth } from '../../lib/edgePaths.js'
import { ACTIVE_DASH, ACTIVE_WIDTH, EDGE_ACTIVE_COLOR, EDGE_RADIUS, FAN } from '../../lib/graph.js'
import { IconUser } from '../icons.jsx'

// 모양이 실어 온 손잡이 좌표와 xyflow 의 좌표가 이만큼 안이면 같은 배치다(손잡이가 hover 로 2px 커져도 1px 움직인다)
const SNAP = 3
// 배지 크기 — 자리를 고르는 edgePaths 와 같은 표(BADGE). 승인 표지는 사람 아이콘 하나, 병렬 표지는 상자 안의 두 세로 획, 루프 표지는 고정폭 글자(11px)의 폭
const [PILL_W, PILL_H] = BADGE.approval
const [PAR_W, PAR_H] = BADGE.parallel
const LOOP_H = BADGE.loopH
// 승인 · 루프 표지의 모서리 - 높이의 반이면 알약이다(D710). 4px 는 Nabla 의 작은 칸 눈금(--radius-sm)이고 OrgChart · 범례의 승인 견본(`rounded-sm`)과 같다
const BADGE_RX = 4

const fits = (g, sx, sy, tx, ty) => !!g?.handles
  && [sx, sy, tx, ty].every((v, i) => Math.abs(v - g.handles[i]) <= SNAP)

// spawn 의 부채 표지 — 끝점(받는 카드의 왼쪽 변) 앞 FAN.length 에서 위 · 아래로 벌어지는 두 갈래. 가운데 갈래는 선 자체다. 정방향은 늘 가로로 들어온다
const fanPath = ([tx, ty]) => `M ${tx - FAN.length} ${ty} L ${tx} ${ty - FAN.half} M ${tx - FAN.length} ${ty} L ${tx} ${ty + FAN.half}`

// 사람 승인 표지 — 엣지 무리 안에 있어 누르면 그 엣지가 골라진다
function ApprovalPill({ at: [x, y] }) {
  return (
    <g transform={`translate(${x} ${y})`} data-testid="edge-approval" className="edge-approval">
      <title>Pauses for your approval</title>
      <rect x={-PILL_W / 2} y={-PILL_H / 2} width={PILL_W} height={PILL_H} rx={BADGE_RX}
        style={{ fill: 'var(--color-panel)', stroke: 'var(--color-warn)', strokeWidth: 1 }} />
      <svg x={-6} y={-6} width={12} height={12} overflow="visible" style={{ color: 'var(--color-warn)' }}>
        <IconUser size={12} strokeWidth={2} />
      </svg>
    </g>
  )
}

// 병렬 표지 — 한 노드의 일이 갈래로 나뉘어 함께 돈다(graph.js parallelEdges)
function ParallelBadge({ at: [x, y] }) {
  return (
    <g transform={`translate(${x} ${y})`} data-testid="edge-parallel" className="edge-badge">
      <title>Runs in parallel</title>
      <rect x={-PAR_W / 2} y={-PAR_H / 2} width={PAR_W} height={PAR_H} rx={3}
        style={{ fill: 'var(--color-panel)', stroke: 'var(--color-line2)', strokeWidth: 1 }} />
      <path d="M -1.75 -4 V 4 M 1.75 -4 V 4" style={{ stroke: 'var(--color-blue)', strokeWidth: 1.25, strokeLinecap: 'round' }} />
    </g>
  )
}

// 루프 이름 표지 — 둘레 길의 가로 구간 가운데
function LoopLabel({ at: [x, y], text }) {
  const w = loopPillWidth(text)
  return (
    <g transform={`translate(${x} ${y})`} data-testid="edge-loop-label" className="edge-badge">
      <rect x={-w / 2} y={-LOOP_H / 2} width={w} height={LOOP_H} rx={BADGE_RX}
        style={{ fill: 'var(--color-panel2)', stroke: 'var(--color-line2)', strokeWidth: 1 }} />
      <text x={0} y={0} textAnchor="middle" dominantBaseline="central" className="edge-loop-text">{text}</text>
    </g>
  )
}

function FlowEdge({ sourceX, sourceY, targetX, targetY, data, style, markerEnd, interactionWidth }) {
  const kind = data?.kind || 'relay'
  const g = fits(data?.geom, sourceX, sourceY, targetX, targetY) ? data.geom : null
  let path, mid, end
  if (g) {
    path = geometryPath(g, EDGE_RADIUS)
    mid = g.mid
    end = g.end
  } else {
    const [d, lx, ly] = getBezierPath({ sourceX, sourceY, sourcePosition: Position.Right, targetX, targetY, targetPosition: Position.Left })
    path = d
    mid = [lx, ly]
    end = [targetX, targetY]
  }
  const spot = g?.badges || {}
  return (
    <>
      <BaseEdge path={path} interactionWidth={interactionWidth} style={style} markerEnd={markerEnd}
        data-kind={kind} data-routed={g ? '1' : '0'} data-shape={g ? g.shape : 'fallback'} />
      {data?.active && (
        <path d={path} className="edge-active" data-testid="edge-active" fill="none"
          style={{ stroke: EDGE_ACTIVE_COLOR, strokeWidth: ACTIVE_WIDTH, strokeDasharray: ACTIVE_DASH, strokeLinecap: 'round' }} />
      )}
      {kind === 'spawn' && (
        <path className="edge-fan" d={fanPath(end)} fill="none" data-testid="edge-fan"
          style={{ stroke: style?.stroke, strokeWidth: style?.strokeWidth, strokeLinecap: 'round', opacity: style?.opacity }} />
      )}
      {data?.label && <LoopLabel at={spot.label || mid} text={data.label} />}
      {data?.approval && <ApprovalPill at={spot.approval || mid} />}
      {data?.parallel && <ParallelBadge at={spot.parallel || mid} />}
    </>
  )
}

export const edgeTypes = { flow: FlowEdge }
