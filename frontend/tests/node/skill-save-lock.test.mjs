// Studio › Skills 의 스킬 저장 - 저장이 도는 동안(요청 + 저장 뒤의 목록 다시 읽기) 편집기의 칸이 잠기고, 늦게 끝난 저장이 그사이 사람이 연 다른 편집기를 닫지 않는다.
// 진짜 화면(Repository → Skills → SkillEditor)을 묶어 브라우저에 올리고 `/api` 는 시험이 대신 답한다 - 요청과 목록 읽기를 붙잡아 두 틈을 그대로 만든다.
// 옛 판은 요청이 도는 동안에도 칸을 받았고(그 글은 보낸 본문에 없다), `onSaved` 를 기다리지 않고 잠금을 풀어 목록을 읽는 사이 친 글이 편집기와 함께 사라졌다.
import assert from 'node:assert/strict'
import path from 'node:path'
import test, { after, before, describe } from 'node:test'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
import { chromium } from 'playwright'

const FRONTEND_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const source = (file) => JSON.stringify(path.join(FRONTEND_DIR, 'src', file))
const ORIGIN = 'http://harness.test'

let bundle = ''
let browser = null

const detail = (name, title, extra = {}) => ({
  name, file: `${name}.md`, title, description: 'Checks units', when_to_use: 'Before publishing numbers',
  chars: 120, content: `---\nname: ${name}\ndescription: Checks units\n---\n# Skill: ${title}\n`, visibility: 'public', tags: [], draft: false, reasons: [],
  parts: { task: 'Check the units.', procedure: '1. Read the numbers.', checks: '- Units match.' },
  used_by: { agents: [], teams: [] },
  form_ok: true,
  fields: { name, title, description: 'Checks units', when_to_use: 'Before publishing numbers', tools: 'None', tags: '', visibility: 'public',
    task: 'Check the units.', procedure: '1. Read the numbers.', checks: '- Units match.' },
  ...extra,
})
const summary = (d) => ({ name: d.name, title: d.title, description: d.description, visibility: 'public', tags: [], draft: false })

// 바깥에서 푸는 문 - 붙잡힌 요청이 도착했다는 것(`reached`)과 풀어 주는 것(`open`)
function hold() {
  let open, arrived
  const released = new Promise((resolve) => { open = resolve })
  const reached = new Promise((resolve) => { arrived = resolve })
  return { released, reached, open, arrived }
}

/** `/api` 의 대역 - `server.skills` 가 도서관이고, 붙잡을 요청은 `server.holdPost` · `server.holdList` · `server.holdPut` 에 문을 건다 */
async function serve(page, server) {
  await page.route(`${ORIGIN}/**`, async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    const method = req.method()
    if (url.pathname === '/') return route.fulfill({ contentType: 'text/html', body: '<!doctype html><div id="root"></div>' })
    if (url.pathname === '/api/skills' && method === 'GET') {
      server.lists += 1
      const gate = server.holdList
      if (gate) { server.holdList = null; gate.arrived(); await gate.released }
      return route.fulfill({ json: { skills: server.skills.map(summary), tags: [] } })
    }
    if (url.pathname === '/api/skills/preview' && method === 'POST') {
      const body = JSON.parse(req.postData() || '{}')
      return route.fulfill({ json: { draft: false, reasons: [], form_ok: true, content: '# Skill', fields: body.fields || {} } })
    }
    if (url.pathname === '/api/skills' && method === 'POST') {
      const body = JSON.parse(req.postData() || '{}')
      server.posts.push(body)
      const gate = server.holdPost
      if (gate) { server.holdPost = null; gate.arrived(); await gate.released }
      if (server.failPost) { server.failPost = false; return route.fulfill({ status: 409, json: { detail: 'A skill with this name already exists' } }) }
      const made = detail(body.fields.name, body.fields.title, { description: body.fields.description })
      server.skills.push(made)
      return route.fulfill({ json: made })
    }
    const one = url.pathname.match(/^\/api\/skills\/([a-z0-9_]+)$/)
    if (one && method === 'GET') {
      const found = server.skills.find((s) => s.name === one[1])
      return found ? route.fulfill({ json: found }) : route.fulfill({ status: 404, json: { detail: 'Not found' } })
    }
    if (one && method === 'PUT') {
      const body = JSON.parse(req.postData() || '{}')
      server.puts.push(body)
      const gate = server.holdPut
      if (gate) { server.holdPut = null; gate.arrived(); await gate.released }
      const at = server.skills.findIndex((s) => s.name === one[1])
      server.skills[at] = detail(one[1], body.fields.title, { description: body.fields.description, fields: { ...server.skills[at].fields, ...body.fields } })
      return route.fulfill({ json: server.skills[at] })
    }
    if (url.pathname === '/api/evals' && method === 'GET') return route.fulfill({ json: { evals: [] } })
    if (url.pathname === '/api/repository-bundles' && method === 'GET') return route.fulfill({ json: { bundles: [] } })
    if (url.pathname === '/api/skill-proposals' && method === 'GET') return route.fulfill({ json: { proposals: [] } })
    return route.fulfill({ status: 404, json: { detail: 'Not stubbed' } })
  })
}

