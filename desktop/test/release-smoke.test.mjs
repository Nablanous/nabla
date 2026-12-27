// 릴리스 스모크(`desktop/scripts/release-smoke.mjs`)의 격리 경로 검증 · env 격리 · NSIS 바이너리 검증/추출 · CLI 거절 규칙 단위 시험.
// 실제 설치본이나 `%LOCALAPPDATA%\Programs\nabla` · `%LOCALAPPDATA%\Nabla` · `%APPDATA%\Nabla` 에는 절대 닿지 않는다.
// `node --test desktop/test/release-smoke.test.mjs`.
import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import { once } from 'node:events'
import fs from 'node:fs'
import http from 'node:http'
import os from 'node:os'
import path from 'node:path'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import zlib from 'node:zlib'

import {
  RELEASE_FORBIDDEN_PORTS, SMOKE_MARKER, ask, askLabs, checkArchiveEntries, crc32Update, extractInstallerPayload, forbiddenPortsForFlavor,
  inspectNsisInstaller, isAllowedFlavorPort, isolatedRootProblem, isolatedSmokeEnv, labsVerdict, removeSmokeTree,
} from '../scripts/release-smoke.mjs'
import { scratchLayout } from '../scripts/engine-smoke.mjs'
import { tarBin } from '../scripts/lib.mjs'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const DESKTOP = path.resolve(HERE, '..')
const SMOKE_SCRIPT = path.join(DESKTOP, 'scripts', 'release-smoke.mjs')
const FLAVORS = JSON.parse(fs.readFileSync(path.join(DESKTOP, 'flavors.json'), 'utf8'))
const RELEASE = FLAVORS.release

const FAKE_ENV = {
  USERPROFILE: 'C:\\Users\\someone',
  LOCALAPPDATA: 'C:\\Users\\someone\\AppData\\Local',
  APPDATA: 'C:\\Users\\someone\\AppData\\Roaming',
}

function makeTemp(t, prefix = 'nabla-release-smoke-test-') {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), prefix))
  t.after(() => removeSmokeTree(dir))
  return dir
}

/** 최소 유효 Windows PE 스텁(512바이트 정렬) */
function buildPeStub(size = 1024) {
  const buf = Buffer.alloc(size)
  buf[0] = 0x4d
  buf[1] = 0x5a
  buf.writeUInt32LE(0x80, 0x3c)
  buf.write('PE\0\0', 0x80, 'ascii')
  return buf
}

/** 합성 NSIS 실행 파일(설치 또는 제거 프로그램) — 실제 `fileform.c` 의 512바이트 정렬 · 블록 프레이밍 · CRC32(`[512..crcOff)`) 규격을 그대로 따른다 */
function buildSyntheticNsis({ flags = 0, headerStrings = [], extraBlocks = [], stubSize = 1024, includeCrc = true }) {
  const stub = buildPeStub(stubSize)
  const headerRaw = Buffer.concat([
    Buffer.alloc(64),
    ...headerStrings.map((s) => Buffer.from(`${s}\0`, 'utf16le')),
  ])
  const headerCompressed = zlib.deflateRawSync(headerRaw)
  const headerLenBuf = Buffer.alloc(4)
  headerLenBuf.writeUInt32LE((headerCompressed.length | 0x80000000) >>> 0, 0)

  const blockParts = [headerLenBuf, headerCompressed]
  for (const block of extraBlocks) {
    const payload = block.compressed ? zlib.deflateRawSync(block.data) : block.data
    const lenBuf = Buffer.alloc(4)
    lenBuf.writeUInt32LE((block.compressed ? (payload.length | 0x80000000) : payload.length) >>> 0, 0)
    blockParts.push(lenBuf, payload)
  }

  const body = Buffer.concat(blockParts)
  const dataLen = 28 + body.length + (includeCrc ? 4 : 0)
  const fh = Buffer.alloc(28)
  fh.writeUInt32LE(flags >>> 0, 0)
  fh.writeUInt32LE(0xdeadbeef, 4)
  fh.write('NullsoftInst', 8, 'ascii')
  fh.writeUInt32LE(headerRaw.length, 20)
  fh.writeUInt32LE(dataLen, 24)

  const preCrc = Buffer.concat([stub, fh, body])
  if (!includeCrc) return preCrc
  const crcBuf = Buffer.alloc(4)
  crcBuf.writeUInt32LE(crc32Update(preCrc.subarray(512)), 0)
  return Buffer.concat([preCrc, crcBuf])
}

