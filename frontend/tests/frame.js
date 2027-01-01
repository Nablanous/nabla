// 앱 틀(app-frame AF2) 손잡이 - 스펙이 레일 항목 · 레일 팝오버 · "로스터가 읽혔다" · Inbox 와 Tasks 를 여는 길(D660 - 레일에 없다) 한 곳.
// 스펙 파일이 아니다(testMatch 는 *.spec.js 만 본다).
//
// 사이드바(224px, 이름 글자가 든 줄)는 이름 없는 48px 아이콘 레일이 됐다. 항목의 이름은 `aria-label`(= 탭 라벨 · 항목 이름)이라
// `locator('aside').getByRole('button', { name, exact: true })` 가 그대로 맞는다 - 이 파일은 그 한 줄과, 팝오버를 여는 항목 · 가짜 셸 브리지를 모은다.
import { expect } from '@playwright/test'
import { backToHub } from './agentHub.js'

/** 레일(`<aside>` 안의 `<nav aria-label="Main">` 과 아래 묶음). 다른 화면이 `aside` 를 더해도 섞이지 않게 주 탭 nav 를 든 것으로 좁힌다. */
export const rail = (page) => page.locator('aside').filter({ has: page.locator('nav[aria-label="Main"]') })

/** 레일의 항목. `name` 은 문자열(정확히 일치)이나 정규식이다. */
export const railItem = (page, name) => rail(page).getByRole('button', typeof name === 'string' ? { name, exact: true } : { name })

/** 레일의 주 탭 이름들(화면 순서, 위에서 아래) - 이름은 글자가 아니라 `aria-label` 이다. 주 탭은 nav 에도 아래 묶음에도 선다(D669 - Workspace 는 계정 얼굴 바로 위)
 *  그래서 자리가 아니라 RailItem 의 `data-rail-tab` 표지로 모은다. */
export const railTabNames = (page) => rail(page).locator('[data-rail-tab]').evaluateAll((els) => els.map((el) => el.getAttribute('aria-label')))

/** 팝오버를 여는 레일 항목을 눌러 그 팝오버가 보일 때까지 기다리고, 팝오버 루트를 돌려준다(항목의 `aria-controls` 가 가리키는 요소). */
export async function openRailPopover(page, name) {
  const item = railItem(page, name)
  await item.click()
  await expect(item).toHaveAttribute('aria-expanded', 'true')
  const id = await item.getAttribute('aria-controls')
  expect(id, `rail item ${String(name)} has no aria-controls while open`).toBeTruthy()
  const popover = page.locator(`[id="${id}"]`)
  await expect(popover).toBeVisible()
  return popover
}

/**
 * ⌘K 팔레트의 Go to 로 탭 하나를 고른다(`tab:<id>` - id 가 라벨의 소문자가 아니면 준다, 예: Routines 는 `automations`). 키는 앱이 선 뒤에 받으므로 레일이 보일 때까지
 * 기다리고, 초점이 Chat 의 런타임 안이면 ⌘K 가 런타임의 것이므로 초점을 거둔 뒤 누른다. 팔레트가 닫힐 때까지 기다린다.
 */
export async function pickTab(page, label, id = label.toLowerCase()) {
  await expect(rail(page)).toBeVisible({ timeout: 20_000 })
  await page.evaluate(() => { if (document.activeElement && document.activeElement !== document.body) document.activeElement.blur() })
  const palette = page.getByTestId('palette')
  await expect(async () => {
    if (!(await palette.isVisible())) await page.keyboard.press('ControlOrMeta+k')
    await expect(palette).toBeVisible({ timeout: 1000 })
  }).toPass({ timeout: 15_000 })
  await page.getByTestId('palette-input').fill(label)
  await palette.locator(`[data-testid="palette-item"][data-item-id="tab:${id}"]`).first().click()
  await expect(palette).toHaveCount(0)
}

