// 에이전트 Nostr 신원(D589)의 화면 — 가짜 백엔드 판(PRD §13.4). 신원 라우트를 모두 스텁하고 실제 키링 · 백엔드 신원을 건드리지 않는다.
// 진짜 mock 인스턴스로 흐름을 잇는 판은 `agent-identity-e2e.spec.js` 다(NABLA_MOCK_E2E=1 일 때만 돈다).
// 잰다: Identity 구역의 줄(Nostr · Status · Backup · Technical details), 상태마다의 문장과 단추, 백업 창의 암호 규칙과 두 경고, 되살리기 창이 날
// nsec 를 보내기 전에 막는 것, 바꾸기 · 지우기의 id 확인, Settings › Agent identities 의 대상 수 · 지워진 에이전트 줄, Remove agent 창의 한 줄.
import { test, expect } from './nablaTest.js'
import { FAKE_NPUB, identityView, openAdvanced, openAgents, stubAgentsTab } from './agentsTab.js'
import { railItem } from './frame.js'

const SCOUT = { id: 'scout', name: 'Scout', runtime: 'cli', source: 'user', engine: { command: 'scout' } }
const READY = { installed: true, logged_in: true, login_available: false, key: 'not_needed',
  readiness: { state: 'ready', reason: 'checked just now', source: 'login', at: null } }

async function stubOverview(page) {
  await page.route('**/api/notifications', (r) => r.fulfill({ json: {
    channels: [], subscriptions: { agent: {}, routine: {} }, events: { agent: ['run_failed'] }, defaults: { agent: ['run_failed'] }, kinds: ['slack'] } }))
  await page.route('**/api/skills?*', (r) => r.fulfill({ json: { skills: [], tags: [] } }))
  await page.route('**/api/evals', (r) => r.fulfill({ json: { evals: [] } }))
  await page.route('**/api/repository-bundles', (r) => r.fulfill({ json: { bundles: [] } }))
}

// 한 줄 읽기를 그 시험의 상태로 — `writes` 에 쓰기 요청(메서드 · 경로 · 본문)을 남긴다
async function stubOne(page, view, handlers = {}) {
  const writes = []
  await page.route('**/api/agent-identities/roster/scout**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (request.method() === 'GET') return route.fulfill({ json: view, headers: { 'Cache-Control': 'no-store' } })
    const body = request.postData() ? JSON.parse(request.postData()) : null
    writes.push({ method: request.method(), path: url.pathname + url.search, body })
    const action = url.pathname.split('/')[5] || (request.method() === 'DELETE' ? 'delete' : 'create')
    const answer = handlers[action]
    return answer ? route.fulfill(answer(body, url)) : route.fulfill({ status: 404, json: { detail: 'not stubbed' } })
  })
  await page.route('**/api/agent-identities/restore', async (route) => {
    writes.push({ method: 'POST', path: '/api/agent-identities/restore', body: JSON.parse(route.request().postData() || 'null') })
    const answer = handlers.restore
    return answer ? route.fulfill(answer()) : route.fulfill({ status: 404, json: { detail: 'not stubbed' } })
  })
  return writes
}

async function openScout(page) {
  await openAgents(page)
  await page.locator('.agent-card').filter({ hasText: 'Scout' }).getByRole('button', { name: 'Scout' }).click()
  await expect(page.getByRole('heading', { level: 1, name: 'Scout', exact: true })).toBeVisible()
  return openAdvanced(page, 'agent-identity-card')
}

async function setup(page, view, handlers, agent = SCOUT) {
  await stubOverview(page)
  await stubAgentsTab(page, { roster: [agent], statuses: { scout: READY } })
  return stubOne(page, view, handlers)
}

test('the Identity section shows the npub, copy, backup state and technical details', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await setup(page, identityView('roster', 'scout'))
  const section = await openScout(page)
  await expect(section.getByTestId('agent-identity-npub')).toContainText('Nostr')
  await expect(section.getByTestId('agent-identity-npub')).toContainText(`${FAKE_NPUB.slice(0, 12)}…${FAKE_NPUB.slice(-6)}`)
  await expect(section.getByTestId('agent-identity-backup')).toHaveText('Not backed up')
  await expect(section.getByTestId('agent-identity-backup')).toHaveClass(/text-warn/)
  await expect(section.getByTestId('agent-identity-actions').getByRole('button')).toHaveText(['Back up key…', 'Replace key…', 'Delete key…'])
  await section.getByTestId('agent-identity-copy').click()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(FAKE_NPUB)
  await section.getByText('Technical details').click()
  await expect(section.getByTestId('agent-identity-hex')).toHaveText('1'.repeat(64))
  await expect(section.getByTestId('agent-identity-seq')).toHaveText('1')
  await expect(section.getByTestId('agent-identity-store')).toHaveText('Windows Credential Manager')
  expect(await page.content()).not.toMatch(/nsec1[02-9ac-hj-np-z]{20}/i)
})

