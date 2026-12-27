// 업데이트 스모크(D148 · D489 · D659) — 시험 정체성 앱의 업데이트를 사람 대신 누른다. 시험판 N 을 Playwright 의 `_electron` 으로 띄우고(mock 백엔드),
// 로컬 피드(47219)가 내는 N+1 을 레일의 업데이트 항목을 열면 나오는 카드의 `Update and restart` 로 지난다. 길이 둘이다.
//
// 스크래치(기본, WS14 채팅 엔진 데스크톱 설계 §13 「업데이트 스모크」 — D659). 설치하지 않는다. 엔진 스모크(`engine-smoke.mjs`)와 같은 스크래치 홈 하나에
// N 의 `win-unpacked` 를 NSIS 의 사용자 설치 자리처럼 `<홈>\Local\Programs\<name>` 에 놓고, NSIS 가 남기는 것(업데이터 캐시의 `installer.exe`)을 두고,
// 스크래치 env(USERPROFILE · LOCALAPPDATA · APPDATA · TEMP · 시험 손잡이 `NABLA_DESKTOP_TEST_ROOT` 와 벤더 CLI 의 홈)로 띄운다. 업데이터는 진짜로 확인 ·
// 차등 다운로드 · 검증 · 두 단계 설치(백엔드 멈춤 → 엔진이 사라지기를 기다림 → 넘김)를 돌고, 넘기는 마지막 한 걸음(electron-updater 가 설치 프로그램을
// 띄우는 `spawnLog`)만 스모크가 주 프로세스에서 가로채 그 실행 파일과 인자를 적는다 — 진짜 NSIS 는 이 사용자의 레지스트리 · 바로 가기에 시험 정체성을 쓰고
// 이름이 `<productName>.exe` 인 이 사용자의 프로세스를 끝낸다. 그다음 NSIS 의 갱신 설치처럼 옛 판의 파일을 지우고(제거 프로그램처럼 1초 간격으로 다섯
// 번까지 — 그래도 잠긴 파일이 있으면 설치가 멈춘다) N+1 을 풀고, 새 설치 파일을 캐시에 두고, N+1 을 `--updated` 로 띄운다(NSIS 의 StartApp 과 같은 인자).
//   · 잰다 — 차등 다운로드의 크기(업데이터 자신의 기록 줄과 두 블록 지도로 미리 셈한 값), 엔진 층이 그대로인가(핀이 같으면 파일마다 같은 바이트라 받지 않는다),
//     넘김 직후 잠긴 파일(특히 `resources\engine\node\node.exe` · node-pty 의 DLL), N+1 이 같은 데이터 뿌리 · 같은 엔진 홈 · 같은 엔진 포트로 뜨고 엔진의
//     DB 를 이어 쓰며 홈의 표지가 새 판을 적는가, 저장한 스쿼드가 그대로인가, 실행 중 명령줄 · 포트 · 실제 자리의 판정(엔진 스모크와 같다).
//   · `--cache warm`(기본)은 한 번 업데이트를 지난 설치처럼 업데이터 캐시에 N 의 블록 지도(`current.blockmap`)도 둔다. `--cache fresh` 는 NSIS 가 막
//     깐 설치처럼 `installer.exe` 만 둔다 — 판이 없는 설치 파일 이름이라 옛 블록 지도 주소가 새 것과 같아져 첫 업데이트의 차등이 전체 다운로드로 되돌아가는지 본다.
//   · `--engine same|changed` 는 두 판의 엔진 층이 같아야 하는지 · 달라야 하는지 단언한다(핀이 같은 판 · 핀을 올린 판).
//
//   node scripts/update-smoke.mjs --home <스크래치 홈> --n <N 의 release 폴더> --next <N+1 의 release 폴더> [--cache warm|fresh] [--engine same|changed]
//                                 [--fresh] [--report <json>]
//   node scripts/update-smoke.mjs --home <스크래치 홈> --build [N,N+1] [--work <폴더>] [...]   # 둘을 HEAD 로 지금 굽는다(기본 0.3.0,0.3.1 - 같은 핀)
//
// release 폴더는 electron-builder 의 출력(`desktop/release/test`) 그대로다 — 설치 파일 · `.blockmap` · `latest.yml` · `win-unpacked`. 다음 굽기가 그 폴더를
// 덮으므로 판마다 따로 베껴 둔다. 핀을 올린 판은 그 핀을 커밋한 트리에서 굽는다(`build.mjs` 는 셸 · 핀 파일에 커밋하지 않은 변경이 있으면 굽지 않는다).
//
// 설치(`--install`, D489 의 옛 길). 시험판 N 을 이 사용자 프로필에 조용히 설치하고(`/S`) 진짜 설치 프로그램이 N+1 을 깐다. 시험 정체성의 실제 자리
// (설치 폴더 `%LOCALAPPDATA%\Programs\<name>`, 데이터 폴더 `%LOCALAPPDATA%\<dataFolder>`, userData `%APPDATA%\<productName>`, 업데이터 캐시
// `%LOCALAPPDATA%\<name>-updater`)와 레지스트리 · 바로 가기를 쓰고, 설치 프로그램은 이 사용자의 `<productName>.exe` 를 끝낸다 — 시험판을 깔아도 되는
// 기계에서 사람이 고를 때만 쓴다. 하나라도 이미 있으면 `--fresh` 없이는 멈추고, `--keep` 이 없으면 끝에 N+1 을 제거한다(데이터 폴더는 남는다).
//   · 기본 - 레일의 `Update available` 항목이 Menu 를 열지 않아도 서고, 항목을 연 것만으로는(카드가 섰을 뿐) 아무것도 받지 않으며, 카드의 단추를 한 번 누르면 받고(피드를 천천히 내보내
//     카드에 진행률이 선다) 이어서 재시작해 N+1 이 같은 뿌리로 뜬다. 도는 일이 없는 앱의 누름 둘(항목 → 단추)이다.
//   · `--with-run` - mock run 하나를 걸어 둔 채 간다. 누르면 받은 뒤 설치가 보류되고(앱 · run 은 그대로, 카드는 `Review and restart`) 업데이트
//     창이 그 run 을 보인다. `Later` 에서는 run 이 그대로 돌고, `Stop and update` 를 누르면 셸이 run 을 멈추고 백엔드를 끝낸 뒤 설치 프로그램에 넘긴다.
//   N+1 은 디버그 연결 없이 뜨므로 `/health` 로 판 · 뿌리를 보고, 사용자 파일(저장한 스쿼드 · .env)의 해시가 그대로인지(`--with-run` 은 그 run 이
//   stopped · mock_run 인지도) 단언한 뒤 앱을 닫는다.
//   node scripts/update-smoke.mjs --install --installer <N 설치 파일> --feed <N+1 의 latest.yml · 설치 파일이 든 폴더> [--with-run] [--fresh] [--keep]
//   node scripts/update-smoke.mjs --install --build [N,N+1] [--with-run] [--fresh] [--keep]
//
// 판은 스모크가 `build.mjs --version` 으로 스테이징 사본에만 박는다 - 작업 트리의 `desktop/package.json` 판은 건드리지 않는다. 하나라도 어긋나면 앱을 끄고
// 1 로 끝난다. Playwright 는 프런트의 node_modules 에서 빌린다(`frontend/` 에서 npm install 이 돼 있어야 한다).
import { spawn, spawnSync } from 'node:child_process'
import crypto from 'node:crypto'
import fs from 'node:fs'
import { createRequire } from 'node:module'
import os from 'node:os'
import path from 'node:path'

