import { openStudioTeam } from './studio.js'
// S10 build-canvas(2026-09-08) — n8n 식 캔버스 셋: 빈 출력 핸들의 `+` 가 새 블록을 오른쪽에 놓고 선을 잇는다,
// 데스크탑(상속) 노드의 인스펙터는 세부 모델·effort·권한을 비워 둔다(비우면 키가 없다 — 첫 줄은 실제로 도는 것, ux02-default-model),
// pty 노드가 있는 팀은 Run 이 pane 그리드를 스스로 연다(mock 인스턴스에서만 — 실모델을 부르지 않는다).
//
// ⚠️ 앞 둘은 상주(:5173 → :8000)에서 돈다 — 팀을 저장·편집만 하고 Run 은 안 누른다. 카드 부제 · 가족 판정은 서버가 주는
//    로스터 파생 칸(`effective_harness_mode`·`effective_transport`)이라 상주 backend 가 옛 코드면 여기서 빨강이다.
// ⚠️ 셋째는 Run 을 누르므로 `NABLA_MOCK_E2E=1` 없이는 skip — 돌리는 법은 team-run.spec.js 머리.
import { test, expect } from './nablaTest.js'
import { INSPECTOR } from './selectors.js'
import { openAgentPage, openAgentTeams } from './agentHub.js'
import { openAdvanced } from './agentsTab.js'
import { pickProvider } from './frame.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const MOCK = process.env.NABLA_MOCK_E2E === '1'

const team = (id, nodes, edges = []) => ({
  meta: { id, name: `S10 ${id}`, version: 1, status: 'draft' },
  graph: { nodes, edges, parallel_groups: [], final_output: nodes[nodes.length - 1].id },
  policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
})

async function openTeam(page, name) {
  await page.addInitScript(() => { try { for (const k of ['nabla.workspace', 'nabla.chat.workspace', 'nabla.run.workspace']) localStorage.removeItem(k) } catch {} })
  await page.goto('/')
  await openAgentTeams(page)
  await openStudioTeam(page, { label: name })
}

// Save 는 POST 응답을 기다린다 — "Saved" 알림(Toast)은 6초 살아 있어서 연달아 저장하면 앞 알림이 뒤 저장을 대신 통과시킨다
async function save(page) {
  const done = page.waitForResponse((r) => r.url().endsWith('/api/structures') && r.request().method() === 'POST', { timeout: 10000 })
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  expect((await done).ok()).toBeTruthy()
}

