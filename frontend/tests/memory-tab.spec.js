// Settings › Memory(옛 Memory 탭 — WP02 · D224 부터 Settings 창의 절이다)와 그 안의 Search by meaning(D798) 검증 — API 는 route 스텁으로 격리해 상주
// 인스턴스의 DB·설정을 건드리지 않는다. 파일 이름은 D470 기록이 인용해 그대로 둔다. Settings 창에는 다른 절도 있으므로 Retry · Refresh · 경고 띠는
// 기억 목록(`settings-memory-browser`) 안에서만 찾는다.
import { test, expect } from '@playwright/test'
import { openSettingsMemory, openSettingsMemoryBrowser } from './agentHub.js'
import { railItem } from './frame.js'

const INITIAL_MEMORIES = [
  {
    id: 'mem_personal_1',
    scope: 'personal',
    task_id: null,
    kind: 'semantic',
    status: 'confirmed',
    body: 'Always prefer concise diffs and dark theme in local code reviews.',
    tags: ['prefs', 'style'],
    provenance: { origin: 'human', agent: null, connection: null },
    created_at: '2026-10-14T00:00:00Z',
    updated_at: '2026-10-14T00:00:00Z',
  },
  {
    id: 'mem_task_1',
    scope: 'task',
    task_id: 'task_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
    kind: 'episodic',
    status: 'inferred',
    body: 'Migration script requires PostgreSQL 16 and alembic upgrade head.',
    tags: ['db'],
    provenance: { origin: 'agent', agent: 'claude', connection: null },
    created_at: '2026-10-14T01:00:00Z',
    updated_at: '2026-10-14T01:00:00Z',
  },
]

// `options` — 빈 저장소 시나리오(D470)가 쓴다: `memories` 로 처음 기억을, `storage` 로 상태 라우트의 저장 자리를, `status` 로 상태의 나머지 칸을 덮는다.
// 안 주면 예전 그대로다.
async function setupStubs(page, options = {}) {
  let memories = [...(options.memories ?? INITIAL_MEMORIES)]
  let embeddingCfg = {
    provider: 'none',
    base_url: '',
    model: '',
    api_key_configured: false,
    api_key_source: null,
    api_key_env: 'MEMORY_EMBEDDINGS_API_KEY',
    defaults: {
      ollama: { base_url: 'http://127.0.0.1:11434', model: 'nomic-embed-text' },
      openai: { base_url: 'https://api.openai.com/v1', model: 'text-embedding-3-small' },
    },
    status: { provider: 'none', enabled: false, reason: 'semantic search is off' },
    ...options.embeddings,
  }
  const savedPayloads = []
  const written = []
  const searches = []

  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    const path = url.pathname
    if (/^\/api\/(auth|approvals)\//.test(path)) return route.continue()

    // `options.outage` — { on, reason }: 스펙이 도중에 켜고 끄는 장애. 켜지면 실제 서버처럼 상태는 200 에 `available: false` 와 까닭, 검색은 503 이다
    const down = options.outage?.on === true
    if (path === '/api/memory/status') {
      if (down) {
        return route.fulfill({
          json: { available: false, semantic: null, reason: options.outage.reason, embeddings: embeddingCfg.status, ...(options.storage ? { storage: options.storage } : {}) },
        })
      }
      return route.fulfill({
        json: {
          available: true,
          semantic: embeddingCfg.status.enabled ? 'in_process' : 'semantic search is off',
          entries: memories.length,
          embeddings: embeddingCfg.status,
          ...(options.storage ? { storage: options.storage } : {}),
          ...(options.status ?? {}),
        },
      })
    }
    if (path === '/api/memory/search') {
      // 저장소를 못 열면 서버의 검색은 503 이다(`MemoryUnavailable`) — 상태 라우트만 200 으로 까닭을 말한다. `options.searchFails` 가 그 응답을 흉내 낸다
      if (options.searchFails) return route.fulfill({ status: options.searchStatus ?? 503, json: { detail: options.searchFails } })
      if (down) return route.fulfill({ status: 503, json: { detail: options.outage.reason } })
      const q = (url.searchParams.get('q') || '').trim().toLowerCase()
      const scope = url.searchParams.get('scope') || ''
      const tags = url.searchParams.get('tags') || ''
      const place = url.searchParams.get('place') || ''
      const key = url.searchParams.get('task_id') || ''
      const category = url.searchParams.get('category') || ''
      const kind = url.searchParams.get('kind') || ''
      searches.push({ q, scope, place, tags, task_id: key, category, kind })
      let rows = memories
      if (scope) rows = rows.filter((m) => m.scope === scope)
      if (place) rows = rows.filter((m) => m.scope === 'task' && (place === 'project') === String(m.task_id).startsWith('project:'))
      if (key) rows = rows.filter((m) => m.task_id === key)
      if (tags) rows = rows.filter((m) => (m.tags || []).includes(tags))
      if (category) rows = rows.filter((m) => m.category === category)
      if (kind) rows = rows.filter((m) => m.kind === kind)
      if (q) rows = rows.filter((m) => m.body.toLowerCase().includes(q))
      return route.fulfill({
        json: {
          mode: q ? (embeddingCfg.status.enabled ? 'hybrid' : 'keyword') : 'recent',
          results: rows,
        },
      })
    }
    if (path === '/api/memory' && req.method() === 'POST') {
      const body = req.postDataJSON() || {}
      written.push(body)
      if (body.operation === 'replace') {
        const row = memories.find((m) => m.id === body.id)
        // `options.meanwhile` - 고치는 사이 다른 쪽이 먼저 바꾼 글. 한 번만 바꾼다
        if (options.meanwhile) {
          Object.assign(row, { body: options.meanwhile, version: row.version + 1 })
          options.meanwhile = null
        }
        if (row.version !== body.expected_version) {
          return route.fulfill({ status: 409, json: { detail: 'This memory has changed since you read it. Read it again', current_version: row.version } })
        }
        Object.assign(row, { body: body.body, version: row.version + 1, status: 'confirmed' })
        return route.fulfill({ json: { id: row.id, scope: row.scope, status: row.status, version: row.version, changed: true } })
      }
      const entry = {
        id: `mem_added_${memories.length + 1}`,
        scope: body.scope || 'personal',
        task_id: body.task_id || null,
        kind: body.kind || 'semantic',
        status: 'confirmed',
        body: body.body || '',
        tags: Array.isArray(body.tags) ? body.tags : [],
        provenance: { origin: 'human', agent: null, connection: null },
        created_at: '2026-12-15T06:00:00Z',
        updated_at: '2026-12-15T06:00:00Z',
      }
      memories = [entry, ...memories]
      return route.fulfill({ json: entry })
    }
    if (path.startsWith('/api/memory/') && req.method() === 'PATCH') {
      const row = memories.find((m) => m.id === decodeURIComponent(path.slice('/api/memory/'.length)))
      Object.assign(row, { status: req.postDataJSON().status, version: row.version + 1 })
      return route.fulfill({ json: row })
    }
    if (path === '/api/projects') return route.fulfill({ json: options.projects ?? [] })
    if (path.startsWith('/api/memory/') && req.method() === 'DELETE') {
      const id = decodeURIComponent(path.slice('/api/memory/'.length))
      memories = memories.filter((m) => m.id !== id)
      return route.fulfill({ json: { id, forgotten: true, status: 'retired' } })
    }
    if (path === '/api/registry/local-models/discover' && options.found) return route.fulfill({ json: { non_agent_models: options.found, agent_models: [], servers: [] } })
    if (path === '/api/settings/memory-embeddings') {
      if (req.method() === 'PUT' && options.rejectEmbeddings) return route.fulfill({ status: 400, json: { detail: options.rejectEmbeddings } })
      if (req.method() === 'PUT') {
        const body = req.postDataJSON()
        savedPayloads.push(body)
        const prov = body.provider || 'none'
        const hasKey = body.clear_api_key ? false : (Boolean(body.api_key) || embeddingCfg.api_key_configured)
        const enabled = prov === 'ollama' || (prov === 'openai' && hasKey)
        embeddingCfg = {
          ...embeddingCfg,
          provider: prov,
          base_url: prov === 'none' ? '' : (body.base_url || embeddingCfg.defaults[prov]?.base_url || ''),
          model: prov === 'none' ? '' : (body.model || embeddingCfg.defaults[prov]?.model || ''),
          api_key_configured: hasKey,
          api_key_source: hasKey ? 'file' : null,
          status: {
            provider: prov,
            model: prov === 'none' ? null : (body.model || embeddingCfg.defaults[prov]?.model),
            base_url: prov === 'none' ? null : (body.base_url || embeddingCfg.defaults[prov]?.base_url),
            enabled,
          },
        }
      }
      return route.fulfill({ json: embeddingCfg })
    }
    if (path === '/api/settings') return route.fulfill({ json: {} })
    if (path === '/api/settings/api-keys') return route.fulfill({ json: { keys: [], env_path: '.env' } })
    if (path === '/api/platform-agents/del/candidates') return route.fulfill({ json: { platform: 'del', candidates: [], pinned: null } })
    if (path === '/api/platform-agents') return route.fulfill({ json: { agents: [{ id: 'del', name: 'Del', available: true }] } })
    if (path === '/api/chat/sessions') return route.fulfill({ json: { sessions: [] } })
    if (path === '/api/runs/active') return route.fulfill({ json: { runs: [] } })
    if (path === '/api/terminals') return route.fulfill({ json: { terminals: [] } })
    return route.fulfill({ json: [] })
  })

  return { savedPayloads, written, searches }
}