/** 실제 `tarBin()`(Windows `bsdtar`)으로 만든 유효 7z 아카이브 바이트 */
function buildReal7z(tmpDir, files) {
  const src = path.join(tmpDir, 'pkg-src')
  const archive = path.join(tmpDir, 'pkg.7z')
  fs.mkdirSync(src, { recursive: true })
  for (const [rel, content] of Object.entries(files)) {
    const full = path.join(src, rel)
    fs.mkdirSync(path.dirname(full), { recursive: true })
    fs.writeFileSync(full, content)
  }
  const names = Object.keys(files)
  const res = spawnSync(tarBin(), ['-a', '-cf', archive, '-C', src, ...names], { encoding: 'utf8', windowsHide: true })
  assert.equal(res.status, 0, res.stderr || String(res.error || ''))
  return fs.readFileSync(archive)
}

function buildValidInstaller(tmpDir, { flavor = RELEASE, version = '0.4.8', files = { [`${flavor.productName}.exe`]: 'synthetic-exe', 'resources/app/ok.txt': 'ok' },
  omitString = null, includeUninstaller = true, corruptUninstaller = false } = {}) {
  const archiveBytes = buildReal7z(tmpDir, files)
  const uninstaller = buildSyntheticNsis({ flags: 1, headerStrings: [flavor.productName, flavor.nsisGuid] })
  if (corruptUninstaller) uninstaller[uninstaller.length - 1] ^= 0xff
  const strings = [
    flavor.appId,
    flavor.nsisGuid,
    flavor.productName,
    flavor.name,
    `Uninstall ${flavor.productName}.exe`,
    'app-64.7z',
    version,
  ].filter((s) => s !== omitString)
  const extraBlocks = [
    { compressed: false, data: archiveBytes },
    ...(includeUninstaller ? [{ compressed: true, data: uninstaller }] : []),
  ]
  const bytes = buildSyntheticNsis({ flags: 0, headerStrings: strings, extraBlocks })
  const out = path.join(tmpDir, flavor.artifactName.replace('${ext}', 'exe'))
  fs.writeFileSync(out, bytes)
  return { installer: out, archiveBytes, bytes }
}

test('isolatedRootProblem refuses any path overlapping existing Nabla, T3, vendor homes, checkout, installer dir, or non-empty dir', (t) => {
  const tmp = makeTemp(t)
  const fakeRepo = 'C:\\work\\nabla-repo'
  const fakeInstaller = 'C:\\work\\out\\nabla-windows-setup.exe'
  const opts = { env: FAKE_ENV, flavor: RELEASE, repo: fakeRepo, installer: fakeInstaller }

  for (const bad of [
    undefined, null, true, '', '   ', 'relative\\smoke', '\\\\server\\share\\smoke', 'C:\\',
    'C:\\Users', 'C:\\Users\\someone',
    'C:\\Users\\someone\\AppData\\Local',
    'C:\\Users\\someone\\AppData\\Local\\Programs',
    'C:\\Users\\someone\\AppData\\Local\\Programs\\nabla',
    'C:\\Users\\someone\\AppData\\Local\\Programs\\nabla\\sub',
    'C:\\Users\\someone\\AppData\\Local\\Nabla',
    'C:\\Users\\someone\\AppData\\Local\\Nabla\\smoke',
    'C:\\Users\\someone\\AppData\\Local\\nabla-updater',
    'C:\\Users\\someone\\AppData\\Roaming',
    'C:\\Users\\someone\\AppData\\Roaming\\Nabla',
    'C:\\Users\\someone\\AppData\\Roaming\\Nabla\\sub',
    'C:\\Users\\someone\\.t3\\smoke',
    'C:\\Users\\someone\\nabla\\smoke',
    'C:\\Users\\someone\\.nabla-runtime\\smoke',
    'C:\\Users\\someone\\.claude\\smoke',
    'C:\\Users\\someone\\.codex\\smoke',
    'C:\\Users\\someone\\.kimi-code\\smoke',
    'C:\\work\\nabla-repo',
    'C:\\work\\nabla-repo\\tmp-smoke',
    'C:\\work\\out',
    'C:\\work\\out\\sub',
  ]) {
    assert.ok(isolatedRootProblem(bad, opts), `expected refusal for ${JSON.stringify(bad)}`)
  }

  // 비어 있거나 아직 없는 격리 경로는 통과한다 (Windows 드라이브 경로 규칙 + 로컬 파일시스템 검사는 Windows 에서 검증)
  if (process.platform !== 'win32') {
    assert.equal(isolatedRootProblem('C:\\nabla-smoke-fresh\\isolated', opts), null)
    return
  }
  const fresh = path.join(tmp, 'fresh-isolated')
  assert.equal(isolatedRootProblem(fresh, opts), null)
  fs.mkdirSync(fresh)
  assert.equal(isolatedRootProblem(fresh, opts), null)

  // 비어 있지 않은 기존 폴더는 마커가 없으면 거절한다
  fs.writeFileSync(path.join(fresh, 'existing.txt'), 'keep')
  assert.match(isolatedRootProblem(fresh, opts), /not empty/)
  assert.match(isolatedRootProblem(fresh, { ...opts, allowExistingMarker: true }), /not empty/)

  // 스모크 마커가 있으면 allowExistingMarker: true(정리 시 재검증)에서만 허용한다
  fs.writeFileSync(path.join(fresh, SMOKE_MARKER), '{}\n')
  assert.match(isolatedRootProblem(fresh, opts), /not empty/)
  assert.equal(isolatedRootProblem(fresh, { ...opts, allowExistingMarker: true }), null)

  // 파일 경로는 거절한다
  const filePath = path.join(tmp, 'not-a-dir')
  fs.writeFileSync(filePath, 'x')
  assert.match(isolatedRootProblem(filePath, opts), /not a directory/)
})