for (const [state, extra, line, buttons] of [
  ['unavailable', { npub: null, pubkey: null, seq: null, store: null }, 'Secure storage is not available on this computer', ['Create identity']],
  ['key_missing', {}, "This computer doesn't have this agent's key.", ['Restore from backup…', 'Replace key…', 'Delete key…']],
  ['mismatch', {}, "The key on this computer doesn't match this identity", ['Restore from backup…', 'Replace key…', 'Delete key…']],
  ['moved', {}, 'The data folder moved. Reconnect the key', ['Reconnect key', 'Restore from backup…', 'Delete key…']],
  ['orphaned', { agent_exists: true }, 'An earlier agent with this ID had this identity', ['Use the previous identity', 'Create a new identity']],
]) {
  test(`the ${state} state says what is wrong and offers its own fixes`, async ({ page }) => {
    await setup(page, identityView('roster', 'scout', { state, ...extra }))
    const section = await openScout(page)
    await expect(section.getByTestId('agent-identity-state')).toHaveText(line)
    await expect(section.getByTestId('agent-identity-actions').getByRole('button')).toHaveText(buttons)
  })
}

test('the backup dialog keeps Create backup off until the passphrases agree, warns twice and shows only the encrypted backup', async ({ page }) => {
  const backup = 'ncryptsec1' + 'q'.repeat(152)
  const writes = await setup(page, identityView('roster', 'scout'), {
    export: (body) => ({ json: { format: 'ncryptsec', kind: 'roster', id: 'scout', npub: FAKE_NPUB, ncryptsec: backup, log_n: body.log_n },
      headers: { 'Cache-Control': 'no-store' } }),
  })
  const section = await openScout(page)
  await section.getByRole('button', { name: 'Back up key…' }).click()
  const dialog = page.getByTestId('identity-backup-dialog')
  await expect(dialog.getByLabel('Passphrase', { exact: true })).toHaveAttribute('type', 'password')
  await expect(dialog.getByLabel('Repeat passphrase')).toHaveAttribute('type', 'password')
  await expect(dialog.getByTestId('identity-backup-warnings')).toContainText("Don't post this backup on Nostr relays")
  await expect(dialog.getByTestId('identity-backup-warnings')).toContainText("can't be opened")
  const create = dialog.getByTestId('identity-backup-create')
  await dialog.getByLabel('Passphrase', { exact: true }).fill('too short')
  await expect(create).toBeDisabled()
  await expect(dialog.getByTestId('identity-passphrase-problem')).toHaveText('Use a passphrase of at least 12 characters')
  await dialog.getByLabel('Passphrase', { exact: true }).fill('a long enough passphrase')
  await dialog.getByLabel('Repeat passphrase').fill('a long enough passphrasE')
  await expect(create).toBeDisabled()
  await dialog.getByLabel('Repeat passphrase').fill('a long enough passphrase')
  await expect(create).toBeEnabled()
  await create.click()
  await expect(dialog.getByTestId('identity-backup-text')).toHaveValue(backup)
  expect(writes).toEqual([{ method: 'POST', path: '/api/agent-identities/roster/scout/export', body: { passphrase: 'a long enough passphrase', log_n: 16 } }])
  await expect(dialog.getByLabel('Passphrase', { exact: true })).toHaveCount(0)            // 암호 칸은 만든 뒤 사라진다
})

test('restore refuses a pasted secret key before anything is sent and stays open on a wrong passphrase', async ({ page }) => {
  const writes = await setup(page, identityView('roster', 'scout', { state: 'key_missing' }), {
    restore: () => ({ status: 400, json: { detail: 'The passphrase does not open this backup' } }),
  })
  const section = await openScout(page)
  await section.getByRole('button', { name: 'Restore from backup…' }).click()
  const dialog = page.getByTestId('identity-restore-dialog')
  await dialog.getByTestId('identity-restore-text').fill('nsec1' + 'q'.repeat(58))
  await dialog.getByTestId('identity-restore-passphrase').fill('a long enough passphrase')
  await dialog.getByTestId('identity-restore-submit').click()
  await expect(dialog.getByTestId('identity-restore-error')).toHaveText('This is a secret key. Nabla never asks for one.')
  expect(writes).toEqual([])
  await dialog.getByTestId('identity-restore-text').fill('ncryptsec1' + 'q'.repeat(152))
  await dialog.getByTestId('identity-restore-submit').click()
  await expect(dialog.getByTestId('identity-restore-error')).toContainText("Couldn't restore the key — the passphrase does not open this backup")
  expect(writes.map((w) => [w.path, w.body.kind, w.body.subject_id])).toEqual([['/api/agent-identities/restore', 'roster', 'scout']])
})

