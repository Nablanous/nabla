// 앱 층 — 커밋된 트리(`git archive`)에서 허용 목록만 `staging/app` 에 모으고 화면을 빌드한다(D145).
//
// 작업 트리를 읽지 않는다. 이 기계의 레포 루트는 곧 라이브 데이터 뿌리라 `.env` · `.cli-home`(자격증명 사본) · `runs/` 가
// 섞여 있다 — 커밋된 것만 실리게 아카이브에서 시작한다. 그래서 고친 것을 설치본에서 보려면 먼저 커밋해야 한다.
//
// `--version X` 는 스테이징 사본에만 판을 박는다(pyproject → 백엔드 `/health`, frontend/package.json → 화면 번들).
// 작업 트리의 판 자리는 건드리지 않으므로 한 HEAD 에서 N 과 N+1 을 굽고 아무것도 커밋하지 않는다.
//
// 씨앗(D147): 아카이브한 트리의 `scripts/build_seed.py` 가 허용 목록 · 위생 검사를 지난 `registry/` 만 `seed/` 에 굽는다 — 출하 스쿼드는
// 없으므로 씨앗에도 앱 층에도 `structures/` 가 없다(첫 실행의 Build 는 비어 있다). 동봉 런타임(stage-runtime 이 먼저 깔았다)으로 돌려
// 실리는 코드와 의존성으로 검증한다. `--seed-overlay <폴더>` 는 시험 손잡이다(문서를 얹고 `.remove` 로 뺀다 — 한 HEAD 에서 N 과 N+1 씨앗).
// 앱 층은 `release-hygiene.json` 의 `app_layer` 를 그대로 복사하고 없는 경로는 실패로 멈춘다(조용히 건너뛰지 않는다). `optional_app_layer`
// (Del 의 `agents`)는 아카이브한 트리에 없을 때만 건너뛰고 그 이름을 찍는다(lib.mjs 의 stageAppLayer).
//
// 제3자 고지(A2-40): 아카이브한 트리의 `scripts/build_third_party_bundle.py` 가 동봉 런타임 · 화면 묶음 · 셸에 실리는 의존성의 고지를
// `licenses/` 에 모은다(`scripts/release.py` 의 고지 빗장이 찾는 `resources/app/licenses/THIRD_PARTY_LICENSES.md`). 위생 검사는 그 폴더도 덮는다.
// 꾸러미가 싣지 않는 글은 아카이브한 트리의 `desktop/notice-texts/` 가 주고, 동봉 런타임의 CPython 층과 electron-builder 가 짓는 설치 파일 층
// (NSIS 스텁 · 플러그인 · elevate.exe)도 그 폴더의 목록과 맞댄다. 설치 파일 안은 여기서 볼 수 없어 electron-builder 판과 NSIS 묶음 고정값으로 덮는다.
// 채팅 엔진 층(D659)은 stage-engine 이 굽고 검증한 `staging/engine` 을 넘긴다 — 묶음의 「Chat engine」 부분(T3 Code 의 MIT 고지, Node 의 LICENSE,
// 엔진의 서버 묶음 · 런타임 꾸러미)이 D648 1 이 엔진을 묶는 날 넣으라고 한 산출물 단위 고지다. 엔진을 싣는 굽기는 stage-engine 을 이 스크립트보다
// 먼저 불러야 한다 — 층이 없으면 엔진을 싣지 않는 굽기(지금의 릴리스판)로 보고 묶음에 엔진 부분을 두지 않는다.
//
// 조합(D663 OSS-C): nabla-dev 에서 굽는 앱 층은 공개판 + nabla-pro 겹침 트리와 같아야 한다 - 성공 표지를 쓰기 전에 checkComposition 이 잰다.
//
// 화면 묶음에는 Chat 의 네이티브 런타임(엔진 웹 `runtime/apps/web` 의 소스, D685 M3)이 함께 구워진다 - 그래서 화면을 빌드하기 전에 그 꾸러미를
// 포크의 잠금 그대로 깐다(installRuntimeWeb). PATH 에 포크의 packageManager 판 pnpm 이 있어야 한다. 그 빌드는 런타임의 고지 목록
// (`third-party-licenses.json`)을 곁에 쓴다 - 엔진 층은 서버만 싣는다. 스테이징한 묶음은 미리 압축하고(lib.mjs 의 precompressBundle, 크기 표
// `PRECOMPRESS_META` 를 곁에 쓴다) 그 바이트를 재명명 검사(D224) · 지킨 파일 검사(D666 의 Liberation Sans 1.07.4, checkBundle)와 위생 검사로 잰다.
// 셋 다 `.br` 을 푼 글로 읽는다.
// Windows 판은 문서 미리보기의 한중일 글꼴 다섯을 싣지 않고(lib.mjs 의 dropPreviewFonts), 압축을 동봉 파이썬으로 한다 - 설치할 때 그 PC 가 같은 코드로 다시 한다(D875).
//
// 맥판(D832)은 `mac/build.mjs` 가 `--target darwin --host-python <파이썬>` 으로 부른다. 맥에 실릴 파이썬은 짓는 기계에서 돌지 않으므로, 같은 판에 같은 잠금을 깐 그 기계의
// 파이썬이 씨앗 · 고지 · 바이트코드를 짓는다. 둘을 주지 않으면 Windows 판이고 하는 일은 그대로다.
import { spawnSync } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'

