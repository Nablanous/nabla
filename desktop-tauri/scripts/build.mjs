// Tauri 셸 굽기 · 재기(PR-R3) — 검사(fmt · clippy · 단위 시험) → 릴리스 빌드(LTO · strip · opt-level s) → 크기 → (선택) 돌릴 수 있는 시험 묶음 →
// (선택) 실제 기동 · 메모리 · 끝내기를 잰다. Electron 셸(desktop/)과 나란히 비교하려는 도구라 설치 파일은 굽지 않는다.
//
//   node desktop-tauri/scripts/build.mjs [--flavor test|release|dev] [--skip-checks] [--check-size]
//   node desktop-tauri/scripts/build.mjs --flavor test --measure [--app <레포>] [--python <python.exe>] [--probe] [--runs 3]
//
// --measure 는 시험 정체성만 받는다 — 시험 스위치(`resources/test-switch.json`)와 스크래치 뿌리(`NABLA_DESKTOP_TEST_ROOT`)로 사용자의 데이터 뿌리 ·
// 웹 탭 프로필 · userData 를 하나도 건드리지 않고, 백엔드는 mock(`NABLA_DESKTOP_TEST_MOCK=1`)으로 뜬다. 백엔드는 `--app` 트리(backend 와
// frontend/dist 가 있는 레포)를 `--python` 으로 돌리는 감싸개(`NABLA_BACKEND_BIN`)다 — 설치본의 동봉 파이썬 자리를 흉내 낸다.
// 잰 값은 셸의 로그(`window shown` · `app document loaded` 의 ms — 프로세스가 셸 코드에 들어선 뒤)와 프로세스 나무(셸 + WebView2 · 백엔드는
// 따로)의 작업 집합 · 전용 바이트다. --probe 는 WebView2 원격 디버깅으로 앱 문서의 `window.nabla.desktop` 브리지를 실제로 불러 보고, 브리지
// 열쇠 없이 바로 부른 Tauri IPC 와 다른 출처의 iframe 은 거절되는지, 웹 칸에는 브리지도 Tauri 의 IPC 도 없는지 본다.
import { spawn, spawnSync } from 'node:child_process'
import fs from 'node:fs'
import http from 'node:http'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const ROOT = path.resolve(HERE, '..')
const REPO = path.resolve(ROOT, '..')
const CRATE = path.join(ROOT, 'src-tauri')
const MANIFEST = path.join(CRATE, 'Cargo.toml')
const STAGING = path.join(ROOT, 'staging')
const FLAVORS = JSON.parse(fs.readFileSync(path.join(REPO, 'desktop', 'flavors.json'), 'utf8'))
// 비교의 기준 — 이 PR 의 과제가 준 Electron 셸의 값(이 스크립트가 잰 것이 아니다)
const ELECTRON_BASELINE = { shellMB: 361, ramMB: 357 }

function parseArgs(argv) {
  const out = { flavor: 'test', skipChecks: false, checkSize: false, measure: false, probe: false, runs: 1, app: null, python: null, keep: false }
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i]
    const next = () => {
      const value = argv[++i]
      if (value === undefined) throw new Error(`${arg} needs a value`)
      return value
    }
    if (arg === '--flavor') out.flavor = next()
    else if (arg === '--skip-checks') out.skipChecks = true
    else if (arg === '--check-size') out.checkSize = true
    else if (arg === '--measure') out.measure = true
    else if (arg === '--probe') out.probe = true
    else if (arg === '--keep') out.keep = true
    else if (arg === '--runs') out.runs = Math.max(1, Number.parseInt(next(), 10) || 1)
    else if (arg === '--app') out.app = path.resolve(next())
    else if (arg === '--python') out.python = path.resolve(next())
    else throw new Error(`unknown argument ${arg}`)
  }
  if (!['release', 'test', 'dev'].includes(out.flavor)) throw new Error('--flavor must be release, test or dev')
  if (out.measure && out.flavor !== 'test') throw new Error('--measure runs the test identity only (it must not touch real user data)')
  return out
}

