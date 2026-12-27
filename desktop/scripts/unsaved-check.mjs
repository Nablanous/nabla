// 저장하지 않은 작업 보호의 실물 Electron 확인(D492) — node 시험은 가짜 electron 으로 순서와 접착을 재지만, Electron 이 실제로 어떻게 하는지는 못 잰다. 이 스크립트는
// 개발 Electron(`desktop/node_modules/electron`)으로 진짜 `preload.js`(샌드박스 + contextIsolation)와 진짜 `unsaved.js` 를 숨긴 창 둘에 올려 본다
// (`scripts/unsaved-check/main.cjs`). 설치본도 개발 실행의 데이터도 만지지 않는다(userData 는 임시 폴더) - 사람이 보는 창이 뜨지 않고 대화상자는 바꿔 끼운 것이다.
//
//   node desktop/scripts/unsaved-check.mjs [--electron <electron.exe>]
//
// Electron 실행 파일은 `npm ci`(`--ignore-scripts` 없이)가 받아 둔 것이다(없으면 `require('electron')` 이 캐시에서 풀어 둔다 - 캐시도 없으면 내려받는다). CI 는 스크립트를 끄고 설치하므로 여기서는
// 돌지 않는다 - 셸을 고친 사람이 손으로 돌린다.
// 확인하는 것: 샌드박스 preload 의 응답기가 화면의 async 응답을 id 로 돌려주는가 · 화면이 막은 새로고침이 `will-prevent-unload` 로 와 묻고 Discard 면 그 새로고침만
// 지나가며 Cancel 이면 페이지가 남는가 · 처리기가 없으면 막힌 닫기가 말없이 취소되는가(그래서 처리기가 필수다) · 끝내는 중이면 물음 없이 닫히는가.
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import fs from 'node:fs'
import { createRequire } from 'node:module'
import os from 'node:os'
import path from 'node:path'

import { DESKTOP, parseArgs } from './lib.mjs'

const args = parseArgs(process.argv.slice(2), { electron: null })
const require = createRequire(import.meta.url)

function electronPath() {
  if (typeof args.electron === 'string') return path.resolve(args.electron)
  try {
    return require(path.join(DESKTOP, 'node_modules', 'electron'))
  } catch (err) {
    throw new Error('Electron is not installed (desktop/node_modules/electron has no binary, a script-less `npm ci` skips it). ' +
      `Install it or pass --electron <path to electron.exe>. ${String(err && err.message).split('\n')[0]}`)
  }
}

const exe = electronPath()
assert.ok(fs.existsSync(exe), `no Electron binary at ${exe}`)
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-unsaved-run-'))
const out = path.join(tmp, 'result.json')
const env = { ...process.env, NABLA_UNSAVED_CHECK_OUT: out, NABLA_UNSAVED_CHECK_USER_DATA: path.join(tmp, 'user') }
delete env.ELECTRON_RUN_AS_NODE
console.log(`> ${exe} ${path.join(DESKTOP, 'scripts', 'unsaved-check')}`)
const res = spawnSync(exe, [path.join(DESKTOP, 'scripts', 'unsaved-check')], { env, stdio: 'inherit', timeout: 120_000 })
try {
  assert.equal(res.error, undefined, String(res.error))
  assert.ok(fs.existsSync(out), `the harness wrote no result (exit ${res.status})`)
  const { steps, error } = JSON.parse(fs.readFileSync(out, 'utf8'))
  assert.equal(error, null, `the harness failed: ${error}`)
  const check = (name, fn) => {
    fn(steps[name])
    console.log(`[unsaved-check] ok  ${name}`)
  }
  check('bridge', (s) => {
    assert.equal(s.respond, 'function')
    assert.ok(s.keys.includes('unsaved'))
  })
  check('clean', (s) => assert.deepEqual(s, { proceed: true, outcome: 'clean', log: ['query'], dialogs: 0 }))
  check('cancel', (s) => assert.deepEqual(s, { proceed: false, outcome: 'cancelled', log: ['query'], buttons: ['Save', 'Discard', 'Cancel'] }))
  check('discard', (s) => assert.deepEqual(s, { proceed: true, outcome: 'discarded', beforeFinish: ['query'], afterFinish: ['query', 'discard'] }))
  check('save', (s) => {
    assert.deepEqual([s.proceed, s.outcome, s.log, s.dirtyAfter], [true, 'saved', ['query', 'save'], false])
    assert.match(s.detail, /Installing the update restarts Nabla and would lose it\./)
  })
  check('reload', (s) => {
    assert.equal(s.outcome, 'reloaded')
    assert.equal(s.details.length, 1)
    assert.match(s.details[0], /Reloading now would lose it\./)
    assert.deepEqual([s.logAfter, s.dirtyAfter], [[], false])              // 새 문서다
  })
  check('reloadSave', (s) => assert.deepEqual(s, { outcome: 'reloaded', newDialogs: 1, dirtyAfter: false }))
  check('reloadCancel', (s) => assert.deepEqual(s, { marker: 'same page', dirty: true, newDialogs: 1 }))
  check('noHandler', (s) => assert.equal(s.closed, false))                 // 처리기가 없으면 닫기가 말없이 취소된다
  check('leaving', (s) => assert.deepEqual(s, { closed: true, newDialogs: 0 }))
  console.log('[unsaved-check] PASS')
} catch (err) {
  console.error(`[unsaved-check] FAIL ${err && err.message}`)
  process.exitCode = 1
} finally {
  try {
    fs.rmSync(tmp, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 })
  } catch {
    console.warn(`[unsaved-check] could not remove ${tmp} (Chromium may still hold it) - it is a temp folder`)
  }
}
