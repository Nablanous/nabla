'use strict'
// 공급자 결제 페이지 - 화면의 `Open billing` 이 공급자의 결제 설정을 시스템 브라우저로 연다.
// 창의 `window.open` · `<a target="_blank">` 은 웹 칸이 되므로(D193 - `desktop/src/browser/policy.js`) 이 브리지가 따로 연다 -
// 공급자의 결제 · 로그인 세션은 사람이 평소 쓰는 시스템 브라우저에 있다.
//
// 부를 수 있는 것은 앱 창의 최상위 앱 문서(`isAppSender`)뿐이고, 화면은 공급자 이름(`vendor`) 하나만 넘긴다 -
// 셸이 여는 주소는 아래 고정 표(`BILLING_URLS`)의 값뿐이며 화면이 주소를 고를 수 없다.
// 답은 `{ ok }` 이고 실패면 `error` 가 닫힌 이름 하나다(`payload` · `vendor` · `open`).
// electron 을 import 하지 않는 순수 모듈이라 node 시험(`desktop/test/billing-link.test.mjs`)이 잰다.

const CHANNELS = Object.freeze({ open: 'account:openBilling' })

const BILLING_URLS = Object.freeze({
  claude: 'https://claude.ai/settings/billing',
})

function billingUrl(vendor) {
  return typeof vendor === 'string' && Object.hasOwn(BILLING_URLS, vendor) ? BILLING_URLS[vendor] : null
}

function createBillingLinkBridge({ ipcMain, isAppSender, openExternal, log = null }) {
  const guard = (fn) => (event, payload) => {
    if (!isAppSender(event)) throw new Error('not allowed')
    return fn(payload)
  }
  ipcMain.handle(CHANNELS.open, guard(async (payload) => {
    const keys = payload && typeof payload === 'object' && !Array.isArray(payload) ? Object.keys(payload) : null
    if (!keys || keys.length !== 1 || keys[0] !== 'vendor' || typeof payload.vendor !== 'string') {
      return { ok: false, error: 'payload' }
    }
    const target = billingUrl(payload.vendor)
    if (!target) return { ok: false, error: 'vendor' }
    try {
      await openExternal(target)
      return { ok: true }
    } catch (err) {
      if (log) log.warn('could not open the billing page in the system browser', (err && err.name) || 'Error')
      return { ok: false, error: 'open' }
    }
  }))
}

module.exports = { CHANNELS, BILLING_URLS, billingUrl, createBillingLinkBridge }
