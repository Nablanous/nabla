// 셸 → 백엔드 환경변수(D145 · D146) — `node --test desktop/test`. electron · desktop/node_modules 없이 돈다.
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import path from 'node:path'
import { test } from 'node:test'

const require = createRequire(import.meta.url)
const { backendEnv, backendExtra, flavorEnv, labsEnv, nablaNames } = require('../src/env.js')
const layout = require('../src/layout.js')
const flavors = require('../flavors.json')

test('inherited NABLA_* names are dropped whatever their case', () => {
  const env = backendEnv({ NABLA_DATABASE_URL: 'postgresql://u:p@h/db', nabla_mock: '1', Nabla_Root: 'C:/dev', KEEP: 'x' }, {})
  assert.deepEqual(env, { KEEP: 'x' })
})

test('the Electron switch that would turn python into node is dropped', () => {
  const env = backendEnv({ ELECTRON_RUN_AS_NODE: '1', KEEP: 'x' }, {})
  assert.deepEqual(env, { KEEP: 'x' })
})

test("the user's own variables reach the backend unchanged", () => {
  const base = {
    USERPROFILE: 'C:\\Users\\someone', APPDATA: 'C:\\Users\\someone\\AppData\\Roaming', CODEX_HOME: 'D:\\codex',
    KIMI_CODE_HOME: 'D:\\kimi', HTTPS_PROXY: 'http://proxy:8080', NODE_OPTIONS: '--max-old-space-size=4096',
  }
  assert.deepEqual(backendEnv(base, {}), base)
})

test('PYTHON* names pass through untouched (the bundled ._pth ignores them)', () => {
  const env = backendEnv({ PYTHONPATH: 'C:\\elsewhere', PYTHONHOME: 'C:\\py', PYTHONUTF8: '1' }, {})
  assert.deepEqual(env, { PYTHONPATH: 'C:\\elsewhere', PYTHONHOME: 'C:\\py', PYTHONUTF8: '1' })
})

test('the shell overrides a name once, whatever case the parent used', () => {
  const env = backendEnv({ Path: 'C:\\Windows', path: 'dup' }, { PATH: 'C:\\bundled;C:\\Windows' })
  assert.deepEqual(env, { PATH: 'C:\\bundled;C:\\Windows' })
})

test('serve is told every NABLA_* name the shell sets, taken from the keys', () => {
  const extra = { NABLA_ROOT: 'r', NABLA_CLI_HOME: 'c', NABLA_UI_DIST: 'd', NABLA_DEV_ORIGINS: '0', NABLA_MOCK: '1', OTHER: 'x' }
  assert.deepEqual(nablaNames(extra), ['NABLA_CLI_HOME', 'NABLA_DEV_ORIGINS', 'NABLA_MOCK', 'NABLA_ROOT', 'NABLA_UI_DIST'])
  assert.deepEqual(nablaNames(undefined), [])
})

// 판별 기본값과 PATH 다시 읽기 스위치(S19). 경로는 이 OS 의 path 로 짓는다 — CI 의 ubuntu · windows 가 같은 답을 낸다.
const ROOT = path.resolve('C:/Users/someone/AppData/Local/Nabla/data')
const DIST = path.resolve('C:/Users/someone/AppData/Local/Programs/nabla/resources/app/frontend/dist')
const SEED = path.resolve('C:/Users/someone/AppData/Local/Programs/nabla/resources/app/seed')
// startBackend 가 백엔드에 싣는 이름 전체 — main.js 처럼 판의 env 를 `extraEnv` 로 넘긴다
const shellExtra = (flavor, testMock = null, seed = SEED) =>
  backendExtra({ root: ROOT, dist: DIST, seed, extraEnv: flavorEnv(flavor, testMock) })

test('the release shell leaves usage polling to the data root setting', () => {
  assert.deepEqual(flavorEnv('release', null), {})
  // 백엔드가 받는 이름 전체에 폴링 스위치가 없다 — 그래서 뿌리의 `usage_poll`(Settings 의 토글)이 정한다
  assert.deepEqual(shellExtra('release'), {
    NABLA_ROOT: ROOT,
    NABLA_CLI_HOME: path.join(ROOT, '.cli-home'),
    NABLA_UI_DIST: DIST,
    NABLA_DEV_ORIGINS: '0',
    NABLA_PATH_REFRESH: '1',
    NABLA_DESKTOP_SHELL: '1',
    NABLA_SEED_DIR: SEED,
  })
  // 부모 환경에 남은 스위치(개발 셸의 `NABLA_USAGE_POLL=0`)도 닿지 않는다
  const env = backendEnv({ NABLA_USAGE_POLL: '0', KEEP: 'x' }, shellExtra('release'))
  assert.deepEqual(Object.keys(env).filter((k) => k.toUpperCase() === 'NABLA_USAGE_POLL'), [])
  assert.equal(env.KEEP, 'x')
})

