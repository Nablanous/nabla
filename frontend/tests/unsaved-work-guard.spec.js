// 저장하지 않은 작업의 떠남 보호(D492) — 웹은 beforeunload, 데스크톱 셸은 preload 브리지(`window.nabla.desktop.unsaved`)로 셸이 묻는다.
// 셸은 이 스펙에서 가짜다: 브리지를 심고(addInitScript) 셸이 하듯 `window.__unsaved(kind)` 로 응답기를 부른다 - 셸 쪽 순서(창 닫기 · 끝내기 · 새로고침 ·
// 업데이트 앞의 Save / Discard / Cancel)는 desktop/test/unsaved-*.test.mjs 가 잰다. 여기서는 화면이 정확히 무엇을 답하고 무엇을 하는지 본다:
// 어느 편집기가 잃을 것으로 올라오는가 · Save 가 정말 저장하는가 · Discard 가 정리하는가. Chat 입력칸과 그 쓰던 글(대화마다 남는 글)의 시험은 Nabla 의 Chat 화면과
// 함께 걷었다(D654) - 봇 대화 창의 입력칸(Discard 만)은 그 창의 판정 시험(tests/surface/test_bot_chats_logic.py)과 등록부 거버넌스가 잰다.
// Chat 시험은 서버 요청을 가로채 인스턴스와 상관없이 돈다. 팀 · 스킬 · 평가를 실제로 저장하는 시험은 격리 mock 인스턴스에서만 돈다(스펙이 만든 것은 지운다).
import { test, expect } from './nablaTest.js'
import { authHeaders } from './auth.js'
import { removeTeam } from './cleanup.js'
import { openAgentHub } from './agentHub.js'
import { UNTITLED_TEAM, answerTeamName, expectStudioSaved, openTeamSettings } from './studio.js'
import { agentPrompt, openAgents, stubAgentsTab } from './agentsTab.js'
import { openConnectAdvanced, openConnectAgents, openSkills, railItem } from './frame.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const MOCK = process.env.NABLA_MOCK_E2E === '1'
const NEEDS_MOCK = 'Saves for real, so it needs the isolated mock instance'

// ── 가짜 셸 ──────────────────────────────────────────────────────────────────────────────────────

// 셸의 브리지 - 업데이터 쪽은 꺼진 개발 실행처럼(disabled) 두고, 응답기만 걸어 window.__unsaved 로 부른다
async function fakeShell(page) {
  await page.addInitScript(() => {
    window.__unsaved = null
    window.nabla = {
      desktop: {
        version: '0.3.0',
        backendVersion: '0.3.0',
        getStatus: async () => ({ status: 'idle', current: '0.3.0', offered: null, progress: null, error: null, checkedAt: null,
          failedAt: null, disabled: true, restart: false, held: null }),
        onStatus: () => () => {},
        check: async () => null,
        download: async () => null,
        updateAndRestart: async () => null,
        quitAndInstall: async () => ({ ok: true }),
        unsaved: { respond: (handler) => { window.__unsaved = handler; return () => { window.__unsaved = null } } },
      },
    }
  })
}
const ask = (page, kind) => page.evaluate((k) => window.__unsaved(k), kind)
const labels = async (page) => (await ask(page, 'query')).items.map((i) => i.label)

// 브라우저가 떠나기 전에 묻게 되는가 - 진짜 beforeunload 처리기를 같은 경로로 불러 본다
const blocksUnload = (page) => page.evaluate(() => {
  const event = new Event('beforeunload', { cancelable: true })
  window.dispatchEvent(event)
  return event.defaultPrevented
})

// ── 저장하지 않는 시험은 서버를 가로채 돈다 ──────────────────────────────────────────────────────
// 대화를 만들고 · 통째 저장하고 · 턴을 시작하고 · 대화마다의 설계를 읽던 가짜는 그 길과 함께 걷었다(D651 3단계).
// 남은 읽기(대화 목록 · 대화 하나 · Del 목록)는 Workspace · Inbox 가 아직 부른다

