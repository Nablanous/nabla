// 화면 묶음의 미리 압축(lib.mjs 의 precompressBundle)과 `.br` 을 푼 바이트로 재는 위생 검사 - `node --test desktop/test/*.test.mjs`.
import assert from 'node:assert/strict'
import crypto from 'node:crypto'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { test } from 'node:test'
import zlib from 'node:zlib'

import { PRECOMPRESS_META, PREVIEW_FONTS, dropPreviewFonts, hygieneScan, precompressBundle, walk } from '../scripts/lib.mjs'

function tree(files) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-precompress-test-'))
  for (const [rel, body] of Object.entries(files)) {
    fs.mkdirSync(path.dirname(path.join(root, rel)), { recursive: true })
    fs.writeFileSync(path.join(root, rel), body)
  }
  return root
}

const listed = (root) => [...walk(root)].map((file) => path.relative(root, file).split(path.sep).join('/')).sort()

test('the screen bundle keeps a smaller .br in place of each compressible file and leaves the rest as built', async () => {
  const big = 'export const value = 1;\n'.repeat(200)
  const random = crypto.randomBytes(4096)
  const root = tree({
    'index.html': `<!doctype html>${'<p>nabla</p>'.repeat(200)}`,
    'third-party-licenses.json': JSON.stringify({ entries: Array(200).fill('x') }),
    'assets/main-0123abcd.js': big,
    'assets/tiny-0123abcd.js': 'export {}',
    'assets/style-0123abcd.css': 'a{color:red}\n'.repeat(200),
    'assets/office-0123abcd.wasm': big,
    'assets/NotoSansSC-Regular-0123abcd.otf': big,
    'assets/Carlito-Bold-0123abcd.ttf': big,
    'assets/LiberationSans-Regular-0123abcd.ttf': big,
    'assets/LICENSE_LIBERATION-0123abcd': big,
    'assets/shiki/cpp-0123abcd.json': big,
    'assets/noise-0123abcd.js': random,
    'assets/font-0123abcd.woff2': big,
    'assets/icon-0123abcd.png': big,
  })
  try {
    const packed = await precompressBundle(root)
    assert.equal(packed.candidates, 7)
    assert.equal(packed.replaced, 6, 'the incompressible script stays as built')
    assert.deepEqual(listed(root), [
      PRECOMPRESS_META,
      'assets/Carlito-Bold-0123abcd.ttf.br',
      'assets/LICENSE_LIBERATION-0123abcd',
      'assets/LiberationSans-Regular-0123abcd.ttf',
      'assets/NotoSansSC-Regular-0123abcd.otf.br',
      'assets/font-0123abcd.woff2',
      'assets/icon-0123abcd.png',
      'assets/main-0123abcd.js.br',
      'assets/noise-0123abcd.js',
      'assets/office-0123abcd.wasm.br',
      'assets/shiki/cpp-0123abcd.json.br',
      'assets/style-0123abcd.css.br',
      'assets/tiny-0123abcd.js',
      'index.html',
      'third-party-licenses.json',
    ])
    const stored = fs.readFileSync(path.join(root, 'assets', 'main-0123abcd.js.br'))
    assert.equal(zlib.brotliDecompressSync(stored).toString('utf8'), big)
    assert.ok(packed.storedBytes < packed.rawBytes)
    // 크기 표 - 바꾼 파일마다 [.br 바이트, 푼 바이트], 원래 경로로. 백엔드가 br 을 받지 않는 클라이언트의 HEAD 에 풀지 않고 크기를 적는다
    const meta = JSON.parse(fs.readFileSync(path.join(root, PRECOMPRESS_META), 'utf8'))
    const replaced = listed(root).filter((rel) => rel.endsWith('.br')).map((rel) => rel.slice(0, -3))
    assert.equal(meta.schema, 1)
    assert.deepEqual(Object.keys(meta.files), replaced)
    for (const rel of replaced) {
      const br = fs.readFileSync(path.join(root, `${rel}.br`))
      assert.deepEqual(meta.files[rel], [br.length, zlib.brotliDecompressSync(br).length], rel)
    }
    // 다시 돌려도 바꿀 것이 없고 앞의 항목은 남는다(표 자체는 압축하지 않는다)
    const again = await precompressBundle(root)
    assert.equal(again.replaced, 0)
    assert.deepEqual(JSON.parse(fs.readFileSync(path.join(root, PRECOMPRESS_META), 'utf8')), meta)
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('worker-thread precompression produces byte-identical .br files and metadata to single-worker mode', async () => {
  const files = { 'index.html': '<!doctype html><title>Nabla</title>\n' }
  for (let i = 0; i < 8; i++) {
    files[`assets/chunk-${i}.js`] = `export const v${i} = ${JSON.stringify(`chunk-${i}-payload-`.repeat(3000))};\n`
  }
  files['assets/noise.js'] = crypto.randomBytes(4096)
  const single = tree(files)
  const parallel = tree(files)
  try {
    const a = await precompressBundle(single, { concurrency: 1 })
    const b = await precompressBundle(parallel, { concurrency: 6 })
    assert.deepEqual(b, a)
    assert.equal(b.candidates, 9)
    assert.equal(b.replaced, 8)
    const namesA = listed(single)
    const namesB = listed(parallel)
    assert.deepEqual(namesB, namesA)
    for (const rel of namesA) {
      assert.deepEqual(
        fs.readFileSync(path.join(parallel, rel)),
        fs.readFileSync(path.join(single, rel)),
        `bytes differ for ${rel}`,
      )
    }
  } finally {
    fs.rmSync(single, { recursive: true, force: true })
    fs.rmSync(parallel, { recursive: true, force: true })
  }
})

test('the hygiene scan reads a .br file as the bytes it decodes to and flags one that does not decode', () => {
  const root = tree({
    'assets/app-0123abcd.js.br': zlib.brotliCompressSync(Buffer.from('const owner = "jdoe-sample";\n')),
    'assets/broken-0123abcd.js.br': Buffer.from('not brotli'),
    'assets/clean-0123abcd.js.br': zlib.brotliCompressSync(Buffer.from('export const ok = 1;\n')),
  })
  try {
    const hits = hygieneScan(root, { forbiddenPaths: [], forbiddenStrings: ['jdoe-sample'] })
    assert.deepEqual(hits.map((hit) => [hit.file.split(path.sep).join('/'), hit.why]).sort(), [
      ['assets/app-0123abcd.js.br', 'contains "jdoe-sample"'],
      ['assets/broken-0123abcd.js.br', 'a .br file that does not decode'],
    ])
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('the Windows build lets the given compressor press the screens, and keeps the same size table', async () => {
  const big = 'export const value = 1;\n'.repeat(200)
  const root = tree({ 'index.html': '<!doctype html>', 'assets/main-0123abcd.js': big, 'assets/noise-0123abcd.js': crypto.randomBytes(4096) })
  try {
    const asked = []
    const packed = await precompressBundle(root, {
      squeeze: async (files) => {
        asked.push(...files)
        const small = zlib.brotliCompressSync(Buffer.from(big))
        fs.writeFileSync(path.join(root, 'assets', 'main-0123abcd.js.br'), small)
        fs.rmSync(path.join(root, 'assets', 'main-0123abcd.js'))
        return { 'assets/main-0123abcd.js': [small.length, big.length] }
      },
    })
    assert.deepEqual(asked, ['assets/main-0123abcd.js', 'assets/noise-0123abcd.js'], 'the largest first')
    assert.deepEqual([packed.candidates, packed.replaced, packed.rawBytes], [2, 1, big.length + 4096])
    const meta = JSON.parse(fs.readFileSync(path.join(root, PRECOMPRESS_META), 'utf8'))
    assert.deepEqual(Object.keys(meta.files), ['assets/main-0123abcd.js'])
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('the Windows build leaves out exactly the five faces the backend answers for', () => {
  const names = PREVIEW_FONTS.map((name) => name.replace('.otf', '-0123abcd.otf'))
  const others = ['NotoSansArabic-Bold-0123abcd.ttf', 'Carlito-Bold-0123abcd.ttf']
  const root = tree(Object.fromEntries([...names, ...others].map((name) => [`assets/${name}`, 'four'])))
  try {
    assert.equal(dropPreviewFonts(root), 20)
    assert.deepEqual(listed(root), others.map((name) => `assets/${name}`).sort())
    // 백엔드가 모르는 글꼴이 묶음에 들어왔거나 하나가 빠졌으면 멈춘다
    fs.writeFileSync(path.join(root, 'assets', 'NotoSansXX-Regular-0123abcd.otf'), 'new')
    assert.throws(() => dropPreviewFonts(root), /other \.otf fonts than the five/)
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
  const backend = fs.readFileSync(path.join(import.meta.dirname, '..', '..', 'backend', 'preview_fonts.py'), 'utf8')
  assert.deepEqual([...backend.matchAll(/^ {4}"(Noto\w+-Regular\.otf)": Face\(/gm)].map((found) => found[1]).sort(), [...PREVIEW_FONTS])
})
