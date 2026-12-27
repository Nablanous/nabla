// ACP 에이전트(D135) — 등록 폼의 `ACP agent` 프리셋과 신뢰 검토 창의 선언 표.
//
// 첫 스펙은 폼이 만든 선언이 서버의 등록 검증을 그대로 지나는지 본다(폼과 서버가 같은 모양을 말하는가). 에이전트는 **부르지 않는다** —
// Test connection·Probe 를 누르지 않고, 명령은 **없는 경로**라 어떤 경우에도 이 기계에서 무엇도 뜨지 않는다. 만든 모델과 로스터 편은
// `finally` 에서 지운다(registry/ 는 git 추적 대상이다).
// 둘째 스펙은 번들이 들이는 ACP 모델의 검토 창이다. 서버에 모델과 팀을 실제로 들이므로 NABLA_MOCK=1 격리 인스턴스에서만 돈다
// (NABLA_MOCK_E2E=1 — 없으면 skip). 검토 창이 명령만 보이고 ACP 인자·env 를 빼면 사람은 보지 않은 것을 켜게 된다.
import { test, expect } from './nablaTest.js'

import { removeModel, removeTeam } from './cleanup.js'
import { makeZip } from './zip.js'
import { openAgentTeams, openBaseAgent } from './agentHub.js'
import { chooseWay, openAdvanced, openCreateAgent } from './addAgent.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const MOCK = process.env.NABLA_MOCK_E2E === '1'
const FAKE = 'C:/nabla-acp-not-a-real-tool/fake-agent.exe'
const WS_KEYS = ['nabla.workspace', 'nabla.chat.workspace', 'nabla.run.workspace']

async function clearWorkspaces(page) {
  await page.addInitScript((keys) => {
    try { for (const k of keys) localStorage.removeItem(k) } catch {}
  }, WS_KEYS)
}

const suffix = () => Math.random().toString(36).slice(2, 8)
const modelRow = async (request, id) => (await (await request.get(`${API}/api/registry/models`)).json()).find((m) => m.id === id)

test('Create agent › Command › ACP agent registers an agent that speaks ACP', async ({ page, request }) => {
  const id = `e2e-acp-${suffix()}`
  await clearWorkspaces(page)
  try {
    await page.goto('/')
    await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
    await expect(page.getByTestId('agents-heading')).toBeVisible()
    const panel = await openCreateAgent(page)
    await chooseWay(panel, 'command')                     // 길 카드가 먼저다(D532) - 명령줄 폼은 고른 뒤에 선다

    // 기본 프리셋은 argv 폼이다 — 보이는 칸 넷(Name · Command · How to send the prompt · Output)과 접힌 Advanced
    await expect(panel.getByTestId('output-mode')).toBeVisible()
    await expect(panel.getByTestId('prompt-mode').getByRole('radio', { name: 'After a flag…' })).toHaveAttribute('aria-checked', 'true')   // 기본 프리셋(hermes)은 `-z` 플래그 뒤
    await panel.getByRole('button', { name: 'ACP agent', exact: true }).click()
    // ACP 폼 — 보이는 칸은 셋(Output 이 없다)이고 방식은 ACP 다. 시동 인자 · 기본 모델은 접힌 Advanced 안, argv 폼의 칸은 없다
    await expect(panel.getByTestId('prompt-mode').getByRole('radio', { name: 'ACP', exact: true })).toHaveAttribute('aria-checked', 'true')
    await expect(panel.getByTestId('output-mode')).toHaveCount(0)
    await openAdvanced(panel)
    const args = panel.getByTestId('acp-args')
    await expect(args).toHaveValue('acp')
    await expect(panel.getByTestId('acp-command')).toHaveValue('')
    await expect(panel.getByText('Resume flag')).toHaveCount(0)
    await expect(panel.getByText('Leave out {prompt}')).toBeVisible()
    const submit = panel.getByRole('button', { name: 'Create agent', exact: true })
    await expect(submit).toBeDisabled()                       // id 와 명령이 있어야 한다

    await panel.getByTestId('agent-id').fill(id)
    await panel.getByTestId('acp-command').fill(FAKE)
    await args.fill('agent\nstdio')
    await expect(submit).toBeEnabled()
    await submit.click()
    // 저장이 곧 등록이다 - 만들기 폼이 닫히고 새 에이전트의 상세가 열린다. 제 명령줄을 든 등록은 기본 공급자라 홈에 카드가 없고 Providers 의 줄이 다시 연다(D769)
    await expect(panel).toHaveCount(0, { timeout: 15000 })
    await expect(page.getByTestId('agent-detail')).toBeVisible({ timeout: 15000 })
    await openBaseAgent(page, id)

    const row = await modelRow(request, id)
    expect(row).toBeTruthy()
    expect(row.adapter).toBe('acp')
    expect(row.command).toBe(FAKE)
    expect(row.acp).toEqual({ args: ['agent', 'stdio'] })
    expect(row.cli).toBeUndefined()
    expect(row.cli_model).toBe('agent-default')
    expect(row.source).toBe('user')
    const agent = await request.get(`${API}/api/registry/roster/${id}`)
    expect(agent.ok()).toBeTruthy()
    const doc = await agent.json()
    expect(doc.runtime).toBe('cli')
    expect(doc.engine.model_id).toBe(id)
  } finally {
    await removeModel(request, id)
  }
})

