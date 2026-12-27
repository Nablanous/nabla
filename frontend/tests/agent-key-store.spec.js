// 에이전트 상세의 API key 칸은 Settings › Connections 와 같은 자리에 키를 둔다(D525) — HTTP 런타임은 OS 키링(`PUT /api/settings/api-keys` 의
// `store: "keyring"`), dsh 는 자기 자격증명 파일(`POST /api/registry/credentials`). 서버는 전부 가짜다 — 키링 · `.env` · 실제 키는 건드리지 않는다.
// 값은 지어낸 소문자 표지이고 응답에 싣지 않는다(서버도 돌려주지 않는다).
import { test, expect } from './nablaTest.js'
import { openAdvanced, openAgents, stubAgentsTab } from './agentsTab.js'

const VALUE = 'test-key-not-real-0000'
const HTTP = { id: 'band-api', name: 'Band API', runtime: 'openai_compat', engine: { model_id: 'band-model', api_key_env: 'BAND_API_KEY' } }
const DSH = { id: 'band-dsh', name: 'Band Dsh', runtime: 'dsh', engine: { preset: 'band', api_key_env: 'DEEPSEEK_API_KEY' } }
const MISSING = { installed: true, logged_in: null, key: 'missing' }
const PRESENT = { installed: true, logged_in: null, key: 'present' }

// 두 쓰기 문의 가짜 — 들어온 본문을 남기고, `secure` 가 정한 대로 답한다(기본 200 과 Windows 의 키링 이름)
async function stubKeyWrites(page, { secure = null } = {}) {
  const calls = { secure: [], credentials: [] }
  await page.route('**/api/settings/api-keys', (route) => {
    if (route.request().method() !== 'PUT') return route.fulfill({ json: { keys: [], secure_storage: { available: true, backend: 'windows', reason: null } } })
    calls.secure.push(route.request().postDataJSON())
    if (secure) return route.fulfill(secure)
    return route.fulfill({ json: { ok: true, changed: ['BAND_API_KEY'], keys: [], secure_storage: { available: true, backend: 'windows', reason: null } } })
  })
  await page.route('**/api/registry/credentials*', (route) => {
    if (route.request().method() !== 'POST') return route.fulfill({ json: { needed: true, configured: false } })
    calls.credentials.push(route.request().postDataJSON())
    return route.fulfill({ json: { ok: true, store: 'dsh', name: 'DEEPSEEK_API_KEY', path: 'C:\\Users\\someone\\.dsh\\.env', written: true, configured: true } })
  })
  return calls
}

async function openDetail(page, agent) {
  await openAgents(page)
  await page.locator(`.agent-card[data-agent-id="${agent.id}"]`).getByRole('button', { name: new RegExp(agent.name) }).first().click()
  await expect(page.getByRole('heading', { name: agent.name, exact: true })).toBeVisible()
  const state = (await openAdvanced(page, 'agent-connection')).getByTestId('agent-key-state')
  await state.getByRole('button', { name: /^(Add key|Replace)$/ }).click()
  return { row: page.getByTestId('agent-key-row'), state }
}

async function paste(row) {
  await row.getByPlaceholder('Paste the key value').fill(VALUE)
  await row.getByRole('button', { name: 'Save', exact: true }).click()
}

test('a key pasted in an HTTP agent\'s detail goes to the OS keyring through the Settings › Connections door, not to a .env file', async ({ page }) => {
  const tab = await stubAgentsTab(page, { roster: [HTTP], statuses: { 'band-api': MISSING } })
  const calls = await stubKeyWrites(page)
  const { row, state } = await openDetail(page, HTTP)
  await expect(state).toContainText('Missing')
  const reads = tab.statusUrls.length
  await paste(row)
  await expect(row.getByRole('status')).toHaveText('Saved in Windows Credential Manager')
  expect(calls.secure).toEqual([{ keys: { BAND_API_KEY: VALUE }, store: 'keyring' }])
  expect(calls.credentials).toEqual([])                                   // 옛 길(런타임의 `.env`)은 부르지 않는다
  await expect(row.getByPlaceholder('Paste the key value')).toHaveValue('')   // 값은 칸에 남지 않는다
  await expect.poll(() => tab.statusUrls.length).toBeGreaterThan(reads)  // 상태를 다시 읽어 Saved 가 되게 한다
  await expect(row).not.toContainText(VALUE)
})

