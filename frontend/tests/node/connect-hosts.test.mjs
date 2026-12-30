import assert from 'node:assert/strict'
import test from 'node:test'
import { build } from 'esbuild'
import { connectPairing } from '../../src/features/chat/runtimePairing.js'

// 실제 목록 갱신과 Chat 동기화 사이에서 프록시와 런타임만 대신한다.
const { outputFiles: [bundle] } = await build({
  entryPoints: ['../../src/lib/connectHosts.js'], absWorkingDir: import.meta.dirname,
  bundle: true, format: 'esm', platform: 'node', write: false,
  plugins: [{
    name: 'hosts',
    setup(b) {
      b.onResolve({ filter: /\/(api|runtimeHost|placeOpener|connectAccount)\.js$/ }, () => ({ path: 'hosts', namespace: 'stub' }))
      b.onLoad({ filter: /.*/, namespace: 'stub' }, () => ({ contents: `
        export const connectApi = globalThis.hosts
        export const runtimeHandleNow = () => connectApi
        export const pairConnectDevice = (options) => connectApi.pair(options)
        export const CONNECT_AUTH_CHANGED = 'changed', openPlace = () => {}
      ` }))
    },
  }],
})

async function setup(t) {
  t.mock.timers.enable({ apis: ['Date'], now: 1000 })
  const requests = []
  const pairs = []
  const needs = new Map()                      // Chat 이 저장한 서버 - 없으면 처음 보는 서버다
  const device = { device_id: 'other', environment_id: 'remote', online: true, connected: true, auto_connect: true, local_proxy_origin: 'http://127.0.0.1:45001' }
  const connect = async (role) => {
    requests.push(role)
    return { status: 'connected', environment_id: device.environment_id, proxy_origin: device.local_proxy_origin, credential: 'fixture' }
  }
  globalThis.document = { hidden: false }
  globalThis.hosts = {
    getStatus: async () => ({ signed_in: true, account: { user_id: 'account' } }),
    listDevices: async () => ({ devices: [device] }),
    connectDevice: (_, options) => connect(options?.manual ? 'client' : 'unmarked'), resumeDevice: () => connect('resume'), pairDevice: () => connect('pair'),
    pairingNeed: async (id) => needs.get(id) || 'add',
    pair: async ({ environmentId }) => { pairs.push(environmentId); return { ok: true } },
  }
  t.after(() => { delete globalThis.hosts; delete globalThis.document })
  const m = await import(`data:text/javascript;base64,${Buffer.from(bundle.text).toString('base64')}#${encodeURIComponent(t.name)}`)
  const sync = async () => {
    t.mock.timers.tick(30_000)
    const { hosts } = await m.refreshConnectHosts()
    await m.syncConnectedHostsToRuntime(hosts)
  }
  return { device, needs, requests, pairs, sync, ...m }
}

test('a slow or disconnected Chat server stays paired just once per proxy', async (t) => {
  const { sync, needs, pairs, device } = await setup(t)
  await sync()
  await sync()
  needs.set('remote', 'none')
  await sync()
  needs.clear()
  await sync()
  assert.deepEqual(pairs, ['remote'])
  device.local_proxy_origin = 'http://127.0.0.1:45002'
  await sync()
  assert.deepEqual(pairs, ['remote', 'remote'])
})

test('a registered server is left alone even on the first read', async (t) => {
  const { sync, needs, requests } = await setup(t)
  needs.set('remote', 'none')
  await sync()
  assert.deepEqual(requests, [])
})

test('a saved server that moved or refused its sign-in is paired again once, with the approval it has', async (t) => {
  const { sync, needs, requests, pairs } = await setup(t)
  needs.set('remote', 'none')
  await sync()
  needs.set('remote', 'renew')
  await sync()
  await sync()
  assert.deepEqual(requests, ['resume'])
  assert.deepEqual(pairs, ['remote'])
})

test('pairing waits for Chat, and another failure is tried again after five minutes', async (t) => {
  const { sync, pairs, requests } = await setup(t)
  const { pair } = globalThis.hosts
  const failing = (localCode) => async () => { throw Object.assign(new Error(), { localCode }) }
  globalThis.hosts.pair = failing('chat_not_ready')
  await sync()
  globalThis.hosts.pair = failing('chat_timeout')
  await sync()
  globalThis.hosts.pair = pair
  await sync()
  assert.deepEqual([requests.length, pairs.length], [2, 0])
  t.mock.timers.tick(300_000)
  await sync()
  assert.deepEqual([requests.length, pairs.length], [3, 1])
})

