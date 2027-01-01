// 데스크톱 셸의 브리지(D148) — 셸의 창에만 `window.nabla.desktop` 이 있다(preload — 설치본과 셸의 개발 실행). 없으면(브라우저로 연 웹)
// 이 모듈의 값은 전부 null 이고 업데이트 표시가 하나도 그려지지 않는다. 셸의 개발 실행은 업데이터가 꺼져 있어(`disabled`) Settings 만 판을 보인다.
//
// 업데이트 상태는 모듈 수준 저장소 하나를 `useSyncExternalStore` 로 나눈다(lib/liveData.js 와 같은 꼴). 셸이 상태가 바뀔 때마다
// `onStatus` 로 밀어 주므로 폴링하지 않는다. 판단(언제 확인하고 무엇을 멈추는가)은 셸이 한다 — 여기는 보여 주고 요청만 한다.
// 상태를 화면의 말로 옮기는 순수 함수(`updateShown` · `updateBanner` …)는 `updateStatus.js` 에 있고 아래에서 다시 내보낸다.
import { useSyncExternalStore } from 'react'
import { updateDot, updateShown } from './updateStatus.js'

export { UNREACHABLE, justUpdatedInfo, restingCount, restingText, updateBanner, updateDot, updateLine, updateNotes, updateShown, updateTag } from './updateStatus.js'

const bridge = () => (typeof window !== 'undefined' && window.nabla && window.nabla.desktop) || null

const store = { status: null, bound: false, pushed: false, listeners: new Set() }

function emit(next) {
  store.status = next || null
  for (const listener of store.listeners) listener()
}

function bind() {
  const b = bridge()
  if (!b || store.bound) return
  store.bound = true
  try {
    b.onStatus((s) => { store.pushed = true; emit(s) })
  } catch { /* 셸이 답하지 않는다 — 상태를 모르는 채로 둔다 */ }
  // 밀어 준 상태가 먼저 왔으면 그것이 더 새것이다
  Promise.resolve().then(() => b.getStatus()).then((s) => { if (!store.pushed) emit(s) }, () => {})
}

function subscribe(listener) {
  bind()
  store.listeners.add(listener)
  return () => store.listeners.delete(listener)
}

const getSnapshot = () => store.status
const getServerSnapshot = () => null

// 셸의 업데이트 상태 — {status, current, offered, progress, error, checkedAt, failedAt, disabled, restart, held} | null(브리지 없음 · 아직 모름)
// restart — 사람이 `Update and restart` 를 눌렀다(D489): 받는 중이면 받은 뒤 이어서 설치하고, 받아 둔 판이면 지금 설치를 시도하는 중이다.
// held — 설치를 시도했더니 서버 run · 터미널 · 채팅 엔진의 차례가 돌거나 확인하지 못한 엔진의 차례가 있어 보류됐다: {runs, terminals, engine, unchecked}.
// 사람이 업데이트 창의 목록을 보고 확인해야 넘어간다.
export function useDesktopUpdate() {
  return useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot)
}

// 거친 표지 — 점과 Update 항목이 보일지만. 받는 동안 진행률이 바뀔 때마다 앱 전체가 다시 그리지 않게(문자열이라 같으면 같은 값)
const markOf = (s) => (updateShown(s) ? (updateDot(s) ? 'dot' : 'item') : '')
export function useDesktopUpdateMark() {
  return useSyncExternalStore(subscribe, () => markOf(store.status), () => '')
}

// 셸과 백엔드의 판 — 브리지가 없으면 null
export function desktopInfo() {
  const b = bridge()
  return b ? { version: b.version || null, backendVersion: b.backendVersion || null } : null
}

// Google · Nabla Connect 로그인(D506) - 셸의 창이면 로그인 주소를 시스템 브라우저로 여는 브리지, 웹이면 null
export function desktopSignIn() {
  const b = bridge()
  return b && b.signIn && typeof b.signIn.openBrowser === 'function' ? b.signIn : null
}

// 이미 끝난 로그인이 창 전환을 기다리거나 그 실패로 취소되지 않게 한다. 웹과 옛 셸에는 이 동작이 없다.
export async function focusAfterSignIn() {
  try { await bridge()?.signIn?.focusWindow?.() } catch { /* 창을 앞으로 가져오지 못해도 로그인은 유효하다 */ }
}

// Nabla 계정 로그인(D664) - 셸의 창이면 그 로그인 주소를 셸이 다시 검증해 시스템 브라우저로 여는 브리지({openSignIn}), 브라우저로 연 웹이면 null(화면이 새 탭으로 연다).
// 이 길을 모르는 셸(옛 판)도 window.open 으로 물러나지 않는다 - 셸이 그것을 웹 칸으로 바꿔 로그인 주소를 탭 파일에 적는다.
export function desktopPlanSignIn() {
  const b = bridge()
  if (!b) return null
  if (b.planSignIn && typeof b.planSignIn.openSignIn === 'function') return b.planSignIn
  return { openSignIn: async () => ({ ok: false, error: 'shell' }) }
}

