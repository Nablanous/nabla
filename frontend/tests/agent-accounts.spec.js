import { openStudioTeam } from './studio.js'
// 같은 CLI의 계정 두 편을 등록하고 기존 Chat/Build 선택·Usage 표면으로 이어지는지 검사한다.
import { test, expect } from './nablaTest.js'
import { INSPECTOR } from './selectors.js'
import { openAgentTeams } from './agentHub.js'
import { openConnectAdvanced, openConnectAgents, pickTab } from './frame.js'

test('two Claude accounts register, select in Build, and have separate Usage cards', async ({ page }) => {
  const docs = [], registrations = [], saves = []
  const catalog = { installed: [{ id: 'claude', name: 'Claude Code', location: 'Local', distro: null,
    path: '/tools/claude', agents: [], enabled: true, accounts_supported: true,
    website: 'https://code.claude.com/docs/en/setup' }], available: [], distros: [], errors: [] }
  await page.route('**/api/agent-catalog**', async route => {
    const req = route.request()
    if (req.method() === 'POST') {
      const body = req.postDataJSON(); registrations.push(body)
      const account = { vendor: 'claude', label: body.label, config_dir: body.config_dir,
        credentials_ref: body.config_dir + '/.credentials.json' }
      docs.push({ id: body.id, name: `Claude Code · ${body.label}`, enabled: true, runtime: 'cli',
        harness_mode: 'inherit', engine: { model_id: 'claude-code', env: { CLAUDE_CONFIG_DIR: body.config_dir } }, account })
      catalog.installed[0].agents.push({ id: body.id, name: docs.at(-1).name, enabled: true, account })
      catalog.installed[0].agent_id = body.id
    }
    await route.fulfill({ json: catalog })
  })
  await page.route('**/api/registry/roster', route => route.fulfill({ json: docs }))
  await page.route('**/api/settings', route => route.request().method() === 'GET'
    ? route.fulfill({ json: { theme: 'light', chat_defaults: { agent: 'work' } } }) : route.continue())
  const team = { meta: { id: 'account-selection', name: 'Account selection', version: 1, status: 'draft' },
    graph: { nodes: [{ id: 'a', agent_ref: 'work', role: { title: 'Account worker' }, role_prompt: 'p' }],
      edges: [], parallel_groups: [], final_output: 'a' }, policy: { max_parallel: 1 } }
  await page.route('**/api/structures', async route => {
    if (route.request().method() === 'POST') {
      saves.push(route.request().postDataJSON())
      return route.fulfill({ json: { saved: true, structure: saves.at(-1) } })
    }
    return route.fulfill({ json: [team] })
  })
  await page.route('**/api/structures/account-selection', route => {
    if (route.request().method() === 'PUT') saves.push(route.request().postDataJSON())
    return route.fulfill({ json: route.request().method() === 'GET' ? team : { saved: true, structure: saves.at(-1) } })
  })
  await page.route('**/api/usage*', route => route.fulfill({ json: { providers: {}, agents: [], local: { days: [], by_model: {} },
    accounts: docs.map((d, i) => ({ id: `claude:agent-${d.id}`, vendor: 'claude', label: d.account.label,
      status: 'ok', default: false, as_of: new Date().toISOString(), windows: [{ id: 'session', label: 'Session', percent: 10 + 60 * i, resets_at: null }] })) } }))
  await page.goto('/')
  // D670 - 옛 Settings 의 Connections · Agents · Usage accounts · Design assistant 는 Agent Hub › Connect agents 다(계정 메뉴를 거치지 않는다 - D710)
  await openConnectAdvanced(await openConnectAgents(page))
  const accounts = page.getByTestId('accounts-claude')
  for (const [id, label] of [['work', 'Work'], ['personal', 'Personal']]) {
    await accounts.getByRole('button', { name: 'Add account', exact: true }).click()
    await accounts.getByTestId('account-form-advanced').locator('summary').click()     // 아이디 · 폴더는 Advanced 아래에 있다(D640)
    await accounts.getByLabel('Account ID', { exact: true }).fill(id)
    await accounts.getByLabel('Account label', { exact: true }).fill(label)
    await accounts.getByLabel('Config directory', { exact: true }).fill('/profiles/' + id)
    await accounts.getByRole('button', { name: 'Register account', exact: true }).click()
    await expect(accounts.getByTestId('account-' + id)).toContainText(label)
    await expect(accounts.getByLabel('Account label', { exact: true })).toHaveCount(0)   // 등록이 끝나 폼이 닫혔다 - 그 전에 떠나면 앱이 버릴지 묻는다
  }
  expect(registrations).toEqual([
    { id: 'work', label: 'Work', config_dir: '/profiles/work' },
    { id: 'personal', label: 'Personal', config_dir: '/profiles/personal' },
  ])
  await page.getByTestId('agent-hub-setup-back').click()     // D670 - Agent Hub › Connect agents 에서 목록으로
  // Chat 에서 그 계정을 골라 보내던 단언은 Nabla 의 Chat 화면과 함께 걷었다(D654 - 엔진 채팅은 엔진의 고르기를 쓴다)
  await openAgentTeams(page)
  await openStudioTeam(page, { label: 'Account selection' })
  await page.locator('.react-flow__node').filter({ hasText: 'Account worker' }).click()
  const inspector = page.locator(INSPECTOR)
  await expect(inspector.getByTestId('node-agent-row')).toContainText('Claude Code · Work')
  await inspector.getByRole('button', { name: 'Change', exact: true }).click()
  await inspector.getByRole('button', { name: /Claude Code · Personal/ }).click()
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect.poll(() => saves.length).toBeGreaterThan(0)
  expect(saves.at(-1).graph.nodes[0].agent_ref).toBe('personal')
  await pickTab(page, 'Usage', 'stats')                              // Usage 탭은 팔레트의 Go to 로 연다 - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  await expect(page.getByTestId('usage-account-claude:agent-work')).toContainText('Work')
  await expect(page.getByTestId('usage-account-claude:agent-personal')).toContainText('Personal')
  await expect(page.getByTestId('usage-account-claude:agent-work')).toContainText('10%')
  await expect(page.getByTestId('usage-account-claude:agent-personal')).toContainText('70%')
})