test('isolatedRootProblem catches Windows directory junctions pointing to protected paths', { skip: process.platform !== 'win32' }, (t) => {
  const tmp = makeTemp(t)
  const fakeProfile = path.join(tmp, 'user')
  const fakeLocal = path.join(fakeProfile, 'AppData', 'Local')
  const fakeRoaming = path.join(fakeProfile, 'AppData', 'Roaming')
  const fakeProtected = path.join(fakeLocal, 'Nabla')
  fs.mkdirSync(fakeProtected, { recursive: true })

  const junction = path.join(tmp, 'sneaky-link')
  const mk = spawnSync('cmd.exe', ['/c', 'mklink', '/J', junction, fakeProtected], { encoding: 'utf8', windowsHide: true })
  assert.equal(mk.status, 0, mk.stderr || mk.stdout)

  const env = { USERPROFILE: fakeProfile, LOCALAPPDATA: fakeLocal, APPDATA: fakeRoaming }
  const opts = { env, flavor: RELEASE, repo: path.join(tmp, 'repo'), installer: path.join(tmp, 'out', 'nabla-windows-setup.exe') }
  assert.match(isolatedRootProblem(junction, opts), /symbolic link or junction/)
  assert.match(isolatedRootProblem(path.join(junction, 'nested'), opts), /overlaps|resolved through ancestor link/)
})

