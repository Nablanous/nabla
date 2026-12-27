// PR 그림 - 계정 팝오버(D537)를 한 사람 모드 · 사람 여럿 모드(Sign out 아래의 공유 구역)로, 라이트 · 다크로 찍는다(D746 - 접힌 Details 와 Benchmarks 줄은 걷었다).
// Connect 로만 로그인한 주인의 Google 사진(레일 · 메뉴 머리)도 찍는다. 켤 때만 돈다:
//   python scripts/browser_tests.py account-menu-capture.spec.js --pictures <출력 폴더>
// `/api/**` 는 people.js 의 스텁이다(Connect 로만 로그인한 주인, 한 사람 모드의 주인 `Pat Owner`, 사람 여럿 모드의 주인 - 상태에 `team` 이 있다).
// Google 사진은 캔버스로 그린 가짜 얼굴을 page.route 가 돌려준다 - 밖으로 나가는 요청이 없다.
// 왼쪽 아래 구석(레일 아래 묶음과 팝오버)을 2배로 찍는다.
import { test, expect } from '@playwright/test'
import { join } from 'node:path'
import { mkdirSync } from 'node:fs'
import { SERVER, json, openApp, ownerStatus, stubApi } from './people.js'
import { railItem } from './frame.js'

const output = process.env.NABLA_ACCOUNT_MENU_SCREENSHOTS
const PICTURE = 'https://lh3.googleusercontent.com/a/account-menu-capture=s96-c'
const since = (minutes) => new Date(Date.now() - minutes * 60_000).toISOString()
const PEOPLE = [
  { id: 'usr_owner', name: 'Pat Owner', access_role: 'owner', where: 'this_pc', since: since(95) },
  { id: 'usr_ada', name: 'Ada Lovelace', access_role: 'editor', where: 'shared', since: since(12) },
]

test.use({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: 2, storageState: { cookies: [], origins: [] }, extraHTTPHeaders: {} })

/** 가짜 프로필 사진 - 억양색 바탕에 머리와 어깨. 96px PNG 를 캔버스로 그린다(바깥 그림을 쓰지 않는다). */
async function portrait(page) {
  const data = await page.evaluate(() => {
    const canvas = document.createElement('canvas')
    canvas.width = canvas.height = 96
    const g = canvas.getContext('2d')
    const sky = g.createLinearGradient(0, 0, 96, 96)
    sky.addColorStop(0, '#5b8def')
    sky.addColorStop(1, '#2c4fa8')
    g.fillStyle = sky
    g.fillRect(0, 0, 96, 96)
    g.fillStyle = '#f2d4b8'
    g.beginPath(); g.arc(48, 40, 18, 0, Math.PI * 2); g.fill()
    g.fillStyle = '#1f2a44'
    g.beginPath(); g.ellipse(48, 100, 34, 30, 0, Math.PI, 0); g.fill()
    return canvas.toDataURL('image/png').split(',')[1]
  })
  return Buffer.from(data, 'base64')
}

