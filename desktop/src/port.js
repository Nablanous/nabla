'use strict'
// 백엔드 포트 결정(D146). 순수 모듈 — electron 을 import 하지 않는다(`node --test desktop/test` 로 바로 시험한다).
//
// 셸은 저장해 둔 대체 포트(없으면 정체성의 고정 포트)로 `serve` 를 띄운다. serve 가 준비 전에 끝나면 종료 코드가 아니라 stderr 의
// 표지(`NABLA_SERVE_EXIT {json}`)로 까닭을 읽는다 — uvicorn 은 lifespan 기동 실패에도 3 을 낸다(serve 가 1 로 바꾸지만 표지가 정본).
//
// 대체 포트는 OS 임시 포트(bind 0)가 아니라 사다리(고정 + 10 · 20 · … · 200)에서 고른다. 임시 포트 범위는 나가는 연결의 지역 포트로도
// 쓰여 다음 기동에서 다시 막힐 수 있고, 포트가 바뀌면 출처가 바뀌어 localStorage(탭 · 작업 폴더 · 권한 선택)가 빈다. 정체성마다 끝자리가
// 달라(릴리스 7 · 시험 8 · 개발 0) 서로의 사다리가 겹치지 않고 로컬 피드(47219)를 밟지 않는다.
const fs = require('node:fs')
const net = require('node:net')
const path = require('node:path')

const MARKER = 'NABLA_SERVE_EXIT '
// 사용 중이 아니라 "이 포트는 못 쓴다" 인 것 — Windows 의 제외 범위(Hyper-V · WinNAT)와 권한. 그 포트에서 답할 서버가 없다.
const PORT_FORBIDDEN = new Set([10013, 13])
const LADDER_STEP = 10
const LADDER_SIZE = 20

// 로그 끝에서 마지막 표지 하나. 없거나 깨졌으면 null.
function parseServeExit(text) {
  let found = null
  for (const line of String(text || '').split(/\r?\n/)) {
    if (!line.startsWith(MARKER)) continue
    try {
      found = JSON.parse(line.slice(MARKER.length))
    } catch {
      // 잘린 줄 — 앞의 것을 둔다
    }
  }
  return found
}

// serve 가 준비 전에 끝났을 때 셸이 할 일.
//   fallback    — 그 포트는 못 쓴다. 사다리로
//   probe-port  — 그 포트를 누가 쓴다. /health 를 보고 자기 옛 백엔드면 정리, 아니면 사다리
//   probe-owner — 같은 뿌리를 누가 쓴다. server.json 의 소유자가 자기 옛 백엔드면 정리, 아니면 오류
//   root-newer  — 새 판이 쓴 데이터 뿌리(D147). 업데이트하라는 오류 창
//   fail        — 그 밖(기동 실패 · 표지 없음). 오류 창
function onServeExit(mark) {
  if (!mark || typeof mark !== 'object') return { action: 'fail' }
  if (mark.code === 3 && mark.reason === 'port_unavailable') {
    return PORT_FORBIDDEN.has(mark.errno) ? { action: 'fallback', port: mark.port } : { action: 'probe-port', port: mark.port }
  }
  if (mark.code === 4 && mark.reason === 'root_in_use') return { action: 'probe-owner', owner: mark.owner || null }
  if (mark.code === 5 && mark.reason === 'root_newer') {
    return { action: 'root-newer', rootVersion: mark.root_version || '?', appVersion: mark.app_version || '?' }
  }
  return { action: 'fail' }
}

function samePath(a, b, platform = process.platform) {
  if (!a || !b) return false
  const norm = (p) => {
    const r = path.resolve(String(p))
    return platform === 'win32' ? r.toLowerCase() : r
  }
  return norm(a) === norm(b)
}

// 그 포트에서 답한 `/health` 와 데이터 뿌리의 `server.json` 으로 "자기 옛 백엔드" 인지 가린다. 셋이 다 맞아야 자기 것이다 —
// `/health` 의 pid · root 가 server.json 과 같고, root 가 이 셸의 데이터 뿌리이며, server.json 의 exe 가 이 셸의 파이썬이다. 하나라도
// 어긋나면 남의 것이다: 개발 상주 · 다른 설치 · 사용자가 띄운 서버를 죽이지 않는다. pid 는 서버 쪽 값끼리만 비교한다 — Windows 의
// venv `python.exe`(개발 실행)는 런처라 셸이 띄운 자식의 pid 가 서버의 pid 가 아니다.
function classifyHolder({ health, server, root, python, platform = process.platform }) {
  if (!health || typeof health !== 'object') return 'none'
  if (!server || typeof server !== 'object') return 'foreign'
  const own = Number.isInteger(health.pid) && health.pid === server.pid &&
    samePath(health.root, server.root, platform) && samePath(health.root, root, platform) &&
    samePath(server.exe, python, platform)
  return own ? 'own' : 'foreign'
}

function fallbackLadder(fixed) {
  const out = []
  for (let k = 1; k <= LADDER_SIZE; k++) {
    const p = fixed + LADDER_STEP * k
    if (p <= 65535) out.push(p)
  }
  return out
}

// 다음 후보 — 고정 포트가 먼저다(저장한 대체 포트가 막혔을 때 고정 포트의 출처와 그 localStorage 로 돌아가게), 그다음 사다리.
async function pickFallbackPort(fixed, isFree, avoid = []) {
  for (const p of [fixed, ...fallbackLadder(fixed)]) {
    if (avoid.includes(p)) continue
    if (await isFree(p)) return p
  }
  return null
}

// 루프백에 잠깐 묶어 본다. serve 가 묶기 전에 남이 잡을 수 있지만 그러면 serve 가 3 을 내고 다음 칸으로 간다.
function isPortFree(port, host = '127.0.0.1') {
  return new Promise((resolve) => {
    const srv = net.createServer()
    srv.once('error', () => resolve(false))
    srv.listen({ port, host, exclusive: true }, () => srv.close(() => resolve(true)))
  })
}

function readSavedPort(file) {
  try {
    const port = JSON.parse(fs.readFileSync(file, 'utf8')).port
    return Number.isInteger(port) && port > 0 && port <= 65535 ? port : null
  } catch {
    return null
  }
}

function savePort(file, port) {
  try {
    fs.mkdirSync(path.dirname(file), { recursive: true })
    fs.writeFileSync(file, JSON.stringify({ port }) + '\n')
  } catch {
    // 저장을 못 하면 다음 기동이 사다리를 다시 오른다 — 기동을 막지 않는다
  }
}

function clearSavedPort(file) {
  try {
    fs.rmSync(file, { force: true })
  } catch {
    // 못 지우면 다음 기동이 그 포트부터 시험할 뿐이다
  }
}

function readServerJson(root) {
  try {
    const doc = JSON.parse(fs.readFileSync(path.join(root, 'server.json'), 'utf8'))
    return doc && typeof doc === 'object' ? doc : null
  } catch {
    return null
  }
}

module.exports = {
  MARKER,
  parseServeExit,
  onServeExit,
  classifyHolder,
  fallbackLadder,
  pickFallbackPort,
  isPortFree,
  readSavedPort,
  savePort,
  clearSavedPort,
  readServerJson,
  samePath,
}
