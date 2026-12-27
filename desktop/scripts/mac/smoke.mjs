// 맥 앱 확인(D832) - `build.mjs` 가 지은 시험판을 진짜 맥에서 켜 본다. 짓지 않고 재기만 한다: 맥 러너의 1분은 10분으로 센다. 그래서 하나가 어긋나도 적고 이어 가고, 기다림마다
// 끝이 있다.
//
//   node desktop/scripts/mac/smoke.mjs --zip <test-nabla-mac-arm64.zip> --driver <playwright-core 를 깐 폴더> --out <빈 폴더> [--only shipped,pieces,door,app,gate]
//   node desktop/scripts/mac/smoke.mjs --unpacked <win-unpacked> --driver <폴더> --out <빈 폴더>      # `app` 만 Windows 의 시험판으로 - 이 스크립트를 고칠 때 맥의 분을 아낀다
//
// 맥에서는 일회용 러너에서만 돈다. 사람의 맥에서 쓰는 자리(`~/Library/Application Support/Nabla Test`)에 그대로 적고, 로그인 셸의 설정에 한 줄을 더하고, 다른 사용자로 포트를 연다.
//
// 재는 것
//   shipped  배포한 zip 을 macOS 의 도구로 풀어, Apple 의 codesign 이 서명 · 봉인 · 권한을 어떻게 읽는가
//   pieces   앱에 든 파이썬과 Node, 그 확장 모듈, 로그인 셸의 PATH, 키체인
//   door     보안의 문 - 같은 사용자가 연 포트에는 열쇠를 보내고 다른 사용자와 root 가 연 포트에는 한 바이트도 보내지 않는가. 파이썬 쪽과 엔진 쪽을 따로 잰다(root 는 파이썬 쪽만)
//   app      Finder 로 켠 앱이 받는 만큼의 환경으로 켜서 창, Chat, 로그인 화면, 메뉴, 터미널, 웹 탭, 새 판 알림, 가짜 에이전트의 한 차례, 창 닫기, 끝내기, 다시 켜기, 남은 프로세스
//   gate     인터넷에서 받은 것으로 표시하고 켤 때 사람이 보는 화면들(공증 전)
// 모델은 부르지 않는다 - 백엔드는 시험 mock 이고 에이전트는 `tests/_acp_agent.py` 다.
import { execFile, spawn } from 'node:child_process'
import crypto from 'node:crypto'
import fs from 'node:fs'
import http from 'node:http'
import { createRequire } from 'node:module'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import {
  chatFrames, chatReady, createReport, delay, engineStatus, nativeChat, prepareHome, providerSignIns, scanLogs, scratchEnv, waitFor, windowApi,
} from '../engine-smoke.mjs'
import { checkPacks } from '../bytecode.mjs'
import { DESKTOP, REPO, parseArgs, readJson } from '../lib.mjs'
import { SPEC, verifyIsolation } from './lib.mjs'

const MAC = process.platform === 'darwin'
const HERE = path.dirname(fileURLToPath(import.meta.url))
const FLAVOR = readJson(path.join(DESKTOP, 'flavors.json')).test
const PARTS = ['shipped', 'pieces', 'door', 'app', 'gate']
const AGENT = 'nabla-smoke-agent'
const ANSWER = 'The smoke agent has answered.'

// ── 도구 ──────────────────────────────────────────────────────────────────────
const run = (file, args, { timeoutMs = 30_000, input, ...options } = {}) => new Promise((resolve) => {
  const started = Date.now()
  const child = execFile(file, args, { encoding: 'utf8', maxBuffer: 32 << 20, timeout: timeoutMs, killSignal: 'SIGKILL', ...options }, (err, out, stderr) => resolve({
    ok: !err, code: !err ? 0 : err.killed ? `stopped after ${timeoutMs} ms` : err.code, out, err: stderr, ms: Date.now() - started,
  }))
  if (input !== undefined) child.stdin.end(input)
})
const last = (text, size = 1200) => String(text || '').trim().slice(-size)
const failure = (result) => ({ code: result.code, err: last(result.err), out: last(result.out, 400) })

async function piece({ at, env }, job, ...args) {
  const result = await run(at.python, ['-X', 'utf8', '-B', path.join(HERE, 'smoke_pieces.py'), job, ...args.map(String)], { env, cwd: path.parse(at.python).root, timeoutMs: 60_000 })
  if (!result.ok) throw new Error(`smoke_pieces ${job}: ${JSON.stringify(failure(result))}`)
  return JSON.parse(result.out.trim().split('\n').at(-1))
}

function layoutOf(app) {
  const resources = MAC ? path.join(app, 'Contents', 'Resources') : path.join(app, 'resources')
  return {
    app, resources,
    exe: MAC ? path.join(app, 'Contents', 'MacOS', FLAVOR.productName) : path.join(app, `${FLAVOR.productName}.exe`),
    python: path.join(resources, 'python', MAC ? 'python3.12' : 'python.exe'),
    code: path.join(resources, 'app'),
    node: path.join(resources, 'engine', 'node', MAC ? 'node' : 'node.exe'),
    server: path.join(resources, 'engine', 'server'),
  }
}

// ── shipped ───────────────────────────────────────────────────────────────────
const codesign = (...args) => run('/usr/bin/codesign', args, { timeoutMs: 120_000 })
const sealHolds = (app) => codesign('--verify', '--deep', '--strict', '--verbose=2', app)

// `entitlements.json` 이 그 실행 파일에 주기로 한 것과, ad hoc 서명에 `seal.py` 가 더하는 하나
function wantedRights(rel) {
  const { _note, ...rules } = readJson(path.join(HERE, 'entitlements.json'))
  const given = Object.entries(rules).find(([pattern]) => new RegExp(`^(?:${pattern})$`).test(rel))?.[1] ?? {}
  return Object.keys({ ...given, 'com.apple.security.cs.disable-library-validation': true }).sort()
}

async function rightsOf(file) {
  const { out } = await codesign('--display', '--entitlements', '-', '--xml', file)
  if (!out.trim()) return []
  const json = await run('/usr/bin/plutil', ['-convert', 'json', '-o', '-', '--', '-'], { input: out })
  return Object.entries(JSON.parse(json.out)).filter(([, on]) => on === true).map(([name]) => name).sort()
}

