// Settings › Memory 의 노트 폴더 한 줄(D773)을 가짜 API 로 검증한다 - 고르기 · 읽는 중 · 바꾸기 · 빼기 · 늦게 온 답 · 못 찾은 폴더 · 거절 · 다시 묻기 · 줄이 서지 않는 서버.
import { test, expect as baseExpect } from '@playwright/test'
import { json, openApp, ownerStatus, stubApi } from './people.js'
import { openAccountMenu } from './frame.js'

const expect = baseExpect.configure({ timeout: 15_000 })

test.use({ storageState: { cookies: [], origins: [] }, extraHTTPHeaders: {}, viewport: { width: 1200, height: 900 } })

const HOME = 'C:\\Users\\me'
const VAULT = `${HOME}\\Documents\\My notes`

const listing = (path, entries = []) => json({ path, name: path.split('\\').pop(), parent: path === HOME ? null : HOME, is_git: false, selectable: path !== HOME, home: HOME, roots: ['C:\\'], entries })

/** 노트 폴더 하나를 가진 서버. `notes` 는 GET 이 돌려줄 상태의 줄 - 마지막 것이 남는다 */
function server({ folder = null, notes = [null], refuse = '' } = {}) {
  const state = { folder, notes: [...notes], saved: [] }
  const settings = () => ({ temporal: true, core: true, capture: true, curator: false, curator_agent: null, notes_folder: state.folder,
    notes: state.folder ? (state.notes.length > 1 ? state.notes.shift() : state.notes[0]) : null })
  const table = {
    'GET /api/auth/status': () => json(ownerStatus()),
    'GET /api/team-memory/scopes': () => json({ enabled: false, reason: 'Pro', workspaces: [], organizations: [] }),
    'GET /api/memory/status': () => json({ available: true, scopes: { personal: 'enabled', task: 'enabled', workspace: 'Pro', org: 'Pro' }, entries: 3,
      storage: { backend: 'sqlite', path: 'x', exists: true }, tiers: { temporal: true, core: true, extraction: false }, queue: { pending: 0, paused: 0, failed: 0, oldest_at: null } }),
    'GET /api/memory/core': () => json({ blocks: [] }),
    'GET /api/folders': (request) => {
      const path = new URL(request.url()).searchParams.get('path')
      return path === VAULT ? listing(VAULT) : listing(HOME, [{ name: 'My notes', path: VAULT, is_git: false }])
    },
    'GET /api/folders/recent': () => json({ recent: [] }),
    'GET /api/folders/projects': () => json({ projects: [] }),
    'GET /api/settings/memory': () => json(settings()),
    'PUT /api/settings/memory': (request) => {
      const patch = request.postDataJSON()
      state.saved.push(patch)
      if (refuse) return json({ detail: refuse }, 400)
      state.folder = patch.notes_folder
      return json({ ok: true, ...settings() })
    },
  }
  return { state, table }
}

async function openMemory(page) {
  await openApp(page)
  await openAccountMenu(page)
  await page.getByRole('menuitem', { name: 'Settings' }).click()
  await page.getByTestId('settings-nav-memory').click()
  await expect(page.getByTestId('memory-launcher-summary')).toBeVisible()
}

async function pickVault(page) {
  const picker = page.getByRole('dialog', { name: 'Choose your notes folder' })
  await expect(picker).toBeVisible()
  await picker.getByRole('button', { name: 'My notes' }).click()
  await picker.getByRole('button', { name: 'Use this folder' }).click()
  await expect(picker).toHaveCount(0)
}

test('a person chooses the folder their notes are in and sees how many were read', async ({ page }) => {
  const { state, table } = server({ notes: [{ name: 'My notes', count: 0, state: 'indexing' }, { name: 'My notes', count: 1204, state: 'ready' }] })
  await stubApi(page, table)
  await openMemory(page)
  const row = page.getByTestId('notes-folder')
  await expect(row).toContainText('Your notes')
  await expect(page.getByTestId('notes-folder-fact')).toHaveCount(0)
  await expect(page.getByTestId('notes-folder-remove')).toHaveCount(0)
  await row.getByRole('button', { name: 'Choose folder' }).click()
  await pickVault(page)
  await expect(page.getByTestId('notes-folder-fact')).toHaveText('Reading My notes…')
  await expect(page.getByTestId('notes-folder-fact')).toHaveText('1,204 notes in My notes')        // 다 읽을 때까지 스스로 다시 묻는다
  await expect(page.getByTestId('notes-folder-fact')).toHaveAttribute('title', VAULT)
  expect(state.saved).toEqual([{ notes_folder: VAULT }])
})