test('isolatedSmokeEnv isolates every user path and keyring while keeping PYTHONUTF8 observable', () => {
  const scratch = 'C:\\runner-temp\\release-smoke-1-1'
  const base = {
    Path: 'C:\\Windows\\System32',
    SystemRoot: 'C:\\Windows',
    ComSpec: 'C:\\Windows\\System32\\cmd.exe',
    USERNAME: 'someone',
    USERPROFILE: 'C:\\Users\\someone',
    LocalAppData: 'C:\\Users\\someone\\AppData\\Local',
    APPDATA: 'C:\\Users\\someone\\AppData\\Roaming',
    TEMP: 'C:\\Users\\someone\\AppData\\Local\\Temp',
    tmp: 'C:\\Users\\someone\\AppData\\Local\\Temp',
    HOMEDRIVE: 'C:',
    HOMEPATH: '\\Users\\someone',
    NABLA_ROOT: 'C:\\Users\\someone\\nabla',
    T3CODE_THREAD_ID: 't1',
    NABLAENGINE_PORT: '43773',
    ELECTRON_RUN_AS_NODE: '1',
    NODE_OPTIONS: '--inspect',
    OPENAI_API_KEY: 'dummy-openai-value',
    GH_TOKEN: 'dummy-gh-value',
    PYTHON_KEYRING_BACKEND: 'keyring.backends.Windows.WinVaultKeyring',
    CODEX_HOME: 'C:\\Users\\someone\\.codex',
    CLAUDE_CONFIG_DIR: 'C:\\Users\\someone\\.claude',
    KIMI_CODE_HOME: 'C:\\Users\\someone\\.kimi-code',
    ONEDRIVE: 'C:\\Users\\someone\\OneDrive',
  }
  const env = isolatedSmokeEnv(base, scratch)
  const L = scratchLayout(scratch)
  const get = (name) => env[Object.keys(env).find((k) => k.toUpperCase() === name)]
  const names = Object.keys(env).map((k) => k.toUpperCase())
  assert.equal(new Set(names).size, names.length, 'no duplicate env keys in different case')

  assert.equal(get('USERPROFILE'), L.profile)
  assert.equal(get('HOME'), L.profile)
  assert.equal(get('HOMEDRIVE') + get('HOMEPATH'), L.profile)
  assert.equal(get('LOCALAPPDATA'), L.local)
  assert.equal(get('APPDATA'), L.roaming)
  assert.equal(get('TEMP'), L.temp)
  assert.equal(get('TMP'), L.temp)
  assert.equal(get('PYTHON_KEYRING_BACKEND'), 'keyring.backends.fail.Keyring')
  assert.equal(get('CODEX_HOME'), `${L.profile}\\.codex`)
  assert.equal(get('CLAUDE_CONFIG_DIR'), `${L.profile}\\.claude`)
  assert.equal(get('KIMI_CODE_HOME'), `${L.profile}\\.kimi-code`)
  assert.equal(get('GH_CONFIG_DIR'), `${L.roaming}\\GitHub CLI`)
  for (const gone of ['NABLA_ROOT', 'T3CODE_THREAD_ID', 'NABLAENGINE_PORT', 'ELECTRON_RUN_AS_NODE', 'NODE_OPTIONS', 'OPENAI_API_KEY', 'GH_TOKEN', 'ONEDRIVE']) {
    assert.equal(get(gone), undefined, gone)
  }
  for (const kept of ['PATH', 'SYSTEMROOT', 'COMSPEC', 'USERNAME']) assert.ok(get(kept), kept)

  // PYTHONUTF8 이 러너에 잘못 걸려 있으면 조용히 벗기지 않고 남겨 단언이 실패하게 한다
  const withUtf8 = isolatedSmokeEnv({ ...base, PYTHONUTF8: '1' }, scratch)
  assert.equal(withUtf8.PYTHONUTF8, '1')
})

test('isAllowedFlavorPort allows the primary port and its 10-step ladder while blocking forbidden ports', () => {
  const releaseForbidden = forbiddenPortsForFlavor('release')
  assert.deepEqual(releaseForbidden, [...RELEASE_FORBIDDEN_PORTS])
  assert.equal(isAllowedFlavorPort(47217, 47217, releaseForbidden), true)
  assert.equal(isAllowedFlavorPort(47227, 47217, releaseForbidden), true)
  assert.equal(isAllowedFlavorPort(47417, 47217, releaseForbidden), true)
  assert.equal(isAllowedFlavorPort(47427, 47217, releaseForbidden), false)
  assert.equal(isAllowedFlavorPort(47218, 47217, releaseForbidden), false)
  for (const port of RELEASE_FORBIDDEN_PORTS) {
    assert.equal(isAllowedFlavorPort(port, 47217, releaseForbidden), false, String(port))
  }
  const testForbidden = forbiddenPortsForFlavor('test')
  assert.ok(testForbidden.includes(47217))
  assert.equal(isAllowedFlavorPort(47217, 47218, testForbidden), false)
  assert.equal(isAllowedFlavorPort(47218, 47218, testForbidden), true)
})

test('inspectNsisInstaller and extractInstallerPayload verify and unpack a real embedded 7z archive from an NSIS binary', { skip: process.platform !== 'win32' }, (t) => {
  const tmp = makeTemp(t)
  const { installer } = buildValidInstaller(tmp, {
    flavor: RELEASE,
    version: '0.4.8',
    files: { 'Nabla.exe': 'fake-release-exe', 'resources/app/marker.txt': '한글 ok' },
  })
  const info = inspectNsisInstaller(installer, { flavor: RELEASE, version: '0.4.8' })
  assert.equal(info.crcVerified, true)
  assert.equal(info.uninstallerVerified, true)
  assert.ok(info.archive.length > 32)

  const scratch = path.join(tmp, 'scratch')
  const dest = path.join(scratch, 'Local', 'Programs', 'nabla')
  fs.mkdirSync(scratch, { recursive: true })
  const unpacked = extractInstallerPayload(installer, info.archive, dest, scratch)
  assert.ok(unpacked.extractedFiles >= 2)
  assert.equal(fs.readFileSync(path.join(dest, 'Nabla.exe'), 'utf8'), 'fake-release-exe')
  assert.equal(fs.readFileSync(path.join(dest, 'resources', 'app', 'marker.txt'), 'utf8'), '한글 ok')
  assert.equal(fs.existsSync(path.join(scratch, 'app-64.7z')), false, 'temporary archive is deleted after extraction')
})