import {
  DESKTOP, ENGINE_MANIFEST, REPO, RUNTIME_WEB_INSTALL, STAGING, capture, checkVersion, commandLine, copy, findNpm, findPnpm, hygieneRules, hygieneScan, parseArgs,
  dropPreviewFonts, matchesUvVersion, precompressBundle, readJson, run, stageAppLayer, tarBin,
} from './lib.mjs'

import { bytecodeFiles, checkPacks, compileLayer, packLayer } from './bytecode.mjs'

const HYGIENE = hygieneRules()
// stage-runtime.mjs 가 동봉 런타임에 깔 목록을 뽑는 인자 · 고정한 uv 판과 같다(`tests/governance/test_desktop_unit.py` 가 둘을 맞댄다)
const EXPORT_ARGS = ['export', '--locked', '--format', 'requirements-txt', '--no-dev', '--no-emit-project', '--no-header']
const UV_VERSION = readJson(path.join(DESKTOP, 'runtime.json')).uv

function setPyprojectVersion(file, version) {
  const text = fs.readFileSync(file, 'utf8')
  const project = text.indexOf('[project]')
  const line = /^version = "[^"]*"$/m
  const tail = text.slice(project)
  if (project < 0 || !line.test(tail)) throw new Error(`no [project].version in ${file}`)
  fs.writeFileSync(file, text.slice(0, project) + tail.replace(line, `version = "${version}"`))
}

function setPackageVersion(dir, version) {
  const pkgFile = path.join(dir, 'package.json')
  const pkg = readJson(pkgFile)
  pkg.version = version
  fs.writeFileSync(pkgFile, JSON.stringify(pkg, null, 2) + '\n')
  const lockFile = path.join(dir, 'package-lock.json')
  if (fs.existsSync(lockFile)) {
    const lock = readJson(lockFile)
    lock.version = version
    if (lock.packages && lock.packages['']) lock.packages[''].version = version
    fs.writeFileSync(lockFile, JSON.stringify(lock, null, 2) + '\n')
  }
}

let hostPython = null

// 동봉 런타임이 있으면 그것으로(실리는 코드 · 의존성으로 검증), 아니면 레포의 venv 로.
function seedPython() {
  if (hostPython) return hostPython
  const staged = path.join(STAGING, 'python', 'python.exe')
  if (fs.existsSync(staged)) return staged
  const venv = path.join(REPO, '.venv', process.platform === 'win32' ? 'Scripts' : 'bin', process.platform === 'win32' ? 'python.exe' : 'python')
  if (fs.existsSync(venv)) return venv
  throw new Error('no Python to build the seed with — run stage-runtime.mjs first')
}

function buildSeed(src, out, sha, args) {
  const seedArgs = ['-X', 'utf8', '-B', path.join(src, 'scripts', 'build_seed.py'), '--src', src, '--out', out, '--commit', sha]
  if (typeof args.version === 'string') seedArgs.push('--version', args.version)
  if (typeof args['seed-overlay'] === 'string') seedArgs.push('--overlay', path.resolve(args['seed-overlay']))
  const python = seedPython()
  console.log(`baking the seed with ${python}`)
  run(python, seedArgs)
}

