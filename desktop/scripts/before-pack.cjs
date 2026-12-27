'use strict'
// electron-builder 의 beforePack 훅 — 두 층이 없으면 빌드를 멈춘다. electron-builder 는 extraResources 원본이 없어도
// 경고만 내고 설치 파일을 만든다(그러면 백엔드 없는 셸이 나간다). 씨앗(D147)은 stage-app 이 검사를 지난 뒤에만 쓰는 성공 표지
// (`.nabla-app.json`)와 매니페스트가 있어야 하고, 매니페스트의 해시가 파일과 맞아야 한다 — 실패한 스테이징 위에서 손으로
// `npx electron-builder` 를 쳐도 검사를 못 지난 씨앗이 실리지 않게. 제3자 고지 묶음(A2-40)도 요구한다 — 릴리스 draft 의 고지 빗장
// (`scripts/release.py` 의 `NOTICES`)이 설치본의 `resources/app/licenses/THIRD_PARTY_LICENSES.md` 를 찾는다.
//
// 채팅 엔진 층(D659, WS14 채팅 엔진 데스크톱 설계 §3.3 · §11)은 설정이 `staging/engine` 을 싣는 정체성(builder-config 의 shipsEngine — 시험판과,
// 엔진 빗장이 열린 릴리스판, D665)에서만 요구한다. electron-builder 가 실제로 쓰는 설정의 extraResources 로 판단하므로 손으로 준 설정에도 같이 걸린다. 그때는 씨앗처럼 포장
// 직전에 층의 파일마다 해시를 매니페스트에 다시 맞대고, 매니페스트를 고정 파일(`engine.json` · `runtime.json` 의 node)에 맞댄다(lib.mjs 의
// engineManifestProblems — stage-engine 과 같은 대조). 핀을 올린 뒤 stage-engine 을 다시 돌리지 않고 손으로 포장해도 낡은 엔진이 실리지 않게.
// 층의 상한(풀린 크기 · 파일 수)도 여기서 잰다. 다 지나면 설치 파일의 앱 묶음을 짓는 자리에 우리 것을 건다(app-archive.cjs, D875). 패키지 정체성에 싣는 층의 묶음(`nablaDesktop.engineLayer` — 셸이 믿는 유일한 값, R2 P2)도 잰다: 엔진을 싣는
// 설정이면 스테이징한 매니페스트 바이트의 sha256 이어야 하고, 싣지 않는 설정이면 null 이어야 한다.
const crypto = require('node:crypto')
const fs = require('node:fs')
const path = require('node:path')
const { pathToFileURL } = require('node:url')

const { useOwnArchive } = require('./app-archive.cjs')
const { ENGINE_RESOURCE } = require('./builder-config.cjs')

const REQUIRED = [
  ['staging', 'python', 'python.exe'],
  ['staging', 'python', 'python312.zip'],
  ['staging', 'python', 'code.pack'],
  ['staging', 'python', '.nabla-runtime.json'],
  ['staging', 'python', 'python312._pth'],
  ['staging', 'app', 'backend', 'main.py'],
  ['staging', 'app', 'code.pack'],
  ['staging', 'app', 'frontend', 'dist', 'index.html'],
  ['staging', 'app', 'pyproject.toml'],
  ['staging', 'app', '.nabla-app.json'],
  ['staging', 'app', 'seed', 'seed-manifest.json'],
  ['staging', 'app', 'licenses', 'THIRD_PARTY_LICENSES.md'],
]

// 엔진 층의 필수 파일 — 매니페스트, 엔진을 돌리는 node, `node.exe server\apps\server\dist\bin.mjs serve` 의 진입점. 층은 서버만
// 싣는다 - 엔진 웹은 화면 묶음(`frontend/dist`)이 굽는다(D685 M3)
const ENGINE_REQUIRED = [
  ['staging', 'engine', '.nabla-engine.json'],
  ['staging', 'engine', 'node', 'node.exe'],
  ['staging', 'engine', 'server', 'apps', 'server', 'dist', 'bin.mjs'],
]

// 엔진 층의 상한(설계 §11) — 풀린 크기 500 MB · 파일 4,000 개(매니페스트까지 센다). 설치 · 업데이트 시간은 크기보다 파일 수를 따르므로 넘으면 포장을
// 멈추고, 사람이 줄일 거리(transcribe-cpp 의 Vulkan 꾸러미 · `@cursor/sdk` · 엔진 웹을 파일 하나로 내는 포크 패치)를 고른다. 2026-11-17 의 층은
// 2,749 개 · 410 MB 다.
const ENGINE_LIMITS = Object.freeze({ files: 4000, bytes: 500 * 1000 * 1000 })

// 데스크톱 폴더(`root`) 아래 REQUIRED(엔진을 싣는 설정이면 ENGINE_REQUIRED 까지) 가운데 없는 것의 절대 경로
function missingStaged(root, { engine = false } = {}) {
  return [...REQUIRED, ...(engine ? ENGINE_REQUIRED : [])].map((parts) => path.join(root, ...parts)).filter((p) => !fs.existsSync(p))
}

