// Studio 의 도서관(D769) - Tools(만들기 · 해 보기 · 고치기 · 떠남 확인 · 지우기 · 코드로 만든 툴), Apps › Custom MCP(비밀 변수가 든 서버 · 서버가 가진 툴 · 에이전트에 붙이기), Skills(만들기 · 고치기 ·
// 떠남 확인), 그리고 빈 화면 · 읽는 중 · 읽지 못함 · 좁은 창. 앞 묶음은 격리 mock 인스턴스의 실제 서버로 돈다 - 화면에 선 것이 문서에 정말 적혔는지까지 잰다. 거기서 뜨는 MCP 서버는
// 이 파일이 적어 두는 작은 node 스크립트이고 앱이 실제로 띄워 툴 목록을 받는다(네트워크 · 모델 호출 없음). 뒤 묶음은 로스터와 도서관을 스텁한다.
// 이름에서 짓는 id · 템플릿 · 명령 한 줄의 판정 표는 tests/surface/test_studio_library_logic.py, 에이전트의 장착판 쪽은 agent-equipment.spec.js, 스킬 도서관의 나머지(찾기 · 꼬리표 · Markdown ·
// 가져오기 · 지우기)는 skills-tab.spec.js, Studio 의 틀과 새 스킬의 떠남 확인은 studio-views.spec.js 에 있다.
import { writeFileSync } from 'node:fs'
import { test, expect } from './nablaTest.js'
import { HUB_ROSTER, HUB_STATUSES, SERVERS, SPECIALIZED, TOOLS, specialized, stubLibrary, stubPictures, stubTeams } from './agentHubFixtures.js'
import { openAgentHub, openStudio } from './agentHub.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { API, MOCK, librarySeeds, uid } from './librarySeeds.js'
import { STARTERS } from '../src/features/studio/library.js'

const studio = (page) => page.getByTestId('builder-studio')
const row = (page, kind, id) => page.locator(`[data-testid="${kind}"][data-id="${id}"], [data-testid="${kind}"][data-server="${id}"]`)
const toast = (page) => page.getByTestId('toast').locator('.notice-title')
const ask = (page) => page.getByTestId('ask-box')
const answer = (page, name) => ask(page).getByRole('button', { name, exact: true }).click()
const box = (scope, name) => scope.getByRole('textbox', { name, exact: true })
const holders = (scope) => scope.getByTestId('library-agents').locator('[data-agent-id]')
const said = (scope) => scope.getByRole('alert').locator('.notice-title')

/** Studio 의 그 보기로 간다 - Studio 가 열려 있어야 한다 */
async function openView(page, view) {
  await studio(page).getByTestId(`studio-view-${view}`).click()
  await expect(studio(page)).toHaveAttribute('data-mode', view)
}

/** Apps › Custom MCP 의 새 서버 - Add 메뉴가 연다. 편집기를 돌려준다 */
async function newServer(page) {
  await studio(page).getByTestId('apps-add').click()
  await page.getByTestId('apps-add-custom').click()
  const editor = page.getByTestId('server-editor')
  await expect(box(editor, 'Server name')).toBeFocused()
  return editor
}

