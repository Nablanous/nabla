'use strict'
// Nabla 데스크톱 셸 — 백엔드 감독 · 창 · 업데이터에 Chat 의 웹 탭(D188 — 넷째 몫, `browser/`)을 맡는다(D145). 화면 코드는 웹과 한 벌이다.
//
// 창은 백엔드가 내주는 `http://127.0.0.1:<포트>/` 를 연다. 화면과 API 가 같은 출처여야 상대 경로 요청 · WebSocket · 쓰기
// 가드가 그대로 돈다. 포트는 정체성마다 고정이고, 막혔을 때만 사다리의 대체 포트로 옮겨 userData 에 저장한다(D146) — 출처가 바뀌면
// localStorage(탭 · 작업 폴더 · 권한 선택)가 전부 빈다.
//
// 수명(D146): 셸 하나에 창 하나 · 백엔드 하나다(둘째 실행은 첫 창을 앞으로). 창을 닫으면 도는 일을 세어 물은 뒤 백엔드도 끝낸다
// (마스터 플랜 4-4) — 서버 run 은 멈추고(나중에 재개된다) 터미널은 닫힌다. 백엔드의 정상 종료는 한 번만 시작하고 끝날 때까지 창을
// 숨긴 채 기다린다. Windows 로그오프 · 종료에서는 Electron 이 셸을 곧바로 끝내므로 백엔드도 Job 으로 같이 끝나고, 도는 run 은 다음
// 기동의 복구가 닫는다. macOS(D832)의 창 닫기는 창을 숨기기만 하고(`desktop/mac/menu.js`), 끝내기(Cmd+Q)가 같은 물음과 같은 정상 종료를 지난다.
//
// 업데이트(D148): 화면은 preload 브리지(`preload.js`)로 업데이터의 상태를 읽고 확인 · 다운로드 · 설치를 요청한다. 설치는 두 단계다 —
// 도는 일을 묻고 멈추는 단계(시간을 넘기면 취소)와 백엔드를 끝내고 설치 프로그램에 넘기는 단계. 백엔드가 못 뜨면 오류 창에서 셸만으로
// 업데이트를 확인한다.
//
// 웹 탭(D188 · D189): Chat 탭 위 탭 줄의 웹 칸은 셸의 WebContentsView 이고 전용 프로필(`layout.browserProfile`)을 쓴다. 이 파일은 그것을
// 붙이기만 한다 — 브리지의 `browser:*` 는 업데이터와 같은 문(`isAppSender`)을 지나고, 앱 문서가 바뀌면 뷰를 숨기고, 끝낼 때(창 닫기 ·
// 업데이트 설치의 두 번째 단계 앞) 탭 파일과 쿠키를 디스크에 적는다. 앱 창의 처리기 · 허락 목록 · 이동 잠금은 그대로이고, 앱 문서가 연 새
// 창 · 앱 문서를 떠나는 링크는 시스템 브라우저가 아니라 웹 탭으로 연다(D193). 웹 내용의 UA 는 Chrome 의 것이고 앱 창은 제 UA 를 그대로
// 쓴다(D214).
//
// 저장하지 않은 작업(D492): 화면의 등록부(`lib/dirtyState.js`)가 "지금 닫으면 잃는 것" 을 알고, 셸은 창 닫기 · 끝내기 · 새로고침 · 업데이트 설치 앞에서
// 그것을 묻고 Save / Discard / Cancel 로 사람에게 되묻는다(`unsaved.js` · 판단은 `unsaved-core.js`). 도는 일을 묻는 확인보다 먼저다 - 되돌릴 수 있는 쪽부터.
// 화면은 잃을 것이 있는 동안 beforeunload 로 떠남을 막으므로 `will-prevent-unload` 처리기가 없으면 닫기 · 설치가 말없이 멈춘다.
//
// 창의 Google 로그인(D506): 앱 문서의 Google 단추는 창 안에서 Supabase 로 가지 않는다 — 브리지의 `signin:openBrowser` 로 로그인 주소를 넘기면 `signin.js` 가
// 보낸 쪽(앱 문서)과 주소의 모양을 보고 시스템 브라우저로 연다. 결과(세션)는 백엔드가 그 창에 넘긴다. 셸이 시스템 브라우저를 여는 길은 웹 탭 메뉴와 이것 둘이다.
// Settings › Plan 의 Nabla 계정 로그인(D664)은 따로 `plan:openSignIn`(`plan-signin.js`)이다 - 인증 출처는 Nabla 계정 프로젝트(`/api/plan/account`)이고 콜백은 `/api/plan/callback` 이다.
//
// 채팅 엔진(D659): 엔진은 백엔드가 감독하고(관리 모드 — 셸은 엔진 층의 경로와 판의 엔진 포트만 넘긴다, `env.js` 의 `engineEnv`) Chat 은 앱 문서 안의
// 네이티브 런타임이 백엔드의 `/api/runtime` 로 닿는다(D685 M3 - 엔진 출처의 프레임이 없다). 셸은 감독이 데이터 뿌리에 쓰는 `engine.json` 에서 엔진의
// 출처 · PID · 시작 시각만 읽어(`engine.js`) 웹 칸 판정(엔진 출처는 앱 출처처럼 열지 않는다)에 쓰고, 업데이트 설치 앞에서 엔진의 PID 가 사라지기를
// 조금 더 기다린다. 그 상한을 넘겨도 살아 있는 엔진만, 감독이 띄운 그 프로세스인지(층의 node · 시작 시각) 확인하고 끝낸다(`engine-end.js`, B08). 판 정보(`desktop:info`)는
// 이 앱이 싣는 엔진 층의 판을 같이 준다. preload 는 주 프레임에만 실리고 `isAppSender` 가 최상위 앱 문서를 요구한다.
//
// 작은 창(D841): 사람이 Settings › Shortcuts 에서 키를 고르면 어느 앱에서나 그 키로 Chat 하나짜리 창을 부른다(`quick-window.js`). 같은 앱 문서(`/?window=quick`)를
// 제 preload(`quick-preload.js`)로 열고, 앱 창과 같은 문(`guardAppWindow`)을 지난다. 앱 창이 닫히면 같이 끝난다.
const { app, BrowserWindow, Menu, dialog, globalShortcut, ipcMain, powerSaveBlocker, screen, session, shell } = require('electron')
const fs = require('node:fs')
const path = require('node:path')

const { createAgentSignInBridge } = require('./agent-signin')
const { createAppSignInBridge } = require('./app-signin')
const { createBillingLinkBridge } = require('./billing-link')
const { endProcess, getJson, startBackend } = require('./backend')
const { connectCloseWaiter, hasCloseFlag, waitForClose } = require('./close-for-install')
const { finishInstall, unfinished } = require('./finish')
const { webUserAgent } = require('./browser/policy')
const { createBrowserTabs } = require('./browser/tabs')
const { createEngineState, layerVersion, pidsGone } = require('./engine')
const { endEngine } = require('./engine-end')
const { engineEnv, flavorEnv, labsEnv, logsEnv } = require('./env')
const { keyAction, nextZoom } = require('./keys')
const { createKeepAwakeBridge } = require('./keep-awake')
const { appUserModelId, browserProfile, codeLayout, dataRoot, engineHome, identity, labsHome, logsFolder, ownerOnly, shellHome, useTestRoot } = require('./layout')
const { createLogger } = require('./log')
const { guardAppNavigation } = require('./navigation')
const { createPairLinkBridge, registerScheme } = require('./pair-link')
const { permitted } = require('./permissions')
const { createPlanSignInBridge } = require('./plan-signin')
const ports = require('./port')
const { createQuickWindow } = require('./quick-window')
const { createSignInBridge } = require('./signin')
const { splashPage } = require('./splash')
const { createUnsaved } = require('./unsaved')
const { createRestChoice, installUpdate, seenList } = require('./update-core')
const { createUpdater } = require('./updater')
const { createUpgradeLinkBridge } = require('./upgrade-link')
const { TITLEBAR_THEME, createWindowThemeBridge, windowTitlebarOptions } = require('./window-theme')

