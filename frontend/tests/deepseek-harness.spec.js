// DeepSeek 을 처음 잇는 사람의 길(D880) - 한 줄 안에서 설치 · 키 · 켜기가 차례로 이어지고, 이미 넣은 키는 다시 묻지 않는다.
// 키만 있고 하네스가 없으면 이어진 것으로 보이지 않는다. 서버는 가짜이고 키는 시험이 정한 글이다.
import { test, expect } from './nablaTest.js'
import { pickProvider } from './frame.js'
import { CATALOG, KEYS, ROSTER, STATUSES, openSettings, stubConnect } from './settingsConnectFixtures.js'
import { stubSetup } from './setup-terminal.js'

const FAKE_KEY = 'sk-TEST-only-not-a-real-key-88d0'
const INSTALL = 'npm install -g @deepseek-ai/dsh'
const SITE = 'https://github.com/deepseek-ai/deepseek-harness'
const DSH = { id: 'dsh', name: 'DeepSeek', location: 'Windows', distro: null, binary: 'dsh', path: 'C:/tools/dsh.cmd', agent_id: null, website: SITE,
  enabled: false, default: false, works_in: 'chat_only', agents: [] }
const AGENT = { id: 'deepseek', name: 'DeepSeek', harness_id: 'dsh', runtime: 'cli', enabled: true }
const keysWith = (configured) => ({ ...KEYS, keys: KEYS.keys.map((row) => (row.env === 'DEEPSEEK_API_KEY'
  ? { ...row, configured, source: configured ? 'keyring' : null, masked: null, models: ['deepseek-api'] } : row)) })

/** 이 PC 의 판 하나 - `installed` 를 바꾸면 다음 설치 표가 그것을 싣고, 켜기가 등록을 만든다. `accepts` 가 거짓이면 공급자가 그 키를 받지 않는다 */
async function computer(page, { installed = false, keySaved = false, added = false, accepts = true } = {}) {
  const pc = { installed: installed || added, added, accepts, checks: 0 }
  const catalog = () => ({ ...CATALOG, installed: pc.installed ? [...CATALOG.installed, { ...DSH, agent_id: pc.added ? 'deepseek' : null, enabled: pc.added }] : CATALOG.installed,
    available: pc.installed ? CATALOG.available.filter((row) => row.id !== 'dsh') : CATALOG.available })
  const { writes, state } = await stubConnect(page, {
    keys: keysWith(keySaved),
    statuses: { ...STATUSES, deepseek: { id: 'deepseek', installed: true, logged_in: keySaved, login_available: false,
      snapshot: { auth: { status: keySaved ? 'authenticated' : 'unauthenticated', source: 'harness_key' } } } },
    onWrite: ({ method, path, body, state: s }) => {
      if (method === 'PUT' && path === '/api/settings/api-keys') {
        const [[name, value]] = Object.entries(body.keys)
        s.keys.keys = s.keys.keys.map((row) => (row.env === name ? { ...row, configured: Boolean(value), source: value ? 'keyring' : null } : row))
        const saved = Boolean(value)
        s.statuses.deepseek = { ...s.statuses.deepseek, logged_in: saved, snapshot: { auth: { status: saved ? 'authenticated' : 'unauthenticated', source: 'harness_key' } } }
        return { json: { ok: true, changed: [name], keys: s.keys.keys, secure_storage: s.keys.secure_storage } }
      }
      if (method === 'PUT' && path === '/api/agent-catalog/dsh/enabled') {
        pc.added = body.enabled
        return { json: catalog() }
      }
      return null
    },
  })
  await page.route(/\/api\/agent-catalog(\?.*)?$/, (route) => route.fulfill({ json: catalog() }))
  await page.route(/\/api\/registry\/roster(\?.*)?$/, (route) => route.fulfill({ json: pc.added ? [...ROSTER, AGENT] : ROSTER }))
  await page.route('**/api/registry/providers/deepseek/models*', (route) => {
    pc.checks += 1
    return route.fulfill({ json: pc.accepts ? { ok: true, models: ['deepseek-v4-pro'], error: null } : { ok: false, models: [], error: 'api 401' } })
  })
  const setup = await stubSetup(page, { offers: { dsh: { harness_id: 'dsh', name: 'DeepSeek', install: INSTALL } } })
  const turnedOn = () => writes.filter((w) => w.path === '/api/agent-catalog/dsh/enabled').map((w) => w.body)
  return { pc, setup, state, writes, turnedOn }
}

async function install(box, { pc, setup }) {
  const card = box.getByTestId('install-card')
  await card.getByText('Command', { exact: true }).click()
  await expect(card.getByTestId('install-command')).toContainText(INSTALL)          // 누르기 전에 명령이 그대로 보인다
  expect(setup.opened).toEqual([])
  await card.getByTestId('install-run').click()
  await expect.poll(() => setup.opened.map((o) => [o.id, o.body.action])).toEqual([['dsh', 'install']])
  await expect.poll(() => Boolean(setup.ws)).toBe(true)
  pc.installed = true
  setup.versions.dsh = '0.3.0'
  setup.exit(0)
}

async function saveKey(box, value = FAKE_KEY) {
  const input = box.getByTestId('key-input')
  await expect(input).toBeFocused()
  await input.fill(value)
  await box.getByTestId('key-save').click()
}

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
