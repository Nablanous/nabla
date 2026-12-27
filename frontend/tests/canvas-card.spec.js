// 캔버스 카드 · 엣지 모양(ui-overhaul §8.1 ~ §8.4, UI2 → D552) — 노드는 232×64 에이전트 카드(굵은 에이전트 이름 위 · 역할 아래), 선은 1px 곡선이고,
// 점선은 Branch(진주)와 Loop(잔 점선) 둘이다.
// Studio 의 편집 캔버스를 연다. Team 의 읽기 전용 그림이 같은 DOM 으로 숨어 남으므로 locator 는 전부 builder-studio 안에서 찾는다.
// 길이는 흐름 단위다 — 상자는 `.react-flow__node` 의 offsetWidth/Height(줌을 타지 않는다), 손잡이는 그 상자 대비 비율(화면 크기 / 줌)로 잰다.
// 실모델은 부르지 않는다. Run 을 누르는 시험 하나(높이 불변)만 격리 mock 인스턴스(NABLA_MOCK_E2E=1)에서 돌고, 팀은 API 로 심어 afterEach 에서 걷는다.
import { test, expect } from './nablaTest.js'
import { openStudioTeam } from './studio.js'
import { openAgentTeams } from './agentHub.js'
import { removeRun, removeTeam } from './cleanup.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const MOCK = process.env.NABLA_MOCK_E2E === '1'
const T = { mode: 'relay', payload: 'full' }
const created = []
const runs = []

test.use({ viewport: { width: 1600, height: 900 } })

const uid = () => Math.random().toString(36).slice(2, 8)

// ── 시험 팀 ─────────────────────────────────────────────────────────────────────────────────────
// 노드 id 는 화면의 말(역할 제목 · 에이전트 이름)과 겹치지 않는 꼴로 짓는다 — 날 id 가 카드에 새면 글에서 드러나야 한다
const agent = (id, title, extra = {}) => ({ id, agent_ref: 'claude', role_prompt: `be ${title}`, role: { title }, transport: 'headless', ...extra })

function team(label, nodes, edges, final) {
  const suffix = uid()
  return {
    meta: { id: `uic_${label}_${suffix}`, name: `UI2 ${label} ${suffix}`, version: 1, status: 'draft' },
    graph: { nodes, edges, parallel_groups: [], final_output: final },
    policy: { max_parallel: 2, on_node_failure: 'abort', retry_per_node: 0, workspace: 'none' },
  }
}

// role.title 의 스키마 상한(48자)까지 채운 제목 — 한 줄 카드에 안 들어가 잘려야 하고 카드를 키우면 안 된다
const LONG_TITLE = 'Writer of the final answer with a very long name'
if (LONG_TITLE.length > 48) throw new Error('LONG_TITLE is over the role.title limit (48)')
const VERDICT = { output_contract: 'structured_json', output_schema: { verdict: 'pass|fail' } }

// 카드 종류 넷(에이전트 · API 에이전트 · 함수 · 중첩 팀)와 엣지 종류 넷(relay · branch · spawn · loop) + 승인 엣지 하나
function board() {
  const sub = team('sub', [agent('sb_x', 'X'), agent('sb_y', 'Y', { agent_ref: 'codex' })], [{ from: 'sb_x', to: 'sb_y', transfer: T }], 'sb_y')
  const nodes = [
    agent('bd_plan', 'Planner', { output_contract: 'structured_json', output_schema: { subtasks: 'list' } }),
    agent('bd_work', 'Worker', { agent_ref: 'codex', is_template: true }),
    agent('bd_check', 'Checker', VERDICT),
    { id: 'bd_api', agent_ref: 'deepseek-v4-flash', role_prompt: 'think', role: { title: 'Researcher' }, memory: 'session', memory_window: 3 },
    { id: 'bd_fn', kind: 'function', role: { title: 'Join step' }, function: { name: 'concat' } },
    { id: 'bd_sub', kind: 'org', org_ref: sub.meta.id },
    agent('bd_write', LONG_TITLE),
  ]
  const edges = [
    { from: 'bd_plan', to: 'bd_work', spawn: { from_field: 'subtasks', max_instances: 3 }, transfer: T },                  // e0 spawn
    { from: 'bd_work', to: 'bd_check', transfer: T },                                                                    // e1 relay
    { from: 'bd_check', to: 'bd_write', condition: "output.verdict == 'pass'", transfer: T },                            // e2 branch
    { from: 'bd_check', to: 'bd_plan', condition: "output.verdict != 'pass'", max_iterations: 2, transfer: T },          // e3 loop
    { from: 'bd_plan', to: 'bd_api', approval: true, transfer: T },                                                      // e4 relay + 승인
    { from: 'bd_api', to: 'bd_fn', transfer: T },                                                                        // e5 relay
    { from: 'bd_fn', to: 'bd_sub', transfer: T },                                                                        // e6 relay
    { from: 'bd_sub', to: 'bd_write', transfer: T },                                                                     // e7 relay
  ]
  const kinds = { e0: 'spawn', e1: 'relay', e2: 'branch', e3: 'loop', e4: 'relay', e5: 'relay', e6: 'relay', e7: 'relay' }
  // 화면에 보일 첫 줄(누가 도는가) · 둘째 줄(역할) — API 가족의 첫 줄은 `API · 모델`, 중첩 팀은 역할 제목이 없어 둘째 줄이 그 크기다
  const words = {
    bd_plan: ['Claude Code', 'Planner'], bd_work: ['Codex', 'Worker'], bd_check: ['Claude Code', 'Checker'],
    bd_api: [/^API · \S/, 'Researcher'], bd_fn: ['Join', 'Join step'], bd_sub: [sub.meta.name, '2 agents'], bd_write: ['Claude Code', LONG_TITLE],
  }
  return { team: team('board', nodes, edges, 'bd_write'), sub, kinds, words }
}

