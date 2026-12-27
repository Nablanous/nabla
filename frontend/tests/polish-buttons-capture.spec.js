// PR 그림 - 버튼 다듬기를 라이트 · 다크로 찍는다. 켤 때만 돈다:
//   python scripts/browser_tests.py polish-buttons-capture.spec.js --pictures <출력 폴더>
// 한 장은 상태표다 - 공용 버튼 클래스를 모양 · 크기 · 상태(쉼 · 호버 · 누름 · 포커스 · 꺼짐 · 바쁨)로 늘어놓고 DevTools 프로토콜로 상태를 강제한다. 표는 찍는 동안만 화면에 붙고 제품 코드에는 없다.
// 나머지는 Agent Hub 의 특화 에이전트 상세(장착판의 Add · 더보기 · 접힌 묶음이 한 화면에 선다)와 그 기억 창 · 지우기 창, 로그인이 필요한 에이전트의 상세, Del 상세다.
// 로스터 · 앱 · 도서관 · 인벤토리는 지어낸 표본의 스텁이고 저장하는 것은 없다. 판은 설정 응답의 `theme` 으로만 바꾼다(저장하지 않는다).
import { test, expect } from './nablaTest.js'
import { join } from 'node:path'
import { mkdirSync } from 'node:fs'
import { stubOwnerName } from './chatFixture.js'
import { openAgents, stubAgentsTab, usageRow } from './agentsTab.js'
import { backToHub, openAgentCard } from './agentHub.js'
import { HUB_ROSTER, HUB_STATUSES, SPECIALIZED, stubLibrary, stubPictures } from './agentHubFixtures.js'
import { AGENTS, conn, stubApps } from './apps-fixtures.js'
import { drawn } from './pictures.js'

const output = process.env.NABLA_POLISH_SCREENSHOTS
const CLAUDE_INVENTORY = {
  agent_id: 'code-reviewer', harness: 'claude', harness_name: 'Claude Code', supported: true, reason: null, isolated: false, scope: 'user',
  checked_at: new Date().toISOString(),
  mcp: { method: { label: 'Read the user settings', live: false }, error: null, items: [
    { name: 'docs', transport: 'stdio', target: 'npx docs-server', source: 'user', status: 'configured', detail: null, tools: null },
    { name: 'tracker', transport: 'http', target: 'https://mcp.example.com', source: 'user', status: 'configured', detail: null, tools: null }] },
  plugins: { method: { label: 'Read the plugin list', live: false }, error: null, items: [{ name: 'formatter', version: '1.2.0', enabled: true, source: 'marketplace', mcp: [] }] },
  live: { method: { label: 'Start each server to check it', live: true }, items: [], error: null, checked_at: null },
}

async function prepare(page, theme, viewport) {
  test.skip(!output, 'Opt-in screenshots - the data on screen is invented')
  mkdirSync(output, { recursive: true })
  // 스텁이 안 받는 API 는 실제 서버로 가지 않는다 - 레일의 Inbox · Needs you 배지까지 빈 값이다. 로그인 상태만 서버의 것이다. 먼저 걸어 뒤의 스텁이 이긴다
  await page.route('**/api/**', (route) => (new URL(route.request().url()).pathname.startsWith('/api/auth/') ? route.continue() : route.fulfill({ json: [] })))
  await page.setViewportSize(viewport)
  await stubOwnerName(page)
  await page.route('**/api/settings', (route) => (route.request().method() === 'GET'
    ? route.fulfill({ json: { theme, features: { mcp: true, del: true }, design_assistant: { enabled: true } } })
    : route.fulfill({ json: {} })))
}

const shot = (page, theme, name, options = {}) => page.screenshot({ path: join(output, `${name}-${theme}.png`), animations: 'disabled', ...options })
const settle = async (page) => { await drawn(page); await page.mouse.move(1439, 899) }

test.use({ reducedMotion: 'reduce' })

const PLUS = '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>'
const CARET = '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M6 9l6 6 6-6"/></svg>'
const DOTS = '<svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><circle cx="5" cy="12" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="19" cy="12" r="2"/></svg>'
const STATES = ['rest', 'hover', 'active', 'focus', 'disabled', 'busy']

