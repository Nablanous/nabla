// BS1의 표면 경계와 저장본 실행 계약. 모델 호출은 격리 mock 서버에서만 한다.
import { test, expect } from './nablaTest.js'
import { removeTeam, removeRun } from './cleanup.js'
import { UNTITLED_TEAM, answerTeamName, expectStudioSaved, expectStudioTeamId, nameStudioTeam, newStudioTeam, openStudioTeam, openTeamSettings, pickStudioTeam, saveState, teamSwitcher, teamName, studioTeamId } from './studio.js'
import { selectTeam, agentHubTab, openAgentHub, openAgentTeams, routinesTab, teamAction } from './agentHub.js'
import { openCreateAgent } from './addAgent.js'
import { expectRosterLoaded } from './frame.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const document = (id) => ({
  meta: { id, name: `Studio ${id}`, version: 1, status: 'draft', description: 'Saved description' },
  graph: { nodes: [{ id: 'writer', agent_ref: 'claude', role_prompt: 'Saved instructions', output_contract: 'prose' }],
    edges: [], parallel_groups: [], final_output: 'writer' },
  policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
})
const studio = (page) => page.getByTestId('builder-studio')
// 새 팀은 이름을 묻지 않고 `Untitled team` 로 열린다(D532)
async function newTeam(page) {
  await page.goto('/')
  await newStudioTeam(page)
}
async function addAgent(page) {
  await studio(page).getByRole('button', { name: 'Add node', exact: true }).click()
  await page.getByRole('dialog', { name: 'Add node' }).locator('[data-agent-id="claude"]').click()
}

test('new team opens the studio without a name, and the first Save asks the name and shows it in the team list', async ({ page, request }) => {
  const name = `Studio new ${Date.now().toString(36)}`
  let id
  try {
    await newTeam(page)
    await expect(teamName(page)).toHaveText(UNTITLED_TEAM)
    expect(await studioTeamId(page)).toMatch(/^draft_/)                         // 자리표 id - 저장된 팀과 겹치지 않는다
    await teamSwitcher(page).click()                                            // 저장 전이라 고르기 목록의 그 줄에 `Unsaved` 가 붙는다
    await expect(studio(page).locator('[role="option"][aria-selected="true"]')).toContainText('Unsaved')
    await page.keyboard.press('Escape')
    await addAgent(page)
    // Cancel 이면 쓰지 않는다
    await studio(page).getByRole('button', { name: 'Save', exact: true }).click()
    const ask = page.getByTestId('ask-box')
    await ask.getByRole('button', { name: 'Cancel', exact: true }).click()
    await expect(ask).toHaveCount(0)
    await expect(saveState(page)).toHaveAttribute('data-dirty', 'true')
    // 이름 상자는 지금 이름을 골라 둔 채 뜬다 - 치면 바뀐다
    const saved = page.waitForResponse((r) => r.url().endsWith('/api/structures') && r.request().method() === 'POST')
    await studio(page).getByRole('button', { name: 'Save', exact: true }).click()
    await expect(ask.getByRole('textbox', { name: 'Name this team', exact: true })).toHaveValue(UNTITLED_TEAM)
    await answerTeamName(page, name)
    const doc = await (await saved).json()
    id = doc.meta.id
    expect(doc.meta.name).toBe(name)
    expect(id).toBe(name.toLowerCase().replace(/[^a-z0-9]+/g, '_'))             // id 는 지은 이름에서 나온다(열 때의 자리표가 아니다)
    await expectStudioTeamId(page, id)
    await expect(teamName(page)).toHaveText(name)
    await expectStudioSaved(page)
    await expect(studio(page).getByTestId('studio-save')).toHaveCount(0)        // 바뀐 것이 없으면 Save 단추는 없다
    // 첫 저장이 id 를 지어도 되돌리기 이력은 남는다 - 되돌린 캔버스도 그 id 이고, 다시 저장해도 이름을 묻지 않는다
    await studio(page).getByRole('button', { name: 'Undo', exact: true }).click()
    await expect(studio(page).locator('.react-flow__node')).toHaveCount(0)
    await expectStudioTeamId(page, id)
    await studio(page).getByRole('button', { name: 'Redo', exact: true }).click()
    await expect(studio(page).locator('.react-flow__node')).toHaveCount(1)
    await expectStudioSaved(page)
    await studio(page).getByTestId('studio-close').click()
    await expect(page.getByTestId('team-list').getByText(name, { exact: true })).toBeVisible()
  } finally { if (id) await removeTeam(request, id) }
})

