// 런타임 층 — python-build-standalone 3.12 를 풀고 uv 잠금 의존성을 해시 검증으로 깐 뒤 `._pth` 로 격리한다(D145).
//
// 동결(PyInstaller · Nuitka)하지 않는 까닭: 백엔드는 `sys.executable` 로 자기를 다시 띄운다(플랫폼 MCP 서버 · PTY 턴 훅).
// 낱개 파일 인터프리터면 그 두 자리가 개발 체크아웃과 같은 모양으로 돈다.
//
// `._pth` 가 있으면 이 인터프리터의 모든 호출이 레지스트리와 `PYTHON*` 환경변수를 무시하고 파일에 적힌 경로만 본다 —
// 사용자의 PYTHONPATH · PYTHONHOME 에서 떨어진다. ⚠️ `import site` 줄은 넣지 않는다: `._pth` 는 isolated · ignore_environment 를
// 켜지만 no_user_site 는 0 으로 두어, site 를 들이면 사용자 site-packages(`%APPDATA%\Python\Python312\site-packages`)가
// 경로에 붙고 그 폴더의 `.pth` 가 기동 때 실행된다(2026-10-01 이 기계 실측). 번들 site-packages 에는 `.pth` 가 없어 site 가
// 할 일이 없다. 다 만든 뒤(그리고 캐시를 다시 쓸 때도) 오염된 env 로 인터프리터를 띄워 `sys.path` 가 이 층과 앱 층 밖을
// 가리키지 않는지 스스로 잰다.
//
// 의존성은 작업 트리가 아니라 `--ref` 커밋의 `pyproject.toml` · `uv.lock` 에서 온다 — 앱 층(git archive)과 같은 커밋이어야
// 한다. 잠금 검사(`uv export --locked`)는 캐시가 적중해도 매번 돈다. 결과는 키가 같으면 다시 만들지 않는다 — 같은 바이트여야
// 업데이트의 차등 다운로드가 이 층을 건너뛰고(서명 뒤에는 한 번 서명한 층을 다시 쓴다). 키는 실제로 깔리는 목록(export 출력 —
// 릴리스마다 바뀌는 루트 `nabla` 판 줄이 없다) · 런타임 주소 · 설치 인자 · 후처리 규칙 · 고정한 uv 판 · `RECIPE` 다. 후처리
// 코드를 고치면 `RECIPE` 를 손으로 올린다.
import fs from 'node:fs'
import path from 'node:path'

import { DESKTOP, REPO, STAGING, capture, matchesUvVersion, parseArgs, readJson, run, sha256File, sha256Text, walk, tarBin } from './lib.mjs'

import { CODE_PACK_SCRIPT, bytecodeFiles, compileLayer, packLayer, verifyBytecode } from './bytecode.mjs'
import { HOT, PACK_KEEP, PACK_ROOTS, SQLALCHEMY_EXCLUDE, ZIP_STDLIB } from './runtime-recipe.mjs'

const SPEC = readJson(path.join(DESKTOP, 'runtime.json'))
const RUNTIME = SPEC.python
const UV_VERSION = SPEC.uv
const TARGET = path.join(STAGING, 'python')
const MARKER = '.nabla-runtime.json'
const RECIPE = 4
const INSTALL_ARGS = ['--require-hashes', '--no-deps', '--link-mode', 'copy', '--no-config']
const EXPORT_ARGS = ['export', '--locked', '--format', 'requirements-txt', '--no-dev', '--no-emit-project', '--no-header']

// 실행에 필요 없는 것 — 패키지 설치기 · GUI 툴킷 · 표준 라이브러리 테스트 · 빌드용 헤더와 import 라이브러리 · 콘솔 런처
// (런처는 빌드 기계의 절대 경로를 품는다). `httpx/_main.py` 는 httpx 의 명령줄 도구다 - 없으면 httpx 가 스스로 건너뛰고, 있으면 httpx 를 쓰는 모든
// 파이썬이 뜰 때마다 rich · click · pygments 를 함께 읽는다(D781).
const STRIP = [
  'Lib/ensurepip', 'Lib/idlelib', 'Lib/tkinter', 'Lib/turtledemo', 'Lib/test', 'Lib/turtle.py',
  'Lib/msilib', 'Lib/pydoc_data', 'Lib/lib2to3', 'Lib/unittest', 'Lib/doctest.py', 'Lib/venv',
  'DLLs/_ctypes_test.pyd', 'DLLs/_msi.pyd', 'DLLs/zlib1.dll',
  'Lib/site-packages/sqlalchemy/dialects/mysql', 'Lib/site-packages/sqlalchemy/dialects/mssql',
  'Lib/site-packages/sqlalchemy/dialects/oracle', 'Lib/site-packages/sqlalchemy/testing',
  'Lib/site-packages/httpx/_main.py',
  'tcl', 'include', 'libs', 'Scripts',
  'DLLs/_tkinter.pyd', 'DLLs/tcl86t.dll', 'DLLs/tk86t.dll',
]