// "How to send the prompt" 는 저장되는 선언을 바꾸지 않는다 - `ACP` 를 고르면 ACP 프리셋과 같은 선언이, `After a flag…` 를 고르면 플래그 뒤에 {prompt} 가 오는 선언이 저장된다.
// 에이전트는 부르지 않는다(Test 를 누르지 않고 명령은 없는 경로다). 만든 모델과 로스터 편은 `finally` 에서 지운다.
test('How to send the prompt › ACP on "Other command" saves the same declaration as the ACP agent preset', async ({ page, request }) => {
  const id = `e2e-acp-seg-${suffix()}`
  await clearWorkspaces(page)
  try {
    await page.goto('/')
    await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
    const panel = await openCreateAgent(page)
    await chooseWay(panel, 'command')                     // 길 카드가 먼저다(D532) - 명령줄 폼은 고른 뒤에 선다
    await panel.getByRole('button', { name: 'Other command', exact: true }).click()
    const modes = panel.getByTestId('prompt-mode')
    await expect(modes.getByRole('radio', { name: 'As the last argument' })).toHaveAttribute('aria-checked', 'true')
    await panel.getByTestId('agent-name').fill('E2E ACP via segment')
    await panel.getByTestId('agent-command').fill(FAKE)
    await modes.getByRole('radio', { name: 'ACP', exact: true }).click()
    await expect(panel.getByTestId('acp-command')).toHaveValue(FAKE)            // 명령 칸은 그대로 이어진다
    await openAdvanced(panel)
    await expect(panel.getByTestId('acp-args')).toHaveValue('acp')
    await panel.getByTestId('agent-id').fill(id)                                // 이름에서 지은 제안을 직접 쓴 id 로 덮는다
    await panel.getByRole('button', { name: 'Create agent', exact: true }).click()
    await expect(panel).toHaveCount(0, { timeout: 15000 })

    const row = await modelRow(request, id)
    expect(row).toBeTruthy()
    expect(row.adapter).toBe('acp')
    expect(row.command).toBe(FAKE)
    expect(row.acp).toEqual({ args: ['acp'] })
    expect(row.cli).toBeUndefined()
    expect(row.cli_model).toBe('agent-default')
    expect(row.supports_session).toBe(true)
    expect(row.name).toBe('E2E ACP via segment')                                // 이름 칸은 표시 이름으로 간다
    const doc = await (await request.get(`${API}/api/registry/roster/${id}`)).json()
    expect(doc.name).toBe('E2E ACP via segment')
  } finally {
    await removeModel(request, id)
  }
})

