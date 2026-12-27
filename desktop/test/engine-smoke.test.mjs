// 채팅 엔진 인수 스모크(D659, WS14 설계 §13)의 순수 판정 — 스크래치 홈의 env · 겹침 거절, 명령줄의 경로 · 금지 포트, 프로세스의 역할, netstat 읽기,
// 기록의 자격 증명 새기, CSP 의 frame-ancestors, 업데이트의 차등 다운로드 계획. Windows 에서는 이 실행의 프로세스를 고르는 스냅숏(픽스처 프로세스 표)과
// 신원으로 끝내기(이 시험이 띄운 잠자는 node 만)도 잰다. 실제 실행(서명 없는 시험판을 띄우는 일)은 여기서 돌지 않는다 —
// `node desktop/scripts/engine-smoke.mjs --home <스크래치>` 와 `update-smoke.mjs` 가 잰다. `node --test desktop/test/*.test.mjs`.
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { test } from 'node:test'
import zlib from 'node:zlib'

import {
  FORBIDDEN_PORTS, blockmapPlan, classifyProcess, commandLineFindings, commandLinePaths, createReport, differentialLog, endProcesses, endRoots,
  engineServesWeb, holdRoot, homeProblem, insidePath, isOurs, launchApp, leakFindings, liveRoots, parseBlockmap, parseNetstat, portFindings, processIdentities,
  processSnapshot, realPlaces, runSnapshot, scratchEnv, scratchLayout, splitCommandLine, stillRunning, sweepAtEnd,
} from '../scripts/engine-smoke.mjs'

const REAL = realPlaces({ USERPROFILE: 'C:\\Users\\someone', LOCALAPPDATA: 'C:\\Users\\someone\\AppData\\Local',
  APPDATA: 'C:\\Users\\someone\\AppData\\Roaming' })
const SCRATCH = 'C:\\Users\\someone\\AppData\\Local\\Temp\\smoke\\home'
const APP = 'C:\\work\\desktop\\release\\test\\win-unpacked'

test('paths compare by segment and without case, the way Windows resolves them', () => {
  assert.equal(insidePath('C:\\Users\\someone\\nabla\\data', 'C:\\Users\\someone\\nabla'), true)
  assert.equal(insidePath('c:\\users\\SOMEONE\\Nabla', 'C:\\Users\\someone\\nabla'), true)
  assert.equal(insidePath('C:\\Users\\someone\\nabla-wt2\\t3-desktop', 'C:\\Users\\someone\\nabla'), false)    // 이름의 앞부분만 같은 형제
  assert.equal(insidePath('C:\\Users\\someone', 'C:\\Users\\someone\\nabla'), false)
})

test('the scratch home may not overlap a place a real install, the live T3 Code or the resident Nabla uses', () => {
  assert.equal(homeProblem(SCRATCH, REAL), null)
  for (const bad of [
    'relative\\home', 'C:\\', 'C:\\Users', 'C:\\Users\\someone',
    'C:\\Users\\someone\\.t3\\scratch', 'C:\\Users\\someone\\nabla\\scratch', 'C:\\Users\\someone\\.nabla-engine',
    'C:\\Users\\someone\\AppData\\Local', 'C:\\Users\\someone\\AppData\\Local\\Nabla Test\\scratch',
    'C:\\Users\\someone\\AppData\\Local\\Programs\\scratch', 'C:\\Users\\someone\\AppData\\Roaming\\Nabla Test',
  ]) assert.ok(homeProblem(bad, REAL), bad)
  assert.equal(homeProblem('C:\\Users\\someone\\nabla-wt2\\scratch', REAL), null)
})

