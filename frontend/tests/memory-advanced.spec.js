// Settings › Memory 의 기본 이력과 에이전트의 노트(core 블록)를 가짜 API 로 검증한다.
import { test, expect as baseExpect } from '@playwright/test'
import { iso, json, openApp, ownerStatus, stubApi } from './people.js'
import { openAccountMenu } from './frame.js'

const expect = baseExpect.configure({ timeout: 15_000 })

test.use({ storageState: { cookies: [], origins: [] }, extraHTTPHeaders: {}, viewport: { width: 1200, height: 900 } })

const MEMORY = {
  id: `mem_${'a'.repeat(32)}`, scope: 'personal', kind: 'semantic', status: 'confirmed', body: 'The deploy window is Friday.', tags: [], importance: 0.5, support: 1,
  provenance: { origin: 'human' }, version: 2, created_at: iso(-600), updated_at: iso(-60), revision_id: `rev_${'b'.repeat(32)}`,
}
const BLOCK = { id: `blk_${'c'.repeat(32)}`, label: 'working', scope: 'personal', agent_id: 'claude', mutability: 'agent_owned', char_limit: 2000, position: 0, version: 3, size: 11, body: 'Next: ship.' }

function server({ temporal = true, core = true } = {}) {
  const state = { blocks: [BLOCK], deleted: [] }
  const table = {
    'GET /api/auth/status': () => json(ownerStatus()),
    'GET /api/team-memory/scopes': () => json({ enabled: false, reason: 'Pro', workspaces: [], organizations: [] }),
    'GET /api/memory/status': () => json({ available: true, scopes: { personal: 'enabled', task: 'enabled', workspace: 'Pro', org: 'Pro' }, entries: 1, storage: { backend: 'sqlite', path: 'x', exists: true },
      tiers: { temporal, core, extraction: false }, queue: { pending: 0, paused: 0, failed: 0, oldest_at: null } }),
    'GET /api/memory/search': () => json({ mode: 'recent', results: [MEMORY] }),
    'GET /api/memory/core': () => json({ blocks: state.blocks }),
    'DELETE /api/memory/core/:id': (_request, { id }) => {
      state.deleted.push(id)
      state.blocks = []
      return json({ id, forgotten: true })
    },
  }
  return { state, table }
}

async function openMemory(page) {
  await openApp(page)
  await openAccountMenu(page)
  await page.getByRole('menuitem', { name: 'Settings' }).click()
  await page.getByTestId('settings-nav-memory').click()   // D670 - 절마다 따로 보인다
  await expect(page.getByTestId('settings-memory')).toBeVisible()
}

async function openHistory(page) {
  await page.getByTestId('memory-open-search').click()
  await expect(page.getByTestId('memory-browser-modal')).toBeVisible()
  await page.getByTestId('memory-actions').click()
  await page.getByTestId('memory-history-toggle').click()
}

test("agents' notes are folded rows without switches or settings writes", async ({ page }) => {
  const { table } = server()
  const api = await stubApi(page, table)
  await openMemory(page)
  const notes = page.getByTestId('agent-notes')
  await expect(notes.getByRole('heading')).toHaveText("Agents' notes")
  const note = notes.getByTestId('memory-core-block')
  await expect(note.locator('summary')).toHaveText('Claudeworking')          // 누구의 어떤 노트인가 - 글자 수나 누가 쥐는지는 적지 않는다
  await expect(note.getByText('Next: ship.')).toBeHidden()
  await note.locator('summary').click()
  await expect(note.getByText('Next: ship.')).toBeVisible()
  await expect(notes.getByRole('switch')).toHaveCount(0)
  expect(api.calls).not.toContain('PUT /api/settings/memory')
})

test('without notes there is no group for them', async ({ page }) => {
  const { state, table } = server()
  state.blocks = []
  await stubApi(page, table)
  await openMemory(page)
  await expect(page.getByTestId('settings-memory-launcher')).toBeVisible()
  await expect(page.getByTestId('agent-notes')).toHaveCount(0)
})

