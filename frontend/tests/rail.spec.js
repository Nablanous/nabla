// 레일(app-frame AF2, PRD §4) - 이름 · 현재 위치 · 보이는 글자 0 · 치수 · 툴팁(포인터 300ms 지연 · 이웃은 바로 · 키보드 포커스는 바로 · Esc 는 닫기만 하고 사건이 이어 간다) ·
// 방향키 이동 · 팝오버 하나 · 웹 뷰 겹침의 덮개 · 움직임 줄이기 · 낮은 창(nav 만 스크롤 · 흐림) · 사라진 항목의 포커스 넘기기. 그리고 AF1 리뷰가 짚은 P2 다섯의 회귀 시험(아래 `AF1 review P2` 절).
//
// 툴팁의 시간은 `page.clock` 으로 잰다(페이지의 setTimeout · performance.now 를 우리가 돌린다). 모델은 부르지 않는다 - Esc 시험만 chatFixture 의 가짜 서버를 쓴다.
// 데스크톱 셸의 웹 뷰는 frame.js 의 `fakeShell`(chat-browser-tabs.spec.js 의 fakeBrowser 와 같은 꼴)로 대신하고, 덮개 호출(`overlay` true / false)만 읽는다.
// 가림 자체는 이 스펙이 못 잰다(Playwright 의 스크린샷은 네이티브 뷰를 안 찍는다) - desktop/scripts/browser-smoke.mjs 가 시험판에서 잰다.
import { test, expect } from './nablaTest.js'
import { accountItem, fakeShell, openAccountMenu, openRailPopover, pickTab, quietDecisions, rail, railItem, railTabNames, shellCalls, shellRow, signedIn } from './frame.js'

// 주 탭은 다섯이다 - Inbox · Tasks 는 레일을 떠나 Chat 의 엔진 사이드바의 줄이 됐다(D660 6). 위에서 아래 차례다 - Workspace 는 위 주 탭 nav 의 Routines 바로 아래다
const TABS = ['Chat', 'Agent Hub', 'Routines', 'Workspace']
const tip = (page) => page.getByTestId('rail-tooltip')
const items = (page) => rail(page).locator('[data-rail-item]')

// 계정 얼굴은 누가 로그인했을 때만 선다(D710 - 아무도 로그인하지 않았으면 레일에 얼굴 원이 없고 묶음이 Settings 톱니로 끝난다). 이 파일의 시험 대부분은 얼굴과 그 메뉴를
// 쓰므로 입구의 상태에 이 PC 의 Google 로그인처럼 주인(`person`)을 얹는다 - 서버의 나머지 답은 그대로다. 아무도 로그인하지 않은 레일은 맨 아래 절이 잰다
const OWNER = { id: 'usr_owner', name: 'Pat Owner', access_role: 'owner' }
/** 아무도 로그인하지 않은 판 - 상태에서 사람을 걷고(서버에 Google 로그인이 있어도) 주인의 Nabla Account 는 로그아웃으로 답한다. `page.goto` 앞에 부른다 */
async function signedOut(page) {
  await page.unroute('**/api/auth/status')
  await page.route('**/api/auth/status', async (route) => {
    const response = await route.fetch()
    const body = await response.json()
    delete body.person
    await route.fulfill({ response, json: body })
  })
  await page.route('**/api/connect/status', (route) => route.fulfill({ json: { signed_in: false, account: null } }))
}
test.beforeEach(async ({ page }) => { await signedIn(page, OWNER) })

/** 페이지의 시계를 멈춰 두고 시작한다 - 이후 시간은 `page.clock.runFor` 로만 간다. */
async function frozenClock(page) {
  await page.clock.install()
  await page.clock.pauseAt(new Date())
}

/** 문서 맨 앞에서 시작한다 - 레일이 그려진 뒤(그려지기 전의 Tab 은 아무 데도 닿지 않는다) 포커스를 비워, 다음 Tab 이 첫 항목에 닿게 한다. */
async function fromTheTop(page) {
  await page.goto('/')
  await expect(railItem(page, 'Chat')).toBeVisible()
  await page.evaluate(() => { if (document.activeElement instanceof HTMLElement) document.activeElement.blur() })
}

function watchErrors(page) {
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  return errors
}

/** 받을 판이 있는 가짜 셸 업데이트 브리지(desktop-update.spec.js 의 fakeBridge 에서 이 스펙이 읽는 만큼) - 레일에 `Update available` 항목이 선다. `page.goto` 앞에 부른다. */
async function fakeUpdateBridge(page) {
  await page.addInitScript(() => {
    const status = { status: 'available', current: '0.3.0', offered: '0.4.0', progress: null, error: null, checkedAt: Date.now(),
      failedAt: null, disabled: false, restart: false, held: null }
    window.nabla = { desktop: {
      version: '0.3.0', backendVersion: '0.3.0',
      getStatus: async () => status, onStatus: () => () => {},
      check: async () => status, download: async () => status, updateAndRestart: async () => status, quitAndInstall: async () => ({ ok: true }),
    } }
  })
}

