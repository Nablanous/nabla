// 엔진 층 — 채팅 엔진(T3 Code nightly 의 포크)의 서버 · 웹과 그것을 돌릴 Node 를 `staging/engine` 에 굽는다(WS14 채팅 엔진 데스크톱 설계 §3).
//
//   node desktop/scripts/stage-engine.mjs --fork <포크 저장소 | 클론 주소> [--work <작업 폴더>] [--pnpm <pnpm.exe 나 그 폴더>] [--force]
//   node desktop/scripts/stage-engine.mjs --clone [--source-only] [--work <작업 폴더>] [--pnpm …]     # 공개 엔진 저장소 클론
//   node desktop/scripts/stage-engine.mjs --archive <runtime-source.json> [--source-only] [--work …]   # release.yml 의 engine 잡(D685 M2 모노레포 아카이브)
//   node desktop/scripts/stage-engine.mjs --local <모노레포 runtime 폴더> [--source-only] [--work …]   # D685 M2 모노레포 직접 스테이징
//   node desktop/scripts/stage-engine.mjs --scan <층 폴더>                                         # 구운 층의 위생 검사만(engine 잡의 Scan 단계)
//
// 굽기의 원천(D665). `--fork` 가 이 기계의 폴더면 오늘처럼 그 저장소에서 worktree 를 뗀다. 클론 주소(https · ssh · `git@host:path` · file)면
// `<작업 폴더>\source.git` 에 bare 로 받아(있으면 같은 주소일 때만 다시 fetch) 그것을 포크 자리에 놓는다. `--clone` 은 그 주소를 `engine.json` 의
// `repository`(공개 엔진 저장소 — 이름은 그 한 곳에만 있다)에서 짓고, 주인이 저장소를 아직 고르지 않은 동안(`repository_status`)은 거절한다.
// `--source-only` 는 깨끗한 worktree 까지만 만들고 그 커밋의 `packageManager` 가 고정한 pnpm 판을 찍는다(GitHub Actions 에서는
// `GITHUB_OUTPUT` 의 `pnpm` 으로도) — 러너가 그 판의 pnpm 을 깐 뒤 같은 명령을 `--source-only` 없이 다시 부르면 같은 worktree 로 굽는다.
// 같은 커밋이면 어느 원천에서 굽든 같은 굽기다(키도 recipe 도 원천을 담지 않는다).
//
// 무엇을 어떻게. `desktop/engine.json` 의 커밋으로 포크의 깨끗한 worktree 를 따로 만든다(`git worktree add --detach`) — 사람이 쓰는
// 체크아웃의 작업 트리를 그대로 굽지 않는다(에이전트가 고친 트리가 설치본이 되면 안 된다, 상주판이 더러운 트리를 거절하는 것과 같은 까닭).
// Node 는 `runtime.json` 의 `node` 칸이 고정한 공식 zip 을 stage-runtime 과 같은 길(`.part` 에 받고 sha256 이 맞을 때만 이름을 준다)로 받아
// `node.exe` · `LICENSE` 두 파일만 층의 `node\` 에 꺼낸다. 그 `node.exe` 와 고정 판 pnpm 을 PATH 앞에 두고 상속된 `T3CODE_*` · `NABLAENGINE_*` 등을 지운
// 환경(engineBakeEnv — `engine-env.sh` 와 같은 규칙에 몇 이름을 더 뺀다)에서 잠금 그대로 설치한 뒤 포크의 `scripts/nabla/stage-engine-bundle.ts`
// 를 그 node 로 부른다. 포크가 빌드 · 서버 스테이징 · 걷기 · 자기 완결 검사 · 네이티브 적재 검사를 하고 매니페스트(`.nabla-engine.json`)를
// 쓴다(포크 interface.md 2a절). 이쪽은 그 매니페스트를 고정 파일 둘 · `rebrand.check === "pass"` · 실제 파일 해시에 맞대고(engineManifestProblems), 공개물 위생 규칙
// (`release-hygiene.json` + NABLA_RELEASE_FORBIDDEN_STRINGS)에 이 기계의 홈 · 굽기 경로를 더해 층 전체를 훑은 뒤에만 `staging/engine` 을 바꾼다.
// `--scan <층 폴더>` 는 굽지 않고 그 위생 검사(같은 규칙, 같은 hygieneScan)만 돌린다. release.yml 의 engine 잡은 굽기 단계(제3자 설치 스크립트가 돈다)에
// 관리자의 개인 식별자(NABLA_RELEASE_FORBIDDEN_STRINGS)를 주지 않고, 굽기가 끝난 뒤 이 검사 단계의 env 에만 그 변수를 두어 층을 아티팩트로 올리기 전에
// 훑는다(R7-C W1). 걸리면 0 이 아닌 코드로 끝나 올리기 단계가 돌지 않는다.
//
// 키(engineKey — 커밋 · 엔진 판 · Node zip 과 node.exe · recipe)가 같으면 다시 굽지 않는다 — 같은 바이트여야 업데이트의 차등 다운로드가 이 층을
// 건너뛴다(설계 §9). 적중해도 매니페스트 대조와 위생 검사는 매번 다시 돈다. `--force` 는 같은 키라도 다시 굽고, 앞 층과 파일 해시를 맞대어 같은
// 커밋 두 번 굽기가 같은 바이트인지 알린다. 이쪽의 굽기 규칙(아래 코드)을 고치면 `engine.json` 의 `recipe` 를 손으로 올린다.
//
// 깨끗한 worktree 는 다음 굽기를 위해 `--work` 아래에 남긴다(기본은 무시된 `desktop/build/engine-bake`). 지우는 것은 사람이
// `git worktree remove` 로 한다 — 이 스크립트는 남의 폴더를 지우지 않는다. 엔진이 든 릴리스판은 release.yml 의 engine 잡이 `--clone` 으로 굽고,
// 그 잡도 builder-config 의 engineGate 가 열릴 때만 돈다 — 라이선스 검토 기록(설계 §15 의 5) 전에는 열리지 않는다.
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

