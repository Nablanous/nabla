// 러너 스모크(S18) — 설치 파일을 검증 · 기동해 백엔드 · 씨앗 · 한글 저장 · 채팅 엔진이 도는지 본 뒤 닫고 정리한다.
//
//   node scripts/release-smoke.mjs --installer <설치 파일> --version X [--flavor release|test] [--engine true|false] [--cleanup-data] [--isolated <빈 폴더>]
//
// 두 길로 돈다:
//   1. 기본(일회용 러너 — `--isolated` 없음): 실제 NSIS 설치 파일(`/S`)을 조용히 깔고 앱을 띄운 뒤 닫고 제거 프로그램(`/S`)으로 제거한다.
//      기존 설치 · 데이터 · userData 가 하나라도 있으면 건드리지 않고 거절한다(`already on this machine - not touching it:`).
//      실제 정체성(`--flavor release`)은 GitHub Actions 밖에서 거절한다 — 같은 GUID 를 써 기존 설치를 지운다(마스터 플랜 §2.4).
//   2. 격리(`--isolated <절대 경로>`, 자체 실행기처럼 이미 Nabla 가 깔린 기계): NSIS 설치 프로그램을 실행하지 않는다(실행하면 같은 OS 계정의
//      HKCU · 기존 설치 제거 · `$LOCALAPPDATA\nabla-updater` · 바로 가기에 닿는다). 대신 설치 파일(.exe)의 PE · NSIS 헤더 · 전체 CRC32 ·
//      UTF-16LE 정체성 문자열 · 내장 제거 프로그램(FH_FLAGS_UNINSTALL + CRC32) · 내장 7z(`app-64.7z` 의 헤더 · CRC · 크기)을 검증한 뒤 그
//      내장 7z 을 `<격리>\Local\Programs\<name>` 에 풀어 설치 프로그램처럼 마무리하고(`install_finish.py`, D875), 격리 env(`USERPROFILE` · `LOCALAPPDATA` · `APPDATA` · `TEMP` · 키링 봉인 · 벤더 CLI 홈)와
//      `--user-data-dir=<격리>\Roaming\<productName>` 으로 추출한 `<productName>.exe` 를 띄운다. 실행 중에는 `server.json` · `/health` ·
//      `userData/last-version.json` · `engine.json` 의 홈 · 프로세스 명령줄 · 포트가 모두 격리 뿌리 안에 머무는지 단언하고, 종료 · 정리도
//      이 실행이 띄운 프로세스 신원(PID + 생성 시각)과 격리 폴더에만 적용한다.
//
// 채팅 엔진(D659 · D665). 설치본이 엔진 층(`resources\engine`)을 실었으면 감독이 쓴 상태 파일(데이터 뿌리의 `engine.json`)에서 엔진의 출처를 읽어
// 엔진의 건강 응답(`/api/nabla/health` — Nabla · 층의 판)을 보고, 앱을 닫은 뒤 엔진도 내려갔는지 본다. `--engine` 을 주면 설치본이 층을 싣는지가
// 그 답과 같아야 한다(release.yml 은 engine 잡의 답을 준다 — 빗장이 연 판에 층이 빠지거나, 닫힌 판에 층이 실리면 멈춘다).
//
// Labs(D810). Nabla 와 한 설치본으로 나간다. 소스 없이 실리므로(D801) 소스나 놓인 자리에 기댄 곳은 설치본에서만 드러난다. 화면이 처음 부르는 라우트를 불러
// 백엔드가 설치본의 Labs 를 정말 띄우는지 보고, 앱을 닫으면 같이 닫히는지 본다.
//
// 러너의 코드페이지(cp1252)를 그대로 받는다 — `PYTHONUTF8` 을 두지 않는다. 셸은 서버를 `-X utf8` 로 띄우므로 이 스모크가 잡는 것은 그 인자가
// 빠졌거나, 자식 · 파일이 로캘 인코딩으로 읽히는 부류다(마스터 플랜 R9).
import { spawn, spawnSync } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import zlib from 'node:zlib'

import {
  classifyProcess, commandLineFindings, endProcesses, endRoots, holdRoot, homeProblem, insidePath, isOurs, liveRoots, netstatRows, portFindings,
  processIdentities, processSnapshot, realPlaces, scratchLayout,
} from './engine-smoke.mjs'
import { DESKTOP, ENGINE_MANIFEST, REPO, checkVersion, engineHealthProblems, engineStateProblems, parseArgs, readJson, tarBin, walk } from './lib.mjs'

const win = path.win32
const FLAVORS = readJson(path.join(DESKTOP, 'flavors.json'))
// 공식 설치본(분류 매니페스트가 있는 nabla-dev checkout 에서 구운 것)은 MCP 처리 코드와 Labs 를 싣는다(D663 OSS-C, 계획 C3). stage-app 의 이음매 탐침은
// 스테이징한 층을 재고, 이 스모크는 포장 · 설치 뒤의 앱이 `/api/settings` 의 `features.mcp` 로 그것을 보고하는지 잰다. 공개판의 checkout 에서는
// 재지 않는다(그 설치본에는 MCP 가 없는 것이 맞다)
const OFFICIAL = fs.existsSync(path.join(REPO, 'scripts', 'oss_manifest.json'))
const LOCAL = process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local')
const ROAMING = process.env.APPDATA || path.join(os.homedir(), 'AppData', 'Roaming')
const SYSTEM32 = path.join(process.env.SystemRoot || 'C:\\Windows', 'System32')
let apiTokenRoot
const SQUAD_ID = 'release-smoke-squad'
const SQUAD_NAME = '릴리스 스모크 스쿼드 ∇'
export const SMOKE_MARKER = '.nabla-release-smoke'
// 라이브 T3 · 상주 Nabla · 개발 worktree · 상주/개발 엔진 포트 — 어떤 판의 격리 스모크도 묶거나 부르지 않는다(`chat_engine_supervisor.FORBIDDEN_PORTS` 와 같다)
export const RELEASE_FORBIDDEN_PORTS = Object.freeze([3773, 13773, 8000, 5173, 8100, 5273, 43773, 43733])
const SEALED_KEYRING = 'keyring.backends.fail.Keyring'
const LADDER_STEP = 10
const LADDER_SIZE = 20

// NSIS 바이너리 표식(`Source/exehead/fileform.h` · `fileform.c`)
const NSIS_SIG = Buffer.from([0xef, 0xbe, 0xad, 0xde, ...Buffer.from('NullsoftInst', 'ascii')])
const SEVEN_Z_SIG = Buffer.from([0x37, 0x7a, 0xbc, 0xaf, 0x27, 0x1c])
const FH_FLAGS_UNINSTALL = 1
const FH_FLAGS_NO_CRC = 4
const FH_FLAGS_FORCE_CRC = 8
const FH_FLAGS_MASK = 0x0f
const MAX_NSIS_HEADER_BYTES = 64 * 1024 * 1024
const MAX_UNINSTALLER_BLOCK_BYTES = 16 * 1024 * 1024
const MAX_UNINSTALLER_INFLATED_BYTES = 32 * 1024 * 1024

