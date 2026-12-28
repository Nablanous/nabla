// DeepSeek 을 처음 잇는 사람의 길(D880) - 한 줄 안에서 설치 · 키 · 켜기가 차례로 이어지고, 이미 넣은 키는 다시 묻지 않는다.
// 키만 있고 하네스가 없으면 이어진 것으로 보이지 않는다. 서버는 가짜이고 키는 시험이 정한 글이다.
import { test, expect } from './nablaTest.js'
import { pickProvider } from './frame.js'
import { FAKE_KEY, computer, inChat, install, saveKey } from './deepseekFixture.js'
import { engineStatus } from './engineFixture.js'
import { openSettings } from './settingsConnectFixtures.js'

test('a first-time person gets DeepSeek in one place: install, key, on', async ({ page }) => {
  const world = await computer(page)
  const box = await openSettings(page)
  await box.getByTestId('connect-add').click()
  const add = box.getByTestId('connect-add-pane')
  await expect(add.getByRole('region', { name: 'Coding agents' }).getByRole('button', { name: /DeepSeek/ })).toHaveText('DeepSeekChat')
  await expect(add.getByTestId('connect-tile-key-DEEPSEEK_API_KEY')).toHaveCount(0)      // 같은 회사가 두 번 서지 않는다
  await pickProvider(box, 'sub-deepseek')
  const row = box.getByTestId('connect-sub-deepseek')
  await install(row, world)

  // 다 깔리면 남은 일은 키 하나다. 저장하면 그 키를 확인하고 곧바로 켜진다
  await row.getByTestId('connect-sub-deepseek-action').click()
  await expect(row.getByTestId('install-card')).toHaveCount(0)
  await saveKey(row)
  await expect.poll(world.turnedOn).toEqual([{ distro: null, enabled: true }])
  expect(world.pc.checks).toBe(1)
  await expect(row.getByTestId('connect-sub-deepseek-switch')).toHaveAttribute('aria-checked', 'true')
  await expect(row.getByTestId('connect-sub-deepseek-meta')).toContainText('API key saved')
  await expect(row.getByTestId('connect-sub-deepseek-action')).toHaveCount(0)
  await expect(row.getByTestId('key-input')).toHaveCount(0)
  await expect(box.getByTestId('connect-pick-sub-deepseek')).toHaveCount(1)
  expect(world.writes.filter((w) => w.path === '/api/settings/api-keys')).toHaveLength(1)
  expect(await page.content()).not.toContain(FAKE_KEY)
})

test('with only a key it says the harness is missing, and never asks for that key again', async ({ page }) => {
  const world = await computer(page, { keySaved: true })
  const box = await openSettings(page)
  const pick = box.getByTestId('connect-pick-sub-deepseek')
  await expect(pick).toContainText('Not installed')
  await expect(box.getByTestId('connect-pick-key-DEEPSEEK_API_KEY')).toHaveCount(0)
  await pickProvider(box, 'sub-deepseek')
  const row = box.getByTestId('connect-sub-deepseek')
  await expect(row.getByTestId('connect-sub-deepseek-switch')).toHaveCount(0)
  await row.getByTestId('connect-sub-deepseek-action').click()
  await install(row, world)
  const next = row.getByTestId('connect-sub-deepseek-action')
  await expect(next).toHaveText('Turn on')
  await next.click()
  await expect.poll(world.turnedOn).toEqual([{ distro: null, enabled: true }])
  await expect(row.getByTestId('connect-sub-deepseek-meta')).toContainText('API key saved')
  await expect(row.getByTestId('key-input')).toHaveCount(0)
  expect(world.writes.filter((w) => w.path === '/api/settings/api-keys')).toEqual([])
})

test('a key DeepSeek refuses stops there and can be replaced', async ({ page }) => {
  const world = await computer(page, { installed: true, accepts: false })
  const box = await openSettings(page)
  await pickProvider(box, 'sub-deepseek')
  const row = box.getByTestId('connect-sub-deepseek')
  await row.getByTestId('connect-sub-deepseek-action').click()
  await saveKey(row)
  await expect(row.getByTestId('connect-key-wrong')).toContainText("DeepSeek didn't accept this key")
  expect(await row.innerText()).not.toContain('401')
  expect(world.turnedOn()).toEqual([])
  world.pc.accepts = true
  await row.getByTestId('key-replace-again').click()
  await saveKey(row)
  await expect.poll(world.turnedOn).toEqual([{ distro: null, enabled: true }])
  await expect(row.getByTestId('connect-key-wrong')).toHaveCount(0)
})