import {
  DESKTOP, ENGINE_MANIFEST, REPO, STAGING, capture, checkEnginePin, checkLocalEngineDir, checkNodeSpec, checkRuntimeSourceArchive, commandLine, downloadPath, downloadVerified, engineBakeEnv,
  engineCloneUrl, engineKey, engineManifestProblems, engineRepositoryPending, engineWorkProblem, ensureEngineClone, findPnpm, gitLongPathsEnv,
  hashTree, hygieneRules, hygieneScan, isCloneUrl, normalizeEngineBasePath, parseArgs, pinOnForkMain, prependPath, readJson, resolveLocalEnginePin, run, sha256File, tarBin,
} from './lib.mjs'

const PIN = checkEnginePin(readJson(path.join(DESKTOP, 'engine.json')))
const NODE = checkNodeSpec(readJson(path.join(DESKTOP, 'runtime.json')).node)
const TARGET = path.join(STAGING, 'engine')
const BAKE_SCRIPT = path.join('scripts', 'nabla', 'stage-engine-bundle.ts')

function readManifest(root) {
  try {
    return readJson(path.join(root, ENGINE_MANIFEST))
  } catch {
    return null
  }
}

// 이 기계의 경로가 층에 박혔는지 잴 글자들 — 원래 꼴, `/` 꼴, JSON 안의 `\\` 꼴. 대소문자는 hygieneScan 이 ASCII 로 무시한다.
function pathNeedles(paths) {
  const out = new Set()
  for (const p of paths) {
    if (!p) continue
    out.add(p)
    out.add(p.replace(/\\/g, '/'))
    out.add(p.replace(/\\/g, '\\\\'))
  }
  return [...out]
}

// 층을 고정 파일 · 실제 파일과 맞대고 위생 검사를 한다. 걸리면 멈춘다.
function verifyLayer(root, pin, key, needles) {
  const manifest = readManifest(root)
  const files = hashTree(root)
  const problems = engineManifestProblems({ manifest, pin, node: NODE, key, files })
  if (problems.length) {
    for (const p of problems.slice(0, 30)) console.error(`  ${p}`)
    throw new Error(`the engine layer at ${root} does not match its manifest and pins (${problems.length} problem(s))`)
  }
  scanLayer(root, needles)
  return manifest
}

