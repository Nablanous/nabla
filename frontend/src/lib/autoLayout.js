// 자동 배치(D641) — 층 배열(Sugiyama 꼴)의 순수 계산이다. import 가 없다.
//
// graph.js 의 layerPositions 가 층(computeLayers 의 longest-path — 루프 판정은 loopEdgeIndices 그대로, 불변식 4)과 정방향 엣지를 넘기고, 이 모듈은
// 위상(루프 · 진입 · 도달성)을 다시 판정하지 않는다. 받은 층과 엣지만으로 네 걸음을 한다.
//   1. 층을 건너뛰는 엣지마다 사이 층에 더미 점을 넣어 순서 매김에 참여시킨다(긴 엣지가 지나갈 자리를 남긴다).
//   2. 층 안의 순서 — 이웃 평균(barycenter) 훑기를 아래 · 위로 번갈아 돌며 교차 수를 직접 세어 가장 적은 순서를 남기고, 이웃 맞바꿈(transpose)으로 더 줄인다.
//   3. 세로 자리 — 모든 층이 반 줄 단위의 같은 격자를 쓰고, 노드 · 더미를 이웃의 중앙값에 맞추되(곧은 엣지) 층 안의 간격을 지킨다(가중 등위 회귀, PAV).
//      더미도 칸을 차지해 긴 엣지가 지나갈 빈 줄이 남는다. 감독자 · 리더처럼 갈래가 많은 노드는 갈래 가운데에 선다.
//   4. 너비 막기 — 층이 많으면 연결이 거의 없는 층 사이에서 끊어 줄(band)을 아래로 내린다. 방향은 늘 왼쪽 → 오른쪽이다(손잡이가 왼쪽 입력 · 오른쪽 출력이라
//      줄을 뒤집지 않는다).
// 엣지가 하나도 없는 노드(정방향 이웃 없음)는 층 배열에서 빼어 맨 아래 격자 줄에 적힌 순서로 놓는다.
//
// 결정론: 무작위 · 시계를 쓰지 않는다. 같은 입력은 같은 좌표다. 엣지의 적힌 순서와는 무관하다(같은 두 노드 사이 엣지는 하나로 묶어 무게로 센다).
// 노드의 적힌 순서는 같은 점수의 이웃끼리 위 · 아래를 가르는 데만 쓴다(같은 자리의 갈래는 적힌 순서대로 위에서 아래 — D552 §7).
// 반복에는 상한이 있다(LAYOUT_LIMITS) — 편집 중에도 불리므로 큰 그래프에서 상한이 실제로 걸리는지 stats 로 알린다.

export const LAYOUT_LIMITS = Object.freeze({
  sweeps: 24,        // 순서 훑기(아래 한 번 · 위 한 번이 각각 하나)
  stall: 4,          // 이만큼 연속으로 교차가 안 줄면 훑기를 멈춘다
  transpose: 8,      // 맞바꿈 차례(층 전체를 한 번 도는 것이 하나)
  align: 8,          // 세로 맞춤 차례(아래 · 위 한 번씩이 하나)
  dummies: 1500,     // 더미 점 상한 — 넘으면 짧은 엣지부터 넣고 나머지 긴 엣지는 순서 매김에서 뺀다
  work: 60000,       // 맞바꿈이 견주는 이웃 쌍의 총수 상한(시계가 아니라 일의 양으로 끊는다 — 같은 입력은 같은 결과)
  sweepWork: 150000, // 훑기 수 × 고른 층 그래프의 엣지 수 상한 — 큰 그래프는 훑기를 줄인다(최소 4)
  bands: 16,         // 접힌 줄 수의 상한
})

// 세로 맞춤에서 더미의 무게 — 긴 엣지가 곧게 가도록 카드보다 세게 당긴다
const DUMMY_PULL = 8
// 이웃이 없는 쪽으로 맞출 때의 무게 — 지금 자리에 머물려는 약한 힘
const STAY = 1e-3

/**
 * @param {Array} ids 노드 id(적힌 순서, 겹침 없음)
 * @param {Object} layer id → 층 번호(computeLayers)
 * @param {Array} edges 정방향 엣지 [from, to](같은 쌍이 여럿일 수 있다)
 * @param {Object} geo { layerStep, layerGap, rowStepFor, rowStepLoose, cardH, grid, origin, bandGap, foldMin, bandMin, foldCut, aspect }
 * @param {Array} back 되돌림(루프) 엣지 [from, to] — 끊을 자리를 셀 때만 쓴다(판정은 부른 쪽의 loopEdgeIndices)
 * @returns {{ pos: Map, bands: number, perBand: number, stats: Object }} pos 는 id → { x, y }(카드 왼쪽 위)
 */