const id = identity(app)
// 창 · 작업 표시줄 단추 · 알림의 이름을 설치 프로그램이 바로가기에 적은 appId 와 맞춘다(D665, `layout.appUserModelId`). 창이 뜨기 전, 단일 인스턴스
// 락보다 먼저 건다. 개발 실행은 null 이라 건드리지 않는다.
const aumid = appUserModelId(id)
if (aumid) app.setAppUserModelId(aumid)
const code = codeLayout(app)
// 격리 인수 실행의 손잡이(D659) — 시험 스위치가 있고 NABLA_DESKTOP_TEST_ROOT 가 절대 경로일 때만 userData 와 데이터 뿌리 · 웹 탭 프로필 · 엔진 홈을
// 스크래치 뿌리 아래로 옮긴다(`layout.useTestRoot`, env 로만 듣는다 — 설치 프로그램이 띄운 새 판에는 없다). 그 밖에는 개발 실행만 userData
// (localStorage)를 따로 둔다 — 설치본과 섞이지 않게. 단일 인스턴스 락의 열쇠도 userData 라 그 전에 정한다.
const scratch = useTestRoot(code, id)
const MAC = process.platform === 'darwin'
const { closeToDock, menuTemplate } = MAC ? require('../mac/menu') : {}      // 맥 앱에만 싣는 파일들이다(`scripts/mac/builder-config.cjs`)
const { releasePage } = MAC ? require('../mac/updates') : {}
// macOS 의 폴더들은 본인만 읽게 만들어 둔다(700, `layout.ownerOnly`) - 단일 인스턴스 락도 userData 안에 생긴다
const unlocked = MAC ? ownerOnly(id) : []
if (scratch) app.setPath('userData', scratch.userData)
else if (MAC) app.setPath('userData', shellHome(id))
else if (!app.isPackaged) app.setPath('userData', path.join(app.getPath('appData'), id.dataFolder))
// 웹 내용(탭 · 탭이 연 팝업과 새 칸)은 Chrome 으로 읽혀야 로그인이 된다(D214). 세션 단위 UA 는 Chromium 이 만드는 창(팝업 · 새 칸)에 닿지
// 않아(43.7.7 · 43.10.1 실측) 앱 전체의 기본값을 ready 전에 여기서 바꾼다. 앱 창은 백엔드가 UA 를 세션 이름표로 쓰므로 `boot()` 에서 제 UA 를 돌려받는다.
const APP_USER_AGENT = app.userAgentFallback
app.userAgentFallback = webUserAgent(APP_USER_AGENT)
// 화면 코드의 컴파일 결과를 다음에 열 때 다시 쓴다(D783). Chromium 150 의 배경 스크립트 처리는 모듈 파일의 저장된 결과를 못 본 채 8.6 MB 를 창마다 다시 읽는다
// (43.7.7 실측 - 창 하나에 약 0.3초, 43.10.1 도 같은 Chromium 이다). 그 처리만 끄면 모듈도 저장된 결과로 뜬다. 스위치는 ready 전에만 듣는다. 저장하는 때는 `createWindow` 의 `v8CacheOptions` 다.
app.commandLine.appendSwitch('enable-features', 'BackgroundResourceFetch:background-script-response-processor/false')
const root = dataRoot(id)
const logs = MAC ? logsFolder(id) : path.join(root, 'logs')
// 채팅 엔진(D659) — 셸은 감독이 데이터 뿌리에 쓰는 `engine.json` 에서 엔진의 출처 · PID 만 읽는다(`engine.js`). 엔진을 띄우고 끄는 것은 백엔드다.
const engine = createEngineState({ root })
const TEST_MOCK_FILE = path.join(app.getPath('userData'), 'test-mock.json')
const KEEP_AWAKE_FILE = path.join(app.getPath('userData'), 'keep-awake.json')
const QUICK_WINDOW_FILE = path.join(app.getPath('userData'), 'quick-window.json')
// 시험 정체성에서만 — 설치본을 mock 백엔드로 띄우는 손잡이(창 닫기 · run 정지 · 업데이트 관측용). 릴리스판에는 스위치 자원이 없다.
// env 가 없으면 userData 에 적어 둔 선택을 읽는다 — 업데이트 설치 프로그램이 띄운 새 판은 env 를 물려받지 않는다(D148).
const testMock = code.testSwitch && readTestMock()
// 뜨는 중에 끝내면 이만큼만 기다려 막 뜬 백엔드도 정상 종료로 끝낸다 — 넘으면 기다리지 않는다(Job 이 거둔다).
const LAUNCH_WAIT_ON_QUIT_MS = 10_000

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

let log = null
let mainWindow = null
let backend = null
let backendHealth = null      // 준비 확인 때 받은 `/health` — 브리지가 백엔드의 판을 여기서 읽는다
let launching = null          // 뜨는 중인 백엔드(launchBackend 의 약속)
let startingBackend = null    // 스폰 직후 준비 확인(`/health`) 중인 자식 — 창 생성 실패 · 기동 중 종료에서 곧바로 회수한다
let cacheCleared = null       // 판이 바뀐 첫 실행의 캐시 비우기(clearCacheOnNewVersion 의 약속) — 앱 문서는 그 뒤에 싣는다
let appOrigin = null
let updater = null
let pairLink = null           // 페어링 링크(`pair-link.js`, D725)
let unsaved = null            // 저장하지 않은 작업 보호(`unsaved.js`, D492) — 창 닫기 · 끝내기 · 새로고침 · 업데이트 설치 앞에서 화면에 묻는다
let browser = null            // 웹 탭(`browser/tabs.js`) — 락을 잡은 셸만 만든다
let quick = null              // 작은 창(`quick-window.js`, D841) — 고른 단축키가 있을 때만 창을 만든다
let keepAwake = null          // 설치본의 절전 방지(WP49) — Running · Waiting 이 하나라도 있을 때 시스템 절전만 막는다
let quitConfirmed = false     // 도는 일을 물었고(또는 없었고) 끝내기로 했다 — 창 닫기와 before-quit 이 다시 묻지 않는다
let updating = false          // 업데이트 설치가 되돌리지 않는 단계에 들어섰다 — 재실행은 설치 프로그램이 띄운다
let asking = null             // 묻는 창이 떠 있다 - 그 답의 약속이고, 참이면 앱이 끝난다
let shutdown = null           // 백엔드 정상 종료 — 한 번만 시작하고 before-quit 와 업데이터가 같은 약속을 기다린다
let shutdownDone = false
let relaunchArmed = false
let quitTentative = false     // 끝내기를 골랐지만 마지막 셈이 아직이다(run 을 멈추는 중) — 새 일이 보이면 거둘 수 있다
let relaunchWanted = false    // 그 사이에 다시 실행했다 — 끝내기가 정해질 때 relaunch 를 건다
let installRestChoice = null  // 설치 프로그램의 닫기 요청으로 대화가 쉬기를 기다리는 동안의 선택(창을 닫으면 바로 간다)

function readTestMock() {
  const env = process.env.NABLA_DESKTOP_TEST_MOCK
  if (env === '1') return { delay: String(Number(process.env.NABLA_DESKTOP_TEST_MOCK_DELAY) || 20), from: 'env' }
  if (env === '0') return null
  try {
    const saved = JSON.parse(fs.readFileSync(TEST_MOCK_FILE, 'utf8'))
    if (saved && saved.mock === true) return { delay: String(Number(saved.delay) || 20), from: 'file' }
  } catch {
    // 적어 둔 선택이 없다
  }
  return null
}

// env 로 고른 손잡이를 userData 에 적는다(`=0` 이면 지운다) — 락을 잡은 셸만 쓴다
function persistTestMock() {
  if (!code.testSwitch) return
  const env = process.env.NABLA_DESKTOP_TEST_MOCK
  try {
    if (env === '1') {
      fs.mkdirSync(path.dirname(TEST_MOCK_FILE), { recursive: true })
      fs.writeFileSync(TEST_MOCK_FILE, JSON.stringify({ mock: true, delay: Number(testMock.delay) }) + '\n')
    } else if (env === '0') {
      fs.rmSync(TEST_MOCK_FILE, { force: true })
    }
  } catch (err) {
    log.warn('could not save the test mock choice', String(err && err.message))
  }
}

// 설치본의 선택은 출처(백엔드 포트)가 바뀌어도 남는다. 같은 파일의 다른 칸은 보존하고 임시 파일을 바꿔 끼워 쓴다.
function readKeepAwakeSettings() {
  try {
    const saved = JSON.parse(fs.readFileSync(KEEP_AWAKE_FILE, 'utf8'))
    return saved && typeof saved === 'object' && !Array.isArray(saved) ? saved : {}
  } catch (err) {
    if (err.code !== 'ENOENT') log.warn('could not read the keep-awake setting; using the default', String(err && err.message))
    return {}
  }
}

function writeKeepAwakeEnabled(enabled) {
  const next = { ...readKeepAwakeSettings(), enabled }
  const temporary = `${KEEP_AWAKE_FILE}.tmp`
  fs.mkdirSync(path.dirname(KEEP_AWAKE_FILE), { recursive: true })
  try {
    fs.writeFileSync(temporary, JSON.stringify(next) + '\n', 'utf8')
    fs.renameSync(temporary, KEEP_AWAKE_FILE)
  } finally {
    fs.rmSync(temporary, { force: true })
  }
}

// 이 창이 머물러도 되는 주소는 앱 문서 하나(`/` — 쿼리 · 해시만 다른 것 포함)뿐이다. 화면에는 라우터가 없고 백엔드는 `/` 와
// 자산 밖의 경로에 404 를 낸다. 같은 출처라도 다른 경로로 가면 뒤로 가기 없는 창이 404 에 갇힌다(답 속 상대 링크 등).
function isAppDocument(url) {
  try {
    const u = new URL(url)
    return appOrigin !== null && u.origin === appOrigin && u.pathname === '/'
  } catch {
    return false
  }
}

// 앱 문서의 링크 · 새 창은 시스템 브라우저가 아니라 Chat 의 웹 탭으로 연다(D193 — 예전에는 기본 브라우저로 보냈다, D148). 판정(앱 출처 ·
// http(s) 밖 주소는 어디로도 열지 않는다)은 웹 탭 모듈의 policy 가 한다. 셸이 시스템 브라우저를 여는 길은 둘이다(D506): 웹 탭 도구 줄
// 메뉴의 Open in system browser 와 창의 Google 로그인(`signin.js`).
function openInTab(url) {
  if (browser) browser.openFromApp(url)
}

function plural(n, word, many = `${word}s`) {
  return `${n} ${n === 1 ? word : many}`
}

function windowAlive() {
  return mainWindow !== null && !mainWindow.isDestroyed()
}

// 확인 창의 부모 - macOS 의 확인 창은 부모 창에 붙어, 닫아 숨긴 창에 띄우면 보이지 않는 채로 답을 기다린다. 먼저 보인다
function dialogParent() {
  if (!windowAlive()) return undefined
  if (MAC && !mainWindow.isVisible()) mainWindow.show()
  return mainWindow
}

