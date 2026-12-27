// Agent Hub › Providers › Local models(D768) 를 실제 React 컴포넌트로 잰다 - 무엇을 만들 수 있는가, 만든 것이 어디에 서는가, 읽지 못할 때 무엇이 보이는가.
// 무엇이 목록에 드는지의 규칙(localModels.js)은 tests/surface/test_local_models_logic.py 가 잰다.
import assert from 'node:assert/strict'
import path from 'node:path'
import test, { after, before, describe } from 'node:test'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
import { chromium } from 'playwright'

const FRONTEND_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const source = (file) => JSON.stringify(path.join(FRONTEND_DIR, 'src', file))
const ORIGIN = 'http://harness.test'
// 떠 있는 메뉴(ContextMenu)는 바깥이 구르면 닫힌다 - 스타일 없는 화면에서는 메뉴가 글 끝에 놓여 시험이 구르게 되므로 자리만 준다
const PAGE = '<!doctype html><style>[role=menu] { position: fixed }</style><div id="root"></div>'
const LABS = 'http://127.0.0.1:47600'
const OLLAMA = 'http://127.0.0.1:11434'

let bundle = ''
let browser = null

before(async () => {
  const entry = `
    import React from 'react'
    import { createRoot } from 'react-dom/client'
    import LocalModelsConnect, { LocalModelsFirstRun } from ${source('features/agent-hub/connect/LocalModelsConnect.jsx')}
    import { localAgents } from ${source('features/agent-hub/connect/localModels.js')}
    import { useLocalModels } from ${source('features/agent-hub/connect/useLocalModels.js')}
    window.told = []
    const tell = (name) => (value) => { window.told.push([name, value?.ref || value]) }
    function Screen({ firstRun, roster, rows, ...props }) {
      const local = useLocalModels()
      const agents = localAgents(roster, rows, local.data)
      return firstRun ? <LocalModelsFirstRun models={local.models} agents={agents} onToast={tell('toast')} onChanged={tell('changed')} />
        : <LocalModelsConnect local={local} agents={agents} onMakeAgent={tell('make')} onOpenAgent={tell('open')} onOpenLabs={props.withoutLabs ? null : (at) => window.told.push(['labs', at])} onChatSettings={tell('settings')} onToast={tell('toast')} />
    }
    let root = null
    window.unmount = () => { root?.unmount(); root = null }
    window.mount = (props) => {
      window.unmount()
      root = createRoot(document.getElementById('root'))
      root.render(<Screen roster={[]} rows={[]} {...props} />)
    }
  `
  const built = await build({
    stdin: { contents: entry, resolveDir: FRONTEND_DIR, loader: 'jsx' },
    bundle: true,
    write: false,
    format: 'iife',
    platform: 'browser',
    jsx: 'automatic',
    outdir: 'out',
    loader: { '.css': 'empty', '.svg': 'dataurl', '.png': 'dataurl', '.woff2': 'empty', '.woff': 'empty', '.ttf': 'empty' },
    define: { 'import.meta.glob': 'emptyGlob', 'import.meta.env': '{}', 'process.env.NODE_ENV': '"production"' },
    banner: { js: 'const emptyGlob = () => ({});' },
    nodePaths: [path.join(FRONTEND_DIR, 'node_modules')],
  })
  bundle = built.outputFiles.find((file) => file.path.endsWith('.js')).text
  browser = await chromium.launch({ headless: true })
})

after(async () => {
  if (browser) await browser.close()
})

const SORTER = {
  ref: 'labs:ep_0123456789abcdef', id: 'ticket-sorter@r2', display_name: 'Ticket sorter', summary: 'Sorts a ticket.', instructions: 'Answer with one word.',
  server_kind: 'labs', endpoint_id: 'ep_0123456789abcdef', base_url: `${LABS}/serve/ep_0123456789abcdef@r2/v1`,
  role: 'utility_text', agent_capable: false, supports_tools: false, capabilities: ['completion'], use_as: 'tool',
}
const QWEN = {
  ref: 'ollama:qwen3:8b', id: 'qwen3:8b', display_name: 'qwen3:8b', server_kind: 'ollama', base_url: `${OLLAMA}/v1`, ollama_root: OLLAMA,
  role: 'agent', agent_capable: true, supports_tools: true, capabilities: ['completion', 'tools'],
}
const EMBED = { ...QWEN, ref: 'ollama:bge-m3', id: 'bge-m3', display_name: 'bge-m3', role: 'embedding', agent_capable: false, supports_tools: false, capabilities: ['embedding'] }
const server = (kind, over = {}) => (kind === 'labs'
  ? { kind, label: 'Labs', base_url: `${LABS}/published/v1/endpoints`, reachable: true, responded: true, error: null, ...over }
  : { kind, label: 'Ollama', base_url: `${OLLAMA}/v1`, reachable: true, responded: true, error: null, ...over })