test('a name changed in Team settings while the first save is pending wins over the name given to that save', async ({ page, request }) => {
  const stamp = Date.now().toString(36)
  const given = `Studio given ${stamp}`
  const changed = `Studio changed ${stamp}`
  let id = null
  let posted = false
  let release
  const gate = new Promise((resolve) => { release = resolve })
  try {
    await newTeam(page)
    await addAgent(page)
    // 저장 응답을 붙잡아 둔다 - 서버에는 이미 쓰였고, 화면은 응답을 기다린다
    await page.route('**/api/structures', async (route) => {
      if (route.request().method() !== 'POST') return route.fallback()
      const response = await route.fetch()
      id = (await response.json()).meta.id
      posted = true
      await gate
      return route.fulfill({ response })
    })
    await studio(page).getByRole('button', { name: 'Save', exact: true }).click()
    await answerTeamName(page, given)
    await expect.poll(() => posted).toBe(true)
    await nameStudioTeam(page, changed)
    release()                                                                    // 이 뒤의 POST 는 열린 문을 곧바로 지난다
    // 응답이 와도 기다리는 사이 바꾼 이름이 남는다 - id 는 첫 저장이 지은 것이고, 바꾼 이름은 아직 저장되지 않은 편집이다
    await expectStudioTeamId(page, id)
    await expect(teamName(page)).toHaveText(changed)
    await expect(saveState(page)).toHaveAttribute('data-dirty', 'true')
    expect((await (await request.get(`${API}/api/structures/${id}`)).json()).meta.name).toBe(given)
    // 되돌리기는 이름을 바꾸기 전, 저장한 이름으로 간다
    await studio(page).getByRole('button', { name: 'Undo', exact: true }).click()
    await expect(teamName(page)).toHaveText(given)
    await studio(page).getByRole('button', { name: 'Redo', exact: true }).click()
    await expect(teamName(page)).toHaveText(changed)
    // 다음 Save 는 묻지 않고 같은 id 에 바꾼 이름을 쓴다
    await studio(page).getByRole('button', { name: 'Save', exact: true }).click()
    await expectStudioSaved(page)
    await expect(page.getByTestId('ask-box')).toHaveCount(0)
    expect((await (await request.get(`${API}/api/structures/${id}`)).json()).meta.name).toBe(changed)
  } finally { release(); if (id) await removeTeam(request, id) }
})

test('a first save that answers after a new canvas was opened leaves that canvas new, so its first Save still asks the name', async ({ page, request }) => {
  const stamp = Date.now().toString(36)
  const first = `Studio first ${stamp}`
  const second = `Studio second ${stamp}`
  const ids = []
  let release
  const gate = new Promise((resolve) => { release = resolve })
  try {
    await newTeam(page)
    await addAgent(page)
    await page.route('**/api/structures', async (route) => {
      if (route.request().method() !== 'POST') return route.fallback()
      const response = await route.fetch()
      ids.push((await response.json()).meta.id)
      await gate
      return route.fulfill({ response })
    })
    await studio(page).getByRole('button', { name: 'Save', exact: true }).click()
    await answerTeamName(page, first)
    await expect.poll(() => ids.length).toBe(1)
    // 응답을 기다리는 사이 새 캔버스를 연다 - 저장 표지가 아직 서지 않았으니 버릴지 묻는다
    await teamSwitcher(page).click()
    await studio(page).getByTestId('team-switcher-new').click()
    await page.getByTestId('ask-box').getByRole('button', { name: 'Discard', exact: true }).click()
    await expect(teamName(page)).toHaveText(UNTITLED_TEAM)
    const draft = await studioTeamId(page)
    expect(draft).toMatch(/^draft_/)
    release()                                                                    // 이 뒤의 POST 는 열린 문을 곧바로 지난다
    // 늦은 응답은 서버에 쓴 것만 알리고 새 캔버스를 건드리지 않는다
    await expect(page.getByText(`Saved "${first}"`, { exact: true })).toBeVisible()
    await expectStudioTeamId(page, draft)
    await expect(teamName(page)).toHaveText(UNTITLED_TEAM)
    // 새 캔버스의 첫 Save 는 여전히 이름을 묻고, id 는 그 이름에서 나온다
    await addAgent(page)
    await studio(page).getByRole('button', { name: 'Save', exact: true }).click()
    await answerTeamName(page, second)
    await expect.poll(() => ids.length).toBe(2)
    expect(ids[1]).toBe(second.toLowerCase().replace(/[^a-z0-9]+/g, '_'))
    await expectStudioTeamId(page, ids[1])
    await expectStudioSaved(page)
  } finally { release(); for (const id of ids) await removeTeam(request, id) }
})

