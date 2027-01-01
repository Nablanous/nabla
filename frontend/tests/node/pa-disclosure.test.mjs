// Frontend regression tests for D755 and D763:
// 1. ReportDetail renders server-stamped `execution` and `report_line` even when `report.body` omits them.
// 2. Settings › Connection keys keeps "Before starting work" with `PUT /api/connections/{id}/permission-tier`.
import assert from 'node:assert/strict'
import path from 'node:path'
import test, { after, before, describe } from 'node:test'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
import { chromium } from 'playwright'

const FRONTEND_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const source = (file) => JSON.stringify(path.join(FRONTEND_DIR, 'src', file))
const ORIGIN = 'http://harness.test'

let bundle = ''
let browser = null

before(async () => {
  const entry = [
    "import React from 'react'",
    "import { createRoot } from 'react-dom/client'",
    `import ReportDetail from ${source('components/inbox/ReportDetail.jsx')}`,
    `import ConnectionKeys from ${source('features/connections/ConnectionKeys.jsx')}`,
    'let root = null',
    'const getRoot = () => { if (!root) root = createRoot(document.getElementById("root")); return root }',
    'window.__T__ = {',
    '  mountReport(report) {',
    '    getRoot().render(React.createElement(ReportDetail, {',
    '      report,',
    '      agent: { id: "grok-bot", name: "Grok Bot", duties: [{ id: "daily", title: "Daily brief" }] },',
    '      tasks: [],',
    '      onChanged: () => {},',
    '      onPreview: () => {},',
    '      onOpenRun: () => {},',
    '    }))',
    '  },',
    '  mountConnectionKeys() {',
    '    getRoot().render(React.createElement(ConnectionKeys, { askConfirm: async () => true }))',
    '  },',
    '}',
  ].join('\n')
  const built = await build({
    stdin: { contents: entry, resolveDir: FRONTEND_DIR, loader: 'jsx' },
    bundle: true,
    write: false,
    format: 'iife',
    platform: 'browser',
    jsx: 'automatic',
    outdir: 'out',
    external: ['@nabla-engine/web/native'],             // Chat's runtime: the report only knows how to open it (`Open chat`), and nothing here presses that
    loader: { '.css': 'empty', '.svg': 'dataurl', '.png': 'dataurl', '.woff2': 'empty', '.woff': 'empty', '.ttf': 'empty' },
    define: { 'import.meta.glob': 'emptyGlob', 'import.meta.env': '{}', 'process.env.NODE_ENV': '"production"' },
    banner: { js: 'const emptyGlob = () => ({});' },
    nodePaths: [path.join(FRONTEND_DIR, 'node_modules')],
  })
  bundle = built.outputFiles.find((file) => file.path.endsWith('.js')).text
  browser = await chromium.launch({ headless: true })
})

after(async () => { if (browser) await browser.close() })