test.describe('Rail', () => {
  test('is 48px of icons named by aria-label, with no title, no visible words and the current page marked', async ({ page }) => {
    const errors = watchErrors(page)
    await page.goto('/')
    const aside = rail(page)
    await expect(railItem(page, 'Chat')).toHaveAttribute('aria-current', 'page')
    expect(await railTabNames(page)).toEqual(TABS)
    expect((await aside.boundingBox()).width).toBe(48)
    // 보이는 글자는 하나도 없다 - 얼굴 밑 이름 줄은 걷었다(D576). 표지 숫자와 사용률 숫자 말고는 영문자가 없다.
    // 하나뿐인 예외는 펼친 계정 줄의 고리 밑 한 줄(메일, 메일을 모르면 Settings 이름표 - 그 줄의 `title` 도)인데 계정 줄은 처음에 접혀 있다 - sidebar-usage.spec 이 펼쳐서 잰다(D576 9)
    await expect(aside.getByTestId('rail-caption')).toHaveCount(0)
    expect(await aside.evaluate((el) => /[A-Za-z]/.test(el.innerText))).toBe(false)
    // 네이티브 툴팁과 겹치는 title 은 어디에도 없다
    expect(await aside.locator('[title]').count()).toBe(0)
    // 누르는 칸은 32px 이상이다(WCAG 2.5.8)
    // 계정 줄을 여닫는 작은 화살표(`usage-strip-toggle`)만 20px 높이의 예외다(위아래 4px 틈으로 24px 표적의 간격 예외를 지킨다) - 폭은 32px 이다
    const boxes = await items(page).evaluateAll((els) => els.map((el) => { const r = el.getBoundingClientRect(); return [el.dataset.testid, Math.round(r.width), Math.round(r.height)] }))
    const sizes = boxes.filter(([id]) => id !== 'usage-strip-toggle')
    expect(sizes.length).toBeGreaterThanOrEqual(TABS.length + 3)        // 주 탭 + 늘 있는 사용률 · 톱니 + 로그인한 주인의 얼굴
    for (const [, w, h] of sizes) { expect(w).toBeGreaterThanOrEqual(32); expect(h).toBeGreaterThanOrEqual(32) }
    for (const [, w, h] of boxes.filter(([id]) => id === 'usage-strip-toggle')) { expect(w).toBeGreaterThanOrEqual(32); expect(h).toBeGreaterThanOrEqual(20) }
    // 고른 항목이 옮겨 간다
    await railItem(page, 'Workspace').click()
    await expect(railItem(page, 'Workspace')).toHaveAttribute('aria-current', 'page')
    await expect(railItem(page, 'Chat')).not.toHaveAttribute('aria-current', 'page')
    expect(errors).toEqual([])
  })

  test('Workspace sits directly below Routines in the top rail group, not in the footer, and a new Update item does not move Usage or Account', async ({ page }) => {
    await fakeUpdateBridge(page)
    await page.goto('/')
    const ids = () => rail(page).locator('[data-rail-item]').evaluateAll((els) => els.map((el) => el.getAttribute('data-testid')))
    await expect(railItem(page, 'Update available')).toBeVisible()
    const order = await ids()
    // 위 주 탭 nav 안의 차례 - Workspace 는 Routines 바로 아래에 선다
    const navIds = await rail(page).locator('nav [data-rail-tab]').evaluateAll((els) => els.map((el) => el.getAttribute('data-testid')))
    expect(navIds).toEqual(['rail-chat', 'rail-agents', 'rail-automations', 'rail-project'])
    const [routinesBox, workspaceBox] = [await railItem(page, 'Routines').boundingBox(), await railItem(page, 'Workspace').boundingBox()]
    expect(workspaceBox.y).toBeGreaterThan(routinesBox.y)
    expect(workspaceBox.y - (routinesBox.y + routinesBox.height)).toBeLessThanOrEqual(12)
    // 아래 묶음에는 Workspace 가 없다 - 아래에서 위로 계정 얼굴, Settings 톱니(D698 D7), 사용률, 그 위에 상태 항목(여기서는 Update)
    await expect(page.getByTestId('sidebar-footer').getByTestId('rail-project')).toHaveCount(0)
    expect(order.slice(-3)).toEqual(['sidebar-usage-trigger', 'rail-settings', 'account-trigger'])
    const update = order.indexOf('update-banner-trigger')
    expect(update).toBeGreaterThan(order.indexOf('rail-project'))
    expect(update).toBeLessThan(order.indexOf('sidebar-usage-trigger'))
    // 상태 항목이 서도 사용률과 계정은 움직이지 않는다 - 늘 있는 둘이 맨 아래다
    const at = async () => (await accountItem(page).boundingBox()).y
    const before = await at()
    await page.evaluate(() => {
      const host = document.querySelector('[data-testid="sidebar-footer"]')
      const b = document.createElement('button')
      b.setAttribute('data-rail-item', ''); b.className = 'inline-flex h-8 w-8 shrink-0'
      host.insertBefore(b, host.firstChild)
    })
    expect(await at()).toBe(before)
    // 고른 항목 알약은 테두리(inset-ring) 없는 부드러운 면이다
    expect(await railItem(page, 'Chat').evaluate((el) => getComputedStyle(el).boxShadow)).toBe('none')
    // 머리 띠는 52px 다 - 엔진의 위 띠 · `.pane-header` 와 한 높이(D669)
    const band = await page.getByTestId('sidebar-logo-button').evaluate((el) => el.parentElement.getBoundingClientRect().height)
    expect(band).toBe(52)
  })

  test('opening Settings clears the active highlight from Chat on the left rail and restores it when Settings closes', async ({ page }) => {
    await page.goto('/')
    const chat = railItem(page, 'Chat')
    const sidebarSel = () => page.evaluate(() => {
      const probe = document.createElement('div')
      probe.style.backgroundColor = 'var(--color-sidebar-sel)'
      document.body.appendChild(probe)
      const color = getComputedStyle(probe).backgroundColor
      probe.remove()
      return color
    })
    const bgOf = (loc) => loc.evaluate((el) => getComputedStyle(el).backgroundColor)
    const sel = await sidebarSel()
    await expect(chat).toHaveAttribute('aria-current', 'page')
    expect(await bgOf(chat)).toBe(sel)

    // 계정 메뉴에서 Settings 를 열면 Chat 은 활성 표지와 알약을 잃는다
    const menu = await openAccountMenu(page)
    await menu.getByRole('menuitem', { name: 'Settings', exact: true }).click()
    await expect(page.getByTestId('settings')).toBeVisible()
    await expect(chat).not.toHaveAttribute('aria-current', 'page')
    await expect(rail(page).locator('[data-rail-tab][aria-current="page"]')).toHaveCount(0)
    await expect.poll(() => bgOf(chat)).not.toBe(sel)
    await expect(railItem(page, 'Settings')).toHaveAttribute('class', /bg-sidebar-sel/)   // Settings 칸이 열린 것은 톱니의 알약이 말한다(D698 D7)
    await expect(accountItem(page)).not.toHaveAccessibleDescription(/Settings is open/)

    // Settings 를 닫으면 아래 탭(Chat)이 다시 활성을 되찾는다
    await page.getByTestId('settings-done').click()
    await expect(page.getByTestId('settings')).toHaveCount(0)
    await expect(chat).toHaveAttribute('aria-current', 'page')
    await expect.poll(() => bgOf(chat)).toBe(sel)

    // 단축키(Ctrl+,)로 열어도 같고, 레일에서 Chat 을 누르면 Settings 가 닫히며 Chat 이 다시 켜진다
    await page.evaluate(() => { if (document.activeElement instanceof HTMLElement) document.activeElement.blur() })
    await page.keyboard.press('ControlOrMeta+,')
    await expect(page.getByTestId('settings')).toBeVisible()
    await expect(chat).not.toHaveAttribute('aria-current', 'page')
    await chat.click()
    await expect(page.getByTestId('settings')).toHaveCount(0)
    await expect(chat).toHaveAttribute('aria-current', 'page')
  })

  test('the pointer tooltip waits 300ms, a neighbour opens at once and it closes 100ms after the pointer leaves', async ({ page }) => {
    await frozenClock(page)
    await page.goto('/')
    await railItem(page, 'Workspace').hover()
    await page.clock.runFor(299)
    await expect(tip(page)).toHaveCount(0)
    await page.clock.runFor(1)
    await expect(tip(page)).toHaveCount(1)
    await expect(tip(page)).toHaveText('WorkspacePersonal')             // 첫 줄은 이름, 둘째 줄은 지금 자리(조직이 없는 판은 Personal, D669)
    await expect(tip(page)).toHaveAttribute('aria-hidden', 'true')
    // 이름은 aria-label 이 말한다 - 툴팁에만 있는 정보는 없다(둘째 줄은 aria-describedby 로 같이 읽힌다)
    await expect(railItem(page, 'Workspace')).toHaveAccessibleName('Workspace')
    await expect(railItem(page, 'Workspace')).toHaveAccessibleDescription('Personal')
    // 이웃으로 옮기면 기다리지 않고 글만 바뀐다
    await railItem(page, 'Routines').hover()
    await expect(tip(page)).toHaveCount(1)
    await expect(tip(page)).toContainText('Routines')
    // 항목도 툴팁도 떠나면 100ms 뒤에 닫힌다
    await page.mouse.move(700, 450)
    await page.clock.runFor(99)
    await expect(tip(page)).toHaveCount(1)
    await page.clock.runFor(1)
    await expect(tip(page)).toHaveCount(0)
    // 닫힌 지 500ms 가 넘으면 다음 호버는 다시 차갑다
    await page.clock.runFor(600)
    await railItem(page, 'Routines').hover()
    await page.clock.runFor(299)
    await expect(tip(page)).toHaveCount(0)
    await page.clock.runFor(1)
    await expect(tip(page)).toHaveCount(1)
  })

  test('the pointer can travel onto the tooltip without closing it', async ({ page }) => {
    await frozenClock(page)
    await page.goto('/')
    await railItem(page, 'Workspace').hover()
    await page.clock.runFor(300)
    await expect(tip(page)).toHaveCount(1)
    const card = await tip(page).boundingBox()
    await page.mouse.move(card.x + card.width / 2, card.y + card.height / 2)
    await page.clock.runFor(500)
    await expect(tip(page)).toHaveCount(1)                              // WCAG 1.4.13 - 툴팁 위의 포인터는 닫지 않는다
    await page.mouse.move(700, 450)
    await page.clock.runFor(100)
    await expect(tip(page)).toHaveCount(0)
  })

  test('keyboard focus opens the tooltip at once, a mouse click does not, and Esc closes only the tooltip', async ({ page }) => {
    await fromTheTop(page)
    await page.keyboard.press('Tab')
    await expect(railItem(page, 'Chat')).toBeFocused()
    await expect(tip(page)).toHaveCount(1)                              // 기다림 없이 - 키보드 포커스
    await expect(tip(page)).toHaveText('Chat')
    await page.keyboard.press('Escape')
    await expect(tip(page)).toHaveCount(0)
    await expect(railItem(page, 'Chat')).toBeFocused()                  // 포커스는 그대로 - 닫기만 한다
    await page.keyboard.press('Tab')
    await expect(railItem(page, 'Agent Hub')).toBeFocused()             // Chat 다음 주 탭은 Agent Hub 다(D660 - Inbox 는 레일에 없고, Workspace 는 Routines 바로 아래다)
    await expect(tip(page)).toContainText('Agent Hub')
    // 마우스로 누른 포커스에는 뜨지 않는다
    await page.mouse.move(700, 450)
    await railItem(page, 'Routines').click()
    await expect(railItem(page, 'Routines')).toBeFocused()
    await page.waitForTimeout(500)                                      // 포인터 지연(300ms)이 지난 뒤에도 - 누름이 접은 항목은 안 뜬다
    await expect(tip(page)).toHaveCount(0)
  })

  // Esc 가 툴팁을 닫고 같은 누름이 도는 Chat 턴도 멈추던 시험은 Nabla 의 Chat 화면과 함께 걷었다(D654 - 엔진 채팅은 런타임 자신의 화면 안에서 Esc 를 받는다)

  test('the arrow keys, Home and End move focus along the rail and wrap at the ends', async ({ page }) => {
    await page.goto('/')
    await railItem(page, 'Chat').focus()
    await page.keyboard.press('ArrowDown')
    await expect(railItem(page, 'Agent Hub')).toBeFocused()             // Chat 바로 아래는 Agent Hub 다(D660 - Inbox · Tasks 는 레일 밖, D698 - Skills 는 Studio 안)
    await page.keyboard.press('ArrowDown')
    await expect(railItem(page, 'Routines')).toBeFocused()
    await page.keyboard.press('ArrowDown')
    await expect(railItem(page, 'Workspace')).toBeFocused()             // Workspace 는 Routines 바로 아래다
    await page.keyboard.press('ArrowUp')
    await expect(railItem(page, 'Routines')).toBeFocused()
    await page.keyboard.press('End')
    await expect(items(page).last()).toBeFocused()                      // 아래 묶음의 맨 끝(계정, D531)까지 한 줄이다
    await page.keyboard.press('ArrowUp')
    await expect(railItem(page, 'Settings')).toBeFocused()              // 계정 바로 위는 Settings 톱니다(D698 D7)
    await page.keyboard.press('ArrowUp')
    await expect(railItem(page, /^Subscription usage/)).toBeFocused()   // 그 위는 사용률이다
    await page.keyboard.press('ArrowDown')
    await page.keyboard.press('ArrowDown')
    await page.keyboard.press('ArrowDown')
    await expect(railItem(page, 'Chat')).toBeFocused()                  // 끝에서 처음으로 돌아간다
    await page.keyboard.press('ArrowUp')
    await expect(items(page).last()).toBeFocused()
    await page.keyboard.press('Home')
    await expect(railItem(page, 'Chat')).toBeFocused()
    // 수식어 키가 눌린 방향키는 가로채지 않는다
    await page.keyboard.press('Alt+ArrowDown')
    await expect(railItem(page, 'Chat')).toBeFocused()
  })

  test('with reduced motion the tooltip does not fade in', async ({ page }) => {
    await page.goto('/')
    await railItem(page, 'Workspace').hover()
    await expect(tip(page)).toBeVisible()
    const normal = await tip(page).evaluate((el) => parseFloat(getComputedStyle(el).animationDuration))
    expect(normal).toBeGreaterThan(0.05)                                // 120ms 비침
    await page.mouse.move(700, 450)
    await expect(tip(page)).toHaveCount(0)
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await railItem(page, 'Routines').hover()
    await expect(tip(page)).toBeVisible()
    const reduced = await tip(page).evaluate((el) => parseFloat(getComputedStyle(el).animationDuration))
    expect(reduced).toBeLessThan(0.01)                                  // 전역 움직임 줄이기가 비침을 없앤다
  })
})

