// 설치 파일 하나 굽기 — 런타임 층 → 엔진 층(엔진을 싣는 정체성) → 앱 층 → electron-builder(D145 · D659). 이 기계에서는 시험 정체성만 굽는다.
//
//   node scripts/build.mjs --flavor test [--version 0.0.1401] [--engine-fork <채팅 엔진 포크>] [--engine-work <폴더>] [--engine-pnpm <pnpm>]
//   node scripts/build.mjs --flavor release      # release.yml 의 후보 잡만(GitHub Actions 러너)
//
// 실제 정체성(release)은 러너에서만 굽는다(S18) — 이 기계에서 구우면 깔린 설치본과 GUID 를 나눠 서로를 지우고(마스터 플랜 §2.4), 판 손잡이
// (`--version` · `--seed-overlay`)는 시험용이라 릴리스에는 받지 않는다. env 검사는 실수를 막는 것이지 보안 경계가 아니다.
//
// 무엇이 어느 트리에서 오나. 앱 층(backend · 화면 · 씨앗)과 런타임 층의 잠금은 HEAD 커밋(git archive · git show)에서 온다.
// 셸(desktop/src · package.json · 설정)은 electron-builder 가 desktop/ 에서 그대로 싣는다 — 그래서 HEAD 로만 굽고, 셸 쪽에
// 커밋하지 않은 변경(무시된 파일 포함)이 있으면 굽지 않는다. 그래야 설치 파일이 커밋 하나로 다시 만들어진다.
//
// `--version` 은 스테이징 사본과 electron-builder 의 extraMetadata 에만 박힌다(stage-app 참고). 없으면 그 커밋의 pyproject 판을
// 쓴다 — 셸(`app.getVersion()`)과 백엔드(`/health`)가 같은 판을 말해야 업데이터가 맞게 비교한다.
//
// 채팅 엔진 층(D659, WS14 채팅 엔진 데스크톱 설계 §3 · §9 · §11). 엔진을 싣는 정체성(builder-config 의 shipsEngine — 지금은 시험판)은 런타임 층 다음에
// stage-engine 을 불러 `staging/engine` 을 `desktop/engine.json` 의 커밋에 맞춘다. 키가 같으면 다시 굽지 않고 매니페스트 · 위생만 다시 잰다 — 처음
// 굽거나 핀이 바뀌었을 때만 포크가 필요하다(`--engine-fork`, 미리 `node scripts/stage-engine.mjs --fork …` 로 구워 두어도 된다. `--engine-work` ·
// `--engine-pnpm` 은 stage-engine 의 `--work` · `--pnpm`). 앱 층이 그 뒤인 것은 앱 층의 고지 묶음이 스테이징한 엔진 층을 읽기 때문이다(설계 §10).
// 포장 뒤에는 설치본의 `resources\engine` 을 스테이징과 맞대고(파일 목록 · 크기) 파일마다 sha256 을 매니페스트 · 핀과 맞댄다 — 핀이 같으면 같은 바이트가
// 실려야 업데이트의 차등 다운로드가 이 층을 건너뛴다(설계 §9). 엔진 층만의 위생 규칙(`release-hygiene.json` 의 `engine_forbidden_paths`)도 그 층에 건다.
// 릴리스판(S5 · WS14-R, D665)은 builder-config 의 engineGate 가 열릴 때만 엔진을 싣는다 — 공개 엔진 저장소가 정해지고(`engine.json`) 고지 목록의
// 엔진 꾸러미마다 주인의 결정이 적힌 뒤(주인의 결정 기록 - D666 은 법률 검토가 아니다)다. 그때 층은 release.yml 의 engine 잡이 `stage-engine --clone` 으로 따로 굽고 후보 잡이 받아 둔
// `staging/engine` 이다 — 여기서는 키 대조와 위생만 다시 잰다. 그래서 릴리스판은 엔진 손잡이(`--engine-*`)를 받지 않는다. 빗장이 닫혀 있으면 오늘처럼
// 엔진 없이 굽고 그 까닭을 찍는다. 고지 묶음의 `--strict` 빗장(stage-app)은 그대로다.
import fs from 'node:fs'
import { createRequire } from 'node:module'
import path from 'node:path'

