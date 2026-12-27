// PR 그림 - Settings 의 절마다 한 장(D670 - 절은 하나씩 보인다)과 칸 전체 한 장을 라이트 · 다크로 찍는다. 켤 때만 돈다:
//   python scripts/browser_tests.py polish-settings-capture.spec.js --pictures <출력 폴더>
// 키 · 연결은 지어낸 표본(settingsConnectFixtures)이고, Spend · Memory · 알림 · Plan 은 격리 mock 인스턴스의 빈 값을 그대로 읽는다 - 격리 인스턴스에서만 켠다. 저장하는 것은 없다.
// 공급자 · 구독의 연결은 Settings 가 아니라 Agent Hub › Providers 다(D699) - 그 그림은 settings-connect-capture 가 찍는다. 판은 설정 응답의 `theme` 으로만 바꾼다(저장하지 않는다).
import { test, expect } from './nablaTest.js'
import { join } from 'node:path'
import { mkdirSync } from 'node:fs'
import { stubOwnerName } from './chatFixture.js'
import { openSettingsSection } from './frame.js'
import { stubConnect } from './settingsConnectFixtures.js'
import { drawn } from './pictures.js'

const output = process.env.NABLA_POLISH_SCREENSHOTS
const enabled = Boolean(output) && process.env.NABLA_MOCK_E2E === '1'

// 픽스처의 통째 스텁 위에 건다(나중에 건 손잡이가 먼저 받는다) - 이 절들은 격리 인스턴스의 답을 그대로 읽는다
async function readFromInstance(page) {
  for (const prefix of ['/api/spend', '/api/memory', '/api/notifications', '/api/plan', '/api/keep-awake']) {
    await page.route((url) => url.pathname === prefix || url.pathname.startsWith(`${prefix}/`), (route) => route.continue())
  }
}

// 정지 화면 - 그 절의 읽기가 끝나 뼈대 · 기다림 글이 걷히고 로고 · 글꼴이 온 뒤다(`networkidle` 은 문서가 처음 고요해진 때라 절을 옮긴 뒤의 읽기를 기다리지 않는다)
async function settle(page, pane) {
  await drawn(page, pane)
  await page.mouse.move(0, 0)
}

test.use({ reducedMotion: 'reduce' })

for (const theme of ['light', 'dark']) {
  test(`capture every Settings section (${theme} theme)`, async ({ page }) => {
    test.skip(!enabled, 'Opt-in screenshots on an isolated mock instance')
    mkdirSync(output, { recursive: true })
    await page.setViewportSize({ width: 1280, height: 1600 })          // 긴 절(Memory · Agent access)도 한 장에 든다
    await stubConnect(page, { theme })
    await stubOwnerName(page)                                 // 나중에 건 손잡이가 먼저 받는다 - 픽스처의 통째 스텁이 로그인 응답을 그대로 넘기기 전에 이름을 바꾼다
    await readFromInstance(page)
    await page.goto('/')
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    const pane = await openSettingsSection(page)
    const ids = await pane.getByTestId(/^settings-nav-/).evaluateAll((rows) => rows.map((row) => row.dataset.testid.replace('settings-nav-', '')))
    expect(ids).toEqual(expect.arrayContaining(['account', 'appearance', 'api-keys', 'agent-access', 'memory', 'about']))
    for (const id of ids) {
      await pane.getByTestId(`settings-nav-${id}`).click()
      await expect(pane).toHaveAttribute('data-section', id)
      await expect(pane.getByTestId(`settings-section-${id}`)).toBeVisible()
      await settle(page, pane)
      await page.screenshot({ path: join(output, `settings-${id}-${theme}.png`), animations: 'disabled' })
    }
  })

  test(`capture the Settings window (${theme} theme)`, async ({ page }) => {
    test.skip(!enabled, 'Opt-in screenshots on an isolated mock instance')
    mkdirSync(output, { recursive: true })
    await page.setViewportSize({ width: 1440, height: 900 })
    await stubConnect(page, { theme })
    await stubOwnerName(page)                                 // 나중에 건 손잡이가 먼저 받는다 - 픽스처의 통째 스텁이 로그인 응답을 그대로 넘기기 전에 이름을 바꾼다
    await readFromInstance(page)
    await page.goto('/')
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await settle(page, await openSettingsSection(page, 'appearance'))
    await page.screenshot({ path: join(output, `settings-window-${theme}.png`), animations: 'disabled' })
  })
}
