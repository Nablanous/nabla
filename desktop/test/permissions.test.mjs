// 창의 권한 판정(S18 · D156 · D840) — 앱 출처의 클립보드 쓰기와 알림, 앱 문서의 마이크만 허락한다. Chat 은 앱 문서 안의 네이티브 런타임이다(D685 M3).
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import test from 'node:test'

const require = createRequire(import.meta.url)
const { permitted, ALLOWED } = require('../src/permissions.js')
const APP = 'http://127.0.0.1:47217'
const ENGINE = 'http://127.0.0.1:47221'
const OTHERS = ['clipboard-read', 'geolocation', 'midi', 'midiSysex', 'hid', 'serial', 'usb', 'fullscreen', 'openExternal',
  'pointerLock', 'keyboardLock', 'display-capture', 'idle-detection', 'unknown']

test('the app document may write to the clipboard', () => {
  assert.equal(permitted('clipboard-sanitized-write', `${APP}/`, APP), true)
  assert.equal(permitted('clipboard-sanitized-write', `${APP}/?tab=org#x`, APP), true)
  assert.equal(permitted('clipboard-sanitized-write', APP, APP), true)          // 확인 처리기는 출처만 준다
})

test('the app document may show notifications', () => {
  assert.equal(permitted('notifications', `${APP}/`, APP), true)
  assert.equal(permitted('notifications', `${APP}/?tab=chat#x`, APP), true)
  assert.equal(permitted('notifications', APP, APP), true)                       // 확인 처리기는 출처만 준다
})

test('the app document may use the microphone, and only the microphone', () => {
  const request = (mediaTypes, more = {}) => permitted('media', `${APP}/`, APP, { isMainFrame: true, securityOrigin: `${APP}/`, mediaTypes, ...more })
  const check = (mediaType, more = {}) => permitted('media', APP, APP, { isMainFrame: true, securityOrigin: `${APP}/`, mediaType, ...more })
  assert.equal(request(['audio']), true)
  assert.equal(check('audio'), true)
  // 카메라가 섞이거나 무엇인지 모르면 거절한다
  for (const types of [['video'], ['audio', 'video'], [], undefined, ['screen']]) assert.equal(request(types), false, JSON.stringify(types))
  for (const type of ['video', 'unknown', undefined]) assert.equal(check(type), false, String(type))
  assert.equal(permitted('media', `${APP}/`, APP), false)
  // 앱 출처의 주소를 쓰는 하위 프레임(대화 속 에이전트의 HTML) - 확인 처리기에는 주 프레임으로 오고 출처만 비어 있다
  assert.equal(request(['audio'], { isMainFrame: false }), false)
  assert.equal(request(['audio'], { securityOrigin: '' }), false)
  assert.equal(check('audio', { securityOrigin: '' }), false)
  assert.equal(check('audio', { securityOrigin: `${ENGINE}/` }), false)
  assert.equal(permitted('media', `${ENGINE}/`, APP, { isMainFrame: true, mediaTypes: ['audio'] }), false)
  assert.equal(permitted('media', `${APP}/`, null, { isMainFrame: true, mediaTypes: ['audio'] }), false)
})

test('everything else is refused', () => {
  for (const p of OTHERS) {
    assert.equal(permitted(p, `${APP}/`, APP, { isMainFrame: true, mediaTypes: ['audio'] }), false, p)
  }
})

test('only the app origin, and never before the backend is up', () => {
  for (const p of ['clipboard-sanitized-write', 'notifications']) {
    assert.equal(permitted(p, 'http://127.0.0.1:47218/', APP), false, p)
    assert.equal(permitted(p, 'http://localhost:47217/', APP), false, p)
    assert.equal(permitted(p, 'https://example.com/', APP), false, p)
    assert.equal(permitted(p, 'data:text/html,hi', APP), false, p)
    assert.equal(permitted(p, 'not a url', APP), false, p)
    assert.equal(permitted(p, `${APP}/`, null), false, p)
  }
})

test('the engine origin gets nothing: no engine frame is left in the app window', () => {
  assert.deepEqual([...ALLOWED], ['clipboard-sanitized-write', 'notifications'])
  for (const p of ['clipboard-sanitized-write', 'notifications', ...OTHERS]) {
    assert.equal(permitted(p, `${ENGINE}/thread/1`, APP), false, p)
    assert.equal(permitted(p, `${ENGINE}/`, APP), false, p)
  }
})