test('inspectNsisInstaller rejects corrupt CRC, missing identity strings, missing/corrupt uninstaller, uninstaller-as-installer, and bad 7z headers', { skip: process.platform !== 'win32' }, (t) => {
  const tmp = makeTemp(t)
  const { installer, bytes } = buildValidInstaller(tmp)

  // 1. 바이트 1비트 변조 → CRC32 불일치
  const flipped = path.join(tmp, 'flipped.exe')
  const copy = Buffer.from(bytes)
  copy[600] ^= 0x01
  fs.writeFileSync(flipped, copy)
  assert.throws(() => inspectNsisInstaller(flipped, { flavor: RELEASE, version: '0.4.8' }), /CRC32 mismatch/)

  // 2. 잘못된 버전 · 빠진 정체성 문자열
  assert.throws(() => inspectNsisInstaller(installer, { flavor: RELEASE, version: '9.9.9' }), /missing expected identity strings: 9\.9\.9/)
  const missingGuidDir = path.join(tmp, 'no-guid')
  fs.mkdirSync(missingGuidDir)
  const { installer: noGuid } = buildValidInstaller(missingGuidDir, { omitString: RELEASE.nsisGuid })
  assert.throws(() => inspectNsisInstaller(noGuid, { flavor: RELEASE, version: '0.4.8' }), /missing expected identity strings/)

  // 3. 내장 제거 프로그램 없음 / 손상
  const noUninstDir = path.join(tmp, 'no-uninst')
  fs.mkdirSync(noUninstDir)
  const { installer: noUninst } = buildValidInstaller(noUninstDir, { includeUninstaller: false })
  assert.throws(() => inspectNsisInstaller(noUninst, { flavor: RELEASE, version: '0.4.8' }), /no valid embedded NSIS uninstaller/)

  const badUninstDir = path.join(tmp, 'bad-uninst')
  fs.mkdirSync(badUninstDir)
  const { installer: badUninst } = buildValidInstaller(badUninstDir, { corruptUninstaller: true })
  assert.throws(() => inspectNsisInstaller(badUninst, { flavor: RELEASE, version: '0.4.8' }), /no valid embedded NSIS uninstaller/)

  // 4. 제거 프로그램 자체를 설치 파일로 넘김
  const uninstOnly = path.join(tmp, 'uninst-only.exe')
  fs.writeFileSync(uninstOnly, buildSyntheticNsis({ flags: 1, headerStrings: [RELEASE.productName] }))
  assert.throws(() => inspectNsisInstaller(uninstOnly, { flavor: RELEASE, version: '0.4.8' }), /marked as an uninstaller/)

  // 5. 손상된 7z StartHeaderCRC
  const bad7z = Buffer.from(buildReal7z(path.join(tmp, 'b7z-src'), { 'a.txt': 'x' }))
  bad7z[8] ^= 0xff
  const bad7zExe = path.join(tmp, 'bad7z.exe')
  fs.writeFileSync(bad7zExe, buildSyntheticNsis({
    flags: 0,
    headerStrings: [RELEASE.appId, RELEASE.nsisGuid, RELEASE.productName, RELEASE.name, `Uninstall ${RELEASE.productName}.exe`, 'app-64.7z', '0.4.8'],
    extraBlocks: [
      { compressed: false, data: bad7z },
      { compressed: true, data: buildSyntheticNsis({ flags: 1, headerStrings: [RELEASE.productName] }) },
    ],
  }))
  assert.throws(() => inspectNsisInstaller(bad7zExe, { flavor: RELEASE, version: '0.4.8' }), /StartHeaderCRC mismatch/)

  // 6. PE 가 아닌 파일
  const notPe = path.join(tmp, 'not-pe.exe')
  fs.writeFileSync(notPe, Buffer.alloc(2048, 0x41))
  assert.throws(() => inspectNsisInstaller(notPe, { flavor: RELEASE, version: '0.4.8' }), /not a valid Windows PE/)
})

