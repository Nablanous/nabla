// Chat 화면의 그림 - 설명서의 `docs/assets/chat-*.png` 가 여기서 나온다. 엔진의 화면은 지은 앱에 든 진짜이고 소켓의 답만 `chatEngineFixture.js` 가 짓는다.
// 켤 때만 돈다: NABLA_CHAT_SCREENSHOTS=<폴더>.   python scripts/browser_tests.py chat-capture.spec.js --pictures <폴더>
import { test, expect } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { stubApps } from './apps-fixtures.js'
import { engineAgent, provider, stubChatEngine, thread } from './chatEngineFixture.js'
import { drawn } from './pictures.js'
import { serve, world } from './roomFixture.js'

const folder = process.env.NABLA_CHAT_SCREENSHOTS
test.skip(!folder, 'Only captures when NABLA_CHAT_SCREENSHOTS names a folder')
test.use({ viewport: { width: 1440, height: 900 } })

const CLAUDE = { instanceId: 'claudeAgent', model: 'claude-opus-5-6' }
const CODEX = { instanceId: 'codex', model: 'gpt-6.3-astra' }
const PROVIDERS = [
  provider('claudeAgent', 'claudeAgent', 'Claude Code', [['claude-opus-5-6', 'Opus 5.6'], ['claude-sonnet-5-6', 'Sonnet 5.6'], ['claude-haiku-5-5', 'Haiku 5.5']]),
  provider('codex', 'codex', 'Codex', [['gpt-6.3-astra', 'GPT-6.3 Astra'], ['gpt-6.2-sol', 'GPT-6.2 Sol']]),
]
const AGENTS = [
  engineAgent('code_reviewer', 'Code Reviewer', { driver: 'codex', model: 'gpt-6.3-astra', description: 'Reads a change and says what is risky' }),
  engineAgent('release_writer', 'Release Writer', { model: 'claude-sonnet-5-6', description: 'Turns merged work into release notes' }),
]
const ANSWER = `People landed on the home page because the login form dropped the address they came from.

- \`login.ts\` now keeps that address and checks that it belongs to this site.
- After signing in, people go back to the page they asked for.
- I added two tests: one for a normal page and one for an outside address. All 48 tests pass.`
const THREADS = () => [
  thread('t-login', 'Fix the login redirect', {
    model: CLAUDE, minutes: 2,
    turns: [{
      ask: 'After signing in, people land on the home page instead of the page they asked for. Can you fix it?',
      steps: [
        { type: 'command_execution', input: 'rg "redirect" src/auth', output: 'src/auth/login.ts:41: redirect("/")', exitCode: 0 },
        { type: 'file_change', fileName: 'src/auth/login.ts', additions: 14, deletions: 3 },
        { type: 'file_change', fileName: 'tests/login.test.ts', additions: 32, deletions: 0 },
        { type: 'command_execution', input: 'npm test', output: '48 passed', exitCode: 0 },
      ],
      answer: ANSWER, seconds: 134,
    }, {
      ask: 'Good. Does it also work when the session has expired?',
      steps: [
        { type: 'command_execution', input: 'rg "expired" src/auth', output: 'src/auth/session.ts:18: showLogin("expired")', exitCode: 0 },
        { type: 'file_change', fileName: 'tests/login.test.ts', additions: 12, deletions: 0 },
        { type: 'command_execution', input: 'npm test', output: '49 passed', exitCode: 0 },
      ],
      answer: 'Yes. An expired session opens the same login form, so it keeps the address too. I added a test for it, and all 49 tests pass.',
    }],
  }),
  thread('t-tests', 'Add tests for the billing page', {
    model: CODEX, minutes: 3, turns: [{ ask: 'Add tests for the billing page' }],
    over: { status: 'waiting', pendingRuntimeRequest: { id: 'request-tests', kind: 'command', createdAt: new Date(Date.now() - 3 * 60_000).toISOString() } },
  }),
  thread('t-notes', 'Write the release notes', { model: CLAUDE, minutes: 95, turns: [{ ask: 'Write the release notes', answer: 'Done.' }] }),
  thread('t-deploy', 'Explain the deploy script', { model: CODEX, minutes: 240, turns: [{ ask: 'Explain the deploy script', answer: 'It builds and uploads.' }] }),
]

/** 에이전트가 이 PC 의 앱을 쓰겠다고 묻는 대화 - 일하는 중이라 멈춤 단추가 선다 */
const ORDERS = () => {
  const made = thread('t-orders', 'Enter the phone orders', {
    model: CLAUDE, minutes: 0,
    turns: [{
      ask: 'Enter the four orders from orders.csv in Order Desk.',
      steps: [{ type: 'command_execution', input: 'cat orders.csv', output: 'customer,item,count', exitCode: 0 }], seconds: 6,
    }],
  })
  const run = { ...made.runs[0], status: 'running', completedAt: null }
  return { ...made, runs: [run], shell: { ...made.shell, status: 'running', activeRunId: run.id } }
}
const ASKS_FOR_APP = { live: { 'nabla.subscribeComputerUse': () => [{
  driver: { status: 'ready', version: '1.0.0' },
  requests: [{ id: 'app-orders', threadId: 't-orders', app: { id: 'orderdesk.exe', name: 'Order Desk' }, createdAt: new Date().toISOString() }],
}] } }

