// 엔진 층(WS14 채팅 엔진 데스크톱) 스테이징의 순수 함수 — 고정 파일 꼴 · 굽기 키 · 매니페스트 대조 · 굽기 환경 · pnpm 찾기 · 받기. `node --test desktop/test/*.test.mjs`.
// 실제 굽기(포크 worktree · 설치 · 빌드)는 여기서 돌지 않는다 — 그것은 `node desktop/scripts/stage-engine.mjs` 의 로컬 인수 실행이 잰다.
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import crypto from 'node:crypto'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { test } from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'

import {
  ENGINE_MANIFEST, ENGINE_PLATFORM, ENGINE_REPOSITORY_PENDING, ENGINE_REQUIRED_FILES, RUNTIME_WEB_INSTALL, capture, checkEnginePin, checkLocalEngineDir, checkNodeSpec,
  checkRuntimeSourceArchive, commandLine, downloadPath,
  downloadVerified, engineBakeEnv, engineCloneUrl, engineHealthProblems, engineKey, engineManifestProblems, engineRepositoryPending, engineStateProblems,
  engineWorkProblem, ensureEngineClone, findNpm, findPnpm, gitLongPathsEnv, hashTree, inspectRuntimeTar, isCloneUrl, normalizeEngineBasePath, pinOnForkMain, prependPath, resolveLocalEnginePin, run,
} from '../scripts/lib.mjs'

const here = path.dirname(fileURLToPath(import.meta.url))
const DESKTOP = path.join(here, '..')
const readJson = (rel) => JSON.parse(fs.readFileSync(path.join(DESKTOP, rel), 'utf8'))
const PIN = readJson('engine.json')
const NODE = readJson('runtime.json').node
const COMMIT = 'a'.repeat(40)
const sha = (text) => crypto.createHash('sha256').update(text).digest('hex')

function tree(t, files) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-engine-test-'))
  t.after(() => fs.rmSync(root, { recursive: true, force: true }))
  for (const [rel, text] of Object.entries(files)) {
    fs.mkdirSync(path.dirname(path.join(root, rel)), { recursive: true })
    fs.writeFileSync(path.join(root, rel), text)
  }
  return root
}

test('the tracked pins are well formed and the version names the pinned commit', () => {
  assert.equal(checkEnginePin(PIN), PIN)
  assert.ok(PIN.version.endsWith(`-nabla.${PIN.commit}`))
  assert.equal(checkNodeSpec(NODE), NODE)
  // 엔진 포크가 고정하고 검증한 판(engines.node) — 셸의 Electron 안 Node(24.21.0)가 아니다(설계 §2)
  assert.equal(NODE.version, '26.13.1')
})

test('a pin that names another commit, a build-metadata version or no recipe is refused', () => {
  const good = { commit: COMMIT, version: `0.1.9-nabla.${COMMIT}`, recipe: 1 }
  assert.equal(checkEnginePin(good), good)
  assert.throws(() => checkEnginePin({ ...good, commit: COMMIT.toUpperCase() }), /40 lowercase hex/)
  assert.throws(() => checkEnginePin({ ...good, commit: 'b'.repeat(40) }), /-nabla\.b{40}/)
  assert.throws(() => checkEnginePin({ ...good, version: `0.1.9+nabla.${COMMIT}` }), /version must be/)
  assert.throws(() => checkEnginePin({ ...good, version: `0.1.9-nabla.${COMMIT.slice(0, 12)}` }), /version must be/)
  assert.throws(() => checkEnginePin({ ...good, recipe: 0 }), /recipe/)
  assert.throws(() => checkEnginePin({ ...good, recipe: '1' }), /recipe/)
})

test('the Node entry must be the official zip with its two members and both digests', () => {
  assert.throws(() => checkNodeSpec(undefined), /no node entry/)
  assert.throws(() => checkNodeSpec({ ...NODE, url: 'https://example.test/node-v26.13.1-win-x64.zip' }), /official/)
  assert.throws(() => checkNodeSpec({ ...NODE, url: NODE.url.replace('26.13.1', '26.13.0') }), /official/)
  assert.throws(() => checkNodeSpec({ ...NODE, sha256: 'x' }), /node\.sha256/)
  assert.throws(() => checkNodeSpec({ ...NODE, exe_sha256: undefined }), /exe_sha256/)
  assert.throws(() => checkNodeSpec({ ...NODE, members: [...NODE.members, 'node-v26.13.1-win-x64/npm.cmd'] }), /members/)
})

test('the bake key follows every pinned input and nothing else', () => {
  const key = engineKey(PIN, NODE)
  assert.match(key, /^[0-9a-f]{16}$/)
  assert.equal(engineKey({ ...PIN }, { ...NODE }), key)
  for (const changed of [
    [{ ...PIN, commit: COMMIT }, NODE], [{ ...PIN, version: `${PIN.version}x` }, NODE], [{ ...PIN, recipe: PIN.recipe + 1 }, NODE],
    [PIN, { ...NODE, sha256: 'f'.repeat(64) }], [PIN, { ...NODE, exe_sha256: 'f'.repeat(64) }], [PIN, { ...NODE, url: `${NODE.url}?` }],
  ]) {
    assert.notEqual(engineKey(...changed), key)
  }
  // _note 같은 설명은 층의 바이트를 바꾸지 않는다
  assert.equal(engineKey({ ...PIN, _note: 'other' }, NODE), key)
})

function goodLayer(t) {
  const files = Object.fromEntries(ENGINE_REQUIRED_FILES.map((rel) => [rel, `content of ${rel}`]))
  const root = tree(t, files)
  const pin = { commit: COMMIT, version: `0.1.9-nabla.${COMMIT}`, recipe: 1 }
  const node = { ...NODE, exe_sha256: sha(files['node/node.exe']) }
  const manifest = {
    schema: 1, commit: pin.commit, version: pin.version, dirty: false, key: 'k'.repeat(16), platform: ENGINE_PLATFORM,
    rebrand: { map: 'a'.repeat(64), check: 'pass' },
    node: { version: node.version, sha256: node.exe_sha256 },
    totals: { files: ENGINE_REQUIRED_FILES.length, bytes: 0 },
    files: Object.fromEntries(Object.entries(files).map(([rel, text]) => [rel, sha(text)])),
  }
  fs.writeFileSync(path.join(root, ENGINE_MANIFEST), JSON.stringify(manifest))
  return { root, pin, node, manifest, key: manifest.key }
}

