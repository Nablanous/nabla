// Agent Hub 의 채팅 엔진 칸(D648 · D651 1단계 → D699) - 커스텀 에이전트 상세의 Engine 줄(Instructions 묶음 안 - Use in chat)과 사이드바 `+` 의 New agent 창.
// 로스터 · 상태 · 사용량은 agentsTab.js, 엔진 라우트(`/api/engine/*`)와 Chat 의 런타임은 engineFixture.js, 스킬 저장소는 이 파일이 가짜로 답한다 - 실제 CLI · 엔진 · 모델 호출 없음.
//
// 재는 것
//   · 엔진 목록에 실린 특화 에이전트에만 Engine 구역이 서고, 스위치가 서버의 값을 그리며 바꾸면 `PUT /api/engine/agents/{id}` 가 그 칸 하나를 싣는다.
//   · 엔진이 못 돌리는 에이전트(격리)는 서버의 까닭 한 줄과 막힌 스위치다. 저장이 거절되면 까닭이 보이고 스위치는 서버의 값으로 돌아간다.
//   · 기본 에이전트에는 구역이 없고, 엔진이 구성되지 않은 판에는 구역도 메뉴 항목도 없다(지금 화면 그대로).
//   · 상세 머리의 `Chat` 은 엔진이 그 에이전트를 지금 돌릴 때(`eligibility.inChat`)만 서고, 누르면 Chat 탭으로 가서 런타임이 선 뒤
//     그 에이전트를 런타임의 손잡이에 한 번 맡긴다(`openAgent`). 아니면 단추 대신 짧은 까닭이다(Use in chat 꺼짐 · 못 돌림 · 기본 에이전트 · 엔진 준비 전).
//   · New specialized agent - 기반 후보는 이 PC 의 Claude Code · Codex 기본 에이전트이고(이 파일의 로스터에는 Claude Code 하나다 - Codex 갈래는 node 시험
//     `tests/surface/test_engine_chat_logic.py` 가 잰다), 모델은 그 기반의 목록이다. Create 가 모든 칸을 싣고 만든 편을 `Added …` 로 알린다.
//     저장하지 않은 칸이 있으면 닫기 전에 묻는다. 채우는 사이 공급자가 로그아웃하거나 사라져도 적은 값 · 고른 값이 그대로 보이고 연결하는 단추가 선다.
//   · 다른 구독으로 옮기기(D848) - 상세의 Provider 메뉴가 그 계정 하나만 싣고, 읽기 전용을 지키지 못하는 곳은 묻고 나서 넓어지는 권한을 함께 싣는다.
//   · 이 PC 의 모델(D768) - Provider 의 `This computer` 가 그 모델과 거기에 적힌 글을 채우고, 그 에이전트의 상세가 모델과 도구를 바꾼다.
// 격리 인스턴스에서 돌린다:
//   python scripts/browser_tests.py agent-hub-engine.spec.js
import { test, expect } from './nablaTest.js'
import { agentPrompt, openAdvanced, openAgents, stubAgentsTab } from './agentsTab.js'
import { backToHub, openAgentPage } from './agentHub.js'
import { engineRow, engineStatus, engineViewsReady, runtimeCalls, stubEngineAgents, stubEngineChat } from './engineFixture.js'

// `agent_class` · `harness_name` 은 서버가 로스터의 줄마다 싣는 값이다 - 기본 에이전트는 홈에 카드가 없고(D769) 카드의 흐린 줄은 하네스와 모델이다
const BASE = { id: 'claude-code', name: 'Claude Code', harness_id: 'claude', harness_name: 'Claude Code', agent_class: 'base', runtime: 'cli',
  engine: { command: 'claude', model_id: 'claude-code' }, effective_harness_mode: 'inherit', provenance: { source: 'harness-catalog', made_as: 'base' } }
const REVIEWER = { id: 'code_reviewer', name: 'Code reviewer', harness_id: 'claude', agent_class: 'custom', runtime: 'cli', engine: { model_id: 'claude-code' },
  harness: { soul: 'code_reviewer.md' }, effective_harness_mode: 'inherit', source: 'user', provenance: { source: 'form', made_as: 'custom' } }
const ISOLATED = { id: 'release_bot', name: 'Release bot', harness_id: 'claude', agent_class: 'custom', runtime: 'cli', engine: { model_id: 'claude-code' },
  harness_mode: 'isolated', effective_harness_mode: 'isolated', source: 'user', provenance: { source: 'form', made_as: 'custom' } }
// API 에이전트 - 엔진에 드라이버가 없다(모델 고르개에 없다)
const API_AGENT = { id: 'gpt_api', name: 'GPT API', harness_id: 'openai_compatible', agent_class: 'custom', runtime: 'api', engine: { model_id: 'gpt-api' },
  effective_harness_mode: 'inherit', source: 'user', provenance: { source: 'form', made_as: 'custom' } }
// Studio 의 폼이 지은 에이전트(D769) - 제 명령줄로 돌아 Chat 에 없고, 지시와 막은 도구는 그 폼이 안다
const SHELVES = { id: 'shelves', name: 'Shelf checker', harness_id: 'claude', harness_name: 'Claude Code', agent_class: 'base', specialized: true, runtime: 'cli',
  engine: { command: 'claude', model_id: 'shelves' }, effective_harness_mode: 'inherit', source: 'user', provenance: { source: 'form', origin: 'studio claude' } }
const ROSTER = [BASE, REVIEWER, ISOLATED, API_AGENT]
const MODELS = [{ id: 'claude-code', interface: 'cli', available: true, submodels: ['model-a', 'model-b'],
  submodel_labels: { 'model-a': 'Model A', 'model-b': 'Model B' }, efforts: ['low', 'high'], retiring: {} }]
