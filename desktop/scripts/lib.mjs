// 빌드 스크립트 공용 — 명령 실행, 해시, 공개물 위생 검사(D145).
import { spawnSync } from 'node:child_process'
import crypto from 'node:crypto'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { Worker } from 'node:worker_threads'
import zlib from 'node:zlib'

export const DESKTOP = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
export const REPO = path.resolve(DESKTOP, '..')
export const STAGING = path.join(DESKTOP, 'staging')

// Windows 에서는 System32 의 bsdtar 를 쓴다 — Git Bash 의 GNU tar 가 PATH 앞에 있으면 `C:\…` 의 `C:` 를 원격 호스트로 읽는다.
export function tarBin() {
  if (process.platform !== 'win32') return 'tar'
  const system = path.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'tar.exe')
  return fs.existsSync(system) ? system : 'tar'
}

export function readJson(file) {
  return JSON.parse(fs.readFileSync(file, 'utf8'))
}

// uv --version 은 판 뒤에 빌드 정보가 올 수 있다.
export function matchesUvVersion(output, expected) {
  const match = /^uv[ \t]+(\S+)/.exec(output?.trim() ?? '')
  return match !== null && match[1] === expected
}

// 위생 목록 — `release-hygiene.json` 에 관리자의 개인 식별자(NABLA_RELEASE_FORBIDDEN_STRINGS, 쉼표 구분)를 더한다. 이름은 추적 파일에 적지 않는다 —
// 공개될 목록에 적으면 그것이 곧 새는 것이다. 앞뒤 공백을 걷고 빈 항목은 버린다(scripts/internal_skills.py 의 hygiene_rules 와 같은 규칙).
export const FORBIDDEN_STRINGS_ENV = 'NABLA_RELEASE_FORBIDDEN_STRINGS'

export function extraForbiddenStrings(env = process.env) {
  return String(env[FORBIDDEN_STRINGS_ENV] ?? '').split(',').map((item) => item.trim()).filter(Boolean)
}

export function hygieneRules(env = process.env) {
  const rules = readJson(path.join(DESKTOP, 'release-hygiene.json'))
  return { ...rules, forbidden_strings: [...new Set([...rules.forbidden_strings, ...extraForbiddenStrings(env)])] }
}

// electron-builder 는 extraResources 를 복사할 때 `.gitkeep` · `.DS_Store` 와 빈 폴더를 조용히 버린다. 스테이징에서 먼저 빼
// 두어야 build.mjs 의 "스테이징 == 설치 파일 안" 대조가 맞는다(폴더는 백엔드가 쓸 때 만든다).
const DROPPED = new Set(['.gitkeep', '.DS_Store'])

export function copy(from, to) {
  fs.mkdirSync(path.dirname(to), { recursive: true })
  fs.cpSync(from, to, {
    recursive: true, errorOnExist: true, force: false, verbatimSymlinks: true,
    filter: (src) => !DROPPED.has(path.basename(src)),
  })
}

// 앱 층 - 아카이브한 트리(src)에서 `app_layer` 와 `optional_app_layer` 를 app 에 복사한다. `app_layer` 의 항목이 없으면 cpSync 가 멈추고
// (조용히 건너뛰지 않는다), `optional_app_layer` 의 항목(Del 의 `agents`)은 트리에 없을 때만 건너뛴다 - Del 을 뺀 판도 스테이징이 선다.
// 있는지는 링크를 따라가지 않고 잰다(깨진 링크는 있는 것으로 보고 cpSync 에 맡긴다). 복사한 항목과 건너뛴 항목을 돌려준다.
// `left_out` 은 우리 서버에서만 도는 셈이라(D774) 싣지 않는다. 그 이름이 트리에 없으면 멈춘다 - 파일을 옮긴 뒤에 조용히 실리지 않게.
// `left_out_on` 은 다른 운영체제만 쓰는 파일이다(D832) - 이름이 낡지 않았는지는 `tests/governance/test_desktop_app_layer_contract.py` 가 잰다.
export function stageAppLayer(src, app, rules, platform = 'win32') {
  const staged = []
  const skipped = []
  for (const rel of rules.app_layer) {
    copy(path.join(src, rel), path.join(app, rel))
    staged.push(rel)
  }
  for (const rel of rules.optional_app_layer) {
    if (!fs.lstatSync(path.join(src, rel), { throwIfNoEntry: false })) {
      skipped.push(rel)
      continue
    }
    copy(path.join(src, rel), path.join(app, rel))
    staged.push(rel)
  }
  for (const rel of rules.left_out) fs.rmSync(path.join(app, rel), { recursive: true })
  for (const rel of (rules.left_out_on || {})[platform] || []) fs.rmSync(path.join(app, rel), { force: true })
  return { staged, skipped }
}

export function run(cmd, args, opts = {}) {
  const shown = [cmd, ...args].join(' ')
  console.log(`> ${shown}`)
  const { cwd, env, windowsVerbatimArguments, stdio = 'inherit', encoding } = opts
  const res = spawnSync(cmd, args, { cwd, env, windowsVerbatimArguments, stdio, encoding, shell: false })
  if (res.error) throw res.error
  if (res.status !== 0) throw new Error(`command failed (${res.status}): ${shown}`)
  return res
}

export function capture(cmd, args, opts = {}) {
  const { cwd, env, windowsVerbatimArguments, input } = opts
  const res = spawnSync(cmd, args, { cwd, env, windowsVerbatimArguments, input, encoding: 'utf8', maxBuffer: 64 * 1024 * 1024, shell: false })
  if (res.error) throw res.error
  if (res.status !== 0) throw new Error(`command failed (${res.status}): ${cmd} ${args.join(' ')}\n${res.stderr}`)
  return res.stdout
}

export function sha256File(file) {
  return crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex')
}

export function sha256Text(text) {
  return crypto.createHash('sha256').update(text).digest('hex')
}

// `--key value` 와 `--key=value` 둘 다 받고, 스크립트가 아는 키(`allowed`)가 아니면 거절한다 — 오타(`--verison`)나
// `--version=…` 이 조용히 버려져 엉뚱한 판의 설치 파일이 나오지 않게.
export function parseArgs(argv, defaults = {}, allowed = Object.keys(defaults)) {
  const out = { ...defaults }
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i]
    if (!a.startsWith('--')) throw new Error(`unexpected argument: ${a}`)
    let key = a.slice(2)
    let value
    const eq = key.indexOf('=')
    if (eq >= 0) {
      value = key.slice(eq + 1)
      key = key.slice(0, eq)
    } else {
      const next = argv[i + 1]
      if (next !== undefined && !next.startsWith('--')) { value = next; i++ } else value = true
    }
    if (!allowed.includes(key)) throw new Error(`unknown option --${key} (expected: ${allowed.map((k) => '--' + k).join(', ')})`)
    out[key] = value
  }
  return out
}

// 판 손잡이 값 — 시험판은 낮은 대역(예: 0.0.1401)을 쓰고, 꼴이 틀리면 굽기 전에 멈춘다.
export function checkVersion(version) {
  if (version !== undefined && (typeof version !== 'string' || !/^\d+\.\d+\.\d+$/.test(version))) {
    throw new Error(`--version must look like 1.2.3, got ${JSON.stringify(version)}`)
  }
  return version
}

export function* walk(dir) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name)
    if (entry.isSymbolicLink()) throw new Error(`symbolic link in a shipped tree: ${full}`)
    if (entry.isDirectory()) yield* walk(full)
    else yield full
  }
}

function globToRegex(glob) {
  return new RegExp('^' + glob.split('*').map((s) => s.replace(/[.+?^${}()|[\]\\]/g, '\\$&')).join('.*') + '$', 'i')
}