test('checkArchiveEntries refuses symlinks, hardlinks, traversal, absolute paths, and empty or mismatched listings', () => {
  assert.equal(checkArchiveEntries('./Nabla.exe\n./resources/\n', '-rw-rw-rw- 0 0 0 10 Jan 1 ./Nabla.exe\ndrwxrwxrwx 0 0 0 0 Jan 1 ./resources/\n'), 2)
  assert.throws(() => checkArchiveEntries('', ''), /empty/)
  assert.throws(() => checkArchiveEntries('./a\n./b\n', '-rw-rw-rw- 0 0 0 1 Jan 1 ./a\n'), /count mismatch/)
  assert.throws(() => checkArchiveEntries('./link\n', 'lrwxrwxrwx 0 0 0 0 Jan 1 ./link -> target\n'), /disallowed entry type/)
  assert.throws(() => checkArchiveEntries('./hard\n', 'hrw-rw-rw- 0 0 0 0 Jan 1 ./hard link to a\n'), /disallowed entry type/)
  assert.throws(() => checkArchiveEntries('../escape.txt\n', '-rw-rw-rw- 0 0 0 1 Jan 1 ../escape.txt\n'), /path traversal/)
  assert.throws(() => checkArchiveEntries('a/../../escape.txt\n', '-rw-rw-rw- 0 0 0 1 Jan 1 a/../../escape.txt\n'), /path traversal/)
  assert.throws(() => checkArchiveEntries('/abs/path\n', '-rw-rw-rw- 0 0 0 1 Jan 1 /abs/path\n'), /absolute path/)
  assert.throws(() => checkArchiveEntries('C:\\Windows\\evil.dll\n', '-rw-rw-rw- 0 0 0 1 Jan 1 C:\\Windows\\evil.dll\n'), /absolute path/)
})

test('removeSmokeTree unlinks junctions without deleting their target directory', { skip: process.platform !== 'win32' }, (t) => {
  const tmp = makeTemp(t)
  const victim = path.join(tmp, 'victim')
  fs.mkdirSync(victim, { recursive: true })
  fs.writeFileSync(path.join(victim, 'precious.txt'), 'untouched')

  const smokeDir = path.join(tmp, 'smoke')
  fs.mkdirSync(path.join(smokeDir, 'nested'), { recursive: true })
  const link = path.join(smokeDir, 'nested', 'junction')
  const mk = spawnSync('cmd.exe', ['/c', 'mklink', '/J', link, victim], { encoding: 'utf8', windowsHide: true })
  assert.equal(mk.status, 0, mk.stderr || mk.stdout)

  removeSmokeTree(smokeDir)
  assert.equal(fs.existsSync(smokeDir), false)
  assert.equal(fs.readFileSync(path.join(victim, 'precious.txt'), 'utf8'), 'untouched')
})

test('removeSmokeTree waits for a file that is held for a moment, and fails on one that stays held', { skip: process.platform !== 'win32' }, async (t) => {
  // Windows 는 도는 실행 파일을 지우지 못한다 - 방금 닫은 앱을 백신이 쥔 때와 같은 거절(EPERM)이다
  const dir = path.join(makeTemp(t), 'install')
  fs.mkdirSync(dir)
  const exe = path.join(dir, 'Nabla.exe')
  fs.copyFileSync(path.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'PING.EXE'), exe)
  const holder = spawn(exe, ['-n', '4', '127.0.0.1'], { cwd: os.tmpdir(), stdio: 'ignore', windowsHide: true })
  t.after(() => holder.kill())
  await once(holder, 'spawn')

  assert.throws(() => removeSmokeTree(dir, { maxRetries: 1, retryDelay: 20 }), (err) => ['EPERM', 'EBUSY'].includes(err.code))
  assert.equal(fs.existsSync(exe), true)
  removeSmokeTree(dir)
  assert.equal(fs.existsSync(dir), false)
})

