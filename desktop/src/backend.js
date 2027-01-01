'use strict'
// 백엔드 감독(D145 · D146) — 동봉 파이썬으로 `python -m backend.serve` 를 띄우고, 자기가 준 인스턴스 표지가 `/health` 로 되돌아올 때만
// 준비로 본다.
//
// 수명 계약(D146): 셸은 serve 의 표준 입력 파이프를 쥐고 있다. 끝낼 때는 그것을 닫는다 — serve 가 도는 run 을 `stopped` 로 닫고 터미널을
// 거둔 뒤 끝난다. 상한(20초)을 넘으면 죽인다(백엔드가 만든 kill-on-close Job 이 에이전트 자식까지 같이 거둔다, D117). 셸이 강제로 죽어도
// Windows 에서는 Electron(libuv)이 자식을 넣는 kill-on-close Job 때문에 백엔드가 같이 끝난다(S14 관측).
const { spawn, spawnSync } = require('node:child_process')
const crypto = require('node:crypto')
const fs = require('node:fs')
const http = require('node:http')
const path = require('node:path')

const { backendEnv, backendExtra, localeEnv, nablaNames } = require('./env')
const { rotate } = require('./log')
const { parseServeExit } = require('./port')

const READY_TIMEOUT_MS = 120_000
const READY_DELAYS = [25, 50, 100, 150, 250]
// 앱보다 먼저 여는 문(D795)을 두드리는 간격과 연결 하나의 상한 — Windows 는 거절된 루프백 연결을 0.5초마다 다시 두드리므로 짧게 끊고 새로 건다
const STARTING_ROUTE = '/health?starting=1'
const KNOCK_DELAY_MS = 20
const KNOCK_CONNECT_MS = 60
const STOP_GRACE_MS = 20_000
const RUNS_STOP_WAIT_MS = 15_000
// 엔진 조회는 백엔드가 열린 엔진 스레드를 50 개씩 엔진에 묻는다(한 번 5초 상한) — 다른 두 조회보다 길게 기다린다
const ENGINE_TURNS_TIMEOUT_MS = 8000

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

// 엔진에서 도는 차례 하나의 열쇠 — 스레드와 그 차례의 run. 사람이 본 목록에 같은 스레드의 다른 차례가 있었어도 새 차례는 새 일이다(다시 묻는다).
// 화면(`UpdateDialog.jsx` 의 engineTurnKey)이 같은 식으로 짓는다.
function engineTurnKey(row) {
  const engine = (row && row.engine) || {}
  return `${row && row.threadId}#${engine.activeRunId || engine.latestRunId || ''}`
}

// 세 조회(run · 터미널 · 엔진의 차례)의 `Promise.allSettled` 결과 → 도는 일. 200 과 그 목록이 온 쪽만 센다 — 오류 답(엔진의 503 · 504)과 실패한 요청은
// `unknown` 이다. 모두 실패하면 던진다. `engineUnchecked` 는 백엔드가 확인하지 못한 엔진의 차례 수다(엔진 화면에서 직접 연 대화 · 묶음 밖 - D659 7). 켜진
// 엔진이 그 수를 말하지 않으면 하나로 본다(0 은 "물었고 확인하지 못한 것이 없다" 일 때만이다).
// 엔진이 다시 뜬 뒤 스스로 이어진다고 말한 대화(`resumes`, D903)는 끊길 차례(`engineTurns`)가 아니라 쉬었다 가는 차례(`enginePauses`)다 — 업데이트는 그것 때문에
// 멈추지 않고, 끝내기는 앱을 다시 열 때까지 쉬므로 묻는다. 말하지 않는 옛 엔진의 차례는 끊길 차례다.
function countWork([runs, terms, engine]) {
  if ([runs, terms, engine].every((r) => r.status === 'rejected')) throw runs.reason
  const ok = (r, key) => r.status === 'fulfilled' && r.value.status === 200 && r.value.json && Array.isArray(r.value.json[key])
  const unknown = []
  if (!ok(runs, 'runs')) unknown.push('runs')
  if (!ok(terms, 'terminals')) unknown.push('terminals')
  if (!ok(engine, 'threads')) unknown.push('engine')
  const all = ok(runs, 'runs') ? runs.value.json.runs : []
  const terminals = ok(terms, 'terminals') ? terms.value.json.terminals : []
  const said = ok(engine, 'threads') ? engine.value.json : null
  // 셈은 이 앱이 끝낼 엔진만이다(R6-C 5) — 백엔드가 감독하지 않는 엔진(상주판 등)이 답하지 않으면 `unowned` 다: 끊길 차례가 없고, 모름으로 세면 그 엔진이
  // 꺼져 있는 동안 업데이트가 영영 막힌다. 감독하는 엔진이 답하지 않은 것은 여전히 백엔드의 503 · 504 라 `unknown` 이다
  const unowned = Boolean(said) && said.engine === 'unowned'
  const turns = said && !unowned ? said.threads : []
  const goesOn = (row) => Boolean(row && row.engine && row.engine.resumes === true)
  const unchecked = !said || unowned || said.engine === 'off' ? 0 : Number.isInteger(said.unchecked) && said.unchecked >= 0 ? said.unchecked : 1
  return {
    serverRuns: all.filter((r) => r.source !== 'cli').map((r) => r.run_id),
    cliRuns: all.filter((r) => r.source === 'cli').length,
    terminals: terminals.length,
    terminalIds: terminals.map((t) => t.id),
    engineTurns: turns.filter((row) => !goesOn(row)).map(engineTurnKey),
    enginePauses: turns.filter(goesOn).map(engineTurnKey),
    engineUnchecked: unchecked,
    unknown,
  }
}

