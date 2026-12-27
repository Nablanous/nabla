'use strict'
// 셸 → 백엔드 환경변수(D145). 순수 함수 — electron 을 import 하지 않는다(node 로 바로 시험할 수 있게).
//
// 바탕은 셸이 받은 사용자 환경 그대로다. USERPROFILE · APPDATA · 사용자가 둔 CODEX_HOME · HTTPS_PROXY · NODE_OPTIONS 같은
// 이름은 그대로 간다 — 상속 모드(D111)의 "자기 하네스 그대로" 와 clean_env(D117)의 "사용자가 둔 변수는 둔다" 가 이것을
// 전제한다. 빼는 것은 둘뿐이다: 상속된 NABLA_*(개발 상주의 DB URL · mock 스위치가 설치본으로 새지 않게)와 Electron 이 스스로
// 더한 이름. Windows 의 env 이름은 대소문자를 가리지 않으므로 빼기와 덮어쓰기도 대소문자를 무시한다 — `{...process.env}`
// 사본은 `Path` 같은 원래 표기를 지녀, 그대로 `PATH` 를 더하면 같은 이름이 두 표기로 실린다.
//
// 셸이 그 위에 싣는 `NABLA_*` 는 여기서만 짓는다 — 모든 판이 같은 것(`backendExtra`)과 판마다 다른 것(`flavorEnv`). 판의 차이는
// 사용량 폴링과 시험 mock 이다(S19): 이 기계에서만 굽고 도는 판(시험 · 개발)은 폴링을 끄고, 릴리스판은 폴링 스위치를 싣지 않아
// 데이터 뿌리의 설정(기본 켬)을 따른다.
const path = require('node:path')

// Electron 이 셸 프로세스에 더하는 이름. S14 관측(2026-10-01, 패키징된 셸의 env 이름을 부모 셸과 비교)에서 더한 이름은 0개였다 —
// `CHROME_CRASHPAD_PIPE_NAME` 은 부모(Electron 계열 Orca)에게서 물려받은 것이었다. `ELECTRON_RUN_AS_NODE` 는 켜져 있으면 python 이 아니라
// 다른 Electron 자식이 node 로 뜨게 만드는 스위치라, 사용자가 전역으로 둘 수 없는 값으로 보고 남겨 둔다.
const SHELL_ADDED = new Set(['ELECTRON_RUN_AS_NODE'])

function backendEnv(base, extra) {
  const out = {}
  for (const [k, v] of Object.entries(base || {})) {
    const up = k.toUpperCase()
    if (up.startsWith('NABLA_') || SHELL_ADDED.has(up)) continue
    out[k] = v
  }
  for (const [k, v] of Object.entries(extra || {})) {
    for (const existing of Object.keys(out)) {
      if (existing.toUpperCase() === k.toUpperCase()) delete out[existing]
    }
    if (v !== undefined && v !== null) out[k] = String(v)
  }
  return out
}

// macOS 에서 Finder · Dock 으로 켠 앱의 환경에는 로캘이 없다 - 그대로 물려주면 터미널의 셸과 git · less 가 한글을 물음표나 `\354\225\210` 로 찍는다. 셋 가운데
// 하나라도 있으면(터미널에서 켰거나 사람이 두었다) 그대로 둔다. 말은 바꾸지 않고 글자 부호만 정한다 - 도구의 글을 읽는 쪽이 늘 같은 영어를 본다.
function localeEnv(base, platform = process.platform) {
  const set = (name) => typeof (base || {})[name] === 'string' && base[name] !== ''
  return platform === 'darwin' && !['LC_ALL', 'LC_CTYPE', 'LANG'].some(set) ? { LANG: 'en_US.UTF-8' } : {}
}

// 모든 판의 셸이 싣는 이름 — startBackend 가 부른다. 출처(`NABLA_ALLOWED_ORIGINS` — 127.0.0.1 과 localhost 두 표기)와
// `NABLA_API_BASE` · `NABLA_INSTANCE_ID` 는 serve 가 묶은 포트로 스스로 올린다. 셸은 dev 출처(5173)를 끄라고만 한다. `seed` 는
// 매니페스트를 확인한 씨앗 폴더(없으면 null)다. 판마다 다른 이름은 `extraEnv`(main.js 의 `flavorEnv`)로 들어와 같은 이름이면 이긴다.
function backendExtra({ root, dist, seed, extraEnv }) {
  return {
    NABLA_ROOT: root,
    NABLA_CLI_HOME: path.join(root, '.cli-home'),
    NABLA_UI_DIST: dist,
    NABLA_DEV_ORIGINS: '0',
    // 백엔드가 저장된 PATH(시스템 · 사용자)를 다시 읽게 하는 셸 스위치(S19) — 설치 직후 자동 실행 · 재실행이 물려준 옛 PATH 에서도,
    // 앱을 켠 뒤 깐 CLI · Node · git 이 보인다. 백엔드는 정확히 '1' 일 때만 읽는다. 모든 판에 싣고, 이 줄을 빼면 다시 읽기가
    // 꺼진다(되돌릴 자리). 셸은 PATH 자체를 고치지 않는다 — 병합은 백엔드 한 벌이다.
    NABLA_PATH_REFRESH: '1',
    // 셸이 띄운 백엔드의 표지(D685 M2.5) — 엔진 층이 있든 없든 싣는다. 채팅 엔진은 셸의 몫이라, 층 · digest 가 빠진 설치본의 백엔드도 이 체크아웃의
    // 내장 런타임(`backend/chat_engine_supervisor.py` 의 `builtin_config`)으로 물러나지 않고 엔진 없이 선다
    NABLA_DESKTOP_SHELL: '1',
    ...(seed ? { NABLA_SEED_DIR: seed } : {}),
    ...(extraEnv || {}),
  }
}

