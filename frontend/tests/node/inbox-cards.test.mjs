// 전체 화면 Inbox 가 알리는 승인 카드의 id(tabs/Inbox.jsx 의 `onApprovalsShown` - 앱의 시작 승인 창이 이 일들을 건너뛴다) - 실제 화면과 읽기 저장소를 가짜 서버 위에 올려 잰다.
import assert from 'node:assert/strict'
import path from 'node:path'
import test, { after, before, describe } from 'node:test'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
import { chromium } from 'playwright'

const FRONTEND_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const source = (file) => JSON.stringify(path.join(FRONTEND_DIR, 'src', file))
const ORIGIN = 'http://harness.test'
const ID = 'task_' + '2'.repeat(32)

let bundle = ''
let browser = null

before(async () => {
  const entry = [
    "import React from 'react'",
    "import { createRoot } from 'react-dom/client'",
    `import Inbox from ${source('tabs/Inbox.jsx')}`,
    `import { refreshInbox } from ${source('lib/liveData.js')}`,
    'const shown = (ids) => window.__SHOWN__.push([...ids])',
    'window.__T__ = {',
    '  refresh: () => refreshInbox(true).catch(() => {}),',
    '  mount() {',
    '    createRoot(document.getElementById("root")).render(React.createElement(Inbox, { active: true, onSelect: () => {}, onApprovalsShown: shown }))',
    '  },',
    '}',
  ].join('\n')
  const built = await build({
    stdin: { contents: entry, resolveDir: FRONTEND_DIR, loader: 'jsx' },
    bundle: true, write: false, format: 'iife', platform: 'browser', jsx: 'automatic', outdir: 'out',
    external: ['@nabla-engine/web/native'],             // Chat 의 런타임이다. `Open chat` 이 부를 줄만 알고 이 시험은 누르지 않는다
    loader: { '.css': 'empty', '.svg': 'dataurl', '.png': 'dataurl', '.woff2': 'empty', '.woff': 'empty', '.ttf': 'empty' },
    define: { 'import.meta.glob': 'emptyGlob', 'import.meta.env': '{}', 'process.env.NODE_ENV': '"production"' },
    banner: { js: 'const emptyGlob = () => ({});' },
    nodePaths: [path.join(FRONTEND_DIR, 'node_modules')],
  })
  bundle = built.outputFiles.find((file) => file.path.endsWith('.js')).text
  browser = await chromium.launch({ headless: true })
})

after(async () => { if (browser) await browser.close() })

describe('Inbox approval cards on screen', () => {
  test('a failed list read withdraws the reported ids while the old card stays drawn, and a good read reports them again', async (t) => {
    const page = await browser.newPage()
    t.after(() => page.close())
    let listDown = false
    const request = {
      id: ID, connection: 'grok-bot-test', service: 'grok-bot', status: 'requested', source: { kind: 'run_request' }, assignee: { team_id: 'leads' },
      permission: 'plan', brief: { task: 'Check the leads', context: '', completion_criteria: [] }, approval: { state: 'pending' }, runs: [],
      created_at: '2026-11-27T01:00:00Z', updated_at: '2026-11-27T01:00:00Z', expires_at: '2099-01-01T00:00:00Z',
    }
    await page.route(`${ORIGIN}/**`, (route) => {
      const url = new URL(route.request().url())
      if (url.pathname === '/') return route.fulfill({ contentType: 'text/html', body: '<!doctype html><div id="root"></div>' })
      if (url.pathname === '/api/tasks' && url.searchParams.get('source') === 'run_request') {
        return route.fulfill(listDown ? { status: 503, json: { detail: 'Lists are down' } } : { json: { tasks: [request], total: 1, run_requests: 1 } })
      }
      const body = {
        '/api/tasks': { tasks: [], total: 0, run_requests: 0 },
        '/api/inbox/reports': { reports: [], total: 0 },
        '/api/inbox/tasks': { tasks: [], total: 0 },
        '/api/inbox/overdue': { overdue: [] },
        '/api/personal-agents': { personal_agents: [] },
      }[url.pathname]
      return route.fulfill(body ? { json: body } : { status: 404, json: { detail: 'Not stubbed' } })
    })
    await page.goto(`${ORIGIN}/`)
    await page.addScriptTag({ content: bundle })
    await page.evaluate(() => { window.__SHOWN__ = []; window.__T__.mount() })
    const last = () => page.evaluate(() => window.__SHOWN__.at(-1) ?? null)
    const until = (ids) => page.waitForFunction((want) => JSON.stringify(window.__SHOWN__.at(-1) ?? null) === want, JSON.stringify(ids), { timeout: 8_000 })

    await until([ID])
    listDown = true
    await page.evaluate(() => window.__T__.refresh())
    await page.getByTestId('inbox-error').waitFor()
    await until([])
    assert.equal(await page.getByTestId('need-row').count(), 1)                    // 앞서 읽은 줄과 카드는 그려진 채다
    assert.deepEqual(await last(), [])

    listDown = false
    await page.evaluate(() => window.__T__.refresh())
    await until([ID])
  })
})
