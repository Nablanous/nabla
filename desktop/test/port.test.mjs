// 포트 결정(D146) — `node --test desktop/test`. electron · desktop/node_modules 없이 돈다.
import assert from 'node:assert/strict'
import fs from 'node:fs'
import net from 'node:net'
import os from 'node:os'
import path from 'node:path'
import { createRequire } from 'node:module'
import { test } from 'node:test'

const require = createRequire(import.meta.url)
const ports = require('../src/port.js')
const flavors = require('../flavors.json')
const { DEV } = require('../src/layout.js')

const ROOT = path.resolve('C:/Users/someone/AppData/Local/Nabla Test/data')
const PY = path.resolve('C:/Users/someone/AppData/Local/Programs/test-nabla/resources/python/python.exe')
const mark = (doc) => `${ports.MARKER}${JSON.stringify(doc)}`

test('the last serve marker wins and broken lines are skipped', () => {
  const tail = ['INFO: starting', mark({ code: 4, reason: 'root_in_use' }), 'NABLA_SERVE_EXIT {broken',
    mark({ code: 3, reason: 'port_unavailable', port: 47218, errno: 10048 }), 'Traceback ...'].join('\r\n')
  assert.deepEqual(ports.parseServeExit(tail), { code: 3, reason: 'port_unavailable', port: 47218, errno: 10048 })
  assert.equal(ports.parseServeExit('no marker here'), null)
  assert.equal(ports.parseServeExit(undefined), null)
})

test('10048 means someone holds the port, so the shell looks at who', () => {
  assert.deepEqual(ports.onServeExit({ code: 3, reason: 'port_unavailable', port: 47218, errno: 10048 }),
    { action: 'probe-port', port: 47218 })
  assert.deepEqual(ports.onServeExit({ code: 3, reason: 'port_unavailable', port: 47218, errno: 98 }),
    { action: 'probe-port', port: 47218 })
})

test('10013 means the port is excluded or forbidden, so the shell moves on without probing', () => {
  assert.deepEqual(ports.onServeExit({ code: 3, reason: 'port_unavailable', port: 47218, errno: 10013 }),
    { action: 'fallback', port: 47218 })
})

test('a data root written by a newer version asks the user to update', () => {
  assert.deepEqual(ports.onServeExit({ code: 5, reason: 'root_newer', root_version: '0.3.0', app_version: '0.2.0' }),
    { action: 'root-newer', rootVersion: '0.3.0', appVersion: '0.2.0' })
})

test('a root in use asks who owns it; anything else is a failure', () => {
  const owner = { pid: 77, port: 47218 }
  assert.deepEqual(ports.onServeExit({ code: 4, reason: 'root_in_use', owner }), { action: 'probe-owner', owner })
  assert.deepEqual(ports.onServeExit({ code: 1, reason: 'startup_failed' }), { action: 'fail' })
  // uvicorn 의 lifespan 기동 실패도 3 이다 — 표지의 reason 이 없으면 포트 문제로 읽지 않는다
  assert.deepEqual(ports.onServeExit({ code: 3 }), { action: 'fail' })
  assert.deepEqual(ports.onServeExit(null), { action: 'fail' })
})

test('our own leftover backend: same pid and root, our data root, our python', () => {
  const server = { pid: 4242, port: 47218, root: ROOT, exe: PY }
  const health = { pid: 4242, root: ROOT, instance: 'old' }
  assert.equal(ports.classifyHolder({ health, server, root: ROOT, python: PY, platform: 'win32' }), 'own')
  // Windows 경로는 대소문자를 가리지 않는다
  assert.equal(ports.classifyHolder({ health, server: { ...server, exe: PY.toUpperCase() }, root: ROOT.toLowerCase(),
    python: PY, platform: 'win32' }), 'own')
})

test('a foreign /health is never ours', () => {
  const server = { pid: 4242, port: 47218, root: ROOT, exe: PY }
  const base = { root: ROOT, python: PY, platform: 'win32' }
  // 개발 상주 — 다른 뿌리
  assert.equal(ports.classifyHolder({ ...base, server, health: { pid: 4242, root: 'C:/Users/someone/nabla' } }), 'foreign')
  // 같은 뿌리를 다른 파이썬이 쓴다(사용자가 띄운 서버)
  assert.equal(ports.classifyHolder({ ...base, server: { ...server, exe: 'C:/Python312/python.exe' },
    health: { pid: 4242, root: ROOT } }), 'foreign')
  // 그 포트의 서버가 server.json 의 소유자가 아니다
  assert.equal(ports.classifyHolder({ ...base, server, health: { pid: 9, root: ROOT } }), 'foreign')
  // Nabla 가 아닌 서버(pid · root 가 없다), server.json 없음, 아무도 답하지 않음
  assert.equal(ports.classifyHolder({ ...base, server, health: { status: 'ok' } }), 'foreign')
  assert.equal(ports.classifyHolder({ ...base, server: null, health: { pid: 4242, root: ROOT } }), 'foreign')
  assert.equal(ports.classifyHolder({ ...base, server, health: null }), 'none')
})

test('the fallback ladders of the three identities never meet each other or the local feed', () => {
  const fixed = [flavors.release.port, flavors.test.port, DEV.port]
  const ladders = fixed.map((p) => ports.fallbackLadder(p))
  const feed = Number(new URL(flavors.test.publish.url).port)
  const all = [...fixed, feed, ...ladders.flat()]
  assert.equal(new Set(all).size, all.length, 'two identities share a port')
  for (const ladder of ladders) {
    assert.equal(ladder.length, 20)
    assert.ok(ladder.every((p) => p < 49152), 'a fallback port sits in the dynamic range')
  }
})

test('the ladder skips busy and already-tried ports', async () => {
  const busy = new Set([47228, 47238])
  const pick = await ports.pickFallbackPort(47218, async (p) => !busy.has(p), [47218, 47248])
  assert.equal(pick, 47258)
  assert.equal(await ports.pickFallbackPort(47218, async () => false), null)
})

test('a saved fallback port that fails goes back to the fixed port first', async () => {
  assert.equal(await ports.pickFallbackPort(47218, async () => true, [47228]), 47218)
})

test('isPortFree tells a held loopback port from a free one', async () => {
  const holder = net.createServer()
  await new Promise((resolve) => holder.listen({ port: 0, host: '127.0.0.1' }, resolve))
  const held = holder.address().port
  try {
    assert.equal(await ports.isPortFree(held), false)
  } finally {
    await new Promise((resolve) => holder.close(resolve))
  }
  assert.equal(await ports.isPortFree(held), true)
})

test('the saved fallback port round-trips and garbage reads as none', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-port-'))
  try {
    const file = path.join(dir, 'sub', 'backend-port.json')
    assert.equal(ports.readSavedPort(file), null)
    ports.savePort(file, 47228)
    assert.equal(ports.readSavedPort(file), 47228)
    fs.writeFileSync(file, '{"port": "47228"}')
    assert.equal(ports.readSavedPort(file), null)
    fs.writeFileSync(file, 'not json')
    assert.equal(ports.readSavedPort(file), null)
    ports.savePort(file, 47228)
    ports.clearSavedPort(file)
    assert.equal(ports.readSavedPort(file), null)
    ports.clearSavedPort(file)                                       // 없어도 조용하다
  } finally {
    fs.rmSync(dir, { recursive: true, force: true })
  }
})