// 그 커밋의 `pyproject.toml` · `uv.lock` 을 판을 박지 않은 채로 따로 꺼낸다(stage-runtime 의 lockSpec 과 같은 길). 아카이브한 트리(src)는
// `--version` 이 pyproject 에 판을 박아 잠금의 루트 판과 어긋나므로, 거기서 `uv export --locked` 를 돌리면 잠금이 낡았다며 실패한다.
function noticesLockSpec(sha) {
  const dir = path.join(STAGING, 'notices-lockspec')
  fs.rmSync(dir, { recursive: true, force: true })
  fs.mkdirSync(dir, { recursive: true })
  for (const name of ['pyproject.toml', 'uv.lock']) {
    fs.writeFileSync(path.join(dir, name), capture('git', ['show', `${sha}:${name}`], { cwd: REPO }))
  }
  return dir
}

// 고지 묶음 — PyPI 목록은 그 커밋의 잠금에서 stage-runtime 과 같은 인자 · 같은 uv 판으로 다시 뽑아 깔린 판과 대조하고, npm 은 방금 `npm ci`
// 한 화면 묶음과 electron-builder 가 운영 의존성을 싣는 셸(desktop/)의 잠금을 읽는다. 꾸러미가 싣지 않아 모으지 못한 글은 묶음에 적고,
// 릴리스판(build.mjs 가 NABLA_DESKTOP_FLAVOR=release 로 부른다)은 그런 것이 하나라도 있으면 멈춘다 — 빈칸 있는 묶음으로 고지 빗장이 풀리지
// 않게. 고정한 uv 가 없는 개발 기계의 `node scripts/stage-app.mjs`(개발 실행의 씨앗만 구울 때)는 묶음 없이 지나간다. 포장은 stage-runtime 이
// 고정한 uv 를 요구하고 before-pack 이 묶음을 요구하므로, 묶음 없는 앱 층이 설치 파일에 실리지는 않는다.
function buildNotices(src, out, sha, runtimeWebList) {
  const strict = process.env.NABLA_DESKTOP_FLAVOR === 'release'
  const uv = spawnSync('uv', ['--version'], { encoding: 'utf8', shell: false })
  const found = uv.error || uv.status !== 0 ? null : uv.stdout.trim()
  if (!matchesUvVersion(found, UV_VERSION)) {
    const why = found ? `uv ${UV_VERSION} is required (runtime.json), found: ${found}` : `uv ${UV_VERSION} was not found`
    if (strict) throw new Error(`${why}: it lists the bundled runtime packages for the third-party notices`)
    console.warn(`${why}: the third-party notices bundle is not staged (packaging refuses an app layer without it)`)
    return
  }
  const spec = noticesLockSpec(sha)
  try {
    const reqs = path.join(spec, 'requirements.txt')
    run('uv', [...EXPORT_ARGS, '--output-file', reqs], { cwd: spec })
    // 화면 묶음이 함께 굽는 엔진 웹(Chat 의 네이티브 런타임)의 꾸러미는 그 빌드가 쓴 고지 목록에서 온다(D685 M3) - 엔진을 싣든 싣지 않든 늘 넘긴다
    const noticeArgs = ['-X', 'utf8', '-B', path.join(src, 'scripts', 'build_third_party_bundle.py'), '--src', src, '--commit', sha,
      '--requirements', reqs, '--npm', `screen bundle=${path.join(src, 'frontend')}`, '--npm', `desktop shell=${DESKTOP}`, '--out', out,
      '--notice-texts', path.join(src, 'desktop', 'notice-texts'), '--runtime-web', runtimeWebList]
    const runtime = path.join(STAGING, 'python')
    if (hostPython) {
      // 맥 앱에는 설치 파일이 없고, 실리는 파이썬은 이 기계에서 돌지 않으므로 그 꾸러미의 자리를 준다
      noticeArgs.push('--target', 'darwin', '--site-packages', path.join(runtime, 'Lib', 'site-packages'),
        '--runtime', runtime, '--runtime-json', path.join(src, 'desktop', 'mac.json'))
    } else {
      noticeArgs.push('--app-builder', path.join(DESKTOP, 'node_modules', 'app-builder-lib'))
      // 동봉 런타임이 없으면(개발 venv 로 씨앗만 굽는 흐름) CPython 층은 묶음에 "살피지 않음" 빈칸으로 적힌다 — 릴리스판은 그 빈칸으로 멈춘다
      if (fs.existsSync(path.join(runtime, 'python.exe'))) noticeArgs.push('--runtime', runtime, '--runtime-json', path.join(src, 'desktop', 'runtime.json'))
    }
    // 엔진 층은 매니페스트가 있을 때만 넘긴다. 없으면 엔진을 싣지 않는 굽기라 엔진 부분도 엔진 빈칸도 없다(엔진 없는 릴리스판이 싣지 않는 엔진
    // 때문에 멈추지 않게). 주인의 결정을 기다리는 엔진 꾸러미(비공개 약관 · LGPL-3.0, WS14 설계 §15 의 5)는 결정 기록 전까지 빈칸이라 엔진이 든
    // 릴리스판은 --strict 에서 멈춘다
    const engine = path.join(STAGING, 'engine')
    if (fs.existsSync(path.join(engine, ENGINE_MANIFEST))) noticeArgs.push('--engine', engine)
    if (strict) noticeArgs.push('--strict')
    run(seedPython(), noticeArgs)
  } finally {
    fs.rmSync(spec, { recursive: true, force: true })
  }
}

