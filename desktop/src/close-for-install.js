'use strict'
// 설치 파일이 띄운 둘째 실행(`--close-for-install`)과 떠 있는 앱을 이름 있는 파이프 하나로 잇는다(D903).
// electron 을 import 하지 않는 순수 모듈이라 node 시험(`desktop/test/close-for-install.test.mjs`)이 진짜 파이프로 잰다.
const crypto = require('node:crypto')
const fs = require('node:fs')
const net = require('node:net')
const os = require('node:os')
const path = require('node:path')

const FLAG = '--close-for-install'
const EXIT = Object.freeze({ closed: 0, unknown: 1, stays: 3 })
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const CONNECT_WAIT_MS = 10_000
const CLOSE_WAIT_MS = 10 * 60 * 1000
const EXIT_GRACE_MS = 1_000

const hasCloseFlag = (argv) => Array.isArray(argv) && argv.slice(1).includes(FLAG)

function pipePath(id, { platform = process.platform, tmpdir = os.tmpdir() } = {}) {
  if (typeof id !== 'string' || !UUID.test(id)) return null
  return platform === 'win32' ? `\\\\.\\pipe\\nabla-close-${id}` : path.posix.join(tmpdir, `nabla-close-${id}.sock`)
}

function readToken(additionalData) {
  const id = additionalData && typeof additionalData === 'object' ? additionalData.closeForInstall : null
  return typeof id === 'string' && UUID.test(id) ? id : null
}

// 둘째 실행 쪽 — 파이프가 듣기 시작한 뒤에 락을 물어, 떠 있는 앱이 없으면 0, 붙은 앱이 말없이 끝나면 1초 뒤 0, stays 면 3, unknown 이면 1 이다.
// 아무도 붙지 않으면 앱이 답하지 못하는 것이라 1 이고, 붙은 앱이 끝내 닫히지 않으면 묻는 창에 답이 없는 것이라 3 이다(답 없이 끊지 않는다).
function waitForClose(requestLock, { connectMs = CONNECT_WAIT_MS, closeMs = CLOSE_WAIT_MS, graceMs = EXIT_GRACE_MS,
  platform = process.platform, tmpdir = os.tmpdir() } = {}) {
  const id = crypto.randomUUID()
  const target = pipePath(id, { platform, tmpdir })
  return new Promise((resolve) => {
    let settled = false
    let peer = null
    let timer = null
    const server = net.createServer()
    const finish = (code) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      if (peer && !peer.destroyed) peer.destroy()
      if (server.listening) server.close()
      if (platform !== 'win32') try { fs.rmSync(target, { force: true }) } catch {}
      resolve(code)
    }
    server.on('error', () => finish(EXIT.unknown))
    server.on('connection', (socket) => {
      if (peer || settled) { socket.destroy(); return }
      peer = socket
      clearTimeout(timer)
      timer = setTimeout(() => finish(EXIT.stays), closeMs)
      let received = ''
      socket.setEncoding('utf8')
      socket.on('data', (chunk) => { if (received.length < 64) received += chunk })
      socket.on('error', () => {})
      socket.on('close', () => {
        if (settled) return
        clearTimeout(timer)
        const word = received.trim()
        if (word === 'stays') return finish(EXIT.stays)
        if (word === 'unknown' || word !== '') return finish(EXIT.unknown)
        if (server.listening) server.close()
        timer = setTimeout(() => finish(EXIT.closed), graceMs)
      })
    })
    server.listen(target, () => {
      let locked
      try {
        locked = Boolean(requestLock({ closeForInstall: id }))
      } catch {
        return finish(EXIT.unknown)
      }
      if (locked) return finish(EXIT.closed)
      if (!peer && !settled) timer = setTimeout(() => finish(EXIT.unknown), connectMs)
    })
  })
}

// 떠 있는 앱 쪽 — UUID 꼴일 때만 파이프에 붙는다. 아무 말도 하지 않으면 앱이 끝날 때까지 붙어 있다.
function connectCloseWaiter(additionalData, { platform = process.platform, tmpdir = os.tmpdir(), connect = net.connect } = {}) {
  const target = pipePath(readToken(additionalData), { platform, tmpdir })
  if (!target) return null
  const socket = connect(target)
  socket.on('error', () => {})
  if (socket.unref) socket.unref()
  let sent = false
  const send = (word) => {
    if (sent) return
    sent = true
    try { if (!socket.destroyed) socket.end(`${word}\n`) } catch {}
  }
  return { stays: () => send('stays'), unknown: () => send('unknown') }
}

module.exports = { FLAG, EXIT, CONNECT_WAIT_MS, CLOSE_WAIT_MS, EXIT_GRACE_MS, hasCloseFlag, pipePath, waitForClose, connectCloseWaiter }
