// Settings 와 Agent Hub › Providers 의 겉(다듬기) - 재서 잠근다. 작은 제목이 묶음마다 같고, 줄 끝의 스위치 · 링크가 한 선에 서며, Settings 칸은 Esc 안내 띠 없이도 Esc 로 닫힌다.
// D670 - 옛 한 창의 구독 · 개인 에이전트 · 설치된 도구는 Agent Hub › Connect agents, API 키 · 승인은 Settings 의 절이다.
// 연결 · 키 · 카탈로그는 스텁이다(settingsConnectFixtures). 실제 계정 · 키 · 에이전트를 건드리지 않는다. 승인 설정은 표본 인스턴스의 값을 읽기만 한다.
import { test, expect } from './nablaTest.js'
import { openConnectAdvanced } from './frame.js'
import { CATALOG, openSettings, stubConnect } from './settingsConnectFixtures.js'

test.use({ viewport: { width: 1280, height: 4000 } })

async function open(page) {
  await stubConnect(page)
  const dialog = await openSettings(page)
  await openConnectAdvanced(dialog)
  return dialog
}

test('sub-headings read the same in every group', async ({ page }) => {
  const dialog = await open(page)
  await dialog.getByTestId('connect-add').click()                                  // 묶음의 제목은 더하기 칸의 타일 위에 선다(D760)
  const pane = dialog.getByTestId('connect-add-pane')
  const heads = ['Coding agents', 'Personal agents', 'API keys'].map((name) => pane.getByRole('heading', { name, exact: true }))
  const look = (locator) => locator.evaluate((el) => { const s = getComputedStyle(el); return [s.fontSize, s.fontWeight, s.color] })
  const first = await look(heads[0])
  for (const head of heads) expect(await look(head)).toEqual(first)
  // Advanced 안의 제목끼리 같은 위계다. 상세 칸의 묶음 제목은 Agent Hub 의 다른 상세와 같은 14px 이고, Settings 의 묶음 제목은 15px 다
  const advanced = await openConnectAdvanced(dialog)
  const installed = await look(advanced.getByRole('heading', { name: 'Installed', exact: true }))
  expect(await look(advanced.getByRole('heading', { name: 'Available to install', exact: true }))).toEqual(installed)
  // Settings › API keys 는 절 머리가 그 이름이라 묶음 제목을 되풀이하지 않는다
  const keys = await openSettings(page, 'keys')
  await expect(keys.getByRole('heading', { name: 'API keys', exact: true })).toHaveCount(1)
  await expect(keys.getByTestId('connect-api-keys').getByRole('heading')).toHaveCount(0)
})

// D769 - Providers 의 두 칸은 Studio 처럼 머리 아래를 끝까지 채운다(가운데로 떠 있는 상자가 아니다). 왼쪽 목록과 상세가 저마다 구른다
test('Providers fills the screen under its header, and its two panes scroll on their own', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 720 })
  const dialog = await open(page)
  const setup = await dialog.boundingBox()
  const panes = await dialog.getByTestId('connect-panes').boundingBox()
  expect(Math.abs(panes.x - setup.x)).toBeLessThanOrEqual(1)
  expect(Math.abs(panes.x + panes.width - setup.x - setup.width)).toBeLessThanOrEqual(1)
  expect(Math.abs(panes.y + panes.height - setup.y - setup.height)).toBeLessThanOrEqual(1)
  const list = await dialog.getByTestId('connect-list').boundingBox()
  await dialog.getByTestId('available-agent').last().scrollIntoViewIfNeeded()
  expect(await dialog.getByTestId('connect-list').boundingBox()).toEqual(list)
  await expect(dialog.getByTestId('agent-hub-setup-back')).toBeInViewport()
})

