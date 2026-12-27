// 에이전트 Nostr 신원(D589)의 E2E — 진짜 mock 인스턴스 판(PRD §13.3 · §13.4). 가짜 백엔드 판은 `agent-identity.spec.js` 다.
//
// 이 PC 의 진짜 OS 키링(Windows Credential Manager)에 그 인스턴스의 임시 데이터 뿌리 `root_id` 아래로만 쓴다. 그래서 `NABLA_MOCK_E2E=1` 과
// `NABLA_IDENTITY_E2E=1` 이 둘 다 있을 때만 돈다 — 흐름 사이의 손질(키링 칸 지우기 · 뿌리 옮기기 · 두 번째 인스턴스)과 끝의 정리(대상 0 건)를 하는 러너가
// 둘을 켠다. 아무 mock 실행에 끼면 그 뿌리의 칸이 키링에 남는다.
// 흐름마다 test 하나이고 이름이 `E<n>:` 으로 시작한다(`--grep "E1:"` 은 `E10:` 을 고르지 않는다). 한 인스턴스의 상태를 이어 쓰므로 `--workers=1` 이다.
// 증거(스크린샷 · DOM 덤프 · 브라우저 저장소 덤프 · API 답 · 내려받은 백업)는 `NABLA_IDENTITY_E2E_OUT` 에 쌓는다 — Playwright 는 test-results 를 실행마다 비운다.
// 키링 확인은 대상 이름만 센다(`cmdkey /list` — 값을 보이지 않는다). 비밀 꼴(nsec1…)은 DOM 덤프 · 기록 · 감사에서 0 건이어야 한다.
import { test, expect } from './nablaTest.js'
import { execFileSync } from 'node:child_process'
import { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { openAdvanced } from './agentsTab.js'
import { railItem } from './frame.js'

const ON = process.env.NABLA_MOCK_E2E === '1' && process.env.NABLA_IDENTITY_E2E === '1'
const ROOT = process.env.NABLA_ROOT || ''
const OUT = process.env.NABLA_IDENTITY_E2E_OUT || 'test-results/agent-identity-e2e'
const RID = process.env.NABLA_IDENTITY_E2E_RID || ''
const OLD_RID = process.env.NABLA_IDENTITY_E2E_OLD_RID || ''
const PASSPHRASE = 'e2e passphrase 0414 identity'
const NSEC = /nsec1[02-9ac-hj-np-z]{20,}/i
const SCOUT = { id: 'scout', name: 'Scout', runtime: 'cli', source: 'user', engine: { command: 'scout-e2e-missing' } }

test.describe.configure({ mode: 'serial' })
test.skip(!ON, 'needs NABLA_MOCK_E2E=1 and NABLA_IDENTITY_E2E=1 (the identity E2E runner cleans the keyring afterwards)')
test.use({ viewport: { width: 1440, height: 900 }, acceptDownloads: true })

function out(name) {
  mkdirSync(OUT, { recursive: true })
  return join(OUT, name)
}
function save(name, value) {
  writeFileSync(out(name), typeof value === 'string' ? value : JSON.stringify(value, null, 2), 'utf8')
}
async function shot(page, name) {
  await page.screenshot({ path: out(`${name}.png`) })
  const html = await page.content()
  writeFileSync(out(`${name}.html`), html, 'utf8')
  const storage = await page.evaluate(() => ({ local: { ...localStorage }, session: { ...sessionStorage } }))
  writeFileSync(out(`${name}.storage.json`), JSON.stringify(storage), 'utf8')
  expect(NSEC.test(html), `${name}: a secret-key-shaped text is in the DOM`).toBe(false)
  expect(NSEC.test(JSON.stringify(storage)), `${name}: a secret-key-shaped text is in browser storage`).toBe(false)
}
// 같은 출처의 브라우저 fetch — 세션 쿠키 · Origin · Fetch Metadata 가 사람의 화면과 같다
async function api(page, method, path, body = undefined) {
  return page.evaluate(async ({ method, path, body }) => {
    const r = await fetch(path, { method, headers: { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) })
    let json = null
    try { json = await r.json() } catch { /* 본문 없음 */ }
    return { status: r.status, json, cache: r.headers.get('cache-control') }
  }, { method, path, body })
}
function targets(rid = RID) {
  const text = execFileSync('cmdkey', ['/list'], { encoding: 'utf8' })
  return text.split(/\r?\n/).map((line) => line.trim()).filter((line) => line.includes(`nabla:${rid}:`))
}
const slot = (rid, agent, field) => targets(rid).filter((line) => line.endsWith(`nabla:${rid}:${agent}:_identity:${field}`))
function record(kind, id) {
  return JSON.parse(readFileSync(join(ROOT, 'config', 'agent-identity', kind, `${id}.json`), 'utf8'))
}
function audit() {
  const dir = join(ROOT, 'audit')
  if (!existsSync(dir)) return []
  return readdirSync(dir).filter((f) => f.endsWith('.jsonl'))
    .flatMap((f) => readFileSync(join(dir, f), 'utf8').split('\n').filter(Boolean)).map((line) => JSON.parse(line))
}
const auditCount = (kind, needle = '') => audit().filter((row) => row.kind === kind && JSON.stringify(row).includes(needle)).length

async function openAgent(page, name) {
  await page.goto('/')
  await page.locator('aside').getByRole('button', { name: 'Agent Hub', exact: true }).click()
  const card = page.locator('.agent-card').filter({ hasText: name })
  await expect(card).toHaveCount(1, { timeout: 30_000 })
  await card.getByRole('button', { name }).first().click()
  await expect(page.getByRole('heading', { level: 1, name, exact: true })).toBeVisible()
  const section = await openAdvanced(page, 'agent-identity-card')           // 상세의 Advanced 안에 접힌 묶음이다 - 펴는 것이 첫 읽기다(D724)
  await section.scrollIntoViewIfNeeded()
  return section
}
async function openSettingsIdentities(page) {
  await page.goto('/')
  await railItem(page, 'Settings').click()                          // 레일의 톱니 - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  const section = page.getByRole('dialog', { name: 'Settings' }).getByTestId('agent-identities')
  await section.scrollIntoViewIfNeeded()
  await expect(section.getByTestId('agent-identity-list')).toBeVisible({ timeout: 15_000 })
  return section
}
async function removeAgent(page, name) {
  await openAgent(page, name)
  await page.getByRole('button', { name: 'More actions for this agent' }).click()
  await page.getByRole('menuitem', { name: /Remove agent/ }).click()
  return page.getByTestId('agent-remove-confirm')
}
async function backupFrom(page, dialog, file) {
  await dialog.getByLabel('Passphrase', { exact: true }).fill(PASSPHRASE)
  await dialog.getByLabel('Repeat passphrase').fill(PASSPHRASE)
  await dialog.getByTestId('identity-backup-create').click()
  await expect(dialog.getByTestId('identity-backup-ready')).toBeVisible({ timeout: 30_000 })
  const download = page.waitForEvent('download')
  await dialog.getByTestId('identity-backup-download').click()
  await (await download).saveAs(out(file))
  return readFileSync(out(file), 'utf8')
}

test('E1: the first open makes the identity', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  expect(existsSync(join(ROOT, 'config', 'agent-identity', 'roster', 'scout.json'))).toBe(false)
  const section = await openAgent(page, 'Scout')
  await shot(page, 'e1-01-first-open')
  await expect(section.getByTestId('agent-identity-npub')).toBeVisible({ timeout: 20_000 })
  await expect(section.getByTestId('agent-identity-backup')).toHaveText('Not backed up')
  await section.getByTestId('agent-identity-actions').scrollIntoViewIfNeeded()          // Nostr · Status · Backup · 단추가 한 장에
  await shot(page, 'e1-02-ready')
  const view = await api(page, 'GET', '/api/agent-identities/roster/scout')
  save('e1-api.json', view.json)
  expect([view.status, view.cache, view.json.state, view.json.seq]).toEqual([200, 'no-store', 'ready', 1])
  expect(view.json.pubkey).toMatch(/^[0-9a-f]{64}$/)
  expect(view.json.npub).toMatch(/^npub1[02-9ac-hj-np-z]{58}$/)
  await section.getByTestId('agent-identity-copy').click()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(view.json.npub)                       // E1-2
  const rec = record('roster', 'scout')                                                                            // E1-4
  save('e1-record-keys.json', Object.keys(rec).sort())
  expect(Object.keys(rec).sort()).toEqual(['backup', 'created_at', 'created_by', 'history', 'key_security', 'npub', 'pubkey', 'relays', 'root_id', 'schema',
    'seq', 'state', 'subject'])
  expect(NSEC.test(JSON.stringify(rec))).toBe(false)
  expect(slot(RID, 'scout', 'nostr.1')).toHaveLength(1)                                                           // E1-5
  await expect.poll(() => auditCount('identity.create', view.json.npub)).toBe(1)                                   // E1-6
  expect(NSEC.test(JSON.stringify(audit()))).toBe(false)
  const again = await api(page, 'POST', '/api/agent-identities/roster/scout', {})                                 // E1-7
  expect([again.status, again.json.detail]).toEqual([409, 'This agent already has a Nostr identity'])
  await section.getByText('Technical details').click()
  await expect(section.getByTestId('agent-identity-hex')).toHaveText(view.json.pubkey)
  await expect(section.getByTestId('agent-identity-seq')).toHaveText('1')
  await expect(section.getByTestId('agent-identity-store')).toHaveText('Windows Credential Manager')
  await shot(page, 'e1-03-technical')
  await page.emulateMedia({ colorScheme: 'dark' })
  await shot(page, 'e1-04-ready-dark')
  await page.emulateMedia({ colorScheme: 'light' })
  const list = await api(page, 'GET', '/api/agent-identities')                                                     // E3-4: 목록은 만들지 않는다
  expect(list.json.identities.find((row) => row.id === 'quill').state).toBe('none')
  expect(existsSync(join(ROOT, 'config', 'agent-identity', 'roster', 'quill.json'))).toBe(false)
  save('e1-list.json', list.json)
})