function cargoEnv(flavor) {
  const env = { ...process.env, NABLA_DESKTOP_FLAVOR: flavor }
  // Windows 의 env 이름은 대소문자를 가리지 않는다 — 있는 표기(`PATH` · `Path`)를 고쳐야 자식이 cargo 를 찾는다
  const bin = path.join(os.homedir(), '.cargo', 'bin')
  const key = Object.keys(env).find((k) => k.toUpperCase() === 'PATH') || 'PATH'
  env[key] = `${bin}${path.delimiter}${env[key] || ''}`
  if (flavor !== 'dev') {
    const row = FLAVORS[flavor]
    env.TAURI_CONFIG = JSON.stringify({ productName: row.productName, identifier: row.appId })
  }
  return env
}

function run(command, args, options = {}) {
  const shown = [command, ...args].join(' ')
  console.log(`> ${shown}`)
  const started = Date.now()
  const result = spawnSync(command, args, { stdio: 'inherit', shell: false, ...options })
  if (result.status !== 0) throw new Error(`${shown} failed (exit ${result.status})`)
  return Date.now() - started
}

function targetDir(flavor) {
  return path.join(CRATE, 'target', `flavor-${flavor}`)
}

function checks(env) {
  run('cargo', ['fmt', '--manifest-path', MANIFEST, '--check'], { env })
  run('cargo', ['clippy', '--manifest-path', MANIFEST, '--all-targets', '--', '-D', 'warnings'], { env })
  run('cargo', ['test', '--manifest-path', MANIFEST], { env })
}

/// 허용 라이선스 — MIT · Apache-2.0 · BSD · ISC · Zlib · Unicode 계열. 카피레프트(GPL · LGPL · AGPL)와 미상은 어디서든 실패다.
const PERMISSIVE = new Set(['MIT', 'Apache-2.0', 'BSD-2-Clause', 'BSD-3-Clause', 'ISC', 'Zlib', 'Unicode-3.0', 'Unicode-DFS-2016', '0BSD', 'BSL-1.0', 'CC0-1.0', 'Apache-2.0 WITH LLVM-exception', 'MIT-0'])
// Tauri 자신이 끌어오는 MPL-2.0(파일 단위 약한 카피레프트, 고치지 않고 쓴다) — 이름과 판으로만 받는다. 판이 바뀌거나 새 MPL 꾸러미가 나타나면
// 실패다(고지 묶음을 다시 보라는 뜻). 실행 파일에 실리는 것은 option-ext 하나이고, 갈아 끼울 때 고지 묶음에 이 판과 출처를 싣는다.
const ALLOWED_MPL = {
  'option-ext': { version: '0.2.0', source: 'https://github.com/soc/option-ext', why: 'tauri -> dirs -> dirs-sys (path lookup)' },
  cssparser: {
    version: '0.37.0',
    source: 'https://github.com/servo/rust-cssparser',
    why: 'tauri-utils HTML handling, reached from tauri-build (build script) and tauri-macros (proc-macro)',
  },
  'cssparser-macros': { version: '0.7.1', source: 'https://github.com/servo/rust-cssparser', why: 'proc-macro of cssparser' },
  'dtoa-short': { version: '0.3.5', source: 'https://github.com/upsuper/dtoa-short', why: 'cssparser' },
  selectors: { version: '0.38.0', source: 'https://github.com/servo/stylo', why: 'dom_query, under tauri-utils like cssparser' },
}
const TARGET = 'x86_64-pc-windows-msvc'

