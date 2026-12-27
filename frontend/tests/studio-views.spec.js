// Studio 의 다섯 보기(D769) - 머리는 `Studio` · `[Workflows | Agents | Tools | Skills | Apps]` · Close 한 줄이다. Workflows 는 고정 흐름 팀의 목록(팀 · 숨은 그룹은 빠진다, D698 D16)과
// 캔버스, Skills 는 보기 셋(Skills · Evals · Bundles)과 그 아래 목록 · 캔버스의 편집기다. 이 파일은 틀과 Workflows · Skills 를 재고, Agents 는 studio-agents.spec.js, Tools 와 Apps 는
// studio-library.spec.js 가 잰다. 팀 목록은 스텁이다(agentHubFixtures.js) - 저장하는 것은 없다.
import { test, expect } from './nablaTest.js'
import { openStudio as pressStudio } from './agentHub.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { ROSTER, STATUSES, TEAMS, stubTeams } from './agentHubFixtures.js'
import { UNTITLED_TEAM, teamName } from './studio.js'

const studio = (page) => page.getByTestId('builder-studio')
const workflows = (page) => studio(page).getByTestId('workflow-list')
const DYNAMIC = { ...TEAMS[0], meta: { ...TEAMS[0].meta, id: 'dynamic-team', name: 'Dynamic team' }, policy: { orchestration: { mode: 'dynamic' } } }
const HIDDEN = { ...TEAMS[1], meta: { ...TEAMS[1].meta, id: 'internal-helper', name: 'Internal helper', group: 'Internal' } }

async function openStudio(page, list = [...TEAMS, DYNAMIC, HIDDEN]) {
  await page.setViewportSize({ width: 1400, height: 900 })
  await stubAgentsTab(page, { roster: ROSTER, statuses: STATUSES })
  await stubTeams(page, list)
  await openAgents(page)
  await pressStudio(page)
  await expect(studio(page)).toHaveAttribute('data-mode', 'workflows')
}

test('Studio opens on Workflows: fixed-flow teams only, no workflow open, and one Close back to Agent Hub', async ({ page }) => {
  await openStudio(page)
  const header = studio(page).locator('.pane-header').first()
  await expect(header.getByRole('heading', { name: 'Studio', exact: true })).toBeVisible()
  await expect(header.getByRole('radiogroup', { name: 'Studio views' }).getByRole('radio')).toHaveText(['Workflows', 'Agents', 'Tools', 'Skills', 'Apps'])
  expect(Math.round((await header.boundingBox()).height)).toBe(52)
  await expect(studio(page).getByRole('heading', { name: 'Workflows', exact: true })).toBeVisible()
  await expect(workflows(page).getByTestId('workflow-row')).toHaveCount(TEAMS.length)          // 팀(dynamic)과 숨은 그룹은 없다
  await expect(workflows(page).getByTestId('workflow-row-dynamic-team')).toHaveCount(0)
  await expect(workflows(page).getByTestId('workflow-row-internal-helper')).toHaveCount(0)
  await expect(studio(page).getByTestId('workflows-empty')).toContainText('No workflow open')
  await studio(page).getByTestId('studio-close').click()
  await expect(studio(page)).toHaveCount(0)
  await expect(page.getByTestId('agent-hub')).toBeVisible()                    // Close 는 Agent Hub 로 돌아간다
})

test('with no teams Workflows says so and New workflow opens a blank canvas without a name', async ({ page }) => {
  await openStudio(page, [])
  await expect(studio(page).getByTestId('workflows-empty')).toContainText('No workflows yet')
  await studio(page).getByTestId('workflows-empty').getByRole('button', { name: 'New workflow', exact: true }).click()
  await expect(teamName(page)).toHaveText(UNTITLED_TEAM)
  await expect(page.getByTestId('ask-box')).toHaveCount(0)
})

