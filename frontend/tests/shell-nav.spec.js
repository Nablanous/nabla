// 레일 왼쪽 아래의 사용률 고리 · Settings 톱니 · 얼굴 하나와 왼쪽 위 로고(D531 · D576 · D698 D7, owner 과제 shell-nav-task) - 늘 있는 것은 고리와 톱니이고(옛 Menu 는 얼굴이 여는
// 계정 메뉴로 옮겼고 톱니는 D698 D7 에서 돌아왔다) 얼굴은 누가 로그인했을 때만 선다(D710). 머리 띠의 ∇ 로고는 Chat 으로 간다. 모델은 부르지 않는다: `/api/**` 는
// chatFixture.js 의 가짜 서버가 답하고(로그인 상태는 서버 그대로 지나가고, 얼굴을 재는 시험은 거기에 사람을 얹는다), 웹 칸은 frame.js 의 가짜 셸이다.
import { test, expect } from './nablaTest.js'
import { fixture } from './chatFixture.js'
import { chatRegion, fakeShell, rail, railItem, shellRow } from './frame.js'

const WEB = 'bt_00000000000000a1'
const footerNames = (page) => page.getByTestId('sidebar-footer').locator('[data-rail-item]').evaluateAll((els) => els.map((el) => el.getAttribute('aria-label')))
const box = async (locator) => { const b = await locator.boundingBox(); expect(b, 'element has no box').toBeTruthy(); return b }
const logo = (page) => page.getByRole('button', { name: 'Go to Chat', exact: true })
const settingsDialog = (page) => page.getByRole('dialog', { name: 'Settings', exact: true })
// 웹 칸은 Chat 옆 웹 pane 의 줄에 선다 - Chat pane 에는 줄이 없다(D660)
const browserTabs = (page) => page.getByRole('tablist', { name: 'Browser tabs', exact: true })
// 레일 안의 보이는 낱말들 - 숫자 · 기호(표지 수 · 사용률)는 낱말이 아니다
const railWords = (page) => rail(page).evaluate((el) => el.innerText.match(/\p{L}+/gu) || [])

// `name` 을 주면 입구의 로그인 상태에 그 이름의 사람을 얹는다(서버의 나머지 답은 그대로). `signedOut` 이면 상태에서 사람을 걷고 주인의 Nabla Account 를
// 로그아웃으로 답한다 - 서버에 Google 로그인이 있어도 아무도 로그인하지 않은 판이다(D710)
async function boot(page, { name = null, shell = null, signedOut = false } = {}) {
  await fixture(page)
  if (name || signedOut) {
    await page.route('**/api/auth/status', async (route) => {
      const response = await route.fetch()
      const body = await response.json()
      delete body.person
      return route.fulfill({ response, json: body.authenticated && name ? { ...body, person: { name, access_role: 'owner' } } : body })
    })
  }
  if (signedOut) await page.route('**/api/connect/status', (route) => route.fulfill({ json: { signed_in: false, account: null } }))
  if (shell) await fakeShell(page, shell)
  await page.goto('/')
  await expect(page.getByTestId('runtime-chat')).toBeVisible()                  // Chat 은 엔진 칸이다(D654)
}

// 다시 마운트되면 사라지는 표지를 엔진 칸에 단다 - 옛 Nabla 입력칸의 쓰던 글이 하던 "Chat 이 그대로다" 를 잰다
const markPane = (page) => page.getByTestId('runtime-chat').evaluate((el) => { el.dataset.kept = '1' })