// 격리 실행 env 에서 걷는 이름 — `PYTHONUTF8` 은 의도적으로 걷지 않는다(러너에 잘못 걸려 있으면 아래 단언이 잡아야 한다)
const ISOLATED_DROP_PREFIXES = [
  'NABLA_', 'T3CODE_', 'NABLAENGINE_', 'VITE_', 'ELECTRON_', 'CLAUDE', 'CODEX_', 'ANTHROPIC_', 'OPENAI_', 'GEMINI_', 'GOOGLE_', 'AWS_', 'AZURE_',
  'GH_', 'GITHUB_', 'HF_', 'HUGGING', 'KIMI_', 'MOONSHOT_', 'DEEPSEEK_', 'XAI_', 'GROK_', 'OPENROUTER_', 'MISTRAL_', 'CURSOR_', 'ONEDRIVE',
]
const ISOLATED_DROP_NAMES = new Set([
  'NODE_OPTIONS', 'NODE_PATH', 'USERPROFILE', 'HOME', 'HOMEDRIVE', 'HOMEPATH', 'LOCALAPPDATA', 'APPDATA', 'TEMP', 'TMP',
  'PYTHON_KEYRING_BACKEND', 'PYTHONHOME', 'PYTHONPATH', 'PYTHONSTARTUP',
])
const ISOLATED_SECRETISH = /(TOKEN|SECRET|PASSW|CREDENTIAL|API_KEY|ACCESS_KEY|PRIVATE_KEY|_AUTH|AUTH_)/
const ISOLATED_ELSEWHERE = /(_HOME|_CONFIG_DIR|_CONFIG_HOME|_DATA_HOME|_CACHE_HOME|_STATE_HOME)$/
const EXTRA_USER_PROTECTED = ['.nabla-runtime', '.claude', '.codex', '.kimi-code', '.kimi', '.grok', '.gemini']

// 노드 하나짜리 스쿼드 — 씨앗은 스쿼드를 싣지 않으므로 저장 · 읽기 확인에 쓸 스쿼드는 여기서 짓는다. 모델은 씨앗의 models.json 에 있는
// 내장 행 `claude-code` 다(새 설치는 로스터가 비어 agent_ref 를 쓰지 않는다). 저장만 하고 실행하지 않는다
const SMOKE_SQUAD = {
  meta: { id: SQUAD_ID, name: SQUAD_NAME, version: 1, status: 'draft' },
  graph: {
    nodes: [{ id: 'answer', role: { title: 'Answer' }, model: { id: 'claude-code' }, role_prompt: '받은 질문에 짧게 답하라.', output_contract: 'prose' }],
    edges: [],
    final_output: 'answer',
  },
  policy: {},
}

class FatalSmokeError extends Error {}

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms))
const say = (...a) => console.log('[release-smoke]', ...a)

function fail(message) {
  throw new Error(message)
}

function check(ok, message) {
  if (!ok) fail(message)
  say('ok', message)
}

let crcTable = null
function getCrcTable() {
  if (crcTable) return crcTable
  crcTable = new Uint32Array(256)
  for (let n = 0; n < 256; n++) {
    let c = n
    for (let k = 0; k < 8; k++) c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1)
    crcTable[n] = c >>> 0
  }
  return crcTable
}

/** 표준 IEEE 802.3 CRC32(NSIS · 7z 와 같은 다항식 0xedb88320) — Node 20.15+ 의 네이티브 zlib.crc32 를 우선 쓰고 없으면 순수 JS 표로 잰다 */
export function crc32Update(buf, seed = 0) {
  if (typeof zlib.crc32 === 'function') return zlib.crc32(buf, seed >>> 0) >>> 0
  const table = getCrcTable()
  let crc = (seed ^ 0xffffffff) >>> 0
  for (let i = 0; i < buf.length; i++) crc = (table[(crc ^ buf[i]) & 0xff] ^ (crc >>> 8)) >>> 0
  return (crc ^ 0xffffffff) >>> 0
}

export function forbiddenPortsForFlavor(flavorName) {
  if (flavorName === 'release') return [...RELEASE_FORBIDDEN_PORTS]
  const releasePort = FLAVORS.release && FLAVORS.release.port
  return releasePort ? [...RELEASE_FORBIDDEN_PORTS, releasePort] : [...RELEASE_FORBIDDEN_PORTS]
}

/** 백엔드가 `basePort` 또는 10칸 사다리(`basePort + 10*k`, 1..20) 위의 허락된 포트에 묶였는가 */
export function isAllowedFlavorPort(port, basePort, forbiddenPorts = RELEASE_FORBIDDEN_PORTS) {
  if (!Number.isInteger(port) || port <= 0 || port > 65535) return false
  if (forbiddenPorts.includes(port)) return false
  if (port === basePort) return true
  const diff = port - basePort
  return diff > 0 && diff % LADDER_STEP === 0 && diff <= LADDER_STEP * LADDER_SIZE
}

/** 격리 실행이 겹치거나 건드리면 안 되는 이 기계의 실제 자리 목록 */
export function protectedRootsFor(env = process.env, flavor = FLAVORS.release, { repo = REPO, installer = null } = {}) {
  const real = realPlaces(env)
  const extra = [
    ...EXTRA_USER_PROTECTED.map((name) => win.join(real.profile, name)),
    win.join(real.local, 'Programs', flavor.name),
    win.join(real.local, flavor.dataFolder),
    win.join(real.local, `${flavor.name}-updater`),
    win.join(real.roaming, flavor.productName),
    ...(repo ? [win.resolve(repo)] : []),
    ...(installer ? [win.dirname(win.resolve(installer))] : []),
  ]
  const seen = new Set()
  const out = []
  for (const place of [...real.protected, ...extra]) {
    const resolved = win.resolve(place)
    const key = resolved.toLowerCase()
    if (!seen.has(key)) {
      seen.add(key)
      out.push(resolved)
    }
  }
  return { real, protectedRoots: out }
}

function resolveWithExistingAncestorRealpath(target) {
  const resolved = win.resolve(target)
  const tail = []
  let current = resolved
  while (true) {
    const st = fs.lstatSync(current, { throwIfNoEntry: false })
    if (st !== undefined) {
      const realAncestor = fs.realpathSync(current)
      return tail.length ? win.join(realAncestor, ...tail.reverse()) : realAncestor
    }
    const parent = win.dirname(current)
    if (parent === current) return resolved
    tail.push(win.basename(current))
    current = parent
  }
}

/** `--isolated <경로>` 가 기존 설치 · 데이터 · 체크아웃 · 링크 함정과 완전히 떨어진 빈 자리인지 잰다. 문제가 있으면 영문 까닭, 안전하면 null */
export function isolatedRootProblem(dir, { env = process.env, flavor = FLAVORS.release, repo = REPO, installer = null, allowExistingMarker = false } = {}) {
  if (typeof dir !== 'string' || !dir.trim()) return '--isolated requires an absolute scratch directory path'
  if (!win.isAbsolute(dir) || !/^[A-Za-z]:[\\/]/.test(dir)) return `--isolated must be an absolute path on a Windows drive, got ${JSON.stringify(dir)}`
  const resolved = win.resolve(dir)
  const { real, protectedRoots } = protectedRootsFor(env, flavor, { repo, installer })
  const checkCandidate = (candidate) => {
    const baseProblem = homeProblem(candidate, real)
    if (baseProblem) return baseProblem
    for (const place of protectedRoots) {
      if (insidePath(candidate, place) || insidePath(place, candidate)) {
        return `the isolated root ${candidate} overlaps protected path ${place}`
      }
    }
    return null
  }
  const directProblem = checkCandidate(resolved)
  if (directProblem) return directProblem

  const stat = fs.lstatSync(resolved, { throwIfNoEntry: false })
  if (stat !== undefined) {
    if (stat.isSymbolicLink()) return `the isolated root ${resolved} must not be a symbolic link or junction`
    if (!stat.isDirectory()) return `the isolated root ${resolved} exists and is not a directory`
  }

  let realResolved
  try {
    realResolved = resolveWithExistingAncestorRealpath(resolved)
  } catch (err) {
    return `could not resolve ancestors of isolated root ${resolved}: ${err.message}`
  }
  const realProblem = checkCandidate(realResolved)
  if (realProblem) return `${realProblem} (resolved through ancestor link from ${resolved})`

  if (stat !== undefined) {
    const entries = fs.readdirSync(resolved)
    if (entries.length > 0) {
      if (!allowExistingMarker || !fs.existsSync(path.join(resolved, SMOKE_MARKER))) {
        return `the isolated root ${resolved} is not empty - pass a fresh directory`
      }
    }
  }
  return null
}

