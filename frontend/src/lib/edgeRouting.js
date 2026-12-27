// 엣지 라우팅 — 노드 사각형을 피하는 직각 꺾은선. import 가 없는 순수 ESM 이다(graph.js 가 부르고,
// tests/governance/test_edge_routing.py 가 node 로 바로 import 한다).
//
// 노드 사각형과 엣지를 받아 엣지마다 소스 핸들에서 타깃 핸들까지의 점열을 돌려준다. 위상(루프)은 판정하지 않고
// 받는다 — `loop` 는 graph.js 가 loopEdgeIndices 로 정한 값이고(불변식 4), 여기서는 순서와 방향 언어 비용에만 쓴다.
//
// 방식: 희소 격자 A*(사각형 변 · 핸들 · 통로 가운데선 · 바깥 레일이 만든 선만 쓴다) → 레인 벌리기 → 짧은 지그재그 정리.
// 비용 = 길이 + 꺾임 + 선호 간격 띠 안 길이 + 남과 같은 선 + 교차 + 방향 언어(정방향 우회는 위로, 루프는 아래로).
// 같은 입력에는 같은 출력이다 — 이력(이전 경로)을 보지 않는다.

export const ROUTE_DEFAULTS = Object.freeze({
  handleOut: 4,   // 핸들 바깥 가장자리 — 11px 핸들이 타일(1.5px 테두리) 안쪽 변 중심에 서서 오른쪽 핸들의 바깥이 x + w + 4 다
  stub: 20,       // 핸들에서 곧게 나가는 길이(선호)
  minStub: 6,     // 좁은 틈에서 허용하는 최소
  clear: 4,       // 노드 사각형과의 최소 간격 — 이 안으로는 들어가지 않는다
  tight: 2,       // 핸들 앞이 좁은 엣지(옆 칸에 붙인 이웃, 틈 8~13px)에 한해 그 이웃에게 낮춘 간격 — 노드 상자 자체는 여전히 못 지난다
  margin: 12,     // 선호 간격 — 이 띠 안을 달리면 벌점
  bend: 36,       // 꺾임 하나
  near: 1.5,      // margin 띠 안 길이 배수
  share: 0.9,     // 출발지도 도착지도 다른 엣지와 같은 선을 달린 길이 배수(+4)
  cross: 24,      // 남의 선을 직진으로 가로지르는 교차 하나
  side: 0.35,     // 방향 언어 위반 길이 배수
  inside: 3,      // 겹친 노드(끝점을 품은 남의 상자) 안 길이 배수
  gap: 10,        // 레인 간격(통로가 좁으면 3 까지 줄인다)
  rails: 2,       // 노드 밴드 바깥 레일 줄 수(한쪽)
  railStep: 22,
  maxPops: 60000, // A* 꺼냄 상한 — 넘으면 폴백
  radius: 16,     // 그려질 모서리 반경(graph.js 의 EDGE_RADIUS 를 넘긴다) — 곡선이 상자를 스치는 모서리만 줄이고, 스치는 S 곡선은 모서리 둘로 되돌린다
  curveClear: 1,  // 둥근 모서리 · S 곡선이 노드 상자와 둘 최소 간격
  // 엣지마다의 손잡이와 레인(캔버스, D570). 끄면 옛 규칙이다 — 손잡이는 변 가운데 하나이고 출발지나 도착지를 같이 쓰는 엣지는 한 줄기로 묶인다(조직도가 그 줄기를 쓴다)
  perEdge: false,
  portInset: 8,   // 나눈 손잡이가 카드의 위 · 아래 변에서 떨어지는 최소 거리 — 둥근 모서리에 붙지 않는다
  portPitch: 12,  // 나눈 손잡이 사이(자리가 넉넉할 때). 엣지가 많으면 띠 안에 고르게 좁힌다
  stubRun: 4,     // 남의 스텁을 따라 달리는 길이 배수(+ 꺾임 하나) — 스텁은 그 손잡이의 몫이다
  reserved: null, // 이미 놓인 길들([{ points }] — 루프의 둘레 길). 레일은 그 바깥에 서고 그와 나란히 붙어 달리는 길은 벌점이다
})

// 진행 방향 — 오른쪽 · 아래 · 왼쪽 · 위. 반대 방향은 (d + 2) & 3
const R = 0, L = 2
const DX = [1, 0, -1, 0], DY = [0, 1, 0, -1]
const EPS = 0.5
// 이른 꺾임의 덤(꺾임 하나에 출발지에서의 거리 1px 당) — 값이 같은 길끼리만 가른다(꺾임 하나 36 의 1/36000)
const EARLY = 1e-3
// 거의 같은 선(perEdge) — 이만큼 안에서 나란히 겹쳐 달리는 선분은 한 선으로 보고 레인으로 벌린다. 같은 줄 카드들의 나눈 손잡이 높이가 몇 px 어긋나
// 그 높이로 달리는 두 선이 붙어 보이던 자리다
const NEAR = 3

// 노드 하나의 사각형들 — 몸통 [l, t, r, b] 과 (있으면) 그 아래 가운데 정렬 띠(캡션)
function bodyBoxes(n) {
  const out = [[n.x, n.y, n.x + n.w, n.y + n.h]]
  if (n.foot > 0) {
    const fw = n.footW ?? n.w
    const cx = n.x + n.w / 2
    out.push([cx - fw / 2, n.y + n.h, cx + fw / 2, n.y + n.h + n.foot])
  }
  return out
}
const grow = (b, d) => [b[0] - d, b[1] - d, b[2] + d, b[3] + d]
const inOpen = (x, y, b) => x > b[0] + 1e-6 && x < b[2] - 1e-6 && y > b[1] + 1e-6 && y < b[3] - 1e-6

/** 선분 a→b 가 사각형 box([l, t, r, b])의 열린 내부를 지나는가(Liang-Barsky). 경계를 따라가거나 닿기만 하면 false. */
export function hitsRect(a, b, box) {
  const [l, t, r, bt] = box
  if (!(r - l > 2e-6 && bt - t > 2e-6)) return false
  let t0 = 0, t1 = 1
  const dx = b[0] - a[0], dy = b[1] - a[1]
  const clip = (p, q) => {
    if (Math.abs(p) < 1e-12) return q > 1e-9
    const u = q / p
    if (p < 0) { if (u > t1) return false; if (u > t0) t0 = u } else { if (u < t0) return false; if (u < t1) t1 = u }
    return true
  }
  // 열린 내부 — 경계에서 아주 조금 안쪽으로 줄인 상자와 대 본다
  const e = 1e-6
  if (!clip(-dx, a[0] - (l + e)) || !clip(dx, (r - e) - a[0]) || !clip(-dy, a[1] - (t + e)) || !clip(dy, (bt - e) - a[1])) return false
  return t1 - t0 > 1e-9
}

// 선분 a→b 의 단위 방향과 길이 — 길이 0 이면 null
function unit(a, b) {
  const l = Math.hypot(b[0] - a[0], b[1] - a[1])
  return l > 0 ? [(b[0] - a[0]) / l, (b[1] - a[1]) / l, l] : null
}

/** Z 꼴 꺾임 한 쌍(ui-overhaul §8.2) — 꼭짓점 i 와 i+1 이 둘 다 꺾임이고 들어오는 방향과 나가는 방향이 같으며(U 꼴이 아니다) 가운데 선분이
 *  반경의 두 배보다 짧으면, 꺾임 둘 대신 S 곡선 하나로 그린다. 돌려주는 k 는 앞 · 뒤 선분에서 곡선이 쓰는 길이(반경 · 그 선분의 반 중 작은 것 —
 *  이웃 모서리가 같은 선분의 나머지 반을 쓴다)이고, S 가 아니면 0 이다. 그리는 roundedPath 와 간격을 재는 cornerRadii 가 이 한 판정을 쓴다. */
export function sJoin(pts, i, r) {
  if (i < 1 || i + 2 >= pts.length) return 0
  const a = unit(pts[i - 1], pts[i]), m = unit(pts[i], pts[i + 1]), b = unit(pts[i + 1], pts[i + 2])
  if (!a || !m || !b) return 0
  if (Math.abs(a[0] - b[0]) > 1e-9 || Math.abs(a[1] - b[1]) > 1e-9) return 0
  if (Math.abs(a[0] * m[0] + a[1] * m[1]) > 1e-9) return 0
  if (!(m[2] < 2 * r)) return 0
  return Math.min(r, a[2] / 2, b[2] / 2)
}

