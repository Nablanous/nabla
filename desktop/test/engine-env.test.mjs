// 채팅 엔진의 관리 모드(D659) — 셸이 엔진 층이 있을 때만 백엔드에 싣는 다섯 이름, 판마다의 엔진 홈과 기준 포트. `node --test desktop/test`.
// electron 없이 돈다.
import assert from 'node:assert/strict'
import crypto from 'node:crypto'
import fs from 'node:fs'
import { createRequire } from 'node:module'
import os from 'node:os'
import path from 'node:path'
import { test } from 'node:test'

const require = createRequire(import.meta.url)
const { backendExtra, engineEnv, flavorEnv, nablaNames } = require('../src/env.js')
const layout = require('../src/layout.js')
const ports = require('../src/port.js')
const flavors = require('../flavors.json')

const ROOT = path.resolve('C:/Users/someone/AppData/Local/Nabla Dev/data')
const HOME = path.resolve('C:/Users/someone/AppData/Local/Nabla Dev/engine')
const LAYER = path.resolve('C:/Users/someone/nabla/desktop/staging/engine')

const DIGEST = 'a'.repeat(64)

test('the six engine names ride along only with an engine layer, a home and a port', () => {
  assert.deepEqual(engineEnv({ layer: LAYER, digest: DIGEST, home: HOME, port: 47223, platform: 'win32' }), {
    NABLA_ENGINE_DIGEST: DIGEST,
    NABLA_ENGINE_MANAGED: '1',
    NABLA_ENGINE_NODE: path.join(LAYER, 'node', 'node.exe'),
    NABLA_ENGINE_DIR: LAYER,
    NABLA_ENGINE_HOME: HOME,
    NABLA_ENGINE_PORT: '47223',
  })
  assert.equal(engineEnv({ layer: LAYER, home: HOME, port: 47223, platform: 'linux' }).NABLA_ENGINE_NODE, path.join(LAYER, 'node', 'node'))
  assert.deepEqual(engineEnv({ layer: null, home: HOME, port: 47223 }), {})
  assert.deepEqual(engineEnv({ layer: LAYER, home: null, port: 47223 }), {})
  assert.deepEqual(engineEnv({ layer: LAYER, home: HOME, port: undefined }), {})        // 엔진 포트가 없는 정체성(옛 설치본의 package.json)
  assert.deepEqual(engineEnv({ layer: LAYER, home: HOME, port: 0 }), {})
  assert.deepEqual(engineEnv({ layer: LAYER, home: HOME, port: 70000 }), {})
  assert.deepEqual(engineEnv({ layer: LAYER, home: HOME, port: '47223' }), {})
  // 층을 믿는 값이 없거나 꼴이 틀리면 빈 값으로 싣는다 - 감독은 엔진을 띄우지 않고 설정이 빠졌다고 Chat 탭에 보인다(R2 P2)
  for (const digest of [undefined, null, '', 'A'.repeat(64), 'a'.repeat(63)]) {
    assert.equal(engineEnv({ layer: LAYER, digest, home: HOME, port: 47223 }).NABLA_ENGINE_DIGEST, '', String(digest))
  }
})

test('serve is told the engine names, so a .env line cannot stand in for them', () => {
  const extraEnv = { ...flavorEnv('dev', null), ...engineEnv({ layer: LAYER, digest: DIGEST, home: HOME, port: 47223 }) }
  const names = nablaNames(backendExtra({ root: ROOT, dist: 'd', seed: null, extraEnv }))
  for (const name of ['NABLA_ENGINE_MANAGED', 'NABLA_ENGINE_NODE', 'NABLA_ENGINE_DIR', 'NABLA_ENGINE_HOME', 'NABLA_ENGINE_PORT', 'NABLA_ENGINE_DIGEST']) {
    assert.ok(names.includes(name), name)
  }
})

test('the engine home is a sibling of the data root and the browser profile, per identity, never inside the data root', () => {
  const saved = process.env.LOCALAPPDATA
  process.env.LOCALAPPDATA = path.join(path.sep, 'Users', 'someone', 'AppData', 'Local')
  try {
    for (const id of [layout.DEV, flavors.release, flavors.test]) {
      const root = layout.dataRoot(id)
      const home = layout.engineHome(id)
      assert.equal(path.dirname(home), path.dirname(root), id.dataFolder)
      assert.equal(path.dirname(home), path.dirname(layout.browserProfile(id)), id.dataFolder)
      assert.equal(path.basename(home), 'engine')
      const rel = path.relative(root, home)
      assert.ok(rel.startsWith('..') && !path.isAbsolute(rel), `${home} must not be inside ${root}`)
      assert.ok(!home.toLowerCase().includes(`${path.sep}.t3`), '라이브 T3 설치본의 홈이 아니다')
    }
    assert.notEqual(layout.engineHome(flavors.release), layout.engineHome(flavors.test))
    assert.notEqual(layout.engineHome(flavors.test), layout.engineHome(layout.DEV))
  } finally {
    if (saved === undefined) delete process.env.LOCALAPPDATA
    else process.env.LOCALAPPDATA = saved
  }
})

