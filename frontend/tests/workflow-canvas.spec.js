// 워크플로 캔버스(D552) — Studio 캔버스가 참조 그림대로 그려지는가: 머리(겹친 얼굴 · 이름 · 상태 글 - 에이전트 수는 걷었다), 카드(판 없는 로고 · 역할보다 굵은 에이전트 이름 ·
// 역할 줄 - D769), 정방향 곡선과 병렬 그룹의 `||` 표지, 노드 무리 밖을 도는 루프(아래의 `retry` · 위의 되돌림), 그리고 run 동안 도는 카드의 파란 테두리와 그 카드로
// 일감을 건넨 엣지의 파란 파선. 팀은 참조 그림의 그것이다: Plan → 병렬 그룹(Build UI · Build API) → Verify → Review, 검증 실패면 Build API 로 되돌리고
// Review 에서 Plan 으로 한 번 되돌린다. 실모델은 부르지 않는다 — Run 을 누르는 시험은 격리 mock 인스턴스(NABLA_MOCK_E2E=1)에서만 돈다.
// 좌표는 흐름 좌표다(노드는 `.react-flow__node` 의 translate, 경로는 getPointAtLength).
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

const node = (id, agent, title, extra = {}) => ({ id, agent_ref: agent, role_prompt: `be ${title}`, role: { title }, transport: 'headless', ...extra })
const VERDICT = { output_contract: 'structured_json', output_schema: { verdict: 'pass|fail' } }

function featureDelivery() {
  const suffix = Math.random().toString(36).slice(2, 8)
  return {
    meta: { id: `wfc_${suffix}`, name: `feature-delivery-${suffix}`, version: 1, status: 'draft' },
    graph: {
      nodes: [node('plan', 'claude', 'Plan'), node('build_ui', 'cursor', 'Build UI'), node('build_api', 'codex', 'Build API'),
        node('verify', 'opencode', 'Verify', VERDICT), node('review', 'agy', 'Review')],
      edges: [
        { from: 'plan', to: 'build_ui', transfer: T },                                                                   // e0
        { from: 'plan', to: 'build_api', transfer: T },                                                                  // e1
        { from: 'build_ui', to: 'verify', transfer: T },                                                                 // e2
        { from: 'build_api', to: 'verify', transfer: T },                                                                // e3
        { from: 'verify', to: 'review', transfer: T },                                                                   // e4
        { from: 'verify', to: 'build_api', condition: "output.verdict != 'pass'", max_iterations: 2, transfer: T },      // e5 retry
        { from: 'review', to: 'plan', max_iterations: 1, transfer: T },                                                  // e6 되돌림
      ],
      parallel_groups: [{ id: 'build', nodes: ['build_ui', 'build_api'] }],
      final_output: 'review',
    },
    policy: { max_parallel: 4, on_node_failure: 'abort', retry_per_node: 0, workspace: 'none' },
  }
}

const canvas = (page) => page.getByTestId('builder-studio').locator('.react-flow')
const edgeOf = (page, id) => canvas(page).locator(`[data-testid="rf__edge-${id}"]`)
const cardOf = (page, id) => canvas(page).locator(`.react-flow__node[data-id="${id}"] [data-card-shape="compact"]`)

async function open(page, request, team) {
  const res = await request.post(`${API}/api/structures`, { data: team })
  expect(res.ok(), await res.text()).toBeTruthy()
  created.push(team.meta.id)
  await expect.poll(async () => (await (await request.get(`${API}/api/structures`)).json()).some((r) => r.meta.id === team.meta.id),
    { message: 'the saved team shows up in GET /api/structures', timeout: 10000 }).toBe(true)
  await page.goto('/')
  await openAgentTeams(page)
  await openStudioTeam(page, { label: team.meta.name })
  await expect(canvas(page).locator('.react-flow__node')).toHaveCount(team.graph.nodes.length, { timeout: 15000 })
  await expect(canvas(page).locator('.react-flow__node .agent-face')).toHaveCount(team.graph.nodes.length, { timeout: 15000 })
  await page.mouse.move(2, 2)
}