test('a first save still lands on its canvas when opening another team fails while it is pending', async ({ page, request }) => {
  const GHOST = 'ghost_team_e2e_pending'
  const name = `Studio pending open ${Date.now().toString(36)}`
  let id = null
  let release
  const gate = new Promise((resolve) => { release = resolve })
  try {
    await newTeam(page)
    await addAgent(page)
    // 목록에 열면 404 인 팀 하나를 끼우고, 저장 응답은 붙잡아 둔다
    await page.route('**/api/structures', async (route) => {
      const method = route.request().method()
      if (method === 'GET') {
        const response = await route.fetch()
        const rows = await response.json()
        rows.push({ meta: { id: GHOST, name: 'Ghost team', version: 1, status: 'draft' }, graph: { nodes: [], edges: [] }, policy: {}, source: 'saved' })
        return route.fulfill({ response, json: rows })
      }
      if (method !== 'POST') return route.fallback()
      const response = await route.fetch()
      id = (await response.json()).meta.id
      await gate
      return route.fulfill({ response })
    })
    await page.route(`**/api/structures/${GHOST}`, (route) => route.fulfill({ status: 404, json: { detail: 'Structure not found' } }))
    await studio(page).getByRole('button', { name: 'Save', exact: true }).click()
    await answerTeamName(page, name)
    await expect.poll(() => id).not.toBeNull()
    // 기다리는 사이 다른 팀을 열려다(버리기 확인) 열기가 실패한다 - 캔버스는 그대로다
    await pickStudioTeam(page, GHOST)
    await page.getByTestId('ask-box').getByRole('button', { name: 'Discard', exact: true }).click()
    await expect(page.getByTestId('build-error')).toContainText('This team was deleted or never saved')
    release()
    // 그 캔버스의 저장 응답은 버려지지 않는다 - 이름에서 지은 id 를 얻고 저장된 상태다(버리면 자리표 id 로 남아 다음 Save 가 하나 더 만든다)
    await expectStudioTeamId(page, id)
    await expect(teamName(page)).toHaveText(name)
    await expectStudioSaved(page)
  } finally {
    release()
    await page.unrouteAll({ behavior: 'ignoreErrors' })                         // 폴링 GET 이 처리기 안에 있어도 닫기가 그 응답을 기다리지 않게
    if (id) await removeTeam(request, id)
  }
})