/** 격리 실행 앱에 넘길 env — 사용자 자리 · 키링 · 벤더 CLI 홈을 모두 `home` 아래로 묶고 자격 증명 · 개발 변수를 걷는다(단 PYTHONUTF8 은 유지해 단언이 잡게 한다) */
export function isolatedSmokeEnv(base, home) {
  const L = scratchLayout(home)
  const out = {}
  for (const [name, value] of Object.entries(base || {})) {
    if (value === undefined || value === null) continue
    const up = name.toUpperCase()
    if (up !== 'PYTHONUTF8' && (ISOLATED_DROP_NAMES.has(up) || ISOLATED_DROP_PREFIXES.some((p) => up.startsWith(p))
      || ISOLATED_SECRETISH.test(up) || ISOLATED_ELSEWHERE.test(up))) continue
    out[name] = String(value)
  }
  const drive = win.parse(L.profile).root.replace(/\\$/, '')
  Object.assign(out, {
    USERPROFILE: L.profile,
    HOME: L.profile,
    HOMEDRIVE: drive,
    HOMEPATH: L.profile.slice(drive.length),
    LOCALAPPDATA: L.local,
    APPDATA: L.roaming,
    TEMP: L.temp,
    TMP: L.temp,
    PYTHON_KEYRING_BACKEND: SEALED_KEYRING,
    CODEX_HOME: win.join(L.profile, '.codex'),
    CLAUDE_CONFIG_DIR: win.join(L.profile, '.claude'),
    KIMI_CODE_HOME: win.join(L.profile, '.kimi-code'),
    GH_CONFIG_DIR: win.join(L.roaming, 'GitHub CLI'),
    XDG_CONFIG_HOME: win.join(L.profile, '.config'),
    XDG_DATA_HOME: win.join(L.profile, '.local', 'share'),
    XDG_CACHE_HOME: win.join(L.profile, '.cache'),
    XDG_STATE_HOME: win.join(L.profile, '.local', 'state'),
  })
  return out
}

function readExact(fd, length, position) {
  const buf = Buffer.alloc(length)
  let done = 0
  while (done < length) {
    const n = fs.readSync(fd, buf, done, length - done, position + done)
    if (n <= 0) throw new Error(`unexpected EOF reading ${length} bytes at offset ${position}`)
    done += n
  }
  return buf
}

function hasPeHeader(buf) {
  if (buf.length < 64 || buf[0] !== 0x4d || buf[1] !== 0x5a) return false
  const peOff = buf.readUInt32LE(0x3c)
  return peOff + 4 <= buf.length && buf[peOff] === 0x50 && buf[peOff + 1] === 0x45 && buf[peOff + 2] === 0x00 && buf[peOff + 3] === 0x00
}

function findNsisFirstHeaderInBuffer(buf) {
  for (let off = 512; off + 28 <= buf.length; off += 512) {
    const flags = buf.readUInt32LE(off)
    if ((flags & ~FH_FLAGS_MASK) !== 0) continue
    if (!buf.subarray(off + 4, off + 20).equals(NSIS_SIG)) continue
    const hdrLen = buf.readUInt32LE(off + 20)
    const dataLen = buf.readUInt32LE(off + 24)
    if (hdrLen > 0 && hdrLen <= MAX_NSIS_HEADER_BYTES && dataLen >= 28 && off + dataLen <= buf.length) {
      return { offset: off, flags, hdrLen, dataLen }
    }
  }
  return null
}

function isValidEmbeddedUninstaller(buf) {
  if (!hasPeHeader(buf)) return false
  const fh = findNsisFirstHeaderInBuffer(buf)
  if (!fh || (fh.flags & FH_FLAGS_UNINSTALL) === 0) return false
  const hasCrc = (fh.flags & FH_FLAGS_NO_CRC) === 0 || (fh.flags & FH_FLAGS_FORCE_CRC) !== 0
  if (!hasCrc || fh.dataLen < 32) return false
  const crcOff = fh.offset + fh.dataLen - 4
  const stored = buf.readUInt32LE(crcOff)
  const calc = crc32Update(buf.subarray(512, crcOff))
  return stored === calc
}

/**
 * NSIS 설치 파일(.exe)의 이진 무결성과 구조를 스트리밍으로 검증하고, 비압축 내장 7z(`app-64.7z`)의 위치를 돌려준다.
 * 검증 항목:
 *   1. PE 머리(`MZ` + `PE\0\0`)와 512바이트 정렬 NSIS `firstheader`(제거 프로그램이 아님)
 *   2. NSIS 자체 CRC32(`[512 .. fh + dataLen - 4)`) 일치
 *   3. 첫 블록(NSIS 스크립트 헤더) 복원 길이 일치 + 정체성 UTF-16LE 문자열(`appId` · `nsisGuid` · `productName` · `name` · `version` · 제거 파일명 · `app-64.7z`)
 *   4. 모든 데이터 블록의 순차 프레이밍이 정확히 끝(`dataEnd`)에 닿음
 *   5. 내장 NSIS 제거 프로그램 PE(`FH_FLAGS_UNINSTALL` + 유효한 CRC32) 존재
 *   6. 비압축 7z 앱 탑재물 블록이 정확히 하나이며 7z `StartHeaderCRC` · 전체 길이 · `NextHeaderCRC` 일치
 */
