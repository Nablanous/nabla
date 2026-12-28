// Studio › Agents(D769) - 하네스를 고르고, 폼으로 짓고, 다시 열어 고치는 길. 하네스 카탈로그 · 저장 · dsh 의 목록은 전부 지어낸 표본이라 CLI 를 부르거나 파일을 쓰지 않는다.
// 스위치 하나가 설정의 어느 칸인지는 tests/surface/test_studio_agent_form.py 가 모든 하네스에서 재고, 여기서는 화면의 길만 잰다.
import { test, expect } from './nablaTest.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { CATALOG, DSH, FLASH } from './studioAgentSeeds.js'

const SKILL = { file: 'triage.md', name: 'triage', title: 'Triage', description: 'Sorts problems by risk', tags: [], draft: false, reasons: [], visibility: 'public', used_by: { agents: [], teams: [] } }
const row = (id, name, harness, extra = {}) => ({ id, name, harness_id: harness, harness_name: CATALOG.harnesses.find((one) => one.id === harness).name, runtime: harness === 'dsh' ? 'dsh' : 'cli', source: 'user',
  agent_class: 'base', specialized: true, enabled: true, description: '', base_version: 'v1', provenance: { source: 'form', origin: `studio ${harness}` }, engine: { command: harness, model_id: id }, ...extra })
const spec = (id, name, harness, settings, extra = {}) => ({ id, name, harness, description: '', instructions: 'Read the whole diff first.', knowledge: { soul: null, skills: [], rubric: null }, base_version: 'v1', artifact_preview: null, settings, ...extra })
const CLAUDE = { model: 'claude-opus-5-6', effort: 'high', permission_mode: 'plan', prompt_mode: 'append', allowed_tools: ['Read'], disallowed_tools: ['Bash'], disable_slash_commands: false, strict_mcp: false, mcp: [] }

/** 저장하고 지우면 바뀌는 가짜 서버. `agents` 는 `[로스터의 줄, 저장된 편]` 들이고 돌려주는 `world` 에 받은 저장과 지운 id 가 남는다 */
async function openStudioAgents(page, { agents = [], roster = [], catalog = {}, dsh = DSH, refuse = null } = {}) {
  const world = { roster: [...agents.map(([one]) => one), ...roster], specs: Object.fromEntries(agents.map(([one, saved]) => [one.id, saved])), saves: [], deletes: [], pictures: [], refuse }
  await stubAgentsTab(page, { roster: world.roster })
  const answer = (path, reply) => page.route((url) => url.pathname === path, reply)
  const get = (path, json) => answer(path, (route) => (route.request().method() === 'GET' ? route.fulfill({ json }) : route.continue()))
  await get('/api/registry/studio-harnesses/catalog', { ...CATALOG, ...catalog })
  await get('/api/registry/harness/catalog', dsh)
  await get('/api/skills', { skills: [SKILL], tags: [] })
  await get('/api/studio/tools', { tools: [] })
  await get('/api/mcp/servers', { servers: [{ id: 'sentry', name: 'Sentry', notes: '', transport: 'stdio', command: 'npx', args: [], enabled: true, source: 'user', env: {}, secret_env: [], secrets: [], connectable: true, reason: '' }] })
  await get('/api/registry/agent-pictures', {})
  await page.route('**/api/registry/credentials?*', (route) => route.fulfill({ json: world.saves.some((body) => body.api_key?.value) ? { configured: true, masked: 'sk-…9f2c' } : { configured: false } }))
  const save = (path) => answer(path, (route) => {
    if (route.request().method() !== 'POST') return route.fallback()
    const body = route.request().postDataJSON()
    if (world.refuse) return route.fulfill(world.refuse)
    world.saves.push(body)
    const version = `v${world.saves.length + 1}`
    const at = world.roster.findIndex((one) => one.id === body.id)
    const next = row(body.id, body.name, body.harness, { base_version: version })
    if (at < 0) world.roster.push(next)
    else world.roster[at] = next
    const { api_key: key, provider, model, preset, permission, plugins, mcp } = body
    world.specs[body.id] = spec(body.id, body.name, body.harness, body.settings || { preset, provider, model, permission, plugins, mcp, api_key_env: key?.name || null },
      { description: body.description, instructions: body.instructions, knowledge: body.knowledge, base_version: version })
    return route.fulfill({ json: { id: body.id, base_version: version } })
  })
  await save('/api/registry/studio-harnesses')
  await save('/api/registry/harness')
  await page.route((url) => /^\/api\/registry\/studio-harnesses\/[a-z0-9_-]+$/.test(url.pathname) && !url.pathname.endsWith('/catalog'), (route) => {
    const id = route.request().url().split('/').pop()
    if (route.request().method() === 'DELETE') {
      world.deletes.push(id)
      world.roster.splice(world.roster.findIndex((one) => one.id === id), 1)
      return route.fulfill({ json: { deleted: true } })
    }
    return world.specs[id] ? route.fulfill({ json: world.specs[id] }) : route.fulfill({ status: 404, json: { detail: 'missing' } })
  })
  await page.route((url) => /^\/api\/registry\/roster\/[a-z0-9_-]+\/picture$/.test(url.pathname), (route) => {
    const { picture } = route.request().postDataJSON()
    world.pictures.push([route.request().url().split('/').at(-2), picture])
    return route.fulfill({ json: { picture } })
  })
  await openAgents(page)
  await page.getByTestId('agent-hub-studio').click()
  await page.getByTestId('studio-view-agents').click()
  return world
}

