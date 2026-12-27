// 런타임이 뜨는 중에 걸어 둔 Inbox · Tasks 청(features/engine-chat/chatViews.js 의 `useQueuedView`) - 실제 저장소와 훅을 브라우저에 올리고 시계를 손으로 돌려 잰다.
import assert from 'node:assert/strict'
import path from 'node:path'
import test, { after, before, describe } from 'node:test'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
import { chromium } from 'playwright'

const FRONTEND_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const module = (file) => JSON.stringify(path.join(FRONTEND_DIR, 'src/features/engine-chat', file))

let bundle = ''
let browser = null

before(async () => {
  const entry = [
    "import React from 'react'",
    "import { createRoot } from 'react-dom/client'",
    `import * as views from ${module('chatViews.js')}`,
    `import * as requests from ${module('openRequest.js')}`,
    'let root = null',
    'let props = { chatVisible: true }',
    'function Harness({ chatVisible }) {',
    '  window.__QUEUE__ = views.useQueuedView(chatVisible, (view, pick) => window.__FALLBACKS__.push([view, pick ?? null]),',
    '    (view, pick) => window.__ARRIVED__.push([view, pick ?? null]))',
    '  return null',
    '}',
    'window.__T__ = {',
    '  views,',
    '  requests,',
    '  render(next = {}) {',
    '    props = { ...props, ...next }',
    '    root ||= createRoot(document.getElementById("root"))',
    '    root.render(React.createElement(Harness, props))',
    '  },',
    '}',
  ].join('\n')
  const built = await build({
    stdin: { contents: entry, resolveDir: FRONTEND_DIR, loader: 'jsx' },
    bundle: true, write: false, format: 'iife', platform: 'browser', jsx: 'automatic',
    nodePaths: [path.join(FRONTEND_DIR, 'node_modules')],
  })
  bundle = built.outputFiles[0].text
  browser = await chromium.launch({ headless: true })
})

after(async () => { if (browser) await browser.close() })

/** Chat 의 런타임이 뜨는 중인 판에서 Inbox 를 청한 상태로 연다 - `before` 는 청하기 앞의 일이다 */
async function openQueued(t, view = 'inbox', pick = null, before = () => {}) {
  const page = await browser.newPage()
  t.after(() => page.close())
  // 실행기 부하가 100ms 경계 검사에 섞이지 않게 렌더 전에 시계를 멈춘다.
  await page.clock.install({ time: new Date('2026-01-01T00:00:00Z') })
  await page.clock.pauseAt(new Date('2026-01-01T00:01:00Z'))
  await page.setContent('<!doctype html><div id="root"></div>')
  await page.addScriptTag({ content: bundle })
  // React 의 렌더 · 효과(MessageChannel)가 끝나기를 기다린다 - 가짜 시계가 아닌 길이다
  const settle = () => page.evaluate(async () => {
    for (let i = 0; i < 4; i += 1) {
      await new Promise((resolve) => { const c = new MessageChannel(); c.port1.onmessage = resolve; c.port2.postMessage(0) })
    }
  })
  const run = async (script, arg) => { await page.evaluate(script, arg); await settle() }
  await run(() => { window.__FALLBACKS__ = []; window.__ARRIVED__ = []; window.__T__.views.setEngineBooting(true); window.__T__.render() })
  await run(before)
  await run(([target, item]) => window.__QUEUE__(target, item), [view, pick])
  return {
    run,
    wait: async (ms) => { await page.clock.runFor(ms); await settle() },
    /** 런타임이 섰다 - 걸린 부탁은 칸(RuntimeChat.jsx)이 손잡이에 맡기고 걷는다 */
    load: () => run(() => {
      const { views, requests } = window.__T__
      views.setEngineBooting(false)
      views.setRuntimeReady(true)
      requests.takeOpenRequest(requests.currentOpenRequest())
    }),
    answer: (next) => run((value) => window.__T__.views.setEngineView(value), next),
    chat: (visible) => run((value) => window.__T__.render({ chatVisible: value }), visible),
    fallbacks: () => page.evaluate(() => window.__FALLBACKS__),
    arrived: () => page.evaluate(() => window.__ARRIVED__),
    now: () => page.evaluate(() => window.__T__.views.engineViewsNow()),
    pending: () => page.evaluate(() => window.__T__.requests.currentOpenRequest()),
  }
}

