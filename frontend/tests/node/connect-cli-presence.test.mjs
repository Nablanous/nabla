// 격리된 React 표면: 실제 HTTP, 설치, 로그인 없이 카탈로그의 조회/설치 완료 콜백만 재현한다.
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import test, { after } from 'node:test'
import { build } from 'esbuild'
import { chromium } from 'playwright'
import { accountState, providerRowState, signedInAs, subscriptionRows, SUBSCRIPTIONS } from '../../src/features/agent-hub/connect/connectModel.js'

const frontend = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const offer = { id: 'devin', name: 'Devin', install: 'synthetic installer', website: 'https://example.invalid' }
const found = { id: 'devin', name: 'Devin', location: 'Windows', path: 'C:/synthetic/devin.exe', agent_id: 'devin', enabled: true }
const catalog = (installed = [], available = [offer], errors = []) => ({ installed, available, errors, distros: [], logins: {} })
const row = (value, registered = true) => subscriptionRows(value, registered ? [{ id: 'devin', harness_id: 'devin', enabled: true }] : []).find(r => r.id === 'devin')

test('presence evidence is separate from authentication and registration', () => {
  const present = row(catalog([found], []))
  const absent = row(catalog())
  const unknown = row(catalog([], []), false)
  const check = (r, status, opts, state, action) => {
    const view = providerRowState(r, status, opts)
    assert.equal(view.state, state)
    assert.equal(view.action?.kind ?? null, action)
    return view
  }
  check(present, { installed: false, logged_in: false }, {}, 'unknown', null)
  check(present, { installed: false, logged_in: null }, {}, 'unknown', null)
  check({ ...present, removed: true }, { installed: false, logged_in: true }, {}, 'removed', null)
  assert.equal(check(present, undefined, { loaded: false }, 'checking', null).meta, present.blurb)
  assert.equal(check(present, { error: true, logged_in: null }, {}, 'unknown', null).meta, present.blurb)
  check(present, { installed: true, logged_in: false }, {}, 'signed-out', 'signin')
  check(present, { installed: true, logged_in: null }, {}, 'unknown', 'signin')
  // 서버가 아직 확인하는 중이다 - 로그인하라는 단추는 그 답이 온 뒤에 선다
  assert.equal(check(present, { installed: true, logged_in: null, checking: true }, {}, 'checking', null).meta, 'Checking sign-in')
  const waiting = accountState(present, present.lines[0], { installed: true, logged_in: null, checking: true, login_available: true })
  assert.deepEqual([waiting.state, waiting.said.word, waiting.meta, waiting.action], ['checking', 'Checking', 'Checking', null])
  check(present, { installed: true, logged_in: true, uniqueness_verified: false }, {}, 'unknown', null)
  check(present, { installed: true, logged_in: true, duplicate_of: 'other' }, {}, 'unknown', null)
  check(present, { installed: true, logged_in: true }, {}, 'connected', null)
  assert.equal(check(absent, { installed: false, logged_in: false }, {}, 'not-installed', 'install').meta, absent.blurb)
  check(absent, { installed: false, logged_in: true }, {}, 'not-installed', 'install')            // 키나 로그인은 남고 프로그램만 사라졌다
  check(absent, { installed: false, logged_in: true }, { catalogPhase: 'checking' }, 'connected', null)
  assert.equal(check(absent, { installed: false, logged_in: false }, { catalogPhase: 'checking' }, 'checking', null).meta, 'Checking installation')
  assert.equal(check(absent, { error: true }, { catalogPhase: 'checking' }, 'unknown', null).meta, 'Checking installation')
  for (const status of [{ installed: false, logged_in: false }, { error: true }, undefined]) {
    // 마지막 답으로 다시 선 줄 - 글은 그대로이고 Install 은 새 답이 온 뒤에 선다
    const view = providerRowState(absent, status, { catalogPhase: 'checking', kept: true })
    assert.deepEqual([view.meta, view.action], [absent.blurb, null])
  }
  // 옛 답이 고른 단추도 새 답을 기다린다 - 스위치와 글은 그대로다
  for (const [r, status] of [[present, { installed: true, logged_in: false }], [row(catalog([{ ...found, agent_id: null }], []), false), undefined]]) {
    const { action, ...rest } = providerRowState(r, status)
    assert.equal(action.kind, 'signin')
    assert.deepEqual(providerRowState(r, status, { catalogPhase: 'checking', kept: true }), { ...rest, action: null })
  }
  assert.equal(check(absent, { installed: false, logged_in: false }, { catalogPhase: 'unknown' }, 'unknown', null).meta, 'Installation unknown')
  assert.equal(check(absent, { error: true }, { catalogPhase: 'unknown' }, 'unknown', null).meta, 'Installation unknown')
  check(absent, { installed: true, logged_in: false }, {}, 'signed-out', 'signin')
  check(unknown, undefined, {}, 'unknown', null)
  check(row(catalog(), false), undefined, {}, 'not-installed', 'install')
  check(row(catalog([], [offer], ['WSL scan failed']), false), undefined, {}, 'unknown', null)
  check(row(catalog([{ ...found, agent_id: null }], []), false), undefined, {}, 'not-added', 'signin')
  check(row(catalog([{ ...found, distro: 'Ubuntu' }], [])), { installed: false }, {}, 'unknown', null)
  for (const sub of SUBSCRIPTIONS.filter(s => s.harness && s.harness !== 'hermes')) {
    const installed = [{ ...found, id: sub.harness, agent_id: sub.harness }]
    const r = subscriptionRows(catalog(installed, []), []).find(r => r.id === sub.id)
    check(r, { installed: false, logged_in: false }, {}, 'unknown', null)
  }
})

test('an organization that only repeats the mail is left out', () => {
  const who = (org) => signedInAs({ logged_in: true, email: 'demo@example.com', org })
  assert.equal(who("demo@example.com's Organization"), 'Signed in as demo@example.com')
  assert.equal(who('Demo Studio'), 'Signed in as demo@example.com (Demo Studio)')
  assert.equal(who(null), 'Signed in as demo@example.com')
})

/** 설치된 도구 줄의 ⋯ 를 열어 그 안의 `Set default` 를 돌려준다(D769) */
const openMore = async (page, advanced) => {
  await advanced.getByTestId('installed-agent').getByRole('button', { name: /^More actions for/ }).click()
  const item = page.getByRole('menuitem', { name: 'Set default' })
  await item.waitFor()
  return item
}

let bundlePromise
let browserPromise
after(async () => { if (browserPromise) await (await browserPromise).close() })

