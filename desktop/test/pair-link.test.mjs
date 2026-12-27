// 페어링 링크(`pair-link.js`, D725) - 셸은 OS 가 넘긴 링크 하나를 화면이 가져갈 때까지 들고 있고, 앱 문서만 가져갈 수 있으며, 한 번 가져가면 사라진다.
// electron 없이 돈다(브리지는 가짜 ipcMain 으로 잰다).
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { test } from 'node:test'

const require = createRequire(import.meta.url)
const { CHANNELS, createPairLinkBridge, registerScheme } = require('../src/pair-link.js')

const DEVICE = `dev_${'a'.repeat(25)}7`
const LINK = `nabla-pair://relay/v1/${DEVICE}/K7QM4XT9`
const JOIN = `nabla-pair://join/v1/${DEVICE}/niv_${'Ab9_-'.repeat(8)}xyz`

function bridge({ sender = true } = {}) {
  const handlers = new Map()
  const sent = []
  const { receive, relaunchArgs } = createPairLinkBridge({
    ipcMain: { handle: (name, fn) => handlers.set(name, fn) },
    isAppSender: () => sender,
    send: (...args) => sent.push(args),
  })
  return { receive, relaunchArgs, sent, take: () => handlers.get(CHANNELS.take)({}) }
}

test('a link among the launch arguments is announced without its content and can be taken once', () => {
  const b = bridge()
  b.receive(['C:\\Nabla\\Nabla.exe', '--allow-file-access-from-files', '--', LINK])
  assert.deepEqual(b.sent, [[CHANNELS.arrived]])
  assert.equal(b.take(), LINK)
  assert.equal(b.take(), '')
})

test('a team invite is passed on the same way', () => {
  const b = bridge()
  b.receive(['C:\\Nabla\\Nabla.exe', '--', JOIN])
  assert.deepEqual(b.sent, [[CHANNELS.arrived]])
  assert.deepEqual(b.relaunchArgs(['--', JOIN]), ['--', JOIN])
  assert.equal(b.take(), JOIN)
})

test('a newer link replaces one that nobody took', () => {
  const b = bridge()
  const newer = LINK.replace('K7QM4XT9', 'K7QM4XT8')
  b.receive([LINK])
  b.receive([newer])
  assert.equal(b.take(), newer)
})

test('a restart passes on only a link that nobody took', () => {
  const b = bridge()
  const argv = ['--', LINK, '--user-data-dir=C:/Nabla Data']
  b.receive(argv)
  assert.deepEqual(b.relaunchArgs(argv), ['--', '--user-data-dir=C:/Nabla Data', LINK])   // 주소 뒤에 다른 인자가 오면 Electron 이 뜨지 않는다
  b.take()
  assert.deepEqual(b.relaunchArgs(argv), ['--', '--user-data-dir=C:/Nabla Data'])
})

test('anything that is not one whole link is ignored', () => {
  for (const arg of [
    'nabla-pair://v1/eyJlbmRwb2ludHMiOltdfQ',                         // Direct 코드
    `https://example.com/?next=${LINK}`,
    `${LINK}?relay=https://example.com`,
    `${LINK} --inspect`,
    `nabla-pair://relay/v1/${DEVICE}/K7QM4XT`,
    'nabla-pair://relay/v1/dev_short/K7QM4XT9',
    `${JOIN}x`,
    `${JOIN} --inspect`,
    JOIN.replace('join', 'enter'),
    '',
  ]) {
    const b = bridge()
    b.receive([arg])
    assert.deepEqual(b.sent, [], arg)
    assert.equal(b.take(), '', arg)
  }
})

test('only the app a person installed claims the links', () => {
  const claims = ({ isPackaged = true, flavor = 'release', switches = [] } = {}) => {
    const calls = []
    registerScheme({
      isPackaged,
      commandLine: { hasSwitch: (name) => switches.includes(name) },
      setAsDefaultProtocolClient: (...args) => calls.push(args),
    }, flavor)
    return calls
  }
  assert.deepEqual(claims(), [['nabla-pair', process.execPath, ['--']]])
  assert.deepEqual(claims({ isPackaged: false }), [])
  assert.deepEqual(claims({ flavor: 'test' }), [])
  assert.deepEqual(claims({ switches: ['user-data-dir'] }), [])   // 출시 점검이 사람의 PC 에서 띄운 앱
})

test('only the app document may take the link', () => {
  const b = bridge({ sender: false })
  b.receive([LINK])
  assert.throws(() => b.take(), /not allowed/)
})