const found = (over = {}) => ({ servers: [server('ollama'), server('labs')], agent_models: [QWEN], non_agent_models: [SORTER, EMBED], labs_endpoints: [SORTER], labs_error: null, ...over })
const TOOL = { id: 'ticket_sorter', name: 'Ticket sorter', description: 'Sorts a ticket.', operation: 'model', model: SORTER.ref, expression: 'Answer with one word.', version: 'v1' }
const HELPER = { id: 'helper', name: 'Helper', runtime: 'openai_compat', source: 'user', engine: { model_id: 'helper' } }
const HELPER_ROW = { id: 'helper', interface: 'api', api: { base_url: `${OLLAMA}/v1`, model: 'qwen3:8b' } }

/** 화면 하나를 세운다. `answers` 는 `<방법> <길>` → 답(또는 요청을 받는 함수)이고, `tools` 는 저장된 도구다. 돌려주는 `sent` 는 화면이 보낸 쓰기다 */
async function open(t, { discover = found(), tools = [], answers = {}, props = {} } = {}) {
  const page = await browser.newPage()
  page.setDefaultTimeout(8000)
  t.after(() => page.close())
  const sent = []
  const failures = []
  page.on('pageerror', (error) => failures.push(String(error)))
  t.after(() => assert.deepEqual(failures, []))
  const routes = {
    'GET /api/registry/local-models/discover': discover,
    'GET /api/settings/memory-embeddings': { provider: 'none', model: null },
    'GET /api/studio/tools': () => ({ tools: tools.map(({ expression, model, ...card }) => card) }),
    'GET /api/registry/roster': [],
    'GET /api/registry/models': [],
    ...answers,
  }
  await page.route(`${ORIGIN}/**`, async (route) => {
    const request = route.request()
    const { pathname, search } = new URL(request.url())
    if (pathname === '/') return route.fulfill({ contentType: 'text/html', body: PAGE })
    const line = `${request.method()} ${pathname}`
    if (request.method() !== 'GET') sent.push([`${line}${search}`, request.postDataJSON()])
    const saved = request.method() === 'GET' && tools.find((tool) => pathname === `/api/studio/tools/${tool.id}`)
    const answer = saved || (typeof routes[line] === 'function' ? await routes[line](request) : routes[line])
    if (answer?.status) return route.fulfill({ status: answer.status, json: answer.json })
    return answer === undefined ? route.fulfill({ status: 404, json: { detail: `Unhandled ${line}` } }) : route.fulfill({ json: answer })
  })
  await page.goto(`${ORIGIN}/`)
  await page.addScriptTag({ content: bundle })
  await page.evaluate((given) => window.mount(given), props)
  const model = (entry) => page.getByTestId(`local-model-${entry.ref}`)
  return { page, sent, model, tools, told: () => page.evaluate(() => window.told) }
}
const text = async (locator) => (await locator.textContent()).replace(/\s+/g, ' ').trim()