test('replacing the key asks for the agent id and shows the new identity', async ({ page }) => {
  const writes = await setup(page, identityView('roster', 'scout'), {
    rotate: (body) => (body.confirm === 'scout'
      ? { json: identityView('roster', 'scout', { seq: 2, npub: 'npub1' + 'p'.repeat(58), history: [{ npub: FAKE_NPUB, reason: 'rotated', pubkey: '1'.repeat(64) }] }) }
      : { status: 400, json: { detail: "Type the agent's id to confirm" } }),
  })
  const section = await openScout(page)
  await section.getByRole('button', { name: 'Replace key…' }).click()
  const ask = page.getByTestId('identity-typed-confirm')
  await expect(ask).toContainText('no standard key migration')
  await expect(ask).toContainText('Type scout to confirm')
  const ok = ask.getByTestId('identity-typed-confirm-ok')
  await expect(ok).toBeDisabled()
  await ask.getByTestId('identity-typed-confirm-input').fill('Scout')
  await expect(ok).toBeDisabled()                                             // 글자까지 같아야 켜진다
  await ask.getByTestId('identity-typed-confirm-input').fill('scout')
  await ok.click()
  await expect(section.getByTestId('agent-identity-npub')).toContainText('npub1ppppppp')
  expect(writes).toEqual([{ method: 'POST', path: '/api/agent-identities/roster/scout/rotate', body: { confirm: 'scout' } }])
})

test('the Remove agent dialog says the identity stays on this computer', async ({ page }) => {
  await setup(page, identityView('roster', 'scout'), undefined, { ...SCOUT, agent_class: 'custom' })
  await openScout(page)
  await page.getByRole('button', { name: 'More actions for this agent' }).click()
  await page.getByRole('menuitem', { name: /Remove agent/ }).click()
  await expect(page.getByTestId('agent-remove-identity-note')).toHaveText('Its Nostr identity stays on this computer until you delete it in Settings › Agent access.')
})

test('Settings lists the identities that exist, creates the missing ones, and lets you back up or delete a removed agent\'s key', async ({ page }) => {
  await stubOverview(page)
  await stubAgentsTab(page, { roster: [SCOUT], statuses: { scout: READY } })
  const listing = { available: true, store: 'windows', identities: [
    identityView('roster', 'scout'),
    { ...identityView('roster', 'critic'), state: 'none', npub: null, pubkey: null, seq: null },
    identityView('platform', 'del'),
    { ...identityView('roster', 'ghost'), state: 'orphaned', agent_exists: false },
  ] }
  const posts = []
  await page.route('**/api/agent-identities', (r) => r.fulfill({ json: listing }))
  await page.route('**/api/agent-identities/create-missing', (r) => { posts.push('create-missing'); return r.fulfill({ json: { results: [{ kind: 'roster', id: 'critic', result: 'created', npub: FAKE_NPUB }] } }) })
  await page.goto('/')
  await railItem(page, 'Settings').click()                      // 레일의 톱니 - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  await page.getByTestId('settings-nav-agent-access').click()   // D670 - 절마다 따로 보인다
  const section = page.getByRole('dialog', { name: 'Settings' }).getByTestId('agent-identities')
  await expect(section.getByTestId('agent-identity-row')).toHaveCount(3)            // 신원이 아직 없는 에이전트는 줄이 없다(D769)
  await expect(section.locator('[data-subject="roster/critic"]')).toHaveCount(0)
  await expect(section.locator('[data-subject="platform/del"]')).toContainText('Del')
  const ghost = section.locator('[data-subject="roster/ghost"]')
  await expect(ghost).toContainText('The agent was removed. The key is kept until you delete it')
  await expect(ghost.getByRole('button', { name: 'Copy public key' })).toBeVisible()
  await expect(ghost.getByRole('button', { name: 'Back up key…' })).toBeVisible()
  await expect(ghost.getByRole('button', { name: 'Delete key…' })).toBeVisible()
  await expect(section.getByTestId('agent-identities-create-all')).toHaveAttribute('title', '1 agent has none yet')
  await section.getByTestId('agent-identities-create-all').click()
  await expect(section.getByRole('status')).toHaveText('Created 1')
  expect(posts).toEqual(['create-missing'])
})
