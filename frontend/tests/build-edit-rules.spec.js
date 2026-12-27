// Build 편집 규칙의 회귀망(2026-10-11, 출하 프리셋을 지운 뒤 빈 캔버스에서 짓는 흐름의 검토 지적) — 최종 노드가 팀의 모양을 따라가는가
// (사슬의 끝 · 검증 루프의 작업 노드 · 스폰의 리더), 스폰 엣지를 지우면 집계 루프도 같이 걷히는가, 없는 팀을 열면 그렇다고 말하는가,
// 실행 시작이 실패하면 시트 안에 · 시트를 닫았으면 툴바에 보이는가, 이름에서 딴 팀 id 가 서버의 예약 접두를 비켜 가는가.
//
// 팀을 저장하지 않고 Run 도 실제로 보내지 않는다(실행 요청과 없는 팀은 page.route 가 받는다) — 그래서 표지 없이 어느 인스턴스에서도
// 돈다. 노드는 로스터의 claude · codex 로 짓는다(global-setup 이 claude 를 확인한다).
import { test, expect } from './nablaTest.js'
import { INSPECTOR } from './selectors.js'
import { openAgentTeams, chooseNewWorkflow, teamAction } from './agentHub.js'
import { answerTeamName, expectStudioTeamId, newStudioTeam, pickStudioTeam, studioTeamId } from './studio.js'
import { removeTeam } from './cleanup.js'

const vis = (loc) => loc.filter({ visible: true })
// 엣지는 보이는 캔버스 안에서 찾는다 — 수평 엣지는 SVG 상자 높이가 0 이라 엣지 자체에 visible 거르기를 걸면 안 된다
const canvas = (page) => vis(page.locator('.react-flow'))
const edgeOf = (page, from, to) => canvas(page).locator(`.react-flow__edge[aria-label="Edge from ${from} to ${to}"]`)
// 최종 노드 — 카드에는 화면 표지가 없고(D552) 화면 읽기 프로그램용 글(`node-final`)이 남는다
const finalBadge = (page, id) => vis(page.locator(`.react-flow__node[data-id="${id}"] [data-testid="node-final"]`))
const toast = (page, text) => page.getByRole('status').filter({ hasText: text })
// 역할 제목이 없는 노드의 화면 이름 - lib/format.js humanizeId 와 같은 규칙(`reviewer1` -> `Reviewer1`). 프리셋이 제목을 붙인 노드는 그 제목을 넘긴다
const humanTitle = (id) => String(id).split('.').pop().replace('#', ' ').replace(/[_-]+/g, ' ').trim().replace(/\b\w/g, (c) => c.toUpperCase())
// 노드 패널의 Advanced 를 연다 - 패널은 노드를 고를 때마다 새로 서므로 접혀 있다(이미 열려 있으면 그대로)
async function openNodeAdvanced(page) {
  const header = page.locator(INSPECTOR).getByRole('button', { name: /^Advanced/ })
  if ((await header.getAttribute('aria-expanded')) !== 'true') await header.click()
}
// Advanced 를 열어 Node ID 칸을 돌려준다
async function nodeIdBox(page) {
  await openNodeAdvanced(page)
  return page.locator(INSPECTOR).getByRole('textbox', { name: 'Node ID', exact: true })
}

// 새 팀은 이름 없이 열린다(D532). name 을 주면 Team settings 로 짓는다 - 그러면 첫 Save 가 이름을 묻지 않는다
async function newTeam(page, name = null) {
  await page.goto('/')
  await newStudioTeam(page, name)
}

// 첫 노드는 빈 캔버스의 Add node 로, 뒤 노드는 앞 노드의 `+` 로 — 고른 노드가 relay 로 이어 붙는다
async function addFirst(page, agentId) {
  await vis(page.getByTestId('empty-canvas')).getByRole('button', { name: 'Add node', exact: true }).click()
  await page.getByRole('dialog', { name: 'Add node' }).locator(`[data-agent-id="${agentId}"]`).click()
}
// 카드의 `+` 는 손이 올 때만 선다(D552) — 카드에 손을 올리고 누른다
async function addAfter(page, fromId, agentId) {
  await vis(page.locator(`.react-flow__node[data-id="${fromId}"]`)).hover()
  await vis(page.locator(`.react-flow__node[data-id="${fromId}"] [data-testid="add-from-handle"]`)).click()
  await page.getByRole('dialog', { name: 'Add node' }).locator(`[data-agent-id="${agentId}"]`).click()
}

