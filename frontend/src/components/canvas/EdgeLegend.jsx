// 캔버스 범례(ui-overhaul §8.3 → D552) — 캔버스 왼쪽 아래 Controls 의 `Key` 단추가 여는 작은 팝오버. 선 다섯의 견본에 한 낱말씩, 병렬 표지 ·
// 사람 승인 표지(22×16 · 4px 모서리 - 알약이 아니다, D710). 노드 상태(점 · 테두리)는 싣지 않는다 — 상태는 카드가 말한다. 견본은 캔버스 엣지와 같은 상수(graph.js)로 그린다 —
// 범례에 값을 다시 적지 않는다.
import { ACTIVE_DASH, ACTIVE_WIDTH, ARROW_CHEVRON, BRANCH_WIDTH, EDGE_ACTIVE_COLOR, EDGE_COLOR, EDGE_DASH, EDGE_WIDTH, FAN } from '../../lib/graph.js'
import { IconUser } from '../icons.jsx'

const W = 28
const Y = 5

// 선 견본 — SVG 속성(stroke)은 CSS 변수를 못 읽어 style 로 준다. 끝은 꺾쇠, spawn 은 부채 표지. active 는 일감이 흐르는 엣지의 파란 파선이다
function Line({ kind }) {
  const active = kind === 'active'
  const color = active ? EDGE_ACTIVE_COLOR : EDGE_COLOR[kind]
  const width = active ? ACTIVE_WIDTH : kind === 'branch' ? BRANCH_WIDTH : EDGE_WIDTH
  const { length: al, half: ah } = ARROW_CHEVRON
  const end = W - 2
  return (
    <svg width={W} height={Y * 2} className="shrink-0" aria-hidden="true">
      <line x1="2" y1={Y} x2={end} y2={Y} style={{ stroke: color }} strokeWidth={width} strokeLinecap="round"
        strokeDasharray={active ? ACTIVE_DASH : EDGE_DASH[kind]} />
      {kind === 'spawn' ? (
        <path data-legend-fan="" d={`M ${end - FAN.length} ${Y} L ${end} ${Y - FAN.half} M ${end - FAN.length} ${Y} L ${end} ${Y + FAN.half}`}
          fill="none" style={{ stroke: color }} strokeWidth={EDGE_WIDTH} strokeLinecap="round" />
      ) : (
        <path data-legend-arrow="" d={`M ${end - al} ${Y - ah} L ${end} ${Y} L ${end - al} ${Y + ah}`} fill="none"
          style={{ stroke: active ? EDGE_COLOR.relay : color }} strokeWidth={EDGE_WIDTH} strokeLinecap="round" strokeLinejoin="round" />
      )}
    </svg>
  )
}

const Row = ({ children, label }) => (
  <div className="flex items-center gap-2">
    <span className="w-7 inline-flex justify-center shrink-0">{children}</span>
    <span>{label}</span>
  </div>
)

export default function EdgeLegend() {
  return (
    <div className="card shadow-popover px-3 py-2.5 text-xs text-mut grid grid-cols-2 gap-x-5 gap-y-1.5" data-testid="canvas-key-popover"
      role="group" aria-label="Key">
      <Row label="Relay"><Line kind="relay" /></Row>
      <Row label="Active"><Line kind="active" /></Row>
      <Row label="Branch"><Line kind="branch" /></Row>
      <Row label="Spawn"><Line kind="spawn" /></Row>
      <Row label="Loop"><Line kind="loop" /></Row>
      <Row label="Parallel">
        <span className="inline-flex items-center justify-center rounded-sm border border-line2 bg-panel text-blue" style={{ width: 12, height: 16 }}>
          <svg width="6" height="8" aria-hidden="true"><path d="M 1.25 0 V 8 M 4.75 0 V 8" style={{ stroke: 'currentColor' }} strokeWidth={1.25} strokeLinecap="round" /></svg>
        </span>
      </Row>
      <Row label="Approval">
        <span className="inline-flex items-center justify-center rounded-sm border border-warn text-warn bg-panel" style={{ width: 22, height: 16 }}>
          <IconUser size={12} strokeWidth={2} />
        </span>
      </Row>
    </div>
  )
}
