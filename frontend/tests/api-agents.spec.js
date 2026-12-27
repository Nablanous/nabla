import { openStudioTeam } from './studio.js'
// S13 api-agents — API 에이전트를 노드에 놓으면 카드 부제가 `API · <모델>` 이고 오른쪽에 기억 · 도구 수가 보이며(ui-overhaul §8.1 — 옛 타일의
// Model·Memory·Tools 칩 줄이 카드 안으로 들어왔다), 인스펙터 API 가족에 Model·Memory·Tools 절이 있다.
// 상주 인스턴스(:5173 → :8000) · Run 은 누르지 않는다(과금 0). 에이전트(models.json + 로스터)와 팀은 API 로 만들고 `finally` 에서 지운다 —
// registry/ 는 git 추적 대상이라 남기면 더러워진다(끝나고 `git status` 로 확인).
import { test, expect } from './nablaTest.js'
import { INSPECTOR } from './selectors.js'
import { openAgentTeams } from './agentHub.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'

test('an API agent on a node shows its model, memory and tools on the card and the inspector edits them', async ({ page, request }) => {
  const mid = 'e2e-api-' + Math.random().toString(36).slice(2, 8)
  const tid = 's13api_' + Math.random().toString(36).slice(2, 8)
  const entry = { id: mid, interface: 'api', provider: 'external', tier: 'mid', agentic: false, supports_session: false,
    api: { format: 'openai_compat', base_url: 'https://models.example.test/v1', api_key_env: null, model: 'e2e-model' },
    submodels: ['e2e-model', 'e2e-model-2'], notes: 'S13 e2e — deleted by the spec' }
  const mk = await request.post(`${API}/api/registry/models`, { data: entry })
  expect(mk.ok()).toBeTruthy()
  try {
    const team = {
      meta: { id: tid, name: `S13 ${tid}`, version: 1, status: 'draft' },
      graph: { nodes: [{ id: 'thinker', agent_ref: mid, role_prompt: 'think', role: { title: 'Thinker' }, memory: 'session', memory_window: 3, position: { x: 80, y: 120 } }],
        edges: [], parallel_groups: [], final_output: 'thinker' },
      policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
    }
    const mkTeam = await request.post(`${API}/api/structures`, { data: team })
    expect(mkTeam.ok()).toBeTruthy()
    try {
      await page.addInitScript(() => { try { for (const k of ['nabla.workspace', 'nabla.chat.workspace', 'nabla.run.workspace']) localStorage.removeItem(k) } catch {} })
      await page.goto('/')
      await openAgentTeams(page)
      await openStudioTeam(page, { label: `S13 ${tid}` })
      const tile = page.locator('.react-flow__node').filter({ hasText: 'Thinker' }).first()
      await expect(tile).toBeVisible({ timeout: 10000 })
      // 카드 안의 API 표지 — 모델은 부제(`API · <모델>`), 기억 · 도구는 낱말 없이 아이콘 + 수 둘(뜻은 툴팁 · 접근 이름이 말한다). 렌더링일 뿐, 노드는 하나다
      await expect(tile.getByText('API · E2e Model', { exact: true })).toBeVisible()
      const ports = tile.getByTestId('api-ports')
      await expect(ports).toBeVisible()
      // 이 노드는 memory: session · memory_window: 3 이고 MCP 서버가 없다
      const memory = ports.locator('[data-port="memory"]')
      const tools = ports.locator('[data-port="tools"]')
      await expect(memory).toHaveAttribute('title', 'Remembers the last 3 turns')
      await expect(memory).toHaveAttribute('aria-label', 'Remembers the last 3 turns')
      await expect(memory).toHaveText('3')
      await expect(tools).toHaveAttribute('title', '0 tool servers')
      await expect(tools).toHaveAttribute('aria-label', '0 tool servers')
      await expect(tools).toHaveText('0')
      await expect(ports.locator('[data-port]')).toHaveCount(2)
      await expect(ports).not.toContainText(/Model|Memory|Tools/)   // 옛 칩 줄의 낱말은 걷혔다
      await expect(page.locator('.react-flow__node')).toHaveCount(1)
      // 인스펙터 API 가족 — Model(목록 둘) · Memory(session · 창 3) · Tools(MCP 픽커)
      await tile.click()
      const insp = page.locator(INSPECTOR)
      // Model · Memory · Tools 는 접힌 Advanced 안의 묶음(Model · Execution)에 있다
      await insp.getByRole('button', { name: /^Advanced/ }).click({ timeout: 8000 })
      await expect(insp.getByTestId('api-sections')).toBeVisible({ timeout: 8000 })
      const model = insp.getByTestId('api-model').locator('select')
      await expect(model).toBeVisible()
      await expect(model.locator('option').first()).toHaveText('Agent default (e2e-model)')      // 첫 줄은 에이전트가 쓰는 모델의 이름이다
      await expect(insp.getByTestId('api-memory').locator('select')).toHaveValue('session')
      await expect(insp.getByTestId('api-memory-window').locator('input')).toHaveValue('3')
      await expect(insp.getByTestId('api-tools')).toBeVisible()
      // 데스크탑 전용 절은 없다 — Reasoning effort 필드는 API 가족에 안 뜬다
      await expect(insp.getByText('Reasoning effort', { exact: true })).toHaveCount(0)
      // 도구 서버를 직접 더하는 폼은 이름과 명령(또는 주소)뿐이다 - 날 자리표시(id · stdio · http · npx …)가 없다
      await insp.getByTestId('api-tools-add').click()
      const form = insp.getByTestId('api-tools-form')
      await expect(form.getByRole('textbox', { name: 'Server name' })).toBeVisible()
      await expect(form.getByRole('radio', { name: 'Local command' })).toBeChecked()
      await expect(form.getByRole('textbox', { name: 'Command' })).toBeVisible()
      // 명령 칸의 뜻은 칸 아래 줄이 아니라 칸의 툴팁이다
      await expect(form.getByRole('textbox', { name: 'Command' })).toHaveAttribute('title', 'The program that starts the server, with its options')
      await expect(form.getByText('The program that starts the server, with its options')).toHaveCount(0)
      await form.getByRole('radio', { name: 'Web address' }).check()
      await expect(form.getByRole('textbox', { name: 'Web address' })).toBeVisible()
      await expect(form.getByRole('textbox', { name: 'Command' })).toHaveCount(0)
      const text = await form.innerText()
      for (const raw of [/stdio/i, /\bhttp\b/i, /npx/i, /host\/mcp/i, /\bid\b/i]) expect(text).not.toMatch(raw)
      for (const input of await form.locator('input[type="text"], input:not([type])').all()) expect(await input.getAttribute('placeholder') || '').not.toMatch(/npx|host|stdio|\bid\b/i)
      await expect(form.getByRole('button', { name: 'Save server' })).toBeDisabled()               // 이름과 주소가 있어야 저장된다
      await form.getByRole('button', { name: 'Cancel' }).click()
      await expect(insp.getByTestId('api-tools-form')).toHaveCount(0)
    } finally {
      await request.delete(`${API}/api/structures/${tid}`)
    }
  } finally {
    await request.delete(`${API}/api/registry/roster/${mid}`).catch(() => {})
    await request.delete(`${API}/api/registry/models/${mid}`).catch(() => {})
  }
})