// 엣지를 고른다 — 경로 가운데를 누르고, 그 점을 다른 것이 덮었으면 엣지에 클릭 이벤트를 보낸다
async function selectEdge(page, from, to, titles = {}) {
  await vis(page.getByTestId('rf__controls')).getByRole('button', { name: 'Fit View', exact: true }).click()
  const g = edgeOf(page, from, to)
  await expect(g).toHaveCount(1)
  await page.waitForTimeout(300)   // Fit View 의 이동이 끝나게
  const hit = await g.locator('path.react-flow__edge-path').evaluate((p, label) => {
    const q = p.getPointAtLength(p.getTotalLength() / 2)
    const m = p.getScreenCTM()
    const x = q.x * m.a + q.y * m.c + m.e
    const y = q.x * m.b + q.y * m.d + m.f
    return { x, y, ours: document.elementFromPoint(x, y)?.closest('.react-flow__edge')?.getAttribute('aria-label') === label }
  }, `Edge from ${from} to ${to}`)
  if (hit.ours) await page.mouse.click(hit.x, hit.y)
  else await g.dispatchEvent('click')
  // 엣지 인스펙터 — 머리는 종류마다 다르다(Edge · Spawn (fan-out) · Loop …). 지우기 단추와 `보내는 역할 → 받는 역할` 로 그 엣지인지 본다
  // (머리는 날 노드 id 가 아니라 역할 제목이다 - 제목이 없으면 id 를 사람 말로: claude -> Claude)
  const insp = page.locator(INSPECTOR)
  await expect(insp.getByRole('button', { name: 'Delete edge', exact: true })).toBeVisible()
  await expect(insp).toContainText(`${titles[from] ?? humanTitle(from)} → ${titles[to] ?? humanTitle(to)}`)
}

