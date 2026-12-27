// 앱 창의 이동 문(D148 · D193) — `node --test desktop/test`. electron 없이 돈다: 처리기(`guardAppNavigation`)를 가짜 webContents 에 걸어 사건을 흘려 본다.
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { createRequire } from 'node:module'
import { test } from 'node:test'

const require = createRequire(import.meta.url)
const { guardAppNavigation } = require('../src/navigation.js')

const APP = 'http://127.0.0.1:47217'
const ENGINE = 'http://127.0.0.1:47221'
const APP_DOC = `${APP}/`
const isAppDocument = (url) => {
  try {
    const u = new URL(url)
    return u.origin === APP && u.pathname === '/'
  } catch {
    return false
  }
}

function shell() {
  const wc = new EventEmitter()
  const opened = []
  guardAppNavigation(wc, { isAppDocument, openInTab: (url) => opened.push(url) })
  const main = { parent: null, url: APP_DOC, origin: APP }
  const fire = (name, fields) => {
    const event = { prevented: false, preventDefault() { this.prevented = true }, isSameDocument: false, ...fields }
    wc.emit(name, event)
    return event.prevented
  }
  return { wc, opened, main, fire }
}

test('the main frame stays on the app document, for links and for server redirects alike', () => {
  const s = shell()
  assert.equal(s.fire('will-navigate', { url: `${APP}/?tab=chat`, isMainFrame: true, frame: s.main }), false)
  assert.equal(s.fire('will-navigate', { url: 'https://example.com/a', isMainFrame: true, frame: s.main }), true)
  assert.equal(s.fire('will-redirect', { url: `${APP}/#x`, isMainFrame: true, frame: s.main }), false)
  assert.equal(s.fire('will-redirect', { url: `${APP}/other`, isMainFrame: true, frame: s.main }), true)   // 앱 출처라도 다른 경로는 404 에 갇힌다
  assert.equal(s.fire('will-redirect', { url: `${ENGINE}/`, isMainFrame: true, frame: s.main }), true)
  assert.deepEqual(s.opened, ['https://example.com/a', `${APP}/other`, `${ENGINE}/`])                    // 웹 칸 모듈이 앱 · 엔진 출처를 거른다
})

test('subframes are not judged: Chat runs in the app document, so no engine frame is left to keep on its origin', () => {
  const s = shell()
  const frame = { parent: s.main, origin: 'null', url: 'about:srcdoc' }
  assert.equal(s.fire('will-redirect', { url: 'https://example.com/landing', isMainFrame: false, frame }), false)
  assert.equal(s.fire('will-redirect', { url: `${ENGINE}/after`, isMainFrame: false, frame }), false)
  assert.equal(s.wc.listenerCount('will-frame-navigate'), 0, 'no subframe navigation handler')
  assert.deepEqual(s.opened, [])
})