// S 곡선의 네 점 — 시작 · 끝은 두 꺾임에서 k 만큼 바깥, 조절점은 두 꺾임 자리(접선이 앞 · 뒤 선분과 같은 방향이라 이음매가 매끄럽다)
function sCurve(pts, i, k) {
  const a = unit(pts[i - 1], pts[i]), b = unit(pts[i + 1], pts[i + 2])
  const [x1, y1] = pts[i], [x2, y2] = pts[i + 1]
  return [[x1 - a[0] * k, y1 - a[1] * k], [x1, y1], [x2, y2], [x2 + b[0] * k, y2 + b[1] * k]]
}

/** 직각 꺾은선에 둥근 모서리를 입힌 SVG 경로 — 모서리마다 Q, 반경은 앞뒤 선분 길이의 반을 넘지 않는다. Z 꼴 한 쌍(sJoin)은 C 하나로 그린다.
 *  radii 가 있으면 그 꼭짓점의 반경을 그 값으로 줄인다(라우터가 곡선이 상자를 스치는 모서리에만 적는다 — 없으면 r). 반경이 적힌 꼭짓점은
 *  S 로 묶지 않는다 — 라우터가 상자를 스치는 S 를 모서리 둘로 되돌릴 때 그 둘에 반경을 적는다. */
export function roundedPath(pts, r = 16, radii = null) {
  let d = `M ${pts[0][0]} ${pts[0][1]}`
  for (let i = 1; i < pts.length - 1; i++) {
    const k = !radii || (radii[i] == null && radii[i + 1] == null) ? sJoin(pts, i, r) : 0
    if (k > 0) {
      const [s, c1, c2, e] = sCurve(pts, i, k)
      d += ` L ${s[0]} ${s[1]}`
      d += ` C ${c1[0]} ${c1[1]} ${c2[0]} ${c2[1]} ${e[0]} ${e[1]}`
      i++   // 꼭짓점 i+1 도 이 곡선이 썼다
      continue
    }
    const [x0, y0] = pts[i - 1]
    const [x1, y1] = pts[i]
    const [x2, y2] = pts[i + 1]
    const l1 = Math.hypot(x1 - x0, y1 - y0) || 1
    const l2 = Math.hypot(x2 - x1, y2 - y1) || 1
    const rr = Math.min(radii && radii[i] != null ? radii[i] : r, l1 / 2, l2 / 2)
    d += ` L ${x1 - ((x1 - x0) / l1) * rr} ${y1 - ((y1 - y0) / l1) * rr}`
    d += ` Q ${x1} ${y1} ${x1 + ((x2 - x1) / l2) * rr} ${y1 + ((y2 - y1) / l2) * rr}`
  }
  d += ` L ${pts[pts.length - 1][0]} ${pts[pts.length - 1][1]}`
  return d
}

// 정렬하고 같은 값을 합친다 — 가까운 값을 합치면(예 0.5px) 핸들 좌표가 이웃 선으로 끌려가 경로 끝이 핸들에서 어긋난다
// (좁은 틈의 스텁 선이 핸들과 0.5px 차이로 생긴다, 평가 경고 W2 의 고침에서 드러났다)
const SAME = 1e-6
function uniq(vals) {
  const s = vals.filter(Number.isFinite).sort((a, b) => a - b)
  const out = []
  for (const v of s) if (!out.length || v - out[out.length - 1] > SAME) out.push(v)
  return out
}
// 이웃 선 사이가 넉넉하면 가운데선을 더한다 — 층 사이 채널과 행 사이 통로의 중심이 여기서 생긴다
function withMid(lines, minGap) {
  const out = []
  for (let i = 0; i < lines.length; i++) {
    out.push(lines[i])
    if (i + 1 < lines.length && lines[i + 1] - lines[i] >= minGap) out.push((lines[i] + lines[i + 1]) / 2)
  }
  return out
}
function indexOf(arr, v) {
  let lo = 0, hi = arr.length - 1
  while (lo <= hi) {
    const m = (lo + hi) >> 1
    if (Math.abs(arr[m] - v) <= SAME) return m
    if (arr[m] < v) lo = m + 1; else hi = m - 1
  }
  return -1
}
function firstAbove(arr, v) {
  let lo = 0, hi = arr.length
  while (lo < hi) { const m = (lo + hi) >> 1; if (arr[m] <= v) lo = m + 1; else hi = m }
  return lo
}

// 이진 힙 — 같은 f 는 넣은 순서(seq)로 꺼낸다(결정론)
const before = (x, y) => x[0] < y[0] || (x[0] === y[0] && x[1] < y[1])
class Heap {
  constructor() { this.a = [] }
  get size() { return this.a.length }
  push(f, seq, s) {
    const a = this.a
    const item = [f, seq, s]
    a.push(item)
    let i = a.length - 1
    while (i > 0) {
      const p = (i - 1) >> 1
      if (!before(item, a[p])) break
      a[i] = a[p]; i = p
    }
    a[i] = item
  }
  pop() {
    const a = this.a
    const top = a[0]
    const last = a.pop()
    if (a.length) {
      let i = 0
      for (;;) {
        const l = 2 * i + 1, r = l + 1
        let m = i
        if (l < a.length && before(a[l], m === i ? last : a[m])) m = l
        if (r < a.length && before(a[r], m === i ? last : a[m])) m = r
        if (m === i) break
        a[i] = a[m]; i = m
      }
      a[i] = last
    }
    return top
  }
}

// 노드 사각형들 — 몸통 · 캡션 띠마다 { node, raw, hard(벽 — clear 만큼), soft(선호 띠 — margin 만큼), tight(좁은 틈의 벽) }
function makeBoxes(rects, o) {
  const boxes = []
  rects.forEach((n, ni) => bodyBoxes(n).forEach((raw) =>
    boxes.push({ node: ni, raw, hard: grow(raw, o.clear), soft: grow(raw, o.margin), tight: grow(raw, o.tight) })))
  return boxes
}

// 핸들 앞이 좁은가 — 핸들에서 같은 높이의 다음 상자까지가 스텁 최소 + 벽(minStub + clear)보다 짧으면, 이 엣지에 한해
// 스텁을 그 틈의 반으로 줄이고 그 틈을 막던 상자들의 벽을 clear 대신 tight 로 낮춘다. 격자 스냅 20 · 카드 232 라 옆 칸(240 떨어진
// 자리)에 붙이면 틈이 정확히 8px 이고(옛 112 타일도 그랬다) 핸들 바깥(x + w + 4)이 이웃의 벽에 닿아 길이 없었다(평가 경고 W2). 상자 자체는 못 지난다.
function cramp(e, boxes, o) {
  const need = o.minStub + o.clear
  let roomS = Infinity, roomT = Infinity
  for (const b of boxes) {
    const [l, t, r, bt] = b.raw
    if (e.S[1] > t + 1e-6 && e.S[1] < bt - 1e-6 && l >= e.S[0] - EPS) roomS = Math.min(roomS, l - e.S[0])
    if (e.T[1] > t + 1e-6 && e.T[1] < bt - 1e-6 && r <= e.T[0] + EPS) roomT = Math.min(roomT, e.T[0] - r)
  }
  const minS = roomS >= need ? o.minStub : Math.max(0, roomS / 2)
  const minT = roomT >= need ? o.minStub : Math.max(0, roomT / 2)
  let relax = null
  if (roomS < need || roomT < need) {
    const sEnd = [e.S[0] + need, e.S[1]], tEnd = [e.T[0] - need, e.T[1]]
    boxes.forEach((b, bi) => {
      if ((roomS < need && hitsRect(e.S, sEnd, b.hard)) || (roomT < need && hitsRect(tEnd, e.T, b.hard))) (relax ||= new Set()).add(bi)
    })
  }
  return { minS, minT, relax }
}