// 점 셋 — a → b 는 relay, b → c 는 branch. 한 줄로 놓여 엣지가 곧은 선이다. c 에는 나가는 엣지가 없다
function chain(withLoop = false) {
  const nodes = [agent('ch_a', 'Alpha'), agent('ch_b', 'Bravo', VERDICT), agent('ch_c', 'Charlie')]
  const edges = [
    { from: 'ch_a', to: 'ch_b', transfer: T },
    { from: 'ch_b', to: 'ch_c', condition: "output.verdict == 'pass'", transfer: T },
    ...(withLoop ? [{ from: 'ch_c', to: 'ch_a', max_iterations: 2, transfer: T }] : []),
  ]
  return team(withLoop ? 'ring' : 'chain', nodes, edges, 'ch_c')
}

// 끝까지 도는 사슬 — 카드 네 종류가 다 들어 있다. 승인 · 분기 · 되돌림이 없어 mock 이 끝까지 간다
function runBoard() {
  const sub = team('runsub', [agent('rs_x', 'X'), agent('rs_y', 'Y', { agent_ref: 'codex' })], [{ from: 'rs_x', to: 'rs_y', transfer: T }], 'rs_y')
  const nodes = [
    agent('rn_plan', 'Planner'),
    { id: 'rn_api', agent_ref: 'deepseek-v4-flash', role_prompt: 'think', role: { title: 'Researcher' }, memory: 'session', memory_window: 3 },
    { id: 'rn_fn', kind: 'function', role: { title: 'Join step' }, function: { name: 'concat' } },
    { id: 'rn_sub', kind: 'org', org_ref: sub.meta.id },
    agent('rn_write', 'Writer'),
  ]
  const edges = [
    { from: 'rn_plan', to: 'rn_api', transfer: T },
    { from: 'rn_api', to: 'rn_fn', transfer: T },
    { from: 'rn_fn', to: 'rn_sub', transfer: T },
    { from: 'rn_sub', to: 'rn_write', transfer: T },
    { from: 'rn_plan', to: 'rn_fn', transfer: T },   // 층을 건너뛰는 엣지 — 꺾임이 있는 경로도 같이 잰다
  ]
  return { team: team('run', nodes, edges, 'rn_write'), sub }
}

// ── 화면 읽기 ───────────────────────────────────────────────────────────────────────────────────
const canvas = (page) => page.getByTestId('builder-studio').locator('.react-flow')
const nodesOf = (page) => canvas(page).locator('.react-flow__node')
const nodeOf = (page, id) => canvas(page).locator(`.react-flow__node[data-id="${id}"]`)
const cardOf = (page, id) => nodeOf(page, id).locator('[data-card-shape="compact"]')
const edgeOf = (page, id) => canvas(page).locator(`[data-testid="rf__edge-${id}"]`)

async function save(request, t) {
  const res = await request.post(`${API}/api/structures`, { data: t })
  expect(res.ok(), await res.text()).toBeTruthy()
  created.push(t.meta.id)
}

// 마우스를 캔버스 밖으로 — 직전 클릭이 카드 위에 남기는 hover 를 걷는다("쉴 때" 의 손잡이 · `+` 를 재려면 필수)
const park = (page) => page.mouse.move(2, 2)

// 캔버스가 없는 한 틱(다시 그려지는 순간)은 건너뛴다 — 끝내 없으면 그 말을 하고 멈춘다. read 는 캔버스가 없을 때 null 을 준다
async function whenFlow(read) {
  for (let i = 0; i < 25; i++) {
    const out = await read()
    if (out !== null) return out
    await new Promise((resolve) => setTimeout(resolve, 100))
  }
  throw new Error('the Studio canvas is not on the page')
}