test.describe('Rail tooltip and the web view', () => {
  test('a tooltip that lands on a web view holds the overlay while it is up, and sweeping the rail keeps it held', async ({ page }) => {
    // 뷰가 레일 바로 오른쪽에 서는 배치 - 웹 pane 이 Chat pane 왼쪽에 있다(D660 부터 웹 칸은 Chat pane 에 들지 않는다. 그 사이에 서던 대화 기록 판은 D654 에서 걷었다)
    const view = 'bt_00000000000000b1'
    await page.addInitScript((id) => {
      try {
        localStorage.setItem('nabla.browser.layout', JSON.stringify({ v: 1, focused: 'p_000000000002', root: { kind: 'split', id: 's_000000000001', dir: 'row',
          ratio: 0.5, first: { kind: 'pane', id: 'p_000000000002', tabs: [id], active: id }, second: { kind: 'pane', id: 'p_000000000001', tabs: ['nabla'], active: 'nabla' } } }))
      } catch { /* 막힌 저장소 */ }
    }, view)
    await fakeShell(page, [shellRow(view, { title: 'wv', state: 'live' })])
    await page.goto('/')
    await expect.poll(async () => (await shellCalls(page, 'views')).at(-1)?.[1].length).toBe(1)
    const [aside, area] = [await rail(page).boundingBox(), await page.getByTestId('web-pane').boundingBox()]
    expect(Math.abs(area.x - (aside.x + aside.width))).toBeLessThanOrEqual(1)
    await railItem(page, 'Workspace').hover()
    await expect(tip(page)).toBeVisible()
    await expect.poll(() => shellCalls(page, 'overlay')).toEqual([['overlay', true]])
    // 이웃 항목으로 훑는 동안 덮개는 true 로 이어진다 - 사이에 false 가 없다
    await railItem(page, 'Routines').hover()
    await expect(tip(page)).toContainText('Routines')
    await railItem(page, 'Agent Hub').hover()
    await expect(tip(page)).toContainText('Agent Hub')
    expect(await shellCalls(page, 'overlay')).toEqual([['overlay', true]])
    // 툴팁이 닫히면 뷰가 돌아온다
    await page.mouse.move(700, 450)
    await expect(tip(page)).toHaveCount(0)
    await expect.poll(() => shellCalls(page, 'overlay')).toEqual([['overlay', true], ['overlay', false]])
  })

  test('without a web view under the tooltip no overlay is raised', async ({ page }) => {
    await fakeShell(page, [shellRow('wv', { state: 'live' })])
    await page.goto('/')
    await expect(page.getByRole('tab', { name: 'wv' })).toBeVisible()  // 웹 칸의 뷰는 Chat 오른쪽 pane 에 선다(D660) - 레일 툴팁과 겹치지 않는다
    await expect.poll(async () => (await shellCalls(page, 'views')).at(-1)?.[1].length).toBe(1)
    await railItem(page, 'Workspace').hover()
    await expect(tip(page)).toBeVisible()
    await page.mouse.move(700, 450)
    await expect(tip(page)).toHaveCount(0)
    expect(await shellCalls(page, 'overlay')).toEqual([])
  })
})