const editor = (page, harness) => page.locator(`[data-testid="agent-editor"][data-harness="${harness}"]`)
const agentRow = (page, id) => page.locator(`[data-testid="studio-agents-row"][data-id="${id}"]`).getByRole('button').first()
const ask = (page) => page.getByTestId('ask-box')
const openAdvanced = (form) => form.getByTestId('agent-form-advanced').locator('summary').first().click()

test('a new agent starts with where it runs, and its text survives a change of harness', async ({ page }) => {
  await openStudioAgents(page)
  // 에이전트가 하나도 없으면 목록 없이 첫 걸음만 선다. 이 PC 에 없는 하네스는 따로 모인다
  const picker = page.getByTestId('harness-picker')
  await expect(picker).toBeVisible()
  await expect(page.getByTestId('studio-agents-list')).toHaveCount(0)
  await expect(picker.getByRole('region', { name: 'Not installed' }).getByRole('button')).toHaveText(['Gemini CLI'])
  await picker.getByRole('button', { name: 'Codex', exact: true }).click()
  await editor(page, 'codex').getByLabel('Agent name').fill('Release helper')
  await editor(page, 'codex').getByTestId('agent-instructions').fill('Write the notes.')
  await editor(page, 'codex').getByRole('button', { name: 'Runs on Codex' }).click()
  await picker.getByRole('button', { name: 'Claude Code', exact: true }).click()
  await expect(editor(page, 'claude').getByLabel('Agent name')).toHaveValue('Release helper')
  await expect(editor(page, 'claude').getByTestId('agent-instructions')).toHaveValue('Write the notes.')
  // 다른 보기를 다녀와도 적은 글은 그대로다. Studio 를 닫을 때는 폼에서도, 하네스를 고르러 온 자리에서도 먼저 묻는다
  await page.getByTestId('studio-view-tools').click()
  await page.getByTestId('studio-view-agents').click()
  await expect(editor(page, 'claude').getByTestId('agent-instructions')).toHaveValue('Write the notes.')
  await page.getByTestId('studio-close').click()
  await ask(page).getByRole('button', { name: 'Cancel', exact: true }).click()
  await editor(page, 'claude').getByRole('button', { name: 'Runs on Claude Code' }).click()
  await page.getByTestId('studio-close').click()
  await expect(ask(page)).toContainText('unsaved changes')
  await ask(page).getByRole('button', { name: 'Discard', exact: true }).click()
  await expect(page.getByTestId('builder-studio')).toHaveCount(0)
  await page.getByTestId('agent-hub-studio').click()
  await page.getByTestId('studio-view-agents').click()
  await picker.getByRole('button', { name: 'Codex', exact: true }).click()
  await expect(editor(page, 'codex').getByLabel('Agent name')).toHaveValue('')
})

