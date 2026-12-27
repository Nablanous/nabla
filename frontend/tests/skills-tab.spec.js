import { openStudioTeam } from './studio.js'
// Skills 탭(D157) — 범용 스킬 저장소와 붙이기. 저장소에서 만들고(폼 · Markdown) · 찾고 · 꼬리표로 거르고 · 고치고 · 지우고 · 가져오며,
// 에이전트 상세와 Build 인스펙터는 이미 있는 편만 골라 붙이고 뗀다(초안은 고를 수 없다). 에이전트에만 붙은 편은 한 번 묻고 거기서 떼며 지우고, 팀이 쓰는 편은 지우지 않는다(D769).
//
// 격리 mock 인스턴스 전용 — 데이터 루트에 스킬 · 로스터 에이전트 · 팀을 만들고 지운다(NABLA_MOCK_E2E=1). 모델은 부르지 않는다.
import { test, expect } from './nablaTest.js'

import { removeAgent, removeSkill, removeTeam } from './cleanup.js'
import { INSPECTOR } from './selectors.js'
import { openAgentTeams } from './agentHub.js'
import { openSkills } from './frame.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const MOCK = process.env.NABLA_MOCK_E2E === '1'
const TAG = 'e2etag'
const SAVED = { timeout: 20000 }
const uid = () => Math.random().toString(36).slice(2, 8)

const readyFields = (name, title) => ({
  name, title, tags: `${TAG}, units`,
  description: 'Checks that every quantity carries a unit',
  when_to_use: 'When a node does numeric work',
  tools: '없음',
  task: 'Check every quantity in the answer for a unit.',
  procedure: '1. List the quantities.\n2. Compare each unit with the expected one.',
  checks: 'Every quantity has a unit and the units agree.',
})

async function makeSkill(request, fields) {
  const res = await request.post(`${API}/api/skills`, { data: { fields } })
  expect(res.ok(), await res.text()).toBeTruthy()
  return res.json()
}

// 출하된 claude 편을 복사한 사용자 에이전트 — 고칠 수 있는 편(source: user)이어야 붙이기 단추가 산다
async function makeAgent(request, id, name, harness = {}) {
  const claude = await (await request.get(`${API}/api/registry/roster/claude`)).json()
  const { base_version, harness_id, harness_name, effective_harness_mode, effective_transport, pty_carries, ...stored } = claude
  const res = await request.post(`${API}/api/registry/roster`, { data: { ...stored, id, name, harness } })
  expect(res.ok(), await res.text()).toBeTruthy()
}

const roster = async (request, id) => (await (await request.get(`${API}/api/registry/roster/${id}`)).json())

// 편집기의 칸 하나 - 칸을 감싼 줄(`section`)도 같은 이름을 달아 역할로 찾는다
const field = (editor, label) => editor.getByRole('textbox', { name: label, exact: true })
// 드물게 고치는 칸(Tools · Tags · Name)은 접힌 Advanced 에 있다
const openAdvanced = (editor) => editor.getByTestId('skill-editor-advanced').locator('summary').click()
// 상세 ⋯ 의 Delete 를 누르고 뜬 물음을 돌려준다
async function askDelete(page, detail, title) {
  await detail.getByRole('button', { name: 'More actions for this skill' }).click()
  await page.getByTestId('skill-delete').click()
  const ask = page.getByRole('dialog', { name: `Delete ${title}?`, exact: true })
  await expect(ask).toBeVisible()
  return ask
}