export function inspectNsisInstaller(installerPath, { flavor, version }) {
  const stat = fs.statSync(installerPath)
  if (!stat.isFile() || stat.size < 1024) fail(`installer is missing or too small: ${installerPath}`)
  const fd = fs.openSync(installerPath, 'r')
  try {
    const head = readExact(fd, Math.min(4096, stat.size), 0)
    if (!hasPeHeader(head)) fail(`installer is not a valid Windows PE executable: ${installerPath}`)

    let fh = null
    const scanSize = 64 * 1024
    for (let base = 512; base + 28 <= stat.size; base += scanSize) {
      const toRead = Math.min(scanSize, stat.size - base)
      const scanChunk = readExact(fd, toRead, base)
      for (let rel = 0; rel + 28 <= scanChunk.length; rel += 512) {
        const flags = scanChunk.readUInt32LE(rel)
        if ((flags & ~FH_FLAGS_MASK) !== 0) continue
        if (!scanChunk.subarray(rel + 4, rel + 20).equals(NSIS_SIG)) continue
        const hdrLen = scanChunk.readUInt32LE(rel + 20)
        const dataLen = scanChunk.readUInt32LE(rel + 24)
        const offset = base + rel
        if (hdrLen > 0 && hdrLen <= MAX_NSIS_HEADER_BYTES && dataLen >= 28 && offset + dataLen <= stat.size) {
          fh = { offset, flags, hdrLen, dataLen }
          break
        }
      }
      if (fh) break
    }
    if (!fh) fail(`no valid NSIS header found in ${installerPath}`)
    if ((fh.flags & FH_FLAGS_UNINSTALL) !== 0) fail(`expected an NSIS installer, but ${installerPath} is marked as an uninstaller`)

    const hasCrc = (fh.flags & FH_FLAGS_NO_CRC) === 0 || (fh.flags & FH_FLAGS_FORCE_CRC) !== 0
    if (!hasCrc || fh.dataLen < 32) fail(`NSIS installer ${installerPath} does not carry a CRC32 checksum`)
    const crcOff = fh.offset + fh.dataLen - 4
    const storedCrc = readExact(fd, 4, crcOff).readUInt32LE(0)
    const crcChunk = Buffer.alloc(1024 * 1024)
    let calcCrc = 0
    for (let pos = 512; pos < crcOff;) {
      const n = Math.min(crcChunk.length, crcOff - pos)
      const got = fs.readSync(fd, crcChunk, 0, n, pos)
      if (got <= 0) fail(`unexpected EOF while checksumming ${installerPath}`)
      calcCrc = crc32Update(crcChunk.subarray(0, got), calcCrc)
      pos += got
    }
    if (calcCrc !== storedCrc) {
      fail(`NSIS installer CRC32 mismatch (stored 0x${storedCrc.toString(16)}, computed 0x${calcCrc.toString(16)})`)
    }

    const dataEnd = crcOff
    let pos = fh.offset + 28
    if (pos + 4 > dataEnd) fail(`NSIS script header block missing in ${installerPath}`)
    const hdrRawLen = readExact(fd, 4, pos).readUInt32LE(0)
    const hdrCompressed = (hdrRawLen & 0x80000000) !== 0
    const hdrStoredLen = hdrRawLen & 0x7fffffff
    pos += 4
    if (pos + hdrStoredLen > dataEnd || hdrStoredLen > MAX_NSIS_HEADER_BYTES) fail(`NSIS script header block is truncated or oversized`)
    const hdrSlice = readExact(fd, hdrStoredLen, pos)
    pos += hdrStoredLen
    const headerBuf = hdrCompressed ? zlib.inflateRawSync(hdrSlice, { maxOutputLength: MAX_NSIS_HEADER_BYTES }) : hdrSlice
    if (headerBuf.length !== fh.hdrLen) {
      fail(`NSIS script header inflated to ${headerBuf.length} bytes, expected ${fh.hdrLen}`)
    }

    const expectedStrings = [
      flavor.appId,
      flavor.nsisGuid,
      flavor.productName,
      flavor.name,
      `Uninstall ${flavor.productName}.exe`,
      'app-64.7z',
      ...(version ? [version] : []),
    ]
    const missingStrings = expectedStrings.filter((text) => !headerBuf.includes(Buffer.from(text, 'utf16le')))
    if (missingStrings.length) {
      fail(`NSIS script header is missing expected identity strings: ${missingStrings.join(', ')}`)
    }

    const archives = []
    let uninstallerVerified = false
    let blockCount = 1
    while (pos < dataEnd) {
      if (pos + 4 > dataEnd) fail(`truncated NSIS datablock header at offset ${pos}`)
      const raw = readExact(fd, 4, pos).readUInt32LE(0)
      const compressed = (raw & 0x80000000) !== 0
      const len = raw & 0x7fffffff
      const payloadOffset = pos + 4
      if (payloadOffset + len > dataEnd) fail(`truncated NSIS datablock #${blockCount} at offset ${pos} (len ${len})`)
      blockCount += 1

      if (!compressed && len >= 32) {
        const sig32 = readExact(fd, 32, payloadOffset)
        if (sig32.subarray(0, 6).equals(SEVEN_Z_SIG)) {
          const startHeaderCrc = sig32.readUInt32LE(8)
          const calcStartCrc = crc32Update(sig32.subarray(12, 32))
          if (calcStartCrc !== startHeaderCrc) fail(`embedded 7z StartHeaderCRC mismatch at offset ${payloadOffset}`)
          const nextHeaderOffset = Number(sig32.readBigUInt64LE(12))
          const nextHeaderSize = Number(sig32.readBigUInt64LE(20))
          const nextHeaderCrc = sig32.readUInt32LE(28)
          if (!Number.isSafeInteger(nextHeaderOffset) || !Number.isSafeInteger(nextHeaderSize)
            || nextHeaderSize <= 0 || nextHeaderSize > MAX_NSIS_HEADER_BYTES
            || 32 + nextHeaderOffset + nextHeaderSize !== len) {
            fail(`embedded 7z size mismatch at offset ${payloadOffset} (header declares ${32 + nextHeaderOffset + nextHeaderSize}, datablock is ${len})`)
          }
          const nextHeader = readExact(fd, nextHeaderSize, payloadOffset + 32 + nextHeaderOffset)
          const calcNextCrc = crc32Update(nextHeader)
          if (calcNextCrc !== nextHeaderCrc) fail(`embedded 7z NextHeaderCRC mismatch at offset ${payloadOffset}`)
          archives.push({ offset: payloadOffset, length: len })
        } else if (!uninstallerVerified && len <= MAX_UNINSTALLER_BLOCK_BYTES && sig32[0] === 0x4d && sig32[1] === 0x5a) {
          if (isValidEmbeddedUninstaller(readExact(fd, len, payloadOffset))) uninstallerVerified = true
        }
      } else if (compressed && !uninstallerVerified && len > 0 && len <= MAX_UNINSTALLER_BLOCK_BYTES) {
        try {
          const inflated = zlib.inflateRawSync(readExact(fd, len, payloadOffset), { maxOutputLength: MAX_UNINSTALLER_INFLATED_BYTES })
          if (isValidEmbeddedUninstaller(inflated)) uninstallerVerified = true
        } catch {
          // 다른 블록이거나 상한을 넘는 블록은 제거 프로그램 후보에서 건너뛴다
        }
      }
      pos = payloadOffset + len
    }

    if (pos !== dataEnd) fail(`NSIS datablock stream ended at ${pos}, expected ${dataEnd}`)
    if (archives.length !== 1) fail(`expected exactly 1 embedded 7z app archive in ${installerPath}, found ${archives.length}`)
    if (!uninstallerVerified) fail(`no valid embedded NSIS uninstaller executable found in ${installerPath}`)

    return {
      headerOffset: fh.offset,
      crcVerified: true,
      crc: storedCrc,
      uninstallerVerified,
      blockCount,
      archive: archives[0],
    }
  } finally {
    fs.closeSync(fd)
  }
}

/** `tar -tf` · `tar -tvf` 목록을 전개 전에 검사한다 — 링크 · 특수 파일 · 절대 경로 · `..` 탈출을 거절한다 */
export function checkArchiveEntries(listText, verboseText) {
  const entries = String(listText || '').split(/\r?\n/).map((line) => line.trim()).filter(Boolean)
  const verbose = String(verboseText || '').split(/\r?\n/).filter((line) => line.trim().length > 0)
  if (!entries.length) fail('embedded 7z archive is empty')
  if (verbose.length !== entries.length) fail(`embedded 7z listing count mismatch (${entries.length} paths vs ${verbose.length} metadata lines)`)
  for (let i = 0; i < verbose.length; i++) {
    const typeChar = verbose[i][0]
    if (typeChar !== '-' && typeChar !== 'd') {
      fail(`embedded 7z archive contains disallowed entry type ${JSON.stringify(typeChar)}: ${entries[i]}`)
    }
  }
  for (const raw of entries) {
    if (/[\x00-\x1f]/.test(raw)) fail(`embedded 7z archive contains control character in entry: ${JSON.stringify(raw)}`)
    const norm = raw.replace(/\\/g, '/')
    if (norm.startsWith('/') || /^[A-Za-z]:/.test(norm)) fail(`embedded 7z archive contains absolute path: ${raw}`)
    const parts = norm.split('/').filter(Boolean)
    if (parts.includes('..')) fail(`embedded 7z archive contains path traversal: ${raw}`)
  }
  return entries.length
}

