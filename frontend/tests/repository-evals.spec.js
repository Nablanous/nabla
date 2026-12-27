// Repository Eval 정의를 만들고 고치며 판 충돌을 거절한다. 격리 mock 뿌리에서만 쓴다.
import { test, expect } from './nablaTest.js'
import { removeAgent, removeTeam } from './cleanup.js'
import { openSkills } from './frame.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
test.skip(process.env.NABLA_MOCK_E2E !== '1', 'Needs the isolated mock instance')

// 편집기의 접힌 Advanced(꼬리표 · Eval ID · Keep internal) · 재는 방법 고르기(라디오 셋)
const openAdvanced = (editor) => editor.getByTestId('eval-editor-advanced').locator('summary').click()
const chooseKind = async (editor, name) => {
  const kind = editor.getByRole('radiogroup', { name: 'Eval kind', exact: true }).getByRole('radio', { name, exact: true })
  await kind.click()
  await expect(kind).toHaveAttribute('aria-checked', 'true')
}
const detailOf = (page, id) => page.locator(`[data-testid="eval-detail"][data-eval="${id}"]`)
// 상세 ⋯ 의 Delete 를 누른다
async function pressDelete(page, detail) {
  await detail.getByRole('button', { name: 'More actions for this eval' }).click()
  await page.getByTestId('eval-delete').click()
}

test('eval CRUD, draft preview, kind switching and stale save', async ({ page, request }) => {
  const id = `e2e_eval_${Math.random().toString(36).slice(2, 9)}`
  try {
    await page.goto('/')
    await openSkills(page)
    await page.getByTestId('repository-view-evals').click()
    const tab = page.getByTestId('evals-tab')
    await tab.getByRole('button', { name: 'New eval', exact: true }).first().click()
    const editor = tab.getByTestId('eval-editor')
    await editor.getByLabel('Eval name', { exact: true }).fill('Answer quality')
    await openAdvanced(editor)
    await expect(editor.getByLabel('Eval ID', { exact: true })).toHaveValue(/^answer_quality/)      // id 는 이름을 따라간다 - 손으로 바꾸면 그 id 다
    await editor.getByLabel('Eval ID', { exact: true }).fill(id)
    await editor.getByLabel('Eval description', { exact: true }).fill('Checks the final answer')
    await editor.getByLabel('Criterion description', { exact: true }).fill('All facts are correct')
    const internal = editor.getByRole('switch', { name: 'Keep internal', exact: true })
    await expect(internal).not.toBeChecked()
    await internal.click()
    await expect(internal).toBeChecked()
    await expect(editor.getByRole('status')).toHaveText('Ready')
    await editor.getByRole('button', { name: 'Create', exact: true }).click()
    const detail = tab.getByTestId('eval-detail')
    await expect(detail.getByRole('heading', { name: 'Answer quality' })).toBeVisible()
    await expect(detail).toContainText('Rubric eval')
    await expect(detail).toContainText('Internal')
    await expect(detail.getByTestId('eval-rules').getByRole('heading', { name: 'Criteria', exact: true })).toBeVisible()
    await expect(detail.getByTestId('eval-rules').getByRole('listitem')).toHaveText([/All facts are correct\s*Score 1–5/])
    await detail.getByRole('button', { name: 'Edit', exact: true }).click()
    await openAdvanced(editor)
    await expect(editor.getByLabel('Eval ID', { exact: true })).toBeDisabled()
    const old = await (await request.get(`${API}/api/evals/${id}`)).json()
    const { item_type, base_version, draft, reasons, readable, updated_at, references, ...definition } = old
    expect(references).toEqual([])
    const other = await request.put(`${API}/api/evals/${id}`, { data: { definition: { ...definition, description: 'Changed elsewhere' }, base_version } })
    expect(other.ok()).toBeTruthy()
    await editor.getByRole('button', { name: 'Save', exact: true }).click()
    await expect(editor.getByRole('alert')).toContainText('Reload')
    await editor.getByRole('button', { name: 'Cancel', exact: true }).click()
    await tab.getByTestId(`eval-row-${id}`).click()
    // 재읽기는 탭 복귀로 하고 이전 판을 자동으로 덮지 않는다.
    await page.getByTestId('repository-view-skills').click()
    await page.getByTestId('repository-view-evals').click()
    await expect(detail).toContainText('Changed elsewhere')
    await detail.getByRole('button', { name: 'Edit', exact: true }).click()
    await chooseKind(editor, 'Checks')
    await expect(editor.getByTestId('eval-criterion')).toHaveCount(0)
    await editor.getByLabel('Expected value', { exact: true }).fill('ok')
    await editor.getByRole('button', { name: 'Save', exact: true }).click()
    await expect(detail).toContainText('Assertion eval')
    await expect(detail).toContainText('Output contains "ok"')
    // 지우기 - 한 번 묻고, 물리면 그대로다
    const ask = page.getByRole('dialog', { name: 'Delete Answer quality?', exact: true })
    await pressDelete(page, detail)
    await expect(ask).toContainText('This cannot be undone.')
    await ask.getByRole('button', { name: 'Cancel', exact: true }).click()
    await expect(detailOf(page, id)).toBeVisible()
    expect((await request.get(`${API}/api/evals/${id}`)).status()).toBe(200)
    await pressDelete(page, detail)
    await ask.getByRole('button', { name: 'Delete', exact: true }).click()
    await expect(tab.getByTestId(`eval-row-${id}`)).toHaveCount(0)
    await expect(detailOf(page, id)).toHaveCount(0)
    await expect(ask).toHaveCount(0)
    expect((await request.get(`${API}/api/evals/${id}`)).status()).toBe(404)
  } finally {
    const response = await request.get(`${API}/api/evals/${id}`)
    if (response.ok()) await request.delete(`${API}/api/evals/${id}?base_version=${(await response.json()).base_version}`)
  }
})