test('create saves what the form shows, and the agent stands in the list as a form that can be edited again', async ({ page }) => {
  const world = await openStudioAgents(page)
  await page.getByTestId('harness-pick-claude').click()
  const form = editor(page, 'claude')
  await form.getByLabel('Agent name').fill('Security auditor')
  await form.getByLabel('Description').fill('Finds risky changes')
  await form.getByTestId('agent-instructions').fill('Read the whole diff first.')
  await form.getByTestId('agent-model').selectOption('claude-opus-5-6')
  await form.getByTestId('agent-effort').selectOption({ label: 'High' })
  await form.getByTestId('agent-permission').selectOption({ label: 'Plan' })
  await form.getByLabel('Terminal', { exact: true }).selectOption({ label: 'Block' })
  await form.getByLabel('Read files', { exact: true }).selectOption({ label: 'Allow' })
  await form.getByTestId('agent-skills-add').click()
  await page.getByTestId('pick-skill-triage').click()
  await form.getByTestId('agent-apps-add').click()
  await page.getByTestId('pick-mcp-sentry').click()
  await form.getByTestId('agent-save').click()
  await expect(page.getByTestId('toast')).toContainText('Created Security auditor')
  expect(world.saves).toHaveLength(1)
  expect(world.saves[0]).toMatchObject({ harness: 'claude', id: 'security-auditor', name: 'Security auditor', description: 'Finds risky changes', instructions: 'Read the whole diff first.',
    knowledge: { soul: null, skills: ['triage.md'], rubric: null },
    settings: { model: 'claude-opus-5-6', effort: 'high', permission_mode: 'plan', allowed_tools: ['Read'], disallowed_tools: ['Bash'], mcp: ['sentry'] } })
  expect(world.pictures.map(([id, face]) => [id, Object.keys(face).sort()])).toEqual([['security-auditor', ['color', 'head', 'icon']]])       // 이름이 정한 얼굴이 함께 저장된다
  // 저장한 편이 다시 열린 폼이다 - 고친 것이 없으니 저장 줄이 없다
  await expect(agentRow(page, 'security-auditor')).toBeVisible()
  await expect(form.getByLabel('Agent name')).toHaveValue('Security auditor')
  await expect(form.getByTestId('agent-save')).toHaveCount(0)
  await expect(form.getByTestId('agent-harness-change')).toHaveCount(0)
  await form.getByLabel('Terminal', { exact: true }).selectOption({ label: 'Default' })
  await form.getByTestId('agent-save').click()
  await expect(page.getByTestId('toast')).toContainText('Saved Security auditor')
  expect(world.saves[1]).toMatchObject({ id: 'security-auditor', base_version: 'v2', settings: { disallowed_tools: [], allowed_tools: ['Read'] } })
  await expect(form.getByTestId('agent-save')).toHaveCount(0)
})

test('Cancel puts a saved agent back, and leaving with changes asks first', async ({ page }) => {
  const world = await openStudioAgents(page, { agents: [[row('auditor', 'Auditor', 'claude'), spec('auditor', 'Auditor', 'claude', CLAUDE)], [row('helper', 'Helper', 'claude'), spec('helper', 'Helper', 'claude', CLAUDE)]] })
  await agentRow(page, 'auditor').click()
  const form = editor(page, 'claude')
  await expect(form.getByLabel('Agent name')).toHaveValue('Auditor')
  await expect(form.getByLabel('Terminal', { exact: true })).toHaveValue('deny')
  await form.getByTestId('agent-instructions').fill('Something else.')
  await form.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(form.getByTestId('agent-instructions')).toHaveValue('Read the whole diff first.')
  await expect(form.getByTestId('agent-save')).toHaveCount(0)
  await form.getByTestId('agent-instructions').fill('Something else.')
  await agentRow(page, 'helper').click()
  await ask(page).getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(form.getByTestId('agent-instructions')).toHaveValue('Something else.')
  await agentRow(page, 'helper').click()
  await ask(page).getByRole('button', { name: 'Discard', exact: true }).click()
  await expect(form.getByLabel('Agent name')).toHaveValue('Helper')
  expect(world.saves).toEqual([])
})

test('an unsaved agent stays open when one that comes before it is made elsewhere, also after Agent Hub and back', async ({ page }) => {
  const world = await openStudioAgents(page, { agents: [[row('mira', 'Mira', 'claude'), spec('mira', 'Mira', 'claude', CLAUDE)]] })
  const form = editor(page, 'claude')
  await expect(form.getByLabel('Agent name')).toHaveValue('Mira')               // 고르지 않아도 첫 에이전트가 열려 있다
  await form.getByTestId('agent-instructions').fill('Something else.')
  world.roster.unshift(row('aria', 'Aria', 'claude'))
  world.specs.aria = spec('aria', 'Aria', 'claude', CLAUDE)
  // Agent Hub 를 열면 로스터를 다시 읽는다. Studio 는 숨은 채로 남고 ⌘K 의 Open Studio 가 다시 보인다
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  await expect(page.getByTestId('builder-studio')).toBeHidden()
  await page.keyboard.press('Control+k')
  await page.getByTestId('palette-input').fill('Open Studio')
  await page.locator('[data-testid="palette-item"][data-item-id="action:studio"]').click()
  await expect(agentRow(page, 'aria')).toBeVisible()
  await expect(form.getByLabel('Agent name')).toHaveValue('Mira')
  await expect(form.getByTestId('agent-instructions')).toHaveValue('Something else.')
  await form.getByTestId('agent-save').click()
  await expect(page.getByTestId('toast')).toContainText('Saved Mira')
  expect(world.saves.map((body) => [body.id, body.instructions])).toEqual([['mira', 'Something else.']])
})