// 로그인 완료와 둘째 실행이 같은 창을 앞으로 가져온다. 운영체제가 포커스를 넘기지 않으면 작업 표시줄로 알린다.
function focusMainWindow() {
  if (quitConfirmed || updating || !windowAlive()) return
  const win = mainWindow
  if (win.isMinimized()) win.restore()
  win.show()
  if (MAC) app.focus({ steal: true })      // 브라우저에서 로그인을 마치거나 링크를 누른 사람이 보려는 것은 이 창이다 - macOS 는 다른 앱의 앞으로 스스로 나오지 않는다
  try { win.focus() } catch {
    // 포커스 요청 자체가 실패해도 아래에서 창 상태를 확인한다.
  }
  if (!win.isDestroyed() && !win.isFocused()) win.flashFrame(true)
}

// IPC 를 보낸 쪽이 이 창의 앱 문서(최상위 프레임)인가 — 업데이터의 요청은 그때만 받는다(D148)
function isAppSender(event) {
  const frame = event && event.senderFrame
  return Boolean(windowAlive() && event.sender === mainWindow.webContents && frame && frame.parent === null && isAppDocument(frame.url))
}

function sendToWindow(channel, payload) {
  if (windowAlive() && !mainWindow.webContents.isDestroyed()) mainWindow.webContents.send(channel, payload)
}

function showStatus(text) {
  if (windowAlive()) mainWindow.loadURL(splashPage(text)).catch(() => {})
}

// 작업 표시줄의 진행 막대 — 받는 동안만
function showProgress(status) {
  if (!windowAlive()) return
  mainWindow.setProgressBar(status.status === 'downloading' ? Math.max(0.01, (status.progress || 0) / 100) : -1)
}

async function openLogs() {
  const problem = await shell.openPath(logs)
  if (problem) log.warn('could not open the logs folder', problem)
}

// 끝내도 되는가. 먼저 화면의 저장하지 않은 작업을 묻고(D492 - 되돌릴 수 있는 쪽부터), 그다음에 도는 일을 묻는다. 뒤에서 취소하면 아무것도 버려지지 않는다 -
// Discard 의 정리(`finish`)는 두 물음이 다 끝난 뒤 되돌릴 수 없는 단계 앞에서만 부른다.
async function confirmQuit(reason = 'quit') {
  let verdict
  try {
    verdict = await unsaved.check(reason)
  } catch (err) {
    // 코어가 예외를 삼키지 못한 드문 경우 - 끝내기가 영영 멈추는 쪽이 더 나쁘다(화면이 답하지 않을 때와 같은 결). 도는 일의 확인은 그대로 거친다.
    log.error('the unsaved-work question failed; asking about running work only', err)
    verdict = { proceed: true, finish: async () => {} }
  }
  if (!verdict.proceed) return false
  return confirmRunning(verdict)
}

// 끝내기 앞의 셈 — 모두 실패하면 `{failed: true}`(백엔드가 답하지 않는다). 모르는 쪽은 "아무것도 돌지 않는다" 로 읽지 않는다.
async function countForQuit(running) {
  const list = (v) => (Array.isArray(v) ? v : [])
  try {
    const work = await running.busyWork()
    const unchecked = Number.isInteger(work.engineUnchecked) && work.engineUnchecked > 0 ? work.engineUnchecked : 0
    return { ...work, serverRuns: list(work.serverRuns), terminalIds: list(work.terminalIds), engineTurns: list(work.engineTurns),
      enginePauses: list(work.enginePauses), engineUnchecked: unchecked, unknown: list(work.unknown) }
  } catch (err) {
    log.warn('could not count running work before quitting', String(err && err.message))
    return { failed: true, serverRuns: [], cliRuns: 0, terminals: 0, terminalIds: [], engineTurns: [], enginePauses: [], engineUnchecked: 0,
      unknown: ['runs', 'terminals', 'engine'] }
  }
}

// 사람이 본 목록(`seen`)이 지금 센 일을 다 덮는가 — 본 적이 없으면 아무것도 돌지 않고 모르는 쪽도 없을 때만 참이다. 모르는 쪽은 본 목록도 그쪽을 몰랐을 때만 덮인다.
// 엔진이 확인하지 못한 차례(`engineUnchecked` — 엔진 화면에서 직접 연 대화 등, D659 7)는 본 목록이 그만큼 이상을 말했거나 엔진을 통째로 몰랐을 때만 덮인다.
// 다시 띄우면 스스로 이어지는 대화(`enginePauses`, D903)도 끝내기에는 도는 일이다 - 앱을 다시 열 때까지 쉰다.
function quitCovers(work, seen) {
  const chats = (count) => [...(count.engineTurns || []), ...(count.enginePauses || [])]
  if (!seen) return !work.serverRuns.length && !work.terminalIds.length && !chats(work).length && !work.engineUnchecked && !work.unknown.length
  const has = (list, id) => (list || []).includes(id)
  return work.unknown.every((part) => has(seen.unknown, part)) && work.serverRuns.every((id) => has(seen.serverRuns, id)) &&
    work.terminalIds.every((id) => has(seen.terminalIds, id)) && chats(work).every((key) => has(chats(seen), key)) &&
    (!work.engineUnchecked || work.engineUnchecked <= (seen.engineUnchecked || 0) || has(seen.unknown, 'engine'))
}

const UNKNOWN_PART = { runs: 'runs', terminals: 'terminals', engine: 'the chat engine' }

// 끝내기 물음 하나 — 끝내도 되면 true. `alreadyStopped` 는 이 끝내기에서 사람이 고른 뒤 이미 멈춘 서버 run 의 수다 - 그 뒤 새 일이 보여 다시 묻는 물음은
// 그 run 이 이미 멈췄다고 말한다(취소해도 그 run 은 `stopped` 로 남는다 - 감사 67 재검토 P3)
async function askQuit(work, { alreadyStopped = 0 } = {}) {
  const cut = (work.engineTurns || []).length
  const paused = (work.enginePauses || []).length
  const parts = []
  if (work.serverRuns.length) parts.push(`${plural(work.serverRuns.length, 'run')} in progress`)
  if (work.terminalIds.length) parts.push(`${plural(work.terminalIds.length, 'terminal')} open`)
  if (cut || paused) parts.push(`${plural(cut + paused, 'chat reply', 'chat replies')} in progress`)
  const effects = []
  if (work.serverRuns.length) effects.push('stops the runs (you can resume them later)')
  if (work.terminalIds.length) effects.push('closes the terminals')
  if (cut) effects.push(paused ? `interrupts ${plural(cut, 'chat reply', 'chat replies')}` : 'interrupts the chat replies')
  if (paused) effects.push(`pauses ${cut ? 'the other chats' : 'the chat replies'} until you open Nabla again`)
  const lines = []
  if (parts.length) lines.push(`${parts.join(' and ')}. Quitting ${effects.join(' and ')}.`)
  if (work.unknown.length) {
    const what = work.unknown.map((part) => UNKNOWN_PART[part] || part).join(' and ')
    lines.push(`Nabla could not check ${what}, so work there may still be running and quitting would interrupt it.`)
  }
  if (work.engineUnchecked && !work.unknown.includes('engine')) {
    // 왜 묻는가를 말한다 - 계약 6a 에 모든 스레드의 도는 차례를 묻는 길이 없어 Chat 을 쓴 세션은 끝낼 때마다 한 번 묻는다(D659 7)
    lines.push(`Nabla cannot check ${plural(work.engineUnchecked, 'chat conversation')} in the chat engine, such as one started in the Chat tab. ` +
      `The chat engine cannot yet tell Nabla whether ${work.engineUnchecked === 1 ? 'it has' : 'they have'} finished, ` +
      'so a reply may still be in progress there and quitting would interrupt it.')
  }
  if (work.cliRuns) lines.push(`${plural(work.cliRuns, 'run')} started from the CLI will keep running.`)
  if (alreadyStopped) {
    lines.push(`${alreadyStopped === 1 ? 'The run you chose to stop was' : `The ${alreadyStopped} runs you chose to stop were`} already stopped, ` +
      `even if you cancel. You can resume ${alreadyStopped === 1 ? 'it' : 'them'} later.`)
  }
  // 최소화된 창 위의 확인 창은 보이지 않아 묻는 채로 걸린다
  if (windowAlive()) {
    if (mainWindow.isMinimized()) mainWindow.restore()
    mainWindow.show()
  }
  const known = parts.length > 0
  const { response } = await dialog.showMessageBox(dialogParent(), {
    type: 'warning',
    buttons: [known ? 'Stop and quit' : 'Quit anyway', 'Cancel'],
    defaultId: 1,
    cancelId: 1,
    noLink: true,
    message: known ? 'Nabla is still working' : 'Nabla could not check what is running',
    detail: lines.join(' '),
  })
  return response === 0
}