// 내 컴퓨터의 모델로 도는 에이전트는 API 가 아니라 다른 에이전트처럼 제 이름으로 선다(D768) - 역할을 적지 않으면 이름 한 줄이고, 옆 판은 도는 곳을 말한다.
test('an agent on a model of this computer stands on a node under its own name', async ({ page, request }) => {
  const mid = 'tiny_0_6b_' + Math.random().toString(36).slice(2, 8).replace(/^\d/, 'x')
  const tid = 's13local_' + Math.random().toString(36).slice(2, 8)
  const name = mid.replace('tiny_0_6b_', 'Tiny 0.6B ')
  const entry = { id: mid, name, interface: 'api', provider: 'external', tier: 'mid', agentic: false, supports_session: false,
    api: { format: 'openai_compat', base_url: 'http://127.0.0.1:9/v1', api_key_env: null, model: 'tiny:0.6b' }, submodels: ['tiny:0.6b'], notes: 'S13 e2e — deleted by the spec' }
  expect((await request.post(`${API}/api/registry/models`, { data: entry })).ok()).toBeTruthy()
  try {
    const node = (id, x) => ({ id, agent_ref: mid, role_prompt: 'think', position: { x, y: 120 } })
    const team = { meta: { id: tid, name: `S13 ${tid}`, version: 1, status: 'draft' },
      graph: { nodes: [node(mid, 80), node(`${mid}2`, 420)], edges: [{ from: mid, to: `${mid}2`, transfer: { mode: 'relay', payload: 'full' } }], parallel_groups: [], final_output: `${mid}2` },
      policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 } }
    const made = await request.post(`${API}/api/structures`, { data: team })
    expect(made.ok(), await made.text()).toBeTruthy()
    try {
      await page.addInitScript(() => { try { for (const k of ['nabla.workspace', 'nabla.chat.workspace', 'nabla.run.workspace']) localStorage.removeItem(k) } catch {} })
      await page.goto('/')
      await openAgentTeams(page)
      await openStudioTeam(page, { label: `S13 ${tid}` })
      const card = (id) => page.locator(`.react-flow__node[data-id="${id}"]`)
      await expect(card(mid).getByTestId('node-runner')).toHaveText(name)
      await expect(card(mid).getByText(name, { exact: true })).toHaveCount(1)                  // 같은 이름을 두 번 적지 않는다
      await expect(card(`${mid}2`).getByText(`${name} 2`, { exact: true })).toBeVisible()      // 둘째 노드는 번호가 붙는다
      await expect(page.getByTestId('api-ports')).toHaveCount(0)
      await expect(page.locator('.react-flow__node').getByText(/^API/)).toHaveCount(0)
      await card(mid).click()
      const row = page.locator(INSPECTOR).getByTestId('node-agent-row')
      await expect(row).toContainText('This computer')
      await expect(row).not.toContainText(mid)
      await expect(page.locator(INSPECTOR).getByRole('textbox', { name: 'Role title' })).toHaveAttribute('placeholder', name)
    } finally {
      await request.delete(`${API}/api/structures/${tid}`)
    }
  } finally {
    await request.delete(`${API}/api/registry/roster/${mid}`).catch(() => {})
    await request.delete(`${API}/api/registry/models/${mid}`).catch(() => {})
  }
})