test('a workflow row opens the same menu from right-click, Shift+F10 and its more button, and Esc gives the focus back', async ({ page }) => {
  await openStudio(page)
  const row = workflows(page).getByTestId(`workflow-row-${TEAMS[0].meta.id}`)
  const menu = page.getByTestId('context-menu')
  const items = ['Open', 'Duplicate', 'Rename…', 'Export', 'Delete workflow']
  await row.click({ button: 'right' })
  await expect(menu.getByRole('menuitem')).toHaveText(items)
  await expect(menu.getByRole('menuitem', { name: 'Open', exact: true })).toBeFocused()    // 첫 켜진 줄이 포커스를 받는다
  await page.keyboard.press('ArrowUp')
  await expect(menu.getByRole('menuitem', { name: 'Delete workflow', exact: true })).toBeFocused()   // 끝에서 돈다
  await page.keyboard.press('Escape')
  await expect(menu).toHaveCount(0)
  await expect(row).toBeFocused()
  await row.focus()
  await page.keyboard.press('Shift+F10')
  await expect(menu.getByRole('menuitem')).toHaveText(items)
  await page.keyboard.press('Escape')
  await expect(menu).toHaveCount(0)
  // 메뉴는 창 안에 선다 - 아래가 모자라면 위로 뒤집는다
  await row.click({ button: 'right', position: { x: 20, y: 10 } })
  const box = await menu.boundingBox()
  const viewport = page.viewportSize()
  expect(box.x).toBeGreaterThanOrEqual(8)
  expect(box.y + box.height).toBeLessThanOrEqual(viewport.height - 8 + 1)
  await page.keyboard.press('Escape')
})

test('Skills shows its three views with counts, and switching views keeps the open canvas', async ({ page }) => {
  // 수는 보기의 툴팁이 말한다(D769) - 하나도 없는 보기에는 붙지 않는다
  const skill = (name, title) => ({ file: `${name}.md`, name, title, description: 'Fixture', tags: [], draft: false, reasons: [], visibility: 'public', used_by: { agents: [], teams: [] } })
  const skills = [skill('alpha', 'Alpha'), skill('beta', 'Beta')]
  await page.route((url) => url.pathname === '/api/skills', (route) => (route.request().method() === 'GET' ? route.fulfill({ json: { skills, tags: [] } }) : route.continue()))
  await page.route((url) => /^\/api\/skills\/(alpha|beta)$/.test(url.pathname), (route) => route.fulfill({ json: { ...skills.find((one) => route.request().url().endsWith(one.name)), content: '', parts: {} } }))
  await page.route((url) => url.pathname === '/api/evals', (route) => (route.request().method() === 'GET' ? route.fulfill({ json: { evals: [] } }) : route.continue()))
  await page.route((url) => url.pathname === '/api/repository-bundles', (route) => (route.request().method() === 'GET' ? route.fulfill({ json: { bundles: [] } }) : route.continue()))
  await openStudio(page)
  await studio(page).getByTestId('workflow-new').click()
  await expect(teamName(page)).toHaveText(UNTITLED_TEAM)
  await studio(page).getByTestId('studio-view-skills').click()
  await expect(studio(page)).toHaveAttribute('data-mode', 'skills')
  const view = studio(page).getByTestId('repository-tab')
  await expect(view).toBeVisible()
  await expect(view.getByRole('radiogroup', { name: 'Show', exact: true }).getByRole('radio')).toHaveText(['Skills', 'Evals', 'Bundles'])
  for (const id of ['skills', 'evals', 'bundles']) await expect(view.getByTestId(`repository-view-${id}`)).toBeVisible()
  await expect(view.getByTestId('repository-view-skills')).toHaveAttribute('aria-checked', 'true')
  await expect(view.getByTestId('repository-view-skills')).toHaveAttribute('title', '2 skills')
  await expect(view.getByTestId('repository-view-evals')).not.toHaveAttribute('title')
  await view.getByTestId('repository-view-evals').click()
  await expect(view.getByTestId('repository-view-evals')).toHaveAttribute('aria-checked', 'true')
  await expect(view.getByTestId('repository-view-skills')).toHaveAttribute('aria-checked', 'false')
  await expect(view.getByTestId('evals-tab')).toBeVisible()
  await studio(page).getByTestId('studio-view-workflows').click()
  await expect(teamName(page)).toHaveText(UNTITLED_TEAM)
  await expect(page.getByTestId('ask-box')).toHaveCount(0)
})