// 도는 일이 있으면 묻는다. 끝내도 되면 true. 서버 run 은 여기서 멈추고(`stopped` — 다음에 재개된다), 터미널은 백엔드가 끝나며 닫히고, 채팅 엔진의
// 차례(D659)는 백엔드가 끝나며 감독이 엔진을 끝내 끊긴다. 셈이 답하지 않으면(일부든 전부든) 아무것도 돌지 않는다고 보지 않고 그 사실을 말하며 묻는다.
// 엔진이 확인하지 못한 차례(Chat 탭에서 직접 연 대화)가 있다고 하면 그것도 말하며 묻는다 — 계약에 그 상태를 묻는 길이 생기기 전까지(포크의 후속 일).
// 사람이 고른 뒤 한 번 더 센다 — 묻는 사이에 새로 시작된 일(엔진의 새 차례가 흔하다)이 본 목록 밖이면 그 목록으로 다시 묻는다.
// 마지막 셈은 run 을 멈춘 뒤(최대 15초), Discard 의 정리(`verdict.finish`) 바로 앞이다. 그 사이에 시작된 일이 본 목록 밖이면 끝내는 중을 거두고(창을 다시 보인다)
// 그 목록으로 다시 묻는다. 그때 앞에서 멈춘 서버 run 은 `stopped` 라 다음에 재개된다. 정리는 마지막 셈이 목록을 덮은 뒤에만 부르므로, 어느 물음에서 취소해도
// 저장하지 않은 작업은 버려지지 않는다(D492 5). 남는 틈은 셈 자체와 정리(DISCARD_WAIT_MS, 최대 2초)와 백엔드가 멈추는 동안이다(D659 7).
// `verdict` 는 저장하지 않은 작업의 답(confirmQuit) - 없으면 정리할 것이 없다.
async function confirmRunning(verdict = null) {
  const running = backend            // 묻는 사이 업데이트 설치가 끝내기를 시작해도 이 백엔드에 묻고 멈춘다
  const finish = async () => { if (verdict && typeof verdict.finish === 'function') await verdict.finish() }
  // 끝난 백엔드에는 끊길 일이 없다 — run · 터미널 · 그 Job 안의 채팅 엔진이 함께 끝났다(D117 · D659)
  if (!running || !running.isAlive()) {
    await finish()
    return true
  }
  try {
    let seen = null
    let stopped = false              // 본 목록의 서버 run 을 멈췄다(끝내는 중이다)
    const stoppedRuns = new Set()    // 이 끝내기에서 이미 멈춘 서버 run - 다시 묻는 물음이 말한다
    for (;;) {
      const work = await countForQuit(running)
      if (!quitCovers(work, seen)) {
        if (quitConfirmed) {
          quitConfirmed = false      // 끝내는 중을 거둔다 - 묻는 창이 창을 다시 보인다
          quitTentative = false
          // 그 사이의 재실행은 앱을 보려던 것이다 - 다시 묻는 창이 그것을 보인다. relaunch 는 끝내기가 정해질 때만 건다(Electron 은 relaunch 를 거두지 못한다)
          relaunchWanted = false
          log.info('work started while quitting; asking again', work)
        }
        if (!(await askQuit(work, { alreadyStopped: stoppedRuns.size }))) return false
        log.info('quit confirmed while busy', work)
        seen = work
        stopped = false
        continue
      }
      if (seen && !stopped) {
        // 고른 목록이 지금 도는 일을 덮는 순간부터 끝내는 중이다 — 창은 바로 숨기고, run 을 멈추는 동안의 재실행은 끝내기가 정해지면 relaunch 로 받는다
        quitConfirmed = true
        quitTentative = true
        hideWindow()
        stopped = true
        if (work.serverRuns.length) {
          // 멈췄다고 말하는 것은 멈춤이 확인된 run 뿐이다 — stopRuns 가 false 면(시간 안에 목록에서 빠지지 않았다) 다시 묻는 물음이 그 run 을 도는 일로 보인다(R6-C 10)
          if (await running.stopRuns(work.serverRuns)) for (const id of work.serverRuns) stoppedRuns.add(id)
          continue                  // 멈추는 동안에 시작된 일 - 정리와 끝내기 바로 앞에서 다시 센다(멈출 run 이 없으면 기다림도 없다)
        }
      }
      break
    }
    await finish()
    if (relaunchWanted && !relaunchArmed) {
      log.info('relaunch armed: launched again while quitting')
      relaunch()
    }
    return true
  } finally {
    quitTentative = false
    relaunchWanted = false
  }
}

function relaunch() {
  relaunchArmed = true
  app.relaunch({ args: pairLink.relaunchArgs(process.argv.slice(1)) })
}

function requestQuit(reason = 'quit') {
  if (installRestChoice) {
    installRestChoice.choose('now')
    return
  }
  if (asking || quitConfirmed) return
  // 업데이트가 도는 run 을 멈추는 동안(최대 15초)의 창 닫기는 받지 않는다 — 설치가 곧 끝내거나, 취소되면 창이 그대로 남는다
  if (updater && updater.isInstalling()) {
    log.info('quit ignored while an update is being installed')
    return
  }
  asking = confirmQuit(reason)
    .then((ok) => {
      if (!ok) return false
      quitConfirmed = true
      app.quit()
      return true
    })
    .finally(() => { asking = null })
}

// 백엔드 정상 종료(수명 신호)를 한 번만 시작한다. `backend` 는 멈춘 **뒤에** 비운다 — 먼저 비우면 멈추는 동안의 두 번째 끝내기가
// "백엔드 없음" 으로 읽고 곧바로 나가, 정상 종료 중인 serve 를 Job 이 죽였다(S15 검토). 끝난 정보를 돌려준다(시간 안에 안 끝났으면 null).
// `immediate` 가 참이면(창 생성 실패 등) 준비 확인 완료를 기다리지 않고 스폰된 자식(`startingBackend`)을 곧바로 회수한다.
function shutdownBackend({ graceMs, kill = true, immediate = false } = {}) {
  if (!shutdown) {
    if (keepAwake) keepAwake.reset()
    const pendingLaunch = launching
    if (pendingLaunch) pendingLaunch.catch(() => null)
    shutdown = (async () => {
      let running = backend || (immediate ? startingBackend : null)
      if (!running && pendingLaunch) {
        const launched = await Promise.race([pendingLaunch.catch(() => null), delay(LAUNCH_WAIT_ON_QUIT_MS).then(() => null)])
        running = (launched && launched.backend) || backend || startingBackend
      }
      if (!running) return { none: true }
      const exited = await running.stop({ graceMs, kill })
      log.info('backend stopped', exited)
      return exited
    })()
      .catch((err) => {
        log.error('backend stop failed', err)
        return null
      })
      .finally(() => {
        backend = null
        startingBackend = null
        shutdownDone = true
      })
  }
  return shutdown
}

function hideWindow() {
  if (quick) quick.hide()
  if (windowAlive()) mainWindow.hide()
}

// 백엔드가 떠 있고 끝내는 중이 아니다 — 끝났거나 끝내기로 했으면 화면에 남은 예전 신호로 절전을 막지 않고, 작은 창도 부르지 않는다
function backendWorking() {
  return Boolean(backend && backend.isAlive() && !quitConfirmed && !updating && !shutdown)
}

// 두 단계 설치(D148)가 쓰는 셸의 손 — 코어가 순서를 정한다. 설치를 시작한 순간의 백엔드와 채팅 엔진의 신원(PID 와 시작 시각, D659)을 잡아 둔다 —
// 백엔드가 멈추며 감독이 engine.json 을 지워도 그 엔진이 사라질 때까지 본다.
function installDeps() {
  const target = backend
  const engineWas = engine.identity()
  const enginePid = engineWas ? engineWas.pid : null
  return {
    backendAlive: () => Boolean(target && target.isAlive()),
    busyWork: () => target.busyWork(),
    stopRuns: (ids, waitMs) => target.stopRuns(ids, waitMs),
    restStart: (seconds) => target.restStart(seconds),
    restStatus: () => target.restStatus(),
    restCancel: () => target.restCancel(),
    // 사람이 멈출 일을 확인한 뒤, 무엇이든 멈추기 전에 — 화면에 저장하지 않은 작업이 있으면 Save / Discard / Cancel 로 묻는다(D492).
    // 취소하면 설치는 미뤄지고 받아 둔 판은 그대로다. 상태 창(기동 실패)에는 앱 문서가 없어 묻지 않는다.
    confirmUnsaved: () => unsaved.check('update'),
    // 되돌리지 않는 단계 바로 앞 — 웹 탭의 탭 파일과 쿠키를 디스크에 적는다(D188 4 — 짧은 상한, 값을 읽지 않는다)
    flushState: () => (browser ? browser.flush() : Promise.resolve()),
    beginQuit: () => {
      quitConfirmed = true
      updating = true
      if (keepAwake) keepAwake.dispose()
      hideWindow()
    },
    stopBackend: (graceMs) => shutdownBackend({ graceMs, kill: false }),
    killTree: () => (target ? target.killTree() : Promise.resolve(null)),
    portFree: () => (target ? ports.isPortFree(target.port) : Promise.resolve(true)),
    // 채팅 엔진(D659)은 백엔드의 Job 이 같이 거둔다 — 설치 프로그램에 넘기기 전에 잡아 둔 PID 와 지금 engine.json 의 PID 가 다 사라졌는지 본다.
    // 엔진 층의 node.exe · node-pty 의 DLL 을 쥔 채면 설치 프로그램이 그 파일을 바꾸지 못한다 — 코어가 상한까지 기다린다.
    engineGone: () => pidsGone([enginePid, engine.pid()]),
    // 그 상한을 넘겨도 살아 있으면 코어가 부른다(B08) — 같은 두 엔진 가운데 아직 감독이 띄운 그 프로세스인 것만 끝낸다: 실행 파일이 이 설치본 엔진 층의
    // node 이고 시작 시각이 상태 파일의 값과 같아야 한다. PID 만으로는 끝내지 않는다(그 번호를 다른 프로세스가 다시 받았을 수 있다). 엔진을 싣지 않는
    // 판(층이 없다)은 끝낼 것이 없다.
    endEngine: () => endEngine({ engines: [engineWas, engine.identity()], layer: code.engine }),
  }
}

// 설치 프로그램을 띄우지 못했다 — 백엔드는 이미 멈췄고 창은 숨었다. 같은 판으로 다시 띄워 되돌린다(다음 확인이 그 판을 다시 찾는다).
function installFailed(reason) {
  log.error('the update installer did not start; restarting Nabla', reason)
  relaunch()
  app.exit(0)
}

