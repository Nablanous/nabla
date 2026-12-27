// 다 구운 설치 파일을 다시 열어 본다(D875) — 설치 프로그램이 하는 대로 풀고 마무리한 폴더가 `win-unpacked` 와 바이트까지 같은가.
//
// 앞의 검사(위생 · 층의 대조 · 매니페스트)는 모두 `win-unpacked` 를 본다. 설치 파일은 그 폴더를 그대로 싣지 않고 재료와 지시서를 싣는다(app-archive.cjs). 그래서 이 검사가 둘을
// 잇는다: 같으면 앞의 검사가 설치 파일에도 참이고, 우리 배치가 걸리지 않은 묶음(지시서가 없다)은 여기서 걸린다.
// - 풀기와 마무리는 설치 파일의 스크립트(assets/installer.nsh)와 풀기 판(Nsis7z)이 한다(unpack-check.nsi). 그 판은 모르는 압축도 조용히 지나가므로 풀어 봐야 안다
// - 바이트코드 꾸러미만 바이트가 아니라 코드로 맞댄다(marshal 의 참조 표시는 프로세스마다 다르다). 우리만의 기술(D801)의 소스와 독스트링이 하나도 없는지도 여기서 잰다
// - 걸린 시간을 돌려준다 - 이 PC 의 설치에서 풀기와 마무리가 차지하는 몫이다
import { spawnSync } from 'node:child_process'
import fs from 'node:fs'
import { createRequire } from 'node:module'
import path from 'node:path'

import { CODE_PACK, CODE_PACK_SCRIPT } from './bytecode.mjs'
import { DESKTOP, hashTree } from './lib.mjs'
import { inspectNsisInstaller } from './release-smoke.mjs'

const require = createRequire(import.meta.url)
const PACKS = ['python', 'app'].map((layer) => `resources/${layer}/${CODE_PACK}`)

function call(cmd, args, options = {}) {
  const done = spawnSync(cmd, args, { encoding: 'utf8', windowsHide: true, maxBuffer: 64 * 1024 * 1024, ...options })
  if (done.error) throw done.error
  if (done.status !== 0) throw new Error(`${path.basename(cmd)} ended with ${done.status}: ${`${done.stdout}${done.stderr}`.slice(-2000)}`)
  return done.stdout
}

function copyPart(from, { offset, length }, to) {
  const [source, target] = [fs.openSync(from, 'r'), fs.openSync(to, 'w')]
  try {
    const chunk = Buffer.alloc(4 * 1024 * 1024)
    for (let done = 0; done < length;) {
      const n = fs.readSync(source, chunk, 0, Math.min(chunk.length, length - done), offset + done)
      if (n <= 0) throw new Error(`${from} ended early`)
      fs.writeSync(target, chunk, 0, n)
      done += n
    }
  } finally {
    fs.closeSync(source)
    fs.closeSync(target)
  }
}

// 설치 프로그램의 두 걸음으로 `archive` 를 `dest` 에 풀고 마무리한다. 걸음마다 걸린 밀리초
export async function installLikeTheInstaller(archive, dest, work) {
  const { getMakeNsisPath, getNsisPluginsPath } = require('app-builder-lib/out/toolsets/windows')
  const nsis = await getMakeNsisPath()
  const exe = path.join(work, 'unpack-check.exe')
  const templates = path.join(path.dirname(require.resolve('app-builder-lib/package.json')), 'templates', 'nsis')
  const defines = { OUT: exe, ARCHIVE: archive, PLUGINS: path.join(await getNsisPluginsPath(), 'x86-unicode'), TEMPLATES: templates, ASSETS: path.join(DESKTOP, 'assets'), DEST: dest }
  call(nsis.path, ['-WX', '-V2', '-INPUTCHARSET', 'UTF8', ...Object.entries(defines).map(([name, value]) => `-D${name}=${value}`),
    path.join(DESKTOP, 'scripts', 'unpack-check.nsi')], { env: { ...process.env, ...nsis.env } })
  call(exe, [])
  const [unpackMs, finishMs] = ['unpack', 'finish'].map((step) => Number(fs.readFileSync(`${exe}.${step}`, 'utf8')))
  return { unpackMs, finishMs }
}

// 풀어서 마무리한 폴더가 `unpacked` 와 다른 것 목록(비면 같다)
export function treeProblems(opened, unpacked) {
  const [got, want] = [opened, unpacked].map((root) => hashTree(root, () => false))
  const problems = []
  for (const rel of new Set([...want.keys(), ...got.keys()])) {
    if (!got.has(rel)) problems.push(`not in the installer: ${rel}`)
    else if (!want.has(rel)) problems.push(`only in the installer: ${rel}`)
    else if (got.get(rel) !== want.get(rel) && !PACKS.includes(rel)) problems.push(`differs: ${rel}`)
  }
  return problems
}

export async function checkInstaller({ installer, unpacked, flavor, version, compiledOnly, work }) {
  fs.rmSync(work, { recursive: true, force: true })
  fs.mkdirSync(work, { recursive: true })
  try {
    const archive = path.join(work, 'app-64.7z')
    copyPart(installer, inspectNsisInstaller(installer, { flavor, version }).archive, archive)
    const opened = path.join(work, 'app')
    const { unpackMs, finishMs } = await installLikeTheInstaller(archive, opened, work)
    fs.rmSync(archive)
    const resources = path.join(opened, 'resources')
    const python = path.join(resources, 'python', 'python.exe')
    const problems = treeProblems(opened, unpacked)
    if (problems.length) throw new Error(`the installer does not install win-unpacked (${problems.length}):\n  ${problems.slice(0, 20).join('\n  ')}`)
    const notes = ['python', 'app'].map((layer) => call(python, ['-X', 'utf8', '-B', CODE_PACK_SCRIPT, 'compare', path.join(resources, layer),
      path.join(unpacked, 'resources', layer), ...(layer === 'app' ? compiledOnly.flatMap((pattern) => ['--compiled-only', pattern]) : [])]).trim())
    return { unpackMs, finishMs, notes }
  } finally {
    fs.rmSync(work, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 })
  }
}
