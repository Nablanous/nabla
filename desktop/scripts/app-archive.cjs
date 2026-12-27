'use strict'
// 설치 파일 안의 앱 묶음(`app-64.7z`)을 우리가 짓는다(D875). electron-builder 가 짓던 묶음은 파일마다 따로, 사전 1 MB 로 눌러 254 MB 였다.
//
// 여기서는 비슷한 것끼리 이어 큰 사전으로 누르되, **판마다 바뀌는 것은 제 덩어리에 따로** 둔다. 업데이터의 blockmap 차등 다운로드는 덩어리 안에서 처음 바뀐 자리부터 그 덩어리의
// 끝까지를 다시 받는다. 그래서 바뀌지 않는 덩어리에 바뀌는 파일이 하나라도 들면 그 뒤가 모두 갱신에 실린다. 0.7.3 → 0.7.4 에서 바뀐 것은 화면 조각 · 백엔드 · 엔진의 서버 묶음 ·
// app.asar · 표지 파일 몇이었고, 앱의 실행 파일은 끝의 1.7 MB 안에서만 달랐다.
//
// **7-Zip 은 우리가 적어 준 차례를 지키지 않는다.** 한 덩어리 안은 늘 이름순이고, 묶음 안에서는 필터가 없는 덩어리들이 넣은 차례로 먼저 서고 BCJ2 인 것들이 넣은 차례의
// 거꾸로 뒤에 선다. 갱신의 크기와 지시서의 자리는 이 규칙 위에서 정했고, 지시서가 정말 맨 끝인지는 지은 묶음에서 읽어 본다(lastFile).
//
// PC 에서 다시 만들 수 있는 것은 싣지 않는다 - 바이트코드 꾸러미 둘과 미리 압축한 화면(`.br`) 대신 재료와 지시서를 싣고, 설치 프로그램이 다 푼 뒤 마무리한다
// (`backend/install_finish.py`). 무엇이 빠지고 무엇이 대신 실리는지는 그 스크립트가 정한다.
//
// electron-builder 는 묶음을 짓는 자리를 설정으로 내주지 않는다. 그래서 beforePack(before-pack.cjs)이 그 모듈의 `archive` 를 이 파일의 것으로 바꿔 건다 - `build.mjs` 로
// 굽든 손으로 `npx electron-builder` 를 치든 같다. 걸리지 않은 묶음은 굽기의 마지막 검사(build.mjs 의 checkInstaller)가 거절한다: 지시서가 없고 싣지 않을 것이 실려 있다.
const { spawnSync } = require('node:child_process')
const fs = require('node:fs')
const path = require('node:path')

const RESOURCES = 'resources/'
const SCREENS = 'resources/app/frontend/dist/'
const ORDER = 'resources/finish.json'
const NATIVE = /\.(?:exe|dll|pyd|node)$/i
// 이미 압축된 꼴 - 다시 눌러도 줄지 않아 그대로 싣는다
const PACKED = /\.(?:woff2?|png|webp|jpe?g|gif|ico|mp3|br|gz)$/i

// 실행 파일 - x86 코드의 갈래 주소를 따로 모으는 필터(BCJ2)와 128 MB 사전. 그 밖에는 필터가 없다. 스레드 수를 못 박는다: 같은 입력이 굽는 때마다 같은 바이트여야
// 바뀌지 않은 덩어리를 다시 받지 않는다. 시각 · 속성은 싣지 않는다
const COMMON = ['-mx=9', '-mfb=273', '-ms=on', '-mmt=2', '-mtc=off', '-mtm=off', '-mta=off']
const CODE = [...COMMON, '-md=128m', '-mf=BCJ2']
const TEXT = [...COMMON, '-md=64m', '-mf=off']
const STORED = ['-mx=0', '-ms=on', '-mmt=2', '-mtc=off', '-mtm=off', '-mta=off']

const inApp = (rel) => rel.startsWith(RESOURCES)
const inScreens = (rel) => rel.startsWith(SCREENS)
const inEngine = (rel) => rel.startsWith('resources/engine/')
const inPython = (rel) => rel.startsWith('resources/python/')
// 판 번호나 커밋이 적혀 판마다 반드시 바뀌는 파일 - 층의 표지, 셸, 고지 묶음의 머리
const STAMPED = new Set(['resources/app.asar', 'resources/app/licenses/THIRD_PARTY_LICENSES.md', 'resources/app/pyproject.toml',
  'resources/app/seed/seed-manifest.json', 'resources/engine/server/package.json'])