// ASCII 글자만 소문자로 — 바이트를 latin1 로 풀어 소문자화하면 UTF-8 의 2바이트 문자(라틴 확장 · 그리스 · 키릴)의 선행 바이트가
// 바뀌어 그런 금지어는 영원히 안 걸린다. 한글처럼 대소문자가 없는 글자는 바이트 그대로 비교한다.
export function asciiLower(buf) {
  const out = Buffer.from(buf)
  for (let i = 0; i < out.length; i++) if (out[i] >= 0x41 && out[i] <= 0x5a) out[i] += 0x20
  return out
}

// 공개물 위생 검사 — 경로 이름(파일 · 폴더 한 조각)과 내용(UTF-8 바이트, ASCII 대소문자 무시). 걸린 곳 목록을 돌려준다.
export function privateSkillMentions(text, names) {
  return names.filter((name) => {
    const escaped = name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
    return new RegExp(`(?<![a-z0-9_])${escaped}(?![a-z0-9_])`, 'i').test(text)
  })
}

// `.br` 는 푼 바이트로 잰다 — 미리 압축한 화면 묶음 · 엔진 층의 글이 압축 바이트 뒤에 숨지 않게. 풀지 못하면 걸린 것으로 적는다.
export function hygieneScan(root, { forbiddenPaths, forbiddenStrings, privateSkillNames = [], skip = () => false }) {
  const pathRules = forbiddenPaths.map(globToRegex)
  const needles = forbiddenStrings.map((s) => asciiLower(Buffer.from(s, 'utf8')))
  const hits = []
  for (const file of walk(root)) {
    const rel = path.relative(root, file)
    if (skip(rel)) continue
    const parts = rel.split(path.sep)
    if (parts.some((part) => pathRules.some((rx) => rx.test(part)))) hits.push({ file: rel, why: 'forbidden path' })
    const name = asciiLower(Buffer.from(rel, 'utf8'))
    let bytes = fs.readFileSync(file)
    if (rel.endsWith('.br')) {
      try {
        bytes = zlib.brotliDecompressSync(bytes)
      } catch {
        hits.push({ file: rel, why: 'a .br file that does not decode' })
      }
    }
    const lower = asciiLower(bytes)
    for (const _name of privateSkillMentions(rel + '\n' + lower.toString('utf8'), privateSkillNames)) hits.push({ file: rel, why: 'names a private skill' })
    for (let i = 0; i < needles.length; i++) {
      if (name.includes(needles[i])) hits.push({ file: rel, why: `name contains "${forbiddenStrings[i]}"` })
      if (lower.includes(needles[i])) hits.push({ file: rel, why: `contains "${forbiddenStrings[i]}"` })
    }
  }
  return hits
}

// 화면 묶음의 미리 압축(D685 M3) — 엔진 웹의 큰 자산(Office WASM · Noto CJK 글꼴 · 묶음 조각)이 설치 폴더를 그대로 부풀리지 않게, 압축이 되는 꼴의
// 1 KiB 넘는 파일을 Brotli 11 로 구워 더 작을 때만 원본을 `<파일>.br` 로 바꾼다. 백엔드의 `static_ui` 가 `br` 을 받는 클라이언트에는 그대로, 아니면
// 풀어서 낸다. 고지 글과 Liberation 글꼴은 그대로 둔다 - pdf.js 의 Liberation Sans 1.07.4(D666)는 고치지 않은 바이트로 싣는다. 같은 Node 와 같은
// 입력이면 같은 바이트다(품질 11 · 크기 힌트, 엔진 층의 예전 압축과 같은 인자).
// Windows 판은 누르는 일을 동봉 파이썬에 맡긴다(`squeeze`) - 설치 파일은 푼 파일을 싣고 그 PC 가 같은 코드로 다시 누르므로(D875, backend/install_finish.py) 굽기와 같은
// 바이트여야 한다.
export const PRECOMPRESS_EXTENSIONS = Object.freeze(['.js', '.mjs', '.css', '.svg', '.json', '.wasm', '.otf', '.ttf'])
const PRECOMPRESS_MIN_BYTES = 1024
// 묶음 뿌리의 크기 표 - 바꾼 파일마다 `[.br 바이트, 푼 바이트]`. 백엔드(`backend/static_ui.py` 의 같은 이름)가 `br` 을 받지 않는 클라이언트의
// HEAD · 응답에 `.br` 을 풀지 않고 푼 크기를 적는다. 화면 경로로는 내지 않는다
export const PRECOMPRESS_META = '.nabla-br-meta.json'
const PRECOMPRESS_KEEP = /^(?:licen[cs]e|notice|copying|copyright|authors)|^third-party-licenses\.json$|^liberation[^/\\]*\.ttf$|^\.nabla-br-meta\.json$/i

export function precompresses(rel, bytes) {
  const name = path.basename(rel)
  return bytes > PRECOMPRESS_MIN_BYTES && PRECOMPRESS_EXTENSIONS.includes(path.extname(name).toLowerCase()) && !PRECOMPRESS_KEEP.test(name)
}

const PRECOMPRESS_WORKER_MIN_BYTES = 256 * 1024
const PRECOMPRESS_WORKER_SOURCE = `'use strict'
const fs = require('node:fs')
const zlib = require('node:zlib')
const { parentPort } = require('node:worker_threads')
parentPort.on('message', (file) => {
  try {
    const raw = fs.readFileSync(file)
    const encoded = zlib.brotliCompressSync(raw, {
      params: {
        [zlib.constants.BROTLI_PARAM_QUALITY]: zlib.constants.BROTLI_MAX_QUALITY,
        [zlib.constants.BROTLI_PARAM_SIZE_HINT]: raw.length,
      },
    })
    if (encoded.length < raw.length) {
      fs.writeFileSync(file + '.br', encoded)
      fs.rmSync(file)
      parentPort.postMessage({ ok: true, file, rawBytes: raw.length, storedBytes: encoded.length, replaced: true })
    } else {
      parentPort.postMessage({ ok: true, file, rawBytes: raw.length, storedBytes: raw.length, replaced: false })
    }
  } catch (err) {
    parentPort.postMessage({ ok: false, error: err && err.stack ? err.stack : String(err) })
  }
})
`

export function defaultPrecompressConcurrency() {
  const cpus = typeof os.availableParallelism === 'function' ? os.availableParallelism() : os.cpus().length
  return Math.max(4, Math.min(cpus, 8))
}

function brotli(raw) {
  return new Promise((resolve, reject) => {
    zlib.brotliCompress(raw, {
      params: { [zlib.constants.BROTLI_PARAM_QUALITY]: zlib.constants.BROTLI_MAX_QUALITY, [zlib.constants.BROTLI_PARAM_SIZE_HINT]: raw.length },
    }, (err, out) => (err ? reject(err) : resolve(out)))
  })
}

async function precompressWithWorkers(entries, workerCount, onResult) {
  let next = 0
  let remaining = entries.length
  const workers = []
  try {
    await new Promise((resolve, reject) => {
      let settled = false
      const fail = (err) => {
        if (settled) return
        settled = true
        reject(err)
      }
      const dispatch = (worker) => {
        if (settled) return
        if (next < entries.length) worker.postMessage(entries[next++].file)
      }
      for (let i = 0; i < workerCount; i++) {
        const worker = new Worker(PRECOMPRESS_WORKER_SOURCE, { eval: true })
        workers.push(worker)
        worker.on('message', (msg) => {
          if (settled) return
          if (!msg || !msg.ok) {
            fail(new Error(msg && msg.error ? msg.error : 'precompress worker failed'))
            return
          }
          onResult(msg)
          remaining -= 1
          if (remaining === 0) {
            settled = true
            resolve()
          } else {
            dispatch(worker)
          }
        })
        worker.on('error', fail)
        worker.on('exit', (code) => {
          if (!settled && remaining > 0) fail(new Error(`precompress worker exited early (${code})`))
        })
        dispatch(worker)
      }
    })
  } finally {
    await Promise.allSettled(workers.map((worker) => worker.terminate()))
  }
}