// 격자 — 사각형 변 · 핸들 · 레일 · 통로 가운데선. routeAll 한 번에 한 번 짓는다.
function buildGrid(boxes, edges, o) {
  const xs = [], ys = []
  for (const b of boxes) { xs.push(b.hard[0], b.hard[2]); ys.push(b.hard[1], b.hard[3]) }
  for (const e of edges) {
    xs.push(e.S[0], e.S[0] + o.stub, e.S[0] + o.minStub, e.T[0], e.T[0] - o.stub, e.T[0] - o.minStub,
      e.S[0] + e.minS, e.T[0] - e.minT)
    ys.push(e.S[1], e.T[1])
  }
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity
  for (const b of boxes) { minX = Math.min(minX, b.hard[0]); minY = Math.min(minY, b.hard[1]); maxX = Math.max(maxX, b.hard[2]); maxY = Math.max(maxY, b.hard[3]) }
  // 이미 놓인 길(reserved — 루프의 둘레 길, D570)이 무리 밖을 돌면 바깥 레일은 그 너머에 선다 — 레일이 둘레 길에 붙어 나란히 달리지 않는다
  for (const g of o.reserved || []) for (const [x, y] of g.points) {
    minX = Math.min(minX, x - o.clear); minY = Math.min(minY, y - o.clear); maxX = Math.max(maxX, x + o.clear); maxY = Math.max(maxY, y + o.clear)
  }
  for (let k = 1; k <= o.rails; k++) {
    const d = o.margin - o.clear + (k - 1) * o.railStep + o.stub
    xs.push(minX - d, maxX + d); ys.push(minY - d, maxY + d)
  }
  const X = withMid(uniq(xs), 2 * o.clear + 2)
  const Y = withMid(uniq(ys), 2 * o.clear + 2)
  const NX = X.length, NY = Y.length
  const px = new Float64Array(NX * NY), py = new Float64Array(NX * NY)
  for (let ix = 0; ix < NX; ix++) for (let iy = 0; iy < NY; iy++) { px[ix * NY + iy] = X[ix]; py[ix * NY + iy] = Y[iy] }
  // 막힘 표 — 격자 이웃 두 점을 잇는 선분(그 왼쪽 · 위 점 번호로 센다)의 가운데 점을 열린 내부에 품는 상자.
  // 벽(hard)은 상자 번호 목록, 선호 띠(soft)는 있다 · 없다. 띠의 변은 격자선이 아니어도 된다 — 가운데 점 판정이라
  const hCover = new Array(NX * NY).fill(null)
  const vCover = new Array(NX * NY).fill(null)
  const hSoft = new Uint8Array(NX * NY)
  const vSoft = new Uint8Array(NX * NY)
  const mark = (box, onH, onV) => {
    const [l, t, r, b] = box
    for (let iy = firstAbove(Y, t + 1e-6); iy < NY && Y[iy] < b - 1e-6; iy++) {
      for (let ix = Math.max(0, firstAbove(X, l) - 1); ix + 1 < NX && X[ix] < r; ix++) {
        const m = (X[ix] + X[ix + 1]) / 2
        if (m > l + 1e-6 && m < r - 1e-6) onH(ix * NY + iy)
      }
    }
    for (let ix = firstAbove(X, l + 1e-6); ix < NX && X[ix] < r - 1e-6; ix++) {
      for (let iy = Math.max(0, firstAbove(Y, t) - 1); iy + 1 < NY && Y[iy] < b; iy++) {
        const m = (Y[iy] + Y[iy + 1]) / 2
        if (m > t + 1e-6 && m < b - 1e-6) onV(ix * NY + iy)
      }
    }
  }
  boxes.forEach((bx, bi) => {
    mark(bx.hard, (s) => (hCover[s] ||= []).push(bi), (s) => (vCover[s] ||= []).push(bi))
    mark(bx.soft, (s) => { hSoft[s] = 1 }, (s) => { vSoft[s] = 1 })
  })
  // 놓인 길의 선분마다 그와 나란히 margin 안을 달리는 격자 선분은 선호 간격 띠처럼 벌점이다 — 건너는 것은 막지 않는다
  for (const g of o.reserved || []) {
    const p = g.points
    for (let i = 0; i + 1 < p.length; i++) {
      const [a, b] = [p[i], p[i + 1]]
      if (Math.abs(a[1] - b[1]) < 1e-9) mark([Math.min(a[0], b[0]), a[1] - o.margin, Math.max(a[0], b[0]), a[1] + o.margin], (s) => { hSoft[s] = 1 }, () => {})
      else mark([a[0] - o.margin, Math.min(a[1], b[1]), a[0] + o.margin, Math.max(a[1], b[1])], () => {}, (s) => { vSoft[s] = 1 })
    }
  }
  // 좁은 틈의 낮춘 벽 — 어느 엣지가 벽을 낮춘 상자만 잰다(대개 0)
  const hTight = new Array(NX * NY).fill(null)
  const vTight = new Array(NX * NY).fill(null)
  const relaxed = new Set()
  for (const e of edges) if (e.relax) for (const bi of e.relax) relaxed.add(bi)
  for (const bi of relaxed) mark(boxes[bi].tight, (s) => (hTight[s] ||= []).push(bi), (s) => (vTight[s] ||= []).push(bi))
  return { boxes, X, Y, NX, NY, px, py, hCover, vCover, hSoft, vSoft, hTight, vTight, sc: null }
}

// 선분 키 — 가로는 짝수, 세로는 홀수
const segKey = (seg, horiz) => seg * 2 + (horiz ? 0 : 1)

// 탐색 배열은 routeAll 한 번 안에서 엣지끼리 다시 쓴다(세대 표지로 지운 셈 친다)
function scratch(G) {
  const N = G.NX * G.NY * 4
  if (!G.sc) G.sc = { g: new Float64Array(N), prev: new Int32Array(N), stamp: new Int32Array(N), gen: 0 }
  G.sc.gen++
  return G.sc
}

// 한 엣지의 A* — 상태 = (격자점, 진행 방향). 시작은 소스 핸들에서 오른쪽, 목표는 타깃 핸들에 오른쪽으로 들어오는 것.
// 찾으면 격자점 번호 열, 못 찾으면 null.
function astar(G, e, o, ctx) {
  const { X, Y, NX, NY, boxes, px, py } = G
  const sx = indexOf(X, e.S[0]), sy = indexOf(Y, e.S[1]), tx = indexOf(X, e.T[0]), ty = indexOf(Y, e.T[1])
  if (sx < 0 || sy < 0 || tx < 0 || ty < 0) return null
  // 스텁 구간 — 최소 길이 안에서는 꺾지 않고, 선호 길이보다 짧게 꺾으면 벌점
  // 핸들 앞이 좁으면(cramp) 그 엣지의 최소 스텁은 틈의 반이다
  const sMin = indexOf(X, e.S[0] + e.minS), sStub = indexOf(X, e.S[0] + o.stub)
  const tMin = indexOf(X, e.T[0] - e.minT), tStub = indexOf(X, e.T[0] - o.stub)
  // 끝점을 품은 남의 상자(겹친 노드)는 이 엣지에 한해 지날 수 있다 — inside 벌점과 함께
  let exempt = null
  boxes.forEach((b, bi) => { if (inOpen(e.S[0], e.S[1], b.hard) || inOpen(e.T[0], e.T[1], b.hard)) (exempt ||= new Set()).add(bi) })
  const S = sx * NY + sy, T = tx * NY + ty
  const hiY = Math.max(e.S[1], e.T[1]), loY = Math.min(e.S[1], e.T[1])
  const TX = e.T[0], TY = e.T[1]
  // 허용적 휴리스틱 — 맨해튼 + 남은 꺾임의 하한(같은 높이에서 오른쪽으로 다가오면 0, 세로로 가는 중이면 1, 그 밖 2)
  const h = (pi, d) => {
    const x = px[pi], y = py[pi]
    const b = d === R ? ((Math.abs(y - TY) <= EPS && x <= TX + EPS) ? 0 : 2) : d === L ? 2 : 1
    return Math.abs(x - TX) + Math.abs(y - TY) + b * o.bend
  }
  const sc = scratch(G)
  const gB = sc.g, prev = sc.prev, stamp = sc.stamp, gen = sc.gen
  const heap = new Heap()
  let seq = 0
  const s0 = S * 4 + R
  stamp[s0] = gen; gB[s0] = 0; prev[s0] = -1
  heap.push(h(S, R), seq++, s0)
  let pops = 0
  let goal = -1
  while (heap.size) {
    const [f, , st] = heap.pop()
    const pi = st >> 2, d = st & 3
    const g = gB[st]
    if (f - h(pi, d) > g + 1e-9) continue   // 더 싼 길로 이미 갱신된 낡은 항목
    if (pi === T && d === R) { goal = st; break }
    if (++pops > o.maxPops) break
    const ix = (pi / NY) | 0, iy = pi - ix * NY
    const lockS = iy === sy && ix >= sx && ix < sMin
    const lockT = iy === ty && ix <= tx && ix > tMin
    for (let nd = 0; nd < 4; nd++) {
      if (nd === ((d + 2) & 3)) continue
      const turn = nd !== d
      if (turn && (lockS || lockT)) continue
      const jx = ix + DX[nd], jy = iy + DY[nd]
      if (jx < 0 || jy < 0 || jx >= NX || jy >= NY) continue
      const horiz = nd === R || nd === L
      const seg = horiz ? (Math.min(ix, jx) * NY + iy) : (ix * NY + Math.min(iy, jy))
      const cover = horiz ? G.hCover[seg] : G.vCover[seg]
      let inside = false
      if (cover) {
        let hard = false
        for (const bi of cover) {
          if (exempt && exempt.has(bi)) { inside = true; continue }   // 겹친 노드 — 벌점과 함께 지난다
          // 좁은 틈 — 이 엣지가 벽을 낮춘 상자는 tight 벽 안만 막는다
          if (e.relax && e.relax.has(bi)) {
            const tc = horiz ? G.hTight[seg] : G.vTight[seg]
            if (!tc || !tc.includes(bi)) continue
          }
          hard = true; break
        }
        if (hard) continue
      }
      const len = horiz ? Math.abs(X[jx] - X[ix]) : Math.abs(Y[jy] - Y[iy])
      let c = len
      if (turn) {
        c += o.bend
        if (iy === sy && ix >= sx && ix < sStub) c += (e.S[0] + o.stub - X[ix]) * 2
        if (nd === R && iy === ty && ix <= tx && ix > tStub) c += (X[ix] - (e.T[0] - o.stub)) * 2
        // perEdge — 값이 같은 길 가운데 출발지에 가까이에서 꺾는 길(D570). 손잡이 순서는 같은 변의 길들이 손잡이 앞에서 갈라진다고 보고 정했다 —
        // 손잡이 높이로 길게 달리다 늦게 꺾으면 아래 · 위 손잡이에서 오르내리는 곡선과 엇갈린다
        if (o.perEdge) c += Math.abs(X[ix] - e.S[0]) * EARLY
      }
      if ((horiz ? G.hSoft : G.vSoft)[seg]) c += len * o.near
      if (inside) c += len * o.inside
      if (horiz) {
        const y = Y[iy]
        if (!e.loop && y > hiY + EPS) c += len * o.side
        else if (e.loop && y < loY - EPS) c += len * o.side
      }
      const owners = horiz && ctx.stubs ? ctx.stubs.get(segKey(seg, true)) : null
      if (owners && owners.some((u) => u.source !== e.source && u.target !== e.target)) c += len * o.stubRun + o.bend
      const users = ctx.used.get(segKey(seg, horiz))
      if (users) {
        let n = 0
        for (const u of users) if (u.source !== e.source && u.target !== e.target) n++
        if (n) c += len * o.share * n + 4
      }
      if (!turn) {
        const m = ctx.through.get(pi)
        if (m) for (const u of m) if (u.horiz !== horiz && u.source !== e.source && u.target !== e.target) { c += o.cross; break }
      }
      const ns = (jx * NY + jy) * 4 + nd
      const ng = g + c
      if (stamp[ns] !== gen || ng < gB[ns] - 1e-9) {
        stamp[ns] = gen; gB[ns] = ng; prev[ns] = st
        heap.push(ng + h(jx * NY + jy, nd), seq++, ns)
      }
    }
  }
  if (goal < 0) return null
  const chain = []
  for (let st = goal; st >= 0; st = prev[st]) chain.push(st >> 2)
  return chain.reverse()
}