/**
 * Inbox 를 연다 - 레일에 없다(D660 6). 팔레트로 고르고, Chat 의 런타임이 서지 않은 판(격리 미리보기 · 준비 안내)의 전체 화면 Inbox 가 설 때까지 기다린다.
 * 런타임이 섰으면 같은 고르기가 Chat 을 열고 런타임에 그 보기를 청한다 - 그 판은 engineFixture.js 의 `engineViewsReady` · `engineSurface` 로 잰다.
 */
export async function openInbox(page) {
  await pickTab(page, 'Inbox')
  await expect(page.getByTestId('inbox-tab')).toBeVisible({ timeout: 15_000 })   // 처음이면 화면 모듈을 읽는다
}

/** Inbox 의 `Needs you` 줄(D900) - `kind` 는 요청의 종류(lib/needsYou.js 의 `NEEDS` 와 확장이 더한 것)다. 없으면 모두다 */
export const needRows = (page, kind = '') => page.locator(`[data-testid="need-row"]${kind && `[data-kind="${kind}"]`}`)

/** 그 요청의 줄(`종류:id`)과, 그 줄을 골라 카드를 세우는 일 - 오른쪽에는 고른 요청의 카드 하나만 선다 */
export const needRow = (page, key) => page.locator(`[data-testid="need-row"][data-key="${key}"]`)
export const openNeed = (page, key) => needRow(page, key).click({ timeout: 20_000 })
/** 목록 맨 아래의 줄(`budgets` · `changes`) - 답할 것이 아니라 볼 것이다 */
export const quietRow = (page, key) => page.locator(`[data-testid="inbox-quiet-row"][data-key="${key}"]`)

/** Studio 의 Skills 보기를 연다(D698 - 옛 Repository 탭은 주인의 레일에 없다). 팔레트의 Go to › Skills 로 고르고 그 보기(`repository-tab`)가 설 때까지 기다려 돌려준다.
 *  멤버의 앱은 레일의 Skills 항목이 같은 보기를 연다 - 그 판은 `railItem(page, 'Skills')` 를 누른다 */
export async function openSkills(page) {
  await pickTab(page, 'Skills', 'skills')
  const view = page.getByTestId('repository-tab')
  await expect(view).toBeVisible({ timeout: 15_000 })
  return view
}

/** Tasks 를 연다 - `openInbox` 와 같다(레일에 없다, 전체 화면 Tasks 가 설 때까지 기다린다) */
export async function openTasks(page) {
  await pickTab(page, 'Tasks')
  await expect(page.getByTestId('tasks-tab')).toBeVisible({ timeout: 15_000 })
}

/**
 * 런타임 사이드바의 Inbox 줄이 읽을 수(D660 6 - 옛 레일 Inbox 의 알약과 같은 값, 호스트 `badges` 의 `inbox.count` 로 자르기 전) - 엔진이 없는 미리보기의 물러남 길이다.
 * 레일에 그 수가 더는 보이지 않아(엔진의 줄이 보인다) 셸에는 사람이 보는 자리가 없으므로, 앱이 읽은 같은 모듈(features/engine-chat/chatViews.js)의 값을 읽는다.
 * ⚠️ Vite 개발 서버에서만 된다(빌드된 앱에는 `/src/` 가 없다). 그 모듈이 HMR 로 다시 읽혔으면(`?t=`) 이 import 는 앱이 쓰지 않는 옛 사본을 읽어 0 이다 - 개발 서버를
 * 다시 띄운다. 런타임 가짜(engineFixture.js)를 건 스펙은 이것 대신 호스트가 런타임에 주는 `badges` 를 잰다(inbox-engine-requests.spec.js 의 `engineCount`) - 런타임이 정말 읽는 값이다.
 * 그 값을 자르는 길 자체는 engine-chat.spec.js 와 test_engine_chat_logic.py(`viewsBadges`)가 잰다.
 */
export const inboxCount = (page) => page.evaluate(async () => (await import('/src/features/engine-chat/chatViews.js')).viewCountsNow().inbox)

