'use strict'
// macOS 의 메뉴와 창 닫기(D832). 맥 앱에만 싣는다 - `src/` 밖에 있어서 Windows 의 포장 설정(`src/**/*`)은 이 파일을 모른다. electron 을 import 하지 않는 순수 모듈이라
// node 시험(`desktop/test/mac.test.mjs`)이 잰다.
//
// macOS 앱은 창을 닫아도 Dock 에 남고 Cmd+Q 로만 끝난다. 그래서 닫기(빨간 단추 · Cmd+W)는 창을 숨기기만 한다 - 앱 문서가 그대로 있어 저장하지 않은 작업도, 도는
// 일도 잃지 않으니 묻지 않는다. 끝내기(Cmd+Q · Dock 의 Quit · 로그아웃)는 다른 판과 같은 물음(`main.js` 의 requestQuit)을 지난다.

// 화면 맨 위의 메뉴 - macOS 는 Edit 메뉴가 있어야 Cmd+C · V 가 입력 칸에 닿는다. 새로고침과 DevTools 는 다른 판처럼 두지 않는다. 키는 페이지가 먼저 받고 페이지가 쓰지 않은 것만
// 메뉴로 온다 - Cmd+W 로 Chat 의 오른쪽 칸이나 웹 탭을 닫는 것은 그대로다.
function menuTemplate({ appName, openSettings }) {
  const line = { type: 'separator' }
  return [
    {
      label: appName,
      submenu: [
        { role: 'about' }, line,
        { label: 'Settings…', accelerator: 'Cmd+,', click: () => openSettings() }, line,
        { role: 'services' }, line,
        { role: 'hide' }, { role: 'hideOthers' }, { role: 'unhide' }, line,
        { role: 'quit' },
      ],
    },
    { role: 'fileMenu' },
    { role: 'editMenu' },
    { label: 'View', submenu: [{ role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' }, line, { role: 'togglefullscreen' }] },
    { role: 'windowMenu' },
  ]
}

// 창을 숨긴다 - 전체 화면인 창은 먼저 나온다(그대로 숨기면 빈 화면(Space)이 남는다)
function closeToDock(win) {
  if (!win.isFullScreen()) {
    win.hide()
    return
  }
  win.once('leave-full-screen', () => win.hide())
  win.setFullScreen(false)
}

module.exports = { menuTemplate, closeToDock }
