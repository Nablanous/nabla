// Agent Hub 상세의 지시 파일(D692) - 그 CLI 가 스스로 읽는 파일(읽기 전용)이 Advanced 맨 위에 선다. Nabla 의 글은 본문의 Instructions 칸이다(D724).
// 지시 파일 답은 이 파일이 지어 낸다(agentsTab.js 의 `instructions`) - 서버의 지시 파일 읽기 · 실제 홈 · CLI 는 없다. 밝은 판 · 어두운 판 둘 다 돈다.
// 격리 인스턴스에서 돌린다:
//   python scripts/browser_tests.py agent-instructions.spec.js
// 화면 사진은 NABLA_SHOTS 폴더가 있을 때만 그 폴더에 남긴다.
import { test, expect, noInstructions } from './nablaTest.js'
import { agentInstructions, openAdvanced, openAgents, stubAgentsTab } from './agentsTab.js'

const SHOTS = process.env.NABLA_SHOTS || ''
const CLAUDE = { id: 'claude', name: 'Claude Code', harness_id: 'claude', runtime: 'cli', source: 'user', engine: { command: 'claude' } }
const CODEX = { id: 'codex', name: 'Codex', harness_id: 'codex', runtime: 'cli', source: 'user', engine: { command: 'codex' } }
const API = { id: 'band-api', name: 'Band API', runtime: 'openai_compat', source: 'user', engine: { model_id: 'band-model' } }
const WORK = { id: 'claude-work', name: 'Claude Work', harness_id: 'claude', runtime: 'cli', source: 'user', engine: { command: 'claude' } }
const API_NOTE = "This agent has no instruction file. Nabla sends it a short line saying it runs on Nabla, followed by Nabla's prompt below."
const NETWORK = "It is in a network folder, so Nabla doesn't open it."
const HOME_WHEN = 'Also loaded when Claude Code works in a folder under your home folder.'
const ISOLATION = "In agent teams and runs, this agent starts in an isolated home that doesn't load these files. " +
  "Nabla gives it its own instructions instead, and Chat doesn't run it."

const LONG = Array.from({ length: 40 }, (_, i) => `- Rule ${i + 1}: keep answers short.`).join('\n')
const file = (label, path, text, extra = {}) => ({ label, path, exists: true, bytes: text?.length ?? 0, text, truncated: false, sharedWith: [],
  skippedFor: null, ignored: null, when: null, error: null, ...extra })
const absent = (label, path) => ({ label, path, exists: false, bytes: null, text: null, truncated: false, sharedWith: [], skippedFor: null,
  ignored: null, when: null, error: null })

const ANSWERS = {
  claude: agentInstructions('claude', { files: [
    file('User instructions', '~/.claude/CLAUDE.md', LONG, { bytes: 23191, sharedWith: [{ id: 'grok', name: 'Grok' }, { id: 'devin', name: 'Devin' },
      { id: 'opencode', name: 'OpenCode' }] }),
    absent('Rule', '~/.claude/rules/*.md'),
  ] }),
  codex: agentInstructions('codex', { name: 'Codex', family: 'codex', note: 'Codex also uses its own built-in prompt, which it does not show.', files: [
    file('Override instructions', '~/.codex/AGENTS.override.md', "Today's rules.\n"),
    file('User instructions', '~/.codex/AGENTS.md', null, { bytes: 24028, skippedFor: '~/.codex/AGENTS.override.md' }),
  ] }),
  'band-api': { agent_id: 'band-api', name: null, family: null, files: [], notShown: [], isolation: null, note: API_NOTE },
  'claude-work': agentInstructions('claude-work', { isolation: ISOLATION, files: [
    file('User instructions', '~/work-claude/CLAUDE.md', 'Work account.\n'),
    file('Rule', '~/work-claude/rules/api.md', 'Use the API style.\n', { when: 'Loaded only for matching files.' }),
    file('Home folder instructions', '~/.claude/CLAUDE.md', 'Home rules.\n', { when: HOME_WHEN }),
    file('Override instructions', '~/.codex/AGENTS.override.md', null, { bytes: 3, ignored: 'Codex skips it because it is empty.' }),
    { ...absent('Rule', '\\\\nas\\share\\rules/*.md'), exists: null, ignored: NETWORK },
  ], notShown: [{ path: '~/work-claude/rules', count: 37, exact: true }, { path: '~/team/rules', count: 1, exact: false }] }),
}

async function openHub(page, instructions = (id) => ANSWERS[id]) {
  await stubAgentsTab(page, { roster: [CLAUDE, CODEX, API, WORK], instructions })
  await openAgents(page)
}

async function openAgent(page, id, name) {
  await page.locator(`.agent-card[data-agent-id="${id}"]`).getByRole('button', { name }).click()
  await expect(page.getByRole('heading', { level: 1, name, exact: true })).toBeVisible()
  return openAdvanced(page)
}
const nablaBox = (page) => page.getByTestId('agent-system-prompt')