test('edit opens the studio on that team, marks it in the Workflows list, and a trip to Skills keeps the canvas', async ({ page, request }) => {
  const id = `bs1edit_${Date.now().toString(36)}`
  await request.post(`${API}/api/structures`, { data: document(id) })
  try {
    await page.goto('/')
    await openStudioTeam(page, id)
    await expectStudioTeamId(page, id)
    await expect(studio(page).locator('.react-flow__node')).toHaveCount(1)
    await expect(studio(page).getByTestId(`workflow-row-${id}`)).toHaveAttribute('aria-current', 'true')   // 사이드바의 Workflows 목록에서 고른 줄이다(D698)
    // 보기 전환은 묻지 않고, 돌아오면 같은 캔버스가 그대로다 - 목록의 줄을 다시 눌러도 같은 흐름이라 새로 올리지 않는다
    await studio(page).getByTestId('studio-view-skills').click()
    await expect(studio(page)).toHaveAttribute('data-mode', 'skills')
    await studio(page).getByTestId('studio-view-workflows').click()
    await expect(page.getByTestId('ask-box')).toHaveCount(0)
    await expectStudioTeamId(page, id)
    await studio(page).getByTestId(`workflow-row-${id}`).click()
    await expectStudioTeamId(page, id)
    await expect(page.getByTestId('ask-box')).toHaveCount(0)
  } finally { await removeTeam(request, id) }
})

test('closing with unsaved changes asks first', async ({ page }) => {
  await newTeam(page)
  await addAgent(page)
  await studio(page).getByTestId('studio-close').click()
  await expect(page.getByTestId('ask-box')).toContainText('You have unsaved changes.')
  await page.getByTestId('ask-box').getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(studio(page)).toBeVisible()
  await studio(page).getByTestId('studio-close').click()
  await page.getByTestId('ask-box').getByRole('button', { name: 'Discard', exact: true }).click()
  await expect(studio(page)).toHaveCount(0)
})

test('team detail does not advertise a routines link or scan the system inventory', async ({ page, request }) => {
  const id = `bs1routines_${Date.now().toString(36)}`
  await request.post(`${API}/api/structures`, { data: document(id) })
  const inventory = []
  page.on('request', (request) => {
    if (new URL(request.url()).pathname === '/api/automations') inventory.push(request.url())
  })
  try {
    await page.goto('/')
    await openAgentTeams(page)
    await selectTeam(page, id)
    const detail = page.getByTestId('team-detail')
    await expect(detail).toBeVisible()
    await expect(detail.getByRole('button', { name: /^Routines/ })).toHaveCount(0)
    expect(inventory).toEqual([])
  } finally { await removeTeam(request, id) }
})

test('team detail fetches only the five latest runs', async ({ page, request }) => {
  const id = `bs1history_${Date.now().toString(36)}`
  await request.post(`${API}/api/structures`, { data: document(id) })
  const limits = []
  await page.route('**/api/runs?*', (route) => {
    const url = new URL(route.request().url())
    if (url.searchParams.get('structure_id') !== id) return route.continue()
    limits.push(`${url.searchParams.get('limit')}:${url.searchParams.get('offset')}`)
    return route.fulfill({ json: { total: 5000, runs: Array.from({ length: 5 }, (_, i) => ({ run_id: `history_run_${i}`, status: 'completed', rating: 5 - i,
      timestamp: new Date(Date.now() - i * 60_000).toISOString() })) } })
  })
  try {
    await page.goto('/')
    await openAgentTeams(page)
    await selectTeam(page, id)
    // 최근 run 은 상세의 Runs 보기에 있다(D528)
    await page.getByTestId('team-recent-runs').locator('summary').click()
    const recent = page.getByTestId('team-detail').getByTestId('team-recent-run')
    await expect(recent).toHaveCount(5)
    await expect(recent.first()).toContainText('Completed')
    await expect(recent.nth(2)).toHaveAttribute('data-run-id', 'history_run_2')
    await expect(page.getByTestId('team-detail')).not.toContainText('history_run_')
    expect(limits.length).toBeGreaterThan(0)
    expect(new Set(limits)).toEqual(new Set(['5:0']))
  } finally { await page.unrouteAll(); await removeTeam(request, id) }
})

