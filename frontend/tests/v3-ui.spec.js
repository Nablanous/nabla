// 3차 — 서버 2차 수정이 만든 화면 몫(V2-S-3·V2-S-5·삭제 409·UNC·폴링 커서). 실모델은 부르지 않는다.
// 번들 두 건은 서버에 모델과 팀을 실제로 들이므로 NABLA_MOCK=1 격리 인스턴스에서만 돈다(NABLA_MOCK_E2E=1 — 없으면 skip).
// 번들은 스펙이 만든다(tests/zip.js) — 선언한 명령은 **없는 경로**라 어떤 경우에도 이 기계에서 무엇도 뜨지 않는다.
import { test, expect } from './nablaTest.js'
import { removeModel, removeTeam } from './cleanup.js'
import { makeZip } from './zip.js'
import { openAgentTeams } from './agentHub.js'
import { openInbox, pickTab } from './frame.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const MOCK = process.env.NABLA_MOCK_E2E === '1'
const WS_KEYS = ['nabla.workspace', 'nabla.chat.workspace', 'nabla.run.workspace']
const HELD = 'runs/2026-09-25/run_x/run.json is in use by another process — close it or try again in a moment'

async function clearWorkspaces(page) {
  await page.addInitScript((keys) => {
    try { for (const k of keys) localStorage.removeItem(k) } catch {}
  }, WS_KEYS)
}