// 층의 위생 검사 — 경로 규칙은 모든 층의 것에 엔진 층만의 것(`engine_forbidden_paths` — 지도 · 디버그 기호 · 설치 기록 · 토큰을 품는 설정 ·
// Claude Code 실행 파일 · 엔진 홈의 상태)을 더하고, 금지어는 추적 목록과 NABLA_RELEASE_FORBIDDEN_STRINGS(hygieneRules)에 needles 를 더한다.
// build.mjs 가 포장 뒤 설치본의 `resources\engine` 에 같은 규칙을 다시 건다. 걸리면 멈춘다.
function scanLayer(root, needles) {
  const hygiene = hygieneRules()
  const hits = hygieneScan(root, {
    forbiddenPaths: [...hygiene.forbidden_paths, ...hygiene.engine_forbidden_paths],
    forbiddenStrings: [...hygiene.forbidden_strings, ...needles],
  })
  if (hits.length) {
    for (const h of hits.slice(0, 30)) console.error(`  ${h.file}: ${h.why}`)
    throw new Error(`hygiene scan of the engine layer failed: ${hits.length} hit(s)`)
  }
}

// 깨끗한 worktree 인가 — 고정 커밋에 떼어 놓였고, 추적 · 무시되지 않은 파일이 커밋과 같고, 빌드가 읽는 `.env` 가 없다.
function requireCleanWorktree(src, env) {
  const head = capture('git', ['-C', src, 'rev-parse', '--verify', 'HEAD^{commit}'], { env }).trim()
  if (head !== PIN.commit) throw new Error(`${src} is at ${head}, not the pinned ${PIN.commit}; remove it with git worktree remove and stage again`)
  const dirty = capture('git', ['-C', src, 'status', '--porcelain', '--untracked-files=all'], { env }).trim()
  if (dirty) throw new Error(`${src} has changes, so it is not the pinned commit any more:\n${dirty}`)
  for (const name of ['.env', '.env.local']) {
    if (fs.existsSync(path.join(src, name))) throw new Error(`${path.join(src, name)} would feed the engine build; remove the worktree and stage again`)
  }
}

// 공식 zip 의 두 파일만 꺼내 층의 node\ 에 놓고 node.exe 의 해시를 다시 잰다.
function unpackNode(zip, work, nodeDir) {
  const unpack = path.join(work, 'node-unpack')
  fs.rmSync(unpack, { recursive: true, force: true })
  fs.mkdirSync(unpack, { recursive: true })
  run(tarBin(), ['-xf', zip, '-C', unpack, ...NODE.members])
  fs.mkdirSync(nodeDir, { recursive: true })
  for (const member of NODE.members) fs.renameSync(path.join(unpack, ...member.split('/')), path.join(nodeDir, path.posix.basename(member)))
  fs.rmSync(unpack, { recursive: true, force: true })
  const exe = path.join(nodeDir, 'node.exe')
  const got = sha256File(exe)
  if (got !== NODE.exe_sha256) throw new Error(`node.exe from ${zip} has sha256 ${got}, not runtime.json's ${NODE.exe_sha256}`)
  return exe
}

function runPnpm(pnpm, args, opts) {
  const line = commandLine(pnpm, args)
  return run(line.cmd, line.args, { ...line.opts, ...opts })
}

function pnpmVersion(pnpm, env) {
  const line = commandLine(pnpm, ['--version'])
  return capture(line.cmd, line.args, { ...line.opts, env }).trim()
}

// 같은 키로 다시 구운 층이 앞 층과 같은 바이트인가 — 다르면 업데이트마다 엔진 층을 다시 받는다(설계 §9).
function reportRebake(before, after) {
  const a = before.files || {}
  const b = after.files || {}
  const differ = [...new Set([...Object.keys(a), ...Object.keys(b)])].filter((rel) => a[rel] !== b[rel]).sort()
  if (!differ.length) {
    console.log(`rebake reproducible: all ${Object.keys(b).length} files have the same sha256 as the previous layer`)
    return
  }
  for (const rel of differ.slice(0, 20)) console.log(`  differs: ${rel}`)
  console.log(`rebake NOT reproducible: ${differ.length} file(s) differ from the previous layer with the same key`)
}