async function setup(t, { hermesInstalled = true, hermesRegistered = false, hermesDistro = null, devinDistro = null,
  authRows = false, withEngine = false, httpStatus = false, rosterError = null } = {}) {
  const entry = `
    import React from 'react'
    import { createRoot } from 'react-dom/client'
    import AgentHubSetup from '../../src/features/agent-hub/AgentHubSetup.jsx'
    import { primeCatalog } from '../../src/features/agent-hub/connect/useCatalog.js'
    import { api } from '../../src/api.js'
    import { Shown } from '../../src/lib/paneShown.js'
    const requests = []
    window.requests = requests
    window.rescans = 0
    window.mockRoster = [{ id: 'devin', harness_id: 'devin', runtime: 'cli', agent_class: 'base', enabled: true, wsl_distro: window.devinDistro }]
    window.mockStatuses = {}
    if (window.rosterError) window.mockRoster = null
    if (window.hermesRegistered) {
      window.mockRoster.push({ id: 'hermes', harness_id: 'hermes', runtime: 'cli', agent_class: 'base', enabled: true, wsl_distro: window.hermesDistro })
      window.mockStatuses.hermes = { installed: window.hermesInstalled, logged_in: null }
    }
    if (window.authRows) {
      window.mockRoster.push({ id: 'claude-work', harness_id: 'claude', runtime: 'cli', agent_class: 'base', enabled: true, account: { vendor: 'claude', label: 'Work' } })
      window.mockStatuses.devin = { installed: true, logged_in: null, login_available: true }
      window.mockStatuses['claude-work'] = { installed: true, logged_in: null, login_available: true }
    }
    window.statusRequests = []
    window.openedReads = []
    window.mockStatus = { installed: false, logged_in: false }
    api.agentCatalog = refresh => new Promise((resolve, reject) => requests.push({ refresh, resolve, reject }))
    window.readSyntheticStatus = async (id, fresh, { cachedOnly = false, opened = false } = {}) => {
      window.statusRequests.push({ id, fresh, cachedOnly })
      if (opened) window.openedReads.push({ id, cachedOnly })
      if (window.holdHermesStatus && id === 'hermes') return new Promise(resolve => { window.completeHermesStatus = resolve })
      if (window.holdDevinStatus && id === 'devin') return new Promise(resolve => { window.completeDevinStatus = resolve })
      if (!cachedOnly && window.authRows && id in window.mockStatuses) return { ...window.mockStatuses[id], logged_in: id === 'devin' }
      return { ...(window.mockStatuses[id] || window.mockStatus) }
    }
    if (!window.httpStatus) {
      api.agentStatus = window.readSyntheticStatus
      api.agentStatuses = async (ids, opts) => ({
        statuses: Object.fromEntries(await Promise.all(ids.map(async (id) => [id, await window.readSyntheticStatus(id, false, opts)]))),
        missing: [],
        failed: [],
      })
    }
    api.apiKeys = async () => ({ keys: [] })
    api.connections = async () => ({ connections: [], remote_mcp: null })
    api.connect.pcHomeCallers = async () => ({ callers: [] })
    window.hermesReads = 0
    window.hermesQueries = []
    window.engineReads = 0
    window.installVerified = false
    window.starts = []
    window.closedTerminals = []
    window.mockSockets = new Map()
    window.writes = []
    window.writeFailures = []
    window.registrations = []
    api.agentVersion = async () => ({
      offer: { install: 'synthetic installer' },
      installed: window.installVerified,
      version: window.installVerified ? '1.2.3' : null,
    })
    api.setupAgent = async (harnessId) => {
      const id = 'synthetic-install-' + window.starts.length
      window.starts.push({ id, harnessId })
      return { id }
    }
    api.closeTerminal = async (id) => { window.closedTerminals.push(id) }
    api.terminalStreamUrl = (id) => 'ws://synthetic.invalid/' + id
    window.WebSocket = class {
      static OPEN = 1
      readyState = 1
      constructor(url) {
        const id = new URL(url).pathname.slice(1)
        window.mockSockets.set(id, this)
        queueMicrotask(() => {
          this.onopen?.()
          this.receive({ event: 'backlog', data: 'Installing synthetic CLI', info: { id } })
        })
      }
      receive(message) { this.onmessage?.({ data: JSON.stringify(message) }) }
      send() {}
      close() { this.readyState = 3 }
    }
    api.setCatalogDefault = () => new Promise((resolve, reject) => {
      window.writes.push(resolve)
      window.writeFailures.push(reject)
    })
    api.registerAccount = () => new Promise(resolve => window.registrations.push(resolve))
    api.orphanedAccountDependencies = async () => ({ dependencies: [] })
    api.engine.status = async () => window.withEngine ? { configured: true } : null
    api.engine.engines = async () => { window.engineReads += 1; return { agents: {}, engines: [] } }
    api.settings = async () => ({ features: { mcp: false } })
    const root = createRoot(document.getElementById('root'))
    window.show = visible => root.render(<Shown when={visible}><AgentHubSetup onRescan={async () => {
      window.rescans++
      await window.rescanGate
    }} /></Shown>)
    window.show(true)
    window.closeSetup = () => root.render(null)
    window.primeCatalog = primeCatalog
  `
  const stubs = {
    'LocalModelsConnect.jsx': 'export default () => null; export const LocalModelsFirstRun = () => null',
    'UsageAccounts.jsx': 'export default () => null',
    'ApiKeyConnect.jsx': 'export default () => null',
    'BotConnect.jsx': 'export default () => null; export const BotLogo = () => null; export const BotOAuth = () => null',
    'EngineSetupDialog.jsx': 'export default () => null',
    'McpQuickConnectApps.jsx': 'export default () => null',
    'SignInCard.jsx': 'export default () => null',
    'AddAccountForm.jsx': 'export default () => null',
    'liveData.js': `
      export const useLiveRegistry = () => ({ roster: window.mockRoster, models: [], error: window.mockRoster ? null : window.rosterError })
      export const useLiveUsage = () => ({ loaded: false })
      export const refreshUsage = async () => {}
      export const refreshRegistry = async () => {}
      export const refreshAgentRoutines = async () => {}
      export const refreshTeams = async () => {}
      export const announceApiKeysChanged = () => {}
    `,
  }
  const bundle = await (bundlePromise ||= build({
    stdin: { contents: entry, resolveDir: path.dirname(fileURLToPath(import.meta.url)), loader: 'jsx' },
    bundle: true, write: false, format: 'iife', platform: 'browser', jsx: 'automatic',
    plugins: [{
      name: 'isolated-provider-ui',
      setup(b) {
        b.onResolve({ filter: /\.(jsx|js)$/ }, args => {
          const name = path.basename(args.path)
          if (name in stubs) return { path: name, namespace: 'stub' }
        })
        b.onLoad({ filter: /.*/, namespace: 'stub' }, args => ({ contents: stubs[args.path], loader: 'jsx', resolveDir: frontend }))
      },
    }],
    // 그림 표(로고 · 에이전트 얼굴)는 Vite 가 `import.meta.glob` 으로 묶는다 - 여기서는 어느 모듈이 부르든 빈 표다
    define: { 'import.meta.glob': 'emptyGlob', 'import.meta.env': '{}' },
    banner: { js: 'const emptyGlob = () => ({});' },
    loader: { '.css': 'empty' },
    external: ['@nabla-engine/web/native'],             // Chat 의 런타임이다. 컴퓨터를 고르는 부품이 부를 줄만 알고 여기서는 부르지 않는다
  }))
  const browser = await (browserPromise ||= chromium.launch({ headless: true }))
  const context = await browser.newContext({ viewport: { width: 1080, height: 900 } })
  let closing = false
  t.after(async () => {
    closing = true
    await context.close()
  })
  const page = await context.newPage()
  // 문맥을 닫으며 취소된 응답만 무시한다. 가로채기는 닫힐 때까지 유지한다.
  const mockRoute = (url, handler) => page.route(url, async (route) => {
    try { await handler(route) }
    catch (error) { if (!closing) throw error }
  })
  page.setDefaultTimeout(10000)
  page.on('pageerror', err => console.error('Page error:', err.message))
  // No requests leave the page, even if an unrelated child changes in the future.
  await mockRoute('**/*', r => r.abort())
  await page.routeWebSocket('**/*', ws => ws.close())
  await mockRoute('https://presence.invalid/', r => r.fulfill({ contentType: 'text/html', body: '<div id="root"></div>' }))
  if (httpStatus) {
    await mockRoute('https://presence.invalid/api/registry/roster/statuses*', async (route) => {
      const url = new URL(route.request().url())
      const ids = (url.searchParams.get('ids') || '').split(',').filter(Boolean)
      const statuses = await page.evaluate(async ({ ids, query }) => {
        const params = new URLSearchParams(query)
        const opts = { cachedOnly: params.get('cached_only') === '1', opened: params.get('opened') === '1' }
        return Object.fromEntries(await Promise.all(ids.map(async (id) => [id, await window.readSyntheticStatus(id, false, opts)])))
      }, { ids, query: url.search })
      await route.fulfill({ json: { statuses, missing: [], failed: [] } })
    })
    await mockRoute('https://presence.invalid/api/registry/roster/*/status*', async (route) => {
      const url = new URL(route.request().url())
      const id = url.pathname.split('/').at(-2)
      const json = await page.evaluate(({ id, query }) => {
        const params = new URLSearchParams(query)
        return window.readSyntheticStatus(id, params.get('fresh') === '1', { cachedOnly: params.get('cached_only') === '1', opened: params.get('opened') === '1' })
      }, { id, query: url.search })
      await route.fulfill({ json })
    })
  }
  await mockRoute(url => url.origin === 'https://presence.invalid' && url.pathname === '/api/hermes/connect/status', async (route) => {
    const query = new URL(route.request().url()).search
    const json = await page.evaluate(query => {
      window.hermesReads += 1
      window.hermesQueries.push(query)
      return { installed: window.hermesInstalled, connected: false, ...(query ? {} : { chat_ready: true }) }
    }, query)
    await route.fulfill({ json })
  })
  const runInstall = async (scope) => {
    const before = await page.evaluate(() => window.mockSockets.size)
    await scope.getByTestId('install-run').click()
    const stream = await page.waitForFunction(n => window.mockSockets.size > n && [...window.mockSockets.keys()].at(-1), before)
    return stream.jsonValue()
  }
  const finishInstall = async (id) => {
    await page.evaluate(id => {
      window.installVerified = true
      window.mockSockets.get(id).receive({ event: 'exit', info: { id, exit_code: 0 } })
    }, id)
  }
  await page.goto('https://presence.invalid/')
  await page.evaluate(settings => Object.assign(window, settings), { hermesInstalled, hermesRegistered, hermesDistro, devinDistro, authRows, withEngine, httpStatus, rosterError })
  await page.addScriptTag({ content: bundle.outputFiles[0].text })
  const waitCount = n => page.waitForFunction(n => window.requests.length === n, n)
  const resolve = (i, value) => page.evaluate(({i, value}) => window.requests[i].resolve(value), {i, value})
  const reject = (i, message = 'Synthetic scan failure') => page.evaluate(({ i, message }) => window.requests[i].reject(new Error(message)), { i, message })
  const focus = () => page.evaluate(() => window.dispatchEvent(new Event('focus')))
  const blurFocus = () => page.evaluate(() => {
    window.dispatchEvent(new Event('blur'))
    window.dispatchEvent(new Event('focus'))
  })
  const settleRender = () => page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
  const cachedCount = () => page.evaluate(() => window.statusRequests.filter(r => r.id === 'devin' && r.cachedOnly).length)
  const waitCached = n => page.waitForFunction(n => window.statusRequests.filter(r => r.id === 'devin' && r.cachedOnly).length >= n, n)
  const advanced = page.getByTestId('agent-catalog')
  // Advanced 는 왼쪽 목록 아래의 줄이고 상세와 같은 칸을 쓴다(D769) - 처음 열 때 서고, 다른 것을 보는 동안에는 숨은 채 남는다
  const openAdvanced = async () => {
    await page.getByTestId('agent-hub-advanced').click()
    await page.getByTestId('connect-advanced').waitFor()
  }
  const rescan = () => page.getByTestId('setup-rescan').click()          // 다시 찾기는 화면 머리의 단추 하나다
  // 두 칸 화면(D760) - 이어진 것은 왼쪽 줄, 아직인 것은 Add provider 의 타일을 고른다. 깔리지 않은 CLI 의 타일은 곧바로 설치 카드를 연다
  const pick = async (id) => {
    const row = page.getByTestId(`connect-pick-${id}`)
    const tile = page.getByTestId(`connect-tile-${id}`)
    const add = page.getByTestId('connect-add')
    await row.or(add).first().waitFor()
    if (!(await row.count())) { await add.click(); await row.or(tile).waitFor() }
    await (await row.count() ? row.locator('[data-list-row-trigger]') : tile).click()
  }
  return { page, advanced, openAdvanced, rescan, pick, waitCount, resolve, reject, focus, blurFocus, settleRender, cachedCount, waitCached, runInstall, finishInstall }
}