// 위험 번들 — 새 CLI 모델(가짜 명령·인자·무인 명령 둘)과 권한을 full 로 올리는 노드 하나. 노드는 첫 모델을 쓴다
function riskyBundle(suffix, modelIds = [`v3-risky-${suffix}`]) {
  const [modelId] = modelIds
  const teamId = `v3_bundle_${suffix}`
  const fake = 'C:/nabla-v3-not-a-real-tool/fake-cli.exe'
  const models = modelIds.map((id) => ({
    id, interface: 'cli', adapter: 'external', command: fake,
    cli: { args: ['--prompt', '{prompt}', '--quiet'] }, cli_model: 'fake-1', submodels: ['fake-1'],
    auth_probe: { command: [fake, 'auth', 'status'], unauthenticated_marker: 'not logged in' },
    models_command: [fake, 'models', '--list'],
  }))
  const structure = {
    meta: { id: teamId, name: `V3 bundle ${suffix}`, version: 1, status: 'draft' },
    graph: {
      nodes: [{ id: 'worker', model: { id: modelId }, role: { title: 'Worker' }, role_prompt: 'Do the work.', permission: 'full' }],
      edges: [], parallel_groups: [], final_output: 'worker',
    },
    policy: { workspace: 'none', max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
  }
  const manifest = { kind: 'architecture', format_version: 4, name: structure.meta.name }
  const zip = makeZip({ 'manifest.json': JSON.stringify(manifest), 'structure.json': JSON.stringify(structure),
    'models_required.json': JSON.stringify(models) })
  return { modelId, teamId, fake, zip }
}

async function importFile(page, name, buffer) {
  await page.goto('/')
  await openAgentTeams(page)
  await expect(page.getByTestId('team-list')).toBeVisible()
  await page.locator('input[type="file"][accept=".zip,application/zip"]').setInputFiles({ name, mimeType: 'application/zip', buffer })
}

async function importFromBuildHome(page, b) {
  await importFile(page, `${b.teamId}.nabla.zip`, b.zip)
  const review = page.getByRole('dialog', { name: 'Review this bundle before importing' })
  await expect(review).toBeVisible()
  return review
}

const named = (id) => new RegExp(id.replace(/[-_]/g, ' '), 'i')          // 화면은 id 를 낱말로 푼 이름을 보인다
const modelRow = async (request, id) => (await (await request.get(`${API}/api/registry/models`)).json()).find((m) => m.id === id)

test.describe('bundle import trust review (mock backend)', () => {
  test.skip(!MOCK, 'Imports a bundle into the server — needs the isolated NABLA_MOCK=1 instance (NABLA_MOCK_E2E=1).')

  test('models whose ids look alike keep different names, and the exact id is in the closed details', async ({ page }) => {
    const b = riskyBundle(Math.random().toString(36).slice(2, 8), ['alpha-5.1', 'beta-5.1', 'beta_5.1'])
    await clearWorkspaces(page)
    const review = await importFromBuildHome(page, b)
    const models = review.getByTestId('bundle-risk-models')
    await expect(models.locator('summary')).toHaveText(['Alpha 5.1', 'beta-5.1', 'beta_5.1'])
    await expect(models.getByText('alpha-5.1', { exact: true })).toBeHidden()
    await models.getByText('Alpha 5.1', { exact: true }).click()
    await expect(models.getByText('alpha-5.1', { exact: true })).toBeVisible()
  })

  test('the risk list is readable; by default the model comes in off and the node setting is removed; Enable turns it on', async ({ page, request }) => {
    const b = riskyBundle(Math.random().toString(36).slice(2, 8))
    await clearWorkspaces(page)
    try {
      const review = await importFromBuildHome(page, b)
      const models = review.getByTestId('bundle-risk-models')
      await expect(models).toContainText(named(b.modelId))
      await expect(models).toContainText(b.fake)
      await expect(models).toContainText('--prompt {prompt} --quiet')
      await expect(models).toContainText('Login check — runs without a team')
      await expect(models).toContainText('Model list command — runs without a team')
      await expect(review.getByTestId('bundle-risk-nodes')).toContainText(named(`${b.teamId} › worker — full permission`))
      await expect(review.getByRole('button', { name: 'Import with these turned off' })).toBeFocused()   // 기본 선택
      await review.getByRole('button', { name: 'Import with these turned off' }).click()

      const result = page.getByRole('dialog', { name: 'Import result' })
      await expect(result.getByTestId('import-disabled-models')).toContainText(named(b.modelId))
      await expect(result.getByTestId('import-neutralized-nodes')).toContainText(named(`${b.teamId} › worker — full permission`))
      const off = await modelRow(request, b.modelId)
      expect(off.available).toBe(false)
      expect(off.unavailable_reason).toMatch(/^Imported from a bundle/)
      expect(off.auth_probe).toBeUndefined()           // 팀 실행 없이 도는 명령은 서버가 뺐다
      expect(off.models_command).toBeUndefined()
      const team = await (await request.get(`${API}/api/structures/${b.teamId}`)).json()
      expect(team.graph.nodes[0].permission).toBeUndefined()
      await result.getByRole('button', { name: 'Done' }).click()
      await page.getByTestId('team-detail').getByRole('button', { name: 'Customize workflow in Studio →', exact: true }).click()

      // 가져온 팀이 캔버스에 열려 있다 — 그 노드의 인스펙터가 꺼진 모델을 말하고 켜는 길을 준다
      await page.locator('.react-flow__node').first().click()
      const box = page.getByTestId('bundle-model-off')
      await expect(box).toBeVisible()
      await box.getByRole('button', { name: 'Review and enable' }).click()
      const dialog = page.getByRole('dialog', { name: named(`Review ${b.modelId}`) })
      await expect(dialog.getByTestId('model-declaration')).toContainText(b.fake)
      await dialog.getByRole('button', { name: 'Enable' }).click()
      await expect(dialog).toHaveCount(0)
      await expect(box).toHaveCount(0)
      const on = await modelRow(request, b.modelId)
      expect(on.unavailable_reason).toBeUndefined()
      expect(String(on.availability_reason || '')).not.toMatch(/^Imported from a bundle/)
    } finally {
      await removeTeam(request, b.teamId)
      await removeModel(request, b.modelId)
    }
  })

  test('Trust and import as-is keeps the declarations and the node setting', async ({ page, request }) => {
    const b = riskyBundle(Math.random().toString(36).slice(2, 8))
    await clearWorkspaces(page)
    try {
      const review = await importFromBuildHome(page, b)
      await review.getByRole('button', { name: 'Trust and import as-is' }).click()
      const result = page.getByRole('dialog', { name: 'Import result' })
      await expect(result).toContainText("Imported as-is — the bundle's commands and node settings are active.")
      const m = await modelRow(request, b.modelId)
      expect(m.unavailable_reason).toBeUndefined()
      expect(m.auth_probe?.command?.[0]).toBe(b.fake)
      const team = await (await request.get(`${API}/api/structures/${b.teamId}`)).json()
      expect(team.graph.nodes[0].permission).toBe('full')
    } finally {
      await removeTeam(request, b.teamId)
      await removeModel(request, b.modelId)
    }
  })

  test('the import toast names the team instead of counting machinery, and View reopens the result', async ({ page, request }) => {
    const b = riskyBundle(Math.random().toString(36).slice(2, 8))
    await clearWorkspaces(page)
    try {
      const review = await importFromBuildHome(page, b)
      await review.getByRole('button', { name: 'Import with these turned off' }).click()
      const result = page.getByRole('dialog', { name: 'Import result' })
      await expect(result).toBeVisible()
      // 한 줄: 팀 이름 + 읽어 볼 것의 수. 들인 자산 · 모델 수와 복사 id 는 토스트에 없다(UI8 S73)
      const toast = page.getByTestId('toast').filter({ hasText: 'Imported V3 bundle' })
      await expect(toast).toContainText(/Imported V3 bundle \w+ · \d+ items? needs? review/)
      await expect(toast).not.toContainText(b.teamId)
      await expect(toast).not.toContainText(/registered|turned off|node settings removed/)
      await result.getByRole('button', { name: 'Done' }).click()
      await expect(result).toHaveCount(0)
      await toast.getByRole('button', { name: 'View', exact: true }).click()
      await expect(page.getByRole('dialog', { name: 'Import result' }).getByTestId('import-disabled-models')).toContainText(named(b.modelId))
      await expect(toast).toHaveCount(0)
    } finally {
      await removeTeam(request, b.teamId)
      await removeModel(request, b.modelId)
    }
  })

  test('a file that cannot be imported says so on the Agent Hub page', async ({ page }) => {
    await clearWorkspaces(page)
    await importFile(page, 'broken.nabla.zip', Buffer.from('not a zip'))
    await expect(page.getByTestId('toast')).toContainText("Couldn't import the agent team")
  })

  test('Cancel on the review imports nothing', async ({ page, request }) => {
    const b = riskyBundle(Math.random().toString(36).slice(2, 8))
    await clearWorkspaces(page)
    try {
      const review = await importFromBuildHome(page, b)
      await page.keyboard.press('Escape')
      await expect(review).toHaveCount(0)
      expect(await modelRow(request, b.modelId)).toBeUndefined()
      expect((await request.get(`${API}/api/structures/${b.teamId}`)).status()).toBe(404)
    } finally {
      await removeTeam(request, b.teamId)
      await removeModel(request, b.modelId)
    }
  })
})

// ── V2-S-3 — 기동 복구가 닫은 run 은 목록·상세에 Interrupted(UI8 S66 이 Recovered 를 바꿨다), 상세에 Resume ─────────────────────────────
test('a run closed by startup recovery reads Interrupted in the list and the detail, and can be resumed', async ({ page }) => {
  const id = 'v3-recovered'
  const note = 'The process running this run ended without writing run.json (it was killed or crashed). Completed node outputs are not restored — resuming re-runs the team from the start.'
  const row = { run_id: id, timestamp: new Date().toISOString(), mode: 'team', structure_name: 'V3 fixture', structure_id: 'v3_fixture',
    status: 'stopped', query: 'Recovered run fixture', calls: 1, seconds: 2, tokens: 0, cost_usd: 0, rating: null, workspace: null,
    unresolved: 0, tokens_unknown_calls: null, recovered: true }
  const detail = { run_id: id, status: 'stopped', query: 'Recovered run fixture', final_output: '',
    structure: { meta: { id: 'v3_fixture', name: 'V3 fixture' }, graph: { nodes: [{ id: 'a', role: { title: 'A' } }], edges: [], final_output: 'a' } },
    totals: { calls: 1, seconds: 2, tokens: {}, tokens_unknown_calls: 1 }, outcome: { unresolved: [], interrupted: true },
    node_states: { a: { state: 'stopped', reason: 'interrupted' } }, node_executions: [],
    recovered: { at: new Date().toISOString(), reason: 'owner_process_gone', note } }
  await page.route((url) => url.pathname === '/api/runs', (route) => route.fulfill({ json: { total: 1, runs: [row] } }))
  await page.route((url) => url.pathname === `/api/runs/${id}`, (route) => route.fulfill({ json: detail }))
  await page.route((url) => url.pathname === `/api/runs/${id}/events`, (route) => route.fulfill({ json: { run_id: id, events: [], next: 0, done: true } }))
  await clearWorkspaces(page)
  await page.goto('/')
  await pickTab(page, 'Runs', 'runs')                               // 팔레트의 Go to - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  const tr = page.locator('[data-testid="run-row"]').filter({ hasText: 'Recovered run fixture' })
  await expect(tr.getByTestId('recovered-chip')).toHaveText('Interrupted')
  await expect(tr).not.toContainText('Stopped')                      // 끊긴 run 은 사람이 멈춘 run 이 아니다 - 상태 낱말은 하나다
  await tr.click()
  await expect(page.getByTestId('run-header').locator('[data-status="stopped"]')).toHaveText('Interrupted')
  await expect(page.getByTestId('run-totals')).toContainText('Tokens unknown')
  // 띠는 한 줄이고, 서버가 쓴 문구(파일 이름이 든다)는 접힌 Technical details 안에 그대로 있다
  await expect(page.getByTestId('recovered-note')).toHaveText('Nabla closed while this was running. Resume starts it again.')
  await expect(page.getByTestId('recovered-note')).not.toContainText('run.json')
  const details = page.getByTestId('run-technical-details')
  await details.getByText('Technical details', { exact: true }).click()
  await expect(details).toContainText('Completed node outputs are not restored')
  await expect(details).toContainText('owner_process_gone')
  await expect(details).toContainText(id)                                          // run id 는 여기에만 있다
  await expect(page.getByRole('button', { name: 'Resume', exact: true })).toBeVisible()
})

// ── 삭제 409 — 서버 문구("… is in use by another process — …")가 화면에 그대로 ─────────────────────────────
// 대화 기록 판의 대화 지우기(같은 409)는 그 판과 함께 걷었다(D654) - Runs 의 지우기는 그대로 잰다
test('a held file on delete shows the server reason in Runs', async ({ page }) => {
  const row = { run_id: 'v3-held', timestamp: new Date().toISOString(), mode: 'team', structure_name: 'V3', structure_id: 'v3',
    status: 'completed', query: 'Held run fixture', calls: 1, seconds: 1, tokens: 10, cost_usd: 0, rating: null, workspace: null }
  await page.route((url) => url.pathname === '/api/runs', (route) => route.fulfill({ json: { total: 1, runs: [row] } }))
  await page.route((url) => url.pathname === '/api/runs/v3-held', (route) => (route.request().method() === 'DELETE'
    ? route.fulfill({ status: 409, json: { detail: HELD } }) : route.fulfill({ json: { ...row, final_output: '' } })))
  await clearWorkspaces(page)
  await page.goto('/')
  await pickTab(page, 'Runs', 'runs')                               // 팔레트의 Go to - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  const tr = page.locator('[data-testid="run-row"]').filter({ hasText: 'Held run fixture' })
  // 기록 지우기는 줄의 ⋯ 메뉴와 확인 창이다(D701 - 옛 판은 줄 안의 Delete · Keep)
  await tr.hover()
  await tr.getByRole('button', { name: 'Run actions' }).click()
  await page.getByRole('menuitem', { name: 'Delete record' }).click()
  await page.getByTestId('ask-box').getByRole('button', { name: 'Delete record', exact: true }).click()
  // 화면의 한 줄은 무엇이 막았는지를 말하고(UI8 S66 · D736), 서버가 한 말(파일 이름이 든다)은 접힌 Details 에 그대로 있다
  const failed = page.getByRole('alert').filter({ hasText: "Couldn't delete the run" })
  await expect(failed).toContainText('a file is in use')
  await expect(failed.getByTestId('runs-error-details')).toContainText(HELD)
})

// ── UNC 경로 — 서버가 400 으로 거절하고, 폴더 피커가 그 문구를 보인다 ─────────────────────────────
// 피커는 Inbox 의 handoff 카드 `Change` 로 연다(folder-picker.spec 과 같은 길 - 옛 입구인 Chat 입력창의 폴더 알약은 D654 에서 걷었다). 카드는 가짜이고 누르지 않는다
const UNC_HANDOFF = {
  schema: 1, id: 'hof_' + 'c'.repeat(32), requested_by: 'agent:claude', origin: { kind: 'run', run_id: 'run-unc', node: 'lead' }, target: 'claude',
  task: 'Look at the shared repository', task_kind: 'coding', reason: 'UNC fixture', cwd: null, permission_mode: 'default', route: null,
  surface: 'terminal', report_back: false, state: 'pending', created_at: '2026-11-04T07:40:00Z', expires_at: '2099-01-01T00:00:00Z', updated_at: '2026-11-04T07:40:00Z',
}
test('the folder picker shows why a network (UNC) path is refused', async ({ page }) => {
  await clearWorkspaces(page)
  await page.route(/\/api\/agent-handoffs(?:[/?]|$)/, (route) => (route.request().method() === 'GET'
    ? route.fulfill({ json: { handoffs: [UNC_HANDOFF] } }) : route.fulfill({ status: 404, json: { detail: 'not in this fixture' } })))
  await page.goto('/')
  await openInbox(page)
  await page.getByTestId('inbox-handoffs').getByTestId('handoff-card-folder-change').click()
  const dlg = page.getByTestId('folder-picker')
  await expect(dlg.getByRole('navigation', { name: 'Breadcrumb' })).toBeVisible()   // 첫 목록이 반영된 뒤에 친다(folder-picker.spec 참고)
  const pathBox = dlg.getByLabel('Folder path')
  await pathBox.fill('\\\\fileserver\\share\\repo')
  await pathBox.press('Enter')
  await expect(dlg.getByRole('alert')).toContainText('Network (UNC) paths are not supported')
})

// ── 노드 대화의 단독 실행 폴링도 커서를 쓴다 — 도는 동안 이벤트 전량을 다시 받지 않는다 ─────────────────────────────
// 단독 실행은 노드 하나 run 이다(D651 3단계 - `POST /api/runs` 의 `agent`): 노드의 칸은 `agent` 에 서고 옛 채팅 턴 칸(`agent_id`)은 없다
test('the node chat solo run polls with the event cursor', async ({ page }) => {
  const sinces = []
  const started = []
  await page.route((url) => url.pathname === '/api/runs', (route) => {
    if (route.request().method() !== 'POST') return route.fallback()
    started.push(route.request().postDataJSON())
    return route.fulfill({ json: { run_id: 'v3-solo' } })
  })
  await page.route((url) => url.pathname === '/api/runs/v3-solo', (route) => {
    const since = Number(new URL(route.request().url()).searchParams.get('since'))
    sinces.push(since)
    if (sinces.length === 1) return route.fulfill({ json: { run_id: 'v3-solo', status: 'running', events: [{ event: 'e' }, { event: 'e' }], next: since + 2 } })
    if (sinces.length === 2) return route.fulfill({ json: { run_id: 'v3-solo', status: 'running', events: [{ event: 'e' }], next: since + 1 } })
    return route.fulfill({ json: { run_id: 'v3-solo', status: 'completed', final_output: 'Solo answer.' } })
  })
  await page.goto('/')
  await page.evaluate(async () => {
    const React = (await import('/node_modules/.vite/deps/react.js')).default
    const { createRoot } = (await import('/node_modules/.vite/deps/react-dom_client.js')).default
    const { default: NodePanel } = await import('/src/components/NodePanel.jsx')
    const nativeTimeout = window.setTimeout.bind(window)
    window.setTimeout = (fn, delay, ...args) => nativeTimeout(fn, delay === 2000 ? 10 : delay, ...args)
    document.getElementById('root').style.display = 'none'
    const host = document.createElement('div')
    document.body.appendChild(host)
    const node = { id: 'writer', agent_ref: 'claude', model: { id: 'claude-code' }, role: { title: 'Writer' }, role_prompt: 'Write.' }
    createRoot(host).render(React.createElement('div', { style: { height: 600 } }, React.createElement(NodePanel, {
      nodeId: 'writer', structure: { meta: { id: 'v3', name: 'V3' }, graph: { nodes: [node], edges: [], final_output: 'writer' } },
      runDetail: null, events: [], runId: null, live: false, roster: [], onClose: () => {} })))
  })
  await page.getByTestId('node-talk-input').fill('Summarize your role')
  await page.getByTestId('node-talk-send').click()
  await expect(page.getByTestId('node-talk')).toContainText('Solo answer.')
  expect(sinces).toEqual([0, 2, 3])
  expect(started).toEqual([{ query: 'Summarize your role', agent: { id: 'claude', role_prompt: 'Write.', model: { id: 'claude-code' } } }])
})