// 카드 · 손잡이 기하(흐름 단위) — 노드마다 한 줄
const readNodes = (page) => whenFlow(() => page.evaluate(() => {
  const flow = document.querySelector('[data-testid="builder-studio"] .react-flow')
  if (!flow) return null
  return [...flow.querySelectorAll('.react-flow__node')].map((el) => {
    const box = el.getBoundingClientRect()
    const z = box.width / el.offsetWidth
    const wrap = el.querySelector('div[data-state]')
    const card = el.querySelector('[data-card-shape]')
    const c = card ? card.getBoundingClientRect() : null
    const rel = (r) => ({ w: r.width / z, h: r.height / z, cx: (r.left + r.width / 2 - box.left) / z, cy: (r.top + r.height / 2 - box.top) / z })
    // 카드 안의 것이 카드 상자 밖으로 나간 자리 — 출력 · 긴 글이 카드를 넘으면 여기 걸린다(1 흐름 단위의 오차는 받는다)
    // 로고는 제 칸보다 크게 그리고 음수 바깥 여백으로 그만큼 되돌린다(D813) - 칸이 나갔는지를 본다
    const spill = card ? [...card.querySelectorAll('*')].filter((e) => {
      const r = e.getBoundingClientRect()
      const s = getComputedStyle(e)
      const back = (side) => Math.max(0, -(Number.parseFloat(s[`margin${side}`]) || 0)) * z
      return r.width > 0 && r.height > 0 && (r.left + back('Left') < c.left - z || r.right - back('Right') > c.right + z
        || r.top + back('Top') < c.top - z || r.bottom - back('Bottom') > c.bottom + z)
    }).map((e) => `${e.tagName.toLowerCase()}.${e.getAttribute('class') || ''}`) : []
    return {
      id: el.getAttribute('data-id'), zoom: z,
      node: [el.offsetWidth, el.offsetHeight],
      wrap: wrap ? [wrap.offsetWidth, wrap.offsetHeight] : null,
      card: card ? [card.offsetWidth, card.offsetHeight] : null,
      shape: card ? card.getAttribute('data-card-shape') : null,
      cardClass: card ? card.getAttribute('class') || '' : '',
      handles: [...el.querySelectorAll('.react-flow__handle.node-handle')].map((h) => ({ ...rel(h.getBoundingClientRect()), opacity: Number(getComputedStyle(h).opacity) })),
      text: card ? card.innerText : '',
      titles: card ? [card, ...card.querySelectorAll('[title]')].map((e) => e.getAttribute('title')).filter((t) => t != null) : [],
      spill,
    }
  })
}))

// 엣지 속성 — 인라인 style 은 앱이 정한 값, computed 는 판(토큰)이 푼 값
const readEdges = (page) => whenFlow(() => page.evaluate(() => {
  const flow = document.querySelector('[data-testid="builder-studio"] .react-flow')
  if (!flow) return null
  return [...flow.querySelectorAll('.react-flow__edge')].filter((g) => g.querySelector('path.react-flow__edge-path')).map((g) => {
    const p = g.querySelector('path.react-flow__edge-path')
    const fan = g.querySelector('path.edge-fan')
    const cs = getComputedStyle(p)
    return {
      id: (g.getAttribute('data-testid') || '').replace('rf__edge-', ''),
      cls: g.getAttribute('class') || '',
      d: p.getAttribute('d') || '',
      kind: p.getAttribute('data-kind'),
      shape: p.getAttribute('data-shape'),
      stroke: p.style.stroke, width: p.style.strokeWidth, dash: p.style.strokeDasharray, cap: p.style.strokeLinecap,
      marker: p.getAttribute('marker-end'),
      computed: { stroke: cs.stroke, width: cs.strokeWidth, vector: cs.vectorEffect },
      fans: g.querySelectorAll('path.edge-fan[data-testid="edge-fan"]').length,
      fan: fan ? {
        sibling: fan.parentElement === p.parentElement,
        stroke: fan.style.stroke, width: fan.style.strokeWidth, cap: fan.style.strokeLinecap, vector: getComputedStyle(fan).vectorEffect,
      } : null,
      approval: g.querySelectorAll('[data-testid="edge-approval"]').length,
    }
  })
}))

// 배치가 가라앉을 때까지 — 줌(화면 맞춤) · 경로 · 카드 글이 두 번 연달아 같을 때. 로스터가 늦게 오면 부제와 `api-ports` 가 뒤늦게 바뀐다
async function settle(page) {
  let prev = null
  await expect.poll(async () => {
    const cur = JSON.stringify(await whenFlow(() => page.evaluate(() => {
      const flow = document.querySelector('[data-testid="builder-studio"] .react-flow')
      if (!flow) return null
      return {
        nodes: [...flow.querySelectorAll('.react-flow__node')].map((el) => [el.getAttribute('data-id'), (el.querySelector('[data-card-shape]') || {}).innerText,
          (el.getBoundingClientRect().width / el.offsetWidth).toFixed(3)]),
        edges: [...flow.querySelectorAll('.react-flow__edge')].map((g) => [g.getAttribute('data-testid'), (g.querySelector('path.react-flow__edge-path') || {}).getAttribute?.('d')]),
      }
    })))
    const same = cur === prev
    prev = cur
    return same
  }, { intervals: [200], timeout: 10000 }).toBe(true)
}

// 팀을 심고 Studio 로 연다 — 의존하는 팀(중첩 팀)를 먼저 저장한다
async function open(page, request, t, deps = []) {
  for (const d of deps) await save(request, d)
  await save(request, t)
  // 서버 목록에 팀이 올라온 뒤에 화면을 연다 — 목록이 아직 낡았다면 여기서 말한다(화면의 select 가 30초 헛돌지 않게)
  await expect.poll(async () => {
    const rows = await (await request.get(`${API}/api/structures`)).json()
    return [t, ...deps].every((x) => rows.some((r) => r.meta.id === x.meta.id))
  }, { message: 'the saved teams show up in GET /api/structures', timeout: 10000 }).toBe(true)
  await page.addInitScript(() => { try { for (const k of ['nabla.workspace', 'nabla.chat.workspace', 'nabla.run.workspace']) localStorage.removeItem(k) } catch { /* 막힌 저장소 */ } })
  await page.goto('/')
  await openAgentTeams(page)
  await openStudioTeam(page, { label: t.meta.name })
  await expect(nodesOf(page)).toHaveCount(t.graph.nodes.length, { timeout: 15000 })
  await expect(canvas(page).locator('.react-flow__edge')).toHaveCount(t.graph.edges.length)
  await park(page)
  await settle(page)
}