// 언제나 거절하는 포트(설계 §6.5, 감독의 FORBIDDEN_PORTS) — 라이브 T3 · 상주 Nabla · 개발 worktree · 상주 · 개발 엔진
const FORBIDDEN = [3773, 13773, 8000, 5173, 8100, 5273, 43773, 43733]

test('each identity has its own engine base port: release 47221, test 47222, dev 47223', () => {
  assert.equal(flavors.release.enginePort, 47221)
  assert.equal(flavors.test.enginePort, 47222)
  assert.equal(layout.DEV.enginePort, 47223)
})

test('the engine ladders never meet each other, a backend ladder, the local feed or a forbidden port', () => {
  const backends = [flavors.release.port, flavors.test.port, layout.DEV.port]
  const engines = [flavors.release.enginePort, flavors.test.enginePort, layout.DEV.enginePort]
  const feed = Number(new URL(flavors.test.publish.url).port)
  // 감독의 사다리는 셸의 백엔드 사다리와 같은 간격 · 칸 수다(기준 + 10 · 20 · … · 200)
  const all = [...backends, ...backends.flatMap((p) => ports.fallbackLadder(p)), ...engines, ...engines.flatMap((p) => ports.fallbackLadder(p)), feed]
  assert.equal(new Set(all).size, all.length, 'two ladders share a port')
  for (const p of all) assert.ok(!FORBIDDEN.includes(p) && p < 49152, `${p}`)
})

test('an engine layer counts only with its manifest', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-engine-layer-'))
  try {
    assert.equal(layout.engineLayer(dir), null)
    fs.writeFileSync(path.join(dir, '.nabla-engine.json'), '{}\n')
    assert.equal(layout.engineLayer(dir), dir)
  } finally {
    fs.rmSync(dir, { recursive: true, force: true })
  }
})

test('the packaged identity carries the engine port from flavors.json', () => {
  const { configFor, engineBindingFor } = require('../scripts/builder-config.cjs')
  for (const name of ['release', 'test']) {
    const { engineLayer, ...meta } = configFor(name).extraMetadata.nablaDesktop
    assert.deepEqual(meta,
      { flavor: name, port: flavors[name].port, dataFolder: flavors[name].dataFolder, enginePort: flavors[name].enginePort,
        labsPort: flavors[name].labsPort, appId: flavors[name].appId })                                       // AppUserModelID(D665, layout.test.mjs)
    assert.deepEqual(engineLayer, engineBindingFor(name))                 // 층의 묶음(R2 P2) - engine-pack.test.mjs 가 그 값을 잰다
  }
})

// R2 P2 - 셸은 층을 믿는 값을 층 옆이 아니라 패키지 정체성에서 읽는다. 엔진을 싣지 않는 정체성(값이 null 이거나 칸이 없음)에 층이 나타나도 켜지 않는다
test('a packaged shell trusts only the engine layer its package identity pins', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-engine-trust-'))
  try {
    const bytes = Buffer.from('{"schema":1}\n')
    fs.writeFileSync(path.join(dir, '.nabla-engine.json'), bytes)
    const pinned = 'b'.repeat(64)
    assert.deepEqual(layout.engineTrust({ packaged: true, meta: { engineLayer: { manifestSha256: pinned } }, dir }), { engine: dir, engineDigest: pinned })
    for (const meta of [{ engineLayer: null }, {}, null]) {
      assert.deepEqual(layout.engineTrust({ packaged: true, meta, dir }), { engine: null, engineDigest: null }, JSON.stringify(meta))
    }
    // 꼴이 틀린 값 - 층은 두고 값은 비운다(감독이 띄우지 않고 까닭을 보인다)
    assert.deepEqual(layout.engineTrust({ packaged: true, meta: { engineLayer: { manifestSha256: 'zz' } }, dir }), { engine: dir, engineDigest: null })
    const gone = path.join(dir, 'missing')
    assert.deepEqual(layout.engineTrust({ packaged: true, meta: { engineLayer: { manifestSha256: pinned } }, dir: gone }),
      { engine: null, engineDigest: pinned })
    // 개발 실행은 믿을 뿌리가 없다 - 스테이징한 매니페스트를 그대로 잰다
    const digest = crypto.createHash('sha256').update(bytes).digest('hex')
    assert.deepEqual(layout.engineTrust({ packaged: false, meta: null, dir }), { engine: dir, engineDigest: digest })
    assert.deepEqual(layout.engineTrust({ packaged: false, meta: null, dir: gone }), { engine: null, engineDigest: null })
  } finally {
    fs.rmSync(dir, { recursive: true, force: true })
  }
})
