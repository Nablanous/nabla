// Inbox 를 열기 전에도 세는 결정(lib/waitingDecisions.js · liveData.useWaitingDecisions)과, 멤버의 판에서 지어진 거절을 주인의 판이 잊는 일(liveData 의 거름 구독).
// 셈은 순수 함수로, 읽기는 진짜 저장소를 가짜 서버 위의 작은 화면에 올려 잰다.
import assert from 'node:assert/strict'
import path from 'node:path'
import test, { after, before, describe } from 'node:test'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
import { chromium } from 'playwright'
import { decisionCount } from '../../src/lib/waitingDecisions.js'

const FRONTEND_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const source = (file) => JSON.stringify(path.join(FRONTEND_DIR, 'src', file))
const ORIGIN = 'http://harness.test'

const COST = { approval_id: 'spa_1', scope: 'chat_session', state: 'pending' }
const HARD_STOP = { id: 'hsa_1', binding: 'b1', state: 'pending', subject: { kind: 'pr' } }
const BASELINE = { id: 'vba_1', binding: 'b2', state: 'pending', old_baseline_hash: 'old', new_baseline_hash: 'new' }
const WAKE = { kind: 'host', connection: 'hermes-wake', host: 'hooks.example.com' }
const HANDOFF = { id: 'ahr_1', status: 'proposed' }

describe('decisions that only the Inbox shows', () => {
  test('one card of each kind counts once', () => {
    assert.equal(decisionCount({}), 0)
    assert.equal(decisionCount(), 0)
    assert.equal(decisionCount({ approvals: [COST], hardStops: [HARD_STOP], baselines: [BASELINE], wakes: [WAKE], takeovers: { alerts: [], proposals: [HANDOFF] } }), 5)
  })

  test('what no card asks the person about is not counted', () => {
    assert.equal(decisionCount({
      approvals: [{ ...COST, scope: 'task' }, { ...COST, scope: 'diagnostic' }, { ...COST, state: 'approved' }],       // Task 의 비용은 시작 전 Task 로 이미 센다
      hardStops: [{ ...HARD_STOP, state: 'approved' }, { ...HARD_STOP, binding: '' }],
      baselines: [{ ...BASELINE, state: 'rejected' }],
      wakes: [{ kind: 'suspended', connection: 'hermes-wake', destination: 'subscription' }],
      takeovers: { alerts: [], proposals: [{ ...HANDOFF, status: 'accepted' }] },
    }), 0)
  })
})

let bundle = ''
let browser = null

before(async () => {
  const entry = [
    "import React from 'react'",
    "import { createRoot } from 'react-dom/client'",
    `import { refreshInbox, useLiveRunHandoffs, useWaitingDecisions } from ${source('lib/liveData.js')}`,
    `import { setRouteGate } from ${source('lib/routeGate.js')}`,
    'function Counts() {',
    '  const decisions = useWaitingDecisions(true)',
    '  const handoffs = useLiveRunHandoffs(true)',
    '  window.__SEEN__ = { decisions, handoffs: handoffs.rows.length, closed: handoffs.missing }',
    '  return null',
    '}',
    'window.__T__ = {',
    "  member: () => setRouteGate({ refusal: () => 'This needs the owner of this computer' }),",
    '  owner: () => setRouteGate(null),',
    '  cycle: () => refreshInbox(),',
    '  mount: () => createRoot(document.getElementById("root")).render(React.createElement(Counts)),',
    '}',
  ].join('\n')
  const built = await build({
    stdin: { contents: entry, resolveDir: FRONTEND_DIR, loader: 'jsx' },
    bundle: true, write: false, format: 'iife', platform: 'browser', jsx: 'automatic', outdir: 'out',
    loader: { '.css': 'empty', '.svg': 'dataurl', '.png': 'dataurl', '.woff2': 'empty', '.woff': 'empty', '.ttf': 'empty' },
    define: { 'import.meta.glob': 'emptyGlob', 'import.meta.env': '{}', 'process.env.NODE_ENV': '"production"' },
    banner: { js: 'const emptyGlob = () => ({});' },
    nodePaths: [path.join(FRONTEND_DIR, 'node_modules')],
  })
  bundle = built.outputFiles.find((file) => file.path.endsWith('.js')).text
  browser = await chromium.launch({ headless: true })
})

after(async () => { if (browser) await browser.close() })

async function open(t) {
  const page = await browser.newPage()
  t.after(() => page.close())
  const asked = {}
  const answers = {
    '/api/spend/approvals': { approvals: [COST], daily: null, policy: null },
    '/api/hard-stop-approvals': [HARD_STOP],
    '/api/verification-baseline-approvals': [BASELINE],
    '/api/pa-wake': { connections: [], alerts: [WAKE], events: [] },
    '/api/handoffs/silence': { alerts: [], threshold_seconds: 900, enabled: true },
    '/api/handoffs': { handoffs: [HANDOFF] },
    '/api/agent-handoffs': { handoffs: [{ id: 'h1', status: 'requested' }] },
  }
  await page.clock.install()
  await page.route(`${ORIGIN}/**`, (route) => {
    const { pathname } = new URL(route.request().url())
    if (pathname === '/') return route.fulfill({ contentType: 'text/html', body: '<!doctype html><div id="root"></div>' })
    asked[pathname] = (asked[pathname] || 0) + 1
    return route.fulfill(answers[pathname] ? { json: answers[pathname] } : { status: 404, json: { detail: 'Not stubbed' } })
  })
  await page.goto(`${ORIGIN}/`)
  await page.addScriptTag({ content: bundle })
  const until = (want) => page.waitForFunction((text) => {
    const seen = window.__SEEN__ || {}
    return Object.entries(JSON.parse(text)).every(([key, value]) => seen[key] === value)
  }, JSON.stringify(want), { timeout: 8_000 })
  return { page, asked, answers, until, run: (name) => page.evaluate((key) => { window.__T__[key]() }, name) }
}

describe('reading them while the Inbox is closed', () => {
  test('all five are counted when the app opens and again every 30 seconds', async (t) => {
    const { page, asked, answers, until, run } = await open(t)
    await run('mount')
    await until({ decisions: 5 })
    assert.equal(asked['/api/hard-stop-approvals'], 1)
    answers['/api/hard-stop-approvals'] = []
    await page.clock.runFor(29_000)
    assert.equal(asked['/api/hard-stop-approvals'], 1)                                   // 3초 활동 주기에 얹지 않는다
    await page.clock.runFor(2_000)
    await until({ decisions: 4 })
    assert.equal(asked['/api/hard-stop-approvals'], 2)
  })

  test("the owner's turn asks again for what was closed to a member before them", async (t) => {
    const { page, asked, until, run } = await open(t)
    await run('member')
    await run('mount')
    await until({ decisions: 0, handoffs: 0, closed: true })
    assert.deepEqual(asked, {})                                                         // 닫힌 길은 서버로 가지 않는다
    await run('owner')
    await run('cycle')
    await until({ handoffs: 1, closed: false })
    await page.clock.runFor(31_000)
    await until({ decisions: 5 })
  })
})