// 상태표를 화면에 붙인다 - 진짜 클래스만 쓴다. 칸마다 data-force 로 강제할 상태를 적는다
function buildSheet({ states, plus, caret, dots }) {
  const cell = (cls, inner, state) => {
    const disabled = state === 'disabled' ? ' disabled' : ''
    const busy = state === 'busy' ? ' aria-busy="true"' : ''
    return `<div style="padding:6px 10px"><button class="${cls}" data-force="${state}"${disabled}${busy}>${inner}</button></div>`
  }
  const row = (title, cls, inner) => `<div class="text-xs text-dim" style="padding:12px 10px">${title}</div>${states.map((s) => cell(cls, inner, s)).join('')}`
  const rows = [
    ['Primary · large', 'btn-primary btn-lg', `${plus} Add agent`], ['Primary', 'btn-primary', `${plus} Add agent`], ['Primary · small', 'btn-primary btn-sm', `${plus} Add`],
    ['Secondary · large', 'btn-secondary btn-lg', 'Cancel'], ['Secondary', 'btn-secondary', `Add team ${caret}`], ['Secondary · small', 'btn-secondary btn-sm', `${plus} Add skill`],
    ['Ghost', 'btn-ghost', 'Back'], ['Ghost · small', 'btn-ghost btn-sm', 'Remove'],
    ['Danger · large', 'btn-danger btn-lg', 'Delete'], ['Danger', 'btn-danger', 'Stop'], ['Danger · small', 'btn-danger btn-sm', 'Delete'],
    ['Icon', 'icon-btn', dots], ['Icon · medium', 'icon-btn" data-size="md', dots], ['Chip', 'chip-button', 'Review'],
  ].map(([title, cls, inner]) => row(title, cls, inner)).join('')
  const head = `<div></div>${states.map((s) => `<div class="text-xs font-medium text-mut" style="padding:8px 10px;text-transform:capitalize">${s}</div>`).join('')}`
  const sheet = document.createElement('div')
  sheet.id = 'button-sheet'
  sheet.className = 'bg-bg border border-line rounded-xl'
  sheet.style.cssText = 'position:fixed;left:40px;top:24px;z-index:100000;display:grid;grid-template-columns:130px repeat(6,136px);align-items:center;padding:8px'
  sheet.innerHTML = head + rows
  document.body.appendChild(sheet)
}

async function forceStates(page) {
  const cdp = await page.context().newCDPSession(page)
  await cdp.send('DOM.enable')
  await cdp.send('CSS.enable')
  const { root } = await cdp.send('DOM.getDocument', { depth: -1 })
  const forced = { hover: ['hover'], active: ['hover', 'active'], focus: ['focus', 'focus-visible'] }
  for (const [state, classes] of Object.entries(forced)) {
    const { nodeIds } = await cdp.send('DOM.querySelectorAll', { nodeId: root.nodeId, selector: `[data-force="${state}"]` })
    for (const nodeId of nodeIds) await cdp.send('CSS.forcePseudoState', { nodeId, forcedPseudoClasses: classes })
  }
}

