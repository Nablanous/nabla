// Settings 칸의 저장하지 않은 작업(D492) - 칸을 내리는 길(Done · Esc · 레일 · ⌘K)은 버릴지 먼저 묻는다. Connect 의 라우트는 가짜 응답이라 상주 · 실제 계정에 닿지 않는다.
import { test, expect } from './nablaTest.js'
import { stubAdoptAll } from './adoptAll.js'
import { openSettingsSection, pickTab, railItem } from './frame.js'

const STATUS = {
  signed_in: false, account: null, relay_url: 'https://connect.nablanous.com', auth_mode: 'supabase',
  this_device: { device_id: 'dev_local_001', name: 'My Laptop', platform: 'windows', engine_environment_id: 'env_local_001', host_enabled: false,
    tunnel_connected: false, require_device_approval: true, direct_mode: 'off', prefer_direct: true, direct_endpoints: [] },
  pending_approvals_count: 0, active_connections_count: 0,
}
const LISTS = { devices: { devices: [] }, approvals: { approvals: [] }, clients: { clients: [] }, 'peer-links': { links: [] } }

async function openConnect(page) {
  await stubAdoptAll(page)
  await page.route('**/api/connect/**', (route) => {
    const name = new URL(route.request().url()).pathname.split('/').pop()
    return route.fulfill(name === 'status' ? { json: STATUS } : LISTS[name] ? { json: LISTS[name] } : { status: 404, json: { detail: 'Not stubbed' } })
  })
  await page.goto('/')
  const pane = await openSettingsSection(page, 'connect')
  await expect(pane.getByTestId('connect-device-name')).toHaveValue('My Laptop')
  return pane
}

const ask = (page) => page.getByTestId('ask-box')

test('Done, Escape and the rail ask before dropping an unsaved Device name', async ({ page }) => {
  const pane = await openConnect(page)
  const name = pane.getByTestId('connect-device-name')
  await name.fill('Half Typed')

  await pane.getByTestId('settings-done').click()
  await expect(ask(page).getByRole('heading', { name: 'Discard unsaved changes?' })).toBeVisible()
  await ask(page).getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(ask(page)).toHaveCount(0)
  await expect(name).toHaveValue('Half Typed')

  await name.press('Escape')
  await expect(ask(page)).toBeVisible()
  await page.keyboard.press('Escape')                                            // 질문만 닫힌다
  await expect(ask(page)).toHaveCount(0)
  await expect(name).toHaveValue('Half Typed')

  await railItem(page, 'Workspace').click()
  await expect(ask(page)).toBeVisible()
  await expect(page.getByTestId('workspace-tab')).toHaveCount(0)
  await ask(page).getByRole('button', { name: 'Discard', exact: true }).click()
  await expect(page.getByTestId('settings')).toHaveCount(0)
  await expect(page.getByTestId('workspace-tab')).toBeVisible({ timeout: 15_000 })
  await expect(ask(page)).toHaveCount(0)

  const again = await openSettingsSection(page, 'connect')
  await expect(again.getByTestId('connect-device-name')).toHaveValue('My Laptop')
})

test('a palette move asks once, and a clean pane closes without asking', async ({ page }) => {
  const pane = await openConnect(page)
  await pane.getByTestId('settings-done').click()
  await expect(page.getByTestId('settings')).toHaveCount(0)
  await expect(ask(page)).toHaveCount(0)

  const again = await openSettingsSection(page, 'connect')
  await again.getByTestId('connect-device-name').fill('Half Typed')
  // 다른 절로 가는 것은 칸에 남는 일이라 묻지 않는다
  await again.getByTestId('settings-nav-appearance').click()
  await expect(ask(page)).toHaveCount(0)
  await pickTab(page, 'Routines', 'automations')
  await expect(ask(page)).toBeVisible()
  await expect(page.getByTestId('automations-tab')).toHaveCount(0)
  await ask(page).getByRole('button', { name: 'Discard', exact: true }).click()
  await expect(page.getByTestId('automations-tab')).toBeVisible({ timeout: 15_000 })
  await expect(ask(page)).toHaveCount(0)
  await expect(page.getByTestId('settings')).toHaveCount(0)
})
