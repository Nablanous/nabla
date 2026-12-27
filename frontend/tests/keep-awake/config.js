// 실행(frontend/): npm run build 후 npx playwright test --config tests/keep-awake/config.js
// WP49 는 빌드 산출물과 가짜 응답만 읽는다. 전역 설정의 상주 서비스 탐색이나 실제 네트워크를 시작하지 않는다.
import { defineConfig, devices } from '@playwright/test'

export default defineConfig({
  testDir: '.',
  testMatch: 'ui.spec.js',
  fullyParallel: true,
  workers: 2,
  retries: 0,
  reporter: 'list',
  use: {
    baseURL: 'http://wp49.test',
    ...devices['Desktop Chrome'],
    serviceWorkers: 'block',
    screenshot: 'only-on-failure',
  },
})