test('when the keyring took the key but an old .env line stayed, the detail says so and treats the key as saved', async ({ page }) => {
  const left = "Saved in secure storage, but the old line in the .env file couldn't be removed. Delete it by hand."
  const tab = await stubAgentsTab(page, { roster: [HTTP], statuses: { 'band-api': MISSING } })
  const calls = await stubKeyWrites(page, { secure: { status: 409, json: { detail: left, code: 'old_copy_left' } } })
  const { row } = await openDetail(page, HTTP)
  const reads = tab.statusUrls.length
  await paste(row)
  await expect(row.getByRole('status')).toHaveText(left)
  await expect(row.getByPlaceholder('Paste the key value')).toHaveValue('')
  await expect.poll(() => tab.statusUrls.length).toBeGreaterThan(reads)
  expect(calls.credentials).toEqual([])
})

test('when secure storage cannot be used, the detail shows the reason and keeps the pasted value to try again', async ({ page }) => {
  const reason = 'Secure storage is not available on this computer'
  await stubAgentsTab(page, { roster: [HTTP], statuses: { 'band-api': MISSING } })
  const calls = await stubKeyWrites(page, { secure: { status: 503, json: { detail: reason } } })
  const { row } = await openDetail(page, HTTP)
  await paste(row)
  await expect(row.getByText("Couldn't save the key — secure storage is not available on this computer")).toBeVisible()
  await expect(row.getByPlaceholder('Paste the key value')).toHaveValue(VALUE)
  expect(calls.credentials).toEqual([])                                   // `.env` 로 떨어지는 길은 없다
})

test('a dsh agent\'s key still goes to its own credential file, the one dsh reads', async ({ page }) => {
  await stubAgentsTab(page, { roster: [DSH], statuses: { 'band-dsh': MISSING } })
  const calls = await stubKeyWrites(page)
  const { row } = await openDetail(page, DSH)
  await paste(row)
  await expect(row.getByRole('status')).toHaveText('Saved')
  expect(calls.credentials).toEqual([{ runtime: 'dsh', name: 'DEEPSEEK_API_KEY', value: VALUE }])
  expect(calls.secure).toEqual([])
})

// 공백뿐인 값은 어느 문으로도 가지 않는다 - 두 문 모두 빈 값을 끊기로 읽어 이미 있는 키를 지운다(#293 리뷰). 앞뒤 공백은 걷고 보낸다
test('a value of only spaces never reaches either door, so a saved key stays, and spaces around a key are trimmed', async ({ page }) => {
  const tab = await stubAgentsTab(page, { roster: [HTTP, DSH], statuses: { 'band-api': PRESENT, 'band-dsh': PRESENT } })
  const calls = await stubKeyWrites(page)
  for (const agent of [HTTP, DSH]) {
    const { row, state } = await openDetail(page, agent)
    await expect(state).toContainText('Saved')
    await row.getByPlaceholder('Replace value…').fill('   ')
    await expect(row.getByRole('button', { name: 'Save', exact: true })).toBeDisabled()
    await expect(state).toContainText('Saved')
  }
  expect(calls.secure).toEqual([])
  expect(calls.credentials).toEqual([])
  const { row } = await openDetail(page, HTTP)
  const reads = tab.statusUrls.length
  await row.getByPlaceholder('Replace value…').fill(`  ${VALUE}  `)
  await row.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(row.getByRole('status')).toHaveText('Saved in Windows Credential Manager')
  expect(calls.secure).toEqual([{ keys: { BAND_API_KEY: VALUE }, store: 'keyring' }])
  await expect.poll(() => tab.statusUrls.length).toBeGreaterThan(reads)
})