// 압축은 4스레드 이하 · 작은 묶음은 libuv 스레드 풀에서, 큰 묶음의 높은 병렬도는 Worker 스레드 풀에서 큰 파일부터(LPT) 처리한다.
// 후보 수 · 바꾼 수와 바꾸기 전 · 뒤의 바이트를 돌려주고 크기 표를 쓴다(다시 돌려도 앞의 항목은 남는다).
// `squeeze` 는 (묶음 안의 경로들) → `{ 경로: [.br 바이트, 푼 바이트] }` - 줄지 않아 그대로 둔 파일은 답에 없다.
export async function precompressBundle(root, { concurrency = defaultPrecompressConcurrency(), squeeze = null } = {}) {
  const entries = []
  let totalBytes = 0
  for (const file of walk(root)) {
    const size = fs.statSync(file).size
    if (precompresses(path.relative(root, file), size)) {
      entries.push({ file, size })
      totalBytes += size
    }
  }
  entries.sort((a, b) => b.size - a.size || (a.file < b.file ? -1 : a.file > b.file ? 1 : 0))
  const out = { candidates: entries.length, replaced: 0, rawBytes: 0, storedBytes: 0 }
  const metaFile = path.join(root, PRECOMPRESS_META)
  const sizes = fs.existsSync(metaFile) ? { ...JSON.parse(fs.readFileSync(metaFile, 'utf8')).files } : {}
  const record = ({ file, rawBytes, storedBytes, replaced }) => {
    out.rawBytes += rawBytes
    out.storedBytes += storedBytes
    if (replaced) {
      sizes[path.relative(root, file).split(path.sep).join('/')] = [storedBytes, rawBytes]
      out.replaced += 1
    }
  }
  const workerCount = Math.max(1, Math.min(Math.floor(concurrency) || 1, entries.length))
  if (squeeze) {
    const packed = entries.length ? await squeeze(entries.map(({ file }) => path.relative(root, file).split(path.sep).join('/'))) : {}
    for (const { file, size } of entries) {
      const [storedBytes, rawBytes] = packed[path.relative(root, file).split(path.sep).join('/')] || [size, size]
      record({ file, rawBytes, storedBytes, replaced: storedBytes < rawBytes })
    }
  } else if (entries.length > 0) {
    if (workerCount > 4 && entries.length > 4 && totalBytes >= PRECOMPRESS_WORKER_MIN_BYTES) {
      await precompressWithWorkers(entries, workerCount, record)
    } else {
      let next = 0
      async function work() {
        while (next < entries.length) {
          const { file } = entries[next++]
          const raw = fs.readFileSync(file)
          const encoded = await brotli(raw)
          if (encoded.length < raw.length) {
            fs.writeFileSync(`${file}.br`, encoded)
            fs.rmSync(file)
            record({ file, rawBytes: raw.length, storedBytes: encoded.length, replaced: true })
          } else {
            record({ file, rawBytes: raw.length, storedBytes: raw.length, replaced: false })
          }
        }
      }
      await Promise.all(Array.from({ length: workerCount }, work))
    }
  }
  const sorted = Object.fromEntries(Object.entries(sizes).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)))
  fs.writeFileSync(metaFile, `${JSON.stringify({ schema: 1, files: sorted })}\n`)
  return out
}

// Windows 판이 싣지 않는 문서 미리보기의 한중일 글꼴 다섯(D875) - 화면은 이것이 없으면 백엔드에 묻고, 백엔드는 그 PC 에 깔린 글꼴을 준다(`backend/preview_fonts.py` 의 FACES).
// 글꼴 꾸러미가 바뀌어 다섯이 아니면 멈춘다: 백엔드가 모르는 글꼴을 빼면 그 글자가 사라진다.
export const PREVIEW_FONTS = Object.freeze(['NotoSansJP', 'NotoSansKR', 'NotoSansSC', 'NotoSansTC', 'NotoSerifSC'].map((name) => `${name}-Regular.otf`))
export function dropPreviewFonts(dist) {
  const assets = path.join(dist, 'assets')
  const built = fs.readdirSync(assets).filter((name) => name.endsWith('.otf'))
  const named = built.map((name) => name.replace(/-[\w-]{8}\.otf$/, '.otf')).sort()
  if (named.join() !== PREVIEW_FONTS.join()) throw new Error(`the screen bundle holds other .otf fonts than the five the backend can answer for: ${named.join(', ') || 'none'}`)
  let bytes = 0
  for (const name of built) {
    bytes += fs.statSync(path.join(assets, name)).size
    fs.rmSync(path.join(assets, name))
  }
  return bytes
}

// 두 트리의 파일 목록과 크기가 같은가 — 스테이징한 층이 설치 파일 안으로 빠짐없이 들어갔는지 본다(electron-builder 는
// `.gitkeep` · `.DS_Store` 와 빈 폴더를 조용히 버린다). 다른 것 목록을 돌려준다.
export function compareTrees(expected, actual) {
  const list = (root) => {
    const map = new Map()
    for (const file of walk(root)) map.set(path.relative(root, file), fs.statSync(file).size)
    return map
  }
  const a = list(expected)
  const b = list(actual)
  const diffs = []
  for (const [rel, size] of a) {
    if (!b.has(rel)) diffs.push(`missing in package: ${rel}`)
    else if (b.get(rel) !== size) diffs.push(`size differs: ${rel} (${size} vs ${b.get(rel)})`)
  }
  for (const rel of b.keys()) if (!a.has(rel)) diffs.push(`only in package: ${rel}`)
  return diffs
}

// 받을 파일 이름 — URL 조각을 먼저 풀고(디코딩 뒤 되살아난 구분자 · `..` 를 막는다) 단순한 이름일 때만 `dir` 아래 경로를 준다.
// stage-runtime 의 같은 규칙을 엔진 층(stage-engine)이 쓰도록 여기에 둔다.
export function downloadPath(url, dir) {
  const name = path.posix.basename(decodeURIComponent(new URL(url).pathname).replace(/\\/g, '/'))
  if (!/^[A-Za-z0-9._+-]+$/.test(name) || name === '.' || name === '..') throw new Error(`refusing download file name: ${name}`)
  const root = path.resolve(dir)
  const dest = path.resolve(root, name)
  if (path.dirname(dest) !== root) throw new Error(`download file escapes the download folder: ${name}`)
  return dest
}

// 받은 바이트는 `.part` 에 쓰고 sha256 이 맞을 때만 제 이름으로 옮긴다. 이미 맞는 파일이 있으면 받지 않는다.
export async function downloadVerified(url, dest, sha256) {
  if (fs.existsSync(dest) && sha256File(dest) === sha256) return false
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
  return true
}

