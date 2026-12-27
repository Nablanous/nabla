// 명령 팔레트(ux12-traycer-extras) — `Ctrl K` 한 칸에서 탭 · 에이전트 · 동작 · 팀으로 간다.
//
// 팀 열기와 안내문은 review3-ui.spec.js 도 잰다. 여기서는 새 소스 셋(탭 · 에이전트 · 동작), 그룹 순서, 최근 항목, 동작이 바꾸는 저장 상태를 잰다.
// `Notification` 은 가짜다(권한 창을 띄우지 않는다). Run 을 누르지 않는다.
import { test, expect } from './nablaTest.js'
import { agentHubTab, openAgentTeams } from './agentHub.js'
import { accountItem, expectRosterLoaded, signedIn } from './frame.js'

const open = async (page) => {
  // 첫 칠만으로는 passive effect의 키 리스너가 아직 없을 수 있다. App 효과가 시작한 로스터 읽기를 기다린다.
  await expectRosterLoaded(page)
  await page.keyboard.press('Control+k')
  await expect(page.getByTestId('palette')).toBeVisible()
}
const input = (page) => page.getByTestId('palette-input')
const items = (page) => page.getByTestId('palette-item')
const groups = (page) => page.getByTestId('palette-group')
const item = (page, text) => page.getByTestId('palette-item').filter({ hasText: text }).first()   // 고른 적이 있으면 Recent 와 제 그룹에 둘 나온다

function watchErrors(page) {
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  return errors
}