test('E2: create identities for all agents, Del and the reserved scope', async ({ page }) => {
  const section = await openSettingsIdentities(page)
  const button = section.getByTestId('agent-identities-create-all')
  await expect(button).toBeVisible()
  const missing = Number(((await button.getAttribute('title')) || '').match(/^\d+/)?.[0])
  await shot(page, 'e2-01-all-before')
  await button.click()
  await expect(section.getByRole('status')).toHaveText(`Created ${missing}`, { timeout: 30_000 })
  const rows = section.getByTestId('agent-identity-row')
  await expect.poll(async () => [...new Set(await rows.evaluateAll((els) => els.map((el) => el.dataset.state)))]).toEqual(['ready'])
  await expect(section.locator('[data-subject="platform/del"]')).toBeVisible()
  await shot(page, 'e2-02-all-after')
  const listing = (await api(page, 'GET', '/api/agent-identities')).json
  save('e2-list.json', listing)
  const heads = targets().filter((line) => /:_identity:(?:del\.)?nostr\.\d+$/.test(line))                         // E2-2
  save('e2-targets.json', { subjects: listing.identities.length, heads: heads.length, missing })
  expect(heads).toHaveLength(listing.identities.length)
  await page.keyboard.press('Escape')
  await page.goto('/')
  await page.locator('aside').getByRole('button', { name: 'Agent Hub', exact: true }).click()                      // E2-3
  await page.getByTestId('del-card').getByRole('button', { name: /Del/ }).first().click()
  const detail = page.getByTestId('del-detail')
  await detail.getByText('Advanced', { exact: true }).click()
  const del = detail.getByTestId('del-identity')
  await del.getByText('Identity', { exact: true }).click()
  await del.scrollIntoViewIfNeeded()
  await expect(del.getByTestId('agent-identity-npub')).toBeVisible({ timeout: 20_000 })
  await shot(page, 'e2-03-del')
  const delView = (await api(page, 'GET', '/api/agent-identities/platform/del')).json
  expect(slot(RID, '_platform', 'del.nostr.1')).toHaveLength(1)
  // E2-4 — 로스터는 id `del` 인 사용자 편을 받는다. 그 편의 신원은 그 id 의 범위에, Del 은 예약 범위 `_platform` 에 산다 — 둘의 npub 이 다르다
  const lookalike = await api(page, 'POST', '/api/registry/roster', { id: 'del', name: 'Del lookalike', runtime: 'cli', source: 'user',
    engine: { command: 'del-e2e-missing', args: ['{prompt}'] } })
  expect(lookalike.status).toBe(200)
  const rosterDel = (await api(page, 'GET', '/api/agent-identities/roster/del')).json
  save('e2-roster-del.json', { status: lookalike.status, roster_del_npub: rosterDel.npub, platform_del_npub: delView.npub })
  expect(rosterDel.state).toBe('ready')
  expect(rosterDel.npub).not.toBe(delView.npub)
  expect(slot(RID, 'del', 'nostr.1')).toHaveLength(1)
  expect(slot(RID, '_platform', 'del.nostr.1')).toHaveLength(1)
  expect((await api(page, 'DELETE', '/api/registry/roster/del')).status).toBe(200)                                // 뒤 흐름이 섞이지 않게 그 편을 걷는다(신원은 orphaned)
})