/// SPDX 식을 푼다 — AND 가 OR 보다 먼저 묶이고 괄호와 `WITH` 를 따른다(`/` 는 옛 표기의 OR). `allowed` 만으로 고를 길이 있으면 참이고,
/// 읽을 수 없는 식은 거짓이다. `(MIT OR Apache-2.0) AND GPL-3.0` 이 OR 로 쪼개져 통과하는 일이 없게 한다.
function spdxAllows(expression, allowed) {
  const tokens = expression.replace(/\//g, ' OR ').match(/[()]|[^\s()]+/g) || []
  let at = 0
  const factor = () => {
    if (tokens[at] === '(') {
      at++
      const value = anyOf()
      return tokens[at++] === ')' && value
    }
    let id = tokens[at++]
    if (tokens[at] === 'WITH') {
      id = `${id} WITH ${tokens[at + 1]}`
      at += 2
    }
    return id !== undefined && allowed(id)
  }
  const allOf = () => {
    let value = factor()
    while (tokens[at] === 'AND') {
      at++
      value = factor() && value
    }
    return value
  }
  const anyOf = () => {
    let value = allOf()
    while (tokens[at] === 'OR') {
      at++
      value = allOf() || value
    }
    return value
  }
  const value = anyOf()
  return at === tokens.length && value
}

/// `cargo tree` 는 resolver 2 의 기능 분리를 따른다 — `cargo metadata` 의 resolve 는 기능을 한데 합쳐 빌드 때만 도는 꾸러미를 실행 파일 쪽에도 붙인다.
/// 한 줄은 `이름 v판[ (proc-macro)][ (경로)]|라이선스[ (*)]` 이고, 이 크레이트 자신은 뺀다.
function crateSet(env, edges) {
  const out = spawnSync('cargo', ['tree', '--manifest-path', MANIFEST, '--edges', edges, '--target', TARGET, '--prefix', 'none', '--format', '{p}|{l}'], { env, encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 })
  if (out.status !== 0) throw new Error(`cargo tree --edges ${edges} failed`)
  const crates = new Map()
  for (const line of out.stdout.split(/\r?\n/)) {
    const m = /^(\S+) v(\S+)[^|]*\|(.*?)(?: \(\*\))?$/.exec(line)
    if (m && m[1] !== 'nabla-desktop') crates.set(`${m[1]} ${m[2]}`, { name: m[1], version: m[2], license: m[3] })
  }
  return crates
}

/// 빌드에 드는 꾸러미 전부(빌드 스크립트 · proc-macro · 시험 포함)를 재고, 실행 파일에 링크되는 것(`normal,no-proc-macro`)을 따로 표시한다.
function licenseReport(env) {
  const all = crateSet(env, 'normal,build,dev')
  const shipped = crateSet(env, 'normal,no-proc-macro')
  const problems = []
  const mpl = []
  for (const [crate, { name, version, license }] of all) {
    if (spdxAllows(license, (id) => PERMISSIVE.has(id))) continue
    const allowed = ALLOWED_MPL[name]
    if (allowed && allowed.version === version && spdxAllows(license, (id) => PERMISSIVE.has(id) || id === 'MPL-2.0')) {
      mpl.push({ crate, shipped: shipped.has(crate), source: allowed.source, why: allowed.why })
      continue
    }
    const moved = allowed && allowed.version !== version ? ` (allowed only at ${allowed.version}; re-check the notice bundle)` : ''
    problems.push(`${crate}: ${license || '(none)'}${shipped.has(crate) ? '' : ' (build time)'}${moved}`)
  }
  return { problems, mpl, count: all.size, shipped: shipped.size }
}

function build(flavor, env) {
  const ms = run('cargo', ['build', '--manifest-path', MANIFEST, '--release', '--target-dir', targetDir(flavor)], { env })
  const exe = path.join(targetDir(flavor), 'release', 'nabla-desktop.exe')
  const bytes = fs.statSync(exe).size
  return { exe, bytes, mb: Math.round((bytes / 1024 / 1024) * 100) / 100, buildMs: ms }
}

/// 돌릴 수 있는 시험 묶음 — 실행 파일 + `resources`(시험 스위치, 앱 트리 정션) + 백엔드 감싸개.
function stage(flavor, exe, app, python) {
  const dir = path.join(STAGING, flavor)
  // 앞 묶음의 정션(`resources/app` → 레포)부터 정션 자체만 끊는다 — 폴더를 통째로 지우는 길이 정션 너머의 레포를 건드리지 않게
  const link = path.join(dir, 'resources', 'app')
  try {
    if (fs.lstatSync(link).isSymbolicLink()) fs.rmdirSync(link)
  } catch (err) {
    if (err.code !== 'ENOENT') throw err
  }
  fs.rmSync(dir, { recursive: true, force: true })
  const res = path.join(dir, 'resources')
  fs.mkdirSync(res, { recursive: true })
  fs.copyFileSync(exe, path.join(dir, 'nabla-desktop.exe'))
  if (flavor === 'test') fs.copyFileSync(path.join(REPO, 'desktop', 'assets', 'test-switch.json'), path.join(res, 'test-switch.json'))
  if (!fs.existsSync(path.join(app, 'frontend', 'dist', 'index.html'))) throw new Error(`${app} has no frontend/dist (build the frontend or pass --app)`)
  if (!fs.existsSync(python)) throw new Error(`${python} does not exist (pass --python)`)
  fs.symlinkSync(app, path.join(res, 'app'), 'junction')
  const wrapper = path.join(dir, 'backend.cmd')
  fs.writeFileSync(wrapper, `@echo off\r\n"${python}" -X utf8 -B -m backend.serve %*\r\n`)
  return { dir, exe: path.join(dir, 'nabla-desktop.exe'), wrapper }
}

function powershell(script) {
  const out = spawnSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', script], { encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 })
  if (out.status !== 0) throw new Error(`powershell failed: ${out.stderr}`)
  return out.stdout
}

function processTable() {
  const rows = JSON.parse(powershell('Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,Name,WorkingSetSize,PrivatePageCount | ConvertTo-Json -Compress'))
  return Array.isArray(rows) ? rows : [rows]
}

function descendants(rows, root) {
  const out = []
  const queue = [root]
  while (queue.length) {
    const pid = queue.shift()
    for (const row of rows) {
      if (row.ParentProcessId === pid && row.ProcessId !== pid && !out.some((r) => r.ProcessId === row.ProcessId)) {
        out.push(row)
        queue.push(row.ProcessId)
      }
    }
  }
  return out
}

/// 셸 프로세스와 그 WebView2 자손, 그리고 백엔드 나무(cmd → python → …)를 따로 센다.
function memory(rows, pid) {
  const self = rows.find((r) => r.ProcessId === pid)
  const kids = descendants(rows, pid)
  const backendRoots = kids.filter((r) => r.ParentProcessId === pid && !/^msedgewebview2\.exe$/i.test(r.Name))
  const backend = backendRoots.flatMap((r) => [r, ...descendants(rows, r.ProcessId)])
  const webview = kids.filter((r) => !backend.some((b) => b.ProcessId === r.ProcessId))
  const sum = (list, key) => list.reduce((n, r) => n + Number(r[key] || 0), 0)
  const mb = (bytes) => Math.round((bytes / 1024 / 1024) * 10) / 10
  const shellRows = [self, ...webview].filter(Boolean)
  return {
    shellProcessWorkingSetMB: mb(Number((self && self.WorkingSetSize) || 0)),
    shellWithWebView2WorkingSetMB: mb(sum(shellRows, 'WorkingSetSize')),
    shellWithWebView2PrivateMB: mb(sum(shellRows, 'PrivatePageCount')),
    webview2Processes: webview.length,
    backendWorkingSetMB: mb(sum(backend, 'WorkingSetSize')),
    backendPids: backend.map((r) => r.ProcessId),
  }
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

async function waitForLog(file, pattern, timeoutMs) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    const text = fs.existsSync(file) ? fs.readFileSync(file, 'utf8') : ''
    const line = text.split('\n').find((l) => pattern.test(l))
    if (line) return line
    await sleep(25)
  }
  throw new Error(`timed out waiting for ${pattern} in ${file}`)
}

