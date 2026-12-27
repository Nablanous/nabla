// 맥 앱 하나 짓기(D832) - Linux x64 에서. electron-builder 는 Windows 에서 맥 앱을 포장하지 않고, 맥은 재는 데만 쓴다(러너의 분이 열 배다).
//
//   node scripts/mac/build.mjs [--flavor test] [--version 0.0.1401] [--pnpm <pnpm 이나 그 폴더>]
//   node scripts/mac/build.mjs --flavor release          # GitHub Actions 의 러너에서만
//
// 순서는 Windows 의 `build.mjs` 와 같다: 파이썬 층, 엔진 층, 앱 층, 포장, 포장된 것과 스테이징의 대조와 위생. 그 뒤에 `seal.py` 가 서명하고 배포할 zip 을 낸다. 나오는 것은 `release/mac-<정체성>/`
// 의 넷이다: 서명하지 않은 앱의 zip(진짜 열쇠가 있는 기계에서 다시 서명할 원천), 서명한 zip, `latest-mac.yml`, 그리고 두 zip 의 원천인 폴더.
//
// 릴리스판의 엔진은 `desktop/engine.json` 의 핀이고 시험판의 엔진은 짓는 커밋의 것이다(`stage-engine.mjs`).
import crypto from 'node:crypto'
import fs from 'node:fs'
import { createRequire } from 'node:module'
import path from 'node:path'

import {
  DESKTOP, ENGINE_MANIFEST, REPO, STAGING, capture, checkVersion, compareTrees, engineBindingProblems, hygieneRules, hygieneScan, parseArgs, readJson, run, walk,
} from '../lib.mjs'
import { checkPacks } from '../bytecode.mjs'
import { SPEC, onThisMachine, unpack } from './lib.mjs'
import { layerProblems, stageEngine } from './stage-engine.mjs'
import { stageRuntime } from './stage-runtime.mjs'

const require = createRequire(import.meta.url)
const HERE = path.join(DESKTOP, 'scripts', 'mac')
const CONFIG = path.join(HERE, 'builder-config.cjs')
const SEAL = path.join(HERE, 'seal.py')
// 셸은 desktop/ 에서 그대로 실린다 - 커밋하지 않은 것이 실리지 않게(`build.mjs` 의 SHELL_PATHS 와 같은 까닭)
const SHELL_PATHS = ['src', 'mac', 'assets', 'scripts', 'package.json', 'package-lock.json', 'flavors.json', 'runtime.json', 'mac.json', 'release-hygiene.json', 'engine.json', 'notice-texts/manifest.json']

function requireCleanShell() {
  const dirty = capture('git', ['status', '--porcelain', '--ignored', '--untracked-files=all', '--', ...SHELL_PATHS.map((rel) => `desktop/${rel}`)], { cwd: REPO }).trim()
  if (dirty) throw new Error(`the shell is packed from desktop/ as it is on disk - commit or remove these first:\n${dirty}`)
}

function versionOf(app) {
  const text = fs.readFileSync(path.join(app, 'pyproject.toml'), 'utf8')
  return text.slice(text.indexOf('[project]')).match(/^version = "([^"]+)"$/m)[1]
}

// 실린 말 - Chromium 은 문법의 성에 따라 갈리는 글을 따로 둔다(`ko_FEMININE.lproj`). 같은 말로 센다
const languages = (dir) => [...new Set(fs.readdirSync(dir).flatMap((name) => name.match(/^(.+?)(?:_(?:FEMININE|MASCULINE|NEUTER))?\.lproj$/)?.[1] ?? []))].sort().join()

async function wrongFuses(app, wanted) {
  const { getCurrentFuseWire, FuseV1Options } = require('@electron/fuses')
  const wire = await getCurrentFuseWire(app)
  return Object.entries(wanted).filter(([key, on]) => wire[FuseV1Options[key[0].toUpperCase() + key.slice(1)]] !== (on ? '1' : '0').charCodeAt(0)).map(([key]) => key)
}

// 포장된 앱이 스테이징 · 정체성 · 위생 규칙과 맞는가 - 어긋난 것 목록
async function appProblems(app, config, { sha, pin, key }) {
  const resources = path.join(app, 'Contents', 'Resources')
  const frameworks = path.join(app, 'Contents', 'Frameworks')
  const electron = path.join(frameworks, 'Electron Framework.framework', 'Versions', 'A')
  const problems = []
  for (const dir of [resources, path.join(electron, 'Resources')]) {
    if (languages(dir) !== 'en,ko') problems.push(`unexpected languages in ${path.relative(app, dir)}: ${languages(dir)}`)
  }
  for (const layer of ['python', 'app', 'engine']) problems.push(...compareTrees(path.join(STAGING, layer), path.join(resources, layer)).map((diff) => `${layer}: ${diff}`))
  problems.push(...layerProblems(path.join(resources, 'engine'), { pin, key }))
  const asar = require('@electron/asar')
  const packaged = JSON.parse(asar.extractFile(path.join(resources, 'app.asar'), 'package.json').toString('utf8'))
  problems.push(...engineBindingProblems({ binding: packaged.nablaDesktop.engineLayer, manifestBytes: fs.readFileSync(path.join(resources, 'engine', ENGINE_MANIFEST)), ships: true }))
  const shell = asar.listPackage(path.join(resources, 'app.asar')).map((name) => name.replace(/\\/g, '/'))
  if (!shell.includes('/mac/menu.js')) problems.push('app.asar has no mac/menu.js')
  problems.push(...shell.filter((name) => !/^\/(?:package\.json$|(?:src|mac|node_modules)(?:\/|$))/.test(name)).map((name) => `app.asar carries ${name}`))
  problems.push(...(await wrongFuses(app, config.electronFuses)).map((fuse) => `the fuse ${fuse} is not what the build asked for`))
  // 링크가 있는 자리(프레임워크의 뿌리)는 걷지 않는다 - 그 링크가 가리키는 `Versions/A` 를 걷는다
  const rules = hygieneRules()
  const skills = readJson(path.join(STAGING, '.nabla-private-skills.json'))
  if (skills.commit !== sha) problems.push('the private skill list is of another commit')
  const inFrameworks = fs.readdirSync(frameworks).map((name) => path.join(frameworks, name, ...(name.endsWith('.framework') ? ['Versions', 'A'] : [])))
  for (const root of [resources, path.join(app, 'Contents', 'MacOS'), ...inFrameworks]) {
    const hits = hygieneScan(root, { forbiddenPaths: rules.forbidden_paths, forbiddenStrings: rules.forbidden_strings, privateSkillNames: skills.names })
    problems.push(...hits.map((hit) => `${path.relative(app, path.join(root, hit.file))}: ${hit.why}`))
  }
  return problems
}

