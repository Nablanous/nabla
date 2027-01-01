'use strict'
// 설치 파일 설정 — 정체성 두 벌(시험 · 릴리스)을 `flavors.json` 한 곳에서 읽는다(D145).
// 이 기계에서 굽는 설치 파일은 전부 시험 정체성이다. 같은 GUID 로 설치하면 one-click NSIS 가 기존 설치를 먼저 제거하고
// HKCU 키 · 바로가기 · userData · 업데이터 캐시까지 같이 쓰기 때문에, 시험 설치가 실제 설치를 지울 수 있다.
//
// electron-builder 가 스스로 찾는 설정 파일은 `desktop/electron-builder.cjs` 하나다(그 이름만 자동으로 읽힌다). 그 파일과
// `build.mjs` 가 이 모듈의 `configFor` 를 부른다 — 빌드 스크립트 밖에서 `npx electron-builder` 를 쳐도 시험 정체성 · 판
// 고정 거절 · 층 확인(beforePack — 두 층과, 엔진을 싣는 정체성이면 엔진 층까지)이 같이 걸린다.
const crypto = require('node:crypto')
const fs = require('node:fs')
const path = require('node:path')

const DESKTOP = path.resolve(__dirname, '..')
const FLAVORS = JSON.parse(fs.readFileSync(path.join(DESKTOP, 'flavors.json'), 'utf8'))

// 릴리스판의 Electron fuses(S18) — 설치된 실행 파일을 node 로 돌리거나(`ELECTRON_RUN_AS_NODE`) `NODE_OPTIONS` · `--inspect` 로 주 프로세스에
// 코드를 넣는 길을 닫고, app.asar 를 실행 파일에 박힌 해시로 검증하며 asar 밖의 앱 코드를 읽지 않는다. 쿠키는 OS 키로 암호화한다. 화면은
// data: 와 http://127.0.0.1 만 쓰므로 file:// 의 추가 권한도 끈다. 시험판에는 켜지 않는다 — Playwright `_electron` 이 `--inspect=0` 으로
// 붙어(S17 의 업데이트 스모크 · 관측) inspect 를 끄면 붙지 못한다. fuses 는 서명(S21) 전에 뒤집혀야 하고 electron-builder 가 그 순서를 지킨다.
const HARDENED_FUSES = {
  runAsNode: false,
  enableNodeOptionsEnvironmentVariable: false,
  enableNodeCliInspectArguments: false,
  enableEmbeddedAsarIntegrityValidation: true,
  onlyLoadAppFromAsar: true,
  enableCookieEncryption: true,
  grantFileProtocolExtraPrivileges: false,
}

// 시험판의 fuse(BT1, D188 4) — 쿠키 암호화 하나만 켠다. 웹 탭의 프로필이 로그인 쿠키를 디스크에 두므로 시험판의 쿠키도 OS 키로 암호화한다.
// Electron 문서가 "a one-way transition" 이라 적는다 — 켠 뒤에 쓰는 쿠키부터 암호화되고, 다시 끄면 그 판의 쿠키 저장소가 망가진다. 그래서
// 이 줄은 되돌리지 않는다. inspect 인자 · NODE_OPTIONS 는 그대로 둔다(Playwright `_electron` 이 `--inspect=0` 으로 붙는다). 개발 실행
// (`npm start` — 내려받은 Electron 그대로)은 fuse 를 뒤집지 않아 평문이다.
const TEST_FUSES = {
  enableCookieEncryption: true,
}

// 채팅 엔진 층(D659, WS14 채팅 엔진 데스크톱 설계 §3 · §9)을 실을 수 있는 정체성 — 시험판과 릴리스판(S5 · WS14-R, D665). 시험판은 늘 싣는다
// (이 기계의 서명 없는 시험판, D659). 릴리스판은 빗장(GATED_ENGINE_FLAVORS · engineGate)이 열릴 때만 싣는다: 엔진 묶음의 허용 목록 밖 꾸러미마다
// 주인의 결정 기록(설계 §15 의 5)이 있어야 엔진이 든 릴리스판을 굽는다. D666(주인의 결정, 변호사의 검토는 없었다)이 `@anthropic-ai/claude-agent-sdk` 와
// pdf.js 의 Liberation Sans 를 싣기로, Cursor 꾸러미와 `heic-to` 를 공개 판에서 빼기로 정했다 - 뒤의 넷은 핀이 그것들이 빠진 공개 트리 커밋으로 옮겨질
// 때까지 열린 항목으로 남는다. 그 전에도 릴리스판은 오늘처럼 엔진 없이 굽히고, 셸은 층이 없으면 관리 모드를 켜지 않는다(`src/layout.js` 의 engineLayer).
const ENGINE_FLAVORS = new Set(['test', 'release'])
const GATED_ENGINE_FLAVORS = new Set(['release'])