test('CLI preserves safety refusal without --isolated, refuses unsafe --isolated targets, and cleans up failed isolated runs', { skip: process.platform !== 'win32' }, (t) => {
  const tmp = makeTemp(t)
  const fakeProfile = path.join(tmp, 'profile')
  const fakeLocal = path.join(fakeProfile, 'AppData', 'Local')
  const fakeRoaming = path.join(fakeProfile, 'AppData', 'Roaming')
  const existing = {
    install: path.join(fakeLocal, 'Programs', RELEASE.name),
    data: path.join(fakeLocal, RELEASE.dataFolder),
    userData: path.join(fakeRoaming, RELEASE.productName),
  }
  for (const [label, dir] of Object.entries(existing)) {
    fs.mkdirSync(dir, { recursive: true })
    fs.writeFileSync(path.join(dir, 'sentinel.txt'), `keep-${label}`)
  }

  const installerDir = path.join(tmp, 'dist')
  fs.mkdirSync(installerDir, { recursive: true })
  const { installer } = buildValidInstaller(installerDir, { flavor: RELEASE, version: '0.4.8' })

  const childEnv = {
    ...process.env,
    GITHUB_ACTIONS: 'true',
    RUNNER_ENVIRONMENT: 'github-hosted',
    USERPROFILE: fakeProfile,
    LOCALAPPDATA: fakeLocal,
    APPDATA: fakeRoaming,
  }
  delete childEnv.PYTHONUTF8

  const runCli = (args, envOverride = {}) => spawnSync(process.execPath, [SMOKE_SCRIPT, ...args], {
    env: { ...childEnv, ...envOverride },
    encoding: 'utf8',
    windowsHide: true,
    timeout: 30_000,
  })

  // 1. 기본 모드(--isolated 없음): 기존 설치가 있으면 반드시 거절하고 기존 파일은 건드리지 않는다
  const refusedDefault = runCli(['--installer', installer, '--version', '0.4.8', '--cleanup-data'])
  assert.notEqual(refusedDefault.status, 0)
  assert.match(refusedDefault.stderr, /already on this machine - not touching it:/)
  for (const [label, dir] of Object.entries(existing)) {
    assert.equal(fs.readFileSync(path.join(dir, 'sentinel.txt'), 'utf8'), `keep-${label}`)
  }

  // 1b. 자체 실행기(RUNNER_ENVIRONMENT=self-hosted)에서는 비어 있는 프로필이라도 --isolated 없는 릴리스 설치를 거절한다
  const emptyProfile = path.join(tmp, 'empty-profile')
  const refusedSelfHosted = runCli(['--installer', installer, '--version', '0.4.8', '--cleanup-data'], {
    RUNNER_ENVIRONMENT: 'self-hosted',
    USERPROFILE: emptyProfile,
    LOCALAPPDATA: path.join(emptyProfile, 'AppData', 'Local'),
    APPDATA: path.join(emptyProfile, 'AppData', 'Roaming'),
  })
  assert.notEqual(refusedSelfHosted.status, 0)
  assert.match(refusedSelfHosted.stderr, /disposable CI runner/)

  // 2. --isolated 에 값 없이 넘기면 거절한다
  const noVal = runCli(['--installer', installer, '--version', '0.4.8', '--isolated'])
  assert.notEqual(noVal.status, 0)
  assert.match(noVal.stderr, /--isolated requires an absolute scratch directory path/)

  // 3. --isolated 가 기존 설치/데이터 폴더와 겹치면 거절한다
  const overlap = runCli(['--installer', installer, '--version', '0.4.8', '--isolated', path.join(existing.data, 'sub')])
  assert.notEqual(overlap.status, 0)
  assert.match(overlap.stderr, /overlaps/)

  // 4. --isolated 가 비어 있지 않은 폴더를 가리키면 거절하고 기존 파일을 남긴다
  const nonEmpty = path.join(tmp, 'non-empty')
  fs.mkdirSync(nonEmpty)
  fs.writeFileSync(path.join(nonEmpty, 'keep.txt'), 'stay')
  const refusedNonEmpty = runCli(['--installer', installer, '--version', '0.4.8', '--isolated', nonEmpty, '--cleanup-data'])
  assert.notEqual(refusedNonEmpty.status, 0)
  assert.match(refusedNonEmpty.stderr, /not empty/)
  assert.equal(fs.readFileSync(path.join(nonEmpty, 'keep.txt'), 'utf8'), 'stay')

  // 5. --isolated 에 유효한 합성 설치 파일을 주되 PYTHONUTF8=1 이면: NSIS 검증 → 7z 전개까지 통과한 뒤 PYTHONUTF8 단언에서 실패하고,
  //    가짜 앱은 실행하지 않으며 --cleanup-data 가 스크래치 뿌리를 깨끗이 치우고 기존 설치 파일에는 전혀 닿지 않는다
  const scratchRun = path.join(tmp, 'isolated-run')
  const utf8Fail = runCli(['--installer', installer, '--version', '0.4.8', '--isolated', scratchRun, '--cleanup-data'], { PYTHONUTF8: '1' })
  assert.notEqual(utf8Fail.status, 0)
  assert.match(utf8Fail.stdout, /installer PE\/NSIS header, identity strings, and CRC32/)
  assert.match(utf8Fail.stdout, /installer embeds a valid NSIS uninstaller executable/)
  assert.match(utf8Fail.stdout, /extracted embedded app-64\.7z/)
  assert.match(utf8Fail.stderr, /PYTHONUTF8 is not set/)
  assert.equal(fs.existsSync(scratchRun), false, 'failed isolated run with --cleanup-data cleans up its own marker-tagged scratch root')
  for (const [label, dir] of Object.entries(existing)) {
    assert.equal(fs.readFileSync(path.join(dir, 'sentinel.txt'), 'utf8'), `keep-${label}`)
  }
})

