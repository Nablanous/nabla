'use strict'
// 창의 키(D148) — Windows · Linux 에는 앱 메뉴가 없으므로 확대 · 축소 · 전체 화면과 개발 실행의 DevTools 를 셸이 직접 받는다. 그 밖의
// 키는 그대로 페이지(터미널 포함)로 간다 — 새로고침(Ctrl+R) · 닫기(Ctrl+W) 가속기는 없다. 기본 메뉴를 걷으면 확대 · 축소(Ctrl+Plus ·
// Minus · 0)와 전체 화면(F11)도 같이 사라져 저시력 사용자가 글을 키울 길이 없었다(S17 검토). electron 을 import 하지 않는 순수 모듈이라
// node 시험(`desktop/test/keys.test.mjs`)이 잰다.

const ZOOM_STEP = 0.5          // Electron 의 zoomIn · zoomOut 역할과 같은 폭(1.2 배씩)
const ZOOM_MIN = -4
const ZOOM_MAX = 5

// input: Electron before-input-event 의 input({type, key, control, meta, alt}) →
// 'zoom-in' | 'zoom-out' | 'zoom-reset' | 'fullscreen' | 'devtools' | null(페이지로 보낸다)
function keyAction(input, { platform = process.platform, dev = false } = {}) {
  if (!input || input.type !== 'keyDown') return null
  const mod = platform === 'darwin' ? Boolean(input.meta) : Boolean(input.control)
  if (input.key === 'F11' && !mod && !input.alt && platform !== 'darwin') return 'fullscreen'
  if (dev && input.key === 'F12' && !mod && !input.alt) return 'devtools'
  if (!mod || input.alt) return null
  if (input.key === '=' || input.key === '+') return 'zoom-in'
  if (input.key === '-' || input.key === '_') return 'zoom-out'
  if (input.key === '0') return 'zoom-reset'
  return null
}

function nextZoom(level, action) {
  const now = Number.isFinite(level) ? level : 0
  if (action === 'zoom-reset') return 0
  if (action === 'zoom-in') return Math.min(ZOOM_MAX, now + ZOOM_STEP)
  if (action === 'zoom-out') return Math.max(ZOOM_MIN, now - ZOOM_STEP)
  return now
}

module.exports = { keyAction, nextZoom, ZOOM_STEP, ZOOM_MIN, ZOOM_MAX }
