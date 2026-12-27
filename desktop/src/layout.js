'use strict'
// 셸이 쓰는 자리 — 설치 폴더(코드)와 데이터 뿌리(사용자 것)를 가른다(D145).
//
// 설치 폴더는 업데이트마다 통째로 바뀐다. 데이터 뿌리는 그 밖(`%LOCALAPPDATA%\<데이터 폴더>\data`)에 두어 업데이트가
// 사용자 데이터를 지우지 않게 한다. Roaming 이 아니다 — runs 가 크고 `.cli-home` 에 자격증명 사본이 든다.
// 데이터 폴더 이름은 정체성에서 온다(릴리스 `Nabla`, 시험 `Nabla Test`) — 시험 설치가 실제 사용자 데이터에 닿지 않는다.
//
// macOS(D832)는 `~/Library/Application Support/<데이터 폴더>` 아래에 같은 이름의 폴더들을 두고, 로그만 macOS 의 관례대로 `~/Library/Logs/<데이터 폴더>` 에 둔다.
// 그 폴더들은 본인만 읽는다(`ownerOnly`).
const crypto = require('node:crypto')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')

// 개발 실행(`npm start`, 패키징 안 됨)은 레포를 코드로, `Nabla Dev` 를 데이터 폴더로 쓴다. 채팅 엔진의 기준 포트(D659)는 정체성마다 하나다 —
// 릴리스 47221 · 시험 47222(`flavors.json` 의 `enginePort`, 빌드가 패키지의 `nablaDesktop` 에 싣는다) · 개발 47223. 끝자리가 1 · 2 · 3 이라 백엔드의
// 사다리(끝자리 7 · 8 · 0)와 로컬 피드(47219)를 밟지 않는다. Labs 의 포트도 정체성마다 하나다 - 릴리스 47600 · 시험 47601 · 개발 47602.
const DEV = { flavor: 'dev', port: 47220, dataFolder: 'Nabla Dev', enginePort: 47223, labsPort: 47602 }

// 채팅 엔진 층(D659)은 매니페스트가 있을 때만 있는 것으로 본다 — 없으면 null 이고 셸은 엔진의 이름을 싣지 않는다.
function engineLayer(dir) {
  return fs.existsSync(path.join(dir, '.nabla-engine.json')) ? dir : null
}

const HEX64 = /^[0-9a-f]{64}$/

// 엔진 층과 그 층을 믿는 값(D659 의 층 묶기, R2 P2) — {engine: 층 폴더 | null, engineDigest: 매니페스트 바이트의 sha256 | null}. 백엔드의 감독이 엔진의 node 를
// 처음 돌리기 전에 매니페스트를 이 값과, 층의 파일을 매니페스트와 맞댄다(`NABLA_ENGINE_DIGEST`). 층 옆의 매니페스트는 스스로를 증명하지 못하므로 값은 그 밖에서 온다:
// - 설치본은 빌드가 패키지 정체성에 실은 값(`nablaDesktop.engineLayer.manifestSha256`, app.asar 안의 package.json)이다. 그 칸이 null 이거나 없는 정체성은 엔진을
//   싣지 않는 판이라 설치 폴더에 층이 나타나도 켜지 않는다. 값의 꼴이 틀리면 층은 두고 값을 null 로 준다 — 백엔드가 엔진을 띄우지 않고 그 까닭을 Chat 탭에 보인다.
// - 개발 실행(패키징 안 됨)에는 믿을 뿌리가 없다 — 스테이징한 매니페스트를 그대로 잰다(개발자의 트리다).
function engineTrust({ packaged, meta, dir, readFile = fs.readFileSync }) {
  if (packaged) {
    const pinned = meta ? meta.engineLayer : null
    if (!pinned || typeof pinned !== 'object') return { engine: null, engineDigest: null }
    const digest = typeof pinned.manifestSha256 === 'string' && HEX64.test(pinned.manifestSha256) ? pinned.manifestSha256 : null
    return { engine: engineLayer(dir), engineDigest: digest }
  }
  const layer = engineLayer(dir)
  if (!layer) return { engine: null, engineDigest: null }
  try {
    return { engine: layer, engineDigest: crypto.createHash('sha256').update(readFile(path.join(layer, '.nabla-engine.json'))).digest('hex') }
  } catch {
    return { engine: layer, engineDigest: null }
  }
}

function identity(app) {
  if (!app.isPackaged) return DEV
  const meta = require('../package.json').nablaDesktop
  if (!meta || !meta.port || !meta.dataFolder) throw new Error('packaged package.json has no nablaDesktop identity')
  return meta
}