// ── AF1 review P2 (review-221) ──────────────────────────────────────────────────────────────────────────────────────────────────────────
// 다섯 중 레일 항목만으로 재는 둘 - 예약 중의 창 사건, 키보드 누름과 포인터 항목. 나머지 셋(팝오버 안 portal 창 · 사라지는 항목의 카드 · 바깥 label 의 포커스)은 팝오버가 필요해
// 이 파일 아래의 `Rail popovers` 절에 있다.
test.describe('AF1 review P2 - tooltip', () => {
  const away = {
    'the window is resized': (page) => page.setViewportSize({ width: 1281, height: 801 }),
    'the window loses focus': (page) => page.evaluate(() => window.dispatchEvent(new Event('blur'))),
    'the rail scrolls': (page) => rail(page).locator('nav').evaluate((el) => el.dispatchEvent(new Event('scroll'))),
  }
  for (const [what, act] of Object.entries(away)) {
    test(`${what} during the 300ms wait cancels the tooltip`, async ({ page }) => {
      await frozenClock(page)
      await page.goto('/')
      // nav 안의 항목이다 - nav 의 스크롤은 그 안의 항목을 옮기므로 열기 예약이 취소된다
      await railItem(page, 'Agent Hub').hover()
      await page.clock.runFor(150)                                      // 아직 열기 예약 중이다 - 카드가 없다
      await expect(tip(page)).toHaveCount(0)
      await act(page)
      await page.clock.runFor(400)
      await expect(tip(page)).toHaveCount(0)                            // 예약이 취소됐다 - 300ms 가 지나도 안 뜬다
    })
  }

  test('pressing the keyboard-focused item also closes the tooltip of the item under the pointer', async ({ page }) => {
    await frozenClock(page)
    await fromTheTop(page)
    await page.keyboard.press('Tab')                                    // 키보드 포커스는 Chat
    await expect(railItem(page, 'Chat')).toBeFocused()
    await railItem(page, 'Routines').hover()                            // 포인터는 Routines - 툴팁이 Routines 로 바뀐다
    await expect(tip(page)).toContainText('Routines')
    await page.keyboard.press('Enter')                                  // 포커스 항목(Chat)을 키보드로 누른다
    await expect(tip(page)).toHaveCount(0)
    await page.clock.runFor(2000)
    await expect(tip(page)).toHaveCount(0)                              // 방금 닫힌 Repository 의 툴팁이 따뜻한 열기로 되살아나지 않는다
  })
})

// ── 팝오버 ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
// 아래 묶음의 팝오버(Needs you · 계정)는 레일 오른쪽에 열리고 사용률 고리는 가운데의 큰 창(D724)을 연다 - 셋은 한 번에 하나다. 항목 이름 · testid 는 PRD §4.5 의 표 그대로다.
const usageItem = (page) => railItem(page, /^Subscription usage/)
const usagePopover = (page) => page.getByTestId('usage-popover')

/** `/api/runs/active` · `/api/approvals` 를 스텁한다. 사람을 기다리는 노드 하나 + (선택) 도구 승인 하나. `state.runs` 를 바꾸면 다음 읽기에 반영된다. */
async function stubWaiting(page, { approval = false } = {}) {
  const run = {
    run_id: 'rl-1', structure_id: 'rl', structure_name: 'Rail team', mode: 'org', query: 'q', calls: 1, elapsed: 4,
    active_nodes: [], busy_agents: [], agents: [], done_nodes: 0, total_nodes: 1, says: [],
    nodes: { worker: { state: 'waiting', ...(approval ? { reason: 'awaiting_permission' } : {}) } }, waiting: ['worker'],
  }
  const state = { runs: [run] }
  await page.route('**/api/runs/active', (route) => route.fulfill({ json: { runs: state.runs } }))
  await page.route('**/api/approvals?state=pending', (route) => route.fulfill({
    json: approval && state.runs.length ? [{ id: 'rl-approval', run_id: 'rl-1', node: 'worker', agent: 'codex', state: 'pending', categories: ['delete'], action: { tool: 'delete_file' } }] : [],
  }))
  // Inbox 의 안 읽은 보고 · 시작 전 Task 도 Needs you 의 수에 든다 - 이 인스턴스의 데이터 뿌리를 다른 스펙이 같이 쓰므로 0 으로 고정한다
  await page.route('**/api/inbox/reports?*', (route) => route.fulfill({ json: { reports: [], total: 0 } }))
  await page.route('**/api/tasks?*', (route) => route.fulfill({ json: { tasks: [], total: 0 } }))
  await quietDecisions(page)
  // 기다리는 handoff 도 Inbox 의 요청 수로 Needs you 에 든다 - D654 부터 대화가 청한 것까지 세므로(다른 스펙이 남긴 것) 같이 비운다
  await page.route((url) => url.pathname === '/api/agent-handoffs', (route) => (route.request().method() === 'GET'
    ? route.fulfill({ json: { handoffs: [] } }) : route.fallback()))
  return state
}