// 엔진 층(WS14 채팅 엔진 데스크톱 설계 §3)의 고정 파일 둘 — `desktop/engine.json`(포크 커밋 · 엔진 판 · 굽기 규칙 번호)과 `runtime.json` 의 `node` 칸.
// 엔진 판은 포크가 굽는 `<서버 판>-nabla.<40자 커밋>` 이다(포크 interface.md 2a절) — 커밋이 판에 들어가야 건강 응답만으로 어느 빌드인지 안다.
export const ENGINE_PLATFORM = 'win32-x64'
export const MAC_ENGINE_PLATFORM = 'darwin-arm64'                           // 맥 앱의 층(D832) - 아래 셋은 이 값을 주지 않으면 Windows 의 층을 잰다
export const ENGINE_MANIFEST = '.nabla-engine.json'
const engineNode = (platform) => (platform === MAC_ENGINE_PLATFORM ? 'node/node' : 'node/node.exe')
// 층이 반드시 가져야 하는 파일 — 엔진은 `node\node.exe server\apps\server\dist\bin.mjs serve` 로 뜬다. 층은 서버만 싣는다 - 엔진 웹은 화면 묶음
// (`frontend/dist`)이 함께 굽는다(D685 M3). 핀이 그 전의 커밋이면 층에 `dist/client` 가 남아 있어도 된다(핀을 옮기는 PR 이 걷는다)
export const engineRequiredFiles = (platform = ENGINE_PLATFORM) => [
  engineNode(platform),
  'node/LICENSE',
  'server/package.json',
  'server/apps/server/dist/bin.mjs',
  'server/apps/server/dist/claude-history-worker.mjs',
]
export const ENGINE_REQUIRED_FILES = engineRequiredFiles()

const HEX40 = /^[0-9a-f]{40}$/
const HEX64 = /^[0-9a-f]{64}$/

// 엔진 저장소 이름의 꼴(`<조직>/<저장소>`, GitHub 이름 규칙)과, 주인이 아직 고르지 않았다는 표지(D665). 이름은 `engine.json` 한 곳에만 둔다 —
// release.yml · 스크립트는 그 칸을 읽고, 표지가 있는 동안 릴리스판은 엔진을 싣지 않는다(builder-config 의 engineGate).
const REPOSITORY = /^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})\/[A-Za-z0-9._-]{1,100}$/
export const ENGINE_REPOSITORY_PENDING = "pending the owner's choice"

// `engine.json` 이 꼴에 맞는가 — 틀리면 굽기 전에 멈춘다(엉뚱한 커밋 · 판의 층이 나가지 않게). `repository` 는 릴리스 러너가 클론할 공개 엔진
// 저장소(없어도 되는 칸 — 지어낸 핀으로 재는 시험이 있다), `repository_status` 는 있으면 정확히 ENGINE_REPOSITORY_PENDING 이다.
export function checkEnginePin(pin) {
  if (!pin || typeof pin !== 'object') throw new Error('engine.json must be an object')
  if (typeof pin.commit !== 'string' || !HEX40.test(pin.commit)) throw new Error(`engine.json commit must be 40 lowercase hex characters, got ${JSON.stringify(pin.commit)}`)
  const m = typeof pin.version === 'string' ? pin.version.match(/^(\d+\.\d+\.\d+)-nabla\.([0-9a-f]{40})$/) : null
  if (!m || m[2] !== pin.commit) throw new Error(`engine.json version must be <x.y.z>-nabla.${pin.commit}, got ${JSON.stringify(pin.version)}`)
  if (!Number.isInteger(pin.recipe) || pin.recipe < 1) throw new Error(`engine.json recipe must be a whole number of at least 1, got ${JSON.stringify(pin.recipe)}`)
  if (pin.repository !== undefined && (typeof pin.repository !== 'string' || !REPOSITORY.test(pin.repository) || pin.repository.split('/')[1].startsWith('.'))) {
    throw new Error(`engine.json repository must look like <owner>/<repo>, got ${JSON.stringify(pin.repository)}`)
  }
  if (pin.repository_status !== undefined && pin.repository_status !== ENGINE_REPOSITORY_PENDING) {
    throw new Error(`engine.json repository_status is either absent or ${JSON.stringify(ENGINE_REPOSITORY_PENDING)}, got ${JSON.stringify(pin.repository_status)}`)
  }
  if (pin.repository_status !== undefined && pin.repository === undefined) throw new Error('engine.json repository_status needs a repository')
  return pin
}

// 핀의 엔진 저장소를 주인이 아직 고르지 않았는가(이름이 없어도 고르지 않은 것이다)
export function engineRepositoryPending(pin) {
  return pin.repository === undefined || pin.repository_status === ENGINE_REPOSITORY_PENDING
}

// `--fork` 가 클론 주소인가 — 받는 꼴은 넷(https · ssh · scp 꼴 `git@host:path` · 시험용 file)뿐이다. `ext::` 같은 git 의 다른 전송은 받지 않는다.
export function isCloneUrl(value) {
  return typeof value === 'string' && /^(?:https:\/\/[^\s]+|ssh:\/\/[^\s]+|file:\/\/[^\s]+|git@[A-Za-z0-9.-]+:[^\s]+)$/.test(value)
}

// 핀이 이름 붙인 공개 엔진 저장소의 클론 주소(GitHub 익명 https)
export function engineCloneUrl(pin) {
  if (pin.repository === undefined) throw new Error('engine.json names no engine repository')
  return `https://github.com/${pin.repository}.git`
}

// 릴리스 스모크의 엔진 판정(D665) — 감독이 데이터 뿌리에 쓴 상태 파일(`engine.json`)이 이 기계의 루프백 출처와 층의 판을 말하는가.
// 어긋난 것 목록(비면 통과). 출처를 재기 전에는 그 주소로 아무것도 묻지 않는다.
export function engineStateProblems(state, version) {
  if (!state || typeof state !== 'object') return ['the supervisor wrote no engine state']
  const problems = []
  if (typeof state.origin !== 'string' || !/^http:\/\/127\.0\.0\.1:\d{2,5}$/.test(state.origin)) {
    problems.push(`the engine origin is ${JSON.stringify(state.origin)}, not http://127.0.0.1:<port>`)
  }
  if (!Number.isInteger(state.pid) || state.pid <= 0) problems.push(`the engine pid is ${JSON.stringify(state.pid)}`)
  if (state.version !== version) problems.push(`the supervisor runs engine ${JSON.stringify(state.version)}, not the layer's ${JSON.stringify(version)}`)
  return problems
}

// 엔진의 건강 응답(`/api/nabla/health`)이 Nabla 의 엔진이고 층의 판인가 — 어긋난 것 목록(비면 통과)
export function engineHealthProblems(health, version) {
  if (!health || typeof health !== 'object') return ['the engine health did not answer with JSON']
  const problems = []
  if (health.ok !== true) problems.push(`the engine health says ok ${JSON.stringify(health.ok)}`)
  if (health.product !== 'Nabla') problems.push(`the engine health names ${JSON.stringify(health.product)}, not Nabla`)
  if (health.version !== version) problems.push(`the engine reports ${JSON.stringify(health.version)}, not the layer's ${JSON.stringify(version)}`)
  return problems
}

// 클론과 그 fetch 에 git 이 쓸 수 있는 전송 — isCloneUrl 과 같은 넷. 서브모듈 · 리다이렉트가 다른 전송으로 새지 않게 그 프로세스에만 건다.
const CLONE_PROTOCOLS = 'https:ssh:file'