// 엔진 층은 asar 밖 `resources\engine` 에 낱개 파일로 실린다 — 엔진은 묶은 평범한 node 로 돌고, asar 를 읽는 것은 Electron 이 고친 fs 뿐이다(설계 §3.1).
// electron-builder 는 스테이징한 바이트를 그대로 옮긴다(build.mjs 가 포장 뒤 매니페스트로 잰다). 서명(S21)이 켜지면 두 층과 함께 afterPack 복사로
// 옮긴다 — 재서명으로 바이트가 매번 달라지면 차등 다운로드를 잃는다(설계 §9).
const ENGINE_RESOURCE = Object.freeze({ from: 'staging/engine', to: 'engine' })

// lib.mjs 의 ENGINE_REPOSITORY_PENDING 과 같은 글자 — 이 파일은 CommonJS 라 ES 모듈을 동기로 읽지 못한다(engine-pack 시험이 둘을 맞댄다)
const ENGINE_REPOSITORY_PENDING = "pending the owner's choice"

// 릴리스판의 엔진 빗장 — 커밋에 든 두 파일만 읽어 정한다(같은 커밋이면 release.yml 의 engine 잡 · 후보 잡 · electron-builder 가 같은 답을 낸다).
// 닫히는 까닭은 둘이다: (1) `engine.json` 이 공개 엔진 저장소를 아직 주인의 선택을 기다리는 것으로 적었다(러너가 클론할 곳이 없다). (2) 고지 목록
// (`notice-texts/manifest.json`)의 엔진 꾸러미 가운데 `open`(주인의 결정을 기다림)이 남았다 — 결정 번호가 그 꾸러미를 정말 이름 붙였는지는 고지
// 묶음의 `--strict` 빗장(scripts/build_third_party_bundle.py)이 굽기 때 다시 잰다. 이 빗장은 그 빗장을 대신하지 않고 그 앞에 선다: 열려도 꾸러미가
// 빈칸이면 --strict 가 멈춘다. 파일을 읽지 못하면 닫힌다. 결과는 `{ ships, reasons }` 이다.
// 고지 항목의 `decision` 꼴 - scripts/build_third_party_bundle.py 의 `_decision_record` 가 받는 것과 같다
const DECISION_NUMBER = /^D\d+$/
// 엔진 항목의 닫힌 갈래 목록 - 고지 묶음의 `ENGINE_COMPONENTS`(scripts/build_third_party_bundle.py 의 `_check_engine_entry`)와 같다. 이 밖의 갈래는
// 결정을 보기 전에 닫는다(R6-C 3) - 전에는 빠지거나 틀린 갈래가 결정 번호만 있으면 열었고, --strict 는 엔진을 구운 뒤에야 거절했다
const ENGINE_COMPONENTS = new Set(['fork', 'node', 'package'])
// 결정 번호 없이 빗장을 여는 엔진 항목의 갈래 - 고지 묶음의 `ENGINE_COMPONENTS` 가운데 꾸러미가 아닌 둘(포크 소스 · Node 런타임)
const UNDECIDED_COMPONENTS = new Set(['fork', 'node'])

// 진단에 넣는 고지 항목의 값 - 글이면 앞 80자만, 아니면 그 종류만 적는다. 어떤 값이어도 던지지 않고 길이에 한이 있다(R7-C W3): 판정(닫힘)은
// 까닭을 하나 더하는 것으로 이미 정해졌고 진단의 글이 그것을 바꾸지 못한다. 전에는 `toString` 을 부를 수 없는 객체 이름이 TypeError 를 던져
// `ships=false` 대신 잡이 넘어졌다
const LABEL_LIMIT = 80
function label(value) {
  if (typeof value === 'string') return value.length > LABEL_LIMIT ? `${value.slice(0, LABEL_LIMIT)}...` : value
  if (value === null || value === undefined) return '(none)'
  return Array.isArray(value) ? '(an array)' : `(a ${typeof value})`
}
const quoted = (value) => (typeof value === 'string' ? JSON.stringify(label(value)) : label(value))