// 판마다 다른 이름(S19, 마스터 플랜 4-17). 사용량 폴링은 설치본에서 켜는 것이 기본이고 Settings 의 토글(뿌리의 `usage_poll`)이
// 정한다 — 릴리스판은 그래서 아무것도 싣지 않는다. 시험판 · 개발 실행은 같은 기계의 상주와 벤더 사용량 호출이 겹쳐 회전하는
// 토큰(kimi)을 서로 무효로 만들 수 있어 끈다. env 가 설정보다 앞서므로 그 판의 토글은 잠긴 채 보인다. 셸이 싣는 값은 '0' 이다 — 백엔드
// (`storage.usage_poll_override`)는 `0` · `false` · `off` · `no`(대소문자 무시)를 끔으로, 그 밖의 비지 않은 값을 강제 켬으로 읽는다.
// 모르는 판도 끈다 — 릴리스판은 러너에서만 굽으므로 그 밖의 판은 이 기계의 것이다. 시험 mock 손잡이(main.js 의 `readTestMock` —
// 시험 스위치가 있을 때만 생긴다)는 릴리스판에는 넘어와도 싣지 않는다.
function flavorEnv(flavor, testMock) {
  if (flavor === 'release') return {}
  return {
    NABLA_USAGE_POLL: '0',
    ...(testMock ? { NABLA_MOCK: '1', NABLA_MOCK_DELAY: testMock.delay } : {}),
  }
}

// 채팅 엔진의 관리 모드(D659) — 엔진 층(설치본의 `resources\engine`, 개발 실행은 스테이징한 `desktop/staging/engine`)이 있고 판에 엔진의 기준
// 포트가 있을 때만 여섯 이름(층을 믿는 값 `NABLA_ENGINE_DIGEST` 포함 — R2 P2)을 싣는다. 백엔드는 `NABLA_ENGINE_MANAGED` 가 셸이 넘긴 이름(`--nabla-names`)일 때만 엔진을 띄우고 지킨다 — 데이터
// 뿌리의 `.env` 로는 켜지지 않는다. 엔진 홈은 `layout.engineHome`(데이터 뿌리 `…\data` 의 형제 `…\engine` — 백업 · 내보내기가 다루는 뿌리 밖,
// 판마다 따로), 기준 포트는 정체성의 `enginePort`(릴리스 47221 · 시험 47222 · 개발 47223 — 감독이 거기서 10 칸 사다리를 오른다)다.
// 층 · 홈 · 포트 가운데 하나라도 없으면 아무것도 싣지 않는다 — 엔진이 없는 판은 오늘 그대로다.
function engineEnv({ layer, digest, home, port, platform = process.platform }) {
  if (!layer || !home || !Number.isInteger(port) || port <= 0 || port > 65535) return {}
  return {
    // 층을 믿는 값(`layout.js` 의 engineTrust) — 없거나 꼴이 틀리면 빈 값으로 싣는다: 감독은 엔진을 띄우지 않고 설정이 빠졌다고 Chat 탭에 보인다
    NABLA_ENGINE_DIGEST: typeof digest === 'string' && /^[0-9a-f]{64}$/.test(digest) ? digest : '',
    NABLA_ENGINE_MANAGED: '1',
    NABLA_ENGINE_NODE: path.join(layer, 'node', platform === 'win32' ? 'node.exe' : 'node'),
    NABLA_ENGINE_DIR: layer,
    NABLA_ENGINE_HOME: home,
    NABLA_ENGINE_PORT: String(port),
  }
}

// Labs 의 자리(D810) - 모델과 기록을 두는 폴더(`layout.labsHome`)와 듣는 포트(정체성의 `labsPort`). 판마다 따로라 시험 설치본이 사용자의 모델을 건드리지 않는다.
// 포트가 없는 정체성에는 싣지 않는다 - 백엔드가 자기 기본값을 쓴다.
function labsEnv({ home, port }) {
  if (!home || !Number.isInteger(port) || port <= 0 || port > 65535) return {}
  return { NABLA_LABS_HOME: home, NABLA_LABS_PORT: String(port) }
}

// macOS 의 로그 자리(D832) - 셸 · 백엔드 · 엔진이 `~/Library/Logs/<데이터 폴더>`(`layout.logsFolder`) 하나에 적는다(`hostpath.log_folder`). 그 밖의 OS 는 데이터 뿌리의
// `logs` 라 싣지 않는다.
function logsEnv(logs, platform = process.platform) {
  return platform === 'darwin' ? { NABLA_LOG_DIR: logs } : {}
}

// serve 의 `--nabla-names` — 셸이 싣는 `NABLA_*` 키 전부(D146). 손 목록이 아니라 키에서 만든다: 이름을 하나 더 실으면서 여기 적기를
// 잊으면 그 이름이 벤더 CLI · 터미널 자식에게 새어 나간다(설치본 뿌리가 개발 체크아웃의 pytest 와 `nabla` 에 보인다).
function nablaNames(extra) {
  return Object.keys(extra || {}).filter((k) => k.toUpperCase().startsWith('NABLA_')).sort()
}

module.exports = { backendEnv, backendExtra, engineEnv, flavorEnv, labsEnv, localeEnv, logsEnv, nablaNames, SHELL_ADDED }