test('the app runs with every per-user place under the scratch home and none of the shell credentials', () => {
  const base = {
    Path: 'C:\\Windows\\System32', SystemRoot: 'C:\\Windows', ComSpec: 'C:\\Windows\\System32\\cmd.exe', USERNAME: 'someone',
    USERPROFILE: 'C:\\Users\\someone', LocalAppData: 'C:\\Users\\someone\\AppData\\Local', APPDATA: 'C:\\Users\\someone\\AppData\\Roaming',
    TEMP: 'C:\\Users\\someone\\AppData\\Local\\Temp', tmp: 'C:\\Users\\someone\\AppData\\Local\\Temp', HOMEDRIVE: 'C:', HOMEPATH: '\\Users\\someone',
    NABLA_ROOT: 'C:\\Users\\someone\\nabla', NABLA_VAULT: 'x', T3CODE_THREAD_ID: 'x', NABLAENGINE_THREAD_ID: 'x', VITE_WS_URL: 'x', ELECTRON_RUN_AS_NODE: '1', NODE_OPTIONS: '--inspect',
    OPENAI_API_KEY: 'x', GH_TOKEN: 'x', AWS_SECRET_ACCESS_KEY: 'x', ANTHROPIC_BASE_URL: 'x', CODEX_HOME: 'C:\\Users\\someone\\.codex',
    CLAUDE_CONFIG_DIR: 'x', OneDrive: 'C:\\Users\\someone\\OneDrive', PYTHON_KEYRING_BACKEND: 'keyring.backends.Windows.WinVaultKeyring',
  }
  const env = scratchEnv(base, SCRATCH)
  const L = scratchLayout(SCRATCH)
  const names = Object.keys(env).map((k) => k.toUpperCase())
  assert.equal(new Set(names).size, names.length, 'no name twice in another case')
  const get = (name) => env[Object.keys(env).find((k) => k.toUpperCase() === name)]
  assert.equal(get('USERPROFILE'), L.profile)
  assert.equal(get('HOME'), L.profile)
  assert.equal(get('HOMEDRIVE') + get('HOMEPATH'), L.profile)
  assert.equal(get('LOCALAPPDATA'), L.local)
  assert.equal(get('APPDATA'), L.roaming)
  assert.equal(get('TEMP'), L.temp)
  assert.equal(get('TMP'), L.temp)
  assert.equal(get('NABLA_DESKTOP_TEST_ROOT'), L.home)
  assert.equal(get('NABLA_DESKTOP_TEST_MOCK'), '1')
  assert.equal(get('PYTHON_KEYRING_BACKEND'), 'keyring.backends.fail.Keyring')     // 백엔드가 주인의 Windows 자격 증명 관리자를 읽지 않는다
  // 네이티브 CLI(Codex 등)는 USERPROFILE 이 아니라 Windows 의 알려진 폴더로 홈을 찾는다 — 제 홈 이름을 스크래치 프로필에 못 박아야 주인의 자격 증명에 닿지 않는다
  assert.equal(get('CODEX_HOME'), `${L.profile}\\.codex`)
  assert.equal(get('CLAUDE_CONFIG_DIR'), `${L.profile}\\.claude`)
  assert.equal(get('GH_CONFIG_DIR'), `${L.roaming}\\GitHub CLI`)
  for (const xdg of ['XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME', 'XDG_STATE_HOME']) assert.ok(get(xdg).startsWith(`${L.profile}\\`), xdg)
  for (const gone of ['NABLA_ROOT', 'NABLA_VAULT', 'T3CODE_THREAD_ID', 'NABLAENGINE_THREAD_ID', 'VITE_WS_URL', 'ELECTRON_RUN_AS_NODE', 'NODE_OPTIONS', 'OPENAI_API_KEY', 'GH_TOKEN',
    'AWS_SECRET_ACCESS_KEY', 'ANTHROPIC_BASE_URL', 'ONEDRIVE']) assert.equal(get(gone), undefined, gone)
  for (const kept of ['PATH', 'SYSTEMROOT', 'COMSPEC', 'USERNAME']) assert.ok(get(kept), kept)
  for (const value of Object.values(env)) assert.ok(!value.includes('C:\\Users\\someone\\AppData') || value.startsWith(SCRATCH), value)
})

test('a Windows command line splits the way the process sees its arguments', () => {
  assert.deepEqual(splitCommandLine('"C:\\Program Files\\Nabla Test\\Nabla Test.exe" --type=gpu-process "--user-data-dir=C:\\a b\\c" plain'),
    ['C:\\Program Files\\Nabla Test\\Nabla Test.exe', '--type=gpu-process', '--user-data-dir=C:\\a b\\c', 'plain'])
  assert.deepEqual(splitCommandLine('node.exe "C:\\x y\\bin.mjs" serve --base-dir "C:\\h\\engine\\\\"'), ['node.exe', 'C:\\x y\\bin.mjs', 'serve', '--base-dir', 'C:\\h\\engine\\'])
  assert.deepEqual(splitCommandLine('  a   b  '), ['a', 'b'])
  assert.deepEqual(splitCommandLine(''), [])
})