test('reopening the screen draws the last install table at once and keeps Install shut until the new scan answers', { timeout: 45_000 }, async (t) => {
  const { page, waitCount, resolve, reject, settleRender, pick } = await setup(t, { authRows: true })
  const claude = [{ ...found, id: 'claude', name: 'Claude Code', agent_id: null, agents: [] }]
  const wait = page.getByTestId('connect-checking')
  const action = page.getByTestId('connect-sub-devin-action')          // 머리에는 공급자의 일(설치)만 있고, 로그인과 상태는 계정 줄의 것이다(D884)
  const meta = page.getByTestId('connect-account-devin-meta')
  const closed = () => page.getByTestId('agent-hub-setup').waitFor({ state: 'detached' })
  const reopen = async () => {
    await page.evaluate(() => window.closeSetup())
    await closed()
    await page.evaluate(() => window.show(true))
    await pick('sub-devin')
  }
  // 처음 여는 화면 - 이미 들인 공급자는 제 상태로 곧바로 서고, 나머지는 설치 표를 기다린다
  await wait.waitFor()
  await page.getByTestId('connect-pick-sub-devin').getByText('Signed in', { exact: true }).waitFor()
  await pick('sub-devin')
  await waitCount(1)
  await page.evaluate(() => window.primeCatalog())            // 훑는 중이면 미리 읽기는 떠나지 않는다
  assert.equal(await page.evaluate(() => window.requests.length), 1)
  await resolve(0, catalog([found, ...claude], []))
  await meta.waitFor()
  await settleRender()
  const first = await meta.textContent()

  await page.evaluate(() => { window.statusRequests.length = 0; window.holdDevinStatus = true })
  await reopen()
  await meta.waitFor()
  assert.equal(await wait.count(), 0)
  assert.equal(await meta.textContent(), first)                // 60초 안의 상태도 첫 그림부터 선다 - 로그인 줄이 다시 "확인 중" 으로 깜빡이지 않는다
  await waitCount(2)                                          // 그래도 새 훑기는 늘 떠난다
  assert.equal(await page.evaluate(() => window.requests[1].refresh), true)

  // 이번 훑기에서 사라진 CLI - 새 답이 오기 전에는 Install 이 서지 않는다
  await resolve(1, catalog(claude, [offer]))
  await page.waitForFunction(() => !document.querySelector('[data-testid="connect-account-devin-meta"]').textContent.includes('Checking'))
  await reopen()
  await waitCount(3)
  assert.equal(await wait.count(), 0)
  assert.equal(await action.filter({ hasText: 'Install' }).count(), 0)
  assert.equal(await page.getByTestId('connect-panes').getByText('Checking installation').count(), 0)   // 상세는 마지막 글을 지킨다

  // 화면을 닫은 뒤에 온 답도 다음에 열 때 쓴다. 실패한 훑기는 앞 표를 지우지 않는다
  await page.evaluate(() => window.closeSetup())
  await closed()
  await resolve(2, catalog([found], []))
  await page.evaluate(() => window.show(true))
  await waitCount(4)
  await pick('sub-devin')
  await meta.waitFor()
  assert.equal(await page.getByTestId('connect-tile-sub-claude').count() + await page.getByTestId('connect-sub-claude-action').count(), 0)
  await reject(3)
  await page.getByTestId('connect-catalog-error').waitFor()
  assert.equal(await meta.count(), 1)

  // 세션이 바뀌면 앞 사람의 표와 상태가 남지 않는다
  await page.evaluate(() => { window.closeSetup(); window.dispatchEvent(new CustomEvent('nabla:auth-required')); window.statusRequests.length = 0 })
  await closed()
  await page.evaluate(() => window.show(true))
  await wait.waitFor()
  assert.equal(await meta.count(), 0)
  await waitCount(5)
  await resolve(4, catalog([found], []))
  await page.waitForFunction(() => window.statusRequests.some((r) => r.id === 'devin' && !r.cachedOnly))
})

