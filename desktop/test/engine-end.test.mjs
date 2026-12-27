// 업데이트 설치 앞에서 끝나지 않은 채팅 엔진을 끝내는 손(`src/engine-end.js`, D659 · B08) — 감독이 띄운 그 엔진임이 확인된 프로세스만 끝내는가(층의 node ·
// 시작 시각 · 쥔 핸들), 자식에게 셸의 환경을 물려주지 않는가. 판정과 넘기는 값은 가짜 도구로, 명령 글이 실제로 그렇게 도는지는 Windows 에서 진짜
// PowerShell 로 잰다 — 그때 끝나는 것은 이 시험이 임시 폴더에 만든 층에서 직접 띄운 프로세스뿐이다. `node --test desktop/test`.
import assert from 'node:assert/strict'
import { execFile, spawn } from 'node:child_process'
import fs from 'node:fs'
import { createRequire } from 'node:module'
import os from 'node:os'
import path from 'node:path'
import { test } from 'node:test'

const require = createRequire(import.meta.url)
const end = require('../src/engine-end.js')

const LAYER = 'C:\\Users\\someone\\AppData\\Local\\Programs\\Nabla\\resources\\engine'
const ENV = { SystemRoot: 'C:\\Windows', PATH: 'C:\\Windows\\System32' }
// 감독이 상태 파일에 적는 꼴(epoch 초)과 그 시각의 FILETIME(1601-01-01 UTC 부터의 100ns 수)
const STARTED = 1763370000.5
const TICKS = '134078436005000000'
const NONE = { ended: [], failed: [], foreign: [], unknown: [], gone: [] }

// 부른 것을 적는 가짜 도구
function fakeRun(answer = { error: null, stdout: '' }) {
  const seen = []
  const run = async (exe, args, options) => { seen.push({ exe, args, options }); return typeof answer === 'function' ? answer() : answer }
  return { run, seen }
}

test('the command text is a constant: the layer, the engine image and the identities travel as environment values, never inside the text', async () => {
  // 경로의 따옴표 · 한글 · PowerShell 의 글자가 명령이 되지 않는다 - 글은 부를 때마다 같고 값은 env 에만 있다
  const odd = "C:\\Users\\O'Brien $(calc) `whoami`\\한글 폴더\\resources\\engine"
  const { run, seen } = fakeRun()
  await end.endEngine({ engines: [{ pid: 41, started: STARTED }, { pid: 42, started: STARTED + 1 }], layer: odd, platform: 'win32', env: ENV, run })
  await end.endEngine({ engines: [{ pid: 7, started: STARTED }], layer: LAYER, platform: 'win32', env: ENV, run })
  assert.equal(seen.length, 2)
  for (const call of seen) {
    assert.equal(call.exe, 'C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe')
    assert.deepEqual(call.args, ['-NoProfile', '-NonInteractive', '-Command', end.END_SCRIPT])
    assert.equal(call.options.windowsHide, true)
    assert.equal(call.options.timeout, end.END_TIMEOUT_MS)
    // 셸의 작업 폴더(설치 폴더일 수 있다)를 물려주지 않는다 - 프로필을 못 찾는 PowerShell 은 모듈 캐시를 작업 폴더에 쓴다
    assert.equal(call.options.cwd, 'C:\\Windows\\System32\\WindowsPowerShell\\v1.0')
  }
  assert.equal(seen[0].options.env[end.LAYER_ENV], `${odd}\\`)
  // 엔진의 실행 파일은 층의 node 하나다 - 셸이 백엔드에 넘기는 NABLA_ENGINE_NODE 와 같은 자리(`env.js` 의 engineEnv)
  assert.equal(seen[0].options.env[end.IMAGE_ENV], `${odd}\\node\\node.exe`)
  assert.equal(seen[0].options.env[end.PIDS_ENV], `41:${TICKS},42:134078436015000000`)
  assert.equal(seen[1].options.env[end.LAYER_ENV], `${LAYER}\\`)
  assert.equal(seen[1].options.env[end.IMAGE_ENV], `${LAYER}\\node\\node.exe`)
  assert.equal(seen[1].options.env[end.PIDS_ENV], `7:${TICKS}`)
  assert.ok(!end.END_SCRIPT.includes('"') && !/[\r\n]/.test(end.END_SCRIPT), 'one line without double quotes survives as one argument')
  assert.ok(!end.END_SCRIPT.includes('Brien') && !end.END_SCRIPT.includes(LAYER) && !end.END_SCRIPT.includes(TICKS))
  assert.ok(end.END_TIMEOUT_MS > 0 && end.END_TIMEOUT_MS <= 10_000)
})