import {
  appLayout, blockmapPlan, closeApp, commandLineFindings, createReport, delay as pause, differentialLog, dismissOnboarding, electronDriver, endLeftovers,
  chatReady, homeProblem, insidePath, isOurs, launchApp, leftovers, nativeChat, netstatRows, parseBlockmap, placeStamps, portFindings, preflightProblems,
  prepareHome, providerSignIns, realPlaces, runSnapshot, scanLogs, scratchEnv, shot, sweepAtEnd, waitEngineRunning, windowApi,
} from './engine-smoke.mjs'
import { DESKTOP, REPO, parseArgs, readJson, run, sha256File } from './lib.mjs'

const require = createRequire(import.meta.url)
const FLAVORS = readJson(path.join(DESKTOP, 'flavors.json'))
const FLAVOR = FLAVORS.test
const TASKLIST = path.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'tasklist.exe')
const LOCAL = process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local')
const ROAMING = process.env.APPDATA || path.join(os.homedir(), 'AppData', 'Roaming')
const PLACES = {
  install: path.join(LOCAL, 'Programs', FLAVOR.name),
  data: path.join(LOCAL, FLAVOR.dataFolder),
  userData: path.join(ROAMING, FLAVOR.productName),
  updaterCache: path.join(LOCAL, `${FLAVOR.name}-updater`),
}
const EXE = path.join(PLACES.install, `${FLAVOR.productName}.exe`)
const UNINSTALLER = path.join(PLACES.install, `Uninstall ${FLAVOR.productName}.exe`)
const ROOT = path.join(PLACES.data, 'data')
const FEED_PORT = new URL(FLAVOR.publish.url).port
const ARTIFACT = FLAVOR.artifactName.replace('${ext}', 'exe')
const TASKKILL = path.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'taskkill.exe')
const DEFAULT_VERSIONS = '0.3.0,0.3.1'        // `--build` 만 주면 이 짝을 굽는다 - 판은 스테이징 사본에만 박힌다
// 피드의 속도(KB/s) - 루프백이면 140MB 가 1초대에 끝나 카드의 진행률을 볼 수 없다. 10초 남짓이면 진행률이 여러 번 바뀐다
const FEED_RATE_KB = 12288
// 사람 데이터로 남길 스쿼드 — 씨앗은 스쿼드를 싣지 않으므로 여기서 짓는다. 모델은 씨앗의 models.json 에 있는 내장 행 `claude-code` 다
// (새 설치는 로스터가 비어 agent_ref 를 쓰지 않는다). 업데이트를 건너 지문이 그대로인지만 보고 실행하지 않는다
const SMOKE_SQUAD = {
  meta: { id: 'update-smoke-squad', name: 'Update smoke squad', version: 1, status: 'draft' },
  graph: {
    nodes: [{ id: 'answer', role: { title: 'Answer' }, model: { id: 'claude-code' }, role_prompt: '받은 질문에 짧게 답하라.', output_contract: 'prose' }],
    edges: [],
    final_output: 'answer',
  },
  policy: {},
}

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms))
const say = (...a) => console.log('[smoke]', ...a)

function fail(message) {
  throw new Error(message)
}

function check(ok, message) {
  if (!ok) fail(message)
  say('ok', message)
}

async function waitFor(what, fn, { timeoutMs, everyMs = 500 }) {
  const deadline = Date.now() + timeoutMs
  let last = null
  while (Date.now() < deadline) {
    try {
      const value = await fn()
      if (value) return value
    } catch (err) {
      last = err
    }
    await delay(everyMs)
  }
  fail(`timed out after ${timeoutMs / 1000}s waiting for ${what}${last ? ` (${last.message})` : ''}`)
}

