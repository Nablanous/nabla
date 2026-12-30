// Settings 칸(D670 - 플랫폼 설계 3.1 · 3.2 · 3.5, 포크 계약 6절의 「Open a Nabla place」 · 「Framed settings pages」 · D685 M3).
// 레일 오른쪽 본문 자리를 덮는 칸 · 묶음 넷의 절 · Done 과 Esc · 연 자리로 돌아가는 초점 · 좁은 창의 고르기 상자 · 깊은 연결과 ⌘K 의 `Settings: <절>` ·
// 런타임의 페이지를 Nabla 의 문서 안에 그리는 절(Chat 과 같은 세션 하나 - 틀이 없다) · 런타임이 청한 Nabla 자리(닫힌 꼴만).
// 런타임은 가짜다(engineFixture.js - 실제 엔진 · 모델 호출 없음). `NABLA_SHOTS_DIR` 을 주면 절마다 밝은 판 · 어두운 판의 그림을 그 폴더에 남긴다.
import { test, expect } from './nablaTest.js'
import { stubAdoptAll } from './adoptAll.js'
import { engineStatus, engineViewsReady, runtimeOpensPlace, stubEngineChat } from './engineFixture.js'
import { accountItem, openAccountMenu, railItem, signedIn } from './frame.js'

const pane = (page) => page.getByTestId('settings')
const navItem = (page, id) => page.getByTestId(`settings-nav-${id}`)
const SECTIONS = [
  ['account', 'Account'], ['appearance', 'Appearance'], ['notifications', 'Notifications'], ['privacy', 'Privacy'],
  ['chat', 'Chat'], ['voice', 'Voice'], ['new-threads', 'New threads'], ['diffs', 'Diffs & reviews'], ['projects-git', 'Projects & Git'], ['scheduled-prompts', 'Scheduled prompts'],
  ['shortcuts', 'Shortcuts'], ['connect-apps', 'Connect Apps'], ['approvals', 'Approvals'], ['spend', 'Spend'], ['api-keys', 'API keys'], ['agent-access', 'Agent access'], ['memory', 'Memory'],
  ['power', 'Power'], ['browser', 'Browser'], ['computer-use', 'Computer use'], ['connect', 'Computers'], ['maintenance', 'Maintenance'], ['about', 'About'],
]
const CHAT_GROUP = ['chat', 'voice', 'new-threads', 'diffs', 'projects-git', 'scheduled-prompts']

async function engine(page, status = engineStatus()) {
  await stubAdoptAll(page)
  return stubEngineChat(page, { statuses: [status] })
}

// 레일의 톱니로 연다 - 로그인과 무관하게 늘 있다(D698 D7). 계정 메뉴의 Settings 줄은 누가 로그인했을 때만 있어(D710) 그 길은 첫 시험만 잰다
async function openSettings(page) {
  await railItem(page, 'Settings').click()
  await expect(pane(page)).toBeVisible()
}

/** 계정 메뉴의 Settings 줄로 연다 - 닫힌 뒤 초점이 얼굴로 돌아오는지 재는 시험의 길이라 그 시험은 `signedIn` 으로 시작한다 */
async function openSettingsFromMenu(page) {
  const menu = await openAccountMenu(page)
  await menu.getByRole('menuitem', { name: 'Settings', exact: true }).click()
  await expect(pane(page)).toBeVisible()
}

/** 그 절의 런타임 페이지(가짜 런타임이 그린 `/nabla/settings/<page>`) */
const runtimePage = (page, pageName) => page.getByTestId(`settings-engine-${pageName}`).getByTestId('fake-runtime-page')

