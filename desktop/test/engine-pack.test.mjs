// 엔진 층의 포장(D659, WS14 채팅 엔진 데스크톱 설계 §3.3 · §9 · §11) — 어느 정체성이 싣는가, asar 밖 `resources\engine`, 차등 패키지, 포장 직전
// 검사(before-pack 의 필수 파일 · 매니페스트 재해시 · 상한), build.mjs 의 배선. 엔진만의 위생 규칙의 값은 hygiene.test.mjs 가 잰다.
// `node --test desktop/test/*.test.mjs`. 실제 굽기(electron-builder)는 여기서 돌지 않는다 - `node desktop/scripts/build.mjs --flavor test` 가 포장 뒤
// 대조로 잰다.
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import crypto from 'node:crypto'
import fs from 'node:fs'
import { createRequire } from 'node:module'
import os from 'node:os'
import path from 'node:path'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'

import { ENGINE_MANIFEST, ENGINE_PLATFORM, ENGINE_REQUIRED_FILES, engineBinding, engineBindingProblems, engineKey, resolveLocalEnginePin } from '../scripts/lib.mjs'

const require = createRequire(import.meta.url)
const { configFor, engineBindingFor, shipsEngine, ENGINE_RESOURCE } = require('../scripts/builder-config.cjs')
const {
  ENGINE_BASE_PATH_ENV, ENGINE_LIMITS, ENGINE_LOCAL_ENV, ENGINE_REQUIRED, REQUIRED, engineBindingCheck, engineLayerOptions, engineLayerProblems, engineLimitProblems, limitProblems, missingStaged, packsEngine,
} = require('../scripts/before-pack.cjs')

const here = path.dirname(fileURLToPath(import.meta.url))
const DESKTOP = path.join(here, '..')
const read = (rel) => fs.readFileSync(path.join(DESKTOP, rel), 'utf8')
const HYGIENE = JSON.parse(read('release-hygiene.json'))
const RUNTIME = JSON.parse(read('runtime.json'))
const sha = (text) => crypto.createHash('sha256').update(text).digest('hex')
const COMMIT = 'c'.repeat(40)

function tree(files) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-engine-pack-test-'))
  for (const [rel, text] of Object.entries(files)) {
    fs.mkdirSync(path.dirname(path.join(root, rel)), { recursive: true })
    fs.writeFileSync(path.join(root, rel), text)
  }
  return root
}

const engineEntries = (config) => [].concat(config.extraResources || []).filter((entry) => typeof entry === 'object'
  && (entry.to === 'engine' || String(entry.from).replace(/\\/g, '/').includes('staging/engine')))

test('both identities pack the staged engine layer once the release gate is open, as resources\\engine next to the other layers', () => {
  assert.deepEqual(ENGINE_RESOURCE, { from: 'staging/engine', to: 'engine' })
  assert.equal(shipsEngine('test'), true)
  // D683 — 공개 엔진 저장소 핀과 열린 꾸러미 제거로 릴리스판 엔진 빗장(engineGate)이 열렸다
  assert.equal(shipsEngine('release'), true)
  assert.deepEqual(engineEntries(configFor('test')), [ENGINE_RESOURCE])
  assert.deepEqual(engineEntries(configFor('release')), [ENGINE_RESOURCE])
  assert.deepEqual(configFor('test').extraResources.slice(0, 3), [
    { from: 'staging/python', to: 'python' }, { from: 'staging/app', to: 'app' }, ENGINE_RESOURCE,
  ])
})

test('the engine never goes into the app asar, which carries the shell alone', () => {
  // 엔진은 묶은 평범한 node 로 돈다 - asar 를 읽는 것은 Electron 이 고친 fs 뿐이다(설계 §3.1)
  for (const name of ['test', 'release']) {
    const config = configFor(name)
    assert.deepEqual(config.files, ['src/**/*', 'package.json'], name)
    assert.equal(config.asarUnpack, undefined, name)
  }
})

test('both identities keep the differential package that lets an unchanged engine skip the download', () => {
  // 파일마다 따로 압축한 7z 를 설치 파일에 압축 없이 싣는다 - 핀이 같은 엔진 층은 같은 바이트로 남아 blockmap 이 그 블록을 받지 않는다(설계 §9)
  for (const name of ['test', 'release']) assert.equal(configFor(name).nsis.differentialPackage, true, name)
  // 정체성의 guid 는 그대로다
  assert.equal(configFor('release').nsis.guid, JSON.parse(read('flavors.json')).release.nsisGuid)
})

