import { openStudioTeam } from './studio.js'
// ux05-canvas-edges — 캔버스의 엣지가 노드를 지나지 않고(노드를 끈 뒤에도), 노드 위 클릭은 노드가 받으며, 종류마다
// 점선 · 부채 표지 · 화살촉이 지켜지는가, 승인 알약이 선 위에 서고 run 이 지나도 카드 크기와 경로가 변하지 않는가(ui-overhaul §8.1 ~ §8.3).
// 실모델은 부르지 않는다(끝의 run 시험만 Run 을 누르고 mock 에서만 돈다). 팀은 API 로 심고 afterEach 에서 걷는다.
// 격리 mock 인스턴스에서 돈다(마스터 플랜 §7.2) — NABLA_API_URL 을 빼면 픽스처 팀이 상주에 생긴다.
//
// 좌표는 전부 흐름 좌표다: 노드는 `.react-flow__node` 의 translate, 경로 표본은 `getPointAtLength` — 둘 다 뷰포트 변환 안이라
// 확대 비율과 무관하다. 상자는 graph.js 의 nodeRect 와 같다 — 232×64 카드 하나이고 글 · 칩 · 상태 알약이 전부 카드 안이라 바깥에 붙는 것이 없다.
// 그려진 카드의 크기가 그 상자와 같은지는 geometry 가 DOM 에서 따로 잰다(crossings 가 어긋남을 알린다).
import { readFileSync } from 'node:fs'
import { test, expect } from './nablaTest.js'
import { removeTeam } from './cleanup.js'
import { INSPECTOR } from './selectors.js'
import { nodeRect, NODE_W, NODE_H, EDGE_RADIUS } from '../src/lib/graph.js'
import { openAgentTeams } from './agentHub.js'
import { pickTab } from './frame.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const MOCK = process.env.NABLA_MOCK_E2E === '1'
const T = { mode: 'relay', payload: 'full' }
const created = []

const agent = (id, extra = {}) => ({ id, agent_ref: 'claude', role_prompt: `be ${id}`, role: { title: id }, ...extra })

function seed(prefix, nodes, edges, final) {
  const id = prefix + Math.random().toString(36).slice(2, 8)
  return {
    meta: { id, name: `Routing ${id}`, version: 1, status: 'draft' },
    graph: { nodes, edges, parallel_groups: [], final_output: final },
    policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
  }
}

// 그림 #4 — Research → Synthesis 가 Verification 을 건너뛴다(옛 캔버스는 활이 Verification 위를 지났다)
const pictureFour = () => seed('rt_fig4_',
  [agent('research', { role: { title: 'Research' } }), agent('verification', { role: { title: 'Verification' } }),
    agent('synthesis', { role: { title: 'Synthesis' } })],
  [{ from: 'research', to: 'verification', transfer: T }, { from: 'research', to: 'synthesis', transfer: T },
    { from: 'verification', to: 'synthesis', transfer: T }],
  'synthesis')

// 9노드 22엣지 — 옛 출하 프리셋 gauntlet_loop 의 위상(출하 프리셋은 2026-10-11 에 걷혔다). 시험 전용 그래프 코퍼스
// tests/fixtures/graphs/ 에서 읽는다 — 파일마다 그래프 모양만 옮긴 최소 팀 문서(raw 모델 · 자리표시 지시문, 지금 검증기로 오류 · 경고 0)라
// 메타만 바꿔 그대로 저장한다(옛 판이 프리셋을 그대로 저장하던 것과 같다). agentRef 를 주면 노드마다 모델 대신 그 로스터 에이전트를 단다
// (API 가족이면 기억 · 도구 수가 카드 안에 든다 — 옛 판은 캡션 아래 Model · Memory · Tools 칩 줄이 붙어 라우터가 그 줄까지 피해야 했다).
// 코퍼스가 칸을 덜 들고 오면(지시문 · 모델 · 인계 없음) 저장에 필요한 만큼만 채우고, 걷힌 자산을 가리킬 수 있는 영혼 · 루브릭 · 스킬은
// 지운다 — 그림의 기하와 무관하다.
function gauntlet(agentRef = null) {
  const doc = JSON.parse(readFileSync(new URL('../../tests/fixtures/graphs/gauntlet_loop.json', import.meta.url), 'utf8'))
  const g = doc.graph || doc
  const id = 'rt_gauntlet_' + Math.random().toString(36).slice(2, 8)
  const nodes = g.nodes.map(({ soul, rubric, skills, agent_skills, role_file, ...n }) => {
    if (n.kind && n.kind !== 'agent') return n
    const { model, ...rest } = n
    const who = agentRef ? { agent_ref: agentRef } : model ? { model } : { agent_ref: rest.agent_ref || 'claude' }
    return { ...rest, ...who, role_prompt: n.role_prompt || `be ${n.id}` }
  })
  const edges = (g.edges || []).map((e) => ({ ...e, transfer: e.transfer || T }))
  return {
    meta: { id, name: `Routing ${id}`, version: 1, status: 'draft' },
    graph: { ...g, nodes, edges, parallel_groups: g.parallel_groups || [] },
    policy: doc.policy || { max_parallel: 3, on_node_failure: 'abort', retry_per_node: 0 },
  }
}

// 종류 넷 + 두 층을 건너뛰는 게이트 엣지
const kinds = () => seed('rt_kinds_',
  [agent('planner', { output_contract: 'structured_json', output_schema: { subtasks: 'list' } }),
    agent('worker', { is_template: true }),
    agent('checker', { output_contract: 'structured_json', output_schema: { verdict: 'pass|fail' } }),
    agent('writer')],
  [{ from: 'planner', to: 'worker', spawn: { from_field: 'subtasks', max_instances: 3 }, transfer: T },
    { from: 'worker', to: 'checker', transfer: T },
    { from: 'checker', to: 'writer', condition: "output.verdict == 'pass'", transfer: T },
    { from: 'checker', to: 'planner', condition: "output.verdict != 'pass'", max_iterations: 2, transfer: T },
    { from: 'planner', to: 'writer', approval: true, transfer: T }],
  'writer')

// 짧은 Z 꼴 둘 — 두 층 사이에서 높이가 20(격자 한 칸) 어긋난 이웃이라 가운데 선분이 반경의 두 배(32)보다 짧다. 라우터가 꺾임 둘 대신
// S 곡선 하나(C)로 그리는 자리(§8.2)이고, 아래로 20 · 위로 20 이 하나씩이다. 곡선의 모양 검사(curveFaults)가 빈 입력으로 지나가지 않게 하는 대조군이다
const sJoins = () => seed('rt_sjoin_',
  [agent('a', { position: { x: 40, y: 40 } }), agent('b', { position: { x: 360, y: 60 } }), agent('c', { position: { x: 680, y: 40 } })],
  [{ from: 'a', to: 'b', transfer: T }, { from: 'b', to: 'c', transfer: T }],
  'c')

