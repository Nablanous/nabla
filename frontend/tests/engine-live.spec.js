// 실제 엔진 끝까지(D660 · D661 6) - 주인이 띄워 둔 개발 판(Nabla 웹 · API · 데이터 뿌리, 채팅 엔진 서버)에 대고 Chat 의 배선과 앱 중계를 잰다.
// 다른 엔진 스펙(engine-chat-views · chat-engine-*)은 엔진을 page.route 로 꾸미고 런타임을 가짜로 바꾼다. 이 스펙만 진짜 런타임(Nabla 의 문서 안의 네이티브 런타임,
// D685 M3)을 띄운다 - 계약의 양쪽이 실제로 맞물리는가를 본다. 런타임의 길은 메모리 기록이라 주소 칸에 없어 손잡이의 라우터로 읽는다(개발 서버에서만 된다).
//
// 판 둘 - 표지가 없으면 skip 한다.
//   · NABLA_E2E_LIVE=1        배선만(모델 호출 없음). Chat 칸 · 엔진 사이드바의 Inbox · Tasks · 모델 고르개의 Agents 탭 · 에이전트 이름 · Agent Hub 의 Works in.
//                             쓰는 것은 이 브라우저 컨텍스트의 엔진 초안(엔진 출처의 localStorage)뿐이고 서버의 기록은 바꾸지 않는다.
//   · NABLA_E2E_LIVE_TURNS=1  (LIVE 와 함께) 실제 모델 턴. Claude 기반 · Codex 기반 특화 에이전트 하나씩에 Filesystem 앱을 Agent Hub 화면으로 잇고
//                             (`E2E ` 로 시작하는 엔진 프로젝트 하나 · 그 에이전트의 앱 연결 하나), approval-required 의 새 스레드에서 그 앱의 도구로 폴더를 나열하게
//                             한다 - 같은 스레드에서 먼저 Decline, 다음 Approve 다(에이전트마다 두 턴). 오버레이 · 앱 중계 · 그 도구의 승인 카드 · 이 스레드의 그 호출을
//                             감사 원장과 백엔드 기록으로 맞춘다. 턴은 원장 파일(`turns.json`)로 세어
//                             NABLA_E2E_MAX_TURNS(기본 6) 를 넘기지 않는다 - 다시 돌려도 그 수를 넘지 않는다.
//
// 돌리는 법(주인의 개발 판 - 띄우거나 멈추지 않는다, 브라우저와 HTTP 로만 닿는다):
//   NABLA_E2E_LIVE=1 NABLA_BASE_URL=http://127.0.0.1:5273 NABLA_API_URL=http://127.0.0.1:8100 NABLA_ROOT=<개발 데이터 뿌리> \
//   NABLA_E2E_OUT=<스크린숏 · 측정 폴더> npx playwright test tests/engine-live.spec.js --workers=1
//   실턴은 NABLA_E2E_LIVE_TURNS=1 과 NABLA_E2E_WORK=<스크래치 프로젝트 폴더(작은 글 파일 하나)> 를 더 준다. 백엔드 기록은 NABLA_E2E_BACKEND_LOG(없으면 건너뛴다).
// 토큰은 tests/auth.js 가 NABLA_ROOT 의 config/api-token 에서 읽어 로그인에만 쓴다 - 찍지 않는다.
import { test, expect } from './nablaTest.js'
import { existsSync, mkdirSync, readFileSync, statSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { tmpdir } from 'node:os'
import { pickTab } from './frame.js'

const LIVE = process.env.NABLA_E2E_LIVE === '1'
const TURNS = LIVE && process.env.NABLA_E2E_LIVE_TURNS === '1'
const OUT = resolve(process.env.NABLA_E2E_OUT || join(tmpdir(), 'nabla-engine-live'))
const WORK = process.env.NABLA_E2E_WORK ? resolve(process.env.NABLA_E2E_WORK) : null
const ROOT = process.env.NABLA_ROOT ? resolve(process.env.NABLA_ROOT) : null
const BACKEND_LOG = process.env.NABLA_E2E_BACKEND_LOG ? resolve(process.env.NABLA_E2E_BACKEND_LOG) : null
const MAX_TURNS = Number(process.env.NABLA_E2E_MAX_TURNS || 6)
const LEDGER = join(OUT, 'turns.json')
const MEASURE = join(OUT, 'measurement.json')
// 실턴의 프롬프트 - 한 줄. 파일 이름을 말하지 않는다(답에 그 이름이 나오면 도구가 돌았다는 뜻이다)
const PROMPT = "Use the Filesystem app's list_directory tool on this project folder, then reply with only the file names it returned."
const PLAIN_PROMPT = 'Reply with one short sentence saying hello.'

// 런타임의 화면과 그 화면이 연 떠 있는 층(base-ui 의 포털) - Nabla 의 문서 안이다
const engine = (page) => page.locator('[data-nabla-runtime], [data-base-ui-portal]')
const sidebarRow = (page, name) => engine(page).getByRole('button', { name, exact: true })
const chatRuntime = (page) => page.locator('[data-nabla-runtime][data-kind="chat"]')
/** Chat 런타임의 지금 길 - 손잡이의 라우터를 읽는다(`/src/` 는 개발 서버에만 있다) */
const runtimePath = (page) => page.evaluate(async () => (await import('/src/features/chat/runtimeHost.js')).runtimeHandleNow()?.router.state.location.pathname ?? null)
/** 런타임의 `/nabla/*` 페이지에 놓인 Nabla 의 보기 */
const nablaView = (page, view) => page.locator(`[data-nabla-view="${view}"]`)
/** 셸이 런타임 사이드바에 주는 Inbox 의 수와 Tasks 의 점(자르기 전) */
const shellCounts = (page) => page.evaluate(async () => (await import('/src/features/engine-chat/chatViews.js')).viewCountsNow())
const picker = (page) => engine(page).locator('[data-chat-provider-model-picker="true"]').first()
const agentsTab = (page) => engine(page).locator('[data-model-picker-provider="nabla:agents"] button')
// 고르개의 찾기 칸 - Agents 탭에서는 에이전트를, 다른 탭에서는 모델을 찾는다고 적힌다
const pickerSearch = (page) => engine(page).getByPlaceholder(/^Search (agents|models)\.\.\.$/)
// 입력 카드의 권한 단추(고르개가 열리면 그 바닥에도 같은 이름의 단추가 하나 더 선다)
const permissions = (page) => engine(page).locator('[data-composer-shortcut="composer.mode"]')
const composer = (page) => engine(page).getByTestId('composer-editor')
// 엔진의 승인 카드 이름표 -> 계약의 requestKind(포크 TimelinePendingApprovalRow 의 표)
const APPROVAL_KINDS = {
  'Command approval': 'command', 'File change approval': 'file-change', 'File read approval': 'file-read',
  'App permission approval': 'permission', 'App access approval': 'mcp-elicitation',
}
const approvalCard = (page) => engine(page).locator('[data-v2-item-type="approval_request"]')

mkdirSync(OUT, { recursive: true })
const shot = (page, name) => page.screenshot({ animations: 'disabled', path: join(OUT, `${name}.png`) })

function readJson(file, fallback) {
  try { return JSON.parse(readFileSync(file, 'utf8')) } catch { return fallback }
}
function record(key, value) {
  const all = readJson(MEASURE, {})
  all[key] = { ...(all[key] || {}), ...value }
  writeFileSync(MEASURE, JSON.stringify(all, null, 2))
}
/** 턴 원장 - 보내기 전에 하나를 잡는다. 상한이면 던진다(보내지 않는다) */
function takeTurn(label) {
  const ledger = readJson(LEDGER, { sent: [] })
  if (ledger.sent.length >= MAX_TURNS) throw new Error(`Turn budget used up (${ledger.sent.length} of ${MAX_TURNS}) - not sending "${label}"`)
  ledger.sent.push({ label, at: new Date().toISOString() })
  writeFileSync(LEDGER, JSON.stringify(ledger, null, 2))
  return ledger.sent.length
}
const turnsLeft = () => MAX_TURNS - readJson(LEDGER, { sent: [] }).sent.length

/** 감사 원장(오늘 UTC 날짜의 jsonl)과 백엔드 기록의 끝 - 읽기만 한다 */
const auditFile = () => (ROOT ? join(ROOT, 'audit', `${new Date().toISOString().slice(0, 10)}.jsonl`) : null)
const sizeOf = (file) => { try { return statSync(file).size } catch { return 0 } }
function tailFrom(file, offset) {
  if (!file || !existsSync(file)) return ''
  return readFileSync(file).subarray(offset).toString('utf8')
}
function auditSince(offset) {
  return tailFrom(auditFile(), offset).split('\n').filter(Boolean).map((line) => {
    try {
      const row = JSON.parse(line)
      let detail = {}
      try { detail = JSON.parse(row.detail || '{}') } catch { /* 글 그대로 */ }
      return { ts: row.ts, kind: row.kind, summary: row.summary, ...detail }
    } catch { return null }
  }).filter((row) => row && row.kind === 'engine.call' && row.route !== 'agents')
}

async function openChat(page) {
  await page.goto('/')
  await expect(sidebarRow(page, 'Inbox')).toBeVisible({ timeout: 45_000 })
}

const inboxLabel = (count) => (count <= 0 ? '' : count > 99 ? '99+' : String(count))

test.describe('live engine - Chat wiring (no model turns)', () => {
  test.skip(!LIVE, 'opt-in: set NABLA_E2E_LIVE=1 and point NABLA_BASE_URL / NABLA_API_URL / NABLA_ROOT at a running stack with a real chat engine')
  test.describe.configure({ mode: 'serial' })
  test.use({ viewport: { width: 1440, height: 900 }, colorScheme: 'light' })
  test.setTimeout(120_000)

  test('(a) Chat has no tab strip and no bridge frame, the runtime fills the pane, and the rail has its main items', async ({ page }) => {
    await openChat(page)
    const region = page.getByRole('region', { name: 'Chat' })
    await expect(region).toBeVisible()
    await expect(page.getByRole('tab', { name: 'Nabla' })).toHaveCount(0)
    await expect(page.getByTestId('browser-strip')).toHaveCount(0)
    await expect(region.getByRole('tablist')).toHaveCount(0)
    const pane = await region.boundingBox()
    // 틀이 없다 - 남는 것은 내용 상자(sandbox)뿐이다
    await expect(page.locator('iframe:not([sandbox])')).toHaveCount(0)
    const frame = await chatRuntime(page).boundingBox()
    const view = page.viewportSize()
    // 런타임이 칸을 다 채운다(띠 없음) - 칸은 레일 오른쪽부터 창 끝까지다
    expect(Math.abs(frame.x - pane.x)).toBeLessThanOrEqual(1)
    expect(Math.abs(frame.y - pane.y)).toBeLessThanOrEqual(1)
    expect(Math.abs(frame.width - pane.width)).toBeLessThanOrEqual(1)
    expect(Math.abs(frame.height - pane.height)).toBeLessThanOrEqual(1)
    expect(frame.y).toBeLessThanOrEqual(1)
    expect(Math.abs(frame.x + frame.width - view.width)).toBeLessThanOrEqual(1)
    expect(Math.abs(frame.height - view.height)).toBeLessThanOrEqual(1)
    const rail = await page.locator('aside [data-rail-tab]').evaluateAll((items) => items.map((item) => item.dataset.testid))
    expect(rail).toEqual(['rail-chat', 'rail-agents', 'rail-automations', 'rail-project'])
    await shot(page, 'a-chat-pane')
  })

  test('(b) Inbox and Tasks are runtime sidebar rows that open Nabla views inside the runtime and keep them', async ({ page }) => {
    await openChat(page)
    // 줄의 자리 - Search 줄 아래, 스레드 목록 위
    const search = await engine(page).getByRole('combobox', { name: 'Search threads' }).boundingBox()
    const inbox = sidebarRow(page, 'Inbox')
    const tasks = sidebarRow(page, 'Tasks')
    const firstThread = engine(page).locator('[data-testid^="sidebar-row-"]').first()
    await expect(firstThread).toBeVisible()
    const [inboxBox, tasksBox, threadBox] = [await inbox.boundingBox(), await tasks.boundingBox(), await firstThread.boundingBox()]
    expect(search.y).toBeLessThan(inboxBox.y)
    expect(inboxBox.y).toBeLessThan(tasksBox.y)
    expect(tasksBox.y).toBeLessThan(threadBox.y)
    // 수 - 셸이 호스트로 주는 수와 같다(0 이면 숨는다, 100 부터 99+)
    const rowMatches = async () => {
      const label = inboxLabel((await shellCounts(page)).inbox)
      return new RegExp(`^Inbox${label ? `\\s*${label.replace('+', '\\+')}` : ''}$`).test((await inbox.textContent()).trim())
    }
    await expect.poll(rowMatches).toBe(true)
    const counts = await shellCounts(page)
    record('inboxBadge', { shellCount: counts.inbox, rowText: (await inbox.textContent()).trim(), tasksLive: counts.live })

    for (const view of ['inbox', 'tasks']) {
      const title = view === 'inbox' ? 'Inbox' : 'Tasks'
      await sidebarRow(page, title).click()
      await expect.poll(() => runtimePath(page)).toBe(`/nabla/${view}`)
      await expect(sidebarRow(page, title)).toHaveAttribute('aria-current', 'page')
      await expect(engine(page).getByRole('heading', { name: title, level: 1 })).toBeVisible()
      const shown = nablaView(page, view)
      await expect(shown.getByTestId(`${view}-tab`)).toBeVisible({ timeout: 20_000 })
      await expect(shown.getByTestId(`${view}-tab`)).toHaveAttribute('data-active', 'true')
      // 레일 · 둘째 머리 없음 - 런타임 페이지의 머리 줄이 그 자리다
      await expect(shown.locator('[data-testid^="rail-"]')).toHaveCount(0)
      await expect(shown.getByTestId(`${view}-tab`).locator(':scope > header')).toHaveCount(0)
      await expect(shown.locator('.pane-header')).toHaveCount(0)
      // 사이드바는 그대로 - 스레드 줄이 보인다
      await expect(firstThread).toBeVisible()
      await shot(page, `b-${view}`)
    }

    // 스레드에 갔다 오면 보기가 그대로다(다시 그리지 않는다) - 보기에 표지를 두고 본다
    await sidebarRow(page, 'Inbox').click()
    await expect.poll(() => runtimePath(page)).toBe('/nabla/inbox')
    await nablaView(page, 'inbox').evaluate((el) => { el.dataset.e2eKeep = 'kept' })
    await firstThread.click()
    await expect.poll(() => runtimePath(page)).not.toMatch(/^\/nabla\//)
    await expect(sidebarRow(page, 'Inbox')).not.toHaveAttribute('aria-current', 'page')
    await sidebarRow(page, 'Inbox').click()
    await expect.poll(() => runtimePath(page)).toBe('/nabla/inbox')
    await expect(nablaView(page, 'inbox')).toHaveAttribute('data-e2e-keep', 'kept')

    // 셸의 옛 입구(팔레트의 Inbox)는 Chat 의 그 보기를 연다 - 레일의 다른 탭에서 시작한다
    await firstThread.click()
    await expect.poll(() => runtimePath(page)).not.toMatch(/^\/nabla\//)
    await page.getByTestId('rail-agents').click()
    await expect(page.getByRole('region', { name: 'Chat' })).toBeHidden()
    await pickTab(page, 'Inbox')
    await expect(page.getByRole('region', { name: 'Chat' })).toBeVisible()
    await expect(page.getByTestId('inbox-tab')).toHaveCount(1)   // 옛 전체 화면이 아니다 - Chat 안의 그 보기 하나다
    await expect(nablaView(page, 'inbox').getByTestId('inbox-tab')).toBeVisible()
    await expect.poll(() => runtimePath(page)).toBe('/nabla/inbox')
    await expect(sidebarRow(page, 'Inbox')).toHaveAttribute('aria-current', 'page')
    await shot(page, 'b-palette-inbox')
    // Needs you 는 기다리는 것이 있을 때만 레일에 선다 - 있으면 그 입구도 잰다
    const needsYou = page.locator('aside').getByRole('button', { name: /Needs you/ })
    record('needsYou', { shown: await needsYou.count() })
  })

  test('(c) the model picker lists specialized agents on its Agents tab and an agent pick is no lock', async ({ page }) => {
    const listing = await (await page.request.get('/api/engine/agents')).json()
    const agents = listing.agents
    await openChat(page)
    // 새 초안 - 사이드바 머리의 New thread 가 프로젝트를 묻고, 첫 프로젝트를 고른다
    await sidebarRow(page, 'New thread').click()
    await engine(page).getByRole('option').first().click()
    await expect(composer(page)).toBeFocused()
    await expect(engine(page).getByRole('button', { name: /^Agent\b/ })).toHaveCount(0)   // 옛 Agent 칩이 없다
    const before = (await picker(page).getAttribute('aria-label')) || (await picker(page).textContent())
    const modeBefore = await permissions(page).getAttribute('aria-label')
    await picker(page).click()
    await expect(agentsTab(page)).toBeVisible()
    const providers = await engine(page).locator('[data-model-picker-provider]').evaluateAll((items) => items.map((item) => item.dataset.modelPickerProvider))
    expect(providers[0]).toBe('favorites')
    expect(providers[1]).toBe('nabla:agents')
    await expect(agentsTab(page)).toHaveAccessibleName('Agents')
    await agentsTab(page).click()
    await expect(agentsTab(page)).toHaveAttribute('aria-pressed', 'true')
    const options = engine(page).getByRole('option')
    for (const agent of agents) {
      const row = options.filter({ hasText: agent.name })
      await expect(row.first()).toBeVisible()
      await expect(row.first().locator('svg').first()).toBeVisible()                      // 기반 모델의 로고
      if (agent.refusal || !agent.enabled) await expect(row.first()).toHaveAttribute('aria-disabled', 'true')
    }
    // 에이전트와 팀은 따로 선다(D840) - 제목에 수가 있고, 팀 줄의 얼굴은 셸이 주는 팀 아이콘(Agent Hub 의 것)이다
    const teams = agents.filter((agent) => agent.teamId)
    if (teams.length > 0 && teams.length < agents.length) {
      await expect(engine(page).locator('[data-nabla-agent-section]')).toHaveText([`Agents${agents.length - teams.length}`, `Teams${teams.length}`])
      for (const team of teams) await expect(options.filter({ hasText: team.name }).first().locator('.team-icon')).toBeVisible()
    }
    await shot(page, 'c-agents-tab')
    // 찾기 - 이 탭에서는 에이전트를 이름 · 설명으로 거른다
    const target = agents.find((a) => !a.builtIn && a.enabled && !a.refusal && a.baseDriver === 'claudeAgent') || agents.find((a) => a.enabled && !a.refusal)
    const search = pickerSearch(page)
    await search.fill(target.name)
    await expect(options.filter({ hasText: target.name }).first()).toBeVisible()
    const others = agents.filter((a) => !a.name.toLowerCase().includes(target.name.toLowerCase()) && !(a.description || '').toLowerCase().includes(target.name.toLowerCase()))
    for (const other of others) await expect(options.filter({ hasText: other.name })).toHaveCount(0)
    await shot(page, 'c-agents-search')
    await options.filter({ hasText: target.name }).first().click()
    // 고른 뒤 - 단추가 에이전트 이름이다
    await expect(picker(page)).toContainText(target.name)
    const modeAgent = await permissions(page).getAttribute('aria-label')
    // 고르개는 고른 뒤에도 열려 있다 - 옆 칸에서 그 에이전트의 강도를 고른다
    await expect(search).toBeVisible()
    record('pickerEffortLock', {
      levels: await engine(page).getByRole('menuitemradio').or(engine(page).getByRole('radio')).evaluateAll((items) =>
        items.map((item) => `${item.textContent.trim()}|disabled=${item.getAttribute('aria-disabled') ?? item.hasAttribute('disabled')}`)),
    })
    await shot(page, 'c-agent-picked')
    // 고른 뒤 다시 열면 찾기 글이 남는가(기록만 한다)
    record('pickerSearchAfterPick', { kept: await search.inputValue() })
    // 모델은 잠기지 않는다 - 기반 모델 하나를 고르면 에이전트를 떠나고 그 전의 모드로 돌아간다
    await search.fill('')
    await expect(engine(page).locator('[data-model-picker-provider="claudeAgent"] button').first()).toBeVisible()
    await engine(page).locator('[data-model-picker-provider="claudeAgent"] button').first().click()
    const basic = engine(page).locator('[role="option"]:not([aria-disabled="true"])')
    record('pickerBasicPick', { label: (await basic.first().textContent()).trim() })
    await basic.first().click()
    await expect(picker(page)).not.toContainText(target.name)
    await expect(permissions(page)).toHaveAttribute('aria-label', modeBefore)
    record('picker', { triggerBefore: before, modeBefore, modeOnAgent: modeAgent, modeAfterBasic: await permissions(page).getAttribute('aria-label') })
    // composer.agent(mod+shift+u)는 고르개를 Agents 탭으로 연다
    await page.keyboard.press('Escape')
    await expect(search).toHaveCount(0)
    await composer(page).click()
    await page.keyboard.press('ControlOrMeta+Shift+U')
    await expect(agentsTab(page)).toHaveAttribute('aria-pressed', 'true')
    await shot(page, 'c-shortcut')
    await page.keyboard.press('Escape')
  })

  test('(d) agent threads show the base logo and the agent name, and a cross-driver agent pick names the agent in the pending handoff', async ({ page }) => {
    const { agents } = await (await page.request.get('/api/engine/agents')).json()
    await openChat(page)
    // 특화 에이전트의 스레드 줄 - 접힌 Settled 도 펼친다
    const settled = engine(page).locator('[data-sidebar-row="shelf:settled"]')
    if ((await settled.count()) && (await settled.getAttribute('aria-expanded')) === 'false') await settled.click()
    const names = agents.map((a) => a.name)
    const rows = engine(page).locator('[data-testid^="sidebar-row-"]')
    let found = null
    for (const row of await rows.all()) {
      const label = (await row.getAttribute('aria-label')) || ''
      const name = names.find((n) => label.includes(`, ${n}`))
      if (name) { found = { row, name, label }; break }
    }
    expect(found, 'a sidebar row of a thread that runs on a specialized agent').not.toBeNull()
    const mark = found.row.getByText(found.name, { exact: true })
    await expect(mark).toBeVisible()
    expect(await mark.evaluate((el) => !!el.parentElement.querySelector('svg'))).toBe(true)
    await found.row.hover()
    const card = engine(page).locator('[data-slot="tooltip-popup"]').filter({ hasText: found.name })
    await expect(card.first()).toBeVisible()
    record('sidebarName', { rowLabel: found.label, hoverCard: (await card.first().textContent()).trim() })
    await shot(page, 'd-sidebar-agent-row')

    // 시작한 기반 인스턴스 스레드(보내지 않는다) - 다른 드라이버의 에이전트를 고르면 pending handoff 가 에이전트 이름을 단다
    let basicRow = null
    for (const row of await rows.all()) {
      const label = (await row.getAttribute('aria-label')) || ''
      if (!names.some((n) => label.includes(`, ${n}`))) { basicRow = row; break }
    }
    expect(basicRow, 'a started thread on a basic instance').not.toBeNull()
    await basicRow.click()
    await expect(composer(page)).toBeVisible()
    const original = await picker(page).getAttribute('aria-label')
    const icon = await picker(page).locator('[data-chat-provider-model-picker-icon]').first().innerHTML()
    const onCodex = /openai|codex/i.test(original) || /gpt/i.test(original)
    const other = agents.find((a) => a.enabled && !a.refusal && a.baseDriver === (onCodex ? 'claudeAgent' : 'codex') && !a.builtIn)
    expect(other, 'an agent of the other driver').toBeTruthy()
    // 시작한 스레드의 컴포저는 기본 모드면 권한 단추를 줄에 내지 않는다 - 있으면 그 이름을 적는다
    const modeOf = async () => ((await permissions(page).count()) ? await permissions(page).getAttribute('aria-label') : null)
    const originalMode = await modeOf()
    const search = pickerSearch(page)
    await picker(page).click()
    await agentsTab(page).click()
    const agentOption = engine(page).getByRole('option').filter({ hasText: other.name }).first()
    const agentModelLabel = (other.modelLabel || '').trim()
    await agentOption.click()
    await page.keyboard.press('Escape')
    await expect(search).toHaveCount(0)
    const pending = engine(page).getByText('Context handoff pending', { exact: true })
    await expect(pending).toBeVisible()
    const handoffRow = pending.locator('xpath=..')
    await expect(handoffRow).toContainText(other.name)
    const rowText = (await handoffRow.textContent()).trim()
    record('handoffPending', { original, originalMode, agent: other.name, agentModelLabel, rowText })
    // 보이는 이름은 에이전트다 - 그 에이전트의 모델 이름이 아니다
    if (agentModelLabel) expect(rowText.includes(agentModelLabel)).toBe(false)
    await pending.scrollIntoViewIfNeeded()
    await shot(page, 'd-handoff-pending')
    // 원래 모델로 되돌린다 - 그 스레드의 초안 선택이 처음과 같다
    await picker(page).click()
    await expect(search).toBeVisible()
    const modelLabel = original.replace(/^(Claude|Codex)\s+/, '').split(',')[0].trim()
    const driver = onCodex ? 'codex' : 'claudeAgent'
    await engine(page).locator(`[data-model-picker-provider="${driver}"] button`).first().click()
    await engine(page).getByRole('option').filter({ hasText: modelLabel }).first().click()
    await page.keyboard.press('Escape')
    await expect(search).toHaveCount(0)
    await expect(pending).toHaveCount(0)
    await expect(picker(page)).toHaveAttribute('aria-label', original)
    await expect.poll(modeOf).toBe(originalMode)
    expect(await picker(page).locator('[data-chat-provider-model-picker-icon]').first().innerHTML()).toBe(icon)
  })

  test('(e) Agent Hub > an agent > Apps shows the Works-in line the API reports', async ({ page }) => {
    const { agents } = await (await page.request.get('/api/engine/agents')).json()
    const agent = agents.find((a) => !a.builtIn && a.enabled && !a.refusal)
    const api = await (await page.request.get(`/api/apps/agents/${agent.agentId}`)).json()
    await page.goto('/')
    await page.getByTestId('rail-agents').click()
    await page.locator(`.agent-card[data-agent-id="${agent.agentId}"] button`).first().click()
    await page.getByTestId('agent-detail-views').getByRole('radio', { name: 'Apps', exact: true }).click()
    await expect(page.getByTestId('agent-apps')).toBeVisible()
    await expect(page.getByTestId('agent-apps').locator('[data-app-row]').first()).toBeVisible({ timeout: 30_000 })
    await shot(page, 'e-agent-apps')
    const chat = api.surfaces.chat
    // 에이전트 단의 `Works in` 한 줄만 잰다 - 목록 전체의 글자로 재면 다음 줄의 이름(`Runs`)이 붙어 `ChatRuns` 가 된다
    const expected = chat.reachable ? (chat.measured ? 'Works in: Runs · Chat' : 'Works in: Runs · Chat (not yet measured)') : 'Works in: Runs'
    record('worksIn', { agent: agent.agentId, surfaces: api.surfaces, chat_delivery: api.chat_delivery })
    await expect(page.getByTestId('agent-apps').getByTestId('agent-apps-delivery').getByTestId('agent-apps-works-in')).toHaveText(expected)
  })
})

test.describe('live engine - Apps in Chat with real model turns (D661 6)', () => {
  test.skip(!TURNS, 'opt-in: set NABLA_E2E_LIVE=1 and NABLA_E2E_LIVE_TURNS=1 (real model turns, counted against NABLA_E2E_MAX_TURNS)')
  test.describe.configure({ mode: 'serial' })
  test.use({ viewport: { width: 1440, height: 900 }, colorScheme: 'light' })
  test.setTimeout(420_000)

  let chosen = {}

  /** 채팅에 켜진 Claude 기반 · Codex 기반 특화 에이전트 하나씩(브라우저 세션의 GET /api/engine/agents) - 앞 시험을 건너뛴 실행에서도 다시 고른다 */
  async function pickAgents(page) {
    if (chosen.claudeAgent || chosen.codex) return chosen
    const { agents } = await (await page.request.get('/api/engine/agents')).json()
    const ready = (a) => !a.builtIn && a.enabled && !a.refusal && a.eligibility?.inChat
    chosen = {
      claudeAgent: agents.find((a) => ready(a) && a.baseDriver === 'claudeAgent' && a.agentId === (process.env.NABLA_E2E_CLAUDE_AGENT || a.agentId)) || null,
      codex: agents.find((a) => ready(a) && a.baseDriver === 'codex' && a.agentId === (process.env.NABLA_E2E_CODEX_AGENT || a.agentId)) || null,
    }
    return chosen
  }

  test('find one Claude-based and one Codex-based specialized agent on for chat', async ({ page }) => {
    expect(WORK, 'NABLA_E2E_WORK names the scratch project folder').toBeTruthy()
    expect(existsSync(WORK), 'the scratch project folder exists').toBe(true)
    await pickAgents(page)
    record('agents', { claudeAgent: chosen.claudeAgent?.agentId ?? null, codex: chosen.codex?.agentId ?? null })
    expect(chosen.claudeAgent, 'a Claude-based specialized agent on for chat').toBeTruthy()
  })

  async function openAgentApps(page, agentId) {
    await page.goto('/')
    await page.getByTestId('rail-agents').click()
    await page.locator(`.agent-card[data-agent-id="${agentId}"] button`).first().click()
    await page.getByTestId('agent-detail-views').getByRole('radio', { name: 'Apps', exact: true }).click()
    const opened = Date.now()
    await expect(page.getByTestId('agent-apps').locator('[data-app-row]').first()).toBeVisible({ timeout: 150_000 })
    record('appsViewLoad', { [agentId]: Date.now() - opened })
  }

  // Chat 의 앱 중계(D661)가 싣는 것은 Nabla 다리의 연결(`POST /api/apps/connections`)이다. 줄이 `Connect`(다리)면 그 단추로 잇는다.
  // 줄이 에이전트 자기 설정의 `Add`(native_apps - 그 에이전트 CLI 의 설정 파일에 적는다, 상속 하네스면 주인의 실제 설정이다)뿐이면 그것은 누르지 않고,
  // `Connect` 단추가 보냈을 같은 요청을 이 페이지(같은 출처 · 브라우저 세션)에서 보낸다 - 화면이 다리 연결을 내지 않는 것은 측정에 적는다.
  test('connect the Filesystem app to each agent (the Nabla bridge connection the Chat relay carries)', async ({ page }) => {
    await pickAgents(page)
    for (const agent of Object.values(chosen).filter(Boolean)) {
      await openAgentApps(page, agent.agentId)
      const installed = page.getByTestId(`installed-row-${agent.agentId}-filesystem`)
      const step = { agent: agent.agentId }
      if (!(await installed.count())) {
        const row = page.locator('[data-app-row="filesystem"]').first()
        step.rowKind = await row.getAttribute('data-kind')
        step.rowControls = await row.locator('button').evaluateAll((items) => items.map((item) => item.getAttribute('aria-label') || item.textContent.trim()))
        await shot(page, `p2-apps-before-${agent.baseDriver}`)
        if (step.rowKind === 'available') {
          await page.getByTestId('agent-app-connect-filesystem').click()
          const dialog = page.getByRole('dialog')
          await shot(page, `p2-connect-dialog-${agent.baseDriver}`)
          await dialog.getByTestId('connect-app-confirm').click()
          step.via = 'ui-connect'
        } else {
          step.via = 'bridge-request-from-page'
          step.response = await page.evaluate(async (agentId) => {
            const res = await fetch('/api/apps/connections', { method: 'POST', headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ app: 'filesystem', agents: [agentId] }) })
            return { status: res.status, body: (await res.text()).slice(0, 600) }
          }, agent.agentId)
          expect(step.response.status, step.response.body).toBeLessThan(300)
          await openAgentApps(page, agent.agentId)
        }
        await expect(installed).toBeVisible({ timeout: 30_000 })
      }
      step.state = (await installed.getByTestId('installed-state').textContent()).trim()
      await installed.scrollIntoViewIfNeeded()
      await shot(page, `p2-connected-${agent.baseDriver}`)
      const api = await (await page.request.get(`/api/apps/agents/${agent.agentId}`)).json()
      const conn = (api.connections || []).find((c) => c.app === 'filesystem')
      step.connection = conn ? { state: conn.state, enabled: conn.enabled, surfaces: conn.surfaces ?? null } : null
      step.agentSurfaces = api.surfaces
      step.chatDelivery = api.chat_delivery
      record(`connect.${agent.baseDriver}`, step)
      expect(step.state).toBe('Connected')
    }
  })

  /** 엔진에 스크래치 프로젝트를 더한다(이미 있으면 그대로) - 이름은 폴더 이름(`E2E …`)이다 */
  async function ensureProject(page) {
    const name = WORK.split(/[\\/]/).pop()
    const project = engine(page).getByRole('button', { name: `New thread in ${name}`, exact: true })
    if (await project.count()) return name
    await engine(page).getByRole('button', { name: 'Add project', exact: true }).click()
    await engine(page).getByText('Local folder', { exact: true }).click()
    const input = engine(page).getByPlaceholder('Search')
    await input.fill(WORK.replace(/\\/g, '/'))
    await page.keyboard.press('Enter')
    await expect(project).toHaveCount(1, { timeout: 20_000 })
    return name
  }

  async function newAgentThread(page, agent) {
    await openChat(page)
    const name = await ensureProject(page)
    await engine(page).getByRole('button', { name: `New thread in ${name}`, exact: true }).click()
    await expect(composer(page)).toBeVisible()
    await picker(page).click()
    await agentsTab(page).click()
    await engine(page).getByRole('option').filter({ hasText: agent.name }).first().click()
    await expect(picker(page)).toContainText(agent.name)
    // approval-required(Supervised)
    await permissions(page).click()
    await engine(page).getByRole('menuitemradio', { name: /Supervised/ }).or(engine(page).getByRole('radio', { name: /Supervised/ })).first().click()
    await page.keyboard.press('Escape')
    await expect(permissions(page)).toHaveAttribute('aria-label', /Supervised/)
  }

  async function send(page, text, label) {
    const n = takeTurn(label)
    await composer(page).click()
    await page.keyboard.insertText(text)
    await page.keyboard.press('Enter')
    return n
  }

  // R3-6 - 승인 차례의 측정은 그 도구 · 그 스레드에 묶는다. 카드는 Filesystem 의 `list_directory` 를 말하는 카드만 세고(다른 카드는 적고 승인만 한다), 앱 호출은
  // 이 스레드(런타임 길의 스레드 id)의 `apps.call.filesystem__list_directory` 줄만 센다. 감사 줄은 호출이 끝난 뒤에 적히므로(`chat_engine_api._serve`) 카드가 서는
  // 순간의 0 은 "아직 보내지 않았다" 의 증명이 아니다 - 그래서 카드마다 HOLD_MS 를 기다린 뒤 센다(그 사이에 보낸 호출이면 끝나 줄이 섰을 것이다 - 목록 하나는 1초 안이다).
  // 첫 차례는 Decline 이다: 카드가 기다리는 동안도, Decline 뒤 차례가 끝날 때까지도 0 이어야 한다. 둘째 차례(같은 스레드)는 Approve 이고, 카드마다 그때까지 승인한
  // 수와 같아야 하며 끝나면 승인한 수와 같다(하나 이상 · 모두 200). 이 판은 진짜 엔진 · 모델 턴이 있어야 돈다(NABLA_E2E_LIVE_TURNS) - 한계는 D661 「실측」이 적는다.
  const TOOL = /list_directory/
  const TOOL_ROUTE = 'apps.call.filesystem__list_directory'
  const HOLD_MS = 5000

  /** 보낸 뒤 런타임이 옮겨 간 스레드의 id - 길 `/<environment>/<thread>` 의 끝 칸(초안 `/draft/…` 을 떠날 때까지 기다린다) */
  async function threadIdOf(page) {
    // 초안의 길 `/draft/<id>` 도 두 칸이다 - 그 꼴은 기다리는 동안 맞은 것으로 치지 않는다(뒤의 확인이 곧바로 실패하게 두지 않는다)
    await expect.poll(() => runtimePath(page), { timeout: 60_000 }).toMatch(/^\/(?!draft\/)[^/]+\/[^/]+$/)
    const parts = (await runtimePath(page)).split('/').filter(Boolean)
    expect(parts[0]).not.toBe('draft')
    return decodeURIComponent(parts[1])
  }

  /**
   * 차례 하나가 끝날 때까지 카드에 답한다. 그 도구의 카드는 HOLD_MS 를 기다려 이 스레드의 그 호출 수를 적고 `decision` 을 누른다. 다른 카드는 적고 승인한다(그 도구가
   * 아니다). 넷을 넘는 그 도구의 카드 · 제한 시간은 멈춘다. 돌려주는 것: 그 도구의 카드마다 `{label, kind, detail, callsWhilePending, afterMs}` 와 다른 카드
   */
  async function answerTurn(page, { decision, calls, started }) {
    const card = approvalCard(page)
    const tool = []
    const other = []
    const deadline = Date.now() + 300_000
    // 보낸 직후 아직 Stop 도 카드도 없을 때를 끝난 차례로 읽지 않는다.
    // (앞 차례의 답한 카드는 기록에 남으므로 Approve 단추가 있는 카드만 센다)
    const stop = engine(page).getByRole('button', { name: /^Stop/ })
    const waiting = card.filter({ has: engine(page).getByRole('button', { name: 'Approve', exact: true }) })
    await expect.poll(async () => (await stop.count()) + (await waiting.count()), { timeout: 60_000 }).toBeGreaterThan(0)
    while (Date.now() < deadline) {
      const live = waiting.first()
      if ((await live.count()) && (await live.isVisible().catch(() => false))) {
        const approveButton = await live.getByRole('button', { name: 'Approve', exact: true }).elementHandle()
        const label = await live.getAttribute('aria-label')
        const detail = (await live.textContent()).trim().slice(0, 400)
        if (TOOL.test(detail)) {
          if (tool.length >= 4) break
          await page.waitForTimeout(HOLD_MS) // 카드가 열린 동안 늦게 기록되는 호출도 0 이어야 한다.
          tool.push({ label, kind: APPROVAL_KINDS[label] ?? null, detail, afterMs: Date.now() - started, callsWhilePending: calls().length })
          if (tool.length === 1) await shot(page, `p2-${decision.toLowerCase()}-approval`)
          await live.getByRole('button', { name: decision, exact: true }).click()
        } else {
          other.push({ label, kind: APPROVAL_KINDS[label] ?? null, detail })
          await live.getByRole('button', { name: 'Approve', exact: true }).click()
        }
        await approveButton.waitForElementState('hidden', { timeout: Math.max(1, deadline - Date.now()) })
        await approveButton.dispose()
        continue
      }
      // 승인 카드가 도착하거나, Stop 과 승인 카드가 모두 없는 상태가 2초 이어질 때까지 관찰한다.
      let idleSince = null
      await expect.poll(async () => {
        if (await live.isVisible()) { idleSince = null; return true }
        if (await stop.isVisible()) { idleSince = null; return false }
        idleSince ??= Date.now()
        return Date.now() - idleSince >= 2000
      }, { intervals: [100], timeout: Math.max(1, deadline - Date.now()) }).toBe(true)
      if (idleSince !== null) break
    }
    return { tool, other }
  }

  for (const driver of ['claudeAgent', 'codex']) {
    test(`an app tool call on the ${driver} agent runs only after Approve: nothing while it waits or after Decline, once per Approve`, async ({ page }) => {
      const agent = (await pickAgents(page))[driver]
      test.skip(!agent, `no ${driver}-based specialized agent is on for chat`)
      test.skip(turnsLeft() < 2, 'turn budget: this test sends two turns')
      await newAgentThread(page, agent)
      const auditAt = sizeOf(auditFile())
      const logAt = sizeOf(BACKEND_LOG)
      const started = Date.now()
      const outcome = { agent: agent.agentId, prompt: PROMPT, turns: [] }
      outcome.turns.push(await send(page, PROMPT, `${driver}: list folder, decline`))
      const thread = await threadIdOf(page)
      outcome.thread = thread
      const calls = () => auditSince(auditAt).filter((row) => row.route === TOOL_ROUTE && row.threadId === thread)
      outcome.declined = await answerTurn(page, { decision: 'Decline', calls, started })
      await page.waitForTimeout(HOLD_MS) // 거절 뒤에 뒤늦게 기록되는 호출까지 확인한다.
      outcome.callsAfterDecline = calls().length
      await shot(page, `p2-${driver}-declined`)
      outcome.turns.push(await send(page, PROMPT, `${driver}: list folder, approve`))
      outcome.approved = await answerTurn(page, { decision: 'Approve', calls, started })
      const answer = engine(page).getByText('e2e-note.txt').last()
      await expect(answer).toBeVisible({ timeout: 120_000 }).catch(() => {})
      outcome.toolResult = await answer.isVisible().catch(() => false)
      await shot(page, `p2-${driver}-result`)
      outcome.audit = auditSince(auditAt)
      outcome.toolCalls = calls().map((row) => ({ status: row.status, ok: row.ok }))
      outcome.backendLog = tailFrom(BACKEND_LOG, logAt).split('\n').filter((line) => /engine\/(overlay|admit|apps)/.test(line))
      outcome.threadPath = await runtimePath(page)
      outcome.timeline = (await engine(page).locator('main').first().innerText()).slice(-3000)
      record(`turn.${driver}`, outcome)
      // Decline - 그 도구의 카드가 섰고, 기다리는 동안도 Decline 뒤에도 이 스레드의 그 호출은 없다
      expect(outcome.declined.tool.length, 'a list_directory approval card on the first turn').toBeGreaterThan(0)
      expect(outcome.declined.tool.map((c) => c.callsWhilePending)).toEqual(outcome.declined.tool.map(() => 0))
      expect(outcome.callsAfterDecline).toBe(0)
      // Approve - 카드마다 그때까지 승인한 수만큼이고, 끝나면 승인한 수와 같다(모두 200)
      const approvedCards = outcome.approved.tool.length
      expect(approvedCards, 'a list_directory approval card on the second turn').toBeGreaterThan(0)
      expect(outcome.approved.tool.map((c) => c.callsWhilePending)).toEqual(outcome.approved.tool.map((_, i) => i))
      expect(outcome.toolCalls).toEqual(Array.from({ length: approvedCards }, () => ({ status: 200, ok: true })))
      expect(outcome.toolResult, 'the folder listing came back').toBe(true)
      expect(outcome.audit.some((row) => row.route === 'overlay' && row.ok !== false)).toBe(true)
      expect(outcome.audit.some((row) => row.route === 'apps.tools' && row.status === 200 && row.threadId === thread)).toBe(true)
    })
  }

  test('provider status shows the Claude and Codex CLI versions', async ({ page }) => {
    await openChat(page)
    // 런타임의 Settings 는 Nabla 의 Settings 칸을 연다 - 그 Chat 절이 런타임의 페이지를 Nabla 의 문서 안에 그린다
    await engine(page).getByRole('button', { name: 'Settings', exact: true }).click()
    await page.getByText('Providers', { exact: true }).first().click()
    const list = page.getByText(/^v\d+\.\d+\.\d+$/)
    await expect(list.first()).toBeVisible({ timeout: 20_000 })
    const text = await page.locator('body').innerText()
    const version = (name) => (new RegExp(`${name}\\s+v(\\d+\\.\\d+\\.\\d+)`).exec(text) || [])[1] || null
    record('cli', { claude: version('Claude'), codex: version('Codex') })
    await shot(page, 'p2-providers')
    await page.keyboard.press('Escape')
  })

  test('a plain turn on the Claude-based agent names the thread, its sidebar row and its header after a real run', async ({ page }) => {
    const agent = (await pickAgents(page)).claudeAgent
    test.skip(!agent, 'no Claude-based agent')
    test.skip(turnsLeft() <= 0, 'turn budget used up')
    await newAgentThread(page, agent)
    await send(page, PLAIN_PROMPT, 'claudeAgent: plain')
    await expect.poll(() => runtimePath(page), { timeout: 60_000 }).not.toMatch(/\/draft\//)
    // 답이 끝나기를 기다린다 - Stop 단추가 사라진다
    await expect(engine(page).getByRole('button', { name: /^Stop/ })).toHaveCount(0, { timeout: 180_000 })
    const header = (await engine(page).locator('header').first().innerText()).trim()
    const row = engine(page).locator('[data-testid^="sidebar-row-"][aria-current="page"], [data-testid^="sidebar-row-"][data-active="true"]').first()
    await expect.poll(() => row.getAttribute('aria-label', { timeout: 1000 }).catch(() => null),
      { timeout: 15_000 }).toContain(agent.name)
    const rowLabel = await row.getAttribute('aria-label')
    // 답의 머리에 선 이름(보이는가 · 무엇인가) - 에이전트 이름이어야 하는 자리인지 본다
    const authors = await engine(page).locator('main').getByText('Nabla', { exact: true }).evaluateAll((items) => items.map((item) => ({
      tag: item.tagName, visible: !!(item.offsetWidth || item.offsetHeight), cls: String(item.className).slice(0, 120),
      label: item.closest('[aria-label]')?.getAttribute('aria-label')?.slice(0, 120) ?? null })))
    const badge = await engine(page).locator('header').first().getByText(agent.name, { exact: true }).evaluateAll((items) => items.map((item) => ({
      fontSize: getComputedStyle(item).fontSize, fontWeight: getComputedStyle(item).fontWeight, hasSvg: !!item.parentElement.querySelector('svg') })))
    record('plainTurn', { agent: agent.agentId, header, rowLabel, path: await runtimePath(page), authors, badge })
    await shot(page, 'p2-plain-turn')
    expect(rowLabel || '').toContain(agent.name)
  })

  // 이 실행이 더한 Filesystem 연결을 걷는다(다른 기록은 건드리지 않는다). NABLA_E2E_KEEP_APPS=1 이면 남긴다
  test('remove the Filesystem connections this run added', async ({ page }) => {
    test.skip(process.env.NABLA_E2E_KEEP_APPS === '1', 'NABLA_E2E_KEEP_APPS=1 keeps them')
    const all = readJson(MEASURE, {})
    for (const driver of ['claudeAgent', 'codex']) {
      const step = all[`connect.${driver}`]
      if (!step || !step.via) continue                     // 이 실행이 더하지 않았다
      await page.goto('/')
      const result = await page.evaluate(async (agentId) => {
        const doc = await (await fetch(`/api/apps/agents/${encodeURIComponent(agentId)}`)).json()
        const res = await fetch(`/api/apps/agents/${encodeURIComponent(agentId)}/connections/filesystem?base_revision=${doc.revision}`, { method: 'DELETE' })
        return { status: res.status, body: (await res.text()).slice(0, 300) }
      }, step.agent)
      record(`cleanup.${driver}`, { agent: step.agent, ...result })
      expect(result.status, result.body).toBeLessThan(300)
    }
  })
})