import {
  DESKTOP, ENGINE_MANIFEST, REPO, STAGING, asciiLower, capture, checkEnginePin, checkNodeSpec, checkVersion, compareTrees, engineBindingProblems,
  engineKey, engineManifestProblems, hashTree, hygieneRules, hygieneScan, normalizeEngineBasePath, parseArgs, privateSkillMentions, readJson, resolveLocalEnginePin, run, walk,
} from './lib.mjs'
import { checkInstaller } from './installer-check.mjs'

const require = createRequire(import.meta.url)

// 작업 트리에서 읽혀 설치본을 정하는 것 — 셸(electron-builder 가 desktop/ 에서 그대로 싣는다)과 층을 고정하는 파일(런타임 · 엔진 층의 핀).
// 고지 목록(`notice-texts/manifest.json`)은 릴리스판의 엔진 빗장(builder-config 의 engineGate)이 읽으므로 같이 든다.
const SHELL_PATHS = ['desktop/src', 'desktop/assets', 'desktop/scripts', 'desktop/package.json', 'desktop/package-lock.json',
  'desktop/electron-builder.cjs', 'desktop/flavors.json', 'desktop/runtime.json', 'desktop/release-hygiene.json', 'desktop/engine.json',
  'desktop/notice-texts/manifest.json']

// 엔진 층 손잡이 — build 의 이름 → stage-engine 의 이름
const ENGINE_OPTIONS = { 'engine-fork': 'fork', 'engine-work': 'work', 'engine-pnpm': 'pnpm' }
// 모노레포 로컬 런타임 스테이징 및 base-path(D685 M2) — ENGINE_OPTIONS 계약을 유지하며 확장한다
const ALL_ENGINE_OPTIONS = { ...ENGINE_OPTIONS, 'engine-local': 'local', 'engine-base-path': 'base-path' }

function pyprojectVersion(file) {
  const text = fs.readFileSync(file, 'utf8')
  const m = text.slice(text.indexOf('[project]')).match(/^version = "([^"]+)"$/m)
  if (!m) throw new Error(`no [project].version in ${file}`)
  return m[1]
}

// 설정 키(runAsNode …)를 fuse 번호(FuseV1Options.RunAsNode …)로 옮겨 실행 파일의 fuse wire 와 대조한다. 어긋난 것 목록.
// wire 의 칸은 ASCII '0'(끔) · '1'(켬)이다 — @electron/fuses 1.8 은 그 상수(FuseState)를 패키지 밖으로 내놓지 않는다.
const FUSE_OFF = '0'.charCodeAt(0)
const FUSE_ON = '1'.charCodeAt(0)

async function fuseProblems(exe, wanted) {
  const { getCurrentFuseWire, FuseV1Options } = require('@electron/fuses')
  const wire = await getCurrentFuseWire(exe)
  const wrong = []
  for (const [key, on] of Object.entries(wanted)) {
    const option = FuseV1Options[key.charAt(0).toUpperCase() + key.slice(1)]
    if (option === undefined) {
      wrong.push(`${key}: no such fuse`)
      continue
    }
    const want = on ? FUSE_ON : FUSE_OFF
    if (wire[option] !== want) wrong.push(`${key}: ${String.fromCharCode(wire[option])} (want ${String.fromCharCode(want)})`)
  }
  return wrong
}

function requireCleanShell() {
  const dirty = capture('git', ['status', '--porcelain', '--ignored', '--untracked-files=all', '--', ...SHELL_PATHS], { cwd: REPO }).trim()
  if (dirty) {
    throw new Error(`the shell is packed from desktop/ as it is on disk — commit or remove these first:\n${dirty}`)
  }
}

// stage-engine 에 넘길 인자 — 값이 없는 손잡이는 거절한다
function engineArgs(args) {
  const out = []
  for (const [mine, theirs] of Object.entries(ALL_ENGINE_OPTIONS)) {
    if (args[mine] === undefined) continue
    if (typeof args[mine] !== 'string') throw new Error(`--${mine} needs a value`)
    const val = mine === 'engine-base-path' ? normalizeEngineBasePath(args[mine]) : path.resolve(args[mine])
    if (mine === 'engine-base-path' && !val) continue
    out.push(`--${theirs}`, val)
  }
  return out
}