test('a failed team action says what failed in one line', async ({ page, request }) => {
  const id = `bs1fail_${Date.now().toString(36)}`
  await request.post(`${API}/api/structures`, { data: document(id) })
  await page.route(`**/api/structures/${id}/export`, (route) => route.fulfill({ status: 404, json: { detail: 'Team no longer exists' } }))
  try {
    await page.goto('/')
    await openAgentTeams(page)
    await teamAction(page, `Studio ${id}`, 'Export agent team')        // 홈 카드의 메뉴 항목이라(D708) 답은 홈의 토스트로 온다 - 상세의 한 줄(`team-message`)은 상세에서 한 일의 답이다
    const note = page.getByTestId('toast')
    await expect(note).toHaveAttribute('role', 'alert')
    await expect(note.locator('.notice-title')).toHaveText("Couldn't export the team — team no longer exists")
    await expect(note).not.toContainText('Export failed')
    await expect(note.getByRole('button', { name: 'Details', exact: true })).toHaveCount(0)
    await note.getByRole('button', { name: 'Dismiss', exact: true }).click()
    await expect(note).toHaveCount(0)
  } finally { await page.unrouteAll(); await removeTeam(request, id) }
})

test('team tab run sends the saved version', async ({ page, request }) => {
  test.skip(process.env.NABLA_MOCK_E2E !== '1', 'Runs a team on an isolated mock backend')
  const id = `bs1run_${Date.now().toString(36)}`
  const created = await request.post(`${API}/api/structures`, { data: document(id) })
  const saved = await created.json()
  let runId
  try {
    await page.goto('/')
    await openStudioTeam(page, id)
    await openTeamSettings(page)
    await studio(page).locator('[data-testid="inspector"] textarea').first().fill('Unsaved studio description')
    await openAgentTeams(page)
    await selectTeam(page, id)
    await expect(page.getByTestId('team-detail').getByText('Saved description', { exact: true })).toBeVisible()
    await expect(page.getByTestId('agent-teams').getByTestId('inspector')).toHaveCount(0)
    await page.getByTestId('team-detail').getByRole('button', { name: 'Run with team', exact: true }).click()
    await expect(page.getByText('Runs the saved version', { exact: true })).toBeVisible()
    // 상세를 연 뒤 다른 작성자가 저장한 판도 실행 직전 GET으로 받아야 한다.
    const updated = structuredClone(saved)
    updated.meta.description = 'Updated saved description'
    updated.graph.nodes[0].role_prompt = 'Updated saved instructions'
    const resaved = await request.post(`${API}/api/structures`, { data: updated })
    expect(resaved.ok()).toBeTruthy()
    const latest = await resaved.json()
    await page.getByTestId('run-sheet').getByLabel('Task', { exact: true }).fill('Check saved team')
    const post = page.waitForRequest((r) => r.url().endsWith('/api/runs') && r.method() === 'POST')
    const response = page.waitForResponse((r) => r.url().endsWith('/api/runs') && r.request().method() === 'POST')
    await page.getByTestId('run-sheet').getByRole('button', { name: 'Run', exact: true }).click()
    expect((await post).postDataJSON().structure).toEqual(latest)
    runId = (await (await response).json()).run_id
    await expect(page.getByTestId('team-detail').getByRole('button', { name: 'Run with team' })).toBeEnabled({ timeout: 20000 })
    await page.getByTestId('team-detail').getByRole('button', { name: 'Customize workflow in Studio →', exact: true }).click()
    await expect(studio(page).locator('[data-testid="inspector"] textarea').first()).toHaveValue('Unsaved studio description')
  } finally { if (runId) await removeRun(request, runId); await removeTeam(request, id) }
})

test('a failed saved-team refresh never starts a run', async ({ page, request }) => {
  const id = `bs1missing_${Date.now().toString(36)}`
  await request.post(`${API}/api/structures`, { data: document(id) })
  let starts = 0
  try {
    await page.goto('/')
    await openAgentTeams(page)
    await selectTeam(page, id)
    await expect(page.getByTestId('team-detail').getByRole('heading', { name: `Studio ${id}`, exact: true })).toBeVisible()
    await page.getByTestId('team-detail').getByRole('button', { name: 'Run with team', exact: true }).click()
    await page.route(`**/api/structures/${id}`, (route) => route.fulfill({ status: 404, json: { detail: 'Team no longer exists' } }))
    await page.route('**/api/runs', (route) => {
      if (route.request().method() !== 'POST') return route.continue()
      starts += 1
      return route.fulfill({ status: 500, json: { detail: 'Unexpected run' } })
    })
    await page.getByTestId('run-sheet').getByLabel('Task', { exact: true }).fill('Check missing team')
    await page.getByTestId('run-sheet').getByRole('button', { name: 'Run', exact: true }).click()
    await expect(page.getByTestId('run-sheet').getByTestId('run-error-text')).toHaveText("Couldn't start the run — team no longer exists")
    expect(starts).toBe(0)
  } finally { await page.unrouteAll(); await removeTeam(request, id) }
})