test.describe('the final output follows the shape of the team while you wire it', () => {
  test('chain: it moves to the end; verdict loop: it comes back to the node that does the work', async ({ page }) => {
    await newTeam(page, 'E2E final loop')
    await addFirst(page, 'claude')
    await expect(finalBadge(page, 'claude')).toHaveCount(1)
    // 판정자 — Reviewer 역할 프리셋은 판정 JSON(verdict)을 낸다. 그 뒤로 Loop 를 고르면 조건이 `output.verdict != 'pass'` 다
    await vis(page.locator('.react-flow__node[data-id="claude"]')).hover()
    await vis(page.locator('.react-flow__node[data-id="claude"] [data-testid="add-from-handle"]')).click()
    await page.getByRole('dialog', { name: 'Add node' }).getByRole('button', { name: /^Reviewer/ }).click()
    await expect(toast(page, 'Final output moved to Reviewer')).toBeVisible()           // 알림은 id(reviewer1)가 아니라 역할 제목으로 말한다
    await expect(finalBadge(page, 'reviewer1')).toHaveCount(1)
    await expect(finalBadge(page, 'claude')).toHaveCount(0)
    // 판정자가 작성자에게 되돌려 보내는 루프 — 답은 작성자의 마지막 출력이다
    await selectEdge(page, 'claude', 'reviewer1', { reviewer1: 'Reviewer' })      // Reviewer 프리셋이 제목을 붙인 노드다
    await page.locator(INSPECTOR).getByRole('button', { name: 'Loop', exact: true }).click()
    await expect(edgeOf(page, 'reviewer1', 'claude')).toHaveCount(1)
    await expect(toast(page, 'Final output moved to Claude')).toBeVisible()
    await expect(finalBadge(page, 'claude')).toHaveCount(1)
    await expect(finalBadge(page, 'reviewer1')).toHaveCount(0)
  })

  test('a plain loop back from the final leaves it where it is and asks to check it', async ({ page }) => {
    // 조건 없는 반복은 누가 답을 쓰는지 모양으로 알 수 없다(끝 노드가 답을 쓰는 팀도 있다) — 옮기지 않고 확인하라고 알린다
    await newTeam(page, 'E2E final plain loop')
    await addFirst(page, 'claude')
    await addAfter(page, 'claude', 'codex')
    await expect(finalBadge(page, 'codex')).toHaveCount(1)
    await selectEdge(page, 'claude', 'codex')
    await page.locator(INSPECTOR).getByRole('button', { name: 'Loop', exact: true }).click()
    await expect(edgeOf(page, 'codex', 'claude')).toHaveCount(1)
    const note = toast(page, 'Loop added — check which node is the final output in Team settings')
    await expect(note).toBeVisible()
    await expect(finalBadge(page, 'codex')).toHaveCount(1)
    await expect(finalBadge(page, 'claude')).toHaveCount(0)
    // 알림은 Toast 라 툴바 밖(아래 가운데)에 뜬다 - 줄 안의 한 칸이던 판은 긴 알림이 단추를 둘째 줄로 밀었다(UI 시험). 툴바는 한 줄 그대로다
    const bar = await page.getByTestId('studio-toolbar').boundingBox()
    const box = await note.boundingBox()
    expect(bar.height).toBeLessThan(60)
    expect(box.y).toBeGreaterThanOrEqual(bar.y + bar.height)
  })


  test('fan-out: a final node that becomes the worker hands the final output to its leader, and deleting the spawn edge also removes the merge loop', async ({ page }) => {
    await newTeam(page, 'E2E final spawn')
    await addFirst(page, 'claude')
    await addAfter(page, 'claude', 'codex')
    await expect(finalBadge(page, 'codex')).toHaveCount(1)
    await selectEdge(page, 'claude', 'codex')
    const insp = page.locator(INSPECTOR)
    await insp.getByRole('button', { name: 'Spawn', exact: true }).click()
    await expect(insp.getByRole('button', { name: 'Spawn', exact: true })).toHaveAttribute('aria-pressed', 'true')
    await expect(toast(page, 'Final output moved to claude')).toBeVisible()
    await expect(finalBadge(page, 'claude')).toHaveCount(1)
    // 집계 루프(워커 → 리더)를 더한 뒤 스폰 엣지를 지우면 그 루프도 같이 걷힌다 — 남으면 워커가 과제를 먼저 받는 진입 노드가 된다
    await insp.getByRole('button', { name: 'Loop', exact: true }).click()
    await expect(edgeOf(page, 'codex', 'claude')).toHaveCount(1)
    await selectEdge(page, 'claude', 'codex')
    await page.keyboard.press('Delete')
    await expect(canvas(page).locator('.react-flow__edge')).toHaveCount(0)
    await expect(finalBadge(page, 'claude')).toHaveCount(1)
  })

  test('once you pick the final node yourself, wiring no longer moves it', async ({ page }) => {
    await newTeam(page, 'E2E final picked')
    await addFirst(page, 'claude')
    await addAfter(page, 'claude', 'codex')
    await expect(finalBadge(page, 'codex')).toHaveCount(1)
    await vis(page.locator('.react-flow__node[data-id="claude"]')).click()
    await openNodeAdvanced(page)                  // 최종 노드 지정은 Advanced › Output 안이다
    await page.locator(INSPECTOR).getByRole('button', { name: /Set this node as the final output/ }).click()
    await expect(finalBadge(page, 'claude')).toHaveCount(1)
    // 고른 노드의 패널이 열려 캔버스가 좁다 - codex 가 화면 밖일 수 있어 먼저 다 보이게 맞춘다
    await vis(page.getByTestId('rf__controls')).getByRole('button', { name: 'Fit View', exact: true }).click()
    await page.waitForTimeout(300)   // Fit View 의 이동이 끝나게
    await addAfter(page, 'codex', 'claude')       // claude2 — codex 뒤에 붙여도 최종은 사람이 고른 claude 에 남는다
    await expect(vis(page.locator('.react-flow__node[data-id="claude2"]'))).toHaveCount(1)
    await expect(finalBadge(page, 'claude')).toHaveCount(1)
    // 옮겼다면 노드가 그려진 그 렌더에 알림이 선다 — 기다리지 않고 지금 센다(기다리면 6초 뒤 사라진 알림도 통과한다)
    expect(await toast(page, 'Final output moved to Claude2').count()).toBe(0)
  })
})

test('repeated Save shortcuts share one pending save and key repeats are ignored', async ({ page }) => {
  await newTeam(page, 'E2E one pending save')
  await addFirst(page, 'claude')
  let posts = 0
  let release
  let entered
  const pending = new Promise((resolve) => { release = resolve })
  const started = new Promise((resolve) => { entered = resolve })
  await page.route('**/api/structures', async (route) => {
    if (route.request().method() !== 'POST') return route.continue()
    posts += 1
    entered()
    await pending
    await route.fulfill({ status: 200, json: { ...route.request().postDataJSON(), base_version: `saved-${posts}` } })
  })
  try {
    await page.keyboard.press('Control+s')
    await started
    for (let i = 0; i < 4; i++) await page.keyboard.press('Control+s')
    release()
    await expect(toast(page, 'Saved')).toBeVisible()
    expect(posts).toBe(1)
    // 저장이 끝난 뒤 keydown 반복도 새 POST 를 만들지 않는다. 일반 재저장은 여전히 된다.
    await page.evaluate(() => window.dispatchEvent(new KeyboardEvent('keydown', { key: 's', ctrlKey: true, repeat: true })))
    await page.keyboard.press('Control+s')
    await expect.poll(() => posts).toBe(2)
  } finally { release() }
})

