// PR 그림 - Agent Studio 정리(D749)의 전후를 라이트 · 다크로 찍는다. 켤 때만 돈다:
//   python scripts/browser_tests.py studio-declutter-capture.spec.js --pictures <출력 폴더>
// 모든 API 가 지어낸 표본의 스텁이다(agentsTab · agentHubFixtures, 스킬 · 평가 · 루틴 · 기억은 이 파일의 표본) - 저장하는 것은 없다. 판은 설정 응답의 `theme` 으로만 바꾼다.
// 에이전트 상세는 홈의 카드로 서는 특화 에이전트의 것이고(D769) Studio 는 머리의 단추로 연다.
import { test, expect } from './nablaTest.js'
import { join } from 'node:path'
import { mkdirSync } from 'node:fs'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { CLOUD, CONNECTIONS, HUB_ROSTER, HUB_STATUSES, JASON, SPECIALIZED, TEAMS, stubComputerName, stubPictures, stubTeams } from './agentHubFixtures.js'
import { backToHub, openAgentCard, openSettingsMemory, openStudio, routinesTab } from './agentHub.js'
import { drawn } from './pictures.js'

const output = process.env.NABLA_STUDIO_DECLUTTER_SCREENSHOTS

const skill = (name, title, description, tags, extra = {}) => ({
  name, file: `${name}.md`, title, description, when_to_use: 'When a change touches release notes', tools: '', tags,
  visibility: 'public', draft: false, reasons: [], notes: [], chars: 820, updated_at: 1765600000, ...extra,
})
const SKILLS = [
  skill('release_notes', 'Release notes', 'Write the user-facing notes for a release', ['writing', 'release']),
  skill('code_review', 'Code review', 'Review a diff for bugs and risky changes', ['review']),
  skill('research_brief', 'Research brief', 'Collect sources and write a cited one-page brief', ['research'], { visibility: 'internal' }),
]
const skillDetail = (row) => ({
  ...row, head: { name: row.name, description: row.description, when_to_use: row.when_to_use, tags: row.tags.join(', ') },
  parts: { conditions: row.when_to_use, tools: '', task: 'Summarize what changed for users.', procedure: '1. Read the merged PRs.\n2. Group them.', checks: 'Every item names a user-visible change.' },
  content: `---\nname: ${row.name}\ndescription: ${row.description}\n---\n# ${row.title}\n\n## Task\n\nSummarize what changed for users.\n`,
  fields: { name: row.name, description: row.description, when_to_use: row.when_to_use, tools: '', tags: row.tags.join(', '), visibility: row.visibility,
    title: row.title, task: 'Summarize what changed for users.', procedure: '1. Read the merged PRs.\n2. Group them.', checks: 'Every item names a user-visible change.' },
  form_ok: true, version: `v-${row.name}`, path: `registry/skills/${row.file}`, too_large: false, used_by: { agents: [], teams: [] },
})
const EVALS = [
  { item_type: 'eval', id: 'notes_cover_changes', display_name: 'Notes cover the changes', description: 'Every merged change appears in the notes',
    tags: ['release'], base_version: 'v1', visibility: 'public', readable: true, draft: false, reasons: [], kind: 'rubric', version: 1,
    criteria: [{ description: 'Names every change a user can see', scale: { min: 1, max: 5 } }, { description: 'Says what to do after updating', scale: { min: 1, max: 5 } }], references: [] },
]
const routine = (id, name, overrides = {}) => ({
  id, name, kind: 'routine', runner: 'agent', enabled: false, owner: { agent_id: 'claude-code' }, description: 'Summarizes reports.',
  task: { template: 'Gather today’s reports.\n\nList the three most important blockers.' },
  trigger: { kind: 'schedule', cron: '0 9 * * 1-5', timezone: 'Asia/Seoul' },
  status: { next_run: '2099-01-03T00:00:00Z', completion: { result: 'completed', at: '2026-01-02T06:00:00Z', run_id: 'run_fixture' } },
  notify: { when: 'changed' }, ...overrides,
})
const ROUTINES = [routine('morning-digest', 'Morning digest'), routine('release-review', 'Release review', { owner: { agent_id: 'codex' }, enabled: true })]
const MEMORIES = [
  { id: 'mem_personal_1', scope: 'personal', task_id: null, kind: 'semantic', status: 'confirmed', body: 'Always prefer concise diffs in code reviews.',
    tags: ['prefs'], provenance: { origin: 'human', agent: null, connection: null }, created_at: '2026-10-14T00:00:00Z', updated_at: '2026-10-14T00:00:00Z' },
  { id: 'mem_task_1', scope: 'task', task_id: 'task_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', kind: 'episodic', status: 'inferred',
    body: 'Migration script requires PostgreSQL 16 and alembic upgrade head.', tags: ['db'], provenance: { origin: 'agent', agent: 'claude-code', connection: null },
    created_at: '2026-10-14T01:00:00Z', updated_at: '2026-10-14T01:00:00Z' },
]
const EMBEDDINGS = { provider: 'none', base_url: '', model: '', api_key_configured: false, api_key_source: null, api_key_env: 'MEMORY_EMBEDDINGS_API_KEY',
  defaults: { ollama: { base_url: 'http://127.0.0.1:11434', model: 'nomic-embed-text' }, openai: { base_url: 'https://api.openai.com/v1', model: 'text-embedding-3-small' } },
  status: { provider: 'none', enabled: false, reason: 'semantic search is off' } }

