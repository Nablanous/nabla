'use strict'
// 앱 창의 이동 문(D148 · D193) — electron 을 import 하지 않는다. `guardAppNavigation` 은 앱 창의 webContents 를 받아 이동 처리기 둘만 건다 —
// node 시험은 가짜 webContents 로 잰다.
//
// 주 프레임. 앱 창이 머물러도 되는 주소는 앱 문서 하나다(main.js 의 `isAppDocument`). 링크 · location 바꾸기(`will-navigate`)와 서버 리다이렉트
// (`will-redirect` 의 주 프레임)가 앱 문서 밖으로 가면 막고 웹 칸으로 연다(D193 — 판정은 웹 칸 모듈의 appLinkAction 이 한 번 더 한다).
//
// 하위 프레임은 판정하지 않는다. Chat 은 앱 문서 안의 네이티브 런타임이라(D685 M3) 엔진 출처의 프레임이 없고, 남은 프레임은 남의 내용을 가두는
// 상자다(`tests/governance/test_no_bridge_frames.py`). 그 상자의 window.open · target=_blank 는 여기가 아니라 창의 setWindowOpenHandler 로 와서
// 웹 칸으로 간다(main.js). 서버 리다이렉트는 모든 프레임이 `will-redirect` 로 오므로 앱 문서 잠금은 주 프레임에만 건다.

// 앱 창의 이동 처리기를 건다. isAppDocument(url) — 판정마다 부른다 · openInTab(url) — 웹 칸으로.
function guardAppNavigation(wc, { isAppDocument, openInTab }) {
  wc.on('will-navigate', (event) => {
    if (isAppDocument(event.url)) return
    event.preventDefault()
    openInTab(event.url)
  })
  wc.on('will-redirect', (event) => {
    if (!event.isMainFrame || isAppDocument(event.url)) return
    event.preventDefault()
    openInTab(event.url)
  })
}

module.exports = { guardAppNavigation }