describe('Local models', () => {
  test('each model offers what it can become and shows what was made from it', { timeout: 20_000 }, async (t) => {
    const refused = { id: 'old', display_name: 'Old model', labs_verdict: { acceptable: false, reasons: [{ detail: "This model's description doesn't match its fingerprint." }] } }
    const { page, model, told } = await open(t, {
      discover: found({ labs_endpoints: [SORTER, refused] }), tools: [TOOL], props: { roster: [HELPER], rows: [HELPER_ROW] },
    })
    // Labs 에서 도구로 쓰기로 한 모델은 도구만, 말을 하고 도구를 부르는 모델은 둘 다, 임베딩은 Memory 만이다
    await page.getByTestId('local-tool-ticket_sorter').waitFor()
    assert.equal(await page.getByTestId(`local-make-tool-${SORTER.ref}`).count(), 1)
    assert.equal(await page.getByTestId(`local-make-agent-${SORTER.ref}`).count(), 0)
    assert.deepEqual([await page.getByTestId(`local-make-tool-${QWEN.ref}`).count(), await page.getByTestId(`local-make-agent-${QWEN.ref}`).count()], [1, 1])
    assert.equal(await text(model(EMBED).getByRole('button')), 'Use for Memory')
    // 만든 것은 그 모델의 줄 안에 선다
    assert.equal(await model(SORTER).getByTestId('local-tool-ticket_sorter').count(), 1)
    assert.equal(await model(QWEN).getByTestId('local-agent-helper').count(), 1)
    assert.equal(await text(page.getByTestId('local-labs-refused-0-meta')), "This model's description doesn't match its fingerprint.")
    assert.equal(await text(page.getByTestId('connect-local-meta')), 'Ollama · Labs')

    await page.getByTestId(`local-make-agent-${QWEN.ref}`).click()
    await model(QWEN).getByRole('button', { name: 'Open Helper' }).click()
    await page.getByTestId('local-add-model').click()
    await page.getByTestId('local-labs-refused-0').getByRole('button', { name: 'Open Labs' }).click()
    assert.deepEqual(await told(), [['make', QWEN.ref], ['open', 'helper'], ['labs', { view: 'models', add: true }], ['labs', { view: 'models' }]])
    assert.doesNotMatch(await text(page.getByTestId('connect-local-models')), /loopback|tailnet|endpoint|spend gate/i)
  })

  test('a new tool starts with the words from Labs, can be tried first, and never takes an id in use', { timeout: 20_000 }, async (t) => {
    const { page, sent, tools, told } = await open(t, {
      tools: [{ ...TOOL, operation: 'template', model: undefined }],
      answers: {
        'POST /api/studio/tools/try': { output: 'billing' },
        'POST /api/studio/tools': (request) => { tools.push({ ...request.postDataJSON(), version: 'v1' }); return {} },
      },
    })
    await page.getByTestId(`local-make-tool-${SORTER.ref}`).click()
    const value = (id) => page.getByTestId(id).inputValue()
    assert.deepEqual([await value('local-tool-model'), await value('local-tool-name'), await value('local-tool-description'), await value('local-tool-instructions')],
      [SORTER.ref, 'Ticket sorter', 'Sorts a ticket.', 'Answer with one word.'])

    assert.equal(await page.getByTestId('local-tool-run').isDisabled(), true)          // 물어볼 글이 없다
    await page.getByTestId('local-tool-input').fill('My card was charged twice')
    await page.getByTestId('local-tool-run').click()
    assert.equal(await text(page.getByTestId('local-tool-answer')), 'billing')
    const definition = { operation: 'model', model: SORTER.ref, expression: 'Answer with one word.' }
    assert.deepEqual(sent, [['POST /api/studio/tools/try', { ...definition, arguments: { input: 'My card was charged twice' } }]])

    // 손대지 않은 칸은 고른 모델의 글을 따라간다 - Labs 밖의 모델은 이름뿐이라 무엇을 하는지 사람이 적어야 만들 수 있다
    await page.getByTestId('local-tool-model').selectOption(QWEN.ref)
    assert.deepEqual([await value('local-tool-name'), await value('local-tool-description')], ['qwen3:8b', ''])
    assert.equal(await page.getByTestId('local-tool-save').getAttribute('title'), 'Say what the tool does')
    assert.equal(await page.getByTestId('local-tool-save').isDisabled(), true)
    await page.getByTestId('local-tool-model').selectOption(SORTER.ref)

    await page.getByTestId('local-tool-save').click()
    await page.getByTestId('local-tool-form').waitFor({ state: 'detached' })
    assert.deepEqual(sent[1], ['POST /api/studio/tools', { id: 'ticket_sorter_2', name: 'Ticket sorter', description: 'Sorts a ticket.', ...definition }])
    await page.getByTestId('local-tool-ticket_sorter_2').waitFor()
    assert.deepEqual(await told(), [['toast', 'Your agents can use Ticket sorter']])
  })

  test('a tool that could not be saved keeps its window and what was typed', { timeout: 20_000 }, async (t) => {
    const { page } = await open(t, { tools: [TOOL], answers: { 'PUT /api/studio/tools/ticket_sorter': { status: 500, json: { detail: 'down' } } } })
    await page.getByRole('button', { name: 'Edit Ticket sorter' }).click()
    await page.getByTestId('local-tool-name').fill('Sorter')
    await page.getByTestId('local-tool-save').click()
    await page.getByTestId('local-tool-error').waitFor()
    assert.equal(await page.getByTestId('local-tool-name').inputValue(), 'Sorter')
    // 고친 것이 있으면 닫기 전에 묻는다
    await page.getByRole('button', { name: 'Cancel' }).click()
    await page.getByTestId('ask-box').getByRole('button', { name: 'Cancel' }).click()
    assert.equal(await page.getByTestId('local-tool-name').inputValue(), 'Sorter')
    await page.getByRole('button', { name: 'Cancel' }).click()
    await page.getByTestId('ask-box').getByRole('button', { name: 'Discard' }).click()
    await page.getByTestId('local-tool-form').waitFor({ state: 'detached' })
  })

  test('deleting a tool asks first and deletes the tool as it is now', { timeout: 20_000 }, async (t) => {
    const { page, sent, tools } = await open(t, {
      tools: [{ ...TOOL }], answers: { 'DELETE /api/studio/tools/ticket_sorter': () => { tools.length = 0; return {} } },
    })
    const ask = () => page.getByRole('button', { name: 'Delete Ticket sorter' }).click()
    await page.getByTestId('local-tool-ticket_sorter').waitFor()
    await ask()
    await page.getByTestId('ask-box').getByRole('button', { name: 'Cancel' }).click()
    assert.deepEqual(sent, [])
    tools[0].version = 'v2'                    // 그 사이 에이전트에 붙였다
    await ask()
    await page.getByTestId('ask-box').getByRole('button', { name: 'Delete' }).click()
    await page.getByTestId('local-tool-ticket_sorter').waitFor({ state: 'detached' })
    assert.deepEqual(sent.map(([line]) => line), ['DELETE /api/studio/tools/ticket_sorter?baseVersion=v2'])
  })

  test('a tool whose model is not here stays, says so and can be moved to another model', { timeout: 20_000 }, async (t) => {
    const { page, sent } = await open(t, {
      discover: found({ servers: [server('ollama'), server('labs', { reachable: false, responded: false, error: 'refused' })], non_agent_models: [] }),
      tools: [TOOL], answers: { 'PUT /api/studio/tools/ticket_sorter': {} },
    })
    const gone = page.getByTestId('local-model-gone')
    assert.match(await text(gone), /^Model unavailable/)
    assert.equal(await gone.getByTestId('local-tool-ticket_sorter').count(), 1)
    assert.equal(await page.getByTestId('local-labs-error').count(), 0)           // 꺼져 있는 것은 오류가 아니다
    await page.getByRole('button', { name: 'Edit Ticket sorter' }).click()
    const picker = page.getByTestId('local-tool-model')
    assert.equal(await picker.inputValue(), SORTER.ref)                           // 다른 모델로 몰래 바꾸지 않는다
    assert.equal(await text(picker.locator('option:checked')), 'Model unavailable')
    await picker.selectOption(QWEN.ref)
    await page.getByTestId('local-tool-save').click()
    await page.getByTestId('local-tool-form').waitFor({ state: 'detached' })
    assert.deepEqual([sent[0][1].model, sent[0][1].name, sent[0][1].baseVersion], [QWEN.ref, 'Ticket sorter', 'v1'])
  })

  test('an embedding model moves to Memory', { timeout: 20_000 }, async (t) => {
    const { page, sent, model } = await open(t, { answers: { 'PUT /api/settings/memory-embeddings': (request) => request.postDataJSON() } })
    await model(EMBED).getByRole('button', { name: 'Use bge-m3 for Memory' }).click()
    await page.getByTestId('local-embed-active-bge-m3').waitFor()
    assert.deepEqual(sent, [['PUT /api/settings/memory-embeddings', { provider: 'ollama', base_url: OLLAMA, model: 'bge-m3' }]])
  })

  test('Labs that cannot be read says so in one line, and Retry asks once more', { timeout: 20_000 }, async (t) => {
    const raw = 'Labs returned HTTP 502'
    let asked = 0
    const { page, model } = await open(t, {
      answers: {
        'GET /api/registry/local-models/discover': () => {
          asked += 1
          return asked === 1 ? found({ servers: [server('ollama'), server('labs', { reachable: false, error: raw })], non_agent_models: [], labs_error: raw }) : found()
        },
      },
    })
    const line = page.getByTestId('local-labs-error')
    await line.waitFor()
    assert.match(await text(line), /^Couldn't read your models in Labs/)
    assert.equal(await line.getByText(raw).isVisible(), false)                    // 원문은 접혀 있다
    assert.equal(await model(QWEN).count(), 1)                                    // 다른 서버의 모델은 그대로 쓴다
    await line.getByRole('button', { name: 'Retry' }).click()
    await line.waitFor({ state: 'detached' })
    assert.equal(await model(SORTER).count(), 1)
  })

  test('with nothing here the pane has one next step', { timeout: 20_000 }, async (t) => {
    const none = { agent_models: [], non_agent_models: [] }
    const discover = found({ ...none, labs_endpoints: [], servers: [server('ollama', { reachable: false }), server('labs', { reachable: false, responded: false })] })
    const empty = (page) => page.getByTestId('local-models-empty')
    const own = await open(t, { discover })
    assert.equal(await text(empty(own.page)), 'No models yetAdd model')
    // 같은 동작은 한 자리에만 선다. 방금 Ollama 를 켠 사람은 다시 찾는다
    assert.deepEqual([await own.page.getByTestId('local-add-model').count(), await own.page.getByTestId('local-models-refresh').count()], [1, 1])
    const shared = await open(t, { discover, props: { withoutLabs: true } })      // Labs 가 없는 공개판
    assert.equal(await text(empty(shared.page)), 'Start Ollama or LM StudioRefresh')
    assert.deepEqual([await shared.page.getByTestId('local-add-model').count(), await shared.page.getByTestId('local-models-refresh').count()], [0, 1])
  })

  test('reopening shows the last answer at once, and a failed scan takes it away', { timeout: 20_000 }, async (t) => {
    let asked = 0
    let release = null
    const { page, model } = await open(t, {
      answers: {
        'GET /api/registry/local-models/discover': async () => {
          asked += 1
          if (asked === 1) return found()
          await new Promise((resolve) => { release = resolve })
          return { status: 500, json: { detail: 'down' } }
        },
      },
    })
    t.after(() => release?.())
    await model(QWEN).waitFor()
    await page.evaluate(() => { window.unmount(); window.mount() })
    await model(QWEN).waitFor()
    assert.equal(await page.getByTestId('local-models-refresh').getAttribute('aria-busy'), 'true')
    while (!release) await page.waitForTimeout(10)
    release()
    await page.getByTestId('local-models-error').waitFor()
    assert.equal(await model(QWEN).count(), 0)                                    // 지금 없을지도 모르는 모델을 고르게 하지 않는다
  })
})

describe('Local models in the first-run window', () => {
  test('Connect makes the agent of the chosen model, and nothing else', { timeout: 20_000 }, async (t) => {
    const { page, sent, model, told } = await open(t, { props: { firstRun: true }, answers: { 'POST /api/engine/agents': { id: 'qwen3_8b' } } })
    await page.getByTestId(`local-connect-${QWEN.ref}`).click()
    await page.waitForFunction(() => window.told.length === 2)
    assert.deepEqual(sent, [['POST /api/engine/agents', { localModel: QWEN.ref, permissionCeiling: 'plan' }]])
    assert.deepEqual(await told(), [['changed', undefined], ['toast', 'Connected qwen3:8b']])
    assert.deepEqual([await model(SORTER).count(), await model(EMBED).count()], [0, 0])   // 에이전트가 될 수 있는 모델만
    await page.evaluate((props) => window.mount(props), { firstRun: true, roster: [HELPER], rows: [HELPER_ROW] })
    assert.equal(await text(page.getByTestId(`local-connected-${QWEN.ref}`)), 'Added')
  })

  test('a model that could not be connected says why under its row', { timeout: 20_000 }, async (t) => {
    const { page, model } = await open(t, { props: { firstRun: true }, answers: { 'POST /api/engine/agents': { status: 400, json: { detail: "Ollama isn't running. Start it and try again." } } } })
    await page.getByTestId(`local-connect-${QWEN.ref}`).click()
    await model(QWEN).getByRole('alert').waitFor()
    assert.equal(await page.getByTestId(`local-connect-${QWEN.ref}`).isDisabled(), false)
  })
})