function engineGateFor(name, { pin, notices }) {
  if (!ENGINE_FLAVORS.has(name)) return { ships: false, reasons: [`the ${name} identity does not carry the chat engine`] }
  if (!GATED_ENGINE_FLAVORS.has(name)) return { ships: true, reasons: [] }
  const reasons = []
  if (!pin || typeof pin !== 'object') reasons.push('desktop/engine.json could not be read')
  else if (typeof pin.repository !== 'string' || pin.repository_status !== undefined) {
    reasons.push(`desktop/engine.json names the public engine repository ${JSON.stringify(pin.repository ?? null)} as ` +
      `${JSON.stringify(pin.repository_status ?? (typeof pin.repository === 'string' ? 'chosen' : 'unset'))}, so a release runner has nothing to clone`)
  }
  const entries = notices && Array.isArray(notices.entries) ? notices.entries : null
  if (!entries) reasons.push('desktop/notice-texts/manifest.json could not be read')
  else {
    for (const entry of entries) {
      if (!entry || entry.part !== 'engine') continue
      if (!ENGINE_COMPONENTS.has(entry.component)) {
        reasons.push(`the engine entry ${label(entry.name)} ${label(entry.version)} names the component ${quoted(entry.component)}, ` +
          `which is not one of ${[...ENGINE_COMPONENTS].join(', ')}`)
      } else if (entry.open !== undefined) {
        reasons.push(`the engine package ${label(entry.name)} ${label(entry.version)} waits for the owner's recorded license decision (notice entry has \`open\`)`)
      } else if (!UNDECIDED_COMPONENTS.has(entry.component) && !DECISION_NUMBER.test(typeof entry.decision === 'string' ? entry.decision : '')) {
        // R4: `open` 이 없다고 결정이 있는 것은 아니다 - 엔진 꾸러미 항목은 결정 번호(D 와 숫자)를 적어야 연다. 그 기록이 이 꾸러미 · 판을 승인했는지는 --strict 가 잰다.
        // 결정 없이 여는 것은 포크 소스와 Node 런타임 항목뿐이다 - 갈래가 빠지거나 틀린 항목은 위에서 결정과 상관없이 닫혔다
        reasons.push(`the engine package ${label(entry.name)} ${label(entry.version)} names no owner's license decision (notice entry has neither \`open\` nor a decision number)`)
      }
    }
  }
  return { ships: reasons.length === 0, reasons }
}

function readJsonOrNull(file) {
  try {
    return JSON.parse(fs.readFileSync(file, 'utf8'))
  } catch {
    return null
  }
}

function engineGate(name) {
  return engineGateFor(name, {
    pin: readJsonOrNull(path.join(DESKTOP, 'engine.json')),
    notices: readJsonOrNull(path.join(DESKTOP, 'notice-texts', 'manifest.json')),
  })
}

function shipsEngine(name) {
  return engineGate(name).ships
}

// 패키지 정체성에 싣는 엔진 층의 묶음(D659 의 층 묶기, R2 P2) — 엔진을 싣는 정체성은 스테이징한 층 매니페스트 바이트의 sha256(lib.mjs 의 engineBinding 과
// 같은 식 — engine-pack 시험이 둘을 맞댄다), 싣지 않는 정체성은 null. 셸은 이 값만 믿는다: null 이면 설치 폴더에 층이 나타나도 엔진을 켜지 않고, 값이 있으면
// 백엔드가 엔진의 node 를 처음 돌리기 전에 층을 이 값에 맞댄다. 매니페스트를 못 읽으면 값이 null 인 묶음이다 — beforePack 이 포장을 멈춘다.
// electron-builder 가 설정을 읽는 순간(스테이징 뒤)에 잰다.
function engineBindingFor(name, { layer = path.join(DESKTOP, 'staging', 'engine') } = {}) {
  if (!shipsEngine(name)) return null
  try {
    return { manifestSha256: crypto.createHash('sha256').update(fs.readFileSync(path.join(layer, '.nabla-engine.json'))).digest('hex') }
  } catch {
    return { manifestSha256: null }
  }
}