test('a layer that matches its manifest and the pins passes', (t) => {
  const { root, pin, node, manifest, key } = goodLayer(t)
  assert.deepEqual(engineManifestProblems({ manifest, pin, node, key, files: hashTree(root) }), [])
})

test('a changed, missing or unlisted file, a dirty bake or another Node is refused', (t) => {
  const layer = goodLayer(t)
  const check = (overrides = {}) => engineManifestProblems({ ...layer, files: hashTree(layer.root), ...overrides })

  fs.writeFileSync(path.join(layer.root, 'server', 'package.json'), 'edited after the bake')
  assert.deepEqual(check(), ['changed since the bake: server/package.json'])
  fs.writeFileSync(path.join(layer.root, 'server', 'package.json'), 'content of server/package.json')

  fs.writeFileSync(path.join(layer.root, 'server', 'extra.js'), 'not baked')
  assert.deepEqual(check(), ['not in the manifest: server/extra.js'])
  fs.rmSync(path.join(layer.root, 'server', 'extra.js'))

  fs.rmSync(path.join(layer.root, 'node', 'LICENSE'))
  assert.deepEqual(check(), ['missing: node/LICENSE'])
  fs.writeFileSync(path.join(layer.root, 'node', 'LICENSE'), 'content of node/LICENSE')

  assert.match(check({ manifest: { ...layer.manifest, dirty: true } }).join('\n'), /manifest dirty/)
  assert.match(check({ manifest: { ...layer.manifest, version: '0.1.9' } }).join('\n'), /manifest version/)
  const { rebrand: _noRebrand, ...withoutRebrand } = layer.manifest
  assert.match(check({ manifest: withoutRebrand }).join('\n'), /manifest rebrand\.check/)
  assert.match(check({ manifest: { ...layer.manifest, rebrand: { map: 'a'.repeat(64), check: 'fail' } } }).join('\n'), /manifest rebrand\.check/)
  assert.match(check({ key: 'other' }).join('\n'), /manifest key/)
  assert.match(check({ node: { ...layer.node, exe_sha256: 'f'.repeat(64) } }).join('\n'), /node\.sha256[\s\S]*node\/node\.exe sha256/)
  const { 'server/apps/server/dist/bin.mjs': _dropped, ...withoutEntry } = layer.manifest.files
  assert.match(check({ manifest: { ...layer.manifest, files: withoutEntry } }).join('\n'), /required file not in the layer: server\/apps\/server\/dist\/bin\.mjs/)
  assert.deepEqual(engineManifestProblems({ ...layer, manifest: null, files: new Map() }), ['the layer has no readable manifest'])
})