test('Settings is a full-height pane beside the rail, not a floating dialog, with four groups; Done and Esc close it and focus goes back', async ({ page }) => {
  await engine(page)
  await signedIn(page)                                  // 계정 메뉴로 열고 닫힌 뒤 초점이 얼굴로 돌아오는지 잰다 - 얼굴은 누가 로그인했을 때만 선다(D710)
  await page.goto('/')
  await openSettingsFromMenu(page)
  const main = await page.locator('main').first().boundingBox()                       // 런타임의 보기도 셸의 main 안에 자기 <main> 을 그린다
  const box = await pane(page).boundingBox()
  expect(Math.abs(box.x - main.x)).toBeLessThan(2)
  expect(Math.abs(box.height - main.height)).toBeLessThan(2)
  expect(Math.abs(box.width - main.width)).toBeLessThan(2)
  await expect(page.locator('[aria-modal="true"]')).toHaveCount(0)                     // 떠 있는 대화상자가 아니다
  await expect(pane(page).locator('header.pane-header').getByRole('heading', { name: 'Settings' })).toBeVisible()
  await expect(railItem(page, 'Agent Hub')).toBeEnabled()                               // 레일은 밝은 채 그대로다

  const nav = page.getByTestId('settings-nav')
  await expect(nav.locator('.group-label')).toHaveText(['Chat', 'Agents and safety', 'This computer'])
  await expect(nav.locator('.nav-row')).toHaveText(SECTIONS.map(([, title]) => title))   // 절 줄은 사이드바 면의 보기 줄이다(D701)
  for (const [id, title] of SECTIONS) {
    await navItem(page, id).click()
    await expect(pane(page)).toHaveAttribute('data-section', id)
    await expect(navItem(page, id)).toHaveAttribute('aria-current', 'page')
    const heading = pane(page).getByRole('heading', { level: 2, name: title, exact: true })
    await expect(heading).toBeVisible({ timeout: 15000 })
    // 절 머리는 제목뿐이다(D752 - 늘 보이는 설명을 두지 않는다). Connect Apps 는 머리를 스스로 그리고 그 줄은 누구의 앱인지다
    if (id !== 'connect-apps') await expect(heading.locator('xpath=following-sibling::p')).toHaveCount(0)
  }

  await page.getByTestId('settings-done').click()
  await expect(pane(page)).toHaveCount(0)
  await expect(accountItem(page)).toBeFocused()

  // Ctrl+, 로 다시 열면 지난번 절(About)이다 - Esc 가 닫는다
  await page.keyboard.press('ControlOrMeta+,')
  await expect(pane(page)).toHaveAttribute('data-section', 'about')
  await page.keyboard.press('Escape')
  await expect(pane(page)).toHaveCount(0)

  // 레일의 탭으로 가면 칸이 닫히고 그 탭이 보인다
  await openSettingsFromMenu(page)
  await railItem(page, 'Agent Hub').click()
  await expect(pane(page)).toHaveCount(0)
  await expect(page.getByTestId('agent-hub')).toBeVisible({ timeout: 20000 })
})

// 맥 앱의 메뉴 막대(D832) - 셸은 골랐다고만 알리고 여는 것은 화면이다. ⌘, 와 같은 함수라 떠 있는 창 뒤에서는 열리지 않는다
test('Settings… in the menu bar of the Mac app opens Settings, and not behind an open dialog', async ({ page }) => {
  await page.addInitScript(() => {
    const known = { check: async () => null, getStatus: async () => null, onStatus: () => () => {} }
    window.nabla = { desktop: { ...known, menu: { onSettings: (callback) => { window.pressMenu = callback; return () => {} } } } }
  })
  await engine(page)
  await page.goto('/')
  await expect(railItem(page, 'Settings')).toBeVisible()
  await page.evaluate(() => window.pressMenu())
  await expect(pane(page)).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(pane(page)).toHaveCount(0)

  await page.evaluate(() => document.body.insertAdjacentHTML('beforeend', '<div aria-modal="true" id="over"></div>'))
  await page.evaluate(() => window.pressMenu())
  await page.evaluate(() => document.getElementById('over').remove())
  await expect(pane(page)).toHaveCount(0)
  await page.evaluate(() => window.pressMenu())
  await expect(pane(page)).toBeVisible()
})