/** 읽지 않은 소식이 있는가 - `inboxCount` 와 같은 자리의 값이다. 수에는 들지 않고 런타임 사이드바의 Inbox 줄을 굵게 한다(D900) */
export const inboxUnread = (page) => page.evaluate(async () => (await import('/src/features/engine-chat/chatViews.js')).viewCountsNow().unread)

/** 레일의 Chat 항목에 서는 수의 표지(D900) - 사람의 답을 기다리는 것의 수다. Chat 의 사이드바가 보이면 그 Inbox 줄이 대신 세므로 없다 */
export const waitingMark = (page) => railItem(page, 'Chat').getByTestId('tab-badge')

/** 그 수가 `count` 가 될 때까지 기다린다 - 0 이면 표지가 없다. 활동 읽기(3초) 하나를 넘겨 기다린다 */
export const expectWaiting = (page, count) => (count
  ? expect(waitingMark(page)).toHaveAttribute('data-count', String(count), { timeout: 9000 })
  : expect(waitingMark(page)).toHaveCount(0, { timeout: 9000 }))

/** 레일 왼쪽 아래의 계정 항목(얼굴 하나, 접근 이름 `Account`). 옛 Menu · Settings 톱니의 길이 다 이리 모였다(D576). */
export const accountItem = (page) => railItem(page, 'Account')

/** 계정 메뉴를 열어 팝오버(`account-menu`)를 돌려준다. 그 안의 `role="menuitem"` 줄(Runs · Usage · Settings · Sign out …)을 누르면 옛 Menu 와 같은 곳으로 간다.
 *  얼굴은 누가 로그인했을 때만 선다(D710) - 이 길을 쓰는 시험은 `page.goto` 앞에 `signedIn(page)` 를 부른다. */
export const openAccountMenu = (page) => openRailPopover(page, 'Account')

/** 시험이 "로그인했다" 고 두는 사람(D710) - 이름은 서버가 이름을 모를 때 주는 `Owner` 다(메뉴 머리의 글이 예전과 같다).
 *  모든 `/api` 요청에 가짜로 답하는 스펙(입구 상태 `/api/auth/status` 도 제가 짓는다)은 `signedIn` 대신 그 상태에 이것을 `person` 으로 싣는다. */
export const SIGNED_IN_PERSON = Object.freeze({ id: 'usr_owner', name: 'Owner', access_role: 'owner' })

/** 시험의 기본 판(토큰으로 연 세션 - 상태에 `person` 이 없다)은 "아무도 로그인하지 않았다"라 레일에 계정 얼굴이 없다(D710).
 *  얼굴과 그 메뉴를 쓰는 시험은 입구의 상태에 주인(`person`)을 얹는다 - 서버의 나머지 답은 그대로다. 앱의 문은 첫 읽기의 값을 지니므로 `page.goto` 앞에 부른다.
 *  ⚠️ 나중에 건 route 가 먼저 받는다 - `/api/auth/status` 를 `route.continue()` 로 서버에 바로 보내는 처리기를 이 뒤에 걸면 이 얹기를 건너뛴다(그런 처리기는 `route.fallback()` 을 쓴다).
 *  Settings · Runs · Usage 로 가는 것뿐이면 로그인하지 않는다 - 톱니(`openSettingsSection`)와 팔레트(`pickTab`)는 아무도 로그인하지 않은 판에도 있다.
 *  로그인 전으로 온 이 PC 의 상태(원격도 사람 여럿 모드도 아니다)에도 사람을 얹는다 - 스위트가 함께 쓰는 세션(전역 준비의 로그인)은 긴 실행의 중간에 서버의 세션 상한
 *  (`backend/api_auth.py` 의 `MAX_SESSIONS`)에 밀려 사라질 수 있고, 그러면 입구는 이 PC 의 자동 로그인(bootstrap)으로 새 세션을 연 뒤 앞서 읽은 상태를 이어 쓴다
 *  (AccessGate 의 `readAccess`). 사람이 그 상태에 없으면 얼굴이 서지 않아 뒤에 도는 시험만 깨진다. */