async function shipped({ t, at }) {
  const seal = await sealHolds(at.app)
  t.check("Apple's codesign accepts every signature and the seal", seal.ok, failure(seal))
  t.number('shipped.verifyMs', seal.ms)
  const { err: shown } = await codesign('--display', '--verbose=4', at.app)
  t.check('the app is signed ad hoc, with the hardened runtime, as the test identity',
    /^Identifier=local\.nabla\.desktop\.test$/m.test(shown) && /flags=0x[0-9a-f]+\(adhoc,runtime\)/.test(shown) && /^Info\.plist entries=\d+$/m.test(shown), last(shown))
  const helpers = path.join(at.app, 'Contents', 'Frameworks')
  const programs = ['MacOS/' + FLAVOR.productName, 'Resources/python/python3.12', 'Resources/engine/node/node',
    ...fs.readdirSync(helpers).filter((name) => name.endsWith('.app')).map((name) => `Frameworks/${name}/Contents/MacOS/${name.slice(0, -4)}`)]
  for (const rel of programs) {
    const rights = await rightsOf(path.join(at.app, 'Contents', rel))
    t.check(`macOS reads the rights we chose for ${rel}`, rights.join() === wantedRights(rel).join(), rights)
  }
  const verdict = await run('/usr/sbin/spctl', ['--assess', '--type', 'execute', '--verbose=4', at.app])
  t.note(`Gatekeeper on this app: ${last(verdict.err || verdict.out, 300)}`)
  t.note(`Gatekeeper on this Mac: ${last((await run('/usr/sbin/spctl', ['--status'])).out || 'unknown', 100)}`)
}

// ── pieces ────────────────────────────────────────────────────────────────────
async function pieces(ctx) {
  const { t, at, env } = ctx
  await t.soft('the bundled Python sees only its own layer', () => {
    verifyIsolation(at.python)
    t.check('the bundled Python sees only its own layer', true)
  })
  await t.soft('both code packs load', () => {
    checkPacks(at.python, at.code)
    t.check('both code packs load', true)
  })
  await t.soft('every extension module loads', async () => {
    const { loaded, problems, ...versions } = await piece(ctx, 'modules')
    t.check(`every extension module loads (${loaded.length})`, loaded.length > 25 && !Object.keys(problems).length, problems)
    t.note(`Python libraries: ${JSON.stringify(versions)}`)
  })
  await t.soft('the macOS calls of the backend', async () => {
    const seen = await piece(ctx, 'machine')
    t.check('the backend reads its own process and the load of this Mac', seen.alive === true && seen.age < 30 && seen.image === fs.realpathSync(at.python) &&
      Boolean(seen.load?.memory && seen.load?.cpu), seen)
    t.check("this Mac goes by its owner's name for it, and its chip by its name", !/\.local$/.test(seen.names.device) && seen.names.labs === seen.names.device && /^Apple /.test(seen.names.chip), seen.names)
    t.note(`machine: ${JSON.stringify({ otherUser: seen.other_user, load: seen.load, names: seen.names })}`)
  })
  await t.soft("the login shell's PATH", async () => {
    const seen = await piece({ ...ctx, env: { ...env, NABLA_PATH_REFRESH: '1' } }, 'path')
    t.check('an app opened from Finder finds what the login shell finds', seen.refreshed && seen.after.split(':').includes(ctx.loginBin), seen)
    t.number('pieces.loginShellMs', seen.ms)
  })
  await t.soft('the keychain', async () => {
    const seen = await piece(ctx, 'keychain')
    t.check('a secret goes into the keychain and comes back', seen.same && seen.gone && /macOS/.test(seen.backend), seen)
  })
  const version = await run(at.node, ['--version'], { env, cwd: '/' })
  t.check('the bundled Node runs', version.out.trim() === `v${SPEC.node.version}`, failure(version))
  const probe = fs.readFileSync(path.join(REPO, 'runtime', 'scripts', 'nabla', 'engine-native-probe.mjs'), 'utf8')
  const empty = fs.mkdtempSync(path.join(ctx.work, 'probe-'))
  const natives = await run(at.node, ['--no-global-search-paths', '--input-type=module', '--eval', probe, at.server, empty], { env, cwd: at.server, timeoutMs: 60_000 })
  t.check(`every native module of the engine loads: ${last(natives.out, 200)}`, natives.ok, failure(natives))
}

// ── door ──────────────────────────────────────────────────────────────────────
// 다른 사용자의 리스너. 앱은 그 사용자가 읽지 못하는 폴더에 있어서 macOS 의 perl 로 연다. 받은 연결마다 바이트 수를 찍고, `hold` 는 연결을 받지 않고 둔다
const LISTENER = `use strict; use IO::Socket::INET; use IO::Select; $| = 1; alarm 240;
my ($port, $how) = @ARGV;
my $s = IO::Socket::INET->new(Listen => 8, LocalAddr => '127.0.0.1', LocalPort => $port, Proto => 'tcp', ReuseAddr => 1) or die "listen: $!";
print "ready $>\\n";
if ($how eq 'hold') { sleep 240; exit }
while (my $c = $s->accept) {
  my ($n, $w) = (0, IO::Select->new($c));
  while ($w->can_read(3)) { my $r = sysread($c, my $b, 65536); last unless $r; $n += $r }
  print "got $n\\n"; close $c;
}`

async function listen(user, port, how) {
  const perl = ['/usr/bin/perl', '-e', LISTENER, String(port), how]
  const child = spawn(user ? '/usr/bin/sudo' : perl[0], user ? ['-n', '-u', user, ...perl] : perl.slice(1), { cwd: '/', stdio: ['ignore', 'pipe', 'pipe'] })
  const heard = { port, pid: child.pid, uid: null, connections: 0, bytes: 0, err: '' }
  child.on('error', (err) => { heard.err += String(err.message) })
  child.stderr.setEncoding('utf8').on('data', (text) => { heard.err += text })
  let rest = ''
  child.stdout.setEncoding('utf8').on('data', (text) => {
    const lines = (rest + text).split('\n')
    rest = lines.pop()
    for (const line of lines) {
      const [word, value] = line.split(' ')
      if (word === 'ready') heard.uid = Number(value)
      else if (word === 'got') { heard.connections += 1; heard.bytes += Number(value) }
    }
  })
  await waitFor(`the listener of ${user || 'this user'} on ${port}`, () => heard.uid !== null, { timeoutMs: 10_000, everyMs: 50 }).catch((err) => { throw new Error(`${err.message} ${last(heard.err)}`) })
  return heard
}

// 이 프로세스(같은 사용자)의 HTTP 서버 - 받은 요청의 머리말을 모은다
function answerer(port) {
  const requests = []
  const server = http.createServer((req, res) => {
    requests.push({ url: req.url, headers: req.headers })
    res.writeHead(503, { 'content-type': 'application/json' }).end('{}')
  })
  return new Promise((resolve, reject) => server.once('error', reject).listen(port, '127.0.0.1', () => resolve({ port, requests, close: () => server.close() })))
}

