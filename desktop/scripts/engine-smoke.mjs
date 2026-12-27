// 채팅 엔진 인수 스모크(D659, WS14 채팅 엔진 데스크톱 설계 §13 「로컬 인수 실행」) — 서명 없는 시험판의 `win-unpacked` 를 설치하지 않고 그 자리에서
// 띄워, 데스크톱 앱이 엔진을 싣고 지키는 길을 사람 대신 누르고 잰다. 모델은 부르지 않는다 — 백엔드는 시험 mock 이고 엔진에 턴을 보내지 않는다.
//
//   node desktop/scripts/engine-smoke.mjs --home <스크래치 홈> [--app <win-unpacked>] [--installer <설치 파일>] [--fresh] [--report <json>]
//
// 격리. 사람의 프로필 대신 스크래치 홈 하나를 쓴다 — `USERPROFILE` · `HOME` 은 `<홈>\profile`, `LOCALAPPDATA` 는 `<홈>\Local`, `APPDATA` 는 `<홈>\Roaming`,
// `TEMP` · `TMP` 는 `<홈>\Temp` 이고, 시험 스위치가 있을 때만 듣는 손잡이 `NABLA_DESKTOP_TEST_ROOT` 가 셸의 userData 와 데이터 뿌리 · 웹 칸 프로필 · 엔진 홈을
// 같은 홈 아래로 옮긴다(Electron 의 userData 는 Windows 의 알려진 폴더에서 와 env 만으로는 옮겨진다고 장담할 수 없다). 셸이 물려받는 env 에서 Nabla · T3 ·
// Electron 이름, 자격 증명처럼 보이는 이름, 다른 도구의 홈을 가리키는 이름을 걷고 키링을 봉인한다(`scratchEnv`). 설치 프로그램을 돌리지 않으므로 레지스트리 ·
// 바로 가기 · 설치 폴더가 생기지 않는다. 띄우기 전에 사람이 깐 Nabla · Nabla Test 가 떠 있거나 47218 · 47219 가 잡혀 있으면 멈추고, 실행 중에는 셸 · 백엔드 ·
// 엔진(과 그 자식)의 명령줄에 든 경로가 앱 폴더와 스크래치 홈 밖이거나 사람의 자리(라이브 T3 의 `~\.t3`, 상주 체크아웃 `~\nabla`, 실제 판의 데이터 ·
// userData · 설치 자리)를 가리키지 않는지, 이 실행의 프로세스가 금지 포트(라이브 T3 · 상주 · 개발판 · 릴리스판)를 묶거나 부르지 않는지 단언한다.
// `~\.t3` 는 열거하지도 않는다 — 경로 글자로만 견준다. 시험 정체성의 실제 자리는 있는지와 바뀐 때만 앞뒤로 견준다(목록을 읽지 않는다).
// 자격 증명 파일(API 토큰 · 연결 열쇠 · embed 비밀)은 읽지 않는다 — API 는 앱 창의 브라우저 세션으로 부르고, 기록의 새기는 꼴(가리지 않은 토큰 줄 ·
// 매개변수 · QR · 열쇠 꼴)로 잰다. 이 스크립트가 띄운 프로세스는 신원(PID 와 뜬 때)으로만 끝낸다 — Windows 는 끝난 프로세스의 PID 를 곧 남에게 다시 주므로
// 맨 PID 는 믿지 않는다. 띄운 셸은 Playwright 가 그 핸들을 쥔 동안만 뿌리이고, 끝낼 때는 그 프로세스의 핸들을 잡은 뒤 뜬 때를 맞춰 보고 그 핸들로 끝낸다.
//
// 재는 것(설계 §13 의 4 · 5 · 6).
//   1. 백엔드 준비, 감독의 `managed.state` = running, 엔진의 건강(판 · instance) · 엔진이 페이지를 내지 않음(층은 서버만, D685 M3) · 비밀 없는 embed-ticket 의 401.
//   2. Chat 탭이 앱 문서 안의 네이티브 런타임(틀 없음)을 그리고 짝짓기 화면이 아님(주소에 남은 자격 없음) — 프로젝트가 없으면 `Start without a project` 로 composer 까지.
//   3. 테마를 바꾸면 Chat 이 다시 칠해짐, Chat 의 클립보드 쓰기는 되고 읽기는 거절(앱 문서의 규칙), 사람의 몸짓으로 연 엔진 출처의 새 창은 웹 칸에 서지 않음
//      (대조군 — 엔진 밖 주소는 웹 칸이 선다).
//   4. 응답성(§8.5) — Chat 이 흘리는 합성 출력 동안 앱 문서의 프레임 간격(합성 부하라 실제 모델 턴의 측정이 아니다).
//   5. 수명 — 엔진 PID 를 끝내면 감독이 다시 띄우고 엔진 웹이 이어짐, 창을 닫으면 셸 · 백엔드 · 엔진이 하나도 남지 않음, 다시 띄우면 같은 포트 · 같은 홈,
//      `chat_engine` 능력을 끈 뒤 다시 띄우면 엔진이 뜨지 않고 `Chat is off` 와 `Turn Chat on` 이 서며 그 단추(앱 창의 세션)로 다시 열림.
//   6. 기록 — 데이터 뿌리 · 엔진 홈 · userData 의 기록 어디에도 짝짓기 토큰 · 자격 증명이 없음.
//   7. 숫자 — 설치 파일 크기, 층마다의 파일 수 · 크기, 첫 실행 · 다시 띄운 실행의 엔진 준비 시간, 엔진 재시작 · 다시 열기 · 닫기 시간, 응답성.
// 결과는 `--report`(기본 `<홈>.report.json`)에 적고, 하나라도 어긋나면 앱을 신원으로 끝내고 1 로 끝난다.
//
// 이 파일의 순수 판정(이름 앞에 export)은 `update-smoke.mjs` 와 `desktop/test/engine-smoke.test.mjs` 가 같이 쓴다. Playwright 는 프런트의 node_modules 에서 빌린다.
import { spawnSync } from 'node:child_process'
import crypto from 'node:crypto'
import fs from 'node:fs'
import http from 'node:http'
import { createRequire } from 'node:module'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import zlib from 'node:zlib'

import { DESKTOP, ENGINE_MANIFEST, REPO, parseArgs, readJson, walk } from './lib.mjs'

const require = createRequire(import.meta.url)
const win = path.win32
const FLAVOR = readJson(path.join(DESKTOP, 'flavors.json')).test
const SYSTEM32 = win.join(process.env.SystemRoot || 'C:\\Windows', 'System32')
const POWERSHELL = win.join(SYSTEM32, 'WindowsPowerShell', 'v1.0', 'powershell.exe')
// 어떤 판의 스모크도 묶거나 부르지 않는 포트 — 라이브 T3(3773 · 13773) · 상주 Nabla(8000 · 5173) · 개발 worktree(8100 · 5273) · 상주 · 개발 엔진(43773 · 43733) ·
// 릴리스판 셸(47217). 앞의 여덟은 감독의 `FORBIDDEN_PORTS` 와 같다
export const FORBIDDEN_PORTS = Object.freeze([3773, 13773, 8000, 5173, 8100, 5273, 43773, 43733, 47217])
const SEALED_KEYRING = 'keyring.backends.fail.Keyring'
// 대조군 웹 칸이 여는 이 스크립트의 작은 페이지 서버 — 이 실행에 허락된 포트 대역(47300-47399)의 끝
const CONTROL_PORT = 47399
const MARKER = '.nabla-engine-smoke'

// ── 경로 ──────────────────────────────────────────────────────────────────────
const low = (p) => win.resolve(p).toLowerCase()

/** child 가 parent 이거나 그 아래인가 — 낱말(폴더) 단위로, 대소문자 없이(Windows 의 규칙). `nabla-wt2` 는 `nabla` 아래가 아니다 */
export function insidePath(child, parent) {
  const rel = win.relative(low(parent), low(child))
  return rel === '' || (!rel.startsWith('..') && !win.isAbsolute(rel))
}

/** 사람의 자리 — 스모크 프로세스 자신의 env 에서 읽는다. `protected` 는 스크래치 실행이 겹치거나 가리키면 안 되는 자리, `watched` 는 실행 앞뒤로 있는지 ·
 * 바뀐 때만 견주는 시험 정체성의 실제 자리다(라이브 T3 의 `~\.t3` 는 견주지도 않는다 — 글자로만 거절한다). */
export function realPlaces(env = process.env) {
  const profile = env.USERPROFILE || win.join('C:\\Users', env.USERNAME || 'unknown')
  const local = env.LOCALAPPDATA || win.join(profile, 'AppData', 'Local')
  const roaming = env.APPDATA || win.join(profile, 'AppData', 'Roaming')
  const under = (base, names) => names.map((name) => win.join(base, name))
  return {
    profile, local, roaming,
    protected: [
      ...under(profile, ['.t3', 'nabla', '.nabla-engine', '.nabla-engine-dev']),
      ...under(local, ['Nabla', 'Nabla Test', 'Nabla Dev', 'Programs', 'nabla-updater', 'test-nabla-updater']),
      ...under(roaming, ['Nabla', 'Nabla Test', 'Nabla Dev', 'nabla', 'test-nabla', 'dev-nabla']),
    ],
    watched: [...under(local, ['Nabla Test', 'test-nabla-updater', win.join('Programs', 'test-nabla')]), ...under(roaming, ['Nabla Test', 'test-nabla'])],
  }
}

/** 스크래치 홈이 쓸 만한가 — 문제가 있으면 그 까닭(영어), 없으면 null. 절대 경로여야 하고, 드라이브 뿌리 · 사람의 프로필을 품은 자리가 아니며, 사람의 자리와 겹치지 않는다 */
export function homeProblem(home, real) {
  if (typeof home !== 'string' || !win.isAbsolute(home) || !/^[A-Za-z]:[\\/]/.test(home)) return 'the scratch home must be an absolute path on a drive'
  const h = win.resolve(home)
  if (low(h) === low(win.parse(h).root)) return `the scratch home ${h} must not be a drive root`
  if (insidePath(real.profile, h)) return `the scratch home ${h} must not contain the user profile ${real.profile}`
  for (const place of real.protected) {
    if (insidePath(h, place) || insidePath(place, h)) return `the scratch home ${h} overlaps ${place}, which a real install, the live T3 Code or the resident Nabla uses`
  }
  return null
}

/** 스크래치 홈의 자리들 — `NABLA_DESKTOP_TEST_ROOT` 의 `<뿌리>\Local` · `<뿌리>\Roaming` 과 같은 꼴이다(셸의 `layout.useTestRoot`) */
export function scratchLayout(home) {
  const h = win.resolve(home)
  return { home: h, profile: win.join(h, 'profile'), local: win.join(h, 'Local'), roaming: win.join(h, 'Roaming'), temp: win.join(h, 'Temp') }
}

// ── 앱이 받는 env ─────────────────────────────────────────────────────────────
// 걷는 이름 — Nabla · T3(이 세션을 띄운 라이브 T3 의 표지 포함) · Nabla 엔진(`NABLAENGINE_*`) · Vite · Electron 의 이름, node 주입, 모델 · 클라우드 업체의 이름, 다른 도구의 홈을 가리키는
// 이름, 자격 증명처럼 보이는 이름, 그리고 이 스크립트가 스크래치로 다시 싣는 자리 이름. Windows 의 env 이름은 대소문자를 가리지 않는다
const DROP_PREFIXES = ['NABLA_', 'T3CODE_', 'NABLAENGINE_', 'VITE_', 'ELECTRON_', 'CLAUDE', 'CODEX_', 'ANTHROPIC_', 'OPENAI_', 'GEMINI_', 'GOOGLE_', 'AWS_', 'AZURE_',
  'GH_', 'GITHUB_', 'HF_', 'HUGGING', 'KIMI_', 'MOONSHOT_', 'DEEPSEEK_', 'XAI_', 'GROK_', 'OPENROUTER_', 'MISTRAL_', 'CURSOR_', 'ONEDRIVE']
const DROP_NAMES = new Set(['NODE_OPTIONS', 'NODE_PATH', 'USERPROFILE', 'HOME', 'HOMEDRIVE', 'HOMEPATH', 'LOCALAPPDATA', 'APPDATA', 'TEMP', 'TMP',
  'PYTHON_KEYRING_BACKEND', 'PYTHONHOME', 'PYTHONPATH', 'PYTHONSTARTUP'])