test('E4: back up one key and every identity', async ({ page }) => {
  const section = await openAgent(page, 'Scout')
  await section.getByRole('button', { name: 'Back up key…' }).click()
  const dialog = page.getByTestId('identity-backup-dialog')
  await expect(dialog.getByLabel('Passphrase', { exact: true })).toHaveAttribute('type', 'password')
  await expect(dialog.getByTestId('identity-backup-warnings')).toContainText("Don't post this backup on Nostr relays")
  await expect(dialog.getByTestId('identity-backup-warnings')).toContainText("If you forget the passphrase, the backup can't be opened")
  await shot(page, 'e4-01-backup-dialog')
  await dialog.getByLabel('Passphrase', { exact: true }).fill('short one')
  await expect(dialog.getByTestId('identity-backup-create')).toBeDisabled()                                       // E4-1
  const response = page.waitForResponse((r) => r.url().endsWith('/api/agent-identities/roster/scout/export'))
  const text = await backupFrom(page, dialog, 'e4-scout-backup.txt')
  expect((await response).headers()['cache-control']).toBe('no-store')                                            // E4-3
  expect(text).toMatch(/^ncryptsec1[02-9ac-hj-np-z]{152}$/)                                                        // E4-2
  expect(NSEC.test(text)).toBe(false)
  await dialog.getByRole('button', { name: 'Done' }).click()
  await expect(section.getByTestId('agent-identity-backup')).toHaveText(/^Backed up \d{4}-\d{2}-\d{2}$/)        // E4-4
  await shot(page, 'e4-02-backed-up')
  expect(record('roster', 'scout').backup.log_n).toBe(16)
  const settings = await openSettingsIdentities(page)
  await settings.getByTestId('agent-identities-backup').click()
  const all = page.getByTestId('identity-backup-dialog')
  const fileText = await backupFrom(page, all, 'e4-all-backup.json')
  const doc = JSON.parse(fileText)
  expect(doc.format).toBe('nabla.agent-identities/1')
  expect(doc.identities.length).toBeGreaterThanOrEqual(5)
  expect(doc.identities.every((item) => /^npub1/.test(item.npub) && /^ncryptsec1/.test(item.ncryptsec))).toBe(true)
  expect(NSEC.test(fileText)).toBe(false)
  await expect.poll(() => auditCount('identity.export')).toBeGreaterThanOrEqual(1 + doc.identities.length)        // E4-5
  expect(JSON.stringify(audit())).not.toContain(PASSPHRASE)
  expect(/ncryptsec1/i.test(JSON.stringify(audit()))).toBe(false)
})