test('the tool gets a short list of Windows names from the shell environment and nothing else', async () => {
  // 셸의 환경에는 사용자가 둔 API 키 · 토큰과 개발 상주의 NABLA_* 가 있을 수 있다 - 이름의 대소문자가 어떻든 PowerShell 로 넘어가지 않는다
  const secret = 'synthetic-credential-value'
  const shell = {
    SystemRoot: 'C:\\Windows', windir: 'C:\\Windows', Path: 'C:\\somewhere;C:\\Windows\\System32', TEMP: 'C:\\t', tmp: 'C:\\t',
    UserProfile: 'C:\\Users\\someone', LOCALAPPDATA: 'C:\\Users\\someone\\AppData\\Local', PSModulePath: 'C:\\other-powershell\\Modules',
    NABLA_API_TOKEN: secret, Nabla_Database_Url: secret, nabla_root: secret, OPENAI_API_KEY: secret, anthropic_api_key: secret,
    Notify_Slack_Secret: secret, GITHUB_TOKEN: secret, AWS_SECRET_ACCESS_KEY: secret, CLAUDE_CODE_OAUTH_TOKEN: secret, some_password: secret,
    HTTPS_PROXY: secret, NODE_OPTIONS: '--require x', ELECTRON_RUN_AS_NODE: '1',
    // 셸이 싣는 이름과 표기만 다른 이름 - Windows 에서는 같은 이름이라, 물려주면 층의 경로가 둘이 된다
    END_engine_layer: 'C:\\somewhere-else\\', end_engine_pids: '4:1', End_Engine_Image: 'C:\\somewhere-else\\node.exe',
    ComSpec: undefined,                                                                                  // 글이 아닌 값은 고른 이름이어도 싣지 않는다
  }
  const { run, seen } = fakeRun()
  await end.endEngine({ engines: [{ pid: 41, started: STARTED }], layer: LAYER, platform: 'win32', env: shell, run })
  const given = seen[0].options.env
  const names = Object.keys(given)
  assert.deepEqual(names.map((name) => name.toUpperCase()).sort(),
    ['END_ENGINE_IMAGE', 'END_ENGINE_LAYER', 'END_ENGINE_PIDS', 'LOCALAPPDATA', 'PATH', 'SYSTEMROOT', 'TEMP', 'TMP', 'USERPROFILE', 'WINDIR'])
  assert.equal(new Set(names.map((name) => name.toUpperCase())).size, names.length, 'no name is there twice in two spellings')
  assert.ok(!JSON.stringify(given).includes(secret), 'no credential value reaches the tool')
  assert.deepEqual([given.tmp, given.UserProfile], ['C:\\t', 'C:\\Users\\someone'])                    // 고른 이름은 받은 표기 그대로다
  assert.equal(given.PATH, 'C:\\Windows\\System32', 'the search path is the system folder, not the one the shell inherited')
  assert.deepEqual([given[end.LAYER_ENV], given[end.IMAGE_ENV], given[end.PIDS_ENV]], [`${LAYER}\\`, `${LAYER}\\node\\node.exe`, `41:${TICKS}`])
  // 허용 목록 자체 - Windows 가 프로세스에 주는 기본 이름뿐이고 자격이 실릴 이름은 없다. 이름을 더하려면 이 목록과 거버넌스 시험을 함께 고친다
  assert.deepEqual([...end.TOOL_ENV], [
    'SystemRoot', 'windir', 'SystemDrive', 'ComSpec', 'PATHEXT', 'TEMP', 'TMP',
    'USERPROFILE', 'LOCALAPPDATA', 'APPDATA', 'ProgramData', 'ProgramFiles', 'ProgramFiles(x86)', 'ProgramW6432',
    'PROCESSOR_ARCHITECTURE', 'NUMBER_OF_PROCESSORS', 'OS',
  ])
  assert.deepEqual(end.TOOL_ENV.filter((name) => /TOKEN|SECRET|KEY|PASS|CRED|AUTH|NABLA|PROXY|URL|OPTIONS|MODULE/i.test(name)), [])
  // 이 시험을 돌리는 진짜 환경에서도 같다(기본값은 셸의 process.env 다) - 고른 것은 허용 목록의 이름과 지어 넣은 PATH 뿐이다
  const allowed = new Set([...end.TOOL_ENV.map((name) => name.toUpperCase()), 'PATH', 'EXTRA'])
  process.env.NABLA_ENGINE_END_TEST_TOKEN = secret
  try {
    const real = end.toolEnv(process.env, { EXTRA: '1' })
    assert.deepEqual(Object.keys(real).filter((name) => !allowed.has(name.toUpperCase())), [])
    assert.ok(!JSON.stringify(real).includes(secret))
  } finally {
    delete process.env.NABLA_ENGINE_END_TEST_TOKEN
  }
  assert.deepEqual(end.toolEnv(null, { A: '1' }), { PATH: 'C:\\Windows\\System32', A: '1' })
})

