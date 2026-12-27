// Settings 의 찾기(D879) - 절 목록 위의 칸 하나로 절과 그 안의 설정을 찾는다. 결과가 절 목록의 자리에 서고, 고르면 그 절이 열리며 그 줄이 가운데로 와 잠깐 물든다.
// Nabla 가 그리는 줄 · 엔진 페이지의 줄 · 접힌 묶음 안의 줄 · 지금 서지 않는 줄 · 키보드 · 좁은 창을 잰다. 무엇을 찾는지의 규칙은 tests/node/settings-search.test.mjs 다.
// 런타임은 가짜다(fakes/nativeRuntime.jsx). `NABLA_SETTINGS_SEARCH_SHOTS` 을 주면 그림을 남긴다.
import { test, expect } from './nablaTest.js'
import { stubAdoptAll } from './adoptAll.js'
import { engineStatus, stubEngineChat } from './engineFixture.js'

const pane = (page) => page.getByTestId('settings')
const navItem = (page, id) => page.getByTestId(`settings-nav-${id}`)
const field = (page) => pane(page).getByRole('combobox', { name: 'Search settings' })
const results = (page) => pane(page).getByTestId('settings-search-results').getByRole('option')
const lit = (page) => pane(page).locator('[data-settings-found]')

async function open(page, section = 'account', status = engineStatus()) {
  await stubAdoptAll(page)
  await stubEngineChat(page, { statuses: [status] })
  await page.goto(`/#settings/${section}`)
  await expect(pane(page)).toHaveAttribute('data-section', section)
}

test('typing lists the settings in place of the sections, and picking one opens its section at that row', async ({ page }) => {
  await open(page)
  await field(page).fill('budget')
  await expect(navItem(page, 'account')).toHaveCount(0)
  const cap = results(page).filter({ hasText: 'Daily cap for this data folder (USD)' })
  await expect(cap).toContainText('Spend')                                               // 어느 절의 설정인지 둘째 줄이 말한다
  await cap.click()

  await expect(pane(page)).toHaveAttribute('data-section', 'spend')
  await expect(field(page)).toHaveValue('')
  await expect(navItem(page, 'spend')).toHaveAttribute('aria-current', 'page')
  await expect(lit(page)).toHaveCount(1)
  await expect(lit(page)).toContainText('Daily cap for this data folder (USD)')
  await expect(lit(page)).toBeInViewport()
  await expect(lit(page)).toBeFocused()                                                  // 키보드와 읽는 프로그램이 그 줄에서 이어 간다
  await expect(lit(page)).toHaveCount(0, { timeout: 5000 })                              // 물든 것은 잠깐이다
})

test('the keyboard reaches the field, moves through the results and opens one; Esc clears before it closes', async ({ page }) => {
  await open(page, 'approvals')
  await page.keyboard.press('ControlOrMeta+f')
  await expect(field(page)).toBeFocused()
  await page.keyboard.type('remote')
  const count = await results(page).count()
  expect(count).toBeGreaterThan(2)
  await expect(results(page).nth(0)).toHaveAttribute('aria-selected', 'true')
  await page.keyboard.press('ArrowDown')
  await expect(results(page).nth(1)).toHaveAttribute('aria-selected', 'true')
  await expect(field(page)).toHaveAttribute('aria-activedescendant', await results(page).nth(1).getAttribute('id'))
  await page.keyboard.press('ArrowUp')
  await page.keyboard.press('ArrowUp')                                                   // 처음에서 위로 가면 마지막이다
  await expect(results(page).nth(count - 1)).toHaveAttribute('aria-selected', 'true')

  await page.keyboard.press('Escape')
  await expect(field(page)).toHaveValue('')
  await expect(field(page)).toBeFocused()
  await expect(pane(page)).toHaveAttribute('data-section', 'approvals')
  await expect(navItem(page, 'approvals')).toBeVisible()

  await page.keyboard.type('theme')
  await expect(results(page).nth(0)).toContainText('Theme')
  await page.keyboard.press('Enter')
  await expect(pane(page)).toHaveAttribute('data-section', 'appearance')
  await expect(lit(page)).toContainText('Theme')

  await field(page).focus()
  await page.keyboard.press('Escape')
  await expect(pane(page)).toHaveCount(0)
})