test('E5: restore after the key went missing', async ({ page }) => {
  const before = JSON.parse(readFileSync(out('e1-api.json'), 'utf8'))
  expect(slot(RID, 'scout', 'nostr.1')).toHaveLength(0)                                                           // E5-1(러너가 지웠다)
  const section = await openAgent(page, 'Scout')
  await expect(section.getByTestId('agent-identity-state')).toHaveText("This computer doesn't have this agent's key.", { timeout: 20_000 })
  await expect(section.getByTestId('agent-identity-actions').getByRole('button')).toHaveText(['Restore from backup…', 'Replace key…', 'Delete key…'])
  await shot(page, 'e5-01-key-missing')
  await section.getByRole('button', { name: 'Restore from backup…' }).click()
  const dialog = page.getByTestId('identity-restore-dialog')
  await dialog.getByTestId('identity-restore-text').fill(readFileSync(out('e4-scout-backup.txt'), 'utf8'))
  await dialog.getByTestId('identity-restore-passphrase').fill('not the passphrase at all')
  await dialog.getByTestId('identity-restore-submit').click()
  await expect(dialog.getByTestId('identity-restore-error')).toContainText("Couldn't restore the key — the passphrase does not open this backup", { timeout: 30_000 })   // E5-3
  await shot(page, 'e5-02-wrong-passphrase')
  expect((await api(page, 'GET', '/api/agent-identities/roster/scout')).json.state).toBe('key_missing')
  const critic = JSON.parse(readFileSync(out('e4-all-backup.json'), 'utf8')).identities.find((item) => item.subject.id === 'critic')
  const crossed = await api(page, 'POST', '/api/agent-identities/restore', { backup: critic.ncryptsec, passphrase: PASSPHRASE, kind: 'roster', subject_id: 'scout' })
  expect([crossed.status, crossed.json.detail]).toEqual([400, 'That backup belongs to a different agent'])         // E5-4
  await dialog.getByTestId('identity-restore-passphrase').fill(PASSPHRASE)
  await dialog.getByTestId('identity-restore-submit').click()
  await expect(dialog.getByTestId('identity-restore-summary')).toHaveText('Restored 1', { timeout: 30_000 })
  await dialog.getByRole('button', { name: 'Done' }).click()
  await openAgent(page, 'Scout')
  await expect(section.getByTestId('agent-identity-state')).toHaveText(/^Ready/)
  await expect(section.getByTestId('agent-identity-npub').locator('[title]')).toHaveAttribute('title', before.npub)
  await shot(page, 'e5-03-restored')
  expect(slot(RID, 'scout', 'nostr.1')).toHaveLength(1)                                                           // E5-5
  await expect.poll(() => auditCount('identity.restore', before.npub)).toBe(1)
})