for (const theme of ['light', 'dark']) {
  test(`capture the button states (${theme} theme)`, async ({ page }) => {
    await prepare(page, theme, { width: 1100, height: 820 })
    await page.goto('/')
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await page.evaluate(buildSheet, { states: STATES, plus: PLUS, caret: CARET, dots: DOTS })
    await forceStates(page)
    await settle(page)
    const box = await page.locator('#button-sheet').boundingBox()
    await shot(page, theme, 'buttons-states', { clip: box })
  })

  test(`capture the agent detail (${theme} theme)`, async ({ page }) => {
    await prepare(page, theme, { width: 1440, height: 900 })
    await stubApps(page, { agents: SPECIALIZED.map((a) => ({ ...AGENTS[0], id: a.id, name: a.name, connections: a.id === 'code-reviewer' ? [conn('github'), conn('linear')] : [] })) })
    await page.route('**/api/notifications', (r) => r.fulfill({ json: {
      channels: [], subscriptions: { agent: {}, routine: {} }, events: { agent: ['run_finished', 'run_failed', 'approval_needed'] },
      defaults: { agent: ['run_failed', 'approval_needed'] }, kinds: ['slack', 'buzz'] } }))
    await page.route('**/api/evals', (r) => r.fulfill({ json: { evals: [{ id: 'smoke', name: 'Smoke' }] } }))
    await page.route('**/api/repository-bundles', (r) => r.fulfill({ json: { bundles: [{ id: 'starter', name: 'Starter' }] } }))
    await page.route(/\/api\/.*harness.*inventory/, (r) => r.fulfill({ json: CLAUDE_INVENTORY }))
    await page.route('**/api/memory/status', (r) => r.fulfill({ json: { available: true, semantic: 'semantic search is off', entries: 1,
      embeddings: { provider: 'none', enabled: false, reason: 'semantic search is off' } } }))
    await page.route('**/api/memory/search*', (r) => r.fulfill({ json: { mode: 'recent', results: [{ id: 'mem_sample', scope: 'personal', task_id: null, kind: 'semantic', status: 'confirmed',
      body: 'Sample note: run the formatter before each commit.', tags: ['style'], provenance: { origin: 'agent', agent: 'code-reviewer', connection: null },
      created_at: '2026-10-14T00:00:00Z', updated_at: '2026-10-14T00:00:00Z' }] } }))
    const SIGNED_OUT = { installed: true, logged_in: false, login_available: true, key: 'not_needed', email: null,
      readiness: { state: 'offline', reason: 'Not signed in', source: 'login', at: null } }
    const roster = HUB_ROSTER.map((a) => (a.id === 'code-reviewer' ? { ...a, harness: { skills: ['review_checklist.md'] } } : a))
    await stubAgentsTab(page, { roster, statuses: { ...HUB_STATUSES, 'data-analyst': SIGNED_OUT }, theme,
      usageAgents: [usageRow('code-reviewer', [{ id: 'five_hour', label: '5h', percent: 42, resets_at: new Date(Date.now() + 3 * 3600e3).toISOString() }])] })
    await stubPictures(page)
    await stubLibrary(page)
    await page.route('**/api/platform-agents', (r) => r.fulfill({ json: { agents: [{ id: 'del', name: 'Del', available: true }] } }))
    await openAgents(page)
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await expect(page.locator('.agent-card')).toHaveCount(SPECIALIZED.length)
    await openAgentCard(page, 'code-reviewer')
    await expect(page.getByRole('heading', { level: 1, name: 'Code reviewer', exact: true })).toBeVisible()
    await expect(page.getByTestId('agent-equipment').getByText('Review checklist')).toBeVisible()
    await settle(page)
    await shot(page, theme, 'buttons-agent-detail')

    await page.getByTestId('agent-detail-more').click()
    await page.getByTestId('agent-detail-memory').click()
    const memory = page.getByTestId('agent-memory')
    await expect(memory.getByText('Sample note: run the formatter before each commit.')).toBeVisible()
    await settle(page)
    await shot(page, theme, 'buttons-agent-memory')
    await page.keyboard.press('Escape')
    await expect(memory).toHaveCount(0)

    await page.getByTestId('agent-detail-more').click()
    await page.getByTestId('agent-detail-remove').click()
    await expect(page.getByTestId('agent-remove-confirm')).toBeVisible()
    await settle(page)
    await shot(page, theme, 'buttons-agent-remove')
    await page.keyboard.press('Escape')
    await expect(page.getByTestId('agent-remove-confirm')).toHaveCount(0)

    await openAgentCard(page, 'data-analyst')
    await expect(page.getByRole('heading', { level: 1, name: 'Data analyst', exact: true })).toBeVisible()
    await expect(page.getByTestId('agent-problem')).toContainText('Sign in to use this agent.')
    await settle(page)
    await shot(page, theme, 'buttons-agent-signed-out')

    await backToHub(page)
    await page.getByTestId('del-card').getByRole('button').first().click()
    await expect(page.getByTestId('del-detail')).toBeVisible()
    await settle(page)
    await shot(page, theme, 'buttons-del-detail')
  })
}
