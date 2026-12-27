// 맥 앱의 짓기(D832)가 Windows 판과 갈라지지 않는가 - 같은 판의 파이썬 · Node, 같은 잠금의 인자, 같은 정체성과 fuse. 짓지는 않는다: 진짜 짓기와 실행은 `mac-app.yml` 이 한다.
// 서명과 봉인은 `tests/surface/test_mac_seal.py` 가 잰다. `node --test desktop/test/mac-build.test.mjs`.
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import fs from 'node:fs'
import { createRequire } from 'node:module'
import path from 'node:path'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'

import { EXPORT_ARGS, INSTALL_ARGS, SPEC } from '../scripts/mac/lib.mjs'
import { PTH, STRIP } from '../scripts/mac/stage-runtime.mjs'

const require = createRequire(import.meta.url)
const { configFor } = require('../scripts/builder-config.cjs')
const { artifactFor, macConfigFor } = require('../scripts/mac/builder-config.cjs')
const RUNTIME = require('../runtime.json')
const FLAVORS = require('../flavors.json')
const { _note, ...RIGHTS } = require('../scripts/mac/entitlements.json')
const source = (name) => fs.readFileSync(new URL(`../scripts/${name}`, import.meta.url), 'utf8')
const HEX = /^[0-9a-f]{64}$/
const DESKTOP = fileURLToPath(new URL('..', import.meta.url)).replace(/[\\/]$/, '')