test('an agent registered while the screen was closed gets its first full sign-in read', { timeout: 45_000 }, async (t) => {
  const { page, pick, waitCount, resolve, settleRender } = await setup(t, { authRows: true })
  const claude = { ...found, id: 'claude', name: 'Claude Code', agent_id: 'claude', agents: [] }
  await waitCount(1)
  await resolve(0, catalog([found], []))
  await pick('sub-devin')
  await page.getByTestId('connect-account-devin-meta').waitFor()
  await settleRender()
  await page.evaluate(() => { window.closeSetup(); window.statusRequests.length = 0 })
  await page.getByTestId('agent-hub-setup').waitFor({ state: 'detached' })
  await page.evaluate(() => window.show(true))
  await page.getByTestId('connect-pick-sub-devin').waitFor()
  await waitCount(2)
  await page.evaluate(() => { window.mockRoster = [...window.mockRoster, { id: 'claude', harness_id: 'claude', runtime: 'cli', agent_class: 'base', enabled: true }] })
  await resolve(1, catalog([found, claude], []))
  await page.waitForFunction(() => window.statusRequests.some((r) => r.id === 'claude' && !r.cachedOnly))
  assert.equal(await page.evaluate(() => window.statusRequests.filter((r) => r.id === 'devin' && !r.cachedOnly).length), 0, 'a sign-in read a moment ago is not read twice')
})

test('an agent list that cannot be read keeps neither the found tools nor Add provider away', { timeout: 45_000 }, async (t) => {
  const { page, waitCount, resolve, pick } = await setup(t, { rosterError: 'Agents are unavailable' })
  await waitCount(1)
  await resolve(0, catalog([{ ...found, agent_id: null }], []))
  await page.getByTestId('connect-pick-sub-devin').waitFor()
  await page.getByTestId('connect-add').waitFor()
  assert.equal(await page.getByTestId('connect-checking').count(), 0)
  await pick('sub-devin')
  assert.equal(await page.getByTestId('connect-sub-devin-add-account').textContent(), 'Add account')
  assert.equal(await page.getByTestId('connect-sub-devin-action').count(), 0)
})

test('shared catalog refreshes on rescan, focus and installer completion without stale reads', { timeout: 45_000 }, async (t) => {
  const { page, advanced, openAdvanced, rescan, pick, waitCount, resolve, reject, focus, blurFocus, settleRender, cachedCount, waitCached, runInstall, finishInstall } = await setup(t)
  const sub = page.getByTestId('connect-sub-devin')
  const installed = advanced.getByTestId('installed-agent')           // 상세를 보는 동안 Advanced 는 숨어 있지만 같은 표를 읽는다
  const tile = page.getByTestId('connect-tile-sub-devin')
  const action = page.getByTestId('connect-sub-devin-action')          // 머리에는 공급자의 일(설치)만 있고, 로그인과 상태는 계정 줄의 것이다(D884)
  const meta = page.getByTestId('connect-account-devin-meta')
  await waitCount(1)
  await resolve(0, catalog())
  // 깔리지 않은 CLI 는 목록의 줄이 아니라 Add provider 의 타일이다
  await page.getByTestId('connect-add').click()
  await tile.waitFor()
  assert.equal(await tile.getAttribute('title'), row(catalog()).blurb)
  assert.equal(await page.getByTestId('connect-pick-sub-devin').count(), 0)
  assert.doesNotMatch(await page.getByTestId('connect-panes').innerText(), /Not connected|Unknown|Not installed|Not checked yet|can.t check this sign-in/)
  await openAdvanced()
  assert.equal(await advanced.getByTestId('available-agent').getByRole('button', { name: 'Install' }).count(), 1)
  // Explicit rescan uses the existing parent action and one fresh shared catalog request.
  await settleRender()
  await rescan()
  await waitCount(2)
  assert.equal(await page.evaluate(() => window.rescans), 1)
  // 훑는 동안에는 타일을 골라도 설치 카드가 열리지 않는다 - 새 답이 온 뒤의 일이다
  await pick('sub-devin')
  await meta.getByText('Checking', { exact: true }).waitFor()
  assert.equal(await action.count(), 0)
  assert.equal(await sub.getByTestId('install-card').count(), 0)
  await blurFocus()
  await settleRender()
  assert.equal(await page.evaluate(() => window.requests.length), 2)
  await resolve(1, catalog([found], []))
  await page.waitForFunction(() => document.querySelector('[data-testid="connect-account-devin-meta"]')?.textContent.includes('Status unavailable')).catch(async e => { console.error(await sub.innerText()); throw e })
  await installed.waitFor({ state: 'attached' })
  assert.equal(await action.count(), 0)
  // Focus bursts share a pending scan, a failed scan retains positive evidence.
  await focus()
  await focus()
  await waitCount(3)
  await reject(2)
  await page.getByTestId('connect-catalog-error').waitFor()
  assert.equal(await advanced.locator('[role="alert"]').count(), 0)
  assert.equal(await action.count(), 0)
  // Focus return can discover an external uninstall, then a mocked completion
  // starts a new scan even while an older focus request is pending.
  await focus()
  await waitCount(4)
  await resolve(3, catalog())
  await action.waitFor()
  await action.click()
  const subscriptionSession = await runInstall(sub)
  await focus()
  await waitCount(5)
  await finishInstall(subscriptionSession)
  await waitCount(6)
  await resolve(5, catalog([found], []))
  await installed.waitFor({ state: 'attached' })
  assert.equal(await sub.getByTestId('install-done').count(), 1)
  await resolve(4, catalog())
  await settleRender()
  await page.waitForFunction(() => !document.querySelector('[data-testid="connect-sub-devin-action"]'))
  assert.equal(await advanced.getByTestId('available-agent').count(), 0)
  assert.ok(await page.evaluate(() => window.requests.every(r => r.refresh === true)))
  // Hidden pane doesn't rescan on window focus; returning does one fresh read.
  await page.evaluate(() => window.show(false))
  await page.evaluate(() => new Promise(requestAnimationFrame))
  await focus()
  assert.equal(await page.evaluate(() => window.requests.length), 6)
  await page.evaluate(() => window.show(true))
  await waitCount(7)
  await resolve(6, catalog([found], []))
  await page.waitForFunction(() => document.querySelector('[data-testid="connect-account-devin-meta"]')?.textContent.includes('Status unavailable')).catch(async e => { console.error(await sub.innerText()); throw e })
  if (process.env.NABLA_PRESENCE_SCREENSHOT) {
    const { compile } = await import('@tailwindcss/node')
    const { Scanner } = await import('@tailwindcss/oxide')
    const base = path.join(frontend, 'src')
    const css = await compile(await readFile(path.join(base, 'index.css'), 'utf8'), { base, onDependency() {} })
    const scanner = new Scanner({ sources: [{ base, pattern: '**/*.{js,jsx}', negated: false }] })
    await page.addStyleTag({ content: css.build(scanner.scan()) })
    await sub.scrollIntoViewIfNeeded()
    await page.screenshot({ path: process.env.NABLA_PRESENCE_SCREENSHOT })
    await openAdvanced()
    await advanced.screenshot({ path: process.env.NABLA_PRESENCE_SCREENSHOT.replace(/\.png$/, '-advanced.png') })
  }
  // Rescan and an installation finished inside Advanced both refresh the catalog
  // and the already-mounted status consumer, without a second catalog read
  // when a blur/focus pair lands during the explicit refresh.
  await openAdvanced()
  await rescan()
  await waitCount(8)
  await blurFocus()
  await settleRender()
  assert.equal(await page.evaluate(() => window.requests.length), 8)
  await resolve(7, catalog())
  await advanced.getByTestId('available-agent').getByRole('button', { name: 'Install' }).click()
  const advancedSession = await runInstall(advanced)
  await finishInstall(advancedSession)
  await waitCount(9)
  await blurFocus()
  await settleRender()
  assert.equal(await page.evaluate(() => window.requests.length), 9)
  await page.evaluate(() => { window.mockStatus = { installed: true, logged_in: false } })
  const beforeAdvancedInstall = await cachedCount()
  await resolve(8, catalog([found], []))
  await waitCached(beforeAdvancedInstall + 1)
  await advanced.getByTestId('install-done').click()
  await pick('sub-devin')
  const signIn = page.getByTestId('connect-account-devin-action')
  await signIn.waitFor()
  assert.equal(await signIn.textContent(), 'Sign in')
  assert.equal(await action.count(), 0)

  // Use only currently available status data. A positive account or Other
  // providers CLI status hides its Advanced install action, unlike an API row.
  const extraOffers = [
    { ...offer, id: 'claude', name: 'Claude Code' },
    { ...offer, id: 'aider', name: 'Aider' },
    { ...offer, id: 'hermes', name: 'Hermes' },
    { ...offer, id: 'api-only', name: 'Synthetic API' },
  ]
  await page.evaluate(() => {
    window.mockRoster = [
      ...window.mockRoster,
      { id: 'claude-work', name: 'Claude Work', harness_id: 'claude', runtime: 'cli', agent_class: 'base', account: { vendor: 'claude', label: 'Work' } },
      { id: 'aider-alt', name: 'Aider alternate', harness_id: 'aider', runtime: 'cli', agent_class: 'base' },
      { id: 'api-only', name: 'Synthetic API', harness_id: 'api-only', runtime: 'openai_compat', agent_class: 'base' },
    ]
    window.mockStatuses = {
      'claude-work': { installed: true, logged_in: false },
      'aider-alt': { installed: true, logged_in: false },
      'api-only': { installed: true, logged_in: null },
    }
  })
  await focus()
  await waitCount(10)
  await resolve(9, catalog([], [offer, ...extraOffers]))
  const detected = advanced.getByText('Rescan to find where it is installed')
  await page.waitForFunction(() => [...document.querySelectorAll('[data-testid="agent-catalog"] [data-testid="available-agent"] button')].filter(b => b.textContent === 'Install').length === 1)
  assert.equal(await signIn.textContent(), 'Sign in')
  await openAdvanced()
  assert.equal(await detected.count(), 4)
  for (const name of ['Devin', 'Claude Code', 'Aider', 'Hermes']) {
    const item = advanced.getByTestId('available-agent').filter({ hasText: name })
    assert.equal(await item.getByRole('button', { name: 'Install' }).count(), 0)
  }
  assert.equal(await advanced.getByTestId('available-agent').filter({ hasText: 'Synthetic API' }).getByRole('button', { name: 'Install' }).count(), 1)
  if (process.env.NABLA_PRESENCE_SCREENSHOT) {
    await advanced.screenshot({ path: process.env.NABLA_PRESENCE_SCREENSHOT.replace(/\.png$/, '-advanced-evidence.png') })
  }
  await pick('sub-hermes')
  assert.equal(await page.getByTestId('connect-sub-hermes-action').textContent(), 'Connect')
  assert.ok(await page.evaluate(() => window.requests.every(r => r.refresh === true)))
  assert.deepEqual(await page.evaluate(() => window.statusRequests.filter(r => !r.cachedOnly)), [{ id: 'devin', fresh: false, cachedOnly: false }])
})

