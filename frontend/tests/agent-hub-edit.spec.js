// Agent Hub 에서 고치기 — Del 카드는 얼굴 · 이름 · 점뿐이고, 에이전트 상세의 System prompt 와 붙은 스킬 원문, Del 상세의 지시문 · 스킬을 그 자리에서 고친다.
// 스킬 · Del 의 파일은 저장소 파일이라 Save 가 확인 창(`skill-repo-confirm`)을 거친다. 저장은 열 때의 판으로 쓰고 그사이 바뀌었으면 409 와 Reload 다.
//
// 세 겹이다.
// - 스텁만 쓰는 시험은 어느 인스턴스에서나 돈다(Back 확인 · Del 의 읽기 전용 판).
// - 쓰는 시험은 격리 mock 인스턴스에서만 돈다(NABLA_MOCK_E2E=1). 씨앗의 로스터 에이전트(`claude`) 하나를 쓰고 끝에 그 문서를 되돌리며, 만든 스킬은 지운다.
// - Del 을 고치는 시험은 이 PC 의 owner 계정이 Del 을 고칠 수 있는 인스턴스(NABLA_E2E_DEL_EDITABLE=1 - 코드 사본에서 도는 API)에서만 돌고, 그 판이 정말
//   고칠 수 있다고 말하는지 먼저 잰다(아니면 실패다 - 건너뛰지 않는다). 원래 글은 끝에 PUT 으로 되돌린다.
// NABLA_AGENT_HUB_SCREENSHOTS=<폴더> 면 밝은 · 어두운 판의 그림을 남긴다.
import { test, expect } from './nablaTest.js'
import { join } from 'node:path'
import { mkdirSync } from 'node:fs'
import { openAgentCard } from './agentHub.js'
import { authHeaders } from './auth.js'
import { removeSkill, removeTeam } from './cleanup.js'
import { DEL_PROFILE, DEL_PROMPT_TEXT, OWNER_ONLY, agentPrompt, delFile, openAgents, stubAgentsTab } from './agentsTab.js'
import { expectRosterLoaded, openAccountActions, pickProvider } from './frame.js'

test.use({ reducedMotion: 'reduce' })

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const MOCK = process.env.NABLA_MOCK_E2E === '1'
const DEL_EDITABLE = process.env.NABLA_E2E_DEL_EDITABLE === '1'
const SHOTS = process.env.NABLA_AGENT_HUB_SCREENSHOTS || ''
const NEEDS_MOCK = 'Writes the data root - needs the isolated NABLA_MOCK=1 instance'
const AGENT = 'claude'                       // 씨앗의 로스터 에이전트(registry/roster/claude.json)
const AGENT_NAME = 'Claude Code'
const DEL_SKILL = 'team-shapes'             // 생성 구역이 없는 Del 스킬
const SAVED = { timeout: 20000 }
const CONFIRM_BODY = "This edit will also modify Del's system prompt file in the repository."
const STALE = "Couldn't save the change — this file changed since you opened it. Reload it and try again"
const uid = () => Math.random().toString(36).slice(2, 8)
const number = (n) => n.toLocaleString('en-US')
// 서버가 쓰는 꼴 - CRLF 없이 줄바꿈 하나로 끝난다
const fileText = (text) => `${text.replace(/\n+$/, '')}\n`

// ── 서버 ─────────────────────────────────────────────────────────────────────────────────────────
const api = (request, method, path, data) => request.fetch(`${API}${path}`, { method, headers: authHeaders(), ...(data ? { data } : {}) })
const json = async (response) => { expect(response.ok(), await response.text()).toBeTruthy(); return response.json() }
const rosterDoc = (request, id) => api(request, 'GET', `/api/registry/roster/${id}`).then(json)
const skillDetail = (request, name) => api(request, 'GET', `/api/skills/${name}`).then(json)

test('rename a saved agent in place without replacing it', async ({ page, request }) => {
  test.skip(!MOCK, NEEDS_MOCK)
  const id = 'reviewer_' + uid()
  const path = '/api/registry/roster'
  const before = { id, name: 'Code reviewer', description: 'Reviews patches', runtime: 'cli', engine: { model_id: 'claude-code' } }
  await json(await api(request, 'POST', path, before))
  try {
    await openHub(page)
    await openAgentCard(page, id)
    const title = page.getByTestId('edit-agent-name')
    await expect(title).toHaveText(before.name)
    const shot = async (state) => {
      if (SHOTS) await page.screenshot({ path: join(SHOTS, 'hub-' + state + '.png') })
    }
    await shot('before')
    await title.click()
    const name = page.getByRole('textbox', { name: 'Agent name' })
    const save = page.getByTestId('save-agent-name')
    for (const bad of [' ', 'a'.repeat(81), '\u200b', '\u3164']) {
      await name.fill(bad)
      await expect(save).toBeDisabled()
      await expect(page.getByRole('alert')).toBeVisible()
    }
    await name.fill('Release reviewer')
    await page.getByRole('textbox', { name: 'Description' }).fill('Checks release notes')
    await shot('editing')
    await save.click()
    await expect(title).toHaveText('Release reviewer', SAVED)
    await expect(page.getByTestId('agent-detail-header')).toContainText('Checks release notes')
    await shot('after')
    const renamed = await rosterDoc(request, id)
    expect(renamed).toMatchObject({ id, name: 'Release reviewer', engine: before.engine })
    // 이름을 고치는 동안 다른 곳에서 바꾼 설명은 그대로 둔다
    await title.click()
    await name.fill('Notes reviewer')
    await json(await api(request, 'POST', path, { ...renamed, description: 'Updated elsewhere' }))
    await save.click()
    await expect(title).toHaveText('Notes reviewer', SAVED)
    expect(await rosterDoc(request, id)).toMatchObject({ name: 'Notes reviewer', description: 'Updated elsewhere' })
  } finally {
    await json(await api(request, 'DELETE', path + '/' + id))
  }
})