const SECRETISH = /(TOKEN|SECRET|PASSW|CREDENTIAL|API_KEY|ACCESS_KEY|PRIVATE_KEY|_AUTH|AUTH_)/
const ELSEWHERE = /(_HOME|_CONFIG_DIR|_CONFIG_HOME|_DATA_HOME|_CACHE_HOME|_STATE_HOME)$/

/** 시험판을 띄울 env — `base`(스모크의 env)에서 위 이름을 걷고 사람의 자리를 스크래치 홈으로 바꾼 뒤 시험 손잡이(스크래치 뿌리 · mock)와 키링 봉인을 싣는다 */
export function scratchEnv(base, home, { mockDelay = 300 } = {}) {
  const L = scratchLayout(home)
  const out = {}
  for (const [name, value] of Object.entries(base || {})) {
    if (value === undefined || value === null) continue
    const up = name.toUpperCase()
    if (DROP_NAMES.has(up) || DROP_PREFIXES.some((p) => up.startsWith(p)) || SECRETISH.test(up) || ELSEWHERE.test(up)) continue
    out[name] = String(value)
  }
  const drive = win.parse(L.profile).root.replace(/\\$/, '')
  Object.assign(out, {
    USERPROFILE: L.profile, HOME: L.profile, HOMEDRIVE: drive, HOMEPATH: L.profile.slice(drive.length),
    LOCALAPPDATA: L.local, APPDATA: L.roaming, TEMP: L.temp, TMP: L.temp,
    NABLA_DESKTOP_TEST_ROOT: L.home, NABLA_DESKTOP_TEST_MOCK: '1', NABLA_DESKTOP_TEST_MOCK_DELAY: String(mockDelay),
    PYTHON_KEYRING_BACKEND: SEALED_KEYRING,
    // 벤더 CLI 의 홈 — 네이티브 CLI 는 USERPROFILE 이 아니라 Windows 의 알려진 폴더(SHGetKnownFolderPath)로 프로필을 찾는다. 이 줄이 없을 때 엔진의
    // 공급자 확인이 띄운 Codex 가 주인의 실제 `~\.codex` 로 인증된 채 사용량 한도를 읽었다(2026-11-18 스크래치 실행). 그래서 제 홈 이름을 아는 CLI 는
    // 그 이름을 스크래치 프로필에 못 박는다 — 엔진은 상속한 env 를 공급자 자식에게 그대로 넘기고 `clean_env()` 도 이 이름들을 둔다
    CODEX_HOME: win.join(L.profile, '.codex'), CLAUDE_CONFIG_DIR: win.join(L.profile, '.claude'), GH_CONFIG_DIR: win.join(L.roaming, 'GitHub CLI'),
    XDG_CONFIG_HOME: win.join(L.profile, '.config'), XDG_DATA_HOME: win.join(L.profile, '.local', 'share'),
    XDG_CACHE_HOME: win.join(L.profile, '.cache'), XDG_STATE_HOME: win.join(L.profile, '.local', 'state'),
  })
  return out
}

// ── 명령줄 ────────────────────────────────────────────────────────────────────
/** Windows 명령줄을 프로세스가 받는 인자로 가른다(`CommandLineToArgvW` 의 규칙 — 따옴표 · 따옴표 앞의 역슬래시) */
export function splitCommandLine(line) {
  const s = String(line || '')
  const out = []
  let cur = ''
  let quoted = false
  let any = false
  for (let i = 0; i < s.length;) {
    const c = s[i]
    if (c === '\\') {
      let n = 0
      while (s[i] === '\\') { n++; i++ }
      if (s[i] === '"') {
        cur += '\\'.repeat(Math.floor(n / 2))
        if (n % 2) { cur += '"'; i++ }
      } else cur += '\\'.repeat(n)
      any = true
      continue
    }
    if (c === '"') { quoted = !quoted; any = true; i++; continue }
    if (!quoted && (c === ' ' || c === '\t')) {
      if (any) { out.push(cur); cur = ''; any = false }
      i++
      continue
    }
    cur += c
    any = true
    i++
  }
  if (any) out.push(cur)
  return out
}

const ABSOLUTE = /^[A-Za-z]:[\\/]/

/** 명령줄(글 또는 인자 목록)에 든 절대 경로 — 인자 전체이거나 `=` 뒤의 값이다 */
export function commandLinePaths(line) {
  const args = Array.isArray(line) ? line : splitCommandLine(line)
  const out = []
  for (const arg of args) {
    if (ABSOLUTE.test(arg)) out.push(arg)
    else {
      const eq = arg.indexOf('=')
      if (eq > 0 && ABSOLUTE.test(arg.slice(eq + 1))) out.push(arg.slice(eq + 1))
    }
  }
  return out
}

const HOST_PORT = /(?:\b\d{1,3}(?:\.\d{1,3}){3}|\blocalhost|\[[0-9a-f:]+\]):(\d{1,5})(?!\d)/gi

/** 명령줄의 포트 — `--port N` · `--…-port=N` · `--inspect=[host:]N` 과 `host:port` 꼴만 센다(`--mojo-platform-channel-handle=8000` 같은 수는 포트가 아니다) */
export function commandLinePorts(line) {
  const args = Array.isArray(line) ? line : splitCommandLine(line)
  const out = []
  args.forEach((arg, i) => {
    const flag = /^--?(?:[\w-]*-)?(?:port|inspect(?:-brk)?)(?:=(?:[\w.[\]:]*:)?(\d{1,5}))?$/i.exec(arg)
    if (flag) {
      if (flag[1] !== undefined) out.push(Number(flag[1]))
      else if (/^\d{1,5}$/.test(args[i + 1] || '')) out.push(Number(args[i + 1]))
    }
    for (const m of arg.matchAll(HOST_PORT)) out.push(Number(m[1]))
  })
  return out
}

/** 명령줄이 이 실행의 자리 밖을 가리키는가 — `protected`(사람의 자리) · `outside`(허락한 뿌리 밖) · `port`(금지 포트) 의 목록 */
export function commandLineFindings(line, { allowed, protectedRoots, forbiddenPorts = FORBIDDEN_PORTS }) {
  const args = splitCommandLine(line)
  const out = []
  for (const p of commandLinePaths(args)) {
    if (protectedRoots.some((root) => insidePath(p, root))) out.push({ kind: 'protected', path: p })
    else if (!allowed.some((root) => insidePath(p, root))) out.push({ kind: 'outside', path: p })
  }
  for (const port of new Set(commandLinePorts(args))) if (forbiddenPorts.includes(port)) out.push({ kind: 'port', port })
  return out
}

/** 이 실행의 프로세스 하나의 역할 — 셸 · Chromium 도우미 · 백엔드 · Labs · 엔진 · 엔진의 node 일꾼 · 그 밖. `p` 는 `{exe, cmd}`(PowerShell 스냅숏의 칸) */
export function classifyProcess(p, appDir, productName = FLAVOR.productName) {
  const exe = p && p.exe ? low(p.exe) : ''
  const cmd = (p && p.cmd) || ''
  const app = low(appDir)
  if (exe === win.join(app, `${productName}.exe`).toLowerCase()) {
    const type = /--type=([\w-]+)/.exec(cmd)
    return type ? `helper:${type[1]}` : 'shell'
  }
  if (exe === win.join(app, 'resources', 'python', 'python.exe')) {
    if (/\s-m\s+backend\.serve\b/.test(cmd)) return 'backend'
    if (/\s-m\s+backend\.labs\b/.test(cmd)) return 'labs'
  }
  if (exe === win.join(app, 'resources', 'engine', 'node', 'node.exe')) return /bin\.mjs"?\s+serve\b/.test(cmd) ? 'engine' : 'engine-worker'
  return 'other'
}

/** 우리가 띄우는 프로세스인가 — 그 명령줄은 허락한 뿌리 밖을 하나도 가리키지 않아야 한다. 그 밖(벤더 CLI 의 판 확인 따위)은 이 PC 의 실행 파일을 가리킬 수 있다 */
export function isOurs(role) {
  return ['shell', 'backend', 'labs', 'engine', 'engine-worker'].includes(role) || role.startsWith('helper:')
}

// ── 포트 ──────────────────────────────────────────────────────────────────────
/** `netstat -ano` 의 줄 → `{proto, local:{addr, port}, remote:{addr, port}, state, pid}` */
export function parseNetstat(text) {
  const out = []
  const end = (a) => {
    const i = a.lastIndexOf(':')
    return { addr: a.slice(0, i), port: Number(a.slice(i + 1)) }
  }
  for (const line of String(text || '').split(/\r?\n/)) {
    const m = /^\s*(TCP|UDP)\s+(\S+)\s+(\S+)\s+(?:([A-Z_]+)\s+)?(\d+)\s*$/.exec(line)
    if (m) out.push({ proto: m[1], local: end(m[2]), remote: end(m[3]), state: m[4] || '', pid: Number(m[5]) })
  }
  return out
}

/** 이 실행의 프로세스(`pids`)가 금지 포트를 묶었거나 그쪽에 붙은 줄 */
export function portFindings(rows, pids, forbiddenPorts = FORBIDDEN_PORTS) {
  const out = []
  for (const row of rows) {
    if (!pids.has(row.pid)) continue
    for (const port of [row.local.port, row.remote.port]) {
      if (forbiddenPorts.includes(port)) out.push({ pid: row.pid, port, state: row.state, local: `${row.local.addr}:${row.local.port}`, remote: `${row.remote.addr}:${row.remote.port}` })
    }
  }
  return out
}

