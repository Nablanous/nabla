import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import path from 'node:path'
import test, { after, before, describe } from 'node:test'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
import { chromium } from 'playwright'

const THIS_DIR = path.dirname(fileURLToPath(import.meta.url))
const FRONTEND_DIR = path.resolve(THIS_DIR, '../..')
const SRC_DIR = path.join(FRONTEND_DIR, 'src')
const CONNECT_SECTION_PATH = path.join(SRC_DIR, 'components/settings/ConnectSection.jsx')
const RUNTIME_HOST_PATH = path.join(SRC_DIR, 'features/chat/runtimeHost.js')
const API_PATH = path.join(SRC_DIR, 'api.js')
const SECTIONS_PATH = path.join(SRC_DIR, 'components/settings/sections.js')
const DIRTY_STATE_PATH = path.join(SRC_DIR, 'lib/dirtyState.js')
const INDEX_CSS_PATH = path.join(SRC_DIR, 'index.css')
const CONNECT_ACCOUNT_PATH = path.join(SRC_DIR, 'lib/connectAccount.js')
const OPEN_REQUEST_PATH = path.join(SRC_DIR, 'features/engine-chat/openRequest.js')
const ENGINE_CHAT_PATH = path.join(SRC_DIR, 'features/engine-chat/engineChat.js')
const RUNTIME_DIR = path.resolve(FRONTEND_DIR, '../runtime')
const OPEN_ENV_LOGIC_PATH = path.join(RUNTIME_DIR, 'apps/web/src/nabla/openEnvironment.logic.ts')
const SCOPED_ENV_PATH = path.join(RUNTIME_DIR, 'packages/client-runtime/src/environment/scoped.ts')

// What a relay, Chat or another computer can put in an error. Every error in this file carries it, and no screen may show it
const SENT = 'oauth_error:access_token=synthetic-4f9c21'

// Chat's native runtime (`@nabla-engine/web/native`), played by the page: `window.__RUNTIME__` says whether it is up and answers
const FAKE_NATIVE_RUNTIME = `
export function startNativeRuntime() {
  return {
    ready: () => (window.__RUNTIME__.up ? Promise.resolve() : Promise.reject(new Error('Chat is not up yet'))),
    connectPair: async (request) => window.__RUNTIME__.answer('pair', request),
    connectUnpair: async (request) => window.__RUNTIME__.answer('unpair', request),
    openEnvironment: async (environmentId, options) => window.__RUNTIME__.openEnvironment?.(environmentId, options),
  }
}
export function RuntimeView() { return null }
export const QRCodeSvg = ({ value }) => window.__CONNECT_TEST__.React.createElement('svg', { 'data-testid': 'pairing-qr', 'data-value': value })
`
const FAKE_CONTRACTS = `
const brand = { make: (value) => value }
export const EnvironmentId = brand
export const ProjectId = brand
export const ThreadId = brand
export const isListedThreadLineage = (lineage) => lineage?.relationshipToParent !== 'subagent' && lineage?.sideChat !== true
`
const FAKE_OPEN_AGENT_LOGIC = `
import { parseScopedProjectKey } from '@nabla-engine/client-runtime/environment'
export function engineProjectCandidates(projects, environmentId, lastUsedProjectKey) {
  return {
    projects: projects.filter((project) => project.environmentId === environmentId),
    lastUsedProjectKey:
      lastUsedProjectKey !== null && parseScopedProjectKey(lastUsedProjectKey)?.environmentId === environmentId
        ? lastUsedProjectKey
        : null,
  }
}
`
const fakeNativeRuntime = {
  name: 'fake-native-runtime',
  setup(builder) {
    builder.onResolve({ filter: /^@nabla-engine\/web\/native$/ }, () => ({ path: 'native', namespace: 'fake-native-runtime' }))
    builder.onLoad({ filter: /.*/, namespace: 'fake-native-runtime' }, () => ({ contents: FAKE_NATIVE_RUNTIME, loader: 'js' }))
    builder.onResolve({ filter: /^@nabla-engine\/client-runtime\/environment$/ }, () => ({ path: SCOPED_ENV_PATH }))
    builder.onResolve({ filter: /^@nabla-engine\/contracts$/ }, () => ({ path: 'contracts', namespace: 'fake-contracts' }))
    builder.onLoad({ filter: /.*/, namespace: 'fake-contracts' }, () => ({ contents: FAKE_CONTRACTS, loader: 'js' }))
    builder.onResolve({ filter: /^\.\/openAgent\.logic$/ }, () => ({ path: 'open-agent-logic', namespace: 'fake-open-agent-logic' }))
    builder.onLoad({ filter: /.*/, namespace: 'fake-open-agent-logic' }, () => ({ contents: FAKE_OPEN_AGENT_LOGIC, loader: 'js' }))
  },
}

let bundleCode = ''
let browser = null

before(async () => {
  const entry = [
    "import React from 'react'",
    "import { createRoot } from 'react-dom/client'",
    `import ConnectSection from ${JSON.stringify(CONNECT_SECTION_PATH)}`,
    `import { connectApi } from ${JSON.stringify(API_PATH)}`,
    `import * as runtimeHost from ${JSON.stringify(RUNTIME_HOST_PATH)}`,
    `import * as sections from ${JSON.stringify(SECTIONS_PATH)}`,
    `import * as dirtyState from ${JSON.stringify(DIRTY_STATE_PATH)}`,
    `import { signOutOfNablaAccount } from ${JSON.stringify(CONNECT_ACCOUNT_PATH)}`,
    `import * as openRequest from ${JSON.stringify(OPEN_REQUEST_PATH)}`,
    `import * as engineChat from ${JSON.stringify(ENGINE_CHAT_PATH)}`,
    `import * as openEnvironmentLogic from ${JSON.stringify(OPEN_ENV_LOGIC_PATH)}`,
    'window.__CONNECT_TEST__ = {',
    '  React,',
    '  createRoot,',
    '  ConnectSection,',
    '  connectApi,',
    '  runtimeHost,',
    '  sections,',
    '  dirtyState,',
    '  signOutOfNablaAccount,',
    '  openRequest,',
    '  engineChat,',
    '  openEnvironmentLogic,',
    '  mount(props = {}) {',
    '    const el = document.getElementById("root")',
    '    if (window.__CONNECT_ROOT__) window.__CONNECT_ROOT__.unmount()',
    '    const root = createRoot(el)',
    '    window.__CONNECT_ROOT__ = root',
    '    root.render(React.createElement(ConnectSection, props))',
    '  },',
    '  unmount() {',
    '    if (window.__CONNECT_ROOT__) {',
    '      window.__CONNECT_ROOT__.unmount()',
    '      window.__CONNECT_ROOT__ = null',
    '    }',
    '  },',
    '}',
  ].join('\n')

  const built = await build({
    stdin: {
      contents: entry,
      resolveDir: FRONTEND_DIR,
      loader: 'jsx',
    },
    bundle: true,
    write: false,
    format: 'iife',
    platform: 'browser',
    jsx: 'automatic',
    nodePaths: [path.join(FRONTEND_DIR, 'node_modules')],
    // The extension table (lib/extensions.js) is empty here, as in the open edition: the plan beside the account is the one the relay sent
    define: { 'import.meta.glob': 'emptyGlob' },
    banner: { js: 'const emptyGlob = () => ({});' },
    plugins: [fakeNativeRuntime],
  })
  bundleCode = built.outputFiles[0].text
  browser = await chromium.launch({ headless: true })
})

after(async () => {
  if (browser) await browser.close()
})

function defaultState(overrides = {}) {
  return {
    status: {
      signed_in: false,
      account: null,
      relay_url: 'https://connect.nablanous.com',
      auth_mode: 'supabase',
      this_device: {
        device_id: 'dev_local_001',
        name: 'My Laptop',
        platform: 'windows',
        engine_environment_id: 'env_local_001',
        host_enabled: false,
        tunnel_connected: false,
        relay_online: null,
        reason_code: 'host_disabled',
        require_device_approval: true,
        allow_remote_mcp: true,
        pc_home: { paired: false },
        direct_mode: 'off',
        prefer_direct: true,
        direct_endpoints: ['https://laptop.tailnet.ts.net'],
        lan_endpoints: [
          { url: 'https://laptop.tailnet.ts.net', kind: 'https' },
        ],
      },
      pending_approvals_count: 0,
      active_connections_count: 0,
    },
    devices: [],
    approvals: [],
    clients: [],
    revoking: [],
    peerLinks: [],
    authPolls: [],
    connectResponses: [],
    peerLinkResponses: [],
    codesMade: 0,
    reachable: true,
    pairingCode: null,
    redeemResponses: [],
    pairingLinkOffer: {
      credential: 'lan_pair_cred_xyz',
      environment_id: 'env_local_001',
      label: 'My Laptop',
      expires_at: Math.floor(Date.now() / 1000) + 300,
      endpoints: [
        { url: 'https://laptop.tailnet.ts.net', kind: 'https', pairing_url: 'https://laptop.tailnet.ts.net/pair#token=lan_pair_cred_xyz' },
      ],
    },
    directOffer: {
      pairing_code: 'nabla-pair://v1/eyJlbmRwb2ludHMiOlsiaHR0cDovLzEwMC42NC4wLjEyOjQ3MjIyIl19',
      endpoints: ['http://100.64.0.12:47222'],
      environment_id: 'env_local_001',
      expires_at: Math.floor(Date.now() / 1000) + 120,
    },
    directRedeemResponse: {
      status: 'connected',
      device_id: 'dev_direct_009',
      name: 'Studio Linux Box',
      environment_id: 'env_direct_009',
      proxy_origin: 'http://127.0.0.1:49109',
      credential: 'pair_cred_direct_009',
      transport: 'direct_lan',
    },
    ...overrides,
  }
}

// 계정 메일은 가린 글이다(D703) - 가린 동안 실제 값은 줄에 없고 눈 단추를 누르면 선다
async function revealAccountEmail(page, email) {
  const row = page.getByTestId('connect-account-email')
  await row.waitFor()
  assert.ok(!(await row.textContent()).includes(email))
  await row.getByRole('button', { name: 'Show email' }).click()
  return row.locator('.private-text-value').textContent()
}

async function openHarness(initialOverrides = {}, { mountProps = {}, runtimeUp = true, runtimeFail = null, runtimePairs = null } = {}) {
  const state = defaultState(initialOverrides)
  const page = await browser.newPage()
  await page.setContent('<!doctype html><html><body><div id="root"></div></body></html>')
  await page.addScriptTag({ content: bundleCode })

  await page.evaluate(({ initialState, props, runtimeUp, failMessage, pairedAs, sent }) => {
    window.__STATE__ = initialState
    window.__CALLS__ = []
    window.__OPENED_URLS__ = []
    window.__POSTED__ = []
    window.__PAIR_CALLS__ = []
    window.__UNPAIR_CALLS__ = []
    window.__OPEN_CHAT_CALLS__ = 0
    window.__OPEN_CHAT_ARGS__ = []

    const jsonRes = (body, status = 200) => new Response(JSON.stringify(body), {
      status,
      headers: { 'Content-Type': 'application/json' },
    })
    const refuse = (code, status) => jsonRes({ error: { code, message: sent }, detail: sent }, status)

    window.fetch = async (url, options = {}) => {
      const method = (options.method || 'GET').toUpperCase()
      const parsed = new URL(String(url), 'http://127.0.0.1:5173')
      const pathname = parsed.pathname
      let body = null
      if (options.body) {
        try { body = JSON.parse(options.body) } catch { body = options.body }
      }
      window.__CALLS__.push({ method, pathname, body })
      const st = window.__STATE__
      // 끝나지 않는 읽기 - 호출자가 signal 로 끊으면 기록하고 AbortError 로 거절한다
      if (st.stall?.includes(pathname)) {
        return new Promise((_, reject) => {
          const onAbort = () => {
            window.__ABORTED__ ||= []
            window.__ABORTED__.push(pathname)
            reject(Object.assign(new Error('Aborted'), { name: 'AbortError' }))
          }
          if (options.signal?.aborted) onAbort()
          else options.signal?.addEventListener('abort', onAbort, { once: true })
        })
      }
      // 실패하는 요청 - 값은 오류 코드다
      if (st.fail?.[pathname]) return refuse(st.fail[pathname], 502)

      if (method === 'GET' && pathname === '/api/connect/status') {
        return jsonRes(st.status)
      }
      if (method === 'PUT' && pathname === '/api/connect/settings') {
        if (body.relay_url !== undefined) st.status.relay_url = body.relay_url
        if (body.device_name !== undefined) st.status.this_device.name = body.device_name
        if (body.host_enabled !== undefined) {
          st.status.this_device.host_enabled = body.host_enabled
          st.status.this_device.tunnel_connected = Boolean(body.host_enabled && st.status.signed_in)
          st.status.this_device.relay_online = st.status.this_device.tunnel_connected ? true : null
          st.status.this_device.reason_code = !body.host_enabled ? 'host_disabled' : st.status.signed_in ? null : 'not_signed_in'
          st.status.this_device.engine_mcp_url = st.engineMcpUrl ?? null
        }
        if (body.require_device_approval !== undefined) st.status.this_device.require_device_approval = body.require_device_approval
        if (body.allow_remote_mcp !== undefined) st.status.this_device.allow_remote_mcp = body.allow_remote_mcp
        if (body.direct_mode !== undefined) st.status.this_device.direct_mode = body.direct_mode
        if (body.prefer_direct !== undefined) st.status.this_device.prefer_direct = body.prefer_direct
        return jsonRes(st.status)
      }
      if (method === 'DELETE' && pathname === '/api/connect/pc-home') {
        st.status.this_device.pc_home = { paired: false }
        return jsonRes({ ...st.status, revoked_count: 1 })
      }
      if (method === 'POST' && pathname === '/api/connect/auth/start') {
        st.authStartCount = (st.authStartCount || 0) + 1
        const nextStart = Array.isArray(st.authStarts) && st.authStarts.length > 0
          ? st.authStarts.shift()
          : {
            login_id: `login_pkce_0${st.authStartCount}`,
            authorize_url: `https://connect.nablanous.com/v1/auth/authorize?login_id=login_pkce_0${st.authStartCount}`,
            expires_in: 300,
          }
        return jsonRes(nextStart)
      }
      if (method === 'POST' && pathname === '/api/connect/auth/poll') {
        const next = st.authPolls.length > 0 ? st.authPolls.shift() : { status: 'pending' }
        if (next.status === 'authenticated') {
          st.status.signed_in = true
          st.signInExpired = false
          st.status.account = next.account
        }
        return jsonRes(next, next.status === 'pending' ? 202 : 200)
      }
      if (method === 'POST' && pathname === '/api/connect/auth/shared-secret') {
        st.status.signed_in = true
        st.status.auth_mode = 'shared_secret'
        if (body.relay_url) st.status.relay_url = body.relay_url
        st.status.account = { user_id: 'self_host_owner', email: 'owner@selfhost.local', tier: 'self_hosted' }
        return jsonRes({ status: 'authenticated', account: st.status.account })
      }
      if (method === 'POST' && pathname === '/api/connect/auth/logout') {
        st.status.signed_in = false
        st.status.account = null
        st.status.this_device.tunnel_connected = false
        st.status.this_device.relay_online = null
        st.status.this_device.reason_code = st.status.this_device.host_enabled ? 'not_signed_in' : 'host_disabled'
        return jsonRes({ ok: true })
      }
      if (method === 'GET' && pathname === '/api/connect/devices') {
        return jsonRes({ devices: st.devices, ...(st.signInExpired ? { sign_in_expired: true } : {}) })
      }
      if (method === 'DELETE' && pathname.startsWith('/api/connect/devices/')) {
        const id = decodeURIComponent(pathname.slice('/api/connect/devices/'.length))
        st.devices = st.devices.filter((d) => d.device_id !== id)
        return jsonRes({ ok: true })
      }
      if (method === 'POST' && pathname.startsWith('/api/connect/devices/') && pathname.endsWith('/connect')) {
        const id = decodeURIComponent(pathname.slice('/api/connect/devices/'.length, -'/connect'.length))
        const next = st.connectResponses.length > 0 ? st.connectResponses.shift() : null
        if (!next) return jsonRes({ detail: 'No mock connect response' }, 500)
        if (next.error) return refuse(next.error, next.httpStatus ?? 409)
        if (next.status === 'connected') {
          st.devices = st.devices.map((d) => (d.device_id === id
            ? { ...d, connected: true, transport: next.transport, local_proxy_origin: next.proxy_origin }
            : d))
        }
        return jsonRes(next, next.status === 'approval_required' ? 202 : 200)
      }
      if (method === 'POST' && pathname.startsWith('/api/connect/devices/') && pathname.endsWith('/disconnect')) {
        const id = decodeURIComponent(pathname.slice('/api/connect/devices/'.length, -'/disconnect'.length))
        const dev = st.devices.find((d) => d.device_id === id)
        st.devices = st.devices.map((d) => (d.device_id === id
          ? { ...d, connected: false, transport: null, local_proxy_origin: null, peer_linked: false }
          : d))
        return jsonRes({ ok: true, device_id: id, environment_id: dev?.engine_environment_id || null })
      }
      if (method === 'GET' && pathname === '/api/connect/approvals') {
        return jsonRes({ approvals: st.approvals })
      }
      if (method === 'POST' && pathname.startsWith('/api/connect/approvals/') && pathname.endsWith('/approve')) {
        const id = decodeURIComponent(pathname.slice('/api/connect/approvals/'.length, -'/approve'.length))
        const target = st.approvals.find((a) => a.approval_id === id)
        st.approvals = st.approvals.filter((a) => a.approval_id !== id)
        if (target) {
          st.clients.push({
            client_jkt: target.client_jkt,
            client_device_id: target.client_device_id,
            client_label: target.client_label,
            approved_at: Math.floor(Date.now() / 1000),
            last_used_at: Math.floor(Date.now() / 1000),
          })
        }
        return jsonRes({ ok: true })
      }
      if (method === 'POST' && pathname.startsWith('/api/connect/approvals/') && pathname.endsWith('/deny')) {
        const id = decodeURIComponent(pathname.slice('/api/connect/approvals/'.length, -'/deny'.length))
        st.approvals = st.approvals.filter((a) => a.approval_id !== id)
        return jsonRes({ ok: true })
      }
      if (method === 'GET' && pathname === '/api/connect/clients') {
        return jsonRes({ clients: st.clients, revoking: st.revoking })
      }
      if (method === 'DELETE' && pathname.startsWith('/api/connect/clients/')) {
        const jkt = decodeURIComponent(pathname.slice('/api/connect/clients/'.length))
        st.clients = st.clients.filter((c) => c.client_jkt !== jkt)
        return jsonRes({ ok: true, pending_engine_revoke: st.revoking.includes(jkt) })
      }
      // One-time pairing codes: a test moves the shown code on through `pairingCode`
      if (pathname.startsWith('/api/connect/pairing-codes')) {
        const id = pathname.slice('/api/connect/pairing-codes/'.length)
        if (method === 'POST' && id === 'redeem') {
          const next = st.redeemResponses.shift()
          return next.error ? refuse(next.error, 403) : jsonRes(next)
        }
        const expires_at = Math.floor(Date.now() / 1000) + 300
        if (method === 'POST') {
          st.codesMade += 1
          st.pairingCode = { status: 'waiting', device: null, reachable: st.reachable }
          const secret = `K7M4QP2${st.codesMade}`
          return jsonRes({
            id: `pair_${st.codesMade}`, expires_at, ...st.pairingCode,
            code: `${secret.slice(0, 4)}-${secret.slice(4)}`,
            link: `nabla-pair://relay/v1/${st.status.this_device.device_id}/${secret}`,
          })
        }
        if (method === 'DELETE') return jsonRes({ ok: true })
        return st.pairingCode ? jsonRes({ id, expires_at, ...st.pairingCode }) : jsonRes({ detail: 'This code is no longer active' }, 404)
      }
      if (method === 'POST' && pathname === '/api/connect/pairing-link') {
        if (st.pairingLinkError) return jsonRes(st.pairingLinkError.body, st.pairingLinkError.status || 400)
        return jsonRes(st.pairingLinkOffer)
      }
      if (method === 'POST' && pathname === '/api/connect/direct-pairing/create') {
        if (st.directCreateError) return jsonRes(st.directCreateError.body, st.directCreateError.status || 400)
        return jsonRes(st.directOffer)
      }
      if (method === 'POST' && pathname === '/api/connect/direct-pairing/redeem') {
        if (st.directRedeemError) return jsonRes(st.directRedeemError.body, st.directRedeemError.status || 502)
        const res = st.directRedeemResponse
        // A computer paired by code is not on the relay: the backend says it is offline there yet connected directly
        st.devices.push({
          device_id: res.device_id,
          name: res.name,
          platform: 'linux',
          is_self: false,
          online: false,
          relay_online: null,
          connection_state: 'transport_connected',
          last_seen_at: Math.floor(Date.now() / 1000),
          engine_environment_id: res.environment_id,
          direct_endpoints: [],
          connected: true,
          transport: res.transport,
          local_proxy_origin: res.proxy_origin,
          peer_linked: false,
        })
        return jsonRes(res)
      }
      if (method === 'GET' && pathname === '/api/connect/peer-links') {
        return jsonRes({ links: st.peerLinks })
      }
      if (method === 'POST' && pathname === '/api/connect/peer-links') {
        const dev = st.devices.find((d) => d.device_id === body.device_id)
        const next = st.peerLinkResponses.length > 0
          ? st.peerLinkResponses.shift()
          : { status: 'linked', environment_id: dev?.engine_environment_id || 'env_peer' }
        if (next.error) return refuse(next.error, 409)
        if (next.status === 'linked' && dev) {
          dev.peer_linked = true
          st.peerLinks.push({
            environment_id: next.environment_id,
            label: dev.name,
            origin: dev.local_proxy_origin || 'http://127.0.0.1:49000',
            device_id: dev.device_id,
          })
        }
        return jsonRes(next)
      }
      if (method === 'DELETE' && pathname.startsWith('/api/connect/peer-links/')) {
        const envId = decodeURIComponent(pathname.slice('/api/connect/peer-links/'.length))
        st.peerLinks = st.peerLinks.filter((l) => l.environment_id !== envId)
        st.devices = st.devices.map((d) => (d.engine_environment_id === envId ? { ...d, peer_linked: false } : d))
        return jsonRes({ ok: true })
      }
      return jsonRes({ detail: `Unhandled ${method} ${pathname}` }, 404)
    }

    const { runtimeHost, mount } = window.__CONNECT_TEST__
    window.__RUNTIME__ = {
      up: runtimeUp,
      answer(kind, request) {
        window.__POSTED__.push({ kind, request })
        if (failMessage) return { ok: false, error: failMessage }
        // `pairedAs` plays a runtime that paired another computer than the one asked for
        return { ok: true, environmentId: kind === 'pair' && pairedAs ? pairedAs : request.environmentId }
      },
    }

    window.__PAIRS_SETTLED__ = 0
    const wrappedPair = (args) => {
      window.__PAIR_CALLS__.push(args)
      const pairing = runtimeHost.pairConnectDevice(args)
      // Counts answers, late ones included, so a test can tell one has arrived even when it changes nothing
      pairing.then(() => { window.__PAIRS_SETTLED__ += 1 }, () => { window.__PAIRS_SETTLED__ += 1 })
      return pairing
    }
    const wrappedUnpair = (args) => {
      window.__UNPAIR_CALLS__.push(args)
      return runtimeHost.unpairConnectDevice(args)
    }

    // Kept so a test can leave Settings and open it again (`reopen`)
    window.__MOUNT_PROPS__ = {
      authPollMs: 25,
      approvalPollMs: 0,
      connectPollMs: 0,
      pairingPollMs: 25,
      openExternalUrl: (url) => { window.__OPENED_URLS__.push(url); return true },
      pairDevice: wrappedPair,
      unpairDevice: wrappedUnpair,
      onOpenChat: (...args) => {
        window.__OPEN_CHAT_CALLS__ += 1
        // A click event (what the button once passed) reads as its type, so a lost environment id shows
        window.__OPEN_CHAT_ARGS__.push(args.map((arg) => (typeof arg === 'string' || arg?.constructor === Object ? arg : String(arg))))
      },
      ...props,
    }
    mount(window.__MOUNT_PROPS__)
  }, { initialState: state, props: mountProps, runtimeUp, failMessage: runtimeFail, pairedAs: runtimePairs, sent: SENT })

  return { page, close: () => page.close() }
}