test.describe('Rail popovers', () => {
  test('one popover at a time opens to the right inside the window; Esc and an outside press close it and focus returns', async ({ page }) => {
    const errors = watchErrors(page)
    await page.goto('/')
    const size = page.viewportSize()
    const menu = await openAccountMenu(page)
    const box = await menu.boundingBox()
    expect(box.x).toBeGreaterThanOrEqual(55)                            // 레일 오른쪽 8px(창 왼쪽에서 56px)
    expect(box.x).toBeLessThanOrEqual(80)
    expect(box.x + box.width).toBeLessThanOrEqual(size.width)
    expect(box.y).toBeGreaterThanOrEqual(0)
    expect(box.y + box.height).toBeLessThanOrEqual(size.height)
    // 다른 팝오버를 열면 앞의 것이 닫힌다
    await usageItem(page).click()
    await expect(usagePopover(page)).toBeVisible()
    await expect(menu).toHaveCount(0)
    await expect(accountItem(page)).toHaveAttribute('aria-expanded', 'false')
    // Esc 는 맨 위 한 겹을 닫고 포커스는 트리거로 돌아온다
    await page.keyboard.press('Escape')
    await expect(usagePopover(page)).toHaveCount(0)
    await expect(usageItem(page)).toBeFocused()
    // 바깥을 누르면 닫힌다
    const again = await openAccountMenu(page)
    await page.mouse.click(700, 450)
    await expect(again).toHaveCount(0)
    expect(errors).toEqual([])
  })

  test('Tab past the edge of a dialog popover closes it and returns to the trigger, and the account menu keeps its entries out of the Tab order', async ({ page }) => {
    await stubWaiting(page)
    await page.goto('/')
    const trigger = railItem(page, 'Needs you')
    const pop = await openRailPopover(page, 'Needs you')
    await page.keyboard.press('Shift+Tab')                              // 첫 요소에서 거꾸로 - 본문의 엉뚱한 곳으로 튀지 않는다
    await expect(pop).toHaveCount(0)
    await expect(trigger).toBeFocused()
    const again = await openRailPopover(page, 'Needs you')
    for (let i = 0; i < 12 && (await again.count()) > 0; i += 1) await page.keyboard.press('Tab')   // 마지막 요소 다음의 Tab
    await expect(again).toHaveCount(0)
    await expect(trigger).toBeFocused()
    // 계정 메뉴의 줄은 방향키로 돈다(tabindex -1) - 묶음 밖에 Tab 으로 닿을 것이 없어(D746 - 접힌 Details 는 걷었다) 첫 Tab 이 경계라 닫고 트리거로 돌아간다
    const menu = await openAccountMenu(page)
    await expect(menu.getByRole('menuitem').first()).toBeFocused()
    await page.keyboard.press('Tab')
    await expect(menu).toHaveCount(0)
    await expect(accountItem(page)).toBeFocused()
    // 거꾸로는 첫 줄에서 바로 경계다
    const second = await openAccountMenu(page)
    await expect(second.getByRole('menuitem').first()).toBeFocused()
    await page.keyboard.press('Shift+Tab')
    await expect(second).toHaveCount(0)
    await expect(accountItem(page)).toBeFocused()
  })

  // review-225 P2 - 업데이트 카드의 첫 포커스는 카드 자신(section tabindex=-1)이다. 루트도 첫 Tab 가능 요소도 아닌 그 자리에서의 Shift+Tab 이 경계로 읽히지 않으면
  // 팝오버가 닫힌 채 포커스가 문서의 앞 요소(Chat 의 Send)로 튄다
  test('Shift+Tab from the update card’s first focus closes the popover and returns to the update item, and Tab past the button does too', async ({ page }) => {
    await fakeUpdateBridge(page)
    await page.goto('/')
    const trigger = railItem(page, 'Update available')
    const pop = await openRailPopover(page, 'Update available')
    const card = pop.getByTestId('update-banner')
    await expect(card).toBeFocused()                                    // 첫 포커스는 단추가 아니라 카드 자신이다(첫 Enter 가 재시작을 걸지 않게)
    await page.keyboard.press('Shift+Tab')
    await expect(pop).toHaveCount(0)
    await expect(trigger).toBeFocused()                                 // Chat 의 Send 가 아니라 트리거
    // 같은 카드에서 앞으로 - 카드 → 단추 → 다음 Tab 은 경계
    const again = await openRailPopover(page, 'Update available')
    await expect(again.getByTestId('update-banner')).toBeFocused()
    await page.keyboard.press('Tab')
    await expect(again.getByTestId('update-banner-action')).toBeFocused()
    await page.keyboard.press('Tab')
    await expect(again).toHaveCount(0)
    await expect(trigger).toBeFocused()
  })

  test('no tooltip shows while a popover is open', async ({ page }) => {
    await page.goto('/')
    await openAccountMenu(page)
    await railItem(page, 'Workspace').hover()
    await page.waitForTimeout(500)                                      // 포인터 지연(300ms)이 지난 뒤에도
    await expect(tip(page)).toHaveCount(0)
  })

  test('a web view is hidden while a popover is open', async ({ page }) => {
    await fakeShell(page, [shellRow('wv', { state: 'live' })])
    await page.goto('/')
    await page.getByRole('tab', { name: 'wv' }).click()
    await expect.poll(async () => (await shellCalls(page, 'views')).at(-1)?.[1].length).toBe(1)
    const menu = await openAccountMenu(page)
    await expect.poll(() => shellCalls(page, 'overlay')).toEqual([['overlay', true]])
    await page.keyboard.press('Escape')
    await expect(menu).toHaveCount(0)
    await expect.poll(() => shellCalls(page, 'overlay')).toEqual([['overlay', true], ['overlay', false]])
  })
})

// ── AF1 review P2 - 팝오버가 있어야 재는 셋 ───────────────────────────────────────────────────────────────────────────────────────────
test.describe('AF1 review P2 - popover', () => {
  test('a window opened from the popover body keeps the popover open: Esc closes the window first, a second Esc the popover', async ({ page }) => {
    await stubWaiting(page, { approval: true })
    await page.goto('/')
    const pop = await openRailPopover(page, 'Needs you')
    await pop.getByTestId('needs-you-item').first().click()              // 도구 승인 줄 - Pending actions 창이 열린다
    const dialog = page.getByRole('dialog', { name: 'Pending actions' })
    await expect(dialog).toBeVisible()
    // 창은 body 로 portal 된 DOM 이라 팝오버 밖이지만 팝오버의 안쪽으로 센다 - 창 안을 눌러도 팝오버가 닫히지 않고 창이 사라지지도 않는다
    await dialog.getByRole('heading', { name: 'Pending actions' }).click()
    await expect(dialog).toBeVisible()
    await expect(pop).toBeVisible()
    await dialog.getByTestId('permission-card').first().click()
    await expect(dialog).toBeVisible()
    await expect(pop).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
    await expect(pop).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(pop).toHaveCount(0)
    // 창의 배경을 눌러 창만 닫는 길도 팝오버를 닫지 않는다
    const second = await openRailPopover(page, 'Needs you')
    await second.getByTestId('needs-you-item').first().click()
    await expect(dialog).toBeVisible()
    await page.mouse.click(5, 5)
    await expect(dialog).toHaveCount(0)
    await expect(second).toBeVisible()
  })

  test('a press on a label outside the popover keeps the focus the label gave its control', async ({ page }) => {
    await page.goto('/')
    await page.evaluate(() => {
      document.body.insertAdjacentHTML('beforeend',
        '<label id="rail-p2-label" for="rail-p2-input" style="position:fixed;left:700px;top:300px;z-index:20;padding:6px">Outside label</label>'
        + '<input id="rail-p2-input" style="position:fixed;left:700px;top:340px;z-index:20">')
    })
    await openAccountMenu(page)
    await page.locator('#rail-p2-label').click()
    await page.waitForTimeout(200)                                      // 몇 프레임 - 트리거로 되돌리는 예약이 다 지나갈 때까지
    await expect(page.locator('#rail-p2-input')).toBeFocused()          // 되돌림이 label 이 준 포커스를 뺏지 않는다
    await expect(page.getByRole('menu', { name: 'Account menu' })).toHaveCount(0)
  })

  test('removing the item while the pointer is on its tooltip closes the tooltip and the next hover waits again', async ({ page }) => {
    const state = await stubWaiting(page)
    await frozenClock(page)
    await page.goto('/')
    const needs = railItem(page, 'Needs you')
    await expect(needs).toBeVisible()
    await page.waitForLoadState('networkidle').catch(() => {})          // 첫 읽기가 다 와서 레일 아래 묶음이 섰다(늦은 구독 계정 화살표가 항목을 밀지 않는다)
    await needs.hover()
    await page.clock.runFor(300)
    await expect(tip(page)).toContainText('Needs you')
    const card = await tip(page).boundingBox()
    await page.mouse.move(card.x + card.width / 2, card.y + card.height / 2)   // 포인터가 툴팁 카드 위에 있다
    await page.clock.runFor(200)
    await expect(tip(page)).toHaveCount(1)
    state.runs = []                                                     // 기다리던 run 이 끝났다 - 다음 읽기에 항목이 사라진다
    await page.clock.runFor(3100)
    await expect(needs).toHaveCount(0)
    await expect(tip(page)).toHaveCount(0)                              // 카드는 항목과 함께 사라졌다
    // 사라진 지 500ms 가 넘은 뒤의 호버는 다시 차갑다 - 남은 상태 때문에 바로 뜨지 않는다
    await page.clock.runFor(700)
    await railItem(page, 'Workspace').hover()
    await expect(tip(page)).toHaveCount(0)
    await page.clock.runFor(299)
    await expect(tip(page)).toHaveCount(0)
    await page.clock.runFor(1)
    await expect(tip(page)).toHaveCount(1)
  })
})