test('row menus and switches end on the same line, whichever row they are in', async ({ page }) => {
  const dialog = await open(page)
  const catalog = dialog.getByTestId('agent-catalog')
  await expect(catalog.getByTestId('installed-agent').first()).toBeVisible()
  const rightOf = async (locator) => { const box = await locator.boundingBox(); return box.x + box.width }
  const more = catalog.getByRole('button', { name: /^More actions for/ })          // 공식 사이트 · 기본으로 정하기는 줄 끝의 ⋯ 다(D769)
  const edges = new Set()
  for (const button of await more.all()) edges.add(Math.round(await rightOf(button)))
  expect(edges.size).toBe(1)
  // 승인의 위험 범주 스위치는 설정 묶음의 줄이다(플랫폼 N7) - 넷이 한 선에서 끝나고, 그 선은 묶음의 끝이다(D769 - 묶음에 카드의 테와 안쪽 여백이 없다)
  await page.goto('/#settings/approvals')
  const approvals = page.getByTestId('approvals-settings')
  const card = approvals.getByTestId('approval-categories')
  const deletion = approvals.getByRole('switch', { name: 'Deletion' })
  await expect(deletion).toBeVisible()
  const ends = new Set()
  for (const name of ['Deletion', 'External sending', 'Payments', 'Credential use']) ends.add(Math.round(await rightOf(approvals.getByRole('switch', { name }))))
  expect(ends.size).toBe(1)
  expect(Math.abs((await rightOf(card)) - (await rightOf(deletion)))).toBeLessThanOrEqual(1)
  expect(Math.abs((await rightOf(card)) - (await rightOf(approvals)))).toBeLessThanOrEqual(1)
})

test('there is no Esc footer, and Esc and Done still close the pane', async ({ page }) => {
  await stubConnect(page)
  await page.goto('/#settings/account')
  const pane = page.getByTestId('settings')
  await expect(pane).toBeVisible()
  await expect(pane.getByText('to close', { exact: false })).toHaveCount(0)
  await expect(pane.getByRole('button', { name: 'Done', exact: true })).toHaveAttribute('title', 'Close Settings (Esc)')
  await page.keyboard.press('Escape')
  await expect(pane).toHaveCount(0)
})

test('an installed agent is turned on with a switch at the end of its row', async ({ page }) => {
  const dialog = await open(page)
  const row = dialog.getByTestId('installed-agent').first()
  await expect(row.getByRole('switch')).toHaveAccessibleName(/enabled$/)
  await expect(row.getByRole('checkbox')).toHaveCount(0)
})

test('using the keyboard or pointer toggles an installed agent exactly once', async ({ page }) => {
  const { writes } = await stubConnect(page, { onWrite: ({ path }) => (path.startsWith('/api/agent-catalog') ? { json: CATALOG } : null) })
  const dialog = await openSettings(page)
  await openConnectAdvanced(dialog)
  const row = dialog.getByTestId('installed-agent').first()
  await row.getByRole('switch').focus()
  await page.keyboard.press('Space')
  await expect.poll(() => writes.filter((w) => w.path.startsWith('/api/agent-catalog')).length).toBe(1)
  // 스위치 자체를 눌러도 한 번이다
  await row.getByRole('switch').click()
  await expect.poll(() => writes.filter((w) => w.path.startsWith('/api/agent-catalog')).length).toBe(2)
})

test('embedded sections omit duplicate headings and Approvals keeps its rows in three groups', async ({ page }) => {
  await stubConnect(page)
  const look = (locator) => locator.evaluate((el) => { const s = getComputedStyle(el); return [s.fontSize, s.fontWeight, s.color] })

  for (const [id, title, bodyTestId] of [
    ['appearance', 'Appearance', 'appearance'],
    ['approvals', 'Approvals', 'approvals-settings'],
    ['memory', 'Memory', 'settings-memory-browser'],
    ['browser', 'Browser', 'browser-settings'],
  ]) {
    await page.goto(`/#settings/${id}`)
    await expect(page.getByTestId('settings-section-head').getByRole('heading', { level: 2 })).toHaveText(title)
    const body = page.getByTestId(bodyTestId)
    await expect(body).toBeVisible()
    await expect(body.getByText(title, { exact: true })).toHaveCount(0)
  }

  await page.goto('/#settings/approvals')
  const approvals = page.getByTestId('approvals-settings')
  for (const testId of ['approval-mode-group', 'approval-categories', 'approval-rules']) {
    await expect(approvals.getByTestId(testId)).toHaveClass(/\bsettings-group\b/)
  }
  // 두 값은 절의 이름 바로 아래에 제목 없이 선다 - 같은 말을 두 번 하지 않는다
  await expect(approvals.getByTestId('approval-mode-group').locator('.settings-row-title')).toHaveText(['Mode', 'Wait for an answer'])
  await expect(approvals.getByRole('heading', { level: 3 })).toHaveText(['Risk categories', 'Custom rules'])
  const heads = ['Risk categories', 'Custom rules']
    .map((name) => approvals.getByRole('heading', { level: 3, name, exact: true }))
  const first = await look(heads[0])
  for (const head of heads) expect(await look(head)).toEqual(first)
})