test.describe('Skills library', () => {
  test.skip(!MOCK, 'Writes skills, agents and teams into the data root — needs the isolated NABLA_MOCK=1 instance.')

  test('create with the form, search, filter by tag, edit through Markdown and delete', async ({ page, request }) => {
    const ready = `e2e_unit_${uid()}`
    const draft = `e2e_draft_${uid()}`
    try {
      await page.goto('/')
      await openSkills(page)
      const tab = page.getByTestId('skills-tab')
      // 제목은 사이드바 머리의 Skills 하나다(보기 고르기가 그 이름을 보여 글은 화면 밖이다) - 캔버스에는 화면 머리가 없고 상세의 띠뿐이다(D698 → D769)
      await expect(tab.locator('.split-nav-header').getByRole('heading', { name: 'Skills', exact: true })).toHaveCount(1)
      await expect(tab.getByRole('heading', { name: 'Skills', exact: true })).toHaveCount(1)
      await expect(tab.getByTestId('repository-view-skills')).toHaveText('Skills')
      await expect(tab.getByTestId('repository-view-skills')).toHaveAttribute('aria-checked', 'true')
      await expect(tab.locator('.pane-header:not(.detail-bar)')).toHaveCount(0)

      // 폼으로 만들기 — 다섯 부분을 채우면 붙일 수 있는 편이다. 만들기는 사이드바 머리의 `+` 다
      await expect(tab.getByTestId('repository-new')).toHaveAccessibleName('New skill')
      await tab.getByTestId('repository-new').click()
      const editor = tab.getByTestId('skill-editor')
      await openAdvanced(editor)
      for (const [label, value] of Object.entries({
        Title: 'Unit check e2e', Name: ready, Description: 'Checks that every quantity carries a unit',
        'When to use': 'When a node does numeric work', Tools: '없음', Tags: `${TAG}, units`,
        Task: 'Check every quantity in the answer for a unit.', Procedure: '1. List the quantities.', Checks: 'Every quantity has a unit.',
      })) await field(editor, label).fill(value)
      await expect(editor.getByTestId('skill-check')).toHaveText('Ready')
      await editor.getByRole('button', { name: 'Create', exact: true }).click()
      const detail = tab.getByTestId('skill-detail')
      await expect(detail).toHaveAttribute('data-skill', ready)
      await expect(detail.getByRole('heading', { name: 'Unit check e2e' })).toBeVisible()
      await expect(detail.getByTestId('skill-state')).toHaveCount(0)
      await expect(detail.getByTestId('skill-part-procedure')).toContainText('List the quantities')
      const holders = detail.getByTestId('library-agents')                            // 이것을 든 에이전트 · 팀(D769) - 아직 없으면 더하기 하나다
      await expect(holders.locator('[data-equipment]')).toHaveCount(0)
      await expect(holders.getByTestId('library-agents-add')).toBeEnabled()
      const file = await (await request.get(`${API}/api/skills/${ready}`)).json()
      expect(file.content).toContain(`# Skill: Unit check e2e`)
      expect(file.content).toContain('## 작업 절차')
      expect(file.draft).toBe(false)

      // 이름만 쓴 편은 초안으로 저장된다 — 까닭이 보인다
      await tab.getByTestId('repository-new').click()
      await openAdvanced(editor)
      await field(editor, 'Name').fill(draft)
      await field(editor, 'Tags').fill(TAG)
      await expect(editor.getByTestId('skill-check')).toContainText('Saves as a draft')
      await editor.getByRole('button', { name: 'Create', exact: true }).click()
      await expect(detail).toHaveAttribute('data-skill', draft)
      await expect(detail.getByTestId('skill-state')).toHaveText('Draft')
      await expect(detail.getByTestId('skill-status')).toBeVisible()
      await expect(holders).toContainText('Finish the draft to add it to an agent')   // 초안은 붙일 수 없다 - 더하기 자리에 까닭이 선다
      await expect(holders.getByTestId('library-agents-add')).toHaveCount(0)

      // 찾기 · 꼬리표 거르기
      const list = tab.getByTestId('skill-list')
      const search = tab.getByLabel('Search skills')
      await search.fill('unit check e2e')
      await expect(list.getByTestId(`skill-row-${ready}`)).toBeVisible()
      await expect(list.getByTestId(`skill-row-${draft}`)).toHaveCount(0)
      await search.fill('no-such-skill-anywhere')
      await expect(list).toContainText('No matches')
      await search.fill('')
      const tagChip = tab.getByLabel('Tag', { exact: true })
      await tagChip.selectOption(TAG)
      const tagged = (await (await request.get(`${API}/api/skills?tag=${TAG}`)).json()).skills.length
      await expect(list.locator('[data-testid^="skill-row-"]')).toHaveCount(tagged)
      await tagChip.selectOption('')

      // 고치기 — Markdown 으로 바꿔 보면 서버가 지은 글이고, 폼으로 돌아와 고쳐 저장한다
      await list.getByTestId(`skill-row-${ready}`).click()
      await expect(detail).toHaveAttribute('data-skill', ready)
      await detail.getByRole('button', { name: 'Edit', exact: true }).click()
      await editor.getByRole('radio', { name: 'Edit as Markdown', exact: true }).click()
      const text = editor.getByLabel('Skill file')
      await expect(text).toHaveValue(/# Skill: Unit check e2e/)
      await expect(text).toHaveValue(new RegExp(`tags: ${TAG}, units`))
      await editor.getByRole('radio', { name: 'Form', exact: true }).click()
      await openAdvanced(editor)
      await expect(field(editor, 'Name')).toBeDisabled()
      await field(editor, 'Description').fill('Checks units in numeric answers')
      await editor.getByRole('button', { name: 'Save', exact: true }).click()
      await expect(detail).toContainText('Checks units in numeric answers')
      await expect.poll(async () => (await (await request.get(`${API}/api/skills/${ready}`)).json()).description, SAVED)
        .toBe('Checks units in numeric answers')

      // 지우기 — ⋯ 의 Delete 가 한 번 묻는다. 물리면 그대로다
      await list.getByTestId(`skill-row-${draft}`).click()
      await expect(detail).toHaveAttribute('data-skill', draft)
      const ask = await askDelete(page, detail, draft)
      await expect(ask).toContainText('This cannot be undone.')
      await ask.getByRole('button', { name: 'Cancel', exact: true }).click()
      await expect(ask).toHaveCount(0)
      await expect(detail).toHaveAttribute('data-skill', draft)
      expect((await request.get(`${API}/api/skills/${draft}`)).status()).toBe(200)
      await (await askDelete(page, detail, draft)).getByRole('button', { name: 'Delete', exact: true }).click()
      await expect(list.getByTestId(`skill-row-${draft}`)).toHaveCount(0)
      await expect(detail).not.toHaveAttribute('data-skill', draft)                   // 지운 편의 상세가 남지 않는다
      expect((await request.get(`${API}/api/skills/${draft}`)).status()).toBe(404)
    } finally {
      await removeSkill(request, ready)
      await removeSkill(request, draft)
    }
  })

  test('import previews first, flags drafts and never overwrites a skill that exists', async ({ page, request }) => {
    const fresh = `e2e_import_${uid()}`
    const taken = `e2e_taken_${uid()}`
    await makeSkill(request, readyFields(taken, 'Already here'))
    try {
      await page.goto('/')
      await openSkills(page)
      const tab = page.getByTestId('skills-tab')
      await tab.getByTestId('skill-more').click()                                  // Import 는 사이드바 머리의 ⋯ 안이다(D698)
      await page.getByTestId('skill-import-open').click()
      const dialog = page.getByTestId('skill-import')
      // 바깥 꼴(SKILL.md 류 머리 + 본문)은 이 꼴로 옮겨진다(비는 절이 있어 초안), 있는 이름은 덮지 않는다
      await dialog.getByTestId('skill-import-files').setInputFiles([
        { name: `${fresh}.md`, mimeType: 'text/markdown', buffer: Buffer.from(`---\nname: ${fresh}\ndescription: A fresh skill\n---\n# Fresh import\n\nStep one.\n`) },
        { name: `${taken}.md`, mimeType: 'text/markdown', buffer: Buffer.from('---\nname: ' + taken + '\ndescription: x\n---\nbody\n') },
      ])
      const item = (name) => dialog.locator(`[data-testid="skill-import-item"][data-name="${name}"]`)
      await expect(item(fresh)).toHaveAttribute('data-status', 'new')
      await expect(item(fresh)).toContainText('Draft')
      await expect(item(taken)).toHaveAttribute('data-status', 'exists')
      expect((await request.get(`${API}/api/skills/${fresh}`)).status()).toBe(404)   // 미리 보기는 쓰지 않는다
      await dialog.getByRole('button', { name: 'Import 1', exact: true }).click()
      await expect(item(fresh)).toHaveAttribute('data-status', 'imported')
      await expect(dialog).toContainText('Imported 1 skill')
      await dialog.getByRole('button', { name: 'Done', exact: true }).click()
      await expect(tab.getByTestId('skill-detail')).toHaveAttribute('data-skill', fresh)
      const got = await (await request.get(`${API}/api/skills/${fresh}`)).json()
      expect(got.draft).toBe(true)
      expect(got.content).toContain('# Skill: Fresh import')
      expect((await (await request.get(`${API}/api/skills/${taken}`)).json()).title).toBe('Already here')
    } finally {
      await removeSkill(request, fresh)
      await removeSkill(request, taken)
    }
  })

  test('an agent attaches a skill from the library, the library shows where it is used, and detaching frees it', async ({ page, request }) => {
    const ready = `e2e_attach_${uid()}`
    const draft = `e2e_attach_draft_${uid()}`
    const agent = `e2e-skill-agent-${uid()}`
    const agentName = `E2E Skill Agent ${agent.slice(-6)}`
    await makeSkill(request, readyFields(ready, 'Attach me'))
    await makeSkill(request, { name: draft, title: 'Not finished' })
    await makeAgent(request, agent, agentName)
    try {
      await page.goto('/')
      await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
      await page.locator('.agent-card').filter({ hasText: agentName }).first().getByRole('button', { name: new RegExp(agentName) }).first().click()
      const card = page.getByTestId('agent-skills')
      await expect(card.getByTestId('attached-skill')).toHaveCount(0)

      // 고르기 — 초안은 눌리지 않고, 붙일 수 있는 편을 누르면 로스터에 실린다
      await card.getByRole('button', { name: 'Add skill' }).click()
      const picker = page.getByTestId('skill-picker')
      await picker.getByLabel('Search skills').fill('e2e_attach')
      await expect(picker.getByTestId(`pick-skill-${draft}`)).toBeDisabled()
      await expect(picker.getByTestId(`pick-skill-${draft}`)).toContainText('Draft')
      await picker.getByTestId(`pick-skill-${ready}`).click()
      await expect(picker).toHaveCount(0)
      await expect(card.locator(`[data-testid="attached-skill"][data-file="${ready}.md"]`)).toContainText('Attach me')
      await expect.poll(async () => (await roster(request, agent)).harness?.skills, SAVED).toEqual([`${ready}.md`])

      // 다시 열면 붙은 편은 이미 붙었다고 막힌다
      await card.getByRole('button', { name: 'Add skill' }).click()
      await picker.getByLabel('Search skills').fill(ready)
      await expect(picker.getByTestId(`pick-skill-${ready}`)).toBeDisabled()
      await picker.getByRole('button', { name: 'Close' }).click()

      // 저장소 — 붙인 에이전트가 얼굴로 선다. 지우기는 몇 에이전트가 잃는지 먼저 말하고, 물리면 붙은 채 남는다
      await openSkills(page)
      const tab = page.getByTestId('skills-tab')
      await tab.getByLabel('Search skills').fill(ready)
      await tab.getByTestId(`skill-row-${ready}`).click()
      const detail = tab.getByTestId('skill-detail')
      await expect(detail).toHaveAttribute('data-skill', ready)
      const holder = detail.getByTestId('library-agents').locator(`[data-agent-id="${agent}"]`)
      await expect(holder).toContainText(agentName)
      const ask = await askDelete(page, detail, 'Attach me')
      await expect(ask).toContainText('One agent loses this skill.')
      await ask.getByRole('button', { name: 'Cancel', exact: true }).click()
      await expect(holder).toBeVisible()
      expect((await roster(request, agent)).harness?.skills).toEqual([`${ready}.md`])

      // 떼기 — 로스터에서 빠지고 저장소의 붙인 곳도 빈다. Studio 에서 레일로 돌아온 Agent Hub 는 홈이라(D746) 그 에이전트를 다시 연다
      await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
      await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
      await page.locator('.agent-card').filter({ hasText: agentName }).first().getByRole('button', { name: new RegExp(agentName) }).first().click()
      await card.getByRole('button', { name: 'Detach Attach me' }).click()
      await expect(card.getByTestId('attached-skill')).toHaveCount(0)
      await expect.poll(async () => (await roster(request, agent)).harness?.skills, SAVED).toBeUndefined()
      await openSkills(page)
      await expect(detail).toHaveAttribute('data-skill', ready)
      await expect(detail.getByTestId('library-agents').locator('[data-equipment]')).toHaveCount(0)   // 붙인 곳이 없어지면 얼굴도 없다
    } finally {
      await removeAgent(request, agent)
      await removeSkill(request, ready)
      await removeSkill(request, draft)
    }
  })

  test('deleting a skill takes it off the agents that carry it, and a team that carries it keeps it', async ({ page, request }) => {
    const [solo, shared] = [`e2e_solo_${uid()}`, `e2e_shared_${uid()}`]
    const agent = `e2e-loses-agent-${uid()}`
    const agentName = `E2E Loses Agent ${agent.slice(-6)}`
    const id = 'e2e_skill_team_' + uid()
    await makeSkill(request, readyFields(solo, 'Solo habit'))
    await makeSkill(request, readyFields(shared, 'Shared habit'))
    await makeAgent(request, agent, agentName, { skills: [`${solo}.md`, `${shared}.md`] })
    const team = {
      meta: { id, name: `Skill team ${id}`, version: 1, status: 'draft' },
      graph: { nodes: [{ id: 'a', agent_ref: agent, role_prompt: 'check', role: { title: 'Checker' }, skills: [`${shared}.md`] }], edges: [], parallel_groups: [], final_output: 'a' },
      policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
    }
    const mk = await request.post(`${API}/api/structures`, { data: team })
    expect(mk.ok(), await mk.text()).toBeTruthy()
    try {
      await page.goto('/')
      await openSkills(page)
      const tab = page.getByTestId('skills-tab')
      const detail = tab.getByTestId('skill-detail')
      // 팀이 쓰는 편 — 팀 문서를 고치는 일이라 묻지도 않고 어디서 떼는지 말한다. 에이전트에게서도 떼지 않는다
      await tab.getByTestId(`skill-row-${shared}`).click()
      await expect(detail).toHaveAttribute('data-skill', shared)
      await expect(detail.getByTestId('library-agents').locator(`[data-team-id="${id}"]`)).toContainText(`Skill team ${id}`)
      await detail.getByRole('button', { name: 'More actions for this skill' }).click()
      await page.getByTestId('skill-delete').click()
      await expect(detail.getByRole('alert')).toContainText(`Remove it from Skill team ${id} first`)
      await expect(page.getByTestId('ask-box')).toHaveCount(0)
      expect((await request.get(`${API}/api/skills/${shared}`)).status()).toBe(200)
      expect((await roster(request, agent)).harness?.skills).toEqual([`${solo}.md`, `${shared}.md`])

      // 에이전트에만 붙은 편 — 한 번 묻고, 그 에이전트에게서 떼며 지운다
      await tab.getByTestId(`skill-row-${solo}`).click()
      await expect(detail).toHaveAttribute('data-skill', solo)
      const ask = await askDelete(page, detail, 'Solo habit')
      await expect(ask).toContainText('One agent loses this skill.')
      await ask.getByRole('button', { name: 'Delete', exact: true }).click()
      await expect(tab.getByTestId(`skill-row-${solo}`)).toHaveCount(0)
      expect((await request.get(`${API}/api/skills/${solo}`)).status()).toBe(404)
      expect((await roster(request, agent)).harness?.skills).toEqual([`${shared}.md`])
    } finally {
      await removeTeam(request, id)
      await removeAgent(request, agent)
      await removeSkill(request, solo)
      await removeSkill(request, shared)
    }
  })

  test('a node in Build attaches its own skill and shows the ones its agent carries', async ({ page, request }) => {
    const nodeSkill = `e2e_node_${uid()}`
    const agentSkill = `e2e_agentside_${uid()}`
    const agent = `e2e-node-agent-${uid()}`
    const agentName = `E2E Node Agent ${agent.slice(-6)}`
    const id = 'e2e_skills_' + uid()
    await makeSkill(request, readyFields(nodeSkill, 'Node procedure'))
    await makeSkill(request, readyFields(agentSkill, 'Agent habit'))
    await makeAgent(request, agent, agentName, { skills: [`${agentSkill}.md`] })
    const team = {
      meta: { id, name: `Skills e2e ${id}`, version: 1, status: 'draft' },
      graph: { nodes: [{ id: 'a', agent_ref: agent, role_prompt: 'check', role: { title: 'Checker' } }], edges: [], parallel_groups: [], final_output: 'a' },
      policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
    }
    const mk = await request.post(`${API}/api/structures`, { data: team })
    expect(mk.ok(), await mk.text()).toBeTruthy()
    try {
      await page.goto('/')
      await openAgentTeams(page)
      await openStudioTeam(page, { label: `Skills e2e ${id}` })
      const tile = page.locator('.react-flow__node').filter({ hasText: 'Checker' }).first()
      await expect(tile).toBeVisible({ timeout: 10000 })
      await tile.click()
      const inspector = page.locator(INSPECTOR)
      const seat = inspector.getByTestId('node-skills')
      await expect(seat.getByRole('button', { name: 'Add skill' })).toBeVisible()
      await expect(seat.getByTestId('attached-skill')).toHaveCount(0)              // 빈 자리 글(None attached)은 그리지 않는다(D749)
      await expect(inspector.getByTestId('node-agent-skills')).toContainText(`From ${agentName}: Agent habit`)

      await seat.getByRole('button', { name: 'Add skill' }).click()
      const picker = page.getByTestId('skill-picker')
      await picker.getByLabel('Search skills').fill(nodeSkill)
      await picker.getByTestId(`pick-skill-${nodeSkill}`).click()
      await expect(seat.locator(`[data-testid="attached-skill"][data-file="${nodeSkill}.md"]`)).toContainText('Node procedure')
      await page.getByRole('button', { name: 'Save', exact: true }).click()
      await expect.poll(async () => (await (await request.get(`${API}/api/structures/${id}`)).json()).graph.nodes[0].skills, SAVED)
        .toEqual([`${nodeSkill}.md`])

      await seat.getByRole('button', { name: 'Detach Node procedure' }).click()
      await expect(seat.getByTestId('attached-skill')).toHaveCount(0)
      await page.getByRole('button', { name: 'Save', exact: true }).click()
      await expect.poll(async () => (await (await request.get(`${API}/api/structures/${id}`)).json()).graph.nodes[0].skills, SAVED)
        .toBeUndefined()
    } finally {
      await removeTeam(request, id)
      await removeAgent(request, agent)
      await removeSkill(request, nodeSkill)
      await removeSkill(request, agentSkill)
    }
  })
})