async function open(t, skills = []) {
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } })
  t.after(() => page.close())
  const errors = []
  page.on('pageerror', (err) => errors.push(String(err)))
  const server = { skills, posts: [], puts: [], lists: 0, holdPost: null, holdList: null, holdPut: null, failPost: false }
  await serve(page, server)
  await page.goto(`${ORIGIN}/`)
  await page.addScriptTag({ content: bundle })
  await page.evaluate(() => { window.localStorage.clear(); window.__T__.mount() })
  await page.getByTestId('repository-new').waitFor()
  const editor = page.getByTestId('skill-editor')
  // 저장 단추는 이름으로 찾는다(새 스킬은 Create, 고치기는 Save) - 단추의 부품 · 클래스에 묶이지 않는다. 저장이 도는 동안 이름은 그대로이고 `aria-busy` 가 선다(D769)
  // 칸은 입력칸으로 찾는다 - 같은 이름(Task · Procedure …)의 묶음(`section`)이 칸을 감싼다
  return { page, server, errors, editor, field: (label) => editor.getByRole('textbox', { name: label, exact: true }),
    internal: editor.getByRole('switch', { name: 'Keep internal', exact: true }),
    saveButton: editor.getByRole('button', { name: /^(Create|Save)$/ }),
    saving: () => editor.locator('button[aria-busy="true"]').waitFor() }
}

before(async () => {
  const entry = [
    "import React from 'react'",
    "import { createRoot } from 'react-dom/client'",
    `import Repository from ${source('features/repository/Repository.jsx')}`,
    'window.__T__ = {',
    '  mount() {',
    '    createRoot(document.getElementById("root")).render(React.createElement(Repository, { active: true }))',
    '  },',
    '}',
  ].join('\n')
  const built = await build({
    stdin: { contents: entry, resolveDir: FRONTEND_DIR, loader: 'jsx' },
    bundle: true, write: false, format: 'iife', platform: 'browser', jsx: 'automatic', outdir: 'out',
    loader: { '.css': 'empty', '.svg': 'dataurl', '.png': 'dataurl', '.woff2': 'empty', '.woff': 'empty', '.ttf': 'empty' },
    define: { 'import.meta.glob': 'emptyGlob', 'import.meta.env': '{}', 'process.env.NODE_ENV': '"production"' },
    banner: { js: 'const emptyGlob = () => ({});' },
    nodePaths: [path.join(FRONTEND_DIR, 'node_modules')],
  })
  bundle = built.outputFiles.find((file) => file.path.endsWith('.js')).text
  browser = await chromium.launch({ headless: true })
})

after(async () => { if (browser) await browser.close() })