// electron-updater 가 읽는 두 파일. 앱 안의 것은 어디서 찾을지, 앱 밖의 것은 무엇이 새 판인지 적는다. JSON 은 그대로 YAML 이다
const asYaml = (value) => JSON.stringify(value, null, 2) + '\n'

async function main() {
  const args = parseArgs(process.argv.slice(2), { flavor: 'test' }, ['flavor', 'version', 'pnpm'])
  checkVersion(args.version)
  const release = args.flavor === 'release'
  if (!release && args.flavor !== 'test') throw new Error(`unknown flavor: ${args.flavor}`)
  if (release && (process.env.GITHUB_ACTIONS !== 'true' || args.version !== undefined)) throw new Error('the release identity is built only on a CI runner, at the version of pyproject.toml')
  if (process.platform === 'win32') throw new Error('electron-builder does not pack a macOS app on Windows; use Linux x64 (the staging scripts next to this one do run here)')
  requireCleanShell()
  const sha = capture('git', ['rev-parse', '--verify', 'HEAD^{commit}'], { cwd: REPO }).trim()
  process.env.NABLA_DESKTOP_FLAVOR = args.flavor

  const host = await stageRuntime(sha)
  const engine = await stageEngine({ sha, pinned: release, pnpm: args.pnpm })
  run(process.execPath, [path.join(DESKTOP, 'scripts', 'stage-app.mjs'), '--ref', sha, '--target', 'darwin', '--host-python', host, ...(args.version ? ['--version', args.version] : [])])
  onThisMachine(path.join(STAGING, 'python'), host, (exe) => checkPacks(exe, path.join(STAGING, 'app')))

  const { artifactFor, macConfigFor } = require(CONFIG)
  const { name, publish } = readJson(path.join(DESKTOP, 'flavors.json'))[args.flavor]
  fs.mkdirSync(path.join(STAGING, 'mac'), { recursive: true })
  fs.writeFileSync(path.join(STAGING, 'mac', 'app-update.yml'), asYaml({ ...publish, updaterCacheDirName: `${name}-updater` }))
  const config = macConfigFor(args.flavor)
  const version = args.version || versionOf(path.join(STAGING, 'app'))
  const output = path.join(DESKTOP, config.directories.output)
  fs.rmSync(output, { recursive: true, force: true })
  const builder = require('electron-builder')
  await builder.build({
    projectDir: DESKTOP,
    targets: builder.Platform.MAC.createTarget(['dir'], builder.Arch.arm64),
    config: { extends: CONFIG, extraMetadata: { version } },
    publish: 'never',
  })

  const app = path.join(output, 'mac-arm64', `${config.productName}.app`)
  const problems = await appProblems(app, config, { sha, ...engine })
  if (problems.length) {
    for (const problem of problems.slice(0, 50)) console.error(`  ${problem}`)
    fs.rmSync(output, { recursive: true, force: true })
    throw new Error(`the packed app is not sound: ${problems.length} problem(s) (it was deleted)`)
  }

  const tool = SPEC.rcodesign[`${process.platform}-${process.arch}`]
  if (!tool) throw new Error(`no pinned rcodesign for ${process.platform}-${process.arch} in desktop/mac.json`)
  await unpack(tool, path.join(STAGING, 'rcodesign'), [tool.member])
  const zip = path.join(output, artifactFor(name))
  const unsigned = zip.replace(/\.zip$/, '-unsigned.zip')
  run(host, ['-X', 'utf8', '-B', SEAL, 'pack', app, unsigned])
  run(host, ['-X', 'utf8', '-B', SEAL, 'sign', unsigned, zip, '--rcodesign', path.join(STAGING, 'rcodesign', ...tool.member.split('/'))])

  const bytes = fs.readFileSync(zip)
  const file = { url: path.basename(zip), sha512: crypto.createHash('sha512').update(bytes).digest('base64'), size: bytes.length }
  const releaseDate = capture('git', ['show', '-s', '--format=%cI', sha], { cwd: REPO }).trim()
  fs.writeFileSync(path.join(output, 'latest-mac.yml'), asYaml({ version, files: [file], path: file.url, sha512: file.sha512, releaseDate }))
  for (const made of [unsigned, zip]) console.log(`${path.relative(DESKTOP, made)}  ${fs.statSync(made).size} bytes`)
  const files = [...walk(path.join(app, 'Contents', 'Resources'))]
  console.log(`Contents/Resources: ${files.length} files, ${files.reduce((total, item) => total + fs.statSync(item).size, 0)} bytes`)
  console.log(`built ${args.flavor} ${version} for macOS from ${sha.slice(0, 12)}`)
}

main().catch((err) => {
  console.error(err.stack || err.message || err)
  process.exit(1)
})