// 조합 검사(D663 OSS-C) - nabla-dev 의 트리(분류 매니페스트가 있다)라면 스테이징한 앱 층이 공개 보기 + 비공개 보기(nabla-pro)와 경로 · 바이트까지
// 같고, 공식 설치본의 이음매 셋(Del · 팀 · MCP)이 동봉 런타임에서 진짜 구현으로 닿는지 `export_oss.py compose --staged --probe` 로 잰다. 공개 저장소의
// checkout 에는 매니페스트가 없어 잴 것이 없다(공개판 굽기는 같은 스크립트를 겹침 트리 없이 돈다). `--version` 이 판을 박은 pyproject 는 바이트를 재지 않는다
function checkComposition(src, app, sha, args) {
  const tool = path.join(src, 'scripts', 'export_oss.py')
  if (!fs.existsSync(path.join(src, 'scripts', 'oss_manifest.json'))) {
    // 건너뛰는 것은 공개판의 checkout 뿐이다 - 매니페스트도 비공개 코드(MCP · Del · 팀 모듈)도 없다. 비공개 코드가 있는데 매니페스트만 없으면
    // (그것을 지우거나 옮긴 nabla-dev 커밋) 조합도 이음매도 재지 못한 채 공식 층을 굽게 되므로 멈춘다
    const privateCode = [path.join(src, 'backend', 'mcp'), path.join(src, 'backend', 'del_assistant.py'), path.join(src, 'backend', 'people_api.py')]
      .filter((p) => fs.existsSync(p))
    if (privateCode.length) {
      throw new Error('this tree carries private code (' + privateCode.map((p) => path.relative(src, p).replace(/\\/g, '/')).join(', ') +
        ') but no scripts/oss_manifest.json: cannot check the composition')
    }
    console.log('no scripts/oss_manifest.json and no private code in this tree (an open-source checkout): the composition check does not apply')
    return
  }
  if (!fs.existsSync(tool)) throw new Error('scripts/oss_manifest.json is in the tree but scripts/export_oss.py is not: cannot check the composition')
  const python = seedPython()
  const composeArgs = ['-X', 'utf8', '-B', tool, '--repo', REPO, 'compose', '--ref', sha, '--staged', app, '--probe', '--python', python]
  if (typeof args.version === 'string') composeArgs.push('--stamped', 'pyproject.toml')
  if (args.target !== 'win32') composeArgs.push('--platform', args.target)
  run(python, composeArgs)
}

