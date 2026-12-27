// 맥에 실리는 채팅 엔진 층(D832) - Windows 의 층(`stage-engine.mjs`, D659)과 같은 굽기를 맥의 것으로, 맥이 아닌 기계에서 한다.
//
//   node scripts/mac/stage-engine.mjs [--ref <커밋>] [--pinned] [--work <폴더>] [--pnpm <pnpm 이나 그 폴더>] [--force]
//
// 원천은 언제나 이 저장소의 `<커밋>:runtime` 이다 - 아카이브로 뽑아 작업 폴더의 독립 git 트리에 푼다. 릴리스판은 `--pinned` 로 `desktop/engine.json` 의 커밋을 굽고, 시험판은
// 짓는 커밋의 엔진을 굽는다. 굽는 것은 `runtime/scripts/nabla/stage-engine-bundle.ts --target darwin-arm64` 이고 이 스크립트를 돌리는 Node 가 그것을 돌린다. 층에 실리는 것은 `mac.json` 이
// 고정한 macOS 의 같은 판이라 여기서 돌지 않는다. 그래서 네이티브 모듈이 올라오는지는 맥의 스모크가 잰다.
//
// 여기서 나온 층은 서명하기 전의 것이다. 서명은 Node 와 네이티브 모듈의 바이트를 바꾸므로 `seal.py` 가 매니페스트를 다시 쓴다(runtime/docs/nabla/interface.md 2a).
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { pathToFileURL } from 'node:url'

import {
  DESKTOP, ENGINE_MANIFEST, MAC_ENGINE_PLATFORM, REPO, STAGING, capture, checkEnginePin, checkLocalEngineDir, commandLine, engineBakeEnv, engineKey, engineManifestProblems, engineWorkProblem,
  findPnpm, gitLongPathsEnv, hashTree, hygieneRules, hygieneScan, parseArgs, prependPath, readJson, run, tarBin,
} from '../lib.mjs'
import { SPEC, unpack } from './lib.mjs'

const TARGET = path.join(STAGING, 'engine')
const BAKE_SCRIPT = path.join('scripts', 'nabla', 'stage-engine-bundle.ts')

// 구울 커밋과 그 엔진 판 - 굽기 규칙의 번호(`recipe`)는 두 판이 같은 것을 쓴다
export function enginePin(sha, pinned) {
  const pin = checkEnginePin(readJson(path.join(DESKTOP, 'engine.json')))
  if (pinned) return pin
  const { version } = JSON.parse(capture('git', ['show', `${sha}:runtime/apps/server/package.json`], { cwd: REPO }))
  return checkEnginePin({ ...pin, commit: sha, version: `${version}-nabla.${sha}` })
}

// 층이 매니페스트 · 고정한 판과 맞는가, 위생 규칙(release-hygiene.json)을 지키는가
export function layerProblems(layer, { pin, key, needles = [] }) {
  let manifest = null
  try {
    manifest = readJson(path.join(layer, ENGINE_MANIFEST))
  } catch {
    // 못 읽은 매니페스트는 engineManifestProblems 가 그 까닭으로 적는다
  }
  const problems = engineManifestProblems({ manifest, pin, node: SPEC.node, key, files: hashTree(layer), platform: MAC_ENGINE_PLATFORM })
  const rules = hygieneRules()
  const hits = hygieneScan(layer, {
    forbiddenPaths: [...rules.forbidden_paths, ...rules.engine_forbidden_paths],
    forbiddenStrings: [...rules.forbidden_strings, ...needles],
  })
  return [...problems, ...hits.map((hit) => `${hit.file}: ${hit.why}`)]
}

function requireSound(layer, wanted) {
  const problems = layerProblems(layer, wanted)
  if (!problems.length) return
  for (const problem of problems.slice(0, 30)) console.error(`  ${problem}`)
  throw new Error(`the macOS engine layer at ${layer} is not sound (${problems.length} problem(s))`)
}

// 그 커밋의 `runtime/` 을 독립 git 트리로 푼다 - 굽기가 "깨끗한 뿌리" 를 요구한다(`--source-commit`)
function unpackSource(commit, work, env) {
  const src = path.join(work, 'src')
  const tar = path.join(work, 'runtime.tar')
  fs.rmSync(src, { recursive: true, force: true })
  fs.mkdirSync(src, { recursive: true })
  run('git', ['-c', 'core.autocrlf=false', 'archive', '--format=tar', '-o', tar, `${commit}:runtime`], { cwd: REPO, env })
  run(tarBin(), ['-xf', tar, '-C', src])
  fs.rmSync(tar)
  const isolated = {
    ...Object.fromEntries(Object.entries(env).filter(([name]) => !name.toUpperCase().startsWith('GIT_'))),
    GIT_CONFIG_NOSYSTEM: '1', GIT_CONFIG_GLOBAL: path.join(work, 'no-global-gitconfig'),
    GIT_AUTHOR_NAME: 'nabla', GIT_AUTHOR_EMAIL: 'ci@nabla.invalid', GIT_COMMITTER_NAME: 'nabla', GIT_COMMITTER_EMAIL: 'ci@nabla.invalid',
  }
  const git = (...args) => run('git', ['-C', src, '-c', 'core.autocrlf=false', '-c', 'core.longpaths=true', ...args], { env: isolated })
  git('init', '-q', '-b', 'main')
  git('add', '-A')
  git('commit', '-q', '-m', `runtime archive ${commit}`)
  return src
}