test('removal warns only when this agent’s instructions will be deleted', async ({ page, request }) => {
  test.skip(!MOCK, NEEDS_MOCK)
  const id = 'writer_' + uid()
  const path = '/api/registry/roster'
  const agent = { id, name: 'Writer', runtime: 'cli', engine: { model_id: 'claude-code' } }
  await json(await api(request, 'POST', path, agent))
  const prompt = path + '/' + id + '/system-prompt'
  const other = id + '_other'
  try {
    const { version } = await json(await api(request, 'GET', prompt))
    await json(await api(request, 'PUT', prompt, { text: 'Write short stories.', base_version: version }))
    await openHub(page)
    await openAgentCard(page, id)
    const dialog = page.getByTestId('agent-remove-confirm')
    for (const shared of [false, true]) {
      if (shared) await json(await api(request, 'POST', path, { ...agent, id: other, name: 'Editor', harness: { soul: id + '.md' } }))
      await page.getByTestId('agent-detail-more').click()
      await page.getByTestId('agent-detail-remove').click()
      await expect(dialog.getByTestId('agent-remove-confirm-button')).toBeEnabled()
      if (shared) await expect(dialog).not.toContainText('Instructions will also be removed.')
      else await expect(dialog).toContainText('Instructions will also be removed.')
      await dialog.getByRole('button', { name: 'Keep', exact: true }).click()
    }
  } finally {
    await api(request, 'DELETE', path + '/' + other)
    await json(await api(request, 'DELETE', path + '/' + id))
  }
})

async function restoreAgent(request, original) {
  const current = await rosterDoc(request, original.id)
  const res = await api(request, 'POST', '/api/registry/roster', { ...original, base_version: current.base_version })
  if (!res.ok()) console.warn(`[cleanup] could not restore the agent '${original.id}' - ${res.status()} ${await res.text()}`)
}

async function makeSkill(request, name, title) {
  return json(await api(request, 'POST', '/api/skills', { fields: {
    name, title, description: 'Checks that every quantity carries a unit', when_to_use: '수치를 다룰 때', tools: '없음',
    task: 'Check every quantity in the answer for a unit.', procedure: '1. List the quantities.\n2. Compare each unit with the expected one.',
    checks: 'Every quantity has a unit and the units agree.' } }))
}

async function attachSkill(request, id, file) {
  const doc = await rosterDoc(request, id)
  await json(await api(request, 'POST', '/api/registry/roster', { ...doc, harness: { ...(doc.harness || {}), skills: [file] } }))
}

// Del 의 파일은 브라우저 세션만 쓴다 - 화면과 같은 세션(page.request, 같은 출처)으로 읽고 쓴다
const delGet = (page, path) => page.request.get(path).then(json)
async function delPut(page, path, text, baseVersion) {
  return page.request.put(path, { data: { text, base_version: baseVersion } })
}
async function restoreDel(page, path, text) {
  const current = await delGet(page, path)
  if (current.text === text) return
  const res = await delPut(page, path, text, current.version)
  if (!res.ok()) console.warn(`[cleanup] could not restore Del's ${path} - ${res.status()} ${await res.text()}`)
}
const DEL_PROMPT = '/api/platform-agents/del/system-prompt'
const delSkillPath = (name) => `/api/platform-agents/del/skills/${name}/file`

// ── 화면 ─────────────────────────────────────────────────────────────────────────────────────────
// 앞 시험이 로스터를 다시 저장하면 가용성 캐시가 비어, 다음 로스터 읽기가 부하에서 5초를 넘기도 한다(실측 2026-11-05) - 그래서 넉넉히 기다린다.
// Del 의 카드는 서버의 목록이 Del 을 낼 때만 선다(D707 - 주인 라이선스). Del 을 여는 시험만 그 카드를 기다린다 - 로스터 에이전트를 고치는 시험은 라이선스가 없는 격리 뿌리에서도 돈다
async function openHub(page, { del = false } = {}) {
  await page.goto('/')
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  if (del) await expect(page.getByTestId('del-card')).toBeVisible(SAVED)
  else await expect(page.getByTestId('agent-grid').getByTestId('agents-loading')).toHaveCount(0, SAVED)
}
// Del 은 주인의 라이선스가 있는 설치에만 선다(D707) - 라이선스가 없는 격리 뿌리에서는 실제 Del 을 보는 시험이 돌 수 없다
async function needsDel(request) {
  const { agents } = await json(await api(request, 'GET', '/api/platform-agents'))
  test.skip(!agents.some((agent) => agent.id === 'del'), "Shows the real Del - needs an instance with the owner's license")
}
// 스텁 시험의 Del - 라이선스가 없는 격리 뿌리는 빈 목록이라 그 목록만 흉내 낸다
const listDel = (page) => page.route((url) => url.pathname === '/api/platform-agents', (route) => route.fulfill({ json: { agents: [{ id: 'del', name: 'Del' }] } }))
async function openAgent(page, id = AGENT, name = AGENT_NAME) {
  await page.locator(`.agent-card[data-agent-id="${id}"]`).getByRole('button', { name }).click()
  await expect(page.getByRole('heading', { level: 1, name, exact: true })).toBeVisible()
}
// 씨앗 로스터의 claude 는 기본 공급자라 Agents 묶음에 서지 않는다(D705) - 그 상세는 Providers 에서 Claude 를 골라 그 계정 줄의 ⋯ 로 연다(D760 · D884)
async function openProviderPage(page, name = AGENT_NAME) {
  await page.getByTestId('agent-hub-connect-open').click()
  const setup = page.getByTestId('agent-hub-setup')
  await pickProvider(setup, 'sub-claude')
  await (await openAccountActions(setup, 'claude')).getByRole('menuitem', { name: 'Open agent page' }).click()
  await expect(page.getByRole('heading', { level: 1, name, exact: true })).toBeVisible()
}
async function openDel(page) {
  await page.getByTestId('del-card').getByRole('button').first().click()
  await expect(page.getByTestId('del-detail')).toBeVisible()
}
// 줄의 글은 사람이 읽는 이름(`Team shapes`)이라 파일 이름으로 찾는다(D769)
const delSkill = (page) => page.locator(`[data-testid="del-skill-toggle"][data-skill="${DEL_SKILL}"]`)
const confirmDialog = (page) => page.getByTestId('skill-repo-confirm')
const backFromAgent = (page) => page.getByTestId('agent-detail-header').getByRole('button', { name: 'Back to Agent Hub', exact: true })
// ⌘K 의 자리 하나로 간다 - 키 리스너는 첫 칠 뒤의 효과에서 걸리므로 로스터를 읽은 뒤에 누른다(command-palette.spec.js 와 같은 기다림)
async function paletteGo(page, query, id) {
  await expectRosterLoaded(page)
  await page.keyboard.press('Control+k')
  await expect(page.getByTestId('palette')).toBeVisible()
  await page.getByTestId('palette-input').fill(query)
  await page.locator(`[data-testid="palette-item"][data-item-id="${id}"]`).first().click()
}