// ── 기록의 자격 증명 ──────────────────────────────────────────────────────────
// 감독의 가리개(`chat_engine_supervisor.Redactor`)와 상주 띄우개의 `Hide-Credential` 과 같은 꼴에 열쇠 · 머리 · 비밀의 꼴을 더한다. 찾은 것은 값을 되풀이하지 않는다
const HIDDEN = '<hidden>'
const LABEL = /^\s*(?:\[stderr\]\s*)?(token|pairing ?url|app link)\s*:\s*(\S.*)$/i
const PARAM = /([#?&](?:nabla-)?token=)([^&\s"'<>]+)/gi
const QR_ROW = /^[\s▀▄█]*[▀▄█][\s▀▄█]*$/
const CONNECTION_KEY = /\bnck_[A-Za-z0-9_-]{16,}/g
const BEARER = /\bBearer\s+([A-Za-z0-9._~+/=-]{16,})/g
const SECRET_HEADER = /X-Nabla-Embed-Secret\s*["']?\s*[:=]\s*["']?([^\s"',}]+)/gi
// embed 비밀(32 바이트의 16진수)이 이름에 secret 이 든 칸의 값으로 실린 꼴 — 같은 줄에 secret 이란 낱말과 16진수가 따로 있는 것(엔진 웹의 WebSocket
// 주소의 장치 id 와 `settingsSecretReferences`)은 아니다
const SECRET_HEX = /\b[\w-]*secret[\w-]*["']?\s*[:=]\s*["']?([0-9a-f]{64})\b/gi

/** 기록 한 벌에서 가리지 않은 짝짓기 토큰 · 주소 · QR · 연결 열쇠 · Bearer · embed 비밀의 꼴을 찾는다 — `{file, line, kind, sample}`(sample 은 꼴과 길이뿐) */
export function leakFindings(text, file) {
  const out = []
  String(text || '').split(/\r?\n/).forEach((line, i) => {
    const at = { file, line: i + 1 }
    const label = LABEL.exec(line)
    if (label && !label[2].startsWith(HIDDEN)) out.push({ ...at, kind: 'token label', sample: `${label[1]}: <${label[2].length} characters>` })
    for (const m of line.matchAll(PARAM)) {
      if (m[2] !== HIDDEN && !/^%3Chidden%3E$/i.test(m[2])) out.push({ ...at, kind: 'token parameter', sample: `${m[1]}<${m[2].length} characters>` })
    }
    if (QR_ROW.test(line) && (line.match(/[▀▄█]/g) || []).length >= 8) out.push({ ...at, kind: 'QR row', sample: `<${line.trim().length} block characters>` })
    for (const m of line.matchAll(CONNECTION_KEY)) out.push({ ...at, kind: 'connection key', sample: `nck_<${m[0].length - 4} characters>` })
    for (const m of line.matchAll(BEARER)) if (m[1] !== HIDDEN) out.push({ ...at, kind: 'bearer token', sample: `Bearer <${m[1].length} characters>` })
    for (const m of line.matchAll(SECRET_HEADER)) if (m[1] !== HIDDEN) out.push({ ...at, kind: 'embed secret header', sample: `X-Nabla-Embed-Secret <${m[1].length} characters>` })
    for (const m of line.matchAll(SECRET_HEX)) out.push({ ...at, kind: 'secret-like hex', sample: `<${m[1].length} hex characters>` })
  })
  return out
}


// ── 업데이트의 차등 다운로드 ─────────────────────────────────────────────────
/** `.blockmap`(gzip 한 JSON) → 객체 */
export function parseBlockmap(bytes) {
  return JSON.parse(zlib.gunzipSync(bytes).toString('utf8'))
}

/** electron-updater 의 계획(`downloadPlanBuilder.computeOperations`)과 같은 셈 — 새 설치 파일의 블록 가운데 옛 설치 파일에 같은 체크섬 · 같은 크기로 있는 것은
 * 옛 파일에서 베끼고 나머지를 받는다. 같은 체크섬이 여럿이면 처음 것이 이긴다 */
export function blockmapPlan(oldMap, newMap) {
  const before = oldMap.files[0]
  const after = newMap.files[0]
  const sizes = new Map()
  before.checksums.forEach((sum, i) => { if (!sizes.has(sum)) sizes.set(sum, before.sizes[i]) })
  let download = 0
  let copy = 0
  let changed = 0
  after.checksums.forEach((sum, i) => {
    const size = after.sizes[i]
    if (sizes.get(sum) === size) copy += size
    else {
      download += size
      changed++
    }
  })
  return { size: download + copy, download, copy, changed, blocks: after.checksums.length }
}

const kb = (text) => Number(String(text).replace(/,/g, ''))

/** 셸의 기록(`desktop.log` — electron-updater 의 로거 자리)이 말하는 차등 다운로드 — 계획을 세웠고 되돌아가지 않았으면 `differential`, 옛 블록 지도를
 * 캐시에서 읽었는가(`cachedBlockmap`, 시도가 없으면 null), 받은 크기와 비율 */
export function differentialLog(text) {
  const out = { differential: false, fallback: false, cachedBlockmap: null, changedBlocks: null, fullKB: null, downloadKB: null, percent: null }
  let attempted = false
  let uncached = false
  for (const line of String(text || '').split(/\r?\n/)) {
    if (/Download block maps \(old:/.test(line)) attempted = true
    if (/No cached blockmap for the old installer/.test(line)) { attempted = true; uncached = true }
    const changed = /File has (\d+) changed blocks/.exec(line)
    if (changed) out.changedBlocks = Number(changed[1])
    const plan = /Full: ([\d,.]+) KB, To download: ([\d,.]+) KB \((\d+)%\)/.exec(line)
    if (plan) {
      out.fullKB = kb(plan[1])
      out.downloadKB = kb(plan[2])
      out.percent = Number(plan[3])
    }
    if (/Cannot download differentially, fallback to full download/.test(line)) out.fallback = true
  }
  out.cachedBlockmap = attempted ? !uncached : null
  out.differential = out.downloadKB !== null && !out.fallback
  return out
}

// ── 실행의 바탕(update-smoke 도 쓴다) ─────────────────────────────────────────
export const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

// 이 스모크 프로세스가 뜬 때 — 스냅숏이 명령줄의 홈으로 고르는 고아는 그 뒤에 뜬 것뿐이다(그 앞의 것은 이 실행의 것일 수 없다)
const SMOKE_STARTED = Date.now() - Math.round(process.uptime() * 1000)

// PowerShell 의 공통 앞부분 — 멈춤은 오류로, 때는 UTC 로 읽는다(CIM 의 DateTime 이든 ISO 글이든). 아래 스크립트는 JS 의 글 틀 안이라 역빗금 · 역따옴표를 쓰지
// 않는다(문자는 번호로 짓는다)
const PS_PRELUDE = `
$ErrorActionPreference = 'Stop'
$inv = [Globalization.CultureInfo]::InvariantCulture
function ConvertTo-Utc($v) {
  if ($null -eq $v) { return $null }
  if ($v -is [DateTime]) { return $v.ToUniversalTime() }
  $s = [string]$v
  if ($s -eq '') { return $null }
  return [DateTime]::Parse($s, $inv, [Globalization.DateTimeStyles]::RoundtripKind).ToUniversalTime()
}
`

/** 이 실행의 프로세스를 고른다 — 남의 프로세스의 명령줄은 PowerShell 밖으로 나오지 않는다. Windows 는 끝난 프로세스의 PID 를 곧 남에게 다시 주므로 PID 하나로는
 * 아무것도 고르지 않는다. 프로세스를 뜬 차례로 한 번 지나며(부모가 아이보다 먼저 정해진다) 다음 차례로 고른다.
 *   1. 스모크 자신과 그 진짜 조상은 고르지 않는다(명령줄에 스크래치 홈이 든다).
 *   2. 뿌리(`tree`) — 스모크가 띄운 프로세스(Playwright 가 시험판을 감싼 cmd.exe) 가운데 PID · 뜬 때 · 실행 파일이 띄울 때 읽은 신원 그대로인 것. 끝난
 *      뿌리의 PID 를 받은 남은 뜬 때가 다르다.
 *   3. 고른 것(`tree` · `app`)의 진짜 자식(`tree`) — 진짜 부모는 부모 PID 의 프로세스가 아이보다 먼저 떴을 때만이다. 늦게 뜬 것은 끝난 부모의 PID 를 받은 남이다.
 *   4. 앱 폴더의 실행 파일에서 뜬 것(`app`).
 *   5. 스모크가 띄운 그 밖의 것(이 PowerShell · 로컬 피드 · taskkill)과 그 자손은 고르지 않는다 — 스모크가 제 몸을 끝내지 않게.
 *   6. `home` 은 명령줄로 고른 것이라 가장 약하다 — 진짜 부모가 사라진 고아이고, 스모크보다 늦게 떴고, 명령줄이 스크래치 홈을 폴더 하나로(뒤가 `\` · `/` ·
 *      따옴표 · 빈칸 · 끝) 가리킬 때만 고르고(`<홈>.report.json` · `<홈>2` · `<홈>-builds` 는 아니다), 그 자손도 `home` 이다. 부모가 살아 있는 남(사람이나 다른
 *      에이전트의 폴러 · tail)은 고르지 않는다.
 * `SMOKE_FIXTURE`(시험)가 있으면 Win32_Process 대신 그 JSON 표를 읽는다. */
const SNAPSHOT_SCRIPT = PS_PRELUDE + `
$roots = @{}
foreach ($r in (ConvertFrom-Json $env:SMOKE_ROOTS)) { $roots[[int]$r.pid] = @{ created = ConvertTo-Utc $r.created; exe = ([string]$r.exe).ToLowerInvariant() } }
$appDir = ([string]$env:SMOKE_APP).ToLowerInvariant()
$scratch = ([string]$env:SMOKE_HOME).ToLowerInvariant()
$self = [int]$env:SMOKE_SELF
$since = ConvertTo-Utc $env:SMOKE_SINCE
if ($env:SMOKE_FIXTURE) {
  $source = foreach ($f in (ConvertFrom-Json ([IO.File]::ReadAllText($env:SMOKE_FIXTURE)))) {
    [pscustomobject]@{ ProcessId = $f.pid; ParentProcessId = $f.ppid; Name = $f.name; ExecutablePath = $f.exe; CommandLine = $f.cmd; CreationDate = $f.created; WorkingSetSize = $f.ws }
  }
} else {
  $source = Get-CimInstance -ClassName Win32_Process -Property ProcessId,ParentProcessId,Name,ExecutablePath,CommandLine,CreationDate,WorkingSetSize
}
$all = foreach ($p in $source) {
  [pscustomobject]@{ id = [int]$p.ProcessId; ppid = [int]$p.ParentProcessId; name = $p.Name; exe = $p.ExecutablePath; cmd = $p.CommandLine
    low = ([string]$p.ExecutablePath).ToLowerInvariant(); created = ConvertTo-Utc $p.CreationDate; ws = [int64]$p.WorkingSetSize }
}
$byId = @{}
foreach ($p in $all) { $byId[$p.id] = $p }
function Get-RealParent($p) {
  $q = $byId[$p.ppid]
  if ($null -eq $q -or $q.id -eq $p.id -or $null -eq $q.created -or $null -eq $p.created -or $q.created -gt $p.created) { return $null }
  return $q
}
$bounds = [char[]](92, 34, 39, 32, 9, 10, 13, 59, 44)
function Test-Home($cmd) {
  if (-not $scratch -or -not $cmd) { return $false }
  $c = ([string]$cmd).ToLowerInvariant().Replace([char]47, [char]92)
  $i = $c.IndexOf($scratch, [StringComparison]::Ordinal)
  while ($i -ge 0) {
    $j = $i + $scratch.Length
    if ($j -ge $c.Length -or $bounds -contains $c[$j]) { return $true }
    $i = $c.IndexOf($scratch, $i + 1, [StringComparison]::Ordinal)
  }
  return $false
}
$skip = @{}
$cur = $byId[$self]; $hops = 0
while ($null -ne $cur -and -not $skip.ContainsKey($cur.id) -and $hops -lt 64) { $skip[$cur.id] = $true; $cur = Get-RealParent $cur; $hops++ }
$own = @{}; $picked = @{}
foreach ($p in ($all | Sort-Object created)) {
  $id = $p.id
  if ($skip.ContainsKey($id) -or $picked.ContainsKey($id)) { continue }
  $root = $roots[$id]
  if ($null -ne $root -and $null -ne $p.created -and $null -ne $root.created -and $p.created -eq $root.created -and $p.low -eq $root.exe) { $picked[$id] = 'tree'; continue }
  $parent = Get-RealParent $p
  $up = $null
  if ($null -ne $parent) { $up = $picked[$parent.id] }
  if ($up -eq 'tree' -or $up -eq 'app') { $picked[$id] = 'tree'; continue }
  if ($appDir -and $p.low.StartsWith($appDir, [StringComparison]::Ordinal)) { $picked[$id] = 'app'; continue }
  if ($null -ne $parent -and ($parent.id -eq $self -or $own.ContainsKey($parent.id))) { $own[$id] = $true; continue }
  if ($up -eq 'home') { $picked[$id] = 'home'; continue }
  if ($null -eq $parent -and $null -ne $since -and $null -ne $p.created -and $p.created -gt $since -and (Test-Home $p.cmd)) { $picked[$id] = 'home' }
}
$out = foreach ($id in $picked.Keys) {
  $p = $byId[$id]
  [pscustomobject]@{ pid = $id; ppid = $p.ppid; name = $p.name; exe = $p.exe; cmd = $p.cmd
    created = if ($null -ne $p.created) { $p.created.ToString('o') } else { $null }; ws = $p.ws; why = $picked[$id] }
}
ConvertTo-Json -InputObject @($out) -Depth 3 -Compress
`

/** Windows PowerShell 로 스크립트를 돌려 JSON 목록을 받는다 — `env` 는 스모크의 env 위에 얹는다 */
function powershellJson(script, env, what) {
  const res = spawnSync(POWERSHELL, ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', script],
    { env: { ...process.env, ...env }, encoding: 'utf8', windowsHide: true, maxBuffer: 64 * 1024 * 1024, timeout: 60_000 })
  if (res.error || res.status !== 0) throw new Error(`${what} failed: ${res.error ? res.error.message : res.stderr.trim().slice(0, 400)}`)
  const text = res.stdout.trim()
  const list = text ? JSON.parse(text) : []
  return (Array.isArray(list) ? list : [list]).filter(Boolean)
}

const byStart = (a, b) => (a.created === b.created ? a.pid - b.pid : a.created === null ? 1 : b.created === null ? -1 : a.created < b.created ? -1 : 1)

/** 이 실행의 프로세스 스냅숏 — `[{pid, ppid, name, exe, cmd, created, ws, why, role}]`, 뜬 차례. `roots` 는 띄울 때 읽은 신원(`{pid, created, exe}`)이다 —
 * 맨 PID 는 받지 않는다(그 PID 는 이미 남의 것일 수 있다). `since` 앞에 뜬 고아는 명령줄로 고르지 않는다. `self` · `fixture` 는 시험이 바꾼다 */
export function processSnapshot({ roots = [], appDir, home, since = SMOKE_STARTED, self = process.pid, fixture = null }) {
  const ids = [...roots]
  for (const r of ids) {
    if (!r || typeof r !== 'object' || !Number.isInteger(r.pid) || typeof r.created !== 'string' || typeof r.exe !== 'string') {
      throw new Error('process snapshot roots are identities ({pid, created, exe}) read while the smoke held the process, not bare PIDs')
    }
  }
  const env = { SMOKE_ROOTS: JSON.stringify(ids.map(({ pid, created, exe }) => ({ pid, created, exe }))), SMOKE_APP: low(appDir) + '\\', SMOKE_HOME: low(home),
    SMOKE_SELF: String(self), SMOKE_SINCE: new Date(since).toISOString(), SMOKE_FIXTURE: fixture ? win.resolve(fixture) : '' }
  return powershellJson(SNAPSHOT_SCRIPT, env, 'process snapshot').sort(byStart).map((p) => ({ ...p, role: classifyProcess(p, appDir) }))
}

// PID 들의 지금 신원 — 뜬 때는 스냅숏과 같은 꼴(UTC 의 'o')이다
const IDENTITY_SCRIPT = PS_PRELUDE + `
$ids = @($env:SMOKE_PIDS -split ',' | Where-Object { $_ } | ForEach-Object { [int]$_ })
$out = @()
if ($ids.Count -gt 0) {
  $filter = ($ids | ForEach-Object { 'ProcessId = ' + $_ }) -join ' OR '
  $out = foreach ($p in (Get-CimInstance -ClassName Win32_Process -Filter $filter -Property ProcessId,Name,ExecutablePath,CreationDate)) {
    $c = ConvertTo-Utc $p.CreationDate
    [pscustomobject]@{ pid = [int]$p.ProcessId; name = $p.Name; exe = $p.ExecutablePath; created = if ($null -ne $c) { $c.ToString('o') } else { $null } }
  }
}
ConvertTo-Json -InputObject @($out) -Depth 3 -Compress
`

/** 지금 그 PID 들을 쥔 프로세스의 신원 — `Map(pid → {pid, name, exe, created})`. 없는 PID 는 빠진다 */
export function processIdentities(pids) {
  const ids = [...new Set([...pids].filter((pid) => Number.isInteger(pid) && pid > 0))]
  if (!ids.length) return new Map()
  return new Map(powershellJson(IDENTITY_SCRIPT, { SMOKE_PIDS: ids.join(',') }, 'process identity').map((p) => [p.pid, p]))
}

/** 목록 가운데 아직 그 신원 그대로(같은 PID · 같은 뜬 때) 도는 것 */
export function stillRunning(list) {
  const now = processIdentities(list.map((p) => p.pid))
  return list.filter((p) => {
    const seen = now.get(p.pid)
    return Boolean(seen && seen.created && seen.created === p.created)
  })
}

/** `netstat -ano` 의 TCP · TCPv6 줄 */
export function netstatRows() {
  const rows = []
  for (const proto of ['TCP', 'TCPv6']) {
    const res = spawnSync(win.join(SYSTEM32, 'NETSTAT.EXE'), ['-ano', '-p', proto], { encoding: 'utf8', windowsHide: true, timeout: 60_000 })
    if (res.error || res.status !== 0) throw new Error(`netstat failed: ${res.error ? res.error.message : res.status}`)
    rows.push(...parseNetstat(res.stdout))
  }
  return rows
}

/** 묶여 있는 포트 — 듣는 줄의 소유 PID(없으면 빈 목록) */
export function listeners(rows, port) {
  return [...new Set(rows.filter((r) => r.state === 'LISTENING' && r.local.port === port).map((r) => r.pid))]
}

/** 이미지 이름으로 떠 있는 프로세스의 PID — tasklist 의 CSV */
export function runningImages(names) {
  const res = spawnSync(win.join(SYSTEM32, 'tasklist.exe'), ['/FO', 'CSV', '/NH'], { encoding: 'utf8', windowsHide: true, timeout: 60_000 })
  if (res.error || res.status !== 0) throw new Error('tasklist failed')
  const wanted = new Set(names.map((n) => n.toLowerCase()))
  const out = []
  for (const line of res.stdout.split(/\r?\n/)) {
    const m = /^"([^"]+)","(\d+)"/.exec(line)
    if (m && wanted.has(m[1].toLowerCase())) out.push({ image: m[1], pid: Number(m[2]) })
  }
  return out
}