// ── Add server: 이름이 겹치는 서버 ──────────────────────────────────────────────────────────────────────────────────────
// 인스펙터의 Add server 는 이름에서 id 를 짓는다. `Drive Work` 와 `Drive (Work)` 는 둘 다 drive-work 이고 한글 이름은 모두 server 인데, 서버 저장이 같은 id 를
// 갈아끼우던 때는 둘째가 첫째를 조용히 덮었다(리뷰 P1). 폼을 실제로 두 번 보내 본다. 이 절의 시험이 만든 서버는 끝에 지운다(registry/mcp.json 은 추적 파일이다).
const uid = () => Math.random().toString(36).slice(2, 8)
const mcpRows = async (request) => (await (await request.get(`${API}/api/mcp/servers`)).json()).servers
const OURS = /^(drive-work|drive-race|server)(-|$)/        // 이 절이 만들 수 있는 id 의 꼴 - 정리는 이것만 지운다

// API 에이전트 노드 하나가 든 팀을 Studio 에서 열고 인스펙터의 Tools 절(Advanced 안)까지 연다.
async function withToolsSection(page, request, fn) {
  const mid = 'e2e-api-' + uid()
  const tid = 's13srv_' + uid()
  const entry = { id: mid, interface: 'api', provider: 'external', tier: 'mid', agentic: false, supports_session: false,
    api: { format: 'openai_compat', base_url: 'http://127.0.0.1:9/v1', api_key_env: null, model: 'e2e-model' },
    submodels: ['e2e-model'], notes: 'S13 e2e — deleted by the spec' }
  expect((await request.post(`${API}/api/registry/models`, { data: entry })).ok()).toBeTruthy()
  const before = new Set((await mcpRows(request)).map((s) => s.id))
  try {
    const team = {
      meta: { id: tid, name: `S13 ${tid}`, version: 1, status: 'draft' },
      graph: { nodes: [{ id: 'thinker', agent_ref: mid, role_prompt: 'think', role: { title: 'Thinker' }, position: { x: 80, y: 120 } }],
        edges: [], parallel_groups: [], final_output: 'thinker' },
      policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
    }
    expect((await request.post(`${API}/api/structures`, { data: team })).ok()).toBeTruthy()
    try {
      await page.addInitScript(() => { try { for (const k of ['nabla.workspace', 'nabla.chat.workspace', 'nabla.run.workspace']) localStorage.removeItem(k) } catch {} })
      await page.goto('/')
      await openAgentTeams(page)
      await openStudioTeam(page, { label: `S13 ${tid}` })
      await page.locator('.react-flow__node').filter({ hasText: 'Thinker' }).first().click({ timeout: 10000 })
      const insp = page.locator(INSPECTOR)
      await insp.getByRole('button', { name: /^Advanced/ }).click({ timeout: 8000 })
      await expect(insp.getByTestId('api-tools')).toBeVisible({ timeout: 8000 })
      await fn(insp, before)
    } finally {
      await request.delete(`${API}/api/structures/${tid}`)
    }
  } finally {
    // 이 시험이 새로 만든 서버만 지운다(처음부터 있던 서버 · 다른 꼴의 id 는 건드리지 않는다)
    for (const row of await mcpRows(request)) if (!before.has(row.id) && OURS.test(row.id)) await request.delete(`${API}/api/mcp/servers/${row.id}`).catch(() => {})
    await request.delete(`${API}/api/registry/roster/${mid}`).catch(() => {})
    await request.delete(`${API}/api/registry/models/${mid}`).catch(() => {})
  }
}