test('paths in a command line are found whole and after an equals sign', () => {
  assert.deepEqual(commandLinePaths('"C:\\a b\\x.exe" --app-path=C:\\a\\resources\\app.asar --lang=en-US --database="D:\\c d\\Crashpad" 5'),
    ['C:\\a b\\x.exe', 'C:\\a\\resources\\app.asar', 'D:\\c d\\Crashpad'])
})

test('a command line may only name the app folder and the scratch home, and never a forbidden port', () => {
  const opts = { allowed: [APP, SCRATCH], protectedRoots: REAL.protected, forbiddenPorts: FORBIDDEN_PORTS }
  const engine = `"${APP}\\resources\\engine\\node\\node.exe" "${APP}\\resources\\engine\\server\\apps\\server\\dist\\bin.mjs" serve --base-dir ` +
    `"${SCRATCH}\\Local\\Nabla Test\\engine" --host 127.0.0.1 --port 47222 --exit-on-stdin-eof`
  assert.deepEqual(commandLineFindings(engine, opts), [])
  assert.deepEqual(commandLineFindings(`"${APP}\\Nabla Test.exe" --inspect=0 --remote-debugging-port=0`, opts), [])
  assert.deepEqual(commandLineFindings(`"${APP}\\Nabla Test.exe" --user-data-dir=C:\\Users\\someone\\AppData\\Roaming\\Nabla Test`, opts)
    .map((f) => f.kind), ['protected'])
  assert.deepEqual(commandLineFindings(`"${APP}\\x.exe" --cwd=C:\\Users\\someone\\Documents`, opts).map((f) => f.kind), ['outside'])
  assert.deepEqual(commandLineFindings(`"${APP}\\x.exe" --base-dir C:\\Users\\someone\\.t3\\userdata`, opts).map((f) => f.kind), ['protected'])
  for (const port of [3773, 13773, 8000, 5173, 8100, 5273, 43773, 43733, 47217]) {
    assert.deepEqual(commandLineFindings(`"${APP}\\x.exe" --port ${port}`, opts).map((f) => f.port), [port], `--port ${port}`)
    assert.deepEqual(commandLineFindings(`"${APP}\\x.exe" --port=${port}`, opts).map((f) => f.port), [port], `--port=${port}`)
    assert.deepEqual(commandLineFindings(`"${APP}\\x.exe" --server http://127.0.0.1:${port}/api`, opts).map((f) => f.port), [port], `url ${port}`)
  }
  assert.deepEqual(commandLineFindings(`"${APP}\\x.exe" --mojo-platform-channel-handle=8000 --field-trial-handle=5173`, opts), [])    // 포트가 아닌 수
})