const ISOLATED_REASON = 'Release bot runs isolated. Turn isolation off in its settings to use it in the chat.'
const ENGINE_AGENTS = [
  engineRow('code_reviewer', 'Code reviewer'),
  engineRow('release_bot', 'Release bot', { refusal: { code: 'isolated_harness', message: ISOLATED_REASON } }),
]
const SKILL = { name: 'unit_checks', file: 'unit_checks.md', title: 'Unit checks', description: 'Checks every quantity for a unit', tags: [], draft: false, reasons: [] }

// `roster` · `statuses` 는 함수면 읽을 때마다 부른다 - 화면이 열린 채 바뀌는 것을 잰다
async function openHub(page, { status = engineStatus(), agents = ENGINE_AGENTS, failPut = null, created = null, embedHold = null, roster = () => ROSTER, statuses = {}, models = MODELS,
  localModels = [] } = {}) {
  const tab = await stubAgentsTab(page, { roster: ROSTER, models, statuses, localModels })
  await stubEngineChat(page, { statuses: [status], embedHold })
  const engine = await stubEngineAgents(page, { agents, failPut, created })
  // 로스터는 만든 편을 더해 답한다 - 만들기 뒤의 다시 읽기가 그 편을 본다(stubAgentsTab 의 고정 답보다 뒤에 걸어 이긴다)
  await page.route('**/api/registry/roster', (route) => route.fulfill({ json: [...roster(), ...engine.posts.map((body) => ({
    id: created?.agentId || 'new_agent', name: body.name, harness_id: 'claude', agent_class: 'custom', runtime: 'cli', engine: { model_id: 'claude-code' },
    effective_harness_mode: 'inherit', source: 'user', provenance: { source: 'form', made_as: 'custom' } }))] }))
  await page.route((url) => url.pathname === '/api/skills', (route) => route.fulfill({ json: { skills: [SKILL], tags: [] } }))
  await openAgents(page)
  return { tab, engine }
}

// 특화 에이전트는 홈의 카드로, 기본 에이전트는 Providers 의 그 줄로 연다(D769)
async function openAgent(page, id, name) {
  await openAgentPage(page, ROSTER.find((a) => a.id === id))
  await expect(page.getByRole('heading', { level: 1, name, exact: true })).toBeVisible()
}
const section = (page) => page.getByTestId('agent-engine')
const useInChat = (page) => page.getByTestId('agent-engine-enabled')
const delegate = (page) => page.getByTestId('agent-engine-delegatable')
async function openManualNewAgentForm(page) {
  await page.getByTestId('agents-add').click()
  const gate = page.getByTestId('assisted-create-dialog')
  await expect(gate).toBeVisible()
  await gate.getByTestId('assisted-create-manual').click()
  return page.getByTestId('specialized-agent-form')
}

test('a specialized agent has a single Use in chat switch that saves through the engine route', async ({ page }) => {
  const { engine } = await openHub(page)
  await openAgent(page, 'code_reviewer', 'Code reviewer')
  await expect(section(page)).toBeVisible()
  await expect(section(page).getByText('Use in chat', { exact: true })).toBeVisible()
  await expect(section(page).getByText('Allow delegation', { exact: true })).toHaveCount(0)
  await expect(useInChat(page)).toHaveAttribute('aria-checked', 'false')
  await expect(delegate(page)).toHaveCount(0)
  await expect(page.getByTestId('agent-engine-refusal')).toHaveCount(0)

  const reads = engine.reads
  await useInChat(page).click()
  await expect(useInChat(page)).toHaveAttribute('aria-checked', 'true')
  await expect.poll(() => engine.puts).toEqual([{ id: 'code_reviewer', body: { enabled: true } }])
  await expect.poll(() => engine.reads).toBeGreaterThan(reads)                                  // 저장 뒤 목록을 다시 읽어 서버의 값을 그린다
  await expect(useInChat(page)).toHaveAttribute('aria-checked', 'true')
  if (process.env.NABLA_AGENT_SHOTS) await page.screenshot({ path: `${process.env.NABLA_AGENT_SHOTS}/agent-settings.png`, animations: 'disabled' })

  await useInChat(page).click()
  await expect(useInChat(page)).toHaveAttribute('aria-checked', 'false')
  expect(engine.puts.at(-1)).toEqual({ id: 'code_reviewer', body: { enabled: false } })
})

const CODEX = { ...BASE, id: 'codex', name: 'Codex', harness_id: 'codex', harness_name: 'Codex', engine: { command: 'codex', model_id: 'codex' } }
const ANTIGRAVITY = { ...BASE, id: 'antigravity', name: 'Antigravity', harness_id: 'antigravity', harness_name: 'Antigravity', engine: { command: 'agy', model_id: 'antigravity' } }