async function open(page, request, team) {
  const mk = await request.post(`${API}/api/structures`, { data: team })
  expect(mk.ok(), await mk.text()).toBeTruthy()
  created.push(team.meta.id)
  await page.goto('/')
  await openAgentTeams(page)
  await openStudioTeam(page, { label: team.meta.name })
  await expect(page.locator('.react-flow__node')).toHaveCount(team.graph.nodes.length, { timeout: 10000 })
  await expect(page.locator('.react-flow__edge')).toHaveCount(team.graph.edges.length)
}

// 흐름 좌표의 노드(자리 · **그려진** 카드 크기) · 엣지 경로 표본(4px 간격). 보이는 캔버스 하나만 본다 — 탭은 언마운트되지 않아
// 숨은 탭의 캔버스가 DOM 에 남아 있다. 카드 크기는 노드의 첫 자식(BlockTile 의 카드 틀)의 offset 크기다 — 변환 밖의 레이아웃 값이라 확대 비율과 무관하고,
// 카드 바깥에 따로 붙는 캡션은 없다(글 · 칩 · 상태 알약이 전부 카드 안이다)
async function geometry(page) {
  return page.evaluate(() => {
    const flow = [...document.querySelectorAll('.react-flow')].find((el) => el.offsetParent !== null && el.getBoundingClientRect().width > 0)
    const nodes = [...flow.querySelectorAll('.react-flow__node')].map((el) => {
      const m = /translate\(\s*([-\d.]+)px,\s*([-\d.]+)px\)/.exec(el.style.transform)
      const card = el.firstElementChild
      return { id: el.getAttribute('data-id'), position: { x: Number(m[1]), y: Number(m[2]) },
        size: { w: card.offsetWidth, h: card.offsetHeight } }
    })
    const edges = [...flow.querySelectorAll('.react-flow__edge')].map((g) => {
      const path = g.querySelector('path.react-flow__edge-path')
      const L = path.getTotalLength()
      const pts = []
      for (let s = 0; s <= L; s += 4) { const p = path.getPointAtLength(s); pts.push([p.x, p.y]) }
      const end = path.getPointAtLength(L)
      return { id: (g.getAttribute('data-testid') || '').replace('rf__edge-', ''), d: path.getAttribute('d'),
        kind: path.getAttribute('data-kind'), routed: path.getAttribute('data-routed'), shape: path.getAttribute('data-shape'), pts, end: [end.x, end.y] }
    })
    return { nodes, edges }
  })
}

// 노드 상자 — 라우터와 같은 nodeRect(232×64 하나). 카드 바깥에 붙는 것이 없어 상자는 하나다. 그려진 카드가 이 크기가 아니면 crossings 가 알린다
const boxOf = (n) => {
  const r = nodeRect(n)
  return [r.x, r.y, r.x + r.w, r.y + r.h]
}
// 1px 안으로 줄인 상자의 안쪽 — 선이 상자 변에 닿는 것(안티앨리어싱)은 지나는 것이 아니다
const inside = ([x, y], [l, t, r, b]) => x > l + 1 && x < r - 1 && y > t + 1 && y < b - 1

// 남의 노드 상자 안에 든 표본 — 엣지 번호로 구조의 from/to 를 찾는다. 그려진 카드 크기가 라우터의 상자(NODE_W × NODE_H)와 다른 노드도 함께 알린다 —
// 카드는 자라는데 상자가 그대로면 아래 침범 검사가 거짓 초록이 된다(옛 판에서 캡션 꼬리를 빠뜨렸던 자리)
function crossings(team, geo) {
  const byId = Object.fromEntries(geo.nodes.map((n) => [n.id, n]))
  const out = []
  for (const n of geo.nodes) {
    if (n.size.w !== NODE_W || n.size.h !== NODE_H) out.push(`${n.id} is drawn ${n.size.w}x${n.size.h} — the router assumes ${NODE_W}x${NODE_H}`)
  }
  for (const e of geo.edges) {
    const se = team.graph.edges[Number(e.id.slice(1))]
    for (const n of geo.nodes) {
      if (n.id === se.from || n.id === se.to) continue
      const hit = e.pts.find((p) => inside(p, boxOf(n)))
      if (hit) out.push(`${e.id} ${se.from}->${se.to} crosses ${n.id} at ${hit.map(Math.round)}`)
    }
    // 경로 첫 점은 소스 카드의 변이다(D552 — 손잡이는 쉴 때 보이지 않아 선이 카드 테두리에서 나간다): 정방향 곡선 · 라우터 길은 오른쪽 변이고 높이는
    // 위 · 아래 변에서 8px 안의 띠(한 변을 여럿이 쓰면 엣지마다 나뉜다, D570), 루프의 둘레 길은 위 · 아래 변이고 다리는 왼쪽 · 오른쪽 변에서 24px 안이다
    // (한 변에 다리가 여럿이면 나뉘어 선다)
    const s = byId[se.from]
    const r = nodeRect(s)
    const [x0, y0] = e.pts[0]
    const ok = e.shape === 'lane'
      ? x0 >= r.x + 24 - 0.5 && x0 <= r.x + r.w - 24 + 0.5 && (Math.abs(y0 - r.y) < 1 || Math.abs(y0 - (r.y + r.h)) < 1)
      : Math.abs(x0 - (r.x + r.w)) <= 1 && y0 >= r.y + 8 - 1 && y0 <= r.y + r.h - 8 + 1
    if (!ok) out.push(`${e.id} (${e.shape}) starts at ${e.pts[0].map(Math.round)} — not on the card edge of ${se.from}`)
  }
  return out
}

// 팀 문서에 적은 자리가 그대로 그려졌는가 — 겹치거나 틈이 8px 보다 좁은 저장 좌표는 옛 112px 타일 시절의 좌표로 읽혀 팀을 열 때 자동 배치로 바뀐다
// (shownPositions · adoptLayout). 좌표를 손으로 놓는 시험이 옛 좌표를 쓰면 의도한 배치가 아니라 자동 배치를 재는 빈 시험이 된다 — 그 일이 실제로 있었다
const drawnAsStored = (team, geo) => team.graph.nodes.filter((s) => s.position).flatMap((s) => {
  const n = geo.nodes.find((q) => q.id === s.id)
  return n.position.x === s.position.x && n.position.y === s.position.y ? [] : [`${s.id} stored ${s.position.x},${s.position.y} drawn ${n.position.x},${n.position.y}`]
})