async function open(page, theme, { shared = false, connectOnly = false } = {}) {
  test.skip(!output, 'Opt-in screenshots - every API response is a stub')
  mkdirSync(output, { recursive: true })
  const owner = ownerStatus()
  const status = shared ? owner : { authenticated: true, via: 'session', sign_in: ['google'], person: owner.person }
  await stubApi(page, {
    'GET /api/auth/status': json(connectOnly ? { authenticated: true, via: 'session' }
      : { ...status, person: { ...status.person, email: 'pat@example.com', picture: PICTURE } }),
    'GET /api/connect/status': json(connectOnly
      ? { signed_in: true, account: { email: 'pat@example.com', tier: 'pro', picture: PICTURE } }
      : { signed_in: false, account: null }),
    'GET /api/settings': json({ theme }),
    'GET /api/registry/roster': json([]),
    'GET /api/registry/models': json([]),
    'GET /api/platform-agents': json({ agents: [{ id: 'del', name: 'Del', available: true }] }),
    'GET /api/projects': json([]),
    'GET /api/presence': json({ server: SERVER, people: PEOPLE }),
  })
  await page.goto('about:blank')
  const face = await portrait(page)
  await page.route('https://lh3.googleusercontent.com/**', (route) => route.fulfill({ status: 200, contentType: 'image/png', body: face }))
  await openApp(page)
  await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
  await expect(railItem(page, 'Account').getByTestId('avatar').locator('img')).toHaveAttribute('src', PICTURE)
  await page.evaluate(() => document.fonts.ready)
  const trigger = railItem(page, 'Account')
  if (connectOnly) {
    await expect(trigger.getByTestId('avatar').locator('img')).toHaveJSProperty('naturalWidth', 96)
    await expect(trigger).toHaveAttribute('aria-expanded', 'false')
    await page.mouse.move(640, 400)
    // 톱니부터 레일 아래 끝까지 같은 구도로 담는다. 메뉴를 열기 전에는 포커스가 버튼에 남지 않는다.
    const gear = await railItem(page, 'Settings').boundingBox()
    const clip = { x: 0, y: gear.y - 8, width: 64, height: 800 - gear.y + 8 }
    await page.screenshot({ path: join(output, `google-avatar-rest-${theme}.png`), clip, animations: 'disabled' })
    await trigger.hover()
    await page.screenshot({ path: join(output, `google-avatar-hover-${theme}.png`), clip, animations: 'disabled' })
  }
  await trigger.click()
  const menu = page.getByRole('dialog', { name: 'Account' })
  await expect(menu).toBeVisible()
  for (const root of [railItem(page, 'Account'), menu.getByTestId('account-header')]) {
    const img = root.getByTestId('avatar').locator('img')
    await expect(img).toBeVisible()
    await expect(img).toHaveAttribute('src', PICTURE)
    await expect(img).toHaveJSProperty('naturalWidth', 96)
  }
  await page.mouse.move(1279, 10)
  return menu
}

/** 레일 아래 묶음과 팝오버를 함께 담는 사각형 - 둘레 12px. */
async function corner(page, menu) {
  const [footer, box] = [await page.getByTestId('sidebar-footer').boundingBox(), await menu.boundingBox()]
  const top = Math.max(0, Math.min(footer.y, box.y) - 12)
  const right = Math.max(footer.x + footer.width, box.x + box.width) + 12
  return { x: 0, y: top, width: right, height: 800 - top }
}

for (const theme of ['light', 'dark']) {
  test(`Google photo from Connect on the rail and account menu (${theme})`, async ({ page }) => {
    const menu = await open(page, theme, { connectOnly: true })
    await page.screenshot({ path: join(output, `google-avatar-${theme}.png`), clip: await corner(page, menu), animations: 'disabled' })
  })

  test(`account menu of the owner alone: Runs, Usage, Settings and Sign out, nothing under it (${theme})`, async ({ page }) => {
    const menu = await open(page, theme, { shared: false })
    await expect(menu.getByRole('menuitem', { name: 'Benchmarks' })).toHaveCount(0)
    await expect(menu.getByRole('button', { name: 'Details' })).toHaveCount(0)
    await page.screenshot({ path: join(output, `account-menu-${theme}.png`), clip: await corner(page, menu), animations: 'disabled' })
  })

  test(`account menu in shared mode: the sharing section under Sign out (${theme})`, async ({ page }) => {
    const menu = await open(page, theme, { shared: true })
    await expect(menu.getByTestId('sidebar-whos-here').getByTestId('presence-row')).toHaveCount(2)
    await expect(menu.getByRole('button', { name: 'Details' })).toHaveCount(0)
    await page.screenshot({ path: join(output, `account-menu-shared-${theme}.png`), clip: await corner(page, menu), animations: 'disabled' })
  })
}
