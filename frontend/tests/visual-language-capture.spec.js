// 시각 언어 둘째 판(D662)의 전후 그림 - Settings 의 절 넷 · Skills 도서관 · Routines 를 두 판으로 찍는다. 켜는 법:
//   python scripts/browser_tests.py visual-language-capture.spec.js --pictures <출력 폴더> --env NABLA_VISUAL_TAG=<before|after>
// 그림 이름은 `<TAG>-<화면>-<판>.png` 다(고치기 전과 뒤를 같은 인스턴스에서 견준다). 읽기만 한다 - 판은 설정 응답의 `theme` 을 바꿔 칠하고(저장하지 않는다),
// 설치본 창에서만 서는 절(Power · Usage polling · Model & benchmark data · Version & updates)은 셸의 브리지를 흉내 낸 가짜(settings-desktop.spec.js 의 꼴)로 세운다.
import { test, expect } from '@playwright/test'
import { join } from 'node:path'
import { mkdirSync } from 'node:fs'
import { stubComputerName } from './agentHubFixtures.js'
import { openSettingsSection, openSkills, railItem } from './frame.js'
import { drawn } from './pictures.js'

const OUTPUT = process.env.NABLA_VISUAL_SCREENSHOTS || ''
const TAG = process.env.NABLA_VISUAL_TAG || 'shot'

test.use({ reducedMotion: 'reduce' })

// 설치본 창의 셸 브리지 - 판 · 업데이트 상태 · 절전 방지(켜 둔 채). 아무것도 바꾸지 않는다
async function fakeDesktop(page) {
  await page.addInitScript(() => {
    const status = { status: 'idle', current: '0.3.0', offered: null, progress: null, error: null, checkedAt: null, failedAt: null, disabled: false }
    const awake = { supported: true, enabled: true, active: false }
    window.nabla = { desktop: {
      version: '0.3.0', backendVersion: '0.3.0',
      getStatus: async () => status, onStatus: () => () => {},
      check: async () => status, download: async () => status, quitAndInstall: async () => ({ ok: true }),
      keepAwake: { getState: async () => ({ ...awake }), setEnabled: async () => ({ ...awake }), setWorking: async () => ({ ...awake }), onState: () => () => {} },
    } }
  })
}

for (const theme of ['light', 'dark']) {
  test(`capture Settings, Skills and Routines (${theme} theme)`, async ({ page }) => {
    test.skip(!OUTPUT, 'Opt-in screenshots - reads the instance, writes nothing')
    mkdirSync(OUTPUT, { recursive: true })
    const shot = (name, target = page, options = {}) =>
      target.screenshot({ path: join(OUTPUT, `${TAG}-${name}-${theme}.png`), animations: 'disabled', ...options })
    await fakeDesktop(page)
    await stubComputerName(page)                                // Routines 의 머리는 이 컴퓨터의 이름을 보인다
    await page.route('**/api/settings', async (r) => {
      if (r.request().method() !== 'GET') return r.continue()
      const res = await r.fetch()
      return r.fulfill({ response: res, json: { ...(await res.json()), theme } })
    })
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto('/')
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)

    // Settings - 절은 하나씩 보인다(D670). 고르는 칸이 있는 절(Appearance)과 설치본에서만 차는 절(Power · Maintenance · About)을 한 장씩
    const settings = await openSettingsSection(page)
    for (const section of ['appearance', 'power', 'maintenance', 'about']) {
      await settings.getByTestId(`settings-nav-${section}`).click()
      await expect(settings).toHaveAttribute('data-section', section)
      if (section === 'about') await expect(settings.getByTestId('version-updates')).toBeVisible()
      await expect(settings.getByTestId(`settings-section-${section}`)).toBeVisible()
      await drawn(page, settings)
      await page.mouse.move(0, 0)
      await shot(`settings-${section}`, settings)
    }
    await page.keyboard.press('Escape')
    await expect(settings).toHaveCount(0)

    await openSkills(page)
    const repository = page.getByTestId('repository-tab')
    await expect(repository).toBeVisible()
    await drawn(page)
    await page.mouse.move(0, 0)
    await shot('repository')

    await railItem(page, 'Routines').click()
    const routines = page.getByTestId('automations-tab')
    await expect(routines).toBeVisible()
    await expect(routines.getByText('Loading routines')).toHaveCount(0)
    await drawn(page)
    await page.mouse.move(0, 0)
    await shot('routines')
  })
}