export async function stageEngine({ sha, pinned = false, work = path.join(DESKTOP, 'build', 'mac-engine'), pnpm: givenPnpm, force = false }) {
  if (process.versions.node !== SPEC.node.version) throw new Error(`run this with Node ${SPEC.node.version} (desktop/mac.json), which bakes the layer; this is ${process.versions.node}`)
  const wrong = engineWorkProblem(work, { repo: REPO, fork: null })
  if (wrong) throw new Error(wrong)
  const pin = enginePin(sha, pinned)
  const key = engineKey(pin, SPEC.node, '', MAC_ENGINE_PLATFORM)
  // 이 기계의 자리가 층에 박히지 않았는가. GitHub 러너의 홈은 누구에게나 같고, 남이 거기서 지은 네이티브 모듈에 이미 적혀 있다
  const needles = [work, ...(process.env.GITHUB_ACTIONS === 'true' ? [] : [os.homedir()])].flatMap((dir) => [dir, dir.replace(/\\/g, '/'), dir.replace(/\\/g, '\\\\')])
  if (!force && fs.existsSync(path.join(TARGET, ENGINE_MANIFEST)) && readJson(path.join(TARGET, ENGINE_MANIFEST)).key === key) {
    requireSound(TARGET, { pin, key, needles })
    console.log(`the macOS engine layer is up to date (${key}, ${pin.version})`)
    return { pin, key }
  }

  fs.mkdirSync(work, { recursive: true })
  const env = engineBakeEnv(process.env, gitLongPathsEnv(process.env))
  const src = unpackSource(pin.commit, work, env)
  const { pnpmWanted } = checkLocalEngineDir(src, BAKE_SCRIPT)
  const layer = path.join(work, 'layer')
  fs.rmSync(layer, { recursive: true, force: true })
  await unpack(SPEC.node, path.join(work, 'node'), SPEC.node.members)
  fs.mkdirSync(path.join(layer, 'node'), { recursive: true })
  for (const member of SPEC.node.members) fs.renameSync(path.join(work, 'node', ...member.split('/')), path.join(layer, 'node', path.posix.basename(member)))
  fs.rmSync(path.join(work, 'node'), { recursive: true, force: true })

  const pnpm = findPnpm(process.env, givenPnpm)
  if (!pnpm) throw new Error(`pnpm ${pnpmWanted} was not found - put it on PATH or pass --pnpm`)
  Object.assign(env, prependPath(process.env, [path.dirname(process.execPath), path.dirname(pnpm)]))
  const runPnpm = (args) => {
    const line = commandLine(pnpm, args)
    return run(line.cmd, line.args, { ...line.opts, cwd: src, env })
  }
  const version = commandLine(pnpm, ['--version'])
  const found = capture(version.cmd, version.args, { ...version.opts, env }).trim()
  if (found !== pnpmWanted) throw new Error(`pnpm ${pnpmWanted} is required (runtime/package.json), found ${found} at ${pnpm}`)
  // 짓는 도구는 이 기계의 것이 돌고, 고지 목록은 깔린 꾸러미에서 읽으므로 맥의 꾸러미도 깐다. 설치 스크립트는 돌리지 않는다 - 네이티브 모듈은 모두 미리 지은 것이고, 이 일은
  // 비공개 소스가 있는 체크아웃 곁에서 돈다(release.yml 의 engine 잡은 그래서 체크아웃하지 않는다)
  runPnpm(['install', '--frozen-lockfile', '--ignore-scripts', '--prefer-offline', `--os=${process.platform},darwin`, `--cpu=${process.arch},arm64`])
  run(process.execPath, [BAKE_SCRIPT, '--target', MAC_ENGINE_PLATFORM, '--out', layer, '--engine-version', pin.version, '--key', key, '--source-commit', pin.commit], { cwd: src, env })

  requireSound(layer, { pin, key, needles })
  fs.rmSync(TARGET, { recursive: true, force: true })
  fs.renameSync(layer, TARGET)
  const { totals } = readJson(path.join(TARGET, ENGINE_MANIFEST))
  console.log(`the macOS engine layer is staged at ${TARGET} (${key}, ${pin.version}): ${totals.files} files, ${totals.bytes} bytes`)
  return { pin, key }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const args = parseArgs(process.argv.slice(2), { ref: 'HEAD', pinned: false, force: false }, ['ref', 'pinned', 'work', 'pnpm', 'force'])
  const sha = capture('git', ['rev-parse', '--verify', `${args.ref}^{commit}`], { cwd: REPO }).trim()
  stageEngine({ ...args, sha, ...(args.work ? { work: path.resolve(args.work) } : {}) }).catch((err) => {
    console.error(err.message || err)
    process.exit(1)
  })
}