test('a setting of a Chat page is found by its own words, also inside a closed fold or while its row is away', async ({ page }) => {
  await open(page)
  const pick = async (words, title) => {
    await field(page).fill(words)
    await results(page).filter({ hasText: title }).click()
  }
  await pick('ctrl message', 'Send shortcut')
  await expect(pane(page)).toHaveAttribute('data-section', 'chat')
  await expect(page.locator('#send-shortcut')).toHaveAttribute('data-settings-found', '', { timeout: 15000 })

  await pick('naming', 'Thread title instructions')                                      // 접힌 Advanced 를 펼치고 그 줄에 선다
  await expect(pane(page)).toHaveAttribute('data-section', 'new-threads')
  await expect(page.locator('#thread-title-instructions')).toHaveAttribute('data-settings-found', '', { timeout: 15000 })
  await expect(page.locator('#send-shortcut')).not.toHaveAttribute('data-settings-found', '')

  await pick('whisper', 'Transcription models')                                          // 지금 서지 않는 줄은 그 줄이 설 묶음을 보인다
  await expect(pane(page)).toHaveAttribute('data-section', 'voice')
  await expect(page.locator('#voice-transcription')).toHaveAttribute('data-settings-found', '', { timeout: 15000 })

  await field(page).fill('terminal')                                                     // 단축키는 설정 뒤에 선다
  await expect(results(page).last()).toContainText('Terminal: Toggle')
})

test('nothing found says so, and an emptied field brings the sections back', async ({ page }) => {
  await open(page)
  await field(page).fill('zebra')
  await expect(pane(page).getByTestId('settings-search-none')).toHaveText('No settings found')
  await expect(results(page)).toHaveCount(0)
  await page.keyboard.press('Enter')
  await expect(pane(page)).toHaveAttribute('data-section', 'account')
  await field(page).fill('')
  await expect(navItem(page, 'account')).toBeVisible()
})

test('settings of the Chat pages are not offered without a configured engine', async ({ page }) => {
  await open(page, 'account', engineStatus({ configured: false, reachable: false, problems: ['Run nabla engine setup.'] }))
  await field(page).fill('whisper')
  await expect(pane(page).getByTestId('settings-search-none')).toBeVisible()
  await field(page).fill('approval')
  await expect(results(page).nth(0)).toContainText('Approvals')
})

test('in a narrow window one field stands above the page and the results take its place', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await open(page, 'approvals')
  await expect(field(page)).toHaveCount(1)
  await expect(field(page)).toBeVisible()
  await field(page).fill('sign')
  await expect(page.getByTestId('settings-section-select')).toHaveCount(0)
  await expect(page.getByTestId('settings-section-approvals')).toBeHidden()
  expect(await page.getByTestId('settings-content').evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
  await field(page).fill('timeout')
  await results(page).filter({ hasText: 'Wait for an answer' }).click()
  await expect(page.getByTestId('settings-section-approvals')).toBeVisible()
  await expect(lit(page)).toContainText('Wait for an answer')
  await expect(lit(page)).toBeInViewport()
})

test('screenshots of the search (only with NABLA_SETTINGS_SEARCH_SHOTS)', async ({ page }) => {
  const dir = process.env.NABLA_SETTINGS_SEARCH_SHOTS
  test.skip(!dir, 'set NABLA_SETTINGS_SEARCH_SHOTS to save the screenshots')
  for (const scheme of ['light', 'dark']) {
    await page.setViewportSize({ width: 1280, height: 800 })
    await page.emulateMedia({ colorScheme: scheme })
    await open(page, 'appearance')
    await pane(page).getByRole('radio', { name: scheme === 'dark' ? 'Dark' : 'Light', exact: true }).click()
    await expect(page.locator('html')).toHaveAttribute('data-theme', scheme)
    await page.screenshot({ path: `${dir}/search-empty-${scheme}.png` })
    await field(page).fill('remote')
    await page.screenshot({ path: `${dir}/search-results-${scheme}.png` })
    await field(page).fill('budget')
    await page.keyboard.press('Enter')
    await expect(lit(page)).toHaveCount(1)
    await page.screenshot({ path: `${dir}/search-found-${scheme}.png` })
    await field(page).fill('zebra')
    await page.screenshot({ path: `${dir}/search-none-${scheme}.png` })
    await page.setViewportSize({ width: 390, height: 844 })
    await field(page).fill('device')
    await page.screenshot({ path: `${dir}/search-narrow-${scheme}.png` })
    await page.reload()
  }
})
