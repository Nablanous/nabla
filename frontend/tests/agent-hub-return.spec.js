// Agent Hub 홈과 연 보기 사이를 오갈 때 남는 것 · 초점과 스크롤이 가는 곳(D708, PR #771 교차 검토).
//   · 팀 - 마지막으로 연 팀의 화면은 홈에 다녀와도 숨긴 채 남아 Run with team 의 초안이 그대로다. 읽는 중 · 못 읽음에도 Back 과 초점을 받는 제목이 서고,
//     Retry 가 성공해 오류 칸이 걷혀도 초점은 BODY 가 아니라 그 제목이다.
//   · Back - 아래쪽 카드에서 돌아오면 떠날 때의 스크롤이 돌아오고 그 카드가 보이며 초점을 쥔다. 머리 ⋯ 가 연 보기(Advanced agent setup · Hermes 가져오기)에서는 ⋯ 로 간다.
//   · ⌘K 의 Agent Teams 는 앞서 ⌘K 로 연 팀이 아니라 홈의 Agent Teams 묶음을 보인다.
//   · 좁은 창(375px) - 머리 단추는 옆으로 넘치지 않고, 찾기 칸을 닫으면(Escape · Close search) 초점은 Search 단추로 돌아온다.
//   · 다른 탭 · 화면(Chat · Routines · Settings 칸)에서 레일로 돌아오면 늘 홈이다(D746) - 초점은 레일에 남고, 미저장 변경은 Discard unsaved changes? 를 지난다.
//     Agent Hub 가 이미 보일 때 레일의 Agent Hub 를 다시 누르면 연 상세를 그대로 둔다.
// 로스터 · 팀 목록 · 팀 문서는 route 스텁이다(agentsTab.js) - 서버에 팀을 쓰지 않고 Run 은 누르지 않는다. 격리 mock 인스턴스에서 돌린다:
//   python scripts/browser_tests.py agent-hub-return.spec.js
import { test, expect } from './nablaTest.js'
import { stubAgentsTab } from './agentsTab.js'
import { agentHubTab, openAgentHub } from './agentHub.js'
import { expectRosterLoaded, openSettingsSection, railItem, settingsPane } from './frame.js'

const ROSTER = [
  { id: 'claude', name: 'Claude Code', harness_id: 'claude', runtime: 'cli', agent_class: 'base', engine: { command: 'claude' } },
]

const teamDoc = (id, name) => ({
  meta: { id, name, version: 1, status: 'draft' },
  graph: { nodes: [{ id: 'one', agent_ref: 'claude', role: { title: 'Writer' }, role_prompt: 'answer', position: { x: 80, y: 120 } }],
    edges: [], parallel_groups: [], final_output: 'one' },
  policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
  base_version: 'stub',
})

// 팀 목록과 문서 읽기 - `detail(route, doc)` 를 주면 문서 읽기를 그 함수가 답한다(늦은 답 · 503 을 재는 시험)
async function stubTeams(page, docs, { detail = null } = {}) {
  await page.route((url) => url.pathname === '/api/structures',
    (route) => (route.request().method() === 'GET' ? route.fulfill({ json: docs }) : route.continue()))
  await page.route((url) => url.pathname.startsWith('/api/structures/') && url.pathname.split('/').length === 4, (route) => {
    if (route.request().method() !== 'GET') return route.continue()
    const id = decodeURIComponent(new URL(route.request().url()).pathname.split('/').at(-1))
    const doc = docs.find((d) => d.meta.id === id) || null
    if (detail) return detail(route, doc)
    return doc ? route.fulfill({ json: doc }) : route.fulfill({ status: 404, json: { detail: 'Team not found' } })
  })
  await page.route((url) => url.pathname === '/api/runs', (route) => route.fulfill({ json: { runs: [] } }))
}

async function openHome(page) {
  await page.goto('/')
  await openAgentHub(page)
  await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
}

