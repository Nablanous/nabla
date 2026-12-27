// Chat 첫 화면은 엔진 칸 하나다(D654 - Nabla 의 빈 메시지 영역 · 입력칸 · 기록 판은 걷었다). 레일과 본문은 웹·데스크톱에서 같은 테마 토큰을 쓴다.
// API 와 셸은 가짜 응답만 돌려 실제 모델이나 사용자 기록을 건드리지 않는다.
import { test, expect } from '@playwright/test'
import { fixture } from './chatFixture.js'
import { fakeShell } from './frame.js'

async function boot(page, { theme = 'light', desktop = false, roster } = {}) {
  await fixture(page, { roster })
  await page.route('**/api/settings', (route) => route.fulfill({ json: { theme } }))
  if (desktop) await fakeShell(page, [])
  await page.goto('/')
  await expect(page.getByTestId('runtime-chat')).toBeVisible()
  await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
}

test('an empty Chat is the engine pane alone: no splash, no marketing lines, no chat of its own', async ({ page }) => {
  await boot(page)
  for (const id of ['home-splash', 'home-version', 'home-ask', 'chat-messages', 'chat-history']) await expect(page.getByTestId(id)).toHaveCount(0)
  await expect(page.locator('.nabla-logo, .tracking-brand, [data-orbit], [data-dot]')).toHaveCount(0)
  await expect(page.locator('main')).not.toContainText('Your AI workspace, redefined.')
  await expect(page.locator('main')).not.toContainText("Built for what's next.")
  await page.setViewportSize({ width: 390, height: 700 })
  await expect(page.getByTestId('runtime-chat')).toBeVisible()
})

for (const desktop of [false, true]) {
  for (const theme of ['light', 'dark']) {
    test(`${desktop ? 'desktop' : 'web'} uses sidebar and main theme surfaces (${theme})`, async ({ page }, testInfo) => {
      await page.setViewportSize({ width: 1440, height: 900 })
      await boot(page, { theme, desktop })
      const light = theme === 'light'
      // `index.css` 의 `--color-bg` · `--color-sidebar` - 밝은 판은 흰 본문과 옅은 회색 사이드바, 어두운 판은 푸른 기가 없는 검정 두 단이다
      const main = light ? 'rgb(255, 255, 255)' : 'rgb(9, 9, 9)'
      const sidebar = light ? 'rgb(245, 245, 247)' : 'rgb(14, 14, 16)'
      await expect(page.locator('main')).toHaveCSS('background-color', main)
      await expect(page.locator('body')).toHaveCSS('background-color', main)
      await expect(page.locator('aside')).toHaveCSS('background-color', sidebar)
      await expect(page.getByTestId('chat-history')).toHaveCount(0)                 // 대화 기록 판은 Nabla 의 Chat 화면과 함께 걷었다(D654)
      const logo = page.getByTestId('sidebar-logo')
      await expect(logo).toHaveAccessibleName('Nabla')
      await expect(logo).toHaveClass(/\bnabla-mark\b/)
      await expect(logo).toHaveCSS('color', light ? 'rgb(0, 0, 0)' : 'rgb(255, 255, 255)')     // 제목색(`--color-head`)
      await expect(page.locator('html')).toHaveAttribute('data-platform', 'nabla')
      await expect(page.getByTestId('platform-toggle')).toHaveCount(0)
      if (process.env.NABLA_PLAIN_CHAT_CAPTURE) await page.screenshot({ path: testInfo.outputPath(`plain-chat-${theme}-${desktop ? 'desktop' : 'web'}.png`) })
    })
  }
}
