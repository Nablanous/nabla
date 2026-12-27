// PR 그림 - 레일 왼쪽 아래의 사용률 고리와 얼굴 하나(D576)를 라이트 · 다크로 찍는다. 켤 때만 돈다:
//   python scripts/browser_tests.py shell-nav-capture.spec.js --pictures <출력 폴더>
// `/api/**` 는 chatFixture 의 가짜 서버가 답하고 로그인 상태에는 이름 있는 주인(`Pat Owner`)을 얹는다. 판은 설정 응답의 `theme` 으로만 바꾼다(저장하지 않는다).
// 창 전체는 1배, 구석은 2배로 찍는다.
import { test, expect } from '@playwright/test'
import { join } from 'node:path'
import { mkdirSync } from 'node:fs'
import { fixture } from './chatFixture.js'
import { accountItem } from './frame.js'

const output = process.env.NABLA_SHELL_NAV_SCREENSHOTS
const CORNER = { x: 0, y: 900 - 320, width: 360, height: 320 }

async function open(page, theme) {
  test.skip(!output, 'Opt-in screenshots - every API response but the sign-in state is a stub')
  mkdirSync(output, { recursive: true })
  await fixture(page)
  await page.route('**/api/settings', (route) => (route.request().method() === 'GET' ? route.fulfill({ json: { theme } }) : route.fulfill({ json: {} })))
  await page.route('**/api/auth/status', async (route) => {
    const response = await route.fetch()
    const body = await response.json()
    return route.fulfill({ response, json: body.authenticated ? { ...body, person: { name: 'Pat Owner', access_role: 'owner' } } : body })
  })
  await page.goto('/')
  await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
  await expect(accountItem(page)).toBeVisible()
  await page.evaluate(() => document.fonts.ready)
  await page.mouse.move(1439, 899)
}

const shot = (page, theme, name, clip = undefined) => page.screenshot({ path: join(output, `shell-nav-${name}-${theme}.png`), animations: 'disabled', clip })

test.use({ viewport: { width: 1440, height: 900 } })

for (const theme of ['light', 'dark']) {
  test(`capture the window (${theme} theme)`, async ({ page }) => {
    await open(page, theme)
    await shot(page, theme, '01-window')
  })

  test.describe(`corner close-ups (${theme} theme)`, () => {
    test.use({ deviceScaleFactor: 2 })

    test(`capture the rail corner (${theme} theme)`, async ({ page }) => {
      await open(page, theme)
      await shot(page, theme, '02-corner', CORNER)
      await accountItem(page).hover()
      await expect(page.getByTestId('rail-tooltip')).toContainText('Pat Owner')
      await shot(page, theme, '03-corner-tooltip', CORNER)
    })
  })
}