// 엔진 웹과 그 작업 공간 꾸러미, 그리고 재명명 검사가 든 포크의 scripts 꾸러미(파서 oxc-parser)만 포크의 잠금 그대로 깐다(`--frozen-lockfile`).
// 화면 묶음은 네이티브 빌드가 필요 없어 설치 스크립트를 돌리지 않는다 - 포크의 제3자 설치 스크립트가 이 작업 트리에서 돌지 않는다(엔진 층은
// stage-engine 이 따로 굽는다). 판은 그 커밋의 packageManager 와 같아야 한다
function installRuntimeWeb(src) {
  const runtime = path.join(src, 'runtime')
  const manager = /^pnpm@(\d+\.\d+\.\d+)$/.exec(String(readJson(path.join(runtime, 'package.json')).packageManager || ''))
  if (!manager) throw new Error(`${path.join(runtime, 'package.json')} does not pin pnpm in packageManager`)
  const pnpm = findPnpm(process.env)
  if (!pnpm) throw new Error(`pnpm ${manager[1]} was not found on PATH - the screen bundle builds the chat engine web's sources and needs its packages`)
  const version = commandLine(pnpm, ['--version'])
  const found = capture(version.cmd, version.args, { ...version.opts, cwd: runtime }).trim()
  if (found !== manager[1]) throw new Error(`pnpm ${manager[1]} is required (runtime/package.json packageManager), found ${found}`)
  const install = commandLine(pnpm, RUNTIME_WEB_INSTALL)
  run(install.cmd, install.args, { ...install.opts, cwd: runtime })
}

// 설치본에 실릴 화면 묶음을 엔진 층이 지나는 것과 같은 포크의 규칙으로 잰다 - 재명명 검사(D224, `rebrand/check.ts --bundle`)와 지킨 파일(D666,
// `public-tree.ts` 의 Liberation Sans 1.07.4 네 파일 · LICENSE_LIBERATION). 검사 코드는 아카이브한 트리의 것이고 다른 프로세스로 돈다(check-bundle.mjs 머리)
function checkBundle(src, frontend, dist) {
  run(process.execPath, [path.join(DESKTOP, 'scripts', 'check-bundle.mjs'), frontend, path.join(src, 'runtime'), dist])
}