test('editing preserves typed equality values and incomplete checks', async ({ page, request }) => {
  const id = `e2e_values_${Math.random().toString(36).slice(2, 9)}`
  const checks = [7, false, null, { answer: 42, toString: null }, [1, 'two'], ' ', '\n', ''].map((expected, i) => ({ op: 'json_field_equal', target: `result.field_${i}`, expected }))
  const definition = { schema_version: 1, id, display_name: 'Typed checks', description: '', kind: 'assertion', applies_to: 'node_output', version: 0, checks }
  const created = await request.post(`${API}/api/evals`, { data: { definition } })
  expect(created.ok()).toBeTruthy()
  try {
    await page.goto('/')
    await openSkills(page)
    await page.getByTestId('repository-view-evals').click()
    await page.getByTestId(`eval-row-${id}`).click()
    const detail = page.getByTestId('eval-detail')
    await detail.getByRole('button', { name: 'Edit', exact: true }).click()
    const editor = page.getByTestId('eval-editor')
    await editor.getByLabel('Eval description', { exact: true }).fill('Description only')
    const saving = page.waitForRequest((r) => new URL(r.url()).pathname === `/api/evals/${id}` && r.method() === 'PUT')
    await editor.getByRole('button', { name: 'Save', exact: true }).click()
    expect(JSON.parse((await saving).postDataJSON().content).checks).toEqual(checks)
    await expect(detail).toContainText('Description only')
    const saved = await (await request.get(`${API}/api/evals/${id}`)).json()
    expect(saved.checks).toEqual(checks)
    expect(saved.draft).toBe(true)
  } finally {
    const response = await request.get(`${API}/api/evals/${id}`)
    if (response.ok()) await request.delete(`${API}/api/evals/${id}?base_version=${(await response.json()).base_version}`)
  }
})