test('the smoke reads from the installed layer whether the engine still serves its own web', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-engine-layer-'))
  try {
    const dist = (layer) => path.join(root, layer, 'server', 'apps', 'server', 'dist')
    fs.mkdirSync(path.join(dist('pinned-before-u2c'), 'client'), { recursive: true })
    fs.writeFileSync(path.join(dist('pinned-before-u2c'), 'client', 'index.html'), '<!doctype html>')
    fs.mkdirSync(dist('server-only'), { recursive: true })
    fs.writeFileSync(path.join(dist('server-only'), 'bin.mjs'), '')
    assert.equal(engineServesWeb(path.join(root, 'pinned-before-u2c')), true)
    assert.equal(engineServesWeb(path.join(root, 'server-only')), false)
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('each process of the run gets its role from its image and arguments', () => {
  const p = (exe, cmd) => ({ exe, cmd })
  assert.equal(classifyProcess(p(`${APP}\\Nabla Test.exe`, `"${APP}\\Nabla Test.exe" --inspect=0`), APP), 'shell')
  assert.equal(classifyProcess(p(`${APP}\\Nabla Test.exe`, `"${APP}\\Nabla Test.exe" --type=renderer --user-data-dir=x`), APP), 'helper:renderer')
  assert.equal(classifyProcess(p(`${APP}\\resources\\python\\python.exe`, 'python.exe -X utf8 -B -m backend.serve --port 47218'), APP), 'backend')
  assert.equal(classifyProcess(p(`${APP}\\resources\\python\\python.exe`, 'python.exe -X utf8 -B -m backend.labs --home D:\\x --port 47601'), APP), 'labs')
  assert.equal(classifyProcess(p(`${APP}\\resources\\engine\\node\\node.exe`,
    `"${APP}\\resources\\engine\\node\\node.exe" "${APP}\\resources\\engine\\server\\apps\\server\\dist\\bin.mjs" serve --port 47222`), APP), 'engine')
  assert.equal(classifyProcess(p(`${APP}\\resources\\engine\\node\\node.exe`, `node.exe "${APP}\\x\\claude-history-worker.mjs"`), APP), 'engine-worker')
  assert.equal(classifyProcess(p('C:\\Windows\\System32\\conhost.exe', 'conhost.exe 0x4'), APP), 'other')
  assert.equal(classifyProcess(p(null, null), APP), 'other')
  assert.deepEqual(['shell', 'helper:gpu-process', 'backend', 'labs', 'engine', 'engine-worker', 'other'].filter((role) => !isOurs(role)), ['other'])
})

test('netstat lines read as local and remote ends with the owning process', () => {
  const text = [
    'Active Connections', '', '  Proto  Local Address          Foreign Address        State           PID',
    '  TCP    127.0.0.1:47218        0.0.0.0:0              LISTENING       4100',
    '  TCP    127.0.0.1:51000        127.0.0.1:47222        ESTABLISHED     4100',
    '  TCP    [::1]:47222            [::]:0                 LISTENING       4200',
    '  TCP    127.0.0.1:52000        127.0.0.1:8000         SYN_SENT        4200',
    '  TCP    127.0.0.1:53000        127.0.0.1:3773         ESTABLISHED     999',
  ].join('\r\n')
  const rows = parseNetstat(text)
  assert.equal(rows.length, 5)
  assert.deepEqual(rows[2], { proto: 'TCP', local: { addr: '[::1]', port: 47222 }, remote: { addr: '[::]', port: 0 }, state: 'LISTENING', pid: 4200 })
  const found = portFindings(rows, new Set([4100, 4200]), FORBIDDEN_PORTS)
  assert.deepEqual(found.map((f) => [f.pid, f.port]), [[4200, 8000]])           // 남(999)이 3773 에 붙은 것은 이 실행의 것이 아니다
})

test('logs are searched for every form a pairing token or key takes, and the finding never repeats the value', () => {
  const value = 'Zq9xY2v8LmN3pQ7rS1tU5wA0bC4dE6fG'
  const lines = [
    `token: ${value}`, `  Pairing URL: http://127.0.0.1:47222/pair#token=${value}`, `[stderr] app link: t3://pair?token=${value}`,
    `[stderr] app link: nabla-engine://pair?token=${value}`,
    `GET /?token=${value}&x=1`, `opened http://127.0.0.1:47218/#nabla-token=${value}`, '█▀▀▀▀▀█ ▄▄▄ █▀▀▀▀▀█', `key nck_${value}abcdefghij0`,
    `Authorization: Bearer ${value}`, `X-Nabla-Embed-Secret: ${'ab'.repeat(32)}`, `{"embedSecret":"${'0f'.repeat(32)}"}`,
  ]
  const found = leakFindings(lines.join('\n'), 'engine.log')
  assert.deepEqual([...new Set(found.map((f) => f.line))], lines.map((_, i) => i + 1))
  for (const f of found) {
    assert.equal(f.file, 'engine.log')
    assert.ok(!f.sample.includes(value) && !f.sample.includes('abab'), f.sample)
  }
  assert.deepEqual(leakFindings([
    'token: <hidden>', 'pairing url: <hidden>', 'http://127.0.0.1:47222/pair#token=<hidden>', 'Nabla chat engine is ready.',
    'GET /api/engine/status 200', 'the token was hidden from the log', `sha256 ${'ab'.repeat(32)}`, '----- 2026-11-17T00:00:00Z engine ready pid=1 port=47222 -----',
    // 엔진 웹의 WebSocket 주소(엔진의 trace 기록) — 장치 id 는 비밀이 아니고 `settingsSecretReferences` 는 능력 이름이다
    `"url.full":"http://127.0.0.1:47222/ws?clientDevice=${'cd'.repeat(32)}&clientCapabilities=settingsSecretReferences&frameParts=1"`,
  ].join('\n'), 'x.log'), [])
})

test('the differential download plan counts the new blocks the old installer does not hold', () => {
  const map = (checksums, sizes) => ({ version: '2', files: [{ name: 'file', offset: 0, checksums, sizes }] })
  const old = map(['a', 'b', 'c', 'a'], [10, 20, 30, 10])
  assert.deepEqual(blockmapPlan(old, map(['a', 'b', 'c'], [10, 20, 30])), { size: 60, download: 0, copy: 60, changed: 0, blocks: 3 })
  assert.deepEqual(blockmapPlan(old, map(['a', 'x', 'c', 'y'], [10, 5, 30, 7])), { size: 52, download: 12, copy: 40, changed: 2, blocks: 4 })
  assert.deepEqual(blockmapPlan(old, map(['b'], [21])), { size: 21, download: 21, copy: 0, changed: 1, blocks: 1 })   // 같은 체크섬 · 다른 크기는 받는다
  const gz = zlib.gzipSync(Buffer.from(JSON.stringify(old)))
  assert.deepEqual(parseBlockmap(gz), old)
})

test("the updater's own log says whether the download was differential and how much it fetched", () => {
  const text = [
    '2026-11-17T00:00:00.000Z [info] Download block maps (old: "http://127.0.0.1:47219/a.exe.blockmap", new: http://127.0.0.1:47219/a.exe.blockmap)',
    '2026-11-17T00:00:00.000Z [info] File has 45 changed blocks',
    '2026-11-17T00:00:00.000Z [info] Full: 260,077.28 KB, To download: 900.71 KB (0%)',
  ].join('\n')
  assert.deepEqual(differentialLog(text), { differential: true, fallback: false, cachedBlockmap: true, changedBlocks: 45, fullKB: 260077.28, downloadKB: 900.71, percent: 0 })
  const fallback = differentialLog([
    '[info] No cached blockmap for the old installer, downloading it from "http://127.0.0.1:47219/a.exe.blockmap"',
    '[error] Cannot download differentially, fallback to full download: Error: sha512 checksum mismatch',
  ].join('\n'))
  assert.equal(fallback.fallback, true)
  assert.equal(fallback.cachedBlockmap, false)
  assert.equal(fallback.differential, false)
  assert.deepEqual(differentialLog(''), { differential: false, fallback: false, cachedBlockmap: null, changedBlocks: null, fullKB: null, downloadKB: null, percent: null })
})

// ── 이 실행의 프로세스 — 고르기와 끝내기(Windows) ─────────────────────────────
// 스냅숏의 고르기는 PowerShell 안에서 돈다(남의 명령줄이 PowerShell 밖으로 나오지 않게) — 그 스크립트를 픽스처 프로세스 표로 돌려 잰다. 신원 · 끝내기 · 뿌리는
// 이 시험이 띄운 잠자는 node 로만 잰다. Windows 는 끝난 프로세스의 PID 를 곧 다른 프로세스에 준다 — 맨 PID 로 고르거나 끝내면 남의 것을 끝낸다
const onWindows = { skip: process.platform === 'win32' ? false : 'reads the Windows process table through Windows PowerShell' }
const T0 = Date.UTC(2026, 10, 18, 3, 0, 0)
const at = (s) => new Date(T0 + s * 1000).toISOString()
const SHELL = `${APP}\\Nabla Test.exe`
const NODE_EXE = 'C:\\Program Files\\nodejs\\node.exe'
const row = (pid, ppid, s, exe, cmd) => ({ pid, ppid, created: at(s), exe, name: path.win32.basename(exe), cmd: cmd === undefined ? `"${exe}"` : cmd, ws: 0 })
const picks = (list) => Object.fromEntries(list.map((p) => [p.pid, p.why]))
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

function snapshotOf(table, opts) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'engine-smoke-test-'))
  const fixture = path.join(dir, 'processes.json')
  fs.writeFileSync(fixture, JSON.stringify(table))
  try {
    return processSnapshot({ appDir: APP, home: SCRATCH, ...opts, fixture })
  } finally {
    fs.rmSync(dir, { recursive: true, force: true })
  }
}