test('a process is ended only through the handle its identity was checked on: the image and the start time first, the number never again', async () => {
  const script = end.END_SCRIPT
  const at = (text) => { const found = script.indexOf(text); assert.ok(found >= 0, text); return found }
  const rising = (places, why) => assert.deepEqual(places, [...places].sort((a, b) => a - b), why)
  // 엔진 - 핸들을 먼저 쥐고(그동안 Windows 는 그 번호를 다른 프로세스에 주지 않는다) 경로와 시작 시각을 맞댄 뒤, 그 프로세스 객체로 끝낸다
  rising([
    at('$p = Get-Process -Id $id -ErrorAction Stop'), at('$null = $p.Handle'), at('$image = $p.Path'), at('$born = $p.StartTime.ToFileTimeUtc()'),
    at("[string]::Equals($image, $node, 'OrdinalIgnoreCase')"), at(`[math]::Abs($born - $want) -gt ${end.START_TOLERANCE_TICKS}`), at('$p.Kill()'),
  ], 'hold the handle, compare the image and the start time, only then end that very process')
  // 자식 - 부모(핸들을 쥔 채다)의 번호를 부모로 적은 것 가운데 부모보다 늦게 떴고 실행 파일이 층 안인 것만, 같은 순서로
  rising([
    at("Get-CimInstance Win32_Process -Filter ('ParentProcessId=' + $parent.Id)"), at('$child = Get-Process -Id $row.ProcessId -ErrorAction Stop'),
    at('$null = $child.Handle'), at('$child.StartTime -ge $parent.StartTime'), at("$child.Path.StartsWith($layer, 'OrdinalIgnoreCase')"), at('$child.Kill()'),
  ], 'a child is ended only after the same checks on its own handle')
  assert.ok(at('$p.Kill()') < at('Get-CimInstance'), 'the engine is ended before its children are listed, so it cannot start more')
  assert.equal(script.split('.Kill()').length - 1, 2, 'the two Kill calls are the only way anything ends')
  assert.ok(!/taskkill|Stop-Process|TerminateProcess|\/PID|\/F\b|Invoke-Expression|\biex\b/i.test(script), 'nothing ends a process by its number or runs text')
  assert.match(script, /if \(-not \$image -or \$null -eq \$born\) \{ Write-Output \('unknown ' \+ \$id\); continue \}/)   // 물을 수 없으면 건드리지 않는다
  assert.match(script, /\{ Write-Output \('foreign ' \+ \$id\); continue \}/)                             // 엔진이 아니면 건드리지 않는다
  assert.match(script, /catch \{ Write-Output \('gone ' \+ \$id\); continue \}/)
  at("if ($entry -notmatch '^(\\d{1,9}):(\\d{1,18})$') { continue }")                                    // 숫자 둘의 꼴이 아닌 값은 읽지 않는다
  assert.equal(end.START_TOLERANCE_TICKS, 5_000_000, 'half a second, the tolerance the backend uses for a process identity')
  // 곁의 폴더(`engine-old`)가 층으로 읽히지 않게 구분자로 끝낸다 - 이미 구분자로 끝나면 더하지 않는다
  const { run, seen } = fakeRun()
  const engines = [{ pid: 7, started: STARTED }]
  await end.endEngine({ engines, layer: `${LAYER}\\`, platform: 'win32', env: ENV, run })
  await end.endEngine({ engines, layer: `${LAYER}\\..\\engine`, platform: 'win32', env: ENV, run })
  assert.deepEqual(seen.map((call) => call.options.env[end.LAYER_ENV]), [`${LAYER}\\`, `${LAYER}\\`])
  assert.deepEqual(seen.map((call) => call.options.env[end.IMAGE_ENV]), [`${LAYER}\\node\\node.exe`, `${LAYER}\\node\\node.exe`])
})