test('description edits keep incomplete rubric criteria and optional score scales', async ({ page, request }) => {
  const id = `e2e_rubric_${Math.random().toString(36).slice(2, 9)}`
  const criteria = [
    { id: 'facts', description: 'Facts are correct' },
    { id: 'todo', description: '' },
    { id: 'style', description: 'Readable', scale: { min: 0, max: 10 } },
  ]
  const definition = { schema_version: 1, id, display_name: 'Draft rubric', description: '', kind: 'rubric', applies_to: 'node_output', version: 0, criteria }
  const created = await request.post(`${API}/api/evals`, { data: { definition } })
  expect(created.ok()).toBeTruthy()
  try {
    await page.goto('/')
    await openSkills(page)
    await page.getByTestId('repository-view-evals').click()
    await page.getByTestId(`eval-row-${id}`).click()
    const detail = page.getByTestId('eval-detail')
    await detail.getByRole('button', { name: 'Edit', exact: true }).click()
    const editor = page.getByTestId('eval-editor')
    await editor.getByLabel('Eval description', { exact: true }).fill('Description only')
    const saving = page.waitForRequest((r) => new URL(r.url()).pathname === `/api/evals/${id}` && r.method() === 'PUT')
    await editor.getByRole('button', { name: 'Save', exact: true }).click()
    expect(JSON.parse((await saving).postDataJSON().content).criteria).toEqual(criteria)
    await expect(detail).toContainText('Description only')
    const saved = await (await request.get(`${API}/api/evals/${id}`)).json()
    expect(saved.criteria).toEqual(criteria)
    expect(saved.draft).toBe(true)

    await detail.getByRole('button', { name: 'Edit', exact: true }).click()
    await editor.getByLabel('Minimum score', { exact: true }).nth(2).fill('')
    await expect(editor.getByRole('status')).toHaveText('Enter both minimum and maximum scores')
    await expect(editor.getByRole('button', { name: 'Save', exact: true })).toBeDisabled()
    await editor.getByLabel('Minimum score', { exact: true }).nth(2).fill('-2')
    await editor.getByRole('button', { name: 'Save', exact: true }).click()
    await expect(detail).toBeVisible()
    const changed = await (await request.get(`${API}/api/evals/${id}`)).json()
    expect(changed.criteria).toEqual([criteria[0], criteria[1], { ...criteria[2], scale: { min: -2, max: 10 } }])
    expect(changed.draft).toBe(true)
  } finally {
    const response = await request.get(`${API}/api/evals/${id}`)
    if (response.ok()) await request.delete(`${API}/api/evals/${id}?base_version=${(await response.json()).base_version}`)
  }
})

test('typed values can be authored without JSON text and invalid numbers block saving', async ({ page, request }) => {
  const id = `e2e_author_${Math.random().toString(36).slice(2, 9)}`
  try {
    await page.goto('/')
    await openSkills(page)
    await page.getByTestId('repository-view-evals').click()
    await page.getByTestId('evals-tab').getByRole('button', { name: 'New eval', exact: true }).first().click()
    const editor = page.getByTestId('eval-editor')
    await editor.getByLabel('Eval name', { exact: true }).fill(id)
    await editor.getByLabel('Eval description', { exact: true }).fill('Checks typed output values')
    await chooseKind(editor, 'Checks')
    await editor.getByLabel('Check operator', { exact: true }).selectOption('json_field_equal')
    await editor.getByLabel('Target field', { exact: true }).fill('result.value')
    await editor.getByLabel('Expected value type', { exact: true }).selectOption('object')
    await editor.getByRole('button', { name: 'Add field', exact: true }).click()
    await editor.getByLabel('Expected value field 1', { exact: true }).fill('score')
    await editor.getByLabel('Expected value 1 type', { exact: true }).selectOption('number')
    await editor.getByLabel('Expected value 1', { exact: true }).fill('-')
    await expect(editor.getByRole('status')).toHaveText('Enter a valid number')
    await expect(editor.getByRole('button', { name: 'Create', exact: true })).toBeDisabled()
    await editor.getByLabel('Expected value 1', { exact: true }).fill('-2.5')
    await editor.getByRole('button', { name: 'Add field', exact: true }).click()
    await editor.getByLabel('Expected value field 2', { exact: true }).fill('flags')
    await editor.getByLabel('Expected value 2 type', { exact: true }).selectOption('array')
    await editor.getByRole('button', { name: 'Add value', exact: true }).click()
    await editor.getByLabel('Expected value 2 1 type', { exact: true }).selectOption('boolean')
    await editor.getByLabel('Expected value 2 1', { exact: true }).selectOption('false')
    await expect(editor.getByRole('status')).toHaveText('Ready')
    await editor.getByRole('button', { name: 'Create', exact: true }).click()
    await expect(page.getByTestId('eval-detail')).toBeVisible()
    const saved = await (await request.get(`${API}/api/evals/${id}`)).json()
    expect(saved.checks).toEqual([{ op: 'json_field_equal', target: 'result.value', expected: { score: -2.5, flags: [false] } }])
    expect(saved.draft).toBe(false)
  } finally {
    const response = await request.get(`${API}/api/evals/${id}`)
    if (response.ok()) await request.delete(`${API}/api/evals/${id}?base_version=${(await response.json()).base_version}`)
  }
})