test('test and dev shells turn usage polling off', () => {
  for (const flavor of ['test', 'dev']) {
    // 셸이 싣는 값은 '0' — 백엔드는 `0` · `false` · `off` · `no`(대소문자 무시)를 끔으로, 그 밖의 비지 않은 값을 강제 켬으로 읽는다
    assert.deepEqual(flavorEnv(flavor, null), { NABLA_USAGE_POLL: '0' }, flavor)
    const extra = shellExtra(flavor)
    assert.equal(extra.NABLA_USAGE_POLL, '0', flavor)
    // serve 가 표시해 벤더 CLI · 터미널 자식에서 벗긴다
    assert.ok(nablaNames(extra).includes('NABLA_USAGE_POLL'), flavor)
    assert.equal(backendEnv({ NABLA_USAGE_POLL: '1' }, extra).NABLA_USAGE_POLL, '0', flavor)
  }
  // 모르는 판은 이 기계에서 구운 판으로 본다(릴리스판은 러너에서만 굽는다) — 끄는 쪽이 안전하다
  for (const flavor of [undefined, '', 'Release']) {
    assert.deepEqual(flavorEnv(flavor, null), { NABLA_USAGE_POLL: '0' }, String(flavor))
  }
})

test('the test mock rides along only when asked', () => {
  // main.js 의 손잡이 — 시험 스위치가 없으면 false, 고르지 않았으면 null
  for (const none of [null, undefined, false]) {
    for (const flavor of ['test', 'dev']) {
      const env = flavorEnv(flavor, none)
      assert.ok(!('NABLA_MOCK' in env) && !('NABLA_MOCK_DELAY' in env), `${flavor} ${none}`)
    }
  }
  assert.deepEqual(flavorEnv('test', { delay: '35', from: 'env' }), { NABLA_USAGE_POLL: '0', NABLA_MOCK: '1', NABLA_MOCK_DELAY: '35' })
  // 릴리스판에는 시험 손잡이가 없다 — 넘어와도 싣지 않는다
  assert.deepEqual(flavorEnv('release', { delay: '35', from: 'file' }), {})
  // 씨앗이 없으면 NABLA_SEED_DIR 도 없다
  assert.deepEqual(nablaNames(shellExtra('test', { delay: '35' }, null)), ['NABLA_CLI_HOME', 'NABLA_DESKTOP_SHELL', 'NABLA_DEV_ORIGINS',
    'NABLA_MOCK', 'NABLA_MOCK_DELAY', 'NABLA_PATH_REFRESH', 'NABLA_ROOT', 'NABLA_UI_DIST', 'NABLA_USAGE_POLL'])
})

test('every shell marks its backend as shell-launched, with or without an engine layer', () => {
  // 백엔드는 이 표지가 있으면 내장 런타임으로 물러나지 않는다(D685 M2.5) — 층을 못 찾아 `engineEnv` 가 빈 설치본도 같다
  for (const flavor of ['release', 'test', 'dev']) {
    const extra = shellExtra(flavor)
    assert.equal(extra.NABLA_DESKTOP_SHELL, '1', flavor)
    assert.ok(nablaNames(extra).includes('NABLA_DESKTOP_SHELL'), flavor)
    assert.ok(!('NABLA_ENGINE_MANAGED' in extra), flavor)
    // 부모 환경에 남은 다른 값도 셸의 값이 이긴다
    assert.equal(backendEnv({ NABLA_DESKTOP_SHELL: '0' }, extra).NABLA_DESKTOP_SHELL, '1', flavor)
  }
})

test('the shell asks the backend to re-read the saved PATH', () => {
  for (const flavor of ['release', 'test', 'dev']) {
    const extra = shellExtra(flavor)
    // 백엔드는 정확히 '1' 일 때만 다시 읽는다 — 판을 가리지 않는다
    assert.equal(extra.NABLA_PATH_REFRESH, '1', flavor)
    // serve 가 표시해 자식(벤더 CLI · 터미널)에서 벗긴다 — 설치본의 스위치가 개발 체크아웃의 pytest · `nabla` 로 새지 않게
    assert.ok(nablaNames(extra).includes('NABLA_PATH_REFRESH'), flavor)
    const env = backendEnv({ Path: 'C:\\Windows', NABLA_PATH_REFRESH: '0' }, extra)
    assert.equal(env.NABLA_PATH_REFRESH, '1', flavor)
    // 셸은 스위치만 싣고 PATH 는 받은 그대로 넘긴다 — 병합은 백엔드 한 벌이다
    assert.deepEqual(Object.keys(env).filter((k) => k.toUpperCase() === 'PATH'), ['Path'], flavor)
    assert.equal(env.Path, 'C:\\Windows', flavor)
  }
})

test('each identity gives Labs its own folder and port, next to the data root', () => {
  const ids = [flavors.release, flavors.test, layout.DEV]
  assert.deepEqual(ids.map((id) => id.labsPort), [47600, 47601, 47602])
  assert.equal(new Set(ids.map((id) => layout.labsHome(id))).size, 3)
  for (const id of ids) {
    const home = layout.labsHome(id)
    assert.equal(path.dirname(home), path.dirname(layout.dataRoot(id)))
    assert.equal(path.basename(home), 'labs')
    const extra = backendExtra({ root: ROOT, dist: DIST, seed: null, extraEnv: labsEnv({ home, port: id.labsPort }) })
    assert.equal(extra.NABLA_LABS_HOME, home)
    assert.equal(extra.NABLA_LABS_PORT, String(id.labsPort))
    assert.ok(['NABLA_LABS_HOME', 'NABLA_LABS_PORT'].every((name) => nablaNames(extra).includes(name)))
  }
  // 포트를 모르는 옛 정체성은 아무것도 싣지 않는다 - 백엔드가 자기 기본값을 쓴다
  for (const port of [undefined, 0, 70000, '47600']) assert.deepEqual(labsEnv({ home: ROOT, port }), {})
  assert.deepEqual(labsEnv({ home: null, port: 47600 }), {})
})