async function door(ctx) {
  const { t } = ctx
  const mine = await answerer(47381)
  const held = await listen(null, 47382, 'hold')
  const others = { 'another user': await listen('nobody', 47383, 'accept'), 'another user, before it accepts': await listen('nobody', 47384, 'hold'), root: await listen('root', 47385, 'accept') }
  t.check('the other listeners really belong to others', others['another user'].uid !== process.getuid() && others.root.uid === 0 && held.uid === process.getuid(),
    Object.fromEntries(Object.entries(others).map(([who, heard]) => [who, heard.uid])))
  await t.soft("the backend's door", async () => {
    const seen = await piece(ctx, 'door', mine.port, held.port, ...Object.values(others).map((heard) => heard.port))
    t.number('door.python', seen)
    t.check("backend: a listener of this user gets the request and its secret", seen[mine.port].owned === true && seen[mine.port].client === 503 &&
      mine.requests.length === 1 && String(mine.requests[0].headers['x-smoke-secret']).startsWith('smoke-secret'), seen[mine.port])
    t.check('backend: this user is recognized before the listener accepts', seen[held.port].owned === true && seen[held.port].client === 'ReadTimeout', seen[held.port])
    t.check('backend: a connection from another computer finds the process that listens, and knows it again', [[mine.port, process.pid], [held.port, held.pid]].every(([port, pid]) =>
      seen[port].pinned === true && seen[port].listener[0] === pid), [seen[mine.port], seen[held.port], { mine: process.pid, held: held.pid }])
    for (const [who, heard] of Object.entries(others)) {
      t.check(`backend: ${who} gets nothing`, seen[heard.port].owned === false && seen[heard.port].client === 'PeerNotVerified' && seen[heard.port].listener === null && heard.bytes === 0,
        { ...seen[heard.port], bytes: heard.bytes })
    }
  })
  mine.close()
  await Promise.all([engineDoor(ctx, 'mine'), engineDoor(ctx, 'other', others['another user'])])
  await run('/usr/bin/sudo', ['-n', '/usr/bin/pkill', '-f', 'IO::Socket::INET'])      // 다른 사용자의 것이라 `kill` 이 닿지 않는다
}

// 엔진을 따로 띄워 Nabla 의 자리에 누가 있는가만 바꾼다. 엔진은 1초마다 열쇠를 싣고 Nabla 를 부른다
async function engineDoor(ctx, name, other) {
  const { t, at } = ctx
  const home = fs.mkdtempSync(path.join(ctx.work, `engine-${name}-`))
  const key = crypto.randomBytes(32).toString('hex')
  const keyFile = path.join(home, 'connection.key')
  fs.writeFileSync(keyFile, key, { mode: 0o600 })
  const control = other ?? await answerer(47386)
  const log = path.join(ctx.out, `engine-door-${name}.log`)
  const sink = fs.openSync(log, 'w')
  const before = other?.connections
  const child = spawn(at.node, [path.join(at.server, 'apps', 'server', 'dist', 'bin.mjs'), 'serve', '--base-dir', path.join(home, 'home'), '--host', '127.0.0.1', '--port', String(other ? 47388 : 47387),
    '--exit-on-stdin-eof'], {
    cwd: home, stdio: ['pipe', sink, sink],
    env: { ...ctx.env, NABLA_CONTROL_PLANE_URL: `http://127.0.0.1:${control.port}`, NABLA_CONNECTION_ID: 'chat-engine', NABLA_CONNECTION_KEY_FILE: keyFile, NABLA_AGENT_POLL_SECONDS: '1',
      NABLA_SHELL_ENV_PREPARED: '1' },
  })
  const ended = new Promise((resolve) => child.once('exit', (code) => resolve(code)))
  await t.soft(`the engine's door (${name})`, async () => {
    if (other) {
      await waitFor('the engine to call the port of another user', () => other.connections >= before + 3, { timeoutMs: 40_000, everyMs: 200 })
      t.check(`engine: another user gets nothing (${other.connections - before} connections)`, other.bytes === 0, other.bytes)
    } else {
      await waitFor('the engine to call Nabla', () => control.requests.some((request) => request.headers['x-nabla-connection-key'] === key), { timeoutMs: 40_000, everyMs: 200 })
      t.check('engine: a listener of this user gets the request and its key', true)
      control.close()
    }
  })
  child.stdin.end()
  const code = await Promise.race([ended, delay(15_000).then(() => 'still running')])
  t.check(`the engine (${name}) ends when Nabla lets go of it`, code !== 'still running', code)
  if (code === 'still running') child.kill('SIGKILL')
  fs.closeSync(sink)
}

// ── app ───────────────────────────────────────────────────────────────────────
// Finder 로 켠 앱이 launchd 에서 받는 것만 준다 - 로그인 셸의 PATH 도 로캘도 없다. 시험판은 mock 백엔드로 돈다
function finderEnv() {
  const { username, shell, homedir } = os.userInfo()
  return { PATH: '/usr/bin:/bin:/usr/sbin:/sbin', HOME: homedir, USER: username, LOGNAME: username, SHELL: shell, TMPDIR: process.env.TMPDIR, NABLA_DESKTOP_TEST_MOCK: '1', NABLA_DESKTOP_TEST_MOCK_DELAY: '300' }
}

/** 이 앱의 프로세스 - 명령줄에 앱의 폴더나 앱이 쓰는 폴더가 있는 것(Windows 에서는 재지 않는다) */
async function processes(ctx) {
  if (!MAC) return []
  const { out } = await run('/bin/ps', ['-axo', 'pid=,ppid=,command='])
  return out.split('\n').map((line) => line.trim()).filter((line) => [ctx.at.app, ctx.places.base, ctx.loginBin].some((place) => line.includes(place)) && !line.includes('smoke.mjs') && !line.includes('/bin/ps'))
}

async function nothingLeft(ctx, label) {
  const left = await waitFor('the processes to end', async () => ((await processes(ctx)).length ? null : 'none'), { timeoutMs: 20_000, everyMs: 500 }).then(() => [], () => processes(ctx))
  const answers = await fetch(`http://127.0.0.1:${FLAVOR.port}/health`, { signal: AbortSignal.timeout(2000) }).then(() => true, () => false)
  ctx.t.check(`${label}: nothing is left running`, !left.length && !answers, left.map((line) => line.slice(0, 200)))
}

async function shot({ out, page, shots }, name) {
  const file = path.join(out, `${String(shots.length + 1).padStart(2, '0')}-${name}.png`)
  shots.push(file)
  await page.screenshot({ path: file, animations: 'disabled', timeout: 20_000 }).catch(() => {})
}