test('an eval removed elsewhere clears the remembered selection', async ({ page, request }) => {
  const id = `e2e_gone_${Math.random().toString(36).slice(2, 9)}`
  const definition = { schema_version: 1, id, display_name: 'Removed elsewhere', description: '', kind: 'rubric', applies_to: 'node_output', version: 0, criteria: [] }
  const created = await request.post(`${API}/api/evals`, { data: { definition } })
  expect(created.ok()).toBeTruthy()
  const version = (await created.json()).base_version
  try {
    await page.goto('/')
    await openSkills(page)
    const repository = page.getByTestId('repository-tab')
    await page.getByTestId('repository-view-evals').click()
    await page.getByTestId(`eval-row-${id}`).click()
    await expect(detailOf(page, id)).toBeVisible()
    expect((await request.delete(`${API}/api/evals/${id}?base_version=${version}`)).ok()).toBeTruthy()
    await page.getByTestId('repository-view-skills').click()
    await page.getByTestId('repository-view-evals').click()
    await expect(page.getByTestId(`eval-row-${id}`)).toHaveCount(0)
    await expect(detailOf(page, id)).toHaveCount(0)                                   // 다른 평가가 있으면 그 첫 편이 대신 열린다(D769)
    await expect.poll(() => page.evaluate(() => localStorage.getItem('nabla.repository.eval'))).toBeNull()
  } finally {
    const response = await request.get(`${API}/api/evals/${id}`)
    if (response.ok()) await request.delete(`${API}/api/evals/${id}?base_version=${(await response.json()).base_version}`)
  }
})