// 멈춘 run 의 확인(R7-A F7) — `/api/runs/active` 의 한 번 읽기에서 고른 run 가운데 아직 목록에 있는 수. 200 이고 `runs` 가 진짜 목록일 때만 답한다 —
// 오류 답(목록 없는 HTTP 오류)을 빈 목록으로 읽으면 멈추지 않은 run 을 멈췄다고 말한다. 그 밖은 null(확인하지 못했다 - 부르는 쪽은 아직 도는 것으로 본다)
function runsLeft(response, ids) {
  const { status, json } = response || {}
  if (status !== 200 || !json || !Array.isArray(json.runs)) return null
  return json.runs.filter((r) => r && ids.includes(r.run_id)).length
}

// 씨앗(D147) — 매니페스트가 있는 씨앗 폴더만 백엔드에 넘긴다. 깔기와 판 병합은 백엔드(`backend/bootstrap.py`)가 뿌리 락 아래서 한다.
function seedDir(seed) {
  return seed && fs.existsSync(path.join(seed, 'seed-manifest.json')) ? seed : null
}

// 어떤 경우에도 정착한다 — 응답 머리를 받은 뒤 상대가 소켓을 닫으면 'end' 도 req 의 'error' 도 오지 않으므로(Node 의 응답은
// 'aborted' 로 파괴될 뿐이다) 전체 요청에 시간 상한 신호를 걸고 응답의 닫힘도 본다. Origin 을 싣지 않는다 — CLI · curl 과 같은 갈래로
// 가드를 지난다(D117).
function request(port, route, { method = 'GET', timeoutMs = 2000, connectMs = 0, token, body } = {}) {
  return new Promise((resolve, reject) => {
    const payload = body === undefined ? null : JSON.stringify(body)
    const headers = route.startsWith('/api/') && token ? { Authorization: `Bearer ${token}` } : {}
    if (payload !== null) {
      headers['Content-Type'] = 'application/json'
      headers['Content-Length'] = Buffer.byteLength(payload)
    }
    const req = http.request({ host: '127.0.0.1', port, path: route, method, headers, signal: AbortSignal.timeout(timeoutMs) }, (res) => {
      let body = ''
      res.setEncoding('utf8')
      res.on('data', (chunk) => { body += chunk })
      res.on('error', reject)
      res.on('close', () => { if (!res.complete) reject(new Error('response aborted')) })
      res.on('end', () => {
        try {
          resolve({ status: res.statusCode, json: body ? JSON.parse(body) : null })
        } catch (err) {
          reject(err)
        }
      })
    })
    req.on('error', reject)
    if (connectMs) {
      const slow = setTimeout(() => req.destroy(new Error('no connection')), connectMs)
      const connected = () => clearTimeout(slow)
      req.on('socket', (socket) => (socket.connecting ? socket.once('connect', connected) : connected()))
      req.on('close', connected)
    }
    if (payload !== null) req.end(payload)
    else req.end()
  })
}