// 흐름 좌표의 카드 상자와 엣지 — 모양 · 표지 · 경로 표본(4px 간격)
const geometry = (page) => page.evaluate(() => {
  const flow = document.querySelector('[data-testid="builder-studio"] .react-flow')
  const nodes = Object.fromEntries([...flow.querySelectorAll('.react-flow__node')].map((el) => {
    const m = /translate\(\s*([-\d.]+)px,\s*([-\d.]+)px\)/.exec(el.style.transform)
    return [el.getAttribute('data-id'), { x: Number(m[1]), y: Number(m[2]), w: el.offsetWidth, h: el.offsetHeight }]
  }))
  const edges = Object.fromEntries([...flow.querySelectorAll('.react-flow__edge')].map((g) => {
    const p = g.querySelector('path.react-flow__edge-path')
    const pts = []
    for (let s = 0, L = p.getTotalLength(); s <= L; s += 4) { const q = p.getPointAtLength(s); pts.push([q.x, q.y]) }
    return [(g.getAttribute('data-testid') || '').replace('rf__edge-', ''), {
      shape: p.getAttribute('data-shape'), routed: p.getAttribute('data-routed'), kind: p.getAttribute('data-kind'), pts,
      parallel: g.querySelectorAll('[data-testid="edge-parallel"]').length,
      label: g.querySelector('[data-testid="edge-loop-label"]')?.textContent || null,
    }]
  }))
  return { nodes, edges }
})