// 신원으로 끝내기 — 프로세스의 핸들을 먼저 잡는다(잡은 동안 그 PID 는 남에게 가지 않는다). 그 핸들로 읽은 뜬 때가 스냅숏의 것과 같을 때만(CIM 의 뜬 때는
// 마이크로초까지라 그 자리에서 자른다) 같은 핸들로 끝낸다. 상태는 `ended` · `reused`(그 PID 를 이제 남이 쥔다) · `gone`(이미 끝났다) · `denied`(열 수 없다)
const END_SCRIPT = PS_PRELUDE + `
$out = foreach ($w in (ConvertFrom-Json $env:SMOKE_END)) {
  $id = [int]$w.pid
  $state = 'gone'
  try {
    $p = [System.Diagnostics.Process]::GetProcessById($id)
    $held = $false
    try { $null = $p.Handle; $held = $true } catch { $state = 'denied' }
    if ($held) {
      $want = (ConvertTo-Utc $w.created).Ticks
      $have = $p.StartTime.ToUniversalTime().Ticks
      if (($have - ($have % 10)) -eq ($want - ($want % 10))) { $state = 'ending'; $p.Kill(); $state = 'ended' } else { $state = 'reused' }
    }
  } catch {
    if ($state -eq 'ending') { $state = 'gone' }
  }
  [pscustomobject]@{ pid = $id; state = $state }
}
ConvertTo-Json -InputObject @($out) -Depth 3 -Compress
`

/** 이 실행의 프로세스를 신원(`{pid, created}` — 스냅숏 · `processIdentities` 의 꼴)으로 끝낸다. 먼저 뜬 것(부모)부터 하나씩이고 자손을 PID 로 따라가지 않는다
 * (스냅숏이 이미 진짜 자손을 골랐다). 스모크 자신과 뜬 때를 모르는 것은 건드리지 않는다. `[{pid, state}]` */
export function endProcesses(list) {
  const want = list.filter((p) => p && Number.isInteger(p.pid) && p.pid > 0 && p.pid !== process.pid && typeof p.created === 'string').sort(byStart)
  if (!want.length) return []
  return powershellJson(END_SCRIPT, { SMOKE_END: JSON.stringify(want.map(({ pid, created }) => ({ pid, created }))) }, 'ending processes')
}

const holding = (proc) => Boolean(proc) && proc.exitCode === null && proc.signalCode === null
// Playwright(1.62)는 Windows 에서 Electron 을 `shell: true` 로 띄운다 — 쥔 프로세스는 node 가 고른 셸(ComSpec 의 cmd.exe)이고 시험판은 그 자식이다
const COMSPEC = process.env.ComSpec || win.join(SYSTEM32, 'cmd.exe')

/** 띄운 셸을 뿌리로 잡는다 — Playwright(node)가 그 프로세스의 핸들을 쥐고 끝남을 아직 거두지 않았으면 그 PID 는 남에게 가지 않으므로 지금 읽은 신원이 그
 * 프로세스의 것이다. 실행 파일이 `exe` 도, 그것을 감싼 셸(cmd.exe)도 아니면 잡지 않고 그 핸들로 끝낸 뒤 멈춘다 */
export function holdRoot(ctx, proc, exe) {
  const seen = processIdentities([proc.pid]).get(proc.pid)
  if (!seen || !seen.created || !seen.exe || ![low(exe), low(COMSPEC)].includes(low(seen.exe))) {
    if (holding(proc)) proc.kill()
    throw new Error(`the launched process ${proc.pid} is not ${exe} (${seen && seen.exe ? seen.exe : 'it is already gone'})`)
  }
  const root = { pid: proc.pid, created: seen.created, exe: seen.exe, proc }
  ctx.roots.set(proc.pid, root)
  return root
}

/** 아직 쥔 뿌리의 신원 — node 가 끝남을 거둔(핸들을 놓은) 셸은 뿌리에서 지운다. 그 PID 는 이제 남의 것일 수 있다 */
export function liveRoots(ctx) {
  for (const [pid, root] of ctx.roots) if (!holding(root.proc)) ctx.roots.delete(pid)
  return [...ctx.roots.values()].map(({ pid, created, exe }) => ({ pid, created, exe }))
}

/** 마지막 막이 — 아직 쥔 뿌리를 그 핸들로 끝낸다(node 의 kill 은 쥔 핸들에 TerminateProcess 를 건다 — PID 로 다시 찾지 않는다). 뿌리 하나만이다 — 그
 * 아래(셸이 감싼 시험판과 그 자손)는 스냅숏의 쓸기(`sweepAtEnd`)가 신원으로 끝낸다. 끝낸 PID 목록 */
export function endRoots(ctx) {
  const ended = []
  for (const root of ctx.roots.values()) if (holding(root.proc) && root.proc.kill()) ended.push(root.pid)
  return ended
}

/** 이 실행의 스냅숏 — 쥔 뿌리 · 앱 폴더 · 스크래치 홈 · 스모크가 시작한 때로 */
export function runSnapshot(ctx) {
  return processSnapshot({ roots: liveRoots(ctx), appDir: ctx.layout.dir, home: ctx.home, since: ctx.since })
}

/** 실제 자리의 있음 · 바뀐 때 — 폴더의 목록은 읽지 않는다 */
export function placeStamps(places) {
  const out = {}
  for (const place of places) {
    try {
      out[place] = { exists: true, mtimeMs: fs.statSync(place).mtimeMs }
    } catch {
      out[place] = { exists: false }
    }
  }
  return out
}

/** 트리의 파일 수 · 바이트 */
export function treeTotals(root) {
  const totals = { files: 0, bytes: 0 }
  if (!fs.existsSync(root)) return totals
  for (const file of walk(root)) {
    totals.files += 1
    totals.bytes += fs.statSync(file).size
  }
  return totals
}

/** 스크래치 트리를 지운다 — lstat 으로 걸어 링크 · 정션은 링크만 끊고 따라가지 않는다(데이터 뿌리의 `.cli-home` 은 프로필의 자리를 가리키는 링크를 품는다) */
export function removeTree(place) {
  let st
  try {
    st = fs.lstatSync(place)
  } catch (err) {
    if (err.code === 'ENOENT') return
    throw err
  }
  if (st.isSymbolicLink()) {
    fs.unlinkSync(place)
    return
  }
  if (st.isDirectory()) {
    for (const name of fs.readdirSync(place)) removeTree(path.join(place, name))
    fs.rmdirSync(place, { maxRetries: 5, retryDelay: 300 })
    return
  }
  fs.unlinkSync(place)
}

/** 스크래치 홈을 만든다 — 없거나 비었으면 만들고 표지를 둔다. 표지가 있는 홈은 `fresh` 일 때만 비우고 다시 쓴다(표지 없는 폴더는 지우지 않는다) */
export function prepareHome(home, { fresh }) {
  const L = scratchLayout(home)
  if (fs.existsSync(L.home) && fs.readdirSync(L.home).length) {
    if (!fs.existsSync(path.join(L.home, MARKER))) throw new Error(`${L.home} is not empty and was not made by a smoke run; pick another --home`)
    if (!fresh) throw new Error(`${L.home} holds an earlier smoke run; pass --fresh to clear it`)
    removeTree(L.home)
  }
  for (const dir of [L.home, L.profile, L.local, L.roaming, L.temp]) fs.mkdirSync(dir, { recursive: true })
  fs.writeFileSync(path.join(L.home, MARKER), JSON.stringify({ made: new Date().toISOString() }) + '\n')
  return L
}

/** 기록으로 볼 파일 — 데이터 뿌리 · 엔진 홈 · userData · 스크래치 TEMP 아래의 `*.log` · `*.ndjson` · `*.jsonl` 과 `logs` 폴더의 글. Chromium 의 저장소
 * (leveldb 의 `.log` 는 기록이 아니라 저장소의 쓰기 앞 기록이다) · 캐시 · 엔진의 node_modules · worktree 는 건너뛴다 */
