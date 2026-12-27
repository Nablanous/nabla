// 새로 지은 화면이 나가기 시작하면 열려 있던 탭도 그 화면으로 바꾼다(D758) - 개발 서버는 다시 뜰 때마다 탭을 새로 고쳤는데 빌드한 묶음에는 그 길이 없어, 옛 화면이 며칠씩 남고
// 아직 읽지 않은 화면의 조각은 404 가 된다. 사람이 창으로 돌아올 때 입구 페이지를 읽어 진입 스크립트가 이 탭의 것과 다르면 새로 고친다. 하던 일이 있으면 그대로 두고 다음에
// 돌아올 때 다시 본다. Chat 의 쓰던 글과 붙인 그림은 런타임이 저장해 두므로 새로 고친 뒤에도 남는다. 데스크톱 앱은 앱째 갈리므로 보지 않는다.
// 창을 떠난 적이 없으면 돌아올 일도 없다 - 화면의 조각을 읽지 못하면(`vite:preloadError`) 그 자리에서 묻는다.
import { getDirtySnapshot } from './dirtyState.js'

const EVERY_MS = 5_000
// 진입 스크립트 - 빌드한 묶음의 것(이름에 내용 해시가 들었다)이나 개발 서버의 것이다(상주 화면을 개발 서버로 돌린 판). 그 앞에 서는 `/@vite/client` 는 진입이 아니다
const ENTRY = /<script type="module"[^>]*\ssrc="(\/(?:assets\/|src\/main\.jsx)[^"]*)"/
// 열린 창과 줄 안의 카드(로그인 · 설치 · 키) - 새로 고치면 도는 로그인이 끊긴다. 저장하지 않은 작업의 등록부에는 오르지 않는다
const OPEN = '[aria-modal="true"], [role="dialog"], [role="alertdialog"], .inline-panel'

const holdsText = (el) => Boolean(el?.isContentEditable ? el.textContent.trim() : el?.value)
const busy = (doc) => getDirtySnapshot().dirty || doc.querySelector(OPEN) !== null || holdsText(doc.activeElement)

/** 진입점(main.jsx)이 한 번 부른다. 개발 서버의 페이지에는 빌드한 진입 스크립트가 없어 아무것도 하지 않는다. win 은 시험이 가짜 창을 넣는 자리다 */
export function installNewBuildReload(win = window) {
  const mine = win.document.querySelector('script[type="module"][src^="/assets/"]')?.getAttribute('src')
  if (!mine || win.nabla?.desktop) return
  let asked = -EVERY_MS
  const ask = async () => {
    asked = win.performance.now()
    try {
      const response = await win.fetch('/', { cache: 'no-store' })
      const served = response.ok ? ENTRY.exec(await response.text())?.[1] : null
      if (served && served !== mine && !busy(win.document)) win.location.reload()
    } catch { /* 서버가 다시 뜨는 중이다 */ }
  }
  const look = async () => {
    if (win.document.visibilityState !== 'visible' || win.performance.now() - asked < EVERY_MS || busy(win.document)) return
    await ask()
  }
  win.addEventListener('focus', look)
  win.document.addEventListener('visibilitychange', look)
  win.addEventListener('vite:preloadError', ask)
}