// 지우기의 규칙(D769) - 에이전트에만 붙은 평가는 거기서 떼며 지우고, 팀이 쓰는 평가는 어디서 떼는지 말하고 그대로 둔다. 서버가 거절할 지우기가 에이전트의 평가만 떼어 놓고 끝나면 안 된다
test('deleting an eval takes it off its agents, but an eval a team uses stays on them too', async ({ page, request }) => {
  const suffix = Math.random().toString(36).slice(2, 9)
  const [solo, shared, agent, team] = [`e2e_solo_${suffix}`, `e2e_shared_${suffix}`, `e2e-eval-agent-${suffix}`, `e2e_eval_team_${suffix}`]
  const save = async (path, data) => {
    const response = await request.post(`${API}${path}`, { data })
    expect(response.ok(), await response.text()).toBeTruthy()
    return response.json()
  }
  const doc = async (path) => (await request.get(`${API}${path}`)).json()
  // 붙이기 - 평가를 든 문서는 판 없이 저장되지 않는다(repository_edit.check_version). 화면이 쓰는 붙이기 라우트로 싣는다
  const attach = async (path, value, extra = {}) => save(`${path}/repository-attachments`, { field: 'evals', value, base_version: (await doc(path)).base_version, ...extra })
  for (const [id, name] of [[solo, 'Solo check'], [shared, 'Shared check']]) {
    await save('/api/evals', { definition: { schema_version: 1, id, display_name: name, description: 'Checks the answer', kind: 'assertion', applies_to: 'node_output', version: 0, checks: [{ op: 'contains', target: 'output', expected: 'ok' }] } })
  }
  await save('/api/registry/roster', { id: agent, name: 'Eval holder', source: 'user', runtime: 'cli', harness_id: 'claude', agent_class: 'custom', engine: { command: 'claude', args: ['{prompt}'] } })
  await save('/api/structures', { meta: { id: team, name: `Eval team ${suffix}`, version: 1, status: 'draft' },
    graph: { nodes: [{ id: 'a', agent_ref: agent, role_prompt: 'check', role: { title: 'Checker' } }], edges: [], parallel_groups: [], final_output: 'a' },
    policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 } })
  for (const id of [solo, shared]) await attach(`/api/registry/roster/${agent}`, id)
  await attach(`/api/structures/${team}`, shared, { node_id: 'a' })
  const held = async () => (await doc(`/api/registry/roster/${agent}`)).harness?.evals
  try {
    await page.goto('/')
    await openSkills(page)
    await page.getByTestId('repository-view-evals').click()
    await page.getByTestId(`eval-row-${solo}`).click()
    const detail = page.getByTestId('eval-detail')
    await expect(detailOf(page, solo).getByTestId('library-agents').locator(`[data-agent-id="${agent}"]`)).toContainText('Eval holder')
    await pressDelete(page, detail)
    const ask = page.getByRole('dialog', { name: 'Delete Solo check?', exact: true })
    await expect(ask).toContainText('One agent loses this eval.')
    await ask.getByRole('button', { name: 'Delete', exact: true }).click()
    await expect(page.getByTestId(`eval-row-${solo}`)).toHaveCount(0)
    expect((await request.get(`${API}/api/evals/${solo}`)).status()).toBe(404)
    expect(await held()).toEqual([shared])

    await page.getByTestId(`eval-row-${shared}`).click()
    await expect(detailOf(page, shared)).toBeVisible()
    await pressDelete(page, detail)
    await expect(detail.getByRole('alert')).toContainText(`Remove it from Eval team ${suffix}`)
    await expect(page.getByTestId('ask-box')).toHaveCount(0)
    expect((await request.get(`${API}/api/evals/${shared}`)).status()).toBe(200)
    expect(await held(), 'the agent keeps the eval that could not be deleted').toEqual([shared])
  } finally {
    await removeTeam(request, team)
    await removeAgent(request, agent)
    for (const id of [solo, shared]) {
      const response = await request.get(`${API}/api/evals/${id}`)
      if (response.ok()) await request.delete(`${API}/api/evals/${id}?base_version=${(await response.json()).base_version}`)
    }
  }
})

// ── 시험 문제인 평가(D806) ── 문제를 적고 고치고, 치른 시험의 결과를 읽는다. 시작은 대화의 카드가 한다(runtime 의 builderCards 시험)
const removeEval = async (request, id) => {
  const response = await request.get(`${API}/api/evals/${id}`)
  if (response.ok()) await request.delete(`${API}/api/evals/${id}?base_version=${(await response.json()).base_version}`)
}
const openEvals = async (page) => {
  await page.goto('/')
  await openSkills(page)
  await page.getByTestId('repository-view-evals').click()
}
const SUMS = [
  { id: 'near', task: 'What is 17 + 25?', source: 'By hand', check: { kind: 'number', equals: 42 } },
  { id: 'far', task: 'What is 170 + 250?\nAnswer with one number', source: 'By hand', check: { kind: 'number', equals: 420 } },
]
const taskEval = (id, tasks, more = {}) => ({ schema_version: 1, id, display_name: 'Ledger sums', description: 'Adds amounts', kind: 'tasks', applies_to: 'node_output', version: 0, tasks, ...more })
const keepEval = async (request, definition) => {
  const created = await request.post(`${API}/api/evals`, { data: { definition } })
  expect(created.ok(), await created.text()).toBeTruthy()
}