// 설치본의 엔진 층이 고정한 굽기의 바이트 그대로인가 — 매니페스트를 고정 파일(또는 --engine-local 유효 핀)과 맞대고 파일마다 sha256 을 다시 잰다
function packagedEngineProblems(layer, { localDir = null, basePath = '' } = {}) {
  const basePin = checkEnginePin(readJson(path.join(DESKTOP, 'engine.json')))
  const pin = localDir ? resolveLocalEnginePin(localDir, basePin) : basePin
  const node = checkNodeSpec(readJson(path.join(DESKTOP, 'runtime.json')).node)
  let manifest = null
  try {
    manifest = readJson(path.join(layer, ENGINE_MANIFEST))
  } catch {
    // 못 읽은 매니페스트는 engineManifestProblems 가 그 까닭으로 적는다
  }
  return engineManifestProblems({ manifest, pin, node, key: engineKey(pin, node, basePath), files: hashTree(layer) })
}

// 설치본의 패키지 정체성(app.asar 안의 package.json)이 그 설치본의 엔진 층을 묶는가(R2 P2) — 셸이 믿는 값은 이것뿐이다. 엔진을 싣지 않는 정체성은 null 이어야 한다
function packagedBindingProblems(unpacked, engine) {
  const asar = require('@electron/asar')
  let meta = null
  try {
    meta = JSON.parse(asar.extractFile(path.join(unpacked, 'resources', 'app.asar'), 'package.json').toString('utf8')).nablaDesktop
  } catch (err) {
    return [`the packaged package.json could not be read: ${err.message}`]
  }
  const binding = meta && Object.prototype.hasOwnProperty.call(meta, 'engineLayer') ? meta.engineLayer : 'missing'
  let manifestBytes = null
  try {
    manifestBytes = fs.readFileSync(path.join(unpacked, 'resources', 'engine', ENGINE_MANIFEST))
  } catch {
    // 못 읽은 매니페스트는 engineBindingProblems 가 그 까닭으로 적는다
  }
  return engineBindingProblems({ binding, manifestBytes, ships: engine })
}

function treeTotals(root) {
  const totals = { files: 0, bytes: 0 }
  for (const file of walk(root)) {
    totals.files += 1
    totals.bytes += fs.statSync(file).size
  }
  return totals
}

