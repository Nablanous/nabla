// 맥에 실리는 파이썬 층(D832) - Windows 의 층(`stage-runtime.mjs`, D145)과 같은 규칙과 같은 자리로, 맥이 아닌 기계에서 짓는다.
//
// 실릴 파이썬은 여기서 돌지 않는다. 바퀴는 uv 가 맥의 것으로 골라 깔고(`--python-platform`, 소스에서 짓지 않는다), 바이트코드는 같은 판의 이 기계 파이썬이 짓는다 -
// `.pyc` 는 운영체제를 가리지 않는다. 격리하는 `._pth` 는 macOS 에서도 읽히지만 실행 파일 바로 옆에 `<실행 파일 이름>._pth` 로 있어야 한다. 그래서 `bin` 과
// `lib/python3.12` 를 두지 않고 Windows 처럼 한 폴더에 편다: `python3.12`, `python3.12._pth`, `python312.zip`, `Lib`, `code.pack`.
//
// 압축 파일의 링크(`python3` 등)는 풀지 않는다 - 앱 묶음의 우리 몫에는 링크가 없다. 여기 든 실행 파일들은 앱을 지은 뒤 `seal.py` 가 다시 서명한다.
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

import { REPO, STAGING, capture, parseArgs, readJson, run, sha256File, sha256Text, walk } from '../lib.mjs'
import { CODE_PACK_SCRIPT, bytecodeFiles, compileLayer, verifyBytecode } from '../bytecode.mjs'
import { HOT, PACK_KEEP, PACK_ROOTS, SQLALCHEMY_EXCLUDE, ZIP_STDLIB } from '../runtime-recipe.mjs'
import { EXPORT_ARGS, INSTALL_ARGS, SPEC, UV_VERSION, hostPython, lockedRequirements, onThisMachine, unpack, verifyIsolation } from './lib.mjs'

const RUNTIME = SPEC.python
const TARGET = path.join(STAGING, 'python')
const MARKER = '.nabla-runtime.json'
const RECIPE = 1
const PACK_SCRIPT = path.join(path.dirname(fileURLToPath(import.meta.url)), 'pack_for_mac.py')
const WHEEL_ARGS = ['--python-platform', 'aarch64-apple-darwin', '--python-version', '3.12', '--only-binary', ':all:']

// 실행에 필요 없는 것 - `stage-runtime.mjs` 의 STRIP 과 같은 까닭이다. 콘솔 런처(`bin`)는 짓는 기계의 절대 경로를 품는다
export const STRIP = [
  'Lib/ensurepip', 'Lib/idlelib', 'Lib/tkinter', 'Lib/turtledemo', 'Lib/turtle.py',
  'Lib/pydoc_data', 'Lib/lib2to3', 'Lib/unittest', 'Lib/doctest.py', 'Lib/venv', 'Lib/config-3.12-darwin',
  'Lib/lib-dynload/.empty', 'Lib/lib-dynload/_tkinter.cpython-312-darwin.so',
  'Lib/site-packages/sqlalchemy/dialects/mysql', 'Lib/site-packages/sqlalchemy/dialects/mssql',
  'Lib/site-packages/sqlalchemy/dialects/oracle', 'Lib/site-packages/sqlalchemy/testing',
  'Lib/site-packages/httpx/_main.py', 'Lib/site-packages/bin',
]
export const PTH = ['python312.zip', 'Lib', 'Lib/lib-dynload', 'Lib/site-packages', '../app', '']

function key(reqs) {
  const parts = [
    `recipe ${RECIPE}`, `uv ${UV_VERSION}`, RUNTIME.url, RUNTIME.sha256, RUNTIME.pth, SPEC.minimum_system, INSTALL_ARGS.join(' '), WHEEL_ARGS.join(' '), EXPORT_ARGS.join(' '),
    ZIP_STDLIB, HOT.join('|'), SQLALCHEMY_EXCLUDE.source, PACK_ROOTS.join('|'), PACK_KEEP.join('|'), PTH.join('|'), STRIP.join('|'),
    ...[CODE_PACK_SCRIPT, PACK_SCRIPT, path.join(REPO, 'backend', 'codepack.py')].map(sha256File), fs.readFileSync(reqs, 'utf8'),
  ]
  return sha256Text(parts.join('\n').replace(/\r\n/g, '\n')).slice(0, 16)
}