export function logFiles(home) {
  const skip = new Set(['node_modules', 'worktrees', 'cache', 'code cache', 'gpucache', 'dawncache', 'dawngraphitecache', 'dawnwebgpucache', 'grshadercache',
    'graphitedawncache', 'shadercache', 'blob_storage', 'indexeddb', 'local storage', 'session storage', 'shared_proto_db', 'leveldb', 'service worker',
    'webstorage', 'crashpad', '.git'])
  const out = []
  const visit = (dir) => {
    let entries
    try {
      entries = fs.readdirSync(dir, { withFileTypes: true })
    } catch {
      return
    }
    for (const entry of entries) {
      const full = path.join(dir, entry.name)
      if (entry.isSymbolicLink()) continue
      if (entry.isDirectory()) {
        if (!skip.has(entry.name.toLowerCase())) visit(full)
      } else if (/\.(log|ndjson|jsonl)$/i.test(entry.name) || /[\\/]logs[\\/][^\\/]+\.(txt|out|err)$/i.test(full)) {
        out.push(full)
      }
    }
  }
  visit(home)
  return out
}

/** 스크래치 엔진의 공급자 확인이 주인의 계정에 닿았는가 — 엔진 홈의 `caches\<공급자>.json`(엔진이 적은 공급자 상태)에서 인증됨 · 계정 칸의 있음만 본다
 * (값은 읽어 내보내지 않는다). 벤더 CLI 가 스크래치 프로필을 쓰면 모두 인증되지 않음이어야 한다. 이 컴퓨터의 모델 서버(`localModel`)는 계정이 없어도 인증됨으로 적혀 뺀다 */
export function providerSignIns(engineHome) {
  const dir = path.join(engineHome, 'caches')
  const out = []
  let names = []
  try {
    names = fs.readdirSync(dir).filter((name) => name.endsWith('.json') && name !== 'localModel.json')
  } catch {
    return out
  }
  for (const name of names) {
    try {
      const doc = readJson(path.join(dir, name))
      const auth = doc && typeof doc.auth === 'object' && doc.auth ? doc.auth : {}
      if (auth.status === 'authenticated' || auth.email || auth.workspaceId) out.push({ provider: name.replace(/\.json$/, ''), status: auth.status || null })
    } catch {
      // 다 적지 못한 캐시 — 다음 판정이 다시 본다
    }
  }
  return out
}

/** 홈 아래 기록 전부의 새는 꼴 */
export function scanLogs(home) {
  const files = logFiles(home)
  const findings = []
  for (const file of files) {
    let text
    try {
      text = fs.readFileSync(file, 'utf8')
    } catch {
      continue
    }
    findings.push(...leakFindings(text, path.relative(home, file)))
  }
  return { files: files.map((f) => path.relative(home, f)), findings }
}