const SESSION = { id: 's-1', title: 'History one', agent: 'del', updated_at: '2026-10-15T12:00:00' }
async function stubServer(page) {
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname
    if (/^\/api\/(auth|approvals)\//.test(path)) return route.continue()
    if (path === '/api/platform-agents') return route.fulfill({ json: { agents: [{ id: 'del', name: 'Del', available: true }] } })
    if (path === '/api/platform-agents/del/candidates') return route.fulfill({ json: { platform: 'del', candidates: [], pinned: null } })
    if (path === '/api/chat/sessions') return route.fulfill({ json: { sessions: [{ ...SESSION, turns: 1 }] } })
    if (path === '/api/chat/sessions/s-1') {
      return route.fulfill({ json: { ...SESSION, messages: [{ role: 'user', text: 'Saved question' }, { role: 'assistant', text: 'Saved answer', speaker: 'del' }] } })
    }
    if (path === '/api/settings') return route.fulfill({ json: {} })
    return route.fulfill({ json: [] })
  })
}
// ── Studio 도우미 ────────────────────────────────────────────────────────────────────────

const studio = (page) => page.getByTestId('builder-studio')
// 새 팀은 이름 없이 열린다(D532) - 셸의 목록에는 `Studio · Untitled team` 로 적히고, 셸의 Save 는 이름을 묻지 않고 그 이름으로 쓴다
const UNTITLED_LABEL = `Studio · ${UNTITLED_TEAM}`
async function newTeam(page) {
  await page.goto('/')
  await openAgentHub(page)
  await page.keyboard.press('Control+k')
  await page.getByTestId('palette-input').fill('New workflow')
  await page.locator('[data-testid="palette-item"][data-item-id="action:new-workflow"]').click()
  await expect(studio(page)).toBeVisible()
  await expect(page.getByTestId('ask-box')).toHaveCount(0)
}
async function addAgentNode(page) {
  await studio(page).getByRole('button', { name: 'Add node', exact: true }).click()
  await page.getByRole('dialog', { name: 'Add node' }).locator('[data-agent-id="claude"]').click()
}

// ═════════════════════════════════════════════════════════════════════════════════════════════════
// 웹 - 브라우저가 묻는다
// ═════════════════════════════════════════════════════════════════════════════════════════════════

test.describe('web: the browser asks before a half-typed message or an unsaved edit is thrown away', () => {
  test('unsaved Studio edits arm beforeunload until they are saved', async ({ page, request }) => {
    test.skip(!MOCK, NEEDS_MOCK)
    let id
    try {
      await newTeam(page)
      expect(await blocksUnload(page)).toBe(false)                           // 빈 새 팀은 잃을 것이 없다
      await addAgentNode(page)
      expect(await blocksUnload(page)).toBe(true)
      const saved = page.waitForResponse((r) => r.url().endsWith('/api/structures') && r.request().method() === 'POST')
      await studio(page).getByRole('button', { name: 'Save', exact: true }).click()
      await answerTeamName(page, 'E2E unsaved guard web')                    // 이름 없이 연 팀의 첫 Save 는 이름을 묻는다
      id = (await (await saved).json()).meta.id
      await expectStudioSaved(page)
      await expect.poll(() => blocksUnload(page)).toBe(false)
    } finally { await removeTeam(request, id) }
  })

  test('closing the tab with unsaved Studio edits gets the browser prompt; Stay keeps the page, a clean page closes quietly', async ({ page }) => {
    test.skip(!MOCK, NEEDS_MOCK)
    await newTeam(page)
    await addAgentNode(page)
    const dialogs = []
    page.on('dialog', async (dialog) => { dialogs.push(dialog.type()); await dialog.dismiss() })
    await page.close({ runBeforeUnload: true })
    await expect.poll(() => dialogs).toEqual(['beforeunload'])               // 대화상자는 close() 가 돌아온 뒤에 도착한다
    expect(page.isClosed()).toBe(false)                                      // Stay - 고친 것이 그대로 있다
    expect(await blocksUnload(page)).toBe(true)
    await studio(page).getByTestId('studio-close').click()
    await page.getByTestId('ask-box').getByRole('button', { name: 'Discard', exact: true }).click()
    await expect.poll(() => blocksUnload(page)).toBe(false)
    await page.close({ runBeforeUnload: true })
    await expect.poll(() => page.isClosed()).toBe(true)
    expect(dialogs).toEqual(['beforeunload'])                                // 깨끗하면 더 묻지 않았다
  })

  test('the Studio guard goes away with the editor: Discard in the app\'s own prompt leaves nothing armed', async ({ page }) => {
    test.skip(!MOCK, NEEDS_MOCK)
    await newTeam(page)
    await addAgentNode(page)
    expect(await blocksUnload(page)).toBe(true)
    await studio(page).getByTestId('studio-close').click()
    await page.getByTestId('ask-box').getByRole('button', { name: 'Discard', exact: true }).click()
    await expect(studio(page)).toHaveCount(0)
    await expect.poll(() => blocksUnload(page)).toBe(false)
  })
})