// ── AF2 review P2 (review-225) - 팝오버 몸통이 연 창 안의 포커스 ─────────────────────────────────────────────────────────────────────────────
// Needs you 의 Pending actions 창(aria-modal)에서 Allow 를 키보드로 누르면 승인이 끝나 단추가 사라지고 포커스가 문서로 떨어진다. 팝오버의 포커스 복구가
// 그 순간 팝오버 루트(창 뒤)를 잡으면 다음 Tab 이 창 밖으로 나간다 - 창이 떠 있는 동안 복구는 그 창의 대화상자가 받는다.
test.describe('AF2 review P2 - focus inside a window opened from a popover', () => {
  test('finishing a keyboard approval in Pending actions keeps the focus in the window, not on the popover behind it', async ({ page }) => {
    const errors = watchErrors(page)
    const state = await stubWaiting(page, { approval: true })
    await page.route('**/api/approvals/rl-approval/allow', async (route) => {
      state.runs = []                                                   // 승인이 끝났다 - 기다림도 사라진다
      await route.fulfill({ json: { id: 'rl-approval', run_id: 'rl-1', node: 'worker', agent: 'codex', state: 'allowed', categories: ['delete'], action: { tool: 'delete_file' } } })
    })
    await page.goto('/')
    const pop = await openRailPopover(page, 'Needs you')
    const row = pop.getByTestId('needs-you-item').first()
    await row.focus()
    await page.keyboard.press('Enter')                                  // 키보드로 Pending actions 창을 연다
    const dialog = page.getByRole('dialog', { name: 'Pending actions' })
    await expect(dialog).toBeVisible()
    const allow = dialog.getByRole('button', { name: 'Allow', exact: true })
    for (let i = 0; i < 8 && !(await allow.evaluate((el) => el === document.activeElement)); i += 1) await page.keyboard.press('Tab')
    await expect(allow).toBeFocused()
    await page.keyboard.press('Enter')                                  // 키보드 승인
    await expect(allow).toHaveCount(0)                                  // 승인이 끝나 Allow 가 사라졌다 - 포커스가 문서로 떨어지는 순간
    await page.waitForTimeout(300)                                      // 복구가 도는 프레임들을 지나 보낸다
    const inside = () => dialog.evaluate((el) => el.contains(document.activeElement))
    expect(await inside()).toBe(true)                                   // 포커스는 창 안에 있다
    await expect(pop).not.toBeFocused()                                 // 창 뒤의 팝오버 루트가 아니다
    await page.keyboard.press('Tab')
    expect(await inside()).toBe(true)                                   // 다음 Tab 도 창 안에서 돈다(창 뒤의 줄로 나가지 않는다)
    await expect(dialog).toBeVisible()
    await expect(pop).toBeVisible()
    // 창을 닫으면 팝오버가 다시 복구를 맡는다 - Esc 한 번이 창만 닫는다
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
    await expect(pop).toBeVisible()
    expect(errors).toEqual([])
  })
})

// ── 낮은 창 · 키 · 포커스 넘기기 (PRD §4.6 · §4.7) ─────────────────────────────────────────────────────────────────────────────────────────
// 진짜 상태 항목은 서버 상태에 달려 있어, 높이 셈과 포커스 넘기기에는 32px 단추를 레일에 직접 꽂아 흉내 낸다(React 밖의 DOM 이라 다시 그려도 건드리지 않는다).
// 꽂은 단추도 `data-rail-item` 이라 레일의 키 이동 · 포커스 넘기기가 진짜 항목처럼 다룬다. 진짜 항목이 더 서지 않게 기다리는 run 은 비운다.
const PLUG = 'relative inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg'

/** 아래 묶음 맨 위(진짜 상태 항목이 서는 자리)에 단추 n 개를 꽂는다. 문서 순서로 `plug 0` ... `plug n-1`. */
const plugFooter = (page, count) => page.evaluate(([n, cls]) => {
  const host = document.querySelector('[data-testid="sidebar-footer"]')
  for (let i = n - 1; i >= 0; i -= 1) {
    const b = document.createElement('button')
    b.setAttribute('data-rail-item', ''); b.setAttribute('data-plug', 'footer'); b.setAttribute('aria-label', `plug ${i}`); b.className = cls
    host.insertBefore(b, host.firstChild)
  }
}, [count, PLUG])

/** 주 탭 목록(nav) 끝에 탭 모양 단추 n 개를 꽂는다 - 진짜 목록(여섯 - D517 에서 Apps 를 걷었다)보다 탭이 더 늘어난 때를 흉내 낸다. */
const plugNav = (page, count) => page.evaluate(([n, cls]) => {
  const nav = document.querySelector('nav[aria-label="Main"]')
  for (let i = 0; i < n; i += 1) {
    const b = document.createElement('button')
    b.setAttribute('data-rail-item', ''); b.setAttribute('data-plug', 'nav'); b.setAttribute('aria-label', `tab plug ${i}`); b.className = cls
    nav.appendChild(b)
  }
}, [count, PLUG])

/** 기다리는 run 이 없는 상태로 연다 - 진짜 `Needs you` 항목이 서지 않는다. 사용률 응답(인스턴스의 것)이 아래 묶음에 계정 줄을 더해 탭 목록의 높이를 바꾸므로
 *  그 답이 그려진 뒤에 돌려준다 - 앱이 처음 설 때의 요청 차례가 바뀌어도 높이를 재는 시험 한가운데에서 목록이 줄지 않게 */
async function openQuiet(page) {
  const state = await stubWaiting(page)
  state.runs = []
  const usage = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/usage')
  await page.goto('/')
  await expect(railItem(page, 'Chat')).toBeVisible()
  await usage
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))))
}

/** aside · nav 가 넘치는 높이와 nav 의 스크롤바 폭(48px 안에서 항목을 옆으로 미는 10px). */
const overflowOf = (page) => page.evaluate(() => {
  const nav = document.querySelector('nav[aria-label="Main"]')
  const aside = nav.closest('aside')
  return { aside: aside.scrollHeight - aside.clientHeight, nav: nav.scrollHeight - nav.clientHeight, bar: nav.offsetWidth - nav.clientWidth }
})