test('before-pack requires the engine files only when the config packs the engine layer', () => {
  assert.equal(packsEngine(configFor('test')), true)
  assert.equal(packsEngine(configFor('release')), true)
  assert.equal(packsEngine(undefined), false)
  // 손으로 쓴 설정이 같은 폴더를 다른 철자로 적어도 엔진 검사는 꺼지지 않는다
  for (const from of ['./staging/engine', 'staging/engine/', 'staging\\engine', './staging\\engine\\']) {
    assert.equal(packsEngine({ extraResources: [{ from, to: 'engine' }] }), true, from)
  }
  assert.equal(packsEngine({ extraResources: [{ from: 'staging/engine-old', to: 'engine-old' }] }), false)
  assert.equal(packsEngine({ extraResources: 'staging/engine' }), false)
  assert.deepEqual(ENGINE_REQUIRED.map((parts) => parts.join('/')), [
    'staging/engine/.nabla-engine.json',
    'staging/engine/node/node.exe',
    'staging/engine/server/apps/server/dist/bin.mjs',
  ])
  const root = tree(Object.fromEntries(REQUIRED.map((parts) => [parts.join('/'), 'staged\n'])))
  try {
    assert.deepEqual(missingStaged(root), [])
    assert.deepEqual(missingStaged(root, { engine: false }), [])
    assert.deepEqual(missingStaged(root, { engine: true }), ENGINE_REQUIRED.map((parts) => path.join(root, ...parts)))
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

// 지어낸 데스크톱 폴더 - 고정 파일 둘(engine.json · runtime.json)과 그 핀으로 구운 것처럼 매니페스트를 갖춘 staging/engine
function stagedDesktop() {
  const files = Object.fromEntries(ENGINE_REQUIRED_FILES.map((rel) => [rel, `content of ${rel}`]))
  const pin = { commit: COMMIT, version: `0.1.9-nabla.${COMMIT}`, recipe: 1 }
  const node = { ...RUNTIME.node, exe_sha256: sha(files['node/node.exe']) }
  const manifest = {
    schema: 1, commit: pin.commit, version: pin.version, dirty: false, key: engineKey(pin, node), platform: ENGINE_PLATFORM,
    rebrand: { map: 'a'.repeat(64), check: 'pass' },
    node: { version: node.version, sha256: node.exe_sha256 },
    totals: { files: ENGINE_REQUIRED_FILES.length, bytes: 0 },
    files: Object.fromEntries(Object.entries(files).map(([rel, text]) => [rel, sha(text)])),
  }
  const root = tree({
    'engine.json': JSON.stringify(pin),
    'runtime.json': JSON.stringify({ ...RUNTIME, node }),
    ...Object.fromEntries(Object.entries(files).map(([rel, text]) => [`staging/engine/${rel}`, text])),
    [`staging/engine/${ENGINE_MANIFEST}`]: JSON.stringify(manifest),
  })
  return { root, pin, node, manifest, layer: path.join(root, 'staging', 'engine') }
}

// R2 P2 - 층의 매니페스트는 스스로를 증명하지 못한다(매니페스트와 파일을 함께 바꾸면 위의 대조를 지난다). 그래서 빌드가 그 매니페스트 바이트의 sha256 을 셸의
// 패키지 정체성(`nablaDesktop.engineLayer`, app.asar 안의 package.json)에 싣고, 포장 직전 · 포장 뒤에 그 값이 실리는 층과 맞는지 잰다
test('the package identity pins the staged engine manifest, and an identity without the engine pins nothing', async () => {
  const { root, layer, manifest } = stagedDesktop()
  try {
    const bytes = fs.readFileSync(path.join(layer, ENGINE_MANIFEST))
    const pinned = engineBinding(bytes)
    assert.deepEqual(pinned, { manifestSha256: sha(bytes) })
    // builder-config 가 CommonJS 로 같은 식을 쓴다
    assert.deepEqual(engineBindingFor('test', { layer }), pinned)
    assert.deepEqual(engineBindingFor('release', { layer }), shipsEngine('release') ? pinned : null)
    assert.deepEqual(engineBindingFor('test', { layer: path.join(root, 'nothing-staged') }), { manifestSha256: null })
    const config = (binding) => ({ extraMetadata: { nablaDesktop: { flavor: 'test', engineLayer: binding } } })
    assert.deepEqual(await engineBindingCheck(root, config(pinned), { engine: true }), [])
    // 층의 페이로드와 매니페스트를 함께 바꿨다 - 층 안의 대조는 지나지만 묶음이 걸린다
    fs.writeFileSync(path.join(layer, 'server', 'package.json'), 'changed together with its manifest')
    const changed = { ...manifest, files: { ...manifest.files, 'server/package.json': sha('changed together with its manifest') } }
    fs.writeFileSync(path.join(layer, ENGINE_MANIFEST), JSON.stringify(changed))
    assert.deepEqual(await engineLayerProblems(root), [])
    assert.match((await engineBindingCheck(root, config(pinned), { engine: true })).join('\n'), /pins engine manifest .* but the layer's manifest is/)
    for (const bad of [null, {}, { manifestSha256: null }, { manifestSha256: 'A'.repeat(64) }]) {
      assert.match((await engineBindingCheck(root, config(bad), { engine: true })).join('\n'), /does not pin the engine layer it carries/)
    }
    assert.match((await engineBindingCheck(root, { extraMetadata: { nablaDesktop: {} } }, { engine: true })).join('\n'), /does not pin/)
    // 엔진을 싣지 않는 정체성은 null 을 적어야 한다 - 값을 적거나 칸을 빠뜨리면 멈춘다
    assert.deepEqual(await engineBindingCheck(root, config(null), { engine: false }), [])
    assert.match((await engineBindingCheck(root, config(pinned), { engine: false })).join('\n'), /without the chat engine pins an engine layer/)
    assert.match((await engineBindingCheck(root, { extraMetadata: { nablaDesktop: {} } }, { engine: false })).join('\n'), /without the chat engine/)
    assert.deepEqual(engineBindingProblems({ binding: pinned, manifestBytes: null, ships: true }), ['the engine layer has no readable manifest to pin'])
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('a staged engine layer that matches the pins and its manifest passes before packing', async () => {
  const { root } = stagedDesktop()
  try {
    assert.deepEqual(await engineLayerProblems(root), [])
    assert.deepEqual(await engineLimitProblems(root), [])
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('a layer edited after staging, an unlisted file or a pin raised without staging again stops the package', async () => {
  const { root, layer, pin } = stagedDesktop()
  try {
    fs.writeFileSync(path.join(layer, 'server', 'package.json'), 'edited after the bake')
    assert.deepEqual(await engineLayerProblems(root), ['changed since the bake: server/package.json'])
    fs.writeFileSync(path.join(layer, 'server', 'package.json'), 'content of server/package.json')

    fs.writeFileSync(path.join(layer, 'server', 'extra.js'), 'not baked')
    assert.deepEqual(await engineLayerProblems(root), ['not in the manifest: server/extra.js'])
    fs.rmSync(path.join(layer, 'server', 'extra.js'))

    // 핀을 올리고 stage-engine 을 다시 돌리지 않은 채 손으로 포장해도 낡은 엔진이 실리지 않는다
    const raised = 'd'.repeat(40)
    fs.writeFileSync(path.join(root, 'engine.json'), JSON.stringify({ ...pin, commit: raised, version: `0.1.9-nabla.${raised}` }))
    const stale = (await engineLayerProblems(root)).join('\n')
    assert.match(stale, /manifest commit/)
    assert.match(stale, /manifest version/)
    assert.match(stale, /manifest key/)

    fs.rmSync(path.join(layer, ENGINE_MANIFEST))
    assert.deepEqual(await engineLayerProblems(root), ['the layer has no readable manifest'])
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('before-pack verifies --engine-base-path and --engine-local layers for test builds and rejects overrides on release builds', async () => {
  const gitMissing = spawnSync('git', ['--version'], { encoding: 'utf8', windowsHide: true }).status !== 0
  // 1. Fixed pin staged with basePath=/api/runtime passes before-pack when test overrides carry NABLA_ENGINE_BASE_PATH
  const files = Object.fromEntries(ENGINE_REQUIRED_FILES.map((rel) => [rel, `mounted ${rel}`]))
  const pin = { commit: COMMIT, version: `0.1.9-nabla.${COMMIT}`, recipe: 1 }
  const node = { ...RUNTIME.node, exe_sha256: sha(files['node/node.exe']) }
  const mountedManifest = {
    schema: 1, commit: pin.commit, version: pin.version, dirty: false, key: engineKey(pin, node, '/api/runtime'), platform: ENGINE_PLATFORM,
    rebrand: { map: 'a'.repeat(64), check: 'pass' },
    node: { version: node.version, sha256: node.exe_sha256 },
    totals: { files: ENGINE_REQUIRED_FILES.length, bytes: 0 },
    files: Object.fromEntries(Object.entries(files).map(([rel, text]) => [rel, sha(text)])),
  }
  const mountedRoot = tree({
    'engine.json': JSON.stringify(pin),
    'runtime.json': JSON.stringify({ ...RUNTIME, node }),
    ...Object.fromEntries(Object.entries(files).map(([rel, text]) => [`staging/engine/${rel}`, text])),
    [`staging/engine/${ENGINE_MANIFEST}`]: JSON.stringify(mountedManifest),
  })
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-before-pack-local-'))
  try {
    // Root-key check rejects the /api/runtime layer, while test flavor + NABLA_ENGINE_BASE_PATH passes cleanly
    assert.match((await engineLayerProblems(mountedRoot)).join('\n'), /manifest key/)
    const baseOpts = engineLayerOptions(configFor('test'), { [ENGINE_BASE_PATH_ENV]: '/api/runtime/' })
    assert.deepEqual(baseOpts, { localDir: null, basePath: '/api/runtime/' })
    assert.deepEqual(await engineLayerProblems(mountedRoot, baseOpts), [])

    // Release identity fails closed on any staging override env var (even when set to empty/whitespace)
    for (const badEnv of [
      { [ENGINE_BASE_PATH_ENV]: '/api/runtime' },
      { [ENGINE_BASE_PATH_ENV]: '' },
      { [ENGINE_BASE_PATH_ENV]: '   ' },
      { [ENGINE_LOCAL_ENV]: scratch },
      { [ENGINE_LOCAL_ENV]: '' },
    ]) {
      assert.throws(
        () => engineLayerOptions(configFor('release'), badEnv),
        /only allowed for the test identity/,
        JSON.stringify(badEnv),
      )
    }
    assert.deepEqual(engineLayerOptions(configFor('release'), {}), { localDir: null, basePath: '' })

    // build.mjs forwards NABLA_ENGINE_LOCAL / NABLA_ENGINE_BASE_PATH to beforePack for test and forbids them on release
    const buildSrc = read('scripts/build.mjs')
    assert.match(buildSrc, /process\.env\.NABLA_ENGINE_LOCAL = localDir/)
    assert.match(buildSrc, /process\.env\.NABLA_ENGINE_BASE_PATH = basePath/)
    assert.match(buildSrc, /refuses NABLA_ENGINE_LOCAL and NABLA_ENGINE_BASE_PATH overrides/)

    // 2. Local monorepo engine HEAD + /api/runtime passes before-pack hook and still catches file tampering
    if (!gitMissing) {
      const env = Object.fromEntries(Object.entries(process.env).filter(([name]) => !name.toUpperCase().startsWith('GIT_')))
      Object.assign(env, {
        GIT_CONFIG_GLOBAL: path.join(scratch, 'no-global-config'),
        GIT_CONFIG_NOSYSTEM: '1',
        GIT_AUTHOR_NAME: 'test',
        GIT_AUTHOR_EMAIL: 'test@example.invalid',
        GIT_COMMITTER_NAME: 'test',
        GIT_COMMITTER_EMAIL: 'test@example.invalid',
      })
      const git = (...gargs) => {
        const res = spawnSync('git', ['-C', scratch, ...gargs], { env, encoding: 'utf8', windowsHide: true })
        assert.equal(res.status, 0, res.stderr)
        return res.stdout.trim()
      }
      git('init', '-q', '-b', 'main')
      const localRuntime = path.join(scratch, 'runtime')
      fs.mkdirSync(path.join(localRuntime, 'apps', 'server'), { recursive: true })
      fs.writeFileSync(path.join(localRuntime, 'apps', 'server', 'package.json'), JSON.stringify({ name: '@nabla-engine/server', version: '0.2.5' }))
      git('add', '.')
      git('commit', '-q', '-m', 'local runtime for beforePack')
      const localPin = resolveLocalEnginePin(localRuntime, pin, env)
      const localManifest = {
        schema: 1, commit: localPin.commit, version: localPin.version, dirty: false,
        key: engineKey(localPin, node, '/api/runtime'), platform: ENGINE_PLATFORM,
        rebrand: { map: 'a'.repeat(64), check: 'pass' },
        node: { version: node.version, sha256: node.exe_sha256 },
        totals: { files: ENGINE_REQUIRED_FILES.length, bytes: 0 },
        files: Object.fromEntries(Object.entries(files).map(([rel, text]) => [rel, sha(text)])),
      }
      const localRoot = tree({
        'engine.json': JSON.stringify(pin),
        'runtime.json': JSON.stringify({ ...RUNTIME, node }),
        ...Object.fromEntries(Object.entries(files).map(([rel, text]) => [`staging/engine/${rel}`, text])),
        [`staging/engine/${ENGINE_MANIFEST}`]: JSON.stringify(localManifest),
      })
      try {
        const localOpts = engineLayerOptions(configFor('test'), {
          [ENGINE_LOCAL_ENV]: localRuntime,
          [ENGINE_BASE_PATH_ENV]: '/api/runtime',
        })
        assert.deepEqual(await engineLayerProblems(localRoot, localOpts), [])
        fs.writeFileSync(path.join(localRoot, 'staging', 'engine', 'server', 'package.json'), 'tampered')
        assert.deepEqual(await engineLayerProblems(localRoot, localOpts), ['changed since the bake: server/package.json'])
      } finally {
        fs.rmSync(localRoot, { recursive: true, force: true })
      }
    }
  } finally {
    fs.rmSync(mountedRoot, { recursive: true, force: true })
    fs.rmSync(scratch, { recursive: true, force: true })
  }
})

test('the engine layer stops the package past 500 MB or 4,000 files, the manifest included', async () => {
  // 설계 §11 - 설치 · 업데이트 시간은 크기보다 파일 수를 따른다. 2026-11-17 의 층은 2,749 개 · 410 MB 다
  assert.deepEqual(ENGINE_LIMITS, { files: 4000, bytes: 500 * 1000 * 1000 })
  assert.deepEqual(limitProblems({ files: 4000, bytes: 500 * 1000 * 1000 }), [])
  assert.deepEqual(limitProblems({ files: 4001, bytes: 1 }), ['the engine layer has 4001 files, more than the limit of 4000'])
  assert.deepEqual(limitProblems({ files: 1, bytes: 500 * 1000 * 1000 + 1 }), [
    'the engine layer has 500000001 bytes, more than the limit of 500000000',
  ])
  const { root } = stagedDesktop()
  try {
    // 지어낸 층은 필수 파일 다섯과 매니페스트 - 상한을 그 아래로 내리면 멈춘다
    assert.deepEqual(await engineLimitProblems(root, { files: 5, bytes: Infinity }), ['the engine layer has 6 files, more than the limit of 5'])
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('the build scans the packaged engine layer with the engine rules as well', () => {
  // 규칙의 값과 거절 대조는 hygiene.test.mjs 가 잰다 - 여기서는 build.mjs 가 그 규칙을 설치본의 resources\engine 에만 거는지 본다
  assert.ok(HYGIENE.engine_forbidden_paths.length > 0)
  const build = read('scripts/build.mjs')
  assert.match(build, /hygieneScan\(packagedEngine, \{ forbiddenPaths: hygiene\.engine_forbidden_paths, forbiddenStrings: \[\] \}\)/)
  assert.match(build, /const packagedEngine = path\.join\(unpacked, 'resources', 'engine'\)/)
})

test('the build stages the engine between the runtime and the app layers and checks what it packed', () => {
  const build = read('scripts/build.mjs')
  // 앱 층의 고지 묶음이 스테이징한 엔진 층을 읽는다(설계 §10) - 그래서 엔진 층이 앱 층보다 먼저다
  const runtime = build.indexOf("'stage-runtime.mjs'")
  const engine = build.indexOf("'stage-engine.mjs'")
  const app = build.indexOf("'stage-app.mjs'")
  assert.ok(runtime > 0 && runtime < engine && engine < app, 'stage-runtime, then stage-engine, then stage-app')
  assert.match(build, /if \(engine\) run\(process\.execPath, \[path\.join\(DESKTOP, 'scripts', 'stage-engine\.mjs'\), \.\.\.engineArgs\(args\)\]\)/)
  // 엔진의 핀은 작업 트리에서 읽힌다 - 커밋하지 않은 핀으로 굽지 않는다
  assert.match(build, /'desktop\/engine\.json'/)
  // 포장 뒤: 스테이징과의 목록 · 크기 대조에 엔진 층이 들고, 파일마다의 바이트를 매니페스트 · 핀과 맞댄다
  assert.match(build, /for \(const layer of \['python', 'app', \.\.\.\(engine \? \['engine'\] : \[\]\)\]\)/)
  assert.match(build, /engineManifestProblems\(\{ manifest, pin, node, key: engineKey\(pin, node, basePath\), files: hashTree\(layer\) \}\)/)
  // 엔진을 싣지 않는 정체성의 설치본에 엔진 층이 있으면 지운다
  assert.match(build, /must not carry the chat engine layer/)
  // 엔진 손잡이는 stage-engine 의 이름으로 넘어가고, 엔진을 싣지 않는 정체성은 받지 않는다
  assert.match(build, /const ENGINE_OPTIONS = \{ 'engine-fork': 'fork', 'engine-work': 'work', 'engine-pnpm': 'pnpm' \}/)
  assert.match(build, /does not carry the chat engine yet/)
  // 층이 없거나 핀이 바뀌어 포크가 필요하면, build 로 부른 사람도 무엇을 넘길지 안다
  assert.match(read('scripts/stage-engine.mjs'), /is needed to bake the engine layer \(build\.mjs takes it as --engine-fork\)/)
})

// ── 릴리스판의 엔진 빗장(S5 · WS14-R, D665) ─────────────────────────────────────────────────────────────────────────────
const { engineGate, engineGateFor, ENGINE_FLAVORS, GATED_ENGINE_FLAVORS, ENGINE_REPOSITORY_PENDING: CJS_PENDING } = require('../scripts/builder-config.cjs')
const NOTICES = JSON.parse(read('notice-texts/manifest.json'))
const PIN_FILE = JSON.parse(read('engine.json'))
const CHOSEN = { commit: COMMIT, version: `0.1.9-nabla.${COMMIT}`, recipe: 1, repository: 'Example-Org/engine' }
const decided = (entries) => ({ entries: entries.map((e) => {
  if (e.part !== 'engine' || e.open === undefined) return e
  const { open, ...rest } = e
  return { ...rest, decision: 'D1' }
}) })

test('the release identity may carry the engine, behind a gate; the test identity always carries it', async () => {
  assert.deepEqual([...ENGINE_FLAVORS].sort(), ['release', 'test'])
  assert.deepEqual([...GATED_ENGINE_FLAVORS], ['release'])
  // CommonJS 쪽 표지 글자가 lib.mjs 의 것과 같다 - 하나만 바뀌면 빗장과 stage-engine --clone 이 다른 답을 낸다
  const lib = await import('../scripts/lib.mjs')
  assert.equal(CJS_PENDING, lib.ENGINE_REPOSITORY_PENDING)
  assert.deepEqual(engineGateFor('test', { pin: null, notices: null }), { ships: true, reasons: [] })
  assert.equal(engineGateFor('nightly', { pin: CHOSEN, notices: decided(NOTICES.entries) }).ships, false)
})

test('the gate opens only when the engine repository is chosen and every engine package has a decision', () => {
  assert.deepEqual(engineGateFor('release', { pin: CHOSEN, notices: decided(NOTICES.entries) }), { ships: true, reasons: [] })
  // 저장소가 주인의 선택을 기다린다
  const pending = engineGateFor('release', { pin: { ...CHOSEN, repository_status: CJS_PENDING }, notices: decided(NOTICES.entries) })
  assert.equal(pending.ships, false)
  assert.match(pending.reasons.join('\n'), /pending the owner's choice/)
  const unnamed = engineGateFor('release', { pin: { ...CHOSEN, repository: undefined }, notices: decided(NOTICES.entries) })
  assert.equal(unnamed.ships, false)
  // 엔진 꾸러미 하나라도 `open` 이면 닫힌다 - 엔진이 아닌 꾸러미의 `open` 은 이 빗장이 아니라 --strict 가 본다
  const held = decided(NOTICES.entries)
  held.entries.push({ part: 'engine', component: 'package', name: 'example-held', version: '1.0.0', open: 'waits' })
  const one = engineGateFor('release', { pin: CHOSEN, notices: held })
  assert.equal(one.ships, false)
  assert.deepEqual(one.reasons, ["the engine package example-held 1.0.0 waits for the owner's recorded license decision (notice entry has `open`)"])
  // R4: `open` 이 없다고 결정이 있는 것은 아니다 - 둘 다 없거나 결정 번호의 꼴(D 와 숫자)이 아니면 닫힌다. 그 번호가 정말 그 꾸러미 · 판을 승인했는지는
  // 굽기 때 고지 묶음의 --strict 가 결정 기록에서 다시 잰다(scripts/build_third_party_bundle.py 의 `_decision_record`)
  for (const [extra, why] of [[{}, 'neither `open` nor `decision`'], [{ decision: 'synthetic-decision' }, 'a decision that is not a decision number'],
    [{ decision: 666 }, 'a decision that is not a decision number'], [{ decision: 'D666', open: 'waits' }, '`open`']]) {
    const gap = decided(NOTICES.entries)
    gap.entries.push({ part: 'engine', component: 'package', name: 'example-held', version: '1.0.0', ...extra })
    const closed = engineGateFor('release', { pin: CHOSEN, notices: gap })
    assert.equal(closed.ships, false, why)
    assert.equal(closed.reasons.length, 1, why)
    assert.match(closed.reasons[0], /^the engine package example-held 1\.0\.0 /, why)
  }
  // 엔진의 꾸러미가 아닌 항목(포크 소스 · Node 런타임)은 결정 칸을 지니지 않는다
  assert.ok(decided(NOTICES.entries).entries.some((e) => e.part === 'engine' && e.component !== 'package' && e.decision === undefined && e.open === undefined))
  // 결정 없이 여는 것은 그 둘뿐이다. 갈래가 닫힌 목록(fork · node · package) 밖이면 결정 번호가 있어도 닫힌다(R6-C 3) - 고지 묶음의 --strict 는
  // 엔진을 받고 구운 뒤에야 그런 항목을 거절했다
  for (const [component, shown] of [[undefined, '(none)'], ['packge', '"packge"'], ['source', '"source"'], [['fork'], '(an array)'], [null, '(none)'],
    ['Package', '"Package"'], ['fork ', '"fork "'], [{ toString: 1 }, '(a object)']]) {
    const odd = decided(NOTICES.entries)
    odd.entries.push({ part: 'engine', component, name: 'example-odd', version: '1.0.0' })
    const unknown = [`the engine entry example-odd 1.0.0 names the component ${shown}, which is not one of fork, node, package`]
    const closed = engineGateFor('release', { pin: CHOSEN, notices: odd })
    assert.equal(closed.ships, false, shown)
    assert.deepEqual(closed.reasons, unknown)
    odd.entries[odd.entries.length - 1].decision = 'D1'
    assert.deepEqual(engineGateFor('release', { pin: CHOSEN, notices: odd }), { ships: false, reasons: unknown }, shown)
  }
  // 꼴이 틀린 항목의 진단은 던지지 않고 길이에 한이 있다(R7-C W3) - `toString` 을 부를 수 없는 객체 이름 · 판, 아주 긴 이름도 닫힌 답이다.
  // 진단은 글자만 쓰고 판정을 정하지 않는다
  const unusable = { toString: 1 }
  for (const extra of [{ component: 'packge', decision: 'D1' }, { component: 'package', open: 'waits' }, { component: 'package' }]) {
    const rows = decided(NOTICES.entries)
    rows.entries.push({ part: 'engine', name: unusable, version: unusable, ...extra })
    const closed = engineGateFor('release', { pin: CHOSEN, notices: rows })
    assert.equal(closed.ships, false, JSON.stringify(extra))
    assert.equal(closed.reasons.length, 1, JSON.stringify(extra))
    assert.match(closed.reasons[0], /^the engine (entry|package) \(a object\) \(a object\) /, JSON.stringify(extra))
    const long = decided(NOTICES.entries)
    long.entries.push({ part: 'engine', name: 'n'.repeat(5000), version: 'v'.repeat(5000), ...extra,
      component: extra.component === 'packge' ? 'x'.repeat(5000) : extra.component })
    const bounded = engineGateFor('release', { pin: CHOSEN, notices: long })
    assert.equal(bounded.ships, false)
    assert.ok(bounded.reasons[0].length < 400, bounded.reasons[0].length)
  }
  // 아는 갈래의 꾸러미는 결정 번호로 연다
  const known = decided(NOTICES.entries)
  known.entries.push({ part: 'engine', component: 'package', name: 'example-odd', version: '1.0.0' })
  assert.deepEqual(engineGateFor('release', { pin: CHOSEN, notices: known }).reasons,
    ["the engine package example-odd 1.0.0 names no owner's license decision (notice entry has neither `open` nor a decision number)"])
  known.entries[known.entries.length - 1].decision = 'D1'
  assert.equal(engineGateFor('release', { pin: CHOSEN, notices: known }).ships, true)
  const otherPart = { entries: [...decided(NOTICES.entries).entries, { part: 'npm', name: 'x', version: '1', open: 'gap' }] }
  assert.equal(engineGateFor('release', { pin: CHOSEN, notices: otherPart }).ships, true)
  // 읽지 못한 파일은 닫힌다
  assert.equal(engineGateFor('release', { pin: null, notices: decided(NOTICES.entries) }).ships, false)
  assert.equal(engineGateFor('release', { pin: CHOSEN, notices: null }).ships, false)
  assert.equal(engineGateFor('release', { pin: CHOSEN, notices: { entries: 'x' } }).ships, false)
})

test('today the release gate is open with the chosen public engine repository and no held engine packages', () => {
  assert.equal(PIN_FILE.repository, 'Nablanous/nabla-engine')
  assert.equal(PIN_FILE.repository_status, undefined)
  const gate = engineGate('release')
  assert.deepEqual(gate, { ships: true, reasons: [] })
  // D666 · D683 — Cursor 꾸러미 셋과 heic-to 는 공개 엔진 트리에서 빠져 고지 목록에서도 지웠고, D666 이 정한 둘만 남았다
  const held = NOTICES.entries.filter((e) => e.part === 'engine' && e.open !== undefined).map((e) => e.name).sort()
  assert.deepEqual(held, [])
  const decidedNow = NOTICES.entries.filter((e) => e.part === 'engine' && e.decision !== undefined).map((e) => [e.name, e.decision]).sort()
  assert.deepEqual(decidedNow, [['@anthropic-ai/claude-agent-sdk', 'D666'], ['Liberation Sans (pdf.js standard fonts)', 'D666']])
  // 결정 번호가 있어도 공개 엔진 저장소가 보류 표지면 닫힌다
  const pendingPin = engineGateFor('release', { pin: { ...PIN_FILE, repository_status: CJS_PENDING }, notices: NOTICES })
  assert.equal(pendingPin.ships, false)
  assert.equal(pendingPin.reasons.length, 1)
  assert.match(pendingPin.reasons[0], /pending the owner's choice/)
  // 열린 빗장은 설정에도 층을 싣고, before-pack 도 엔진 파일을 요구한다
  assert.deepEqual(engineEntries(configFor('release')), [ENGINE_RESOURCE])
  assert.equal(packsEngine(configFor('release')), true)
})

test('engine-gate prints the release answer and writes it for the workflow', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-engine-gate-'))
  try {
    const out = path.join(dir, 'github-output')
    fs.writeFileSync(out, '')
    const res = spawnSync(process.execPath, [path.join(DESKTOP, 'scripts', 'engine-gate.mjs'), '--flavor', 'release'],
      { env: { ...process.env, GITHUB_OUTPUT: out }, encoding: 'utf8', windowsHide: true })
    assert.equal(res.status, 0, res.stderr)
    assert.match(res.stdout, /the release installer carries the chat engine/)
    assert.equal(fs.readFileSync(out, 'utf8'), 'ships=true\n')
    const test = spawnSync(process.execPath, [path.join(DESKTOP, 'scripts', 'engine-gate.mjs'), '--flavor', 'test'],
      { env: { ...process.env, GITHUB_OUTPUT: out }, encoding: 'utf8', windowsHide: true })
    assert.equal(test.status, 0, test.stderr)
    assert.equal(fs.readFileSync(out, 'utf8'), 'ships=true\nships=true\n')
    const bad = spawnSync(process.execPath, [path.join(DESKTOP, 'scripts', 'engine-gate.mjs'), '--flavour', 'release'], { encoding: 'utf8', windowsHide: true })
    assert.equal(bad.status, 1)
  } finally {
    fs.rmSync(dir, { recursive: true, force: true })
  }
})

test('the release build takes its engine layer from the engine job, never from engine knobs, and the strict latch stays', () => {
  const build = read('scripts/build.mjs')
  assert.match(build, /const gate = engineGate\(args\.flavor\)/)
  assert.match(build, /the release identity takes its engine layer from the engine job of release\.yml/)
  assert.match(build, /no engine layer was staged: the engine job of release\.yml bakes it/)
  // 빗장이 읽는 고지 목록은 작업 트리에서 읽힌다 - 커밋하지 않은 목록으로 굽지 않는다
  assert.match(build, /'desktop\/notice-texts\/manifest\.json'/)
  // 고지 묶음의 --strict 빗장은 릴리스판에서 그대로 걸린다(엔진 꾸러미가 빈칸이면 멈춘다)
  const app = read('scripts/stage-app.mjs')
  assert.match(app, /const strict = process\.env\.NABLA_DESKTOP_FLAVOR === 'release'/)
  assert.match(app, /if \(strict\) noticeArgs\.push\('--strict'\)/)
})

test('stage-engine --scan fails on a layer that carries a maintainer identifier and passes a clean one', () => {
  // R7-C W1 - engine 잡이 층을 올리기 전에 부르는 검사. 금지어 변수는 이 부름의 env 에만 있다. 표지는 지어낸 것이고 대소문자를 무시한다
  const marker = 'synthetic-maintainer-marker-r7c'
  const scan = (root, extra = {}) => spawnSync(process.execPath, [path.join(DESKTOP, 'scripts', 'stage-engine.mjs'), '--scan', root],
    { env: { ...process.env, NABLA_RELEASE_FORBIDDEN_STRINGS: ` ${marker} ,`, ...extra }, encoding: 'utf8', windowsHide: true })
  const dirty = tree({ 'server/index.mjs': `export const who = '${marker.toUpperCase()}'\n`, 'node/LICENSE': 'MIT\n' })
  const named = tree({ [`web/${marker}.js`]: '1\n' })
  const mapped = tree({ 'server/index.mjs.map': '{}\n' })
  const clean = tree({ 'server/index.mjs': 'export const who = 1\n', 'node/LICENSE': 'MIT\n' })
  try {
    for (const root of [dirty, named]) {
      const res = scan(root)
      assert.notEqual(res.status, 0, res.stdout)
      assert.match(res.stderr, /hygiene scan of the engine layer failed: \d+ hit\(s\)/)
    }
    // 엔진 층만의 경로 규칙(지도 파일)도 같은 검사다
    assert.notEqual(scan(mapped).status, 0)
    const ok = scan(clean)
    assert.equal(ok.status, 0, ok.stderr)
    assert.match(ok.stdout, /hygiene scan of the engine layer at .+ passed/)
    // 변수가 비면 추적 목록만으로 훑는다 - 표지는 걸리지 않는다
    assert.equal(scan(dirty, { NABLA_RELEASE_FORBIDDEN_STRINGS: '' }).status, 0)
    // 검사만 한다 - 굽기 손잡이와 함께 주거나 폴더가 없으면 거절한다
    for (const argv of [['--scan', clean, '--clone'], ['--scan'], ['--scan', path.join(clean, 'missing')]]) {
      const res = spawnSync(process.execPath, [path.join(DESKTOP, 'scripts', 'stage-engine.mjs'), ...argv], { encoding: 'utf8', windowsHide: true })
      assert.equal(res.status, 1, argv.join(' '))
    }
  } finally {
    for (const root of [dirty, named, mapped, clean]) fs.rmSync(root, { recursive: true, force: true })
  }
})