describe('saving a skill in Studio', () => {
  test('the form takes no input from the first request until the list has been read again, and the skill is written once', async (t) => {
    const ui = await open(t)
    await ui.page.getByTestId('repository-new').click()
    await ui.field('Title').fill('Unit check')
    await ui.field('Description').fill('Checks units')
    // 저장 전에는 같은 타자(pressSequentially)가 칸에 들어간다 - 아래에서 잠긴 동안 들어가지 않는 것이 타자 방식 탓이 아님을 같이 본다
    await ui.field('Task').pressSequentially('Check the units.')
    assert.equal(await ui.field('Task').inputValue(), 'Check the units.')
    assert.equal(await ui.saveButton.innerText(), 'Create')
    assert.equal(await ui.saveButton.getAttribute('aria-busy'), null)
    // 접힌 Advanced 의 스위치도 저장 전에는 눌린다 - 아래에서 잠긴 동안 넘어가지 않는 것과 대조한다
    await ui.editor.getByTestId('skill-editor-advanced').locator('summary').click()
    await ui.internal.click()
    assert.equal(await ui.internal.getAttribute('aria-checked'), 'true')
    await ui.internal.click()
    assert.equal(await ui.internal.getAttribute('aria-checked'), 'false')

    // 1) 요청이 도는 동안
    const post = hold()
    ui.server.holdPost = post
    await ui.saveButton.click()
    await post.reached
    await ui.saving()
    await ui.field('Title').pressSequentially(' and more')
    await ui.field('Task').pressSequentially(' Twice.')
    await ui.internal.click()
    assert.equal(await ui.field('Title').inputValue(), 'Unit check')
    assert.equal(await ui.field('Task').inputValue(), 'Check the units.')
    assert.equal(await ui.internal.getAttribute('aria-checked'), 'false')
    // 보기 바꾸기도 저장이 끝날 때까지 시작하지 않는다 - 시작했다면 대역이 곧바로 답해 이 틈 안에 Markdown 칸으로 바뀐다
    await ui.editor.getByRole('radio', { name: 'Edit as Markdown' }).click()
    await ui.page.waitForTimeout(200)
    assert.equal(await ui.field('Title').count(), 1)
    assert.equal(await ui.editor.getByLabel('Skill file', { exact: true }).count(), 0)

    // 2) 요청은 끝났고 목록을 다시 읽는 동안 - 옛 판은 여기서 잠금을 풀었다
    const list = hold()
    ui.server.holdList = list
    post.open()
    await list.reached
    assert.equal(await ui.saveButton.innerText(), 'Create')
    assert.equal(await ui.saveButton.getAttribute('aria-busy'), 'true')
    assert.equal(await ui.saveButton.isDisabled(), true)
    assert.equal(await ui.editor.getByRole('button', { name: 'Cancel', exact: true }).isDisabled(), true)
    await ui.field('Description').pressSequentially(' - typed while the list was read again')
    assert.equal(await ui.field('Description').inputValue(), 'Checks units')

    // 3) 목록이 오면 그 스킬의 상세로 간다
    list.open()
    await ui.page.locator('[data-testid="skill-detail"][data-skill="unit_check"]').waitFor()
    await ui.page.getByText('Saved Unit check', { exact: true }).waitFor()
    assert.equal(await ui.editor.count(), 0)
    assert.equal(ui.server.posts.length, 1)
    assert.equal(ui.server.posts[0].fields.title, 'Unit check')
    assert.equal(ui.server.posts[0].fields.task, 'Check the units.')
    assert.equal(ui.server.posts[0].fields.visibility, 'public')
    assert.deepEqual(ui.errors, [])
  })

  test('a save that finishes after the person started another skill does not close that editor', async (t) => {
    const ui = await open(t, [detail('alpha', 'Alpha', { version: 'opened-version' })])
    await ui.page.getByTestId('skill-row-alpha').click()
    await ui.page.locator('[data-testid="skill-detail"][data-skill="alpha"]').getByRole('button', { name: 'Edit', exact: true }).click()
    await ui.field('Description').fill('Checks units twice')

    const list = hold()
    ui.server.holdList = list
    await ui.saveButton.click()
    await list.reached                                     // 저장 요청은 끝났다 - 목록을 다시 읽는 중이다
    assert.equal(ui.server.puts.length, 1)
    assert.equal(ui.server.puts[0].base_version, 'opened-version')

    // 그사이 새 스킬을 시작한다 - 저장한 것은 더 잃을 것이 없으니 묻지 않고 열린다(새 편집기의 표지는 빈 이름 칸과 Create 다)
    await ui.page.getByTestId('repository-new').click()
    await ui.editor.getByRole('button', { name: 'Create', exact: true }).waitFor()
    assert.equal(await ui.field('Title').inputValue(), '')
    await ui.field('Title').fill('Second skill')

    list.open()
    await ui.page.getByText('Saved Alpha', { exact: true }).waitFor()
    await ui.page.waitForTimeout(150)                      // 늦은 저장의 뒷일이 화면을 옮길 틈을 준다
    assert.equal(await ui.editor.getByRole('button', { name: 'Create', exact: true }).count(), 1)
    assert.equal(await ui.field('Title').inputValue(), 'Second skill')
    assert.equal(await ui.page.getByTestId('skill-detail').count(), 0)
    assert.equal(ui.server.puts[0].fields.description, 'Checks units twice')
    assert.deepEqual(ui.errors, [])
  })

  test('cancelling while the list is read again stays where the person went', async (t) => {
    const ui = await open(t, [detail('alpha', 'Alpha'), detail('beta', 'Beta')])
    await ui.page.getByTestId('skill-row-alpha').click()
    await ui.page.locator('[data-testid="skill-detail"][data-skill="alpha"]').getByRole('button', { name: 'Edit', exact: true }).click()
    await ui.field('Description').fill('Checks units twice')

    const list = hold()
    ui.server.holdList = list
    await ui.saveButton.click()
    await list.reached
    await ui.page.getByTestId('skill-row-beta').click()    // 다른 스킬을 본다
    await ui.page.locator('[data-testid="skill-detail"][data-skill="beta"]').waitFor()

    list.open()
    await ui.page.getByText('Saved Alpha', { exact: true }).waitFor()
    await ui.page.waitForTimeout(150)
    assert.equal(await ui.page.locator('[data-testid="skill-detail"][data-skill="beta"]').count(), 1)
    assert.equal(await ui.page.locator('[data-testid="skill-detail"][data-skill="alpha"]').count(), 0)
    assert.deepEqual(ui.errors, [])
  })

  test('a save the server refused opens the form again with what was there, and the next Save writes again', async (t) => {
    const ui = await open(t)
    await ui.page.getByTestId('repository-new').click()
    await ui.field('Title').fill('Unit check')
    ui.server.failPost = true
    await ui.saveButton.click()
    await ui.editor.getByText("Couldn't save the skill").first().waitFor()
    await ui.editor.getByRole('button', { name: 'Create', exact: true }).waitFor()
    assert.equal(await ui.saveButton.isDisabled(), false)
    await ui.field('Title').fill('Unit check v2')
    assert.equal(await ui.field('Title').inputValue(), 'Unit check v2')
    await ui.saveButton.click()
    await ui.page.locator('[data-testid="skill-detail"]').waitFor()
    assert.deepEqual(ui.server.posts.map((body) => body.fields.title), ['Unit check', 'Unit check v2'])
    assert.deepEqual(ui.errors, [])
  })
})