function current(want) {
  try {
    const marker = readJson(path.join(TARGET, MARKER))
    if (marker.key !== want) return false
    verifyBytecode(TARGET, marker.bytecode)
    return true
  } catch {
    return false
  }
}

// 층을 짓고 이 기계의 파이썬(앱 층도 그것으로 짓는다)을 돌려준다
export async function stageRuntime(sha) {
  const reqs = lockedRequirements(sha)
  const host = await hostPython(reqs)
  const want = key(reqs)
  if (current(want)) {
    console.log(`the macOS runtime is up to date (${want}, from ${sha.slice(0, 12)})`)
    return host
  }
  const work = path.join(STAGING, 'runtime-work')
  await unpack(RUNTIME, work, ['python/bin/python3.12', 'python/lib/python3.12'])
  const py = path.join(work, 'layer')
  fs.mkdirSync(py)
  fs.renameSync(path.join(work, 'python', 'bin', 'python3.12'), path.join(py, 'python3.12'))
  fs.renameSync(path.join(work, 'python', 'lib', 'python3.12'), path.join(py, 'Lib'))
  const site = path.join(py, 'Lib', 'site-packages')
  fs.rmSync(site, { recursive: true, force: true })                       // 압축 파일의 것은 pip 하나다
  run('uv', ['pip', 'install', '--python', host, '--target', site, ...WHEEL_ARGS, ...INSTALL_ARGS, '-r', reqs],
    { cwd: work, env: { ...process.env, MACOSX_DEPLOYMENT_TARGET: SPEC.minimum_system } })

  for (const rel of STRIP) fs.rmSync(path.join(py, ...rel.split('/')), { recursive: true })
  fs.writeFileSync(path.join(py, RUNTIME.pth), PTH.join('\n'))
  for (const file of walk(site)) {
    if (/^(psycopg_binary|httptools|markupsafe|sqlalchemy|websockets)[\\/].*\.(c|pxd|pyx)$/i.test(path.relative(site, file))) fs.unlinkSync(file)
  }
  for (const dir of fs.readdirSync(py, { recursive: true, withFileTypes: true })) {
    if (dir.isDirectory() && dir.name === '__pycache__') fs.rmSync(path.join(dir.parentPath, dir.name), { recursive: true, force: true })
  }
  run(host, ['-X', 'utf8', '-B', '-c', ZIP_STDLIB, py])
  const targets = [...['email', 'ctypes'].map((name) => path.join(py, 'Lib', name)), ...HOT.map((name) => path.join(site, name)).filter((file) => fs.existsSync(file))]
  compileLayer(host, py, 'python', targets, SQLALCHEMY_EXCLUDE)
  run(host, ['-X', 'utf8', '-B', PACK_SCRIPT, 'pack', py, ...PACK_ROOTS, ...PACK_KEEP.flatMap((pattern) => ['--keep', pattern])])
  fs.chmodSync(path.join(py, 'python3.12'), 0o755)
  onThisMachine(py, host, verifyIsolation)
  fs.writeFileSync(path.join(py, MARKER), JSON.stringify({ key: want, python: RUNTIME.version, commit: sha, bytecode: bytecodeFiles(py) }, null, 2) + '\n')

  fs.rmSync(TARGET, { recursive: true, force: true })
  fs.renameSync(py, TARGET)
  fs.rmSync(work, { recursive: true, force: true })
  console.log(`the macOS runtime is staged at ${TARGET} (${want}, from ${sha.slice(0, 12)})`)
  return host
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const { ref } = parseArgs(process.argv.slice(2), { ref: 'HEAD' })
  stageRuntime(capture('git', ['rev-parse', '--verify', `${ref}^{commit}`], { cwd: REPO }).trim()).catch((err) => {
    console.error(err.message || err)
    process.exit(1)
  })
}