// 화면을 쓰는 한 단계 - 어긋나면 그때의 화면을 남기고 다음으로 간다
const step = (ctx, name, fn) => ctx.t.soft(name, async () => {
  try {
    await fn(ctx)
  } catch (err) {
    await shot(ctx, `failed-${name.toLowerCase().replace(/[^a-z]+/g, '-')}`)
    throw err
  }
})

const script = (text, timeoutMs = 20_000) => run('/usr/bin/osascript', ['-e', text], { timeoutMs })

// 창틀 · 메뉴 막대까지 든 화면 전체
async function screen(ctx, name) {
  if (!MAC) return
  const file = path.join(ctx.out, `${String(ctx.shots.length + 1).padStart(2, '0')}-screen-${name}.png`)
  ctx.shots.push(file)
  const taken = await run('/usr/sbin/screencapture', ['-x', file], { timeoutMs: 15_000 })
  if (!taken.ok || !fs.existsSync(file)) ctx.t.note(`no screen capture of ${name}: ${last(taken.err, 200)}`)
}

async function paint(page, theme) {
  await page.evaluate((value) => {
    localStorage.setItem('nabla.theme', value)
    window.dispatchEvent(new StorageEvent('storage', { key: 'nabla.theme' }))
  }, theme)
  await waitFor(`the ${theme} theme`, () => page.evaluate((value) => document.documentElement.dataset.theme === value, theme), { timeoutMs: 10_000, everyMs: 100 })
  await delay(500)
}

async function bothThemes(ctx, name) {
  for (const theme of ['dark', 'light']) {
    await paint(ctx.page, theme)
    await shot(ctx, `${name}-${theme}`)
  }
}

async function open(ctx, label) {
  const { t } = ctx
  const started = Date.now()
  const app = await ctx.electron.launch({ executablePath: ctx.at.exe, env: ctx.env, cwd: ctx.work, timeout: 120_000 })
  ctx.running = app
  ctx.page = await app.firstWindow({ timeout: 90_000 })
  t.number(`${label}.windowMs`, Date.now() - started)
  // 시험하는 사람의 화면을 가리지 않는다 - 맥의 러너에서는 화면을 찍으므로 화면 안에 다 들게 둔다
  await app.evaluate(({ BrowserWindow, screen }, mac) => {
    const { x, y, width, height } = screen.getPrimaryDisplay().workArea
    BrowserWindow.getAllWindows()[0].setBounds(mac ? { x, y, width: Math.min(width, 1360), height: Math.min(height, 860) } : { x: -6000, y: 0, width: 1360, height: 860 })
  }, MAC)
  await ctx.page.waitForURL(/^http:\/\/127\.0\.0\.1:\d+\/$/, { timeout: 180_000 })
  t.number(`${label}.backendMs`, Date.now() - started)
  ctx.origin = new URL(ctx.page.url()).origin
  const status = await waitFor('the chat engine to run', async () => {
    const now = await engineStatus(ctx.page)
    return now?.managed?.state === 'running' && now.reachable === true ? now : null
  }, { timeoutMs: 150_000, everyMs: 300 })
  t.number(`${label}.engineMs`, Date.now() - started)
  t.check(`${label}: the backend and the engine are on the ports of the test identity`, ctx.origin === `http://127.0.0.1:${FLAVOR.port}` &&
    status.serverOrigin === `http://127.0.0.1:${FLAVOR.enginePort}`, { backend: ctx.origin, engine: status.serverOrigin })
  return { chat: await nativeChat(ctx.page, { timeoutMs: 60_000 }), started }
}

async function quit(ctx, label) {
  const { t, running } = ctx
  const started = Date.now()
  const closed = running.waitForEvent('close', { timeout: 90_000 })
  await running.evaluate(({ app }) => app.quit()).catch(() => {})
  await closed
  ctx.running = null
  t.number(`${label}.quitMs`, Date.now() - started)
  await nothingLeft(ctx, label)
}

async function menuBar(ctx) {
  const { t, running, page } = ctx
  const menu = await running.evaluate(({ Menu }) => (Menu.getApplicationMenu()?.items ?? []).map((item) => ({ label: item.label, items: (item.submenu?.items ?? []).map((sub) => sub.label || sub.type) })))
  if (!MAC) return t.check('Windows has no menu bar', menu.length === 0, menu)
  t.check('the menu bar has the menus of a Mac app', menu.map((item) => item.label).slice(1).join() === 'File,Edit,View,Window' && menu[0].items.includes('Settings…') && menu[0].items.some((item) => item.startsWith('Quit')), menu)
  await running.evaluate(({ Menu }) => Menu.getApplicationMenu().items[0].submenu.items.find((item) => item.label === 'Settings…').click())
  await page.getByTestId('settings').waitFor({ timeout: 15_000 })
  t.check('Settings… in the menu opens Settings', true)
  const ctrl = await page.evaluate(() => document.body.innerText.split('\n').filter((line) => /\bCtrl\b/.test(line)))
  t.check('the screen names no Ctrl key', !ctrl.length, ctrl)
  await bothThemes(ctx, 'settings')
  await page.getByTestId('settings-done').click()
}

// 앱에서 나가면 쓰던 화면 위에 로그인이 덮인다. 이 PC 의 사람은 `Continue offline` 으로 그대로 돌아온다
async function signIn(ctx) {
  const { page, t } = ctx
  const out = await windowApi(page, '/api/auth/logout', { method: 'POST' })
  await page.evaluate(() => window.dispatchEvent(new CustomEvent('nabla:auth-required', { detail: {} })))
  const again = page.getByRole('button', { name: 'Continue offline' })
  await again.waitFor({ timeout: 15_000 })
  await bothThemes(ctx, 'sign-in')
  await again.click()
  await again.waitFor({ state: 'detached', timeout: 15_000 })
  const back = await windowApi(page, '/api/engine/status')
  t.check('signing out shows the sign-in screen, and Continue offline comes back', out.status < 300 && back.status === 200, { out: out.status, back: back.status })
}