// 폼을 열고(이미 열려 있으면 그대로) 채운다 - web 이면 Web address, 아니면 Local command
async function fillServer(insp, { name, web, command }) {
  const form = insp.getByTestId('api-tools-form')
  if (!(await form.count())) await insp.getByTestId('api-tools-add').click()
  await form.getByRole('textbox', { name: 'Server name' }).fill(name)
  if (web) {
    await form.getByRole('radio', { name: 'Web address' }).check()
    await form.getByRole('textbox', { name: 'Web address' }).fill(web)
  } else {
    await form.getByRole('radio', { name: 'Local command' }).check()
    await form.getByRole('textbox', { name: 'Command' }).fill(command)
  }
  return form
}
// 저장 단추를 누르고 서버가 끝까지 답한 뒤 폼이 닫히길 기다린다(저장 요청은 겹침이면 다시 가므로 마지막 답을 돌려준다)
async function submitServer(page, form, insp) {
  const answered = []
  const watch = (r) => { if (r.url().includes('/api/mcp/servers') && r.request().method() === 'POST') answered.push(r.status()) }
  page.on('response', watch)
  try {
    await form.getByRole('button', { name: 'Save server' }).click()
    await expect(insp.getByTestId('api-tools-form')).toHaveCount(0, { timeout: 10000 })
  } finally {
    page.off('response', watch)
  }
  return answered
}