/** 에이전트를 만들어 달라는 말에 온 카드 - 일의 단계마다 무엇이 맡는지 보이고, 이 PC 에 없는 도구에는 설치 단추가 선다 */
const how = (name, title) => ({ name, title, icon: 'terminal', description: title, whenToUse: 'When the job needs it.', task: 'Do this part of the job.', procedure: '1. Do it.', checks: 'It is done.', tools: 'shell' })
const part = (id, kind, title, step, reason) => ({ id, kind, mode: kind === 'app' ? 'attach' : 'create', title, description: step, icon: kind === 'app' ? id : 'terminal', step, reason })
const SHORTS = {
  id: 'shorts_editor', name: 'Shorts Editor', description: 'Cuts long videos into vertical shorts with captions and music.',
  instructions: 'You turn long videos into vertical shorts.', access: 'edits', model: 'claude-opus-5-6', effort: 'medium',
  newSkills: [how('use_ffmpeg', 'Using FFmpeg'), how('use_blender', 'Using Blender'), how('caption_style', 'Caption style')],
  items: [
    part('notion', 'app', 'Notion', 'Read the script', 'You mentioned it'),
    part('use_ffmpeg', 'skill', 'Using FFmpeg', 'Cut the video', 'Covers editing video'),
    part('use_blender', 'skill', 'Using Blender', 'Build the 3D scene', 'Covers 3D scenes'),
    part('caption_style', 'skill', 'Caption style', 'Write the captions', 'Same steps every time'),
  ],
}
const MAKES_AGENT = () => thread('t-make', 'Shorts Editor', {
  model: CLAUDE, minutes: 1,
  turns: [{
    ask: 'Make me an agent that turns my long videos into shorts with a 3D opening. My scripts are in Notion.',
    steps: [{ type: 'dynamic_tool', toolName: 'mcp__nabla-engine__nabla_build_agent', input: { agents: [SHORTS] }, output: { shown: true } }], seconds: 40,
  }],
})
/** 카드가 읽는 것 - 명부와 모델은 시험 서버의 것이고, 앱과 도구가 이 PC 에 있는지는 지어낸다 */
async function readyForAgent(page) {
  await page.route((url) => /^\/api\/(registry|agents|settings\/api-keys|skills)/.test(url.pathname), (route) => route.continue())
  await page.route((url) => /^\/api\/agents\/[^/]+\/status$/.test(url.pathname), (route) => route.fulfill({ json: { installed: true, logged_in: true, state: 'ready' } }))
  await page.route((url) => url.pathname === '/api/engine/expert-tools', (route) => route.fulfill({ json: {
    tools: new URL(route.request().url()).searchParams.getAll('id').map((id) => ({ id, here: id !== 'use_blender', get: '`winget install --id Example -e`' })),
  } }))
  await stubApps(page, { agents: [] })
}

/** `Continue offline` 로 들어온 창처럼 계정 없이 Chat 을 연다 */
async function openChat(page, theme, { more = [], settings, answers, ready } = {}) {
  await serve(page, world({ theme, access: { authenticated: true, via: 'session' } }))
  await ready?.(page)
  await stubChatEngine(page, { threads: [...more, ...THREADS()], providers: PROVIDERS, agents: AGENTS, settings, answers })
  await page.goto('/')
  await expect(page.getByTestId('runtime-chat')).toHaveAttribute('data-view', 'ready', { timeout: 20_000 })
}

const composer = (page) => page.getByTestId('runtime-chat')
async function newThread(page) {
  await page.getByRole('button', { name: /^New thread/ }).first().click()
  await expect(composer(page).getByRole('button', { name: /^Permissions/ })).toBeVisible()
}
const SCENES = {
  conversation: async (page) => {
    await page.getByText('Fix the login redirect', { exact: true }).first().click()
    await expect(page.getByText('all 49 tests pass')).toBeVisible()
  },
  new: newThread,
  permissions: async (page) => {
    await newThread(page)
    await composer(page).getByRole('button', { name: /^Permissions/ }).click()
    await expect(page.getByText('Allow commands and edits without prompts.').last()).toBeVisible()
  },
  model: async (page) => {
    await newThread(page)
    await composer(page).getByRole('button', { name: /Opus 5\.6/ }).last().click()
    await expect(page.getByPlaceholder('Search models...')).toBeVisible()
  },
  app: async (page) => {
    await page.getByText('Enter the phone orders', { exact: true }).first().click()
    await expect(page.getByText('Use Order Desk?')).toBeVisible()
  },
  agent: async (page) => {
    await page.getByText('Shorts Editor', { exact: true }).first().click()
    const card = page.locator('[data-nabla-build]')
    await expect(card.getByText('Auto-accept edits', { exact: true })).toBeVisible()
    await expect(card.getByText('Install', { exact: true })).toBeVisible()
    await expect(card.getByRole('button', { name: 'Create', exact: true })).toBeEnabled()
  },
}
const OPENED_WITH = {
  app: () => ({ more: [ORDERS()], settings: { enableAgentComputerAccess: true }, answers: ASKS_FOR_APP }),
  agent: () => ({ more: [MAKES_AGENT()], ready: readyForAgent }),
}
for (const theme of ['light', 'dark']) {
  for (const [name, go] of Object.entries(SCENES)) {
    test(`capture Chat ${name} ${theme}`, async ({ page }) => {
      await openChat(page, theme, OPENED_WITH[name]?.())
      await go(page)
      await drawn(page)
      mkdirSync(folder, { recursive: true })
      await page.screenshot({ path: join(folder, `chat-${name}-${theme}.png`), animations: 'disabled' })
    })
  }
}
