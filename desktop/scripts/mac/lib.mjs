// 맥판의 짓기가 함께 쓰는 것(D832) - 고정한 내려받기, 잠금에서 뽑은 목록, 이 기계에서 도는 파이썬, 맥의 층을 이 기계에서 재는 길.
import fs from 'node:fs'
import path from 'node:path'

import { DESKTOP, REPO, STAGING, capture, downloadPath, downloadVerified, matchesUvVersion, readJson, run, sha256Text, tarBin } from '../lib.mjs'

export const SPEC = readJson(path.join(DESKTOP, 'mac.json'))
const SHARED = readJson(path.join(DESKTOP, 'runtime.json'))
const HOST = `${process.platform}-${process.arch}`
export const UV_VERSION = SHARED.uv
export const INSTALL_ARGS = ['--require-hashes', '--no-deps', '--link-mode', 'copy', '--no-config']
// 두 판이 같은 잠금에서 같은 목록을 뽑는다 - `stage-runtime.mjs` · `stage-app.mjs` 의 것과 같은지 `test/mac-build.test.mjs` 가 맞댄다
export const EXPORT_ARGS = ['export', '--locked', '--format', 'requirements-txt', '--no-dev', '--no-emit-project', '--no-header']

export async function fetchPinned(spec) {
  const dest = downloadPath(spec.url, path.join(STAGING, 'downloads'))
  await downloadVerified(spec.url, dest, spec.sha256)
  return dest
}

// 고정한 압축 파일에서 `members` 만 `dir` 에 푼다 - 링크가 든 나머지는 만들지 않는다
export async function unpack(spec, dir, members = []) {
  const archive = await fetchPinned(spec)
  fs.rmSync(dir, { recursive: true, force: true })
  fs.mkdirSync(dir, { recursive: true })
  run(tarBin(), ['-xf', archive, '-C', dir, ...members])
}

// 그 커밋의 잠금에서 실제로 깔릴 목록 - `--locked` 라 잠금이 pyproject 와 어긋나면 여기서 멈춘다
export function lockedRequirements(sha) {
  const uv = capture('uv', ['--version']).trim()
  if (!matchesUvVersion(uv, UV_VERSION)) throw new Error(`uv ${UV_VERSION} is required (runtime.json), found: ${uv}`)
  const dir = path.join(STAGING, 'lockspec')
  fs.rmSync(dir, { recursive: true, force: true })
  fs.mkdirSync(dir, { recursive: true })
  for (const name of ['pyproject.toml', 'uv.lock']) fs.writeFileSync(path.join(dir, name), capture('git', ['show', `${sha}:${name}`], { cwd: REPO }))
  const reqs = path.join(dir, 'requirements.txt')
  run('uv', [...EXPORT_ARGS, '--output-file', reqs], { cwd: dir })
  return reqs
}

// 이 기계에서 도는 같은 판의 파이썬에 같은 잠금을 깐다. 씨앗 · 고지 · 바이트코드를 짓고 조합을 재는 것이 이것이다 - 앱에는 실리지 않는다
export async function hostPython(reqs) {
  const spec = HOST === 'win32-x64' ? SHARED.python : SPEC.host_python[HOST]
  if (!spec) throw new Error(`no pinned Python for this build machine (${HOST}): see host_python in desktop/mac.json`)
  const dir = path.join(STAGING, 'mac-host')
  const exe = path.join(dir, 'python', ...(process.platform === 'win32' ? ['python.exe'] : ['bin', 'python3.12']))
  const marker = path.join(dir, 'installed')
  const want = sha256Text([spec.sha256, UV_VERSION, ...INSTALL_ARGS, fs.readFileSync(reqs, 'utf8')].join('\n'))
  if (fs.existsSync(marker) && fs.readFileSync(marker, 'utf8') === want) return exe
  await unpack(spec, dir)
  run('uv', ['pip', 'install', '--python', exe, ...INSTALL_ARGS, '-r', reqs], { cwd: dir })
  fs.writeFileSync(marker, want)
  return exe
}

// 맥의 파이썬 층을 Linux 에서 돌려 본다 - 층의 사본에서 실행 파일만 같은 판의 Linux 것으로 바꾼다. `._pth` 와 꾸러미를 읽는 코드는 두 운영체제가 같다(확장 모듈은 부르지 않는다).
// `use(실행 파일)` 을 부르고 사본을 지운다. Windows 에서는 `._pth` 의 규칙이 달라 재지 않는다
export function onThisMachine(layer, host, use) {
  if (process.platform === 'win32') return console.warn('the macOS Python layer cannot be tried out on Windows; the Linux build and the Mac do that')
  const copy = path.join(STAGING, 'mac-trial', 'python')
  fs.rmSync(path.dirname(copy), { recursive: true, force: true })
  fs.cpSync(layer, copy, { recursive: true })
  const exe = path.join(copy, 'python3.12')
  fs.copyFileSync(host, exe)
  fs.chmodSync(exe, 0o755)
  try {
    return use(exe)
  } finally {
    fs.rmSync(path.dirname(copy), { recursive: true, force: true })
  }
}

// 동봉 파이썬이 제 층과 앱 층 밖을 보지 않는가 - 사람의 파이썬 설정을 흉내 낸 환경으로 띄워 잰다(`stage-runtime.mjs` 의 verifyIsolation 과 같은 물음)
export function verifyIsolation(exe) {
  const probe = 'import json, sys; print(json.dumps({"path": sys.path, "prefix": sys.prefix, "isolated": sys.flags.isolated, "ignore_env": sys.flags.ignore_environment, ' +
    '"modules": sorted(m for m in ("site", "sitecustomize", "usercustomize") if m in sys.modules)}))'
  const poisoned = { ...process.env, PYTHONPATH: '/nabla-poisoned-path', PYTHONHOME: '/nabla-poisoned-home', PYTHONUSERBASE: '/nabla-poisoned-user' }
  const got = JSON.parse(capture(exe, ['-X', 'utf8', '-B', '-c', probe], { env: poisoned, cwd: path.parse(exe).root }))
  const layer = path.dirname(exe)
  const allowed = [layer, path.join(layer, '..', 'app')].map((dir) => path.resolve(dir))
  const stray = got.path.filter((entry) => !allowed.some((dir) => path.resolve(entry) === dir || path.resolve(entry).startsWith(dir + path.sep)))
  if (stray.length || path.resolve(got.prefix) !== layer || !got.isolated || !got.ignore_env || got.modules.length) {
    throw new Error(`runtime isolation check failed: ${JSON.stringify({ stray, ...got })}`)
  }
}