async function main() {
  const args = parseArgs(process.argv.slice(2), { ref: 'HEAD', target: 'win32' }, ['ref', 'version', 'seed-overlay', 'target', 'host-python'])
  checkVersion(args.version)
  const { target } = args
  hostPython = typeof args['host-python'] === 'string' ? path.resolve(args['host-python']) : null
  if (!['win32', 'darwin'].includes(target) || (target === 'darwin') !== (hostPython !== null)) {
    throw new Error('--target darwin and --host-python <interpreter> go together; without them the layer is for win32')
  }
  const sha = capture('git', ['rev-parse', '--verify', `${args.ref}^{commit}`], { cwd: REPO }).trim()

  const src = path.join(STAGING, 'app-src')
  // 막 끝난 자식이 아직 쥔 애드온 같은 잠깐의 잠금(EPERM · EBUSY)은 다시 시도로 넘는다 - Node 20 의 rmSync 가 이 옵션으로 다시 지운다
  const removeSrc = () => fs.rmSync(src, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 })
  removeSrc()
  fs.mkdirSync(src, { recursive: true })
  const tarball = path.join(STAGING, 'app-src.tar')
  run('git', ['archive', '--format=tar', '-o', tarball, sha], { cwd: REPO })
  run(tarBin(), ['-xf', tarball, '-C', src])
  fs.rmSync(tarball, { force: true })

  if (typeof args.version === 'string') {
    setPyprojectVersion(path.join(src, 'pyproject.toml'), args.version)
    setPackageVersion(path.join(src, 'frontend'), args.version)
  }

  // 화면 — 아카이브한 트리에서 잠금 그대로 설치해 빌드한다(`frontend/dist` 는 gitignore 대상이라 아카이브에 없다).
  const frontend = path.join(src, 'frontend')
  const npm = findNpm(process.env)
  if (!npm) throw new Error('npm was not found on PATH')
  const runNpm = (args) => {
    const line = commandLine(npm, args)
    run(line.cmd, line.args, { ...line.opts, cwd: frontend })
  }
  runNpm(['ci', '--no-audit', '--no-fund'])
  installRuntimeWeb(src)
  runNpm(['run', 'build'])

  // 실패하면 반쯤 스테이징한 층을 남기지 않는다 — 손으로 `npx electron-builder` 를 쳐도 검사를 못 지난 씨앗이 실리지 않게.
  // 성공 표지(`.nabla-app.json`)는 위생 검사를 지난 뒤에만 쓴다(before-pack 이 그것을 요구한다).
  const app = path.join(STAGING, 'app')
  fs.rmSync(app, { recursive: true, force: true })
  try {
    const layer = stageAppLayer(src, app, HYGIENE, target)
    if (layer.skipped.length) console.log(`optional app layer entries not in ${sha.slice(0, 12)}, not staged: ${layer.skipped.join(', ')}`)
    const dist = path.join(app, 'frontend', 'dist')
    copy(path.join(frontend, 'dist'), dist)
    const mb = (bytes) => (bytes / 1e6).toFixed(1)
    const bundled = hostPython || path.join(STAGING, 'python', 'python.exe')
    let squeeze = null
    if (target === 'win32') {
      console.log(`preview fonts left to the computer that opens a document: ${mb(dropPreviewFonts(dist))} MB`)
      if (fs.existsSync(bundled)) {
        squeeze = (files) => JSON.parse(capture(bundled, ['-X', 'utf8', '-B', path.join(app, 'backend', 'install_finish.py'), 'screens', dist], { input: JSON.stringify(files) }))
      }
    }
    const packed = await precompressBundle(dist, { squeeze })
    console.log(`screen bundle precompressed: ${packed.replaced} of ${packed.candidates} files stored as .br, ${mb(packed.rawBytes)} MB -> ${mb(packed.storedBytes)} MB`)
    checkBundle(src, frontend, dist)
    buildSeed(src, path.join(app, 'seed'), sha, args)
    buildNotices(src, path.join(app, 'licenses'), sha, path.join(frontend, 'dist', 'third-party-licenses.json'))
    const privateSkillNames = JSON.parse(capture(seedPython(), ['-X', 'utf8', '-B', path.join(src, 'scripts', 'internal_skills.py'),
      '--registry', path.join(src, 'registry')]))
    checkComposition(src, app, sha, args)
    // 개발 venv로 씨앗만 굽는 실행에서는 다른 판의 바이트코드를 포장용으로 승인하지 않는다.
    let bytecode = null
    if (fs.existsSync(bundled)) {
      compileLayer(bundled, app, 'app', [path.join(app, 'backend')])
      // 꾸러미를 거는 두 모듈은 꾸러미보다 먼저 읽힌다. 우리만의 기술은 소스 없이 싣는다(D801)
      packLayer(bundled, app, ['.'], ['backend', 'backend.codepack'], HYGIENE.compiled_only)
      if (!hostPython) checkPacks(bundled, app)                              // 맥판은 맥의 파이썬 층과 함께 재야 해 `mac/build.mjs` 가 잰다
      bytecode = bytecodeFiles(app)
    }
    const hits = hygieneScan(app, { forbiddenPaths: HYGIENE.forbidden_paths, forbiddenStrings: HYGIENE.forbidden_strings, privateSkillNames })
    if (hits.length) {
      for (const h of hits.slice(0, 50)) console.error(`  ${h.file}: ${h.why}`)
      throw new Error(`hygiene scan failed: ${hits.length} hit(s) in the app layer or the seed`)
    }
    fs.writeFileSync(path.join(app, '.nabla-app.json'), JSON.stringify({ commit: sha, version: args.version || null, bytecode }, null, 2) + '\n')
    // 출하 층 밖의 검증 인계 파일이다. 사내 이름 목록 자체를 앱에 넣지 않는다.
    fs.writeFileSync(path.join(STAGING, '.nabla-private-skills.json'), JSON.stringify({ commit: sha, names: privateSkillNames }) + '\n')
  } catch (err) {
    fs.rmSync(app, { recursive: true, force: true })
    throw err
  }
  console.log(`app layer and seed staged at ${app} from ${sha.slice(0, 12)}`)
  removeSrc()
}

main().catch((err) => {
  console.error(err.message || err)
  process.exit(1)
})
