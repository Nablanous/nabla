import { CODE_PACK, bytecodeFiles, verifyBytecode } from '../scripts/bytecode.mjs'
// 포장 전 씨앗 확인과 공개물 위생 검사(D147) — `node --test desktop/test/*.test.mjs`. electron · desktop/node_modules 없이 돈다.
import assert from 'node:assert/strict'
import crypto from 'node:crypto'
import fs from 'node:fs'
import { createRequire } from 'node:module'
import os from 'node:os'
import path from 'node:path'
import { test } from 'node:test'

import { hygieneScan, privateSkillMentions } from '../scripts/lib.mjs'

const require = createRequire(import.meta.url)
const { seedProblems, missingStaged, REQUIRED } = require('../scripts/before-pack.cjs')

const sha = (text) => crypto.createHash('sha256').update(text).digest('hex')

test('packing stops when the staged app has no third-party notices bundle', () => {
  // scripts/release.py 의 고지 빗장은 설치본의 resources/app/licenses/THIRD_PARTY_LICENSES.md 를 찾는다 — staging/app 이 resources/app 이 된다
  const notices = ['staging', 'app', 'licenses', 'THIRD_PARTY_LICENSES.md']
  assert.ok(REQUIRED.some((row) => row.join('/') === notices.join('/')), 'before-pack does not require the notices bundle')
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-required-test-'))
  try {
    for (const parts of REQUIRED) {
      fs.mkdirSync(path.join(root, ...parts.slice(0, -1)), { recursive: true })
      fs.writeFileSync(path.join(root, ...parts), 'staged\n')
    }
    assert.deepEqual(missingStaged(root), [])
    fs.rmSync(path.join(root, ...notices))
    assert.deepEqual(missingStaged(root), [path.join(root, ...notices)])
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('staging refuses private skill names in paths and embedded declarations', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-private-skill-test-'))
  try {
    fs.writeFileSync(path.join(root, 'hidden_skill.md'), 'a file')
    fs.writeFileSync(path.join(root, 'declaration.json'), '{"skills":["hidden_skill.md"]}')
    fs.writeFileSync(path.join(root, 'ordinary.txt'), 'hidden_skills are a different name')
    const hits = hygieneScan(root, { forbiddenPaths: [], forbiddenStrings: [], privateSkillNames: ['hidden_skill'] })
    assert.deepEqual(hits.map((hit) => hit.file).sort(), ['declaration.json', 'hidden_skill.md'])
    assert.deepEqual(privateSkillMentions('Hidden_Skill.md', ['hidden_skill', 'hidden_skill.md']), ['hidden_skill', 'hidden_skill.md'])
  } finally { fs.rmSync(root, { recursive: true, force: true }) }
})

function makeSeed(files) {
  const seed = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-seed-test-'))
  for (const [rel, text] of Object.entries(files)) {
    fs.mkdirSync(path.dirname(path.join(seed, rel)), { recursive: true })
    fs.writeFileSync(path.join(seed, rel), text)
  }
  const manifest = { seed_version: '0.0.1', files: Object.fromEntries(Object.entries(files).map(([rel, text]) => [rel, sha(text)])) }
  fs.writeFileSync(path.join(seed, 'seed-manifest.json'), JSON.stringify(manifest))
  return seed
}

test('a staged seed that matches its manifest passes the before-pack check', () => {
  const seed = makeSeed({ 'registry/models.json': '[]\n', 'registry/harnesses.json': '{}\n' })
  try {
    assert.deepEqual(seedProblems(seed), [])
  } finally {
    fs.rmSync(seed, { recursive: true, force: true })
  }
})

test('a changed, missing or unlisted seed file stops the package', () => {
  const seed = makeSeed({ 'registry/models.json': '[]\n', 'registry/skills/a.md': 'a\n' })
  try {
    fs.writeFileSync(path.join(seed, 'registry', 'models.json'), '[{"id": "x"}]\n')
    fs.rmSync(path.join(seed, 'registry', 'skills', 'a.md'))
    fs.writeFileSync(path.join(seed, 'registry', 'skills', 'extra.md'), 'not shipped by the builder\n')
    assert.deepEqual(seedProblems(seed).sort(), [
      'changed since staging: registry/models.json',
      'missing: registry/skills/a.md',
      'not in the manifest: registry/skills/extra.md',
    ])
  } finally {
    fs.rmSync(seed, { recursive: true, force: true })
  }
})

test('bytecode written into a staged layer is found before packing', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-bytecode-test-'))
  try {
    fs.mkdirSync(path.join(root, 'Lib', 'encodings', '__pycache__'), { recursive: true })
    fs.writeFileSync(path.join(root, 'Lib', 'encodings', '__pycache__', 'aliases.cpython-312.pyc'), 'compiled')
    fs.mkdirSync(path.join(root, 'Lib', 'json'), { recursive: true })
    assert.throws(() => verifyBytecode(root, {}), /unchecked-hash/)
    const file = path.join(root, 'Lib', 'encodings', '__pycache__', 'aliases.cpython-312.pyc')
    const bytes = Buffer.alloc(32)
    // PEP 552 의 플래그 - 0 은 시각 기준, 3 은 checked-hash 다. 포장은 unchecked-hash(1) 만 받는다
    for (const flags of [0, 3]) {
      bytes.writeUInt32LE(flags, 4)
      fs.writeFileSync(file, bytes)
      assert.throws(() => bytecodeFiles(root), /unchecked-hash/, `flags ${flags}`)
    }
    bytes.writeUInt32LE(1, 4)
    fs.writeFileSync(file, bytes)
    // 층의 바이트코드를 모은 파일도 같이 묶는다(D781)
    fs.writeFileSync(path.join(root, CODE_PACK), 'packed')
    const approved = bytecodeFiles(root)
    assert.deepEqual(Object.keys(approved).sort(), ['Lib/encodings/__pycache__/aliases.cpython-312.pyc', CODE_PACK])
    verifyBytecode(root, approved)
    fs.writeFileSync(path.join(root, CODE_PACK), 'altered')
    assert.throws(() => verifyBytecode(root, approved), /manifest/)
    fs.writeFileSync(path.join(root, CODE_PACK), 'packed')
    assert.throws(() => verifyBytecode(root, {}), /manifest/)
    bytes[31]++
    fs.writeFileSync(file, bytes)
    assert.throws(() => verifyBytecode(root, approved), /manifest/)
    fs.unlinkSync(file)
    assert.throws(() => verifyBytecode(root, approved), /manifest/)
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('the hygiene scan reads file names as well as contents', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-hygiene-test-'))
  try {
    fs.mkdirSync(path.join(root, 'notes'))
    fs.writeFileSync(path.join(root, 'notes', 'from-SecretOwner.md'), 'nothing personal inside\n')
    fs.writeFileSync(path.join(root, 'clean.md'), 'mentions secretowner here\n')
    const hits = hygieneScan(root, { forbiddenPaths: [], forbiddenStrings: ['secretowner'] })
    assert.deepEqual(hits.map((h) => h.why).sort(), ['contains "secretowner"', 'name contains "secretowner"'])
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})