// 굽기의 원천 — 이 기계의 포크 폴더, 또는 클론 주소(`--fork <주소>` · `--clone`)를 받은 작업 폴더 안의 bare 클론. 그 폴더를 돌려준다.
function resolveFork(args, work, gitEnv) {
  if (args.clone !== undefined && args.clone !== true) throw new Error('--clone takes no value: it clones the repository desktop/engine.json names')
  if (args.clone === true && args.fork !== undefined) throw new Error('give --fork or --clone, not both')
  let url = null
  if (args.clone === true) {
    if (engineRepositoryPending(PIN)) {
      throw new Error(`desktop/engine.json names the engine repository ${JSON.stringify(PIN.repository ?? null)} as ${JSON.stringify(PIN.repository_status ?? 'unset')}, ` +
        'so --clone has nothing to clone yet; give --fork <a local fork or a clone URL> instead')
    }
    url = engineCloneUrl(PIN)
  } else if (isCloneUrl(args.fork)) {
    url = args.fork
  }
  if (url) {
    const workProblem = engineWorkProblem(work, { repo: REPO, fork: null })
    if (workProblem) throw new Error(workProblem)
    const dir = path.join(work, 'source.git')
    console.log(`fetching the engine source into ${dir}`)
    return ensureEngineClone({ url, dir, commit: PIN.commit, env: gitEnv })
  }
  if (typeof args.fork !== 'string') throw new Error('--fork <the chat engine repository> is needed to bake the engine layer (build.mjs takes it as --engine-fork)')
  const fork = path.resolve(args.fork)
  const workProblem = engineWorkProblem(work, { repo: REPO, fork })
  if (workProblem) throw new Error(workProblem)
  return fork
}

// 모노레포 runtime/ 아카이브(`--archive <runtime-source.json>`)를 전용 폴더(`archive-<commit12>`)의 깨끗한 독립 git 트리로 푼다(전역 git 설정 · 포크 worktree 는 건드리지 않는다).
function prepareArchiveSource(archiveManifest, work, gitEnv, { fresh, expectedSha256 = null, verified = null }) {
  const checked = verified ?? checkRuntimeSourceArchive(archiveManifest, PIN, { expectedSha256 })
  const workProblem = engineWorkProblem(work, { repo: REPO, fork: null })
  if (workProblem) throw new Error(workProblem)
  const src = path.join(work, `archive-${PIN.commit.slice(0, 12)}`)
  const markerPath = path.join(work, `archive-${PIN.commit.slice(0, 12)}.json`)
  const isolatedGitEnv = {
    ...Object.fromEntries(Object.entries(gitEnv).filter(([name]) => !name.toUpperCase().startsWith('GIT_'))),
    GIT_CONFIG_NOSYSTEM: '1',
    GIT_CONFIG_GLOBAL: path.join(work, 'no-global-gitconfig'),
    GIT_AUTHOR_NAME: 'nabla',
    GIT_AUTHOR_EMAIL: 'ci@nabla.invalid',
    GIT_COMMITTER_NAME: 'nabla',
    GIT_COMMITTER_EMAIL: 'ci@nabla.invalid',
  }
  const gitArgs = ['-C', src, '-c', 'core.autocrlf=false', '-c', 'core.filemode=false', '-c', 'core.longpaths=true']
  const needsExtract = fresh || !fs.existsSync(src) || !fs.existsSync(markerPath)
  if (needsExtract) {
    if (fs.lstatSync(path.join(src, '.git'), { throwIfNoEntry: false })?.isFile()) {
      throw new Error(`refusing to remove existing git worktree at ${src}`)
    }
    fs.rmSync(src, { recursive: true, force: true })
    fs.rmSync(markerPath, { force: true })
    fs.mkdirSync(src, { recursive: true })
    run(tarBin(), ['-xf', checked.archivePath, '-C', src])
    run('git', [...gitArgs, 'init', '-q', '-b', 'main'], { env: isolatedGitEnv })
    run('git', [...gitArgs, 'add', '-A'], { env: isolatedGitEnv })
    run('git', [...gitArgs, 'commit', '-q', '-m', `runtime archive ${PIN.commit}`], { env: isolatedGitEnv })
    const headTree = capture('git', [...gitArgs, 'rev-parse', '--verify', 'HEAD^{tree}'], { env: isolatedGitEnv }).trim()
    fs.writeFileSync(markerPath, JSON.stringify({ commit: checked.commit, archiveSha256: checked.archiveSha256, headTree }, null, 2) + '\n')
  } else {
    const marker = readJson(markerPath)
    if (marker.commit !== checked.commit || marker.archiveSha256 !== checked.archiveSha256) {
      throw new Error(`${src} does not match ${checked.manifestPath}; remove it and stage again`)
    }
    const headTree = capture('git', [...gitArgs, 'rev-parse', '--verify', 'HEAD^{tree}'], { env: isolatedGitEnv }).trim()
    if (headTree !== marker.headTree) {
      throw new Error(`${src} tree changed since extraction (${headTree} vs ${marker.headTree}); remove it and stage again`)
    }
  }
  const dirty = capture('git', [...gitArgs, 'status', '--porcelain', '--untracked-files=all'], { env: isolatedGitEnv }).trim()
  if (dirty) throw new Error(`${src} has changes, so it is not the clean runtime archive any more:\n${dirty}`)
  const { pnpmWanted } = checkLocalEngineDir(src, BAKE_SCRIPT)
  return { fork: src, src, pnpmWanted, local: false, archiveCommit: checked.commit }
}