test('Skills from the command palette opens Studio on the Skills view', async ({ page }) => {
  await stubAgentsTab(page, { roster: ROSTER, statuses: STATUSES })
  await openAgents(page)
  await page.keyboard.press('Control+k')
  await page.getByTestId('palette-input').fill('Skills')
  await page.locator('[data-testid="palette-item"][data-item-id="tab:skills"]').click()
  await expect(studio(page)).toHaveAttribute('data-mode', 'skills')
  await expect(studio(page).getByTestId('repository-tab')).toBeVisible()
})

// ── 떠남 확인과 좁은 창(PR #716 교차 리뷰) ── 미저장 작업은 어느 보기에 있든 Studio 를 닫기 전에 묻고, 묻는 창은 숨은 보기에 갇히지 않는다
async function pickInPalette(page, query, id) {
  await page.keyboard.press('Control+k')
  await page.getByTestId('palette-input').fill(query)
  await page.locator(`[data-testid="palette-item"][data-item-id="${id}"]`).click()
}

test('a dirty new skill asks Discard unsaved changes? before Studio closes, and Cancel keeps the draft', async ({ page }) => {
  await openStudio(page)
  await studio(page).getByTestId('studio-view-skills').click()
  const view = studio(page).getByTestId('repository-tab')
  await view.getByTestId('repository-new').click()
  const title = view.getByTestId('skill-editor').getByLabel('Title', { exact: true })
  await title.fill('Draft that must not vanish')
  await studio(page).getByTestId('studio-close').click()
  const ask = page.getByTestId('ask-box')
  await expect(ask).toContainText('Discard unsaved changes?')
  await ask.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(ask).toHaveCount(0)
  await expect(title).toHaveValue('Draft that must not vanish')
  await studio(page).getByTestId('studio-close').click()
  await page.getByTestId('ask-box').getByRole('button', { name: 'Discard', exact: true }).click()
  await expect(studio(page)).toHaveCount(0)
})

test('a dirty workflow asks in a visible, clickable dialog when Studio closes from the Skills view', async ({ page }) => {
  await openStudio(page)
  await studio(page).getByTestId('workflow-new').click()
  await studio(page).getByTestId('empty-canvas').getByRole('button', { name: 'Add node', exact: true }).click()
  await page.getByRole('dialog', { name: 'Add node' }).locator('[data-agent-id="claude-code"]').click()
  await expect(studio(page).locator('.react-flow__node')).toHaveCount(1)
  await studio(page).getByTestId('studio-view-skills').click()
  await expect(studio(page)).toHaveAttribute('data-mode', 'skills')
  // 숨은 캔버스의 Done 도 같은 표지라 보이는 것(Skills 보기의 머리 Close)을 누른다
  await studio(page).getByTestId('studio-close').filter({ visible: true }).click()
  const ask = page.getByTestId('ask-box')
  const cancel = ask.getByRole('button', { name: 'Cancel', exact: true })
  await expect(cancel).toBeVisible()                                                     // 숨은 Workflows 안이 아니라 드러난 보기 위에 선다
  await expect(studio(page)).toHaveAttribute('data-mode', 'workflows')
  await cancel.click()
  await expect(ask).toHaveCount(0)
  await expect(studio(page).locator('.react-flow__node')).toHaveCount(1)
  await studio(page).getByTestId('studio-close').click()
  await page.getByTestId('ask-box').getByRole('button', { name: 'Discard', exact: true }).click()
  await expect(studio(page)).toHaveCount(0)
})