describe('PA execution disclosure and the setting for asking first', () => {
  test('ReportDetail renders server-stamped execution and report_line when report.body omits them', async (t) => {
    const page = await browser.newPage()
    t.after(() => page.close())
    await page.route(`${ORIGIN}/**`, (route) => {
      const url = new URL(route.request().url())
      if (url.pathname === '/') return route.fulfill({ contentType: 'text/html', body: '<!doctype html><div id="root"></div>' })
      if (url.pathname === '/api/registry') return route.fulfill({ json: { roster: [], models: [] } })
      return route.fulfill({ json: {} })
    })
    await page.goto(`${ORIGIN}/`)
    await page.addScriptTag({ content: bundle })

    await page.evaluate(() => {
      window.__T__.mountReport({
        id: 'rpt_' + 'a'.repeat(32),
        title: 'Morning summary',
        personal_agent: 'grok-bot',
        sender: { id: 'personal:grok-bot', name: 'Grok Bot' },
        duty: 'daily',
        received_at: '2026-12-16T00:00:00Z',
        state: 'unread',
        body: 'Everything looks healthy today.',
        links: [],
        suggested_tasks: [],
        notes: [],
        execution: {
          agent: 'team:review (claude, codex)',
          model: 'claude-opus-5-5, gpt-5.1-codex',
          effort: 'medium, high',
          nodes: [
            { node: 'plan', agent: 'claude', model: 'claude-opus-5-5', effort: 'medium' },
            { node: 'code', agent: 'codex', model: 'gpt-5.1-codex', effort: 'high' },
          ],
          truncated: true,
          total_nodes: 25,
        },
        report_line: 'Nabla execution: agent=team:review (claude, codex), model=claude-opus-5-5, gpt-5.1-codex, effort=medium, high (truncated; 25 nodes total)',
      })
    })

    await page.getByTestId('report-execution-disclosure').waitFor()
    assert.equal(await page.getByTestId('report-execution-agent').textContent(), 'team:review (claude, codex)')
    assert.equal(await page.getByTestId('report-execution-model').textContent(), 'claude-opus-5-5, gpt-5.1-codex')
    assert.equal(await page.getByTestId('report-execution-effort').textContent(), 'medium, high')
    assert.match(await page.getByTestId('report-execution-nodes').textContent(), /plan: claude/)
    assert.match(await page.getByTestId('report-execution-truncated').textContent(), /Showing 2 of 25 nodes/)
    assert.match(await page.getByTestId('report-execution-line').textContent(), /Nabla execution:/)

    // Unlinked report without execution omits the disclosure card
    await page.evaluate(() => {
      window.__T__.mountReport({
        id: 'rpt_' + 'b'.repeat(32),
        title: 'Plain note',
        personal_agent: 'grok-bot',
        sender: { id: 'personal:grok-bot', name: 'Grok Bot' },
        duty: 'daily',
        received_at: '2026-12-16T00:05:00Z',
        state: 'unread',
        body: 'Plain status update with no Nabla run.',
        links: [],
        suggested_tasks: [],
        notes: [],
      })
    })
    await page.waitForFunction(() => !document.querySelector('[data-testid="report-execution-disclosure"]'))
    assert.equal(await page.getByTestId('report-execution-disclosure').count(), 0)
  })

  test('ConnectionKeys saves "Don\'t ask" with PUT /api/connections/{id}/permission-tier', async (t) => {
    const page = await browser.newPage()
    t.after(() => page.close())
    const calls = []
    let connDoc = {
      id: 'grok-bot',
      kind: 'personal',
      service: 'grok-bot',
      tenant: 'owner',
      can: { report: true, chat_operate: true },
      allow: { agents: ['codex'], max_permission: 'plan' },
    }
    await page.route(`${ORIGIN}/**`, async (route) => {
      const req = route.request()
      const url = new URL(req.url())
      if (url.pathname === '/') return route.fulfill({ contentType: 'text/html', body: '<!doctype html><div id="root"></div>' })
      if (url.pathname === '/api/connections' && req.method() === 'GET') {
        return route.fulfill({ json: { connections: [connDoc], remote_mcp: { configured: false } } })
      }
      if (url.pathname === '/api/connections/grok-bot/key' && req.method() === 'GET') {
        return route.fulfill({ json: { key: { issued_at: '2026-12-16T00:00:00Z' } } })
      }
      if (url.pathname === '/api/connections/grok-bot/permission-tier' && req.method() === 'PUT') {
        const body = JSON.parse(req.postData() || '{}')
        calls.push(body)
        connDoc = { ...connDoc, permission_tier: body.permission_tier, full_access_scope: { work: 'all' } }
        return route.fulfill({ json: connDoc })
      }
      return route.fulfill({ json: {} })
    })

    await page.goto(`${ORIGIN}/`)
    await page.addScriptTag({ content: bundle })
    await page.evaluate(() => window.__T__.mountConnectionKeys())

    await page.getByTestId('connection-name').click()                    // 접힌 줄을 편다(D769)
    const mode = page.getByTestId('start-mode')
    await mode.waitFor()
    assert.equal(await mode.inputValue(), 'supervised_strict')
    assert.deepEqual(await mode.locator('option').allTextContents(), ['Ask first', "Don't ask"])
    await mode.selectOption('full_access')
    await page.waitForFunction(() => {
      const el = document.querySelector('[data-testid="start-mode"]')
      return el?.value === 'full_access' && !el.disabled
    })
    assert.deepEqual(calls, [{ permission_tier: 'full_access', full_access_hours: null }])
  })
})