test('E6: replace the key', async ({ page }) => {
  const before = JSON.parse(readFileSync(out('e1-api.json'), 'utf8'))
  const section = await openAgent(page, 'Scout')
  await section.getByRole('button', { name: 'Replace key…' }).click()
  const ask = page.getByTestId('identity-typed-confirm')
  await expect(ask).toContainText('no standard key migration')
  await expect(ask.getByTestId('identity-typed-confirm-ok')).toBeDisabled()                                       // E6-1
  await shot(page, 'e6-01-replace-confirm')
  await ask.getByTestId('identity-typed-confirm-input').fill('scout')
  await ask.getByTestId('identity-typed-confirm-ok').click()
  await expect(section.getByTestId('agent-identity-backup')).toHaveText('Not backed up', { timeout: 20_000 })      // E6-4
  const view = (await api(page, 'GET', '/api/agent-identities/roster/scout')).json
  save('e6-api.json', view)
  expect(view.npub).not.toBe(before.npub)                                                                          // E6-2
  expect(view.seq).toBe(2)
  expect(view.history.map((item) => [item.npub, item.reason])).toContainEqual([before.npub, 'rotated'])
  await shot(page, 'e6-02-replaced')
  expect(slot(RID, 'scout', 'nostr.2')).toHaveLength(1)                                                           // E6-3
  expect(slot(RID, 'scout', 'nostr.1')).toHaveLength(0)
  await expect.poll(() => auditCount('identity.rotate', view.npub)).toBe(1)
})