/** 검증한 내장 7z 을 임시 파일로 꺼내 목록 검사 뒤 `destDir` 에 풀고, 링크가 없는지 잰다 */
export function extractInstallerPayload(installerPath, archiveInfo, destDir, scratchHome) {
  const archiveFile = path.join(scratchHome, 'app-64.7z')
  const srcFd = fs.openSync(installerPath, 'r')
  const dstFd = fs.openSync(archiveFile, 'w')
  try {
    const chunk = Buffer.alloc(1024 * 1024)
    let remaining = archiveInfo.length
    let offset = archiveInfo.offset
    while (remaining > 0) {
      const n = fs.readSync(srcFd, chunk, 0, Math.min(chunk.length, remaining), offset)
      if (n <= 0) fail(`unexpected EOF extracting embedded 7z from ${installerPath}`)
      fs.writeSync(dstFd, chunk, 0, n)
      offset += n
      remaining -= n
    }
  } finally {
    fs.closeSync(dstFd)
    fs.closeSync(srcFd)
  }

  try {
    const tar = tarBin()
    const list = spawnSync(tar, ['-tf', archiveFile], { encoding: 'utf8', windowsHide: true, maxBuffer: 64 * 1024 * 1024 })
    if (list.error || list.status !== 0) fail(`tar -tf failed on embedded 7z: ${(list.error && list.error.message) || list.stderr || list.status}`)
    const verbose = spawnSync(tar, ['-tvf', archiveFile], { encoding: 'utf8', windowsHide: true, maxBuffer: 64 * 1024 * 1024 })
    if (verbose.error || verbose.status !== 0) fail(`tar -tvf failed on embedded 7z: ${(verbose.error && verbose.error.message) || verbose.stderr || verbose.status}`)
    const entryCount = checkArchiveEntries(list.stdout, verbose.stdout)

    fs.mkdirSync(destDir, { recursive: true })
    const extract = spawnSync(tar, ['-xf', archiveFile, '-C', destDir], { encoding: 'utf8', windowsHide: true, maxBuffer: 16 * 1024 * 1024 })
    if (extract.error || extract.status !== 0) {
      fail(`tar -xf failed extracting embedded 7z: ${(extract.error && extract.error.message) || extract.stderr || extract.status}`)
    }
    let extractedFiles = 0
    for (const _file of walk(destDir)) extractedFiles += 1
    if (extractedFiles === 0) fail(`extracted installer tree is empty: ${destDir}`)
    return { entryCount, extractedFiles }
  } finally {
    fs.rmSync(archiveFile, { force: true })
  }
}

async function waitFor(what, fn, { timeoutMs, everyMs = 500 }) {
  const deadline = Date.now() + timeoutMs
  let last = null
  while (Date.now() < deadline) {
    try {
      const value = await fn()
      if (value) return value
    } catch (err) {
      if (err instanceof FatalSmokeError) throw err
      last = err
    }
    await delay(everyMs)
  }
  fail(`timed out after ${timeoutMs / 1000}s waiting for ${what}${last ? ` (${last.message})` : ''}`)
}

const apiToken = () => fs.readFileSync(path.join(apiTokenRoot, 'config', 'api-token'), 'utf8').trim()

/** 이 스모크가 앱에 묻는 길 - 물을 때마다 새 연결을 쓴다. 프로세스 표를 읽는 동안 이 스크립트는 몇 초씩 멈춰 있고(동기), 백엔드는 5초 쉰 연결을 그사이 닫는다.
 *  닫힌 줄 모르고 그 연결을 다시 쓰면 앱은 멀쩡한데 "fetch failed" 로 떨어진다(바쁜 실행기에서 v0.6.0 의 첫 후보가 그랬다) */
export const ask = (url, { headers, ...init } = {}) => fetch(url, { ...init, headers: { ...headers, connection: 'close' } })

