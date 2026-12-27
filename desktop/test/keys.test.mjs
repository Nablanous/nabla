// 창의 키(D148) — 앱 메뉴 없이 셸이 받는 키와 페이지로 보내는 키. `node --test desktop/test/*.test.mjs`.
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { test } from 'node:test'

const require = createRequire(import.meta.url)
const { keyAction, nextZoom, ZOOM_MIN, ZOOM_MAX } = require('../src/keys.js')

const down = (key, mods = {}) => ({ type: 'keyDown', key, control: false, meta: false, alt: false, shift: false, ...mods })

test('zoom and full screen survive without a menu on Windows', () => {
  const win = { platform: 'win32' }
  assert.equal(keyAction(down('=', { control: true }), win), 'zoom-in')
  assert.equal(keyAction(down('+', { control: true, shift: true }), win), 'zoom-in')
  assert.equal(keyAction(down('-', { control: true }), win), 'zoom-out')
  assert.equal(keyAction(down('0', { control: true }), win), 'zoom-reset')
  assert.equal(keyAction(down('F11'), win), 'fullscreen')
})

test('reload, close and everything else go to the page', () => {
  const win = { platform: 'win32' }
  for (const k of [down('r', { control: true }), down('F5'), down('w', { control: true }), down('c', { control: true }),
    down('v', { control: true }), down('=', { control: true, alt: true }), down('0'), down('F12')]) {
    assert.equal(keyAction(k, win), null, JSON.stringify(k))
  }
  assert.equal(keyAction({ ...down('=', { control: true }), type: 'keyUp' }, win), null)
})

test('DevTools only in a dev run; macOS zooms with Cmd', () => {
  assert.equal(keyAction(down('F12'), { platform: 'win32', dev: true }), 'devtools')
  assert.equal(keyAction(down('=', { meta: true }), { platform: 'darwin' }), 'zoom-in')
  assert.equal(keyAction(down('=', { control: true }), { platform: 'darwin' }), null)
  assert.equal(keyAction(down('F11'), { platform: 'darwin' }), null)
})

test('zoom stays inside its range and resets to zero', () => {
  assert.equal(nextZoom(0, 'zoom-in'), 0.5)
  assert.equal(nextZoom(ZOOM_MAX, 'zoom-in'), ZOOM_MAX)
  assert.equal(nextZoom(ZOOM_MIN, 'zoom-out'), ZOOM_MIN)
  assert.equal(nextZoom(2.5, 'zoom-reset'), 0)
  assert.equal(nextZoom(Number.NaN, 'zoom-out'), -0.5)
})
