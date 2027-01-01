// 화면 테마(ux 개편 2026-10-10) — Light(기본) · Dark · System. 설정(GET/PUT /api/settings 의 `theme`)이 정본이고, 브라우저 사본
// (localStorage `nabla.theme`)은 첫 그림만 맞춘다(index.html 의 첫 스크립트). PUT 은 가로채 기록만 한다 — 어느 인스턴스로 돌려도 추적
// 파일 registry/settings.json 을 쓰지 않는다. GET 은 처음 한 번 읽은 서버 본문에서 판만 갈아 끼운다 — 요청마다 route.fetch() 로
// 가져오면 reload 가 진행 중인 응답을 버려 처리기가 깨진다.
import { readdirSync, readFileSync } from 'node:fs'
import { test, expect } from '@playwright/test'
import { railItem } from './frame.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'

async function stubSettings(page, theme, { failPut = false } = {}) {
  const base = await (await page.request.get(`${API}/api/settings`)).json()
  const state = { theme, puts: [] }
  await page.route('**/api/settings', async (route) => {
    const req = route.request()
    if (req.method() === 'PUT') {
      const body = req.postDataJSON()
      state.puts.push(body)
      if (failPut) return route.fulfill({ status: 500, json: { detail: 'settings file is read-only' } })
      if (typeof body.theme === 'string') state.theme = body.theme
      return route.fulfill({ json: { ok: true } })
    }
    const body = { ...base }
    if (state.theme === undefined) delete body.theme
    else body.theme = state.theme
    return route.fulfill({ json: body })
  })
  return state
}

const html = (page) => page.locator('html')
const bodyBg = (page) => page.evaluate(() => getComputedStyle(document.body).backgroundColor)
// D653 - 바탕은 채팅 엔진 화면의 값이다(밝은 판 흰색 · 어두운 판 검정)
const LIGHT_BG = 'rgb(255, 255, 255)'
const DARK_BG = 'rgb(9, 9, 9)'

async function openAppearance(page) {
  await railItem(page, 'Settings').click()                    // 레일의 톱니 - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  await page.getByTestId('settings-nav-appearance').click()   // D670 - 절마다 따로 보인다
  return page.getByRole('dialog', { name: 'Settings' }).getByTestId('appearance')
}

test('the app is light by default and Settings › Appearance switches to Dark and saves the choice', async ({ page }) => {
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  const s = await stubSettings(page, undefined)
  await page.goto('/')
  await expect(html(page)).toHaveAttribute('data-theme', 'light')
  await expect(html(page)).toHaveAttribute('data-theme-choice', 'light')
  expect(await bodyBg(page)).toBe(LIGHT_BG)
  const appearance = await openAppearance(page)
  const group = appearance.getByRole('group', { name: 'Theme' })
  await expect(group.getByRole('radio', { name: 'Light' })).toHaveAttribute('aria-checked', 'true')
  expect(s.puts).toEqual([])                                   // 열기만 해서는 쓰지 않는다
  await group.getByRole('radio', { name: 'Dark' }).click()
  await expect(html(page)).toHaveAttribute('data-theme', 'dark')
  await expect(group.getByRole('radio', { name: 'Dark' })).toHaveAttribute('aria-checked', 'true')
  await expect.poll(() => s.puts).toEqual([{ theme: 'dark' }])
  expect(await bodyBg(page)).toBe(DARK_BG)
  // 다시 열면 첫 그림부터 어둡다 — 서버 응답을 기다리지 않고 사본으로 칠한다
  await page.reload()
  expect(await page.evaluate(() => document.documentElement.dataset.theme)).toBe('dark')
  await expect(html(page)).toHaveAttribute('data-theme', 'dark')
  expect(errors).toEqual([])
})

test('System follows the operating system, live', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'dark' })
  await stubSettings(page, 'system')
  await page.goto('/')
  await expect(html(page)).toHaveAttribute('data-theme-choice', 'system')
  await expect(html(page)).toHaveAttribute('data-theme', 'dark')
  await page.emulateMedia({ colorScheme: 'light' })
  await expect(html(page)).toHaveAttribute('data-theme', 'light')
  await page.emulateMedia({ colorScheme: 'dark' })
  await expect(html(page)).toHaveAttribute('data-theme', 'dark')
})

test('a second tab receives theme changes and a failed save rolls both tabs back', async ({ page, context }) => {
  const other = await context.newPage()
  await stubSettings(page, 'light', { failPut: true })
  await stubSettings(other, 'light')
  await Promise.all([page.waitForResponse((r) => r.url().endsWith('/api/settings') && r.request().method() === 'GET'), page.goto('/')])
  await Promise.all([other.waitForResponse((r) => r.url().endsWith('/api/settings') && r.request().method() === 'GET'), other.goto('/')])
  await expect(html(other)).toHaveAttribute('data-theme-choice', 'light')
  await page.evaluate(async () => {
    const { applyTheme } = await import('/src/lib/theme.js')
    applyTheme('system')
  })
  await other.emulateMedia({ colorScheme: 'dark' })
  await expect(html(other)).toHaveAttribute('data-theme-choice', 'system')
  await expect(html(other)).toHaveAttribute('data-theme', 'dark')
  await page.evaluate(async () => (await import('/src/lib/theme.js')).applyTheme('light'))
  await expect(html(other)).toHaveAttribute('data-theme', 'light')
  const appearance = await openAppearance(page)
  await appearance.getByRole('group', { name: 'Theme' }).getByRole('radio', { name: 'Dark' }).click()
  await expect(appearance.getByRole('alert')).toContainText("Couldn't save the theme")
  await expect(html(page)).toHaveAttribute('data-theme-choice', 'light')
  await expect(html(other)).toHaveAttribute('data-theme-choice', 'light')
})