test('an agent moves to another provider, and asks first where it cannot stay read-only', async ({ page }) => {
  const refused = { status: 409, code: 'unsupported_ceiling', message: "Chat can't hold an agent on Antigravity to read-only access" }
  const { engine } = await openHub(page, { roster: () => [...ROSTER, CODEX, ANTIGRAVITY],
    agents: [engineRow('code_reviewer', 'Code reviewer', { baseAgentId: 'claude-code', baseAgentName: 'Claude Code', permissionCeiling: 'plan' }), ENGINE_AGENTS[1]],
    failPut: (_id, body) => (body.baseAgent === 'antigravity' && !body.permissionCeiling ? refused : null) })
  await openAgent(page, 'code_reviewer', 'Code reviewer')
  const provider = page.getByTestId('agent-provider')
  await expect(provider).toHaveValue('claude-code')
  await expect(provider.locator('option')).toHaveCount(3)
  await provider.selectOption('codex')
  await expect.poll(() => engine.puts).toEqual([{ id: 'code_reviewer', body: { baseAgent: 'codex' } }])
  await expect(provider).toBeEnabled()
  await expect(provider).toHaveValue('codex')

  const ask = page.getByTestId('ask-box')
  await provider.selectOption('antigravity')
  await expect(ask).toContainText('Move to Antigravity')
  await ask.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(provider).toHaveValue('codex')
  await provider.selectOption('antigravity')
  await ask.getByRole('button', { name: 'Move', exact: true }).click()
  await expect(provider).toBeEnabled()
  await expect(provider).toHaveValue('antigravity')
  expect(engine.puts.at(-1)).toEqual({ id: 'code_reviewer', body: { baseAgent: 'antigravity', permissionCeiling: 'edits', runtimeModeCeiling: 'approval-required' } })
})

test('a refused move says why and keeps the provider', async ({ page }) => {
  const why = "Codex can't take this agent"
  await openHub(page, { roster: () => [...ROSTER, CODEX], failPut: () => ({ status: 409, code: 'refused', message: why }),
    agents: [engineRow('code_reviewer', 'Code reviewer', { baseAgentId: 'claude-code', baseAgentName: 'Claude Code' })] })
  await openAgent(page, 'code_reviewer', 'Code reviewer')
  await page.getByTestId('agent-provider').selectOption('codex')
  await expect(page.getByTestId('agent-model-card')).toContainText(why)
  await expect(page.getByTestId('agent-provider')).toHaveValue('claude-code')
})

test('an agent the engine cannot run shows the reason and a locked switch', async ({ page }) => {
  const { engine } = await openHub(page)
  await openAgent(page, 'release_bot', 'Release bot')
  await expect(page.getByTestId('agent-engine-refusal')).toHaveText(ISOLATED_REASON)
  await expect(useInChat(page)).toBeDisabled()
  await expect(delegate(page)).toHaveCount(0)
  await useInChat(page).click({ force: true })
  expect(engine.puts).toEqual([])
})

test('a switch that is on can still be turned off while the engine cannot run the agent', async ({ page }) => {
  // 서버는 끄기를 늘 받는다 - 막는 까닭은 켜기만 막는다
  const agents = [engineRow('release_bot', 'Release bot', { enabled: true, refusal: { code: 'isolated_harness', message: ISOLATED_REASON } })]
  const { engine } = await openHub(page, { agents })
  await openAgent(page, 'release_bot', 'Release bot')
  await expect(page.getByTestId('agent-engine-refusal')).toHaveText(ISOLATED_REASON)
  await expect(useInChat(page)).toHaveAttribute('aria-checked', 'true')
  await expect(useInChat(page)).toBeEnabled()
  await expect(delegate(page)).toHaveCount(0)
  await useInChat(page).click()
  await expect(useInChat(page)).toHaveAttribute('aria-checked', 'false')
  await expect(useInChat(page)).toBeDisabled()                                 // 꺼진 뒤에는 다시 켤 수 없다
  await expect.poll(() => engine.puts).toEqual([{ id: 'release_bot', body: { enabled: false } }])
})

const IN_CHAT = { eligible: true, inChat: true, reasons: [], notes: [] }
const chatButton = (page) => page.getByTestId('agent-detail-chat')
const chatNote = (page) => page.getByTestId('agent-detail-chat-note')
// D708 - 상세는 Agent Hub 전체를 쓴다 - 다른 에이전트는 Back 으로 홈에 돌아가 그 카드를 누른다
const backToAgents = (page) => backToHub(page)

test('Chat opens an agent the engine runs in the runtime, once the runtime stands', async ({ page }) => {
  let release = null
  const embedHold = new Promise((resolve) => { release = resolve })          // 런타임이 아직 로그인하지 못했다 - 부탁은 런타임이 선 뒤에 간다
  await openHub(page, { agents: [engineRow('code_reviewer', 'Code reviewer', { enabled: true, eligibility: IN_CHAT })], embedHold })
  await openAgent(page, 'code_reviewer', 'Code reviewer')
  await expect(chatNote(page)).toHaveCount(0)
  await chatButton(page).click()
  await expect(page.getByTestId('runtime-chat')).toBeVisible()
  release()
  await engineViewsReady(page)
  await expect.poll(() => runtimeCalls(page, 'openAgent')).toEqual(['code_reviewer'])
  // 한 번만 간다 - Agent Hub 에 다녀와도 다시 맡기지 않는다
  await page.getByTestId('rail-agents').click()
  await page.getByTestId('rail-chat').click()
  await page.waitForTimeout(300)
  expect(await runtimeCalls(page, 'openAgent')).toEqual(['code_reviewer'])
})

