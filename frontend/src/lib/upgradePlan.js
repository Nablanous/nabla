// Pro 업그레이드의 한 길 - 앱 안에는 가격 · 결제 화면이 없다. Pro 가 필요한 자리는 모두 `Upgrade your plan` 하나로 Nablanous 랜딩의 플랜 보기를 연다
// (그 페이지가 Google 로그인을 받고 플랜을 보인다). 셸의 창이면 셸이 고정 주소를 시스템 브라우저로 열고(`desktop/src/upgrade-link.js` - 화면은 주소를 넘기지 않는다),
// 브라우저로 연 웹이면 새 탭이다.
import { desktopUpgrade } from './desktopBridge.js'

export const UPGRADE_URL = 'https://nablanous.com/?upgrade=1'
export const UPGRADE_LABEL = 'Upgrade your plan'
export const UPGRADE_OPEN_FAILED = 'Could not open your web browser. Try again.'

/** 업그레이드 페이지를 연다 → `{ ok, error? }`. 던지지 않는다. 셸이 열지 못했거나(`{ ok: false, error }`) 브리지가 거절되면 `ok: false` 다.
 *  웹의 `noopener` window.open 은 열렸는지 알려 주지 않으므로(언제나 null) 웹은 `ok: true` 다 - 막힌 팝업은 사람이 다시 누른다. */
export async function openUpgradePage() {
  const shell = desktopUpgrade()
  if (shell) {
    try {
      const answer = await shell.open()
      return answer?.ok === true ? { ok: true } : { ok: false, error: typeof answer?.error === 'string' ? answer.error : 'open' }
    } catch {
      return { ok: false, error: 'open' }
    }
  }
  window.open(UPGRADE_URL, '_blank', 'noopener,noreferrer')
  return { ok: true }
}