export function layeredLayout(ids, layer, edges, geo, back = []) {
  const n = ids.length
  const stats = { vertices: n, dummies: 0, skipped: 0, sweeps: 0, transposes: 0, crossings: 0, foldWork: 0, capped: [] }
  const out = { pos: new Map(), bands: 0, perBand: 0, stats }
  if (!n) return out
  const index = new Map(ids.map((id, i) => [id, i]))

  // 같은 두 노드 사이 엣지는 하나로 묶고 무게로 센다 — 엣지의 적힌 순서와 무관한 결과
  const weight = new Map()
  for (const [a, b] of edges) {
    const u = index.get(a), v = index.get(b)
    if (u === undefined || v === undefined || u === v || !(layer[a] < layer[b])) continue
    const key = u * n + v
    weight.set(key, (weight.get(key) || 0) + 1)
  }
  /** @type {Array<{ u: number, v: number, w: number, rank?: number }>} */
  const pairs = [...weight.entries()].map(([key, w]) => ({ u: Math.floor(key / n), v: key % n, w }))
    .sort((p, q) => p.u - q.u || p.v - q.v)
  pairs.forEach((p, rank) => { p.rank = rank })

  // 정방향 이웃이 없는 노드는 층 배열에서 뺀다 — 맨 아래 격자 줄에 놓는다
  const linked = new Uint8Array(n)
  for (const p of pairs) { linked[p.u] = 1; linked[p.v] = 1 }
  const loose = []
  for (let i = 0; i < n; i++) if (!linked[i]) loose.push(i)

  // ── 1. 더미 점을 넣은 고른 층 그래프 ──
  const lay = []          // 꼭짓점 → 층
  const dummy = []        // 꼭짓점 → 더미인가
  const tie = []          // 꼭짓점 → 같은 점수에서 위 · 아래를 가르는 열쇠(진짜 노드는 적힌 순서, 더미는 그 엣지의 차례)
  for (let i = 0; i < n; i++) { lay.push(linked[i] ? layer[ids[i]] : -1); dummy.push(false); tie.push(i) }
  const up = []           // 꼭짓점 → [[위 층 이웃, 무게]]
  const down = []         // 꼭짓점 → [[아래 층 이웃, 무게]]
  for (let i = 0; i < n; i++) { up.push([]); down.push([]) }
  const link = (a, b, w) => { down[a].push([b, w]); up[b].push([a, w]) }
  // 짧은 엣지부터 더미를 받는다 — 상한을 넘으면 긴 엣지가 순서 매김에서 빠진다(같은 길이는 노드 차례)
  const bySpan = [...pairs].sort((p, q) => (lay[p.v] - lay[p.u]) - (lay[q.v] - lay[q.u]) || p.rank - q.rank)
  let budget = LAYOUT_LIMITS.dummies
  for (const p of bySpan) {
    const span = lay[p.v] - lay[p.u]
    if (span === 1) { link(p.u, p.v, p.w); continue }
    if (span - 1 > budget) { stats.skipped += 1; continue }
    budget -= span - 1
    let prev = p.u
    for (let l = lay[p.u] + 1; l < lay[p.v]; l++) {
      const d = lay.length
      lay.push(l); dummy.push(true); tie.push(n + p.rank); up.push([]); down.push([])
      link(prev, d, p.w)
      prev = d
    }
    link(prev, p.v, p.w)
    stats.dummies += span - 1
  }
  if (stats.skipped) stats.capped.push('dummies')

  // 층마다 꼭짓점 — 처음 순서는 적힌 순서(더미는 엣지 차례)
  let depth = 0
  for (let v = 0; v < lay.length; v++) if (lay[v] >= 0) depth = Math.max(depth, lay[v] + 1)
  let layers = Array.from({ length: depth }, () => [])
  for (let v = 0; v < lay.length; v++) if (lay[v] >= 0) layers[lay[v]].push(v)
  layers.forEach((arr) => arr.sort((a, b) => tie[a] - tie[b]))
  const at = new Float64Array(lay.length)   // 꼭짓점 → 층 안의 자리
  const seat = (ls) => ls.forEach((arr) => arr.forEach((v, i) => { at[v] = i }))

  // ── 2. 층 안의 순서 ──
  const crossingsBetween = (k) => {
    // 층 k → k+1 의 엣지끼리 건너는 수(무게 곱) — 출발 자리 · 도착 자리로 정렬한 뒤 도착 자리의 뒤집힘을 펜윅 나무로 센다
    const segs = []
    for (const a of layers[k]) for (const [b, w] of down[a]) segs.push([at[a], at[b], w])
    if (segs.length < 2) return 0
    segs.sort((p, q) => p[0] - q[0] || p[1] - q[1])
    const size = layers[k + 1].length
    const tree = new Float64Array(size + 1)
    let total = 0, seen = 0
    for (const [, b, w] of segs) {
      // 앞서 넣은 것 가운데 도착 자리가 b 보다 큰 무게의 합
      let le = 0
      for (let i = b + 1; i > 0; i -= i & -i) le += tree[i]
      total += w * (seen - le)
      seen += w
      for (let i = b + 1; i <= size; i += i & -i) tree[i] += w
    }
    return total
  }
  const crossings = () => {
    let c = 0
    for (let k = 0; k + 1 < depth; k++) c += crossingsBetween(k)
    return c
  }
  const sortBy = (k, nbrs, middle = false) => {
    const arr = layers[k]
    const score = new Map()
    for (const v of arr) {
      let s = 0, w = 0
      for (const [u, ww] of nbrs[v]) { s += at[u] * ww; w += ww }
      // 이웃이 없는 꼭짓점은 지금 자리에 머문다
      score.set(v, w ? s / w : at[v])
    }
    arr.sort((a, b) => score.get(a) - score.get(b) || at[a] - at[b])
    if (middle) {
      // 처음 순서에서 점수가 같은 무리 — 긴 엣지(더미)는 무리의 가운데로 간다. 갈래 둘 사이를 지나는 건너뛰기가 한가운데를 곧게 간다(갈래 · 합류의 가운데 줄)
      for (let i = 0; i < arr.length;) {
        let j = i
        while (j + 1 < arr.length && score.get(arr[j + 1]) === score.get(arr[i])) j++
        if (j > i) {
          const group = arr.slice(i, j + 1)
          const real = group.filter((v) => !dummy[v]), skip = group.filter((v) => dummy[v])
          const cut = Math.floor(real.length / 2)
          arr.splice(i, group.length, ...real.slice(0, cut), ...skip, ...real.slice(cut))
        }
        i = j + 1
      }
    }
    arr.forEach((v, i) => { at[v] = i })
  }
  // 맞바꿈 — 이웃한 둘을 바꿔 두 층과의 교차가 실제로 줄 때만 바꾼다
  const pairCross = (a, b, nbrs) => {
    // a 가 b 위에 있을 때 a 의 엣지와 b 의 엣지가 건너는 수 — 이웃 자리 목록을 정렬해 둘씩 센다
    const pa = nbrs[a].map(([u, w]) => [at[u], w]).sort((p, q) => p[0] - q[0])
    const pb = nbrs[b].map(([u, w]) => [at[u], w]).sort((p, q) => p[0] - q[0])
    let total = 0, j = 0, below = 0
    for (const [x, w] of pa) {
      while (j < pb.length && pb[j][0] < x) { below += pb[j][1]; j++ }
      total += w * below
    }
    return total
  }
  let work = 0
  const transpose = () => {
    for (let t = 0; t < LAYOUT_LIMITS.transpose; t++) {
      let improved = false
      stats.transposes += 1
      for (let k = 0; k < depth; k++) {
        const arr = layers[k]
        for (let i = 0; i + 1 < arr.length; i++) {
          if (++work > LAYOUT_LIMITS.work) { if (!stats.capped.includes('work')) stats.capped.push('work'); return }
          const a = arr[i], b = arr[i + 1]
          if (pairCross(b, a, up) + pairCross(b, a, down) < pairCross(a, b, up) + pairCross(a, b, down)) {
            arr[i] = b; arr[i + 1] = a
            at[a] = i + 1; at[b] = i
            improved = true
          }
        }
      }
      if (!improved) return
    }
    if (!stats.capped.includes('transpose')) stats.capped.push('transpose')
  }
  let properEdges = 0
  for (const nb of down) properEdges += nb.length
  const sweepCap = Math.min(LAYOUT_LIMITS.sweeps, Math.max(4, Math.floor(LAYOUT_LIMITS.sweepWork / Math.max(1, properEdges))))
  // 한 시작 순서에서 — 아래 · 위 훑기를 번갈아 하고 훑기마다 맞바꿈을 한 뒤 교차 수를 센다. 가장 적은 순서를 남긴다(같으면 먼저 것)
  const descend = (start) => {
    layers = start.map((arr) => arr.slice())
    seat(layers)
    transpose()
    let keep = layers.map((arr) => arr.slice())
    let fewest = crossings()
    let stall = 0
    for (let s = 0; s < sweepCap && fewest > 0; s++) {
      stats.sweeps += 1
      if (s % 2 === 0) for (let k = depth - 2; k >= 0; k--) sortBy(k, down)
      else for (let k = 1; k < depth; k++) sortBy(k, up)
      transpose()
      const c = crossings()
      if (c < fewest) { fewest = c; keep = layers.map((arr) => arr.slice()); stall = 0 }
      else if (++stall >= LAYOUT_LIMITS.stall) break
      if (s === sweepCap - 1 && !stats.capped.includes('sweeps')) stats.capped.push('sweeps')
    }
    return { keep, fewest }
  }
  // 시작 순서 둘 — (1) 적힌 순서에서 아래로 한 번 훑은 것, (2) 0 층부터 깊이 우선으로 처음 닿은 차례(dot 의 처음 순서). 같은 교차면 (1)
  seat(layers)
  for (let k = 1; k < depth; k++) sortBy(k, up, true)
  const first = layers.map((arr) => arr.slice())
  const visit = new Int32Array(lay.length).fill(-1)
  let tick = 0
  const dfs = (root) => {
    const stack = [root]
    while (stack.length) {
      const v = stack.pop()
      if (visit[v] >= 0) continue
      visit[v] = tick++
      const next = [...down[v]].sort((p, q) => tie[p[0]] - tie[q[0]])
      for (let i = next.length - 1; i >= 0; i--) if (visit[next[i][0]] < 0) stack.push(next[i][0])
    }
  }
  for (const v of (layers[0] || []).slice().sort((a, b) => tie[a] - tie[b])) dfs(v)
  const second = layers.map((arr) => arr.slice().sort((a, b) => visit[a] - visit[b] || tie[a] - tie[b]))
  let pick = descend(first)
  if (pick.fewest > 0) {
    const other = descend(second)
    if (other.fewest < pick.fewest) pick = other
  }
  layers = pick.keep
  seat(layers)
  stats.crossings = crossings()

  // ── 3. 세로 자리 — 반 줄 단위(정수 h)의 칸 ──
  // 모든 층이 같은 줄 격자를 나눠 쓴다(곡선이 곧고 라우터가 줄 사이 통로를 곧게 쓴다). 층 안에서 이웃한 카드는 두 칸(= 줄 걸음) 이상, 카드와 더미 · 더미끼리는
  // 한 칸 이상 떨어진다 — 더미의 칸은 긴 엣지가 지나갈 빈 자리다(라우터가 그 줄을 곧게 쓴다). 반 칸은 갈래 둘의 한가운데 같은 자리다(D552 §7 의 가운데 정렬).
  // 줄 걸음은 가장 붐비는 층의 카드 수가 정한다(rowStepFor — 갈래 둘이면 300). 더미는 세지 않는다
  let crowd = 1
  for (const arr of layers) crowd = Math.max(crowd, arr.filter((v) => !dummy[v]).length)
  const rowStep = geo.rowStepFor(crowd)
  const halfStep = rowStep / 2
  const gap = (a, b) => (dummy[a] || dummy[b] ? 1 : 2)
  const h = new Float64Array(lay.length)
  for (const arr of layers) {
    let o = 0
    arr.forEach((v, i) => { if (i) o += gap(arr[i - 1], v); h[v] = o })
    for (const v of arr) h[v] -= o / 2
  }
  // 층 하나를 원하는 칸에 가장 가깝게(가중 제곱 오차) 놓되 간격을 지킨다 — z_i = h_i - o_i 가 줄지 않게 하는 등위 회귀(PAV). round 면 칸을 정수로 맞춘다
  // (z 가 줄지 않으면 반올림한 z 도 줄지 않으므로 간격이 그대로 지켜진다)
  const place = (arr, want, wt, round) => {
    const off = new Float64Array(arr.length)
    for (let i = 1; i < arr.length; i++) off[i] = off[i - 1] + gap(arr[i - 1], arr[i])
    const blocks = []   // [무게 합, 무게 · 값 합, 시작, 끝]
    for (let i = 0; i < arr.length; i++) {
      blocks.push([wt[i], wt[i] * (want[i] - off[i]), i, i])
      while (blocks.length > 1) {
        const b = blocks[blocks.length - 1], a = blocks[blocks.length - 2]
        if (a[1] / a[0] <= b[1] / b[0]) break
        blocks.splice(blocks.length - 2, 2, [a[0] + b[0], a[1] + b[1], a[2], b[3]])
      }
    }
    for (const [w, s, i0, i1] of blocks) {
      const z = round ? Math.round(s / w) : s / w
      for (let i = i0; i <= i1; i++) h[arr[i]] = z + off[i]
    }
  }
  const median = (vals) => {
    vals.sort((a, b) => a - b)
    const m = vals.length >> 1
    return vals.length % 2 ? vals[m] : (vals[m - 1] + vals[m]) / 2
  }
  // 이웃의 중앙값으로 — 이웃이 없으면 지금 칸에 머문다. 더미는 세게 당겨 긴 엣지가 곧게 간다
  const alignLayer = (k, nbrs) => {
    const arr = layers[k]
    const want = [], wt = []
    for (const v of arr) {
      const vals = []
      for (const [u, w] of nbrs[v]) for (let r = 0; r < w; r++) vals.push(h[u])
      if (vals.length) { want.push(median(vals)); wt.push(dummy[v] ? DUMMY_PULL : 1) }
      else { want.push(h[v]); wt.push(STAY) }
    }
    place(arr, want, wt, false)
  }
  // 위 · 아래 맞춤을 번갈아 — 마지막은 앞 층(들어오는 엣지)에 맞춘다(흐름형 · 패리티형 말뭉치에서 교차가 가장 적었다)
  for (let r = 0; r < LAYOUT_LIMITS.align; r++) {
    for (let k = depth - 2; k >= 0; k--) alignLayer(k, down)
    for (let k = 1; k < depth; k++) alignLayer(k, up)
  }
  for (const arr of layers) place(arr, arr.map((v) => h[v]), arr.map(() => 1), true)
  const rows = layers

  // ── 4. 너비 막기 — 연결이 거의 없는 층 사이에서만 끊어 줄을 아래로 ──
  // 끊긴 자리를 지나는 연결은 앞 줄 끝에서 다음 줄 처음으로 길게 돌아간다. 그런 연결이 여럿이면 서로 엇갈려 접기 전보다 읽기 어렵다(흐름형 말뭉치로 쟀다) —
  // 그래서 층 k-1 | k 사이를 지나는 연결(정방향 · 되돌림을 따로, 같은 두 노드의 같은 방향은 하나로 센다)이 geo.foldCut 이하인 자리에서만 끊는다. 그런 자리가
  // 없으면 한 줄이다.
  const cut = new Int32Array(depth + 1)
  const spanned = new Set()
  const cross = (a, b, loop) => {
    if (lay[a] < 0 || lay[b] < 0 || lay[a] === lay[b]) return
    // 같은 두 노드의 정방향 · 되돌림은 따로 센다 — 끊긴 자리를 되돌림이 넘으면 둘레 길이 줄 사이를 거슬러 올라 돌아가는 엣지와 엇갈린다
    const key = (Math.min(a, b) * n + Math.max(a, b)) * 2 + (loop ? 1 : 0)
    if (spanned.has(key)) return
    spanned.add(key)
    for (let k = Math.min(lay[a], lay[b]) + 1; k <= Math.max(lay[a], lay[b]); k++) cut[k] += 1
  }
  for (const p of pairs) cross(p.u, p.v, false)
  for (const [a, b] of back) { const u = index.get(a), v = index.get(b); if (u !== undefined && v !== undefined) cross(u, v, true) }
  const extent = (from, to) => {
    let top = Infinity, bottom = -Infinity
    for (let k = from; k < to; k++) for (const v of rows[k]) { top = Math.min(top, h[v]); bottom = Math.max(bottom, h[v]) }
    return { top, bottom }
  }
  const bandsFor = (ends) => {
    const out = []
    let from = 0
    for (const to of ends) {
      const { top, bottom } = extent(from, to)
      out.push({ from, to, top, height: Math.round((bottom - top) * halfStep) + geo.cardH })
      from = to
    }
    return out
  }
  const shape = (bs) => {
    const width = Math.max(...bs.map((b) => b.to - b.from)) * geo.layerStep - geo.layerGap
    const height = bs.reduce((s, x) => s + x.height, 0) + (bs.length - 1) * geo.bandGap
    return Math.abs(Math.log(width / height / geo.aspect))
  }
  let ends = depth ? [depth] : []
  if (depth > geo.foldMin) {
    // 줄 수마다 끊을 자리를 고른다(줄 길이가 고르게, 한 줄은 bandMin 층 이상). 그다음 노드 무리의 가로세로 비가 목표 비에 가장 가까운 줄 수를 고른다(같으면
    // 줄이 적은 쪽)
    const stops = [0]
    for (let k = geo.bandMin; k <= depth - geo.bandMin; k++) if (cut[k] <= geo.foldCut) stops.push(k)
    stops.push(depth)
    let bestScore = shape(bandsFor(ends))
    // 줄 수 b 마다 끊을 자리를 고른다 — j 번째 끊김은 고른 나눔의 자리(j · 층 수 / b)에 가장 가까운 후보다(같으면 앞 것). 앞 끊김에서 bandMin 층 이상,
    // 뒤에 남은 줄마다 bandMin 층이 남게 고른다. 후보는 정렬돼 있어 이분 탐색이고, 일의 양은 줄 수마다 (끊김 수 × log 후보 수)다 — 옛 판의 제곱 비용
    // (1,000 단계 사슬에서 6,700만 번)을 없앴다(D641 교차 검토 1차)
    const maxBands = Math.min(LAYOUT_LIMITS.bands, Math.floor(depth / geo.bandMin))
    const firstAtLeast = (v) => {
      let lo = 0, hi = stops.length
      while (lo < hi) { const m = (lo + hi) >> 1; stats.foldWork += 1; if (stops[m] < v) lo = m + 1; else hi = m }
      return lo
    }
    for (let b = 2; b <= maxBands; b++) {
      const picked = []
      let prev = 0
      for (let j = 1; j < b && picked.length === j - 1; j++) {
        const lo = prev + geo.bandMin, hi = depth - (b - j) * geo.bandMin
        const target = (j * depth) / b
        const i = firstAtLeast(target)
        let best = -1
        for (const k of [i - 1, i]) {
          stats.foldWork += 1
          const s = stops[k]
          if (s === undefined || s < lo || s > hi) continue
          if (best < 0 || Math.abs(s - target) < Math.abs(best - target)) best = s
        }
        // 가장 가까운 둘이 범위 밖이면 범위 안의 끝 후보(lo 이상 첫째 · hi 이하 마지막) 가운데 가까운 것
        if (best < 0) {
          const first = stops[firstAtLeast(lo)], lastIn = stops[firstAtLeast(hi + 1) - 1]
          for (const s of [first, lastIn]) if (s !== undefined && s >= lo && s <= hi && (best < 0 || Math.abs(s - target) < Math.abs(best - target))) best = s
        }
        if (best < 0) break
        picked.push(best)
        prev = best
      }
      if (picked.length !== b - 1 || depth - prev < geo.bandMin) continue
      picked.push(depth)
      const score = shape(bandsFor(picked))
      if (score < bestScore - 1e-9) { bestScore = score; ends = picked }
    }
  }
  const bands = bandsFor(ends)
  let y0 = 0
  for (const band of bands) {
    for (let k = band.from; k < band.to; k++) {
      for (const v of rows[k]) {
        if (v >= n) continue
        out.pos.set(ids[v], { x: (k - band.from) * geo.layerStep + geo.origin, y: Math.round((h[v] - band.top) * halfStep) + y0 + geo.origin })
      }
    }
    y0 += Math.ceil((band.height + geo.bandGap) / geo.grid) * geo.grid
  }
  const per = bands.length ? Math.max(...bands.map((b) => b.to - b.from)) : 0
  // 정방향 이웃이 없는 노드 — 맨 아래 격자 줄, 적힌 순서로 왼쪽 → 오른쪽 · 위 → 아래
  if (loose.length) {
    const cols = Math.max(1, Math.min(loose.length, bands.length ? per : Math.ceil(Math.sqrt(loose.length / 2))))
    loose.forEach((v, i) => {
      out.pos.set(ids[v], { x: (i % cols) * geo.layerStep + geo.origin, y: y0 + Math.floor(i / cols) * geo.rowStepLoose + geo.origin })
    })
  }
  out.bands = bands.length + (loose.length ? 1 : 0)
  out.perBand = per
  return out
}
