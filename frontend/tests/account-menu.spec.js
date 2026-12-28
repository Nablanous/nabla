// 계정 팝오버(D537, owner 과제 profile-rail-ux) - 다른 AI 플랫폼의 계정 메뉴 꼴: 머리(얼굴 · 이름 · 역할 · 메일) → 보조 탭(Runs · Usage) · Settings → Sign out(D576 - 옛 Menu 의 줄이 이 메뉴로 왔다. D746 - Benchmarks 줄과 Sign out 아래의 접힌 Details 는 걷었다).
// (D540 의 Organization 줄은 D674 가 걷었다 - 조직은 Workspace 한 곳에 있고, 이 PC 의 사람은 Settings › Account 에 있다.) 사람 여럿 모드의 공유 구역(서버의 호스트 · id · 판, 인원, Who's here)은 Sign out 아래 접지 않고 선다(D746). 서버 없이 `/api/*` 를 people.js 의 page.route 로 지어내고,
// Google 사진도 page.route 로 받아 밖으로 나가지 않는다.
import { test, expect as baseExpect } from '@playwright/test'
import { SERVER, json, openApp, ownerStatus, stubApi } from './people.js'
import { accountItem, openAccountMenu, railItem } from './frame.js'

const expect = baseExpect.configure({ timeout: 15_000 })
test.use({ storageState: { cookies: [], origins: [] }, extraHTTPHeaders: {}, viewport: { width: 1280, height: 860 } })

const PICTURE = 'https://lh3.googleusercontent.com/a/account-menu-test=s96-c'
// 1x1 의 파란 PNG - 사진 자리를 채운다
const PIXEL = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk4P9fDwAEhAGAGqk3sQAAAABJRU5ErkJggg==', 'base64')
const account = (page) => page.getByRole('dialog', { name: 'Account' })
const sharingOf = (menu) => menu.getByTestId('account-sharing')
const since = (minutes) => new Date(Date.now() - minutes * 60_000).toISOString()
const visitors = (n) => Array.from({ length: n }, (_, i) => ({ id: `usr_${i}`, name: i ? `Guest Number ${i}` : 'Pat Owner', access_role: i ? 'viewer' : 'owner', where: i ? 'shared' : 'this_pc', since: since(5 + i) }))

// 사람 여럿 모드에서 이 PC 로 들어온 멤버 - 상태에 `team` 이 있어 앱이 접속 표시를 읽고 올린다(한 사람 모드의 계정 세션에는 `team` 이 없다)
const MEMBER_ON_THIS_PC = { authenticated: true, via: 'account', team: { sign_in: ['google'], token: false }, server: SERVER, person: { id: 'usr_ada', name: 'Ada Lovelace', access_role: 'editor' } }
const ADA = { id: 'usr_ada', name: 'Ada Lovelace', email: 'ada@example.com', access_role: 'editor', via: 'google', remote: false, expires: '2026-11-04T00:00:00Z' }

/** 앱을 여는 데 필요한 것과 상태 응답 - `person` 을 주면 상태의 사람에 얹는다. `presence` 를 주면 접속 표시의 답을 그것으로 바꾼다. */
async function boot(page, { status = ownerStatus(), person = {}, people = visitors(2), me = null, presence = null } = {}) {
  const table = {
    'GET /api/auth/status': json({ ...status, person: { ...status.person, ...person } }),
    'GET /api/registry/roster': json([]),
    'GET /api/registry/models': json([]),
    'GET /api/platform-agents': json({ agents: [{ id: 'del', name: 'Del', available: true }] }),
    'GET /api/projects': json([]),
    'GET /api/presence': presence ?? json({ server: SERVER, people }),
  }
  if (me) table['GET /api/auth/me'] = json(me)
  const api = await stubApi(page, table)
  const pictures = []
  await page.route('https://lh3.googleusercontent.com/**', (route) => {
    pictures.push(route.request().url())
    return route.fulfill({ status: 200, contentType: 'image/png', body: PIXEL })
  })
  await openApp(page)
  return { api, pictures }
}

const openMenu = (page) => openAccountMenu(page)