// 경로 `d` 의 곡선 — M · L · Q 와 S-join 의 C 뿐이어야 한다(ui-overhaul §8.2). S-join 은 짧은 Z 꼴 하나를 베지어 하나로 그린 것이라 첫 조절점이 들어오는
// 곧은 구간 위(시작점과 같은 가로 · 세로 선)에, 둘째 조절점이 나가는 곧은 구간 위(끝점과 같은 선)에 서서 양 끝의 접선이 곧은 구간을 따르고, 두 구간은
// 같은 방향이며 가운데(두 조절점 사이)는 그것과 직교한다. 거기에 짧다 — 가운데는 반경의 두 배(32)보다 짧고 곡선은 두 꺾임에서 반경(16) 안쪽에서만
// 시작 · 끝난다(edgeRouting.sJoin 의 정의). 이 길이 조건이 없으면 xyflow 의 기본 베지어(두 조절점이 시작 · 끝 높이를 지키며 중간 x 에 서는 C)도
// 같은 모양이라 통과한다 — 시험이 지키려는 "엣지는 베지어가 아니다" 가 비게 된다. 그 밖의 베지어(다른 명령 · 모양이 다른 C)는 결함이다
function curveFaults(d) {
  const faults = []
  const toks = d.match(/[A-Za-z]|-?\d*\.?\d+(?:e[-+]?\d+)?/g) || []
  const ARITY = { M: 2, L: 2, Q: 4, C: 6 }
  const same = (a, b) => Math.abs(a - b) < 1e-6
  const dist = (ax, ay, bx, by) => Math.hypot(bx - ax, by - ay)
  let cur = null
  for (let i = 0; i < toks.length;) {
    const cmd = toks[i++]
    const n = ARITY[cmd]
    if (!n) { faults.push(`unexpected command ${cmd}`); break }
    const v = toks.slice(i, i + n).map(Number)
    i += n
    if (v.length < n || v.some((x) => !Number.isFinite(x))) { faults.push(`${cmd} is cut short`); break }
    if (cmd === 'C') {
      const [c1x, c1y, c2x, c2y, ex, ey] = v
      const [sx, sy] = cur
      // 가로 구간이면 y 가 같고 세로 구간이면 x 가 같다 — 구간 방향은 부호 있는 길이(0 이면 구간이 아니다)
      const run = (ax, ay, bx, by) => (same(ay, by) && !same(ax, bx) ? { axis: 'h', dir: Math.sign(bx - ax) } : same(ax, bx) && !same(ay, by) ? { axis: 'v', dir: Math.sign(by - ay) } : null)
      const into = run(sx, sy, c1x, c1y), out = run(c2x, c2y, ex, ey)
      const jog = into && (into.axis === 'h' ? same(c1x, c2x) && !same(c1y, c2y) : same(c1y, c2y) && !same(c1x, c2x))
      const short = dist(c1x, c1y, c2x, c2y) < 2 * EDGE_RADIUS && dist(sx, sy, c1x, c1y) <= EDGE_RADIUS + 1e-6 && dist(c2x, c2y, ex, ey) <= EDGE_RADIUS + 1e-6
      if (!into || !out || into.axis !== out.axis || into.dir !== out.dir || !jog || !short) faults.push(`C ${v.join(' ')} from ${sx} ${sy} is not an S-join`)
    }
    cur = v.slice(-2)
  }
  return faults
}

// 모양마다의 경로 `d`(D552) — curve 는 3차 베지어 하나이고 두 조절점이 끝점과 같은 높이 · 가로 거리의 가운데에 선다(양 끝을 가로로 나가고 들어온다),
// lane(루프의 둘레 길)은 직각 꺾은선에 둥근 모서리(M · L · Q)뿐이다. route(사이 카드를 피하는 라우터 길)는 위의 curveFaults 그대로다
function shapeFaults(e) {
  if (e.shape === 'route') return curveFaults(e.d)
  const toks = e.d.match(/[A-Za-z]|-?\d*\.?\d+(?:e[-+]?\d+)?/g) || []
  if (e.shape === 'curve') {
    const [m, x0, y0, c, x1, y1, x2, y2, x3, y3, ...rest] = toks
    const n = [x0, y0, x1, y1, x2, y2, x3, y3].map(Number)
    if (m !== 'M' || c !== 'C' || rest.length || n.some((v) => !Number.isFinite(v))) return [`not one cubic: ${e.d}`]
    const flat = Math.abs(n[3] - n[1]) < 1e-6 && Math.abs(n[5] - n[7]) < 1e-6 && Math.abs(n[2] - n[4]) < 1e-6
    return flat ? [] : [`the cubic does not leave and enter level: ${e.d}`]
  }
  if (e.shape === 'lane') return toks.filter((t) => /[A-Za-z]/.test(t) && !['M', 'L', 'Q'].includes(t)).map((t) => `${t} in a lane`)
  return [`unknown shape ${e.shape}`]
}

