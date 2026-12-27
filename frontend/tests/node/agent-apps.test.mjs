// 에이전트 상세 장착판의 Apps 묶음(D769 - 앱마다 아이콘과 이름의 타일, 끝에 Add)과 그 묶음이 여는 창 - 진짜 index.css 로 그리고 서버만 흉내 낸다
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import test, { after, before, describe } from 'node:test'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
import { chromium } from 'playwright'
import { compile } from 'tailwindcss'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const FRONTEND_DIR = path.resolve(HERE, '../..')
const ORIGIN = 'http://harness.test'
const CATALOG = {
  github: 'GitHub', linear: 'Linear', notion: 'Notion', slack: 'Slack', vercel: 'Vercel', supabase: 'Supabase', playwright: 'Playwright', filesystem: 'Filesystem',
}
// 카탈로그 밖의 공식 앱
const DIRECTORY = { figma: 'Figma', canva: 'Canva', sentry: 'Sentry', stripe: 'Stripe' }
const APPS = { ...CATALOG, ...DIRECTORY }
const CATEGORIES = { notion: 'Productivity', figma: 'Design', canva: 'Design', stripe: 'Business' }

const ENTRY = `
  import { createRoot } from 'react-dom/client'
  import AgentAppsBar from '../../src/features/agent-hub/AgentAppsBar.jsx'
  import { appConnections } from '../../src/features/connect-apps/appConnections.js'
  import { connectAppsWindow } from '../../src/lib/openConnectApps.js'
  Object.assign(window, { appConnections, connectAppsWindow })
  createRoot(document.getElementById('root')).render(<AgentAppsBar agent={{ id: 'codex', name: 'Codex' }} />)
`
const PAGE = `<!doctype html>
  <link rel="stylesheet" href="/app.css">
  <div id="root"></div>
  <script src="/app.js"></script>
`

let assets = {}
let browser = null