test('opening another team does not reuse a card Run request', async ({ page, request }) => {
  const ids = [`bs1card_${Date.now().toString(36)}`, `bs1view_${Date.now().toString(36)}`]
  for (const id of ids) await request.post(`${API}/api/structures`, { data: document(id) })
  try {
    await page.goto('/')
    await openAgentTeams(page)
    await teamAction(page, `Studio ${ids[0]}`, 'Run')
    await expect(page.getByTestId('run-sheet')).toBeVisible()
    await page.getByTestId('run-sheet').getByRole('button', { name: 'Cancel', exact: true }).click()
    await selectTeam(page, ids[1])
    await expect(page.getByTestId('team-detail').getByRole('heading', { name: `Studio ${ids[1]}`, exact: true })).toBeVisible()
    await expect(page.getByTestId('run-sheet')).toHaveCount(0)
    await selectTeam(page, ids[0])
    await expect(page.getByTestId('team-detail').getByRole('heading', { name: `Studio ${ids[0]}`, exact: true })).toBeVisible()
    await expect(page.getByTestId('run-sheet')).toHaveCount(0)
  } finally { for (const id of ids) await removeTeam(request, id) }
})

// Del 이 Nabla 의 Chat 에서 지은 카드(`design-built`)의 Open in Studio 시험은 그 화면과 함께 걷었다(D654 - 엔진 위 Del 은 Inbox 의 계획 카드가 승인한다)

test('New team in the command palette opens the team form in Agent Hub, while New workflow opens a blank Studio canvas', async ({ page }) => {
  await page.goto('/')
  await expect(agentHubTab(page)).toBeVisible()
  await expectRosterLoaded(page)
  await page.keyboard.press('Control+k')
  await page.getByTestId('palette-input').fill('New agent team')                 // 옛 이름(D532)은 낱말로 남아 찾힌다(D698 - 줄 이름은 New team)
  await page.locator('[data-testid="palette-item"][data-item-id="action:new-team"]').click()
  const form = page.getByTestId('team-form')
  await expect(form).toBeVisible()
  await expect(studio(page)).toHaveCount(0)
  await form.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(form).toHaveCount(0)
  // New workflow 는 빈 Studio 캔버스를 연다
  await page.keyboard.press('Control+k')
  await page.getByTestId('palette-input').fill('New workflow')
  await page.locator('[data-testid="palette-item"][data-item-id="action:new-workflow"]').click()
  await expect(studio(page)).toBeVisible()
  await expect(teamName(page)).toHaveText(UNTITLED_TEAM)
  await expect(page.getByTestId('ask-box')).toHaveCount(0)
  await studio(page).getByTestId('studio-close').click()
  await expect(studio(page)).toHaveCount(0)
  // 옛 이름(`builder studio`)으로 찾으면 Open Studio 가 나오고, 그것은 Studio 의 Workflows 다(D532 · D698)
  await page.keyboard.press('Control+k')
  await page.getByTestId('palette-input').fill('builder studio')
  await page.getByTestId('palette-item').filter({ hasText: 'Open Studio' }).click()
  await expect(studio(page)).toHaveAttribute('data-mode', 'workflows')
})

test('switching from a hidden unsaved studio shows the discard confirmation', async ({ page, request }) => {
  const id = `bs1switch_${Date.now().toString(36)}`
  await request.post(`${API}/api/structures`, { data: document(id) })
  try {
    await newTeam(page)
    await addAgent(page)
    const kept = await studioTeamId(page)
    await openAgentTeams(page)
    await teamAction(page, `Studio ${id}`, 'Edit')
    await expect(page.getByTestId('ask-box')).toContainText('You have unsaved changes.')
    await page.getByTestId('ask-box').getByRole('button', { name: 'Cancel', exact: true }).click()
    await expectStudioTeamId(page, kept)
  } finally { await removeTeam(request, id) }
})