function resolveExpectedArchiveSha256(args) {
  const hasDirect = args['archive-sha256'] !== undefined
  const hasEnv = args['archive-sha256-env'] !== undefined
  if ((hasDirect || hasEnv) && args.archive === undefined) {
    throw new Error('--archive-sha256 and --archive-sha256-env require --archive')
  }
  if (hasDirect && hasEnv) throw new Error('give --archive-sha256 or --archive-sha256-env, not both')
  if (hasDirect) {
    if (typeof args['archive-sha256'] !== 'string') throw new Error('--archive-sha256 takes a 64-character sha256 hex digest')
    return args['archive-sha256']
  }
  if (hasEnv) {
    const name = args['archive-sha256-env']
    if (typeof name !== 'string' || !/^[A-Za-z_][A-Za-z0-9_]*$/.test(name)) {
      throw new Error(`--archive-sha256-env must name an environment variable, got ${JSON.stringify(name)}`)
    }
    const value = process.env[name]
    if (typeof value !== 'string' || !value) {
      throw new Error(`environment variable ${name} (named by --archive-sha256-env) is unset or empty`)
    }
    return value
  }
  return null
}

// 포크(또는 클론)의 깨끗한 worktree, 모노레포 아카이브(`--archive`), 또는 모노레포 로컬 디렉터리(`--local`)와 그 커밋이 고정한 pnpm 판
function prepareSource(args, work, { freshArchive = false, verifiedArchive = null, expectedArchiveSha256 = null } = {}) {
  if (args.local !== undefined) {
    if (args.fork !== undefined || args.clone !== undefined || args.archive !== undefined) throw new Error('give only one of --local, --fork, --clone, or --archive')
    const { src, pnpmWanted } = checkLocalEngineDir(args.local, BAKE_SCRIPT)
    const workProblem = engineWorkProblem(work, { repo: REPO, fork: src })
    if (workProblem) throw new Error(workProblem)
    return { fork: src, src, pnpmWanted, local: true, archiveCommit: null }
  }
  const gitEnv = engineBakeEnv(process.env, gitLongPathsEnv(process.env))
  if (args.archive !== undefined) {
    return prepareArchiveSource(args.archive, work, gitEnv, {
      fresh: freshArchive,
      expectedSha256: expectedArchiveSha256,
      verified: verifiedArchive,
    })
  }
  const fork = resolveFork(args, work, gitEnv)
  const src = path.join(work, `src-${PIN.commit.slice(0, 12)}`)
  if (!fs.existsSync(src)) run('git', ['-C', fork, 'worktree', 'add', '--detach', src, PIN.commit], { env: gitEnv })
  requireCleanWorktree(src, gitEnv)
  // 가지에만 있는 핀은 굽되 알린다 — 물결 중에는 그렇고(가지를 포크 main 에 합치기 전), 합친 뒤에는 핀을 합친 main 의 커밋으로 옮긴다
  if (pinOnForkMain(fork, PIN.commit, gitEnv) === false) {
    console.warn(`warning: the engine pin ${PIN.commit.slice(0, 12)} is not on the fork's main, so the layer lacks what main gained since that branch ` +
      'split off; once the branch is merged, move desktop/engine.json to the merged main commit (D659)')
  }
  const manager = /^pnpm@(\d+\.\d+\.\d+)$/.exec(String(readJson(path.join(src, 'package.json')).packageManager || ''))
  if (!manager) throw new Error(`${path.join(src, 'package.json')} does not pin pnpm in packageManager`)
  return { fork, src, pnpmWanted: manager[1], local: false, archiveCommit: null }
}