function configFor(name) {
  const flavor = FLAVORS[name]
  if (!flavor || name.startsWith('_')) throw new Error(`unknown desktop flavor: ${name}`)
  // 영구 정체성(appId · nsis.guid · 피드 주소)은 첫 공개 뒤 바꿀 수 없다 — 정해지기 전에는 릴리스를 굽지 않는다.
  if (JSON.stringify(flavor).includes('PROVISIONAL')) {
    throw new Error(`the ${name} identity is still provisional (master plan 4-11, 4-12): refusing to build it`)
  }
  return {
    appId: flavor.appId,
    productName: flavor.productName,
    artifactName: flavor.artifactName,
    directories: { output: `release/${name}`, buildResources: 'assets' },
    files: ['src/**/*', 'package.json'],
    // 패키징된 package.json 에 실린다 — 셸이 실행 중에 자기 정체성(포트 · 데이터 폴더 · 채팅 엔진의 기준 포트 D659 · AppUserModelID 로 쓰는
    // appId D665)을 여기서 읽는다. `name` 은 설치 폴더(`Programs\<name>`)와 업데이터 캐시(`<name>-updater`)의 이름이 된다.
    // `description` 은 electron-builder 가 설치 파일의 FileDescription, 시작 메뉴 · 바탕 화면 바로가기의 설명(마우스를 올리면 뜨는 글),
    // 제거 항목의 Comments 에 그대로 적는다. desktop/package.json 의 문장(개발자용 셸 설명)이 거기 실리지 않게 정체성마다 짧은 제품 설명을 준다.
    extraMetadata: {
      name: flavor.name,
      productName: flavor.productName,
      description: `${flavor.productName} desktop app`,
      nablaDesktop: { flavor: name, port: flavor.port, dataFolder: flavor.dataFolder, enginePort: flavor.enginePort, labsPort: flavor.labsPort,
        appId: flavor.appId,
        engineLayer: engineBindingFor(name) },
    },
    extraResources: [
      { from: 'staging/python', to: 'python' },
      { from: 'staging/app', to: 'app' },
      ...(shipsEngine(name) ? [{ ...ENGINE_RESOURCE }] : []),
      ...(flavor.testSwitch ? [{ from: 'assets/test-switch.json', to: 'test-switch.json' }] : []),
    ],
    // 절대 경로로 준다 — electron-builder 26 은 '.' 로 시작하는 훅 경로를 프로젝트 폴더가 아니라 **프로세스 cwd** 기준으로 풀어,
    // 레포 루트에서 `node desktop/scripts/build.mjs` 를 돌리면 "resolves outside the workspace root" 로 굽기를 거절했다(S15 에서 드러남).
    beforePack: path.join(__dirname, 'before-pack.cjs'),
    afterExtract: path.join(__dirname, 'after-extract.cjs'),
    // 아이콘은 검은 판 위의 흰 ∇ 마크 — scripts/brand/build_mark.py 가 파비콘과 같은 윤곽에서 만든다(D197). macOS 판의 icon.icns 와
    // 1024px icon.png 도 같은 폴더(buildResources)에 있어 electron-builder 가 찾는다
    win: { electronLanguages: ['en-US', 'ko'], target: [{ target: 'nsis', arch: ['x64'] }], icon: 'assets/icon.ico' },
    // one-click 사용자 범위가 기본값이라 적지 않는다. guid 는 업그레이드 식별을 appId 와 떼어 둔다. differentialPackage 는 기본값이지만 적어 둔다 —
    // 앱 묶음(7z)을 설치 파일에 압축 없이 싣고 blockmap 을 짓는다. 그 묶음은 우리가 짓는다(app-archive.cjs, D875): 비슷한 파일을 이어 누르고, 판마다
    // 바뀌는 것은 제 덩어리에 따로 두어 업데이터의 차등 다운로드가 그 덩어리만 받는다.
    // include 는 풀기와 마무리, 그리고 옛 판을 지우지 못한 갱신이 옛 판 위에 새 판을 덮어 풀지 않게 resources 를 먼저 비우는 스크립트다(그 파일의 머리 주석). buildResources 의
    // installer.nsh 는 적지 않아도 실리지만, 적어 두면 파일이 없어졌을 때 굽기가 멈춘다.
    nsis: { guid: flavor.nsisGuid, differentialPackage: true, include: 'assets/installer.nsh' },
    publish: [flavor.publish],
    electronFuses: flavor.hardened ? HARDENED_FUSES : TEST_FUSES,
  }
}

module.exports = {
  configFor, shipsEngine, engineGate, engineGateFor, engineBindingFor, ENGINE_FLAVORS, GATED_ENGINE_FLAVORS, ENGINE_REPOSITORY_PENDING, ENGINE_RESOURCE, HARDENED_FUSES,
  TEST_FUSES,
}