test('Labs counts as running only when it answers, or when its port is really taken and it says so', () => {
  const port = RELEASE.labsPort
  const answered = { status: 200, body: { engine: { state: 'missing' }, models: [] } }
  const refused = { status: 503, body: { detail: `Another app is using port ${port}, which Labs needs. Close it and try again.`, code: 'labs_unavailable' } }
  assert.equal(labsVerdict(answered, { port, portTaken: false }).ok, true)
  assert.equal(labsVerdict(refused, { port, portTaken: true }).ok, true)
  assert.equal(labsVerdict(refused, { port, portTaken: false }).ok, false)
  for (const broken of [{ status: 503, body: { detail: "Labs couldn't start. Try again." } }, { status: 404, body: { detail: 'Not Found' } },
    { status: 200, body: {} }, { status: 200, body: null }, { status: 502, body: null }]) {
    assert.equal(labsVerdict(broken, { port, portTaken: true }).ok, false, JSON.stringify(broken))
  }
})

test('the smoke asks on a new connection each time, so one that idled away while it read the process table is never reused', async () => {
  const seen = []
  const server = http.createServer((req, res) => {
    seen.push({ port: req.socket.remotePort, connection: req.headers.connection, cookie: req.headers.cookie, type: req.headers['content-type'] })
    if (req.url === '/api/auth/login') res.setHeader('set-cookie', 'session=1; Path=/')
    res.setHeader('content-type', 'application/json')
    res.end('{"models":[],"engine":{}}')
  })
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  try {
    const origin = `http://127.0.0.1:${server.address().port}`
    assert.equal((await askLabs(origin, 'token')).status, 200)
    assert.equal(await ask(origin + '/health', { signal: AbortSignal.timeout(3000) }).then((r) => r.status), 200)
    assert.deepEqual(seen.map((r) => r.connection), ['close', 'close', 'close'])
    assert.equal(new Set(seen.map((r) => r.port)).size, 3)
    assert.equal(seen[0].type, 'application/json', 'the headers of the call itself stay')
    assert.equal(seen[1].cookie, 'session=1')
  } finally { server.close() }
  const source = fs.readFileSync(SMOKE_SCRIPT, 'utf8')
  assert.equal(source.match(/\bfetch\(/g).length, 1, 'only ask() may call fetch')
})

test('isolated mode never kills by image name and always isolates Electron userData via --user-data-dir', () => {
  const source = fs.readFileSync(SMOKE_SCRIPT, 'utf8')
  const launch = source.match(/const launchArgs = isolated \? \[`--user-data-dir=\$\{places\.userData\}`\] : \[\]/)
  assert.ok(launch, 'isolated mode must pass --user-data-dir=<isolated userData> to Electron')
  // `/IM` 종료는 비격리(else) 갈래에만 존재해야 한다
  const imMatches = [...source.matchAll(/taskkill\.exe['"]\),\s*\[['"]\/IM['"]/g)]
  assert.equal(imMatches.length, 2, 'only default close and default failure cleanup may use taskkill /IM')
  assert.match(source, /taskkill\.exe'\), \['\/PID', String\(appRootIdentity\.pid\)\]/)
})