async function main() {
  const args = parseArgs(process.argv.slice(2), { flavor: 'test' }, ['flavor', 'version', 'seed-overlay', ...Object.keys(ALL_ENGINE_OPTIONS)])
  checkVersion(args.version)
  if (args.flavor === 'release') {
    if (process.env.GITHUB_ACTIONS !== 'true') throw new Error('the release identity is built only by release.yml on a CI runner')
    if (args.version !== undefined || args['seed-overlay'] !== undefined) {
      throw new Error('--version and --seed-overlay are test knobs; a release takes its version from pyproject.toml')
    }
  } else if (args.flavor !== 'test') {
    throw new Error(`unknown flavor: ${args.flavor}`)
  }
  const { configFor, engineGate } = require('./builder-config.cjs')
  const gate = engineGate(args.flavor)
  const engine = gate.ships
  const knobs = Object.keys(ALL_ENGINE_OPTIONS).some((name) => args[name] !== undefined)
  if (!engine && knobs) {
    throw new Error(`the ${args.flavor} identity does not carry the chat engine yet (WS14 design section 15, items 4 and 5): ${gate.reasons.join('; ')}`)
  }
  if (args.flavor === 'release' && knobs) {
    throw new Error('the release identity takes its engine layer from the engine job of release.yml (stage-engine --clone), not from --engine-*')
  }
  if (args.flavor === 'release' && (process.env.NABLA_ENGINE_LOCAL !== undefined || process.env.NABLA_ENGINE_BASE_PATH !== undefined)) {
    throw new Error('the release identity refuses NABLA_ENGINE_LOCAL and NABLA_ENGINE_BASE_PATH overrides')
  }
  if (!engine) console.log(`the ${args.flavor} installer carries no chat engine: ${gate.reasons.join('; ')}`)
  process.env.NABLA_DESKTOP_FLAVOR = args.flavor
  // Validate --engine-* arguments up front and compute the effective local dir / base path once
  // so stage-engine, electron-builder's beforePack hook, and post-pack verification all agree.
  const stagedEngineArgs = engine ? engineArgs(args) : []
  const localDir = typeof args['engine-local'] === 'string' ? path.resolve(args['engine-local']) : null
  const basePath = typeof args['engine-base-path'] === 'string' ? normalizeEngineBasePath(args['engine-base-path']) : ''
  requireCleanShell()
  const sha = capture('git', ['rev-parse', '--verify', 'HEAD^{commit}'], { cwd: REPO }).trim()

  run(process.execPath, [path.join(DESKTOP, 'scripts', 'stage-runtime.mjs'), '--ref', sha])
  if (engine && args.flavor === 'release' && !fs.existsSync(path.join(STAGING, 'engine', ENGINE_MANIFEST))) {
    throw new Error('the release identity carries the chat engine (its gate is open), but no engine layer was staged: the engine job of release.yml bakes it')
  }
  if (engine) run(process.execPath, [path.join(DESKTOP, 'scripts', 'stage-engine.mjs'), ...engineArgs(args)])
  const appArgs = ['--ref', sha, ...(args.version ? ['--version', args.version] : []),
    ...(args['seed-overlay'] ? ['--seed-overlay', path.resolve(args['seed-overlay'])] : [])]
  run(process.execPath, [path.join(DESKTOP, 'scripts', 'stage-app.mjs'), ...appArgs])

  const version = args.version || pyprojectVersion(path.join(STAGING, 'app', 'pyproject.toml'))
  const output = path.join(DESKTOP, configFor(args.flavor).directories.output)

  if (args.flavor === 'test' && localDir) process.env.NABLA_ENGINE_LOCAL = localDir
  else delete process.env.NABLA_ENGINE_LOCAL
  if (args.flavor === 'test' && basePath) process.env.NABLA_ENGINE_BASE_PATH = basePath
  else delete process.env.NABLA_ENGINE_BASE_PATH
  void stagedEngineArgs

  // 설정은 electron-builder 가 desktop/electron-builder.cjs 에서 스스로 읽는다(같은 정체성). 여기서는 판만 위에 얹는다.
  const builder = require('electron-builder')
  const artifacts = await builder.build({
    projectDir: DESKTOP,
    targets: builder.Platform.WINDOWS.createTarget(['nsis'], builder.Arch.x64),
    config: { extraMetadata: { version } },
    publish: 'never',
  })

  // 검사에 걸린 설치 파일은 남기지 않는다 — 실수로 올리거나 시험에 쓰지 않게.
  const discard = (message) => {
    for (const file of artifacts) fs.rmSync(file, { force: true })
    throw new Error(`${message} (the installer was deleted)`)
  }

  // 스테이징한 층이 설치 파일 안으로 빠짐없이 들어갔는가.
  const unpacked = path.join(output, 'win-unpacked')
  const locales = path.join(unpacked, 'locales')
  const entries = fs.existsSync(locales) ? fs.readdirSync(locales, { withFileTypes: true }) : []
  if (entries.length !== 2 || !entries.every((e) => e.isFile() && ['en-US.pak', 'ko.pak'].includes(e.name))) {
    discard(`unexpected Chromium locales: ${entries.map((e) => e.name).join(', ')}`)
  }
  for (const layer of ['python', 'app', ...(engine ? ['engine'] : [])]) {
    const diffs = compareTrees(path.join(STAGING, layer), path.join(unpacked, 'resources', layer))
    if (diffs.length) {
      for (const d of diffs.slice(0, 30)) console.error(`  ${d}`)
      discard(`the ${layer} layer in the package differs from staging (${diffs.length} difference(s))`)
    }
  }

  // 엔진 층은 바이트까지 — 핀이 같은 굽기의 바이트 그대로여야 차등 다운로드가 이 층을 건너뛴다. 엔진을 싣지 않는 정체성에는 층이 없어야 한다.
  const packagedEngine = path.join(unpacked, 'resources', 'engine')
  if (engine) {
    const problems = packagedEngineProblems(packagedEngine, { localDir, basePath })
    if (problems.length) {
      for (const p of problems.slice(0, 30)) console.error(`  ${p}`)
      discard(`the engine layer in the package is not the pinned bake (${problems.length} problem(s))`)
    }
  } else if (fs.existsSync(packagedEngine)) {
    discard(`the ${args.flavor} identity must not carry the chat engine layer`)
  }
  const unbound = packagedBindingProblems(unpacked, engine)
  if (unbound.length) discard(`the packaged identity does not pin its engine layer: ${unbound.join('; ')}`)

  // 릴리스판의 fuses 가 실행 파일에 실제로 박혔는가(S18) — 설정의 글자만으로는 적용이 빠져도 모른다
  const config = configFor(args.flavor)
  if (config.electronFuses) {
    const wrong = await fuseProblems(path.join(unpacked, `${config.productName}.exe`), config.electronFuses)
    if (wrong.length) discard(`the Electron fuses are not what the build asked for: ${wrong.join('; ')}`)
  }

  // 압축 전 트리 전체에 위생 검사 — 설치 파일(.exe)은 LZMA 7z 탑재물이라 바이트 검사가 닿지 않는다.
  const hygiene = hygieneRules()
  const privateSkills = readJson(path.join(STAGING, '.nabla-private-skills.json'))
  if (privateSkills.commit !== sha || !Array.isArray(privateSkills.names) || !privateSkills.names.every((name) => typeof name === 'string')) {
    discard('the private skill check does not match the staged commit')
  }
  const hits = hygieneScan(unpacked, {
    forbiddenPaths: hygiene.forbidden_paths,
    forbiddenStrings: hygiene.forbidden_strings,
    privateSkillNames: privateSkills.names,
  })
  // 엔진 층만의 경로 규칙은 그 층에만 건다 — 다른 층에는 그 이름이 정상으로 있을 수 있다
  if (engine) {
    for (const hit of hygieneScan(packagedEngine, { forbiddenPaths: hygiene.engine_forbidden_paths, forbiddenStrings: [] })) {
      hits.push({ file: path.join('resources', 'engine', hit.file), why: `${hit.why} (engine layer rule)` })
    }
  }
  if (hits.length) {
    for (const h of hits.slice(0, 50)) console.error(`  ${h.file}: ${h.why}`)
    discard(`hygiene scan of win-unpacked failed: ${hits.length} hit(s)`)
  }
  // 피드 파일도 — 릴리스에 그대로 올라간다(설치본 안의 app-update.yml 은 win-unpacked 검사에 들었다)
  const feed = path.join(output, 'latest.yml')
  if (fs.existsSync(feed)) {
    const lower = asciiLower(fs.readFileSync(feed))
    const bad = [...hygiene.forbidden_strings.filter((s) => lower.includes(asciiLower(Buffer.from(s, 'utf8')))),
      ...privateSkillMentions(lower.toString('utf8'), privateSkills.names)]
    if (bad.length) discard(`latest.yml contains ${bad.map((s) => JSON.stringify(s)).join(', ')}`)
  }
  // 위의 검사는 모두 win-unpacked 를 봤다. 설치 파일이 그 폴더를 그대로 되살리는가 - 설치 프로그램처럼 풀고 마무리해 맞댄다(D875)
  const installer = artifacts.find((file) => file.endsWith('.exe'))
  try {
    const { unpackMs, finishMs, notes } = await checkInstaller({ installer, unpacked, flavor: readJson(path.join(DESKTOP, 'flavors.json'))[args.flavor], version,
      compiledOnly: hygiene.compiled_only, work: path.join(output, '.opened') })
    console.log(`the installer installs win-unpacked byte for byte: unpacked in ${(unpackMs / 1000).toFixed(1)} s, finished in ${(finishMs / 1000).toFixed(1)} s`)
    for (const note of notes) console.log(`  ${note}`)
  } catch (err) {
    discard(err.message)
  }
  for (const file of artifacts) {
    if (fs.existsSync(file)) console.log(`${path.relative(DESKTOP, file)}  ${fs.statSync(file).size} bytes`)
  }
  const whole = treeTotals(unpacked)
  console.log(`win-unpacked: ${whole.files} files, ${whole.bytes} bytes`)
  if (engine) {
    const layer = treeTotals(packagedEngine)
    const { version: engineVersion, key } = readJson(path.join(packagedEngine, ENGINE_MANIFEST))
    console.log(`resources/engine: ${layer.files} files, ${layer.bytes} bytes, ${engineVersion} (key ${key}), byte for byte the staged layer`)
  }
  console.log(`built ${args.flavor} ${version} from ${sha.slice(0, 12)}`)
}

main().catch((err) => {
  console.error(err.stack || err.message || err)
  process.exit(1)
})
