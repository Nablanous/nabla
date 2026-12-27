'use strict'
// 작은 창(D841)의 preload — 화면에 `window.nabla.quick` 하나만 내놓는다. 본 창의 브리지(`preload.js` 의 `window.nabla.desktop`)는 여기 없다: 업데이트 · 로그인 · 웹 탭은
// 본 창의 일이고, 이 창은 숨기기(`quick:hide`)와 본 창에서 열기(`quick:open`)만 부탁한다. 셸이 미는 것은 `quick:shown`(다시 떴다)과 `quick:key`(이 창을 쓰는 중에
// 단축키를 또 눌렀다) 둘이다. 보낸 쪽의 확인과 내용 거르기는 `quick-window.js` 가 한다. sandbox 아래라 다른 파일을 require 하지 못한다.
const { contextBridge, ipcRenderer } = require('electron')

const listen = (channel, read) => (callback) => {
  if (typeof callback !== 'function') return () => {}
  const listener = (_event, payload) => callback(read(payload))
  ipcRenderer.on(channel, listener)
  return () => ipcRenderer.removeListener(channel, listener)
}

contextBridge.exposeInMainWorld('nabla', {
  quick: {
    hide: () => ipcRenderer.invoke('quick:hide'),
    // {threadId} - 그 대화 · {place} - Nabla 의 자리 하나 · 빈 것 - 본 창만 앞으로
    open: (request) => ipcRenderer.invoke('quick:open', {
      ...(request && typeof request.threadId === 'string' ? { threadId: request.threadId } : {}),
      ...(request && request.place && typeof request.place === 'object' ? { place: request.place } : {}),
    }),
    onShown: listen('quick:shown', (payload) => ({ awayMs: Number.isFinite(payload && payload.awayMs) ? payload.awayMs : 0 })),
    onKey: listen('quick:key', () => undefined),
  },
})