before(async () => {
  const built = await build({
    stdin: { contents: ENTRY, resolveDir: HERE, loader: 'jsx' },
    bundle: true,
    write: false,
    jsx: 'automatic',
    outdir: 'out',
    loader: { '.css': 'empty' },
    define: { 'import.meta.glob': 'emptyGlob', 'import.meta.env': '{}', 'process.env.NODE_ENV': '"production"' },
    banner: { js: 'const emptyGlob = () => ({});' },
  })
  const script = built.outputFiles[0].text
  const read = (file) => readFileSync(path.join(FRONTEND_DIR, file), 'utf8')
  const sheet = await compile(read('src/index.css'), {
    loadStylesheet: async (id) => ({ path: id, base: '', content: id === 'tailwindcss' ? read('node_modules/tailwindcss/index.css') : '' }),
  })
  assets = {
    '/': { contentType: 'text/html', body: PAGE },
    '/app.js': { contentType: 'text/javascript', body: script },
    '/app.css': { contentType: 'text/css', body: sheet.build(script.match(/[^\s"'`]+/g)) },
  }
  browser = await chromium.launch()
})
after(() => browser?.close())

/** Codex 의 자기 설정. Linear 는 고를 것이 있고 터미널에서 넣고 로그인한다 */
const ownSettings = ({ family, isolation, added, failing }) => ({
  supported: true,
  family,
  ...(isolation && { isolation }),
  route: { name: 'Codex', docs: [] },
  live: { available: true },
  apps: Object.keys(APPS).map((app) => ({
    app, state: added.includes(app) ? 'added' : 'available', status: failing.includes(app) ? 'failed' : null, detail: failing.includes(app) ? 'spawn npx ENOENT' : null,
    docs: [], options: [], add: { kind: 'run' }, remove: { kind: 'run' },
    ...(app === 'linear' && {
      add: { kind: 'terminal', preview: 'codex mcp add linear' },
      sign_in: { kind: 'terminal', preview: 'codex mcp login linear' },
      options: [{ id: 'access', kind: 'choice', label: 'Access', default: 'read', choices: [{ value: 'read', label: 'Read only' }, { value: 'write', label: 'Read and write' }] }],
    }),
  })),
})
const terminal = (id) => ({ json: { terminal: { id } } })
const appRows = (apps, more) => Object.entries(apps).map(([id, name]) => ({ id, name, category: CATEGORIES[id] || 'Developer', transport: 'http', ...more }))

/**
 * `on` - `{ 'POST linear': (번째, server) => 응답 }`. 없는 호출은 서버가 곧바로 넣고 뺀다.
 * `exits` - 터미널 id 마다 명령이 끝나는 코드. 없는 터미널은 계속 돈다.
 */
async function openPage(t, { family = 'codex', isolation = null, added = [], failing = [], width = 900, on = {}, exits = {} } = {}) {
  const page = await browser.newPage({ viewport: { width, height: 700 } })
  t.after(() => page.close())
  const server = { family, isolation, added, failing, calls: [], reads: [], closed: [] }

  const answer = (method, pathname, body) => {
    if (assets[pathname]) return assets[pathname]
    if (pathname.startsWith('/api/apps/')) {
      const key = `${method} ${pathname}`
      server.reads.push(key)
      if (on[key]) return on[key](server.reads.filter((name) => name === key).length, server)
    }
    if (pathname === '/api/apps/catalog') return { json: { apps: appRows(CATALOG) } }
    if (pathname === '/api/apps/directory') return { json: { apps: appRows(DIRECTORY, { available: false, unavailable_reason: 'Works with installed agents, like Claude Code' }) } }
    if (pathname === '/api/apps/agents') return { json: { agents: [{ agent_id: 'codex', name: 'Codex', agent_class: 'base', reachable: false, connections: [] }] } }
    if (pathname === '/api/apps/native/codex') return { json: ownSettings(server) }
    if (pathname === '/api/studio/tools') return { json: { tools: [] } }
    if (pathname === '/api/mcp/servers') return { json: { servers: [] } }
    if (pathname.startsWith('/api/terminals/')) {
      const id = pathname.split('/').at(-1)
      if (method === 'DELETE') server.closed.push(id)
      return { json: { id, alive: true } }
    }
    if (!pathname.startsWith('/api/apps/native/codex/')) return { status: 404, json: { detail: 'Not Found' } }
    const app = pathname.slice('/api/apps/native/codex/'.length)
    const call = `${method} ${app}`
    server.calls.push(body ? [call, body.options] : [call])
    if (on[call]) return on[call](server.calls.filter(([name]) => name === call).length, server)
    server.added = method === 'DELETE' ? server.added.filter((id) => id !== app) : [...server.added, app]
    return { json: { view: ownSettings(server) } }
  }
  await page.route(`${ORIGIN}/**`, async (route) => {
    const request = route.request()
    await route.fulfill(await answer(request.method(), new URL(request.url()).pathname, request.postDataJSON()))
  })
  await page.routeWebSocket(/\/api\/terminals\//, (socket) => {
    const id = socket.url().split('/').at(-2)
    const send = (event) => socket.send(JSON.stringify(event))
    send({ event: 'backlog', data: 'Error: connection refused', info: { id, alive: true } })
    if (id in exits) send({ event: 'exit', info: { id, alive: false, exit_code: exits[id], exit_note: `exited with code ${exits[id]}` } })
  })

  await page.goto(ORIGIN)
  return { page, server, group: page.getByTestId('agent-apps-bar'), add: page.getByTestId('agent-apps-toggle'), list: page.getByRole('dialog', { name: 'Apps', exact: true }) }
}

/** 창의 `Add` 가 연 Connect Apps 에서 앱 하나를 잇는다. 그 창은 연결이 끝나기 전에 닫는다 */
const connectInConnectApps = (page, appId) => page.evaluate((id) => {
  const { agentId } = connectAppsWindow.current()
  appConnections.connect([{ appId: id, agentId }])
  connectAppsWindow.close()
}, appId)

async function showAllApps({ page, list }) {
  await list.getByRole('button', { name: 'More actions' }).click()
  await page.getByRole('menuitem', { name: 'All apps' }).click()
}

const focused = (locator) => locator.and(locator.page().locator(':focus')).waitFor()
/** 앱 타일의 이름들 - 상태가 있으면 이름 뒤에 붙는다(`Slack, Can't connect`) */
const tiles = (group) => group.locator('[data-app]').evaluateAll((all) => all.map((el) => el.getAttribute('aria-label')))
const tile = (group, name) => group.getByRole('button', { name, exact: true })

async function addLinear({ page, add, list }) {
  await add.click()
  await showAllApps({ page, list })
  await list.getByRole('button', { name: 'Add Linear' }).click()
  const dialog = page.getByRole('dialog', { name: 'Add Linear to Codex' })
  await dialog.getByRole('radio', { name: 'Read and write' }).click()
  await dialog.getByRole('button', { name: 'Add and sign in' }).click()
  return list.getByTestId('native-row-linear')
}

describe('Apps on the agent page', { timeout: 60_000 }, () => {
  test('shows the apps as named tiles and opens them as a list', async (t) => {
    const { page, group, add, list } = await openPage(t, { added: ['figma', 'notion', 'slack'] })
    await group.locator('[data-app]').first().waitFor()
    assert.deepEqual(await tiles(group), ['Notion', 'Slack', 'Figma'])
    assert.equal(await group.getByRole('heading').innerText(), 'Apps')
    // 이름은 타일 아래에 보이고 Add 는 맨 끝의 타일이다
    assert.deepEqual(await group.locator('.equip-tile .app-tile-name').allInnerTexts(), ['Notion', 'Slack', 'Figma', 'Add'])

    // 앱 타일과 Add 가 같은 창을 열고, 닫으면 초점은 연 그 단추로 돌아온다
    for (const opener of [add, tile(group, 'Notion')]) {
      await opener.click()
      const rows = await list.getByRole('listitem').allInnerTexts()
      assert.deepEqual(rows.map((row) => row.split('\n')[0]), ['Notion', 'Slack', 'Figma'])
      await page.keyboard.press('Escape')
      await list.waitFor({ state: 'detached' })
      await focused(opener)
    }
  })

  test('wraps many apps onto more lines and leaves none out', async (t) => {
    const { page, group, add } = await openPage(t, { added: Object.keys(APPS), width: 480 })
    await group.locator('[data-app]').nth(Object.keys(APPS).length - 1).waitFor()
    /** 줄마다 선 타일의 수 - 끝의 Add 까지 센다. 얼굴이나 이름이 묶음을 넘은 타일 · 옆 타일에 겹친 타일은 `out` 에 남는다 */
    const layout = () => group.evaluate((el) => {
      const room = el.getBoundingClientRect()
      const cells = [...el.querySelectorAll('.equip-tile')].map((node) => ({ box: node.getBoundingClientRect(), parts: [...node.querySelectorAll('.app-tile-face, .app-tile-name')].map((part) => part.getBoundingClientRect()) }))
      const lines = new Map()
      for (const { box } of cells) lines.set(Math.round(box.top), (lines.get(Math.round(box.top)) || 0) + 1)
      const crossing = (a, b) => a.left < b.right - 0.5 && b.left < a.right - 0.5 && a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5
      return {
        lines: [...lines.values()],
        out: cells.filter(({ box, parts }, i) => parts.length !== 2 || parts.some((part) => part.left < room.left - 0.5 || part.right > room.right + 0.5)
          || cells.some((other, j) => j > i && crossing(box, other.box))).length,
        wide: document.documentElement.scrollWidth > document.documentElement.clientWidth,
      }
    })
    const total = Object.keys(APPS).length + 1
    const narrow = await layout()
    assert.equal(narrow.lines.reduce((sum, n) => sum + n, 0), total)
    assert.ok(narrow.lines.length > 2, `expected several lines, got ${JSON.stringify(narrow.lines)}`)
    assert.deepEqual([narrow.out, narrow.wide], [0, false])
    assert.deepEqual((await tiles(group)).sort(), Object.values(APPS).sort())
    await add.waitFor()

    // 넓어지면 같은 타일이 더 적은 줄에 선다
    await page.setViewportSize({ width: 1200, height: 700 })
    const wide = await layout()
    assert.equal(wide.lines.reduce((sum, n) => sum + n, 0), total)
    assert.ok(wide.lines.length < narrow.lines.length, `expected fewer lines than ${narrow.lines.length}, got ${wide.lines.length}`)
    assert.deepEqual([wide.out, wide.wide], [0, false])
  })

  test('adds and removes an app in the window', async (t) => {
    const { page, group, add, list } = await openPage(t, { added: ['notion'] })
    await add.click()
    await showAllApps({ page, list })
    await focused(list.getByRole('searchbox'))
    await list.getByRole('button', { name: 'Add Figma' }).click()
    await page.getByRole('dialog', { name: 'Add Figma to Codex' }).getByRole('button', { name: 'Add', exact: true }).click()
    await list.getByRole('button', { name: 'Remove Figma' }).waitFor()
    await list.getByRole('button', { name: 'Done' }).click()
    assert.deepEqual(await tiles(group), ['Notion', 'Figma'])

    await list.getByRole('button', { name: 'Remove Figma' }).click()
    await page.getByRole('dialog', { name: 'Remove Figma?' }).getByRole('button', { name: 'Remove', exact: true }).click()
    await list.getByTestId('native-row-figma').waitFor({ state: 'hidden' })
    assert.deepEqual(await tiles(group), ['Notion'])
    await focused(list)
  })

  test('opens Connect Apps from Add and lists the app connected there', async (t) => {
    let finish
    const finished = new Promise((resolve) => { finish = resolve })
    const { page, group, add, list } = await openPage(t, {
      on: { 'POST figma': async (n, server) => {
        await finished
        server.added = ['figma']
        return { json: { view: ownSettings(server) } }
      } },
    })
    await add.click()
    await list.getByRole('button', { name: 'Add app' }).click()
    await list.waitFor({ state: 'detached' })
    await connectInConnectApps(page, 'figma')
    await tile(group, 'Figma').waitFor()
    await add.click()
    await list.getByText('Connecting Figma…').waitFor()
    finish()
    await list.getByRole('button', { name: 'Remove Figma' }).waitFor()
  })

  test('shows a connection that failed in Connect Apps as one red line', async (t) => {
    const { page, group, add, list, server } = await openPage(t, {
      on: { 'POST figma': (n, now) => {
        if (n === 1) return { status: 502, json: { detail: 'codex mcp add exited with code 1' } }
        now.added = ['figma']
        return { json: { view: ownSettings(now) } }
      } },
    })
    await add.click()
    await list.getByRole('button', { name: 'Add app' }).click()
    await connectInConnectApps(page, 'figma')
    await tile(group, "Figma, Can't connect").waitFor()
    await add.click()
    const figma = list.getByTestId('native-row-figma')
    assert.equal(await figma.innerText(), "Couldn't connect Figma\nTry again")

    await figma.getByRole('button', { name: 'Try again' }).click()
    await list.getByRole('button', { name: 'Remove Figma' }).waitFor()
    assert.deepEqual(await tiles(group), ['Figma'])
    assert.deepEqual(server.calls.map(([call]) => call), ['POST figma', 'POST figma'])
  })

  test('shows an app that stopped working as one red line', async (t) => {
    const { group, add, list } = await openPage(t, {
      added: ['github', 'slack'],
      failing: ['slack'],
      on: { 'POST check': (n, server) => { server.failing = []; return { json: { view: ownSettings(server) } } } },
    })
    await group.locator('[data-app]').first().waitFor()
    assert.deepEqual(await tiles(group), ['GitHub', "Slack, Can't connect"])
    await add.click()
    const slack = list.getByTestId('native-row-slack')
    assert.equal(await slack.innerText(), "Couldn't connect Slack\nTry again")

    await slack.getByRole('button', { name: 'Try again' }).click()
    await slack.getByText("Couldn't connect Slack").waitFor({ state: 'detached' })
    assert.deepEqual(await tiles(group), ['GitHub', 'Slack'])
  })

  test('adds again on Try again, shows it running, and ends in a red line', async (t) => {
    let answerSecond
    const second = new Promise((resolve) => { answerSecond = resolve })
    const opened = await openPage(t, {
      exits: { first: 1, second: 1 },
      on: { 'POST linear': (n) => [terminal('first'), second, { status: 502, json: { detail: 'codex mcp add exited with code 1' } }][n - 1] },
    })
    const linear = await addLinear(opened)
    const tryAgain = linear.getByRole('button', { name: 'Try again' })
    const red = async () => {
      await tryAgain.waitFor()
      assert.equal(await linear.innerText(), "Couldn't add Linear\nTry again")
      const [r, g, b] = (await linear.getByText("Couldn't add Linear").evaluate((el) => getComputedStyle(el).color)).match(/\d+/g).map(Number)
      assert.ok(r > 150 && r > g * 1.5 && r > b * 1.5, `expected red, got rgb(${r}, ${g}, ${b})`)
    }
    await red()

    await tryAgain.click()
    await linear.getByText('Adding Linear…').waitFor()
    assert.equal(await tryAgain.count(), 0)
    answerSecond(terminal('second'))
    await red()

    await tryAgain.click()
    await red()
    assert.deepEqual(opened.server.calls, Array(3).fill(['POST linear', { access: 'write' }]))
  })

  test('signs in when Try again finds the app already added', async (t) => {
    const opened = await openPage(t, {
      exits: { add: 1, login: 0 },
      on: {
        'POST linear': (n, server) => {
          if (n === 1) return terminal('add')
          server.added = ['linear']
          return { json: { view: ownSettings(server) } }
        },
        'POST linear/sign-in': () => terminal('login'),
      },
    })
    const linear = await addLinear(opened)
    await linear.getByRole('button', { name: 'Try again' }).click()
    await linear.getByRole('button', { name: 'Remove Linear' }).waitFor()
    assert.equal(await linear.getByRole('button', { name: 'Sign in to Linear' }).count(), 0)
    assert.deepEqual(opened.server.calls.map(([call]) => call), ['POST linear', 'POST linear', 'POST linear/sign-in'])
  })

  test('asks for an answer when the command has a question', async (t) => {
    const opened = await openPage(t, { family: 'hermes', on: { 'POST linear': () => terminal('add') } })
    const linear = await addLinear(opened)
    await linear.getByText('Answer in the terminal').waitFor()
  })

  test('stops a running command when the window closes', async (t) => {
    const opened = await openPage(t, { on: { 'POST linear': () => terminal('add') } })
    const linear = await addLinear(opened)
    await linear.getByRole('button', { name: 'Show terminal' }).waitFor()
    await opened.list.getByRole('button', { name: 'Close' }).click()
    await opened.list.waitFor({ state: 'detached' })
    assert.deepEqual(opened.server.closed, ['add'])
  })

  test('marks apps left out of isolated runs on their tiles', async (t) => {
    const { page, group } = await openPage(t, { isolation: 'strips', added: ['notion', 'slack'], failing: ['slack'] })
    await group.locator('[data-app]').first().waitFor()
    assert.deepEqual(await tiles(group), ['Notion, not in isolated runs', "Slack, Can't connect"])
    assert.equal(await page.getByTestId('agent-apps-stripped').innerText(), 'Isolated runs leave out Notion')
  })

  test('keeps the tiles and shows May be out of date with Retry when a read fails', async (t) => {
    let failDirectory = true
    const { page, group, server } = await openPage(t, {
      added: ['notion'],
      on: {
        'GET /api/apps/directory': () => (failDirectory
          ? { status: 500, json: { detail: 'boom' } }
          : { json: { apps: appRows(DIRECTORY, { available: false, unavailable_reason: 'Works with installed agents, like Claude Code' }) } }),
      },
    })
    await tile(group, 'Notion').waitFor()
    const outdated = page.getByTestId('agent-apps-outdated')
    await outdated.waitFor()
    assert.match(await outdated.innerText(), /May be out of date/)
    const agentReadsBefore = server.reads.filter((r) => r === 'GET /api/apps/agents').length
    failDirectory = false
    await outdated.getByRole('button', { name: 'Retry' }).click()
    await outdated.waitFor({ state: 'detached' })
    assert.equal(server.reads.filter((r) => r === 'GET /api/apps/agents').length, agentReadsBefore)
    assert.deepEqual(await tiles(group), ['Notion'])
  })
})