// 잠자는 node 하나 — 시험이 끝나면 쥔 핸들로 끝낸다
function sleeper() {
  const child = spawn(process.execPath, ['-e', 'setTimeout(() => {}, 120000)'], { stdio: 'ignore', windowsHide: true })
  return { child, exited: once(child, 'exit'), started: once(child, 'spawn') }
}

async function stop({ child, exited }) {
  if (child.exitCode === null && child.signalCode === null) child.kill()
  await exited
}

test('a launched shell is a root only while its PID still names the process the smoke launched', onWindows, () => {
  const table = [
    row(10, 1, 0, 'C:\\Program Files\\Git\\usr\\bin\\bash.exe', 'bash'),
    row(100, 10, 1, NODE_EXE, `node engine-smoke.mjs --home ${SCRATCH}`),                    // 스모크 자신
    row(200, 100, 10, SHELL),                                                                // 지금 쥔 셸
    row(201, 200, 11, `${APP}\\resources\\python\\python.exe`, 'python.exe -m backend.serve'),
    row(202, 201, 12, 'C:\\Tools\\codex.exe', 'codex.exe --version'),                        // 셸 트리의 벤더 CLI
    row(203, 200, 5, 'C:\\Other\\old.exe', 'old.exe'),                                       // 셸보다 먼저 뜬 남 — 끝난 옛 부모의 PID 가 셸에 갔다
    row(400, 1, 0, 'C:\\Windows\\explorer.exe', 'explorer.exe'),
    row(300, 400, 20, 'C:\\Users\\someone\\AppData\\Local\\Other\\Other.exe', 'other.exe'),  // 끝난 첫 셸(300)의 PID 를 다시 받은 남
    row(301, 300, 21, 'C:\\Other\\worker.exe', 'worker.exe'),                                // 그 남의 자식
    row(500, 400, 30, 'C:\\Other\\impostor.exe', 'impostor.exe'),                            // 뜬 때는 적힌 그대로지만 실행 파일이 다르다
  ]
  const roots = [{ pid: 200, created: at(10), exe: SHELL }, { pid: 300, created: at(2), exe: SHELL }, { pid: 500, created: at(30), exe: SHELL }]
  assert.deepEqual(picks(snapshotOf(table, { roots, self: 100, since: T0 })), { 200: 'tree', 201: 'tree', 202: 'tree' })
  assert.throws(() => processSnapshot({ roots: [200], appDir: APP, home: SCRATCH }), /identit/)            // 맨 PID 는 뿌리가 아니다
})