async function terminal({ page, t }) {
  // 켠 직후의 러너는 바쁘고, 바쁜 컴퓨터에는 새 터미널을 열어 주지 않는다(`system_load`) - 사람처럼 잠시 뒤에 다시 청한다
  const made = await waitFor('a terminal', async () => {
    const answer = await windowApi(page, '/api/terminals', { method: 'POST', body: { shell: true, cols: 100, rows: 30 } })
    if (answer.status !== 429) return answer
    t.note(`no terminal yet: ${answer.json.detail}${MAC ? ` ${last((await run('/bin/ps', ['-Aceo', 'pcpu=,comm=', '-r'])).out.slice(0, 200), 200).replace(/\s*\n\s*/g, ', ')}` : ''}`)
    return null
  }, { timeoutMs: 60_000, everyMs: 3000 })
  if (made.status !== 200) throw new Error(`POST /api/terminals -> ${made.status} ${JSON.stringify(made.json)}`)
  const at = `/api/terminals/${made.json.id}`
  await delay(1500)
  const login = '$(shopt -q login_shell 2>/dev/null || [[ -o login ]] && echo login)'                 // bash 와 zsh 가 저마다 아는 물음
  await windowApi(page, `${at}/input`, { method: 'POST', body: { text: MAC ? `echo "nabla-$((40+2)) 한글 ${login} $LANG $PATH"` : 'echo "nabla-$(40+2) 한글"', keys: ['enter'] } })
  const lines = await waitFor('the terminal to answer', async () => {
    const { json } = await windowApi(page, `${at}?screen=true`)
    return json?.lines?.some((line) => line.startsWith('nabla-42')) ? json.lines : null
  }, { timeoutMs: 15_000, everyMs: 300 })
  t.check(MAC ? 'a terminal runs the login shell of this person, in UTF-8' : 'a terminal runs the shell of this person, in UTF-8',
    lines.some((line) => line.startsWith(MAC ? 'nabla-42 한글 login ' : 'nabla-42 한글')), lines.filter(Boolean).slice(-6))
  t.note(`terminal: ${lines.filter(Boolean).slice(0, 8).join(' | ')}`)
  await windowApi(page, at, { method: 'DELETE' })
}

// ⌘K 로 웹 탭을 연다(Chat 안의 ⌘K 는 Chat 의 것이라 포커스를 먼저 거둔다). 탭은 창에 붙은 따로 선 뷰라 페이지의 사진에는 없고 화면 사진에만 있다
async function webTab(ctx) {
  const { t, page, running } = ctx
  const site = http.createServer((_req, res) => res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' })
    .end('<title>Smoke page</title><body style="font:32px system-ui;margin:48px;background:#fff;color:#111">A page in a web tab</body>'))
  await new Promise((resolve, reject) => site.once('error', reject).listen(0, '127.0.0.1', resolve))
  try {
    const url = `http://127.0.0.1:${site.address().port}/`
    await page.evaluate(() => document.activeElement?.blur())
    await page.keyboard.press(MAC ? 'Meta+k' : 'Control+k')
    await page.getByTestId('palette-input').fill('New browser tab', { timeout: 10_000 })
    await page.getByTestId('palette-item').filter({ hasText: 'New browser tab' }).first().click()
    const address = page.getByRole('textbox', { name: 'Web address' })
    await address.fill(url)
    await address.press('Enter')
    await page.getByRole('tab', { name: 'Smoke page', exact: true }).waitFor({ timeout: 20_000 })
    await delay(1000)
    const views = await running.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].contentView.children.filter((view) => view.webContents)
      .map((view) => ({ url: view.webContents.getURL(), visible: view.getVisible(), ...view.getBounds() })))
    t.check('⌘K opens a web tab, and the page is in it', views.length === 1 && views[0].url === url && views[0].visible && views[0].width > 200 && views[0].height > 200, views)
    await screen(ctx, 'web-tab')
    const left = await page.evaluate(async () => {
      const { browser } = window.nabla.desktop
      for (const tab of (await browser.list()).tabs) await browser.close(tab.id)
      return (await browser.list()).tabs.length
    })
    t.check('closing it leaves no web tab', left === 0, left)
  } finally {
    site.close()
  }
}

// 새 판이 있으면 서명 전의 맥 앱은 받지 않고 내려받는 쪽을 연다. 시험판이 보는 피드의 자리를 이 스크립트가 맡고, 브라우저를 여는 함수만 바꿔 어디를 여는지 적는다
async function newVersion(ctx) {
  const { t, page, running } = ctx
  const { RELEASE_PAGE } = createRequire(import.meta.url)(path.join(DESKTOP, 'mac', 'updates.js'))
  const asked = []
  let latest = null
  const feed = http.createServer((req, res) => {
    asked.push(new URL(req.url, 'http://feed').pathname)
    if (latest && asked.at(-1) === '/latest-mac.yml') res.writeHead(200, { 'content-type': 'text/yaml' }).end(latest)
    else res.writeHead(404).end()
  })
  await new Promise((resolve, reject) => feed.once('error', reject).listen(Number(new URL(FLAVOR.publish.url).port), '127.0.0.1', resolve))
  try {
    const none = await page.evaluate(() => window.nabla.desktop.check())
    t.check('a release without a Mac app is no update', none.status === 'not-available' && !none.error, none)
    const [name, sha512] = [`${FLAVOR.name}-mac-arm64.zip`, Buffer.alloc(64).toString('base64')]
    latest = `version: 99.0.0\nfiles:\n  - url: ${name}\n    sha512: ${sha512}\n    size: 1\npath: ${name}\nsha512: ${sha512}\nreleaseDate: '2026-12-24T00:00:00.000Z'\n`
    const found = await page.evaluate(() => window.nabla.desktop.check())
    t.check('a newer release is offered', found.status === 'available' && found.offered === '99.0.0' && found.page === true, found)
    await running.evaluate(({ shell }) => {
      globalThis.smokeOpened = []
      shell.openExternal = async (url) => { globalThis.smokeOpened.push(url) }
    })
    await page.getByTestId('update-banner-trigger').click()
    const button = page.getByTestId('update-banner-action')
    await button.waitFor({ timeout: 10_000 })
    const label = (await button.innerText()).trim()
    await bothThemes(ctx, 'update')
    await button.click()
    const opened = await waitFor('the download page to open', () => running.evaluate(() => (globalThis.smokeOpened.length ? globalThis.smokeOpened : null)), { timeoutMs: 10_000, everyMs: 100 })
    await delay(500)
    t.check('its Download button opens the page of the releases, and nothing is downloaded', label === 'Download' && opened.join() === RELEASE_PAGE && asked.every((at) => at === '/latest-mac.yml'),
      { label, opened, asked })
    await page.keyboard.press('Escape')
  } finally {
    feed.close()
  }
}

// 처음 여는 화면 - 빈 자리에서 한 번만 선다. 이 확인은 에이전트에 로그인하지 않으므로 건너뛴다
async function firstRun(ctx) {
  const { page, t } = ctx
  const window = page.getByTestId('first-run-window')
  await window.waitFor({ timeout: 20_000 })
  await page.getByTestId('first-run-agents').waitFor({ timeout: 20_000 }).catch(() => {})
  await delay(1500)
  await bothThemes(ctx, 'first-run')
  await screen(ctx, 'first-run')
  await page.getByTestId('first-run-actions').getByRole('button').first().click()
  await window.waitFor({ state: 'detached', timeout: 15_000 })
  t.check('an empty home starts with the first-run screen, and it can be skipped', true)
}