test('a filled Advanced agent setup form lives in Agent Hub and asks before Agent Hub moves away; New agent never opens Studio', async ({ page }) => {
  // D699 4 - 만들기 폼은 Studio 의 셋째 자리가 아니라 Agent Hub 의 보기다. 적은 칸이 있으면 그 보기를 떠나기 전(Back, D708)에 묻는다
  await stubAgentsTab(page, { roster: ROSTER, statuses: STATUSES })
  await openAgents(page)
  await page.getByTestId('agents-more').click()
  await page.getByRole('menuitem', { name: 'Advanced agent setup…', exact: true }).click()
  const surface = page.getByTestId('agent-hub-advanced-setup').getByTestId('create-agent')
  await surface.getByTestId('create-way-endpoint').click()
  await surface.getByTestId('ep-label').fill('My gateway')
  await page.getByTestId('agent-hub-advanced-back').click()
  const ask = page.getByTestId('ask-box')
  await expect(ask).toContainText('You have unsaved changes.')
  await ask.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(surface.getByTestId('ep-label')).toHaveValue('My gateway')
  await expect(studio(page)).toHaveCount(0)
  await pickInPalette(page, 'New agent', 'action:new-agent')
  await expect(studio(page)).toHaveCount(0)                                    // ⌘K 의 New agent 는 Studio 를 열지 않는다
})

test('on a narrow window an empty Skills library still offers New skill from the sidebar', async ({ page }) => {
  await page.setViewportSize({ width: 800, height: 900 })
  await stubAgentsTab(page, { roster: ROSTER, statuses: STATUSES })
  await page.route((url) => url.pathname === '/api/skills', (route) => (route.request().method() === 'GET'
    ? route.fulfill({ json: { skills: [], tags: [] } }) : route.continue()))
  await page.route((url) => url.pathname === '/api/platform-agents', (route) => route.fulfill({ json: { agents: [] } }))
  await openAgents(page)
  await pickInPalette(page, 'Skills', 'tab:skills')
  const view = studio(page).getByTestId('repository-tab')
  // 좁은 창의 목록 칸에는 사이드바 머리의 `+` 와 빈 안내의 단추가 함께 보인다(D769 - 안내가 숨은 캔버스 칸에만 있으면 목록이 까닭 없이 비어 보인다). 둘 다 같은 편집기를 연다
  const start = view.getByTestId('skills-empty').filter({ visible: true })
  await expect(start).toHaveCount(1)
  await expect(start).toContainText('No skills yet')
  await expect(view.getByRole('button', { name: 'New skill', exact: true }).filter({ visible: true })).toHaveCount(2)
  await view.getByTestId('repository-new').click()
  const editor = view.getByTestId('skill-editor')
  await expect(editor).toBeVisible()
  await editor.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(editor).toHaveCount(0)
  await start.getByRole('button', { name: 'New skill', exact: true }).click()
  await expect(editor).toBeVisible()
})

test('a row menu closes when Ctrl+, opens Settings', async ({ page }) => {
  await openStudio(page)
  await workflows(page).getByTestId(`workflow-row-${TEAMS[0].meta.id}`).click({ button: 'right' })
  await expect(page.getByTestId('context-menu')).toBeVisible()
  await page.keyboard.press('Control+,')
  await expect(page.getByTestId('settings')).toBeVisible()
  await expect(page.getByTestId('context-menu')).toHaveCount(0)
})

test('Workflows does not say there are none while the list is still loading', async ({ page }) => {
  let release
  const held = new Promise((resolve) => { release = resolve })
  await stubAgentsTab(page, { roster: ROSTER, statuses: STATUSES })
  await page.route((url) => url.pathname === '/api/structures', async (route) => {
    if (route.request().method() !== 'GET') return route.continue()
    await held
    return route.fulfill({ json: TEAMS })
  })
  await openAgents(page)
  await pressStudio(page)
  await expect(studio(page).getByTestId('workflows-loading')).toBeVisible()
  await expect(studio(page).getByTestId('workflows-empty')).toHaveCount(0)
  release()
  await expect(studio(page).getByTestId('workflows-empty')).toContainText('No workflow open')
})

