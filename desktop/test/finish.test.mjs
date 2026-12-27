// 설치 마무리의 뒷일(src/finish.js, D875) — 지시서가 남은 설치본만 백엔드보다 먼저 마저 하고, 안 되면 그대로 뜨며, 판마다 세 번까지만 해 본다.
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import fs from 'node:fs'
import { createRequire } from 'node:module'
import os from 'node:os'
import path from 'node:path'
import { afterEach, beforeEach, test } from 'node:test'

const require = createRequire(import.meta.url)
const { finishInstall, unfinished, ORDER, TRIES } = require('../src/finish.js')

let home, resources, said
beforeEach(() => {
  home = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-finish-'))
  resources = path.join(home, 'resources')
  fs.mkdirSync(resources)
  said = []
})
afterEach(() => fs.rmSync(home, { recursive: true, force: true }))

const log = { info: (...words) => said.push(['info', ...words]), warn: (...words) => said.push(['warn', ...words]) }
// 마무리하는 파이썬의 가짜 — `code` 로 끝나고, 0 이면 진짜처럼 지시서를 지운다
function runner(code, calls) {
  return (exe, args, options) => {
    calls.push({ exe, args, options })
    const child = Object.assign(new EventEmitter(), { stdout: new EventEmitter(), stderr: new EventEmitter(), kill: () => child.emit('close', null, 'SIGTERM') })
    if (code === 'hangs') return child
    setImmediate(() => {
      child.stderr.emit('data', 'what it said')
      if (code === 0) fs.rmSync(path.join(resources, ORDER))
      child.emit('close', code, null)
    })
    return child
  }
}
const finish = (run, extra = {}) => finishInstall({ resources, python: 'python.exe', note: path.join(home, 'note.json'), version: '1.2.3', log, run, ...extra })

test('an installation without an order starts nothing', async () => {
  const calls = []
  assert.equal(await finish(runner(0, calls)), false)
  assert.deepEqual([calls, said, fs.existsSync(path.join(home, 'note.json'))], [[], [], false])
})

test('an order left behind is carried out once, by the bundled Python and the script beside it', async () => {
  fs.writeFileSync(path.join(resources, ORDER), '{}')
  const calls = []
  assert.equal(await finish(runner(0, calls)), true)
  assert.deepEqual(calls.map(({ exe, args }) => [exe, args]), [['python.exe',
    ['-X', 'utf8', '-B', path.join(resources, 'app', 'backend', 'install_finish.py'), 'finish', resources]]])
  assert.equal(calls[0].options.windowsHide, true)
  assert.equal(await finish(runner(0, calls)), false)
  assert.equal(calls.length, 1)
})

test('a failure is logged with what the script said, and is tried again on a few later starts of this version only', async () => {
  fs.writeFileSync(path.join(resources, ORDER), '{}')
  const calls = []
  for (let i = 0; i < TRIES + 2; i++) assert.equal(await finish(runner(3, calls)), false)
  assert.equal(calls.length, TRIES)
  const mine = { resources, note: path.join(home, 'note.json') }
  assert.deepEqual([unfinished({ ...mine, version: '1.2.3' }), unfinished({ ...mine, version: '1.2.4' })], [false, true])
  const warned = said.filter(([level]) => level === 'warn')
  assert.equal(warned.length, TRIES)
  assert.match(warned[0][2].why, /ended with 3/)
  assert.equal(warned[0][2].said, 'what it said')
  await finish(runner(0, calls), { version: '1.2.4' })
  assert.equal(calls.length, TRIES + 1)
})

test('a script that hangs is ended, and one that cannot be started does not stop the app', async () => {
  fs.writeFileSync(path.join(resources, ORDER), '{}')
  assert.equal(await finish(runner('hangs', []), { timeoutMs: 20 }), false)
  assert.equal(await finish(() => { throw new Error('blocked') }), false)
  assert.match(said.at(-1)[2].why, /blocked/)
})