async function shot(page, name, target) {
  if (!SHOTS) return
  await target.scrollIntoViewIfNeeded()
  await target.screenshot({ path: `${SHOTS}/${name}.png` })
}

for (const scheme of ['light', 'dark']) {
  test.describe(`${scheme} theme`, () => {
    test.use({ colorScheme: scheme, viewport: { width: 1280, height: 1000 } })
    test.beforeEach(async ({ page }) => {
      await page.addInitScript((t) => { try { localStorage.setItem('nabla.theme', t) } catch { /* 막힌 저장소 */ } }, scheme)
      // 설정 파일의 판이 사본을 덮는다(lib/theme.js 의 `syncThemeFromSettings`) - 그 답의 theme 만 이 판으로 바꾼다
      await page.route('**/api/settings', async (route) => {
        if (route.request().method() !== 'GET') return route.fallback()
        const response = await route.fetch()
        let json = {}
        try { json = await response.json() } catch { json = {} }
        return route.fulfill({ response, json: { ...json, theme: scheme } })
      })
    })

    test('Claude Code shows the file its CLI reads, read-only, under Advanced', async ({ page }) => {
      await openHub(page)
      const section = await openAgent(page, 'claude', 'Claude Code')
      await expect(page.locator('html')).toHaveAttribute('data-theme', scheme)
      const rows = section.getByTestId('agent-instruction-file')
      await expect(rows).toHaveCount(1)
      const row = rows.first()
      await expect(row).toContainText('User instructions')
      await expect(row.getByTestId('agent-instruction-path')).toHaveText('~/.claude/CLAUDE.md')
      await expect(row.getByTestId('agent-instruction-size')).toHaveText('23 KB')
      await expect(row.getByTestId('agent-instruction-shared')).toHaveCount(0)               // 같이 읽는 에이전트는 적지 않는다
      await expect(row).not.toContainText('Also read by')
      await expect(row.getByRole('textbox')).toHaveCount(0)
      // 긴 글은 접힌 채 연다 - Show 가 고정폭 글을 펼친다
      const toggle = row.getByTestId('agent-instruction-toggle')
      await expect(toggle).toHaveText('Show')
      await expect(toggle).toHaveAttribute('aria-expanded', 'false')
      await expect(row.getByTestId('agent-instruction-text')).toHaveCount(0)
      await toggle.click()
      await expect(toggle).toHaveText('Hide')
      const text = row.getByTestId('agent-instruction-text')
      await expect(text).toContainText('- Rule 40: keep answers short.')
      expect(await text.evaluate((el) => getComputedStyle(el).fontFamily)).toMatch(/mono/i)
      // 글 바탕은 그 판의 코드 블록 바탕(`--color-field`)이다
      const field = await page.evaluate(() => {
        const probe = document.createElement('div')
        probe.style.background = 'var(--color-field)'
        document.body.appendChild(probe)
        const color = getComputedStyle(probe).backgroundColor
        probe.remove()
        return color
      })
      expect(await text.evaluate((el) => getComputedStyle(el).backgroundColor)).toBe(field)
      // 없는 후보 · CLI 의 내장 프롬프트 안내는 그리지 않는다 - 있는 파일만 선다
      await expect(section.getByTestId('agent-instructions-missing')).toHaveCount(0)
      await expect(section.getByTestId('agent-instructions-note')).toHaveCount(0)
      await expect(section).not.toContainText('Not present')
      await expect(section).not.toContainText('built-in prompt')
      await expect(nablaBox(page).getByRole('heading', { name: 'Instructions' })).toBeVisible()
      await expect(nablaBox(page).getByTestId('agent-system-prompt-input')).toHaveAttribute('placeholder', 'Add instructions for this agent')
      await expect(nablaBox(page).getByTestId('agent-instruction-file')).toHaveCount(0)
      await shot(page, `agent-instructions-claude-${scheme}`, section)
    })

    test('Codex shows only the override it reads, not the AGENTS.md it skips', async ({ page }) => {
      await openHub(page)
      const section = await openAgent(page, 'codex', 'Codex')
      const rows = section.getByTestId('agent-instruction-file')
      await expect(rows).toHaveCount(1)
      await expect(rows.first().getByTestId('agent-instruction-path')).toHaveText('~/.codex/AGENTS.override.md')
      // 짧은 글은 펼친 채 연다
      await expect(rows.first().getByTestId('agent-instruction-toggle')).toHaveAttribute('aria-expanded', 'true')
      await expect(rows.first().getByTestId('agent-instruction-text')).toHaveText("Today's rules.")
      await expect(section.getByTestId('agent-instructions-skipped')).toHaveCount(0)
      await expect(section).not.toContainText('Not read')
      await shot(page, `agent-instructions-codex-${scheme}`, section)
    })

    test('an API agent with no instruction file shows only the box Nabla adds', async ({ page }) => {
      await openHub(page)
      const section = await openAgent(page, 'band-api', 'Band API')
      await expect(nablaBox(page).getByTestId('agent-system-prompt-input')).toBeVisible()
      await expect(section.getByTestId('agent-instruction-file')).toHaveCount(0)
      await expect(section.getByTestId('agent-instructions-note')).toHaveCount(0)
      await expect(section).not.toContainText(API_NOTE)
      await shot(page, `agent-instructions-api-${scheme}`, section)
    })

    test('rows keep when a file loads in the tooltip and leave out what is not read, not shown or isolated', async ({ page }) => {
      await openHub(page)
      const section = await openAgent(page, 'claude-work', 'Claude Work')
      const rows = section.getByTestId('agent-instruction-file')
      await expect(rows).toHaveCount(3)
      await expect(section.getByTestId('agent-instruction-when')).toHaveCount(0)
      await expect(rows.nth(1).getByText('Rule', { exact: true })).toHaveAttribute('title', 'Loaded only for matching files.')
      await expect(rows.nth(2).getByText('Home folder instructions', { exact: true })).toHaveAttribute('title', HOME_WHEN)
      for (const id of ['agent-instructions-ignored', 'agent-instructions-missing', 'agent-instructions-not-shown', 'agent-instructions-isolation',
        'agent-instructions-inherited', 'agent-instructions-footer']) await expect(section.getByTestId(id)).toHaveCount(0)
      await expect(section).not.toContainText(NETWORK)
      await expect(section).not.toContainText(ISOLATION)
      await shot(page, `agent-instructions-rows-${scheme}`, section)
    })

    test('the text is a named, focusable region and a cut file says so while folded', async ({ page }) => {
      await openHub(page, (id) => (id === 'claude' ? agentInstructions('claude', { files: [
        file('User instructions', '~/.claude/CLAUDE.md', LONG, { bytes: 300 * 1024, truncated: true })] }) : ANSWERS[id]))
      const section = await openAgent(page, 'claude', 'Claude Code')
      const row = section.getByTestId('agent-instruction-file').first()
      await expect(row.getByTestId('agent-instruction-toggle')).toHaveAttribute('aria-expanded', 'false')
      await expect(row.getByTestId('agent-instruction-truncated')).toHaveText('Showing the first 256 KB.')
      await row.getByTestId('agent-instruction-toggle').click()
      const text = row.getByRole('region', { name: 'Text of ~/.claude/CLAUDE.md' })
      await expect(text).toHaveAttribute('tabindex', '0')
      await text.focus()
      await expect(text).toBeFocused()
      await expect(row.getByTestId('agent-instruction-truncated')).toHaveText('Showing the first 256 KB.')
    })

    test('a slow read of the instruction files does not hold up the page', async ({ page }) => {
      let release
      const held = new Promise((resolve) => { release = resolve })
      await openHub(page)
      await page.route('**/api/registry/roster/claude/instructions', async (route) => {
        await held
        await route.fulfill({ json: ANSWERS.claude })
      })
      const section = await openAgent(page, 'claude', 'Claude Code')
      await expect(section.getByTestId('agent-instructions-loading')).toBeVisible()
      await expect(nablaBox(page).getByTestId('agent-system-prompt-input')).toBeVisible()
      release()
      await expect(section.getByTestId('agent-instruction-file')).toHaveCount(1)
    })

    test('a spec that does not answer the instruction read gets the shared empty answer', async ({ page }) => {
      const response = await page.goto('/api/registry/roster/claude/instructions')
      expect(await response.json()).toEqual(noInstructions('claude'))
    })

    test('a failed read says so, keeps Nabla\'s box, and Retry reads again', async ({ page }) => {
      // 개발 판의 StrictMode 는 처음 읽기를 두 번 한다 - 몇 번째 읽기인지가 아니라 Retry 전까지 실패한다
      let failing = true
      await openHub(page, (id) => (failing ? { status: 500, json: { detail: 'disk is busy' } } : ANSWERS[id]))
      const section = await openAgent(page, 'claude', 'Claude Code')
      const error = section.getByTestId('agent-instructions-error')
      await expect(error).toContainText("Couldn't read the instruction files")
      await expect(nablaBox(page).getByTestId('agent-system-prompt-input')).toBeVisible()
      failing = false
      await error.getByRole('button', { name: 'Retry' }).click()
      await expect(section.getByTestId('agent-instruction-file')).toHaveCount(1)
      await expect(section.getByTestId('agent-instructions-error')).toHaveCount(0)
    })
  })
}