export async function signedIn(page, person = SIGNED_IN_PERSON) {
  await page.route('**/api/auth/status', async (route) => {
    const response = await route.fetch()
    const body = await response.json()
    const thisPc = !body.remote && !body.team
    await route.fulfill({ response, json: body.authenticated || thisPc ? { ...body, person } : body })
  })
}

// 로스터 읽기 묶음(`liveData.js` 의 `refreshRegistry` 가 셋을 한꺼번에 보내고, 셋이 다 와야 저장소가 선다). 앞의 둘은 반드시 있어야 하고 셋째(`profiles`)는 보이면 그것도 기다린다.
const ROSTER_READS = [/^\/api\/registry\/roster$/, /^\/api\/registry\/models$/]
const ROSTER_READ_EXTRA = /^\/api\/registry\/profiles$/
const rosterSeen = new WeakMap()      // page -> 로스터 읽기가 끝난 것을 본 문서의 timeOrigin (expectRosterLoaded)

/** 이 창의 문서를 여는 요청인가 - 목록은 부른 차례라 이것보다 앞의 읽기는 앞 문서의 것이다. 새로고침이 끊은 읽기는 시작한 때도 끝도 알려 주지 않는다. */
function opensDocument(page, request) {
  try { return request.isNavigationRequest() && request.frame() === page.mainFrame() } catch { return false }
}

/** 요청 하나를 따라간다 - 응답이 본문까지 끝나면 `done` 이다. 응답 없이 실패한 요청도 끝난 것이다(로스터가 없으면 뒤따르는 단언이 그것을 말한다). */
function followRead(path, request) {
  const read = { path, done: false }
  const end = () => { read.done = true }
  request.response().then((response) => response?.finished()).then(end, end)
  return read
}

/**
 * 앱이 로스터(와 모델 목록)를 읽어 상태에 반영할 때까지 기다린다 - 옛 사이드바 `Agents` 의 칩(`.chip` 이 `0` 이 아님)을 대신하는 기다림이다.
 * 읽기 셋의 응답이 본문까지 끝나고 앱이 그린 두 프레임 뒤다. `page.goto` 바로 뒤에 부른다(`goto` 가 돌아온 때는 첫 칠의 효과가 아직 읽기를 시작하기 전이라 목록에 아무것도 없을 수 있다 - 나타날 때까지 기다린다).
 * 왜 Performance API 가 아닌가: 개발 서버는 모듈을 하나씩 보내 리소스 타이밍 버퍼(기본 250)가 앱이 뜨기도 전에 차고, 그 뒤의 `/api` 응답은 기록되지 않는다(2026-10-24 실측: 버퍼 250개에 `/api` 0개).
 * 그래서 Playwright 가 직접 아는 요청 목록(`page.requests()` - 가짜 route 로 답한 요청도 든다)을 본다. 목록은 가장 최근 100개라 첫 부름은 `goto` 바로 뒤여야 한다 -
 * 한 문서에서 한 번 끝난 것을 본 뒤에는 그 문서(`performance.timeOrigin`)를 기억해, 한 시험 안의 다음 부름은 목록을 다시 보지 않고 두 프레임만 기다린다(그 사이 요청이 100개를
 * 넘어도 된다). 새로고침은 새 문서라 다시 기다린다 - 앞 문서의 읽기는 목록에 남을 수 있어(요청이 100개를 안 넘은 새로고침) 이 문서가 열린 뒤에 시작한 읽기만 센다.
 * ⚠️ agent-meter 의 확인들은 이것으로 바꾸지 않는다 - 그 스펙들은 활동(`/api/runs/active`)을 읽는다(PRD §13.4 끝난 조건 3).
 */