// 엣지 가운데의 화면 좌표 — 곧은 선도 꺾인 선도 경로 길이의 반에서 잰다
const edgeMid = (page, id) => whenFlow(() => page.evaluate((eid) => {
  const flow = document.querySelector('[data-testid="builder-studio"] .react-flow')
  const p = flow && flow.querySelector(`[data-testid="rf__edge-${eid}"] path.react-flow__edge-path`)
  if (!p) return null
  const q = p.getPointAtLength(p.getTotalLength() / 2)
  const m = p.getScreenCTM()
  return [q.x * m.a + q.y * m.c + m.e, q.x * m.b + q.y * m.d + m.f]
}, id))

// 같은 줄의 L 둘이 방향을 바꾸는 모서리(곡선이 받치지 않은 꺾임)의 수 — 둥근 모서리는 Q · S 곡선은 C 가 받는다
function sharpCorners(d) {
  const segs = (d.match(/[MLQC][^MLQC]*/g) || []).map((s) => ({ c: s[0], n: s.slice(1).trim().split(/[\s,]+/).map(Number) }))
  let at = null
  let run = null
  let sharp = 0
  for (const { c, n } of segs) {
    const end = [n[n.length - 2], n[n.length - 1]]
    if (c === 'L' && at) {
      const v = [end[0] - at[0], end[1] - at[1]]
      if (Math.hypot(v[0], v[1]) > 1e-6) {
        if (run && Math.abs(run[0] * v[1] - run[1] * v[0]) > 1e-3) sharp += 1
        run = v
      }
    } else run = null
    at = end
  }
  return sharp
}

const norm = (v) => (v || '').replace(/px/g, '').split(/[\s,]+/).filter(Boolean).join(' ')
const near = (a, b, tol = 0.3) => Math.abs(a - b) < tol