async function withTheme(page, theme) {
  await page.route('**/api/settings', async (route) => {
    if (route.request().method() !== 'GET') return route.continue()
    const res = await route.fetch()
    return route.fulfill({ response: res, json: { ...(await res.json()), theme } })
  })
}
async function settle(page, theme) {
  await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
  await page.evaluate(() => document.fonts.ready)
  // 얼굴 · 로고는 <img> 다(AgentLogo) - 개발 서버가 처음 내주는 그림은 늦게 와 빈 얼굴로 찍히곤 했다. 다 받은 뒤에 찍는다(못 받은 그림도 complete 다)
  await page.waitForFunction(() => [...document.images].every((img) => img.complete), null, SAVED)
  await page.mouse.move(0, 899)
}

// ═════════════════════════════════════════════════════════════════════════════════════════════════
// 스텁 - 어느 인스턴스에서나
// ═════════════════════════════════════════════════════════════════════════════════════════════════

// 홈의 카드로 여는 편은 특화 에이전트다(D769 - 기본 공급자는 Providers 에만 있다)
const STUB_CLAUDE = { id: 'claude', name: 'Claude Code', harness_id: 'claude', runtime: 'cli', source: 'user', engine: { command: 'claude' }, agent_class: 'custom' }

test('Back asks before it throws away a typed system prompt, and Cancel keeps it', async ({ page }) => {
  await stubAgentsTab(page, { roster: [STUB_CLAUDE], statuses: { claude: { installed: true, logged_in: true } } })
  await openAgents(page)
  await openAgent(page)
  const input = page.getByTestId('agent-system-prompt-input')
  await input.fill('Review physics answers.')
  await expect(page.getByTestId('agent-system-prompt-count')).toHaveText('23 / 8,000')
  await backFromAgent(page).click()
  const ask = page.getByTestId('ask-box')
  await expect(ask).toContainText('Discard unsaved changes?')
  await ask.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(ask).toHaveCount(0)
  await expect(input).toHaveValue('Review physics answers.')
  await backFromAgent(page).click()
  await page.getByTestId('ask-box').getByRole('button', { name: 'Discard', exact: true }).click()
  await expect(page.getByTestId('agent-grid')).toBeVisible()
  // 다시 열면 서버의 글이다 - 버린 글은 남지 않는다. 고친 것이 없으면 Back 은 묻지 않는다
  await openAgent(page)
  await expect(page.getByTestId('agent-system-prompt-input')).toHaveValue('')
  await backFromAgent(page).click()
  await expect(page.getByTestId('agent-grid')).toBeVisible()
  await expect(page.getByTestId('ask-box')).toHaveCount(0)
})

// 다른 화면이 상세를 닫는 길(⌘K 의 Agent Teams = Agent Hub 의 homeRequest)도 Back 과 같이 묻는다 - Cancel 은 상세와 글을 그대로 둔다
test('⌘K Agent Teams asks before it closes an agent page with an unsaved prompt: Cancel keeps it, Discard leaves', async ({ page }) => {
  await stubAgentsTab(page, { roster: [STUB_CLAUDE], statuses: { claude: { installed: true, logged_in: true } } })
  await page.goto('/')
  await expectRosterLoaded(page)          // goto 바로 뒤에 - 상세를 연 뒤에는 첫 로스터 읽기가 최근 요청 100개 밖으로 밀린다(frame.js)
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  await openAgent(page)
  const input = page.getByTestId('agent-system-prompt-input')
  await input.fill('Review physics answers.')
  const ask = page.getByTestId('ask-box')
  for (let round = 0; round < 2; round += 1) {          // 한 번 Cancel 한 뒤에도 다음 이동이 다시 묻는다
    await paletteGo(page, 'Agent Teams', 'tab:org')
    await expect(ask).toContainText('Discard unsaved changes?')
    await ask.getByRole('button', { name: 'Cancel', exact: true }).click()
    await expect(ask).toHaveCount(0)
    await expect(page.getByRole('heading', { level: 1, name: AGENT_NAME, exact: true })).toBeVisible()
    await expect(input).toHaveValue('Review physics answers.')
  }
  await paletteGo(page, 'Agent Teams', 'tab:org')
  await ask.getByRole('button', { name: 'Discard', exact: true }).click()
  await expect(page.getByTestId('agent-detail-header')).toHaveCount(0)
  await expect(page.getByTestId('agent-teams-section')).toBeInViewport()
  // 버린 뒤 다시 열면 서버의 글이고, 고친 것이 없는 상세는 묻지 않고 닫힌다
  await openAgent(page)
  await expect(input).toHaveValue('')
  await paletteGo(page, 'Agent Teams', 'tab:org')
  await expect(page.getByTestId('agent-detail-header')).toHaveCount(0)
  await expect(ask).toHaveCount(0)
})

test('⌘K Apps asks before it closes Del\'s page with an unsaved prompt, and Cancel keeps the page and the text', async ({ page }) => {
  await stubAgentsTab(page, { roster: [STUB_CLAUDE] })
  await listDel(page)
  await page.route('**/api/platform-agents/del/system-prompt', (r) => r.fulfill({ json: delFile('prompts/system.md', DEL_PROMPT_TEXT,
    { editable: true, reason: null }) }))
  await page.goto('/')
  await expectRosterLoaded(page)
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  await openDel(page)
  const input = page.getByTestId('del-system-prompt-input')
  await expect(input).toHaveValue(DEL_PROMPT_TEXT)
  const edited = `${DEL_PROMPT_TEXT}Keep every answer short.\n`
  await input.fill(edited)
  const ask = page.getByTestId('ask-box')
  await paletteGo(page, 'Apps', 'tab:apps')
  await expect(ask).toContainText('Discard unsaved changes?')
  await ask.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(page.getByTestId('del-detail')).toBeVisible()
  await expect(input).toHaveValue(edited)
  await paletteGo(page, 'Apps', 'tab:apps')
  await ask.getByRole('button', { name: 'Discard', exact: true }).click()
  await expect(page.getByTestId('del-detail')).toHaveCount(0)
  // Del 상세에는 앱 창이 없다 - Apps 는 첫 에이전트의 상세를 연다
  await expect(page.getByTestId('agent-detail-header').locator('h1')).toHaveText('Claude Code')
})