test('a problem stands under its field, a folded one opens Advanced, and a refused save keeps the text', async ({ page }) => {
  const world = await openStudioAgents(page)
  await page.getByTestId('harness-pick-codex').click()
  const form = editor(page, 'codex')
  await form.getByTestId('agent-save').click()
  await expect(form.getByRole('alert')).toHaveText('Name the agent')
  await expect(form.getByTestId('agent-form-advanced')).toHaveJSProperty('open', false)
  await form.getByLabel('Agent name').fill('보안 점검')
  await openAdvanced(form)
  await expect(form.getByTestId('agent-id')).toHaveValue('agent')              // 이름에 쓸 글자가 없어도 id 는 있다
  await form.getByTestId('agent-max_concurrent_agents').fill('99')
  await openAdvanced(form)                                                      // 접어 둔 채 저장하면
  await form.getByTestId('agent-save').click()
  await expect(form.getByTestId('agent-form-advanced')).toHaveJSProperty('open', true)
  await expect(form.getByRole('alert')).toHaveText('From 1 to 32')
  await form.getByTestId('agent-max_concurrent_agents').fill('4')
  world.refuse = { status: 500, json: { detail: 'Traceback (most recent call last): boom' } }
  await form.getByTestId('agent-save').click()
  await expect(form.getByText("Couldn't save the agent")).toBeVisible()
  await expect(form.getByText('Traceback')).toBeHidden()                        // 원문은 접힌 Details 안에만 있다
  await expect(form.getByLabel('Agent name')).toHaveValue('보안 점검')
  world.refuse = null
  await form.getByTestId('agent-save').click()
  await expect(page.getByTestId('toast')).toContainText('Created 보안 점검')
  expect(world.saves[0]).toMatchObject({ id: 'agent', name: '보안 점검', settings: { max_concurrent_agents: 4 } })
})

test('delete asks once, and an agent made in Chat opens its Agent Hub page instead of a form', async ({ page }) => {
  const chat = row('writer', 'Writer', 'claude', { agent_class: 'custom', specialized: true, provenance: { source: 'chat' }, engine: { command: 'claude', model_id: 'claude', submodel: 'claude-opus-5-6' } })
  const world = await openStudioAgents(page, { agents: [[row('auditor', 'Auditor', 'claude'), spec('auditor', 'Auditor', 'claude', CLAUDE)]], roster: [chat] })
  await agentRow(page, 'writer').click()
  await expect(page.getByTestId('agent-detail')).toBeVisible()
  await expect(page.getByTestId('agent-editor')).toHaveCount(0)
  await agentRow(page, 'auditor').click()
  await page.getByTestId('studio-agent-more').click()
  await page.getByRole('menuitem', { name: 'Delete agent' }).click()
  await expect(ask(page)).toContainText('Delete Auditor?')
  await ask(page).getByRole('button', { name: 'Delete', exact: true }).click()
  await expect(page.getByTestId('toast')).toContainText('Deleted Auditor')
  expect(world.deletes).toEqual(['auditor'])
  await expect(agentRow(page, 'auditor')).toHaveCount(0)
  await expect(agentRow(page, 'writer')).toBeVisible()
})

test('a harness that is not on this computer is installed right there, and its agent cannot be saved until then', async ({ page }) => {
  await openStudioAgents(page, { agents: [[row('scout', 'Scout', 'gemini'), spec('scout', 'Scout', 'gemini', { model: '', approval_mode: 'default', disable_extensions: false, extensions: [], allowed_mcp_servers: [] })]] })
  await expect(editor(page, 'gemini')).toBeVisible()
  await expect(page.getByTestId('harness-install-card')).toBeVisible()
  await editor(page, 'gemini').getByLabel('Agent name').fill('Scout 2')
  await expect(editor(page, 'gemini').getByTestId('agent-save')).toBeDisabled()
  await editor(page, 'gemini').getByRole('button', { name: 'Cancel', exact: true }).last().click()
  await page.getByTestId('studio-agents-new').click()
  await page.getByTestId('harness-pick-gemini').click()
  await expect(page.getByTestId('harness-install')).toContainText('Not installed')
  await expect(page.getByTestId('harness-install').getByTestId('harness-install-card')).toBeVisible()
})