test('a workflow list that does not load stops loading next to its error too', async ({ page }) => {
  await stubAgentsTab(page, { roster: ROSTER, statuses: STATUSES })
  await page.route((url) => url.pathname === '/api/structures', (route) => (route.request().method() === 'GET'
    ? route.fulfill({ status: 500, json: { detail: 'boom' } }) : route.continue()))
  await openAgents(page)
  await pressStudio(page)
  await expect(workflows(page).locator('.notice-title')).toHaveText("Couldn't load the workflows")
  await expect(studio(page).getByTestId('workflows-loading')).toHaveCount(0)
})

test('on a narrow 800px window Back to workflows then Skills then Close still shows a clickable discard dialog', async ({ page }) => {
  await openStudio(page)
  await page.setViewportSize({ width: 800, height: 900 })
  await studio(page).getByTestId('workflow-new').click()
  await studio(page).getByTestId('empty-canvas').getByRole('button', { name: 'Add node', exact: true }).click()
  await page.getByRole('dialog', { name: 'Add node' }).locator('[data-agent-id="claude-code"]').click()
  await expect(studio(page).locator('.react-flow__node')).toHaveCount(1)
  await studio(page).getByRole('button', { name: 'Back to workflows', exact: true }).click()
  await studio(page).getByTestId('studio-view-skills').click()
  await studio(page).getByTestId('studio-close').filter({ visible: true }).click()
  const ask = page.getByTestId('ask-box')
  const cancel = ask.getByRole('button', { name: 'Cancel', exact: true })
  await expect(cancel).toBeVisible()
  await cancel.click()
  await expect(ask).toHaveCount(0)
  await expect(studio(page).locator('.react-flow__node')).toHaveCount(1)
})

test('the Skills sidebar + button asks before discarding unsaved edits in the open skill editor', async ({ page }) => {
  await openStudio(page)
  await studio(page).getByTestId('studio-view-skills').click()
  const view = studio(page).getByTestId('repository-tab')
  await view.getByTestId('repository-new').click()
  const title = view.getByTestId('skill-editor').getByLabel('Title', { exact: true })
  await title.fill('Edited skill title')
  await view.getByTestId('repository-new').click()
  const ask = page.getByTestId('ask-box')
  await expect(ask).toContainText('Discard unsaved changes?')
  await ask.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(title).toHaveValue('Edited skill title')
  await view.getByTestId('repository-new').click()
  await page.getByTestId('ask-box').getByRole('button', { name: 'Discard', exact: true }).click()
  await expect(view.getByTestId('skill-editor').getByLabel('Title', { exact: true })).toHaveValue('')
})

test('pressing bare Control does not close a row context menu or drop its focus', async ({ page }) => {
  await openStudio(page)
  await workflows(page).getByTestId(`workflow-row-${TEAMS[0].meta.id}`).click({ button: 'right' })
  const menu = page.getByTestId('context-menu')
  const first = menu.getByRole('menuitem', { name: 'Open', exact: true })
  await expect(first).toBeFocused()
  await page.keyboard.press('Control')
  await expect(menu).toBeVisible()
  await expect(first).toBeFocused()
  await page.keyboard.press('Escape')
})