test('tasks with answers are written, read back and edited', async ({ page, request }) => {
  const id = `e2e_tasks_${Math.random().toString(36).slice(2, 9)}`
  const first = `e2e_first_${Math.random().toString(36).slice(2, 9)}`
  await keepEval(request, { ...taskEval(first, SUMS), display_name: 'A first eval' })                  // 만든 뒤 목록의 첫 평가가 아니라 만든 것이 열린다
  try {
    await openEvals(page)
    await page.getByTestId('evals-tab').getByRole('button', { name: 'New eval', exact: true }).first().click()
    const editor = page.getByTestId('eval-editor')
    await editor.getByLabel('Eval name', { exact: true }).fill(id)
    await editor.getByLabel('Eval description', { exact: true }).fill('Adds amounts')
    await chooseKind(editor, 'Tasks')
    const rows = editor.getByTestId('eval-task-field')
    await rows.first().getByLabel('Task', { exact: true }).fill('The capital of France')
    await expect(editor.getByRole('status')).not.toHaveText('Ready')                                  // 답이 없으면 채점할 수 없다
    await rows.first().getByLabel('Right answer', { exact: true }).fill('Paris\nCity of Paris')
    await rows.first().getByLabel('Source of the answer', { exact: true }).fill('An atlas')
    await editor.getByRole('button', { name: 'Add task', exact: true }).click()
    await rows.nth(1).getByLabel('Task', { exact: true }).fill('The square root of 2')
    await rows.nth(1).getByLabel('How the answer is checked', { exact: true }).selectOption('number')
    await rows.nth(1).getByLabel('Right number', { exact: true }).fill('about 1.4')
    await expect(editor.getByRole('status')).toHaveText('Enter a valid number')
    await rows.nth(1).getByLabel('Right number', { exact: true }).fill('1.414')
    await rows.nth(1).getByLabel('How far off is still right', { exact: true }).fill('0.001')
    await expect(editor.getByRole('status')).toHaveText('Ready')
    await editor.getByRole('button', { name: 'Create', exact: true }).click()

    const detail = detailOf(page, id)
    await expect(detail).toContainText('Task eval')
    const tasks = detail.getByTestId('eval-tasks')
    await expect(tasks.locator('summary')).toHaveText([/The capital of France\s*Paris or City of Paris/, /The square root of 2\s*1.414 ± 0.001/])
    await expect(tasks.getByText('An atlas')).toBeHidden()
    await tasks.locator('summary').first().click()
    await expect(tasks.getByText('An atlas')).toBeVisible()
    await expect(detail.getByTestId('eval-results')).toHaveCount(0)                                   // 아직 치른 시험이 없다
    const saved = await (await request.get(`${API}/api/evals/${id}`)).json()
    expect(saved.draft).toBe(false)
    expect(saved.tasks).toEqual([
      { id: 'task_1', task: 'The capital of France', source: 'An atlas', check: { kind: 'text', equals: ['Paris', 'City of Paris'] } },
      { id: 'task_2', task: 'The square root of 2', check: { kind: 'number', equals: 1.414, within: 0.001 } },
    ])

    await detail.getByRole('button', { name: 'Edit', exact: true }).click()
    await rows.first().getByRole('button', { name: 'Remove task', exact: true }).click()
    await rows.first().getByLabel('How the answer is checked', { exact: true }).selectOption('points')
    await rows.first().getByLabel('Points to check', { exact: true }).fill('Gives at least three digits\nSays it is irrational')
    await editor.getByRole('button', { name: 'Save', exact: true }).click()
    await expect(detail.getByTestId('eval-tasks').locator('summary')).toHaveText([/The square root of 2\s*Model checks/])
    expect((await (await request.get(`${API}/api/evals/${id}`)).json()).tasks).toEqual([
      { id: 'task_2', task: 'The square root of 2', check: { kind: 'points', points: ['Gives at least three digits', 'Says it is irrational'] } },
    ])
  } finally { for (const each of [id, first]) await removeEval(request, each) }
})