const stamped = (rel) => STAMPED.has(rel) || /\/\.nabla-[\w-]+\.json$/.test(rel)
const engineOwn = (rel) => rel.startsWith('resources/engine/server/apps/') || (inEngine(rel) && stamped(rel))
const inBackend = (rel, names) => rel.startsWith('resources/app/backend/') && names.test(rel.slice('resources/app/backend/'.length))

// 덩어리들 - 파일은 처음 맞는 덩어리로 간다. 묶음에 넣는 차례다
const BLOCKS = [
  // 앱의 실행 파일은 끝에 판과 asar 의 해시가 박힌다. 지시서는 그 뒤다 - 가장 먼저 넣은 BCJ2 덩어리라 묶음의 맨 끝에 선다. 풀기가 도중에 그치면 이것이 없다(assets/unpack.nsh)
  { name: 'shell', how: CODE, has: (rel) => /^[^/]+\.exe$/i.test(rel) || rel === ORDER },
  // ── 판이 바뀌어도 그대로인 것 ──
  { name: 'office', how: TEXT, has: (rel) => inScreens(rel) && /\.(?:wasm|ttf|otf|pfb|bcmap)$/i.test(rel) },
  { name: 'stored', how: STORED, has: (rel) => inApp(rel) && PACKED.test(rel) },
  { name: 'libraries', how: TEXT, has: (rel) => !NATIVE.test(rel) && !stamped(rel) &&
    (inPython(rel) || (inEngine(rel) && !engineOwn(rel)) || (inScreens(rel) && /\.(?:json|svg)$/i.test(rel))) },
  // Node 도 Electron 과 같은 ICU 자료를 지녀, 한 덩어리에 두면 icudtl.dat 이 거의 사라진다
  { name: 'native', how: CODE, has: (rel) => rel === 'icudtl.dat' || ((inEngine(rel) || inPython(rel)) && NATIVE.test(rel)) },
  { name: 'electron', how: CODE, has: (rel) => !inApp(rel) || rel === 'resources/elevate.exe' },
  // ── 판마다 바뀌는 것 - 한쪽만 바뀐 판은 그쪽만 받는다 ──
  { name: 'engine', how: TEXT, has: engineOwn },
  { name: 'screens', how: TEXT, has: inScreens },
  { name: 'stamps', how: TEXT, has: stamped },
  // 보통 판은 백엔드의 파일 800여 개 가운데 수십 개만 바꾼다. 이름으로 갈라 두면 경계가 판마다 그대로라, 설치 파일이 0.4 MB 느는 대신 갱신이 판마다 1~4 MB 준다
  { name: 'folders a-e', how: TEXT, has: (rel) => inBackend(rel, /^[a-e][^/]*\//i) },
  { name: 'folders f-z', how: TEXT, has: (rel) => inBackend(rel, /\//) },
  { name: 'modules a-g', how: TEXT, has: (rel) => inBackend(rel, /^[_a-g]/i) },
  { name: 'modules h-p', how: TEXT, has: (rel) => inBackend(rel, /^[h-p]/i) },
  { name: 'modules q-z', how: TEXT, has: (rel) => inBackend(rel, /^/) },
  { name: 'app', how: TEXT, has: () => true },
]

// 실을 파일들(슬래시 경로) → `[{ name, how, files }]`. 모든 파일이 꼭 한 덩어리에 든다
function layoutOf(files) {
  const placed = BLOCKS.map(({ name, how }) => ({ name, how, files: [] }))
  for (const rel of [...files].sort()) placed[BLOCKS.findIndex((block) => block.has(rel))].files.push(rel)
  return placed.filter((block) => block.files.length)
}

function run(cmd, args, options = {}) {
  const done = spawnSync(cmd, args, { encoding: 'utf8', windowsHide: true, maxBuffer: 256 * 1024 * 1024, ...options })
  if (done.error) throw done.error
  if (done.status !== 0) throw new Error(`${path.basename(cmd)} ${args[0]} ended with ${done.status}: ${(done.stderr || done.stdout || '').slice(-2000)}`)
  return done.stdout
}

function* filesUnder(root, at = '') {
  for (const entry of fs.readdirSync(path.join(root, at), { withFileTypes: true })) {
    const rel = at ? `${at}/${entry.name}` : entry.name
    if (entry.isDirectory()) yield* filesUnder(root, rel)
    else if (entry.isFile()) yield rel
    else throw new Error(`the installer cannot carry ${rel}: not a plain file`)
  }
}

// 싣는 모양 - 마무리된 앱(`dir`)에서 PC 가 만들 것을 빼고 재료와 지시서를 더한 폴더. 같은 볼륨이라 하드 링크로 짓는다(700 MB 를 다시 쓰지 않는다)
function carry(dir, work) {
  const resources = path.join(dir, 'resources')
  fs.mkdirSync(path.join(work, 'resources'), { recursive: true })
  const finisher = path.join(resources, 'app', 'backend', 'install_finish.py')
  const left = new Set(JSON.parse(run(path.join(resources, 'python', 'python.exe'),
    ['-X', 'utf8', '-B', finisher, 'unfinish', resources, path.join(work, 'resources')])).map((rel) => RESOURCES + rel))
  for (const rel of filesUnder(dir)) {
    if (left.delete(rel)) continue
    const to = path.join(work, ...rel.split('/'))
    fs.mkdirSync(path.dirname(to), { recursive: true })
    fs.linkSync(path.join(dir, ...rel.split('/')), to)
  }
  if (left.size) throw new Error(`not in the app, so not left out: ${[...left].slice(0, 5).join(', ')}`)
  return [...filesUnder(work)]
}

// 묶음의 맨 끝에 있는 파일 - 푸는 프로그램이 마지막에 쓰는 것이다
function lastFile(archive, sevenZip) {
  return run(sevenZip, ['l', '-ba', '-slt', '-scsUTF-8', '-sccUTF-8', archive]).match(/^Path = .*$/gm).at(-1).slice(7).trim().replaceAll('\\', '/')
}

// `dir`(win-unpacked)을 `outFile` 로 묶는다
function packApp({ outFile, dir, sevenZip, log = console.log }) {
  const work = `${outFile}.carried`
  const list = `${outFile}.list`
  fs.rmSync(work, { recursive: true, force: true })
  fs.rmSync(outFile, { force: true })
  try {
    let before = 0
    for (const { name, how, files } of layoutOf(carry(dir, work))) {
      fs.writeFileSync(list, files.join('\n') + '\n')
      const started = Date.now()
      run(sevenZip, ['a', '-t7z', '-bd', '-y', '-scsUTF-8', ...how, outFile, `@${list}`], { cwd: work })
      const size = fs.statSync(outFile).size
      log(`app archive: ${name.padEnd(11)} ${String(files.length).padStart(5)} files -> ${((size - before) / 1e6).toFixed(2)} MB in ${Math.round((Date.now() - started) / 1000)} s`)
      before = size
    }
    const last = lastFile(outFile, sevenZip)
    if (last !== ORDER) throw new Error(`the app archive ends with ${last}, not with ${ORDER} - the installer could not tell a half unpacked app from a whole one`)
  } finally {
    fs.rmSync(work, { recursive: true, force: true })
    fs.rmSync(list, { force: true })
  }
  return outFile
}

// electron-builder 가 NSIS 의 앱 묶음을 지을 때 부르는 `archive` 를 바꿔 건다. 다른 꼴의 묶음은 그대로 둔다
function useOwnArchive() {
  const theirs = require('app-builder-lib/out/targets/archive')
  const { getPath7za } = require('app-builder-lib/out/toolsets/7zip')
  if (typeof theirs.archive !== 'function') throw new Error('electron-builder no longer has the archive step this build replaces (app-archive.cjs)')
  if (theirs.archive.nabla) return
  const original = theirs.archive
  theirs.archive = async (format, outFile, dir, options) => (
    /\.nsis\.7z$/.test(outFile) ? packApp({ outFile, dir, sevenZip: await getPath7za() }) : original(format, outFile, dir, options))
  theirs.archive.nabla = true
}

module.exports = { BLOCKS, lastFile, layoutOf, packApp, useOwnArchive }