for (const theme of ['light', 'dark']) {
  test(`Settings actions are quiet at rest and keyboard accessible in ${theme} mode`, async ({ page }) => {
    await engine(page)
    await page.route('**/api/settings', (route) => route.fulfill({ json: { theme } }))
    await page.goto('/#settings/approvals')
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    const save = pane(page).getByRole('button', { name: 'Save approvals' })
    const clear = 'rgba(0, 0, 0, 0)'
    await expect(save).toHaveCSS('background-color', clear)
    await expect(save).toHaveCSS('border-width', '0px')
    await expect(save).toHaveCSS('box-shadow', 'none')
    await save.hover()
    await expect(save).not.toHaveCSS('background-color', clear)
    await expect(save).not.toHaveCSS('border-radius', '0px')
    await page.mouse.move(0, 0)
    await expect(save).toHaveCSS('background-color', clear)

    const done = page.getByTestId('settings-done')
    await navItem(page, 'account').focus()
    await page.keyboard.press('Shift+Tab')                                                 // 절 목록 위의 찾기 칸(D879)을 지나
    await expect(page.getByTestId('settings-search')).toBeFocused()
    await page.keyboard.press('Shift+Tab')
    await expect(done).toBeFocused()
    await expect(done).toHaveCSS('outline-style', 'solid')
    await navItem(page, 'notifications').click()
    const add = pane(page).getByRole('button', { name: 'Add channel' })
    await expect(add).toBeDisabled()
    await add.hover()
    await expect(add).toHaveCSS('background-color', clear)
    const current = navItem(page, 'notifications')
    await expect(current).toHaveAttribute('aria-current', 'page')
    await expect(current).toHaveCSS('font-weight', '500')                                   // 고른 줄 · 고른 값은 굵은 글자 대신 옅은 채움이 말한다(D769)
    await expect(current).not.toHaveCSS('background-color', clear)
    await navItem(page, 'appearance').click()
    const choice = pane(page).getByRole('radio', { checked: true })
    await expect(choice).not.toHaveCSS('background-color', clear)
    await expect(choice).toHaveCSS('text-decoration-line', 'none')
  })
}

test('while Settings is open the underlying tab content is inert and keyboard focus stays in the rail and Settings', async ({ page }) => {
  await engine(page)
  await page.goto('/')
  await railItem(page, 'Agent Hub').click()
  await expect(page.getByTestId('agent-hub')).toBeVisible()
  await openSettings(page)
  // 가려진 탭 래퍼는 inert 로 막히고, 레일과 Settings 만 포커스를 받는다
  expect(await page.getByTestId('agent-hub').evaluate((el) => !!el.closest('[inert]'))).toBe(true)
  expect(await pane(page).evaluate((el) => !!el.closest('[inert]'))).toBe(false)
  expect(await page.locator('aside').evaluate((el) => !!el.closest('[inert]'))).toBe(false)
  for (let i = 0; i < 40; i += 1) {
    await page.keyboard.press('Tab')
    const insideAllowed = await page.evaluate(() => {
      const active = document.activeElement
      if (!active || active === document.body) return true
      return Boolean(active.closest('[data-testid="settings"]') || active.closest('aside'))
    })
    expect(insideAllowed).toBe(true)
  }
  await page.keyboard.press('Escape')
  await expect(pane(page)).toHaveCount(0)
  expect(await page.getByTestId('agent-hub').evaluate((el) => !!el.closest('[inert]'))).toBe(false)
})

test('without a configured engine the Chat group is gone and the other sections stay', async ({ page }) => {
  await engine(page, engineStatus({ configured: false, reachable: false, problems: ['Run nabla engine setup.'] }))
  await page.goto('/')
  await openSettings(page)
  for (const id of CHAT_GROUP) await expect(navItem(page, id)).toHaveCount(0)
  // 플랫폼 N7 - Chat 묶음에 Shortcuts 하나만 남으면 이름표 없이 첫 묶음의 Privacy 뒤에 선다
  await expect(page.getByTestId('settings-nav').locator('.group-label')).toHaveText(['Agents and safety', 'This computer'])
  await expect(page.getByTestId('settings-nav').getByRole('group', { name: 'General' }).locator('[data-testid^="settings-nav-"]'))
    .toHaveText(['Account', 'Appearance', 'Notifications', 'Privacy', 'Shortcuts'])
  await navItem(page, 'privacy').click()
  await expect(page.getByTestId('settings-section-head')).toHaveText('Privacy')
  await navItem(page, 'shortcuts').click()
  await expect(page.getByTestId('settings-nabla-keys')).toContainText('Open the command palette')
  await expect(page.getByTestId('settings-section-head')).toHaveText('Shortcuts')   // 머리는 제목뿐이라 이 판에 없는 Chat 을 말하지 않는다(플랫폼 N7 검토 · D752)
  await expect(page.getByTestId('fake-runtime-page')).toHaveCount(0)
})

