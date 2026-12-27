'use strict'
// 업데이트 설치 앞에서 끝나지 않은 채팅 엔진을 끝낸다(D659 · B08) — 순수 모듈이다(electron 을 import 하지 않는다 — node 로 바로 시험한다).
//
// 엔진은 백엔드의 kill-on-close Job 이 거두므로 셸은 보통 기다리기만 한다(`engine.js` 의 pidsGone). 그 기다림의 상한(`update-core.js` 의
// ENGINE_GONE_WAIT_MS)을 넘겨도 엔진이 살아 있으면 설치 프로그램이 엔진 층(`resources\engine`)의 파일을 바꾸지 못한다 — 그때만 여기로 온다.
//
// 셸이 아는 것은 상태 파일의 PID 와 그 프로세스가 뜬 시각뿐이고, 그 번호는 엔진이 끝난 뒤 다른 프로세스가 다시 받았을 수 있다. 그래서 번호로는 끝내지
// 않는다 — 그 프로세스가 감독이 띄운 바로 그 엔진일 때만 끝낸다:
//   1. 프로세스의 핸들을 먼저 쥔다. 핸들이 열려 있는 동안 Windows 는 그 번호를 다른 프로세스에 주지 않으므로, 뒤의 확인과 끝내기가 같은 프로세스를 본다.
//   2. 실행 파일이 이 설치본 엔진 층의 node(`<층>\node\node.exe` — `env.js` 의 NABLA_ENGINE_NODE 와 같은 자리)이고, 시작 시각이 감독이 상태 파일에
//      적은 값(`engine.json` 의 `started`, `backend/procinfo.py` 의 started_at)과 같아야 한다. 하나라도 다르면 남의 것(`foreign`), 핸들을 못 쥐거나
//      경로 · 시각을 물을 수 없으면 모르는 것(`unknown`)이라 건드리지 않는다. 시작 시각이 상태 파일에 없으면 묻지도 않는다(`unknown`).
//   3. 쥐고 있는 그 핸들로 끝낸다(번호를 다시 찾지 않는다).
// 엔진의 일꾼 · conpty 도 층의 파일을 쥐므로 자식도 끝내되 확인된 것만이다: 부모(핸들을 쥔 채라 번호가 그대로다)의 번호를 부모로 적은 프로세스 가운데,
// 부모보다 늦게 떴고(부모의 번호를 예전에 쓰던 프로세스의 자식이 아니다) 실행 파일이 층 안인 것을 같은 순서(핸들 → 확인 → 끝내기)로 끝낸다. 층 밖의
// 자식(터미널의 셸 · git)은 층의 파일을 쥐지 않으므로 그대로 둔다. 남은 것은 설치 프로그램의 몫이다 — 설치 폴더 안의 실행 파일을 끝내고, 그래도 쓰이는
// 파일이 남아 있으면 옛 판 위에 새 판을 풀지 않고 멈춘다(`assets/installer.nsh`). PowerShell 을 못 돌리거나 상한을 넘겨도 마찬가지로 아무것도 끝내지 않는다.
//
// 프로세스의 경로와 시작 시각은 PowerShell 의 Get-Process 로 잰다 — node 에는 다른 프로세스의 그것을 묻는 길이 없다. 명령 글은 상수다: 경로와 PID 는
// 환경 변수로 넘겨, 경로의 따옴표 · 한글이 명령 글이 되지 않는다. 그 자식에게는 셸의 환경을 물려주지 않는다 — Windows 가 프로세스에 주는 기본 이름
// (TOOL_ENV)만 고르고 그 위에 아래 세 값을 싣는다(셸의 환경에는 사용자가 둔 API 키 · 토큰이 있을 수 있다).
const { execFile } = require('node:child_process')
const path = require('node:path')

const END_TIMEOUT_MS = 10_000
const LAYER_ENV = 'END_ENGINE_LAYER'         // 엔진 층의 경로(구분자로 끝난다) — 자식의 실행 파일이 이 아래여야 한다
const IMAGE_ENV = 'END_ENGINE_IMAGE'         // 엔진의 실행 파일 — 층의 node
const PIDS_ENV = 'END_ENGINE_PIDS'           // `<pid>:<시작 시각>` 을 쉼표로 이은 것. 시각은 1601-01-01 UTC 부터의 100ns 수(Windows 의 FILETIME)

// PowerShell 이 뜨고 자기 모듈을 찾는 데 쓰는 Windows 의 기본 이름 — 이것만 물려준다(대소문자는 가리지 않는다). 자격이 실릴 이름은 없다. PATH 는
// 물려주지 않고 시스템 폴더 하나로 짓는다. PSModulePath 는 일부러 뺀다 — 없으면 Windows PowerShell 이 자기 기본값을 짓고, 다른 판의 PowerShell 에서
// 물려받은 값은 맞지 않는 모듈을 읽게 한다.
const TOOL_ENV = Object.freeze([
  'SystemRoot', 'windir', 'SystemDrive', 'ComSpec', 'PATHEXT', 'TEMP', 'TMP',
  'USERPROFILE', 'LOCALAPPDATA', 'APPDATA', 'ProgramData', 'ProgramFiles', 'ProgramFiles(x86)', 'ProgramW6432',
  'PROCESSOR_ARCHITECTURE', 'NUMBER_OF_PROCESSORS', 'OS',
])
const TOOL_ENV_UPPER = new Set(TOOL_ENV.map((name) => name.toUpperCase()))