async function open(page, theme) {
  test.skip(!output, 'Opt-in screenshots - every API response is a stub')
  mkdirSync(output, { recursive: true })
  await page.routeWebSocket(/.*/, () => {})
  await stubAgentsTab(page, { roster: HUB_ROSTER, statuses: HUB_STATUSES, personalAgents: [JASON], connections: CONNECTIONS })
  await stubPictures(page)
  await stubComputerName(page)
  await stubTeams(page, TEAMS)
  await page.route((url) => url.pathname.startsWith('/api/structures/'), (route) => {
    const id = decodeURIComponent(new URL(route.request().url()).pathname.split('/')[3] || '')
    const doc = TEAMS.find((s) => s.meta.id === id)
    return doc ? route.fulfill({ json: doc }) : route.fulfill({ status: 404, json: { detail: 'not found' } })
  })
  await page.route((url) => url.pathname === '/api/skills', (route) => route.fulfill({ json: { skills: SKILLS, tags: ['release', 'research', 'review', 'writing'] } }))
  await page.route((url) => url.pathname.startsWith('/api/skills/'), (route) => {
    const name = decodeURIComponent(new URL(route.request().url()).pathname.split('/')[3] || '')
    const row = SKILLS.find((s) => s.name === name)
    return row ? route.fulfill({ json: skillDetail(row) }) : route.fulfill({ status: 404, json: { detail: 'not found' } })
  })
  await page.route((url) => url.pathname === '/api/evals', (route) => route.fulfill({ json: { evals: EVALS, tags: ['release'] } }))
  await page.route((url) => url.pathname.startsWith('/api/evals/'), (route) => {
    const row = EVALS.find((one) => one.id === decodeURIComponent(new URL(route.request().url()).pathname.split('/')[3] || ''))
    return row ? route.fulfill({ json: row }) : route.fulfill({ status: 404, json: { detail: 'not found' } })
  })
  await page.route((url) => url.pathname === '/api/repository-bundles', (route) => route.fulfill({ json: { bundles: [] } }))
  // 엔진이 구성된 판(D648) - New agent 단추와 만들기 창은 이 판에서만 선다. 엔진 칸의 목록은 비어 있다
  await page.route('**/api/engine/status', (route) => route.fulfill({ json: { configured: true, reachable: true } }))
  await page.route('**/api/engine/agents', (route) => route.fulfill({ json: { revision: 'r1', agents: [] } }))
  await page.route((url) => url.pathname === '/api/engine/engines', (route) => route.fulfill({ json: {
    engine: { state: 'ready', code: null, message: null }, runningKnown: true, keepAwake: null, engines: [], agents: {} } }))
  await page.route((url) => url.pathname === '/api/automations/routines', (route) => route.fulfill({ json: { routines: ROUTINES } }))
  await page.route('**/api/hermes-import/status', (route) => route.fulfill({ json: { routines: [] } }))
  await page.route('**/api/memory/status', (route) => route.fulfill({ json: { available: true, semantic: 'semantic search is off', entries: MEMORIES.length, embeddings: EMBEDDINGS.status } }))
  await page.route('**/api/memory/search*', (route) => route.fulfill({ json: { mode: 'recent', results: MEMORIES } }))
  await page.route('**/api/settings/memory-embeddings', (route) => route.fulfill({ json: EMBEDDINGS }))
  await page.route('**/api/settings', (route) => (route.request().method() === 'GET'
    ? route.fulfill({ json: { features: { mcp: true, del: true }, design_assistant: { enabled: true }, theme } }) : route.fulfill({ json: {} })))
  await page.setViewportSize({ width: 1440, height: 900 })
  await openAgents(page)
  await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
  await expect(page.getByTestId('agent-hub-overview')).toBeVisible({ timeout: 15000 })
  await expect(page.locator('.agent-card')).toHaveCount(SPECIALIZED.length)
  await expect(page.getByTestId('team-row')).toHaveCount(TEAMS.length)
  await expect(page.getByTestId('personal-agent-card')).toHaveCount(CLOUD.length + 1)
}