test.describe('Command palette', () => {
  test('the palette lists go-to, agents, actions and teams in order and every item is a button', async ({ page }) => {
    const errors = watchErrors(page)
    await page.goto('/')
    await open(page)
    await expect(groups(page).first()).toHaveAttribute('data-group', 'go')      // 처음 쓰면 Recent 는 없다
    await expect(page.locator('[data-testid="palette-item"][data-kind="agent"]').first()).toBeVisible()   // 로스터가 도착했다
    const order = await groups(page).evaluateAll((els) => els.map((e) => e.getAttribute('data-group')))
    expect(order.slice(0, 3)).toEqual(['go', 'agent', 'action'])
    expect(order.every((g, i) => order.indexOf(g) === i)).toBe(true)             // 같은 그룹 머리가 두 번 나오지 않는다
    // 탭 순서는 레일(Inbox · Tasks 는 D654 부터 레일의 주 탭이다), 계정 메뉴의 보조 탭 차례다(정의는 App.jsx 한 곳). 그 뒤에 탭이 아닌 자리(lib/tabPlaces.js — WP02)가 붙는다.
    const tabs = await items(page).evaluateAll((els) => els.filter((e) => e.getAttribute('data-kind') === 'tab').map((e) => e.querySelector('span span').textContent))
    expect(tabs).toEqual(['Chat', 'Inbox', 'Tasks', 'Workspace', 'Agent Hub', 'Routines', 'Skills', 'Runs', 'Usage', 'Agent Teams', 'Apps', 'Memory'])   // Benchmarks 는 D746 에서 걷었다
    // 모든 항목이 button 이다(그룹 머리는 아니다)
    const tags = await items(page).evaluateAll((els) => els.map((e) => e.tagName))
    expect(new Set(tags)).toEqual(new Set(['BUTTON']))
    await expect(page.getByTestId('palette-item').filter({ hasText: 'Open Settings' })).toBeVisible()
    await expect(page.getByTestId('palette-item').filter({ hasText: 'current' })).toHaveCount(1)   // 지금 탭에 표시
    expect(errors).toEqual([])
  })

  // DN2 → D698 · D710 - Nabla 12px 불투명 모달 · 커서 줄은 왼쪽 막대 없이 hover 면 + 안쪽 1px 고리 · 바닥 띠의 키는 알약이 아니라 둥근 네모 `.kbd`(Esc 는 그 띠 하나)
  test('the palette uses Nabla 12px opaque modal, a hover-face cursor row and rounded-square key caps', async ({ page }) => {
    await page.goto('/')
    await open(page)
    await expect(page.getByTestId('palette-keys')).toHaveText(/↑\s*↓\s*Navigate\s*Enter\s*Select\s*Esc\s*Close/)
    expect(await page.getByTestId('palette-keys').locator('kbd').allInnerTexts()).toEqual(['↑', '↓', 'Enter', 'Esc'])
    await expect(page.getByTestId('palette').locator('kbd').filter({ hasText: /^esc$/ })).toHaveCount(0)
    await input(page).press('ArrowDown')
    const current = page.locator('[data-testid="palette-item"][aria-current="true"]')
    await expect(current).toHaveCount(1)
    const look = await current.evaluate((el) => {
      const cs = getComputedStyle(el)
      const tokenColor = (name) => {
        const probe = document.createElement('div')
        probe.style.backgroundColor = `var(--color-${name})`
        document.body.appendChild(probe)
        const color = getComputedStyle(probe).backgroundColor
        probe.remove()
        return color
      }
      const box = el.closest('[data-testid="palette"]')
      const backdrop = box.parentElement
      const kbd = box.querySelector('[data-testid="palette-keys"] kbd')
      return {
        bar: cs.borderLeftWidth,
        ring: cs.boxShadow,
        bg: cs.backgroundColor,
        hover: tokenColor('hover'),
        modalRadius: getComputedStyle(box).borderTopLeftRadius,
        backdropFilter: getComputedStyle(backdrop).backdropFilter,
        kbdRadius: parseFloat(getComputedStyle(kbd).borderTopLeftRadius),
        kbdClass: kbd.className,
      }
    })
    // 엔진의 팔레트 꼴(D698): 커서 줄은 왼쪽 막대 없이 hover 면 + 안쪽 1px 고리이고, 키는 알약이 아니라 둥근 네모(`.kbd` - 4px 모서리)다
    expect(look.bar).toBe('0px')
    expect(look.ring).toContain('inset')
    expect(look.bg).toBe(look.hover)
    expect(look.modalRadius).toBe('12px')
    expect(look.backdropFilter).toBe('none')
    expect(look.kbdRadius).toBeLessThanOrEqual(6)
    expect(look.kbdClass).toContain('kbd')
  })

  // 커서는 두 판 모두 보인다: 안쪽 1px 고리(dim 80% 를 판에 섞은 색)가 판(panel)과 커서 줄의 면(hover)에 대해 3:1 이상(WCAG 1.4.11). 마우스가 올라간 줄도 같다
  for (const theme of ['light', 'dark']) {
    test(`the palette cursor stands out at 3:1 or more in the ${theme} theme`, async ({ page }) => {
      await page.goto('/')
      await page.evaluate((t) => document.documentElement.setAttribute('data-theme', t), theme)
      await open(page)
      await page.evaluate((t) => document.documentElement.setAttribute('data-theme', t), theme)
      await input(page).press('ArrowDown')
      const current = page.locator('[data-testid="palette-item"][aria-current="true"]')
      await expect(current).toHaveCount(1)
      const measure = () => current.evaluate((el) => {
        const rgb = (text) => {
          const nums = (text.match(/[\d.]+/g) || []).slice(0, 3).map(Number)
          return text.startsWith('color(') ? nums.map((n) => n * 255) : nums
        }
        const lum = ([r, g, b]) => {
          const ch = (c) => { c /= 255; return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4 }
          return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)
        }
        const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05) }
        const cs = getComputedStyle(el)
        let panel = el.closest('[data-testid="palette"]')
        while (panel && getComputedStyle(panel).backgroundColor.match(/rgba?\([^)]*,\s*0\)/)) panel = panel.parentElement
        const panelBg = rgb(getComputedStyle(panel).backgroundColor)
        const ringColor = rgb((cs.boxShadow.match(/(?:rgba?|color)\([^)]*\)/) || [''])[0])
        return {
          inset: cs.boxShadow.includes('inset'),
          ringOnPanel: ratio(ringColor, panelBg),
          ringOnRow: ratio(ringColor, rgb(cs.backgroundColor)),
        }
      })
      const keys = await measure()
      expect(keys.inset).toBe(true)
      expect(keys.ringOnPanel).toBeGreaterThanOrEqual(3)
      expect(keys.ringOnRow).toBeGreaterThanOrEqual(3)
      await current.hover()
      const mouse = await measure()
      expect(mouse.inset).toBe(true)
      expect(mouse.ringOnRow).toBeGreaterThanOrEqual(3)
    })
  }

  test('typing ranks the exact label first and Enter opens that tab', async ({ page }) => {
    await signedIn(page)                       // 열린 보조 탭을 말하는 계정 얼굴은 누가 로그인했을 때만 선다(D710)
    await page.goto('/')
    await open(page)
    await input(page).fill('usage')
    await expect(items(page).first()).toHaveAttribute('data-item-id', /^tab:/)
    await expect(items(page).first()).toContainText('Usage')
    await input(page).press('Enter')
    await expect(page.getByTestId('palette')).toHaveCount(0)
    // Usage 는 보조 탭이라 계정 항목의 칸이 켜지고 설명이 열린 탭을 말한다(이름은 `Account` 그대로)
    await expect(accountItem(page)).toHaveAccessibleDescription('Usage is open')
  })

  test('no match says so and Esc closes only the palette', async ({ page }) => {
    await page.goto('/')
    await expectRosterLoaded(page)
    await openAgentTeams(page)
    await open(page)
    await input(page).fill('zzzz-nothing-matches')
    await expect(page.getByTestId('palette-empty')).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(page.getByTestId('palette')).toHaveCount(0)
    await expect(agentHubTab(page)).toHaveAttribute('aria-current', 'page')   // 탭은 그대로
  })

  test('a chosen item comes back as Recent after a reload and a blocked storage still renders', async ({ page }) => {
    await page.goto('/')
    await open(page)
    await input(page).fill('usage')
    await input(page).press('Enter')
    await page.reload()
    await open(page)
    await expect(groups(page).first()).toHaveAttribute('data-group', 'recent')
    await expect(items(page).first()).toContainText('Usage')
    // 저장소가 막혀도 열리고 Recent 만 없다
    const errors = watchErrors(page)
    await page.addInitScript(() => {
      Object.defineProperty(window, 'localStorage', { get() { throw new DOMException('blocked', 'SecurityError') } })
    })
    await page.reload()
    await open(page).catch((error) => { throw new Error(errors.join('\n') || error.message) })
    await expect(groups(page).first()).toHaveAttribute('data-group', 'go')
    expect(errors).toEqual([])
  })

  test('the keyboard reaches every item, however many teams there are', async ({ page }) => {
    // 팀을 많이 심은 응답(80개) — 검색어 없이 열면 전부 그려지고 ↑↓ 가 마지막 팀까지 닿는다(예전엔 47번째 뒤에 닿지 않았다)
    const teams = Array.from({ length: 80 }, (_, i) => ({
      meta: { id: `kb_team_${String(i).padStart(2, '0')}`, name: `Keyboard team ${String(i).padStart(2, '0')}`, description: '', status: 'draft', group: 'Mine' },
      source: 'saved',
    }))
    await page.route((url) => url.pathname === '/api/structures', (route) => route.fulfill({ json: teams }))
    await page.goto('/')
    await open(page)
    await expect(items(page).filter({ hasText: 'Keyboard team 79' })).toHaveCount(1)
    await expect(page.locator('[data-testid="palette-item"][data-kind="agent"]').first()).toBeVisible()   // 로스터가 도착한 뒤에 센다
    const total = await items(page).count()
    expect(total).toBeGreaterThan(90)
    for (let i = 0; i < total + 5; i += 1) await input(page).press('ArrowDown')     // 끝을 지나서도 마지막에 머문다
    const current = page.locator('[data-testid="palette-item"][aria-current="true"]')
    await expect(current).toHaveCount(1)
    await expect(current).toHaveAttribute('data-item-id', 'team:kb_team_79')
    await expect(current).toBeInViewport()
    for (let i = 0; i < total + 5; i += 1) await input(page).press('ArrowUp')
    await expect(current).toHaveAttribute('data-item-id', /^(tab|agent):/)         // 맨 위(첫 그룹)까지 돌아온다
  })

  // 에이전트 항목은 Agent Hub 의 그 에이전트를 연다(D654 - 옛 `Chat with …` 은 Nabla 의 Chat 을 그 에이전트로 열었다. 채팅 엔진에는 상대를 미리 고를 길이 없다)
  test('an agent item opens that agent in Agent Hub', async ({ page }) => {
    await page.goto('/')
    await expectRosterLoaded(page)
    await openAgentTeams(page)
    await open(page)
    const agent = page.locator('[data-testid="palette-item"][data-kind="agent"]').first()
    await expect(agent).toBeVisible()
    const label = (await agent.locator('span span').first().textContent()) || ''
    expect(label).toMatch(/^Open /)
    const name = label.replace(/^Open /, '')
    expect(name).not.toBe('')
    await agent.click()
    await expect(page.getByRole('button', { name: 'Agent Hub', exact: true })).toHaveAttribute('aria-current', 'page')
    await expect(page.getByTestId('agent-detail-header')).toContainText(name)
  })

  test('there is no density action - explanations stay behind their ⓘ (D750)', async ({ page }) => {
    await page.goto('/')
    await open(page)
    await expect(page.getByTestId('palette-item').first()).toBeVisible()
    await expect(page.locator('[data-item-id="action:density"]')).toHaveCount(0)
    await expect(page.getByTestId('palette-item').filter({ hasText: 'Detailed text' })).toHaveCount(0)
  })

  test('the notification action asks for permission from the click and then offers the sound switch', async ({ page }) => {
    await page.addInitScript(() => {
      window.__asked = 0
      window.__perm = 'default'
      window.Notification = class {
        constructor() {}
        static get permission() { return window.__perm }
        static async requestPermission() { window.__asked += 1; window.__perm = 'granted'; return 'granted' }
      }
    })
    await page.goto('/')
    await open(page)
    expect(await page.evaluate(() => window.__asked)).toBe(0)
    await expect(page.getByTestId('palette-item').filter({ hasText: 'Notification sound' })).toHaveCount(0)   // 꺼져 있을 때는 소리 스위치가 없다
    await item(page, 'Run notifications: off — turn on').click()
    await expect.poll(() => page.evaluate(() => window.__asked)).toBe(1)
    await open(page)
    await expect(item(page, 'Run notifications: on — turn off')).toBeVisible()
    await item(page, 'Notification sound: on — turn off').click()
    expect(await page.evaluate(() => localStorage.getItem('nabla.notify.sound'))).toBe('off')
    await open(page)
    await item(page, 'Run notifications: on — turn off').click()
    expect(await page.evaluate(() => localStorage.getItem('nabla.notify'))).toBe('off')
  })

  test('a denied permission says so and keeps notifications off', async ({ page }) => {
    await page.addInitScript(() => {
      window.__perm = 'default'
      window.Notification = class {
        static get permission() { return window.__perm }
        static async requestPermission() { window.__perm = 'denied'; return 'denied' }
      }
    })
    await page.goto('/')
    await open(page)
    await item(page, 'Run notifications: off — turn on').click()
    await expect(page.getByTestId('toast')).toHaveText(/Notifications are blocked in this browser/)
    await open(page)
    await expect(item(page, 'Run notifications: off — turn on')).toBeVisible()
  })

  test('the notification actions are absent when the browser has no notification API', async ({ page }) => {
    await page.addInitScript(() => { delete window.Notification })
    await page.goto('/')
    await open(page)
    await expect(page.getByTestId('palette-item').filter({ hasText: 'Run notifications' })).toHaveCount(0)
    await expect(page.getByTestId('palette-item').filter({ hasText: 'Open Settings' })).toBeVisible()
  })
})