test.describe('workflow canvas like the reference', () => {
  test.afterEach(async ({ request }) => {
    for (const id of runs.splice(0)) await removeRun(request, id)
    for (const id of created.splice(0)) await removeTeam(request, id)
  })

  test('the header shows the agents and the team name in the UI font, with no agent count and no status at rest', async ({ page, request }) => {
    const team = featureDelivery()
    await open(page, request, team)
    const header = canvas(page).getByTestId('canvas-header')
    await expect(header).toBeVisible()
    // 팀 아이콘(D739 · D855) — 28px 라 왼쪽 층부터 셋이 앉고, 접근 이름은 앉은 이름과 남은 수다
    const icon = header.getByRole('img', { name: 'Claude Code, Cursor, Codex and 2 more' })
    await expect(icon).toBeVisible()
    await expect(icon.locator('.agent-face')).toHaveCount(3)
    // 자리에는 둥근 판도 도려낸 틈도 없다(D769 · D855). 셋은 서로 닿지 않아 모두 온전히 보인다
    const seats = await icon.locator('.team-seat').evaluateAll((els) => els.map((el) => {
      const css = getComputedStyle(el)
      const { left, top, width } = el.getBoundingClientRect()
      return { ground: css.backgroundColor, edge: css.boxShadow, mask: css.maskImage, clip: css.clipPath, x: left + width / 2, y: top + width / 2, r: width / 2 }
    }))
    for (const { ground, edge, mask, clip } of seats) expect({ ground, edge, mask, clip }).toEqual({ ground: 'rgba(0, 0, 0, 0)', edge: 'none', mask: 'none', clip: 'none' })
    for (const [i, a] of seats.entries()) for (const b of seats.slice(i + 1)) expect(Math.hypot(a.x - b.x, a.y - b.y)).toBeGreaterThanOrEqual(a.r + b.r - 0.05)
    const name = header.getByTestId('canvas-header-name')
    await expect(name).toHaveText(team.meta.name)
    // 이름은 제목이라 UI 글꼴이다(D710 - 고정폭은 코드 · id · 경로에만)
    expect(await name.evaluate((el) => getComputedStyle(el).fontFamily)).not.toMatch(/JetBrains Mono|monospace/)
    // 에이전트 수는 걷었다 - 얼굴과 그 접근 이름이 누가 있는지 말한다
    await expect(header.getByTestId('canvas-header-count')).toHaveCount(0)
    await expect(header).not.toContainText('5 agents')
    // 쉬는 팀에는 상태 표지가 없다
    await expect(header.getByTestId('run-status')).toHaveCount(0)
    // 이름은 머리에만 있다 — 툴바의 고르기 단추는 `Teams` 이고 이름은 그 툴팁에 있다(D552)
    const switcher = page.getByTestId('builder-studio').getByTestId('team-switcher')
    await expect(switcher).toHaveText('Teams')
    await expect(switcher).toHaveAttribute('title', `Switch team — ${team.meta.name}`)
    // 쉬는 캔버스는 참조 그림 그대로다 — 카드에 도는 호 · 상태 낱말 · 최종 별 · `+` 가 보이지 않는다. 최종 노드는 화면 읽기 프로그램용 글로만 남는다
    await expect(canvas(page).locator('.react-flow__node').locator('.running-arc, [data-testid="node-state-word"]')).toHaveCount(0)
    await expect(canvas(page).locator('.react-flow__node [data-testid="add-from-handle"]:visible')).toHaveCount(0)
    await expect(canvas(page).locator('.react-flow__node [title^="Final node"]')).toHaveCount(0)
    await expect(canvas(page).locator('.react-flow__node[data-id="review"] [data-testid="node-final"]')).toHaveText('Final node')
    await expect(canvas(page).locator('[data-testid="node-final"]')).toHaveCount(1)
    // 머리는 누름을 받지 않는다 — 그 아래 캔버스를 옮기고 고를 수 있다
    expect(await canvas(page).locator('.canvas-header-panel').evaluate((el) => getComputedStyle(el).pointerEvents)).toBe('none')
    // 머리가 카드를 가리지 않는다 — 화면 맞춤이 머리 아래로 노드를 놓는다
    const headBox = await header.boundingBox()
    for (const id of ['plan', 'build_ui', 'build_api', 'verify', 'review']) {
      const box = await cardOf(page, id).boundingBox()
      expect(box.y, `${id} sits below the header`).toBeGreaterThan(headBox.y + headBox.height)
    }
  })

  test('cards put the agent over the role in a heavier weight, beside its bare logo', async ({ page, request }) => {
    const team = featureDelivery()
    await open(page, request, team)
    const words = { plan: ['Claude Code', 'Plan', 'claude'], build_ui: ['Cursor', 'Build UI', 'cursor'], build_api: ['Codex', 'Build API', 'openai'],
      verify: ['OpenCode', 'Verify', 'opencode'], review: ['Antigravity', 'Review', 'antigravity'] }
    const weight = (locator) => locator.evaluate((el) => Number(getComputedStyle(el).fontWeight))
    for (const [id, [agent, role, logo]] of Object.entries(words)) {
      const card = cardOf(page, id)
      const runner = card.getByTestId('node-runner')
      await expect(runner, `${id} agent`).toHaveText(agent)
      const roleText = card.getByText(role, { exact: true })
      await expect(roleText, `${id} role`).toHaveCount(1)
      const [a, r] = [await runner.boundingBox(), await roleText.boundingBox()]
      expect(a.y, `${id}: the agent sits above the role`).toBeLessThan(r.y)
      expect([await weight(runner), await weight(roleText)], `${id}: the agent reads heavier than the role`).toEqual([500, 400])
      // 얼굴은 벤더 로고다 - 회색 칸 없이 카드 면에 바로 서고(D769) 36px 칸을 그대로 받는다. 눈에 보이는 크기는 어느 로고나 같고 그것은 agent-logos.spec.js 가 잰다(D813).
      // 캔버스의 확대와 상관없는 CSS 크기로, 그림의 크기에 바깥 여백을 더한 자리를 잰다
      const face = card.locator('.agent-face')
      await expect(face).toHaveCount(1)
      await expect(face.locator('[data-logo]'), `${id}: the logo of its harness`).toHaveAttribute('data-logo', logo)
      const look = await face.evaluate((el) => {
        const [css, mark] = [getComputedStyle(el), getComputedStyle(el.querySelector('[data-logo]'))]
        const room = Math.round([mark.width, mark.marginLeft, mark.marginRight].reduce((sum, v) => sum + parseFloat(v), 0))
        return { ground: css.backgroundColor, radius: css.borderTopLeftRadius, edge: [css.borderTopWidth, css.boxShadow], face: css.width, logo: `${room}px` }
      })
      expect(look, `${id}: nothing stands behind the logo`).toEqual({ ground: 'rgba(0, 0, 0, 0)', radius: '0px', edge: ['0px', 'none'], face: '36px', logo: '36px' })
      // 쉬는 카드에는 상태 점이 없다
      await expect(card.getByTestId('node-status')).toHaveCount(0)
    }
  })

  test('forward edges curve, the parallel group carries one badge, and loops run around the band', async ({ page, request }) => {
    const team = featureDelivery()
    await open(page, request, team)
    const { nodes, edges } = await geometry(page)
    // 왼쪽에서 오른쪽 — Plan → (Build UI 위, Build API 아래) → Verify → Review, 가운데 줄은 두 갈래의 한가운데
    expect(nodes.plan.x).toBeLessThan(nodes.build_ui.x)
    expect(nodes.build_ui.x).toBe(nodes.build_api.x)
    expect(nodes.build_ui.x).toBeLessThan(nodes.verify.x)
    expect(nodes.verify.x).toBeLessThan(nodes.review.x)
    expect(nodes.build_ui.y).toBeLessThan(nodes.plan.y)
    expect(nodes.build_api.y).toBeGreaterThan(nodes.plan.y)
    expect(nodes.plan.y - nodes.build_ui.y).toBe(nodes.build_api.y - nodes.plan.y)
    // 정방향 다섯은 곡선이고 계산한 모양 그대로 그렸다(폴백 없음)
    for (const id of ['e0', 'e1', 'e2', 'e3', 'e4']) {
      expect(edges[id].shape, `${id} shape`).toBe('curve')
      expect(edges[id].routed, `${id} drawn from its computed shape`).toBe('1')
    }
    await expect(edgeOf(page, 'e0').locator('path.react-flow__edge-path')).toHaveAttribute('d', /^M [-\d.]+ [-\d.]+ C /)
    // 병렬 그룹으로 들어가는 갈래의 위쪽 엣지 하나에만 `||`
    expect(Object.entries(edges).filter(([, e]) => e.parallel).map(([id]) => id)).toEqual(['e0'])
    await expect(edgeOf(page, 'e0').getByTestId('edge-parallel').locator('title')).toHaveText('Runs in parallel')
    // 루프 — 검증의 되돌림은 Build API 아래를 돌며 `retry` 알약을 들고, Review → Plan 은 모든 카드 위로 돈다
    const bottom = Math.max(...Object.values(nodes).map((n) => n.y + n.h))
    const top = Math.min(...Object.values(nodes).map((n) => n.y))
    const retry = edges.e5
    expect([retry.shape, retry.label]).toEqual(['lane', 'retry'])
    expect(Math.max(...retry.pts.map((p) => p[1])), 'the retry lane runs under every card').toBeGreaterThan(bottom)
    const api = nodes.build_api, verify = nodes.verify
    expect(retry.pts[0][0]).toBeCloseTo(verify.x + verify.w / 2, 0)
    expect(retry.pts[0][1]).toBeCloseTo(verify.y + verify.h, 0)
    const last = retry.pts[retry.pts.length - 1]
    expect(last[0]).toBeCloseTo(api.x + api.w / 2, 0)
    expect(last[1]).toBeGreaterThanOrEqual(api.y + api.h - 4)
    const back = edges.e6
    expect([back.shape, back.label]).toEqual(['lane', null])
    expect(Math.min(...back.pts.map((p) => p[1])), 'the return runs over every card').toBeLessThan(top)
    expect(back.pts[0][0]).toBeCloseTo(nodes.review.x + nodes.review.w / 2, 0)
    // 루프는 잔 점선 · 회색이고 끝은 꺾쇠다
    const style = await edgeOf(page, 'e5').locator('path.react-flow__edge-path').evaluate((p) => ({ dash: p.style.strokeDasharray, stroke: p.style.stroke, marker: p.getAttribute('marker-end') }))
    expect(style.dash.replace(/px/g, '').replace(/,/g, ' ').replace(/\s+/g, ' ').trim()).toBe('2 3')
    expect(style.stroke).toBe('var(--color-edge)')
    expect(style.marker).toMatch(/type=arrow(?![a-z])/)
    // 어느 엣지도 남의 카드를 지나지 않는다
    const crossing = []
    team.graph.edges.forEach((e, i) => {
      for (const [id, n] of Object.entries(nodes)) {
        if (id === e.from || id === e.to) continue
        const hit = edges[`e${i}`].pts.find(([x, y]) => x > n.x + 1 && x < n.x + n.w - 1 && y > n.y + 1 && y < n.y + n.h - 1)
        if (hit) crossing.push(`e${i} crosses ${id}`)
      }
    })
    expect(crossing).toEqual([])
  })

  test('a run gives running cards a blue border and a ring dot, and the edges that fed them flow in blue', async ({ page, request }) => {
    test.skip(!MOCK, 'Presses Run — needs the NABLA_MOCK=1 backend (NABLA_MOCK_E2E=1).')
    test.setTimeout(180000)
    const team = featureDelivery()
    await open(page, request, team)
    // 프레임마다 도는 카드 · 흐르는 엣지 · 머리의 상태 글 · 도는 카드의 테두리 색과 점 모양을 적는다(mock 지연이 짧아도 놓치지 않게)
    await page.evaluate(() => {
      const blue = getComputedStyle(document.documentElement).getPropertyValue('--color-blue').trim()
      const probe = document.createElement('span')
      probe.style.color = blue
      document.body.appendChild(probe)
      const log = { frames: [], blue: getComputedStyle(probe).color }
      probe.remove()
      const tick = () => {
        const flow = document.querySelector('[data-testid="builder-studio"] .react-flow')
        if (flow) {
          const running = [...flow.querySelectorAll('.react-flow__node')].filter((el) => el.querySelector('[data-state="running"]'))
          log.frames.push({
            running: running.map((el) => el.getAttribute('data-id')).sort(),
            flowing: [...flow.querySelectorAll('[data-testid="edge-active"]')].map((p) => p.closest('.react-flow__edge').getAttribute('data-testid').replace('rf__edge-', '')).sort(),
            borders: running.map((el) => getComputedStyle(el.querySelector('[data-card-shape]')).borderTopColor),
            arcs: running.map((el) => !!el.querySelector('[data-testid="node-status"] .running-arc')),
            pill: flow.querySelector('[data-testid="canvas-header"] [data-testid="run-status"]')?.textContent || null,
          })
        }
        log.raf = requestAnimationFrame(tick)
      }
      window.__wfcLog = log
      tick()
    })
    await page.getByTestId('studio-run').click()
    const sheet = page.getByTestId('run-sheet')
    await sheet.getByPlaceholder('Describe the task for this team').fill('smoke: ship the feature')
    const posted = page.waitForResponse((res) => res.url().endsWith('/api/runs') && res.request().method() === 'POST', { timeout: 15000 })
    await sheet.getByRole('button', { name: 'Run', exact: true }).click()
    const { run_id: runId } = await (await posted).json()
    expect(runId).toBeTruthy()
    runs.push(runId)
    await expect(canvas(page).locator('.react-flow__node [data-state="done"]')).toHaveCount(5, { timeout: 120000 })
    await expect(canvas(page).getByTestId('canvas-header').getByTestId('run-status')).toHaveText('Completed', { timeout: 30000 })
    // 상태 표지는 알약도 상자도 아니다 - 판 · 테두리 없는 글이고 상태색은 앞의 점이 진다
    const status = await canvas(page).getByTestId('canvas-header').getByTestId('run-status')
      .evaluate((el) => { const cs = getComputedStyle(el); return { fill: cs.backgroundColor, border: parseFloat(cs.borderTopWidth) } })
    expect(status.fill).toBe('rgba(0, 0, 0, 0)')
    expect(status.border).toBe(0)
    // 상태 글은 머리 하나다 — 실행 띠에는 없다(D552)
    await expect(page.getByTestId('builder-studio').getByTestId('build-progress').getByTestId('run-status')).toHaveCount(0)
    const log = await page.evaluate(() => {
      const l = window.__wfcLog
      cancelAnimationFrame(l.raf)
      return { blue: l.blue, frames: l.frames }
    })
    const seen = (pred) => log.frames.some(pred)
    const key = (a) => a.join(',')
    test.info().annotations.push({ type: 'run frames', description: `${log.frames.length} frames` })
    // 두 갈래가 함께 돌고 Plan 에서 온 두 엣지가 흐른다 — 참조 그림의 순간
    expect(seen((f) => key(f.running) === 'build_api,build_ui' && key(f.flowing) === 'e0,e1'), 'both builds ran with e0 and e1 flowing').toBe(true)
    // 검증이 되돌린 회차 — Build API 로 오는 retry 엣지가 흐르고 Plan 의 엣지는 쉰다
    expect(seen((f) => key(f.running) === 'build_api' && key(f.flowing) === 'e5'), 'the retry lane flowed into Build API').toBe(true)
    // 어느 프레임에서도 흐르는 엣지는 도는 카드로 들어가는 엣지뿐이다
    const into = Object.fromEntries(team.graph.edges.map((e, i) => [`e${i}`, e.to]))
    expect(log.frames.filter((f) => f.flowing.some((id) => !f.running.includes(into[id]))).length, 'no edge flows into a card that is not running').toBe(0)
    // 도는 카드는 파란 테두리 · 고리 점이고 머리의 상태 글은 Running 이다
    const lit = log.frames.filter((f) => f.running.length)
    expect(lit.length).toBeGreaterThan(0)
    expect(lit.every((f) => f.borders.every((c) => c === log.blue)), 'running cards are blue').toBe(true)
    expect(lit.every((f) => f.arcs.every(Boolean)), 'running cards carry the turning arc').toBe(true)
    expect(seen((f) => f.pill === 'Running'), 'the header said Running').toBe(true)
    // 끝난 뒤 — 흐르는 엣지가 없고 카드마다 완료 상태(화면 읽기 프로그램용 글)
    await expect(canvas(page).getByTestId('edge-active')).toHaveCount(0)
    await expect(canvas(page).locator('[data-testid="node-status"][data-status="done"]')).toHaveCount(5)
    // 완료 카드에는 화면의 표지가 없다 — 쉬는 카드와 같은 모양이다(참조 그림의 Plan)
    await expect(canvas(page).locator('.react-flow__node').locator('.running-arc, [data-testid="node-state-word"]')).toHaveCount(0)
    const run = await (await request.get(`${API}/api/runs/${runId}`)).json()
    expect(run.mock_run).toBe(true)
  })
})
