// 설치 파일이 띄운 둘째 실행(`--close-for-install`)과 떠 있는 앱 사이의 이름 있는 파이프 계약(D903)을 진짜 파이프로 잰다.
import assert from 'node:assert/strict'
import net from 'node:net'
import { createRequire } from 'node:module'
import { test } from 'node:test'

const require = createRequire(import.meta.url)
const {
  FLAG,
  EXIT,
  hasCloseFlag,
  pipePath,
  waitForClose,
  connectCloseWaiter,
} = require('../src/close-for-install.js')

const SAMPLE_UUID = '12345678-9abc-4def-8012-3456789abcde'

test('hasCloseFlag reads --close-for-install only from arguments after argv[0]', () => {
  assert.equal(FLAG, '--close-for-install')
  assert.equal(hasCloseFlag(['Nabla.exe', '--close-for-install']), true)
  assert.equal(hasCloseFlag(['Nabla.exe', '--other', '--close-for-install']), true)
  assert.equal(hasCloseFlag(['--close-for-install']), false)
  assert.equal(hasCloseFlag(['Nabla.exe']), false)
  assert.equal(hasCloseFlag(null), false)
})

test('pipePath builds one shared path shape per OS and rejects non-UUID names', () => {
  assert.equal(pipePath(SAMPLE_UUID, { platform: 'win32' }), `\\\\.\\pipe\\nabla-close-${SAMPLE_UUID}`)
  assert.equal(pipePath(SAMPLE_UUID, { platform: 'linux', tmpdir: '/tmp' }), `/tmp/nabla-close-${SAMPLE_UUID}.sock`)
  for (const bad of ['', 'not-a-uuid', '../evil', '\\\\.\\pipe\\other', `${SAMPLE_UUID}-extra`, null, undefined, 123]) {
    assert.equal(pipePath(bad, { platform: 'win32' }), null, String(bad))
  }
})

test('connectCloseWaiter refuses non-UUID names without opening a socket', () => {
  let opened = 0
  const connect = () => { opened += 1; throw new Error('must not connect') }
  for (const data of [
    null,
    undefined,
    'string',
    {},
    { closeForInstall: '' },
    { closeForInstall: '../escape' },
    { closeForInstall: '\\\\.\\pipe\\nabla-close-evil' },
    { closeForInstall: '12345678-9abc-4def-8012-3456789abcdg' },
  ]) {
    assert.equal(connectCloseWaiter(data, { connect }), null)
  }
  assert.equal(opened, 0)
})

test('no running app acquires the lock and exits 0 immediately', async () => {
  let seen = null
  const code = await waitForClose((data) => {
    seen = data
    return true
  }, { connectMs: 500, closeMs: 500, graceMs: 500 })
  assert.equal(code, EXIT.closed)
  assert.equal(code, 0)
  assert.ok(seen && typeof seen.closeForInstall === 'string')
  assert.ok(pipePath(seen.closeForInstall))
})

test('the pipe is already listening when requestLock runs, and a peer that exits silently yields 0 after the grace wait', async () => {
  let socket = null
  const started = Date.now()
  const code = await waitForClose((data) => {
    const waiter = connectCloseWaiter(data, {
      connect: (target) => {
        socket = net.connect(target)
        return socket
      },
    })
    assert.ok(waiter)
    socket.on('connect', () => {
      // 앱이 끝날 때 OS 가 파이프를 끊는 모양을 그대로 낸다 — 아무 말도 보내지 않고 닫는다
      socket.destroy()
    })
    return false
  }, { connectMs: 2000, closeMs: 2000, graceMs: 80 })
  assert.equal(code, 0)
  assert.ok(Date.now() - started >= 60, 'waits the grace window before returning 0')
})

test('stays returns exit code 3 immediately', async () => {
  const code = await waitForClose((data) => {
    const waiter = connectCloseWaiter(data)
    assert.ok(waiter)
    waiter.stays()
    return false
  }, { connectMs: 2000, closeMs: 2000, graceMs: 500 })
  assert.equal(code, EXIT.stays)
  assert.equal(code, 3)
})

test('unknown returns exit code 1 immediately', async () => {
  const code = await waitForClose((data) => {
    const waiter = connectCloseWaiter(data)
    assert.ok(waiter)
    waiter.unknown()
    return false
  }, { connectMs: 2000, closeMs: 2000, graceMs: 500 })
  assert.equal(code, EXIT.unknown)
  assert.equal(code, 1)
})

test('timing out before anyone connects returns exit code 1', async () => {
  const code = await waitForClose(() => false, { connectMs: 50, closeMs: 2000, graceMs: 0 })
  assert.equal(code, EXIT.unknown)
  assert.equal(code, 1)
})

test('an app that is connected but does not close, such as one with an unanswered question, returns exit code 3', async () => {
  let socket = null
  const code = await waitForClose((data) => {
    connectCloseWaiter(data, {
      connect: (target) => {
        socket = net.connect(target)
        return socket
      },
    })
    return false
  }, { connectMs: 2000, closeMs: 60, graceMs: 0 })
  if (socket && !socket.destroyed) socket.destroy()
  assert.equal(code, EXIT.stays)
})