test.describe('on the real library', () => {
  test.skip(!MOCK, 'Writes agents, skills, tools and MCP servers into the data root — needs the isolated NABLA_MOCK=1 instance.')

  // 저장 뒤의 화면은 서버의 파일 쓰기와 목록 · 로스터의 다시 읽기를 기다린다 - 바쁜 PC 에서는 5초를 넘긴다
  test.describe.configure({ timeout: 90_000 })
  const saved = expect.configure({ timeout: 20_000 })
  const seed = librarySeeds(test)

  async function openReal(page, view) {
    await page.goto('/')
    await openAgentHub(page)
    await openStudio(page)
    await openView(page, view)
  }

  // 표준 입출력으로 답하는 가장 작은 MCP 서버 - 툴 목록은 첫 인자가 말한다
  const SCRIPT = `
import { createInterface } from 'node:readline'
const tools = JSON.parse(process.argv[2]).map(([name, description]) => ({ name, description, inputSchema: { type: 'object', properties: {} } }))
const answers = { initialize: { protocolVersion: '2025-06-18', capabilities: { tools: {} }, serverInfo: { name: 'words', version: '1' } }, 'tools/list': { tools } }
createInterface({ input: process.stdin }).on('line', (line) => {
  const { id, method } = JSON.parse(line)
  if (id !== undefined) process.stdout.write(JSON.stringify({ jsonrpc: '2.0', id, result: answers[method] ?? {} }) + '\\n')
})
`
  const WORDS = [['look_up_word', 'Finds what a word means\nOne word at a time'], ['countLetters', 'Counts the letters']]
  /** 그 서버의 명령과 인자들 - 툴 목록의 인자에는 따옴표와 빈칸이 들어 있다 */
  function wordServer(testInfo, tools = WORDS) {
    const path = testInfo.outputPath('words server.mjs')
    writeFileSync(path, SCRIPT)
    return { command: process.execPath, args: [path, JSON.stringify(tools)] }
  }

  test('a text tool is made, tried, edited and deleted', async ({ page, request }) => {
    const id = uid()
    const tool = `greeting_${id}`
    seed.keep('tools', tool)
    await openReal(page, 'tools')
    await page.getByTestId('studio-tools-new').click()
    const editor = page.getByTestId('tool-editor')
    await expect(box(editor, 'Tool name')).toBeFocused()

    // 빈 채 누른 Save 는 칸마다 까닭을 세우고 아무것도 보내지 않는다
    const posts = []
    page.on('request', (req) => { if (req.method() === 'POST' && req.url().endsWith('/api/studio/tools')) posts.push(req.postDataJSON()) })
    await editor.getByTestId('tool-save').click()
    for (const [name, why] of [['Tool name', 'Name the tool'], ['Description', 'Say when an agent should use it'], ['Template', 'Write the text first']]) {
      await expect(box(editor, name)).toHaveAttribute('aria-invalid', 'true')
      await expect(box(editor, name)).toHaveAccessibleDescription(why)
    }
    expect(posts).toEqual([])
    await box(editor, 'Tool name').fill(`Greeting ${id}`)
    await box(editor, 'Description').fill('Greets a person by name')
    await box(editor, 'Template').fill('Hello {{first_name}}, welcome to {{place}}.')
    await expect(editor.getByRole('alert')).toHaveCount(0)
    await expect(editor.getByTestId('tool-inputs')).toHaveText('The agent fills in First name, Place')
    await editor.getByTestId('tool-save').click()

    await saved(toast(page)).toHaveText(`Saved Greeting ${id}`)
    const detail = page.getByTestId('studio-tool')
    await expect(detail).toHaveAttribute('data-tool', tool)
    await expect(detail.getByRole('heading', { level: 2, name: `Greeting ${id}`, exact: true })).toBeVisible()
    await expect(row(page, 'studio-tools-row', tool)).toHaveAttribute('aria-current', 'true')
    await expect(row(page, 'studio-tools-row', tool).locator('.list-row-meta')).toHaveText('Greets a person by name')
    expect(posts).toHaveLength(1)
    expect(await seed.get(`/api/studio/tools/${tool}`)).toMatchObject({ name: `Greeting ${id}`, description: 'Greets a person by name', operation: 'template', icon: 'wrench',
      expression: 'Hello {{first_name}}, welcome to {{place}}.', parameters: ['first_name', 'place'], attachedAgentIds: [] })

    // 해 보기는 저장한 글에 값을 채울 뿐이다 - 입력 자리는 글에서 도드라진다
    const tryIt = detail.getByTestId('tool-try')
    await box(tryIt, 'First name').fill('Ada')
    await box(tryIt, 'Place').fill('서울')
    await tryIt.getByRole('button', { name: 'Run', exact: true }).click()
    await saved(tryIt.getByTestId('tool-output')).toHaveText('Hello Ada, welcome to 서울.')
    await expect(detail.getByTestId('tool-source').locator('b')).toHaveText(['{{first_name}}', '{{place}}'])

    // 이름이 바뀌어도 id 는 그대로이고 종류는 만든 뒤에 바뀌지 않는다. 글이 바뀌면 앞의 결과는 걷힌다
    await detail.getByTestId('tool-edit').click()
    await expect(box(editor, 'Tool name')).toHaveValue(`Greeting ${id}`)
    await expect(editor.getByTestId('tool-type')).toHaveCount(0)
    await box(editor, 'Tool name').fill(`Farewell ${id}`)
    await box(editor, 'Template').fill('Bye {{first_name}}.')
    await editor.getByTestId('tool-save').click()
    await saved(detail.getByRole('heading', { level: 2, name: `Farewell ${id}`, exact: true })).toBeVisible()
    await expect(detail).toHaveAttribute('data-tool', tool)
    await expect(tryIt.getByRole('textbox')).toHaveCount(1)
    await expect(box(tryIt, 'First name')).toHaveValue('')
    await expect(tryIt.getByTestId('tool-output')).toHaveCount(0)
    expect(await seed.get(`/api/studio/tools/${tool}`)).toMatchObject({ name: `Farewell ${id}`, expression: 'Bye {{first_name}}.', parameters: ['first_name'] })

    const remove = async () => { await detail.getByTestId('tool-more').click(); await page.getByTestId('tool-delete').click() }
    await remove()
    await expect(ask(page).getByRole('heading')).toHaveText(`Delete Farewell ${id}?`)
    await expect(ask(page)).toContainText('This cannot be undone.')
    await expect(ask(page).getByRole('button', { name: 'Cancel', exact: true })).toBeFocused()      // 되돌릴 수 없는 일은 Enter 한 번에 되지 않는다
    await answer(page, 'Cancel')
    await expect(detail).toHaveAttribute('data-tool', tool)
    await remove()
    await answer(page, 'Delete')
    await saved(toast(page)).toHaveText(`Deleted Farewell ${id}`)
    await saved(row(page, 'studio-tools-row', tool)).toHaveCount(0)
    expect((await request.get(`${API}/api/studio/tools/${tool}`)).status()).toBe(404)
  })

  test('a tool made of code shows what proves it, takes a file to try and is tested again before new code is saved', async ({ page }) => {
    const id = uid()
    const tool = `cue_${id}`
    const CODE = `from typing import Literal

def run(srt: File, unit: Literal["lines", "8.5"] = "lines") -> dict:
    """Counts the cues of a subtitle file.

    srt: the subtitle file
    unit: what the answer counts in
    """
    count = srt.count("-->")
    if count == 0:
        raise ValueError("There is no cue in this file")
    return {"cues": count if unit == "lines" else count * 8.5}
`
    const TWO = '00:01 --> 00:02\na\n\n00:03 --> 00:04\nb\n'
    const tests = [
      { about: 'Two arrows are two cues', arguments: { srt: TWO }, expect: { cues: 2 } },
      { about: 'Two cues of 8.5 make 17', arguments: { srt: TWO, unit: '8.5' }, expect: { cues: 17 } },
      { about: 'Refuses a file without cues', arguments: { srt: 'hello' }, error: 'no cue' },
    ]
    // 새 코드는 사람의 브라우저 세션만 저장한다 - 화면이 연 세션으로 심는다
    seed.keep('tools', tool)
    await page.goto('/')
    const made = await page.request.post('/api/studio/tools', { data: { id: tool, name: `Cue count ${id}`, description: 'Counts the cues of a subtitle file', operation: 'script', expression: CODE, tests } })
    const refused = made.ok() ? '' : await made.text()
    test.skip(refused.includes("can't run tools made of code"), 'This edition has no workbench for tools made of code')
    expect(refused).toBe('')

    await openReal(page, 'tools')
    await row(page, 'studio-tools-row', tool).getByRole('button').click()
    const detail = page.getByTestId('studio-tool')
    await expect(detail.getByTestId('tool-tests').getByRole('listitem')).toHaveCount(3)
    await expect(detail.getByTestId('tool-tests').getByRole('listitem').nth(1)).toContainText('Two cues of 8.5 make 17')
    await expect(detail.getByTestId('tool-tests').getByRole('listitem').nth(1)).toContainText('unit: "8.5" → {"cues":17}')
    const code = detail.getByTestId('tool-source').locator('pre')
    await expect(code).toBeHidden()
    await detail.getByText('Show code', { exact: true }).click()
    await expect(code).toContainText('def run(srt: File')

    const tryIt = detail.getByTestId('tool-try')
    const run = tryIt.getByRole('button', { name: 'Run', exact: true })
    await run.click()
    await saved(said(tryIt)).toContainText("Couldn't run it")
    await tryIt.locator('input[type="file"]').setInputFiles({ name: 'film.srt', mimeType: 'text/plain', buffer: Buffer.from(TWO) })
    await expect(tryIt.getByText('film.srt', { exact: true })).toBeVisible()
    await run.click()
    await saved(tryIt.getByTestId('tool-output')).toHaveText('{"cues": 2}')            // 비운 칸은 함수의 기본값이다
    await tryIt.getByRole('combobox', { name: 'Unit' }).selectOption('8.5')
    await run.click()
    await saved(tryIt.getByTestId('tool-output')).toHaveText('{"cues": 17.0}')

    await detail.getByTestId('tool-edit').click()
    const editor = page.getByTestId('tool-editor')
    await expect(box(editor, 'Tests')).toHaveValue(JSON.stringify(tests, null, 2))
    await box(editor, 'Code').fill(CODE.replace('count = srt.count("-->")', 'count = srt.count("-->") + 1'))
    await editor.getByTestId('tool-save').click()
    await saved(said(editor)).toHaveText('Couldn\'t save the tool — the test "Two arrows are two cues" fails')
    await expect(said(editor)).toBeInViewport()                                        // 긴 코드와 시험 아래에 서도 보인다
    expect((await seed.get(`/api/studio/tools/${tool}`)).expression).toBe(CODE)
    await box(editor, 'Tests').fill('[')
    await editor.getByTestId('tool-save').click()
    await expect(box(editor, 'Tests')).toHaveAccessibleDescription('Keep it a list in JSON')
    await box(editor, 'Tests').fill(JSON.stringify(tests))
    await box(editor, 'Code').fill(CODE.replace('no cue in this file', 'no cue here'))
    await editor.getByTestId('tool-save').click()
    await saved(toast(page)).toHaveText(`Saved Cue count ${id}`)
    expect((await seed.get(`/api/studio/tools/${tool}`)).proof.tests).toBe(3)
  })

  test('an unsaved tool asks before another tool, a new one or Close takes its place, and only Discard loses the text', async ({ page }) => {
    const id = uid()
    const [first, second] = [`e2e_a_${id}`, `e2e_b_${id}`]
    await seed.tool(first, `Kit first ${id}`)
    await seed.tool(second, `Kit second ${id}`)
    await openReal(page, 'tools')
    const editor = page.getByTestId('tool-editor')
    const detail = page.getByTestId('studio-tool')
    await row(page, 'studio-tools-row', first).getByRole('button').click()

    // 고친 것이 없으면 묻지 않는다
    await detail.getByTestId('tool-edit').click()
    await editor.getByRole('button', { name: 'Cancel', exact: true }).click()
    await expect(detail).toHaveAttribute('data-tool', first)
    await expect(ask(page)).toHaveCount(0)

    await detail.getByTestId('tool-edit').click()
    await box(editor, 'Template').fill('Draft {{value}}')
    const ways = {
      'another tool': () => row(page, 'studio-tools-row', second).getByRole('button').click(),
      'New tool': () => page.getByTestId('studio-tools-new').click(),
      Cancel: () => editor.getByRole('button', { name: 'Cancel', exact: true }).click(),
      Close: () => page.getByTestId('studio-close').click(),
    }
    for (const [way, leave] of Object.entries(ways)) {
      await leave()
      await expect(ask(page).getByRole('heading'), way).toHaveText('Discard unsaved changes?')
      await answer(page, 'Cancel')
      await expect(ask(page), way).toHaveCount(0)
      await expect(box(editor, 'Template'), way).toHaveValue('Draft {{value}}')
    }
    // 제 줄을 다시 누르는 것과 다른 보기에 다녀오는 것은 잃는 것이 없다
    await row(page, 'studio-tools-row', first).getByRole('button').click()
    await openView(page, 'skills')
    await openView(page, 'tools')
    await expect(ask(page)).toHaveCount(0)
    await expect(box(editor, 'Template')).toHaveValue('Draft {{value}}')

    await ways['another tool']()
    await answer(page, 'Discard')
    await expect(detail).toHaveAttribute('data-tool', second)
    await row(page, 'studio-tools-row', first).getByRole('button').click()
    await saved(detail.getByTestId('tool-source')).toContainText('Value: {{value}}')
    expect((await seed.get(`/api/studio/tools/${first}`)).expression).toBe('Value: {{value}}')
  })

  /** 도구 하나를 고치기 시작하고, 그 사이에 다른 창이나 대화의 에이전트가 같은 도구를 고친다 */
  async function editWhileItChanges(page, request, id) {
    const tool = `e2e_tool_${id}`
    await seed.tool(tool, `Kit tool ${id}`)
    await openReal(page, 'tools')
    await row(page, 'studio-tools-row', tool).getByRole('button').click()
    const editor = page.getByTestId('tool-editor')
    await page.getByTestId('tool-edit').click()
    await box(editor, 'Template').fill('Mine {{value}}')
    const { version } = await seed.get(`/api/studio/tools/${tool}`)
    const theirs = { name: `Kit tool ${id}`, description: 'Changed elsewhere', operation: 'template', expression: 'Theirs {{value}}', baseVersion: version }
    expect((await request.put(`${API}/api/studio/tools/${tool}`, { data: theirs })).ok()).toBeTruthy()
    return { tool, editor, detail: page.getByTestId('studio-tool') }
  }

  test('a tool that changed elsewhere is not overwritten, also not after the list has read the new version', async ({ page, request }) => {
    const id = uid()
    const { tool, editor } = await editWhileItChanges(page, request, id)
    // 다른 보기에 다녀오면 목록은 새 판을 읽는다. 쓰던 글은 여전히 앞의 판에서 시작한 것이다
    await openView(page, 'skills')
    await openView(page, 'tools')
    await saved(row(page, 'studio-tools-row', tool).locator('.list-row-meta')).toHaveText('Changed elsewhere')
    await box(editor, 'Template').press('End')
    await page.keyboard.type(' and more')
    await expect(box(editor, 'Template')).toHaveValue('Mine {{value}} and more')
    await editor.getByTestId('tool-save').click()
    await saved(said(editor)).toHaveText("Couldn't save the tool — this tool changed. Reload it and try again")
    expect((await seed.get(`/api/studio/tools/${tool}`)).expression).toBe('Theirs {{value}}')
  })

  test('after a refused save the new text of the tool is there to edit', async ({ page, request }) => {
    const id = uid()
    const { tool, editor, detail } = await editWhileItChanges(page, request, id)
    await editor.getByTestId('tool-save').click()
    await saved(said(editor)).toHaveText("Couldn't save the tool — this tool changed. Reload it and try again")
    await expect(box(editor, 'Template')).toHaveValue('Mine {{value}}')
    expect((await seed.get(`/api/studio/tools/${tool}`)).expression).toBe('Theirs {{value}}')

    // 버리고 나오면 지금의 글이 서 있고, 거기서 고치면 저장된다
    await editor.getByRole('button', { name: 'Cancel', exact: true }).click()
    await answer(page, 'Discard')
    await saved(detail.getByTestId('tool-source')).toContainText('Theirs {{value}}')
    await detail.getByTestId('tool-edit').click()
    await expect(box(editor, 'Template')).toHaveValue('Theirs {{value}}')
    await box(editor, 'Template').fill('Both {{value}}')
    await editor.getByTestId('tool-save').click()
    await saved(toast(page)).toHaveText(`Saved Kit tool ${id}`)
    expect((await seed.get(`/api/studio/tools/${tool}`)).expression).toBe('Both {{value}}')
  })

  test('a JSON tool takes one value out of what it is given, and says when there is none', async ({ page }) => {
    const id = uid()
    const tool = `first_item_${id}`
    seed.keep('tools', tool)
    await openReal(page, 'tools')
    await page.getByTestId('studio-tools-new').click()
    const editor = page.getByTestId('tool-editor')
    await box(editor, 'Tool name').fill(`First item ${id}`)
    await box(editor, 'Description').fill('Reads the first name in a list')
    await box(editor, 'Template').fill('This text belongs to the other type')
    await editor.getByTestId('tool-type').getByRole('radio', { name: 'JSON', exact: true }).click()
    await expect(box(editor, 'Template')).toHaveCount(0)
    await expect(box(editor, 'JSON pointer')).toHaveValue('')
    await box(editor, 'JSON pointer').fill('items/0/name')
    await editor.getByTestId('tool-save').click()
    await expect(box(editor, 'JSON pointer')).toHaveAccessibleDescription('Start with / like /items/0/name')
    await box(editor, 'JSON pointer').fill('/items/0/name')
    await editor.getByTestId('tool-save').click()

    const detail = page.getByTestId('studio-tool')
    await saved(detail).toHaveAttribute('data-tool', tool)
    await expect(detail.getByRole('region', { name: 'Reads', exact: true })).toContainText('/items/0/name')
    const tryIt = detail.getByTestId('tool-try')
    const run = async (json) => { await box(tryIt, 'JSON').fill(json); await tryIt.getByRole('button', { name: 'Run', exact: true }).click() }
    await run('{"items":[{"name":"에이다"}]}')
    await saved(tryIt.getByTestId('tool-output')).toHaveText('"에이다"')
    await run('{"items":[]}')
    await saved(said(tryIt)).toHaveText("Couldn't run it")
    await expect(tryIt.getByTestId('tool-output')).toHaveCount(0)
    await tryIt.getByText('Details', { exact: true }).click()
    await expect(tryIt.getByRole('alert')).toContainText('The JSON is invalid or the pointer does not resolve')
    await run('{"items":[{"name":7}]}')
    await saved(tryIt.getByTestId('tool-output')).toHaveText('7')
    await expect(tryIt.getByRole('alert')).toHaveCount(0)
  })

  test('a tool goes on an agent from its own page, its face opens that agent, and deleting the tool takes it off', async ({ page, request }) => {
    const id = uid()
    const [agent, tool] = [`e2e-kit-${id}`, `e2e_tool_${id}`]
    await seed.agent(agent, `Kit agent ${id}`)
    await seed.tool(tool, `Kit tool ${id}`)
    await openReal(page, 'tools')
    await row(page, 'studio-tools-row', tool).getByRole('button').click()
    const detail = page.getByTestId('studio-tool')
    const add = async () => {
      await detail.getByTestId('library-agents-add').click()
      await page.getByTestId('agent-picker').getByTestId(`pick-agent-${agent}`).click()
      await expect(page.getByTestId('agent-picker')).toHaveCount(0)
      await saved(holders(detail)).toHaveText([`Kit agent ${id}`])
    }
    await expect(holders(detail)).toHaveCount(0)
    await add()
    expect((await seed.get(`/api/studio/tools/${tool}`)).attachedAgentIds).toEqual([agent])

    // 이미 든 에이전트는 체크가 서고 다시 고를 수 없다
    await detail.getByTestId('library-agents-add').click()
    await expect(page.getByTestId(`pick-agent-${agent}`)).toHaveAttribute('aria-pressed', 'true')
    await expect(page.getByTestId(`pick-agent-${agent}`)).toBeDisabled()
    await page.keyboard.press('Escape')

    await holders(detail).click()
    await saved(page.getByTestId('agent-detail').getByRole('heading', { level: 1 })).toHaveText(`Kit agent ${id}`)
    await saved(page.getByTestId('agent-equipment').getByRole('region', { name: 'Tools', exact: true }).locator('[data-equipment]')).toHaveText([`Kit tool ${id}`])
    // 숨겨 둔 Studio 는 떠난 자리 그대로다 - ⌘K 의 Open Studio 가 다시 보인다
    await page.keyboard.press('Control+k')
    await page.getByTestId('palette-input').fill('Open Studio')
    await page.locator('[data-testid="palette-item"][data-item-id="action:studio"]').click()
    await expect(detail).toHaveAttribute('data-tool', tool)

    await holders(detail).hover()
    await detail.getByRole('button', { name: `Remove from Kit agent ${id}`, exact: true }).click()
    await saved(holders(detail)).toHaveCount(0)
    expect((await seed.get(`/api/studio/tools/${tool}`)).attachedAgentIds).toEqual([])
    await add()
    await detail.getByTestId('tool-more').click()
    await page.getByTestId('tool-delete').click()
    await expect(ask(page)).toContainText('One agent loses this tool.')
    await answer(page, 'Delete')
    await saved(toast(page)).toHaveText(`Deleted Kit tool ${id}`)
    expect((await request.get(`${API}/api/studio/tools/${tool}`)).status()).toBe(404)
    expect((await seed.get('/api/studio/tools')).tools.flatMap((one) => one.attachedAgentIds)).not.toContain(agent)
  })

  test('a custom MCP server with a secret: its name goes into the registry, its value never does', async ({ page }) => {
    const id = uid()
    const server = `kit-vault-${id}`
    const secret = `KIT_${id.toUpperCase()}_TOKEN`
    const value = `nck_FAKE_vault_${id}`
    seed.keep('servers', server)
    const bodies = []
    page.on('request', (req) => { if (['POST', 'PUT'].includes(req.method()) && /\/api\/(mcp\/servers|settings\/api-keys)/.test(req.url())) bodies.push([req.method(), new URL(req.url()).pathname, req.postData()]) })
    await openReal(page, 'apps')
    const editor = await newServer(page)
    await box(editor, 'Server name').fill(`Kit vault ${id}`)
    await box(editor, 'Description').fill('Keeps notes')
    await box(editor, 'Command').fill('e2e-no-such-program --stdio "two words"')
    // 이름이 열쇠처럼 보이면 비밀이 저절로 켜지고 그 값의 칸은 가려진다
    const variables = editor.getByTestId('server-variables')
    await variables.getByRole('button', { name: 'Add variable', exact: true }).click()
    await box(variables, 'Variable 1 name').fill(secret.toLowerCase())
    await expect(box(variables, 'Variable 1 name')).toHaveValue(secret)
    await expect(variables.getByRole('switch', { name: 'Secret' })).toHaveAttribute('aria-checked', 'true')
    const key = variables.getByLabel('Variable 1 value', { exact: true })
    await expect(key).toHaveAttribute('type', 'password')
    await variables.getByRole('button', { name: 'Add variable', exact: true }).click()
    await box(variables, 'Variable 2 name').fill('KIT_REGION')
    await expect(variables.getByRole('switch', { name: 'Secret' }).nth(1)).toHaveAttribute('aria-checked', 'false')
    await box(variables, 'Variable 2 value').fill('eu')

    // 가릴 수 없을 만큼 짧은 값은 서버를 만들기 전에 막는다
    await key.fill('short')
    await editor.getByTestId('server-save').click()
    await expect(said(editor)).toHaveText(`${secret}: MCP tokens need at least 8 characters`)
    expect(bodies).toEqual([])
    await key.fill(value)
    await editor.getByTestId('server-save').click()

    // 이 인스턴스의 키링은 늘 실패한다 - 서버는 등록되고, 저장하지 못한 키는 그 자리에서 말한다
    await saved(toast(page)).toHaveText(`Saved Kit vault ${id}, but a key was not stored`)
    const detail = page.getByTestId('studio-server')
    await expect(detail).toHaveAttribute('data-server', server)
    await expect(detail.getByTestId('server-state')).toHaveText('Needs a key')
    await expect(detail.getByTestId('server-state')).toHaveAttribute('title', secret)
    await expect(detail.getByTestId('server-keys').locator(`[data-secret="${secret}"]`)).toContainText('Missing')
    await expect(detail.getByTestId('server-connection').locator('.library-fact')).toHaveText(['Commande2e-no-such-program --stdio "two words"', 'KIT_REGIONeu'])
    await expect(detail.getByTestId('library-agents')).toContainText('Needs a secret. Works in teams')
    await expect(detail.getByTestId('library-agents-add')).toHaveCount(0)

    expect(bodies.map(([method, path]) => `${method} ${path}`).slice(0, 2)).toEqual(['POST /api/mcp/servers', 'PUT /api/settings/api-keys'])
    expect(bodies.filter(([, , body]) => body.includes(value)).map(([, path]) => path)).toEqual(['/api/settings/api-keys'])
    const listed = await seed.get('/api/mcp/servers')
    expect(listed.servers.find((one) => one.id === server)).toMatchObject({ name: `Kit vault ${id}`, notes: 'Keeps notes', transport: 'stdio', command: 'e2e-no-such-program', args: ['--stdio', 'two words'],
      env: { KIT_REGION: 'eu' }, secret_env: [secret], enabled: true })
    expect(JSON.stringify(listed)).not.toContain(value)
    expect(await page.content()).not.toContain(value)

    // 고칠 때 값은 돌아오지 않는다. 키를 새로 치지 않은 저장은 이름을 그대로 두고 키의 말을 하지 않는다
    await detail.getByTestId('server-edit').click()
    await expect(variables.getByLabel('Variable 2 value', { exact: true })).toHaveAttribute('type', 'password')
    await expect(variables.getByLabel('Variable 2 value', { exact: true })).toHaveValue('')
    await box(editor, 'Description').fill('Keeps every note')
    await editor.getByTestId('server-save').click()
    await saved(toast(page)).toHaveText(`Saved Kit vault ${id}`)
    expect((await seed.get('/api/mcp/servers')).servers.find((one) => one.id === server)).toMatchObject({ notes: 'Keeps every note', args: ['--stdio', 'two words'], env: { KIT_REGION: 'eu' }, secret_env: [secret] })
  })

  test('a new server shows what it offers by itself, goes on an agent, keeps its command through an edit and leaves the agent when deleted', async ({ page }, testInfo) => {
    const id = uid()
    const [agent, server] = [`e2e-kit-${id}`, `kit-words-${id}`]
    await seed.agent(agent, `Kit agent ${id}`)
    seed.keep('servers', server)
    const { command, args } = wordServer(testInfo)
    await openReal(page, 'apps')
    const editor = await newServer(page)
    await box(editor, 'Server name').fill(`Kit words ${id}`)
    // 한 줄로 치는 명령에서 역슬래시는 따옴표 앞에서만 빼는 글자다 - 경로는 있는 그대로 친다
    await box(editor, 'Command').fill(`"${command}" "${args[0]}" "${args[1].replaceAll('"', '\\"')}"`)
    await editor.getByTestId('server-save').click()
    const detail = page.getByTestId('studio-server')
    await saved(detail).toHaveAttribute('data-server', server)
    const stored = async () => (await seed.get('/api/mcp/servers')).servers.find((one) => one.id === server)
    expect(await stored()).toMatchObject({ command, args })

    const offers = detail.getByTestId('server-tools').locator('[data-equipment]')
    await saved(offers).toHaveText(['Look up word', 'Count letters'])
    await expect(offers.first().locator('.equip-line')).toHaveAttribute('title', 'look_up_word - Finds what a word means\nOne word at a time')
    await expect(detail.getByTestId('server-state')).toHaveText('Ready')

    await detail.getByTestId('library-agents-add').click()
    await page.getByTestId(`pick-agent-${agent}`).click()
    await saved(holders(detail)).toHaveText([`Kit agent ${id}`])
    const carried = async () => (await seed.get(`/api/registry/roster/${agent}`)).harness?.mcp ?? []
    expect(await carried()).toEqual([server])

    // 이름만 고친 저장은 명령을 한 글자도 바꾸지 않는다
    await detail.getByTestId('server-edit').click()
    await box(editor, 'Server name').fill(`Kit dictionary ${id}`)
    await editor.getByTestId('server-save').click()
    await saved(detail.getByRole('heading', { level: 2, name: `Kit dictionary ${id}`, exact: true })).toBeVisible()
    expect(await stored()).toMatchObject({ id: server, name: `Kit dictionary ${id}`, command, args })

    // 끄면 새로 붙일 수 없고, 이미 든 에이전트는 남아 여기서 뗄 수 있다
    await detail.getByRole('switch', { name: `Turn off Kit dictionary ${id}` }).click()
    await saved(detail.getByTestId('server-state')).toHaveText('Off')
    expect((await stored()).enabled).toBe(false)
    await expect(detail.getByTestId('library-agents')).toContainText('Turned off')
    await expect(detail.getByTestId('library-agents-add')).toHaveCount(0)
    await expect(holders(detail)).toHaveText([`Kit agent ${id}`])
    await expect(detail.getByTestId('server-check')).toBeDisabled()
    await expect(detail.getByTestId('server-check')).toHaveAttribute('title', 'Turn it on first')
    await detail.getByRole('switch', { name: `Turn on Kit dictionary ${id}` }).click()
    await saved(detail.getByTestId('server-state')).toHaveText('Ready')
    await expect(detail.getByTestId('library-agents-add')).toBeVisible()

    await detail.getByTestId('server-more').click()
    await page.getByTestId('server-delete').click()
    await expect(ask(page).getByRole('heading')).toHaveText(`Delete Kit dictionary ${id}?`)
    await expect(ask(page)).toContainText('One agent loses its tools.')
    await answer(page, 'Delete')
    await saved(toast(page)).toHaveText(`Deleted Kit dictionary ${id}`)
    await expect(page.getByTestId('studio-apps')).toBeVisible()
    await saved(row(page, 'custom-mcp-row', server)).toHaveCount(0)
    expect(await stored()).toBeUndefined()
    expect(await carried()).toEqual([])
  })

  test('a tool can stand for one tool of a custom MCP server: the server says which it has, and its page leads back to the server', async ({ page }, testInfo) => {
    const id = uid()
    const [server, tool] = [`e2e-srv-${id}`, 'look_up_word']
    await seed.server(server, `Kit words ${id}`, wordServer(testInfo))
    await openReal(page, 'tools')
    await page.getByTestId('studio-tools-new').click()
    const editor = page.getByTestId('tool-editor')
    await editor.getByTestId('tool-type').getByRole('radio', { name: 'MCP', exact: true }).click()
    await editor.getByTestId('tool-save').click()
    const choice = (name) => editor.getByRole('combobox', { name, exact: true })
    await expect(choice('Server')).toHaveAccessibleDescription('Pick a server')
    await choice('Server').selectOption({ label: `Kit words ${id}` })
    await saved(choice('Tool').getByRole('option')).toHaveText(['Choose a tool', 'Look up word', 'Count letters'])
    await expect(choice('Tool')).toHaveAccessibleDescription('Pick a tool')
    // 고른 툴의 이름과 설명이 빈 칸을 채운다 - 사람이 적은 이름은 덮지 않는다
    await box(editor, 'Tool name').fill(`Kit lookup ${id}`)
    await choice('Tool').selectOption({ label: 'Look up word' })
    await expect(box(editor, 'Tool name')).toHaveValue(`Kit lookup ${id}`)
    await expect(box(editor, 'Description')).toHaveValue('Finds what a word means')
    seed.keep('tools', `kit_lookup_${id}`)
    await editor.getByTestId('tool-save').click()

    const detail = page.getByTestId('studio-tool')
    await saved(detail).toHaveAttribute('data-tool', `kit_lookup_${id}`)
    expect(await seed.get(`/api/studio/tools/kit_lookup_${id}`)).toMatchObject({ operation: 'mcp', serverId: server, toolName: tool, expression: '' })
    await expect(detail.getByTestId('tool-try')).toHaveCount(0)             // 이런 도구는 그 서버를 쥔 에이전트의 대화에서만 돈다
    await detail.getByTestId('tool-source').getByRole('button', { name: `Kit words ${id}`, exact: true }).click()
    await expect(studio(page)).toHaveAttribute('data-mode', 'apps')
    await saved(page.getByTestId('studio-server')).toHaveAttribute('data-server', server)
  })

  test('a skill is made and edited on its page, an unsaved change asks first, and an agent takes it from there', async ({ page }) => {
    const id = uid()
    const [agent, skill, other] = [`e2e-kit-${id}`, `kit_check_${id}`, `e2e_other_${id}`]
    await seed.agent(agent, `Kit agent ${id}`)
    await seed.skill(other, `Kit other ${id}`)
    seed.keep('skills', skill)
    await openReal(page, 'skills')
    await page.getByTestId('repository-new').click()
    const editor = page.getByTestId('skill-editor')
    await expect(box(editor, 'Title')).toBeFocused()
    await expect(editor.getByTestId('skill-save')).toBeDisabled()                  // 이름이 없으면 파일도 없다
    await box(editor, 'Title').fill(`Kit check ${id}`)
    await saved(editor.getByTestId('skill-check')).toHaveText(/^Saves as a draft — /)
    for (const [name, text] of [['Description', 'Checks one page'], ['When to use', 'Before it goes out'], ['Task', 'Find what is wrong.'], ['Procedure', '1. Read it once.'], ['Checks', '- Every line was read']]) {
      await box(editor, name).fill(text)
    }
    await saved(editor.getByTestId('skill-check')).toHaveText('Ready')
    await editor.getByTestId('skill-save').click()
    await saved(toast(page)).toHaveText(`Saved Kit check ${id}`)
    const detail = page.getByTestId('skill-detail')
    await expect(detail).toHaveAttribute('data-skill', skill)
    await expect(detail.getByTestId('skill-part-procedure')).toContainText('Read it once.')

    await detail.getByRole('button', { name: 'Edit', exact: true }).click()
    await box(editor, 'Procedure').fill('1. Read it twice.')
    const leave = () => page.getByTestId(`skill-row-${other}`).click()
    await leave()
    await expect(ask(page).getByRole('heading')).toHaveText('Discard unsaved changes?')
    await answer(page, 'Cancel')
    await expect(box(editor, 'Procedure')).toHaveValue('1. Read it twice.')
    await editor.getByTestId('skill-save').click()
    await saved(detail.getByTestId('skill-part-procedure')).toContainText('Read it twice.')
    expect((await seed.get(`/api/skills/${skill}`)).parts.procedure).toContain('Read it twice.')

    await detail.getByRole('button', { name: 'Edit', exact: true }).click()
    await box(editor, 'Procedure').fill('1. Never saved.')
    await leave()
    await answer(page, 'Discard')
    await saved(detail).toHaveAttribute('data-skill', other)
    expect((await seed.get(`/api/skills/${skill}`)).parts.procedure).toContain('Read it twice.')

    await page.getByTestId(`skill-row-${skill}`).click()
    await saved(detail).toHaveAttribute('data-skill', skill)
    await detail.getByTestId('library-agents-add').click()
    await page.getByTestId(`pick-agent-${agent}`).click()
    await saved(holders(detail)).toHaveText([`Kit agent ${id}`])
    const carried = async () => (await seed.get(`/api/registry/roster/${agent}`)).harness?.skills ?? []
    expect(await carried()).toEqual([`${skill}.md`])
    await holders(detail).hover()
    await detail.getByRole('button', { name: `Remove from Kit agent ${id}`, exact: true }).click()
    await saved(holders(detail)).toHaveCount(0)
    expect(await carried()).toEqual([])
  })
})