test.describe('Rail in the smallest desktop window (960 x 569 of content)', () => {
  test.use({ viewport: { width: 960, height: 569 } })

  // 아래 묶음에는 늘 서는 항목이 둘이다(사용률 · 얼굴 하나만 남은 계정, D576 - 옛 Menu · Settings 톱니와 얼굴 밑 이름 줄을 걷었다). 걷은 높이만큼 탭 몫이 늘었으므로
  // 진짜 탭과 상태 항목 넷, 일곱째 탭과 상태 항목 셋이 넉넉히 들어간다. 그보다 많이 서면 탭 목록만 스크롤한다(그 꼴은 아래 440px 시험이 잰다)
  test('the six tabs and four status items fit without any scrolling', async ({ page }) => {
    await openQuiet(page)
    await plugFooter(page, 4)
    await expect.poll(() => overflowOf(page)).toEqual({ aside: 0, nav: 0, bar: 0 })
    await expect(rail(page).locator('nav')).not.toHaveAttribute('data-fade', /.+/)
  })

  test('a seventh tab with three status items still fits', async ({ page }) => {
    await openQuiet(page)
    await plugNav(page, 1)
    await plugFooter(page, 3)
    await expect.poll(() => overflowOf(page)).toEqual({ aside: 0, nav: 0, bar: 0 })
  })
})

test.describe('Rail in a short window (440px)', () => {
  test.use({ viewport: { width: 960, height: 440 } })

  test('only the tab list scrolls: the head band and the bottom group stay put, the cut edge fades, the scrollbar is hidden', async ({ page }) => {
    await openQuiet(page)
    await plugNav(page, 3)
    await plugFooter(page, 4)
    const nav = rail(page).locator('nav')
    await expect(nav).toHaveAttribute('data-fade', 'bottom')            // 아래가 잘려 있다
    const logo = page.getByTestId('sidebar-logo')
    const foot = page.getByTestId('sidebar-footer')
    const logoTop = await logo.evaluate((el) => el.getBoundingClientRect().top)
    const footBottom = await foot.evaluate((el) => el.getBoundingClientRect().bottom)
    await nav.evaluate((el) => { el.scrollTop = 20 })
    await expect(nav).toHaveAttribute('data-fade', 'both')              // 가운데 - 위아래가 다 잘렸다
    await nav.evaluate((el) => { el.scrollTop = el.scrollHeight })
    await expect(nav).toHaveAttribute('data-fade', 'top')               // 끝 - 위만 잘렸다
    expect(await logo.evaluate((el) => el.getBoundingClientRect().top)).toBe(logoTop)
    expect(await foot.evaluate((el) => el.getBoundingClientRect().bottom)).toBe(footBottom)
    const over = await overflowOf(page)
    expect(over.aside).toBe(0)                                          // aside 자체는 스크롤하지 않는다
    expect(over.bar).toBe(0)                                            // 스크롤바가 48px 안의 폭을 먹지 않는다
    // Playwright 의 헤드리스 크로미움은 스크롤바를 늘 숨겨 폭으로는 CSS 를 못 잰다 - 숨긴다는 선언은 계산된 스타일로 잰다
    expect(await nav.evaluate((el) => getComputedStyle(el).scrollbarWidth)).toBe('none')
    expect(await rail(page).evaluate((el) => getComputedStyle(el).scrollbarWidth)).toBe('none')
    // 창이 커져 다 들어가면 흐림이 걷히고 다시 낮아지면 잘린 가장자리에 돌아온다
    await page.setViewportSize({ width: 960, height: 900 })
    await expect(nav).not.toHaveAttribute('data-fade', /.+/)
    await page.setViewportSize({ width: 960, height: 440 })
    await expect(nav).toHaveAttribute('data-fade', /top|bottom|both/)
  })

  test('keyboard focus brings an item out from under the fade', async ({ page }) => {
    await openQuiet(page)
    await plugNav(page, 3)
    await plugFooter(page, 4)
    const nav = rail(page).locator('nav')
    const plug = page.locator('nav[aria-label="Main"] [data-plug="nav"]').nth(1)       // 맨 끝에서 둘째 탭 - 뒤에 한 칸이 더 있어 스크롤 범위 끝이 아니다
    const clearance = () => plug.evaluate((el) => {
      const navBox = el.closest('nav').getBoundingClientRect()
      return navBox.bottom - el.getBoundingClientRect().bottom
    })
    await nav.evaluate((el) => { el.scrollTop = 0 })
    await plug.focus()                                                  // 화면 밖에 있던 항목에 포커스 - 흐림(12px) 밖까지 스크롤해 온다
    expect(await clearance()).toBeGreaterThanOrEqual(11.5)
    // 보이긴 하지만 흐림 안(가장자리 5px)에 걸친 항목에 포커스를 주면 흐림 밖으로 밀려 나온다 - `.rail-scroll` 의 `scroll-padding` 을 브라우저의 포커스 스크롤이 지킨다
    // (처음에 두었던 명시적 `scrollIntoView` 처리기를 떼도 이 시험이 초록이라 처리기는 뺐다)
    await page.evaluate(() => { if (document.activeElement instanceof HTMLElement) document.activeElement.blur() })
    await nav.evaluate((el) => { el.scrollTop = 0 })
    await plug.evaluate((el) => {
      const navEl = el.closest('nav')
      navEl.scrollTop += el.getBoundingClientRect().bottom - (navEl.getBoundingClientRect().bottom - 5)
    })
    expect(Math.round(await clearance())).toBe(5)
    await plug.focus()
    expect(Math.abs((await clearance()) - 12)).toBeLessThanOrEqual(1)
  })
})

