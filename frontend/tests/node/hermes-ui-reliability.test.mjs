// Hermes UI reliability (PR #910) — pure models + isolated React surfaces (no real HTTP, CLI, auth, or backend).
import assert from 'node:assert/strict'
import { mkdir, readFile } from 'node:fs/promises'
import path from 'node:path'
import test, { after, before, describe } from 'node:test'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
import { chromium } from 'playwright'
import { providerRowState, subscriptionRows } from '../../src/features/agent-hub/connect/connectModel.js'
import { hermesConnectView, hermesInstallEvidence, selectedProfileOf } from '../../src/features/agent-hub/connect/hermesConnectModel.js'

const FRONTEND_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const source = (file) => JSON.stringify(path.join(FRONTEND_DIR, 'src', file))
const ORIGIN = 'http://hermes-ui.test'
const SHOT_DIR = process.env.NABLA_HERMES_RELIABILITY_SHOTS
  ? path.join(FRONTEND_DIR, 'test-results', 'hermes-reliability')
  : null

const HERMES_OFFER = { id: 'hermes', name: 'Hermes', install: 'synthetic hermes install', website: 'https://example.invalid' }
const HERMES_FOUND = { id: 'hermes', name: 'Hermes', location: 'Windows', path: 'C:/synthetic/hermes.exe', agent_id: 'hermes', enabled: true }
const catalog = (installed = [], available = [HERMES_OFFER], errors = []) => ({ installed, available, errors, distros: [], logins: {} })
const hermesRow = (cat, registered = true) => subscriptionRows(
  cat,
  registered ? [{ id: 'hermes', name: 'Hermes', harness_id: 'hermes', runtime: 'cli', enabled: true }] : [],
).find((r) => r.id === 'hermes')