// 쓴 선분과 직진으로 지난 점을 적는다 — 다음 엣지의 share · cross 비용이 읽는다
function record(G, e, gp, ctx) {
  const { NY } = G
  for (let i = 0; i + 1 < gp.length; i++) {
    const a = gp[i], b = gp[i + 1]
    const horiz = Math.abs(a - b) >= NY
    const k = segKey(Math.min(a, b), horiz)
    if (!ctx.used.has(k)) ctx.used.set(k, [])
    ctx.used.get(k).push(e)
    if (i > 0 && (Math.abs(gp[i - 1] - a) >= NY) === horiz) {
      if (!ctx.through.has(a)) ctx.through.set(a, [])
      ctx.through.get(a).push({ horiz, source: e.source, target: e.target })
    }
  }
}

// 같은 점 · 한 줄 위의 점을 지운다
function corners(pts) {
  const out = []
  for (const p of pts) {
    const q = out[out.length - 1]
    if (q && Math.abs(q[0] - p[0]) <= 1e-9 && Math.abs(q[1] - p[1]) <= 1e-9) continue
    if (out.length >= 2) {
      const a = out[out.length - 2]
      const col = (Math.abs(a[0] - q[0]) < 1e-9 && Math.abs(q[0] - p[0]) < 1e-9) || (Math.abs(a[1] - q[1]) < 1e-9 && Math.abs(q[1] - p[1]) < 1e-9)
      if (col) { out[out.length - 1] = [p[0], p[1]]; continue }
    }
    out.push([p[0], p[1]])
  }
  return out
}

// 폴백 — 언제나 직교. 정방향은 핸들 가운데 x 에서 한 번 꺾고, 그 밖은 모든 노드 아래 레일로 돈다
function fallback(e, boxes, o) {
  const { S, T } = e
  if (!e.loop && T[0] - S[0] >= 2 * o.minStub) {
    const mx = (S[0] + T[0]) / 2
    return corners([S, [mx, S[1]], [mx, T[1]], T])
  }
  let bottom = Math.max(S[1], T[1])
  for (const b of boxes) bottom = Math.max(bottom, b.raw[3])
  const y = bottom + o.margin + o.stub
  return corners([S, [S[0] + o.stub, S[1]], [S[0] + o.stub, y], [T[0] - o.stub, y], [T[0] - o.stub, T[1]], T])
}

// 옮긴 선분을 검사할 벽 — 이 엣지가 낮춘(좁은 틈) 상자는 tight, 그 밖은 clear 에서 1px 덜
function wallsFor(edge, boxes, o) {
  return boxes.map((bx, bi) => grow(bx.raw, edge.relax && edge.relax.has(bi) ? o.tight - 0.5 : o.clear - 1))
}

// 레인 — 같은 선 위에서 구간이 겹치는 남남 선분을 gap 간격으로 벌린다. 출발지나 도착지를 같이 쓰는 엣지는 한 줄기다
function nudge(routes, boxes, o) {
  let moved = false
  for (const horiz of [true, false]) {
    const segs = []
    routes.forEach((rt, ri) => {
      const p = rt.points
      for (let i = 0; i + 1 < p.length; i++) {
        const h = Math.abs(p[i][1] - p[i + 1][1]) < 1e-9
        if (h !== horiz || (h && Math.abs(p[i][0] - p[i + 1][0]) < 1e-9)) continue   // 다른 축이거나 길이 0
        const c = horiz ? p[i][1] : p[i][0]
        const a = horiz ? Math.min(p[i][0], p[i + 1][0]) : Math.min(p[i][1], p[i + 1][1])
        const b = horiz ? Math.max(p[i][0], p[i + 1][0]) : Math.max(p[i][1], p[i + 1][1])
        segs.push({ ri, i, c, a, b, fixed: i === 0 || i === p.length - 2 || !!rt.reserved })
      }
    })
    segs.sort((s, t) => s.c - t.c || s.a - t.a || s.ri - t.ri || s.i - t.i)
    // 같은 좌표(0.5px — perEdge 는 NEAR 안의 거의 같은 선도) 묶음 → 구간이 1px 넘게 겹치는 선분끼리 클러스터
    const same = o.perEdge ? NEAR : EPS
    let k = 0
    while (k < segs.length) {
      let j = k
      while (j + 1 < segs.length && segs[j + 1].c - segs[k].c <= same) j++
      const line = segs.slice(k, j + 1).sort((s, t) => s.a - t.a || s.ri - t.ri)
      k = j + 1
      let cl = []
      let end = -Infinity
      const flush = () => { if (cl.length > 1 && spread(cl, horiz, routes, boxes, o)) moved = true; cl = [] }
      for (const s of line) {
        if (s.a >= end - 1) { flush(); end = -Infinity }
        cl.push(s); end = Math.max(end, s.b)
      }
      flush()
    }
  }
  return moved
}

// 선분 s(같은 선 위)의 한 끝에서 길이 꺾여 가는 쪽 — 선에 수직인 축의 부호(+1 · -1), 그 끝이 길의 끝이면 0. low 는 선을 따라 작은 쪽 끝이다
function endTurn(p, s, low, horiz) {
  const u = horiz ? 0 : 1, v = horiz ? 1 : 0
  const atStart = (p[s.i][u] <= p[s.i + 1][u]) === low
  const k = atStart ? s.i : s.i + 1
  const nb = atStart ? s.i - 1 : s.i + 2
  return nb < 0 || nb >= p.length ? 0 : Math.sign(p[nb][v] - p[k][v])
}