test('only an identity with a real pid and a start time is asked about, each once, and with nothing to ask nothing runs', async () => {
  const { run, seen } = fakeRun()
  const got = await end.endEngine({
    engines: [
      { pid: 41, started: STARTED }, null, { pid: 41, started: STARTED }, { pid: 0, started: STARTED }, { pid: -3, started: STARTED },
      { pid: 1.5, started: STARTED }, { pid: '42', started: STARTED }, undefined, { pid: 43, started: STARTED + 1 },
      { pid: 44 }, { pid: 45, started: null }, { pid: 46, started: 'yesterday' }, { pid: 47, started: -5 }, { pid: 1_000_000_000, started: STARTED },
      { pid: 48, started: null }, { pid: 48, started: STARTED },                 // 같은 PID - 시작 시각을 아는 쪽을 쓴다
    ],
    layer: LAYER, platform: 'win32', env: ENV, run,
  })
  assert.equal(seen[0].options.env[end.PIDS_ENV], `41:${TICKS},43:134078436015000000,48:${TICKS}`)
  // 시작 시각을 모르는 PID 는 묻지도 않는다 - 그 번호가 아직 엔진인지 가릴 수 없다
  assert.deepEqual(got, { ...NONE, unknown: [44, 45, 46, 47] })
  const unknown = await end.endEngine({ engines: [{ pid: 44 }, { pid: 45, started: null }], layer: LAYER, platform: 'win32', env: ENV, run })
  assert.deepEqual(unknown, { ...NONE, unknown: [44, 45] })
  assert.equal(seen.length, 1, 'with no start time for any of them the tool is not run')
  for (const nothing of [
    { engines: [null, undefined, { pid: 0, started: STARTED }], layer: LAYER, platform: 'win32' },   // 엔진이 뜬 적이 없다(engine.json 이 없었다)
    { engines: [{ pid: 41, started: STARTED }], layer: null, platform: 'win32' },                    // 엔진을 싣지 않는 판
    { engines: [{ pid: 41, started: STARTED }], layer: '', platform: 'win32' },
    { engines: { pid: 41, started: STARTED }, layer: LAYER, platform: 'win32' },
    { layer: LAYER, platform: 'win32' },
    { engines: [{ pid: 41, started: STARTED }], layer: LAYER, platform: 'linux' },                   // 설치 프로그램은 Windows 에만 있다
    { engines: [{ pid: 41, started: STARTED }], layer: LAYER, platform: 'darwin' },
  ]) assert.equal(await end.endEngine({ ...nothing, env: ENV, run }), null, JSON.stringify(nothing))
  assert.equal(seen.length, 1)
})

