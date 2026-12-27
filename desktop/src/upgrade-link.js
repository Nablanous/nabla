'use strict'
// Pro 업그레이드 페이지 - 화면의 `Upgrade your plan` 이 Nablanous 랜딩의 플랜 보기(`https://nablanous.com/?upgrade=1`)를 시스템 브라우저로 연다. 창의 `window.open` 은 웹 칸이 되므로
// (D193 - `desktop/src/browser/policy.js`) 이 브리지가 따로 연다 - 그 페이지의 Google 로그인이 사람이 평소 쓰는 브라우저에서 끝난다.
//
// 이 출구는 가장 좁다. 부를 수 있는 것은 앱 창의 최상위 앱 문서(`isAppSender`)뿐이고, 화면은 주소를 넘기지 않는다 - 셸이 여는 주소는 아래 고정값 하나다(호스트 · 질의를 화면이 고를 수 없다).
// preload 는 인자 없이 부른다 - 인자가 하나라도 오면(빈 객체 · structured clone 의 Date · Map · Set · ArrayBuffer · RegExp 무엇이든) `payload` 로 거절한다.
// 답은 `{ ok }` 이고 실패면 `error` 가 닫힌 이름 하나다(`payload` · `open`). electron 을 import 하지 않는 순수 모듈이라 node 시험(`desktop/test/upgrade-link.test.mjs`)이 잰다.

const CHANNELS = Object.freeze({ open: 'plan:openUpgrade' })

const UPGRADE_URL = 'https://nablanous.com/?upgrade=1'

function createUpgradeLinkBridge({ ipcMain, isAppSender, openExternal, log = null }) {
  const guard = (fn) => (event, ...args) => {
    if (!isAppSender(event)) throw new Error('not allowed')
    return fn(args)
  }
  ipcMain.handle(CHANNELS.open, guard(async (args) => {
    if (args.length > 0) return { ok: false, error: 'payload' }
    try {
      await openExternal(UPGRADE_URL)
      return { ok: true }
    } catch (err) {
      if (log) log.warn('could not open the upgrade page in the system browser', (err && err.name) || 'Error')
      return { ok: false, error: 'open' }
    }
  }))
}

module.exports = { CHANNELS, UPGRADE_URL, createUpgradeLinkBridge }