test('gradings the form does not draw survive an edit elsewhere', async ({ page, request }) => {
  const id = `e2e_kept_${Math.random().toString(36).slice(2, 9)}`
  const tasks = [
    { id: 'primes', task: 'Give three primes', check: { kind: 'tool', tool: 'prime-check', answer_as: 'numbers', given: { least: 3 }, expect: true } },
    { id: 'plan', task: 'Plan the release' },
  ]
  const criteria = [{ id: 'owner', description: 'Every step has an owner' }]
  await keepEval(request, taskEval(id, tasks, { criteria }))
  try {
    await openEvals(page)
    await page.getByTestId(`eval-row-${id}`).click()
    const detail = detailOf(page, id)
    await detail.getByRole('button', { name: 'Edit', exact: true }).click()
    const editor = page.getByTestId('eval-editor')
    await expect(editor.getByTestId('eval-task-field').first()).toContainText('prime-check gives true')
    await expect(editor.getByTestId('eval-task-field').nth(1)).toContainText('Every step has an owner')
    await editor.getByLabel('Eval description', { exact: true }).fill('Description only')
    await editor.getByRole('button', { name: 'Save', exact: true }).click()
    await expect(detail).toContainText('Description only')
    const saved = await (await request.get(`${API}/api/evals/${id}`)).json()
    expect([saved.tasks, saved.criteria]).toEqual([tasks, criteria])
  } finally { await removeEval(request, id) }
})