test.describe('face and usage ring at the bottom left', () => {
  test('the Account item is the last item, in the bottom-left corner under the Settings gear and the usage ring, and the rail shows no words', async ({ page }) => {
    await boot(page, { name: 'Pat Owner' })
    const account = railItem(page, 'Account')
    await expect(account.getByTestId('avatar')).toBeVisible()
    await expect(account.getByTestId('rail-caption')).toHaveCount(0)                    // 얼굴 밑 이름 줄은 걷었다(D576)
    const names = (await footerNames(page)).filter((name) => !/subscription accounts$/.test(name))     // 계정 줄 화살표는 계정이 있을 때만 서는 덤이다
    // 늘 있는 둘(사용률 고리 · Settings 톱니 - D698 D7)과 로그인한 사람의 얼굴이 맨 아래 셋이다
    expect(names.slice(-3)).toEqual([expect.stringMatching(/^Subscription usage/), 'Settings', 'Account'])
    expect(names).not.toContain('Menu')
    const [aside, a, gear, ring] = [await box(rail(page)), await box(account), await box(railItem(page, 'Settings')), await box(railItem(page, /^Subscription usage/))]
    expect(aside.y + aside.height - (a.y + a.height)).toBeLessThanOrEqual(12)          // 왼쪽 아래 구석
    expect(a.x + a.width).toBeLessThanOrEqual(aside.x + aside.width)
    expect(gear.y + gear.height).toBeLessThanOrEqual(a.y)                                // 톱니는 얼굴 바로 위
    expect(ring.y + ring.height).toBeLessThanOrEqual(gear.y)                             // 고리는 톱니 위
    expect(await railWords(page)).toEqual([])
    await expect(account).toHaveAccessibleName('Account')
  })

  test('with nobody signed in there is no face at all, and the Settings gear holds the bottom-left corner', async ({ page }) => {
    await boot(page, { signedOut: true })
    await expect(railItem(page, /^Subscription usage/)).toBeVisible()
    await expect(railItem(page, 'Account')).toHaveCount(0)                              // 사람 모양 아이콘의 원도 그리지 않는다(D710)
    await expect(rail(page).getByTestId('avatar')).toHaveCount(0)
    const names = (await footerNames(page)).filter((name) => !/subscription accounts$/.test(name))
    expect(names.slice(-2)).toEqual([expect.stringMatching(/^Subscription usage/), 'Settings'])
    const [aside, gear] = [await box(rail(page)), await box(railItem(page, 'Settings'))]
    expect(aside.y + aside.height - (gear.y + gear.height)).toBeLessThanOrEqual(12)
    expect(await railWords(page)).toEqual([])
  })

  test('a named person shows only the face in the rail, and the full name in the account window', async ({ page }) => {
    await boot(page, { name: 'Bartholomew Quintessential Owner' })
    const account = railItem(page, 'Account')
    await expect(account.getByTestId('avatar')).toHaveAttribute('data-initials', 'BO')
    expect(await railWords(page)).toEqual([])                                           // 이름은 레일에 글자로 서지 않는다
    await account.click()
    await expect(page.getByTestId('account-name')).toHaveText('Bartholomew Quintessential Owner')
  })

  test('Settings is two presses away through the Account item, and Esc gives focus back to the face', async ({ page }) => {
    await boot(page, { name: 'Pat Owner' })
    const account = railItem(page, 'Account')
    await account.click()
    await page.getByRole('menuitem', { name: 'Settings', exact: true }).click()
    await expect(settingsDialog(page)).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(settingsDialog(page)).toHaveCount(0)
    await expect(account).toBeFocused()
    // 키보드로도 같다 - Enter 는 계정 메뉴를 열고 첫 줄에 포커스가 간다
    await page.keyboard.press('Enter')
    await expect(page.getByRole('menu', { name: 'Account menu' })).toBeVisible()
    await expect(page.getByRole('menuitem').first()).toBeFocused()
  })

  test('the old Menu is gone from the rail and the Settings gear is back (D698 D7)', async ({ page }) => {
    await boot(page, { name: 'Pat Owner' })
    await expect(railItem(page, 'Account')).toBeVisible()
    await expect(railItem(page, 'Menu')).toHaveCount(0)
    for (const id of ['menu-trigger', 'rail-caption']) await expect(page.getByTestId(id)).toHaveCount(0)
    await expect(page.locator('#app-menu')).toHaveCount(0)
    await expect(page.getByTestId('rail-settings')).toHaveCount(1)
    await expect(railItem(page, 'Settings')).toHaveAttribute('data-testid', 'rail-settings')
  })
})

test.describe('logo goes to Chat', () => {
  test('from another tab the logo opens Chat as it was left', async ({ page }) => {
    await boot(page)
    await expect(logo(page)).toBeVisible()
    await expect(page.getByTestId('sidebar-logo')).toHaveAccessibleName('Nabla')        // 마크 자신의 이름은 그대로다
    expect(await logo(page).evaluate((el) => el.hasAttribute('data-rail-item'))).toBe(false)   // 레일의 ↑ ↓ 항목이 아니라 Tab 으로 닿는 단추다
    await markPane(page)
    await railItem(page, 'Agent Hub').click()
    await expect(railItem(page, 'Agent Hub')).toHaveAttribute('aria-current', 'page')
    await expect(page.getByTestId('runtime-chat')).toBeHidden()
    await logo(page).click()
    await expect(railItem(page, 'Chat')).toHaveAttribute('aria-current', 'page')
    await expect(page.getByTestId('runtime-chat')).toHaveAttribute('data-kept', '1')
    // 키보드의 길은 그대로다 - 마크는 Tab 에 걸리지 않고(Chat 항목에서 Shift+Tab 이 마크에 서지 않는다) 바로 아래 Chat 항목이 같은 일을 한다(앱 틀 PRD §4.7)
    await railItem(page, 'Chat').focus()
    await page.keyboard.press('Shift+Tab')
    await expect(logo(page)).not.toBeFocused()
  })

  test('in Chat with a web tab beside it, the logo keeps both in view and gives the Chat pane the focus like the Chat item does', async ({ page }) => {
    await boot(page, { shell: [shellRow(WEB, { title: 'Docs page' })] })
    await markPane(page)
    // 웹 칸은 Chat 을 가리지 않는다 - 옆 pane 에 서고, 고르면 그 pane 이 초점(띠 위의 막대)을 받는다(D660)
    await browserTabs(page).getByRole('tab', { name: 'Docs page', exact: true }).click()
    await expect(browserTabs(page).getByRole('tab', { name: 'Docs page', exact: true })).toHaveAttribute('aria-selected', 'true')
    await expect(page.getByTestId('pane-focus-bar')).toHaveCount(1)
    await expect(page.getByTestId('runtime-chat')).toBeVisible()
    await logo(page).click()
    await expect(page.getByTestId('pane-focus-bar')).toHaveCount(0)                 // Chat pane 이 초점이다 - 그 pane 에는 막대가 없다
    await expect(browserTabs(page).getByRole('tab', { name: 'Docs page', exact: true })).toHaveAttribute('aria-selected', 'true')
    await expect(page.getByTestId('runtime-chat')).toHaveAttribute('data-kept', '1')
    await expect(chatRegion(page)).toBeVisible()
    await expect(railItem(page, 'Chat')).toHaveAttribute('aria-current', 'page')
  })
})