// ═════════════════════════════════════════════════════════════════════════════════════════════════
// 데스크톱 셸 - 셸이 묻고 화면이 답한다
// ═════════════════════════════════════════════════════════════════════════════════════════════════

test.describe('desktop shell: the page answers what the shell asks', () => {
  test('with nothing unsaved the answer is an empty list, an empty save and no armed prompt', async ({ page }) => {
    await fakeShell(page)
    await page.goto('/')
    await expect(page.getByTestId('runtime-chat')).toBeVisible()
    expect(await ask(page, 'query')).toEqual({ items: [] })
    expect(await ask(page, 'save')).toEqual({ ok: true, failed: [] })        // 저장할 것이 없으면 성공이다 - 셸은 이 길로 가지도 않는다
    expect(await ask(page, 'discard')).toEqual({ ok: true })
    expect(await ask(page, 'something-else')).toBeNull()                      // 모르는 물음에는 아무것도 하지 않는다
    expect(await blocksUnload(page)).toBe(false)
  })

  test('Studio: the team is listed with Save, Save writes it without asking a name, and the list is empty afterwards', async ({ page, request }) => {
    test.skip(!MOCK, NEEDS_MOCK)
    let id
    try {
      await fakeShell(page)
      await newTeam(page)
      expect(await ask(page, 'query')).toEqual({ items: [] })
      await addAgentNode(page)
      const query = await ask(page, 'query')
      expect(query.items).toEqual([{ id: expect.any(String), label: UNTITLED_LABEL, canSave: true }])
      const saved = page.waitForResponse((r) => r.url().endsWith('/api/structures') && r.request().method() === 'POST')
      const result = await ask(page, 'save')
      const doc = await (await saved).json()
      id = doc.meta.id
      expect(doc.meta.name).toBe(UNTITLED_TEAM)                             // 셸이 창을 닫으며 부르는 Save 는 사람에게 묻지 않는다
      await expect(page.getByTestId('ask-box')).toHaveCount(0)
      expect(result).toEqual({ ok: true, failed: [] })
      await expectStudioSaved(page)
      await expect.poll(async () => (await ask(page, 'query')).items).toEqual([])
      await expect.poll(() => blocksUnload(page)).toBe(false)
    } finally { await removeTeam(request, id) }
  })

  test('Studio: a team without a node is listed but cannot be saved, so the list has no Save and the save answer says why', async ({ page }) => {
    test.skip(!MOCK, NEEDS_MOCK)
    await fakeShell(page)
    await newTeam(page)
    expect(await ask(page, 'query')).toEqual({ items: [] })
    await openTeamSettings(page)
    await studio(page).locator('[data-testid="inspector"] textarea').first().fill('Written before any node exists')
    expect((await ask(page, 'query')).items).toEqual([{ id: expect.any(String), label: UNTITLED_LABEL, canSave: false }])
    expect(await ask(page, 'save')).toEqual({ ok: false, failed: [{ label: UNTITLED_LABEL, error: 'This cannot be saved from here.' }] })
    await addAgentNode(page)                                                  // 노드가 생기면 저장할 수 있다
    expect((await ask(page, 'query')).items.map((i) => i.canSave)).toEqual([true])
  })

  test('Studio: joining a save cannot report success for edits made while it was pending', async ({ page, request }) => {
    test.skip(!MOCK, NEEDS_MOCK)
    let id
    let posted = false
    let release
    const gate = new Promise((resolve) => { release = resolve })
    await fakeShell(page)
    try {
      await newTeam(page)
      await addAgentNode(page)
      await openTeamSettings(page)
      const description = studio(page).locator('[data-testid="inspector"] textarea').first()
      await description.fill('sent to the server')
      await page.route('**/api/structures', async (route) => {
        if (route.request().method() !== 'POST') return route.fallback()
        const response = await route.fetch()
        id = (await response.json()).meta.id
        posted = true
        await gate
        return route.fulfill({ response })
      })
      await studio(page).getByRole('button', { name: 'Save', exact: true }).click()
      await answerTeamName(page, 'E2E unsaved guard pending save')          // 첫 Save 의 이름 - 기다리는 저장 뒤에도 캔버스에 남는다
      await expect.poll(() => posted).toBe(true)
      await description.fill('newer edit still only in the editor')
      await page.evaluate(() => { window.__pendingSaveAnswer = window.__unsaved('save') })
      release()
      const result = await page.evaluate(() => window.__pendingSaveAnswer)
      expect(result.ok).toBe(false)
      await expect(description).toHaveValue('newer edit still only in the editor')
      expect(await blocksUnload(page)).toBe(true)
      expect((await ask(page, 'query')).items.map((item) => item.canSave)).toEqual([true])
      expect(await ask(page, 'save')).toEqual({ ok: true, failed: [] })
      await expect.poll(() => blocksUnload(page)).toBe(false)
    } finally { release(); await removeTeam(request, id) }
  })

  test('Agent Hub: a filled Provider endpoint form is listed without Save, and Discard on Back takes it off the list', async ({ page }) => {
    await fakeShell(page)
    await page.goto('/')
    await openAgentHub(page)
    await page.getByTestId('agents-more').click()
    await page.getByTestId('agents-create').click()
    const surface = page.getByTestId('agent-hub-advanced-setup').getByTestId('create-agent')
    await surface.getByTestId('create-way-endpoint').click()
    await expect(surface.getByTestId('ep-harness')).not.toHaveValue('')        // 하네스는 폼이 저절로 고른다 - 잃을 것이 아니다
    expect(await labels(page)).toEqual([])
    await surface.getByTestId('ep-label').fill('e2e unsaved endpoint')
    await expect.poll(async () => (await ask(page, 'query')).items.map((i) => [i.label, i.canSave]))
      .toEqual([['Studio · New provider endpoint', false]])
    expect(await blocksUnload(page)).toBe(true)
    const saved = await ask(page, 'save')
    expect(saved.ok).toBe(false)
    expect(saved.failed).toEqual([{ label: 'Studio · New provider endpoint', error: 'This cannot be saved from here.' }])
    await surface.getByTestId('create-back').click()
    await page.getByTestId('ask-box').getByRole('button', { name: 'Discard', exact: true }).click()
    await expect(surface).toHaveAttribute('data-step', 'way')
    await expect.poll(() => labels(page)).toEqual([])
    expect(await blocksUnload(page)).toBe(false)
  })

  test('Skills: an unsent skill or eval is listed, Save writes it, and the editors clean up after themselves', async ({ page, request }) => {
    test.skip(!MOCK, NEEDS_MOCK)
    const skill = `e2e_guard_${Math.random().toString(36).slice(2, 8)}`
    const evalId = `e2e_guard_${Math.random().toString(36).slice(2, 8)}`
    await fakeShell(page)
    try {
      await page.goto('/')
      await openSkills(page)
      const tab = page.getByTestId('repository-tab')
      await page.getByTestId('repository-view-skills').click()
      await tab.getByRole('button', { name: 'New skill', exact: true }).first().click()
      const editor = tab.getByTestId('skill-editor')
      await expect(editor).toBeVisible()
      expect(await labels(page)).toEqual([])                                 // 열기만 했다
      await editor.getByText('Advanced', { exact: true }).click()
      await editor.getByLabel('Name', { exact: true }).fill(skill)
      expect((await ask(page, 'query')).items).toEqual([{ id: expect.any(String), label: 'Skills · New skill', canSave: true }])
      expect(await blocksUnload(page)).toBe(true)
      expect(await ask(page, 'save')).toEqual({ ok: true, failed: [] })
      await expect.poll(() => labels(page)).toEqual([])                      // 저장했다 - 편집기는 닫히고 항목도 사라졌다
      await expect(tab.getByTestId('skill-editor')).toHaveCount(0)

      await page.getByTestId('repository-view-evals').click()
      await tab.getByRole('button', { name: 'New eval', exact: true }).first().click()
      const evalEditor = tab.getByTestId('eval-editor')
      expect(await labels(page)).toEqual([])
      await evalEditor.getByText('Advanced', { exact: true }).click()
      await evalEditor.getByLabel('Eval ID', { exact: true }).fill(evalId)
      await evalEditor.getByLabel('Criterion description', { exact: true }).fill('All facts are correct')
      expect((await ask(page, 'query')).items).toEqual([{ id: expect.any(String), label: 'Skills · New eval', canSave: true }])
      expect(await ask(page, 'save')).toEqual({ ok: true, failed: [] })
      await expect.poll(() => labels(page)).toEqual([])
      await tab.getByRole('button', { name: 'New eval', exact: true }).first().click()
      await evalEditor.getByText('Advanced', { exact: true }).click()
      await evalEditor.getByLabel('Eval ID', { exact: true }).fill(`${evalId}_cancelled`)
      await evalEditor.getByRole('button', { name: 'Cancel', exact: true }).click()
      await expect.poll(() => labels(page)).toEqual([])                      // 취소하면 편집기와 함께 항목도 사라진다
      expect(await blocksUnload(page)).toBe(false)
    } finally {
      await request.delete(`${API}/api/skills/${skill}`, { headers: authHeaders() }).catch(() => null)
      await request.delete(`${API}/api/evals/${evalId}`, { headers: authHeaders() }).catch(() => null)
    }
  })

  test('Agent Hub: an edited system prompt is listed with Save, an edited skill file only with Discard', async ({ page }) => {
    const claude = { id: 'claude', name: 'Claude Code', harness_id: 'claude', runtime: 'cli', source: 'user', engine: { command: 'claude' },
      harness: { skills: ['unit_check.md'] } }
    const skillFile = '---\nname: unit_check\ndescription: Checks units\nwhen_to_use: 수치를 다룰 때\ntools: 없음\n---\n# Skill: Unit check\n'
    const puts = []
    await fakeShell(page)
    await stubAgentsTab(page, { roster: [claude], statuses: { claude: { installed: true, logged_in: true } } })
    await page.route('**/api/skills?*', (r) => r.fulfill({ json: { tags: [], skills: [
      { name: 'unit_check', file: 'unit_check.md', title: 'Unit check', description: 'Checks units', draft: false, reasons: [] }] } }))
    await page.route('**/api/skills/unit_check.md', (r) => r.fulfill({ json: { name: 'unit_check', file: 'unit_check.md', title: 'Unit check',
      content: skillFile, version: 's0', used_by: { agents: [{ id: 'claude', name: 'Claude Code' }], teams: [] } } }))
    await page.route('**/api/registry/roster/claude/system-prompt', (r) => {
      if (r.request().method() !== 'PUT') return r.fulfill({ json: agentPrompt('claude') })
      puts.push(r.request().postDataJSON())
      return r.fulfill({ json: agentPrompt('claude', { text: puts.at(-1).text, file: 'claude.md', version: 'v1' }) })
    })
    await openAgents(page)
    await page.locator('.agent-card').filter({ hasText: 'Claude Code' }).getByRole('button', { name: 'Claude Code' }).click()
    await expect(page.getByTestId('agent-system-prompt-input')).toBeVisible()
    expect(await labels(page)).toEqual([])                                   // 열기만 했다

    await page.getByTestId('agent-system-prompt-input').fill('Review the units.')
    await expect.poll(async () => (await ask(page, 'query')).items)
      .toEqual([{ id: expect.any(String), label: 'Agent Hub · Claude Code · System prompt', canSave: true }])
    expect(await blocksUnload(page)).toBe(true)
    expect(await ask(page, 'save')).toEqual({ ok: true, failed: [] })      // 셸의 Save 는 열 때의 판으로 쓴다
    expect(puts).toEqual([{ text: 'Review the units.', base_version: 'v0' }])
    await expect.poll(() => labels(page)).toEqual([])
    await expect(page.getByTestId('agent-system-prompt-status')).toHaveText('Saved')

    // 스킬 원문은 저장소 파일이라 확인 창 없이 셸이 저장할 수 없다 - Discard 만 있다
    const row = page.locator('[data-testid="attached-skill"][data-file="unit_check.md"]')
    await row.getByTestId('agent-skill-toggle').click()
    await expect(row.getByTestId('agent-skill-input')).toHaveValue(skillFile)
    await row.getByTestId('agent-skill-input').fill(`${skillFile}\nOne more step.\n`)
    await expect.poll(async () => (await ask(page, 'query')).items)
      .toEqual([{ id: expect.any(String), label: 'Agent Hub · Claude Code · Skill Unit check', canSave: false }])
    expect((await ask(page, 'save')).failed).toEqual([{ label: 'Agent Hub · Claude Code · Skill Unit check', error: 'This cannot be saved from here.' }])
    expect(await ask(page, 'discard')).toEqual({ ok: true })
    await expect.poll(() => labels(page)).toEqual([])
    await expect(row.getByTestId('agent-skill-input')).toHaveValue(skillFile)
    expect(await blocksUnload(page)).toBe(false)
  })

  test('Skills: saving a Bundle member keeps the Bundle dirty and never offers to save it from the shell', async ({ page }) => {
    await fakeShell(page)
    await stubServer(page)
    await page.goto('/')
    await openSkills(page)
    await page.getByTestId('repository-view-bundles').click()
    await page.getByRole('button', { name: 'New bundle', exact: true }).first().click()
    const bundle = page.getByTestId('bundle-editor')
    await expect(bundle).toBeVisible()
    expect(await labels(page)).toEqual([])
    await bundle.getByLabel('Bundle name').fill('Draft kit')
    // 새로 쓰는 구성원은 담기 창의 단추가 연다 - 그 편집기가 번들의 자리를 대신하고, 끝낼 때(Done) 번들의 타일이 된다(D769)
    await bundle.getByRole('button', { name: 'Add eval', exact: true }).click()
    await page.getByTestId('bundle-member-picker').getByRole('button', { name: 'New eval', exact: true }).click()
    const member = bundle.getByTestId('eval-editor')
    await member.getByLabel('Eval name').fill('Draft check')
    await member.getByLabel('Eval description').fill('Still only a Bundle draft')
    expect((await ask(page, 'query')).items.map((item) => [item.label, item.canSave])).toEqual([
      ['Skills · New bundle', false], ['Skills · Bundle member draft_check', false],
    ])
    expect((await ask(page, 'save')).failed).toHaveLength(2)
    await member.getByRole('button', { name: 'Done', exact: true }).click()
    await expect(member).toHaveCount(0)
    await expect(bundle.locator('[data-member="evals/draft_check.json"]')).toHaveText('Draft check')
    expect((await ask(page, 'query')).items).toEqual([{ id: expect.any(String), label: 'Skills · New bundle', canSave: false }])
    expect(await blocksUnload(page)).toBe(true)
    await bundle.getByRole('button', { name: 'Cancel', exact: true }).click()
    await expect.poll(() => labels(page)).toEqual([])
    expect(await blocksUnload(page)).toBe(false)
  })

  test('Settings: failed embedding saves stay dirty, and Spend limits require their own confirmation flow', async ({ page }) => {
    await fakeShell(page)
    await stubServer(page)
    await page.route('**/api/settings/api-keys', (route) => route.fulfill({ json: { keys: [] } }))
    let rejectSave = true
    const writes = []
    let cfg = { provider: 'none', base_url: '', model: '' }
    await page.route('**/api/settings/memory-embeddings', (route) => {
      if (route.request().method() !== 'PUT') return route.fulfill({ json: cfg })
      const body = route.request().postDataJSON()
      writes.push(body)
      if (rejectSave) return route.fulfill({ status: 400, json: { detail: 'Embedding settings rejected' } })
      cfg = { ...cfg, ...body }
      return route.fulfill({ json: cfg })
    })
    const policy = { daily_cap_usd: 5, reapprove_growth_percent: 20, approval_ttl_hours: 24, nebula_session_budget_usd: 1, day_boundary: 'local' }
    let spendWrites = 0
    await page.route('**/api/spend/policy', (route) => {
      if (route.request().method() !== 'GET') spendWrites++
      return route.fulfill({ json: policy })
    })
    await page.goto('/')
    await railItem(page, 'Settings').click()                        // 레일의 톱니 - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
    const settings = page.getByRole('dialog', { name: 'Settings' })
    // D670 - 절마다 따로 보이고, 한 번 연 절은 숨긴 채 남아 저장하지 않은 작업의 등록이 그대로다
    await settings.getByTestId('settings-nav-spend').click()
    await expect(settings.getByTestId('spend-cap')).toHaveValue('5')
    await settings.getByTestId('settings-nav-memory').click()
    const memory = settings.getByTestId('memory-embeddings-settings')
    await expect(memory.getByRole('radio', { name: 'Off', exact: true })).toHaveAttribute('aria-checked', 'true')
    await expect(memory.getByRole('button', { name: 'Save', exact: true })).toHaveCount(0)       // 저장할 것이 생겨야 선다(D798)
    expect(await labels(page)).toEqual([])
    await memory.getByRole('radio', { name: 'Ollama', exact: true }).click()
    await memory.getByLabel('Model').fill('review-embedding')
    expect((await ask(page, 'query')).items).toEqual([{ id: expect.any(String), label: 'Settings · Search by meaning', canSave: true }])
    expect((await ask(page, 'save')).ok).toBe(false)
    await expect(memory.getByRole('alert')).toContainText(/Couldn't save search by meaning.*embedding settings rejected/)
    expect(await blocksUnload(page)).toBe(true)
    rejectSave = false
    expect(await ask(page, 'save')).toEqual({ ok: true, failed: [] })
    await expect.poll(() => labels(page)).toEqual([])
    expect(writes).toHaveLength(2)
    expect(writes[1]).toMatchObject({ provider: 'ollama', model: 'review-embedding' })
    await settings.getByTestId('settings-nav-spend').click()
    await settings.getByTestId('spend-cap').fill('4')
    expect((await ask(page, 'query')).items).toEqual([{ id: expect.any(String), label: 'Settings · Spend limits', canSave: false }])
    expect((await ask(page, 'save')).ok).toBe(false)
    expect(spendWrites).toBe(0)
    await settings.getByTestId('settings-nav-approvals').click()      // 다른 절로 가도 등록은 남는다
    expect((await ask(page, 'query')).items).toEqual([{ id: expect.any(String), label: 'Settings · Spend limits', canSave: false }])
    await settings.getByRole('button', { name: 'Done', exact: true }).click()
    // 칸을 내리기 전에 버릴지 묻는다
    await page.getByTestId('ask-box').getByRole('button', { name: 'Discard', exact: true }).click()
    await expect.poll(() => labels(page)).toEqual([])
    expect(await blocksUnload(page)).toBe(false)
  })

  test('Settings: an unsaved Usage accounts row is listed and Save writes the list', async ({ page }) => {
    await fakeShell(page)
    const vendors = [{ id: 'claude', name: 'Claude' }, { id: 'codex', name: 'Codex' }]
    const puts = []
    await page.route('**/api/settings/usage-accounts', async (route) => {
      if (route.request().method() === 'PUT') {
        puts.push(route.request().postDataJSON())
        return route.fulfill({ json: { ok: true, accounts: [{ id: 'acct-1', vendor: 'codex', label: 'Work', configured: true, email: null }], vendors } })
      }
      return route.fulfill({ json: { accounts: [], vendors } })
    })
    await page.goto('/')
    // D670 - Usage accounts 는 Agent Hub › Connect agents 다(계정 메뉴를 거치지 않는다 - D710)
    const advanced = await openConnectAdvanced(await openConnectAgents(page))
    const section = advanced.getByTestId('usage-accounts-settings')
    await expect(section.getByRole('button', { name: 'Add account' })).toBeVisible()
    await expect(section.getByTestId('usage-account-row')).toHaveCount(0)
    expect(await labels(page)).toEqual([])
    await section.getByRole('button', { name: 'Add account' }).click()
    await section.getByLabel('Account 1 vendor').selectOption('codex')
    await section.getByLabel('Account 1 label').fill('Work')
    expect((await ask(page, 'query')).items).toEqual([{ id: expect.any(String), label: 'Agent Hub · Usage accounts', canSave: true }])
    expect(await ask(page, 'save')).toEqual({ ok: true, failed: [] })
    expect(puts).toEqual([{ accounts: [{ id: null, vendor: 'codex', path: '', label: 'Work' }] }])
    await expect.poll(() => labels(page)).toEqual([])
  })
})