const openAdvanced = (page) => page.getByTestId('connect-direct-pairing-card').locator('summary').click()

// Leaves Settings › Computers and opens it again in the same page, as a later visit does
async function reopen(page) {
  await page.evaluate(() => {
    window.__CONNECT_TEST__.unmount()
    window.__CONNECT_TEST__.mount(window.__MOUNT_PROPS__)
  })
}

// Chat holds its answer to the next pairing for `environmentId` until the test calls `window.finish[environmentId](error?)`
async function holdPairing(page, environmentId) {
  await page.evaluate((id) => {
    window.finish ||= {}
    const answer = window.__RUNTIME__.answer
    let held = false
    window.__RUNTIME__.answer = (kind, request) => {
      if (held || kind !== 'pair' || request.environmentId !== id) return answer(kind, request)
      held = true
      return new Promise((resolve) => {
        window.finish[id] = (error) => resolve(error ? { ok: false, error } : answer(kind, request))
      })
    }
  }, environmentId)
  return () => page.waitForFunction((id) => typeof window.finish?.[id] === 'function', environmentId)
}

// The backend does the next `kind` ('connect' | 'redeem' | 'pairingCode') at once, so the list already shows the computer,
// but its answer reaches the page only when the test calls `letAnswerThrough(page, kind)`
async function holdAnswer(page, kind) {
  await page.evaluate((kind) => {
    window.release ||= {}
    const api = window.__CONNECT_TEST__.connectApi
    const name = kind === 'connect' ? 'connectDevice' : kind === 'pairingCode' ? 'redeemPairingCode' : 'redeemDirectPairing'
    const original = api[name]
    api[name] = (...args) => {
      api[name] = original
      const answer = original(...args)
      return new Promise((resolve, reject) => {
        const release = () => { answer.then(resolve, reject).finally(() => { release.delivered = true }) }
        window.release[kind] = release
      })
    }
  }, kind)
  return () => page.waitForFunction((kind) => typeof window.release?.[kind] === 'function', kind)
}

// Polls for the delivery: awaiting the promise inside `page.evaluate` now and then fails with "Resulting promise was garbage collected"
async function letAnswerThrough(page, kind) {
  await page.evaluate((kind) => window.release[kind](), kind)
  await page.waitForFunction((kind) => window.release[kind].delivered, kind)
}

