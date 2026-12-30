// 공개물 위생 검사의 목록 배선과 거절 대조를 확인한다 - `node --test desktop/test/*.test.mjs`.
// 추적 파일의 금지어 목록은 아무의 이름도 담지 않는다 - 관리자의 식별자는 NABLA_RELEASE_FORBIDDEN_STRINGS 로 들어오므로, 거절 대조는 지어낸 식별자로 한다.
import assert from 'node:assert/strict'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'

import { FORBIDDEN_STRINGS_ENV, REPO, hygieneRules, hygieneScan, matchesUvVersion, stageAppLayer, walk } from '../scripts/lib.mjs'

const here = path.dirname(fileURLToPath(import.meta.url))
const HYGIENE = JSON.parse(fs.readFileSync(path.join(here, '..', 'release-hygiene.json'), 'utf8'))
// 지어낸 식별자 - 계정 이름 · 홈 경로 · 공백 든 이름 · 한글 실명 꼴
const SAMPLES = ['jdoe-sample', '/home/jdoe-sample', 'jay doe sample', '홍길동']
const LISTS = { forbiddenPaths: HYGIENE.forbidden_paths, forbiddenStrings: SAMPLES }

test('both staging steps require the exact uv version token from runtime.json', () => {
  const { uv } = JSON.parse(fs.readFileSync(path.join(here, '..', 'runtime.json'), 'utf8'))
  assert.ok(matchesUvVersion(`uv ${uv}\r\n`, uv))
  assert.ok(matchesUvVersion(`uv ${uv} (build metadata)`, uv))
  for (const output of [null, '', 'uv', `uv ${uv}0`, `uv ${uv}-rc1`, `uvx ${uv}`, `other uv ${uv}`]) {
    assert.equal(matchesUvVersion(output, uv), false)
  }
})

function tree(files) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-hygiene-test-'))
  for (const [rel, text] of Object.entries(files)) {
    fs.mkdirSync(path.dirname(path.join(root, rel)), { recursive: true })
    fs.writeFileSync(path.join(root, rel), text)
  }
  return root
}