export async function expectRosterLoaded(page, { timeout = 30_000 } = {}) {
  const doc = await page.evaluate(() => performance.timeOrigin)
  if (rosterSeen.get(page) !== doc) {
    const reads = new Map()       // 본 읽기는 쥐고 따라간다 - 쉬는 틈에 미리 읽는 화면의 코드(D927)가 최근 100개의 목록에서 곧 밀어낸다
    await expect.poll(async () => {
      const recent = await page.requests()
      for (const request of recent.slice(recent.findLastIndex((one) => opensDocument(page, one)) + 1)) {
        if (reads.has(request)) continue
        let path
        try { path = new URL(request.url()).pathname } catch { continue }
        if ([...ROSTER_READS, ROSTER_READ_EXTRA].some((re) => re.test(path))) reads.set(request, followRead(path, request))
      }
      const all = [...reads.values()]
      return ROSTER_READS.every((re) => all.some((read) => re.test(read.path))) && all.every((read) => read.done)
    }, { timeout, intervals: [50, 100, 250], message: 'the app never finished reading the roster and the model list' }).toBe(true)
    rosterSeen.set(page, doc)
  }
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))))
}

/** 가짜 셸 브리지의 부른 이름과 인자(`[이름, ...인자]`)를 이름으로 걸러 돌려준다. */
export const shellCalls = (page, method) => page.evaluate((name) => window.__browser.calls.filter(([op]) => op === name), method)

/**
 * 가짜 데스크톱 셸 브리지(`window.nabla.desktop.browser`) - chat-browser-tabs.spec.js 의 `fakeBrowser` 와 같은 꼴이다(그 스펙 파일은 고치지 않는다).
 * 부른 이름과 인자를 `window.__browser.calls` 에 `[이름, ...인자]` 로 적는다. `overlay(true|false)` 와 `views(rows)` 가 레일 툴팁의 덮개 확인이 읽는 호출이다.
 * `rows` 는 처음에 열려 있는 웹 칸들(`row()` 로 만든다). `page.goto` 앞에 부른다.
 */
export async function fakeShell(page, rows = []) {
  await page.addInitScript((start) => {
    const listeners = new Set()
    const focusListeners = new Set()
    const revealListeners = new Set()
    let sequence = 0
    const browser = window.__browser = {
      calls: [], state: { tabs: start, focused: null, prompts: [], dialogs: [], downloads: [], settings: { restoreTabs: true } }, refuseClose: false,
      push(next) { this.state = { ...this.state, ...next }; for (const fn of listeners) fn(this.state) },
      patch(id, over) { this.push({ tabs: this.state.tabs.map((webTab) => webTab.id === id ? { ...webTab, ...over } : webTab) }) },
      focusAddress(id = null) { for (const fn of focusListeners) fn(id) },
      reveal(id, url, opener = null) {
        this.push({ tabs: [...this.state.tabs, { id, url, title: '', state: 'restored', loading: false, canGoBack: false, canGoForward: false,
          secure: true, blocked: null, error: null, notice: null, opener }] })
        for (const fn of revealListeners) fn(id)
      },
      // 마지막 views 에 든 칸 id 들(보이는 웹 칸)
      shown() { const last = this.calls.filter(([op]) => op === 'views').at(-1); return last ? last[1].map((r) => r.id) : null },
    }
    const action = (name, fn) => async (...args) => { browser.calls.push([name, ...args]); return fn?.(...args) || { ok: true } }
    window.nabla = { desktop: { browser: {
      list: action('list', () => browser.state),
      onState: (fn) => { listeners.add(fn); return () => listeners.delete(fn) },
      onFocusAddress: (fn) => { focusListeners.add(fn); return () => focusListeners.delete(fn) },
      onReveal: (fn) => { revealListeners.add(fn); return () => revealListeners.delete(fn) },
      create: action('create', () => {
        const id = `bt_${String(++sequence).padStart(16, '0')}`
        setTimeout(() => browser.push({ tabs: [...browser.state.tabs, { id, url: '', title: '', state: 'empty', opener: null }] }), 0)
        return { id }
      }),
      views: action('views'),
      navigate: action('navigate'),
      close: action('close', (id) => { browser.push({ tabs: browser.state.tabs.filter((webTab) => webTab.id !== id) }) }),
      move: action('move'),
      back: action('back'), forward: action('forward'), reload: action('reload'), stop: action('stop'),
      openOutside: action('openOutside'), overlay: action('overlay'),
      permission: action('permission'), dialog: action('dialog'), download: action('download'),
      clearData: action('clearData'), settings: action('settings'),
    } } }
  }, rows)
}