describe("ConnectSection and Chat's device pairing", () => {
  const desktop = { device_id: 'desk', name: 'Desktop', engine_environment_id: 'env_desk', connected: true, online: true }
  const approval = () => ({
    status: 'approval_required', approval_id: 'approve_desk', verification_code: 'ABC-DEF',
    expires_at: Math.floor(Date.now() / 1000) + 300,
  })

  for (const [directMode, tunnel, reason, label, tone] of [
    ['private', false, 'tunnel_disconnected', 'Direct only', 'chip-info'],
    ['off', false, 'tunnel_disconnected', 'Offline', 'chip-warn'],
    ['private', false, 'not_signed_in', 'Direct only', 'chip-info'],
    ['off', false, 'engine_unreachable', 'Offline', 'chip-warn'],
    ['off', true, 'engine_unreachable', 'Chat engine offline', 'chip-warn'],
    ['off', true, 'engine_connect_unsupported', 'Engine update required', 'chip-warn'],
    ['private', true, 'relay_status_stale', 'Relay status unknown', 'chip-warn'],
  ]) {
    test(`host badge with ${directMode} Direct, tunnel=${tunnel} and ${reason} shows ${label}`, async () => {
      const { status } = defaultState()
      const { page, close } = await openHarness({
        status: {
          ...status, signed_in: reason !== 'not_signed_in',
          this_device: {
            ...status.this_device, host_enabled: true, direct_mode: directMode,
            tunnel_connected: tunnel, relay_online: null, reason_code: reason,
          },
        },
      })
      try {
        const badge = page.getByTestId('connect-host-status')
        assert.equal(await badge.textContent(), label)
        assert.ok(await badge.evaluate((el, cls) => el.classList.contains(cls), tone))
      } finally {
        await close()
      }
    })
  }

  test('device presence separates live transports, unknown relay and confirmed offline', async () => {
    const { status } = defaultState()
    const saved = { ...desktop, online: false, relay_online: null, last_seen_at: 1700000000 }
    const { page, close } = await openHarness({
      status: {
        ...status, signed_in: true,
        this_device: { ...status.this_device, host_enabled: true, tunnel_connected: true, relay_online: true, reason_code: null },
      },
      devices: [
        { ...saved, device_id: 'direct', name: 'Home Mac', platform: 'darwin',
          relay_online: false, transport: 'direct_lan', connection_state: 'transport_connected' },
        { ...desktop, device_id: 'relay', name: 'Remote PC', platform: 'linux',
          relay_online: true, transport: 'relay_e2ee', connection_state: 'transport_connected' },
        { ...saved, device_id: 'tailnet', name: 'Studio PC', platform: 'windows',
          relay_online: false, transport: 'direct_tailscale', connection_state: 'transport_connected' },
        { ...saved, device_id: 'proxy', name: 'Office PC', platform: 'windows',
          relay_online: false, transport: 'relay_e2ee', connection_state: 'offline' },
        { ...saved, device_id: 'unknown', name: 'Studio laptop', platform: 'windows',
          transport: 'offline', connection_state: 'unknown', reason_code: 'relay_unreachable' },
        { ...saved, device_id: 'left', name: 'Old laptop', platform: 'windows',
          connected: false, transport: null, connection_state: 'unknown', reason_code: 'device_not_listed' },
        { ...saved, device_id: 'offline', name: 'Office desktop', platform: 'linux',
          connected: false, relay_online: false, connection_state: 'offline' },
        { ...desktop, device_id: 'online', name: 'Work laptop', platform: 'windows',
          connected: false, relay_online: true, connection_state: 'reachable' },
      ],
    })
    try {
      const card = page.getByTestId('connect-devices-card')
      const row = (id) => card.getByTestId(`connect-device-${id}`)
      await row('direct').waitFor()
      assert.equal(await page.getByTestId('connect-host-status').textContent(), 'Relay connected')
      for (const [id, label] of [['direct', 'Connected directly'], ['relay', 'Relay connected'],
        ['proxy', 'Offline'], ['unknown', 'Status unknown'], ['left', 'Not on your account'],
        ['offline', 'Offline'], ['online', 'Online']]) {
        assert.equal(await page.getByTestId(`connect-device-presence-${id}`).textContent(), label)
      }
      // 상태는 이름 아래의 낱말이 말한다 - 이름 앞에 점이 없고(D786), 닿는 기기의 낱말만 본문색이다
      assert.equal(await card.locator('.status-dot').count(), 0)
      for (const [id, up] of [['direct', true], ['relay', true], ['online', true], ['proxy', false], ['unknown', false], ['offline', false]]) {
        assert.equal(await page.getByTestId(`connect-device-presence-${id}`).evaluate((el) => el.className), up ? 'text-ink' : '')
      }
      assert.doesNotMatch(await row('direct').textContent(), /Offline|Last seen/)
      // 연결 방식은 배지가 아니라 이름 아래 보조 줄(플랫폼 · 상태)에 이어지는 글이다 - 줄에는 칩이 없다
      for (const [id, transport, line] of [
        ['direct', 'Direct · LAN', 'macOS · Connected directly · Direct · LAN'],
        ['relay', 'Relay · E2EE', 'Linux · Relay connected · Relay · E2EE'],
        ['tailnet', 'Direct · Tailscale', 'Windows · Connected directly · Direct · Tailscale'],
      ]) {
        const label = page.getByTestId(`connect-device-transport-${id}`)
        assert.equal(await label.textContent(), transport)
        assert.deepEqual(await label.evaluate((el) => ({
          className: el.className,
          line: el.parentElement.textContent,
          lineClassName: el.parentElement.className,
        })), { className: '', line, lineClassName: 'text-xs text-dim' })
        assert.equal(await row(id).locator('.chip').count(), 0)
      }
      assert.equal(await page.getByTestId('connect-device-transport-proxy').count(), 0)
      // Connected before this page paired them: no Open in Chat with the list's id, but a way to pair them
      assert.equal(await card.getByText('Open in Chat').count(), 0)
      assert.ok(await page.getByTestId('connect-device-pair-chat-relay').isEnabled())
      assert.ok(await page.getByTestId('connect-device-new-code-proxy').isEnabled())
      assert.ok(await page.getByTestId('connect-device-disconnect-proxy').isEnabled())
      assert.doesNotMatch(await row('unknown').textContent(), /Offline|Last seen/)
      assert.match(await row('offline').textContent(), /Offline · Last seen/)
      assert.ok(await page.getByTestId('connect-device-disconnect-direct').isEnabled())
      assert.ok(await page.getByTestId('connect-device-connect-offline').isDisabled())
      assert.ok(await page.getByTestId('connect-device-connect-online').isEnabled())
    } finally {
      await close()
    }
  })

  test('older device rows without relay_online use online for presence', async () => {
    const { page, close } = await openHarness({
      devices: [
        { ...desktop, device_id: 'legacy-up', online: true },
        { ...desktop, device_id: 'legacy-down', online: false, transport: 'relay_e2ee' },
      ],
    })
    try {
      const presence = (id) => page.getByTestId(`connect-device-presence-${id}`)
      assert.equal(await presence('legacy-up').textContent(), 'Online')
      assert.equal(await presence('legacy-down').textContent(), 'Offline')
      assert.equal(await page.getByTestId('connect-device-transport-legacy-down').count(), 0)
    } finally {
      await close()
    }
  })

  test('delegation approval retries the peer request and verifies the engine list without pairing Chat', async () => {
    const { page, close } = await openHarness({
      devices: [desktop], peerLinkResponses: [approval(), { status: 'linked', environment_id: 'env_desk' }],
      connectResponses: [{ status: 'connected', environment_id: 'env_desk' }],
    })
    try {
      const toggle = page.getByTestId('connect-device-peer-link-desk')
      await toggle.click({ timeout: 10000 })
      await page.getByTestId('connect-device-retry-desk').click({ timeout: 10000 })
      await page.getByTestId('connect-device-approval-banner-desk').waitFor({ state: 'hidden', timeout: 10000 })
      const calls = await page.evaluate(() => window.__CALLS__)
      assert.deepEqual(calls.filter(c => c.method === 'POST').map(c => c.pathname),
        ['/api/connect/peer-links', '/api/connect/peer-links'])
      await page.waitForFunction(() => document.querySelector('[data-testid="connect-device-peer-link-desk"]')?.getAttribute('aria-checked') === 'true', null, { timeout: 10000 })
      assert.ok(await page.evaluate(() => window.__CALLS__.slice(window.__CALLS__.findLastIndex(c => c.method === 'POST') + 1)
        .some(c => c.method === 'GET' && c.pathname === '/api/connect/peer-links')))
      assert.equal(await page.evaluate(() => window.__PAIR_CALLS__.length), 0)
    } finally {
      await close()
    }
  })

  for (const peer of [false, true]) {
    test(`a closed ${peer ? 'delegation' : 'Connect'} wait ends automatic polling quietly`, async () => {
      const replies = [{ ...approval(), wait_id: 'waiting' }, { error: 'approval_wait_ended' }]
      const { page, close } = await openHarness({
        devices: [{ ...desktop, connected: peer }],
        ...(peer ? { peerLinkResponses: replies } : { connectResponses: replies }),
      }, { mountProps: { connectPollMs: 30 } })
      try {
        const button = page.getByTestId(peer ? 'connect-device-peer-link-desk' : 'connect-device-connect-desk')
        await button.click()
        await page.waitForFunction(() => window.__CALLS__.filter(c => c.method === 'POST').length >= 2)
        await page.getByTestId('connect-device-approval-banner-desk').waitFor({ state: 'hidden' })
        const target = peer ? { device_id: 'desk' } : {}
        assert.deepEqual(await page.evaluate(() => window.__CALLS__.filter(c => c.method === 'POST').map(c => c.body)),
          [{ ...target, manual_connect: true }, { ...target, wait_id: 'waiting' }])
        assert.equal(await page.getByTestId('connect-devices-error').count(), 0)
        assert.equal(await page.evaluate(() => window.__PAIR_CALLS__.length), 0)
        assert.ok(await button.isEnabled())
      } finally {
        await close()
      }
    })
  }

  test('cancelling a pending poll ignores its late result and leaves other devices alone', async () => {
    const { page, close } = await openHarness({
      devices: [desktop, { ...desktop, device_id: 'other', engine_environment_id: 'env_other' }],
      peerLinkResponses: [approval(), approval(), { ...approval(), verification_code: 'NEW' }],
    })
    try {
      const toggle = page.getByTestId('connect-device-peer-link-desk')
      const banner = page.getByTestId('connect-device-approval-banner-desk')
      await toggle.click()
      await page.getByTestId('connect-device-peer-link-other').click()
      await page.evaluate(() => {
        const api = window.__CONNECT_TEST__.connectApi
        const original = api.enablePeerLink
        api.enablePeerLink = () => new Promise(resolve => {
          api.enablePeerLink = original
          window.finishOld = () => resolve({ status: 'approval_required', verification_code: 'OLD' })
        })
      })
      await page.getByTestId('connect-device-retry-desk').click()
      await banner.getByRole('button', { name: 'Cancel' }).click()
      await toggle.click()
      await banner.getByText('NEW', { exact: true }).waitFor()
      await page.evaluate(() => window.finishOld())
      assert.equal(await page.getByTestId('connect-device-verification-code-desk').textContent(), 'NEW')
      await page.getByTestId('connect-device-disconnect-desk').click()
      await banner.waitFor({ state: 'hidden' })
      assert.ok(await page.getByTestId('connect-device-approval-banner-other').isVisible())
    } finally {
      await close()
    }
  })

  test('denied or expired delegation ends the attempt and a saved flag cannot prove a link', async () => {
    const { page, close } = await openHarness({
      devices: [{ ...desktop, peer_linked: true }],
      peerLinkResponses: [approval(), { status: 'approval_denied' }, { ...approval(), expires_at: 1 }],
    })
    try {
      const toggle = page.getByTestId('connect-device-peer-link-desk')
      const banner = page.getByTestId('connect-device-approval-banner-desk')
      await toggle.waitFor()
      assert.equal(await toggle.getAttribute('aria-checked'), 'false')
      await toggle.click()
      await page.getByTestId('connect-device-retry-desk').click()
      await banner.waitFor({ state: 'hidden' })
      await toggle.click()
      await page.waitForFunction(() => window.__CALLS__.filter(c => c.method === 'POST').length === 3)
      assert.equal(await banner.count(), 0)
      assert.equal(await toggle.getAttribute('aria-checked'), 'false')
    } finally {
      await close()
    }
  })

  test('shows the device name and keeps the relay address in advanced settings', async () => {
    const h = await openHarness()
    try {
      await h.page.getByTestId('connect-section').waitFor()
      const initial = await h.page.getByTestId('connect-section').innerText()
      assert.doesNotMatch(initial, /dev_local_001|env_local_001|connect\.nablanous\.com/)
      await h.page.getByTestId('connect-advanced-toggle').click()
      assert.equal(await h.page.getByTestId('connect-relay-url').inputValue(), 'https://connect.nablanous.com')
      assert.equal(await h.page.getByTestId('connect-host-status').textContent(), 'Offline')
      assert.equal(await h.page.getByTestId('connect-device-name').inputValue(), 'My Laptop')
      assert.equal(await h.page.getByTestId('connect-host-enabled').getAttribute('aria-checked'), 'false')
      assert.equal(await h.page.getByTestId('connect-require-approval').getAttribute('aria-checked'), 'true')
      assert.equal(await h.page.getByTestId('connect-direct-mode').getAttribute('aria-checked'), 'false')
      assert.equal(await h.page.getByTestId('connect-approvals-card').count(), 0)
      assert.match(await h.page.getByTestId('connect-devices-empty').textContent(), /No devices registered/)
    } finally {
      await h.close()
    }
  })

  test('a computer that is not yet connected shows Offline, and shows Relay connected by itself once Relay confirms presence', async () => {
    const { status } = defaultState()
    const h = await openHarness({ status: { ...status, signed_in: true, this_device: { ...status.this_device, host_enabled: true } } })
    try {
      await h.page.getByTestId('connect-host-status').getByText('Offline').waitFor()
      await h.page.evaluate(() => {
        window.__STATE__.status.this_device.tunnel_connected = true
        window.__STATE__.status.this_device.relay_online = true
      })
      await h.page.getByTestId('connect-host-status').getByText('Relay connected').waitFor()
    } finally {
      await h.close()
    }
  })

  test('a sign-in that Relay no longer renews says so and is signed in to again', async () => {
    const { status } = defaultState()
    const h = await openHarness({
      status: { ...status, signed_in: true, account: { user_id: 'usr_demo', email: 'demo@example.test', tier: 'pro' } },
      signInExpired: true,
      authPolls: [{ status: 'pending' }, { status: 'authenticated', account: { user_id: 'usr_demo', email: 'demo@example.test', tier: 'pro' } }],
    })
    try {
      await h.page.getByTestId('connect-sign-in-expired').getByText('Sign-in expired').waitFor()
      await h.page.getByRole('button', { name: 'Sign in again' }).click()
      assert.equal(await revealAccountEmail(h.page, 'demo@example.test'), 'demo@example.test')
      assert.equal(await h.page.getByTestId('connect-sign-in-expired').count(), 0)
    } finally {
      await h.close()
    }
  })

  for (const [reason, testId, title] of [
    ['clock_wrong', 'connect-clock-error', "This computer's clock is wrong"],
    ['too_many_computers', 'connect-full-error', 'Your account has too many computers'],
    ['on_another_account', 'connect-account-error', 'This computer is still on another account'],
    ['removed_from_account', 'connect-removed-error', 'This computer was removed from your account'],
  ]) test(`a computer that is refused (${reason}) says so by itself, until it connects`, async () => {
    const { status } = defaultState()
    const h = await openHarness({ status: { ...status, signed_in: true, this_device: { ...status.this_device, host_enabled: true, reason_code: 'tunnel_disconnected' } } })
    const error = h.page.getByTestId(testId)
    try {
      await h.page.getByTestId('connect-host-status').getByText('Offline').waitFor()
      assert.equal(await error.count(), 0)
      await h.page.evaluate((code) => { window.__STATE__.status.this_device.reason_code = code }, reason)
      await error.getByText(title).waitFor()
      await h.page.evaluate(() => { Object.assign(window.__STATE__.status.this_device, { tunnel_connected: true, relay_online: true, reason_code: null }) })
      await h.page.getByTestId('connect-host-status').getByText('Relay connected').waitFor()
      assert.equal(await error.count(), 0)
    } finally {
      await h.close()
    }
  })

  test('completes Nabla Account PKCE sign-in polling and supports cancelling sign-in', async () => {
    const h = await openHarness({
      authPolls: [
        { status: 'pending' },
        { status: 'authenticated', account: { user_id: 'usr_demo', email: 'demo@example.test', tier: 'pro' } },
      ],
    })
    try {
      await h.page.evaluate(() => {
        window.__focusRequests = 0
        window.nabla = { desktop: { signIn: { focusWindow: () => { window.__focusRequests += 1 } } } }
      })
      await h.page.getByTestId('connect-sign-in').click()
      assert.equal(await revealAccountEmail(h.page, 'demo@example.test'), 'demo@example.test')
      assert.equal(await h.page.evaluate(() => window.__focusRequests), 1)
      assert.equal(await h.page.getByTestId('connect-account-tier').textContent(), 'Pro')
      const opened = await h.page.evaluate(() => window.__OPENED_URLS__)
      assert.equal(opened.length, 1)
      assert.match(opened[0], /^https:\/\/connect\.nablanous\.com\/v1\/auth\/authorize/)

      // Sign out and verify Cancel stops pending PKCE polling cleanly
      await h.page.getByTestId('connect-sign-out').click()
      await h.page.getByTestId('connect-sign-in').waitFor()
      await h.page.getByTestId('connect-sign-in').click()
      await h.page.getByTestId('connect-sign-in-cancel').waitFor()
      await h.page.getByTestId('connect-sign-in-cancel').click()
      await h.page.getByTestId('connect-sign-in').waitFor()
      assert.equal(await h.page.evaluate(() => window.__focusRequests), 1)
    } finally {
      await h.close()
    }
  })

  test('saves self-hosted relay URL and signs in with shared secret', async () => {
    const h = await openHarness()
    try {
      await h.page.getByTestId('connect-advanced-toggle').click()
      await h.page.getByTestId('connect-advanced-panel').waitFor()
      await h.page.getByTestId('connect-relay-url').fill('https://relay.internal.example')
      await h.page.getByTestId('connect-save-relay').click()
      await h.page.getByText('Relay URL saved').waitFor()
      assert.equal(await h.page.getByTestId('connect-relay-url').inputValue(), 'https://relay.internal.example')

      await h.page.getByTestId('connect-shared-secret').fill('top-secret-self-host-token')
      await h.page.getByTestId('connect-shared-secret-submit').click()
      assert.equal(await revealAccountEmail(h.page, 'owner@selfhost.local'), 'owner@selfhost.local')
      assert.equal(await h.page.getByTestId('connect-auth-mode').textContent(), 'Shared secret')
      assert.equal(await h.page.getByTestId('connect-shared-secret').inputValue(), '')
    } finally {
      await h.close()
    }
  })

  test('a status read that started before a save cannot put the old Device name back', async () => {
    const h = await openHarness()
    try {
      await h.page.getByTestId('connect-section').waitFor()
      // 다음 상태 읽기 하나의 답(지금 값)을 붙든다
      await h.page.evaluate(() => {
        const send = window.fetch
        let held = false
        window.fetch = async (url, options) => {
          const answer = await send(url, options)
          if (!held && String(url).includes('/api/connect/status')) {
            held = true
            await new Promise((resolve) => { window.__RELEASE__ = resolve })
          }
          return answer
        }
      })
      await h.page.getByTestId('connect-devices-refresh').click()
      await h.page.waitForFunction(() => typeof window.__RELEASE__ === 'function')
      await h.page.getByTestId('connect-device-name').fill('Studio Desk')
      await h.page.getByTestId('connect-device-name-save').click()
      await h.page.waitForFunction(() => window.__STATE__.status.this_device.name === 'Studio Desk')
      await h.page.waitForTimeout(50)
      await h.page.evaluate(() => window.__RELEASE__())
      await h.page.waitForTimeout(150)
      assert.equal(await h.page.getByTestId('connect-device-name').inputValue(), 'Studio Desk')
      assert.deepEqual(await h.page.evaluate(() => window.__CONNECT_TEST__.dirtyState.getDirtySnapshot().items), [])
    } finally {
      await h.close()
    }
  })

  test('one list that never answers does not hold back the other lists', async () => {
    const h = await openHarness({
      stall: ['/api/connect/clients'],
      devices: [{ device_id: 'dev_remote_002', name: 'Office Mac', platform: 'darwin', is_self: false, online: true, direct_endpoints: [], connected: false }],
      approvals: [{ approval_id: 'apr_1', client_jkt: 'jkt_1', client_device_id: 'dev_remote_002', client_label: 'Office Mac', verification_code: '123-456' }],
    })
    try {
      await h.page.getByTestId('connect-device-dev_remote_002').waitFor({ timeout: 3_000 })
      await h.page.getByTestId('connect-approvals-card').waitFor({ timeout: 3_000 })
    } finally {
      await h.close()
    }
  })

  test('a status reload keeps unsaved Device name and Relay URL edits, and the leave guard can discard or save them', async () => {
    const h = await openHarness()
    const guard = () => h.page.evaluate(() => window.__CONNECT_TEST__.dirtyState.getDirtySnapshot().items.map((e) => ({ label: e.label, canSave: e.canSave })))
    try {
      await h.page.getByTestId('connect-section').waitFor()
      assert.deepEqual(await guard(), [])

      await h.page.getByTestId('connect-advanced-toggle').click()
      await h.page.getByTestId('connect-relay-url').fill('https://relay.typing.example')
      await h.page.getByTestId('connect-device-name').fill('Half Typed')
      assert.deepEqual(await guard(), [{ label: 'Settings · Computers', canSave: true }])

      // 다른 설정의 저장과 목록 새로 고침이 상태를 다시 놓아도 고치던 글은 남는다
      await h.page.getByTestId('connect-host-enabled').click()
      await h.page.waitForFunction(() => document.querySelector('[data-testid="connect-host-enabled"]')?.getAttribute('aria-checked') === 'true')
      await h.page.evaluate(() => { window.__STATE__.status.this_device.name = 'Renamed Elsewhere' })
      await h.page.getByTestId('connect-devices-refresh').click()
      await h.page.waitForFunction(() => window.__CALLS__.filter((c) => c.pathname === '/api/connect/status').length >= 2)
      await h.page.waitForTimeout(100)
      assert.equal(await h.page.getByTestId('connect-device-name').inputValue(), 'Half Typed')
      assert.equal(await h.page.getByTestId('connect-relay-url').inputValue(), 'https://relay.typing.example')

      // 한 칸의 저장은 다른 칸의 고치던 글을 지우지 않는다
      await h.page.getByTestId('connect-device-name-save').click()
      await h.page.waitForFunction(() => window.__STATE__.status.this_device.name === 'Half Typed')
      await h.page.waitForTimeout(100)
      assert.equal(await h.page.getByTestId('connect-relay-url').inputValue(), 'https://relay.typing.example')

      await h.page.getByTestId('connect-shared-secret').fill('not-sent-yet')
      assert.deepEqual(await guard(), [{ label: 'Settings · Computers', canSave: false }])
      await h.page.evaluate(() => window.__CONNECT_TEST__.dirtyState.discardDirty())
      await h.page.waitForFunction(() => !window.__CONNECT_TEST__.dirtyState.getDirtySnapshot().dirty)
      assert.equal(await h.page.getByTestId('connect-relay-url').inputValue(), 'https://connect.nablanous.com')
      assert.equal(await h.page.getByTestId('connect-shared-secret').inputValue(), '')

      await h.page.getByTestId('connect-relay-url').fill('https://relay.saved.example')
      assert.deepEqual(await h.page.evaluate(() => window.__CONNECT_TEST__.dirtyState.saveDirty()), { ok: true, failed: [] })
      await h.page.waitForFunction(() => !window.__CONNECT_TEST__.dirtyState.getDirtySnapshot().dirty)
      assert.equal(await h.page.evaluate(() => window.__STATE__.status.relay_url), 'https://relay.saved.example')
    } finally {
      await h.close()
    }
  })

  test('keeps the device tunnel connected when only the MCP issuer fails', async () => {
    const status = defaultState().status
    const h = await openHarness({
      status: {
        ...status, signed_in: true, account: { user_id: 'usr_1', email: 'owner@example.test', tier: 'free' },
        this_device: { ...status.this_device, host_enabled: true, tunnel_connected: true,
          relay_online: true, reason_code: null, engine_mcp_error: 'issuer_mismatch' },
      },
    })
    try {
      await h.page.getByText(/issuer_mismatch/).waitFor()
      assert.equal(await h.page.getByTestId('connect-host-status').textContent(), 'Relay connected')
      assert.equal(await h.page.getByTestId('connect-engine-mcp-url').count(), 0)
    } finally {
      await h.close()
    }
  })

  test('toggles host_enabled, require_device_approval, direct_mode (showing endpoints), and updates device name', async () => {
    const engineMcpUrl = 'https://relay.example/v1/devices/dev_aaaaaaaaaaaaaaaaaaaaaaaaaa/engine/mcp'
    const h = await openHarness({
      engineMcpUrl,
      status: {
        ...defaultState().status,
        signed_in: true,
        account: { user_id: 'usr_1', email: 'owner@example.test', tier: 'free' },
      },
    })
    try {
      await h.page.getByTestId('connect-device-name').fill('Workstation Desk')
      await h.page.getByTestId('connect-device-name-save').click()
      await h.page.waitForFunction(() => window.__STATE__.status.this_device.name === 'Workstation Desk')

      assert.equal(await h.page.getByTestId('connect-engine-mcp-url').count(), 0)
      await h.page.getByTestId('connect-host-enabled').click()
      await h.page.waitForFunction(() => document.querySelector('[data-testid="connect-host-status"]')?.textContent === 'Relay connected')
      assert.equal(await h.page.getByTestId('connect-engine-mcp-url').textContent(), engineMcpUrl)

      await h.page.getByTestId('connect-require-approval').click()
      await h.page.waitForFunction(() => document.querySelector('[data-testid="connect-require-approval"]')?.getAttribute('aria-checked') === 'false')

      await h.page.getByTestId('connect-direct-mode').click()
      await h.page.getByTestId('connect-direct-endpoints').waitFor()
      const endpointsText = await h.page.getByTestId('connect-direct-endpoints').textContent()
      assert.match(endpointsText, /https:\/\/laptop\.tailnet\.ts\.net/)

      const settingsCalls = await h.page.evaluate(() => window.__CALLS__.filter((c) => c.method === 'PUT' && c.pathname === '/api/connect/settings'))
      assert.deepEqual(settingsCalls.map((c) => c.body), [
        { device_name: 'Workstation Desk' },
        { host_enabled: true },
        { require_device_approval: false },
        { direct_mode: 'private' },
      ])
    } finally {
      await h.close()
    }
  })

  test('Connect -> approval_required (XXX-XXX) -> Retry/Check Approval -> connected -> pairConnectDevice & Disconnect unpair', async () => {
    const h = await openHarness({
      status: {
        ...defaultState().status,
        signed_in: true,
        account: { user_id: 'usr_1', email: 'owner@example.test', tier: 'free' },
      },
      devices: [
        {
          device_id: 'dev_local_001',
          name: 'My Laptop',
          platform: 'windows',
          is_self: true,
          online: true,
          last_seen_at: Math.floor(Date.now() / 1000),
          engine_environment_id: 'env_local_001',
          direct_endpoints: [],
          connected: false,
          transport: null,
          local_proxy_origin: null,
          peer_linked: false,
        },
        {
          device_id: 'dev_desk_002',
          name: 'Home Desktop',
          platform: 'darwin',
          is_self: false,
          online: true,
          last_seen_at: Math.floor(Date.now() / 1000),
          engine_environment_id: 'env_desk_002',
          direct_endpoints: ['http://100.64.0.22:47222'],
          connected: false,
          transport: null,
          local_proxy_origin: null,
          peer_linked: false,
        },
      ],
      connectResponses: [
        {
          status: 'approval_required',
          device_id: 'dev_desk_002',
          approval_id: 'appr_77',
          verification_code: 'A7K-9QM',
          expires_at: Math.floor(Date.now() / 1000) + 300,
        },
        {
          status: 'connected',
          device_id: 'dev_desk_002',
          name: 'Home Desktop',
          environment_id: 'env_desk_002',
          proxy_origin: 'http://127.0.0.1:49200',
          credential: 'cred_one_time_xyz',
          transport: 'direct_tailscale',
        },
      ],
    })
    try {
      await h.page.getByTestId('connect-device-connect-dev_desk_002').click()
      await h.page.getByTestId('connect-device-approval-banner-dev_desk_002').waitFor()
      assert.equal(await h.page.getByTestId('connect-device-verification-code-dev_desk_002').textContent(), 'A7K-9QM')
      assert.deepEqual(await h.page.evaluate(() => window.__CALLS__.find(c => c.pathname.endsWith('/dev_desk_002/connect')).body),
        { manual_connect: true })
      const bannerText = await h.page.getByTestId('connect-device-approval-banner-dev_desk_002').textContent()
      assert.match(bannerText, /Confirm code A7K-9QM on Home Desktop to approve/)

      // Retry / Check Approval after host approved -> connects and invokes pairConnectDevice with exact args
      await h.page.getByTestId('connect-device-retry-dev_desk_002').click()
      await h.page.getByTestId('connect-device-disconnect-dev_desk_002').waitFor()
      assert.equal(await h.page.getByTestId('connect-device-transport-dev_desk_002').textContent(), 'Direct · Tailscale')

      const pairCalls = await h.page.evaluate(() => window.__PAIR_CALLS__)
      assert.deepEqual(pairCalls, [{
        proxyOrigin: 'http://127.0.0.1:49200',
        credential: 'cred_one_time_xyz',
        label: 'Home Desktop',
        environmentId: 'env_desk_002',
      }])

      // Chat's runtime got the pairing exactly as Connect gave it
      const posted = await h.page.evaluate(() => window.__POSTED__)
      assert.deepEqual(posted, [{
        kind: 'pair',
        request: { proxyOrigin: 'http://127.0.0.1:49200', credential: 'cred_one_time_xyz', label: 'Home Desktop', environmentId: 'env_desk_002' },
      }])

      // Open in Chat names the computer that just paired, so Chat opens it and not this PC
      await h.page.getByTestId('connect-device-open-chat-dev_desk_002').click()
      assert.equal(await h.page.evaluate(() => window.__OPEN_CHAT_CALLS__), 1)
      assert.deepEqual(await h.page.evaluate(() => window.__OPEN_CHAT_ARGS__), [['env_desk_002', { label: 'Home Desktop' }]])

      // Disconnect calls backend disconnect + unpairConnectDevice, which Chat's runtime unpairs
      await h.page.getByTestId('connect-device-disconnect-dev_desk_002').click()
      await h.page.getByTestId('connect-device-connect-dev_desk_002').waitFor()
      const unpairCalls = await h.page.evaluate(() => window.__UNPAIR_CALLS__)
      assert.deepEqual(unpairCalls, [{ environmentId: 'env_desk_002' }])
      const postedAfter = await h.page.evaluate(() => window.__POSTED__)
      assert.equal(postedAfter.length, 2)
      assert.deepEqual(postedAfter[1], { kind: 'unpair', request: { environmentId: 'env_desk_002' } })
    } finally {
      await h.close()
    }
  })

  describe('Open in Chat opens the computer that was just connected', () => {
    const remote = (id, name, environmentId, extra = {}) => ({
      device_id: id,
      name,
      platform: 'linux',
      is_self: false,
      online: true,
      last_seen_at: Math.floor(Date.now() / 1000),
      engine_environment_id: environmentId,
      direct_endpoints: [],
      connected: false,
      transport: null,
      local_proxy_origin: null,
      peer_linked: false,
      ...extra,
    })
    const connected = (id, name, environmentId, port) => ({
      status: 'connected',
      device_id: id,
      name,
      environment_id: environmentId,
      proxy_origin: `http://127.0.0.1:${port}`,
      credential: `cred_${id}`,
      transport: 'relay_e2ee',
    })
    const openChatArgs = (page) => page.evaluate(() => window.__OPEN_CHAT_ARGS__)

    test('carries the environment Chat paired even when the list has none, and is not offered without one', async () => {
      const h = await openHarness({
        devices: [
          remote('dev_fresh_010', 'Studio Mac', null),
          remote('dev_noenv_011', 'Old NAS', null, { connected: true, transport: 'relay_e2ee' }),
        ],
        connectResponses: [connected('dev_fresh_010', 'Studio Mac', 'env_fresh_010', 49210)],
      })
      try {
        // Connected but not paired on this page: a bare Open in Chat would land on this PC, so it offers pairing instead
        await h.page.getByTestId('connect-device-pair-chat-dev_noenv_011').waitFor()
        assert.equal(await h.page.getByTestId('connect-device-open-chat-dev_noenv_011').count(), 0)

        await h.page.getByTestId('connect-device-connect-dev_fresh_010').click()
        await h.page.getByTestId('connect-device-feedback-dev_fresh_010').getByText('Paired in Chat').waitFor()
        await h.page.getByTestId('connect-device-open-chat-dev_fresh_010').click()
        assert.deepEqual(await openChatArgs(h.page), [['env_fresh_010', { label: 'Studio Mac' }]])
      } finally {
        await h.close()
      }
    })

    test("regression: a Chat answer naming another computer fails the pairing on its row alone, and the list's id does not bring Open in Chat back", async () => {
      const h = await openHarness({
        devices: [remote('dev_desk_002', 'Home Desktop', 'env_desk_002')],
        connectResponses: [connected('dev_desk_002', 'Home Desktop', 'env_desk_002', 49200)],
      }, { runtimePairs: 'env_local_001' })
      try {
        await h.page.getByTestId('connect-device-connect-dev_desk_002').click()
        const feedback = h.page.getByTestId('connect-device-feedback-dev_desk_002')
        await feedback.waitFor()
        assert.equal(await feedback.getAttribute('role'), 'alert')
        // One line; Chat's own words wait behind a closed Details
        assert.equal(await feedback.locator('.notice-title').textContent(), 'Could not pair in Chat')
        const details = feedback.locator('details.notice-detail')
        assert.equal(await details.evaluate((el) => el.open), false)
        assert.match(await details.textContent(), /Chat paired a different computer than the one requested/)
        await h.page.getByTestId('connect-device-disconnect-dev_desk_002').waitFor()
        assert.equal(await h.page.getByTestId('connect-device-open-chat-dev_desk_002').count(), 0)
        assert.deepEqual(await openChatArgs(h.page), [])
        // The card does not say it again, open; it speaks only for a pairing this screen did not send, such as an earlier visit's
        const cardLine = h.page.getByTestId('connect-devices-error')
        assert.equal(await cardLine.count(), 0)
        await h.page.evaluate(() => window.__CONNECT_TEST__.runtimeHost.pairConnectDevice({
          proxyOrigin: 'http://127.0.0.1:49300', credential: 'pair_cred_earlier', environmentId: 'env_gpu_003',
        }).catch(() => {}))
        assert.equal(await cardLine.textContent(), 'Chat paired a different computer than the one requested')
      } finally {
        await h.close()
      }
    })

    test('choosing another computer while one is still pairing opens only the chosen one, and pairing never opens Chat', async () => {
      const h = await openHarness({
        devices: [
          remote('dev_desk_002', 'Home Desktop', 'env_desk_002'),
          remote('dev_gpu_003', 'GPU Server', 'env_gpu_003'),
        ],
        connectResponses: [
          connected('dev_desk_002', 'Home Desktop', 'env_desk_002', 49200),
          connected('dev_gpu_003', 'GPU Server', 'env_gpu_003', 49303),
        ],
      })
      try {
        // Chat holds the first computer's pairing until the test lets it answer
        await h.page.evaluate(() => {
          const answer = window.__RUNTIME__.answer
          window.__RUNTIME__.answer = (kind, request) => (kind === 'pair' && request.environmentId === 'env_desk_002'
            ? new Promise((resolve) => { window.finishDesk = () => resolve(answer(kind, request)) })
            : answer(kind, request))
        })
        await h.page.getByTestId('connect-device-connect-dev_desk_002').click()
        await h.page.waitForFunction(() => typeof window.finishDesk === 'function')

        await h.page.getByTestId('connect-device-connect-dev_gpu_003').click()
        await h.page.getByTestId('connect-device-feedback-dev_gpu_003').getByText('Paired in Chat').waitFor()
        assert.deepEqual(await openChatArgs(h.page), [])
        await h.page.getByTestId('connect-device-open-chat-dev_gpu_003').click()
        assert.deepEqual(await openChatArgs(h.page), [['env_gpu_003', { label: 'GPU Server' }]])

        // The first computer finishing later neither opens Chat nor changes what the chosen one opens
        await h.page.evaluate(() => window.finishDesk())
        await h.page.getByTestId('connect-device-feedback-dev_desk_002').getByText('Paired in Chat').waitFor()
        assert.deepEqual(await openChatArgs(h.page), [['env_gpu_003', { label: 'GPU Server' }]])
        await h.page.getByTestId('connect-device-open-chat-dev_gpu_003').click()
        await h.page.getByTestId('connect-device-open-chat-dev_desk_002').click()
        assert.deepEqual(await openChatArgs(h.page), [
          ['env_gpu_003', { label: 'GPU Server' }],
          ['env_gpu_003', { label: 'GPU Server' }],
          ['env_desk_002', { label: 'Home Desktop' }],
        ])
      } finally {
        await h.close()
      }
    })

    test("never offers Open in Chat with the list's id, this computer's own id or one that is not an id", async () => {
      const live = { connected: true, transport: 'relay_e2ee' }
      const h = await openHarness({
        devices: [
          remote('dev_mirror_012', 'Mirror', 'env_mirror_012', live),
          remote('dev_long_013', 'Long Name', 'env_long_013', live),
          remote('dev_bell_014', 'Bell', 'env_bell_014', live),
          remote('dev_office_015', 'Office', 'env_office_015', live),
        ],
        // Pairing them again answers with the id each one gives now
        connectResponses: [
          connected('dev_mirror_012', 'Mirror', 'env_local_001', 49212),
          connected('dev_long_013', 'Long Name', 'e'.repeat(257), 49213),
          connected('dev_bell_014', 'Bell', `env${String.fromCharCode(7)}014`, 49214),
          connected('dev_office_015', 'Office', 'env_office_015', 49215),
        ],
      })
      try {
        const ids = ['dev_mirror_012', 'dev_long_013', 'dev_bell_014', 'dev_office_015']
        // Connected before this page: none opens with the list's id, though each one's id would do
        for (const id of ids) {
          await h.page.getByTestId(`connect-device-pair-chat-${id}`).waitFor()
          assert.equal(await h.page.getByTestId(`connect-device-open-chat-${id}`).count(), 0, id)
        }
        for (const [id, settled] of [['dev_mirror_012', 'Paired in Chat'], ['dev_long_013', 'Could not pair in Chat'],
          ['dev_bell_014', 'Paired in Chat'], ['dev_office_015', 'Paired in Chat']]) {
          await h.page.getByTestId(`connect-device-pair-chat-${id}`).click()
          await h.page.getByTestId(`connect-device-feedback-${id}`).getByText(settled).waitFor()
        }
        await h.page.getByTestId('connect-device-open-chat-dev_office_015').waitFor()
        for (const id of ['dev_mirror_012', 'dev_long_013', 'dev_bell_014']) {
          assert.equal(await h.page.getByTestId(`connect-device-open-chat-${id}`).count(), 0, id)
        }
      } finally {
        await h.close()
      }
    })

    test('regression: a pairing answer that arrives after sign-out changes nothing, and the list id does not stand in for it', async () => {
      const h = await openHarness({
        status: { ...defaultState().status, signed_in: true, account: { user_id: 'usr_1', email: 'owner@example.test', tier: 'free' } },
        devices: [remote('dev_desk_002', 'Home Desktop', 'env_desk_002')],
        connectResponses: [connected('dev_desk_002', 'Home Desktop', 'env_desk_late', 49200)],
      })
      try {
        const held = await holdPairing(h.page, 'env_desk_late')
        await h.page.getByTestId('connect-device-connect-dev_desk_002').click()
        await held()
        await h.page.getByTestId('connect-sign-out').click()
        await h.page.getByTestId('connect-sign-in').waitFor()

        await h.page.evaluate(() => window.finish.env_desk_late())
        await h.page.waitForFunction(() => window.__PAIRS_SETTLED__ === 1)
        // A rename the next list read carries: once it shows, whatever the late answer changed has rendered
        await h.page.evaluate(() => { window.__STATE__.devices[0].name = 'Home Desktop (late)' })
        await h.page.getByTestId('connect-devices-refresh').click()
        await h.page.getByTestId('connect-device-dev_desk_002').getByText('Home Desktop (late)').waitFor()
        // Sign-out ended the pairing unpaired: no Open in Chat until a new pairing, and the row says so once
        assert.equal(await h.page.getByTestId('connect-device-open-chat-dev_desk_002').count(), 0)
        const feedback = h.page.getByTestId('connect-device-feedback-dev_desk_002')
        assert.equal(await feedback.locator('.notice-title').textContent(), 'Could not pair in Chat')
        assert.match(await feedback.locator('details.notice-detail').textContent(), /Signed out before Chat answered/)
        assert.equal(await h.page.getByTestId('connect-device-pair-retry-dev_desk_002').count(), 1)
        assert.equal(await h.page.getByTestId('connect-devices-error').count(), 0)
        assert.deepEqual(await openChatArgs(h.page), [])
      } finally {
        await h.close()
      }
    })

    test('regression: a computer still pairing in Chat offers no Open in Chat on Refresh or a later visit, then opens the id Chat paired', async () => {
      const h = await openHarness({
        devices: [remote('dev_desk_002', 'Home Desktop', 'env_desk_002')],
        // The answer names a newer environment than the list, so which id Open in Chat uses shows
        connectResponses: [connected('dev_desk_002', 'Home Desktop', 'env_desk_new', 49200)],
      })
      const waiting = async () => {
        await h.page.getByTestId('connect-device-disconnect-dev_desk_002').waitFor()
        await h.page.getByTestId('connect-device-pairing-dev_desk_002').waitFor()
        assert.equal(await h.page.getByTestId('connect-device-open-chat-dev_desk_002').count(), 0)
      }
      try {
        const held = await holdPairing(h.page, 'env_desk_new')
        await h.page.getByTestId('connect-device-connect-dev_desk_002').click()
        await held()
        await h.page.getByTestId('connect-devices-refresh').click()
        await waiting()
        await reopen(h.page)
        await waiting()

        await h.page.evaluate(() => window.finish.env_desk_new())
        await h.page.getByTestId('connect-device-open-chat-dev_desk_002').click()
        assert.deepEqual(await openChatArgs(h.page), [['env_desk_new', { label: 'Home Desktop' }]])
        assert.equal(await h.page.getByTestId('connect-device-pairing-dev_desk_002').count(), 0)
      } finally {
        await h.close()
      }
    })

    test("regression: before the connect answer reaches this page, neither Refresh nor a later visit opens the list's id, and the answer pairs once", async () => {
      const h = await openHarness({
        devices: [remote('dev_desk_002', 'Home Desktop', 'env_desk_002')],
        connectResponses: [connected('dev_desk_002', 'Home Desktop', 'env_desk_new', 49200)],
      })
      const waiting = async () => {
        await h.page.getByTestId('connect-device-disconnect-dev_desk_002').waitFor()
        await h.page.getByTestId('connect-device-pairing-dev_desk_002').waitFor()
        for (const action of ['open-chat', 'pair-chat', 'new-code']) {
          assert.equal(await h.page.getByTestId(`connect-device-${action}-dev_desk_002`).count(), 0, action)
        }
      }
      try {
        // The backend has connected it, so the list says so before Chat has been asked
        const held = await holdAnswer(h.page, 'connect')
        await h.page.getByTestId('connect-device-connect-dev_desk_002').click()
        await held()
        await h.page.getByTestId('connect-devices-refresh').click()
        await waiting()
        await reopen(h.page)
        await waiting()
        assert.equal(await h.page.evaluate(() => window.__PAIR_CALLS__.length), 0)

        await letAnswerThrough(h.page, 'connect')
        await h.page.getByTestId('connect-device-open-chat-dev_desk_002').click()
        assert.deepEqual(await openChatArgs(h.page), [['env_desk_new', { label: 'Home Desktop' }]])
        assert.equal(await h.page.evaluate(() => window.__PAIR_CALLS__.length), 1)
      } finally {
        await h.close()
      }
    })

    test('regression: a computer that connects while Settings is closed is still paired in Chat, by Relay or by code', async () => {
      const h = await openHarness({
        devices: [remote('dev_desk_002', 'Home Desktop', 'env_desk_002')],
        connectResponses: [connected('dev_desk_002', 'Home Desktop', 'env_desk_new', 49200)],
      })
      const leave = () => h.page.evaluate(() => window.__CONNECT_TEST__.unmount())
      const come = () => h.page.evaluate(() => window.__CONNECT_TEST__.mount(window.__MOUNT_PROPS__))
      try {
        const connectHeld = await holdAnswer(h.page, 'connect')
        await h.page.getByTestId('connect-device-connect-dev_desk_002').click()
        await connectHeld()
        await leave()
        await letAnswerThrough(h.page, 'connect')
        await h.page.waitForFunction(() => window.__PAIRS_SETTLED__ === 1)
        await come()
        await h.page.getByTestId('connect-device-open-chat-dev_desk_002').click()

        const redeemHeld = await holdAnswer(h.page, 'redeem')
        await openAdvanced(h.page)
        await h.page.getByTestId('connect-direct-input').fill('nabla-pair://v1/sample-offline-code')
        await h.page.getByTestId('connect-direct-redeem').click()
        await redeemHeld()
        await leave()
        await letAnswerThrough(h.page, 'redeem')
        await h.page.waitForFunction(() => window.__PAIRS_SETTLED__ === 2)
        await come()
        await h.page.getByTestId('connect-device-open-chat-dev_direct_009').click()
        assert.deepEqual(await openChatArgs(h.page), [
          ['env_desk_new', { label: 'Home Desktop' }],
          ['env_direct_009', { label: 'Studio Linux Box' }],
        ])
        assert.equal(await h.page.evaluate(() => window.__PAIR_CALLS__.length), 2)
      } finally {
        await h.close()
      }
    })

    test('regression: a computer that connects while a later visit is open is paired and shown there without Refresh', async () => {
      const h = await openHarness({
        devices: [remote('dev_desk_002', 'Home Desktop', 'env_desk_002')],
        connectResponses: [connected('dev_desk_002', 'Home Desktop', 'env_desk_new', 49200)],
      })
      try {
        // Its answer is still on the way when the list is first read again, so the later visit draws it unconnected
        await h.page.evaluate(() => {
          const api = window.__CONNECT_TEST__.connectApi
          const original = api.connectDevice
          api.connectDevice = (id) => new Promise((resolve, reject) => {
            api.connectDevice = original
            const release = () => { original(id).then(resolve, reject).finally(() => { release.delivered = true }) }
            window.release = { connect: release }
          })
        })
        await h.page.getByTestId('connect-device-connect-dev_desk_002').click()
        await h.page.waitForFunction(() => typeof window.release?.connect === 'function')
        await reopen(h.page)
        await h.page.getByTestId('connect-device-connect-dev_desk_002').waitFor()

        await letAnswerThrough(h.page, 'connect')
        await h.page.getByTestId('connect-device-open-chat-dev_desk_002').click()
        assert.deepEqual(await openChatArgs(h.page), [['env_desk_new', { label: 'Home Desktop' }]])
      } finally {
        await h.close()
      }
    })

    test("a computer connected before this page offers pairing instead of the list's id: Pair in Chat on the relay, a new code off it", async () => {
      const h = await openHarness({
        devices: [
          remote('dev_desk_002', 'Home Desktop', 'env_desk_002', { connected: true, transport: 'relay_e2ee' }),
          remote('dev_lab_016', 'Lab Box', 'env_lab_016', { connected: true, transport: 'direct_lan', online: false }),
        ],
        connectResponses: [connected('dev_desk_002', 'Home Desktop', 'env_desk_new', 49200)],
      })
      try {
        await h.page.getByTestId('connect-device-pair-chat-dev_desk_002').waitFor()
        for (const id of ['dev_desk_002', 'dev_lab_016']) {
          assert.equal(await h.page.getByTestId(`connect-device-open-chat-${id}`).count(), 0, id)
        }
        assert.equal(await h.page.getByTestId('connect-device-pair-chat-dev_lab_016').count(), 0)
        await h.page.getByTestId('connect-device-new-code-dev_lab_016').click()
        assert.equal(await h.page.evaluate(() => document.activeElement?.id), 'connect-direct-code-input')

        await h.page.getByTestId('connect-device-pair-chat-dev_desk_002').click()
        await h.page.getByTestId('connect-device-feedback-dev_desk_002').getByText('Paired in Chat').waitFor()
        assert.equal(await h.page.getByTestId('connect-device-pair-chat-dev_desk_002').count(), 0)
        await h.page.getByTestId('connect-device-open-chat-dev_desk_002').click()
        assert.deepEqual(await openChatArgs(h.page), [['env_desk_new', { label: 'Home Desktop' }]])
      } finally {
        await h.close()
      }
    })

    test('regression: a refused pairing keeps Open in Chat away on Refresh and a later visit, says so once, and Try again pairs it', async () => {
      const h = await openHarness({
        devices: [remote('dev_desk_002', 'Home Desktop', 'env_desk_002')],
        connectResponses: [
          connected('dev_desk_002', 'Home Desktop', 'env_desk_new', 49200),
          connected('dev_desk_002', 'Home Desktop', 'env_desk_new', 49201),
        ],
      })
      const refused = async () => {
        await h.page.getByTestId('connect-device-disconnect-dev_desk_002').waitFor()
        const feedback = h.page.getByTestId('connect-device-feedback-dev_desk_002')
        await feedback.getByText('Could not pair in Chat').waitFor()
        assert.equal(await feedback.locator('details.notice-detail').count(), 0)
        assert.ok(!(await h.page.locator('body').innerHTML()).includes('Chat is busy'))
        assert.equal(await h.page.getByTestId('connect-device-open-chat-dev_desk_002').count(), 0)
        assert.equal(await h.page.getByTestId('connect-devices-error').count(), 0)
      }
      try {
        const held = await holdPairing(h.page, 'env_desk_new')
        await h.page.getByTestId('connect-device-connect-dev_desk_002').click()
        await held()
        await h.page.evaluate(() => window.finish.env_desk_new('Chat is busy'))
        await refused()
        await h.page.getByTestId('connect-devices-refresh').click()
        await refused()
        await reopen(h.page)
        await refused()

        await h.page.getByTestId('connect-device-pair-retry-dev_desk_002').click()
        await h.page.getByTestId('connect-device-feedback-dev_desk_002').getByText('Paired in Chat').waitFor()
        await h.page.getByTestId('connect-device-open-chat-dev_desk_002').click()
        assert.deepEqual(await openChatArgs(h.page), [['env_desk_new', { label: 'Home Desktop' }]])
      } finally {
        await h.close()
      }
    })

    test("regression: an earlier visit's refused pairing is said once on its row, even while this visit's own pairing waits", async () => {
      const h = await openHarness({
        devices: [remote('dev_desk_002', 'Home Desktop', 'env_desk_002'), remote('dev_gpu_003', 'GPU Server', 'env_gpu_003')],
        connectResponses: [
          connected('dev_desk_002', 'Home Desktop', 'env_desk_002', 49200),
          connected('dev_gpu_003', 'GPU Server', 'env_gpu_003', 49303),
        ],
      })
      try {
        const deskHeld = await holdPairing(h.page, 'env_desk_002')
        await h.page.getByTestId('connect-device-connect-dev_desk_002').click()
        await deskHeld()
        await reopen(h.page)
        const gpuHeld = await holdPairing(h.page, 'env_gpu_003')
        await h.page.getByTestId('connect-device-connect-dev_gpu_003').click()
        await gpuHeld()

        await h.page.evaluate(() => window.finish.env_desk_002('Chat is busy'))
        const feedback = h.page.getByTestId('connect-device-feedback-dev_desk_002')
        await feedback.getByText('Could not pair in Chat').waitFor()
        assert.equal(await feedback.locator('details.notice-detail').count(), 0)
        assert.ok(!(await h.page.locator('body').innerHTML()).includes('Chat is busy'))
        assert.equal(await h.page.getByTestId('connect-devices-error').count(), 0)

        await h.page.evaluate(() => window.finish.env_gpu_003())
        await h.page.getByTestId('connect-device-feedback-dev_gpu_003').getByText('Paired in Chat').waitFor()
        assert.equal(await h.page.getByTestId('connect-devices-error').count(), 0)
      } finally {
        await h.close()
      }
    })

    test('signing out, disconnecting or removing forgets the computer Chat paired, one device at a time, and a refused unpair is said once on its row', async () => {
      const h = await openHarness({
        status: { ...defaultState().status, signed_in: true, account: { user_id: 'usr_1', email: 'owner@example.test', tier: 'free' } },
        devices: [
          remote('dev_desk_002', 'Home Desktop', 'env_desk_002'),
          remote('dev_gpu_003', 'GPU Server', 'env_gpu_003'),
          remote('dev_nas_004', 'Old NAS', 'env_nas_004'),
        ],
        // Each answer names a newer environment than the list, so which id Open in Chat uses shows
        connectResponses: [
          connected('dev_desk_002', 'Home Desktop', 'env_desk_new', 49200),
          connected('dev_gpu_003', 'GPU Server', 'env_gpu_new', 49303),
          connected('dev_nas_004', 'Old NAS', 'env_nas_new', 49404),
        ],
      })
      const opens = async (id) => {
        const before = (await openChatArgs(h.page)).length
        await h.page.getByTestId(`connect-device-open-chat-${id}`).click()
        return (await openChatArgs(h.page))[before][0]
      }
      try {
        for (const id of ['dev_desk_002', 'dev_gpu_003', 'dev_nas_004']) {
          await h.page.getByTestId(`connect-device-connect-${id}`).click()
          await h.page.getByTestId(`connect-device-feedback-${id}`).getByText('Paired in Chat').waitFor()
        }
        assert.equal(await opens('dev_gpu_003'), 'env_gpu_new')

        // Chat refuses to unpair the GPU server: its row says so, and the card does not repeat it
        await h.page.evaluate(() => {
          const answer = window.__RUNTIME__.answer
          window.__RUNTIME__.answer = (kind, request) => (kind === 'unpair' && request.environmentId === 'env_gpu_003'
            ? { ok: false, error: 'Chat is busy' }
            : answer(kind, request))
        })
        await h.page.getByTestId('connect-device-disconnect-dev_gpu_003').click()
        await h.page.getByTestId('connect-device-connect-dev_gpu_003').waitFor()
        assert.equal(await h.page.getByTestId('connect-device-feedback-dev_gpu_003').locator('.notice-title').textContent(), 'Could not unpair from Chat')
        assert.equal(await h.page.getByTestId('connect-devices-error').count(), 0)
        await h.page.getByTestId('connect-device-remove-dev_nas_004').click()
        await h.page.getByTestId('connect-device-dev_nas_004').waitFor({ state: 'detached' })

        // Both come back connected from elsewhere: only the list's id is known for them, so they offer pairing, not Open in Chat
        await h.page.evaluate(() => {
          const st = window.__STATE__
          st.devices = st.devices.map((d) => (d.device_id === 'dev_gpu_003' ? { ...d, connected: true, transport: 'relay_e2ee' } : d))
          st.devices.push({ ...st.devices[0], device_id: 'dev_nas_004', name: 'Old NAS', engine_environment_id: 'env_nas_004' })
        })
        await h.page.getByTestId('connect-devices-refresh').click()
        for (const id of ['dev_gpu_003', 'dev_nas_004']) {
          await h.page.getByTestId(`connect-device-pair-chat-${id}`).waitFor()
          assert.equal(await h.page.getByTestId(`connect-device-open-chat-${id}`).count(), 0, id)
        }
        assert.equal(await opens('dev_desk_002'), 'env_desk_new')

        // Sign-out ends the Relay connections, so their pairings are forgotten too: no Open in Chat with the list's id
        await h.page.getByTestId('connect-sign-out').click()
        await h.page.getByTestId('connect-sign-in').waitFor()
        await h.page.getByTestId('connect-device-pair-chat-dev_desk_002').waitFor()
        assert.equal(await h.page.getByTestId('connect-device-open-chat-dev_desk_002').count(), 0)
        assert.deepEqual((await openChatArgs(h.page)).map(([id]) => id), ['env_gpu_new', 'env_desk_new'])
      } finally {
        await h.close()
      }
    })
  })

  test('approves and denies pending device approvals on the host card', async () => {
    const h = await openHarness({
      approvals: [
        {
          approval_id: 'appr_allow_1',
          client_device_id: 'dev_client_a',
          client_label: 'Travel Laptop',
          client_jkt: 'jkt_travel_laptop',
          verification_code: 'B4M-2WX',
          requested_role: 'client',
          created_at: Math.floor(Date.now() / 1000),
          expires_at: Math.floor(Date.now() / 1000) + 300,
          status: 'pending',
        },
        {
          approval_id: 'appr_deny_2',
          client_device_id: 'dev_client_b',
          client_label: 'Unknown Tablet',
          client_jkt: 'jkt_unknown_tablet',
          verification_code: 'Z9Q-1KT',
          requested_role: 'peer',
          created_at: Math.floor(Date.now() / 1000),
          expires_at: Math.floor(Date.now() / 1000) + 300,
          status: 'pending',
        },
      ],
    })
    try {
      await h.page.getByTestId('connect-approvals-card').waitFor()
      assert.equal(await h.page.getByTestId('connect-approval-code-appr_allow_1').textContent(), 'B4M-2WX')
      assert.equal(await h.page.getByTestId('connect-approval-code-appr_deny_2').textContent(), 'Z9Q-1KT')

      await h.page.getByTestId('connect-approve-appr_allow_1').click()
      await h.page.waitForFunction(() => !document.querySelector('[data-testid="connect-approval-appr_allow_1"]'))
      await h.page.getByTestId('connect-client-jkt_travel_laptop').waitFor()

      await h.page.getByTestId('connect-deny-appr_deny_2').click()
      await h.page.waitForFunction(() => !document.querySelector('[data-testid="connect-approvals-card"]'))

      const calls = await h.page.evaluate(() => window.__CALLS__.filter((c) => c.pathname.startsWith('/api/connect/approvals/')))
      assert.deepEqual(calls.map((c) => `${c.method} ${c.pathname}`), [
        'POST /api/connect/approvals/appr_allow_1/approve',
        'POST /api/connect/approvals/appr_deny_2/deny',
      ])
    } finally {
      await h.close()
    }
  })

  test('toggles Agent Delegation (PeerLinks) ON and OFF for a connected device', async () => {
    const h = await openHarness({
      devices: [
        {
          device_id: 'dev_gpu_003',
          name: 'GPU Server',
          platform: 'linux',
          is_self: false,
          online: true,
          last_seen_at: Math.floor(Date.now() / 1000),
          engine_environment_id: 'env_gpu_003',
          direct_endpoints: [],
          connected: true,
          transport: 'relay_e2ee',
          local_proxy_origin: 'http://127.0.0.1:49303',
          peer_linked: false,
        },
      ],
    })
    try {
      await h.page.getByTestId('connect-device-transport-dev_gpu_003').waitFor()
      assert.equal(await h.page.getByTestId('connect-device-transport-dev_gpu_003').textContent(), 'Relay · E2EE')

      const toggle = h.page.getByTestId('connect-device-peer-link-dev_gpu_003')
      assert.equal(await toggle.getAttribute('aria-checked'), 'false')
      await toggle.click()
      await h.page.waitForFunction(() => document.querySelector('[data-testid="connect-device-peer-link-dev_gpu_003"]')?.getAttribute('aria-checked') === 'true')

      await toggle.click()
      await h.page.waitForFunction(() => document.querySelector('[data-testid="connect-device-peer-link-dev_gpu_003"]')?.getAttribute('aria-checked') === 'false')

      const calls = await h.page.evaluate(() => window.__CALLS__.filter((c) => c.pathname.startsWith('/api/connect/peer-links') && c.method !== 'GET'))
      assert.deepEqual(calls, [
        { method: 'POST', pathname: '/api/connect/peer-links', body: { device_id: 'dev_gpu_003', manual_connect: true } },
        { method: 'DELETE', pathname: '/api/connect/peer-links/env_gpu_003', body: null },
      ])
    } finally {
      await h.close()
    }
  })

  test('creates and redeems offline direct pairing codes and pairs in Chat, and says a refused pairing once in its own card', async () => {
    const h = await openHarness()
    try {
      await openAdvanced(h.page)
      await h.page.getByTestId('connect-direct-create').click()
      await h.page.getByTestId('connect-direct-code').waitFor()
      assert.match(await h.page.getByTestId('connect-direct-code').textContent(), /^nabla-pair:\/\/v1\//)
      assert.match(await h.page.getByTestId('connect-direct-countdown').textContent(), /^Expires in /)

      await h.page.getByTestId('connect-direct-input').fill('nabla-pair://v1/sample-offline-code')
      await h.page.getByTestId('connect-direct-redeem').click()
      await h.page.getByTestId('connect-direct-notice').waitFor()
      assert.match(await h.page.getByTestId('connect-direct-notice').textContent(), /Studio Linux Box/)
      await h.page.getByTestId('connect-direct-open-chat').click()
      assert.deepEqual(await h.page.evaluate(() => window.__OPEN_CHAT_ARGS__), [['env_direct_009', { label: 'Studio Linux Box' }]])

      const pairCalls = await h.page.evaluate(() => window.__PAIR_CALLS__)
      assert.deepEqual(pairCalls, [{
        proxyOrigin: 'http://127.0.0.1:49109',
        credential: 'pair_cred_direct_009',
        label: 'Studio Linux Box',
        environmentId: 'env_direct_009',
      }])

      // Chat refuses the next computer: the Direct card says so, and neither its row nor the devices card repeats it
      await h.page.evaluate(() => {
        const st = window.__STATE__
        st.directRedeemResponse = { ...st.directRedeemResponse, device_id: 'dev_direct_010', name: 'Lab Box', environment_id: 'env_direct_010' }
        const answer = window.__RUNTIME__.answer
        window.__RUNTIME__.answer = (kind, request) => (kind === 'pair' ? { ok: false, error: 'Chat is busy' } : answer(kind, request))
      })
      await h.page.getByTestId('connect-direct-input').fill('nabla-pair://v1/sample-offline-code')
      await h.page.getByTestId('connect-direct-redeem').click()
      await h.page.getByTestId('connect-direct-error').waitFor()
      assert.equal(await h.page.getByTestId('connect-devices-error').count(), 0)
      // regression: the list shows it connected, yet its id does not bring Open in Chat back
      await h.page.getByTestId('connect-devices-refresh').click()
      await h.page.getByTestId('connect-device-disconnect-dev_direct_010').waitFor()
      assert.equal(await h.page.getByTestId('connect-device-open-chat-dev_direct_010').count(), 0)
      assert.equal(await h.page.getByTestId('connect-device-feedback-dev_direct_010').count(), 0)
      assert.equal(await h.page.getByTestId('connect-device-open-chat-dev_direct_009').count(), 1)

      // A later visit has no Direct card line, so the row says it once and points to a new code
      await reopen(h.page)
      await h.page.getByTestId('connect-device-feedback-dev_direct_010').getByText('Could not pair in Chat').waitFor()
      await h.page.getByTestId('connect-device-pair-code-dev_direct_010').click()
      assert.equal(await h.page.evaluate(() => document.activeElement?.id), 'connect-direct-code-input')
      assert.equal(await h.page.getByTestId('connect-device-open-chat-dev_direct_010').count(), 0)
      assert.equal(await h.page.getByTestId('connect-devices-error').count(), 0)
    } finally {
      await h.close()
    }
  })

  test('regression: a Direct pairing still waiting offers no Open in Chat, and its late answer after remove, disconnect or sign-out brings none back', async () => {
    const h = await openHarness({
      status: { ...defaultState().status, signed_in: true, account: { user_id: 'usr_1', email: 'owner@example.test', tier: 'free' } },
    })
    const redeemHeld = async (n) => {
      const environmentId = `env_direct_00${n}`
      await h.page.evaluate(({ n, environmentId }) => {
        const st = window.__STATE__
        st.directRedeemResponse = { ...st.directRedeemResponse, device_id: `direct_00${n}`, name: `Studio ${n}`, environment_id: environmentId }
      }, { n, environmentId })
      const held = await holdPairing(h.page, environmentId)
      await h.page.getByTestId('connect-direct-input').fill('nabla-pair://v1/sample-offline-code')
      await h.page.getByTestId('connect-direct-redeem').click()
      await held()
      // The list already shows it connected while Chat pairs it
      await h.page.getByTestId('connect-devices-refresh').click()
      await h.page.getByTestId(`connect-device-pairing-direct_00${n}`).waitFor()
      assert.equal(await h.page.getByTestId(`connect-device-open-chat-direct_00${n}`).count(), 0)
      return environmentId
    }
    const lateAnswerChangesNothing = async (environmentId, n) => {
      await h.page.evaluate((id) => window.finish[id](), environmentId)
      // The redeem ends once its answer is in: the button comes back for the code still in the field
      await h.page.waitForFunction(() => !document.querySelector('[data-testid="connect-direct-redeem"]').disabled)
      assert.equal(await h.page.getByTestId('connect-direct-notice').count(), 0)
      assert.equal(await h.page.getByTestId('connect-direct-open-chat').count(), 0)
      assert.equal(await h.page.getByTestId(`connect-device-open-chat-direct_00${n}`).count(), 0)
    }
    try {
      await openAdvanced(h.page)
      const removed = await redeemHeld(1)
      await h.page.getByTestId('connect-device-remove-direct_001').click()
      await h.page.getByTestId('connect-device-direct_001').waitFor({ state: 'detached' })
      await lateAnswerChangesNothing(removed, 1)

      const disconnected = await redeemHeld(2)
      await h.page.getByTestId('connect-device-disconnect-direct_002').click()
      await h.page.getByTestId('connect-device-connect-direct_002').waitFor()
      await lateAnswerChangesNothing(disconnected, 2)

      // Direct stays connected after sign-out, so its row says the pairing did not finish and points to a new code
      const signedOut = await redeemHeld(3)
      await h.page.getByTestId('connect-sign-out').click()
      await h.page.getByTestId('connect-sign-in').waitFor()
      await lateAnswerChangesNothing(signedOut, 3)
      const feedback = h.page.getByTestId('connect-device-feedback-direct_003')
      await feedback.getByText('Could not pair in Chat').waitFor()
      assert.match(await feedback.locator('details.notice-detail').textContent(), /Signed out before Chat answered/)
      assert.equal(await h.page.getByTestId('connect-device-pair-code-direct_003').count(), 1)
      assert.deepEqual(await h.page.evaluate(() => window.__OPEN_CHAT_ARGS__), [])
    } finally {
      await h.close()
    }
  })

  test('regression: a Direct code answer that comes after remove, disconnect or sign-out pairs nothing and brings no Open in Chat back', async () => {
    const h = await openHarness({
      status: { ...defaultState().status, signed_in: true, account: { user_id: 'usr_1', email: 'owner@example.test', tier: 'free' } },
    })
    // The backend has taken the code and saved the computer, so the list shows it, but the answer has yet to come
    const redeemHeld = async (n) => {
      await h.page.evaluate((n) => {
        const st = window.__STATE__
        st.directRedeemResponse = { ...st.directRedeemResponse, device_id: `direct_00${n}`, name: `Studio ${n}`, environment_id: `env_direct_00${n}` }
      }, n)
      const held = await holdAnswer(h.page, 'redeem')
      await h.page.getByTestId('connect-direct-input').fill('nabla-pair://v1/sample-offline-code')
      await h.page.getByTestId('connect-direct-redeem').click()
      await held()
      await h.page.getByTestId('connect-devices-refresh').click()
      await h.page.getByTestId(`connect-device-disconnect-direct_00${n}`).waitFor()
      assert.equal(await h.page.getByTestId(`connect-device-open-chat-direct_00${n}`).count(), 0)
    }
    const lateAnswerChangesNothing = async (n) => {
      await letAnswerThrough(h.page, 'redeem')
      await h.page.waitForFunction(() => !document.querySelector('[data-testid="connect-direct-redeem"]').disabled)
      assert.equal(await h.page.getByTestId('connect-direct-notice').count(), 0)
      assert.equal(await h.page.getByTestId('connect-direct-open-chat').count(), 0)
      assert.equal(await h.page.getByTestId(`connect-device-open-chat-direct_00${n}`).count(), 0)
      assert.equal(await h.page.evaluate(() => window.__PAIR_CALLS__.length), 0)
    }
    try {
      await openAdvanced(h.page)
      await redeemHeld(1)
      await h.page.getByTestId('connect-device-remove-direct_001').click()
      await h.page.getByTestId('connect-devices-empty').waitFor()
      await lateAnswerChangesNothing(1)
      assert.equal(await h.page.getByTestId('connect-devices-empty').count(), 1)

      await redeemHeld(2)
      await h.page.getByTestId('connect-device-disconnect-direct_002').click()
      await h.page.getByTestId('connect-device-connect-direct_002').waitFor()
      await lateAnswerChangesNothing(2)

      // Direct stays connected after sign-out: its row asks for a new code, never the list's id
      await redeemHeld(3)
      await h.page.getByTestId('connect-sign-out').click()
      await h.page.getByTestId('connect-sign-in').waitFor()
      await lateAnswerChangesNothing(3)
      await h.page.getByTestId('connect-device-new-code-direct_003').waitFor()
      assert.deepEqual(await h.page.evaluate(() => window.__OPEN_CHAT_ARGS__), [])
    } finally {
      await h.close()
    }
  })

  test('regression: a Direct code answer that comes after signing out in Settings › Account, with Computers closed, pairs nothing', async () => {
    const h = await openHarness({
      status: { ...defaultState().status, signed_in: true, account: { user_id: 'usr_1', email: 'owner@example.test', tier: 'free' } },
    })
    try {
      const held = await holdAnswer(h.page, 'redeem')
      await openAdvanced(h.page)
      await h.page.getByTestId('connect-direct-input').fill('nabla-pair://v1/sample-offline-code')
      await h.page.getByTestId('connect-direct-redeem').click()
      await held()
      await h.page.evaluate(() => window.__CONNECT_TEST__.unmount())
      // Settings › Account and the account menu sign out here, never through Computers
      await h.page.evaluate(() => window.__CONNECT_TEST__.signOutOfNablaAccount())
      await letAnswerThrough(h.page, 'redeem')
      assert.equal(await h.page.evaluate(() => window.__PAIR_CALLS__.length), 0)

      await reopen(h.page)
      await h.page.getByTestId('connect-sign-in').waitFor()
      // Direct stays connected after sign-out: its row asks for a new code, never the list's id
      await h.page.getByTestId('connect-device-new-code-dev_direct_009').waitFor()
      assert.equal(await h.page.getByTestId('connect-device-open-chat-dev_direct_009').count(), 0)
      assert.equal(await h.page.evaluate(() => window.__PAIR_CALLS__.length), 0)
    } finally {
      await h.close()
    }
  })

  test('revokes an authorized remote client from the Authorized Remote Devices list', async () => {
    const h = await openHarness({
      clients: [
        {
          client_jkt: 'jkt_old_laptop_abc',
          client_device_id: 'dev_old_01',
          client_label: 'Old MacBook',
          approved_at: 1795000000,
          last_used_at: 1795050000,
        },
      ],
    })
    try {
      await h.page.getByTestId('connect-client-jkt_old_laptop_abc').waitFor()
      await h.page.getByTestId('connect-client-revoke-jkt_old_laptop_abc').click()
      await h.page.waitForFunction(() => !document.querySelector('[data-testid="connect-client-jkt_old_laptop_abc"]'))

      const revokeCalls = await h.page.evaluate(() => window.__CALLS__.filter((c) => c.method === 'DELETE' && c.pathname.startsWith('/api/connect/clients/')))
      assert.equal(revokeCalls.length, 1)
      assert.equal(revokeCalls[0].pathname, '/api/connect/clients/jkt_old_laptop_abc')
    } finally {
      await h.close()
    }
  })

  test('waits for Chat before pairing, refuses a non-loopback proxy origin, and an unpair cancels a waiting pair', async () => {
    const h = await openHarness({}, { runtimeUp: false })
    try {
      const result = await h.page.evaluate(async () => {
        const { runtimeHost, sections } = window.__CONNECT_TEST__

        let rejectedBadOrigin = false
        try {
          await runtimeHost.pairConnectDevice({
            proxyOrigin: 'https://evil.example',
            credential: 'cred_1',
            label: 'Bad',
            environmentId: 'env_bad',
          })
        } catch {
          rejectedBadOrigin = true
        }

        // While Chat is not up, a pairing waits: its promise settles only with Chat's answer
        let settled = false
        const pairPromise = runtimeHost.pairConnectDevice({
          proxyOrigin: 'http://127.0.0.1:49555',
          credential: 'cred_queued',
          label: 'Queued Desk',
          environmentId: 'env_queued',
        })
        pairPromise.then(() => { settled = true }, () => {})
        await new Promise((resolve) => setTimeout(resolve, 50))
        const settledEarly = settled
        const postedWhileDown = window.__POSTED__.length
        window.__RUNTIME__.up = true
        const settledResult = await pairPromise

        // An unpair cancels a pairing still waiting for Chat, so its credential is not held
        window.__RUNTIME__.up = false
        let unpairCancelledPair = false
        const stalePair = runtimeHost.pairConnectDevice({
          proxyOrigin: 'http://127.0.0.1:49556',
          credential: 'cred_to_wipe',
          label: 'Stale Desk',
          environmentId: 'env_stale',
        })
        const staleHandled = stalePair.catch(() => { unpairCancelledPair = true })
        const unpairPromise = runtimeHost.unpairConnectDevice({ environmentId: 'env_stale' })
        await staleHandled
        window.__RUNTIME__.up = true
        await unpairPromise

        // A pairing whose wait runs out while Chat stays down is refused
        window.__RUNTIME__.up = false
        let ttlExpired = false
        try {
          await runtimeHost.pairConnectDevice({
            proxyOrigin: 'http://127.0.0.1:49557',
            credential: 'cred_ttl',
            label: 'TTL Desk',
            environmentId: 'env_ttl',
            queueTtlMs: 20,
          })
        } catch {
          ttlExpired = true
        }

        const connectSection = sections.sectionById('connect')

        return {
          rejectedBadOrigin,
          settledEarly,
          postedWhileDown,
          settledOk: settledResult.ok,
          unpairCancelledPair,
          posted: window.__POSTED__.map(({ kind, request }) => [kind, request.environmentId]),
          ttlExpired,
          connectSection,
        }
      })

      assert.equal(result.rejectedBadOrigin, true)
      assert.equal(result.settledEarly, false)
      assert.equal(result.postedWhileDown, 0)
      assert.equal(result.settledOk, true)
      assert.equal(result.unpairCancelledPair, true)
      assert.deepEqual(result.posted, [['pair', 'env_queued'], ['unpair', 'env_stale']])
      assert.equal(result.ttlExpired, true)
      assert.equal(result.connectSection.id, 'connect')
      assert.equal(result.connectSection.group, 'computer')
      assert.equal(result.connectSection.title, 'Computers')
      assert.equal(result.connectSection.engine, 'connections')
    } finally {
      await h.close()
    }
  })

  test('creates verified HTTPS pairing link and handles missing clipboard API without false Copied state', async () => {
    const h = await openHarness({
      status: {
        ...defaultState().status,
        this_device: {
          ...defaultState().status.this_device,
          direct_mode: 'private',
        },
      },
    })
    try {
      await h.page.getByTestId('connect-direct-endpoints').waitFor()
      const endpointsText = await h.page.getByTestId('connect-direct-endpoints').textContent()
      assert.match(endpointsText, /HTTPS · https:\/\/laptop\.tailnet\.ts\.net/)

      await openAdvanced(h.page)
      await h.page.getByTestId('connect-pairing-link-create').click()
      await h.page.getByTestId('connect-pairing-link-offer').waitFor()
      assert.equal(await h.page.getByTestId('connect-pairing-link-code').textContent(), 'lan_pair_cred_xyz')
      assert.match(await h.page.getByTestId('connect-pairing-link-countdown').textContent(), /^Expires in /)
      await h.page.getByTestId('connect-pairing-link-copy-0').waitFor()
      await h.page.getByTestId('connect-pairing-link-copy-code').waitFor()

      // Remove navigator.clipboard to verify we NEVER report Copied when clipboard API is absent
      await h.page.evaluate(() => {
        Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true })
      })
      await h.page.getByTestId('connect-pairing-link-copy-code').click()
      await h.page.getByTestId('connect-pairing-link-error').waitFor()
      assert.match(await h.page.getByTestId('connect-pairing-link-error').textContent(), /Clipboard is unavailable/)
      assert.equal(await h.page.getByTestId('connect-pairing-link-copy-code').textContent(), 'Copy code')

      const calls = await h.page.evaluate(() => window.__CALLS__.filter((c) => c.pathname === '/api/connect/pairing-link'))
      assert.equal(calls.length, 1)
      assert.equal(calls[0].method, 'POST')
    } finally {
      await h.close()
    }
  })

  test('disables pairing link creation and shows empty state even when direct_endpoints contains unusable Mode 2 URLs', async () => {
    const h = await openHarness({
      status: {
        ...defaultState().status,
        this_device: {
          ...defaultState().status.this_device,
          direct_mode: 'private',
          direct_endpoints: ['https://mode2-serve.tailnet.ts.net'],
          lan_endpoints: [],
        },
      },
    })
    try {
      await h.page.getByTestId('connect-direct-endpoints').waitFor()
      assert.equal(await h.page.getByTestId('connect-pairing-link-create').isDisabled(), true)
      const diag = h.page.getByTestId('connect-direct-diagnostic')
      await diag.waitFor()
      assert.equal(await diag.getAttribute('data-diagnostic-code'), 'probe_failed')
      const text = await h.page.getByTestId('connect-direct-endpoints').textContent()
      assert.match(text, /HTTPS check failed/)
      assert.doesNotMatch(text, /mode2-serve\.tailnet\.ts\.net/i)
    } finally {
      await h.close()
    }
  })

  test('renders distinct actionable Direct pairing diagnostics for HTTPS missing, Mode 2 proxy, untrusted cert, outdated engine, and offline errors', async () => {
    const cases = [
      {
        diagnostic: { code: 'https_not_configured', cleartext_only: false, cleartext_candidates: 0, https_candidates: 0 },
        label: 'HTTPS not configured',
        reasonRe: /No HTTPS direct endpoint is configured/,
        actionRe: /Expose this engine over trusted HTTPS/,
      },
      {
        diagnostic: { code: 'https_not_configured', cleartext_only: true, cleartext_candidates: 2, https_candidates: 0 },
        label: 'HTTPS required',
        reasonRe: /Only plain HTTP LAN or Tailscale addresses were found/,
        actionRe: /Configure a trusted HTTPS endpoint/,
      },
      {
        diagnostic: { code: 'mode2_browser_proxy', cleartext_only: false, cleartext_candidates: 0, https_candidates: 1 },
        label: 'Browser proxy detected',
        reasonRe: /Mode 2 browser proxy and blocks Bearer tokens/,
        actionRe: /without proxy headers/,
      },
      {
        diagnostic: { code: 'tls_untrusted', cleartext_only: false, cleartext_candidates: 0, https_candidates: 1 },
        label: 'Untrusted certificate',
        reasonRe: /certificate is not trusted/,
        actionRe: /Tailscale HTTPS or a shared CA/,
      },
      {
        diagnostic: { code: 'tls_error', cleartext_only: false, cleartext_candidates: 0, https_candidates: 1 },
        label: 'TLS handshake failed',
        reasonRe: /did not complete a valid TLS handshake/,
        actionRe: /serves valid HTTPS\/TLS/,
      },
      {
        diagnostic: { code: 'cors_blocked', cleartext_only: false, cleartext_candidates: 0, https_candidates: 1 },
        label: 'Cross-origin blocked',
        reasonRe: /cross-origin token exchange or Bearer headers/,
        actionRe: /Allow cross-origin POST and Authorization/,
      },
      {
        diagnostic: { code: 'engine_outdated', cleartext_only: false, cleartext_candidates: 0, https_candidates: 0 },
        label: 'Engine update required',
        reasonRe: /does not support Nabla Connect Direct pairing/,
        actionRe: /Update Nabla and restart the chat engine/,
      },
      {
        diagnostic: { code: 'engine_unreachable', cleartext_only: false, cleartext_candidates: 0, https_candidates: 0 },
        label: 'Chat engine offline',
        reasonRe: /local chat engine could not be reached/,
        actionRe: /Open Chat or restart Nabla/,
      },
      {
        diagnostic: { code: 'non_private_endpoint', cleartext_only: false, cleartext_candidates: 0, https_candidates: 1 },
        label: 'Non-private address',
        reasonRe: /resolved outside private LAN and Tailscale/,
        actionRe: /private LAN or Tailscale address/,
      },
      {
        diagnostic: { code: 'endpoint_forbidden', cleartext_only: false, cleartext_candidates: 0, https_candidates: 1 },
        label: 'Access refused',
        reasonRe: /HTTP 403 Forbidden/,
        actionRe: /endpoint access rules or proxy auth/,
      },
      {
        diagnostic: { code: 'endpoint_unreachable', cleartext_only: false, cleartext_candidates: 0, https_candidates: 1 },
        label: 'Endpoint unreachable',
        reasonRe: /Could not connect to the configured HTTPS Direct endpoint/,
        actionRe: /running and reachable/,
      },
    ]

    for (const c of cases) {
      const h = await openHarness({
        status: {
          ...defaultState().status,
          this_device: {
            ...defaultState().status.this_device,
            direct_mode: 'private',
            direct_endpoints: ['https://hidden-unusable.tailnet.ts.net'],
            lan_endpoints: [],
            direct_pairing_diagnostic: c.diagnostic,
          },
        },
      })
      try {
        const diag = h.page.getByTestId('connect-direct-diagnostic')
        await diag.waitFor()
        assert.equal(await diag.getAttribute('data-diagnostic-code'), c.diagnostic.code)
        assert.equal(await h.page.getByTestId('connect-direct-diagnostic-label').textContent(), c.label)
        assert.match(await h.page.getByTestId('connect-direct-diagnostic-reason').textContent(), c.reasonRe)
        assert.match(await h.page.getByTestId('connect-direct-diagnostic-action').textContent(), c.actionRe)
        assert.equal(await h.page.getByTestId('connect-pairing-link-create').isDisabled(), true)
        assert.doesNotMatch(await diag.textContent(), /hidden-unusable\.tailnet\.ts\.net/i)
      } finally {
        await h.close()
      }
    }

    // Outdated engine notice also surfaces before enabling Direct mode, and Direct offline pairing errors format structured diagnostics.
    const hErr = await openHarness({
      status: {
        ...defaultState().status,
        this_device: {
          ...defaultState().status.this_device,
          direct_mode: 'off',
          engine_connect_supported: false,
          lan_endpoints: [],
        },
      },
      directRedeemError: {
        status: 502,
        body: {
          error: { code: 'direct_unreachable', message: 'raw fallback' },
          detail: 'raw fallback',
          diagnostic: { code: 'tls_untrusted' },
        },
      },
    })
    try {
      await hErr.page.getByTestId('connect-engine-outdated').waitFor()
      assert.match(await hErr.page.getByTestId('connect-engine-outdated').textContent(), /Engine update required/)

      await openAdvanced(hErr.page)
      await hErr.page.getByTestId('connect-direct-input').fill('nabla-pair://v1/sample-untrusted-cert')
      await hErr.page.getByTestId('connect-direct-redeem').click()
      await hErr.page.getByTestId('connect-direct-error').waitFor()
      const errText = await hErr.page.getByTestId('connect-direct-error').textContent()
      assert.match(errText, /Untrusted certificate/)
      assert.match(errText, /Tailscale HTTPS or a shared CA/)
    } finally {
      await hErr.close()
    }
  })

  test('shows sign-in error instead of polling when external browser refuses to open', async () => {
    const h = await openHarness({}, { mountProps: { openExternalUrl: null } })
    try {
      await h.page.evaluate(() => {
        const { mount } = window.__CONNECT_TEST__
        mount({
          authPollMs: 25,
          approvalPollMs: 0,
          connectPollMs: 0,
          openExternalUrl: async () => false,
        })
      })
      await h.page.getByTestId('connect-sign-in').click()
      await h.page.waitForFunction(() => document.body.textContent?.includes('Could not open the sign-in page'))
      const pollCalls = await h.page.evaluate(() => window.__CALLS__.filter((c) => c.pathname === '/api/connect/auth/poll'))
      assert.equal(pollCalls.length, 0)
    } finally {
      await h.close()
    }
  })

  test("bounds the wait for Chat to the credential's expiresAt and refuses an expired credential", async () => {
    const h = await openHarness({}, { runtimeUp: false })
    try {
      const outcome = await h.page.evaluate(async () => {
        const { runtimeHost } = window.__CONNECT_TEST__
        const pair = (environmentId, expiresAt) => runtimeHost.pairConnectDevice({
          proxyOrigin: 'http://127.0.0.1:49601',
          credential: `cred_${environmentId}`,
          label: 'Desk',
          environmentId,
          expiresAt,
        })

        let expiredImmediate = null
        try { await pair('env_exp_now', Math.floor(Date.now() / 1000) - 5) } catch (error) { expiredImmediate = error.message }

        let shortExpired = null
        const t0 = Date.now()
        try { await pair('env_exp_short', Date.now() + 60) } catch (error) { shortExpired = error.message }
        const shortElapsedMs = Date.now() - t0

        // A credential with time left waits for Chat and pairs once it is up
        const waiting = pair('env_waits', Date.now() + 60_000)
        await new Promise((resolve) => setTimeout(resolve, 50))
        window.__RUNTIME__.up = true
        const waited = await waiting

        return {
          expiredImmediate,
          shortExpired,
          shortElapsedMs,
          waitedOk: waited?.ok === true,
          posted: window.__POSTED__.map(({ request }) => request.environmentId),
        }
      })

      assert.equal(outcome.expiredImmediate, 'Device pairing credential has already expired')
      assert.equal(outcome.shortExpired, 'Chat did not load in time for device pairing')
      assert.ok(outcome.shortElapsedMs < 2000, `Expected short expiresAt expiry, got ${outcome.shortElapsedMs}ms`)
      assert.equal(outcome.waitedOk, true)
      assert.deepEqual(outcome.posted, ['env_waits'])
    } finally {
      await h.close()
    }
  })

  test('reopen reuses a pending unexpired URL, and starts a fresh attempt for single-use /v1/auth/go or expired attempts', async () => {
    // 1. Reusable pending URL: reopens the same URL without a second /auth/start
    const hReuse = await openHarness({
      authStarts: [
        { login_id: 'login_reuse_1', authorize_url: 'https://connect.nablanous.com/v1/auth/authorize?login_id=login_reuse_1', expires_in: 300 },
      ],
    }, { mountProps: { authPollMs: 2_000 } })
    try {
      await hReuse.page.getByTestId('connect-sign-in').click()
      const btn = hReuse.page.getByTestId('connect-sign-in-reopen')
      await btn.waitFor()
      assert.equal(await btn.textContent(), 'Open sign-in page')
      await btn.click()
      const opened = await hReuse.page.evaluate(() => window.__OPENED_URLS__)
      const starts = await hReuse.page.evaluate(() => window.__CALLS__.filter((c) => c.pathname === '/api/connect/auth/start').length)
      assert.equal(starts, 1)
      assert.deepEqual(opened, [
        'https://connect.nablanous.com/v1/auth/authorize?login_id=login_reuse_1',
        'https://connect.nablanous.com/v1/auth/authorize?login_id=login_reuse_1',
      ])
    } finally {
      await hReuse.close()
    }

    // 2. Single-use /v1/auth/go URL: already consumed on first open -> starts a fresh attempt
    const hSingle = await openHarness({
      authStarts: [
        { login_id: 'login_go_1', authorize_url: 'https://connect.nablanous.com/v1/auth/go?s=one', expires_in: 300 },
        { login_id: 'login_go_2', authorize_url: 'https://connect.nablanous.com/v1/auth/go?s=two', expires_in: 300 },
      ],
    }, { mountProps: { authPollMs: 2_000 } })
    try {
      await hSingle.page.getByTestId('connect-sign-in').click()
      const btn = hSingle.page.getByTestId('connect-sign-in-reopen')
      await btn.waitFor()
      assert.equal(await btn.textContent(), 'Start new sign-in')
      // 같은 렌더의 연속 클릭도 새 시도는 하나만 만든다.
      await btn.evaluate((el) => { el.click(); el.click() })
      await hSingle.page.waitForFunction(() => window.__OPENED_URLS__.length === 2)
      const opened = await hSingle.page.evaluate(() => window.__OPENED_URLS__)
      const starts = await hSingle.page.evaluate(() => window.__CALLS__.filter((c) => c.pathname === '/api/connect/auth/start').length)
      assert.equal(starts, 2)
      assert.deepEqual(opened, [
        'https://connect.nablanous.com/v1/auth/go?s=one',
        'https://connect.nablanous.com/v1/auth/go?s=two',
      ])
    } finally {
      await hSingle.close()
    }

    // 3. Expired attempt: switches to Start new sign-in and starts a fresh attempt instead of opening expired URL
    const hExpired = await openHarness({
      authStarts: [
        { login_id: 'login_exp_1', authorize_url: 'https://connect.nablanous.com/v1/auth/authorize?login_id=login_exp_1', expires_in: 0.12 },
        { login_id: 'login_exp_2', authorize_url: 'https://connect.nablanous.com/v1/auth/authorize?login_id=login_exp_2', expires_in: 300 },
      ],
    }, { mountProps: { authPollMs: 2_000 } })
    try {
      await hExpired.page.getByTestId('connect-sign-in').click()
      const btn = hExpired.page.getByTestId('connect-sign-in-reopen')
      await btn.waitFor()
      await hExpired.page.waitForFunction(() => document.querySelector('[data-testid="connect-sign-in-reopen"]')?.textContent === 'Start new sign-in')
      await btn.click()
      await hExpired.page.waitForFunction(() => window.__OPENED_URLS__.length === 2)
      const opened = await hExpired.page.evaluate(() => window.__OPENED_URLS__)
      assert.deepEqual(opened, [
        'https://connect.nablanous.com/v1/auth/authorize?login_id=login_exp_1',
        'https://connect.nablanous.com/v1/auth/authorize?login_id=login_exp_2',
      ])
    } finally {
      await hExpired.close()
    }
  })
})

