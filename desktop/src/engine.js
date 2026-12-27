'use strict'
// 셸이 보는 채팅 엔진(D659) — 순수 모듈이다(electron 을 import 하지 않는다 — node 로 바로 시험한다).
//
// 엔진은 백엔드가 감독한다(관리 모드, `backend/chat_engine_supervisor.py`). 셸은 엔진을 띄우지도 끄지도 않고, 감독이 엔진이 준비될 때 쓰고 멈출 때
// 지우는 상태 파일 `<데이터 뿌리>\engine.json`(`{pid, port, origin, version, home, started}`)에서 엔진의 출처와 PID · 시작 시각만 읽는다. 출처는 엔진
// 프레임의 권한 · 하위 프레임 이동 · 웹 칸 판정에, PID 는 업데이트 설치 앞의 기다림에 쓴다. 권한의 확인 처리기는 동기라 HTTP 를 기다릴 수 없어서 파일이다.
// 하나의 예외는 업데이트 설치다 — 백엔드가 끝난 뒤에도 남은 엔진은 `engine-end.js` 가 끝낸다(이 모듈은 묻기만 한다). 시작 시각은 그때 그 PID 가 아직
// 감독이 띄운 엔진인지 가리는 데 쓴다.
// 엔진의 판은 엔진 층의 매니페스트(`.nabla-engine.json`)에서 읽는다 — 앱 판 하나가 엔진 빌드 하나를 싣고, 감독은 그 판이 아닌 엔진을 준비로 보지 않는다.
const fs = require('node:fs')
const path = require('node:path')

const STATE_FILE = 'engine.json'
const MANIFEST = '.nabla-engine.json'
const MAX_STATE = 64 * 1024
// 감독은 엔진을 127.0.0.1 하나에만 묶고 출처를 이 꼴로 적는다(`_Engine.origin`) — 다른 꼴은 엔진이 아니다
const STATE_ORIGIN = /^http:\/\/127\.0\.0\.1:(\d{1,5})$/
// 매니페스트의 판(`<서버 판>-nabla.<포크 커밋>`) — 화면에 가는 글이라 꼴과 길이를 묶는다
const VERSION = /^[0-9A-Za-z][0-9A-Za-z.+-]{0,199}$/

const readText = (file) => fs.readFileSync(file, 'utf8')

// 상태 파일의 글 → {origin, port, pid, started} | null. 출처가 감독의 꼴이 아니거나 포트 칸과 어긋나면 엔진이 없는 것이다. PID 가 틀린 꼴이면 출처만
// 쓴다. `started` 는 감독이 OS 에서 잰 그 PID 의 시작 시각(epoch 초, `backend/procinfo.py` 의 started_at)이고, 없거나 꼴이 틀리면 null 이다.
function parseState(text) {
  if (typeof text !== 'string' || text.length > MAX_STATE) return null
  let doc
  try {
    doc = JSON.parse(text)
  } catch {
    return null
  }
  if (!doc || typeof doc !== 'object' || Array.isArray(doc)) return null
  const m = typeof doc.origin === 'string' ? STATE_ORIGIN.exec(doc.origin) : null
  const port = m ? Number(m[1]) : 0
  if (!m || port < 1 || port > 65535 || (doc.port !== undefined && doc.port !== port)) return null
  const pid = Number.isInteger(doc.pid) && doc.pid > 0 ? doc.pid : null
  const started = typeof doc.started === 'number' && Number.isFinite(doc.started) && doc.started > 0 ? doc.started : null
  return { origin: `http://127.0.0.1:${port}`, port, pid, started }
}

// 데이터 뿌리의 상태 파일을 읽어 둔다 — `origin()` 은 상한(ttlMs) 안에서는 앞서 읽은 값을 주고(권한의 확인 처리기 · 웹 칸 판정처럼 자주 묻는 곳),
// `origin({ fresh: true })` 와 `pid()` · `identity()` 는 늘 새로 읽는다(하위 프레임 이동 · 권한 요청 · 앱 문서를 다시 실을 때 · 업데이트 설치 — 감독이
// 엔진을 다른 포트로 다시 띄웠으면 그 출처여야 한다). 파일이 없거나 못 읽으면 엔진이 없는 것이다. `identity()` 는 엔진 프로세스의 신원
// `{pid, started}` 다(PID 가 없으면 null) — 한 번 읽은 파일의 두 칸이라 서로 짝이 맞는다.
function createEngineState({ root, ttlMs = 1000, now = Date.now, readFile = readText }) {
  const file = path.join(root, STATE_FILE)
  let doc = null
  let at = -Infinity
  function load(fresh) {
    const t = now()
    if (fresh || !(t - at < ttlMs)) {
      at = t
      try {
        doc = parseState(readFile(file))
      } catch {
        doc = null
      }
    }
    return doc
  }
  return {
    file,
    origin: ({ fresh = false } = {}) => {
      const d = load(fresh)
      return d ? d.origin : null
    },
    pid: () => {
      const d = load(true)
      return d ? d.pid : null
    },
    identity: () => {
      const d = load(true)
      return d && d.pid ? { pid: d.pid, started: d.started } : null
    },
  }
}

// 엔진 층의 판 — 매니페스트의 `version`. 층이 없거나 매니페스트를 못 읽거나 꼴이 틀리면 null.
function layerVersion(layer, readFile = readText) {
  if (!layer) return null
  try {
    const doc = JSON.parse(readFile(path.join(layer, MANIFEST)))
    return doc && typeof doc.version === 'string' && VERSION.test(doc.version) ? doc.version : null
  } catch {
    return null
  }
}

// 프로세스가 아직 있는가 — 신호 0 은 있는지만 묻는다(Windows 에서는 OpenProcess 와 종료 코드). 물을 권한이 없는 것(EPERM)은 있는 것이다.
function pidAlive(pid, kill = process.kill.bind(process)) {
  if (!Number.isInteger(pid) || pid <= 0) return false
  try {
    kill(pid, 0)
    return true
  } catch (err) {
    return Boolean(err && err.code === 'EPERM')
  }
}

// 엔진이 끝났는가 — 들고 있는 PID(설치를 시작한 순간의 것 · 지금 상태 파일의 것) 가운데 산 것이 없다. 이 모듈은 묻기만 한다 — 엔진은 백엔드의
// kill-on-close Job 이 거두고, 상태 파일의 PID 는 다른 프로세스가 다시 받았을 수 있다. 기다림의 상한을 넘긴 엔진을 끝내는 것은 그 PID 가 아직 감독이
// 띄운 엔진인지(실행 파일 · 시작 시각)부터 재는 `engine-end.js` 다(B08).
function pidsGone(pids, alive = pidAlive) {
  return pids.every((pid) => !alive(pid))
}

module.exports = { STATE_FILE, MANIFEST, parseState, createEngineState, layerVersion, pidAlive, pidsGone }