// ⌘K 에서 항목 하나를 고른다 - 초점이 Chat 의 런타임 안이면 ⌘K 가 그쪽 것이라 초점을 거둔 뒤 누른다
async function paletteGo(page, text, itemId) {
  await expectRosterLoaded(page)
  await page.evaluate(() => { if (document.activeElement && document.activeElement !== document.body) document.activeElement.blur() })
  const palette = page.getByTestId('palette')
  await expect(async () => {
    if (!(await palette.isVisible())) await page.keyboard.press('ControlOrMeta+k')
    await expect(palette).toBeVisible({ timeout: 1000 })
  }).toPass({ timeout: 15_000 })
  await page.getByTestId('palette-input').fill(text)
  await palette.locator(`[data-testid="palette-item"][data-item-id="${itemId}"]`).first().click()
  await expect(palette).toHaveCount(0)
}

const card = (page, id) => page.locator(`[data-testid="team-row"][data-team-id="${id}"]`)
const teamView = (page) => page.locator('[data-hub-view="team"]')

test('Back from a team keeps its Run with team draft, so reopening the same team shows the task typed before', async ({ page }) => {
  const doc = teamDoc('return-draft', 'Draft team')
  await stubAgentsTab(page, { roster: ROSTER })
  await stubTeams(page, [doc])
  await openHome(page)
  await card(page, doc.meta.id).getByTestId('team-open').click()
  const detail = teamView(page).getByTestId('team-detail')
  await expect(detail).toBeVisible()
  const sheet = page.getByTestId('run-sheet')
  await detail.getByRole('button', { name: 'Run with team', exact: true }).click()
  await sheet.getByRole('textbox', { name: 'Task' }).fill('Summarize the open issues')
  await sheet.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(sheet).toHaveCount(0)

  await teamView(page).getByTestId('team-detail-back').click()
  await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
  await expect(page.getByTestId('ask-box')).toHaveCount(0)                  // 닫은 시트의 초안은 미저장 확인을 부르지 않는다
  await card(page, doc.meta.id).getByTestId('team-open').click()
  await expect(detail).toBeVisible()
  await detail.getByRole('button', { name: 'Run with team', exact: true }).click()
  await expect(sheet.getByRole('textbox', { name: 'Task' })).toHaveValue('Summarize the open issues')
})

test('Run with team says which agents only edit files even with full access', async ({ page }) => {
  const doc = teamDoc('return-access', 'Access team')
  await stubAgentsTab(page, { roster: [{ ...ROSTER[0], effective_harness_mode: 'inherit' }] })
  await stubTeams(page, [doc])
  await openHome(page)
  await card(page, doc.meta.id).getByTestId('team-open').click()
  await teamView(page).getByRole('button', { name: 'Run with team', exact: true }).click()
  const sheet = page.getByTestId('run-sheet')
  await sheet.getByLabel('Permission', { exact: true }).selectOption('full')
  await expect(sheet.getByTestId('run-edits-only')).toHaveText('Claude Code uses your own settings, so it only edits files')
  await sheet.getByLabel('Permission', { exact: true }).selectOption('edits')
  await expect(sheet.getByTestId('run-edits-only')).toHaveCount(0)
})

test('a team still loading or failing to load keeps Back and a focused title, and Retry hands focus to the loaded title', async ({ page }) => {
  const doc = teamDoc('return-retry', 'Retry team')
  let release
  const held = new Promise((resolve) => { release = resolve })
  let up = false
  await stubAgentsTab(page, { roster: ROSTER })
  // StrictMode 는 첫 읽기를 두 번 낸다 - 둘 다 붙들었다가 503 으로 답하고, `up` 뒤의 읽기만 문서를 준다
  await stubTeams(page, [doc], { detail: async (route, found) => {
    await held
    return up ? route.fulfill({ json: found }) : route.fulfill({ status: 503, json: { detail: 'Service unavailable' } })
  } })
  await openHome(page)
  await card(page, doc.meta.id).getByTestId('team-open').click()
  const view = teamView(page)
  const title = view.locator('.pane-title[tabindex="-1"]')
  await expect(view.getByTestId('team-detail-loading')).toBeVisible()
  await expect(view.getByTestId('team-detail-back')).toBeVisible()
  await expect(title).toHaveText('Retry team')
  await expect(title).toBeFocused()

  release()
  await expect(view.getByTestId('team-open-error')).toBeVisible()
  await expect(view.getByTestId('team-detail-back')).toBeVisible()
  await expect(title).toBeFocused()

  up = true
  await view.getByRole('button', { name: 'Retry', exact: true }).click()
  await expect(view.getByTestId('team-detail')).toBeVisible()
  await expect(title).toBeFocused()
  await view.getByTestId('team-detail-back').click()
  await expect(card(page, doc.meta.id).getByTestId('team-open')).toBeFocused()
})