describe('A failure on the page is one short line', () => {
  const { status } = defaultState()
  const device = { name: 'Studio Desktop', platform: 'windows', is_self: false, online: true, engine_environment_id: 'env_studio', direct_endpoints: [], connected: false }
  const paired = { status: 'connected', device_id: 'off', name: 'Studio Desktop', environment_id: 'env_studio', proxy_origin: 'http://127.0.0.1:49410', credential: 'cred', transport: 'relay_e2ee' }
  const signedIn = {
    status: { ...status, signed_in: true, this_device: { ...status.this_device, direct_mode: 'private' } },
    devices: [{ ...device, device_id: 'off' }, { ...device, device_id: 'on', connected: true }],
    approvals: [{ approval_id: 'phone', client_label: 'Phone', verification_code: 'A7K-9QM' }],
    clients: [{ client_jkt: 'laptop', client_label: 'Travel Laptop' }],
  }
  const refused = (path) => ({ fail: { [`/api/connect/${path}`]: SENT } })
  const click = (id) => (page) => page.getByTestId(id).click()
  const fill = (id, text) => (page) => page.getByTestId(id).fill(text)
  const openRelay = click('connect-advanced-toggle')

  for (const [what, line, state, ...steps] of [
    ['the page cannot load', "Couldn't load Nabla Connect", refused('status')],
    ['a sign-in cannot start', "Couldn't sign in", { status, ...refused('auth/start') }, click('connect-sign-in')],
    ['a sign-in is refused', "Couldn't sign in", { status, ...refused('auth/poll') }, click('connect-sign-in')],
    ['a sign-in ends without an account', "Couldn't sign in", { status, authPolls: [{ status: 'failed', error: SENT }] }, click('connect-sign-in')],
    ['a shared secret is refused', "Couldn't sign in", refused('auth/shared-secret'), openRelay, fill('connect-shared-secret', 'wrong'), click('connect-shared-secret-submit')],
    ['a relay URL is refused', "Couldn't save the relay URL", refused('settings'), openRelay, fill('connect-relay-url', 'http://relay.example'), click('connect-save-relay')],
    ['a sign-out fails', "Couldn't sign out", refused('auth/logout'), click('connect-sign-out')],
    ['a switch cannot be saved', "Couldn't save the change", refused('settings'), click('connect-prefer-direct')],
    ['an approval fails', "Couldn't answer the request", refused('approvals/phone/approve'), click('connect-approve-phone')],
    ['a computer cannot be reached', "Couldn't connect", refused('devices/off/connect'), click('connect-device-connect-off')],
    ['Chat does not take a computer', 'Could not pair in Chat', { connectResponses: [paired] }, click('connect-device-connect-off')],
    ['Chat does not let a computer go', 'Could not unpair from Chat', {}, click('connect-device-disconnect-on')],
    ['a computer cannot be disconnected', "Couldn't disconnect", refused('devices/on/disconnect'), click('connect-device-disconnect-on')],
    ['a computer cannot be removed', "Couldn't remove the computer", refused('devices/off'), click('connect-device-remove-off')],
    ['agent delegation cannot change', "Couldn't change agent delegation", refused('peer-links'), click('connect-device-peer-link-on')],
    ['a device cannot be revoked', "Couldn't revoke the device", refused('clients/laptop'), click('connect-client-revoke-laptop')],
    ['a pairing link cannot be made', "Couldn't create a pairing link", refused('pairing-link'), openAdvanced, click('connect-pairing-link-create')],
    ['a Direct code cannot be made', "Couldn't create a pairing code", refused('direct-pairing/create'), openAdvanced, click('connect-direct-create')],
    ['a Direct code is refused', "Couldn't pair", refused('direct-pairing/redeem'), openAdvanced, fill('connect-direct-input', 'nabla-pair://v1/x'), click('connect-direct-redeem')],
  ]) {
    test(`${what}: the text that came with the error is not on the screen`, async () => {
      const h = await openHarness({ ...signedIn, ...state }, { runtimeFail: SENT })
      try {
        await h.page.getByTestId('connect-section').waitFor()
        for (const step of steps) await step(h.page)
        await h.page.getByRole('alert').first().waitFor()
        assert.ok(!(await h.page.locator('body').innerHTML()).includes(SENT))
        await h.page.getByRole('alert').getByText(line, { exact: true }).waitFor()
      } finally {
        await h.close()
      }
    })
  }

  test('Connect tells a remote owner to open Nabla on this computer', async () => {
    const h = await openHarness({ ...signedIn, connectResponses: [{ error: 'this_computer_only', httpStatus: 403 }] })
    try {
      await h.page.getByTestId('connect-device-connect-off').click()
      const failed = h.page.getByTestId('connect-devices-error')
      await failed.waitFor()
      assert.equal(await failed.getByText('Open Nabla on this computer to do this', { exact: true }).isVisible(), true)
      assert.ok(!(await failed.innerHTML()).includes(SENT))
    } finally {
      await h.close()
    }
  })

  test('a known reason is folded under the line', async () => {
    const h = await openHarness({ ...signedIn, fail: { '/api/connect/devices/off/connect': 'host_offline' } })
    try {
      await h.page.getByTestId('connect-device-connect-off').click()
      const failed = h.page.getByTestId('connect-devices-error')
      await failed.getByText("Couldn't connect", { exact: true }).waitFor()
      const reason = failed.getByText('Open Nabla on the other computer, then try again.')
      assert.equal(await reason.isVisible(), false)
      await failed.getByText('Details').click()
      await reason.waitFor()
    } finally {
      await h.close()
    }
  })
})