const msOf = (line) => {
  const m = /"ms":(\d+)/.exec(line || '')
  return m ? Number(m[1]) : null
}

/// 다른 루프백 포트의 문서 둘 — `/frame` 은 앱 문서 안의 iframe(채팅 엔진 iframe 의 자리, D659), `/tab` 은 웹 칸(D189)이다. 둘 다 무엇이 보이는지와
/// Tauri 의 IPC 로 셸을 불러 본 결과를 낸다(iframe 은 부모에 postMessage, 웹 칸은 이 서버에). Windows 의 WebView2 는 Tauri 의 IPC 글을 주 웹뷰의
/// 하위 프레임에도 실어 iframe 에는 `__TAURI_INTERNALS__` 가 있다 — 셸이 거절해야 한다. 웹 칸은 Tauri 밖의 웹뷰라 아무것도 없어야 한다.
function startProbeServer() {
  // wry 가 `window.ipc` 를 바꿀 수 없는 전역으로 둔다 — 맨 위 `const ipc` 는 SyntaxError 로 글 전체를 죽이므로 함수 안에 둔다
  const ask = `const internals = window.__TAURI_INTERNALS__
    const ask = (send) => {
      const base = { bridge: typeof window.nabla, isTauri: 'isTauri' in window, internals: Boolean(internals && typeof internals.invoke === 'function') }
      if (!base.internals) return send(base)
      internals.invoke('nabla_ipc', { channel: 'desktop:info', args: [] }).then((r) => send({ ...base, answered: r }), (e) => send({ ...base, refused: String(e) }))
    }`
  const pages = {
    '/frame': `<!doctype html><script>(() => { ${ask}; ask((out) => parent.postMessage({ nablaProbe: out }, '*')) })()</script>`,
    '/tab': `<!doctype html><title>probe</title><script>(() => { ${ask}; ask((out) => fetch('/report', { method: 'POST', body: JSON.stringify(out) })) })()</script>`,
  }
  const reports = []
  const server = http.createServer((req, res) => {
    if (req.method === 'POST' && req.url === '/report') {
      let body = ''
      req.on('data', (chunk) => {
        body += chunk
      })
      req.on('end', () => {
        reports.push(JSON.parse(body))
        res.writeHead(204)
        res.end()
      })
      return
    }
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' })
    res.end(pages[req.url] || '')
  })
  return new Promise((resolve) => server.listen(0, '127.0.0.1', () => resolve({ server, reports, origin: `http://127.0.0.1:${server.address().port}` })))
}