test('How to send the prompt › After a flag… saves the prompt right behind that flag', async ({ page, request }) => {
  const id = `e2e-flag-${suffix()}`
  await clearWorkspaces(page)
  try {
    await page.goto('/')
    await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
    const panel = await openCreateAgent(page)
    await chooseWay(panel, 'command')                     // 길 카드가 먼저다(D532) - 명령줄 폼은 고른 뒤에 선다
    await panel.getByRole('button', { name: 'Other command', exact: true }).click()
    const modes = panel.getByTestId('prompt-mode')
    await expect(panel.getByTestId('prompt-flag')).toHaveCount(0)               // 플래그 칸은 그 방식을 고를 때만 선다
    await modes.getByRole('radio', { name: 'After a flag…' }).click()
    const flag = panel.getByTestId('prompt-flag')
    await expect(flag).toHaveValue('-p')                                        // 기본값
    await flag.fill('ask')                                                      // 대시 없이 쳐도 한 낱말 플래그로 다듬는다
    await panel.getByTestId('agent-command').fill(FAKE)
    await openAdvanced(panel)
    await expect(panel.getByTestId('agent-args')).toHaveValue('--ask\n{prompt}')   // Arguments 칸이 실제 인자를 그대로 보인다
    await panel.getByTestId('agent-id').fill(id)
    await panel.getByTestId('output-mode').getByRole('radio', { name: 'JSON' }).click()
    await panel.getByTestId('answer-field').fill('reply.text')
    await panel.getByRole('button', { name: 'Create agent', exact: true }).click()
    await expect(panel).toHaveCount(0, { timeout: 15000 })

    const row = await modelRow(request, id)
    expect(row).toBeTruthy()
    expect(row.adapter).toBe('external')
    expect(row.command).toBe(FAKE)
    expect(row.cli).toEqual({ args: ['--ask', '{prompt}'], output: 'json', text_path: 'reply.text' })
  } finally {
    await removeModel(request, id)
  }
})

test.describe('ACP model in a bundle (mock backend)', () => {
  test.skip(!MOCK, 'Imports a bundle into the server — needs the isolated NABLA_MOCK=1 instance (NABLA_MOCK_E2E=1).')

  test('the review shows the arguments and settings the ACP model declares, and it comes in off', async ({ page, request }) => {
    const s = suffix()
    const modelId = `acp-risky-${s}`
    const teamId = `acp_bundle_${s}`
    const model = {
      id: modelId, interface: 'cli', adapter: 'acp', command: FAKE,
      acp: { args: ['agent', ['-m', '{model}'], 'stdio'], env: { NODE_OPTIONS: '--require x.js' },
        new_meta: { full: { yoloMode: true } } },
      cli_model: 'agent-default', submodels: ['agent-default'],
    }
    const structure = {
      meta: { id: teamId, name: `ACP bundle ${s}`, version: 1, status: 'draft' },
      graph: {
        nodes: [{ id: 'worker', model: { id: modelId }, role: { title: 'Worker' }, role_prompt: 'Do the work.' }],
        edges: [], parallel_groups: [], final_output: 'worker',
      },
      policy: { workspace: 'none', max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
    }
    const zip = makeZip({
      'manifest.json': JSON.stringify({ kind: 'architecture', format_version: 4, name: structure.meta.name }),
      'structure.json': JSON.stringify(structure),
      'models_required.json': JSON.stringify([model]),
    })
    await clearWorkspaces(page)
    try {
      await page.goto('/')
      await openAgentTeams(page)
      await expect(page.getByTestId('team-list')).toBeVisible({ timeout: 20000 })   // 첫 로드는 dev 서버가 모듈을 변환하느라 느리다
      await page.locator('input[type="file"][accept=".zip,application/zip"]')
        .setInputFiles({ name: `${teamId}.nabla.zip`, mimeType: 'application/zip', buffer: zip })
      const review = page.getByRole('dialog', { name: 'Review this bundle before importing' })
      const models = review.getByTestId('bundle-risk-models')
      await expect(models).toContainText(new RegExp(modelId.replaceAll('-', ' '), 'i'))
      await expect(models).toContainText('acp')
      await expect(models).toContainText(FAKE)
      await expect(models).toContainText('agent [-m {model}] stdio')          // 묶음은 대괄호 — 값이 없으면 빠지는 인자
      await expect(models).toContainText('acp.env')
      await expect(models).toContainText('--require x.js')
      await expect(models).toContainText('acp.new_meta')
      await expect(models).toContainText('yoloMode')
      await review.getByRole('button', { name: 'Import with these turned off' }).click()

      const result = page.getByRole('dialog', { name: 'Import result' })
      await expect(result.getByTestId('import-disabled-models')).toContainText(new RegExp(modelId.replaceAll('-', ' '), 'i'))
      const off = await modelRow(request, modelId)
      expect(off.available).toBe(false)
      expect(off.unavailable_reason).toMatch(/^Imported from a bundle/)
      expect(off.acp.args).toEqual(['agent', ['-m', '{model}'], 'stdio'])
      await result.getByRole('button', { name: 'Done' }).click()
    } finally {
      await removeTeam(request, teamId)
      await removeModel(request, modelId)
    }
  })
})
