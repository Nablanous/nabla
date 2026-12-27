// 설치 파일의 앱 묶음(D875) - 덩어리의 약속. 지은 묶음이 정말 그 차례인지는 packApp 이 묶음을 읽어 보고, 풀어서 마무리하면 원래 폴더가 되는지는 굽기의 끝에서
// installer-check.mjs 가 본다. `node --test desktop/test/*.test.mjs`
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { test } from 'node:test'

const require = createRequire(import.meta.url)
const { layoutOf } = require('../scripts/app-archive.cjs')

const BACKEND = ['_winpair.py', 'app_seed.py', 'main.py', 'updates.py', 'executor/dag.py', 'selection/x.pyc'].map((name) => `resources/app/backend/${name}`)
const FILES = [
  'Nabla.exe', 'chrome_100_percent.pak', 'ffmpeg.dll', 'icudtl.dat', 'LICENSES.chromium.html', 'resources.pak', 'v8_context_snapshot.bin',
  'resources/app.asar', 'resources/finish.json', 'resources/elevate.exe',
  'resources/app/.nabla-app.json', 'resources/app/backend/logos/a.png', 'resources/app/licenses/THIRD_PARTY_LICENSES.md', 'resources/app/pyproject.toml',
  'resources/app/seed/seed-manifest.json', 'resources/app/registry/people.json', ...BACKEND,
  'resources/app/frontend/dist/.nabla-br-meta.json', 'resources/app/frontend/dist/index.html', 'resources/app/frontend/dist/assets/main-0123abcd.js',
  'resources/app/frontend/dist/assets/main-0123abcd.css', 'resources/app/frontend/dist/assets/office-0123abcd.wasm', 'resources/app/frontend/dist/assets/cpp-0123abcd.json',
  'resources/engine/.nabla-engine.json', 'resources/engine/node/node.exe', 'resources/engine/server/apps/server/dist/bin.mjs',
  'resources/engine/server/node_modules/x/index.js', 'resources/engine/server/node_modules/x/pty.node', 'resources/engine/server/package.json',
  'resources/python/.nabla-runtime.json', 'resources/python/python.exe', 'resources/python/python312.zip', 'resources/python/Lib/site-packages/a/x.py',
]
const blocks = layoutOf(FILES)
const blockOf = (rel) => blocks.find((block) => block.files.includes(rel)).name
// 7-Zip 이 실제로 놓는 차례 - 필터가 없는 덩어리가 넣은 차례로 먼저, BCJ2 는 넣은 차례의 거꾸로 뒤에 서고, 한 덩어리 안은 이름순이다
const filtered = (block) => block.how.includes('-mf=BCJ2')
const packed = [...blocks.filter((block) => !filtered(block)), ...blocks.filter(filtered).reverse()]
  .flatMap((block) => [...block.files].sort((a, b) => a.toLowerCase().localeCompare(b.toLowerCase(), 'en')))

test('every file is carried once, and the order to finish comes last', () => {
  assert.deepEqual([...packed].sort(), [...FILES].sort())
  assert.equal(packed.at(-1), 'resources/finish.json', 'a file that is unpacked after it could be missing without a word (assets/unpack.nsh)')
})

test('what changes with every version shares no block with what does not', () => {
  const changing = {
    engine: ['resources/engine/.nabla-engine.json', 'resources/engine/server/apps/server/dist/bin.mjs', 'resources/engine/server/package.json'],
    screens: ['resources/app/frontend/dist/.nabla-br-meta.json', 'resources/app/frontend/dist/index.html', 'resources/app/frontend/dist/assets/main-0123abcd.css',
      'resources/app/frontend/dist/assets/main-0123abcd.js'],
    // 판 번호가 적힌 것들 - 다른 것과 섞이면 그 뒤가 판마다 다시 실린다
    stamps: ['resources/app.asar', 'resources/app/.nabla-app.json', 'resources/app/licenses/THIRD_PARTY_LICENSES.md', 'resources/app/pyproject.toml',
      'resources/app/seed/seed-manifest.json', 'resources/python/.nabla-runtime.json'],
    app: ['resources/app/registry/people.json'],
    // 실행 파일은 끝에 판이 박힌다 - 뒤에 다른 파일이 서면 그것까지 다시 받는다
    shell: ['Nabla.exe', 'resources/finish.json'],
  }
  for (const [name, files] of Object.entries(changing)) {
    assert.deepEqual([...blocks.find((block) => block.name === name).files].sort(), [...files].sort(), `the ${name} block holds something else`)
  }
})

test('a release that changes a few modules leaves most of the backend where it is', () => {
  assert.deepEqual(BACKEND.map(blockOf), ['modules a-g', 'modules a-g', 'modules h-p', 'modules q-z', 'folders a-e', 'folders f-z'])
})

test('code goes through the filter for code, and Node lies next to the data it repeats', () => {
  for (const block of blocks) {
    for (const rel of block.files) if (/\.(?:exe|dll|pyd|node)$/.test(rel)) assert.ok(block.how.includes('-mf=BCJ2'), `${rel} is in ${block.name}`)
  }
  assert.equal(blockOf('icudtl.dat'), blockOf('resources/engine/node/node.exe'))
})

test('compressed files are stored, and the same input always gives the same bytes', () => {
  assert.equal(blockOf('resources/app/backend/logos/a.png'), 'stored')
  for (const { name, how } of blocks) {
    // 스레드 수를 기계에 맡기면 코어 수에 따라 바이트가 달라져, 바뀌지 않은 덩어리도 다시 받는다
    assert.ok(how.some((flag) => /^-mmt=\d+$/.test(flag)), `${name} leaves the number of threads to the computer`)
    assert.ok(how.includes('-mtm=off') && how.includes('-mta=off') && how.includes('-ms=on'), name)
  }
})