test('an agent of the old DeepSeek form still opens in it, with the internals folded away, and only what differs from the defaults is saved', async ({ page }) => {
  const saved = { preset: '', provider: 'deepseek-official', model: 'deepseek-flash', permission: 'workspace-write', plugins: {}, mcp: [], api_key_env: 'DEEPSEEK_API_KEY' }
  const world = await openStudioAgents(page, { agents: [[row('coder', 'Coder', 'dsh'), spec('coder', 'Coder', 'dsh', saved)]] })
  const form = editor(page, 'dsh')
  await expect(form).toBeVisible()
  const text = await form.innerText()
  for (const gone of ['dsh ·', 'agent_ref', 'registry/harness', 'will be written to', 'DEEPSEEK_API_KEY', '@deepseek-ai']) expect(text, gone).not.toContain(gone)
  await expect(form.getByTestId('agent-model').locator('option:checked')).toHaveText(FLASH.label)
  await expect(form.getByTestId('agent-preset').locator('option')).toHaveText(['Default', 'Coder', 'Desk'])
  await expect(form.getByTestId('agent-preset').locator('option', { hasText: 'Desk' })).toHaveAttribute('disabled', '')           // 이 PC 에서 뜨지 않는 시작점
  await form.getByLabel('Agent name').fill('Flash reviewer')
  // 도구는 다른 하네스와 같은 이름으로 서고, 기본값과 다르게 둔 것만 저장된다
  await form.getByRole('switch', { name: 'Files' }).click()
  await form.getByRole('switch', { name: 'Goals' }).click()
  await form.getByRole('switch', { name: 'Goals' }).click()
  await expect(form.getByTestId('agent-plugins')).toHaveJSProperty('open', false)
  await openAdvanced(form)
  await expect(form.getByTestId('agent-id')).toHaveValue('coder')
  await expect(form.getByTestId('agent-key-name')).toHaveValue('DEEPSEEK_API_KEY')
  await form.getByTestId('agent-save').click()
  await expect(page.getByTestId('toast')).toContainText('Saved Flash reviewer')
  expect(world.saves[0]).toMatchObject({ harness: 'dsh', id: 'coder', name: 'Flash reviewer', provider: 'deepseek-official', model: 'deepseek-flash', permission: 'workspace-write', plugins: { 'tool-fs': false }, api_key: { name: 'DEEPSEEK_API_KEY', value: '' } })
})

test('a DeepSeek agent takes a model by name, keeps its key out of the form after saving, and can be checked', async ({ page }) => {
  const saved = { preset: '', provider: 'deepseek-official', model: 'deepseek-flash', permission: 'read-only', plugins: {}, mcp: [], api_key_env: 'DEEPSEEK_API_KEY' }
  const world = await openStudioAgents(page, { agents: [[row('coder', 'Coder', 'dsh'), spec('coder', 'Coder', 'dsh', saved, { patch: 'agent-default-model: deepseek-flash\n' })]] })
  await page.route('**/api/registry/harness/verify', (route) => route.fulfill({ json: { ok: true, seconds: 1.2, answer: 'ok' } }))
  const form = editor(page, 'dsh')
  await expect(form.getByTestId('agent-permission')).toHaveValue('read-only')
  await form.getByTestId('agent-check').click()
  await expect(page.getByTestId('agent-check-result')).toContainText('Works · 1.2s')
  await form.getByTestId('agent-model').selectOption({ label: 'Other…' })
  await form.getByTestId('agent-model-name').fill('custom-model')
  await form.getByTestId('agent-key').fill('typed-by-the-person')
  await expect(form.getByTestId('agent-check')).toHaveCount(0)                 // 고친 것이 있으면 저장된 편을 재지 않는다
  await form.getByTestId('agent-save').click()
  await expect(page.getByTestId('toast')).toContainText('Saved Coder')
  expect(world.saves[0]).toMatchObject({ id: 'coder', model: 'custom-model', api_key: { name: 'DEEPSEEK_API_KEY', value: 'typed-by-the-person' }, base_version: 'v1' })
  await expect(form.getByTestId('agent-key')).toHaveValue('')
  await expect(form.getByTestId('agent-key')).toHaveAttribute('placeholder', 'sk-…9f2c')
  await expect(form.getByTestId('agent-save')).toHaveCount(0)
  await expect(form.getByTestId('agent-model-name')).toHaveValue('custom-model')
})