test('Advanced keeps a running installer and its terminal through detection and completion', { timeout: 45_000 }, async (t) => {
  const { page, advanced, openAdvanced, waitCount, resolve, focus, runInstall, finishInstall } = await setup(t)
  await waitCount(1)
  await resolve(0, catalog())
  await openAdvanced()
  await advanced.getByRole('button', { name: 'Install', exact: true }).click()
  const id = await runInstall(advanced)

  await focus()
  await waitCount(2)
  await resolve(1, catalog([found], []))
  await advanced.getByTestId('installed-agent').waitFor()
  assert.equal(await advanced.getByTestId('install-card').getAttribute('data-phase'), 'running')
  assert.deepEqual(await page.evaluate(() => window.closedTerminals), [])
  assert.equal(await page.evaluate(id => window.mockSockets.get(id).readyState, id), 1)

  await finishInstall(id)
  await waitCount(3)
  await resolve(2, catalog([found], []))
  const done = advanced.getByTestId('install-done')
  await done.waitFor()
  assert.deepEqual(await page.evaluate(() => window.starts.map(s => s.id)), [id])
  assert.deepEqual(await page.evaluate(() => window.closedTerminals), [])
  await done.click()
  await page.waitForFunction(id => window.closedTerminals.includes(id), id)
})

test('Rescan refreshes the Hermes installation evidence in Advanced after an external uninstall', async (t) => {
  const { page, advanced, openAdvanced, rescan, waitCount, resolve } = await setup(t)
  const hermesOffer = { ...offer, id: 'hermes', name: 'Hermes' }
  const snapshot = catalog([], [hermesOffer])
  await waitCount(1)
  await resolve(0, snapshot)
  await openAdvanced()
  const hermes = advanced.getByTestId('available-agent').filter({ hasText: 'Hermes' })
  await hermes.getByText('Rescan to find where it is installed').waitFor()
  assert.equal(await hermes.getByRole('button', { name: 'Install', exact: true }).count(), 0)
  await page.evaluate(() => { window.hermesInstalled = false })
  await rescan()
  await waitCount(2)
  await resolve(1, snapshot)
  await hermes.getByRole('button', { name: 'Install', exact: true }).waitFor()
  assert.equal(await page.evaluate(() => window.hermesReads), 2)
})

test('Hermes subscription installer completion refreshes stale absence and offers Connect', { timeout: 30_000 }, async (t) => {
  const { page, pick, waitCount, resolve, runInstall, finishInstall } = await setup(t, { hermesInstalled: false })
  const hermes = page.getByTestId('connect-sub-hermes')
  await waitCount(1)
  await resolve(0, catalog([], [{ ...offer, id: 'hermes', name: 'Hermes' }]))
  await pick('sub-hermes')                                    // 타일을 고르면 설치 카드가 곧바로 열린다
  const session = await runInstall(hermes)
  await page.evaluate(() => { window.hermesInstalled = true })
  await finishInstall(session)
  await waitCount(2)
  assert.equal(await page.getByTestId('connect-sub-hermes-action').count(), 0)
  await resolve(1, catalog([{ ...found, id: 'hermes', name: 'Hermes', agent_id: null }], []))
  // 끝난 설치 카드를 닫지 않아도 다음 할 일이 곧바로 서고, 그것을 누르면 카드가 그 일로 바뀐다
  await hermes.getByRole('button', { name: 'Connect', exact: true }).waitFor()
  assert.equal(await hermes.getByTestId('install-done').count(), 1)
  await page.getByTestId('connect-sub-hermes-action').click()
  await hermes.getByTestId('hermes-connect-card').waitFor()
  assert.equal(await hermes.getByTestId('install-card').count(), 0)
  await page.waitForFunction(() => window.hermesReads >= 2)
})