/** `fakeShell` 에 줄 웹 칸 한 행. */
export const shellRow = (id, over = {}) => ({ id, url: `https://${id}.example/`, title: id, state: 'restored',
  loading: false, canGoBack: false, canGoForward: false, secure: true, blocked: null, error: null, notice: null, opener: null, ...over })

/** 엔진을 담은 층 - Chat pane 위에 겹치는 이름 붙은 구역이다(D660). */
export const chatRegion = (page) => page.getByRole('region', { name: 'Chat', exact: true })

/** Chat pane(Nabla 칸 하나만 드는 pane, 띠가 없다 - D660)의 틀. 웹 pane 은 `getByRole('group', { name: 'Browser pane' })` 꼴로 찾는다. */
export const chatPane = (page) => page.getByTestId('browser-pane').filter({ has: page.getByTestId('nabla-pane-body') })

/**
 * ⌘K 의 `New browser tab`(D660) - Chat pane 에는 띠(`+`)가 없어 Chat 옆의 웹 칸은 팔레트로 연다. 키는 앱이 받아야 하므로 Chat 의 런타임에 든 초점은
 * 먼저 거둔다(`leaveRuntimeFocus`). 팔레트가 닫힐 때까지 기다린다 - 새 칸은 셸을 다녀온 뒤 선다.
 */
export async function openWebTabFromPalette(page) {
  // 레일이 서 있으면 App 이 ⌘K 리스너를 건 뒤다(같은 첫 커밋의 효과) - 그 전에 누른 키는 사라지고, 다시 누르면 팔레트를 닫는 토글이라 되풀이하지 않는다
  await expect(page.locator('nav[aria-label="Main"]')).toBeVisible()
  await leaveRuntimeFocus(page)
  await page.keyboard.press('Control+k')
  const palette = page.getByTestId('palette')
  await expect(palette).toBeVisible()
  await page.getByTestId('palette-input').fill('New browser tab')
  await palette.getByTestId('palette-item').filter({ hasText: 'New browser tab' }).first().click()
  await expect(palette).toHaveCount(0)
}

/**
 * 초점이 Chat 의 런타임 화면(또는 그 화면이 연 떠 있는 층) 안이면 거둔다 - 그 안의 ⌘K 는 런타임의 팔레트를 연다(D685 M3, features/chat/runtimeHost.js 의
 * `insideRuntime`). 앱의 팔레트를 키로 여는 스펙이 누르기 전에 부른다.
 */
export const leaveRuntimeFocus = (page) => page.evaluate(() => {
  if (document.activeElement?.closest?.('[data-nabla-runtime], [data-base-ui-portal]')) document.activeElement.blur()
})

/**
 * 같은 격리 인스턴스의 다른 스펙(봇 대화 스펙)이 남긴 봇 대화를 이 페이지에서 감춘다 - Inbox 의 `Needs you` 와 레일의 수(D654 - 시작 승인을
 * 기다리는 봇 대화도 센다)가 그 스펙의 상태에 흔들리지 않게. 세션 상태(WP22)는 빈 꼴, 대화 목록은 빈 목록으로 답한다. 봇 대화를 재는 스펙은 부르지 않는다.
 */
export async function quietBotChats(page) {
  await page.route((url) => url.pathname === '/api/session-state', (route) => (route.request().method() === 'GET'
    ? route.fulfill({ json: { sessions: {}, worktrees: {}, projects: {} } }) : route.fallback()))
  await page.route((url) => url.pathname === '/api/chat/sessions', (route) => (route.request().method() === 'GET'
    ? route.fulfill({ json: { sessions: [] } }) : route.fallback()))
}