test('a process is picked for naming the scratch home only as an orphan born during the run that names the home as a whole folder', onWindows, () => {
  const ps = 'C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe'
  const table = [
    row(10, 1, 0, 'C:\\Program Files\\Git\\usr\\bin\\bash.exe', `bash -c "node engine-smoke.mjs --home ${SCRATCH}"`),     // 스모크를 띄운 셸
    row(100, 10, 1, NODE_EXE, `node engine-smoke.mjs --home ${SCRATCH}`),                                                  // 스모크 자신
    row(120, 100, 40, NODE_EXE, `node local-feed.mjs --dir ${SCRATCH}\\feed`),                                            // 스모크가 띄운 피드
    row(600, 10, 60, ps, `powershell -c "while(!(Test-Path '${SCRATCH}.report.json')){sleep 5}"`),                       // 보고서를 기다리는 남의 폴러
    row(601, 10, 61, ps, `powershell -c "Get-Content '${SCRATCH}\\Local\\Nabla Test\\data\\logs\\engine.log' -Wait"`),    // 홈 안의 기록을 읽는 남(부모가 살아 있다)
    row(602, 10, 62, NODE_EXE, `node other-smoke.mjs --home ${SCRATCH}2`),                                                // 이름의 앞부분만 같은 다른 홈
    row(603, 999, 63, 'C:\\Tools\\codex.exe', `codex.exe --cd "${SCRATCH}\\Local\\Nabla Test\\engine\\worktrees\\x"`),    // 부모(엔진)가 끝난 이 실행의 고아
    row(604, 603, 64, 'C:\\Windows\\System32\\conhost.exe', 'conhost.exe 0x4'),                                           // 그 고아의 자식
    row(605, 998, 3, NODE_EXE, `node old.mjs ${SCRATCH}\\x`),                                                              // 스모크보다 먼저 뜬 고아
    row(606, 607, 65, NODE_EXE, `node w.mjs ${SCRATCH.replace(/\\/g, '/')}/Local/x`),                                      // 부모의 PID 가 늦게 뜬 남에게 간 고아(빗금 경로)
    row(607, 10, 70, 'C:\\Windows\\notepad.exe', 'notepad.exe'),
    row(608, 997, 66, 'C:\\Windows\\System32\\cmd.exe', `cmd /c dir ${SCRATCH}`),                                           // 홈으로 끝나는 명령줄
    row(609, 996, 67, 'C:\\Tools\\tail.exe', `tail -f "${SCRATCH}-builds\\log.txt"`),                                       // 이름의 앞부분만 같은 형제 폴더
    row(610, 995, 68, `${APP}\\resources\\engine\\node\\node.exe`, 'node.exe worker.mjs'),                                 // 앱 폴더의 실행 파일
  ]
  assert.deepEqual(picks(snapshotOf(table, { roots: [], self: 100, since: T0 + 5000 })), { 603: 'home', 604: 'home', 606: 'home', 608: 'home', 610: 'app' })
})

