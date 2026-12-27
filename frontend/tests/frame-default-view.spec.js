// app-frame AF2(PRD §5) - 앱은 늘 Chat 으로 열린다. 마지막으로 보던 보기를 살리지 않는다는 규칙과 레일 Chat 항목의 다시 누름을 잠근다.
// Chat pane(home pane)은 Nabla 칸 하나만 들고 띠가 없다(D660 1) - 고른 칸 대신 엔진을 담은 구역 `Chat` 과 pane 의 초점(웹 pane 의 띠 위 막대)으로 잰다.
//   1. 빈 저장소로 열면 레일의 Chat 이 aria-current="page" 이고, Chat 구역(엔진 칸)이 보이며 Chat pane 에는 띠 · `Chat tabs` · Nabla 칸이 없다(D654 - Nabla 의 입력창은 없다).
//   2. 다른 보기(Inbox - 레일에 없어 팔레트로 연다, D660)를 연 채 새로고침하면 Chat 으로 돌아온다. 보기는 주소에 담기지 않는다(라우터가 없다).
//   3. 지난번에 home pane 에 웹 칸이 함께 있던 옛 배치를 저장소에 심고 열어도 Chat pane 은 Nabla 칸 하나만 들고, 그 웹 칸은 Chat 옆 pane 의 끝에 고르지 않은 채로
//      옮겨진다(D660 1 - 다른 pane 의 고른 칸은 그대로).
//   4. 이미 Chat 인데 웹 pane 이 초점일 때 레일의 Chat 을 누르면 Chat pane 이 초점이 된다 - 엔진 칸은 다시 마운트되지 않고 웹 칸의 고름도 그대로이며,
//      이미 Chat pane 이 초점이면 아무 일도 없다.
//   5. 다른 보기에서 Chat 으로 돌아올 때는 마지막 상태(웹 pane 의 초점)가 살아 있다 - Chat pane 에 초점을 주는 것은 Chat 에서 Chat 을 다시 누를 때뿐이다.
// `/api` 는 가짜로 답하지 않는다 - 격리 mock 인스턴스의 백엔드를 그대로 쓴다. 데스크톱 셸의 웹 칸 브리지만 `fakeShell` 로 흉내 낸다
// (웹 칸이 든 배치는 데스크톱에서만 저장소에 남고, 웹 칸을 고를 수 있는 것도 칸이 있을 때뿐이다).
import { test, expect } from '@playwright/test'
import { chatPane, chatRegion, fakeShell, openInbox, railItem, shellCalls, shellRow } from './frame.js'

// 웹 칸 id 는 `bt_` + 16진 16자다(paneLayout 의 WEB_TAB_ID)
const tid = (n) => `bt_${n.toString(16).padStart(16, '0')}`
const ALPHA = tid(0xa1)
const BETA = tid(0xa2)

// 웹 칸의 탭 줄은 Chat 옆 웹 pane 의 띠에만 선다(D660) - 첫 웹 pane 의 줄 이름이 `Browser tabs` 다
const browserTabs = (page) => page.getByRole('tablist', { name: 'Browser tabs', exact: true })
const webTab = (page, name) => browserTabs(page).getByRole('tab', { name, exact: true })
// 초점 막대 - 웹 pane 이 초점일 때 그 띠 위에만 겹친다. Chat pane 에는 띠가 없어 Chat pane 이 초점이면 막대가 없다
const focusBar = (page) => page.getByTestId('pane-focus-bar')
// Nabla 칸은 늘 엔진 칸이다(D654) - 격리 인스턴스는 엔진이 구성되지 않아 준비 안내를 보인다
const composer = (page) => page.getByTestId('runtime-chat')
// 칸이 다시 마운트되면 사라지는 표지 - React 가 다루지 않는 속성이라 같은 요소가 남아 있는 동안만 산다
const markPane = (page) => composer(page).evaluate((el) => { el.dataset.kept = '1' })
// 레일에서 고른 보기는 하나뿐이다 - 둘 이상이면 이 로케이터를 쓰는 단언이 엄격 모드로 깨진다
const currentRailItem = (page) => page.locator('aside [data-rail-tab][aria-current="page"]')
// 마지막 `views` 호출이 보인다고 알린 웹 칸 id 들
const shownTabs = async (page) => (await shellCalls(page, 'views')).at(-1)?.[1].map((entry) => entry.id) ?? null

/** Chat 이 보이고 그 pane 이 띠 없이 서 있다 - 옛 home 띠(`Chat tabs` · Nabla 칸)는 어디에도 없다 */
async function expectChatShown(page) {
  await expect(currentRailItem(page)).toHaveAttribute('aria-label', 'Chat')
  await expect(chatRegion(page)).toBeVisible()
  await expect(composer(page)).toBeVisible()
  await expect(chatPane(page).getByTestId('browser-strip')).toHaveCount(0)
  await expect(page.getByRole('tablist', { name: 'Chat tabs' })).toHaveCount(0)
  await expect(page.getByRole('tab', { name: 'Nabla', exact: true })).toHaveCount(0)
}