describe('Hermes pure UI models', () => {
  test('disconnect and status errors map to their own retry operation, never Connect', () => {
    const disc = hermesConnectView(
      { installed: true, connected: true, selected_profile: 'work', profiles: [{ name: 'personal' }, { name: 'work' }] },
      { error: new Error('Disk busy'), errorOp: 'disconnect' },
    )
    assert.equal(disc.stage, 'failed')
    assert.equal(disc.title, "Couldn't disconnect Hermes")
    assert.equal(disc.retryOp, 'disconnect')
    assert.equal(disc.primaryLabel, 'Retry disconnect')

    const st = hermesConnectView(null, { error: new Error('Timed out'), errorOp: 'status' })
    assert.equal(st.stage, 'failed')
    assert.equal(st.title, "Couldn't check Hermes")
    assert.equal(st.retryOp, 'status')

    const conn = hermesConnectView(
      { installed: true, connected: false, selected_profile: 'personal', profiles: [{ name: 'personal' }] },
      { error: { error: { title: "Couldn't finish connecting Hermes", guidance: 'Try again.', action: 'retry' } }, errorOp: 'connect' },
    )
    assert.equal(conn.stage, 'failed')
    assert.equal(conn.retryOp, 'connect')
  })

  test('selectedProfileOf preserves explicit returned selected_profile without drifting to profiles[0]', () => {
    const status = {
      installed: true,
      connected: true,
      selected_profile: 'work',
      profiles: [{ id: 'p1', name: 'personal', active: true }, { id: 'p2', name: 'work', active: false }],
    }
    assert.equal(selectedProfileOf(status, 'personal', { preferStatus: true }), 'work')
    assert.equal(selectedProfileOf(status, '', { preferStatus: false }), 'work')
    // User's valid in-flight selection is kept until a new explicit status takes precedence
    assert.equal(selectedProfileOf(status, 'personal', { preferStatus: false }), 'personal')
    // Explicit selected_profile is preserved even if it is not listed first
    assert.equal(
      selectedProfileOf({ selected_profile: 'custom', profiles: [{ name: 'personal', active: true }] }, '', { preferStatus: true }),
      'custom',
    )
  })

  test('Hermes installation-status display semantics align with #911 stable presence/checking/unknown', () => {
    // Positive catalog evidence (native or WSL) is never overridden by negative registration status
    const presentNative = hermesRow(catalog([HERMES_FOUND], []))
    const conflictNative = providerRowState(presentNative, { installed: false, logged_in: false }, { loaded: true, catalogPhase: 'ready' })
    assert.equal(conflictNative.state, 'unknown')
    assert.equal(conflictNative.meta, 'Installed · Status unavailable')
    assert.equal(conflictNative.action, null)

    const presentWsl = hermesRow(catalog([{ ...HERMES_FOUND, distro: 'Ubuntu' }], []))
    const conflictWsl = providerRowState(presentWsl, { installed: false, logged_in: null }, { loaded: true, catalogPhase: 'ready' })
    assert.equal(conflictWsl.state, 'unknown')
    assert.equal(conflictWsl.meta, 'Installed · Status unavailable')
    assert.equal(conflictWsl.action, null)

    // Removed registration with positive catalog evidence stays removed instead of Install
    const removedPresent = providerRowState({ ...presentNative, removed: true }, { installed: false, logged_in: true }, { loaded: true, catalogPhase: 'ready' })
    assert.equal(removedPresent.state, 'removed')
    assert.equal(removedPresent.meta, 'Installed · Status unavailable')
    assert.equal(removedPresent.action, null)

    // Checking & unknown catalog phases never show Install
    const absent = hermesRow(catalog())
    const checking = providerRowState(absent, { installed: false }, { loaded: true, catalogPhase: 'checking' })
    assert.equal(checking.state, 'checking')
    assert.equal(checking.meta, 'Checking installation')
    assert.equal(checking.action, null)

    const unknownPhase = providerRowState(absent, { installed: false }, { loaded: true, catalogPhase: 'unknown' })
    assert.equal(unknownPhase.state, 'unknown')
    assert.equal(unknownPhase.meta, 'Installation unknown')
    assert.equal(unknownPhase.action, null)

    // Incomplete scan never claims confirmed Not installed
    const partial = hermesRow(catalog([], [HERMES_OFFER], ['WSL scan failed']), false)
    const partialView = providerRowState(partial, undefined, { loaded: true, catalogPhase: 'ready' })
    assert.equal(partialView.state, 'unknown')
    assert.equal(partialView.meta, 'Installation unknown')
    assert.equal(partialView.action, null)

    // Unknown installer (not in catalog at all) without positive status stays Installation unknown
    const omitted = hermesRow(catalog([], []), false)
    const omittedView = providerRowState(omitted, undefined, { loaded: true, catalogPhase: 'ready' })
    assert.equal(omittedView.state, 'unknown')
    assert.equal(omittedView.meta, 'Installation unknown')
    assert.equal(omittedView.action, null)

    // Confirmed absent (in available, ready, complete scan, no positive evidence) shows Install
    const confirmedAbsent = providerRowState(absent, { installed: false }, { loaded: true, catalogPhase: 'ready' })
    assert.equal(confirmedAbsent.state, 'not-installed')
    assert.equal(confirmedAbsent.action?.kind, 'install')

    // Connected Hermes displays explicit selected_profile when provided
    const connected = providerRowState(presentNative, { installed: true, logged_in: null }, {
      loaded: true, catalogPhase: 'ready', hermesConnected: true, hermesProfile: 'work', hermesInstalled: true,
    })
    assert.equal(connected.state, 'connected')
    assert.equal(connected.meta, 'Connected as personal agent · work')
    assert.equal(connected.action, null)

    // Card model distinguishes unknown installation from confirmed not-installed
    const unknownCard = hermesConnectView({ installed: null, connected: false, profiles: [] })
    assert.equal(unknownCard.stage, 'unknown')
    assert.equal(unknownCard.title, 'Installation unknown')

    // Stale retained positive catalog after fetch failure (catalogPhase === 'unknown') is never displayed as fresh/ready
    const unregPresent = hermesRow(catalog([{ ...HERMES_FOUND, agent_id: null }], []), false)
    const stalePositiveUnreg = providerRowState(unregPresent, undefined, { loaded: true, catalogPhase: 'unknown' })
    assert.equal(stalePositiveUnreg.state, 'unknown')
    assert.equal(stalePositiveUnreg.meta, 'Installed · Status unavailable')
    assert.equal(stalePositiveUnreg.action, null)

    const stalePositiveReg = providerRowState(presentNative, { installed: null, logged_in: null }, { loaded: true, catalogPhase: 'unknown' })
    assert.equal(stalePositiveReg.state, 'unknown')
    assert.equal(stalePositiveReg.meta, 'Installed · Status unavailable')
    assert.equal(stalePositiveReg.action, null)

    const staleAbsentReg = providerRowState(absent, { installed: null, logged_in: null }, { loaded: true, catalogPhase: 'unknown' })
    assert.equal(staleAbsentReg.state, 'unknown')
    assert.equal(staleAbsentReg.meta, 'Installation unknown')
    assert.equal(staleAbsentReg.action, null)

    // Positive catalog + negative hermesInstalled stays Installed · Status unavailable (never Install)
    const conflictHermes = providerRowState(presentNative, { installed: true, logged_in: null }, {
      loaded: true, catalogPhase: 'ready', hermesInstalled: false,
    })
    assert.equal(conflictHermes.state, 'unknown')
    assert.equal(conflictHermes.meta, 'Installed · Status unavailable')
    assert.equal(conflictHermes.action, null)
  })

  test('hermesInstallEvidence reads the same positive/unknown/checking catalog evidence as the provider row', () => {
    const presentNative = hermesRow(catalog([HERMES_FOUND], []))
    const presentWsl = hermesRow(catalog([{ ...HERMES_FOUND, distro: 'Ubuntu' }], []))
    const absent = hermesRow(catalog())
    const partial = hermesRow(catalog([], [HERMES_OFFER], ['WSL scan failed']), false)
    const no = { installed: false }
    const cases = [
      // Positive catalog (native or WSL) or subStatus is never overridden by negative hermesStatus
      [{ hermesStatus: no, hermesStatusPhase: 'ready', subRow: presentNative, catalogPhase: 'ready' }, 'installed-unavailable', 'Installed · Status unavailable'],
      [{ hermesStatus: no, hermesStatusPhase: 'ready', subRow: presentWsl, catalogPhase: 'ready' }, 'installed-unavailable', 'Installed · Status unavailable'],
      [{ hermesStatus: no, hermesStatusPhase: 'ready', subRow: absent, subStatus: { installed: true }, catalogPhase: 'ready' }, 'installed-unavailable', 'Installed · Status unavailable'],
      // Checking or unknown catalog / incomplete scan blocks premature Not installed
      [{ hermesStatus: no, hermesStatusPhase: 'ready', subRow: null, catalogPhase: 'checking' }, 'checking', 'Checking installation'],
      [{ hermesStatus: no, hermesStatusPhase: 'ready', subRow: absent, catalogPhase: 'unknown' }, 'unknown', 'Installation unknown'],
      [{ hermesStatus: no, hermesStatusPhase: 'ready', subRow: partial, catalogPhase: 'ready' }, 'unknown', 'Installation unknown'],
      // Stale retained positive catalog with unavailable hermesStatus is not shown as fresh/ready
      [{ hermesStatus: null, hermesStatusPhase: 'unknown', subRow: presentNative, catalogPhase: 'unknown' }, 'installed-unavailable', 'Installed · Status unavailable'],
      // Confirmed absent (ready, complete scan, no positive evidence, explicit false)
      [{ hermesStatus: no, hermesStatusPhase: 'ready', subRow: absent, catalogPhase: 'ready' }, 'absent', 'Not installed on this computer'],
      [{ hermesStatus: { installed: true, connected: true, selected_profile: 'work' }, hermesStatusPhase: 'ready', subRow: presentNative, catalogPhase: 'ready' }, 'installed', 'Installed'],
    ]
    for (const [inputs, kind, label] of cases) assert.deepEqual(hermesInstallEvidence(inputs), { kind, label })
  })

  test('hermesConnectView honors shared installation evidence and withholds Install CTA unless absence is confirmed', () => {
    const negStatus = { installed: false, connected: false, profiles: [] }
    const partial = hermesRow(catalog([], [HERMES_OFFER], ['WSL scan failed']), false)
    const absent = hermesRow(catalog())
    const presentWsl = hermesRow(catalog([{ ...HERMES_FOUND, distro: 'Ubuntu' }], []))

    // Unknown evidence (incomplete scan or failed catalog) never claims not-installed or offers Install
    const unknownEv = hermesInstallEvidence({ hermesStatus: negStatus, hermesStatusPhase: 'ready', subRow: partial, catalogPhase: 'ready' })
    const unknownPanel = hermesConnectView(negStatus, { installEvidence: unknownEv })
    assert.equal(unknownPanel.stage, 'unknown')
    assert.equal(unknownPanel.title, 'Installation unknown')
    assert.equal(unknownPanel.action, 'recheck')

    // Checking evidence stays Checking installation with no Install CTA
    const checkingEv = hermesInstallEvidence({ hermesStatus: negStatus, hermesStatusPhase: 'ready', subRow: null, catalogPhase: 'checking' })
    const checkingPanel = hermesConnectView(negStatus, { installEvidence: checkingEv })
    assert.equal(checkingPanel.stage, 'checking')
    assert.equal(checkingPanel.title, 'Checking installation')
    assert.equal(checkingPanel.action, null)

    // Positive WSL catalog conflicting with negative hermesStatus shows Installed · Status unavailable (no Install CTA)
    const positiveConflictEv = hermesInstallEvidence({ hermesStatus: negStatus, hermesStatusPhase: 'ready', subRow: presentWsl, catalogPhase: 'ready' })
    const positiveConflictPanel = hermesConnectView(negStatus, { installEvidence: positiveConflictEv })
    assert.equal(positiveConflictPanel.stage, 'unknown')
    assert.equal(positiveConflictPanel.title, 'Installed · Status unavailable')
    assert.equal(positiveConflictPanel.action, 'recheck')

    // Confirmed absence preserves the existing not-installed flow and Install CTA
    const absentEv = hermesInstallEvidence({ hermesStatus: negStatus, hermesStatusPhase: 'ready', subRow: absent, catalogPhase: 'ready' })
    const absentPanel = hermesConnectView(negStatus, { installEvidence: absentEv })
    assert.equal(absentPanel.stage, 'not-installed')
    assert.equal(absentPanel.title, "Hermes isn't installed yet")
    assert.equal(absentPanel.action, 'install')

    // Error with action='install' replaces misleading missing/Install title, body, and CTA when evidence is unknown/checking/installed-unavailable,
    // while preserving confirmed-absence title, body, and install CTA.
    const installErr = { error: { title: "Hermes isn't installed yet", guidance: 'Install Hermes on this computer, then try again.', action: 'install' } }
    const errUnknown = hermesConnectView(negStatus, { error: installErr, errorOp: 'connect', installEvidence: unknownEv })
    assert.equal(errUnknown.stage, 'failed')
    assert.equal(errUnknown.title, 'Installation unknown')
    assert.match(errUnknown.detail, /Couldn't confirm whether Hermes is installed/)
    assert.doesNotMatch(errUnknown.detail, /Install Hermes/i)
    assert.equal(errUnknown.action, 'retry')
    assert.equal(errUnknown.retryOp, 'status')

    const errChecking = hermesConnectView(negStatus, { error: installErr, errorOp: 'connect', installEvidence: checkingEv })
    assert.equal(errChecking.stage, 'failed')
    assert.equal(errChecking.title, 'Checking installation')
    assert.match(errChecking.detail, /Checking whether Hermes is installed/)
    assert.doesNotMatch(errChecking.detail, /Install Hermes/i)
    assert.equal(errChecking.action, 'retry')

    const errUnavailable = hermesConnectView(negStatus, { error: installErr, errorOp: 'connect', installEvidence: positiveConflictEv })
    assert.equal(errUnavailable.stage, 'failed')
    assert.equal(errUnavailable.title, 'Installed · Status unavailable')
    assert.match(errUnavailable.detail, /couldn't read its connection status/)
    assert.doesNotMatch(errUnavailable.detail, /Install Hermes/i)
    assert.equal(errUnavailable.action, 'retry')

    const errAbsent = hermesConnectView(negStatus, { error: installErr, errorOp: 'connect', installEvidence: absentEv })
    assert.equal(errAbsent.stage, 'failed')
    assert.equal(errAbsent.title, "Hermes isn't installed yet")
    assert.equal(errAbsent.detail, 'Install Hermes on this computer, then try again.')
    assert.equal(errAbsent.action, 'install')
  })
})

describe('Isolated React Hermes UI reliability', () => {
  let bundle = ''
  let cssText = ''
  let browser = null

  before(async () => {
    const entry = [
      "import React from 'react'",
      "import { createRoot } from 'react-dom/client'",
      `import HermesConnectCard from ${source('features/agent-hub/connect/HermesConnectCard.jsx')}`,
      `import ConnectSettings from ${source('features/agent-hub/connect/ConnectSettings.jsx')}`,
      `import Automations from ${source('tabs/Automations.jsx')}`,
      `import { refreshAgentRoutines } from ${source('lib/liveData.js')}`,
      'let root = null',
      'const mount = (el) => { if (!root) root = createRoot(document.getElementById("root")); root.render(el) }',
      'window.__T__ = {',
      '  refreshRoutines: () => refreshAgentRoutines(true),',
      '  mountCard(props = {}) { mount(React.createElement("div", { className: "p-6 max-w-xl" }, React.createElement(HermesConnectCard, props))) },',
      '  mountConnect(props = {}) { mount(React.createElement("div", { className: "p-6 max-w-2xl" }, React.createElement(ConnectSettings, { parts: ["subscriptions", "bots"], ...props }))) },',
      '  unmount() { mount(null) },',
      '  mountAutomations() { mount(React.createElement("div", { className: "h-screen" }, React.createElement(Automations, { active: true }))) },',
      '}',
    ].join('\n')
    const built = await build({
      stdin: { contents: entry, resolveDir: FRONTEND_DIR, loader: 'jsx' },
      bundle: true, write: false, format: 'iife', platform: 'browser', jsx: 'automatic', outdir: 'out',
      external: ['@nabla-engine/web/native'],
      loader: { '.css': 'empty', '.svg': 'dataurl', '.png': 'dataurl', '.woff2': 'empty', '.woff': 'empty', '.ttf': 'empty' },
      define: { 'import.meta.glob': 'emptyGlob', 'import.meta.env': '{}', 'process.env.NODE_ENV': '"production"' },
      banner: { js: 'const emptyGlob = () => ({});' },
      nodePaths: [path.join(FRONTEND_DIR, 'node_modules')],
    })
    bundle = built.outputFiles.find((file) => file.path.endsWith('.js')).text
    if (SHOT_DIR) {
      await mkdir(SHOT_DIR, { recursive: true })
      const { compile } = await import('@tailwindcss/node')
      const { Scanner } = await import('@tailwindcss/oxide')
      const base = path.join(FRONTEND_DIR, 'src')
      const compiled = await compile(await readFile(path.join(base, 'index.css'), 'utf8'), { base, onDependency() {} })
      const scanner = new Scanner({ sources: [{ base, pattern: '**/*.{js,jsx}', negated: false }] })
      cssText = compiled.build(scanner.scan())
    }
    browser = await chromium.launch({ headless: true })
  })

  after(async () => { if (browser) await browser.close() })

  // 두 칸 화면(D760)에서 Hermes 는 한 항목이다 - 이 PC 에 있으면 왼쪽 줄, 없으면 Add provider 의 타일이다
  async function pickHermes(page) {
    const row = page.getByTestId('connect-pick-sub-hermes')
    const tile = page.getByTestId('connect-tile-sub-hermes')
    const add = page.getByTestId('connect-add')
    await row.or(add).first().waitFor()
    if (!(await row.count())) { await add.click(); await row.or(tile).waitFor() }
    await (await row.count() ? row.locator('[data-list-row-trigger]') : tile).click()
  }
  const hermesSays = (page, text) => page.waitForFunction((text) => document.querySelector('[data-testid="connect-sub-hermes-meta"]')?.textContent === text, text)
  const hermesCard = (page, stage) => page.waitForFunction((stage) => document.querySelector('[data-testid="hermes-connect-card"]')?.dataset.stage === stage, stage)

  async function openHarness(t, apiHandler) {
    const page = await browser.newPage({ viewport: { width: 1200, height: 800 } })
    page.setDefaultTimeout(6000)
    t.after(() => page.close())
    await page.routeWebSocket('**/*', (ws) => ws.close())
    await page.route('**/*', (route) => {
      const url = new URL(route.request().url())
      if (url.origin !== ORIGIN) return route.abort()
      if (url.pathname === '/') {
        return route.fulfill({ contentType: 'text/html', body: '<!doctype html><html><head></head><body><div id="root"></div></body></html>' })
      }
      return apiHandler(route, url)
    })
    await page.goto(`${ORIGIN}/`)
    if (cssText) await page.addStyleTag({ content: cssText })
    await page.addScriptTag({ content: bundle })
    return page
  }

  test('HermesConnectCard retries Disconnect on disconnect failure (never Connect) and preserves explicit selected_profile', async (t) => {
    const calls = []
    let failDisconnect = true
    const connectedStatus = {
      installed: true,
      state: 'connected',
      connected: true,
      mcp_configured: true,
      connection_id: 'hermes',
      personal_agent_id: 'hermes',
      roster_agent_id: 'hermes',
      selected_profile: 'work',
      profiles: [
        { id: 'p1', name: 'personal', active: true, job_count: 2 },
        { id: 'p2', name: 'work', active: false, job_count: 1 },
      ],
      allowed_agents: ['claude', 'codex'],
      chat_ready: false,
    }
    const disconnectedStatus = {
      ...connectedStatus,
      state: 'not_connected',
      connected: false,
      mcp_configured: false,
      connection_id: null,
      personal_agent_id: null,
      selected_profile: 'work',
    }

    const page = await openHarness(t, (route, url) => {
      const method = route.request().method()
      calls.push(`${method} ${url.pathname}`)
      if (url.pathname === '/api/hermes/connect/status') return route.fulfill({ json: connectedStatus })
      if (url.pathname === '/api/hermes/disconnect') {
        if (failDisconnect) {
          failDisconnect = false
          return route.fulfill({ status: 502, json: { error: { code: 'disconnect_failed', title: "Couldn't disconnect Hermes", guidance: 'Hermes was busy. Try disconnecting again.' } } })
        }
        return route.fulfill({ json: disconnectedStatus })
      }
      if (url.pathname === '/api/hermes/connect') {
        return route.fulfill({ status: 500, json: { detail: 'Should never call connect during disconnect retry' } })
      }
      return route.fulfill({ json: {} })
    })

    await page.evaluate(() => window.__T__.mountCard())
    await page.waitForFunction(() => document.querySelector('[data-testid="hermes-connect-card"]')?.dataset.stage === 'connected')
    assert.equal(await page.getByTestId('hermes-connect-step').textContent(), 'Hermes is connected')
    assert.match(await page.getByTestId('hermes-connect-detail').textContent(), /Profile: work/)
    assert.equal(await page.getByTestId('hermes-connect-profile').inputValue(), 'work')

    // Click Disconnect -> fails -> shows disconnect error with retryOp=disconnect
    await page.getByTestId('hermes-connect-disconnect').click()
    const errBox = page.getByTestId('hermes-connect-error')
    await errBox.waitFor()
    assert.equal(await errBox.getAttribute('data-retry-op'), 'disconnect')
    assert.match(await errBox.innerText(), /Couldn't disconnect Hermes/)
    assert.equal(await page.getByTestId('hermes-connect-go').count(), 0)
    if (SHOT_DIR) await page.screenshot({ path: path.join(SHOT_DIR, 'disconnect-failure-retry.png') })

    // Click Retry -> invokes POST /api/hermes/disconnect (NEVER /api/hermes/connect) and preserves profile 'work'
    await errBox.getByRole('button', { name: 'Retry' }).click()
    await page.waitForFunction(() => document.querySelector('[data-testid="hermes-connect-card"]')?.dataset.stage === 'ready')
    assert.equal(await page.getByTestId('hermes-connect-profile').inputValue(), 'work')
    assert.equal(calls.filter((c) => c === 'POST /api/hermes/disconnect').length, 2)
    assert.equal(calls.filter((c) => c === 'POST /api/hermes/connect').length, 0)
  })

  test('ConnectSettings preserves Hermes selected_profile and #911 stable presence when status conflicts with catalog', async (t) => {
    const page = await openHarness(t, (route, url) => {
      if (url.pathname === '/api/agent-catalog') return route.fulfill({ json: catalog([HERMES_FOUND], []) })
      if (url.pathname === '/api/registry/roster') {
        return route.fulfill({ json: { agents: [{ id: 'hermes', name: 'Hermes', harness_id: 'hermes', runtime: 'cli', enabled: true, agent_class: 'base' }] } })
      }
      if (url.pathname === '/api/registry/models') return route.fulfill({ json: [] })
      if (url.pathname === '/api/registry/roster/hermes/status') {
        // Negative registration status conflicts with positive catalog presence
        return route.fulfill({ json: { installed: false, logged_in: false } })
      }
      if (url.pathname === '/api/connections') return route.fulfill({ json: { connections: [], remote_mcp: null } })
      if (url.pathname === '/api/hermes/connect/status') {
        return route.fulfill({
          json: {
            installed: true, state: 'not_connected', connected: false, selected_profile: 'work',
            profiles: [{ id: 'p1', name: 'personal', active: true }, { id: 'p2', name: 'work', active: false }],
            allowed_agents: [],
          },
        })
      }
      if (url.pathname === '/api/engine/status') return route.fulfill({ json: null })
      return route.fulfill({ json: {} })
    })

    await page.evaluate(() => window.__T__.mountConnect())
    await pickHermes(page)
    // Positive catalog presence is not overridden into Install by status.installed === false
    await hermesSays(page, 'Status unavailable')
    const action = page.getByTestId('connect-sub-hermes-action')
    assert.equal(await action.textContent(), 'Connect')
    // The connection card opens on the explicit selected_profile 'work', not on the active one
    await action.click()
    await hermesCard(page, 'ready')
    assert.equal(await page.getByTestId('hermes-connect-profile').inputValue(), 'work')
    assert.equal(await action.count(), 0)
    if (SHOT_DIR) await page.screenshot({ path: path.join(SHOT_DIR, 'connect-hermes-presence.png') })
  })

  test('ConnectSettings Hermes honors positive WSL, checking, and failed catalog evidence', async (t) => {
    // 1. Positive WSL catalog vs negative hermesConnectStatus -> Status unavailable, never Not installed
    const page1 = await openHarness(t, (route, url) => {
      if (url.pathname === '/api/agent-catalog') return route.fulfill({ json: catalog([{ ...HERMES_FOUND, distro: 'Ubuntu' }], []) })
      if (url.pathname === '/api/registry/roster') {
        return route.fulfill({ json: { agents: [{ id: 'hermes', name: 'Hermes', harness_id: 'hermes', runtime: 'cli', enabled: true, agent_class: 'base' }] } })
      }
      if (url.pathname === '/api/registry/models') return route.fulfill({ json: [] })
      if (url.pathname === '/api/registry/roster/hermes/status') return route.fulfill({ json: { installed: false, logged_in: false } })
      if (url.pathname === '/api/connections') return route.fulfill({ json: { connections: [], remote_mcp: null } })
      if (url.pathname === '/api/hermes/connect/status') {
        return route.fulfill({ json: { installed: false, state: 'not_installed', connected: false, profiles: [], allowed_agents: [] } })
      }
      if (url.pathname === '/api/engine/status') return route.fulfill({ json: null })
      return route.fulfill({ json: {} })
    })

    await page1.evaluate(() => window.__T__.mountConnect())
    await pickHermes(page1)
    await hermesSays(page1, 'Status unavailable')
    assert.equal(await page1.getByTestId('connect-pick-sub-hermes').locator('.list-row-meta').textContent(), 'Status unavailable')
    // Opening the Hermes panel in this conflicting state must also show Installed · Status unavailable (never Install)
    assert.equal(await page1.getByTestId('connect-sub-hermes-action').textContent(), 'Connect')
    await page1.getByTestId('connect-sub-hermes-action').click()
    await hermesCard(page1, 'unknown')
    assert.equal(await page1.getByTestId('hermes-connect-step').textContent(), 'Installed · Status unavailable')
    assert.equal(await page1.getByTestId('hermes-connect-install').count(), 0)

    // 2. Pending catalog -> Checking; failed catalog -> Installation unknown (never Not installed); retry clean absent -> Not installed
    let releaseFirstCatalog = null
    let catalogAttempt = 0
    const page2 = await openHarness(t, async (route, url) => {
      if (url.pathname === '/api/agent-catalog') {
        catalogAttempt += 1
        if (catalogAttempt === 1) {
          await new Promise((resolve) => { releaseFirstCatalog = resolve })
          return route.fulfill({ status: 503, json: { detail: 'Catalog offline' } })
        }
        return route.fulfill({ json: catalog([], [HERMES_OFFER]) })
      }
      if (url.pathname === '/api/registry/roster') return route.fulfill({ json: { agents: [] } })
      if (url.pathname === '/api/registry/models') return route.fulfill({ json: [] })
      if (url.pathname === '/api/connections') return route.fulfill({ json: { connections: [], remote_mcp: null } })
      if (url.pathname === '/api/hermes/connect/status') {
        return route.fulfill({ json: { installed: false, state: 'not_installed', connected: false, profiles: [], allowed_agents: [] } })
      }
      if (url.pathname === '/api/engine/status') return route.fulfill({ json: null })
      return route.fulfill({ json: {} })
    })

    await page2.evaluate(() => window.__T__.mountConnect())
    await page2.getByTestId('connect-checking').waitFor()
    assert.equal(await page2.getByTestId('connect-pick-sub-hermes').count(), 0)
    assert.equal(await page2.getByTestId('connect-add').count(), 0)            // 무엇이 없는지 아직 모른다

    releaseFirstCatalog()
    const failure = page2.getByTestId('connect-catalog-error')
    await failure.waitFor()
    await pickHermes(page2)
    await hermesSays(page2, 'Installation unknown')
    assert.equal(await page2.getByTestId('connect-sub-hermes-action').textContent(), 'Connect')

    await failure.getByRole('button', { name: 'Retry' }).click()
    await page2.waitForFunction(() => document.querySelector('[data-testid="connect-sub-hermes-action"]')?.textContent === 'Install')
    assert.equal(await failure.count(), 0)
    assert.equal(await page2.getByTestId('connect-pick-sub-hermes').count(), 0)
  })

  test('ConnectSettings never displays a stale retained catalog as fresh/ready after a refresh failure', async (t) => {
    let catalogAttempt = 0
    let releaseRefresh = null
    let failRefresh = true
    const connectedStatus = {
      installed: true,
      state: 'connected',
      connected: true,
      mcp_configured: true,
      connection_id: 'hermes',
      personal_agent_id: 'hermes',
      roster_agent_id: 'hermes',
      selected_profile: 'work',
      profiles: [{ id: 'p1', name: 'work', active: true }],
      allowed_agents: ['claude'],
    }
    const absentAfterDisconnect = {
      installed: false,
      state: 'not_installed',
      connected: false,
      mcp_configured: false,
      connection_id: null,
      personal_agent_id: null,
      roster_agent_id: null,
      selected_profile: null,
      profiles: [],
      allowed_agents: [],
    }
    let currentHermesStatus = connectedStatus

    const page = await openHarness(t, async (route, url) => {
      if (url.pathname === '/api/agent-catalog') {
        catalogAttempt += 1
        if (catalogAttempt === 1) return route.fulfill({ json: catalog([], [HERMES_OFFER]) })
        if (failRefresh) {
          failRefresh = false
          await new Promise((resolve) => { releaseRefresh = resolve })
          return route.fulfill({ status: 503, json: { detail: 'Refresh failed' } })
        }
        return route.fulfill({ json: catalog([], [HERMES_OFFER]) })
      }
      if (url.pathname === '/api/registry/roster') return route.fulfill({ json: { agents: [] } })
      if (url.pathname === '/api/registry/models') return route.fulfill({ json: [] })
      if (url.pathname === '/api/connections') return route.fulfill({ json: { connections: [], remote_mcp: null } })
      if (url.pathname === '/api/hermes/connect/status') return route.fulfill({ json: currentHermesStatus })
      if (url.pathname === '/api/hermes/disconnect') {
        currentHermesStatus = absentAfterDisconnect
        return route.fulfill({ json: absentAfterDisconnect })
      }
      if (url.pathname === '/api/engine/status') return route.fulfill({ json: null })
      return route.fulfill({ json: {} })
    })

    const word = page.getByTestId('connect-pick-sub-hermes').locator('.list-row-meta')
    const action = page.getByTestId('connect-sub-hermes-action')
    const failure = page.getByTestId('connect-catalog-error')
    await page.evaluate(() => window.__T__.mountConnect())
    await pickHermes(page)
    await hermesSays(page, 'Connected as personal agent · work')
    assert.equal(await word.textContent(), 'Connected')

    // Open HermesConnectCard and disconnect -> triggers catalogChanged() -> loadCatalog(true) while retaining previous catalog
    assert.equal(await action.textContent(), 'Manage')
    await action.click()
    await page.getByTestId('hermes-connect-disconnect').click()

    // While refresh is in flight, stale retained absent catalog must show Checking (not Install / Not installed)
    await hermesSays(page, 'Checking')
    await page.getByTestId('hermes-connect-close').click()
    await page.getByTestId('hermes-connect-card').waitFor({ state: 'detached' })
    assert.equal(await action.count(), 0)

    // Refresh fails (503) -> stale retained catalog must transition to unknown (never ready / Install / Not installed)
    releaseRefresh()
    await failure.waitFor()
    await hermesSays(page, 'Installation unknown')
    assert.equal(await action.textContent(), 'Connect')
    if (SHOT_DIR) await page.screenshot({ path: path.join(SHOT_DIR, 'connect-stale-catalog-failed.png') })

    // Retry succeeds -> transitions back to fresh ready state with Install, and the provider leaves the list of this computer
    await failure.getByRole('button', { name: 'Retry' }).click()
    await page.waitForFunction(() => document.querySelector('[data-testid="connect-sub-hermes-action"]')?.textContent === 'Install')
    assert.equal(await word.count(), 0)
    assert.equal(await failure.count(), 0)

    // 2. Stale retained POSITIVE catalog after refresh failure must not be displayed as fresh/ready either
    let posAttempt = 0
    let posHermesStatus = connectedStatus
    const unknownAfterDisconnect = {
      installed: null,
      state: 'unknown',
      connected: false,
      mcp_configured: false,
      connection_id: null,
      personal_agent_id: null,
      roster_agent_id: null,
      selected_profile: null,
      profiles: [],
      allowed_agents: [],
    }
    const pagePos = await openHarness(t, (route, url) => {
      if (url.pathname === '/api/agent-catalog') {
        posAttempt += 1
        if (posAttempt === 1) return route.fulfill({ json: catalog([{ ...HERMES_FOUND, agent_id: null }], []) })
        return route.fulfill({ status: 503, json: { detail: 'Refresh failed' } })
      }
      if (url.pathname === '/api/registry/roster') return route.fulfill({ json: { agents: [] } })
      if (url.pathname === '/api/registry/models') return route.fulfill({ json: [] })
      if (url.pathname === '/api/connections') return route.fulfill({ json: { connections: [], remote_mcp: null } })
      if (url.pathname === '/api/hermes/connect/status') return route.fulfill({ json: posHermesStatus })
      if (url.pathname === '/api/hermes/disconnect') {
        posHermesStatus = unknownAfterDisconnect
        return route.fulfill({ json: unknownAfterDisconnect })
      }
      if (url.pathname === '/api/engine/status') return route.fulfill({ json: null })
      return route.fulfill({ json: {} })
    })

    await pagePos.evaluate(() => window.__T__.mountConnect())
    await pickHermes(pagePos)
    await hermesSays(pagePos, 'Connected as personal agent · work')
    await pagePos.getByTestId('connect-sub-hermes-action').click()
    await pagePos.getByTestId('hermes-connect-disconnect').click()

    await pagePos.getByTestId('connect-catalog-error').waitFor()
    await hermesSays(pagePos, 'Status unavailable')
    await pagePos.getByTestId('hermes-connect-close').click()
    assert.equal(await pagePos.getByTestId('connect-sub-hermes-action').textContent(), 'Connect')
    assert.equal(await pagePos.getByTestId('connect-pick-sub-hermes').locator('.list-row-meta').textContent(), 'Status unavailable')
  })

  test('a reopened provider screen shows the last answers, checks again, and drops them when its first check fails', async (t) => {
    const connected = { installed: true, state: 'connected', connected: true, selected_profile: 'work', profiles: [{ id: 'p2', name: 'work', active: true }], allowed_agents: [] }
    const apart = { ...connected, state: 'not_connected', connected: false }
    let status = apart
    let failing = false
    let hold = null
    const statusReads = []
    const page = await openHarness(t, async (route, url) => {
      const checked = ['/api/hermes/connect/status', '/api/settings/api-keys', '/api/connections'].includes(url.pathname)
      if (url.pathname === '/api/hermes/connect/status') statusReads.push(url.search)
      if (checked && hold) await hold
      if (checked && failing) return route.fulfill({ status: 503, json: { detail: 'Synthetic failure' } })
      if (url.pathname === '/api/hermes/connect/status') return route.fulfill({ json: status })
      if (url.pathname === '/api/hermes/connect') { status = connected; return route.fulfill({ json: connected }) }
      if (url.pathname === '/api/settings/api-keys') {
        return route.fulfill({ json: { keys: [{ env: 'OPENAI_API_KEY', configured: true, source: 'secure_storage' }], secure_storage: { available: true, backend: 'synthetic' } } })
      }
      if (url.pathname === '/api/agent-catalog') return route.fulfill({ json: catalog([], [HERMES_OFFER]) })
      if (url.pathname === '/api/registry/roster') return route.fulfill({ json: { agents: [] } })
      if (url.pathname === '/api/registry/models') return route.fulfill({ json: [] })
      if (url.pathname === '/api/connections') return route.fulfill({ json: { connections: [], remote_mcp: null } })
      if (url.pathname === '/api/engine/status') return route.fulfill({ json: null })
      return route.fulfill({ json: {} })
    })
    const word = page.getByTestId('connect-pick-sub-hermes').locator('.list-row-meta')
    const manage = page.getByTestId('connect-sub-hermes-action')
    const card = page.getByTestId('hermes-connect-card')
    const keyRow = page.getByTestId('connect-pick-key-OPENAI_API_KEY')
    const open = () => page.evaluate(() => window.__T__.mountConnect({ parts: ['subscriptions', 'bots', 'keys'] }))
    const close = async () => {
      await page.evaluate(() => window.__T__.unmount())
      await page.getByTestId('connect-panes').waitFor({ state: 'detached' })
    }
    await open()
    await keyRow.waitFor()
    assert.equal(await word.textContent(), 'Installed')
    await pickHermes(page)

    // 카드로 이은 일은 다음에 여는 화면의 첫 글이 된다. 이은 화면은 설치 표를 다시 읽은 뒤 상태를 한 번 더 묻는다 - 그 물음까지 받고 닫아야 다음 화면이 물은 수에 섞이지 않는다
    await manage.click()
    const askedAgain = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/hermes/connect/status')
    await card.getByRole('button', { name: /^Connect/ }).click()
    await hermesSays(page, 'Connected as personal agent · work')
    await askedAgain
    await close()
    let release
    hold = new Promise((resolve) => { release = resolve })
    failing = true
    statusReads.length = 0
    await open()
    assert.equal(await word.textContent(), 'Connected')
    assert.equal(await keyRow.count(), 1)
    await pickHermes(page)
    assert.equal(await manage.textContent(), 'Manage')

    // 앞 화면의 답으로는 연결 카드를 열지 않는다 - 카드가 제 손으로 한 번 묻는다
    await manage.click()
    assert.equal(await card.getAttribute('data-stage'), 'checking')
    await open()                                                   // 부모가 다시 그려져도 다시 묻지 않는다
    await page.getByTestId('connect-panes').waitFor()
    assert.deepEqual(statusReads.sort(), ['', '?cached_only=1'])

    release()
    hold = null
    await word.waitFor({ state: 'detached' })                       // 설치 표에도 없고 상태도 못 읽었다 - 이 PC 의 공급자 목록에서 내려간다
    const failure = page.getByTestId('connect-load-error')          // 키와 봇의 실패는 한 줄로 모인다
    await failure.waitFor()
    assert.equal(await page.getByTestId('connect-panes').locator('xpath=..').getByRole('alert').count(), 1 + await card.getByRole('alert').count())
    assert.equal(await keyRow.count(), 0)

    // 실패한 확인은 다음에 여는 화면에도 남기지 않는다. 이 화면이 확인한 답은 그 뒤의 실패가 지우지 않는다(#911)
    await close()
    failing = false
    await open()
    await word.filter({ hasText: /^Connected$/ }).waitFor()
    await pickHermes(page)
    failing = true
    await manage.click()
    await page.getByTestId('hermes-connect-close').click()
    const reads = statusReads.length
    await page.evaluate(() => window.dispatchEvent(new Event('focus')))
    await page.waitForFunction((n) => performance.getEntriesByType('resource').filter((e) => e.name.includes('/api/hermes/connect/status')).length >= n, reads + 1)
    assert.equal(await word.textContent(), 'Connected')
    assert.equal(await page.getByTestId('connect-sub-hermes-meta').textContent(), 'Connected as personal agent · work')
  })

  test('ConnectSettings keeps the Hermes row and its panel consistent when installation is unknown vs confirmed absent', async (t) => {
    let scanClean = false
    let statusReads = 0
    const page = await openHarness(t, (route, url) => {
      if (url.pathname === '/api/agent-catalog') {
        return route.fulfill({ json: catalog([], [HERMES_OFFER], scanClean ? [] : ['WSL scan failed']) })
      }
      if (url.pathname === '/api/registry/roster') return route.fulfill({ json: { agents: [] } })
      if (url.pathname === '/api/registry/models') return route.fulfill({ json: [] })
      if (url.pathname === '/api/connections') return route.fulfill({ json: { connections: [], remote_mcp: null } })
      if (url.pathname === '/api/hermes/connect/status') {
        statusReads += 1
        return route.fulfill({ json: { installed: false, state: 'not_installed', connected: false, profiles: [], allowed_agents: [] } })
      }
      if (url.pathname === '/api/engine/status') return route.fulfill({ json: null })
      return route.fulfill({ json: {} })
    })

    await page.evaluate(() => window.__T__.mountConnect())
    // Incomplete scan -> Installation unknown (no Install button)
    const action = page.getByTestId('connect-sub-hermes-action')
    await pickHermes(page)
    await hermesSays(page, 'Installation unknown')
    assert.equal(await action.textContent(), 'Connect')

    // Opening the Hermes panel must ALSO say Installation unknown and withhold Install Hermes CTA
    await action.click()
    await hermesCard(page, 'unknown')
    assert.equal(await page.getByTestId('hermes-connect-step').textContent(), 'Installation unknown')
    assert.equal(await page.getByTestId('hermes-connect-install').count(), 0)
    if (SHOT_DIR) await page.screenshot({ path: path.join(SHOT_DIR, 'connect-panel-unknown-consistent.png') })

    // Once Check again completes with a clean absent scan, the panel and the row transition cleanly to confirmed absent + Install CTA
    scanClean = true
    const readsBefore = statusReads
    await page.getByTestId('hermes-connect-recheck').click()
    // The card asks for the status, and the screen asks once more after the new scan (the panel says "Checking" meanwhile): judge what stands after both answers
    for (const deadline = Date.now() + 6000; statusReads < readsBefore + 2;) {
      assert.ok(Date.now() < deadline, 'the status was not read again after the new scan')
      await page.waitForTimeout(10)
    }
    await hermesCard(page, 'not-installed')
    assert.equal(await page.getByTestId('hermes-connect-step').textContent(), "Hermes isn't installed yet")
    assert.equal(await page.getByTestId('hermes-connect-install').textContent(), 'Install Hermes')
    await page.getByTestId('hermes-connect-close').click()
    assert.equal(await action.textContent(), 'Install')
  })

  // Routines 는 Nabla 가 쥔 Routine 만 보인다(D745) - Hermes 원본 cron 인벤토리(`GET /api/automations?source=hermes`)는 읽지 않고,
  // Nabla 정의 읽기의 실패는 빈 화면으로 덮지 않는다.
  test('Automations lists only Nabla routines, never reads the Hermes cron inventory, and keeps read failures visible', async (t) => {
    let mode = 'http-error'
    const inventoryReads = []
    const hermesCronJob = {
      id: 'hermes-live-1',
      name: 'Morning engineering digest',
      kind: 'routine',
      source: 'hermes',
      source_ref: 'profile-abcd1234:job1',
      schedule: '30 7 * * *',
      enabled: true,
      owner: { id: 'hermes', kind: 'agent', name: 'Hermes', confidence: 'exact' },
      details: { profile: 'profile-abcd1234', schedule_raw: '30 7 * * *', timezone: 'Asia/Seoul' },
    }
    const nablaRoutine = {
      id: 'release-review',
      name: 'Release review',
      kind: 'routine',
      runner: 'agent',
      enabled: true,
      owner: { agent_id: 'claude' },
      trigger: { kind: 'schedule', cron: '0 9 * * 1', timezone: 'Asia/Seoul' },
      status: { next_run: '2026-12-14T09:00:00+09:00' },
    }

    const page = await openHarness(t, (route, url) => {
      if (url.pathname === '/api/automations/routines') {
        if (mode === 'http-error') return route.fulfill({ status: 503, json: { detail: 'Routine store offline' } })
        return route.fulfill({ json: { routines: mode === 'empty' ? [] : [nablaRoutine] } })
      }
      if (url.pathname === '/api/hermes-import/status') return route.fulfill({ json: { routines: [] } })
      if (url.pathname === '/api/automations') {
        inventoryReads.push(url.search)
        return route.fulfill({ json: { items: [hermesCronJob], sources: [{ source: 'hermes', status: 'ok', count: 1, errors: [] }] } })
      }
      if (url.pathname === '/api/registry/roster') {
        return route.fulfill({ json: { agents: [{ id: 'claude', name: 'Claude', harness_id: 'claude', runtime: 'cli', enabled: true }] } })
      }
      if (url.pathname === '/api/registry/models') return route.fulfill({ json: [] })
      if (url.pathname === '/api/structures') return route.fulfill({ json: [] })
      if (url.pathname === '/api/projects') return route.fulfill({ json: { projects: [] } })
      if (url.pathname === '/api/access/status') return route.fulfill({ json: {} })
      if (url.pathname === '/api/runs/active') return route.fulfill({ json: [] })
      if (url.pathname === '/api/approvals') return route.fulfill({ json: [] })
      return route.fulfill({ json: {} })
    })

    await page.evaluate(() => window.__T__.mountAutomations())
    // 1. HTTP 503 on the Nabla routine read -> visible error, NOT "No routines yet"
    await page.getByTestId('automations-error').waitFor()
    await page.getByTestId('automations-detail-error').waitFor()
    assert.equal(await page.getByTestId('automations-empty').count(), 0)
    if (SHOT_DIR) await page.screenshot({ path: path.join(SHOT_DIR, 'routines-fetch-error.png') })

    // 2. Retry succeeds -> only the Nabla routine is listed; the Hermes cron job stays out of the list and the counts
    mode = 'ok'
    await page.getByTestId('automations-error').getByRole('button', { name: 'Retry' }).click()
    await page.getByTestId('automation-row').waitFor()
    assert.equal(await page.getByTestId('automations-error').count(), 0)
    assert.equal(await page.getByTestId('automation-row').count(), 1)
    assert.match(await page.getByTestId('automation-row').innerText(), /Release review/)
    assert.equal(await page.getByText('Morning engineering digest').count(), 0)

    // 3. No Nabla routines -> the empty state, even though Hermes still has a cron job
    mode = 'empty'
    await page.evaluate(() => window.__T__.refreshRoutines())
    await page.getByTestId('automations-empty').waitFor()
    assert.equal(await page.getByTestId('automation-row').count(), 0)
    assert.equal(await page.getByText('Morning engineering digest').count(), 0)
    assert.deepEqual(inventoryReads, [])
  })
})