test.describe('UI2 canvas cards and edges', () => {
  test.afterEach(async ({ request }) => {
    for (const id of runs.splice(0)) await removeRun(request, id)
    for (const id of created.splice(0).reverse()) await removeTeam(request, id)   // 중첩 팀을 쓰는 쪽부터 지운다
  })

  // ── 카드의 생김 ─────────────────────────────────────────────────────────────────────────────

  test('every node kind is drawn as a 232x64 agent card with two handles', async ({ page, request }) => {
    const b = board()
    await open(page, request, b.team, [b.sub])
    const nodes = await readNodes(page)
    expect(nodes.map((n) => n.id).sort()).toEqual(b.team.graph.nodes.map((n) => n.id).sort())
    const bad = []
    for (const n of nodes) {
      // 카드 틀 · 노드 상자 · 안쪽 wrapper 가 전부 232×64 — 긴 제목(bd_write)도 카드를 키우지 않는다
      for (const [what, size] of [['.react-flow__node', n.node], ['div[data-state] wrapper', n.wrap], ['card', n.card]]) {
        if (!size || size[0] !== 232 || size[1] !== 64) bad.push(`${n.id}: ${what} is ${size ? size.join('x') : 'missing'}`)
      }
      if (n.shape !== 'compact') bad.push(`${n.id}: data-card-shape is ${n.shape}`)
      if (!/\bnode-tile\b/.test(n.cardClass)) bad.push(`${n.id}: the card has no node-tile class (${n.cardClass})`)
      if (n.handles.length !== 2) bad.push(`${n.id}: ${n.handles.length} handles`)
      if (n.spill.length) bad.push(`${n.id}: spills out of the card — ${n.spill.join(', ')}`)
    }
    expect(bad).toEqual([])
  })

  test('cards show the agent over the role title, and never the raw node id', async ({ page, request }) => {
    const b = board()
    await open(page, request, b.team, [b.sub])
    for (const [id, [title, subtitle]] of Object.entries(b.words)) {
      const card = cardOf(page, id)
      const t = card.getByText(title, typeof title === 'string' ? { exact: true } : undefined)
      const s = card.getByText(subtitle, typeof subtitle === 'string' ? { exact: true } : undefined)
      await expect(t, `${id} title`).toHaveCount(1)
      await expect(s, `${id} subtitle`).toHaveCount(1)
      const [tb, sb] = [await t.boundingBox(), await s.boundingBox()]
      expect(tb.y, `${id}: the title sits above the subtitle`).toBeLessThan(sb.y)
    }
    // 날 id 는 글에도 툴팁(title 속성)에도 없다 — 역할 제목이 있는 노드는 전부
    const leaks = []
    for (const n of await readNodes(page)) {
      expect(n.text.trim().length, `${n.id} card text is empty`).toBeGreaterThan(0)   // 빈 글이면 아래 검사가 뜻이 없다
      if (n.text.includes(n.id)) leaks.push(`${n.id}: card text "${n.text.replace(/\n/g, ' / ')}"`)
      for (const tip of n.titles) if (tip.includes(n.id)) leaks.push(`${n.id}: title attribute "${tip}"`)
    }
    expect(leaks).toEqual([])
  })

  test('only the API card carries memory and tool ports', async ({ page, request }) => {
    const b = board()
    await open(page, request, b.team, [b.sub])
    await expect(canvas(page).getByTestId('api-ports')).toHaveCount(1)
    const ports = cardOf(page, 'bd_api').getByTestId('api-ports')
    await expect(ports).toBeVisible()
    const memory = ports.locator('[data-port="memory"]')
    await expect(memory).toHaveAttribute('aria-label', 'Remembers the last 3 turns')
    await expect(memory).toHaveAttribute('title', 'Remembers the last 3 turns')
    await expect(memory).toHaveText('3')
    const tools = ports.locator('[data-port="tools"]')
    await expect(tools).toHaveAttribute('aria-label', '0 tool servers')
    await expect(tools).toHaveAttribute('title', '0 tool servers')
    await expect(tools).toHaveText('0')
  })

  // ── 높이 불변(Run 이 도는 동안 · 끝난 뒤) ──────────────────────────────────────────────────────

  test('cards keep 232x64 and the edge paths stay put through a run', async ({ page, request }) => {
    test.skip(!MOCK, 'Presses Run — needs the NABLA_MOCK=1 backend (NABLA_MOCK_E2E=1).')
    test.setTimeout(180000)
    const r = runBoard()
    await open(page, request, r.team, [r.sub])
    const before = Object.fromEntries((await readEdges(page)).map((e) => [e.id, e.d]))
    expect(Object.keys(before)).toHaveLength(r.team.graph.edges.length)
    for (const n of await readNodes(page)) expect(n.card, `${n.id} before the run`).toEqual([232, 64])

    // 프레임마다 카드 상자와 엣지 경로를 적는다 — 끝난 모습만이 아니라 도는 동안 한 번도 변하지 않았는가
    await page.evaluate(() => {
      const log = { frames: 0, boxes: new Set(), paths: {}, states: new Set() }
      const tick = () => {
        const flow = document.querySelector('[data-testid="builder-studio"] .react-flow')
        if (flow) {
          log.frames += 1
          for (const el of flow.querySelectorAll('.react-flow__node')) {
            const wrap = el.querySelector('div[data-state]')
            const card = el.querySelector('[data-card-shape]')
            log.boxes.add([`${el.offsetWidth}x${el.offsetHeight}`, wrap && `${wrap.offsetWidth}x${wrap.offsetHeight}`, card && `${card.offsetWidth}x${card.offsetHeight}`].join(' | '))
            const dot = el.querySelector('[data-testid="node-status"]')
            if (dot) log.states.add(dot.getAttribute('data-status'))
          }
          for (const g of flow.querySelectorAll('.react-flow__edge')) {
            const p = g.querySelector('path.react-flow__edge-path')
            if (p) (log.paths[g.getAttribute('data-testid')] ||= new Set()).add(p.getAttribute('d'))
          }
        }
        log.raf = requestAnimationFrame(tick)
      }
      window.__uicLog = log
      tick()
    })

    await page.getByTestId('studio-run').click()
    const sheet = page.getByTestId('run-sheet')
    await sheet.getByPlaceholder('Describe the task for this team').fill('smoke: one line from each role')
    const posted = page.waitForResponse((res) => res.url().endsWith('/api/runs') && res.request().method() === 'POST', { timeout: 15000 })
    await sheet.getByRole('button', { name: 'Run', exact: true }).click()
    const { run_id: runId } = await (await posted).json()
    expect(runId).toBeTruthy()
    runs.push(runId)
    await expect(nodesOf(page).locator('[data-state="done"]')).toHaveCount(r.team.graph.nodes.length, { timeout: 120000 })
    await expect(page.getByTestId('run-status')).toHaveText(/Completed/, { timeout: 30000 })
    await settle(page)

    const log = await page.evaluate(() => {
      const l = window.__uicLog
      cancelAnimationFrame(l.raf)
      return { frames: l.frames, boxes: [...l.boxes], states: [...l.states], paths: Object.fromEntries(Object.entries(l.paths).map(([k, v]) => [k, [...v]])) }
    })
    test.info().annotations.push({ type: 'run samples', description: `${log.frames} frames · states seen: ${log.states.sort().join(', ')}` })
    expect(log.frames).toBeGreaterThan(5)   // 표본이 비어 있으면 아래 단언이 뜻이 없다
    expect(log.states, 'the sampler saw a node finish').toContain('done')
    expect(log.boxes, 'every frame: node box | wrapper | card').toEqual(['232x64 | 232x64 | 232x64'])
    for (const [id, d] of Object.entries(before)) expect(log.paths[`rf__edge-${id}`], `${id} path through the run`).toEqual([d])

    // 끝난 뒤 — 같은 크기 · 같은 경로 · 노드마다 Done(화면에는 표지가 없고 화면 읽기 프로그램용 글 하나다 — D552)
    const after = await readNodes(page)
    for (const n of after) {
      expect(n.node, `${n.id} node box`).toEqual([232, 64])
      expect(n.wrap, `${n.id} wrapper`).toEqual([232, 64])
      expect(n.card, `${n.id} card`).toEqual([232, 64])
      expect(n.spill, `${n.id} spill`).toEqual([])
    }
    expect(Object.fromEntries((await readEdges(page)).map((e) => [e.id, e.d]))).toEqual(before)
    const dots = await page.evaluate(() => {
      const flow = document.querySelector('[data-testid="builder-studio"] .react-flow')
      return [...flow.querySelectorAll('.react-flow__node')].map((el) => {
        const dot = el.querySelector('[data-testid="node-status"]')
        return { id: el.getAttribute('data-id'), status: dot && dot.getAttribute('data-status'), text: dot && dot.textContent, shown: !!el.querySelector('.running-arc, [data-testid="node-state-word"]') }
      })
    })
    expect(dots.sort((a, b) => a.id.localeCompare(b.id))).toEqual(
      r.team.graph.nodes.map((n) => ({ id: n.id, status: 'done', text: 'Done', shown: false })).sort((a, b) => a.id.localeCompare(b.id)))
    // 실모델이 돌았다면 여기서 빨강이다(mock 인스턴스가 아니었다는 뜻)
    const run = await (await request.get(`${API}/api/runs/${runId}`)).json()
    expect(run.mock_run).toBe(true)
  })

  // ── 엣지 속성 ───────────────────────────────────────────────────────────────────────────────

  test('edges are 1px and soft, branch and loop edges are dotted, and spawn ends in a fan', async ({ page, request }) => {
    // 모서리 판별기가 두 쪽을 다 가르는지 먼저 — 날 선 꺾임은 1, 곡선이 받친 꺾임은 0
    expect(sharpCorners('M 0 0 L 10 0 L 10 10')).toBe(1)
    expect(sharpCorners('M 0 0 L 8 0 Q 10 0 10 2 L 10 10')).toBe(0)
    const b = board()
    await open(page, request, b.team, [b.sub])
    const edges = await readEdges(page)
    expect(edges.map((e) => e.id).sort()).toEqual(Object.keys(b.kinds).sort())
    const bad = []
    for (const e of edges) {
      const kind = b.kinds[e.id]
      const tag = `${e.id} (${kind})`
      if (e.kind !== kind) bad.push(`${tag}: data-kind is ${e.kind}`)
      // 선은 한 회색이다(D552 — 루프도) — 파랑은 흐르는 엣지와 고른 엣지의 뜻이다
      const stroke = 'var(--color-edge)'
      if (e.stroke !== stroke) bad.push(`${tag}: stroke ${e.stroke}, want ${stroke}`)
      const width = kind === 'branch' ? 1.5 : 1
      if (parseFloat(e.width) !== width) bad.push(`${tag}: stroke-width ${e.width}, want ${width}`)
      // 점선은 둘 — Branch 의 진주와 Loop 의 잔 점선. 다른 종류는 대시가 아예 없다
      const dash = { branch: '0 6', loop: '2 3' }[kind] || ''
      if (norm(e.dash) !== dash) bad.push(`${tag}: stroke-dasharray "${e.dash}", want "${dash}"`)
      // 모양 — 루프는 무리 밖 둘레 길(lane), 정방향은 곡선(curve) 또는 사이 카드를 피하는 라우터 길(route)
      const shapes = kind === 'loop' ? ['lane'] : ['curve', 'route']
      if (!shapes.includes(e.shape)) bad.push(`${tag}: data-shape ${e.shape}, want ${shapes.join(' or ')}`)
      if (e.cap !== 'round') bad.push(`${tag}: stroke-linecap ${e.cap}`)
      // 굵기는 줌과 무관하다(§8.2) — 경로도 부채 표지도 non-scaling-stroke
      if (e.computed.vector !== 'non-scaling-stroke') bad.push(`${tag}: vector-effect ${e.computed.vector}`)
      if (kind === 'spawn') {
        if (e.fans !== 1) bad.push(`${tag}: ${e.fans} fan marks`)
        if (e.marker) bad.push(`${tag}: spawn has a marker-end (${e.marker})`)
        if (e.fan) {
          if (!e.fan.sibling) bad.push(`${tag}: the fan is not a sibling of the path`)
          if (e.fan.stroke !== stroke || parseFloat(e.fan.width) !== 1 || e.fan.cap !== 'round' || e.fan.vector !== 'non-scaling-stroke') {
            bad.push(`${tag}: fan style ${JSON.stringify(e.fan)}`)
          }
        }
      } else {
        if (e.fans !== 0) bad.push(`${tag}: ${e.fans} fan marks on a non-spawn edge`)
        // 열린 꺾쇠(type=arrow) — 닫힌 삼각(arrowclosed)이 아니다
        if (!/type=arrow(?![a-z])/.test(e.marker || '')) bad.push(`${tag}: marker-end is ${e.marker}`)
      }
      // 부드러운 모서리 — 곡선 없이 L 둘이 꺾이는 자리가 없다
      const sharp = sharpCorners(e.d)
      if (sharp) bad.push(`${tag}: ${sharp} sharp corner(s) in ${e.d}`)
    }
    expect(bad).toEqual([])
    expect(edges.some((e) => /[QC]/.test(e.d)), 'at least one edge bends through a curve').toBe(true)
    // 네 종류가 다 그려졌다 — 위 단언이 빈 종류를 건너뛰지 않았다
    expect([...new Set(edges.map((e) => e.kind))].sort()).toEqual(['branch', 'loop', 'relay', 'spawn'])
  })

  test('nothing on the canvas animates at rest', async ({ page, request }) => {
    const b = board()
    await open(page, request, b.team, [b.sub])
    const rest = await page.evaluate(() => {
      const flow = document.querySelector('[data-testid="builder-studio"] .react-flow')
      return {
        animated: document.querySelectorAll('.react-flow__edge.animated').length,
        loops: flow.querySelectorAll('path.react-flow__edge-path[data-kind="loop"]').length,
        flowing: flow.querySelectorAll('[data-testid="edge-active"]').length,
        lit: flow.querySelectorAll('.node-waiting, [data-testid="node-status"]').length,
        endless: flow.getAnimations({ subtree: true })
          .filter((a) => a.effect && a.effect.getComputedTiming().iterations === Infinity)
          .map((a) => a.animationName || a.transitionProperty || a.constructor.name),
      }
    })
    expect(rest.loops, 'the board has a loop edge — the old canvas kept it flowing').toBeGreaterThan(0)
    expect(rest.animated, '.react-flow__edge.animated').toBe(0)
    expect(rest.flowing, 'flowing (active) edges').toBe(0)
    expect(rest.lit, 'waiting rings and state dots').toBe(0)
    expect(rest.endless, 'endless CSS animations on the canvas').toEqual([])
  })

  test('a gated edge carries the human approval badge with its tooltip', async ({ page, request }) => {
    const b = board()
    await open(page, request, b.team, [b.sub])
    await expect(canvas(page).getByTestId('edge-approval')).toHaveCount(1)   // 게이트가 선 엣지는 e4 하나
    const pill = edgeOf(page, 'e4').getByTestId('edge-approval')
    await expect(pill).toHaveCount(1)
    await expect(pill).toBeVisible()
    expect(await pill.locator('title').first().textContent()).toBe('Pauses for your approval')
    // 표지는 알약이 아니라 4px 모서리의 둥근 네모다(D710 - 22×16 상자에 rx 8 이면 알약이었다)
    expect(await pill.locator('rect').first().getAttribute('rx')).toBe('4')
  })

  test('clicking an edge selects it in blue at 2px and leaves the other edges alone', async ({ page, request }) => {
    await open(page, request, chain())
    const [x, y] = await edgeMid(page, 'e1')
    await page.mouse.click(x, y)
    await expect(edgeOf(page, 'e1')).toHaveClass(/\bis-selected\b/)
    const edges = Object.fromEntries((await readEdges(page)).map((e) => [e.id, e]))
    expect(edges.e1.stroke).toBe('var(--color-blue)')
    expect(parseFloat(edges.e1.width)).toBe(2)       // Branch 의 1.5 도 고르면 2
    expect(edges.e0.cls).not.toMatch(/\bis-selected\b/)
    expect(edges.e0.stroke).toBe('var(--color-edge)')
    expect(parseFloat(edges.e0.width)).toBe(1)
  })

  test('edge colors follow the theme and nothing else changes between light and dark', async ({ page, request }) => {
    await open(page, request, chain(true))
    try {
      for (const [theme, relay] of [['light', 'rgb(134, 134, 142)'], ['dark', 'rgb(98, 103, 122)']]) {
        await page.evaluate((t) => document.documentElement.setAttribute('data-theme', t), theme)
        await expect.poll(async () => (await readEdges(page)).find((e) => e.kind === 'relay').computed.stroke, { message: `${theme} relay stroke` }).toBe(relay)
        const edges = await readEdges(page)
        const loop = edges.find((e) => e.kind === 'loop')
        // 루프는 relay 와 같은 회색이고 모양(둘레 길 · 잔 점선)이 다르다(D552)
        expect(loop.computed.stroke, `${theme}: the loop edge shares the relay grey`).toBe(relay)
        expect(loop.shape, `${theme}: the loop runs around the band`).toBe('lane')
        // 판이 바뀌어도 굵기는 그대로 · 카드는 232×64 그대로
        for (const e of edges) expect(parseFloat(e.computed.width), `${theme} ${e.id} (${e.kind}) width`).toBe(e.kind === 'branch' ? 1.5 : 1)
        for (const n of await readNodes(page)) expect(n.card, `${theme} ${n.id} card`).toEqual([232, 64])
      }
    } finally {
      await page.evaluate(() => document.documentElement.setAttribute('data-theme', 'light'))
    }
  })

  test('the Key button opens a legend of the line kinds and closes on Escape', async ({ page, request }) => {
    await open(page, request, chain())
    const key = canvas(page).locator('.react-flow__controls').getByTestId('canvas-key')
    await expect(key).toHaveAttribute('aria-label', 'Key')
    await expect(key).toHaveAttribute('aria-expanded', 'false')
    const legend = canvas(page).getByTestId('canvas-key-popover')
    await expect(legend).toHaveCount(0)
    await key.click()
    await expect(legend).toBeVisible()
    await expect(key).toHaveAttribute('aria-expanded', 'true')
    for (const word of ['Relay', 'Active', 'Branch', 'Spawn', 'Loop', 'Parallel', 'Approval']) await expect(legend).toContainText(word)
    // 노드 상태(점의 이름)는 범례에 없다 — 상태는 카드가 말한다. 진입 · 최종 표지는 카드에서 걷혀 범례에도 없다(D552)
    await expect(legend).not.toContainText(/Running|Queued|Needs you|Done|Failed|Stopped|Skipped|Entry|Final/)
    // 견본이 캔버스와 같은 상수로 그려진다(§8.3 → D552) — 점선은 Branch(진주) · Loop(잔 점선) · Active(파선), Spawn 은 꺾쇠 대신 부채
    const rows = await legend.evaluate((el) => [...el.children].map((row) => {
      const line = row.querySelector('svg line')
      return {
        label: row.textContent.trim(),
        width: line && line.getAttribute('stroke-width'),
        dash: line && (line.getAttribute('stroke-dasharray') || ''),
        fan: !!row.querySelector('[data-legend-fan]'),
        arrow: !!row.querySelector('[data-legend-arrow]'),
      }
    }))
    const swatch = Object.fromEntries(rows.filter((r) => r.width != null).map((r) => [r.label, r]))
    expect(Object.keys(swatch).sort()).toEqual(['Active', 'Branch', 'Loop', 'Relay', 'Spawn'])
    for (const [label, r] of Object.entries(swatch)) {
      expect(parseFloat(r.width), `${label} swatch width`).toBe(label === 'Branch' || label === 'Active' ? 1.5 : 1)
      expect(norm(r.dash), `${label} swatch dash`).toBe({ Branch: '0 6', Loop: '2 3', Active: '6 6' }[label] || '')
      expect(r.fan, `${label} swatch fan`).toBe(label === 'Spawn')
      expect(r.arrow, `${label} swatch arrow`).toBe(label !== 'Spawn')
    }
    await key.click()
    await expect(legend).toHaveCount(0)
    await key.click()
    await expect(legend).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(legend).toHaveCount(0)
    await expect(key).toHaveAttribute('aria-expanded', 'false')
  })

  // ── 손잡이와 `+` ────────────────────────────────────────────────────────────────────────────

  test('handles hide at rest on the card edge and show at 10px on hover', async ({ page, request }) => {
    await open(page, request, chain())
    // 쉴 때 — 카드의 왼쪽 · 오른쪽 변 가운데의 지름 8 이고 보이지 않는다(D552 — 선과 화살 끝이 카드 테두리에 닿는다)
    const geometry = (nodes, id) => nodes.find((n) => n.id === id).handles.sort((p, q) => p.cx - q.cx)
    const check = (nodes, id, size, opacity, label) => {
      const [left, right] = geometry(nodes, id)
      for (const h of [left, right]) {
        expect(near(h.w, size), `${label} ${id} handle width ${h.w}`).toBe(true)
        expect(near(h.h, size), `${label} ${id} handle height ${h.h}`).toBe(true)
        expect(near(h.cy, 32, 1), `${label} ${id} handle centre y ${h.cy}`).toBe(true)
        expect(h.opacity, `${label} ${id} handle opacity`).toBe(opacity)
      }
      expect(Math.abs(left.cx), `${label} ${id} left handle centre x`).toBeLessThan(1)
      expect(Math.abs(right.cx - 232), `${label} ${id} right handle centre x`).toBeLessThan(1)
    }
    const rest = await readNodes(page)
    for (const n of rest) {
      expect(n.handles).toHaveLength(2)
      check(rest, n.id, 8, 0, 'at rest')
    }
    // 카드에 손이 오면 그 카드의 손잡이만 10 으로 선다 — 이웃은 그대로 숨는다
    await nodeOf(page, 'ch_b').hover()
    await expect.poll(async () => geometry(await readNodes(page), 'ch_b').map((h) => [Math.round(h.w * 10) / 10, Math.round(h.h * 10) / 10, h.opacity]),
      { message: 'hovered card handles' }).toEqual([[10, 10, 1], [10, 10, 1]])
    const hovered = await readNodes(page)
    check(hovered, 'ch_b', 10, 1, 'on hover')
    check(hovered, 'ch_a', 8, 0, 'next to the hovered card')
    check(hovered, 'ch_c', 8, 0, 'next to the hovered card')
    await park(page)
    await expect.poll(async () => geometry(await readNodes(page), 'ch_b').map((h) => [Math.round(h.w * 10) / 10, h.opacity])).toEqual([[8, 0], [8, 0]])
  })

  test('the plus hides at rest on every card, open output included, and shows while the card is hovered', async ({ page, request }) => {
    await open(page, request, chain())
    const plus = (id) => nodeOf(page, id).getByTestId('add-from-handle')
    for (const id of ['ch_a', 'ch_b', 'ch_c']) await expect(plus(id), `${id} has a plus`).toHaveCount(1)
    // 쉬는 캔버스에는 `+` 가 없다 — 나가는 엣지가 없는 노드(c)도(D552 — 참조 그림 그대로). 카드에 손이 오면 나타나고 떠나면 숨는다
    for (const id of ['ch_a', 'ch_b', 'ch_c']) {
      await expect(plus(id), `${id} at rest`).toBeHidden()
      await nodeOf(page, id).hover()
      await expect(plus(id), `${id} on hover`).toBeVisible()
      await park(page)
      await expect(plus(id), `${id} after the pointer left`).toBeHidden()
    }
  })
})