test('a leftover is ended only while its PID still names the process the snapshot saw', onWindows, async () => {
  const s = sleeper()
  try {
    await s.started
    const seen = processIdentities([s.child.pid]).get(s.child.pid)
    assert.ok(seen && seen.created, 'the identity of a live process')
    assert.equal(seen.exe.toLowerCase(), process.execPath.toLowerCase())
    // 같은 PID 를 다시 받은 남(뜬 때가 다르다)으로 적힌 것은 끝내지 않는다
    const other = endProcesses([{ pid: s.child.pid, created: new Date(Date.parse(seen.created) - 1000).toISOString() }])
    await pause(500)
    assert.equal(s.child.exitCode, null, 'a process that started at another time was ended')
    assert.deepEqual(other.map((r) => r.state), ['reused'])
    assert.deepEqual(stillRunning([{ pid: s.child.pid, created: seen.created }]).map((p) => p.pid), [s.child.pid])
    assert.deepEqual(endProcesses([{ pid: process.pid, created: seen.created }]), [])                     // 스모크는 제 몸을 끝내지 않는다
    assert.deepEqual(endProcesses([{ pid: s.child.pid, created: seen.created }]).map((r) => r.state), ['ended'])
    await s.exited
    assert.deepEqual(stillRunning([{ pid: s.child.pid, created: seen.created }]), [])
  } finally {
    await stop(s)
  }
})

test('the identity read at launch is what the snapshot matches a root against', onWindows, async () => {
  const s = sleeper()
  try {
    await s.started
    const seen = processIdentities([s.child.pid]).get(s.child.pid)
    const opts = { appDir: path.join(os.tmpdir(), 'engine-smoke-no-app'), home: path.join(os.tmpdir(), 'engine-smoke-no-home') }
    const asRoot = processSnapshot({ ...opts, roots: [{ pid: s.child.pid, created: seen.created, exe: seen.exe }] })
    const root = asRoot.find((p) => p.pid === s.child.pid)
    assert.deepEqual(root && [root.why, root.created], ['tree', seen.created])
    // 그 밖은 그 뿌리가 띄운 것뿐이다(콘솔 프로그램의 conhost 는 그 프로그램의 자식으로 뜬다)
    assert.deepEqual(asRoot.filter((p) => p.pid !== s.child.pid && p.ppid !== s.child.pid), [])
    assert.deepEqual(processSnapshot({ ...opts, roots: [] }), [])                                         // 뿌리가 아니면 스모크가 띄운 제 도우미다
  } finally {
    await stop(s)
  }
})