// 줄의 이름 - Settings 줄 오른쪽 끝의 단축키 같은 숨은 글(aria-hidden)은 빼고 읽는다
const itemNames = (menu) => menu.getByRole('menuitem').evaluateAll((els) => els.map((el) => {
  const copy = el.cloneNode(true)
  copy.querySelectorAll('[aria-hidden="true"]').forEach((node) => node.remove())
  return copy.textContent.trim()
}))
const buttonNames = (menu) => menu.getByRole('button').evaluateAll((els) => els.map((el) => el.textContent.trim()))
// 이 PC 에서 앱을 연 멤버에게는 보조 탭(Runs · Usage)이 없다 - PC 주인의 화면이다(people-member-app.spec.js, #406 의 옵션 2)
// Getting started 줄은 첫 실행 안내와 함께 걷었다(D698 D12)
const MEMBER_ITEMS = ['Settings', 'Sign out']
const OWNER_ITEMS = ['Runs', 'Usage', 'Settings', 'Sign out']

test.describe('account menu', () => {
  test('reads like other AI platforms: the Google face, name, role and email on top, then the old Menu entries with Settings and Sign out, no Organization row, and nothing folded under Sign out', async ({ page }) => {
    const { pictures } = await boot(page, { person: { email: 'pat@example.com', picture: PICTURE } })
    const menu = await openMenu(page)
    const header = menu.getByTestId('account-header')
    await expect(header.getByTestId('avatar').locator('img')).toHaveAttribute('src', PICTURE)
    expect(await header.getByTestId('avatar').evaluate((el) => el.getBoundingClientRect().width)).toBe(28)
    await expect(header.getByTestId('account-name')).toHaveText('Pat Owner')
    await expect(header.getByTestId('account-role')).toHaveText('Owner')
    // 메일은 가린 글이다(D703) - 가린 동안에는 DOM 에 없고 눈 단추를 누르면 선다. 레일 칸의 툴팁에도 싣지 않는다
    const email = header.getByTestId('account-email')
    await expect(email).toHaveAttribute('data-shown', 'false')
    expect(await page.content()).not.toContain('pat@example.com')
    await header.getByTestId('account-email-toggle').click()
    await expect(email).toContainText('pat@example.com')
    await expect(header.getByTestId('account-email-toggle')).toHaveAttribute('aria-pressed', 'true')
    const actions = menu.getByRole('menu', { name: 'Account menu' })
    await expect(actions).toBeVisible()
    expect(await itemNames(actions)).toEqual(OWNER_ITEMS)                                  // 보조 탭 → 설정 → 안내와 로그아웃 순서다
    await expect(actions.getByRole('menuitem', { name: 'Organization' })).toHaveCount(0)   // D674 - 조직은 Workspace 에 있다
    expect(await buttonNames(menu)).toEqual([''])                                        // 고를 줄이 아닌 단추는 묶음 밖의 하나 - 머리의 눈 단추(글자 없이 이름만)다
    await expect(menu.getByRole('button', { name: 'Show email', exact: true })).toHaveCount(1)
    for (const name of OWNER_ITEMS) {
      await expect(actions.getByRole('menuitem', { name, exact: true }).locator('svg').first()).toHaveAttribute('aria-hidden', 'true')
    }
    expect(await actions.getByRole('separator').count()).toBe(1)                           // 사용 줄과 안내 줄 사이를 가른다
    // Settings 줄은 단축키를 적되 이름에는 섞지 않는다
    const settingsRow = actions.getByRole('menuitem', { name: 'Settings', exact: true })
    await expect(settingsRow.locator('kbd')).toHaveText(/^(Ctrl\+,|⌘,)$/)
    await expect(settingsRow).toHaveAttribute('aria-keyshortcuts', /^(Control|Meta)\+,$/)
    // 접힌 Details 와 그 안의 Signed in from 은 걷었다(D746) - 사람 여럿 모드의 공유 구역(서버 · 사람)은 Sign out 아래 선 하나 뒤에 접지 않고 선다
    await expect(menu.getByTestId('account-details-toggle')).toHaveCount(0)
    await expect(menu.getByTestId('account-where')).toHaveCount(0)
    await expect(menu).not.toContainText('Signed in from')
    await expect(sharingOf(menu).getByTestId('server-badge')).toBeVisible()
    const [signOutBox, sharingBox] = [await actions.getByRole('menuitem', { name: 'Sign out', exact: true }).boundingBox(), await sharingOf(menu).boundingBox()]
    expect(sharingBox.y).toBeGreaterThanOrEqual(signOutBox.y + signOutBox.height)
    expect(pictures.length).toBeGreaterThan(0)
    // 사진은 리퍼러 없이 읽는다 - 레일의 얼굴과 머리의 얼굴 모두
    for (const img of await page.locator('[data-testid="avatar"] img').all()) await expect(img).toHaveAttribute('referrerpolicy', 'no-referrer')
  })

  for (const scheme of ['light', 'dark']) {
    test(`the account photo has no ring at rest or when open, with hover and keyboard feedback (${scheme})`, async ({ page }) => {
      await page.addInitScript((theme) => localStorage.setItem('nabla.theme', theme), scheme)
      await boot(page, { person: { picture: PICTURE } })
      await expect(page.locator('html')).toHaveAttribute('data-theme', scheme)
      const trigger = accountItem(page)
      const clear = 'rgba(0, 0, 0, 0)'
      const unframed = async (element) => {
        const style = await element.evaluate((el) => {
          const s = getComputedStyle(el)
          return [s.borderWidth, s.padding, s.boxShadow, s.outlineStyle, s.backgroundImage,
            getComputedStyle(el, '::before').content, getComputedStyle(el, '::after').content]
        })
        expect(style).toEqual(['0px', '0px', 'none', 'none', 'none', 'none', 'none'])
      }
      const photo = async (root, size) => {
        const avatar = root.getByTestId('avatar')
        const img = avatar.locator('img')
        await expect(img).toHaveAttribute('src', PICTURE)
        await expect(img).toHaveJSProperty('naturalWidth', 1)
        await expect(avatar).toHaveCSS('overflow', 'hidden')
        await expect(avatar).toHaveCSS('border-radius', '9999px')
        await expect(avatar).toHaveCSS('background-color', clear)
        for (const el of [avatar, img]) {
          await unframed(el)
          await expect(el).toHaveCSS('width', size)
          await expect(el).toHaveCSS('height', size)
        }
      }
      await page.mouse.move(640, 420)
      await expect(trigger).toHaveCSS('background-color', clear)
      await unframed(trigger)
      await photo(trigger, '24px')
      const hover = await trigger.evaluate((el) => {
        const probe = document.createElement('div')
        probe.style.backgroundColor = 'var(--rail-hover)'
        el.appendChild(probe)
        const color = getComputedStyle(probe).backgroundColor
        probe.remove()
        return color
      })
      expect(hover).not.toBe(clear)
      await trigger.hover()
      await expect(trigger).toHaveCSS('background-color', hover)
      await unframed(trigger)
      await trigger.click()
      await page.mouse.move(640, 420)
      await expect(trigger).toHaveAttribute('aria-expanded', 'true')
      await expect(trigger).toHaveCSS('background-color', clear)
      await unframed(trigger)
      await photo(trigger, '24px')
      await photo(account(page).getByTestId('account-header'), '28px')

      await page.keyboard.press('Escape')
      await expect(trigger).toBeFocused()
      await expect(trigger).toHaveCSS('outline-style', 'solid')
      await expect(trigger).toHaveCSS('outline-width', '2px')
      await expect(trigger).toHaveCSS('outline-offset', '-2px')
      await expect(trigger).toHaveCSS('border-radius', '9999px')
      await page.keyboard.press('Enter')
      await expect(account(page)).toBeVisible()
    })
  }

  test('the sharing section stands under Sign out without a fold: the server and who is here, and no Signed in from line', async ({ page }) => {
    await boot(page)
    let menu = await openMenu(page)
    const details = sharingOf(menu)
    await expect(menu.getByTestId('account-where')).toHaveCount(0)                    // 어디서 들어왔는가는 칸의 툴팁이 말한다(D746)
    const badge = details.getByTestId('server-badge')
    await expect(badge).toContainText(SERVER.host)
    await expect(badge).toContainText(SERVER.id)
    await expect(badge).toContainText('v0.2.0')
    await expect(details.getByTestId('sidebar-presence')).toHaveText('2 people here')
    await expect(details.getByTestId('sidebar-whos-here').getByTestId('presence-row')).toHaveCount(2)
    await page.keyboard.press('Escape')
    await expect(menu).toHaveCount(0)
    menu = await openMenu(page)
    await expect(sharingOf(menu).getByTestId('server-badge')).toBeVisible()           // 다시 열어도 그대로 선다 - 펼칠 것이 없다
  })

  test('the arrow keys walk the menu entries in a loop, Home and End jump, Tab past the entries closes the menu and Esc returns to the face', async ({ page }) => {
    await boot(page)
    const menu = await openMenu(page)
    const focused = (name) => expect(menu.getByRole('menuitem', { name, exact: true })).toBeFocused()
    await focused('Runs')
    for (const name of [...OWNER_ITEMS.slice(1), 'Runs']) {
      await page.keyboard.press('ArrowDown')
      await focused(name)
    }
    await page.keyboard.press('ArrowUp')
    await focused('Sign out')                                                          // 맨 위에서 위로 가면 맨 아래다
    await page.keyboard.press('Home')
    await focused('Runs')
    await page.keyboard.press('End')
    await focused('Sign out')
    await page.keyboard.press('Tab')                                                   // 줄 밖에 Tab 으로 닿을 것이 없다(D746 - 접힌 Details 를 걷었고 공유 구역은 읽기만 한다) - 경계라 닫는다
    await expect(menu).toHaveCount(0)
    await expect(accountItem(page)).toBeFocused()
    const again = await openMenu(page)
    await expect(again.getByRole('menuitem', { name: 'Runs', exact: true })).toBeFocused()
    await page.keyboard.press('Escape')
    await expect(again).toHaveCount(0)
    await expect(accountItem(page)).toBeFocused()
  })

  test('the owner on another device gets no Signed in from line in the menu, only the sharing section', async ({ page }) => {
    const remote = { ...ownerStatus(), remote: true, team: { sign_in: ['google'], token: false } }
    await boot(page, { status: remote })
    const menu = await openMenu(page)
    await expect(sharingOf(menu).getByTestId('server-badge')).toContainText(SERVER.host)
    await expect(menu.getByTestId('account-where')).toHaveCount(0)                    // D746 - 어디서 들어왔는가(Shared address)는 칸의 툴팁이 말한다
    await expect(menu).not.toContainText('Shared address')
  })

  test('a member on this computer gets the email from /api/auth/me, no Members entry, and initials when there is no picture', async ({ page }) => {
    const status = { authenticated: true, via: 'account', sign_in: ['google'], person: { id: 'usr_ada', name: 'Ada Lovelace', access_role: 'editor' } }
    await boot(page, { status, me: { id: 'usr_ada', name: 'Ada Lovelace', email: 'ada@example.com', access_role: 'editor', via: 'google', remote: false, expires: '2026-11-04T00:00:00Z' } })
    const menu = await openMenu(page)
    await menu.getByTestId('account-email-toggle').click()
    await expect(menu.getByTestId('account-email')).toContainText('ada@example.com')
    await expect(menu.getByTestId('account-role')).toHaveText('Editor')
    await expect(menu.getByTestId('account-header').getByTestId('avatar')).toHaveAttribute('data-initials', 'AL')
    expect(await itemNames(menu)).toEqual(MEMBER_ITEMS)
    expect(await buttonNames(menu)).toEqual([''])                                        // 묶음 밖의 단추는 가린 메일의 눈 단추(이름만 있다)뿐이다(D703 · D746)
  })

  // 읽는 것이 곧 "지금 있음" 이다(서버가 90초 창으로 센다) - 멤버의 앱이 접속 표시를 읽지 않으면 그 사람은 Who's here 에 오르지 못한다. 서버는 이 길을 계정 세션에게도 연다(`PRESENCE`).
  test('a member on this computer in shared mode reads who is here, and sees the same list the owner sees under Sign out', async ({ page }) => {
    const people = [
      { id: 'usr_owner', name: 'Pat Owner', access_role: 'owner', where: 'this_pc', since: since(40) },
      { id: 'usr_ada', name: 'Ada Lovelace', access_role: 'editor', where: 'this_pc', since: since(1) },
      { id: 'usr_bob', name: 'Bob', access_role: 'viewer', where: 'shared', since: since(3) },
    ]
    const { api } = await boot(page, { status: MEMBER_ON_THIS_PC, me: ADA, people })
    await expect.poll(() => api.calls.filter((call) => call === 'GET /api/presence').length).toBeGreaterThan(0)
    const menu = await openMenu(page)
    expect(await itemNames(menu)).toEqual(MEMBER_ITEMS)                                  // 읽는 것만 더해졌다 - 사람을 관리하는 항목은 여전히 없다
    const details = sharingOf(menu)
    await expect(menu.getByTestId('account-where')).toHaveCount(0)
    await expect(details.getByTestId('server-badge')).toContainText(SERVER.host)
    await expect(details.getByTestId('sidebar-presence')).toHaveText('3 people here')
    const rows = details.getByTestId('sidebar-whos-here').getByTestId('presence-row')
    await expect(rows).toHaveCount(3)
    await expect(rows.nth(0)).toContainText('Pat Owner')
    await expect(rows.nth(1)).toContainText('Ada Lovelace (you)')
    await expect(rows.nth(1)).toContainText('Editor')
    await expect(rows.nth(1)).toContainText('This computer')
    await expect(rows.nth(2)).toContainText('Shared')
    expect(api.calls).not.toContain('GET /api/people')                                  // 사람 목록은 owner 의 것이다
  })

  // 404 = 사람 여럿 모드가 아니다 - 읽을 것이 없는 사람이라 말없이 멈춘다: 오류도 Retry 도 없다.
  // 다시 읽지 않는 것은 로비의 시험(sign-in-screen.spec.js)이 가짜 시계로 잰다 - 같은 훅이다. 앱 전체를 가짜 시계로 125초 돌려 보니 시험 제한(30초) 안에 끝나지 않았다(2026-11-03 실측)
  test('a presence read answered with 404 says nothing', async ({ page }) => {
    let reads = 0
    await boot(page, { status: MEMBER_ON_THIS_PC, me: ADA, presence: () => { reads += 1; return json({ detail: 'Not found' }, 404) } })
    const menu = await openMenu(page)
    await expect(menu.getByTestId('account-header')).toBeVisible()
    await expect.poll(() => reads).toBeGreaterThan(0)
    await expect(menu.getByTestId('sidebar-whos-here')).toHaveCount(0)          // 읽는 동안 서 있던 목록 칸이 답과 함께 사라진다
    await expect(menu.getByTestId('presence')).toHaveCount(0)
    await expect(menu.getByRole('alert')).toHaveCount(0)
    await expect(menu.getByRole('button', { name: 'Retry' })).toHaveCount(0)
    await expect(menu).not.toContainText('Could not read')
  })

  // 그 밖의 실패는 403 도 보통의 실패다 - 일시적일 수 있어(테넌시를 못 읽는 동안 owner 세션이 받는다) 오류와 Retry 를 보이고 읽기를 멈추지 않는다. 다시 읽으면 낫는다
  for (const [code, detail, line] of [[403, 'Forbidden', 'You do not have access.'], [503, 'Presence is down', 'Presence is down']]) {
    test(`a presence read answered with ${code} says so, with Retry, and the next read recovers`, async ({ page }) => {
      let reads = 0
      await boot(page, { status: MEMBER_ON_THIS_PC, me: ADA, presence: () => { reads += 1; return reads === 1 ? json({ detail }, code) : json({ server: SERVER, people: visitors(2) }) } })
      const menu = await openMenu(page)
      await expect(menu.getByRole('alert')).toContainText(line)
      await menu.getByRole('button', { name: 'Retry' }).click()
      await expect(menu.getByTestId('presence-row')).toHaveCount(2)
      await expect(menu.getByRole('alert')).toHaveCount(0)
      expect(reads).toBeGreaterThan(1)
    })
  }


  test('every old Menu entry is reachable from the account menu and lands where it used to', async ({ page }) => {
    await boot(page)
    const avatar = accountItem(page)
    const tabs = [
      ['Runs', page.locator('[aria-label="Runs views"]')],
      ['Usage', page.getByRole('heading', { name: 'Usage', exact: true })],
    ]
    for (const [name, landing] of tabs) {
      const menu = await openMenu(page)
      await menu.getByRole('menuitem', { name, exact: true }).click()
      await expect(menu).toHaveCount(0)                                               // 고르면 팝오버가 닫힌다
      await expect(landing).toBeVisible()
      await expect(avatar).toHaveAccessibleDescription(new RegExp(`^${name} is open`))   // 열린 보조 탭은 얼굴이 말한다(옛 Menu 항목의 설명)
      await expect(avatar).toHaveAccessibleName('Account')                              // 이름은 그대로다
    }
    const again = await openMenu(page)
    await expect(again.getByTestId('account-stats')).toHaveClass(/font-medium/)         // 지금 열린 탭의 줄은 켜져 있다
    await expect(again.getByTestId('account-runs')).not.toHaveClass(/font-medium/)
    await expect(again.getByRole('menuitem', { name: 'Benchmarks' })).toHaveCount(0)    // Benchmarks 탭은 앱 화면에서 걷었다(D746)
    await page.keyboard.press('Escape')
    await expect(again).toHaveCount(0)

    const settings = page.getByTestId('settings')
    await (await openMenu(page)).getByRole('menuitem', { name: 'Settings', exact: true }).click()
    await expect(settings).toBeVisible()
    await settings.getByRole('button', { name: 'Done', exact: true }).click()
    await expect(settings).toHaveCount(0)
    await expect((await openMenu(page)).getByRole('menuitem', { name: 'Getting started' })).toHaveCount(0)
  })

  test('the plan under the name belongs to the owner: a member who signs in next in the same window never sees it and never asks for it', async ({ page }) => {
    // 공유 모드(`team`)가 아니어야 로그아웃 뒤의 덮개가 `Continue on this computer` 를 내민다 - 공유 모드는 이 PC 의 자동 로그인을 닫는다
    const owner = { authenticated: true, via: 'session', sign_in: ['google'], person: { id: 'usr_owner', name: 'Pat Owner', access_role: 'owner' } }
    const member = { authenticated: true, via: 'account', sign_in: ['google'], person: { id: 'usr_ada', name: 'Ada Lovelace', access_role: 'editor' } }
    const phase = { now: 'owner' }
    const api = await stubApi(page, {
      'GET /api/auth/status': () => json(phase.now === 'owner' ? owner : phase.now === 'out' ? { authenticated: false, via: null, sign_in: ['google'] } : member),
      'POST /api/auth/logout': () => { phase.now = 'out'; return json({ ok: true }) },
      'GET /api/auth/me': json(ADA),
      'GET /api/registry/roster': json([]),
      'GET /api/registry/models': json([]),
      'GET /api/platform-agents': json({ agents: [{ id: 'del', name: 'Del', available: true }] }),
      'GET /api/projects': json([]),
      'GET /api/presence': json({ server: SERVER, people: visitors(1) }),
      'GET /api/plan': json({ tier: 'pro', state: 'valid', expires_at: null, seats: 5, license_id: null, used_seats: 1 }),
    })
    await openApp(page)
    const menu = await openMenu(page)
    await expect(menu.getByTestId('account-plan')).toHaveText('Pro')                      // owner 는 등급을 읽는다(메뉴를 열기 전에 한 번, 열 때마다 다시)
    await expect(menu.getByTestId('account-role')).toHaveText('Owner')
    await menu.getByRole('menuitem', { name: 'Sign out', exact: true }).click()
    const cover = page.getByRole('dialog', { name: 'Sign in to Nabla', exact: true })
    await expect(cover).toBeVisible()
    phase.now = 'member'
    await cover.getByRole('button', { name: 'Continue offline' }).click()
    await expect(cover).toHaveCount(0)
    const asked = api.calls.filter((call) => call === 'GET /api/plan').length
    const again = await openMenu(page)
    await expect(again.getByTestId('account-name')).toHaveText('Ada Lovelace')
    await expect(again.getByTestId('account-role')).toHaveText('Editor')
    await expect(again.getByTestId('account-plan')).toHaveCount(0)                       // 앞 사람의 Pro 가 남지 않는다
    expect(api.calls.filter((call) => call === 'GET /api/plan').length).toBe(asked)     // 계정 세션은 묻지 않는다
  })

  // D882 - 등급(Free · Pro · Enterprise)과 관리자(Admin)가 저마다의 이름으로 서고, 로그인 · 로그아웃을 메뉴를 다시 열지 않아도 따른다
  test('the line under the name tells the plans and the admin apart, and follows a sign-in', async ({ page }) => {
    const plan = (tier, role = 'user') => ({ tier, role, state: tier === 'free' ? 'none' : 'valid', expires_at: null, seats: null, license_id: null, used_seats: 0 })
    let answer = plan('enterprise')
    await stubApi(page, {
      'GET /api/auth/status': json({ authenticated: true, via: 'session', sign_in: ['google'], person: { id: 'usr_owner', name: 'Pat Owner', access_role: 'owner' } }),
      'GET /api/registry/roster': json([]),
      'GET /api/registry/models': json([]),
      'GET /api/platform-agents': json({ agents: [{ id: 'del', name: 'Del', available: true }] }),
      'GET /api/projects': json([]),
      'GET /api/plan': () => json(answer),
    })
    await openApp(page)
    const line = (await openMenu(page)).getByTestId('account-plan')
    await expect(line).toHaveText('Enterprise')
    const follow = async (next, name) => {
      answer = next
      await page.evaluate(() => window.dispatchEvent(new Event('nabla:connect-auth-changed')))
      await expect(line).toHaveText(name)
    }
    await follow(plan('enterprise', 'admin'), 'Admin')
    await follow(plan('free'), 'Free')
    await follow(plan('pro'), 'Pro')
  })

  test('the plan is read before the menu opens, so the menu opens at its full height and does not move', async ({ page }) => {
    const isPlan = (response) => new URL(response.url()).pathname === '/api/plan'
    const plan = page.waitForResponse(isPlan)
    await stubApi(page, {
      'GET /api/auth/status': json({ authenticated: true, via: 'session', sign_in: ['google'], person: { id: 'usr_owner', name: 'Pat Owner', access_role: 'owner' } }),
      'GET /api/registry/roster': json([]),
      'GET /api/registry/models': json([]),
      'GET /api/platform-agents': json({ agents: [{ id: 'del', name: 'Del', available: true }] }),
      'GET /api/projects': json([]),
      'GET /api/plan': json({ tier: 'pro', state: 'valid', expires_at: null, seats: 5, license_id: null, used_seats: 1 }),
    })
    await openApp(page)
    await plan                                                                            // 메뉴를 열기 전에 읽었다
    const reread = page.waitForResponse(isPlan)
    const menu = await openMenu(page)
    expect(await menu.getByTestId('account-plan').count()).toBe(1)                      // 열린 첫 그림에 이미 있다 - 기다리지 않고 센다
    const first = await menu.boundingBox()
    await reread                                                                          // 열 때 다시 묻고
    await expect(menu.getByTestId('account-plan')).toHaveText('Pro')
    expect(await menu.boundingBox()).toEqual(first)                                      // 그 답이 와도 메뉴는 늘어나지도 움직이지도 않는다
  })

  test('a plan that arrives after the menu opened grows the menu upward: its bottom and its rows stay where they were, inside the window', async ({ page }) => {
    // 이름을 모르는 owner 는 이름 줄이 곧 `Owner` 라 둘째 줄이 등급뿐이다 - 등급이 늦게 오면 머리에 줄 하나가 새로 붙는다(Codex 5회차 P2).
    // 서버는 이름을 모르는 주인에게 기본 이름 `Owner` 를 싣는다(owner_identity.DEFAULT_OWNER_NAME). 신원이 하나도 없는 사람은 얼굴이 서지 않는다(D710)
    let release
    const held = new Promise((resolve) => { release = resolve })
    await stubApi(page, {
      'GET /api/auth/status': json({ authenticated: true, via: 'session', sign_in: ['google'], person: { id: 'usr_owner', name: 'Owner', access_role: 'owner' } }),
      'GET /api/registry/roster': json([]),
      'GET /api/registry/models': json([]),
      'GET /api/platform-agents': json({ agents: [{ id: 'del', name: 'Del', available: true }] }),
      'GET /api/projects': json([]),
      'GET /api/plan': async () => { await held; return json({ tier: 'pro', state: 'valid', expires_at: null, seats: 5, license_id: null, used_seats: 1 }) },
    })
    await openApp(page)
    const menu = await openMenu(page)
    await expect(menu.getByTestId('account-name')).toHaveText('Owner')
    await expect(menu.getByTestId('account-plan')).toHaveCount(0)                        // 아직 안 왔다
    const before = await menu.boundingBox()
    const firstRow = menu.getByRole('menuitem', { name: 'Runs', exact: true })
    const rowBefore = await firstRow.boundingBox()
    release()
    await expect(menu.getByTestId('account-plan')).toHaveText('Pro')
    const after = await menu.boundingBox()
    expect(after.height).toBeGreaterThan(before.height)                                   // 줄이 붙어 자랐고
    expect(after.y + after.height).toBe(before.y + before.height)                         // 아래 끝은 그대로라 창 밖으로 나가지 않는다
    expect(after.y).toBeGreaterThanOrEqual(0)
    expect(after.y + after.height).toBeLessThanOrEqual(page.viewportSize().height)
    expect((await firstRow.boundingBox()).y).toBe(rowBefore.y)                           // 포인터 밑의 줄도 움직이지 않는다
  })

  test('Ctrl+, (⌘, on a Mac) opens Settings from anywhere and closes an open account menu', async ({ page }) => {
    await boot(page)
    const settings = page.getByTestId('settings')
    await page.keyboard.press('ControlOrMeta+,')
    await expect(settings).toBeVisible()
    await settings.getByRole('button', { name: 'Done', exact: true }).click()
    await expect(settings).toHaveCount(0)
    const menu = await openMenu(page)
    await page.keyboard.press('ControlOrMeta+,')
    await expect(menu).toHaveCount(0)
    await expect(settings).toBeVisible()
  })

  test('a long name wraps in the header instead of being cut, and the role chip stays whole', async ({ page }) => {
    await boot(page, { person: { name: 'Bartholomew Quintessential Archibald Fitzgerald-Montgomery Owner', email: 'bartholomew.quintessential@example.com' } })
    const menu = await openMenu(page)
    const name = menu.getByTestId('account-name')
    await expect(name).toHaveText('Bartholomew Quintessential Archibald Fitzgerald-Montgomery Owner')
    expect(await name.evaluate((el) => el.scrollWidth <= el.clientWidth && getComputedStyle(el).textOverflow !== 'ellipsis')).toBe(true)
    expect(await name.evaluate((el) => el.getBoundingClientRect().height)).toBeGreaterThan(20)         // 두 줄 이상으로 감겼다
    const [box, chip] = [await menu.boundingBox(), await menu.getByTestId('account-role').boundingBox()]
    expect(chip.x + chip.width).toBeLessThanOrEqual(box.x + box.width)
    const email = menu.getByTestId('account-email')
    await menu.getByTestId('account-email-toggle').click()
    await expect(email).toContainText('bartholomew.quintessential@example.com')               // 드러낸 메일은 자르지 않고 감는다(`wrap`)
    expect(await email.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
  })

  // 가장 작은 데스크톱 창 - 공유 구역이 접히지 않고 서므로(D746) 짧은 Who's here 면 메뉴가 통째로 들어가고, 긴 목록이면 창 안에 머문 채 스크롤한다.
  // 접속 표시는 30초마다 읽어 시험 안에서 바뀌지 않으므로 두 판을 따로 띄운다
  for (const [count, scrolls] of [[2, false], [14, true]]) {
    test(`the smallest desktop window with ${count} people here: the menu stays inside the window${scrolls ? ' and scrolls' : ' and fits whole'}`, async ({ page }) => {
      await page.setViewportSize({ width: 960, height: 569 })
      await boot(page, { person: { email: 'pat@example.com' }, people: visitors(count) })
      const menu = await openMenu(page)
      await expect(menu.getByTestId('presence-row')).toHaveCount(count)
      const box = await menu.boundingBox()
      expect(box.y).toBeGreaterThanOrEqual(0)
      expect(box.y + box.height).toBeLessThanOrEqual(569)
      expect(await menu.evaluate((el) => el.scrollHeight > el.clientHeight)).toBe(scrolls)
      if (scrolls) {
        await menu.getByTestId('presence-row').last().scrollIntoViewIfNeeded()
        await expect(menu.getByTestId('presence-row').last()).toBeInViewport()
      }
      // 레일의 계정 항목은 그대로 왼쪽 아래 구석이다(D531)
      await expect(railItem(page, 'Account')).toBeInViewport()
    })
  }
})