test('Settings › Memory keeps the memory list and knowledge graph behind click buttons until opened', async ({ page }) => {
  await setupStubs(page)
  await page.goto('/')
  const section = await openSettingsMemory(page)

  await expect(section.getByTestId('settings-memory-launcher')).toBeVisible()
  await expect(section.getByTestId('memory-launcher-summary')).toContainText('2 memories stored')
  await expect(page.getByTestId('memory-card')).toHaveCount(0)
  await expect(page.getByTestId('memory-knowledge-graph')).toHaveCount(0)
  await expect(section.getByTestId('memory-embeddings-settings')).toBeVisible()

  await section.getByTestId('memory-open-search').click()
  const modal = page.getByTestId('memory-browser-modal')
  await expect(modal).toBeVisible()
  await expect(modal.getByTestId('memory-search-input')).toBeFocused()
  await expect(modal.getByTestId('memory-card')).toHaveCount(2)
  await expect(modal.getByTestId('memory-knowledge-graph')).toHaveCount(0)

  await page.keyboard.press('Escape')
  await expect(modal).toHaveCount(0)
  await expect(section).toBeVisible()

  await section.getByTestId('memory-open-graph').click()
  await expect(modal).toBeVisible()
  await expect(modal.getByTestId('memory-knowledge-graph')).toBeVisible()
  await expect(modal.getByTestId('memory-card')).toHaveCount(0)
})