test('the layer hash skips only the manifest at the root and refuses a link', (t) => {
  const root = tree(t, { [ENGINE_MANIFEST]: '{}', 'server/.nabla-engine.json': 'nested', 'node/node.exe': 'abc' })
  assert.deepEqual([...hashTree(root).entries()].sort(), [
    ['node/node.exe', 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad'],
    ['server/.nabla-engine.json', sha('nested')],
  ])
  // 접합점은 Windows 에서 권한 없이 만들어지고 다른 링크처럼 설치 파일이 싣지 못한다
  fs.symlinkSync(path.join(root, 'node'), path.join(root, 'server', 'linked'), 'junction')
  assert.throws(() => hashTree(root), /symbolic link/)
})

test('the bake environment drops what must not reach the build, whatever its case', () => {
  const env = engineBakeEnv({
    Path: 'C:\\Windows', KEEP: 'kept', T3CODE_HOME: 'C:\\live', t3code_port: '3773', NABLAENGINE_HOME: 'C:\\live', nablaengine_port: '43773', NABLA_EMBED_SECRET_FILE: 'C:\\secret',
    VITE_HTTP_URL: 'http://127.0.0.1:3773', EXPO_PUBLIC_X: 'x', NODE_OPTIONS: '--inspect', node_path: 'C:\\x', ELECTRON_RUN_AS_NODE: '1',
    TRANSCRIBE_LIBRARY: 'C:\\other.dll', npm_config_registry: 'https://registry.example.test', NPM_TOKEN: 't', UNSET: undefined,
  }, { APP_VERSION: 'v', path: 'C:\\node;C:\\Windows' })
  assert.deepEqual(env, { KEEP: 'kept', APP_VERSION: 'v', path: 'C:\\node;C:\\Windows' })
})

test('the pinned Node goes first on PATH and git gets long paths without touching any config file', () => {
  assert.deepEqual(prependPath({ Path: 'C:\\a' }, ['C:\\node', 'C:\\pnpm']), { Path: ['C:\\node', 'C:\\pnpm', 'C:\\a'].join(path.delimiter) })
  assert.deepEqual(prependPath({}, ['C:\\node']), { PATH: 'C:\\node' })
  assert.deepEqual(gitLongPathsEnv({}), { GIT_CONFIG_COUNT: '1', GIT_CONFIG_KEY_0: 'core.longpaths', GIT_CONFIG_VALUE_0: 'true' })
  // 사람이 이미 GIT_CONFIG_* 로 준 설정은 그대로 두고 뒤에 붙인다
  assert.deepEqual(gitLongPathsEnv({ GIT_CONFIG_COUNT: '2' }), { GIT_CONFIG_COUNT: '3', GIT_CONFIG_KEY_2: 'core.longpaths', GIT_CONFIG_VALUE_2: 'true' })
})

test('pnpm is found as an executable or a cmd shim, and a shim runs through cmd.exe', (t) => {
  const exeDir = tree(t, { 'pnpm.exe': '', 'pnpm.cmd': '' })
  const cmdDir = tree(t, { 'pnpm.cmd': '' })
  const env = { Path: [cmdDir, exeDir].join(path.delimiter) }
  const find = (from, given) => findPnpm(from, given, 'win32')
  assert.equal(find(env), path.join(cmdDir, 'pnpm.cmd'))
  assert.equal(find({ Path: exeDir }), path.join(exeDir, 'pnpm.exe'))
  assert.equal(find(env, exeDir), path.join(exeDir, 'pnpm.exe'))
  assert.equal(find(env, path.join(cmdDir, 'pnpm.cmd')), path.join(cmdDir, 'pnpm.cmd'))
  assert.equal(find(env, path.join(cmdDir, 'missing.exe')), null)
  assert.equal(find({ Path: os.tmpdir() + path.delimiter }), null)
  // 맥판을 짓는 Linux(D832)에서는 이름이 `pnpm` 이고, 그 길에 섞인 Windows 의 것은 고르지 않는다
  const plain = tree(t, { pnpm: '' })
  assert.equal(findPnpm({ PATH: [cmdDir, plain].join(path.delimiter) }, undefined, 'linux'), path.join(plain, 'pnpm'))
  assert.equal(findPnpm({ PATH: cmdDir }, undefined, 'linux'), null)

  assert.deepEqual(commandLine('C:\\tools\\pnpm.exe', ['--version']), { cmd: 'C:\\tools\\pnpm.exe', args: ['--version'], opts: {} })
  const shim = commandLine('C:\\tools\\pnpm.cmd', ['install', '--frozen-lockfile'])
  // `/s` 는 첫 따옴표와 마지막 따옴표를 걷는다 — 줄 전체를 한 겹 더 싸야 경로의 따옴표가 남는다(node 의 shell: true 와 같은 꼴)
  assert.deepEqual(shim.args, ['/d', '/v:off', '/s', '/c', '""C:\\tools\\pnpm.cmd" install --frozen-lockfile"'])
  assert.deepEqual(shim.opts, { windowsVerbatimArguments: true })
})

test('build commands always pass paths as literal arguments', () => {
  const file = path.resolve('a & b', 'a file (1).json')
  const args = ['-p', 'process.argv[1]', file]
  const opts = { shell: true, encoding: 'utf8', stdio: 'pipe' }
  assert.equal(run(process.execPath, args, opts).stdout.trim(), file)
  assert.equal(capture(process.execPath, args, opts).trim(), file)
})

test('npm comes from PATH and cmd shims only take fixed build arguments', (t) => {
  const dir = tree(t, { 'npm.cmd': '', npm: '' })
  assert.equal(findNpm({ Path: dir }, 'win32'), path.join(dir, 'npm.cmd'))
  assert.equal(findNpm({ PATH: dir }, 'linux'), path.join(dir, 'npm'))
  assert.doesNotThrow(() => commandLine('pnpm.cmd', RUNTIME_WEB_INSTALL))
  assert.throws(() => commandLine('npm.cmd', ['ci', 'a&b']), /unsafe/)
  assert.throws(() => commandLine('C:\\%tools%\\npm.cmd', ['run', 'build']), /unsafe/)
  assert.throws(() => commandLine('a"b.cmd', ['ci']), /unsafe/)
})

test('a cmd shim in a folder whose name has a space runs with its arguments', { skip: process.platform === 'win32' ? false : 'runs cmd.exe' }, () => {
  // corepack 의 pnpm 은 `C:\Program Files\nodejs\pnpm.cmd` 다
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla pnpm shim '))
  try {
    const shim = path.join(dir, 'pnpm.cmd')
    fs.writeFileSync(shim, '@echo off\r\necho shim:%*\r\n')
    const line = commandLine(shim, ['install', '--frozen-lockfile'])
    const res = spawnSync(line.cmd, line.args, { ...line.opts, encoding: 'utf8', windowsHide: true })
    assert.equal(res.status, 0, res.stderr)
    assert.equal(res.stdout.trim(), 'shim:install --frozen-lockfile')
  } finally {
    fs.rmSync(dir, { recursive: true, force: true })
  }
})

const gitMissing = spawnSync('git', ['--version'], { encoding: 'utf8', windowsHide: true }).status !== 0

test('the bake tells whether the engine pin is on the fork\'s main', { skip: gitMissing && 'git is not on PATH' }, () => {
  // 버리는 저장소 — 이 기계의 git 설정 · 물려받은 GIT_* 이름 없이 짓는다
  const repo = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-fork-main-'))
  const env = Object.fromEntries(Object.entries(process.env).filter(([name]) => !name.toUpperCase().startsWith('GIT_')))
  Object.assign(env, { GIT_CONFIG_GLOBAL: path.join(repo, 'no-global-config'), GIT_CONFIG_NOSYSTEM: '1', GIT_AUTHOR_NAME: 'test', GIT_AUTHOR_EMAIL: 'test@example.invalid',
    GIT_COMMITTER_NAME: 'test', GIT_COMMITTER_EMAIL: 'test@example.invalid' })
  const git = (...args) => {
    const res = spawnSync('git', ['-C', repo, ...args], { env, encoding: 'utf8', windowsHide: true })
    assert.equal(res.status, 0, res.stderr)
    return res.stdout.trim()
  }
  try {
    git('init', '-q', '-b', 'main')
    git('commit', '-q', '--allow-empty', '-m', 'first')
    const first = git('rev-parse', 'HEAD')
    git('checkout', '-q', '-b', 'desktop-bundle')
    git('commit', '-q', '--allow-empty', '-m', 'only on the branch')
    const branchOnly = git('rev-parse', 'HEAD')
    git('checkout', '-q', 'main')
    git('commit', '-q', '--allow-empty', '-m', 'a later fix on main')
    assert.equal(pinOnForkMain(repo, first, env), true)
    assert.equal(pinOnForkMain(repo, branchOnly, env), false)
    git('branch', '-q', '-m', 'main', 'trunk')
    assert.equal(pinOnForkMain(repo, first, env), null)                                 // main 이 없으면 묻지 않은 것이다
  } finally {
    fs.rmSync(repo, { recursive: true, force: true })
  }
})

test('the work folder stays out of the fork and, inside this checkout, under the ignored desktop/build', () => {
  const root = process.platform === 'win32' ? 'C:\\' : '/'
  const repo = path.resolve(path.join(root, 'checkout'))
  const fork = path.resolve(path.join(root, 'fork'))
  assert.equal(engineWorkProblem(path.join(repo, 'desktop', 'build', 'engine-bake'), { repo, fork }), null)
  assert.equal(engineWorkProblem(path.resolve(path.join(root, 'scratch', 'bake')), { repo, fork }), null)
  assert.match(engineWorkProblem(path.join(fork, 'bake'), { repo, fork }), /must not contain each other/)
  assert.match(engineWorkProblem(path.resolve(root), { repo, fork }), /must not contain each other/)
  assert.match(engineWorkProblem(path.join(repo, 'desktop', 'scripts'), { repo, fork }), /under desktop\/build/)
  assert.match(engineWorkProblem(path.join(repo, 'desktop', 'build'), { repo, fork }), /under desktop\/build/)
  assert.match(engineWorkProblem(repo, { repo, fork: null }), /under desktop\/build/)
  assert.match(engineWorkProblem(path.resolve(root), { repo, fork: null }), /must not contain this checkout/)
})

test('a download lands under its folder only by a plain name and only with the pinned sha256', async (t) => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-engine-download-'))
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }))
  assert.equal(downloadPath(NODE.url, dir), path.join(dir, 'node-v26.13.1-win-x64.zip'))
  // 인코딩한 구분자는 풀고 나서 마지막 조각만 쓴다 - 폴더 밖으로 나가지 못한다
  assert.equal(downloadPath('https://example.test/a/..%2F..%2Fevil.zip', dir), path.join(dir, 'evil.zip'))
  assert.equal(downloadPath('https://example.test/a/%5C..%5Cevil.zip', dir), path.join(dir, 'evil.zip'))
  assert.throws(() => downloadPath('https://example.test/a/evil%20name.zip', dir), /refusing/)
  assert.throws(() => downloadPath('https://example.test/', dir), /refusing/)

  // data: 주소라 네트워크도 포트도 쓰지 않는다
  const body = 'node zip bytes'
  const url = `data:application/octet-stream;base64,${Buffer.from(body).toString('base64')}`
  const dest = path.join(dir, 'node.zip')
  await assert.rejects(downloadVerified(url, dest, 'f'.repeat(64)), /sha256 mismatch/)
  assert.equal(fs.existsSync(dest), false)
  assert.equal(fs.existsSync(`${dest}.part`), false)
  assert.equal(await downloadVerified(url, dest, sha(body)), true)
  assert.equal(fs.readFileSync(dest, 'utf8'), body)
  // 맞는 파일이 이미 있으면 다시 받지 않는다
  assert.equal(await downloadVerified('data:,ignored', dest, sha(body)), false)
})

