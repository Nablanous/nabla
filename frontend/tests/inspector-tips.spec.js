// 인스펙터의 설명(ⓘ)과 사람 말(UI3 · ux07) - 문안은 lib/inspectorTips.js 한 표에서 오고, 노드 id 는 Advanced › Node ID 에서만 고치며, 출력 칸과 조건은 줄 편집기로 짓는다.
// 노드 · 엣지 · 팀 설정 · Run 창을 API 로 심은 팀에서 열어 잰다. Run 은 누르지 않는다(과금 0) - 실행 요청이 필요한 시험은 page.route 가 받는다. 심은 팀은 finally 에서 지운다.
import { test, expect } from './nablaTest.js'
import { INSPECTOR } from './selectors.js'
import { removeTeam } from './cleanup.js'
import { openAgentTeams } from './agentHub.js'
import { openStudioTeam, openTeamSettings } from './studio.js'
import { TIPS } from '../src/lib/inspectorTips.js'
import { INSPECTOR_WIDTH_KEY } from '../src/lib/inspectorWidth.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const T = { mode: 'relay', payload: 'full' }
const uid = () => Math.random().toString(36).slice(2, 8)

// writer(산문) -> judge(JSON 판정) 와 되돌림 루프 judge -> writer. 첫 엣지(e0)는 산문 출력에서 나가고 둘째(e1)는 JSON 출력에서 나간다.
const writer = { id: 'writer', agent_ref: 'claude', role_prompt: 'write', role: { title: 'Writer' }, position: { x: 80, y: 120 } }
const judge = { id: 'judge', agent_ref: 'claude', role_prompt: 'judge', role: { title: 'Judge' }, output_contract: 'structured_json',
  output_schema: { verdict: 'pass|fail', issues: 'list' }, position: { x: 400, y: 120 } }
const loopTeam = (id, extra = {}) => ({
  meta: { id, name: `Tips ${id}`, version: 1, status: 'draft' },
  graph: { nodes: [writer, judge], edges: [{ from: 'writer', to: 'judge', transfer: T }, { from: 'judge', to: 'writer', max_iterations: 2, transfer: T }],
    parallel_groups: [], final_output: 'judge' },
  policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
  ...extra,
})

// folder - 주면 Run 시트가 기억하는 작업 폴더를 그 경로로 둔다(주지 않으면 세 키를 모두 비워 시트의 폴더 칩이 결정론적이다)
async function withTeam(page, request, team, fn, { extraTeams = [], folder = '' } = {}) {
  for (const doc of [...extraTeams, team]) expect((await request.post(`${API}/api/structures`, { data: doc })).ok()).toBeTruthy()
  try {
    await page.addInitScript((keep) => {
      try {
        for (const k of ['nabla.workspace', 'nabla.chat.workspace', 'nabla.run.workspace']) localStorage.removeItem(k)
        if (keep) localStorage.setItem('nabla.run.workspace', keep)
      } catch {}
    }, folder)
    await page.goto('/')
    await openAgentTeams(page)
    await openStudioTeam(page, { label: team.meta.name })
    await expect(page.locator('.react-flow__node').first()).toBeVisible({ timeout: 10000 })
    await fn()
  } finally {
    for (const doc of [team, ...extraTeams]) await removeTeam(request, doc.meta.id)
  }
}

const tile = (page, title) => page.locator('.react-flow__node').filter({ hasText: title }).first()
const inspector = (page) => page.locator(INSPECTOR)
// 엣지는 캔버스 위로 크게 도는 경로일 수 있어 좌표 클릭 대신 클릭 이벤트를 직접 보낸다(orchestration-toggles 와 같다)
const pickEdge = (page, i) => page.getByTestId(`rf__edge-e${i}`).dispatchEvent('click')
const openAdvanced = async (page) => {
  const header = inspector(page).getByRole('button', { name: /^Advanced/ })
  if ((await header.getAttribute('aria-expanded')) !== 'true') await header.click()
}
const about = (page, name) => inspector(page).getByRole('button', { name: `About ${name}`, exact: true })
const saveTeam = async (page) => {
  const done = page.waitForResponse((r) => r.url().endsWith('/api/structures') && r.request().method() === 'POST', { timeout: 10000 })
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  expect((await done).ok()).toBeTruthy()
}
const stored = async (request, id) => (await (await request.get(`${API}/api/structures/${id}`)).json())