// 설정이 스테이징한 엔진 층을 싣는가 — electron-builder 가 합친 설정(packager.config)의 extraResources 에서 본다. 손으로 쓴 설정이 같은 폴더를
// 다른 철자(`./staging/engine/`, `staging\engine`)로 적어도 엔진 검사가 꺼지지 않게 철자를 고르게 한 뒤 맞댄다.
function packsEngine(config) {
  const resources = config ? config.extraResources : undefined
  const spelled = (from) => path.posix.normalize(String(from).replace(/\\/g, '/')).replace(/^\.\//, '').replace(/\/+$/, '')
  return [].concat(resources || []).some((entry) => Boolean(entry) && typeof entry === 'object' && spelled(entry.from) === ENGINE_RESOURCE.from)
}

// 매니페스트에 없는 파일 · 해시가 다른 파일 · 빠진 파일 목록
function seedProblems(seed) {
  const manifest = JSON.parse(fs.readFileSync(path.join(seed, 'seed-manifest.json'), 'utf8'))
  const problems = []
  const listed = new Set(Object.keys(manifest.files || {}))
  for (const [rel, want] of Object.entries(manifest.files || {})) {
    const file = path.join(seed, ...rel.split('/'))
    if (!fs.existsSync(file)) { problems.push(`missing: ${rel}`); continue }
    const got = crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex')
    if (got !== want) problems.push(`changed since staging: ${rel}`)
  }
  const walk = (dir) => fs.readdirSync(dir, { withFileTypes: true }).flatMap((e) =>
    e.isDirectory() ? walk(path.join(dir, e.name)) : [path.relative(seed, path.join(dir, e.name)).split(path.sep).join('/')])
  for (const rel of walk(seed)) if (rel !== 'seed-manifest.json' && !listed.has(rel)) problems.push(`not in the manifest: ${rel}`)
  return problems
}

// 시험 정체성 빌드(`build.mjs --flavor test --engine-local ... --engine-base-path ...`)가 beforePack 에 넘기는 스테이징 입력.
// 릴리스 정체성에서는 이 변수가 설정되어 있으면 fail-closed 로 거절한다.
const ENGINE_LOCAL_ENV = 'NABLA_ENGINE_LOCAL'
const ENGINE_BASE_PATH_ENV = 'NABLA_ENGINE_BASE_PATH'

// 엔진 층의 대조는 스테이징 스크립트와 같은 함수(lib.mjs, ES 모듈)로 한다 — 훅은 비동기라 그때 불러온다
function engineLib() {
  return import(pathToFileURL(path.join(__dirname, 'lib.mjs')).href)
}

// build.mjs 가 시험판에만 전달하는 로컬 엔진 경로 · base path 를 읽는다. 릴리스판이나 알 수 없는 정체성은 변수가 빈 값이어도 존재 자체를 거절한다.
function engineLayerOptions(config, env = process.env) {
  const hasLocal = Object.prototype.hasOwnProperty.call(env, ENGINE_LOCAL_ENV) && env[ENGINE_LOCAL_ENV] !== undefined
  const hasBase = Object.prototype.hasOwnProperty.call(env, ENGINE_BASE_PATH_ENV) && env[ENGINE_BASE_PATH_ENV] !== undefined
  if (!hasLocal && !hasBase) return { localDir: null, basePath: '' }
  const meta = config && config.extraMetadata && config.extraMetadata.nablaDesktop
  const flavor = (meta && typeof meta.flavor === 'string' ? meta.flavor : env.NABLA_DESKTOP_FLAVOR) || ''
  if (flavor !== 'test') {
    throw new Error(`engine staging overrides (${ENGINE_LOCAL_ENV} / ${ENGINE_BASE_PATH_ENV}) are only allowed for the test identity, not ${JSON.stringify(flavor || 'unknown')}`)
  }
  const rawLocal = typeof env[ENGINE_LOCAL_ENV] === 'string' ? env[ENGINE_LOCAL_ENV].trim() : ''
  const rawBase = typeof env[ENGINE_BASE_PATH_ENV] === 'string' ? env[ENGINE_BASE_PATH_ENV].trim() : ''
  return {
    localDir: rawLocal ? path.resolve(rawLocal) : null,
    basePath: rawBase,
  }
}

// 데스크톱 폴더(`root`)의 `staging/engine` 이 고정 파일(또는 시험판의 로컬 엔진 핀 · base path)과 매니페스트에 맞는가 — 어긋난 것 목록(비면 통과). 고정 파일의 꼴이 틀리면 던진다.
async function engineLayerProblems(root, { localDir = null, basePath = '' } = {}) {
  const lib = await engineLib()
  const layer = path.join(root, 'staging', 'engine')
  const basePin = lib.checkEnginePin(lib.readJson(path.join(root, 'engine.json')))
  const pin = localDir ? lib.resolveLocalEnginePin(localDir, basePin) : basePin
  const normBase = lib.normalizeEngineBasePath(basePath)
  const node = lib.checkNodeSpec(lib.readJson(path.join(root, 'runtime.json')).node)
  let manifest = null
  try {
    manifest = lib.readJson(path.join(layer, lib.ENGINE_MANIFEST))
  } catch {
    // 못 읽은 매니페스트는 engineManifestProblems 가 그 까닭으로 적는다
  }
  return lib.engineManifestProblems({ manifest, pin, node, key: lib.engineKey(pin, node, normBase), files: lib.hashTree(layer) })
}

// 설정이 패키지 정체성에 싣는 층의 묶음이 실제로 싣는(또는 싣지 않는) 층과 맞는가 — 어긋난 것 목록(lib.mjs 의 engineBindingProblems). 칸이 없으면 묶음이
// 없는 것이다 — 엔진을 싣지 않는 설정도 null 을 적어야 한다(손으로 쓴 설정이 묶음을 빠뜨리지 않게).
async function engineBindingCheck(root, config, { engine }) {
  const lib = await engineLib()
  const meta = config && config.extraMetadata && config.extraMetadata.nablaDesktop
  const binding = meta && Object.prototype.hasOwnProperty.call(meta, 'engineLayer') ? meta.engineLayer : 'missing'
  let manifestBytes = null
  try {
    manifestBytes = fs.readFileSync(path.join(root, 'staging', 'engine', lib.ENGINE_MANIFEST))
  } catch {
    // 못 읽은 매니페스트는 engineBindingProblems 가 그 까닭으로 적는다
  }
  return lib.engineBindingProblems({ binding, manifestBytes, ships: engine })
}

// 파일 수 · 바이트가 상한을 넘는가 — 넘은 것 목록
function limitProblems(totals, limits = ENGINE_LIMITS) {
  const problems = []
  if (totals.files > limits.files) problems.push(`the engine layer has ${totals.files} files, more than the limit of ${limits.files}`)
  if (totals.bytes > limits.bytes) problems.push(`the engine layer has ${totals.bytes} bytes, more than the limit of ${limits.bytes}`)
  return problems
}

// `staging/engine` 아래 모든 파일(매니페스트 포함)을 세어 상한과 맞댄다. 링크가 있으면 lib.mjs 의 walk 가 멈춘다(설치 파일이 링크를 싣지 못한다).
async function engineLimitProblems(root, limits = ENGINE_LIMITS) {
  const lib = await engineLib()
  const totals = { files: 0, bytes: 0 }
  for (const file of lib.walk(path.join(root, 'staging', 'engine'))) {
    totals.files += 1
    totals.bytes += fs.statSync(file).size
  }
  return limitProblems(totals, limits)
}

exports.default = async function beforePack(context) {
  const root = path.resolve(__dirname, '..')
  const config = context && context.packager ? context.packager.config : undefined
  const engine = packsEngine(config)
  const missing = missingStaged(root, { engine })
  if (missing.length) {
    const stages = engine ? 'stage:runtime, stage-engine.mjs and stage:app' : 'stage:runtime and stage:app'
    throw new Error(`desktop staging is incomplete — run ${stages} first. Missing:\n  ${missing.join('\n  ')}`)
  }
  const { verifyBytecode } = await import('./bytecode.mjs')
  for (const [layer, marker] of [['python', '.nabla-runtime.json'], ['app', '.nabla-app.json']]) {
    const dir = path.join(root, 'staging', layer)
    verifyBytecode(dir, JSON.parse(fs.readFileSync(path.join(dir, marker), 'utf8')).bytecode)
  }
  const problems = seedProblems(path.join(root, 'staging', 'app', 'seed'))
  if (problems.length) {
    throw new Error(`the staged seed does not match its manifest — run stage:app again:\n  ${problems.slice(0, 20).join('\n  ')}`)
  }
  if (engine) {
    const layerOpts = engineLayerOptions(config)
    const stale = await engineLayerProblems(root, layerOpts)
    if (stale.length) {
      throw new Error(`the staged engine layer does not match its manifest and the pins — run stage-engine.mjs again:\n  ${stale.slice(0, 20).join('\n  ')}`)
    }
    const over = await engineLimitProblems(root)
    if (over.length) throw new Error(`the staged engine layer is over its limits (WS14 design section 11):\n  ${over.join('\n  ')}`)
  }
  const unbound = await engineBindingCheck(root, config, { engine })
  if (unbound.length) {
    throw new Error(`the package identity does not pin the engine layer it carries (nablaDesktop.engineLayer), so build through builder-config:\n  ${unbound.join('\n  ')}`)
  }
  useOwnArchive()                      // 검사를 지난 층을 우리 배치로 묶는다(D875)
}

exports.seedProblems = seedProblems
exports.missingStaged = missingStaged
exports.packsEngine = packsEngine
exports.engineLayerOptions = engineLayerOptions
exports.engineLayerProblems = engineLayerProblems
exports.engineLimitProblems = engineLimitProblems
exports.engineBindingCheck = engineBindingCheck
exports.limitProblems = limitProblems
exports.REQUIRED = REQUIRED
exports.ENGINE_REQUIRED = ENGINE_REQUIRED
exports.ENGINE_LIMITS = ENGINE_LIMITS
exports.ENGINE_LOCAL_ENV = ENGINE_LOCAL_ENV
exports.ENGINE_BASE_PATH_ENV = ENGINE_BASE_PATH_ENV