test('a start time becomes the 100 ns count Windows keeps, or nothing when it is not a usable time', () => {
  assert.equal(end.startTicks(STARTED), TICKS)
  assert.equal(end.startTicks(1), '116444736010000000')                        // 1970-01-01 의 1초 뒤
  assert.match(end.startTicks(Date.now() / 1000), /^\d{18}$/)
  for (const odd of [undefined, null, '1763370000.5', NaN, Infinity, 0, -1, 8e10, {}, [STARTED]]) {
    assert.equal(end.startTicks(odd), null, String(odd))
  }
})

test('the answer says which pids were ended and which were left alone, and a tool that fails ended nothing', async () => {
  assert.deepEqual(end.parseEnded('ended 41\r\nforeign 42\r\nunknown 4\r\ngone 43\r\nfailed 44\r\n'),
    { ended: [41], failed: [44], foreign: [42], unknown: [4], gone: [43] })
  // 그 꼴이 아닌 줄(도구의 경고 · 빈 줄 · 다른 낱말)은 버리고, 같은 PID 는 한 번만 센다
  assert.deepEqual(end.parseEnded('WARNING: something\n\nended 41 extra words\nENDED 41\n ended 41 \nended 41\nended x\nkilled 9\nfailed 44 -1\n'),
    { ...NONE, ended: [41], failed: [44] })
  for (const none of [null, undefined, '', 7]) assert.deepEqual(end.parseEnded(none), NONE)
  const engines = [{ pid: 41, started: STARTED }, { pid: 42, started: STARTED }, { pid: 50 }]
  let { run } = fakeRun({ error: null, stdout: 'ended 41\r\ngone 42\r\nended 50\r\nended 999\r\n' })
  // 묻지 않은 PID 의 줄(시작 시각이 없어 넘기지 않은 50 · 넘긴 적 없는 999)은 세지 않는다
  assert.deepEqual(await end.endEngine({ engines, layer: LAYER, platform: 'win32', env: ENV, run }), { ...NONE, ended: [41], gone: [42], unknown: [50] })
  ;({ run } = fakeRun({ error: 'timed out', stdout: '' }))
  assert.deepEqual(await end.endEngine({ engines: engines.slice(0, 1), layer: LAYER, platform: 'win32', env: ENV, run }), { ...NONE, error: 'timed out' })
  // 도구를 띄우다 던져도 호출부로 던지지 않는다 - 되돌리지 않는 단계에서 불린다
  ;({ run } = fakeRun(() => { throw new Error('spawn EPERM') }))
  assert.deepEqual(await end.endEngine({ engines: engines.slice(0, 1), layer: LAYER, platform: 'win32', env: ENV, run }), { ...NONE, error: 'spawn EPERM' })
})

test('PowerShell is called by its full path under the system root, never by name', () => {
  assert.equal(end.powershellPath({ SystemRoot: 'D:\\WinNT' }), 'D:\\WinNT\\System32\\WindowsPowerShell\\v1.0\\powershell.exe')
  assert.equal(end.powershellPath({ windir: 'C:\\Windows' }), 'C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe')
  assert.equal(end.powershellPath({ SYSTEMROOT: 'E:\\Win', windir: 'C:\\Windows' }), 'E:\\Win\\System32\\WindowsPowerShell\\v1.0\\powershell.exe')
  for (const odd of [{}, { SystemRoot: 'Windows' }, { SystemRoot: '' }, { SystemRoot: 7 }, null]) {
    assert.equal(end.powershellPath(odd), 'C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe', JSON.stringify(odd))
  }
})