// 같은 선에 겹친 두 선분의 레인 순서(D570) — 한쪽 끝에서 먼저 꺾여 나가는 선분은 그 꺾는 쪽에 서야 남의 선분을 가로지르지 않는다. -1 이면 s 가 작은 쪽(위 · 왼쪽)이다.
// 두 끝의 판정이 엇갈리면(어떻게 놓아도 한 번은 건넌다) 0 이고, 그때는 tend 가 정한다
function laneSide(s, t, routes, horiz) {
  const u = horiz ? 0 : 1
  const ps = routes[s.ri].points, pt = routes[t.ri].points
  const span = (p, x) => [Math.min(p[x.i][u], p[x.i + 1][u]), Math.max(p[x.i][u], p[x.i + 1][u])]
  const [sl, sh] = span(ps, s), [tl, th] = span(pt, t)
  const side = (sEnd, tEnd, low) => {
    const ts = endTurn(ps, s, low, horiz), tt = endTurn(pt, t, low, horiz)
    const sInside = low ? sEnd > tEnd + EPS : sEnd < tEnd - EPS
    const tInside = low ? tEnd > sEnd + EPS : tEnd < sEnd - EPS
    if (tInside) return -tt
    if (sInside) return ts
    return Math.sign(ts - tt)
  }
  const lo = side(sl, tl, true), hi = side(sh, th, false)
  return !lo ? hi : !hi || lo === hi ? lo : 0
}

function spread(cl, horiz, routes, boxes, o) {
  // 레인 묶기 — 옛 규칙(조직도)은 출발지나 도착지를 같이 쓰는 엣지를 한 줄기로 묶는다(완전 중복은 따로 선다). perEdge 는 엣지마다 한 레인이다
  const lane = cl.map((_, i) => i)
  const find = (i) => (lane[i] === i ? i : (lane[i] = find(lane[i])))
  for (let i = 0; i < cl.length; i++) for (let j = i + 1; j < cl.length; j++) {
    const a = routes[cl[i].ri].edge, b = routes[cl[j].ri].edge
    if (cl[i].ri === cl[j].ri) { lane[find(j)] = find(i); continue }
    const dup = a.source === b.source && a.target === b.target
    if (!o.perEdge && !dup && (a.source === b.source || a.target === b.target)) lane[find(j)] = find(i)
  }
  const groups = new Map()
  cl.forEach((s, i) => { const r = find(i); if (!groups.has(r)) groups.set(r, []); groups.get(r).push(s) })
  if (groups.size < 2) return false
  // 묶음의 선 — perEdge 는 NEAR 안의 거의 같은 선을 묶으므로 그 가운데, 옛 규칙은 첫 선분의 좌표다(모두 0.5px 안이다)
  const c0 = o.perEdge ? cl.reduce((acc, s) => acc + s.c, 0) / cl.length : cl[0].c
  const ax = horiz ? 1 : 0
  // 레인 순서 — 앞뒤로 이어지는 선분이 가는 쪽(가로 레인이면 위로 가는 것이 위)
  const tend = (s) => {
    const p = routes[s.ri].points
    const prevFar = s.i > 0 ? p[s.i - 1][ax] : p[s.i][ax]
    const nextFar = s.i + 2 < p.length ? p[s.i + 2][ax] : p[s.i + 1][ax]
    return (prevFar - c0) + (nextFar - c0)
  }
  const keyed = [...groups.values()].map((ss) => ({
    ss, fixed: ss.some((s) => s.fixed), t: ss.reduce((acc, s) => acc + tend(s), 0) / ss.length, first: Math.min(...ss.map((s) => s.ri)),
  }))
  keyed.sort((p, q) => (o.perEdge ? laneSide(p.ss[0], q.ss[0], routes, horiz) : 0) || p.t - q.t || p.first - q.first)
  // 레인의 기준 — 제자리 레인(손잡이에 붙은 스텁)이 있으면 그 선, 없으면 묶음의 가운데
  const anchor = keyed.findIndex((q) => q.fixed)
  const base = anchor >= 0 ? keyed[anchor].ss[0].c : c0
  // 통로 폭 — 묶음의 구간과 겹치는 노드 상자 중 이 선의 양쪽에서 가장 가까운 변
  const a = Math.min(...cl.map((s) => s.a)), b = Math.max(...cl.map((s) => s.b))
  let lo = -Infinity, hi = Infinity
  for (const bx of boxes) {
    const [l, t, r, bt] = bx.raw
    const s0 = horiz ? l : t, s1 = horiz ? r : bt
    if (s1 <= a || s0 >= b) continue
    const n0 = horiz ? t : l, n1 = horiz ? bt : r
    if (n1 <= base + EPS) lo = Math.max(lo, n1)
    else if (n0 >= base - EPS) hi = Math.min(hi, n0)
  }
  let room0 = base - (lo + o.clear), room1 = (hi - o.clear) - base
  // perEdge — 손잡이 앞의 세로 레인은 스텁 최소를 남긴다(옛 규칙은 옮긴 뒤 검사에서 되돌렸다)
  if (o.perEdge && !horiz) for (const s of cl) {
    const p = routes[s.ri].points, e = routes[s.ri].edge
    if (s.i === 1) room0 = Math.min(room0, base - (p[0][0] + e.minS))
    if (s.i + 2 === p.length - 1) room1 = Math.min(room1, (p[p.length - 1][0] - e.minT) - base)
  }
  const n = keyed.length
  // 레인 자리 — 가운데(또는 제자리 레인)에서 gp 간격. perEdge 는 한쪽 통로가 모자라면 남는 쪽으로 묶음째 민다. 못 놓으면 null
  const offsets = (gp) => {
    const off = keyed.map((_, i) => (anchor >= 0 ? (i - anchor) * gp : (i - (n - 1) / 2) * gp))
    const under = -Math.min(...off) - room0, over = Math.max(...off) - room1
    if (under <= 0 && over <= 0) return off
    if (!o.perEdge || anchor >= 0 || (under > 0 && over > 0)) return null
    const shift = under > 0 ? under : -over
    if (under > 0 ? over + shift > 0 : under - shift > 0) return null
    return off.map((v) => v + shift)
  }
  // 적용 — 선분 좌표를 옮기면 앞뒤 선분의 끝점이 따라간다(이웃 선분은 직교라 그대로 직교다). 막히면 묶음째 되돌린다 — 옛 규칙은 거기서 그치고,
  // perEdge 는 간격을 한 칸씩 좁혀 다시 놓는다(묶음 하나가 막혀 레인 전부가 한 선에 남지 않게)
  const saved = new Map()
  for (const q of keyed) for (const s of q.ss) if (!saved.has(s.ri)) saved.set(s.ri, routes[s.ri].points.map((p) => p.slice()))
  const bad = () => keyed.some((q) => q.ss.some((s) => {
    const rt = routes[s.ri]
    if (rt.reserved) return false
    const p = rt.points
    const wall = wallsFor(rt.edge, boxes, o)
    for (let i = Math.max(0, s.i - 1); i <= Math.min(p.length - 2, s.i + 1); i++) {
      if (wall.some((w) => hitsRect(p[i], p[i + 1], w))) return true
    }
    // 스텁이 그 엣지의 최소보다 짧아지면 안 된다
    return p[1][0] - p[0][0] < rt.edge.minS - EPS || p[p.length - 1][0] - p[p.length - 2][0] < rt.edge.minT - EPS
  }))
  for (let gap = o.gap; gap >= 3; gap--) {
    const off = offsets(gap)
    if (!off) continue
    keyed.forEach((q, li) => q.ss.forEach((s) => {
      if (s.fixed) return
      const p = routes[s.ri].points
      p[s.i][ax] = base + off[li]
      p[s.i + 1][ax] = base + off[li]
    }))
    if (!bad()) return true
    for (const [ri, pts] of saved) routes[ri].points = pts.map((p) => p.slice())
    if (!o.perEdge) return false
  }
  return false
}

// 길 하나의 축에 나란한 선분들 — { ri, i, horiz, c(선의 좌표), a, b(구간), fixed }. 길이 0 인 선분은 뺀다. 고정은 손잡이 스텁 길이 안의 첫 · 끝 선분과 이미
// 놓인 길(둘레 길)이다 — 더 긴 첫 · 끝 선분은 옮길 때 스텁에서 쪼갠다(untangle)
function lineSegs(rt, ri, o) {
  const p = rt.points
  const out = []
  for (let i = 0; i + 1 < p.length; i++) {
    const horiz = Math.abs(p[i][1] - p[i + 1][1]) < 1e-9
    const u = horiz ? 0 : 1
    const len = Math.abs(p[i][u] - p[i + 1][u])
    if (len < 1e-9) continue
    const end = i === 0 || i === p.length - 2
    out.push({ ri, i, horiz, c: horiz ? p[i][1] : p[i][0], a: Math.min(p[i][u], p[i + 1][u]), b: Math.max(p[i][u], p[i + 1][u]),
      fixed: !!rt.reserved || (end && (!horiz || len <= o.stub + 1)) })
  }
  return out
}