// 클론 주소의 엔진 저장소를 `dir` 에 bare 로 받아(있으면 같은 주소일 때만 다시 fetch) 고정 커밋이 그 안에 있게 한다. 가지 끝이 아닌 커밋은
// 그 커밋 하나를 따로 fetch 한다(GitHub 은 닿을 수 있는 커밋의 SHA fetch 를 받는다). 태그는 받지 않는다. 끝나면 `dir` 을 돌려준다 —
// stage-engine 이 그것을 포크 자리에 놓고 평소처럼 `worktree add --detach` 한다.
export function ensureEngineClone({ url, dir, commit, env = process.env }) {
  if (!isCloneUrl(url)) throw new Error(`not a clone URL this script takes (https, ssh, git@host:path or file): ${JSON.stringify(url)}`)
  const gitEnv = { ...env, GIT_ALLOW_PROTOCOL: CLONE_PROTOCOLS, GIT_TERMINAL_PROMPT: '0' }
  const git = (args, opts = {}) => spawnSync('git', args, { env: gitEnv, encoding: 'utf8', windowsHide: true, ...opts })
  const must = (args, what) => {
    const res = git(args, { stdio: ['ignore', 'pipe', 'pipe'] })
    if (res.error || res.status !== 0) throw new Error(`${what} failed: ${(res.stderr || String(res.error || '')).trim()}`)
    return (res.stdout || '').trim()
  }
  if (fs.existsSync(dir)) {
    const bare = git(['-C', dir, 'rev-parse', '--is-bare-repository'])
    if (bare.status !== 0 || bare.stdout.trim() !== 'true') throw new Error(`${dir} exists and is not a bare clone; remove it and stage again`)
    const origin = git(['-C', dir, 'config', '--get', 'remote.origin.url'])
    if (origin.status !== 0 || origin.stdout.trim() !== url) {
      throw new Error(`${dir} is a clone of ${JSON.stringify(origin.stdout.trim())}, not ${url}; remove it and stage again`)
    }
    must(['-C', dir, 'fetch', '--no-tags', '--prune', 'origin', '+refs/heads/*:refs/heads/*'], `git fetch of ${url}`)
  } else {
    fs.mkdirSync(path.dirname(dir), { recursive: true })
    must(['clone', '--bare', '--no-tags', '--', url, dir], `git clone of ${url}`)
  }
  const has = () => git(['-C', dir, 'cat-file', '-e', `${commit}^{commit}`]).status === 0
  if (!has()) {
    const res = git(['-C', dir, 'fetch', '--no-tags', 'origin', commit], { stdio: ['ignore', 'pipe', 'pipe'] })
    if (res.error || res.status !== 0 || !has()) throw new Error(`the pinned engine commit ${commit} is not in ${url}: ${(res.stderr || '').trim()}`)
  }
  return dir
}

// `runtime.json` 의 `node` 칸 — 공식 zip 의 주소 · sha256 과 그 안의 `node.exe` sha256(둘 다 nodejs.org 의 SHASUMS256.txt 에 있다).
export function checkNodeSpec(node) {
  if (!node || typeof node !== 'object') throw new Error('runtime.json has no node entry')
  const v = node.version
  if (typeof v !== 'string' || !/^\d+\.\d+\.\d+$/.test(v)) throw new Error(`runtime.json node.version must look like 26.13.1, got ${JSON.stringify(v)}`)
  const stem = `node-v${v}-win-x64`
  if (node.url !== `https://nodejs.org/dist/v${v}/${stem}.zip`) throw new Error(`runtime.json node.url must be the official ${stem}.zip on nodejs.org, got ${JSON.stringify(node.url)}`)
  if (typeof node.sha256 !== 'string' || !HEX64.test(node.sha256)) throw new Error('runtime.json node.sha256 must be 64 lowercase hex characters')
  if (typeof node.exe_sha256 !== 'string' || !HEX64.test(node.exe_sha256)) throw new Error('runtime.json node.exe_sha256 must be 64 lowercase hex characters')
  const members = [`${stem}/node.exe`, `${stem}/LICENSE`]
  if (JSON.stringify(node.members) !== JSON.stringify(members)) throw new Error(`runtime.json node.members must be ${JSON.stringify(members)}`)
  return node
}

const PRINTABLE_ASCII_OR_SPACE = /^[ -~]*$/u
const SAFE_BASE_PATH_ASCII = /^[!-~]+$/u
const SAFE_BASE_PATH_SEGMENT = /^[A-Za-z0-9._~-]+$/u
const RESERVED_SINGLE_SEGMENT_MOUNT_PATHS = new Set(['api', 'ws', 'oauth', '.well-known', 'mcp', 'assets', 'guest', 'pair'])

// 엔진 웹 번들 base path 정규화 — 빈 값/`/` 는 루트(""), 그 외는 `/api/runtime` 같은 선행 슬래시 경로.
// Engine `packages/shared/src/runtimeBasePath.ts` 의 `normalizeRuntimeBasePathStrict` 와 허용 문법을 일치시킨다.
export function normalizeEngineBasePath(raw) {
  if (raw === undefined || raw === null) return ''
  if (typeof raw !== 'string') throw new Error(`--base-path must be a string, got ${JSON.stringify(raw)}`)
  if (!PRINTABLE_ASCII_OR_SPACE.test(raw)) {
    throw new Error(`invalid engine base path: ${JSON.stringify(raw)}`)
  }
  const trimmed = raw.trim()
  if (!trimmed || trimmed === '/') return ''
  if (!SAFE_BASE_PATH_ASCII.test(trimmed)) {
    throw new Error(`invalid engine base path: ${JSON.stringify(raw)}`)
  }
  if (
    !trimmed.startsWith('/') ||
    trimmed.includes('//') ||
    trimmed.includes('..') ||
    trimmed.includes('\\') ||
    trimmed.includes(':') ||
    trimmed.includes('?') ||
    trimmed.includes('#')
  ) {
    throw new Error(`invalid engine base path: ${JSON.stringify(raw)}`)
  }
  const withoutEdgeSlashes = trimmed.replace(/^\/+|\/+$/gu, '')
  const segments = withoutEdgeSlashes.split('/')
  if (!segments.length || segments.some((s) => !s || s === '.' || s === '..' || !SAFE_BASE_PATH_SEGMENT.test(s))) {
    throw new Error(`invalid engine base path segments: ${JSON.stringify(raw)}`)
  }
  if (segments.length === 1 && RESERVED_SINGLE_SEGMENT_MOUNT_PATHS.has(segments[0].toLowerCase())) {
    throw new Error(`engine base path ${JSON.stringify(`/${segments[0]}`)} collides with a reserved engine route`)
  }
  return `/${segments.join('/')}`
}

// 층의 내용을 정하는 것 — 포크 커밋(포크 쪽 굽기 · 걷기 규칙이 그 커밋에 들었다) · 엔진 판 · Node zip 과 node.exe · 이쪽의 굽기 규칙 번호 · 선택 basePath.
// 같으면 같은 바이트를 다시 쓴다 — 업데이트의 차등 다운로드가 이 층을 건너뛴다(설계 §9).
export function engineKey(pin, node, basePath = '', platform = ENGINE_PLATFORM) {
  const normBase = normalizeEngineBasePath(basePath)
  const parts = [
    `recipe ${pin.recipe}`, `commit ${pin.commit}`, `version ${pin.version}`, `platform ${platform}`,
    `node ${node.version} ${node.url} ${node.sha256} ${node.exe_sha256} ${node.members.join(',')}`,
    ...(normBase ? [`basePath ${normBase}`] : []),
  ]
  return sha256Text(parts.join('\n')).slice(0, 16)
}

// 층 아래 모든 파일(뿌리의 매니페스트만 빼고)의 `/` 경로 → sha256. 링크가 있으면 walk 가 멈춘다(설치 파일이 링크를 싣지 못한다).
export function hashTree(root, skip = (rel) => rel === ENGINE_MANIFEST) {
  const files = new Map()
  for (const file of walk(root)) {
    const rel = path.relative(root, file).split(path.sep).join('/')
    if (!skip(rel)) files.set(rel, sha256File(file))
  }
  return files
}