// 앱 메뉴(D148) — 새로고침(Ctrl+R) · 닫기(Ctrl+W) · DevTools 가속기를 두지 않는다. 그 키는 터미널 TUI 에 먼저 닿아야 하고,
// 설치본에서 새로고침은 화면의 상태를 날린다. Windows · Linux 는 메뉴가 없어도 입력 칸의 편집 단축키를 Chromium 이 처리하므로 메뉴를
// 아예 두지 않는다(편집 가속기가 터미널의 Ctrl+C 를 가로챌 길도 남기지 않는다). 확대 · 축소 · 전체 화면은 셸이 키로 받는다(`keys.js`).
// macOS 의 메뉴는 `desktop/mac/menu.js` 가 짓는다.
function installAppMenu() {
  Menu.setApplicationMenu(MAC ? Menu.buildFromTemplate(menuTemplate({ appName: app.getName(), openSettings })) : null)
}

// macOS 메뉴의 Settings… - 창을 보이고 앱 문서에 내용 없이 알린다. 여는 것은 화면이다(`Cmd+,` 와 같은 함수) - 셸은 키를 흉내 내지 않는다(D189 4)
function openSettings() {
  focusMainWindow()
  if (windowAlive() && isAppDocument(mainWindow.webContents.getURL())) sendToWindow('settings:open')
}

// 창의 권한(S18) — 앱 문서의 클립보드 쓰기와 알림(D156), 마이크(D840)만 허락한다(`permissions.js`). 처리기가 없으면 Electron 은 요청을 기본으로 허락한다.
// 백엔드가 뜨기 전(appOrigin 이 null)에는 아무것도 허락하지 않는다.
function installPermissionHandlers() {
  session.defaultSession.setPermissionRequestHandler((_wc, permission, callback, details) => {
    callback(permitted(permission, details && details.requestingUrl, appOrigin, details))
  })
  session.defaultSession.setPermissionCheckHandler((_wc, permission, requestingOrigin, details) => permitted(permission, requestingOrigin, appOrigin, details))
}

// 앱 문서를 여는 창(앱 창 · 작은 창)이 함께 쓰는 것 — 이름 · 아이콘과 화면 프로세스의 격리
function appWindowOptions({ webPreferences, ...options }) {
  return {
    backgroundColor: TITLEBAR_THEME.light.bg,
    title: app.getName(),
    // 개발 실행(`npm start`)은 Electron 자신의 exe 라 창 · 작업 표시줄 아이콘이 Electron 의 것이다 — 설치 파일이 exe 에 박는 것과 같은 생성물
    // (`desktop/assets/icon.ico`, `scripts/brand/build_mark.py` 의 출력, D197)을 창에 건다. 패키징된 판은 exe 에 박힌 아이콘을 쓰고 이 폴더를 싣지 않는다.
    ...(app.isPackaged ? {} : { icon: path.join(__dirname, '..', 'assets', 'icon.ico') }),
    ...options,
    webPreferences: {
      contextIsolation: true,
      sandbox: true,
      nodeIntegration: false,
      // preload(브리지)는 주 프레임에만 싣는다 — 남의 내용을 가두는 하위 프레임에 `window.nabla` 가 생기지 않는다(Electron 의 기본값을 적어 둔다)
      nodeIntegrationInSubFrames: false,
      // 컴파일 결과를 처음 연 그 자리에서 저장한다(기본값은 두 번째로 열 때다) - 업데이트한 뒤 두 번째 창부터 바로 빠르다(D783)
      v8CacheOptions: 'bypassHeatCheck',
      ...webPreferences,
    },
  }
}

// 앱 문서를 여는 창이 함께 지나는 문 — 링크 · 새 창 · 이동 · 편집 메뉴 · 셸이 받는 키. `openLink(url)` 은 앱 문서 밖의 주소를 연다
function guardAppWindow(win, openLink) {
  // 앱 문서와 그 하위 프레임의 window.open · target=_blank 는 웹 칸으로(판정은 웹 칸 모듈 — 앱 · 엔진 출처는 열지 않는다)
  win.webContents.setWindowOpenHandler(({ url }) => {
    openLink(url)
    return { action: 'deny' }
  })
  // 이동 문(`navigation.js`) — 주 프레임은 앱 문서에 머문다(링크 · 서버 리다이렉트). 하위 프레임은 판정하지 않는다
  guardAppNavigation(win.webContents, { isAppDocument, openInTab: openLink })
  // 우클릭 — 편집할 수 있는 칸이나 선택이 있을 때만 편집 메뉴를 띄운다
  win.webContents.on('context-menu', (_event, params) => {
    const flags = params.editFlags || {}
    const items = []
    if (params.isEditable) {
      items.push(
        { role: 'cut', enabled: Boolean(flags.canCut) },
        { role: 'copy', enabled: Boolean(flags.canCopy) },
        { role: 'paste', enabled: Boolean(flags.canPaste) },
        { type: 'separator' },
        { role: 'selectAll', enabled: Boolean(flags.canSelectAll) },
      )
    } else if (params.selectionText && params.selectionText.trim()) {
      items.push({ role: 'copy', enabled: Boolean(flags.canCopy) })
    }
    if (items.length) Menu.buildFromTemplate(items).popup({ window: win })
  })
  // 셸이 받는 키 — 확대 · 축소 · 전체 화면, 개발 실행의 F12(DevTools). 나머지는 페이지로 간다(`keys.js`).
  win.webContents.on('before-input-event', (event, input) => {
    const action = keyAction(input, { dev: !app.isPackaged })
    if (!action) return
    event.preventDefault()
    if (action === 'devtools') win.webContents.toggleDevTools()
    else if (action === 'fullscreen') win.setFullScreen(!win.isFullScreen())
    else win.webContents.setZoomLevel(nextZoom(win.webContents.getZoomLevel(), action))
  })
}

function createWindow() {
  const win = new BrowserWindow(appWindowOptions({
    width: 1440,
    height: 900,
    minWidth: 960,
    minHeight: 600,
    ...windowTitlebarOptions(process.platform),
    webPreferences: {
      // 최소화한 설치본도 세션의 Running · Waiting 합성값을 계속 갱신해야 절전 방지의 시작과 해제가 늦어지지 않는다(WP49).
      backgroundThrottling: !app.isPackaged,
      preload: path.join(__dirname, 'preload.js'),
    },
  }))
  guardAppWindow(win, openInTab)
  // 앱 문서가 바뀌거나(상태 줄 · 다시 띄운 앱) 무너지면 웹 칸의 뷰를 모두 숨긴다 — 뷰의 자리는 앱 문서가 정한다(D188 2)
  win.webContents.on('did-start-navigation', (details) => {
    if (browser && details.isMainFrame && !details.isSameDocument) browser.hideAll()
  })
  win.webContents.on('render-process-gone', () => {
    if (browser) browser.hideAll()
    if (keepAwake) keepAwake.reset()
  })
  win.webContents.on('destroyed', () => { if (keepAwake) keepAwake.reset() })
  win.on('closed', () => {
    if (keepAwake) keepAwake.reset()
    // 작은 창은 앱 창 없이 남지 않는다 — 남으면 창이 하나도 없어야 오는 `window-all-closed` 가 오지 않는다
    if (quick) quick.destroy()
  })
  win.on('focus', () => win.flashFrame(false))
  win.on('close', (event) => {
    if (quitConfirmed) return
    event.preventDefault()
    if (MAC) closeToDock(win)
    else requestQuit('close')
  })
  // 화면은 저장하지 않은 작업이 있는 동안 beforeunload 로 떠남을 막는다(D492). 끝내기 · 업데이트로 이미 떠나기로 했거나 허락한 새로고침이면 보내고,
  // 그 밖의 떠남(새로고침)은 막힌 채로 두고 묻는다. 처리기가 없으면 Electron 은 말없이 취소해 닫기 · 설치가 멈춘다 - 그래서 늘 걸어 둔다.
  win.webContents.on('will-prevent-unload', (event) => unsaved.onPreventUnload(event))
  win.webContents.on('did-navigate', () => {
    unsaved.onDidNavigate()
    // 탐색이 확정돼야 이전 문서의 활동을 버린다. 시작에서 놓으면 beforeunload 의 Cancel 뒤에도 보호가 사라진다.
    if (keepAwake) keepAwake.reset()
    // 앱 문서를 다시 실었다 — 엔진 출처(D659)를 새로 읽어 둔다(웹 칸 판정이 읽어 둔 값을 쓴다)
    engine.origin({ fresh: true })
  })
  win.loadURL(splashPage())
  return win
}

// 작은 창(D841) 하나 — 앱 창과 같은 격리 · 같은 문이고 preload 만 제 것이다. 링크는 앱 창의 웹 칸에서 열리므로 이 창은 비킨다
function openQuickWindow(options) {
  const win = new BrowserWindow(appWindowOptions({ ...options, webPreferences: { preload: path.join(__dirname, 'quick-preload.js') } }))
  guardAppWindow(win, (url) => {
    quick.hide()
    openInTab(url)
    focusMainWindow()
  })
  return win
}

function rootBusyError(server) {
  const who = server && server.pid ? ` (process ${server.pid}${server.port ? `, port ${server.port}` : ''})` : ''
  return new Error(`Another Nabla backend is already using ${root}${who}. Close it and start Nabla again.`)
}