test('both builds carry the same Python and Node', () => {
  assert.equal(SPEC.python.version, RUNTIME.python.version)
  const tag = RUNTIME.python.url.match(/\/download\/(\d+)\//)[1]
  const base = `https://github.com/astral-sh/python-build-standalone/releases/download/${tag}/cpython-${RUNTIME.python.version}%2B${tag}-`
  assert.equal(SPEC.python.url, `${base}aarch64-apple-darwin-install_only_stripped.tar.gz`)
  assert.equal(SPEC.host_python['linux-x64'].version, RUNTIME.python.version)
  assert.equal(SPEC.host_python['linux-x64'].url, `${base}x86_64-unknown-linux-gnu-install_only_stripped.tar.gz`)
  assert.equal(SPEC.node.version, RUNTIME.node.version)
  const name = `node-v${RUNTIME.node.version}-darwin-arm64`
  assert.equal(SPEC.node.url, `https://nodejs.org/dist/v${RUNTIME.node.version}/${name}.tar.gz`)
  assert.deepEqual(SPEC.node.members, [`${name}/bin/node`, `${name}/LICENSE`])
  for (const [platform, { url, member, sha256 }] of Object.entries(SPEC.rcodesign).filter(([key]) => key !== 'version')) {
    assert.ok(url.startsWith(`https://github.com/indygreg/apple-platform-rs/releases/download/apple-codesign%2F${SPEC.rcodesign.version}/`), platform)
    assert.ok(member.startsWith(`apple-codesign-${SPEC.rcodesign.version}-`), platform)
    assert.match(sha256, HEX)
  }
  for (const pin of [SPEC.python.sha256, SPEC.host_python['linux-x64'].sha256, SPEC.node.sha256, SPEC.node.exe_sha256]) assert.match(pin, HEX)
})

test('both builds take the same packages out of the lock', () => {
  const listed = (text, name) => JSON.parse(text.match(new RegExp(`^const ${name} = (\\[.*\\])$`, 'm'))[1].replace(/'/g, '"'))
  assert.deepEqual(listed(source('stage-runtime.mjs'), 'EXPORT_ARGS'), EXPORT_ARGS)
  assert.deepEqual(listed(source('stage-app.mjs'), 'EXPORT_ARGS'), EXPORT_ARGS)
  assert.deepEqual(listed(source('stage-runtime.mjs'), 'INSTALL_ARGS'), INSTALL_ARGS)
})

test('the Python layer drops what the Windows one drops, and is found beside the app layer', () => {
  const windows = source('stage-runtime.mjs').match(/^const STRIP = \[([\s\S]*?)^\]$/m)[1].match(/'[^']+'/g).map((item) => item.slice(1, -1))
  // Windows 에만 있는 것: DLL · Tcl · 머리 파일 · 콘솔 런처의 폴더, 그리고 맥의 압축 파일에 처음부터 없는 `Lib/test` · `Lib/msilib`
  const only = windows.filter((item) => item.startsWith('Lib/') && !STRIP.includes(item))
  assert.deepEqual(only, ['Lib/test', 'Lib/msilib'])
  assert.deepEqual([PTH[0], PTH.at(-2), PTH.at(-1)], ['python312.zip', '../app', ''])
  assert.equal(SPEC.python.pth, 'python3.12._pth')
})

test('the mac app has the identity, the shell, the layers and the fuses of the Windows one', () => {
  for (const name of ['test', 'release']) {
    const [mac, windows] = [macConfigFor(name), configFor(name)]
    for (const key of ['appId', 'productName', 'electronFuses']) assert.deepEqual(mac[key], windows[key], `${name} ${key}`)
    // 패키지에 실리는 것도 같고, 맥에는 새 판을 받는 길이 하나 더 적힌다 - 서명한 앱만 `install` 이다
    const { updates, ...identity } = mac.extraMetadata.nablaDesktop
    assert.deepEqual({ ...mac.extraMetadata, nablaDesktop: identity }, windows.extraMetadata, name)
    assert.ok(updates === SPEC.updates && ['page', 'install'].includes(updates), updates)
    assert.deepEqual(mac.extraResources.filter(({ to }) => to !== 'app-update.yml'), windows.extraResources)
    for (const key of ['win', 'nsis', 'beforePack', 'artifactName']) assert.ok(!(key in mac), key)
    assert.notEqual(mac.directories.output, windows.directories.output)
    // 서명은 seal.py 가, 올리기는 사람이 한다 - electron-builder 는 둘 다 하지 않는다
    assert.deepEqual([mac.publish, mac.mac.identity], [null, null])
    assert.deepEqual(mac.mac.target, [{ target: 'dir', arch: ['arm64'] }])
    assert.deepEqual(mac.mac.electronLanguages, windows.win.electronLanguages)
    assert.equal(mac.mac.minimumSystemVersion, SPEC.minimum_system)
    assert.equal(artifactFor(FLAVORS[name].name), `${FLAVORS[name].name}-mac-arm64.zip`)
  }
})

// 무엇이 app.asar 에 드는가를 electron-builder 자신의 규칙으로 잰다. 설정의 글자만 봐서는 모른다 - `win.files` 에 제외 하나만 적자 builder 는 그것을 "나머지 전부" 로 읽어
// 스테이징과 엔진의 소스까지 `desktop/` 을 통째로 실었다(설치 파일이 604 MB 가 됐다)
function shellFiles(config, platform) {
  const { doMergeConfigs } = require('app-builder-lib/out/util/config/config')
  const { getMainFileMatchers } = require('app-builder-lib/out/fileMatcher')
  const merged = doMergeConfigs([structuredClone(config)])
  const info = { config: merged, projectDir: DESKTOP, buildResourcesDir: merged.directories.buildResources, isPrepackedAppAsar: false, debugLogger: { isEnabled: false } }
  const matchers = getMainFileMatchers(DESKTOP, path.join(DESKTOP, 'packed'), (text) => text, merged[platform], { info }, path.join(DESKTOP, merged.directories.output), false)
  const taken = matchers.map((matcher) => matcher.createFilter())
  const passes = (rel, folder) => taken.some((take) => take(path.join(DESKTOP, rel), { isDirectory: () => folder }))
  const tracked = execFileSync('git', ['ls-files', '-z', '--', '.'], { cwd: DESKTOP, encoding: 'utf8' }).split('\0').filter(Boolean)
  // 짓는 기계의 이 폴더에 함께 있는 것들
  const beside = ['staging/python/python.exe', 'staging/app/backend/app.py', 'build/engine/src/apps/server/src/bin.ts', 'release/test/win-unpacked/ffmpeg.dll', 'node_modules/electron/index.js']
  return { all: tracked, packed: [...tracked, ...beside].filter((rel) => rel.split('/').every((_, i, parts) => passes(parts.slice(0, i + 1).join('/'), i < parts.length - 1))).sort() }
}

test('the app installs its updates by itself exactly when an Apple team signs it', () => {
  // macOS 는 인증서로 서명한 앱만 갈아 끼운다. 서명한 앱이 내려받는 쪽만 열면 사람이 판마다 손으로 받는다
  assert.ok(SPEC.team === null || /^[0-9A-Z]{10}$/.test(SPEC.team), String(SPEC.team))
  assert.equal(SPEC.updates, SPEC.team ? 'install' : 'page')
})

test('app.asar holds the shell and nothing else, and only the mac app holds its menu', () => {
  for (const name of ['test', 'release']) {
    const { all, packed } = shellFiles(configFor(name), 'win')
    assert.deepEqual(packed, all.filter((rel) => rel === 'package.json' || rel.startsWith('src/')).sort(), name)
    const mac = shellFiles(macConfigFor(name), 'mac').packed
    assert.deepEqual(mac.filter((rel) => !packed.includes(rel)), all.filter((rel) => rel.startsWith('mac/')))
    assert.deepEqual(packed.filter((rel) => !mac.includes(rel)), [])
    assert.ok(packed.includes('src/main.js') && mac.includes('mac/menu.js'))
  }
})

test('only the app people use takes nabla-pair links', () => {
  assert.equal(macConfigFor('test').protocols, undefined)
  assert.deepEqual(macConfigFor('release').protocols.flatMap(({ schemes }) => schemes), ['nabla-pair'])
})

test('every hardened runtime right is one we chose, for a program that exists', () => {
  const given = (at) => Object.keys(Object.entries(RIGHTS).find(([pattern]) => new RegExp(`^(?:${pattern})$`).test(at))?.[1] ?? {}).map((right) => right.replace('com.apple.security.', ''))
  const helper = (kind) => `Frameworks/Nabla Helper${kind}.app/Contents/MacOS/Nabla Helper${kind}`
  assert.deepEqual(given('MacOS/Nabla'), ['automation.apple-events', 'cs.allow-jit', 'device.audio-input', 'device.camera'])
  assert.deepEqual(given(helper('')), ['cs.allow-jit', 'device.audio-input', 'device.camera'])
  for (const kind of [' (GPU)', ' (Plugin)', ' (Renderer)']) assert.deepEqual(given(helper(kind)), ['cs.allow-jit'], kind)
  assert.deepEqual(given('Resources/engine/node/node'), ['cs.allow-jit'])
  for (const at of ['Resources/python/python3.12', 'Frameworks/Squirrel.framework/Versions/A/Resources/ShipIt', 'Resources/engine/node/other']) assert.deepEqual(given(at), [], at)
  // 라이브러리 검증을 끄는 것은 ad hoc 서명에만 필요해 seal.py 가 더한다. 나머지 셋은 어느 판에도 주지 않는다
  for (const right of ['disable-library-validation', 'allow-unsigned-executable-memory', 'allow-dyld-environment-variables', 'get-task-allow']) assert.ok(!JSON.stringify(RIGHTS).includes(right), right)
  assert.ok(_note)
})