test.describe('S10 build-canvas', () => {
  test('the + on an empty output handle adds the next block to the right and wires a relay edge', async ({ page, request }) => {
    const id = 's10plus_' + Math.random().toString(36).slice(2, 8)
    const mk = await request.post(`${API}/api/structures`, { data: team(id, [
      { id: 'a', agent_ref: 'claude', role_prompt: 'first', role: { title: 'Planner' }, position: { x: 80, y: 120 } },
    ]) })
    expect(mk.ok()).toBeTruthy()
    try {
      await openTeam(page, `S10 ${id}`)
      const tileA = page.locator('.react-flow__node').filter({ hasText: 'Planner' }).first()
      await expect(tileA).toBeVisible({ timeout: 10000 })
      // 출력 핸들이 비어 있어도 쉴 때는 `+` 가 숨는다(D552 — 참조 그림의 쉬는 캔버스). 카드에 손을 올리면 서고, 누르면 툴바의 Node 메뉴가 열린다
      const plus = tileA.getByTestId('add-from-handle')
      await expect(plus).toBeHidden()
      await tileA.hover()
      await expect(plus).toBeVisible()
      await plus.click()
      await page.getByRole('button', { name: /^Codex\b/ }).first().click()
      await expect(page.locator('.react-flow__node')).toHaveCount(2)
      await expect(page.locator('.react-flow__edge')).toHaveCount(1)
      // 이제 a 의 출력 핸들은 차 있다 — `+` 는 늘 그려져 있지만 카드에 손이 오거나 고르기 전에는 숨는다(visibility: hidden, ui-overhaul §8.4).
      // 손을 올리면 다시 보인다. 새 노드는 오른쪽에 놓였다
      await expect(tileA.getByTestId('add-from-handle')).toBeHidden()
      await tileA.hover()
      await expect(tileA.getByTestId('add-from-handle')).toBeVisible()
      await save(page)
      const got = await (await request.get(`${API}/api/structures/${id}`)).json()
      expect(got.graph.nodes).toHaveLength(2)
      const added = got.graph.nodes.find((n) => n.id !== 'a')
      expect(added.agent_ref).toBe('codex')
      expect(added.position.x).toBeGreaterThan(got.graph.nodes.find((n) => n.id === 'a').position.x)
      expect(got.graph.edges).toEqual([{ from: 'a', to: added.id, transfer: { mode: 'relay', payload: 'full' } }])
    } finally {
      await request.delete(`${API}/api/structures/${id}`).catch(() => {})
    }
  })

  test("a desktop agent node's inspector leaves model, effort and permission on the agent's own setting", async ({ page, request }) => {
    const id = 's10own_' + Math.random().toString(36).slice(2, 8)
    const mk = await request.post(`${API}/api/structures`, { data: team(id, [
      { id: 'a', agent_ref: 'claude', role_prompt: 'first', role: { title: 'Planner' } },
    ]) })
    expect(mk.ok()).toBeTruthy()
    try {
      await openTeam(page, `S10 ${id}`)
      const tileA = page.locator('.react-flow__node').filter({ hasText: 'Planner' }).first()
      await expect(tileA).toBeVisible({ timeout: 10000 })
      await tileA.click()
      const inspector = page.locator(INSPECTOR)
      await expect(inspector.getByText(/^Role file/)).toBeVisible()   // 라벨만 — 설명은 ⓘ 안에 있다
      // 모델 · 강도 · 권한은 접힌 Advanced 안에 있다(ux07) - 연다
      await inspector.getByRole('button', { name: /^Advanced/ }).click()
      // 세부 모델 — 첫 항목은 에이전트의 자기 설정, 후보는 카탈로그 submodels. 옛 "Actual model (version)" 은 없다(중복 금지)
      // 후보 id 는 서버가 주는 목록에서 고른다 — 이 기계의 CLI 캐시가 목록을 덮어써 `claude-opus-5` 가 `claude-opus-5-5` 가
      // 되자 하드코딩한 옛 스펙이 늘 빨강이었다(D118 감사 중 실측).
      const catalog = await (await request.get(`${API}/api/registry/models`)).json()
      const subs = (catalog.find((m) => m.id === 'claude-code')?.submodels || []).filter((x) => x && x !== 'agent-default')
      const sub = subs.find((x) => /opus/.test(x)) || subs[0]
      expect(sub).toBeTruthy()
      const modelSel = inspector.locator('select').filter({ has: page.locator(`option[value="${sub}"]`) }).first()
      await expect(modelSel).toHaveValue('')
      // 비운 칸의 첫 줄은 실제로 도는 것(ux02-default-model) — 이 노드는 상속 claude 의 기본 전송로(터미널)로 돌고, 터미널 launch 가
      // 모델을 싣는 가족(로스터 응답의 `pty_carries`, 실측)이어야 카탈로그 기본이 채워진다. 아니면 CLI 자기 설정이다.
      const claudeRow = (await (await request.get(`${API}/api/registry/roster`)).json()).find((a) => a.id === 'claude')
      const claudeEntry = catalog.find((m) => m.id === 'claude-code')
      const terminal = claudeRow.effective_transport === 'pty'
      const named = !terminal || (claudeRow.pty_carries || []).includes('model')
      // 화면의 서브모델 이름 — lib/format.js `submodelLabel` 과 같은 규칙
      const shownName = (e, slug) => {
        const label = e?.submodel_labels?.[slug]
        return typeof label === 'string' && label.toLowerCase() !== slug.toLowerCase() ? label : slug
      }
      await expect(modelSel.locator('option').first()).toHaveText(
        named ? `Agent's setting (${shownName(claudeEntry, claudeEntry.default_submodel)})` : "CLI's own setting")
      await expect(modelSel.locator('option').first()).not.toContainText(/default/i)
      await expect(inspector.getByText('Actual model (version)')).toHaveCount(0)
      await expect(inspector.getByText('Model version')).toHaveCount(0)
      const permSel = inspector.locator('select').filter({ has: page.locator('option[value="plan"]') }).first()
      await expect(permSel.locator('option').first()).toHaveText('Agent default (Edits)')
      // 저장 — 비워 둔 칸은 키가 없다
      await inspector.getByRole('textbox', { name: 'Role title', exact: true }).fill('Planner two')
      await save(page)
      let got = await (await request.get(`${API}/api/structures/${id}`)).json()
      expect(got.graph.nodes[0].model).toBeUndefined()
      expect(got.graph.nodes[0].effort).toBeUndefined()
      expect(got.graph.nodes[0].permission).toBeUndefined()
      // 세부 모델을 고르면 `{id, submodel}` 로 통째 저장된다 — effort 는 그 모델의 목록
      await modelSel.selectOption(sub)
      const effSel = inspector.locator('select').filter({ has: page.locator('option[value="xhigh"]') }).first()
      // 고른 모델이 카탈로그 기본이 아니면 강도 기본은 짝이 아니라 안 실린다 — 첫 줄은 CLI 자기 설정
      await expect(effSel.locator('option').first()).toHaveText("CLI's own setting")
      await effSel.selectOption('high')
      await save(page)
      got = await (await request.get(`${API}/api/structures/${id}`)).json()
      expect(got.graph.nodes[0].model).toEqual({ id: 'claude-code', submodel: sub })
      expect(got.graph.nodes[0].effort).toBe('high')
      // 다시 비우면 키가 지워진다
      await modelSel.selectOption('')
      await effSel.selectOption('')
      await save(page)
      got = await (await request.get(`${API}/api/structures/${id}`)).json()
      expect(got.graph.nodes[0].model).toBeUndefined()
      expect(got.graph.nodes[0].effort).toBeUndefined()
    } finally {
      await request.delete(`${API}/api/structures/${id}`).catch(() => {})
    }
  })

  test('a raw claude-code node names the catalog model, marks its billing and sends no effort by default', async ({ page, request }) => {
    // raw 노드(agent_ref 없음)는 카탈로그 `cli_model` 로 돈다 — claude 는 usage credits 과금 표시가 붙은 Fable 이다(ux02-default-model
    // 평가 O1). 강도 첫 줄은 아무것도 안 보낸다는 뜻이고, raw 노드에는 카탈로그 기본 강도를 얹지 않는다.
    const id = 's10raw_' + Math.random().toString(36).slice(2, 8)
    const catalog = await (await request.get(`${API}/api/registry/models`)).json()
    const entry = catalog.find((m) => m.id === 'claude-code')
    expect(entry?.billing_notes?.[entry.cli_model]).toBeTruthy()
    const label = entry.submodel_labels?.[entry.cli_model]
    const shown = typeof label === 'string' && label.toLowerCase() !== entry.cli_model.toLowerCase() ? label : entry.cli_model
    const mk = await request.post(`${API}/api/structures`, { data: team(id, [
      { id: 'r', model: { id: 'claude-code' }, role_prompt: 'raw node', role: { title: 'Raw planner' } },
    ]) })
    expect(mk.ok()).toBeTruthy()
    try {
      await openTeam(page, `S10 ${id}`)
      const tile = page.locator('.react-flow__node').filter({ hasText: 'Raw planner' }).first()
      await expect(tile).toBeVisible({ timeout: 10000 })
      await tile.click()
      const inspector = page.locator(INSPECTOR)
      await inspector.getByRole('button', { name: /^Advanced/ }).click()
      const actual = inspector.locator('select').filter({ has: page.locator('option[value="__custom"]') }).first()
      await expect(actual).toHaveValue(entry.cli_model)
      await expect(actual.locator('option:checked')).toHaveText(`${shown} · may bill usage credits`)
      await expect(inspector.getByTestId('billing-mark')).toHaveText('May bill usage credits instead of your plan quota')
      const effort = inspector.locator('select').filter({ has: page.locator('option[value="xhigh"]') }).first()
      await expect(effort).toHaveValue('')
      await expect(effort.locator('option').first()).toHaveText("CLI's own setting")
    } finally {
      await request.delete(`${API}/api/structures/${id}`).catch(() => {})
    }
  })

  test('Agent Hub lists agents by roster name, never by the models.json id', async ({ page, request }) => {
    // 원천은 로스터, 표시는 name(S10). 홈의 Agents 는 사람이 지은 특화 에이전트의 카드뿐이고, 하네스의 기본 등록은 Providers 의 줄이다(D769).
    // 두 화면이 같은 규칙으로 싣는다(D705) - 씨앗은 모두 기본이라 특화 에이전트 하나를 지어 재고 지운다
    const id = 's10hub_' + Math.random().toString(36).slice(2, 8)
    const mk = await request.post(`${API}/api/registry/roster`, { data: { id, name: 'S10 hub agent', source: 'user', runtime: 'cli', harness_id: 'claude', agent_class: 'custom',
      engine: { command: 'claude', model_id: 'claude-code', args: ['{prompt}'] }, harness: {} } })
    expect(mk.ok(), await mk.text()).toBeTruthy()
    try {
      await page.goto('/')
      await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
      const roster = await (await request.get(`${API}/api/registry/roster`)).json()
      const agents = roster?.agents ?? roster
      const specialized = agents.filter((a) => a.specialized === true)
      const grid = page.getByTestId('agent-grid')
      await expect(grid.locator(`.agent-card[data-agent-id="${id}"] .hub-card-label`)).toHaveText('S10 hub agent')
      await expect(grid.locator('.agent-card')).toHaveCount(specialized.length)    // 특화 에이전트마다 카드 하나(Del 의 카드는 `.agent-card` 가 아니다)
      await expect(grid).not.toContainText('claude-code')          // models.json 의 id 는 안 보인다
      await expect(grid).not.toContainText(id)                     // 로스터의 id 도 글이 아니다

      await page.getByTestId('agent-hub-connect-open').click()
      const list = page.getByTestId('agent-hub-setup').getByTestId('connect-list')
      for (const a of agents.filter((one) => one.specialized !== true && one.runtime === 'cli')) {
        await expect(grid.locator(`[data-agent-id="${a.id}"]`), a.id).toHaveCount(0)
        const status = await (await request.get(`${API}/api/registry/roster/${a.id}/status`)).json()
        // 이 PC 에 있는 기본 에이전트마다 줄 하나다 - 홈에서 빠진 편이 서는 곳이다. 없는 CLI 는 줄이 아니라 `+` 의 타일이다
        if (status.installed) await expect(list.locator(`[data-agent-id="${a.id}"]`), a.id).toHaveCount(1, { timeout: 10000 })
      }
      await expect(list.locator(`[data-agent-id="${id}"]`)).toHaveCount(0)         // 특화 에이전트는 공급자가 아니다
      const detail = await pickProvider(page.getByTestId('agent-hub-setup'), 'sub-deepseek')   // 씨앗의 API 에이전트는 제 키가 든 줄의 상세에 타일로 선다(D760 · D769 · D880)
      await expect(detail.getByTestId('connect-agents').getByTestId('connect-other-agent-deepseek-v4-flash-open')).toContainText('DeepSeek Flash', { timeout: 10000 })
      await expect(page.getByTestId('connect-panes')).not.toContainText('deepseek-api')
    } finally {
      await request.delete(`${API}/api/registry/roster/${id}`).catch(() => {})
    }
  })

  test('the agent detail shows the Models row — Refresh models lives for a measured list command', async ({ page, request }) => {
    const st = await (await request.get(`${API}/api/registry/roster/agy/status`)).json()
    test.skip(!st.installed, 'Antigravity is not installed on this computer, so Providers offers Install instead of its page')
    await page.goto('/')
    await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
    await expect(page.getByTestId('agents-heading')).toBeVisible()
    // Antigravity — `agy models` 가 측정돼 있어 버튼이 산다(누르지는 않는다: 상주의 models.json 을 다시 쓴다). 기본 공급자라 Agents 묶음이 아니라
    // Providers 의 그 줄에서 연다(D705)
    const listed = await (await request.get(`${API}/api/registry/roster`)).json()
    await openAgentPage(page, (listed?.agents ?? listed).find((a) => a.id === 'agy'))
    // Models 줄은 Advanced 의 Technical details 안에 있다(UI5) - 펼친다
    await openAdvanced(page, 'agent-technical-details')
    const refresh = page.getByTestId('refresh-models')
    await expect(refresh).toBeVisible({ timeout: 10000 })
    await expect(page.getByText(/\d+ listed/)).toBeVisible()
    if (st.models_source) {
      await expect(refresh).toBeEnabled()
      await expect(page.getByText(`source: ${st.models_source}`)).toBeVisible()
    } else {
      await expect(refresh).toBeDisabled()
    }
  })

  test('Refresh models is disabled for an agent whose CLI has no list command, and says so', async ({ page }) => {
    // 목록 명령이 없는 dsh 에이전트 — 출하 dsh 시드가 D198 로 빠져 응답에 가짜 편을 하나 끼운다(어디에도 쓰지 않는다)
    const DSH = { id: 'dsh-fixture', name: 'Dsh fixture', runtime: 'dsh', engine: { model_id: 'dsh-fixture', preset: 'headless' }, source: 'user' }
    await page.route('**/api/registry/roster', async (route) => {
      if (route.request().method() !== 'GET') return route.continue()
      const res = await route.fetch()
      return route.fulfill({ response: res, json: [...(await res.json()), DSH] })
    })
    await page.route('**/api/registry/models', async (route) => {
      if (route.request().method() !== 'GET') return route.continue()
      const res = await route.fetch()
      return route.fulfill({ response: res, json: [...(await res.json()), {
        id: 'dsh-fixture', interface: 'cli', adapter: 'external', command: 'dsh', cli_model: 'deepseek-v4-flash', submodels: ['deepseek-v4-flash'] }] })
    })
    await page.route('**/api/registry/roster/dsh-fixture/status*', (route) => route.fulfill({
      json: { id: 'dsh-fixture', runtime: 'dsh', installed: true, logged_in: null, key: 'not_needed', terminal: false, models_source: null } }))
    await page.goto('/')
    await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
    await expect(page.getByTestId('agents-heading')).toBeVisible()
    // 비활성 + 사유는 title
    const dsh = page.locator('.agent-card').filter({ hasText: /Dsh fixture/ }).first()
    await dsh.getByRole('button', { name: /Dsh fixture/ }).first().click()
    await openAdvanced(page, 'agent-technical-details')
    await expect(page.getByTestId('refresh-models')).toBeDisabled({ timeout: 10000 })
    await expect(page.getByTestId('refresh-models')).toHaveAttribute('title', /No list command/)
  })

  test('Run opens the conversations by itself when the team has a terminal step (mock backend)', async ({ page, request }) => {
    test.skip(!MOCK, 'Presses Run — needs the NABLA_MOCK=1 backend. Set NABLA_MOCK_E2E=1 with NABLA_BASE_URL / NABLA_API_URL pointing at it.')
    const id = 's10auto_' + Math.random().toString(36).slice(2, 8)
    // claude 는 데스크탑 에이전트라 유효 전송로가 pty(로스터 파생 칸) — 노드는 transport 를 안 적는다
    const mk = await request.post(`${API}/api/structures`, { data: team(id, [
      { id: 'a', agent_ref: 'claude', role_prompt: 'say one sentence', role: { title: 'Solo' } },
    ]) })
    expect(mk.ok()).toBeTruthy()
    try {
      await openTeam(page, `S10 ${id}`)
      await expect(page.locator('.react-flow__node')).toHaveCount(1, { timeout: 10000 })
      await expect(page.getByTestId('run-view')).toHaveCount(0)
      await page.getByTestId('studio-run').click()
      const sheet = page.getByTestId('run-sheet')
      await sheet.getByPlaceholder('Describe the task for this team').fill('smoke: one sentence')
      const created = page.waitForResponse((r) => r.url().endsWith('/api/runs') && r.request().method() === 'POST', { timeout: 15000 })
      await sheet.getByRole('button', { name: 'Run', exact: true }).click()
      const { run_id: runId } = await (await created).json()
      expect(runId).toBeTruthy()
      // 보기 전환을 누르지 않았는데 Sessions 가 골라져 있고 그 단계의 대화가 열려 있다
      await expect(page.getByTestId('run-view-sessions')).toBeChecked({ timeout: 10000 })
      await expect(page.getByTestId('session')).toHaveAttribute('data-node', 'a')
      await expect(page.getByTestId('run-status')).toHaveText(/Completed/, { timeout: 60000 })
      const run = await (await request.get(`${API}/api/runs/${runId}`)).json()
      expect(run.mock_run).toBe(true)
    } finally {
      await request.delete(`${API}/api/structures/${id}`).catch(() => {})
    }
  })
})