test.describe('with a stubbed library', () => {
  const isPath = (path) => (url) => url.pathname === path
  const TOOL = /^\/api\/studio\/tools\/([a-z0-9_]+)$/
  const EMPTY = { '/api/evals': { evals: [] }, '/api/repository-bundles': { bundles: [] }, '/api/platform-agents': { agents: [] } }
  const many = (count) => Array.from({ length: count }, (_, i) => ({ ...TOOLS[1], id: `kit_${i}`, name: `Kit ${i}`, description: `Number ${i}` }))
  const server = (id, name, extra) => ({ ...SERVERS[1], id, name, notes: '', ...extra })

  /**
   * 로스터와 도서관을 지어낸 답으로 건다. 답은 `world` 의 배열을 그대로 싣는다 - 시험이 그 배열을 고치면 다음 읽기부터 새 답이다(다른 창이나 대화가 바꾼 것과 같다).
   * 쓰기는 `world.writes` 에 `[메서드, 경로, 본문]` 으로 남고 서버 띄워 보기는 `world.offers` 로 답한다
   */
  async function stub(page, { roster = HUB_ROSTER, tools = TOOLS, servers = SERVERS, mcp = true } = {}) {
    const world = { roster: [...roster], tools: structuredClone(tools), servers: structuredClone(servers), offers: { ok: true, error: '', tools: [] }, probes: 0, writes: [] }
    const writing = (path, method, reply) => page.route(isPath(path), (route) => {
      const request = route.request()
      if (request.method() !== method) return route.fallback()
      world.writes.push([method, path, request.postDataJSON()])
      return route.fulfill({ json: reply(request.postDataJSON()) })
    })
    await stubAgentsTab(page, { roster: world.roster, statuses: HUB_STATUSES })
    await stubPictures(page)
    await stubTeams(page, [])
    await stubLibrary(page, { skills: [], tools: world.tools, servers: world.servers })
    for (const [path, json] of Object.entries(EMPTY)) await page.route(isPath(path), (route) => (route.request().method() === 'GET' ? route.fulfill({ json }) : route.fallback()))
    // 도구 하나의 글(`expression`)은 목록에 없고 이 읽기에만 있다
    await page.route((url) => TOOL.test(url.pathname), (route) => {
      const found = world.tools.find((one) => one.id === TOOL.exec(new URL(route.request().url()).pathname)[1])
      return found ? route.fulfill({ json: { expression: 'Value: {{value}}', ...found } }) : route.fulfill({ status: 404, json: { detail: 'Studio tool not found' } })
    })
    await writing('/api/studio/tools', 'POST', (body) => { const made = { ...TOOLS[1], ...body, parameters: ['json'], attachedAgentIds: [] }; world.tools.push(made); return made })
    await writing('/api/mcp/servers', 'POST', (body) => { const made = { ...SERVERS[1], ...body }; world.servers.push(made); return { server: made, servers: world.servers } })
    await writing('/api/settings/api-keys', 'PUT', (body) => {
      for (const one of world.servers) {
        for (const secret of one.secrets) if (body.keys[secret.env]) secret.configured = true
        if (one.secrets.length) one.connectable = one.secrets.every((secret) => secret.configured)
      }
      return {}
    })
    await page.route(isPath('/api/mcp/servers/probe'), (route) => { world.probes += 1; return route.fulfill({ json: world.offers }) })
    if (!mcp) await page.route('**/api/settings', (route) => (route.request().method() === 'GET' ? route.fulfill({ json: { features: { mcp: false, del: false }, design_assistant: { enabled: false } } }) : route.fallback()))
    return world
  }

  async function enter(page, view) {
    await openAgents(page)
    await openStudio(page)
    await openView(page, view)
  }

  /** 그 읽기를 붙잡아 둔다. 돌려주는 함수가 붙잡은 읽기를 놓고, 그 뒤로는 받은 답(`status`)을 낸다 - 없으면 지어 둔 답이다 */
  async function hold(page, path) {
    let status = 0
    let release
    const held = new Promise((done) => { release = done })
    await page.route(isPath(path), async (route) => {
      if (route.request().method() !== 'GET') return route.fallback()
      await held
      return status ? route.fulfill({ status, json: { detail: 'down' } }) : route.fallback()
    })
    return (next = 0) => { status = next; release() }
  }

  /** 팔레트를 열고 찾는다. 열려 있으면 그 칸에서 이어 찾는다 - ⌘K 는 열린 팔레트를 닫는다 */
  const palette = async (page, words, id) => {
    const input = page.getByTestId('palette-input')
    if (!(await input.isVisible())) await page.keyboard.press('Control+k')
    await input.fill(words)
    return page.locator(`[data-testid="palette-item"][data-item-id="action:${id}"]`)
  }
  const retry = (scope) => scope.getByRole('button', { name: 'Retry', exact: true })
  const servers = (page) => page.getByTestId('custom-mcp-row')
  const openServer = async (page, id) => {
    await row(page, 'custom-mcp-row', id).getByRole('button').click()
    await expect(page.getByTestId('studio-server')).toHaveAttribute('data-server', id)
    return page.getByTestId('studio-server')
  }

  test('every empty library says so in one line with the way to make the first one, and leaving an untouched editor asks nothing', async ({ page }) => {
    await stub(page, { tools: [], servers: [] })
    await enter(page, 'tools')
    const start = page.getByTestId('studio-tools-empty')
    await expect(start.getByRole('heading')).toHaveText('No tools yet')
    await expect(start.locator('.starter')).toHaveText(STARTERS.map((one) => `${one.name}${one.description}`))
    await expect(page.getByTestId('studio-tools').locator('.split-nav')).toHaveCount(0)          // 고를 것이 없으면 목록 칸도 없다
    const cancel = (id) => page.getByTestId(id).getByRole('button', { name: 'Cancel', exact: true }).click()
    await start.getByRole('button', { name: 'New tool', exact: true }).click()
    await expect(box(page.getByTestId('tool-editor'), 'Tool name')).toBeFocused()
    await cancel('tool-editor')
    await expect(start).toBeVisible()

    await openView(page, 'skills')
    for (const [view, empty, title, make, editor] of [
      ['skills', 'skills-empty', 'No skills yet', 'New skill', 'skill-editor'], ['evals', 'evals-empty', 'No evals yet', 'New eval', 'eval-editor'], ['bundles', 'bundles-empty', 'No bundles yet', 'New bundle', 'bundle-editor']]) {
      await page.getByTestId(`repository-view-${view}`).click()
      const lead = page.getByTestId(empty)
      await expect(lead.getByRole('heading')).toHaveText(title)
      await lead.getByRole('button', { name: make, exact: true }).click()
      await cancel(editor)
      await expect(lead, view).toBeVisible()
    }

    await openView(page, 'apps')
    await page.getByTestId('apps-view-custom').click()
    await expect(page.getByTestId('custom-mcp-empty')).toContainText('No custom MCP yet')
    await page.getByTestId('custom-mcp-new').click()
    await expect(box(page.getByTestId('server-editor'), 'Server name')).toBeFocused()
    await cancel('server-editor')
    await expect(page.getByTestId('custom-mcp-empty')).toBeVisible()
    await expect(ask(page)).toHaveCount(0)
  })

  test('a starter fills the editor in, and saving it makes exactly that tool', async ({ page }) => {
    const world = await stub(page, { tools: [] })
    await enter(page, 'tools')
    const editor = page.getByTestId('tool-editor')
    await page.getByTestId('tool-starter-email').click()
    const [email, json] = [STARTERS[0], STARTERS.at(-1)]
    await expect(box(editor, 'Tool name')).toHaveValue(email.name)
    await expect(box(editor, 'Description')).toHaveValue(email.description)
    await expect(box(editor, 'Template')).toHaveValue(email.expression)
    await expect(editor.getByTestId('tool-inputs')).toHaveText('The agent fills in Subject, Name, Message, Sender')
    await editor.getByRole('button', { name: 'Cancel', exact: true }).click()                      // 시작 글은 사람이 친 것이 아니라 묻지 않는다
    await expect(ask(page)).toHaveCount(0)

    await page.getByTestId('tool-starter-json').click()
    await expect(editor.getByRole('radio', { name: 'JSON', exact: true })).toHaveAttribute('aria-checked', 'true')
    await expect(box(editor, 'JSON pointer')).toHaveValue(json.expression)
    await editor.getByTestId('tool-save').click()
    await expect(page.getByTestId('studio-tool')).toHaveAttribute('data-tool', 'json_value')
    await expect(row(page, 'studio-tools-row', 'json_value').locator('.list-row-title')).toHaveText('JSON value')
    expect(world.writes).toEqual([['POST', '/api/studio/tools', { id: 'json_value', name: json.name, description: json.description, icon: json.icon, operation: 'json_pointer', expression: json.expression, serverId: null, toolName: null }]])
  })

  test('⌘K leads to the tools and to the custom MCP list', async ({ page }) => {
    await stub(page)
    await openAgents(page)
    await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
    await (await palette(page, 'open tools', 'studio-tools')).click()
    await expect(studio(page)).toHaveAttribute('data-mode', 'tools')
    await expect(page.getByTestId('studio-tools-row')).toHaveCount(TOOLS.length)
    await (await palette(page, 'open custom mcp', 'studio-mcp')).click()
    await expect(studio(page)).toHaveAttribute('data-mode', 'apps')
    await expect(page.getByTestId('apps-view-custom')).toHaveAttribute('aria-checked', 'true')
    await expect(servers(page)).toHaveCount(SERVERS.length)
  })

  test('⌘K › Open custom MCP shows the list also when a server was left open', async ({ page }) => {
    await stub(page)
    await enter(page, 'apps')
    await page.getByTestId('apps-view-custom').click()
    await openServer(page, 'sentry')
    await openAgentHub(page)
    await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
    await (await palette(page, 'open custom mcp', 'studio-mcp')).click()
    await expect(page.getByTestId('studio-server')).toHaveCount(0)
    await expect(servers(page)).toHaveCount(SERVERS.length)
    await expect(servers(page).first()).toBeVisible()
  })

  test('an install without MCP has no Apps view, no way to it and no MCP tool', async ({ page }) => {
    await stub(page, { mcp: false })
    await enter(page, 'tools')
    await expect(studio(page).getByTestId('studio-views').getByRole('radio')).toHaveText(['Workflows', 'Agents', 'Tools', 'Skills'])
    await page.getByTestId('studio-tools-new').click()
    await expect(page.getByTestId('tool-type').getByRole('radio')).toHaveText(['Text', 'JSON', 'Decision'])
    await expect(await palette(page, 'open custom mcp', 'studio-mcp')).toHaveCount(0)
    await expect(await palette(page, 'open tools', 'studio-tools')).toHaveCount(1)                  // 앞 줄이 없는 것은 팔레트가 비어서가 아니다
  })

  test('Add to agent tells loading and failing from having none, and offers only the agents that can hold a tool', async ({ page }) => {
    const more = [specialized('shipped', 'Shipped helper', 'claude', undefined, { source: 'builtin' }), specialized('second-seat', 'Second seat', 'claude', undefined, { account: 'work' })]
    const world = await stub(page, { roster: [...HUB_ROSTER, ...more] })
    const release = await hold(page, '/api/registry/roster')
    await enter(page, 'tools')
    const detail = page.getByTestId('studio-tool')
    await expect(detail).toHaveAttribute('data-tool', TOOLS[0].id)
    await detail.getByTestId('library-agents-add').click()
    const picker = page.getByTestId('agent-picker')
    await expect(picker.getByText('Loading agents', { exact: true })).toBeVisible()
    release(500)
    await expect(said(picker)).toHaveText("Couldn't load the agents")
    await expect(picker.getByText('No specialized agents yet')).toHaveCount(0)
    release()
    await retry(picker).click()

    // 기본 에이전트 · 설치에 든 것 · 둘째 계정의 자리는 도구를 쥐지 못해 고르기 창에 없다. 여섯이면 찾기 칸도 없다
    await expect(picker.locator('.pick-name')).toHaveText(SPECIALIZED.map((agent) => agent.name))
    await expect(picker.getByRole('searchbox')).toHaveCount(0)
    await expect(picker.getByTestId('pick-agent-code-reviewer')).toHaveAttribute('aria-pressed', 'true')
    await expect(picker.getByTestId('pick-agent-code-reviewer')).toBeDisabled()
    await page.keyboard.press('Escape')
    await expect(picker).toHaveCount(0)
    await expect(detail.getByTestId('library-agents-add')).toBeFocused()

    // 여덟부터는 찾기 칸에서 시작한다
    world.roster.push(specialized('night-shift', '야간 담당', 'codex'), specialized('planner', 'Trip planner', 'kimi'))
    await openAgentHub(page)
    await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
    await (await palette(page, 'open tools', 'studio-tools')).click()
    await detail.getByTestId('library-agents-add').click()
    await expect(picker.locator('.pick-row')).toHaveCount(8)
    await expect(picker.getByRole('searchbox', { name: 'Search agents' })).toBeFocused()
    await page.keyboard.type('담당')
    await expect(picker.locator('.pick-name')).toHaveText(['시장 조사 담당', '야간 담당'])
    await picker.getByRole('searchbox').fill('zebra')
    await expect(picker).toContainText('No agent matches “zebra”')
  })

  test('with no specialized agent the picker leads to Agent Hub', async ({ page }) => {
    await stub(page, { roster: HUB_ROSTER.filter((agent) => agent.agent_class === 'base'), tools: [{ ...TOOLS[1] }] })
    await enter(page, 'tools')
    await page.getByTestId('library-agents-add').click()
    const picker = page.getByTestId('agent-picker')
    await expect(picker).toContainText('No specialized agents yet')
    await picker.getByRole('button', { name: 'Open Agent Hub', exact: true }).click()
    await expect(picker).toHaveCount(0)
    await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
  })

  test('the tool list says when it is loading or could not be read, finds by any word, moves by arrow keys and remembers the pick', async ({ page }) => {
    await stub(page, { tools: [...TOOLS, ...many(5)] })
    const releaseList = await hold(page, '/api/studio/tools')
    const releaseTool = await hold(page, '/api/studio/tools/unit_convert')
    await enter(page, 'tools')
    const view = page.getByTestId('studio-tools')
    await expect(view.getByText('Loading tools', { exact: true })).toBeVisible()
    await expect(page.getByTestId('studio-tools-empty')).toHaveCount(0)
    releaseList(500)
    await expect(said(view)).toHaveText("Couldn't load the tools")
    releaseList()
    await retry(view).click()
    const rows = page.getByTestId('studio-tools-row')
    await expect(rows).toHaveCount(8)
    const detail = page.getByTestId('studio-tool')
    await expect(detail).toHaveAttribute('data-tool', TOOLS[0].id)                                    // 넓은 창은 첫 도구가 열려 있다

    // 화살표는 줄의 단추를 옮겨 다니고 양 끝이 이어진다
    const button = (index) => rows.nth(index).getByRole('button')
    await button(0).focus()
    await page.keyboard.press('ArrowUp')
    await expect(button(7)).toBeFocused()
    await page.keyboard.press('ArrowDown')
    await page.keyboard.press('ArrowDown')
    await expect(button(1)).toBeFocused()
    await page.keyboard.press('Enter')
    await expect(rows.nth(1)).toHaveAttribute('aria-current', 'true')
    await expect(view.getByText('Loading tool', { exact: true })).toBeVisible()
    releaseTool(500)
    await expect(said(view)).toHaveText("Couldn't open the tool")
    releaseTool()
    await retry(view).click()
    await expect(detail).toHaveAttribute('data-tool', 'unit_convert')

    const search = view.getByRole('searchbox', { name: 'Search tools' })
    await search.fill('converts UNIT')                                                                // 낱말의 차례와 대소문자를 가리지 않는다
    await expect(rows.locator('.list-row-title')).toHaveText(['Unit converter'])
    await search.fill('zebra')
    await expect(rows).toHaveCount(0)
    await expect(view.getByText('No matches', { exact: true })).toBeVisible()
    await expect(detail).toHaveAttribute('data-tool', 'unit_convert')                                 // 찾는 동안 열어 둔 것은 그대로다
    await enter(page, 'tools')
    await expect(detail).toHaveAttribute('data-tool', 'unit_convert')
    await expect(rows.nth(1)).toHaveAttribute('aria-current', 'true')
  })

  // 목록은 다른 창과 대화의 에이전트도 바꾼다. 쓰던 글은 그 도구의 편집기에 남아야 한다 - 말없이 다른 도구의 편집기로 바뀌면 글을 잃고 엉뚱한 도구를 고치게 된다
  for (const [name, change] of [
    ['a new tool sorts before it', (tools) => tools.unshift({ ...TOOLS[1], id: 'a_first', name: 'A first' })],
    ['it is deleted elsewhere', (tools) => tools.shift()],
  ]) {
    test(`a draft stays in its own editor when ${name}`, async ({ page }) => {
      const world = await stub(page)
      await enter(page, 'tools')
      await expect(page.getByTestId('studio-tool')).toHaveAttribute('data-tool', TOOLS[0].id)        // 누르지 않아도 열려 있는 첫 도구다
      await page.getByTestId('tool-edit').click()
      const editor = page.getByTestId('tool-editor')
      await box(editor, 'Template').fill('A long text of mine {{diff}}')
      change(world.tools)
      const reread = page.waitForResponse((response) => isPath('/api/studio/tools')(new URL(response.url())))
      await openView(page, 'skills')
      await openView(page, 'tools')
      await reread
      await expect(page.getByTestId('studio-tools-row')).toHaveCount(world.tools.length)
      await expect(box(editor, 'Tool name')).toHaveValue(TOOLS[0].name)
      await expect(box(editor, 'Template')).toHaveValue('A long text of mine {{diff}}')
    })
  }

  test('each custom MCP server says what keeps it from working, and Connected holds only the ones that work', async ({ page }) => {
    const more = [server('region', 'Region data', { env: { DATA_REGION: 'eu' } }), server('broken', 'Broken server', { connectable: false, reason: 'spawn parts-server ENOENT' }),
      server('two_keys', 'Two keys', { connectable: false, secret_env: ['A_KEY', 'B_KEY'], secrets: [{ env: 'A_KEY', configured: false }, { env: 'B_KEY', configured: false }] })]
    await stub(page, { servers: [...SERVERS, ...more] })
    await enter(page, 'apps')
    await page.getByTestId('apps-view-custom').click()
    // 되는 서버는 말이 없다. 이름이 아는 앱의 것인 서버는 그 앱의 이름으로 선다
    await expect(servers(page)).toHaveText(['SentryErrors from production', 'Data warehouseRead-only SQL', 'Mail archiveSearch old mailNeeds a key', 'Old wikiRead-only pagesOff', 'Web indexSearch the web',
      'Region datanpx -y warehouse', "Broken servernpx -y warehouseCan't connect", 'Two keysnpx -y warehouseNeeds keys'])
    await expect(row(page, 'custom-mcp-row', 'broken').getByTitle('spawn parts-server ENOENT')).toHaveText("Can't connect")
    await expect(row(page, 'custom-mcp-row', 'two_keys').getByTitle('A_KEY, B_KEY')).toHaveText('Needs keys')
    await page.getByTestId('apps-view-connected').click()
    await expect(servers(page).getByRole('button')).toHaveText(['Sentry', 'Data warehouse', 'Web index', 'Region data'], { timeout: 20_000 })      // 앱 목록은 진짜 서버에서 읽는다
    await studio(page).getByRole('searchbox', { name: 'Search apps' }).fill('PAGES wiki')
    await expect(servers(page).getByRole('button')).toHaveText(['Old wiki'])

    await page.getByTestId('apps-view-custom').click()
    for (const [id, word, note] of [['sentry', 'Ready', ''], ['mail', 'Needs a key', 'Needs a secret. Works in teams'], ['old_wiki', 'Off', 'Turned off'], ['web_index', 'Ready', 'Remote server. Works in teams'],
      ['region', 'Ready', 'Uses variables. Works in teams'], ['broken', "Can't connect", '']]) {
      const detail = await openServer(page, id)
      await expect(detail.getByTestId('server-state'), id).toHaveText(word)
      // 붙일 수 없는 서버는 까닭이 서고 더하기가 없다 - 붙일 수 있으면 그 반대다
      await expect(detail.getByTestId('library-agents').locator('.board-text'), id).toHaveText(note ? [note] : [])
      await expect(detail.getByTestId('library-agents-add'), id).toHaveCount(note ? 0 : 1)
      await detail.getByRole('button', { name: 'Back to the list', exact: true }).click()
      await expect(page.getByTestId('studio-apps')).toBeVisible()
    }
    const remote = await openServer(page, 'web_index')
    await expect(remote.getByTestId('server-connection').locator('.library-fact')).toHaveText(['Addresshttps://index.example.test/mcp'])
  })

  test('a server that is still being checked turns to its state by itself', async ({ page }) => {
    const world = await stub(page, { servers: [server('slow', 'Slow server', { transport: 'http', url: 'https://slow.example.test/mcp', connectable: false, checking: true })] })
    await enter(page, 'apps')
    await page.getByTestId('apps-view-custom').click()
    await expect(servers(page)).toHaveText(['Slow serverslow.example.testChecking'])
    Object.assign(world.servers[0], { checking: false, connectable: true })
    await expect(servers(page)).toHaveText(['Slow serverslow.example.test'])
  })

  test('the server list says when it is loading or could not be read', async ({ page }) => {
    await stub(page)
    const release = await hold(page, '/api/mcp/servers')
    await enter(page, 'apps')
    await page.getByTestId('apps-view-custom').click()
    const apps = page.getByTestId('studio-apps')
    await expect(apps.getByText('Loading servers', { exact: true })).toHaveCount(1)
    await expect(page.getByTestId('custom-mcp-empty')).toHaveCount(0)
    release(500)
    await expect(said(apps)).toHaveText("Couldn't load the MCP servers")
    await expect(page.getByTestId('custom-mcp-empty')).toHaveCount(0)
    release()
    await retry(apps).click()
    await expect(servers(page)).toHaveCount(SERVERS.length)
  })

  test('Show tools lists what a server offers, folds a long list, and says when it has none or does not start', async ({ page }) => {
    const world = await stub(page)
    await enter(page, 'apps')
    await page.getByTestId('apps-view-custom').click()
    let detail = await openServer(page, 'sentry')
    expect(world.probes).toBe(0)                                                                       // 여는 것만으로 남의 프로그램을 띄우지 않는다
    world.offers = { ok: false, error: 'spawn npx ENOENT', tools: [] }
    await detail.getByTestId('server-check').click()
    const offers = detail.getByTestId('server-tools')
    await expect(said(offers)).toHaveText("Couldn't start it")
    await offers.getByText('Details', { exact: true }).click()
    await expect(offers.getByRole('alert')).toContainText('spawn npx ENOENT')
    world.offers = { ok: true, error: '', tools: Array.from({ length: 14 }, (_, i) => ({ name: `list_part_${i}`, description: i ? '' : 'Lists one part' })) }
    await retry(offers).click()
    await expect(offers.locator('[data-equipment]')).toHaveCount(11)
    await expect(offers.locator('[data-equipment]').first()).toHaveText('List part 0')
    await expect(offers.locator('.equip-line').first()).toHaveAttribute('title', 'list_part_0 - Lists one part')
    await offers.getByRole('button', { name: '3 more', exact: true }).click()
    await expect(offers.locator('[data-equipment]')).toHaveCount(14)
    await expect(offers.getByRole('button', { name: /more$/ })).toHaveCount(0)
    expect(world.probes).toBe(2)

    // 한 번 읽은 답은 다녀와도 남아 있다
    await detail.getByRole('button', { name: 'Back to the list', exact: true }).click()
    detail = await openServer(page, 'sentry')
    await expect(offers.locator('[data-equipment]')).toHaveCount(11)
    expect(world.probes).toBe(2)
    await detail.getByRole('button', { name: 'Back to the list', exact: true }).click()
    detail = await openServer(page, 'warehouse')
    world.offers = { ok: true, error: '', tools: [] }
    await detail.getByTestId('server-check').click()
    await expect(offers).toContainText('It offers no tools')
  })

  test('a missing key is saved on the page of its server: a bad one says why, the value is sent once and never shown', async ({ page }) => {
    const world = await stub(page)
    await enter(page, 'apps')
    await page.getByTestId('apps-view-custom').click()
    const detail = await openServer(page, 'mail')
    const key = detail.getByTestId('server-keys').locator('[data-secret="MAIL_TOKEN"]')
    await expect(key).toHaveText('MAIL_TOKENMissingAdd')
    await key.getByRole('button', { name: 'Add', exact: true }).click()
    const field = key.getByLabel('MAIL_TOKEN value', { exact: true })
    await expect(field).toHaveAttribute('type', 'password')
    const save = key.getByRole('button', { name: 'Save', exact: true })
    for (const [text, why] of [['', 'Paste a key first'], ['short', 'MCP tokens need at least 8 characters'], ['two words here', 'Paste the key on one line, without spaces']]) {
      await field.fill(text)
      await save.click()
      await expect(key.getByRole('alert')).toHaveText(why)
    }
    expect(world.writes).toEqual([])
    const value = 'nck_FAKE_mail_token_value'
    await field.fill(value)
    await save.click()
    await expect(key).toHaveText('MAIL_TOKENSavedReplace')
    await expect(detail.getByTestId('server-state')).toHaveText('Ready')
    expect(world.writes).toEqual([['PUT', '/api/settings/api-keys', { keys: { MAIL_TOKEN: value }, store: 'keyring' }]])
    expect(await page.content()).not.toContain(value)
  })

  test('the key row works by keyboard: Add leads into the field and Cancel leads back', async ({ page }) => {
    await stub(page)
    await enter(page, 'apps')
    await page.getByTestId('apps-view-custom').click()
    const key = (await openServer(page, 'mail')).getByTestId('server-keys').locator('[data-secret="MAIL_TOKEN"]')
    const add = key.getByRole('button', { name: 'Add', exact: true })
    await add.press('Enter')
    await expect(key.getByLabel('MAIL_TOKEN value', { exact: true })).toBeFocused()
    await key.getByRole('button', { name: 'Cancel', exact: true }).press('Enter')
    await expect(add).toBeFocused()
  })

  test('a new server names every field that is empty or wrong, and sends only what it needs', async ({ page }) => {
    const world = await stub(page, { servers: [] })
    await enter(page, 'apps')
    const editor = await newServer(page)
    const save = editor.getByTestId('server-save')
    const why = (name, reason) => expect(box(editor, name)).toHaveAccessibleDescription(reason)
    await save.click()
    await why('Server name', 'Name the server')
    await why('Command', 'Write the command that starts it')
    await editor.getByTestId('server-way').getByRole('radio', { name: 'Web address', exact: true }).click()
    await expect(box(editor, 'Command')).toHaveCount(0)
    await expect(box(editor, 'Folder')).toHaveCount(0)
    await why('Web address', 'Start with https://')
    await box(editor, 'Web address').fill('ftp://index.example.test')
    await why('Web address', 'Start with https://')
    await box(editor, 'Web address').fill(' https://index.example.test/mcp ')
    await box(editor, 'Server name').fill('Search index')

    // 변수의 이름은 치는 대로 대문자가 된다. 까닭은 틀린 그 줄에만 선다
    const variables = editor.getByTestId('server-variables')
    const add = variables.getByRole('button', { name: 'Add variable', exact: true })
    for (const [index, name, value] of [[1, 'index-region', 'eu'], [2, '1st', 'x'], [3, 'INDEX_REGION', 'us']]) {
      await add.click()
      await box(variables, `Variable ${index} name`).fill(name)
      await box(variables, `Variable ${index} value`).fill(value)
    }
    await expect(box(variables, 'Variable 1 name')).toHaveValue('INDEX_REGION')
    await expect(variables.getByRole('alert')).toHaveText(['Use capital letters, digits and _', 'This name is already used'])
    await save.click()
    expect(world.writes).toEqual([])
    await variables.getByRole('button', { name: 'Remove variable 3', exact: true }).click()
    await box(variables, 'Variable 2 name').fill('INDEX_LIMIT')
    await expect(editor.getByRole('alert')).toHaveCount(0)
    await add.click()                                                                                  // 비워 둔 줄은 없는 줄이다
    await save.click()
    await expect(page.getByTestId('studio-server')).toHaveAttribute('data-server', 'search-index')
    expect(world.writes).toEqual([['POST', '/api/mcp/servers', { id: 'search-index', name: 'Search index', transport: 'http', enabled: true, notes: '', url: 'https://index.example.test/mcp', headers: {},
      env: { INDEX_REGION: 'eu', INDEX_LIMIT: 'x' }, secret_env: [] }]])
  })

  test('an unsaved server, also one with nothing but a typed key, stays through a look at another view and asks before it goes', async ({ page }) => {
    const world = await stub(page)
    await enter(page, 'apps')
    await page.getByTestId('apps-view-custom').click()
    const detail = await openServer(page, 'mail')
    await detail.getByTestId('server-edit').click()
    const editor = page.getByTestId('server-editor')
    const key = editor.getByLabel('Variable 1 value', { exact: true })
    await key.fill('nck_FAKE_typed_only')
    await openView(page, 'tools')
    await openView(page, 'apps')
    await expect(key).toHaveValue('nck_FAKE_typed_only')
    for (const leave of [() => page.getByTestId('studio-close').click(), () => editor.getByRole('button', { name: 'Back to the list', exact: true }).click(), () => editor.getByRole('button', { name: 'Cancel', exact: true }).click()]) {
      await leave()
      await expect(ask(page).getByRole('heading')).toHaveText('Discard unsaved changes?')
      await answer(page, 'Cancel')
      await expect(key).toHaveValue('nck_FAKE_typed_only')
    }
    await editor.getByRole('button', { name: 'Cancel', exact: true }).click()
    await answer(page, 'Discard')
    await expect(detail).toHaveAttribute('data-server', 'mail')
    expect(world.writes).toEqual([])
  })

  test('a narrow window shows the list or the page with a way back, and long names do not make it wider', async ({ page }) => {
    const long = 'A tool whose name keeps going until it cannot fit on one line of a narrow window'
    await page.setViewportSize({ width: 700, height: 800 })
    await stub(page, { tools: [{ ...TOOLS[0], name: long, description: `${long}. ${long}` }, { ...TOOLS[1], name: '아주길고띄어쓰기가하나도없는한글도구이름'.repeat(4) }] })
    await enter(page, 'tools')
    const list = page.getByTestId('studio-tools-list')
    const detail = page.getByTestId('studio-tool')
    const editor = page.getByTestId('tool-editor')
    const back = (scope) => scope.getByRole('button', { name: 'Back to the list', exact: true })
    const fits = async (where) => {
      for (const width of [700, 420]) {
        await page.setViewportSize({ width, height: 800 })
        const spill = await studio(page).evaluate((el) => [document.documentElement.scrollWidth - window.innerWidth, ...[...el.querySelectorAll('.detail, .split-nav, .canvas')].map((box) => box.scrollWidth - box.clientWidth)])
        expect(Math.max(...spill), `${where} at ${width}`).toBeLessThanOrEqual(0)
      }
    }
    await expect(list).toBeVisible()
    await expect(detail).toBeHidden()
    await fits('list')
    for (const id of [TOOLS[1].id, TOOLS[0].id]) {
      await row(page, 'studio-tools-row', id).getByRole('button').click()
      await expect(detail).toBeVisible()
      await expect(detail).toHaveAttribute('data-tool', id)
      await expect(list).toBeHidden()
      await fits(id)
      await back(detail).click()
      await expect(list).toBeVisible()
    }
    await page.getByTestId('studio-tools-new').click()
    await expect(editor).toBeVisible()
    await fits('editor')
    await back(editor).click()
    await expect(list).toBeVisible()
    await expect(ask(page)).toHaveCount(0)
    await page.getByTestId('studio-tools-new').click()
    await box(editor, 'Tool name').fill('Kept')
    await back(editor).click()
    await answer(page, 'Cancel')
    await expect(box(editor, 'Tool name')).toHaveValue('Kept')
    await back(editor).click()
    await answer(page, 'Discard')
    await expect(list).toBeVisible()
  })
})