// 단추의 색은 공용 스타일(.btn-* · 접고 펴는 설정 줄)만 정한다 - 여기서 색을 박으면 공용 색이 바뀔 때 그 단추만 남는다
test('Connect buttons take their color from the shared styles only', async () => {
  for (const file of ['ConnectPairing.jsx', 'ConnectSection.jsx']) {
    const source = await readFile(path.join(SRC_DIR, 'components/settings', file), 'utf8')
    for (const tag of source.split('<button').slice(1)) {
      const classes = tag.match(/className="([^"]*)"/)[1]
      assert.match(classes, /^(btn-(primary|secondary|ghost|danger)|settings-row settings-summary)\b/)
      assert.doesNotMatch(classes, /\b(bg|text|border|ring)-/)
    }
    assert.doesNotMatch(source, /\bstyle=/)
  }
})

describe('One-time pairing codes', () => {
  const ACCOUNT = { user_id: 'usr_1', email: 'owner@example.test', tier: 'free' }
  const STUDIO = `dev_${'s'.repeat(26)}`
  const STUDIO_LINK = `nabla-pair://relay/v1/${STUDIO}/K7M4QP2X`
  const CONNECTED = {
    status: 'connected',
    device_id: STUDIO,
    name: 'Studio Desktop',
    environment_id: 'env_studio',
    proxy_origin: 'http://127.0.0.1:49410',
    credential: 'cred_studio',
    transport: 'relay_e2ee',
  }

  const computer = ({ signedIn = true, hostOn = true } = {}) => {
    const { status } = defaultState()
    return { status: { ...status, signed_in: signedIn, account: signedIn ? ACCOUNT : null, this_device: { ...status.this_device, host_enabled: hostOn } } }
  }
  const calls = (page, method, prefix) => page.evaluate(([m, p]) => (
    window.__CALLS__.filter((c) => c.method === m && c.pathname.startsWith(p)).map((c) => c.pathname)
  ), [method, prefix])
  const laptopPairs = (page) => page.evaluate(() => {
    window.__STATE__.pairingCode = { status: 'paired', reachable: true, device: { client_jkt: 'jkt_laptop', label: 'Travel Laptop' } }
  })
  // 창에 보이는 글은 이 한 줄뿐이다(제목과 단추는 뺀다). 나머지 글은 접힌 Details 에 있다
  const saysOnly = async (page, line, details = '') => {
    await page.getByRole('dialog').getByText(line).waitFor()
    assert.ok(!(await page.locator('body').innerHTML()).includes(SENT))
    assert.deepEqual(await page.evaluate(() => {
      const box = document.querySelector('[aria-modal="true"]').cloneNode(true)
      const folded = box.querySelector('details:not([open])')
      folded?.remove()
      folded?.querySelector('summary').remove()
      box.querySelectorAll('h2, label, button').forEach((el) => el.remove())
      return [box.textContent, folded?.textContent || '']
    }), [line, details])
  }
  const studioPaired = async (page) => {
    await page.getByRole('dialog').waitFor({ state: 'detached' })
    assert.deepEqual(await page.evaluate(() => window.__PAIR_CALLS__.at(-1)), {
      proxyOrigin: 'http://127.0.0.1:49410', credential: 'cred_studio', label: 'Studio Desktop', environmentId: 'env_studio',
    })
    assert.equal(await page.evaluate(() => window.__OPEN_CHAT_CALLS__), 1)
    assert.deepEqual(await page.evaluate(() => window.__OPEN_CHAT_ARGS__), [['env_studio', { label: 'Studio Desktop' }]])
  }

  test('one screen shows the code as a QR, text and link, then the device that used it, which can be revoked', async () => {
    const h = await openHarness(computer())
    try {
      await h.page.evaluate(() => {
        Object.defineProperty(navigator, 'clipboard', { value: { writeText: async (text) => { window.__COPIED__ = text } }, configurable: true })
      })
      await h.page.getByTestId('pairing-add').click()
      assert.equal(await h.page.getByTestId('pairing-code').textContent(), 'K7M4-QP21')
      assert.match(await h.page.getByTestId('pairing-countdown').textContent(), /^Keep this open\.Expires in [45]:\d\d$/)
      await h.page.getByTestId('pairing-copy-link').click()
      await h.page.getByText('Link copied').waitFor()
      const link = 'nabla-pair://relay/v1/dev_local_001/K7M4QP21'
      assert.equal(await h.page.evaluate(() => window.__COPIED__), link)
      assert.equal(await h.page.getByTestId('pairing-qr').getAttribute('data-value'), link)

      await laptopPairs(h.page)
      await h.page.getByTestId('pairing-done').waitFor()
      assert.equal(await h.page.getByTestId('pairing-done').textContent(), 'Travel Laptop can now use this computer.')
      assert.equal(await h.page.getByTestId('pairing-qr').count(), 0)

      await h.page.getByTestId('pairing-revoke').click()
      await h.page.getByTestId('pairing-code').waitFor()
      assert.equal(await h.page.getByTestId('pairing-code').textContent(), 'K7M4-QP22')
      assert.deepEqual(await calls(h.page, 'DELETE', '/api/connect/clients/'), ['/api/connect/clients/jkt_laptop'])
    } finally {
      await h.close()
    }
  })

  test('Revoke shows that it is working and keeps the keyboard focus', async () => {
    const h = await openHarness({ ...computer(), stall: ['/api/connect/clients/jkt_laptop'] })
    try {
      await h.page.getByTestId('pairing-add').click()
      await h.page.getByTestId('pairing-code').waitFor()
      await laptopPairs(h.page)
      const revoke = h.page.getByRole('button', { name: 'Revoke Travel Laptop' })
      assert.equal(await revoke.getAttribute('aria-busy'), null)
      await revoke.press('Enter')
      await h.page.waitForFunction(() => document.activeElement.getAttribute('aria-busy') === 'true')
      await revoke.press('Enter')
      assert.equal((await calls(h.page, 'DELETE', '/api/connect/clients/')).length, 1)
    } finally {
      await h.close()
    }
  })

  test('Allow shows that it is working and keeps the keyboard focus', async () => {
    const h = await openHarness({ ...computer({ hostOn: false }), stall: ['/api/connect/settings'] })
    try {
      await h.page.getByTestId('pairing-add').click()
      const allow = h.page.getByTestId('pairing-allow')
      await allow.press('Enter')
      await h.page.waitForFunction(() => document.activeElement.getAttribute('aria-busy') === 'true', null, { timeout: 2_000 })
      await allow.press('Enter')
      assert.equal((await calls(h.page, 'PUT', '/api/connect/settings')).length, 1)
    } finally {
      await h.close()
    }
  })

  test('a device that Chat has not cut off yet stays on the screen, and a new code follows once it is', async () => {
    const h = await openHarness({ ...computer(), revoking: ['jkt_laptop'] })
    try {
      await h.page.getByTestId('pairing-add').click()
      await h.page.getByTestId('pairing-code').waitFor()
      await laptopPairs(h.page)
      await h.page.getByTestId('pairing-revoke').click()
      await saysOnly(h.page, 'Revoking Travel Laptop…', 'It may keep access until Chat responds.')
      assert.deepEqual(await calls(h.page, 'POST', '/api/connect/pairing-codes'), ['/api/connect/pairing-codes'])

      await h.page.evaluate(() => { window.__STATE__.revoking = [] })
      await h.page.getByTestId('pairing-code').waitFor()
      assert.equal(await h.page.getByTestId('pairing-code').textContent(), 'K7M4-QP22')
      assert.deepEqual(await calls(h.page, 'DELETE', '/api/connect/clients/'), ['/api/connect/clients/jkt_laptop'])
    } finally {
      await h.close()
    }
  })

  test('a device that cannot be revoked is one short line', async () => {
    const h = await openHarness({ ...computer(), fail: { '/api/connect/clients/jkt_laptop': SENT } })
    try {
      await h.page.getByTestId('pairing-add').click()
      await h.page.getByTestId('pairing-code').waitFor()
      await laptopPairs(h.page)
      const revoke = h.page.getByTestId('pairing-revoke')
      await revoke.click()
      await saysOnly(h.page, "Couldn't revoke Travel Laptop")
      await h.page.evaluate(() => { window.__STATE__.fail = {} })
      await revoke.click()
      await h.page.getByTestId('pairing-code').waitFor()
    } finally {
      await h.close()
    }
  })

  test('a link that cannot be copied is an error', async () => {
    const h = await openHarness(computer())
    try {
      await h.page.evaluate(() => {
        Object.defineProperty(navigator, 'clipboard', { value: { writeText: async () => { throw new Error('Denied') } }, configurable: true })
      })
      await h.page.getByTestId('pairing-add').click()
      await h.page.getByTestId('pairing-copy-link').click()
      const failed = h.page.getByRole('dialog').getByRole('alert')
      await failed.waitFor()
      assert.equal(await failed.textContent(), "Couldn't copy the link")
      assert.equal(await failed.getAttribute('data-tone'), 'err')
    } finally {
      await h.close()
    }
  })

  test('once a device is paired the keyboard is on Done, with Revoke after it', async () => {
    const h = await openHarness(computer())
    const focused = () => h.page.evaluate(() => document.activeElement.ariaLabel || document.activeElement.textContent)
    try {
      await h.page.getByTestId('pairing-add').press('Enter')
      await h.page.getByTestId('pairing-copy-link').focus()
      await laptopPairs(h.page)
      await h.page.getByTestId('pairing-done').waitFor()
      assert.equal(await focused(), 'Done')
      await h.page.keyboard.press('Tab')
      assert.equal(await focused(), 'Revoke Travel Laptop')
    } finally {
      await h.close()
    }
  })

  test('the keyboard stays in the window each time its screen changes', async () => {
    const h = await openHarness({ ...computer({ signedIn: false, hostOn: false }), authPolls: [{ status: 'authenticated', account: ACCOUNT }] })
    const press = (id) => h.page.getByTestId(id).press('Enter')
    const shows = async (id) => {
      await h.page.getByTestId(id).waitFor()
      await h.page.waitForFunction(() => document.activeElement.closest('[role="dialog"]'), null, { timeout: 2_000 })
        .catch(() => assert.fail(`the keyboard left the window when ${id} came`))
    }
    try {
      await press('pairing-add')
      await press('pairing-sign-in')
      await shows('pairing-allow')
      await press('pairing-allow')
      await shows('pairing-code')
      await h.page.getByTestId('pairing-copy-link').focus()
      await h.page.evaluate(() => { window.__STATE__.pairingCode = null })
      await shows('pairing-ended')
      await press('pairing-new-code')
      await shows('pairing-code')
      await h.page.getByTestId('pairing-copy-link').focus()
      await laptopPairs(h.page)
      await shows('pairing-done')
      await press('pairing-revoke')
      await shows('pairing-code')
    } finally {
      await h.close()
    }
  })

  test('the window itself draws no focus ring, its buttons do', async () => {
    const h = await openHarness(computer())
    const ring = () => h.page.evaluate(() => [document.activeElement.role, getComputedStyle(document.activeElement).outlineStyle])
    try {
      await h.page.addStyleTag({ content: `:root { --color-blue: blue }\n${await readFile(INDEX_CSS_PATH, 'utf8')}` })
      await h.page.getByTestId('pairing-add').press('Enter')
      await h.page.getByTestId('pairing-code').waitFor()
      assert.deepEqual(await ring(), ['dialog', 'none'])
      await h.page.keyboard.press('Tab')
      assert.deepEqual(await ring(), [null, 'solid'])
    } finally {
      await h.close()
    }
  })

  test('a computer that cannot reach Nabla Connect is Offline on the page once the window is closed, until it can', async () => {
    const h = await openHarness({ ...computer(), reachable: false }, { mountProps: { pairingWaitMs: 300 } })
    const badge = h.page.getByTestId('connect-host-status')
    try {
      await h.page.getByTestId('pairing-add').click()
      await h.page.getByText("Couldn't connect this computer").waitFor()
      await h.page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click()
      await badge.getByText('Offline').waitFor({ timeout: 2_000 })
      await h.page.evaluate(() => {
        window.__STATE__.status.this_device.tunnel_connected = true
        window.__STATE__.status.this_device.relay_online = true
      })
      await badge.getByText('Relay connected').waitFor()
    } finally {
      await h.close()
    }
  })

  test('a computer that cannot reach Nabla Connect says so, and shows its code once it can', async () => {
    const h = await openHarness({ ...computer(), reachable: false }, { mountProps: { pairingWaitMs: 300 } })
    try {
      await h.page.getByTestId('pairing-add').click()
      await h.page.getByText('Connecting this computer…').waitFor()
      const failed = h.page.getByRole('alert').getByText("Couldn't connect this computer")
      await saysOnly(h.page, "Couldn't connect this computer")
      assert.equal(await h.page.getByTestId('pairing-ended').getAttribute('data-tone'), 'err')

      await h.page.getByRole('button', { name: 'Retry' }).click()
      await h.page.getByText('Connecting this computer…').waitFor()
      assert.equal(await h.page.getByTestId('pairing-code').textContent(), 'K7M4-QP22')

      await failed.waitFor()
      await h.page.evaluate(() => { window.__STATE__.pairingCode.reachable = true })
      await h.page.getByText('Keep this open.').waitFor()
      assert.equal(await h.page.getByTestId('pairing-code').textContent(), 'K7M4-QP22')
    } finally {
      await h.close()
    }
  })

  test('a code that cannot be made is an error, with the reason folded', async () => {
    const h = await openHarness({ ...computer(), fail: { '/api/connect/pairing-codes': 'not_signed_in' } })
    try {
      await h.page.getByTestId('pairing-add').click()
      await saysOnly(h.page, "Couldn't create a code", 'Sign in again.')
      assert.equal(await h.page.getByTestId('pairing-ended').getAttribute('data-tone'), 'err')
      await h.page.evaluate(() => { window.__STATE__.fail = {} })
      await h.page.getByRole('button', { name: 'Retry' }).click()
      await h.page.getByTestId('pairing-code').waitFor()
    } finally {
      await h.close()
    }
  })

  for (const [how, leave] of [
    ['closing the screen', (page) => page.getByRole('dialog').getByRole('button', { name: 'Close' }).click()],
    ['leaving the page', (page) => page.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pagehide')))],
  ]) {
    test(`${how} ends its code`, async () => {
      const h = await openHarness(computer())
      try {
        await h.page.getByTestId('pairing-add').click()
        await h.page.getByTestId('pairing-code').waitFor()
        assert.deepEqual(await calls(h.page, 'DELETE', '/api/connect/pairing-codes/'), [])
        await leave(h.page)
        await h.page.waitForFunction(() => window.__CALLS__.some((c) => c.method === 'DELETE' && c.pathname === '/api/connect/pairing-codes/pair_1'))
      } finally {
        await h.close()
      }
    })
  }

  for (const [ended, text] of [['locked', 'Too many wrong codes were entered.'], ['expired', 'This code is no longer active.'], [null, 'This code is no longer active.']]) {
    test(`a code that is ${ended || 'gone'} is taken off the screen, with a new one a click away`, async () => {
      const h = await openHarness(computer())
      try {
        await h.page.getByTestId('pairing-add').click()
        await h.page.getByTestId('pairing-code').waitFor()
        await h.page.evaluate((status) => { window.__STATE__.pairingCode = status && { status, reachable: true, device: null } }, ended)
        await h.page.getByTestId('pairing-ended').waitFor()
        assert.equal(await h.page.getByTestId('pairing-ended').textContent(), text)
        assert.equal(await h.page.getByTestId('pairing-code').count(), 0)
        await h.page.getByTestId('pairing-new-code').click()
        await h.page.getByTestId('pairing-code').waitFor()
        assert.equal(await h.page.getByTestId('pairing-code').textContent(), 'K7M4-QP22')
      } finally {
        await h.close()
      }
    })
  }

  test('a signed-out computer signs in and allows connections before it makes a code', async () => {
    const h = await openHarness({ ...computer({ signedIn: false, hostOn: false }), authPolls: [{ status: 'authenticated', account: ACCOUNT }] })
    try {
      await h.page.getByTestId('pairing-add').click()
      await h.page.getByTestId('pairing-sign-in').click()
      await h.page.getByTestId('pairing-allow').waitFor()
      assert.deepEqual(await calls(h.page, 'POST', '/api/connect/pairing-codes'), [])
      await h.page.getByTestId('pairing-allow').click()
      await h.page.getByTestId('pairing-code').waitFor()
      assert.equal(await h.page.evaluate(() => window.__STATE__.status.this_device.host_enabled), true)
    } finally {
      await h.close()
    }
  })

  test('a sign-in that fails is one short line, with the reason folded', async () => {
    const h = await openHarness({ ...computer({ signedIn: false }), fail: { '/api/connect/auth/start': 'rate_limited' }, authPolls: [{ status: 'authenticated', account: ACCOUNT }] })
    try {
      await h.page.getByTestId('pairing-add').click()
      await h.page.getByTestId('pairing-sign-in').click()
      await saysOnly(h.page, "Couldn't sign in", 'Too many attempts. Wait a minute.')
      await h.page.evaluate(() => { window.__STATE__.fail = {} })
      await h.page.getByTestId('pairing-sign-in').click()
      await h.page.getByTestId('pairing-code').waitFor()
    } finally {
      await h.close()
    }
  })

  test('connections that cannot be allowed are one short line, and an older error does not hide the question', async () => {
    const question = 'Allow your other devices to connect to this computer?'
    const h = await openHarness({ ...computer({ hostOn: false }), fail: { '/api/connect/settings': 'engine_unreachable' } })
    try {
      await h.page.getByTestId('pairing-add').click()
      await saysOnly(h.page, question)
      await h.page.getByTestId('pairing-allow').click()
      await saysOnly(h.page, "Couldn't allow connections", 'Chat is not running on this computer.')
      await h.page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click()
      await h.page.getByTestId('pairing-add').click()
      await saysOnly(h.page, question)
      await h.page.evaluate(() => { window.__STATE__.fail = {} })
      await h.page.getByTestId('pairing-allow').click()
      await h.page.getByTestId('pairing-code').waitFor()
    } finally {
      await h.close()
    }
  })

  test('entering a code connects this device and goes to Chat', async () => {
    const h = await openHarness({ ...computer({ hostOn: false }), redeemResponses: [CONNECTED] })
    try {
      await h.page.getByTestId('pairing-enter').click()
      await h.page.getByTestId('pairing-code-input').fill('k7m4 qp2x')
      await h.page.keyboard.press('Enter')
      await studioPaired(h.page)
    } finally {
      await h.close()
    }
  })

  test('code entry tells a remote owner to open Nabla on this computer', async () => {
    const h = await openHarness({
      ...computer(),
      redeemResponses: [{ error: 'this_computer_only' }],
      directRedeemError: { status: 403, body: { error: { code: 'this_computer_only' }, detail: SENT } },
    })
    try {
      const message = 'Open Nabla on this computer to do this'
      await h.page.getByTestId('pairing-enter').click()
      for (const text of ['K7M4-QP2A', 'nabla-pair://v1/sample-offline-code']) {
        await h.page.getByTestId('pairing-code-input').fill(text)
        await h.page.getByTestId('pairing-connect').click()
        await saysOnly(h.page, message)
      }
      assert.equal(await h.page.evaluate(() => window.__PAIR_CALLS__.length), 0)
    } finally {
      await h.close()
    }
  })

  test('a wrong code says so and stays selected, ready to be typed over', async () => {
    const h = await openHarness({ ...computer(), redeemResponses: [{ error: 'pairing_code_rejected' }, CONNECTED] })
    try {
      await h.page.getByTestId('pairing-enter').click()
      await h.page.getByTestId('pairing-code-input').fill('K7M4-QP2A')
      await h.page.getByTestId('pairing-connect').click()
      await saysOnly(h.page, "This code doesn't work", 'It is wrong, expired or already used. Get a new one on the other computer.')
      assert.equal(await h.page.evaluate(() => window.__PAIR_CALLS__.length), 0)
      await h.page.keyboard.type('K7M4-QP2X')
      assert.equal(await h.page.getByTestId('pairing-code-input').inputValue(), 'K7M4-QP2X')
      await h.page.keyboard.press('Enter')
      await studioPaired(h.page)
    } finally {
      await h.close()
    }
  })

  for (const [kind, entered] of [['code', 'K7M4-QP2A'], ['link', 'nabla-pair://relay/v1/dev_local_001/K7M4QP2A']]) {
    test(`this computer's own ${kind} is for the other device`, async () => {
      const h = await openHarness({ ...computer(), redeemResponses: [{ error: 'cannot_connect_self' }] })
      try {
        await h.page.getByTestId('pairing-enter').click()
        await h.page.getByTestId('pairing-code-input').fill(entered)
        await h.page.getByTestId('pairing-connect').click()
        await saysOnly(h.page, `Use this ${kind} on the other device`)
      } finally {
        await h.close()
      }
    })
  }

  test('when only Chat fails, trying again does not need the used code', async () => {
    const h = await openHarness({ ...computer(), redeemResponses: [CONNECTED], connectResponses: [CONNECTED] }, { runtimeFail: SENT })
    try {
      await h.page.getByTestId('pairing-enter').click()
      await h.page.getByTestId('pairing-code-input').fill('K7M4-QP2X')
      await h.page.getByTestId('pairing-connect').click()
      await saysOnly(h.page, "Couldn't connect")
      await h.page.evaluate(() => { window.__RUNTIME__.answer = (_kind, request) => ({ ok: true, environmentId: request.environmentId }) })
      await h.page.getByTestId('pairing-connect').click()
      await studioPaired(h.page)
      assert.deepEqual(await calls(h.page, 'POST', '/api/connect/pairing-codes'), ['/api/connect/pairing-codes/redeem'])
      assert.deepEqual(await h.page.evaluate(() => window.__CALLS__.find(c => c.pathname.endsWith('/connect')).body),
        { manual_connect: true })
    } finally {
      await h.close()
    }
  })

  test('a signed-out device signs in first and then connects by itself', async () => {
    const h = await openHarness({ ...computer({ signedIn: false }), authPolls: [{ status: 'pending' }, { status: 'authenticated', account: ACCOUNT }], redeemResponses: [CONNECTED] })
    try {
      await h.page.getByTestId('pairing-enter').click()
      await h.page.getByTestId('pairing-code-input').fill('K7M4-QP2X')
      await h.page.getByTestId('pairing-connect').click()
      await studioPaired(h.page)
    } finally {
      await h.close()
    }
  })

  test('the same field takes a Direct code, which needs no account', async () => {
    const h = await openHarness(computer({ signedIn: false }))
    try {
      await h.page.getByTestId('pairing-enter').click()
      await h.page.getByTestId('pairing-code-input').fill('nabla-pair://v1/sample-offline-code')
      await h.page.getByTestId('pairing-connect').click()
      await h.page.getByTestId('pairing-enter-dialog').waitFor({ state: 'detached' })
      assert.equal(await h.page.evaluate(() => window.__PAIR_CALLS__[0].environmentId), 'env_direct_009')
      assert.deepEqual(await h.page.evaluate(() => window.__OPEN_CHAT_ARGS__), [['env_direct_009', { label: 'Studio Linux Box' }]])
      assert.deepEqual(await calls(h.page, 'POST', '/api/connect/auth'), [])
    } finally {
      await h.close()
    }
  })

  test('pasting a QR pairing link into Enter code opens Chat targeting the newly paired computer', async () => {
    const h = await openHarness({ ...computer({ hostOn: false }), redeemResponses: [CONNECTED] })
    try {
      await h.page.getByTestId('pairing-enter').click()
      await h.page.getByTestId('pairing-code-input').fill(STUDIO_LINK)
      await h.page.getByTestId('pairing-connect').click()
      await studioPaired(h.page)
    } finally {
      await h.close()
    }
  })

  test('never opens Chat on this PC or another computer when pairing fails or returns a wrong environment', async () => {
    const h = await openHarness({
      ...computer(),
      redeemResponses: [
        { ...CONNECTED, environment_id: 'env_local_001' },
        { ...CONNECTED, environment_id: '' },
        CONNECTED,
      ],
    }, { runtimePairs: 'env_other_pc' })
    try {
      for (const code of ['K7M4-QP2A', 'K7M4-QP2B', 'K7M4-QP2C']) {
        await h.page.getByTestId('pairing-enter').click().catch(() => {})
        await h.page.getByTestId('pairing-code-input').fill(code)
        await h.page.getByTestId('pairing-connect').click()
        await saysOnly(h.page, "Couldn't connect")
        assert.deepEqual(await h.page.evaluate(() => window.__OPEN_CHAT_ARGS__), [])
      }
    } finally {
      await h.close()
    }
  })

  test('late responses after cancel, logout or disconnect never open a different computer in Chat', async () => {
    const OFFICE = `dev_${'o'.repeat(26)}`
    const OFFICE_CONNECTED = {
      status: 'connected',
      device_id: OFFICE,
      name: 'Office Mac',
      environment_id: 'env_office',
      proxy_origin: 'http://127.0.0.1:49411',
      credential: 'cred_office',
      transport: 'relay_e2ee',
    }
    const studioRow = { device_id: STUDIO, name: 'Studio Desktop', platform: 'windows', is_self: false, online: true, engine_environment_id: 'env_studio', direct_endpoints: [], connected: true, transport: 'relay_e2ee' }

    // 1) Cancel while redeem is in flight, then pair Office Mac -> late Studio redeem response never switches Chat to Studio
    const hCancelRedeem = await openHarness({ ...computer(), redeemResponses: [CONNECTED, OFFICE_CONNECTED] })
    try {
      const heldRedeem = await holdAnswer(hCancelRedeem.page, 'pairingCode')
      await hCancelRedeem.page.getByTestId('pairing-enter').click()
      await hCancelRedeem.page.getByTestId('pairing-code-input').fill('K7M4-QP2X')
      await hCancelRedeem.page.getByTestId('pairing-connect').click()
      await heldRedeem()
      await hCancelRedeem.page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click()
      await hCancelRedeem.page.getByRole('dialog').waitFor({ state: 'detached' })

      await hCancelRedeem.page.getByTestId('pairing-enter').click()
      await hCancelRedeem.page.getByTestId('pairing-code-input').fill('M8N5-RQ3Y')
      await hCancelRedeem.page.getByTestId('pairing-connect').click()
      await hCancelRedeem.page.getByRole('dialog').waitFor({ state: 'detached' })
      assert.deepEqual(await hCancelRedeem.page.evaluate(() => window.__OPEN_CHAT_ARGS__), [['env_office', { label: 'Office Mac' }]])

      await letAnswerThrough(hCancelRedeem.page, 'pairingCode')
      await hCancelRedeem.page.waitForTimeout(50)
      assert.deepEqual(await hCancelRedeem.page.evaluate(() => window.__OPEN_CHAT_ARGS__), [['env_office', { label: 'Office Mac' }]])
      assert.equal(await hCancelRedeem.page.evaluate(() => window.__PAIR_CALLS__.length), 1)
    } finally {
      await hCancelRedeem.close()
    }

    // 2) Cancel while Chat pairing is in flight -> late Chat response does not open Chat
    const hCancelChat = await openHarness({ ...computer(), redeemResponses: [CONNECTED] })
    try {
      const heldChat = await holdPairing(hCancelChat.page, 'env_studio')
      await hCancelChat.page.getByTestId('pairing-enter').click()
      await hCancelChat.page.getByTestId('pairing-code-input').fill('K7M4-QP2X')
      await hCancelChat.page.getByTestId('pairing-connect').click()
      await heldChat()
      await hCancelChat.page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click()
      await hCancelChat.page.getByRole('dialog').waitFor({ state: 'detached' })

      await hCancelChat.page.evaluate(() => window.finish.env_studio())
      await hCancelChat.page.waitForFunction(() => window.__PAIRS_SETTLED__ === 1)
      assert.deepEqual(await hCancelChat.page.evaluate(() => window.__OPEN_CHAT_ARGS__), [])
    } finally {
      await hCancelChat.close()
    }

    // 3) Account logout while Chat pairing from LinkDialog is in flight -> late Chat response never opens Chat
    const hLogout = await openHarness({ ...computer(), devices: [studioRow], redeemResponses: [CONNECTED] }, { mountProps: { pairLink: { text: STUDIO_LINK } } })
    try {
      const heldChat = await holdPairing(hLogout.page, 'env_studio')
      await hLogout.page.getByTestId('pairing-link-name').getByText('Studio Desktop').waitFor()
      await hLogout.page.getByTestId('pairing-connect').click()
      await heldChat()
      await hLogout.page.evaluate(() => window.__CONNECT_TEST__.signOutOfNablaAccount())
      await hLogout.page.evaluate(() => window.finish.env_studio())
      await hLogout.page.waitForFunction(() => window.__PAIRS_SETTLED__ === 1)
      assert.deepEqual(await hLogout.page.evaluate(() => window.__OPEN_CHAT_ARGS__), [])
    } finally {
      await hLogout.close()
    }

    // 4) Disconnect while Chat pairing is in flight -> late Chat response never opens Chat or leaves Open in Chat
    const hDisconnect = await openHarness({ ...computer(), devices: [studioRow], redeemResponses: [CONNECTED] })
    try {
      const heldChat = await holdPairing(hDisconnect.page, 'env_studio')
      await hDisconnect.page.getByTestId('pairing-enter').click()
      await hDisconnect.page.getByTestId('pairing-code-input').fill('K7M4-QP2X')
      await hDisconnect.page.getByTestId('pairing-connect').click()
      await heldChat()
      await hDisconnect.page.getByTestId(`connect-device-disconnect-${STUDIO}`).evaluate((el) => el.click())
      await hDisconnect.page.waitForFunction((id) => window.__CALLS__.some((c) => c.pathname === `/api/connect/devices/${id}/disconnect`), STUDIO)
      await hDisconnect.page.evaluate(() => window.finish.env_studio())
      await hDisconnect.page.waitForFunction(() => window.__PAIRS_SETTLED__ === 1)
      assert.deepEqual(await hDisconnect.page.evaluate(() => window.__OPEN_CHAT_ARGS__), [])
      assert.equal(await hDisconnect.page.getByTestId(`connect-device-open-chat-${STUDIO}`).count(), 0)
    } finally {
      await hDisconnect.close()
    }
  })

  const studio = { device_id: STUDIO, name: 'Studio Desktop', platform: 'windows', is_self: false, online: true, direct_endpoints: [], connected: false }
  const openLink = (overrides) => openHarness({ ...computer(), devices: [studio], redeemResponses: [CONNECTED], ...overrides }, { mountProps: { pairLink: { text: STUDIO_LINK } } })
  const used = (page) => calls(page, 'POST', '/api/connect/pairing-codes/redeem')

  test('an opened link names the computer and connects after a click, never after Enter', async () => {
    const h = await openLink()
    try {
      await h.page.getByRole('dialog', { name: 'Connect to another computer?' }).waitFor()
      await h.page.getByTestId('pairing-link-name').getByText('Studio Desktop').waitFor()
      const connect = h.page.getByTestId('pairing-connect')
      await h.page.keyboard.press('Enter')
      await connect.press('Enter')
      await h.page.waitForTimeout(100)
      assert.deepEqual(await used(h.page), [])
      await connect.press('Space')
      await studioPaired(h.page)
      const sent = await h.page.evaluate(() => window.__CALLS__.find((c) => c.pathname.endsWith('/redeem')).body)
      assert.deepEqual(sent, { code: STUDIO_LINK })
    } finally {
      await h.close()
    }
  })

  test('an opened link cannot be used before the name of the computer is on the screen', async () => {
    const h = await openLink({ stall: ['/api/connect/devices'] })
    try {
      await h.page.getByTestId('pairing-link-name').waitFor()
      assert.equal(await h.page.getByTestId('pairing-connect').isDisabled(), true)
    } finally {
      await h.close()
    }
  })

  test('a link to a computer that is not there yet can be tried again', async () => {
    const h = await openLink({ devices: [] })
    try {
      await saysOnly(h.page, "Couldn't find this computer", 'Check that both computers use the same account.')
      await h.page.evaluate((device) => { window.__STATE__.devices = [device] }, studio)
      await h.page.getByRole('button', { name: 'Try again' }).click()
      await h.page.getByTestId('pairing-link-name').getByText('Studio Desktop').waitFor()
      assert.deepEqual(await used(h.page), [])
      await h.page.getByRole('button', { name: 'Connect', exact: true }).click()
      await studioPaired(h.page)
    } finally {
      await h.close()
    }
  })

  for (const [code, line, reason] of [
    ['host_offline', 'The other computer is offline', 'Open Nabla on the other computer, then try again.'],
    ['pairing_code_rejected', "This link doesn't work", 'It is wrong, expired or already used. Get a new one on the other computer.'],
    ['mint_timeout', "Couldn't connect", 'The other computer did not answer.'],
    [SENT, "Couldn't connect"],
  ]) {
    test(`an opened link refused with ${code} is one short line${reason ? ', with the reason folded' : ''}`, async () => {
      const h = await openLink({ redeemResponses: [{ error: code }, CONNECTED] })
      try {
        await h.page.getByTestId('pairing-connect').click()
        await saysOnly(h.page, line, reason)
        await h.page.getByRole('button', { name: 'Try again' }).click()
        await studioPaired(h.page)
      } finally {
        await h.close()
      }
    })
  }

  test('a signed-out device signs in before an opened link names the computer', async () => {
    const h = await openLink({ ...computer({ signedIn: false }), authPolls: [{ status: 'authenticated', account: ACCOUNT }] })
    try {
      await h.page.getByTestId('pairing-sign-in').press('Enter')
      await h.page.getByTestId('pairing-link-name').getByText('Studio Desktop').waitFor()
      assert.equal(await h.page.evaluate(() => document.activeElement.closest('[role="dialog"]')?.ariaLabel), 'Connect to another computer?')
      assert.deepEqual(await used(h.page), [])
      await h.page.getByTestId('pairing-connect').click()
      await studioPaired(h.page)
    } finally {
      await h.close()
    }
  })

  test("a link this computer made opens nothing here", async () => {
    const own = computer()
    own.status.this_device.device_id = STUDIO
    const h = await openHarness(own, { mountProps: { pairLink: { text: STUDIO_LINK } } })
    try {
      await h.page.getByTestId('connect-pairing').waitFor()
      await h.page.waitForTimeout(100)
      assert.equal(await h.page.getByRole('dialog').count(), 0)
    } finally {
      await h.close()
    }
  })

  test('remote Chat error text never appears on screen or inside Details for pairing or unpairing', async () => {
    const MARKER = 'Remote host diagnostic 847291'
    const remoteDev = {
      device_id: 'dev_desk_002',
      name: 'Home Desktop',
      platform: 'linux',
      is_self: false,
      online: true,
      last_seen_at: Math.floor(Date.now() / 1000),
      engine_environment_id: 'env_desk_002',
      direct_endpoints: [],
      connected: false,
      transport: null,
      local_proxy_origin: null,
      peer_linked: false,
    }
    const connectedDev = (port) => ({
      status: 'connected',
      device_id: 'dev_desk_002',
      name: 'Home Desktop',
      environment_id: 'env_desk_002',
      proxy_origin: `http://127.0.0.1:${port}`,
      credential: 'cred_desk',
      transport: 'relay_e2ee',
    })
    const h = await openHarness({
      ...computer(),
      devices: [remoteDev],
      connectResponses: [connectedDev(49200), connectedDev(49201)],
    })
    try {
      await h.page.evaluate((marker) => {
        const answer = window.__RUNTIME__.answer
        window.__RUNTIME__.failNextPair = true
        window.__RUNTIME__.answer = (kind, request) => {
          if (kind === 'pair' && window.__RUNTIME__.failNextPair) {
            window.__RUNTIME__.failNextPair = false
            return { ok: false, error: marker }
          }
          if (kind === 'unpair') {
            return { ok: false, error: marker }
          }
          return answer(kind, request)
        }
      }, MARKER)

      // 1) Pairing failure on device row + out-of-band card error
      await h.page.getByTestId('connect-device-connect-dev_desk_002').click()
      const pairFeedback = h.page.getByTestId('connect-device-feedback-dev_desk_002')
      await pairFeedback.getByText('Could not pair in Chat').waitFor()
      assert.equal(await pairFeedback.locator('details.notice-detail').count(), 0)
      assert.ok(!(await h.page.locator('body').innerHTML()).includes('847291'))

      // Out-of-band pair failure reported to onConnectResult also never renders remote text
      await h.page.evaluate((marker) => {
        window.__RUNTIME__.failNextPair = true
        return window.__CONNECT_TEST__.runtimeHost.pairConnectDevice({
          proxyOrigin: 'http://127.0.0.1:49355',
          credential: 'cred_oob',
          environmentId: 'env_oob_009',
        }).catch(() => marker)
      }, MARKER)
      const cardErr = h.page.getByTestId('connect-devices-error')
      await cardErr.waitFor()
      assert.equal(await cardErr.textContent(), 'Chat reported a pairing error')
      assert.ok(!(await h.page.locator('body').innerHTML()).includes('847291'))

      // 2) Retry pairing succeeds, then Disconnect triggers unpair failure with the same plain marker
      await h.page.getByTestId('connect-device-pair-retry-dev_desk_002').click()
      await h.page.getByTestId('connect-device-feedback-dev_desk_002').getByText('Paired in Chat').waitFor()
      await h.page.getByTestId('connect-device-disconnect-dev_desk_002').click()
      await h.page.getByTestId('connect-device-connect-dev_desk_002').waitFor()
      await pairFeedback.getByText('Could not unpair from Chat').waitFor()
      assert.equal(await pairFeedback.locator('details.notice-detail').count(), 0)
      assert.ok(!(await h.page.locator('body').innerHTML()).includes('847291'))
    } finally {
      await h.close()
    }
  })

  test('pairing by short code or link drives requestOpenEnvironment through openEnvironment logic so the first Chat composer draft targets the paired computer', async () => {
    const h = await openHarness({
      ...computer(),
      redeemResponses: [CONNECTED, { ...CONNECTED, device_id: 'dev_render_004', name: 'Render Box', environment_id: 'env_render_004', proxy_origin: 'http://127.0.0.1:49411', credential: 'cred_render' }],
    })
    try {
      // Wire ConnectSection's onOpenChat to App.jsx's exact requestOpenEnvironment -> RuntimeChat -> openEnvironment.logic pipeline
      await h.page.evaluate(() => {
        const { openRequest, engineChat, openEnvironmentLogic, ConnectSection } = window.__CONNECT_TEST__
        const PRIMARY = 'env_local_001'
        const chatState = {
          matches: [{ routeId: '/_chat', params: {} }],
          selected: null,
          shown: PRIMARY,
          drafts: [],
          projects: [
            { environmentId: PRIMARY, id: 'proj_local_scratch', isScratch: true, workspaceRoot: '/local/scratch', title: 'Local scratch' },
            { environmentId: PRIMARY, id: 'proj_local_repo', workspaceRoot: '/work/nabla', title: 'nabla' },
            { environmentId: 'env_studio', id: 'proj_studio_scratch', isScratch: true, workspaceRoot: '/studio/scratch', title: 'Studio scratch' },
            { environmentId: 'env_studio', id: 'proj_studio_repo', workspaceRoot: '/work/nabla', title: 'nabla' },
            { environmentId: 'env_render_004', id: 'proj_render_scratch', isScratch: true, workspaceRoot: '/render/scratch', title: 'Render scratch' },
          ],
          threads: [
            { environmentId: PRIMARY, id: 'thr_local_1', updatedAt: '2026-12-14T10:00:00Z', archivedAt: null, lineage: { relationshipToParent: null } },
          ],
        }
        let latestToken = 0
        const opener = openEnvironmentLogic.makeNablaEnvironmentOpener({
          ready: () => openEnvironmentLogic.chatCanShowPages({ matches: chatState.matches, primary: PRIMARY }),
          watch: () => () => {},
          takeRequest: () => {
            const token = ++latestToken
            return () => latestToken === token
          },
          navigate: ({ environmentId }) => {
            chatState.selected = environmentId
            chatState.matches = [
              { routeId: '/_chat', params: {} },
              {
                routeId: openEnvironmentLogic.NABLA_ENVIRONMENT_ROUTE_ID,
                params: { environmentId: environmentId ?? 'invalid' },
                search: environmentId === null ? { invalid: true } : {},
              },
            ]
          },
        })

        const dispatchPendingOpenRequest = async () => {
          const pending = openRequest.currentOpenRequest()
          if (!pending) return
          const action = engineChat.openRequestAction(pending)
          openRequest.takeOpenRequest(pending)
          if (action?.kind === 'environment') {
            const id = openEnvironmentLogic.readEnvironmentRequestId(action.environmentId)
            await opener({ environmentId: id, label: action.label ?? null })
          }
        }

        // Exact App.jsx openChat(environmentId, options) contract
        const appOpenChat = async (environmentId, options) => {
          if (typeof environmentId === 'string' && environmentId) {
            openRequest.requestOpenEnvironment(environmentId, { label: options?.label })
          }
          await dispatchPendingOpenRequest()
        }

        const currentComposerTarget = async (mode) => {
          const page = openEnvironmentLogic.nablaEnvironmentPage(chatState.matches)
          const scope = openEnvironmentLogic.nablaChatScope({
            page,
            selected: chatState.selected,
            shown: chatState.shown,
            primary: PRIMARY,
          })
          const targetEnv = page?.environmentId ?? null
          const decision = targetEnv
            ? openEnvironmentLogic.decideEnvironmentOpen(
                targetEnv,
                {
                  primaryKnown: true,
                  thisComputer: targetEnv === PRIMARY,
                  catalogReady: true,
                  listed: true,
                  enabled: true,
                  phase: 'connected',
                  error: null,
                  live: true,
                  threads: chatState.threads,
                  projects: chatState.projects,
                },
                false,
              )
            : null

          let lastDraft = null
          const handleNewThread = async (requestedRef, opts = {}) => {
            const resolved = openEnvironmentLogic.scopedNewThreadTarget({
              requested: requestedRef,
              scope,
              projects: chatState.projects,
              logicalKey: (p) => p.workspaceRoot,
              keepEnvironment: opts.pinEnvironment === true,
            })
            lastDraft = { requestedRef, resolved, pinEnvironment: opts.pinEnvironment === true }
            chatState.drafts.push(lastDraft)
            return lastDraft
          }

          if (targetEnv && mode === 'starter-project' && decision?.kind === 'projects') {
            const starter = openEnvironmentLogic.makeEnvironmentThreadStarter({
              environmentId: targetEnv,
              openScratchProject: async (envId) => chatState.projects.find((p) => p.environmentId === envId && p.isScratch) ?? null,
              isStillHere: () => openEnvironmentLogic.nablaEnvironmentPage(chatState.matches)?.environmentId === targetEnv,
              handleNewThread,
              setStarting: () => {},
            })
            await starter.startIn(decision.projects[0])
          } else if (targetEnv && mode === 'starter-scratch' && decision?.kind === 'empty') {
            const starter = openEnvironmentLogic.makeEnvironmentThreadStarter({
              environmentId: targetEnv,
              openScratchProject: async (envId) => chatState.projects.find((p) => p.environmentId === envId && p.isScratch) ?? null,
              isStillHere: () => openEnvironmentLogic.nablaEnvironmentPage(chatState.matches)?.environmentId === targetEnv,
              handleNewThread,
              setStarting: () => {},
            })
            await starter.startWithoutProject()
          } else if (mode === 'sidebar-new-thread-from-local-default') {
            // Even if the sidebar's last-used project was on this PC (env_local_001), scopedNewThreadTarget redirects to the paired computer
            await handleNewThread({ environmentId: PRIMARY, projectId: 'proj_local_repo' })
          }

          return { page, scope, decisionKind: decision?.kind ?? null, lastDraft }
        }

        window.__CHAT_E2E__ = { appOpenChat, currentComposerTarget, chatState }
        window.__CONNECT_TEST__.mount({
          onOpenChat: (environmentId, options) => {
            window.__OPEN_CHAT_CALLS__ += 1
            window.__OPEN_CHAT_ARGS__.push([environmentId, options])
            void appOpenChat(environmentId, options)
          },
        })
      })

      await h.page.getByTestId('pairing-enter').waitFor()

      // Negative control: calling App's openChat() with NO environmentId (the pre-fix bug) leaves scope null and targets this PC (env_local_001)
      const unpinnnedBefore = await h.page.evaluate(async () => {
        await window.__CHAT_E2E__.appOpenChat()
        return window.__CHAT_E2E__.currentComposerTarget('sidebar-new-thread-from-local-default')
      })
      assert.equal(unpinnnedBefore.scope, null)
      assert.equal(unpinnnedBefore.lastDraft.resolved.projectRef.environmentId, 'env_local_001')

      // 1) Short-code pairing -> openEnvironment -> projects on Studio Desktop -> first message draft targets env_studio (pinned), never env_local_001
      await h.page.getByTestId('pairing-enter').click()
      await h.page.getByTestId('pairing-code-input').fill('K7M4-QP21')
      await h.page.getByTestId('pairing-connect').click()
      await h.page.getByRole('dialog').waitFor({ state: 'detached' })

      const studioProjectDraft = await h.page.evaluate(() => window.__CHAT_E2E__.currentComposerTarget('starter-project'))
      assert.deepEqual(studioProjectDraft.page, { environmentId: 'env_studio' })
      assert.deepEqual(studioProjectDraft.scope, { environmentId: 'env_studio' })
      assert.equal(studioProjectDraft.decisionKind, 'projects')
      assert.deepEqual(studioProjectDraft.lastDraft.resolved, {
        projectRef: { environmentId: 'env_studio', projectId: 'proj_studio_repo' },
        pinned: true,
      })

      // Even a generic "New thread" that passed this PC's repo copy is scoped & pinned to env_studio
      const studioSidebarDraft = await h.page.evaluate(() => window.__CHAT_E2E__.currentComposerTarget('sidebar-new-thread-from-local-default'))
      assert.deepEqual(studioSidebarDraft.lastDraft.resolved, {
        projectRef: { environmentId: 'env_studio', projectId: 'proj_studio_repo' },
        pinned: true,
      })

      // 2) Link pairing to a computer with no projects yet -> empty page -> Start without a project pins scratch draft to env_render_004
      await h.page.getByTestId('pairing-enter').click()
      await h.page.getByTestId('pairing-code-input').fill(`nabla-pair://relay/v1/dev_${'r'.repeat(26)}/K7M4QP22`)
      await h.page.getByTestId('pairing-connect').click()
      await h.page.getByRole('dialog').waitFor({ state: 'detached' })

      const renderScratchDraft = await h.page.evaluate(() => window.__CHAT_E2E__.currentComposerTarget('starter-scratch'))
      assert.deepEqual(renderScratchDraft.page, { environmentId: 'env_render_004' })
      assert.deepEqual(renderScratchDraft.scope, { environmentId: 'env_render_004' })
      assert.equal(renderScratchDraft.decisionKind, 'empty')
      assert.deepEqual(renderScratchDraft.lastDraft.resolved, {
        projectRef: { environmentId: 'env_render_004', projectId: 'proj_render_scratch' },
        pinned: true,
      })
    } finally {
      await h.close()
    }
  })

  test('closing Enter code or Link dialog aborts the in-flight redeem HTTP request', async () => {
    const h = await openHarness({
      ...computer(),
      devices: [{
        device_id: STUDIO,
        name: 'Studio Desktop',
        platform: 'linux',
        is_self: false,
        online: true,
        last_seen_at: Math.floor(Date.now() / 1000),
        engine_environment_id: 'env_studio',
        direct_endpoints: [],
        connected: false,
        transport: null,
        local_proxy_origin: null,
        peer_linked: false,
      }],
      stall: ['/api/connect/pairing-codes/redeem'],
    })
    try {
      await h.page.getByTestId('pairing-enter').click()
      await h.page.getByTestId('pairing-code-input').fill('K7M4-QP21')
      await h.page.getByTestId('pairing-connect').click()
      await h.page.waitForFunction(() => window.__CALLS__.some((c) => c.pathname === '/api/connect/pairing-codes/redeem'))
      await h.page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click()
      await h.page.getByRole('dialog').waitFor({ state: 'detached' })
      assert.deepEqual(await h.page.evaluate(() => window.__ABORTED__ || []), ['/api/connect/pairing-codes/redeem'])
    } finally {
      await h.close()
    }

    const hLink = await openLink({ stall: ['/api/connect/pairing-codes/redeem'] })
    try {
      await hLink.page.getByRole('dialog', { name: 'Connect to another computer?' }).waitFor()
      await hLink.page.getByTestId('pairing-link-name').getByText('Studio Desktop').waitFor()
      await hLink.page.getByTestId('pairing-connect').click()
      await hLink.page.waitForFunction(() => window.__CALLS__.some((c) => c.pathname === '/api/connect/pairing-codes/redeem'))
      await hLink.page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click()
      await hLink.page.getByRole('dialog').waitFor({ state: 'detached' })
      assert.deepEqual(await hLink.page.evaluate(() => window.__ABORTED__ || []), ['/api/connect/pairing-codes/redeem'])
    } finally {
      await hLink.close()
    }
  })

  test('closing Add a device aborts an in-flight createPairingCode call and Done keeps Revoking visible in Authorized remote devices', async () => {
    const h = await openHarness({ ...computer(), stall: ['/api/connect/pairing-codes'] })
    try {
      await h.page.getByTestId('pairing-add').click()
      await h.page.waitForFunction(() => window.__CALLS__.some((c) => c.pathname === '/api/connect/pairing-codes' && c.method === 'POST'))
      await h.page.getByRole('dialog').getByRole('button', { name: 'Close' }).click()
      await h.page.getByRole('dialog').waitFor({ state: 'detached' })
      assert.deepEqual(await h.page.evaluate(() => window.__ABORTED__ || []), ['/api/connect/pairing-codes'])
      await h.page.evaluate(() => { window.__STATE__.stall = [] })
      await h.page.getByTestId('pairing-add').click()
      await h.page.getByTestId('pairing-code').waitFor()
    } finally {
      await h.close()
    }

    const hRev = await openHarness({ ...computer(), revoking: ['jkt_laptop'] })
    try {
      await hRev.page.getByTestId('pairing-add').click()
      await hRev.page.getByTestId('pairing-code').waitFor()
      await laptopPairs(hRev.page)
      await hRev.page.getByTestId('pairing-revoke').click()
      await hRev.page.getByRole('dialog').getByRole('button', { name: 'Done' }).click()
      await hRev.page.getByRole('dialog').waitFor({ state: 'detached' })
      await hRev.page.getByTestId('connect-client-revoking-jkt_laptop').waitFor()
      assert.match(await hRev.page.getByTestId('connect-client-revoking-jkt_laptop').textContent(), /Revoking Travel Laptop…/)
      assert.equal(await hRev.page.getByTestId('connect-clients-list').textContent().then((t) => t.includes('No remote devices have been approved yet.')), false)
      await hRev.page.evaluate(() => { window.__STATE__.revoking = [] })
      await hRev.page.waitForFunction(() => !document.querySelector('[data-testid="connect-client-revoking-jkt_laptop"]'))
      assert.equal(await hRev.page.getByTestId('connect-clients-list').textContent().then((t) => t.includes('No remote devices have been approved yet.')), true)
    } finally {
      await hRev.close()
    }
  })

  test('Enter code input accepts Direct pairing codes over 4096 characters up to 8192', async () => {
    const h = await openHarness(computer())
    try {
      await h.page.getByTestId('pairing-enter').click()
      const longDirect = 'nabla-pair://v1/' + 'A'.repeat(4300)
      await h.page.getByTestId('pairing-code-input').fill(longDirect)
      assert.equal(await h.page.getByTestId('pairing-code-input').inputValue(), longDirect)
    } finally {
      await h.close()
    }
  })

  test('cancelling dialog sign-in or unmounting aborts auth polling and immediate revoke refreshes authorized devices after Done', async () => {
    const hAuth = await openHarness(
      { ...computer({ signedIn: false }), stall: ['/api/connect/auth/poll'] },
      { mountProps: { authPollMs: 10 } },
    )
    try {
      await hAuth.page.getByTestId('pairing-add').click()
      await hAuth.page.getByTestId('pairing-sign-in').click()
      await hAuth.page.waitForFunction(() => window.__CALLS__.some((c) => c.pathname === '/api/connect/auth/poll'))
      await hAuth.page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click()
      await hAuth.page.getByRole('dialog').waitFor({ state: 'detached' })
      assert.deepEqual(await hAuth.page.evaluate(() => window.__ABORTED__ || []), ['/api/connect/auth/poll'])

      await hAuth.page.getByTestId('connect-sign-in').click()
      await hAuth.page.waitForFunction(() => window.__CALLS__.filter((c) => c.pathname === '/api/connect/auth/poll').length === 2)
      assert.equal(await hAuth.page.evaluate(() => window.__STATE__.authStartCount), 2)

      // Opening Enter code while sign-in is already waiting reuses that sign-in instead of starting a 3rd auth flow,
      // and cancelling Enter code leaves the page's in-flight sign-in polling untouched until unmount.
      await hAuth.page.getByTestId('pairing-enter').click()
      await hAuth.page.getByTestId('pairing-code-input').fill('K7M4-QP21')
      await hAuth.page.getByTestId('pairing-connect').click()
      await hAuth.page.waitForTimeout(40)
      assert.equal(await hAuth.page.evaluate(() => window.__STATE__.authStartCount), 2)
      await hAuth.page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click()
      await hAuth.page.getByRole('dialog').waitFor({ state: 'detached' })
      assert.deepEqual(await hAuth.page.evaluate(() => window.__ABORTED__ || []), ['/api/connect/auth/poll'])

      await hAuth.page.evaluate(() => window.__CONNECT_TEST__.unmount())
      assert.deepEqual(
        await hAuth.page.evaluate(() => window.__ABORTED__ || []),
        ['/api/connect/auth/poll', '/api/connect/auth/poll'],
      )
    } finally {
      await hAuth.close()
    }

    // Even when the page's /api/connect/auth/start has not resolved yet (account.waiting still false),
    // Enter code joins that in-flight sign-in and cancelling Enter code does not cancel the page's sign-in.
    const hStartRace = await openHarness(
      { ...computer({ signedIn: false }), stall: ['/api/connect/auth/poll'] },
      { mountProps: { authPollMs: 10 } },
    )
    try {
      await hStartRace.page.evaluate(() => {
        const realFetch = window.fetch
        window.__HOLD_START__ = new Promise((resolve) => { window.__RELEASE_START__ = resolve })
        window.fetch = async (url, options = {}) => {
          const pathname = new URL(String(url), 'http://127.0.0.1:5173').pathname
          if (pathname === '/api/connect/auth/start') {
            window.__START_HELD__ = true
            await window.__HOLD_START__
          }
          return realFetch(url, options)
        }
      })

      await hStartRace.page.getByTestId('connect-sign-in').click()
      await hStartRace.page.waitForFunction(() => window.__START_HELD__ === true)

      await hStartRace.page.getByTestId('pairing-enter').click()
      await hStartRace.page.getByTestId('pairing-code-input').fill('K7M4-QP21')
      await hStartRace.page.getByTestId('pairing-connect').click()
      await hStartRace.page.waitForTimeout(30)
      await hStartRace.page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click()
      await hStartRace.page.getByRole('dialog').waitFor({ state: 'detached' })

      await hStartRace.page.evaluate(() => window.__RELEASE_START__())
      await hStartRace.page.waitForFunction(() => window.__CALLS__.some((c) => c.pathname === '/api/connect/auth/poll'))
      assert.equal(await hStartRace.page.evaluate(() => window.__STATE__.authStartCount), 1)
      assert.deepEqual(await hStartRace.page.evaluate(() => window.__ABORTED__ || []), [])

      await hStartRace.page.evaluate(() => window.__CONNECT_TEST__.unmount())
      assert.deepEqual(await hStartRace.page.evaluate(() => window.__ABORTED__ || []), ['/api/connect/auth/poll'])
    } finally {
      await hStartRace.close()
    }

    // Cancelling a dialog-started sign-in while /api/connect/auth/start itself is still in flight aborts /api/connect/auth/start.
    const hDialogStartAbort = await openHarness({ ...computer({ signedIn: false }), stall: ['/api/connect/auth/start'] })
    try {
      await hDialogStartAbort.page.getByTestId('pairing-add').click()
      await hDialogStartAbort.page.getByTestId('pairing-sign-in').click()
      await hDialogStartAbort.page.waitForFunction(() => window.__CALLS__.some((c) => c.pathname === '/api/connect/auth/start'))
      await hDialogStartAbort.page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click()
      await hDialogStartAbort.page.getByRole('dialog').waitFor({ state: 'detached' })
      assert.deepEqual(await hDialogStartAbort.page.evaluate(() => window.__ABORTED__ || []), ['/api/connect/auth/start'])
    } finally {
      await hDialogStartAbort.close()
    }

    const hFastRevoke = await openHarness({
      ...computer(),
      clients: [{
        client_jkt: 'jkt_laptop',
        client_device_id: 'dev_laptop',
        client_label: 'Travel Laptop',
        approved_at: 1_700_000_000,
        last_used_at: 1_700_000_000,
      }],
    })
    try {
      await hFastRevoke.page.getByTestId('connect-clients-list').waitFor()
      await hFastRevoke.page.getByTestId('pairing-add').click()
      await hFastRevoke.page.getByTestId('pairing-code').waitFor()
      await laptopPairs(hFastRevoke.page)
      await hFastRevoke.page.getByTestId('pairing-done').waitFor()

      await hFastRevoke.page.evaluate(() => {
        const realFetch = window.fetch
        window.__HOLD_DELETE__ = new Promise((resolve) => { window.__RELEASE_DELETE__ = resolve })
        window.fetch = async (url, options = {}) => {
          const method = (options.method || 'GET').toUpperCase()
          const pathname = new URL(String(url), 'http://127.0.0.1:5173').pathname
          if (method === 'DELETE' && pathname === '/api/connect/clients/jkt_laptop') {
            window.__DELETE_STARTED__ = true
            await window.__HOLD_DELETE__
          }
          return realFetch(url, options)
        }
      })

      await hFastRevoke.page.getByTestId('pairing-revoke').click()
      await hFastRevoke.page.waitForFunction(() => window.__DELETE_STARTED__ === true)
      await hFastRevoke.page.getByRole('dialog').getByRole('button', { name: 'Done' }).click()
      await hFastRevoke.page.getByRole('dialog').waitFor({ state: 'detached' })
      assert.match(await hFastRevoke.page.getByTestId('connect-clients-list').textContent(), /Travel Laptop/)

      await hFastRevoke.page.evaluate(() => window.__RELEASE_DELETE__())
      await hFastRevoke.page.waitForFunction(() => document.querySelector('[data-testid="connect-clients-list"]')?.textContent?.includes('No remote devices have been approved yet.'))
    } finally {
      await hFastRevoke.close()
    }
  })

  test('Remote MCP PC Home toggle, ready hint, connected status, and Disconnect', async () => {
    const hReady = await openHarness({
      status: {
        ...defaultState().status,
        signed_in: true,
        account: { user_id: 'u_remote', email: 'owner@example.com' },
        this_device: {
          ...defaultState().status.this_device,
          host_enabled: true,
          tunnel_connected: true,
          relay_online: true,
          reason_code: null,
          allow_remote_mcp: true,
        },
      },
    })
    try {
      await hReady.page.getByTestId('connect-allow-remote-mcp').waitFor()
      await hReady.page.getByTestId('connect-pc-home-ready').waitFor()
      assert.match(await hReady.page.getByTestId('connect-pc-home-ready').textContent(), /only an invited Google account can sign in here/)
      assert.equal(await hReady.page.getByTestId('connect-allow-remote-mcp').getAttribute('aria-checked'), 'true')
      await hReady.page.getByTestId('connect-allow-remote-mcp').click()
      await hReady.page.waitForFunction(() => document.querySelector('[data-testid="connect-allow-remote-mcp"]')?.getAttribute('aria-checked') === 'false')
      const calls = await hReady.page.evaluate(() => window.__CALLS__)
      assert.ok(calls.some((c) => c.method === 'PUT' && c.pathname === '/api/connect/settings' && c.body?.allow_remote_mcp === false))
    } finally {
      await hReady.close()
    }

    const hConnected = await openHarness({
      status: {
        ...defaultState().status,
        signed_in: true,
        account: { user_id: 'u_remote', email: 'owner@example.com' },
        this_device: {
          ...defaultState().status.this_device,
          host_enabled: true,
          tunnel_connected: true,
          relay_online: true,
          reason_code: null,
          allow_remote_mcp: true,
          pc_home: {
            paired: true,
            issuer: 'https://mcp.nablanous.com',
            connection: 'pc-home',
          },
        },
      },
    })
    try {
      await hConnected.page.getByTestId('connect-pc-home-status').waitFor()
      assert.match(await hConnected.page.getByTestId('connect-pc-home-status').textContent(), /Remote MCP connected/)
      // Hold an in-flight /api/connect/status read before clicking Disconnect to prove stale reads cannot resurrect paired UI
      await hConnected.page.evaluate(() => {
        const realFetch = window.fetch
        let held = false
        window.fetch = async (url, options) => {
          const answer = await realFetch(url, options)
          if (!held && (!options?.method || options.method === 'GET') && String(url).includes('/api/connect/status')) {
            held = true
            await new Promise((resolve) => { window.__RELEASE_STALE_STATUS__ = resolve })
          }
          return answer
        }
      })
      await hConnected.page.getByTestId('connect-devices-refresh').click()
      await hConnected.page.waitForFunction(() => typeof window.__RELEASE_STALE_STATUS__ === 'function')
      await hConnected.page.getByTestId('connect-pc-home-disconnect').click()
      await hConnected.page.getByTestId('connect-pc-home-ready').waitFor()
      await hConnected.page.evaluate(() => window.__RELEASE_STALE_STATUS__())
      await hConnected.page.waitForTimeout(100)
      assert.equal(await hConnected.page.getByTestId('connect-pc-home-status').count(), 0)
      await hConnected.page.getByTestId('connect-pc-home-ready').waitFor()
      const calls = await hConnected.page.evaluate(() => window.__CALLS__)
      assert.ok(calls.some((c) => c.method === 'DELETE' && c.pathname === '/api/connect/pc-home'))
    } finally {
      await hConnected.close()
    }
  })
})