describe('the view on screen', () => {
  test('follows the runtime from the Chat drawn early through a restart, and is nothing while no Chat is drawn', async (t) => {
    const h = await openQueued(t)
    const now = (script) => h.run(script).then(() => h.now())
    assert.deepEqual(await h.now(), { ready: false, view: null })
    assert.deepEqual(await now(() => window.__T__.views.setEngineView('tasks')), { ready: false, view: null })     // 아직 그려져 있지 않다
    assert.deepEqual(await now(() => window.__T__.views.setRuntimeReady(false, true)), { ready: false, view: 'tasks' })
    assert.deepEqual(await now(() => window.__T__.views.setEngineView('inbox')), { ready: false, view: 'inbox' })
    assert.deepEqual(await now(() => window.__T__.views.setRuntimeReady(true)), { ready: true, view: 'inbox' })
    assert.deepEqual(await now(() => window.__T__.views.setRuntimeReady(false)), { ready: false, view: null })
    assert.deepEqual(await now(() => window.__T__.views.setRuntimeReady(true)), { ready: true, view: 'inbox' })    // 런타임은 바뀔 때만 알린다
    assert.deepEqual(await now(() => window.__T__.views.setEngineView('settings')), { ready: true, view: null })
  })
})

describe('useQueuedView', () => {
  test('an answer naming another view does not complete the request: it still falls back', async (t) => {
    const h = await openQueued(t)
    await h.load()
    await h.answer(null)
    await h.wait(2_900)
    assert.deepEqual(await h.fallbacks(), [])
    await h.wait(200)
    assert.deepEqual(await h.fallbacks(), [['inbox', null]])
  })

  test('the runtime showing the requested view completes the request', async (t) => {
    const h = await openQueued(t)
    await h.load()
    await h.answer('inbox')
    await h.wait(30_000)
    assert.deepEqual(await h.fallbacks(), [])
  })

  test('the picked item is handed over once, only when the request completes', async (t) => {
    const h = await openQueued(t, 'tasks', 'task_a')
    assert.deepEqual(await h.arrived(), [])
    await h.load()
    assert.deepEqual(await h.arrived(), [])                    // 런타임이 아직 그 보기를 알리지 않았다
    await h.answer('tasks')
    await h.wait(30_000)
    assert.deepEqual(await h.arrived(), [['tasks', 'task_a']])
  })

  test('a cancelled Tasks request never hands its item to a Tasks view that shows later', async (t) => {
    const h = await openQueued(t, 'tasks', 'task_a')
    await h.chat(false)
    await h.chat(true)
    await h.load()
    await h.answer('tasks')
    await h.wait(30_000)
    assert.deepEqual(await h.arrived(), [])
    assert.deepEqual(await h.fallbacks(), [])
  })

  test('a fallback carries the picked item to the full screen and hands nothing to the engine', async (t) => {
    const h = await openQueued(t, 'tasks', 'task_a')
    await h.wait(10_100)
    assert.deepEqual(await h.fallbacks(), [['tasks', 'task_a']])
    await h.load()
    await h.answer('tasks')
    assert.deepEqual(await h.arrived(), [])
  })

  test('a newer request cancels the queued view even after the engine has consumed the newer one', async (t) => {
    const h = await openQueued(t)
    await h.run(() => window.__T__.requests.requestOpenThread('thread-1'))
    assert.equal((await h.pending()).kind, 'thread')           // 새 부탁은 남는다
    await h.load()                                             // 엔진이 새 부탁을 가져갔다
    await h.wait(30_000)
    assert.deepEqual(await h.fallbacks(), [])
  })

  test('leaving Chat cancels at once and withdraws the unsent request', async (t) => {
    const h = await openQueued(t)
    await h.chat(false)
    assert.equal(await h.pending(), null)
    await h.chat(true)
    await h.load()
    await h.wait(30_000)
    assert.deepEqual(await h.fallbacks(), [])
  })

  test('moving on from the arrived view inside the engine opens nothing', async (t) => {
    const h = await openQueued(t)
    await h.load()
    await h.answer('inbox')
    await h.answer(null)
    await h.wait(30_000)
    assert.deepEqual(await h.fallbacks(), [])
  })

  test('a runtime that keeps coming back cannot push the deadline back', async (t) => {
    const h = await openQueued(t)
    await h.wait(8_000)
    await h.load()                                             // 8초에 섰다 - 답의 기한은 11초다
    await h.wait(2_000)
    await h.run(() => { window.__T__.views.setEngineBooting(true); window.__T__.views.setRuntimeReady(false) })
    await h.wait(500)
    await h.load()
    await h.wait(600)
    assert.deepEqual(await h.fallbacks(), [['inbox', null]])
  })

  test('a view already open in the Chat drawn before the engine answers takes the request at once', async (t) => {
    const h = await openQueued(t, 'inbox', 'report-1', () => {
      window.__T__.views.setRuntimeReady(false, true)
      window.__T__.views.setEngineView('inbox')
    })
    assert.deepEqual(await h.arrived(), [['inbox', 'report-1']])
    assert.equal(await h.pending(), null)                      // 선 런타임이 같은 보기로 다시 가지 않게 부탁도 걷는다
    await h.wait(30_000)
    assert.deepEqual(await h.fallbacks(), [])
  })

  test('an engine that never loads falls back after the boot wait', async (t) => {
    const h = await openQueued(t)
    await h.wait(9_900)
    assert.deepEqual(await h.fallbacks(), [])
    await h.wait(200)
    assert.deepEqual(await h.fallbacks(), [['inbox', null]])
  })
})