test('E7: reconnect the key after the data folder moved', async ({ page }) => {
  const before = JSON.parse(readFileSync(out('e6-api.json'), 'utf8'))
  expect(OLD_RID && OLD_RID !== RID).toBe(true)                                                                    // E7-1(러너가 뿌리를 옮겼다)
  const section = await openAgent(page, 'Scout')
  await expect(section.getByTestId('agent-identity-state')).toHaveText('The data folder moved. Reconnect the key', { timeout: 20_000 })
  await shot(page, 'e7-01-moved')                                                                                   // E7-2
  await section.getByRole('button', { name: 'Reconnect key' }).click()
  await expect(section.getByTestId('agent-identity-state')).toHaveText(/^Ready/, { timeout: 20_000 })
  const view = (await api(page, 'GET', '/api/agent-identities/roster/scout')).json
  expect([view.state, view.npub]).toEqual(['ready', before.npub])                                                 // E7-3
  expect(slot(RID, 'scout', 'nostr.2')).toHaveLength(1)
  expect(slot(OLD_RID, 'scout', 'nostr.2')).toHaveLength(1)                                                        // 복사만 — 옛 칸은 그대로(PRD §6.6)
  await expect.poll(() => auditCount('identity.relink', before.npub)).toBe(1)
})

test('E8: removing an agent keeps its identity and adding it back offers the previous one', async ({ page }) => {
  const before = JSON.parse(readFileSync(out('e6-api.json'), 'utf8'))
  const confirm = await removeAgent(page, 'Scout')
  await expect(confirm.getByTestId('agent-remove-identity-note')).toHaveText('Its Nostr identity stays on this computer until you delete it in Settings › Agent access.')
  await shot(page, 'e8-01-remove-dialog')                                                                           // E8-1
  await confirm.getByTestId('agent-remove-confirm-button').click()
  await expect(page.getByRole('heading', { level: 1, name: 'Scout', exact: true })).toHaveCount(0, { timeout: 20_000 })
  expect(record('roster', 'scout').state).toBe('orphaned')
  expect(slot(RID, 'scout', 'nostr.2')).toHaveLength(1)                                                           // E8-2
  const settings = await openSettingsIdentities(page)
  const row = settings.locator('[data-subject="roster/scout"]')
  await expect(row).toHaveAttribute('data-state', 'orphaned')
  await expect(row.getByRole('button')).toHaveText(['Copy', 'Back up key…', 'Delete key…'])
  await shot(page, 'e8-02-orphaned')
  await page.keyboard.press('Escape')
  writeFileSync(join(ROOT, 'registry', 'roster', 'scout.json'), JSON.stringify(SCOUT), 'utf8')                    // 같은 id 로 다시 들인다
  const section = await openAgent(page, 'Scout')
  await expect(section.getByTestId('agent-identity-actions').getByRole('button')).toHaveText(['Use the previous identity', 'Create a new identity'], { timeout: 20_000 })
  await shot(page, 'e8-03-readd')                                                                                   // E8-4
  await section.getByRole('button', { name: 'Use the previous identity' }).click()
  await expect(section.getByTestId('agent-identity-state')).toHaveText(/^Ready/, { timeout: 20_000 })
  expect((await api(page, 'GET', '/api/agent-identities/roster/scout')).json.npub).toBe(before.npub)
})