/**
 * 같은 격리 인스턴스의 다른 스펙이 남긴 Inbox 의 결정 카드(하드 스톱 · 검증 기준선 · 비용 승인 · 에이전트 깨우기 · 이어받기)를 이 페이지에서 감춘다 - 앱이 30초마다
 * 이 다섯을 세어 Inbox 의 수에 넣으므로(`liveData.useWaitingDecisions`) 정확한 수를 재는 스펙이 부른다. 카드를 재는 스펙은 부르지 않거나 뒤에 제 줄을 건다.
 */
export async function quietDecisions(page) {
  const none = {
    '/api/spend/approvals': { approvals: [], daily: null, policy: null },
    '/api/hard-stop-approvals': [],
    '/api/verification-baseline-approvals': [],
    '/api/pa-wake': { connections: [], alerts: [], events: [], warning: null },
    '/api/handoffs/silence': { alerts: [], threshold_seconds: 900, enabled: true },
    '/api/handoffs': { handoffs: [] },
    '/api/setup-requests': { requests: [] },
    '/api/engine/open-cards': { cards: [] },
  }
  await page.route((url) => Object.hasOwn(none, url.pathname), (route) => (route.request().method() === 'GET'
    ? route.fulfill({ json: none[new URL(route.request().url()).pathname] }) : route.fallback()))
}

/** Inbox 에서 사람을 기다리는 것을 모두 비운다 - 같은 인스턴스를 쓰는 다른 스펙이 남긴 것이 수에 끼지 않게 한다. 시험이 세려는 것은 이 뒤에 건다(나중 것이 먼저 답한다) */
export async function quietInbox(page) {
  await quietBotChats(page)
  await quietDecisions(page)
  const none = {
    '/api/runs/active': { runs: [] },
    '/api/approvals': [],
    '/api/apps/requests': { requests: [] },
    '/api/agent-handoffs': { handoffs: [] },
    '/api/engine/design/plans': { plans: [] },
    '/api/engine/design/changes': { changes: [] },
  }
  await page.route((url) => Object.hasOwn(none, url.pathname), (route) => (route.request().method() === 'GET'
    ? route.fulfill({ json: none[new URL(route.request().url()).pathname] }) : route.fallback()))
  await page.route((url) => url.pathname === '/api/inbox/reports' && url.searchParams.get('state') === 'unread',
    (route) => route.fulfill({ json: { reports: [], total: 0 } }))
  await page.route((url) => url.pathname === '/api/tasks' && url.searchParams.get('status') === 'requested',
    (route) => route.fulfill({ json: { tasks: [], total: 0, run_requests: 0 } }))
}

/** Settings 칸(D670 - 레일 옆 본문 자리를 덮는 칸, `data-testid="settings"`). 이름 `Settings` 의 비모달 대화상자다 */
export const settingsPane = (page) => page.getByTestId('settings')

/**
 * 레일의 Settings 톱니로 칸을 열고, `section` 을 주면 왼쪽 절 칸에서 그 절을 고른다(sections.js 의 id - `api-keys` · `agent-access` · `memory` …). 칸을 돌려준다.
 * 톱니는 로그인과 무관하게 늘 선다(D698 D7) - 계정 메뉴의 Settings 줄은 누가 로그인했을 때만 있다(D710). 그 줄로 여는 길은 account-menu.spec.js 가 잰다.
 * 절 칸은 768px 이상에서만 보인다 - 좁은 창의 스펙은 `settings-section-select` 를 쓴다.
 */
export async function openSettingsSection(page, section = null) {
  await railItem(page, 'Settings').click()
  const pane = settingsPane(page)
  await expect(pane).toBeVisible()
  if (section) {
    await pane.getByTestId(`settings-nav-${section}`).click()
    await expect(pane).toHaveAttribute('data-section', section)
  }
  return pane
}

