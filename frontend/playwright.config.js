// 화면 시험의 설정. 바로 부르지 않고 저장소의 뿌리에서 `python scripts/browser_tests.py <이름>.spec.js` 로 돌린다 - 빈 포트와 임시 데이터의 서버를 띄우고
// 아래의 표지를 준다. 그래서 여기에는 `webServer` 가 없다. 서버가 준비됐는지는 tests/global-setup.js 가 먼저 잰다.
//
// chromium 하나만 돈다. 데스크톱 앱이 Chromium 이고, 세 브라우저를 돌리면 시간만 세 배다.
//
// - `NABLA_MOCK_E2E=1`: 가짜 에이전트의 서버다. Run 을 누르는 시험은 이때만 돈다.
// - `NABLA_E2E_EMPTY_ROOT=1`: 빈 데이터 폴더의 서버다. first-run.spec.js 하나만 돈다 - 다른 시험이 팀을 저장하거나 에이전트를 등록하면 그 전제가 깨진다.
// - `NABLA_E2E_REAL=1`: 진짜 에이전트의 서버다. build-from-empty.spec.js 하나만 돈다(요금이 든다).
import { defineConfig, devices } from '@playwright/test'
import { AUTH_STATE } from './tests/auth.js'

const EMPTY_ROOT = process.env.NABLA_E2E_EMPTY_ROOT === '1'
const REAL = process.env.NABLA_E2E_REAL === '1'
const CAPTURE = process.env.NABLA_E2E_CAPTURE === '1'
// 서버 여럿이 PC 하나를 나눠 쓰면 화면 하나가 뜨는 데 기본값 5초가 모자란다(scripts/browser_tests.py). 제 시간을 적은 시험은 그대로다.
const PATIENT = process.env.NABLA_E2E_PATIENT === '1'
const CAPTURE_OUTPUT_VARS = [
  'NABLA_ACCOUNT_MENU_SCREENSHOTS', 'NABLA_ADD_AGENT_SCREENSHOTS', 'NABLA_AGENT_HUB_SCREENSHOTS',
  'NABLA_AGENTS_SCREENSHOTS', 'NABLA_APPS_SCREENSHOTS', 'NABLA_AVATAR_SCREENSHOTS',
  'NABLA_CATALOG_SCREENSHOTS', 'NABLA_CONNECT_SCREENSHOTS',
  'NABLA_CREATE_SHOTS', 'NABLA_POLISH_SCREENSHOTS', 'NABLA_REPOSITORY_SCREENSHOTS',
  'NABLA_SHELL_NAV_SCREENSHOTS', 'NABLA_SHOT_DIR', 'NABLA_TEAM_DETAIL_SCREENSHOTS',
  'NABLA_TEAM_GRAPH_SCREENSHOTS', 'NABLA_STUDIO_SCREENSHOTS', 'NABLA_STUDIO_DECLUTTER_SCREENSHOTS', 'NABLA_STUDIO_UX_SCREENSHOTS',
  'NABLA_SWARM_SCREENSHOTS', 'NABLA_VISUAL_SCREENSHOTS', 'NABLA_WORKSPACE_SCREENSHOTS',
]
const includeCaptures = !EMPTY_ROOT && !REAL && (CAPTURE || CAPTURE_OUTPUT_VARS.some((name) => process.env[name]))

export default defineConfig({
  testDir: './tests',
  // Hermes 가져오기는 전용 가짜 서버에서 tests/hermes_import_e2e.py로 따로 검증한다.
  // Keep-awake 는 빌드 뒤 tests/keep-awake/config.js 로 따로 검증한다.
  // `*.test.mjs` 는 `node --test` 로 도는 시험이다(tests/node/ 는 `npm run test:node`) - Playwright 가 함께 읽으면 그 파일의 모듈 훅(react 대역)이 수집 전체를 깨뜨린다.
  // 기존 출력 변수를 주면 지정한 스펙을 실행할 수 있다. 전용 캡처만 수집하려면 NABLA_E2E_CAPTURE=1 을 준다.
  testIgnore: ['**/hermes-import/**', '**/keep-awake/**', '**/*.test.mjs', ...(includeCaptures ? [] : ['**/*-capture.spec.js'])],
  ...(EMPTY_ROOT ? { testMatch: /first-run\.spec\.js$/ } : REAL ? { testMatch: /build-from-empty\.spec\.js$/ }
    : CAPTURE ? { testMatch: '**/*-capture.spec.js' } : {}),
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  ...(PATIENT ? { timeout: 90_000, expect: { timeout: 20_000 } } : {}),
  reporter: 'list',
  globalSetup: './tests/global-setup.js',
  globalTeardown: './tests/global-teardown.js',
  use: {
    baseURL: process.env.NABLA_BASE_URL ?? 'http://localhost:5173',
    storageState: AUTH_STATE,
    trace: 'on-first-retry',
    screenshot: 'only-on-failure',
  },
  projects: [
    { name: 'chromium', use: { ...devices['Desktop Chrome'] } },
  ],
})