test('a launched shell stays a root only while the smoke holds its process, and the last resort ends it through that handle', onWindows, async () => {
  const launched = []
  const electron = {
    // 시험판 대신 잠자는 node — launchApp 이 그 신원을 읽고 뿌리로 잡는다
    launch: async () => {
      const s = sleeper()
      launched.push(s)
      await s.started
      return { process: () => s.child, firstWindow: async () => ({ waitForURL: async () => {}, url: () => 'http://127.0.0.1:1/' }) }
    },
  }
  const ctx = { roots: new Map(), layout: { exe: process.execPath }, env: process.env, home: os.tmpdir(), electron }
  try {
    const first = await launchApp(ctx)
    const second = await launchApp(ctx)
    assert.deepEqual(liveRoots(ctx).map((r) => r.pid), [first.pid, second.pid])
    launched[0].child.kill()
    await launched[0].exited
    // 끝난 셸의 PID 는 이제 남의 것일 수 있다 — 뿌리에서 빠지고, 마지막 막이도 그 PID 에 닿지 않는다
    assert.deepEqual(liveRoots(ctx).map((r) => r.pid), [second.pid])
    assert.deepEqual([...ctx.roots.keys()], [second.pid])
    assert.deepEqual(endRoots(ctx), [second.pid])
    await launched[1].exited
    assert.deepEqual(endRoots(ctx), [])
    // 띄운 것이 시험판의 실행 파일이 아니면 뿌리로 잡지 않고 끝낸다
    await assert.rejects(launchApp({ ...ctx, layout: { exe: 'C:\\nowhere\\Nabla Test.exe' } }), /is not C:\\nowhere/)
    await launched[2].exited
    assert.deepEqual(liveRoots(ctx), [])
  } finally {
    for (const s of launched) await stop(s)
  }
})

test('the end sweep ends a launch wrapped in a shell, the way Playwright launches Electron, and everything under it by identity', onWindows, async () => {
  // Playwright 는 Windows 에서 Electron 을 `shell: true` 로 띄운다 — 쥔 것은 cmd.exe 이고 앱은 그 자식이다
  const wrapper = spawn(`"${process.execPath}" -e "setTimeout(() => {}, 120000)"`, { shell: true, stdio: 'ignore', windowsHide: true })
  const exited = once(wrapper, 'exit')
  const ctx = { t: createReport('sweep-test'), roots: new Map(), since: Date.now(),
    layout: { dir: path.join(os.tmpdir(), 'engine-smoke-no-app') }, home: path.join(os.tmpdir(), 'engine-smoke-no-home') }
  const say = console.log
  console.log = () => {}                                       // 판정 기록의 말은 시험 출력에 싣지 않는다
  try {
    await once(wrapper, 'spawn')
    const root = holdRoot(ctx, wrapper, process.execPath)
    assert.equal(root.exe.toLowerCase(), (process.env.ComSpec || 'C:\\Windows\\System32\\cmd.exe').toLowerCase())
    let app = null
    for (let i = 0; i < 40 && !app; i++) {
      app = runSnapshot(ctx).find((p) => p.ppid === wrapper.pid && p.name.toLowerCase() === 'node.exe') || null
      if (!app) await pause(250)
    }
    assert.ok(app && app.why === 'tree', 'the wrapped app is picked as part of the root tree')
    assert.equal(await sweepAtEnd(ctx), true)
    const check = ctx.t.report.checks.find((c) => c.name === 'nothing of this run was left running at the end')
    assert.ok(check && !check.ok)
    assert.deepEqual(check.detail.filter((p) => [wrapper.pid, app.pid].includes(p.pid)).map((p) => [p.pid, p.ended]), [[wrapper.pid, 'ended'], [app.pid, 'ended']])
    await exited
    assert.deepEqual(stillRunning([app]), [])
    assert.deepEqual(liveRoots(ctx), [])
  } finally {
    console.log = say
    if (wrapper.exitCode === null && wrapper.signalCode === null) wrapper.kill()
  }
})