// 첫 · 끝 가로 선분을 손잡이 스텁에서 쪼갠다 — 스텁 끝에 같은 점 둘을 끼워 나머지가 따로 옮겨지게(옮기면 둘 사이가 세로 지그재그가 된다). 쪼갠 뒤 그 선분의 번호
function splitEnd(p, i, o) {
  if (p.length === 2) {
    const [s, t] = p
    p.splice(1, 0, [s[0] + o.stub, s[1]], [s[0] + o.stub, s[1]], [t[0] - o.stub, t[1]], [t[0] - o.stub, t[1]])
    return 2
  }
  if (i === 0) {
    p.splice(1, 0, [p[0][0] + o.stub, p[0][1]], [p[0][0] + o.stub, p[0][1]])
    return 2
  }
  const z = p[p.length - 1]
  p.splice(p.length - 1, 0, [z[0] - o.stub, z[1]], [z[0] - o.stub, z[1]])
  return i
}

// 마지막 손질(perEdge, D570) — 레인 나누기는 묶음마다 따로 벌려, 한 묶음에서 민 선분이 옆 묶음의 선 곁에 놓이기도 한다(훑을 때마다 오가다 멈춘 자리).
// 그래도 NEAR 안에서 2px 넘게 나란히 겹쳐 달리는 두 선분이 남으면 움직일 수 있는 쪽을 가장 가까운 빈 자리로 옮긴다. 빈 자리는 구간이 겹치는 어느 나란한
// 선분(이미 놓인 둘레 길 포함)에서도 NEAR 넘게 떨어지고, 옮긴 뒤 앞뒤 선분이 벽을 지나지 않으며 스텁 최소를 지키는 곳이다. 자리를 직접 고르므로 오가지 않는다.
// 옮길 자리가 없으면 그대로 둔다
const SHIFTS = [5, 10, 15, 20, 25, 30]
function untangle(routes, fixed, boxes, o) {
  const all = [...routes, ...fixed]
  const stuck = new Set()
  const near = (s, c, t) => t.ri !== s.ri && t.horiz === s.horiz && Math.abs(t.c - c) < NEAR + 1e-9 && Math.min(s.b, t.b) - Math.max(s.a, t.a) > 2
  for (let round = 0; round < 60; round++) {
    const segs = all.flatMap((rt, ri) => lineSegs(rt, ri, o))
    const s = segs.find((x) => !x.fixed && !stuck.has(`${x.ri}:${x.c}:${x.a}`) && segs.some((t) => near(x, x.c, t)))
    if (!s) break
    const rt = all[s.ri]
    const saved = rt.points.map((q) => q.slice())
    const p = rt.points
    const i = s.i === 0 || s.i === p.length - 2 ? splitEnd(p, s.i, o) : s.i
    const part = { ...s, i, a: Math.min(p[i][s.horiz ? 0 : 1], p[i + 1][s.horiz ? 0 : 1]), b: Math.max(p[i][s.horiz ? 0 : 1], p[i + 1][s.horiz ? 0 : 1]) }
    const ax = s.horiz ? 1 : 0
    const wall = wallsFor(rt.edge, boxes, o)
    // 먼저 겹친 선의 반대쪽으로, 가까운 자리부터
    const other = segs.find((t) => near(s, s.c, t))
    const first = other.c > s.c ? -1 : 1
    const base = p.map((q) => q.slice())
    let moved = false
    for (const d of SHIFTS.flatMap((v) => [first * v, -first * v])) {
      const c = s.c + d
      if (segs.some((t) => near(part, c, t))) continue
      p[i][ax] = c
      p[i + 1][ax] = c
      let ok = p[1][0] - p[0][0] >= rt.edge.minS - EPS && p[p.length - 1][0] - p[p.length - 2][0] >= rt.edge.minT - EPS
      for (let k = Math.max(0, i - 1); ok && k <= Math.min(p.length - 2, i + 1); k++) if (wall.some((w) => hitsRect(p[k], p[k + 1], w))) ok = false
      if (ok) { moved = true; break }
      base.forEach((q, k) => { p[k] = q.slice() })
    }
    if (!moved) {
      rt.points = saved
      stuck.add(`${s.ri}:${s.c}:${s.a}`)
    }
  }
  // 손잡이끼리 맞닿은 이웃의 길이 0 인 곧은 선은 점 둘 그대로다
  for (const rt of routes) {
    const q = corners(rt.points)
    rt.points = q.length < 2 ? [rt.edge.S.slice(), rt.edge.T.slice()] : q
  }
}

// 짧은 지그재그 — 가운데 선분이 4px 안이고 앞뒤가 평행이면 한쪽 선분을 통째로 다른 쪽 좌표로 옮긴다(막히면 둔다)
function dejog(points, boxes, o, edge) {
  const wall = wallsFor(edge, boxes, o)
  let p = points
  for (let pass = 0; pass < 3; pass++) {
    let changed = false
    for (let i = 1; i + 2 < p.length && !changed; i++) {
      if (Math.hypot(p[i + 1][0] - p[i][0], p[i + 1][1] - p[i][1]) >= 4) continue
      const ax = Math.abs(p[i][1] - p[i + 1][1]) < 1e-9 ? 0 : 1   // 가운데가 가로면 앞뒤는 세로 — x 를 맞춘다
      for (const [move, nb, to] of [[i, i - 1, i + 1], [i + 1, i + 2, i]]) {
        if (nb <= 0 || nb >= p.length - 1) continue                  // 포트는 못 옮긴다
        if (ax === 1 && (nb === 1 || nb === p.length - 2)) continue   // 스텁을 기울이지 않는다
        const q = p.map((v) => v.slice())
        q[move][ax] = q[to][ax]
        q[nb][ax] = q[to][ax]
        const stubOk = q[1][0] - q[0][0] >= edge.minS - EPS && q[q.length - 1][0] - q[q.length - 2][0] >= edge.minT - EPS
        if (stubOk && q.every((_, k) => k + 1 >= q.length || wall.every((w) => !hitsRect(q[k], q[k + 1], w)))) {
          p = corners(q); changed = true; break
        }
      }
    }
    if (!changed) break
  }
  return p
}

// 모서리 반경 — 꺾은선은 벽(clear · tight) 밖이지만 둥근 모서리의 곡선은 꼭짓점에서 안쪽으로 질러 간다(반경 10 이면
// 대각선으로 2.5px). 좁은 벽(2px) 위에서 볼록한 상자 모서리를 감아 돌면 그 곡선이 상자를 스친다(ux05 재평가 — 1.24만 엣지 중
// 한 건). 그 꼭짓점만 반경을 반씩 줄여 곡선이 curveClear 밖에 서게 한다. 넓은 곳의 반경은 그대로다.
// Z 꼴 한 쌍(sJoin)은 그리는 쪽이 S 곡선 하나로 그린다 — S 도 같은 간격으로 재고, 스치면 그 두 꼭짓점에 모서리 반경을 적어(줄일 일이 없어도
// 값을 적는다 — 비워 두면 그리는 쪽이 다시 S 로 그린다) 모서리 둘로 되돌린다. 순서는 roundedPath 와 같다(앞에서부터, S 가 쓴 꼭짓점은 건너뛴다).
// 적은 것이 없으면 null
function cornerRadii(points, boxes, o) {
  let out = null
  const walls = boxes.map((b) => grow(b.raw, o.curveClear))
  const nearOf = (x, y, reach) => walls.filter((w) => w[0] < x + reach && w[2] > x - reach && w[1] < y + reach && w[3] > y - reach)
  const pin = (i, v) => { (out ||= points.map(() => null))[i] = v }
  // 꼭짓점 i 의 모서리 반경 — 스치지 않으면 앞뒤 선분이 허락하는 만큼(full), 스치면 반씩 줄인 값. 꼭짓점이 꺾이지 않으면 null
  const fit = (i) => {
    const [x0, y0] = points[i - 1], [x1, y1] = points[i], [x2, y2] = points[i + 1]
    const l1 = Math.hypot(x1 - x0, y1 - y0), l2 = Math.hypot(x2 - x1, y2 - y1)
    if (!(l1 > 0 && l2 > 0)) return null
    const full = Math.min(o.radius, l1 / 2, l2 / 2)
    const near = nearOf(x1, y1, full)
    const grazes = (rr) => {
      const a = [x1 - ((x1 - x0) / l1) * rr, y1 - ((y1 - y0) / l1) * rr]
      const b = [x1 + ((x2 - x1) / l2) * rr, y1 + ((y2 - y1) / l2) * rr]
      for (let k = 1; k < 16; k++) {
        const t = k / 16, u = 1 - t
        const x = u * u * a[0] + 2 * u * t * x1 + t * t * b[0], y = u * u * a[1] + 2 * u * t * y1 + t * t * b[1]
        if (near.some((w) => inOpen(x, y, w))) return true
      }
      return false
    }
    if (!near.length || !grazes(full)) return { full, rr: full }
    let rr = full / 2
    while (rr > 0.5 && grazes(rr)) rr /= 2
    return { full, rr: rr > 0.5 ? rr : 0 }
  }
  // S 곡선이 상자를 스치는가 — 3차 곡선을 24 걸음으로
  const sGrazes = (i, k) => {
    const [s, c1, c2, e] = sCurve(points, i, k)
    const near = nearOf((s[0] + e[0]) / 2, (s[1] + e[1]) / 2, Math.max(Math.abs(e[0] - s[0]), Math.abs(e[1] - s[1])) / 2 + 1)
    if (!near.length) return false
    for (let n = 1; n < 24; n++) {
      const t = n / 24, u = 1 - t
      const x = u * u * u * s[0] + 3 * u * u * t * c1[0] + 3 * u * t * t * c2[0] + t * t * t * e[0]
      const y = u * u * u * s[1] + 3 * u * u * t * c1[1] + 3 * u * t * t * c2[1] + t * t * t * e[1]
      if (near.some((w) => inOpen(x, y, w))) return true
    }
    return false
  }
  for (let i = 1; i + 1 < points.length; i++) {
    const k = sJoin(points, i, o.radius)
    if (k > 0) {
      if (sGrazes(i, k)) {
        for (const j of [i, i + 1]) { const f = fit(j); pin(j, f ? f.rr : 0) }
      }
      i++
      continue
    }
    const f = fit(i)
    if (f && f.rr < f.full) pin(i, f.rr)
  }
  return out
}