// 상한은 넉넉히 — 새 설치의 첫 몇 분은 모델 목록이 이 기계의 CLI 로그인 확인을 돌고, 키 저장은 그 캐시를 비워 다시 돈다(30초 가까이
// 걸린 적이 있다)
async function api(origin, route, { method = 'GET', body, timeoutMs = 120_000 } = {}) {
  const res = await fetch(origin + route, {
    method,
    headers: { Authorization: 'Bearer ' + fs.readFileSync(path.join(ROOT, 'config', 'api-token'), 'utf8').trim(),
      ...(body ? { 'content-type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(timeoutMs),
  })
  const text = await res.text()
  const json = text ? JSON.parse(text) : null
  if (!res.ok) fail(`${method} ${route} → ${res.status} ${text.slice(0, 300)}`)
  return json
}

const health = (origin) => fetch(origin + '/health', { signal: AbortSignal.timeout(3000) }).then((r) => (r.ok ? r.json() : null))

function samePath(a, b) {
  return path.resolve(a).toLowerCase() === path.resolve(b).toLowerCase()
}

// 사람 데이터의 지문 — 저장한 스쿼드(뿌리 structures/ 바로 아래)과 .env
function userFiles() {
  const out = {}
  const squads = path.join(ROOT, 'structures')
  for (const name of fs.existsSync(squads) ? fs.readdirSync(squads) : []) {
    const file = path.join(squads, name)
    if (name.endsWith('.json') && fs.statSync(file).isFile()) out[`structures/${name}`] = sha256File(file)
  }
  const env = path.join(ROOT, '.env')
  if (fs.existsSync(env)) out['.env'] = sha256File(env)
  return out
}

function buildPair(versions, work) {
  const [n, next] = String(versions).split(',')
  if (!n || !next) fail(`--build takes two versions: N,N+1 (for example ${DEFAULT_VERSIONS}), or none for that pair`)
  const release = path.join(DESKTOP, 'release', 'test')
  const out = { installer: path.join(work, 'n', ARTIFACT), feed: path.join(work, 'feed') }
  for (const [version, dest, all] of [[n, path.join(work, 'n'), false], [next, out.feed, true]]) {
    run(process.execPath, [path.join(DESKTOP, 'scripts', 'build.mjs'), '--flavor', 'test', '--version', version])
    fs.mkdirSync(dest, { recursive: true })
    for (const name of all ? [ARTIFACT, `${ARTIFACT}.blockmap`, 'latest.yml'] : [ARTIFACT]) {
      fs.copyFileSync(path.join(release, name), path.join(dest, name))
    }
  }
  return out
}

function feedVersion(feed) {
  const yml = fs.readFileSync(path.join(feed, 'latest.yml'), 'utf8')
  const m = /^version:\s*(\S+)\s*$/m.exec(yml)
  if (!m) fail(`no version in ${path.join(feed, 'latest.yml')}`)
  return m[1].replace(/^['"]|['"]$/g, '')
}

// 지우기는 lstat 으로 직접 걷는다 — 링크 · 정션은 링크만 끊고(대상이 그대로인지 확인한다) 폴더는 비운 뒤 지운다. 시험 데이터 폴더의
// `.cli-home` 안 링크는 홈의 실제 자격증명을 가리킨다(개발 가이드). 재귀 삭제(rmSync)에 맡기지 않는 까닭: 런타임에 따라 정션을 따라간
// 보고가 있다(Electron 안의 Node). 그 사이 사라진 항목(제거 프로그램이 아직 지우는 중)은 건너뛴다.
function removeTree(place) {
  let st
  try {
    st = fs.lstatSync(place)
  } catch (err) {
    if (err.code === 'ENOENT') return
    throw err
  }
  if (st.isSymbolicLink()) {
    const target = path.resolve(path.dirname(place), fs.readlinkSync(place))
    const existed = fs.existsSync(target)
    fs.unlinkSync(place)
    if (existed && !fs.existsSync(target)) fail(`unlinking ${place} removed its target ${target}`)
    say('unlinked', place)
    return
  }
  if (st.isDirectory()) {
    for (const name of fs.readdirSync(place)) removeTree(path.join(place, name))
    fs.rmdirSync(place, { maxRetries: 5, retryDelay: 500 })
    return
  }
  fs.unlinkSync(place)
}

function testAppProcesses() {
  const out = spawnSync(TASKLIST, ['/FI', `IMAGENAME eq ${FLAVOR.productName}.exe`, '/FO', 'CSV', '/NH'], { encoding: 'utf8' }).stdout || ''
  return out.split(/\r?\n/).filter((line) => line.startsWith('"'))
}

async function nobodyServes(origin) {
  return !(await health(origin).catch(() => null))
}

// 지울 자리가 시험 정체성의 것인지 — 이름이 비거나 바뀌면 `%LOCALAPPDATA%` 자체나 실제 설치를 지울 수 있다. 이름마다 `test` 가 낱말로
// 들고(`Latest` · `pytest` 는 아니다) 릴리스 정체성 · 개발 실행의 이름과 달라야 한다.
function guardPlaces() {
  const release = FLAVORS.release || {}
  const others = new Set([release.name, release.dataFolder, release.productName, 'Nabla Dev'].filter(Boolean).map((v) => v.toLowerCase()))
  for (const value of [FLAVOR.name, FLAVOR.dataFolder, FLAVOR.productName]) {
    if (typeof value !== 'string' || !/\btest\b/i.test(value) || others.has(value.toLowerCase())) {
      fail(`flavors.json test identity looks wrong: ${JSON.stringify(value)}`)
    }
  }
  for (const place of Object.values(PLACES)) {
    const parent = path.dirname(place)
    if (![LOCAL, ROAMING, path.join(LOCAL, 'Programs')].some((p) => samePath(p, parent))) fail(`refusing to touch ${place}`)
  }
}

async function freshen(fresh) {
  guardPlaces()
  const present = Object.entries(PLACES).filter(([, p]) => fs.existsSync(p))
  if (!present.length) return
  if (!fresh) {
    fail(`test install or test data already exists — rerun with --fresh to remove it:\n${present.map(([k, p]) => `  ${k}: ${p}`).join('\n')}`)
  }
  // 떠 있는 시험 앱은 고정 포트만으로 보지 않는다 — 대체 포트에 떴거나 백엔드가 답하지 않을 수 있다
  // 포트가 비었는데 프로세스가 남았으면 앞 스모크가 막 끝나 껍데기와 보조 프로세스가 정리되는 중일 수 있다(두 갈래를 연달아 돌릴 때) -
  // 죽이지 않고 잠깐 기다린다. 그래도 남으면 아래에서 멈춘다.
  if (await nobodyServes(`http://127.0.0.1:${FLAVOR.port}`)) {
    for (let i = 0; i < 40 && testAppProcesses().length; i++) await delay(500)
  }
  if (!(await nobodyServes(`http://127.0.0.1:${FLAVOR.port}`)) || testAppProcesses().length) fail('a test app is running — close it first')
  if (fs.existsSync(UNINSTALLER)) {
    say('uninstalling the earlier test install')
    spawnSync(UNINSTALLER, ['/S'], { stdio: 'inherit' })
    // NSIS 제거 프로그램은 자기를 임시 폴더로 옮겨 돌고 곧바로 돌아온다 — 실행 파일이 아니라 설치 폴더가 사라질 때까지 기다린다
    try {
      await waitFor('the uninstaller to finish', () => !fs.existsSync(PLACES.install), { timeoutMs: 120_000 })
    } catch {
      say('the install folder is still there after the uninstaller; removing what is left')
    }
  }
  for (const [name, place] of present) {
    if (name === 'install' && !fs.existsSync(place)) continue
    say('removing', place)
    removeTree(place)
  }
}

function startFeed(dir) {
  const child = spawn(process.execPath, [path.join(DESKTOP, 'scripts', 'local-feed.mjs'), '--dir', dir, '--port', FEED_PORT, '--rate', String(FEED_RATE_KB)],
    { stdio: ['ignore', 'pipe', 'pipe'] })
  child.stdout.on('data', (d) => process.stdout.write(`[feed] ${d}`))
  child.stderr.on('data', (d) => process.stderr.write(`[feed] ${d}`))
  return child
}

// 셸 환경을 물려주되 개발 셸의 NABLA_* 는 뺀다(설치본이 개발 뿌리를 보지 않게) — 시험 손잡이만 얹는다
function appEnv() {
  const env = {}
  for (const [k, v] of Object.entries(process.env)) {
    if (!k.toUpperCase().startsWith('NABLA_') && k.toUpperCase() !== 'ELECTRON_RUN_AS_NODE') env[k] = v
  }
  return { ...env, NABLA_DESKTOP_TEST_MOCK: '1', NABLA_DESKTOP_TEST_MOCK_DELAY: '300' }
}

async function closeInstalledApp(origin) {
  spawnSync(TASKKILL, ['/IM', `${FLAVOR.productName}.exe`], { stdio: 'ignore' })            // WM_CLOSE — 정상 종료
  try {
    await waitFor('the app to close', () => nobodyServes(origin), { timeoutMs: 60_000 })
  } catch {
    say('the app did not close; ending it')
    spawnSync(TASKKILL, ['/IM', `${FLAVOR.productName}.exe`, '/T', '/F'], { stdio: 'ignore' })
  }
}

async function installMode(args) {
  const withRun = args['with-run'] === true
  const work = path.resolve(typeof args.work === 'string' ? args.work : fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-update-smoke-')))
  const pair = args.build ? buildPair(args.build === true ? DEFAULT_VERSIONS : args.build, work) : { installer: args.installer, feed: args.feed }
  if (typeof pair.installer !== 'string' || typeof pair.feed !== 'string') {
    fail('give --installer <N setup.exe> and --feed <folder with the N+1 latest.yml>, or --build [N,N+1]')
  }
  const installer = path.resolve(pair.installer)
  const feed = path.resolve(pair.feed)
  // 넘겨받은 설치 파일 · 피드가 시험 정체성의 산출물인가 — 릴리스 설치 파일을 /S 로 깔면 실제 설치를 조용히 덮는다
  if (path.basename(installer) !== ARTIFACT) fail(`--installer must be the test installer ${ARTIFACT}, got ${path.basename(installer)}`)
  const feedFiles = [...fs.readFileSync(path.join(feed, 'latest.yml'), 'utf8').matchAll(/^\s*(?:-\s*)?(?:url|path):\s*(\S+)\s*$/gm)]
    .map((m) => m[1].replace(/^['"]|['"]$/g, ''))
  if (!feedFiles.length || feedFiles.some((f) => f !== ARTIFACT)) fail(`the feed is not a test feed: latest.yml names ${feedFiles.join(', ')}`)
  const next = feedVersion(feed)
  const { _electron } = require(path.join(REPO, 'frontend', 'node_modules', 'playwright'))

  await freshen(args.fresh === true)
  const feedServer = startFeed(feed)
  let app = null
  let origin = `http://127.0.0.1:${FLAVOR.port}`
  try {
    say('installing N', installer)
    const installed = spawnSync(installer, ['/S'], { stdio: 'inherit' })
    check(installed.status === 0 && fs.existsSync(EXE), `N installed silently (${EXE})`)

    app = await _electron.launch({ executablePath: EXE, env: appEnv(), timeout: 120_000 })
    const win = await app.firstWindow()
    await win.waitForURL(/^http:\/\/127\.0\.0\.1:\d+\/$/, { timeout: 180_000 })
    origin = new URL(win.url()).origin
    const before = await health(origin)
    check(before && samePath(before.root, ROOT), `N is up on ${origin} with the test root (version ${before && before.version})`)
    const n = before.version

    // 사람 데이터 — API 로 저장한 스쿼드 하나와 가짜 키 하나(mock 이라 쓰이지 않는다)
    await api(origin, '/api/structures', { method: 'POST', body: SMOKE_SQUAD })
    await api(origin, '/api/settings/api-keys', { method: 'PUT', body: { keys: { DEEPSEEK_API_KEY: 'sk-update-smoke-not-a-key' } } })
    const files = userFiles()
    check(Object.keys(files).some((k) => k.startsWith('structures/')) && files['.env'], `user files recorded (${Object.keys(files).length})`)

    // `--with-run` — 도는 일이 있는 앱: 한 번 누르기가 설치까지 가지 못하고 보류되는 것을 본다
    let runId = null
    if (withRun) {
      const started = await api(origin, '/api/runs', { method: 'POST', body: { query: 'update smoke', model_id: 'claude-code' } })
      runId = started.run_id
      await waitFor('the mock run to show as active', async () => {
        const active = await api(origin, '/api/runs/active')
        return (active.runs || active).some((r) => r.run_id === runId)
      }, { timeoutMs: 30_000 })
      say('mock run', runId)
    }
    const runIsActive = async () => {
      const active = await api(origin, '/api/runs/active')
      return (active.runs || active).some((r) => r.run_id === runId)
    }

    // 1. 레일의 업데이트 항목 - Menu 를 열지 않아도 새 판이 보이고(항목의 이름이 카드의 상태 문구 `Update available`), 항목을 열면 오른쪽 팝오버에 카드가 선다.
    //    항목을 연 것만으로는 아무것도 받지 않는다(받는 것도 설치하는 것도 사람의 클릭이 시작이다 - 카드의 첫 포커스도 단추가 아니라 카드 자신이다)
    const trigger = win.getByTestId('update-banner-trigger')
    await trigger.waitFor({ timeout: 90_000 })
    check((await trigger.getAttribute('aria-label')) === 'Update available', 'the rail shows an Update available item with no menu open')
    await trigger.click()
    const banner = win.getByTestId('update-banner')
    await banner.getByText('Update available').waitFor({ timeout: 10_000 })
    await delay(4000)
    check((await banner.getByRole('progressbar').count()) === 0 && (await banner.getByText('Update available').isVisible()),
      'nothing was downloaded or installed by opening the item')

    // 2. 카드의 단추를 누른다(항목 다음의 둘째 누름 - 팝오버는 그대로 열려 있고 카드가 진행률을 그린다). 도는 일이 없으면 받은 뒤 곧바로 재시작하므로 닫힘 이벤트는 누르기 전에 걸어 둔다
    const closedAfterClick = withRun ? null : app.waitForEvent('close', { timeout: 300_000 })
    await banner.getByRole('button', { name: 'Update and restart' }).click()
    const percent = await waitFor('the download progress on the card', async () => {
      const bar = banner.getByRole('progressbar', { name: 'Download progress' })
      if (!(await bar.count())) return null
      const now = Number(await bar.getAttribute('aria-valuenow'))
      return now > 0 && now < 100 ? now : null
    }, { timeoutMs: 60_000, everyMs: 150 })
    check(await banner.getByText('Nabla restarts when the download finishes.').isVisible(), `the card showed the download at ${percent}% and said Nabla restarts after it`)

    if (withRun) {
      // 3. 도는 run 이 있어 설치는 보류된다 - 앱도 run 도 그대로이고 카드가 검토를 청한다(몰래 멈추지 않는다)
      const review = banner.getByRole('button', { name: 'Review and restart' })
      await review.waitFor({ timeout: 300_000 })
      const still = await health(origin)
      check(still && still.version === n, `the install waited for the running work (Nabla ${n} is still up)`)
      check(await runIsActive(), 'the run is still running')
      await review.click()
      // `Review and restart` 는 레일 팝오버를 닫고 업데이트 창을 연다 - 팝오버도 대화상자라 이름을 정확히 맞춘다(`Update available` 과 갈리게)
      const dialog = win.getByRole('dialog', { name: 'Update', exact: true })
      await dialog.getByTestId('update-stop-runs').getByText(runId, { exact: false }).waitFor({ timeout: 30_000 })
      say('ok', 'the update window lists the running mock run')
      await dialog.getByRole('button', { name: 'Later' }).click()
      await dialog.waitFor({ state: 'detached', timeout: 10_000 })
      check(await runIsActive(), 'Later left the run running')

      // 4. 강행 - 목록을 보고 멈추기로 했다. 셸이 run 을 멈추고 백엔드를 끝낸 뒤 설치 프로그램에 넘긴다.
      //    창을 연 누름이 팝오버를 닫았으므로 항목을 다시 열어 카드의 단추를 누른다
      await trigger.click()
      await review.click()
      const closed = app.waitForEvent('close', { timeout: 120_000 })
      await dialog.getByRole('button', { name: 'Stop and update' }).click()
      await closed
    } else {
      await closedAfterClick
    }
    app = null
    say('N closed for the update')

    const after = await waitFor(`Nabla ${next} to answer on ${origin}`, async () => {
      const h = await health(origin).catch(() => null)
      return h && h.version === next ? h : null
    }, { timeoutMs: 300_000, everyMs: 1000 })
    check(samePath(after.root, ROOT), `N+1 (${after.version}) came back on the same root (${after.root_state || 'unknown state'})`)
    check(after.version !== n, `the version moved from ${n} to ${after.version}`)
    const shellLog = path.join(ROOT, 'logs', 'desktop.log')
    await waitFor('N+1 to read the pending-update marker', () => fs.readFileSync(shellLog, 'utf8').includes('update installed'),
      { timeoutMs: 60_000 })
    check(!fs.existsSync(path.join(PLACES.userData, 'update-pending.json')), 'N+1 recorded the handed-over update as installed')

    // 셸 로그가 말하는 순서 - 받기를 시작한 상태 전이, 받기 끝, 설치 프로그램에 넘김. 몰래 돈 업데이트가 아니라 이 클릭의 것이다
    const log = fs.readFileSync(shellLog, 'utf8')
    check(/"to":"downloading"[\s\S]*"to":"downloaded"[\s\S]*quitAndInstall/.test(log), 'the shell log shows the download, then the hand-over to the installer')

    if (withRun) {
      const doc = await api(origin, `/api/runs/${encodeURIComponent(runId)}`)
      check(doc.status === 'stopped', `the run stopped before the update (status ${doc.status})`)
      check(doc.mock_run === true, 'the run is marked as a mock run')
    }
    const now = userFiles()
    for (const [name, hash] of Object.entries(files)) check(now[name] === hash, `${name} is unchanged`)

    await closeInstalledApp(origin)
    check(await nobodyServes(origin), 'N+1 closed')
    say('PASS')
  } finally {
    // 도는 run 이 남은 채로 끝내면 셸이 묻는 창을 띄운다 — 오래 기다리지 않고 강제로 끝낸다
    if (app) await Promise.race([app.close().catch(() => {}), delay(15_000)])
    if (!(await nobodyServes(origin).catch(() => true))) await closeInstalledApp(origin)
    feedServer.kill()
    // 다음에 사람이 띄운 시험 설치본이 mock 으로 뜨지 않게 — 손잡이 파일은 지운다
    fs.rmSync(path.join(PLACES.userData, 'test-mock.json'), { force: true })
    if (args.keep !== true && fs.existsSync(UNINSTALLER)) {
      say('uninstalling the test install (pass --keep to leave it)')
      spawnSync(UNINSTALLER, ['/S'], { stdio: 'inherit' })
    }
  }
}

// ── 스크래치(기본) — 설치하지 않는 업데이트 스모크(D659, WS14 설계 §13) ─────────────────
const ENGINE_MANIFEST = '.nabla-engine.json'

/** 구운 판 하나의 release 폴더 — 설치 파일 · 블록 지도 · latest.yml · win-unpacked 와 판 · sha512 · 엔진 층의 매니페스트 */
function buildFolder(dir) {
  const root = path.resolve(dir)
  const out = { dir: root, unpacked: path.join(root, 'win-unpacked'), installer: path.join(root, ARTIFACT), blockmap: path.join(root, `${ARTIFACT}.blockmap`),
    yml: path.join(root, 'latest.yml') }
  const need = { installer: out.installer, blockmap: out.blockmap, 'latest.yml': out.yml, 'the unpacked app': path.join(out.unpacked, `${FLAVOR.productName}.exe`) }
  for (const [name, file] of Object.entries(need)) if (!fs.existsSync(file)) fail(`${root} is not a test build folder: no ${name} (${file})`)
  const yml = fs.readFileSync(out.yml, 'utf8')
  const names = [...yml.matchAll(/^\s*(?:-\s*)?(?:url|path):\s*(\S+)\s*$/gm)].map((m) => m[1].replace(/^['"]|['"]$/g, ''))
  if (!names.length || names.some((n) => n !== ARTIFACT)) fail(`${out.yml} is not a test feed: it names ${names.join(', ')}`)
  out.version = feedVersion(root)
  const sha = /^sha512:\s*(\S+)\s*$/m.exec(yml)
  if (!sha) fail(`no sha512 in ${out.yml}`)
  out.sha512 = sha[1].replace(/^['"]|['"]$/g, '')
  out.engine = readJson(path.join(out.unpacked, 'resources', 'engine', ENGINE_MANIFEST))
  return out
}

const versionParts = (v) => String(v).split('.').map(Number)
function newer(a, b) {
  const x = versionParts(a)
  const y = versionParts(b)
  for (let i = 0; i < 3; i++) if (x[i] !== y[i]) return x[i] > y[i]
  return false
}

/** 두 엔진 층의 차이 — 매니페스트의 파일마다 sha256 을 맞댄다(매니페스트 자신은 목록에 없다) */
function engineChange(a, b) {
  const x = a.files || {}
  const y = b.files || {}
  const changed = []
  const added = []
  const removed = []
  for (const [rel, sum] of Object.entries(y)) {
    if (!(rel in x)) added.push(rel)
    else if (x[rel] !== sum) changed.push(rel)
  }
  for (const rel of Object.keys(x)) if (!(rel in y)) removed.push(rel)
  return { from: a.version, to: b.version, sameKey: a.key === b.key, changed: changed.length, added: added.length, removed: removed.length,
    identical: !changed.length && !added.length && !removed.length, examples: [...changed, ...added, ...removed].slice(0, 6) }
}

/** HEAD 로 N 과 N+1 을 굽고 release 폴더를 판마다 베낀다(다음 굽기가 그 폴더를 덮는다) — 같은 엔진 핀이다 */
function buildScratchPair(versions, work) {
  const [n, next] = String(versions).split(',')
  if (!n || !next) fail(`--build takes two versions: N,N+1 (for example ${DEFAULT_VERSIONS}), or none for that pair`)
  const release = path.join(DESKTOP, 'release', 'test')
  const out = {}
  for (const [label, version] of [['n', n], ['next', next]]) {
    run(process.execPath, [path.join(DESKTOP, 'scripts', 'build.mjs'), '--flavor', 'test', '--version', version])
    const dest = path.join(work, label)
    fs.mkdirSync(dest, { recursive: true })
    for (const name of [ARTIFACT, `${ARTIFACT}.blockmap`, 'latest.yml']) fs.copyFileSync(path.join(release, name), path.join(dest, name))
    fs.cpSync(path.join(release, 'win-unpacked'), path.join(dest, 'win-unpacked'), { recursive: true, verbatimSymlinks: true, errorOnExist: true, force: false })
    out[label] = dest
  }
  return out
}

/** 옛 판의 제거 프로그램처럼 설치 폴더를 지운다 — 링크는 따라가지 않고, 지우지 못한 파일(잠긴 것)을 모아 돌려준다 */
function removeCollecting(root) {
  const locked = []
  const busy = new Set(['EBUSY', 'EPERM', 'EACCES'])
  const visit = (p) => {
    let st
    try {
      st = fs.lstatSync(p)
    } catch (err) {
      if (err.code === 'ENOENT') return
      throw err
    }
    if (st.isDirectory() && !st.isSymbolicLink()) {
      for (const name of fs.readdirSync(p)) visit(path.join(p, name))
      try {
        fs.rmdirSync(p)
      } catch (err) {
        if (!busy.has(err.code) && err.code !== 'ENOTEMPTY') throw err
      }
      return
    }
    try {
      fs.unlinkSync(p)
    } catch (err) {
      if (!busy.has(err.code)) throw err
      locked.push(`${path.relative(root, p)} (${err.code})`)
    }
  }
  visit(root)
  return locked
}

/** NSIS 의 갱신 설치(`--updated`)가 하는 일 — 옛 판의 제거 프로그램을 1초 간격으로 다섯 번까지 돌리고(그래도 지우지 못하면 설치가 멈춘다), 새 판을 풀고,
 * 새 설치 파일을 업데이터 캐시의 `installer.exe` 로 둔다(블록 지도는 두지 않는다 — 업데이터가 받으며 캐시에 둔 것이 그대로다) */
async function replaceInstall(install, next, cache) {
  const attempts = []
  for (let i = 0; i < 5; i++) {
    if (i) await pause(1000)
    const locked = removeCollecting(install)
    attempts.push(locked)
    if (!locked.length) break
  }
  const last = attempts[attempts.length - 1]
  if (!last.length) {
    fs.cpSync(next.unpacked, install, { recursive: true, verbatimSymlinks: true, errorOnExist: true, force: false })
    fs.copyFileSync(next.installer, path.join(cache, 'installer.exe'))
  }
  return { attempts: attempts.length, lockedFirst: attempts[0], lockedLast: last }
}

/** 업데이터가 설치 프로그램을 띄우는 마지막 한 걸음(`spawnLog`)을 주 프로세스에서 가로채 실행 파일 · 인자를 파일에 적게 한다 — 셸의 두 단계 설치는 그대로 돈다 */
function captureHandover(app, file) {
  return app.evaluate((_electron, file) => {
    const main = process.mainModule
    if (!main || typeof main.require !== 'function') return 'no main module'
    const fsm = main.require('fs')
    const { autoUpdater } = main.require('electron-updater')
    autoUpdater.spawnLog = async (exe, args) => {
      fsm.writeFileSync(file, JSON.stringify({ exe, args, at: Date.now() }))
      return true
    }
    return 'captured'
  }, file)
}

/** 저장한 스쿼드의 지문 — 데이터 뿌리 바로 아래 `structures/*.json`(사용자가 만든 것만이다 — 씨앗은 스쿼드를 싣지 않는다) */
function squadFiles(root) {
  const out = {}
  const dir = path.join(root, 'structures')
  for (const name of fs.existsSync(dir) ? fs.readdirSync(dir) : []) {
    const file = path.join(dir, name)
    if (name.endsWith('.json') && fs.statSync(file).isFile()) out[`structures/${name}`] = sha256File(file)
  }
  return out
}

function fileStamp(file) {
  try {
    const st = fs.statSync(file)
    return { exists: true, size: st.size, birthtimeMs: st.birthtimeMs }
  } catch {
    return { exists: false }
  }
}

/** 레일의 업데이트 항목 → 카드 → `Update and restart` 를 누르고 앱이 닫힐 때까지(셸이 백엔드 · 엔진을 끝내고 넘긴 뒤 끝난다). 진행률은 보이면 적는다 —
 * 차등 다운로드가 1 MB 남짓이면 진행률이 서기 전에 끝날 수 있다 */
async function pressUpdate(t, run) {
  const win = run.page
  const trigger = win.getByTestId('update-banner-trigger')
  await trigger.waitFor({ timeout: 150_000 })
  t.check('the rail shows an Update available item with no menu open', (await trigger.getAttribute('aria-label')) === 'Update available')
  await trigger.click()
  const banner = win.getByTestId('update-banner')
  await banner.getByText('Update available').waitFor({ timeout: 10_000 })
  await pause(4000)
  t.check('nothing was downloaded or installed by opening the item', (await banner.getByRole('progressbar').count()) === 0 &&
    (await banner.getByText('Update available').isVisible()))
  let closed = false
  const closing = run.app.waitForEvent('close', { timeout: 300_000 }).then(() => { closed = true })
  const pressedAt = Date.now()
  await banner.getByRole('button', { name: 'Update and restart' }).click()
  let progress = null
  while (!closed) {
    try {
      const bar = banner.getByRole('progressbar', { name: 'Download progress' })
      if (await bar.count()) {
        const now = Number(await bar.getAttribute('aria-valuenow', { timeout: 500 }))
        if (now > 0 && now < 100) progress = Math.max(progress || 0, now)
      }
    } catch {
      // 창이 닫히는 중이다
    }
    await Promise.race([closing, pause(150)])
  }
  await closing
  return { pressedAt, closedAt: Date.now(), progress }
}

async function scratchMode(args) {
  const t = createReport('update-smoke')
  if (typeof args.home !== 'string') fail('give --home <an empty scratch folder> (the in-profile install is --install)')
  if (args['with-run'] !== undefined || args.keep !== undefined || args.installer !== undefined || args.feed !== undefined) {
    fail('--with-run, --keep, --installer and --feed belong to --install; the scratch smoke takes --n and --next, or --build')
  }
  const cacheMode = args.cache === undefined ? 'warm' : args.cache
  if (!['warm', 'fresh'].includes(cacheMode)) fail('--cache is warm or fresh')
  if (args.engine !== undefined && !['same', 'changed'].includes(args.engine)) fail('--engine is same or changed')
  const real = realPlaces()
  const problem = homeProblem(path.resolve(args.home), real)
  if (problem) fail(problem)
  let pair
  if (args.build) {
    const work = path.resolve(typeof args.work === 'string' ? args.work : `${path.resolve(args.home)}-builds`)
    pair = buildScratchPair(args.build === true ? DEFAULT_VERSIONS : args.build, work)
  } else {
    if (typeof args.n !== 'string' || typeof args.next !== 'string') fail('give --n <the N release folder> and --next <the N+1 release folder>, or --build [N,N+1]')
    pair = { n: args.n, next: args.next }
  }
  const n = buildFolder(pair.n)
  const next = buildFolder(pair.next)
  if (!newer(next.version, n.version)) fail(`N+1 (${next.version}) must be newer than N (${n.version})`)
  const reportFile = path.resolve(typeof args.report === 'string' ? args.report : `${path.resolve(args.home)}.report.json`)
  Object.assign(t.report, { n: { dir: n.dir, version: n.version, engine: n.engine.version }, next: { dir: next.dir, version: next.version, engine: next.engine.version },
    cache: cacheMode })

  const pre = preflightProblems([FLAVOR.port, Number(FEED_PORT)])
  if (pre.length) fail(`not starting:\n  ${pre.join('\n  ')}`)
  const stampsBefore = placeStamps(real.watched)
  const L = prepareHome(args.home, { fresh: args.fresh === true })
  t.report.home = L.home
  const install = path.join(L.local, 'Programs', FLAVOR.name)
  const cache = path.join(L.local, `${FLAVOR.name}-updater`)
  const feedDir = path.join(L.home, 'feed')
  const handoverFile = path.join(L.home, 'handover.json')
  const root = path.join(L.local, FLAVOR.dataFolder, 'data')
  const engineHome = path.join(L.local, FLAVOR.dataFolder, 'engine')

  // N 을 "설치" — NSIS 가 하는 두 가지만: 앱 파일을 설치 자리에 풀고, 설치 파일을 업데이터 캐시에 둔다(warm 이면 한 번 업데이트를 지난 캐시처럼 블록 지도도)
  fs.cpSync(n.unpacked, install, { recursive: true, verbatimSymlinks: true, errorOnExist: true, force: false })
  fs.mkdirSync(cache, { recursive: true })
  fs.copyFileSync(n.installer, path.join(cache, 'installer.exe'))
  if (cacheMode === 'warm') fs.copyFileSync(n.blockmap, path.join(cache, 'current.blockmap'))
  fs.mkdirSync(feedDir, { recursive: true })
  for (const file of [next.installer, next.blockmap, next.yml]) fs.copyFileSync(file, path.join(feedDir, path.basename(file)))

  const plan = blockmapPlan(parseBlockmap(fs.readFileSync(n.blockmap)), parseBlockmap(fs.readFileSync(next.blockmap)))
  t.number('blockmapPlan', { ...plan, downloadPercent: Math.round((plan.download / plan.size) * 10000) / 100 })
  const change = engineChange(n.engine, next.engine)
  t.number('engineLayer', change)
  if (args.engine === 'same') t.must('N and N+1 ship the same engine layer, byte for byte', change.identical && change.from === change.to, change)
  if (args.engine === 'changed') t.must('N+1 ships a different engine layer', !change.identical && change.from !== change.to, change)

  const ctx = { t, L, real, layout: appLayout(install), home: L.home, env: scratchEnv(process.env, L.home), roots: new Map(), since: Date.now(),
    electron: electronDriver(), current: null }
  const feedServer = startFeed(feedDir)
  let failure = null
  try {
    // ── N ──
    const runN = await launchApp(ctx)
    ctx.current = runN
    t.number('n.backendReadyMs', runN.backendReadyMs)
    const before = await fetch(`${runN.origin}/health`, { signal: AbortSignal.timeout(5000) }).then((r) => r.json())
    t.must(`N ${n.version} is up on the test port with the scratch data root`, before.version === n.version && insidePath(before.root, L.home) &&
      Number(new URL(runN.origin).port) === FLAVOR.port, { version: before.version, root: before.root })
    const engineN = await waitEngineRunning(runN.page, root, { timeoutMs: 150_000 })
    t.number('n.engineReadyMs', Date.now() - runN.launchedAt)
    t.must(`N runs its pinned engine ${n.engine.version}`, engineN.status.version === n.engine.version, engineN.status.version)
    await dismissOnboarding(runN.page, { timeoutMs: 15_000 })
    await t.soft('N shows native Chat in the Chat tab', async () => {
      const web = await chatReady(await nativeChat(runN.page, { timeoutMs: 90_000 }), { timeoutMs: 60_000 })
      t.check('N shows the signed-in native Chat in the Chat tab', web.signedIn && !web.tokenInAddress, { path: web.path, steps: web.steps })
    })
    const saved = await windowApi(runN.page, '/api/structures', { method: 'POST', body: SMOKE_SQUAD })
    t.must('a squad saved through the app is on disk', [200, 201].includes(saved.status), saved.status)
    const files = squadFiles(root)
    t.must('the saved squad file is recorded', Object.keys(files).length > 0)
    const markerN = readJson(path.join(engineHome, '.nabla-managed.json'))
    const dbN = fileStamp(path.join(engineHome, 'userdata', 'statev2.sqlite'))
    t.must("N's engine wrote its home marker and its state database", markerN.engineVersion === n.engine.version && dbN.exists, { marker: markerN, db: dbN.exists })
    const signInsN = providerSignIns(engineHome)
    t.check("no provider of the scratch engine is signed in with the owner's account", signInsN.length === 0, signInsN)
    const captured = await captureHandover(runN.app, handoverFile)
    t.must("the smoke holds the updater's hand-over to the installer (the installer does not run)", captured === 'captured', captured)

    // ── 업데이트 — 사람의 누름 둘 ──
    const pressed = await pressUpdate(t, runN)
    ctx.current = null
    t.number('pressToClosedMs', pressed.closedAt - pressed.pressedAt)
    t.number('progressSeen', pressed.progress)
    const handover = JSON.parse(fs.readFileSync(handoverFile, 'utf8'))
    const pending = path.join(cache, 'pending', ARTIFACT)
    t.check('the shell handed the downloaded N+1 installer over with --updated and --force-run', path.resolve(handover.exe).toLowerCase() === pending.toLowerCase() &&
      handover.args.includes('--updated') && handover.args.includes('--force-run'), { exe: path.relative(L.home, handover.exe), args: handover.args })
    const got = fs.existsSync(pending) ? sha512Base64(pending) : null
    t.check('the downloaded installer is the N+1 build (sha512 of latest.yml)', got === next.sha512)
    const shellLog = fs.readFileSync(path.join(root, 'logs', 'desktop.log'), 'utf8')
    t.check('the shell log shows the download, then the hand-over to the installer', /"to":"downloading"[\s\S]*"to":"downloaded"[\s\S]*quitAndInstall/.test(shellLog))
    const diff = differentialLog(shellLog)
    t.number('differential', diff)
    if (cacheMode === 'warm') {
      t.check('the download was differential against the cached N installer and blockmap', diff.differential && diff.cachedBlockmap === true, diff)
      // 계획 줄(`To download`)은 받기 전에 찍힌다 — 받은 것으로 치려면 되돌아감(전체 다운로드)이 없어야 한다
      const predicted = plan.download / 1024
      t.check(`the updater fetched what the blockmaps predict (${round2(diff.downloadKB)} KB vs ${round2(predicted)} KB) and did not fall back`,
        diff.differential && Math.abs(diff.downloadKB - predicted) <= Math.max(2, predicted * 0.02))
      if (change.identical) {
        t.check(`with the same engine pin the engine layer was not downloaded (fetched ${round2(diff.downloadKB)} KB of ${round2(plan.size / 1024)} KB)`,
          diff.differential && diff.downloadKB * 1024 < plan.size * 0.05)
      }
    } else {
      t.note(diff.fallback
        ? `fresh cache: the updater found no cached blockmap, read the old blockmap from the same URL as the new one (the artifact name has no version) and fell back to a full download of ${round2(plan.size / 1024)} KB`
        : `fresh cache: the updater did not fall back (${JSON.stringify(diff)})`)
    }

    // ── 설치 프로그램의 일 — 옛 판이 남김없이 끝났는가, 잠긴 파일 없이 바뀌는가 ──
    const closedAt = Date.now()
    const left = await leftovers(ctx, { timeoutMs: 30_000 })
    t.number('closedToNothingLeftMs', Date.now() - closedAt)
    t.check('nothing of N runs once the shell hands over (shell, backend, engine and their children)', left.length === 0, left.length ? endLeftovers(left) : [])
    const replaced = await replaceInstall(install, next, cache)
    t.number('replaceInstall', { attempts: replaced.attempts, lockedFirst: replaced.lockedFirst.slice(0, 12), lockedLast: replaced.lockedLast.slice(0, 12) })
    t.must('the installer could replace every file of N, the engine layer included, with no locked file left', replaced.lockedLast.length === 0,
      replaced.lockedLast.slice(0, 12))
    if (replaced.lockedFirst.length) t.note(`the first removal attempt met ${replaced.lockedFirst.length} locked file(s); a later attempt cleared them`)

    // ── N+1 — 설치 프로그램이 띄우듯 --updated 로 ──
    ctx.layout = appLayout(install)
    const runNext = await launchApp(ctx, { args: ['--updated'] })
    ctx.current = runNext
    t.number('next.backendReadyMs', runNext.backendReadyMs)
    const after = await fetch(`${runNext.origin}/health`, { signal: AbortSignal.timeout(5000) }).then((r) => r.json())
    t.must(`N+1 ${next.version} came back on the same port and data root`, after.version === next.version && path.resolve(after.root).toLowerCase() ===
      path.resolve(before.root).toLowerCase() && runNext.origin === runN.origin, { version: after.version, origin: runNext.origin })
    await waitFor('N+1 to record the handed-over update as installed', () => fs.readFileSync(path.join(root, 'logs', 'desktop.log'), 'utf8')
      .includes('update installed'), { timeoutMs: 60_000 })
    t.check('N+1 recorded the update as installed', !fs.existsSync(path.join(L.roaming, FLAVOR.dataFolder, 'update-pending.json')))
    const engineNext = await waitEngineRunning(runNext.page, root, { timeoutMs: 150_000 })
    t.number('next.engineReadyMs', Date.now() - runNext.launchedAt)
    t.check(`N+1 runs its pinned engine ${next.engine.version}`, engineNext.status.version === next.engine.version, engineNext.status.version)
    t.check('the engine kept its home and port across the update', path.resolve(engineNext.state.home).toLowerCase() === path.resolve(engineN.state.home).toLowerCase() &&
      engineNext.state.port === engineN.state.port, { before: engineN.state.port, after: engineNext.state.port })
    const markerNext = readJson(path.join(engineHome, '.nabla-managed.json'))
    t.check("the engine home's marker now names N+1 and its engine", markerNext.appVersion === next.version && markerNext.engineVersion === next.engine.version &&
      markerNext.port === engineN.state.port, markerNext)
    const dbNext = fileStamp(path.join(engineHome, 'userdata', 'statev2.sqlite'))
    t.check("N+1's engine opened N's state database (not a new one)", dbNext.exists && dbNext.birthtimeMs === dbN.birthtimeMs)
    await t.soft('N+1 shows native Chat in the Chat tab', async () => {
      const web = await chatReady(await nativeChat(runNext.page, { timeoutMs: 90_000 }), { timeoutMs: 60_000 })
      t.check('N+1 shows the signed-in native Chat in the Chat tab', web.signedIn && !web.tokenInAddress, { path: web.path })
    })
    await shot(runNext.page, L.home, 'next-chat')
    const now = squadFiles(root)
    for (const [name, hash] of Object.entries(files)) t.check(`${name} is unchanged`, now[name] === hash)
    const list = runSnapshot(ctx)
    const findings = []
    for (const p of list) {
      if (!isOurs(p.role)) continue
      for (const f of commandLineFindings(p.cmd || '', { allowed: [install, L.home], protectedRoots: real.protected })) findings.push({ pid: p.pid, role: p.role, ...f })
    }
    t.check('every shell, backend and engine command line of N+1 stays in the scratch home and names no forbidden port', findings.length === 0, findings)
    const ports = portFindings(netstatRows(), new Set(list.map((p) => p.pid)))
    t.check('no process of N+1 binds or calls a forbidden port', ports.length === 0, ports)
    t.check("no provider of the scratch engine is signed in with the owner's account after the update", providerSignIns(engineHome).length === 0)
    t.number('next.closeMs', await closeApp(runNext))
    ctx.current = null
    const rest = await leftovers(ctx, { timeoutMs: 30_000 })
    t.check('closing N+1 leaves no shell, backend or engine process', rest.length === 0, rest.length ? endLeftovers(rest) : [])
    // 기록 — 시작 짝짓기를 끄기 전의 엔진(핀을 올린 갈래의 N)은 시작마다 관리자 짝짓기 토큰을 찍는다. 감독이 가린 자리(`<hidden>`)를 세고, 어디에도 값이 없어야 한다
    const logs = scanLogs(L.home)
    const engineLog = path.join(root, 'logs', 'engine.log')
    const hidden = fs.existsSync(engineLog) ? (fs.readFileSync(engineLog, 'utf8').match(/<hidden>/g) || []).length : 0
    t.number('logs', { scanned: logs.files.length, hiddenInEngineLog: hidden })
    t.check('no log under the scratch home holds a pairing token, a key or a secret', logs.findings.length === 0, logs.findings.slice(0, 12))
  } catch (err) {
    failure = err
  } finally {
    if (ctx.current) await Promise.race([ctx.current.app.close().catch(() => {}), pause(20_000)])
    feedServer.kill()
    await sweepAtEnd(ctx)
    const stampsAfter = placeStamps(real.watched)
    const touched = Object.keys(stampsAfter).filter((p) => JSON.stringify(stampsAfter[p]) !== JSON.stringify(stampsBefore[p]))
    t.report.checks.push({ name: "the test identity's real places were not created or changed", ok: touched.length === 0, detail: touched })
  }
  t.report.ok = !failure && t.report.checks.every((c) => c.ok)
  t.report.finished = new Date().toISOString()
  if (failure) t.report.failure = String(failure.message || failure)
  fs.writeFileSync(reportFile, JSON.stringify(t.report, null, 2) + '\n')
  console.log(`[update-smoke] report ${reportFile}`)
  if (failure) throw failure
  const failed = t.report.checks.filter((c) => !c.ok).map((c) => c.name)
  if (failed.length) throw new Error(`${failed.length} check(s) failed:\n  ${failed.join('\n  ')}`)
  console.log('[update-smoke] PASS')
}

const round2 = (v) => (v === null || v === undefined ? v : Math.round(v * 100) / 100)

function sha512Base64(file) {
  return crypto.createHash('sha512').update(fs.readFileSync(file)).digest('base64')
}

async function main() {
  if (process.platform !== 'win32') fail('the update smoke drives the Windows test build')
  const args = parseArgs(process.argv.slice(2), {}, ['install', 'installer', 'feed', 'build', 'fresh', 'keep', 'work', 'with-run', 'home', 'n', 'next',
    'cache', 'engine', 'report'])
  if (args.install === true) {
    for (const key of ['home', 'n', 'next', 'cache', 'engine', 'report']) if (args[key] !== undefined) fail(`--${key} is for the scratch smoke, not --install`)
    await installMode(args)
    return
  }
  await scratchMode(args)
}

main().catch((err) => {
  console.error('[smoke] FAIL', err.stack || err.message || err)
  process.exit(1)
})