test('Chat stands only for agents the engine runs now, and a short reason stands in its place otherwise', async ({ page }) => {
  const OFF = 'Turn on Use in chat for Code reviewer to use it in chat.'
  await openHub(page, { agents: [
    engineRow('code_reviewer', 'Code reviewer', { enabled: false, refusal: { code: 'disabled', message: OFF },
      eligibility: { eligible: true, inChat: false, reasons: [OFF], notes: [] } }),
    engineRow('release_bot', 'Release bot', { enabled: true, refusal: { code: 'isolated_harness', message: ISOLATED_REASON },
      eligibility: { eligible: false, inChat: false, reasons: [ISOLATED_REASON], notes: [] } }),
  ] })
  await openAgent(page, 'code_reviewer', 'Code reviewer')
  await expect(chatButton(page)).toHaveCount(0)
  await expect(page.getByTestId('agent-detail-chat-on')).toHaveText('Turn on in Chat')   // D699 - Chat 에서 꺼졌으면 까닭 글 대신 켜는 단추다
  await page.getByTestId('agent-detail-chat-on').click()                       // 켜면 목록을 다시 읽고 Chat 단추가 선다(서버처럼 `disabled` 거절이 걷힌다)
  await expect(chatButton(page)).toBeVisible()
  await backToAgents(page)
  await openAgent(page, 'release_bot', 'Release bot')
  await expect(chatButton(page)).toHaveCount(0)
  await expect(chatNote(page)).toHaveText("Chat can't run this agent")
  await expect(chatNote(page)).toHaveAttribute('title', ISOLATED_REASON)
  await backToAgents(page)
  await openAgent(page, 'claude-code', 'Claude Code')                          // 기본 코딩 에이전트는 엔진이 자기 모델 고르개에서 고른다(D662 4 - 그 길을 말한다)
  await expect(chatButton(page)).toHaveCount(0)
  await expect(chatNote(page)).toHaveText("Pick it in Chat's model picker")
  await expect(chatNote(page)).toHaveAttribute('title', 'Chat runs it as one of its own models, without the system prompt and skills set here.')
  // 기본 에이전트의 Instructions 제목 옆 ⓘ 는 Chat 에 싣지 않는다고 말한다(특화 에이전트는 ⓘ 가 없다). 칸 아래의 안내 글은 걷었다
  const promptTip = page.getByTestId('agent-system-prompt').getByRole('button', { name: 'About Instructions' })
  await promptTip.click()
  await expect(page.getByTestId('info-tip-card')).toHaveText("Added to this agent's prompt in agent teams. Chat runs this agent without it.")
  await page.keyboard.press('Escape')
  await expect(page.getByTestId('info-tip-card')).toHaveCount(0)
  await expect(page.getByTestId('agent-system-prompt')).not.toContainText('Chat runs this agent without it.')
  await backToAgents(page)
  await openAgent(page, 'gpt_api', 'GPT API')                                   // API 에이전트는 엔진의 모델 고르개에 없다 - 그 길을 말하지 않는다
  await expect(chatButton(page)).toHaveCount(0)
  await expect(chatNote(page)).toHaveText("Chat doesn't run this agent")
  await expect(chatNote(page)).toHaveAttribute('title', 'Turn on a supported Chat engine for this agent, or use it in a team.')

  await page.unrouteAll({ behavior: 'ignoreErrors' })
  await openHub(page, { status: engineStatus({ configured: false, reachable: false }) })
  await openAgent(page, 'code_reviewer', 'Code reviewer')
  await expect(chatButton(page)).toHaveCount(0)
  await expect(chatNote(page)).toHaveText("Chat isn't set up yet")
})

test('an agent made in Studio shows the instructions of its form, and says where it works', async ({ page }) => {
  const reason = 'These instructions are part of its Studio settings. Choose Edit to change them.'
  await openHub(page, { roster: () => [...ROSTER, SHELVES] })
  await page.route('**/api/registry/roster/shelves/system-prompt', (route) => route.fulfill({ json: agentPrompt('shelves', { editable: false, reason, text: 'Count every shelf twice.' }) }))
  await openAgentPage(page, SHELVES)
  await expect(page.getByRole('heading', { level: 1, name: 'Shelf checker', exact: true })).toBeVisible()
  await expect(chatButton(page)).toHaveCount(0)
  await expect(chatNote(page)).toHaveText('Works in teams and Routines')
  await expect(page.getByTestId('agent-detail-edit')).toBeVisible()
  const instructions = page.getByTestId('agent-system-prompt')
  await expect(instructions).toContainText('Count every shelf twice.')
  await expect(instructions).toContainText(reason)
  await expect(instructions.getByRole('textbox')).toHaveCount(0)
  await expect(instructions.getByRole('button', { name: 'About Instructions' })).toHaveCount(0)
  await expect(page.getByTestId('agent-tools-builtin')).toHaveCount(0)                    // 같은 하네스의 기본 에이전트에는 선다(아래)
  await backToAgents(page)
  await openAgent(page, 'claude-code', 'Claude Code')
  await expect(page.getByTestId('agent-tools-builtin')).toBeVisible()
})

test('a refused save shows why and the switch keeps the server value', async ({ page }) => {
  const { engine } = await openHub(page, { failPut: 403 })
  await openAgent(page, 'code_reviewer', 'Code reviewer')
  await useInChat(page).click()
  await expect(section(page).getByRole('alert')).toContainText("Couldn't save this setting")
  await expect(useInChat(page)).toHaveAttribute('aria-checked', 'false')
  expect(engine.puts).toEqual([{ id: 'code_reviewer', body: { enabled: true } }])
})

test('basic agents have no Engine section, and nothing of it shows while the engine is not configured', async ({ page }) => {
  await openHub(page)
  await openAgent(page, 'claude-code', 'Claude Code')
  await expect(page.getByTestId('agent-advanced')).toBeVisible()
  await expect(section(page)).toHaveCount(0)

  await page.unrouteAll({ behavior: 'ignoreErrors' })
  await openHub(page, { status: engineStatus({ configured: false, reachable: false }) })
  await openAgent(page, 'code_reviewer', 'Code reviewer')
  await expect(page.getByTestId('agent-advanced')).toBeVisible()
  await expect(section(page)).toHaveCount(0)
  await backToHub(page)                                                        // 머리의 New agent · ⋯ 는 홈에 있다(D708)
  await expect(page.getByTestId('agents-add')).toHaveCount(0)                  // D699 - 엔진이 구성되지 않은 판에는 New agent(+)가 없다
  await page.getByTestId('agents-more').click()
  await expect(page.getByRole('menuitem', { name: 'Advanced agent setup…', exact: true })).toBeVisible()
  await expect(page.getByRole('menuitem', { name: 'Add from agent registry…', exact: true })).toHaveCount(0)
})