// 작업 표시줄 · 시작 메뉴 · 알림이 이 앱을 알아보는 이름(AppUserModelID, D665). electron-builder 의 NSIS 설치 프로그램은 바로가기에 appId 를
// AUMID 로 적는다(`WinShell::SetLnkAUMI "$newStartMenuLink" "${APP_ID}"`). 실행 중인 창이 같은 이름을 쓰지 않으면 Windows 가 실행 파일 경로로
// 따로 지어, 고정한 단추와 도는 창이 갈라지고 알림이 다른 이름으로 뜬다. 그래서 설치본은 빌드가 패키지의 `nablaDesktop` 에 실은 그 정체성의 appId
// (`flavors.json`)를 쓴다. 개발 실행(바로가기가 없다)과 appId 가 없거나 꼴이 틀린 정체성은 null 이고 셸은 Electron 의 기본값을 그대로 둔다.
// 꼴은 Windows 의 제한(128자 이하, 공백 없음)과 appId 의 역도메인 꼴을 함께 잰다.
const APP_USER_MODEL_ID = /^[A-Za-z0-9][A-Za-z0-9.-]{0,127}$/

function appUserModelId(id, platform = process.platform) {
  if (platform !== 'win32' || !id || typeof id.appId !== 'string') return null
  return APP_USER_MODEL_ID.test(id.appId) ? id.appId : null
}

// 동봉 파이썬(`<resources>/python`)의 실행 파일 - 어느 OS 나 그 폴더의 맨 위에 있다(격리하는 `._pth` 가 실행 파일 옆에 있어야 한다)
const pythonIn = (dir, platform = process.platform) => path.join(dir, platform === 'darwin' ? 'python3.12' : 'python.exe')

function codeLayout(app) {
  if (app.isPackaged) {
    const res = process.resourcesPath
    return {
      python: pythonIn(path.join(res, 'python')),
      appDir: path.join(res, 'app'),
      dist: path.join(res, 'app', 'frontend', 'dist'),
      seed: path.join(res, 'app', 'seed'),
      ...engineTrust({ packaged: true, meta: identity(app), dir: path.join(res, 'engine') }),
      // 시험 손잡이의 문은 둘 다여야 열린다 — 스위치 자원(설치 폴더의 낱장 파일이라 같은 사용자가 놓을 수 있다)과 패키지 안의 정체성
      testSwitch: fs.existsSync(path.join(res, 'test-switch.json')) && identity(app).flavor === 'test',
    }
  }
  const repo = path.resolve(__dirname, '..', '..')
  return {
    python: path.join(repo, '.venv', ...(process.platform === 'win32' ? ['Scripts', 'python.exe'] : ['bin', 'python'])),
    appDir: repo,
    dist: path.join(repo, 'frontend', 'dist'),
    // 개발 실행의 씨앗은 스테이징이 구운 것(`node scripts/stage-app.mjs` 또는 빌드)이다 — 없으면 씨앗 없이(빈 뿌리) 뜬다.
    seed: path.join(repo, 'desktop', 'staging', 'app', 'seed'),
    // 개발 실행의 엔진 층은 `node scripts/stage-engine.mjs` 가 구운 것이다 — 없으면 엔진 없이 뜬다(Chat 탭은 준비 안내).
    ...engineTrust({ packaged: false, meta: null, dir: path.join(repo, 'desktop', 'staging', 'engine') }),
    testSwitch: false,
  }
}

// 격리 인수 실행의 손잡이(D659, WS14 설계 §13) — 서명 없는 시험판을 설치하지 않고 띄우는 인수 도구가 userData 와 LOCALAPPDATA 아래의 자리(데이터
// 뿌리 · 웹 탭 프로필 · 엔진 홈)를 스크래치 뿌리 하나 아래로 옮긴다: `<뿌리>\Local\<데이터 폴더>\…` 와 `<뿌리>\Roaming\<데이터 폴더>`(userData).
// Electron 의 userData 는 Windows 의 알려진 폴더에서 오므로 env 의 APPDATA 만으로는 옮겨진다고 장담할 수 없다. 시험 스위치(`codeLayout().testSwitch`
// — 시험 정체성 설치본의 스위치 자원과 패키지 안의 정체성이 둘 다 시험일 때)가 있을 때만 듣고, 값이 절대 경로일 때만 받는다(상대 경로는 셸의 작업
// 폴더에 따라 다른 자리가 된다). 릴리스판 · 개발 실행에는 스위치가 없어 듣지 않는다. 이름이 `NABLA_` 로 시작하니 백엔드 env 로는 가지 않는다(env.js).
const TEST_ROOT_ENV = 'NABLA_DESKTOP_TEST_ROOT'
let scratchLocal = null

function testRoot(code, env = process.env) {
  if (!code || code.testSwitch !== true) return null
  const dir = env[TEST_ROOT_ENV]
  return typeof dir === 'string' && path.isAbsolute(dir) ? path.resolve(dir) : null
}