test('renaming a node and typing its instructions right after keeps both on the renamed node', async ({ page }) => {
  // 이름은 Advanced › Node ID 칸에서 Enter 를 눌러야 바뀐다(포커스를 잃는 것으로는 안 바뀐다) - 예전엔 포커스를 잃을 때 바뀌며 인스펙터가 통째로 다시 그려져,
  // 막 누른 지시문 칸의 포커스와 입력이 사라졌다(UI 시험에서 드러났다). Enter 직후 곧바로 지시문을 치는 경합을 그대로 재현한다.
  await newTeam(page, 'E2E rename then type')
  await addFirst(page, 'claude')
  await addAfter(page, 'claude', 'codex')
  const insp = page.locator(INSPECTOR)
  const nodeId = await nodeIdBox(page)
  await nodeId.fill('reviewer')
  await nodeId.press('Enter')
  const prompt = insp.getByRole('textbox', { name: 'Instructions', exact: true })
  await prompt.fill('Review the draft and list what to fix.')
  await expect(vis(page.locator('.react-flow__node[data-id="reviewer"]'))).toHaveCount(1)
  await expect(vis(page.locator('.react-flow__node[data-id="codex"]'))).toHaveCount(0)
  await expect(prompt).toHaveValue('Review the draft and list what to fix.')
  await expect(prompt).toBeFocused()
  // 다른 노드로 갔다 돌아와도 바뀐 이름의 노드에 그 지시문이 있다(편집이 옛 id 로 가서 버려지지 않았다)
  await vis(page.locator('.react-flow__node[data-id="claude"]')).click()
  await expect(await nodeIdBox(page)).toHaveValue('claude')
  await vis(page.locator('.react-flow__node[data-id="reviewer"]')).click()
  await expect(await nodeIdBox(page)).toHaveValue('reviewer')
  await expect(insp.getByRole('textbox', { name: 'Instructions', exact: true })).toHaveValue('Review the draft and list what to fix.')
})

test('a role preset picked in the inspector shows its output fields, and leaving a field keeps them', async ({ page }) => {
  // 인스펙터의 Role 프리셋으로 Reviewer 를 고르면 출력 칸 줄이 그 칸 목록을 보여야 한다 - 예전엔 패널을 처음 연 때의 초안(`{}`)을 보였고,
  // 눌렀다 떠나기만 해도 그 초안이 verdict 를 지웠다. 줄 편집기는 바깥에서 칸 목록이 바뀌면 줄을 다시 맞춘다. 지시문은 프리셋의 영어 한 문장이다.
  await newTeam(page, 'E2E preset fields')
  await addFirst(page, 'claude')
  const insp = page.locator(INSPECTOR)
  await insp.locator('select').filter({ has: page.locator('option[value="reviewer"]') }).selectOption('reviewer')
  await expect(insp.getByRole('textbox', { name: 'Instructions', exact: true }))
    .toHaveValue('Review the input against the task and give a verdict.')
  await insp.getByRole('button', { name: /^Advanced/ }).click()
  const rows = insp.getByTestId('output-field-row')
  await expect(rows).toHaveCount(2)
  await expect(rows.nth(0).getByRole('textbox', { name: 'Field name' })).toHaveValue('verdict')
  await expect(rows.nth(0).getByRole('textbox', { name: 'Field description' })).toHaveValue('pass|fail')
  await expect(rows.nth(1).getByRole('textbox', { name: 'Field name' })).toHaveValue('issues')
  await rows.nth(0).getByRole('textbox', { name: 'Field description' }).click()
  await insp.getByRole('textbox', { name: 'Instructions', exact: true }).click()
  await expect(rows).toHaveCount(2)
  await expect(rows.nth(0).getByRole('textbox', { name: 'Field description' })).toHaveValue('pass|fail')
  await expect(rows.nth(1).getByRole('textbox', { name: 'Field description' })).toHaveValue('list')
})