test.describe('ux05 canvas routing', () => {
  test.afterEach(async ({ request }) => {
    for (const id of created.splice(0)) await removeTeam(request, id)
  })

  test('routed edges stay off the other nodes', async ({ page, request }) => {
    // 셋째는 API 가족(deepseek-v4-flash)으로 채운 gauntlet — 기억 · 도구 수가 카드 안에 들어 노드 상자가 그대로다(평가 경고 W1 — 옛 판은 캡션 아래 칩 줄이 붙었다).
    // 넷째는 짧은 Z 꼴 둘이다 — 곡선 검사의 대조군
    for (const team of [pictureFour(), gauntlet(), gauntlet('deepseek-v4-flash'), sJoins()]) {
      await open(page, request, team)
      if (team.graph.nodes[0].agent_ref === 'deepseek-v4-flash') await expect(page.getByTestId('api-ports')).toHaveCount(team.graph.nodes.length)
      const geo = await geometry(page)
      expect(crossings(team, geo)).toEqual([])
      // 모양마다 경로 명령이 맞다 — 곡선은 베지어 하나, 둘레 길은 M · L · Q, 라우터 길은 M · L · Q · S-join C
      expect(geo.edges.flatMap((e) => shapeFaults(e).map((f) => `${e.id}: ${f}`)), 'shapes').toEqual([])
      if (team.meta.id.startsWith('rt_sjoin_')) {
        // 높이가 20 어긋난 이웃끼리는 곡선 하나다(옛 캔버스의 S-join 자리)
        expect(drawnAsStored(team, geo)).toEqual([])
        expect(geo.edges.filter((e) => e.shape !== 'curve' || (e.d.match(/C/g) || []).length !== 1).map((e) => e.id), 'each neighbour edge is one curve').toEqual([])
      }
      expect(geo.edges.filter((e) => e.routed !== '1').map((e) => e.id)).toEqual([])
    }
  })

  test('after dragging a node the edges route around it', async ({ page, request }) => {
    // 시험에만 계측을 넣는다. 처음과 끝에 두 함수가 실제로 불려야 끄는 도중의 0회가 의미 있다.
    await page.route(/\/src\/lib\/edgeRouting\.js(?:\?.*)?$/, async (route) => {
      const response = await route.fetch()
      const body = (await response.text()).replace(/function (buildGrid|astar)\([^)]*\)\s*\{/g,
        '$& window.routingCalls.$1++')
      await route.fulfill({ response, body })
    })
    await page.addInitScript(() => { window.routingCalls = { buildGrid: 0, astar: 0 } })
    const team = pictureFour()
    await open(page, request, team)
    const tile = page.locator('.react-flow__node').filter({ hasText: 'Verification' }).first()
    const initial = await geometry(page)
    const before = initial.nodes.find((n) => n.id === 'verification').position
    const counts = () => page.evaluate(() => window.routingCalls)
    const baseline = await counts()
    expect(baseline.buildGrid).toBeGreaterThan(0)
    expect(baseline.astar).toBeGreaterThan(0)
    const box = await tile.boundingBox()
    // 카드 아래쪽을 잡고 위로 네 걸음 — 건너뛰는 선이 지나던 통로로 노드를 밀어 넣는다
    await page.mouse.move(box.x + box.width / 2, box.y + box.height * 0.8)
    await page.mouse.down()
    for (let k = 1; k <= 4; k++) await page.mouse.move(box.x + box.width / 2, box.y + box.height * 0.8 - 20 * k, { steps: 3 })
    await expect.poll(async () => (await geometry(page)).edges.filter(e => e.shape === 'fallback').map(e => e.id).sort()).toEqual(['e0', 'e2'])
    expect((await geometry(page)).edges.find(e => e.id === 'e1').d).toEqual(initial.edges.find(e => e.id === 'e1').d)
    expect(await counts()).toEqual(baseline)
    await page.mouse.up()
    await expect.poll(async () => (await counts()).astar).toBeGreaterThan(baseline.astar)
    expect((await counts()).buildGrid).toBeGreaterThan(baseline.buildGrid)
    await expect.poll(async () => (await geometry(page)).edges.every(e => e.routed === '1')).toBe(true)
    await expect.poll(async () => (await geometry(page)).nodes.find((n) => n.id === 'verification').position.y).toBeLessThan(before.y - 30)
    const geo = await geometry(page)
    expect(crossings(team, geo)).toEqual([])
    expect(geo.edges.filter((e) => e.routed !== '1').map((e) => e.id)).toEqual([])
  })

  test('neighbors 8 and 9px apart keep every edge routed', async ({ page, request }) => {
    // 격자 스냅 20 · 카드 232 라 옆 칸(240 떨어진 자리)에 붙이면 틈이 8px 다. 이웃끼리의 엣지는 핸들끼리 맞닿아 길이 0 인 곧은 선이고
    // 화면의 끝점 맞추기가 그것을 폴백으로 바꾸던 자리(ux05 재평가 — data-routed 를 보는 테스트가 없었다). 좌표는 카드 크기에서 센다 —
    // 옛 112px 타일의 좌표(152 + 틈 …)를 쓰면 카드끼리 겹쳐 자동 배치로 바뀌고 이 시험은 이웃을 재지 못한다(drawnAsStored 가 그것을 막는다)
    for (const gap of [8, 9]) {
      const at = (x) => ({ position: { x, y: 40 } })
      const team = seed(`rt_gap${gap}_`,
        [agent('a', at(40)), agent('b', at(40 + NODE_W + gap)), agent('c', at(40 + 2 * (NODE_W + gap)))],
        [{ from: 'a', to: 'b', transfer: T }, { from: 'b', to: 'c', transfer: T }, { from: 'a', to: 'c', transfer: T },
          { from: 'c', to: 'a', max_iterations: 2, transfer: T }],
        'c')
      await open(page, request, team)
      const geo = await geometry(page)
      expect(drawnAsStored(team, geo), `gap ${gap}`).toEqual([])
      const [a, b] = ['a', 'b'].map((id) => geo.nodes.find((n) => n.id === id).position)
      expect(b.x - (a.x + NODE_W), `gap ${gap} is the drawn gap`).toBe(gap)
      expect(geo.edges.map((e) => `${e.id}:${e.routed}`).sort(), `gap ${gap}`).toEqual(['e0:1', 'e1:1', 'e2:1', 'e3:1'])
      expect(crossings(team, geo), `gap ${gap}`).toEqual([])
    }
    // 높이가 어긋난 이웃(틈 8px) 사이의 평행 엣지 셋 — 레인으로 갈라진 점열의 첫 스텁이 2px 뒤로 접혀 끝점 맞추기가 거절하던
    // 자리(ux05 재확인의 r26b)
    const team = seed('rt_gap8_par_',
      [agent('a', { position: { x: 40, y: 20 } }), agent('b', { position: { x: 40 + NODE_W + 8, y: 40 } })],
      [{ from: 'a', to: 'b', transfer: T }, { from: 'a', to: 'b', transfer: T }, { from: 'a', to: 'b', transfer: T }],
      'b')
    await open(page, request, team)
    const geo = await geometry(page)
    expect(drawnAsStored(team, geo), 'parallel').toEqual([])
    expect(geo.edges.map((e) => `${e.id}:${e.routed}`).sort(), 'parallel').toEqual(['e0:1', 'e1:1', 'e2:1'])
    expect(crossings(team, geo), 'parallel').toEqual([])
    expect(geo.edges.flatMap((e) => shapeFaults(e).map((f) => `${e.id}: ${f}`)), 'parallel shapes').toEqual([])
  })

  test('a node next to an edge takes the click', async ({ page, request }) => {
    // 20px 틈 — a→c 의 세로 구간이 b 의 왼쪽 변 4px 옆을 지나 24px 클릭 띠가 b 의 가장자리에 겹친다
    const step = NODE_W + 20
    const team = seed('rt_click_',
      [agent('a', { position: { x: 40, y: 40 } }), agent('b', { position: { x: 40 + step, y: 40 } }), agent('c', { position: { x: 40 + 2 * step, y: 40 } })],
      [{ from: 'a', to: 'b', transfer: T }, { from: 'b', to: 'c', transfer: T }, { from: 'a', to: 'c', transfer: T }],
      'c')
    await open(page, request, team)
    const geo = await geometry(page)
    expect(drawnAsStored(team, geo)).toEqual([])
    const b = geo.nodes.find((n) => n.id === 'b').position
    const ac = geo.edges.find((e) => e.id === 'e2')
    // 핸들(카드 가운데 높이 b.y + 32 — 누름 영역이 24px 라 b.y + 20 ~ 44 는 핸들의 몫이다)을 피한 높이에서, b 의 변 12px 안을 지나는 표본 하나
    const near = ac.pts.find(([x, y]) => x > b.x - 12 && x < b.x && y > b.y + 8 && y < b.y + 18)
    expect(near, 'a→c 가 b 의 변 옆을 지나야 이 검사가 뜻이 있다').toBeTruthy()
    const tileBox = await page.locator('.react-flow__node[data-id="b"]').boundingBox()
    const zoom = tileBox.width / nodeRect({ id: 'b', position: b }).w
    await page.mouse.click(tileBox.x + 3 * zoom, tileBox.y + (near[1] - b.y) * zoom)
    const inspector = page.locator(INSPECTOR)
    await expect(inspector.getByRole('textbox', { name: 'Role title', exact: true })).toBeVisible()
    await expect(inspector.getByLabel('Requires human approval')).toHaveCount(0)
  })

  test('edge kinds keep their dash, arrowhead and spawn fan', async ({ page, request }) => {
    const team = kinds()
    await open(page, request, team)
    // 화살촉은 marker 의 속성으로 화면 크기를 셈한다 — xyflow 의 arrow 기호는 viewBox 20 안의 5×8 꺾쇠라 높이 = markerHeight × 8/20,
    // 획 = 기호의 strokeWidth × markerWidth/20(user 단위일 때). 기본 strokeWidth 단위면 선 굵기에 곱해져 화면 값이 아니다.
    // spawn 은 꺾쇠(marker)가 없고 같은 엣지 무리 안의 부채 표지(`edge-fan`)가 끝을 그린다 — 부채가 선 끝점에 서는지도 같이 잰다
    const read = (k) => page.locator(`.react-flow__edge-path[data-kind="${k}"]`).first().evaluate((p) => {
      const id = (p.getAttribute('marker-end') || '').replace(/^url\(['"]?#/, '').replace(/['"]?\)$/, '')
      const mk = id ? document.getElementById(id) : null
      const box = mk ? Number(mk.getAttribute('markerHeight')) : 0
      const fan = p.closest('.react-flow__edge').querySelector('[data-testid="edge-fan"]')
      const end = p.getPointAtLength(p.getTotalLength())
      return {
        dash: p.style.strokeDasharray, width: p.style.strokeWidth, stroke: p.style.stroke, cap: p.style.strokeLinecap, marker: id,
        units: mk?.getAttribute('markerUnits'), arrowH: (box * 8) / 20,
        arrowStroke: mk ? (parseFloat(mk.firstElementChild.style.strokeWidth) * Number(mk.getAttribute('markerWidth'))) / 20 : null,
        end: [end.x, end.y],
        fan: fan && { d: fan.getAttribute('d'), fill: fan.getAttribute('fill'), width: fan.style.strokeWidth, stroke: fan.style.stroke, cap: fan.style.strokeLinecap },
      }
    })
    // 고른 안(ui-overhaul §8.2 · §8.3 → D552): 선은 edge 토큰 1px 한 색이다(루프도). 점선은 둘 — branch 의 1.5px 진주(`0 6`: 길이 0 의 대시 + 둥근 끝)와
    // loop 의 잔 점선(`2 3`). relay · spawn 은 실선. 끝은 열린 꺾쇠 7(획 1)이고 spawn 만 꺾쇠 대신 부채 표지다
    const want = {
      relay: { dash: '', width: 1, stroke: 'var(--color-edge)' },
      branch: { dash: '0 6', width: 1.5, stroke: 'var(--color-edge)' },
      spawn: { dash: '', width: 1, stroke: 'var(--color-edge)' },
      loop: { dash: '2 3', width: 1, stroke: 'var(--color-edge)' },
    }
    const norm = (v) => (v || '').replace(/px/g, '').split(/[\s,]+/).filter(Boolean).join(' ')
    for (const [k, w] of Object.entries(want)) {
      const got = await read(k)
      expect(norm(got.dash), k).toBe(w.dash)
      expect(parseFloat(got.width), k).toBe(w.width)
      expect(got.stroke, k).toBe(w.stroke)
      expect(got.cap, k).toBe('round')                 // 둥근 끝 — 길이 0 의 대시가 점이 되려면 있어야 한다
      if (k === 'spawn') continue
      expect(got.marker, k).toContain('type=arrow&')   // 열린 꺾쇠(arrow) — 닫힌 삼각(arrowclosed)이 아니다
      expect(got.units, k).toBe('userSpaceOnUse')
      expect(got.arrowH, k).toBeCloseTo(7, 5)          // 꺾쇠 높이 7px
      expect(got.arrowStroke, k).toBeCloseTo(1, 5)     // 꺾쇠 획 1px
      expect(got.fan, `${k} has no fan`).toBeNull()
    }
    // spawn — 꺾쇠 없이 끝점 5px 앞에서 세 갈래로 벌어지는 부채(가운데 갈래는 선 자체). 두 갈래는 끝점에서 위 · 아래로 같은 폭(3.5 — 꺾쇠의 반높이)만큼 벌어진다
    const spawn = await read('spawn')
    expect(spawn.marker, 'spawn has no arrowhead').toBe('')
    expect(spawn.fan, 'spawn draws a fan mark').toBeTruthy()
    expect(spawn.fan.fill).toBe('none')
    expect(parseFloat(spawn.fan.width)).toBe(1)
    expect(spawn.fan.stroke).toBe('var(--color-edge)')
    expect(spawn.fan.cap).toBe('round')
    const f = spawn.fan.d.match(/-?[\d.]+/g).map(Number)   // M x0 y0 L x1 y1 M x2 y2 L x3 y3
    expect(f).toHaveLength(8)
    const [ex, ey] = spawn.end
    const near = (got, want) => expect(Math.abs(got - want), `fan ${spawn.fan.d} vs end ${ex},${ey}`).toBeLessThan(0.1)
    near(f[0], ex - 5); near(f[2], ex); near(f[4], ex - 5); near(f[6], ex)   // 시작은 끝 5px 앞, 끝은 선의 끝점
    near(f[1], ey); near(f[5], ey)                                           // 두 갈래가 나뉘는 점은 선 위
    near(f[3], ey - 3.5); near(f[7], ey + 3.5)
    await expect(page.getByTestId('edge-fan')).toHaveCount(1)   // 이 팀의 spawn 은 하나뿐이다
  })

  test('a dense team gives every edge its own end on a card side and keeps its badges apart', async ({ page, request }) => {
    // 9노드 22엣지 — 옛 캔버스는 assembler 로 드는 일곱이 왼쪽 변 가운데 한 점에서 화살촉을 포갰고, lead 의 여덟이 한 점에서 나가 한 줄기로 달렸으며,
    // 아래 두 retry 알약이 포개졌다(D570 의 그림). 끝점은 흐름 좌표의 경로 첫 점(소스 오른쪽 변) · 끝 점(타깃 왼쪽 변)이다
    const team = gauntlet()
    await open(page, request, team)
    const geo = await geometry(page)
    const sides = {}
    for (const e of geo.edges) {
      if (e.shape === 'lane') continue
      const se = team.graph.edges[Number(e.id.slice(1))]
      ;(sides[`${se.from} out`] ||= []).push(e.pts[0][1])
      ;(sides[`${se.to} in`] ||= []).push(e.end[1])
    }
    const shared = Object.entries(sides).flatMap(([side, ys]) => {
      const sorted = [...ys].sort((a, b) => a - b)
      return sorted.slice(1).flatMap((y, i) => (y - sorted[i] < 3 ? [`${side}: ${sorted[i].toFixed(1)} / ${y.toFixed(1)}`] : []))
    })
    expect(sides['assembler in'], 'seven edges land on the assembler').toHaveLength(7)
    expect(sides['lead out'], 'eight edges leave the lead').toHaveLength(8)
    expect(shared, 'edges on one card side never share an end').toEqual([])
    // 배지 — 루프 알약 · 승인 알약 · 병렬 표지의 화면 상자가 서로 겹치지 않는다
    const boxes = await page.locator('[data-testid="edge-loop-label"]:visible, [data-testid="edge-approval"]:visible, [data-testid="edge-parallel"]:visible')
      .evaluateAll((els) => els.map((el) => { const b = el.getBoundingClientRect(); return [b.left, b.top, b.right, b.bottom] }))
    const hits = boxes.flatMap((a, i) => boxes.slice(i + 1).filter((b) => a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3]).map((b) => `${a} / ${b}`))
    expect(boxes.length, 'the gauntlet carries four retry pills and two parallel marks').toBe(6)
    expect(hits).toEqual([])
  })

  test('hovering a node lights its edges and dims the rest, hovering an edge lights only that edge', async ({ page, request }) => {
    const team = gauntlet()
    await open(page, request, team)
    // 보이는 캔버스의 엣지마다 손이 올라간 표지 — 진한 엣지(edge-related) · 흐린 엣지(edge-muted) · 그 밖
    const marks = () => page.evaluate(() => {
      const flow = [...document.querySelectorAll('.react-flow')].find((el) => el.offsetParent !== null && el.getBoundingClientRect().width > 0)
      return Object.fromEntries([...flow.querySelectorAll('.react-flow__edge')].map((g) => [(g.getAttribute('data-testid') || '').replace('rf__edge-', ''),
        g.classList.contains('edge-related') ? 'related' : g.classList.contains('edge-muted') ? 'muted' : 'plain']))
    })
    const want = (lit) => Object.fromEntries(team.graph.edges.map((_, i) => [`e${i}`, lit.has(`e${i}`) ? 'related' : 'muted']))
    const touching = new Set(team.graph.edges.flatMap((e, i) => (e.from === 'assembler' || e.to === 'assembler' ? [`e${i}`] : [])))
    expect(touching.size, 'seven in, one out and the final critic loop').toBe(9)
    await page.locator('.react-flow__node[data-id="assembler"]').filter({ visible: true }).hover()
    await expect.poll(marks).toEqual(want(touching))
    // 진한 엣지는 엣지 hover 와 같은 굵기, 흐린 엣지는 무리째(선 · 꺾쇠 · 알약) 옅다
    const style = (id, read) => page.locator(`[data-testid="rf__edge-${id}"]`).filter({ visible: true }).evaluate(read)
    const lit = [...touching][0]
    const dim = team.graph.edges.map((_, i) => `e${i}`).find((id) => !touching.has(id))
    expect(await style(lit, (g) => parseFloat(getComputedStyle(g.querySelector('path.react-flow__edge-path')).strokeWidth))).toBeCloseTo(1.75, 5)
    // 흐림은 --dur-fast(120ms) 동안 옅어진다 — 부하가 크면 한 번 읽을 때 아직 중간이다(4조각 전량 실행에서 0.88)
    await expect.poll(() => style(dim, (g) => parseFloat(getComputedStyle(g).opacity))).toBeCloseTo(0.25, 5)
    // 손을 떼면 모두 그대로
    await page.mouse.move(2, 2)
    await expect.poll(marks).toEqual(Object.fromEntries(team.graph.edges.map((_, i) => [`e${i}`, 'plain'])))
    // 엣지 하나에 손을 올리면 그 엣지만 진하다 — assembler → final_critic 의 가운데
    const id = `e${team.graph.edges.findIndex((e) => e.from === 'assembler' && e.to === 'final_critic')}`
    const at = await page.locator(`[data-testid="rf__edge-${id}"] path.react-flow__edge-path`).filter({ visible: true }).evaluate((p) => {
      const q = p.getPointAtLength(p.getTotalLength() / 2)
      const m = p.getScreenCTM()
      return [q.x * m.a + q.y * m.c + m.e, q.x * m.b + q.y * m.d + m.f]
    })
    await page.mouse.move(at[0], at[1], { steps: 4 })
    await expect.poll(marks).toEqual(want(new Set([id])))
  })

  test('hovering an edge thickens it', async ({ page, request }) => {
    // 엣지 하나뿐인 팀 — 가운데를 짚으면 그 엣지에 손이 간다
    const team = seed('rt_hover_', [agent('a'), agent('b')], [{ from: 'a', to: 'b', transfer: T }], 'b')
    await open(page, request, team)
    const path = page.locator('[data-testid="rf__edge-e0"] path.react-flow__edge-path')
    // 경로 가운데의 화면 좌표 — 곧은 a → b
    const mid = await path.evaluate((p) => {
      const q = p.getPointAtLength(p.getTotalLength() / 2)
      const m = p.getScreenCTM()
      return [q.x * m.a + q.y * m.c + m.e, q.x * m.b + q.y * m.d + m.f]
    })
    const width = () => path.evaluate((p) => parseFloat(getComputedStyle(p).strokeWidth))
    await page.mouse.move(mid[0], mid[1] - 60)
    expect(await width()).toBeCloseTo(1, 5)
    await page.mouse.move(mid[0], mid[1], { steps: 4 })
    await expect.poll(width).toBeCloseTo(1.75, 5)   // 인라인 1 을 이기는 hover 굵기(CSS !important — 고른 엣지의 2 와 다르다)
    await page.mouse.move(mid[0], mid[1] - 60, { steps: 4 })
    await expect.poll(width).toBeCloseTo(1, 5)
  })

  test('a gated edge that skips a layer keeps its approval pill on the path', async ({ page, request }) => {
    const team = kinds()
    await open(page, request, team)
    // 승인 알약은 게이트 엣지의 무리(g) 안에 하나 선다 — 옛 글리프 `‖` 는 걷혔다(ui-overhaul §8.2). 이 팀의 게이트는 e4(planner → writer) 하나뿐이다
    await expect(page.getByTestId('edge-approval')).toHaveCount(1)
    const pill = page.locator('[data-testid="rf__edge-e4"] [data-testid="edge-approval"]')
    await expect(pill).toBeVisible()
    await expect(pill.locator('title')).toHaveText('Pauses for your approval')
    // 화면 좌표로 맞춘다 — 알약은 자기 transform 아래에 있어 getBBox 는 흐름 좌표가 아니다
    const at = await pill.evaluate((g) => { const r = g.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2] })
    const pts = await page.locator('[data-testid="rf__edge-e4"] path.react-flow__edge-path').evaluate((p) => {
      const m = p.getScreenCTM()
      const out = []
      for (let s = 0, L = p.getTotalLength(); s <= L; s += 2) { const q = p.getPointAtLength(s); out.push([q.x * m.a + q.y * m.c + m.e, q.x * m.b + q.y * m.d + m.f]) }
      return out
    })
    const dist = Math.min(...pts.map(([x, y]) => Math.hypot(x - at[0], y - at[1])))
    expect(dist).toBeLessThan(3)   // 알약 가운데가 선 **위**(그 엣지만 쓰는 가장 긴 구간의 가운데) — 표본 간격 2 의 반 + 확대 여유 안이다. 옛 글리프는 글자라 선 곁 8px 로 봤다
  })

  test('after a run the cards keep their size and the routes do not move', async ({ page, request }) => {
    test.skip(!MOCK, 'Presses Run — needs the NABLA_MOCK=1 backend (NABLA_MOCK_E2E=1).')
    // 출력 꼬리(부제 줄을 대신한다)와 상태 알약이 전부 카드 안이다(ui-overhaul §8.1) — 도는 동안 글이 생기고 끝나면 알약이 붙어도 노드 사각형은 232×64 그대로고
    // 라우터는 경로를 다시 짓지 않는다. 옛 판은 캡션이 꼬리만큼 자라 Up 과 Down 사이 통로가 3.5px 로 좁아졌고 라우터가 꼬리를 모르면 Left → Right 가
    // 꼬리 글자 위로 지났다(꼬리를 빼는 변이가 잡혔다). 지금은 자랄 것이 없다 — 카드가 자라거나 경로가 움직이면 아래 표본이 드러낸다
    const at = (x, y) => ({ position: { x, y }, transport: 'headless' })
    const team = seed('rt_run_',
      [agent('left', { role: { title: 'Left' }, ...at(40, 140) }), agent('up', { role: { title: 'Up' }, ...at(360, 40) }),
        agent('down', { role: { title: 'Down' }, ...at(360, 240) }), agent('right', { role: { title: 'Right' }, ...at(680, 140) })],
      [{ from: 'left', to: 'right', transfer: T }, { from: 'up', to: 'right', transfer: T }, { from: 'down', to: 'right', transfer: T }],
      'right')
    team.policy.workspace = 'none'
    await open(page, request, team)
    // Run 전의 기준 — 놓은 자리 그대로, 카드는 232×64, 길은 전부 라우터가 낸 것이고 노드를 지나지 않는다
    const before = await geometry(page)
    expect(drawnAsStored(team, before)).toEqual([])
    expect(crossings(team, before)).toEqual([])
    expect(before.edges.filter((e) => e.routed !== '1').map((e) => e.id)).toEqual([])
    // 노드마다 자리 · 크기, 엣지마다 경로 d — 처음과 달라진 것의 이름
    const settled = (g) => [...g.nodes.map((n) => [`node ${n.id}`, `${n.position.x},${n.position.y} ${n.size.w}x${n.size.h}`]), ...g.edges.map((e) => [`edge ${e.id}`, `${e.d} ${e.routed}`])]
    const base = new Map(settled(before))
    const changed = (g) => settled(g).filter(([name, v]) => base.get(name) !== v).map(([name]) => name)
    await page.getByTestId('studio-run').click()
    const sheet = page.getByTestId('run-sheet')
    await sheet.getByPlaceholder('Describe the task for this team').fill('smoke: one line from each role')
    const created = page.waitForResponse((r) => r.url().endsWith('/api/runs') && r.request().method() === 'POST', { timeout: 15000 })
    await sheet.getByRole('button', { name: 'Run', exact: true }).click()
    const { run_id: runId } = await (await created).json()
    expect(runId).toBeTruthy()
    // 도는 내내(100ms 마다) 끝날 때까지 표본을 뜬다 — 어느 순간에도 카드 크기 · 자리 · 경로가 처음과 같다
    const drift = new Set()
    await expect.poll(async () => {
      const moved = changed(await geometry(page))
      if (moved.length) drift.add(moved.join(', '))
      return page.locator('.react-flow__node [data-state="done"]').count()
    }, { timeout: 60000, intervals: [100] }).toBe(4)
    expect([...drift], 'cards and routes stay put while the run writes into the cards').toEqual([])
    const geo = await geometry(page)
    expect(changed(geo)).toEqual([])
    expect(geo.nodes.map((n) => `${n.size.w}x${n.size.h}`)).toEqual(Array(4).fill(`${NODE_W}x${NODE_H}`))   // 여전히 232×64
    expect(crossings(team, geo)).toEqual([])
    expect(geo.edges.filter((e) => e.routed !== '1').map((e) => e.id)).toEqual([])
    // 카드 안은 정말 달라졌다 — 끝난 노드마다 완료 표시가 섰다(화면의 점은 없고 화면 읽기 프로그램용 글이다, D552)
    await expect(page.locator('.react-flow__node [data-testid="node-status"][data-status="done"]')).toHaveCount(4)

    // 같은 run 을 Runs 에서 — 그 캔버스도 카드 크기 그대로 노드를 피하고, Key 단추가 여는 범례의 화살은 캔버스와 같은 열린 꺾쇠(높이 7 · 획 1)이며
    // spawn 의 견본은 꺾쇠 대신 부채 표지다(평가 경고 W4). 범례는 늘 열려 있지 않다(ui-overhaul §8.3)
    await pickTab(page, 'Runs', 'runs')                               // 팔레트의 Go to - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
    await page.getByPlaceholder('Search runs').fill(runId)
    // 행은 run id 로 고른다 — 팀 칸은 id 가 아니라 이름을 보인다
    const row = page.locator(`[data-testid="run-row"][data-run-id="${runId}"]`).filter({ visible: true })
    await expect(row).toBeVisible({ timeout: 15000 })
    await row.click()
    await expect(page.locator('.react-flow__node').filter({ visible: true })).toHaveCount(4, { timeout: 10000 })
    expect(crossings(team, await geometry(page))).toEqual([])
    // 숨은 탭(Studio)의 캔버스에도 Key 단추가 있어 보이는 것만 고른다
    await expect(page.locator('[data-legend-arrow]:visible')).toHaveCount(0)
    await page.locator('[data-testid="canvas-key"]').filter({ visible: true }).click()
    await expect(page.getByTestId('canvas-key-popover').filter({ visible: true })).toBeVisible()
    const arrows = page.locator('[data-legend-arrow]:visible')
    await expect(arrows).toHaveCount(4)   // Relay · Active · Branch · Loop — Spawn 의 견본은 부채다
    const shapes = await arrows.evaluateAll((els) => els.map((el) => {
      const n = (el.getAttribute('d') || '').match(/-?[\d.]+/g).map(Number)   // M x0 y0 L x1 y1 L x2 y2
      return { fill: el.getAttribute('fill'), width: Number(el.getAttribute('stroke-width')), h: n[5] - n[1], len: n[2] - n[0] }
    }))
    for (const s of shapes) {
      expect(s.fill).toBe('none')                 // 열린 꺾쇠 — 옛 범례는 채운 삼각이었다
      expect(s.width).toBeCloseTo(1, 5)
      expect(s.h).toBeCloseTo(7, 5)
      expect(s.len).toBeCloseTo((7 * 5) / 8, 5)
    }
    const fans = page.locator('[data-legend-fan]:visible')
    await expect(fans).toHaveCount(1)
    const fan = await fans.evaluate((el) => ({
      fill: el.getAttribute('fill'), width: Number(el.getAttribute('stroke-width')), n: (el.getAttribute('d') || '').match(/-?[\d.]+/g).map(Number),   // M x0 y0 L x1 y1 M x2 y2 L x3 y3
    }))
    expect(fan.fill).toBe('none')
    expect(fan.width).toBeCloseTo(1, 5)
    expect(fan.n).toHaveLength(8)
    // 캔버스의 부채와 같은 모양 — 5px 앞에서 시작해 끝에서 위 · 아래 3.5px 로 벌어지는 두 갈래
    for (const length of [fan.n[2] - fan.n[0], fan.n[6] - fan.n[4]]) expect(length).toBeCloseTo(5, 5)
    for (const spread of [fan.n[1] - fan.n[3], fan.n[7] - fan.n[5]]) expect(spread).toBeCloseTo(3.5, 5)
  })

  test('routing a 9-node, 22-edge team fits a frame', async ({ page, request }) => {
    const team = gauntlet()
    // 아래 드래그가 옛 프리셋의 노드 id 를 쓴다 — 코퍼스가 위상을 바꾸면 여기서 말한다
    expect(team.graph.nodes.map((n) => n.id), 'tests/fixtures/graphs/gauntlet_loop.json keeps the gauntlet ids').toContain('critic_b')
    test.info().annotations.push({ type: 'gauntlet size', description: `${team.graph.nodes.length} nodes · ${team.graph.edges.length} edges` })
    await open(page, request, team)
    const geo = await geometry(page)
    // 같은 모듈을 vite 가 내주는 그대로 불러 화면의 사각형으로 잰다 — 앱 코드에 계측을 넣지 않는다. 끈 뒤 캔버스가 부르는 그대로다(edgeLayout — 둘레 길 ·
    // 라우터 두 판(가운데 손잡이 · 나눈 손잡이) · 곡선 고르기 · 배지 자리, D570)
    const times = await page.evaluate(async ({ nodes, graph }) => {
      const { buildLayout, edgeLayout } = await import('/src/lib/graph.js')
      const { routeEdges } = buildLayout({ graph }, { fitLegacy: false })
      const rfNodes = nodes.map((n) => ({ id: n.id, position: n.position }))
      for (let k = 0; k < 5; k++) edgeLayout(rfNodes, routeEdges)
      const ts = []
      for (let k = 0; k < 60; k++) { const t0 = performance.now(); edgeLayout(rfNodes, routeEdges); ts.push(performance.now() - t0) }
      return ts.sort((a, b) => a - b)
    }, { nodes: geo.nodes, graph: team.graph })
    const p50 = times[30], p95 = times[56]
    test.info().annotations.push({ type: 'edgeLayout gauntlet_loop', description: `p50 ${p50.toFixed(2)}ms · p95 ${p95.toFixed(2)}ms` })
    expect(p95).toBeLessThan(16.7)

    // 드래그 중 프레임 — critic_b(가운데 줄)를 빈 칸(오른쪽 아래, assembler 아래 · critic_c 의 줄)으로 10걸음. 칸은 배치에서 잰다 — 층 · 줄 걸음이
    // 바뀌어도(D552) 겹친 카드로 끌지 않는다. 프레임은 기계마다 흔들리므로 기록만 한다
    await page.evaluate(() => {
      window.__frames = []
      window.__long = 0
      let last = performance.now()
      const tick = (t) => { window.__frames.push(t - last); last = t; if (window.__frames.length < 600) requestAnimationFrame(tick) }
      requestAnimationFrame(tick)
      try { new PerformanceObserver((l) => { window.__long += l.getEntries().filter((e) => e.duration > 50).length }).observe({ type: 'longtask', buffered: false }) } catch { /* 지원 안 함 */ }
    })
    const tile = page.locator('.react-flow__node[data-id="critic_b"]')
    const box = await tile.boundingBox()
    const at = (id) => geo.nodes.find((n) => n.id === id).position
    const zoom = box.width / nodeRect(geo.nodes.find((n) => n.id === 'critic_b')).w
    const [dx, dy] = [at('assembler').x - at('critic_b').x, at('critic_c').y - at('critic_b').y]
    expect(geo.nodes.some((n) => n.position.x === at('assembler').x && n.position.y === at('critic_c').y), 'the target cell is empty').toBe(false)
    await page.mouse.move(box.x + box.width / 2, box.y + box.height * 0.8)
    await page.mouse.down()
    for (let k = 1; k <= 10; k++) await page.mouse.move(box.x + box.width / 2 + (dx * k * zoom) / 10, box.y + box.height * 0.8 + (dy * k * zoom) / 10, { steps: 2 })
    await page.mouse.up()
    await expect.poll(async () => (await geometry(page)).nodes.find((n) => n.id === 'critic_b').position.x, { message: 'critic_b moved' }).toBeGreaterThan(at('critic_b').x)
    const frames = await page.evaluate(() => ({ f: window.__frames.slice(1).sort((a, b) => a - b), long: window.__long }))
    const fp95 = frames.f[Math.floor(frames.f.length * 0.95)] ?? 0
    test.info().annotations.push({ type: 'drag frames', description: `n ${frames.f.length} · p95 ${fp95.toFixed(1)}ms · long tasks ${frames.long}` })
    const after = await geometry(page)
    expect(crossings(team, after)).toEqual([])
  })
})