test('two tool servers whose names collide both survive: the second gets its own ID instead of replacing the first', async ({ page, request }) => {
  await withToolsSection(page, request, async (insp, before) => {
    // 로마자 이름 둘 - `Drive Work` 와 `Drive (Work)` 는 같은 id 후보(drive-work)가 된다
    expect(await submitServer(page, await fillServer(insp, { name: 'Drive Work', web: 'http://127.0.0.1:9/drive-one' }), insp)).toEqual([200])
    expect(await submitServer(page, await fillServer(insp, { name: 'Drive (Work)', web: 'http://127.0.0.1:9/drive-two' }), insp)).toEqual([200])
    const fresh = (await mcpRows(request)).filter((s) => !before.has(s.id))
    expect(fresh.map((s) => s.name).sort()).toEqual(['Drive (Work)', 'Drive Work'])     // 하나가 아니라 둘이다
    const one = fresh.find((s) => s.name === 'Drive Work')
    const two = fresh.find((s) => s.name === 'Drive (Work)')
    expect(one.id).not.toBe(two.id)
    expect(one.url).toBe('http://127.0.0.1:9/drive-one')            // 첫 서버의 주소는 둘째가 덮지 못했다
    expect(two.url).toBe('http://127.0.0.1:9/drive-two')
    if (!before.has('drive-work') && !before.has('drive-work-2')) expect([one.id, two.id]).toEqual(['drive-work', 'drive-work-2'])
    // 화면 - 두 서버가 모두 목록에 있고 이 노드가 둘 다 쓴다
    const tools = insp.getByTestId('api-tools')
    await expect(tools.getByRole('switch', { name: 'Drive Work' })).toBeChecked()
    await expect(tools.getByRole('switch', { name: 'Drive (Work)' })).toBeChecked()

    // 한글 이름 둘 - 쓸 수 있는 글자가 없어 둘 다 `server` 가 되는 이름. 이번에는 Local command 로
    expect(await submitServer(page, await fillServer(insp, { name: '파일 서버', command: 'node' }), insp)).toEqual([200])
    expect(await submitServer(page, await fillServer(insp, { name: '다른 서버', command: 'node --version' }), insp)).toEqual([200])
    const korean = (await mcpRows(request)).filter((s) => !before.has(s.id) && /^server(-\d+)?$/.test(s.id))
    expect(korean.map((s) => s.name).sort()).toEqual(['다른 서버', '파일 서버'].sort())
    expect(new Set(korean.map((s) => s.id)).size).toBe(2)
    expect(korean.find((s) => s.name === '파일 서버').command).toBe('node')
    expect(korean.find((s) => s.name === '다른 서버').args).toEqual(['--version'])
  })
})

test('a tool server another session created a moment ago is not overwritten: the form tries the next free ID', async ({ page, request }) => {
  const token = uid()
  const taken = `drive-race-${token}`                                // 이름 `Drive Race <token>` 이 짓는 id
  await withToolsSection(page, request, async (insp, before) => {
    await expect(insp.getByTestId('api-tools').getByText('Loading…')).toHaveCount(0)
    const form = await fillServer(insp, { name: `Drive Race ${token}`, web: 'http://127.0.0.1:9/mine' })
    // 폼의 서버 목록은 이미 읽혔다 - 그 뒤에 다른 곳이 같은 id 를 만든다(폼의 목록은 낡았다)
    const made = await request.post(`${API}/api/mcp/servers?create=1`, { data: { id: taken, name: 'Someone else', transport: 'http', url: 'http://127.0.0.1:9/theirs' } })
    expect(made.ok()).toBeTruthy()
    expect(await submitServer(page, form, insp)).toEqual([409, 200])      // 서버가 겹침을 거절하고, 폼이 다음 빈 id 로 다시 보냈다
    const fresh = (await mcpRows(request)).filter((s) => !before.has(s.id))
    const theirs = fresh.find((s) => s.id === taken)
    const mine = fresh.find((s) => s.id === `${taken}-2`)
    expect(theirs.name).toBe('Someone else')                          // 남의 서버는 그대로다
    expect(theirs.url).toBe('http://127.0.0.1:9/theirs')
    expect(mine.name).toBe(`Drive Race ${token}`)
    expect(mine.url).toBe('http://127.0.0.1:9/mine')
    await expect(insp.getByTestId('api-tools').getByText('already exists')).toHaveCount(0)     // 다시 보내 성공했으니 오류 줄은 없다
  })
})