// 승인 알약(22×16)이 앉을 만한 구간의 길이 — 이보다 짧은 끝 스텁에 앉히면 손잡이 · 꺾쇠를 덮는다
const LABEL_ROOM = 48
// 사전식 비교 — 앞 칸부터 처음 다른 칸이 크면 앞선다
const outranks = (k, than) => {
  for (let j = 0; j < k.length; j++) if (k[j] !== than[j]) return k[j] > than[j]
  return false
}

// 게이트 알약 자리 — 구간의 가운데. 고르는 순서: 그 엣지만 쓰는(다른 엣지와 1px 넘게 겹치지 않는) 구간 → 알약이 앉을 만큼 긴 구간 → 손잡이에
// 붙은 첫 · 끝 스텁이 아닌 구간 → 더 긴 구간(같으면 앞). 가로 · 세로 모두 받는다 — 옛 판은 가로만 봐서 짧은 엣지의 알약이 받는 쪽 꺾쇠 위에 앉았다
function labelPoint(rt, all) {
  const p = rt.points
  let best = null, bestKey = null
  for (let i = 0; i + 1 < p.length; i++) {
    const horiz = Math.abs(p[i][1] - p[i + 1][1]) < 1e-9
    if (!horiz && Math.abs(p[i][0] - p[i + 1][0]) > 1e-9) continue
    const ax = horiz ? 0 : 1, cx = horiz ? 1 : 0
    const a = Math.min(p[i][ax], p[i + 1][ax]), b = Math.max(p[i][ax], p[i + 1][ax]), c = p[i][cx]
    const len = b - a
    if (!(len > 0)) continue
    const ex = !all.some((other) => other !== rt && other.points.some((q, k) => k + 1 < other.points.length
      && Math.abs(q[cx] - c) < 1e-9 && Math.abs(other.points[k + 1][cx] - c) < 1e-9
      && Math.min(q[ax], other.points[k + 1][ax]) < b - 1 && Math.max(q[ax], other.points[k + 1][ax]) > a + 1))
    const key = [ex ? 1 : 0, len >= LABEL_ROOM ? 1 : 0, i > 0 && i + 2 < p.length ? 1 : 0, len]
    if (!bestKey || outranks(key, bestKey)) {
      best = horiz ? [(a + b) / 2, c] : [c, (a + b) / 2]
      bestKey = key
    }
  }
  return best || [(p[0][0] + p[p.length - 1][0]) / 2, (p[0][1] + p[p.length - 1][1]) / 2]
}

/** 핸들 두 점 — 소스는 오른쪽 변 가운데 바깥, 타깃은 왼쪽 변 가운데 바깥(핸들 바깥 가장자리). */
export function portsOf(src, dst, opts = ROUTE_DEFAULTS) {
  const out = opts.handleOut ?? ROUTE_DEFAULTS.handleOut
  return { S: [src.x + src.w + out, src.y + src.h / 2], T: [dst.x - out, dst.y + dst.h / 2] }
}

// 진행 방향(오른쪽 0 · 아래 1 · 왼쪽 2 · 위 3)과 꺾임 — 화면 좌표(y 가 아래로)에서 왼쪽으로 꺾으면 -1, 오른쪽이면 1, 곧으면 0
const heading = (p, q) => (Math.abs(q[1] - p[1]) < 1e-9 ? (q[0] > p[0] ? 0 : 2) : (q[1] > p[1] ? 1 : 3))
const turnOf = (d, next) => (next === ((d + 3) & 3) ? -1 : next === ((d + 1) & 3) ? 1 : 0)

/** 같은 점에서 같은 방향으로 출발한 두 직각 꺾은선이 갈라질 때 a 가 b 의 왼쪽(진행 방향 기준)이면 -1, 오른쪽이면 1, 끝까지 같으면 0.
 *  함께 달리는 동안의 꺾임은 둘이 같아 좌우가 그대로라, 갈라지는 자리의 좌우가 출발 자리의 좌우다(D570 — 손잡이 순서) */
export function parting(a, b) {
  let i = 0, j = 0, pa = a[0], pb = b[0], cur = -1
  while (i + 1 < a.length && j + 1 < b.length) {
    const na = a[i + 1], nb = b[j + 1]
    const da = heading(pa, na), db = heading(pb, nb)
    if (da !== db) return cur < 0 ? 0 : Math.sign(turnOf(cur, da) - turnOf(cur, db))
    const la = Math.abs(na[0] - pa[0]) + Math.abs(na[1] - pa[1])
    const lb = Math.abs(nb[0] - pb[0]) + Math.abs(nb[1] - pb[1])
    cur = da
    if (Math.abs(la - lb) <= EPS) { pa = na; pb = nb; i++; j++; continue }
    // 짧은 쪽이 먼저 꺾인다 — 다른 쪽은 곧게 간다
    if (la < lb) return i + 2 < a.length ? turnOf(da, heading(na, a[i + 2])) : 0
    return j + 2 < b.length ? -turnOf(da, heading(nb, b[j + 2])) : 0
  }
  return 0
}

// 한 변의 손잡이 자리 n 개 — 변 가운데를 중심으로 portPitch 간격, 위 · 아래 portInset 안에 다 들지 않으면 그 띠에 고르게 좁힌다(0.5px 격자)
function portSlots(card, n, o) {
  const pitch = Math.max(0, Math.min(o.portPitch, (card.h - 2 * o.portInset) / (n - 1)))
  const mid = card.y + card.h / 2
  return Array.from({ length: n }, (_, i) => Math.round((mid + (i - (n - 1) / 2) * pitch) * 2) / 2)
}

// 카드 변마다 그 변을 쓰는 엣지에 손잡이 하나씩(D570) — 소스의 오른쪽 변은 나가는 엣지, 타깃의 왼쪽 변은 들어오는 엣지. 순서는 가운데 손잡이로 찾은 길에서
// 정한다(parting): 오른쪽 변은 오른쪽으로 나가므로 왼쪽이 위이고, 왼쪽 변은 길을 거꾸로 걸으면 왼쪽으로 나가므로 왼쪽이 아래다. 끝까지 같은 길(같은 두 카드의
// 엣지 여럿)은 다른 끝의 높이 · 입력 순서로 위부터 — 두 변이 같은 순서라 평행한 두 선이 꼬이지 않는다. 좁은 이웃(tight)이 쓰는 변은 나누지 않는다 — 손잡이
// 바깥끼리 스텁 둘보다 가깝고 두 카드가 위아래로 겹치는(옆 칸에 붙인) 이웃은 그 틈에서 두 끝의 높이가 같아야 곧은 선이고, 따로 나누면 틈 안에서 갈고리가 진다.
// 위아래로 떨어진 카드는 틈에서 세로로 오가면 되므로 틈이 스텁 최소 둘보다 좁을 때만 같은 사정이다. 돌려주는 값은 엣지 id → { S, T }
function spreadPorts(routes, byId, o) {
  const sides = new Map()
  const side = (id) => { if (!sides.has(id)) sides.set(id, { out: [], in: [] }); return sides.get(id) }
  for (const rt of routes) {
    const e = rt.edge
    side(e.source).out.push({ e, pts: rt.points, far: e.T[1] })
    side(e.target).in.push({ e, pts: rt.points.slice().reverse(), far: e.S[1] })
  }
  const ports = new Map(routes.map((rt) => [rt.edge.id, { S: rt.edge.S.slice(), T: rt.edge.T.slice() }]))
  const tight = ({ e }) => {
    const d = e.T[0] - e.S[0]
    if (d < 0 || d >= 2 * o.stub + 1) return false
    const s = byId.get(e.source), t = byId.get(e.target)
    return d < 2 * o.minStub || (s.y < t.y + t.h && t.y < s.y + s.h)
  }
  for (const [id, { out, in: into }] of sides) {
    for (const [list, sign, end] of [[out, 1, 'S'], [into, -1, 'T']]) {
      if (list.length < 2 || list.some(tight)) continue
      list.sort((a, b) => sign * parting(a.pts, b.pts) || a.far - b.far || a.e.idx - b.e.idx)
      const ys = portSlots(byId.get(id), list.length, o)
      list.forEach(({ e }, i) => { ports.get(e.id)[end][1] = ys[i] })
    }
  }
  return ports
}