test('a Chat section draws the runtime\'s own page in Nabla\'s document, on the one Chat session, and keeps it while Settings is open', async ({ page }) => {
  const calls = await engine(page)
  await page.goto('/')
  await openSettings(page)
  await navItem(page, 'new-threads').click()
  await expect(page.getByTestId('settings-engine-threads')).toHaveAttribute('data-loaded', 'true')
  const threads = runtimePage(page, 'threads')
  await expect(threads).toHaveAttribute('data-path', '/nabla/settings/threads')
  await expect(page.locator('iframe')).toHaveCount(0)
  await threads.evaluate((el) => { el.dataset.kept = 'yes' })

  // 다른 절은 제 페이지를 그린다. 다녀온 절의 페이지는 숨긴 채 남는다
  await navItem(page, 'diffs').click()
  await expect(runtimePage(page, 'diffs')).toHaveAttribute('data-path', '/nabla/settings/diffs')
  await expect(page.getByTestId('settings-section-new-threads')).toBeHidden()
  await navItem(page, 'new-threads').click()
  await expect(threads).toHaveAttribute('data-kept', 'yes')
  // 칸을 닫았다 다시 열면 페이지를 다시 그린다 - 로그인은 Chat 과 같은 하나다(다시 청하지 않는다)
  await page.keyboard.press('Escape')
  await page.keyboard.press('ControlOrMeta+,')
  await expect(pane(page)).toHaveAttribute('data-section', 'new-threads')
  await expect(runtimePage(page, 'threads')).toHaveAttribute('data-path', '/nabla/settings/threads')
  await expect(runtimePage(page, 'threads')).not.toHaveAttribute('data-kept', 'yes')
  expect(calls.embed).toBe(1)
  expect(calls.embedBodies).toEqual([{}])
})

// 플랫폼 N7 - 틀 안의 틀을 걷었다: 틀은 자기 테두리 · 모서리 · 면이 없고 절의 제목과 같은 왼쪽 끝 · 같은 폭이며 창의 바닥까지 닿는다.
// 엔진 페이지만 있는 절은 칸이 넘치지 않는다(스크롤은 틀 안의 하나). Nabla 의 줄과 함께 선 절은 틀이 min(560px, 70vh) 아래로 눌리지 않고, 넘치면 칸이 스크롤한다
// (검토 - 1366×768 · 390×844 에서 About 의 라이선스 틀이 240px 로 눌렸다)
const FLUSH = [['chat', 'chat', 'pure'], ['shortcuts', 'keybindings', 'shared'], ['notifications', 'notifications', 'shared'], ['connect', 'connections', 'shared'], ['about', 'licenses', 'shared']]
for (const [width, height] of [[1440, 900], [1366, 768], [390, 844]]) {
  test(`a framed page is flush with its section and never squeezed (${width}x${height})`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    await engine(page)
    await page.goto('/')
    await engineViewsReady(page)
    await openSettings(page)
    for (const [id, pageName, kind] of FLUSH) {
      if (width < 768) await page.getByTestId('settings-section-select').selectOption(id)
      else await navItem(page, id).click()
      const box = page.getByTestId(`settings-section-${id}`).getByTestId(`settings-engine-${pageName}`)
      await expect(box).toHaveAttribute('data-loaded', 'true', { timeout: 15_000 })
      await box.scrollIntoViewIfNeeded()
      const look = await box.evaluate((el) => {
        const cs = getComputedStyle(el)
        const head = document.querySelector('[data-testid="settings-section-head"]').getBoundingClientRect()
        const content = document.querySelector('[data-testid="settings-content"]')
        content.scrollTop = content.scrollHeight
        const r = el.getBoundingClientRect()
        return { border: cs.borderTopWidth, radius: cs.borderTopLeftRadius, bg: cs.backgroundColor, left: Math.round(r.left - head.left) + 0, width: Math.round(r.width - head.width) + 0,
          height: r.height, gapBelow: Math.trunc(content.getBoundingClientRect().bottom - r.bottom) + 0, scrolls: content.scrollHeight > content.clientHeight + 1 }
      })
      const where = `${id} at ${width}x${height}`
      expect({ ...look, height: 0, scrolls: false }, where).toEqual({ border: '0px', radius: '0px', bg: 'rgba(0, 0, 0, 0)', left: 0, width: 0, height: 0, gapBelow: 0, scrolls: false })
      if (kind === 'pure') {
        expect(look.scrolls, where).toBe(false)                                       // 스크롤은 틀 안의 하나
        expect(look.height, where).toBeGreaterThanOrEqual(240)
      } else {
        expect(look.height, where).toBeGreaterThanOrEqual(Math.min(560, height * 0.7) - 1)   // 240px 상자로 눌리지 않는다
      }
    }
    if (width >= 768) {
      await expect(page.getByTestId('settings-section-chat').getByTestId('settings-section-head')).toHaveCount(0)
      await navItem(page, 'chat').click()
      await expect(page.getByTestId('settings-section-head')).toHaveText('Chat')   // 제목은 Nabla 의 것이고 늘 보이는 설명은 없다(D752)
    }
  })
}