/// WebView2 원격 디버깅으로 앱 문서의 브리지를 실제로 부른다.
async function probe(port) {
  const targets = await (await fetch(`http://127.0.0.1:${port}/json`)).json()
  const page = targets.find((t) => t.type === 'page' && /^http:\/\/127\.0\.0\.1:\d+\/(#.*)?$/.test(t.url))
  if (!page) throw new Error('no app document among the debug targets')
  const ws = new WebSocket(page.webSocketDebuggerUrl)
  await new Promise((resolve, reject) => {
    ws.onopen = resolve
    ws.onerror = reject
  })
  let nextId = 0
  const evaluate = (expression) => new Promise((resolve, reject) => {
    const id = ++nextId
    const onMessage = (event) => {
      const msg = JSON.parse(event.data)
      if (msg.id !== id) return
      ws.removeEventListener('message', onMessage)
      if (msg.result && msg.result.exceptionDetails) reject(new Error(JSON.stringify(msg.result.exceptionDetails)))
      else resolve(msg.result && msg.result.result && msg.result.result.value)
    }
    ws.addEventListener('message', onMessage)
    ws.send(JSON.stringify({ id, method: 'Runtime.evaluate', params: { expression, awaitPromise: true, returnByValue: true } }))
  })
  const out = await evaluate(`(async () => {
    const d = window.nabla && window.nabla.desktop
    if (!d) return { bridge: false }
    const status = await d.getStatus()
    const keepAwake = await d.keepAwake.getState()
    const browser = await d.browser.list()
    const theme = await d.setTitleBarTheme('dark')
    // 브리지를 거치지 않은 요청(같은 문서에서 Tauri 의 IPC 를 바로 부른 것)에는 브리지 열쇠가 없다 — 셸이 무엇이든 거절해야 한다
    const raw = (channel, args) => window.__TAURI_INTERNALS__.invoke('nabla_ipc', { channel, args }).then((v) => v, (e) => 'rejected: ' + String(e))
    const rawList = await raw('browser:list', [])
    const rawInfo = await raw('desktop:info', [])
    const rawSignIn = await raw('signin:openBrowser', [{ url: 'https://evil.example/auth/v1/authorize' }])
    // 브리지를 거친 잘못된 주소는 셸의 허용 목록이 거절한다
    const signInOutside = await d.signIn.openBrowser('https://evil.example/auth/v1/authorize')
    return { bridge: true, frozen: Object.isFrozen(d), version: d.version, platform: d.platform, titleBarOverlay: d.titleBarOverlay,
      backendVersion: d.backendVersion, status: status && status.status, disabled: status && status.disabled, keepAwake, tabs: browser && browser.tabs.length,
      settings: browser && browser.settings, theme, rawList, rawInfo, rawSignIn, signInOutside }
  })()`)
  const probeServer = await startProbeServer()
  try {
    out.iframeInvoke = await evaluate(`new Promise((resolve) => {
      const done = (event) => { if (event.data && event.data.nablaProbe) { window.removeEventListener('message', done); frame.remove(); resolve(event.data.nablaProbe) } }
      window.addEventListener('message', done)
      const frame = document.createElement('iframe')
      frame.style.display = 'none'
      frame.src = ${JSON.stringify(`${probeServer.origin}/frame`)}
      document.body.appendChild(frame)
      setTimeout(() => resolve({ timeout: true }), 10000)
    })`)
    const tab = await evaluate(`(async () => {
      const d = window.nabla.desktop
      const made = await d.browser.create({ text: ${JSON.stringify(`${probeServer.origin}/tab`)} })
      if (made && made.id) await d.browser.views([{ id: made.id, x: 0, y: 0, width: 320, height: 240 }])
      return made
    })()`)
    const deadline = Date.now() + 10_000
    while (!probeServer.reports.length && Date.now() < deadline) await sleep(100)
    out.tabInvoke = probeServer.reports[0] || { timeout: true, created: tab }
    if (tab && tab.id) await evaluate(`window.nabla.desktop.browser.close(${JSON.stringify(tab.id)})`)
  } finally {
    probeServer.server.close()
  }
  ws.close()
  return out
}

async function measureOnce(staged, options) {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-tauri-measure-'))
  const debugPort = options.probe ? 9300 + Math.floor(Math.random() * 200) : null
  const env = { ...process.env, NABLA_DESKTOP_TEST_ROOT: scratch, NABLA_DESKTOP_TEST_MOCK: '1', NABLA_BACKEND_BIN: staged.wrapper }
  if (debugPort) env.WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS = `--remote-debugging-port=${debugPort}`
  const log = path.join(scratch, 'Local', 'Nabla Test', 'data', 'logs', 'desktop.log')
  const t0 = performance.now()
  const child = spawn(staged.exe, [], { env, detached: false, stdio: 'ignore', windowsHide: false })
  const exited = new Promise((resolve) => child.on('exit', (code) => resolve(code)))
  try {
    const shown = await waitForLog(log, /\[info\] window shown/, 30_000)
    const shownWallMs = Math.round(performance.now() - t0)
    const ready = await waitForLog(log, /\[info\] backend ready/, 120_000)
    const loaded = await waitForLog(log, /\[info\] app document loaded/, 60_000)
    const loadedWallMs = Math.round(performance.now() - t0)
    await sleep(3000)
    const mem = memory(processTable(), child.pid)
    const probed = debugPort ? await probe(debugPort) : null
    const closeAt = performance.now()
    powershell(`$p = Get-Process -Id ${child.pid} -ErrorAction SilentlyContinue; if ($p) { [void]$p.CloseMainWindow() }`)
    const code = await Promise.race([exited, sleep(60_000).then(() => 'timeout')])
    const closeMs = Math.round(performance.now() - closeAt)
    await sleep(500)
    const after = processTable()
    const orphans = mem.backendPids.filter((pid) => after.some((r) => r.ProcessId === pid))
    const logText = fs.readFileSync(log, 'utf8')
    return {
      windowShownMs: msOf(shown), windowShownWallMs: shownWallMs, backendReadyMs: msOf(ready), appLoadedMs: msOf(loaded), appLoadedWallMs: loadedWallMs,
      ...mem, closeMs, exitCode: code, orphanBackendProcesses: orphans.length, stoppedCleanly: /backend stopped/.test(logText), probe: probed,
    }
  } finally {
    if (child.exitCode === null) {
      try {
        process.kill(child.pid)
      } catch {
        // 이미 끝났다
      }
    }
    // WebView2 의 자식 프로세스는 셸보다 조금 늦게 끝나 폴더를 쥐고 있을 수 있다 — 잠깐 기다려 다시 해 보고, 그래도 안 되면 알리고 넘어간다
    if (!options.keep) {
      try {
        fs.rmSync(scratch, { recursive: true, force: true, maxRetries: 40, retryDelay: 250 })
      } catch (err) {
        console.warn(`could not remove ${scratch}: ${err.code}`)
      }
    }
  }
}

async function main() {
  const options = parseArgs(process.argv.slice(2))
  const env = cargoEnv(options.flavor)
  const summary = { flavor: options.flavor, electronBaseline: ELECTRON_BASELINE }
  if (!options.skipChecks && !options.checkSize) checks(env)
  const licenses = licenseReport(env)
  summary.crates = { total: licenses.count, shipped: licenses.shipped, mpl: licenses.mpl }
  if (licenses.problems.length) throw new Error(`crates with a copyleft or unknown license:\n${licenses.problems.join('\n')}`)
  const built = build(options.flavor, env)
  summary.binary = { path: path.relative(REPO, built.exe), bytes: built.bytes, mb: built.mb, buildMs: built.buildMs }
  console.log(`\nnabla-desktop.exe: ${built.mb} MB (${built.bytes} bytes); Electron shell baseline ${ELECTRON_BASELINE.shellMB} MB`)
  if (options.measure) {
    const app = options.app || REPO
    const python = options.python || path.join(app, '.venv', 'Scripts', 'python.exe')
    const staged = stage(options.flavor, built.exe, app, python)
    summary.runs = []
    for (let i = 0; i < options.runs; i++) {
      const result = await measureOnce(staged, options)
      console.log(JSON.stringify(result))
      summary.runs.push(result)
    }
  }
  const out = path.join(STAGING, `measure-${options.flavor}.json`)
  fs.mkdirSync(STAGING, { recursive: true })
  fs.writeFileSync(out, `${JSON.stringify(summary, null, 2)}\n`)
  console.log(`\nsummary: ${path.relative(REPO, out)}`)
  console.log(JSON.stringify(summary, null, 2))
}

main().catch((err) => {
  console.error(err && err.stack ? err.stack : err)
  process.exit(1)
})