// 앱을 여는 링크 - macOS 는 실행 인자가 아니라 사건으로 준다. 시험판은 `nabla-pair:` 를 맡지 않으므로(`src/pair-link.js`) 이 앱을 대어 연다
async function pairingLink(ctx) {
  const { page, t } = ctx
  const opened = await run('/usr/bin/open', ['-a', ctx.at.app, `nabla-pair://relay/v1/dev_${'a'.repeat(26)}/AAAAAAAA`])
  await page.getByTestId('connect-pairing').waitFor({ timeout: 15_000 }).catch((err) => { throw new Error(`${err.message.split('\n')[0]} ${JSON.stringify(failure(opened))}`) })
  await delay(1000)
  await shot(ctx, 'pairing-link')
  t.check('a pairing link opens its screen in the running app', true)
}

/** 엔진의 설정에 가짜 에이전트를 하나 적는다. 맥에서는 이름만 준다 - 로그인 셸의 PATH 가 엔진까지 가야 찾는다 */
function addAgent(ctx) {
  const scenario = path.join(ctx.work, 'agent.json')
  ctx.written = path.join(ctx.work, 'from-the-agent.txt')
  fs.writeFileSync(scenario, JSON.stringify({
    log: path.join(ctx.out, 'agent.jsonl'),
    turns: [
      [{ think: 'Looking at what is asked.' }, { tool: { toolCallId: 'write-1', title: 'Write from-the-agent.txt', kind: 'edit', status: 'in_progress' } },
        { write: { path: ctx.written, text: 'written by the smoke agent\n' } }, { tool_update: { toolCallId: 'write-1', status: 'completed' } }, { say: ANSWER }],
      [{ say: 'Working on it.' }, { sleep: 300 }],
    ],
  }))
  const command = [ctx.at.python, '-X', 'utf8', '-B', '-u', path.join(REPO, 'tests', '_acp_agent.py'), scenario]
  if (MAC) fs.writeFileSync(path.join(ctx.loginBin, AGENT), `#!/bin/sh\nexec ${command.map((part) => `'${part}'`).join(' ')}\n`, { mode: 0o755 })
  const file = path.join(ctx.places.engine, 'userdata', 'settings.json')
  const settings = fs.existsSync(file) ? readJson(file) : {}
  const config = { source: 'local', commandPath: MAC ? AGENT : command[0], commandArgs: MAC ? [] : command.slice(1) }
  settings.providerInstances = { ...settings.providerInstances, smoke_agent: { driver: 'acpRegistry', displayName: 'Smoke agent', enabled: true, config } }
  fs.writeFileSync(file, JSON.stringify(settings, null, 2))
}

// 쓸 에이전트가 화면에 닿기 전의 Enter 는 글을 남긴 채 지나간다 - 사람처럼 글이 떠날 때까지 다시 누른다
async function send({ page }, text) {
  const editor = page.locator('[data-nabla-runtime]').getByTestId('composer-editor').first()
  await editor.click()
  await page.keyboard.insertText(text)
  await waitFor('the message to leave the composer', async () => {
    await page.keyboard.press('Enter')
    await delay(500)
    return !(await editor.innerText()).includes(text)
  }, { timeoutMs: 40_000, everyMs: 1000 })
}

async function turn(ctx) {
  const { t, page } = ctx
  // 더한 에이전트는 사람이 `Use in Chat` 을 켜야 Chat 에 선다
  const on = await windowApi(page, '/api/engine/engines/smoke_agent', { method: 'PUT', body: { enabled: true } })
  if (on.status !== 200) throw new Error(`PUT /api/engine/engines/smoke_agent -> ${on.status} ${JSON.stringify(on.json)}`)
  let seen = null
  await waitFor('the fake agent to be ready', async () => {
    const { json } = await windowApi(page, '/api/engine/engines')
    seen = json?.engines?.find((engine) => engine.instanceId === 'smoke_agent')?.instance ?? null
    return seen?.enabled && seen.status === 'ready'
  }, { timeoutMs: 40_000 }).catch((err) => { throw new Error(`${err.message} ${JSON.stringify(seen)}`) })
  t.check(MAC ? "the engine found the fake agent by its name, on the login shell's PATH" : 'the engine found the fake agent', true)
  const started = Date.now()
  await send(ctx, 'Write a file and tell me when it is done.')
  await page.locator('[data-nabla-runtime]').getByText(ANSWER, { exact: false }).first().waitFor({ timeout: 40_000 })
  t.number('turn.answerMs', Date.now() - started)
  t.check('one turn with the fake agent: it wrote its file and Chat shows its answer', fs.readFileSync(ctx.written, 'utf8').trim() === 'written by the smoke agent')
  await delay(1500)
  await bothThemes(ctx, 'turn')
  await screen(ctx, 'turn')
}

// 도는 차례가 있으면 끝내기는 먼저 묻는다. 확인 창은 운영체제의 것이라 누르지 못한다 - 창을 띄우는 함수만 바꿔 물음과 답을 잰다
async function quitWhileWorking(ctx) {
  const { t, running, page } = ctx
  await send(ctx, 'Keep working.')
  await page.locator('[data-nabla-runtime]').getByText('Working on it.', { exact: false }).first().waitFor({ timeout: 40_000 })
  await running.evaluate(({ dialog }) => {
    globalThis.smokeAsked = []
    dialog.showMessageBox = async (...args) => { globalThis.smokeAsked.push(args.at(-1)); return { response: 1 } }
  })
  await running.evaluate(({ app }) => app.quit()).catch(() => {})
  const asked = await waitFor('the question before quitting', () => running.evaluate(() => globalThis.smokeAsked[0] ?? null), { timeoutMs: 20_000, everyMs: 200 })
  t.check('quitting while an agent works asks first, and Cancel keeps the app', asked.buttons.join() === 'Stop and quit,Cancel' && (await windowApi(page, '/health')).status === 200, asked)
  await running.evaluate(({ dialog }) => { dialog.showMessageBox = async () => ({ response: 0 }) })
}

function ownerOnly({ t, places }) {
  if (!MAC) return
  const folders = [places.base, ...fs.readdirSync(places.base).map((name) => path.join(places.base, name)), places.logs].filter((dir) => fs.statSync(dir).isDirectory())
  const loose = folders.filter((dir) => (fs.statSync(dir).mode & 0o777) !== 0o700).map((dir) => `${dir} ${(fs.statSync(dir).mode & 0o777).toString(8)}`)
  t.check(`only this person can open the ${folders.length} folders of the app`, folders.length >= 7 && !loose.length, loose)
  t.note(`folders: ${folders.map((dir) => dir.replace(os.homedir(), '~')).join(', ')}`)
}