// 끝점이 rects 에 있는 엣지 — 손잡이는 변 가운데(portsOf)
function liveEdges(rects, edges, o) {
  const byId = new Map()
  rects.forEach((n) => byId.set(n.id, n))
  const live = []
  edges.forEach((e, idx) => {
    const s = byId.get(e.source), t = byId.get(e.target)
    if (!s || !t) return
    live.push({ id: e.id, source: e.source, target: e.target, loop: !!e.loop, idx, ...portsOf(s, t, o) })
  })
  return { live, byId }
}

// 엣지 전부의 A* — 짧은 정방향부터, 루프는 마지막에(같으면 입력 순서). 엣지에 물러설 손잡이(alt)가 있으면 제 손잡이로 길이 없을 때 그것으로 한 번 더 찾는다
// (나눈 손잡이가 좁은 틈에서 막히면 가운데로). 둘 다 없으면 폴백. 돌려주는 값은 찾은 순서의 경로들이다
function search(live, boxes, o) {
  const tries = live.map((e) => [e, ...(e.alt ? [{ ...e, ...e.alt }] : [])].map((v) => ({ ...v, ...cramp(v, boxes, o) })))
  const G = buildGrid(boxes, tries.flat(), o)
  const span = (e) => Math.abs(e.T[0] - e.S[0]) + Math.abs(e.T[1] - e.S[1])
  const order = tries.slice().sort(([a], [b]) => (a.loop ? 1 : 0) - (b.loop ? 1 : 0) || span(a) - span(b) || a.idx - b.idx)
  const ctx = { used: new Map(), through: new Map(), stubs: new Map() }
  // perEdge — 모든 손잡이의 스텁(손잡이에서 stub 길이)은 그 엣지의 몫이다. 먼저 적어 두면 남의 엣지는 그 선분을 따라 달릴 때 크게(stubRun), 가로지를 때
  // 교차 값을 치른다 — 마주 보는 카드의 같은 높이 손잡이로 드는 길이 이 카드의 스텁 위를 몇 px 겹쳐 지나던 자리다(D570)
  if (o.perEdge) for (const [e] of tries) for (const [x0, x1, y] of [[e.S[0], e.S[0] + o.stub, e.S[1]], [e.T[0] - o.stub, e.T[0], e.T[1]]]) {
    const iy = indexOf(G.Y, y), i0 = indexOf(G.X, x0), i1 = indexOf(G.X, x1)
    if (iy < 0 || i0 < 0 || i1 <= i0) continue
    const chain = Array.from({ length: i1 - i0 + 1 }, (_, k) => (i0 + k) * G.NY + iy)
    record(G, e, chain, ctx)
    for (let k = 0; k + 1 < chain.length; k++) {
      const key = segKey(chain[k], true)
      if (!ctx.stubs.has(key)) ctx.stubs.set(key, [])
      ctx.stubs.get(key).push(e)
    }
  }
  const routes = []
  for (const vs of order) {
    let rt = null
    for (const e of vs) {
      const gp = astar(G, e, o, ctx)
      if (!gp) continue
      record(G, e, gp, ctx)
      const pts = corners(gp.map((pi) => [G.px[pi], G.py[pi]]))
      // 핸들끼리 맞닿은 이웃(틈 8px — 소스 핸들 바깥이 곧 타깃 핸들 바깥)은 길이 0 인 곧은 선이다
      rt = { edge: e, points: pts.length < 2 ? [e.S.slice(), e.T.slice()] : pts, ok: true }
      break
    }
    const last = vs[vs.length - 1]
    routes.push(rt || { edge: last, points: fallback(last, boxes, o), ok: false })
  }
  return routes
}

/**
 * 엣지 전부를 한 번에 — 짧은 정방향부터, 루프는 마지막에(같으면 입력 순서). 반환은 id → { points, ok, label }.
 * rects: [{ id, x, y, w, h, foot?, footW? }] · edges: [{ id, source, target, loop? }] — 끝점이 rects 에 없는 엣지는 건너뛴다.
 * ok=false 는 길을 못 찾아 폴백한 경로다(노드끼리 겹친 배치).
 * perEdge(캔버스, D570) — 가운데 손잡이로 한 번 찾은 길로 변마다 손잡이를 나눈 뒤(spreadPorts) 그 손잡이로 다시 찾는다. 레인은 엣지마다다.
 */
export function routeAll(rects, edges, opts = {}) {
  const o = { ...ROUTE_DEFAULTS, ...opts }
  const { live, byId } = liveEdges(rects, edges, o)
  const out = Object.create(null)
  if (!live.length) return out
  const boxes = makeBoxes(rects, o)
  let routes = search(live, boxes, o)
  if (o.perEdge) {
    const ports = spreadPorts(routes, byId, o)
    routes = search(live.map((e) => ({ ...e, ...ports.get(e.id), alt: { S: e.S, T: e.T } })), boxes, o)
  }
  // 레인을 벌리려면 가운데 선분이 있어야 한다 — 곧은 선(점 둘)은 스텁 끝에 길이 0 인 세로 선분을 끼워 다섯 구간으로 편다.
  // 가운데가 옮겨지면 그 세로 선분이 늘어나 직교가 유지되고, 안 옮겨지면 corners 가 다시 접는다
  // perEdge 는 긴 첫 · 끝 구간도 그렇게 편다 — 손잡이 앞 스텁만 제자리이고 나머지는 레인으로 옮길 수 있다(남의 손잡이 높이로 달리는 선과 겹치지 않게)
  for (const rt of routes) {
    const p = rt.points
    const long = (a, b) => Math.abs(a[1] - b[1]) < 1e-9 && Math.abs(b[0] - a[0]) > 2 * o.stub + 1
    if (p.length === 2 && long(p[0], p[1]) && p[1][0] > p[0][0]) {
      const ax = p[0][0] + o.stub, bx = p[1][0] - o.stub, y = p[0][1]
      rt.points = [p[0], [ax, y], [ax, y], [bx, y], [bx, y], p[1]]
    } else if (o.perEdge && p.length > 2) {
      const head = long(p[0], p[1]) ? [p[0], [p[0][0] + o.stub, p[0][1]], [p[0][0] + o.stub, p[0][1]]] : [p[0]]
      const n = p.length
      const tail = long(p[n - 2], p[n - 1]) ? [[p[n - 1][0] - o.stub, p[n - 1][1]], [p[n - 1][0] - o.stub, p[n - 1][1]], p[n - 1]] : [p[n - 1]]
      rt.points = [...head, ...p.slice(1, n - 1), ...tail]
    }
  }
  // perEdge — 한 번 벌린 레인이 옆 선과 새로 붙을 수 있다(옮긴 선분이 다른 묶음의 선 곁으로 간다). 옮긴 것이 없을 때까지 다시 훑는다(많아야 네 번).
  // 이미 놓인 길(reserved — 둘레 길)은 움직이지 않는 선으로 같이 넣는다 — 그 선 위를 달리는 라우터 길이 비켜난다
  const fixed = o.perEdge ? (o.reserved || []).map((g, k) => ({ edge: { id: `reserved:${k}`, source: null, target: null }, points: g.points.map((q) => q.slice()), reserved: true })) : []
  const lanes = [...routes, ...fixed]
  for (let k = 0; k < (o.perEdge ? 4 : 1); k++) if (!nudge(lanes, boxes, o)) break
  for (const rt of routes) {
    const p = corners(rt.points)
    rt.points = p.length < 2 ? [rt.edge.S.slice(), rt.edge.T.slice()] : dejog(p, boxes, o, rt.edge)
  }
  if (o.perEdge) untangle(routes, fixed, boxes, o)
  for (const rt of routes) {
    const radii = cornerRadii(rt.points, boxes, o)
    out[rt.edge.id] = radii ? { points: rt.points, ok: rt.ok, label: labelPoint(rt, routes), radii } : { points: rt.points, ok: rt.ok, label: labelPoint(rt, routes) }
  }
  return out
}