test('when Chat stops the section says its settings need Chat, and its page comes back without a new sign-in', async ({ page }) => {
  let reachable = true
  await stubAdoptAll(page)
  const calls = await stubEngineChat(page, { statuses: () => engineStatus({ reachable }) })
  await page.goto('/')
  await openSettings(page)
  await navItem(page, 'chat').click()
  await expect(runtimePage(page, 'chat')).toHaveAttribute('data-path', '/nabla/settings/chat')
  const refresh = () => page.evaluate(() => import('/src/features/engine-chat/engineStatus.js').then((m) => m.readEngineStatus(true)).then(() => true))
  reachable = false
  await refresh()
  await expect(page.getByTestId('settings-engine-away-chat')).toBeVisible()
  reachable = true
  await refresh()
  await expect(runtimePage(page, 'chat')).toHaveAttribute('data-path', '/nabla/settings/chat')
  expect(calls.embed).toBe(1)
})

test('an engine that is not running reads that Chat settings need Chat, with Open Chat', async ({ page }) => {
  await engine(page, engineStatus({ reachable: false }))
  await page.goto('/')
  await openSettings(page)
  await navItem(page, 'chat').click()
  const away = page.getByTestId('settings-engine-away-chat')
  await expect(away).toContainText('Chat settings are available while Chat is running.')
  await away.getByRole('button', { name: 'Open Chat' }).click()
  await expect(pane(page)).toHaveCount(0)
  await expect(page.getByTestId('runtime-chat')).toBeVisible()
})

test('a place the runtime asks for from a Settings page opens; other shapes are dropped', async ({ page }) => {
  await engine(page)
  await page.goto('/')
  await openSettings(page)
  await navItem(page, 'new-threads').click()
  await expect(page.getByTestId('settings-engine-threads')).toHaveAttribute('data-loaded', 'true')

  // 계약의 닫힌 꼴 밖은 통째로 버린다
  await runtimeOpensPlace(page, { place: 'settings', section: 'memory', extra: true })
  await runtimeOpensPlace(page, { place: 'settings', section: 'members' })
  await runtimeOpensPlace(page, { place: 'usage', section: 'about' })
  await expect(pane(page)).toHaveAttribute('data-section', 'new-threads')

  await runtimeOpensPlace(page, { place: 'settings', section: 'memory' })
  await expect(pane(page)).toHaveAttribute('data-section', 'memory')
})