test('Back from a lower team card brings the home back to where it was, with that card in view and focused', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 640 })
  const docs = Array.from({ length: 36 }, (_, i) => teamDoc(`return-scroll-${String(i).padStart(2, '0')}`, `Scroll team ${String(i).padStart(2, '0')}`))
  await stubAgentsTab(page, { roster: ROSTER })
  await stubTeams(page, docs)
  await openHome(page)
  const last = card(page, docs.at(-1).meta.id)
  await page.getByTestId('team-list-more').click()              // 셋째 줄부터는 화살표 뒤에 있다
  await last.scrollIntoViewIfNeeded()
  const overview = page.getByTestId('agent-hub-overview')
  const before = await overview.evaluate((el) => el.scrollTop)
  expect(before).toBeGreaterThan(0)

  await last.getByTestId('team-open').click()
  await expect(teamView(page).getByTestId('team-detail')).toBeVisible()
  await teamView(page).getByTestId('team-detail-back').click()
  await expect(last.getByTestId('team-open')).toBeFocused()
  await expect(last).toBeInViewport()
  expect(await overview.evaluate((el) => el.scrollTop)).toBe(before)
})

for (const [view, item, back] of [['Advanced agent setup', 'agents-create', 'agent-hub-advanced-back'], ['Import from Hermes', 'agents-import-hermes', 'hermes-import-back']]) {
  test(`Back from ${view}, which the header ⋯ menu opens, returns focus to that ⋯ button`, async ({ page }) => {
    await stubAgentsTab(page, { roster: ROSTER })
    await openHome(page)
    await page.getByTestId('agents-more').click()
    await page.getByTestId(item).click()
    await page.getByTestId(back).click()
    await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
    await expect(page.getByTestId('agents-more')).toBeFocused()
  })
}

test('⌘K Agent Teams shows the Agent Teams of the home even after ⌘K opened one team', async ({ page }) => {
  const doc = teamDoc('return-palette', 'Palette team')
  await stubAgentsTab(page, { roster: ROSTER })
  await stubTeams(page, [doc])
  await page.goto('/')
  await paletteGo(page, 'Palette team', `team:${doc.meta.id}`)
  await expect(teamView(page).getByTestId('team-detail')).toBeVisible()
  await teamView(page).getByTestId('team-detail-back').click()
  await expect(page.getByTestId('agent-hub-overview')).toBeVisible()

  await paletteGo(page, 'Agent Teams', 'tab:org')
  await expect(page.getByTestId('agent-teams-section')).toBeInViewport()
  await expect(teamView(page).getByTestId('team-detail')).toBeHidden()
  // 그 팀을 ⌘K 로 다시 고르면 다시 열린다
  await paletteGo(page, 'Palette team', `team:${doc.meta.id}`)
  await expect(teamView(page).getByTestId('team-detail')).toBeVisible()
})

// 다른 탭 · 화면에서 돌아온 Agent Hub(D746) - 상세를 고칠 수 있는 사용자 편(agent-hub-edit.spec.js 의 스텁과 같은 꼴)이다
const EDITABLE = [{ id: 'claude', name: 'Claude Code', harness_id: 'claude', runtime: 'cli', source: 'user', engine: { command: 'claude' } }]
const SIGNED_IN = { claude: { installed: true, logged_in: true } }
const agentDetail = (page) => page.getByTestId('agent-detail')

async function openEditableDetail(page) {
  await stubAgentsTab(page, { roster: EDITABLE, statuses: SIGNED_IN })
  await openHome(page)
  await page.locator('.agent-card[data-agent-id="claude"]').getByRole('button', { name: 'Claude Code' }).click()
  await expect(agentDetail(page)).toBeVisible()
}