// 기록한 시작 시각과 지금 잰 시작 시각의 허용 차이(100ns 단위 — 0.5초, `backend/procinfo.py` 의 IDENTITY_TOLERANCE 와 같다)
const START_TOLERANCE_TICKS = 5_000_000
const FILETIME_EPOCH_S = 11_644_473_600      // 1601-01-01 에서 1970-01-01 까지의 초
const MAX_PID = 999_999_999                  // 아홉 자리 — 명령 글이 정수로 읽는 꼴의 상한

// 한 줄이고 큰따옴표가 없다 - 인자 하나로 그대로 넘어간다. PID 마다 한 줄을 낸다: `ended <pid>` · `failed <pid>`(끝내지 못했다) · `foreign <pid>`(엔진이
// 아니다) · `unknown <pid>`(핸들 · 경로 · 시각을 얻지 못했다) · `gone <pid>`(그 번호의 프로세스가 없다). 자식은 줄을 내지 않는다.
const END_SCRIPT = [
  `$layer = $env:${LAYER_ENV}; $node = $env:${IMAGE_ENV};`,
  `foreach ($entry in ($env:${PIDS_ENV} -split ',')) {`,
  "if ($entry -notmatch '^(\\d{1,9}):(\\d{1,18})$') { continue };",
  '$id = [int]$Matches[1]; $want = [long]$Matches[2];',
  "try { $p = Get-Process -Id $id -ErrorAction Stop } catch { Write-Output ('gone ' + $id); continue };",
  '$image = $null; $born = $null;',
  'try { $null = $p.Handle; $image = $p.Path; $born = $p.StartTime.ToFileTimeUtc() } catch { };',
  "if (-not $image -or $null -eq $born) { Write-Output ('unknown ' + $id); continue };",
  `if (-not [string]::Equals($image, $node, 'OrdinalIgnoreCase') -or ([math]::Abs($born - $want) -gt ${START_TOLERANCE_TICKS})) { Write-Output ('foreign ' + $id); continue };`,
  "try { $p.Kill() } catch { if ($p.HasExited) { Write-Output ('gone ' + $id) } else { Write-Output ('failed ' + $id) }; continue };",
  "Write-Output ('ended ' + $id);",
  '$tree = New-Object System.Collections.ArrayList; $null = $tree.Add($p);',
  'for ($i = 0; $i -lt $tree.Count; $i++) {',
  '$parent = $tree[$i];',
  "foreach ($row in @(Get-CimInstance Win32_Process -Filter ('ParentProcessId=' + $parent.Id) -ErrorAction SilentlyContinue)) {",
  'try {',
  '$child = Get-Process -Id $row.ProcessId -ErrorAction Stop; $null = $child.Handle;',
  "if ($child.StartTime -ge $parent.StartTime -and $child.Path -and $child.Path.StartsWith($layer, 'OrdinalIgnoreCase')) { $child.Kill(); $null = $tree.Add($child) }",
  '} catch { }',
  '}',
  '}',
  '}',
].join(' ')

const KINDS = Object.freeze(['ended', 'failed', 'foreign', 'unknown', 'gone'])
const LINE = /^(ended|failed|foreign|unknown|gone) (\d{1,10})(?: -?\d{1,10})?$/

// Windows 의 뿌리 폴더 — 환경의 SystemRoot, 없으면 windir(이름의 대소문자는 가리지 않는다). 절대 경로가 아니면 기본값이다
function systemRoot(env) {
  const entries = Object.entries(env || {})
  for (const wanted of ['SYSTEMROOT', 'WINDIR']) {
    const found = entries.find(([name, value]) => name.toUpperCase() === wanted && typeof value === 'string' && path.win32.isAbsolute(value))
    if (found) return found[1]
  }
  return 'C:\\Windows'
}