test('a place the runtime asks for from Chat opens Settings at a section, Usage, Agent Hub and Create project', async ({ page }) => {
  await engine(page)
  await page.goto('/')
  await engineViewsReady(page)

  await runtimeOpensPlace(page, { place: 'settings', section: 'new-threads' })
  await expect(pane(page)).toHaveAttribute('data-section', 'new-threads')
  await page.keyboard.press('Escape')
  await expect(pane(page)).toHaveCount(0)

  await runtimeOpensPlace(page, { place: 'usage' })
  await expect(page.getByRole('heading', { name: 'Usage', exact: true })).toBeVisible({ timeout: 15_000 })     // 처음 읽는 화면이다
  await railItem(page, 'Chat').click()
  await runtimeOpensPlace(page, { place: 'agents', agentId: 'no_such_agent' })
  await expect(page.getByTestId('agent-hub')).toBeVisible({ timeout: 15_000 })
  await railItem(page, 'Chat').click()
  await runtimeOpensPlace(page, { place: 'workspace', action: 'create-project' })
  await expect(page.getByTestId('add-project-dialog')).toBeVisible({ timeout: 15_000 })     // 처음 읽는 화면이다
  await expect(railItem(page, 'Chat')).toHaveAttribute('aria-current', 'page')              // Chat 에서 청했으니 Chat 위에 선다
})

test('deep links, the palette and the aliases open the right section; an unknown section opens nothing', async ({ page }) => {
  await engine(page)
  await page.goto('/#settings/memory')
  await expect(pane(page)).toHaveAttribute('data-section', 'memory')
  await expect.poll(() => page.evaluate(() => window.location.hash)).toBe('')
  await page.keyboard.press('Escape')

  await page.evaluate(() => new Promise((resolve) => {
    window.addEventListener('hashchange', resolve, { once: true })
    window.location.hash = '#settings/providers'
  }))
  await expect(pane(page)).toHaveCount(0)

  await page.evaluate(() => { if (document.activeElement && document.activeElement !== document.body) document.activeElement.blur() })
  await page.keyboard.press('ControlOrMeta+k')
  await page.getByTestId('palette-input').fill('Settings: Spend')
  await page.getByTestId('palette').locator('[data-testid="palette-item"][data-item-id="action:settings:spend"]').click()
  await expect(pane(page)).toHaveAttribute('data-section', 'spend')
})

// D674 - 옛 조직 창은 걷었다. 별칭 members 는 Account 절(People on this computer 가 서는 곳)이다
test('the members alias opens the Account section from a deep link and the hash is cleared', async ({ page }) => {
  await engine(page)
  await page.goto('/#settings/members')
  await expect(pane(page)).toHaveAttribute('data-section', 'account')
  await expect(page.getByRole('dialog', { name: 'Organization' })).toHaveCount(0)
  await expect.poll(() => page.evaluate(() => window.location.hash)).toBe('')
})

test('About leads to the guides, the privacy policy, the terms, the source and a place to report a problem', async ({ page }) => {
  await engine(page)
  await page.goto('/')
  await openSettings(page)
  await navItem(page, 'about').click()
  const help = pane(page).getByTestId('settings-help')
  for (const [name, address] of [
    ['Guides', 'https://nablanous.com/docs.html'], ['Privacy policy', 'https://nablanous.com/privacy.html'],
    ['Terms of service', 'https://nablanous.com/terms.html'], ['Source code', 'https://github.com/Nablanous/nabla'],
    ['Public issues', 'https://github.com/Nablanous/nabla/issues'],
  ]) {
    const link = help.getByRole('link', { name: `Open ${name}` })
    await expect(link).toHaveAttribute('href', address)
    await expect(link).toHaveAttribute('target', '_blank')
  }
})

test('Settings opened with the keyboard draws no focus ring around its heading', async ({ page }) => {
  await engine(page)
  await page.goto('/')
  await engineViewsReady(page)
  await page.evaluate(() => { if (document.activeElement && document.activeElement !== document.body) document.activeElement.blur() })
  await page.keyboard.press('ControlOrMeta+,')
  await expect(pane(page)).toBeVisible()
  const focused = await page.evaluate(() => ({ id: document.activeElement?.id, outline: getComputedStyle(document.activeElement).outlineStyle }))
  expect(focused.id).toBe('settings-title')
  expect(focused.outline).toBe('none')
  // Tab 으로 닿는 다음 자리는 링이 그대로다
  await page.keyboard.press('Tab')
  expect(await page.evaluate(() => getComputedStyle(document.activeElement).outlineStyle)).toBe('solid')
})