// Create an agent 는 Studio 의 자리가 아니라 Agent Hub 의 보기다(⋯ › Advanced agent setup…, D699)
test('Create an agent is two steps: a way card opens its form with Back, and the two ways that live on another screen go there at once', async ({ page }) => {
  await page.goto('/')
  await openAgentHub(page)
  const createSurface = await openCreateAgent(page)
  await expect(createSurface).toHaveAttribute('data-step', 'way')
  await expect(studio(page)).toHaveCount(0)
  // 만드는 길은 카드 다섯이다 - 맨 앞은 이 PC 의 에이전트(D523). 고른 상태가 없는 단추라 처음부터 폼이 서지 않는다
  const ways = createSurface.getByRole('group', { name: 'How to create the agent' })
  for (const [way, title] of [['pc', 'Agent on this computer'], ['command', 'Command-line agent'], ['http', 'API model'], ['endpoint', 'Provider endpoint'], ['dsh', 'DeepSeek agent']]) {
    await expect(ways.getByRole('button', { name: title, exact: true })).toBeVisible()
    await expect(createSurface.getByTestId(`create-way-${way}`)).toBeVisible()
  }
  await expect(createSurface.getByTestId('agent-command')).toHaveCount(0)
  // 폼인 길 - 다음 단계에는 그 폼과 Back 뿐이고, Back 은 길 고르기로 돌아와 고른 카드에 포커스를 둔다
  await createSurface.getByTestId('create-way-command').click()
  await expect(createSurface).toHaveAttribute('data-step', 'form')
  await expect(createSurface.getByTestId('create-way-title')).toHaveText('Command-line agent')
  await expect(createSurface.getByTestId('agent-command')).toBeVisible()
  await expect(createSurface.getByTestId('create-way-http')).toHaveCount(0)
  await createSurface.getByTestId('create-back').click()
  await expect(createSurface).toHaveAttribute('data-step', 'way')
  await expect(createSurface.getByTestId('create-way-command')).toBeFocused()
  // 다른 화면인 길 - DeepSeek 은 Studio › Agents 의 새 에이전트로 간다. 하네스는 이미 골랐으므로 고르기를 다시 묻지 않는다: 이은 PC 면 New agent 창이, 아니면 잇는 창이 선다.
  // 잇는 창을 닫으면 고르는 화면이 남고, Close 로 돌아오면 길 고르기가 그대로다
  await createSurface.getByTestId('create-way-dsh').click()
  await expect(studio(page)).toHaveAttribute('data-mode', 'agents')
  const opened = page.getByTestId('connect-provider').or(page.getByTestId('specialized-agent-form'))
  await expect(opened).toBeVisible()
  await opened.getByRole('button', { name: 'Close', exact: true }).click()
  await expect(opened).toHaveCount(0)
  await expect(studio(page).getByTestId('harness-picker')).toBeVisible()
  await studio(page).getByTestId('studio-close').click()
  await expect(studio(page)).toHaveCount(0)
  await expect(createSurface).toHaveAttribute('data-step', 'way')
  // 이 PC 의 에이전트는 Providers 다 - 깔린 CLI 의 Sign in 이 들이기와 로그인이다
  await createSurface.getByTestId('create-way-pc').click()
  await expect(page.getByTestId('agent-hub-setup')).toBeVisible()
  await expect(createSurface).toHaveCount(0)
})

