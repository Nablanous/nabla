// 조직도 한 장(Workspace PRD §11.2, WP10) — 배치는 순수 모듈 orgChart.js 가 하고 이 파일은 그리기만 한다. 읽기 전용이다: 끌기 · 고르기가 없고, 고치려면 Studio.
//
// 노드는 캔버스 노드와 같은 공용 카드 AgentCard compact(232×64, ui-overhaul §6.3)이고 얼굴 · 표지도 캔버스(BlockTile)의 것과 같은 모양이다.
// 엣지는 SVG 한 장 위에 캔버스와 같은 상수(lib/graph.js 의 색 · 점선 · 굵기 · 꺾쇠 · spawn 의 부채)로 그리고 카드는 그 위의 absolute 목록이다.
// SVG 속성은 CSS 변수를 못 읽어서 색은 style 로 준다. 라벨 · 승인 표지는 라우터가 낸 자리(labelAt)에 얹는다. 큰 팀은 바깥(창)의 스크롤로 본다 —
// 축소 · 확대는 이 묶음 밖이다.
import { useMemo } from 'react'
import AgentCard, { FACE } from '../../components/cards/AgentCard.jsx'
import EmptyState from '../../components/EmptyState.jsx'
import ModelLogo from '../../components/ModelLogo.jsx'
import { IconAlertCircle, IconLayers, IconPlay, IconSigma, IconStar, IconUser, IconUsers } from '../../components/icons.jsx'
import { humanizeId } from '../../lib/format.js'
import { functionLine, isFunctionNode } from '../../lib/functions.js'
import { ARROW_CHEVRON, BRANCH_WIDTH, EDGE_COLOR, EDGE_DASH, EDGE_WIDTH, FAN } from '../../lib/graph.js'
import { useLiveRegistry } from '../../lib/liveData.js'
import { orgChartLayout } from './orgChart.js'
import { memberOf } from './teamCard.js'
import { memberTitle } from './TeamCard.jsx'

const ORCHESTRATOR_HINT = {
  supervisor: 'Orchestrator — picks the next worker each round',
  pool_leader: 'Orchestrator — splits the work and assigns each part from the agent pool',
}

// 끝 표지 — 끝점에서 마지막 선분 방향의 뒤로 물러난 점과 그 양옆. 꺾쇠(열린 화살)는 양옆 두 점에서 끝점으로 모이고, spawn 의 부채는 물러난 점에서
// 양옆 두 점으로 벌어진다(가운데 갈래는 선 자체 — canvas/edges.jsx 의 fanPath 를 선분 방향으로 돌린 것). 끝 선분이 길이 0 이면 그 앞의 선분을 쓴다.
function endMarkPath(points, kind) {
  const n = points.length
  if (n < 2) return null
  const [tx, ty] = points[n - 1]
  let dx = 0
  let dy = 0
  for (let i = n - 2; i >= 0; i--) {
    dx = tx - points[i][0]
    dy = ty - points[i][1]
    if (Math.hypot(dx, dy) > 0.01) break
  }
  const len = Math.hypot(dx, dy)
  if (!(len > 0.01)) return null
  dx /= len
  dy /= len
  // (-dy, dx) 가 진행 방향의 옆이다
  if (kind === 'spawn') {
    const bx = tx - dx * FAN.length
    const by = ty - dy * FAN.length
    return `M ${bx} ${by} L ${tx - dy * FAN.half} ${ty + dx * FAN.half} M ${bx} ${by} L ${tx + dy * FAN.half} ${ty - dx * FAN.half}`
  }
  const { length: back, half } = ARROW_CHEVRON
  const bx = tx - dx * back
  const by = ty - dy * back
  return `M ${bx - dy * half} ${by + dx * half} L ${tx} ${ty} L ${bx + dy * half} ${by - dx * half}`
}

// 노드 하나의 역할 · 이름표 · 얼굴 재료 — 함수 노드(코드, 모델이 없다)는 멤버가 아니라서 여기서만 따로 만든다
function nodeFacts(box, ctx) {
  const node = box.node
  if (isFunctionNode(node)) {
    return { kind: 'function', role: node.role?.title || humanizeId(node.id), label: functionLine(node), warn: false, missing: false, agentRef: null }
  }
  return memberOf(node, { ...ctx, orchestrator: box.orchestrator, place: { layer: box.layer, rank: box.rank } })
}

// 얼굴 — 에이전트는 AgentCard 의 AgentAvatar(벤더 로고)가 그린다(null). 그 밖은 캔버스 노드와 같은 종류의 아이콘 · 모델 마크를 같은 36px 틀에 넣는다
const glyph = (Icon, cls = 'text-mut') => <span className={`inline-flex ${cls}`}><Icon size={20} /></span>
function faceOf(facts) {
  switch (facts.kind) {
    case 'agent': return null
    case 'model': return <ModelLogo modelId={facts.modelId} submodel={facts.submodel} size={FACE} />
    case 'team': return glyph(IconLayers)
    case 'human': return glyph(IconUser)
    case 'function': return glyph(IconSigma)
    default: return glyph(IconAlertCircle, 'text-warn')   // unassigned · removed — 고쳐야 할 자리
  }
}