test('New agent offers Chat-assisted creation first and prefills a Chat draft without auto-sending', async ({ page }) => {
  await openHub(page)
  await page.getByTestId('agents-add').click()
  const gate = page.getByTestId('assisted-create-dialog')
  const idea = gate.getByRole('textbox', { name: 'What should this agent do?', exact: true })
  await expect(idea).toBeFocused()
  // 물음 하나와 보기 셋, 단추 둘이 전부다(D749) - 보기를 누르면 칸이 채워지고 이어서 고칠 수 있다
  const examples = gate.getByRole('group', { name: 'Examples' }).getByRole('button')
  await expect(examples).toHaveCount(3)
  const example = await examples.first().innerText()
  await examples.first().click()
  await expect(idea).toHaveValue(example)
  await expect(idea).toBeFocused()
  expect((await gate.innerText()).split(/\s+/).length).toBeLessThan(45)
  await idea.fill('Security PR reviewer')
  await gate.getByTestId('assisted-create-chat').click()
  await expect(page.getByTestId('runtime-chat')).toBeVisible()
  await engineViewsReady(page)
  await expect.poll(() => runtimeCalls(page, 'openPromptDraft')).toEqual([
    expect.objectContaining({ kind: 'agent', prompt: expect.stringContaining('Security PR reviewer') }),
  ])
})

test('New agent offers the Claude Code base agents and their models, instructions are optional, and Create sends every field', async ({ page }) => {
  const { engine } = await openHub(page, { created: { agentId: 'release_notes' } })
  const form = await openManualNewAgentForm(page)                                // D708 - 홈 머리의 New agent → 수동 설정
  await expect(form).toBeVisible()
  await expect(form.getByRole('heading', { name: 'New agent' })).toBeVisible()
  await expect(form.getByTestId('specialized-name')).toBeFocused()
  const create = form.getByTestId('specialized-create')
  await expect(create).toBeDisabled()                                          // 이름이 없다
  await expect(create).toHaveAttribute('title', 'Give the agent a name')

  // 기반 후보는 이 PC 의 Claude Code · Codex 기본 에이전트다(이 로스터에는 Claude Code 하나) - 커스텀 에이전트(엔진 목록의 줄)는 기반이 아니다
  await expect(form.getByTestId('specialized-base')).toContainText('Claude Code')
  await form.getByTestId('specialized-base').click()
  await expect(page.getByRole('menu').getByRole('menuitem')).toHaveCount(1)
  await page.keyboard.press('Escape')
  await expect(form.getByTestId('specialized-model').locator('option')).toHaveText(['Default', 'Model A', 'Model B'])
  await form.getByText('More options', { exact: true }).click()
  await expect(form.getByTestId('specialized-ceiling').getByRole('radio', { name: 'Plan' })).toHaveAttribute('aria-checked', 'true')
  await expect(form.getByTestId('specialized-delegatable')).toHaveCount(0)

  await form.getByTestId('specialized-name').fill('Release notes')
  await form.getByTestId('specialized-description').fill('Writes release notes from merged changes')
  await expect(create).toBeEnabled()                                           // D699 2 - 지시문은 고를 수 있다
  await form.getByTestId('specialized-model').selectOption('model-b')
  await form.getByTestId('specialized-soul').fill('You write short release notes.')
  await form.getByRole('button', { name: 'Add skill' }).click()
  await page.getByTestId('skill-picker').getByTestId('pick-skill-unit_checks').click()
  await expect(form.getByTestId('specialized-skills').getByTestId('attached-skill')).toHaveAttribute('data-file', 'unit_checks.md')
  await form.getByTestId('specialized-ceiling').getByRole('radio', { name: 'Auto-accept edits' }).click()
  await expect(create).toBeEnabled()
  if (process.env.NABLA_AGENT_SHOTS) await page.screenshot({ path: `${process.env.NABLA_AGENT_SHOTS}/new-agent.png`, animations: 'disabled' })
  // 얼굴은 적은 이름이 고른다(D769 - Release 는 운영) - 폼에 보인 그 얼굴을 싣는다
  const face = form.getByTestId('agent-picture').locator('.bot-face')
  await expect(face).toHaveAttribute('data-face', /^server [a-z]+$/)
  const [profileIcon, profileColor] = (await face.getAttribute('data-face')).split(' ')
  const profileHead = await face.getAttribute('data-head')
  await create.click()

  await expect(form).toHaveCount(0)
  expect(engine.posts).toEqual([{
    name: 'Release notes', description: 'Writes release notes from merged changes', baseAgent: 'claude-code', model: 'model-b',
    instructions: 'You write short release notes.', skills: ['unit_checks.md'], permissionCeiling: 'edits', profileIcon, profileColor, profileHead,
  }])
  await expect(page.getByText('Added Release notes', { exact: true })).toBeVisible()
  await backToHub(page)                                                        // 만든 편의 상세가 열린다 - 그 카드는 홈에 선다(D708)
  await expect(page.locator('.agent-card[data-agent-id="release_notes"]')).toBeVisible()
})