test('focus and screen return refresh Advanced Hermes evidence after external changes', async (t) => {
  const { page, advanced, openAdvanced, waitCount, resolve, focus, settleRender } = await setup(t, { hermesRegistered: true })
  const snapshot = catalog([], [{ ...offer, id: 'hermes', name: 'Hermes' }])
  await waitCount(1)
  await resolve(0, snapshot)
  await openAdvanced()
  const detected = advanced.getByText('Rescan to find where it is installed')
  const install = advanced.getByRole('button', { name: 'Install', exact: true })
  await detected.waitFor()
  for (const reappear of [false, true]) {
    const count = await page.evaluate(() => window.requests.length)
    await page.evaluate(installed => {
      window.hermesInstalled = installed
      window.mockStatuses.hermes.installed = installed
    }, reappear)
    await focus()
    await waitCount(count + 1)
    await resolve(count, snapshot)
    await (reappear ? detected : install).waitFor()
  }
  await focus()
  await waitCount(4)
  await page.evaluate(() => window.show(false))
  await settleRender()
  await page.evaluate(() => {
    window.hermesInstalled = false
    window.mockStatuses.hermes.installed = false
    window.show(true)
  })
  await waitCount(5)
  await resolve(4, snapshot)
  await install.waitFor()
  await resolve(3, catalog([{ ...found, id: 'hermes', name: 'Hermes' }], []))
  await settleRender()
  assert.equal(await install.isVisible(), true)
  assert.equal(await page.evaluate(() => window.hermesReads), 4)
})

test('WSL Hermes uses the completed catalog when focus status returns stale on either side', async (t) => {
  const { page, advanced, openAdvanced, waitCount, resolve, focus, settleRender } = await setup(t, {
    hermesInstalled: false, hermesRegistered: true, hermesDistro: 'Ubuntu',
  })
  const snapshot = { ...catalog([], [{ id: 'hermes', name: 'Hermes', wsl_install: 'synthetic installer' }]), distros: ['Ubuntu'] }
  await waitCount(1)
  await resolve(0, snapshot)
  await openAdvanced()
  const install = advanced.getByRole('button', { name: 'Install', exact: true })
  const detected = advanced.getByText('Rescan to find where it is installed')
  await install.waitFor()
  for (const [offset, statusFirst] of [true, false].entries()) {
    await page.evaluate(() => { window.holdHermesStatus = true; window.completeHermesStatus = null })
    await focus()
    await waitCount(offset + 2)
    await page.waitForFunction(() => window.completeHermesStatus !== null)
    const deliverStale = () => page.evaluate(() => window.completeHermesStatus({ installed: true, logged_in: null }))
    if (statusFirst) {
      await deliverStale()
      await detected.waitFor()
    }
    await resolve(offset + 1, snapshot)
    if (!statusFirst) {
      await install.waitFor()
      await deliverStale()
      await settleRender()
    }
    await install.waitFor()
    assert.equal(await detected.count(), 0)
    await page.getByTestId('connect-add').click()
    assert.equal(await page.getByTestId('connect-tile-sub-hermes').count(), 1)
    assert.equal(await page.getByTestId('connect-pick-sub-hermes').count(), 0)
    await openAdvanced()
  }
})

test('Advanced WSL inspection failure only suppresses Install for the failed distro', async (t) => {
  const { advanced, openAdvanced, waitCount, resolve } = await setup(t)
  await waitCount(1)
  await resolve(0, {
    ...catalog([], [offer, { id: 'aider', name: 'Aider', wsl_install: 'synthetic installer' }], ['Could not inspect WSL Ubuntu']),
    distros: ['Ubuntu', 'Debian'],
  })
  await openAdvanced()
  const installFor = name => advanced.getByTestId('available-agent').filter({ hasText: name }).getByRole('button', { name: 'Install', exact: true })
  await installFor('Devin').waitFor()
  assert.equal(await installFor('Aider').count(), 0)
  await advanced.getByRole('combobox', { name: 'Install in WSL' }).selectOption('Debian')
  await installFor('Aider').waitFor()
  assert.equal(await installFor('Devin').isEnabled(), true)
})

test('Advanced partial scan errors keep the server text in collapsed Details', async (t) => {
  const { advanced, openAdvanced, waitCount, resolve } = await setup(t)
  const warning = 'Could not inspect WSL Ubuntu'
  await waitCount(1)
  await resolve(0, { ...catalog([], [offer], [warning]), distros: ['Ubuntu'] })
  await openAdvanced()
  const error = advanced.getByRole('alert').filter({ hasText: 'Some tools could not be checked.' })
  await error.waitFor()
  assert.equal(await error.count(), 1)
  const original = advanced.getByText(warning, { exact: true })
  assert.equal(await original.isVisible(), false)
  await error.getByText('Details', { exact: true }).click()
  assert.equal(await original.isVisible(), false)
  await error.getByText('Original message', { exact: true }).click()
  assert.equal(await original.isVisible(), true)
})

test('real Advanced Accounts mount when Advanced is first opened, with only cache-only status reads', async (t) => {
  const { page, advanced, openAdvanced, rescan, waitCount, resolve, focus, settleRender } = await setup(t, { httpStatus: true })
  const claude = { ...found, id: 'claude', name: 'Claude Code', path: 'C:/synthetic/claude.exe', agent_id: 'claude-work', accounts_supported: true,
    agents: [{ id: 'claude-work', name: 'Claude Work', enabled: true, account_explicit: true, account: { label: 'Work' } }] }
  await waitCount(1)
  await resolve(0, catalog())
  await page.getByTestId('connect-add').waitFor()
  await page.waitForFunction(() => window.statusRequests.some(r => r.id === 'devin' && !r.cachedOnly))

  await focus()
  await waitCount(2)
  await resolve(1, catalog([claude], []))
  await settleRender()
  assert.equal(await advanced.count(), 0)                                 // 열기 전에는 서지 않는다
  await openAdvanced()
  const accounts = advanced.getByTestId('accounts-claude')
  await accounts.waitFor()
  await page.waitForFunction(() => window.statusRequests.some(r => r.id === 'claude-work'))
  await settleRender()
  const accountReads = () => page.evaluate(() => window.statusRequests.filter(r => r.id === 'claude-work'))
  assert.ok((await accountReads()).every(r => r.cachedOnly && !r.fresh))

  await accounts.getByTestId('account-signin-claude-work').getByText('Not signed in').waitFor()
  await rescan()
  await waitCount(3)
  await resolve(2, catalog([claude], []))
  await settleRender()
  assert.ok((await accountReads()).every(r => r.cachedOnly && !r.fresh))
})

test('a sign-in made in a terminal shows when the person returns to the window', { timeout: 45_000 }, async (t) => {
  const { page, rescan, waitCount, resolve, focus, settleRender } = await setup(t, { httpStatus: true })
  const answer = (status) => page.evaluate((status) => { window.mockStatuses.devin = { installed: true, login_available: true, ...status } }, status)
  const row = page.getByTestId('connect-pick-sub-devin')
  await waitCount(1)
  await resolve(0, catalog([found], []))
  await page.waitForFunction(() => window.openedReads.some((r) => r.id === 'devin' && !r.cachedOnly))      // 화면을 연 첫 읽기
  await answer({ logged_in: false })
  await rescan()                                                    // 설치 표를 다시 읽는 것은 로그인 확인을 부탁하지 않는다
  await waitCount(2)
  await resolve(1, catalog([found], []))
  await row.getByText('Signed out', { exact: true }).waitFor()
  await settleRender()
  assert.equal(await page.evaluate(() => window.openedReads.filter((r) => r.cachedOnly).length), 0)

  await answer({ logged_in: false, rechecking: true })              // 돌아온 읽기가 확인을 깨웠다 - 답이 올 때까지 앞의 답이 선다
  await focus()
  await page.waitForFunction(() => window.openedReads.some((r) => r.id === 'devin' && r.cachedOnly))
  await answer({ logged_in: true })
  await row.getByText('Signed in', { exact: true }).waitFor()       // 한 번 더 누르거나 다시 열지 않아도 바뀐다
})

