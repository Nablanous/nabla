// 정책의 기본 Off와 PIN 없는 한 번 저장, 켠 정책의 토큰 거절을 실제 API로 검증한다.
import { test, expect } from '@playwright/test'
import { authHeaders, withApprovalAdmin } from './auth.js'
import { railItem } from './frame.js'

test.describe.configure({ mode: 'serial' })
let previousPolicy = null

test.beforeEach(async () => {
  previousPolicy = null
  await withApprovalAdmin(async (admin) => {
    const { warning, updated_at, updated_by, ...policy } = await (await admin.get('/api/approvals/policy')).json()
    previousPolicy = policy
    expect((await admin.put('/api/approvals/policy', { data: { ...policy, mode: 'none' } })).ok()).toBe(true)
  })
})

test.afterEach(async () => {
  if (previousPolicy) {
    await withApprovalAdmin(async (admin) => {
      expect((await admin.put('/api/approvals/policy', { data: previousPolicy })).ok()).toBe(true)
    })
    previousPolicy = null
  }
})

test('Off is selected; mode and rules save once with no PIN', async ({ page }) => {
  await page.goto('/')
  await railItem(page, 'Settings').click()                    // 레일의 톱니 - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  await page.getByTestId('settings-nav-approvals').click()   // D670 - 절마다 따로 보인다
  const section = page.getByTestId('approvals-settings')
  await expect(section.getByRole('radio', { name: 'Off — track only' })).toBeChecked()
  await expect(section).toContainText('Off by default · actions are logged in Runs › Activity')
  // 개발 서버의 StrictMode 는 마운트 효과를 두 번 돌려 정책을 두 번 읽는다 - 늦게 오는 둘째 응답이 아래의 편집(스위치 · 규칙)을 서버 값으로 되돌리지 않게 읽기가 가라앉기를 기다린다
  await page.waitForLoadState('networkidle')
  await section.getByRole('radio', { name: 'Ask for everything' }).check()
  await section.getByRole('button', { name: 'Add rule' }).click()
  await section.getByLabel('Rule name').last().fill('Protect exports')
  await section.getByLabel('Tool patterns (one per line)').last().fill('export*')
  // 참 · 거짓 칸은 스위치다 - 위험 범주와 규칙의 Enabled 를 눌러 aria-checked 가 뒤집히고, 저장하면 그 값이 따라간다
  const payments = section.getByRole('switch', { name: 'Payments' })
  const paymentsBefore = (await payments.getAttribute('aria-checked')) === 'true'
  await payments.click()
  await expect(payments).toHaveAttribute('aria-checked', String(!paymentsBefore))
  const enabled = section.getByRole('switch', { name: 'Enabled' }).last()
  await expect(enabled).toHaveAttribute('aria-checked', 'true')
  await enabled.click()
  await expect(enabled).toHaveAttribute('aria-checked', 'false')
  const writes = []
  page.on('response', (res) => { if (res.request().method() === 'PUT' && res.url().endsWith('/api/approvals/policy')) writes.push(res.status()) })
  await section.getByRole('button', { name: 'Save approvals' }).click()
  await expect(section.getByRole('status')).toContainText('Approval policy saved')
  expect(writes).toEqual([200])
  await expect(page.getByTestId('approval-pin-modal')).toHaveCount(0)
  const saved = await (await page.request.get('/api/approvals/policy')).json()
  expect(saved.mode).toBe('all')
  expect(saved.rules.at(-1)).toMatchObject({ label: 'Protect exports', tools: ['export*'], enabled: false })
  expect(saved.categories.payment).toBe(!paymentsBefore)
  const denied = await page.request.put('/api/approvals/policy', { headers: authHeaders(), data: { mode: 'none' } })
  expect(denied.status()).toBe(403)
  expect((await denied.json()).needs).toBe('session')
  await section.getByRole('button', { name: `Remove rule ${saved.rules.length}` }).click()
  await section.getByRole('radio', { name: 'Off — track only' }).check()
  await section.getByRole('button', { name: 'Save approvals' }).click()
  await expect.poll(async () => (await (await page.request.get('/api/approvals/policy')).json()).mode).toBe('none')
})

test('the always-visible text is one short line; who may allow actions sits behind the ⓘ', async ({ page }) => {
  await page.goto('/')
  await railItem(page, 'Settings').click()                    // 레일의 톱니 - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  await page.getByTestId('settings-nav-approvals').click()   // D670 - 절마다 따로 보인다
  const section = page.getByTestId('approvals-settings')
  await expect(section.getByRole('radio', { name: 'Off — track only' })).toBeChecked()
  for (const jargon of ['Token callers', 'Headless', 'ACP', 'best-effort estimate']) await expect(section).not.toContainText(jargon)
  await section.getByRole('button', { name: 'About Approvals' }).click()
  await expect(page.getByRole('tooltip')).toContainText('Only you can allow actions in this app')
  await page.keyboard.press('Escape')                               // 툴팁이 먼저 닫히고 설정 창은 그대로다
  await expect(page.getByRole('tooltip')).toHaveCount(0)
  await expect(section).toBeVisible()
})

test('PIN endpoints are gone; browser session can enable risky-action approvals', async ({ page }) => {
  await page.goto('/')
  await railItem(page, 'Settings').click()                    // 레일의 톱니 - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  await page.getByTestId('settings-nav-approvals').click()   // D670 - 절마다 따로 보인다
  const section = page.getByTestId('approvals-settings')
  await section.getByRole('radio', { name: 'Ask for risky actions' }).check()
  await section.getByRole('button', { name: 'Save approvals' }).click()
  await expect(section.getByRole('status')).toContainText('Approval policy saved')
  expect((await page.request.put('/api/auth/pin', { data: { pin: '123456' } })).status()).toBe(404)
  expect((await page.request.post('/api/auth/elevate', { data: { pin: '123456' } })).status()).toBe(404)
  expect((await (await page.request.get('/api/auth/status')).json()).via).toBe('session')
})