test('the saved setting wins over a stale browser copy, and an explicit choice ignores the system', async ({ page }) => {
  await page.addInitScript(() => { try { localStorage.setItem('nabla.theme', 'dark') } catch { /* 막힌 저장소 */ } })
  await page.emulateMedia({ colorScheme: 'dark' })
  await stubSettings(page, 'light')
  await page.goto('/')
  await expect(html(page)).toHaveAttribute('data-theme', 'light')          // 설정이 정본이다
  await expect(html(page)).toHaveAttribute('data-theme-choice', 'light')
  expect(await page.evaluate(() => localStorage.getItem('nabla.theme'))).toBe('light')
})

test('queued theme and clear events read the latest stored choice', async ({ page }) => {
  await stubSettings(page, 'light')
  await Promise.all([page.waitForResponse((r) => r.url().endsWith('/api/settings') && r.request().method() === 'GET'), page.goto('/')])
  await page.evaluate(() => {
    localStorage.setItem('nabla.theme', 'dark')
    window.dispatchEvent(new StorageEvent('storage', { key: 'nabla.theme', newValue: 'system' }))
  })
  await expect(html(page)).toHaveAttribute('data-theme-choice', 'dark')
  await page.evaluate(() => window.dispatchEvent(new StorageEvent('storage', { key: null })))
  await expect(html(page)).toHaveAttribute('data-theme-choice', 'dark')
  await page.evaluate(() => {
    localStorage.clear()
    window.dispatchEvent(new StorageEvent('storage', { key: null }))
  })
  await expect(html(page)).toHaveAttribute('data-theme-choice', 'light')
})

test('a failed save puts the previous theme back and says why', async ({ page }) => {
  const s = await stubSettings(page, 'light', { failPut: true })
  await page.goto('/')
  await expect(html(page)).toHaveAttribute('data-theme', 'light')
  const appearance = await openAppearance(page)
  await appearance.getByRole('group', { name: 'Theme' }).getByRole('radio', { name: 'Dark' }).click()
  await expect(appearance.getByRole('alert')).toContainText("Couldn't save the theme")
  await expect(appearance.getByRole('alert')).toContainText('settings file is read-only')
  await expect(html(page)).toHaveAttribute('data-theme', 'light')
  expect(s.puts).toEqual([{ theme: 'dark' }])
})

test('a blocked storage still paints the default and the saved setting', async ({ page }) => {
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.addInitScript(() => {
    Object.defineProperty(window, 'localStorage', { get() { throw new Error('blocked') } })
  })
  await stubSettings(page, 'dark')
  await page.goto('/')
  await expect(html(page)).toHaveAttribute('data-theme', 'dark')
  expect(errors).toEqual([])
})

// Chat 의 스타일시트는 앱의 것과 같은 `utilities` 층에 나중에 실린다. 거기에 없는 폭 조건 클래스(`xl:grid-cols-4`)는 두 시트에 다 있는 맨 클래스(`grid-cols-2`)에 진다.
// 여기의 Chat 은 엔진이 없어 그 시트를 싣지 않으므로 지은 파일 둘을 브라우저가 읽게 해 견준다.
test("Chat's stylesheet knows every width class of the app and gives no class another meaning", async ({ page }) => {
  const assets = new URL('../dist/assets/', import.meta.url)
  const sheets = ['boot', 'chat'].map((entry) => readFileSync(new URL(readdirSync(assets).find((file) => new RegExp(`^${entry}-[0-9a-f]+\\.css$`).test(file)), assets), 'utf8'))
  const { read, missing, changed } = await page.evaluate((texts) => {
    const parts = (selectors) => {                                    // 괄호 밖의 쉼표에서만 가른다
      const out = ['']
      let depth = 0
      for (const [char] of selectors.matchAll(/\\[^]|[^]/g)) {
        if (char === '(' || char === '[') depth += 1
        else if (char === ')' || char === ']') depth -= 1
        if (char === ',' && depth === 0) out.push('')
        else out[out.length - 1] += char
      }
      return out.map((selector) => selector.trim())
    }
    const utilities = (text) => {
      const sheet = new CSSStyleSheet()
      const found = new Map()                                         // 선택자와 조건 → 마지막에 남는 선언
      const walk = (rules, layer, when) => {
        for (const rule of rules) {
          if (rule instanceof CSSLayerBlockRule) walk(rule.cssRules, [...layer, rule.name], when)
          else if (rule instanceof CSSMediaRule || rule instanceof CSSContainerRule) walk(rule.cssRules, layer, [...when, rule.conditionText])
          else if (rule instanceof CSSSupportsRule) { if (CSS.supports(rule.conditionText)) walk(rule.cssRules, layer, when) }
          else if (rule instanceof CSSStyleRule && layer.join('.') === 'utilities') {
            for (const selector of parts(rule.selectorText)) {
              const key = [selector, ...when].join(' @ ')
              found.set(key, { ...found.get(key), ...Object.fromEntries([...rule.style].map((name) => [name, rule.style.getPropertyValue(name)])) })
            }
          }
        }
      }
      sheet.replaceSync(text)
      walk(sheet.cssRules, [], [])
      return found
    }
    const [app, chat] = texts.map(utilities)
    return {
      read: [app.size, chat.size],
      missing: [...app.keys()].filter((key) => / @ .*width/.test(key) && !chat.has(key)),
      changed: [...app].filter(([key, style]) => chat.has(key) && JSON.stringify(chat.get(key)) !== JSON.stringify(style)).map(([key]) => key),
    }
  }, sheets)
  expect(Math.min(...read), 'the rules of both stylesheets were read').toBeGreaterThan(500)
  expect(missing, 'width classes that lose against a plain class of Chat').toEqual([])
  expect(changed, 'classes that mean something else in Chat').toEqual([])
})