test('WSL Devin offers Install after catalog absence in either response order', async (t) => {
  const { page, advanced, openAdvanced, waitCount, resolve, focus, settleRender } = await setup(t, { devinDistro: 'Ubuntu' })
  const absent = { ...catalog([], [{ ...offer, install: null, wsl_install: offer.install }]), distros: ['Ubuntu'] }
  await waitCount(1)
  await resolve(0, absent)
  await openAdvanced()
  const install = advanced.getByRole('button', { name: 'Install', exact: true })
  const detected = advanced.getByText('Rescan to find where it is installed')
  await install.waitFor()
  for (const [offset, statusFirst] of [true, false].entries()) {
    await page.evaluate(() => { window.holdDevinStatus = true; window.completeDevinStatus = null })
    await focus()
    await waitCount(offset + 2)
    await page.waitForFunction(() => window.completeDevinStatus !== null)
    const deliverStale = () => page.evaluate(() => window.completeDevinStatus({ installed: true, logged_in: null }))
    if (statusFirst) {
      await deliverStale()
      await detected.waitFor()
    }
    await resolve(offset + 1, absent)
    await install.waitFor()
    if (!statusFirst) await deliverStale()
    await settleRender()
    assert.equal(await install.isVisible(), true)
    assert.equal(await detected.count(), 0)
    await page.getByTestId('connect-add').click()
    assert.equal(await page.getByTestId('connect-tile-sub-devin').count(), 1)
    assert.equal(await page.getByTestId('connect-pick-sub-devin').count(), 0)
    await openAdvanced()
  }
})

test('entry login results survive cache-only installation refreshes', async (t) => {
  const { page, openAdvanced, rescan, pick, waitCount, resolve, focus, settleRender } = await setup(t, { authRows: true })
  await waitCount(1)
  const snapshot = catalog([found], [])
  await resolve(0, snapshot)
  // 줄이 저마다의 상태를 말하고, 계정의 단추는 고른 공급자의 상세에 있다
  const signedIn = page.getByTestId('connect-pick-sub-devin').getByText('Signed in', { exact: true })
  await pick('sub-claude')
  const signIn = page.getByTestId('connect-account-claude-work').getByRole('button', { name: 'Sign in', exact: true })
  await signedIn.waitFor()
  await signIn.waitFor()
  await openAdvanced()
  const before = await page.evaluate(() => window.statusRequests.filter(r => !r.cachedOnly))
  await focus()
  await waitCount(2)
  await resolve(1, snapshot)
  await rescan()
  await waitCount(3)
  await resolve(2, snapshot)
  await settleRender()
  assert.equal(await signedIn.isVisible(), true)
  await pick('sub-claude')
  assert.equal(await signIn.isVisible(), true)
  assert.deepEqual(await page.evaluate(() => window.statusRequests.filter(r => !r.cachedOnly)), before)
})

test('new login, logout and duplicate results supersede entry and survive inconclusive reads', async (t) => {
  const { page, pick, waitCount, resolve, focus, settleRender } = await setup(t, { authRows: true })
  const snapshot = catalog([found], [])
  await waitCount(1)
  await resolve(0, snapshot)
  await pick('sub-claude')
  const devin = page.getByTestId('connect-pick-sub-devin')
  const work = page.getByTestId('connect-account-claude-work')
  const devinSignIn = devin.getByText('Signed out', { exact: true })
  const workSignIn = work.getByRole('button', { name: 'Sign in', exact: true })
  const workSignedIn = work.getByText('Signed in', { exact: true })
  const duplicate = devin.getByText('Already connected', { exact: true })
  await devin.getByText('Signed in', { exact: true }).waitFor()
  await workSignIn.waitFor()

  const read = async (index, devinStatus, workStatus) => {
    await page.evaluate(({ devinStatus, workStatus }) => {
      Object.assign(window.mockStatuses.devin, devinStatus)
      Object.assign(window.mockStatuses['claude-work'], workStatus)
    }, { devinStatus, workStatus })
    await focus()
    await waitCount(index + 1)
    await resolve(index, snapshot)
    await settleRender()
  }
  await read(1, { logged_in: false }, { logged_in: true })
  await devinSignIn.waitFor()
  await workSignedIn.waitFor()
  await read(2, { logged_in: null, duplicate_of: 'keeper' }, { logged_in: null })
  await duplicate.waitFor()
  assert.equal(await workSignedIn.isVisible(), true)
  await read(3, { logged_in: null, duplicate_of: null }, { logged_in: false })
  await workSignIn.waitFor()
  assert.equal(await duplicate.isVisible(), true)
  await read(4, { logged_in: true }, { logged_in: null })
  await devin.getByText('Signed in', { exact: true }).waitFor()
  assert.equal(await duplicate.count(), 0)
  assert.equal(await workSignIn.isVisible(), true)
})

test('catalog refreshes use the read-only Hermes API and never reload the Chat engine listing', async (t) => {
  const { page, rescan, pick, waitCount, resolve, focus, settleRender, runInstall, finishInstall } = await setup(t, {
    hermesInstalled: false, withEngine: true,
  })
  await waitCount(1)
  await resolve(0, catalog())
  await page.waitForFunction(() => window.hermesReads === 1 && window.engineReads === 1)
  await rescan()
  await waitCount(2)
  await resolve(1, catalog())
  await pick('sub-devin')
  const session = await runInstall(page.getByTestId('connect-sub-devin'))
  await finishInstall(session)
  await waitCount(3)
  await resolve(2, catalog([found], []))
  await page.waitForFunction(() => window.hermesReads === 3)
  await focus()
  await waitCount(4)
  await resolve(3, catalog([found], []))
  await page.waitForFunction(() => window.hermesReads === 4)
  await page.evaluate(() => window.show(false))
  await settleRender()
  await page.evaluate(() => window.show(true))
  await waitCount(5)
  await resolve(4, catalog([found], []))
  await page.waitForFunction(() => window.hermesReads === 5)
  assert.deepEqual(await page.evaluate(() => window.hermesQueries), Array(5).fill('?cached_only=1'))
  assert.equal(await page.evaluate(() => window.engineReads), 1)
})

test('Rescan and an installer finished in Advanced both refresh in either order', async (t) => {
  for (const manualFirst of [false, true]) {
    const { page, advanced, openAdvanced, waitCount, resolve, settleRender, runInstall, finishInstall } = await setup(t)
    await waitCount(1)
    await resolve(0, catalog())
    await openAdvanced()
    await advanced.getByRole('button', { name: 'Install', exact: true }).click()
    const session = await runInstall(advanced)
    const rescan = page.getByTestId('setup-rescan')
    const installed = { ...found, path: 'C:/synthetic/after-install.exe' }
    if (manualFirst) {
      await rescan.click()
      await waitCount(2)
      await finishInstall(session)
      await advanced.getByTestId('install-done').waitFor()
      await settleRender()
      assert.equal(await page.evaluate(() => window.requests.length), 2)
      await resolve(1, catalog())
      await waitCount(3)
      await resolve(2, catalog([installed], []))
    } else {
      await finishInstall(session)
      await waitCount(2)
      assert.equal(await rescan.isEnabled(), true)
      await rescan.click()
      await waitCount(3)
      await resolve(2, catalog([installed], []))
      await advanced.getByText(installed.path).waitFor()
      await resolve(1, catalog())
    }
    await settleRender()
    await advanced.getByText(installed.path).waitFor()
  }
})