test('leaving while the key is checked turns nothing on', async ({ page }) => {
  const world = await computer(page, { installed: true })
  let answer = null
  const asked = new Promise((resolve) => { answer = resolve })
  await page.route('**/api/registry/providers/deepseek/models*', async (route) => { await asked; await route.fulfill({ json: { ok: true, models: ['deepseek-v4-pro'], error: null } }) })
  const box = await openSettings(page)
  await pickProvider(box, 'sub-deepseek')
  const row = box.getByTestId('connect-sub-deepseek')
  await row.getByTestId('connect-sub-deepseek-action').click()
  await saveKey(row)
  await expect(row.getByTestId('connect-key-check')).toBeVisible()
  await pickProvider(box, 'key-OPENAI_API_KEY')
  await expect(box.getByTestId('connect-key-OPENAI_API_KEY').getByTestId('key-input')).toBeVisible()
  answer()
  await page.waitForTimeout(300)
  await expect(box.getByTestId('connect-key-OPENAI_API_KEY').getByTestId('key-input')).toBeVisible()
  expect(world.turnedOn()).toEqual([])
  await pickProvider(box, 'sub-deepseek')
  await expect(box.getByTestId('connect-sub-deepseek-action')).toHaveText('Turn on')
})

test('an agent whose key is gone says so and asks for the key, not for a sign-in', async ({ page }) => {
  await computer(page, { added: true })
  const box = await openSettings(page)
  await expect(box.getByTestId('connect-pick-sub-deepseek')).toContainText('Key missing')
  await pickProvider(box, 'sub-deepseek')
  const row = box.getByTestId('connect-sub-deepseek')
  await expect(row.getByTestId('connect-sub-deepseek-action')).toHaveText('Add key')
  await row.getByTestId('connect-sub-deepseek-action').click()
  await saveKey(row)
  await expect(page.getByText('Saved the DeepSeek key')).toBeVisible()
  await expect(row.getByTestId('connect-sub-deepseek-meta')).toContainText('API key saved')
})

for (const [name, stuck] of [
  ['Nabla knows it cannot start', (why) => inChat({}, { code: 'cannot_start', message: why })],
  ['the engine tried to start it', (why) => inChat({ status: 'warning', message: why })],
]) {
  test(`DeepSeek says why it does not start, and is tried again: ${name}`, async ({ page }) => {
    await computer(page, { added: true, keySaved: true })
    const why = 'DeepSeek needs Node.js 26.13.1 or later.'
    let doc = stuck(why)
    let fresh = 0
    await page.route((url) => url.pathname === '/api/engine/status', (route) => route.fulfill({ json: engineStatus() }))
    await page.route((url) => url.pathname === '/api/engine/engines', (route) => route.fulfill({ json: doc }))
    await page.route('**/api/registry/roster/deepseek/status?fresh=1', (route) => { fresh += 1; doc = inChat({ status: 'unknown' }); return route.fallback() })
    const box = await openSettings(page)
    await expect(box.getByTestId('connect-pick-sub-deepseek')).toContainText("Can't start")
    await pickProvider(box, 'sub-deepseek')
    const problem = box.getByTestId('connect-sub-deepseek-problem')
    await expect(problem).toContainText(why)
    expect(fresh).toBe(0)
    await problem.getByRole('button', { name: 'Check again' }).click()
    await expect(problem).toHaveCount(0)                                               // 다시 해 보는 동안에는 앞의 까닭을 말하지 않는다
    expect(fresh).toBe(1)
    doc = stuck(why)
    await expect(problem).toContainText(why)                                           // 화면이 스스로 다시 읽어 그 결과를 말한다
    expect(fresh).toBe(1)
  })
}

test('Settings › API keys leads a saved DeepSeek key on to Chat', async ({ page }) => {
  await computer(page)
  const pane = await openSettings(page, 'keys')
  await pane.getByTestId('connect-key-DEEPSEEK_API_KEY-pill').click()
  const key = pane.getByTestId('connect-key-DEEPSEEK_API_KEY')
  await saveKey(key)
  await expect(key.getByTestId('connect-api-key-next')).toBeVisible()
  await key.getByTestId('key-use-in-chat').click()
  const box = page.getByTestId('agent-hub-setup')
  await expect(box.getByTestId('connect-pick-sub-deepseek')).toHaveAttribute('aria-current', 'true')
  await expect(box.getByTestId('connect-sub-deepseek-action')).toHaveText('Install')
})