// 끝난 모델을 적은 노드 - 고르는 목록에는 없지만, 이미 적은 값은 그대로 보이고 저장된 팀도 바뀌지 않는다
test('a node on a model that ended keeps showing it, and no list offers it', async ({ page, request }) => {
  const mid = 'e2e-ended-' + Math.random().toString(36).slice(2, 8)
  const tid = 's13ended_' + Math.random().toString(36).slice(2, 8)
  const ended = ['o3-deep-research', 'o4-mini-deep-research']
  const entry = { id: mid, interface: 'api', provider: 'external', tier: 'mid', agentic: false, supports_session: false,
    api: { format: 'openai_compat', base_url: 'https://models.example.test/v1', api_key_env: null, model: 'e2e-model' },
    submodels: ['e2e-model', 'e2e-model-2'], notes: 'S13 e2e — deleted by the spec' }
  expect((await request.post(`${API}/api/registry/models`, { data: entry })).ok()).toBeTruthy()
  try {
    const node = (id, x, more) => ({ id, role_prompt: 'think', role: { title: id }, position: { x, y: 120 }, ...more })
    const team = { meta: { id: tid, name: `S13 ${tid}`, version: 1, status: 'draft' },
      graph: { nodes: [node('named', 80, { model: { id: 'openai-deep-research', submodel: ended[0] } }), node('unnamed', 420, { model: { id: 'openai-deep-research' } }),
        node('live', 760, { model: { id: mid, submodel: 'e2e-model' } }), node('dropped', 1100, { agent_ref: mid, model: { id: mid, submodel: 'e2e-gone' } })],
        edges: [], parallel_groups: [], final_output: 'dropped' },
      policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 } }
    const made = await request.post(`${API}/api/structures`, { data: team })
    expect(made.ok(), await made.text()).toBeTruthy()
    try {
      const before = await (await request.get(`${API}/api/structures/${tid}`)).json()
      await page.addInitScript(() => { try { for (const k of ['nabla.workspace', 'nabla.chat.workspace', 'nabla.run.workspace']) localStorage.removeItem(k) } catch {} })
      await page.goto('/')
      await openAgentTeams(page)
      await openStudioTeam(page, { label: `S13 ${tid}` })
      const insp = page.locator(INSPECTOR)
      const open = async (title) => {
        await page.locator(`.react-flow__node[data-id="${title}"]`).click()
        const advanced = insp.getByRole('button', { name: /^Advanced/ })
        await expect(advanced).toBeVisible({ timeout: 8000 })
        if (await advanced.getAttribute('aria-expanded') !== 'true') await advanced.click()
      }
      // 이름을 적은 노드 - 직접 적은 이름으로 그대로 보인다
      await open('named')
      await expect(insp.getByRole('textbox', { name: 'Model name' }).or(insp.getByPlaceholder('Model name'))).toHaveValue(ended[0])
      // 비운 노드 - 도는 기본 모델이 지금 값으로 보인다
      await open('unnamed')
      const version = insp.getByRole('combobox', { name: 'Model version' })
      await expect(version).toHaveValue(ended[1])
      await expect(version.locator('option:checked')).toHaveText(`${ended[1]} (not in the list)`)
      // 살아 있는 모델의 노드 - 끝난 행도 이름도 고를 수 없다
      await open('live')
      await expect(insp.getByRole('combobox', { name: 'Model version' })).toHaveValue('e2e-model')
      const offered = await insp.locator('option').evaluateAll((all) => all.map((o) => `${o.value} ${o.textContent}`).join('\n'))
      expect(offered).toContain(mid)
      expect(offered).not.toMatch(/deep-research|deep research/i)
      // 에이전트 노드가 적은 모델이 목록에서 빠졌다 - 에이전트의 기본으로 바뀐 것처럼 보이지 않는다
      await open('dropped')
      await expect(insp.getByTestId('api-model').locator('select')).toHaveValue('e2e-gone')
      const after = await (await request.get(`${API}/api/structures/${tid}`)).json()
      expect(after.graph.nodes.map((n) => n.model)).toEqual(before.graph.nodes.map((n) => n.model))
    } finally {
      await request.delete(`${API}/api/structures/${tid}`)
    }
  } finally {
    await request.delete(`${API}/api/registry/roster/${mid}`).catch(() => {})
    await request.delete(`${API}/api/registry/models/${mid}`).catch(() => {})
  }
})