/** 앱 창(앱 문서)의 브라우저 세션으로 API 를 부른다 — 토큰 파일을 읽지 않는다. `credentials: 'omit'` 은 세션 없이 부르는 대조다 */
export function windowApi(page, route, { method = 'GET', body, credentials = 'same-origin' } = {}) {
  return page.evaluate(async ({ route, method, body, credentials }) => {
    const res = await fetch(route, { method, credentials, headers: body === undefined ? {} : { 'content-type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body) })
    const text = await res.text()
    let json = null
    try {
      json = text ? JSON.parse(text) : null
    } catch {
      json = null
    }
    return { status: res.status, json }
  }, { route, method, body, credentials })
}

export async function waitFor(what, fn, { timeoutMs, everyMs = 500 }) {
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
  throw new Error(`timed out after ${Math.round(timeoutMs / 1000)}s waiting for ${what}${last ? ` (${last.message})` : ''}`)
}

/** Playwright 의 `_electron` — 프런트의 node_modules 에서 빌린다 */
export function electronDriver() {
  try {
    return require(path.join(REPO, 'frontend', 'node_modules', 'playwright'))._electron
  } catch (err) {
    throw new Error(`Playwright is not installed in frontend/node_modules (run npm ci there): ${String(err && err.message).split('\n')[0]}`)
  }
}

/** 엔진 층이 자기 웹(`dist/client`)을 싣는가 - PR-U2c(D685 M3) 전의 커밋에서 구운 층만 그렇다. 핀이 그 전이면 설치본의 층도 그 모양이다 */
export function engineServesWeb(engineDir) {
  return fs.existsSync(path.join(engineDir, 'server', 'apps', 'server', 'dist', 'client', 'index.html'))
}

/** 앱 폴더가 시험 정체성의 `win-unpacked` 인가 — 실행 파일 · 시험 스위치 · 엔진 층의 매니페스트 */
export function appLayout(appDir) {
  const dir = win.resolve(appDir)
  const out = {
    dir,
    exe: win.join(dir, `${FLAVOR.productName}.exe`),
    python: win.join(dir, 'resources', 'python', 'python.exe'),
    engine: win.join(dir, 'resources', 'engine'),
    node: win.join(dir, 'resources', 'engine', 'node', 'node.exe'),
    testSwitch: win.join(dir, 'resources', 'test-switch.json'),
  }
  for (const [name, file] of Object.entries({ exe: out.exe, python: out.python, node: out.node, 'test switch': out.testSwitch })) {
    if (!fs.existsSync(file)) throw new Error(`${dir} is not an unpacked test build with the chat engine: no ${name} (${file})`)
  }
  out.manifest = readJson(win.join(out.engine, ENGINE_MANIFEST))
  out.servesWeb = engineServesWeb(out.engine)
  return out
}

/** 띄우기 전 — 사람이 깐 Nabla · Nabla Test 가 떠 있지 않고 시험판의 셸 · 피드 포트가 비어 있다(`ports`). 문제 목록 */
export function preflightProblems(ports) {
  const problems = []
  for (const p of runningImages(['Nabla.exe', `${FLAVOR.productName}.exe`, 'Nabla Dev.exe'])) {
    problems.push(`${p.image} is running (process ${p.pid}); close it first - the smoke never stops an app it did not start`)
  }
  const rows = netstatRows()
  for (const port of ports) {
    const who = listeners(rows, port)
    if (who.length) problems.push(`port ${port} is taken (process ${who.join(', ')})`)
  }
  return problems
}

// ── 판정 기록 ─────────────────────────────────────────────────────────────────
// 판정은 둘이다 — `check` 는 적고 이어 간다(하나의 어긋남이 뒤의 측정을 가리지 않게), `must` 는 뒤의 단계가 기대는 것이라 어긋나면 멈춘다. `soft` 는 기다림이
// 든 단계를 감싸 시간 넘김도 어긋남 하나로 적고 이어 간다. 끝의 판정은 적힌 것 전부가 맞았는가다.
export function createReport(kind) {
  const report = { kind, started: new Date().toISOString(), checks: [], numbers: {}, notes: [], ok: null }
  const say = (...a) => console.log(`[${kind}]`, ...a)
  const shown = (detail) => (detail === undefined ? '' : `: ${typeof detail === 'string' ? detail : JSON.stringify(detail)}`)
  const record = (name, ok, detail) => {
    report.checks.push({ name, ok: Boolean(ok), ...(detail === undefined ? {} : { detail }) })
    say(ok ? 'ok' : 'FAIL', `${name}${ok ? '' : shown(detail)}`)
    return Boolean(ok)
  }
  const check = (name, ok, detail) => record(name, ok, detail)
  const must = (name, ok, detail) => {
    if (!record(name, ok, detail)) throw new Error(`${name}${shown(detail)}`)
  }
  const soft = async (name, fn) => {
    try {
      return await fn()
    } catch (err) {
      record(name, false, String((err && err.message) || err).split('\n')[0])
      return null
    }
  }
  const note = (text) => {
    report.notes.push(text)
    say('note', text)
  }
  const number = (name, value) => {
    report.numbers[name] = value
    say('measure', name, typeof value === 'object' ? JSON.stringify(value) : value)
  }
  return { report, say, check, must, soft, note, number }
}

const ms = (since) => Date.now() - since

function percentile(values, p) {
  if (!values.length) return null
  const sorted = [...values].sort((a, b) => a - b)
  return sorted[Math.min(sorted.length - 1, Math.floor((p / 100) * sorted.length))]
}

const round = (v) => (v === null || v === undefined ? v : Math.round(v * 10) / 10)

// ── 앱 띄우기와 엔진 보기 ─────────────────────────────────────────────────────
/** 시험판을 스크래치 env 로 띄우고 앱 문서가 설 때까지 — `{app, page, origin, pid, launchedAt, backendReadyMs}`. `args` 는 셸의 인자(설치 프로그램이 새 판을
 * 띄울 때의 `--updated`). 띄운 셸은 그 신원으로 `ctx.roots` 에 든다(`holdRoot`) */
export async function launchApp(ctx, { args = [] } = {}) {
  const launchedAt = Date.now()
  const app = await ctx.electron.launch({ executablePath: ctx.layout.exe, args, env: ctx.env, cwd: ctx.home, timeout: 120_000 })
  const { pid } = holdRoot(ctx, app.process(), ctx.layout.exe)
  const page = await app.firstWindow({ timeout: 120_000 })
  await page.waitForURL(/^http:\/\/127\.0\.0\.1:\d+\/$/, { timeout: 180_000 })
  return { app, page, origin: new URL(page.url()).origin, pid, launchedAt, backendReadyMs: ms(launchedAt) }
}

/** 감독의 상태 — `GET /api/engine/status`(브라우저 세션) */
export async function engineStatus(page) {
  const res = await windowApi(page, '/api/engine/status')
  if (res.status !== 200) throw new Error(`GET /api/engine/status -> ${res.status}`)
  return res.json
}

export function readStateFile(root) {
  try {
    return readJson(path.join(root, 'engine.json'))
  } catch {
    return null
  }
}

/** 엔진이 돈다(감독 running · 닿음 · 상태 파일) — `{status, state}`. `notState` 를 주면 그 상태 파일의 엔진(PID 와 뜬 때 — 다시 띄운 엔진이 같은 PID 를
 * 받을 수 있다)이 아닌 새 엔진을 기다린다 */
export async function waitEngineRunning(page, root, { timeoutMs, notState = null }) {
  const isNew = (state) => !notState || state.pid !== notState.pid || state.started !== notState.started
  return waitFor('the chat engine to run', async () => {
    const status = await engineStatus(page)
    const state = readStateFile(root)
    if (status && status.managed && status.managed.state === 'running' && status.reachable === true && state && state.pid && isNew(state)) {
      return { status, state }
    }
    return null
  }, { timeoutMs, everyMs: 500 })
}

/** Chat 탭의 네이티브 런타임(D685 M3)이 섰다 — 앱 문서 안의 런타임 화면(`[data-nabla-runtime]`)의 Locator. 다리 틀(iframe)은 없다 */
export async function nativeChat(page, { timeoutMs = 60_000 } = {}) {
  const host = page.getByTestId('runtime-chat')
  await waitFor('the Chat tab to show the native runtime', async () => (await host.getAttribute('data-view')) === 'ready', { timeoutMs, everyMs: 250 })
  const chat = host.locator('[data-nabla-runtime]').first()
  await chat.waitFor({ state: 'attached', timeout: timeoutMs })
  return chat
}

/** Chat 탭 안의 틀 수 — 네이티브 Chat 은 앱 문서에서 돌고 틀을 쓰지 않는다(첫 화면에는 남의 내용을 가두는 상자도 없다) */
export function chatFrames(page) {
  return page.evaluate(() => document.querySelectorAll('[data-testid="runtime-chat"] iframe').length)
}

// 엔진 웹의 첫 화면에서 사람이 누르는 단추 — 에이전트가 하나도 준비되지 않은 홈의 환영 화면(`/welcome`)과 프로젝트가 없는 첫 화면. 둘 다 모델을 부르지 않는다
const ENGINE_FIRST_STEPS = ['Start without an agent', 'Start without a project']
// 로그인한 엔진 웹만 그리는 것 — 환영 화면 · 프로젝트 없는 첫 화면의 단추나 composer 가 보이면 짝짓기 화면이 아니다
const SIGNED_IN_BUTTONS = ['Start', 'Start without an agent', 'Add more agents', 'Add project', 'Start without a project']

/** 네이티브 Chat 이 그린 것 — 짝짓기 화면이 아니고(주소에 자격이 남지 않음) 로그인한 런타임만 그리는 화면인가. 처음 실행이면 환영 화면 · 프로젝트 없는 첫 화면을
 * 사람처럼 지나 composer 까지 간다(`Start without an agent` · `Start without a project`) */
export async function chatReady(chat, { timeoutMs = 60_000, startScratch = true } = {}) {
  const look = () => chat.evaluate((root, known) => {
    const buttons = [...root.querySelectorAll('button')].filter((b) => b.getClientRects().length > 0).map((b) => b.textContent.trim()).filter(Boolean)
    return {
      path: location.pathname,
      tokenInAddress: /(^|[#?&])token=/.test(location.hash + location.search),
      composer: Boolean(root.querySelector('[data-testid="composer-editor"]')),
      signedIn: buttons.some((b) => known.includes(b)),
      buttons: buttons.slice(0, 30),
    }
  }, SIGNED_IN_BUTTONS)
  const first = await waitFor('the engine web to render', async () => {
    const view = await look()
    return view.composer || view.signedIn ? view : null
  }, { timeoutMs, everyMs: 300 })
  let view = first
  const steps = []
  for (let i = 0; i < ENGINE_FIRST_STEPS.length && startScratch && !view.composer; i++) {
    const next = ENGINE_FIRST_STEPS.find((name) => view.buttons.includes(name))
    if (!next) break
    await chat.getByRole('button', { name: next, exact: true }).click({ timeout: 15_000 })
    steps.push(next)
    view = await waitFor(`the engine web after ${next}`, async () => {
      const now = await look()
      return now.composer || !now.buttons.includes(next) ? now : null
    }, { timeoutMs: 30_000, everyMs: 300 })
  }
  return { path: first.path, tokenInAddress: first.tokenInAddress, signedIn: first.signedIn || first.composer, composer: view.composer, steps,
    buttons: view.composer ? [] : view.buttons }
}

/** 처음 여는 화면을 그 끝의 단추(쓸 에이전트가 없으면 `Skip for now`, 있으면 `Start`)로 닫는다 — 떠 있었는가 */
export async function dismissOnboarding(page, { timeoutMs = 15_000 } = {}) {
  const window = page.getByTestId('first-run-window')
  const shown = await window.waitFor({ state: 'visible', timeout: timeoutMs }).then(() => true, () => false)
  if (shown) {
    await page.getByTestId('first-run-actions').getByRole('button').first().click({ timeout: 15_000 })
    await window.waitFor({ state: 'detached', timeout: 15_000 })
  }
  return shown
}

/** 앱 창의 스크린숏(증거) — 스크래치 홈의 `shots` 아래. 실패해도 판정을 멈추지 않는다 */
export async function shot(page, home, name) {
  try {
    const dir = path.join(home, 'shots')
    fs.mkdirSync(dir, { recursive: true })
    const file = path.join(dir, `${name}.png`)
    await page.screenshot({ path: file, timeout: 15_000 })
    return file
  } catch {
    return null
  }
}

/** 창을 닫는다(사람의 닫기 — 셸이 묻고 백엔드 · 엔진을 끝낸다). 닫힌 때까지의 밀리초 */
export async function closeApp(run, { timeoutMs = 90_000 } = {}) {
  const t0 = Date.now()
  const closed = run.app.waitForEvent('close', { timeout: timeoutMs })
  await run.app.evaluate(({ BrowserWindow }) => { for (const w of BrowserWindow.getAllWindows()) w.close() }).catch(() => {})
  await closed
  return ms(t0)
}

/** 셸이 닫힌 뒤 이 실행의 프로세스가 하나도 남지 않는가 — 남은 것 목록(시간 안에 사라지지 않은 것). 기다리는 사이 끝난 셸은 뿌리에서 빠진다(`liveRoots`) */
export async function leftovers(ctx, { timeoutMs = 30_000 } = {}) {
  const deadline = Date.now() + timeoutMs
  let left = []
  do {
    left = runSnapshot(ctx)
    if (!left.length) return []
    await delay(1000)
  } while (Date.now() < deadline)
  return left
}

/** 남은 것을 신원으로 끝낸다(`endProcesses`) — 이 실행의 것만 고른 스냅숏이다. 명령줄로 고른 것(`home`)도 자손을 PID 로 따라가지 않고 그 하나만 끝낸다.
 * 판정에 적을 목록(고른 까닭과 끝낸 결과)을 돌려준다 — 잘못 고른 것이 있으면 기록에 보인다 */
export function endLeftovers(list) {
  const states = new Map(endProcesses(list).map((r) => [r.pid, r.state]))
  return list.map((p) => ({ pid: p.pid, created: p.created, role: p.role, name: p.name, why: p.why, ended: states.get(p.pid) || 'not ended' }))
}

// ── 엔진 인수 실행 ────────────────────────────────────────────────────────────
function dataRoot(L) {
  return path.join(L.local, FLAVOR.dataFolder, 'data')
}

function engineHome(L) {
  return path.join(L.local, FLAVOR.dataFolder, 'engine')
}

/** 이 실행의 셸 · 백엔드 · 엔진(과 그 자식)의 명령줄 판정과 역할 · 메모리 */
function judgeProcesses(ctx, t, label) {
  const list = runSnapshot(ctx)
  const roles = {}
  for (const p of list) roles[p.role] = (roles[p.role] || 0) + 1
  const allowed = [ctx.layout.dir, ctx.home]
  const findings = []
  for (const p of list) {
    if (!isOurs(p.role)) continue
    for (const f of commandLineFindings(p.cmd || '', { allowed, protectedRoots: ctx.real.protected })) findings.push({ pid: p.pid, role: p.role, ...f })
  }
  const others = list.filter((p) => p.role === 'other')
  for (const p of others) {
    // 셸 · 백엔드 · 엔진이 띄운 그 밖의 것(벤더 CLI 의 판 확인 · conpty 등) — 실행 파일은 이 PC 의 것일 수 있지만 사람의 자리 · 금지 포트를 가리키면 안 된다
    for (const f of commandLineFindings(p.cmd || '', { allowed: [p.exe ? win.dirname(p.exe) : ctx.home, ctx.layout.dir, ctx.home, SYSTEM32.slice(0, 10)],
      protectedRoots: ctx.real.protected })) {
      if (f.kind !== 'outside') findings.push({ pid: p.pid, role: p.role, name: p.name, ...f })
    }
  }
  t.check(`${label}: every shell, backend and engine command line stays in the app folder and the scratch home, and names no forbidden port`,
    findings.length === 0, findings.slice(0, 12))
  const memory = {}
  for (const p of list) memory[p.role] = (memory[p.role] || 0) + Math.round((p.ws || 0) / 1048576)
  return { list, roles, memory, others: others.map((p) => ({ pid: p.pid, name: p.name, ppid: p.ppid })) }
}

function judgePorts(ctx, t, label, list) {
  const pids = new Set(list.map((p) => p.pid))
  const rows = netstatRows()
  const bad = portFindings(rows, pids)
  t.check(`${label}: no process of this run binds or calls a forbidden port`, bad.length === 0, bad)
  return rows.filter((r) => pids.has(r.pid) && r.state === 'LISTENING').map((r) => `${r.local.addr}:${r.local.port}`)
}

async function engineHttpChecks(t, origin, version, servesWeb) {
  const health = await fetch(`${origin}/api/nabla/health`, { signal: AbortSignal.timeout(5000) }).then((r) => r.json())
  t.check('the engine health names Nabla, the pinned version and an instance', health && health.ok === true && health.product === 'Nabla' &&
    health.version === version && typeof health.instance === 'string' && health.instance.length > 0, { product: health && health.product, version: health && health.version })
  // 서버만 싣는 층(D685 M3)은 자기 웹이 없다 - 엔진 웹은 화면 묶음이 굽고 Chat 은 앱 문서 안에서 돈다. 그 전에 구운 핀의 층은 자기 웹을 그대로 낸다
  const page = await fetch(`${origin}/`, { signal: AbortSignal.timeout(10_000) })
  if (servesWeb) {
    t.check('the pinned engine layer, baked before the server-only layer, still serves its own web page', page.status === 200 &&
      /^text\/html\b/.test(page.headers.get('content-type') || ''), { status: page.status, type: page.headers.get('content-type') })
  } else {
    t.check('the server-only engine layer serves no web page of its own', page.status === 404, page.status)
  }
  const ticket = await fetch(`${origin}/api/nabla/embed-ticket`, { method: 'POST', signal: AbortSignal.timeout(5000) })
  const body = await ticket.json().catch(() => null)
  t.check('an embed ticket without the secret is refused with 401', ticket.status === 401, { status: ticket.status, code: body && (body.code || body.error) })
}

/** 테마 — 앱의 칠한 판을 바꾸면(앱의 테마 저장소가 듣는 storage 사건) 같은 문서의 Chat 이 다시 칠해진다 */
async function themeFollows(page, chat, t) {
  const read = async () => ({
    app: await page.evaluate(() => document.documentElement.dataset.theme),
    chatBackground: await chat.evaluate((root) => {
      const painted = [root, ...root.querySelectorAll('*')].find((el) => getComputedStyle(el).backgroundColor !== 'rgba(0, 0, 0, 0)')
      return painted ? getComputedStyle(painted).backgroundColor : null
    }),
  })
  const before = await read()
  const other = before.app === 'dark' ? 'light' : 'dark'
  const paint = (theme) => page.evaluate((theme) => {
    localStorage.setItem('nabla.theme', theme)
    window.dispatchEvent(new StorageEvent('storage', { key: 'nabla.theme' }))
  }, theme)
  await paint(other)
  const after = await waitFor(`Chat to follow the ${other} theme`, async () => {
    const r = await read()
    return r.app === other && r.chatBackground !== before.chatBackground ? r : null
  }, { timeoutMs: 15_000, everyMs: 300 })
  t.check(`switching the app to ${other} repaints Chat (background ${before.chatBackground} -> ${after.chatBackground})`, Boolean(after))
  await paint(before.app)
  await waitFor('Chat to follow the theme back', async () => {
    const r = await read()
    return r.app === before.app && r.chatBackground === before.chatBackground
  }, { timeoutMs: 15_000, everyMs: 300 })
  t.check(`switching back to ${before.app} repaints Chat back`, true)
}

/** 클립보드 — Chat 은 앱 문서라 앱의 규칙이다: 쓰기는 되고 읽기는 거절. 이 PC 의 클립보드에 표지 글이 남는다(읽기 확인은 쓰기가 된 뒤에만 한다) */
async function clipboardRules(ctx, run, chat, t) {
  await run.page.bringToFront()
  await chat.locator('[data-testid="composer-editor"]').first().click().catch(() => chat.click())
  const marker = `nabla-engine-smoke ${crypto.randomUUID()}`
  const wrote = await run.page.evaluate(async (text) => {
    try {
      await navigator.clipboard.writeText(text)
      return 'ok'
    } catch (err) {
      return String((err && err.name) || err)
    }
  }, marker)
  t.check('navigator.clipboard.writeText from Chat succeeds', wrote === 'ok', wrote)
  const holds = await run.app.evaluate(({ clipboard }, text) => clipboard.readText() === text, marker)
  t.check('the system clipboard holds what Chat wrote', holds)
  const read = await run.page.evaluate(async () => {
    try {
      await navigator.clipboard.readText()
      return 'allowed'
    } catch (err) {
      return String((err && err.name) || err)
    }
  })
  t.check('Chat may not read the clipboard', read !== 'allowed', read)
  ctx.t.note('the clipboard of this Windows session now holds the smoke marker text (nabla-engine-smoke <uuid>)')
}

/** 응답성(§8.5) — Chat 이 흘리는 합성 출력 동안 앱 문서의 프레임 간격 · 긴 작업(Chat 은 앱 문서 안이라 같은 렌더러다) */
async function responsiveness(run, chat, t) {
  const probe = (seconds) => run.page.evaluate(async (ms) => {
    const gaps = []
    let longTasks = 0
    let longTaskMs = 0
    const observer = new PerformanceObserver((list) => { for (const e of list.getEntries()) { longTasks++; longTaskMs += e.duration } })
    try {
      observer.observe({ type: 'longtask', buffered: false })
    } catch {
      // longtask 를 모르는 판
    }
    await new Promise((resolve) => {
      const end = performance.now() + ms
      let last = null
      let done = false
      const finish = () => { if (!done) { done = true; resolve() } }
      const tick = (now) => {
        if (done) return
        if (last !== null) gaps.push(now - last)
        last = now
        if (now < end) requestAnimationFrame(tick)
        else finish()
      }
      requestAnimationFrame(tick)
      // 가려진 창은 rAF 가 서지 않을 수 있다 — 그때도 끝나게(그 경우 프레임 수가 작게 적힌다)
      setTimeout(finish, ms + 3000)
    })
    observer.disconnect()
    return { gaps, longTasks, longTaskMs }
  }, seconds * 1000)
  const stream = (seconds) => chat.evaluate(async (root, ms) => {
    const box = document.createElement('div')
    box.style.cssText = 'position:fixed;inset:0;overflow:auto;opacity:0.02;pointer-events:none;font:12px monospace;white-space:pre;z-index:2147483647'
    root.appendChild(box)
    const end = performance.now() + ms
    let lines = 0
    while (performance.now() < end) {
      const chunk = document.createElement('div')
      chunk.textContent = Array.from({ length: 40 }, (_, i) => `line ${lines + i} ${'x'.repeat(100)}`).join('\n')
      box.appendChild(chunk)
      lines += 40
      box.scrollTop = box.scrollHeight
      void box.offsetHeight
      await new Promise((resolve) => setTimeout(resolve, 16))
    }
    box.remove()
    return { lines }
  }, seconds * 1000)
  const sum = (r) => ({ frames: r.gaps.length, p50: round(percentile(r.gaps, 50)), p95: round(percentile(r.gaps, 95)), max: round(Math.max(0, ...r.gaps)),
    over50ms: r.gaps.filter((g) => g > 50).length, longTasks: r.longTasks, longTaskMs: round(r.longTaskMs) })
  const idle = sum(await probe(6))
  const [busyProbe, streamed] = await Promise.all([probe(8), stream(8)])
  const busy = sum(busyProbe)
  t.number('responsiveness', { idle, duringSyntheticChatStream: { ...busy, linesStreamed: streamed.lines } })
  t.note('responsiveness uses a synthetic stream in the Chat view (DOM text appended every 16 ms), not a real model turn')
  return { idle, busy }
}

/** 엔진 출처의 새 창은 웹 칸에 서지 않는다 — Chat 안에서 사람의 몸짓(클릭)으로 연다(몸짓 없는 window.open 은 Chromium 이 먼저 막아 판정이 비게 된다).
 * 대조군은 엔진 밖 주소로 웹 칸이 선다 */
async function popupRules(run, chat, engineOrigin, t, controlUrl) {
  const contents = () => run.app.evaluate(({ webContents, BrowserWindow }) => ({
    windows: BrowserWindow.getAllWindows().length,
    urls: webContents.getAllWebContents().map((w) => w.getURL()),
  }))
  const before = await contents()
  const openWith = async (url) => {
    await chat.evaluate((root, url) => {
      const b = document.createElement('button')
      b.id = 'nabla-smoke-open'
      b.textContent = 'open'
      b.style.cssText = 'position:fixed;left:8px;top:8px;z-index:2147483647'
      b.onclick = () => { window.open(url, '_blank') }
      root.appendChild(b)
    }, url)
    await run.page.click('#nabla-smoke-open')
    await run.page.evaluate(() => document.getElementById('nabla-smoke-open')?.remove())
  }
  await openWith(`${engineOrigin}/engine-smoke-popup`)
  await delay(2500)
  const afterEngine = await contents()
  const engineTabs = afterEngine.urls.filter((u) => u.startsWith(engineOrigin) && !before.urls.includes(u))
  t.check('a window.open of the engine origin from Chat opens no window and no web tab', afterEngine.windows === before.windows &&
    engineTabs.length === 0, { windows: afterEngine.windows, newEngineContents: engineTabs.length })
  await openWith(controlUrl)
  const control = await waitFor('the control web tab', async () => {
    const now = await contents()
    return now.urls.some((u) => u.startsWith(controlUrl)) ? now : null
  }, { timeoutMs: 20_000, everyMs: 500 }).catch(() => null)
  t.check('control: the same gesture with a URL outside the engine opens a web tab (so the refusal above is the shell deciding)', Boolean(control) &&
    control.windows === before.windows)
}

/** 대조군 웹 칸이 열 작은 페이지 — 이 스크립트가 띄우고 끝에 닫는다 */
function startControlServer() {
  const server = http.createServer((_req, res) => {
    res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' })
    res.end('<!doctype html><title>engine smoke control</title><p>control</p>')
  })
  return new Promise((resolve, reject) => {
    server.once('error', reject)
    server.listen(CONTROL_PORT, '127.0.0.1', () => resolve(server))
  })
}

async function launchAndWaitEngine(ctx, t, label, { timeoutMs }) {
  const run = await launchApp(ctx)
  t.number(`${label}.backendReadyMs`, run.backendReadyMs)
  const health = await fetch(`${run.origin}/health`, { signal: AbortSignal.timeout(5000) }).then((r) => r.json())
  t.check(`${label}: the backend runs from the scratch data root`, health && insidePath(health.root, ctx.home) &&
    low(health.root) === low(dataRoot(ctx.L)), health && health.root)
  const { status, state } = await waitEngineRunning(run.page, dataRoot(ctx.L), { timeoutMs })
  t.number(`${label}.engineReadyMs`, ms(run.launchedAt))
  return { run, status, state, health }
}

async function acceptanceRun(ctx) {
  const { t, L, layout } = ctx
  const root = dataRoot(L)
  const home = engineHome(L)
  const version = layout.manifest.version

  // ── 첫 실행 — 빈 홈 ─────────────────────────────────────────────────────────
  t.say('first launch from an empty scratch home')
  const first = await launchAndWaitEngine(ctx, t, 'first', { timeoutMs: 150_000 })
  let run = first.run
  ctx.current = run
  const backendPort = Number(new URL(run.origin).port)
  t.check('first: the backend took the test identity port', backendPort === FLAVOR.port, run.origin)
  t.must('first: the supervisor reports the managed engine running at the pinned version', first.status.managed.state === 'running' &&
    first.status.version === version && first.status.configured === true, first.status.managed)
  const engineOrigin = first.state.origin
  const enginePort = first.state.port
  t.must('first: the engine runs on 127.0.0.1 at a port that is not forbidden', /^http:\/\/127\.0\.0\.1:\d+$/.test(engineOrigin) &&
    !FORBIDDEN_PORTS.includes(enginePort), engineOrigin)
  t.check("first: the engine home is the data root's sibling under the scratch home", low(first.state.home) === low(home), first.state.home)
  if (enginePort !== FLAVOR.enginePort) t.note(`the engine took ${enginePort}, not the base port ${FLAVOR.enginePort} (the base port was busy)`)
  const procs = judgeProcesses(ctx, t, 'first')
  const engineProc = procs.list.find((p) => p.role === 'engine')
  t.must('first: exactly one shell, one backend and one engine run', procs.roles.shell === 1 && procs.roles.backend === 1 && procs.roles.engine === 1, procs.roles)
  const engineArgs = splitCommandLine(engineProc.cmd)
  const arg = (name) => engineArgs[engineArgs.indexOf(name) + 1]
  t.check('first: the engine runs serve with the scratch engine home, 127.0.0.1, its port and the lifeline', low(arg('--base-dir')) === low(home) &&
    arg('--host') === '127.0.0.1' && Number(arg('--port')) === enginePort && engineArgs.includes('--exit-on-stdin-eof'), engineArgs.slice(2))
  t.number('first.processes', { roles: procs.roles, workingSetMB: procs.memory, others: procs.others })
  t.number('first.listening', judgePorts(ctx, t, 'first', procs.list))
  await t.soft(`the engine answers health, ${layout.servesWeb ? 'serves the web its pinned layer carries' : 'serves no page'} and refuses the embed ticket`,
    () => engineHttpChecks(t, engineOrigin, version, layout.servesWeb))

  // Chat 탭 — 앱 문서 안의 네이티브 런타임(틀 없음) · 짝짓기 화면 아님 · composer. 처음 보는 사람에게 서는 Nabla 의 안내 창은 사람처럼 Skip setup 으로 닫는다
  const chat = await nativeChat(run.page, { timeoutMs: 90_000 })
  t.number('first.chatShownMs', ms(run.launchedAt))
  const frames = await chatFrames(run.page)
  t.must('first: the Chat tab runs in the app document with no frame (D685 M3)', frames === 0, frames)
  const onboarding = await dismissOnboarding(run.page, { timeoutMs: 15_000 })
  if (onboarding) t.note("the first launch showed Nabla's onboarding dialog; the smoke closed it")
  const web = await chatReady(chat, { timeoutMs: 60_000 })
  t.number('first.chatReadyMs', ms(run.launchedAt))
  t.must('first: the engine web is signed in, not the pairing screen, and left no credential in its address', !web.path.startsWith('/pair') &&
    !web.tokenInAddress && web.signedIn, { path: web.path, buttons: web.buttons })
  t.check('first: the engine composer is there (through the first-run screens a person passes)', web.composer === true,
    { steps: web.steps, buttons: web.buttons })
  t.number('first.engineWebSteps', web.steps)
  await shot(run.page, ctx.home, 'first-chat')
  const shown = await run.page.evaluate(() => ({
    commands: document.querySelectorAll('[data-testid="engine-setup-command"],[data-testid="engine-setup-resident"],[data-testid="engine-setup-dev"]').length,
  }))
  t.check('first: the Chat tab shows no CLI or script setup lines in the desktop app', shown.commands === 0)
  // 벤더 CLI 의 격리 — 엔진의 공급자 확인이 주인의 계정으로 인증되지 않았다(스크래치 프로필에 못 박은 CODEX_HOME 등)
  await t.soft('the engine probed its providers', () => waitFor('the provider caches', () => fs.existsSync(path.join(home, 'caches', 'codex.json')),
    { timeoutMs: 30_000, everyMs: 1000 }))
  const signIns = providerSignIns(home)
  t.check("first: no provider of the scratch engine is signed in with the owner's account", signIns.length === 0, signIns)
  await t.soft('Chat follows the theme', () => themeFollows(run.page, chat, t))
  await t.soft('the clipboard rules in Chat', () => clipboardRules(ctx, run, chat, t))
  await t.soft('the responsiveness measurement', () => responsiveness(run, chat, t))

  // 수명 — 엔진을 끝내면 감독이 다시 띄운다
  t.say('ending the engine process to see the supervisor restart it')
  const oldInstance = await fetch(`${engineOrigin}/api/nabla/health`, { signal: AbortSignal.timeout(5000) }).then((r) => r.json()).then((h) => h.instance)
  const stateBefore = readStateFile(root)
  const killedAt = Date.now()
  // 옛 엔진의 진짜 자식(엔진보다 늦게 뜬 것) — 끝난 뒤에는 PID 가 아니라 신원(PID · 뜬 때)으로 사라졌는지 본다
  const oldChildren = procs.list.filter((p) => p.ppid === engineProc.pid && p.created && engineProc.created && p.created >= engineProc.created)
  const [ended] = endProcesses([engineProc])
  t.must(`the engine process ${engineProc.pid} was ended (the same process the snapshot saw)`, Boolean(ended) && ended.state === 'ended', ended)
  const back = await waitEngineRunning(run.page, root, { timeoutMs: 90_000, notState: stateBefore })
  t.number('engineRestartMs', ms(killedAt))
  t.check('the supervisor restarted the engine on the same port and home', back.state.port === enginePort && low(back.state.home) === low(home), back.state)
  const stillThere = stillRunning(oldChildren)
  t.check("the old engine's children are gone", stillThere.length === 0, stillThere.map((p) => ({ pid: p.pid, name: p.name })))
  // 엔진 웹은 iframe 그대로 다시 붙는다 — 같은 출처의 건강이 새 instance 로 답하고 composer 가 그대로인가
  await t.soft('Chat reaches the restarted engine', async () => {
    const recovered = await waitFor('Chat to reach the restarted engine', async () => {
      const answer = await fetch(`${engineOrigin}/api/nabla/health`, { signal: AbortSignal.timeout(5000) })
        .then((res) => (res.ok ? res.json() : null)).catch(() => null)
      if (!(answer && answer.ok && answer.instance && answer.instance !== oldInstance)) return null
      const view = await run.page.getByTestId('runtime-chat').getAttribute('data-view').catch(() => null)
      const composer = await chat.evaluate((root) => Boolean(root.querySelector('[data-testid="composer-editor"]'))).catch(() => false)
      return view === 'ready' && composer ? answer : null
    }, { timeoutMs: 60_000, everyMs: 1000 })
    t.number('chatReachesRestartedEngineMs', ms(killedAt))
    t.check('Chat reaches the restarted engine and still shows the composer', Boolean(recovered))
  })
  judgeProcesses(ctx, t, 'after the engine restart')

  // 창을 닫으면 셸 · 백엔드 · 엔진이 하나도 남지 않는다
  await closeLeavingNothing(ctx, t, run, 'first')
  t.check('closing removed the engine state file', !fs.existsSync(path.join(root, 'engine.json')))

  // ── 다시 띄운 실행 — 같은 포트 · 같은 홈 ─────────────────────────────────────
  t.say('second launch on the same scratch home')
  const second = await launchAndWaitEngine(ctx, t, 'second', { timeoutMs: 90_000 })
  run = second.run
  ctx.current = run
  t.check('second: the backend came back on the same port', run.origin === first.run.origin, run.origin)
  t.check('second: the engine came back on the same port and home', second.state.port === enginePort && low(second.state.home) === low(home), second.state)
  const marker = readJson(path.join(home, '.nabla-managed.json'))
  t.check("second: the engine home's marker remembers this app, the pinned engine and the port", marker.engineVersion === version &&
    marker.port === enginePort && typeof marker.appVersion === 'string', marker)
  await t.soft('second: the Chat tab shows the engine web again', async () => {
    const chat2 = await nativeChat(run.page, { timeoutMs: 90_000 })
    const onboarding2 = await dismissOnboarding(run.page, { timeoutMs: 3000 })
    const web2 = await chatReady(chat2, { timeoutMs: 60_000 })
    t.check('second: the Chat tab shows the signed-in engine web again without a second onboarding', !web2.path.startsWith('/pair') &&
      !web2.tokenInAddress && web2.signedIn && !onboarding2, { path: web2.path, onboarding: onboarding2 })
  })
  judgeProcesses(ctx, t, 'second')

  // 사람의 멈춤 스위치 — `chat_engine` 능력을 끈다(앱 창의 세션)
  const conn = await windowApi(run.page, '/api/connections/chat-engine')
  t.must('second: the chat engine connection exists with the chat_engine capability on', conn.status === 200 && conn.json && conn.json.can &&
    conn.json.can.chat_engine === true, { status: conn.status })
  const { kind, service, can, allow } = conn.json
  const off = await windowApi(run.page, '/api/connections/chat-engine', { method: 'PUT', body: { kind, service, can: { ...can, chat_engine: false }, allow } })
  t.must('second: turning the chat_engine capability off is saved', off.status === 200 && off.json && off.json.can && off.json.can.chat_engine === false,
    { status: off.status })
  await closeLeavingNothing(ctx, t, run, 'second')

  // ── 능력을 끈 뒤의 실행 — 엔진을 띄우지 않고 다시 여는 단추 ─────────────────
  t.say('third launch with the chat_engine capability off')
  run = await launchApp(ctx)
  ctx.current = run
  const refused = await waitFor('the supervisor to refuse', async () => {
    const status = await engineStatus(run.page)
    return status.managed && status.managed.state === 'refused' ? status : null
  }, { timeoutMs: 60_000 })
  t.number('third.refusedShownMs', ms(run.launchedAt))
  t.must('third: the supervisor refused with engine_disabled and did not start the engine', refused.managed.code === 'engine_disabled' &&
    !fs.existsSync(path.join(root, 'engine.json')), refused.managed)
  const third = judgeProcesses(ctx, t, 'third')
  t.check('third: no engine process runs', !third.roles.engine, third.roles)
  const panel = run.page.getByTestId('runtime-chat-off')
  await panel.waitFor({ timeout: 60_000 })
  await shot(run.page, ctx.home, 'third-refused')
  const reopen = run.page.getByTestId('runtime-chat-turn-on')
  t.must("third: the Chat tab shows 'Chat is off' with 'Turn Chat on'", (await panel.innerText()).includes('Chat is off') &&
    (await reopen.innerText()).trim() === 'Turn Chat on')
  const noSession = await windowApi(run.page, '/api/engine/setup', { method: 'POST', body: { repair: true }, credentials: 'omit' })
  t.check('third: turning the engine back on without the browser session is refused', [401, 403].includes(noSession.status), noSession.status)
  const pressedAt = Date.now()
  await reopen.click()
  const reopened = await waitEngineRunning(run.page, root, { timeoutMs: 120_000 })
  const chat3 = await t.soft('third: the Chat tab shows Chat again after the button', async () => {
    const shown = await nativeChat(run.page, { timeoutMs: 90_000 })
    const web3 = await chatReady(shown, { timeoutMs: 60_000 })
    t.number('third.reopenToChatMs', ms(pressedAt))
    t.check('third: the button turned the engine back on and the Chat tab shows it again', reopened.state.port === enginePort &&
      low(reopened.state.home) === low(home) && web3.signedIn, reopened.state)
    await shot(run.page, ctx.home, 'third-reopened')
    return shown
  })
  const conn3 = await windowApi(run.page, '/api/connections/chat-engine')
  t.check('third: the chat_engine capability is on again', conn3.json && conn3.json.can && conn3.json.can.chat_engine === true)

  // 새 창 — 엔진 출처는 웹 칸에 서지 않는다(대조군이 웹 칸을 세우므로 마지막 실행에서 잰다)
  const control = await startControlServer()
  ctx.control = control
  try {
    if (chat3) await t.soft('the popup rules in Chat', () => popupRules(run, chat3, engineOrigin, t, `http://127.0.0.1:${CONTROL_PORT}/engine-smoke-control`))
  } finally {
    control.close()
    ctx.control = null
  }
  judgeProcesses(ctx, t, 'third, after reopening')
  await closeLeavingNothing(ctx, t, run, 'third')
}

async function closeLeavingNothing(ctx, t, run, label) {
  const closeMs = await closeApp(run)
  ctx.current = null
  t.number(`${label}.closeMs`, closeMs)
  const left = await leftovers(ctx, { timeoutMs: 30_000 })
  t.check(`${label}: closing the window leaves no shell, backend or engine process`, left.length === 0, left.length ? endLeftovers(left) : [])
}

/** 끝의 쓸기 — 이 실행의 것이 남았으면 신원으로 끝내고(그사이 새로 뜬 것까지 세 번까지) 기록에 적는다. 그다음 아직 쥔 뿌리를 그 핸들로 끝낸다. 스냅숏이
 * 실패해도 뿌리는 끝내고 그 실패를 적는다. 남았던 것이 있었는가 */
export async function sweepAtEnd(ctx) {
  const ended = []
  let broken = null
  try {
    for (let round = 0; round < 3; round++) {
      const left = runSnapshot(ctx)
      if (!left.length) break
      ended.push(...endLeftovers(left))
      await delay(1000)
    }
  } catch (err) {
    broken = String((err && err.message) || err).split('\n')[0]
  }
  if (ended.length) ctx.t.report.checks.push({ name: 'nothing of this run was left running at the end', ok: false, detail: ended })
  if (broken) ctx.t.report.checks.push({ name: 'the end sweep could read the process table', ok: false, detail: broken })
  const shells = endRoots(ctx)
  if (shells.length) ctx.t.report.checks.push({ name: 'every shell this run launched had ended by the end', ok: false, detail: shells })
  return ended.length > 0 || shells.length > 0 || Boolean(broken)
}

async function main() {
  if (process.platform !== 'win32') throw new Error('the engine smoke drives the Windows test build')
  const args = parseArgs(process.argv.slice(2), {}, ['home', 'app', 'installer', 'fresh', 'report'])
  if (typeof args.home !== 'string') throw new Error('give --home <an empty scratch folder>')
  const t = createReport('engine-smoke')
  const real = realPlaces()
  const problem = homeProblem(path.resolve(args.home), real)
  if (problem) throw new Error(problem)
  const layout = appLayout(typeof args.app === 'string' ? args.app : path.join(DESKTOP, 'release', 'test', 'win-unpacked'))
  const installer = path.resolve(typeof args.installer === 'string' ? args.installer : path.join(DESKTOP, 'release', 'test', FLAVOR.artifactName.replace('${ext}', 'exe')))
  const reportFile = path.resolve(typeof args.report === 'string' ? args.report : `${path.resolve(args.home)}.report.json`)
  t.report.app = layout.dir
  t.report.engineVersion = layout.manifest.version
  t.report.engineServesWeb = layout.servesWeb

  // 띄우기 전 — 사람의 앱 · 포트, 실제 자리의 있음 · 바뀐 때
  const pre = preflightProblems([FLAVOR.port, Number(new URL(FLAVOR.publish.url).port)])
  if (pre.length) throw new Error(`not starting:\n  ${pre.join('\n  ')}`)
  if (listeners(netstatRows(), FLAVOR.enginePort).length) t.note(`the engine base port ${FLAVOR.enginePort} is taken; the supervisor will climb its ladder`)
  const stampsBefore = placeStamps(real.watched)
  const L = prepareHome(args.home, { fresh: args.fresh === true })
  t.report.home = L.home

  // 숫자 — 설치 파일과 층
  const sizes = { installerBytes: fs.existsSync(installer) ? fs.statSync(installer).size : null, winUnpacked: treeTotals(layout.dir) }
  for (const name of ['engine', 'python', 'app']) sizes[name] = treeTotals(path.join(layout.dir, 'resources', name))
  t.number('sizes', sizes)

  const ctx = { t, L, real, layout, home: L.home, env: scratchEnv(process.env, L.home), roots: new Map(), since: Date.now(), electron: electronDriver(), current: null,
    control: null }
  t.report.envNames = Object.keys(ctx.env).sort()
  let failure = null
  try {
    await acceptanceRun(ctx)
    // 기록 — 어디에도 짝짓기 토큰 · 자격 증명이 없다
    const logs = scanLogs(L.home)
    t.number('logsScanned', logs.files)
    t.check('no log under the scratch home holds a pairing token, a key or a secret', logs.findings.length === 0, logs.findings.slice(0, 20))
    const signIns = providerSignIns(engineHome(L))
    t.check("at the end, no provider of the scratch engine is signed in with the owner's account", signIns.length === 0, signIns)
    const engineLog = path.join(dataRoot(L), 'logs', 'engine.log')
    t.check('the engine log exists and records the engine start', fs.existsSync(engineLog) && /engine ready pid=/.test(fs.readFileSync(engineLog, 'utf8')))
  } catch (err) {
    failure = err
  } finally {
    if (ctx.control) ctx.control.close()
    if (ctx.current) await Promise.race([ctx.current.app.close().catch(() => {}), delay(20_000)])
    if (await sweepAtEnd(ctx)) failure = failure || new Error('processes of this run were still running at the end; they were ended by their identity')
    const stampsAfter = placeStamps(real.watched)
    const touched = Object.keys(stampsAfter).filter((p) => JSON.stringify(stampsAfter[p]) !== JSON.stringify(stampsBefore[p]))
    t.report.checks.push({ name: "the test identity's real places were not created or changed", ok: touched.length === 0, detail: touched })
    if (touched.length && !failure) failure = new Error(`the run touched real places: ${touched.join(', ')}`)
  }
  t.report.ok = !failure && t.report.checks.every((c) => c.ok)
  t.report.finished = new Date().toISOString()
  if (failure) t.report.failure = String(failure.message || failure)
  fs.writeFileSync(reportFile, JSON.stringify(t.report, null, 2) + '\n')
  console.log(`[engine-smoke] report ${reportFile}`)
  if (failure) throw failure
  // 적고 이어 간 판정(`check`)이 하나라도 어긋났으면 실패다 — 멈추지 않은 것은 뒤의 측정을 보려는 것이지 통과가 아니다
  const failed = t.report.checks.filter((c) => !c.ok).map((c) => c.name)
  if (failed.length) throw new Error(`${failed.length} check(s) failed:\n  ${failed.join('\n  ')}`)
  console.log('[engine-smoke] PASS')
}

const invoked = process.argv[1] && path.resolve(process.argv[1]).toLowerCase() === fileURLToPath(import.meta.url).toLowerCase()
if (invoked) {
  main().catch((err) => {
    console.error('[engine-smoke] FAIL', err.stack || err.message || err)
    process.exit(1)
  })
}
