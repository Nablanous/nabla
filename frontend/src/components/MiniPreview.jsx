// 카드 상단 토폴로지 미리보기 — 블록·연결을 작은 SVG 로 스케치.
// Build 홈의 팀 카드·조직 블록 인스펙터가 공유.
//
// 캔버스의 축척판이다(ui-overhaul §8.4 · ux06 의 축소판 규칙 → D552) — 노드는 캔버스와 같은 232×64 카드 비율, 엣지는 캔버스가 그리는 모양(data.geom —
// 곡선 · 루프의 둘레 길 · 라우터 길, lib/edgePaths.js)을 같은 축척으로 줄인 것이라 캔버스와 같은 길로 돈다(노드를 지나지 않는다). 색 · 점선은 캔버스 엣지의
// style(EDGE_COLOR · EDGE_DASH)을 그대로 읽는다. 색은 전부 CSS 토큰이다 — SVG 속성(fill=/stroke=)이 아니라 style 로 준다. 속성에는 var() 가 안 먹는다.
import { useMemo } from 'react'
import { buildFlow, isMethodKind, EDGE_RADIUS, NODE_W, NODE_H } from '../lib/graph.js'
import { geometryPath, scaleGeometry } from '../lib/edgePaths.js'

const ACC = 'var(--color-acc)'
const ACC_TINT = 'rgba(var(--acc-rgb), 0.22)'
const PANEL = 'var(--color-panel2)'
const LINE = 'var(--color-line2)'
const W = 224, H = 78, PAD = 8
// 노드가 한둘인 팀이 미리보기를 가득 채우지 않게 축척의 위를 막는다(카드 한 장이 폭의 1/3 안팎)
const MAX_SCALE = 0.3

export default function MiniPreview({ graph, finalOutput }) {
  const sketch = useMemo(() => {
    try {
      const { rfNodes, rfEdges } = buildFlow({ graph }, {})
      if (!rfNodes.length) return null
      // 경계 — 카드 상자와 경로 점(노드 밴드 밖의 레일까지)
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity
      const grow = (x, y) => { minX = Math.min(minX, x); minY = Math.min(minY, y); maxX = Math.max(maxX, x); maxY = Math.max(maxY, y) }
      for (const n of rfNodes) { grow(n.position.x, n.position.y); grow(n.position.x + NODE_W, n.position.y + NODE_H) }
      for (const e of rfEdges) for (const [x, y] of e.data?.geom?.points || []) grow(x, y)
      const s = Math.min(MAX_SCALE, (W - PAD * 2) / (maxX - minX || 1), (H - PAD * 2) / (maxY - minY || 1))
      const ox = (W - (maxX - minX) * s) / 2 - minX * s
      const oy = (H - (maxY - minY) * s) / 2 - minY * s
      const at = ([x, y]) => [ox + x * s, oy + y * s]
      return { s, at, rfNodes, rfEdges }
    } catch { return null }
  }, [graph])

  if (!sketch) return <div className="h-[78px] rounded-md bg-bg" />
  const { s, at, rfNodes, rfEdges } = sketch
  const byId = Object.fromEntries(rfNodes.map((n) => [n.id, n]))
  const w = NODE_W * s, h = NODE_H * s
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="w-full rounded-md bg-bg border border-line">
      {rfEdges.map((e) => {
        const g = e.data?.geom
        let d
        if (g) d = geometryPath(scaleGeometry(g, at, s), EDGE_RADIUS * s)
        else {
          // 모양을 못 낸 엣지 — 출발 카드의 오른쪽 변 가운데에서 도착 카드의 왼쪽 변 가운데로
          const a = byId[e.source], b = byId[e.target]
          if (!a || !b) return null
          d = [[a.position.x + NODE_W, a.position.y + NODE_H / 2], [b.position.x, b.position.y + NODE_H / 2]]
            .map((p, i) => `${i ? 'L' : 'M'} ${at(p).join(' ')}`).join(' ')
        }
        const dotted = !!e.style?.strokeDasharray
        return (
          <path key={e.id} d={d} fill="none" strokeWidth={dotted ? 1.2 : 1} strokeLinecap="round" strokeLinejoin="round"
            data-kind={e.data?.kind}
            style={{ stroke: e.style?.stroke || 'var(--color-edge)', strokeDasharray: dotted ? '0 3' : undefined }} />
        )
      })}
      {rfNodes.map((n) => {
        const [x, y] = at([n.position.x, n.position.y])
        const isFinal = n.id === finalOutput
        // 조직·기법 둘 다 '안에 여러 블록' — 캔버스 카드처럼 1.5px 어긋난 두 번째 상자
        const isOrg = n.data?.spec?.kind === 'org' || isMethodKind(n.data?.spec?.kind)
        const empty = n.data?.unassigned
        const rx = Math.max(1.5, 10 * s)
        return (
          <g key={n.id}>
            {isOrg && (
              <rect x={x + 1.5} y={y + 1.5} width={w} height={h} rx={rx}
                fill="none" strokeWidth="1" style={{ stroke: LINE }} />
            )}
            <rect x={x} y={y} width={w} height={h} rx={rx} strokeWidth="1"
              style={{
                fill: isFinal ? ACC_TINT : PANEL,
                stroke: empty ? 'var(--color-warn)' : (isFinal || isOrg) ? ACC : LINE,
              }} />
          </g>
        )
      })}
    </svg>
  )
}