test('the staging and package checks hand exactly those lists to the scan', () => {
  const stage = fs.readFileSync(path.join(here, '..', 'scripts', 'stage-app.mjs'), 'utf8')
  const build = fs.readFileSync(path.join(here, '..', 'scripts', 'build.mjs'), 'utf8')
  assert.match(stage, /const HYGIENE = hygieneRules\(\)/)
  assert.match(stage, /forbiddenPaths: HYGIENE\.forbidden_paths, forbiddenStrings: HYGIENE\.forbidden_strings/)
  assert.match(build, /const hygiene = hygieneRules\(\)/)
  assert.match(build, /forbiddenPaths: hygiene\.forbidden_paths/)
  assert.match(build, /forbiddenStrings: hygiene\.forbidden_strings/)
  for (const source of [stage, build]) assert.doesNotMatch(source, /release-hygiene\.json'\)\)/)
})

test('the identifiers come from the environment and are added to the tracked list', () => {
  assert.equal(FORBIDDEN_STRINGS_ENV, 'NABLA_RELEASE_FORBIDDEN_STRINGS')
  assert.ok(Array.isArray(HYGIENE.forbidden_strings))
  assert.deepEqual(hygieneRules({}), HYGIENE)
  const rules = hygieneRules({ [FORBIDDEN_STRINGS_ENV]: ' jdoe-sample , jay doe sample,,홍길동, jdoe-sample ' })
  assert.deepEqual(rules.forbidden_strings, [...new Set([...HYGIENE.forbidden_strings, 'jdoe-sample', 'jay doe sample', '홍길동'])])
  const { forbidden_strings: _added, ...rest } = rules
  const { forbidden_strings: _tracked, ...trackedRest } = HYGIENE
  assert.deepEqual(rest, trackedRest)
})

// 앱 층 목록의 실제 항목 - 파일을 자기 자신과 견주지 않고 글자로 붙든다. Del 의 `agents` 는 선택 항목이고 백엔드(Del 모듈 포함)는 필수 항목이다
const APP_LAYER = ['backend', 'migrations', 'alembic.ini', 'pyproject.toml', 'registry/model-catalog.json']
const OPTIONAL_APP_LAYER = ['agents']
// 우리 서버에서만 도는 것 - 바이트코드로도 싣지 않는다(D774, D897)
const LEFT_OUT = ['backend/connect_relay/insights_admin.py', 'backend/selection_build']

test('the app layer names its real entries and agents is the only optional one', () => {
  assert.deepEqual(HYGIENE.app_layer, APP_LAYER)
  assert.deepEqual(HYGIENE.optional_app_layer, OPTIONAL_APP_LAYER)
  assert.deepEqual(HYGIENE.left_out, LEFT_OUT)
  const missing = [...APP_LAYER, ...LEFT_OUT].filter((rel) => !fs.existsSync(path.join(REPO, rel)))
  assert.deepEqual(missing, [], 'a required app layer entry is not in this tree, so staging would stop')
})

test('staging reads both app layer lists from the hygiene rules', () => {
  const stage = fs.readFileSync(path.join(here, '..', 'scripts', 'stage-app.mjs'), 'utf8')
  assert.match(stage, /stageAppLayer\(src, app, HYGIENE, target\)/)
  assert.doesNotMatch(stage, /HYGIENE\.app_layer/)
})

// 지어낸 아카이브 트리 - 폴더 항목에는 파일 하나(백엔드에는 스테이징이 버리는 `.gitkeep` 도)를, 파일 항목은 그 파일을 둔다
function archivedTree({ without = [] } = {}) {
  const files = {}
  for (const rel of [...APP_LAYER, ...OPTIONAL_APP_LAYER]) {
    if (without.includes(rel)) continue
    if (path.extname(rel)) files[rel] = 'synthetic'
    else files[`${rel}/sample.txt`] = 'synthetic'
  }
  if (!without.includes('backend')) files['backend/.gitkeep'] = ''
  for (const rel of LEFT_OUT) if (!without.includes(rel) && !without.includes('backend')) files[path.extname(rel) ? rel : `${rel}/build.py`] = 'synthetic'
  return tree(files)
}

function stagedFiles(root) {
  return [...walk(root)].map((file) => path.relative(root, file).split(path.sep).join('/')).sort()
}

test('the app layer stages the optional entry when the archived tree has it', () => {
  const src = archivedTree()
  const app = path.join(src, '..', `${path.basename(src)}-app`)
  try {
    assert.deepEqual(stageAppLayer(src, app, HYGIENE), { staged: [...APP_LAYER, ...OPTIONAL_APP_LAYER], skipped: [] })
    assert.deepEqual(stagedFiles(app), ['agents/sample.txt', 'alembic.ini', 'backend/sample.txt', 'migrations/sample.txt',
      'pyproject.toml', 'registry/model-catalog.json'])
  } finally {
    fs.rmSync(src, { recursive: true, force: true })
    fs.rmSync(app, { recursive: true, force: true })
  }
})

test('a tree without agents still stages and skips only agents', () => {
  const src = archivedTree({ without: ['agents'] })
  const app = path.join(src, '..', `${path.basename(src)}-app`)
  try {
    assert.deepEqual(stageAppLayer(src, app, HYGIENE), { staged: APP_LAYER, skipped: ['agents'] })
    assert.ok(!fs.existsSync(path.join(app, 'agents')))
    assert.deepEqual(stagedFiles(app), ['alembic.ini', 'backend/sample.txt', 'migrations/sample.txt', 'pyproject.toml',
      'registry/model-catalog.json'])
  } finally {
    fs.rmSync(src, { recursive: true, force: true })
    fs.rmSync(app, { recursive: true, force: true })
  }
})

test('a file only another operating system uses stays out of the layer of this one', () => {
  const only = HYGIENE.left_out_on.win32
  assert.ok(only.length)
  for (const [platform, expected] of [[undefined, []], ['win32', []], ['darwin', only]]) {
    const src = archivedTree()
    const app = path.join(src, '..', `${path.basename(src)}-app`)
    try {
      for (const rel of only) fs.writeFileSync(path.join(src, rel), 'synthetic')
      stageAppLayer(src, app, HYGIENE, platform)
      assert.deepEqual(stagedFiles(app).filter((rel) => only.includes(rel)), expected, String(platform))
    } finally {
      fs.rmSync(src, { recursive: true, force: true })
      fs.rmSync(app, { recursive: true, force: true })
    }
  }
})

for (const rel of [...APP_LAYER, ...LEFT_OUT]) {
  test(`a missing required app layer entry stops staging: ${rel}`, () => {
    const src = archivedTree({ without: [rel] })
    const app = path.join(src, '..', `${path.basename(src)}-app`)
    try {
      assert.throws(() => stageAppLayer(src, app, HYGIENE), { code: 'ENOENT' })
    } finally {
      fs.rmSync(src, { recursive: true, force: true })
      fs.rmSync(app, { recursive: true, force: true })
    }
  })
}

test('an ordinary public tree is clean', () => {
  const root = tree({ 'backend/ok.py': 'print("hello")', 'frontend/dist/index.html': '<p>nabla</p>', 'agents/del/manifest.json': '{}' })
  try {
    assert.deepEqual(hygieneScan(root, LISTS), [])
  } finally { fs.rmSync(root, { recursive: true, force: true }) }
})

for (const rule of HYGIENE.forbidden_paths) {
  test(`a planted forbidden path fails the release scan: ${rule}`, () => {
    const rel = path.join('app', rule.replaceAll('*', 'sample'), 'marker.txt')
    const root = tree({ [rel]: 'synthetic public fixture' })
    try {
      assert.ok(hygieneScan(root, LISTS).some((hit) => hit.file === rel && hit.why === 'forbidden path'))
    } finally { fs.rmSync(root, { recursive: true, force: true }) }
  })
}

for (const [index, needle] of SAMPLES.entries()) {
  test(`a planted identifier fails the release scan in any case: ${index}`, () => {
    const root = tree({
      'assets/original.js': `console.log(${JSON.stringify(needle)})`,
      'assets/upper.js': `console.log(${JSON.stringify(needle.toUpperCase())})`,
      'assets/lower.js': `console.log(${JSON.stringify(needle.toLowerCase())})`,
    })
    try {
      const hits = hygieneScan(root, LISTS)
      for (const name of ['original', 'upper', 'lower']) {
        assert.ok(hits.some((hit) => hit.file === path.join('assets', `${name}.js`) && hit.why === `contains "${needle}"`))
      }
    } finally { fs.rmSync(root, { recursive: true, force: true }) }
  })
}

// 채팅 엔진 층(D659)만의 경로 규칙 - forbidden_paths 와 같은 맞춤(경로의 한 조각, 대소문자 무시)으로 엔진 층에만 건다
const ENGINE_RULES = ['*.map', '*.pdb', '.bin', '.pnpm', '.modules.yaml', '.pnpm-workspace-state-v1.json', '.npmrc', '.yarnrc', '.yarnrc.yml',
  '.git', 'claude-agent-sdk-*', 'claude.exe', 'userdata', 'server-runtime.json', '*.sqlite', '.nabla-managed.json']

test('the engine rules name what the chat engine layer never carries', () => {
  assert.deepEqual(HYGIENE.engine_forbidden_paths, ENGINE_RULES)
  assert.ok(!HYGIENE.engine_forbidden_paths.some((rule) => HYGIENE.forbidden_paths.includes(rule)), 'an engine rule repeats a rule for every layer')
  assert.match(HYGIENE._note, /engine_forbidden_paths/)
  // 관리자 식별자를 더해도 엔진 규칙은 그대로다
  assert.deepEqual(hygieneRules({ [FORBIDDEN_STRINGS_ENV]: 'jdoe-sample' }).engine_forbidden_paths, ENGINE_RULES)
})

for (const rule of ENGINE_RULES) {
  test(`a planted engine-only path fails the engine scan: ${rule}`, () => {
    const rel = path.join('server', 'node_modules', 'sample', rule.replaceAll('*', 'sample'), 'marker.txt')
    const root = tree({ [rel]: 'synthetic engine fixture' })
    try {
      const hits = hygieneScan(root, { forbiddenPaths: HYGIENE.engine_forbidden_paths, forbiddenStrings: [] })
      assert.ok(hits.some((hit) => hit.file === rel && hit.why === 'forbidden path'), JSON.stringify(hits))
    } finally { fs.rmSync(root, { recursive: true, force: true }) }
  })
}

test('the engine rules leave the bundled agent SDK and an ordinary engine layer alone', () => {
  // 서버 묶음은 SDK 의 JS 를 품는다 - 걸리는 것은 Claude Code 실행 파일을 담은 플랫폼 꾸러미다(엔진은 사람이 깐 claude 를 쓴다, D649)
  const root = tree({
    'node/node.exe': 'node', 'node/LICENSE': 'license',
    'server/apps/server/dist/bin.mjs': 'export {}',
    'server/node_modules/@anthropic-ai/claude-agent-sdk/package.json': '{}',
    'server/node_modules/node-pty/prebuilds/win32-x64/pty.node': 'native',
    'server/node_modules/@anthropic-ai/claude-agent-sdk-win32-x64/claude.exe': 'vendor binary',
  })
  try {
    const hits = hygieneScan(root, { forbiddenPaths: HYGIENE.engine_forbidden_paths, forbiddenStrings: [] })
    assert.deepEqual(hits.map((hit) => hit.file.split(path.sep).join('/')), ['server/node_modules/@anthropic-ai/claude-agent-sdk-win32-x64/claude.exe'])
  } finally { fs.rmSync(root, { recursive: true, force: true }) }
})

test('stage-engine scans the staged engine layer with the rules for every layer and the engine rules', () => {
  const stage = fs.readFileSync(path.join(here, '..', 'scripts', 'stage-engine.mjs'), 'utf8')
  assert.match(stage, /const hygiene = hygieneRules\(\)/)
  assert.match(stage, /forbiddenPaths: \[\.\.\.hygiene\.forbidden_paths, \.\.\.hygiene\.engine_forbidden_paths\]/)
  assert.match(stage, /forbiddenStrings: \[\.\.\.hygiene\.forbidden_strings, \.\.\.needles\]/)
})