test('history is available by default and shows earlier versions', async ({ page }) => {
  const { table } = server()
  await stubApi(page, {
    ...table,
    [`GET /api/memory/${MEMORY.id}/history`]: () => json({ id: MEMORY.id, version: 2, total: 2, next_offset: null, history_complete: false, history_start: iso(-1000), revisions: [
      { revision_id: 'rev_2', version: 2, status: 'confirmed', body: 'The deploy window is Friday.', valid_from: iso(-60), valid_to: null, recorded_at: iso(-60), invalidated_at: null, temporal_origin: 'write_time' },
      { revision_id: 'rev_1', version: 1, status: 'inferred', body: 'The deploy window is Thursday.', valid_from: null, valid_to: iso(-60), recorded_at: iso(-600), invalidated_at: iso(-60), temporal_origin: 'legacy_unknown' },
    ] }),
  })
  await openMemory(page)
  await openHistory(page)
  const rows = page.getByTestId('memory-history-row')
  await expect(rows).toHaveCount(2)
  await expect(rows.nth(0)).toContainText('The deploy window is Friday.')
  await expect(rows.nth(1)).toContainText('The deploy window is Thursday.')
  await expect(rows.nth(1)).toContainText('Unconfirmed')
  await expect(page.getByTestId('memory-history')).toContainText('Earlier changes were not kept.')
  await expect(page.getByTestId('memory-history-older')).toHaveCount(0)
})

// 서버처럼 최신 판부터 잘라 주는 이력 - 한 항목을 30번 고치면 판이 61개다
function pagedHistory({ failAt = null } = {}) {
  const all = Array.from({ length: 61 }, (_, i) => ({
    revision_id: `rev_${61 - i}`, version: 61 - i, status: 'confirmed', body: `Version ${61 - i}`, valid_from: null, valid_to: null, recorded_at: iso(-i), invalidated_at: null,
  }))
  const state = { asked: [], failAt }
  const handler = (request) => {
    const url = new URL(request.url())
    const limit = Number(url.searchParams.get('limit'))
    const offset = Number(url.searchParams.get('offset'))
    state.asked.push(offset)
    if (offset === state.failAt) return json({ detail: 'The memory database did not answer' }, 503)
    return json({ id: MEMORY.id, version: 61, total: 61, next_offset: offset + limit < 61 ? offset + limit : null, history_complete: false, history_start: iso(-1000),
      revisions: all.slice(offset, offset + limit) })
  }
  return { state, handler }
}

test('history starts with the newest version and older ones load on request', async ({ page }) => {
  const { table } = server()
  const { state, handler } = pagedHistory()
  await stubApi(page, { ...table, [`GET /api/memory/${MEMORY.id}/history`]: handler })
  await openMemory(page)
  await openHistory(page)
  const rows = page.getByTestId('memory-history-row')
  await expect(rows).toHaveCount(50)
  await expect(rows.first()).toContainText('Version 61')
  await expect(page.getByTestId('memory-history-count')).toHaveText('50 of 61')
  await expect(page.getByTestId('memory-history')).not.toContainText('Earlier changes were not kept.')
  await page.getByTestId('memory-history-older').click()
  await expect(rows).toHaveCount(61)
  await expect(rows.last()).toContainText('Version 1')
  await expect(page.getByTestId('memory-history-older')).toHaveCount(0)
  await expect(page.getByTestId('memory-history')).toContainText('Earlier changes were not kept.')
  expect([...new Set(state.asked)]).toEqual([0, 50])                               // 개발 모드의 StrictMode 는 첫 쪽을 두 번 부른다
})

test('a page of older versions that fails keeps what is shown and can be tried again', async ({ page }) => {
  const { table } = server()
  const { state, handler } = pagedHistory({ failAt: 50 })
  await stubApi(page, { ...table, [`GET /api/memory/${MEMORY.id}/history`]: handler })
  await openMemory(page)
  await openHistory(page)
  const rows = page.getByTestId('memory-history-row')
  await expect(rows).toHaveCount(50)
  await page.getByTestId('memory-history-older').click()
  await expect(page.getByTestId('memory-history').getByRole('alert')).toBeVisible()
  await expect(rows).toHaveCount(50)
  state.failAt = null
  await page.getByTestId('memory-history-older').click()
  await expect(rows).toHaveCount(61)
  await expect(page.getByTestId('memory-history').getByRole('alert')).toHaveCount(0)
})

test('without the tier there is no history button', async ({ page }) => {
  const { table } = server({ temporal: false })
  await stubApi(page, table)
  await openMemory(page)
  await page.getByTestId('memory-open-search').click()
  await expect(page.locator('[data-testid="memory-card"]').first()).toBeVisible()
  await page.getByTestId('memory-actions').click()
  await expect(page.getByTestId('memory-delete')).toBeVisible()
  await expect(page.getByTestId('memory-history-toggle')).toHaveCount(0)
})

const deleteNote = (page, target) => page.getByRole('button', { name: `Delete the note ${target}`, exact: true })