// 포크가 쓴 매니페스트가 고정 파일 · 실제 층과 맞는가 — 어긋난 것 목록(비면 통과). files 는 hashTree 의 결과다.
export function engineManifestProblems({ manifest, pin, node, key, files, platform = ENGINE_PLATFORM }) {
  const problems = []
  const want = (label, got, expected) => { if (got !== expected) problems.push(`${label} is ${JSON.stringify(got)}, expected ${JSON.stringify(expected)}`) }
  if (!manifest || typeof manifest !== 'object') return ['the layer has no readable manifest']
  want('manifest schema', manifest.schema, 1)
  want('manifest commit', manifest.commit, pin.commit)
  want('manifest version', manifest.version, pin.version)
  want('manifest dirty', manifest.dirty, false)
  want('manifest platform', manifest.platform, platform)
  if (key !== undefined) want('manifest key', manifest.key, key)
  want('manifest node.version', manifest.node?.version, node.version)
  want('manifest node.sha256', manifest.node?.sha256, node.exe_sha256)
  want('manifest rebrand.check', manifest.rebrand?.check, 'pass')
  const listed = manifest.files && typeof manifest.files === 'object' ? manifest.files : {}
  for (const rel of engineRequiredFiles(platform)) if (!(rel in listed)) problems.push(`required file not in the layer: ${rel}`)
  want(`${engineNode(platform)} sha256`, files.get(engineNode(platform)), node.exe_sha256)
  for (const [rel, sha] of Object.entries(listed)) {
    if (!files.has(rel)) problems.push(`missing: ${rel}`)
    else if (files.get(rel) !== sha) problems.push(`changed since the bake: ${rel}`)
  }
  for (const rel of files.keys()) if (!(rel in listed)) problems.push(`not in the manifest: ${rel}`)
  want('manifest totals.files', manifest.totals?.files, Object.keys(listed).length)
  return problems
}

// 엔진 층을 셸의 패키지 정체성에 묶는 값(D659 의 층 묶기, R2 P2) — 층 매니페스트(`.nabla-engine.json`) 바이트의 sha256. 매니페스트가 파일마다의 sha256 을
// 적으므로 이 값 하나가 층 전체를 정한다. 빌드가 이 값을 `nablaDesktop.engineLayer.manifestSha256`(app.asar 안의 package.json — 릴리스판은 fuse 가 asar 를
// 실행 파일에 박힌 해시로 검증한다)에 싣고, 백엔드의 감독이 엔진의 node 를 처음 돌리기 전에 매니페스트를 이 값과, 파일을 매니페스트와 맞댄다.
export function engineBinding(manifestBytes) {
  return { manifestSha256: crypto.createHash('sha256').update(manifestBytes).digest('hex') }
}

// 패키지 정체성의 `engineLayer` 가 싣는 층과 맞는가 — 어긋난 것 목록(비면 통과). 엔진을 싣는 정체성(`ships`)이면 그 층 매니페스트 바이트의 값이어야 하고,
// 싣지 않는 정체성이면 null 이어야 한다(그 정체성에 층이 나타나도 셸이 엔진을 켜지 않는다). manifestBytes 는 못 읽었으면 null 이다.
export function engineBindingProblems({ binding, manifestBytes, ships }) {
  if (!ships) return binding === null ? [] : [`an identity without the chat engine pins an engine layer: ${JSON.stringify(binding)}`]
  if (!binding || typeof binding !== 'object' || typeof binding.manifestSha256 !== 'string' || !HEX64.test(binding.manifestSha256)) {
    return [`the identity does not pin the engine layer it carries: ${JSON.stringify(binding ?? null)}`]
  }
  if (!manifestBytes) return ['the engine layer has no readable manifest to pin']
  const want = engineBinding(manifestBytes).manifestSha256
  return binding.manifestSha256 === want ? [] : [`the identity pins engine manifest ${binding.manifestSha256}, but the layer's manifest is ${want}`]
}

// 굽기의 작업 폴더가 안전한 자리인가 — 그 아래 `layer` · `node-unpack` 을 지우고 다시 만들므로 포크 안이면 안 되고, 이 레포 안이면
// 무시되는 `desktop/build` 아래여야 한다(worktree 와 node_modules 가 추적 트리를 더럽히지 않게). 문제가 없으면 null.
export function engineWorkProblem(work, { repo, fork }) {
  const inside = (child, parent) => {
    const rel = path.relative(path.resolve(parent), path.resolve(child))
    return rel === '' || (!rel.startsWith('..') && !path.isAbsolute(rel))
  }
  if (fork && (inside(work, fork) || inside(fork, work))) return `the work folder ${work} and the fork ${fork} must not contain each other`
  if (inside(work, repo) && !(inside(work, path.join(repo, 'desktop', 'build')) && path.resolve(work) !== path.resolve(repo, 'desktop', 'build'))) {
    return `a work folder inside this checkout must be under desktop/build (ignored), got ${work}`
  }
  if (inside(repo, work)) return `the work folder ${work} must not contain this checkout`
  return null
}

// 엔진 굽기에 넘기지 않는 이름 —포크의 stage-engine-bundle 이 자기 빌드에서 빼는 목록(T3CODE_ · NABLAENGINE_ · NABLA_ · VITE_ · EXPO_PUBLIC_ 과 넷)에
// `npm_*` 를 더한다(`npm run` 이 싣고, pnpm 이 npm_config_* 를 설정으로 읽는다). Windows 의 env 이름은 대소문자를 가리지 않으므로 대문자로 잰다.
const ENGINE_BAKE_DROPPED_PREFIXES = ['T3CODE_', 'NABLAENGINE_', 'NABLA_', 'VITE_', 'EXPO_PUBLIC_', 'NPM_']
const ENGINE_BAKE_DROPPED_NAMES = new Set(['NODE_OPTIONS', 'NODE_PATH', 'ELECTRON_RUN_AS_NODE', 'TRANSCRIBE_LIBRARY'])

// 굽기 자식의 env 전체 — `base` 에서 위 이름을 빼고 `set` 을 대소문자 무시로 덮어쓴다.
export function engineBakeEnv(base, set = {}) {
  const env = {}
  for (const [name, value] of Object.entries(base)) {
    if (value === undefined) continue
    const upper = name.toUpperCase()
    if (ENGINE_BAKE_DROPPED_PREFIXES.some((prefix) => upper.startsWith(prefix)) || ENGINE_BAKE_DROPPED_NAMES.has(upper)) continue
    env[name] = value
  }
  for (const [name, value] of Object.entries(set)) {
    for (const existing of Object.keys(env)) if (existing.toUpperCase() === name.toUpperCase()) delete env[existing]
    env[name] = value
  }
  return env
}

// `dirs` 를 PATH 앞에 — base 가 쓰는 철자(Windows 는 보통 `Path`) 그대로 돌려준다.
export function prependPath(base, dirs) {
  const name = Object.keys(base).find((key) => key.toUpperCase() === 'PATH') ?? 'PATH'
  const rest = base[name]
  return { [name]: [...dirs, ...(rest ? [rest] : [])].join(path.delimiter) }
}

// 굽기 안의 모든 git 에 `core.longpaths` 를 켠다 — 포크에는 경로가 190자를 넘는 추적 파일이 있어 긴 작업 폴더 아래에서는 이 설정 없이
// 체크아웃 · 상태 확인이 "Filename too long" 으로 깨진다. 저장소 설정은 건드리지 않는다(GIT_CONFIG_* 는 그 프로세스에만 듣는다).
export function gitLongPathsEnv(base) {
  const countKey = Object.keys(base).find((key) => key.toUpperCase() === 'GIT_CONFIG_COUNT')
  const n = countKey ? Number.parseInt(base[countKey], 10) || 0 : 0
  return { GIT_CONFIG_COUNT: String(n + 1), [`GIT_CONFIG_KEY_${n}`]: 'core.longpaths', [`GIT_CONFIG_VALUE_${n}`]: 'true' }
}