test('legacy default profile does not advertise an environment override and can be removed when removable', async ({ page }) => {
  const deleted = []
  let present = true
  await page.route('**/api/agent-catalog**', route => route.fulfill({ json: {
    installed: [{ id: 'claude', name: 'Claude Code', location: 'Local', path: '/tools/claude',
      enabled: present, default: present, agent_id: present ? 'claude' : null, accounts_supported: true,
      agents: present ? [{ id: 'claude', name: 'Claude Code', enabled: true, default: true, removable: true, account_explicit: false,
        account: { label: 'Claude Code', config_dir: '/profiles/native' } }] : [] }], available: [], distros: [], errors: [] } }))
  await page.route((url) => url.pathname === '/api/registry/roster/claude', route => {       // 삭제는 본 의존 목록의 지문을 질의로 싣는다
    if (route.request().method() !== 'DELETE') return route.continue()
    deleted.push('claude')
    present = false
    return route.fulfill({ json: { deleted: true, id: 'claude' } })
  })
  await page.route('**/api/account-dependencies/claude', route => route.fulfill({ json: { dependencies: [] } }))    // 이 계정을 쓰는 것이 없다 - 있으면 창이 먼저 묻는다(account-dependency-rebinding.spec.js)
  await page.goto('/')
  // D670 - 옛 Settings 의 Connections · Agents · Usage accounts · Design assistant 는 Agent Hub › Connect agents 다(계정 메뉴를 거치지 않는다 - D710)
  await openConnectAdvanced(await openConnectAgents(page))
  const account = page.getByTestId('account-claude')
  const remove = async () => {
    await account.getByTestId('account-more-claude').click()
    await page.getByTestId('account-remove-claude').click()
  }
  await expect(account).toContainText("Uses the CLI's current profile")
  await expect(account).not.toContainText('CLAUDE_CONFIG_DIR=')
  await expect(account).not.toContainText('/profiles/native')
  await remove()
  const confirm = page.getByRole('dialog', { name: 'Remove Claude Code?' })
  await expect(confirm).toBeVisible()
  await confirm.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(account).toBeVisible()
  await remove()
  await confirm.getByRole('button', { name: 'Remove', exact: true }).click()
  await expect(page.getByTestId('account-claude')).toHaveCount(0)
  expect(deleted).toEqual(['claude'])
})