test.describe('Rail keys and focus', () => {
  test('focus handed back by Esc does not raise a tooltip, and a key that moves on still does', async ({ page }) => {
    await fromTheTop(page)
    await accountItem(page).focus()                                     // 프로그램이 준 포커스 - 사용자가 키로 옮겨 온 것이 아니다
    await page.keyboard.press('Enter')                                  // 계정 메뉴를 연다
    await expect(page.getByRole('menu', { name: 'Account menu' })).toBeVisible()
    await page.keyboard.press('Escape')                                 // 닫으면 포커스가 트리거로 돌아온다
    await expect(page.getByRole('menu', { name: 'Account menu' })).toHaveCount(0)
    await expect(accountItem(page)).toBeFocused()
    // 돌려놓은 포커스에는 툴팁이 뜨지 않는다 - 뜬다면 기다림 없이 뜨므로 몇 프레임을 지켜본다(웹 칸이 돌아오자마자 덮개에 다시 숨는 깜빡임이 없어야 한다)
    for (let i = 0; i < 3; i += 1) await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(resolve)))
    await expect(tip(page)).toHaveCount(0)
    await page.keyboard.press('Shift+Tab')                              // 키로 옮겨 가면 바로 뜬다
    await expect(tip(page)).toHaveCount(1)
  })

  test('modifier keys never move the rail, and the arrows inside an open popover keep to the popover', async ({ page }) => {
    await page.goto('/')
    await railItem(page, 'Chat').focus()
    for (const combo of ['Shift+ArrowDown', 'Control+End', 'Alt+ArrowDown', 'Meta+Home']) {
      await page.keyboard.press(combo)
      await expect(railItem(page, 'Chat')).toBeFocused()
    }
    await openAccountMenu(page)
    const insideMenu = () => page.evaluate(() => {
      const at = document.activeElement
      return !!at && !!at.closest('[role="menu"]') && !at.hasAttribute('data-rail-item')
    })
    await expect.poll(insideMenu).toBe(true)                            // 계정 메뉴는 열릴 때 첫 줄에 포커스가 간다
    await page.keyboard.press('ArrowDown')
    expect(await insideMenu()).toBe(true)                               // 레일의 이동이 아니라 팝오버 안의 이동이다
    await page.keyboard.press('End')
    expect(await insideMenu()).toBe(true)
  })

  test('a focused status item that disappears hands the focus to the item now in its place, or the one above at the end, and focus that left the rail is not chased', async ({ page }) => {
    await openQuiet(page)
    await plugFooter(page, 2)
    const active = () => page.evaluate(() => document.activeElement && document.activeElement.getAttribute('aria-label'))
    const plug = (name) => page.getByRole('button', { name, exact: true })
    await plug('plug 0').focus()
    await plug('plug 0').evaluate((el) => el.remove())
    await expect.poll(active).toBe('plug 1')                            // 같은 순번에 들어선 항목이 받는다
    // 끝의 항목이 사라지면 바로 위 항목으로
    await page.evaluate((cls) => {
      const b = document.createElement('button')
      b.setAttribute('data-rail-item', ''); b.setAttribute('aria-label', 'plug last'); b.className = cls
      document.querySelector('[data-testid="sidebar-footer"]').appendChild(b)
    }, PLUG)
    await plug('plug last').focus()
    const above = await items(page).evaluateAll((els) => els[els.length - 2].getAttribute('aria-label'))
    await plug('plug last').evaluate((el) => el.remove())
    await expect.poll(active).toBe(above)
    // 레일을 떠난 포커스는 따라가지 않는다 - 레일 밖에 심은 단추로 옮겨 둔다(옛 대상은 Nabla 의 입력칸(D654) · Chat 띠의 `New tab`(D660 에서 걷었다))
    await page.evaluate(() => {
      const b = document.createElement('button')
      b.setAttribute('aria-label', 'outside plug'); b.style.cssText = 'position:fixed;right:8px;bottom:8px;width:24px;height:24px'
      document.body.appendChild(b)
    })
    const outside = page.getByRole('button', { name: 'outside plug', exact: true })
    await expect(outside).toBeVisible()
    await outside.focus()
    await expect(outside).toBeFocused()
    await plug('plug 1').evaluate((el) => el.remove())
    await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))))
    await expect(outside).toBeFocused()
  })
})

// ── 아무도 로그인하지 않았을 때(D710) ─────────────────────────────────────────────────────────────────────────────────────────────────────
// 얼굴 원이 없다(옛 사람 모양 아이콘의 자리). 계정 메뉴의 줄이 닿던 곳은 모두 다른 길이 있다 - Runs · Usage 는 ⌘K, Settings 는 톱니,
// 로그인(Nabla Account)과 이 브라우저에서 나가기는 Settings › Account 다. 고리 · 톱니는 유리 판 없이 레일 면에 바로 선다(D712)
test.describe('Rail when nobody is signed in', () => {
  test('there is no account face: the footer ends with the Settings gear, End lands on it, and every account menu row has another way in', async ({ page }) => {
    const errors = watchErrors(page)
    await signedOut(page)
    await page.goto('/')
    await expect(railItem(page, /^Subscription usage/)).toBeVisible()
    await expect(accountItem(page)).toHaveCount(0)
    await expect(rail(page).getByTestId('avatar')).toHaveCount(0)                    // 사람 모양 아이콘의 원도 없다
    const footer = await page.getByTestId('sidebar-footer').locator('[data-rail-item]').evaluateAll((els) => els.map((el) => el.getAttribute('data-testid')))
    expect(footer.slice(-2)).toEqual(['sidebar-usage-trigger', 'rail-settings'])
    // 판 없음(D712) - 고리와 톱니는 유리 단추가 아니라 쉴 때 원판 · 테 · 그림자 없이 투명한 칸이다
    await page.mouse.move(640, 400)
    for (const id of ['sidebar-usage-trigger', 'rail-settings']) {
      await expect(page.getByTestId(id)).not.toHaveClass(/\brail-glass-btn\b/)
      const look = await page.getByTestId(id).evaluate((el) => {
        const s = getComputedStyle(el)
        return { plate: getComputedStyle(el, '::before').content, box: s.backgroundColor, shadow: s.boxShadow, border: s.borderTopWidth }
      })
      expect(look, id).toEqual({ plate: 'none', box: 'rgba(0, 0, 0, 0)', shadow: 'none', border: '0px' })
    }
    await expect(page.getByTestId('usage-ring').locator('text')).toHaveCount(0)      // 고리 가운데는 비어 있다(D712)
    await railItem(page, 'Chat').focus()
    await page.keyboard.press('End')
    await expect(railItem(page, 'Settings')).toBeFocused()                          // 키 이동의 끝은 톱니다
    // 메뉴의 보조 탭 둘은 ⌘K 의 Go to 로 연다(옛 Menu 의 줄과 같은 화면 - Benchmarks 는 D746 에서 앱 화면에서 걷었다)
    for (const [label, id, landing] of [
      ['Runs', 'runs', page.locator('[aria-label="Runs views"]')],
      ['Usage', 'stats', page.getByRole('heading', { name: 'Usage', exact: true })],
    ]) {
      await pickTab(page, label, id)
      await expect(landing).toBeVisible()
    }
    // Settings 는 톱니가 열고, 로그인 · 이 브라우저에서 나가기는 그 안의 Account 절이다
    await railItem(page, 'Settings').click()
    const settings = page.getByTestId('settings')
    await expect(settings).toBeVisible()
    await settings.getByTestId('settings-nav-account').click()
    await expect(settings.getByTestId('settings-nabla-account-sign-in')).toBeVisible()
    await expect(settings.getByRole('button', { name: 'Sign out of this browser', exact: true })).toBeVisible()
    expect(errors).toEqual([])
  })

  test('the face appears once the owner signs in to the Nabla Account, and the footer grows by that one item', async ({ page }) => {
    await signedOut(page)
    const linked = { linked: false }
    await page.unroute('**/api/connect/status')
    await page.route('**/api/connect/status', (route) => route.fulfill({
      json: linked.linked ? { signed_in: true, account: { user_id: 'u1', email: 'owner@example.com', tier: 'pro' } } : { signed_in: false, account: null },
    }))
    await page.goto('/')
    await expect(railItem(page, 'Settings')).toBeVisible()
    await expect(accountItem(page)).toHaveCount(0)
    linked.linked = true
    await page.evaluate(() => window.dispatchEvent(new Event('nabla:connect-auth-changed')))      // 로그인 알림 - 다른 자리가 다시 읽는다(lib/connectAccount.js)
    await expect(accountItem(page)).toBeVisible()
    await expect(accountItem(page).getByTestId('avatar')).toHaveAttribute('data-initials', 'O')   // 그 계정의 메일이 머리글자를 세운다
    await expect(accountItem(page)).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)')
    await expect(accountItem(page)).toHaveCSS('box-shadow', 'none')
    expect(await accountItem(page).evaluate((el) => getComputedStyle(el, '::before').content)).toBe('none')
    expect(await page.content()).not.toContain('owner@example.com')                              // 메일은 레일에 글로 서지 않는다(D703)
  })
})