test('closing the form with unsaved changes asks first, and a refused create keeps the form', async ({ page }) => {
  await openHub(page)
  const form = await openManualNewAgentForm(page)
  await form.getByTestId('specialized-name').fill('Draft agent')
  await page.keyboard.press('Escape')
  const ask = page.getByTestId('ask-box')
  await expect(ask).toContainText('Discard unsaved changes?')
  await ask.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(form).toBeVisible()
  await expect(form.getByTestId('specialized-name')).toHaveValue('Draft agent')

  await page.route((url) => url.pathname === '/api/engine/agents', (route) => (route.request().method() === 'POST'
    ? route.fulfill({ status: 409, json: { error: { code: 'name_taken', message: 'An agent with this name already exists' } } }) : route.fallback()))
  await form.getByTestId('specialized-soul').fill('You draft things.')
  await form.getByTestId('specialized-create').click()
  // 계약 4절 꼴의 오류 본문(`{error: {message}}`)이 공용 오류 줄(`Couldn't … — <까닭>`)로 온다
  await expect(form.getByRole('alert')).toContainText("Couldn't create the agent — an agent with this name already exists")
  await expect(form).toBeVisible()

  await form.getByRole('button', { name: 'Cancel', exact: true }).click()
  await ask.getByRole('button', { name: 'Discard', exact: true }).click()
  await expect(form).toHaveCount(0)
})

test('a custom agent names its harness and model on its card and its base in its header, and its Engine rows show the base, model, ceiling and the list notes', async ({ page }) => {
  // D662 4 - 로스터에는 특화를 가르는 칸이 없다: 엔진 목록에 실린 줄이 출처다. 덧말(`eligibility.notes`)과 기반 · 모델 · 상한은 목록이 이미 주는 것이다
  const notes = ['Some skills do not fit the skill budget and are left out: release_notes']
  await openHub(page, { agents: [
    engineRow('code_reviewer', 'Code reviewer', { model: 'claude-opus-4-5', runtimeModeCeiling: 'auto-accept-edits', eligibility: { eligible: true, inChat: false, reasons: [], notes } }),
    engineRow('release_bot', 'Release bot', { baseDriver: 'codex', runtimeModeCeiling: 'approval-required', permissionCeiling: 'plan',
      refusal: { code: 'isolated_harness', message: ISOLATED_REASON } }),
  ] })
  const row = page.locator('.agent-card[data-agent-id="code_reviewer"]')
  // 카드의 흐린 줄은 모델이고, 제 기본 모델로 도는 편은 하네스 이름이다(D769). 툴팁은 이름 · 하네스 · 모델 · 상태이고 꺼진 줄은 `Off in Chat` 까지다
  await expect(row.getByTestId('hub-card-subtitle')).toHaveText('Claude Opus 4.5')
  await expect(row.getByRole('button').first()).toHaveAttribute('title', 'Code reviewer · Claude Code · Claude Opus 4.5 · Not checked yet · Off in Chat')
  const codexRow = page.locator('.agent-card[data-agent-id="release_bot"]')
  await expect(codexRow.getByTestId('hub-card-subtitle')).toHaveText('Codex')
  await expect(codexRow.getByRole('button').first()).toHaveAttribute('title', 'Release bot · Codex · Not checked yet · Off in Chat')
  await expect(page.locator('.agent-card[data-agent-id="claude-code"]')).toHaveCount(0)   // 기본 에이전트는 홈에 없다

  await openAgent(page, 'code_reviewer', 'Code reviewer')
  await expect(page.getByTestId('agent-detail-specialized')).toHaveText('On Claude Code')
  const connection = await openAdvanced(page, 'agent-connection')
  await expect(connection.getByTestId('agent-engine-base')).toContainText('Claude Code')
  await expect(connection.getByTestId('agent-engine-model')).toContainText('Claude Opus 4.5')       // 사람이 읽는 모델 이름이다
  await expect(connection.getByTestId('agent-engine-model')).not.toContainText('claude-opus-4-5')
  await expect(connection.getByTestId('agent-engine-ceiling')).toContainText('Auto-accept edits')
  await expect(section(page).getByTestId('agent-engine-notes')).toHaveText(notes)
  await expect(section(page)).not.toContainText('claudeAgent')                    // 드라이버 id · 엔진 모드 이름은 화면 글이 아니다(C11)
  await expect(section(page)).not.toContainText('auto-accept-edits')
  // 번들은 Chat 이 거절한다고 붙이기 전에 말한다. 특화 에이전트의 지시문은 어디에나 실려 안내(제목 옆 ⓘ)가 없다
  await expect(page.getByTestId('agent-system-prompt').getByRole('heading', { name: 'Instructions', exact: true })).toBeVisible()
  await expect(page.getByTestId('agent-system-prompt').getByRole('button', { name: 'About Instructions' })).toHaveCount(0)
  await expect(await openAdvanced(page, 'agent-attachments')).toContainText('Chat cannot run this agent while bundles are attached')
  // Plan 상한은 엔진에서 approval-required 지만 편집 · 셸이 빠진다 - Nabla 의 상한(`permissionCeiling`)을 읽어 "Supervised" 로 넓게 말하지 않는다
  await backToAgents(page)
  await openAgent(page, 'release_bot', 'Release bot')
  await expect(section(page).getByTestId('agent-engine-ceiling')).toContainText('Plan')
  await expect(section(page)).not.toContainText('Supervised')
})

