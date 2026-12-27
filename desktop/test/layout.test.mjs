// 셸의 자리(D145 · D659) — 격리 인수 실행의 손잡이 `NABLA_DESKTOP_TEST_ROOT` 는 시험 스위치가 있을 때만 userData 와 LOCALAPPDATA 아래의 자리를
// 스크래치 뿌리 아래로 옮긴다. `node --test desktop/test`. electron 없이 돈다.
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import path from 'node:path'
import { afterEach, test } from 'node:test'

const require = createRequire(import.meta.url)
const layout = require('../src/layout.js')
const flavors = require('../flavors.json')

const SCRATCH = path.resolve('C:/scratch/w8/accept/home')
const LOCAL = path.resolve('C:/Users/someone/AppData/Local')
const TEST = { testSwitch: true }
const knob = { NABLA_DESKTOP_TEST_ROOT: SCRATCH }

const savedLocal = process.env.LOCALAPPDATA
process.env.LOCALAPPDATA = LOCAL
afterEach(() => layout.useTestRoot(null, flavors.test, {}))          // 손잡이를 거둔다 — 다른 시험이 원래 자리를 본다
process.on('exit', () => {
  if (savedLocal === undefined) delete process.env.LOCALAPPDATA
  else process.env.LOCALAPPDATA = savedLocal
})

test('the knob is heard only with the test switch and an absolute path', () => {
  assert.equal(layout.testRoot(TEST, knob), SCRATCH)
  assert.equal(layout.testRoot({ testSwitch: false }, knob), null)                    // 릴리스판 · 개발 실행에는 스위치가 없다
  assert.equal(layout.testRoot({}, knob), null)
  assert.equal(layout.testRoot({ testSwitch: 'true' }, knob), null)
  assert.equal(layout.testRoot(null, knob), null)
  assert.equal(layout.testRoot(TEST, {}), null)
  assert.equal(layout.testRoot(TEST, { NABLA_DESKTOP_TEST_ROOT: '' }), null)
  assert.equal(layout.testRoot(TEST, { NABLA_DESKTOP_TEST_ROOT: 'scratch\\home' }), null)   // 상대 경로는 작업 폴더에 따라 다른 자리다
})

test('with the knob, the data root, the browser profile, the engine home and the Labs home move under <root>\\Local, and userData under <root>\\Roaming', () => {
  const before = [layout.dataRoot(flavors.test), layout.browserProfile(flavors.test), layout.engineHome(flavors.test), layout.labsHome(flavors.test)]
  assert.ok(before.every((p) => p.startsWith(LOCAL)), before.join(' '))
  assert.deepEqual(layout.useTestRoot(TEST, flavors.test, knob), { root: SCRATCH, userData: path.join(SCRATCH, 'Roaming', 'Nabla Test') })
  assert.equal(layout.dataRoot(flavors.test), path.join(SCRATCH, 'Local', 'Nabla Test', 'data'))
  assert.equal(layout.browserProfile(flavors.test), path.join(SCRATCH, 'Local', 'Nabla Test', 'browser'))
  assert.equal(layout.engineHome(flavors.test), path.join(SCRATCH, 'Local', 'Nabla Test', 'engine'))
  assert.equal(layout.labsHome(flavors.test), path.join(SCRATCH, 'Local', 'Nabla Test', 'labs'))
})

test('without the switch the knob changes nothing, and taking it away restores the real places', () => {
  assert.equal(layout.useTestRoot({ testSwitch: false }, flavors.release, knob), null)
  assert.equal(layout.dataRoot(flavors.release), path.join(LOCAL, 'Nabla', 'data'))
  layout.useTestRoot(TEST, flavors.test, knob)
  assert.equal(layout.useTestRoot(TEST, flavors.test, {}), null)
  assert.equal(layout.engineHome(flavors.test), path.join(LOCAL, 'Nabla Test', 'engine'))
})

// 작업 표시줄 · 알림의 앱 정체(D665) — 설치 프로그램이 바로가기에 적는 AUMID 는 정체성의 appId 다. 셸은 Windows 의 설치본에서만 같은 값을 건다.
test('the AppUserModelID is the identity\'s appId on Windows, and nothing for a dev run, another platform or a malformed appId', () => {
  assert.equal(layout.appUserModelId(flavors.release, 'win32'), 'io.github.nablanous.nabla')
  assert.equal(layout.appUserModelId(flavors.test, 'win32'), 'local.nabla.desktop.test')
  assert.equal(layout.appUserModelId(layout.DEV, 'win32'), null)                     // 개발 실행에는 바로가기가 없다
  assert.equal(layout.appUserModelId(flavors.release, 'darwin'), null)
  assert.equal(layout.appUserModelId(null, 'win32'), null)
  for (const appId of ['', 'has space', '.leading.dot', 'x'.repeat(129), 'back/slash', 'C:\\Nabla', 42]) {
    assert.equal(layout.appUserModelId({ appId }, 'win32'), null, String(appId))
  }
  assert.equal(layout.appUserModelId({ appId: 'x'.repeat(128) }, 'win32'), 'x'.repeat(128))
})

test('a packaged identity carries the appId the build puts in nablaDesktop, for every flavor', () => {
  const { configFor } = require('../scripts/builder-config.cjs')
  for (const name of Object.keys(flavors).filter((key) => !key.startsWith('_'))) {
    const meta = configFor(name).extraMetadata.nablaDesktop
    assert.equal(meta.appId, flavors[name].appId, name)
    assert.equal(configFor(name).appId, meta.appId, `${name}: the shortcut AUMID and the shell's AUMID are one value`)
    assert.equal(layout.appUserModelId(meta, 'win32'), flavors[name].appId, name)
  }
})

// 설치 파일의 FileDescription · 바로가기의 설명 · 제거 항목의 Comments 는 electron-builder 가 메타데이터의 description 으로 적는다 —
// 개발자용 셸 문장이 아니라 그 정체성의 이름으로 시작하는 짧은 제품 설명이어야 한다(APP F2 에서 설치한 앱으로 확인)
test('the installer and its shortcuts describe each identity in a few words, not with the shell package sentence', () => {
  const { configFor } = require('../scripts/builder-config.cjs')
  const shellSentence = require('../package.json').description
  for (const name of Object.keys(flavors).filter((key) => !key.startsWith('_'))) {
    const { description, productName } = configFor(name).extraMetadata
    assert.equal(productName, flavors[name].productName, name)
    assert.ok(description.startsWith(`${productName} `), `${name}: ${description}`)
    assert.ok(description.length <= 40, `${name}: ${description.length} characters`)
    assert.doesNotMatch(description, /[:;,.]/, name)
    assert.notEqual(description, shellSentence, name)
  }
})