test('a filled Provider endpoint form asks before Back, Agent Hub or a return from another tab drops it, and an empty one leaves at once', async ({ page }) => {
  await page.goto('/')
  await openAgentHub(page)
  const surface = await openCreateAgent(page)
  const setup = page.getByTestId('agent-hub-advanced-setup')
  await surface.getByTestId('create-way-endpoint').click()
  const name = surface.getByTestId('ep-label')
  await name.fill('My gateway')
  const ask = page.getByTestId('ask-box')
  // 세 길이 모두 먼저 묻고, Cancel 이면 폼과 적은 글이 그대로다. 다른 탭에서 돌아온 Agent Hub 는 홈을 열려 하므로(D746) 그것도 떠나는 길이다
  const exits = [['Back', () => surface.getByTestId('create-back').click()], ['Back to Agent Hub', () => setup.getByTestId('agent-hub-advanced-back').click()],
    ['another tab and back', async () => { await routinesTab(page).click(); await expect(setup).toBeHidden(); await agentHubTab(page).click() }]]
  for (const [label, leave] of exits) {
    await leave()
    await expect(ask, label).toContainText('You have unsaved changes.')
    await ask.getByRole('button', { name: 'Cancel', exact: true }).click()
    await expect(ask, label).toHaveCount(0)
    await expect(setup, label).toBeVisible()
    await expect(name, label).toHaveValue('My gateway')
  }
  // 버리면 길 고르기로 돌아오고, 아무것도 적지 않은 폼은 묻지 않고 떠난다
  await surface.getByTestId('create-back').click()
  await ask.getByRole('button', { name: 'Discard', exact: true }).click()
  await expect(surface).toHaveAttribute('data-step', 'way')
  await surface.getByTestId('create-way-endpoint').click()
  await expect(surface.getByTestId('ep-label')).toHaveValue('')
  await surface.getByTestId('create-back').click()
  await expect(ask).toHaveCount(0)
  await expect(surface).toHaveAttribute('data-step', 'way')
  await setup.getByTestId('agent-hub-advanced-back').click()
  await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
  await expect(ask).toHaveCount(0)
  await expect(setup).toHaveCount(0)
  await expect(studio(page)).toHaveCount(0)                                    // 이 만들기 화면은 Studio 를 한 번도 열지 않는다(D699)
})

test('Memory navigation preserves an unsaved Studio working copy', async ({ page, request }) => {
  const id = `bs1memory_${Date.now().toString(36)}`
  await request.post(`${API}/api/structures`, { data: document(id) })
  try {
    await page.goto('/')
    await openStudioTeam(page, id)
    await openTeamSettings(page)
    await studio(page).locator('[data-testid="inspector"] textarea').first().fill('Unsaved memory navigation description')
    // Memory 는 WP02(D224)부터 Settings 의 절이다 — ⌘K 의 Memory 가 Settings 를 그 절로 연다. Settings 는 덮개라 Studio 는 밑에 그대로 남는다
    await page.keyboard.press('Control+k')
    await page.getByTestId('palette-input').fill('Memory')
    await page.locator('[data-testid="palette-item"][data-item-id="tab:memory"]').click()
    const settings = page.getByRole('dialog', { name: 'Settings' })
    await expect(settings.getByTestId('settings-memory')).toBeInViewport()
    await expect(studio(page)).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(settings).toHaveCount(0)
    await expect(studio(page).locator('[data-testid="inspector"] textarea').first()).toHaveValue('Unsaved memory navigation description')
    // 진짜 탭을 옮겨도(Routines → Agent Hub › Agent Teams) 작업본은 남는다. 다른 탭에서 레일로 돌아온 Agent Hub 는 홈이라(D746) 그 팀을 다시 연다 -
    // 숨은 Studio 작업본은 홈 복귀와 상관없이 그대로다
    await routinesTab(page).click()
    await expect(studio(page)).toBeHidden()
    await openAgentTeams(page)
    await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
    await selectTeam(page, id)
    await page.getByTestId('team-detail').getByRole('button', { name: 'Customize workflow in Studio →', exact: true }).click()
    await expect(studio(page).locator('[data-testid="inspector"] textarea').first()).toHaveValue('Unsaved memory navigation description')
    await expect(saveState(page)).toHaveAttribute('data-dirty', 'true')
    await expect(studio(page).getByRole('button', { name: 'Save', exact: true })).toBeVisible()
  } finally { await removeTeam(request, id) }
})