test('a provider that signs out keeps the chosen model and effort in the form, with a way to connect it', async ({ page }) => {
  let signedIn = true
  await openHub(page, { statuses: (id) => ({ installed: true, logged_in: id !== 'claude-code' || signedIn }) })
  const form = await openManualNewAgentForm(page)
  await form.getByTestId('specialized-model').selectOption('model-b')          // 이름도 지시문도 비어 있고 고른 것은 모델과 강도뿐이다
  await form.getByText('More options', { exact: true }).click()
  await form.getByTestId('specialized-effort').selectOption('high')
  await expect(form.getByTestId('specialized-connect')).toHaveCount(0)

  signedIn = false
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))          // 창이 포커스를 되찾으면 상태를 다시 읽는다
  await expect(form.getByTestId('specialized-base')).toHaveText('Claude Code · Signed out')
  await expect(form.getByTestId('specialized-model')).toHaveValue('model-b')
  await expect(form.getByTestId('specialized-effort')).toHaveValue('high')
  await expect(form.getByTestId('specialized-create')).toHaveAttribute('title', 'Connect a provider first')

  await form.getByTestId('specialized-connect').click()                        // 저장하지 않은 선택이 있어 먼저 묻는다
  await page.getByTestId('ask-box').getByRole('button', { name: 'Discard', exact: true }).click()
  await expect(form).toHaveCount(0)
  await expect(page.getByTestId('agent-hub-connect')).toBeVisible()
})

test('a provider that leaves this computer keeps what was typed, and the form still offers to connect one', async ({ page }) => {
  await page.clock.install()
  let roster = ROSTER
  await openHub(page, { roster: () => roster })
  const form = await openManualNewAgentForm(page)
  await form.getByTestId('specialized-name').fill('Draft agent')
  await form.getByTestId('specialized-model').selectOption('model-a')

  roster = ROSTER.filter((a) => a !== BASE)                                    // 고를 수 있는 공급자가 하나도 없다
  await page.clock.fastForward(61_000)                                         // 로스터는 1분마다 다시 읽는다
  await expect(form.getByTestId('specialized-base')).toHaveText('Claude Code · Not connected')
  await expect(form.getByTestId('specialized-name')).toHaveValue('Draft agent')
  await expect(form.getByTestId('specialized-model')).toHaveValue('model-a')
  await expect(form.getByTestId('specialized-connect')).toBeEnabled()
  await expect(form.getByTestId('specialized-create')).toBeDisabled()
})

test('a DeepSeek without its key stands in the menu with what is missing, and the menu leads to Providers', async ({ page }) => {
  const deepseek = { id: 'deepseek', name: 'DeepSeek', harness_id: 'dsh', harness_name: 'DeepSeek Harness', agent_class: 'base', runtime: 'cli', engine: { command: 'dsh', model_id: 'dsh-acp' } }
  const noKey = { installed: true, logged_in: false, snapshot: { auth: { source: 'harness_key' } } }                    // 로그인이 아니라 키로 도는 공급자다(D880)
  await openHub(page, { roster: () => [...ROSTER, deepseek], statuses: (id) => (id === 'deepseek' ? noKey : { installed: true, logged_in: true }) })
  const form = await openManualNewAgentForm(page)
  await expect(form.getByTestId('specialized-base')).toContainText('Claude Code')
  await form.getByTestId('specialized-base').click()
  const row = page.getByTestId('specialized-base-deepseek')
  await expect(row).toHaveText('DeepSeek · Key missing')
  await expect(row).toBeDisabled()
  await expect(row).toHaveAttribute('title', 'Add its key under Providers first')
  await page.getByRole('menuitem', { name: 'Open Providers', exact: true }).click()
  await expect(form).toHaveCount(0)
  await expect(page.getByTestId('agent-hub-connect')).toBeVisible()
})

const OLLAMA = 'http://127.0.0.1:11434/v1'
const localModel = (id, extra = {}) => ({ ref: `ollama:${id}`, id, display_name: id, server_kind: 'ollama', base_url: OLLAMA, role: 'agent', agent_capable: true, supports_tools: true,
  capabilities: ['completion', 'tools'], efforts: [], ...extra })
const SORTER = localModel('ticket-sorter@r2', { ref: 'labs:ep_0123456789abcdef', display_name: 'Ticket sorter', summary: 'Sorts a ticket.', instructions: 'Answer with one word.',
  server_kind: 'labs', endpoint_id: 'ep_0123456789abcdef', base_url: 'http://127.0.0.1:47600/serve/ep_0123456789abcdef@r2/v1', use_as: 'agent' })
const QWEN = localModel('qwen3:8b', { efforts: ['low', 'high'] })
const GEMMA = localModel('gemma3:4b', { supports_tools: false, capabilities: ['completion'] })

test('New agent runs on a local model and starts with the words that came with it', async ({ page }) => {
  const { engine } = await openHub(page, { localModels: [SORTER, QWEN, GEMMA], created: { agentId: 'sorter' } })
  const form = await openManualNewAgentForm(page)
  await form.getByTestId('specialized-base').click()
  await page.getByTestId('specialized-base-local').click()
  await expect(form.getByTestId('specialized-base')).toHaveText('Local models')
  const model = form.getByTestId('specialized-model')
  await expect(model).toHaveValue(SORTER.ref)
  await expect(model.locator('optgroup')).toHaveCount(2)
  await expect(model.locator('option')).toHaveText(['Ticket sorter', 'qwen3:8b', 'gemma3:4b (chat only)'])
  await expect(form.getByTestId('specialized-name')).toHaveValue('Ticket sorter')
  await expect(form.getByTestId('specialized-soul')).toHaveValue('Answer with one word.')

  await form.getByTestId('specialized-soul').fill('Answer in one word.')
  await model.selectOption(QWEN.ref)                                           // 손대지 않은 칸만 고른 모델의 글을 따라간다
  await expect(form.getByTestId('specialized-name')).toHaveValue('qwen3:8b')
  await expect(form.getByTestId('specialized-soul')).toHaveValue('Answer in one word.')
  await form.getByTestId('specialized-more').locator('summary').click()
  await form.getByTestId('specialized-effort').selectOption('high')
  await form.getByTestId('specialized-create').click()
  await expect(form).toHaveCount(0)
  expect(engine.posts).toEqual([{ name: 'qwen3:8b', description: '', localModel: QWEN.ref, effort: 'high', instructions: 'Answer in one word.', skills: [],
    permissionCeiling: 'plan', profileIcon: expect.any(String), profileColor: expect.any(String), profileHead: expect.any(String) }])
})