test('an eval is run, and its result stands under it', async ({ page, request }) => {
  test.setTimeout(90_000)
  const id = `e2e_run_${Math.random().toString(36).slice(2, 9)}`
  await keepEval(request, taskEval(id, [                                                             // mock 의 답은 늘 같은 글이라 둘 다 틀린다
    { id: 'france', task: 'The capital of France', check: { kind: 'text', equals: ['Paris'] } },
    { id: 'japan', task: 'The capital of Japan\nAnswer with one word', check: { kind: 'text', equals: ['Tokyo'] } },
  ]))
  try {
    await openEvals(page)
    // 대화의 카드가 부르는 시작과 같은 본문이다 - 시작은 브라우저 세션만 한다
    const begun = await page.evaluate(async (body) => {
      const response = await fetch('/api/evals/runs', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      return { ok: response.ok, ...(await response.json()) }
    }, { eval: id, agent: 'claude', compare: [{ kind: 'own' }] })
    expect(begun.ok, begun.detail).toBeTruthy()
    // 다른 화면에 다녀온 사람에게 그 시험이 서 있다
    await page.getByTestId('repository-view-skills').click()
    await page.getByTestId('repository-view-evals').click()
    await page.getByTestId(`eval-row-${id}`).click()
    const row = detailOf(page, id).getByTestId('eval-results').locator('.eval-fold')
    await expect(row).toHaveCount(1)
    await expect(row.locator('summary').first()).toContainText('0 of 2 right', { timeout: 60_000 })
    await row.locator('summary').first().click()
    await expect(row).toContainText('Its own setup')
    await row.getByText('Missed answers', { exact: true }).click()
    await expect(row.getByTestId('eval-missed')).toContainText('The capital of Japan')
    await row.getByRole('button', { name: 'Open run', exact: true }).click()
    const view = page.getByTestId('swarm-view').filter({ visible: true })
    await expect(view).toBeVisible({ timeout: 15_000 })
    await expect(view.getByTestId('swarm-session')).toHaveCount(2)
  } finally { await removeEval(request, id) }
})

test('a better setup is one press away, and what is chance is not called better', async ({ page, request }) => {
  const id = `e2e_better_${Math.random().toString(36).slice(2, 9)}`
  await keepEval(request, taskEval(id, SUMS))
  const own = { key: 's1', kind: 'own', agent: 'claude', title: 'Its own setup', harness: 'Claude Code', entry: 'claude-code', model: null, effort: 'medium', differs: [], runs_on: 'Claude Code · medium' }
  const other = { ...own, key: 's2', kind: 'other', title: 'At high effort', effort: 'high', differs: ['effort'], runs_on: 'Claude Code · high' }
  const test = (rid, pick, more) => ({
    id: rid, created_at: new Date().toISOString(), finished_at: new Date().toISOString(), title: 'Ledger sums', eval: { id, name: 'Ledger sums', version: 1 }, agent: { id: 'claude', name: 'Bookkeeper' }, stakes: 'balanced', repeat: 1,
    run_id: 'run_1', tasks: [{ id: 'near', task: 'What is 17 + 25?', kind: 'number', expected: '42', source: 'By hand' }], setups: [own, other],
    rows: [{ piece: 'p1', case: 'near', setup: 's1', turn: 1, state: 'wrong', got: '41', reason: 'expected 42' }, { piece: 'p2', case: 'near', setup: 's2', turn: 1, state: 'right', got: '42', reason: '' }],
    result: { setups: [{ key: 's1', right: 2, graded: 10 }, { key: 's2', right: 9, graded: 10 }], pick, notes: [] }, use: null, used: null, ...more,
  })
  const tests = {
    evr_better: test('evr_better', { key: 's2', keep: false, because: 'better', why: ['Right on 9 of 10 answers', 'Its own setup was right on 2 of 10, a clear difference'] }, { use: { setup: 's2', how: 'change' } }),
    evr_chance: test('evr_chance', { key: 's1', keep: true, because: 'chance', why: ['Right on 2 of 10 answers', 'At high effort was right on 9 of 10, which may be chance'] }),
  }
  const brief = ({ tasks, setups, result, rows, ...row }) => ({ ...row, tasks: tasks.length, setups: setups.map((setup, at) => ({ ...setup, ...result.setups[at] })), pick: result.pick, done: true, running: false })
  let used = 0
  await page.route(`**/api/evals/${id}/runs`, (route) => route.fulfill({ json: { eval: id, runs: Object.values(tests).map(brief) } }))
  await page.route('**/api/eval-runs/**', (route) => {
    const [rid, action] = new URL(route.request().url()).pathname.split('/').slice(3)
    if (action !== 'use') return route.fulfill({ json: { run_id: 'run_1', test: tests[rid] } })
    used += 1
    Object.assign(tests[rid], { use: null, used: { setup: 's2', how: 'change', agent: 'claude', name: 'Bookkeeper', left_out: [], at: new Date().toISOString() } })
    return route.fulfill({ json: { id: rid, used: tests[rid].used } })
  })
  try {
    await openEvals(page)
    await page.getByTestId(`eval-row-${id}`).click()
    const row = (rid) => detailOf(page, id).locator(`.eval-fold[data-test="${rid}"]`)
    await expect(row('evr_better').locator('summary').first()).toContainText('Bookkeeper')
    await expect(row('evr_better').locator('summary').first()).toContainText('2 of 10 right · just now')
    await row('evr_chance').locator('summary').first().click()
    await expect(row('evr_chance')).toContainText('which may be chance')
    await expect(row('evr_chance').getByText('Recommended')).toHaveCount(0)
    await expect(row('evr_chance').getByRole('button', { name: 'Use this setup' })).toHaveCount(0)
    await row('evr_better').locator('summary').first().click()
    await expect(row('evr_better').getByRole('listitem').filter({ hasText: 'At high effort' })).toContainText('Recommended')
    await row('evr_better').getByRole('button', { name: 'Use this setup', exact: true }).click()
    await expect(row('evr_better').getByRole('status')).toHaveText('Changed to Claude Code · High')
    await expect(row('evr_better').getByRole('button', { name: 'Use this setup' })).toHaveCount(0)
    expect(used).toBe(1)
    await row('evr_better').getByRole('button', { name: 'Open agent', exact: true }).click()
    await expect(page.getByTestId('agents-tab').or(page.getByTestId('agent-detail')).first()).toBeVisible({ timeout: 15_000 })
  } finally { await removeEval(request, id) }
})