test('a new team named after a reserved id prefix gets an id the server accepts', async ({ page, request }) => {
  // id 는 첫 Save 가 그때의 이름에서 짓는다 - 첫 Save 의 이름 상자로 이름을 준다. 상주 서버에서도 도는 시험이라 이름에 꼬리를 붙여 남의 팀과 겹치지 않게 하고,
  // 정리는 서버가 실제로 만든 id 만 지운다(바란 id 를 지우면 같은 id 의 기존 팀이 사라질 수 있다)
  const stamp = Date.now().toString(36)
  let id = null
  await newTeam(page)
  await addFirst(page, 'claude')
  const saved = page.waitForResponse((r) => new URL(r.url()).pathname === '/api/structures' && r.request().method() === 'POST')
  await page.keyboard.press('Control+s')
  await answerTeamName(page, `Single agent test ${stamp}`)
  try {
    id = (await (await saved).json()).meta?.id ?? null
    expect(id).toBe(`team_single_agent_test_${stamp}`)
    await expect(toast(page, 'Saved')).toBeVisible()
    await expectStudioTeamId(page, id)
  } finally { if (id) await removeTeam(request, id) }
})

test('opening a team that no longer exists says so, on the home and over an open canvas', async ({ page }) => {
  const GHOST = 'ghost_team_e2e'
  await page.route('**/api/structures', async (route) => {
    if (route.request().method() !== 'GET') return route.continue()
    const res = await route.fetch()
    const rows = await res.json()
    rows.push({ meta: { id: GHOST, name: 'Ghost team', version: 1, status: 'draft' },
      graph: { nodes: [], edges: [] }, policy: {}, source: 'saved' })
    await route.fulfill({ response: res, json: rows })
  })
  await page.route(`**/api/structures/${GHOST}`, (route) => route.fulfill({ status: 404, json: { detail: 'Structure not found' } }))
  await page.goto('/')
  await openAgentTeams(page)
  const home = page.getByTestId('team-list')
  await teamAction(page, 'Ghost team', 'Open')
  await expect(page.getByTestId('agent-teams').getByRole('alert')).toContainText('This team was deleted or never saved')
  // 열린 캔버스 위에서도 — 실패한 열기는 지금 캔버스를 그대로 둔다
  await page.getByRole('button', { name: 'Back to Agent Hub', exact: true }).click()
  await expect(home).toBeVisible()
  await chooseNewWorkflow(page)
  await expect(vis(page.getByTestId('empty-canvas'))).toBeVisible()
  const hostId = await studioTeamId(page)
  await pickStudioTeam(page, GHOST)
  const err = page.getByTestId('build-error')
  await expect(err).toContainText('This team was deleted or never saved')
  await expectStudioTeamId(page, hostId)
  await expect(vis(page.getByTestId('empty-canvas'))).toBeVisible()
})

test('a run that cannot start says why inside the Run sheet, and on the toolbar when the sheet was closed', async ({ page }) => {
  const WHY = 'Unavailable models in structure — blocked before run: e2e-stub'
  let delay = 0
  await page.route('**/api/runs', async (route) => {
    if (route.request().method() !== 'POST') return route.continue()
    if (delay) await new Promise((r) => setTimeout(r, delay))
    await route.fulfill({ status: 400, json: { detail: WHY } })
  })
  await newTeam(page, 'E2E run refused')
  await addFirst(page, 'claude')
  const runButton = page.getByTestId('studio-run')
  await expect(runButton).toBeEnabled({ timeout: 10000 })
  await runButton.click()
  const sheet = page.getByTestId('run-sheet')
  await sheet.getByRole('textbox', { name: 'Task', exact: true }).fill('stubbed: this run is refused')
  await sheet.getByRole('button', { name: 'Run', exact: true }).click()
  // 시트에는 까닭까지 든 한 줄이 선다 - 그 줄이 서버 원문을 다 말하므로 펼칠 Details 가 없다(C6)
  const failure = sheet.getByTestId('run-error')
  await expect(failure.getByTestId('run-error-text')).toHaveText("Couldn't start the run — unavailable models in structure, blocked before run: e2e-stub")
  await expect(failure).not.toContainText('Run failed')
  await expect(failure.getByRole('button', { name: 'Details', exact: true })).toHaveCount(0)
  await expect(sheet).toBeVisible()
  // 시작 요청이 도는 사이 시트를 닫으면 — 실패는 툴바 오류 줄로 온다(버려지지 않는다)
  delay = 1500
  await sheet.getByRole('button', { name: 'Run', exact: true }).click()
  await sheet.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(sheet).toHaveCount(0)
  await expect(page.getByTestId('build-error')).toContainText("Couldn't start the run")
})