test('Settings › Memory lists, filters by personal/task scope, keyword-searches with None provider, and deletes a memory', async ({ page }) => {
  await setupStubs(page)
  await page.goto('/')
  const tab = await openSettingsMemoryBrowser(page, 'search')
  await expect(tab).toBeVisible()
  await expect(tab.getByTestId('memory-card')).toHaveCount(2)
  // 머리 줄은 거름 · 검색 · 보기 · Add memory · 새로 읽기뿐이다 - 검색 방식은 설정의 `Search by meaning` 줄이 말하고, 개수와 키워드 칩은 없다
  await expect(tab).not.toContainText('Keyword search')
  await expect(tab).not.toContainText('2 stored')

  // 카드 꼬리는 `agent:<id>` · `conn:<id>` 가 아니라 누가 저장했는지 사람 말이고, 열거 값(semantic · inferred)과 task id 도 풀려 있다(UI8 S65)
  const [personal, task] = [tab.getByTestId('memory-card').nth(0), tab.getByTestId('memory-card').nth(1)]
  await expect(personal.getByTestId('memory-saved-by')).toHaveText('Saved by you')
  await expect(task.getByTestId('memory-saved-by')).toHaveText('Saved by an agent')             // 로스터에 없는 에이전트는 이름 없이 중립 문장
  // 성격 없는 옛 semantic 기억은 Fact 라고 말하지 않고 비워 둔다. episodic 기억은 Event 가 꼬리 첫 말로 선다
  await expect(personal.getByTestId('memory-nature')).toHaveCount(0)
  await expect(task.getByTestId('memory-nature')).toHaveText('Event')
  await expect(personal.getByTestId('memory-saved-by')).toHaveAttribute('title', 'Confirmed')
  await expect(task.getByTestId('memory-saved-by')).toHaveAttribute('title', 'Event · Unconfirmed')
  await expect(personal).not.toContainText('Confirmed')
  await expect(personal.getByTestId('memory-status')).toHaveCount(0)
  await expect(task.getByTestId('memory-status')).toHaveText('Unconfirmed')
  await expect(personal.getByTestId('memory-place')).toHaveText('Personal')
  await expect(task.getByTestId('memory-place')).toHaveText('Task')
  // 줄의 동작(같은 일 보기 · 지우기)은 ⋯ 메뉴다(D701) - 메뉴는 body 포털이라 페이지에서 찾는다
  await task.getByRole('button', { name: 'Memory actions' }).click()
  await expect(page.getByRole('menuitem', { name: 'Same task' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(tab).not.toContainText('agent:claude')
  await expect(tab).not.toContainText('task_aaaa')

  // Personal 범위 필터 - 거른 목록은 모두 같은 범위라 범위 글이 서지 않는다
  await tab.getByTestId('memory-scope-filter').getByRole('radio', { name: 'Personal' }).click()
  await expect(tab.getByTestId('memory-card')).toHaveCount(1)
  await expect(tab.getByTestId('memory-card').first()).toContainText('concise diffs')
  await expect(tab.getByTestId('memory-card').first().getByTestId('memory-place')).toHaveCount(0)

  // Task 범위 필터
  await tab.getByTestId('memory-scope-filter').getByRole('radio', { name: 'Task' }).click()
  await expect(tab.getByTestId('memory-card')).toHaveCount(1)
  await expect(tab.getByTestId('memory-card').first()).toContainText('PostgreSQL 16')

  // 전체 범위 + 키워드 검색 (None 임베딩에서도 동작)
  await tab.getByTestId('memory-scope-filter').getByRole('radio', { name: 'All' }).click()
  await tab.getByTestId('memory-search-input').fill('PostgreSQL')
  await expect(tab.getByTestId('memory-card')).toHaveCount(1)
  // 검색이 어떻게 맞췄는지는 `Mode:` 칩(UI8 S65)도 ⓘ 도 아니다 - 결과로 충분해 그 설명을 걷었다(D750)
  await expect(tab).not.toContainText('Mode:')
  await expect(tab.getByRole('button', { name: 'About how these results were matched' })).toHaveCount(0)

  // 삭제 확인 및 실행
  await tab.getByTestId('memory-card').first().getByRole('button', { name: 'Memory actions' }).click()
  await page.getByRole('menuitem', { name: 'Delete memory' }).click()
  await page.getByTestId('ask-box').getByRole('button', { name: 'Delete memory', exact: true }).click()
  await expect(tab.getByTestId('memory-card')).toHaveCount(0)
})

// ── 놓인 자리(D770) — 프로젝트 · 팀 · 에이전트의 이름으로 보이고 골라 본다. 확인과 고치기는 줄에서 한다 ──
const SITE = 'project:0123456789abcdef'
const placed = (id, body, extra) => ({
  id, scope: 'personal', task_id: null, kind: 'semantic', status: 'confirmed', body, tags: [], version: 1,
  provenance: { origin: 'agent_api', agent: 'basic:claudeAgent', connection: null }, agent_name: 'Claude',
  created_at: '2026-12-20T01:00:00Z', updated_at: '2026-12-20T01:00:00Z', ...extra,
})
const PLACED = () => [
  placed('mem_site', 'Site deploys from main.', { scope: 'task', task_id: SITE, place_name: 'Site', status: 'inferred' }),
  placed('mem_docs', 'Docs use Vale.', { scope: 'task', task_id: 'project:fedcba9876543210', place_name: 'Docs' }),
  placed('mem_team', 'Tag before building.', { scope: 'task', task_id: 'team:release', place_name: 'Release team' }),
  placed('mem_own', 'My own checklist.', { scope: 'agent', owner_agent_id: 'personal:grok-bot', place_name: 'Grok Bot', agent_name: 'Grok Bot',
    provenance: { origin: 'agent_api', agent: 'grok-bot', connection: 'grok-bot' } }),
  placed('mem_me', 'Prefers short replies.', {}),
]
const cardOf = (browser, id) => browser.locator(`[data-testid="memory-card"][data-memory-id="${id}"]`)
const pick = (browser, name) => browser.getByTestId('memory-scope-filter').getByRole('radio', { name, exact: true }).click()
async function rowAction(page, card, name) {
  await card.getByRole('button', { name: 'Memory actions' }).click()
  await page.getByRole('menuitem', { name, exact: true }).click()
}

test('each memory names its project, team or agent, and the filters gather them', async ({ page }) => {
  await setupStubs(page, { memories: PLACED() })
  const browser = await openMemory(page)
  await expect(browser.getByTestId('memory-card')).toHaveCount(5)
  await expect(cardOf(browser, 'mem_site').getByTestId('memory-place')).toHaveText('Site')
  await expect(cardOf(browser, 'mem_site').getByTestId('memory-saved-by')).toHaveText('Saved by Claude')
  await expect(cardOf(browser, 'mem_team').getByTestId('memory-place')).toHaveText('Release team')
  // 에이전트 자신의 기억은 자리의 이름이 곧 쓴 쪽이다 - 같은 이름을 두 번 쓰지 않는다
  await expect(cardOf(browser, 'mem_own').getByTestId('memory-place')).toHaveText('Grok Bot')
  await expect(cardOf(browser, 'mem_own').getByTestId('memory-saved-by')).toHaveCount(0)
  await expect(browser).not.toContainText('project:')
  await expect(browser).not.toContainText('team:')

  await pick(browser, 'Projects')
  await expect(browser.getByTestId('memory-card')).toHaveCount(2)
  await expect(cardOf(browser, 'mem_docs').getByTestId('memory-place')).toHaveText('Docs')
  await pick(browser, 'Agents')
  await expect(browser.getByTestId('memory-card')).toHaveCount(1)
  await pick(browser, 'Tasks')
  await expect(browser.getByTestId('memory-card')).toHaveCount(1)
  await expect(browser.getByTestId('memory-place')).toHaveText('Release team')

  // 한 프로젝트만 보기 - 칩은 프로젝트의 이름이다
  await pick(browser, 'All')
  await rowAction(page, cardOf(browser, 'mem_site'), 'Same project')
  await expect(browser.getByTestId('memory-card')).toHaveCount(1)
  await expect(browser.getByTestId('memory-only')).toHaveText('Site ×')
  await browser.getByTestId('memory-only').click()
  await expect(browser.getByTestId('memory-card')).toHaveCount(2)
})

test('memory cards show their nature first, hide category tags, and filter by kind without overflowing at 390px', async ({ page }) => {
  const rows = [
    placed('mem_dec', 'Keep SQLite WAL mode for local memory.', {
      scope: 'task', task_id: SITE, place_name: 'nabla-dev', category: 'decision', tags: ['category:decision', 'sqlite'], agent_name: 'Claude',
    }),
    placed('mem_fact', 'Owner prefers concise Korean PR descriptions.', {
      scope: 'personal', category: 'fact', tags: ['category:fact', 'prefs'], provenance: { origin: 'human' },
    }),
    placed('mem_proc', 'Run hard_stop_check before opening a PR.', {
      scope: 'task', task_id: SITE, place_name: 'nabla-dev', category: 'procedure', tags: ['category:procedure', 'pr'], agent_name: 'Codex',
    }),
    placed('mem_evt', 'Finished memory category migration.', {
      scope: 'task', task_id: SITE, place_name: 'nabla-dev', kind: 'episodic', status: 'inferred', tags: ['auto-capture'],
      provenance: { origin: 'run_promotion', agent: 'nabla:chat-capture' },
    }),
    placed('mem_old', 'Legacy untyped semantic entry stays untyped.', {
      scope: 'personal', kind: 'semantic', tags: ['legacy'], provenance: { origin: 'human' },
    }),
  ]
  const { searches } = await setupStubs(page, { memories: rows })
  const browser = await openMemory(page)

  await expect(cardOf(browser, 'mem_dec').getByTestId('memory-nature')).toHaveText('Decision')
  await expect(cardOf(browser, 'mem_fact').getByTestId('memory-nature')).toHaveText('Fact')
  await expect(cardOf(browser, 'mem_proc').getByTestId('memory-nature')).toHaveText('How-to')
  await expect(cardOf(browser, 'mem_evt').getByTestId('memory-nature')).toHaveText('Event')
  await expect(cardOf(browser, 'mem_old').getByTestId('memory-nature')).toHaveCount(0)

  // 성격이 꼬리 첫 말로 서고(`How-to · nabla-dev · Saved by Codex`), `category:` 태그는 보이지 않는다
  const procCard = cardOf(browser, 'mem_proc')
  await expect(procCard).toContainText('How-to')
  await expect(procCard).toContainText('#pr')
  await expect(procCard).not.toContainText('#category:')
  await expect(browser).not.toContainText('#category:')

  const filter = browser.getByTestId('memory-nature-filter')
  await expect(filter).toHaveValue('')
  await expect(filter.locator('option')).toHaveText(['Any kind', 'Decisions', 'Facts', 'How-tos', 'Events'])
  // 거름이 하나 늘어도 1280 폭의 줄은 하나다 - 찾기 칸이 줄어든다
  const middle = async (id) => { const box = await browser.getByTestId(id).boundingBox(); return box.y + box.height / 2 }
  expect(Math.abs(await middle('memory-nature-filter') - await middle('memory-add-toggle'))).toBeLessThanOrEqual(2)

  await filter.selectOption('decision')
  await expect(browser.getByTestId('memory-card')).toHaveCount(1)
  await expect(cardOf(browser, 'mem_dec')).toBeVisible()
  expect(searches.at(-1)).toMatchObject({ category: 'decision', kind: '' })

  await filter.selectOption('fact')
  await expect(browser.getByTestId('memory-card')).toHaveCount(1)
  await expect(cardOf(browser, 'mem_fact')).toBeVisible()
  expect(searches.at(-1)).toMatchObject({ category: 'fact', kind: '' })

  await filter.selectOption('procedure')
  await expect(browser.getByTestId('memory-card')).toHaveCount(1)
  await expect(cardOf(browser, 'mem_proc')).toBeVisible()
  expect(searches.at(-1)).toMatchObject({ category: 'procedure', kind: '' })

  await filter.selectOption('episodic')
  await expect(browser.getByTestId('memory-card')).toHaveCount(1)
  await expect(cardOf(browser, 'mem_evt')).toBeVisible()
  expect(searches.at(-1)).toMatchObject({ category: '', kind: 'episodic' })

  // `Clear filters` 가 성격 거름도 함께 지운다
  await pick(browser, 'Personal')
  await expect(browser.getByTestId('memory-empty')).toContainText('No matching memories')
  await browser.getByRole('button', { name: 'Clear filters' }).click()
  await expect(filter).toHaveValue('')
  await expect(browser.getByTestId('memory-card')).toHaveCount(5)

  // `Reset filters` 도 성격 거름을 함께 지운다
  await filter.selectOption('decision')
  await cardOf(browser, 'mem_dec').getByRole('button', { name: '#sqlite' }).click()
  await browser.getByRole('button', { name: 'Reset filters' }).click()
  await expect(filter).toHaveValue('')
  await expect(browser.getByTestId('memory-card')).toHaveCount(5)

  // 그래프 보기에는 성격 거름이 서지 않는다
  await browser.getByTestId('memory-view-mode').getByRole('radio', { name: 'Graph', exact: true }).click()
  await expect(browser.getByTestId('memory-nature-filter')).toHaveCount(0)
  await browser.getByTestId('memory-view-mode').getByRole('radio', { name: 'Split', exact: true }).click()
  await expect(browser.getByTestId('memory-nature-filter')).toBeVisible()
  await browser.getByTestId('memory-view-mode').getByRole('radio', { name: 'List', exact: true }).click()

  // 390 폭에서 줄이 가로로 넘치지 않는다
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(browser.getByTestId('memory-nature-filter')).toBeVisible()
  const overflow = await page.evaluate(() => {
    const modal = document.querySelector('[data-testid="memory-browser-modal"]')
    return {
      doc: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      modal: modal ? modal.scrollWidth - modal.clientWidth : 0,
    }
  })
  expect(overflow.doc).toBeLessThanOrEqual(1)
  expect(overflow.modal).toBeLessThanOrEqual(1)
})

test('a person confirms an unconfirmed memory and edits one in its row', async ({ page }) => {
  const { written } = await setupStubs(page, { memories: PLACED() })
  const browser = await openMemory(page)
  const site = cardOf(browser, 'mem_site')
  await expect(site.getByTestId('memory-status')).toHaveText('Unconfirmed')
  await rowAction(page, site, 'Confirm')
  await expect(site.getByTestId('memory-status')).toHaveCount(0)
  await expect(site.getByTestId('memory-place')).toHaveText('Site')
  await site.getByRole('button', { name: 'Memory actions' }).click()
  await expect(page.getByRole('menuitem', { name: 'Confirm', exact: true })).toHaveCount(0)
  await page.getByRole('menuitem', { name: 'Edit', exact: true }).click()

  const text = site.getByTestId('memory-edit-body')
  await expect(text).toBeFocused()
  await expect(text).toHaveValue('Site deploys from main.')
  await text.fill('Site deploys from the release branch.')
  await site.getByTestId('memory-edit-save').click()
  await expect(site.getByTestId('memory-edit-form')).toHaveCount(0)
  await expect(site).toContainText('Site deploys from the release branch.')
  expect(written).toEqual([{ operation: 'replace', id: 'mem_site', expected_version: 2, body: 'Site deploys from the release branch.' }])

  // 그만두면 그대로다
  await rowAction(page, site, 'Edit')
  await site.getByTestId('memory-edit-body').fill('Something else.')
  await site.getByRole('button', { name: 'Cancel' }).click()
  await expect(site).toContainText('Site deploys from the release branch.')
  expect(written).toHaveLength(1)
})

test('an edit that lost the race shows the newer text and keeps the draft', async ({ page }) => {
  const { written } = await setupStubs(page, { memories: PLACED(), meanwhile: 'Site deploys from the main branch at noon.' })
  const browser = await openMemory(page)
  const site = cardOf(browser, 'mem_site')
  await rowAction(page, site, 'Edit')
  await site.getByTestId('memory-edit-body').fill('Site deploys on Friday.')
  await site.getByTestId('memory-edit-save').click()
  await expect(site.getByTestId('memory-edit-changed')).toHaveText('Changed meanwhile: Site deploys from the main branch at noon.')
  await expect(site.getByTestId('memory-edit-body')).toHaveValue('Site deploys on Friday.')
  await site.getByTestId('memory-edit-save').click()
  await expect(site.getByTestId('memory-edit-form')).toHaveCount(0)
  await expect(site).toContainText('Site deploys on Friday.')
  expect(written.map((w) => w.expected_version)).toEqual([1, 2])
})

test('a person keeps a note with a project', async ({ page }) => {
  const { written } = await setupStubs(page, { memories: PLACED(), projects: [{ project_id: '0123456789abcdef', name: 'Site' }, { project_id: 'fedcba9876543210', name: 'Docs' }] })
  const browser = await openMemory(page)
  await browser.getByTestId('memory-add-toggle').click()
  await browser.getByTestId('memory-add-body').fill('The site uses pnpm.')
  await expect(browser.getByTestId('memory-add-place')).toHaveValue('')
  await browser.getByTestId('memory-add-place').selectOption({ label: 'Site' })
  await browser.getByTestId('memory-add-save').click()
  await expect(browser.getByTestId('memory-add-form')).toHaveCount(0)
  await expect(browser.getByTestId('memory-card').first()).toContainText('The site uses pnpm.')

  // 한 프로젝트만 보고 있으면 그 프로젝트가 처음 값이다
  await rowAction(page, cardOf(browser, 'mem_docs'), 'Same project')
  await browser.getByTestId('memory-add-toggle').click()
  await expect(browser.getByTestId('memory-add-place')).toHaveValue('project:fedcba9876543210')
  await browser.getByTestId('memory-add-body').fill('Docs build with Hugo.')
  await browser.getByTestId('memory-add-save').click()
  await expect.poll(() => written.length).toBe(2)
  expect(written.map(({ scope, task_id }) => [scope, task_id])).toEqual([['task', SITE], ['task', 'project:fedcba9876543210']])
})

// ── 빈 저장소(D470) — 제목과 주 동작만 보이고, 까닭은 단추로 펼친다 ──
async function openMemory(page) {
  await page.goto('/')
  return openSettingsMemoryBrowser(page, 'search')
}

test('an empty Settings › Memory shows a title and one action, and explains the local SQLite database on request', async ({ page }) => {
  await setupStubs(page, { memories: [], storage: { backend: 'sqlite', path: 'C:\\data\\memory\\memory.sqlite', exists: false } })
  await openMemory(page)
  const empty = page.getByTestId('memory-empty')
  await expect(empty).toHaveText(/^\s*No memories yet\s*Why is this empty\?\s*$/)      // 제목과 주 동작뿐 — 설명 문단이 없다
  await expect(page.getByTestId('memory-empty-why')).toHaveCount(0)

  const toggle = page.getByTestId('memory-empty-toggle')
  await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-expanded', 'true')
  const why = page.getByTestId('memory-empty-why')
  await expect(why).toContainText('Stored in a local SQLite database that is missing')
  await expect(why).toContainText('Add a memory here')
  await expect(why).toContainText('finished runs and substantive chats automatically')
  await expect(why).not.toContainText('memory_write')                                 // 도구 이름은 화면에 없다(UI8 S65)

  // 파일 경로는 `Show location` 이 펼칠 때만 보이고, 복사 단추가 클립보드로 보낸다
  await expect(why).not.toContainText('memory.sqlite')
  await expect(page.getByTestId('memory-location')).toHaveCount(0)
  const show = why.getByTestId('memory-show-location')
  await expect(show).toHaveText('Show location')
  await show.click()
  await expect(show).toHaveText('Hide location')
  await expect(page.getByTestId('memory-location')).toContainText('C:\\data\\memory\\memory.sqlite')
  await expect(page.getByTestId('memory-location-note')).toContainText('SQLite database')
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write']).catch(() => {})
  await page.getByTestId('memory-copy-location').click()
  await expect(page.getByTestId('memory-copy-location')).toHaveText(/^(Copied|Copy failed)$/)
  await show.click()
  await expect(page.getByTestId('memory-location')).toHaveCount(0)

  await toggle.click()
  await expect(page.getByTestId('memory-empty-why')).toHaveCount(0)
})

test('a person can add a personal memory directly from Settings › Memory', async ({ page }) => {
  await setupStubs(page, { memories: [], storage: { backend: 'sqlite', path: 'C:\\data\\memory\\memory.sqlite', exists: true } })
  const browser = await openMemory(page)
  await expect(browser.getByTestId('memory-empty')).toBeVisible()
  await browser.getByTestId('memory-add-toggle').click()
  await browser.getByTestId('memory-add-body').fill('Always run pytest in a short worktree path on Windows.')
  await browser.getByTestId('memory-add-tags').fill('windows, pytest')
  await browser.getByTestId('memory-add-save').click()
  await expect(browser.getByTestId('memory-add-form')).toHaveCount(0)
  await expect(browser.getByTestId('memory-card')).toHaveCount(1)
  await expect(browser.getByTestId('memory-card').first()).toContainText('Always run pytest in a short worktree path on Windows.')
  await expect(browser.getByTestId('memory-card').first()).toContainText('#windows')
  await expect(browser.getByTestId('memory-card').first()).toContainText('#pytest')
})

test('an empty PostgreSQL-backed Settings › Memory names the database and no file', async ({ page }) => {
  await setupStubs(page, { memories: [], storage: { backend: 'postgresql', path: null } })
  await openMemory(page)
  await page.getByTestId('memory-empty-toggle').click()
  const why = page.getByTestId('memory-empty-why')
  await expect(why).toContainText('Stored in PostgreSQL (the Nabla database)')
  await expect(why).not.toContainText('local SQLite')
  await expect(why.getByTestId('memory-show-location')).toHaveCount(0)               // 파일이 없으니 보여 줄 위치도 없다
})

test('a local file that exists but is empty is not described as missing', async ({ page }) => {
  await setupStubs(page, { memories: [], storage: { backend: 'sqlite', path: 'C:\\data\\memory\\memory.sqlite', exists: true } })
  await openMemory(page)
  await page.getByTestId('memory-empty-toggle').click()
  const why = page.getByTestId('memory-empty-why')
  await expect(why).toContainText('Stored in a local SQLite database')
  await expect(why).not.toContainText('not created yet')
})

// 실제 서버의 모양 그대로다 — 저장소를 못 열면 상태 라우트는 200 에 `available: false` 와 까닭을, 검색은 503 을 준다. 검색이 실패해도 상태가 화면에 닿아야 한다
// (예전에는 `Promise.all` 이 검색의 실패에 상태까지 버려 "No memories yet" 와 빨간 띠만 보였다).
for (const search of [{ searchFails: 'The memory database is busy or cannot be opened right now' }, {}]) {
  test(`a store that cannot be opened says so in one line instead of "No memories yet" (search ${search.searchFails ? 'answers 503' : 'answers 200'})`, async ({ page }) => {
    await setupStubs(page, {
      memories: [],
      storage: { backend: 'sqlite', path: 'C:\\data\\memory\\memory.sqlite', exists: false },
      status: { available: false, entries: undefined, reason: 'The memory database is busy or cannot be opened right now' },
      ...search,
    })
    await expectUnavailable(await openMemory(page))
  })
}

// 교차 검토(Codex)가 P2 로 짚은 두 자리 — 처음 판은 상태가 `available: false` 이기만 하면 빨간 띠를 접어서, 한 줄이 안 서는 곳에서 장애가 가려졌다.
const DOWN = 'The memory database is busy or cannot be opened right now'

// 빨간 한 줄과 Retry 뿐이다 - 까닭은 접힌 Details 에 있고 같은 말을 띠로 또 띄우지 않는다(D736)
async function expectUnavailable(browser) {
  const line = browser.getByTestId('memory-unavailable')
  await expect(line.getByText('Memory is not available', { exact: true })).toBeVisible()
  await expect(line.getByText(DOWN)).toBeHidden()
  await expect(browser.getByRole('alert')).toHaveCount(1)
  await expect(browser.getByRole('button', { name: 'Retry' })).toHaveCount(1)
  await expect(browser.getByTestId('memory-empty')).toHaveCount(0)
}

test('a store that cannot be opened is not reported as "No matching memories" under a filter', async ({ page }) => {
  await setupStubs(page, { memories: [], storage: { backend: 'sqlite', path: 'C:\\data\\memory\\memory.sqlite', exists: false },
    status: { available: false, entries: undefined, reason: DOWN }, searchFails: DOWN })
  const browser = await openMemory(page)
  await page.getByTestId('memory-scope-filter').getByRole('radio', { name: 'Personal' }).click()
  await expectUnavailable(browser)
  await page.getByTestId('memory-scope-filter').getByRole('radio', { name: 'All' }).click()
  await page.getByTestId('memory-search-input').fill('anything')
  await expectUnavailable(browser)
})

test('an outage after a list was shown keeps the list and the red banner says what failed', async ({ page }) => {
  const outage = { on: false, reason: DOWN }
  await setupStubs(page, { storage: { backend: 'sqlite', path: 'C:\\data\\memory\\memory.sqlite', exists: true }, outage })
  const browser = await openMemory(page)
  await expect(page.getByTestId('memory-card')).toHaveCount(2)
  outage.on = true
  await browser.getByRole('button', { name: 'Refresh' }).click()
  // 띠는 한 줄이고(공용 errorText), 서버가 한 말은 그 아래 접힌 Details 에 그대로 있다
  await expect(browser.getByRole('alert').filter({ hasText: "Couldn't load the memories" })).toBeVisible()
  await expect(browser.getByTestId('memory-error-details')).toContainText(DOWN)
  await expect(browser.getByRole('button', { name: 'Retry' })).toBeVisible()
  await expect(page.getByTestId('memory-card')).toHaveCount(2)                 // 화면에 있던 목록은 그대로다
  await expect(page.getByTestId('memory-unavailable')).toHaveCount(0)          // 목록이 남은 자리라 띠가 말한다
  outage.on = false
  await browser.getByRole('button', { name: 'Retry' }).click()
  await expect(browser.getByRole('alert')).toHaveCount(0)                      // 돌아오면 띠가 걷힌다
  await expect(page.getByTestId('memory-card')).toHaveCount(2)
})

test('a local file that cannot be looked at is not described as missing', async ({ page }) => {
  await setupStubs(page, { memories: [], storage: { backend: 'sqlite', path: 'C:\\data\\memory\\memory.sqlite', exists: null } })
  await openMemory(page)
  await page.getByTestId('memory-empty-toggle').click()
  const why = page.getByTestId('memory-empty-why')
  await expect(why).toContainText('Stored in a local SQLite database')
  await expect(why).not.toContainText('missing')
})

test('a failing search with a healthy store keeps the red banner and its Retry', async ({ page }) => {
  await setupStubs(page, { memories: [], storage: { backend: 'postgresql', path: null }, searchFails: 'search blew up', searchStatus: 500 })
  const browser = await openMemory(page)
  await expect(browser.getByRole('alert').filter({ hasText: "Couldn't load the memories" })).toBeVisible()
  await expect(browser.getByTestId('memory-error-details')).toContainText('search blew up')
  await expect(browser.getByRole('button', { name: 'Retry' })).toBeVisible()
  await expect(page.getByTestId('memory-empty')).toContainText('No memories yet')   // 저장소는 멀쩡하다 — "not available" 로 바꾸지 않는다
})

test('entries that are all retired are not described as an empty store', async ({ page }) => {
  await setupStubs(page, { memories: [], storage: { backend: 'sqlite', path: 'C:\\data\\memory\\memory.sqlite', exists: true }, status: { entries: 3 } })
  await openMemory(page)
  await expect(page.getByTestId('memory-empty')).toContainText('No active memories')
  await page.getByTestId('memory-empty-toggle').click()
  await expect(page.getByTestId('memory-empty-why')).toContainText('The store holds 3 entries, but none are active')
})

// 뜻으로 찾기(D798) - 저장된 기억 · 내 노트와 같은 묶음의 한 줄이다. 켤 때만 주소 · 모델 · 키의 줄이 서고 저장 단추는 저장할 것이 있을 때만 있다
async function openMeaning(page, options) {
  const stubs = await setupStubs(page, options)
  await page.goto('/')
  await railItem(page, 'Settings').click()                  // 레일의 톱니 - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  await page.getByTestId('settings-nav-memory').click()     // D670 - 절마다 따로 보인다
  const section = page.getByRole('dialog', { name: 'Settings' }).getByTestId('memory-embeddings-settings')
  await expect(section).toBeVisible()
  return { ...stubs, section, save: section.getByRole('button', { name: 'Save', exact: true }) }
}

test('Search by meaning goes from Off to Ollama to an OpenAI-compatible server, saves only what changed and never displays the API key', async ({ page }) => {
  const { savedPayloads, section, save } = await openMeaning(page)
  await expect(page.getByTestId('settings-memory-launcher').getByTestId('memory-embeddings-settings')).toHaveCount(1)
  await expect(section.getByRole('radio', { name: 'Off', exact: true })).toHaveAttribute('aria-checked', 'true')
  await expect(section.getByRole('textbox')).toHaveCount(0)
  await expect(save).toHaveCount(0)

  // Ollama 선택 및 기본값 확인 후 저장
  await section.getByRole('radio', { name: 'Ollama', exact: true }).click()
  await expect(section.getByLabel('Server address')).toHaveValue('http://127.0.0.1:11434')
  await expect(section.getByLabel('Model')).toHaveValue('nomic-embed-text')
  await save.click()
  await expect.poll(() => savedPayloads.length).toBe(1)
  expect(savedPayloads[0]).toEqual({
    provider: 'ollama',
    base_url: 'http://127.0.0.1:11434',
    model: 'nomic-embed-text',
  })
  await expect(section.getByRole('status')).toHaveText('Saved')
  await expect(save).toHaveCount(0)

  // OpenAI-compatible 선택 및 키 저장 (저장 뒤 입력칸은 비워지고 키는 절대 화면에 표시되지 않는다)
  await section.getByRole('radio', { name: 'OpenAI-compatible', exact: true }).click()
  await expect(section.getByLabel('Server address')).toHaveValue('https://api.openai.com/v1')
  await expect(section.getByLabel('Model')).toHaveValue('text-embedding-3-small')
  await section.getByLabel('API key').fill('sk-secret-never-shown-9999')
  await save.click()
  await expect.poll(() => savedPayloads.length).toBe(2)
  await expect(section.getByLabel('API key')).toHaveValue('')
  await expect(section).toContainText('Saved on this computer')
  await expect(section).not.toContainText('sk-secret-never-shown-9999')
  await expect(section).not.toContainText('9999')

  // 끄는 것도 저장해야 꺼진다 - 저장하기 전에 되돌리면 앞의 칸이 그대로다
  await section.getByRole('radio', { name: 'Off', exact: true }).click()
  await expect(save).toBeVisible()
  expect(savedPayloads).toHaveLength(2)
  await section.getByRole('radio', { name: 'OpenAI-compatible', exact: true }).click()
  await expect(section.getByLabel('Model')).toHaveValue('text-embedding-3-small')
  await expect(save).toHaveCount(0)
})

test('an embedding model found on this computer turns Search by meaning on with one click, and the row says how many memories are left', async ({ page }) => {
  const status = { vectors_pending: 3 }
  const { savedPayloads, section, save } = await openMeaning(page, {
    status,
    found: [{ id: 'bge-m3', ref: 'ollama:bge-m3', role: 'embedding', server_kind: 'ollama', ollama_root: 'http://127.0.0.1:11434', base_url: 'http://127.0.0.1:11434/v1' }],
  })
  await expect(section.getByTestId('memory-meaning-waiting')).toHaveCount(0)      // 꺼져 있으면 남은 것을 세지 않는다
  await section.getByRole('button', { name: 'Use bge-m3 on this computer' }).click()
  await expect.poll(() => savedPayloads).toEqual([{ provider: 'ollama', base_url: 'http://127.0.0.1:11434', model: 'bge-m3' }])
  await expect(section.getByRole('radio', { name: 'Ollama', exact: true })).toHaveAttribute('aria-checked', 'true')
  await expect(section.getByRole('button', { name: 'Use bge-m3 on this computer' })).toHaveCount(0)
  await expect(save).toHaveCount(0)
  await expect(section.getByTestId('memory-meaning-waiting')).toHaveText('3 memories still to read')
  status.vectors_pending = 0
  await expect(section.getByTestId('memory-meaning-waiting')).toHaveCount(0, { timeout: 12_000 })

  // 껐다가 다시 고르면 깔리지 않은 기본 모델이 아니라 찾은 모델이 먼저 선다
  await section.getByRole('radio', { name: 'Off', exact: true }).click()
  await save.click()
  await expect.poll(() => savedPayloads.at(-1)).toEqual({ provider: 'none' })
  await section.getByRole('radio', { name: 'Ollama', exact: true }).click()
  await expect(section.getByLabel('Model')).toHaveValue('bge-m3')
})

const ONLINE = {
  provider: 'openai', base_url: 'https://api.openai.com/v1', model: 'text-embedding-3-small', api_key_configured: true, api_key_source: 'file',
  status: { provider: 'openai', model: 'text-embedding-3-small', base_url: 'https://api.openai.com/v1', enabled: true },
}

test('Remove key asks first, removes only the key and leaves a draft as it was', async ({ page }) => {
  const { savedPayloads, section, save } = await openMeaning(page, { embeddings: ONLINE })
  await section.getByLabel('Model').fill('text-embedding-3-large')
  const remove = section.getByRole('button', { name: 'Remove key' })
  const ask = page.getByTestId('ask-box')
  await remove.click()
  await ask.getByRole('button', { name: 'Cancel' }).click()
  await expect(ask).toHaveCount(0)
  expect(savedPayloads).toHaveLength(0)

  await remove.click()
  await ask.getByRole('button', { name: 'Remove key' }).click()
  await expect.poll(() => savedPayloads).toEqual([{ provider: 'openai', base_url: ONLINE.base_url, model: ONLINE.model, clear_api_key: true }])
  await expect(section).toContainText('Not needed for a server on this computer')
  await expect(remove).toHaveCount(0)
  await expect(section.getByLabel('Model')).toHaveValue('text-embedding-3-large')
  await expect(save).toBeVisible()
})

test('a key set outside Nabla has no Remove key', async ({ page }) => {
  const { section } = await openMeaning(page, { embeddings: { ...ONLINE, api_key_source: 'env' } })
  await expect(section).toContainText('Set outside Nabla')
  await expect(section.getByRole('button', { name: 'Remove key' })).toHaveCount(0)
})

test('on a phone the server fields stand under their names at full width', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await setupStubs(page, { embeddings: ONLINE })
  await page.goto('/#settings/memory')
  const section = page.getByTestId('memory-embeddings-settings')
  for (const name of ['Server address', 'Model', 'API key']) {
    const title = await section.getByText(name, { exact: true }).boundingBox()
    const field = await section.getByLabel(name).boundingBox()
    expect(title.height, name).toBeLessThan(30)                       // 이름이 한 줄이다 - 한 글자씩 세로로 떨어지지 않는다
    expect(field.y, name).toBeGreaterThanOrEqual(title.y + title.height)
    expect(field.width, name).toBeGreaterThan(290)
  }
})

test('a setting that fails to save keeps what was typed and says so in one line', async ({ page }) => {
  const { section, save } = await openMeaning(page, { rejectEmbeddings: 'base_url must not hold a user name or a password' })
  await section.getByRole('radio', { name: 'Ollama', exact: true }).click()
  await section.getByLabel('Server address').fill('http://127.0.0.1:9')
  await save.click()
  await expect(section.getByText(/^Couldn't save search by meaning/)).toBeVisible()
  await expect(section.getByLabel('Server address')).toHaveValue('http://127.0.0.1:9')
  await expect(save).toBeEnabled()
})