// Pro 업그레이드 페이지 - 셸의 창이면 셸이 고정 주소 하나를 시스템 브라우저로 여는 브리지({open}), 아니면 null. 이 길을 모르는 옛 셸도 null 이다 -
// 그때 화면은 window.open 으로 물러나고 셸이 그 주소를 웹 칸으로 연다(주소에 비밀이 없어 탭 파일에 남아도 된다).
export function desktopUpgrade() {
  const b = bridge()
  return b && b.upgrade && typeof b.upgrade.open === 'function' ? b.upgrade : null
}

// 공급자 결제 페이지 - 셸의 창이면 셸이 고정 표의 주소를 시스템 브라우저로 여는 브리지({open(vendor)}), 아니면 null.
export function desktopBilling() {
  const b = bridge()
  return b && b.billing && typeof b.billing.open === 'function' ? b.billing : null
}

// 페어링 링크(D725) - 사람이 누른 `nabla-pair:` 링크를 셸이 들고 있다가 주는 브리지({take, onArrived}), 브라우저로 연 웹과 이 길을 모르는 옛 셸은 null
export function desktopPairLink() {
  const b = bridge()
  return b && b.pairLink && typeof b.pairLink.take === 'function' ? b.pairLink : null
}

// 작은 창(D841) - 어느 앱에서나 그 창을 부르는 단축키({getState, setShortcut})와 그 창이 본 창에 청한 것({onOpen}). 웹과 이 길을 모르는 옛 셸은 null
export function desktopQuickWindow() {
  const b = bridge()
  return b && b.quickWindow && typeof b.quickWindow.getState === 'function' ? b.quickWindow : null
}

// 메뉴 막대(D832) - 맥 앱의 메뉴에서 Settings… 를 고르면 알려 주는 브리지({onSettings}), 브라우저로 연 웹과 이 길을 모르는 옛 셸은 null
export function desktopMenu() {
  const b = bridge()
  return b && b.menu && typeof b.menu.onSettings === 'function' ? b.menu : null
}

// 앱 안 로그인 카드의 승인 페이지(D640) - 셸의 창이면 그 주소를 셸이 허용 목록에 다시 대고 시스템 브라우저로 여는 브리지({openPage}), 브라우저로 연 웹이면 null.
// 셸의 창에서는 `window.open` 을 쓰지 않는다 - 셸이 그것을 웹 칸으로 바꿔 주소(state · code_challenge)를 탭 파일에 적고, 칸을 보이려고 Settings 를 닫아 그 안의
// 로그인 창과 CLI 가 끝난다. 이 길을 모르는 셸(옛 판)도 window.open 으로 물러나지 않고 열지 못했다고 답한다.
export function desktopAgentSignIn() {
  const b = bridge()
  if (!b) return null
  if (b.agentSignIn && typeof b.agentSignIn.openPage === 'function') return b.agentSignIn
  return { openPage: async () => ({ ok: false, error: 'shell' }) }
}

// Connect Apps 의 앱 로그인 페이지(D861) - 셸의 창이면 그 주소를 셸이 다시 보고 시스템 브라우저로 여는 브리지({openPage}), 브라우저로 연 웹이면 null(화면이 새 탭으로 연다).
// 셸의 창에서는 `window.open` 을 쓰지 않는다 - 셸이 그것을 웹 칸으로 바꾸는데, 웹 칸은 로그인이 끝나고 돌아오는 이 앱의 콜백을 거절해 로그인이 끝나지 않는다.
// 이 길을 모르는 셸(옛 판)도 window.open 으로 물러나지 않고 열지 못했다고 답한다.
export function desktopAppSignIn() {
  const b = bridge()
  if (!b) return null
  if (b.appSignIn && typeof b.appSignIn.openPage === 'function') return b.appSignIn
  return { openPage: async () => ({ ok: false, error: 'shell' }) }
}

const call = (fn) => {
  const b = bridge()
  return b ? Promise.resolve().then(() => fn(b)) : Promise.resolve(null)
}

export const desktopActions = {
  check: () => call((b) => b.check()),
  download: () => call((b) => b.download()),
  // 사람의 클릭 한 번으로 받고 이어서 설치한다(D489) - 곧바로 돌아오고 이후는 셸이 미는 상태가 말한다. 도는 일이 있으면 셸이 설치하지 않고 보류한다(`held`)
  updateAndRestart: () => call((b) => b.updateAndRestart()),
  // seen — 사람이 본 목록 {runs: [id], terminals: [id], engine: [스레드#run], unchecked: n}(빈 목록이면 빈 배열, n 은 본 "확인하지 못한 엔진의 차례" 수).
  // 셸은 다시 세어 그 밖의 일이 돌면 설치를 보류한다({held})
  install: (seen) => call((b) => b.quitAndInstall({ confirmed: seen })),
  // 도는 대화가 걸음을 마치기를 기다리는 동안(D903 결정 4) — 바로 재시작하거나 설치를 물린다
  restartNow: () => call((b) => (typeof b.restartNow === 'function' ? b.restartNow() : null)),
  cancelRestart: () => call((b) => (typeof b.cancelRestart === 'function' ? b.cancelRestart() : null)),
  dismissJustUpdated: () => call((b) => (typeof b.dismissJustUpdated === 'function' ? b.dismissJustUpdated() : null)),
}