test('the page of an agent on this computer changes its model and its tools', async ({ page }) => {
  const helper = { id: 'helper', name: 'Helper', agent_class: 'custom', on_local_model: true, local_model: 'qwen3:8b', runtime: 'openai_compat', engine: { model_id: 'helper' }, source: 'user', capabilities: { permission: 'unenforced' },
    provenance: { source: 'form', made_as: 'custom' } }
  const row = { id: 'helper', name: 'qwen3:8b', interface: 'api', available: true, api: { base_url: OLLAMA, model: 'qwen3:8b' } }
  const card = { id: 'ticket_sorter', name: 'Ticket sorter', description: 'Sorts a ticket.', operation: 'model', attachedAgentIds: [] }
  await page.route((url) => url.pathname.startsWith('/api/studio/tools'), (route) => route.fulfill({ json: route.request().url().endsWith(card.id) ? { ...card, model: SORTER.ref } : { tools: [card] } }))
  page.on('request', (request) => {                                            // 서버가 하는 일 - 그 모델로 바꾼다
    const body = request.method() === 'PUT' && request.url().endsWith('/api/engine/agents/helper') ? request.postDataJSON() : {}
    if (body.localModel) Object.assign(row, { name: 'gemma3:4b', api: { ...row.api, model: 'gemma3:4b' } })
  })
  const attachments = []
  await page.route((url) => url.pathname === '/api/studio/attachments', (route) => {
    const body = route.request().postDataJSON()
    attachments.push(body)
    card.attachedAgentIds = body.attached ? ['helper'] : []
    return route.fulfill({ json: body })
  })
  const { engine } = await openHub(page, { roster: () => [...ROSTER, helper], models: [...MODELS, row], localModels: [QWEN, GEMMA],
    agents: [...ENGINE_AGENTS, engineRow('helper', 'Helper', { baseDriver: 'localModel', model: 'qwen3:8b', eligibility: IN_CHAT })],
    statuses: { helper: { installed: true, key: 'not_needed', readiness: { state: 'ready', source: 'model', reason: 'Its model is ready to use' } } } })
  await openAgentPage(page, helper)
  await expect(page.getByRole('heading', { level: 1, name: 'Helper', exact: true })).toBeVisible()
  await expect(page.getByTestId('agent-detail-specialized')).toHaveText('On this computer')
  await expect(page.locator('[data-testid=agent-detail] [data-logo]').first()).toHaveAttribute('data-logo', 'qwen')     // 얼굴의 작은 로고는 그 모델의 것이다(D810)
  await expect(page.getByTestId('agent-permission-note')).toHaveCount(0)
  const model = page.getByTestId('agent-local-model')
  await expect(model).toHaveValue(QWEN.ref)

  const tools = page.getByTestId('agent-tools')
  await tools.getByTestId('agent-tools-add').click()
  await page.getByTestId('equip-picker').getByTestId('pick-tool-ticket_sorter').click()
  await expect(tools.locator('.equip-line:not([data-add])')).toHaveText(['Ticket sorter'])
  await model.selectOption(GEMMA.ref)
  await expect(tools.getByTestId('agent-tools-chat-only')).toHaveText("This agent's model can't use tools")
  await expect(tools.getByTestId('agent-tools-add')).toHaveCount(0)            // 도구를 부르지 못하는 모델에는 더 붙이지 않는다
  await expect(model).toHaveValue(GEMMA.ref)
  await tools.getByRole('button', { name: 'Remove Ticket sorter' }).click()
  await expect(tools).toHaveCount(0)
  expect(engine.puts.map((put) => put.body)).toEqual([{ localModel: GEMMA.ref }])
  const change = { kind: 'tool', id: 'ticket_sorter', agentId: 'helper' }
  expect(attachments).toEqual([{ ...change, attached: true }, { ...change, attached: false }])
})

test('an MCP server is added from the picker as an app row and can be taken off again', async ({ page }) => {
  await page.route((url) => url.pathname === '/api/mcp/servers', (route) => route.fulfill({ json: { servers: [
    { id: 'docs-search', name: 'Docs search', transport: 'stdio', enabled: true }, { id: 'notes', name: 'Notes', transport: 'stdio', enabled: true }] } }))
  await openHub(page)
  const form = await openManualNewAgentForm(page)
  const apps = form.getByTestId('specialized-mcp')
  await apps.getByRole('button', { name: 'Add app' }).click()
  const picker = page.getByTestId('equip-picker')
  await picker.getByTestId('pick-mcp-docs-search').click()
  await expect(picker).toHaveCount(0)
  await expect(apps.getByTestId('specialized-mcp-docs-search')).toHaveText('Docs search')
  await expect(apps.getByTestId('specialized-mcp-notes')).toHaveCount(0)
  await apps.getByRole('button', { name: 'Detach Docs search' }).click()
  await expect(apps.getByTestId('specialized-mcp-docs-search')).toHaveCount(0)
})