const PTH = ['python312.zip', 'Lib', 'DLLs', 'Lib\\site-packages', '..\\app', '']

// 격리 자가 검사 — 사용자의 파이썬 설정을 흉내 낸 env 로 띄워 경로와 플래그를 본다.
function verifyIsolation(py) {
  const probe = 'import json, sys; print(json.dumps({"path": sys.path, "isolated": sys.flags.isolated, ' +
    '"no_site": sys.flags.no_site, "ignore_env": sys.flags.ignore_environment, "modules": sorted(m for m in ("site", "sitecustomize", "usercustomize") if m in sys.modules)}))'
  const poisoned = { ...process.env, PYTHONPATH: 'C:\\nabla-poisoned-path', PYTHONHOME: 'C:\\nabla-poisoned-home', PYTHONUSERBASE: 'C:\\nabla-poisoned-user' }
  const out = capture(path.join(py, 'python.exe'), ['-X', 'utf8', '-B', '-c', probe], { env: poisoned, cwd: STAGING })
  const got = JSON.parse(out)
  const allowed = [py, path.join(py, '..', 'app')].map((p) => path.resolve(p).toLowerCase())
  const stray = got.path.filter((p) => !allowed.some((a) => path.resolve(p).toLowerCase() === a || path.resolve(p).toLowerCase().startsWith(a + path.sep)))
  if (stray.length || !got.isolated || !got.ignore_env || got.modules.length) {
    throw new Error(`runtime isolation check failed: ${JSON.stringify({ stray, ...got })}`)
  }
}

// 그 커밋의 `pyproject.toml` · `uv.lock` 을 스테이징 폴더로 꺼낸다 — `uv export` 는 이 폴더에서 돈다.
function lockSpec(sha) {
  const dir = path.join(STAGING, 'lockspec')
  fs.rmSync(dir, { recursive: true, force: true })
  fs.mkdirSync(dir, { recursive: true })
  for (const name of ['pyproject.toml', 'uv.lock']) {
    fs.writeFileSync(path.join(dir, name), capture('git', ['show', `${sha}:${name}`], { cwd: REPO }))
  }
  return dir
}

// uv 는 고정한 판만 쓴다 — 판이 오를 때마다 층이 다시 만들어지거나, 다른 판이 다른 집합을 풀지 않게.
function requireUv() {
  const got = capture('uv', ['--version']).trim()
  if (!matchesUvVersion(got, UV_VERSION)) throw new Error(`uv ${UV_VERSION} is required (runtime.json), found: ${got}`)
}

// 그 커밋의 잠금에서 실제로 깔릴 목록을 뽑는다 — `--locked` 라 잠금이 pyproject 와 어긋나면 여기서 실패한다.
function exportRequirements(spec) {
  const reqs = path.join(spec, 'requirements.txt')
  run('uv', [...EXPORT_ARGS, '--output-file', reqs], { cwd: spec })
  return reqs
}

// 층의 내용을 정하는 것 — 깔릴 목록, 런타임 주소와 해시, 설치 인자, 후처리 규칙, uv 판, 손으로 올리는 RECIPE.
function key(reqs) {
  const parts = [
    `recipe ${RECIPE}`, `uv ${UV_VERSION}`, RUNTIME.url, RUNTIME.sha256, RUNTIME.pth, INSTALL_ARGS.join(' '), EXPORT_ARGS.join(' '),
    ZIP_STDLIB, HOT.join('|'), SQLALCHEMY_EXCLUDE.source, PACK_ROOTS.join('|'), PACK_KEEP.join('|'),
    ...[path.join(DESKTOP, 'scripts', 'bytecode.mjs'), CODE_PACK_SCRIPT, path.join(REPO, 'backend', 'codepack.py'), path.join(REPO, 'backend', 'install_finish.py')].map(sha256File),
    PTH.join('|'), STRIP.join('|'), fs.readFileSync(reqs, 'utf8').replace(/\r\n/g, '\n'),
  ]
  return sha256Text(parts.join('\n')).slice(0, 16)
}

function current() {
  try {
    return readJson(path.join(TARGET, MARKER)).key
  } catch {
    return null
  }
}

// 받을 파일 이름 — URL 조각을 먼저 풀고(디코딩 뒤 되살아난 구분자 · `..` 를 막는다) 단순한 이름일 때만 받는다.
function archivePath(url) {
  const name = path.posix.basename(decodeURIComponent(new URL(url).pathname).replace(/\\/g, '/'))
  if (!/^[A-Za-z0-9._+-]+$/.test(name) || name === '.' || name === '..') throw new Error(`refusing runtime file name: ${name}`)
  const dir = path.resolve(STAGING, 'downloads')
  const dest = path.resolve(dir, name)
  if (path.dirname(dest) !== dir) throw new Error(`runtime file escapes the download folder: ${name}`)
  return dest
}