// 진짜 PowerShell — 임시 폴더에 엔진 층을 만들고(`<층>\node\node.exe` 는 이 node 의 사본이다) 그 node 로 엔진 대신 프로세스를 띄운다. 그 프로세스는 자식 둘을
// 띄운다: 층의 node 로 하나(엔진의 일꾼), 층 밖의 node 로 하나(터미널의 셸 같은 것). 끝나는 것은 신원이 맞는 엔진과 층 안의 자식뿐이어야 한다. 끝내는 손이
// 건드릴 수 있는 것은 실행 파일이 그 임시 층인 프로세스뿐이므로 이 시험이 직접 띄운 것 말고는 끝날 수 없다. 뒷정리도 번호로 끝내지 않는다 - 남은
// 프로세스는 표지 파일을 보고 스스로 끝난다. 바쁜 기계에서는 PowerShell 이 뜨는 데만 십수 초가 걸리기도 해(2026-12-13 실측 0.8 ~ 20초) 상한을 넉넉히
// 주고, 그래도 넘기면 판정을 잴 수 없었던 것이라 건너뛴다(셸의 상한은 END_TIMEOUT_MS 이고, 넘기면 아무것도 끝내지 않는다 - 위의 가짜 도구 시험이 잰다).
const REAL = process.platform === 'win32' && fs.existsSync(end.powershellPath())
const alive = (pid) => { try { process.kill(pid, 0); return true } catch (err) { return err.code === 'EPERM' } }
async function until(what, predicate, ms = 20_000) {
  const stop = Date.now() + ms
  while (Date.now() < stop) {
    if (predicate()) return true
    await new Promise((resolve) => setTimeout(resolve, 50))
  }
  return assert.fail(`timed out waiting for ${what}`)
}
// 표지 파일이 생기면 스스로 끝나는 프로세스 - 못 보더라도 5분 뒤에는 끝난다
const IDLE = "const fs = require('node:fs')\n" +
  'setInterval(() => { if (fs.existsSync(process.argv[2])) process.exit(0) }, 200)\n' +
  'setTimeout(() => process.exit(0), 300000)\n'
// 엔진 대신 - 자식 둘의 PID 를 한 줄로 알리고 자기도 표지 파일을 기다린다. 인자: 층 밖의 node, 위의 스크립트, 표지 파일. 자식은 떼어서 띄운다 - node 는
// 떼지 않은 자식을 부모가 끝나면 같이 끝나는 Job 에 넣어, 그대로면 엔진을 끝낸 것만으로 둘 다 사라져 누가 끝냈는지 가릴 수 없다
const ENGINE = "const cp = require('node:child_process')\n" +
  'const [outer, idle, stop] = process.argv.slice(2)\n' +
  "const quiet = { stdio: 'ignore', windowsHide: true, detached: true }\n" +
  'const inside = cp.spawn(process.execPath, [idle, stop], quiet)\n' +
  'const outside = cp.spawn(outer, [idle, stop], quiet)\n' +
  "console.log(inside.pid + ' ' + outside.pid)\n" +
  "process.argv[2] = stop\nrequire(idle)\n"
function firstLine(child) {
  return new Promise((resolve, reject) => {
    child.once('error', reject)
    child.once('exit', (code) => reject(new Error(`the stand-in engine exited early (${code})`)))
    child.stdout.once('data', (chunk) => resolve(String(chunk).trim().split(' ').map(Number)))
  })
}
// 그 프로세스들이 뜬 시각 - 감독이 상태 파일에 적는 값과 같은 것(OS 가 잰 생성 시각, epoch 초). null 이면 PowerShell 이 답하지 못했다
function startedOf(pids) {
  const exe = end.powershellPath()
  const script = "foreach ($id in ($env:STARTED_OF -split ',')) { try { Write-Output ($id + ' ' + (Get-Process -Id $id -ErrorAction Stop).StartTime.ToFileTimeUtc()) } catch { } }"
  return new Promise((resolve) => {
    execFile(exe, ['-NoProfile', '-NonInteractive', '-Command', script], {
      cwd: path.dirname(exe), windowsHide: true, timeout: 60_000, encoding: 'utf8', env: end.toolEnv(process.env, { STARTED_OF: pids.join(',') }),
    }, (err, stdout) => {
      const born = new Map(String(stdout || '').split(/\r?\n/).map((line) => line.trim().split(' ')).filter((pair) => pair.length === 2)
        .map(([pid, ticks]) => [Number(pid), Number(ticks) / 1e7 - 11_644_473_600]))
      resolve(err || pids.some((pid) => !born.has(pid)) ? null : born)
    })
  })
}
// 끝난 프로세스의 PID — 이 시험이 띄운 node 하나가 끝나기를 기다린다
function exitedPid() {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, ['-e', ''], { stdio: 'ignore', windowsHide: true })
    child.once('error', reject)
    child.once('exit', () => resolve(child.pid))
  })
}