test('a narrow window shows the sections as a select above the content', async ({ page }) => {
  await engine(page)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/#settings/account')
  await expect(pane(page)).toBeVisible()
  await expect(page.getByTestId('settings-nav')).toBeHidden()
  await page.getByTestId('settings-section-select').selectOption('approvals')
  await expect(pane(page)).toHaveAttribute('data-section', 'approvals')
  const width = await page.evaluate(() => document.documentElement.scrollWidth)
  expect(width).toBeLessThanOrEqual(390)
  // 방식 고르기의 세 칸이 잘리지 않고 칸 안에 다 보인다(좁은 창에서는 세로로 쌓인다)
  const content = await page.getByTestId('settings-content').boundingBox()
  const modes = page.getByTestId('approval-mode').getByRole('radio')
  await expect(modes).toHaveText(['Off — track only', 'Ask for risky actions', 'Ask for everything'])
  for (let i = 0; i < 3; i += 1) {
    const box = await modes.nth(i).boundingBox()
    expect(box.x).toBeGreaterThanOrEqual(content.x)
    expect(box.x + box.width).toBeLessThanOrEqual(content.x + content.width + 1)
  }
  expect(await page.getByTestId('settings-content').evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
})

test('screenshots of every section (only with NABLA_SHOTS_DIR)', async ({ page }) => {
  const dir = process.env.NABLA_SHOTS_DIR
  test.skip(!dir, 'set NABLA_SHOTS_DIR to save the screenshots')
  test.setTimeout(240_000)
  await engine(page)
  await page.setViewportSize({ width: 1440, height: 900 })
  for (const scheme of ['light', 'dark']) {
    await page.emulateMedia({ colorScheme: scheme })
    await page.goto('/#settings/appearance')
    await expect(pane(page)).toBeVisible()
    await pane(page).getByRole('radio', { name: scheme === 'dark' ? 'Dark' : 'Light', exact: true }).click()
    await expect(page.locator('html')).toHaveAttribute('data-theme', scheme)
    for (const [id] of SECTIONS) {
      await navItem(page, id).click()
      await expect(pane(page)).toHaveAttribute('data-section', id)
      await page.screenshot({ animations: 'disabled', path: `${dir}/section-${id}-${scheme}.png` })
    }
    await page.keyboard.press('Escape')
    // 키보드로 연 칸 - 제목 둘레에 링이 없다
    await page.evaluate(() => { if (document.activeElement && document.activeElement !== document.body) document.activeElement.blur() })
    await page.keyboard.press('ControlOrMeta+,')
    await expect(pane(page)).toBeVisible()
    await page.screenshot({ animations: 'disabled', path: `${dir}/keyboard-open-${scheme}.png` })
    await page.keyboard.press('Escape')
    // Agent Hub › Connect agents - 옛 Settings 의 연결 · 설치된 도구 · Usage accounts · Design assistant 가 선 자리
    await railItem(page, 'Agent Hub').click()
    await page.getByTestId('agent-hub-connect-open').click()
    await expect(page.getByTestId('agent-hub-setup')).toBeVisible()
    await page.screenshot({ animations: 'disabled', path: `${dir}/agent-hub-connect-${scheme}.png` })
    await page.getByTestId('agent-hub-setup-back').click()
  }
  await page.setViewportSize({ width: 390, height: 844 })
  for (const scheme of ['light', 'dark']) {
    await page.emulateMedia({ colorScheme: scheme })
    await page.goto('/#settings/appearance')
    await expect(pane(page)).toBeVisible()
    await pane(page).getByRole('radio', { name: scheme === 'dark' ? 'Dark' : 'Light', exact: true }).click()
    await page.getByTestId('settings-section-select').selectOption('approvals')
    await expect(pane(page)).toHaveAttribute('data-section', 'approvals')
    await page.screenshot({ animations: 'disabled', path: `${dir}/narrow-approvals-${scheme}.png` })
  }
  // 미리보기의 저장된 판을 밝은 판으로 되돌린다 - 다른 시험이 밝은 판에서 시작한다
  await page.goto('/#settings/appearance')
  await pane(page).getByRole('radio', { name: 'Light', exact: true }).click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
})