test('a fresh start opens on Chat: the rail marks it, the Chat region is there and its pane draws no strip', async ({ page }) => {
  await page.goto('/')
  await expectChatShown(page)
})

test('reloading while another view is open comes back to Chat, and the address never names the view', async ({ page }) => {
  await page.goto('/')
  await openInbox(page)
  expect(new URL(page.url()).pathname).toBe('/')
  await page.reload()
  await expectChatShown(page)
  expect(new URL(page.url()).pathname).toBe('/')
})

test('a saved layout that kept a web tab in the Chat pane opens with Chat alone in its pane and that tab beside it, unselected', async ({ page }) => {
  // 옛 저장본 - home pane [Nabla, Alpha] 의 고른 칸이 Alpha 였고 오른쪽 pane [Beta] 의 고른 칸은 Beta 였다. 저장된 배치가 정말 읽혔는지는 분할선(40%)으로
  // 보인다 - 읽히지 않았다면 이 시험은 빈 배치에서도 통과해 아무것도 잠그지 못한다
  const saved = { v: 1, root: { kind: 'split', id: 's_000000000001', dir: 'row', ratio: 0.4,
    first: { kind: 'pane', id: 'p_000000000001', tabs: ['nabla', ALPHA], active: ALPHA },
    second: { kind: 'pane', id: 'p_000000000002', tabs: [BETA], active: BETA } }, focused: 'p_000000000001' }
  await page.addInitScript((value) => { window.localStorage.setItem('nabla.browser.layout', JSON.stringify(value)) }, saved)
  await fakeShell(page, [shellRow(ALPHA, { title: 'Alpha' }), shellRow(BETA, { title: 'Beta' })])
  await page.goto('/')
  await expect(page.getByTestId('browser-pane')).toHaveCount(2)
  await expect(page.getByRole('separator', { name: 'Resize panes' })).toHaveAttribute('aria-valuenow', '40')
  await expectChatShown(page)
  // Alpha 는 Chat 옆 pane 의 끝으로 옮겨졌고 고르지 않은 채다 - 그 pane 의 고른 칸(Beta)은 그대로
  await expect(browserTabs(page).getByRole('tab')).toHaveText(['Beta', 'Alpha'])
  await expect(webTab(page, 'Beta')).toHaveAttribute('aria-selected', 'true')
  await expect(webTab(page, 'Alpha')).toHaveAttribute('aria-selected', 'false')
  // 보이는 웹 칸은 그 pane 의 Beta 하나다
  await expect.poll(() => shownTabs(page)).toEqual([BETA])
})

test('pressing Chat in the rail while a web pane has the focus gives the Chat pane the focus back, and pressing it again changes nothing', async ({ page }) => {
  await fakeShell(page, [shellRow(ALPHA, { title: 'Alpha' })])
  await page.goto('/')
  await expectChatShown(page)
  await markPane(page)
  await webTab(page, 'Alpha').click()
  await expect(webTab(page, 'Alpha')).toHaveAttribute('aria-selected', 'true')
  await expect(focusBar(page)).toHaveCount(1)                                     // 웹 pane 이 초점이다
  await expect(currentRailItem(page)).toHaveAttribute('aria-label', 'Chat')
  await railItem(page, 'Chat').click()
  await expect(focusBar(page)).toHaveCount(0)                                     // Chat pane 이 초점이다 - 그 pane 에는 막대가 없다
  await expect(webTab(page, 'Alpha')).toHaveAttribute('aria-selected', 'true')    // 웹 칸의 고름은 그대로 - Chat 을 가리지 않는다
  await expect(chatRegion(page)).toBeVisible()
  // 대화 층은 다시 마운트되지 않았다 - 표지가 그대로다
  await expect(composer(page)).toHaveAttribute('data-kept', '1')
  // 이미 Chat pane 이 초점이면 아무 일도 없다
  await railItem(page, 'Chat').click()
  await expect(focusBar(page)).toHaveCount(0)
  await expect(composer(page)).toHaveAttribute('data-kept', '1')
  await expect(currentRailItem(page)).toHaveAttribute('aria-label', 'Chat')
})

test('coming back from another view keeps the web pane focused; only a second press on Chat gives the Chat pane the focus', async ({ page }) => {
  await fakeShell(page, [shellRow(ALPHA, { title: 'Alpha' })])
  await page.goto('/')
  await webTab(page, 'Alpha').click()
  await expect(webTab(page, 'Alpha')).toHaveAttribute('aria-selected', 'true')
  await expect(focusBar(page)).toHaveCount(1)
  await openInbox(page)
  await railItem(page, 'Chat').click()
  await expect(currentRailItem(page)).toHaveAttribute('aria-label', 'Chat')
  await expect(webTab(page, 'Alpha')).toHaveAttribute('aria-selected', 'true')
  await expect(focusBar(page)).toHaveCount(1)                                     // 웹 pane 의 초점이 살아 있다
  await railItem(page, 'Chat').click()
  await expect(focusBar(page)).toHaveCount(0)
  await expect(webTab(page, 'Alpha')).toHaveAttribute('aria-selected', 'true')
})