test('a real engine is ended with the helper that runs from its layer; a wrong start time, another image and a child outside the layer are left alone',
  { skip: REAL ? false : 'needs Windows PowerShell', timeout: 240_000 }, async (t) => {
    const root = fs.realpathSync.native(fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-engine-end-')))
    const layer = path.join(root, 'engine')
    const node = path.join(layer, 'node', 'node.exe')
    const stop = path.join(root, 'stop')
    const slow = (answer) => Boolean(answer && answer.error === 'timed out')
    let engine = null
    let helpers = []
    try {
      fs.mkdirSync(path.dirname(node), { recursive: true })
      fs.copyFileSync(process.execPath, node)
      fs.writeFileSync(path.join(root, 'idle.cjs'), IDLE)
      fs.writeFileSync(path.join(root, 'engine.cjs'), ENGINE)
      engine = spawn(node, [path.join(root, 'engine.cjs'), process.execPath, path.join(root, 'idle.cjs'), stop],
        { stdio: ['ignore', 'pipe', 'ignore'], windowsHide: true })
      helpers = await firstLine(engine)
      const [inside, outside] = helpers
      assert.ok(Number.isInteger(inside) && Number.isInteger(outside) && alive(engine.pid) && alive(inside) && alive(outside))
      const born = await startedOf([engine.pid, outside])
      if (!born) return t.skip('PowerShell did not answer within a minute on this machine')
      const me = { pid: engine.pid, started: born.get(engine.pid) }
      const other = { pid: outside, started: born.get(outside) }
      const exited = await exitedPid()
      // 남의 것 - 번호는 엔진의 것이지만 시작 시각이 다르다(그 번호를 다시 받은 다른 프로세스와 같은 처지), 시작 시각은 맞지만 실행 파일이 층의 node 가
      // 아니다, 그 번호의 프로세스가 이미 없다(그 사이 번호가 다시 쓰였으면 남의 것이나 모르는 것으로 나온다)
      const left = await end.endEngine({ engines: [{ pid: me.pid, started: me.started + 2 }, other, { pid: exited, started: me.started }], layer, timeoutMs: 60_000 })
      if (slow(left)) return t.skip('PowerShell did not answer within a minute on this machine')
      assert.deepEqual([left.ended, left.failed, left.error], [[], [], undefined])
      assert.deepEqual(left.foreign.filter((pid) => pid !== exited), [me.pid, other.pid])
      assert.ok([...left.gone, ...left.foreign, ...left.unknown].includes(exited))
      assert.ok(alive(me.pid) && alive(inside) && alive(outside), 'nothing was ended')
      // 자기 것 - 층의 표기가 달라도(대소문자) 같은 폴더다. 엔진과 층 안의 자식은 끝나고, 층 밖의 자식은 남는다
      const ended = await end.endEngine({ engines: [me, other], layer: layer.toUpperCase(), timeoutMs: 60_000 })
      if (slow(ended)) return t.skip('PowerShell did not answer within a minute on this machine')
      assert.deepEqual(ended, { ...NONE, ended: [me.pid], foreign: [other.pid] })
      await until('the engine and its helper inside the layer to end', () => !alive(me.pid) && !alive(inside))
      assert.ok(alive(outside), 'a child that runs from outside the layer is left alone')
    } finally {
      fs.writeFileSync(stop, '')                                    // 남은 프로세스는 이 파일을 보고 스스로 끝난다 - 번호로 끝내지 않는다
      if (engine) engine.kill()                                     // 직접 띄운 자식 - 번호가 아니라 그 프로세스의 핸들이다
      const quiet = Date.now() + 10_000
      while (Date.now() < quiet && helpers.some((pid) => Number.isInteger(pid) && alive(pid))) await new Promise((resolve) => setTimeout(resolve, 100))
      try {
        fs.rmSync(root, { recursive: true, force: true, maxRetries: 40, retryDelay: 250 })
      } catch { /* 아직 도는 사본이 있으면 임시 폴더에 남는다 - 운영체제가 치운다 */ }
    }
  })