async function shot(page, theme, name, options = {}) {
  await drawn(page)
  await page.mouse.move(1439, 899)
  await page.screenshot({ path: join(output, `${name}-${theme}.png`), animations: 'disabled', ...options })
}

test.use({ reducedMotion: 'reduce' })

for (const theme of ['light', 'dark']) {
  test(`Agent Hub, agent detail and team detail (${theme})`, async ({ page }) => {
    await open(page, theme)
    await shot(page, theme, '01-agent-hub', { fullPage: true })

    await openAgentCard(page, 'code-reviewer')
    await expect(page.getByTestId('agent-detail')).toBeVisible()
    await shot(page, theme, '02-agent-detail', { fullPage: true })

    await backToHub(page)
    await page.locator(`[data-testid="team-row"][data-team-id="${TEAMS[1].meta.id}"] [data-list-row-trigger]`).click()
    await expect(page.getByTestId('team-detail')).toBeVisible()
    await shot(page, theme, '03-team-detail', { fullPage: true })
  })

  test(`Agent Hub dialogs (${theme})`, async ({ page }) => {
    await open(page, theme)
    await page.getByTestId('agents-add').click()
    await expect(page.getByRole('dialog').first()).toBeVisible()
    await shot(page, theme, '04-new-agent-dialog')
    await page.keyboard.press('Escape')

    await page.getByTestId('agents-more').click()
    await page.getByTestId('agents-team-new').click()
    await expect(page.getByRole('dialog').first()).toBeVisible()
    await shot(page, theme, '05-new-team-dialog')
  })

  test(`Studio workflows and canvas (${theme})`, async ({ page }) => {
    await open(page, theme)
    const studio = await openStudio(page)
    await expect(studio).toHaveAttribute('data-mode', 'workflows')
    await expect(studio.getByTestId('workflow-row')).toHaveCount(TEAMS.length)
    await shot(page, theme, '06-studio-workflows')

    await studio.getByTestId('workflow-row').nth(1).click()
    await expect(studio.locator('.react-flow__node').first()).toBeVisible()
    await shot(page, theme, '07-studio-canvas')
    await studio.locator('.react-flow__node').first().click()
    await expect(page.getByTestId('inspector')).toBeVisible()
    await shot(page, theme, '08-studio-node-inspector')
  })

  test(`Studio skills and evals (${theme})`, async ({ page }) => {
    await open(page, theme)
    const studio = await openStudio(page)
    await studio.getByTestId('studio-view-skills').click()
    await expect(studio).toHaveAttribute('data-mode', 'skills')
    await expect(studio.getByText('Release notes').first()).toBeVisible()
    await shot(page, theme, '09-studio-skills')
    await studio.getByText('Release notes').first().click()
    await expect(studio.getByText('Summarize what changed for users.').first()).toBeVisible()
    await shot(page, theme, '10-studio-skill-detail')
    await studio.getByTestId('repository-view-evals').click()
    await expect(studio.getByTestId('eval-detail')).toContainText('Names every change a user can see')
    await shot(page, theme, '11-studio-evals')
    // Bundles 줄은 그 길이 열린 세션에만 선다 - 표본은 빈 목록이다
    const bundles = studio.getByTestId('repository-view-bundles')
    if (await bundles.count()) {
      await bundles.click()
      await shot(page, theme, '11b-studio-bundles')
    }
  })

  test(`Routines (${theme})`, async ({ page }) => {
    await open(page, theme)
    await routinesTab(page).click()
    const tab = page.getByTestId('automations-tab')
    await expect(tab.getByTestId('automation-row')).toHaveCount(ROUTINES.length)
    await shot(page, theme, '12-routines')
    await tab.getByTestId('automation-row').first().click()
    await expect(tab.getByTestId('routine-toggle')).toBeVisible()
    await shot(page, theme, '13-routine-open')
  })

  test(`Settings memory (${theme})`, async ({ page }) => {
    await open(page, theme)
    const section = await openSettingsMemory(page)
    await expect(section.getByTestId('settings-memory-launcher')).toBeVisible()
    await section.getByTestId('memory-open-search').click()
    await expect(page.getByTestId('memory-browser-modal').getByTestId('memory-card')).toHaveCount(MEMORIES.length)
    await shot(page, theme, '14-memory')
  })
}