test.describe('inspector tips and plain words', () => {
  test('info buttons sit next to the agreed fields and open the text from the one table', async ({ page, request }) => {
    const id = 'tips_info_' + uid()
    await withTeam(page, request, loopTeam(id), async () => {
      await tile(page, 'Judge').click()
      const insp = inspector(page)
      // 접힌 Advanced 밖
      for (const name of ['Role file', 'Role']) await expect(about(page, name)).toHaveCount(1)
      // `Talk to this agent` 는 접이식이고 ⓘ 는 그 머리 줄 안에 있되 단추 바깥이다 - ⓘ 를 눌러도 접이식이 열리지 않는다
      const talk = insp.getByRole('button', { name: 'Talk to this agent', exact: true })
      await expect(about(page, 'Talk to this agent')).toHaveCount(1)
      await expect(talk).toHaveAttribute('aria-expanded', 'false')
      await about(page, 'Talk to this agent').click()
      await expect(page.getByTestId('info-tip-card')).toHaveText(TIPS['node.talk'])
      await expect(talk).toHaveAttribute('aria-expanded', 'false')
      await page.keyboard.press('Escape')
      await talk.click()
      await expect(talk).toHaveAttribute('aria-expanded', 'true')
      await expect(insp.getByTestId('node-talk')).toBeVisible()
      await talk.click()
      await expect(insp.getByTestId('node-talk')).toHaveCount(0)
      // Advanced 안 - 묶음 셋이 열린 채 나온다
      await openAdvanced(page)
      for (const name of ['Output format', 'Output fields', 'Field to show as the answer', 'Conversation memory', 'Run mode', 'Session', 'Folder',
        'Permission', 'Network', 'Split work template', 'Reasoning effort']) {
        await expect(about(page, name), name).toHaveCount(1)
      }
      await expect(about(page, 'Node ID')).toHaveCount(0)                    // 라벨이 하는 말이라 ⓘ 를 걷었다(D750)
      // 눌러서 고정하면 표의 글이 그대로 나온다 - 같은 글이 키보드로도 닿는다
      const card = page.getByTestId('info-tip-card')
      await about(page, 'Run mode').click()
      await expect(card).toHaveText(TIPS['node.run_mode'])
      await page.keyboard.press('Escape')
      await expect(card).toHaveCount(0)
      await about(page, 'Permission').focus()
      await expect(card).toHaveText(TIPS['node.permission'])
      await page.keyboard.press('Escape')
      // 라벨 옆에 설명 문단이 늘 서 있지 않다 - 같은 글이 화면에 평문으로 없다
      for (const key of ['node.run_mode', 'node.permission', 'node.network', 'role.file']) await expect(insp.getByText(TIPS[key], { exact: true })).toHaveCount(0)
    })
  })

  test('no path, number or internal word is visible in the inspector of any node kind', async ({ page, request }) => {
    const id = 'tips_kinds_' + uid()
    const inner = loopTeam('tips_inner_' + uid())
    const main = {
      meta: { id, name: `Tips ${id}`, version: 1, status: 'draft' },
      graph: {
        nodes: [
          { ...writer, position: { x: 80, y: 40 } },
          { id: 'vote', kind: 'function', role: { title: 'Tally' }, function: { name: 'vote', field: 'answer' }, position: { x: 400, y: 40 } },
          { id: 'sub', kind: 'org', org_ref: inner.meta.id, position: { x: 80, y: 260 } },
          { id: 'ask', kind: 'human', prompt: 'Approve?', role: { title: 'Approver' }, position: { x: 400, y: 260 } },
        ],
        edges: [{ from: 'writer', to: 'vote', transfer: T }],
        parallel_groups: [], final_output: 'vote',
      },
      policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
    }
    // 눈에 보이는 글에 있으면 안 되는 것 - 경로 · 결정/스프린트 번호 · 환경 변수 꼴 · 구현 낱말
    const BAD = [/registry\//i, /\(?\b[DS]\d{1,3}\b\)?/, /\b[A-Z][A-Z0-9]+_[A-Z0-9_]+\b/, /\bheadless\b/i, /\bpty\b/i, /\bargv\b/i, /\broster\b/i, /\bharness\b/i, /\.json\b/i]
    await withTeam(page, request, main, async () => {
      for (const title of ['Writer', 'Tally', 'Approver']) {
        await tile(page, title).click()
        const insp = inspector(page)
        await expect(insp).toBeVisible()
        const advanced = insp.getByRole('button', { name: /^Advanced/ })
        if (await advanced.count()) await openAdvanced(page)
        const text = await insp.innerText()
        for (const re of BAD) expect(text, `${title}: ${re}`).not.toMatch(re)
      }
    }, { extraTeams: [inner] })
  })

  test('Node ID: blur keeps the draft, Esc cancels, Enter renames and rewires the edges', async ({ page, request }) => {
    const id = 'tips_id_' + uid()
    await withTeam(page, request, loopTeam(id), async () => {
      await tile(page, 'Writer').click()
      const insp = inspector(page)
      await openAdvanced(page)
      const nodeId = insp.getByRole('textbox', { name: 'Node ID', exact: true })
      await expect(nodeId).toHaveValue('writer')
      // 칸 아래 힌트도 오류도 없다 - 쳐 본 뒤에야 서는 글이다
      await expect(insp.getByText('Press Enter to apply, Esc to cancel')).toHaveCount(0)
      await nodeId.fill('author')
      await expect(insp.getByText('Press Enter to apply, Esc to cancel')).toBeVisible()
      // 포커스를 잃어도 이름은 바뀌지 않는다 - 치던 글은 그대로 보인다
      await insp.getByRole('textbox', { name: 'Instructions', exact: true }).click()
      await expect(nodeId).toHaveValue('author')
      await expect(page.locator('.react-flow__node[data-id="writer"]')).toHaveCount(1)
      await expect(page.locator('.react-flow__node[data-id="author"]')).toHaveCount(0)
      // Esc 는 취소한다 - 현재 id 로 돌아가고 아무것도 바뀌지 않는다
      await nodeId.focus()
      await page.keyboard.press('Escape')
      await expect(nodeId).toHaveValue('writer')
      await expect(insp.getByText('Press Enter to apply, Esc to cancel')).toHaveCount(0)
      await expect(page.locator('.react-flow__node[data-id="writer"]')).toHaveCount(1)
      await expect(inspector(page)).toBeVisible()                         // Esc 가 선택까지 풀지 않았다
      // 점과 우물정자는 잘못 친 뒤에만 오류 줄이 서고, Enter 도 이름을 바꾸지 않는다
      await expect(insp.getByRole('alert')).toHaveCount(0)
      await nodeId.fill('a.b')
      await expect(insp.getByRole('alert')).toContainText("cannot contain '.' or '#'")
      await page.keyboard.press('Enter')
      await expect(page.locator('.react-flow__node[data-id="writer"]')).toHaveCount(1)
      // 이미 있는 이름은 오류 줄이 되고 치던 글이 남는다
      await nodeId.fill('judge')
      await page.keyboard.press('Enter')
      await expect(insp.getByRole('alert')).toContainText("A node named 'judge' already exists")
      await expect(nodeId).toHaveValue('judge')
      // Enter 는 이름을 바꾸고 엣지 · 최종 노드를 같이 쓴다
      await nodeId.fill('author')
      await page.keyboard.press('Enter')
      await expect(page.locator('.react-flow__node[data-id="author"]')).toHaveCount(1)
      await expect(page.locator('.react-flow__node[data-id="writer"]')).toHaveCount(0)
      await expect(nodeId).toHaveValue('author')
      await saveTeam(page)
      const saved = (await stored(request, id)).graph
      expect(saved.nodes.map((n) => n.id)).toEqual(['author', 'judge'])
      expect(saved.edges.map((e) => [e.from, e.to])).toEqual([['author', 'judge'], ['judge', 'author']])
    })
  })

  test('Change picks another agent for this node only; Edit agent opens that agent in the Agent Hub', async ({ page, request }) => {
    const id = 'tips_agent_' + uid()
    await withTeam(page, request, loopTeam(id), async () => {
      await tile(page, 'Writer').click()
      const insp = inspector(page)
      const row = insp.getByTestId('node-agent-row')
      await expect(row).toContainText('Claude')
      await expect(row.getByRole('button', { name: 'Change', exact: true })).toBeVisible()
      await expect(row.getByRole('button', { name: 'Edit agent', exact: true })).toBeVisible()
      // 모든 팀에 닿는다는 말은 줄 아래 글이 아니라 Edit agent 의 툴팁이다
      await expect(row.getByRole('button', { name: 'Edit agent', exact: true })).toHaveAttribute('title', 'Changes apply to every team that uses it')
      await expect(insp.getByText('Changes apply to every team that uses it')).toHaveCount(0)
      // Change 는 이 자리의 에이전트만 바꾼다 - 역할 제목 · 지시문은 그대로, 옆 노드는 손대지 않는다
      await row.getByRole('button', { name: 'Change', exact: true }).click()
      await insp.locator('button[data-agent-id="codex"]').click()
      await expect(row).toContainText('Codex')
      await saveTeam(page)
      const nodes = (await stored(request, id)).graph.nodes
      expect(nodes.find((n) => n.id === 'writer')).toMatchObject({ agent_ref: 'codex', role_prompt: 'write', role: { title: 'Writer' } })
      expect(nodes.find((n) => n.id === 'judge').agent_ref).toBe('claude')
      // Edit agent 는 Studio 를 두고 Agent Hub 의 그 에이전트 상세를 연다
      await row.getByRole('button', { name: 'Edit agent', exact: true }).click()
      await expect(page.getByTestId('builder-studio')).toBeHidden()
      await expect(page.getByTestId('agent-detail')).toBeVisible()
      await expect(page.getByRole('heading', { level: 1, name: /Codex/ })).toBeVisible()
    })
  })

  test('the orchestration fields carry info buttons and each label still names exactly one control', async ({ page, request }) => {
    const id = 'tips_orch_' + uid()
    const team = loopTeam(id)
    team.graph.nodes = [
      { ...writer, id: 'manager', role: { title: 'Manager' }, output_contract: 'structured_json', output_schema: { next: 'builder|done' } },
      { ...writer, id: 'builder', role: { title: 'Builder' }, position: { x: 400, y: 40 } },
      { ...writer, id: 'worker', role: { title: 'Worker' }, is_template: true, position: { x: 400, y: 260 } },
    ]
    team.graph.edges = [{ from: 'manager', to: 'builder', condition: "output.next == 'builder'", transfer: T },
      { from: 'manager', to: 'worker', spawn: { from_field: 'subtasks', max_instances: 3 }, transfer: T }]
    team.graph.final_output = 'builder'
    await withTeam(page, request, team, async () => {
      const insp = inspector(page)
      await tile(page, 'Manager').click()
      // 오케스트레이션 칸(감독자 토글 · 에이전트 풀)은 Advanced › Execution 안이다 - 노드를 고를 때마다 패널이 새로 서므로 다시 연다
      await openAdvanced(page)
      // 라벨로 찾으면 스위치 하나다 - ⓘ 의 이름이 그 라벨을 품지 않는다
      await expect(insp.getByLabel('Picks the next worker each round')).toHaveCount(1)
      await about(page, 'Choosing the next worker').click()
      await expect(page.getByTestId('info-tip-card')).toHaveText(TIPS['node.dispatch'])
      await page.keyboard.press('Escape')
      await tile(page, 'Worker').click()
      await openAdvanced(page)
      await expect(insp.getByTestId('agent-pool')).toBeVisible()
      await expect(about(page, 'Agent pool')).toHaveCount(1)
      await expect(insp.getByLabel('Template for split work')).toHaveCount(1)
      await expect(insp.getByLabel('Template for split work')).toBeChecked()
      await expect(about(page, 'Split work template')).toHaveCount(1)
    })
  })

  test('the output fields editor reads and writes the same output_schema and rejects empty or repeated names', async ({ page, request }) => {
    const id = 'tips_fields_' + uid()
    await withTeam(page, request, loopTeam(id), async () => {
      await tile(page, 'Judge').click()
      const insp = inspector(page)
      await openAdvanced(page)
      const rows = insp.getByTestId('output-field-row')
      await expect(rows).toHaveCount(2)
      await expect(rows.nth(0).getByRole('textbox', { name: 'Field name' })).toHaveValue('verdict')
      await expect(rows.nth(0).getByRole('textbox', { name: 'Field description' })).toHaveValue('pass|fail')
      await expect(rows.nth(1).getByRole('textbox', { name: 'Field name' })).toHaveValue('issues')
      // 손으로 치는 JSON 칸이 아니다
      await expect(insp.getByRole('textbox', { name: 'JSON output fields' })).toHaveCount(0)
      // 설명을 고치고 줄을 더한다 - 이름이 비어 있는 동안은 저장 값에 들어가지 않는다
      await rows.nth(1).getByRole('textbox', { name: 'Field description' }).fill('a list of problems')
      await insp.getByRole('button', { name: 'Add field', exact: true }).click()
      await expect(rows).toHaveCount(3)
      await expect(rows.nth(2).getByRole('textbox', { name: 'Field name' })).toBeFocused()
      await expect(rows.nth(2).getByRole('alert')).toHaveText('Name this field')
      await rows.nth(2).getByRole('textbox', { name: 'Field description' }).fill('how sure it is')
      // 겹치는 이름은 그 자리에서 거절한다
      await rows.nth(2).getByRole('textbox', { name: 'Field name' }).fill('verdict')
      await expect(rows.nth(2).getByRole('alert')).toHaveText('Another field already has this name')
      await rows.nth(2).getByRole('textbox', { name: 'Field name' }).fill('confidence')
      await expect(rows.nth(2).getByRole('alert')).toHaveCount(0)
      // 답으로 보일 칸은 이름들 가운데서 고른다
      await insp.getByRole('combobox', { name: 'Field to show as the answer' }).selectOption('verdict')
      await saveTeam(page)
      let node = (await stored(request, id)).graph.nodes.find((n) => n.id === 'judge')
      expect(node.output_schema).toEqual({ verdict: 'pass|fail', issues: 'a list of problems', confidence: 'how sure it is' })
      expect(Object.keys(node.output_schema)).toEqual(['verdict', 'issues', 'confidence'])
      expect(node.display_field).toBe('verdict')
      // 지우면 저장 꼴에서 빠진다
      await rows.nth(1).getByRole('button', { name: 'Remove issues' }).click()
      await expect(rows).toHaveCount(2)
      await saveTeam(page)
      node = (await stored(request, id)).graph.nodes.find((n) => n.id === 'judge')
      expect(node.output_schema).toEqual({ verdict: 'pass|fail', confidence: 'how sure it is' })
    })
  })

  test('the condition editor builds a text condition and a field condition, and reads them back', async ({ page, request }) => {
    const id = 'tips_cond_' + uid()
    await withTeam(page, request, loopTeam(id), async () => {
      const insp = inspector(page)
      // e0: writer -> judge 는 산문 출력에서 나간다 - 고를 수 있는 첫 칸은 Output 하나
      await pickEdge(page, 0)
      await expect(insp.getByTestId('condition-editor')).toBeVisible()
      await expect(insp.getByRole('combobox', { name: 'Condition subject' }).locator('option')).toHaveText(['Output'])
      await insp.getByRole('textbox', { name: 'Condition value' }).fill('LGTM')
      await saveTeam(page)
      expect((await stored(request, id)).graph.edges[0].condition).toBe("text contains 'LGTM'")
      await insp.getByRole('combobox', { name: 'Condition comparison' }).selectOption('not contains')
      await saveTeam(page)
      expect((await stored(request, id)).graph.edges[0].condition).toBe("text not contains 'LGTM'")
      // 다른 엣지를 눌렀다 돌아오면 저장된 식이 줄로 읽힌다
      await pickEdge(page, 1)
      await pickEdge(page, 0)
      await expect(insp.getByRole('combobox', { name: 'Condition comparison' })).toHaveValue('not contains')
      await expect(insp.getByRole('textbox', { name: 'Condition value' })).toHaveValue('LGTM')
      // 값을 비우면 조건이 빠진다(분기는 늘 돈다)
      await insp.getByRole('textbox', { name: 'Condition value' }).fill('')
      await saveTeam(page)
      expect((await stored(request, id)).graph.edges[0].condition).toBeUndefined()

      // e1: judge -> writer 는 JSON 판정에서 나간다 - 첫 칸에 판정 칸들이 서고 값은 pass|fail 에서 고른다
      await pickEdge(page, 1)
      const subject = insp.getByRole('combobox', { name: 'Condition subject' })
      await expect(subject.locator('option')).toHaveText(['Output', 'verdict', 'issues'])
      await subject.selectOption('verdict')
      await insp.getByRole('combobox', { name: 'Condition comparison' }).selectOption('!=')
      await expect(insp.getByRole('combobox', { name: 'Condition value' }).locator('option')).toHaveText(['Choose a value', 'pass', 'fail'])
      await insp.getByRole('combobox', { name: 'Condition value' }).selectOption('pass')
      await saveTeam(page)
      expect((await stored(request, id)).graph.edges[1].condition).toBe("output.verdict != 'pass'")
      await pickEdge(page, 0)
      await pickEdge(page, 1)
      await expect(subject).toHaveValue('verdict')
      await expect(insp.getByRole('combobox', { name: 'Condition comparison' })).toHaveValue('!=')
      await expect(insp.getByRole('combobox', { name: 'Condition value' })).toHaveValue('pass')
    })
  })

  test('an expression the editor cannot build stays editable as an Expression field', async ({ page, request }) => {
    const id = 'tips_expr_' + uid()
    const team = loopTeam(id)
    team.graph.edges[1].condition = 'output.score == 1e3'          // 백엔드는 받지만 줄 편집기가 짓지 못하는 숫자 꼴
    await withTeam(page, request, team, async () => {
      const insp = inspector(page)
      await pickEdge(page, 1)
      const expression = insp.getByRole('textbox', { name: 'Expression' })
      await expect(expression).toHaveValue('output.score == 1e3')
      await expect(insp.getByRole('combobox', { name: 'Condition subject' })).toHaveCount(0)
      await expect(insp.getByTestId('condition-mode')).toBeDisabled()
      // 손으로 고친 식이 그대로 저장된다
      await expression.fill("output.score == 'high'")
      await expect(insp.getByTestId('condition-mode')).toBeEnabled()
      await saveTeam(page)
      expect((await stored(request, id)).graph.edges[1].condition).toBe("output.score == 'high'")
      // 줄 편집기로 돌아가면 같은 식이 줄로 읽힌다
      await insp.getByTestId('condition-mode').click()
      await expect(insp.getByRole('combobox', { name: 'Condition subject' })).toHaveValue('score')
      await expect(insp.getByRole('textbox', { name: 'Condition value' })).toHaveValue('high')
    })
  })

  // 못 짓는 초안 - 두 종류의 따옴표를 다 품은 표지. 예전에는 오류 한 줄만 남기고 조건이 작업본에서 사라졌고 Save · Run 은 그대로 갔다(리뷰 P2)
  test('a condition the builder cannot build leaves the stored condition alone and holds Save and Run until it is fixed', async ({ page, request }) => {
    const id = 'tips_hold_' + uid()
    const team = loopTeam(id)
    team.graph.edges[0].condition = "text contains 'approved'"          // 승인 표지 - 이 엣지의 가드
    const GUARD = "text contains 'approved'"
    const WAIT = 'Fix the condition in the inspector first'
    await withTeam(page, request, team, async () => {
      const insp = inspector(page)
      const value = insp.getByRole('textbox', { name: 'Condition value' })
      const problem = insp.getByTestId('condition-problem')
      const save = page.getByTestId('studio-save')
      const run = page.getByTestId('studio-run')
      await pickEdge(page, 0)
      await expect(value).toHaveValue('approved')
      await expect(run).toBeEnabled()
      // 다른 칸을 먼저 바꿔 작업본이 바뀐 상태로 둔다 - 그래야 Save 가 서서 막힘이 보인다
      await insp.getByRole('textbox', { name: 'Branch label' }).fill('ship')
      await expect(save).toBeEnabled()

      // 표지를 두 종류의 따옴표를 다 품은 글로 바꾼다 - 까닭이 서고 저장 · 실행은 기다린다
      await value.fill('it\'s "approved"')
      // 까닭 한 줄뿐이다 - 저장 · 실행이 기다린다는 말은 아래 두 단추의 툴팁이 한다
      await expect(problem).toHaveText('A value cannot contain both kinds of quote mark')
      await expect(save).toBeDisabled()
      await expect(save).toHaveAttribute('title', WAIT)
      await expect(run).toBeDisabled()
      await expect(run).toHaveAttribute('title', WAIT)
      // Ctrl+S 도 쓰지 않는다 - 서버의 저장본은 가드도 라벨도 그대로다
      await page.keyboard.press('Control+s')
      await expect(page.getByTestId('build-error')).toContainText(WAIT)
      let edge = (await stored(request, id)).graph.edges[0]
      expect(edge.condition).toBe(GUARD)
      expect(edge.label).toBeUndefined()

      // 고치면 풀린다 - 올바른 표지가 작업본의 조건이 된다(저장은 아직 아니다)
      await value.fill('approved by the judge')
      await expect(problem).toHaveCount(0)
      await expect(save).toBeEnabled()
      await expect(run).toBeEnabled()
      expect((await stored(request, id)).graph.edges[0].condition).toBe(GUARD)

      // 다시 틀리게 하고 다른 엣지로 옮기면 초안은 버려지고 막힘이 풀린다 - 작업본의 조건은 마지막으로 지은 것 그대로다
      await value.fill('it\'s "approved"')
      await expect(save).toBeDisabled()
      await pickEdge(page, 1)
      await expect(save).toBeEnabled()
      await expect(run).toBeEnabled()
      await pickEdge(page, 0)
      await expect(value).toHaveValue('approved by the judge')
      await expect(insp.getByRole('textbox', { name: 'Branch label' })).toHaveValue('ship')       // 다른 칸의 변경도 남아 있다
      await expect(problem).toHaveCount(0)
      await saveTeam(page)
      edge = (await stored(request, id)).graph.edges[0]
      expect(edge.condition).toBe("text contains 'approved by the judge'")
      expect(edge.label).toBe('ship')
    })
  })

  // 열거 칸(`1|2` · `true|false` · `null|present`)의 선택지는 글이다 - 백엔드의 열거는 문자열이라 따옴표 없이 지은 `output.status == 1` 은 맞는 답 "1" 과 같지 않다(리뷰 P2)
  test('picking an enum choice that looks like a number, true or null builds a string condition and reads back as that choice', async ({ page, request }) => {
    const id = 'tips_enum_' + uid()
    const team = loopTeam(id)
    team.graph.nodes = team.graph.nodes.map((n) => (n.id === 'judge'
      ? { ...n, output_schema: { status: '1|2', flag: 'true|false', kind: 'null|present', verdict: 'pass|fail' } } : n))
    await withTeam(page, request, team, async () => {
      const insp = inspector(page)
      await pickEdge(page, 1)                         // judge -> writer: JSON 출력에서 나가는 되돌림 엣지
      const subject = insp.getByRole('combobox', { name: 'Condition subject' })
      const op = insp.getByRole('combobox', { name: 'Condition comparison' })
      const value = insp.getByRole('combobox', { name: 'Condition value' })
      await subject.selectOption('status')
      await expect(value.locator('option')).toHaveText(['Choose a value', '1', '2'])       // 사람이 읽는 글은 선택지 그대로다 - 따옴표는 값에만 있다
      const picks = [
        ['status', '==', '1', "output.status == '1'"],
        ['flag', '!=', 'true', "output.flag != 'true'"],
        ['kind', '==', 'null', "output.kind == 'null'"],
        ['verdict', '!=', 'pass', "output.verdict != 'pass'"],
      ]
      for (const [field, compare, choice, expected] of picks) {
        await subject.selectOption(field)
        await op.selectOption(compare)
        await value.selectOption({ label: choice })
        await saveTeam(page)
        expect((await stored(request, id)).graph.edges[1].condition).toBe(expected)
        await pickEdge(page, 0)                       // 다른 엣지를 눌렀다 돌아오면 같은 선택지가 골라져 있다
        await pickEdge(page, 1)
        await expect(subject).toHaveValue(field)
        await expect(value.locator('option:checked')).toHaveText(choice)
      }
    })
  })

  test('an unquoted number from an older condition is shown as not text until a choice is picked', async ({ page, request }) => {
    const id = 'tips_legacy_' + uid()
    const team = loopTeam(id)
    team.graph.nodes = team.graph.nodes.map((n) => (n.id === 'judge' ? { ...n, output_schema: { status: '1|2', verdict: 'pass|fail' } } : n))
    team.graph.edges[1].condition = 'output.status == 1'            // 숫자 리터럴 - 열거 "1" 과 같지 않은 옛 식
    await withTeam(page, request, team, async () => {
      const insp = inspector(page)
      await pickEdge(page, 1)
      const value = insp.getByRole('combobox', { name: 'Condition value' })
      await expect(value.locator('option:checked')).toHaveText('1 (not text)')             // 선택지 `1` 과 섞이지 않는다
      await expect(value.locator('option')).toHaveText(['Choose a value', '1 (not text)', '1', '2'])
      await value.selectOption({ label: '1' })
      await saveTeam(page)
      expect((await stored(request, id)).graph.edges[1].condition).toBe("output.status == '1'")
      await expect(value.locator('option')).toHaveText(['Choose a value', '1', '2'])        // 글이 된 뒤에는 덧붙인 줄이 없다
    })
  })

  test('the edge header names the roles, never node ids, and the long hints became info buttons', async ({ page, request }) => {
    const id = 'tips_edge_' + uid()
    await withTeam(page, request, loopTeam(id), async () => {
      const insp = inspector(page)
      await pickEdge(page, 0)
      await expect(insp.getByRole('heading', { name: 'Edge', exact: true })).toBeVisible()
      await expect(insp).toContainText('Writer → Judge')
      await expect(insp).not.toContainText('writer → judge')
      for (const name of ['Branch condition', 'Handoff']) await expect(about(page, name)).toHaveCount(1)
      await expect(about(page, 'Branch label')).toHaveCount(0)              // 라벨과 자리표시가 하는 말이라 ⓘ 를 걷었다(D750)
      await expect(insp.getByLabel('Requires human approval')).toBeVisible()           // 스위치 하나 - ⓘ 의 이름은 라벨을 품지 않는다
      await expect(about(page, 'Human approval')).toHaveCount(1)
      // 거짓말이던 힌트가 없다 - 엣지 글은 캔버스 화살표에 그려지지 않는다
      await expect(insp.getByText('shown on the canvas arrow')).toHaveCount(0)
      await about(page, 'Branch condition').click()
      await expect(page.getByTestId('info-tip-card')).toHaveText(TIPS['edge.branch_condition'])
      await page.keyboard.press('Escape')
      await insp.getByRole('button', { name: /^Advanced/ }).click()
      await expect(about(page, 'Payload')).toHaveCount(1)
      await expect(insp.getByRole('combobox', { name: 'Payload' }).locator('option')).toHaveText(['Full output', 'JSON fields only'])
      // 반복 엣지 - 머리도 역할 제목이고 조건에 설명이 붙는다. 횟수 칸은 라벨 · 자리표시가 하는 말이라 ⓘ 가 없다(D750)
      await pickEdge(page, 1)
      await expect(insp).toContainText('Judge → Writer')
      await expect(about(page, 'Loop condition')).toHaveCount(1)
      await expect(about(page, 'Iterations')).toHaveCount(0)
    })
  })

  test('Team settings lists roles instead of ids, drops the id line and keeps Working folder', async ({ page, request }) => {
    const id = 'tips_team_' + uid()
    const team = loopTeam(id)
    team.graph.parallel_groups = [{ id: 'both', nodes: ['writer', 'judge'], rounds: 1 }]
    team.graph.nodes.push({ id: 'reviewer2', agent_ref: 'claude', role_prompt: 'again', role: { title: 'Judge' }, position: { x: 400, y: 320 } })   // 같은 제목 - 번호로 가른다
    await withTeam(page, request, team, async () => {
      await openTeamSettings(page)
      const insp = inspector(page)
      await expect(insp.getByRole('heading', { name: 'Team settings' })).toBeVisible()
      const final = insp.getByRole('combobox', { name: 'Final output node' })
      await expect(final.locator('option')).toHaveText(['Writer', 'Judge', 'Judge 2'])
      await expect(final).toHaveValue('judge')
      await final.selectOption('reviewer2')
      await expect(final).toHaveValue('reviewer2')
      // 병렬 그룹 토글은 역할 제목이다
      for (const name of ['Writer', 'Judge', 'Judge 2']) await expect(insp.getByLabel(name, { exact: true })).toHaveCount(1)
      await expect(about(page, 'Parallel groups')).toHaveCount(1)
      await expect(about(page, 'Final output node')).toHaveCount(0)          // 라벨이 하는 말이라 ⓘ 를 걷었다(D750)
      await expect(about(page, 'Working folder')).toHaveCount(1)
      // 작업 폴더 정책 칸은 그대로 있다
      await expect(insp.getByRole('combobox', { name: 'Working folder' }).locator('option')).toHaveText(['None', 'Optional', 'Required'])
      // 팀 id · 판 줄은 걷혔다 - Advanced 를 열어도 없다
      await insp.getByRole('button', { name: /^Advanced/ }).click()
      await expect(about(page, 'Total call cap')).toHaveCount(0)             // 라벨과 `unlimited` 자리표시가 하는 말이다(D750)
      await expect(insp).not.toContainText(new RegExp(`id ${id}`))
      await expect(insp).not.toContainText(/·\s*v\d+\s*$/m)
      await expect(insp.getByRole('combobox', { name: 'On node failure' }).locator('option')).toHaveText(['Abort everything', 'Skip and continue'])
    })
  })

  test('a final output that points at a missing node reads Missing node', async ({ page, request }) => {
    const id = 'tips_missing_' + uid()
    const team = loopTeam(id)
    expect((await request.post(`${API}/api/structures`, { data: team })).ok()).toBeTruthy()
    try {
      await page.route((url) => url.pathname === `/api/structures/${id}`, async (route) => {
        if (route.request().method() !== 'GET') return route.continue()
        const res = await route.fetch()
        const doc = await res.json()
        doc.graph.final_output = 'ghost'
        return route.fulfill({ response: res, json: doc })
      })
      await page.goto('/')
      await openAgentTeams(page)
      await openStudioTeam(page, { label: team.meta.name })
      await openTeamSettings(page)
      const final = inspector(page).getByRole('combobox', { name: 'Final output node' })
      await expect(final.locator('option').first()).toHaveText('Missing node')
      await expect(final).toHaveValue('ghost')
    } finally {
      await removeTeam(request, id)
    }
  })

  test('the Run sheet shows the folder name, the temporary folder line and one short permission info button', async ({ page, request }) => {
    const id = 'tips_run_' + uid()
    const team = loopTeam(id)
    await withTeam(page, request, team, async () => {
      await page.getByRole('button', { name: 'Run', exact: true }).click()
      const sheet = page.getByTestId('run-sheet')
      await expect(sheet).toBeVisible()
      // 폴더가 정해지지 않은 팀 - 임시 폴더에서 돈다는 한 줄이고, 길은 ⓘ 안에서 말한다
      await expect(sheet.getByText('Runs in a temporary folder')).toBeVisible()
      await expect(sheet).not.toContainText('scratch')
      await expect(sheet).not.toContainText('Configure')
      await sheet.getByRole('button', { name: 'About Temporary folder', exact: true }).click()
      await expect(page.getByTestId('info-tip-card')).toHaveText(TIPS['run.temp_folder'])
      await page.keyboard.press('Escape')
      // 권한 설명 문단은 ⓘ 한 문장이다 - 자기 권한을 가진 노드와 읽기 전용 실행을 말한다
      await expect(sheet.getByText(/Nodes with their own Permission/)).toHaveCount(0)
      await sheet.getByRole('button', { name: 'About Permission', exact: true }).click()
      const card = page.getByTestId('info-tip-card')
      await expect(card).toHaveText(TIPS['run.permission'])
      expect(TIPS['run.permission'].length).toBeLessThanOrEqual(140)
      await expect(card).toContainText('keep it')
      await expect(card).toContainText('read-only')
      await page.keyboard.press('Escape')
      // 선택지의 짧은 설명은 남긴다 - Plan · Research 가 무슨 뜻인지 알려 주는 유일한 글이다
      await expect(sheet.getByRole('combobox', { name: 'Permission' }).locator('option')).toHaveText([
        'Full — run commands', 'Edits — files only', 'Plan — read only', 'Research — read only, delivers findings'])
      // 키 표기는 그 판의 것이고 Run 의 툴팁에 있다 - 단추 줄에 키 안내 글은 없다(과제를 적기 전의 툴팁은 까닭이다)
      await expect(sheet.locator('kbd')).toHaveCount(0)
      await sheet.getByRole('textbox', { name: 'Task' }).fill('check the run key')
      await expect(sheet.getByRole('button', { name: 'Run', exact: true })).toHaveAttribute('title', /^Run \((Ctrl\+Enter|⌘↵)\)$/)
      await page.keyboard.press('Escape')
      await expect(sheet).toHaveCount(0)
    })
  })

  test('the Run sheet shows only the folder name for a team that works in a folder', async ({ page, request }) => {
    const id = 'tips_folder_' + uid()
    const team = loopTeam(id)
    team.policy.workspace = 'optional'
    const folder = 'C:\\work\\projects\\site-alpha'
    await withTeam(page, request, team, async () => {
      await page.getByRole('button', { name: 'Run', exact: true }).click()
      const sheet = page.getByTestId('run-sheet')
      // 칩은 폴더 이름만 보이고 전체 경로는 툴팁이다 - `Working folder: <경로>` 한 줄이 없다
      const chip = sheet.getByRole('button', { name: /site-alpha/ })
      await expect(chip).toHaveText('site-alpha')
      await expect(chip).toHaveAttribute('title', new RegExp('projects.site-alpha'))
      await expect(chip).not.toHaveAttribute('title', /^Working folder:/)
      await expect(sheet.getByText('Working folder', { exact: true })).toBeVisible()
      await expect(sheet).not.toContainText('Working folder:')
      await expect(sheet).not.toContainText('projects')
      await expect(sheet.getByText('Runs in a temporary folder')).toHaveCount(0)
    }, { folder })
  })

  test('first options name the concrete default and the Advanced header counts what differs', async ({ page, request }) => {
    const id = 'tips_defaults_' + uid()
    await withTeam(page, request, loopTeam(id), async () => {
      await tile(page, 'Writer').click()
      const insp = inspector(page)
      const advanced = insp.getByRole('button', { name: /^Advanced/ })
      await expect(advanced).toHaveText('Advanced')
      await advanced.click()
      // 값은 그대로(빈 값 = 키 없음), 첫 줄만 이름이 있다
      const runMode = insp.getByRole('combobox', { name: 'Run mode' })
      await expect(runMode.locator('option').first()).toHaveText(/^Agent default \((Terminal|Background)\)$/)
      await expect(runMode.locator('option')).toHaveCount(3)
      await expect(runMode.locator('option[value="pty"]')).toHaveText('Terminal')
      await expect(runMode.locator('option[value="headless"]')).toHaveText('Background')
      const permission = insp.getByRole('combobox', { name: 'Permission' })
      await expect(permission.locator('option').first()).toHaveText('Agent default (Edits)')
      await expect(permission.locator('option[value="full"]')).toHaveText('Full')
      await expect(insp.getByRole('combobox', { name: 'Folder' }).locator('option[value="worktree"]')).toHaveText('Separate copy of the folder')
      // 기본이 아닌 칸이 생기면 머리가 센다
      await permission.selectOption('full')
      await expect(advanced).toHaveText('Advanced · 1 set')
      await runMode.selectOption('headless')
      await expect(advanced).toHaveText('Advanced · 2 set')
      await saveTeam(page)
      const node = (await stored(request, id)).graph.nodes.find((n) => n.id === 'writer')
      expect(node).toMatchObject({ permission: 'full', transport: 'headless' })
      await permission.selectOption('')
      await expect(advanced).toHaveText('Advanced · 1 set')
      await saveTeam(page)
      expect((await stored(request, id)).graph.nodes.find((n) => n.id === 'writer').permission).toBeUndefined()
    })
  })

  test('a function node shows its summary, keeps the long text behind info, and names its sources by role', async ({ page, request }) => {
    const id = 'tips_fn_' + uid()
    const team = {
      meta: { id, name: `Tips ${id}`, version: 1, status: 'draft' },
      graph: {
        nodes: [{ ...writer, id: 'gen_a', role: { title: 'Gen A' } }, { ...judge, id: 'gen_b', role: { title: 'Gen B' }, position: { x: 80, y: 320 } },
          { id: 'out', kind: 'function', role: { title: 'Out' }, function: { name: 'pick', selector: 'gen_b', field: 'best' }, position: { x: 400, y: 200 } }],
        edges: ['gen_a', 'gen_b'].map((from) => ({ from, to: 'out', transfer: T })),
        parallel_groups: [], final_output: 'out',
      },
      policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
    }
    await withTeam(page, request, team, async () => {
      await tile(page, 'Out').click()
      const panel = page.getByTestId('function-panel')
      await expect(panel.getByTestId('function-sources')).toHaveText('Gen A · Gen B')
      await expect(panel.getByRole('combobox', { name: 'Judge' }).locator('option')).toHaveText(['Gen A', 'Gen B'])
      await expect(panel.getByRole('combobox', { name: 'Function' }).locator('option[value="pick"]')).toHaveText('Pick — Passes on the answer a judge chose')
      // 긴 설명은 라벨 옆 ⓘ 안에 있다 - 평문으로 늘 서 있지 않다
      await expect(panel.getByText(/The judge names a candidate/)).toHaveCount(0)
      await about(page, 'Function').click()
      await expect(page.getByTestId('info-tip-card')).toContainText('The judge names a candidate')
      await page.keyboard.press('Escape')
      // 머리 아래 종류의 이름 옆 ⓘ 가 "코드이고 모델이 아니다" 를 말한다
      await expect(panel.getByText('Function node', { exact: true })).toBeVisible()
      await about(page, 'Function node').click()
      await expect(page.getByTestId('info-tip-card')).toHaveText(TIPS['node.function_kind'])
      await page.keyboard.press('Escape')
      // 역할 제목은 머리에서 고친다 - 별도 Title 칸이 없다
      await expect(panel.getByRole('textbox', { name: 'Role title' })).toHaveValue('Out')
      await expect(panel.getByRole('textbox', { name: 'Name', exact: true })).toHaveCount(0)
      // Node ID 는 Advanced 에 있다
      await panel.getByRole('button', { name: /^Advanced/ }).click()
      await expect(panel.getByRole('textbox', { name: 'Node ID' })).toHaveValue('out')
    })
  })

  // 처음 폭(360)과 가장 좁은 폭(320) 둘 다 - 칸 가로로 넘치는 줄이 없고 조절기가 가장자리 밖으로 나가지 않는다.
  // 두 판의 그림은 출력 폴더에 남겨 눈으로도 볼 수 있게 한다(사람이 읽는 화면이라 숫자만으로는 모자란다)
  for (const width of [360, 320]) {
    test(`every control stays inside the ${width}px inspector column, in both themes`, async ({ page, request }, testInfo) => {
      const id = 'tips_fit_' + uid()
      await page.setViewportSize({ width: 1280, height: 1500 })        // 인스펙터가 스크롤 없이 통째로 찍히게 키를 키운다
      await page.addInitScript(([key, w]) => { try { localStorage.setItem(key, String(w)) } catch {} }, [INSPECTOR_WIDTH_KEY, width])
      await withTeam(page, request, loopTeam(id), async () => {
        const insp = inspector(page)
        // 칸이 가로로 스크롤될 만큼 넓은 줄이 있거나, 조절기가 칸의 왼쪽·오른쪽 가장자리 밖으로 나가면 여기서 이름이 나온다
        const outside = () => insp.evaluate((el) => {
          const box = el.getBoundingClientRect()
          const stray = [...el.querySelectorAll('input, select, textarea, button, [role="radio"]')].filter((n) => {
            if (n.closest('[data-testid="inspector-resize"]')) return false
            const r = n.getBoundingClientRect()
            return r.width > 0 && (r.right > box.right + 0.5 || r.left < box.left - 0.5)
          }).map((n) => n.getAttribute('aria-label') || n.textContent.trim().slice(0, 30) || n.tagName)
          return { overflow: Math.max(0, el.scrollWidth - el.clientWidth), stray }
        })
        const shoot = async (name) => {
          for (const theme of ['light', 'dark']) {
            await page.evaluate((t) => document.documentElement.setAttribute('data-theme', t), theme)
            await page.waitForTimeout(450)                              // 색 전환(--dur)이 끝난 뒤에 찍는다 - 중간 색이 찍히지 않게
            await page.screenshot({ path: testInfo.outputPath(`${name}-${theme}-${width}.png`) })
          }
        }
        await tile(page, 'Judge').click()
        await expect(insp).toHaveCSS('width', `${width}px`)               // 칸은 노드를 고른 뒤에야 선다 - 저장해 둔 폭이 먹었는지 먼저 본다
        await openAdvanced(page)
        await expect(insp.getByTestId('output-fields')).toBeVisible()
        expect(await outside(), 'node inspector').toEqual({ overflow: 0, stray: [] })
        await shoot('node')
        await pickEdge(page, 1)
        await expect(insp.getByTestId('condition-editor').first()).toBeVisible()
        expect(await outside(), 'edge inspector').toEqual({ overflow: 0, stray: [] })
        await shoot('edge')
        await openTeamSettings(page)
        await expect(insp.getByText('Team settings')).toBeVisible()
        expect(await outside(), 'team settings').toEqual({ overflow: 0, stray: [] })
        await shoot('team')
        // Run 창은 인스펙터 밖의 층이다 - 폭과 상관없이 화면 안에 통째로 들어와야 한다
        await page.getByRole('button', { name: 'Run', exact: true }).click()
        const sheet = await page.getByTestId('run-sheet').boundingBox()
        expect(sheet.x).toBeGreaterThanOrEqual(0)
        expect(sheet.x + sheet.width).toBeLessThanOrEqual(1280)
        expect(sheet.y + sheet.height).toBeLessThanOrEqual(1500)
        await shoot('run')
      })
    })
  }
})