// 고정 포트(또는 저장된 대체 포트)로 띄우고, serve 의 표지에 따라 자기 옛 백엔드를 정리하거나 다른 포트로 옮긴다(D146). 대체 포트는
// 뜬 뒤에만 기억하고, 고정 포트로 돌아오면 지운다. 다음 후보는 고정 포트부터다 — 저장한 대체 포트가 막혀도 고정 포트의 출처(그
// localStorage)로 먼저 돌아간다.
async function launchBackend() {
  const portFile = path.join(app.getPath('userData'), 'backend-port.json')
  const saved = ports.readSavedPort(portFile)
  let port = saved || id.port
  const tried = []
  let cleaned = false
  // 판마다 다른 env(S19) — 릴리스판은 없음(뿌리의 설정을 따른다), 시험판 · 개발 실행은 사용량 폴링을 끄고 시험 mock 을 싣는다
  const extraEnv = flavorEnv(id.flavor, testMock)
  // 채팅 엔진의 관리 모드(D659) — 엔진 층과 판의 엔진 포트가 있을 때만 env.js 가 지은 여섯 이름(층을 믿는 값 포함 — `layout.js` 의 engineTrust)을 더한다. 백엔드가 엔진을 띄우고 지킨다.
  // 홈은 판마다의 `…\engine`(데이터 뿌리의 형제)이다
  Object.assign(extraEnv, engineEnv({ layer: code.engine, digest: code.engineDigest, home: engineHome(id), port: id.enginePort }))
  Object.assign(extraEnv, labsEnv({ home: labsHome(id), port: id.labsPort }))      // Labs 의 폴더와 포트도 판마다다(D810)
  Object.assign(extraEnv, logsEnv(logs))
  // 설치 프로그램이 마무리를 끝내지 못한 설치본만 여기서 마저 한다(D875) - 보통은 파일 하나가 있는지 볼 뿐이다
  const install = { resources: path.dirname(code.appDir), note: path.join(app.getPath('userData'), 'finish-install.json'), version: app.getVersion() }
  if (app.isPackaged && unfinished(install)) await finishInstall({ ...install, python: code.python, log })
  for (let attempt = 0; attempt < 5; attempt++) {
    if (quitConfirmed) throw new Error('Startup was cancelled.')
    tried.push(port)
    const started = startBackend({ code, root, port, log, extraEnv })
    startingBackend = started
    const shown = showEarly(started)
    try {
      const health = await started.waitReady()
      if (port === id.port) {
        if (saved) ports.clearSavedPort(portFile)
      } else if (port !== saved) {
        ports.savePort(portFile, port)
      }
      return { backend: started, health, shown }
    } catch (err) {
      if (startingBackend === started) startingBackend = null
      if (appOrigin !== null) {                            // 먼저 실은 앱 문서는 이 백엔드의 것이다 — 걷고 다시 기다린다
        appOrigin = null
        backendHealth = null
        showStatus()
      }
      if (quitConfirmed) {
        if (!err.exit) await started.killTree().catch(() => null)
        throw err
      }
      // 끝나지 않고 시간만 넘긴 백엔드는 여기서 끝낸다 — 붙잡지 않으면 기동 실패 창의 업데이트가 설치 폴더의 파이썬을 산 채로 넘긴다
      if (!err.exit) {
        log.warn('the backend did not become ready; ending it', { port })
        await started.killTree().catch(() => null)
      }
      const step = ports.onServeExit(err.mark)
      log.warn('backend start failed', { port, action: step.action, mark: err.mark || null })
      if (step.action === 'root-newer') {
        throw new Error(`Nabla ${step.rootVersion} last used this data folder (${root}); this is Nabla ${step.appVersion}. ` +
          'Update Nabla to open it.')
      }
      if (step.action === 'fail') throw err
      if (step.action === 'probe-port' || step.action === 'probe-owner') {
        const server = ports.readServerJson(root)
        const target = step.action === 'probe-port' ? step.port : (server && server.port)
        const health = target ? await getJson(target, '/health').then((r) => r.json, () => null) : null
        const holder = ports.classifyHolder({ health, server, root, python: code.python })
        if (holder === 'own' && !cleaned) {
          cleaned = true
          log.warn('ending a backend an earlier shell left behind', { pid: server.pid, port: server.port })
          if (!(await endProcess(server.pid))) throw new Error(`Could not end the earlier Nabla backend (process ${server.pid}).`)
          continue                                         // 같은 포트로 다시
        }
        if (step.action === 'probe-owner') throw rootBusyError(server)
      }
      const next = await ports.pickFallbackPort(id.port, ports.isPortFree, tried)
      if (!next) throw new Error(`No free port for the backend (tried ${tried.join(', ')}).`)
      log.warn('port unavailable; trying another port', { from: port, to: next, errno: err.mark && err.mark.errno })
      port = next
    }
  }
  throw new Error(`The backend could not start (ports tried: ${tried.join(', ')}).`)
}

// 앱 문서를 싣는다 — Electron 의 실패 글에는 주소(토큰이 실린다)가 들어 있어 까닭만 옮긴다
async function showApp(server) {
  const address = server.origin + '/#nabla-token=' + encodeURIComponent(server.accessToken())
  try {
    await mainWindow.loadURL(address)
  } catch (err) {
    throw new Error(`The app page did not load (${(err && err.code) || 'unknown'}).`)
  }
}

// 앱이 뜨는 동안 앱 문서를 먼저 싣는다(D795) — 백엔드가 포트를 쥐면 문서는 곧바로 오고, 화면이 청한 나머지는 앱이 뜬 뒤에 답을 받는다. 실었으면 참이고, 거짓이면
// 부른 쪽이 준비된 뒤에 싣는다. 거절하지 않는다.
async function showEarly(server) {
  const health = await server.waitPage()
  await cacheCleared
  if (!health || startingBackend !== server || quitConfirmed || !windowAlive()) return false
  backendHealth = health
  appOrigin = server.origin
  try {
    await showApp(server)
    return true
  } catch (err) {
    log.warn('could not show the app while it starts', err.message)
    return false
  }
}

// 판이 바뀐 첫 실행은 HTTP 캐시를 비운다(D148) — 같은 주소의 옛 `index.html` 이 캐시에서 나오면 새 판의 화면이 옛 번들을 부른다.
async function clearCacheOnNewVersion() {
  const file = path.join(app.getPath('userData'), 'last-version.json')
  let last = null
  try {
    last = JSON.parse(fs.readFileSync(file, 'utf8')).version || null
  } catch {
    // 처음 실행이거나 읽을 수 없다 — 비우고 적는다
  }
  if (last === app.getVersion()) return
  try {
    await session.defaultSession.clearCache()
    log.info('http cache cleared for a new version', { from: last, to: app.getVersion() })
  } catch (err) {
    log.warn('could not clear the http cache', String(err && err.message))
    return
  }
  try {
    fs.writeFileSync(file, JSON.stringify({ version: app.getVersion() }) + '\n')
  } catch (err) {
    log.warn('could not record the version', String(err && err.message))
  }
}

// 세션 중에 백엔드가 끝났다(끝내는 중이 아니다) — 창은 그대로 두고 다시 띄울지 묻는다
async function backendStopped(info) {
  if (keepAwake) keepAwake.reset()
  if (quitConfirmed) return
  log.error('backend stopped during the session', info)
  // 강제로 끝난 프로세스의 코드(0xFFFFFFFF · NTSTATUS)는 16진수가 관례다 — 4294967295 는 읽히지 않는다(S17 관측)
  const code = info && info.code
  const shown = typeof code === 'number' && (code < 0 || code > 0xffff) ? `0x${(code >>> 0).toString(16).toUpperCase()}` : code
  const how = code != null ? `with code ${shown}` : info && info.signal ? `after signal ${info.signal}` : 'unexpectedly'
  for (;;) {
    const { response } = await dialog.showMessageBox(dialogParent(), {
      type: 'error',
      buttons: ['Restart Nabla', 'Open logs', 'Quit'],
      defaultId: 0,
      cancelId: 2,
      noLink: true,
      message: "Nabla's backend stopped",
      detail: `It exited ${how}. Restart Nabla to continue; runs that were in progress can be resumed after the restart.\n\n` +
        `Logs: ${logs}`,
    })
    if (quitConfirmed) return
    if (response === 1) {
      await openLogs()
      continue
    }
    quitConfirmed = true
    if (response === 0) relaunch()
    app.quit()
    return
  }
}

// 백엔드 없이 셸만으로 피드를 읽는다 — 있으면 받아서 묻고 설치한다(멈출 백엔드가 없다). 설치를 넘겼으면 true.
async function updateWithoutBackend() {
  const parent = dialogParent()
  const tell = (type, message, detail) => dialog.showMessageBox(parent, { type, buttons: ['OK'], noLink: true, message, detail })
  if (!app.isPackaged) {
    await tell('info', 'Updates are off in development builds', 'Run an installed Nabla to check for updates.')
    return false
  }
  showStatus('Checking for updates…')
  let s = await updater.check('manual')
  if (s.status === 'available' || (s.status === 'error' && s.offered)) {
    const { response } = await dialog.showMessageBox(parent, {
      type: 'info',
      buttons: [s.page ? 'Open the download page' : 'Download and install', 'Cancel'],
      defaultId: 0,
      cancelId: 1,
      noLink: true,
      message: `Nabla ${s.offered} is available`,
      detail: s.page ? `You have ${app.getVersion()}. Quit Nabla, then put the new one in its place.`
        : `You have ${app.getVersion()}. Nabla downloads the update, closes, installs it and opens again.`,
    })
    if (response !== 0) return false
    if (s.page) {
      await updater.download()
      return false
    }
    showStatus(`Downloading Nabla ${s.offered}…`)
    s = await updater.download()
  }
  if (s.status === 'downloaded') {
    showStatus(`Installing Nabla ${s.offered}…`)
    const out = await updater.install({ confirmed: true })
    if (out && out.ok) return true
    await tell('error', 'The update could not be installed', (out && out.reason) || 'Try again.')
    return false
  }
  if (s.status === 'not-available') await tell('info', 'No update is available', `Nabla ${app.getVersion()} is the latest version.`)
  else if (s.status === 'error' && s.offered) await tell('error', 'The download failed', s.error || 'Try again.')
  else await tell('error', 'Could not check for updates', s.error || 'Nabla could not reach the update server.')
  return false
}