test('Subscriptions offer the Windows installer despite a failed WSL scan', async (t) => {
  const { page, pick, waitCount, resolve } = await setup(t, { hermesInstalled: false })
  await waitCount(1)
  await resolve(0, {
    ...catalog([], [offer, { id: 'hermes', name: 'Hermes', wsl_install: 'synthetic installer' }], ['Could not inspect WSL Ubuntu']),
    distros: ['Ubuntu', 'Debian'],
  })
  await pick('sub-devin')
  await page.getByTestId('connect-sub-devin').getByTestId('install-card').waitFor()
  await pick('sub-hermes')                                    // 못 훑은 배포판에 있을지 모른다 - 설치를 권하지 않는다
  const hermes = page.getByTestId('connect-sub-hermes')
  await hermes.waitFor()
  assert.equal(await hermes.getByTestId('install-card').count(), 0)
  assert.equal(await hermes.getByRole('button', { name: 'Install', exact: true }).count(), 0)
})

test('explicit Rescan actions supersede a pending background catalog read', async (t) => {
  const { page, advanced, openAdvanced, waitCount, resolve, focus, settleRender } = await setup(t)
  await waitCount(1)
  await resolve(0, catalog([found], []))
  await openAdvanced()
  await advanced.getByText(found.path).waitFor()

  await focus()
  await waitCount(2)
  const register = page.getByTestId('setup-rescan')
  assert.equal(await register.isEnabled(), true)                           // 뒤에서 읽는 동안에도 누를 수 있다
  await register.click()
  await waitCount(3)
  const current = { ...found, path: 'C:/synthetic/rescan.exe' }
  await resolve(2, catalog([current], []))
  await advanced.getByText(current.path).waitFor()
  await resolve(1, catalog())
  await settleRender()
  assert.equal(await advanced.getByText(current.path).count(), 1)

  await page.evaluate(() => { window.rescanGate = new Promise(resolve => { window.finishRescan = resolve }) })
  await focus()
  await waitCount(4)
  assert.equal(await register.isEnabled(), true)
  await register.click()
  await page.waitForFunction(() => window.rescans === 2)
  await resolve(3, catalog())
  await settleRender()
  assert.equal(await advanced.getByText(current.path).count(), 1)
  await page.evaluate(() => window.finishRescan())
  await waitCount(5)
  await resolve(4, catalog([found], []))
  await advanced.getByText(found.path).waitFor()
})

test('installer completion cannot replace the catalog read after explicit registration', async (t) => {
  const { page, advanced, openAdvanced, waitCount, resolve, focus, settleRender, runInstall, finishInstall } = await setup(t)
  await waitCount(1)
  await resolve(0, catalog())
  await openAdvanced()
  await advanced.getByRole('button', { name: 'Install', exact: true }).click()
  const session = await runInstall(advanced)

  await page.evaluate(() => { window.rescanGate = new Promise(resolve => { window.finishRescan = resolve }) })
  await page.getByTestId('setup-rescan').click()
  await page.waitForFunction(() => window.rescans === 1)

  await finishInstall(session)
  await advanced.getByTestId('install-done').waitFor()
  await focus()
  await settleRender()
  const beforeRegistration = await page.evaluate(() => window.requests.length)
  if (beforeRegistration > 1) await resolve(1, catalog([{ ...found, agent_id: null, enabled: false }], []))
  await page.evaluate(() => window.finishRescan())
  await waitCount(beforeRegistration + 1)
  await resolve(beforeRegistration, catalog([found], []))
  await page.waitForFunction(() => document.querySelector('[aria-label="Devin Windows enabled"]')?.getAttribute('aria-checked') === 'true')
  // 등록됐다 - 꺼진 Set default 의 까닭(`Enable to register in Nabla` 툴팁)이 없다. 그 안내는 줄 글이 아니라 툴팁이다
  assert.equal(await advanced.getByText('Enable to register in Nabla', { exact: false }).count(), 0)
  const setDefault = await openMore(page, advanced)
  assert.equal(await setDefault.getAttribute('title'), null)
  assert.equal(await setDefault.isEnabled(), true)
  assert.equal(beforeRegistration, 1)
})

test('Advanced save errors put technical server text in collapsed Details', async (t) => {
  const { page, advanced, openAdvanced, waitCount, resolve } = await setup(t)
  await waitCount(1)
  await resolve(0, catalog([found], []))
  await openAdvanced()
  await (await openMore(page, advanced)).click()
  await page.waitForFunction(() => window.writes.length === 1)
  const original = 'HTTP 500 · RuntimeError: failed to write C:/synthetic/agents.json'
  await page.evaluate(message => window.writeFailures[0](Object.assign(new Error(message), { status: 500 })), original)
  const error = advanced.getByRole('alert')
  await error.waitFor()
  assert.match(await error.locator('.notice-title').textContent(), /save the agent settings/i)
  const raw = error.getByText(original, { exact: true })
  assert.equal(await raw.isVisible(), false)
  await error.getByText('Details', { exact: true }).click()
  await error.getByText('Original message', { exact: true }).click()
  await raw.waitFor()
})

test('late Advanced settings response preserves newer installation and registration data', async (t) => {
  const { page, advanced, openAdvanced, waitCount, resolve, focus, settleRender } = await setup(t)
  const current = { ...found, enabled: false, path: 'C:/synthetic/new-devin.exe' }
  await waitCount(1)
  await resolve(0, catalog([found], []))
  await openAdvanced()
  await (await openMore(page, advanced)).click()
  await page.waitForFunction(() => window.writes.length === 1)
  await focus()
  await waitCount(2)
  await resolve(1, catalog([current], []))
  await advanced.getByText(current.path).waitFor()
  await page.evaluate(value => window.writes[0](value), catalog([{ ...found, default: true }], []))
  await settleRender()
  assert.equal(await advanced.getByText(current.path).count(), 1)
  assert.equal(await advanced.getByRole('switch').getAttribute('aria-checked'), 'false')
  await waitCount(3)
  await resolve(2, catalog([current], []))
})

test('late account add response preserves the newer catalog and shows the added account', async (t) => {
  const { page, advanced, openAdvanced, pick, waitCount, resolve, focus } = await setup(t)
  const claude = { ...found, id: 'claude', name: 'Claude Code', path: 'C:/synthetic/claude.exe', agent_id: 'claude', accounts_supported: true }
  await waitCount(1)
  await resolve(0, catalog([claude], []))
  await pick('sub-claude')
  await page.getByTestId('connect-sub-claude-add-account').click()
  await page.waitForFunction(() => window.registrations.length === 1)
  await focus()
  await waitCount(2)
  const current = catalog([claude, found], [])
  await resolve(1, current)
  await openAdvanced()
  await advanced.getByText(found.path, { exact: true }).first().waitFor()
  await page.evaluate(value => window.registrations[0](value), {
    ...catalog([{ ...claude, agents: [{ id: 'claude-work', name: 'Claude Work', account: { label: 'Work' } }] }], []),
    account_id: 'claude-work',
  })
  await waitCount(3)
  assert.equal(await advanced.getByTestId('installed-agent').count(), 2)
  await pick('sub-claude')
  await page.getByTestId('connect-account-claude-work').waitFor()
  await resolve(2, current)
})

test('shared catalog failure renders one ErrorState with collapsed Details', async (t) => {
  const { page, advanced, openAdvanced, waitCount, reject } = await setup(t)
  await waitCount(1)
  await openAdvanced()
  const original = 'HTTP 500 · RuntimeError: synthetic catalog scan failure'
  await reject(0, original)
  const error = page.getByTestId('connect-catalog-error')
  await error.waitFor()
  assert.equal(await error.getAttribute('data-tone'), 'err')
  assert.equal(await page.getByRole('alert').count(), 1)
  assert.equal(await advanced.getByRole('alert').count(), 0)
  const details = error.locator('details.notice-detail')
  assert.equal(await details.getAttribute('open'), null)
  await details.getByText('Details', { exact: true }).click()
  await details.getByText('Original message', { exact: true }).click()
  assert.equal(await details.getByText(original, { exact: true }).isVisible(), true)
  await error.getByRole('button', { name: 'Retry' }).click()
  await waitCount(2)
})