// PRD E9 — 지운 에이전트의 신원을 Settings 에서 지운다. 지운 신원은 다음 읽기가 다시 만들지 않는다 — 같은 id 로 다시 들여도 앞 신원을 묻지 않고
// `Restore from backup…` · `Create identity` 를 사람이 고른다.
test('E9: delete a removed agent\'s key in Settings', async ({ page }) => {
  const confirm = await removeAgent(page, 'Scout')                                                                 // E8 이 다시 들인 Scout
  await confirm.getByTestId('agent-remove-confirm-button').click()
  await expect(page.getByRole('heading', { level: 1, name: 'Scout', exact: true })).toHaveCount(0, { timeout: 20_000 })
  expect(record('roster', 'scout').state).toBe('orphaned')
  const settings = await openSettingsIdentities(page)
  const row = settings.locator('[data-subject="roster/scout"]')
  await row.getByTestId('agent-identity-row-delete').click()
  const ask = page.getByTestId('identity-typed-confirm')
  await expect(ask).toContainText('Back up the key first')
  await expect(ask.getByTestId('identity-typed-confirm-ok')).toBeDisabled()
  await shot(page, 'e9-01-delete-confirm')                                                                          // E9-1
  await ask.getByTestId('identity-typed-confirm-input').fill('scout')
  await ask.getByTestId('identity-typed-confirm-ok').click()
  await expect(row).toHaveAttribute('data-state', 'deleted', { timeout: 20_000 })
  expect(targets().filter((line) => line.includes(`nabla:${RID}:scout:_identity:nostr.`))).toHaveLength(0)        // E9-2
  const rec = record('roster', 'scout')
  expect([rec.state, rec.npub, rec.history.length >= 2]).toEqual(['deleted', null, true])
  await expect.poll(() => auditCount('identity.delete')).toBe(1)
  await page.keyboard.press('Escape')
  writeFileSync(join(ROOT, 'registry', 'roster', 'scout.json'), JSON.stringify(SCOUT), 'utf8')                    // E9-3: 다시 들여도 앞 신원을 묻지 않는다
  const again = await openAgent(page, 'Scout')
  await expect(again.getByTestId('agent-identity-state')).toHaveText('Deleted. Restore it from a backup or create a new identity', { timeout: 20_000 })
  await expect(again.getByTestId('agent-identity-actions').getByRole('button')).toHaveText(['Restore from backup…', 'Create identity'])   // 앞 신원을 묻지 않는다
  expect(targets().filter((line) => line.includes(`nabla:${RID}:scout:_identity:nostr.`))).toHaveLength(0)        // 열어도 저절로 다시 만들지 않는다
  await again.getByRole('button', { name: 'Create identity' }).click()
  await expect(again.getByTestId('agent-identity-npub')).toBeVisible({ timeout: 20_000 })
  const fresh = (await api(page, 'GET', '/api/agent-identities/roster/scout')).json
  save('e9-readd.json', fresh)
  expect([fresh.state, fresh.seq, fresh.created_by]).toEqual(['ready', rec.seq + 1, 'session'])
})

test('E10: a computer without secure storage', async ({ page }) => {
  const section = await openAgent(page, 'Scout')
  await expect(section.getByTestId('agent-identity-state')).toHaveText('Secure storage is not available on this computer', { timeout: 20_000 })
  await expect(page.getByTestId('agent-equipment').getByRole('region', { name: 'Skills' })).toBeVisible()       // 상세의 나머지는 그대로 선다
  await expect(page.getByTestId('agent-system-prompt').getByRole('region', { name: 'Instructions' })).toBeVisible()
  await shot(page, 'e10-01-unavailable')
  const created = await api(page, 'POST', '/api/agent-identities/roster/scout', {})
  expect([created.status, created.json.detail]).toEqual([503, 'Secure storage is not available on this computer'])
  const listing = (await api(page, 'GET', '/api/agent-identities')).json
  expect(listing.available).toBe(false)
  expect(existsSync(join(ROOT, 'config', 'agent-identity'))).toBe(false)                                         // E10-2
})