for (const [away, leave] of [
  ['Chat', async (page) => { await railItem(page, 'Chat').click(); await expect(railItem(page, 'Chat')).toHaveAttribute('aria-current', 'page') }],
  ['Routines', async (page) => { await railItem(page, 'Routines').click(); await expect(railItem(page, 'Routines')).toHaveAttribute('aria-current', 'page') }],
  ['Settings', async (page) => { await openSettingsSection(page) }],
]) {
  test(`coming back to Agent Hub from ${away} shows the home, not the agent detail left open, and focus stays on the rail`, async ({ page }) => {
    await openEditableDetail(page)
    await leave(page)
    await agentHubTab(page).click()
    await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
    await expect(agentDetail(page)).toHaveCount(0)
    await expect(settingsPane(page)).toHaveCount(0)
    await expect(page.getByTestId('ask-box')).toHaveCount(0)                  // 미저장 변경이 없으면 묻지 않는다
    await expect(agentHubTab(page)).toBeFocused()                             // 홈은 초점을 가져가지 않는다
    await expect(agentHubTab(page)).toHaveAttribute('aria-current', 'page')
  })
}

test('clicking Agent Hub in the rail while Agent Hub already shows a detail keeps that detail', async ({ page }) => {
  await openEditableDetail(page)
  await agentHubTab(page).click()
  await expect(agentDetail(page)).toBeVisible()
  await expect(page.getByTestId('agent-hub-overview')).toBeHidden()
})

test('an agent detail with unsaved changes asks before the return home drops them: Cancel keeps the edit, Discard shows the home', async ({ page }) => {
  await openEditableDetail(page)
  const input = page.getByTestId('agent-system-prompt-input')
  await input.fill('Review physics answers.')
  const ask = page.getByTestId('ask-box')
  await railItem(page, 'Chat').click()
  await expect(ask).toHaveCount(0)                                            // 떠날 때는 묻지 않는다 - 숨긴 Agent Hub 에 창을 띄우지 않는다
  await agentHubTab(page).click()
  await expect(ask).toContainText('Discard unsaved changes?')
  await ask.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(ask).toHaveCount(0)
  await expect(input).toHaveValue('Review physics answers.')

  await railItem(page, 'Chat').click()
  await agentHubTab(page).click()
  await expect(ask).toContainText('Discard unsaved changes?')
  await ask.getByRole('button', { name: 'Discard', exact: true }).click()
  await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
  await expect(agentDetail(page)).toHaveCount(0)
})

test.describe('narrow window', () => {
  test.use({ viewport: { width: 375, height: 812 } })

  test('the Agent Hub header never runs past the window, with Search open or closed, and closing Search returns focus to the Search button', async ({ page }) => {
    await stubAgentsTab(page, { roster: ROSTER })
    await openHome(page)
    const header = page.getByTestId('agent-hub').locator('header')
    const fits = async (state) => {
      const box = await header.evaluate((el) => ({
        scroll: el.scrollWidth, client: el.clientWidth, window: document.documentElement.clientWidth,
        right: Math.max(...[...el.querySelectorAll('button, input')].map((c) => c.getBoundingClientRect().right)),
      }))
      expect(box.scroll, `${state}: the header content is wider than the header`).toBeLessThanOrEqual(box.client)
      expect(box.right, `${state}: a header control ends past the window`).toBeLessThanOrEqual(box.window)
    }
    await fits('Search closed')
    const search = page.getByTestId('agent-hub-search')
    const input = page.getByTestId('agent-hub-search-input')
    await search.click()
    await expect(input).toBeFocused()
    await fits('Search open')
    await page.keyboard.press('Escape')
    await expect(input).toHaveCount(0)
    await expect(search).toBeFocused()

    await search.click()
    await input.fill('claude')
    await page.getByRole('button', { name: 'Close search', exact: true }).click()
    await expect(input).toHaveCount(0)
    await expect(search).toBeFocused()
  })
})