test("an agent's note is deleted only after a confirmation", async ({ page }) => {
  const { state, table } = server()
  await stubApi(page, table)
  await openMemory(page)
  const note = page.getByTestId('memory-core-block')
  await note.locator('summary').click()
  const ask = page.getByRole('dialog', { name: 'Delete the note working of Claude?' })
  await deleteNote(page, 'working of Claude').click()
  await ask.getByRole('button', { name: 'Cancel' }).click()
  await expect(note.getByText('Next: ship.')).toBeVisible()
  expect(state.deleted).toEqual([])
  await deleteNote(page, 'working of Claude').click()
  await ask.getByRole('button', { name: 'Delete' }).click()
  await expect(note).toHaveCount(0)
  expect(state.deleted).toEqual([BLOCK.id])
})

// 이름이 같은 두 에이전트(`personal_assistant` · `personal_assistant-2` 꼴)가 같은 이름표의 노트를 가지면 두 줄은 이름 뒤의 id 로 갈리고, 지우기 단추와 확인 창도
// 그 노트의 주인까지 말한다. 고른 줄의 블록 id 로만 지우기 요청이 나간다. 이름이 겹치지 않는 주인은 이름만 보인다(D742)
test('two agents with the same name keep their notes apart, and Delete removes only the chosen one', async ({ page }) => {
  const { state, table } = server()
  const first = { ...BLOCK, id: `blk_${'2'.repeat(32)}`, label: 'persona', agent_id: 'personal_assistant', body: 'Keeps the calendar.' }
  const second = { ...BLOCK, id: `blk_${'3'.repeat(32)}`, label: 'persona', agent_id: 'personal_assistant-2', body: 'Answers the mail.' }
  state.blocks = [first, second, BLOCK]
  table['GET /api/registry/models'] = json([])
  table['GET /api/registry/roster'] = json([
    { id: 'personal_assistant', name: 'Personal Assistant', runtime: 'cli' },
    { id: 'personal_assistant-2', name: 'Personal Assistant', runtime: 'cli' },
    { id: 'claude', name: 'Claude Code', runtime: 'cli' },
  ])
  table['DELETE /api/memory/core/:id'] = (_request, { id }) => {
    state.deleted.push(id)
    state.blocks = state.blocks.filter((b) => b.id !== id)
    return json({ id, forgotten: true })
  }
  await stubApi(page, table)
  await openMemory(page)
  const owners = page.getByTestId('memory-core-owner')
  await expect(owners).toHaveText(['Personal Assistant (personal_assistant)', 'Personal Assistant (personal_assistant-2)', 'Claude Code'])
  await owners.nth(1).click()
  await deleteNote(page, 'persona of Personal Assistant (personal_assistant-2)').click()
  const ask = page.getByRole('dialog', { name: 'Delete the note persona of Personal Assistant (personal_assistant-2)?' })
  expect(state.deleted).toEqual([])
  await ask.getByRole('button', { name: 'Delete' }).click()
  await expect(page.getByTestId('memory-core-block')).toHaveCount(2)
  expect(state.deleted).toEqual([second.id])
  await expect(owners).toHaveText(['Personal Assistant (personal_assistant)', 'Claude Code'])
  await expect(page.getByTestId('memory-core-block').first()).toContainText('Keeps the calendar.')
})

// Chat 의 에이전트와 개인 에이전트의 id(`basic:claudeAgent` · `personal:grok-bot`)는 로스터에 없다 - 서버가 준 이름을 쓴다(D798)
test('a note says the name the server gives its agent, its organization and whether it is locked', async ({ page }) => {
  const { state, table } = server()
  state.blocks = [
    { ...BLOCK, agent_id: 'basic:claudeAgent', agent_name: 'Claude', workspace_id: `ws_${'d'.repeat(32)}` },
    { ...BLOCK, id: `blk_${'e'.repeat(32)}`, agent_id: 'personal:grok-bot', agent_name: 'Grok Bot', workspace_id: `ws_${'f'.repeat(32)}` },
    { ...BLOCK, id: `blk_${'1'.repeat(32)}`, workspace_id: null, mutability: 'human_locked' },
  ]
  table['GET /api/organizations'] = () => json({ organizations: [{ id: `org_${'d'.repeat(32)}`, name: 'Acme', workspace: { id: `ws_${'d'.repeat(32)}`, name: 'Acme' }, members: [], projects: [] }] })
  await stubApi(page, table)
  await openMemory(page)
  await expect(page.getByTestId('memory-core-block').locator('summary')).toHaveText([/^Claude.*working · Acme$/, 'Grok Botworking · Workspace', /working · Locked$/])
  await expect(page.getByTestId('memory-core-place')).toHaveText(['Acme', 'Workspace'])
})

test("agents' notes stay readable with the notes themselves turned off", async ({ page }) => {
  const { table } = server({ core: false })
  await stubApi(page, table)
  await openMemory(page)
  await page.getByTestId('memory-core-block').locator('summary').click()
  await expect(page.getByText('Next: ship.')).toBeVisible()
})