// 손잡이를 건다 — 스크래치 뿌리가 있으면 그때부터 localBase() 가 `<뿌리>\Local` 이고, 부르는 쪽(main.js)이 옮길 userData 와 함께 돌려준다. 없으면
// 손잡이를 거두고 null.
function useTestRoot(code, id, env = process.env) {
  const dir = testRoot(code, env)
  scratchLocal = dir ? path.join(dir, 'Local') : null
  return dir ? { root: dir, userData: path.join(dir, 'Roaming', id.dataFolder) } : null
}

function localBase(platform = process.platform) {
  if (scratchLocal) return scratchLocal
  if (platform === 'darwin') return path.join(os.homedir(), 'Library', 'Application Support')
  return process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local')
}

function dataRoot(id, platform = process.platform) {
  return path.join(localBase(platform), id.dataFolder, 'data')
}

// macOS 의 userData(셸의 localStorage · 창 상태 · 저장한 포트) - Electron 의 기본값은 데이터 폴더 바로 그 자리(`~/Library/Application Support/Nabla`)라, Chromium 의
// 파일들이 data · browser · engine 과 섞이지 않게 그 형제 폴더로 둔다. Windows 는 Electron 의 기본값(`%APPDATA%\<이름>`)을 그대로 쓴다.
function shellHome(id, platform = process.platform) {
  return path.join(localBase(platform), id.dataFolder, 'shell')
}

// 로그 폴더 - macOS 는 `~/Library/Logs/<데이터 폴더>`(Console 앱이 보여 주는 자리), 그 밖에는 데이터 뿌리의 `logs`. 격리 인수 실행이면 스크래치 뿌리 아래다.
function logsFolder(id, platform = process.platform) {
  if (platform !== 'darwin') return path.join(dataRoot(id, platform), 'logs')
  return path.join(scratchLocal ? path.join(path.dirname(scratchLocal), 'Logs') : path.join(os.homedir(), 'Library', 'Logs'), id.dataFolder)
}

// macOS 의 우리 폴더들을 만들고 본인만 읽게 한다(700) - 홈 폴더의 새 폴더는 다른 로컬 사용자도 읽을 수 있는 권한(755)으로 생긴다. 이미 있던 폴더도 다시 잠근다.
// 못 한 것은 던지지 않고 돌려준다 - 부르는 쪽이 로그에 적는다(권한이 없는 디스크에 데이터를 옮겨 둔 사람도 앱은 떠야 한다).
function ownerOnly(id, platform = process.platform) {
  const app = path.join(localBase(platform), id.dataFolder)
  const failed = []
  for (const dir of [app, ...['data', 'browser', 'engine', 'labs', 'shell'].map((name) => path.join(app, name)), logsFolder(id, platform)]) {
    try {
      fs.mkdirSync(dir, { recursive: true, mode: 0o700 })
      fs.chmodSync(dir, 0o700)
    } catch (err) {
      failed.push({ dir, code: err.code || String(err) })
    }
  }
  return failed
}

// 웹 탭의 프로필(D188 4) — 로그인 쿠키 · 저장소 · 캐시 · 탭 파일. 데이터 뿌리(`…\data`)의 형제라 백엔드 · 씨앗 · 판 백업 · 번들 ·
// 내보내기가 다루는 뿌리 아래에 들지 않고, 판(릴리스 · 시험 · 개발 실행)마다 따로다. Roaming 이 아니다 — 커지는 캐시와 로그인을 두지 않는다.
function browserProfile(id, platform = process.platform) {
  return path.join(localBase(platform), id.dataFolder, 'browser')
}

// 채팅 엔진의 홈(D659) — 엔진의 SQLite 상태 · 첨부 · 비밀 폴더 · 사람의 커밋되지 않은 worktree 가 든다. 데이터 뿌리(`…\data`)의 형제라 씨앗 · 판
// 백업 · 번들 · 내보내기가 다루는 뿌리 아래에 들지 않고(웹 탭 프로필과 같은 판단, D188 4), 판(릴리스 · 시험 · 개발 실행)마다 따로라 시험 설치가
// 실제 사용자의 엔진에 닿지 않는다. 셸은 이 경로를 백엔드의 감독에 넘기기만 하고(`env.js` 의 engineEnv), 셸도 감독도 이 폴더를 스스로 지우지 않는다.
function engineHome(id, platform = process.platform) {
  return path.join(localBase(platform), id.dataFolder, 'engine')
}

// Labs 의 홈(D810) - 받은 모델과 그 기록이 든다. 엔진 홈처럼 데이터 뿌리의 형제라 업데이트 · 백업 · 내보내기가 건드리지 않고, 판마다 따로다.
function labsHome(id, platform = process.platform) {
  return path.join(localBase(platform), id.dataFolder, 'labs')
}

module.exports = { identity, appUserModelId, codeLayout, dataRoot, browserProfile, engineHome, engineLayer, engineTrust, labsHome, logsFolder, ownerOnly, pythonIn,
  shellHome, testRoot, useTestRoot, DEV, TEST_ROOT_ENV }