test('switching Skills to Workflows and back preserves unsaved edits in an existing eval editor even if detail fetch returns 503', async ({ page }) => {
  const evalRow = {
    id: 'code-review-eval', display_name: 'Code review eval', description: 'Original description',
    kind: 'rubric', applies_to: 'node_output', visibility: 'public', tags: [], draft: false, reasons: [],
    base_version: 'v1', criteria: [{ id: 'c1', description: 'Accurate findings', scale: { min: 1, max: 5 } }],
  }
  let failDetail = false
  await page.route((url) => url.pathname === '/api/evals', (route) => (route.request().method() === 'GET'
    ? route.fulfill({ json: { evals: [evalRow] } }) : route.continue()))
  await page.route((url) => url.pathname === '/api/evals/code-review-eval', (route) => {
    if (route.request().method() !== 'GET') return route.continue()
    if (failDetail) return route.fulfill({ status: 503, json: { detail: 'temporary outage' } })
    return route.fulfill({ json: evalRow })
  })
  await openStudio(page)
  await studio(page).getByTestId('studio-view-skills').click()
  const view = studio(page).getByTestId('repository-tab')
  await view.getByTestId('repository-view-evals').click()
  await view.getByTestId('eval-row-code-review-eval').click()
  await view.getByRole('button', { name: 'Edit', exact: true }).click()
  const desc = view.getByLabel('Eval description', { exact: true })
  await expect(desc).toHaveValue('Original description')
  await desc.fill('Edited eval description')
  failDetail = true
  await studio(page).getByTestId('studio-view-workflows').click()
  await studio(page).getByTestId('studio-view-skills').click()
  await expect(view.getByLabel('Eval description', { exact: true })).toHaveValue('Edited eval description')
  await studio(page).getByTestId('studio-close').click()
  await expect(page.getByTestId('ask-box')).toContainText('Discard unsaved changes?')
  await page.getByTestId('ask-box').getByRole('button', { name: 'Cancel', exact: true }).click()
})

test('a draft bundle says Draft and what is missing in plain words, never the server path or its reason code', async ({ page }) => {
  const reason = 'skills/unit_check.md: finish this skill (no_head)'
  const pack = {
    id: 'draft-pack', display_name: 'Draft pack', draft: true, reasons: [reason],
    base_version: 'v1', installation_version: 'i1', mcp_hash: '',
    manifest: { schema_version: 1, name: 'draft-pack', displayName: 'Draft pack', version: '1.0.0', revision: 1, description: 'Initial pack', skills: [], evals: [], mcpServers: {}, config: {}, visibility: 'public' },
    members: {},
  }
  await page.route((url) => url.pathname === '/api/repository-bundles', (route) => route.fulfill({ json: { bundles: [pack] } }))
  await page.route((url) => url.pathname === '/api/repository-bundles/draft-pack', (route) => route.fulfill({ json: pack }))
  await openStudio(page)
  await studio(page).getByTestId('studio-view-skills').click()
  const view = studio(page).getByTestId('repository-tab')
  await view.getByTestId('repository-view-bundles').click()
  await view.getByTestId('repository-row-bundle-draft-pack').click()
  // 상태 줄이 초안이라는 것과 고칠 것 하나를 바로 말한다(D769 - 접힌 칸을 열지 않는다)
  const detail = view.locator('[data-testid="bundle-detail"][data-bundle="draft-pack"]')
  await expect(detail.getByTestId('bundle-draft')).toHaveText('Draft')
  await expect(detail.getByText('Finish unit_check', { exact: true })).toBeVisible()
  for (const raw of [reason, 'skills/unit_check.md', 'no_head']) await expect(detail.getByText(raw)).toHaveCount(0)
  await expect(view.getByTestId('repository-row-bundle-draft-pack')).toContainText('Draft')
})