/** Agent Hub › Connect agents(D670 - 옛 Settings 의 Connections · Agents · Usage accounts · Design assistant)를 열어 그 화면을 돌려준다 */
export async function openConnectAgents(page) {
  await railItem(page, 'Agent Hub').click()
  await backToHub(page)                                 // Providers 는 홈의 머리 단추다(D708) - 연 보기가 있으면 홈으로 먼저 간다
  await page.getByTestId('agent-hub-connect-open').click()
  const setup = page.getByTestId('agent-hub-setup')
  await expect(setup).toBeVisible()
  return setup
}

/**
 * Providers 의 두 칸(D760)에서 항목 하나를 고르고 그 상세 칸을 돌려준다 - 이어진 것은 왼쪽 목록의 줄, 아직 잇지 않은 것은 `Add provider` 의 타일이다(D769 - 스위치와 할 일은 상세의 머리에 있다).
 * `id` 는 `sub-claude` · `key-OPENAI_API_KEY` · `bot-muse` · `caller-<id>` · `other-agent-<id>` · `other-engine-<instance>` · `local` 이다.
 * 타일을 고르면 그 첫 단계(설치 카드 · 키 칸)가 곧바로 열린다. 넓은 창(900px 이상)에서 쓴다 - 좁은 창은 한 칸씩이라 목록이 숨어 있을 수 있다.
 */
export async function pickProvider(setup, id) {
  const row = setup.getByTestId(`connect-pick-${id}`)
  const tile = setup.getByTestId(`connect-tile-${id}`)
  const add = setup.getByTestId('connect-add')                    // 목록에 설 것을 모두 읽은 뒤에 선다
  await expect(row.or(add).first()).toBeVisible({ timeout: 15_000 })
  if (!(await row.count())) {
    await add.click()
    await expect(row.or(tile)).toBeVisible()
  }
  await (await row.count() ? row.locator('[data-list-row-trigger]') : tile).click()
  return setup.getByTestId('connect-detail')
}

/** Providers 의 계정 목록(D884)에서 계정 하나의 ⋯ 을 연다 - 로그인 · 이름 바꾸기 · Chat settings · 에이전트 상세 · 떼기가 그 안에 있다. `id` 는 에이전트 id 다. 열린 메뉴를 돌려준다 */
export async function openAccountActions(setup, id) {
  await setup.getByTestId(`connect-account-${id}`).getByRole('button', { name: /^More actions for / }).click()
  const menu = setup.page().getByRole('menu')
  await expect(menu).toBeVisible()
  return menu
}

/** Providers 의 계정 목록 끝에 선 Add account 옆의 ⋯ 에서 이름 · 폴더를 고르는 폼을 연다(D884) - Add account 는 묻지 않고 곧바로 들인다. `sub` 는 구독 줄의 id 다. 그 폼을 돌려준다 */
export async function openAccountForm(setup, sub) {
  await setup.getByTestId(`connect-sub-${sub}-accounts`).getByRole('button', { name: /^More ways to add / }).click()
  await setup.page().getByRole('menuitem', { name: 'Add account with a custom folder…' }).click()
  const form = setup.getByTestId(`connect-sub-${sub}-account-form`)
  await expect(form).toBeVisible()
  return form
}

/**
 * Providers 의 Advanced 칸(D769 - 왼쪽 목록 아래의 줄이다)을 열어 돌려준다. 이 PC 에 깔린 도구 · 계정 등록 · 사용량 계정이 여기 선다. 처음 열 때 서고,
 * 그 뒤에는 다른 것을 보는 동안에도 숨은 채 남는다(쓰던 폼이 남는다). 같은 상세 칸을 쓰므로 공급자의 상세와 함께 보이지 않는다.
 */
export async function openConnectAdvanced(setup) {
  await setup.getByTestId('agent-hub-advanced').click()
  const pane = setup.getByTestId('connect-advanced')
  await expect(pane).toBeVisible()
  return pane
}

/** Advanced 를 떠나 `Add provider` 를 본다 - Advanced 의 내용은 숨은 채 남는다 */
export async function leaveConnectAdvanced(setup) {
  await setup.getByTestId('connect-add').click()
  await expect(setup.getByTestId('connect-advanced')).toBeHidden()
}