// pnpm 실행 파일 — 준 경로(파일이나 폴더), 없으면 PATH 에서 `pnpm.exe` 다음 `pnpm.cmd`. 못 찾으면 null. 맥판을 짓는 Linux(D832)에서는 이름이 `pnpm` 이다.
export function findPnpm(env, given, platform = process.platform) {
  return findPackageManager('pnpm', env, given, platform)
}

export function findNpm(env, platform = process.platform) {
  return findPackageManager('npm', env, undefined, platform)
}

function findPackageManager(tool, env, given, platform) {
  const names = platform === 'win32' ? [`${tool}.exe`, `${tool}.cmd`] : [tool]
  const inDir = (dir) => names.map((name) => path.join(dir, name)).find((file) => fs.existsSync(file)) ?? null
  if (given) {
    const full = path.resolve(given)
    if (fs.existsSync(full) && fs.statSync(full).isDirectory()) return inDir(full)
    return fs.existsSync(full) && (platform !== 'win32' || /\.(exe|cmd)$/i.test(full)) ? full : null
  }
  const name = Object.keys(env).find((key) => key.toUpperCase() === 'PATH')
  for (const dir of String((name && env[name]) || '').split(path.delimiter)) {
    if (!dir) continue
    const found = inDir(dir)
    if (found) return found
  }
  return null
}

// stage-app 이 엔진 웹의 꾸러미를 까는 pnpm 인자(installRuntimeWeb). 파일은 복사로 깐다 - 기본은 공유 pnpm 저장소의 하드 링크라, 다른 체크아웃에서 떠 있는
// 엔진이 같은 `.node`(ffi-rs)를 올린 동안 릴리스의 Node 20 rmSync 가 스테이징 트리를 지우지 못했다(EPERM unlink, v0.4.3)
export const RUNTIME_WEB_INSTALL = Object.freeze(['install', '--filter', '@nabla-engine/web...', '--filter', '@nabla-engine/scripts', '--frozen-lockfile',
  '--ignore-scripts', '--config.package-import-method=copy'])

// 엔진 핀의 커밋이 포크의 main 에 들었는가(`git merge-base --is-ancestor`) — true · false, main 이 없거나 git 이 답하지 않으면 null. 가지에만 있는
// 핀은 갈라진 뒤 main 에 들어온 고침을 싣지 않고, 그 가지를 squash 로 합친 뒤 지우면 언젠가 굽기의 worktree add 가 그 커밋을 찾지 못한다(D659 의 핀 옮기기).
export function pinOnForkMain(fork, commit, env = process.env) {
  const res = spawnSync('git', ['-C', fork, 'merge-base', '--is-ancestor', commit, 'refs/heads/main'], { env, encoding: 'utf8', windowsHide: true })
  if (res.error) return null
  return res.status === 0 ? true : res.status === 1 ? false : null
}

// 모노레포 내부 로컬 런타임 폴더(`stage-engine --local <dir>`, D685 M2)의 실제 Git HEAD 와 서버 버전으로 유효 핀을 계산한다.
// Engine `stage-engine-bundle.ts` 가 `HEAD^{commit}` + `apps/server/package.json` version 으로 매니페스트를 쓰므로 같은 기준을 맞춘다.
export function resolveLocalEnginePin(src, basePin, env = process.env) {
  const resolved = path.resolve(src)
  const serverPkgPath = path.join(resolved, 'apps', 'server', 'package.json')
  if (!fs.existsSync(serverPkgPath)) {
    throw new Error(`${serverPkgPath} is missing in --local directory ${resolved}`)
  }
  const serverVersion = String(readJson(serverPkgPath).version || '').trim()
  if (!/^\d+\.\d+\.\d+$/.test(serverVersion)) {
    throw new Error(`${serverPkgPath} version must look like x.y.z, got ${JSON.stringify(serverVersion)}`)
  }
  const commit = capture('git', ['-C', resolved, 'rev-parse', '--verify', 'HEAD^{commit}'], { env }).trim()
  if (!HEX40.test(commit)) {
    throw new Error(`--local directory ${resolved} has invalid git HEAD commit: ${JSON.stringify(commit)}`)
  }
  return checkEnginePin({
    ...basePin,
    commit,
    version: `${serverVersion}-nabla.${commit}`,
  })
}

// 모노레포 내부 로컬 런타임 폴더(`stage-engine --local <dir>`, D685 M2) 검증 —
// 외부 클론 URL 이 아닌 실존 디렉터리이며 `.env`/`.env.local` 이 없고 `package.json` 에 pnpm 판과 `scripts/nabla/stage-engine-bundle.ts` 가 있어야 한다.
export function checkLocalEngineDir(dir, bakeScript = path.join('scripts', 'nabla', 'stage-engine-bundle.ts')) {
  if (typeof dir !== 'string' || !dir.trim()) throw new Error('--local needs the path to a local runtime directory')
  if (isCloneUrl(dir)) throw new Error(`--local takes a local directory path, not a clone URL: ${JSON.stringify(dir)}`)
  const resolved = path.resolve(dir)
  if (!fs.statSync(resolved, { throwIfNoEntry: false })?.isDirectory()) {
    throw new Error(`--local directory does not exist: ${resolved}`)
  }
  for (const name of ['.env', '.env.local']) {
    if (fs.existsSync(path.join(resolved, name))) {
      throw new Error(`${path.join(resolved, name)} would feed the engine build; remove it before staging with --local`)
    }
  }
  const pkgPath = path.join(resolved, 'package.json')
  if (!fs.existsSync(pkgPath)) throw new Error(`${pkgPath} is missing in --local directory ${resolved}`)
  const manager = /^pnpm@(\d+\.\d+\.\d+)$/.exec(String(readJson(pkgPath).packageManager || ''))
  if (!manager) throw new Error(`${pkgPath} does not pin pnpm in packageManager`)
  const scriptPath = path.join(resolved, bakeScript)
  if (!fs.existsSync(scriptPath)) throw new Error(`${scriptPath} is missing in --local directory ${resolved}`)
  return { src: resolved, pnpmWanted: manager[1] }
}

function parseTarOctal(buf) {
  if (buf[0] & 0x80) {
    let val = 0n
    for (let i = 1; i < buf.length; i++) val = (val << 8n) | BigInt(buf[i])
    return Number(val)
  }
  const text = buf.toString('ascii').replace(/\0.*$/, '').trim()
  if (!text) return 0
  if (!/^[0-7]+$/.test(text)) throw new Error(`invalid tar octal field: ${JSON.stringify(text)}`)
  return parseInt(text, 8)
}

function parsePaxRecords(data) {
  const out = {}
  let pos = 0
  while (pos < data.length) {
    const sp = data.indexOf(0x20, pos)
    if (sp < 0) throw new Error('malformed PAX extended header record')
    const len = parseInt(data.subarray(pos, sp).toString('ascii'), 10)
    if (!Number.isFinite(len) || len <= 0 || pos + len > data.length) throw new Error('invalid PAX record length')
    const rec = data.subarray(sp + 1, pos + len).toString('utf8').replace(/\n$/, '')
    const eq = rec.indexOf('=')
    if (eq > 0) out[rec.slice(0, eq)] = rec.slice(eq + 1)
    pos += len
  }
  return out
}

function assertSafeTarEntryPath(entryPath) {
  if (typeof entryPath !== 'string' || !entryPath || entryPath.includes('\0')) {
    throw new Error(`unsafe tar entry path: ${JSON.stringify(entryPath)}`)
  }
  if (entryPath.includes('\\') || entryPath.startsWith('/') || /^[A-Za-z]:/.test(entryPath)) {
    throw new Error(`tar entry path escapes target directory: ${JSON.stringify(entryPath)}`)
  }
  const parts = entryPath.replace(/\/+$/, '').split('/').filter((p) => p.length > 0 && p !== '.')
  if (parts.some((p) => p === '..' || p.toLowerCase() === '.git')) {
    throw new Error(`tar entry path contains forbidden segment: ${JSON.stringify(entryPath)}`)
  }
}