test('returning to an open bundle editor keeps its opened base_version and revision instead of overwriting a newer server version', async ({ page }) => {
  const v1 = {
    id: 'release-pack', display_name: 'Release pack', draft: false, reasons: [],
    base_version: 'v1', installation_version: 'i1', mcp_hash: '',
    manifest: { schema_version: 1, name: 'release-pack', displayName: 'Release pack', version: '1.0.0', revision: 1, description: 'v1 desc', skills: ['./skills/notes.md'], evals: [], mcpServers: {}, config: {}, visibility: 'public' },
    members: { 'skills/notes.md': '---\nname: notes\n---\n# Skill: Notes\n' },
  }
  const v2 = {
    ...v1, display_name: 'Release pack v2', base_version: 'v2',
    manifest: { ...v1.manifest, displayName: 'Release pack v2', revision: 2, description: 'v2 desc' },
  }
  let serverDoc = v1
  let savedPayload = null
  await page.route((url) => url.pathname === '/api/repository-bundles', (route) => (route.request().method() === 'GET'
    ? route.fulfill({ json: { bundles: [serverDoc] } }) : route.continue()))
  await page.route((url) => url.pathname === '/api/repository-bundles/preview', (route) => route.fulfill({ json: { ...serverDoc, mcp_hash: '' } }))
  await page.route((url) => url.pathname === '/api/repository-bundles/release-pack', async (route) => {
    if (route.request().method() === 'GET') return route.fulfill({ json: serverDoc })
    if (route.request().method() === 'PUT') {
      savedPayload = JSON.parse(route.request().postData() || '{}')
      return route.fulfill({ status: 409, json: { detail: 'version conflict' } })
    }
    return route.continue()
  })
  await openStudio(page)
  await studio(page).getByTestId('studio-view-skills').click()
  const view = studio(page).getByTestId('repository-tab')
  await view.getByTestId('repository-view-bundles').click()
  await view.getByTestId('repository-row-bundle-release-pack').click()
  await view.getByRole('button', { name: 'Edit', exact: true }).click()
  serverDoc = v2
  await studio(page).getByTestId('studio-view-workflows').click()
  await studio(page).getByTestId('studio-view-skills').click()
  await view.getByRole('button', { name: 'Save', exact: true }).click()
  await expect.poll(() => savedPayload).not.toBeNull()
  expect(savedPayload.base_version).toBe('v1')
  expect(savedPayload.manifest.revision).toBe(1)
})

test('a bundle editor opened from a Skills folder keeps its edits across Workflows switches even if detail returns 503', async ({ page }) => {
  const pack = {
    id: 'folder-pack', display_name: 'Folder pack', draft: false, reasons: [],
    base_version: 'v1', installation_version: 'i1', mcp_hash: '',
    manifest: { schema_version: 1, name: 'folder-pack', displayName: 'Folder pack', version: '1.0.0', revision: 1, description: 'Initial pack', skills: ['skills/a.md'], evals: [], mcpServers: {}, config: {}, visibility: 'public' },
    members: { 'skills/a.md': '# A' },
  }
  let failDetail = false
  await page.route((url) => url.pathname === '/api/repository-bundles', (route) => (route.request().method() === 'GET'
    ? route.fulfill({ json: { bundles: [pack] } }) : route.continue()))
  await page.route((url) => url.pathname === '/api/repository-bundles/folder-pack', (route) => {
    if (route.request().method() !== 'GET') return route.continue()
    if (failDetail) return route.fulfill({ status: 503, json: { detail: 'temporary outage' } })
    return route.fulfill({ json: pack })
  })
  await openStudio(page)
  await studio(page).getByTestId('studio-view-skills').click()
  const view = studio(page).getByTestId('repository-tab')
  await view.getByTestId('bundle-folder-folder-pack-name').click()
  await view.getByRole('button', { name: 'Edit', exact: true }).click()
  const desc = view.getByLabel('Description', { exact: true })
  await expect(desc).toHaveValue('Initial pack')
  await desc.fill('Unsaved folder pack edit')
  failDetail = true
  await studio(page).getByTestId('studio-view-workflows').click()
  await studio(page).getByTestId('studio-view-skills').click()
  await expect(view.getByLabel('Description', { exact: true })).toHaveValue('Unsaved folder pack edit')
})

test('on a narrow 800px window Back to workflows keeps a visible Close button in Studio header', async ({ page }) => {
  await openStudio(page)
  await page.setViewportSize({ width: 800, height: 900 })
  await studio(page).getByTestId('workflow-new').click()
  await studio(page).getByRole('button', { name: 'Back to workflows', exact: true }).click()
  const close = studio(page).getByTestId('studio-close').filter({ visible: true })
  await expect(close).toHaveCount(1)
  await close.click()
  await expect(studio(page)).toHaveCount(0)
})
