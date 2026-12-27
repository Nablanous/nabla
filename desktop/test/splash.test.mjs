// 셸의 기동 화면(`splash.js`) - `node --test desktop/test/*.test.mjs`. electron · desktop/node_modules 없이 돈다.
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { createRequire } from 'node:module'
import { test } from 'node:test'

const require = createRequire(import.meta.url)
const { NABLA_MARK_PATH, NABLA_MARK_VIEWBOX, splashPage } = require('../src/splash.js')
const MARK = JSON.parse(fs.readFileSync(new URL('../../frontend/src/assets/brand/nabla-mark.json', import.meta.url), 'utf8'))
const PREFIX = 'data:text/html;charset=utf-8,'

function html(url) {
  assert.ok(url.startsWith(PREFIX), url.slice(0, 60))
  const encoded = url.slice(PREFIX.length)
  assert.ok(!/[<>#\s]/.test(encoded), 'the document is percent-encoded')
  return decodeURIComponent(encoded)
}

test('the splash carries the official mark verbatim', () => {
  assert.equal(NABLA_MARK_VIEWBOX, MARK.viewBox.join(' '))
  assert.equal(NABLA_MARK_PATH, MARK.d)
  assert.ok(html(splashPage()).includes(
    `<svg viewBox="${MARK.viewBox.join(' ')}" width="52.76" height="44" fill="currentColor" role="img" aria-label="Nabla"><path d="${MARK.d}"/></svg>`))
})

test('the startup splash is the centered mark on white, with no words', () => {
  for (const page of [html(splashPage()), html(splashPage('')), html(splashPage('  \n '))]) {
    assert.match(page, /body\{[^}]*background:#ffffff[;}]/)
    assert.match(page, /body\{[^}]*align-items:center;justify-content:center[;}]/)
    assert.match(page, /body\{[^}]*-webkit-app-region:drag[;}]/)
    assert.match(page, /body\{[^}]*user-select:none[;}]/)
    assert.match(page, /svg\{color:#111113;animation:nabla-pulse /)
    assert.match(page, /@media \(prefers-reduced-motion:reduce\)\{svg\{animation:none\}\}/)
    assert.ok(!page.includes('Starting Nabla') && !page.includes('<p>'), 'the startup splash has no caption')
    assert.ok(page.endsWith('</svg></body></html>'), 'nothing follows the mark')
  }
})

test('a status line sits below the mark and its text is escaped', () => {
  const page = html(splashPage(`<x> & "y" 'z'`))
  assert.ok(page.includes('</svg><p>&#60;x&#62; &#38; &#34;y&#34; &#39;z&#39;</p></body>'), page.slice(-120))
  assert.ok(!page.includes('<x>'))
})