// runtime.tar 을 풀기 전에 헤더 전체를 훑어 링크 · 특수 파일 · 경로 탈출 · .git 메타데이터를 거절한다(D685 M2).
export function inspectRuntimeTar(archivePath) {
  const buf = fs.readFileSync(archivePath)
  if (buf.length === 0 || buf.length % 512 !== 0) {
    throw new Error(`runtime archive is truncated or malformed: ${archivePath}`)
  }
  let off = 0
  let files = 0
  let dirs = 0
  let sawEof = false
  let nextPax = null
  let globalPax = {}
  let nextLongName = null
  while (off + 512 <= buf.length) {
    const hdr = buf.subarray(off, off + 512)
    if (hdr.every((b) => b === 0)) {
      sawEof = true
      break
    }
    const storedSum = parseTarOctal(hdr.subarray(148, 156))
    let calcSum = 0
    for (let i = 0; i < 512; i++) calcSum += (i >= 148 && i < 156) ? 0x20 : hdr[i]
    if (storedSum !== calcSum) throw new Error(`tar header checksum mismatch at offset ${off}`)
    const size = parseTarOctal(hdr.subarray(124, 136))
    const dataStart = off + 512
    const dataEnd = dataStart + size
    const nextOff = dataStart + Math.ceil(size / 512) * 512
    if (nextOff > buf.length) throw new Error(`tar entry truncated at offset ${off}`)
    const typeFlag = String.fromCharCode(hdr[156])
    const rawName = hdr.subarray(0, 100).toString('utf8').replace(/\0.*$/, '')
    const rawPrefix = hdr.subarray(345, 500).toString('utf8').replace(/\0.*$/, '')
    const ustarName = rawPrefix ? `${rawPrefix}/${rawName}` : rawName
    if (typeFlag === 'x') {
      nextPax = parsePaxRecords(buf.subarray(dataStart, dataEnd))
    } else if (typeFlag === 'g') {
      globalPax = { ...globalPax, ...parsePaxRecords(buf.subarray(dataStart, dataEnd)) }
    } else if (typeFlag === 'L') {
      nextLongName = buf.subarray(dataStart, dataEnd).toString('utf8').replace(/\0+$/, '')
    } else if (typeFlag === '0' || typeFlag === '\0' || typeFlag === '5') {
      const entryPath = (nextPax && nextPax.path) || nextLongName || (globalPax && globalPax.path) || ustarName
      nextPax = null
      nextLongName = null
      if (entryPath !== '.' && entryPath !== './') assertSafeTarEntryPath(entryPath)
      if (typeFlag === '5') dirs += 1
      else files += 1
    } else {
      throw new Error(`refusing tar entry of unsupported type ${JSON.stringify(typeFlag)} (${ustarName})`)
    }
    off = nextOff
  }
  if (!sawEof) throw new Error(`runtime archive is missing end-of-archive zero block: ${archivePath}`)
  if (files === 0) throw new Error(`runtime archive contains no regular files: ${archivePath}`)
  return { files, dirs }
}

// guard 잡이 내보낸 모노레포 runtime/ 아카이브 진술 파일(`runtime-source.json`, D685 M2) 검증 —
// 핀(`desktop/engine.json`)의 커밋, 아카이브 파일의 sha256(독립 전달 다이제스트 포함), 그리고 tar 항목 안전성이 모두 맞을 때만 경로를 돌려준다.
export function checkRuntimeSourceArchive(statementFile, pin, { expectedSha256 = null } = {}) {
  if (typeof statementFile !== 'string' || !statementFile.trim()) {
    throw new Error('--archive needs the path to runtime-source.json')
  }
  const resolved = path.resolve(statementFile)
  if (!fs.lstatSync(resolved, { throwIfNoEntry: false })?.isFile()) {
    throw new Error(`--archive manifest does not exist: ${resolved}`)
  }
  const doc = readJson(resolved)
  if (!doc || typeof doc !== 'object' || doc.schema !== 1 || doc.ships !== true) {
    throw new Error(`${resolved} is not a shippable runtime-source manifest (schema 1, ships: true)`)
  }
  if (typeof doc.commit !== 'string' || !HEX40.test(doc.commit) || doc.commit !== pin.commit) {
    throw new Error(`${resolved} commit is ${JSON.stringify(doc.commit)}, not the pinned ${pin.commit}`)
  }
  if (typeof doc.tree !== 'string' || !HEX40.test(doc.tree)) {
    throw new Error(`${resolved} has invalid tree sha: ${JSON.stringify(doc.tree)}`)
  }
  if (typeof doc.archive !== 'string' || !/^[A-Za-z0-9._-]+$/.test(doc.archive) || doc.archive === '.' || doc.archive === '..') {
    throw new Error(`${resolved} names an unsafe archive file: ${JSON.stringify(doc.archive)}`)
  }
  if (typeof doc.archive_sha256 !== 'string' || !HEX64.test(doc.archive_sha256)) {
    throw new Error(`${resolved} has invalid archive_sha256`)
  }
  if (expectedSha256 !== null) {
    if (typeof expectedSha256 !== 'string' || !HEX64.test(expectedSha256)) {
      throw new Error(`expected archive sha256 must be 64 lowercase hex characters, got ${JSON.stringify(expectedSha256)}`)
    }
    if (doc.archive_sha256 !== expectedSha256) {
      throw new Error(`${resolved} archive_sha256 is ${doc.archive_sha256}, not expected ${expectedSha256}`)
    }
  }
  const dir = path.dirname(resolved)
  const archivePath = path.resolve(dir, doc.archive)
  if (path.dirname(archivePath) !== dir || !fs.lstatSync(archivePath, { throwIfNoEntry: false })?.isFile()) {
    throw new Error(`runtime source archive is missing: ${archivePath}`)
  }
  const got = sha256File(archivePath)
  if (got !== doc.archive_sha256) {
    throw new Error(`${archivePath} sha256 is ${got}, not manifest's ${doc.archive_sha256}`)
  }
  const tarStats = inspectRuntimeTar(archivePath)
  return { manifestPath: resolved, archivePath, commit: doc.commit, tree: doc.tree, archiveSha256: doc.archive_sha256, ...tarStats }
}

// `.cmd` 는 셸 없이 띄울 수 없다(Node 가 거절한다) — cmd.exe 로 감싼다. 인자는 이 스크립트가 지은 고정 낱말뿐이다. `/s` 는 줄의 첫 따옴표와 마지막
// 따옴표를 걷으므로 줄 전체를 한 겹 더 싼다(node 의 shell: true 와 같은 꼴) — 그러지 않으면 빈칸이 든 경로(`C:\Program Files\nodejs\pnpm.cmd`)가 갈린다.
export function commandLine(file, args) {
  if (!/\.cmd$/i.test(file)) return { cmd: file, args, opts: {} }
  // 따옴표 안에서도 %변수% 는 풀린다. ! 는 지연 확장을 꺼서 그대로 둔다.
  if (/["%\r\n\0]/.test(file) || args.some((arg) => !/^[a-zA-Z0-9@_.,=/-]+$/.test(arg))) {
    throw new Error('unsafe package manager command')
  }
  return { cmd: process.env.ComSpec || 'cmd.exe', args: ['/d', '/v:off', '/s', '/c', `""${file}" ${args.join(' ')}"`], opts: { windowsVerbatimArguments: true } }
}