// 제목 줄 오른쪽 끝의 표지 — orchestrator 낱말(면 · 테 없는 흐린 글), 그리고 최종 별 또는 진입 삼각(캔버스 카드는 최종 · 진입 표지를 걷었다 — D552).
// 카드 줄 안에 서므로 긴 제목은 표지 앞에서 잘린다
function marksOf(box) {
  const marks = []
  if (box.orchestrator) {
    marks.push(<span key="orch" className="shrink-0 text-2xs leading-none text-mut whitespace-nowrap" title={ORCHESTRATOR_HINT[box.orchestrator] || 'Orchestrator'}>Orchestrator</span>)
  }
  if (box.final) {
    marks.push(
      <span key="final" className="node-mark text-dim" title="Final — its output is the answer">
        <IconStar size={12} strokeWidth={2.2} />
      </span>,
    )
  } else if (box.entry) {
    marks.push(
      <span key="entry" className="node-mark text-dim" title="Entry — the question goes in here">
        <IconPlay size={12} strokeWidth={2.2} />
      </span>,
    )
  }
  return marks.length ? marks : null
}

/** 조직도 — graph 는 팀의 `graph`(nodes · edges · final_output). agents(로스터 사전) · teams(팀 id → 이름)는 모르면 null. */
export default function OrgChart({ graph, agents = null, teams = null }) {
  const { models } = useLiveRegistry()
  // 배치가 예외를 던지는 그래프는 그리지 않는다(MiniPreview 와 같은 방어) — 창의 아래 줄이 Studio 로 가는 길을 준다
  const layout = useMemo(() => {
    try { return orgChartLayout(graph) } catch { return null }
  }, [graph])
  if (!layout) return <EmptyState icon={IconUsers} title="Can't draw this agent team" />
  const { nodes, edges, width, height } = layout
  return (
    <div className="relative mx-auto" style={{ width, height }} data-testid="org-chart">
      <svg aria-hidden="true" className="absolute inset-0 pointer-events-none" width={width} height={height}>
        {edges.map((e) => {
          const tip = endMarkPath(e.points, e.kind)
          const stroke = { stroke: EDGE_COLOR[e.kind] }
          return (
            <g key={e.index}>
              <path data-testid="org-edge" data-kind={e.kind} data-from={e.from} data-to={e.to} d={e.path} fill="none" style={stroke}
                strokeWidth={e.kind === 'branch' ? BRANCH_WIDTH : EDGE_WIDTH} strokeLinecap="round" strokeDasharray={EDGE_DASH[e.kind]} />
              {tip && <path d={tip} fill="none" style={stroke} strokeWidth={EDGE_WIDTH} strokeLinecap="round" strokeLinejoin="round"
                data-end={e.kind === 'spawn' ? 'fan' : 'arrow'} />}
            </g>
          )
        })}
      </svg>
      <ul aria-label="Agent team structure">
        {nodes.map((box) => {
          const facts = nodeFacts(box, { agents, teams, models })
          const agentNode = facts.kind === 'agent'
          return (
            <li key={box.id} className="absolute" data-testid="org-node" data-node-id={box.id} data-row={box.row}
              data-kind={facts.kind} data-orchestrator={box.orchestrator || undefined} title={memberTitle(facts)}
              style={{ left: box.x, top: box.y, width: box.w, height: box.h }}>
              <AgentCard agent={agentNode && agents ? agents[facts.agentRef] || null : null}
                agentRef={agentNode ? facts.agentRef : null} face={faceOf(facts)} title={facts.role}
                subtitle={facts.label ? { text: facts.label, tone: facts.warn ? 'warn' : 'dim' } : null}
                marks={marksOf(box)} stacked={facts.kind === 'team'} />
            </li>
          )
        })}
      </ul>
      {edges.filter((e) => e.label || e.approval).map((e) => (
        <span key={`mark${e.index}`} className="absolute -translate-x-1/2 -translate-y-1/2 flex items-center gap-1" style={{ left: e.labelAt[0], top: e.labelAt[1] }}>
          {e.label && (
            <span data-testid="org-edge-label" data-kind={e.kind} className="px-1.5 rounded bg-panel border border-line text-2xs text-mut whitespace-nowrap">{e.label}</span>
          )}
          {e.approval && (
            // 사람 승인 표지 — 캔버스의 ApprovalPill(canvas/edges.jsx, 22×16 · 4px 모서리 · warn 테두리 · 사람 아이콘)과 같은 모양을 글 층에 그린다(D710 - 알약이 아니다)
            <span data-testid="org-edge-approval" title="Pauses for your approval"
              className="inline-flex items-center justify-center w-[22px] h-4 rounded-sm border border-warn bg-panel text-warn">
              <IconUser size={12} strokeWidth={2} />
            </span>
          )}
        </span>
      ))}
    </div>
  )
}