// 시스템 도구는 이름으로 찾지 않고 전체 경로로 부른다(작업 폴더의 같은 이름 실행 파일을 부르지 않게)
function powershellPath(env = process.env) {
  return path.win32.join(systemRoot(env), 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
}

// 도구에 넘길 환경 — 받은 환경에서 TOOL_ENV 의 이름만 고르고(대소문자 무시, 같은 이름이 두 표기로 있으면 처음 것) 그 위에 `extra` 를 싣는다. 그 밖의 이름은
// 무엇이든(NABLA_* · API 키 · 토큰 · NODE_OPTIONS) 넘어가지 않는다.
function toolEnv(env, extra) {
  const out = {}
  const taken = new Set()
  for (const [name, value] of Object.entries(env || {})) {
    const upper = name.toUpperCase()
    if (!TOOL_ENV_UPPER.has(upper) || taken.has(upper) || typeof value !== 'string') continue
    taken.add(upper)
    out[name] = value
  }
  return { ...out, PATH: path.win32.join(systemRoot(env), 'System32'), ...extra }
}

// 감독이 적은 시작 시각(epoch 초) → FILETIME 의 100ns 수(숫자만 든 글) | null(없거나 꼴이 틀리다 — 그 PID 가 엔진인지 가릴 수 없다)
function startTicks(started) {
  if (typeof started !== 'number' || !Number.isFinite(started) || started <= 0 || started >= 8e10) return null
  return BigInt(Math.round((started + FILETIME_EPOCH_S) * 1e7)).toString()
}

// 글이 낸 줄 → {ended, failed, foreign, unknown, gone}(PID 의 목록). 그 꼴이 아닌 줄은 버린다.
function parseEnded(text) {
  const out = Object.fromEntries(KINDS.map((kind) => [kind, []]))
  for (const line of String(text || '').split(/\r?\n/)) {
    const m = line.trim().match(LINE)
    if (m && !out[m[1]].includes(Number(m[2]))) out[m[1]].push(Number(m[2]))
  }
  return out
}

// 도구 하나를 돌린다 → {error, stdout}. 실패의 글은 짧게만 남긴다(execFile 의 문장은 명령 줄 전체를 싣는다) - 상한을 넘겼거나, 종료 코드 · 오류 이름이다.
function runTool(exe, args, options) {
  return new Promise((resolve) => {
    execFile(exe, args, options, (err, stdout) => resolve({
      error: err ? (err.killed ? 'timed out' : `failed (${err.code ?? 'unknown'})`) : null,
      stdout: String(stdout || ''),
    }))
  })
}

// 엔진의 프로세스(`engines` 의 {pid, started} — 설치를 시작한 순간의 것과 지금 상태 파일의 것) 가운데 감독이 띄운 그 엔진임이 확인된 것만 끝낸다
// → {ended, failed, foreign, unknown, gone, error?} | null(할 일이 없다 - Windows 가 아니거나, 엔진 층이 없거나(엔진을 싣지 않는 판), 들고 있는 PID 가
// 없다). 던지지 않는다 - 도구를 못 돌렸으면 `error` 에 적고 아무것도 끝내지 않은 것이다.
async function endEngine({ engines, layer, platform = process.platform, env = process.env, run = runTool, timeoutMs = END_TIMEOUT_MS }) {
  const ticksOf = new Map()
  for (const one of Array.isArray(engines) ? engines : []) {
    const pid = one && one.pid
    if (!Number.isInteger(pid) || pid <= 0 || pid > MAX_PID) continue
    // 같은 PID 가 두 번 오면(시작할 때의 것과 지금의 것이 같은 엔진이다) 시작 시각을 아는 쪽을 쓴다
    if (!ticksOf.has(pid) || ticksOf.get(pid) === null) ticksOf.set(pid, startTicks(one.started))
  }
  if (platform !== 'win32' || typeof layer !== 'string' || !layer || !ticksOf.size) return null
  const out = parseEnded('')
  const asked = []
  for (const [pid, ticks] of ticksOf) {
    if (ticks === null) out.unknown.push(pid)                // 시작 시각을 모른다 - 묻지도 끝내지도 않는다
    else asked.push(`${pid}:${ticks}`)
  }
  if (!asked.length) return out
  const dir = path.win32.resolve(layer)
  // 구분자로 끝낸다 - 이름이 같은 글자로 시작하는 곁의 폴더(`engine-old`)는 층이 아니다
  const prefix = dir.endsWith('\\') ? dir : `${dir}\\`
  const image = path.win32.join(dir, 'node', 'node.exe')
  const exe = powershellPath(env)
  let done
  try {
    // 작업 폴더는 PowerShell 의 폴더다 - 셸의 작업 폴더(설치 폴더일 수 있다)를 물려주지 않는다. 사용자 프로필을 못 찾는 환경의 PowerShell 은 모듈
    // 캐시(`Microsoft\Windows\PowerShell\ModuleAnalysisCache`)를 작업 폴더에 쓰는데(2026-12-13 실측), 그 자리가 설치 폴더나 저장소면 안 된다.
    done = await run(exe, ['-NoProfile', '-NonInteractive', '-Command', END_SCRIPT], {
      cwd: path.win32.dirname(exe), windowsHide: true, timeout: timeoutMs, encoding: 'utf8',
      env: toolEnv(env, { [LAYER_ENV]: prefix, [IMAGE_ENV]: image, [PIDS_ENV]: asked.join(',') }),
    })
  } catch (err) {
    done = { error: String((err && err.message) || err), stdout: '' }
  }
  const seen = parseEnded(done && done.stdout)
  for (const kind of KINDS) {
    for (const pid of seen[kind]) {
      if (ticksOf.get(pid) && !out[kind].includes(pid)) out[kind].push(pid)       // 물은 PID 의 줄만 센다
    }
  }
  if (done && done.error) out.error = String(done.error).slice(0, 300)
  return out
}

module.exports = {
  END_TIMEOUT_MS, END_SCRIPT, LAYER_ENV, IMAGE_ENV, PIDS_ENV, TOOL_ENV, START_TOLERANCE_TICKS,
  powershellPath, toolEnv, startTicks, parseEnded, endEngine,
}