async function loopbackOnly({ t }, pids) {
  if (!MAC) return
  const { out } = await run('/usr/sbin/lsof', ['-nP', '-iTCP', '-sTCP:LISTEN', '-a', '-p', pids.join(',')])
  const heard = out.split('\n').slice(1).filter(Boolean).map((line) => line.trim().split(/\s+/)).map((cells) => `${cells[0]} ${cells[8]}`)
  t.check('every port of the app listens on this Mac only', heard.length > 1 && heard.every((entry) => /(?:127\.0\.0\.1|\[::1\]):\d+$/.test(entry)), heard)
}

async function application(ctx) {
  const { t } = ctx
  // 처음 켜기 - 빈 자리
  const first = await open(ctx, 'first')
  await step(ctx, 'the first-run screen', firstRun)
  const ready = await chatReady(first.chat, { timeoutMs: 30_000 })
  t.check('Chat is ready, signed in, in the app document', ready.composer && ready.signedIn && !ready.tokenInAddress && await chatFrames(ctx.page) === 0, ready)
  await bothThemes(ctx, 'chat')
  await step(ctx, 'the sign-in screen', signIn)
  await step(ctx, 'the menu bar', menuBar)
  await step(ctx, 'a terminal', terminal)
  await step(ctx, 'a web tab', webTab)
  const alive = await processes(ctx)
  t.number('first.processes', alive.map((line) => line.replaceAll(ctx.at.app, '<app>').replaceAll(ctx.places.base, '<data>').slice(0, 160)))
  await t.soft('the ports', () => loopbackOnly(ctx, alive.map((line) => line.split(/\s+/)[0])))
  await t.soft('the folders', () => ownerOnly(ctx))
  if (MAC) {
    await step(ctx, 'a new version', newVersion)
    await step(ctx, 'a pairing link', pairingLink)
    await step(ctx, 'closing the window', closeWindow)
  }
  await quit(ctx, 'first')

  // 다시 켜기 - 같은 자리, 가짜 에이전트와 한 차례
  addAgent(ctx)
  await open(ctx, 'second')
  t.check('the first-run screen does not come back', await ctx.page.getByTestId('first-run-window').count() === 0)
  await step(ctx, 'one turn with the fake agent', turn)
  await step(ctx, 'quitting while an agent works', quitWhileWorking)
  await quit(ctx, 'second')

  const signIns = providerSignIns(ctx.places.engine)
  t.check('no agent was signed in', !signIns.length, signIns)
  const logs = [ctx.places.base, ctx.places.logs].map((place) => scanLogs(place))
  t.check('no log holds a credential', logs.every((scan) => !scan.findings.length), logs.flatMap((scan) => scan.findings).slice(0, 10))
  if (MAC) {
    const seal = await sealHolds(ctx.at.app)
    t.check('running the app did not break its seal', seal.ok, failure(seal))
    await t.soft('opening the app the way a person does', () => plainOpen(ctx))
  }
}

// 빨간 단추와 Cmd+W 는 창만 닫는다. 일은 그대로 돌고, Dock 의 아이콘을 누르면 같은 창이 돌아온다
async function closeWindow(ctx) {
  const { t, running } = ctx
  const visible = () => running.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows().map((win) => win.isVisible()))
  await running.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].close())
  await delay(1500)
  const health = await fetch(`${ctx.origin}/health`, { signal: AbortSignal.timeout(5000) }).then((res) => res.ok, () => false)
  t.check('closing the window keeps the app and its work', (await visible()).join() === 'false' && health, { visible: await visible(), health })
  const reopened = await run('/usr/bin/open', [ctx.at.app])
  const back = await waitFor('the window to come back', async () => (await visible()).join() === 'true', { timeoutMs: 10_000, everyMs: 200 }).catch(() => false)
  t.check('opening the app again shows the same window', back === true, failure(reopened))
  if (!back) await running.evaluate(({ app }) => app.emit('activate', {}, false))
}

// 드라이버 없이 Finder 처럼 연다. mock 은 앞의 실행이 셸의 폴더에 적어 둔 것이 잇는다
async function plainOpen(ctx) {
  const { t } = ctx
  const started = Date.now()
  const opened = await run('/usr/bin/open', [ctx.at.app])
  await waitFor('the app to answer', () => fetch(`http://127.0.0.1:${FLAVOR.port}/health`, { signal: AbortSignal.timeout(2000) }).then((res) => res.ok), { timeoutMs: 60_000, everyMs: 200 })
    .catch((err) => { throw new Error(`${err.message} ${JSON.stringify(failure(opened))}`) })
  t.number('plain.backendMs', Date.now() - started)
  await delay(6000)
  await screen(ctx, 'opened-from-finder')
  const shell = (await processes(ctx)).find((line) => line.includes(ctx.at.exe) && !line.includes('--type='))
  t.check('the app opens the way a person opens it', Boolean(shell), await processes(ctx))
  if (!shell) return
  // Dock 의 Quit 과 로그아웃이 보내는 사건으로 끝낸다
  const asked = await script(`tell application "${ctx.at.app}" to quit`)
  if (!asked.ok) {
    t.note(`the quit event could not be sent: ${JSON.stringify(failure(asked))}`)
    process.kill(Number(shell.split(/\s+/)[0]), 'SIGTERM')
  }
  await nothingLeft(ctx, asked.ok ? 'quit from the Dock' : 'opened from Finder')
}