// 받은 바이트는 `.part` 에 쓰고 해시가 맞을 때만 제 이름으로 옮긴다.
async function download(url, dest, sha256) {
  if (fs.existsSync(dest) && sha256File(dest) === sha256) return
  console.log(`downloading ${url}`)
  const res = await fetch(url, { redirect: 'follow' })
  if (!res.ok) throw new Error(`download failed (${res.status}): ${url}`)
  fs.mkdirSync(path.dirname(dest), { recursive: true })
  const part = `${dest}.part`
  fs.writeFileSync(part, Buffer.from(await res.arrayBuffer()))
  const got = sha256File(part)
  if (got !== sha256) {
    fs.rmSync(part, { force: true })
    throw new Error(`sha256 mismatch for ${url}: expected ${sha256}, got ${got}`)
  }
  fs.renameSync(part, dest)
}

async function main() {
  if (process.platform !== 'win32') throw new Error('the bundled runtime is Windows x64 only for now (master plan 4-1)')
  const args = parseArgs(process.argv.slice(2), { ref: 'HEAD' })
  const sha = capture('git', ['rev-parse', '--verify', `${args.ref}^{commit}`], { cwd: REPO }).trim()
  requireUv()
  const spec = lockSpec(sha)
  const reqs = exportRequirements(spec)
  const want = key(reqs)
  if (current() === want) {
    try {
      verifyBytecode(TARGET, readJson(path.join(TARGET, MARKER)).bytecode)
      verifyIsolation(TARGET)
      console.log(`runtime is up to date (${want}, from ${sha.slice(0, 12)})`)
      return
    } catch (err) {
      console.warn(`rebuilding the staged runtime: ${err.message}`)
    }
  }
  const archive = archivePath(RUNTIME.url)
  await download(RUNTIME.url, archive, RUNTIME.sha256)

  const work = path.join(STAGING, 'runtime-work')
  fs.rmSync(work, { recursive: true, force: true })
  fs.mkdirSync(work, { recursive: true })
  run(tarBin(), ['-xzf', archive, '-C', work])
  const py = path.join(work, 'python')
  const exe = path.join(py, 'python.exe')
  if (!fs.existsSync(exe)) throw new Error(`unexpected runtime layout: ${exe} is missing`)

  // 잠금 그대로(위의 export — 조용히 다시 잠그는 `--frozen` 이나 무옵션은 안 쓴다). `--no-config` 는 이 기계의 uv 설정(색인
  // 미러 등)이 설치본의 바이트를 바꾸지 않게 한다.
  run('uv', ['pip', 'install', '--python', exe, ...INSTALL_ARGS, '-r', reqs], { cwd: work })

  for (const rel of STRIP) fs.rmSync(path.join(py, ...rel.split('/')), { recursive: true, force: true })
  const site = path.join(py, 'Lib', 'site-packages')
  for (const name of fs.readdirSync(site)) {
    if (name === 'pip' || /^pip-.*\.dist-info$/.test(name)) fs.rmSync(path.join(site, name), { recursive: true, force: true })
  }
  fs.writeFileSync(path.join(py, RUNTIME.pth), PTH.join('\r\n'))
  for (const name of fs.readdirSync(path.join(py, 'DLLs'))) {
    if (/^_test.*\.pyd$/i.test(name)) fs.unlinkSync(path.join(py, 'DLLs', name))
  }
  // cffi 헤더는 recompiler가 읽는다. 네이티브 모듈이 대체한 패키지의 소스만 걷는다.
  for (const pkg of ['psycopg_binary', 'httptools', 'markupsafe', 'sqlalchemy', 'websockets']) {
    for (const file of walk(path.join(site, pkg))) {
      if (/\.(c|pxd|pyx)$/i.test(file)) fs.unlinkSync(file)
    }
  }
  for (const dir of fs.readdirSync(py, { recursive: true, withFileTypes: true })) {
    if (dir.isDirectory() && dir.name === '__pycache__') {
      fs.rmSync(path.join(dir.parentPath, dir.name), { recursive: true, force: true })
    }
  }
  run(exe, ['-X', 'utf8', '-B', '-c', ZIP_STDLIB, py])
  const loose = ['email', 'ctypes'].map((name) => path.join(py, 'Lib', name))        // 묶음 밖의 표준 라이브러리
  const targets = [...loose, ...HOT.map((name) => path.join(site, name)).filter((file) => fs.existsSync(file))]
  compileLayer(exe, py, 'python', targets, SQLALCHEMY_EXCLUDE)
  packLayer(exe, py, PACK_ROOTS, PACK_KEEP)
  const bytecode = bytecodeFiles(py)
  verifyIsolation(py)
  fs.writeFileSync(path.join(py, MARKER), JSON.stringify({ key: want, python: RUNTIME.version, commit: sha, bytecode }, null, 2) + '\n')

  fs.rmSync(TARGET, { recursive: true, force: true })
  fs.renameSync(py, TARGET)
  fs.rmSync(work, { recursive: true, force: true })
  console.log(`runtime staged at ${TARGET} (${want}, from ${sha.slice(0, 12)})`)
}

main().catch((err) => {
  console.error(err.message || err)
  process.exit(1)
})