const getJson = (port, route, timeoutMs = 2000) => request(port, route, { timeoutMs })

// 이 실행의 백엔드가 포트를 쥐었는가(D795) — 앱보다 먼저 여는 문이, 그 문이 없는 옛 백엔드면 뜬 앱이 같은 표지로 답한다. `alive` 가 거짓이 되면 null 이다.
async function holdsPort(port, instance, alive) {
  while (alive()) {
    const answer = await request(port, STARTING_ROUTE, { connectMs: KNOCK_CONNECT_MS }).catch(() => null)
    if (answer && answer.status === 200 && answer.json && answer.json.instance === instance) return answer.json
    await delay(KNOCK_DELAY_MS)
  }
  return null
}

// 이번 실행이 쓴 로그만 — 기동 직전 오프셋 뒤의 바이트(지난 세션의 접근 로그가 끼지 않게).
function tailSince(file, offset, bytes = 4000) {
  try {
    const fd = fs.openSync(file, 'r')
    try {
      const end = fs.fstatSync(fd).size
      const start = Math.max(offset, end - bytes, 0)
      const data = Buffer.alloc(Math.max(0, end - start))
      const count = fs.readSync(fd, data, 0, data.length, start)
      return data.toString('utf8', 0, count)
    } finally {
      fs.closeSync(fd)
    }
  } catch {
    return ''
  }
}

function sizeOf(file) {
  try {
    return fs.statSync(file).size
  } catch {
    return 0
  }
}

// 한 프로세스에서 갈라진 것들의 PID(POSIX) - 부모가 살아 있는 동안에만 알 수 있다(부모가 끝나면 모두 launchd · init 의 자식이 된다). 못 읽으면 빈 목록이다.
function descendants(pid, list = () => spawnSync('/bin/ps', ['-axo', 'pid=,ppid='], { timeout: 5000, encoding: 'utf8' }).stdout) {
  const children = new Map()
  for (const line of String(list() || '').split('\n')) {
    const [child, parent] = line.trim().split(/\s+/).map(Number)
    if (child > 0 && parent > 0) children.set(parent, [...(children.get(parent) || []), child])
  }
  const found = new Set()
  const queue = [pid]
  while (queue.length) {
    for (const child of children.get(queue.shift()) || []) {
      if (child === pid || found.has(child)) continue
      found.add(child)
      queue.push(child)
    }
  }
  return [...found]
}

// 셸이 띄우지 않은 프로세스(앞 셸이 남긴 자기 옛 백엔드)를 끝내고 사라질 때까지 기다린다. 판정(자기 것인가)은 부르는 쪽이 port.js 로 한다.
async function endProcess(pid, timeoutMs = 10_000) {
  try {
    process.kill(pid)
    const deadline = Date.now() + timeoutMs
    while (Date.now() < deadline) {
      process.kill(pid, 0)
      await delay(200)
    }
    return false
  } catch (cause) {
    if (cause.code === 'ESRCH') return true
    throw new Error(`Could not end the earlier Nabla backend (process ${pid}, ${cause.code || cause.message}).`, { cause })
  }
}