test('stage-engine bakes from a detached worktree with the layer\'s Node and checks before it replaces the staging', () => {
  const stage = fs.readFileSync(path.join(DESKTOP, 'scripts', 'stage-engine.mjs'), 'utf8')
  assert.match(stage, /'worktree', 'add', '--detach', src, PIN\.commit/)
  assert.match(stage, /pinOnForkMain\(fork, PIN\.commit, gitEnv\) === false/)          // 가지에만 있는 핀은 굽되 알린다
  assert.match(stage, /\['install', '--frozen-lockfile', '--prefer-offline'\]/)
  assert.match(stage, /BAKE_SCRIPT, '--out', layer, '--engine-version', effectivePin\.version, '--key', want/)
  assert.match(stage, /'--base-path', basePath/)
  assert.match(stage, /run\(nodeExe, bakeArgs, \{ cwd: src, env \}\)/)
  const validateIdx = stage.indexOf('validateSourceOptions(args)')
  const cacheIdx = stage.indexOf('const previous = readManifest(TARGET)')
  assert.ok(validateIdx > 0 && cacheIdx > validateIdx, 'source option conflicts are validated before cache lookup')
  const verify = stage.indexOf('const manifest = verifyLayer(layer')
  const swap = stage.indexOf('fs.renameSync(layer, TARGET)')
  assert.ok(verify > 0 && swap > verify, 'the staged layer is replaced only after the manifest and hygiene checks')
  assert.match(stage, /hygieneScan\(root, \{\s*forbiddenPaths: \[\.\.\.hygiene\.forbidden_paths, \.\.\.hygiene\.engine_forbidden_paths\]/)
})

// ── 공개 엔진 저장소에서 굽기(S5 · WS14-R, D665 · D683) ──────────────────────────────────────────────────────────────────
test('the pin names the public engine repository in one place and has no pending repository_status', () => {
  assert.equal(PIN.repository, 'Nablanous/nabla-engine')
  assert.equal(PIN.repository_status, undefined)
  assert.equal(engineRepositoryPending(PIN), false)
  assert.equal(engineCloneUrl(PIN), 'https://github.com/Nablanous/nabla-engine.git')
  // 표지 줄이 있으면 pending 으로 판정한다
  const pending = checkEnginePin({ ...PIN, repository_status: ENGINE_REPOSITORY_PENDING })
  assert.equal(engineRepositoryPending(pending), true)
  assert.equal(engineRepositoryPending({ commit: COMMIT }), true)
})

test('a repository name, its status and clone URLs are checked before anything is fetched', () => {
  const good = { commit: COMMIT, version: `0.1.9-nabla.${COMMIT}`, recipe: 1 }
  assert.equal(checkEnginePin({ ...good, repository: 'Org-1/repo.name_x' }).repository, 'Org-1/repo.name_x')
  for (const bad of ['org', 'org/repo/extra', '-org/repo', 'org/.hidden', 'org/re po', 'https://github.com/org/repo', 'org/repo;rm', 7]) {
    assert.throws(() => checkEnginePin({ ...good, repository: bad }), /repository must look like/, String(bad))
  }
  assert.throws(() => checkEnginePin({ ...good, repository: 'org/repo', repository_status: 'chosen' }), /repository_status/)
  assert.throws(() => checkEnginePin({ ...good, repository_status: ENGINE_REPOSITORY_PENDING }), /needs a repository/)
  assert.throws(() => engineCloneUrl(good), /names no engine repository/)
  for (const url of ['https://github.com/org/repo.git', 'ssh://git@github.com/org/repo.git', 'git@github.com:org/repo.git', 'file:///C:/x/repo']) {
    assert.equal(isCloneUrl(url), true, url)
  }
  for (const not of ['C:\\Users\\me\\fork', '/home/me/fork', 'ext::sh -c evil', 'http://github.com/org/repo', 'https://github.com/a b', '--upload-pack=x', undefined, true]) {
    assert.equal(isCloneUrl(not), false, String(not))
  }
  assert.throws(() => ensureEngineClone({ url: 'ext::sh -c evil', dir: path.join(os.tmpdir(), 'never'), commit: COMMIT }), /not a clone URL/)
})

test('the engine source is cloned bare from a URL, fetched again only from the same URL, and must hold the pin',
  { skip: gitMissing && 'git is not on PATH' }, () => {
    const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-engine-clone-'))
    const upstream = path.join(scratch, 'upstream')
    const env = Object.fromEntries(Object.entries(process.env).filter(([name]) => !name.toUpperCase().startsWith('GIT_')))
    Object.assign(env, { GIT_CONFIG_GLOBAL: path.join(scratch, 'no-global-config'), GIT_CONFIG_NOSYSTEM: '1', GIT_AUTHOR_NAME: 'test',
      GIT_AUTHOR_EMAIL: 'test@example.invalid', GIT_COMMITTER_NAME: 'test', GIT_COMMITTER_EMAIL: 'test@example.invalid' })
    const git = (cwd, ...args) => {
      const res = spawnSync('git', ['-C', cwd, ...args], { env, encoding: 'utf8', windowsHide: true })
      assert.equal(res.status, 0, res.stderr)
      return res.stdout.trim()
    }
    try {
      fs.mkdirSync(upstream)
      git(upstream, 'init', '-q', '-b', 'main')
      fs.writeFileSync(path.join(upstream, 'package.json'), '{"packageManager":"pnpm@12.14.0"}\n')
      git(upstream, 'add', 'package.json')
      git(upstream, 'commit', '-q', '-m', 'first')
      const first = git(upstream, 'rev-parse', 'HEAD')
      // 가지 끝에 없는 커밋 - 클론이 가지만 받으면 빠지므로 그 커밋 하나를 따로 받아 와야 한다
      git(upstream, 'checkout', '-q', '-b', 'side')
      git(upstream, 'commit', '-q', '--allow-empty', '-m', 'side only')
      const sideOnly = git(upstream, 'rev-parse', 'HEAD')
      git(upstream, 'checkout', '-q', 'main')
      git(upstream, 'branch', '-q', '-D', 'side')
      // file 전송이 닿지 않는 커밋의 SHA 요청을 받게 한다(GitHub 은 닿을 수 있는 커밋만 받는다 - 여기서는 지운 가지의 것을 흉내 낸다)
      git(upstream, 'config', 'uploadpack.allowAnySHA1InWant', 'true')
      const url = pathToFileURL(upstream).href
      const dir = path.join(scratch, 'bake', 'source.git')
      assert.equal(ensureEngineClone({ url, dir, commit: first, env }), dir)
      assert.equal(git(dir, 'rev-parse', '--is-bare-repository'), 'true')
      assert.equal(pinOnForkMain(dir, first, env), true)
      // 새 커밋은 다시 부를 때 fetch 로 들어온다(같은 주소)
      git(upstream, 'commit', '-q', '--allow-empty', '-m', 'second')
      const second = git(upstream, 'rev-parse', 'HEAD')
      ensureEngineClone({ url, dir, commit: second, env })
      assert.equal(git(dir, 'rev-parse', 'refs/heads/main'), second)
      assert.equal(ensureEngineClone({ url, dir, commit: sideOnly, env }), dir)
      assert.equal(git(dir, 'cat-file', '-t', sideOnly), 'commit')
      // 다른 주소의 클론 자리 · bare 가 아닌 폴더 · 없는 커밋은 거절한다
      const other = path.join(scratch, 'other')
      fs.mkdirSync(other)
      git(other, 'init', '-q', '-b', 'main')
      assert.throws(() => ensureEngineClone({ url: pathToFileURL(other).href, dir, commit: first, env }), /is a clone of/)
      assert.throws(() => ensureEngineClone({ url, dir: other, commit: first, env }), /not a bare clone/)
      assert.throws(() => ensureEngineClone({ url, dir, commit: 'f'.repeat(40), env }), /is not in/)
    } finally {
      fs.rmSync(scratch, { recursive: true, force: true })
    }
  })

test('stage-engine --clone refuses conflicting options and guards against a pending repository before fetching', () => {
  const work = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-engine-pending-'))
  try {
    const script = path.join(DESKTOP, 'scripts', 'stage-engine.mjs')
    const both = spawnSync(process.execPath, [script, '--clone', '--fork', work, '--source-only', '--work', work], { encoding: 'utf8', windowsHide: true })
    assert.equal(both.status, 1)
    assert.match(both.stderr, /give --fork or --clone, not both/)
    assert.deepEqual(fs.readdirSync(work), [])
    const source = fs.readFileSync(script, 'utf8')
    assert.match(source, /if \(engineRepositoryPending\(PIN\)\)/)
    assert.match(source, /so --clone has nothing to clone yet/)
  } finally {
    fs.rmSync(work, { recursive: true, force: true })
  }
})

test('the release smoke judges the engine by the supervisor state and the engine health, asking only a loopback origin', () => {
  const version = `0.1.9-nabla.${COMMIT}`
  const state = { pid: 4242, port: 47221, origin: 'http://127.0.0.1:47221', version }
  assert.deepEqual(engineStateProblems(state, version), [])
  assert.deepEqual(engineStateProblems(null, version), ['the supervisor wrote no engine state'])
  assert.equal(engineStateProblems({ ...state, origin: 'http://example.test:47221' }, version).length, 1)
  assert.equal(engineStateProblems({ ...state, origin: 'http://127.0.0.1:47221/evil' }, version).length, 1)
  assert.equal(engineStateProblems({ ...state, pid: 0 }, version).length, 1)
  assert.equal(engineStateProblems({ ...state, version: 'other' }, version).length, 1)
  const health = { ok: true, product: 'Nabla', version, instance: 'synthetic-instance' }
  assert.deepEqual(engineHealthProblems(health, version), [])
  assert.equal(engineHealthProblems(null, version).length, 1)
  assert.equal(engineHealthProblems({ ...health, ok: false }, version).length, 1)
  assert.equal(engineHealthProblems({ ...health, product: 'Other' }, version).length, 1)
  assert.equal(engineHealthProblems({ ...health, version: 'old' }, version).length, 1)
  const smoke = fs.readFileSync(path.join(DESKTOP, 'scripts', 'release-smoke.mjs'), 'utf8')
  // 출처를 잰 뒤에만 그 주소로 묻는다 - 상태 파일 판정이 건강 요청보다 먼저다
  assert.ok(smoke.indexOf('engineStateProblems(state, engineVersion)') < smoke.indexOf('engineHealth(engineOrigin)'))
  assert.match(smoke, /--engine must be true or false/)
  assert.match(smoke, /the chat engine to stop with the app/)
})

// ── 모노레포 로컬 런타임 스테이징(--local, D685 M2) ──────────────────────────────────────────────────────────────────────
test('checkLocalEngineDir validates a clean local runtime directory without needing git', (t) => {
  const good = tree(t, {
    'package.json': JSON.stringify({ name: 'nabla-runtime', packageManager: 'pnpm@12.14.0' }),
    'scripts/nabla/stage-engine-bundle.ts': '// bake script\n',
  })
  const out = checkLocalEngineDir(good)
  assert.deepEqual(out, { src: path.resolve(good), pnpmWanted: '12.14.0' })
  assert.throws(() => checkLocalEngineDir('https://github.com/Nablanous/nabla-engine.git'), /not a clone URL/)
  assert.throws(() => checkLocalEngineDir(path.join(good, 'missing')), /does not exist/)
  fs.writeFileSync(path.join(good, '.env'), 'SECRET=1\n')
  assert.throws(() => checkLocalEngineDir(good), /\.env.*would feed the engine build/)
  fs.rmSync(path.join(good, '.env'))
  fs.writeFileSync(path.join(good, 'package.json'), JSON.stringify({ name: 'nabla-runtime' }))
  assert.throws(() => checkLocalEngineDir(good), /does not pin pnpm/)
})

test('stage-engine --local stages a local monorepo directory directly and rejects conflicting flags', () => {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-engine-local-'))
  const localDir = path.join(scratch, 'runtime')
  const work = path.join(scratch, 'work')
  try {
    fs.mkdirSync(path.join(localDir, 'scripts', 'nabla'), { recursive: true })
    fs.mkdirSync(work, { recursive: true })
    fs.writeFileSync(path.join(localDir, 'package.json'), JSON.stringify({ name: 'nabla-runtime', packageManager: 'pnpm@12.14.0' }))
    fs.writeFileSync(path.join(localDir, 'scripts', 'nabla', 'stage-engine-bundle.ts'), '// synthetic bake\n')
    const script = path.join(DESKTOP, 'scripts', 'stage-engine.mjs')
    const conflict = spawnSync(process.execPath, [script, '--local', localDir, '--fork', localDir, '--source-only', '--work', work], {
      encoding: 'utf8', windowsHide: true,
    })
    assert.equal(conflict.status, 1)
    assert.match(conflict.stderr, /give only one of --local, --fork, or --clone/)
    if (process.platform === 'win32' && process.arch === 'x64') {
      const ok = spawnSync(process.execPath, [script, '--local', localDir, '--source-only', '--work', work], {
        encoding: 'utf8', windowsHide: true,
      })
      assert.equal(ok.status, 0, ok.stderr)
      assert.match(ok.stdout, /local engine source ready at .*pins pnpm 12\.14\.0/)
      // No git clone or worktree was created in work
      assert.deepEqual(fs.readdirSync(work), [])
    }
    const build = fs.readFileSync(path.join(DESKTOP, 'scripts', 'build.mjs'), 'utf8')
    assert.match(build, /'engine-local': 'local'/)
    assert.match(build, /'engine-base-path': 'base-path'/)
  } finally {
    fs.rmSync(scratch, { recursive: true, force: true })
  }
})

test('normalizeEngineBasePath and engineKey distinguish root vs mounted base paths', () => {
  assert.equal(normalizeEngineBasePath(undefined), '')
  assert.equal(normalizeEngineBasePath(''), '')
  assert.equal(normalizeEngineBasePath('/'), '')
  assert.equal(normalizeEngineBasePath('/api/runtime/'), '/api/runtime')
  assert.equal(normalizeEngineBasePath('/my~mount'), '/my~mount')
  for (const bad of [
    'api/runtime', '//evil', '/api/runtime//', '/api/runtime/../x', '/a..b', '/api/runtime?x=1',
    '/api/runtime#frag', '/api/runtime;x', '/api:80/runtime', '/api runtime', '/api', '/ws', '/oauth', '/mcp',
  ]) {
    assert.throws(() => normalizeEngineBasePath(bad), /base path/, bad)
  }
  const rootKey = engineKey(PIN, NODE)
  assert.equal(engineKey(PIN, NODE, ''), rootKey)
  assert.equal(engineKey(PIN, NODE, '/'), rootKey)
  const mountedKey = engineKey(PIN, NODE, '/api/runtime')
  assert.notEqual(mountedKey, rootKey)
  assert.equal(engineKey(PIN, NODE, '/api/runtime/'), mountedKey)
})

test('resolveLocalEnginePin derives effective commit/version/key matching monorepo HEAD and manifest checks',
  { skip: gitMissing && 'git is not on PATH' }, (t) => {
    const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-engine-local-pin-'))
    const env = Object.fromEntries(Object.entries(process.env).filter(([name]) => !name.toUpperCase().startsWith('GIT_')))
    Object.assign(env, {
      GIT_CONFIG_GLOBAL: path.join(scratch, 'no-global-config'),
      GIT_CONFIG_NOSYSTEM: '1',
      GIT_AUTHOR_NAME: 'test',
      GIT_AUTHOR_EMAIL: 'test@example.invalid',
      GIT_COMMITTER_NAME: 'test',
      GIT_COMMITTER_EMAIL: 'test@example.invalid',
    })
    const git = (...args) => {
      const res = spawnSync('git', ['-C', scratch, ...args], { env, encoding: 'utf8', windowsHide: true })
      assert.equal(res.status, 0, res.stderr)
      return res.stdout.trim()
    }
    try {
      git('init', '-q', '-b', 'main')
      const localRuntime = path.join(scratch, 'runtime')
      fs.mkdirSync(path.join(localRuntime, 'apps', 'server'), { recursive: true })
      fs.writeFileSync(path.join(localRuntime, 'apps', 'server', 'package.json'), JSON.stringify({ name: '@nabla-engine/server', version: '0.2.3' }))
      git('add', '.')
      git('commit', '-q', '-m', 'monorepo runtime commit')
      const monorepoHead = git('rev-parse', 'HEAD')
      assert.notEqual(monorepoHead, PIN.commit)

      const localPin = resolveLocalEnginePin(localRuntime, PIN, env)
      assert.equal(localPin.commit, monorepoHead)
      assert.equal(localPin.version, `0.2.3-nabla.${monorepoHead}`)
      const localKey = engineKey(localPin, NODE, '/api/runtime')
      assert.notEqual(localKey, engineKey(PIN, NODE))

      // A baked layer produced from the local monorepo HEAD passes engineManifestProblems cleanly.
      const files = Object.fromEntries(ENGINE_REQUIRED_FILES.map((rel) => [rel, `local-${rel}`]))
      const layerRoot = tree(t, files)
      const node = { ...NODE, exe_sha256: sha(files['node/node.exe']) }
      const manifest = {
        schema: 1,
        commit: localPin.commit,
        version: localPin.version,
        dirty: false,
        key: localKey,
        platform: ENGINE_PLATFORM,
        rebrand: { map: 'a'.repeat(64), check: 'pass' },
        node: { version: node.version, sha256: node.exe_sha256 },
        totals: { files: ENGINE_REQUIRED_FILES.length, bytes: 0 },
        files: Object.fromEntries(Object.entries(files).map(([rel, text]) => [rel, sha(text)])),
      }
      assert.deepEqual(
        engineManifestProblems({ manifest, pin: localPin, node, key: localKey, files: hashTree(layerRoot) }),
        [],
      )
    } finally {
      fs.rmSync(scratch, { recursive: true, force: true })
    }
  })

function syntheticTar(entries) {
  const blocks = []
  for (const { name, type = '0', content = '' } of entries) {
    const data = Buffer.isBuffer(content) ? content : Buffer.from(content, 'utf8')
    const hdr = Buffer.alloc(512, 0)
    Buffer.from(name, 'utf8').copy(hdr, 0, 0, Math.min(100, Buffer.byteLength(name)))
    Buffer.from('0000644\0', 'ascii').copy(hdr, 100)
    Buffer.from('0000000\0', 'ascii').copy(hdr, 108)
    Buffer.from('0000000\0', 'ascii').copy(hdr, 116)
    Buffer.from(`${data.length.toString(8).padStart(11, '0')}\0`, 'ascii').copy(hdr, 124)
    Buffer.from('00000000000\0', 'ascii').copy(hdr, 136)
    hdr.fill(0x20, 148, 156)
    hdr[156] = type.charCodeAt(0)
    Buffer.from('ustar\0', 'ascii').copy(hdr, 257)
    Buffer.from('00', 'ascii').copy(hdr, 263)
    let sum = 0
    for (let i = 0; i < 512; i++) sum += hdr[i]
    Buffer.from(`${sum.toString(8).padStart(6, '0')}\0 `, 'ascii').copy(hdr, 148)
    blocks.push(hdr)
    if (data.length > 0) {
      blocks.push(data)
      const rem = data.length % 512
      if (rem) blocks.push(Buffer.alloc(512 - rem, 0))
    }
  }
  blocks.push(Buffer.alloc(1024, 0))
  return Buffer.concat(blocks)
}

// ── 모노레포 runtime/ 아카이브 검증(--archive, D685 M2) 및 스모크 정리(--cleanup-data) ─────────────────────────────────────
test('checkRuntimeSourceArchive validates schema, pinned commit, independent sha256, safe filename, and tar entries', () => {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-runtime-archive-'))
  try {
    const pin = { commit: COMMIT, version: `0.1.9-nabla.${COMMIT}`, recipe: 2 }
    const archivePath = path.join(scratch, 'runtime.tar')
    const validTar = syntheticTar([{ name: 'package.json', content: '{"name":"nabla-runtime"}\n' }])
    fs.writeFileSync(archivePath, validTar)
    const digest = crypto.createHash('sha256').update(validTar).digest('hex')
    const manifestPath = path.join(scratch, 'runtime-source.json')
    const good = { schema: 1, ships: true, commit: COMMIT, tree: 'b'.repeat(40), archive: 'runtime.tar', archive_sha256: digest }
    fs.writeFileSync(manifestPath, JSON.stringify(good))

    const out = checkRuntimeSourceArchive(manifestPath, pin, { expectedSha256: digest })
    assert.equal(out.commit, COMMIT)
    assert.equal(out.archivePath, archivePath)
    assert.equal(out.archiveSha256, digest)
    assert.equal(out.files, 1)

    assert.throws(() => checkRuntimeSourceArchive(manifestPath, pin, { expectedSha256: 'e'.repeat(64) }), /not expected/)
    assert.throws(() => checkRuntimeSourceArchive(manifestPath, pin, { expectedSha256: 'not-hex' }), /64 lowercase hex/)

    fs.writeFileSync(manifestPath, JSON.stringify({ ...good, ships: false }))
    assert.throws(() => checkRuntimeSourceArchive(manifestPath, pin), /not a shippable runtime-source manifest/)
    fs.writeFileSync(manifestPath, JSON.stringify({ ...good, commit: 'c'.repeat(40) }))
    assert.throws(() => checkRuntimeSourceArchive(manifestPath, pin), /not the pinned/)
    fs.writeFileSync(manifestPath, JSON.stringify({ ...good, archive: '../evil.tar' }))
    assert.throws(() => checkRuntimeSourceArchive(manifestPath, pin), /unsafe archive file/)
    fs.writeFileSync(manifestPath, JSON.stringify({ ...good, archive_sha256: 'f'.repeat(64) }))
    assert.throws(() => checkRuntimeSourceArchive(manifestPath, pin), /sha256 is/)

    // Unsafe tar entries (symlinks, path traversal, .git metadata) are refused before extraction
    for (const [entries, pattern] of [
      [[{ name: 'link', type: '2' }], /unsupported type/],
      [[{ name: '../escape.txt', content: 'x' }], /forbidden segment/],
      [[{ name: '.git/config', content: 'x' }], /forbidden segment/],
      [[{ name: '/abs.txt', content: 'x' }], /escapes target directory/],
    ]) {
      const badTar = path.join(scratch, 'bad.tar')
      fs.writeFileSync(badTar, syntheticTar(entries))
      assert.throws(() => inspectRuntimeTar(badTar), pattern)
    }
    // Tar truncated cleanly on a 512-byte boundary without its end-of-archive zero block is refused
    const noEofTar = path.join(scratch, 'no-eof.tar')
    fs.writeFileSync(noEofTar, validTar.subarray(0, validTar.length - 1024))
    assert.throws(() => inspectRuntimeTar(noEofTar), /missing end-of-archive zero block/)
  } finally {
    fs.rmSync(scratch, { recursive: true, force: true })
  }
})

test('stage-engine --archive extracts into archive-dedicated dir, verifies digest before cache, and --scan rejects --work',
  { skip: gitMissing && 'git is not on PATH' }, () => {
    const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-archive-stage-'))
    const archiveDir = path.join(scratch, 'archive')
    const work = path.join(scratch, 'work')
    try {
      fs.mkdirSync(archiveDir, { recursive: true })
      fs.mkdirSync(work, { recursive: true })
      const archivePath = path.join(archiveDir, 'runtime.tar')
      const tarBytes = syntheticTar([
        { name: 'package.json', content: JSON.stringify({ name: 'nabla-runtime', packageManager: 'pnpm@12.14.0' }) + '\n' },
        { name: 'scripts/nabla/stage-engine-bundle.ts', content: '// synthetic bake\n' },
      ])
      fs.writeFileSync(archivePath, tarBytes)
      const archiveSha = crypto.createHash('sha256').update(tarBytes).digest('hex')
      const manifestPath = path.join(archiveDir, 'runtime-source.json')
      fs.writeFileSync(manifestPath, JSON.stringify({
        schema: 1,
        ships: true,
        commit: PIN.commit,
        tree: 'd'.repeat(40),
        archive: 'runtime.tar',
        archive_sha256: archiveSha,
      }))

      const script = path.join(DESKTOP, 'scripts', 'stage-engine.mjs')
      const conflict = spawnSync(process.execPath, [script, '--archive', manifestPath, '--clone', '--source-only', '--work', work], {
        encoding: 'utf8', windowsHide: true,
      })
      assert.equal(conflict.status, 1)
      assert.match(conflict.stderr, /give only one of --local, --fork, or --clone/)

      const scanWork = spawnSync(process.execPath, [script, '--scan', work, '--work', work], {
        encoding: 'utf8', windowsHide: true,
      })
      assert.equal(scanWork.status, 1)
      assert.match(scanWork.stderr, /--scan only scans/)

      const stageText = fs.readFileSync(script, 'utf8')
      assert.ok(stageText.indexOf('checkRuntimeSourceArchive(args.archive') < stageText.indexOf('const previous = readManifest(TARGET)'),
        'archive verification must run before cache hit return')

      if (process.platform === 'win32' && process.arch === 'x64') {
        const badDigest = spawnSync(process.execPath, [script, '--archive', manifestPath, '--archive-sha256', '0'.repeat(64), '--source-only', '--work', work], {
          encoding: 'utf8', windowsHide: true,
        })
        assert.equal(badDigest.status, 1)
        assert.match(badDigest.stderr, /not expected/)

        // Existing fork worktree at src-<pin> is never touched by --archive
        const forkDir = path.join(work, `src-${PIN.commit.slice(0, 12)}`)
        fs.mkdirSync(forkDir, { recursive: true })
        fs.writeFileSync(path.join(forkDir, 'keep.txt'), 'keep')

        const ok = spawnSync(process.execPath, [script, '--archive', manifestPath, '--archive-sha256-env', 'TEST_ARCHIVE_SHA', '--source-only', '--work', work], {
          encoding: 'utf8', windowsHide: true, env: { ...process.env, TEST_ARCHIVE_SHA: archiveSha },
        })
        assert.equal(ok.status, 0, ok.stderr)
        assert.match(ok.stdout, /monorepo runtime archive ready at .*pins pnpm 12\.14\.0/)
        assert.equal(fs.readFileSync(path.join(forkDir, 'keep.txt'), 'utf8'), 'keep')
        const src = path.join(work, `archive-${PIN.commit.slice(0, 12)}`)
        const marker = path.join(work, `archive-${PIN.commit.slice(0, 12)}.json`)
        assert.equal(fs.existsSync(path.join(src, '.git')), true)
        assert.equal(fs.existsSync(marker), true)
        assert.equal(JSON.parse(fs.readFileSync(marker, 'utf8')).commit, PIN.commit)
      }
    } finally {
      fs.rmSync(scratch, { recursive: true, force: true })
    }
  })

test('release-smoke supports --cleanup-data only after verifying a clean slate, stop, and uninstall', () => {
  const smoke = fs.readFileSync(path.join(DESKTOP, 'scripts', 'release-smoke.mjs'), 'utf8')
  assert.match(smoke, /'cleanup-data': false/)
  assert.match(smoke, /--cleanup-data takes no value/)
  assert.match(smoke, /tasklist\.exe failed/)
  assert.match(smoke, /const entryExists = \(p\) => fs\.lstatSync\(p, \{ throwIfNoEntry: false \}\) !== undefined/)
  assert.match(smoke, /!entryExists\(places\.install\)/)
  assert.match(smoke, /if \(args\['cleanup-data'\] && cleanSlateVerified\)/)
  assert.match(smoke, /if \(!stopped\)/)
  assert.match(smoke, /if \(!uninstalledOk\)/)
  assert.match(smoke, /function removeSmokeTree\(dir\b/)
  assert.match(smoke, /stat\.isSymbolicLink\(\)/)
  assert.ok(smoke.indexOf('check(fs.existsSync(root)') < smoke.indexOf('removeSmokeTree(places.data)'),
    'cleanup runs only after verifying the uninstaller kept the data root')
})