// Refresh · 고정값 저장 · 스킬 저장 · 탭 진입이 같은 다시 읽기(Agents 의 loadDel)를 쓴다 - 그 읽기가 실패해도 본문이 Loading 으로 내려가 고치던 글을 버리지 않고,
// 실패 한 줄을 세우고 까닭은 접어 둔다. Retry 가 다시 읽어 성공하면 그 줄이 걷힌다
const PROFILE_DOWN = 'Profile store is down'
const profileDown = (route) => route.fulfill({ status: 500, json: { detail: PROFILE_DOWN } })

test('a failed refresh of Del\'s profile keeps the page and the typed prompt, says so in one line, and Retry clears that', async ({ page }) => {
  await stubAgentsTab(page, { roster: [STUB_CLAUDE] })
  await listDel(page)
  await page.route('**/api/platform-agents/del/system-prompt', (r) => r.fulfill({ json: delFile('prompts/system.md', DEL_PROMPT_TEXT,
    { editable: true, reason: null }) }))
  await openAgents(page)
  await openDel(page)
  const detail = page.getByTestId('del-detail')
  const input = page.getByTestId('del-system-prompt-input')
  await expect(input).toHaveValue(DEL_PROMPT_TEXT)
  const edited = `${DEL_PROMPT_TEXT}Keep every answer short.\n`
  await input.fill(edited)
  await page.route('**/api/platform-agents/del/profile', profileDown)       // 뒤에 건 길이 먼저 답한다(Playwright) - 이제부터 프로필 읽기는 500 이다
  await detail.getByRole('button', { name: 'Refresh', exact: true }).click()
  const stale = detail.getByTestId('del-reload-error')
  await expect(stale).toContainText("Couldn't refresh Del")
  await expect(stale.getByText(PROFILE_DOWN)).toBeHidden()
  await expect(detail.getByTestId('del-model-section')).toBeVisible()      // 실패를 받은 뒤의 화면이다 - 본문과 고친 글이 그대로다
  await expect(input).toHaveValue(edited)
  await page.unroute('**/api/platform-agents/del/profile', profileDown)    // 스텁의 성공 답이 다시 받는다
  await stale.getByRole('button', { name: 'Retry', exact: true }).click()
  await expect(stale).toHaveCount(0)
  await expect(input).toHaveValue(edited)
})

test('when Del\'s profile cannot be read at all, its page says so instead of loading forever, and Retry loads it', async ({ page }) => {
  await stubAgentsTab(page, { roster: [STUB_CLAUDE], delProfile: null })   // 처음부터 프로필 읽기가 500('down')이다
  await listDel(page)
  await openAgents(page)
  await openDel(page)
  const detail = page.getByTestId('del-detail')
  const failed = detail.getByTestId('del-reload-error')
  await expect(failed).toContainText("Couldn't load Del")
  await expect(detail.getByText('Loading Del')).toHaveCount(0)
  await expect(detail.getByTestId('del-model-section')).toHaveCount(0)
  await page.route('**/api/platform-agents/del/profile', (r) => r.fulfill({ json: DEL_PROFILE }))
  await failed.getByRole('button', { name: 'Retry', exact: true }).click()
  await expect(failed).toHaveCount(0)
  await expect(detail.getByTestId('del-model-section')).toBeVisible()
})

// 읽기 둘이 겹치면(저장 둘 · Refresh 연타) 마지막으로 시작한 읽기의 답만 받는다. 앞 읽기의 답을 붙잡아 두었다가 뒤 읽기의 답이 정해진 뒤에 풀어 두 순서를 다 잰다
test('a late answer from an older read of Del\'s profile neither hides a newer failure nor brings an old failure back', async ({ page }) => {
  await stubAgentsTab(page, { roster: [STUB_CLAUDE] })
  await listDel(page)
  await openAgents(page)
  await openDel(page)
  const detail = page.getByTestId('del-detail')
  await expect(detail.getByTestId('del-model-section')).toBeVisible()
  const refresh = detail.getByRole('button', { name: 'Refresh', exact: true })
  const stale = detail.getByTestId('del-reload-error')
  const OLD_SNAPSHOT = 'An older snapshot of Del'
  // 프로필 읽기마다 차례로 하나씩 꺼내 답한다 - 붙잡을 답은 풀어 줄 때까지 기다린다
  const answers = []
  await page.route('**/api/platform-agents/del/profile', (route) => answers.shift()(route))
  const held = () => {
    let release
    const gate = new Promise((resolve) => { release = resolve })
    return { release, answer: (reply) => async (route) => { await gate; return reply(route) } }
  }
  const settled = (status) => page.waitForResponse((r) => new URL(r.url()).pathname === '/api/platform-agents/del/profile' && r.status() === status)
  // 실패를 받은 화면이 다시 그릴 틈 - 아무것도 바뀌지 않아야 하는 자리라 보이는 신호가 없다
  const letItRender = () => page.waitForTimeout(300)

  // 1) 앞 읽기(성공)가 늦게 온다 - 뒤 읽기의 실패 알림이 남고 옛 프로필은 서지 않는다
  const first = held()
  answers.push(first.answer((route) => route.fulfill({ json: { ...DEL_PROFILE, description: OLD_SNAPSHOT } })), profileDown)
  await refresh.click()
  await refresh.click()
  await expect(stale).toContainText(PROFILE_DOWN)
  const lateSuccess = settled(200)
  first.release()
  await lateSuccess
  await letItRender()
  await expect(stale).toContainText(PROFILE_DOWN)
  await expect(detail.getByText(OLD_SNAPSHOT)).toHaveCount(0)

  // 2) 앞 읽기(실패)가 늦게 온다 - 뒤 읽기의 성공이 걷은 알림이 되살아나지 않는다
  const second = held()
  answers.push(second.answer(profileDown), (route) => route.fulfill({ json: DEL_PROFILE }))
  await refresh.click()
  await refresh.click()
  await expect(stale).toHaveCount(0)
  const lateFailure = settled(500)
  second.release()
  await lateFailure
  await letItRender()
  await expect(stale).toHaveCount(0)
  await expect(detail.getByTestId('del-model-section')).toBeVisible()
})