// GitHub Actions 의 단계 출력 — 값은 이 스크립트가 꼴을 잰 것(판 숫자)뿐이다
function writeStepOutput(name, value) {
  if (process.env.GITHUB_OUTPUT) fs.appendFileSync(process.env.GITHUB_OUTPUT, `${name}=${value}\n`)
}

// 소스 선택 충돌을 캐시 조회보다 먼저 검증한다 — `--local` · `--fork` · `--clone` · `--archive` 동시 지정은 캐시가 있어도 거절한다.
function validateSourceOptions(args) {
  if (args.clone !== undefined && args.clone !== true) {
    throw new Error('--clone takes no value: it clones the repository desktop/engine.json names')
  }
  if (args.clone === true && args.fork !== undefined && args.local === undefined && args.archive === undefined) {
    throw new Error('give --fork or --clone, not both')
  }
  const chosen = ['local', 'fork', 'clone', 'archive'].filter((key) => args[key] !== undefined)
  if (chosen.length > 1) {
    throw new Error('give only one of --local, --fork, or --clone (or --archive)')
  }
}

async function main() {
  const args = parseArgs(process.argv.slice(2), { force: false },
    ['fork', 'clone', 'archive', 'archive-sha256', 'archive-sha256-env', 'local', 'base-path', 'source-only', 'work', 'pnpm', 'force', 'scan'])
  // 위생 검사만 - 굽기와 같은 규칙으로 이미 구운 층을 훑는다. 플랫폼과 상관없는 파일 읽기라 굽기의 Windows 조건보다 앞에 선다
  if (args.scan !== undefined) {
    if (typeof args.scan !== 'string') throw new Error('--scan takes the folder of a baked engine layer')
    if (['fork', 'clone', 'archive', 'archive-sha256', 'archive-sha256-env', 'local', 'base-path', 'source-only', 'work', 'pnpm'].some((key) => args[key] !== undefined) || args.force !== false) {
      throw new Error('--scan only scans: give it no other option')
    }
    const root = path.resolve(args.scan)
    if (!fs.lstatSync(root, { throwIfNoEntry: false })?.isDirectory()) throw new Error(`${root} is not a folder`)
    scanLayer(root, [])
    console.log(`hygiene scan of the engine layer at ${root} passed`)
    return
  }
  validateSourceOptions(args)
  const expectedArchiveSha256 = resolveExpectedArchiveSha256(args)
  const verifiedArchive = args.archive !== undefined ? checkRuntimeSourceArchive(args.archive, PIN, { expectedSha256: expectedArchiveSha256 }) : null
  const basePath = args['base-path'] !== undefined ? normalizeEngineBasePath(args['base-path']) : ''
  if (process.platform !== 'win32' || process.arch !== 'x64') throw new Error('the engine layer is Windows x64 only for now')
  const work = path.resolve(String(args.work ?? path.join(DESKTOP, 'build', 'engine-bake')))
  // 이 기계의 포크 · 로컬 폴더만 위생 바늘이 된다 — 클론 · 아카이브는 작업 폴더 안에 있어 그 바늘이 잡는다
  const forkNeedle = typeof args.fork === 'string' && !isCloneUrl(args.fork) ? path.resolve(args.fork) : null
  const localNeedle = typeof args.local === 'string' ? path.resolve(args.local) : null
  if (args['source-only'] !== undefined) {
    if (args['source-only'] !== true) throw new Error('--source-only takes no value')
    const { src, pnpmWanted, local, archiveCommit } = prepareSource(args, work, {
      freshArchive: true,
      verifiedArchive,
      expectedArchiveSha256,
    })
    console.log(local
      ? `local engine source ready at ${src}; it pins pnpm ${pnpmWanted}`
      : archiveCommit
        ? `monorepo runtime archive ready at ${src} (${archiveCommit.slice(0, 12)}); it pins pnpm ${pnpmWanted}`
        : `engine source ready at ${src} (${PIN.commit.slice(0, 12)}); it pins pnpm ${pnpmWanted}`)
    writeStepOutput('pnpm', pnpmWanted)
    return
  }

  const gitEnv = engineBakeEnv(process.env, gitLongPathsEnv(process.env))
  let effectivePin = PIN
  let preparedLocal = null
  if (args.local !== undefined) {
    preparedLocal = prepareSource(args, work)
    effectivePin = resolveLocalEnginePin(preparedLocal.src, PIN, gitEnv)
  }
  const want = engineKey(effectivePin, NODE, basePath)

  const previous = readManifest(TARGET)
  if (args.force !== true && previous?.key === want) {
    verifyLayer(TARGET, effectivePin, want, pathNeedles([os.homedir(), work, forkNeedle, localNeedle]))
    console.log(`engine layer is up to date (${want}, ${effectivePin.version})`)
    return
  }

  // 1. 포크(또는 클론)의 깨끗한 worktree, 모노레포 아카이브(`--archive`), 또는 모노레포 `--local` 디렉터리
  const { fork, src, pnpmWanted, local, archiveCommit } = preparedLocal ?? prepareSource(args, work, {
    verifiedArchive,
    expectedArchiveSha256,
  })

  // 2. Node — 공식 zip(있으면 다시 쓴다)을 sha256 으로 맞춘 뒤 두 파일만 층의 node\ 로
  const zip = downloadPath(NODE.url, path.join(STAGING, 'downloads'))
  await downloadVerified(NODE.url, zip, NODE.sha256)
  const layer = path.join(work, 'layer')
  fs.rmSync(layer, { recursive: true, force: true })
  const nodeDir = path.join(layer, 'node')
  const nodeExe = unpackNode(zip, work, nodeDir)

  // 3. 고정 판 pnpm 으로 잠금 그대로 설치 — 층의 node 와 그 pnpm 이 PATH 앞에 선다
  const pnpm = findPnpm(process.env, typeof args.pnpm === 'string' ? args.pnpm : undefined)
  if (!pnpm) throw new Error(`pnpm ${pnpmWanted} was not found - put it on PATH or pass --pnpm`)
  const env = engineBakeEnv(process.env, { ...prependPath(process.env, [nodeDir, path.dirname(pnpm)]), ...gitLongPathsEnv(process.env) })
  const found = pnpmVersion(pnpm, env)
  if (found !== pnpmWanted) throw new Error(`pnpm ${pnpmWanted} is required (the fork's packageManager), found ${found} at ${pnpm}`)
  runPnpm(pnpm, ['install', '--frozen-lockfile', '--prefer-offline'], { cwd: src, env })

  // 4. 포크의 굽기 — 층의 node.exe 로 돌린다. 그 node 가 검사를 하고, 같은 바이트가 실린다
  const bakeArgs = [
    BAKE_SCRIPT, '--out', layer, '--engine-version', effectivePin.version, '--key', want,
    ...(basePath ? ['--base-path', basePath] : []),
    ...(archiveCommit ? ['--source-commit', archiveCommit] : []),
  ]
  run(nodeExe, bakeArgs, { cwd: src, env })

  // 5. 맞대기와 위생 — 걸리면 staging/engine 은 그대로 둔다
  const manifest = verifyLayer(layer, effectivePin, want, pathNeedles([os.homedir(), work, forkNeedle, localNeedle, fork, src]))
  if (previous?.key === want) reportRebake(previous, manifest)
  fs.mkdirSync(STAGING, { recursive: true })
  fs.rmSync(TARGET, { recursive: true, force: true })
  fs.renameSync(layer, TARGET)
  console.log(`engine layer staged at ${TARGET} (${want}, ${effectivePin.version}): ${manifest.totals.files} files, ${manifest.totals.bytes} bytes`)
  if (local) {
    console.log(`staged directly from local directory ${src}`)
  } else if (archiveCommit) {
    console.log(`staged from verified monorepo runtime archive (${archiveCommit.slice(0, 12)})`)
  } else {
    console.log(`the clean worktree stays at ${src} for the next bake (git worktree remove it when done)`)
  }
}

main().catch((err) => {
  console.error(err.message || err)
  process.exit(1)
})
