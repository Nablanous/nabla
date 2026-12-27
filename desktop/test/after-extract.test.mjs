// Electron 이 함께 주는 파일 가운데 빼는 넷(D875). `node --test desktop/test/*.test.mjs`
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { createRequire } from 'node:module'
import os from 'node:os'
import path from 'node:path'
import { test } from 'node:test'

const require = createRequire(import.meta.url)
const afterExtract = require('../scripts/after-extract.cjs')
const { configFor } = require('../scripts/builder-config.cjs')

test('the four files nothing draws with leave the Windows app, and a new Electron without them stops the build', async () => {
  const appOutDir = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-after-extract-'))
  try {
    for (const name of [...afterExtract.UNUSED, 'dxcompiler.dll', 'libGLESv2.dll']) fs.writeFileSync(path.join(appOutDir, name), 'x')
    await afterExtract({ appOutDir, electronPlatformName: 'darwin' })
    assert.equal(fs.readdirSync(appOutDir).length, 6)
    await afterExtract({ appOutDir, electronPlatformName: 'win32' })
    assert.deepEqual(fs.readdirSync(appOutDir), ['dxcompiler.dll', 'libGLESv2.dll'])
    await assert.rejects(afterExtract({ appOutDir, electronPlatformName: 'win32' }), /no longer ships d3dcompiler_47\.dll/)
  } finally {
    fs.rmSync(appOutDir, { recursive: true, force: true })
  }
  assert.equal(require(configFor('test').afterExtract), afterExtract)
})