function startBackend({ code, root, port, log, extraEnv = {} }) {
  const logs = extraEnv.NABLA_LOG_DIR || path.join(root, 'logs')      // 백엔드가 제 로그를 적는 폴더와 같다(`env.logsEnv`)
  fs.mkdirSync(logs, { recursive: true })
  const seed = seedDir(code.seed)
  if (!seed) log.warn('no seed folder; the data root starts empty', { seed: code.seed })
  const logFile = path.join(logs, 'backend.log')
  rotate(logFile)
  const instance = crypto.randomUUID()
  const origin = `http://127.0.0.1:${port}`
  // 셸이 싣는 `NABLA_*` 는 env.js 가 짓는다(PATH 다시 읽기 스위치 포함) — 판마다 다른 것(사용량 폴링 · 시험 mock)은 main.js 가
  // `flavorEnv` 로 만들어 `extraEnv` 로 넘긴다(S19).
  const extra = backendExtra({ root, dist: code.dist, seed, extraEnv })
  const env = backendEnv({ ...localeEnv(process.env), ...process.env }, extra)
  // 준비 뒤에 읽는다. 회전 뒤에도 새 파일을 읽고, 토큰 값은 로그에 싣지 않는다.
  // 출처는 데이터 뿌리의 토큰 파일 하나다. 위의 `env` 에는 토큰 이름이 없다(`backendEnv` 가 물려받은 `NABLA_*` 를 모두 버리고
  // `backendExtra` · `flavorEnv` 도 그 이름을 더하지 않는다).
  const accessToken = () => {
    const token = fs.readFileSync(path.join(root, 'config', 'api-token'), 'utf8').trim()
    if (token.length < 24) throw new Error('Nabla API token must contain at least 24 characters')
    return token
  }
  const apiRequest = (route, options = {}) => request(port, route, { ...options, token: accessToken() })
  const apiJson = (route, timeoutMs = 2000) => apiRequest(route, { timeoutMs })
  const args = ['-X', 'utf8', '-B', '-m', 'backend.serve', '--port', String(port), '--instance', instance,
    '--exit-on-stdin-eof', '--nabla-names', nablaNames(extra).join(',')]
  const logOffset = sizeOf(logFile)
  // 기록 실패가 기동을 막지 않는다(상주의 log-append.ps1 과 같은 규칙) — 로그를 못 열면 출력을 버리고 띄운다.
  let out = null
  try {
    out = fs.openSync(logFile, 'a')
    fs.writeSync(out, `\n----- ${new Date().toISOString()} backend start port=${port} instance=${instance} -----\n`)
  } catch (err) {
    log.warn('backend log is not writable', String(err && err.message))
  }
  const started = Date.now()
  // stdin 은 수명 신호 파이프다 — 아무것도 쓰지 않고, 끝낼 때 닫는다.
  const sink = out === null ? 'ignore' : out
  const child = spawn(code.python, args, { cwd: code.appDir, env, windowsHide: true, stdio: ['pipe', sink, sink] })
  if (out !== null) fs.closeSync(out)
  if (child.stdin) child.stdin.on('error', () => {})     // 자식이 먼저 끝난 뒤의 EPIPE
  log.info('backend spawned', { pid: child.pid, port, python: code.python })

  let exited = null
  const exitWaiters = []
  const exitListeners = []
  const settle = (info) => {
    if (exited) return
    exited = info
    for (const resolve of exitWaiters.splice(0)) resolve(exited)
    for (const listener of exitListeners.splice(0)) {
      try {
        listener(exited)
      } catch (err) {
        log.error('backend exit listener failed', err)
      }
    }
  }

  // 백엔드가 끝나면 한 번 부른다 — 셸이 끝내는 중이 아닐 때의 종료를 알리는 데 쓴다(D148)
  function onExit(listener) {
    if (exited) listener(exited)
    else exitListeners.push(listener)
  }
  child.on('exit', (code_, signal) => {
    log.info('backend exited', { code: code_, signal })
    settle({ code: code_, signal })
  })
  // 스폰 자체가 실패하면(실행 파일이 없다 · 백신이 격리했다) Node 는 'exit' 없이 'error' 만 낸다 — 그것도 종료로 기록해야
  // 기다림이 120초를 헛돌지 않는다.
  child.on('error', (err) => {
    log.error('backend spawn error', err)
    if (!child.pid) settle({ code: null, signal: null, error: err.message })
  })

  // 창이 앱 문서를 받을 수 있는 순간 — 첫 실행이라 창에 실을 토큰이 아직 없거나 백엔드가 끝났으면 null 이다
  async function waitPage() {
    const health = await holdsPort(port, instance, () => !exited && Date.now() < started + READY_TIMEOUT_MS)
    if (!health) return null
    log.info('backend holds its port', { ms: Date.now() - started })
    try {
      accessToken()
      return health
    } catch {
      return null
    }
  }

  async function waitReady() {
    let probe = 0
    const deadline = started + READY_TIMEOUT_MS
    while (Date.now() < deadline) {
      if (exited) {
        const tail = tailSince(logFile, logOffset)
        const why = exited.error
          ? `could not start ${code.python}: ${exited.error}`
          : `backend exited (${exited.code ?? exited.signal}) before it was ready`
        const err = new Error(`${why}\n${tail}`)
        err.exit = exited
        err.mark = parseServeExit(tail)
        throw err
      }
      try {
        const { status, json } = await getJson(port, '/health')
        if (status === 200 && json && json.instance === instance) {
          accessToken()
          log.info('backend ready', { ms: Date.now() - started, version: json.version, root: json.root, pid: json.pid })
          return json
        }
        if (status === 200) log.warn('another server answers on this port', { instance: json && json.instance })
      } catch {
        // 아직 안 떴다
      }
      const nextDelay = READY_DELAYS[Math.min(probe++, READY_DELAYS.length - 1)]
      await delay(Math.min(nextDelay, Math.max(0, deadline - Date.now())))
    }
    throw new Error(`backend did not answer /health within ${READY_TIMEOUT_MS / 1000}s:\n${tailSince(logFile, logOffset)}`)
  }

  // 정상 종료 — 수명 신호를 닫고 기다린다. 상한을 넘으면 죽인다(`kill: false` 면 죽이지 않고 null — 업데이트 설치는 트리째 끝낸다).
  async function stop({ graceMs = STOP_GRACE_MS, kill = true } = {}) {
    if (exited || !child.pid) return exited
    const done = new Promise((resolve) => exitWaiters.push(resolve))
    try {
      child.stdin.end()
    } catch {
      // 이미 닫혔다
    }
    const graceful = await Promise.race([done, delay(graceMs).then(() => null)])
    if (graceful || !kill) return graceful
    log.warn('backend did not stop within the grace period; killing it', { graceMs })
    try {
      child.kill()
    } catch {
      // 이미 없다
    }
    return Promise.race([done, delay(5000).then(() => null)])
  }

  // 프로세스 트리째 끝낸다(업데이트 설치의 되돌리지 않는 단계, D148) — 설치 폴더의 파이썬과 그 자식(에이전트 CLI · 터미널)이 설치
  // 프로그램이 바꿀 파일을 쥔 채 남지 않게. 먼저 이 프로세스만 끝낸다 — 자식은 백엔드의 kill-on-close Job(D117)이 거둔다. 그래도
  // 남으면 taskkill /T 를 쓴다(부모 PID 로 트리를 고르므로 PID 가 재사용된 남의 고아까지 고를 수 있어 마지막에만). 전체 경로로 부른다.
  // macOS 에는 Job 이 없다 - 백엔드를 끝내기 바로 앞에서 그 자식들을 적어 두고 같이 끝낸다.
  async function killTree(waitMs = 5000) {
    if (exited || !child.pid) return exited
    const done = new Promise((resolve) => exitWaiters.push(resolve))
    const orphans = process.platform === 'win32' ? [] : descendants(child.pid)
    log.warn('ending the backend process', { pid: child.pid })
    try {
      child.kill('SIGKILL')
    } catch {
      // 이미 없다
    }
    for (const pid of orphans) {
      try {
        process.kill(pid, 'SIGKILL')
      } catch {
        // 이미 끝났다
      }
    }
    const gone = await Promise.race([done, delay(3000).then(() => null)])
    if (gone) return gone
    if (process.platform === 'win32') {
      const root = process.env.SystemRoot || process.env.windir
      const taskkill = path.join(root && path.isAbsolute(root) ? root : 'C:\\Windows', 'System32', 'taskkill.exe')
      log.warn('the backend survived; ending its process tree', { pid: child.pid })
      const out = spawnSync(taskkill, ['/PID', String(child.pid), '/T', '/F'], { windowsHide: true, timeout: 10_000, encoding: 'utf8' })
      if (out.error || out.status !== 0) log.warn('taskkill did not succeed', { status: out.status, error: out.error && out.error.message })
    }
    return Promise.race([done, delay(waitMs).then(() => null)])
  }

  const isAlive = () => !exited && Boolean(child.pid)

  // 창을 닫기 전 · 업데이트 전에 셀 도는 일 — 서버가 띄운 run(멈출 수 있다), CLI 가 띄운 run(별개 프로세스라 목록에만 보인다), 열린 터미널,
  // 채팅 엔진에서 도는 차례(D659 — 위임 Task · 터미널 대화. RunManager 핸들이 없어 run 목록에 없고, 백엔드가 끝나면 감독이 엔진을 끝내 그 차례가 끊긴다).
  async function busyWork() {
    // 하나가 실패해도 다른 쪽은 센다 — 터미널 조회 하나 때문에 도는 run 을 묻지 않고 끝내지 않게. 모두 실패해야 던진다. 세지 못한
    // 쪽은 `unknown` 에 적는다 — 창 닫기는 모르는 쪽이 있다고 말하며 묻고, 업데이트는 하나라도 모르면 설치하지 않는다(D148).
    // 엔진 조회는 백엔드가 엔진에 지금 묻는다(`?active=1`) — 엔진이 답하지 않으면 503 이고 그것은 "도는 차례 없음" 이 아니라 모름이다.
    return countWork(await Promise.allSettled([
      apiJson('/api/runs/active', 3000),
      apiJson('/api/terminals', 3000),
      apiJson('/api/engine/threads?active=1', ENGINE_TURNS_TIMEOUT_MS),
    ]))
  }

  // 서버 run 마다 정지를 보내고, 목록에서 빠질 때까지 기다린다(상한). 못 기다린 run 은 수명 신호의 lifespan 종료가 한 번 더 멈춘다.
  async function stopRuns(ids, waitMs = RUNS_STOP_WAIT_MS) {
    await Promise.all(ids.map((id) => apiRequest(`/api/runs/${encodeURIComponent(id)}/stop`, { method: 'POST', timeoutMs: 5000 })
      .catch((err) => log.warn('stop request failed', { id, error: String(err && err.message) }))))
    const deadline = Date.now() + waitMs
    while (Date.now() < deadline) {
      try {
        const left = runsLeft(await apiJson('/api/runs/active', 3000), ids)
        if (left === null) return false
        if (!left) return true
      } catch {
        return false
      }
      await delay(300)
    }
    log.warn('runs still active after stop requests', { ids })
    return false
  }

  // 업데이트 끄기 앞에 도는 대화가 하던 걸음(명령 · 도구)을 마치기를 기다린다(D903 결정 4). stopRuns 와 같은 길 · 같은 자격이다.
  const restStart = (seconds) => apiRequest('/api/engine/rest', { method: 'POST', timeoutMs: 5000, body: { seconds } })
  const restStatus = () => apiRequest('/api/engine/rest', { method: 'GET', timeoutMs: 3000 })
  const restCancel = () => apiRequest('/api/engine/rest', { method: 'DELETE', timeoutMs: 5000 })

  // 서버가 검증한 Supabase 인증 출처(D507) — 창의 Google 로그인 주소를 시스템 브라우저로 열기 전에 셸이 그 호스트를 이것과 정확히 맞춘다(`signin.js`). 상태는 토큰 호출자에게만 이 칸을 싣는다.
  // 부를 때마다 읽는다(백엔드가 다시 떴을 수 있다). 못 읽으면 null 이고 셸은 아무것도 열지 않는다.
  async function authOrigin() {
    try {
      const { status, json } = await apiJson('/api/auth/status', 3000)
      return status === 200 && json && typeof json.auth_origin === 'string' ? json.auth_origin : null
    } catch {
      return null
    }
  }

  // Nabla 계정 프로젝트의 인증 출처(D664) — Settings › Plan 의 계정 로그인 주소를 열기 전에 셸이 그 호스트를 이것과 맞춘다(`plan-signin.js`). 이 PC 의 토큰 호출자에게만 실린다.
  // 라우트가 없는 백엔드(공개판) · 계정 로그인을 쓸 수 없는 빌드는 null 이고 셸은 아무것도 열지 않는다.
  async function planAuthOrigin() {
    try {
      const { status, json } = await apiJson('/api/plan/account', 3000)
      return status === 200 && json && json.available === true && typeof json.auth_origin === 'string' ? json.auth_origin : null
    } catch {
      return null
    }
  }

  // Nabla Connect Relay 출처(D684) — Settings › Computers 의 로그인 주소를 열기 전에 셸이 백엔드가 저장한 relay_url 과 정확히 맞춘다(`signin.js`).
  async function connectRelayOrigin() {
    try {
      const { status, json } = await apiJson('/api/connect/status', 3000)
      return status === 200 && json && typeof json.relay_url === 'string' ? json.relay_url : null
    } catch {
      return null
    }
  }

  return { child, instance, port, origin, logFile, accessToken, waitPage, waitReady, stop, killTree, isAlive, onExit, busyWork, stopRuns, restStart, restStatus, restCancel, authOrigin, planAuthOrigin, connectRelayOrigin }
}

module.exports = { tailSince, startBackend, request, getJson, holdsPort, descendants, endProcess, engineTurnKey, countWork, runsLeft }