test('Chat asks to pair an active proxy, while Connect is a manual request', async (t) => {
  const { sync, requests, pairs, refreshConnectHosts, connectSiblingHost } = await setup(t)
  await sync()
  assert.deepEqual(requests, ['pair'])
  assert.deepEqual(pairs, ['remote'])
  await connectSiblingHost((await refreshConnectHosts()).hosts[0])
  assert.deepEqual(requests, ['pair', 'client'])
})

test('an active proxy on an older computer can pair without resume support', async (t) => {
  const { sync, requests, pairs } = await setup(t)
  globalThis.hosts.resumeDevice = async () => { throw Object.assign(new Error(), { code: 'update_needed' }) }
  await sync()
  assert.deepEqual(requests, ['pair'])
  assert.deepEqual(pairs, ['remote'])
})

test('Chat leaves a connected proxy alone when automatic connection is off', async (t) => {
  const { sync, device, needs, requests } = await setup(t)
  device.auto_connect = false
  await sync()
  needs.set('remote', 'renew')
  await sync()
  assert.deepEqual(requests, [])
})

for (const change of ['account', 'removed', 'disconnected', 'proxy', 'environment', 'disabled']) {
  test(`Chat checks the list again after waiting for pairingNeed (${change})`, async (t) => {
    const { device, refreshConnectHosts, sync, requests, pairs } = await setup(t)
    const api = globalThis.hosts
    api.pairingNeed = async () => {
      if (change === 'account') api.getStatus = async () => ({ signed_in: true, account: { user_id: 'another' } })
      if (change === 'removed') api.listDevices = async () => ({ devices: [] })
      if (change === 'disconnected') device.connected = false
      if (change === 'proxy') device.local_proxy_origin = 'http://127.0.0.1:45002'
      if (change === 'environment') device.environment_id = 'new'
      if (change === 'disabled') device.auto_connect = false
      await refreshConnectHosts({ force: true })
      return 'add'
    }
    await sync()
    assert.deepEqual(requests, [])
    assert.deepEqual(pairs, [])
  })
}

test('Chat drops a queued pairing if automatic connection turns off before the runtime answers', async (t) => {
  const { device, sync, requests, pairs, refreshConnectHosts } = await setup(t)
  globalThis.hosts.pair = connectPairing({
    runtime: async () => ({
      pairingNeed: async () => {
        device.auto_connect = false
        await refreshConnectHosts({ force: true })
        return 'add'
      },
      connectPair: async ({ environmentId }) => {
        pairs.push(environmentId)
        return { ok: true, environmentId }
      },
    }),
  }).pair
  await sync()
  await sync()
  assert.deepEqual(requests, ['pair'])
  assert.deepEqual(pairs, [])
})

test('a server Chat finds while starting is not re-enabled by a queued pairing', async (t) => {
  const { sync, needs, pairs, connectSiblingHost, refreshConnectHosts } = await setup(t)
  globalThis.hosts.pair = connectPairing({
    runtime: async () => {
      needs.set('remote', 'none')
      return {
        pairingNeed: async (id) => needs.get(id) || 'add',
        connectPair: async ({ environmentId }) => {
          pairs.push(environmentId)
          return { ok: true, environmentId }
        },
      }
    },
  }).pair
  await sync()
  assert.deepEqual(pairs, [])
  const { hosts } = await refreshConnectHosts()
  await connectSiblingHost(hosts[0])
  assert.deepEqual(pairs, ['remote'])
})

test('a refused computer only receives resume, five minutes apart', async (t) => {
  const { device, refreshConnectHosts, resumeSiblingHost, sync, requests } = await setup(t)
  device.connected = false
  globalThis.hosts.resumeDevice = async () => {
    requests.push('resume')
    throw Object.assign(new Error(), { code: 'client_not_approved' })
  }
  await sync()
  const { hosts } = await refreshConnectHosts()
  await resumeSiblingHost(hosts[0])
  t.mock.timers.tick(299_999)
  await resumeSiblingHost(hosts[0])
  assert.deepEqual(requests, ['resume'])
  t.mock.timers.tick(1)
  await resumeSiblingHost(hosts[0])
  assert.deepEqual(requests, ['resume', 'resume'])
})

test('one failed status read keeps the account until a confirmed sign-out', async (t) => {
  const { refreshConnectHosts } = await setup(t)
  const first = await refreshConnectHosts()
  globalThis.hosts.getStatus = async () => { throw Object.assign(new Error(), { status: 401 }) }
  assert.deepEqual((await refreshConnectHosts()).hosts, first.hosts)
  globalThis.hosts.getStatus = async () => ({ signed_in: false })
  assert.deepEqual((await refreshConnectHosts()).hosts, [])
})