test('the folder can be changed or removed', async ({ page }) => {
  const { state, table } = server({ folder: VAULT, notes: [{ name: 'My notes', count: 1, state: 'ready' }] })
  await stubApi(page, table)
  await openMemory(page)
  await expect(page.getByTestId('notes-folder-fact')).toHaveText('1 note in My notes')
  await page.getByTestId('notes-folder').getByRole('button', { name: 'Change' }).click()
  await expect(page.getByRole('dialog', { name: 'Choose your notes folder' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog', { name: 'Choose your notes folder' })).toHaveCount(0)
  expect(state.saved).toEqual([])
  await page.getByTestId('notes-folder-remove').click()
  await expect(page.getByTestId('notes-folder').getByRole('button', { name: 'Choose folder' })).toBeVisible()
  await expect(page.getByTestId('notes-folder-fact')).toHaveCount(0)
  expect(state.saved).toEqual([{ notes_folder: null }])
})

test('an answer from before the folder was removed does not bring it back', async ({ page }) => {
  const { state, table } = server({ folder: VAULT, notes: [{ name: 'My notes', count: 0, state: 'indexing' }] })
  let held = null                                                // 붙잡은 답 - 읽는 중이라 스스로 다시 물은 것이다
  let release
  let waiting = 0
  await stubApi(page, { ...table, 'GET /api/settings/memory': async (request) => {
    const answer = table['GET /api/settings/memory'](request)
    if (held) {
      waiting += 1
      await held
    }
    return answer
  } })
  await openMemory(page)
  await expect(page.getByTestId('notes-folder-fact')).toHaveText('Reading My notes…')
  held = new Promise((resolve) => { release = resolve })
  await expect.poll(() => waiting).toBeGreaterThan(0)
  await page.getByTestId('notes-folder-remove').click()
  await expect(page.getByTestId('notes-folder').getByRole('button', { name: 'Choose folder' })).toBeVisible()
  const late = page.waitForResponse((r) => r.url().endsWith('/api/settings/memory') && r.request().method() === 'GET')
  release()
  await late
  await page.waitForTimeout(300)
  expect(await page.getByTestId('notes-folder-fact').count()).toBe(0)        // 기다리는 단언은 다음에 다시 물은 답을 보고 지나간다
  expect(state.folder).toBe(null)
})

test('the row comes back by itself when the first answer failed', async ({ page }) => {
  const { table } = server({ folder: VAULT, notes: [{ name: 'My notes', count: 3, state: 'ready' }] })
  let down = true
  await stubApi(page, { ...table, 'GET /api/settings/memory': (request) => (down ? json({ detail: 'Starting' }, 503) : table['GET /api/settings/memory'](request)) })
  await openMemory(page)
  await expect(page.getByTestId('notes-folder')).toHaveCount(0)
  down = false
  await expect(page.getByTestId('notes-folder-fact')).toHaveText('3 notes in My notes')
})

test('a folder that is gone or holds no notes says so', async ({ page }) => {
  const { table } = server({ folder: VAULT, notes: [{ name: 'My notes', count: 0, state: 'missing' }] })
  await stubApi(page, table)
  await openMemory(page)
  await expect(page.getByTestId('notes-folder-fact')).toHaveText("Can't find My notes")
})

test('an empty folder says so', async ({ page }) => {
  const { table } = server({ folder: VAULT, notes: [{ name: 'My notes', count: 0, state: 'ready' }] })
  await stubApi(page, table)
  await openMemory(page)
  await expect(page.getByTestId('notes-folder-fact')).toHaveText('No notes in My notes')
})

test('a folder the server refuses is not kept and the reason is shown', async ({ page }) => {
  const { table } = server({ refuse: 'Choose the folder your notes are in, not your whole home folder or drive' })
  await stubApi(page, table)
  await openMemory(page)
  await page.getByTestId('notes-folder-choose').click()
  await pickVault(page)
  await expect(page.getByTestId('notes-folder-error')).toContainText('choose the folder your notes are in')
  await expect(page.getByTestId('notes-folder').getByRole('button', { name: 'Choose folder' })).toBeEnabled()
})

for (const [name, reply] of [['an older server', () => json({ temporal: true, core: true, capture: true, curator: false, curator_agent: null })], ['an account session', () => json({ detail: 'Not allowed' }, 403)]]) {
  test(`${name} has no notes row`, async ({ page }) => {
    const { table } = server()
    await stubApi(page, { ...table, 'GET /api/settings/memory': reply })
    await openMemory(page)
    await expect(page.getByTestId('notes-folder')).toHaveCount(0)
  })
}