// ── gate ──────────────────────────────────────────────────────────────────────
async function gate(ctx) {
  const copy = path.join(ctx.work, 'downloaded')
  await run('/usr/bin/ditto', ['-x', '-k', ctx.zip, copy], { timeoutMs: 120_000 })
  const app = path.join(copy, `${FLAVOR.productName}.app`)
  if (/disabled/.test((await run('/usr/sbin/spctl', ['--status'])).out)) ctx.t.note(`Gatekeeper was off: ${JSON.stringify(failure(await run('/usr/bin/sudo', ['-n', '/usr/sbin/spctl', '--global-enable'])))}`)
  const mark = `0083;${Math.floor(Date.now() / 1000).toString(16)};Safari;${crypto.randomUUID().toUpperCase()}`
  await run('/usr/bin/xattr', ['-r', '-w', 'com.apple.quarantine', mark, app], { timeoutMs: 60_000 })
  const opened = await run('/usr/bin/open', [app], { timeoutMs: 20_000 })
  await delay(8000)
  await screen(ctx, 'gatekeeper')
  const { out } = await run('/bin/ps', ['-axo', 'command='])
  ctx.t.note(`opening the downloaded app: ${JSON.stringify({ ...failure(opened), runs: out.includes(`${app}/Contents/MacOS/`) })}`)

  // 그래도 열려는 사람이 지나는 화면들 - `System Settings › Privacy & Security › Open Anyway`. 다음 창의 비밀번호에서 멈춘다. 재는 것이 아니라 안내에 실을 그림이라, 누르지 못하면 적고 끝낸다
  const press = async (name, place, key) => {
    const { ok, out: answer, err } = await script(`tell application "System Events" to tell process "${place}"
      set everything to entire contents of window 1
      set found to ""
      set trouble to ""
      repeat with spot in everything
        try
          set thing to contents of spot
          if role of thing is "AXButton" then
            set called to ""
            try
              set called to name of thing as text
            end try
            try
              set called to called & "/" & (description of thing as text)
            end try
            if called contains "${name}" then
              click thing
              return "pressed " & called
            end if
            set found to found & called & ", "
          end if
        on error what
          set trouble to what
        end try
      end repeat
      return "of " & (count of everything) & " things, buttons: " & found & trouble
    end tell`, 60_000)
    ctx.t.note(`${place} › ${name}: ${ok ? last(answer, 400) : last(err, 300)}`)
    if (key && !answer.startsWith('pressed')) ctx.t.note(`${place} › key ${key}: ${JSON.stringify(failure(await script(`tell application "System Events" to key code ${key}`)))}`)
    await delay(4000)
  }
  await press('Done', 'CoreServicesUIAgent', 53)          // 53 은 Esc
  await run('/usr/bin/open', ['x-apple.systempreferences:com.apple.settings.PrivacySecurity.extension?Security'])
  await delay(6000)
  await screen(ctx, 'privacy-and-security')
  await press('Open Anyway', 'System Settings')
  await screen(ctx, 'open-anyway')
  await press('Open Anyway', 'CoreServicesUIAgent')
  await screen(ctx, 'after-open-anyway')
}

// ── 차례 ──────────────────────────────────────────────────────────────────────
async function main() {
  const args = parseArgs(process.argv.slice(2), { only: MAC ? PARTS.join() : 'app' }, ['zip', 'unpacked', 'driver', 'out', 'only'])
  const only = args.only.split(',')
  if (!args.out || !args.driver || only.some((part) => !PARTS.includes(part)) || Boolean(args.zip) !== MAC || (!MAC && only.join() !== 'app')) throw new Error('see the head of this file for how to call it')
  if (MAC && process.env.GITHUB_ACTIONS !== 'true') throw new Error('this writes into the home folder and opens ports as another user: it runs only on a disposable runner')
  const out = path.resolve(args.out)
  fs.mkdirSync(out, { recursive: true })
  const t = createReport('mac-smoke')
  const work = fs.realpathSync(fs.mkdtempSync(path.join(MAC ? process.env.RUNNER_TEMP : out, 'nabla-')))
  const ctx = { t, out, work, shots: [], zip: args.zip && path.resolve(args.zip) }
  ctx.electron = createRequire(import.meta.url)(path.join(path.resolve(args.driver), 'node_modules', 'playwright-core'))._electron
  if (MAC) {
    const unzipped = await run('/usr/bin/ditto', ['-x', '-k', ctx.zip, path.join(work, 'app')], { timeoutMs: 120_000 })
    t.must('macOS unpacks the zip', unzipped.ok, failure(unzipped))
    t.number('unpackMs', unzipped.ms)
    ctx.at = layoutOf(path.join(work, 'app', `${FLAVOR.productName}.app`))
    ctx.env = finderEnv()
    const base = path.join(os.homedir(), 'Library', 'Application Support', FLAVOR.dataFolder)
    ctx.places = { base, engine: path.join(base, 'engine'), logs: path.join(os.homedir(), 'Library', 'Logs', FLAVOR.dataFolder) }
    ctx.loginBin = path.join(work, 'login-bin')
    fs.mkdirSync(ctx.loginBin)
    for (const name of ['.zprofile', '.bash_profile']) fs.appendFileSync(path.join(os.homedir(), name), `\nexport PATH="$PATH:${ctx.loginBin}"\n`)
    t.note(`macOS ${(await run('/usr/bin/sw_vers', ['-productVersion'])).out.trim()} ${os.arch()}, ${os.cpus().length} cores, ${Math.round(os.totalmem() / 2 ** 30)} GB`)
    await t.soft('the display', async () => t.note(`display: ${JSON.stringify(await piece(ctx, 'display'))}`))
  } else {
    ctx.at = layoutOf(path.resolve(args.unpacked))
    const home = path.join(work, 'home')
    const L = prepareHome(home, { fresh: true })
    ctx.env = scratchEnv(process.env, home)
    const base = path.join(L.local, FLAVOR.dataFolder)
    ctx.places = { base, engine: path.join(base, 'engine'), logs: path.join(base, 'data', 'logs') }
  }
  const parts = { shipped, pieces, door, app: application, gate }
  for (const part of PARTS.filter((name) => only.includes(name))) {
    const started = Date.now()
    t.say(`── ${part}`)
    await t.soft(part, () => parts[part](ctx))
    if (ctx.running) {
      if (ctx.page) await shot(ctx, `${part}-where-it-stopped`)
      const pid = ctx.running.process().pid
      await Promise.race([ctx.running.close().catch(() => {}), delay(20_000)])
      try { process.kill(pid, 'SIGKILL') } catch { /* 이미 끝났다 */ }
      ctx.running = null
    }
    t.number(`${part}.seconds`, Math.round((Date.now() - started) / 1000))
  }
  for (const name of ['desktop.log', 'backend.log', 'engine.log']) {
    const file = path.join(ctx.places.logs, name)
    if (fs.existsSync(file)) fs.copyFileSync(file, path.join(out, name))
  }
  const failed = t.report.checks.filter((check) => !check.ok)
  t.report.ok = !failed.length
  t.report.ended = new Date().toISOString()
  fs.writeFileSync(path.join(out, 'report.json'), JSON.stringify(t.report, null, 2) + '\n')
  console.log(`\n${t.report.checks.length - failed.length} of ${t.report.checks.length} checks passed`)
  for (const { name, detail } of failed) console.log(`  FAIL ${name}${detail === undefined ? '' : ` ${JSON.stringify(detail).slice(0, 600)}`}`)
  process.exit(failed.length ? 1 : 0)
}

main().catch((err) => {
  console.error(err.stack || err.message || err)
  process.exit(1)
})