// 앞 실행이 설치 프로그램에 넘긴 업데이트가 설치되지 않았으면 알린다(설치 프로그램이 돌지 못했거나 취소됐다 — electron-updater 는 그
// 실패를 늘 알리지는 않는다, D148). 막지 않는 창이다.
function reportPendingUpdate(pending) {
  if (!pending || pending.installed || !windowAlive()) return
  dialog.showMessageBox(dialogParent(), {
    type: 'warning',
    buttons: ['OK'],
    noLink: true,
    message: `Nabla ${pending.to || 'update'} was not installed`,
    detail: `The installer did not run or did not finish, so this is still Nabla ${app.getVersion()}. ` +
      `Nabla offers the update again; if it keeps failing, check whether antivirus software removed the installer.\n\nLogs: ${logs}`,
  }).catch((err) => log.warn('could not show the update notice', String(err && err.message)))
}

// 기동 실패 창(D148) — 사유 한 줄과 `Check for updates` · `Open logs` · `Quit`. 업데이트를 넘겼으면 그쪽이 끝낸다.
async function startupFailed(err) {
  const detail = `${String((err && err.message) || err).slice(-1500)}\n\nLogs: ${logs}`
  updater.start()
  for (;;) {
    showStatus('Nabla could not start its backend.')
    const { response } = await dialog.showMessageBox(dialogParent(), {
      type: 'error',
      buttons: ['Check for updates', 'Open logs', 'Quit'],
      defaultId: 0,
      cancelId: 2,
      noLink: true,
      message: 'Nabla could not start its backend',
      // 끝을 보인다 — 원인(예외 · bind 오류)은 이번 실행 로그의 마지막 줄에 있다.
      detail,
    })
    if (quitConfirmed) return
    if (response === 1) {
      await openLogs()
      continue
    }
    if (response !== 0) return
    if (await updateWithoutBackend()) return
  }
}

async function boot() {
  log.info('shell start', { version: app.getVersion(), flavor: id.flavor, packaged: app.isPackaged, root, port: id.port,
    testMock: testMock ? testMock.from : false, testRoot: Boolean(scratch) })
  // 시험 정체성에서만 — Electron 이 더하는 env 이름을 관측한다(값은 적지 않는다).
  if (code.testSwitch) log.info('env names', Object.keys(process.env).sort())
  installAppMenu()
  installPermissionHandlers()
  // 앱 창(앱 문서)은 원래 UA 를 돌려받는다 — 백엔드가 세션 이름표에 쓴다(D214). 창을 만들기 전에 건다.
  session.defaultSession.setUserAgent(APP_USER_AGENT)
  // 백엔드 기동과 캐시 비우기는 창에 기대지 않아 창을 만드는 것과 겹쳐 돈다. `launching` 은 창보다 먼저 선다 - 뜨기 전에 창을 닫거나
  // 창 만들기가 실패해도 shutdownBackend 가 그것을 기다려 끝낸다.
  const pendingLaunch = launchBackend()
  launching = pendingLaunch
  // Chromium 은 첫 요청 앞에서 시스템 프록시를 알아내고, 루프백인 앱 문서도 그것을 기다린다. Windows 의 자동 감지(기본값)는 보통 50ms 지만 가끔 몇 초라(D783 실측 -
  // 50번 가운데 6번이 0.2초를, 1번이 2.9초를 넘었다) 백엔드가 뜨는 동안 미리 끝내 둔다. 답은 쓰지 않는다
  session.defaultSession.resolveProxy('http://127.0.0.1').catch(() => null)
  cacheCleared = clearCacheOnNewVersion()
  try {
    mainWindow = createWindow()
  } catch (err) {
    // 창을 만들지 못한 채 기동을 거두면 자식 종료가 `waitReady()` 를 거부하므로 처리기를 붙여 미처리 거부를 막고 정착까지 기다린다.
    pendingLaunch.catch(() => null)
    quitConfirmed = true
    await shutdownBackend({ immediate: true })
    await Promise.race([pendingLaunch.catch(() => null), delay(LAUNCH_WAIT_ON_QUIT_MS)])
    launching = null
    throw err
  }
  try {
    const [launched] = await Promise.all([launching, cacheCleared])
    // 뜨는 동안 끝내기로 했으면 shutdownBackend 가 launching 을 기다려 같은 정상 종료로 끝낸다
    if (quitConfirmed || !windowAlive()) return
    backend = launched.backend
    startingBackend = null
    backendHealth = launched.health
    launching = null
    appOrigin = backend.origin
    backend.onExit((info) => { backendStopped(info).catch((err) => log.error('backend stop notice failed', err)) })
    if (!(await launched.shown)) await showApp(backend)
    quick.start()
    updater.start()
    const pending = updater.takePending()
    if (pending && pending.installed) updater.recordJustUpdated(pending)
    else reportPendingUpdate(pending)
  } catch (err) {
    launching = null
    log.error('backend start failed', err)
    updater.takePending()            // 결과는 로그에만 — 기동 실패 창이 업데이트로 빠져나갈 길을 준다
    if (!quitConfirmed) await startupFailed(err)
    if (updating) return
    quitConfirmed = true
    app.quit()
  }
}

// 손으로 연 설치 프로그램이 보낸 닫기 요청(D903). 이미 끝내는 중이면 말없이 붙어 있는다 - 앱이 끝나며 줄이 끊긴다. 묻는 창이 이미 떠 있으면 그 답을 따르고,
// 앱 안의 업데이트가 가는 중이면 그쪽에 맡기고 설치를 물린다. 사람이 허락하지 않은 채로 끊는 길은 앱이 셀 수 없거나 멈추지 못할 때(`unknown`)뿐이다.
async function closeForInstall(waiter) {
  focusMainWindow()
  if (asking) {
    if (!(await asking.catch(() => false))) waiter.stays()
    return
  }
  if (updating || quitConfirmed) return
  if (updater && updater.isInstalling()) {
    waiter.stays()
    return
  }
  asking = quitForInstall().finally(() => { asking = null })
  const closes = await asking
  if (closes === false) waiter.stays()
  if (closes === null) waiter.unknown()
}

// 앱 안의 업데이트와 같은 차례(`installUpdate`)로 묻고, 대화가 걸음을 마친 뒤 백엔드를 멈추고 끝낸다. 끝내면 true, 사람이 닫지 않기로 했으면 false, 셀 수 없거나
// 멈추지 못했으면 null 이다. 다시 뜨면 이어지는 대화(`enginePauses`)는 묻는 까닭이 아니라 물음에 넣지 않는다.
async function quitForInstall() {
  let confirmed = false
  try {
    for (;;) {
      installRestChoice = createRestChoice()
      const out = await installUpdate({ ...installDeps(), log, quitAndInstall: () => app.quit() }, { confirmed, choice: installRestChoice })
      installRestChoice = null
      if (out.ok) return true
      if (out.deferred) return false
      if (!out.held) {
        log.warn('could not close Nabla for the installer', out)
        return null
      }
      const work = out.work
      if (!(await askQuit({ ...work, enginePauses: [] }))) return false
      confirmed = seenList({ runs: work.serverRuns, terminals: work.terminalIds, engine: work.engineTurns, unchecked: work.engineUnchecked })
    }
  } catch (err) {
    log.error('closing Nabla for the installer failed', err)
    return null
  } finally {
    installRestChoice = null
  }
}