async function api(origin, route, { method = 'GET', body, timeoutMs = 120_000 } = {}) {
  const res = await ask(origin + route, {
    method,
    headers: { Authorization: 'Bearer ' + apiToken(),
      ...(body ? { 'content-type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(timeoutMs),
  })
  const text = await res.text()
  if (!res.ok) fail(`${method} ${route} -> ${res.status} ${text.slice(0, 300)}`)
  return text ? JSON.parse(text) : null
}

/** Labs 의 첫 화면이 읽는 것을 읽는다 — `{status, body}`. Labs 는 창의 세션만 받으므로 이 PC 의 토큰으로 세션을 연다 */
export async function askLabs(origin, token) {
  const signedIn = await ask(origin + '/api/auth/login', { method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ token }), signal: AbortSignal.timeout(30_000) })
  const cookie = signedIn.headers.getSetCookie().map((line) => line.split(';')[0]).join('; ')
  if (!signedIn.ok || !cookie) fail(`could not open a session to read Labs (${signedIn.status})`)
  const res = await ask(origin + '/api/labs/library', { headers: { cookie }, signal: AbortSignal.timeout(120_000) })
  return { status: res.status, body: await res.json().catch(() => null) }
}

/** 그 답이 설치본의 Labs 가 돈다는 뜻인가 — `{ok, said}`. Labs 의 포트는 판마다 하나라, 이 PC 의 Nabla 가 Labs 를 켜 둔 실행기에서는 얻지 못한다. 그때는
 *  포트를 얻지 못했다는 답까지 잰다 — Labs 의 코드가 모두 올라온 뒤에만 나오는 답이다 */
export function labsVerdict({ status, body }, { port, portTaken }) {
  if (status === 200 && body && Array.isArray(body.models) && body.engine) return { ok: true, said: `Labs started from the installed app (${body.models.length} models)` }
  const why = body && typeof body.detail === 'string' ? body.detail : JSON.stringify(body)
  if (portTaken && status === 503 && why.includes(`port ${port}`)) return { ok: true, said: `Labs loaded, and said that port ${port} is in use on this machine` }
  return { ok: false, said: `Labs did not start from the installed app (${status} ${why})` }
}

const health = (origin) => ask(origin + '/health', { signal: AbortSignal.timeout(3000) }).then((r) => (r.ok ? r.json() : null))
const engineHealth = (origin) => ask(origin + '/api/nabla/health', { signal: AbortSignal.timeout(3000) }).then((r) => (r.ok ? r.json() : null))

function readEngineState(root) {
  try {
    return readJson(path.join(root, 'engine.json'))
  } catch {
    return null
  }
}

export function readServerState(root) {
  try {
    const doc = readJson(path.join(root, 'server.json'))
    return doc && typeof doc === 'object' ? doc : null
  } catch {
    return null
  }
}

export function readLastVersion(userDataDir) {
  try {
    const doc = readJson(path.join(userDataDir, 'last-version.json'))
    return doc && typeof doc.version === 'string' ? doc.version : null
  } catch {
    return null
  }
}

function samePath(a, b) {
  return path.resolve(a).toLowerCase() === path.resolve(b).toLowerCase()
}

function tail(file, bytes = 3000) {
  try {
    const data = fs.readFileSync(file)
    return data.subarray(Math.max(0, data.length - bytes)).toString('utf8')
  } catch {
    return '(none)'
  }
}

function running(productName) {
  const res = spawnSync(path.join(SYSTEM32, 'tasklist.exe'), ['/FI', `IMAGENAME eq ${productName}.exe`, '/FO', 'CSV', '/NH'],
    { encoding: 'utf8' })
  if (res.error || res.status !== 0) {
    throw new Error(`tasklist.exe failed (status ${res.status}): ${(res.error && res.error.message) || res.stderr || 'unknown error'}`.trim())
  }
  const out = res.stdout || ''
  return out.split(/\r?\n/).some((line) => line.startsWith('"'))
}

// 방금 닫은 실행 파일은 백신이 검사하느라 잠깐 쥐고 있을 수 있다(EPERM · EBUSY). 한 번에 포기하면 20분 구운 설치본이 그 때문에 떨어진다. 1초, 2초 … 로 늘려
// 가며 다시 지운다(모두 45초). 그동안에도 놓지 않는 파일은 남은 프로세스의 것이라 그대로 실패한다
const HELD_FILE = { maxRetries: 9, retryDelay: 1000 }

export function removeSmokeTree(dir, retry = HELD_FILE) {
  const rootStat = fs.lstatSync(dir, { throwIfNoEntry: false })
  if (!rootStat) return
  if (rootStat.isSymbolicLink()) {
    try { fs.unlinkSync(dir) } catch { fs.rmdirSync(dir) }
    return
  }
  const unlinkLinks = (current) => {
    for (const entry of fs.readdirSync(current, { withFileTypes: true })) {
      const full = path.join(current, entry.name)
      const stat = fs.lstatSync(full)
      if (stat.isSymbolicLink()) {
        try { fs.unlinkSync(full) } catch { fs.rmdirSync(full) }
      } else if (stat.isDirectory()) {
        unlinkLinks(full)
      }
    }
  }
  unlinkLinks(dir)
  fs.rmSync(dir, { recursive: true, force: true, ...retry })
}

async function main() {
  if (process.platform !== 'win32') fail('the release smoke drives a Windows installer')
  const args = parseArgs(process.argv.slice(2), { flavor: 'release', 'cleanup-data': false },
    ['installer', 'version', 'flavor', 'engine', 'cleanup-data', 'isolated'])
  if (typeof args['cleanup-data'] !== 'boolean') fail('--cleanup-data takes no value')
  if (args.engine !== undefined && args.engine !== 'true' && args.engine !== 'false') fail(`--engine must be true or false, got ${JSON.stringify(args.engine)}`)
  const isolated = args.isolated !== undefined
  if (isolated && (typeof args.isolated !== 'string' || !args.isolated.trim())) fail('--isolated requires an absolute scratch directory path')
  const flavor = FLAVORS[args.flavor]
  if (!flavor || String(args.flavor).startsWith('_')) fail(`unknown flavor: ${args.flavor}`)
  if (!isolated && args.flavor === 'release' && (process.env.GITHUB_ACTIONS !== 'true' || process.env.RUNNER_ENVIRONMENT === 'self-hosted')) {
    fail('the release identity is installed only on a disposable CI runner - it shares its GUID with a real install (use --flavor test or --isolated <dir> here)')
  }
  checkVersion(args.version)
  if (typeof args.version !== 'string' || typeof args.installer !== 'string') fail('give --installer <setup.exe> and --version X.Y.Z')
  const installer = path.resolve(args.installer)
  const artifact = flavor.artifactName.replace('${ext}', 'exe')
  if (path.basename(installer) !== artifact) fail(`--installer must be the ${args.flavor} installer ${artifact}, got ${path.basename(installer)}`)
  if (!fs.existsSync(installer)) fail(`installer not found: ${installer}`)

  const entryExists = (p) => fs.lstatSync(p, { throwIfNoEntry: false }) !== undefined
  let places
  let updaterCache
  let cleanSlateVerified = false
  let hadUpdaterCache = false
  let scratch = null
  let protectedRoots = []
  const forbiddenPorts = forbiddenPortsForFlavor(args.flavor)

  if (isolated) {
    const problem = isolatedRootProblem(args.isolated, { env: process.env, flavor, repo: REPO, installer })
    if (problem) fail(problem)
    ;({ protectedRoots } = protectedRootsFor(process.env, flavor, { repo: REPO, installer }))
    scratch = scratchLayout(args.isolated)
    places = {
      install: path.join(scratch.local, 'Programs', flavor.name),
      data: path.join(scratch.local, flavor.dataFolder),
      userData: path.join(scratch.roaming, flavor.productName),
    }
    updaterCache = path.join(scratch.local, `${flavor.name}-updater`)
    // 다층 방어: 모든 격리 자리가 스크래치 뿌리 안에 있고 실제 보호 자리와 겹치지 않음을 디렉터리 생성 전에 다시 잰다
    for (const [label, target] of Object.entries({ ...places, updaterCache })) {
      if (!insidePath(target, scratch.home)) fail(`isolated ${label} path escaped scratch root: ${target}`)
      for (const realPlace of protectedRoots) {
        if (insidePath(target, realPlace) || insidePath(realPlace, target)) {
          fail(`isolated ${label} path ${target} overlaps protected path ${realPlace}`)
        }
      }
    }
    for (const dir of [scratch.home, scratch.profile, scratch.local, scratch.roaming, scratch.temp, places.userData]) {
      fs.mkdirSync(dir, { recursive: true })
    }
    fs.writeFileSync(path.join(scratch.home, SMOKE_MARKER), JSON.stringify({ made: new Date().toISOString(), flavor: args.flavor, version: args.version }) + '\n')
    cleanSlateVerified = true
    hadUpdaterCache = false
  } else {
    places = {
      install: path.join(LOCAL, 'Programs', flavor.name),
      data: path.join(LOCAL, flavor.dataFolder),
      userData: path.join(ROAMING, flavor.productName),
    }
    updaterCache = path.join(LOCAL, `${flavor.name}-updater`)
    const present = Object.entries(places).filter(([, p]) => entryExists(p))
    if (present.length) fail(`already on this machine - not touching it:\n${present.map(([k, p]) => `  ${k}: ${p}`).join('\n')}`)
    cleanSlateVerified = true
    hadUpdaterCache = entryExists(updaterCache)
  }

  const exe = path.join(places.install, `${flavor.productName}.exe`)
  const pythonExe = path.join(places.install, 'resources', 'python', 'python.exe')
  const order = path.join(places.install, 'resources', 'finish.json')      // 마무리가 남았다는 표지(D875)
  const uninstaller = path.join(places.install, `Uninstall ${flavor.productName}.exe`)
  const root = path.join(places.data, 'data')
  const engineHome = path.join(places.data, 'engine')
  apiTokenRoot = root
  let origin = `http://127.0.0.1:${flavor.port}`
  if (!isolated && (await health(origin).catch(() => null))) fail(`something already answers on ${origin}`)

  const smokeStarted = Date.now()
  const isolatedCtx = { roots: new Map() }
  const isolatedSnapshot = () => processSnapshot({ roots: liveRoots(isolatedCtx), appDir: places.install, home: scratch.home, since: smokeStarted })

  let app = null
  let appRootIdentity = null
  let appExited = null
  let engineOrigin = null
  try {
    if (isolated) {
      say('verifying and extracting installer in isolation', installer, '->', places.install)
      const inspected = inspectNsisInstaller(installer, { flavor, version: args.version })
      check(inspected.crcVerified, `installer PE/NSIS header, identity strings, and CRC32 (0x${inspected.crc.toString(16)}) verified`)
      check(inspected.uninstallerVerified, 'installer embeds a valid NSIS uninstaller executable')
      const unpacked = extractInstallerPayload(installer, inspected.archive, places.install, scratch.home)
      check(fs.existsSync(exe), `extracted embedded app-64.7z (${unpacked.extractedFiles} files, ${unpacked.entryCount} entries) into ${places.install}`)
      // 설치 프로그램처럼 마무리한다. 지시서가 없는 설치 파일(D875 앞의 판)은 다 만들어진 앱을 싣고 있다
      if (fs.existsSync(order)) {
        const resources = path.dirname(order)
        const finished = spawnSync(pythonExe, ['-X', 'utf8', '-B', path.join(resources, 'app', 'backend', 'install_finish.py'), 'finish', resources],
          { encoding: 'utf8', windowsHide: true, env: isolatedSmokeEnv(process.env, scratch.home) })
        check(finished.status === 0, `finished the installation as the installer does${finished.status === 0 ? '' : ` (${finished.error?.message ?? `exit ${finished.status}: ${finished.stderr}`})`}`)
      }
    } else {
      say('installing', installer)
      const installed = spawnSync(installer, ['/S'], { stdio: 'inherit' })
      check(installed.status === 0 && fs.existsSync(exe), `installed silently (${exe})`)
    }
    // 지시서가 남았으면 설치 마무리(D875)가 끝나지 않은 것이다 - 앱은 떠서 스스로 마치지만, 설치 프로그램이 제 일을 했는지는 여기서만 드러난다
    check(!fs.existsSync(order), 'the installation is finished (no resources/finish.json left)')

    // 셸 그대로 — 창 · 고정 포트(격리 모드에서는 점유 시 10칸 사다리) · 백엔드 감독 · 씨앗. 개발 셸의 NABLA_* 는 넘기지 않는다(셸도 벗긴다).
    const env = isolated
      ? isolatedSmokeEnv(process.env, scratch.home)
      : Object.fromEntries(Object.entries(process.env).filter(([k]) => !k.toUpperCase().startsWith('NABLA_')))
    check(!Object.keys(env).some((k) => k.toUpperCase() === 'PYTHONUTF8'), 'PYTHONUTF8 is not set (the runner code page stays)')
    const launchArgs = isolated ? [`--user-data-dir=${places.userData}`] : []
    app = spawn(exe, launchArgs, { env, stdio: 'ignore', detached: false })
    app.once('exit', (code, signal) => { appExited = { code, signal } })
    if (isolated) {
      appRootIdentity = holdRoot(isolatedCtx, app, exe)
      const serverState = await waitFor('isolated backend server.json', () => {
        if (appExited) throw new FatalSmokeError(`isolated app exited before backend became ready (code ${appExited.code}, signal ${appExited.signal})`)
        const state = readServerState(root)
        if (!state || !Number.isInteger(state.port)) return null
        if (!samePath(state.root || '', root) || !samePath(state.exe || '', pythonExe)) return null
        if (!isAllowedFlavorPort(state.port, flavor.port, forbiddenPorts)) {
          throw new FatalSmokeError(`isolated backend bound unexpected port ${state.port} (expected ${flavor.port} or its fallback ladder)`)
        }
        return state
      }, { timeoutMs: 180_000, everyMs: 500 })
      origin = `http://127.0.0.1:${serverState.port}`
      say(`isolated backend listening on ${origin} (pid ${serverState.pid})`)
      const first = await waitFor(`${origin}/health`, () => {
        if (appExited) throw new FatalSmokeError(`isolated app exited while waiting for /health (code ${appExited.code}, signal ${appExited.signal})`)
        return health(origin)
      }, { timeoutMs: 180_000, everyMs: 1000 })
      check(first.version === args.version, `the backend reports version ${first.version}`)
      check(samePath(first.root, root), `the data root is ${first.root}`)
      check(first.root_state === 'seeded', `the first start filled the data root from the seed (root_state ${first.root_state})`)
      if (serverState.instance) check(first.instance === serverState.instance, 'the answering backend matches the isolated server.json instance')
      const recordedVersion = await waitFor('isolated userData last-version.json', () => {
        const v = readLastVersion(places.userData)
        return v === args.version ? v : null
      }, { timeoutMs: 30_000, everyMs: 250 })
      check(recordedVersion === args.version, `Electron wrote userData inside the isolated root (${places.userData})`)
    } else {
      const first = await waitFor(`${origin}/health`, () => health(origin), { timeoutMs: 180_000, everyMs: 1000 })
      check(first.version === args.version, `the backend reports version ${first.version}`)
      check(samePath(first.root, root), `the data root is ${first.root}`)
      check(first.root_state === 'seeded', `the first start filled the data root from the seed (root_state ${first.root_state})`)
    }

    // 셸 → 백엔드 env 배선(D151) — 릴리스판은 사용량 폴링을 뿌리의 설정에 맡기고(강제 없음), 이 기계의 시험판은 셸이 끈다.
    // Setup 응답에는 git 항목이 있다(셸 스위치로 저장된 PATH 를 다시 읽은 뒤 맨 이름 `git --version` 으로 잰다).
    const settings = await api(origin, '/api/settings')
    const forced = args.flavor === 'release' ? null : false
    check(settings && settings.usage_poll_forced === forced,
      `usage polling is ${forced === null ? 'left to the data root setting' : 'turned off by the shell'} (usage_poll_forced ${settings && settings.usage_poll_forced})`)
    const mcp = settings && settings.features ? settings.features.mcp : undefined
    if (OFFICIAL) check(mcp === true, `the official app carries the MCP code (features.mcp ${mcp})`)
    else say(`an open-source checkout: features.mcp is ${mcp} (not checked)`)
    const setup = await api(origin, '/api/registry/setup')
    check(setup && setup.git && typeof setup.git.ok === 'boolean', `the Setup band reports git (ok ${setup && setup.git && setup.git.ok})`)

    // 채팅 엔진(D659 · D665) — 층을 실었으면 감독이 띄운 엔진이 층의 판으로 답한다. 실었는지는 engine 잡의 답과 같아야 한다
    const layerManifest = path.join(places.install, 'resources', 'engine', ENGINE_MANIFEST)
    const carries = fs.existsSync(layerManifest)
    if (args.engine !== undefined) {
      check(carries === (args.engine === 'true'), `the installer ${carries ? 'carries' : 'carries no'} chat engine layer, as the engine job decided (${args.engine})`)
    }
    if (carries) {
      const engineVersion = readJson(layerManifest).version
      const state = await waitFor('the supervisor to report the chat engine running', () => {
        const s = readEngineState(root)
        return s && s.pid && s.origin ? s : null
      }, { timeoutMs: 180_000, everyMs: 1000 })
      const stateProblems = engineStateProblems(state, engineVersion)
      check(stateProblems.length === 0, `the supervisor runs engine ${engineVersion} at ${state.origin}${stateProblems.length ? ` (${stateProblems.join('; ')})` : ''}`)
      if (isolated) {
        check(typeof state.home === 'string' && samePath(state.home, engineHome),
          `the chat engine home stays inside the isolated root (${state.home || '(missing)'})`)
      }
      engineOrigin = state.origin
      const answer = await waitFor(`${engineOrigin}/api/nabla/health`, () => engineHealth(engineOrigin), { timeoutMs: 60_000, everyMs: 1000 })
      const healthProblems = engineHealthProblems(answer, engineVersion)
      check(healthProblems.length === 0, `the chat engine answers health as Nabla ${answer.version}${healthProblems.length ? ` (${healthProblems.join('; ')})` : ''}`)
    } else {
      say('the installer carries no chat engine layer; Chat shows that the engine is not set up')
    }

    if (OFFICIAL) {
      const portTaken = netstatRows().some((row) => row.state === 'LISTENING' && row.local.port === flavor.labsPort)
      const labs = labsVerdict(await askLabs(origin, apiToken()), { port: flavor.labsPort, portTaken })
      check(labs.ok, labs.said)
    }

    if (isolated) {
      // 격리 실행의 모든 프로세스가 격리 자리 안에 머물고 실제 Nabla · 금지 포트를 건드리지 않는지 실시간 감사한다
      const snap = isolatedSnapshot()
      const classified = snap.map((p) => ({ ...p, role: classifyProcess(p, places.install, flavor.productName) }))
      const allowed = [places.install, scratch.home]
      const cmdProblems = []
      for (const p of classified) {
        if (isOurs(p.role)) {
          for (const f of commandLineFindings(p.cmd || '', { allowed, protectedRoots, forbiddenPorts })) {
            cmdProblems.push({ pid: p.pid, role: p.role, ...f })
          }
        } else {
          for (const f of commandLineFindings(p.cmd || '', { allowed: [p.exe ? win.dirname(p.exe) : scratch.home, ...allowed], protectedRoots, forbiddenPorts })) {
            if (f.kind !== 'outside') cmdProblems.push({ pid: p.pid, role: p.role, name: p.name, ...f })
          }
        }
      }
      check(classified.some((p) => p.role === 'shell') && classified.some((p) => p.role === 'backend'),
        `isolated snapshot sees both shell and backend (${classified.length} process(es))`)
      check(cmdProblems.length === 0, `every isolated process command line stays inside the scratch root (${cmdProblems.length ? JSON.stringify(cmdProblems.slice(0, 6)) : 'clean'})`)
      const badPorts = portFindings(netstatRows(), new Set(classified.map((p) => p.pid)), forbiddenPorts)
      check(badPorts.length === 0, `no isolated process binds or calls a forbidden port (${badPorts.length ? JSON.stringify(badPorts.slice(0, 6)) : 'clean'})`)
    }

    // 목록의 항목은 `{meta, source, graph}`, 스쿼드 하나는 `{meta, graph, …}` 이다 — id · 이름은 meta 에 있다
    const idOf = (t) => (t && t.meta ? t.meta.id : t && t.id)
    const nameOf = (t) => (t && t.meta ? t.meta.name : t && t.name)
    const listOf = (doc) => (Array.isArray(doc) ? doc : (doc && doc.structures) || [])
    // 새 설치의 Build 는 비어 있다 — 씨앗이 스쿼드를 하나라도 실었다면 출하 스쿼드가 되살아난 것이다
    const squads = listOf(await api(origin, '/api/structures'))
    check(squads.length === 0, `the fresh install has no squads (${squads.length})`)
    const saved = await api(origin, '/api/structures', { method: 'POST', body: SMOKE_SQUAD })
    const id = idOf(saved)
    check(id === SQUAD_ID, `saved a one-node squad as ${id}`)
    const back = await api(origin, `/api/structures/${encodeURIComponent(id)}`)
    check(nameOf(back) === SQUAD_NAME, `read the Korean squad name back unchanged (${nameOf(back)})`)
    const again = listOf(await api(origin, '/api/structures'))
    check(again.length === 1 && again.some((t) => idOf(t) === id && nameOf(t) === SQUAD_NAME), 'the list shows it too, and only it')

    say('closing the app')
    if (isolated) {
      // 격리 모드에서는 절대 `/IM Nabla.exe` 를 쓰지 않는다 — 같은 기계에 떠 있는 실제 Nabla 를 건드리지 않도록 신원이 일치하는 PID 에만 WM_CLOSE 를 보낸다
      const current = appRootIdentity ? processIdentities([appRootIdentity.pid]).get(appRootIdentity.pid) : null
      if (current && current.created === appRootIdentity.created && samePath(current.exe || '', appRootIdentity.exe)) {
        spawnSync(path.join(SYSTEM32, 'taskkill.exe'), ['/PID', String(appRootIdentity.pid)], { stdio: 'ignore' })
      }
      // 한 번 재는 데 바쁜 PC 에서는 10초쯤 걸린다(프로세스 표 전체를 읽는다) - 앱이 닫히는 시간이 아니라 재는 시간의 몫까지 넉넉히 둔다
      await waitFor('the isolated app and backend to close', async () => !(await health(origin).catch(() => null)) && isolatedSnapshot().length === 0,
        { timeoutMs: 180_000, everyMs: 1000 })
      say('ok the isolated app and its backend closed')
    } else {
      spawnSync(path.join(SYSTEM32, 'taskkill.exe'), ['/IM', `${flavor.productName}.exe`], { stdio: 'ignore' })   // WM_CLOSE — 정상 종료
      await waitFor('the app to close', async () => !(await health(origin).catch(() => null)) && !running(flavor.productName),
        { timeoutMs: 60_000, everyMs: 1000 })
      say('ok the app and its backend closed')
    }
    app = null
    if (engineOrigin) {
      // 감독이 엔진을 트리째 끝낸다 — 앱을 닫은 뒤 남은 엔진은 제거 프로그램이 지우지 못하는 고아다
      await waitFor('the chat engine to stop with the app', async () => !(await engineHealth(engineOrigin).catch(() => null)), { timeoutMs: 60_000, everyMs: 1000 })
      say('ok the chat engine stopped with the app')
    }

    if (isolated) {
      say('removing isolated install directory')
      removeSmokeTree(places.install)
      check(!entryExists(places.install), `removed isolated install directory with no locked files (${places.install})`)
      check(fs.existsSync(root), `uninstalled; the data root stays (${root})`)
      if (args['cleanup-data'] && cleanSlateVerified) {
        const cleanProblem = isolatedRootProblem(scratch.home, { env: process.env, flavor, repo: REPO, installer, allowExistingMarker: true })
        if (cleanProblem) fail(`refusing to clean isolated root: ${cleanProblem}`)
        removeSmokeTree(scratch.home)
        say('ok cleaned up isolated smoke scratch root')
      }
    } else {
      say('uninstalling')
      spawnSync(uninstaller, ['/S'], { stdio: 'inherit' })
      // NSIS 제거 프로그램은 자기를 임시 폴더로 옮겨 돌고 곧바로 돌아온다 — 설치 폴더가 사라질 때까지 기다린다
      await waitFor('the uninstaller to finish', () => !entryExists(places.install), { timeoutMs: 120_000 })
      check(fs.existsSync(root), `uninstalled; the data root stays (${root})`)
      if (args['cleanup-data'] && cleanSlateVerified) {
        removeSmokeTree(places.data)
        removeSmokeTree(places.userData)
        if (!hadUpdaterCache) removeSmokeTree(updaterCache)
        say('ok cleaned up smoke-created data folders')
      }
    }
    say('PASS')
  } catch (err) {
    console.error(`[release-smoke] FAIL: ${err.message}`)
    console.error(`--- backend.log (tail) ---\n${tail(path.join(root, 'logs', 'backend.log'))}`)
    console.error(`--- desktop.log (tail) ---\n${tail(path.join(root, 'logs', 'desktop.log'))}`)
    let stopped = false
    if (isolated) {
      if (!app && !appRootIdentity && !entryExists(places.install)) {
        stopped = true
      } else {
        try {
          endRoots(isolatedCtx)
          const leftover = isolatedSnapshot()
          if (leftover.length) endProcesses(leftover)
          stopped = Boolean(await waitFor('isolated processes to exit after failure', () => isolatedSnapshot().length === 0,
            { timeoutMs: 15_000, everyMs: 500 }).catch(() => false))
        } catch {
          stopped = false
        }
      }
      if (args['cleanup-data'] && cleanSlateVerified) {
        try {
          if (!stopped) {
            console.error('[release-smoke] cleanup skipped: isolated process is still running')
          } else {
            let uninstalledOk = !entryExists(places.install)
            if (!uninstalledOk) {
              removeSmokeTree(places.install)
              uninstalledOk = !entryExists(places.install)
            }
            if (!uninstalledOk) {
              console.error('[release-smoke] cleanup skipped: isolated install directory still exists')
            } else if (!isolatedRootProblem(scratch.home, { env: process.env, flavor, repo: REPO, installer, allowExistingMarker: true })) {
              removeSmokeTree(scratch.home)
            }
          }
        } catch (cleanupErr) {
          console.error(`[release-smoke] cleanup warning: ${cleanupErr.message}`)
        }
      }
    } else {
      try {
        stopped = !running(flavor.productName)
      } catch {
        stopped = false
      }
      if (app || !stopped) {
        spawnSync(path.join(SYSTEM32, 'taskkill.exe'), ['/IM', `${flavor.productName}.exe`, '/T', '/F'], { stdio: 'ignore' })
        stopped = Boolean(await waitFor('the app process to exit after failure', () => !running(flavor.productName), { timeoutMs: 15_000, everyMs: 500 }).catch(() => false))
      }
      if (args['cleanup-data'] && cleanSlateVerified) {
        try {
          if (!stopped) {
            console.error('[release-smoke] cleanup skipped: app process is still running')
          } else {
            let uninstalledOk = !entryExists(places.install)
            if (!uninstalledOk && fs.existsSync(uninstaller)) {
              spawnSync(uninstaller, ['/S'], { stdio: 'ignore' })
              uninstalledOk = Boolean(await waitFor('the uninstaller to finish after failure', () => !entryExists(places.install), { timeoutMs: 60_000 }).catch(() => false))
            }
            if (!uninstalledOk) {
              console.error('[release-smoke] cleanup skipped: install directory still exists after uninstall')
            } else {
              removeSmokeTree(places.data)
              removeSmokeTree(places.userData)
              if (!hadUpdaterCache) removeSmokeTree(updaterCache)
            }
          }
        } catch (cleanupErr) {
          console.error(`[release-smoke] cleanup warning: ${cleanupErr.message}`)
        }
      }
    }
    process.exitCode = 1
  }
}

const isMain = process.argv[1] && path.resolve(process.argv[1]).toLowerCase() === fileURLToPath(import.meta.url).toLowerCase()
if (isMain) {
  main().catch((err) => {
    console.error(err.stack || err.message || err)
    process.exit(1)
  })
}