test('a read-only Del shows its whole prompt with the reason and no Save', async ({ page }) => {
  const reason = 'Open Nabla on this computer or sign in as the owner to edit Del'
  await stubAgentsTab(page, { roster: [STUB_CLAUDE] })
  await listDel(page)
  await page.route('**/api/platform-agents/del/system-prompt', (r) => r.fulfill({ json: delFile('prompts/system.md', DEL_PROMPT_TEXT, { reason }) }))
  await openAgents(page)
  await openDel(page)
  const section = page.getByTestId('del-system-prompt')
  await expect(section.getByTestId('del-system-prompt-text')).toHaveText(DEL_PROMPT_TEXT.trim())
  await expect(section.getByTestId('del-system-prompt-reason')).toHaveText(reason)
  await expect(section.getByRole('button', { name: 'Save', exact: true })).toHaveCount(0)
  await expect(section.locator('textarea')).toHaveCount(0)
})

// ═════════════════════════════════════════════════════════════════════════════════════════════════
// 격리 mock 인스턴스 - 데이터 뿌리에 쓴다
// ═════════════════════════════════════════════════════════════════════════════════════════════════

test.describe('Agent Hub edits on the isolated mock instance', () => {
  test.skip(!MOCK, NEEDS_MOCK)
  test.describe.configure({ mode: 'default' })         // 모두 씨앗의 같은 에이전트 문서를 고치고 되돌린다 - 나란히 돌면 서로의 저장이 판을 바꿔 409 가 난다

  // 카드는 얼굴 · 이름이고, 손볼 것이 있으면 상태 낱말이다(D584). 실행체 줄은 없다. Del 의 월간 한도(D581)의 사용량 줄도 없다 - D651 3단계로 Del 은 채팅 엔진의 Claude Code 구독으로만
  // 돌고 서버의 사용량에 Del 의 한도 창이 없다(`Agents.jsx` 의 `agent-usage-del` 이 서지 않는다)
  test('the Del card shows only its name and its state', async ({ page, request }) => {
    await needsDel(request)
    await openHub(page, { del: true })
    const card = page.getByTestId('del-card')
    await expect(card.getByTestId('del-row-open')).toHaveAccessibleName('Del')
    await expect(card.getByTestId('hub-card-subtitle')).toHaveCount(0)             // 다른 카드의 흐린 한 줄(모델)도 없다(D769)
    // 낱말은 서버가 말한 상태다 - 준비된 Del 과 아직 모르는 Del 에는 서지 않는다
    const { readiness } = await delGet(page, '/api/platform-agents/del/profile')
    const state = card.getByTestId('agent-state-del')
    if (['ready', 'unknown'].includes(readiness.state)) await expect(card).toHaveText('Del')
    else await expect(state).toHaveAttribute('data-state', readiness.state)
    await expect(card).not.toContainText(/Runs on|Picks a connected model|Built in|OpenRouter/)
    await expect(card.getByTestId('agent-usage-del')).toHaveCount(0)
  })

  test('a system prompt saved on the agent page is there after a reload', async ({ page, request }) => {
    const original = await rosterDoc(request, AGENT)
    const text = `You review physics answers ${uid()}.\nCheck every unit.`
    try {
      await openHub(page)
      await openProviderPage(page)
      const section = page.getByTestId('agent-system-prompt')
      await section.getByTestId('agent-system-prompt-input').fill(text)
      await section.getByTestId('agent-system-prompt-save').click()
      await expect(section.getByTestId('agent-system-prompt-status')).toHaveText('Saved', SAVED)
      await expect(section.getByTestId('agent-system-prompt-save')).toHaveCount(0)
      expect((await json(await api(request, 'GET', `/api/registry/roster/${AGENT}/system-prompt`))).text).toBe(text)
      await page.reload()
      await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
      await openProviderPage(page)
      await expect(page.getByTestId('agent-system-prompt-input')).toHaveValue(text)
    } finally {
      await restoreAgent(request, original)
    }
  })

  test('an attached skill opens to its file, asks before it saves, and the saved text comes back after a reload', async ({ page, request }) => {
    const name = `e2e_hub_${uid()}`
    const original = await rosterDoc(request, AGENT)
    await makeSkill(request, name, 'Hub unit check')
    try {
      await attachSkill(request, AGENT, `${name}.md`)
      await openHub(page)
      await openProviderPage(page)
      const row = page.locator(`[data-testid="attached-skill"][data-file="${name}.md"]`)
      await expect(row.getByTestId('agent-skill-toggle')).toHaveAttribute('aria-expanded', 'false')
      // 줄은 이름 한 줄이고 설명은 툴팁이다
      await expect(row.getByTestId('agent-skill-toggle')).toHaveAttribute('title', 'Checks that every quantity carries a unit')
      await expect(row).not.toContainText('Checks that every quantity carries a unit')
      await row.getByTestId('agent-skill-toggle').click()
      await expect(row.getByTestId('agent-skill-toggle')).toHaveAttribute('aria-expanded', 'true')
      const before = (await skillDetail(request, name)).content
      const input = row.getByTestId('agent-skill-input')
      await expect(input).toHaveValue(before)
      await expect(row.getByTestId('agent-skill-used-by')).toHaveCount(0)           // 다른 에이전트 · 팀이 안 쓰면 그 줄이 없다

      const edited = before.replace('2. Compare each unit with the expected one.', '2. Compare each unit with the expected one.\n3. Say which unit is wrong.')
      expect(edited).not.toBe(before)
      await input.fill(edited)
      await row.getByTestId('agent-skill-save').click()
      const dialog = confirmDialog(page)
      await expect(dialog.getByRole('heading', { level: 2 })).toHaveText('Modify the repository file?')
      await expect(dialog).toContainText('This edit will also modify the file for Hub unit check in the repository.')
      await expect(dialog).not.toContainText('registry/')
      await expect(page.getByTestId('skill-repo-confirm-continue')).toBeFocused()
      await dialog.getByRole('button', { name: 'Cancel', exact: true }).click()
      await expect(dialog).toHaveCount(0)
      await expect(input).toHaveValue(edited)                              // Cancel 은 고친 글을 그대로 둔다
      expect((await skillDetail(request, name)).content).toBe(before)       // 파일도 그대로다

      await row.getByTestId('agent-skill-save').click()
      await page.getByTestId('skill-repo-confirm-continue').click()
      await expect(row.getByTestId('agent-skill-status')).toHaveText('Saved', SAVED)
      await expect.poll(async () => (await skillDetail(request, name)).content, SAVED).toBe(fileText(edited))
      await page.reload()
      await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
      await openProviderPage(page)
      await row.getByTestId('agent-skill-toggle').click()
      await expect(row.getByTestId('agent-skill-input')).toHaveValue(fileText(edited))
    } finally {
      await restoreAgent(request, original)
      await removeSkill(request, name)
    }
  })

  test('a skill save made from a stale copy shows the server sentence and Reload', async ({ page, request }) => {
    const name = `e2e_stale_${uid()}`
    const original = await rosterDoc(request, AGENT)
    await makeSkill(request, name, 'Stale check')
    try {
      await attachSkill(request, AGENT, `${name}.md`)
      await openHub(page)
      await openProviderPage(page)
      const row = page.locator(`[data-testid="attached-skill"][data-file="${name}.md"]`)
      await row.getByTestId('agent-skill-toggle').click()
      const before = (await skillDetail(request, name)).content
      await expect(row.getByTestId('agent-skill-input')).toHaveValue(before)
      // 다른 곳(Repository · 다른 창)이 먼저 고친다 - 판 없이 쓰는 옛 길이다
      const elsewhere = before.replace('Every quantity has a unit', 'Every quantity has its unit')
      await json(await api(request, 'PUT', `/api/skills/${name}`, { content: elsewhere }))
      await row.getByTestId('agent-skill-input').fill(`${before}\nMy own note.\n`)
      await row.getByTestId('agent-skill-save').click()
      await page.getByTestId('skill-repo-confirm-continue').click()
      const alert = row.getByRole('alert')
      await expect(alert).toContainText("Couldn't save the change — this skill changed since you opened it. Reload it and try again")
      expect((await skillDetail(request, name)).content).toBe(fileText(elsewhere))     // 덮지 않았다
      await row.getByRole('button', { name: 'Reload', exact: true }).click()            // 문장 바로 옆의 단추다
      await expect(row.getByTestId('agent-skill-input')).toHaveValue(fileText(elsewhere))
      await expect(row.getByRole('alert')).toHaveCount(0)
    } finally {
      await restoreAgent(request, original)
      await removeSkill(request, name)
    }
  })

  test('Detach asks before it drops an unsaved skill edit: Cancel keeps the skill and the text, Discard detaches it', async ({ page, request }) => {
    const name = `e2e_detach_${uid()}`
    const original = await rosterDoc(request, AGENT)
    await makeSkill(request, name, 'Answer units')
    try {
      await attachSkill(request, AGENT, `${name}.md`)
      await openHub(page)
      await openProviderPage(page)
      const row = page.locator(`[data-testid="attached-skill"][data-file="${name}.md"]`)
      await row.getByTestId('agent-skill-toggle').click()
      const before = (await skillDetail(request, name)).content
      const input = row.getByTestId('agent-skill-input')
      await expect(input).toHaveValue(before)
      const typed = `${before}\nOne more check before detaching.\n`
      await input.fill(typed)
      const detach = row.getByRole('button', { name: 'Detach Answer units', exact: true })
      await detach.click()
      const ask = page.getByTestId('ask-box')
      await expect(ask).toContainText('Discard unsaved changes?')
      await ask.getByRole('button', { name: 'Cancel', exact: true }).click()
      await expect(ask).toHaveCount(0)
      await expect(row).toHaveCount(1)
      await expect(input).toHaveValue(typed)                                          // Cancel 은 떼지도 버리지도 않는다
      expect((await rosterDoc(request, AGENT)).harness?.skills || []).toContain(`${name}.md`)
      await detach.click()
      await page.getByTestId('ask-box').getByRole('button', { name: 'Discard', exact: true }).click()
      await expect(row).toHaveCount(0, SAVED)
      await expect.poll(async () => (await rosterDoc(request, AGENT)).harness?.skills || [], SAVED).not.toContain(`${name}.md`)
      expect((await skillDetail(request, name)).content).toBe(before)                 // 버린 글은 파일에 닿지 않았다
    } finally {
      await restoreAgent(request, original)
      await removeSkill(request, name)
    }
  })

  test('Del\'s page shows the whole prompt without Technical details, skills open to their files, and the model is there', async ({ page, request }) => {
    await needsDel(request)
    test.skip(DEL_EDITABLE, 'This instance lets the owner edit Del - the owner cases below cover it')
    const prompt = await delGet(page, DEL_PROMPT)
    expect([prompt.editable, prompt.reason]).toEqual([false, OWNER_ONLY])
    await openHub(page, { del: true })
    await openDel(page)
    const detail = page.getByTestId('del-detail')
    await expect(detail.getByTestId('del-technical-details')).not.toHaveAttribute('open', '')
    await expect(detail.getByTestId('del-system-prompt-text')).toContainText(prompt.text.split('\n').find((line) => line.trim()).replace(/^#+\s*/, ''))
    await expect(detail.getByTestId('del-system-prompt-reason')).toHaveText(OWNER_ONLY)
    await expect(detail.getByTestId('del-model-section')).toBeVisible()
    await expect(detail.getByTestId('del-model-section').locator('select')).toHaveCount(0)      // 고를 칸이 없다(D673)
    await delSkill(page).click()
    const skill = await delGet(page, delSkillPath(DEL_SKILL))
    await expect(detail.getByTestId('del-skill-text')).toContainText(`name: ${DEL_SKILL}`)
    await expect(detail.getByTestId('del-skill-text')).toContainText(skill.text.trim().split('\n').at(-1).trim())
  })

  // Del 의 모델 · 강도는 고정이다(D673) - 상세에는 고를 칸이 없고, 설정 길은 다른 모델 · 강도를 거절하고 고정값을 바꾸지 않는다
  test("Del's page offers no model or effort pick, and the settings route refuses another model for Del", async ({ page, request }) => {
    await needsDel(request)
    const pinned = async () => (await json(await api(request, 'GET', '/api/settings'))).platform_agents?.del ?? null
    const seeded = await pinned()
    await openHub(page, { del: true })
    await openDel(page)
    const detail = page.getByTestId('del-detail')
    await expect(detail.getByTestId('del-model-section')).toBeVisible()
    await expect(detail.locator('select')).toHaveCount(0)
    for (const gone of ['del-pin', 'del-effort', 'del-pin-ignored']) await expect(detail.getByTestId(gone)).toHaveCount(0)
    const other = { agent_id: null, model_id: 'claude-code', submodel: 'claude-sonnet-5', effort: 'high' }
    const res = await api(request, 'PUT', '/api/settings', { platform_agents: { del: other } })
    expect(res.status()).toBe(400)
    expect((await res.json()).detail).toContain("Del's model is fixed")
    expect(await pinned()).toEqual(seeded)
  })

  // ⌘K 로 팀을 열면 신호가 둘이다(Agent Teams 자리 · 열린 팀) - 질문은 한 번만 서고, 답하기 전에는 상세가 그대로다(D699 - 보기를 떠나는 모든 길이 한 관문을 지난다).
  // Cancel 은 상세와 글을 지키고, Discard 뒤에만 팀이 선다
  test('opening an agent team from ⌘K over an edited agent page asks once before the team opens, and Cancel keeps the page', async ({ page, request }) => {
    const id = `e2e_hubsq_${uid()}`
    const name = `Hub edit team ${id}`
    await json(await api(request, 'POST', '/api/structures', {
      meta: { id, name, version: 1, status: 'draft', description: 'agent-hub-edit fixture - deleted by the spec' },
      graph: { nodes: [{ id: 'one', agent_ref: AGENT, role_prompt: 'answer', position: { x: 80, y: 120 } }], edges: [], parallel_groups: [], final_output: 'one' },
      policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
    }))
    try {
      await page.goto('/')
      await expectRosterLoaded(page)          // goto 바로 뒤에 - 상세를 연 뒤에는 첫 로스터 읽기가 최근 요청 100개 밖으로 밀린다(frame.js)
      await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
      await openProviderPage(page)
      const input = page.getByTestId('agent-system-prompt-input')
      const typed = `Review physics answers ${uid()}.`
      await input.fill(typed)
      const ask = page.getByTestId('ask-box')
      const teamDetail = page.getByTestId('team-detail')
      await paletteGo(page, name, `team:${id}`)
      await expect(ask).toHaveCount(1)
      await expect(ask).toContainText('Discard unsaved changes?')
      await expect(teamDetail).toHaveCount(0)
      await ask.getByRole('button', { name: 'Cancel', exact: true }).click()
      await expect(ask).toHaveCount(0)
      await expect(teamDetail).toHaveCount(0)
      await expect(page.getByRole('heading', { level: 1, name: AGENT_NAME, exact: true })).toBeVisible()
      await expect(input).toHaveValue(typed)
      await paletteGo(page, name, `team:${id}`)
      await ask.getByRole('button', { name: 'Discard', exact: true }).click()
      await expect(page.getByTestId('agent-detail-header')).toHaveCount(0)
      await expect(teamDetail).toBeVisible()
      await expect(ask).toHaveCount(0)
    } finally {
      await removeTeam(request, id)
    }
  })
})

// ═════════════════════════════════════════════════════════════════════════════════════════════════
// owner 계정 인스턴스 - Del 을 고친다(API 는 코드 사본에서 돈다)
// ═════════════════════════════════════════════════════════════════════════════════════════════════

test.describe('Del editing for the owner account', () => {
  test.skip(!DEL_EDITABLE, 'Needs an instance where this owner account may edit Del (NABLA_E2E_DEL_EDITABLE=1)')

  test('the owner edits Del\'s system prompt behind the repository confirm, and the text survives a reload', async ({ page }) => {
    const opened = await delGet(page, DEL_PROMPT)
    expect(opened.editable, 'this instance must let the owner edit Del').toBe(true)
    const edited = `${opened.text.replace(/\n+$/, '')}\n\nE2E note ${uid()}.`
    try {
      await openHub(page, { del: true })
      await openDel(page)
      const section = page.getByTestId('del-system-prompt')
      const input = section.getByTestId('del-system-prompt-input')
      await expect(input).toHaveValue(opened.text)
      await expect(section.getByTestId('del-system-prompt-count')).toHaveText(`${number(opened.text.length)} / 32,000`)
      await input.fill(edited)
      await section.getByTestId('del-system-prompt-save').click()
      await expect(confirmDialog(page)).toContainText(CONFIRM_BODY)
      await confirmDialog(page).getByRole('button', { name: 'Cancel', exact: true }).click()
      await expect(confirmDialog(page)).toHaveCount(0)
      await expect(input).toHaveValue(edited)
      expect((await delGet(page, DEL_PROMPT)).text).toBe(opened.text)
      await section.getByTestId('del-system-prompt-save').click()
      await page.getByTestId('skill-repo-confirm-continue').click()
      await expect(section.getByTestId('del-system-prompt-status')).toHaveText('Saved', SAVED)
      expect((await delGet(page, DEL_PROMPT)).text).toBe(fileText(edited))
      await page.reload()
      await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
      await openDel(page)
      await expect(page.getByTestId('del-system-prompt-input')).toHaveValue(fileText(edited))
    } finally {
      await restoreDel(page, DEL_PROMPT, opened.text)
    }
  })

  test('the owner edits one of Del\'s skill files the same way', async ({ page }) => {
    const path = delSkillPath(DEL_SKILL)
    const opened = await delGet(page, path)
    expect(opened.editable, 'this instance must let the owner edit Del').toBe(true)
    const edited = `${opened.text.replace(/\n+$/, '')}\n\nE2E step ${uid()}.`
    try {
      await openHub(page, { del: true })
      await openDel(page)
      await delSkill(page).click()
      const editor = page.getByTestId('del-skill-editor')
      const input = editor.getByTestId('del-skill-input')
      await expect(input).toHaveValue(opened.text)
      await input.fill(edited)
      await editor.getByTestId('del-skill-save').click()
      await expect(confirmDialog(page)).toContainText(`This edit will also modify the file for ${DEL_SKILL} in the repository.`)
      await confirmDialog(page).getByRole('button', { name: 'Cancel', exact: true }).click()
      await expect(input).toHaveValue(edited)
      expect((await delGet(page, path)).text).toBe(opened.text)
      await editor.getByTestId('del-skill-save').click()
      await page.getByTestId('skill-repo-confirm-continue').click()
      await expect(editor.getByTestId('del-skill-status')).toHaveText('Saved', SAVED)
      expect((await delGet(page, path)).text).toBe(fileText(edited))
      await page.reload()
      await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
      await openDel(page)
      await delSkill(page).click()
      await expect(page.getByTestId('del-skill-input')).toHaveValue(fileText(edited))
    } finally {
      await restoreDel(page, path, opened.text)
    }
  })

  test('a Del save made from a stale copy shows the server sentence and Reload', async ({ page }) => {
    const opened = await delGet(page, DEL_PROMPT)
    expect(opened.editable, 'this instance must let the owner edit Del').toBe(true)
    const elsewhere = fileText(`${opened.text.replace(/\n+$/, '')}\n\nChanged elsewhere ${uid()}.`)
    try {
      await openHub(page, { del: true })
      await openDel(page)
      const section = page.getByTestId('del-system-prompt')
      await expect(section.getByTestId('del-system-prompt-input')).toHaveValue(opened.text)
      expect((await delPut(page, DEL_PROMPT, elsewhere, opened.version)).ok()).toBe(true)
      await section.getByTestId('del-system-prompt-input').fill(`${opened.text}My edit.\n`)
      await section.getByTestId('del-system-prompt-save').click()
      await page.getByTestId('skill-repo-confirm-continue').click()
      const alert = section.getByRole('alert')
      await expect(alert).toContainText(STALE)
      expect((await delGet(page, DEL_PROMPT)).text).toBe(elsewhere)
      await section.getByRole('button', { name: 'Reload', exact: true }).click()
      await expect(section.getByTestId('del-system-prompt-input')).toHaveValue(elsewhere)
    } finally {
      await restoreDel(page, DEL_PROMPT, opened.text)
    }
  })
})

// ═════════════════════════════════════════════════════════════════════════════════════════════════
// 그림 - NABLA_AGENT_HUB_SCREENSHOTS
// ═════════════════════════════════════════════════════════════════════════════════════════════════

for (const theme of ['light', 'dark']) {
  test(`capture the Agent Hub editing screens (${theme} theme)`, async ({ page, request }) => {
    test.skip(!SHOTS || !MOCK, 'Opt-in screenshots on an isolated mock instance (NABLA_AGENT_HUB_SCREENSHOTS)')
    test.setTimeout(180_000)
    mkdirSync(SHOTS, { recursive: true })
    await page.setViewportSize({ width: 1440, height: 900 })
    await withTheme(page, theme)
    const shot = async (name) => {
      await settle(page, theme)
      await page.screenshot({ path: join(SHOTS, `${name}-${theme}.png`), animations: 'disabled' })
    }
    const delPrompt = await delGet(page, DEL_PROMPT)
    if (DEL_EDITABLE) {
      // owner 인스턴스 - Del 의 고치는 칸과 확인 창만 찍는다(로스터 그림은 다른 판이 찍는다)
      expect(delPrompt.editable, 'this instance must let the owner edit Del').toBe(true)
      await openHub(page, { del: true })
      await openDel(page)
      const section = page.getByTestId('del-system-prompt')
      await expect(section.getByTestId('del-system-prompt-input')).toBeVisible()
      await expect(page.getByTestId('del-model-section')).toBeVisible(SAVED)      // Model 구역 - 고를 칸 없이 Del 이 도는 모델을 말한다(D673)
      await shot('del-detail-editable')
      await section.getByTestId('del-system-prompt-input').fill(`${delPrompt.text}One more rule for the screenshot.\n`)
      await section.getByTestId('del-system-prompt-save').click()
      await expect(confirmDialog(page)).toBeVisible()
      await shot('del-repo-confirm')
      await confirmDialog(page).getByRole('button', { name: 'Cancel', exact: true }).click()
      await section.getByTestId('del-system-prompt-revert').click()
      return
    }
    const name = `e2e_shot_${uid()}`
    const original = await rosterDoc(request, AGENT)
    await makeSkill(request, name, 'Unit check')
    try {
      await attachSkill(request, AGENT, `${name}.md`)
      await openHub(page, { del: true })
      await shot('agent-hub-grid')
      await openProviderPage(page)
      const prompt = page.getByTestId('agent-system-prompt')
      await prompt.getByTestId('agent-system-prompt-input').fill('You review physics answers.\nCheck every quantity for a unit and name the one that is wrong.')
      await prompt.scrollIntoViewIfNeeded()
      await shot('agent-detail-system-prompt')
      await prompt.getByTestId('agent-system-prompt-revert').click()
      const row = page.locator(`[data-testid="attached-skill"][data-file="${name}.md"]`)
      await row.getByTestId('agent-skill-toggle').click()
      await expect(row.getByTestId('agent-skill-input')).toBeVisible()
      await row.scrollIntoViewIfNeeded()
      await shot('agent-skill-expanded')
      const input = row.getByTestId('agent-skill-input')
      await input.fill(`${await input.inputValue()}\nOne more check.\n`)
      await row.getByTestId('agent-skill-save').click()
      await expect(confirmDialog(page)).toBeVisible()
      await shot('skill-repo-confirm')
      await confirmDialog(page).getByRole('button', { name: 'Cancel', exact: true }).click()
      await row.getByTestId('agent-skill-revert').click()
      await backFromAgent(page).click()
      await openDel(page)
      await expect(page.getByTestId('del-system-prompt').getByTestId('del-system-prompt-text')).toBeVisible()
      await expect(page.getByTestId('del-model-section')).toBeVisible(SAVED)
      await shot('del-detail')
      await page.getByTestId('del-system-prompt').scrollIntoViewIfNeeded()
      await shot('del-detail-read-only')
    } finally {
      await restoreAgent(request, original)
      await removeSkill(request, name)
    }
  })
}

// 스텁 판 - 에이전트 상세의 고칠 수 없는 편(서버가 까닭을 준다)
test('an agent whose prompt this page cannot change shows the full text and the reason', async ({ page }) => {
  const reason = "Agents built in Studio can't be changed on this version"
  await stubAgentsTab(page, { roster: [STUB_CLAUDE], statuses: { claude: { installed: true } } })
  await page.route('**/api/registry/roster/claude/system-prompt', (r) => r.fulfill({ json: agentPrompt('claude', {
    editable: false, reason, file: 'claude.md', text: 'You plan the week.\nKeep it short.' }) }))
  await openAgents(page)
  await openAgent(page)
  const section = page.getByTestId('agent-system-prompt')
  await expect(section.getByTestId('agent-system-prompt-text')).toHaveText('You plan the week. Keep it short.')
  await expect(section.getByTestId('agent-system-prompt-reason')).toHaveText(reason)
  await expect(section.locator('textarea')).toHaveCount(0)
  await expect(section.getByTestId('agent-system-prompt-count')).toHaveCount(0)
})