if (hasCloseFlag(process.argv)) {
  // 설치 프로그램이 띄운 둘째 실행(D903) — 떠 있는 앱이 끝날 때까지 기다리고 종료 코드로 답한다. 로그 · 설정 · 창에 손대지 않는다.
  waitForClose((data) => app.requestSingleInstanceLock(data))
    .then((code) => app.exit(code))
    .catch(() => app.exit(1))
} else if (!app.requestSingleInstanceLock()) {
  // 둘째 실행 — 첫 셸이 'second-instance' 로 창을 앞으로 가져온다. 이 프로세스는 로그도 건드리지 않고 끝난다.
  app.quit()
} else {
  log = createLogger(path.join(logs, 'desktop.log'))
  if (unlocked.length) log.warn('some folders could not be locked to this user', unlocked)
  persistTestMock()

  // 저장하지 않은 작업 보호(D492) - IPC 한 쌍(`unsaved:request` · `unsaved:answer`)은 업데이터와 같은 보낸 쪽 확인(isAppSender)을 지난다
  unsaved = createUnsaved({
    log,
    getWindow: () => (windowAlive() ? mainWindow : null),
    isAppSender,
    isAppDocument,
    send: sendToWindow,
    isLeaving: () => quitConfirmed || updating,
  })
  keepAwake = createKeepAwakeBridge({
    ipcMain,
    isAppSender,
    pushState: sendToWindow,
    powerSaveBlocker,
    supported: app.isPackaged,
    readEnabled: () => readKeepAwakeSettings().enabled !== false,
    writeEnabled: writeKeepAwakeEnabled,
    canWork: backendWorking,
  })
  updater = createUpdater({
    log,
    testSwitch: code.testSwitch,
    isAppSender,
    send: sendToWindow,
    installDeps,
    onChange: showProgress,
    onInstallFailed: installFailed,
    ...(MAC ? { openPage: releasePage(id, (url) => shell.openExternal(url)) } : {}),
  })
  // Google · Connect 로그인(D506) - 로그인 주소를 시스템 브라우저로 열고, 성공한 창의 요청으로 돌아온다. 발신자와 주소는 `signin.js` 가 확인한다.
  // 주소의 호스트는 백엔드가 검증한 인증 출처와 정확히 같아야 한다(D507 - 사용자 지정 도메인도 그대로) — 셸이 토큰으로 상태에서 읽는다.
  createSignInBridge({ ipcMain, isAppSender, getAppOrigin: () => appOrigin, getAuthOrigin: () => (backend ? backend.authOrigin() : null),
    getConnectRelayOrigin: () => (backend ? backend.connectRelayOrigin() : null),
    focusWindow: focusMainWindow,
    openExternal: (url) => shell.openExternal(url), log })
  // Nabla 계정 로그인(D664) — Settings › Plan 의 `Sign in to Nabla` 가 넘긴 주소를 시스템 브라우저로 연다. 호스트는 백엔드가 준 계정 인증 출처와 정확히 같아야 한다(`plan-signin.js`).
  createPlanSignInBridge({ ipcMain, isAppSender, getAppOrigin: () => appOrigin, getAuthOrigin: () => (backend ? backend.planAuthOrigin() : null),
    openExternal: (url) => shell.openExternal(url), log })
  // Pro 업그레이드 페이지 — 화면의 `Upgrade your plan` 이 고정 주소(`upgrade-link.js` 의 UPGRADE_URL) 하나를 시스템 브라우저로 연다. 화면은 주소를 넘기지 않는다.
  createUpgradeLinkBridge({ ipcMain, isAppSender, openExternal: (url) => shell.openExternal(url), log })
  // 공급자 결제 페이지 — 화면의 `Open billing` 이 고정 표(`billing-link.js` 의 BILLING_URLS)의 주소를 시스템 브라우저로 연다. 화면은 공급자 이름만 넘긴다.
  createBillingLinkBridge({ ipcMain, isAppSender, openExternal: (url) => shell.openExternal(url), log })
  // 페어링 링크(D725) — 사람이 누른 `nabla-pair:` 링크를 화면에 건넨다
  pairLink = createPairLinkBridge({ ipcMain, isAppSender, send: sendToWindow })
  pairLink.receive(process.argv)
  registerScheme(app, id.flavor)
  // 앱 안 로그인 카드의 승인 페이지(D640) — 벤더 CLI 가 찍은 주소를 웹 칸이 아니라 시스템 브라우저로 연다(웹 칸은 주소를 탭 파일에 적고 칸을 보이려고 Settings 를 닫는다).
  // 보낸 쪽 확인과 벤더 승인 페이지 허용 목록은 `agent-signin.js` 가 한다(주소는 로그에 싣지 않는다).
  createAgentSignInBridge({ ipcMain, isAppSender, openExternal: (url) => shell.openExternal(url), log })
  // Connect Apps 의 앱 로그인(D861) - 제공자의 로그인 페이지를 시스템 브라우저로 연다. 웹 칸은 로그인이 끝나고 돌아오는 앱 출처의 콜백을 거절해(D189 1) 로그인이 끝나지 않는다.
  // 되돌림 주소가 이 앱의 콜백인 PKCE 로그인 주소만 지난다(`app-signin.js`).
  createAppSignInBridge({ ipcMain, isAppSender, getAppOrigin: () => appOrigin, openExternal: (url) => shell.openExternal(url), log })
  // 브리지의 판 정보 — preload 가 창마다 한 번 동기로 읽는다. 답을 늘 채운다(비우면 화면이 멈춘다). 엔진 판(D659)은 이 앱이 싣는 엔진 층의
  // 매니페스트 판이다(층이 없으면 null) - 앱 판 하나가 엔진 빌드 하나를 싣고, 감독은 그 판이 아닌 엔진을 준비로 보지 않는다. 기동할 때 한 번 읽는다
  // (답은 preload 가 동기로 기다리므로 그 안에서는 디스크를 읽지 않는다).
  const shippedEngine = layerVersion(code.engine)
  ipcMain.on('desktop:info', (event) => {
    event.returnValue = { version: app.getVersion(), backendVersion: (backendHealth && backendHealth.version) || null, engineVersion: shippedEngine }
  })
  // 숨긴 제목 줄의 창 컨트롤(— □ ×) 기호 색과 창 바탕을 화면 테마(light · dark)에 맞춘다 — 보낸 쪽 확인은 `window-theme.js` 가 한다
  createWindowThemeBridge({ ipcMain, isAppSender, getWindow: () => (windowAlive() ? mainWindow : null), platform: process.platform,
    onTheme: (background) => quick.setBackground(background) })
  // 웹 탭(D188 · D189) — 프로필은 판마다 따로이고 백엔드 데이터 뿌리 밖이다. 세션은 처음 웹 칸이 실릴 때 만든다. 엔진 출처(D659)는 앱 출처처럼
  // 어느 프레임에서도 열지 않는다 — 웹 칸은 다른 세션이라 짝짓기 화면만 보이고, 엔진의 한 번 쓰는 주소가 탭 파일에 남는다.
  browser = createBrowserTabs({
    log,
    profileDir: browserProfile(id),
    getWindow: () => (windowAlive() ? mainWindow : null),
    getAppOrigin: () => appOrigin,
    getEngineOrigin: () => engine.origin(),
    isAppSender,
    send: sendToWindow,
    dev: !app.isPackaged,
  })
  // 작은 창(D841) — 고른 단축키(`quick-window:*`, Settings › Shortcuts)와 그 창의 부탁 둘(`quick:*`). 보낸 쪽 확인은 `quick-window.js` 가 한다
  quick = createQuickWindow({
    ipcMain,
    globalShortcut,
    screen,
    file: QUICK_WINDOW_FILE,
    platform: process.platform,
    log,
    isMainSender: isAppSender,
    isAppDocument,
    openWindow: openQuickWindow,
    getUrl: () => `${appOrigin}/?window=quick`,
    canOpen: backendWorking,
    isLeaving: () => quitConfirmed || updating,
    openMain: (channel, request) => {
      focusMainWindow()
      sendToWindow(channel, request)
    },
  })
  // 어느 문서도 `<webview>` 를 붙이지 못한다(D189 2) — 앱 창과 웹 칸 모두 webviewTag 가 꺼져 있지만 앱 전체에서 한 번 더 막는다
  app.on('web-contents-created', (_event, contents) => {
    contents.on('will-attach-webview', (event) => event.preventDefault())
  })

  app.on('second-instance', (_event, argv = [], _cwd, additionalData) => {
    const waiter = connectCloseWaiter(additionalData)
    if (waiter) {
      closeForInstall(waiter)
      return
    }
    pairLink.receive(argv)
    if (updating) {
      // 설치 프로그램이 새 판을 띄운다 — 여기서 재실행을 걸면 설치 중인 폴더의 옛 판이 같이 뜬다
      log.info('launched again while an update is being installed; the installer opens Nabla')
      return
    }
    if (quitTentative) {
      // 아직 거둘 수 있는 끝내기 — relaunch 는 거두지 못하므로 지금 걸지 않는다. 끝내기가 정해지면 confirmRunning 이 걸고, 거두면 다시 묻는 창이 앱을 보인다
      relaunchWanted = true
      log.info('launched again while the quit can still be withdrawn')
      return
    }
    if (quitConfirmed) {
      // 끝내는 중의 재실행 — 그대로 두면 둘째는 락을 못 잡고 끝나 아무것도 안 뜬다. 이 셸이 끝난 뒤 다시 띄운다.
      if (!relaunchArmed) {
        log.info('relaunch armed: launched again while quitting')
        relaunch()
      }
      return
    }
    focusMainWindow()
  })

  if (MAC) {
    // Dock 의 아이콘을 눌렀다 - 닫아 숨긴 앱 창을 다시 보인다. macOS 가 세는 보이는 창에는 작은 창(D841)도 들어서 앱 창을 직접 본다
    app.on('activate', () => { if (windowAlive() && !mainWindow.isVisible()) focusMainWindow() })
    // macOS 는 링크를 실행 인자가 아니라 이 사건으로 준다 - 링크가 앱을 띄웠으면 ready 보다 먼저 온다
    app.on('open-url', (event, url) => {
      event.preventDefault()
      pairLink.receive([url])
      focusMainWindow()
    })
  }

  // 끝내는 중이면 정상 종료가 끝난 뒤 before-quit 가 다시 quit 한다 — 여기서 서두르면 그 기다림을 건너뛴다
  app.on('window-all-closed', () => {
    if (keepAwake) keepAwake.reset()
    if (!shutdown || shutdownDone) app.quit()
  })

  app.on('before-quit', (event) => {
    if (!quitConfirmed) {
      // 메뉴의 Quit 같은 창 밖의 끝내기 — 창 닫기와 같은 물음을 지난다
      event.preventDefault()
      requestQuit('quit')
      return
    }
    if (quitTentative) {
      // 아직 거둘 수 있는 끝내기(run 을 멈추는 중 - 마지막 셈 앞)다. 창 밖의 끝내기(트레이 · 메뉴 · 로그오프)가 그 셈을 건너뛰고 백엔드를 끝내지 않게,
      // 도는 confirmRunning 에 맡긴다 - 셈이 목록을 덮으면 그것이 app.quit 을 부르고, 새 일이 보이면 다시 묻는다(감사 67 재검토 P3)
      event.preventDefault()
      log.info('quit requested while the last count is pending; the running quit decides')
      return
    }
    if (keepAwake) keepAwake.dispose()
    if (shutdownDone) return
    event.preventDefault()
    hideWindow()
    // 웹 탭의 탭 파일 · 쿠키 저장(짧은 상한)은 백엔드 정상 종료와 같이 돈다
    Promise.all([shutdownBackend(), browser ? browser.flush() : null]).finally(() => app.quit())
  })
  app.on('will-quit', () => {
    if (keepAwake) keepAwake.dispose()
    if (quick) quick.dispose()
  })

  // boot 밖으로 새는 예외(기동 실패 창 자체가 던짐 등)는 창 없이 멈춰 있지 않게 알리고 끝낸다
  app.whenReady().then(boot).catch((err) => {
    if (log) log.error('the shell failed to start', err)
    dialog.showErrorBox('Nabla could not start', `${String((err && err.stack) || err).slice(0, 1500)}\n\nLogs: ${logs}`)
    app.exit(1)
  })
}
