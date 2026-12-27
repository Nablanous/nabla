// 서버·데이터는 이 기능의 가짜 픽스처만 쓴다. 상주 주소로 조용히 돌아가지 않는다.
import { defineConfig, devices } from '@playwright/test'

if (!process.env.NABLA_HERMES_E2E || !process.env.NABLA_BASE_URL) throw new Error('Use an isolated Hermes fixture server')

export default defineConfig({
  testDir: '.', testMatch: 'flow.spec.js', workers: 1, retries: 0, reporter: 'list',
  use: { baseURL: process.env.NABLA_BASE_URL, ...devices['Desktop Chrome'], screenshot: 'only-on-failure' },
})
